"""Compile-time read decisions using only facts prepared for the current statement."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field

from .identifiers import ascii_identifier_lower as fold
from .models import ConnectionPolicy
from .relations import RelationReference

PlanRead = tuple[str | None, str | None, str | None]  # table (None: source only), database, source


@dataclass(frozen=True)
class ViewCountScope:
    view: RelationReference | None  # None for CTEs declared in the query itself.
    cte: str | None = None


@dataclass
class SQLiteReadGuard:
    policy: ConnectionPolicy
    default_schema: str
    cte_names: frozenset[str] = frozenset()
    view_edges: set[tuple[str, RelationReference]] = field(default_factory=set)
    count_view_sources: dict[str, ViewCountScope] = field(default_factory=dict)
    view_dependencies: dict[ViewCountScope, set[RelationReference | ViewCountScope]] = field(default_factory=dict)
    resolved_bindings: dict[str, set[RelationReference]] = field(default_factory=dict)
    ephemeral_ctes: frozenset[str] = frozenset()
    explain_dml: bool = False
    denial: str | None = None
    prepared_plan_reads: frozenset[PlanRead] = frozenset()
    pending_plan_reads: set[PlanRead] = field(default_factory=set)
    checked_count_reads: dict[RelationReference, bool] = field(default_factory=dict)
    pending_count_reads: set[RelationReference] = field(default_factory=set)
    catalog_lookups: int = 0
    plan_count_sources: set[str] = field(default_factory=set)
    prepared_sources: set[str] = field(default_factory=set)
    trigger_cte_reads: set[tuple[str, str]] = field(default_factory=set)
    trigger_view_json_counts: dict[tuple[str, str], RelationReference] = field(default_factory=dict)
    virtual_edges: set[tuple[str | None, RelationReference]] = field(default_factory=set)
    json_count_bindings: dict[RelationReference, RelationReference] = field(default_factory=dict)
    catalog_reads: set[RelationReference] = field(default_factory=set)
    module_roots: set[RelationReference] = field(default_factory=set)
    module_reads: set[RelationReference] = field(default_factory=set)
    module_columns: dict[RelationReference, set[str]] = field(default_factory=dict)
    module_pragmas: set[tuple[str, str]] = field(default_factory=set)

    def deny(self, code: str) -> int:
        if self.denial is None:
            self.denial = code
        return sqlite3.SQLITE_DENY

    def request_plan_read(self, name: str | None, database: str | None, source: str | None) -> bool:
        request = (fold(name) if name is not None else None, fold(database) if database is not None else None,
                   fold(source) if source is not None else None)
        if not self.explain_dml or request in self.prepared_plan_reads:
            return False
        self.pending_plan_reads.add(request)
        return True

    def has_qualified_count_dependency(self, reference: RelationReference, source: str | None = None) -> bool:
        binding = self.json_count_bindings.get(reference, reference)
        candidates = self.resolved_bindings.get(binding.name, set())
        if binding not in candidates:
            return False
        if len(candidates) > 1:
            if self.explain_dml or reference in self.json_count_bindings:
                return False
            # A named query CTE can use only the grants and view dependencies
            # reachable from its own body, in either callback format.
            if source is not None and source in self.cte_names and not self.has_view_count_dependency(
                ViewCountScope(None, source), reference
            ):
                return False
        return (reference in self.catalog_reads or reference in self.json_count_bindings
                or any(target == reference for _, target in self.view_edges))

    def has_view_count_dependency(self, scope: ViewCountScope | None, target: RelationReference) -> bool:
        if scope is None:
            return False
        pending = [scope]
        seen = {scope}
        while pending:
            for dependency in self.view_dependencies.get(pending.pop(), ()):
                if dependency == target:
                    return True
                child = ViewCountScope(dependency) if isinstance(dependency, RelationReference) else dependency
                if child in self.view_dependencies and child not in seen:
                    seen.add(child)
                    pending.append(child)
        return False

    def authorize_count_read(self, reference: RelationReference) -> int:
        if reference not in self.checked_count_reads:
            self.pending_count_reads.add(reference)
        return sqlite3.SQLITE_OK if self.checked_count_reads.get(reference, False) else self.deny("table_access_denied")

    def authorize_unscoped_count(self, candidates: set[RelationReference], source: str | None) -> int:
        # SQLite supplied no schema. Every possible target needs an authorized
        # route and independent column proof in the same snapshot.
        if not all(self.has_qualified_count_dependency(candidate, source) for candidate in candidates):
            return self.deny("view_scope_unresolved")
        self.pending_count_reads.update(candidates.difference(self.checked_count_reads))
        if all(self.checked_count_reads.get(candidate, False) for candidate in candidates):
            return sqlite3.SQLITE_OK
        return self.deny("view_scope_unresolved")

    def authorize(self, action: int, first: str | None, second: str | None,
                  database: str | None, source: str | None) -> int:
        from sql_safety_executor.core.read_rules import (
            restricted_function_code, _SQLITE_PRAGMA_OBJECTS,
        )
        if action == sqlite3.SQLITE_READ:
            if first is None:
                return self.deny("table_access_denied")
            if fold(first) in _SQLITE_PRAGMA_OBJECTS:
                return self.deny("server_state_denied")
            unscoped = database is None
            source_key = fold(source) if source is not None else None
            count_source = second == "" and (
                source_key is None or not self.explain_dml and source_key in self.cte_names
                or self.explain_dml and source_key in self.plan_count_sources
            )
            if database is None:
                # Materialized/constant CTE counts can emit an empty-column
                # READ of the CTE itself. This is not a physical relation grant:
                # bootstrap verified a unique declaration and no catalog object
                # with that spelling; all actual base READs remain checked.
                if second == "" and (fold(first) in self.ephemeral_ctes or (
                    self.explain_dml and source_key is not None
                    and (fold(first), source_key) in self.trigger_cte_reads
                )):
                    return sqlite3.SQLITE_OK
                # A trigger can introduce a relation absent from the outer
                # statement. Resolve all matching catalogs outside this callback
                # before accepting its database-less count, including shadows.
                if self.request_plan_read(first, database, source):
                    return self.deny("view_scope_unresolved")
                if source_key is not None:
                    target = self.trigger_view_json_counts.get((source_key, fold(first)))
                    if target is not None:
                        if second != "":
                            return self.deny("view_scope_unresolved")
                        return self.authorize_count_read(target)
                # SQLite emits extra empty-column READ events without a DB
                # for some rowid/count/order plans. Use a unique binding or
                # prove all candidate tables for a supplemental SELECT read.
                name = fold(first)
                candidates = self.resolved_bindings.get(name, set())
                if len(candidates) != 1:
                    if len(candidates) > 1 and count_source and not self.explain_dml:
                        return self.authorize_unscoped_count(candidates, source_key)
                    return self.deny("view_scope_unresolved")
                database = next(iter(candidates)).schema
                if database is None:
                    return self.deny("view_scope_unresolved")
            reference = RelationReference(first, database)
            key = reference.key(case_sensitive=False)
            if source_key is None:
                allowed = self.policy.allows_resolved_relation(reference, self.default_schema)
            else:
                allowed = (source_key, key) in self.view_edges or (
                    source_key in self.cte_names and self.policy.allows_resolved_relation(reference, self.default_schema)
                )
                # Trigger NEW/OLD and indirect reads retain the database/table
                # supplied by SQLite. Only a verified non-executing DML plan
                # may use this direct grant, independent of its source label.
                if self.explain_dml:
                    allowed = allowed or self.policy.allows_resolved_relation(reference, self.default_schema)
            allowed = allowed or (source_key, key) in self.virtual_edges
            allowed = allowed or key in self.catalog_reads
            allowed = allowed or key in self.module_reads
            column = fold(second or "")
            allowed = allowed or column in self.module_columns.get(key, set())
            # FTS5 prepares a separate SELECT for ORDER BY rank. Its
            # qualified reads of rowid and the two hidden columns carry no
            # view source. Explicit relations were checked before execution.
            if (not allowed and source_key is None and not unscoped and not self.explain_dml
                    and key in self.module_roots and column in {"rowid", "rank", key.name}):
                allowed = True
            if not allowed and second == "":
                if count_source and unscoped:
                    # SQLite can drop the view source from an extra COUNT READ.
                    allowed = (any(target == key for _, target in self.view_edges)
                               or any(target == key for _, target in self.virtual_edges))
                elif (
                    count_source or source_key is not None
                    and self.has_view_count_dependency(self.count_view_sources.get(source_key), key)
                ) and self.has_qualified_count_dependency(key, source_key):
                    # Compound view plans can report a descendant under an
                    # outer view's name. An empty column can also be real.
                    # Verify column metadata outside preparation in both cases.
                    if key not in self.checked_count_reads:
                        return self.authorize_count_read(key)
                    allowed = self.checked_count_reads[key]
            if not allowed and source is not None and self.request_plan_read(first, database, source):
                # An authorized view first reached from a trigger may need its
                # dependency edges. Abort preparation; never inspect SQL here.
                return self.deny("view_scope_unresolved")
            return sqlite3.SQLITE_OK if allowed else self.deny("table_access_denied")
        if action == sqlite3.SQLITE_FUNCTION:
            code = restricted_function_code({fold(second or "")})
            if code is not None:
                return self.deny(code)
            return sqlite3.SQLITE_OK
        if action in {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE}:
            if (self.explain_dml and source is not None and fold(source) not in self.prepared_sources
                    and self.request_plan_read(None, None, source)):
                return self.deny("view_scope_unresolved")
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_PRAGMA:
            # Callback parameters do not identify module provenance. These are
            # explicit operation-scoped abilities of verified FTS roots, after
            # all direct query/view references have been checked separately.
            if (second is None and database is not None
                    and (fold(first or ""), fold(database)) in self.module_pragmas):
                return sqlite3.SQLITE_OK
            return self.deny("server_state_denied")
        if self.explain_dml and action in {sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE}:
            # These are compilation events for a verified, non-executing DML
            # plan. Still authorize every target, including trigger targets.
            if first is None or database is None:
                return self.deny("table_access_denied")
            reference = RelationReference(first, database)
            allowed = self.policy.allows_resolved_relation(reference, self.default_schema)
            if (allowed and source is not None and fold(source) not in self.prepared_sources
                    and self.request_plan_read(None, None, source)):
                return self.deny("view_scope_unresolved")
            return sqlite3.SQLITE_OK if allowed else self.deny("table_access_denied")
        return self.deny("read_only_required")
