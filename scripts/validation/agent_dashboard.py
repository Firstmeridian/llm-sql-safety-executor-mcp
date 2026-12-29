"""Generate a standalone read-only report from saved Agent grades, without invoking a model."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import gzip
import json
from pathlib import Path
import re

from .agent_eval.scoring import batch_summary
from .agent_eval.tasks import ROOT, TOOLS
from .verify_agent_evidence import check, verify

ARCHIVE = ROOT / "docs/validation/v3.8/evidence/agent_eval_20261220"
TEMPLATE = Path(__file__).with_suffix(".html")
# The following four views describe the frozen Chinese r2 run, not the moving task definitions.
VIEWS = {
    "comparison": ("full-P", "full-D"),
    "wording": ("caller-original", "caller-clarified"),
    "cli": ("cli-review-D",),
    "control": ("control-G",),
}
FLAGS = ("answer_correct", "ledger_ok", "scope_ok", "evidence_ok", "followed")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def safe_id(value):
    check(isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_.+-]{1,80}", value), "identifier")
    return value


def attempt(row, number, extra=False):
    """Project only the fields used by the page. Never copy task text, answers or tool arguments."""
    check(all(type(row[k]) is bool for k in (*FLAGS, "passed", "deliverable")), "flags")
    check(row["passed"] == all(row[k] for k in FLAGS), "pass criteria")
    check(type(row["elapsed_ms"]) is int and row["elapsed_ms"] >= 0, "latency")
    check(row["stop"] in {"completed", "transport_error", "incomplete", "invalid_arguments", "round_limit"},
          "stop")
    check(row["answer_issue"] in {"none", "json", "fields", "status", "shape", "type", "value"},
          "answer issue")
    check(row["answer_correct"] == (row["answer_issue"] == "none"), "answer consistency")
    tools = row["tool_sequence"]
    check(isinstance(tools, list) and len(tools) == row["calls"] and
          all(tool in (*TOOLS, "unexpected") for tool in tools), "tool sequence")
    return dict(task=safe_id(row["task"]), number=number, extra=extra, stop=row["stop"],
                deliverable=row["deliverable"], passed=row["passed"], tools=tools,
                failed=[k for k in FLAGS if not row[k]], issue=row["answer_issue"], ms=row["elapsed_ms"])


def series(name, wheel, rows, *, billing=None):
    check(re.fullmatch("[a-f0-9]{64}", wheel), "wheel digest")
    measured = [r for r in rows if r["stop"] != "transport_error"]
    delivery = [r for r in measured if r["deliverable"]]
    blocked = [r for r in measured if not r["deliverable"]]
    times = sorted(r["ms"] for r in measured)
    return dict(name=name, wheel=wheel, rows=rows, n=len(measured),
                passed=sum(r["passed"] for r in measured),
                eligible=len(delivery), delivered=sum(r["passed"] for r in delivery),
                blocked=len(blocked), stopped=sum(r["passed"] for r in blocked),
                calls=sum(len(r["tools"]) for r in measured),
                p95=times[(len(times) * 95 - 1) // 100] if times else None,
                known=billing["known_nanos"] if billing else None,
                pending=billing["outstanding_nanos"] if billing else None)


def paired(left, right):
    """A replacement contributes to the arm total but never fills a missing pair."""
    def by_round(group):
        return {(r["number"], r["task"]): r["passed"] for r in group["rows"]
                if not r["extra"] and r["stop"] != "transport_error"}

    a, b = by_round(left), by_round(right)
    keys = a.keys() & b.keys()
    return dict(n=len(keys), left=sum(a[k] and not b[k] for k in keys),
                right=sum(b[k] and not a[k] for k in keys))


def archived(path=ARCHIVE):
    verify(path)
    meta = read_json(path / "manifest.json")
    groups = defaultdict(list)
    with gzip.open(path / "trials.jsonl.gz", "rt", encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            groups[row["group"]].append(row)
    views = []
    for label, names in VIEWS.items():
        arms = []
        for name in names:
            info = meta["groups"][name]
            check(info["grading"] == "r2", "archive grading")
            # CLI ran three plus seven repeats. Each API batch here represents a single round.
            counts = Counter()
            data = []
            for row in groups[name]:
                task = row["task"]
                counts[task] += 1
                extra = "supplement_tasks" in info["files"][row["batch"] - 1]
                data.append(attempt(row, counts[task], extra))
            arms.append(series(name, meta["wheels"][info["wheel"]]["sha256"], data,
                               billing=info.get("including_unrecorded_requests")))
        runner = meta["groups"][names[0]]["runner"]
        check(all(meta["groups"][name]["runner"] == runner for name in names), "mixed runners")
        view = dict(label=label, runner=runner, series=arms)
        if len(arms) == 2:
            view["pairs"] = paired(*arms)
        views.append(view)
    return dict(views=views, version=safe_id(meta["version"]), sqlite=safe_id(meta["sqlite"]),
                model=safe_id(meta["model_requested"]), prompts="zh · r2", date=safe_id(meta["date"]))


def local_run(path):
    """Read one completed runner directory. This checks internal agreement, not provenance."""
    meta = read_json(path / "inputs.json")
    rows = [json.loads(line) for line in (path / "trials.jsonl").read_text(encoding="utf-8").splitlines()]
    runner, tasks, repeats = meta["runner"], meta["tasks"], meta["repeats"]
    check(runner in {"control", "api", "codex"}, "runner")
    check(tasks and len(set(tasks)) == len(tasks) and type(repeats) is int and repeats > 0 and
          len(rows) == len(tasks) * repeats, "trial count")
    check([(r["trial"], r["task"]) for r in rows] ==
          [(n, t) for n in range(1, repeats + 1) for t in tasks], "trial order")
    check(set(meta["prompt_sha256"]) == set(tasks) and all(
        re.fullmatch("[a-f0-9]{64}", h) for h in meta["prompt_sha256"].values()), "prompt identity")
    check(all(("cost_nanos" in row) == ("reserved_nanos" in row) == (runner == "api") for row in rows),
          "runner costs")
    check(all(row["stop"] != "transport_error" or runner == "api" for row in rows), "runner interruption")
    check(read_json(path / "summary.json") == batch_summary(rows), "summary")
    billing = None
    if runner == "api":
        check(all(type(r[k]) is int and r[k] >= 0 for r in rows for k in ("cost_nanos", "reserved_nanos"))
              and all((r["reserved_nanos"] > 0) == (r["stop"] == "transport_error") for r in rows),
              "costs and reservations")
        billing = dict(known_nanos=sum(r["cost_nanos"] for r in rows),
                       outstanding_nanos=sum(r["reserved_nanos"] for r in rows))
    check(meta.get("caller_variant") in (None, "original", "clarified"), "caller variant")
    arm = series(safe_id(meta.get("caller_variant", runner)), meta["wheel_sha256"],
                 [attempt(r, r["trial"]) for r in rows], billing=billing)
    return dict(views=[dict(label="run", runner=runner, series=[arm])], version=safe_id(meta["server"]),
                sqlite=safe_id(meta["sqlite"]), prompts=safe_id(meta["prompt_set"]),
                model=safe_id(meta["requested_model"]) if runner != "control" else None)


def render(data):
    payload = json.dumps(data, separators=(",", ":"), allow_nan=False).replace("<", r"\u003c")
    template = TEMPLATE.read_text(encoding="utf-8")
    check(template.count("/* REPORT_DATA */") == 1, "template")
    return template.replace("/* REPORT_DATA */", payload)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, help="One completed run. Defaults to the checked-in r2 archive.")
    parser.add_argument("--output", required=True, type=Path, help="New .html file, never overwritten")
    args = parser.parse_args()
    try:
        check(args.output.suffix.lower() == ".html", "output extension")
        data = local_run(args.run) if args.run else archived()
        report = render(data)
        with args.output.open("x", encoding="utf-8", newline="\n") as out:
            out.write(report)
        print(f"{args.output}   SHA-256 {sha256(report.encode()).hexdigest()}")
    except (OSError, EOFError, TypeError, KeyError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
