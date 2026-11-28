"""Apps-off skips presentation work while retaining the real query contracts."""

import json
import sqlite3
from unittest.mock import Mock

from fastmcp import Client
import pytest
import yaml

from sql_safety_executor import create_server, load_config
from sql_safety_executor.core import runtime as runtime_module
from sql_safety_executor.mcp import apps
from sql_safety_executor.skills import tools as skill_tools
from tests.test_v38_config import bundle as bundle


BIG_INTEGER = 9007199254740993
BIG_TAG = {"$type": "integer", "value": str(BIG_INTEGER)}


@pytest.fixture
def deployment_factory(bundle, tmp_path):
    main, connections, skills, save = bundle
    root = tmp_path / "isolation-skills"
    root.mkdir()
    for name, sql in {
        "report": "SELECT value FROM numbers WHERE value >= :minimum ORDER BY value DESC",
        "broken": "SELECT absent FROM numbers WHERE value >= :minimum",
        "denied": "SELECT value FROM private_numbers WHERE value >= :minimum",
    }.items():
        directory = root / name
        directory.mkdir()
        definition = {
            "name": name, "type": "query", "source": "query.sql", "risk": "low",
            "connection_ids": ["demo"],
            "params": {
                "minimum": {"type": "int", "required": True},
                "flag": {"type": "bool"}, "label": {"type": "str"},
            },
            "ui": {
                "title": "Isolation report",
                "chart": {"type": "bar", "x": "value", "y": "value"},
                "form": {"order": ["minimum", "flag", "label"]},
            },
        }
        (directory / "skill_def.md").write_text(
            "---\n" + yaml.safe_dump(definition) + "---\n", encoding="utf-8",
        )
        (directory / "query.sql").write_text(sql, encoding="utf-8")
    mutation = root / "write-only"
    mutation.mkdir()
    (mutation / "skill_def.md").write_text(
        "---\nname: write-only\ntype: mutation\nsource: mutation.py\nrisk: low\nparams: {}\n---\n",
        encoding="utf-8",
    )
    (mutation / "mutation.py").write_text(
        "raise AssertionError('Disabled mutation code must never be imported')\n", encoding="utf-8",
    )
    with sqlite3.connect(tmp_path / "db.sqlite") as db:
        db.execute("CREATE TABLE numbers(value INTEGER)")
        db.executemany("INSERT INTO numbers VALUES(?)", [(BIG_INTEGER,), (20,)])
        db.execute("CREATE TABLE private_numbers(value INTEGER)")
        db.execute("INSERT INTO private_numbers VALUES(99)")
    connections["connections"]["demo"]["read"] = {"mode": "allowlist", "tables": ["numbers"]}
    connections["connections"]["other"] = {
        "type": "sqlite", "sqlite": {"path": "db.sqlite"},
        "read": {"mode": "allowlist", "tables": ["numbers"]},
    }
    skills["skills"]["directory"] = str(root)
    skills["skills"]["mutation"]["enabled"] = False
    skills["skills"]["mutation"]["mrtr"]["enabled"] = False
    skills["skills"]["audit"]["queries"] = True
    # Limits remain a shared execution contract, including when Apps is off.
    main["limits"] = {"result_rows": 1, "result_chars": 256}
    servers = []

    def factory(enabled):
        main["apps"] = {"enabled": enabled}
        skills["skills"]["audit"]["path"] = str(tmp_path / f"audit-{enabled}.jsonl")
        server = create_server(load_config(save(use_skills=True)))
        servers.append(server)
        return server, root

    yield factory
    for server in servers:
        server.gateway_runtime.close()


def forbid_presentation(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("Apps-off executed presentation construction, hashing or copying")

    for name in ("QueryExecutionContext", "skill_signature", "deepcopy"):
        monkeypatch.setattr(skill_tools, name, forbidden)


def without_presentation_metadata(result):
    return {key: value for key, value in (result.meta or {}).items()
            if key not in {"execution_ms", apps.CONTEXT_KEY}}


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_closed_server_skips_presentation_and_matches_open_contracts(deployment_factory, monkeypatch, mode):
    cases = [
        ("execute_query_skill", {"skill_name": "report", "params": {"minimum": "0", "flag": "false", "label": ""}}),
        ("query", {"sql": "SELECT value FROM numbers ORDER BY value DESC"}),
        ("sample", {"table_name": "numbers", "limit": 10}),
        ("execute_query_skill", {"skill_name": "report", "params": {"minimum": str(BIG_INTEGER + 1)}}),
        ("execute_query_skill", {"skill_name": "broken", "params": {"minimum": "0"}}),
        ("execute_query_skill", {"skill_name": "denied", "params": {"minimum": "0"}}),
        ("query", {"sql": "SELECT value FROM private_numbers"}),
        ("execute_query_skill", {"skill_name": "report", "params": {"minimum": "not-an-integer"}}),
        ("execute_query_skill", {"skill_name": "report", "params": {}}),
        ("execute_query_skill", {"skill_name": "report", "params": {"minimum": 0, "extra": 1}}),
        ("execute_query_skill", {"skill_name": "report", "params": {"minimum": 0}, "connection_id": "other"}),
        ("execute_query_skill", {"skill_name": "report", "params": {"minimum": 0}, "connection_id": "missing"}),
        ("execute_query_skill", {"skill_name": "write-only", "params": {}}),
    ]
    enabled, _ = deployment_factory(True)
    async with Client(enabled, mode=mode) as client:
        reference = [await client.call_tool(name, arguments, raise_on_error=False)
                     for name, arguments in cases]
    assert reference[0].meta[apps.CONTEXT_KEY]["parameters"] == {"minimum": 0, "flag": False, "label": ""}

    with monkeypatch.context() as blocked:
        forbid_presentation(blocked)
        blocked.setattr(apps, "result_viewer_html", lambda: pytest.fail("Apps-off loaded the HTML resource"))
        disabled, _ = deployment_factory(False)
        async with Client(disabled, mode=mode) as client:
            assert all("ui" not in (tool.meta or {}) for tool in await client.list_tools())
            assert apps.RESULT_VIEWER_URI not in {str(resource.uri) for resource in await client.list_resources()}
            results = [await client.call_tool(name, arguments, raise_on_error=False)
                       for name, arguments in cases]
            # An error/refusal must not poison the next legitimate query.
            recovered = await client.call_tool("execute_query_skill", cases[0][1])
            assert recovered.structured_content["data"] == [{"value": BIG_TAG}]
            assert apps.CONTEXT_KEY not in recovered.meta
            assert disabled.gateway_runtime.registry._adapters.keys() == {"demo"}

    for expected, actual in zip(reference, results, strict=True):
        assert actual.is_error == expected.is_error
        assert actual.structured_content == expected.structured_content
        assert actual.content == expected.content
        assert without_presentation_metadata(actual) == without_presentation_metadata(expected)
        assert apps.CONTEXT_KEY not in (actual.meta or {})
    for actual in results[:3]:
        assert actual.structured_content["data"] == [{"value": BIG_TAG}]
        assert actual.structured_content["row_count"] == 1
        assert actual.structured_content["total_rows"] == 2
        assert actual.structured_content["truncated"] is True
        assert json.loads(actual.content[0].text) == actual.structured_content
    assert results[3].structured_content["data"] == [] and results[3].structured_content["success"]
    assert results[4].structured_content["error_code"] == "unknown_column"
    assert results[5].structured_content["error_code"] == "table_access_denied"
    assert results[6].structured_content["error_code"] == "table_access_denied"
    assert all(result.is_error for result in results[7:])
    assert "expected 'query'" in results[-1].content[0].text


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_closed_reload_keeps_ui_validation_and_shared_definition_signatures(deployment_factory, monkeypatch, mode):
    disabled, root = deployment_factory(False)
    runtime = disabled.gateway_runtime
    original = runtime.catalog
    definition = root / "report" / "skill_def.md"
    valid = definition.read_text(encoding="utf-8")
    shared_signature = Mock(wraps=runtime_module.skill_signature)
    monkeypatch.setattr(runtime_module, "skill_signature", shared_signature)
    with monkeypatch.context() as blocked:
        forbid_presentation(blocked)
        async with Client(disabled, mode=mode) as client:
            definition.write_text(
                valid.replace("  chart:\n", "  chart:\n    initially_open: 'true'\n"),
                encoding="utf-8",
            )
            rejected = (await client.call_tool("reload_skills", {})).structured_content
            assert rejected["success"] is False and rejected["reason"] == "invalid_skill_definition"
            assert runtime.catalog is original and runtime.catalog_revision == 0
            unchanged = await client.call_tool("execute_query_skill", {"skill_name": "report", "params": {"minimum": 0}})
            assert unchanged.structured_content["data"] == [{"value": BIG_TAG}]
            assert apps.CONTEXT_KEY not in unchanged.meta

            updated = valid.replace("  chart:\n", "  chart:\n    initially_open: true\n").replace(
                "  title:", "  table:\n    priority_columns: [value]\n  title:",
            )
            definition.write_text(updated, encoding="utf-8")
            published = (await client.call_tool("reload_skills", {})).structured_content
            assert published["success"] is True and published["changed"] == ["report"]
            assert runtime.catalog is not original
            current_ui = runtime.catalog.get_skills_cache()["report"].ui
            assert current_ui["table"] == {"priority_columns": ["value"]}
            assert current_ui["chart"]["initially_open"] is True
            assert "table" not in original.get_skills_cache()["report"].ui
            assert any(call.args[0].name == "report" for call in shared_signature.call_args_list)
            current = await client.call_tool("execute_query_skill", {"skill_name": "report", "params": {"minimum": "0"}})
            assert current.structured_content == unchanged.structured_content
            assert apps.CONTEXT_KEY not in current.meta
