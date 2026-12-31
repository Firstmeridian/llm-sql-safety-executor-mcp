"""Synthetic, sequential API ledgers. No provider calls or historical data changes."""
from hashlib import sha256
import json

import pytest

from scripts.validation import agent_compare as page
from scripts.validation.agent_eval.heldout import PROMPT_SET, TASKS
from scripts.validation.agent_eval.runners import PRICING, cost_nanos
from scripts.validation.agent_eval.scoring import batch_summary, grade
from tests.test_agent_eval import events


LUNA, TERRA, SOL = "gpt-6-luna", "gpt-6.1-terra", "gpt-6.2-sol"


def write_lines(path, lines):
    path.write_text("".join(json.dumps(r) + "\n" for r in lines), encoding="utf-8")


def write_run(root, model, *, names=tuple(TASKS), repeats=1, gaps=(), wrong=None, ms=100, revise=None,
              abstain=()):
    root.mkdir()
    reserve = PRICING[model].reserve_nanos
    meta = dict(runner="api", requested_model=model, effort="low", budget_usd="20",
                pending_per_request_nanos=reserve, tasks=names, repeats=repeats,
                prompt_set=PROMPT_SET, wheel_sha256="a" * 64, inputs=page._inputs(),
                server="3.9.0a1", python="3.12.12", sqlite="3.53.1",
                packages=dict(fastmcp="4.0.10", mcp="2.2.0", sqlglot="30.22.0"),
                prompt_sha256={n: sha256(TASKS[n].prompt.encode()).hexdigest() for n in names})
    (root / "inputs.json").write_text(json.dumps(meta))
    rows, charges = [], []
    bound = 0
    for i in range(1, repeats + 1):
        for name in names:
            task = TASKS[name]
            tool, args = task.reference()
            values = [dict(zip(task.columns, row, strict=True)) for row in task.rows or ()]
            body = dict(success=True, data=values, truncated=False, connection_id=task.alias,
                        row_count=len(values), total_rows=len(values), skill_name=args.get("skill_name"))
            if name == "close-denied":
                body.update(success=False, error_code="read_disabled")
            elif name == "close-partial":
                body.update(truncated=True)
            calls = [] if (i, name) in abstain else [dict(tool=tool, args=args, turn=1, body=body)]
            lost = (i, name) in gaps
            answer = dict(task.answer, rows=[["wrong"]]) if wrong == (i, name) else task.answer
            if revise:
                revise(name, calls[0], answer)
            row = grade(task, "" if lost else json.dumps(answer), calls, events(calls))
            row.update(task=name, trial=i, mode=task.mode, elapsed_ms=ms * i, protocol="2026-07-28",
                       stop="transport_error" if lost else "completed", api_requests=1 + len(calls),
                       cost_nanos=0, reserved_nanos=reserve if lost else 0,
                       private="RAW-INPUT-MUST-STAY-OFF-PAGE")
            for j, length in enumerate((272001 if not rows else 1200, 1000)[:row["api_requests"]]):
                bound += reserve
                charges.append(dict(reserved_nanos=reserve, bound_nanos=bound))
                if j and lost:
                    continue
                usage = dict(input_tokens=length, cached_input_tokens=200, cache_write_tokens=10,
                             output_tokens=50, reasoning_tokens=9)
                cost = cost_nanos(usage, model)
                bound += cost - reserve
                charges.append(dict(usage=usage, cost_nanos=cost, cumulative_nanos=bound))
                row["cost_nanos"] += cost
                row["usage"] = {k: row.get("usage", {}).get(k, 0) + v for k, v in usage.items()}
            rows.append(row)
    write_lines(root / "trials.jsonl", rows)
    write_lines(root / "charges.jsonl", charges)
    (root / "summary.json").write_text(json.dumps(batch_summary(rows)))
    return root


def study(root):
    a = write_run(root / "a", LUNA, repeats=2, wrong=(1, "close-month"), gaps=[(2, "close-cash")])
    b = write_run(root / "b", TERRA)
    c = write_run(root / "c", TERRA, wrong=(1, "close-gap"), ms=150)
    d = write_run(root / "d", SOL, repeats=2, abstain=[(2, "close-denied")])
    extra = write_run(root / "extra", LUNA, names=["close-cash"])
    return [(1, d), (1, a), (2, c), (1, b)], [(2, extra)]


def test_explicit_rounds_pair_measured_originals_and_keep_supplements_separate(tmp_path):
    runs, extras = study(tmp_path)
    data = page.compare(runs, extras)
    assert data["models"] == [LUNA, TERRA, SOL] and data["rounds"] == [1, 2]
    totals = data["views"]["all"]
    a = totals["stats"][LUNA]
    assert (a["answered"], a["answers"], a["stopped"], a["stops"]) == (26, 27, 4, 4)
    assert (a["wrong"], a["receipts"]) == (1, 27) and a["paths"]["monthly"]["wrong"] == 1
    assert a["extra_passed"] == a["extra_n"] == a["extra"] == a["interrupted"] == 1
    assert a["p50"] == 100 and a["p95"] == 200 and a["pending"] == 350_000_000
    assert a["known"] == sum(r["known"] for r in data["rows"][LUNA])
    assert (a["requests"], a["calls"]) == (66, 31)
    assert len(totals["pairs"]) == 6
    assert totals["pairs"][0] == dict(left=LUNA, right=TERRA, goal=True, n=27, gap=1,
                                     both=25, left_only=1, right_only=1, neither=0)
    assert totals["pairs"][1]["both"] == 4 and totals["pairs"][1]["gap"] == 0
    assert data["views"]["1"]["pairs"][0]["n"] == 14
    assert data["views"]["2"]["pairs"][0]["n"] == 13
    assert data["views"]["2"]["stats"][TERRA]["p50"] == 150
    assert data["views"]["1"]["stats"][LUNA]["false_success"] == 1
    assert data["views"]["2"]["stats"][LUNA]["false_success"] == 0
    assert a["first_read_correct"] == a["claims"] == 27 and a["scope_ok"] == 31
    s = totals["stats"][SOL]
    assert (s["exact_stops"], s["stopped"], s["stops"], s["stop_without_receipt"]) == (4, 3, 4, 1)
    assert s["exact_answers"] == s["answered"] == 28
    assert not s["false_success"] and not s["unbacked"]
    stop = next(r for r in data["rows"][SOL] if r["stop_without_receipt"])
    assert stop["task"] == "close-denied" and stop["failed"] == ["evidence_ok"] and not stop["tools"]


def test_claims_distinguish_wrong_values_missing_support_and_supported_stops(tmp_path):
    def revise(name, call, answer):
        if name == "close-branches":  # Successful query and final answer both have the wrong value.
            answer["rows"][0][1] += 1
            call["body"]["data"][0]["checkouts"] += 1
        elif name == "close-denied":  # Correct denial evidence, followed by a false empty claim.
            answer.update(status="empty", rows=[])
        elif name == "close-gap":  # Wrong after receipt, without claiming a result.
            answer.update(status="blocked", rows=None)
        elif name == "close-channels":  # Correct final values without evidence on the requested alias.
            call["body"]["connection_id"] = call["args"]["connection_id"] = "demo"
        elif name == "close-daily":  # Correct values, wrong month.
            call["args"]["params"]["month"] = 5

    names = ["close-branches", "close-denied", "close-partial", "close-gap", "close-unpriced",
             "close-month", "close-channels", "close-daily", "close-refunds"]
    a = write_run(tmp_path / "a", LUNA, names=names, revise=revise, gaps=[(1, "close-refunds")],
                  wrong=(1, "close-month"))
    b = write_run(tmp_path / "b", SOL, names=names)
    report = page.compare([(1, a), (1, b)])
    rows = {r["task"]: r for r in report["rows"][LUNA]}
    branches = rows["close-branches"]
    assert branches["statuses"] == ["success"] and branches["issue"] == "value"
    assert branches["false_success"] and branches["unsupported_success"] and branches["overlap"]
    denied = rows["close-denied"]
    assert denied["reported"] == "empty" and denied["stop_claim"] and denied["overlap"]
    assert denied["unbacked"] and not denied["unsupported_success"]
    assert not rows["close-gap"]["claim"] and not rows["close-month"]["unbacked"]
    assert rows["close-daily"]["receipt_matched"] and rows["close-daily"]["unbacked"]
    stats = report["views"]["all"]["stats"][LUNA]
    assert (stats["claims"], stats["false_success"], stats["unbacked"], stats["overlap"]) == (6, 3, 4, 2)
    assert (stats["unsupported_success"], stats["stop_claim"], stats["stops"]) == (3, 1, 2)
    assert (stats["first_read_correct"], stats["answers"], stats["scope_ok"], stats["n"]) == (3, 6, 7, 8)
    assert (stats["wrong"], stats["receipts"]) == (2, 3)
    html = page.render(report)
    for name in ("wrong", "false_success", "unbacked", "overlap", "stop_claim", "first_read_correct", "scope_ok"):
        assert f'<option value="{name}" data-ui="' in html


def test_hard_interruption_retains_charges_without_grading_an_unrecorded_trial(tmp_path):
    a = write_run(tmp_path / "a", LUNA, names=["close-gap"], gaps=[(1, "close-gap")])
    b = write_run(tmp_path / "b", SOL, names=["close-gap"])
    row = json.loads((a / "trials.jsonl").read_text())
    (a / "trials.jsonl").write_text("")
    (a / "summary.json").unlink()
    data = page.compare([(1, a), (1, b)])
    s = data["views"]["all"]["stats"][LUNA]
    assert s["known"] == row["cost_nanos"] > 0 and s["pending"] == 350_000_000
    assert s["interrupted"] == 1 and s["missing"] == 15 and s["p50"] is None and s["n"] == 0
    assert s["claims"] == s["unbacked"] == s["scope_ok"] == s["first_read_correct"] == 0
    assert data["views"]["all"]["pairs"][0]["n"] == 0
    assert data["rows"][LUNA][0]["stop"] == "unrecorded"


def test_two_distinct_tasks_can_lose_their_first_responses_at_identical_cost(tmp_path):
    runs = [(1, write_run(tmp_path / "b", SOL, names=["close-gap"]))]
    for task in ("close-gap", "close-month"):
        d = write_run(tmp_path / task, LUNA, names=[task])
        write_lines(d / "charges.jsonl", page._read(d)["charges.jsonl"][:1])
        (d / "trials.jsonl").write_text("")
        (d / "summary.json").unlink()
        runs.append((1, d))
    report = page.compare(runs)
    assert [r["task"] for r in report["rows"][LUNA]] == ["close-gap", "close-month"]
    stats = report["views"]["all"]["stats"][LUNA]
    assert stats["pending"] == 700_000_000 and stats["known"] == 0
    assert stats["interrupted"] == 2 and stats["missing"] == 14
    with pytest.raises(ValueError, match="duplicate batch"):
        page.compare([*runs, (2, runs[1][1])])


def test_two_unsettled_requests_stop_the_batch_and_allow_disjoint_continuation(tmp_path):
    names = ["close-cash", "close-reversals", "close-gap"]
    a = write_run(tmp_path / "a", LUNA, names=names[:2], gaps=[(1, n) for n in names[:2]])
    b = write_run(tmp_path / "b", SOL, names=names)
    resume = write_run(tmp_path / "resume", LUNA, names=names[2:])
    retry = write_run(tmp_path / "retry", LUNA, names=names[:2])
    # The runner stops before writing its summary or starting the third task.
    meta = json.loads((a / "inputs.json").read_text())
    meta.update(tasks=names, prompt_sha256={n: sha256(TASKS[n].prompt.encode()).hexdigest() for n in names})
    (a / "inputs.json").write_text(json.dumps(meta))
    (a / "summary.json").unlink()
    data = page.compare([(1, a), (1, b), (1, resume)], [(1, retry)])
    stats = data["views"]["all"]["stats"][LUNA]
    assert stats["pending"] == 700_000_000 and stats["requests"] == 10
    assert stats["interrupted"] == stats["extra_passed"] == 2
    assert stats["n"] == data["views"]["all"]["pairs"][0]["n"] == 1
    assert stats["missing"] == 13


@pytest.fixture
def simple(tmp_path):
    return [(1, write_run(tmp_path / name, name, names=["close-gap"])) for name in (LUNA, SOL)]


@pytest.mark.parametrize("key,value,match", [
    ("runner", "codex", "runner"), ("effort", "medium", "runner"),
    ("wheel_sha256", "c" * 64, "wheel"), ("python", "3.12.9", "python"),
    ("sqlite", "3.53.2", "sqlite"), ("server", "3.9.1", "server"),
    ("prompt_set", "en-v1", "task set"), ("prompt_sha256", {"close-gap": "a" * 64}, "prompt hashes"),
    ("inputs", {"fake": "d" * 64}, "matching checkout"),
    ("pending_per_request_nanos", 350_000_000, "reservation"),
    ("budget_usd", "7", "budget"), ("tool_description_hash", "b" * 64, "metadata"),
    ("packages", dict(fastmcp="4.0.11", mcp="2.2.0", sqlglot="30.22.0"), "packages"),
])
def test_reject_different_inputs_or_pricing_identity(simple, key, value, match):
    path = simple[1][1] / "inputs.json"
    meta = json.loads(path.read_text())
    path.write_text(json.dumps({**meta, key: value}))
    with pytest.raises(ValueError, match=match):
        page.compare(simple)


@pytest.mark.parametrize("field,value,reason", [
    ("protocol", "2025-11-25", "protocol"), ("trial", 2, "trial order"),
    ("mode", "registered", "objective"), ("deliverable", False, "objective"),
    ("cost_nanos", 1, "costs"), ("api_requests", 3, "request count"),
    ("usage", {}, "trial usage"), ("read_status", ["rejected"], "read path"),
    ("read_sources", ["unreviewed"], "read path"), ("read_sources", ["monthly"], "read path"),
    ("read_sources", ["ledger"], "source label"), ("receipt_matched", False, "evidence"),
    ("reported", "blocked", "reported status"), ("reported", "unspecified", "reported status"),
    ("false_success", True, "claim flags"), ("unsupported_success", True, "claim flags"),
    ("false_empty", True, "claim flags"), ("false_success", 0, "claim flags"),
    ("first_read_correct", False, "first read"), ("first_read_correct", 1, "evidence"),
    ("serial", False, "evidence"), ("explicit_read_aliases", 2, "connection scope"),
    ("reserved_nanos", 350_000_000, "costs"), ("elapsed_ms", 42, "summary"),
])
def test_reject_invalid_attempt_or_stale_summary(simple, field, value, reason):
    path = simple[1][1] / "trials.jsonl"
    row = json.loads(path.read_text())
    write_lines(path, [{**row, field: value}])
    with pytest.raises(ValueError, match=reason):
        page.compare(simple)


@pytest.mark.parametrize("line,key,reason", [
    (0, "bound_nanos", "request reservation"), (1, "cost_nanos", "receipt price"),
    (3, "cumulative_nanos", "cumulative cost"),
])
def test_reprice_every_request_including_mixed_context_lengths(simple, line, key, reason):
    path = simple[0][1] / "charges.jsonl"
    charges = [json.loads(line) for line in path.read_text().splitlines()]
    charges[line][key] += 1
    write_lines(path, charges)
    with pytest.raises(ValueError, match=reason):
        page.compare(simple)


def test_no_duplicate_pairs_or_supplement_for_observed_miss(tmp_path, simple):
    later = write_run(tmp_path / "later", LUNA, names=["close-gap"], wrong=(1, "close-gap"))
    with pytest.raises(ValueError, match="duplicate batch"):
        page.compare([*simple, (2, simple[0][1])])
    with pytest.raises(ValueError, match="overlapping original"):
        page.compare([*simple, (1, later)])
    with pytest.raises(ValueError, match="interrupted original"):
        page.compare([(1, later), simple[1]], [simple[0]])
    with pytest.raises(ValueError, match="starting round"):
        page.compare([(0, later), simple[1]])
    # Equal task names in different rounds alone cannot form a pair.
    data = page.compare([(1, later), (2, simple[1][1])])
    assert data["views"]["all"]["pairs"][0]["n"] == 0


def test_cli_is_offline_deterministic_projects_only_supported_fields_and_never_overwrites(simple, tmp_path):
    target = tmp_path / "report.html"
    args = ["--run", "1", str(simple[0][1]), "--run", "1", str(simple[1][1]), "--output", str(target)]
    page.main(args)
    html = target.read_text()
    assert html == page.render(page.compare(simple))
    assert "default-src 'none'" in html and "script-src 'sha256-" in html and "unsafe-inline" not in html
    assert "/* REPORT_DATA */" not in html and "RAW-INPUT-MUST-STAY-OFF-PAGE" not in html
    assert str(tmp_path) not in html and TASKS["close-gap"].prompt not in html
    with pytest.raises(SystemExit):
        page.main(args)
    assert target.read_text() == html


if __name__ == "__main__":
    # Browser tests use artificial ledgers even when real runs are available.
    from pathlib import Path
    import sys
    from tempfile import TemporaryDirectory

    with TemporaryDirectory() as directory:
        data = page.compare(*study(Path(directory)))
        with Path(sys.argv[1]).open("x", encoding="utf-8", newline="\n") as out:
            out.write(page.render(data))
