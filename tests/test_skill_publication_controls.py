"""Per-instance publication permissions on isolated SQLite deployments."""

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from sql_safety_executor import create_server, load_config
from sql_safety_executor.config import ConfigError, explain_config
from sql_safety_executor.skills.catalog import SkillCatalog, SkillReloadError
from tests.test_mutation_skill_reload import (
    execute,
    observed,
    prepare,
    reload_deployment as reload_deployment,
    write_mutation,
)
from tests.test_v38_config import bundle as bundle


@pytest.mark.parametrize("publication", [
    True, {"query": "false"}, {"mutation": 1}, {"mutations": True},
])
def test_publication_requires_strict_boolean_fields(bundle, publication):
    _, _, settings, save = bundle
    settings["skills"]["publication"] = publication
    with pytest.raises(ConfigError, match=r"skills\.publication"):
        load_config(save(use_skills=True))


@pytest.mark.parametrize("mode", ["auto", "legacy"])
@pytest.mark.parametrize("enabled,writes,publication,allowed", [
    (False, True, {"query": True, "mutation": True}, set()),
    (True, False, {"mutation": True}, set()),
    (True, False, {"query": True, "mutation": True}, {"query"}),
    (True, True, {}, set()),
    (True, True, {"query": False, "mutation": False}, set()),
    (True, True, {"query": True}, {"query"}),
    (True, True, {"mutation": True}, {"mutation"}),
    (True, True, {"query": True, "mutation": True}, {"query", "mutation"}),
    (True, False, None, {"query"}),
    (True, True, None, {"query", "mutation"}),
])
async def test_publication_inventory_and_denial_before_discovery(
    bundle, tmp_path, monkeypatch, mode, enabled, writes, publication, allowed,
):
    main, _, settings, save = bundle
    main["apps"] = {"enabled": True}
    root = tmp_path / "skills"
    root.mkdir()
    skills = settings["skills"]
    skills.update(enabled=enabled, directory=str(root))
    skills["mutation"]["enabled"] = writes
    skills["mutation"]["mrtr"]["enabled"] = enabled and writes
    if publication is not None:
        skills["publication"] = publication
    config = load_config(save(use_skills=True))
    assert explain_config(config)["effective.skills"]["publication"] == {
        "mode": "legacy" if publication is None else "explicit",
        "query": "query" in allowed, "mutation": "mutation" in allowed,
    }
    server = create_server(config)
    runtime = server.gateway_runtime
    before = runtime.catalog

    def forbidden(*args, **kwargs):
        pytest.fail("A disabled publication started reading candidate files")

    monkeypatch.setattr(SkillCatalog, "discover", forbidden)
    async with Client(server, mode=mode) as client:
        tools = {tool.name: tool for tool in await client.list_tools()}
        expected = {
            "list_connections", "query", "check_connection", "list_tables",
            "describe_table", "get_full_schema", "sample",
        }
        if enabled:
            expected.update({"list_skills", "get_skill_detail", "execute_query_skill"})
            if writes:
                expected.update({"execute_mutation_skill", "request_mutation_approval"})
        if allowed:
            expected.add("reload_skills")
        assert set(tools) == expected
        if allowed:
            tool = tools["reload_skills"]
            assert tool.meta["ui"] == {"visibility": ["model"]}
            schema = tool.input_schema
            kind = schema["properties"]["skill_type"]
            if publication is None or len(allowed) == 2:
                assert kind["enum"] == ["query", "mutation"]
            else:
                assert kind["const"] in allowed
            if "query" in allowed:
                assert kind["default"] == "query"
            else:
                assert "default" not in kind and "skill_type" in schema["required"]

        for disabled in {"query", "mutation"} - allowed:
            with pytest.raises(SkillReloadError, match=f"{disabled}_reload_disabled"):
                runtime.reload_skills(disabled)
            result = await client.call_tool(
                "reload_skills", {"skill_type": disabled}, raise_on_error=False,
            )
            if publication is None and allowed:
                # Old clients receive the same structured Mutation refusal.
                assert result.structured_content["reason"] == "mutation_reload_disabled"
            else:
                assert result.is_error
        if "query" not in allowed:
            with pytest.raises(SkillReloadError, match="query_reload_disabled"):
                runtime.reload_skills()
            assert (await client.call_tool("reload_skills", {}, raise_on_error=False)).is_error
        assert runtime.catalog is before and runtime.catalog_revision == 0


@pytest.mark.parametrize("mode", ["auto", "legacy"])
@pytest.mark.parametrize("kind", ["query", "mutation"])
async def test_single_kind_publication_preserves_snapshot_and_previews(
    bundle, reload_deployment, mode, kind,
):
    _, _, settings, _ = bundle
    settings["skills"]["publication"] = {kind: True}
    server, runtime, root, path = reload_deployment()
    before = runtime.catalog
    args = {} if kind == "query" else {"skill_type": "mutation"}
    other = "mutation" if kind == "query" else "query"
    async with Client(server, mode=mode) as client:
        pending = await prepare(client)
        untouched = await prepare(client, "untouched")
        query = root / "report/query.sql"
        query.write_text("SELECT 42 AS n", encoding="utf-8")
        write_mutation(root, offset=10)
        denied = await client.call_tool(
            "reload_skills", {"skill_type": other}, raise_on_error=False,
        )
        assert denied.is_error
        assert runtime.catalog is before and len(runtime.tokens) == 2

        source = query if kind == "query" else root / "change-n/mutation.py"
        valid = source.read_bytes()
        source.write_bytes(b"")
        failed = (await client.call_tool("reload_skills", args)).structured_content
        assert not failed["success"] and failed["error_code"] == f"{kind}_reload_failed"
        assert runtime.catalog is before and runtime.catalog_revision == 0
        assert len(runtime.tokens) == 2 and observed(path) == 7

        source.write_bytes(valid)
        receipt = (await client.call_tool("reload_skills", args)).structured_content
        assert receipt["success"] and receipt["revision"] == 1
        assert receipt["skill_type"] == kind
        assert receipt["invalidated_previews"] == int(kind == "mutation")
        assert observed(path) == 7
        report = (await client.call_tool(
            "execute_query_skill", {"skill_name": "report", "params": {}},
        )).structured_content
        if kind == "query":
            assert report["data"] == [{"n": 42}] and receipt["changed"] == ["report"]
            assert (await execute(client, pending))["success"]
        else:
            assert report["data"] == [{"n": 7}] and receipt["changed"] == ["change-n"]
            with pytest.raises(ToolError, match="preview_token"):
                await execute(client, pending)
            assert (await execute(client, untouched, "untouched"))["success"]
        assert observed(path) == 8
