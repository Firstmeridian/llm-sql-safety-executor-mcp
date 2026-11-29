"""Reject SQLite entry points before acquiring any unsupported connection."""

import sqlite3

from fastmcp import Client
import pytest

from sql_safety_executor import create_server, load_config
from sql_safety_executor.database.outcomes import (
    WriteExecutionError,
    WriteExecutionOutcome,
    WriteExecutionPhase,
)
from tests.test_v38_config import bundle as bundle


def assert_version_failure(payload):
    assert payload["error_code"] == "sqlite_runtime_unsupported"
    assert "3.53.0" in payload["error"]
    assert "3.53.1" in payload["error"]


async def test_old_runtime_reports_safe_failure_without_opening_file(bundle, tmp_path, monkeypatch):
    # Use the version immediately before the floor to exercise the patch-level comparison.
    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 53, 0))
    monkeypatch.setattr(sqlite3, "sqlite_version", "3.53.0")
    main, connections, _, save = bundle
    main["tools"] = {"table_summary": True}
    connections["connections"]["demo"].update(
        read={"mode": "all"},
        mutation={"enabled": True, "skills": ["sample-update-order-status"]},
    )
    server = create_server(load_config(save(use_skills=True)))

    def unexpected_connect(*args, **kwargs):
        pytest.fail("An unsupported SQLite runtime attempted to build an engine")

    monkeypatch.setattr("sqlalchemy.create_engine", unexpected_connect)
    try:
        async with Client(server) as client:
            listed = (await client.call_tool("list_connections", {})).structured_content
            assert listed["success"] and listed["connections"][0]["connection_id"] == "demo"
            check = (await client.call_tool("check_connection", {})).structured_content
            assert check["complete"] and not check["all_connected"]
            assert check["results"]["demo"]["connected"] is False
            assert_version_failure(check["results"]["demo"])

            table = {"table_name": "orders"}
            for tool_name, arguments in (
                ("query", {"sql": "SELECT 7 AS n"}),
                ("list_tables", {}),
                ("describe_table", table),
                ("get_full_schema", {}),
                ("sample", table),
                ("get_table_summary", table),
                ("get_table_summary", {**table, "exact_count": True}),
                ("list_skills", {}),
                ("get_skill_detail", {"skill_name": "sample-monthly-sales-report-sqlite"}),
                ("execute_query_skill", {
                    "skill_name": "sample-monthly-sales-report-sqlite",
                    "params": {"year": 2026, "month": 1},
                }),
            ):
                result = (await client.call_tool(tool_name, arguments)).structured_content
                assert result["success"] is False
                assert_version_failure(result)

            for confirm in (False, True):
                result = (await client.call_tool("execute_mutation_skill", {
                    "skill_name": "sample-update-order-status",
                    "params": {"order_id": 1, "new_status": "confirmed"},
                    "confirm": confirm,
                })).structured_content
                assert result["success"] is False
                assert result["execution_outcome"] == "not_executed"
                assert "preview_token" not in result
                assert_version_failure(result)

            adapter = server.gateway_runtime.registry.get_adapter("demo")
            with pytest.raises(WriteExecutionError, match=r"3\.53\.0.*3\.53\.1") as caught:
                adapter.execute_write("UPDATE orders SET status = 'confirmed'", {})
            assert caught.value.error_code == "sqlite_runtime_unsupported"
            assert caught.value.execution_outcome is WriteExecutionOutcome.NOT_EXECUTED
            assert caught.value.phase is WriteExecutionPhase.SETUP
    finally:
        server.gateway_runtime.close()
    assert not (tmp_path / "db.sqlite").exists()
