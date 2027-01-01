"""Run the monthly description comparison in separate ephemeral Codex CLI sessions."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic

from ..agent_eval import heldout, runners, scoring
from ..agent_eval.__main__ import digest
from ..agent_eval.tasks import ROOT
from ..verify_agent_evidence import check
from . import monthly
from .__main__ import retain


def identity(wheel):
    base = monthly.identity(wheel)
    script = Path(__file__).resolve()
    base["inputs"][script.relative_to(ROOT).as_posix()] = digest(script)
    base["codex_cli"] = subprocess.check_output(["codex", "--version"], text=True).strip()
    return base


def run_one(cell):
    name, arm, repeat = cell
    with TemporaryDirectory(prefix="month-cli-") as directory:
        root = Path(directory)
        config, description = monthly.fixture(root, name, arm)
        before = {p.name: digest(p) for p in root.glob("*.db")}
        start = monotonic()
        task = heldout.TASKS[name]
        try:
            trace = runners.codex(task, config)
        except (subprocess.TimeoutExpired, RuntimeError) as error:
            if isinstance(error, RuntimeError) and not str(error).startswith("Codex exited with status "):
                raise
            check(before == {p.name: digest(p) for p in root.glob("*.db")}, "fixture changed")
            return dict(task=name, arm=arm, repeat=repeat, stop="client_error", passed=False,
                        elapsed_ms=round(1000 * (monotonic() - start))), ""
        elapsed = round(1000 * (monotonic() - start))
        check(before == {p.name: digest(p) for p in root.glob("*.db")}, "fixture changed")
        ledger = root / "calls.jsonl"
        events = [json.loads(s) for s in ledger.read_text().splitlines()] if ledger.exists() else []
        row = scoring.grade(task, trace.final, trace.calls, events)
        check(row["ledger_ok"] and row["serial"], "ledger mismatch")
        row.update(task=name, arm=arm, repeat=repeat, shown=monthly.observed(trace, description),
                   stop=trace.stop, elapsed_ms=elapsed, usage=dict(trace.usage),
                   passed=row["passed"] and trace.stop == "completed")
        return row, trace.final


def run(args):
    out = args.output
    meta = identity(args.wheel)
    plan = list(monthly.schedule(args.rounds))
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    doc = dict(format="monthly-1", scheduled=plan, runner="codex", requested_model=runners.MODEL,
               effort="low", **meta)
    (out / "protocol.json").write_text(json.dumps(doc, sort_keys=True, indent=2) + "\n")
    failures = 0
    with (out / "trials.jsonl").open("x", encoding="utf-8") as fp:
        for i, cell in enumerate(plan, 1):
            row, answer = run_one(cell)
            print(json.dumps(row, allow_nan=False), file=fp, flush=True)
            if answer and args.keep_selected:
                retain(out, i, row, answer, "selected")
            print(i, *cell, row["stop"], row["passed"], row.get("answer_issue"), flush=True)
            failures += int(row["stop"] == "client_error")
            if failures >= 2:
                break
    check(identity(args.wheel) == meta, "inputs changed")
    files = ("protocol.json", "trials.jsonl")
    (out / "seal.json").write_text(json.dumps({f: digest(out / f) for f in files}) + "\n")
    if failures:
        raise SystemExit(2)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--wheel", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--rounds", type=int, choices=range(1, 11), default=1)
    p.add_argument("--keep-selected", action="store_true")
    p.add_argument("--allow-codex", action="store_true", required=True, help="Consumes Codex quota")
    run(p.parse_args())


if __name__ == "__main__":
    main()
