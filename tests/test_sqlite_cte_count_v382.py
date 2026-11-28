"""Native empty-column CTE reads must not become physical relation grants."""
import sqlite3

import pytest
from fastmcp import Client

from sql_safety_executor.core.analysis import analyze_sql
from sql_safety_executor.database.authorizer import SQLiteReadGuard, build_read_guard
from sql_safety_executor.database.errors import DatabaseQueryError
from sql_safety_executor.database.models import ConnectionPolicy, DatabaseConfig
from sql_safety_executor.database.relations import RelationReference
from sql_safety_executor.database.semantics import DialectContext
from sql_safety_executor.database.sqlite import SQLiteAdapter
from tests.test_external_read_review_v382 import review_server as review_server
from tests.test_v38_config import bundle as bundle


@pytest.fixture
def adapter(tmp_path):
    path = tmp_path / "cte-count.sqlite"
    with sqlite3.connect(path) as connection:
        connection.executescript(
            "CREATE TABLE orders(n);INSERT INTO orders VALUES(7);"
            "CREATE TABLE hidden(n);INSERT INTO hidden VALUES(99);"
            "CREATE VIEW report AS WITH selected AS MATERIALIZED "
            "(SELECT n FROM hidden) SELECT COUNT(*) AS n FROM selected;"
        )
    value = SQLiteAdapter(config=DatabaseConfig(
        "fixture", "sqlite", 5, 5, ConnectionPolicy(), sqlite_database_path=str(path)))
    assert value.connect()
    yield value
    value.close()


def grant(*names):
    return ConnectionPolicy(allowed_tables=frozenset(names))


@pytest.mark.parametrize("sql,expected", [
    ("WITH selected AS MATERIALIZED (SELECT n FROM orders) SELECT COUNT(*) FROM selected", [(1,)]),
    ("WITH selected AS MATERIALIZED (SELECT n FROM orders), next AS (SELECT n FROM selected) SELECT COUNT(*) FROM next", [(1,)]),
    ("WITH selected AS MATERIALIZED (SELECT n FROM orders) SELECT COUNT(*) FROM selected UNION ALL SELECT SUM(n) FROM selected", [(1,), (7,)]),
    ("WITH selected AS (SELECT 7 n) SELECT COUNT(*) FROM selected UNION ALL SELECT SUM(n) FROM selected", [(1,), (7,)]),
    ('WITH "订单" AS MATERIALIZED (SELECT n FROM orders) SELECT COUNT(*) FROM "订单"', [(1,)]),
])
def test_empty_column_cte_read_uses_verified_ephemeral_identity(adapter, sql, expected):
    assert adapter.execute_read(sql, policy=grant("orders")) == expected


def test_internal_view_cte_count_does_not_grant_its_base(adapter):
    assert adapter.execute_read("SELECT n FROM main.report", policy=grant("main.report")) == [(1,)]
    with pytest.raises(DatabaseQueryError) as denied:
        adapter.execute_read("SELECT COUNT(*) FROM main.hidden", policy=grant("main.report"))
    assert denied.value.error_code == "table_access_denied"


@pytest.mark.parametrize("combine, expected", [
    pytest.param("", 2, id="simple"),
    pytest.param(" UNION ALL SELECT n FROM leaf", 4, id="union-all"),
])
async def test_stored_view_sibling_cte_aggregate_through_mcp(review_server, tmp_path, combine, expected):
    sql = "SELECT total FROM approved"
    server = review_server(
        sql,
        ddl=(
            "INSERT INTO orders VALUES(8);"
            "CREATE VIEW leaf AS SELECT n FROM orders;"
            f"CREATE VIEW inner_view AS SELECT n FROM leaf{combine};"
            "CREATE VIEW approved AS WITH q AS (SELECT n FROM inner_view), "
            "x AS (SELECT COUNT(1) AS total FROM q) SELECT total FROM x;"
        ),
        read={"mode": "allowlist", "tables": ["approved"], "allow_union": True},
    )
    with sqlite3.connect(tmp_path / "db.sqlite") as native:
        rows = native.execute(sql).fetchall()
    assert rows == [(expected,)]

    async with Client(server) as client:
        result = await client.call_tool("query", {"sql": sql})
        assert result.structured_content.get("data") == [{"total": expected}], result.structured_content
        skill = await client.call_tool("execute_query_skill", {"skill_name": "review-probe", "params": {}})
        assert skill.structured_content.get("data") == [{"total": expected}], skill.structured_content
        denied = await client.call_tool("query", {"sql": "SELECT COUNT(1) FROM orders"})
        assert denied.structured_content["error_code"] == "table_access_denied"


@pytest.mark.parametrize("schema", [None, "main"], ids=["schema-less", "qualified"])
@pytest.mark.parametrize("definition, expected", [
    pytest.param("n INTEGER", sqlite3.SQLITE_OK, id="normal"),
    pytest.param('n INTEGER, "" TEXT', sqlite3.SQLITE_DENY, id="empty-column"),
])
def test_stored_view_cte_count_proof_cannot_borrow_sibling_dependency(schema, definition, expected):
    context = DialectContext("sqlite", "main")
    policy = grant("main.report")
    analysis = analyze_sql("SELECT total, m FROM main.report", context)
    bound = RelationReference("bound_base", "main")
    unrelated = RelationReference("other_base", "main")
    bound_event = (sqlite3.SQLITE_READ, bound.name, "", schema, "x")
    with sqlite3.connect(":memory:") as database:
        database.executescript(
            f"CREATE TABLE bound_base({definition}); CREATE TABLE other_base(m);"
            "CREATE VIEW leaf AS SELECT n FROM bound_base;"
            "CREATE VIEW sibling_leaf AS SELECT m FROM other_base;"
            "CREATE VIEW report AS WITH q AS (SELECT n FROM leaf), "
            "x AS (SELECT COUNT(1) AS total FROM q), sibling AS (SELECT m FROM sibling_leaf) "
            "SELECT x.total, sibling.m FROM x CROSS JOIN sibling;"
        )
        first = build_read_guard(database, policy, context, analysis)
        assert first.authorize(*bound_event) == sqlite3.SQLITE_DENY
        assert first.pending_count_reads == {bound}

        prepared = build_read_guard(database, policy, context, analysis, count_reads=frozenset({bound, unrelated}))
        assert prepared.authorize(*bound_event) == expected
        assert prepared.authorize(sqlite3.SQLITE_READ, bound.name, "n", "main", "leaf") == sqlite3.SQLITE_OK
        assert prepared.authorize(sqlite3.SQLITE_READ, bound.name, "n", schema, "x") == sqlite3.SQLITE_DENY
        assert prepared.authorize(sqlite3.SQLITE_READ, unrelated.name, "", schema, "report") == sqlite3.SQLITE_OK
        assert prepared.authorize(sqlite3.SQLITE_READ, unrelated.name, "", schema, "x") == sqlite3.SQLITE_DENY
        assert not prepared.pending_count_reads


def test_stored_view_cte_count_rejects_a_same_named_query_source():
    context = DialectContext("sqlite", "main")
    sql = "WITH x AS (SELECT 1) SELECT total FROM main.report CROSS JOIN x"
    with sqlite3.connect(":memory:") as database:
        database.executescript(
            "CREATE TABLE base(n); INSERT INTO base VALUES(1),(2);"
            "CREATE VIEW leaf AS SELECT n FROM base;"
            "CREATE VIEW report AS WITH q AS (SELECT n FROM leaf), "
            "x AS (SELECT COUNT(1) AS total FROM q) SELECT total FROM x;"
        )
        assert database.execute(sql).fetchall() == [(2,)]
        with pytest.raises(DatabaseQueryError) as denied:
            build_read_guard(database, grant("main.report"), context, analyze_sql(sql, context))
        assert denied.value.error_code == "view_scope_unresolved"


def test_stored_view_cte_edges_leave_schema_qualified_names_physical():
    definition = (
        "CREATE VIEW report AS WITH q AS (SELECT 1 AS n), "
        "x AS (SELECT n FROM q), other AS (SELECT n FROM main.q) "
        "SELECT x.n FROM x CROSS JOIN other"
    )
    analysis = analyze_sql(definition, DialectContext("sqlite", "main"), view_definition=True)
    assert analysis.complete
    assert {(use.source, use.name) for use in analysis.cte_uses} == {
        ("x", "q"), (None, "x"), (None, "other"),
    }
    assert [(use.source, use.reference) for use in analysis.relation_uses] == [
        ("other", RelationReference("q", "main")),
    ]


@pytest.mark.parametrize("schema", ["main", "temp", "aux"])
def test_cte_empty_read_does_not_guess_when_a_catalog_object_shares_its_name(adapter, schema):
    if schema == "aux":
        adapter.execute_write("ATTACH ':memory:' AS aux", {})
    adapter.execute_write(f"CREATE TABLE {schema}.selected(n)", {})
    adapter.execute_write(f"INSERT INTO {schema}.selected VALUES(99)", {})
    with pytest.raises(DatabaseQueryError) as denied:
        adapter.execute_read(
            "WITH selected AS MATERIALIZED (SELECT n FROM orders) SELECT COUNT(*) FROM selected",
            policy=grant("orders"))
    assert denied.value.error_code == "view_scope_unresolved"


@pytest.mark.parametrize("sql", [
    "WITH hidden AS MATERIALIZED (SELECT n FROM orders) SELECT COUNT(*) FROM main.hidden",
    "WITH selected AS MATERIALIZED (SELECT n FROM hidden) SELECT COUNT(*) FROM selected",
    "WITH selected AS MATERIALIZED (SELECT n FROM orders) SELECT COUNT(*) FROM hidden",
])
def test_cte_count_never_authorizes_an_ungranted_physical_dependency(adapter, sql):
    with pytest.raises(DatabaseQueryError) as denied:
        adapter.execute_read(sql, policy=grant("orders"))
    assert denied.value.error_code == "table_access_denied"


def test_missing_database_is_not_a_blanket_cte_name_exception():
    guard = SQLiteReadGuard(grant("orders"), "main", frozenset({"selected"}))
    # Without catalog-verified ephemeral identity, names alone grant nothing.
    assert guard.authorize(sqlite3.SQLITE_READ, "selected", "", None, None) == sqlite3.SQLITE_DENY
    assert guard.authorize(sqlite3.SQLITE_READ, "selected", "n", None, None) == sqlite3.SQLITE_DENY
    assert guard.authorize(sqlite3.SQLITE_READ, "selected", "", "temp", None) == sqlite3.SQLITE_DENY


def test_qualified_view_count_requires_catalog_proof_for_the_exact_dependency():
    context = DialectContext("sqlite", "main")
    policy = grant("main.report")
    analysis = analyze_sql("SELECT COUNT(*) FROM main.report", context)
    target = RelationReference("hidden", "main")
    event = (sqlite3.SQLITE_READ, "hidden", "", "main", None)
    with sqlite3.connect(":memory:") as database:
        database.executescript("CREATE TABLE main.hidden(n); CREATE TEMP TABLE hidden(n);"
                               "CREATE VIEW main.report AS SELECT n FROM main.hidden;")
        first = build_read_guard(database, policy, context, analysis)
        assert first.authorize(*event) == sqlite3.SQLITE_DENY
        assert first.pending_count_reads == {target}
        prepared = build_read_guard(database, policy, context, analysis,
                                    count_reads=frozenset(first.pending_count_reads))
        assert prepared.authorize(*event) == sqlite3.SQLITE_OK
        assert prepared.authorize(sqlite3.SQLITE_READ, "hidden", "", "temp", None) == sqlite3.SQLITE_DENY
        assert prepared.authorize(sqlite3.SQLITE_READ, "hidden", "n", "main", None) == sqlite3.SQLITE_DENY
        assert prepared.authorize(sqlite3.SQLITE_READ, "hidden", "", "main", "unverified") == sqlite3.SQLITE_DENY
        assert not prepared.pending_count_reads
        with pytest.raises(DatabaseQueryError) as denied:
            build_read_guard(database, policy, context, analyze_sql(
                "SELECT COUNT(*) FROM main.report WHERE (SELECT COUNT(*) FROM main.hidden)>0", context))
        assert denied.value.error_code == "table_access_denied"


@pytest.mark.parametrize("schema", [None, "main"], ids=["schema-less", "qualified"])
def test_named_supplemental_count_is_limited_to_its_view_branch(schema):
    context = DialectContext("sqlite", "main")
    policy = grant("main.left_report", "main.right_report")
    analysis = analyze_sql(
        "SELECT COUNT(1) FROM main.left_report UNION ALL SELECT COUNT(1) FROM main.right_report",
        context,
    )
    left = RelationReference("left_base", "main")
    right = RelationReference("right_base", "main")
    event = (sqlite3.SQLITE_READ, left.name, "", schema, "left_report")
    with sqlite3.connect(":memory:") as database:
        database.executescript(
            "CREATE TABLE main.left_base(n); CREATE TABLE main.right_base(n);"
            "CREATE TEMP TABLE left_base(n);"
            "CREATE VIEW left_leaf AS SELECT n FROM left_base;"
            "CREATE VIEW left_mid AS SELECT n FROM left_leaf;"
            "CREATE VIEW left_report AS SELECT n FROM left_mid UNION ALL SELECT n FROM left_mid;"
            "CREATE VIEW right_leaf AS SELECT n FROM right_base;"
            "CREATE VIEW right_report AS SELECT n FROM right_leaf UNION ALL SELECT n FROM right_leaf;"
        )
        first = build_read_guard(database, policy, context, analysis)
        assert first.authorize(*event) == sqlite3.SQLITE_DENY
        assert first.pending_count_reads == {left}

        prepared = build_read_guard(database, policy, context, analysis,
                                    count_reads=frozenset({left, right}))
        assert prepared.authorize(*event) == sqlite3.SQLITE_OK
        assert prepared.authorize(sqlite3.SQLITE_READ, right.name, "", schema, "right_report") == sqlite3.SQLITE_OK
        assert prepared.authorize(sqlite3.SQLITE_READ, left.name, "n", "main", "left_leaf") == sqlite3.SQLITE_OK
        for table, column, db_name, source in [
            (left.name, "", schema, "right_report"),
            (right.name, "", schema, "left_report"),
            (left.name, "", schema, "unknown"),
            (left.name, "", "temp", "left_report"),
            (left.name, "n", schema, "left_report"),
        ]:
            assert prepared.authorize(sqlite3.SQLITE_READ, table, column, db_name, source) == sqlite3.SQLITE_DENY
        assert not prepared.pending_count_reads


@pytest.mark.parametrize("schema", [None, "main"], ids=["schema-less", "qualified"])
def test_named_supplemental_count_keeps_real_empty_columns_ambiguous(schema):
    context = DialectContext("sqlite", "main")
    policy = grant("main.report")
    analysis = analyze_sql("SELECT COUNT(1) FROM main.report", context)
    target = RelationReference("hidden", "main")
    with sqlite3.connect(":memory:") as database:
        database.executescript(
            'CREATE TABLE hidden("" TEXT);'
            'CREATE VIEW leaf AS SELECT "" AS n FROM hidden;'
            "CREATE VIEW report AS SELECT n FROM leaf UNION ALL SELECT n FROM leaf;"
        )
        prepared = build_read_guard(database, policy, context, analysis, count_reads=frozenset({target}))
        assert prepared.authorize(sqlite3.SQLITE_READ, "hidden", "", "main", "leaf") == sqlite3.SQLITE_OK
        assert prepared.authorize(sqlite3.SQLITE_READ, "hidden", "", schema, "report") == sqlite3.SQLITE_DENY
        assert not prepared.pending_count_reads


def test_named_supplemental_count_rejects_a_view_name_shared_by_its_cte():
    context = DialectContext("sqlite", "main")
    policy = grant("main.report")
    analysis = analyze_sql("SELECT COUNT(1) FROM main.report", context)
    target = RelationReference("hidden", "main")
    with sqlite3.connect(":memory:") as database:
        database.executescript(
            "CREATE TABLE hidden(n); CREATE VIEW leaf AS SELECT n FROM hidden;"
            "CREATE VIEW report AS WITH report AS (SELECT n FROM leaf) "
            "SELECT n FROM report UNION ALL SELECT n FROM report;"
        )
        prepared = build_read_guard(database, policy, context, analysis, count_reads=frozenset({target}))
        assert prepared.authorize(sqlite3.SQLITE_READ, "hidden", "n", "main", "leaf") == sqlite3.SQLITE_OK
        for schema in (None, "main"):
            assert prepared.authorize(sqlite3.SQLITE_READ, "hidden", "", schema, "report") == sqlite3.SQLITE_DENY
        assert not prepared.pending_count_reads


def test_named_json_count_alias_is_limited_to_the_reachable_attached_branch():
    context = DialectContext("sqlite", "main")
    policy = grant("main.main_report", "aux.aux_report")
    analysis = analyze_sql(
        "SELECT COUNT(1) FROM main.main_report UNION ALL SELECT COUNT(1) FROM aux.aux_report",
        context,
    )
    targets = frozenset({RelationReference("json_each", "main"), RelationReference("json_each", "aux")})
    with sqlite3.connect(":memory:") as database:
        database.executescript(
            "ATTACH ':memory:' AS aux;"
            "CREATE VIEW main_leaf AS SELECT value AS n FROM json_each('[7]');"
            "CREATE VIEW main_report AS SELECT n FROM main_leaf UNION ALL SELECT n FROM main_leaf;"
            "CREATE VIEW aux.aux_leaf AS SELECT value AS n FROM json_each('[8]');"
            "CREATE VIEW aux.aux_report AS SELECT n FROM aux_leaf UNION ALL SELECT n FROM aux_leaf;"
        )
        prepared = build_read_guard(database, policy, context, analysis, count_reads=targets)
        assert prepared.authorize(sqlite3.SQLITE_READ, "json_each", "", "aux", "aux_report") == sqlite3.SQLITE_OK
        assert prepared.authorize(sqlite3.SQLITE_READ, "json_each", "", None, "aux_report") == sqlite3.SQLITE_OK
        assert prepared.authorize(sqlite3.SQLITE_READ, "json_each", "", "main", "main_report") == sqlite3.SQLITE_OK
        assert prepared.authorize(sqlite3.SQLITE_READ, "json_each", "", "aux", "main_report") == sqlite3.SQLITE_DENY
        assert not prepared.pending_count_reads


def test_attached_json_count_alias_cannot_grant_column_or_shadow_reads():
    context = DialectContext("sqlite", "main")
    policy = grant("aux.report")
    analysis = analyze_sql("SELECT COUNT(*) FROM aux.report", context)
    alias = RelationReference("json_each", "aux")
    shadow = RelationReference("json_each", "temp")
    event = (sqlite3.SQLITE_READ, "json_each", "", "aux", None)
    with sqlite3.connect(":memory:") as database:
        database.executescript(
            "ATTACH ':memory:' AS aux;"
            "CREATE VIEW aux.report AS SELECT value FROM json_each('[7,8]');"
            'CREATE TEMP TABLE json_each("" TEXT, value INTEGER);'
        )
        first = build_read_guard(database, policy, context, analysis)
        assert first.authorize(*event) == sqlite3.SQLITE_DENY
        assert first.pending_count_reads == {alias}

        prepared = build_read_guard(database, policy, context, analysis,
                                    count_reads=frozenset({alias, shadow}))
        assert prepared.authorize(*event) == sqlite3.SQLITE_OK
        assert prepared.authorize(sqlite3.SQLITE_READ, "json_each", "value", "main", "report") == sqlite3.SQLITE_OK
        for schema, column, source in [
            ("aux", "value", "report"),
            ("temp", "value", "report"),
            ("temp", "", None),
        ]:
            assert prepared.authorize(sqlite3.SQLITE_READ, "json_each", column, schema, source) == sqlite3.SQLITE_DENY
        assert not prepared.pending_count_reads


def test_qualified_count_proof_does_not_treat_a_real_empty_column_as_synthetic():
    context = DialectContext("sqlite", "main")
    policy = grant("main.report")
    analysis = analyze_sql("SELECT * FROM main.report", context)
    target = RelationReference("hidden", "main")
    with sqlite3.connect(":memory:") as database:
        database.executescript('CREATE TABLE hidden("" TEXT); CREATE VIEW report AS SELECT "" FROM hidden;')
        guard = build_read_guard(database, policy, context, analysis, count_reads=frozenset({target}))
        assert guard.authorize(sqlite3.SQLITE_READ, "hidden", "", "main", "report") == sqlite3.SQLITE_OK
        assert guard.authorize(sqlite3.SQLITE_READ, "hidden", "", "main", None) == sqlite3.SQLITE_DENY
        assert not guard.pending_count_reads


@pytest.mark.parametrize("definition,column,expected", [
    ("fts5(body)", "body", sqlite3.SQLITE_OK),
    ('fts5("")', "", sqlite3.SQLITE_DENY),
    ("rtree(id, minimum, maximum)", "id", sqlite3.SQLITE_DENY),
], ids=["fts5", "fts5-empty-name", "unrecognized-module"])
def test_qualified_virtual_view_count_requires_verified_module_and_columns(definition, column, expected):
    context = DialectContext("sqlite", "main")
    policy = grant("main.report")
    analysis = analyze_sql("SELECT COUNT(*) FROM main.report", context)
    target = RelationReference("indexed_rows", "main")
    with sqlite3.connect(":memory:") as database:
        database.executescript(
            f"CREATE VIRTUAL TABLE indexed_rows USING {definition};"
            f'CREATE VIEW report AS SELECT "{column}" FROM indexed_rows;'
        )
        guard = build_read_guard(database, policy, context, analysis, count_reads=frozenset({target}))
        assert guard.authorize(sqlite3.SQLITE_READ, "indexed_rows", column, "main", "report") == sqlite3.SQLITE_OK
        assert guard.authorize(sqlite3.SQLITE_READ, "indexed_rows", "", "main", None) == expected
        assert not guard.pending_count_reads


def test_qualified_count_retry_uses_one_read_snapshot(adapter, monkeypatch):
    from sql_safety_executor.database import sqlite as adapter_module

    adapter.execute_write("CREATE VIEW counted AS SELECT n FROM hidden", {})
    seen_transactions = []
    native_authorize = SQLiteReadGuard.authorize

    def qualified(self, action, first, second, schema, source):
        if (action, first, second, schema, source) == (sqlite3.SQLITE_READ, "hidden", "", None, None):
            schema = "main"  # Exercise the 3.53.1 callback on older SQLite too.
        return native_authorize(self, action, first, second, schema, source)

    def track_transaction(connection, *args, **kwargs):
        seen_transactions.append(connection.in_transaction)
        return build_read_guard(connection, *args, **kwargs)

    monkeypatch.setattr(SQLiteReadGuard, "authorize", qualified)
    monkeypatch.setattr(adapter_module, "build_read_guard", track_transaction)
    assert adapter.execute_read("SELECT COUNT(*) FROM main.counted", policy=grant("main.counted")) == [(1,)]
    assert seen_transactions == [False, True]
    with adapter._engine.connect() as connection:
        assert not connection.connection.dbapi_connection.in_transaction


@pytest.mark.parametrize("fail_on", [1, 2])
def test_count_proof_does_not_retry_function_evaluation(adapter, fail_on):
    calls = []
    pending_counts = []
    target = RelationReference("hidden", "main")

    def evaluate(value):
        calls.append(value)
        if len(calls) < fail_on:
            return value
        guard = adapter._active_guard
        assert guard is not None
        # Model a nested read's qualified COUNT callback across SQLite versions.
        # A function exception reaches the outer statement as SQLITE_ERROR.
        guard.authorize(sqlite3.SQLITE_READ, "hidden", "", "main", None)
        pending_counts.append(guard.pending_count_reads.copy())
        raise ValueError("test function failed during evaluation")

    with adapter._engine.begin() as connection:
        connection.exec_driver_sql("INSERT INTO main.hidden VALUES (100)")
        connection.exec_driver_sql("CREATE VIEW main.checked_report AS SELECT n FROM main.hidden")
        connection.connection.dbapi_connection.create_function("count_proof_eval", 1, evaluate)

    with pytest.raises(DatabaseQueryError):
        adapter.execute_read("SELECT count_proof_eval(n) FROM main.checked_report",
                             policy=grant("main.checked_report"))
    assert len(calls) == fail_on and pending_counts == [{target}]
    assert adapter._active_guard is None and adapter._read_request is None


@pytest.mark.parametrize("name,code", [("SLEEP", "expensive_function_denied"), ("USER", "server_state_denied")])
def test_ephemeral_count_keeps_function_checks_before_evaluation(adapter, name, code):
    called = []
    with adapter._engine.connect() as connection:
        connection.connection.dbapi_connection.create_function(name, 0, lambda: called.append(True) or 7)
    with pytest.raises(DatabaseQueryError) as denied:
        adapter.execute_read(
            f'WITH selected AS MATERIALIZED (SELECT "{name}"() AS n FROM orders) SELECT COUNT(*) FROM selected',
            policy=grant("orders"))
    assert denied.value.error_code == code and called == []
