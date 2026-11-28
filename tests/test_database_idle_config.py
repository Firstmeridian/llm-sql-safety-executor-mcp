"""Strict, offline configuration of the optional MySQL pool lifecycle."""

import pytest

from sql_safety_executor import load_config
from sql_safety_executor.config.loader import ConfigError
from tests.test_v38_config import bundle as bundle


def mysql_connection():
    return {
        "type": "mysql",
        "mysql": {"host": "unused", "user": "fixture", "database": "fixture",
                  "password": {"value": "unused"}},
        "read": {"mode": "all"},
    }


def test_lifecycle_defaults_and_explicit_settings_are_independent_of_apps(bundle):
    main, connections, _, save = bundle
    connections["connections"]["demo"] = mysql_connection()
    config = load_config(save())
    target = config.connections["demo"]
    assert target.idle_reclaim_enabled is False
    assert target.idle_timeout_seconds == 1200
    assert config.explanation["connections.demo.lifecycle.idle_timeout_seconds"] == 1200
    assert config.sources["connections.demo.lifecycle.idle_timeout_seconds"] == "builtin_default"
    for enabled in (False, True):
        main["apps"] = {"enabled": enabled}
        connections["connections"]["demo"]["lifecycle"] = {
            "idle_reclaim_enabled": True, "idle_timeout_seconds": 42,
        }
        config = load_config(save())
        assert config.connections["demo"].idle_reclaim_enabled is True
        assert config.connections["demo"].idle_timeout_seconds == 42
        assert config.server.apps.enabled is enabled
        assert config.sources["connections.demo.lifecycle.idle_timeout_seconds"].endswith("connections.toml")


@pytest.mark.parametrize("field,value", [
    ("idle_timeout_seconds", 0), ("idle_timeout_seconds", -1),
    ("idle_timeout_seconds", True), ("idle_timeout_seconds", 1.5),
    ("idle_timeout_seconds", "1200"), ("idle_reclaim_enabled", "true"),
    ("idle_reclaim_enabled", 1), ("unknown_option", 10),
])
def test_lifecycle_rejects_invalid_values_offline(bundle, field, value):
    _, connections, _, save = bundle
    connections["connections"]["demo"] = mysql_connection()
    connections["connections"]["demo"]["lifecycle"] = {field: value}
    with pytest.raises(ConfigError):
        load_config(save())


@pytest.mark.parametrize("path", [":memory:", "file.sqlite"])
def test_sqlite_does_not_silently_enable_mysql_reclamation(bundle, path):
    _, connections, _, save = bundle
    entry = connections["connections"]["demo"]
    entry["sqlite"]["path"] = path
    entry["lifecycle"] = {"idle_reclaim_enabled": True}
    with pytest.raises(ConfigError, match="idle_reclaim_requires_mysql"):
        load_config(save())
    entry["lifecycle"]["idle_reclaim_enabled"] = False
    assert load_config(save()).connections["demo"].idle_reclaim_enabled is False
