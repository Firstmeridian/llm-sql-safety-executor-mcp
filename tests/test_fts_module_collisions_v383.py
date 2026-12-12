"""A granted FTS5 report after reopening with an unrelated virtual table in main."""

from contextlib import closing
import sqlite3

import pytest
from fastmcp import Client

from sql_safety_executor.database.sqlite_virtual import sqlite_virtual_module
from tests.test_fts_schema_identity_v383 import assert_report_entries, file_report as file_report
from tests.test_v38_config import bundle as bundle


MODULE_ARGUMENTS = {
    "dbstat": "main",
    "fts3tokenize": "simple",
    "fts4aux": "glossary",
    "geopoly": "label",
    "fts3": "term",
    "fts4": "term",
}

REPORTS = {
    "items": "SELECT id FROM aux.report ORDER BY id",
    "total": "SELECT COUNT(*) AS n FROM aux.report",
}


async def check_report(file_report, tmp_path, module, peer, options, suffix, ids, *, declaration=None):
    with closing(sqlite3.connect(tmp_path / "db.sqlite")) as main, main:
        if module not in {name for (name,) in main.execute("PRAGMA module_list")}:
            pytest.skip(f"SQLite {sqlite3.sqlite_version} does not have the {module} module")
        if module == "fts4aux":
            main.execute("CREATE VIRTUAL TABLE glossary USING fts4(term)")
            main.execute("INSERT INTO glossary VALUES ('separate dictionary')")
        if declaration is None:
            declaration = f"USING {module}({MODULE_ARGUMENTS[module]})"
        main.execute(f"CREATE VIRTUAL TABLE {peer} {declaration}")

    setup = (
        f"CREATE VIRTUAL TABLE documents USING fts5(body{options});"
        "INSERT INTO documents(rowid, body) VALUES"
        " (17, 'sun quiet many other words go here today'),"
        " (25, 'moon'), (91, 'sun sun sun sun sun');"
        f"CREATE VIEW report AS SELECT rowid AS id FROM documents{suffix};"
    )
    expected = {"items": [{"id": rowid} for rowid in ids], "total": [{"n": len(ids)}]}
    server, adapter, native = file_report("renamed", setup_sql=setup, reports=REPORTS)
    policy = server.gateway_runtime.registry.get_config("demo").policy
    async with Client(server) as client:
        await assert_report_entries(client, adapter, policy, REPORTS, native, expected)
        for table in (f"main.{peer}", "aux.documents", "aux.documents_data"):
            denied = await client.call_tool("query", {"sql": f"SELECT COUNT(*) FROM {table}"})
            assert denied.structured_content.get("error_code") == "table_access_denied", denied.structured_content


@pytest.mark.parametrize("module", MODULE_ARGUMENTS)
@pytest.mark.parametrize("peer", ["documents", "unrelated_index"], ids=["same-name", "renamed"])
@pytest.mark.parametrize("suffix,ids", [
    pytest.param("", [17, 25, 91], id="ordinary"),
    pytest.param(" WHERE documents MATCH 'sun' ORDER BY rank LIMIT 1", [91], id="ranked"),
])
async def test_granted_report_with_unrelated_module(file_report, tmp_path, module, peer, suffix, ids):
    await check_report(file_report, tmp_path, module, peer, "", suffix, ids)


@pytest.mark.parametrize("module", ["dbstat", "fts3tokenize", "geopoly", "fts3", "fts4"])
@pytest.mark.parametrize("peer,argument_clause", [
    pytest.param("documents", "", id="same-name-no-parentheses"),
    pytest.param("documents", "()", id="same-name-empty-parentheses"),
    pytest.param("unrelated_index", "", id="renamed-no-parentheses"),
])
async def test_granted_report_with_optional_module_arguments(file_report, tmp_path, module, peer, argument_clause):
    await check_report(file_report, tmp_path, module, peer, "", "", [17, 25, 91],
                       declaration=f"USING {module}{argument_clause}")


@pytest.mark.parametrize("declaration", [
    "USING \ufeffdbstat",
    "USING \ufeffdbstat()",
    "USING \ufeff\ufeffdbstat",
    "USING \ufeff dbstat",
    "USING \ufeff dbstat()",
    'USING \ufeff"dbstat"',
    "USING \ufeff[dbstat]",
    "USING /* comment */\ufeff`DBSTAT`",
    "\ufeffUSING \ufeff-- comment\n 'dbstat' \ufeff()",
])
async def test_module_trivia_after_reopen(file_report, tmp_path, declaration):
    await check_report(file_report, tmp_path, "dbstat", "documents", "", "", [17, 25, 91],
                       declaration=declaration)


@pytest.mark.parametrize("spelling,expected", [
    ("db\ufeffstat", "db\ufeffstat"),
    ("dbstat\ufeff", "dbstat\ufeff"),
    ('"\ufeffdbstat"', "\ufeffdbstat"),
    ("[dbstat\ufeff]", "dbstat\ufeff"),
    ("\u00a0dbstat", "\u00a0dbstat"),
])
def test_module_identity_keeps_significant_characters(spelling, expected):
    assert sqlite_virtual_module(f"CREATE VIRTUAL TABLE t USING {spelling}") == expected


@pytest.mark.parametrize("declaration", [
    "USING \ufefffts5",
    "\ufeffUSING \ufeff'FTS5'\ufeff",
    "USING fts5 \ufeff/* before arguments */",
])
async def test_fts_root_trivia_preserves_search_and_ranking(file_report, declaration):
    setup = (
        f"CREATE VIRTUAL TABLE documents {declaration}(body);"
        "INSERT INTO documents(rowid, body) VALUES (17, 'sun other words'), (91, 'sun sun sun');"
        "CREATE VIEW report AS SELECT rowid AS id FROM documents WHERE documents MATCH 'sun' ORDER BY rank LIMIT 1;"
    )
    server, adapter, native = file_report("table", setup_sql=setup, reports=REPORTS)
    policy = server.gateway_runtime.registry.get_config("demo").policy
    async with Client(server) as client:
        await assert_report_entries(client, adapter, policy, REPORTS, native,
                                    {"items": [{"id": 91}], "total": [{"n": 1}]})


@pytest.mark.parametrize("module,suffix", [
    ("fts5(term)", "_content"),
    ("fts5(term)", "_idx"),
    ("rtree(id, low, high)", "_node"),
])
@pytest.mark.parametrize("peer", ["glossary", "other_glossary"])
async def test_fts_root_named_like_an_unrelated_shadow(file_report, tmp_path, module, suffix, peer):
    root = f"glossary{suffix}"
    with closing(sqlite3.connect(tmp_path / "db.sqlite")) as main:
        main.execute(f"CREATE VIRTUAL TABLE {peer} USING {module}")
    setup = (
        f"CREATE VIRTUAL TABLE {root} USING fts5(body);"
        f"INSERT INTO {root}(rowid, body) VALUES (17, 'sun'), (25, 'moon'), (91, 'sun sun');"
        f"CREATE VIEW report AS SELECT rowid AS id FROM {root} WHERE {root} MATCH 'sun';"
    )
    server, adapter, native = file_report("renamed", root=root, setup_sql=setup, reports=REPORTS)
    policy = server.gateway_runtime.registry.get_config("demo").policy
    async with Client(server) as client:
        await assert_report_entries(client, adapter, policy, REPORTS, native,
                                    {"items": [{"id": 17}, {"id": 91}], "total": [{"n": 2}]})
        for table in (f"main.{peer}{suffix}", f"aux.{root}", f"aux.{root}_content"):
            denied = await client.call_tool("query", {"sql": f"SELECT COUNT(*) FROM {table}"})
            assert denied.structured_content["error_code"] == "table_access_denied"


async def test_mixed_shadow_layout_checks_docsize_before_reading(file_report, tmp_path):
    with closing(sqlite3.connect(tmp_path / "db.sqlite")) as main:
        if ("fts4",) not in main.execute("PRAGMA module_list"):
            pytest.skip(f"SQLite {sqlite3.sqlite_version} does not have the fts4 module")
        main.execute("CREATE VIRTUAL TABLE documents USING fts4(term)")
    server, _, truth = file_report("renamed", altered=True)
    assert truth["report-count"] == [(3,)]
    async with Client(server) as client:
        result = await client.call_tool("query", {"sql": "SELECT COUNT(*) AS v FROM aux.report"})
        assert result.structured_content["error_code"] == "virtual_relation_unsupported"


@pytest.mark.parametrize("module", ["fts3", "fts4"])
@pytest.mark.parametrize("peer", ["documents", "unrelated_index"], ids=["same-name", "renamed"])
@pytest.mark.parametrize("options", [
    pytest.param(",columnsize=0", id="without-docsize"),
    pytest.param(",content='',contentless_delete=1", id="contentless-delete"),
])
async def test_granted_matches_with_nondefault_fts5_storage(file_report, tmp_path, module, peer, options):
    await check_report(file_report, tmp_path, module, peer, options, " WHERE documents MATCH 'sun'", [17, 91])
