"""File-backed FTS5 shadow identity with same-named objects in another schema."""

from contextlib import closing
import sqlite3

import pytest
from fastmcp import Client

from sql_safety_executor import create_server, load_config
from sql_safety_executor.database.errors import DatabaseQueryError
from sql_safety_executor.database.sqlite_virtual import fts5_definition, fts5_shadow_ddl_matches
from tests.test_v38_config import bundle as bundle


REPORTS = {
    "report-count": "SELECT COUNT(*) AS v FROM aux.report",
    "report-nonnull": "SELECT COUNT(n) AS v FROM aux.report",
    "report-values": "SELECT n AS v FROM aux.report WHERE n IS NOT NULL ORDER BY n",
}

REPORT_WITH_CONTENT = {
    "report-count": [{"v": 3}],
    "report-nonnull": [{"v": 2}],
    "report-values": [{"v": "bb"}, {"v": "cc"}],
}
REPORT_WITHOUT_CONTENT = {
    "report-count": [{"v": 3}],
    "report-nonnull": [{"v": 0}],
    "report-values": [],
}

OPTION_REPORTS = {
    "report-count": REPORTS["report-count"],
    "report-nonnull": REPORTS["report-nonnull"],
    "report-rows": "SELECT id, n, label FROM aux.report ORDER BY id",
}

SEARCH_REPORTS = {
    "report-count": "SELECT COUNT(*) AS v FROM aux.report WHERE search = 'all'",
    "report-rows": "SELECT id, n FROM aux.report WHERE search = 'all' ORDER BY id",
    "report-short-prefix": "SELECT id FROM aux.report WHERE search = 'ca' ORDER BY id",
    "report-long-prefix": "SELECT id FROM aux.report WHERE search = 'car' ORDER BY id",
}
SEARCH_EXPECTED = {
    "report-count": [{"v": 3}],
    "report-rows": [{"id": 17, "n": "cabin"}, {"id": 25, "n": None}, {"id": 91, "n": "cart"}],
    "report-short-prefix": [{"id": 17}, {"id": 91}],
    "report-long-prefix": [{"id": 91}],
}


def search_report(column):
    projection = f'SELECT rowid AS id, "{column}" AS n'
    return (
        f"CREATE VIEW report AS {projection}, 'all' AS search FROM documents"
        f" UNION ALL {projection}, 'ca' FROM documents WHERE documents MATCH 'ca*'"
        f" UNION ALL {projection}, 'car' FROM documents WHERE documents MATCH 'car*';"
    )

# The external table's physical rowids are 1, 2, and 3. The business IDs
# cannot be substituted with those default rowids.
EXTERNAL_ROWS = [
    {"id": 17, "n": "bb", "label": "first"},
    {"id": 25, "n": None, "label": None},
    {"id": 91, "n": "cc", "label": "last"},
]
CONTENTLESS_ROWS = [
    {"id": 17, "n": None, "label": None},
    {"id": 25, "n": None, "label": None},
    {"id": 91, "n": None, "label": None},
]
UNINDEXED_ROWS = [
    {"id": 17, "n": None, "label": "first"},
    {"id": 25, "n": None, "label": None},
    {"id": 91, "n": None, "label": "last"},
]


@pytest.fixture
def file_report(bundle, tmp_path):
    _, connections, skills, save = bundle
    servers = []

    def build(collision, *, root="documents", options="", altered=False, setup_sql=None, reports=REPORTS):
        main, aux = tmp_path / "db.sqlite", tmp_path / "aux.sqlite"
        quoted = '"' + root.replace('"', '""') + '"'
        with closing(sqlite3.connect(main)) as db, db:
            db.execute({
                "table": f"CREATE TABLE {quoted}(n)",
                "view": f"CREATE VIEW {quoted} AS SELECT 'unrelated' AS n",
                "renamed": "CREATE TABLE other_documents(n)",
                "temp": "CREATE TABLE unrelated(n)",
                "rtree": f"CREATE VIRTUAL TABLE {quoted} USING rtree(id, low, high)",
                "renamed-rtree": "CREATE VIRTUAL TABLE other_documents USING rtree(id, low, high)",
                "rtree-i32": f"CREATE VIRTUAL TABLE {quoted} USING rtree_i32(id, low, high)",
                "renamed-rtree-i32": "CREATE VIRTUAL TABLE other_documents USING rtree_i32(id, low, high)",
            }[collision])
        with closing(sqlite3.connect(aux)) as db:
            if setup_sql is None:
                populate = f"INSERT INTO {quoted}(n) VALUES ('bb'),('cc'),(NULL);"
                if "content='external_store'" in options:
                    populate = (
                        "CREATE TABLE external_store(id INTEGER PRIMARY KEY,n);"
                        "INSERT INTO external_store VALUES (1,'bb'),(2,'cc'),(3,NULL);"
                        f"INSERT INTO {quoted}(rowid,n) SELECT id,n FROM external_store;"
                    )
                setup_sql = (
                    f"CREATE VIRTUAL TABLE {quoted} USING fts5(n{options});"
                    f"{populate}CREATE VIEW report AS SELECT n FROM {quoted};"
                )
            db.executescript(setup_sql)
            if altered:
                db.execute(f'ALTER TABLE "{root}_docsize" ADD COLUMN extra TEXT')

        def attach(db):
            if collision == "temp":
                db.execute(f"CREATE TEMP TABLE {quoted}(n)")
            db.execute("ATTACH DATABASE ? AS aux", (str(aux),))

        connections["connections"]["demo"]["read"] = {"mode": "allowlist", "tables": ["aux.report"]}
        skills["skills"] = {
            "enabled": True,
            "directory": str(tmp_path / "skills"),
            # The existing readiness preflight covers the default schema only.
            # Query Skill execution still passes through the read authorizer.
            "readiness": {"check_schema": False},
            "audit": {"path": str(tmp_path / "audit.jsonl")},
        }
        for name, sql in reports.items():
            directory = tmp_path / "skills" / name
            directory.mkdir(parents=True)
            (directory / "skill_def.md").write_text(
                f"---\nname: {name}\ntype: query\nsource: query.sql\nrisk: low\n"
                "description: Read the approved FTS5 report\nparams: {}\n---\n"
            )
            (directory / "query.sql").write_text(sql)

        server = create_server(load_config(save(use_skills=True)))
        servers.append(server)
        adapter = server.gateway_runtime.registry.get_adapter("demo")
        assert adapter.connect()
        with adapter._engine.begin() as db:
            attach(db.connection.dbapi_connection)
        with closing(sqlite3.connect(main)) as db:
            attach(db)
            truth = {name: db.execute(sql).fetchall() for name, sql in reports.items()}
        return server, adapter, truth

    yield build
    for server in servers:
        server.gateway_runtime.close()


async def assert_report_entries(client, adapter, policy, reports, native, expected):
    assert native == {name: [tuple(row.values()) for row in values] for name, values in expected.items()}
    for name, sql in reports.items():
        assert adapter.execute_read(sql, policy=policy) == native[name]
        for tool, arguments in (
            ("query", {"sql": sql}),
            ("execute_query_skill", {"skill_name": name, "params": {}}),
        ):
            result = (await client.call_tool(tool, arguments)).structured_content
            assert result.get("data") == expected[name], result


@pytest.mark.parametrize("collision,root,options,expected", [
    pytest.param("table", "documents", "", REPORT_WITH_CONTENT, id="same-name-table"),
    pytest.param("view", "documents", "", REPORT_WITH_CONTENT, id="same-name-view"),
    pytest.param("renamed", "documents", "", REPORT_WITH_CONTENT, id="different-name-table"),
    pytest.param("temp", "documents", "", REPORT_WITH_CONTENT, id="temp-table"),
    pytest.param("table", "Doc' Names", ",columnsize=0", REPORT_WITH_CONTENT, id="quoted-root-without-docsize"),
    pytest.param("table", "documents", ",content='external_store',content_rowid='id'", REPORT_WITH_CONTENT,
                 id="external-content"),
    pytest.param("table", "documents", ",content='',contentless_delete=1", REPORT_WITHOUT_CONTENT,
                 id="contentless-delete"),
    pytest.param("rtree-i32", "documents", ",col=0,loc=1", REPORT_WITH_CONTENT,
                 id="same-name-rtree-i32-with-prefixes"),
    pytest.param("renamed-rtree-i32", "documents", ",col=0,loc=1", REPORT_WITH_CONTENT,
                 id="different-name-rtree-i32-with-prefixes"),
    pytest.param("rtree", "documents", "", REPORT_WITH_CONTENT, id="same-name-rtree"),
    pytest.param("renamed-rtree", "documents", "", REPORT_WITH_CONTENT, id="different-name-rtree"),
    pytest.param("rtree-i32", "documents", "", REPORT_WITH_CONTENT, id="same-name-rtree-i32"),
    pytest.param("renamed-rtree-i32", "documents", "", REPORT_WITH_CONTENT, id="different-name-rtree-i32"),
    pytest.param("table", "documents", ",col=0", REPORT_WITH_CONTENT, id="col-prefix"),
    pytest.param("table", "documents", ",columnsize=0", REPORT_WITH_CONTENT, id="col-full"),
    pytest.param("renamed", "documents", ",col=0", REPORT_WITH_CONTENT, id="col-prefix-renamed"),
    pytest.param("renamed", "documents", ",columnsize=0", REPORT_WITH_CONTENT, id="col-full-renamed"),
    pytest.param("table", "documents", ",loc=1", REPORT_WITH_CONTENT, id="loc-prefix"),
    pytest.param("table", "documents", ",locale=1", REPORT_WITH_CONTENT, id="loc-full"),
    pytest.param("renamed", "documents", ",loc=1", REPORT_WITH_CONTENT, id="loc-prefix-renamed"),
    pytest.param("renamed", "documents", ",locale=1", REPORT_WITH_CONTENT, id="loc-full-renamed"),
    pytest.param("rtree", "documents", ",col=0,loc=1", REPORT_WITH_CONTENT, id="same-name-rtree-with-prefixes"),
    pytest.param("renamed-rtree", "documents", ",col=0,loc=1", REPORT_WITH_CONTENT,
                 id="different-name-rtree-with-prefixes"),
])
async def test_single_approved_fts_view_after_reopen(file_report, collision, root, options, expected):
    server, adapter, truth = file_report(collision, root=root, options=options)
    policy = server.gateway_runtime.registry.get_config("demo").policy
    async with Client(server) as client:
        await assert_report_entries(client, adapter, policy, REPORTS, truth, expected)


@pytest.mark.parametrize("vocabulary", ["documents", "glossary_terms"], ids=["same-name", "renamed"])
@pytest.mark.parametrize("suffix,ids", [
    pytest.param("", [17, 25, 91], id="all"),
    pytest.param(" WHERE documents MATCH 'sun' ORDER BY rank LIMIT 1", [91], id="rank"),
])
async def test_granted_fts_report_coexists_with_main_vocabulary(file_report, tmp_path, vocabulary, suffix, ids):
    with closing(sqlite3.connect(tmp_path / "db.sqlite")) as main:
        main.executescript(
            "CREATE VIRTUAL TABLE glossary USING fts5(term);"
            "INSERT INTO glossary VALUES ('separate dictionary');"
            f"CREATE VIRTUAL TABLE {vocabulary} USING fts5vocab(glossary, 'row');"
        )
    setup = (
        "CREATE VIRTUAL TABLE documents USING fts5(body);"
        "INSERT INTO documents(rowid,body) VALUES"
        " (17, 'sun quiet many other words go here today'),"
        " (25, 'moon'), (91, 'sun sun sun sun sun');"
        f"CREATE VIEW report AS SELECT rowid AS id FROM documents{suffix};"
    )
    reports = {
        "items": "SELECT id FROM aux.report ORDER BY id",
        "total": "SELECT COUNT(*) AS n FROM aux.report",
    }
    expected = {"items": [{"id": rowid} for rowid in ids], "total": [{"n": len(ids)}]}
    server, adapter, truth = file_report("renamed", setup_sql=setup, reports=reports)
    policy = server.gateway_runtime.registry.get_config("demo").policy
    async with Client(server) as client:
        await assert_report_entries(client, adapter, policy, reports, truth, expected)
        for sql in (f"SELECT term FROM main.{vocabulary}", "SELECT body FROM aux.documents"):
            with pytest.raises(DatabaseQueryError) as error:
                adapter.execute_read(sql, policy=policy)
            assert error.value.error_code == "table_access_denied"
            result = (await client.call_tool("query", {"sql": sql})).structured_content
            assert result.get("error_code") == "table_access_denied", result


@pytest.mark.parametrize("collision", ["table", "renamed"], ids=["same-name", "renamed"])
@pytest.mark.parametrize("options,mode,rows", [
    pytest.param("c=''", "contentless", CONTENTLESS_ROWS, id="content-prefix"),
    pytest.param("content=''", "contentless", CONTENTLESS_ROWS, id="content-full"),
    pytest.param("c=", "contentless", CONTENTLESS_ROWS, id="content-prefix-empty"),
    pytest.param("content=", "contentless", CONTENTLESS_ROWS, id="content-full-empty"),
    pytest.param("content='',contentless_d=1", "delete", CONTENTLESS_ROWS, id="delete-prefix"),
    pytest.param("content='',contentless_delete=1", "delete", CONTENTLESS_ROWS, id="delete-full"),
    pytest.param("content='',contentless_delete=1,contentless_delete='1'", "delete", CONTENTLESS_ROWS,
                 id="repeated-delete"),
    pytest.param("content='',contentless_u=1", "contentless", UNINDEXED_ROWS, id="unindexed-prefix"),
    pytest.param("content='',contentless_unindexed=1", "contentless", UNINDEXED_ROWS, id="unindexed-full"),
    pytest.param("content='',contentless_u=1,CONTENTLESS_U=1", "contentless", UNINDEXED_ROWS,
                 id="repeated-unindexed"),
    pytest.param("CO='external_store',content_rowid='business_id'", "external", EXTERNAL_ROWS,
                 id="external-content-prefix"),
    pytest.param("content='external_store',content_r='business_id'", "external", EXTERNAL_ROWS,
                 id="external-rowid-prefix"),
    pytest.param("c='external_store',content_r='business_id'", "external", EXTERNAL_ROWS,
                 id="external-both-prefixes"),
    pytest.param("content='external_store',content_rowid='business_id'", "external", EXTERNAL_ROWS,
                 id="external-full"),
])
async def test_fts_storage_options_preserve_business_results(file_report, collision, options, mode, rows):
    create_fts = f"CREATE VIRTUAL TABLE documents USING fts5(n, label UNINDEXED, {options});"
    if mode == "external":
        setup_sql = (
            "CREATE TABLE external_store(business_id INTEGER UNIQUE, n, label);"
            "INSERT INTO external_store VALUES (17,'bb','first'),(25,NULL,NULL),(91,'cc','last');"
            f"{create_fts}"
            "INSERT INTO documents(rowid,n,label) SELECT business_id,n,label FROM external_store;"
        )
    else:
        setup_sql = create_fts + (
            "INSERT INTO documents(rowid,n,label) VALUES (17,'bb','first'),(25,NULL,NULL),(91,'cc','last');"
        )
        if mode == "delete":
            setup_sql += (
                "INSERT INTO documents(rowid,n,label) VALUES (43,'removed','removed');"
                "DELETE FROM documents WHERE rowid=43;"
            )
    setup_sql += "CREATE VIEW report AS SELECT rowid AS id, n, label FROM documents;"
    expected = {
        "report-count": [{"v": len(rows)}],
        "report-nonnull": [{"v": sum(row["n"] is not None for row in rows)}],
        "report-rows": rows,
    }
    server, adapter, truth = file_report(collision, setup_sql=setup_sql, reports=OPTION_REPORTS)
    policy = server.gateway_runtime.registry.get_config("demo").policy
    async with Client(server) as client:
        await assert_report_entries(client, adapter, policy, OPTION_REPORTS, truth, expected)
        if mode == "external":
            sql = "SELECT business_id, n, label FROM aux.external_store"
            with pytest.raises(DatabaseQueryError) as error:
                adapter.execute_read(sql, policy=policy)
            assert error.value.error_code == "table_access_denied"
            result = (await client.call_tool("query", {"sql": sql})).structured_content
            assert result.get("error_code") == "table_access_denied", result


@pytest.mark.parametrize("word", ["0xCAFE", "1_000", "a\u00a0b"], ids=["hex", "underscores", "non-ascii-space"])
@pytest.mark.parametrize("quoted", [False, True], ids=["bare", "quoted"])
@pytest.mark.parametrize("position", ["content", "content_rowid", "internal-column", "external-column"])
async def test_fts_declaration_words_keep_their_original_identity(file_report, word, quoted, position):
    spelling = f"'{word}'" if quoted else word
    table = word if position == "content" else "external_store"
    key = word if position == "content_rowid" else "business_id"
    column = word if position.endswith("-column") else "body"
    column_spelling = spelling if position.endswith("-column") else "body"
    if position == "internal-column":
        setup = (
            f"CREATE VIRTUAL TABLE documents USING fts5({column_spelling});"
            f'INSERT INTO documents(rowid,"{column}") VALUES (17,\'cabin\'),(25,NULL),(91,\'cart\');'
        )
    else:
        table_arg = spelling if position == "content" else "'external_store'"
        key_arg = spelling if position == "content_rowid" else "'business_id'"
        setup = (
            f'CREATE TABLE "{table}"("{key}" INTEGER UNIQUE, "{column}");'
            f'INSERT INTO "{table}" VALUES (17,\'cabin\'),(25,NULL),(91,\'cart\');'
            f"CREATE VIRTUAL TABLE documents USING fts5({column_spelling}, "
            f"content={table_arg}, content_rowid={key_arg});"
            f'INSERT INTO documents(rowid,"{column}") SELECT "{key}","{column}" FROM "{table}";'
        )
    server, adapter, truth = file_report(
        "table", setup_sql=setup + search_report(column), reports=SEARCH_REPORTS,
    )
    policy = server.gateway_runtime.registry.get_config("demo").policy
    async with Client(server) as client:
        await assert_report_entries(client, adapter, policy, SEARCH_REPORTS, truth, SEARCH_EXPECTED)
        if position != "internal-column":
            sql = f'SELECT "{key}","{column}" FROM aux."{table}"'
            with pytest.raises(DatabaseQueryError) as error:
                adapter.execute_read(sql, policy=policy)
            assert error.value.error_code == "table_access_denied"
            result = (await client.call_tool("query", {"sql": sql})).structured_content
            assert result.get("error_code") == "table_access_denied", result


@pytest.mark.parametrize("collision", ["table", "renamed"], ids=["same-name", "renamed"])
@pytest.mark.parametrize("prefix_options", [
    pytest.param("prefix='2 3'", id="combined"),
    pytest.param("prefix=2,prefix=3", id="repeated"),
    pytest.param("pre=2,PRE=3", id="repeated-shortened"),
])
async def test_repeated_fts_prefix_options_keep_both_searches_available(file_report, collision, prefix_options):
    setup = (
        f"CREATE VIRTUAL TABLE documents USING fts5(body, {prefix_options});"
        "INSERT INTO documents(rowid,body) VALUES (17,'cabin'),(25,NULL),(91,'cart');"
        + search_report("body")
    )
    server, adapter, truth = file_report(collision, setup_sql=setup, reports=SEARCH_REPORTS)
    policy = server.gateway_runtime.registry.get_config("demo").policy
    async with Client(server) as client:
        await assert_report_entries(client, adapter, policy, SEARCH_REPORTS, truth, SEARCH_EXPECTED)


@pytest.mark.parametrize("collision", ["table", "renamed"])
@pytest.mark.parametrize("options,has_docsize", [
    ("columnsize=1", True),
    ("columnsize=1,columnsize=1", True),
    ("columnsize=0,columnsize=0", False),
    ("col=0,COL='0',columnsize=0", False),
    ("detail=full", True),
    ("detail=full,detail=full", True),
    ("detail=columns,detail=columns", True),
    ("detail=none,detail=none", True),
    ("d=c,D='COLUMN'", True),
    ("detail='F',DETAIL=ful", True),
    ("locale=1,locale=1", True),
    ("tokendata=1,tokendata=1", True),
    # With distinct spellings the existing parser already follows SQLite order.
    ("col=0,columnsize=1", True),
    ("columnsize=1,col=0", False),
])
async def test_fts_repeated_scalar_reports(file_report, tmp_path, collision, options, has_docsize):
    setup = (
        f"CREATE VIRTUAL TABLE documents USING fts5(body,{options});"
        "INSERT INTO documents(rowid,body) VALUES(17,'sun'),(25,'moon'),(91,'sun sun');"
        "CREATE VIEW report AS SELECT rowid AS id FROM documents WHERE documents MATCH 'sun';"
    )
    reports = {"ids": "SELECT id FROM aux.report ORDER BY id", "total": "SELECT COUNT(*) AS n FROM aux.report"}
    expected = {"ids": [{"id": 17}, {"id": 91}], "total": [{"n": 2}]}
    server, adapter, truth = file_report(collision, setup_sql=setup, reports=reports)
    policy = server.gateway_runtime.registry.get_config("demo").policy
    async with Client(server) as client:
        await assert_report_entries(client, adapter, policy, reports, truth, expected)
        for sql in ("SELECT body FROM aux.documents", "SELECT block FROM aux.documents_data"):
            result = (await client.call_tool("query", {"sql": sql})).structured_content
            assert result["error_code"] == "table_access_denied"
    # Dropping a nondefault columnsize could still give the same MATCH results.
    with closing(sqlite3.connect(tmp_path / "aux.sqlite")) as native:
        schema = dict(native.execute("SELECT name,sql FROM sqlite_schema"))
    contract = fts5_definition(schema["documents"])
    assert contract is not None
    assert ("documents_docsize" in schema) is has_docsize
    assert ("_docsize" in dict(contract.shadow_layout)) is has_docsize


@pytest.mark.parametrize("detail,location", [
    ("detail=none,detail='N'", (None, None)),
    ("detail=columns,detail='c'", ("body", None)),
    ("detail=full,detail='FUL'", ("body", 1)),
])
def test_repeated_detail_matches_sqlite_index_positions(detail, location):
    with closing(sqlite3.connect(":memory:")) as native:
        native.execute(f"CREATE VIRTUAL TABLE documents USING fts5(body,{detail})")
        native.execute("INSERT INTO documents(rowid,body) VALUES(17,'sun light')")
        native.execute("CREATE VIRTUAL TABLE terms USING fts5vocab(documents,'instance')")
        assert native.execute("SELECT col,offset FROM terms WHERE term='light'").fetchall() == [location]
        definition, = native.execute("SELECT sql FROM sqlite_schema WHERE name='documents'").fetchone()
    assert fts5_definition(definition) is not None


@pytest.mark.parametrize("options", [
    "columnsize=0,columnsize=1", "COL=1,col=0", "col=1,columnsize=0,col=1",
    "columnsize=0,columnsize=0,col=1", "detail=full,detail=none",
    "locale=0,locale=1", "tokendata=0,tokendata=1",
    "content='',contentless_delete=0,contentless_delete=1",
    "content='',contentless_unindexed=0,contentless_unindexed=1",
])
def test_conflicting_repeated_fts_options_still_refused(options):
    with closing(sqlite3.connect(":memory:")) as native:
        native.execute(f"CREATE VIRTUAL TABLE documents USING fts5(body,label UNINDEXED,{options})")
        definition, = native.execute("SELECT sql FROM sqlite_schema WHERE name = 'documents'").fetchone()
    with pytest.raises(DatabaseQueryError) as error:
        fts5_definition(definition)
    assert error.value.error_code == "virtual_relation_unsupported"


@pytest.mark.parametrize("options", [
    "tokenize=ascii,tokenize=ascii", "content='',content=''", "content_rowid=id,content_rowid=id",
    "columnsize=2,columnsize=2", "detail=x,detail=x", "detail=,detail=", "tokendata=00,tokendata=00",
])
def test_invalid_duplicate_fts_options_are_not_equivalent(options):
    definition = f"CREATE VIRTUAL TABLE documents USING fts5(body,{options})"
    with closing(sqlite3.connect(":memory:")) as native, pytest.raises(sqlite3.OperationalError):
        native.execute(definition)
    with pytest.raises(DatabaseQueryError) as error:
        fts5_definition(definition)
    assert error.value.error_code == "virtual_relation_unsupported"


@pytest.mark.parametrize(("collision", "options"), [
    pytest.param("table", "", id="ordinary-table"),
    pytest.param("renamed", "", id="unrelated-table"),
    pytest.param("table", ",columnsize=1,columnsize=1", id="repeated-storage-flag"),
    pytest.param("rtree", ",loc=1", id="rtree-with-prefix"),
])
async def test_reopen_rejects_unverified_fts_storage_before_report(file_report, collision, options):
    server, adapter, truth = file_report(collision, options=options, altered=True)
    assert truth["report-count"] == [(3,)]
    policy = server.gateway_runtime.registry.get_config("demo").policy
    with adapter._engine.connect() as db:
        raw = db.connection.dbapi_connection
    sql = REPORTS["report-count"]
    trace = []
    raw.set_trace_callback(trace.append)
    try:
        with pytest.raises(DatabaseQueryError) as error:
            adapter.execute_read(sql, policy=policy)
        assert error.value.error_code == "virtual_relation_unsupported"
    finally:
        raw.set_trace_callback(None)
    assert sql not in trace
    assert not raw.in_transaction
    async with Client(server) as client:
        for tool, args in (("query", {"sql": sql}),
                           ("execute_query_skill", {"skill_name": "report-count", "params": {}})):
            result = (await client.call_tool(tool, args)).structured_content
            assert result.get("error_code") == "virtual_relation_unsupported", result


@pytest.mark.parametrize(("collision", "options", "main_column"), [
    pytest.param("table", "", "n", id="ordinary-table"),
    pytest.param("table", ",columnsize=1,columnsize=1", "n", id="repeated-storage-flag"),
    pytest.param("rtree", ",loc=1", "id", id="rtree-with-prefix"),
])
async def test_reopen_keeps_ungranted_reads_denied(file_report, collision, options, main_column):
    server, adapter, _ = file_report(collision, options=options, altered=True)
    policy = server.gateway_runtime.registry.get_config("demo").policy
    async with Client(server) as client:
        for sql in (
            f"SELECT {main_column} FROM main.documents",
            "SELECT n FROM aux.documents",
            "SELECT block FROM aux.documents_data",
        ):
            with pytest.raises(DatabaseQueryError) as error:
                adapter.execute_read(sql, policy=policy)
            assert error.value.error_code == "table_access_denied"
            result = (await client.call_tool("query", {"sql": sql})).structured_content
            assert result.get("error_code") == "table_access_denied", result


@pytest.mark.parametrize(("collision", "options"), [
    pytest.param("table", "", id="ordinary-table"),
    pytest.param("renamed", "", id="unrelated-table"),
    pytest.param("rtree", ",col=0,loc=1", id="rtree-with-prefixes"),
])
def test_file_fts_projection_proof_and_execution_share_read_snapshot(file_report, collision, options):
    server, adapter, truth = file_report(collision, options=options)
    policy = server.gateway_runtime.registry.get_config("demo").policy
    with adapter._engine.connect() as db:
        raw = db.connection.dbapi_connection
    trace = []
    raw.set_trace_callback(lambda sql: trace.append((sql, raw.in_transaction)))
    try:
        assert adapter.execute_read(REPORTS["report-values"], policy=policy) == truth["report-values"]
    finally:
        raw.set_trace_callback(None)
    assert sum(sql == "BEGIN" for sql, _ in trace) == 1
    assert (REPORTS["report-values"], True) in trace
    assert any("SELECT name, type, sql" in sql and "documents_content" in sql and in_transaction
               for sql, in_transaction in trace)
    assert trace[-1][0] == "ROLLBACK"
    assert not raw.in_transaction


@pytest.mark.parametrize("options,accepted", [
    (",content='',contentless_unindexed=1,locale=1", {"c1, c3", "c1, c3, l0, l2"}),
    (",content='',contentless_unindexed=1", {"c1, c3"}),
    (",locale=1", {"c0, c1, c2, c3, l0, l2"}),
])
def test_content_layout_follows_file_creator_not_reader(options, accepted):
    definition = "CREATE VIRTUAL TABLE docs USING fts5(a,b UNINDEXED,c,d UNINDEXED" + options + ")"
    contract = fts5_definition(definition)
    assert contract is not None
    shape = dict(contract.shadow_layout)["_content"]
    candidates = {"c1, c3", "c1, c3, l0, l2", "c0, c1, c2, c3, l0, l2",
                  "c1", "c1, c3, l0", "c1, c3, l1, l2", "c1, c3, extra"}
    for fields in candidates:
        ddl = f"CREATE TABLE 'docs_content'(id INTEGER PRIMARY KEY, {fields})"
        assert fts5_shadow_ddl_matches("docs_content", shape, ddl) == (fields in accepted)


@pytest.mark.parametrize("collision", ["table", "renamed"])
@pytest.mark.parametrize("options,rename", [
    (",content='',contentless_unindexed=1", False),
    # Earlier SQLite builds cannot populate this combination or reliably
    # rename stored UNINDEXED content. Keep their file shapes covered above.
    *([
        (",content='',contentless_unindexed=1,locale=1", False),
        (",locale=1,contentless_unindexed=1,content=''", True),
    ] if sqlite3.sqlite_version_info >= (3, 55, 0) else []),
])
async def test_reopened_unindexed_labels_match_search(file_report, collision, options, rename):
    root = "original" if rename else "documents"
    setup = (
        f"CREATE VIRTUAL TABLE {root} USING fts5(body,label UNINDEXED{options});"
        f"INSERT INTO {root}(rowid,body,label) VALUES(17,'sun','a'),(25,'moon','b'),(91,'sun sun',NULL);"
        + ("ALTER TABLE original RENAME TO documents;" if rename else "")
        + "CREATE VIEW report AS SELECT rowid AS id, label FROM documents WHERE documents MATCH 'sun';"
    )
    reports = {"report-count": REPORTS["report-count"], "report-hits": "SELECT id,label FROM aux.report ORDER BY id"}
    server, adapter, native = file_report(collision, setup_sql=setup, reports=reports)
    policy = server.gateway_runtime.registry.get_config("demo").policy
    async with Client(server) as client:
        await assert_report_entries(client, adapter, policy, reports, native, {
            "report-count": [{"v": 2}],
            "report-hits": [{"id": 17, "label": "a"}, {"id": 91, "label": None}],
        })
