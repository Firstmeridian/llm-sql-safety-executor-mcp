"""Controls for the synthetic Skill discovery comparison. No timing thresholds."""
from hashlib import sha256

import pytest

from scripts.validation import skill_discovery as study
from sql_safety_executor import create_server, load_config


def test_matching_requires_one_executable_report_with_the_right_parameter_meaning():
    def report(name, basis):
        return {"name": name, "type": "query", "executable": True, "params": {
            "period": {"description": f"{basis}（YYYY-MM）", "type": "str", "required": True}}}

    billing, payment = report("same-a", "开单月"), report("same-b", "付款月")
    assert study.choose([billing, payment]) == study.choose([payment, billing]) == "same-b"
    assert study.choose([billing]) is None
    assert study.choose([payment, report("same-c", "付款月")]) is None
    assert study.choose([payment, {**billing, "params": {}}]) is None
    assert study.choose([{**payment, "executable": False}]) is None


@pytest.mark.parametrize("change", [
    {"connection_id": "west"}, {"skill_name": "orders-report-01"}, {"truncated": True},
    {"data": [{"order_count": 2, "value_cents": 1150}]},
    {"data": [{"order_count": 2, "value_cents": 1650.0}]}, {"data": []},
])
def test_delivery_requires_correct_source_complete_data_and_integer_cents(change):
    receipt = {"success": True, "connection_id": "east", "db_type": "sqlite",
               "skill_name": "orders-report-02", "row_count": 1, "total_rows": 1, "truncated": False,
               "data": [{"order_count": 2, "value_cents": 1650}]}
    assert study.delivered(receipt)
    assert not study.delivered({**receipt, **change})


@pytest.mark.parametrize("readiness", [True, False])
async def test_real_mcp_discovery_and_failure_paths(tmp_path, readiness):
    server = create_server(load_config(study.fixture(tmp_path, readiness)))
    from fastmcp import Client

    receipts = {}
    async with Client(server, mode="auto") as client:
        async def run(plan, alias="east"):
            trace = study.Trace(client, server.gateway_runtime, alias, receipts)
            return await study.follow(trace, plan)

        default = await run("default")
        execution = await run("execution")
        filtered = await run("full_filtered")
        assert default["utf8_bytes"] > execution["utf8_bytes"] > filtered["utf8_bytes"]
        for path, calls in ((default, 4), (execution, 4), (filtered, 2)):
            assert path["outcome"] == "delivered" and path["selected"] == "orders-report-02"
            assert len(path["calls"]) == calls and path["business_reads"] == 1
            assert path["readiness_probes"] == (calls if readiness else 0)
            for call in path["calls"]:
                text = receipts[call["receipt_sha256"]]
                assert sha256(text.encode()).hexdigest() == call["receipt_sha256"]
                assert len(text) == call["chars"] and len(text.encode()) == call["utf8_bytes"]

        limited = await run("summary_only")
        assert limited["outcome"] == "ambiguous" and limited["business_reads"] == 0
        for alias, code in (("missing", "unknown_table"), ("offline", "database_connection_failed")):
            failed = await run("full_filtered", alias)
            if readiness:
                assert failed["outcome"] == "unavailable" and failed["business_reads"] == 0
            else:
                assert failed["outcome"] == "execution_failed" and failed["code"] == code
                assert failed["business_reads"] == 1
    assert not (tmp_path / "absent").exists()
