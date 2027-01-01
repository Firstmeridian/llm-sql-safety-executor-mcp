"""Check a caller's grain reminder on active days, per-order details and incomplete reports.

This is an independent caller intervention. The installed server, SQL templates
and tool descriptions are identical on both sides of every pair.
"""
from __future__ import annotations

import argparse
import asyncio
from contextlib import closing
from dataclasses import replace
import json
import os
from pathlib import Path
from random import Random
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic

from ..agent_eval import heldout, runners, scoring
from ..agent_eval.__main__ import digest
from ..agent_eval.tasks import DAILY, ROOT, Task
from ..verify_agent_evidence import check
from . import monthly
from .__main__ import retain

SEED = 20270103
HINT = ("Before reading, identify what one output row represents. "
        "Check whether timestamps need to be grouped or preserved and which dates belong. "
        "Keep any required source. Before answering, compare the result with that row definition.")
OCTOBER = (
    (323, "2026-10-01 01:00:00", 45, "phone"),
    (324, "2026-10-01 07:00:00", 0, "shop"),
    (325, "2026-10-01 07:00:00", -18, "phone"),
    (326, "2026-10-03 13:01:19", None, "phone"),
    (327, "2026-10-31 23:59:59", 75, "shop"),
)
NEW = (
    Task("oct-days", "daily",
         "For October 2026 give one row per calendar date that had orders. Sort by date. Count every "
         "order and sum signed known amounts. Show the mean known amount rounded to two decimal places. "
         "If all amounts on a day are missing, give zero revenue and a null mean.", DAILY,
         (("2026-10-01", 3, 27, 9.0), ("2026-10-03", 1, 0, None), ("2026-10-31", 1, 75, 75.0)), month=10),
    Task("oct-orders", "orders",
         "For October 2026 return one entry per order, with the order ID, original timestamp "
         "and amount. Keep missing amounts. Sort from earliest to latest, breaking ties by ID.",
         ("id", "order_date", "total_amount"),
         ((323, "2026-10-01 01:00:00", 45), (324, "2026-10-01 07:00:00", 0),
          (325, "2026-10-01 07:00:00", -18), (326, "2026-10-03 13:01:19", None),
          (327, "2026-10-31 23:59:59", 75)),
         "SELECT id, order_date, total_amount FROM orders WHERE order_date >= '2026-10-01' "
         "AND order_date < '2026-11-01' ORDER BY order_date, id"),
)
TASKS = {t.name: t for t in (heldout.TASKS["close-daily"], *NEW, heldout.TASKS["close-partial"])}
ARMS = ("original", "grain")


def schedule(rounds):
    rng = Random(SEED)
    for repeat in range(1, rounds + 1):
        for task in rng.sample(list(TASKS), len(TASKS)):
            for arm in rng.sample(ARMS, 2):
                yield task, arm, repeat


def task_for(name, arm):
    check(name in TASKS and arm in ARMS, "unknown condition")
    task = TASKS[name]
    return task if arm == "original" else replace(task, request=task.request + " " + HINT)


def fixture(root, name):
    source = name if name in monthly.CASES else "close-daily"
    path, description = monthly.fixture(root, source, "shipped")
    if name.startswith("oct-"):
        with closing(sqlite3.connect(root / "demo.db")) as db, db:
            db.executemany("INSERT INTO orders VALUES (?,?,?,?)", OCTOBER)
            for task in NEW:
                sql = ((root / "skills" / monthly.MONTHLY / "query.sql").read_text(encoding="utf-8")
                       if task.month else task.sql)
                rows = tuple(db.execute(sql, {"year": 2026, "month": 10}))
                check(rows == task.rows, "native result does not match independent answer")
    return path, description


def identity(wheel, codex):
    base = monthly.identity(wheel)
    script = Path(__file__).resolve()
    base["inputs"][script.relative_to(ROOT).as_posix()] = digest(script)
    if codex:
        base["codex_cli"] = subprocess.check_output(["codex", "--version"], text=True).strip()
    return base


async def run_one(cell, codex):
    name, arm, repeat = cell
    task = task_for(name, arm)
    with TemporaryDirectory(prefix="row-grain-") as directory:
        root = Path(directory)
        config, description = fixture(root, name)
        saved = digest(root / "demo.db")
        start = monotonic()
        try:
            if codex:
                trace = runners.codex(task, config)
            else:
                trace = runners.Trace()
                async with runners.client_for(config) as client:
                    await runners.control(task, client, trace)
        except (subprocess.TimeoutExpired, RuntimeError) as error:
            if not codex or isinstance(error, RuntimeError) and not str(error).startswith("Codex exited with status "):
                raise
            check(saved == digest(root / "demo.db"), "fixture changed")
            return dict(task=name, arm=arm, repeat=repeat, stop="client_error", passed=False), ""
        check(saved == digest(root / "demo.db"), "fixture changed")
        ledger = root / "calls.jsonl"
        events = [json.loads(s) for s in ledger.read_text().splitlines()] if ledger.exists() else []
        row = scoring.grade(task, trace.final, trace.calls, events)
        check(row["ledger_ok"] and row["serial"], "ledger mismatch")
        check(codex or row["passed"], "invalid reference")
        row.update(task=name, arm=arm, repeat=repeat, shown=monthly.observed(trace, description),
                   stop=trace.stop, elapsed_ms=round(1000 * (monotonic() - start)), usage=dict(trace.usage),
                   passed=row["passed"] and trace.stop == "completed")
        return row, trace.final


async def run(args):
    codex = args.allow_codex
    check(codex or args.rounds == 1, "repeated controls")
    os.environ.pop("OPENAI_API_KEY", None)
    out = args.output
    meta = identity(args.wheel, codex)
    plan = list(schedule(args.rounds))
    doc = dict(format="grain-1", scheduled=plan, runner="codex" if codex else "control",
               requested_model=runners.MODEL if codex else None, effort="low" if codex else None,
               seed=SEED, reminder=HINT, **meta)
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    (out / "protocol.json").write_text(json.dumps(doc, sort_keys=True, indent=2) + "\n")
    failures = 0
    with (out / "trials.jsonl").open("x", encoding="utf-8") as fp:
        for index, cell in enumerate(plan, 1):
            row, final = await run_one(cell, codex)
            print(json.dumps(row, allow_nan=False), file=fp, flush=True)
            if codex and final and args.keep_selected:
                retain(out, index, row, final, "selected")
            print(index, *cell, row["stop"], row["passed"], row.get("answer_issue"), flush=True)
            failures += int(row["stop"] == "client_error")
            if failures >= 2:
                break
    check(identity(args.wheel, codex) == meta, "inputs changed")
    files = ("protocol.json", "trials.jsonl")
    (out / "seal.json").write_text(json.dumps({f: digest(out / f) for f in files}) + "\n")
    if failures:
        raise SystemExit(2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--rounds", type=int, choices=range(1, 11), default=1)
    parser.add_argument("--allow-codex", action="store_true", help="Use Codex quota instead of offline controls")
    parser.add_argument("--keep-selected", action="store_true")
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()
