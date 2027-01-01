"""Opt-in fetch sizing affects cursor ownership, never the public result contract."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import sqlite3
from threading import Event
import time
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from sql_safety_executor import load_config
from sql_safety_executor.config.models import Limits
from sql_safety_executor.core import queries, results
from sql_safety_executor.core.runtime import GatewayRuntime
from sql_safety_executor.core.types import NullContext
from sql_safety_executor.database.errors import DatabaseQueryError
from sql_safety_executor.database.execution import ReadBatch
from scripts.validation import read_resources


@pytest.mark.parametrize("value", [True, -1, 4097, "32", 1.5])
def test_fetch_setting_is_bounded(value):
    assert Limits().read_batch_rows == 0
    with pytest.raises(ValidationError):
        Limits(read_batch_rows=value)


@pytest.mark.parametrize("size", [1, 3, 128, 4096])
@pytest.mark.parametrize("row_limit,chars", [(0, 0), (0, 2), (3, 0), (1, 2), (2, 16_000)])
def test_batch_receipts_include_every_row_and_all_limits(size, row_limit, chars):
    values = [{"n": 9007199254740993, "value": '发票\\\n'}, {"n": None}, {"bin": b"\xff"}, {"n": -4}]
    limits = Limits(read_batch_rows=size, result_rows=row_limit, result_chars=chars)
    runtime = SimpleNamespace(config=SimpleNamespace(server=SimpleNamespace(limits=limits)))
    for end in range(len(values)+1):
        prefix = values[:end]
        source = iter(prefix)

        def take(n):
            from itertools import islice
            assert n == size
            return list(islice(source, n))

        class Adapter:
            def execute_read(self, *args, _batch, **kwargs):
                _batch.fetch(SimpleNamespace(fetchmany=take))

        actual = results._read_batches(runtime, SimpleNamespace(policy=None, adapter=Adapter()), "", analysis=None)
        assert actual == read_resources.reduce_rows(iter(prefix), limits, early=False)
        assert not list(source)


@pytest.mark.parametrize("late_error", [False, True])
def test_bad_value_in_discarded_tail_does_not_hide_late_database_errors(late_error):
    consumed = []

    def rows():
        for value in [1, object(), 3, 4]:
            consumed.append(value)
            yield {"n": value}
        if late_error:
            raise DatabaseQueryError("query_timeout")

    class Adapter:
        def execute_read(self, *args, _batch, **kwargs):
            _batch.consume(rows())

    runtime = SimpleNamespace(config=SimpleNamespace(server=SimpleNamespace(limits=Limits(
        read_batch_rows=1, result_rows=1))))
    with pytest.raises(DatabaseQueryError if late_error else results.ReadResultError) as caught:
        results._read_batches(runtime, SimpleNamespace(policy=None, adapter=Adapter()), "", analysis=None)
    assert caught.value.error_code == ("query_timeout" if late_error else "result_encoding_failed")
    assert consumed[-1] == 4


@pytest.fixture
def active(tmp_path):
    with closing(sqlite3.connect(tmp_path / "data.db")) as db, db:
        db.execute("CREATE TABLE orders(n INTEGER)")
        db.executemany("INSERT INTO orders VALUES(?)", ((i,) for i in range(500)))
    path = tmp_path / "server.toml"
    path.write_text('schema_version=1\nlayout="single"\n[limits]\nread_batch_rows=1\nresult_rows=3\n'
                    '[connections.west]\ntype="sqlite"\nsqlite.path="data.db"\n'
                    'sqlite.progress_handler_interval=1\nread.mode="allowlist"\nread.tables=["orders"]\n')
    with closing(GatewayRuntime(load_config(path))) as runtime:
        yield runtime


def test_concurrent_fetch_keeps_static_pool_owned(active):
    adapter = active.registry.get_adapter()
    first = Event()
    resume = Event()
    second = Event()

    def consume(rows):
        assert next(rows)[0] == 0
        first.set()
        assert resume.wait(20)
        assert sum(1 for _ in rows) == 499

    def read():
        body = asyncio.run(queries.query(active, "SELECT COUNT(*) AS n FROM orders", NullContext()))
        second.set()
        return body.structured_content

    with ThreadPoolExecutor(max_workers=2) as executor:
        pending = executor.submit(adapter.execute_read, "SELECT n FROM orders ORDER BY n",
                                  policy=adapter._config.policy, _batch=ReadBatch(2, consume))
        try:
            assert first.wait(10)
            other = executor.submit(read)
            assert not second.wait(.05)
        finally:
            resume.set()
        assert pending.result() == [] and other.result()["data"] == [{"n": 500}]


def test_slow_consumer_timeout_cancellation_and_clean_reuse(active):
    adapter = active.registry.get_adapter()

    def consume(rows):
        assert next(rows)[0] == 0
        time.sleep(.15)
        list(rows)

    def cancel(rows):
        next(rows)
        raise asyncio.CancelledError

    for consumer, failure in [(consume, DatabaseQueryError), (cancel, asyncio.CancelledError)]:
        with pytest.raises(failure) as caught:
            adapter.execute_read("SELECT n FROM orders", timeout=.1 if consumer is consume else 10,
                                 policy=adapter._config.policy, _batch=ReadBatch(1, consumer))
        if failure is DatabaseQueryError:
            assert caught.value.error_code == "query_timeout"
        assert adapter._read_request is None and adapter._active_guard is None
        assert adapter.execute_read("SELECT COUNT(*) FROM orders", policy=adapter._config.policy)[0][0] == 500


async def test_error_categories_and_exact_returned_prefix(active):
    duplicate = await queries.query(active, "SELECT n, n AS n FROM orders", NullContext())
    assert duplicate.structured_content["error_code"] == "duplicate_result_columns"
    ok = await queries.query(active, "SELECT n FROM orders ORDER BY n", NullContext())
    result = ok.structured_content
    assert result["data"] == [{"n": 0}, {"n": 1}, {"n": 2}]
    assert result["total_rows"] == 500 and result["truncation_reason"] == "row_limit"


@pytest.mark.skipif(__import__("sys").platform != "linux", reason="Linux worker metrics use /proc")
@pytest.mark.parametrize("tool", read_resources.TOOLS)
def test_installed_batch_path_has_identical_query_and_skill_receipts(tmp_path, tool):
    read_resources.seed(tmp_path, None, 401, 512)
    pairs = [read_resources.trial(tmp_path, None, tool, "wide", mode) for mode in ("all", "product")]
    for record in pairs:
        read_resources.verify(record, 401, 512)
        assert record["reused"] and record["total_rows"] == 401
    assert pairs[0]["receipt_sha256"] == pairs[1]["receipt_sha256"]


@pytest.mark.parametrize(("alive", "same", "active_stream", "expected"), [
    (False, True, True, False),
    (True, True, True, True),
    (False, False, True, True),
    (False, True, False, False),
])
def test_only_stop_the_disconnected_pymysql_stream(alive, same, active_stream, expected):
    from pymysql.cursors import SSCursor
    from sql_safety_executor.database.mysql import _stop_disconnected_stream

    driver = SimpleNamespace(open=alive)
    state = SimpleNamespace(connection=driver if same else object(), unbuffered_active=active_stream)
    cursor = SSCursor(driver)
    cursor._result = state
    try:
        _stop_disconnected_stream(cursor)
        assert state.unbuffered_active is expected
    finally:
        cursor.connection = None
    state.unbuffered_active = True
    _stop_disconnected_stream(SimpleNamespace(connection=driver, _result=state))
    assert state.unbuffered_active is True
