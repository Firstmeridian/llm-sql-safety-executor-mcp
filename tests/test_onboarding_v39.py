"""First use with real configuration models, disposable paths and no live servers."""
from __future__ import annotations

from contextlib import closing
import json
import os
from pathlib import Path
import shlex
import sqlite3
import subprocess
import sys
import tomllib

import pytest

from sql_safety_executor import load_config
from sql_safety_executor.cli import main
from sql_safety_executor.onboarding import commands, setup, verify


def invoke(capsys, *args, ok=True):
    status = main([str(a) for a in (*args, "--json")])
    out, err = capsys.readouterr()
    assert not err
    doc = json.loads(out)
    assert doc["format_version"] == 1 and doc["ok"] is ok
    assert status == (0 if ok else 2)
    return doc


def mysql(destination, env="REPORT_DB_PASS"):
    return ["init", "mysql", "--dir", destination, "--host", "example.invalid",
            "--user", "reporter", "--password-env", env, "--port", "3308",
            "--database", "store", "--table", "Orders", "--table", "store.Audit"]


@pytest.mark.parametrize("backend", ["demo", "mysql"])
def test_next_steps_follow_this_interpreter_and_only_a_successful_init(tmp_path, capsys, monkeypatch, backend):
    folder = tmp_path / "daily '月报' $2026"
    config = folder / "server.toml"
    python = tmp_path / "O'Brien" / "venv trial" / "python"
    monkeypatch.setattr(sys, "executable", str(python))
    monkeypatch.setenv("REPORT_DB_PASS", "DUMMY_LOCAL")
    args = (["init", "demo", "--dir", str(folder)] if backend == "demo"
            else list(map(str, mysql(folder))))
    assert main(args) == 0
    lines = capsys.readouterr().out.splitlines()
    check = (["doctor", "demo", "--dir", str(folder)] if backend == "demo"
             else ["config", "check", "--config", str(config)])
    host = ["config", "host", "--config", str(config), "--format", "codex"]
    for index, step in ((2, check), (4, host)):
        assert lines[index] == commands._command(*step)
        assert shlex.split(commands._command(*step, powershell=False)) == [
            str(python), "-I", "-m", "sql_safety_executor", *step]
        ps = commands._command(*step, powershell=True)
        assert ps.startswith("& '") and "O''Brien" in ps and "''月报'' $2026" in ps
    assert main(args) == 2
    output = capsys.readouterr()
    assert not output.out and "destination_exists" in output.err


def test_cold_cli_diagnoses_missing_sqlite_without_blocking_mysql_setup(tmp_path):
    # Import in a clean process, before CLI registration can import the
    # database adapters. Never connect to the MySQL example host.
    code = """
import sys
sys.modules['_sqlite3'] = None
from sql_safety_executor.cli import main
from sql_safety_executor import load_config
from sql_safety_executor.database.registry import ConnectionRegistry
from pathlib import Path
assert main(['doctor', 'sqlite', '--json']) == 1
assert main(['init', 'demo', '--dir', sys.argv[1], '--json']) == 2
assert main([*sys.argv[3:], '--json']) == 0
cfg = load_config(Path(sys.argv[2]) / 'server.toml')
registry = ConnectionRegistry(cfg.connections, 'reporting')
assert registry.get_config().db_type == 'mysql'
from sql_safety_executor import create_server
server = create_server(cfg)
try:
    server.gateway_runtime.start()
finally:
    server.gateway_runtime.close()
assert 'sqlite3' not in sys.modules
"""
    demo = tmp_path / "demo"
    dest = tmp_path / "new"
    proc = subprocess.run(
        [sys.executable, "-B", "-c", code, str(demo), str(dest), *map(str, mysql(dest))],
        capture_output=True, text=True, check=True, timeout=60,
        env={**os.environ, "REPORT_DB_PASS": "DUMMY_LOCAL"},
    )
    diag, error, created = map(json.loads, proc.stdout.splitlines())
    assert diag["error"] == error["errors"][0]["code"] == "sqlite_import_failed"
    assert not demo.exists() and created["backend"] == "mysql"


def test_legacy_stdout_codepage_preserves_real_config_and_all_host_paths(tmp_path):
    def launch(*args):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "sql_safety_executor", *map(str, args)],
            capture_output=True, encoding="utf-8", check=True, timeout=60,
            env={**os.environ, "PYTHONIOENCODING": "cp1252:strict"},
        )
        return result.stdout

    folder = tmp_path / "月报 📊"
    config = (folder / "server.toml").resolve()
    assert str(config) in launch("init", "demo", "--dir", folder)
    for fmt, key in (("codex", "mcp_servers"), ("vscode", "servers"), ("json", "mcpServers")):
        text = launch("config", "host", "--config", config, "--format", fmt)
        entry = (tomllib.loads(text) if fmt == "codex" else json.loads(text))[key]["sql-safety"]
        assert entry["args"][-1] == str(config)


def test_config_directory_alias_still_starts_the_same_deployment(tmp_path, capsys):
    alias = tmp_path / "alias"
    folder = tmp_path / "configs"
    folder.mkdir()
    alias.symlink_to(folder, target_is_directory=True)
    result = invoke(capsys, "init", "demo", "--dir", alias / "fresh")
    expected = (folder / "fresh" / "server.toml").resolve()
    assert result["config"] == str(expected)
    assert main(["config", "host", "--format", "codex", "--config", str(alias / "fresh" / "server.toml")]) == 0
    entry = tomllib.loads(capsys.readouterr().out)["mcp_servers"]["sql-safety"]
    assert entry["args"][-1] == str(expected)


def test_invalid_secret_path_retains_the_field_and_configuration_exit_code(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("REPORT_DB_PASS", "DUMMY_LOCAL")
    cfg = invoke(capsys, *mysql(tmp_path / "new"))["config"]
    connections = Path(cfg).with_name("connections.toml")
    connections.write_text(connections.read_text().replace(
        'password.env = "REPORT_DB_PASS"', r'password.file = "private\u0000reference"'))
    failed = invoke(capsys, "config", "check", "--config", cfg, ok=False)
    first = failed["errors"][0]
    assert first["field"] == "connections.reporting.mysql.password"
    assert first["code"] == "secret_unavailable_or_invalid"
    assert main(["serve", "--config", cfg]) == 2
    err = capsys.readouterr().err
    assert first["code"] in err and "private" not in err + json.dumps(failed)


def test_standalone_read_only_demo(tmp_path, capsys, monkeypatch):
    folder = tmp_path / "test '月报' $data"
    doc = invoke(capsys, "init", "demo", "--dir", folder)
    cfg = load_config(doc["config"])
    assert doc["next_args"] == ["doctor", "demo", "--dir", str(folder), "--json"]
    assert doc["read_only"] and cfg.path == folder / "server.toml"
    assert not cfg.server.apps.enabled and cfg.skills.enabled
    assert not cfg.skills.publication_enabled("query") and not cfg.skills.mutation.enabled
    assert cfg.connections["demo"].policy.allowed_tables == {"orders"}
    with closing(sqlite3.connect(folder / "demo.db")) as db:
        assert db.execute("SELECT COUNT(*), round(sum(total_amount),2) FROM orders").fetchone() == (5, 1709.93)
    verify._check_files(folder)
    monkeypatch.chdir(folder.parent.parent)
    doc = invoke(capsys, "config", "check", "--config", cfg.path)
    assert doc["default_connection"] == "demo"
    assert doc["skills"]["publication"] == dict(query=False, mutation=False, mode="explicit")
    assert "running_host" in doc["not_checked"]
    for target in ("codex", "vscode", "json"):
        assert main(["config", "host", "--config", str(cfg.path), "--format", target]) == 0
        text = capsys.readouterr().out
        entry = (tomllib.loads(text)["mcp_servers"] if target == "codex"
                 else json.loads(text)["servers" if target == "vscode" else "mcpServers"])["sql-safety"]
        assert entry["command"] == sys.executable
        assert entry["args"] == ["-I", "-m", "sql_safety_executor", "serve", "--config", str(cfg.path)]
        assert ("type" in entry) is (target == "vscode")
        assert "env" not in entry and "env_vars" not in entry


@pytest.mark.parametrize("old_child", [False, True])
def test_demo_checks_the_child_runtime_in_a_real_stdio_session(tmp_path, capsys, monkeypatch, old_child):
    from fastmcp.client import transports
    from mcp.client.stdio import get_default_environment

    folder = tmp_path / "demo"
    invoke(capsys, "init", "demo", "--dir", folder)
    before = (folder / "demo.db").read_bytes()
    monkeypatch.setenv("DEMO_PARENT_ONLY", "must not be forwarded")
    # A supported CLI may itself depend on a dynamic library search path that
    # the SDK omits. Verify this interpreter in the SDK environment separately.
    child_version = "3.45.1" if old_child else subprocess.check_output(
        [sys.executable, "-BI", "-c", "import sqlite3; print(sqlite3.sqlite_version)"],
        env=get_default_environment(), cwd=folder, timeout=30, text=True,
    ).strip()
    supported = tuple(map(int, child_version.split("."))) >= (3, 53, 1)
    transport = transports.StdioTransport

    def launch(*, command, args, **kwargs):
        # Keep the real MCP transport and tool responses. Change only the
        # child's observed version, even on builds with statically linked SQLite.
        assert args[:3] == ["-I", "-m", "sql_safety_executor"]
        code = (
            "import os, runpy, sqlite3, sys\n"
            "assert 'DEMO_PARENT_ONLY' not in os.environ\n"
            f"sys.path.insert(0, {str(Path(verify.__file__).resolve().parents[2])!r})\n"
        )
        if old_child:
            code += "sqlite3.sqlite_version_info=(3,45,1)\nsqlite3.sqlite_version='3.45.1'\n"
        return transport(command, ["-BI", "-c", code + "runpy.run_module('sql_safety_executor', run_name='__main__')",
                                   *args[3:]], log_file=tmp_path / "server.log", **kwargs)

    monkeypatch.setattr(transports, "StdioTransport", launch)
    doc = invoke(capsys, "doctor", "demo", "--dir", folder, ok=supported)
    assert doc["running_host"] == "unverified"
    assert (folder / "demo.db").read_bytes() == before
    if supported:
        assert doc["orders"] == 5 and doc["january_revenue"] == "1709.93" and doc["february"] == []
        runtime = doc
    else:
        runtime, = doc["errors"]
        assert runtime["code"] == "sqlite_runtime_unsupported"
        assert runtime["field"] == "list_skills" and runtime["process"] == "temporary_mcp"
        assert child_version in runtime["hint"] and "3.53.1" in runtime["hint"]
    assert runtime["temporary_mcp_sqlite"] == child_version
    assert runtime["cli_sqlite"] == sqlite3.sqlite_version and runtime["minimum"] == "3.53.1"


def test_demo_runtime_failure_needs_a_matching_error_receipt(tmp_path, capsys, monkeypatch):
    body = {"success": False, "connection_id": "demo", "db_type": "sqlite",
            "error_code": "sqlite_runtime_unsupported",
            "error": "SQLite runtime 3.45.1 is unsupported. SQLite 3.53.1 or newer is required."}
    for change in [{"success": True}, {"connection_id": "other"}, {"db_type": "mysql"},
                   {"error_code": "database_query_failed"}]:
        verify._check_runtime_failure("query", {**body, **change})

    async def changed_message(_):
        verify._check_runtime_failure("query", {**body, "error": body["error"] + " private data"})

    folder = tmp_path / "demo"
    invoke(capsys, "init", "demo", "--dir", folder)
    monkeypatch.setattr(verify, "_report", changed_message)
    result = invoke(capsys, "doctor", "demo", "--dir", folder, ok=False)
    problem, = result["errors"]
    assert problem["code"] == "sqlite_runtime_unsupported" and problem["process"] == "temporary_mcp"
    assert "temporary_mcp_sqlite" not in problem and "private" not in json.dumps(result)
    assert main(["doctor", "demo", "--dir", str(folder)]) == 2
    hint = capsys.readouterr().err
    assert "Temporary MCP" in hint and "private" not in hint


@pytest.mark.parametrize("backend", ["demo", "mysql"])
def test_codex_required_is_opt_in_scoped_to_this_entry(tmp_path, capsys, monkeypatch, backend):
    monkeypatch.setenv("REPORT_DB_PASS", "example-local-password")
    init = mysql(tmp_path / "new") if backend == "mysql" else ["init", "demo", "--dir", tmp_path / "new"]
    config = invoke(capsys, *init)["config"]
    args = ["config", "host", "--config", config, "--name", "only-this", "--format"]

    def codex(*extra):
        assert main([*args, "codex", *extra]) == 0
        output = capsys.readouterr()
        assert "example-local-password" not in output.out + output.err
        entries = tomllib.loads(output.out)["mcp_servers"]
        assert list(entries) == ["only-this"]
        return entries["only-this"]

    default = codex()
    assert "required" not in default and "startup_timeout_sec" not in default
    if backend == "mysql":
        assert default["env_vars"] == ["REPORT_DB_PASS"]
    assert codex("--codex-required") == {**default, "required": True, "startup_timeout_sec": 90}
    for kind in ("vscode", "json"):
        assert main([*args, kind, "--codex-required"]) == 2
        output = capsys.readouterr()
        assert not output.out and "codex_format_required" in output.err


@pytest.mark.parametrize("target", ["file", "empty", "occupied", "link"])
def test_init_never_replaces_a_previous_target(tmp_path, capsys, target):
    path = tmp_path / "demo"
    if target == "file":
        path.write_text("old")
    elif target == "link":
        path.symlink_to(tmp_path / "absent")
    else:
        path.mkdir()
        if target == "occupied":
            (path / "server.toml").write_text("old")
    doc = invoke(capsys, "init", "demo", "--dir", path, ok=False)
    assert doc["errors"][0]["code"] == "destination_exists"
    if target == "file":
        assert path.read_text() == "old"
    elif target == "link":
        assert path.is_symlink() and not (tmp_path / "absent").exists()
    elif target == "occupied":
        assert (path / "server.toml").read_text() == "old"
    else:
        assert not list(path.iterdir())


@pytest.mark.parametrize("change", ["connections.toml", "skills.toml", "server.toml",
                                    f"{setup.DEMO_SKILL}/query.sql", "new", "db"])
def test_demo_doctor_only_accepts_the_original_layout(tmp_path, capsys, change):
    folder = tmp_path / "demo"
    invoke(capsys, "init", "demo", "--dir", folder)
    if change == "new":
        (folder / "skills" / "other").mkdir()
    elif change == "db":
        (folder / "demo.db").unlink()
    else:
        (folder / change).write_text("modified")
    doc = invoke(capsys, "doctor", "demo", "--dir", folder, ok=False)
    assert doc["errors"][0]["code"] == "demo_changed"
    assert (folder / "demo.db").exists() is (change != "db")


def test_failure_cleans_only_our_files(tmp_path, capsys, monkeypatch):
    folder = tmp_path / "demo"

    def interrupt(_):
        (folder / "keep").write_text("concurrent file")
        raise OSError("write failed")

    monkeypatch.setattr(setup, "_seed", interrupt)
    doc = invoke(capsys, "init", "demo", "--dir", folder, ok=False)
    assert doc["errors"][0]["code"] == "path_unavailable"
    assert [f.name for f in folder.iterdir()] == ["keep"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX local socket diagnostic")
def test_temporary_mcp_failure_does_not_suggest_destroying_a_valid_demo(tmp_path, monkeypatch, capsys):
    from unittest.mock import MagicMock
    from types import SimpleNamespace

    async def unavailable(_):
        raise RuntimeError("raw client diagnostic")

    def transient():
        raise OSError("inconclusive")

    folder = tmp_path / "first"
    invoke(capsys, "init", "demo", "--dir", folder)
    monkeypatch.setattr(verify, "_report", unavailable)
    for signal in [lambda: (MagicMock(), MagicMock()), transient]:
        monkeypatch.setattr(verify, "socket", SimpleNamespace(socketpair=signal))
        doc = invoke(capsys, "doctor", "demo", "--dir", folder, ok=False)
        assert doc["errors"][0]["code"] == "demo_session_failed"
        assert "raw client diagnostic" not in json.dumps(doc)
        verify._check_files(folder)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX local socket diagnostic")
@pytest.mark.parametrize("blocked", ["creation", "send"])
def test_restricted_demo_stops_before_startup_and_preserves_reusable_files(
    tmp_path, monkeypatch, capsys, blocked,
):
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    folder = tmp_path / "monthly"
    invoke(capsys, "init", "demo", "--dir", folder)
    left, right = MagicMock(), MagicMock()
    left.send.side_effect = PermissionError

    def pair():
        if blocked == "creation":
            raise PermissionError
        return left, right

    monkeypatch.setattr(verify, "socket", SimpleNamespace(socketpair=pair))
    monkeypatch.setattr(verify, "_report", lambda _: pytest.fail("unexpected MCP startup"))
    doc = invoke(capsys, "doctor", "demo", "--dir", folder, ok=False)
    assert doc["errors"][0]["code"] == "local_signalling_restricted"
    assert "not started" in doc["errors"][0]["hint"]
    if blocked == "send":
        left.__exit__.assert_called_once()
        right.__exit__.assert_called_once()
    verify._check_files(folder)
    invoke(capsys, "config", "check", "--config", folder / "server.toml")
    (folder / "server.toml").write_text("changed")
    broken = invoke(capsys, "doctor", "demo", "--dir", folder, ok=False)
    assert broken["errors"][0]["code"] == "demo_changed"


def test_sqlite_init_does_not_open_existing_or_create_missing_files(tmp_path, capsys, monkeypatch):
    db = tmp_path / 'real "name" 月报.db'
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **kw: pytest.fail("opened a file"))
    args = ["init", "sqlite", "--dir", tmp_path / "cfg", "--table", "main.orders",
            "--database", db, "--alias", "report_a"]
    doc = invoke(capsys, *args, ok=False)
    assert doc["errors"][0]["code"] == "database_file_required" and not db.exists()
    db.write_bytes(b"not even SQLite")
    path = invoke(capsys, *args)["config"]
    doc = invoke(capsys, "config", "check", "--config", path)
    assert doc["connections"]["report_a"]["read_relations"] == [{"name": "orders", "schema": "main"}]
    assert not doc["skills"]["enabled"]
    assert load_config(path).connections["report_a"].sqlite_database_path == str(db)
    assert db.read_bytes() == b"not even SQLite"


def test_mysql_only_does_not_require_a_supported_sqlite(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 45, 1))
    monkeypatch.setattr(sqlite3, "sqlite_version", "3.45.1")
    monkeypatch.setenv("REPORT_DB_PASS", "NEVER_EXPORT")
    cfg = invoke(capsys, *mysql(tmp_path / "mysql"))["config"]
    info = invoke(capsys, "config", "check", "--config", cfg)
    assert "NEVER_EXPORT" not in json.dumps(info) and "REPORT_DB_PASS" not in json.dumps(info)
    assert info["connections"]["reporting"]["read_tables"] == ["Orders", "store.Audit"]
    assert not info["connections"]["reporting"]["mutation_gates_open"]
    assert load_config(cfg).connections["reporting"].mysql_port == 3308
    assert "NEVER_EXPORT" not in (tmp_path / "mysql" / "connections.toml").read_text()
    for target in ("codex", "vscode", "json"):
        assert main(["config", "host", "--format", target, "--config", cfg]) == 0
        out, err = capsys.readouterr()
        assert "NEVER_EXPORT" not in out + err and "REPORT_DB_PASS" in err
        if target == "codex":
            assert tomllib.loads(out)["mcp_servers"]["sql-safety"]["env_vars"] == ["REPORT_DB_PASS"]
        elif target == "vscode":
            assert json.loads(out)["servers"]["sql-safety"]["env"]["REPORT_DB_PASS"] == "${env:REPORT_DB_PASS}"
        else:
            assert "env" not in json.loads(out)["mcpServers"]["sql-safety"]
    rejected = invoke(capsys, "init", "demo", "--dir", tmp_path / "demo", ok=False)
    assert rejected["errors"][0]["code"] == "sqlite_runtime_unsupported"
    assert rejected["errors"][0]["process"] == "cli"
    assert rejected["errors"][0]["cli_sqlite"] == "3.45.1"
    assert "temporary_mcp_sqlite" not in rejected["errors"][0]
    assert not (tmp_path / "demo").exists()


def test_typed_errors_and_no_failed_deployment(tmp_path, monkeypatch, capsys):
    folder = tmp_path / "mysql"
    monkeypatch.delenv("REPORT_DB_PASS", raising=False)
    doc = invoke(capsys, *mysql(folder), ok=False)
    assert doc["errors"][0]["code"] == "secret_unavailable_or_invalid"
    assert "REPORT_DB_PASS" not in json.dumps(doc) and not folder.exists()
    for args, code in [
        (mysql(folder, env="not a variable!"), "invalid_env_name"),
        (mysql(folder) + ["--port", "65536"], "less_than_equal"),
        (mysql(folder) + ["--table", "*"], "explicit_table_names_required"),
        (mysql(folder) + ["--table", "some\nname"], "invalid_text"),
        (mysql(folder) + ["--alias", "x.y"], "invalid_alias"),
        (mysql(folder) + ["--tls-ca", tmp_path / "missing"], "ca_file_required"),
    ]:
        result = invoke(capsys, *args, ok=False)
        assert result["errors"][0]["code"] == code and not folder.exists()


def test_plan_detects_alias_secret_reference_and_policy_changes(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("KEY_A", "same_hidden_value")
    monkeypatch.setenv("KEY_B", "same_hidden_value")
    a = invoke(capsys, *mysql(tmp_path / "a", "KEY_A"))["config"]
    b = invoke(capsys, *mysql(tmp_path / "b", "KEY_B"), "--table", "Returns")["config"]
    unchanged = invoke(capsys, "config", "plan", "--baseline", a, "--config", a)
    assert not unchanged["changed_fields"] and not unchanged["restart_for_config_changes"]
    result = invoke(capsys, "config", "plan", "--baseline", a, "--config", b)
    assert result["modified"] == ["reporting"] and result["restart_for_config_changes"]
    assert result["running_host"] == "unverified"
    assert {"connections.reporting.mysql.password", "connections.reporting.read.tables"} <= set(result["changed_fields"])
    assert "Returns" in result["after"]["connections"]["reporting"]["read_tables"]
    assert not any(s in json.dumps(result) for s in ("KEY_A", "KEY_B", "same_hidden_value", str(tmp_path)))
    c = invoke(capsys, *mysql(tmp_path / "c", "KEY_A"), "--alias", "other")["config"]
    result = invoke(capsys, "config", "plan", "--baseline", a, "--config", c)
    assert result["added"] == ["other"] and result["removed"] == ["reporting"]


def test_plan_flags_same_relative_sqlite_paths_pointing_at_different_databases(tmp_path, capsys):
    a, b = [invoke(capsys, "init", "demo", "--dir", tmp_path / name)["config"] for name in ("a", "b")]
    plan = invoke(capsys, "config", "plan", "--baseline", a, "--config", b)
    assert plan["modified"] == ["demo"] and "connections.demo.sqlite.path" in plan["changed_fields"]
    assert "skills.directory" in plan["changed_fields"]


@pytest.mark.parametrize("with_skills", [False, True])
def test_plan_compares_the_loaded_files_not_just_their_spelling(tmp_path, capsys, monkeypatch, with_skills):
    # These siblings share every database setting, default logs and Skill directory.
    # Only the files that the Host will load are different.
    monkeypatch.setenv("REPORT_DB_PASS", "dummy")
    old, new = [Path(invoke(capsys, *mysql(tmp_path / name))["config"]) for name in ("old", "new")]
    expected = ["files.connections"]
    if with_skills:
        expected.append("files.skills")
        for entry in (old, new):
            entry.write_text(entry.read_text().replace("[server]", 'skills = "skills.toml"\n[server]'))
            entry.with_name("skills.toml").write_text("schema_version = 1\n")
    result = invoke(capsys, "config", "plan", "--baseline", old, "--config", new)
    assert result["changed_fields"] == expected and result["restart_for_config_changes"]
    assert result["modified"] == [] and result["before"] == result["after"]
    assert str(tmp_path) not in json.dumps(result)
    assert main(["config", "explain", "--config", str(new)]) == 0
    fields = json.loads(capsys.readouterr().out)
    for field in expected:
        child = new.with_name(field.split(".")[1] + ".toml")
        assert fields[field] == {"value": str(child.resolve()), "source": str(new.resolve())}
    if not with_skills:
        assert fields["files.skills"]["value"] is None
    # An alternate spelling for the same targets is not a redeployment.
    new.write_text(new.read_text().replace('= "connections.toml"', '= "../old/connections.toml"')
                   .replace('= "skills.toml"', '= "../old/skills.toml"'))
    same = invoke(capsys, "config", "plan", "--baseline", old, "--config", new)
    assert not same["changed_fields"] and not same["restart_for_config_changes"]


def test_plan_compares_grants_even_when_alias_is_password(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("REPORT_DB_PASS", "private_value")
    a = invoke(capsys, *mysql(tmp_path / "a"), "--alias", "password")["config"]
    b = invoke(capsys, *mysql(tmp_path / "b"), "--alias", "password", "--table", "new")["config"]
    result = invoke(capsys, "config", "plan", "--baseline", a, "--config", b)
    assert "connections.password.read.tables" in result["changed_fields"]
    assert result["modified"] == ["password"] and result["restart_for_config_changes"]
    assert main(["config", "explain", "--config", b]) == 0
    data = capsys.readouterr().out
    field = json.loads(data)["connections.password.mysql.password"]
    assert field["source"] == "secret:env" and "redacted" in field["value"]
    assert "private_value" not in data and "REPORT_DB_PASS" not in data


@pytest.mark.parametrize("schema", ["server", "connections", "skills"])
def test_config_schema_and_redacted_diagnostics(tmp_path, capsys, schema):
    assert main(["config", "schema", schema]) == 0
    assert "schema_version" in json.loads(capsys.readouterr().out)["properties"]
    cfg = tmp_path / "bad.toml"
    cfg.write_text('schema_version=1\n[files]\nconnections="a"\n[server]\ndefault_connection="d"\n'
                   'DO_NOT_ECHO="PRIVATE VALUE"\n')
    doc = invoke(capsys, "config", "check", "--config", cfg, ok=False)
    assert doc["errors"][0]["code"] == "extra_forbidden"
    assert not any(s in json.dumps(doc) for s in ("DO_NOT_ECHO", "PRIVATE VALUE", str(tmp_path)))
