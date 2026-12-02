"""Authorization, execution and result shaping for MongoDB/Redis Query Skills.

Order matters: target, Skill scope, parameters, profile and connection read
allowlists are all checked before a client is created or a request is sent.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sql_safety_executor.core.types import OperationContext as Context
from sql_safety_executor.core.types import OperationError as ToolError
from sql_safety_executor.core.types import OperationResult as ToolResult
from sql_safety_executor.skills.catalog import SkillMetadata, validate_params

from .errors import NoSQLReadError, denied, execution_failed
from .models import NoSQLConfig
from .specs import MongoFindUniqueSpec, NoSQLReadSpec, RedisHashFieldsSpec, bind_scalar

_MONGO_EMPTY_NOTE = (
    "No document matched this lookup at read time. This is a statement about this "
    "query only; do not describe it as proof that the business record never existed."
)
_REDIS_EMPTY_NOTE = (
    "No cached summary was obtained. Redis returned no declared field; this does not "
    "prove that the key, the order or any source record is absent. No fallback source was read."
)
_REDIS_SOURCE_NOTE = (
    "Values come from a cache maintained by another producer; they may be stale and "
    "are not guaranteed to reflect the current source of truth."
)


@dataclass(frozen=True)
class NoSQLTarget:
    """Connection identity used by shared result metadata helpers."""

    config: NoSQLConfig

    @property
    def connection_id(self) -> str:
        return self.config.connection_id

    @property
    def db_type(self) -> str:
        return self.config.db_type


def resolve_target(runtime, connection_id: str | None) -> NoSQLTarget | None:
    """Return a NoSQL target only for an exact configured NoSQL alias."""
    if connection_id is None:
        return None
    config = runtime.nosql.get_config(connection_id)
    return NoSQLTarget(config) if config is not None else None


def _scope_reasons(runtime, meta: SkillMetadata, config: NoSQLConfig) -> tuple[list[str], dict[str, bool]]:
    from sql_safety_executor.skills.access import _skill_excluded_profiles

    reasons: list[str] = []
    excluded = _skill_excluded_profiles(runtime, meta)
    flags = {
        "db_compatible": meta.nosql_db_type == config.db_type,
        "connection_scope_allowed": meta.connection_ids is None or config.connection_id in meta.connection_ids,
        "profile_allowed": not excluded,
    }
    if excluded:
        reasons.append(f"Skill profile(s) are excluded by skills.policy.exclude_profiles: {excluded}.")
    if not flags["connection_scope_allowed"]:
        reasons.append(
            f"Target connection '{config.connection_id}' is outside the Skill connection_ids "
            f"scope: {meta.connection_ids}."
        )
    if not flags["db_compatible"]:
        supported = meta.databases or ["mysql", "sqlite"]
        reasons.append(
            f"Target connection database type '{config.db_type}' is not compatible; "
            f"supported: {supported}."
            + (" Only reviewed read-only Query Skills can use MongoDB/Redis connections."
               if meta.type == "mutation" else "")
        )
    return reasons, flags


def _policy_denial(meta: SkillMetadata, spec: NoSQLReadSpec, config: NoSQLConfig,
                   key: str | None = None) -> NoSQLReadError | None:
    if isinstance(spec, MongoFindUniqueSpec):
        if spec.collection not in config.allowed_collections:
            return denied(
                "collection_access_denied",
                f"Skill '{meta.name}' reads collection '{spec.collection}', which is not "
                "allowed by the target connection read policy.",
                "Use a Skill whose collection is allowed on the same connection.",
            )
        return None
    prefix = spec.key.prefix
    if not any(prefix.startswith(allowed) for allowed in config.allowed_key_prefixes) or (
        key is not None and not any(key.startswith(allowed) for allowed in config.allowed_key_prefixes)
    ):
        return denied(
            "key_access_denied",
            f"Skill '{meta.name}' reads key prefix '{prefix}', which is not allowed by "
            "the target connection read policy.",
            "Use a Skill whose key prefix is allowed on the same connection.",
        )
    return None


def availability_state(runtime, meta: SkillMetadata, target: NoSQLTarget) -> dict[str, Any]:
    """The list_skills/get_skill_detail availability shape for a NoSQL target."""
    from sql_safety_executor.skills.access import _skill_connection_scope_state

    config = target.config
    reasons, flags = _scope_reasons(runtime, meta, config)
    policy_allowed = True
    if flags["db_compatible"] and meta._nosql_spec is not None:
        denial = _policy_denial(meta, meta._nosql_spec, config)
        if denial is not None:
            policy_allowed = False
            reasons.append(str(denial))
    elif flags["db_compatible"]:
        policy_allowed = False
        reasons.append("NoSQL read specification is not cached (internal error).")
    scope = _skill_connection_scope_state(runtime, meta, target)
    return {
        "executable": not reasons,
        "disabled_reason": " ".join(reasons) if reasons else None,
        **flags,
        **{key: value for key, value in scope.items() if key != "connection_scope_allowed"},
        "mutation_enabled": meta.type != "mutation" or runtime.config.skills.mutation.enabled,
        "mutation_connection_supported": meta.type != "mutation",
        "mutation_policy_allowed": meta.type != "mutation",
        "excluded_profiles": [] if flags["profile_allowed"] else
        [p for p in meta.profiles if p.lower() in runtime.config.skills.policy.exclude_profiles],
        "policy_allowed": policy_allowed,
        "blocked_tables": [],
        "schema_ready": True,
        "schema_check_enabled": False,
        "schema_check_available": False,
        "missing_tables": [],
        "unverified_tables": [],
        "required_tables": [],
        "declared_tables": [],
        "inferred_tables": [],
        "analysis_complete": True,
        "conditional_dependencies": [],
    }


def _require_target(runtime, meta: SkillMetadata, connection_id: str | None) -> NoSQLTarget:
    if connection_id is None:
        raise ToolError(
            f"Skill '{meta.name}' reads {meta.nosql_db_type}; pass an explicit "
            "MongoDB/Redis connection_id from list_connections(). The default SQL "
            "connection is never used for NoSQL Skills."
        )
    target = resolve_target(runtime, connection_id)
    if target is None:
        if runtime.config.connections.get(connection_id) is not None:
            raise ToolError(
                f"Skill '{meta.name}' is not compatible with target connection database type "
                f"'{runtime.config.connections[connection_id].db_type}'. Supported: {meta.databases}"
            )
        raise ToolError(f"Unknown connection_id '{connection_id}'. Use list_connections().")
    reasons, _ = _scope_reasons(runtime, meta, target.config)
    if reasons:
        raise ToolError(" ".join(reasons))
    return target


def _require_exact_scalar_types(params: Any, schema: dict[str, Any]) -> None:
    """Reject objects, arrays and cross-type coercion before shared validation.

    A NoSQL lookup value is matched by equality, so the JSON type must already
    be the declared type; e.g. {"$ne": 1} is never stringified into a lookup.
    """
    if not isinstance(params, dict):
        return
    for name, constraints in schema.items():
        if name not in params:
            continue
        value = params[name]
        expected = constraints.get("type", "str")
        if expected == "str" and not isinstance(value, str):
            raise ValueError(f"Parameter '{name}' must be a JSON string")
        if expected == "int" and (isinstance(value, bool) or not isinstance(value, int)):
            raise ValueError(f"Parameter '{name}' must be a JSON integer")


async def execute(runtime, meta: SkillMetadata, params: dict[str, Any], ctx: Context,
                  connection_id: str | None, start_time: float) -> ToolResult:
    from sql_safety_executor.core.results import (
        ReadResultError, _context_client_id, _prepare_read_result, _skill_tool_result, _tool_result,
    )

    try:
        target = _require_target(runtime, meta, connection_id)
        spec, schema = runtime.catalog.load_nosql_query(meta.name)
        _require_exact_scalar_types(params, schema)
        validated = validate_params(params, schema)
        assert meta.nosql_db_type is not None
        value = bind_scalar(meta.nosql_db_type, spec, next(iter(validated.values())))
    except (ValueError, TypeError, FileNotFoundError) as e:
        # execute_query_skill logs the warning once for every ToolError.
        raise ToolError(str(e)) from e
    config = target.config
    await ctx.info(f"Executing query skill on connection '{config.connection_id}': {meta.name}")
    client_id = _context_client_id(ctx)

    key = None
    if isinstance(spec, RedisHashFieldsSpec):
        from .redis_reader import build_key

        key = build_key(spec, str(value))
    failure = _policy_denial(meta, spec, config, key)
    rows: list[dict[str, Any]] = []
    prepared = None
    if failure is None:
        try:
            try:
                client = runtime.nosql.get_client(config.connection_id)
            except ImportError:
                raise execution_failed(
                    "nosql_driver_not_installed",
                    f"The optional {config.db_type} driver is not installed on this server.",
                    f"The operator must install llm-sql-safety-executor-mcp[{config.db_type}].",
                ) from None
            except Exception:
                raise execution_failed(
                    "nosql_client_unavailable",
                    f"The {config.db_type} client could not be created for this connection.",
                ) from None
            if isinstance(spec, MongoFindUniqueSpec):
                from . import mongodb_reader

                rows = mongodb_reader.read(client, config, spec, value)
            else:
                from . import redis_reader

                assert key is not None
                rows = redis_reader.read(client, config, spec, key)
            prepared = _prepare_read_result(runtime, rows)
        except NoSQLReadError as error:
            failure = error
        except ReadResultError as error:
            failure = NoSQLReadError(error.error_code, str(error), category="data")

    identity = {"skill_name": meta.name, "connection_id": config.connection_id, "db_type": config.db_type}
    if failure is not None:
        payload = failure.error_payload()
        await ctx.warning(f"Query skill failed: {payload['error_code']}")
        if runtime.config.skills.audit.queries:
            runtime.audit.log(skill_name=meta.name, params=validated, mode="query", result=payload,
                              client_id=client_id, connection_id=config.connection_id,
                              db_type=config.db_type)
        return _tool_result(runtime, {**payload, **identity}, tool_name="execute_query_skill",
                            start_time=start_time, connection_config=config, success=False)

    assert prepared is not None
    found = bool(rows)
    extra: dict[str, Any]
    if isinstance(spec, MongoFindUniqueSpec):
        extra = {"matched": found}
        if not found:
            extra["note"] = _MONGO_EMPTY_NOTE
    else:
        extra = {"cache_hit": found, "data_source": "cache", "source_note": _REDIS_SOURCE_NOTE}
        if not found:
            extra["note"] = _REDIS_EMPTY_NOTE
    await ctx.info(f"Query skill returned {prepared['total_rows']} rows")
    audit_logged = False
    if runtime.config.skills.audit.queries:
        audit_logged = runtime.audit.log(
            skill_name=meta.name, params=validated, mode="query",
            result={"success": True, "rowcount": prepared["row_count"],
                    "total_rows": prepared["total_rows"], "truncated": prepared["truncated"]},
            client_id=client_id, connection_id=config.connection_id, db_type=config.db_type,
        )
    payload = {"success": True, **identity, **prepared, **extra}
    return _skill_tool_result(
        payload, meta, mode="query", start_time=start_time, connection=target,
        row_count=prepared["row_count"], total_rows=prepared["total_rows"],
        truncated=prepared["truncated"], audit_logged=audit_logged,
    )

