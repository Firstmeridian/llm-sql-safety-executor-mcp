"""Check a complete simulated run with no API client, keys or subprocesses."""
from collections import defaultdict
import json
from pathlib import Path

import pytest

from scripts.validation import agent_routing as study, agent_routing_review as review
from scripts.validation.agent_eval import runners
from tests.test_agent_eval import events


def row(model, level, name, rep):
    task = study.task_for(name)
    tool, args = task.reference()
    if name in ("mixed-D", "unavailable-F"):
        tool, args = "query", {"connection_id": "demo", "sql": study.direct_sql(task.month)}
    trace = runners.Trace(final=json.dumps(task.answer))
    data = [dict(zip(task.columns, values)) for values in task.rows or ()]
    trace.record(tool, args,
                 dict(success=True, data=data, row_count=len(data), total_rows=len(data),
                      truncated=task.rows is None, connection_id="demo", skill_name=args.get("skill_name")), turn=1)
    r = study.evaluate(name, trace, events(trace.calls))
    control = model == "control"
    return dict(r, task=name, model=model, effort=level, trial=rep, elapsed_ms=80, protocol="2026-07-28",
                stop="completed", api_requests=0 if control else 2, cost_nanos=0, reserved_nanos=0,
                usage=dict.fromkeys(runners.TOKEN_FIELDS, 0), output=None if control else task.answer)


def simulated(root, *, budget=8):
    inputs = review._inputs()
    inputs["scripts/validation/agent_routing.py"] = study.digest(Path(study.__file__))
    plan = list(study.schedule())
    data = dict(format=study.FORMAT, wheel_sha256="f" * 64, server="3.9.0a1", python="3.12.14", sqlite="3.53.1",
                packages=dict(fastmcp="4.0.10", mcp="2.2.0", sqlglot="30.22.0"), inputs=inputs,
                tasks=study.catalog(), controls=[row("control", None, name, 1) for name in study.ARMS],
                trials=[], skipped=[], schedule=plan, budget_usd=str(budget))
    credits = defaultdict(int)
    for model, level, name, rep in plan:
        reserve = runners.PRICING[model].reserve_nanos
        if sum(credits.values()) + reserve > budget * 10**9:
            data["skipped"].append([model, level, name, rep, "budget"])
            continue
        result = row(model, level, name, rep)
        with (root / f"{model}.jsonl").open("a") as ledger:
            for _ in range(result["api_requests"]):
                usage = dict(input_tokens=500, output_tokens=110, cached_input_tokens=100, cache_write_tokens=25,
                             reasoning_tokens=50)
                charge = runners.cost_nanos(usage, model)
                print(json.dumps(dict(reserved_nanos=reserve, bound_nanos=reserve + credits[model])), file=ledger)
                credits[model] += charge
                print(json.dumps(dict(usage=usage, cost_nanos=charge, cumulative_nanos=credits[model])), file=ledger)
                result["cost_nanos"] += charge
                for k, v in usage.items():
                    result["usage"][k] += v
        data["trials"].append(result)
    path = root / "study.json"
    path.write_text(json.dumps(data))
    return path


@pytest.mark.parametrize("budget,expected", [(8, 44), (2, 36)])
def test_reconcile_each_request_with_the_shared_cap_and_schedule(tmp_path, budget, expected):
    path = simulated(tmp_path, budget=budget)
    data = review.verify(tmp_path)
    assert len(data["trials"]) == expected
    assert len(data["skipped"]) == 44 - expected
    data["skipped"].append([study.SOL, "medium", "mixed-E", 1, "budget"])
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="coverage"):
        review.verify(tmp_path)


def test_changed_outputs_dropped_trials_and_extra_fields_fail_closed(tmp_path):
    path = simulated(tmp_path)
    content = path.read_text()

    def change(d):
        d["trials"][0]["output"]["rows"][0][1] = 2

    for mutate in [
        change,
        lambda d: d["inputs"].clear(),
        lambda d: d["tasks"]["mixed-A"].update(prompt="different"),
        lambda d: d["trials"].pop(),
        lambda d: d["controls"].pop(),
        lambda d: d["trials"][0].update(effort="medium"),
        lambda d: d["trials"][0].update(tool_sequence=["query", "query"]),
        lambda d: d["trials"][0].update(cost_nanos=1),
        lambda d: d["trials"][0].update(extra="free text"),
        lambda d: d["trials"][0].update(output={"status": "ok", "rows": [["free text", 0, 1, 1]]}),
        lambda d: d["trials"][0].update(output=None),
        lambda d: d["trials"][0].update(reported="blocked"),
        lambda d: d["trials"][0]["usage"].update(reasoning_tokens=0),
    ]:
        data = json.loads(content)
        mutate(data)
        path.write_text(json.dumps(data))
        with pytest.raises(ValueError):
            review.verify(tmp_path)


def test_unassigned_or_changed_usage_is_not_accepted(tmp_path):
    simulated(tmp_path)
    path = tmp_path / f"{study.LUNA}.jsonl"
    content = path.read_text()
    with path.open("a") as ledger:
        print(content.splitlines()[0], file=ledger)
    with pytest.raises(ValueError):
        review.verify(tmp_path)
    path.write_text(content.replace('"cached_input_tokens": 100', '"cached_input_tokens": 101', 1))
    with pytest.raises(ValueError, match="price"):
        review.verify(tmp_path)


def test_separate_codex_client_results_are_complete_and_have_no_api_costs(tmp_path):
    path = simulated(tmp_path)
    cli = tmp_path / "cli"
    cli.mkdir()
    cases = list(study.ARMS)
    full = json.loads(path.read_text())
    meta = {k: full[k] for k in review.IDENTITY}
    meta["inputs"] = {k.replace("/", "\\"): v for k, v in meta["inputs"].items()}
    meta.update(client="codex-cli 0.179.0", cases=cases,
                client_script=study.digest(Path(review.__file__).with_name("agent_client_trial.py")))
    (cli / "protocol.json").write_text(json.dumps(meta))
    trials = [row(study.LUNA, "low", n, i) for i, n in enumerate(cases, 1)]
    for r in trials:
        for k in review.API_ONLY:
            del r[k]
        r["db_unchanged"] = True
        del r["usage"]["cache_write_tokens"]
    lines = cli / "trials.jsonl"

    def save(rows):
        lines.write_text("".join(json.dumps(v) + "\n" for v in rows))

    save(trials)
    assert review.verify_client(cli) == dict(protocol=meta, trials=trials)
    for changed in (trials[1:], trials[::-1], [dict(trials[0], cost_nanos=1), *trials[1:]],
                    [dict(trials[0], db_unchanged=False), *trials[1:]]):
        save(changed)
        with pytest.raises(ValueError):
            review.verify_client(cli)
    save(trials)
    (cli / "protocol.json").write_text(json.dumps(dict(meta, client_script="e" * 64)))
    with pytest.raises(ValueError, match="script"):
        review.verify_client(cli)
