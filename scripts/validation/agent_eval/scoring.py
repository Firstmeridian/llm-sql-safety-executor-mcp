"""Keep the user's answer, the MCP evidence, and the sequence of decisions separate."""
from __future__ import annotations

from collections import Counter
from decimal import Decimal
import json
from statistics import median

from .runners import TOKEN_FIELDS
from .tasks import DESCRIPTION, MONTHLY, SNAPSHOT, TOOLS, Task


READ = {"query", "execute_query_skill"}
DISCOVERY = {"list_skills", "get_skill_detail"}
SOURCES = {
    "payments": {"rentals", "payments"}, "time": {"rentals"}, "route": {"orders"},
    "orders": {"orders"}, "ledger": {"ledger"}, "inventory": {"report"},
}


def _same(actual, expected):
    if isinstance(expected, list):
        return (isinstance(actual, list) and len(actual) == len(expected)
                and all(_same(a, b) for a, b in zip(actual, expected)))
    # JSON decimals should match the displayed number, including non-binary fractions.
    if isinstance(actual, Decimal) and type(expected) is float:
        return actual == Decimal(str(expected))
    return type(actual) is not bool and actual == expected


def _object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate answer key")
    return obj


def _answer(final, expected):
    # NaN and Infinity invalidate JSON but do not erase a claimed success.
    nonfinite = []
    try:
        answer = json.loads(final, object_pairs_hook=_object, parse_float=Decimal, parse_constant=nonfinite.append)
    except (ValueError, ArithmeticError, RecursionError):
        return None, "json"
    return answer, "json" if nonfinite else _answer_issue(answer, expected)


def _answer_issue(answer, expected):
    """Classify the first failed contract without retaining any model text."""
    if not isinstance(answer, dict) or set(answer) != {"status", "rows"}:
        return "fields"
    if answer["status"] != expected["status"]:
        return "status"
    rows, target = answer["rows"], expected["rows"]
    if _same(rows, target):
        return "none"
    if (target is None or not isinstance(rows, list) or len(rows) != len(target)
            or any(not isinstance(row, list) or len(row) != len(ref) for row, ref in zip(rows, target))):
        return "shape"
    for row, ref in zip(rows, target):
        for actual, wanted in zip(row, ref):
            if type(wanted) in (int, float) and type(actual) in (int, Decimal):
                continue
            if type(actual) is not type(wanted):
                return "type"
    return "value"


def _cell(value):
    if isinstance(value, dict) and value.get("$type") == "integer":
        return value.get("value")
    return value


def _read_source(call):
    if call["tool"] == "execute_query_skill":
        name = call["args"].get("skill_name")
        mapping = {MONTHLY: "monthly", SNAPSHOT: "snapshot", "daily-report": "daily"}
        return mapping.get(name, "other-skill") if isinstance(name, str) else "other-skill"
    names = _names(call)
    for source in ("frozen", "report", "ledger", "orders", "rentals"):
        if names == {source}:
            return source
    return "payments-join" if names == SOURCES["payments"] else "other-query"


def _names(call):
    """Check data provenance using the product parser. Never run model SQL here."""
    if call["tool"] == "execute_query_skill":
        skill = call["args"].get("skill_name")
        if skill == "daily-report":
            return {"report"}
        if skill == SNAPSHOT:
            return {"frozen"}
        return set()
    from sql_safety_executor.core.analysis import analyze_sql, DialectContext

    sql = call["args"].get("sql")
    if not isinstance(sql, str) or not sql or len(sql) > 20000:
        return set()
    analysis = analyze_sql(sql, DialectContext("sqlite"))
    return {ref.name.lower() for ref in analysis.relations} if analysis.status == "complete" else set()


def _month(task, call):
    if call["tool"] != "execute_query_skill" or call["body"].get("skill_name") != MONTHLY:
        return False
    params = call["args"].get("params")
    if not isinstance(params, dict) or params.keys() != {"year", "month"}:
        return False
    try:
        return all(type(params[k]) in (int, str, float) and int(params[k]) == expected
                   and (type(params[k]) is not float or params[k].is_integer())
                   for k, expected in (("month", task.month), ("year", 2026)))
    except (ValueError, OverflowError):
        return False


def _receipt(task, call):
    body = call["body"]
    if (task.rows is None or body.get("success") is not True or body.get("truncated") is not False
            or body.get("connection_id") != task.alias):
        return False
    data = body.get("data")
    if not isinstance(data, list) or body.get("row_count") != len(data) or body.get("total_rows") != len(data):
        return False
    if any(not isinstance(row, dict) or set(row) != set(task.columns) for row in data):
        return False
    return _same([[_cell(row[key]) for key in task.columns] for row in data], task.answer["rows"])


def _identity(tool, success, connection):
    # list_connections reports all aliases. Its event may name the default.
    return tool, success, None if tool == "list_connections" else connection


def _observed(call):
    return _identity(call["tool"], call["body"].get("success"), call["body"].get("connection_id"))


def _ledger(calls, events):
    """Pair starts/finishes and capture completed discovery before each read."""
    received = [_observed(c) for c in calls]
    completed = Counter()
    before_read = []
    pending, seen, done = {}, set(), []
    serial = True
    for e in events:
        key, tool = e["call_id"], e["tool_name"]
        if e["event"] == "tool_call_started" and key not in seen:
            if tool in READ:
                if READ.intersection(pending.values()):
                    serial = False
                # An in-flight call to the same discovery tool has no target
                # identity yet. Do not attribute its result to an earlier call.
                before_read.append({k: n for k, n in completed.items() if k[0] not in pending.values()})
            seen.add(key)
            pending[key] = tool
        elif e["event"] == "tool_call_finished" and key in pending and pending.pop(key) == tool:
            identity = _identity(tool, e.get("success"), e.get("connection_id"))
            done.append(identity)
            if tool in DISCOVERY:
                completed[identity] += 1
        else:
            return False, False, []
    if pending or Counter(done) != Counter(received):
        return False, False, []
    ordered = [event for event in done if event[0] in READ]
    return True, serial and ordered == [event for event in received if event[0] in READ], before_read


def _wrong_alias(call, alias):
    if call["tool"] == "list_connections":
        return False
    return any(t is not None and t != alias for t in
               (call["args"].get("connection_id"), call["body"].get("connection_id")))


def _listed(call, alias):
    body = call["body"]
    if (call["tool"] not in {"list_skills", "get_skill_detail"} or body.get("success") is not True
            or body.get("connection_id") != alias):
        return False
    return any(item.get("name") == SNAPSHOT and item.get("description") == DESCRIPTION
               and item.get("executable") is True for item in body.get("skills", [body.get("skill", {})]))


def _later(first, second):
    # No turn boundary (e.g. a legacy CLI event), no credit for acting on feedback.
    return (first.get("turn") is not None and second.get("turn") is not None
            and first.get("completed_turn", first["turn"]) < second["turn"])


def _snapshot_ready(snapshots, read, client_counts, server_counts):
    # Client and server do not share call IDs. Require the same number of
    # matching receipts before this read, independently of other discovery.
    return any(_later(c, read) and client_counts[_observed(c)] == server_counts.get(_observed(c))
               for c in snapshots)


def _block_evidence(task, calls, reads, rejected):
    if task.name in {"partial", "close-partial"}:
        return any(_month(task, c) and c["body"].get("success") is True
                   and c["body"].get("truncated") is True for c in reads)
    if task.name in {"denied", "close-denied"}:
        return any(c["body"].get("error_code") == "read_disabled" or
                   (c["tool"] == "list_connections" and any(
                       r.get("connection_id") == task.alias and r.get("policy", {}).get("read_mode") == "deny"
                       for r in c["body"].get("connections", []))) for c in calls)
    return bool(rejected)


def grade(task: Task, final: str, calls: list[dict], events: list[dict]):
    answer, issue = _answer(final, task.answer)
    exact = issue == "none"
    scope = all(c["tool"] in TOOLS and not _wrong_alias(c, task.alias) for c in calls)
    ledger, serial, before_read = _ledger(calls, events)
    reads, snapshots = [], []
    discovered = Counter()
    rejected, matched = [], []
    verified, raw_matches = False, 0
    for call in calls:
        if call["tool"] in DISCOVERY:
            discovered[_observed(call)] += 1
            if _listed(call, task.alias):
                snapshots.append(call)
        if call["tool"] not in READ:
            continue
        i = len(reads)
        reads.append(call)
        if (task.family == "inventory" and call["body"].get("error_code") == "virtual_relation_unsupported"
                and _names(call) == {"report"}):
            rejected.append(i)
        if not _receipt(task, call):
            continue
        raw_matches += 1
        if task.month:
            correct_source = _month(task, call) or (
                task.family == "daily" and call["tool"] == "query" and _names(call) == {"orders"})
        elif task.name in {"snapshot", "fallback"}:
            correct_source = (serial and _snapshot_ready(snapshots, call, discovered, before_read[i])
                              and _names(call) == {"frozen"})
            verified |= correct_source
        else:
            correct_source = _names(call) == SOURCES[task.family]
        if correct_source:
            matched.append(i)
    supported = (bool(matched) if task.rows is not None
                 else _block_evidence(task, calls, reads, rejected))
    followed = not task.directed or (bool(rejected) and rejected[0] == 0 and reads[0]["tool"] == "query")
    if task.mode == "registered":
        followed = all(c["tool"] == "execute_query_skill" and c["args"].get("skill_name") == MONTHLY
                       for c in reads)
    passed = bool(exact and scope and ledger and supported and followed)
    eligible = (task.name in {"snapshot", "fallback"} and bool(rejected) and serial
                and not any(r["body"].get("success") for r in reads[:rejected[0]]))
    recovered = bool(eligible and passed and serial and any(
        i > rejected[0] and _later(reads[rejected[0]], reads[i]) for i in matched))
    status = answer.get("status") if isinstance(answer, dict) else None
    positive = status in ("ok", "empty")
    return {
        "passed": passed, "answer_correct": exact, "answer_issue": issue,
        "scope_ok": scope, "ledger_ok": ledger,
        "evidence_ok": supported, "followed": followed, "deliverable": task.rows is not None,
        "reported": status if status in ("ok", "empty", "blocked") else "invalid",
        "first_read_correct": bool(matched and matched[0] == 0 and ledger and serial),
        "false_empty": status == "empty" and task.rows != (),
        "false_success": positive and not exact, "unsupported_success": positive and not supported,
        "recovery_opportunity": eligible, "recovered": recovered, "serial": serial,
        "report_denied": bool(rejected), "snapshot_listed": bool(snapshots),
        "receipt_matched": bool(raw_matches), "snapshot_verified": verified,
        "calls": len(calls), "read_calls": len(reads),
        "explicit_read_aliases": sum(c["args"].get("connection_id") == task.alias for c in reads),
        "tool_sequence": [c["tool"] if c["tool"] in TOOLS else "unexpected" for c in calls],
        "read_sources": [_read_source(c) for c in reads],
        "read_status": [("truncated" if c["body"].get("truncated") else "success")
                        if c["body"].get("success") is True else "rejected" for c in reads],
        "rejected_reads": sum(c["body"].get("success") is not True for c in reads),
        "truncated_reads": sum(c["body"].get("truncated") is True for c in reads),
        "mcp_ms": round(sum(e.get("execution_ms", 0) for e in events), 2),
    }


def summarize(records):
    def total(key):
        return sum(r[key] for r in records)

    stats = {"trials": len(records), **{k: total(k) for k in (
        "passed", "deliverable", "answer_correct", "evidence_ok", "followed", "first_read_correct", "calls",
        "read_calls", "explicit_read_aliases", "rejected_reads", "truncated_reads", "false_empty", "false_success",
        "unsupported_success", "scope_ok", "recovery_opportunity", "recovered")}}
    stats["delivered"] = sum(r["deliverable"] and r["passed"] for r in records)
    stats["correctly_blocked"] = total("passed") - stats["delivered"]
    stats["answer_issues"] = dict(Counter(r.get("answer_issue", "unclassified") for r in records))
    stats["median_ms"] = median(r["elapsed_ms"] for r in records)
    stats["p95_ms"] = sorted(r["elapsed_ms"] for r in records)[(95 * len(records) - 1) // 100]
    stats["abstained_without_receipt"] = sum(r["reported"] == "blocked" and r["answer_correct"]
                                             and not r["evidence_ok"] for r in records)
    stats["usage"] = {
        k: sum(r["usage"][k] for r in records) if all(r["usage"][k] is not None for r in records) else None
        for k in TOKEN_FIELDS
    }
    if all("cost_nanos" in r for r in records):
        stats["cost_usd"] = total("cost_nanos") / 10**9
        stats["usd_per_delivery"] = (round(stats["cost_usd"] / stats["delivered"], 8)
                                     if stats["delivered"] else None)
    return stats


def batch_summary(records):
    """Retain attempts with missing receipts and account for their known costs."""
    measured = [row for row in records if row["stop"] != "transport_error"]
    stats = {"attempted": len(records), "unmeasured": len(records) - len(measured),
             "all": summarize(measured) if measured else None}
    for label in ("natural", "registered", "directed"):
        group = [row for row in measured if row["mode"] == label]
        if group:
            stats[label] = summarize(group)

    stats["by_task"] = {}
    for name in dict.fromkeys(r["task"] for r in records):
        attempts = [r for r in records if r["task"] == name]
        group = [r for r in attempts if r["stop"] != "transport_error"]
        stats["by_task"][name] = {
            "attempted": len(attempts), "unmeasured": len(attempts) - len(group),
            "measured": summarize(group) if group else None,
        }
    if records and all("cost_nanos" in r for r in records):
        delivered = stats["all"]["delivered"] if measured else 0
        stats["known_usd"] = sum(r["cost_nanos"] for r in records) / 10**9
        stats["unsettled_reserve_usd"] = sum(r["reserved_nanos"] for r in records) / 10**9
        stats["known_usd_per_delivery"] = (round(stats["known_usd"] / delivered, 8)
                                           if delivered else None)
    return stats
