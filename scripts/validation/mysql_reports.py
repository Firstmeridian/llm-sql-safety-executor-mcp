"""Live MySQL monthly report and release evidence for an owned, empty schema."""

from datetime import date
from decimal import Decimal
import json
from pathlib import Path
import shutil
from typing import NamedTuple

SKILL = "sample-monthly-sales-report"
# A wrong row count, month, view predicate, rounding rule or NULL handling must
# change the expected result. Neither the product nor the SQL template computes it.
EXPECTED = {
    1: [
        {"date": "2026-01-01", "order_count": 3, "revenue": "20.03", "avg_order_value": "10.02"},
        {"date": "2026-01-31", "order_count": 1, "revenue": "0.00", "avg_order_value": "0.00"},
    ],
    2: [{"date": "2026-02-01", "order_count": 1, "revenue": None, "avg_order_value": None}],
    3: [],
}
REPORT_QUERY = """SELECT DATE(order_date) AS date, COUNT(*) AS order_count,
    SUM(amount) AS revenue, ROUND(AVG(amount), 2) AS avg_order_value
    FROM orders WHERE order_date >= '2026-{month:02d}-01'
    AND order_date < '2026-{until:02d}-01'
    GROUP BY DATE(order_date) ORDER BY DATE(order_date)"""


def prepare_reports(fixture):
    with fixture.connect(autocommit=True) as db, db.cursor() as cur:
        cur.execute("""CREATE TABLE ledger (
            id INT PRIMARY KEY, order_date DATETIME(6) NOT NULL, amount DECIMAL(19,2), visible BOOL NOT NULL
        ) ENGINE=InnoDB""")
        cur.execute("""INSERT INTO ledger VALUES
            (1, '2025-01-01', 700.00, TRUE),
            (2, '2026-01-01 00:00:00', 10.01, TRUE),
            (3, '2026-01-01 12:00:00', NULL, TRUE),
            (4, '2026-01-01 19:00:00', 10.02, TRUE),
            (5, '2026-01-31 23:59:59.999999', 0.00, TRUE),
            (6, '2026-02-01', NULL, TRUE),
            (7, '2026-03-15', 999.99, FALSE),
            (8, '2026-04-01', 800.00, TRUE)""")
        cur.execute("""CREATE SQL SECURITY INVOKER VIEW orders AS
            SELECT order_date, amount FROM ledger WHERE visible = TRUE""")
        cur.execute("CREATE TABLE other (id INT PRIMARY KEY) ENGINE=InnoDB")
        cur.execute("SELECT VERSION(), @@SESSION.sql_mode, @@lower_case_table_names")
        version, modes, casing = cur.fetchone()
        for month, rows in EXPECTED.items():
            cur.execute(REPORT_QUERY.format(month=month, until=month + 1))
            assert cur.fetchall() == tuple((
                date.fromisoformat(r["date"]), r["order_count"],
                Decimal(r["revenue"]) if r["revenue"] is not None else None,
                Decimal(r["avg_order_value"]) if r["avg_order_value"] is not None else None,
            ) for r in rows)
        return {"version": version, "session_modes": modes, "lower_case_table_names": casing}


def ledger_rows(fixture):
    with fixture.connect(autocommit=True) as db, db.cursor() as cur:
        cur.execute("SELECT id, order_date, amount, visible FROM ledger ORDER BY id")
        return cur.fetchall()


def install_report(root):
    # Install just the reviewed source pair. Ignore local caches or other Skills.
    source = Path(__file__).resolve().parents[2] / "skills" / SKILL
    target = root / "skills" / SKILL
    target.mkdir(parents=True)
    for name in ("skill_def.md", "query.sql"):
        shutil.copyfile(source / name, target / name)


class Case(NamedTuple):
    alias: str
    tool: str
    arguments: dict
    month: int | None = None
    denied: bool = False


def report_cases():
    for alias in ("monthly", "restricted"):
        yield Case(alias, "list_skills", {"detail_level": "full", "available_only": False})
        yield Case(alias, "get_skill_detail", {"skill_name": SKILL, "detail_level": "full"})
    yield Case("monthly", "list_tables", {})
    yield Case("monthly", "describe_table", {"table_name": "orders"})
    yield Case("monthly", "get_table_summary", {"table_name": "orders", "exact_count": True})
    yield Case("monthly", "query", {"sql": "SELECT COUNT(*) AS n FROM ledger"}, denied=True)
    for alias, months in (("monthly", EXPECTED), ("restricted", [1])):
        for month in months:
            query = {"sql": REPORT_QUERY.format(month=month, until=month + 1)}
            skill = {"skill_name": SKILL, "params": {"year": 2026, "month": month}}
            yield Case(alias, "query", query, month, denied=alias == "restricted")
            yield Case(alias, "execute_query_skill", skill, month, denied=alias == "restricted")


# One case list drives both the live client and the offline release gate.
# The expected values come from the independent native fixture observations.
TABLES = ("orders", "facts", "blobs", "wide", "order.data", "order data")
QUERIES = {
    "ordinary": "SELECT n FROM facts",
    "cte": "WITH chosen AS(SELECT n FROM facts) SELECT n FROM chosen",
    "generated": "SELECT b,a,n,doubled,shifted FROM facts",
    "binary": "SELECT payload FROM blobs",
    "empty": "SELECT payload FROM blobs WHERE id<0",
    "literal-dot": "SELECT n FROM `order.data`",
    "literal-space": "SELECT n FROM `order data`",
    "duplicate": "SELECT 7 AS n,99 AS n",
    "oversize": "SELECT payload FROM wide",
}
SAMPLES = {
    "blobs": [{"id": 1, "payload": {"$type": "binary", "encoding": "base64", "data": "AP8="}}],
    "order.data": [{"n": 13}],
    "order data": [{"n": 17}],
}
REFUSALS = {
    "SELECT n FROM audit_log": "table_access_denied",
    "SELECT SLEEP(0)": "expensive_function_denied",
    "UPDATE orders SET n=99": "read_only_required",
}


def read_cases():
    yield "list_skills", {"detail_level": "full"}
    for name, sql in QUERIES.items():
        yield "query", {"sql": sql}
        yield "execute_query_skill", {"skill_name": "probe-" + name, "params": {}}
    for name in ("binary", "literal-dot"):
        yield "get_skill_detail", {"skill_name": "probe-" + name}
    for table in SAMPLES:
        yield "sample", {"table_name": table, "limit": 1}
    yield "get_table_summary", {"table_name": "facts", "exact_count": True}
    yield "describe_table", {"table_name": "facts"}
    yield "list_tables", {}
    yield "get_full_schema", {"detail_level": "full"}
    yield "get_full_schema", {"detail_level": "compact"}
    for sql in REFUSALS:
        yield "query", {"sql": sql}


def canonical(value):
    """JSON number and boolean types matter, including inside nested rows."""
    return json.dumps(value, sort_keys=True, allow_nan=False)


def _check_rows(result, rows, *, truncated=False):
    assert result["success"] is True and canonical(result["data"]) == canonical(rows)
    assert type(result["row_count"]) is int and result["row_count"] == len(rows)
    assert type(result["total_rows"]) is int
    assert result["total_rows"] == (1 if truncated else len(rows))
    assert result["truncated"] is truncated
    if truncated:
        # The one wide row exceeds the configured character limit.
        assert result["truncation_reason"] == "char_limit"


def _check_refusal(result, code):
    assert result["success"] is False and result["error_code"] == code
    assert not {"data", "row_count", "total_rows"}.intersection(result)


def _check_probe(tool, args, result, oracle):
    assert result.get("connection_id") == "fixture"
    if tool in ("list_skills", "get_skill_detail"):
        assert result["success"] is True and result["current_database_type"] == "mysql"
        skills = result["skills"] if tool == "list_skills" else [result["skill"]]
        names = (["probe-" + name for name in QUERIES] if tool == "list_skills"
                 else [args["skill_name"]])
        assert sorted(s["name"] for s in skills) == sorted(names)
        assert all(s["executable"] is True and s["schema_ready"] is True for s in skills)
        return
    assert result["db_type"] == "mysql"
    if tool in ("query", "execute_query_skill"):
        if tool == "query":
            sql = args["sql"]
            assert result["query"] == sql
            if sql in REFUSALS:
                _check_refusal(result, REFUSALS[sql])
                return
            name = next(key for key, value in QUERIES.items() if value == sql)
        else:
            assert result["skill_name"] == args["skill_name"]
            name = args["skill_name"].removeprefix("probe-")
        native = oracle["queries"][name]
        if name == "duplicate":
            assert native["error_code"] == "duplicate_result_columns"
            _check_refusal(result, native["error_code"])
        else:
            _check_rows(result, native["data"], truncated=name == "oversize")
        return
    assert result["success"] is True
    if "table_name" in args:
        assert result["table_name"] == args["table_name"]
    if tool == "sample":
        _check_rows(result, SAMPLES[args["table_name"]])
    elif tool == "get_table_summary":
        assert type(result["row_count"]) is int and result["row_count"] == 1
        assert result["row_count_approximate"] is False
    elif tool == "describe_table":
        columns = result["columns"]
        assert [[c["column_name"], c["data_type"], c["nullable"]] for c in columns] == oracle["columns"]
        positions = {c["column_name"]: c["primary_key_position"]
                     for c in columns if "primary_key_position" in c}
        assert canonical(positions) == canonical(oracle["primary_positions"])
    elif tool == "list_tables":
        assert sorted(t["table_name"] for t in result["tables"]) == sorted(TABLES)
    elif tool == "get_full_schema" and args["detail_level"] == "full":
        assert set(result["schema"]) == set(TABLES)
    else:
        assert tool == "get_full_schema" and args["detail_level"] == "compact"
        actual = {t["name"]: g for g in result["schema_groups"] for t in g["tables"]}
        assert set(actual) == set(TABLES) and actual["facts"]["primary_key"] == ["a", "b"]


def check_read_calls(calls, oracle):
    """Require all 32 original inputs and their results on every transport and mode."""
    expected = {(tool, canonical(args)) for tool, args in read_cases()}
    assert len(expected) == 32 and len(calls) == 128
    groups = {(t, m): expected.copy() for t in ("inprocess", "stdio") for m in ("auto", "legacy")}
    for call in calls:
        key = call["transport"], call["mode"]
        assert key in groups and call["text_structured_agree"] is True
        tool, args = call["tool"], call["arguments"]
        request = (tool, canonical(args))
        assert request in groups[key], (key, tool, "missing or duplicate input")
        groups[key].remove(request)
        result = call.get("result")
        assert isinstance(result, dict)
        _check_probe(tool, args, result, oracle)
    assert not any(groups.values())


def check_report_runs(runs):
    """Validate the complete request/answer sequence, including negative controls."""
    pairs = {(transport, mode) for transport in ("inprocess", "stdio") for mode in ("auto", "legacy")}
    assert len(runs) == len(pairs)
    assert {(run["transport"], run["mode"]) for run in runs} == pairs
    assert all(isinstance(run["protocol"], str) and run["protocol"] for run in runs)
    assert len({(run["mode"], run["protocol"]) for run in runs}) == 2
    assert len({run["protocol"] for run in runs}) == 2
    for run in runs:
        assert len(run["calls"]) == 16
        for case, call in zip(report_cases(), run["calls"], strict=True):
            alias, tool, arguments, month, denied = case
            assert (call["connection_id"], call["tool"]) == (alias, tool)
            assert canonical(call["arguments"]) == canonical(arguments)
            result = call.get("result")
            assert isinstance(result, dict) and result.get("connection_id") == alias
            granted = alias == "monthly"
            if tool in ("list_skills", "get_skill_detail"):
                assert result["success"] is True
                assert result["schema_check_enabled"] is True and result["schema_check_available"] is True
                assert result["current_database_type"] == "mysql"
                if tool == "list_skills":
                    [skill] = result["skills"]
                else:
                    skill = result["skill"]
                assert skill["name"] == SKILL and skill["schema_ready"] is True
                assert skill["policy_allowed"] is granted and skill["executable"] is granted
                continue
            assert result["db_type"] == "mysql"
            if tool == "query":
                assert result["query"] == arguments["sql"]
            if tool == "execute_query_skill":
                assert result["skill_name"] == SKILL
            if tool == "list_tables":
                # Broad discovery lists BASE TABLEs. Only the view is granted.
                assert result["success"] is True and result["tables"] == []
                assert type(result["total_tables"]) is int and result["total_tables"] == 0
            elif tool in ("describe_table", "get_table_summary"):
                assert result["success"] is True and result["table_name"] == "orders"
                assert [c["column_name"] for c in result["columns"]] == ["order_date", "amount"]
                if tool == "get_table_summary":
                    assert type(result["row_count"]) is int and result["row_count"] == 7
                    assert result["row_count_approximate"] is False
            elif denied:
                _check_refusal(result, "table_access_denied")
            else:
                _check_rows(result, EXPECTED[month])
