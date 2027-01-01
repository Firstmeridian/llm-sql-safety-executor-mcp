"""Translate a small, typed proposal into ordinary server and Query Skill files."""
from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any, Literal

import yaml

from pydantic import Field, model_validator

from ..config import AppConfig, ConfigError, load_config
from ..config.loader import _document
from ..config.models import Model


class Rejected(ConfigError):
    """A finite reason suitable for an untrusted tool caller."""


def require(test, code: str) -> None:
    if not test:
        raise Rejected(code)


class Settings(Model):
    result_rows: int | None = Field(None, ge=1, le=10_000)
    result_chars: int | None = Field(None, ge=2, le=4_000_000)
    query_seconds: int | None = Field(None, ge=1, le=120)
    apps_enabled: bool | None = None

    @model_validator(mode="after")
    def present(self):
        if not self.model_dump(exclude_none=True):
            raise ValueError("choose at least one setting")
        return self


class Report(Model):
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")
    description: str = Field(min_length=1, max_length=2000)
    sql: str = Field(min_length=1, max_length=20_000)
    params: dict[str, dict[str, Any]] = Field(default_factory=dict, max_length=32)
    ui: dict[str, Any] | None = None


class Change(Model):
    operation: Literal["configure", "create", "edit"]
    settings: Settings | None = None
    report: Report | None = None

    @model_validator(mode="after")
    def shape(self):
        if (self.operation == "configure") != (self.settings is not None) or (
            (self.settings is None) == (self.report is None)
        ):
            raise ValueError("supply only the selected change")
        return self


def initial(path: Path) -> dict:
    """Import the compact, read-only form once. Resolve moved paths before export."""
    raw = _document(path)
    require(raw.get("layout") == "single" and "skills" not in raw and "observability" not in raw,
            "start_from_read_only_single_file_without_skills_or_logging")
    cfg = load_config(path)
    require(len(cfg.connections) == 1, "one_connection_required")
    alias, db = next(iter(cfg.connections.items()))
    connection = raw["connections"][alias]
    require(db.policy.read_mode == "allowlist" and db.policy.allowed_tables
            and not db.policy.allow_mutations and not db.policy.mutation_skills, "read_only_allowlist_required")
    if db.db_type == "sqlite":
        target = db.sqlite_database_path
        require(target and Path(target).is_absolute() and Path(target).is_file(), "sqlite_file_required")
        connection["sqlite"]["path"] = target
    else:
        require(cfg.password_refs.get(alias, ("", ""))[0] == "env", "password_environment_required")
        if db.mysql_tls_ca:
            connection["mysql"]["tls_ca"] = db.mysql_tls_ca
    raw["skills"] = dict(enabled=True, directory="skills", publication=dict(query=False, mutation=False),
                         audit=dict(path="../../skill-audit.jsonl"))
    return dict(server=raw, reports={})


def apply(data: dict, change: Change) -> None:
    if change.report:
        key = change.report.name
        reports = data["reports"]
        require((key in reports) == (change.operation == "edit"), "report_existence_conflict")
        require(len(reports) < 100 or key in reports, "report_limit")
        reports[key] = change.report.model_dump(exclude_none=True)
        return
    assert change.settings
    server = data["server"]
    connection = next(iter(server["connections"].values()))
    for field, value in change.settings.model_dump(exclude_none=True).items():
        if field == "apps_enabled":
            server.setdefault("apps", {})["enabled"] = value
        elif field == "query_seconds":
            connection.setdefault("timeouts", {})["query_seconds"] = value
        else:
            server.setdefault("limits", {})[field] = value


def _toml(value) -> str:
    # Only data already admitted by the deployment models. Round-trip checked below.
    if isinstance(value, dict):
        return "{" + ", ".join(_toml(k) + " = " + _toml(v) for k, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(_toml(v) for v in value) + "]"
    return json.dumps(value, ensure_ascii=False, allow_nan=False).replace("\x7f", "\\u007f")


def render(data: dict) -> dict[str, bytes]:
    server = data["server"]
    alias, connection = next(iter(server["connections"].items()))
    config = "".join(f"{key} = {_toml(value)}\n" for key, value in server.items())
    result = {"server.toml": config.encode()}
    for key, payload in data["reports"].items():
        report = Report.model_validate(payload)
        require(key == report.name and report.description.strip()
                and not re.fullmatch(r"con|prn|aux|nul|(?:com|lpt)[1-9]", key), "invalid_report")
        front = dict(report.model_dump(exclude_none=True, exclude={"sql"}),
                     type="query", version="1.0", source="query.sql", risk="low", idempotent=True,
                     databases=[connection["type"]], connection_ids=[alias])
        # JSON is a subset of YAML. Escape the frontmatter delimiter even inside strings.
        text = json.dumps(front, ensure_ascii=False, allow_nan=False).replace("---", "\\u002d--")
        # PyYAML follows YAML 1.1 for some numeric literals and line breaks.
        # The reviewed JSON types must survive the exact frontmatter conversion.
        require(json.dumps(yaml.safe_load(text), sort_keys=True) == json.dumps(front, sort_keys=True),
                "report_round_trip_failed")
        result[f"skills/{key}/skill_def.md"] = ("---\n" + text + "\n---\n").encode()
        result[f"skills/{key}/query.sql"] = report.sql.encode()
    return result


def validate(folder: Path, data: dict) -> AppConfig:
    from ..core.policy import _prepare_sql_read
    from ..core.runtime import GatewayRuntime

    path = folder / "server.toml"
    require(_document(path) == data["server"], "settings_round_trip_failed")
    cfg = load_config(path)
    db = next(iter(cfg.connections.values()))
    runtime = GatewayRuntime(cfg)
    try:
        catalog = runtime.catalog
        require(set(catalog.get_skills_cache()) == set(data["reports"]), "invalid_report_definition")
        for key, expected in data["reports"].items():
            sql, params = catalog.load_query(key)
            require(sql.strip() == expected["sql"].strip(), "query_round_trip_failed")
            limit = cfg.server.limits.sql_chars
            require(not limit or len(sql) <= limit, "query_too_long")
            plan = _prepare_sql_read(runtime, sql, db.policy)
            read = plan.analysis
            require(plan.decision.allowed and read.complete and read.statement_kind == "select"
                    and read.relations, "query_outside_scope")
            require(read.parameters == set(params), "query_bindings_differ")
    finally:
        runtime.close()
    return cfg
