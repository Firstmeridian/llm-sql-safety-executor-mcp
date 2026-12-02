"""One reviewed MongoDB equality read with fixed projection and bounded fetch."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .errors import NoSQLReadError, data_error, execution_failed
from .models import NoSQLConfig
from .specs import MongoFindUniqueSpec

# Two candidates are enough to detect a non-unique business key without
# counting; the first match is never used to hide a duplicate.
FETCH_LIMIT = 2
_PERMISSION_CODES = frozenset({13, 18})  # Unauthorized, AuthenticationFailed
_TIMEOUT_CODES = frozenset({50, 262})  # MaxTimeMSExpired, ExceededTimeLimit


def client_options(config: NoSQLConfig) -> dict[str, Any]:
    """Driver options; keyword arguments override options embedded in the URI."""
    return {
        "connectTimeoutMS": config.connect_timeout_seconds * 1000,
        "serverSelectionTimeoutMS": config.connect_timeout_seconds * 1000,
        # Client-side operation timeout: bounds the whole read including cursor
        # fetches and sends the remaining budget to the server as maxTimeMS.
        "timeoutMS": config.query_timeout_seconds * 1000,
        "retryReads": False,
        "retryWrites": False,
        "connect": False,
        "appname": "sql-safety-executor",
    }


def create_client(config: NoSQLConfig):
    from pymongo import MongoClient

    assert config.mongodb_uri is not None
    return MongoClient(config.mongodb_uri.get_secret_value(), **client_options(config))


def read(client, config: NoSQLConfig, spec: MongoFindUniqueSpec, value: str | int) -> list[dict[str, Any]]:
    """Return zero or one row, or raise NoSQLReadError."""
    from bson.codec_options import CodecOptions, DatetimeConversion
    from bson.raw_bson import RawBSONDocument

    codec = CodecOptions(
        document_class=RawBSONDocument, tz_aware=True, tzinfo=timezone.utc,
        datetime_conversion=DatetimeConversion.DATETIME,
    )
    projection = {name: 1 for name in spec.projection}
    if "_id" not in projection:
        projection["_id"] = 0
    options: dict[str, Any] = {"limit": FETCH_LIMIT, "batch_size": FETCH_LIMIT}
    if spec.index_hint is not None:
        options["hint"] = spec.index_hint
    cursor = None
    try:
        collection = client.get_database(config.mongodb_database).get_collection(
            spec.collection, codec_options=codec
        )
        cursor = collection.find({spec.match.field: value}, projection, **options)
        documents = [document.raw for document in cursor]
    except Exception as exc:
        raise _execution_error(exc) from None
    finally:
        if cursor is not None:
            try:
                cursor.close()
            except Exception:
                pass
    if len(documents) > 1:
        raise data_error(
            "nosql_duplicate_match",
            "More than one document matched the reviewed unique lookup; no document was returned.",
            "The business key is not unique in this collection. Report the data issue to the user.",
        )
    return [_row(raw, spec, config) for raw in documents]


def _row(raw: bytes, spec: MongoFindUniqueSpec, config: NoSQLConfig) -> dict[str, Any]:
    from bson import decode
    from bson.codec_options import CodecOptions, DatetimeConversion

    if len(raw) > config.max_value_bytes:
        raise data_error(
            "nosql_value_too_large",
            f"The matched document exceeds the configured {config.max_value_bytes}-byte data budget.",
        )
    try:
        document = decode(raw, codec_options=CodecOptions(
            tz_aware=True, tzinfo=timezone.utc,
            datetime_conversion=DatetimeConversion.DATETIME,
        ))
    except Exception:
        raise data_error("nosql_result_decoding_failed",
                         "The matched document could not be decoded faithfully.") from None
    if set(document) - set(spec.projection):
        raise data_error("nosql_unexpected_field", "The backend returned an undeclared field.")
    row = {}
    for name in spec.projection:
        if name not in document:
            raise data_error("nosql_field_missing",
                             f"The matched document has no value for declared field '{name}'.")
        row[name] = _value(name, document[name])
    return row


def _value(name: str, value: Any) -> Any:
    from bson.decimal128 import Decimal128

    if value is None or isinstance(value, (bool, str, float)):
        return value
    if isinstance(value, int):  # Int32 and Int64 decode as exact Python ints.
        return int(value)
    if isinstance(value, datetime):
        return value
    if isinstance(value, Decimal128):
        return value.to_decimal()
    raise data_error(
        "nosql_unsupported_value",
        f"Declared field '{name}' contains a {type(value).__name__} value that this Skill does not convert.",
        "Only flat string, boolean, number, Decimal128, date and null values are returned.",
    )


def _execution_error(exc: Exception) -> NoSQLReadError:
    from pymongo.errors import ConnectionFailure, OperationFailure, PyMongoError

    if getattr(exc, "timeout", False) or isinstance(exc, OperationFailure) and exc.code in _TIMEOUT_CODES:
        return execution_failed("nosql_timeout", "The MongoDB read did not finish within its time budget.")
    if isinstance(exc, OperationFailure) and exc.code in _PERMISSION_CODES:
        return execution_failed("nosql_permission_denied", "MongoDB denied the reviewed read.")
    if isinstance(exc, ConnectionFailure):
        return execution_failed("nosql_connection_failed", "The MongoDB connection failed.")
    if isinstance(exc, PyMongoError):
        return execution_failed("nosql_query_failed", "MongoDB rejected or failed the reviewed read.")
    return execution_failed("nosql_query_failed", "The MongoDB read failed.")
