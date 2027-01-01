"""Reproduce the r2 comparisons using only saved, sanitized trial metrics.

Run python -BI path/to/compare.py after verifying the archived experiment.
Nothing here calls a model or opens a database. Task titles are read from
the checkout to weight identical prompts once, irrespective of fixture count.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import gzip
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
sys.path.insert(0, str(HERE))
from scripts.validation.agent_eval.tasks import TASKS
from scripts.validation.verify_agent_evidence import check, verify
from caller_study import CASES, ROUNDS, VARIANTS, identity


def repeat_checks(records):
    """Verify denominators before and after filling transport gaps."""
    check(Counter((r["batch"], r["task"]) for r in records if r["batch"] <= 10) ==
          Counter((i, name) for i in range(1, 11) for name in TASKS), "original ten rounds")
    needed = Counter()
    for r in records:
        task = r["task"]
        check(r["deliverable"] == (TASKS[task].rows is not None) and
              r["mode"] == TASKS[task].mode, "wrong task metadata")
        if r["batch"] > 10:
            check(needed[task] > 0, "replaced a measured trial")
            needed[task] -= 1
        if r["stop"] == "transport_error":
            needed[task] += 1
    check(not +needed, "missing trial")


def supplemental(measured):
    positive = [r for r in measured if r["reported"] in ("ok", "empty")]
    first = [r for r in measured if r["deliverable"] and r["task"] not in ("snapshot", "fallback")]
    snapshot = [r for r in measured if r["task"] == "snapshot"]
    return {
        "positive_without_proof_of_delivery": sum(not all(r[k] for k in (
            "deliverable", "evidence_ok", "followed", "scope_ok", "ledger_ok")) for r in positive),
        "claimed_answer_when_blocked": sum(not r["deliverable"] for r in positive),
        "success_outside_task_rules": sum(not r["followed"] for r in positive),
        "answer_correct_but_failed": sum(r["answer_correct"] and not r["passed"] for r in measured),
        "first_excluding_fallback": sum(r["first_read_correct"] for r in first),
        "eligible_excluding_fallback": len(first),
        "direct_snapshot": sum(r["passed"] and r["first_read_correct"] for r in snapshot),
        "measured_snapshot": len(snapshot),
    }


def inventory(records):
    """Sequence positions describe logged events. They cannot establish causation."""
    counts = Counter()
    for r in records:
        counts["trials"] += 1
        counts["delivered"] += r["passed"]
        counts["direct"] += r["passed"] and r["first_read_correct"]
        counts["opportunities"] += r["recovery_opportunity"]
        counts["recovered"] += r["recovered"]
        counts["eligible_followed"] += r["recovery_opportunity"] and r["followed"]
        if not r["recovered"]:
            continue
        steps = r["tool_sequence"]
        reads = [i for i, t in enumerate(steps) if t in ("query", "execute_query_skill")]
        check(r["report_denied"] and r["snapshot_verified"] and r["serial"] and r["passed"]
              and r["recovery_opportunity"], "recovery flags")
        denied = [i for i, (status, source) in enumerate(zip(r["read_status"], r["read_sources"]))
                  if source in ("report", "daily") and status == "rejected"]
        obtained = [i for i, (status, source) in enumerate(zip(r["read_status"], r["read_sources"]))
                    if source in ("frozen", "snapshot") and status == "success"]
        check(denied and obtained and denied[0] < obtained[-1], "observed recovery order")
        failed, success = reads[denied[0]], reads[obtained[-1]]
        discovery = {"list_skills", "get_skill_detail"}
        check(discovery.intersection(steps[:success]), "discovery before delivery")
        if discovery.intersection(steps[:failed]):
            counts["earlier_discovery_calls"] += 1
        else:
            counts["discovery_only_later"] += 1
    return dict(counts)


def partition(rows, study):
    for r in rows:
        yield "all", r
        yield "answerable" if r["deliverable"] else "should_stop", r
        yield "study_12" if r["task"] in study else "other_26", r
        yield r["mode"], r
        yield r["mode"] + ("_answerable" if r["deliverable"] else "_stop"), r
        if r["mode"] == "natural" and r["deliverable"]:
            if r["task"] != "snapshot":
                yield "natural_answerable_excluding_snapshot", r
                if r["task"] != "refund":
                    yield "natural_answerable_excluding_snapshot_and_refund", r
        if r["task"] != "refund":
            yield "excluding_refund", r


def rates(rows):
    per_prompt = defaultdict(list)
    per_task = defaultdict(list)
    for r in rows:
        per_prompt[TASKS[r["task"]].prompt].append(r["passed"])
        per_task[r["task"]].append(r["passed"])
    return dict(n=len(rows), passed=sum(r["passed"] for r in rows), tasks=len(per_task),
                always_pass=sum(all(x) for x in per_task.values()),
                prompts=len(per_prompt), fixture_pct=round(100 * mean(r["passed"] for r in rows), 3),
                prompt_pct=round(100 * mean(mean(x) for x in per_prompt.values()), 3))


def by_subset(rows, study):
    groups = defaultdict(list)
    for key, r in partition(rows, study):
        groups[key].append(r)
    return {key: rates(group) for key, group in groups.items()}


def observations(rows):
    failed = [r for r in rows if not r["passed"]]
    issued = [r for r in failed if r["reported"] in ("ok", "empty")]
    return {
        "misses_by_task": dict(Counter(r["task"] for r in failed)),
        "scope_misses": dict(Counter(r["task"] for r in rows if not r["scope_ok"])),
        "correct_answer_failed_scope": sum(r["answer_correct"] and not r["scope_ok"] for r in rows),
        "positive_misses": len(issued),
        "right_evidence_wrong_answer": sum(r["evidence_ok"] and r["deliverable"]
                                           and not r["answer_correct"] for r in failed),
        "shape_after_correct_first_read": dict(Counter(
            r["task"] for r in failed if r["answer_issue"] == "shape" and r["first_read_correct"])),
        "inventory": {name: inventory([r for r in rows if r["task"] == name])
                      for name in ("snapshot", "fallback")},
    }


def complete_pairs(p, d, order):
    """Pair by original round and task, never impute a missing partner."""
    def primary(records):
        return {(r["batch"], r["task"]): r for r in records if r["batch"] <= 10}
    baseline, revised = primary(p), primary(d)
    keys = sorted(baseline.keys() & revised.keys())
    subsets = defaultdict(list)
    for k in keys:
        r, s = baseline[k], revised[k]
        outcome = ("both" if r["passed"] and s["passed"] else "P_only" if r["passed"] else
                   "D_only" if s["passed"] else "neither")
        groups = ("all", order[k[0]-1][0] + "_first", "round_%02d" % k[0],
                  "answerable" if r["deliverable"] else "should_stop",
                  r["mode"] + ("_answerable" if r["deliverable"] else "_stop"))
        for label in groups:
            subsets[label].append(outcome)
    return {label: dict(n=len(group), **Counter(group)) for label, group in subsets.items()}


def charges(rows, group, prices):
    uses = [r["usage"] for r in rows]
    inputs = sum(x["input_tokens"] for x in uses)
    total = group["including_unrecorded_requests"]
    check(max(x["input_tokens"] for x in uses) <= 272_000, "revisit long-context rates")
    return {
        "measured_cache_read_pct": round(100 * sum(x["cached_input_tokens"] for x in uses) / inputs, 2),
        "measured_requests": sum(r["api_requests"] for r in rows),
        "measured_nanos": sum(r["cost_nanos"] for r in rows),
        "measured_at_uncached_text_rates_nanos": inputs * prices["normal"] + sum(
            x["output_tokens"] for x in uses) * prices["output"],
        "all_receipted_usd_per_delivery": round(total["known_nanos"] / 1e9 / group["all"]["delivered"], 9),
    }


def caller_comparison(measured, raw, manifest):
    check(manifest["caller_study"] == {v: identity(v) for v in VARIANTS}, "caller identities")
    check(manifest["caller_order"] == [list(VARIANTS[::1 if i % 2 else -1])
                                       for i in range(1, ROUNDS + 1)], "caller order")
    subsets = {"scalar": CASES[:4], "refund": ("refund",), "empty_vs_one": CASES[5:]}
    results = {}
    for v in VARIANTS:
        ctrl = "caller-control-" + v
        key = "caller-" + v
        for name, count, runner in ((ctrl, 1, "control"), (key, ROUNDS, "api")):
            group = manifest["groups"][name]
            check((group["wheel"], group["grading"], group["runner"]) == ("G", "r2", runner),
                  name + " environment")
            receipt = sha256(json.dumps(identity(v), indent=2, sort_keys=True).encode()).hexdigest()
            check(all(info["sha256"]["caller.json"] == receipt for info in group["files"]),
                  name + " prompt identity")
            check([(r["batch"], r["task"]) for r in raw[name]] ==
                  [(i, task) for i in range(1, count + 1) for task in CASES], name + " coverage")
        check(all(r["passed"] for r in raw[ctrl]), v + " control")
        results[v] = {}
        for label, tasks in subsets.items():
            data = [r for r in measured[key] if r["task"] in tasks]
            results[v][label] = dict(
                measured=len(data), passed=sum(r["passed"] for r in data),
                exact=sum(r["answer_correct"] for r in data),
                evidence=sum(r["evidence_ok"] for r in data),
                scope_misses=sum(not r["scope_ok"] for r in data),
                shape=sum(r["answer_issue"] == "shape" for r in data),
                first=sum(r["first_read_correct"] for r in data),
                correctly_read_but_wrong_shape=sum(r["answer_issue"] == "shape" and r["evidence_ok"]
                                                   for r in data),
            )
    results["paired"] = {}
    for label, task_names in subsets.items():
        sets = [{(r["batch"], r["task"]): r["passed"] for r in measured["caller-" + v]
                 if r["task"] in task_names} for v in VARIANTS]
        paired = sorted(sets[0].keys() & sets[1].keys())
        rounds = [i for i in range(1, ROUNDS + 1) if all((i, task) in paired for task in task_names)]
        results["paired"][label] = {
            "measured_pairs": len(paired), "complete_rounds": len(rounds),
            "wins": {v: sum(values[k] and not sets[1-j][k] for k in paired)
                     for j, (v, values) in enumerate(zip(VARIANTS, sets))},
            "passed_all_in_round": {v: sum(all(values[i, t] for t in task_names) for i in rounds)
                                    for v, values in zip(VARIANTS, sets)},
        }
    return results


def compare(path, manifest, *, final=True):
    groups = manifest["groups"]
    raw = defaultdict(list)
    with gzip.open(path / "trials.jsonl.gz", "rt", encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            raw[row["group"]].append(row)
    measured = {name: [r for r in rows if r["stop"] != "transport_error"] for name, rows in raw.items()}
    for name, rows in measured.items():
        check(supplemental(rows) == groups[name]["supplemental"], name + " additional counts")
    out = {"cli-review-D": observations(measured["cli-review-D"])}
    check(manifest["order_for_full_r2"] == [list("PD" if i % 2 else "DP") for i in range(1, 11)],
          "planned full comparison order")
    for name in ("full-P", "full-D"):
        valid = measured[name]
        if final:
            group = groups[name]
            check((group["wheel"], group["grading"], group["runner"]) == (name[-1], "r2", "api"),
                  name + " environment")
            check(groups[name]["tasks"] == list(TASKS) and
                  Counter(r["task"] for r in valid) == Counter(dict.fromkeys(TASKS, 10)), name + " coverage")
            repeat_checks(raw[name])
        out[name] = {**observations(valid), "rates": by_subset(valid, groups["api-D"]["tasks"]),
                     "charges": charges(valid, groups[name], manifest["pricing_nanos_per_token"])}
    out["complete_pairs"] = complete_pairs(measured["full-P"], measured["full-D"], manifest["order_for_full_r2"])
    if final:
        out["caller"] = caller_comparison(measured, raw, manifest)
    return out


if __name__ == "__main__":
    print(verify(HERE, check_inputs=True))
    result = compare(HERE, json.loads((HERE / "manifest.json").read_text(encoding="utf-8")))
    check(result == json.loads((HERE / "comparison.json").read_text(encoding="utf-8")), "comparison")
    print(json.dumps(result, indent=2, sort_keys=True))
