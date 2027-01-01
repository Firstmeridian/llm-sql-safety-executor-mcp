"""Query presentation stays faithful to execution and the common read contract."""

import asyncio
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
import sqlite3

from fastmcp import Client
from pydantic_core import to_json
import pytest
import yaml

from sql_safety_executor import create_server, load_config
from sql_safety_executor.config.models import Limits
from sql_safety_executor.core.results import _prepare_read_result, _serialize_result
from sql_safety_executor.core.schema import get_table_summary
from sql_safety_executor.core.types import NullContext, OperationError
from sql_safety_executor.skills.catalog import _parse_skill_md, SkillCatalog, SkillReloadError, skill_signature
from sql_safety_executor.skills.tools import execute_query_skill
from sql_safety_executor.skills.ui import validate_ui
from tests.test_v38_config import bundle as bundle


SAFE = (1 << 53) - 1
UI = {
    "title": "Report",
    "metric_note": "Wait time ignores missing durations.",
    "empty_note": "No visits in this window.",
    "columns": {"value": {"label": "Value", "format": "integer"}},
    "chart": {"type": "bar", "x": "value", "y": "value"},
    "form": {"order": ["minimum"]},
}


def write_skill(root, *, ui=UI, sql="SELECT value FROM numbers WHERE value >= :minimum ORDER BY value",
                params=None):
    directory = root / "report"
    directory.mkdir(exist_ok=True)
    declaration = {
        "name": "report", "type": "query", "source": "query.sql", "risk": "low",
        "params": params if params is not None else {"minimum": {"type": "int", "required": True}},
    }
    if ui is not None:
        declaration["ui"] = ui
    (directory / "skill_def.md").write_text("---\n" + yaml.safe_dump(declaration) + "---\n", encoding="utf-8")
    (directory / "query.sql").write_text(sql, encoding="utf-8")
    return directory / "skill_def.md"


@pytest.fixture
def deployment(bundle, tmp_path):
    main, connections, skills, save = bundle
    main["apps"] = {"enabled": True}
    root = tmp_path / "query-skills"
    root.mkdir()
    write_skill(root)
    skills["skills"]["directory"] = str(root)
    skills["skills"]["mutation"]["enabled"] = False
    skills["skills"]["mutation"]["mrtr"]["enabled"] = False
    connections["connections"]["demo"]["read"] = {"mode": "allowlist", "tables": ["numbers"]}
    with sqlite3.connect(tmp_path / "db.sqlite") as db:
        db.execute("CREATE TABLE numbers(value INTEGER)")
        db.executemany("INSERT INTO numbers VALUES (?)", [(SAFE,), (SAFE + 1,), ((1 << 63) - 1,)])
    server = create_server(load_config(save(use_skills=True)))
    try:
        yield server, server.gateway_runtime, root
    finally:
        server.gateway_runtime.close()


@pytest.mark.parametrize("value", [-((1 << 64) - 1), -(1 << 63), -SAFE - 1, -SAFE,
                                  -1, 0, SAFE, SAFE + 1, (1 << 63) - 1, (1 << 64) - 1])
def test_read_integer_boundaries(value):
    expected = value if -SAFE <= value <= SAFE else {"$type": "integer", "value": str(value)}
    assert _serialize_result(value) == expected
    assert _serialize_result({"v": [value]}) == {"v": [expected]}
    assert _serialize_result(True) is True
    assert _serialize_result(False) is False


def test_integer_tag_counts_toward_character_limit():
    data = [{"value": SAFE + 1}]
    expected = [{"value": {"$type": "integer", "value": str(SAFE + 1)}}]
    size = len(to_json(expected).decode("utf-8"))
    runtime = SimpleNamespace(config=SimpleNamespace(server=SimpleNamespace(limits=Limits(result_chars=size))))
    assert _prepare_read_result(runtime, data)["data"] == expected
    runtime.config.server.limits = Limits(result_chars=size - 1)
    result = _prepare_read_result(runtime, data)
    assert result["data"] == [] and result["truncation_reason"] == "char_limit"


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_three_read_paths_keep_large_integers(deployment, mode):
    server, _, _ = deployment
    async with Client(server, mode=mode) as client:
        for name, arguments in [
            ("query", {"sql": "SELECT value FROM numbers ORDER BY value"}),
            ("execute_query_skill", {"skill_name": "report", "params": {"minimum": str(SAFE)}}),
            ("sample", {"table_name": "numbers", "limit": 10}),
        ]:
            result = await client.call_tool(name, arguments)
            payload = result.structured_content
            assert payload["success"]
            values = [row["value"] for row in payload["data"]]
            assert SAFE in values
            assert {"$type": "integer", "value": str(SAFE + 1)} in values
            assert {"$type": "integer", "value": str((1 << 63) - 1)} in values
            assert '"$type":"integer"' in result.content[0].text.replace(" ", "")


@pytest.mark.parametrize("as_mapping", [False, True])
async def test_internal_exact_count_uses_native_integer(deployment, monkeypatch, as_mapping):
    _, runtime, _ = deployment
    adapter = runtime.registry.get_adapter("demo")
    original = adapter.execute_read
    synthetic_count = (1 << 63) - 1

    def read_count(sql, *args, **kwargs):
        assert sql.startswith("SELECT COUNT(*)")
        # Exercise an actual DBAPI/SQLAlchemy scalar, without creating an
        # impractical number of fixture rows. Mapping adapters remain supported.
        rows = original(f"SELECT {synthetic_count} AS total_rows", *args, **kwargs)
        return [dict(rows[0]._mapping)] if as_mapping else rows

    monkeypatch.setattr(adapter, "execute_read", read_count)
    result = await get_table_summary(runtime, "numbers", NullContext(), exact_count=True)
    assert result.structured_content["success"]
    assert result.structured_content["row_count"] == synthetic_count
    assert result.structured_content["row_count_approximate"] is False
    assert result.structured_content["is_large"] is True


@pytest.mark.parametrize("ui", [
    None,
    [],
    {"script": "alert(1)"},
    {"title": 42},
    {"metric_note": 0},
    {"metric_note": "   "},
    {"empty_note": {"content": "none"}},
    {"empty_note": "a" * 513},
    {"columns": []},
    {"columns": {"value": {"formatter": "function(){}"}}},
    {"columns": {"value": {"format": "html"}}},
    {"columns": {"value": {"unit": []}}},
    {"table": []},
    {"table": {"columns": ["value"]}},
    {"table": {"priority_columns": "value"}},
    {"table": {"priority_columns": []}},
    {"table": {"priority_columns": ["value", "value"]}},
    {"table": {"priority_columns": ["value", " "]}},
    {"table": {"priority_columns": ["value", 5]}},
    {"table": {"priority_columns": [f"column_{index}" for index in range(101)]}},
    {"chart": {"type": "pie", "x": "value", "y": "value"}},
    {"chart": {"type": "bar", "x": "value"}},
    {"chart": {"type": "bar", "x": "value", "y": "value", "aggregate": "sum"}},
    {"chart": {"type": "bar", "x": "value", "y": "value", "initially_open": "true"}},
    {"chart": {"type": "bar", "x": "value", "y": "value", "initially_open": 1}},
    {"form": {"params": {"minimum": {"type": "str"}}}},
    {"form": {"order": "minimum"}},
    {"form": {"order": ["minimum", "minimum"]}},
    {"form": {"order": ["missing"]}},
])
def test_invalid_ui_rejects_definition(tmp_path, ui):
    path = write_skill(tmp_path, ui={})
    declaration = yaml.safe_load(path.read_text().split("---")[1])
    declaration["ui"] = ui
    path.write_text("---\n" + yaml.safe_dump(declaration) + "---\n", encoding="utf-8")
    with pytest.raises(ValueError, match="ui"):
        _parse_skill_md(path, "report")


def test_ui_accepts_literal_labels_and_is_query_only(tmp_path):
    ui = deepcopy(UI)
    ui["columns"]["__proto__"] = {"label": "<b>Untrusted label</b>", "format": "text"}
    ui["columns"]["a.b"] = {"unit": "CNY"}
    ui["table"] = {"priority_columns": ["a.b", "__proto__", " exact result label "]}
    ui["chart"]["initially_open"] = False
    path = write_skill(tmp_path, ui=ui)
    meta = _parse_skill_md(path, "report")
    assert meta.ui == ui
    path = write_skill(tmp_path, ui=None)
    assert _parse_skill_md(path, "report").ui is None
    path = write_skill(tmp_path, ui=ui)
    path.write_text(path.read_text().replace("type: query", "type: mutation").replace("source: query.sql", "source: mutation.py"))
    with pytest.raises(ValueError, match="only supported for query"):
        _parse_skill_md(path, "report")
    with pytest.raises(ValueError):
        validate_ui({"columns": {"v": {"label": object()}}}, {}, Path("skill_def.md"))


def test_invalid_ui_at_startup_isolated_like_other_bad_definitions(tmp_path, caplog):
    write_skill(tmp_path, ui={"chart": {"type": "pie", "x": "value", "y": "value"}})
    catalog = SkillCatalog()
    assert catalog.discover(tmp_path) == {}
    assert "Failed to parse" in caplog.text and "ui.chart" in caplog.text


async def test_failed_read_keeps_execution_context_without_changing_error_contract(deployment):
    _, runtime, root = deployment
    write_skill(root, sql="SELECT absent FROM numbers WHERE value >= :minimum")
    runtime.reload_skills()
    result = await execute_query_skill(runtime, "report", {"minimum": "0"}, NullContext())
    assert result.structured_content["success"] is False
    assert result.query_context.parameters == {"minimum": 0}
    assert result.query_context.ui == UI
    assert result.meta["success"] is False
    assert "data" not in result.structured_content


async def test_context_contains_copies_of_normalized_parameters(deployment):
    _, runtime, root = deployment
    params = {
        "minimum": {"type": "int", "required": True, "min": SAFE, "enum": [SAFE, SAFE + 1]},
        "flag": {"type": "bool"}, "scale": {"type": "float"}, "label": {"type": "str"},
        "omitted": {"type": "str"},
    }
    write_skill(root, params=params)
    runtime.reload_skills()
    original = runtime.catalog.get_skills_cache()["report"]
    arguments = {"minimum": str(SAFE + 1), "flag": "false", "scale": "0", "label": ""}
    result = await execute_query_skill(runtime, "report", arguments, NullContext())
    context = result.query_context
    assert context is not None
    assert context.parameters == {"minimum": SAFE + 1, "flag": False, "scale": 0.0, "label": ""}
    assert context.connection_id == "demo" and context.db_type == "sqlite"
    assert context.definition_signature == skill_signature(original)
    assert context.parameter_schema == params and context.ui == UI
    assert set(asdict(context)) == {"skill_name", "skill_version", "definition_signature", "parameter_schema",
                                   "parameters", "ui", "connection_id", "db_type"}
    original.params["minimum"]["enum"].append(SAFE + 2)
    original.ui["columns"]["value"]["label"] = "changed"
    arguments["minimum"] = "different"
    assert context.parameter_schema["minimum"]["enum"] == [SAFE, SAFE + 1]
    assert context.ui["columns"]["value"]["label"] == "Value"
    assert context.parameters["minimum"] == SAFE + 1
    # No automatic acceptance or second Schema is added for invalid parameters.
    with pytest.raises(OperationError, match="Unexpected parameter"):
        await execute_query_skill(runtime, "report", {"unknown": 1}, NullContext())


async def test_ui_reload_is_atomic_and_changes_definition_identity(deployment):
    _, runtime, root = deployment
    original = runtime.catalog
    before = skill_signature(original.get_skills_cache()["report"])
    write_skill(root, ui={"table": {"priority_columns": ["value", "value"]}})
    with pytest.raises(SkillReloadError, match="invalid_skill_definition"):
        runtime.reload_skills()
    assert runtime.catalog is original
    updated = deepcopy(UI)
    updated["table"] = {"priority_columns": ["value"]}
    updated["chart"]["initially_open"] = True
    write_skill(root, ui=updated)
    receipt = runtime.reload_skills()
    assert receipt["changed"] == ["report"]
    result = await execute_query_skill(runtime, "report", {"minimum": "0"}, NullContext())
    assert result.query_context.ui == updated
    assert result.query_context.definition_signature != before


async def test_inflight_context_uses_same_snapshot_as_sql(deployment):
    _, runtime, root = deployment
    entered, release = asyncio.Event(), asyncio.Event()
    old_signature = skill_signature(runtime.catalog.get_skills_cache()["report"])

    class PausingContext(NullContext):
        async def info(self, message):
            if message.startswith("Executing query skill"):
                entered.set()
                await release.wait()

    async def old_request():
        with runtime.catalog_snapshot():
            return await execute_query_skill(runtime, "report", {"minimum": str(SAFE)}, PausingContext())

    task = asyncio.create_task(old_request())
    await asyncio.wait_for(entered.wait(), timeout=5)
    try:
        updated = deepcopy(UI)
        updated["title"] = "New definition"
        write_skill(root, ui=updated, sql="SELECT 7 AS value WHERE :minimum >= 0")
        runtime.reload_skills()
    finally:
        release.set()
    old = await task
    assert old.query_context.definition_signature == old_signature
    assert old.query_context.ui == UI
    assert old.structured_content["data"][0]["value"] == SAFE
    with runtime.catalog_snapshot():
        new = await execute_query_skill(runtime, "report", {"minimum": str(SAFE)}, NullContext())
    assert new.structured_content["data"] == [{"value": 7}]
    assert new.query_context.ui == updated
    assert new.query_context.definition_signature != old_signature
