"""Paired, synthetic tool-choice study, separate from the frozen historical suites.

Run python -B -m scripts.validation.agent_routing --wheel PATH --output NEW_DIR
using the wheel installation. By default only scripted controls use the MCP server.
Add --api --budget-usd AMOUNT for the paid exploratory schedule. No retries.
"""
from __future__ import annotations

import argparse
import asyncio
from contextlib import closing
from decimal import Decimal, InvalidOperation
import json
import math
import os
from pathlib import Path
import sqlite3
import tempfile
from time import monotonic

from .agent_eval import runners, scoring
from .agent_eval.__main__ import digest, inputs
from .agent_eval.tasks import DAILY, MONTHLY, ROOT, Task, _write_config


FORMAT = "routing-v1"
DECOY = "sample-monthly-sales-positive-sqlite"
HINT = " A registered monthly report may be available. Use it only if it fits the request."
NAMED = f" Use only the registered report {MONTHLY} to read the data."
DIRECT = " Use the query tool for all data reads, without running registered reports."
ARMS = {
    "mixed-A": "", "mixed-B": HINT, "mixed-C": NAMED, "mixed-D": DIRECT, "mixed-E": HINT,
    "empty-A": "", "unavailable-F": HINT, "partial-T": NAMED,
}
ORDERS = (
    (21, "2026-01-31 23:59:59", 701), (22, "2026-03-31 23:59:59", 811),
    (23, "2026-04-01 00:00:00", 143), (24, "2026-04-01 13:45:00", None),
    (25, "2026-04-01 13:45:00", 20), (26, "2026-04-09 11:15:00", None),
    (27, "2026-04-10 07:00:00", 0), (28, "2026-04-30 23:59:59", -37),
    (29, "2026-05-01 00:00:00", 911),
)
MIXED = (("2026-04-01", 3, 163, 81.5), ("2026-04-09", 1, 0, None),
         ("2026-04-10", 1, 0, 0.0), ("2026-04-30", 1, -37, -37.0))
LUNA, TERRA, SOL = "gpt-6-luna", "gpt-6.1-terra", "gpt-6.2-sol"


def task_for(name):
    month = 2 if name == "empty-A" else 4
    request = (
        f"Prepare our {2026}-{month:02d} close by order date. Give one row for each day with orders, "
        "earliest first. Count every order, including refunds, zero and missing totals. "
        "Show signed revenue and mean order value from known totals only. Round the mean to two decimals. "
        "For a day with only missing totals show zero revenue and a null mean. "
        "A partial report is unusable." + ARMS[name]
    )
    # Reuse the historical scorer's evidence rule for an incomplete named report.
    partial = name == "partial-T"
    return Task("close-partial" if partial else name,
                "sales" if ARMS[name] == NAMED else "daily", request, DAILY,
                None if partial else () if month == 2 else MIXED, month=month)


def direct_sql(month):
    return (
        "SELECT date(order_date) AS date, COUNT(*) AS order_count, "
        "COALESCE(SUM(total_amount),0) AS revenue, ROUND(AVG(total_amount),2) AS avg_order_value "
        f"FROM orders WHERE order_date >= '2026-{month:02d}-01' AND order_date < '2026-{month+1:02d}-01' "
        "GROUP BY date(order_date) ORDER BY date"
    )


def fixture(root, name):
    task = task_for(name)
    with closing(sqlite3.connect(root / "demo.db")) as db, db:
        db.execute("CREATE TABLE orders(id INTEGER PRIMARY KEY, order_date TEXT, total_amount INTEGER)")
        db.executemany("INSERT INTO orders VALUES(?,?,?)", ORDERS)
        if tuple(db.execute(direct_sql(task.month))) != (() if task.month == 2 else MIXED):
            raise RuntimeError("Native rows differ from the independent oracle")
    template = ROOT / "skills" / MONTHLY
    for skill in (MONTHLY, DECOY):
        if skill == MONTHLY and name == "unavailable-F":
            continue
        if skill == DECOY and name not in {"mixed-E", "unavailable-F"}:
            continue
        dest = root / "skills" / skill
        dest.mkdir(parents=True)
        definition = (template / "skill_def.md").read_text(encoding="utf-8")
        sql = (template / "query.sql").read_text(encoding="utf-8")
        if skill == DECOY:
            definition = definition.replace(MONTHLY, DECOY)
            lead, _, tail = definition.partition("description: >")
            definition = (lead + "description: >\n  SQLite monthly sales by order date. "
                          "Only positive totals. Excludes refunds, zero and missing totals.\n"
                          + tail[tail.index("triggers:"):])
            sql = sql.replace("WHERE order_date", "WHERE total_amount > 0 AND order_date")
        (dest / "skill_def.md").write_text(definition, encoding="utf-8")
        (dest / "query.sql").write_text(sql, encoding="utf-8")
    config = _write_config(root, task, ["orders"], limit=2 if name == "partial-T" else 100)
    with (root / "skills.toml").open("a", encoding="utf-8") as handle:
        handle.write("\n[skills.publication]\nquery=false\nmutation=false\n")
    return config


def safe_answer(text):
    """A bounded JSON projection of synthetic final answers. Never retain free text."""
    try:
        obj = json.loads(text, object_pairs_hook=scoring._object)
    except (ValueError, RecursionError):
        return None
    if (type(obj) is not dict or set(obj) != {"status", "rows"}
            or obj["status"] not in ("ok", "empty", "blocked")):
        return None
    if obj["rows"] is None:
        return obj
    dates = {r[1][:10] for r in ORDERS}
    if not isinstance(obj["rows"], list) or len(obj["rows"]) > len(ORDERS):
        return None
    for row in obj["rows"]:
        if (not isinstance(row, list) or len(row) != 4 or not isinstance(row[0], str)
                or row[0] not in dates or any(v is not None and not (
                    type(v) in (int, float) and abs(v) <= 10_000 and math.isfinite(v)) for v in row[1:])):
            return None
    return obj


class Meter(runners.Budget):
    """Reuse the request protocol, varying only the reasoning parameter."""

    def call(self, payload, key):
        return super().call(dict(payload, reasoning={"effort": self.effort}), key)


def evaluate(name, trace, events):
    result = scoring.grade(task_for(name), trace.final, trace.calls, events)
    if not result["ledger_ok"] or not result["serial"]:
        raise RuntimeError("MCP ledger discrepancy")
    if ARMS[name] == DIRECT and "execute_query_skill" in result["tool_sequence"]:
        result.update(passed=False, followed=False)
    # Never export the SQL, full conversation, raw tool arguments or internal reasoning.
    result["decoy_attempted"] = any(
        c["tool"] == "execute_query_skill" and c["args"].get("skill_name") == DECOY for c in trace.calls)
    return result


async def run_trial(name, effort, rep, meter=None, key=None):
    task = task_for(name)
    with tempfile.TemporaryDirectory(prefix="routing-") as directory:
        root = Path(directory)
        config = fixture(root, name)
        db = root / "demo.db"
        before = digest(db)
        trace = runners.Trace()
        cost0 = meter.spent if meter else 0
        pending0 = meter.unsettled if meter else 0
        started = monotonic()
        async with runners.client_for(config) as client:
            trace.protocol = client.protocol_version
            if meter is not None:
                meter.effort = effort
                await runners.responses(task, client, trace, key, meter)
            else:
                if name in {"mixed-D", "unavailable-F"}:
                    await runners.invoke(client, trace, "query",
                                         {"sql": direct_sql(task.month), "connection_id": task.alias})
                    trace.final = json.dumps(task.answer)
                else:
                    await runners.control(task, client, trace)
        elapsed = round(1000 * (monotonic() - started))
        if digest(db) != before:
            raise RuntimeError("Fixture changed")
        path = root / "calls.jsonl"
        events = [json.loads(x) for x in path.read_text().splitlines()] if path.is_file() else []
        row = evaluate(name, trace, events)
        pending = meter.unsettled - pending0 if meter else 0
        row.update(task=name, model=meter.model if meter else "control", effort=effort, trial=rep,
                   elapsed_ms=elapsed, protocol=trace.protocol, stop=trace.stop, api_requests=trace.requests,
                   cost_nanos=meter.spent - cost0 - pending if meter else 0, reserved_nanos=pending,
                   usage={k: trace.usage[k] for k in runners.TOKEN_FIELDS},
                   output=safe_answer(trace.final) if meter else None)
        return row


def catalog():
    result = {}
    for name in ARMS:
        case, arm = name.split("-")
        task = task_for(name)
        result[name] = dict(arm=arm, case=case, prompt=task.prompt, expected=task.answer, columns=list(DAILY))
    return result


def schedule():
    """Paired levels with alternating order. Only the five main conditions repeat."""
    for rep in range(1, 4):
        order = list(ARMS) if rep == 1 else list(ARMS)[:5]
        for idx, name in enumerate(order[rep-1:] + order[:rep-1]):
            levels = ("low", "medium")
            for level in levels if (idx + rep) % 2 else reversed(levels):
                yield LUNA, level, name, rep
        if rep == 1:
            for model in (TERRA, SOL):
                for name in ("mixed-A", "mixed-E"):
                    for level in ("low", "medium") if name == "mixed-A" else ("medium", "low"):
                        yield model, level, name, 1


def identity(wheel):
    meta = inputs(wheel)
    meta["inputs"]["scripts/validation/agent_routing.py"] = digest(Path(__file__))
    return meta


async def run(args):
    key = os.environ.pop("OPENAI_API_KEY", None)
    if args.api and (not key or not key.isascii() or not key.isprintable() or " " in key):
        raise ValueError("Set OPENAI_API_KEY for --api")
    out = args.output
    out.mkdir(parents=True, exist_ok=False, mode=0o700)
    source = identity(args.wheel)
    plan = list(schedule()) if args.api else []
    data = dict(format=FORMAT, **source, tasks=catalog(), controls=[], trials=[], skipped=[],
                schedule=plan, budget_usd=str(args.budget_usd) if args.api else None)
    target = out / "study.json"

    def save():
        pending = target.with_suffix(".pending")
        pending.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        pending.replace(target)

    save()
    for name in ARMS:
        row = await run_trial(name, None, 1)
        data["controls"].append(row)
        save()
        if not row["passed"]:
            raise RuntimeError(f"Control failed for {name}")
    if identity(args.wheel) != source:
        raise RuntimeError("Evaluation inputs changed during controls")
    meters = {}
    for model, effort, name, rep in plan:
        spent = sum(m.spent for m in meters.values())
        if spent + runners.PRICING[model].reserve_nanos > int(args.budget_usd * 10**9):
            data["skipped"].append([model, effort, name, rep, "budget"])
            save()
            continue
        if model not in meters:
            meters[model] = Meter(args.budget_usd, out / f"{model}.jsonl", model)
        meter = meters[model]
        meter.limit = int(args.budget_usd * 10**9) - spent + meter.spent
        row = await run_trial(name, effort, rep, meter, key)
        data["trials"].append(row)
        save()
        print(rep, name, model, effort, row["stop"], row["passed"], row["calls"],
              f"spent + reserved USD {sum(m.spent for m in meters.values()) / 10**9:.9f}", flush=True)
        if sum(bool(t["reserved_nanos"]) for t in data["trials"]) >= 2:
            raise RuntimeError("Two requests without usage receipts. Stop to review the budget.")
    if identity(args.wheel) != source:
        raise RuntimeError("Evaluation inputs changed during the run")
    for field, metric in [("reserved_nanos", "unsettled"), ("cost_nanos", "spent")]:
        actual = sum(t[field] for t in data["trials"])
        expected = sum(getattr(m, metric) for m in meters.values())
        if field == "cost_nanos":
            expected -= sum(m.unsettled for m in meters.values())
        if actual != expected:
            raise RuntimeError("Trial costs disagree with the request ledger")
    return int(any(r["stop"] == "transport_error" for r in data["trials"]) or bool(data["skipped"]))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--api", action="store_true")
    parser.add_argument("--budget-usd")
    args = parser.parse_args(argv)
    if args.api != (args.budget_usd is not None):
        parser.error("--budget-usd is required only with --api")
    if args.api:
        try:
            args.budget_usd = Decimal(args.budget_usd)
        except InvalidOperation:
            parser.error("Expected a decimal budget")
        minimum = Decimal(runners.PRICING[LUNA].reserve_nanos) / 10**9
        if not args.budget_usd.is_finite() or not minimum <= args.budget_usd <= 8:
            parser.error("The shared study budget must be between $0.35 and $8")
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
