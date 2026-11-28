"""Apps wire declarations and the unchanged query/authorization boundary."""

import asyncio
import json
import sqlite3
import sys

import pytest
from fastmcp import Client
from fastmcp.client.transports import StdioTransport
from mcp.client.extension import advertise

from sql_safety_executor import create_server, load_config
from sql_safety_executor.config.loader import ConfigError, explain_config
from sql_safety_executor.mcp.apps import CONTEXT_KEY, RESULT_VIEWER_URI
from tests.test_v38_config import bundle as bundle


@pytest.fixture
def apps_deployment(bundle, tmp_path):
    main, connections, skills, save = bundle
    main["apps"] = {"enabled": True}
    root = tmp_path / "apps-skills"
    report = root / "report"
    report.mkdir(parents=True)
    definition = report / "skill_def.md"
    definition.write_text(
        "---\nname: report\ntype: query\nsource: query.sql\nrisk: low\n"
        "description: Parameterized result\nparams:\n"
        "  n: {type: int, required: true}\n"
        "  flag: {type: bool}\n"
        "ui:\n  title: Sample\n  chart: {type: bar, x: n, y: n}\n"
        "  form: {order: [n, flag]}\n---\n", encoding="utf-8",
    )
    (report / "query.sql").write_text("SELECT :n AS n", encoding="utf-8")
    skills["skills"]["directory"] = str(root)
    connections["connections"]["demo"]["read"] = {"mode": "allowlist", "tables": ["orders"]}
    with sqlite3.connect(tmp_path / "db.sqlite") as database:
        database.executescript("CREATE TABLE orders(n); INSERT INTO orders VALUES(9007199254740993);")
    path = save(use_skills=True)
    return path, main, save, root


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_optional_apps_declarations_and_exact_reads(apps_deployment, enabled, mode):
    _, main, save, _ = apps_deployment
    main["apps"]["enabled"] = enabled
    server = create_server(load_config(save(use_skills=True)))
    async with Client(server, mode=mode) as client:
        tools = {tool.name: tool for tool in await client.list_tools()}
        assert "request_mutation_approval" in tools
        for name, tool in tools.items():
            ui = (tool.meta or {}).get("ui")
            if not enabled:
                assert ui is None
                continue
            assert ui["visibility"] == (["model", "app"] if name == "execute_query_skill" else ["model"])
            assert ui.get("resourceUri") == (RESULT_VIEWER_URI if name in {"query", "execute_query_skill"} else None)
        resources = await client.list_resources()
        assert any(str(resource.uri) == RESULT_VIEWER_URI for resource in resources) is enabled
        if enabled:
            resource = (await client.read_resource(RESULT_VIEWER_URI))[0]
            assert resource.mime_type == "text/html;profile=mcp-app"
            assert resource.meta["ui"]["csp"] == {}
            assert "<html" in resource.text.lower()
        big = {"$type": "integer", "value": "9007199254740993"}
        result = await client.call_tool("execute_query_skill", {
            "skill_name": "report", "params": {"n": "9007199254740993", "flag": "false"},
            "connection_id": "demo",
        })
        assert result.structured_content["data"] == [{"n": big}]
        assert json.loads(result.content[0].text)["data"] == [{"n": big}]
        if enabled:
            context = result.meta[CONTEXT_KEY]
            assert context["version"] == 1 and context["connection_id"] == "demo"
            assert context["parameters"] == {"n": big, "flag": False}
            assert context["parameter_schema"]["n"]["type"] == "int"
            assert context["ui"]["title"] == "Sample"
            assert len(context["definition_signature"]) == 64
            assert "_sql_template" not in context and "sql_template" not in context
            assert "SELECT :n" not in json.dumps(context)
        else:
            assert CONTEXT_KEY not in result.meta
        raw = await client.call_tool("query", {"sql": "SELECT n FROM orders", "connection_id": "demo"})
        assert raw.structured_content["data"] == [{"n": big}]
        assert CONTEXT_KEY not in raw.meta


@pytest.mark.parametrize("mode", ["auto", "legacy"])
@pytest.mark.parametrize("mime", [None, "text/html;profile=mcp-app", "text/plain"])
async def test_stdio_ui_metadata_is_static_and_headless_queries_work(apps_deployment, mode, mime):
    path, _, _, _ = apps_deployment
    extension = [] if mime is None else [advertise("io.modelcontextprotocol/ui", {"mimeTypes": [mime]})]
    transport = StdioTransport(command=sys.executable,
                              args=["-m", "sql_safety_executor", "serve", "--config", str(path)],
                              cwd=str(path.parent))
    async with Client(transport, mode=mode, extensions=extension, timeout=10) as client:
        tools = {tool.name: tool for tool in await client.list_tools()}
        assert tools["execute_query_skill"].meta["ui"]["visibility"] == ["model", "app"]
        assert tools["query"].meta["ui"]["visibility"] == ["model"]
        result = await client.call_tool("query", {"sql": "SELECT 9007199254740993 AS n"})
        assert result.structured_content["data"] == [{"n": {"$type": "integer", "value": "9007199254740993"}}]
        assert (await client.read_resource(RESULT_VIEWER_URI))[0].mime_type == "text/html;profile=mcp-app"


async def test_apps_requery_keeps_server_checks(apps_deployment):
    path, _, _, _ = apps_deployment
    server = create_server(load_config(path))
    async with Client(server) as client:
        for arguments in (
            {"skill_name": "report", "params": {"n": "bad"}},
            {"skill_name": "report", "params": {"n": 1, "extra": 2}},
            {"skill_name": "report", "params": {"n": 1}, "connection_id": "missing"},
        ):
            result = await client.call_tool("execute_query_skill", arguments, raise_on_error=False)
            assert result.is_error
        denied = await client.call_tool("query", {"sql": "SELECT * FROM sqlite_master"})
        assert denied.structured_content["success"] is False
        good = await client.call_tool("execute_query_skill", {"skill_name": "report", "params": {"n": 7}})
        assert good.structured_content["data"] == [{"n": 7}]


@pytest.mark.parametrize("value", ["true", 1, {}, None])
def test_apps_configuration_is_strict_and_offline(apps_deployment, value):
    _, main, save, _ = apps_deployment
    main["apps"] = {"enabled": value}
    with pytest.raises(ConfigError):
        load_config(save(use_skills=True))


def test_apps_configuration_explanation(apps_deployment):
    path, _, _, _ = apps_deployment
    assert "apps.enabled" in str(explain_config(load_config(path)))


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_apps_parameters_stay_out_of_disk_telemetry(apps_deployment, mode):
    path, main, save, root = apps_deployment
    main["observability"] = {"telemetry": {
        "enabled": True, "path": "apps-telemetry.jsonl", "sample_rate": 1.0,
    }}
    definition = root / "report" / "skill_def.md"
    definition.write_text(definition.read_text().replace(
        "  flag: {type: bool}",
        "  flag: {type: bool}\n  private_note: {type: str, required: true}",
    ), encoding="utf-8")
    sentinel = "private-app-parameter-7c09246a"
    server = create_server(load_config(save(use_skills=True)))
    async with Client(server, mode=mode) as client:
        result = await client.call_tool("execute_query_skill", {
            "skill_name": "report", "params": {"n": "7", "private_note": sentinel},
            "connection_id": "demo",
        })
        # The parameter is not interpolated into SQL or selected as row data.
        assert result.structured_content["data"] == [{"n": 7}]
        assert result.meta[CONTEXT_KEY]["parameters"]["private_note"] == sentinel
        assert sentinel not in json.dumps(result.structured_content)
        assert sentinel not in result.content[0].text

    telemetry = (path.parent / "apps-telemetry.jsonl").read_text(encoding="utf-8")
    records = [json.loads(line) for line in telemetry.splitlines()]
    assert [record["event"] for record in records] == ["tool_call_started", "tool_call_finished"]
    assert all(record["tool_name"] == "execute_query_skill" for record in records)
    assert records[-1]["success"] is True and records[-1]["connection_id"] == "demo"
    assert sentinel not in telemetry
    assert "private_note" not in telemetry
    assert CONTEXT_KEY not in telemetry
    assert "parameter_schema" not in telemetry


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_inflight_ui_and_sql_share_catalog_snapshot(apps_deployment, mode):
    from fastmcp.server.middleware import Middleware

    path, _, _, root = apps_deployment
    server = create_server(load_config(path))
    entered, release = asyncio.Event(), asyncio.Event()

    class HoldQuery(Middleware):
        held = False

        async def on_call_tool(self, context, call_next):
            if context.message.name == "execute_query_skill" and not self.held:
                self.held = True
                entered.set()
                await release.wait()
            return await call_next(context)

    server.add_middleware(HoldQuery())
    async with Client(server, mode=mode) as client:
        arguments = {"skill_name": "report", "params": {"n": "7"}, "connection_id": "demo"}
        old = asyncio.create_task(client.call_tool("execute_query_skill", arguments))
        await asyncio.wait_for(entered.wait(), 5)
        try:
            definition = root / "report" / "skill_def.md"
            definition.write_text(definition.read_text().replace("title: Sample", "title: Updated"))
            (root / "report" / "query.sql").write_text("SELECT :n + 1 AS n")
            assert (await client.call_tool("reload_skills", {})).structured_content["success"]
        finally:
            release.set()
        previous = await old
        current = await client.call_tool("execute_query_skill", arguments)
        assert previous.structured_content["data"] == [{"n": 7}]
        assert current.structured_content["data"] == [{"n": 8}]
        assert previous.meta[CONTEXT_KEY]["ui"]["title"] == "Sample"
        assert current.meta[CONTEXT_KEY]["ui"]["title"] == "Updated"
        assert previous.meta[CONTEXT_KEY]["definition_signature"] != current.meta[CONTEXT_KEY]["definition_signature"]
