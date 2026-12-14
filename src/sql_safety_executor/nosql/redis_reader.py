"""One reviewed Redis HMGET over fixed fields of one server-built hash key."""

from __future__ import annotations

from typing import Any

from .errors import NoSQLReadError, data_error, execution_failed
from .models import NoSQLConfig
from .specs import RedisHashFieldsSpec


def client_options(config: NoSQLConfig) -> dict[str, Any]:
    from redis.backoff import NoBackoff
    from redis.retry import Retry

    return {
        "host": config.redis_host,
        "port": config.redis_port,
        "db": config.redis_db,
        "username": config.redis_username,
        "password": config.redis_password.get_secret_value() if config.redis_password else None,
        "ssl": config.redis_tls,
        "socket_connect_timeout": config.connect_timeout_seconds,
        "socket_timeout": config.query_timeout_seconds,
        # redis-py retries by default; a read is sent at most once here.
        "retry": Retry(NoBackoff(), 0),
        "retry_on_error": [],
        "decode_responses": False,
        "health_check_interval": 0,
        "client_name": "sql-safety-executor",
    }


def create_client(config: NoSQLConfig):
    from redis import Redis

    return Redis(**client_options(config))


def build_key(spec: RedisHashFieldsSpec, value: str) -> str:
    return spec.key.prefix + value


def read(client, config: NoSQLConfig, spec: RedisHashFieldsSpec, key: str) -> list[dict[str, Any]]:
    """Return one cached summary row, or [] when no field exists (not proof of absence)."""
    try:
        values = client.hmget(key, list(spec.fields))
    except Exception as exc:
        raise _execution_error(exc) from None
    if not isinstance(values, list) or len(values) != len(spec.fields):
        raise data_error("nosql_unexpected_reply", "Redis returned an unexpected HMGET reply.")
    if all(value is None for value in values):
        return []
    missing = [name for name, value in zip(spec.fields, values) if value is None]
    if missing:
        raise data_error(
            "nosql_partial_cache_entry",
            f"The cached summary is missing declared field(s) {missing}; no partial summary was returned.",
        )
    row = {}
    for name, value in zip(spec.fields, values):
        if not isinstance(value, bytes):
            raise data_error("nosql_unexpected_reply", "Redis returned an unexpected HMGET value.")
        if len(value) > config.max_value_bytes:
            raise data_error(
                "nosql_value_too_large",
                f"Cached field '{name}' exceeds the configured {config.max_value_bytes}-byte data budget.",
                "The value was already received; this check limits returned data, not driver memory.",
            )
        try:
            row[name] = value.decode("utf-8")
        except UnicodeDecodeError:
            raise data_error(
                "nosql_unsupported_value", f"Cached field '{name}' is not valid UTF-8 text."
            ) from None
    return [row]


def _execution_error(exc: Exception) -> NoSQLReadError:
    from redis import exceptions as errors

    if isinstance(exc, errors.TimeoutError):
        return execution_failed("nosql_timeout", "The Redis read did not finish within its time budget.")
    if isinstance(exc, (errors.NoPermissionError, errors.AuthenticationError,
                        errors.AuthenticationWrongNumberOfArgsError)):
        return execution_failed("nosql_permission_denied", "Redis denied the reviewed read.")
    if isinstance(exc, errors.ConnectionError):
        return execution_failed("nosql_connection_failed", "The Redis connection failed.")
    if isinstance(exc, errors.ResponseError) and str(exc).startswith("WRONGTYPE"):
        return data_error(
            "nosql_wrong_key_type",
            "The reviewed key does not hold a hash; no value was returned.",
        )
    return execution_failed("nosql_query_failed", "Redis rejected or failed the reviewed read.")
