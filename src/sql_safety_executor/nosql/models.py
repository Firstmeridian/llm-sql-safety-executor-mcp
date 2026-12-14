"""Sanitized runtime configuration for one named MongoDB/Redis connection."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from pydantic import SecretStr


@dataclass(frozen=True)
class NoSQLConfig:
    connection_id: str
    db_type: Literal["mongodb", "redis"]
    query_timeout_seconds: int
    connect_timeout_seconds: int
    max_value_bytes: int
    allowed_collections: frozenset[str] = frozenset()
    allowed_key_prefixes: tuple[str, ...] = ()
    mongodb_uri: SecretStr | None = field(default=None, repr=False)
    mongodb_database: str | None = None
    redis_host: str | None = None
    redis_port: int = 6379
    redis_db: int = 0
    redis_username: str | None = None
    redis_password: SecretStr | None = field(default=None, repr=False)
    redis_tls: bool = False

    def policy_summary(self) -> dict:
        """Non-sensitive configured scope; never hosts, URIs or credentials."""
        if self.db_type == "mongodb":
            scope: dict = {"database": self.mongodb_database,
                           "allowed_collections": sorted(self.allowed_collections)}
        else:
            scope = {"allowed_key_prefixes": list(self.allowed_key_prefixes)}
        return {**scope, "read_enabled": bool(self.allowed_collections or self.allowed_key_prefixes),
                "writes_supported": False, "max_value_bytes": self.max_value_bytes}
