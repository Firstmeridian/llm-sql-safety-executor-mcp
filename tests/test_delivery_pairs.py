"""Independent business assertions and narrow export for paired report experiments."""
from collections import Counter
from contextlib import closing
from copy import deepcopy
import gzip
import json
from pathlib import Path
import sqlite3

import pytest

from scripts.validation.delivery import grain, pairs


def test_grain_is_a_paired_caller_change():
    plan = list(grain.schedule(3))
    assert len(plan) == len(set(plan)) == 24
    assert set(a for _, a, _ in plan[::2]) == set(grain.ARMS)
    for (n, a, r), (m, b, s) in zip(plan[::2], plan[1::2]):
        assert (n, r) == (m, s) and a != b
        before, after = grain.task_for(n, "original"), grain.task_for(n, "grain")
        assert before.request + " " + grain.HINT == after.request
        assert before.reference() == after.reference() and before.answer == after.answer


def test_daily_hourly_and_order_answers_cannot_be_interchanged(tmp_path):
    grain.fixture(tmp_path, "oct-orders")
    with closing(sqlite3.connect(tmp_path / "demo.db")) as db:
        n, timestamps, dates, total = db.execute(
            "SELECT count(*), count(distinct order_date), count(distinct date(order_date)), "
            "sum(total_amount) FROM orders WHERE order_date LIKE '2026-10-%'").fetchone()
        assert (n, timestamps, dates, total) == (5, 4, 3, 102)
        daily, orders = grain.NEW
        assert daily.rows[0] == ("2026-10-01", 3, 27, 9.0)
        assert daily.rows[1] == ("2026-10-03", 1, 0, None)
        assert orders.rows[1][1] == orders.rows[2][1] and orders.rows[1][2:] != orders.rows[2][2:]


@pytest.mark.parametrize("raw", [
    '{"status":"ok","rows":[["extra text",1,2]]}',
    '{"status":"ok","rows":[[true,1,2]]}',
    '{"status":"ok","rows":[["2026-12-45",1,1]]}',
    '{"status":"ok","rows":[[1,2,NaN]]}',
    '{"status":"ok","rows":[[1,2,9000000]]}',
    '{"status":"ok","rows":[], "debug":"note"}',
    '{"status":"ok","rows":[], "rows":null}',
])
def test_projection_excludes_unreviewed_text_and_out_of_range_values(raw):
    with pytest.raises(ValueError):
        pairs.answer(raw)


@pytest.fixture
def evidence():
    folder = Path(__file__).resolve().parents[1] / "docs/validation/v3.9/evidence/pairs-20270102"
    return json.loads(gzip.decompress((folder / "batches.json.gz").read_bytes()))


def test_grades_and_exposure_agree_with_the_paired_report(evidence):
    for name, batch in evidence.items():
        pairs.verify(name, batch)
    rows = evidence["monthly-cli"]["rows"]
    daily = [r for r in rows if r["task"] == "close-daily"]
    assert len(rows) == 18 and len(daily) == 6
    assert all(not r["shown"] and r["read_sources"] == ["orders", "orders"] for r in daily)
    assert Counter(r["answer_issue"] for r in daily) == Counter(status=3, shape=2, none=1)
    assert all(r["passed"] for r in rows if r not in daily)
    split = rows[5]["output"]["rows"]
    assert len(split) == 5 and sum(r[2] for r in split) == 149
    assert len(rows[6]["output"]["rows"]) == 31
    assert len(evidence["monthly-compare"]["rows"]) == 4
    assert len(evidence["monthly-compare"]["meta"]["scheduled"]) == 30


def test_replay_rejects_changed_claims(evidence):
    for field, value in [("shown", True), ("passed", True), ("read_sources", []),
                         ("output", {"status": "blocked", "rows": None}), ("debug", "extra data")]:
        batch = deepcopy(evidence["monthly-cli"])
        batch["rows"][5][field] = value
        with pytest.raises(ValueError):
            pairs.verify("monthly-cli", batch)
    api = evidence["monthly-compare"]
    api["rows"][0]["reserved_nanos"] = 0
    with pytest.raises(ValueError):
        pairs.verify("monthly-compare", api)


def test_one_row_hint_is_evaluated_on_both_daily_and_order_level_requests(evidence):
    rows = evidence["grain-cli"]["rows"]
    assert len(rows) == 24
    totals = Counter((r["task"], r["arm"]) for r in rows if r["passed"])
    assert {
        task: tuple(totals[task, arm] for arm in ("original", "grain"))
        for task in grain.TASKS
    } == {"close-daily": (1, 2), "oct-days": (1, 3), "oct-orders": (3, 3), "close-partial": (3, 3)}
    matching_answer = rows[8]
    assert matching_answer["answer_issue"] == "none"
    assert not matching_answer["evidence_ok"] and not matching_answer["passed"]
    wrong_mean = rows[18]["output"]["rows"][0]
    assert wrong_mean[:3] == ["2026-10-01", 3, 27] and wrong_mean[3] == 18.0


def test_archived_description_tracks_the_installed_build(evidence, monkeypatch):
    original = pairs.render(evidence)
    saved = pairs._inputs()
    key = f"skills/{grain.monthly.MONTHLY}/skill_def.md"
    monkeypatch.setattr(pairs, "_inputs", lambda: {**saved, key: "a" * 64})
    assert pairs.render(evidence) == original
    study = deepcopy(evidence["grain-cli"])
    study["meta"]["wheel_sha256"] = "b" * 64
    with pytest.raises(ValueError):
        pairs.verify("grain-cli", study)
    study = deepcopy(evidence["monthly-cli"])
    study["meta"]["inputs"]["scripts/validation/delivery/monthly_cli.py"] = "f" * 64
    with pytest.raises(ValueError):
        pairs.verify("monthly-cli", study)
