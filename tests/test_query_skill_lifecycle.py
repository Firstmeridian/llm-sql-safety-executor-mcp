"""A Skill definition belongs to a request. Its SQL policy and schema are checked again."""

import asyncio
from contextlib import closing
import sqlite3

from fastmcp import Client
from fastmcp.server.middleware import Middleware
import pytest

from sql_safety_executor import create_server, load_config
from sql_safety_executor.core.types import NullContext
from sql_safety_executor.skills.catalog import skill_signature
from sql_safety_executor.skills.tools import execute_query_skill
from tests.test_v38_config import bundle as bundle


def write_report(directory, *, aliases, offset=0, backend="sqlite", version="1.0"):
    # The explicit prerequisite and the SQL dependency deliberately differ.
    (directory / "skill_def.md").write_text(
        "---\nname: report\ntype: query\nsource: query.sql\nrisk: low\n"
        f'version: "{version}"\n'
        "description: Read the current batch\ntables: [batch]\n"
        f"connection_ids: [{aliases}]\ndatabases: [{backend}]\n---\n",
        encoding="utf-8",
    )
    (directory / "query.sql").write_text(
        f"SELECT id + {offset} AS id FROM orders", encoding="utf-8"
    )


@pytest.fixture
def apps_enabled():
    return False


@pytest.fixture
def reports(bundle, tmp_path, apps_enabled):
    main, connections, skills, save = bundle
    main["apps"] = {"enabled": apps_enabled}
    directory = tmp_path / "skills" / "report"
    directory.mkdir(parents=True)
    write_report(directory, aliases="west, east, no_batch, no_orders, missing")
    skills["skills"] = {
        "enabled": True,
        "directory": str(directory.parent),
        "audit": {"path": str(tmp_path / "audit.jsonl")},
    }
    main["server"]["default_connection"] = "west"
    connections["connections"] = {}
    for index, alias in enumerate(("west", "east", "no_batch", "no_orders", "missing", "outside")):
        path = tmp_path / f"{alias}.sqlite"
        with closing(sqlite3.connect(path)) as db:
            db.executescript(f"CREATE TABLE orders(id); INSERT INTO orders VALUES({17 + index});")
            if alias != "missing":
                db.execute("CREATE TABLE batch(id)")
        grants = [name for name in ("orders", "batch") if alias != f"no_{name}"]
        connections["connections"][alias] = {
            "type": "sqlite", "sqlite": {"path": str(path)},
            "read": {"mode": "allowlist", "tables": grants},
        }
    server = create_server(load_config(save(use_skills=True)))
    try:
        yield server, directory
    finally:
        server.gateway_runtime.close()


async def inspect_report(client, alias, *, executable):
    target = {"connection_id": alias}
    listing = (await client.call_tool("list_skills", {
        **target, "available_only": False, "detail_level": "full",
    })).structured_content
    detail = (await client.call_tool("get_skill_detail", {
        **target, "skill_name": "report", "detail_level": "full",
    })).structured_content
    row = detail["skill"]
    assert listing["connection_id"] == detail["connection_id"] == alias
    assert listing["skills"] == [row]
    assert row["executable"] is executable
    assert row["declared_tables"] == ["batch"] and row["inferred_tables"] == ["orders"]
    visible = (await client.call_tool("list_skills", target)).structured_content
    assert [item["name"] for item in visible["skills"]] == (["report"] if executable else [])
    return row


async def run_report(client, alias):
    return await client.call_tool(
        "execute_query_skill", {"skill_name": "report", "params": {}, "connection_id": alias},
        raise_on_error=False,
    )


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_same_template_different_grants_scope_and_readiness(reports, mode):
    server, directory = reports
    async with Client(server, mode=mode) as client:
        for alias, table in (("no_batch", "batch"), ("no_orders", "orders")):
            row = await inspect_report(client, alias, executable=False)
            assert row["schema_ready"] and not row["policy_allowed"]
            assert table in row["disabled_reason"]
            denied = (await run_report(client, alias)).structured_content
            assert denied["error_code"] == "table_access_denied" and table in denied["error"]
        missing = await inspect_report(client, "missing", executable=False)
        assert missing["policy_allowed"] and missing["missing_tables"] == ["batch"]
        assert not missing["schema_ready"]
        unavailable = await run_report(client, "missing")
        assert unavailable.is_error and "not found" in str(unavailable)
        outside = await inspect_report(client, "outside", executable=False)
        assert outside["policy_allowed"] and not outside["connection_scope_allowed"]
        denied = await run_report(client, "outside")
        assert denied.is_error and "allowed connection_ids" in str(denied)
        for alias, expected in (("east", 18), ("west", 17)):
            await inspect_report(client, alias, executable=True)
            assert (await run_report(client, alias)).structured_content["data"] == [{"id": expected}]

        write_report(directory, aliases="west", backend="mysql")
        assert (await client.call_tool("reload_skills", {})).structured_content["changed"] == ["report"]
        wrong_backend = await inspect_report(client, "west", executable=False)
        assert wrong_backend["connection_scope_allowed"] and not wrong_backend["db_compatible"]
        invalid = await run_report(client, "west")
        assert invalid.is_error and "not compatible" in str(invalid)


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_snapshot_scope_and_live_readiness_have_different_lifetimes(reports, mode, tmp_path):
    server, directory = reports
    entered, resume = asyncio.Event(), asyncio.Event()

    class HoldFirstExecution(Middleware):
        async def on_call_tool(self, context, call_next):
            if context.message.name == "execute_query_skill" and not entered.is_set():
                entered.set()
                await resume.wait()
            return await call_next(context)

    server.add_middleware(HoldFirstExecution())
    async with Client(server, mode=mode) as client:
        await inspect_report(client, "west", executable=True)
        inflight = asyncio.create_task(run_report(client, "west"))
        try:
            await asyncio.wait_for(entered.wait(), timeout=5)
            write_report(directory, aliases="east", offset=100)
            receipt = (await client.call_tool("reload_skills", {})).structured_content
            assert receipt["changed"] == ["report"] and receipt["revision"] == 1
        finally:
            resume.set()
        assert (await inflight).structured_content["data"] == [{"id": 17}]
        await inspect_report(client, "west", executable=False)
        refused = await run_report(client, "west")
        assert refused.is_error and "allowed connection_ids" in str(refused)

        # A successful detail call is not a ticket to read after schema changes.
        await inspect_report(client, "east", executable=True)
        with closing(sqlite3.connect(tmp_path / "east.sqlite")) as db:
            db.execute("DROP TABLE batch")
            refused = await run_report(client, "east")
            assert refused.is_error and "batch" in str(refused)
            missing = await inspect_report(client, "east", executable=False)
            assert missing["missing_tables"] == ["batch"]
            db.execute("CREATE TABLE batch(id)")
        assert (await run_report(client, "east")).structured_content["data"] == [{"id": 118}]


@pytest.mark.parametrize("apps_enabled", [False, True], ids=["apps-off", "apps-on"])
async def test_direct_operation_resolves_template_from_the_catalog_it_started_with(
    reports, monkeypatch, apps_enabled,
):
    """Direct application calls do not go through the MCP snapshot middleware."""
    server, directory = reports
    runtime = server.gateway_runtime
    original = runtime.registry.get_adapter
    old_signature = skill_signature(runtime.catalog.get_skills_cache()["report"])

    def publish_during_connection_resolution(alias):
        monkeypatch.setattr(runtime.registry, "get_adapter", original)
        # Both versions grant west. The different result distinguishes templates.
        write_report(directory, aliases="west, east", offset=100, version="2.0")
        assert runtime.reload_skills()["changed"] == ["report"]
        return original(alias)

    monkeypatch.setattr(runtime.registry, "get_adapter", publish_during_connection_resolution)
    first = await execute_query_skill(runtime, "report", {}, NullContext(), "west")
    new_signature = skill_signature(runtime.catalog.get_skills_cache()["report"])
    assert new_signature != old_signature
    second = await execute_query_skill(runtime, "report", {}, NullContext(), "west")
    assert first.structured_content["data"] == [{"id": 17}]
    assert second.structured_content["data"] == [{"id": 117}]
    if apps_enabled:
        assert first.query_context.skill_version == "1.0"
        assert first.query_context.definition_signature == old_signature
        assert second.query_context.skill_version == "2.0"
        assert second.query_context.definition_signature == new_signature
    else:
        assert first.query_context is second.query_context is None
