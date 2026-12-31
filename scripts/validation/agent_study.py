"""Build the bilingual offline delivery study. Never launches a model or a database."""
from __future__ import annotations

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path

from . import agent_archive, agent_compare, agent_daily, agent_routing_review, agent_routing_terms
from .verify_agent_evidence import check


EVIDENCE = Path(__file__).resolve().parents[2] / "docs/validation/v3.9/evidence"
TEMPLATE = Path(__file__).with_suffix(".html")
DECEMBER_CLI = "3576b18ed7b260f4f276d964ec4202d712ea81a0cc93b5f9855d3040d111f0e8"
DAILY = "99bf40c7aef49220f3aa7adfbcf719eb04e94964ce97c7a547284181a5e52e75"


def _reviewed(name: str, expected: str) -> str:
    raw = (EVIDENCE / name).read_bytes()
    check(sha256(raw).hexdigest() == expected, "unexpected review data")
    return raw.decode("utf-8")


def _outcomes(report):
    """Use deliverable trials for recovery and all claims for false-success rates."""
    summary = {}
    for model, records in report["rows"].items():
        stats = report["views"]["all"]["stats"][model]
        rows = [r for r in records if not r["extra"] and r["deliverable"]
                and r["stop"] not in agent_compare.UNMEASURED]
        best = [r for r in rows if r["first_read_correct"]]
        other = [r for r in rows if not r["first_read_correct"]]
        rejected = [r for r in other if r["statuses"][:1] == ["rejected"]]
        check(len(rows) == stats["answers"] and len(best) == stats["first_read_correct"], "answer cohort")
        summary[model] = {
            "first": [len(best), len(rows)],
            "complete": [stats["answered"], len(rows)],
            "recovered": [sum(r["passed"] for r in other), len(other)],
            "afterRejection": [sum(r["passed"] for r in rejected), len(rejected)],
            "lost": [sum(not r["passed"] for r in best), len(best)],
            "wrong": [stats["wrong"], stats["receipts"]],
            "falseClaim": [stats["false_success"], stats["claims"]],
            "unbacked": [stats["unbacked"], stats["claims"]],
            "stop": [stats["stopped"], stats["stops"]],
            "known": stats["known"], "pending": stats["pending"],
        }
    return summary


def build():
    reports = {key: agent_archive.verify(EVIDENCE / name) for key, name in (
        ("primary", "heldout-20261230"), ("repeat", "confirmation-20261230"))}
    daily = list(csv.DictReader(_reviewed("daily-20261231/pairs.csv", DAILY).splitlines()))
    daily_tasks = {name: dict(prompt=t.prompt, expected=t.answer)
                   for name, t in agent_daily.pair("natural-first").items()}
    old = json.loads(_reviewed("client-20261231/summary.json", DECEMBER_CLI))
    api = agent_routing_review.verify(EVIDENCE / "routing-20270101")
    client = agent_routing_review.verify_client(EVIDENCE / "client-20270101")
    for key in agent_routing_review.IDENTITY:
        check(api[key] == client["protocol"][key], "different API and CLI installations")
    check(api["trials"] and not api["skipped"], "incomplete study")
    followup = EVIDENCE / "terms-20270101"
    paired = agent_routing_terms.pairs(api, followup)
    check((followup / "pairs.csv").read_bytes() == paired.encode(), "follow-up differs")
    repeated = [json.loads(line) for line in (followup / "trials.jsonl").read_text(encoding="utf-8").splitlines()]
    terms = dict(pairs=[dict(before=i, after=r) for (i, _), r in zip(
        agent_routing_terms.selected(api), repeated, strict=True)],
        original=" ".join(agent_routing_terms.BASE.split()), clarified=agent_routing_terms.EXPANDED)
    study = dict(terms=terms, historical={k: _outcomes(r) for k, r in reports.items()},
                 wheel=api["wheel_sha256"], client=client["protocol"]["client"],
                 tasks=api["tasks"], api=api["trials"], cli=client["trials"], control=api["controls"],
                 old=old, daily=daily, dailyTasks=daily_tasks)
    return {"index.html": agent_compare.standalone(TEMPLATE.read_text(encoding="utf-8"), study),
            **{key + ".html": agent_compare.render(report) for key, report in reports.items()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--output", type=Path, help="new folder for the three files")
    group.add_argument("--check", type=Path, help="compare existing pages with recomputed content")
    args = parser.parse_args()
    pages = build()
    if args.output:
        args.output.mkdir(parents=True, exist_ok=False)
    for filename, page in pages.items():
        if args.output:
            with (args.output / filename).open("x", encoding="utf-8", newline="\n") as out:
                out.write(page)
        else:
            check((args.check / filename).read_bytes() == page.encode(), f"stale {filename}")
    print("Verified the December comparisons, both client sessions and the routing study.")


if __name__ == "__main__":
    main()
