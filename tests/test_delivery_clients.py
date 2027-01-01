"""Check the published synthetic CLI rows without calling a second model or a database."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from scripts.validation.agent_eval import scoring
from scripts.validation.agent_eval.tasks import ROOT, TASKS
from scripts.validation.delivery import commerce, commerce_cli
from scripts.validation.verify_agent_evidence import BETA_WHEEL, _inputs, matching_study_files


def load():
    path = ROOT / "docs/validation/v3.9/evidence/client-20270102/manifest.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["format"] == "client-receipts-1"
    a, b = saved["inventory"]["inputs"], saved["commerce"]["inputs"]
    assert a["codex"] == b["codex_cli"]
    for field in ("requested_model", "effort", "inputs", "python", "packages", "sqlite", "server", "wheel_sha256"):
        assert a[field] == b[field]
    assert a["wheel_sha256"] == BETA_WHEEL
    assert matching_study_files(a["inputs"], _inputs(), BETA_WHEEL)
    return saved


def test_count_supported_recoveries_separately_from_answers_and_stops():
    study = load()["inventory"]
    meta, rows = study["inputs"], study["rows"]
    assert meta["prompt_sha256"] == {
        key: sha256(TASKS[key].prompt.encode()).hexdigest() for key in meta["tasks"]}
    assert [(r["trial"], r["task"]) for r in rows] == [
        (trial, task) for trial in range(1, meta["repeats"] + 1) for task in meta["tasks"]]
    for row in rows:
        task = TASKS[row["task"]]
        assert row["deliverable"] is (task.rows is not None)
        assert row["stop"] == "completed" and row["scope_ok"] and row["ledger_ok"]
        assert row["reported"] == task.answer["status"] and row["answer_correct"]
        assert row["passed"] is (row["evidence_ok"] and row["followed"])
        if row["recovery_opportunity"]:
            assert row["read_status"] == ["rejected", "success"] and row["read_sources"][-1] == "snapshot"
            assert row["snapshot_verified"] and row["receipt_matched"] and row["recovered"] == row["passed"]
    assert len(rows) == 14 and sum(r["passed"] for r in rows) == 12
    assert sum(r["recovery_opportunity"] for r in rows) == 4 and sum(r["recovered"] for r in rows) == 3
    assert [r["tool_sequence"] for r in rows if not r["passed"]] == [
        ["list_skills", "execute_query_skill", "execute_query_skill"], ["list_tables"]]


def test_each_client_settlement_has_an_independent_answer_and_required_source():
    study = load()["commerce"]
    meta, rows = study["inputs"], study["rows"]
    assert meta["script"] == sha256(Path(commerce_cli.__file__).read_bytes()).hexdigest()
    assert meta["fixture"] == sha256(Path(commerce.__file__).read_bytes()).hexdigest()
    data = commerce.generate()
    assert sha256(json.dumps(data, sort_keys=True).encode()).hexdigest() == meta["data"]
    expected = {task.name: task for task in commerce.problems(data)}
    assert Counter(r["engine"] for r in rows) == Counter(mysql=4, sqlite=4)
    assert [[r["engine"], r["task"]] for r in rows] == meta["scheduled"] == [
        [engine, name] for engine in ("mysql", "sqlite") for name in expected]
    for row in rows:
        task = expected[row["task"]]
        assert row["stop"] == "completed" and row["evidence"] and row["within_task"] and row["passed"]
        assert scoring._answer(json.dumps(row["output"]), task.answer)[1] == row["answer_issue"] == "none"
        assert [tool for tool in row["tools"] if tool in scoring.READ] == [
            "query" if task.name in ("choice", "refunds") else "execute_query_skill"]
