"""Freeze the shipped report and change only the catalog description in each pair."""
import json
import subprocess
from collections import Counter

import pytest
import yaml

from scripts.validation.delivery import monthly, monthly_cli


def test_schedule_shuffles_pairs_but_keeps_the_same_tasks_and_arms():
    first = list(monthly.schedule(3))
    assert first == list(monthly.schedule(3))
    assert set(arm for _, arm, _ in first[::2]) == set(monthly.ARMS)
    assert Counter(first) == Counter((task, arm, repeat) for task in monthly.CASES
                                     for arm in monthly.ARMS for repeat in (1, 2, 3))
    for (name, a, r), (peer, b, s) in zip(first[::2], first[1::2]):
        assert (name, r) == (peer, s) and a != b


@pytest.mark.parametrize("task", monthly.CASES)
def test_pairs_only_change_the_description(tmp_path, task):
    def load(arm):
        folder = tmp_path / arm
        folder.mkdir()
        config, description = monthly.fixture(folder, task, arm)
        skills = folder / "skills" / monthly.MONTHLY
        spec = skills / "skill_def.md"
        before, data, after = spec.read_text(encoding="utf-8").split("---", 2)
        data = yaml.safe_load(data)
        assert data.pop("description").strip() == description
        contract = (before, data, after, (skills / "query.sql").read_bytes(),
                    (folder / "demo.db").read_bytes(), config.read_text().replace(str(folder), "ROOT"))
        return contract, description

    old, short = load("short")
    now, shipped = load("shipped")
    assert old == now
    assert shipped != short


def test_exposure_comes_from_successful_discovery_of_the_executable_report():
    trace = monthly.runners.Trace()
    assert not monthly.observed(trace, "expected")
    report = dict(name=monthly.MONTHLY, executable=False, description="expected")
    body = dict(success=True, connection_id="demo", skills=[report])
    trace.record("list_skills", {}, body, turn=1)
    assert not monthly.observed(trace, "expected")
    report["executable"] = True
    assert monthly.observed(trace, "expected")
    with pytest.raises(ValueError, match="description"):
        monthly.observed(trace, "other")


def test_cli_stops_on_missing_results_and_keeps_them_out_of_the_answer_grades(tmp_path, monkeypatch):
    from argparse import Namespace

    def timeout(*args):
        raise subprocess.TimeoutExpired("codex", 240)

    monkeypatch.setattr(monthly_cli, "identity", lambda w: {})
    monkeypatch.setattr(monthly.runners, "codex", timeout)
    out = tmp_path / "run"
    with pytest.raises(SystemExit) as error:
        monthly_cli.run(Namespace(output=out, wheel=None, rounds=2, keep_selected=True))
    assert error.value.code == 2
    rows = [json.loads(s) for s in (out / "trials.jsonl").read_text().splitlines()]
    assert len(rows) == 2 and all(row["stop"] == "client_error" and "answer_issue" not in row for row in rows)
    assert not (out / "private-answers.jsonl").exists()
    assert (out / "seal.json").is_file()
