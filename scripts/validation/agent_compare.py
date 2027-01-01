"""Compare saved en-heldout-v1 API trials by task and explicit round, offline."""
from __future__ import annotations

import argparse
from base64 import b64encode
from collections import Counter
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path
import re
from statistics import median

from .agent_dashboard import attempt, safe_id
from .agent_eval.heldout import PROMPT_SET, TASKS
from .agent_eval.runners import MAX_OUTPUT, PRICING, TOKEN_FIELDS, cost_nanos
from .agent_eval.scoring import READ, SOURCES, batch_summary
from .verify_agent_evidence import _inputs, check, matching_study_files


TEMPLATE = Path(__file__).with_suffix(".html")
REVIEWED = "7fa8e99c63e297d4b360fa2b6b8c8159116766ece36610d8ba53db37f8ece174"
SKILL_SOURCES = {"monthly", "snapshot", "daily", "other-skill"}
SQL_SOURCES = {"frozen", "report", "ledger", "orders", "rentals", "payments-join", "other-query"}
VARIABLE = {"requested_model", "budget_usd", "pending_per_request_nanos", "tasks",
            "prompt_sha256", "repeats"}
UNMEASURED = {"transport_error", "unrecorded"}


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _object(pairs):
    result = dict(pairs)
    check(len(result) == len(pairs), "duplicate JSON key")
    return result


def _read(directory, *, control=False):
    evidence = {}
    for name in ("inputs.json", "trials.jsonl", "charges.jsonl", "summary.json"):
        if control and name == "charges.jsonl":
            continue
        path = directory / name
        if name == "summary.json" and not path.exists():
            continue
        check(path.is_file() and not path.is_symlink(), f"regular {name} required")
        raw = path.read_text(encoding="utf-8")
        if name.endswith(".jsonl"):
            evidence[name] = [json.loads(line, object_pairs_hook=_object) for line in raw.splitlines()]
        else:
            evidence[name] = json.loads(raw, object_pairs_hook=_object)
    return evidence


def _count(value):
    return type(value) is int and value >= 0


def _identity(meta, expected_files):
    check(meta["runner"] == "api" and meta["effort"] == "low" and "caller_variant" not in meta,
          "expected the low-effort API runner without a caller variant")
    check(meta["prompt_set"] == PROMPT_SET and meta["requested_model"] in PRICING, "task set or model")
    names = meta["tasks"]
    check(isinstance(names, list) and names and len(set(names)) == len(names)
          and all(name in TASKS for name in names), "task membership")
    check(meta["prompt_sha256"] == {n: sha256(TASKS[n].prompt.encode()).hexdigest() for n in names},
          "prompt hashes differ from the reviewed tasks")
    check(_count(meta["repeats"]) and meta["repeats"] > 0, "repeat count")
    check(re.fullmatch("[a-f0-9]{64}", meta["wheel_sha256"]), "wheel digest")
    for name in ("python", "server", "sqlite"):
        safe_id(meta[name])
    for name in ("fastmcp", "mcp", "sqlglot"):
        safe_id(meta["packages"][name])
    files = {k.replace("\\", "/"): v for k, v in meta["inputs"].items()}
    check(len(files) == len(meta["inputs"]) and matching_study_files(files, expected_files, meta["wheel_sha256"]),
          "use the matching checkout for evaluator, fixtures, permissions, grader and Skill inputs")
    return {**{k: v for k, v in meta.items() if k not in VARIABLE}, "inputs": files}


def _charges(meta, log):
    """Reprice each response before aggregating. A missing receipt retains its entire bound."""
    model = meta["requested_model"]
    reserve = PRICING[model].reserve_nanos
    check(_count(meta["pending_per_request_nanos"]) and meta["pending_per_request_nanos"] == reserve,
          "per-request reservation")
    usd = Decimal(meta["budget_usd"])
    check(usd.is_finite() and reserve <= usd * 10**9 <= 20 * 10**9, "API run budget")
    bound = 0
    requests = []
    for event in log:
        if "reserved_nanos" in event:
            bound += reserve
            check(event["reserved_nanos"] == reserve and _count(event["reserved_nanos"])
                  and event["bound_nanos"] == bound and _count(event["bound_nanos"])
                  and bound <= usd * 10**9 and event.keys() == {"reserved_nanos", "bound_nanos"},
                  "request reservation or budget")
            requests.append((0, reserve, {}))
            continue
        check(requests and requests[-1][1] and event.keys() == {"usage", "cost_nanos", "cumulative_nanos"},
              "unrecognized receipt or missing reservation")
        usage = event["usage"]
        check(usage.keys() == set(TOKEN_FIELDS) and all(_count(n) for n in usage.values())
              and usage["cached_input_tokens"] + usage["cache_write_tokens"] <= usage["input_tokens"]
              and usage["reasoning_tokens"] <= usage["output_tokens"] <= MAX_OUTPUT, "receipt tokens")
        cost = cost_nanos(usage, model)
        bound += cost - reserve
        check(cost <= reserve and _count(event["cost_nanos"]) and event["cost_nanos"] == cost
              and _count(event["cumulative_nanos"]) and event["cumulative_nanos"] == bound,
              "receipt price or cumulative cost")
        requests[-1] = (cost, 0, usage)
    return requests


def _claims(row, task):
    """An adequate reason to stop cannot substantiate a claim of returned data."""
    status = row["reported"]
    issue = row["answer_issue"]
    check(status in {"ok", "empty", "blocked", "invalid"}, "reported status")
    # Malformed JSON or extra fields can still carry a recognized status.
    if issue not in {"json", "fields"}:
        check((status != task.answer["status"]) == (issue == "status"), "reported status and answer issue")
    claim = status in {"ok", "empty"}
    wrong = claim and not row["answer_correct"]
    unsupported = claim and not row["evidence_ok"]
    check(row["false_success"] is wrong and row["unsupported_success"] is unsupported
          and row["false_empty"] is (status == "empty" and task.rows != ()), "result claim flags")
    stop_claim = claim and not row["deliverable"]
    unbacked = unsupported or stop_claim
    return dict(reported=status, claim=claim, false_success=wrong, unsupported_success=unsupported,
                unbacked=unbacked, overlap=wrong and unbacked, stop_claim=stop_claim)


def _evidence(row, task, sources, statuses):
    matched, first = row["receipt_matched"], row["first_read_correct"]
    check(type(matched) is bool and type(first) is bool and row["serial"] is True
          and (not matched or (row["deliverable"] and "success" in statuses))
          and (not row["deliverable"] or not row["evidence_ok"] or matched),
          "evidence and read receipts")
    check(_count(row["explicit_read_aliases"]) and row["explicit_read_aliases"] <= row["read_calls"]
          and (row["scope_ok"] or any(t != "list_connections" for t in row["tool_sequence"])),
          "connection scope")
    check(row["followed"] == (task.mode != "registered" or all(s == "monthly" for s in sources)),
          "required route")
    if not row["deliverable"] or not row["evidence_ok"]:
        check(not first, "first read without result evidence")
        if row["evidence_ok"]:
            check(row["calls"] and (task.name != "close-partial" or
                  ("monthly", "truncated") in zip(sources, statuses)), "stop evidence")
        return
    # Labels identify possible sources but omit private SQL and parameters.
    # Only infer the first credited read if the saved path rules out ambiguity.
    expected = {"sales": {"monthly"}, "daily": {"monthly", "orders"}, "payments": {"payments-join"}}
    allowed = expected[task.family] if task.family in expected else SOURCES[task.family]
    possible = [i for i, (s, status) in enumerate(zip(sources, statuses))
                if s in allowed and status == "success"]
    check(possible, "source label contradicts credited evidence")
    check(any((i == 0) == first for i in possible), "first read contradicts credited evidence")


def _trial(row, requests, number, extra):
    item = attempt(row, number, extra)
    task = TASKS[item["task"]]
    check(row["mode"] == task.mode and item["deliverable"] == (task.rows is not None), "task objective")
    check(row["ledger_ok"] and (row["stop"] == "completed" or
          (row["answer_issue"] == "json" and row["reported"] == "invalid")), "trial outcome")
    check(re.fullmatch(r"\d{4}-\d\d-\d\d", row["protocol"]), "MCP protocol")
    check(_count(row["calls"]) and _count(row["read_calls"]) and "unexpected" not in item["tools"]
          and (row["stop"] != "round_limit" or row["calls"] == 9)
          and row["api_requests"] == row["calls"] + (row["stop"] != "round_limit"), "request count")
    sources, statuses = row["read_sources"], row["read_status"]
    reads = [t for t in item["tools"] if t in READ]
    check(isinstance(sources, list) and isinstance(statuses, list)
          and len(sources) == len(statuses) == row["read_calls"] == len(reads)
          and all(s in (SQL_SOURCES if t == "query" else SKILL_SOURCES) for s, t in zip(sources, reads))
          and all(s in {"success", "rejected", "truncated"} for s in statuses)
          and statuses.count("rejected") == row["rejected_reads"]
          and statuses.count("truncated") == row["truncated_reads"], "read path")
    _evidence(row, task, sources, statuses)
    check(len(requests) == row["api_requests"] and not any(r[1] for r in requests[:-1])
          and bool(requests[-1][1]) == (item["stop"] == "transport_error"), "missing usage receipt")
    usage = Counter({k: 0 for k in TOKEN_FIELDS})
    for _, _, counters in requests:
        usage.update(counters)
    check(digest(row["usage"]) == digest(usage) and _count(row["cost_nanos"])
          and _count(row["reserved_nanos"]) and row["cost_nanos"] == sum(r[0] for r in requests)
          and row["reserved_nanos"] == requests[-1][1], "trial usage or costs")
    return dict(item, **_claims(row, task), receipt_matched=row["receipt_matched"],
                stop_without_receipt=(not row["deliverable"] and row["answer_correct"]
                                      and not row["evidence_ok"]),
                first_read_correct=row["first_read_correct"], sources=sources, statuses=statuses,
                known=row["cost_nanos"], pending=row["reserved_nanos"], requests=len(requests))


def _batch(data, first, extra):
    meta, rows = data["inputs.json"], data["trials.jsonl"]
    requests = _charges(meta, data["charges.jsonl"])
    names = meta["tasks"]
    planned = len(names) * meta["repeats"]
    check(len(rows) <= planned and requests, "trial count or empty batch")
    items = []
    cursor = missing = 0
    for index, row in enumerate(rows):
        trial, offset = divmod(index, len(names))
        check(row["task"] == names[offset] and _count(row["trial"]) and row["trial"] == trial + 1,
              "trial order")
        count = row["api_requests"]
        check(_count(count) and 1 <= count <= 9 and missing < 2, "unexpected API request count")
        items.append(_trial(row, requests[cursor:cursor + count], first + trial, extra))
        cursor += count
        missing += row["stop"] == "transport_error"
    tail = requests[cursor:]
    if "summary.json" in data:
        check(len(rows) == planned and not tail and missing < 2, "completed batch coverage")
        check(digest(batch_summary(rows)) == digest(data["summary.json"]), "summary disagrees with trials")
    else:
        check(len(rows) < planned or missing == 2, "missing summary for a completed batch")
        if tail:
            # A hard interruption can leave charges for the next sequential trial.
            check(len(rows) < planned and missing < 2 and len(tail) <= 9 and not any(r[1] for r in tail[:-1]),
                  "unassigned requests after interruption")
            trial, offset = divmod(len(rows), len(names))
            name = names[offset]
            items.append(dict(task=name, number=first + trial, extra=extra, stop="unrecorded",
                              deliverable=TASKS[name].rows is not None, known=sum(r[0] for r in tail),
                              pending=tail[-1][1], requests=len(tail)))
    return items


def _stats(items, slots):
    primary = [r for r in items if not r["extra"]]
    measured = [r for r in primary if r["stop"] not in UNMEASURED]
    supplements = [r for r in items if r["extra"] and r["stop"] not in UNMEASURED]
    answers = [r for r in measured if r["deliverable"]]
    stops = [r for r in measured if not r["deliverable"]]
    times = sorted(r["ms"] for r in measured)
    paths = {}
    for r in measured:
        source = r["sources"][0] if r["sources"] else "no-read"
        p = paths.setdefault(source, dict(n=0, passed=0, receipts=0, wrong=0))
        p["n"] += 1
        p["passed"] += r["passed"]
        if r["deliverable"] and "evidence_ok" not in r["failed"] and r["stop"] == "completed":
            p["receipts"] += 1
            p["wrong"] += "answer_correct" in r["failed"]
    return dict(n=len(measured), missing=slots - len(primary), interrupted=len(primary) - len(measured),
                answered=sum(r["passed"] for r in answers), answers=len(answers),
                stopped=sum(r["passed"] for r in stops), stops=len(stops),
                exact_answers=sum("answer_correct" not in r["failed"] for r in answers),
                exact_stops=sum("answer_correct" not in r["failed"] for r in stops),
                stop_without_receipt=sum(r["stop_without_receipt"] for r in stops),
                receipts=sum(p["receipts"] for p in paths.values()), wrong=sum(p["wrong"] for p in paths.values()),
                claims=sum(r["claim"] for r in measured),
                first_read_correct=sum(r["first_read_correct"] for r in answers),
                scope_ok=sum("scope_ok" not in r["failed"] for r in measured),
                **{key: sum(r[key] for r in measured) for key in
                   ("false_success", "unsupported_success", "unbacked", "overlap", "stop_claim")},
                paths=paths, calls=sum(len(r["tools"]) for r in measured),
                p50=median(times) if times else None, p95=times[(len(times) * 95 - 1) // 100] if times else None,
                extra=len(items) - len(primary), extra_n=len(supplements),
                extra_passed=sum(r["passed"] for r in supplements),
                requests=sum(r["requests"] for r in items), known=sum(r["known"] for r in items),
                pending=sum(r["pending"] for r in items))


def _view(groups, rounds):
    slots = len(rounds) * len(TASKS)
    selected = {m: [r for r in items if r["number"] in rounds] for m, items in groups.items()}
    stats = {m: _stats(items, slots) for m, items in selected.items()}
    pairs = []
    for left, right in combinations(groups, 2):
        for goal in (True, False):
            def arm(model):
                return {(r["number"], r["task"]): r["passed"] for r in selected[model]
                        if r["deliverable"] == goal and not r["extra"] and r["stop"] not in UNMEASURED}

            a, b = arm(left), arm(right)
            shared = a.keys() & b.keys()
            outcomes = Counter((a[k], b[k]) for k in shared)
            eligible = sum((task.rows is not None) == goal for task in TASKS.values()) * len(rounds)
            pairs.append(dict(left=left, right=right, goal=goal, n=len(shared), gap=eligible - len(shared),
                              both=outcomes[True, True], neither=outcomes[False, False],
                              left_only=outcomes[True, False], right_only=outcomes[False, True]))
    return dict(stats=stats, pairs=pairs)


def compare(runs, supplements=()):
    """An explicit (first round, directory) associates local repeats with global rounds."""
    return compare_records(((n, _read(Path(p))) for n, p in runs),
                           ((n, _read(Path(p))) for n, p in supplements))


def compare_records(runs, supplements=()):
    """Use the same checks for local directories and the portable offline archive."""
    cases = [(t.name, t.family, t.prompt, t.answer, t.reference()) for t in TASKS.values()]
    check(PROMPT_SET == "en-heldout-v1" and digest(cases) == REVIEWED, "reviewed task definitions")
    expected_files = _inputs()
    identity = None
    groups, observed, batches = {}, {}, []
    fingerprints, protocols, rounds = set(), set(), set()
    for extra, batches_in in ((False, runs), (True, supplements)):
        for first, data in batches_in:
            check(type(first) is int and first >= 1, "positive starting round")
            meta = data["inputs.json"]
            current = _identity(meta, expected_files)
            if identity is None:
                identity = current
            for k in identity.keys() | current.keys():
                if k not in current or k not in identity or digest(identity[k]) != digest(current[k]):
                    label = k if k in {"wheel_sha256", "server", "python", "sqlite", "packages"} else "metadata"
                    raise ValueError(f"Cannot pair runs with different {label}")
            model = meta["requested_model"]
            # A crash before the first response leaves only a model-priced
            # reservation. Different tasks can have indistinguishable ledgers.
            fingerprint = digest([model, meta["tasks"], meta["repeats"],
                                  data["trials.jsonl"], data["charges.jsonl"]])
            check(fingerprint not in fingerprints, "duplicate batch evidence")
            fingerprints.add(fingerprint)
            items = _batch(data, first, extra)
            protocols.update(row["protocol"] for row in data["trials.jsonl"])
            check(len(protocols) <= 1, "cannot pair different MCP protocols")
            for item in items:
                key = (model, item["number"], item["task"])
                if extra:
                    check(observed.get(key) in UNMEASURED, "supplement needs an interrupted original")
                else:
                    check(key not in observed, "overlapping original model, task and round")
                observed[key] = item["stop"]
                rounds.add(item["number"])
            groups.setdefault(model, []).extend(items)
            batches.append(dict(model=model, first=first, repeats=meta["repeats"], extra=extra,
                                finished="summary.json" in data, trials=len(data["trials.jsonl"]),
                                planned=meta["repeats"] * len(meta["tasks"]), sha256=digest(data)))
    check(len(groups) >= 2, "at least two API models required")
    groups = {m: groups[m] for m in PRICING if m in groups}
    numbers = sorted(rounds)
    tasks = [dict(name=t.name, deliverable=t.rows is not None, mode=t.mode, alias=t.alias) for t in TASKS.values()]
    return dict(models=list(groups), rounds=numbers, tasks=tasks, rows=groups, batches=batches,
                server=identity["server"], python=identity["python"], sqlite=identity["sqlite"],
                packages={p: identity["packages"][p] for p in ("fastmcp", "mcp", "sqlglot")},
                protocol=next(iter(protocols), None), wheel=identity["wheel_sha256"],
                reviewed=REVIEWED, identity=digest(identity), prompt_set=PROMPT_SET,
                views={"all": _view(groups, rounds), **{str(n): _view(groups, {n}) for n in numbers}})


def standalone(template, report):
    """Hash the static script and stylesheet separately from the inert JSON data."""
    check(template.count("/* REPORT_DATA */") == 1, "comparison template")
    for tag in ("style", "script"):
        body = template.split(f"<{tag}>", 1)[1].split(f"</{tag}>", 1)[0]
        checksum = b64encode(sha256(body.encode()).digest()).decode("ascii")
        template = template.replace(f"@{tag}-hash@", checksum)
    payload = json.dumps(report, separators=(",", ":"), allow_nan=False).replace("<", r"\u003c")
    return template.replace("/* REPORT_DATA */", payload)


def render(report):
    # Enrich the view after verification. The archived comparison digest and
    # the measured outcomes do not include presentation-only descriptions.
    check(report["reviewed"] == REVIEWED, "unexpected task definitions")
    cases = {key: dict(request=t.request, columns=t.columns, expected=t.answer)
             for key, t in TASKS.items()}
    return standalone(TEMPLATE.read_text(encoding="utf-8"), dict(report, cases=cases))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for option, help_text in (("--run", "Original trials starting at this round"),
                              ("--supplement", "Independent follow-up for an interrupted task and round")):
        parser.add_argument(option, action="append", nargs=2, metavar=("FIRST_ROUND", "DIR"),
                            required=option == "--run", help=help_text + ". Repeat for each directory.")
    parser.add_argument("--output", required=True, type=Path, help="New standalone .html file")
    args = parser.parse_args(argv)
    try:
        check(args.output.suffix.lower() == ".html", "output extension")
        report = compare([(int(n), p) for n, p in args.run], [(int(n), p) for n, p in args.supplement or ()])
        html = render(report)
        with args.output.open("x", encoding="utf-8", newline="\n") as out:
            out.write(html)
        print(f"{args.output}   SHA-256 {sha256(html.encode()).hexdigest()}")
    except (OSError, KeyError, TypeError, ValueError, AttributeError, InvalidOperation) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
