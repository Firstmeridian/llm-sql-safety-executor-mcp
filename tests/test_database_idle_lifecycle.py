"""Pool ownership/recovery checks use owned SQLite DBAPI connections, no MySQL."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

from fastmcp import Client
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.pool import QueuePool

from sql_safety_executor import create_server, load_config
from sql_safety_executor.database import registry as registry_module
from sql_safety_executor.database.idle import IdleConnectionGuard
from sql_safety_executor.database.models import ConnectionPolicy, DatabaseConfig
from sql_safety_executor.database.mysql import MySQLAdapter
from sql_safety_executor.database.outcomes import WriteExecutionError, WriteExecutionOutcome
from sql_safety_executor.database.registry import ConnectionRegistry
from tests.test_database_idle_config import mysql_connection
from tests.test_mysql_sessions_v382 import Session
from tests.test_v372_write_outcomes import _FakeConnection, _FakeEngine
from tests.test_v38_config import bundle as bundle


class Clock:
    value = 0.0

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


def mysql_config(alias="fixture", *, enabled=True, timeout=1200):
    return DatabaseConfig(
        alias, "mysql", 5, 5,
        ConnectionPolicy(read_mode="all", allowed_tables=frozenset({"*"}),
                         case_sensitive_tables=True, default_schema="fixture"),
        mysql_database="fixture", mysql_sql_mode=("ANSI_QUOTES",),
        idle_reclaim_enabled=enabled, idle_timeout_seconds=timeout,
    )


def pooled_adapter(tmp_path, config=None):
    config = config or mysql_config()
    adapter = MySQLAdapter(config)
    clock = Clock()
    if config.idle_reclaim_enabled:
        adapter._idle_guard = IdleConnectionGuard(config.idle_timeout_seconds, clock=clock)
    # Exercise the actual QueuePool/dispose path without a configured database.
    engine = create_engine(f"sqlite:///{tmp_path / (config.connection_id + '.sqlite')}",
                           poolclass=QueuePool, pool_size=5, max_overflow=10)
    observed = {"opened": 0, "closed": 0}

    @event.listens_for(engine, "connect")
    def opened(*_):
        observed["opened"] += 1

    @event.listens_for(engine, "close")
    def closed(*_):
        observed["closed"] += 1

    adapter._engine = engine
    return adapter, clock, observed


def read(adapter):
    return adapter.execute_read("SELECT 7 AS n", policy=adapter._config.policy)


def test_idle_pool_closes_physical_connection_and_reopens_lazily(tmp_path):
    adapter, clock, observed = pooled_adapter(tmp_path)
    try:
        assert tuple(read(adapter)[0]) == (7,)
        engine, old_pool = adapter._engine, adapter._engine.pool
        adapter._session_modes = frozenset({"ANSI_QUOTES"})
        adapter._cte_case_sensitive = False
        context = adapter.analysis_context
        clock.advance(1199)
        assert adapter.reclaim_idle() is False
        clock.advance(1)
        assert adapter.reclaim_idle() is True
        assert observed == {"opened": 1, "closed": 1}
        assert adapter._engine is engine and engine.pool is not old_pool
        assert adapter.analysis_context == context
        assert adapter.reclaim_idle() is False  # Empty replacement pool stays lazy.
        assert observed == {"opened": 1, "closed": 1}
        assert tuple(read(adapter)[0]) == (7,)
        assert observed == {"opened": 2, "closed": 1}
        # Existing session initialization still enforces the pinned contract.
        session = Session("STRICT_TRANS_TABLES")
        adapter._initialize_session(session, SimpleNamespace(info={}))
        assert session.modes == "ANSI_QUOTES"
    finally:
        adapter.close()


def test_disabled_and_diagnostic_adapters_do_not_reclaim(tmp_path):
    adapter, clock, observed = pooled_adapter(tmp_path, mysql_config(enabled=False))
    diagnostic = MySQLAdapter(mysql_config(), diagnostic=True)
    try:
        read(adapter)
        clock.advance(10000)
        assert adapter._idle_guard is None and adapter.reclaim_idle() is False
        assert observed == {"opened": 1, "closed": 0}
        assert diagnostic._idle_guard is None and diagnostic.reclaim_idle() is False
    finally:
        adapter.close()
        diagnostic.close()


def test_long_query_counts_until_actual_completion_and_preserves_concurrency(tmp_path):
    adapter, clock, _ = pooled_adapter(tmp_path)
    entered, release = Event(), Event()

    @event.listens_for(adapter._engine, "before_cursor_execute")
    def block_query(_conn, _cursor, statement, *_):
        if statement == "SELECT 7 AS n":
            entered.set()
            assert release.wait(5)

    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            pending = executor.submit(read, adapter)
            try:
                assert entered.wait(5)
                clock.advance(5000)
                assert adapter.reclaim_idle() is False
                # A separate admitted operation is not serialized behind SQL.
                assert adapter.resolve_analysis_context().sql_modes == frozenset({"ANSI_QUOTES"})
            finally:
                release.set()
            assert tuple(pending.result(timeout=5)[0]) == (7,)
        assert adapter.reclaim_idle() is False
        clock.advance(1200)
        assert adapter.reclaim_idle() is True
    finally:
        release.set()
        adapter.close()


async def test_abandoned_async_wait_does_not_release_running_worker():
    clock, entered, release = Clock(), Event(), Event()
    guard = IdleConnectionGuard(1200, clock=clock)

    def work():
        with guard.operation():
            entered.set()
            assert release.wait(5)

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(work)
        try:
            assert entered.wait(5)
            waiting = asyncio.wrap_future(future)
            waiting.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiting
            clock.advance(5000)
            action = Mock(return_value=True)
            assert guard.reclaim(action) is False
            action.assert_not_called()
        finally:
            release.set()
        future.result(timeout=5)
    assert guard.reclaim(action) is False
    clock.advance(1200)
    assert guard.reclaim(action) is True


@pytest.mark.parametrize("failure", [None, "execute", "commit"])
def test_write_commit_rollback_and_retirement_keep_ownership(failure):
    adapter = MySQLAdapter(mysql_config())
    clock = Clock()
    adapter._idle_guard = guard = IdleConnectionGuard(1200, clock=clock)
    connection = _FakeConnection(
        execute_error=RuntimeError("owned fixture") if failure == "execute" else None,
        commit_error=RuntimeError("owned fixture") if failure == "commit" else None,
    )
    connection.invalidate = Mock()
    original_execute = connection.execute

    def execute(statement, parameters):
        # Configure the session successfully; the failure fixture targets the
        # business statement after execution has actually been attempted.
        if str(statement).startswith("SET SESSION"):
            return SimpleNamespace(rowcount=0)
        return original_execute(statement, parameters)

    connection.execute = execute
    adapter._engine = _FakeEngine(connection)
    phases = []
    action = Mock(return_value=True)
    for name, owner in [("commit", connection.transaction), ("rollback", connection.transaction),
                        ("close", connection)]:
        original = getattr(owner, name)

        def observed(*args, _original=original, _name=name, **kwargs):
            phases.append(_name)
            clock.advance(5000)
            assert guard.reclaim(action) is False
            return _original(*args, **kwargs)

        setattr(owner, name, observed)
    if failure:
        with pytest.raises(WriteExecutionError) as error:
            adapter.execute_write("UPDATE owned_fixture SET n=:n", {"n": 1})
        assert error.value.execution_outcome is (
            WriteExecutionOutcome.UNKNOWN if failure == "commit" else WriteExecutionOutcome.ROLLED_BACK
        )
    else:
        assert adapter.execute_write("UPDATE owned_fixture SET n=:n", {"n": 1}).execution_outcome is WriteExecutionOutcome.COMMITTED
    assert phases[-1] == "close"
    assert guard.reclaim(action) is False
    action.assert_not_called()
    clock.advance(1200)
    assert guard.reclaim(action) is True


def test_registry_sweep_is_per_alias_lazy_and_failure_isolated(caplog):
    configs = {name: mysql_config(name, enabled=name != "off") for name in ("first", "broken", "off", "unused")}
    registry = ConnectionRegistry(configs, "first")
    first = SimpleNamespace(reclaim_idle=Mock(return_value=True), close=Mock())
    broken = SimpleNamespace(reclaim_idle=Mock(side_effect=RuntimeError("PRIVATE-FIXTURE")), close=Mock())
    off = SimpleNamespace(reclaim_idle=Mock(), close=Mock())
    registry._adapters.update(first=first, broken=broken, off=off)
    assert registry.sweep_idle() == ["first"]
    assert "unused" not in registry._adapters
    off.reclaim_idle.assert_not_called()
    assert "PRIVATE-FIXTURE" not in caplog.text and "RuntimeError" in caplog.text
    registry.close()


def test_registry_thread_is_opt_in_stops_and_can_restart():
    disabled = ConnectionRegistry({"fixture": mysql_config(enabled=False)}, "fixture")
    disabled.start()
    assert disabled._idle_thread is None
    disabled.close()
    enabled = ConnectionRegistry({"fixture": mysql_config(timeout=1)}, "fixture")
    swept = Event()
    enabled.sweep_idle = lambda: swept.set()
    for _ in range(2):
        enabled.start()
        thread = enabled._idle_thread
        enabled.start()
        assert enabled._idle_thread is thread and swept.wait(5)
        enabled.close()
        assert not thread.is_alive() and enabled._idle_thread is None
        swept.clear()


def test_background_sweeper_releases_an_existing_pool_without_querying(tmp_path):
    config = mysql_config(timeout=1)
    adapter, clock, observed = pooled_adapter(tmp_path, config)
    registry = ConnectionRegistry({config.connection_id: config}, config.connection_id)
    registry._adapters[config.connection_id] = adapter
    closed = Event()
    statements = []
    event.listen(adapter._engine, "close", lambda *_: closed.set())
    event.listen(adapter._engine, "before_cursor_execute",
                 lambda _conn, _cursor, statement, *_: statements.append(statement))
    try:
        read(adapter)
        queries = list(statements)
        engine = adapter._engine
        clock.advance(1)
        registry.start()
        assert closed.wait(5)
        assert observed == {"opened": 1, "closed": 1}
        assert statements == queries and adapter._engine is engine
        assert tuple(read(adapter)[0]) == (7,)
        assert observed == {"opened": 2, "closed": 1}
    finally:
        registry.close()


@pytest.mark.parametrize("idle_reclaim_enabled", [False, True])
def test_concurrent_initial_engine_construction_is_single(tmp_path, monkeypatch, idle_reclaim_enabled):
    adapter = MySQLAdapter(mysql_config(enabled=idle_reclaim_enabled))
    engine = create_engine(f"sqlite:///{tmp_path / 'not-opened.sqlite'}")
    entered, release = Event(), Event()
    second_started, duplicate_create = Event(), Event()
    calls = []

    def create(*args, **kwargs):
        calls.append(True)
        if len(calls) == 1:
            entered.set()
            assert release.wait(5)
        else:
            duplicate_create.set()
        return engine

    def connect_again():
        second_started.set()
        return adapter.connect()

    monkeypatch.setattr("sqlalchemy.create_engine", create)
    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(adapter.connect)
            try:
                assert entered.wait(5)
                second = executor.submit(connect_again)
                assert second_started.wait(5)
                assert not duplicate_create.wait(0.2)
            finally:
                release.set()
            assert first.result(timeout=5) is True and second.result(timeout=5) is True
        assert len(calls) == 1 and adapter._engine is engine
        assert not (tmp_path / "not-opened.sqlite").exists()
    finally:
        release.set()
        adapter.close()


def test_engine_is_published_only_after_session_initializer_is_installed(tmp_path, monkeypatch):
    adapter = MySQLAdapter(mysql_config(enabled=False))
    engine = create_engine(f"sqlite:///{tmp_path / 'not-opened.sqlite'}")
    listen = event.listen

    def install_listener(target, identifier, listener, **kwargs):
        assert target is engine
        assert adapter._engine is None
        listen(target, identifier, listener, **kwargs)

    monkeypatch.setattr("sqlalchemy.create_engine", lambda *args, **kwargs: engine)
    monkeypatch.setattr(event, "listen", install_listener)
    try:
        assert adapter.connect()
        assert adapter._engine is engine
        assert event.contains(engine, "connect", adapter._initialize_session)
    finally:
        adapter.close()


@pytest.mark.parametrize("apps_enabled", [False, True])
async def test_core_query_pool_recovers_with_apps_on_or_off(bundle, tmp_path, monkeypatch, apps_enabled):
    main, connections, _, save = bundle
    main["apps"] = {"enabled": apps_enabled}
    connections["connections"]["demo"] = mysql_connection()
    connections["connections"]["demo"]["mysql"]["sql_mode"] = ["ANSI_QUOTES"]
    connections["connections"]["demo"]["lifecycle"] = {"idle_reclaim_enabled": True}
    config = load_config(save())
    adapter, clock, observed = pooled_adapter(tmp_path, config.connections["demo"])
    monkeypatch.setattr(registry_module, "create_adapter", lambda **_: adapter)
    server = create_server(config)
    async with Client(server) as client:
        initial = await client.call_tool("query", {"sql": "SELECT 7 AS n"})
        assert initial.structured_content["data"] == [{"n": 7}]
        clock.advance(1200)
        assert server.gateway_runtime.registry.sweep_idle() == ["demo"]
        recovered = await client.call_tool("query", {"sql": "SELECT 7 AS n"})
        assert recovered.structured_content == initial.structured_content
        assert bool(await client.list_resources()) is apps_enabled
        assert observed == {"opened": 2, "closed": 1}


def test_start_waits_for_complete_close_and_keeps_thread_ownership():
    from threading import RLock, get_ident

    registry = ConnectionRegistry({"fixture": mysql_config(timeout=1)}, "fixture")
    captured, continue_close, start_attempted = Event(), Event(), Event()
    closing_ident = []
    started = []

    class PausingRegistryLock:
        """Expose the gap after close captures its current worker references."""
        def __init__(self):
            self.inner = RLock()
            self.paused = False

        def __enter__(self):
            return self.inner.__enter__()

        def __exit__(self, *error):
            result = self.inner.__exit__(*error)
            if get_ident() == closing_ident[0] and not self.paused:
                self.paused = True
                captured.set()
                assert continue_close.wait(5)
            return result

    class ObservedLifecycleLock:
        def __init__(self):
            self.inner = RLock()

        def __enter__(self):
            if get_ident() != closing_ident[0]:
                start_attempted.set()
            return self.inner.__enter__()

        def __exit__(self, *error):
            return self.inner.__exit__(*error)

    registry._lock = PausingRegistryLock()
    registry._lifecycle_lock = ObservedLifecycleLock()

    def close():
        closing_ident.append(get_ident())
        registry.close()

    def start():
        registry.start()
        # Also retain independent ownership so a failing old implementation
        # cannot leave its unreferenced daemon running after this test.
        started.append((registry._idle_thread, registry._idle_stop))

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            closing = executor.submit(close)
            starting = None
            try:
                assert captured.wait(5)
                starting = executor.submit(start)
                assert start_attempted.wait(2)
                assert not starting.done()
            finally:
                continue_close.set()
            closing.result(timeout=5)
            assert starting is not None
            starting.result(timeout=5)
        thread = registry._idle_thread
        assert thread is not None and thread.is_alive()
        assert started == [(thread, registry._idle_stop)]
        registry.close()
        assert not thread.is_alive() and registry._idle_thread is None
    finally:
        continue_close.set()
        for thread, stop in started:
            if stop is not None:
                stop.set()
            if thread is not None:
                thread.join(timeout=5)
        registry.close()
