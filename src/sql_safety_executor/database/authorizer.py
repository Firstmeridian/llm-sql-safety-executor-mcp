"""Prepare statement-local SQLite permissions before activating the read callback."""
from __future__ import annotations

import sqlite3
from collections import Counter
from typing import TYPE_CHECKING

from .errors import DatabaseQueryError
from .identifiers import ascii_identifier_lower as fold
from .models import ConnectionPolicy
from .relations import RelationReference
from .semantics import DialectContext
from .sqlite_catalog import SQLiteCatalog, SQLiteReadSnapshotRequired as SQLiteReadSnapshotRequired, catalog_names
from .sqlite_fts_storage import content_rowid_column, fts5_shadow_reads
from .sqlite_read_guard import PlanRead, SQLiteReadGuard as SQLiteReadGuard, ViewCountScope
from .sqlite_virtual import fts5_definition

if TYPE_CHECKING:
    from sql_safety_executor.core.analysis import SQLAnalysis

    ViewAnalyses = dict[tuple[DialectContext, str], SQLAnalysis]


def build_read_guard(connection: sqlite3.Connection, policy: ConnectionPolicy,
                     context: DialectContext, analysis: SQLAnalysis, *, deadline: float | None = None,
                     plan_reads: frozenset[PlanRead] = frozenset(),
                     count_reads: frozenset[RelationReference] = frozenset(),
                     parsed_views: ViewAnalyses | None = None,
                     catalog_limit: int = 2048) -> SQLiteReadGuard:
    """Resolve authorized view edges before activating the read callback.

    Catalog SQL is fixed trusted bootstrap, never an untrusted query or callback
    re-entry. Actual READ events must still match these edges and root grants.
    Views cannot turn their sources into directly authorized base tables.
    """
    guard = SQLiteReadGuard(
        policy, context.default_schema or "main",
        frozenset(fold(name.name) for name in analysis.names if name.role == "cte"),
    )
    guard.explain_dml = (
        analysis.statement_kind == "explain"
        and analysis.explain_payload in {"insert", "update", "delete"}
        and not analysis.has_nested_write
    )
    guard.prepared_plan_reads = plan_reads
    cte_counts = Counter(fold(cte.name) for cte in analysis.ctes)
    query_ctes = {name for name, count in cte_counts.items() if count == 1}
    if analysis.relations or query_ctes or analysis.virtual_relations:
        catalog = SQLiteCatalog(connection, deadline, catalog_limit)
        preparation = _ReadDependencies(guard, catalog, context, query_ctes, parsed_views)
        preparation.collect(analysis, count_reads)
        guard.catalog_lookups = catalog.lookups
    return guard


class _ReadDependencies:
    """Resolve one statement's reachable objects, CTE scopes and plan sources.

    Only the prepared guard reaches SQLite's callback. Catalog objects and
    transient ownership maps expire when preparation ends or is retried.
    """

    def __init__(self, guard: SQLiteReadGuard, catalog: SQLiteCatalog,
                 context: DialectContext, query_ctes: set[str], parsed_views: ViewAnalyses | None):
        self.guard = guard
        self.catalog = catalog
        self.context = context
        self.parsed_views = parsed_views
        self.query_ctes = query_ctes
        self.candidate_ctes = query_ctes.copy()
        self.visited: set[RelationReference] = set()
        self.source_owners: dict[str, RelationReference | None] = {name: None for name in guard.cte_names}
        self.trigger_labels: dict[str, set[RelationReference]] = {}
        self.trigger_views: dict[str, set[ViewCountScope]] = {}

    def collect(self, analysis: SQLAnalysis, count_reads: frozenset[RelationReference]) -> None:
        guard = self.guard
        query_roots = {}
        for reference in analysis.relations:
            target = self.resolve(reference)
            if target is not None:
                if not guard.policy.allows_resolved_relation(target, guard.default_schema):
                    raise DatabaseQueryError("table_access_denied")
                query_roots[reference] = target
                guard.catalog_reads.update(self.catalog_aliases(target))
                self.visit(target)
        self.record_virtuals(analysis)
        if guard.explain_dml:
            self.prepare_sources()
        # SQLite supplies no schema or lexical scope for a source label.
        guard.count_view_sources = {
            owner.name: ViewCountScope(owner) for owner in self.visited
            if owner.name not in self.candidate_ctes and owner.name not in guard.cte_names
            and owner.name not in self.trigger_labels
        }
        if guard.explain_dml:
            self.prepare_plan_reads()
        guard.ephemeral_ctes = frozenset(
            name for name in sorted(self.candidate_ctes) if not self.catalog.has_object(name)
        )
        if not guard.explain_dml:
            self.prepare_query_ctes(analysis, query_roots)
        for target in sorted(count_reads, key=repr):
            guard.checked_count_reads[target] = self.verify_count(target)

    def resolve(self, reference: RelationReference, owner: str | None = None) -> RelationReference | None:
        key = self.catalog.resolve(reference, owner)
        if key is not None:
            self.guard.resolved_bindings.setdefault(key.name, set()).add(key)
        return key

    def catalog_aliases(self, target: RelationReference) -> set[RelationReference]:
        aliases = {RelationReference(name, target.schema) for name in catalog_names(target)}
        for alias in aliases:
            self.guard.resolved_bindings.setdefault(alias.name, set()).add(alias)
        return aliases

    def view_count_dependencies(self, owner: RelationReference | None, source: str | None):
        scope = ViewCountScope(owner, fold(source) if source is not None else None)
        return self.guard.view_dependencies.setdefault(scope, set())

    def source_owner(self, name: str, owner: RelationReference) -> None:
        key = fold(name)
        if key in self.source_owners and self.source_owners[key] != owner:
            raise DatabaseQueryError("view_scope_unresolved")
        self.source_owners[key] = owner

    def record_virtuals(self, result: SQLAnalysis, owner: RelationReference | None = None,
                        *, view_definition: bool = False) -> None:
        guard = self.guard
        schemas = self.catalog.schemas
        for use in result.virtual_relations:
            if use.kind == "sqlite_named":
                target = self.resolve(RelationReference(use.name, use.schema), owner.schema if owner is not None else None)
                if target is None:
                    raise DatabaseQueryError("virtual_relation_unsupported")
                self.visit(target)
                if target not in guard.module_roots:
                    raise DatabaseQueryError("virtual_relation_unsupported")
                continue
            # SQLite's eponymous JSON modules emit main READs, even for a
            # qualified call or a temp/attached view. A syntactic qualifier is
            # not the module's physical binding (verified with native SQLite).
            schema = fold(guard.default_schema)
            if not any(fold(name) == schema for name in schemas) or use.name not in {"json_each", "json_tree"}:
                raise DatabaseQueryError("view_scope_unresolved")
            target = RelationReference(use.name, schema).key(case_sensitive=False)
            if use.schema is not None and not any(fold(name) == fold(use.schema) for name in schemas):
                raise DatabaseQueryError("relation_scope_unresolved")
            stored = self.resolve(RelationReference(use.name, use.schema), owner.schema if owner is not None else None)
            if stored is not None:
                # Resolve the actual object first. Only a verified, authorized
                # FTS5 root may use this spelling as a named table call; it
                # never inherits the eponymous JSON module's abilities.
                if fts5_definition(self.catalog.entries[stored][1]) is None:
                    raise DatabaseQueryError("view_scope_unresolved")
                if owner is None and not guard.policy.allows_resolved_relation(stored, guard.default_schema):
                    raise DatabaseQueryError("view_scope_unresolved")
                if owner is not None:
                    guard.view_edges.add((fold(use.source) if use.source is not None else owner.name, stored))
                    if view_definition:
                        self.view_count_dependencies(owner, use.source).add(stored)
                self.visit(stored)
                continue
            if use.schema is not None and fold(use.schema) != schema:
                raise DatabaseQueryError("relation_scope_unresolved")
            if self.catalog.lookup(target) is not None:
                raise DatabaseQueryError("view_scope_unresolved")
            source = fold(use.source) if use.source is not None else owner.name if owner is not None else None
            guard.virtual_edges.add((source, target))
            guard.resolved_bindings.setdefault(target.name, set()).add(target)
            guard.json_count_bindings[target] = target
            if owner is not None and view_definition:
                self.view_count_dependencies(owner, use.source).add(target)
            if owner is not None and owner.schema not in {None, "temp"}:
                # A persistent attached view can supply its schema on the
                # supplemental READ. The module's column READs still use main.
                alias = RelationReference(target.name, owner.schema)
                guard.json_count_bindings[alias] = target
                if view_definition:
                    self.view_count_dependencies(owner, use.source).add(alias)

    def visit(self, reference: RelationReference) -> None:
        if reference in self.visited or reference in self.guard.module_roots:
            return
        kind, definition = self.catalog.entries[reference]
        if kind == "view":
            self.visit_view(reference, definition)
        else:
            self.visit_table(reference, definition)

    def visit_table(self, reference: RelationReference, definition: str | None) -> None:
        guard = self.guard
        contract = fts5_definition(definition)
        if contract is None:
            return
        if len(guard.module_roots) >= 128:
            raise DatabaseQueryError("view_scope_unresolved")
        guard.module_roots.add(reference)
        guard.module_pragmas.add(("data_version", reference.schema or "main"))
        # Verify actual shadow identities of this known module, not a
        # blanket prefix grant. This is fixed catalog work outside callbacks.
        for target in fts5_shadow_reads(self.catalog, reference, contract):
            guard.module_reads.add(target)
            guard.resolved_bindings.setdefault(target.name, set()).add(target)
        if contract.content is not None:
            content = self.resolve(RelationReference(contract.content, reference.schema))
            if content is None:
                raise DatabaseQueryError("unknown_table")
            guard.module_columns.setdefault(content, set()).update(
                {"", fold(content_rowid_column(self.catalog, content, contract.content_rowid)),
                 *(fold(column) for column in contract.columns)})
            self.visit(content)

    def visit_view(self, reference: RelationReference, definition: str | None) -> None:
        from sql_safety_executor.core.analysis import analyze_sql
        from sql_safety_executor.core.read_rules import restricted_function_code, _SQLITE_PRAGMA_OBJECTS

        guard = self.guard
        self.visited.add(reference)
        if len(self.visited) > 128:
            raise DatabaseQueryError("view_scope_unresolved")
        # Callback source has no schema component. Ambiguous reachable source
        # spellings are unsupported rather than merged into a larger grant.
        self.source_owner(reference.name, reference)
        if guard.explain_dml and self.catalog.source_objects(reference.name) != [(reference, "view")]:
            # DML plans can reach triggers as well as views. The callback source
            # lacks its schema/kind; never conflate matching source spellings.
            raise DatabaseQueryError("view_scope_unresolved")
        if not definition:
            raise DatabaseQueryError("view_scope_unresolved")
        # The catalog row was read again. Only pure parsing can be reused
        # across attempts of this statement. Recompute bindings and grants.
        key = (self.context, definition)
        result = self.parsed_views.get(key) if self.parsed_views is not None else None
        if result is None:
            result = analyze_sql(definition, self.context, view_definition=True)
            if self.parsed_views is not None and len(self.parsed_views) < 128:
                self.parsed_views[key] = result
        if not result.complete or result.has_nested_write:
            raise DatabaseQueryError("view_scope_unresolved")
        # FTS can retain an internal content statement prepared by trusted
        # execution. Compilation callbacks alone do not recheck its functions
        # on every evaluation. Check current, complete view facts before any
        # module work; do not apply the raw-query shape policy to stored views.
        code = restricted_function_code(result.functions)
        if code is not None:
            raise DatabaseQueryError(code)
        self.record_virtuals(result, reference, view_definition=True)
        labels = [fold(cte.name) for cte in result.ctes]
        if len(labels) != len(set(labels)):
            raise DatabaseQueryError("view_scope_unresolved")
        for label in labels:
            self.source_owner(label, reference)
            self.candidate_ctes.add(label)
        # Scope visibility was checked by the analyzer. Unique declarations
        # within this catalog view let us use their names as local identities.
        for use in result.cte_uses:
            self.view_count_dependencies(reference, use.source).add(ViewCountScope(reference, use.name))
        for use in result.relation_uses:
            if fold(use.reference.name) in _SQLITE_PRAGMA_OBJECTS:
                raise DatabaseQueryError("server_state_denied")
            target = self.resolve(use.reference, reference.schema)
            if target is None:
                raise DatabaseQueryError("unknown_table")
            dependencies = self.catalog_aliases(target) | {target}
            source = fold(use.source) if use.source is not None else reference.name
            guard.view_edges.update((source, edge) for edge in dependencies)
            self.view_count_dependencies(reference, use.source).update(dependencies)
            if len(guard.view_edges) > 1024:
                raise DatabaseQueryError("view_scope_unresolved")
            self.visit(target)

    def prepare_sources(self) -> None:
        guard = self.guard
        # Scope IDs are local to one analyzed trigger fragment. Keep the owner
        # and fragment in declaration identity; callback labels alone are not
        # a relation grant and must never become global ephemeral names.
        trigger_scopes: dict[tuple[RelationReference, int, int], set[str]] = {}
        fragment_labels: dict[tuple[RelationReference, int], set[str]] = {}
        sources = {source for _, _, source in guard.prepared_plan_reads if source is not None}
        for source in sorted(sources):
            objects = self.catalog.source_objects(source)
            if len(objects) > 1:
                raise DatabaseQueryError("view_scope_unresolved")
            if source in guard.cte_names:
                if objects:
                    raise DatabaseQueryError("view_scope_unresolved")
                guard.plan_count_sources.add(source)
                guard.prepared_sources.add(source)
            if not objects:
                continue
            owner, kind = objects[0]
            if kind == "view" and (
                owner in self.visited or guard.policy.allows_resolved_relation(owner, guard.default_schema)
            ):
                self.catalog.lookup(owner)
                self.visit(owner)
                guard.prepared_sources.add(source)
            elif kind == "trigger":
                self.prepare_trigger(owner, source, trigger_scopes, fragment_labels)
        # Fully check every fragment's physical dependencies before considering
        # its CTE counts. Shared labels keep separate owner/fragment identities;
        # all of their physical dependencies have been checked independently.
        # Real source objects or outer/view owners must not share those labels.
        unambiguous_labels = {
            label for label, owners in self.trigger_labels.items()
            if not self.catalog.source_objects(label)
            and (label not in self.source_owners or self.source_owners[label] in owners)
        }
        guard.prepared_sources.update(unambiguous_labels)
        for (owner, fragment, _), labels in trigger_scopes.items():
            local_sources = {owner.name} | (fragment_labels[owner, fragment] & unambiguous_labels)
            for label in labels & unambiguous_labels:
                if not self.catalog.has_object(label):
                    guard.trigger_cte_reads.update((label, source) for source in local_sources)
        guard.prepared_sources.update(reference.name for reference in self.visited)
        for source in sources - guard.prepared_sources:
            if source in self.source_owners and not self.catalog.source_objects(source):
                guard.prepared_sources.add(source)
            else:
                raise DatabaseQueryError("view_scope_unresolved")

    def prepare_trigger(self, owner: RelationReference, source: str,
                        trigger_scopes: dict[tuple[RelationReference, int, int], set[str]],
                        fragment_labels: dict[tuple[RelationReference, int], set[str]]) -> None:
        from sql_safety_executor.core.analysis import analyze_sqlite_trigger
        from sql_safety_executor.core.read_rules import restricted_function_code, _SQLITE_PRAGMA_OBJECTS

        guard = self.guard
        self.source_owner(source, owner)
        definition = self.catalog.source_definitions[owner]
        results = analyze_sqlite_trigger(definition, self.context) if definition else None
        if results is None:
            raise DatabaseQueryError("view_scope_unresolved")
        for fragment, result in enumerate(results):
            code = restricted_function_code(result.functions)
            if code is not None:
                raise DatabaseQueryError(code)
            for cte in result.ctes:
                label = fold(cte.name)
                trigger_scopes.setdefault((owner, fragment, cte.scope), set()).add(label)
                fragment_labels.setdefault((owner, fragment), set()).add(label)
                self.trigger_labels.setdefault(label, set()).add(owner)
            for reference in result.relations:
                if fold(reference.name) in _SQLITE_PRAGMA_OBJECTS:
                    raise DatabaseQueryError("server_state_denied")
                target = self.resolve(reference, owner.schema)
                if target is None:
                    raise DatabaseQueryError("unknown_table")
                if not guard.policy.allows_resolved_relation(target, guard.default_schema):
                    raise DatabaseQueryError("table_access_denied")
                self.visit(target)
                if target in self.visited:
                    self.trigger_views.setdefault(source, set()).add(ViewCountScope(target))
            self.record_virtuals(result, owner)
        # SQLite can report a view's extra empty-column READ
        # under its trigger's source. Accept view edges only
        # after every explicit trigger-body/WHEN dependency was
        # checked; a separate direct base count cannot borrow it.
        guard.plan_count_sources.add(owner.name)
        guard.prepared_sources.add(source)

    def prepare_plan_reads(self) -> None:
        guard = self.guard
        for name, database, source in sorted(guard.prepared_plan_reads, key=repr):
            if name is None or database is not None or (name, source) in guard.trigger_cte_reads:
                continue
            # Include unauthorized shadows. A single authorized candidate does
            # not prove SQLite read it; a verified local CTE is handled above.
            candidates = {key for schema in self.catalog.schemas
                          if self.catalog.lookup(key := RelationReference(name, schema).key(case_sensitive=False)) is not None}
            view_scope = guard.count_view_sources.get(source) if source is not None else None
            virtual_candidates = {
                target for label, target in guard.virtual_edges if target.name == name and (
                    label == source or guard.has_view_count_dependency(view_scope, target)
                )
            }
            if virtual_candidates:
                if candidates or len(virtual_candidates) != 1:
                    raise DatabaseQueryError("view_scope_unresolved")
                guard.resolved_bindings[name] = virtual_candidates
                continue
            if source is not None and source not in self.trigger_labels:
                module = RelationReference(name, fold(guard.default_schema))
                if guard.json_count_bindings.get(module) == module and any(
                    guard.has_view_count_dependency(scope, module) for scope in self.trigger_views.get(source, ())
                ):
                    # A schema-less event can name the trigger instead of its
                    # view. Record this proof only for that trigger and module.
                    # The callback will still require empty-column metadata.
                    if candidates:
                        raise DatabaseQueryError("view_scope_unresolved")
                    guard.trigger_view_json_counts[source, name] = module
                    continue
            if len(candidates) != 1:
                raise DatabaseQueryError("view_scope_unresolved")
            guard.resolved_bindings[name] = candidates

    def prepare_query_ctes(self, analysis: SQLAnalysis,
                           query_roots: dict[RelationReference, RelationReference]) -> None:
        guard = self.guard
        for label in guard.ephemeral_ctes:
            owner = self.source_owners.get(label)
            if owner is not None and owner in self.visited:
                guard.count_view_sources[label] = ViewCountScope(owner, label)
        # A source label and a READ target have different identities. visit()
        # rejects label collisions with reachable views and their CTEs, and a
        # SELECT cannot run a trigger. An unrelated catalog object with the
        # same name does not supply a source here; it still blocks treating a
        # READ *of that name* as ephemeral above.
        if self.query_ctes and any(len(bindings) > 1 for bindings in guard.resolved_bindings.values()):
            for use in analysis.relation_uses:
                if use.source is not None and fold(use.source) in self.query_ctes:
                    target = query_roots.get(use.reference)
                    if target is not None:
                        self.view_count_dependencies(None, use.source).update(self.catalog_aliases(target) | {target})
            for use in analysis.cte_uses:
                if use.source in self.query_ctes and use.name in self.query_ctes:
                    self.view_count_dependencies(None, use.source).add(ViewCountScope(None, use.name))

    def verify_count(self, target: RelationReference) -> bool:
        """Verify a supplemental READ without conflating it with a real empty column."""
        guard = self.guard
        column_source = guard.json_count_bindings.get(target, target)
        schema = column_source.schema
        if schema is None or not guard.has_qualified_count_dependency(target):
            return False
        if target in guard.json_count_bindings:
            # Eponymous JSON modules have column metadata but no stored row
            # in table_list. A stored object cannot use this proof.
            if self.catalog.lookup(target) is not None or self.catalog.lookup(column_source) is not None:
                return False
        else:
            aliases = catalog_names(target)
            lookup_name = target.name
            if target in guard.module_roots:
                # visit() proved module ownership. Require this exact virtual
                # root before checking its columns, even with a same-name peer.
                kinds = {"virtual"}
            elif len(guard.resolved_bindings.get(target.name, ())) > 1:
                kinds = {"table"}
            else:
                kinds = {"table", "view"}
            if aliases:
                # table_list finds the built-in catalog by its historical
                # name but can report a different spelling for the same schema.
                lookup_name = "sqlite_temp_master" if schema == "temp" else "sqlite_master"
                kinds = {"table"}
            tables = self.catalog.pragma(schema, "table_list", lookup_name)
            if not tables:
                return False
            actual_schema, actual_name, kind, *_ = tables[0]
            if (fold(actual_schema) != target.schema or kind not in kinds
                    or fold(actual_name) not in (aliases or {target.name})):
                return False
        columns = self.catalog.pragma(schema, "table_xinfo", column_source.name, 65536)
        return bool(columns) and all(name != "" for _, name, *_ in columns)
