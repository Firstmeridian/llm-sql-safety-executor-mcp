"""Offline checks on the release evidence rules. No live MySQL claims here."""
from contextlib import nullcontext
from copy import deepcopy
import gzip
import json
from types import SimpleNamespace

import pytest

from scripts.validation import release_gate
from scripts.validation.mysql_reports import (
    EXPECTED, QUERIES, REFUSALS, SAMPLES, SKILL, TABLES, read_cases, report_cases,
)
from scripts.validation.release_gate import check_artifact


@pytest.mark.parametrize("modes", [None, (), ("ANSI_QUOTES", "STRICT_TRANS_TABLES")])
@pytest.mark.parametrize("transport", ["inprocess", "stdio"])
async def test_synthetic_clients_preserve_selected_sql_mode(monkeypatch, modes, transport):
    """Read the temporary client TOML without opening a socket or starting MCP."""
    import fastmcp
    import fastmcp.client.transports
    from pydantic import SecretStr
    import sql_safety_executor as product
    from scripts.validation import stabilization_mysql_reads as reads

    def server(config):
        return SimpleNamespace(config=config, gateway_runtime=SimpleNamespace(close=lambda: None))

    def stdio(*, args, **kwargs):
        return server(product.load_config(args[-1]))

    class OfflineClient:
        def __init__(self, target, **kwargs):
            self.config = target.config

        async def __aenter__(self):
            return self.config

        async def __aexit__(self, *args):
            pass

    monkeypatch.setattr(product, "create_server", server)
    monkeypatch.setattr(fastmcp, "Client", OfflineClient)
    monkeypatch.setattr(fastmcp.client.transports, "StdioTransport", stdio)
    mysql = SimpleNamespace(mysql_host="fixture.invalid", mysql_user="fixture",
                            mysql_password=SecretStr("synthetic"), mysql_sql_mode=modes)
    fixture = SimpleNamespace(config=mysql, schema="test_fixture")
    for aliases, queries in [
        ({"fixture": ["orders"]}, {"ordinary": "SELECT 1"}),
        ({"monthly": ["orders"], "restricted": ["other"]}, None),
    ]:
        async with reads.open_client(fixture, SimpleNamespace(source=None), transport, "auto",
                                     aliases=aliases, queries=queries) as config:
            assert set(config.connections) == set(aliases)
            assert all(c.mysql_sql_mode == modes for c in config.connections.values())


@pytest.mark.parametrize("modes", [None, (), ("ANSI_QUOTES", "STRICT_TRANS_TABLES")])
@pytest.mark.parametrize("section", ["all", "unknown-clients"])
async def test_mutation_clients_preserve_selected_sql_mode(monkeypatch, modes, section):
    """Inspect the client TOML before the in-process/stdio split can start a server."""
    from pydantic import SecretStr
    import sql_safety_executor as product
    from scripts.validation import mysql_writes

    class Inspected(Exception):
        pass

    def inspect(config):
        assert config.connections["fixture"].mysql_sql_mode == modes
        raise Inspected

    monkeypatch.setattr(product, "create_server", inspect)
    mysql = SimpleNamespace(mysql_host="fixture.invalid", mysql_user="fixture",
                            mysql_password=SecretStr("synthetic"), mysql_sql_mode=modes)
    fixture = SimpleNamespace(config=mysql, schema="test_fixture")
    with pytest.raises(Inspected):
        await mysql_writes.clients(fixture, SimpleNamespace(section=section, source=None), {})


def test_native_session_observer_does_not_apply_fixture_modes(monkeypatch):
    from pydantic import SecretStr
    from scripts.validation import mysql_sessions

    queries = []
    cursor = SimpleNamespace(execute=queries.append, fetchone=lambda: ("ONLY_FULL_GROUP_BY",))

    def connect(**settings):
        assert settings["host"] == "fixture.invalid" and settings["database"] == "owned"
        assert "sql_mode" not in settings and "init_command" not in settings
        return nullcontext(SimpleNamespace(cursor=lambda: nullcontext(cursor)))

    monkeypatch.setattr(mysql_sessions.pymysql, "connect", connect)
    config = SimpleNamespace(db_type="mysql", mysql_host="fixture.invalid", mysql_user="fixture",
                             mysql_database="owned", mysql_password=SecretStr("synthetic"),
                             mysql_sql_mode=("ANSI_QUOTES",), connect_timeout_seconds=5,
                             query_timeout_seconds=10)
    assert mysql_sessions.native_inherited_mode(config) == "ONLY_FULL_GROUP_BY"
    assert queries == ["SELECT @@SESSION.sql_mode"]


@pytest.mark.parametrize("text", [None, '{"n":true}', '{"n":2}'])
async def test_text_and_structured_report_must_both_exist_and_agree(text):
    from scripts.validation.stabilization_mysql_reads import call_tool

    async def reply(*args, **kwargs):
        blocks = [] if text is None else [SimpleNamespace(type="text", text=text)]
        return SimpleNamespace(is_error=False, structured_content={"n": 1}, content=blocks)

    with pytest.raises(AssertionError):
        await call_tool(SimpleNamespace(call_tool=reply), "fixture", "query", {})


def report_result(case):
    """Minimal model of the public result, independent of the release assertions."""
    alias, tool, args = case.alias, case.tool, case.arguments
    base = {"connection_id": alias, "success": True}
    if tool in {"list_skills", "get_skill_detail"}:
        skill = {"name": SKILL, "schema_ready": True, "executable": alias == "monthly",
                 "policy_allowed": alias == "monthly"}
        fields = {"skill": skill} if tool == "get_skill_detail" else {"skills": [skill]}
        return dict(base, current_database_type="mysql", schema_check_enabled=True,
                    schema_check_available=True, **fields)
    base["db_type"] = "mysql"
    if tool == "list_tables":
        return dict(base, tables=[], total_tables=0)
    if tool in {"describe_table", "get_table_summary"}:
        return dict(base, table_name="orders", row_count=7, row_count_approximate=False,
                    columns=[{"column_name": "order_date"}, {"column_name": "amount"}])
    if tool == "query":
        base["query"] = args["sql"]
    if tool == "execute_query_skill":
        base["skill_name"] = SKILL
    if alias == "restricted" or "ledger" in args.get("sql", ""):
        return dict(base, success=False, error_code="table_access_denied")
    rows = deepcopy(EXPECTED[case.month])
    return dict(base, data=rows, row_count=len(rows), total_rows=len(rows), truncated=False)


def probe_evidence(runs):
    """Small deterministic fixture with both successful and rejected read packets."""
    oracle = {
        "queries": {
            "ordinary": {"data": [{"n": 7}]},
            "cte": {"data": [{"n": 7}]},
            "generated": {"data": [{"b": 2, "a": 1, "n": 7, "doubled": 14, "shifted": 10}]},
            "binary": {"data": [{"payload": {"$type": "binary", "encoding": "base64", "data": "AP8="}}]},
            "empty": {"data": []},
            "literal-dot": {"data": [{"n": 13}]},
            "literal-space": {"data": [{"n": 17}]},
            "duplicate": {"error_code": "duplicate_result_columns"},
            "oversize": {"data": [], "row_count": 0, "total_rows": 1,
                         "truncated": True, "truncation_reason": "char_limit"},
        },
        "columns": [["b", "int", "NO"], ["a", "int", "NO"]],
        "primary_positions": {"a": 1, "b": 2},
    }
    probes = {}
    for name, sql in QUERIES.items():
        native = oracle["queries"][name]
        if name == "duplicate":
            result = dict(success=False, **native)
        elif name == "oversize":
            result = dict(success=True, **native)
        else:
            n = len(native["data"])
            result = dict(success=True, truncated=False, row_count=n, total_rows=n, **native)
        probes[sql] = result
    skills = {f"probe-{name}": dict(name=f"probe-{name}", executable=True, schema_ready=True)
              for name in QUERIES}
    tables = [{"table_name": t} for t in TABLES]
    columns = [dict(column_name=n, data_type=t, nullable=b, primary_key_position=oracle["primary_positions"][n])
               for n, t, b in oracle["columns"]]
    packets = []
    for tool, args in read_cases():
        result = dict(success=True, connection_id="fixture")
        if tool in ("list_skills", "get_skill_detail"):
            result["current_database_type"] = "mysql"
        else:
            result["db_type"] = "mysql"
        if "table_name" in args:
            result["table_name"] = args["table_name"]
        if tool == "list_skills":
            result["skills"] = list(skills.values())
        elif tool == "get_skill_detail":
            result["skill"] = skills[args["skill_name"]]
        elif tool == "query":
            sql = result["query"] = args["sql"]
            result.update(probes[sql] if sql in probes else dict(success=False, error_code=REFUSALS[sql]))
        elif tool == "execute_query_skill":
            name = result["skill_name"] = args["skill_name"]
            result.update(probes[QUERIES[name.removeprefix("probe-")]])
        elif tool == "sample":
            result.update(data=SAMPLES[args["table_name"]], row_count=1, total_rows=1, truncated=False)
        elif tool == "get_table_summary":
            result.update(row_count=1, row_count_approximate=False)
        elif tool == "describe_table":
            result["columns"] = columns
        elif tool == "list_tables":
            result["tables"] = tables
        elif args["detail_level"] == "full":
            result["schema"] = {name: {} for name in TABLES}
        else:
            result["schema_groups"] = [{"tables": [{"name": name} for name in TABLES],
                                        "primary_key": ["a", "b"]}]
        packets.append(dict(tool=tool, arguments=args, result=deepcopy(result), text_structured_agree=True))
    assert len(packets) == 32
    original = [dict(transport=run["transport"], mode=run["mode"], **deepcopy(packet))
                for run in runs for packet in packets]
    return original, oracle


SESSION_PAIRS = ("initial_pair", "after_retirement_pair", "after_idle_pair", "after_rebuild_pair")


def evidence():
    calls = [{"connection_id": case.alias, "tool": case.tool, "arguments": case.arguments,
              "result": report_result(case)} for case in report_cases()]
    assert len(calls) == 16
    runs = [{"transport": transport, "mode": mode, "protocol": mode, "calls": deepcopy(calls)}
            for transport in ("inprocess", "stdio") for mode in ("auto", "legacy")]
    profiles = []
    for explicit in (False, True):
        contract = (["ANSI_QUOTES", "NO_BACKSLASH_ESCAPES", "NO_ENGINE_SUBSTITUTION", "STRICT_TRANS_TABLES"]
                    if explicit else ["ONLY_FULL_GROUP_BY", "STRICT_TRANS_TABLES"])
        pairs = {key: [contract, contract] for key in SESSION_PAIRS}
        marker = 17 if explicit else "n"
        profiles.append(dict(explicit=explicit, passed=True, contract=contract,
                             idle_quoted_value=marker, rebuild_quoted_value=marker, **pairs))
    original, oracle = probe_evidence(runs)
    return {"passed": True, "calls": original, "oracle": oracle, "disposable_schema_removed": True,
            "transactional_business_truth_unchanged": True, "sessions": profiles,
            "native_inherited_mode": "STRICT_TRANS_TABLES,ONLY_FULL_GROUP_BY",
            "report_runs": runs, "report_schema_removed": True, "report_ledger_unchanged": True,
            "report_server": {"version": "test"}}


@pytest.mark.parametrize("native,contract,sentinel", [
    ("", [], "n"), ("ANSI_QUOTES,STRICT_TRANS_TABLES", ["ANSI_QUOTES", "STRICT_TRANS_TABLES"], 17),
])
def test_release_accepts_empty_or_quoted_inherited_sessions(native, contract, sentinel):
    data = evidence()
    data["native_inherited_mode"] = native
    profile = data["sessions"][0]
    profile.update(contract=contract, idle_quoted_value=sentinel, rebuild_quoted_value=sentinel)
    for key in SESSION_PAIRS:
        profile[key] = [contract, contract]
    check_artifact("mysql_reads", data)


@pytest.mark.parametrize("explicit,key,wrong", [
    (True, "after_rebuild_pair", "second-session"),
    (False, "after_rebuild_pair", None),
    (False, "rebuild_quoted_value", 17),
    (True, "rebuild_quoted_value", 17.0),
    (True, "rebuild_quoted_value", None),
])
def test_rebuilt_engine_requires_new_session_evidence(explicit, key, wrong):
    """The original cached contract and idle-pool evidence stay correct."""
    data = evidence()
    profile = data["sessions"][int(explicit)]
    if wrong is None:
        profile.pop(key)
    elif wrong == "second-session":
        # ANSI_QUOTES still works. Only the second session lost one other mode.
        profile[key][1] = profile["contract"][:-1]
    else:
        profile[key] = wrong
    with pytest.raises((AssertionError, KeyError)):
        check_artifact("mysql_reads", data)


def test_release_summarizes_original_calls_separately_from_view_reports(tmp_path, monkeypatch):
    data = dict(evidence(), resources={"product.py": "current"})
    (tmp_path / "mysql_reads.json.gz").write_bytes(gzip.compress(json.dumps(data).encode()))
    monkeypatch.setattr(release_gate.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0))
    report = {"checks": {}, "fingerprint": {"runtime": data["resources"]}}
    release_gate.execute("mysql_reads", ["not-executed"], tmp_path, report, {})
    actual = report["checks"]["mysql_reads"]
    assert actual["status"] == "passed" and actual["server"] == data["report_server"]
    assert (actual["calls"], actual["report_calls"], actual["session_profiles"]) == (128, 64, 2)


def test_mysql_task_evidence_must_match_installed_product(tmp_path, monkeypatch):
    data = dict(evidence(), resources={"product.py": "stale"})
    (tmp_path / "mysql_reads.json.gz").write_bytes(gzip.compress(json.dumps(data).encode()))
    monkeypatch.setattr(release_gate.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0))
    report = {"checks": {}, "fingerprint": {"runtime": {"product.py": "current"}}}
    with pytest.raises(AssertionError, match="Artifact product identity"):
        release_gate.execute("mysql_reads", ["not-executed"], tmp_path, report, {})


@pytest.mark.parametrize("fault", [
    "missing-original-result", "incorrect-original-result", "bool-order-count",
    "bool-row-count", "bool-total-rows", "numeric-success", "numeric-explicit",
    "incorrect-original-row", "incorrect-original-refusal", "incorrect-original-row-type",
    "altered-all-transports", "incorrect-sample", "bool-month",
    "duplicate-input", "unpaired-input", "duplicate-transport", "duplicate-protocol", "missing-response", "swapped-alias",
    "unready-view", "missing-base-denial", "wrong-report-query", "missing-report-result",
    "missing-null-order", "rounded-down", "null-as-zero", "empty-as-null", "denial-as-empty",
    "stale-sql-mode", "reused-session", "changed-ledger", "unverified-cleanup",
    "missing-native-mode", "wrong-inherited-contract", "partial-explicit-contract",
])
def test_incomplete_or_incorrect_mysql_evidence_cannot_pass(fault):
    data = evidence()
    runs = data["report_runs"]
    calls = runs[0]["calls"]
    if fault == "missing-original-result":
        data["calls"][1].pop("result")
    elif fault == "incorrect-original-result":
        data["calls"][1]["result"]["success"] = False
    elif fault == "bool-order-count":
        calls[8]["result"]["data"][1]["order_count"] = True
    elif fault == "bool-row-count":
        calls[10]["result"]["row_count"] = True
    elif fault == "bool-total-rows":
        calls[12]["result"]["total_rows"] = False
    elif fault == "numeric-success":
        calls[8]["result"]["success"] = 1
    elif fault == "numeric-explicit":
        data["sessions"][1]["explicit"] = 1
    elif fault == "incorrect-original-row":
        data["calls"][1]["result"]["data"][0]["n"] = 8
    elif fault == "incorrect-original-refusal":
        data["calls"][31]["result"]["error_code"] = "table_access_denied"
    elif fault == "incorrect-original-row-type":
        data["calls"][2]["result"]["row_count"] = True
    elif fault == "altered-all-transports":
        for call in data["calls"][1::32]:
            call["arguments"]["sql"] = call["result"]["query"] = "SELECT 7 AS n"
    elif fault == "incorrect-sample":
        data["calls"][21]["result"]["data"][0]["id"] = True
    elif fault == "bool-month":
        calls[9]["arguments"]["params"]["month"] = True
    elif fault == "duplicate-input":
        data["calls"][0] = deepcopy(data["calls"][1])
    elif fault == "unpaired-input":
        data["calls"][0]["arguments"]["sql"] = "SELECT 123"
    elif fault == "duplicate-transport":
        runs[-1] = deepcopy(runs[0])
    elif fault == "duplicate-protocol":
        runs[-1]["protocol"] = runs[0]["protocol"]
    elif fault == "missing-response":
        calls.pop()
    elif fault == "swapped-alias":
        calls[-1]["result"]["connection_id"] = "monthly"
    elif fault == "unready-view":
        calls[1]["result"]["skill"]["schema_ready"] = False
    elif fault == "missing-base-denial":
        calls[7] = deepcopy(calls[8])
    elif fault == "wrong-report-query":
        calls[8]["result"]["query"] = calls[10]["arguments"]["sql"]
    elif fault == "missing-report-result":
        calls[8].pop("result")
    elif fault == "missing-null-order":
        calls[8]["result"]["data"][0]["order_count"] = 2
    elif fault == "rounded-down":
        calls[9]["result"]["data"][0]["avg_order_value"] = "10.01"
    elif fault == "null-as-zero":
        calls[11]["result"]["data"][0]["revenue"] = "0.00"
    elif fault == "empty-as-null":
        calls[12]["result"]["data"] = None
    elif fault == "denial-as-empty":
        calls[-1]["result"]["row_count"] = 0
    elif fault == "stale-sql-mode":
        data["sessions"][1]["after_idle_pair"] = [[], []]
    elif fault == "reused-session":
        data["sessions"][1]["idle_quoted_value"] = "n"
    elif fault == "missing-native-mode":
        data.pop("native_inherited_mode")
    elif fault in {"wrong-inherited-contract", "partial-explicit-contract"}:
        # Every adapter observation agrees, including the quoted sentinel. Only
        # an independent expectation can reveal that a mode was silently lost.
        profile = data["sessions"][int(fault == "partial-explicit-contract")]
        contract = profile["contract"][:-1]
        profile["contract"] = contract
        for key in SESSION_PAIRS:
            profile[key] = [contract, contract]
    elif fault == "changed-ledger":
        data["report_ledger_unchanged"] = False
    elif fault == "unverified-cleanup":
        data["report_schema_removed"] = False
    with pytest.raises((AssertionError, ValueError)):
        check_artifact("mysql_reads", data)
