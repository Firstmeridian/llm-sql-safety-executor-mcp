"""Post-hoc Luna low follow-up. Preserve the original trial set and change only Skill prose.

Pass --baseline ROUTING_ARCHIVE --output FOLLOWUP_FOLDER to verify a completed
study offline. For a new paid follow-up use an empty destination path that does
not yet exist and add --wheel PATH --api --budget-usd AMOUNT. The amount caps
new requests including unsettled receipts. The combined cap is $8.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
from decimal import Decimal, InvalidOperation
import io
import json
import os
from pathlib import Path
from unittest.mock import patch

from . import agent_routing as study, agent_routing_review as review
from .agent_eval import runners
from .verify_agent_evidence import check

BASE = ("Generate a SQLite monthly sales summary report including daily revenue,\n"
        "  order count, and average order value for a specified month.")
EXPANDED = (
    "SQLite monthly sales by order date, one row per active day in date order. "
    "Order count includes refunds, zero amounts and missing amounts. "
    "Revenue sums signed known amounts. Average order value excludes missing amounts "
    "and rounds to two decimals. For a day with no known amounts, revenue is 0 and the average is null."
)
CASES = ("mixed-B", "mixed-C", "mixed-E", "partial-T")
ORIGINAL = study.fixture


def fixture(root, name):
    config = ORIGINAL(root, name)
    path = root / "skills" / study.MONTHLY / "skill_def.md"
    source = path.read_text(encoding="utf-8")
    check(source.count(BASE) == 1 and "description: >\n  " + BASE in source, "unexpected Skill description")
    path.write_text(source.replace(BASE, EXPANDED), encoding="utf-8")
    return config


def selected(data):
    check(not data["skipped"] and data["trials"], "complete original schedule required")
    records = [(idx, row) for idx, row in enumerate(data["trials"], 1)
               if row["model"] == study.LUNA and row["effort"] == "low" and row["task"] in CASES]
    check(len(records) == 10 and all(row["stop"] == "completed" for _, row in records), "original completion")
    return records


def total(data):
    return sum(r["cost_nanos"] + r["reserved_nanos"] for r in data["trials"])


def cap(usd, data):
    reserve = runners.PRICING[study.LUNA].reserve_nanos
    check(usd.is_finite() and Decimal("0.35") <= usd <= 8 and
          reserve <= usd * 10**9 <= 8 * 10**9 - total(data), "shared budget")
    return usd


def identity(data, usd):
    return dict(wheel_sha256=data["wheel_sha256"], baseline=review.compare.digest(data),
                script=study.digest(Path(__file__)), budget_usd=str(usd),
                description_before=" ".join(BASE.split()), description_after=EXPANDED,
                references=[idx for idx, _ in selected(data)])


async def run(data, wheel, directory, usd):
    key = os.environ.pop("OPENAI_API_KEY", None)
    if not key or not key.isascii() or not key.isprintable() or " " in key:
        raise ValueError("Set OPENAI_API_KEY for --api")
    source = study.identity(wheel)
    check(all(source[k] == data[k] for k in review.IDENTITY), "installation differs from baseline")
    meta = identity(data, cap(usd, data))
    directory.mkdir(mode=0o700, exist_ok=False, parents=True)
    (directory / "protocol.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    meter = study.Meter(usd, directory / "charges.jsonl", study.LUNA)
    # The frozen runner predates the follow-up. Scope the fixture change to
    # this serial one-process CLI, keeping its scoring, prompts and calls intact.
    with patch.object(study, "fixture", fixture), (directory / "trials.jsonl").open("x", encoding="utf-8") as out:
        for index, before in selected(data):
            row = await study.run_trial(before["task"], "low", before["trial"], meter, key)
            print(json.dumps(row, allow_nan=False), file=out, flush=True)
            print(index, row["task"], row["trial"], row["stop"], row["passed"],
                  f"spent + reserved USD {meter.spent / 10**9:.9f}", flush=True)
            if meter.unsettled >= 2 * meter.reserve_nanos:
                raise RuntimeError("Two pending receipts. Review spending before any further work.")
    check(source == study.identity(wheel) and meta == identity(data, usd), "source changed during follow-up")


def pairs(data, directory):
    """Recompute the pairings and CSV from a verified baseline and separate new receipts."""
    def load(name):
        text = review._file(directory / name)
        return [json.loads(line, object_pairs_hook=review.compare._object) for line in text.splitlines()]

    meta = json.loads(review._file(directory / "protocol.json"), object_pairs_hook=review.compare._object)
    usd = cap(Decimal(meta["budget_usd"]), data)
    check(meta == identity(data, usd), "follow-up identity")
    charges = review.compare._charges(dict(requested_model=study.LUNA, budget_usd=str(usd),
                                      pending_per_request_nanos=runners.PRICING[study.LUNA].reserve_nanos),
                                      load("charges.jsonl"))
    prior = selected(data)
    trials = load("trials.jsonl")
    check(len(trials) == len(prior), "follow-up count")
    output = io.StringIO()
    spent = 0
    for i, ((reference, before), after) in enumerate(zip(prior, trials), 1):
        review._row(after, before["task"], before["trial"], study.LUNA, "low")
        n = after["api_requests"]
        spent = review._usage(after, charges[:n], spent, int(usd * 10**9),
                              runners.PRICING[study.LUNA].reserve_nanos)
        del charges[:n]
        row = dict(index=i, reference=reference, task=before["task"], trial=before["trial"],
                   model=study.LUNA, effort="low")
        for label, item in (("before", before), ("after", after)):
            for key in ("tool_sequence", "read_sources", "read_status", "first_read_correct", "receipt_matched",
                        "evidence_ok", "passed", "reported", "answer_issue", "output", "stop", "api_requests",
                        "cost_nanos", "reserved_nanos"):
                value = item[key]
                row[f"{label}_{key}"] = value if isinstance(value, (str, int)) else json.dumps(value)
            row[f"{label}_description"] = meta[f"description_{label}"]
        if i == 1:
            writer = csv.DictWriter(output, fieldnames=list(row), lineterminator="\n")
            writer.writeheader()
        writer.writerow(row)
    check(not charges and sum(bool(r["reserved_nanos"]) for r in trials) < 2, "unassigned charges or interruptions")
    return output.getvalue()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--api", action="store_true")
    parser.add_argument("--wheel", type=Path)
    parser.add_argument("--budget-usd")
    args = parser.parse_args(argv)
    if (args.api != (args.wheel is not None)) or args.api != (args.budget_usd is not None):
        parser.error("Provide --api, --wheel and --budget-usd together only for a new paid run.")
    data = review.verify(args.baseline)
    if args.api:
        try:
            usd = cap(Decimal(args.budget_usd), data)
        except (InvalidOperation, ValueError):
            parser.error("Specify a new budget of at least $0.35 within the remaining $8 combined allowance.")
        asyncio.run(run(data, args.wheel, args.output, usd))
    text = pairs(data, args.output)
    path = args.output / "pairs.csv"
    if args.api:
        with path.open("x", encoding="utf-8", newline="") as out:
            out.write(text)
    else:
        check(review._file(path) == text, "paired CSV differs")
    print(f"10 verified follow-up pairs. SHA-256 {study.digest(path)}")


if __name__ == "__main__":
    main()

