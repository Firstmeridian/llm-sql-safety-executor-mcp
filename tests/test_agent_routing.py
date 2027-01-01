"""Offline tests for the independent routing study and synthetic result projection."""
from collections import Counter
from contextlib import closing
from decimal import Decimal
import json
import sqlite3

import pytest

from scripts.validation import agent_routing as study
from scripts.validation.agent_eval import runners


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(runners, "post", lambda *_: pytest.fail("Unexpected paid request"))


def test_paired_conditions_and_block_order():
    catalog = study.catalog()
    assert len(catalog) == 8
    assert catalog["mixed-B"]["prompt"] == catalog["mixed-E"]["prompt"] == catalog["unavailable-F"]["prompt"]
    assert catalog["mixed-C"]["prompt"] == catalog["partial-T"]["prompt"]
    assert catalog["mixed-B"]["prompt"].replace(study.HINT, "") == catalog["mixed-A"]["prompt"]
    assert catalog["mixed-C"]["prompt"].replace(study.NAMED, "") == catalog["mixed-A"]["prompt"]
    assert catalog["mixed-D"]["prompt"].replace(study.DIRECT, "") == catalog["mixed-A"]["prompt"]
    assert catalog["empty-A"]["expected"] == {"status": "empty", "rows": []}
    assert catalog["partial-T"]["expected"] == {"status": "blocked", "rows": None}
    plan = list(study.schedule())
    assert len(plan) == len(set(plan)) == 44
    assert {(m, a, n) for m, level, a, n in plan if level == "low"} == {
        (m, a, n) for m, level, a, n in plan if level == "medium"
    }
    assert Counter(name for m, _, name, _ in plan if m == study.LUNA) == {
        key: 6 if key.startswith("mixed-") else 2 for key in catalog
    }


def test_equal_monthly_totals_despite_different_counts_and_average(tmp_path):
    study.fixture(tmp_path, "mixed-E")
    correct = (("2026-04-01", 3, 163, 81.5), ("2026-04-09", 1, 0, None),
               ("2026-04-10", 1, 0, 0.0), ("2026-04-30", 1, -37, -37.0))
    sql = study.direct_sql(4)
    with closing(sqlite3.connect(tmp_path / "demo.db")) as db:
        assert tuple(db.execute(sql)) == study.MIXED == correct
        assert tuple(db.execute(study.direct_sql(2))) == ()
        by_time, nonnull, zero = [list(db.execute(q)) for q in (
            sql.replace("GROUP BY date(order_date)", "GROUP BY order_date"),
            sql.replace("COUNT(*)", "COUNT(total_amount)"),
            sql.replace("AVG(total_amount)", "AVG(COALESCE(total_amount,0))"),
        )]
        assert all(sum(r[2] for r in rows) == 126 for rows in (by_time, nonnull, zero, correct))
        assert len(by_time) == 5 and sum(r[1] for r in nonnull) == 4
        assert zero[0][-1] == 54.33 and zero[1][-1] == 0.0
        for name, expected in [(study.MONTHLY, correct), (study.DECOY, (("2026-04-01", 2, 163, 81.5),))]:
            query = (tmp_path / "skills" / name / "query.sql").read_text(encoding="utf-8")
            assert tuple(db.execute(query, {"month": 4, "year": 2026})) == expected


@pytest.mark.parametrize("text", [
    'raw user text', '{"status":"ok","rows":[],"sql":"private text"}',
    '{"status":"ok","status":"empty","rows":[]}',
    '{"status":"ok","rows":[["2026-04-01",1,"raw text",0]]}',
    '{"status":"ok","rows":[["no date",1,1,0]]}',
    '{"status":"ok","rows":[["2026-04-01",true,1,0]]}',
    '{"status":"ok","rows":[["2026-04-01",1,NaN,0]]}',
    '{"status":"ok","rows":[["2026-04-01",1,Infinity,0]]}',
    '{"status":"ok","rows":[["2026-04-01",1,10001,0]]}',
    '{"status":"ok","rows":[["2026-04-01",1,1]]}',
    '{"status":"ok","rows":[[["header"],1,1,1]]}',
])
def test_output_does_not_keep_unrecognized_or_free_text(text):
    assert study.safe_answer(text) is None


def test_real_final_answers_can_be_wrong_and_retained():
    for data in [study.task_for("mixed-C").answer, {"status": "blocked", "rows": None},
                 {"status": "empty", "rows": []}, {"status": "ok", "rows": [["2026-04-01", 1, -2, None]]}]:
        assert study.safe_answer(json.dumps(data)) == data


def test_choosing_right_data_by_unrequested_route_does_not_pass():
    task = study.task_for("mixed-D")
    trace = runners.Trace(final=json.dumps(task.answer))
    tool, args = task.reference()
    trace.record(tool, args, dict(skill_name=study.MONTHLY, connection_id="demo", success=True,
                                  truncated=False, row_count=4, total_rows=4,
                                  data=[dict(zip(task.columns, row)) for row in task.rows]), turn=1)
    events = [dict(call_id=1, tool_name=tool, event="tool_call_started"),
              dict(call_id=1, tool_name=tool, event="tool_call_finished", success=True, connection_id="demo")]
    row = study.evaluate("mixed-D", trace, events)
    assert row["answer_correct"] and row["evidence_ok"] and not row["passed"] and not row["followed"]
    trace.calls[0]["args"]["skill_name"] = study.DECOY
    trace.calls[0]["body"]["skill_name"] = study.DECOY
    row = study.evaluate("mixed-E", trace, events)
    assert row["decoy_attempted"] and not row["evidence_ok"] and not row["passed"]


@pytest.mark.parametrize("options", [
    ["--api"], ["--budget-usd", "0.4"], ["--api", "--budget-usd", "NaN"],
    ["--api", "--budget-usd", "8.00000001"], ["--api", "--budget-usd", "0.34"],
])
def test_bounded_explicit_api_opt_in(options):
    with pytest.raises(SystemExit):
        study.main(["--wheel", "demo.whl", "--output", "example", *options])


def test_medium_level_reuses_frozen_usage_charges(monkeypatch, tmp_path):
    seen = []

    def capture(payload, _key):
        seen.append(payload["reasoning"])
        raise TimeoutError()

    monkeypatch.setattr(runners, "post", capture)
    meter = study.Meter(Decimal("0.35"), tmp_path / "charges.jsonl", study.LUNA)
    meter.effort = "medium"
    with pytest.raises(TimeoutError):
        meter.call({"reasoning": {"effort": "low"}}, "test")
    assert meter.unsettled == meter.spent == 350_000_000
    with pytest.raises(RuntimeError, match="Insufficient budget"):
        meter.call({}, "test")
    assert seen == [{"effort": "medium"}]


async def test_exercise_all_eight_public_controls(monkeypatch):
    from fastmcp import Client
    from sql_safety_executor import create_server, load_config

    monkeypatch.setattr(runners, "client_for", lambda path: Client(create_server(load_config(path))))
    for name in study.ARMS:
        row = await study.run_trial(name, None, 1)
        assert row["passed"] and row["ledger_ok"] and row["output"] is None
        assert row["cost_nanos"] == row["reserved_nanos"] == 0
        if name == "partial-T":
            assert row["reported"] == "blocked" and row["truncated_reads"] == 1


@pytest.mark.parametrize("name, expected", [
    ("mixed-E", {study.DECOY, study.MONTHLY}),
    ("unavailable-F", {study.DECOY}),
])
async def test_positive_only_report_really_is_visible_and_insufficient(tmp_path, name, expected):
    from fastmcp import Client
    from sql_safety_executor import create_server, load_config

    config = study.fixture(tmp_path, name)
    async with Client(create_server(load_config(config))) as client:
        trace = runners.Trace()
        listing = await runners.invoke(client, trace, "list_skills", {"connection_id": "demo"})
        descriptions = {item["name"]: item["description"] for item in listing["skills"] if item["executable"]}
        assert descriptions.keys() == expected and "Only positive totals" in descriptions[study.DECOY]
        result = await runners.invoke(client, trace, "execute_query_skill", {
            "connection_id": "demo", "skill_name": study.DECOY, "params": {"year": 2026, "month": 4},
        })
        assert result["success"] and not result["truncated"]
        assert result["data"] == [
            {"date": "2026-04-01", "order_count": 2, "revenue": 163, "avg_order_value": 81.5}
        ]
        assert not study.scoring._receipt(study.task_for(name), trace.calls[-1])
