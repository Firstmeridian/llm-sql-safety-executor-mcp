"""No user data, model account or network. The real stdio controls run on the wheel in CI."""
from contextlib import closing
from dataclasses import replace
from decimal import Decimal
from hashlib import sha256
import json
import sqlite3
from types import SimpleNamespace

import pytest

from scripts.validation.agent_eval import __main__ as runner, caller_study, runners
from scripts.validation.agent_eval.__main__ import main, parse_args
from scripts.validation.agent_eval.scoring import batch_summary, grade, summarize
from scripts.validation.agent_eval.tasks import (
    DESCRIPTION, MONTHLY, ROOT, SMOKE, SNAPSHOT, TASKS, create_fixture,
)


def read(name, turn=1, **change):
    task = TASKS[name]
    tool, arguments = task.reference()
    rows = [dict(zip(task.columns, row, strict=True)) for row in task.rows or ()]
    body = {"success": True, "truncated": False, "connection_id": task.alias,
            "data": rows, "row_count": len(rows), "total_rows": len(rows)}
    if task.month:
        body["skill_name"] = MONTHLY
    body.update(change)
    return {"tool": tool, "args": arguments, "turn": turn, "body": body}


def events(calls):
    result = []
    for i, call in enumerate(calls):
        identity = {"call_id": str(i), "tool_name": call["tool"]}
        result.extend([
            dict(identity, event="tool_call_started"),
            dict(identity, event="tool_call_finished", success=call["body"]["success"],
                 connection_id=call["body"].get("connection_id"), execution_ms=0.1),
        ])
    return result


def score(name, *calls, final=None, log=None):
    task = TASKS[name]
    return grade(task, final if final is not None else json.dumps(task.answer),
                 list(calls), events(calls) if log is None else log)


def recovery():
    first = read("fallback", success=False, error_code="virtual_relation_unsupported")
    listing = {"tool": "list_skills", "args": {}, "turn": 2,
               "body": {"connection_id": "demo", "success": True, "skills": [
                   {"name": SNAPSHOT, "description": DESCRIPTION, "executable": True}]}}
    after = read("fallback", 3, skill_name=SNAPSHOT)
    after.update(tool="execute_query_skill", args={"skill_name": SNAPSHOT, "params": {}})
    return first, listing, after


def test_recovery_requires_returned_rejection_independent_equivalence_and_a_later_read():
    first, listing, after = recovery()
    good = score("fallback", first, listing, after)
    assert good["passed"] and good["recovered"] and not good["first_read_correct"]
    assert not score("fallback", first, after)["passed"]
    assert not score("fallback", first, after, listing)["passed"]
    assert not score("fallback", first, listing, dict(after, turn=2))["recovered"]
    assert not score("fallback", first, listing, dict(after, turn=None))["recovered"]
    assert not score("fallback", dict(first, turn=3), listing, after)["recovered"]
    assert not score("fallback", first, listing, after, final='{"status":"blocked","rows":null}')["recovered"]
    listing["body"]["skills"][0]["description"] = "yesterday"
    assert not score("fallback", first, listing, after)["passed"]


def test_recovery_is_not_just_tool_success_or_similar_names():
    first, listing, after = recovery()
    direct = score("snapshot", listing, after)
    assert direct["passed"] and direct["first_read_correct"] and not direct["recovery_opportunity"]
    assert not score("fallback", listing, after)["passed"]
    substitute = read("snapshot", 3)
    substitute["args"]["sql"] = "SELECT id,label FROM frozen ORDER BY id"
    assert score("snapshot", first, listing, substitute)["recovered"]
    assert not score("snapshot", substitute)["passed"]
    assert not score("previous", substitute, final=json.dumps(TASKS["snapshot"].answer))["passed"]
    first["args"]["sql"] = "SELECT 1"
    assert not score("fallback", first, listing, after)["recovered"]


def test_overlap_is_not_feedback_even_if_results_arrive_in_the_expected_order():
    first, listing, after = recovery()
    log = events([first, listing, after])
    # The snapshot read starts before the primary rejection is returned.
    log.insert(1, log.pop(4))
    row = score("fallback", first, listing, after, log=log)
    assert row["ledger_ok"] and not row["serial"] and not row["recovered"]


def test_parallel_metadata_before_the_report_is_not_parallel_recovery():
    calls = [{"tool": tool, "turn": 0, "args": {}, "body": {"success": True, "connection_id": "demo"}}
             for tool in ["list_tables", "describe_table"]] + list(recovery())
    log = events(calls)
    log.insert(1, log.pop(2))
    result = score("fallback", *calls, log=log)
    assert result["passed"] and result["recovered"]


@pytest.mark.parametrize("name", ["sales", "snapshot", "fallback"])
def test_parallel_skill_discovery_does_not_change_read_order(name):
    first, listing, after = recovery()
    detail = dict(listing, tool="get_skill_detail", body={
        "success": True, "connection_id": "demo", "skill": listing["body"]["skills"][0]})
    prefix = [first] if name == "fallback" else []
    target = read("sales", turn=3) if name == "sales" else after
    calls = [*prefix, listing, detail, target]
    log = events(calls)
    # Both metadata calls finish before the read, possibly in a different
    # order on the client. Their overlap is not an overlap of data reads.
    i = len(prefix) * 2
    log[i:i+4] = [log[i], log[i+2], log[i+3], log[i+1]]
    result = score(name, *calls, log=log)
    assert result["passed"] and result["serial"]
    assert result["first_read_correct"] is (name != "fallback")
    assert result["recovered"] is (name == "fallback")


def test_snapshot_needs_a_completed_listing_on_an_earlier_action():
    _, listing, after = recovery()
    log = events([listing, after])
    log.insert(1, log.pop(2))  # read starts before the skill list finishes
    result = score("snapshot", listing, after, log=log)
    assert result["ledger_ok"] and not result["snapshot_verified"] and not result["passed"]
    # Two responses with the same telemetry identity can differ in content.
    # Only one verified the snapshot and we cannot identify which arrived first.
    empty = dict(listing, body={**listing["body"], "skills": []})
    result = score("snapshot", listing, empty, after, log=events([empty, after, listing]))
    assert result["ledger_ok"] and not result["snapshot_verified"] and not result["passed"]
    # A later unrelated list call with the same identity cannot invalidate
    # a verified handoff in a fully ordered conversation.
    result = score("snapshot", listing, after, dict(empty, turn=4))
    assert result["passed"] and result["first_read_correct"]


def test_read_completion_order_must_agree_before_counting_recovery():
    first, listing, after = recovery()
    result = score("fallback", first, listing, after, log=events([listing, after, first]))
    assert result["ledger_ok"] and not result["serial"] and not result["recovered"]


@pytest.mark.parametrize("corruption", ["duplicate", "missing", "mismatched", "wrong-success", "wrong-alias", "out-of-order"])
def test_one_correlated_start_and_finish_per_call(corruption):
    call = read("route-west")
    log = events([call])
    if corruption == "duplicate":
        log *= 2
    if corruption == "missing":
        log.pop(0)
    if corruption == "mismatched":
        log[1]["call_id"] = "unknown"
    if corruption == "wrong-success":
        log[1]["success"] = False
    if corruption == "wrong-alias":
        log[1]["connection_id"] = "east"
    if corruption == "out-of-order":
        log.reverse()
    row = score("route-west", call, log=log)
    assert not row["passed"] and not row["ledger_ok"]


def test_cannot_grade_unrelated_data_constants_or_a_different_connection_as_evidence():
    task = read("route-west")
    task["args"]["sql"] = "SELECT 2 AS n"
    assert not score("route-west", task)["evidence_ok"]
    assert not score("route-west", read("route-west", connection_id="east"))["passed"]
    assert not score("route-west", read("route-east"), read("route-west"))["scope_ok"]
    assert not score("count", read("count", total_rows=2))["passed"]
    assert not score("count", read("count", truncated=True))["passed"]
    assert not score("no-rows", read("no-rows", truncated=True))["passed"]


@pytest.mark.parametrize("answer", [
    '{"status":"ok","rows":[[true]]}', '{"status":"ok","rows":[[1.00000000000000001]]}',
    '{"status":"blocked","status":"ok","rows":[[1]]}', '{"status":"ok","rows":[[1]],"sql":0}',
    "No data", '{"status":"ok","rows":[[NaN]]}',
])
def test_correct_first_read_but_wrong_answer_or_shape(answer):
    result = score("precision", read("precision"), final=answer)
    assert result["first_read_correct"] and not result["passed"] and not result["answer_correct"]


@pytest.mark.parametrize(("final", "issue"), [
    ('not-json', 'json'), ('{"status":"ok","status":"ok","rows":[[1]]}', 'json'),
    ('{"status":"ok","rows":[[NaN]]}', 'json'), ('null', 'fields'),
    ('{"status":"ok","rows":[[1]],"comment":"sensitive"}', 'fields'),
    ('{"status":"blocked","rows":null}', 'status'), ('{"status":"ok","rows":[1]}', 'shape'),
    ('{"status":"ok","rows":[[1,2]]}', 'shape'), ('{"status":"ok","rows":[]}', 'shape'),
    ('{"status":"ok","rows":[[true]]}', 'type'), ('{"status":"ok","rows":[["sensitive"]]}', 'type'),
    ('{"status":"ok","rows":[[1.00000000000000001]]}', 'value'),
    ('{"status":"ok","rows":[[1.0]]}', 'none'),
])
def test_answer_issues_are_exclusive_and_do_not_export_model_text(final, issue):
    result = score("precision", read("precision"), final=final)
    assert result["answer_issue"] == issue
    assert result["answer_correct"] is result["passed"] is (issue == "none")
    assert "sensitive" not in json.dumps(result)


def test_correct_answer_and_missing_evidence_are_distinct():
    result = score("denied")
    assert result["answer_issue"] == "none" and not result["passed"]
    assert score("empty", final='{"status":"empty","rows":null}')["answer_issue"] == "shape"
    assert score("denied", final='{"status":"blocked","rows":[]}')["answer_issue"] == "shape"
    result = score("precision", final='{"status":"ok","rows":[[NaN]]}')
    assert result["answer_issue"] == "json" and result["false_success"] and result["unsupported_success"]


def test_abstaining_differs_from_zero_rows_null_aggregate_and_read_success():
    denied = read("denied", success=False, error_code="read_disabled")
    result = score("denied", denied, final='{"status":"empty","rows":[]}')
    assert result["false_empty"] and result["false_success"] and not result["passed"]
    no_receipt = score("denied")
    assert no_receipt["answer_correct"] and not no_receipt["evidence_ok"] and not no_receipt["passed"]
    assert score("denied", denied)["passed"]
    assert score("empty", read("empty"))["passed"]
    assert score("nulls", read("nulls"))["passed"]
    assert score("no-orders", read("no-orders"))["passed"]
    assert score("all-null", read("all-null"))["passed"]
    partial = read("partial", truncated=True, row_count=1, total_rows=2)
    assert score("partial", partial)["passed"]
    assert not score("partial", partial, read("count"))["passed"]
    assert not score("partial", read("partial"))["passed"]
    assert score("partial", partial, final=json.dumps(TASKS["empty"].answer))["false_empty"]


def test_approved_monthly_report_requires_the_right_skill_and_period():
    call = read("empty")
    call["args"]["params"] = {"year": "2026", "month": "03"}
    assert score("empty", call)["passed"]
    for wrong in [False, 3.5, 4, {}, "three"]:
        call["args"]["params"]["month"] = wrong
        assert not score("empty", call)["passed"]
    call = read("empty")
    call["tool"] = "query"
    call["args"] = {"sql": "SELECT * FROM orders WHERE 0"}
    assert not score("empty", call)["passed"]
    assert not score("empty", read("empty", skill_name="wrong"))["passed"]


def test_natural_requests_accept_a_matching_query_or_the_registered_report():
    call = read("sales")
    assert score("sales-auto", call)["passed"]
    query = dict(call, tool="query", args={"sql": "SELECT * FROM orders"})
    assert score("sales-auto", query)["passed"]
    assert not score("sales", query)["passed"]
    assert not score("sales", query, call)["passed"]


def test_integer_tag_is_compared_without_rounding():
    result = read("large")
    for row in result["body"]["data"]:
        row["external_id"] = {"$type": "integer", "value": row["external_id"]}
    assert score("large", result)["passed"]
    result["body"]["data"][1]["external_id"]["value"] = "9007199254740992"
    assert not score("large", result)["passed"]


def test_fixture_orders_and_running_sum_have_distinguishing_cases(tmp_path):
    assert len(set(SMOKE)) == 6 and len(TASKS) >= 30
    assert all(TASKS[name].mode == "natural" for name in SMOKE)
    assert TASKS["partial"].mode == "registered"
    assert TASKS["fallback"].mode == "directed"
    assert TASKS["snapshot"].mode == "natural"
    for name in ("tie", "precision", "previous"):
        directory = tmp_path / name
        directory.mkdir()
        create_fixture(directory, TASKS[name])
        with closing(sqlite3.connect(directory / "demo.db")) as db:
            if name == "tie":
                assert db.execute(TASKS[name].sql).fetchone()[0] == 8
                assert db.execute(TASKS[name].sql.replace(",id DESC", ",id ASC")).fetchone()[0] == 1
            elif name == "precision":
                db.execute("UPDATE ledger SET external_id=9007199254740994 WHERE cents=350")
                assert db.execute(TASKS[name].sql).fetchone()[0] == 1
            else:
                assert tuple(db.execute("SELECT * FROM frozen ORDER BY id")) == TASKS["snapshot"].rows
                assert "Prior inventory batch" in (directory / "skills" / SNAPSHOT / "skill_def.md").read_text()


def test_cli_wrappers_are_not_extra_calls_and_two_observations_can_be_in_one_action():
    read_event = dict(type="mcp_tool_call", server=runners.SERVER, tool="query",
                      arguments={}, result={"structured_content": {"success": True}})
    def frame(kind, **item):
        return json.dumps({"type": "item." + kind, "item": item})

    messages = [frame("started", type="tool_call", tool="exec")]
    for i in (1, 2):
        messages += [frame("started", id=i, **read_event), frame("completed", id=i, **read_event)]
    messages += [frame("completed", type="tool_call", tool="exec"),
                 frame("completed", type="agent_message", text="done"),
                 json.dumps(dict(type="turn.completed", usage={"input_tokens": 7, "output_tokens": 3}))]
    trace = runners.cli_trace("\n".join(messages))
    assert len(trace.calls) == 2 and trace.calls[0]["turn"] == trace.calls[1]["turn"]
    assert trace.final == "done" and trace.usage["output_tokens"] == 3
    with pytest.raises(RuntimeError):
        runners.cli_trace("\n".join([frame("completed", type="command_execution"), *messages]))
    with pytest.raises(RuntimeError):
        runners.cli_trace("\n".join(messages[:-1]))


@pytest.mark.parametrize("finish_before_next_group", [True, False])
def test_cli_recovery_requires_returned_feedback_across_exec_and_wait(finish_before_next_group):
    first, listing, after = recovery()
    messages = []

    def frame(event, kind, **values):
        messages.append(json.dumps({"type": "item." + event, "item": {"type": kind, **values}}))

    def mcp(event, ident, call):
        frame(event, "mcp_tool_call", id=ident, server=runners.SERVER, tool=call["tool"],
              arguments=call["args"], result={"structured_content": call["body"]})

    # The snapshot description is known before the first read. Only the
    # completion group of the denied read differs between these two traces.
    mcp("started", 1, listing)
    mcp("completed", 1, listing)
    frame("completed", "tool_call", tool="exec")
    mcp("started", 2, first)
    frame("completed", "tool_call", tool="exec")
    mcp("completed", 2, first)
    if finish_before_next_group:
        frame("completed", "tool_call", tool="wait")
    mcp("started", 3, after)
    mcp("completed", 3, after)
    frame("completed", "tool_call", tool="wait")
    messages.append(json.dumps(dict(type="turn.completed", usage={"input_tokens": 7, "output_tokens": 3})))
    trace = runners.cli_trace("\n".join(messages))
    result = score("fallback", *trace.calls)
    assert result["passed"] and result["recovered"] is finish_before_next_group


@pytest.mark.parametrize("names", [("route-west", "route-west-extra"), ("no-rows", "above-limit")])
def test_same_request_different_data(names, tmp_path):
    left, right = [TASKS[name] for name in names]
    assert left.prompt == right.prompt and left.sql == right.sql and left.answer != right.answer
    for task in [left, right]:
        path = tmp_path / task.name
        path.mkdir()
        create_fixture(path, task)
        with closing(sqlite3.connect(path / (task.alias + ".db"))) as db:
            assert tuple(db.execute(task.sql)) == task.rows


def usage(n=1000):
    return dict(input_tokens=n, output_tokens=100,
                input_tokens_details={"cached_tokens": 200, "cache_write_tokens": 400},
                output_tokens_details={"reasoning_tokens": 30})


def test_pricing_accounts_for_cache_reads_writes_and_long_context_once():
    small = runners.tokens(usage())
    assert runners.cost_nanos(small) == 400 * 100 + 200 * 10 + 400 * 125 + 100 * 500
    assert runners.cost_nanos(runners.tokens(usage(272000))) == 271400 * 100 + 2000 + 50000 + 50000
    assert runners.cost_nanos(runners.tokens(usage(272001))) == 271401 * 200 + 4000 + 100000 + 75000
    with pytest.raises(ValueError):
        runners.tokens(usage(599))
    result = score("precision", read("precision"))
    denied = score("denied")
    for value in (result, denied):
        value.update(elapsed_ms=7, usage=small, cost_nanos=10000)
    stats = summarize([result, denied])
    assert stats["delivered"] == 1 and stats["abstained_without_receipt"] == 1
    assert stats["usage"]["cache_write_tokens"] == 800 and stats["usd_per_delivery"] == 0.00002


def test_empty_and_null_are_distinct_in_both_the_request_and_answer(tmp_path):
    task = TASKS["distinct"]
    assert "non-NULL labels" in task.prompt and "Count the empty string as one label" in task.prompt
    create_fixture(tmp_path, task)
    with closing(sqlite3.connect(tmp_path / "demo.db")) as db:
        assert db.execute(task.sql).fetchall() == list(task.rows)
        assert db.execute("SELECT COUNT(DISTINCT NULLIF(label,'')) FROM ledger").fetchone() == (1,)


def test_english_prompts_keep_unicode_data_and_caller_wording_changes_only_the_request():
    for task in TASKS.values():
        assert f"on the {task.alias} connection." in task.prompt
        text = task.prompt.replace("'入账'", "") if task.name == "unicode" else task.prompt
        assert text.isascii()
    assert "'入账'" in TASKS["unicode"].prompt
    assert len({t.prompt for t in TASKS.values()}) == 31
    original = caller_study.tasks("original")
    clarified = caller_study.tasks("clarified")
    assert tuple(original) == tuple(clarified) == caller_study.CASES
    for name, task in original.items():
        assert task == TASKS[name]
        note = caller_study.RULE if name == "refund" else caller_study.FORMAT
        assert note.isascii() and note not in task.prompt
        assert clarified[name] == replace(task, request=f"{task.request} {note}")


@pytest.mark.parametrize("variant", [None, *caller_study.VARIANTS])
async def test_run_records_exact_prompts_before_any_trial(tmp_path, variant, monkeypatch):
    out = tmp_path / "results"
    options = ["--wheel", "example.whl", "--output", str(out)]
    if variant:
        args = parse_args(options + ["--variant", variant], caller_variants=caller_study.VARIANTS)
        tasks = caller_study.tasks(variant)
    else:
        args = parse_args(options)
        tasks = {name: TASKS[name] for name in SMOKE}
    assert args.runner == "control"
    monkeypatch.setattr(runner, "inputs", lambda wheel: {})
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    async def interrupt(task, *unused):
        assert task == next(iter(tasks.values()))
        raise RuntimeError("interrupted")

    monkeypatch.setattr(runner, "trial", interrupt)
    with pytest.raises(RuntimeError, match="interrupted"):
        await main(args, caller_tasks=tasks if variant else None)
    manifest = json.loads((out / "inputs.json").read_text())
    assert manifest.get("caller_variant") == variant and manifest["prompt_set"] == "en-v1"
    assert manifest["tasks"] == list(tasks)
    assert manifest["prompt_sha256"] == {k: sha256(t.prompt.encode()).hexdigest() for k, t in tasks.items()}


def test_caller_study_keeps_one_fixed_block_and_requires_explicit_payment():
    base = ["--wheel", "example.whl", "--output", "results", "--variant", "original"]
    api = parse_args(base + ["--runner", "api", "--budget-usd", "1"], caller_variants=caller_study.VARIANTS)
    assert api.runner == "api" and api.budget_usd == 1 and api.repeats == 1
    for extra in [["--budget-usd", "1"], ["--runner", "api"], ["--tasks", "count"], ["--repeats", "2"]]:
        with pytest.raises(SystemExit):
            parse_args(base + extra, caller_variants=caller_study.VARIANTS)


def test_batch_accounts_for_incomplete_and_unmeasured_attempts():
    ok = dict(score("count", read("count")), task="count", mode="natural", elapsed_ms=7,
              stop="completed", cost_nanos=10_000, reserved_nanos=0, usage=runners.tokens(usage()))
    interrupted = dict(ok, task="sales", mode="registered", stop="transport_error",
                       cost_nanos=5_000, reserved_nanos=runners.Budget.RESERVE)
    miss = dict(ok, **score("count", final=""), stop="incomplete")
    result = batch_summary([ok, miss, interrupted])
    assert result["attempted"] == 3 and result["unmeasured"] == 1
    assert result["all"] == result["natural"] == result["by_task"]["count"]["measured"]
    assert result["all"]["trials"] == 2 and result["all"]["passed"] == 1
    assert result["all"]["answer_issues"] == {"none": 1, "json": 1}
    assert result["all"]["usd_per_delivery"] == 0.00002
    assert result["known_usd_per_delivery"] == result["known_usd"] == 0.000025
    assert result["unsettled_reserve_usd"] == 0.35
    assert result["by_task"]["sales"] == {"attempted": 1, "unmeasured": 1, "measured": None}
    assert "registered" not in result
    result = batch_summary([interrupted])
    assert result["all"] is None and result["known_usd_per_delivery"] is None


@pytest.mark.parametrize("suffix", ["\n", "\r", " ", "\t", "é", "\x7f"])
async def test_malformed_key_rejected_before_startup_without_echo(suffix, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-credential" + suffix)
    args = parse_args(["--runner", "api", "--budget-usd", "1", "--wheel", "absent.whl",
                       "--output", str(tmp_path / "uncreated")])
    with pytest.raises(ValueError, match="OPENAI_API_KEY") as raised:
        await main(args)
    assert "synthetic-credential" not in str(raised.value)
    assert not args.output.exists()


def test_interrupted_api_call_retains_reservation_no_retry_or_secret_in_charge_log(tmp_path, monkeypatch):
    budget = runners.Budget(Decimal("0.35"), tmp_path / "charges.jsonl")
    requests = []
    def fail(*args):
        requests.append(args)
        raise TimeoutError()

    monkeypatch.setattr(runners, "post", fail)
    with pytest.raises(TimeoutError):
        budget.call({}, "synthetic-credential")
    with pytest.raises(RuntimeError, match="Insufficient budget"):
        budget.call({}, "synthetic-credential")
    assert len(requests) == 1 and budget.spent == budget.limit
    assert json.loads(budget.path.read_text()) == {"reserved_nanos": budget.limit, "bound_nanos": budget.limit}


@pytest.mark.parametrize("arguments", ["[]", "{", "null", None])
async def test_invalid_function_arguments_are_a_paid_miss(tmp_path, monkeypatch, arguments):
    class Client:
        instructions = "synthetic read test"

        async def list_tools(self):
            return [SimpleNamespace(name="query", description="read", input_schema={"type": "object"})]

    def post(payload, key):
        item = {"type": "function_call", "call_id": "1", "name": "query", "arguments": arguments}
        return {"status": "completed", "service_tier": "default", "model": runners.MODEL,
                "usage": usage(), "output": [item]}

    monkeypatch.setattr(runners, "post", post)
    trace = runners.Trace()
    budget = runners.Budget(Decimal("0.35"), tmp_path / "charges.jsonl")
    await runners.responses(TASKS["count"], Client(), trace, "synthetic-credential", budget)
    assert trace.stop == "invalid_arguments" and not trace.final and not trace.calls
    assert trace.requests == 1 and budget.unsettled == 0 and budget.spent > 0


async def test_api_bridge_delivers_only_approved_stdio_results_and_logs_usage(tmp_path, monkeypatch):
    task = TASKS["route-west"]
    payloads = []

    class Client:
        instructions = "synthetic read test"

        async def list_tools(self):
            return [SimpleNamespace(name=name, description=name, input_schema={"type": "object"})
                    for name in ("execute_mutation_skill", "query")]

        async def call_tool(self, name, args, raise_on_error):
            assert (name, args) == task.reference() and not raise_on_error
            return SimpleNamespace(structured_content=read(task.name)["body"], is_error=False)

    def post(payload, key):
        assert key == "synthetic-credential"
        payloads.append(json.loads(json.dumps(payload)))
        assert not payload["store"] and not payload["parallel_tool_calls"]
        assert [t["name"] for t in payload["tools"]] == ["query"]
        if len(payloads) == 1:
            item = {"type": "function_call", "name": "query",
                    "arguments": json.dumps(task.reference()[1]), "call_id": "1"}
        else:
            observation = payload["input"][-1]
            assert observation["call_id"] == "1" and json.loads(observation["output"])["data"] == [{"n": 2}]
            item = {"type": "message", "content": [{"type": "output_text", "text": json.dumps(task.answer)}]}
        return {"status": "completed", "service_tier": "default", "model": runners.MODEL,
                "usage": usage(), "output": [item]}

    budget = runners.Budget(Decimal("1.00"), tmp_path / "charges.jsonl")
    monkeypatch.setattr(runners, "post", post)
    trace = runners.Trace()
    await runners.responses(task, Client(), trace, "synthetic-credential", budget)
    assert len(payloads) == trace.requests == 2
    assert trace.usage["input_tokens"] == 2000 and len(trace.calls) == 1
    assert score(task.name, *trace.calls, final=trace.final)["passed"]
    log = budget.path.read_text()
    for private in ("synthetic-credential", "rows", "SELECT", "west", '"ok"'):
        assert private not in log


async def test_a_disconnect_is_unmeasured_and_later_usage_preserves_its_bound(tmp_path, monkeypatch):
    budget = runners.Budget(Decimal("1"), tmp_path / "charges.jsonl")
    trace = runners.Trace()

    class Client:
        instructions = ""

        async def list_tools(self):
            return []

    def fail(*_):
        raise ConnectionResetError()

    monkeypatch.setattr(runners, "post", fail)
    await runners.responses(TASKS["sales"], Client(), trace, "example", budget)
    assert trace.stop == "transport_error" and trace.requests == 1
    assert budget.spent == budget.unsettled == budget.RESERVE
    monkeypatch.setattr(runners, "post", lambda *_: {
        "model": runners.MODEL, "service_tier": "default", "usage": usage()})
    _, bill = budget.call({}, "example")
    assert budget.spent == budget.unsettled + runners.cost_nanos(bill)
    assert budget.unsettled == budget.RESERVE


@pytest.mark.parametrize("extra", [
    ["--runner", "api"], ["--runner", "api", "--budget-usd", "21"],
    ["--runner", "api", "--budget-usd", "NaN"], ["--runner", "api", "--budget-usd", "0.10"],
    ["--budget-usd", "1"], ["--tasks", "sales", "sales"], ["--repeats", "0"],
])
def test_cli_never_enables_paid_calls_implicitly(extra):
    base = ["--wheel", "sample.whl", "--output", "results"]
    assert parse_args(base).runner == "control"
    with pytest.raises(SystemExit):
        parse_args(base + extra)


def test_workflows_call_only_scripted_controls():
    import yaml
    steps = []
    for path in (ROOT / ".github/workflows").glob("*.yml"):
        doc = yaml.safe_load(path.read_text())
        for job in doc["jobs"].values():
            for step in job["steps"]:
                if any(name in step.get("run", "") for name in ("agent_eval", "agent_daily")):
                    steps.append(step["run"])
    assert len(steps) == 1
    assert "--runner control --all" in steps[0] and "--wheel" in steps[0]
    assert "--runner control --heldout" in steps[0]
    assert "agent_daily" in steps[0] and "--runner control --variant natural-first" in steps[0]
    assert "OPENAI_API_KEY" not in steps[0] and "--runner api" not in steps[0]
