"""The published query contract describes existing wire and client results."""

import json
import sqlite3
from contextlib import closing

import pytest
from fastmcp import Client
from jsonschema import Draft202012Validator

from sql_safety_executor import create_server, load_config
from sql_safety_executor.core.queries import query
from sql_safety_executor.core.types import NullContext
from sql_safety_executor.mcp.apps import CONTEXT_KEY, RESULT_VIEWER_URI
from tests.test_v38_config import bundle as bundle


@pytest.fixture
def deployment(bundle, tmp_path, apps):
    main, connections, _, save = bundle
    main["apps"] = {"enabled": apps}
    main["limits"] = {"result_rows": 2, "result_chars": 256, "sql_chars": 256}
    connections["connections"]["demo"]["read"] = {"mode": "allowlist", "tables": ["orders"]}
    with closing(sqlite3.connect(tmp_path / "db.sqlite")) as db:
        db.executescript("""
            CREATE TABLE orders(id INTEGER, amount INTEGER);
            INSERT INTO orders VALUES (1, 9007199254740993), (2, NULL), (3, -9007199254740993);
        """)
    server = create_server(load_config(save()))
    yield server
    server.gateway_runtime.close()


@pytest.mark.parametrize("mode", ["auto", "legacy"])
@pytest.mark.parametrize("apps", [False, True])
async def test_query_schema_and_original_results(deployment, mode, apps):
    async with Client(deployment, mode=mode) as client:
        tools = {tool.name: tool for tool in await client.list_tools()}
        tool = tools["query"]
        ui = (tool.meta or {}).get("ui")
        if apps:
            assert ui["visibility"] == ["model"] and ui["resourceUri"] == RESULT_VIEWER_URI
        else:
            assert ui is None
        schema = tool.output_schema
        assert schema["type"] == "object"
        Draft202012Validator.check_schema(schema)
        validator = Draft202012Validator(schema)

        async def read(sql):
            result = await client.call_tool("query", {"sql": sql, "connection_id": "demo"})
            assert not result.is_error and CONTEXT_KEY not in result.meta
            body = result.structured_content
            validator.validate(body)
            assert result.data == body == json.loads(result.content[0].text)
            assert body["connection_id"] == "demo" and body["db_type"] == "sqlite"
            assert body["query"] == sql and body["success"] == result.meta["success"]
            return body

        exact = await read("SELECT amount FROM orders WHERE id <> 2 ORDER BY id")
        assert exact["data"] == [
            {"amount": {"$type": "integer", "value": "9007199254740993"}},
            {"amount": {"$type": "integer", "value": "-9007199254740993"}},
        ]
        assert exact["success"] and exact["row_count"] == exact["total_rows"] == 2
        assert exact["truncated"] is False and exact["truncation_note"] is None
        tagged = await read("SELECT 1e999 AS n, X'00FF' AS bytes")
        assert tagged["data"] == [{
            "n": {"$type": "float", "value": "Infinity"},
            "bytes": {"$type": "binary", "encoding": "base64", "data": "AP8="},
        }]
        null = await read("SELECT SUM(amount) AS amount FROM orders WHERE id = 2")
        assert null["data"] == [{"amount": None}] and null["row_count"] == 1
        empty = await read("SELECT amount FROM orders WHERE id = 4")
        assert empty["data"] == [] and empty["row_count"] == empty["total_rows"] == 0
        assert not empty["truncated"]

        partial = await read("SELECT id FROM orders ORDER BY id")
        assert partial["data"] == [{"id": 1}, {"id": 2}]
        assert partial["row_count"] == 2 and partial["total_rows"] == 3
        assert partial["truncated"] and partial["truncation_reason"] == "row_limit"
        wide = await read("SELECT printf('%.*c', 512, 'x') AS payload")
        assert wide["data"] == [] and wide["row_count"] == 0 and wide["total_rows"] == 1
        assert wide["truncated"] and wide["truncation_reason"] == "char_limit"
        both = await read("SELECT id, printf('%.*c', 512, 'x') AS payload FROM orders ORDER BY id")
        assert both["total_rows"] == 3 and both["row_count"] == 0
        assert both["truncated"] and both["truncation_reason"] == "row_limit+char_limit"

        for sql, code in [
            ("SELECT * FROM private_table", "table_access_denied"),
            ("SELECT absent FROM orders", "unknown_column"),
            ("SELECT 1 AS n, 2 AS n", "duplicate_result_columns"),
        ]:
            failed = await read(sql)
            assert failed["success"] is False and failed["error_code"] == code
            assert failed["error"] and {"data", "row_count", "total_rows"}.isdisjoint(failed)
            assert not validator.is_valid({**failed, "data": []})
            for key in ("error_code", "error", "success", "connection_id", "db_type"):
                assert not validator.is_valid({k: v for k, v in failed.items() if k != key})

        # Parameter and routing errors remain tool errors outside structuredContent.
        long_sql = "SELECT 1" + " " * 256
        for args in [{"sql": "SELECT 1", "connection_id": "absent"}, {"sql": long_sql}]:
            error = await client.call_tool("query", args, raise_on_error=False)
            assert error.is_error and error.structured_content is None
        direct = await query(deployment.gateway_runtime, long_sql, NullContext())
        assert direct.structured_content["error_code"] == "sql_too_long"
        assert "query" not in direct.structured_content
        validator.validate(direct.structured_content)

        for key in ("connection_id", "db_type", "query", "data", "row_count", "total_rows",
                    "success", "truncated", "truncation_note", "truncation_reason"):
            assert not validator.is_valid({k: v for k, v in partial.items() if k != key})
        assert not validator.is_valid({**exact, "row_count": -1})
        assert not validator.is_valid({**exact, "data": [None]})
        assert not validator.is_valid({**exact, "error_code": "unexpected"})
