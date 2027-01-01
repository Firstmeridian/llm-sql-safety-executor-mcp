"""Prove FTS5 storage and external row identities in a single catalog snapshot."""
from __future__ import annotations

from .errors import DatabaseQueryError
from .identifiers import ascii_identifier_lower as fold
from .relations import RelationReference
from .sqlite_catalog import SQLiteCatalog
from .sqlite_virtual import (
    FTS5Definition,
    fts5_shadow_ddl_matches,
    sqlite_virtual_module,
)

# Built-in xShadowName suffixes for known same-name virtual tables. The
# FTS3/4 callback recognizes _content and _docsize used by FTS5 as well.
_NO_SHADOW_SUFFIXES: frozenset[str] = frozenset()
_RTREE_SHADOW_SUFFIXES = frozenset({"_node", "_parent", "_rowid"})
_FTS3_SHADOW_SUFFIXES = frozenset({"_content", "_docsize", "_segdir", "_segments", "_stat"})
_PEER_SHADOW_SUFFIXES = {
    "dbstat": _NO_SHADOW_SUFFIXES,
    "fts3tokenize": _NO_SHADOW_SUFFIXES,
    "fts4aux": _NO_SHADOW_SUFFIXES,
    "fts5vocab": _NO_SHADOW_SUFFIXES,
    "rtree": _RTREE_SHADOW_SUFFIXES,
    "rtree_i32": _RTREE_SHADOW_SUFFIXES,
    "geopoly": _RTREE_SHADOW_SUFFIXES,
    "fts3": _FTS3_SHADOW_SUFFIXES,
    "fts4": _FTS3_SHADOW_SUFFIXES,
}


def content_rowid_column(catalog: SQLiteCatalog, content: RelationReference, rowid: str) -> str:
    """Map implicit rowid spellings to SQLite's compile-time column name.

    A declared same-name column wins over an implicit alias. INTEGER PK
    aliases have no separate PK index; the historical inline DESC form
    does. WITHOUT ROWID and virtual/view objects gain no implicit alias.
    """
    if fold(rowid) not in {"rowid", "_rowid_", "oid"} or catalog.entries[content][0] != "table":
        return rowid
    schema = content.schema or "main"
    tables = catalog.pragma(schema, "table_list", content.name)
    if not tables:
        raise DatabaseQueryError("view_scope_unresolved")
    actual_schema, actual_name, kind, _ncol, without_rowid, *_ = tables[0]
    if RelationReference(actual_name, actual_schema).key(case_sensitive=False) != content:
        raise DatabaseQueryError("view_scope_unresolved")
    if kind != "table" or without_rowid:
        return rowid
    columns = catalog.pragma(schema, "table_xinfo", content.name, 65536)
    if any(fold(column[1]) == fold(rowid) for column in columns):
        return rowid
    primary = [column for column in columns if column[5] > 0]
    if len(primary) == 1 and fold(primary[0][2]) == "integer":
        indexes = catalog.pragma(schema, "index_list", content.name, 65536)
        if not any(index[3] == "pk" for index in indexes):
            return primary[0][1]
    return "rowid"


def _peer_shadow_suffixes(catalog: SQLiteCatalog, reference: RelationReference) -> frozenset[str] | None:
    # Earlier SQLite builds derive the shadow bit from an unqualified
    # lookup of the root spelling. Only the first resolved object matters.
    for schema in catalog.schemas:
        candidate = RelationReference(reference.name, schema).key(case_sensitive=False)
        if candidate == reference:
            break
        entry = catalog.lookup(candidate)
        if entry is None:
            continue
        rows = catalog.pragma(schema, "table_list", candidate.name)
        if not rows or RelationReference(rows[0][1], rows[0][0]).key(case_sensitive=False) != candidate:
            return None
        kind = rows[0][2]
        # A shadow table is itself a stored table. It supplies no
        # xShadowName callback for a same-named root in another schema.
        if kind in {"table", "view", "shadow"}:
            return _NO_SHADOW_SUFFIXES
        if kind == "virtual":
            return _PEER_SHADOW_SUFFIXES.get(sqlite_virtual_module(entry[1]) or "")
        return None
    return None


def fts5_shadow_reads(
    catalog: SQLiteCatalog, reference: RelationReference, contract: FTS5Definition,
) -> set[RelationReference]:
    # A shadow flag identifies a naming convention. It cannot attest
    # to the stored columns. Re-resolve the root and all dependencies
    # in the same read snapshot used to execute the statement.
    catalog.require_snapshot()
    schema = reference.schema or "main"
    root = catalog.pragma(schema, "table_list", reference.name)
    if (not root or root[0][2] != "virtual"
            or RelationReference(root[0][1], root[0][0]).key(case_sensitive=False) != reference):
        raise DatabaseQueryError("virtual_relation_unsupported")
    # An unused suffix can belong to an unrelated table or even the
    # explicitly declared external content source. Never grant it as storage.
    layout = dict(contract.shadow_layout)
    if not layout:
        raise DatabaseQueryError("virtual_relation_unsupported")
    shadows: dict[str, tuple[RelationReference, str]] = {}
    for suffix in layout:
        expected = RelationReference(reference.name + suffix, schema)
        for actual_schema, actual_name, kind, *_ in catalog.pragma(schema, "table_list", expected.name):
            target = RelationReference(actual_name, actual_schema).key(case_sensitive=False)
            if target != expected or kind not in {"shadow", "table"}:
                raise DatabaseQueryError("virtual_relation_unsupported")
            shadows[suffix] = (target, kind)
    if shadows.keys() != layout.keys():
        raise DatabaseQueryError("virtual_relation_unsupported")
    table_suffixes = {suffix for suffix, (_, kind) in shadows.items() if kind == "table"}
    if table_suffixes:
        peer_suffixes = _peer_shadow_suffixes(catalog, reference)
        # Connecting the real FTS5 table can set more shadow flags.
        # Plain tables must have a suffix the earlier module would miss.
        if peer_suffixes is None or not table_suffixes.isdisjoint(peer_suffixes):
            raise DatabaseQueryError("virtual_relation_unsupported")
    pending = {target.name: layout[suffix] for suffix, (target, _) in shadows.items()}
    for actual_name, kind, definition in catalog.storage_rows(schema, tuple(pending)):
        bodies = pending.pop(fold(actual_name), None)
        if (kind != "table" or not bodies
                or not fts5_shadow_ddl_matches(actual_name, bodies, definition)):
            raise DatabaseQueryError("virtual_relation_unsupported")
    if pending:
        raise DatabaseQueryError("virtual_relation_unsupported")
    return {target for target, _ in shadows.values()}
