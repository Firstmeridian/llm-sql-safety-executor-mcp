"""Strict declarative read specifications for MongoDB/Redis Query Skills.

A specification fixes the target, operation shape and returned fields at
review time. Agents supply only one bounded scalar parameter; they never
supply filters, operators, pipelines, field names, commands, keys or URIs.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import Field, ValidationError, field_validator, model_validator

from sql_safety_executor.config.models import Model
from sql_safety_executor.nosql import MONGO_COLLECTION_PATTERN, REDIS_PREFIX_PATTERN

MONGO_INT64_MIN = -(1 << 63)
MONGO_INT64_MAX = (1 << 63) - 1
MAX_SPEC_FIELDS = 32
_MONGO_FIELD = r"^[A-Za-z_][A-Za-z0-9_]{0,63}$"
_MONGO_COLLECTION = MONGO_COLLECTION_PATTERN
_MONGO_INDEX = r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$"
_REDIS_PREFIX = REDIS_PREFIX_PATTERN
_REDIS_FIELD = r"^[A-Za-z0-9_][A-Za-z0-9_:.-]{0,63}$"
_PARAM_NAME = r"^[A-Za-z_][A-Za-z0-9_]{0,63}$"
# Redis key components exclude separators and glob syntax so a value can
# never change the reviewed keyspace or look like a pattern.
REDIS_KEY_VALUE_PATTERN = re.compile(r"[A-Za-z0-9_-]+")


def _unique(values: tuple[str, ...]) -> tuple[str, ...]:
    if len(set(values)) != len(values):
        raise ValueError("duplicate_field")
    return values


class _ScalarBinding(Model):
    param: str = Field(pattern=_PARAM_NAME)
    # Required for str parameters; checked against the Skill params schema.
    max_length: int | None = Field(default=None, ge=1, le=1024)


class MongoMatch(_ScalarBinding):
    field: str = Field(pattern=_MONGO_FIELD)


class MongoFindUniqueSpec(Model):
    """Equality lookup that must identify at most one document."""

    operation: Literal["find_unique"]
    collection: str = Field(pattern=_MONGO_COLLECTION)
    match: MongoMatch
    projection: tuple[str, ...] = Field(min_length=1, max_length=MAX_SPEC_FIELDS)
    index_hint: str | None = Field(default=None, pattern=_MONGO_INDEX)

    @field_validator("projection")
    @classmethod
    def projection_names(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if any(not re.fullmatch(_MONGO_FIELD, item) for item in value):
            raise ValueError("invalid_field_name")
        return _unique(value)

    @model_validator(mode="after")
    def collection_name(self):
        if self.collection.startswith("system"):
            raise ValueError("system_collection_forbidden")
        return self


class RedisKey(_ScalarBinding):
    prefix: str = Field(pattern=_REDIS_PREFIX)


class RedisHashFieldsSpec(Model):
    """One HMGET over fixed fields of one server-built hash key."""

    operation: Literal["hmget"]
    key: RedisKey
    fields: tuple[str, ...] = Field(min_length=1, max_length=MAX_SPEC_FIELDS)

    @field_validator("fields")
    @classmethod
    def field_names(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if any(not re.fullmatch(_REDIS_FIELD, item) for item in value):
            raise ValueError("invalid_field_name")
        return _unique(value)


NoSQLReadSpec = MongoFindUniqueSpec | RedisHashFieldsSpec
_SPEC_TYPES: dict[str, type[MongoFindUniqueSpec] | type[RedisHashFieldsSpec]] = {
    "mongodb": MongoFindUniqueSpec,
    "redis": RedisHashFieldsSpec,
}


def spec_binding(spec: NoSQLReadSpec) -> _ScalarBinding:
    return spec.match if isinstance(spec, MongoFindUniqueSpec) else spec.key


def parse_read_spec(db_type: str, raw: Any, params: dict[str, dict]) -> NoSQLReadSpec:
    """Validate one source document against its backend and the Skill params."""
    try:
        spec = _SPEC_TYPES[db_type].model_validate(raw)
    except KeyError:
        raise ValueError(f"unsupported NoSQL database type {db_type!r}") from None
    except ValidationError as exc:
        reasons = sorted({".".join(map(str, e["loc"])) + ": " + e["type"]
                          for e in exc.errors(include_input=False, include_url=False)})
        raise ValueError("invalid NoSQL read specification: " + "; ".join(reasons)) from None
    binding = spec_binding(spec)
    if set(params) != {binding.param}:
        raise ValueError(
            f"NoSQL read Skills accept exactly one declared parameter: {binding.param!r}"
        )
    schema = params[binding.param]
    if schema.get("required") is not True:
        raise ValueError(f"parameter {binding.param!r} must be required")
    param_type = schema.get("type", "str")
    if param_type not in {"str", "int"}:
        raise ValueError(f"parameter {binding.param!r} must be type str or int")
    if param_type == "str" and binding.max_length is None:
        raise ValueError(f"str parameter {binding.param!r} requires max_length")
    if param_type == "int" and binding.max_length is not None:
        raise ValueError("max_length applies only to str parameters")
    return spec


def bind_scalar(db_type: str, spec: NoSQLReadSpec, value: Any) -> str | int:
    """Return the exact scalar sent to the backend, or raise ValueError."""
    binding = spec_binding(spec)
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError(f"Parameter '{binding.param}' must be a string or integer scalar")
    if isinstance(value, int):
        if db_type == "mongodb" and not MONGO_INT64_MIN <= value <= MONGO_INT64_MAX:
            raise ValueError(f"Parameter '{binding.param}' is outside the 64-bit integer range")
        if db_type == "redis":
            value = str(value)
            if len(value) > 64:
                raise ValueError(f"Parameter '{binding.param}' is too long")
        return value
    if not value:
        raise ValueError(f"Parameter '{binding.param}' must not be empty")
    if binding.max_length is not None and len(value) > binding.max_length:
        raise ValueError(
            f"Parameter '{binding.param}' exceeds max_length {binding.max_length}"
        )
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise ValueError(f"Parameter '{binding.param}' is not valid Unicode text") from None
    if "\x00" in value:
        raise ValueError(f"Parameter '{binding.param}' must not contain NUL")
    if db_type == "redis" and not REDIS_KEY_VALUE_PATTERN.fullmatch(value):
        raise ValueError(
            f"Parameter '{binding.param}' may contain only ASCII letters, digits, '_' or '-'"
        )
    return value
