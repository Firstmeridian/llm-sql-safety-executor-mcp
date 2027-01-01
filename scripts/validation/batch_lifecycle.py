"""Exercise the product cursor in a disposable, local MySQL instance with no TCP listener."""
from __future__ import annotations

import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import time

import pymysql
from sqlalchemy import event

from sql_safety_executor import load_config
from sql_safety_executor.core import queries
from sql_safety_executor.core.runtime import GatewayRuntime
from sql_safety_executor.core.types import NullContext
from sql_safety_executor.database.errors import DatabaseQueryError
from sql_safety_executor.database.execution import ReadBatch
from .read_resources import mysql_server, seed


def verify(root, socket):
    version = seed(root, socket, 2500, 1600)
    with (root / "server.toml").open("a") as fp:
        fp.write("[limits]\nread_batch_rows=16\n")
    sql = "SELECT order_id, amount, memo FROM orders WHERE order_id>0 ORDER BY order_id"
    with closing(GatewayRuntime(load_config(root / "server.toml"))) as runtime:
        adapter = runtime.registry.get_adapter()
        assert adapter.connect()
        engine = adapter._engine
        checked_out, retired, opened = [], [], []

        @event.listens_for(engine, "do_connect")
        def connect(dialect, record, args, options):
            options["unix_socket"] = str(socket)

        @event.listens_for(engine, "checkout")
        def track(physical, record, proxy):
            checked_out.append(physical)

        @event.listens_for(engine, "after_execute")
        def cursor(conn, clause, multiparams, params, options, result):
            if str(clause) == sql:
                opened.append((type(result.cursor).__name__, conn.connection.dbapi_connection))

        @event.listens_for(engine, "invalidate")
        def invalidate(connection, record, reason):
            retired.append(connection)

        def read_count():
            call = queries.query(runtime, "SELECT COUNT(*) AS n FROM orders", NullContext())
            assert asyncio.run(call).structured_content["data"] == [{"n": 2501}]

        def stream(consumer):
            adapter.execute_read(sql, policy=runtime.registry.get_config().policy, _batch=ReadBatch(16, consumer))

        read_count()
        controls = []
        for interruption in ("consumer_cancel", "connection_closed"):
            def interrupt(rows):
                assert next(rows)[0] == 1
                if interruption == "consumer_cancel":
                    raise asyncio.CancelledError
                # Drop only this fixture's active stream from the server end. The client
                # must still own the socket to observe a real driver disconnect.
                with pymysql.connect(unix_socket=str(socket), user="root") as admin:
                    admin.kill(opened[-1][1].thread_id())
                list(rows)

            try:
                stream(interrupt)
            except asyncio.CancelledError:
                assert interruption == "consumer_cancel"
                outcome = "cancelled"
            except DatabaseQueryError as error:
                assert interruption == "connection_closed"
                outcome = error.error_code
                assert outcome == "database_connection_lost", outcome
            else:
                raise AssertionError("interrupted operation succeeded")
            session = opened[-1][1]
            assert session in retired and engine.pool.checkedout() == 0
            read_count()
            assert checked_out[-1] is not session
            controls.append(dict(case=interruption, outcome=outcome, fresh_session=True))

        holding, release = Event(), Event()

        def slow(rows):
            assert next(rows)[0] == 1
            holding.set()
            assert release.wait(20)
            assert sum(1 for _ in rows) == 2499

        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(stream, slow)
            try:
                assert holding.wait(15)
                assert engine.pool.checkedout() == 1
                start = time.monotonic()
                read_count()
                ms = (time.monotonic() - start) * 1000
                assert checked_out[-1] is not opened[-1][1]
            finally:
                release.set()
            future.result()
        assert engine.pool.checkedout() == 0 and [name for name, _ in opened] == ["SSCursor"] * 3
        return dict(mysql=version, cases=controls, simultaneous_count=2501,
                    simultaneous_ms=round(ms, 3), open_after_calls=0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mysql-basedir", type=Path, required=True)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Enable Python assertions")
    with TemporaryDirectory(dir="/tmp", prefix="read-lifecycle-") as tmp:
        root = Path(tmp)
        with mysql_server(root, args.mysql_basedir) as socket:
            report = verify(root, socket)
    assert not root.exists()
    print(json.dumps(dict(report, cleaned_up=True)))


if __name__ == "__main__":
    main()
