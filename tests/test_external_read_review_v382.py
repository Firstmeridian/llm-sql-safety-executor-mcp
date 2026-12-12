"""Positive capabilities and scope contracts from the 2c0a9e7 review."""
from types import SimpleNamespace
import sqlite3

import pytest
from fastmcp import Client

from sql_safety_executor import create_server, load_config
from sql_safety_executor.core.analysis import analyze_sql
from sql_safety_executor.core.policy import _validate_sql_query_policy
from sql_safety_executor.database.authorizer import build_read_guard
from sql_safety_executor.database.errors import DatabaseQueryError
from sql_safety_executor.database.models import ConnectionPolicy
from sql_safety_executor.database.mysql import MySQLAdapter
from sql_safety_executor.database.relations import RelationReference
from sql_safety_executor.database.semantics import DialectContext
from tests.test_v38_config import bundle as bundle


@pytest.mark.parametrize(("granted", "month"), [
    pytest.param(False, 1, id="denial-has-no-report"),
    pytest.param(True, 1, id="authorized-report-includes-null-orders"),
    pytest.param(True, 3, id="authorized-empty-month"),
])
@pytest.mark.parametrize("tool", ["query", "execute_query_skill"])
async def test_monthly_report_evidence_from_public_tools(bundle, tmp_path, granted, month, tool):
    """Compare the fixed Skill and an independently specified report on frozen rows."""
    _, connections, _, save = bundle
    alias = "reports"
    skill = "sample-monthly-sales-report-sqlite"
    connections["connections"][alias] = {
        "type": "sqlite", "sqlite": {"path": "reports.sqlite"},
        "read": {"mode": "allowlist", "tables": ["orders"] if granted else ["other"]},
    }
    with sqlite3.connect(tmp_path / "reports.sqlite") as db:
        db.executescript("""
            CREATE TABLE other(id INTEGER);
            CREATE TABLE orders(order_date TEXT, total_amount INTEGER);
            INSERT INTO orders VALUES
                ('2025-01-01', 999), ('2026-01-01', 12), ('2026-01-01', NULL),
                ('2026-01-31', NULL), ('2026-02-01', 888);
        """)

    # Each trial requests all metrics in one statement on an identical fixture.
    # Select the entry point before receiving any response.
    if tool == "query":
        arguments = {"sql": f"""
            SELECT date(order_date) AS date, COUNT(*) AS order_count,
                   SUM(COALESCE(total_amount, 0)) AS revenue,
                   ROUND(AVG(total_amount), 2) AS avg_order_value
            FROM orders
            WHERE order_date >= '2026-{month:02d}-01'
              AND order_date < date('2026-{month:02d}-01', '+1 month')
            GROUP BY date(order_date) ORDER BY date(order_date)
        """}
    else:
        arguments = {"skill_name": skill, "params": {"year": 2026, "month": month}}
    expected = [
        {"date": "2026-01-01", "order_count": 2, "revenue": 12, "avg_order_value": 12},
        {"date": "2026-01-31", "order_count": 1, "revenue": 0, "avg_order_value": None},
    ] if month == 1 else []
    server = create_server(load_config(save(use_skills=True)))
    try:
        async with Client(server, mode="auto") as client:
            response = await client.call_tool(tool, {"connection_id": alias, **arguments})
            body = response.structured_content
            assert body["connection_id"] == alias
            if tool == "execute_query_skill":
                assert body["skill_name"] == skill
            assert body["success"] is granted
            if granted:
                assert body["data"] == expected
                assert body["row_count"] == body["total_rows"] == len(expected)
                assert body["truncated"] is False
            else:
                assert body["error_code"] == "table_access_denied"
                assert {"data", "row_count", "total_rows"}.isdisjoint(body)
    finally:
        server.gateway_runtime.close()


@pytest.fixture
def review_server(bundle, tmp_path):
    main, connections, skills, save = bundle
    main["tools"] = {"table_summary": True}
    servers = []

    def build(sql, *, ddl="", read=None):
        with sqlite3.connect(tmp_path / "db.sqlite") as db:
            db.executescript("CREATE TABLE orders(n INTEGER); INSERT INTO orders VALUES(7);" + ddl)
        directory = tmp_path / "skills" / "review-probe"
        directory.mkdir(parents=True)
        (directory / "skill_def.md").write_text(
            "---\nname: review-probe\ntype: query\nsource: query.sql\nrisk: low\n"
            "description: Independent review probe\nparams: {}\n---\n")
        (directory / "query.sql").write_text(sql)
        connections["connections"]["demo"]["read"] = read or {
            "mode": "allowlist", "tables": ["orders"], "allow_union": True}
        skills["skills"] = {"enabled": True, "directory": str(directory.parent),
            "readiness": {"check_schema": True}, "audit": {"path": str(tmp_path / "audit.jsonl")}}
        server = create_server(load_config(save(use_skills=True)))
        servers.append(server)
        return server

    yield build
    for server in servers:
        server.gateway_runtime.close()


async def test_denied_report_and_independently_granted_summary(review_server):
    # Both reports count the same frozen rows, including NULLs. The summary
    # is already registered and granted before the caller makes either request.
    server = review_server(
        "SELECT a, b FROM approved_summary",
        ddl="""
            CREATE TABLE returns(n);
            INSERT INTO orders VALUES (NULL);
            INSERT INTO returns VALUES (8), (8), (NULL);
            CREATE VIEW sales_report AS WITH detail AS (SELECT n FROM orders) SELECT n FROM detail;
            CREATE VIEW returns_report AS WITH detail AS (SELECT n FROM returns) SELECT n FROM detail;
            CREATE VIEW approved_summary AS
                SELECT (SELECT COUNT(*) FROM orders) AS a, (SELECT COUNT(*) FROM returns) AS b;
        """,
        read={"mode": "allowlist", "tables": ["sales_report", "returns_report", "approved_summary"]},
    )
    async with Client(server) as client:
        original = await client.call_tool("query", {
            "connection_id": "demo",
            "sql": "SELECT (SELECT COUNT(*) FROM sales_report) AS a, (SELECT COUNT(*) FROM returns_report) AS b",
        })
        refusal = original.structured_content
        assert refusal["error_code"] == "view_scope_unresolved"
        assert {"data", "row_count", "total_rows"}.isdisjoint(refusal)
        summary = await client.call_tool("execute_query_skill", {
            "connection_id": "demo", "skill_name": "review-probe", "params": {},
        })
        body = summary.structured_content
        assert body["success"] and body["connection_id"] == "demo"
        assert body["data"] == [{"a": 2, "b": 3}]
        assert body["truncated"] is False


@pytest.mark.parametrize("mode", ["auto", "legacy"])
@pytest.mark.parametrize("body", [
    "SELECT n FROM (SELECT n FROM orders) AS chosen",
    "SELECT n FROM (WITH chosen AS (SELECT n FROM orders) SELECT n FROM chosen)",
    "SELECT n FROM orders JOIN (SELECT 1 AS marker) AS chosen ON marker=1",
])
async def test_derived_view_and_skill_are_readable_but_raw_subset_stays_explicit(review_server, mode, body):
    server = review_server("SELECT n FROM main.approved",
        ddl=f"CREATE VIEW approved AS {body}; CREATE VIEW nested AS SELECT n FROM approved;",
        read={"mode": "allowlist", "tables": ["approved", "nested"], "allow_union": True})
    async with Client(server, mode=mode) as client:
        for source in ("approved", "nested"):
            result = await client.call_tool("query", {"sql": f"SELECT n FROM {source}"})
            assert result.structured_content["data"] == [{"n": 7}]
        listed = await client.call_tool("list_skills", {"detail_level": "full"})
        assert listed.structured_content["skills"][0]["executable"]
        executed = await client.call_tool("execute_query_skill", {"skill_name": "review-probe", "params": {}})
        assert executed.structured_content["data"] == [{"n": 7}]
        denied = await client.call_tool("query", {"sql": body})
        assert denied.structured_content["error_code"] == "relation_group_unsupported"
        denied = await client.call_tool("query", {"sql": "SELECT n FROM orders"})
        assert denied.structured_content["error_code"] == "table_access_denied"


@pytest.mark.parametrize("mode", ["auto", "legacy"])
@pytest.mark.parametrize("grant", ["orders", "main.orders"])
async def test_default_schema_identity_shared_by_raw_skill_and_metadata(review_server, mode, grant):
    server = review_server("SELECT n FROM main.orders", read={"mode": "allowlist", "tables": [grant]})
    async with Client(server, mode=mode) as client:
        for sql in ("SELECT n FROM orders", "SELECT n FROM main.orders"):
            result = await client.call_tool("query", {"sql": sql})
            assert result.structured_content["data"] == [{"n": 7}]
        listing = await client.call_tool("list_skills", {"detail_level": "full"})
        detail = await client.call_tool("get_skill_detail", {"skill_name": "review-probe"})
        for state in (listing.structured_content["skills"][0], detail.structured_content["skill"]):
            assert state["executable"] and state["schema_ready"]
        executed = await client.call_tool("execute_query_skill", {"skill_name": "review-probe", "params": {}})
        assert executed.structured_content["data"] == [{"n": 7}]
        listed = await client.call_tool("list_tables", {})
        assert [row["table_name"] for row in listed.structured_content["tables"]] == ["orders"]


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_all_is_bound_to_default_schema_even_with_temp_shadow(review_server, mode):
    server = review_server("SELECT n FROM main.orders", read={"mode": "all"})
    adapter = server.gateway_runtime.registry.get_adapter("demo")
    adapter.connect()
    with adapter._engine.begin() as db:
        db.exec_driver_sql("CREATE TEMP TABLE orders(n)")
        db.exec_driver_sql("INSERT INTO temp.orders VALUES(99)")
        db.exec_driver_sql("ATTACH ':memory:' AS aux")
        db.exec_driver_sql("CREATE TABLE aux.orders(n)")
        db.exec_driver_sql("INSERT INTO aux.orders VALUES(123)")
    async with Client(server, mode=mode) as client:
        allowed = await client.call_tool("query", {"sql": "SELECT n FROM main.orders"})
        assert allowed.structured_content["data"] == [{"n": 7}]
        for sql in ("SELECT n FROM temp.orders", "SELECT n FROM aux.orders", "SELECT n FROM orders"):
            denied = await client.call_tool("query", {"sql": sql})
            assert denied.structured_content["error_code"] == "table_access_denied"


@pytest.mark.parametrize("suffix", ["FOR UPDATE", "FOR UPDATE NOWAIT", "FOR UPDATE SKIP LOCKED", "FOR SHARE", "LOCK IN SHARE MODE"])
def test_executing_locking_reads_denied_but_nonexecuting_plans_retained(suffix):
    context = DialectContext("mysql", default_schema="business")
    adapter = SimpleNamespace(analysis_context=context, resolve_analysis_context=lambda: context, cte_case_sensitive=False)
    policy = ConnectionPolicy(allowed_tables=frozenset({"orders"}), case_sensitive_tables=True)
    sql = "SELECT n FROM orders " + suffix
    assert _validate_sql_query_policy(None, sql, policy, adapter=adapter).error_code == "locking_read_denied"
    assert _validate_sql_query_policy(None, "EXPLAIN " + sql, policy, adapter=adapter).allowed
    assert _validate_sql_query_policy(None, "EXPLAIN ANALYZE " + sql, policy, adapter=adapter).error_code == "executing_explain_denied"


@pytest.mark.parametrize("sql", ["SELECT n INTO @x FROM orders", "SELECT n FROM orders INTO @x", "SELECT @x := 1"])
def test_session_assignment_is_not_mislabeled_as_file_output(sql):
    context = DialectContext("mysql", default_schema="business")
    adapter = SimpleNamespace(analysis_context=context, resolve_analysis_context=lambda: context, cte_case_sensitive=False)
    decision = _validate_sql_query_policy(None, sql, ConnectionPolicy(allowed_tables=frozenset({"orders"})), adapter=adapter)
    assert decision.error_code == "session_assignment_denied"


@pytest.mark.parametrize("command", ["DO 1", "HANDLER orders OPEN"])
def test_recognized_nonreading_commands_have_no_parse_failure_hint(command):
    policy = ConnectionPolicy(allowed_tables=frozenset({"*"}), read_mode="all", case_sensitive_tables=True)
    assert _validate_sql_query_policy(None, command, policy).error_code == "read_only_required"


def test_mysql_database_display_uses_bound_schema_without_trusted_query(monkeypatch):
    adapter = MySQLAdapter.__new__(MySQLAdapter)
    adapter._db_name = "business"
    monkeypatch.setattr(adapter, "execute", lambda *a, **kw: pytest.fail("display name caused trusted execution"))
    assert adapter.get_database_name() == "business"


@pytest.mark.parametrize("name", ["with", "window", "offset", "unıon", "offſet", "wındow", "pragma_locKing_mode"])
def test_relation_role_fix_retains_keyword_and_unicode_business_names(name):
    analysis = analyze_sql(f"SELECT n FROM {name}", DialectContext("sqlite"))
    assert analysis.complete
    assert analysis.relations == (RelationReference(name),)


@pytest.mark.parametrize("mode", ["auto", "legacy"])
@pytest.mark.parametrize("source", ["json_each", "main.json_each", "MAIN.JSON_EACH", "json_tree"])
async def test_json_builtin_has_no_physical_grant_but_checks_argument_dependencies(review_server, mode, source):
    sql = f"SELECT SUM(value) AS n FROM {source}((SELECT '[7,8]' FROM orders)) WHERE type='integer'"
    server = review_server(sql, ddl="CREATE TABLE hidden(n); INSERT INTO hidden VALUES(99);")
    async with Client(server, mode=mode) as client:
        for name in ("query", "execute_query_skill"):
            result = await client.call_tool(name, {"sql": sql} if name == "query" else {"skill_name": "review-probe", "params": {}})
            assert result.structured_content["data"] == [{"n": 15}]
        listed = await client.call_tool("list_skills", {"detail_level": "full"})
        assert listed.structured_content["skills"][0]["executable"]
        denied = await client.call_tool("query", {"sql": sql.replace("FROM orders", "FROM hidden")})
        assert denied.structured_content["error_code"] == "table_access_denied"


@pytest.mark.parametrize("mode", ["auto", "legacy"])
@pytest.mark.parametrize("name", ["json_each", "json_tree"])
async def test_json_view_and_count_remain_guarded(review_server, mode, name):
    server = review_server("SELECT COUNT(*) AS n FROM approved",
        ddl=f"CREATE VIEW approved AS SELECT value FROM {name}('[7,8]') WHERE type='integer';",
        read={"mode": "allowlist", "tables": ["approved"]})
    async with Client(server, mode=mode) as client:
        for sql in ("SELECT COUNT(*) AS n FROM approved", f"SELECT COUNT(*) AS n FROM {name}('[7,8]') WHERE type='integer'"):
            result = await client.call_tool("query", {"sql": sql})
            assert result.structured_content["data"] == [{"n": 2}]
        result = await client.call_tool("describe_table", {"table_name": "approved"})
        assert result.structured_content["row_count"] == 2


@pytest.mark.parametrize("mode", ["auto", "legacy"])
@pytest.mark.parametrize("name", ["sqlite_schema", "sqlite_master"])
@pytest.mark.parametrize("read_mode", ["all", "allowlist"])
async def test_catalog_count_and_projection_share_authorized_identity(review_server, mode, name, read_mode):
    read = {"mode": read_mode}
    if read_mode == "allowlist":
        read["tables"] = [name]
    server = review_server(f"SELECT COUNT(*) AS n FROM {name}", read=read)
    async with Client(server, mode=mode) as client:
        for expression in ("COUNT(*)", "COUNT(name)"):
            result = await client.call_tool("query", {"sql": f"SELECT {expression} AS n FROM {name}"})
            assert result.structured_content["data"] == [{"n": 1}]
        result = await client.call_tool("query", {"sql": f"SELECT name FROM main.{name}"})
        assert result.structured_content["data"] == [{"name": "orders"}]


def test_mysql_json_table_keeps_its_real_argument_dependency():
    context = DialectContext("mysql", default_schema="business")
    adapter = SimpleNamespace(analysis_context=context, resolve_analysis_context=lambda: context, cte_case_sensitive=False)
    policy = ConnectionPolicy(allowed_tables=frozenset({"orders"}), case_sensitive_tables=True)
    sql = "SELECT jt.n FROM orders, JSON_TABLE('[1,2]', '$[*]' COLUMNS(n INT PATH '$')) AS jt"
    assert _validate_sql_query_policy(None, sql, policy, adapter=adapter).allowed
    assert _validate_sql_query_policy(None, sql.replace("FROM orders,", "FROM hidden,"), policy, adapter=adapter).error_code == "table_access_denied"


@pytest.mark.parametrize("sql", ["SELECT ?", "SELECT ?1", "WITH chosen AS (SELECT ?15 AS n) SELECT n FROM chosen"])
def test_positional_parameters_get_an_actionable_binding_error(sql):
    decision = _validate_sql_query_policy(None, sql, ConnectionPolicy(read_mode="all", allowed_tables=frozenset({"*"})))
    assert decision.error_code == "parameter_binding_unsupported"
    assert "named parameters" in decision.hint


@pytest.mark.parametrize("sql", ["SELECT '?' AS n", "SELECT :value AS n", "SELECT 'INTO @x FOR UPDATE' AS n"])
def test_diagnostic_tokens_do_not_change_literals_or_named_bindings(sql):
    assert _validate_sql_query_policy(None, sql, ConnectionPolicy(read_mode="all", allowed_tables=frozenset({"*"}))).allowed


@pytest.mark.parametrize("read_mode", ["all", "allowlist"])
def test_mysql_bound_scope_refuses_other_schemas_without_connecting(read_mode):
    context = DialectContext("mysql", default_schema="business")
    def unexpected():
        pytest.fail("A definite scope refusal opened a session")
    adapter = SimpleNamespace(analysis_context=context, resolve_analysis_context=unexpected, cte_case_sensitive=None)
    policy = ConnectionPolicy(allowed_tables=frozenset({"*"} if read_mode == "all" else {"orders"}),
        read_mode=read_mode, case_sensitive_tables=True, default_schema="business")
    assert _validate_sql_query_policy(None, "SELECT n FROM other.orders", policy, adapter=adapter).error_code == "table_access_denied"


@pytest.mark.parametrize("mode", ["auto", "legacy"])
@pytest.mark.parametrize("sql,expected", [
    ("WITH chosen AS (SELECT value FROM json_each('[7,8]')) SELECT COUNT(*) AS n FROM chosen", 2),
    ("SELECT SUM(value) AS n FROM orders,json_each(json_array(orders.n,8))", 15),
    ("SELECT COUNT(*) AS n FROM orders WHERE 7 IN (SELECT value FROM json_each('[7,8]'))", 1),
])
async def test_json_cte_correlated_and_membership_roles(review_server, mode, sql, expected):
    server = review_server(sql)
    async with Client(server, mode=mode) as client:
        result = await client.call_tool("query", {"sql": sql})
        assert result.structured_content["data"] == [{"n": expected}]


@pytest.mark.parametrize("mode", ["auto", "legacy"])
@pytest.mark.parametrize("catalog", ["sqlite_schema", "sqlite_master"])
@pytest.mark.parametrize("filtered", [True, False], ids=["filtered", "unfiltered"])
async def test_catalog_aliases_in_view_preserve_view_only_permission(review_server, mode, catalog, filtered):
    predicate = " WHERE type='table'" if filtered else ""
    names = ["orders"] if filtered else ["approved", "orders"]
    server = review_server("SELECT COUNT(*) AS n FROM approved",
        ddl=f"CREATE VIEW approved AS SELECT name FROM main.{catalog}{predicate};",
        read={"mode": "allowlist", "tables": ["approved"]})
    async with Client(server, mode=mode) as client:
        result = await client.call_tool("query", {"sql": "SELECT name FROM approved ORDER BY name"})
        assert result.structured_content["data"] == [{"name": name} for name in names]
        for aggregate in ("COUNT(*)", "COUNT(1)", "SUM(1)"):
            result = await client.call_tool("query", {"sql": f"SELECT {aggregate} AS n FROM approved"})
            assert result.structured_content.get("data") == [{"n": len(names)}], result.structured_content
        skill = await client.call_tool("execute_query_skill", {"skill_name": "review-probe", "params": {}})
        assert skill.structured_content.get("data") == [{"n": len(names)}], skill.structured_content
        for sql in (
            f"SELECT name FROM {catalog}",
            f"SELECT COUNT(*) FROM main.{catalog}",
            "SELECT approved.name FROM approved CROSS JOIN main.sqlite_master",
        ):
            result = await client.call_tool("query", {"sql": sql})
            assert result.structured_content["error_code"] == "table_access_denied"


@pytest.mark.parametrize("schema,catalog", [
    ("temp", "sqlite_schema"),
    ("temp", "sqlite_master"),
    ("temp", "sqlite_temp_schema"),
    ("temp", "sqlite_temp_master"),
    ("aux", "sqlite_schema"),
    ("aux", "sqlite_master"),
])
async def test_nonprimary_catalog_view_counts_and_preserves_schema_scope(review_server, schema, catalog):
    view = f"{schema}.approved"
    server = review_server(f"SELECT name FROM {view}",
        read={"mode": "allowlist", "tables": [view]})
    adapter = server.gateway_runtime.registry.get_adapter("demo")
    adapter.connect()
    with adapter._engine.begin() as db:
        db.exec_driver_sql("ATTACH ':memory:' AS aux")
        db.exec_driver_sql("CREATE TABLE aux.aux_marker(n)")
        db.exec_driver_sql("CREATE TEMP TABLE temp_marker(n)")
        db.exec_driver_sql(f"CREATE VIEW {view} AS SELECT name FROM {schema}.{catalog}")
        expected = [{"name": name} for name, in db.exec_driver_sql(f"SELECT name FROM {view} ORDER BY name")]
    assert expected == [{"name": "approved"}, {"name": f"{schema}_marker"}]

    async with Client(server) as client:
        result = await client.call_tool("query", {"sql": f"SELECT name FROM {view} ORDER BY name"})
        assert result.structured_content["data"] == expected
        for aggregate in ("COUNT(*)", "COUNT(1)", "SUM(1)"):
            result = await client.call_tool("query", {"sql": f"SELECT {aggregate} AS n FROM {view}"})
            assert result.structured_content.get("data") == [{"n": 2}], result.structured_content
        for sql in (
            f"SELECT COUNT(*) FROM {schema}.{catalog}",
            f"SELECT COUNT(*) FROM {view} CROSS JOIN main.sqlite_schema",
        ):
            result = await client.call_tool("query", {"sql": sql})
            assert result.structured_content["error_code"] == "table_access_denied"


@pytest.mark.parametrize("schema", ["main", "temp", "aux"])
def test_catalog_count_proof_only_matches_the_dependency_schema(schema):
    context = DialectContext("sqlite", default_schema="main")
    policy = ConnectionPolicy(allowed_tables=frozenset({f"{schema}.approved"}))
    analysis = analyze_sql(f"SELECT COUNT(*) FROM {schema}.approved", context)
    targets = frozenset(RelationReference("sqlite_schema", name) for name in ("main", "temp", "aux"))
    with sqlite3.connect(":memory:") as db:
        db.executescript(
            "CREATE TABLE main.orders(n);"
            "CREATE TEMP TABLE temp_orders(n);"
            "ATTACH ':memory:' AS aux;"
            "CREATE TABLE aux.aux_orders(n);"
            f"CREATE VIEW {schema}.approved AS SELECT name FROM {schema}.sqlite_master;"
        )
        guard = build_read_guard(db, policy, context, analysis, count_reads=targets)
        assert guard.authorize(sqlite3.SQLITE_READ, "sqlite_schema", "", schema, None) == sqlite3.SQLITE_OK
        for target in targets:
            if target.schema != schema:
                assert guard.authorize(sqlite3.SQLITE_READ, target.name, "", target.schema, None) == sqlite3.SQLITE_DENY
        assert guard.authorize(sqlite3.SQLITE_READ, "sqlite_master", "name", schema, None) == sqlite3.SQLITE_DENY


async def assert_count_results(client, adapter, policy, queries):
    for sql, rows in queries.items():
        with adapter._engine.connect() as db:
            native = db.exec_driver_sql(sql)
            expected = [dict(row) for row in native.mappings()]
        assert [tuple(row.values()) for row in expected] == rows
        result = await client.call_tool("query", {"sql": sql})
        assert result.structured_content.get("data") == expected, (sql, result.structured_content)
        assert adapter.execute_read(sql, policy=policy) == rows


async def assert_count_denied(client, adapter, policy, sql, codes=("table_access_denied",)):
    result = await client.call_tool("query", {"sql": sql})
    code = result.structured_content.get("error_code")
    assert code in codes, (sql, result.structured_content)
    with pytest.raises(DatabaseQueryError) as exc:
        adapter.execute_read(sql, policy=policy)
    assert exc.value.error_code == code


@pytest.mark.parametrize("mode", ["auto", "legacy"])
@pytest.mark.parametrize("unrelated_ddl", [
    pytest.param("CREATE TABLE other.distinct_name(n)", id="distinct-table"),
    pytest.param("CREATE TABLE other.q(n)", id="table-named-like-cte"),
    pytest.param("CREATE VIEW other.q AS SELECT n FROM marker", id="view-named-like-cte"),
    pytest.param("CREATE TRIGGER other.q AFTER INSERT ON marker BEGIN SELECT 1; END", id="trigger-named-like-cte"),
])
async def test_authorized_catalog_views_count_rows_across_schemas(review_server, mode, unrelated_ddl):
    left, right, same_schema = "main.primary_report", "aux.secondary_report", "main.second_report"
    server = review_server(
        "SELECT 1", read={"mode": "allowlist", "tables": [left, right, same_schema]},
    )
    adapter = server.gateway_runtime.registry.get_adapter("demo")
    policy = server.gateway_runtime.registry.get_config("demo").policy
    adapter.connect()
    scalar = f"SELECT (SELECT COUNT(*) FROM {left}) AS a, (SELECT COUNT(*) FROM {right}) AS b"
    joined = f"SELECT COUNT(*) AS n FROM {left} CROSS JOIN {right}"
    queries = {
        scalar: [(3, 2)],
        joined: [(6,)],
        f"WITH q AS ({scalar}) SELECT a, b FROM q": [(3, 2)],
        f"WITH q AS ({joined}) SELECT n FROM q": [(6,)],
        f"WITH q AS MATERIALIZED ({joined}) SELECT n FROM q": [(6,)],
        f"SELECT (SELECT COUNT(name) FROM {left}) AS a, (SELECT COUNT(name) FROM {right}) AS b": [(3, 2)],
        f"SELECT COUNT(*) AS n FROM {left} CROSS JOIN {same_schema}": [(9,)],
    }
    with adapter._engine.begin() as db:
        db.exec_driver_sql("ATTACH ':memory:' AS aux")
        db.exec_driver_sql("ATTACH ':memory:' AS other")
        db.exec_driver_sql("CREATE TABLE aux.marker(n)")
        db.exec_driver_sql("CREATE TABLE other.marker(n)")
        # These stored objects never participate in the query or its count.
        db.exec_driver_sql(unrelated_ddl)
        db.exec_driver_sql("CREATE VIEW other.ungranted AS SELECT name FROM other.sqlite_schema")
        for view, catalog in ((left, "main.sqlite_schema"), (right, "aux.sqlite_master"),
                              (same_schema, "main.sqlite_schema")):
            db.exec_driver_sql(f"CREATE VIEW {view} AS SELECT name FROM {catalog}")

    async with Client(server, mode=mode) as client:
        await assert_count_results(client, adapter, policy, queries)
        for sql in (
            "SELECT COUNT(*) FROM main.sqlite_schema",
            "WITH q AS (SELECT COUNT(*) AS n FROM aux.sqlite_schema) SELECT n FROM q",
            f"SELECT COUNT(*) FROM {left} CROSS JOIN {right} CROSS JOIN aux.sqlite_master",
            f"SELECT COUNT(*) FROM {left} CROSS JOIN {right} CROSS JOIN other.sqlite_schema",
            f"SELECT COUNT(*) FROM {left} CROSS JOIN {right} CROSS JOIN other.ungranted",
        ):
            await assert_count_denied(client, adapter, policy, sql)


@pytest.mark.parametrize("left,right,ungranted", [
    ("main.sqlite_schema", "aux.aux_report", "aux.sqlite_schema"),
    ("main.main_report", "aux.sqlite_schema", "main.sqlite_schema"),
])
async def test_cross_schema_count_with_direct_catalog_and_view_grants(review_server, left, right, ungranted):
    server = review_server("SELECT 1", read={"mode": "allowlist", "tables": [left, right]})
    adapter = server.gateway_runtime.registry.get_adapter("demo")
    policy = server.gateway_runtime.registry.get_config("demo").policy
    adapter.connect()
    with adapter._engine.begin() as db:
        db.exec_driver_sql("ATTACH ':memory:' AS aux")
        db.exec_driver_sql("CREATE VIEW main.main_report AS SELECT name FROM main.sqlite_schema")
        db.exec_driver_sql("CREATE VIEW aux.aux_report AS SELECT name FROM aux.sqlite_schema")

    # main has orders and a view. aux contains only its own view.
    queries = {
        f"SELECT (SELECT COUNT(*) FROM {left}) AS a, (SELECT COUNT(*) FROM {right}) AS b": [(2, 1)],
        f"SELECT COUNT(*) AS n FROM {left} CROSS JOIN {right}": [(2,)],
        f"SELECT (SELECT COUNT(name) FROM {left}) AS a, (SELECT COUNT(name) FROM {right}) AS b": [(2, 1)],
    }
    async with Client(server) as client:
        await assert_count_results(client, adapter, policy, queries)
        await assert_count_denied(client, adapter, policy, f"SELECT COUNT(*) FROM {ungranted}")


@pytest.mark.parametrize("empty_name", [False, True], ids=["ordinary", "real-empty-column"])
async def test_cross_schema_view_counts_over_same_named_tables(review_server, empty_name):
    left, right = "main.first_report", "aux.second_report"
    server = review_server("SELECT 1", read={"mode": "allowlist", "tables": [left, right]})
    adapter = server.gateway_runtime.registry.get_adapter("demo")
    policy = server.gateway_runtime.registry.get_config("demo").policy
    adapter.connect()
    with adapter._engine.begin() as db:
        db.exec_driver_sql("ATTACH ':memory:' AS aux")
        db.exec_driver_sql('CREATE TABLE aux.orders(n, "" TEXT)' if empty_name else "CREATE TABLE aux.orders(n)")
        db.exec_driver_sql("INSERT INTO main.orders(n) VALUES (NULL)")
        db.exec_driver_sql("INSERT INTO aux.orders(n) VALUES (8), (9), (NULL)")
        db.exec_driver_sql(f"CREATE VIEW {left} AS SELECT n FROM main.orders")
        db.exec_driver_sql(f"CREATE VIEW {right} AS SELECT n FROM aux.orders")

    counts = {
        f"SELECT (SELECT COUNT(*) FROM {left}) AS a, (SELECT COUNT(*) FROM {right}) AS b": [(2, 3)],
        f"SELECT COUNT(*) AS n FROM {left} CROSS JOIN {right}": [(6,)],
    }
    named = f"SELECT (SELECT COUNT(n) FROM {left}) AS a, (SELECT COUNT(n) FROM {right}) AS b"
    async with Client(server) as client:
        await assert_count_results(client, adapter, policy, {named: [(1, 2)]})
        if empty_name:
            # A real empty column makes the supplemental READ ambiguous.
            for sql, rows in counts.items():
                with adapter._engine.connect() as db:
                    assert db.exec_driver_sql(sql).fetchall() == rows
                await assert_count_denied(client, adapter, policy, sql, ("view_scope_unresolved", "table_access_denied"))
        else:
            await assert_count_results(client, adapter, policy, counts)
        await assert_count_denied(client, adapter, policy, "SELECT COUNT(*) FROM aux.orders")


@pytest.mark.parametrize(("left_type", "right_type", "direct"), [
    pytest.param("fts", "fts", None, id="two-fts-views"),
    pytest.param("fts", "fts", "main", id="main-fts-direct"),
    pytest.param("fts", "fts", "aux", id="aux-fts-direct"),
    pytest.param("fts", "table", None, id="fts-and-ordinary-views"),
    pytest.param("table", "fts", None, id="ordinary-and-fts-views"),
    pytest.param("fts", "table", "aux", id="fts-view-and-ordinary-direct"),
    pytest.param("table", "fts", "main", id="ordinary-direct-and-fts-view"),
])
async def test_cross_schema_reports_over_same_named_fts_roots(review_server, left_type, right_type, direct):
    left = "main.documents" if direct == "main" else "main.left_report"
    right = "aux.documents" if direct == "aux" else "aux.right_report"

    def pair(aggregate):
        return f"SELECT (SELECT {aggregate} FROM {left}) AS a, (SELECT {aggregate} FROM {right}) AS b"

    count = pair("COUNT(*)")
    server = review_server(count, read={"mode": "allowlist", "tables": [left, right]})
    adapter = server.gateway_runtime.registry.get_adapter("demo")
    policy = server.gateway_runtime.registry.get_config("demo").policy
    assert adapter.connect()
    with adapter._engine.begin() as db:
        db.exec_driver_sql("ATTACH ':memory:' AS aux")
        for schema, kind, view, values in (
            ("main", left_type, "left_report", [("aa",), (None,)]),
            ("aux", right_type, "right_report", [("bb",), ("cc",), (None,)]),
        ):
            root = f"{schema}.documents"
            definition = f"CREATE VIRTUAL TABLE {root} USING fts5(n)" if kind == "fts" else f"CREATE TABLE {root}(n)"
            db.exec_driver_sql(definition)
            db.exec_driver_sql(f"INSERT INTO {root}(n) VALUES (?)", values)
            db.exec_driver_sql(f"CREATE VIEW {schema}.{view} AS SELECT n FROM {root}")
    exists = f"SELECT EXISTS(SELECT 1 FROM {left}) AS a, EXISTS(SELECT 1 FROM {right}) AS b"
    queries = {
        count: [(2, 3)],
        f"WITH report AS ({count}) SELECT a, b FROM report": [(2, 3)],
        f"WITH q AS (SELECT COUNT(*) AS n FROM {left}) SELECT n AS a, (SELECT COUNT(*) FROM {right}) AS b FROM q": [(2, 3)],
        f"WITH q AS (SELECT COUNT(*) AS n FROM {left}), r AS (SELECT COUNT(*) AS n FROM {right}) "
        "SELECT q.n AS a, r.n AS b FROM q CROSS JOIN r": [(2, 3)],
        pair("COUNT(1)"): [(2, 3)],
        pair("SUM(1)"): [(2, 3)],
        pair("COUNT(n)"): [(1, 2)],
        f"SELECT COUNT(*) AS n FROM {left} CROSS JOIN {right}": [(6,)],
        exists: [(1, 1)],
    }
    async with Client(server) as client:
        await assert_count_results(client, adapter, policy, queries)
        for schema, kind in (("main", left_type), ("aux", right_type)):
            if schema != direct:
                await assert_count_denied(client, adapter, policy, f"SELECT COUNT(*) FROM {schema}.documents")
            if kind == "fts":
                await assert_count_denied(client, adapter, policy, f"SELECT COUNT(*) FROM {schema}.documents_data")
        if direct is None and left_type == right_type == "fts":
            # In this disposable fixture change only the number of rows on one side.
            with adapter._engine.begin() as db:
                db.exec_driver_sql("DELETE FROM aux.documents")
            await assert_count_results(client, adapter, policy, {exists: [(1, 0)]})


@pytest.mark.parametrize(("source_position", "right_schema"), [
    pytest.param("outer", "aux", id="outer-view"),
    pytest.param("intermediate", "aux", id="intermediate-view"),
    pytest.param("cte", "aux", id="local-cte-cross-schema"),
    pytest.param("cte", "main", id="local-cte-single-schema"),
])
@pytest.mark.parametrize("same_source", [True, False], ids=["same-source", "distinct-sources"])
async def test_reports_preserve_ambiguous_source_boundary(review_server, source_position, right_schema, same_source):
    left_name = "report" if source_position == "outer" and same_source else "left_report"
    right_name = "report" if source_position == "outer" and same_source else "right_report"
    left, right = f"main.{left_name}", f"{right_schema}.{right_name}"
    server = review_server("SELECT 1", read={"mode": "allowlist", "tables": [left, right]})
    adapter = server.gateway_runtime.registry.get_adapter("demo")
    policy = server.gateway_runtime.registry.get_config("demo").policy
    assert adapter.connect()
    with adapter._engine.begin() as db:
        if right_schema == "aux":
            db.exec_driver_sql("ATTACH ':memory:' AS aux")
        for side, schema, outer, values in (
            ("left", "main", left, [("aa",), (None,)]),
            ("right", right_schema, right, [("bb",), ("cc",), (None,)]),
        ):
            root = f"{schema}.{side}_docs"
            detail = "detail" if same_source else f"{side}_detail"
            db.exec_driver_sql(f"CREATE TABLE {root}(n)")
            db.exec_driver_sql(f"INSERT INTO {root}(n) VALUES (?)", values)
            body = f"SELECT n FROM {root}"
            if source_position == "intermediate":
                db.exec_driver_sql(f"CREATE VIEW {schema}.{detail} AS {body}")
                body = f"SELECT n FROM {schema}.{detail}"
            elif source_position == "cte":
                body = f"WITH {detail} AS ({body}) SELECT n FROM {detail}"
            db.exec_driver_sql(f"CREATE VIEW {outer} AS {body}")

    queries = {
        f"SELECT (SELECT COUNT(*) FROM {left}) AS a, (SELECT COUNT(*) FROM {right}) AS b": [(2, 3)],
        f"SELECT (SELECT MIN(n) FROM {left}) AS a, (SELECT MIN(n) FROM {right}) AS b": [("aa", "bb")],
    }
    async with Client(server) as client:
        await assert_count_results(client, adapter, policy, {
            f"SELECT COUNT(*) AS n FROM {left}": [(2,)],
            f"SELECT COUNT(*) AS n FROM {right}": [(3,)],
        })
        if same_source:
            for sql, rows in queries.items():
                with adapter._engine.connect() as db:
                    assert db.exec_driver_sql(sql).fetchall() == rows
                await assert_count_denied(client, adapter, policy, sql, ("view_scope_unresolved",))
        else:
            await assert_count_results(client, adapter, policy, queries)


@pytest.mark.skipif(sqlite3.sqlite_version_info < (3, 53, 1), reason="requires the supported SQLite runtime")
@pytest.mark.parametrize(("grants", "query"), [
    pytest.param(["main.primary_report", "aux.secondary_report"],
                 "WITH q AS (SELECT COUNT(*) AS n FROM main.primary_report), "
                 "r AS (SELECT COUNT(*) AS n FROM aux.secondary_report) "
                 "SELECT q.n AS a, r.n AS b FROM q CROSS JOIN r", id="separate-ctes"),
    pytest.param(["temp.combined_report"], "SELECT a, b FROM temp.combined_report", id="outer-temp-view"),
    pytest.param(["main.orders", "aux.secondary_report"],
                 "SELECT (SELECT COUNT(*) FROM main.orders) AS a, "
                 "(SELECT COUNT(*) FROM aux.secondary_report) AS b", id="direct-and-view"),
])
async def test_supported_sqlite_cross_schema_report_counts(review_server, grants, query):
    server = review_server(query, read={"mode": "allowlist", "tables": grants})
    adapter = server.gateway_runtime.registry.get_adapter("demo")
    policy = server.gateway_runtime.registry.get_config("demo").policy
    assert adapter.connect()
    with adapter._engine.begin() as db:
        db.exec_driver_sql("ATTACH ':memory:' AS aux")
        db.exec_driver_sql("INSERT INTO main.orders VALUES (NULL)")
        db.exec_driver_sql("CREATE TABLE aux.orders(n)")
        db.exec_driver_sql("INSERT INTO aux.orders VALUES (8), (9), (NULL)")
        db.exec_driver_sql("CREATE VIEW main.primary_report AS SELECT n FROM main.orders")
        db.exec_driver_sql("CREATE VIEW aux.secondary_report AS SELECT n FROM aux.orders")
        db.exec_driver_sql("CREATE TEMP VIEW combined_report AS "
                           "SELECT (SELECT COUNT(*) FROM main.primary_report) AS a, "
                           "(SELECT COUNT(*) FROM aux.secondary_report) AS b")

    async with Client(server) as client:
        await assert_count_results(client, adapter, policy, {query: [(2, 3)]})
        await assert_count_denied(client, adapter, policy, "SELECT COUNT(*) FROM aux.orders")


def test_unscoped_catalog_count_requires_proof_of_every_view_dependency():
    context = DialectContext("sqlite", default_schema="main")
    policy = ConnectionPolicy(allowed_tables=frozenset({"main.approved", "aux.approved_aux"}))
    analysis = analyze_sql("SELECT COUNT(*) FROM main.approved CROSS JOIN aux.approved_aux", context)
    primary = RelationReference("sqlite_schema", "main")
    attached = RelationReference("sqlite_schema", "aux")
    with sqlite3.connect(":memory:") as db:
        db.executescript(
            "ATTACH ':memory:' AS aux;"
            "CREATE VIEW main.approved AS SELECT name FROM main.sqlite_schema;"
            "CREATE VIEW aux.approved_aux AS SELECT name FROM aux.sqlite_schema;"
        )
        for proofs in (frozenset(), frozenset({primary})):
            guard = build_read_guard(db, policy, context, analysis, count_reads=proofs)
            assert guard.authorize(sqlite3.SQLITE_READ, "sqlite_schema", "", None, None) == sqlite3.SQLITE_DENY
            assert guard.pending_count_reads == {primary, attached} - proofs
        guard = build_read_guard(db, policy, context, analysis, count_reads=frozenset({primary, attached}))
        assert guard.authorize(sqlite3.SQLITE_READ, "sqlite_schema", "", None, None) == sqlite3.SQLITE_OK
        assert guard.authorize(sqlite3.SQLITE_READ, "sqlite_schema", "", "aux", None) == sqlite3.SQLITE_OK
        assert guard.authorize(sqlite3.SQLITE_READ, "sqlite_schema", "", "other", None) == sqlite3.SQLITE_DENY
        assert guard.authorize(sqlite3.SQLITE_READ, "sqlite_schema", "name", None, None) == sqlite3.SQLITE_DENY


def test_query_cte_count_matches_only_catalogs_read_by_that_cte():
    context = DialectContext("sqlite", default_schema="main")
    policy = ConnectionPolicy(allowed_tables=frozenset({"main.left_report", "aux.right_report"}))
    analysis = analyze_sql(
        "WITH q AS (SELECT COUNT(*) AS n FROM main.left_report) "
        "SELECT n, (SELECT COUNT(*) FROM aux.right_report) AS other FROM q", context,
    )
    with sqlite3.connect(":memory:") as db:
        db.executescript(
            "ATTACH ':memory:' AS aux;"
            "CREATE TABLE aux.q(n);"
            "CREATE VIEW main.left_report AS SELECT name FROM main.sqlite_schema;"
            "CREATE VIEW aux.right_report AS SELECT name FROM aux.sqlite_schema;"
        )
        proofs = frozenset(RelationReference("sqlite_schema", schema) for schema in ("main", "aux"))
        guard = build_read_guard(db, policy, context, analysis, count_reads=proofs)
        assert guard.authorize(sqlite3.SQLITE_READ, "sqlite_schema", "", "main", "q") == sqlite3.SQLITE_OK
        assert guard.authorize(sqlite3.SQLITE_READ, "sqlite_schema", "", "aux", "q") == sqlite3.SQLITE_DENY
        assert guard.authorize(sqlite3.SQLITE_READ, "sqlite_schema", "", None, "q") == sqlite3.SQLITE_DENY
