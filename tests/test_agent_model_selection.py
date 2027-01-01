"""Offline checks of task identity, request rates and unsettled API reservations."""
from decimal import Decimal
from hashlib import sha256
import json

import pytest

from scripts.validation.agent_eval import __main__ as cli, heldout, runners


BASE = ["--wheel", "synthetic.whl", "--output", "results"]
MODELS = [
    ("gpt-6-luna", "0.35", (100, 500, 10, 125), (200, 750, 20, 250)),
    ("gpt-6.1-terra", "3.5", (1000, 5000, 50, 1250), (2000, 7500, 100, 2500)),
    ("gpt-6.2-sol", "7", (2000, 10000, 100, 2500), (4000, 15000, 200, 5000)),
]


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(runners, "post", lambda *_: pytest.fail("Unexpected API request"))


@pytest.mark.parametrize("options", [
    ["--heldout", "--all"], ["--heldout", "--tasks", "count"],
    ["--heldout", "--tasks", "close-month", "close-month"], ["--tasks", "close-month"],
    ["--model", "gpt-6-luna"], ["--runner", "codex", "--model", "gpt-6.1-terra"],
    ["--runner", "api", "--model", "other", "--budget-usd", "20"],
    ["--runner", "api", "--model", "gpt-6.2-sol", "--budget-usd", "20.000000001"],
    ["--runner", "api", "--budget-usd", "bad"],
])
def test_no_cross_group_or_implicit_model_selection(options):
    with pytest.raises(SystemExit):
        cli.parse_args(BASE + options)


def test_baseline_defaults_are_unchanged():
    args = cli.parse_args(BASE)
    assert not args.all and not args.heldout and args.tasks is None and args.runner == "control"
    args = cli.parse_args(BASE + ["--runner", "api", "--budget-usd", "0.35", "--all"])
    assert args.all and not args.heldout and args.model == "gpt-6-luna"


@pytest.mark.parametrize("model,minimum,short,long", MODELS)
def test_integer_rates_and_per_request_reservation(model, minimum, short, long, tmp_path):
    options = BASE + ["--runner", "api", "--model", model, "--budget-usd"]
    args = cli.parse_args(options + [minimum])
    reserve = int(Decimal(minimum) * 10**9)
    with pytest.raises(SystemExit):
        cli.parse_args(options + [str(Decimal(minimum) - Decimal("0.000000001"))])
    budget = runners.Budget(args.budget_usd, tmp_path / "charges.jsonl", model)
    assert budget.reserve_nanos == budget.limit == reserve
    for n, (normal, output, read, write) in ((272000, short), (272001, long)):
        bill = dict(input_tokens=n, output_tokens=17, cached_input_tokens=121, cache_write_tokens=30)
        assert runners.cost_nanos(bill, model) == (n - 151) * normal + 17 * output + 121 * read + 30 * write
    assert (1_050_000 * long[3] + runners.MAX_OUTPUT * long[1]) * 11 <= 10 * reserve
    with pytest.raises(ValueError, match="disagrees"):
        budget.call({"model": "other"}, "synthetic")
    assert budget.spent == budget.unsettled == 0 and not budget.path.read_bytes()


def reply(model, output):
    return {
        "model": model, "service_tier": "default", "status": "completed", "output": output,
        "usage": {
            "input_tokens": 1000, "output_tokens": 100,
            "input_tokens_details": {"cached_tokens": 200, "cache_write_tokens": 400},
            "output_tokens_details": {"reasoning_tokens": 23},
        },
    }


@pytest.mark.parametrize("fault", ["model", "service_tier", "cache"])
def test_unpriced_response_keeps_the_selected_models_full_reserve(tmp_path, monkeypatch, fault):
    budget = runners.Budget(Decimal("7"), tmp_path / "charges.jsonl", "gpt-6.2-sol")
    response = reply(budget.model, [])
    if fault == "cache":
        response["usage"]["input_tokens_details"]["cache_write_tokens_details"] = {"ttl_12h_tokens": 1}
    else:
        response[fault] = "unexpected"
    monkeypatch.setattr(runners, "post", lambda *_: response)
    with pytest.raises((RuntimeError, ValueError), match="Unpriced|Unrecognized"):
        budget.call({"model": budget.model}, "synthetic")
    assert budget.spent == budget.unsettled == 7_000_000_000
    with pytest.raises(RuntimeError, match="Insufficient budget"):
        budget.call({"model": budget.model}, "synthetic")
    assert json.loads(budget.path.read_text()) == {"reserved_nanos": budget.limit, "bound_nanos": budget.limit}


@pytest.fixture
def local_run(tmp_path, monkeypatch):
    from fastmcp import Client
    from sql_safety_executor import create_server, load_config

    out = tmp_path / "results"
    monkeypatch.setattr(cli, "inputs", lambda wheel: {"wheel_sha256": "0" * 64})
    monkeypatch.setattr(cli, "client_for", lambda path: Client(create_server(load_config(path))))
    return out, ["--wheel", "synthetic.whl", "--output", str(out), "--heldout"]


async def test_heldout_control_uses_all_sixteen_real_fixtures(local_run):
    out, options = local_run
    assert await cli.main(cli.parse_args(options)) == 0
    manifest = json.loads((out / "inputs.json").read_text())
    assert manifest["prompt_set"] == "en-heldout-v1" and manifest["tasks"] == list(heldout.TASKS)
    assert manifest["prompt_sha256"] == {
        k: sha256(t.prompt.encode()).hexdigest() for k, t in heldout.TASKS.items()
    }
    assert "requested_model" not in manifest and not (out / "charges.jsonl").exists()
    summary = json.loads((out / "summary.json").read_text())
    assert summary["all"]["passed"] == summary["attempted"] == 16
    assert summary["natural"]["trials"] == 14 and summary["registered"]["trials"] == 2


@pytest.mark.parametrize("model,minimum,short,long", MODELS)
async def test_heldout_subset_model_and_trial_ledger(local_run, monkeypatch, model, minimum, short, long):
    out, options = local_run
    task = heldout.TASKS["close-gap"]
    args = cli.parse_args(options + [
        "--tasks", task.name, "--runner", "api", "--model", model, "--budget-usd", "10",
    ])
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic")

    def post(payload, key):
        assert payload["model"] == model and payload["service_tier"] == "default"
        assert payload["reasoning"] == {"effort": "low"} and payload["store"] is False
        assert payload["input"][0]["content"] == task.prompt
        if len(payload["input"]) == 1:
            tool, query = task.reference()
            return reply(model, [{"type": "function_call", "name": tool, "call_id": "1",
                                  "arguments": json.dumps(query)}])
        receipt = json.loads(payload["input"][-1]["output"])
        assert receipt["data"] == [{"order_count": 0, "lowest": None, "highest": None}]
        return reply(model, [{"type": "message",
                              "content": [{"type": "output_text", "text": json.dumps(task.answer)}]}])

    monkeypatch.setattr(runners, "post", post)
    assert await cli.main(args) == 0
    manifest = json.loads((out / "inputs.json").read_text())
    assert manifest["tasks"] == [task.name] and manifest["prompt_set"] == heldout.PROMPT_SET
    assert manifest["requested_model"] == model and manifest["effort"] == "low"
    reserve = int(Decimal(minimum) * 10**9)
    assert manifest["pending_per_request_nanos"] == reserve
    cost = 400 * short[0] + 100 * short[1] + 200 * short[2] + 400 * short[3]
    row = json.loads((out / "trials.jsonl").read_text())
    assert row["passed"] and row["api_requests"] == 2 and row["cost_nanos"] == 2 * cost
    assert row["reserved_nanos"] == 0
    log = [json.loads(line) for line in (out / "charges.jsonl").read_text().splitlines()]
    assert [r["bound_nanos"] for r in log[::2]] == [reserve, reserve + cost]
    assert [r["cumulative_nanos"] for r in log[1::2]] == [cost, cost * 2]


async def test_large_model_stops_after_two_missing_receipts_across_trials(local_run, monkeypatch):
    out, options = local_run
    names = ["close-denied", "close-month", "close-gap", "close-cash"]
    args = cli.parse_args(options + [
        "--tasks", *names, "--runner", "api", "--model", "gpt-6.2-sol", "--budget-usd", "20",
    ])
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic")
    requests = []

    def post(payload, key):
        requests.append(payload["input"][0]["content"])
        if len(requests) != 2:
            raise TimeoutError()
        return reply(args.model, [])

    monkeypatch.setattr(runners, "post", post)
    with pytest.raises(RuntimeError, match="Two API requests"):
        await cli.main(args)
    assert requests == [heldout.TASKS[name].prompt for name in names[:3]]
    rows = [json.loads(line) for line in (out / "trials.jsonl").read_text().splitlines()]
    assert [r["task"] for r in rows] == names[:3]
    assert [r["reserved_nanos"] for r in rows] == [7_000_000_000, 0, 7_000_000_000]
    assert [r["cost_nanos"] for r in rows] == [0, 2_820_000, 0]
    log = [json.loads(line) for line in (out / "charges.jsonl").read_text().splitlines()]
    assert log[-1]["bound_nanos"] == 14_002_820_000
