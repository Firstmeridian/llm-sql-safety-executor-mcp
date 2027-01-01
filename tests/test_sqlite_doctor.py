"""The offline diagnostic checks the actual interpreter, never a deployment."""
import json
import sqlite3
import sys

import pytest

from sql_safety_executor import cli
from sql_safety_executor.database.errors import DatabaseQueryError, SQLITE_RUNTIME_UNSUPPORTED


@pytest.fixture(autouse=True)
def offline(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "load_config", lambda *_: pytest.fail("read deployment config"))
    yield
    assert not list(tmp_path.iterdir())


def test_exact_floor_and_optional_modules(monkeypatch, capsys):
    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 53, 1))
    monkeypatch.setattr(sqlite3, "sqlite_version", "3.53.1")
    read = sqlite3.connect
    opened = []

    def memory_only(name):
        assert name == ":memory:"
        opened.append(read(name))
        return opened[-1]

    monkeypatch.setattr(sqlite3, "connect", memory_only)
    args = ["doctor", "sqlite", "--json"]
    assert cli.main(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] and report["executable"] == sys.executable
    assert report["sqlite"] == report["minimum"] == "3.53.1"
    assert report["missing_modules"] == []
    assert "fts5" in report["modules"]
    assert cli.main(args + ["--require-module", "FTS5", "--require-module", "absent"]) == 1
    failed = json.loads(capsys.readouterr().out)
    assert failed["ok"] is False and failed["error"] == "sqlite_module_missing"
    assert failed["missing_modules"] == ["absent"]
    assert cli.main(["doctor", "sqlite", "--require-module", "fts5"]) == 0
    output = capsys.readouterr().out
    assert sys.executable in output and "3.53.1" in output and "fts5" in output
    for db in opened:
        with pytest.raises(sqlite3.ProgrammingError):
            db.execute("SELECT 1")


def test_old_python_sqlite_reports_remedy_before_connect(monkeypatch, capsys):
    monkeypatch.setattr(sqlite3, "sqlite_version", "3.45.1")
    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 45, 1))
    monkeypatch.setattr(sqlite3, "connect", lambda *_: pytest.fail("opened a connection"))
    assert cli.main(["doctor", "sqlite", "--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["error"] == SQLITE_RUNTIME_UNSUPPORTED and not report["ok"]
    assert (report["sqlite"], report["minimum"]) == ("3.45.1", "3.53.1")
    assert "Host" in report["hint"]
    assert "doctor sqlite" in DatabaseQueryError(SQLITE_RUNTIME_UNSUPPORTED).error_payload()["hint"]


@pytest.mark.parametrize("missing", [False, True])
def test_broken_runtime_fails_without_leaking_driver_details(monkeypatch, capsys, missing):
    def fail(*_):
        raise sqlite3.OperationalError("private driver details")

    if missing:
        monkeypatch.setitem(sys.modules, "sqlite3", None)
    else:
        monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 53, 1))
        monkeypatch.setattr(sqlite3, "connect", fail)
    assert cli.main(["doctor", "sqlite"]) == 1
    out = capsys.readouterr()
    assert not out.err and "private" not in out.out
    assert ("sqlite_import_failed" if missing else "sqlite_probe_failed") in out.out
