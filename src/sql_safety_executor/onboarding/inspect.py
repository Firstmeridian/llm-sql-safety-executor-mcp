"""Offline diagnostics for users and configuration assistants.

Report only a projection of a validated configuration. Loading a file does not
establish the configuration of a running Host or prove business permissions.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from ..config import AppConfig, ConfigError, explain_config, load_config
from ..config.models import ConnectionsFile, ServerFile, SingleFile, SkillsFile
from .setup import SQLiteRuntimeError

SCHEMAS = {"single": SingleFile, "server": ServerFile, "connections": ConnectionsFile, "skills": SkillsFile}
HINTS = {
    "explicit_single_layout_required": 'Choose the entry server.toml. A standalone file needs layout = "single".',
    "default_connection_required": "Set [server] default_connection when more than one alias is declared.",
    "choose_inline_or_split": "Use [connections.alias] inline or [files] for split TOML. Choose one form.",
    "explicit_publication_required": "Add [skills.publication] to a single file. Leave it empty for read-only use.",
    "schema_version": "Use schema_version = 1 in each TOML file.",
    "unsupported_version": "Use schema_version = 1 in each TOML file.",
    "configuration_file_FileNotFoundError": "Check the --config file and relative paths in [files].",
    "configuration_file_TOMLDecodeError": "Check TOML quoting, table headers and duplicate keys.",
    "directory_not_found": "Check skills.directory relative to the Skills configuration file.",
    "unknown_connection": "Choose an alias declared in the referenced connections file.",
    "exactly_one_secret_source_required": "Choose exactly one password source. Prefer env or file.",
    "secret_unavailable_or_invalid": "Set the referenced variable in this process or check the secret file.",
    "mrtr_requires_skills_and_mutations": "Turn MRTR off for a read-only deployment.",
    "tables_require_allowlist_mode": "Use allowlist when specifying individual tables.",
    "extra_forbidden": "Remove the unknown field. Use config schema to check the allowed fields.",
    "destination_exists": "Choose a new directory. No existing destination will be reused.",
    "database_file_required": "Select an existing SQLite file. No database was created.",
    "invalid_alias": "Start with a lowercase letter, then use lowercase letters, digits or underscores.",
    "invalid_env_name": "Supply the name of a password environment variable, never its value.",
    "invalid_text": "Supply a nonblank value without control characters.",
    "invalid_server_name": "Use 1 to 64 letters, digits, underscores or hyphens.",
    "codex_format_required": "Use --codex-required only with --format codex.",
    "sqlite_import_failed": "Select a Python build that includes sqlite3.",
    "sqlite_runtime_unsupported": "Run doctor sqlite with the intended Python. Check its linked library.",
    "tls_ca_unavailable_or_invalid": "Check the CA file path and PEM certificates.",
    "ca_file_required": "Choose an existing MySQL CA file.",
    "mysql_tls_requires_pymysql_1_2": "Install the supported PyMySQL driver before requesting verified TLS.",
    "demo_changed": "Create a separate demo in a new directory. No other deployment will be started.",
    "demo_check_failed": "The demo receipt did not match. Check the named step and use a fresh demo for comparison.",
    "local_signalling_restricted": "Local socket signalling is restricted. The temporary MCP session was not started. Keep this demo and use an approved environment with local IPC and subprocess support.",
    "demo_session_failed": "The temporary MCP session failed. Check subprocess permissions, Python installation and machine load. Keep the existing demo.",
    "path_unavailable": "Check the parent directory, file access and path syntax.",
}


def problems(error: ConfigError) -> list[dict[str, str]]:
    if isinstance(error, SQLiteRuntimeError):
        field, code = error.issues[0]
        details = error.details
        runtime = f"CLI SQLite {details['cli_sqlite']}."
        if details["process"] == "temporary_mcp":
            version = details.get("temporary_mcp_sqlite", "version unavailable")
            runtime += f" Temporary MCP reported unsupported SQLite ({version}). Child processes may load a different library."
        advice = (f"{runtime} Choose a Python distribution with SQLite {details['minimum']} or newer. "
                  "Repeat doctor sqlite and the failed step with that installation. Your Host remains unverified.")
        return [{"field": field, "code": code, **details, "hint": advice}]

    def hint(field: str, code: str) -> str:
        if field.endswith(".port"):
            return "Use an integer TCP port from 1 to 65535."
        return HINTS.get(code, HINTS.get(field, "Check the field against config schema and run config check again."))

    return [{"field": field, "code": code, "hint": hint(field, code)}
            for field, code in error.issues or (("", "configuration_invalid"),)]


def summary(config: AppConfig) -> dict[str, Any]:
    explanation = explain_config(config)
    aliases = {}
    for alias, db in config.connections.items():
        policy = db.policy
        aliases[alias] = {
            "backend": db.db_type, "read_mode": policy.read_mode,
            "read_tables": sorted(policy.allowed_tables),
            "read_relations": [
                {"name": ref.name, "schema": ref.schema}
                for ref in sorted(policy.allowed_relations or (), key=lambda ref: (ref.schema or "", ref.name))
            ],
            "allow_union": policy.allow_union,
            "mutation_gates_open": explanation["effective.mutations"][alias]["enabled"],
            "mutation_disabled_reasons": explanation["effective.mutations"][alias]["disabled_reasons"],
            "mutation_skills": sorted(policy.mutation_skills),
            "verified_mysql_tls_requested": bool(db.mysql_tls_ca),
        }
    return {
        "default_connection": config.server.server.default_connection,
        "connections": aliases,
        "skills": explanation["effective.skills"],
        "mutation_settings": {
            "enabled": config.skills.mutation.enabled,
            "allowed_connections": list(config.skills.mutation.allowed_connections),
            "mrtr_enabled": config.skills.mutation.mrtr.enabled,
            "preview_ttl_seconds": config.skills.mutation.preview.ttl_seconds,
        },
        "apps": config.server.apps.enabled,
        "not_checked": ["database", "skill_implementations", "running_host"],
    }


def plan(baseline: Path, candidate: Path) -> dict[str, Any]:
    """Compare declared versions, including changes to resolved paths and password values.

    Do not send raw values, environment names, path names or derived password
    fingerprints to the consumer. Two paths that resolve to different files
    count as changed even when the relative TOML strings are the same.
    """
    before = load_config(baseline)
    after = load_config(candidate)
    left, right = summary(before), summary(after)
    common = sorted(before.connections.keys() & after.connections.keys())
    fields = before.explanation.keys() | after.explanation.keys()
    changes = {f for f in fields if before.explanation.get(f) != after.explanation.get(f)}
    for alias in common:
        field = f"connections.{alias}.mysql.password"
        if (before.password_refs.get(alias) != after.password_refs.get(alias)
                or before.connections[alias].mysql_password != after.connections[alias].mysql_password
                or before.sources.get(field) != after.sources.get(field)):
            changes.add(field)
    modified = sorted(alias for alias in common if any(k.startswith(f"connections.{alias}.") for k in changes))
    # Even a single connection change requires replacing the owning service
    # instance. Other aliases may share its process.
    return {
        "added": sorted(after.connections.keys() - before.connections.keys()),
        "removed": sorted(before.connections.keys() - after.connections.keys()),
        "modified": modified,
        "changed_fields": sorted(changes),
        "before": left, "after": right,
        "restart_for_config_changes": bool(changes),
        "running_host": "unverified",
        "not_compared": ["skill_contents", "database_contents", "certificate_contents", "host_environment"],
    }
