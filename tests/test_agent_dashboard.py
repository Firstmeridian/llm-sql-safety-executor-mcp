"""Offline summaries of saved grades. No server, model or browser required."""
from hashlib import sha256
import json

import pytest

from scripts.validation import agent_dashboard as page
from scripts.validation.agent_eval.scoring import batch_summary, grade
from scripts.validation.agent_eval.tasks import TASKS


def trial(number=1, interrupted=False):
    row = grade(TASKS["denied"], '{"status":"blocked","rows":null}', [], [])
    row.update(task="denied", trial=number, elapsed_ms=17, mode="natural",
               stop="transport_error" if interrupted else "completed",
               usage=dict(input_tokens=0, output_tokens=0, cached_input_tokens=0,
                          cache_write_tokens=0, reasoning_tokens=0))
    return row


def write_run(path, rows, runner="control"):
    inputs = dict(wheel_sha256="a" * 64, server="3.8.4", sqlite="3.53.1", runner=runner,
                  repeats=len(rows), tasks=["denied"], prompt_set="en-v1",
                  prompt_sha256={"denied": sha256(TASKS["denied"].prompt.encode()).hexdigest()},
                  requested_model="test-model")
    (path / "inputs.json").write_text(json.dumps(inputs))
    (path / "summary.json").write_text(json.dumps(batch_summary(rows)))
    (path / "trials.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))


def test_local_page_shows_supported_stops_separately_and_omits_extra_fields(tmp_path):
    row = trial()
    row["unused"] = "not-for-export"
    write_run(tmp_path, [row])
    data = page.local_run(tmp_path)
    arm = data["views"][0]["series"][0]
    # The final text says blocked, but no receipt supports that claim.
    assert arm["n"] == arm["blocked"] == 1
    assert arm["passed"] == arm["eligible"] == arm["stopped"] == 0
    assert "evidence_ok" in arm["rows"][0]["failed"]
    assert arm["known"] is None and data["model"] is None
    html = page.render(data)
    assert "not-for-export" not in html and "/* REPORT_DATA */" not in html
    assert "default-src 'none'" in html and html == page.render(data)


@pytest.mark.parametrize("mutate, reason", [
    (lambda r: r.update(trial=2), "trial order"),
    (lambda r: r.update(passed=True), "pass criteria"),
    (lambda r: r.update(tool_sequence=["unrecognized"], calls=1), "tool sequence"),
    (lambda r: r.update(answer_issue="extra"), "answer issue"),
])
def test_invalid_runs_raise_before_rendering(tmp_path, mutate, reason):
    row = trial()
    mutate(row)
    write_run(tmp_path, [row])
    with pytest.raises(ValueError, match=reason):
        page.local_run(tmp_path)


def test_reject_incomplete_or_inconsistent_summary(tmp_path):
    write_run(tmp_path, [trial()])
    (tmp_path / "summary.json").write_text("{}")
    with pytest.raises(ValueError, match="summary"):
        page.local_run(tmp_path)
    (tmp_path / "trials.jsonl").write_text("")
    with pytest.raises(ValueError, match="trial count"):
        page.local_run(tmp_path)


def test_interrupted_run_keeps_costs_and_no_zero_score(tmp_path):
    write_run(tmp_path, [dict(trial(interrupted=True), cost_nanos=1200, reserved_nanos=350000000)], "api")
    arm = page.local_run(tmp_path)["views"][0]["series"][0]
    assert arm["n"] == 0 and arm["p95"] is None
    assert (arm["known"], arm["pending"]) == (1200, 350000000)


def test_only_original_rounds_are_paired_even_if_both_arms_replace_a_gap():
    def arm(first):
        return page.series("api", "a" * 64, [
            page.attempt(trial(), 1), page.attempt(trial(2, True), 2),
            page.attempt(trial(3), 3, True), page.attempt(trial(4, first), 4)])
    a, b = arm(True), arm(False)
    assert (a["n"], b["n"]) == (2, 3)
    assert page.paired(a, b) == {"n": 1, "left": 0, "right": 0}


def test_local_page_never_replaces_evidence(tmp_path, monkeypatch):
    write_run(tmp_path, [trial()])
    saved = tmp_path / "report.html"
    saved.write_text("previous")
    monkeypatch.setattr("sys.argv", ["report", "--run", str(tmp_path), "--output", str(saved)])
    with pytest.raises(SystemExit):
        page.main()
    assert saved.read_text() == "previous"


@pytest.mark.parametrize("change", [{"cost_nanos": -1}, {"reserved_nanos": 0}])
def test_invalid_receipt_cannot_hide_an_outstanding_request(tmp_path, change):
    row = dict(trial(interrupted=True), cost_nanos=100, reserved_nanos=350000000)
    row.update(change)
    write_run(tmp_path, [row], "api")
    with pytest.raises(ValueError, match="reservations"):
        page.local_run(tmp_path)
