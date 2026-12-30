"""Expose fixtures that would pass even when the caller chooses a wrong answer."""
from contextlib import closing
from dataclasses import replace
import json
import sqlite3

import pytest

from scripts.validation import agent_daily as study
from scripts.validation.agent_eval import heldout, scoring


SQL = """SELECT date(order_date) AS date, COUNT(*) AS order_count,
 COALESCE(SUM(total_amount),0) AS revenue, ROUND(AVG(total_amount),2) AS avg_order_value
 FROM orders WHERE order_date >= '2026-12-01' AND order_date < '2027-01-01'
 GROUP BY date(order_date) ORDER BY date"""


def test_same_prompt_data_and_expected_answer_except_for_routing_instruction():
    first, second = (study.pair(order) for order in study.ORDERS)
    assert list(first) == list(reversed(second)) == ["daily-natural", "daily-registered"]
    original = heldout.TASKS["close-daily"]
    left, right = first.values()
    assert left.prompt == original.prompt
    assert right.prompt == original.prompt.replace(original.request, f"{original.request} {study.ROUTE}")
    assert left.mode == "natural" and right.mode == "registered"
    assert left.answer == original.answer == right.answer
    assert left.reference() == original.reference() == right.reference()
    assert first == second and first.keys().isdisjoint(heldout.TASKS)
    with pytest.raises(ValueError):
        study.pair("unknown")


def test_default_run_is_offline_and_uses_december_data(monkeypatch):
    async def capture(args, *, caller_tasks):
        assert args.heldout and args.runner == "control" and not args.budget_usd
        assert caller_tasks == study.pair("registered-first")
        return 0

    monkeypatch.setattr(study.runner, "main", capture)
    assert study.main(["--wheel", "demo.whl", "--output", "run", "--variant", "registered-first"]) == 0


def test_aggregate_and_registered_template_distinguish_unknown_from_zero(tmp_path):
    task = heldout.TASKS["close-daily"]
    heldout.create_fixture(tmp_path, task)
    args = task.reference()[1]
    template = (tmp_path / "skills" / args["skill_name"] / "query.sql").read_text()
    expected = (("2026-12-01", 3, 149, 74.5), ("2026-12-22", 1, 0, None), ("2026-12-31", 1, 0, 0.0))
    with closing(sqlite3.connect(tmp_path / "demo.db")) as db:
        assert tuple(db.execute(SQL)) == tuple(db.execute(template, args["params"])) == task.rows == expected
        assert tuple(db.execute(SQL.replace("COUNT(*)", "COUNT(total_amount)")))[1][1] == 0
        assert tuple(db.execute(SQL.replace("AVG(total_amount)", "AVG(COALESCE(total_amount,0))")))[1][-1] == 0


def test_empty_web_orders_requires_correct_channel_and_a_real_read(tmp_path):
    task = heldout.TASKS["close-unpriced"]
    heldout.create_fixture(tmp_path, task)
    assert not scoring.grade(task, json.dumps(task.answer), [], [])["passed"]
    with closing(sqlite3.connect(tmp_path / "demo.db")) as db:
        assert tuple(db.execute(task.sql)) == ()
        db.execute("UPDATE orders SET channel = 'web' WHERE id = 305")
        assert tuple(db.execute(task.sql)) == ((305, "2026-11-01 14:45:00"),)
        assert tuple(db.execute(task.sql.replace("IS NULL", "= NULL"))) == ()


def test_equal_final_numbers_alone_do_not_prove_the_source_or_column_mapping():
    task = heldout.TASKS["close-daily"]
    data = [dict(zip(task.columns, row)) for row in task.rows]
    body = dict(data=data, success=True, truncated=False, connection_id=task.alias, row_count=3, total_rows=3)
    call = dict(body=body, tool="query", args=dict(sql=SQL, connection_id=task.alias), turn=1)
    assert scoring._receipt(task, call)
    assert not scoring._receipt(replace(task, alias="other"), call)
    assert not scoring._receipt(task, dict(call, body=dict(body, data=list(reversed(data)))))
    assert not scoring._receipt(task, dict(call, body=dict(body, truncated=True)))
    alternative = [dict(zip(("date", "n", "revenue", "avg_order_value"), row)) for row in task.rows]
    assert not scoring._receipt(task, dict(call, body=dict(body, data=alternative)))


def test_only_the_registered_arm_requires_a_monthly_call():
    left, right = study.pair("natural-first").values()
    body = dict(data=[dict(zip(left.columns, row)) for row in left.rows],
                success=True, truncated=False, connection_id="demo", row_count=3, total_rows=3)

    def measure(case, tool, args, response):
        call = dict(body=response, tool=tool, args=args, turn=1)
        events = [dict(call_id=1, tool_name=tool, event="tool_call_started"),
                  dict(call_id=1, tool_name=tool, event="tool_call_finished", success=True, connection_id="demo")]
        return scoring.grade(case, json.dumps(case.answer), [call], events)

    sql = dict(sql=SQL, connection_id=left.alias)
    assert measure(left, "query", sql, body)["passed"]
    restricted = measure(right, "query", sql, body)
    assert restricted["answer_correct"] and not restricted["followed"] and not restricted["passed"]
    tool, args = left.reference()
    for case in (left, right):
        assert measure(case, tool, args, dict(body, skill_name=args["skill_name"]))["passed"]


@pytest.mark.asyncio
async def test_both_public_routes_deliver_the_same_december_close(tmp_path):
    from fastmcp import Client
    from scripts.validation.agent_eval.runners import Trace, invoke
    from sql_safety_executor import create_server, load_config

    task = heldout.TASKS["close-daily"]
    config = heldout.create_fixture(tmp_path, task)
    trace = Trace()
    async with Client(create_server(load_config(config)), mode="auto") as client:
        direct = await invoke(client, trace, "query", {"sql": SQL, "connection_id": task.alias})
        report = await invoke(client, trace, *task.reference())
    assert direct["success"] and report["success"]
    assert direct["data"] == report["data"] == [dict(zip(task.columns, row)) for row in task.rows]
    assert all(scoring._receipt(task, c) for c in trace.calls)
