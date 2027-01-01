from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

from pydantic import BaseModel, SecretStr, ValidationError

from sql_safety_executor.database.models import DatabaseConfig
from sql_safety_executor.database.identifiers import ascii_identifier_lower
from sql_safety_executor.database.relations import RelationReference
from sql_safety_executor.database.semantics import DialectContext

from .models import (
    ConnectionsFile, Files, SecretSource, Server, ServerFile, ServerOptions, SingleFile, Skills, SkillsFile,
)


class ConfigError(ValueError):
    """Only sanitized file/field/category information may cross this boundary."""

    def __init__(self, message: str, *, issues: tuple[tuple[str, str], ...] = ()):
        super().__init__(message)
        self.issues = issues

    @classmethod
    def at(cls, file: Path, field: str, code: str) -> "ConfigError":
        message = f"{field}: {code}" if field else code
        return cls(f"{file}: {message}", issues=((field, code),))


@dataclass(frozen=True)
class AppConfig:
    path: Path
    server: ServerFile
    skills: Skills
    connections: Mapping[str, DatabaseConfig]
    sources: Mapping[str, str]
    explanation: Mapping[str, Any]
    # A host may need variable names. Keep references separate from explain,
    # checks and repr so they are exposed only by an explicit local export.
    password_refs: Mapping[str, tuple[str, str]] = field(default_factory=dict, repr=False)


def _document(path: Path) -> dict:
    try:
        with path.open("rb") as stream:
            raw = tomllib.load(stream)
    except tomllib.TOMLDecodeError as exc:
        # CPython 3.12 and 3.13 give the position in the final suffix only.
        position = re.search(r"\(at line ([0-9]+), column ([0-9]+)\)$", str(exc))
        field = f"line {position[1]}, column {position[2]}" if position else ""
        raise ConfigError.at(path, field, "configuration_file_TOMLDecodeError") from None
    except (OSError, UnicodeError) as exc:
        raise ConfigError.at(path, "", f"configuration_file_{type(exc).__name__}") from None
    # Literal[1] alone accepts True/1.0 through Python equality.
    if type(raw.get("schema_version")) is not int or raw["schema_version"] != 1:
        raise ConfigError.at(path, "schema_version", "unsupported_version")
    return raw


def _validate(path: Path, raw: dict, schema):
    try:
        return schema.model_validate(raw), raw
    except ValidationError as exc:
        errors = exc.errors(include_input=False, include_context=False, include_url=False)
        fields = [f"{'.'.join(map(str, e['loc']))}: {e['type']}" for e in errors]
        # Extra keys can themselves contain user input. Only the parent
        # field is needed for the structured diagnostic.
        issues = tuple(
            (".".join(map(str, e["loc"][:-1] if e["type"] == "extra_forbidden" else e["loc"])), e["type"])
            for e in errors
        )
        raise ConfigError(f"{path}: " + "; ".join(fields), issues=issues) from None


def _read(path: Path, schema):
    return _validate(path, _document(path), schema)


def _sections(main: Path):
    """Resolve both forms to the same section models before all semantic checks."""
    raw = _document(main)
    if "connections" in raw or "layout" in raw:
        if "files" in raw:
            raise ConfigError.at(main, "files", "choose_inline_or_split")
        if "layout" not in raw:
            # Never treat a legacy companion connections file as an entry point.
            raise ConfigError.at(main, "layout", "explicit_single_layout_required")
        inline, _ = _validate(main, raw, SingleFile)
        selected = inline.server or Server(default_connection=next(iter(inline.connections)))
        server = ServerFile(
            schema_version=1, server=selected,
            files=Files(connections=main.name, skills=main.name if "skills" in raw else None),
            **{key: getattr(inline, key) for key in ServerOptions.model_fields},
        )
        connections = ConnectionsFile(schema_version=1, connections=inline.connections)
        skills = SkillsFile(schema_version=1, skills=inline.skills or Skills())
        return (server, raw), (connections, raw, main), (skills, raw, main)
    server, _ = _validate(main, raw, ServerFile)
    connections_path = Path(_path(server.files.connections, main))
    connections, raw_connections = _read(connections_path, ConnectionsFile)
    skills_path = Path(_path(server.files.skills, main)) if server.files.skills else main
    skill_data = _read(skills_path, SkillsFile) if server.files.skills else (SkillsFile(schema_version=1), {})
    skills, raw_skills = skill_data
    return (server, raw), (connections, raw_connections, connections_path), (skills, raw_skills, skills_path)


def _path(value: str, source: Path) -> str:
    candidate = Path(value)
    return str(
        (candidate if candidate.is_absolute() else source.parent / candidate).resolve()
    )


def _secret(source: SecretSource, file: Path, field: str) -> tuple[SecretStr, tuple[str, str] | None]:
    """Capture a reference to exactly the source read during this load."""
    ref = None
    try:
        if source.value is not None:
            value = source.value.get_secret_value()
        elif source.env is not None:
            ref = ("env", source.env)
            value = os.environ[source.env]
        else:
            assert source.file is not None
            ref = ("file", _path(source.file, file))
            with Path(ref[1]).open("rb") as stream:
                raw = stream.read(65537)
            if len(raw) > 65536:
                raise ValueError("secret_too_large")
            value = raw.decode("utf-8")
        if not value:
            raise ValueError("empty_secret")
        return SecretStr(value), ref
    except (OSError, KeyError, UnicodeError, ValueError, RuntimeError):
        raise ConfigError.at(file, field, "secret_unavailable_or_invalid") from None


def _flatten(value, prefix=""):
    if isinstance(value, (SecretSource, SecretStr)):
        yield prefix, "<redacted>"
        return
    if isinstance(value, BaseModel):
        value = {
            field.alias or name: getattr(value, name)
            for name, field in type(value).model_fields.items()
        }
    if isinstance(value, dict):
        for key, child in value.items():
            path = f"{prefix}.{key}" if prefix else key
            # A connection may itself be named "password". Only redact
            # secret fields, otherwise its policy would disappear from plan.
            if key == "password" and prefix != "connections":
                yield path, "<redacted>"
            else:
                yield from _flatten(child, path)
    elif isinstance(value, (tuple, list)):
        # Structured relation arrays must remain JSON-safe in offline explain;
        # their display projection is never reparsed into authorization keys.
        yield prefix, [
            item.model_dump(mode="json", by_alias=True) if isinstance(item, BaseModel) else item
            for item in value
        ]
    else:
        yield prefix, value


def load_config(path: str | Path) -> AppConfig:
    """Validate a complete snapshot; never import Skill implementations or connect."""
    from sql_safety_executor.database.models import ConnectionPolicy, DatabaseConfig

    main = Path(path).resolve()
    (server, raw_server), (connections, raw_connections, connections_path), (
        skills_file, raw_skills, skills_path
    ) = _sections(main)
    if server.server.default_connection not in connections.connections:
        raise ConfigError.at(main, "server.default_connection", "unknown_connection")
    skills = skills_file.skills
    if any(
        alias not in connections.connections
        for alias in skills.mutation.allowed_connections
    ):
        raise ConfigError.at(skills_path, "skills.mutation.allowed_connections", "unknown_connection")
    skills = skills.model_copy(
        update={
            "directory": _path(skills.directory, skills_path),
            "audit": skills.audit.model_copy(
                update={"path": _path(skills.audit.path, skills_path)}
            ),
        }
    )
    if skills.enabled and not Path(skills.directory).is_dir():
        raise ConfigError.at(skills_path, "skills.directory", "directory_not_found")
    observability = server.observability.model_copy(
        update={
            "telemetry": server.observability.telemetry.model_copy(
                update={"path": _path(server.observability.telemetry.path, main)}
            ),
            "logging": server.observability.logging.model_copy(
                update={
                    "path": _path(server.observability.logging.path, main)
                    if server.observability.logging.path
                    else None
                }
            ),
        }
    )
    server = server.model_copy(update={"observability": observability})
    configs = {}
    password_refs: dict[str, tuple[str, str]] = {}
    explanation = {}
    sources = {}
    for model, raw, file in (
        (server, raw_server, main),
        (connections, raw_connections, connections_path),
        (skills, raw_skills.get("skills", {}), skills_path),
    ):
        prefix = "skills" if isinstance(model, Skills) else ""
        explicit = dict(_flatten(raw, prefix))
        for field, value in _flatten(model, prefix):
            explanation[field] = value
            sources[field] = str(file) if field in explicit else "builtin_default"
    # Compare the same targets we loaded. Two server files can spell a
    # reference identically while pointing at different deployments.
    if "connections" in raw_server:
        sources["files.connections"] = str(main)
        if not raw_server.get("server"):
            sources["server.default_connection"] = "sole_connection"
        if server.files.skills:
            sources["files.skills"] = str(main)
    explanation["files.connections"] = str(connections_path)
    explanation["files.skills"] = str(skills_path) if server.files.skills else None
    for alias, connection in connections.connections.items():
        case_sensitive = connection.type == "mysql"
        relations = frozenset(
            [RelationReference.from_declaration(name) for name in connection.read.tables]
            + [RelationReference(row.name, row.schema_name) for row in connection.read.relations]
        )
        semantics = DialectContext(connection.type)
        if any(not semantics.valid_name(ref.name, "relation") or ref.schema is not None and not semantics.valid_name(ref.schema, "schema") for ref in relations):
            raise ConfigError.at(connections_path, f"connections.{alias}.read", "invalid_relation_name")
        policy = ConnectionPolicy(
            allow_union=connection.read.allow_union,
            allowed_tables=frozenset({"*"})
            if connection.read.mode == "all"
            else frozenset(
                ref.display_name if case_sensitive else ascii_identifier_lower(ref.display_name) for ref in relations
            ),
            allowed_relations=relations,
            allow_mutations=connection.mutation.enabled,
            mutation_skills=frozenset(connection.mutation.skills),
            read_mode=connection.read.mode,
            case_sensitive_tables=case_sensitive,
            default_schema=connection.mysql.database if connection.mysql else "main",
        )
        timeouts = {}
        for key in ("query_seconds", "connect_seconds"):
            value = getattr(connection.timeouts, key)
            field = f"connections.{alias}.timeouts.{key}"
            explanation[field] = (
                value if value is not None else getattr(server.defaults.timeouts, key)
            )
            if value is None:
                sources[field] = (
                    sources[f"defaults.timeouts.{key}"]
                    + f" via defaults.timeouts.{key}"
                )
            timeouts[key] = explanation[field]
        values: dict[str, Any] = dict(
            connection_id=alias,
            db_type=connection.type,
            query_timeout_seconds=timeouts["query_seconds"],
            connect_timeout_seconds=timeouts["connect_seconds"],
            policy=policy,
            idle_reclaim_enabled=connection.lifecycle.idle_reclaim_enabled,
            idle_timeout_seconds=connection.lifecycle.idle_timeout_seconds,
        )
        if connection.mysql:
            values["mysql_sql_mode"] = connection.mysql.sql_mode
            if connection.mysql.tls_ca is not None:
                from sql_safety_executor.database.mysql import MySQLTLSDriverError, mysql_tls_context

                tls_field = f"connections.{alias}.mysql.tls_ca"
                try:
                    ca = _path(connection.mysql.tls_ca, connections_path)
                    mysql_tls_context(ca)
                except (ImportError, MySQLTLSDriverError):
                    raise ConfigError.at(connections_path, tls_field, "mysql_tls_requires_pymysql_1_2") from None
                except (OSError, ValueError, RuntimeError):
                    raise ConfigError.at(connections_path, tls_field, "tls_ca_unavailable_or_invalid") from None
                values["mysql_tls_ca"] = ca
                explanation[tls_field] = ca
            field = f"connections.{alias}.mysql.password"
            password, ref = _secret(connection.mysql.password, connections_path, field)
            if ref is not None:
                password_refs[alias] = ref
            values.update(
                mysql_user=connection.mysql.user,
                mysql_host=connection.mysql.host,
                mysql_port=connection.mysql.port,
                mysql_database=connection.mysql.database,
                mysql_password=password,
            )
            sources[field] = "secret:" + (
                "value"
                if connection.mysql.password.value is not None
                else "env"
                if connection.mysql.password.env
                else "file"
            )
            explanation[field] = "<redacted: provided>"
        else:
            assert connection.sqlite is not None
            db_path = connection.sqlite.path
            values.update(
                sqlite_database_path=db_path
                if db_path == ":memory:"
                else _path(db_path, connections_path),
                sqlite_progress_handler_interval=connection.sqlite.progress_handler_interval,
            )
            explanation[f"connections.{alias}.sqlite.path"] = values[
                "sqlite_database_path"
            ]
        configs[alias] = DatabaseConfig(**values)
    return AppConfig(
        main,
        server,
        skills,
        MappingProxyType(configs),
        MappingProxyType(sources),
        MappingProxyType(explanation),
        MappingProxyType(password_refs),
    )


def explain_config(config: AppConfig) -> dict[str, Any]:
    result = {
        field: {"value": value, "source": config.sources[field]}
        for field, value in config.explanation.items()
    }
    result["effective.mutations"] = {}
    for alias, db in config.connections.items():
        gates = {
            "skills.enabled": config.skills.enabled,
            "skills.mutation.enabled": config.skills.mutation.enabled,
            "skills.mutation.allowed_connections": alias
            in config.skills.mutation.allowed_connections,
            f"connections.{alias}.mutation.enabled": db.policy.allow_mutations,
            f"connections.{alias}.mutation.skills": bool(db.policy.mutation_skills),
        }
        result["effective.mutations"][alias] = {
            "enabled": all(gates.values()),
            "disabled_reasons": [
                field for field, allowed in gates.items() if not allowed
            ],
            "requirements": "All configuration gates AND matching Skill allowlist AND execution checks",
        }
    result["effective.skills"] = {
        "enabled": config.skills.enabled,
        "disabled_reason": None
        if config.skills.enabled
        else "skills.enabled=false or no files.skills reference",
        "mrtr_enabled": config.skills.mutation.mrtr.enabled,
        "publication": {
            "mode": "legacy" if config.skills.publication is None else "explicit",
            "query": config.skills.publication_enabled("query"),
            "mutation": config.skills.publication_enabled("mutation"),
        },
    }
    return result
