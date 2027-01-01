"""Live private-session initialization/retirement checks, without business writes."""
import argparse
from dataclasses import replace
import json
from pathlib import Path

import pymysql
from sqlalchemy import event
from sql_safety_executor import load_config
from sql_safety_executor.database.mysql import MySQLAdapter

EXPLICIT_MODES = ("STRICT_TRANS_TABLES", "NO_ENGINE_SUBSTITUTION", "ANSI_QUOTES", "NO_BACKSLASH_ESCAPES")


def native_inherited_mode(config):
    """Observe a new session before any application initializer or SET SESSION."""
    if config.db_type != "mysql":
        raise ValueError("The selected test alias is not MySQL")
    with pymysql.connect(
        host=config.mysql_host, user=config.mysql_user, database=config.mysql_database,
        password=config.mysql_password.get_secret_value(), charset="utf8mb4",
        connect_timeout=config.connect_timeout_seconds, read_timeout=config.query_timeout_seconds,
        write_timeout=config.query_timeout_seconds,
    ) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT @@SESSION.sql_mode")
        value = cursor.fetchone()[0]
        assert isinstance(value, str)
        return value


def expected_modes(explicit, inherited):
    # Empty inherited sql_mode is valid. Never derive the expected set from
    # the adapter or from a connection on which the selected alias was applied.
    return frozenset(EXPLICIT_MODES) if explicit else frozenset(inherited.split(",")) - {""}


def run(config):
    inherited = native_inherited_mode(config)
    records = []
    for explicit in (False, True):
        target = replace(config, idle_reclaim_enabled=True, idle_timeout_seconds=30,
                         mysql_sql_mode=EXPLICIT_MODES if explicit else None)
        contract = expected_modes(explicit, inherited)
        adapter = MySQLAdapter(target)
        # Only elapsed idle time is simulated. Real sockets, SQL modes,
        # disposal and subsequent checkout are observed on the live server.
        clock = 0
        adapter._idle_guard.clock = lambda: clock
        connected = []
        try:
            assert adapter.connect()
            event.listen(adapter._engine, "connect", lambda connection, record: connected.append(True))
            assert adapter.resolve_analysis_context().sql_modes == contract
            assert adapter.execute_read("SELECT 7 AS n", policy=config.policy)[0][0] == 7
            assert adapter.analysis_context.sql_modes == contract
            def inspect_pair():
                with adapter._engine.connect() as first, adapter._engine.connect() as second:
                    assert first.connection.dbapi_connection is not second.connection.dbapi_connection
                    values = []
                    for connection in (first, second):
                        mode = connection.exec_driver_sql("SELECT @@SESSION.sql_mode").scalar_one()
                        values.append(frozenset(mode.split(",")) - {""})
                    assert all(value == contract for value in values)
                    return [sorted(value) for value in values]

            def quoted_value():
                # The query succeeds in either mode. Its result distinguishes
                # a quoted identifier from a string literal.
                sql = 'SELECT "n" AS checked FROM (SELECT 17 AS n) AS one_row'
                observed = adapter.execute_read(sql, policy=config.policy)[0][0]
                expected = 17 if "ANSI_QUOTES" in contract else "n"
                assert type(observed) is type(expected) and observed == expected
                return observed

            first_modes = inspect_pair()
            before = len(connected)
            # Only this private session changes; never global or business data.
            result = adapter.execute_write("SET SESSION sql_mode = :modes", {"modes": "NO_ENGINE_SUBSTITUTION"})
            assert result.execution_outcome.value == "committed"
            after_modes = inspect_pair()
            assert len(connected) > before  # The changed session was retired.
            stable_connections = len(connected)
            for _ in range(3):
                assert adapter.execute_read("SELECT 7 AS n", policy=config.policy)[0][0] == 7
            assert stable_connections == len(connected)
            adapter.execute("SELECT 11 AS n")  # Arbitrary trusted reader retires too.
            inspect_pair()
            assert len(connected) > stable_connections
            before_idle = len(connected)
            assert not adapter.reclaim_idle()
            clock += target.idle_timeout_seconds
            assert adapter.reclaim_idle()
            assert len(connected) == before_idle
            observed = quoted_value()
            assert len(connected) > before_idle
            idle_modes = inspect_pair()
            previous_engine = adapter._engine
            before_rebuild = len(connected)
            adapter.close()
            # The mode contract survives close(). Check the new physical
            # sessions, even when the cached interpretation is still correct.
            assert adapter._engine is None
            assert adapter.analysis_context.sql_modes == contract
            assert adapter.execute_read("SELECT 7 AS n", policy=config.policy)[0][0] == 7
            assert adapter._engine is not previous_engine
            assert adapter.analysis_context.sql_modes == contract
            rebuilt = quoted_value()
            rebuilt_modes = inspect_pair()
            records.append({"explicit": explicit, "contract": sorted(contract), "initial_pair": first_modes,
                            "after_retirement_pair": after_modes, "after_idle_pair": idle_modes,
                            "idle_quoted_value": observed, "after_rebuild_pair": rebuilt_modes,
                            "rebuild_quoted_value": rebuilt, "physical_sessions_before_rebuild": before_rebuild,
                            "passed": True})
        finally:
            adapter.close()
    return {"native_inherited_mode": inherited, "records": records,
            "scope": "Actual configured MySQL private pool sessions; SET SESSION only, no business/global writes. No Host/protocol/model claim; host/account/connection IDs omitted."}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--alias", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Output exists; choose a new batch")
    value = run(load_config(args.config).connections[args.alias])
    args.output.write_text(json.dumps(value, indent=2) + "\n")
    print("Live session contracts passed:", len(value["records"]))
