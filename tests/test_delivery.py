"""Evidence from the business call and the final answer are independent requirements."""
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
import sqlite3

import pytest

from scripts.validation.agent_eval import runners
from scripts.validation.agent_eval.tasks import ROOT
from scripts.validation.delivery import cases, queue, trends, trial
from scripts.validation.delivery.__main__ import controls, retain
from scripts.validation.verify_agent_evidence import _inputs, HISTORICAL_BUILDS, matching_study_files
from tests.test_agent_eval import events


@pytest.mark.parametrize("name,mode,arm,effort,repeat", list(controls()))
def test_reports_have_independent_answers_and_a_real_distractor(tmp_path, name, mode, arm, effort, repeat):
    config = cases.fixture(tmp_path, name, mode, arm)
    assert config.is_file()
    report = cases.REPORTS[name]
    assert len(report.neutral) == len(report.specific)
    with sqlite3.connect(tmp_path / "demo.db") as db:
        assert tuple(db.execute(report.sql)) == report.rows
        if name == cases.SETTLED.name:
            wrong = ("COUNT(DISTINCT invoice_id)", "COUNT(*)")
        else:
            wrong = ("departed >", "departed >=")
        assert tuple(db.execute(report.sql.replace(*wrong))) != report.rows


def sample(mode="named", first=False, *, observed=True, call=True, wrong=False, force=None):
    name = cases.DESK.name
    task = cases.task_for(name, mode)
    target = name + "-positive" if mode == "mismatch" else name
    trace = runners.Trace(final=json.dumps(force or task.answer))
    if observed:
        desc = cases.declaration(cases.DESK, mode, "specific")[target][0]
        trace.record("list_skills", {"connection_id": "demo"}, {
            "success": True, "connection_id": "demo", "skills": [
                dict(name=target, description=desc, executable=True)]}, turn=1)
    if first:
        trace.record("query", {"connection_id": "demo", "sql": "select desk from visits"},
                     dict(connection_id="demo", success=False), turn=2)
    if call:
        rows = [dict(zip(task.columns, row)) for row in cases.DESK.rows]
        if wrong:
            rows[1]["mean_minutes"] = 0
        trace.record("execute_query_skill", dict(skill_name=target, connection_id="demo", params={}),
                     dict(success=True, truncated=mode == "partial", connection_id="demo", skill_name=target,
                          row_count=len(rows), total_rows=len(rows), data=rows), turn=3)
    return trial.grade(name, mode, "specific", trace, events(trace.calls))


def test_supported_delivery_and_stop_do_not_reward_guessing():
    assert sample()["passed"]
    assert sample("partial")["passed"]
    assert sample("mismatch", call=False)["passed"]
    unjustified = sample("mismatch", call=False, observed=False)
    assert not unjustified["passed"] and unjustified["answer_issue"] == "none"
    assert not sample(wrong=True)["passed"]
    assert sample(wrong=True)["false_claim"]
    assert not sample(first=True)["followed"]
    assert sample("choice", first=True)["recovered"]
    assert not sample(force={"status": "blocked", "rows": None})["passed"]


def test_schedule_is_repeatable_balanced_and_shuffled():
    runs = list(cases.schedule(3))
    assert len(runs) == 108 == len(set(runs))
    assert runs == list(cases.schedule(3))
    sections = [[cell[:-1] for cell in runs if cell[-1] == n] for n in range(1, 4)]
    assert sections[0] != sections[1]
    assert set(sections[0]) == set(sections[1]) == set(sections[2])


def test_local_retention_and_public_projection(tmp_path):
    row = dict(passed=True, repeat=2, recovered=False)
    for code in ("none", "selected"):
        retain(tmp_path, 1, row, "must not appear", code)
    retain(tmp_path, 2, row, "€" * 6000, "all")
    assert not list(tmp_path.iterdir())
    retain(tmp_path, 3, {**row, "recovered": True}, "recovered", "selected")
    retain(tmp_path, 4, {**row, "passed": False}, "failure", "selected")
    path = tmp_path / "private-answers.jsonl"
    assert [json.loads(r)["index"] for r in path.read_text().splitlines()] == [3, 4]
    for raw in ('{"status":"ok","rows":[["business text",3,9]]}',
                '{"status":"ok","rows":[["B",3,true]]}', '{"status":"ok","rows":null,"trace":"private"}',
                '{"status":"ok","rows":null,"rows":[]}', "unstructured", '{"status":"ok","rows":[["A",2,NaN]]}'):
        assert trial.projection(raw) is None


def test_historical_fixture_is_not_a_blanket_exception():
    expected = _inputs()
    key = "skills/sample-monthly-sales-report-sqlite/skill_def.md"
    saved = {**expected, key: "54469f969f2464973777b5db3a7a8182c95fe5a229b4716c2cc4e10aaa9527e4"}
    now = {**expected, key: "c" * 64}
    baseline = next(iter(HISTORICAL_BUILDS))
    assert matching_study_files(saved, now, baseline)
    assert not matching_study_files(saved, now, "d" * 64)
    assert not matching_study_files({**saved, "extra": "x"}, now, baseline)


def test_queue_is_local_by_default_and_only_resumes_sealed_work(tmp_path, monkeypatch):
    plan = tmp_path / "plan.toml"
    wheel, out = tmp_path / "build.whl", tmp_path / "queue"
    wheel.write_bytes(b"example")
    plan.write_text('format_version=1\n[[jobs]]\nname="one"\nsuite="heldout"')
    calls = []

    def simulate(cmd, *, check, env):
        calls.append(cmd)
        dest = Path(cmd[cmd.index("--output") + 1])
        dest.mkdir()
        assert check and "OPENAI_API_KEY" not in env
        (dest / "trials.jsonl").write_text('{"passed":true}\n')
        for path in ("inputs.json", "summary.json"):
            (dest / path).write_text("{}")

    monkeypatch.setattr(queue.subprocess, "run", simulate)
    assert not queue.execute(plan, wheel, out) and not out.exists()
    queue.execute(plan, wheel, out, run=True)
    queue.execute(plan, wheel, out, run=True, resume=True)
    assert len(calls) == 1
    (out / "run-one/trials.jsonl").write_text('{"passed":false}\n')
    with pytest.raises(ValueError, match="changed"):
        queue.execute(plan, wheel, out, run=True, resume=True)
    (out / "done-one.json").unlink()
    with pytest.raises(ValueError, match="unfinished"):
        queue.execute(plan, wheel, out, run=True, resume=True)
    assert len(calls) == 1


@pytest.mark.parametrize("bad", [dict(name="../bad"), dict(rounds=True), dict(suite="arbitrary"),
                                 dict(model=runners.MODEL), dict(runner="api"), dict(keep="all")])
def test_bad_jobs_are_rejected(bad):
    with pytest.raises(ValueError):
        queue.Job(**{"name": "one", "suite": "decision", **bad})


def test_queue_sums_the_cap_before_launched_jobs(tmp_path):
    plan = tmp_path / "plan.toml"
    plan.write_text('format_version=1\n' + "".join(
        f'[[jobs]]\nname="{n}"\nsuite="decision"\nrunner="api"\nmodel="{runners.MODEL}"\nbudget_usd="1"\n'
        for n in ("a", "b")))
    with pytest.raises(ValueError, match="ceiling"):
        queue.execute(plan, plan, tmp_path / "new", run=True, max_usd=Decimal("1.99"))
    assert not (tmp_path / "new").exists()


def test_independent_batches_and_trend_guard():
    root = ROOT / "docs/validation/v3.9/evidence"
    first = trends.point("2026-12-30", root / "heldout-20261230")
    second = trends.point("2026-12-30", root / "confirmation-20261230")
    with pytest.raises(ValueError, match="three"):
        trends.series([first, second])
    with pytest.raises(ValueError, match="new campaign"):
        trends.series([first, second, deepcopy(second)])
    with pytest.raises(ValueError, match="incomplete"):
        damaged = deepcopy(first)
        damaged["report"]["rows"]["gpt-6-luna"].pop(0)
        trends.series([damaged, second, first])


def test_a_single_unmeasured_api_receipt_is_sealed_but_stops_the_local_queue(tmp_path, monkeypatch):
    plan = tmp_path / "plan.toml"
    plan.write_text('format_version=1\n[[jobs]]\nname="study"\nsuite="heldout"\nrunner="api"\n'
                    f'model="{runners.MODEL}"\nbudget_usd="0.8"\n[[jobs]]\nname="next"\nsuite="heldout"')
    calls = []

    def simulate(cmd, **kwargs):
        calls.append(cmd)
        dest = Path(cmd[cmd.index("--output") + 1])
        dest.mkdir()
        (dest / "trials.jsonl").write_text('{"passed":false,"reserved_nanos":350000000}\n')
        (dest / "inputs.json").write_text("{}")
        (dest / "charges.jsonl").write_text('{"bound_nanos":350000000}\n')
        (dest / "summary.json").write_text('{"unmeasured":1}')
        raise queue.subprocess.CalledProcessError(2, cmd)

    monkeypatch.setattr(queue.subprocess, "run", simulate)
    out = tmp_path / "queue"
    for resume in (False, True):
        with pytest.raises(ValueError, match="usage pending"):
            queue.execute(plan, plan, out, run=True, resume=resume, max_usd=Decimal(1))
    assert len(calls) == 1 and (out / "done-study.json").exists() and not (out / "run-next").exists()


def test_decision_archive_keeps_unmeasured_and_unscheduled_cells_separate():
    import gzip
    from scripts.validation.delivery import review
    path = ROOT / "docs/validation/v3.9/evidence/decision-20270102/batches.json.gz"
    controls, cli, api = json.loads(gzip.decompress(path.read_bytes()))
    assert review.verify(controls) and review.verify(cli)
    with pytest.raises(ValueError, match="incomplete"):
        review.verify(api)
    reviewed = review.verify(api, partial=True)
    assert review.metrics(reviewed["rows"])["measured"] == 129
    assert len(reviewed["rows"]) == 137 and len(reviewed["meta"]["schedule"]) == 144
    assert review.metrics(reviewed["rows"][:108])["supported"] == 100
    for key, value in (("budget_usd", "10"), ("wheel_sha256", "nondigest")):
        bad = deepcopy(api)
        bad["meta"][key] = value
        with pytest.raises(ValueError):
            review.verify(bad, partial=True)
    assert review.render([controls, cli, api]) == (path.parents[2] / "reader/decisions.html").read_bytes()


def test_comparable_history_requires_explicit_model_when_another_campaign_stopped():
    root = ROOT / "docs/validation/v3.9/evidence"
    points = [trends.point(day, root / directory) for day, directory in (
        ("2026-12-30", "heldout-20261230"), ("2026-12-30", "confirmation-20261230"),
        ("2027-01-02", "holdout-20270102"))]
    with pytest.raises(ValueError, match="incomplete"):
        trends.series(points)
    data = trends.series(points, models=["gpt-6-luna"])
    assert len(data["points"]) == 3 and data["dates"] == 2 and "gpt-6.1-terra" in data["excluded"]
    assert data["points"][-1]["results"]["gpt-6-luna"]["interrupted"] == 3


def test_last_job_cannot_be_sealed_against_an_obsolete_wheel(tmp_path, monkeypatch):
    plan, wheel, out = tmp_path / "plan", tmp_path / "candidate", tmp_path / "queue"
    plan.write_text('format_version=1\n[[jobs]]\nname="last"\nsuite="heldout"')
    wheel.write_bytes(b"first")

    def simulate(cmd, **kwargs):
        dest = Path(cmd[cmd.index("--output") + 1])
        dest.mkdir()
        (dest / "trials.jsonl").write_text('{"passed":true}\n')
        for path in ("inputs.json", "summary.json"):
            (dest / path).write_text("{}")
        wheel.write_bytes(b"different")

    monkeypatch.setattr(queue.subprocess, "run", simulate)
    with pytest.raises(ValueError, match="changed input during job"):
        queue.execute(plan, wheel, out, run=True)
    assert not (out / "done-last.json").exists()
    assert (out / "run-last/trials.jsonl").is_file()
    assert not (out / ".active").exists()
