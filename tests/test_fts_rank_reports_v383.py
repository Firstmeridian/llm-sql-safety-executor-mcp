"""Check the business answer of ranked FTS5 views through each read entry point."""

from contextlib import closing
import sqlite3

import pytest
from fastmcp import Client

from sql_safety_executor import create_server, load_config
from sql_safety_executor.database.errors import DatabaseQueryError
from tests.test_v38_config import bundle as bundle


DOCUMENTS = (
    "(25, 'moon'),"
    "(17, 'sun quiet many other words go here today'),"
    "(91, 'sun sun sun sun sun')"
)
ENTRY_POINTS = ("adapter", "query", "execute_query_skill")


@pytest.fixture
def ranked_report(bundle, tmp_path):
    _, connections, skills, save = bundle
    servers = []

    def build(schema, sort, *, index_populated=True):
        main = tmp_path / "db.sqlite"
        content = tmp_path / "content.sqlite" if schema == "aux" else main
        rows_sql = f"SELECT id FROM {schema}.report"
        count_sql = f"SELECT count(*) AS total FROM {schema}.report"
        reports = {"top-hit": rows_sql, "hit-count": count_sql}

        with closing(sqlite3.connect(content)) as db:
            if schema == "aux":
                db.executescript(
                    "CREATE TABLE external_store(business_id INTEGER UNIQUE, n);"
                    f"INSERT INTO external_store VALUES {DOCUMENTS};"
                    "CREATE VIRTUAL TABLE documents USING "
                    "fts5(n, content='external_store', content_rowid='business_id');"
                )
                if index_populated:
                    db.execute("INSERT INTO documents(rowid, n) SELECT business_id, n FROM external_store")
            else:
                db.execute("CREATE VIRTUAL TABLE documents USING fts5(n)")
                db.execute(f"INSERT INTO documents(rowid, n) VALUES {DOCUMENTS}")
            db.execute(
                "CREATE VIEW report AS SELECT rowid AS id FROM documents "
                f"WHERE documents MATCH 'sun' ORDER BY {sort} LIMIT 1"
            )
            db.commit()

        def attach(db):
            if schema == "aux":
                db.execute("ATTACH DATABASE ? AS aux", (str(content),))

        def native_results():
            with closing(sqlite3.connect(main)) as db:
                attach(db)
                rows = db.execute(f"SELECT rowid, n FROM {schema}.documents ORDER BY rowid").fetchall()
                scores = db.execute(
                    f"SELECT rowid, rank FROM {schema}.documents WHERE documents MATCH 'sun' ORDER BY rank"
                ).fetchall()
                return rows, scores, db.execute(rows_sql).fetchall(), db.execute(count_sql).fetchall()

        directories = tmp_path / "skills"
        skills["skills"] = {
            "enabled": True,
            "directory": str(directories),
            "readiness": {"check_schema": False},
            "audit": {"path": str(tmp_path / "audit.jsonl")},
        }
        for name, sql in reports.items():
            directory = directories / name
            directory.mkdir(parents=True)
            (directory / "skill_def.md").write_text(
                f"---\nname: {name}\ntype: query\nsource: query.sql\nrisk: low\n"
                "description: Read the approved ranked report\nparams: {}\n---\n"
            )
            (directory / "query.sql").write_text(sql)
        connections["connections"]["demo"]["read"] = {"mode": "allowlist", "tables": [f"{schema}.report"]}
        server = create_server(load_config(save(use_skills=True)))
        servers.append(server)
        registry = server.gateway_runtime.registry
        adapter = registry.get_adapter("demo")
        assert adapter.connect()
        if schema == "aux":
            with adapter._engine.begin() as db:
                attach(db.connection.dbapi_connection)
        return server, adapter, registry.get_config("demo").policy, reports, native_results()

    yield build
    for server in servers:
        server.gateway_runtime.close()


@pytest.mark.parametrize("schema", ["main", "aux"])
@pytest.mark.parametrize("sort,first_entry,hit", [
    pytest.param("rank", "adapter", 91, id="rank-adapter-first"),
    pytest.param("rank", "query", 91, id="rank-query-first"),
    pytest.param("rank", "execute_query_skill", 91, id="rank-skill-first"),
    pytest.param("rowid", "adapter", 17, id="rowid-control"),
    pytest.param("bm25(documents)", "adapter", 91, id="bm25-control"),
])
async def test_ranked_fts_view_reports_keep_the_sqlite_business_answer(ranked_report, schema, sort, first_entry, hit):
    server, adapter, policy, reports, (_, scores, native_rows, native_count) = ranked_report(schema, sort)
    assert [rowid for rowid, _ in scores] == [91, 17]
    assert scores[0][1] < scores[1][1] < 0
    assert native_rows == [(hit,)]
    assert native_count == [(1,)]
    expected = {"top-hit": [{"id": hit}], "hit-count": [{"total": 1}]}
    entries = (first_entry, *(entry for entry in ENTRY_POINTS if entry != first_entry))
    async with Client(server) as client:
        for entry in entries:
            for name, sql in reports.items():
                if entry == "adapter":
                    assert adapter.execute_read(sql, policy=policy) == [tuple(expected[name][0].values())]
                elif entry == "query":
                    response = await client.call_tool(entry, {"sql": sql})
                    assert response.structured_content.get("data") == expected[name], response.structured_content
                else:
                    response = await client.call_tool(entry, {"skill_name": name, "params": {}})
                    assert response.structured_content.get("data") == expected[name], response.structured_content

        if sort == "rank" and first_entry == "adapter":
            ungranted = ["documents", "documents_data"]
            if schema == "aux":
                ungranted.append("external_store")
            denied_queries = [f"SELECT rowid, rank FROM {schema}.documents"]
            for table in ungranted:
                denied_queries.extend((
                    f"SELECT * FROM {schema}.{table}",
                    f"SELECT id FROM {schema}.report WHERE EXISTS (SELECT 1 FROM {schema}.{table})",
                ))
            for sql in denied_queries:
                with pytest.raises(DatabaseQueryError) as denied:
                    adapter.execute_read(sql, policy=policy)
                assert denied.value.error_code == "table_access_denied"
                response = await client.call_tool("query", {"sql": sql})
                assert response.structured_content.get("error_code") == "table_access_denied"


async def test_empty_fts_index_changes_hits_without_changing_external_content(ranked_report):
    server, adapter, policy, reports, (rows, scores, native_rows, native_count) = ranked_report(
        "aux", "rank", index_populated=False
    )
    assert rows == [
        (17, "sun quiet many other words go here today"),
        (25, "moon"),
        (91, "sun sun sun sun sun"),
    ]
    assert scores == native_rows == []
    assert native_count == [(0,)]
    assert adapter.execute_read(reports["top-hit"], policy=policy) == []
    async with Client(server) as client:
        response = await client.call_tool("query", {"sql": reports["hit-count"]})
        assert response.structured_content.get("data") == [{"total": 0}], response.structured_content
