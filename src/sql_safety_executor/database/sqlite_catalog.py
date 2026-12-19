"""Request-local SQLite catalog facts collected outside the authorizer callback."""
from __future__ import annotations

import sqlite3
import time

from .errors import DatabaseQueryError
from .identifiers import ascii_identifier_lower as fold
from .relations import RelationReference

_CATALOG_NAMES = frozenset({"sqlite_master", "sqlite_schema"})
_TEMP_CATALOG_NAMES = frozenset({"sqlite_temp_master", "sqlite_temp_schema"})


class SQLiteReadSnapshotRequired(Exception):
    """Rebuild the guard under a read transaction before proving FTS5 storage."""

    def __init__(self, catalog_lookups: int):
        super().__init__()
        self.catalog_lookups = catalog_lookups


def catalog_names(reference: RelationReference) -> frozenset[str]:
    names = _CATALOG_NAMES | _TEMP_CATALOG_NAMES if reference.schema == "temp" else _CATALOG_NAMES
    return names if reference.name in names else frozenset()


class SQLiteCatalog:
    """Charge every fixed lookup to the current attempt's remaining budget."""

    def __init__(self, connection: sqlite3.Connection, deadline: float | None, limit: int):
        self._connection = connection
        self._deadline = deadline
        self._limit = limit
        self.lookups = 0
        self.schemas = [row[1] for row in connection.execute("PRAGMA database_list")]
        self.schemas.sort(key=lambda name: 0 if name == "temp" else 1 if name == "main" else 2)
        self.entries: dict[RelationReference, tuple[str, str | None]] = {}
        self._observed: set[RelationReference] = set()
        self._sources: dict[str, list[tuple[RelationReference, str]]] = {}
        self.source_definitions: dict[RelationReference, str | None] = {}

    def require_snapshot(self) -> None:
        if not self._connection.in_transaction:
            raise SQLiteReadSnapshotRequired(self.lookups)

    def _check_deadline(self) -> None:
        if self._deadline is not None and time.monotonic() >= self._deadline:
            raise DatabaseQueryError("query_timeout")

    def _charge(self, count: int = 1) -> None:
        self._check_deadline()
        if self.lookups + count > self._limit:
            raise DatabaseQueryError("view_scope_unresolved")
        self.lookups += count

    def _rows(self, schema: str, name: str, *, sources: bool = False):
        self._charge()
        quoted = '"' + schema.replace('"', '""') + '"'
        kinds = "('view','trigger')" if sources else "('table','view')"
        rows = list(self._connection.execute(
            f"SELECT name, type, sql FROM {quoted}.sqlite_master "
            f"WHERE name = ? COLLATE NOCASE AND type IN {kinds} LIMIT 2", (name,)
        ))
        self._check_deadline()
        return rows

    def storage_rows(self, schema: str, names: tuple[str, ...]):
        """Read one root's stored definitions together, charging each name."""
        if not 1 <= len(names) <= 5:
            raise DatabaseQueryError("virtual_relation_unsupported")
        self._charge(len(names))
        quoted = '"' + schema.replace('"', '""') + '"'
        params = ", ".join("?" for _ in names)
        rows = list(self._connection.execute(
            f"SELECT name, type, sql FROM {quoted}.sqlite_master "
            f"WHERE name COLLATE NOCASE IN ({params}) AND type IN ('table','view') LIMIT ?",
            (*names, len(names) + 1),
        ))
        self._check_deadline()
        return rows

    def pragma(self, schema: str, operation: str, name: str, limit: int = 1):
        if operation not in {"table_list", "table_xinfo", "index_list"}:
            raise ValueError("Unsupported guard catalog PRAGMA")
        self._charge()
        quoted_schema = '"' + schema.replace('"', '""') + '"'
        literal = "'" + name.replace("'", "''") + "'"
        cursor = self._connection.execute(f"PRAGMA {quoted_schema}.{operation}({literal})")
        try:
            rows = cursor.fetchmany(limit + 1)
        finally:
            cursor.close()
        self._check_deadline()
        if len(rows) > limit:
            raise DatabaseQueryError("view_scope_unresolved")
        return rows

    def lookup(self, key: RelationReference) -> tuple[str, str | None] | None:
        if catalog_names(key):
            # The built-in catalog aliases do not list themselves.
            self.entries[key] = ("table", None)
            return self.entries[key]
        self._check_deadline()
        if key not in self._observed:
            self._observed.add(key)
            if key.schema is None:
                raise DatabaseQueryError("view_scope_unresolved")
            rows = self._rows(key.schema, key.name)
            if len(rows) > 1:
                raise DatabaseQueryError("view_scope_unresolved")
            if rows:
                name, kind, definition = rows[0]
                self.entries[RelationReference(name, key.schema).key(case_sensitive=False)] = (kind, definition)
        return self.entries.get(key)

    def resolve(self, reference: RelationReference, owner: str | None = None) -> RelationReference | None:
        search = [reference.schema] if reference.schema is not None else (
            [owner] if owner is not None and owner != "temp" else self.schemas
        )
        if reference.schema is None and fold(reference.name) in _CATALOG_NAMES:
            search = [owner or "main"]
        elif reference.schema is None and fold(reference.name) in _TEMP_CATALOG_NAMES:
            search = ["temp"]
        for schema in search:
            key = RelationReference(reference.name, schema).key(case_sensitive=False)
            if self.lookup(key) is not None:
                return key
        return None

    def source_objects(self, name: str) -> list[tuple[RelationReference, str]]:
        if name not in self._sources:
            self._sources[name] = []
            for schema in self.schemas:
                for actual_name, kind, definition in self._rows(schema, name, sources=True):
                    owner = RelationReference(actual_name, schema).key(case_sensitive=False)
                    self._sources[name].append((owner, kind))
                    self.source_definitions[owner] = definition
        return self._sources[name]

    def has_object(self, name: str) -> bool:
        return any(self.lookup(RelationReference(name, schema).key(case_sensitive=False)) is not None
                   for schema in self.schemas)
