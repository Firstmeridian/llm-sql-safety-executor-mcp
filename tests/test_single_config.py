"""The compact form uses the deployment models and policy of the split layout."""
from base64 import b64encode
from hashlib import sha256
import json
from pathlib import Path
import shlex
import tomllib

import pytest

from sql_safety_executor.cli import main
from sql_safety_executor.config import ConfigError, explain_config, load_config
from sql_safety_executor.onboarding.inspect import plan, summary
from tests.test_onboarding_v39 import invoke

INTRO = 'schema_version = 1\nlayout = "single"\n'
SQLITE = ('[connections.west]\ntype="sqlite"\nsqlite.path="reports.db"\n'
          'read.mode="allowlist"\nread.tables=["orders"]\n')
MYSQL = ('[connections.east]\ntype="mysql"\nmysql.host="db"\nmysql.database="test"\n'
         'mysql.user="viewer"\nmysql.password.env="ONLY_FOR_TEST"\n')


def test_single_alias_defaults_and_relative_paths(tmp_path):
    file = tmp_path / "read.toml"
    file.write_text(INTRO + SQLITE)
    cfg = load_config(file)
    assert cfg.server.server.default_connection == "west"
    assert cfg.connections["west"].sqlite_database_path == str(tmp_path / "reports.db")
    assert not (tmp_path / "reports.db").exists()
    assert cfg.connections["west"].policy.allowed_tables == {"orders"}
    assert not cfg.skills.enabled
    assert cfg.sources["server.default_connection"] == "sole_connection"
    assert cfg.explanation["files.connections"] == str(file)
    assert cfg.explanation["files.skills"] is None
    assert explain_config(cfg)["connections.west.type"]["source"] == str(file)


def test_multiple_connections_and_sharing_the_same_secret_loader(tmp_path, monkeypatch):
    monkeypatch.setenv("ONLY_FOR_TEST", "hidden_test_value")
    file = tmp_path / "read.toml"
    file.write_text(INTRO + '[server]\ndefault_connection="east"\n' + SQLITE + MYSQL)
    cfg = load_config(file)
    assert cfg.server.server.default_connection == "east"
    assert not cfg.connections["east"].policy.allowed_tables
    assert "hidden_test_value" not in json.dumps(explain_config(cfg))
    assert cfg.password_refs["east"] == ("env", "ONLY_FOR_TEST")
    assert "hidden_test_value" not in repr(cfg)
    file.write_text(INTRO + SQLITE + MYSQL)
    with pytest.raises(ConfigError, match="default_connection_required"):
        load_config(file)


@pytest.mark.parametrize("source, code", [
    ("schema_version=1\n" + SQLITE, "explicit_single_layout_required"),
    (INTRO + SQLITE + '[files]\nconnections="connections.toml"\n', "choose_inline_or_split"),
    (INTRO + SQLITE + "read.mode = 'all'", "TOMLDecodeError"),
    (INTRO + SQLITE + "[skills]\nenabled=true\n", "explicit_publication_required"),
    (INTRO + SQLITE + "unknown=true\n", "extra_forbidden"),
    (INTRO + SQLITE + '[server]\ndefault_connection="east"', "unknown_connection"),
    (INTRO + SQLITE + "[limits]\nresult_chars=1\n", "result_chars_requires_zero_or_at_least_two"),
    (INTRO + SQLITE + '[limits]\nresult_rows="1"\n', "int_type"),
    (INTRO + SQLITE + '[skills]\n[skills.mutation]\nallowed_connections=["east"]\n', "unknown_connection"),
    (INTRO + SQLITE + '[apps]\nenabled="false"\n', "bool_type"),
])
def test_fail_before_opening_any_database(tmp_path, source, code):
    file = tmp_path / "read.toml"
    file.write_text(source)
    with pytest.raises(ConfigError, match=code):
        load_config(file)
    assert not (tmp_path / "reports.db").exists()


def test_single_skills_keep_publication_explicit(tmp_path):
    file = tmp_path / "read.toml"
    file.write_text(INTRO + SQLITE + '[skills]\nenabled=true\ndirectory="."\n[skills.publication]\n')
    cfg = load_config(file)
    assert cfg.skills.enabled
    assert cfg.skills.directory == str(tmp_path)
    assert not any(cfg.skills.publication_enabled(kind) for kind in ("mutation", "query"))
    assert cfg.explanation["files.skills"] == str(file)


def test_generated_single_mysql_matches_split_without_access(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("ONLY_FOR_TEST", "hidden_test_value")
    args = ["init", "mysql", "--database", "reports", "--port", "3307", "--host", "mysqld", "--user",
            "report", "--password-env", "ONLY_FOR_TEST", "--table", "review", "--table", "sales"]
    paths = []
    for name, style in (("one", ["--single-file"]), ("two", [])):
        doc = invoke(capsys, *args, "--dir", tmp_path / name, *style)
        file = Path(doc["config"])
        assert "hidden_test_value" not in file.read_text()
        paths.append(file)
    assert list(paths[0].parent.iterdir()) == [paths[0]]
    assert summary(load_config(paths[0])) == summary(load_config(paths[1]))
    assert not plan(paths[0], paths[1])["modified"]
    assert main(["config", "schema", "single"]) == 0
    assert "layout" in json.loads(capsys.readouterr().out)["required"]


def test_sqlite_cli_and_config_host_use_one_path(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("sql_safety_executor.onboarding.setup.require_sqlite", lambda: None)
    db = tmp_path / "中文.db"
    db.write_bytes(b"not opened")
    result = invoke(capsys, "init", "sqlite", "--database", db, "--table", "orders",
                    "--dir", tmp_path / "docs", "--single-file")
    assert invoke(capsys, "config", "check", "--config", result["config"])["default_connection"] == "reporting"
    assert main(["config", "host", "--config", result["config"], "--format", "json"]) == 0
    args = json.loads(capsys.readouterr().out)["mcpServers"]["sql-safety"]["args"]
    assert args[-1] == result["config"] and not (db.parent / "docs/connections.toml").exists()


@pytest.mark.parametrize("language", ["", "_ZH"])
def test_documented_codex_entries_can_coexist(tmp_path, monkeypatch, capsys, language):
    """Pasting the examples together must not replace a previous database."""
    docs = Path(__file__).resolve().parents[1] / "docs" / "guides"
    monkeypatch.chdir(tmp_path)
    snippets = []
    for guide in ("FIRST_USE", "WORKSPACE"):
        source = (docs / f"{guide}{language}.md").read_text(encoding="utf-8")
        for line in source.splitlines():
            if not line.startswith("sql-safety-executor config host "):
                continue
            if "--format codex" not in line or "--codex-required" in line:
                continue
            args = shlex.split(line)[1:]
            config = Path(args[args.index("--config") + 1])
            assert config.name == "server.toml" and config.parent in [
                Path(name) for name in ("my-demo", "reports-sqlite", "reports-mysql", "local")]
            config.parent.mkdir()
            config.write_text(INTRO + SQLITE, encoding="utf-8")
            assert main(args) == 0
            snippets.append(capsys.readouterr().out)
    servers = tomllib.loads("\n".join(snippets))["mcp_servers"]
    assert {name: Path(server["args"][-1]) for name, server in servers.items()} == {
        name: tmp_path.resolve() / folder / "server.toml" for name, folder in (
            ("sql-safety", "my-demo"), ("reports-sqlite", "reports-sqlite"),
            ("reports-mysql", "reports-mysql"), ("local-west", "local"))}


def test_error_exposes_position_only(tmp_path, capsys):
    file = tmp_path / "bad.toml"
    file.write_text(INTRO + SQLITE + "unexpected_private_value = ???\n")
    result = invoke(capsys, "config", "check", "--config", file, ok=False)
    assert "unexpected_private_value" not in json.dumps(result)
    assert result["errors"][0]["field"].startswith("line 8, column ")


def test_offline_form_is_self_contained_and_exclusive(tmp_path, capsys):
    output = tmp_path / "wizard.html"
    args = ["config", "wizard", "--output", str(output)]
    assert main(args) == 0
    data = output.read_text(encoding="utf-8")
    script = data.split("<script>")[1].split("</script>")[0]
    assert "sha256-" + b64encode(sha256(script.encode()).digest()).decode() in data
    assert "default-src 'none'" in data
    assert not any(x in data for x in ("fetch(", "localStorage", 'type="password"', "http://", "https://"))
    assert main(args) == 2
    assert output.read_text(encoding="utf-8") == data
