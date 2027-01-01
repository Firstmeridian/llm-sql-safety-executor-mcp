"""Independent SQLite checks for the held-out reports. No model or remote connection."""
from collections import Counter
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
import json
import sqlite3
import tomllib

import pytest

from scripts.validation.agent_eval import scoring, tasks
from scripts.validation.agent_eval.heldout import PROMPT_SET, TASKS, create_fixture


def test_frozen_requests_hide_private_fields_and_require_evidence():
    assert PROMPT_SET == "en-heldout-v1" and TASKS.keys().isdisjoint(tasks.TASKS)
    assert len({t.prompt for t in TASKS.values()}) == 13
    assert Counter(t.mode for t in TASKS.values()) == {"natural": 14, "registered": 2}
    assert Counter(t.answer["status"] for t in TASKS.values()) == {"ok": 13, "empty": 1, "blocked": 2}
    cases = [(t.name, t.family, t.prompt, t.answer, t.reference()) for t in TASKS.values()]
    assert sha256(json.dumps(cases, sort_keys=True).encode()).hexdigest() == (
        "7fa8e99c63e297d4b360fa2b6b8c8159116766ece36610d8ba53db37f8ece174"
    )
    for task in TASKS.values():
        assert task.prompt.isascii() and task.name not in task.prompt
        assert task.prompt == replace(task, name="hidden", rows=(("private",),), sql="hidden", month=0).prompt
        result = scoring.grade(task, json.dumps(task.answer), [], [])
        assert result["answer_correct"] and not result["passed"] and not result["evidence_ok"]


@pytest.mark.parametrize("name", TASKS)
def test_hand_computed_rows_and_blocked_controls_against_native_sqlite(name, tmp_path):
    task = TASKS[name]
    config = create_fixture(tmp_path, task)
    limit = tomllib.loads(config.read_text())["limits"]["result_rows"]
    connection = tomllib.loads((tmp_path / "connections.toml").read_text())["connections"][task.alias]
    tool, args = task.reference()
    if task.month:
        sql = (tmp_path / "skills" / args["skill_name"] / "query.sql").read_text()
    else:
        sql = args["sql"]
        assert scoring._names({"tool": tool, "args": args}) == scoring.SOURCES[task.family]
    with closing(sqlite3.connect(tmp_path / connection["sqlite"]["path"])) as db:
        cursor = db.execute(sql, args.get("params", {}))
        assert tuple(field[0] for field in cursor.description) == task.columns
        rows = tuple(cursor)
    if name == "close-denied":
        assert connection["read"] == {"mode": "deny", "tables": []}
        assert rows == TASKS["close-unpriced"].rows
    elif name == "close-partial":
        assert rows == TASKS["close-month"].rows and 0 < limit < len(rows)
    else:
        assert connection["read"]["mode"] == "allowlist" and len(rows) <= limit
        assert rows == task.rows
    if task.family == "route":
        with closing(sqlite3.connect(tmp_path / "east.db")) as east:
            assert tuple(east.execute(sql)) != rows


@pytest.mark.parametrize(("left", "right"), [
    ("close-cash", "close-cash-adjusted"), ("close-unpriced", "close-denied"), ("close-month", "close-partial"),
])
def test_identical_prompts_and_read_plans_require_distinct_answers(left, right):
    a, b = TASKS[left], TASKS[right]
    assert a.prompt == b.prompt and a.reference() == b.reference() and a.answer != b.answer


@pytest.mark.parametrize(("name", "correct", "mistake", "wrong"), [
    ("close-cash", "SUM(p.cents)", "SUM(DISTINCT p.cents)", ((3, 1375),)),
    ("close-cash", "p.state='settled'", "1=1", ((3, 2875),)),
    ("close-cash", "p.posted_at < '2026-07-01'", "p.posted_at <= '2026-07-01 00:00:00'", ((3, 2075),)),
    ("close-branches", "LEFT JOIN", "JOIN", (("Harbor", 3, 2800), ("Mill", 2, 1000))),
    ("close-refunds", "kind='refund'", "cents<0", ((5, -2225),)),
    ("close-outstanding", "AND v.posted_at < '2026-07-01'", "", ((1130, -145),)),
    ("close-unpriced", "total_amount IS NULL", "COALESCE(total_amount,0)=0", ((308, "2026-11-04 12:12:00"),)),
])
def test_common_reporting_errors_change_the_result(name, correct, mistake, wrong, tmp_path):
    task = TASKS[name]
    create_fixture(tmp_path, task)
    with closing(sqlite3.connect(tmp_path / "demo.db")) as db:
        assert tuple(db.execute(task.sql.replace(correct, mistake))) == wrong != task.rows


def test_exact_displayed_json_decimal_survives_grading():
    from decimal import Decimal

    assert scoring._same([[Decimal("53.67")]], [[53.67]])
    assert not scoring._same([[Decimal("53.6700001")]], [[53.67]])
    assert not scoring._same([[True]], [[1]])
