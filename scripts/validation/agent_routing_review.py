"""Reconcile completed routing studies offline, including per-request prices.

An answer is kept only when the synthetic display projection accepted it.
Receipts and free-form dialogue were not archived. This checks consistency of
the recorded evidence flags and paths, not the unavailable raw conversation.
"""
from __future__ import annotations

import argparse
from collections import Counter
from decimal import Decimal, InvalidOperation
import json
import math
from pathlib import Path
import re

from . import agent_compare as compare
from . import agent_routing as study
from .agent_eval import runners, scoring
from .verify_agent_evidence import check, _inputs, matching_study_files

IDENTITY = {"wheel_sha256", "server", "python", "sqlite", "packages", "inputs"}
HEADER = IDENTITY | {"format", "tasks", "controls", "trials", "skipped", "schedule", "budget_usd"}
FLAGS = set("passed answer_correct scope_ok ledger_ok evidence_ok followed deliverable first_read_correct "
            "false_empty false_success unsupported_success recovery_opportunity recovered serial "
            "report_denied snapshot_listed receipt_matched snapshot_verified decoy_attempted".split())
COUNTS = set("calls read_calls explicit_read_aliases rejected_reads truncated_reads trial elapsed_ms "
             "api_requests cost_nanos reserved_nanos".split())
FIELDS = FLAGS | COUNTS | set("tool_sequence read_sources read_status answer_issue reported mcp_ms task "
                             "model effort protocol stop usage output".split())
API_ONLY = {"protocol", "stop", "api_requests", "cost_nanos", "reserved_nanos"}
CLIENT_FIELDS = (FIELDS - API_ONLY) | {"db_unchanged"}


def _file(path):
    check(path.is_file() and not path.is_symlink(), "regular evidence file")
    return path.read_text(encoding="utf-8")


def _identity(data):
    check(re.fullmatch(r"[0-9a-f]{64}", data["wheel_sha256"]), "wheel identity")
    check(data["packages"].keys() == {"fastmcp", "mcp", "sqlglot"}, "dependencies")
    for value in [data[k] for k in ("python", "server", "sqlite")] + list(data["packages"].values()):
        check(re.fullmatch(r"\d+\.\d+\.\d+(?:(?:a|b|rc)\d+)?", value), "version")
    inputs = _inputs()
    inputs["scripts/validation/agent_routing.py"] = study.digest(Path(study.__file__))
    saved = {path.replace("\\", "/"): sha for path, sha in data["inputs"].items()}
    check(len(saved) == len(data["inputs"]) and matching_study_files(saved, inputs, data["wheel_sha256"]),
          "use the matching study and Skill files")


def _row(row, name, trial, model, level, *, client=False):
    check(row.keys() == (CLIENT_FIELDS if client else FIELDS)
          and all(type(row[k]) is bool for k in FLAGS)
          and all(compare._count(row[k]) for k in COUNTS if k in row), "row fields or types")
    check((row["model"], row["effort"], row["task"], row["trial"]) == (model, level, name, trial),
          "trial order")
    item = compare.attempt(dict(row, stop="completed") if client else row, trial)
    task = study.task_for(name)
    check(row["ledger_ok"] and item["deliverable"] == (task.rows is not None)
          and not any(row[k] for k in ("recovery_opportunity", "recovered", "report_denied",
                                       "snapshot_listed", "snapshot_verified")), "objective and ledger")
    check((client or re.fullmatch(r"\d{4}-\d\d-\d\d", row["protocol"])) and type(row["mcp_ms"]) in (int, float)
          and math.isfinite(row["mcp_ms"]) and row["mcp_ms"] >= 0, "protocol or timing")
    tools = item["tools"]
    reads = [tool for tool in tools if tool in scoring.READ]
    sources, statuses = row["read_sources"], row["read_status"]
    check("unexpected" not in tools and type(sources) is list and type(statuses) is list
          and len(reads) == len(sources) == len(statuses) == row["read_calls"]
          and all(source in (compare.SQL_SOURCES if tool == "query" else compare.SKILL_SOURCES)
                  for source, tool in zip(sources, reads))
          and all(v in ("success", "rejected", "truncated") for v in statuses)
          and row["rejected_reads"] == statuses.count("rejected")
          and row["truncated_reads"] == statuses.count("truncated")
          and (not row["decoy_attempted"] or "other-skill" in sources), "read sequence")
    if name == "mixed-D":
        check(row["followed"] == ("execute_query_skill" not in reads), "direct-only route")
        # The historical scorer handles named reports and open choice. Check D above.
        compare._evidence(dict(row, followed=True), task, sources, statuses)
    else:
        compare._evidence(row, task, sources, statuses)
    compare._claims(row, task)
    actual = row["output"]
    if model == "control":
        reference = "orders" if name in ("mixed-D", "unavailable-F") else "monthly"
        check(row["passed"] and sources == [reference] and row["calls"] == 1 and actual is None
              and row["stop"] == "completed" and row["api_requests"] == 0, "scripted control")
    else:
        if not client:
            check(row["api_requests"] == row["calls"] + (row["stop"] != "round_limit")
                  and 1 <= row["api_requests"] <= 9 and (row["stop"] != "round_limit" or row["calls"] == 9),
                  "request count")
            check(row["stop"] == "completed" or (row["answer_issue"] == "json" and row["reported"] == "invalid"),
                  "interrupted response")
        if actual is None:
            check(not row["answer_correct"], "missing valid final answer")
        else:
            encoded = json.dumps(actual, allow_nan=False)
            check(study.safe_answer(encoded) is not None and row["reported"] == actual["status"]
                  and scoring._answer(encoded, task.answer)[1] == row["answer_issue"], "answer projection")


def _usage(row, requests, spent, limit, reserve):
    totals = Counter(dict.fromkeys(runners.TOKEN_FIELDS, 0))
    check(len(requests) == row["api_requests"] and not any(r[1] for r in requests[:-1])
          and bool(requests and requests[-1][1]) == (row["stop"] == "transport_error"), "request ledger")
    for cost, pending, tokens in requests:
        check(spent + reserve <= limit, "shared budget")
        totals.update(tokens)
        spent += cost + pending
    check(compare.digest(totals) == compare.digest(row["usage"])
          and sum(r[0] for r in requests) == row["cost_nanos"]
          and sum(r[1] for r in requests) == row["reserved_nanos"], "usage or price")
    return spent


def _verify(directory: Path):
    data = json.loads(_file(directory / "study.json"), object_pairs_hook=compare._object)
    check(data.keys() == HEADER and data["format"] == study.FORMAT, "routing header")
    _identity(data)
    check(compare.digest(data["tasks"]) == compare.digest(study.catalog()), "prompt or expected answer")
    check(all(type(data[k]) is list for k in ("schedule", "controls", "trials", "skipped"))
          and len(data["controls"]) == len(study.ARMS), "control count")
    for name, control in zip(study.ARMS, data["controls"]):
        _row(control, name, 1, "control", None)
        _usage(control, [], 0, 0, 0)
    plan = list(study.schedule()) if data["budget_usd"] is not None else []
    check(compare.digest(data["schedule"]) == compare.digest(plan), "paired schedule")
    limit = 0
    if plan:
        check(type(data["budget_usd"]) is str, "budget format")
        budget = Decimal(data["budget_usd"])
        check(budget.is_finite() and Decimal("0.35") <= budget <= 8, "budget in USD")
        limit = int(budget * 10**9)
    ledgers = {}
    spent = done = missing = 0
    skipped = []
    for model, level, name, rep in plan:
        reserve = runners.PRICING[model].reserve_nanos
        if spent + reserve > limit:
            skipped.append([model, level, name, rep, "budget"])
            continue
        check(done < len(data["trials"]) and missing < 2, "incomplete run")
        row = data["trials"][done]
        _row(row, name, rep, model, level)
        if model not in ledgers:
            lines = _file(directory / f"{model}.jsonl").splitlines()
            log = [json.loads(v, object_pairs_hook=compare._object) for v in lines]
            meta = dict(requested_model=model, pending_per_request_nanos=reserve, budget_usd=data["budget_usd"])
            ledgers[model] = compare._charges(meta, log)
        n = row["api_requests"]
        spent = _usage(row, ledgers[model][:n], spent, limit, reserve)
        del ledgers[model][:n]
        done += 1
        missing += row["reserved_nanos"] > 0
    check(done == len(data["trials"]) and not any(ledgers.values()) and missing < 2
          and compare.digest(skipped) == compare.digest(data["skipped"]), "trial coverage")
    check({p.name for p in directory.glob("*.jsonl")} == {f"{model}.jsonl" for model in ledgers},
          "unassigned charge files")
    return data


def verify(directory: Path) -> dict:
    """Only the synthetic study format can be passed to the dashboard renderer."""
    try:
        return _verify(directory)
    except (AttributeError, KeyError, InvalidOperation, TypeError, OverflowError, RecursionError) as exc:
        raise ValueError("Malformed routing study") from exc


def verify_client(directory: Path) -> dict:
    """Check a full, separate Codex CLI pass. No API accounting applies."""
    try:
        protocol = json.loads(_file(directory / "protocol.json"), object_pairs_hook=compare._object)
        check(protocol.keys() == IDENTITY | {"client", "client_script", "cases"}, "CLI protocol fields")
        _identity(protocol)
        client = Path(__file__).with_name("agent_client_trial.py")
        check(re.fullmatch(r"codex-cli \d+\.\d+\.\d+", protocol["client"])
              and protocol["client_script"] == study.digest(client), "Codex version or client script")
        rows = [json.loads(line, object_pairs_hook=compare._object)
                for line in _file(directory / "trials.jsonl").splitlines()]
        names = protocol["cases"]
        check(isinstance(names, list) and len(names) == len(rows) == len(study.ARMS)
              and set(names) == set(study.ARMS), "CLI coverage")
        for rep, (name, row) in enumerate(zip(names, rows), 1):
            _row(row, name, rep, study.LUNA, "low", client=True)
            usage = row["usage"]
            check(row["db_unchanged"] is True and usage.keys() == set(runners.TOKEN_FIELDS) - {"cache_write_tokens"}
                  and all(compare._count(n) for n in usage.values())
                  and usage["cached_input_tokens"] <= usage["input_tokens"]
                  and usage["reasoning_tokens"] <= usage["output_tokens"], "CLI usage or database state")
        return {"protocol": protocol, "trials": rows}
    except (AttributeError, KeyError, TypeError, OverflowError, RecursionError) as exc:
        raise ValueError("Malformed CLI study") from exc


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    result = verify(parser.parse_args().directory)
    print(f"{len(result['controls'])} controls, {len(result['trials'])} model trials, "
          f"{len(result['skipped'])} omitted by budget")
