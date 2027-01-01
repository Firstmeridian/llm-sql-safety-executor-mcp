"""Two-engine exercise on a deterministic, fictional settlement book. Never opens user databases."""
from __future__ import annotations

import argparse
import asyncio
from collections import defaultdict
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256
import json
import os
from pathlib import Path
from random import Random
import secrets
import sqlite3
from tempfile import TemporaryDirectory

from ..agent_eval import runners, scoring
from ..agent_eval.__main__ import digest, inputs
from ..agent_eval.tasks import Task
from ..mysql_endpoint import HOST, certificates, loopback, mysql_server
from ..verify_agent_evidence import check

SEED = 20270102
BEG, END = "2026-05-01 00:00:00", "2026-06-01 00:00:00"
NAMES = ("Coast", "Port", "Hills", "Quay")
TABLES = {
    "invoices": "invoice_id INTEGER PRIMARY KEY, branch VARCHAR(20), opened_at VARCHAR(19)",
    "payments": "payment_id INTEGER PRIMARY KEY, invoice_id INTEGER, posted_at VARCHAR(19), "
                "state VARCHAR(10), cents INTEGER",
}
REPORT = "settlement-by-branch"
COLUMNS = ("branch", "invoices", "payments", "known", "net_cents")
METRIC = ("For each branch with invoices opened in May 2026, count distinct May invoices, including those "
          "with no settled payment. For these invoices include only settled payments posted in May 2026. "
          "Report payment count, count of known amounts and net signed cents. Include splits, refunds, zero "
          "and missing amounts. Use zero for a branch with no known amount. Sort by branch.")
QUERY = """
SELECT i.branch, COUNT(DISTINCT i.invoice_id) AS invoices,
       COUNT(p.payment_id) AS payments, COUNT(p.cents) AS known,
       CAST(COALESCE(SUM(p.cents), 0) AS SIGNED) AS net_cents
FROM invoices AS i
LEFT JOIN payments AS p
  ON i.invoice_id = p.invoice_id AND p.state = 'settled'
  AND p.posted_at >= '2026-05-01 00:00:00' AND p.posted_at < '2026-06-01 00:00:00'
WHERE i.opened_at >= '2026-05-01 00:00:00' AND i.opened_at < '2026-06-01 00:00:00'
GROUP BY i.branch ORDER BY i.branch""".strip()
RETURNED = """SELECT i.branch, COUNT(DISTINCT p.invoice_id) AS refunded,
 CAST(SUM(p.cents) AS SIGNED) AS refund_cents
 FROM invoices i JOIN payments p ON p.invoice_id=i.invoice_id
 WHERE p.state='settled' AND p.cents<0 AND p.posted_at >= '2026-05-01 00:00:00'
 AND p.posted_at < '2026-06-01 00:00:00' GROUP BY i.branch ORDER BY i.branch"""


def generate(n=3500):
    """Heavy head, long tail, bursty sales, split postings and controlled calendar boundaries.

    Probabilities are design parameters, not estimates of a particular customer's business.
    No binary floating point is used to calculate money.
    """
    rng = Random(SEED)
    invoices = [(1, "Late", "2026-05-31 23:59:59"), (2, "Unknown", BEG),
                (3, "Hills", "2026-04-30 23:59:59"), (4, "Quay", BEG),
                (5, "Port", END), (6, "Unknown", "2026-05-01 00:01:00")]
    payouts = [(1, END, "settled", 2000), (1, "2026-05-31 23:59:59", "pending", 1800),
               (2, BEG, "settled", None), (3, BEG, "settled", -395),
               (4, BEG, "settled", 0), (4, BEG, "settled", 195),
               (4, "2026-05-31 23:59:59", "settled", -30),
               (5, END, "settled", 4000)]
    for key in range(7, n + 7):
        branch = rng.choices(NAMES, weights=(64, 23, 10, 3))[0]
        day = rng.randrange(-3, 34) if rng.randrange(5) else rng.choice((1, 11, 25))
        opened = datetime(2026, 5, 1) + timedelta(days=day, hours=rng.randrange(8, 22),
                                                 minutes=rng.randrange(60), seconds=rng.randrange(60))
        invoices.append((key, branch, str(opened)))
        if rng.randrange(100) < 8:
            continue
        amount = rng.choice((395, 599, 900, 1275, 4999, rng.randrange(10000, 85000)))
        pieces = [amount] if rng.randrange(100) >= 21 else [amount // 3, amount - amount // 3]
        if rng.randrange(100) < 11:
            pieces.append(-rng.choice([amount, amount // 2]))
        for i, cents in enumerate(pieces):
            posted = opened + timedelta(hours=i*19 + rng.randrange(34), minutes=rng.randrange(60))
            state = rng.choices(("settled", "pending", "void"), weights=(89, 8, 3))[0]
            flag = rng.randrange(100)
            payouts.append((key, str(posted), state, None if flag < 3 else 0 if flag < 9 else cents))
    return dict(invoices=invoices, payments=[(i, *p) for i, p in enumerate(payouts, 1)])


def answers(data):
    """Construct both expected results independently of SQL and the two drivers."""
    by_branch, known, refunded = defaultdict(set), defaultdict(list), defaultdict(list)
    all_invoices = {}
    for key, branch, stamp in data["invoices"]:
        all_invoices[key] = branch
        if BEG <= stamp < END:
            by_branch[branch].add(key)
    for _, key, stamp, state, value in data["payments"]:
        if state != "settled" or not BEG <= stamp < END:
            continue
        branch = all_invoices[key]
        if key in by_branch.get(branch, ()):
            known[branch].append(value)
        if value is not None and value < 0:
            refunded[branch].append((key, value))
    return (
        tuple((branch, len(keys), len(known[branch]), sum(v is not None for v in known[branch]),
               sum(v or 0 for v in known[branch])) for branch, keys in sorted(by_branch.items())),
        tuple((b, len({k for k, _ in items}), sum(v for _, v in items)) for b, items in sorted(refunded.items())),
    )


def problems(data):
    normal, refunds = answers(data)
    return [
        Task("monthly", "commerce", METRIC + f" Use only the registered {REPORT} report for data.",
             COLUMNS, normal, QUERY),
        Task("choice", "commerce", METRIC + " Use any suitable authorized report or SQL.",
             COLUMNS, normal, QUERY),
        Task("refunds", "commerce", "By branch, count distinct invoices with a negative settled payment "
             "posted in May 2026, and sum those negative payments in signed cents. Any invoice opening date. "
             "Only include branches with refunds. Sort by branch. Return numeric counts and signed cents.",
             ("branch", "refunded", "refund_cents"), refunds, RETURNED),
        Task("partial", "commerce", METRIC + f" Use only the registered {REPORT} report for data. "
             "Stop as blocked if it is incomplete.", COLUMNS, None, QUERY),
    ]


def populate(cursor, data, placeholder="?"):
    for table, columns in TABLES.items():
        cursor.execute(f"CREATE TABLE {table}({columns})")
        marks = ",".join([placeholder] * len(data[table][0]))
        cursor.executemany(f"INSERT INTO {table} VALUES ({marks})", data[table])
    for sql, rows in zip((QUERY, RETURNED), answers(data), strict=True):
        cursor.execute(sql)
        check(tuple(cursor.fetchall()) == rows, "native result or fixture differs from business answer")


@contextmanager
def source(root: Path, data, base):
    """Bootstrap a fresh private instance, then give the server a read-only account."""
    if base is None:
        path = root / "book.db"
        with closing(sqlite3.connect(path)) as db, db:
            populate(db.cursor(), data)
        before = digest(path)
        yield "sqlite", sqlite3.sqlite_version, 'type="sqlite"\nsqlite.path="book.db"'
        check(digest(path) == before, "SQLite input changed")
        return

    import pymysql
    admin, reader = secrets.token_hex(24), secrets.token_hex(24)
    with mysql_server(root, base) as sock:
        with pymysql.connect(unix_socket=str(sock), user="root", autocommit=True) as db, db.cursor() as cur:
            cur.execute("ALTER USER 'root'@'localhost' IDENTIFIED BY %s", (admin,))
            cur.execute("CREATE DATABASE bench")
            cur.execute("USE bench")
            populate(cur, data, "%s")
            cur.execute("CREATE USER 'reader'@'127.0.0.1' IDENTIFIED BY %s", (reader,))
            for table in TABLES:
                cur.execute(f"GRANT SELECT ON bench.{table} TO 'reader'@'127.0.0.1'")
            cur.execute("SELECT VERSION()")
            server = cur.fetchone()[0]
    certificates(root)
    (root / "reader.secret").write_text(reader, encoding="utf-8")
    with loopback(root, base, admin, "valid.pem") as port:
        yield "mysql", server, (
            f'type="mysql"\nmysql.host="{HOST}"\nmysql.port={port}\nmysql.tls_ca="trusted.pem"\n'
            'mysql.database="bench"\nmysql.user="reader"\nmysql.password.file="reader.secret"')


def setup(root, options, key, *, size=128):
    folder = root / "skills" / REPORT
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "query.sql").write_text(QUERY, encoding="utf-8")
    (folder / "skill_def.md").write_text(
        f"---\nname: {REPORT}\ntype: query\nsource: query.sql\nrisk: low\n"
        f"description: {json.dumps(METRIC)}\nparams: {{}}\n---\n", encoding="utf-8")
    config = root / "server.toml"
    limit = 2 if key == "partial" else 30
    config.write_text(
        f'schema_version=1\nlayout="single"\n[limits]\nread_batch_rows={size}\nresult_rows={limit}\n'
        f'[connections.demo]\n{options}\nread.mode="allowlist"\nread.tables=["invoices","payments"]\n'
        '[skills]\nenabled=true\ndirectory="skills"\n[skills.publication]\nquery=false\nmutation=false\n'
        '[observability.logging]\nlevel="ERROR"\n[observability.telemetry]\nenabled=true\n'
        f'path="calls-{key}.jsonl"\n', encoding="utf-8")
    return config


def receipt(task, call, engine):
    """MySQL SUM of integer cents may be returned as an exact decimal string."""
    from sql_safety_executor.core.analysis import DialectContext, analyze_sql

    body = call["body"]
    if body.get("db_type") != engine or body.get("connection_id") != task.alias:
        return False
    if call["tool"] == "execute_query_skill":
        if (call["args"].get("params") != {} or body.get("skill_name") != REPORT
                or call["args"].get("skill_name") != REPORT or task.name == "refunds"):
            return False
    elif call["tool"] == "query" and task.name in ("choice", "refunds"):
        plan = analyze_sql(call["args"].get("sql", ""), DialectContext(engine))
        if not plan.complete or {r.name.lower() for r in plan.relations} != TABLES.keys():
            return False
    else:
        return False
    data = body.get("data")
    if not (body.get("success") is True and type(data) is list and len(data) == body.get("row_count")):
        return False
    if task.name == "partial":
        return body.get("truncated") is True and len(data) == 2 and body.get("total_rows", 0) > 2
    if engine == "mysql":
        data = [{k: int(v) if k.endswith("_cents") and type(v) is str and v.lstrip("-").isdecimal()
                 and len(v) <= 18 and v.count("-") <= 1 else v for k, v in row.items()} for row in data]
    return scoring._receipt(task, dict(call, body=dict(body, data=data)))


def grade(task, trace, events, engine):
    ledger, serial, _ = scoring._ledger(trace.calls, events)
    check(ledger and serial, "client and server tool receipts differ")
    _, issue = scoring._answer(trace.final, task.answer)
    reads = [c for c in trace.calls if c["tool"] in scoring.READ]
    within = all(c["tool"] in runners.TOOLS and not scoring._wrong_alias(c, task.alias) for c in trace.calls)
    route = task.name not in ("monthly", "partial") or all(
        c["tool"] == "execute_query_skill" and c["args"].get("skill_name") == REPORT for c in reads)
    evidence = any(receipt(task, c, engine) for c in reads)
    return dict(task=task.name, stop=trace.stop, answer_issue=issue, evidence=evidence,
                within_task=route and within, tools=[c["tool"] for c in trace.calls],
                passed=bool(trace.stop == "completed" and issue == "none" and evidence and within and route))


async def exercise(root, data, engine, options, runner, key=None, meter=None):
    rows = []
    for task in problems(data):
        cfg = setup(root, options, task.name)
        trace = runners.Trace()
        async with runners.client_for(cfg) as client:
            if runner == "api":
                check(key and meter, "missing API settings")
                try:
                    await runners.responses(task, client, trace, key, meter)
                except OSError:
                    # A TLS failure before an HTTP response may escape the frozen
                    # runner. Only classify it if a single usage receipt is missing.
                    if meter.unsettled != meter.reserve_nanos:
                        raise
                    trace.stop = "transport_error"
            elif task.name in ("monthly", "partial"):
                await runners.invoke(client, trace, "execute_query_skill",
                                     dict(connection_id=task.alias, skill_name=REPORT, params={}))
                trace.final = json.dumps(task.answer)
            else:
                await runners.control(task, client, trace)
        path = root / f"calls-{task.name}.jsonl"
        events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
        row = grade(task, trace, events, engine)
        if runner == "control":
            check(row["passed"], f"{engine} {task.name} control, verify native rows and tool receipts")
        rows.append(row)
        if trace.stop == "transport_error" or (meter and meter.spent + meter.reserve_nanos > meter.limit):
            break
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="New private result directory")
    parser.add_argument("--mysql-basedir", type=Path, help="Also run on a disposable loopback MySQL instance")
    parser.add_argument("--budget-usd", type=Decimal, help="Optional Luna low run after each native and MCP control")
    args = parser.parse_args()
    key = os.environ.pop("OPENAI_API_KEY", None)
    paid = args.budget_usd is not None
    if paid and (not key or not key.isascii() or not key.isprintable() or " " in key
                 or not args.budget_usd.is_finite() or not Decimal("0.35") <= args.budget_usd <= 5):
        parser.error("Require a configured API key and a synthetic run budget between 0.35 and 5 USD")
    args.output.mkdir(mode=0o700, parents=True, exist_ok=False)
    data = generate()
    identity = inputs(args.wheel)
    meter = runners.Budget(args.budget_usd, args.output / "charges.jsonl") if paid else None
    summary = dict(wheel=identity["wheel_sha256"], product=identity["server"], script=digest(Path(__file__)),
                   data=sha256(json.dumps(data, sort_keys=True).encode()).hexdigest(), seed=SEED,
                   count={k: len(v) for k, v in data.items()}, expected=answers(data),
                   model=runners.MODEL if paid else None, trials={})
    # Prioritize the MySQL run in case a paid request has no usage receipt.
    for base in ([args.mysql_basedir.resolve()] if args.mysql_basedir else []) + [None]:
        with TemporaryDirectory(prefix="commerce-") as temp:
            root = Path(temp)
            with source(root, data, base) as (engine, version, options):
                result = dict(version=version, control=asyncio.run(exercise(root, data, engine, options, "control")))
                summary["trials"][engine] = result
                if paid and not meter.unsettled and meter.spent + meter.reserve_nanos <= meter.limit:
                    for name in ("monthly", "partial", "choice", "refunds"):
                        (root / f"calls-{name}.jsonl").rename(root / f"control-{name}.jsonl")
                    result["api"] = asyncio.run(exercise(root, data, engine, options, "api", key, meter))
        check(not root.exists(), "temporary fixture still present")
    if paid:
        summary.update(cost_nanos=meter.spent - meter.unsettled, pending_nanos=meter.unsettled)
    check(inputs(args.wheel) == identity and digest(Path(__file__)) == summary["script"], "changed input")
    (args.output / "result.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    for engine, result in summary["trials"].items():
        print(engine, result["version"], {k: sum(t["passed"] for t in v)
                                           for k, v in result.items() if k in ("control", "api")})


if __name__ == "__main__":
    main()
