"""Sanitized MongoDB/Redis read failures. Messages never contain values or URIs."""

from __future__ import annotations

from typing import Any, Literal

# authorization: rejected before any backend request.
# execution: the backend request failed or its outcome is unknown.
# data: the backend answered, but the result violates the reviewed contract.
FailureCategory = Literal["authorization", "execution", "data"]


class NoSQLReadError(Exception):
    def __init__(self, error_code: str, message: str, *, category: FailureCategory,
                 hint: str | None = None):
        self.error_code = error_code
        self.category = category
        self.hint = hint
        super().__init__(message)

    def error_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "success": False,
            "error_code": self.error_code,
            "error": str(self),
            "failure_category": self.category,
        }
        if self.hint:
            payload["hint"] = self.hint
        return payload


def denied(error_code: str, message: str, hint: str | None = None) -> NoSQLReadError:
    return NoSQLReadError(error_code, message, category="authorization", hint=hint)


def execution_failed(error_code: str, message: str, hint: str | None = None) -> NoSQLReadError:
    return NoSQLReadError(
        error_code, message, category="execution",
        hint=hint or "No automatic retry was attempted. Check the backend or ask the user before retrying.",
    )


def data_error(error_code: str, message: str, hint: str | None = None) -> NoSQLReadError:
    return NoSQLReadError(error_code, message, category="data", hint=hint)
