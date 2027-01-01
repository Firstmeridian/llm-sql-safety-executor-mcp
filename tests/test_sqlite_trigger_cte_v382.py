"""Trigger-local CTE counts preserve native plans and independent grants."""
import json
import sqlite3

from fastmcp import Client
import pytest

from sql_safety_executor import create_server, load_config
from sql_safety_executor.core.analysis import analyze_sql
from sql_safety_executor.database.authorizer import SQLiteReadGuard, build_read_guard
from sql_safety_executor.database.errors import DatabaseQueryError
from sql_safety_executor.database.models import ConnectionPolicy
from sql_safety_executor.database.relations import RelationReference
from sql_safety_executor.database.semantics import DialectContext
from tests.test_v38_config import bundle as bundle


BASE = ('CREATE TABLE orders(n); INSERT INTO orders VALUES(7); CREATE TABLE audit_log(n);'
        'CREATE TABLE hidden(n); INSERT INTO hidden VALUES(17);'
        'CREATE VIEW normal_view AS SELECT n FROM hidden;')


def count_cte(body='SELECT 7', hint='MATERIALIZED', name='chosen'):
    return f'WITH {name}(n) AS {hint} ({body}) SELECT COUNT(*) FROM {name}'


def trigger(body, when='', name='log_orders', event='INSERT'):
    return f'CREATE TRIGGER {name} AFTER {event} ON orders {when} BEGIN {body}; END;'


def without_virtual_table_addresses(rows):
    # VOpen's P4 can include an address specific to this SQLite preparation.
    return [(*row[:5], "vtab", *row[6:]) if row[1] == "VOpen" else row for row in rows]


POSITIVE = [
    *[(f'{hint or "implicit"}_{body}', 'INSERT INTO orders VALUES(99)',
       trigger(f'INSERT INTO audit_log SELECT ({count_cte(body,hint)})'))
      for hint in ['MATERIALIZED','','NOT MATERIALIZED']
      for body in ['SELECT 7','SELECT n FROM orders','SELECT n FROM normal_view']],
    ('nested', 'INSERT INTO orders VALUES(99)', trigger(f'INSERT INTO audit_log SELECT ({count_cte("WITH inner_choice(n) AS MATERIALIZED (SELECT 7) SELECT n FROM inner_choice")})')),
    ('recursive', 'INSERT INTO orders VALUES(99)', trigger('INSERT INTO audit_log SELECT (WITH RECURSIVE chosen(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM chosen WHERE n<3) SELECT COUNT(*) FROM chosen)')),
    ('when', 'INSERT INTO orders VALUES(99)', trigger('INSERT INTO audit_log VALUES(NEW.n)', f'WHEN ({count_cte()})>0')),
    ('select_only', 'INSERT INTO orders VALUES(99)', trigger(f'SELECT ({count_cte()})')),
    ('same_name_fragments', 'INSERT INTO orders VALUES(99)', trigger(f'INSERT INTO audit_log SELECT ({count_cte()}); INSERT INTO audit_log SELECT ({count_cte("SELECT n FROM orders")})')),
    ('same_name_scopes', 'INSERT INTO orders VALUES(99)', trigger('INSERT INTO audit_log SELECT (WITH chosen(n) AS (SELECT 7) SELECT (WITH chosen(n) AS MATERIALIZED (SELECT 13) SELECT COUNT(*) FROM chosen))')),
    ('nested_trigger', 'INSERT INTO orders VALUES(99)', trigger('INSERT INTO audit_log VALUES(NEW.n)')+'CREATE TRIGGER log_audit AFTER INSERT ON audit_log BEGIN SELECT ('+count_cte()+'); END;'),
    ('update_old_new', 'UPDATE orders SET n=99', trigger(f'INSERT INTO audit_log SELECT ({count_cte("SELECT OLD.n+NEW.n")})',event='UPDATE')),
    ('delete_old', 'DELETE FROM orders', trigger(f'SELECT ({count_cte("SELECT OLD.n")})',event='DELETE')),
    ('quoted_unicode', 'INSERT INTO orders VALUES(99)', trigger(f'SELECT ({count_cte(name=chr(34)+" f K "+chr(34))})',name='" log.K "')),
    ('two_trigger_same_label', 'INSERT INTO orders VALUES(99)', trigger(f'SELECT ({count_cte()})')+trigger(f'SELECT ({count_cte("SELECT n FROM orders")})',name='another_log')),
    ('two_trigger_nested_label', 'INSERT INTO orders VALUES(99)', trigger(f'SELECT ({count_cte("WITH seed(n) AS (SELECT 7) SELECT n FROM seed")})')+trigger(f'SELECT ({count_cte("WITH seed(n) AS (SELECT 13) SELECT n FROM seed")})',name='another_log')),
]


@pytest.mark.parametrize('mode',['auto','legacy'])
@pytest.mark.parametrize('prefix',['EXPLAIN','EXPLAIN QUERY PLAN'])
@pytest.mark.parametrize('name,sql,ddl',POSITIVE,ids=[case[0] for case in POSITIVE])
async def test_trigger_cte_plans_match_native_without_evaluation(bundle,tmp_path,mode,prefix,name,sql,ddl):
    _,connections,_,save=bundle
    connections['connections']['demo']['read']={'mode':'allowlist','tables':['orders','audit_log','normal_view']}
    with sqlite3.connect(tmp_path/'db.sqlite') as native:
        native.executescript(BASE+ddl)
        native.execute(prefix+' '+sql).fetchall()  # QUERY PLAN may validly be empty.
        before={table:native.execute('SELECT * FROM '+table).fetchall() for table in ['orders','audit_log','hidden']}
    server=create_server(load_config(save()))
    try:
        async with Client(server,mode=mode) as client:
            response=await client.call_tool('query',{'sql':prefix+' '+sql})
            payload=response.structured_content
            assert payload['success'],payload
            assert json.loads(next(item.text for item in response.content if item.type=='text'))==payload
            assert (await client.call_tool('query',{'sql':sql})).structured_content['error_code']=='read_only_required'
            assert (await client.call_tool('query',{'sql':'SELECT n FROM hidden'})).structured_content['error_code']=='table_access_denied'
            adapter=server.gateway_runtime.registry.get_adapter('demo')
            assert {table:[tuple(row) for row in adapter.execute('SELECT * FROM '+table)] for table in before}==before
            assert adapter._active_guard is None and adapter._read_request is None
    finally:
        server.gateway_runtime.close()


NEGATIVE = [
    ('ungranted_base', trigger(f'SELECT ({count_cte("SELECT n FROM hidden")})'), 'table_access_denied'),
    ('separate_count', trigger(f'SELECT ({count_cte()}); SELECT COUNT(*) FROM hidden'), 'table_access_denied'),
    ('same_label_other_fragment', trigger(f'SELECT ({count_cte()}); SELECT ({count_cte("SELECT n FROM hidden")})'), 'table_access_denied'),
    ('same_label_other_scope', trigger('SELECT (WITH chosen(n) AS (SELECT 7) SELECT (WITH chosen(n) AS MATERIALIZED (SELECT n FROM hidden) SELECT COUNT(*) FROM chosen))'), 'table_access_denied'),
    ('ungranted_target', trigger(f'INSERT INTO hidden SELECT ({count_cte()})'), 'table_access_denied'),
    ('qualified_collision', 'CREATE TABLE chosen(n); INSERT INTO chosen VALUES(99);'+trigger(f'SELECT ({count_cte("SELECT n FROM main.chosen")})'), 'table_access_denied'),
    ('source_collision', trigger(f'SELECT ({count_cte()})',name='chosen'), 'view_scope_unresolved'),
    ('expensive', trigger(f'SELECT ({count_cte("SELECT SLEEP(0)")})'), 'expensive_function_denied'),
    ('when_function', trigger('SELECT 7',f'WHEN ({count_cte("SELECT SLEEP(0)")})>0'), 'expensive_function_denied'),
]


@pytest.mark.parametrize('mode',['auto','legacy'])
@pytest.mark.parametrize('prefix',['EXPLAIN','EXPLAIN QUERY PLAN'])
@pytest.mark.parametrize('name,ddl,code',NEGATIVE,ids=[case[0] for case in NEGATIVE])
async def test_trigger_cte_context_does_not_extend_grants(bundle,tmp_path,mode,prefix,name,ddl,code):
    _,connections,_,save=bundle
    connections['connections']['demo']['read']={'mode':'allowlist','tables':['orders','audit_log','normal_view']}
    with sqlite3.connect(tmp_path/'db.sqlite') as native:
        native.executescript(BASE+ddl)
    server=create_server(load_config(save()))
    calls=[]
    try:
        async with Client(server,mode=mode) as client:
            adapter=server.gateway_runtime.registry.get_adapter('demo')
            assert adapter.connect()
            with adapter._engine.connect() as connection:
                connection.connection.dbapi_connection.create_function('SLEEP',1,lambda _:calls.append(1) or 0)
            payload=(await client.call_tool('query',{'sql':prefix+' INSERT INTO orders VALUES(99)'})).structured_content
            assert payload['error_code']==code,payload
            assert not calls
            assert adapter.execute('SELECT n FROM orders')==[(7,)]
            assert adapter.execute('SELECT n FROM hidden')==[(17,)]
            assert adapter.execute('SELECT n FROM audit_log')==[]
            assert adapter._active_guard is None and adapter._read_request is None
    finally:
        server.gateway_runtime.close()


def test_verified_trigger_cte_event_requires_exact_plan_and_source():
    guard=SQLiteReadGuard(ConnectionPolicy(allowed_tables=frozenset({'orders'})),'main')
    guard.trigger_cte_reads.add(('chosen','log_orders'))
    assert guard.authorize(sqlite3.SQLITE_READ,'chosen','',None,'log_orders')==sqlite3.SQLITE_DENY
    guard.explain_dml=True
    assert guard.authorize(sqlite3.SQLITE_READ,'chosen','',None,'log_orders')==sqlite3.SQLITE_OK
    for table,column,database,source in [('chosen','n',None,'log_orders'),('chosen','','temp','log_orders'),('chosen','',None,'other'),('other','',None,'log_orders')]:
        assert guard.authorize(sqlite3.SQLITE_READ,table,column,database,source)==sqlite3.SQLITE_DENY


@pytest.mark.parametrize(
    "leaf_query",
    ["SELECT n FROM hidden", "SELECT value AS n FROM json_each('[7, 8]')"],
    ids=["physical", "json_each"],
)
def test_trigger_nested_union_view_count_keeps_independent_grants(bundle, tmp_path, leaf_query):
    _, connections, _, save = bundle
    connections["connections"]["demo"]["read"] = {
        "mode": "allowlist",
        "tables": ["orders", "nested_union"],
    }
    count = "SELECT COUNT(1), SUM(1) FROM nested_union"
    sql = "EXPLAIN INSERT INTO orders VALUES(99)"
    with sqlite3.connect(tmp_path / "db.sqlite") as native:
        native.executescript(
            BASE
            + f"CREATE VIEW nested_leaf AS {leaf_query};"
            + "CREATE VIEW nested_union AS SELECT n FROM nested_leaf UNION ALL SELECT n FROM nested_leaf;"
            + trigger(count)
        )
    server = create_server(load_config(save()))
    try:
        adapter = server.gateway_runtime.registry.get_adapter("demo")
        policy = server.gateway_runtime.registry.get_config("demo").policy
        plan = adapter.execute_read(sql, policy=policy)

        assert plan and without_virtual_table_addresses(plan) == without_virtual_table_addresses(adapter.execute(sql))

        with adapter._engine.begin() as connection:
            connection.exec_driver_sql("DROP TRIGGER log_orders")
            connection.exec_driver_sql(trigger(f"{count}; SELECT COUNT(1) FROM hidden"))

        with pytest.raises(DatabaseQueryError) as denied:
            adapter.execute_read(sql, policy=policy)
        assert denied.value.error_code == "table_access_denied"
        assert adapter.execute("SELECT n FROM orders") == [(7,)]
        assert adapter._active_guard is None and adapter._read_request is None
    finally:
        server.gateway_runtime.close()


@pytest.mark.parametrize("view_query,ddl,granted", [
    pytest.param("SELECT value AS n FROM json_each('[7, 8]')", "", True, id="json_each"),
    pytest.param("SELECT value AS n FROM json_tree('[7, 8]')", "", True, id="json_tree"),
    pytest.param("SELECT n FROM hidden", "", True, id="ordinary-table"),
    pytest.param("SELECT n FROM searchable",
                 "CREATE VIRTUAL TABLE searchable USING fts5(n); INSERT INTO searchable VALUES('seven');",
                 True, id="fts5"),
    pytest.param("SELECT value AS n FROM json_each('[7, 8]')", "", False, id="ungranted-json_each"),
    pytest.param("SELECT value AS n FROM json_tree('[7, 8]')", "", False, id="ungranted-json_tree"),
])
@pytest.mark.parametrize("prefix", ["EXPLAIN", "EXPLAIN QUERY PLAN"])
async def test_trigger_explain_count_through_view(bundle, tmp_path, view_query, ddl, granted, prefix):
    _, connections, _, save = bundle
    allowed = ["orders", "audit_log"]
    if granted:
        allowed.append("response")
    connections["connections"]["demo"]["read"] = {"mode": "allowlist", "tables": allowed}
    explain = f"{prefix} INSERT INTO orders VALUES(99)"
    path = tmp_path / "db.sqlite"

    def stored_data(database):
        return [database.execute(f"SELECT n FROM {table}").fetchall()
                for table in ("orders", "audit_log", "hidden")]

    with sqlite3.connect(path) as native:
        native.executescript(
            BASE + ddl + "INSERT INTO audit_log VALUES(23);"
            + f"CREATE VIEW response AS {view_query};"
            + trigger("INSERT INTO audit_log SELECT COUNT(*) FROM response")
        )
        before = stored_data(native)
        plan = native.execute(explain)
        names = [column[0] for column in plan.description]
        expected = plan.fetchall()
        assert stored_data(native) == before == [[(7,)], [(23,)], [(17,)]]

    server = create_server(load_config(save()))
    try:
        async with Client(server) as client:
            payload = (await client.call_tool("query", {"sql": explain})).structured_content
        adapter = server.gateway_runtime.registry.get_adapter("demo")
        with sqlite3.connect(path) as native:
            assert stored_data(native) == before
        assert adapter._active_guard is None and adapter._read_request is None

        if granted:
            assert payload["success"], payload
            actual = [tuple(row[name] for name in names) for row in payload["data"]]
            assert without_virtual_table_addresses(actual) == without_virtual_table_addresses(expected)
        else:
            assert payload["error_code"] == "table_access_denied", payload
    finally:
        server.gateway_runtime.close()


@pytest.mark.parametrize("case", ["verified", "other-trigger", "shadowed-module", "ambiguous-trigger"])
def test_schema_less_json_plan_read_requires_unambiguous_trigger_dependency(case):
    context = DialectContext("sqlite", default_schema="main")
    analysis = analyze_sql("EXPLAIN INSERT INTO orders VALUES(99)", context)
    policy = ConnectionPolicy(allowed_tables=frozenset({"orders", "audit_log", "response"}))
    with sqlite3.connect(":memory:") as native:
        native.executescript(
            BASE
            + "CREATE VIEW response AS SELECT value AS n FROM json_each('[7, 8]');"
            + trigger("INSERT INTO audit_log SELECT COUNT(*) FROM response", name="json_log")
            + trigger("INSERT INTO audit_log VALUES(NEW.n)", name="plain_log")
        )
        source = "plain_log" if case == "other-trigger" else "json_log"
        if case == "shadowed-module":
            native.executescript("ATTACH ':memory:' AS aux; CREATE TABLE aux.json_each(n);")
        elif case == "ambiguous-trigger":
            native.executescript(
                "CREATE TEMP TRIGGER json_log AFTER INSERT ON main.orders "
                "BEGIN INSERT INTO audit_log VALUES(NEW.n); END;"
            )
        plan_reads = frozenset({
            (None, None, "json_log"),
            (None, None, "plain_log"),
            ("json_each", None, source),
        })
        if case == "verified":
            event = (sqlite3.SQLITE_READ, "json_each", "", None, source)
            initial = build_read_guard(native, policy, context, analysis, plan_reads=plan_reads)
            assert initial.authorize(*event) == sqlite3.SQLITE_DENY
            assert initial.pending_count_reads == {RelationReference("json_each", "main")}
            prepared = build_read_guard(
                native, policy, context, analysis,
                plan_reads=plan_reads, count_reads=frozenset(initial.pending_count_reads),
            )
            assert prepared.authorize(*event) == sqlite3.SQLITE_OK
            assert prepared.authorize(sqlite3.SQLITE_READ, "json_each", "value", None, source) == sqlite3.SQLITE_DENY
            return
        try:
            guard = build_read_guard(native, policy, context, analysis, plan_reads=plan_reads)
        except DatabaseQueryError as denied:
            assert denied.error_code == "view_scope_unresolved"
        else:
            assert guard.authorize(sqlite3.SQLITE_READ, "json_each", "", None, source) == sqlite3.SQLITE_DENY


def test_cte_preparation_deadline_and_catalog_budget_clean_up(bundle,tmp_path,monkeypatch):
    _,connections,_,save=bundle
    connections['connections']['demo']['read']={'mode':'allowlist','tables':['orders','audit_log']}
    with sqlite3.connect(tmp_path/'db.sqlite') as native:
        native.executescript(BASE+trigger(f'SELECT ({count_cte()})'))
    server=create_server(load_config(save()))
    try:
        adapter=server.gateway_runtime.registry.get_adapter('demo')
        policy=server.gateway_runtime.registry.get_config('demo').policy
        with pytest.raises(DatabaseQueryError) as denied:
            adapter.execute_read('EXPLAIN INSERT INTO orders VALUES(99)',policy=policy,timeout=0)
        assert denied.value.error_code=='query_timeout'
        from sql_safety_executor.database import sqlite as module
        original=module.build_read_guard
        def bounded(*args,**kwargs):
            kwargs['catalog_limit']=min(kwargs.get('catalog_limit',2048),1)
            return original(*args,**kwargs)
        monkeypatch.setattr(module,'build_read_guard',bounded)
        with pytest.raises(DatabaseQueryError) as denied:
            adapter.execute_read('EXPLAIN INSERT INTO orders VALUES(99)',policy=policy)
        assert denied.value.error_code=='view_scope_unresolved'
        assert adapter._active_guard is None and adapter._read_request is None
        assert adapter.execute('SELECT n FROM orders')==[(7,)]
    finally:
        server.gateway_runtime.close()


@pytest.mark.parametrize('schema',['main','temp','aux'])
@pytest.mark.parametrize('granted',[False,True])
def test_trigger_cte_catalog_collision_keeps_independent_physical_grant(bundle,tmp_path,schema,granted):
    _,connections,_,save=bundle
    connections['connections']['demo']['read']={'mode':'allowlist','tables':['orders','audit_log']+([schema+'.chosen'] if granted else [])}
    with sqlite3.connect(tmp_path/'db.sqlite') as native:
        native.executescript(BASE+trigger(f'SELECT ({count_cte()})'))
    server=create_server(load_config(save()))
    try:
        adapter=server.gateway_runtime.registry.get_adapter('demo')
        policy=server.gateway_runtime.registry.get_config('demo').policy
        assert adapter.connect()
        with adapter._engine.connect() as connection:
            raw=connection.connection.dbapi_connection
            if schema=='aux':
                raw.execute("ATTACH ':memory:' AS aux")
            raw.executescript(f'CREATE TABLE {schema}.chosen(n); INSERT INTO {schema}.chosen VALUES(99);')
        for prefix in ['EXPLAIN','EXPLAIN QUERY PLAN']:
            if granted:
                adapter.execute_read(prefix+' INSERT INTO orders VALUES(99)',policy=policy)
            else:
                with pytest.raises(DatabaseQueryError) as denied:
                    adapter.execute_read(prefix+' INSERT INTO orders VALUES(99)',policy=policy)
                assert denied.value.error_code=='table_access_denied'
        assert adapter.execute(f'SELECT n FROM {schema}.chosen')==[(99,)]
        assert adapter.execute('SELECT n FROM orders')==[(7,)]
    finally:
        server.gateway_runtime.close()


def test_trigger_cte_rebuilds_after_catalog_change_and_never_queries_in_callback(bundle,tmp_path,monkeypatch):
    _,connections,_,save=bundle
    connections['connections']['demo']['read']={'mode':'allowlist','tables':['orders','audit_log']}
    with sqlite3.connect(tmp_path/'db.sqlite') as native:
        native.executescript(BASE+trigger(f'SELECT ({count_cte()})'))
    server=create_server(load_config(save()))
    active=False
    trace=[]
    original=SQLiteReadGuard.authorize
    def observed(self,*args):
        nonlocal active
        assert not active
        active=True
        try:
            return original(self,*args)
        finally:
            active=False
    monkeypatch.setattr(SQLiteReadGuard,'authorize',observed)
    try:
        adapter=server.gateway_runtime.registry.get_adapter('demo')
        policy=server.gateway_runtime.registry.get_config('demo').policy
        assert adapter.connect()
        with adapter._engine.connect() as connection:
            raw=connection.connection.dbapi_connection
            raw.set_trace_callback(lambda sql:trace.append((sql,active)))
        adapter.execute_read('EXPLAIN INSERT INTO orders VALUES(99)',policy=policy)
        raw.executescript('DROP TRIGGER log_orders;'+trigger(f'SELECT ({count_cte("SELECT n FROM hidden")})'))
        with pytest.raises(DatabaseQueryError) as denied:
            adapter.execute_read('EXPLAIN INSERT INTO orders VALUES(99)',policy=policy)
        assert denied.value.error_code=='table_access_denied'
        assert trace and not any(inside for _,inside in trace)
        assert adapter.execute_read('SELECT n FROM orders',policy=policy)==[(7,)]
        assert adapter._active_guard is None and adapter._read_request is None
    finally:
        server.gateway_runtime.close()
