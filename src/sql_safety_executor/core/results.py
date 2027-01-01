from __future__ import annotations
import json
import base64
import math
import logging
import time
from collections.abc import Iterable, Mapping
from datetime import date, datetime, time as datetime_time, timedelta
from decimal import Decimal
from uuid import UUID
from typing import Any, Literal
from pydantic_core import to_json, to_jsonable_python
from sql_safety_executor.core.types import (
    OperationContext as Context,
    OperationResult as ToolResult,
    ConnectionContext,
)
from sql_safety_executor.database.models import DatabaseConfig
from sql_safety_executor.database.outcomes import MetadataQueryError
from sql_safety_executor.skills.catalog import SkillMetadata

logger = logging.getLogger(__name__)
JS_MAX_SAFE_INTEGER = (1 << 53) - 1

from sql_safety_executor.core.constants import _SCHEMA_DETAIL_LEVELS, SchemaDetailLevel


class ReadResultError(ValueError):
    """A database read succeeded, but its result cannot be represented faithfully."""

    def __init__(self, *, duplicate_columns: bool = False):
        self.error_code = "duplicate_result_columns" if duplicate_columns else "result_encoding_failed"
        super().__init__("Result column labels must be unique." if duplicate_columns
                         else "The read result contains an unsupported value.")
        self.hint = ("Use unique AS aliases for all output columns on the same connection."
                     if duplicate_columns else
                     "Select supported values or explicitly convert the affected column in SQL on the same connection.")

    def error_payload(self) -> dict[str, Any]:
        return {"success": False, "error_code": self.error_code, "error": str(self), "hint": self.hint}


def _serialize_result(data: Any) -> Any:
    """Normalize read values once, before JSON sizing and protocol serialization."""
    if data is None or isinstance(data, bool):
        return data
    if isinstance(data, int):
        if -JS_MAX_SAFE_INTEGER <= data <= JS_MAX_SAFE_INTEGER:
            return data
        return {"$type": "integer", "value": str(data)}
    if isinstance(data, str):
        data.encode("utf-8")  # Reject invalid Unicode before protocol encoding.
        return data
    if isinstance(data, float):
        if math.isfinite(data):
            return data
        return {"$type": "float", "value": "NaN" if math.isnan(data) else
                "Infinity" if data > 0 else "-Infinity"}
    if isinstance(data, (bytes, bytearray, memoryview)):
        return {"$type": "binary", "encoding": "base64",
                "data": base64.b64encode(bytes(data)).decode("ascii")}
    if hasattr(data, "_mapping"):
        mapping = data._mapping
        labels = list(mapping.keys())
        if len(set(labels)) != len(labels):
            raise ReadResultError(duplicate_columns=True)
        return {_serialize_result(key): _serialize_result(mapping[key]) for key in labels}
    if isinstance(data, Mapping):
        if any(not isinstance(key, str) for key in data):
            raise ReadResultError()
        return {_serialize_result(key): _serialize_result(value) for key, value in data.items()}
    if isinstance(data, (list, tuple)):
        return [_serialize_result(item) for item in data]
    if isinstance(data, (date, datetime, datetime_time, timedelta, Decimal, UUID)):
        return to_jsonable_python(data)
    # Never stringify arbitrary objects or expose their implementation fields.
    raise ReadResultError()


def _truncate_result(runtime, data: Iterable[Any]) -> dict[str, Any]:
    """Consume every normalized row, retaining only the returnable prefix."""
    row_limit = runtime.config.server.limits.result_rows
    char_limit = runtime.config.server.limits.result_chars
    total_rows = 0
    selected = []
    char_limited = False
    sizing_failed = False
    size, returned_rows = 2, 0  # Compact JSON array brackets.
    for row in data:
        total_rows += 1
        if char_limited or sizing_failed or (row_limit and returned_rows == row_limit):
            continue
        if char_limit:
            try:
                candidate = size + len(to_json(row).decode("utf-8")) + bool(returned_rows)
            except (TypeError, ValueError, OverflowError, RecursionError):
                # Preserve precedence: normalization errors anywhere in the
                # result must still be reported before JSON sizing failures.
                sizing_failed = True
                continue
            if candidate > char_limit:
                char_limited = True
                continue
            size = candidate
        selected.append(row)
        returned_rows += 1
    if sizing_failed:
        raise ReadResultError()
    row_limited = bool(row_limit and total_rows > row_limit)
    reasons = [name for name, active in (("row_limit", row_limited), ("char_limit", char_limited)) if active]

    return {
        "data": selected,
        "returned_rows": returned_rows,
        "total_rows": total_rows,
        "truncated": bool(reasons),
        "truncation_reason": "+".join(reasons) or None,
    }


def _prepare_read_result(runtime, rows: Iterable) -> dict[str, Any]:
    """The common read-result boundary for query, Query Skill and sample."""
    def normalized():
        for row in rows:
            try:
                yield _serialize_result(row)
            except ReadResultError:
                raise
            except (TypeError, ValueError, OverflowError, RecursionError):
                raise ReadResultError() from None

    result = _truncate_result(runtime, normalized())
    total = result["total_rows"]
    note = None
    if result["truncated"]:
        note = f"Showing {result['returned_rows']}/{total} fetched rows. "
        if not result["returned_rows"] and total:
            note += "The first row exceeds the character limit; select fewer columns or a shorter SQL projection. "
        note += ("Truncation limits the returned data only; add WHERE/LIMIT/ORDER BY "
                 "to limit database work and stabilize ordering.")
    return {"data": result["data"], "row_count": result["returned_rows"],
            "total_rows": total, "truncated": result["truncated"],
            **({"truncation_reason": result["truncation_reason"]} if result["truncated"] else {}),
            "truncation_note": note}


def _read_batches(runtime, connection, sql, *, analysis, timeout=None, params=None) -> dict:
    """Report encoding errors only after draining and closing the database cursor."""
    from sql_safety_executor.database.execution import ReadBatch

    outcome = None

    def consume(rows):
        nonlocal outcome
        try:
            outcome = _prepare_read_result(runtime, rows)
        except ReadResultError as error:
            outcome = error
            # Preserve precedence of any later database failure over an encoding error.
            for _ in rows:
                pass

    batch = ReadBatch(runtime.config.server.limits.read_batch_rows, consume)
    connection.adapter.execute_read(sql, timeout, params, policy=connection.policy, analysis=analysis, _batch=batch)
    if isinstance(outcome, ReadResultError):
        raise outcome
    if outcome is None:
        raise ReadResultError()
    return outcome


def _elapsed_ms_from(start_time: float) -> float:
    """Return elapsed milliseconds rounded for stable runtime metadata."""
    return round((time.perf_counter() - start_time) * 1000, 3)


def _tool_result(
    runtime,
    payload: dict[str, Any],
    *,
    tool_name: str,
    start_time: float,
    connection: ConnectionContext | None = None,
    connection_config: DatabaseConfig | None = None,
    connection_scope: Literal["single", "all"] = "single",
    **meta_extras: Any,
) -> ToolResult:
    """
    Wrap a dict-shaped tool response in ``ToolResult`` and attach runtime metadata.

    ``_meta`` carries ``tool_name`` and ``execution_ms``. Single-connection
    results also carry ``db_type`` and ``connection_id``; aggregate results
    carry ``connection_scope=all`` without a misleading default connection.
    Callers may add tool-specific fields via ``**meta_extras`` (None values are
    dropped). Metadata is non-sensitive diagnostics only — never raw SQL,
    returned rows, parameter values, or credentials.

    Per MCP spec the ``_meta`` field is OPTIONAL: clients MAY ignore it. This
    helper is primarily a server-side observability hook.
    """
    config = connection.config if connection is not None else connection_config
    db_type = (
        config.db_type if config is not None else runtime.registry.get_config().db_type
    )
    connection_id = (
        config.connection_id if config is not None else runtime.default_connection_id()
    )
    runtime_meta: dict[str, Any] = {
        "tool_name": tool_name,
        "db_type": db_type,
        "connection_id": connection_id,
        "execution_ms": _elapsed_ms_from(start_time),
    }
    runtime_meta.update({k: v for k, v in meta_extras.items() if v is not None})
    if connection_config is not None:
        runtime_meta["connection_scope"] = connection_scope
    if connection_scope == "all":
        runtime_meta.pop("db_type", None)
        runtime_meta.pop("connection_id", None)
        runtime_meta["connection_scope"] = "all"
    return ToolResult(structured_content=payload, meta=runtime_meta)


def _normalize_schema_detail_level(
    detail_level: SchemaDetailLevel,
) -> SchemaDetailLevel:
    """Validate the already non-null schema projection argument."""
    if detail_level not in _SCHEMA_DETAIL_LEVELS:
        allowed = ", ".join(sorted(_SCHEMA_DETAIL_LEVELS))
        raise ValueError(
            f"Invalid detail_level '{detail_level}'. Allowed values: {allowed}"
        )
    return detail_level


def _require_boolean(value: bool, parameter_name: str) -> bool:
    """Reject Python values that do not match an MCP boolean schema."""
    if type(value) is not bool:
        raise ValueError(f"{parameter_name} must be a boolean")
    return value


def _schema_metadata_signature(columns: list[dict[str, Any]]) -> str:
    """Return an order-sensitive signature over adapter-visible column metadata."""
    return json.dumps(
        columns,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )


async def _metadata_failure_result(
    runtime,
    *,
    ctx: Context,
    tool_name: str,
    start_time: float,
    connection: ConnectionContext,
    error: Exception,
    error_code: str | None = None,
) -> ToolResult:
    """Return a stable, sanitized failure instead of an empty metadata result."""
    if error_code is None:
        error_code = error.error_code if isinstance(error, MetadataQueryError) else "metadata_query_failed"
    await ctx.error(str(error))
    return _tool_result(
        runtime,
        {
            "success": False,
            "error": str(error),
            "error_code": error_code,
            "connection_id": connection.connection_id,
            "db_type": connection.db_type,
        },
        tool_name=tool_name,
        start_time=start_time,
        connection=connection,
        success=False,
    )


def _context_client_id(ctx: Context) -> str | None:
    """Return the optional MCP client id without failing direct tests."""
    try:
        return getattr(ctx, "client_id", None)
    except Exception:
        return None


def _elapsed_ms(start_time: float) -> float:
    """Return elapsed milliseconds rounded for stable runtime metadata."""
    return round((time.perf_counter() - start_time) * 1000, 3)


def _skill_tool_result(
    payload: dict[str, Any],
    meta: SkillMetadata,
    *,
    mode: str,
    start_time: float,
    connection: ConnectionContext,
    row_count: int | None = None,
    total_rows: int | None = None,
    truncated: bool | None = None,
    audit_logged: bool | None = None,
    preview_token_required: bool | None = None,
    preview_token_validated: bool | None = None,
    preview_token_consumed: bool | None = None,
    preview_token_id: str | None = None,
) -> ToolResult:
    """Attach runtime metadata without changing the structured payload."""
    payload_success = payload.get("success")
    tool_name = (
        "execute_mutation_skill" if meta.type == "mutation" else "execute_query_skill"
    )
    runtime_meta: dict[str, Any] = {
        "tool_name": tool_name,
        "skill_name": meta.name,
        "skill_type": meta.type,
        "skill_version": meta.version,
        "mode": mode,
        "db_type": connection.db_type,
        "connection_id": connection.connection_id,
        "execution_ms": _elapsed_ms(start_time),
        "success": payload_success if isinstance(payload_success, bool) else True,
        "idempotent": meta.idempotent,
    }
    if meta.type == "mutation":
        runtime_meta["execution_outcome"] = payload.get("execution_outcome")
        if "error_code" in payload:
            runtime_meta["error_code"] = payload.get("error_code")
    optional_fields = {
        "row_count": row_count,
        "total_rows": total_rows,
        "truncated": truncated,
        "audit_logged": audit_logged,
        "preview_token_required": preview_token_required,
        "preview_token_validated": preview_token_validated,
        "preview_token_consumed": preview_token_consumed,
        "preview_token_id": preview_token_id,
    }
    runtime_meta.update(
        {key: value for key, value in optional_fields.items() if value is not None}
    )
    return ToolResult(structured_content=payload, meta=runtime_meta)
