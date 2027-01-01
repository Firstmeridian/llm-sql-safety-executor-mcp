"""Offline MySQL endpoint tests. The loopback integration is in scripts/validation/mysql_endpoint.py."""
from dataclasses import replace
import json
import ssl

import pymysql
import pytest
from sqlalchemy import event
from sqlalchemy.pool import NullPool, QueuePool

from sql_safety_executor import load_config
from sql_safety_executor.config import ConfigError, explain_config
from sql_safety_executor.database.mysql import MySQLAdapter
from tests.support import write_toml


def endpoint(root, **options):
    directory = root / "profiles"
    directory.mkdir(exist_ok=True)
    path = root / "server.toml"
    write_toml(path, {
        "schema_version": 1, "server": {"default_connection": "demo"},
        "files": {"connections": "profiles/connections.toml"},
    })
    mysql = {"host": "fixture.invalid", "user": "test", "database": "reports",
             "password": {"value": "hidden:/@?"}, **options}
    write_toml(directory / "connections.toml", {
        "schema_version": 1, "connections": {"demo": {"type": "mysql", "mysql": mysql}},
    })
    return load_config(path)


def connect_options(config, diagnostic):
    """Capture the real dialect's DBAPI arguments immediately before any I/O."""
    adapter = MySQLAdapter(config, diagnostic=diagnostic)
    options = {}

    class Observed(Exception):
        pass

    try:
        assert adapter.connect()
        engine = adapter._engine
        assert isinstance(engine.pool, NullPool if diagnostic else QueuePool)
        assert engine.url.drivername == "mysql+pymysql" and engine.url.port == config.mysql_port
        assert engine.url.query == {"charset": "utf8mb4"}

        @event.listens_for(engine, "do_connect")
        def capture(dialect, record, args, kwargs):
            options.update(kwargs)
            raise Observed

        with pytest.raises(Observed):
            engine.connect()
        return options
    finally:
        adapter.close()


@pytest.mark.parametrize("port", [None, 1, 13306, 65535])
def test_optional_port_preserves_driver_defaults_without_tls(tmp_path, monkeypatch, port):
    monkeypatch.setattr(pymysql, "VERSION", (1, 1, 2, "final"))
    config = endpoint(tmp_path, **({"port": port} if port else {}))
    target = config.connections["demo"]
    assert target.mysql_port == port and target.mysql_tls_ca is None
    assert config.explanation["connections.demo.mysql.port"] == port
    args = connect_options(target, False)
    assert args.get("port") == port and "ssl" not in args
    assert args["host"] == "fixture.invalid" and args["charset"] == "utf8mb4"
    assert (args["connect_timeout"], args["read_timeout"], args["write_timeout"]) == (10, 30, 30)


@pytest.mark.parametrize(("field", "value"), [
    ("port", 0), ("port", 65536), ("port", -1), ("port", True), ("port", 3306.0), ("port", "3306"),
    ("tls_ca", ""), ("tls_ca", False), ("tls_ca", 1), ("tls_verify", False), ("ssl_disabled", True),
])
def test_strict_endpoint_schema(tmp_path, field, value):
    with pytest.raises(ConfigError) as caught:
        endpoint(tmp_path, **{field: value})
    assert "hidden" not in str(caught.value)


@pytest.mark.parametrize(("diagnostic", "port"), [(False, None), (True, 23306)])
def test_verified_tls_reaches_both_pools(tmp_path, monkeypatch, diagnostic, port):
    ca = tmp_path / "profiles" / "root.pem"
    ca.parent.mkdir()
    ca.touch()
    calls = []
    monkeypatch.setattr(pymysql, "VERSION", (1, 2, 0, "final"))
    monkeypatch.setattr(ssl.SSLContext, "load_verify_locations", lambda ctx, cafile: calls.append(cafile))
    config = endpoint(tmp_path, tls_ca="root.pem", **({"port": port} if port else {}))
    target = config.connections["demo"]
    assert target.mysql_tls_ca == str(ca) and calls == [str(ca)]
    details = explain_config(config)
    assert details["connections.demo.mysql.tls_ca"] == {
        "value": str(ca), "source": str(ca.parent / "connections.toml"),
    }
    assert "hidden" not in json.dumps(details)
    args = connect_options(target, diagnostic)
    assert args.get("port") == port and calls == [str(ca), str(ca)]
    assert args["ssl"].check_hostname and args["ssl"].verify_mode == ssl.CERT_REQUIRED
    assert args["ssl"].protocol == ssl.PROTOCOL_TLS_CLIENT
    ca.unlink()
    assert not MySQLAdapter(target).connect()


@pytest.mark.parametrize("kind", ["absent", "directory", "invalid"])
def test_bad_ca_rejected_offline_without_echoing_values(tmp_path, monkeypatch, kind):
    monkeypatch.setattr(pymysql, "VERSION", (1, 2, 0, "final"))
    path = tmp_path / "private-location.pem"
    if kind == "directory":
        path.mkdir()
    if kind == "invalid":
        path.write_text("private-value")
    with pytest.raises(ConfigError) as caught:
        endpoint(tmp_path, tls_ca=str(path))
    assert caught.value.issues == (("connections.demo.mysql.tls_ca", "tls_ca_unavailable_or_invalid"),)
    assert "private-location.pem" not in str(caught.value) and "private-value" not in str(caught.value)


def test_driver_without_required_mode_rejected_before_network(tmp_path, monkeypatch):
    monkeypatch.setattr(pymysql, "VERSION", (1, 1, 3, "final"))
    with pytest.raises(ConfigError) as caught:
        endpoint(tmp_path, tls_ca="root.pem")
    assert caught.value.issues == (("connections.demo.mysql.tls_ca", "mysql_tls_requires_pymysql_1_2"),)
    config = endpoint(tmp_path).connections["demo"]
    assert not MySQLAdapter(replace(config, mysql_tls_ca="root.pem")).connect()
