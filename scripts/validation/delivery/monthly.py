"""Compare two catalog descriptions on one installed monthly report and frozen synthetic orders."""
from __future__ import annotations

import argparse
import asyncio
from decimal import Decimal
import json
import os
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

import yaml

from ..agent_eval import heldout, runners, scoring
from ..agent_eval.__main__ import digest, inputs
from ..agent_eval.tasks import MONTHLY, ROOT
from ..verify_agent_evidence import check
from .__main__ import retain

CASES = ("close-daily", "close-month", "close-partial")
ARMS = ("short", "shipped")
SEED = 20270102
OLD = ROOT / "tests/fixtures/v390a1/skills" / MONTHLY / "skill_def.md"


def schedule(rounds):
    rng = Random(SEED)
    for repeat in range(1, rounds + 1):
        tasks = list(CASES)
        rng.shuffle(tasks)
        for name in tasks:
            order = list(ARMS)
            rng.shuffle(order)
            for arm in order:
                yield name, arm, repeat


def fixture(root, name, arm):
    check(name in CASES and arm in ARMS, "unknown monthly condition")
    path = heldout.create_fixture(root, heldout.TASKS[name])
    spec = root / "skills" / MONTHLY / "skill_def.md"

    def parts(source):
        start, tail = source.read_text(encoding="utf-8").split("description: >\n", 1)
        text, end = tail.split("# Natural-language discovery hints", 1)
        return start + "description: >\n", text, "# Natural-language discovery hints" + end

    start, body, end = parts(spec)
    if arm == "short":
        body = parts(OLD)[1]
        spec.write_text(start + body + end, encoding="utf-8")
    expected = yaml.safe_load(spec.read_text(encoding="utf-8").split("---", 2)[1])["description"].strip()
    return path, expected


def observed(trace, expected):
    for c in trace.calls:
        if c["tool"] not in scoring.DISCOVERY:
            continue
        body = c["body"]
        if body.get("success") is True and body.get("connection_id") == "demo":
            for item in body.get("skills", [body.get("skill", {})]):
                if item.get("name") == MONTHLY and item.get("executable") is True:
                    check(item.get("description", "").strip() == expected, "unexpected description")
                    return True
    return False


async def run_one(cell, key=None, budget=None):
    name, arm, repeat = cell
    task = heldout.TASKS[name]
    with TemporaryDirectory(prefix="month-pair-") as tmp:
        root = Path(tmp)
        config, description = fixture(root, name, arm)
        saved = digest(root / "demo.db")
        trace = runners.Trace()
        paid, held = (budget.spent, budget.unsettled) if budget else (0, 0)
        async with runners.client_for(config) as client:
            trace.protocol = client.protocol_version
            if budget:
                try:
                    await runners.responses(task, client, trace, key, budget)
                except OSError:
                    if budget.unsettled - held != budget.reserve_nanos:
                        raise
                    trace.stop = "transport_error"
            else:
                await runners.invoke(client, trace, "list_skills", {"connection_id": task.alias})
                await runners.control(task, client, trace)
        check(digest(root / "demo.db") == saved, "fixture changed")
        ledger = root / "calls.jsonl"
        events = [json.loads(s) for s in ledger.read_text().splitlines()] if ledger.exists() else []
        row = scoring.grade(task, trace.final, trace.calls, events)
        shown = observed(trace, description)
        check(row["ledger_ok"] and row["serial"], "ledger mismatch")
        if not budget:
            check(shown and row["passed"], "control did not match")
        pending = budget.unsettled - held if budget else 0
        row.update(task=name, arm=arm, repeat=repeat, shown=shown, stop=trace.stop,
                   passed=row["passed"] and trace.stop == "completed", protocol=trace.protocol,
                   cost_nanos=budget.spent - paid - pending if budget else None,
                   reserved_nanos=pending, requests=trace.requests)
        return row, trace.final


def identity(wheel):
    base = inputs(wheel)
    base["inputs"][OLD.relative_to(ROOT).as_posix()] = digest(OLD)
    for script in ("monthly.py", "__main__.py"):
        source = Path(__file__).with_name(script)
        base["inputs"][source.relative_to(ROOT).as_posix()] = digest(source)
    return base


async def run(args):
    key = os.environ.pop("OPENAI_API_KEY", None)
    api = args.budget_usd is not None
    if api:
        check(bool(key) and key.isascii() and key.isprintable() and " " not in key
              and args.budget_usd.is_finite() and Decimal("0.35") <= args.budget_usd <= 5, "key or budget")
    else:
        check(args.rounds == 1, "one scripted round is sufficient")
    out = args.output
    meta = identity(args.wheel)
    plan = list(schedule(args.rounds))
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    meter = runners.Budget(args.budget_usd, out / "charges.jsonl") if api else None
    doc = dict(format="monthly-1", scheduled=plan, runner="api" if api else "control",
               budget_usd=str(args.budget_usd) if api else None, requested_model=runners.MODEL if api else None,
               effort="low" if api else None, **meta)
    (out / "protocol.json").write_text(json.dumps(doc, sort_keys=True, indent=2) + "\n")
    with (out / "trials.jsonl").open("x", encoding="utf-8") as fp:
        for i, cell in enumerate(plan, 1):
            if meter and (meter.unsettled >= 2 * meter.reserve_nanos or
                          meter.spent + meter.reserve_nanos > meter.limit):
                break
            row, answer = await run_one(cell, key, meter)
            print(json.dumps(row, allow_nan=False), file=fp, flush=True)
            if meter:
                retain(out, i, dict(recovered=row["recovered"], passed=row["passed"], repeat=cell[-1]),
                       answer, "selected" if args.keep_selected else "none")
            print(i, *cell, row["stop"], row["passed"], row["answer_issue"], flush=True)
    check(identity(args.wheel) == meta, "inputs changed")
    tracked = ["protocol.json", "trials.jsonl"] + (["charges.jsonl"] if api else [])
    (out / "seal.json").write_text(json.dumps({f: digest(out / f) for f in tracked}) + "\n")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--wheel", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--rounds", type=int, choices=range(1, 11), default=1)
    p.add_argument("--keep-selected", action="store_true", help="Keep selected synthetic final replies locally")
    p.add_argument("--budget-usd", type=Decimal, help="By default run only offline scripted controls")
    asyncio.run(run(p.parse_args()))


if __name__ == "__main__":
    main()
