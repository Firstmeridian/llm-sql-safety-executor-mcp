"""Measure real query/Skill handlers and two local fetch alternatives on synthetic orders.

Linux only. A fresh process measures each call. No deployment settings, DSNs or
existing databases are accepted. --mysql-basedir must name a trusted MySQL 8
installation with sbin/mysqld. The temporary server never listens on TCP.
"""
from __future__ import annotations

import argparse
import asyncio
from contextlib import closing, contextmanager, nullcontext
from hashlib import sha256
from importlib.metadata import version
import json
from multiprocessing import get_context
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch

from pydantic_core import to_json
import pymysql
from sqlalchemy import event

import sql_safety_executor
from sql_safety_executor import load_config
from sql_safety_executor.core import queries
from sql_safety_executor.core.results import ReadResultError, _serialize_result
from sql_safety_executor.core.runtime import GatewayRuntime
from sql_safety_executor.core.types import NullContext
from sql_safety_executor.database import mysql as mysql_adapter
from sql_safety_executor.skills import tools

BATCH = 128
LONG_FIELD = 4 * 1024**2
CASES = ("narrow", "wide", "long", "sort")
TOOLS = ("query", "execute_query_skill")


@contextmanager
def mysql_server(root: Path, base: Path):
    """Start one private socket-only instance inside the caller's new TemporaryDirectory."""
    root, base = root.resolve(), base.resolve()
    if root.stat().st_mode & 0o077 or any(root.iterdir()):
        raise ValueError("Use an empty private temporary directory")
    data, socket = root / "data", root / "mysql.sock"
    data.mkdir(mode=0o700)
    args = [
        str(base / "sbin/mysqld"), "--no-defaults", f"--basedir={base}", f"--datadir={data}",
        f"--socket={socket}", f"--tmpdir={root}", f"--pid-file={root / 'mysql.pid'}",
        "--skip-networking", "--mysqlx=OFF", "--secure-file-priv=NULL", "--skip-log-bin",
        "--innodb-buffer-pool-size=64M", "--innodb-redo-log-capacity=32M",
    ]
    env = {"LD_LIBRARY_PATH": str(base / "lib/x86_64-linux-gnu"), "HOME": str(root)}
    subprocess.run([*args, "--initialize-insecure"], check=True, timeout=120, env=env, cwd=root)
    with subprocess.Popen(args, env=env, cwd=root) as server:
        try:
            for _ in range(600):
                if server.poll() is not None:
                    raise RuntimeError("MySQL exited before startup")
                if socket.is_socket():
                    with pymysql.connect(unix_socket=str(socket), user="root") as db, db.cursor() as cur:
                        cur.execute("SELECT @@datadir, @@skip_networking")
                        location, private = cur.fetchone()
                        if Path(location).resolve() != data or not private:
                            raise RuntimeError("Unexpected MySQL instance")
                    yield socket
                    return
                time.sleep(0.05)
            raise TimeoutError("MySQL socket unavailable")
        finally:
            server.terminate()
            try:
                server.wait(timeout=30)
            except subprocess.TimeoutExpired:
                server.kill()
                raise


def reduce_rows(rows, limits, *, early):
    """Experiment only. Exact mode validates even discarded rows, as the service does."""
    data, count, size = [], 0, 2
    row_limit, char_limit = limits.result_rows, limits.result_chars
    row_hit = char_hit = False
    for row in rows:
        count += 1
        try:
            normalized = _serialize_result(row)
            if row_limit and count > row_limit:
                row_hit = True
                if early:
                    break
            elif not char_hit:
                if char_limit:
                    size += len(to_json(normalized).decode()) + bool(data)
                    char_hit = size > char_limit
                if not char_hit:
                    data.append(normalized)
        except (TypeError, ValueError, OverflowError, RecursionError) as exc:
            if isinstance(exc, ReadResultError):
                raise
            raise ReadResultError() from None

    reason = "+".join(k for k, hit in (("row_limit", row_hit), ("char_limit", char_hit)) if hit)
    total = None if early and row_hit else count
    note = None
    if reason:
        note = f"Showing {len(data)}/{count} fetched rows. " if total is not None else "Total rows unknown. "
        if not data:
            note += "The first row exceeds the character limit; select fewer columns or a shorter SQL projection. "
        note += ("Truncation limits the returned data only; add WHERE/LIMIT/ORDER BY "
                 "to limit database work and stabilize ordering.")
    return {"data": data, "row_count": len(data), "total_rows": total, "truncated": bool(reason),
            **({"truncation_reason": reason} if reason else {}), "truncation_note": note}


def seed(root, socket, count, width):
    """One long invoice and deterministic signed line items, including NULL and a large integer."""
    mysql = socket is not None
    if mysql:
        db = pymysql.connect(unix_socket=str(socket), user="root")
        password = secrets.token_hex(24)
        source = ('type="mysql"\nmysql.host="fixture.invalid"\nmysql.database="bench"\n'
                  f'mysql.user="reader"\nmysql.password.value="{password}"')
    else:
        db = sqlite3.connect(root / "fixture.db")
        source = 'type="sqlite"\nsqlite.path="fixture.db"'

    memo = '发票"\\\n' + "x" * width
    with closing(db), closing(db.cursor()) as cur:
        if mysql:
            cur.execute("CREATE DATABASE bench CHARACTER SET utf8mb4")
            cur.execute("USE bench")
            cur.execute("CREATE USER 'reader'@'localhost' IDENTIFIED BY %s", (password,))
            cur.execute("GRANT SELECT ON bench.* TO 'reader'@'localhost'")
            cur.execute("SELECT VERSION()")
            db_version = cur.fetchone()[0]
        else:
            db_version = sqlite3.sqlite_version
        cur.execute("CREATE TABLE orders(order_id INTEGER PRIMARY KEY, amount BIGINT, memo MEDIUMTEXT)")
        insert = "INSERT INTO orders VALUES " + ("(%s,%s,%s)" if mysql else "(?,?,?)")
        cur.execute(insert, (0, 0, "L" * LONG_FIELD))
        cur.executemany(insert, ((i, 2**53 + 1 if i == 1 else None if i % 3 == 0 else -i, memo)
                                 for i in range(1, count + 1)))
        db.commit()

    (root / "server.toml").write_text(
        'schema_version=1\n[files]\nconnections="connections.toml"\nskills="skills.toml"\n'
        '[server]\ndefault_connection="reports"\n')
    (root / "connections.toml").write_text(
        f'schema_version=1\n[connections.reports]\n{source}\nread.mode="allowlist"\nread.tables=["orders"]\n')
    (root / "skills.toml").write_text(
        'schema_version=1\n[skills]\nenabled=true\ndirectory="skills"\n[skills.readiness]\n'
        'check_schema=true\n[skills.audit]\nqueries=true\npath="audit.jsonl"\n')
    for case in CASES:
        path = root / "skills" / case
        path.mkdir(parents=True)
        (path / "skill_def.md").write_text(
            f"---\nname: {case}\ntype: query\nsource: query.sql\nrisk: low\ndescription: Invoice lines\n"
            "params:\n  first_id:\n    type: int\n    required: true\n---\n")
        projection = "order_id, amount" + (", memo" if case in ("wide", "long") else "")
        predicate = "order_id = :first_id" if case == "long" else "order_id >= :first_id"
        if not mysql:
            predicate += " AND invoice_seen(order_id)"
        order = "order_id + 0" if case == "sort" else "order_id"
        (path / "query.sql").write_text(f"SELECT {projection} FROM orders WHERE {predicate} ORDER BY {order}")
    return db_version


def mysql_counters(socket, thread):
    with pymysql.connect(unix_socket=str(socket), user="root") as db, db.cursor() as cur:
        cur.execute("""SELECT rows_examined, rows_sent
            FROM performance_schema.events_statements_history AS h
            JOIN performance_schema.threads AS t ON h.thread_id=t.thread_id
            WHERE t.processlist_id=%s AND h.sql_text LIKE 'SELECT order_id, amount%%'
            ORDER BY h.event_id DESC LIMIT 1""", (thread,))
        examined, sent = cur.fetchone()
        return {"rows_examined": examined, "rows_sent": sent}


def memory_kib():
    return {k: int(value.split()[0]) for k, value in
            (line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines())
            if k in {"VmRSS", "VmHWM"}}


def trial(root, socket, tool, case, mode):
    """Instrument only the fixture SELECT. All policy, binding and readiness checks still run."""
    product = mode == "product"
    stream = mode.startswith("stream_") or product and socket is not None
    strategy = mode.removeprefix("stream_")
    mysql = socket is not None
    metrics = {"tool": tool, "case": case, "mode": mode}
    operation = queries if tool == "query" else tools
    sql = (root / "skills" / case / "query.sql").read_text()
    arg = 0 if case == "long" else 1
    config = root / ("batched.toml" if product else "server.toml")
    if product:
        config.write_text((root / "server.toml").read_text() + f"[limits]\nread_batch_rows={BATCH}\n")
    with closing(GatewayRuntime(load_config(config))) as runtime:
        limits = runtime.config.server.limits
        adapter = runtime.registry.get_adapter()
        assert adapter.connect()
        engine = adapter._engine
        if mysql:
            @event.listens_for(engine, "do_connect")
            def local_socket(dialect, record, args, params):
                params["unix_socket"] = str(socket)

        with engine.connect() as conn:
            physical = conn.connection.dbapi_connection
            if not mysql:
                seen = 0

                def invoice_seen(_):
                    nonlocal seen
                    seen += 1
                    return 1

                physical.create_function("invoice_seen", 1, invoice_seen)
        ctx = NullContext()
        assert asyncio.run(queries.query(runtime, "SELECT 1 AS ok", ctx)).structured_content["success"]

        statement_text = mysql_adapter.statement_text

        def unbuffered(sql, *args, **kwargs):
            clause = statement_text(sql, *args, **kwargs)
            if sql.startswith("SELECT order_id, amount"):
                return clause.execution_options(stream_results=True)
            return clause

        def elapsed():
            return round((time.perf_counter() - started) * 1000, 3)

        @event.listens_for(engine, "after_execute")
        def observe(conn, clause, multiparams, params, options, result):
            if not str(clause).startswith("SELECT order_id, amount"):
                return
            metrics.update(cursor_ready_ms=elapsed(), cursor=type(result.cursor).__name__)
            if mysql:
                assert isinstance(result.cursor, pymysql.cursors.SSCursor) == stream
                metrics["prebuffered"] = len(result.cursor._rows or ())
            assert conn.connection.dbapi_connection is physical

            if product:
                original = result.fetchmany
                metrics["fetched"] = 0

                def observed(size):
                    assert size == BATCH
                    values = original(size)
                    metrics.setdefault("first_fetch_ms", elapsed())
                    metrics["fetched"] += len(values)
                    return values

                result.fetchmany = observed
                result.fetchall = lambda: (_ for _ in ()).throw(AssertionError("unexpected buffering"))
                return

            def rows():
                first = result.fetchone()
                metrics.update(first_fetch_ms=elapsed(), fetched=int(first is not None))
                if first is None:
                    return
                if strategy == "cancel":
                    if mysql:
                        raise asyncio.CancelledError
                    physical.interrupt()
                yield first
                size = limits.result_rows if strategy == "early" and limits.result_rows else BATCH
                while batch := result.fetchmany(size):
                    metrics["fetched"] += len(batch)
                    yield from batch

            def fetch():
                del result.fetchall
                if strategy == "all":
                    values = result.fetchall()
                    metrics.update(first_fetch_ms=elapsed(), fetched=len(values))
                    return values
                source = rows()
                try:
                    return [reduce_rows(source, limits, early=strategy == "early")]
                except ReadResultError as error:
                    # A later database error still has precedence over an encoding failure.
                    for _ in source:
                        pass
                    return [error]
                finally:
                    before = time.perf_counter()
                    result.close()
                    metrics["close_ms"] = round((time.perf_counter() - before) * 1000, 3)

            result.fetchall = fetch

        def prepared(_runtime, items):
            value, = items
            if isinstance(value, ReadResultError):
                raise value
            return value

        hook = nullcontext() if strategy in ("all", "product") else patch.object(operation, "_prepare_read_result", prepared)
        statement = sql.replace(":first_id", str(arg))
        call = (queries.query(runtime, statement, ctx, "reports") if tool == "query" else
                tools.execute_query_skill(runtime, case, {"first_id": arg}, ctx, "reports"))
        cursor = patch.object(mysql_adapter, "statement_text", unbuffered) if stream and not product else nullcontext()
        with hook, cursor:
            before = memory_kib()
            started = time.perf_counter()
            try:
                result = asyncio.run(call)
                body = result.structured_content
            except asyncio.CancelledError:
                assert strategy == "cancel" and mysql
                body = {"success": False, "error_code": "injected_client_cancel"}
            metrics["elapsed_ms"] = elapsed()
            after = memory_kib()
        metrics.update(start_kib=before["VmRSS"], peak_kib=after["VmHWM"], end_kib=after["VmRSS"],
                       hwm_growth_kib=after["VmHWM"] - before["VmHWM"])
        if mysql:
            metrics.update(mysql_counters(socket, physical.thread_id()))
        else:
            metrics["sqlite_where_calls"] = seen
        probe = asyncio.run(queries.query(runtime, "SELECT amount FROM orders WHERE order_id=2", ctx))
        assert probe.structured_content["data"] == [{"amount": -2}]
        with engine.connect() as conn:
            assert conn.connection.dbapi_connection is physical
        metrics["reused"] = True
        if strategy == "cancel":
            assert not body["success"] and body["error_code"] == (
                "injected_client_cancel" if mysql else "query_timeout")
            return dict(metrics, cancellation=body["error_code"])
        assert body["success"], (metrics, body.get("error_code"))
        assert body["connection_id"] == "reports" and body["db_type"] == adapter.db_type
        assert body["query"] == statement if tool == "query" else body["skill_name"] == case
        assert result.meta.get("total_rows") == body["total_rows"]
        if tool == "execute_query_skill":
            audit = json.loads((root / "audit.jsonl").read_text().splitlines()[-1])
            assert result.meta["audit_logged"] and audit["total_rows"] == body["total_rows"]
            assert audit["rowcount"] == body["row_count"] and audit["truncated"] == body["truncated"]
        return dict(metrics, body=body)


def verify(record, count, width):
    """Independent oracle for the generated ledger, including every returned field."""
    if "cancellation" in record:
        return
    body = record.pop("body")
    case = record["case"]
    early = record["mode"].endswith("early") and case != "long"
    expected, reason = [], []
    total = 1 if case == "long" else count
    if total > 100:
        reason.append("row_limit")
    if case == "long":
        reason.append("char_limit")
    else:
        for i in range(1, min(count, 100) + 1):
            amount = {"$type": "integer", "value": "9007199254740993"} if i == 1 else (
                -i if i % 3 else None)
            line = {"order_id": i, "amount": amount}
            if case == "wide":
                line["memo"] = '发票"\\\n' + "x" * width
            if len(json.dumps([*expected, line], ensure_ascii=False, separators=(",", ":"))) > 16000:
                reason.append("char_limit")
                break
            expected.append(line)
    assert to_json(body["data"]) == to_json(expected)
    assert body["total_rows"] == (None if early else total)
    assert record["fetched"] == (101 if early else total)
    assert body["row_count"] == len(expected) and body["truncated"] == bool(reason)
    assert body.get("truncation_reason") == ("+".join(reason) or None)
    record.update(row_count=len(expected), total_rows=body["total_rows"],
                  reason=body.get("truncation_reason"), receipt_sha256=sha256(to_json(body)).hexdigest())


def measure(job):
    args, count, width = job
    record = trial(*args)
    verify(record, count, width)
    return record


def run(root, socket, count, width, repeats, *, product_only=False):
    db_version = seed(root, socket, count, width)
    modes = ["all", "batch", "early"] + (["stream_batch", "stream_early"] if socket else [])
    if product_only:
        modes = ["all", "product"]
    jobs = [(root, socket, tool, case, mode)
            for i in range(repeats) for case in CASES for tool in TOOLS
            for mode in modes[i % len(modes):] + modes[:i % len(modes)]]
    jobs.extend((root, socket, tool, "wide", mode) for tool in TOOLS
                for mode in (["cancel", "stream_cancel"] if socket else ["cancel"]))
    with get_context("spawn").Pool(1, maxtasksperchild=1) as pool:
        records = list(pool.imap(measure, ((job, count, width) for job in jobs)))
    receipts = {}
    for record in records:
        if "receipt_sha256" in record and record["total_rows"] is not None:
            key = record["tool"], record["case"]
            assert receipts.setdefault(key, record["receipt_sha256"]) == record["receipt_sha256"]
    package = Path(sql_safety_executor.__file__).parent
    files = ("core/queries.py", "core/results.py", "skills/tools.py", "database/sqlite.py", "database/mysql.py",
             "database/base.py", "database/execution.py", "config/models.py")
    return {"product_version": sql_safety_executor.__version__, "python": sys.version.split()[0], "db": db_version,
            "source_sha256": {f: sha256((package / f).read_bytes()).hexdigest() for f in files},
            "driver": "mysql" if socket else "sqlite", "sqlalchemy": version("SQLAlchemy"),
            "pymysql": version("PyMySQL") if socket else None, "script_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
            "rows": count, "width": width, "long_bytes": LONG_FIELD, "batch": BATCH,
            "repeats": repeats, "records": records}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--mysql-basedir", type=Path)
    parser.add_argument("--product", action="store_true", help="Compare configured batching with buffered reads")
    parser.add_argument("--rows", type=int, default=20000)
    parser.add_argument("--width", type=int, default=1536)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    if not __debug__ or args.rows < 102 or args.width < 1 or args.repeats < 1 or args.output.exists():
        parser.error("Require assertions, >=102 rows, positive width and repeats, and a fresh output path")
    with TemporaryDirectory(prefix="read-resources-") as tmp:
        root = Path(tmp)
        with (mysql_server(root, args.mysql_basedir) if args.mysql_basedir else nullcontext()) as socket:
            report = run(root, socket, args.rows, args.width, args.repeats, product_only=args.product)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x") as file:
        json.dump(report, file, indent=2)
        file.write("\n")
    print(f"{report['driver']}: {len(report['records'])} checked calls")
