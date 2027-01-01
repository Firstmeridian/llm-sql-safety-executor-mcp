"""Run from the checkout with the installed wheel's Python, not a live deployment."""
from __future__ import annotations

import argparse
import asyncio
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import sysconfig
import tempfile
from time import monotonic
from zipfile import ZipFile

from . import heldout
from .runners import Budget, MODEL, PRICING, TOKEN_FIELDS, Trace, client_for, codex, control, responses
from .scoring import batch_summary, grade
from .tasks import MONTHLY, PROMPT_SET, ROOT, SMOKE, TASKS, create_fixture


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def inputs(wheel):
    import sql_safety_executor
    from sql_safety_executor.database.errors import MINIMUM_SQLITE_VERSION
    if sqlite3.sqlite_version_info < MINIMUM_SQLITE_VERSION:
        raise ValueError("Use a supported SQLite build")
    package = Path(sql_safety_executor.__file__).resolve().parent
    if package.parent != Path(sysconfig.get_path("purelib")).resolve():
        raise ValueError("Install the wheel in a fresh virtual environment")
    isolated = json.loads(subprocess.check_output(
        [sys.executable, "-BI", "-c",
         "import json, sqlite3, sql_safety_executor as p; print(json.dumps([p.__file__, sqlite3.sqlite_version]))"],
        text=True,
    ))
    if Path(isolated[0]).resolve().parent != package or isolated[1] != sqlite3.sqlite_version:
        raise ValueError("The isolated MCP process must load the same installation and runtime")
    with ZipFile(wheel) as bundle:
        names = [n for n in bundle.namelist() if n.startswith("sql_safety_executor/") and not n.endswith("/")]
        if ("sql_safety_executor/__init__.py" not in names or
                any((package.parent / name).read_bytes() != bundle.read(name) for name in names)):
            raise ValueError("Installed package differs from wheel")
    source = Path(__file__).resolve().parent
    files = [*source.glob("*.py"), source.parent / "agent_task_boundaries.py",
             ROOT / "skills" / MONTHLY / "skill_def.md", ROOT / "skills" / MONTHLY / "query.sql"]
    return {"wheel_sha256": digest(wheel), "server": sql_safety_executor.__version__,
            "python": sys.version.split()[0], "sqlite": sqlite3.sqlite_version,
            "packages": {p: version(p) for p in ("fastmcp", "mcp", "sqlglot")},
            "inputs": {str(p.relative_to(ROOT)): digest(p) for p in sorted(files)}}


async def trial(task, runner, key=None, budget=None, fixture=create_fixture):
    with tempfile.TemporaryDirectory(prefix="sql-task-") as directory:
        root = Path(directory)
        config = fixture(root, task)
        before = {p.name: digest(p) for p in root.glob("*.db")}
        trace = Trace()
        paid_before = budget.spent if budget else 0
        pending_before = budget.unsettled if budget else 0
        start = monotonic()
        if runner == "codex":
            trace = codex(task, config)
        else:
            async with client_for(config) as client:
                trace.protocol = client.protocol_version
                if runner == "control":
                    await control(task, client, trace)
                elif runner == "api" and key and budget:
                    await responses(task, client, trace, key, budget)
                else:
                    raise ValueError("Missing API credentials or budget")
        elapsed = round((monotonic() - start) * 1000)
        if before != {p.name: digest(p) for p in root.glob("*.db")}:
            raise RuntimeError("Read-only fixture changed")
        path = root / "calls.jsonl"
        events = [json.loads(line) for line in path.read_text().splitlines()] if path.is_file() else []
        result = grade(task, trace.final, trace.calls, events)
        if not result["ledger_ok"]:
            raise RuntimeError("Trace does not match the MCP server call ledger")
        result.update(task=task.name, mode=task.mode, elapsed_ms=elapsed, protocol=trace.protocol,
                      stop=trace.stop,
                      usage={k: trace.usage[k] for k in TOKEN_FIELDS})
        if runner == "codex":
            result["usage"]["cache_write_tokens"] = None  # not reported by CLI
        if budget:
            pending = budget.unsettled - pending_before
            result.update(cost_nanos=budget.spent - paid_before - pending, reserved_nanos=pending,
                          api_requests=trace.requests)
        return result


async def main(args, *, caller_tasks=None):
    fixture = heldout.create_fixture if args.heldout else create_fixture
    if caller_tasks is None:
        suite = heldout.TASKS if args.heldout else TASKS
        names = args.tasks or (suite if args.all or args.heldout else SMOKE)
        tasks = {name: suite[name] for name in names}
    else:
        tasks = caller_tasks
    key = os.environ.pop("OPENAI_API_KEY", None)
    if args.runner != "api":
        key = None
    if args.runner == "api" and (not key or not key.isascii() or not key.isprintable() or " " in key):
        # http.client can include a malformed header's value in its exception.
        raise ValueError("Set OPENAI_API_KEY to a printable ASCII token without whitespace")
    identity = inputs(args.wheel)
    # Preserve the exact prompt identity even if a later call is interrupted.
    metadata = {**identity, "runner": args.runner, "tasks": list(tasks), "repeats": args.repeats,
                "prompt_set": heldout.PROMPT_SET if args.heldout else PROMPT_SET,
                "prompt_sha256": {k: sha256(t.prompt.encode()).hexdigest() for k, t in tasks.items()}}
    if caller_tasks is not None:
        metadata["caller_variant"] = args.variant
    if args.runner != "control":
        metadata.update(requested_model=args.model or MODEL, effort="low")
    if args.runner == "codex":
        metadata["codex"] = subprocess.check_output(["codex", "--version"], text=True).strip()
    out = args.output
    out.mkdir(parents=True, exist_ok=False, mode=0o700)
    budget = Budget(args.budget_usd, out / "charges.jsonl", args.model) if key else None
    if budget:
        metadata["budget_usd"] = str(args.budget_usd)
        metadata["pending_per_request_nanos"] = budget.reserve_nanos

    def save(name, obj):
        (out / name).write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    save("inputs.json", metadata)
    records = []
    with (out / "trials.jsonl").open("x", encoding="utf-8") as output:
        for rep in range(1, args.repeats + 1):
            for name, task in tasks.items():
                row = await trial(task, args.runner, key, budget, fixture)
                row["trial"] = rep
                print(json.dumps(row), file=output, flush=True)
                outcome = "pass" if row["passed"] else "miss"
                print(rep, name, outcome if row["stop"] == "completed" else row["stop"], row["calls"], "calls",
                      f"USD incl. reservations {budget.spent / 10**9:.9f}" if budget else "", flush=True)
                records.append(row)
                if budget and budget.unsettled >= 2 * budget.reserve_nanos:
                    raise RuntimeError("Two API requests have no usage receipt. Stop and verify the budget.")
    if inputs(args.wheel) != identity:
        raise RuntimeError("Wheel or evaluation inputs changed during the run")
    stats = batch_summary(records)
    if budget and (sum(r["cost_nanos"] + r["reserved_nanos"] for r in records) != budget.spent
                   or sum(r["reserved_nanos"] for r in records) != budget.unsettled):
        raise RuntimeError("Trial costs disagree with the request ledger")
    save("summary.json", stats)
    print(json.dumps(stats["all"]))
    # Live behavior is a measurement. Failed scripted controls invalidate the run.
    if stats["unmeasured"]:
        return 2
    return int(args.runner == "control" and not all(r["passed"] for r in records))


def _usd(value):
    try:
        return Decimal(value)
    except InvalidOperation:
        raise argparse.ArgumentTypeError("Expected a decimal USD amount") from None


def parse_args(argv=None, *, caller_variants=()):
    description = ("Run one English caller wording comparison block against an installed wheel. "
                   "The default control makes no model calls.") if caller_variants else __doc__
    parser = argparse.ArgumentParser(description=description)
    runners = ["control", "api"] if caller_variants else ["control", "codex", "api"]
    parser.add_argument("--runner", choices=runners, default="control")
    parser.add_argument("--model", choices=PRICING, help=f"API runner only. Default {MODEL}")
    parser.add_argument("--wheel", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path, help="New directory for sanitized metrics")
    if caller_variants:
        parser.add_argument("--variant", choices=caller_variants, required=True)
        parser.set_defaults(repeats=1, tasks=None, heldout=False)
    else:
        selection = parser.add_mutually_exclusive_group()
        selection.add_argument("--tasks", nargs="+", metavar="TASK",
                               help="Select named tasks within the chosen set. Default is six en-v1 smoke tasks.")
        selection.add_argument("--all", action="store_true", help="Run every en-v1 task")
        parser.add_argument("--heldout", action="store_true",
                            help="Run all en-heldout-v1 tasks or a subset named with --tasks")
        parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--budget-usd", type=_usd, help="Required per API run, at most $20")
    args = parser.parse_args(argv)
    if args.heldout and args.all:
        parser.error("--heldout selects a separate task set from --all")
    suite = heldout.TASKS if args.heldout else TASKS
    if args.tasks and any(name not in suite for name in args.tasks):
        parser.error("Choose tasks from the selected set: " + ", ".join(suite))
    if args.model is not None and args.runner != "api":
        parser.error("--model is only available for --runner api")
    if bool(args.budget_usd is not None) != (args.runner == "api"):
        parser.error("--budget-usd is required only for --runner api")
    if args.runner == "api":
        args.model = args.model or MODEL
        minimum = Decimal(PRICING[args.model].reserve_nanos) / 10**9
        if not args.budget_usd.is_finite() or not minimum <= args.budget_usd <= Decimal(20):
            parser.error(f"{args.model} requires a finite ${minimum} to $20 budget")
    if args.repeats < 1 or args.tasks and len(set(args.tasks)) != len(args.tasks):
        parser.error("Choose a positive repeat count and distinct tasks")
    return args


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(parse_args())))
