"""First use with real configuration models, disposable paths and no live servers."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import tomllib

import pytest

from sql_safety_executor import load_config
from sql_safety_executor.cli import main
from sql_safety_executor.onboarding import setup, verify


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

    def restricted():
        raise PermissionError

    folder = tmp_path / "first"
    invoke(capsys, "init", "demo", "--dir", folder)
    monkeypatch.setattr(verify, "_report", unavailable)
    for signal, code in [(lambda: (MagicMock(), MagicMock()), "demo_session_failed"),
                         (restricted, "local_signalling_restricted")]:
        monkeypatch.setattr(verify, "socket", SimpleNamespace(socketpair=signal))
        doc = invoke(capsys, "doctor", "demo", "--dir", folder, ok=False)
        assert doc["errors"][0]["code"] == code
        assert "raw client diagnostic" not in json.dumps(doc)
        verify._check_files(folder)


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
