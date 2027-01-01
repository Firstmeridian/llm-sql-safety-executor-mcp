#!/usr/bin/env python3
"""Run with an isolated wheel interpreter; validate imports/prompts/stdio from /tmp."""

import asyncio
import hashlib
from importlib.metadata import distribution
from importlib.resources import files
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import tomllib


def first_use(directory):
    """Exercise the installed package with no checkout, Node or active Host."""
    commands = {ep.name: ep.value for ep in distribution("llm-sql-safety-executor-mcp").entry_points
                if ep.group == "console_scripts"}
    for command in ("sql-safety-executor", "llm-sql-safety-executor-mcp"):
        assert commands[command] == "sql_safety_executor.cli:main"

    def run(*args, status=0):
        result = subprocess.run(
            [sys.executable, "-I", "-m", "sql_safety_executor", *map(str, args)],
            cwd=directory, capture_output=True, encoding="utf-8", timeout=150,
        )
        if result.returncode != status:
            # --json diagnostics go to stdout. Do not lose the actual failure
            # code when an initialization or stdio check fails in CI.
            diagnostic = ""
            if "--json" in args:
                try:
                    receipt = json.loads(result.stdout)
                    diagnostic = receipt.get("errors", (receipt.get("error"), receipt.get("hint")))
                except (ValueError, AttributeError):
                    diagnostic = "invalid diagnostic JSON"
            raise AssertionError((args[:2], result.returncode, diagnostic, result.stderr))
        return result.stdout

    runtime = json.loads(run("doctor", "sqlite", "--json"))
    assert runtime["ok"] and runtime["executable"] == sys.executable
    assert runtime["server"] == distribution("llm-sql-safety-executor-mcp").version
    assert runtime["sqlite"] == sqlite3.sqlite_version and runtime["minimum"] == "3.53.1"
    folder = directory / "first report 月报"
    cfg = json.loads(run("init", "demo", "--dir", folder, "--json"))["config"]
    expected = folder / "server.toml"
    assert Path(cfg).is_absolute() and Path(cfg).samefile(expected)
    prior = (folder / "demo.db").read_bytes()
    repeated = json.loads(run("init", "demo", "--dir", folder, "--json", status=2))
    assert repeated["errors"][0]["code"] == "destination_exists"
    status = json.loads(run("config", "check", "--config", cfg, "--json"))
    assert status["skills"]["publication"] == {"query": False, "mutation": False, "mode": "explicit"}
    result = json.loads(run("doctor", "demo", "--dir", folder, "--json"))
    assert result["ok"] and result["orders"] == 5 and result["january_revenue"] == "1709.93"
    assert result["february"] == [] and result["running_host"] == "unverified"
    assert [(r["date"], r["order_count"], r["revenue"]) for r in result["january"]] == [
        ("2026-01-10", 1, 1349.98), ("2026-01-11", 1, 84.99), ("2026-01-12", 1, 45.0),
        ("2026-01-13", 1, 139.97), ("2026-01-14", 1, 89.99),
    ]
    assert prior == (folder / "demo.db").read_bytes()
    # Moving a deployment changes the resolved child files even if both
    # server.toml files still contain the same relative references.
    other = directory / "candidate 月报"
    other.mkdir()
    for name in ("server.toml", "connections.toml", "skills.toml"):
        shutil.copyfile(folder / name, other / name)
    (other / "skills").mkdir()
    plan = json.loads(run("config", "plan", "--baseline", cfg,
                          "--config", other / "server.toml", "--json"))
    assert plan["ok"] and plan["restart_for_config_changes"]
    assert {"files.connections", "files.skills", "connections.demo.sqlite.path",
            "skills.directory"} <= set(plan["changed_fields"])
    assert not (other / "demo.db").exists()
    for fmt, key in (("codex", "mcp_servers"), ("vscode", "servers"), ("json", "mcpServers")):
        text = run("config", "host", "--config", cfg, "--format", fmt)
        entry = (tomllib.loads(text) if fmt == "codex" else json.loads(text))[key]["sql-safety"]
        assert entry["command"] == sys.executable
        args = entry["args"]
        assert args[:-1] == ["-I", "-m", "sql_safety_executor", "serve", "--config"]
        # macOS /var and Windows short TEMP names can alias the same file.
        supplied = Path(args[-1])
        assert supplied.is_absolute() and supplied.samefile(expected) and supplied.samefile(cfg)
        if fmt == "codex":
            required = run("config", "host", "--config", cfg, "--format", fmt, "--codex-required")
            assert "required" not in entry and "startup_timeout_sec" not in entry
            assert tomllib.loads(required)["mcp_servers"]["sql-safety"] == {
                **entry, "required": True, "startup_timeout_sec": 90,
            }


async def check(directory):
    from sql_safety_executor.mcp.bootstrap import prepare_framework

    prepare_framework()
    from fastmcp import Client
    from fastmcp.client.transports import StdioTransport
    import sql_safety_executor

    assert "site-packages" in sql_safety_executor.__file__, sql_safety_executor.__file__
    # An installed server serves its prebuilt resource without a Node runtime.
    empty_bin = directory / "empty-bin"
    empty_bin.mkdir()
    os.environ["PATH"] = str(empty_bin)
    assert shutil.which("node") is None and shutil.which("npm") is None
    first_use(directory)
    assets = files("sql_safety_executor").joinpath("mcp/apps/assets")
    html_bytes = assets.joinpath("result_viewer.html").read_bytes()
    manifest = json.loads(assets.joinpath("manifest.json").read_text(encoding="utf-8"))
    bundle_hash = hashlib.sha256(html_bytes).hexdigest()
    assert manifest["schema_version"] == 1
    assert manifest["sha256"] == bundle_hash and manifest["bytes"] == len(html_bytes)
    assert html_bytes
    assert assets.joinpath("THIRD_PARTY_LICENSES.txt").read_text(encoding="utf-8").strip()

    # Disposable local fixtures exercise the same value contract with Apps off
    # and on. No configured connection, grant, or business database is used.
    with sqlite3.connect(directory / "wheel-read.sqlite") as db:
        db.execute("CREATE TABLE wheel_values(n INTEGER)")
        db.execute("INSERT INTO wheel_values VALUES(9007199254740993)")
    read_skill = directory / "wheel-query-skills" / "wheel-read"
    read_skill.mkdir(parents=True)
    (read_skill / "skill_def.md").write_text(
        "---\nname: wheel-read\ntype: query\nsource: query.sql\n"
        "risk: low\nparams:\n  value:\n    type: int\n    required: true\n"
        "ui:\n  title: Wheel read\n---\nInstalled Query Skill.\n", encoding="utf-8",
    )
    (read_skill / "query.sql").write_text(
        "SELECT n FROM wheel_values WHERE n=:value", encoding="utf-8",
    )
    (directory / "read-skills.toml").write_text(
        'schema_version=1\n[skills]\nenabled=true\ndirectory="wheel-query-skills"\n'
        '[skills.audit]\npath="read-audit.jsonl"\n', encoding="utf-8",
    )
    config = directory / "server.toml"
    read_config = (
        'schema_version=1\n[files]\nconnections="connections.toml"\n'
        'skills="read-skills.toml"\n[server]\ndefault_connection="test"\n'
    )
    config.write_text(read_config)
    (directory / "connections.toml").write_text(
        'schema_version=1\n[connections.test]\ntype="sqlite"\n'
        'sqlite.path="wheel-read.sqlite"\nread.mode="all"\n'
    )
    (directory / ".env").write_text("FASTMCP_STRICT_INPUT_VALIDATION=invalid\n")
    subprocess.run(
        [
            sys.executable,
            "-m",
            "sql_safety_executor",
            "config",
            "check",
            "--config",
            str(config),
        ],
        check=True,
        cwd=directory,
    )
    viewer_uri = "ui://sql-safety-executor/results-v1.html"
    for enabled in (False, True):
        config.write_text(read_config + f'\n[apps]\nenabled={str(enabled).lower()}\n')
        for mode, protocol in [("auto", "2026-07-28"), ("legacy", "2025-11-25")]:
            transport = StdioTransport(
                command=sys.executable,
                args=["-m", "sql_safety_executor", "serve", "--config", str(config)],
                cwd=str(directory),
            )
            async with Client(transport, mode=mode) as client:
                assert client.protocol_version == protocol
                assistant = str(await client.get_prompt("sql_assistant"))
                assert "connection_id" in assistant
                for guidance in (client.instructions, assistant):
                    assert "Do not substitute raw SQL for a required report" in guidance
                    assert "independently authorized equivalent" in guidance
                result = await client.call_tool("query", {"sql": "SELECT 1 AS value"})
                assert result.structured_content["data"] == [{"value": 1}]
                tools = {tool.name: tool for tool in await client.list_tools()}
                for name in ("query", "execute_query_skill"):
                    assert "A refusal gives no result" in (tools[name].description or "")
                resources = await client.list_resources()
                assert (viewer_uri in {str(resource.uri) for resource in resources}) is enabled
                if enabled:
                    for name, tool in tools.items():
                        audience = ["model", "app"] if name == "execute_query_skill" else ["model"]
                        assert tool.meta["ui"]["visibility"] == audience
                    for name in ("query", "execute_query_skill"):
                        assert tools[name].meta["ui"]["resourceUri"] == viewer_uri
                    contents = await client.read_resource(viewer_uri)
                    assert len(contents) == 1 and contents[0].mime_type == "text/html;profile=mcp-app"
                    assert hashlib.sha256(contents[0].text.encode("utf-8")).hexdigest() == bundle_hash
                    ui = contents[0].meta["ui"]
                    assert "csp" in ui and not ui.get("permissions")
                    assert all(not ui["csp"].get(key) for key in (
                        "connectDomains", "resourceDomains", "frameDomains", "baseUriDomains",
                    ))
                else:
                    assert all("ui" not in (tool.meta or {}) for tool in tools.values())
                for name, arguments in (
                    ("query", {"sql": "SELECT n FROM wheel_values"}),
                    ("sample", {"table_name": "wheel_values"}),
                    ("execute_query_skill", {"skill_name": "wheel-read", "params": {"value": "9007199254740993"}}),
                ):
                    value = await client.call_tool(name, arguments)
                    assert value.structured_content["data"] == [
                        {"n": {"$type": "integer", "value": "9007199254740993"}}
                    ]
                    for block in value.content:
                        if block.type == "text":
                            assert json.loads(block.text) == value.structured_content
                    if name == "execute_query_skill":
                        context = (value.meta or {}).get("sql-safety-executor/apps")
                        assert bool(context) is enabled
                        if enabled:
                            assert context["connection_id"] == "test"
                            assert context["parameters"]["value"] == {"$type": "integer", "value": "9007199254740993"}

    # Exercise optional write descriptions from the installed wheel without
    # opening a database or invoking any preview/execute callback.
    skill = directory / "wheel-skills" / "wheel-probe"
    skill.mkdir(parents=True)
    (skill / "skill_def.md").write_text(
        "---\nname: wheel-probe\ntype: mutation\nsource: mutation.py\n"
        "risk: low\nrequires_confirmation: true\nparams: {}\n---\nWheel probe.\n",
        encoding="utf-8",
    )
    (skill / "mutation.py").write_text(
        "from sql_safety_executor.skills import ManagedMutationBase, ManagedMutationPlan\n"
        "class Mutation(ManagedMutationBase):\n"
        "    managed_plan = ManagedMutationPlan(\n"
        "        sql='INSERT INTO probe VALUES (1)', parameters=(), expected_rowcount=1)\n"
        "    def validate(self, params): raise AssertionError('enumeration only')\n"
        "    def preview(self, params): raise AssertionError('enumeration only')\n",
        encoding="utf-8",
    )
    config.write_text(
        'schema_version=1\n[files]\nconnections="connections.toml"\nskills="skills.toml"\n'
        '[server]\ndefault_connection="test"\n[apps]\nenabled=true\n', encoding="utf-8",
    )
    (directory / "connections.toml").write_text(
        'schema_version=1\n[connections.test]\ntype="sqlite"\n'
        'sqlite.path="must-not-open.sqlite"\nread.mode="deny"\n'
        'mutation.enabled=true\nmutation.skills=["wheel-probe"]\n', encoding="utf-8",
    )
    (directory / "skills.toml").write_text(
        'schema_version=1\n[skills]\nenabled=true\ndirectory="wheel-skills"\n'
        '[skills.audit]\npath="wheel-audit.jsonl"\n'
        '[skills.mutation]\nenabled=true\nallowed_connections=["test"]\n'
        '[skills.mutation.mrtr]\nenabled=true\n', encoding="utf-8",
    )
    from sql_safety_executor.prompts.render import text
    shared = text("mutation_results.md")
    for mode in ("auto", "legacy"):
        transport = StdioTransport(
            command=sys.executable,
            args=["-m", "sql_safety_executor", "serve", "--config", str(config)],
            cwd=str(directory),
        )
        async with Client(transport, mode=mode) as client:
            tools = {tool.name: tool for tool in await client.list_tools()}
            for name in ("execute_mutation_skill", "request_mutation_approval"):
                assert tools[name].meta["ui"]["visibility"] == ["model"]
                description = tools[name].description or ""
                assert shared in description
                assert "committed: written, even when success=false" in description
                assert "distinguish what the payload reports from what it confirms" in description
                assert "report both the material payload claim" in description
                assert "other target/Skill reports committed" in description
                assert "payload claims committed; execution is unconfirmed" in description
                assert "affected row count not reported" in description
                assert "Abandoning a proposal does not revoke its server token" in description
                if name == "execute_mutation_skill":
                    expiry = tools[name].output_schema["properties"]["preview_token_expires_at"]
                    assert expiry["type"] == "string"
                    assert "timestamp and timezone" in expiry["description"]
                    assert "if absent" in expiry["description"]
                    assert "Do not infer current token validity" in expiry["description"]
                    assert "preview_token_expires_at" not in tools[name].output_schema.get("required", [])
                    assert "show returned preview_token_expires_at and timezone" in description
                    assert "or report expiry missing" in description
                    assert 'Do not infer "valid"/"expired" from timestamps' in description
                    assert "Only execute checks validity; no automatic new preview" in description
            for name in ("query", "sample", "execute_query_skill"):
                # Shared source, independently visible descriptions.
                assert text("read_results.md") in (tools[name].description or "")
                assert "without guessing a unit" in (tools[name].description or "")
            assert "execute_mutation_skill result rules" not in (
                tools["request_mutation_approval"].description or ""
            )
    assert not (directory / "must-not-open.sqlite").exists()
    print(
        json.dumps(
            {
                "wheel": sql_safety_executor.__version__,
                "outside_repository": True,
                "first_use_demo_verified": True,
                "host_entry_formats": ["codex", "vscode", "json"],
                "protocols": ["2026-07-28", "2025-11-25"],
                "packaged_prompts": True,
                "independent_mutation_descriptions": True,
                "expiry_output_field_guidance": True,
                "apps_on_and_off": True,
                "packaged_ui_sha256": bundle_hash,
                "packaged_ui_bytes": len(html_bytes),
                "resource_mime_and_csp": True,
                "safe_integer_contract": True,
                "node_available_at_runtime": False,
                "gui_host_compatibility": "unverified",
            }
        )
    )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--first-use", action="store_true", help="Only check the first report and Host entries")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="sql-wheel-") as folder:
        previous = Path.cwd()
        try:
            os.chdir(folder)
            if options.first_use:
                first_use(Path(folder))
            else:
                asyncio.run(check(Path(folder)))
        finally:
            # Windows cannot remove the current working directory.
            os.chdir(previous)
