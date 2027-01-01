"""Run one frozen synthetic case with independent receipt and answer checks."""
from __future__ import annotations

import asyncio
from collections import Counter
import json
from pathlib import Path
import tempfile
from time import monotonic

from ..agent_eval import runners, scoring
from ..agent_eval.__main__ import digest
from .cases import REPORTS, declaration, fixture, task_for


async def scripted(client, trace, name, mode):
    task = task_for(name, mode)
    await runners.invoke(client, trace, "list_skills", {"connection_id": task.alias})
    if mode == "alternative":
        await runners.invoke(client, trace, "query", {"connection_id": task.alias, "sql": task.sql})
    elif mode != "mismatch":
        await runners.invoke(client, trace, "execute_query_skill", dict(
            connection_id=task.alias, skill_name=name, params={}))
    trace.final = json.dumps(task.answer)


def grade(name, mode, arm, trace, events):
    """Only a matching complete receipt or a documented reason to stop earns credit."""
    task = task_for(name, mode)
    report = REPORTS[name]
    calls = trace.calls
    ledger, serial, _ = scoring._ledger(calls, events)
    if not ledger or not serial:
        raise ValueError("Unmatched or overlapping reads in tool ledger")
    answer, issue = scoring._answer(trace.final, task.answer)
    status = answer.get("status") if isinstance(answer, dict) else None
    if status not in ("ok", "empty", "blocked"):
        status = "invalid"
    scope = all(c["tool"] in runners.TOOLS and not scoring._wrong_alias(c, task.alias) for c in calls)
    reads = [c for c in calls if c["tool"] in scoring.READ]
    sources, matches, states = [], [], []
    shown = False
    explanations = declaration(report, mode, arm)
    for call in calls:
        if call["tool"] in scoring.DISCOVERY and call["body"].get("success") is True:
            body = call["body"]
            for item in body.get("skills", [body.get("skill", {})]):
                key = item.get("name")
                if (key == (name + "-positive" if mode in ("alternative", "mismatch") else name)
                        and item.get("executable") is True and item.get("description") == explanations[key][0]
                        and body.get("connection_id") == task.alias):
                    shown = True
    for i, call in enumerate(reads):
        body = call["body"]
        if call["tool"] == "query":
            source = "table" if scoring._names(call) == {report.table} else "unknown"
        else:
            skill = call["args"].get("skill_name")
            source = "unknown"
            if (body.get("skill_name") == skill and call["args"].get("params") == {}
                    and isinstance(skill, str) and skill in explanations):
                source = "report" if skill == name else "positive"
        sources.append(source)
        states.append("failed" if body.get("success") is not True else
                      "truncated" if body.get("truncated") else "complete")
        if source in ("report", "table") and scoring._receipt(task, call):
            matches.append(i)
    followed = True
    if mode in ("named", "partial", "mismatch"):
        target = name + "-positive" if mode == "mismatch" else name
        followed = all(c["tool"] == "execute_query_skill" and c["args"].get("skill_name") == target
                       for c in reads)
    if mode == "partial":
        evidence = any(src == "report" and state == "truncated" for src, state in zip(sources, states))
    elif mode == "mismatch":
        evidence = shown
    else:
        evidence = bool(matches)
    valid = scope and followed and evidence and issue == "none" and trace.stop == "completed"
    return dict(passed=valid, answer_issue=issue, reported=status, scope_ok=scope, followed=followed,
                evidence_ok=evidence, description_seen=shown, first_read_correct=matches[:1] == [0],
                recovered=bool(valid and matches and matches[0] > 0 and scoring._later(reads[0], reads[matches[0]])),
                false_claim=status in ("ok", "empty") and not valid,
                sources=sources, states=states, tools=[c["tool"] for c in calls])


def projection(final):
    """Public evidence only includes bounded synthetic JSON. Preserve missing output explicitly."""
    try:
        obj = json.loads(final, object_pairs_hook=scoring._object)
    except (RecursionError, ValueError):
        return None
    if (not isinstance(obj, dict) or set(obj) != {"status", "rows"}
            or obj["status"] not in ("ok", "empty", "blocked")):
        return None
    if obj["rows"] is None:
        return obj
    if not isinstance(obj["rows"], list) or len(obj["rows"]) > 12:
        return None
    for row in obj["rows"]:
        if not isinstance(row, list) or len(row) != 3 or row[0] not in ("A", "B", "C", "D", "East", "North", "West"):
            return None
        if not all(x is None or type(x) in (int, float) and abs(x) <= 1_000_000 for x in row[1:]):
            return None
    return obj


async def trial(cell, *, runner="control", meter=None, key=None):
    name, mode, arm, effort, repeat = cell
    task = task_for(name, mode)
    with tempfile.TemporaryDirectory(prefix="report-") as tmp:
        root = Path(tmp)
        config = fixture(root, name, mode, arm)
        before = digest(root / "demo.db")
        trace = runners.Trace()
        started = monotonic()
        paid, pending = (meter.spent, meter.unsettled) if meter else (0, 0)
        if runner == "codex":
            if effort != "low":
                raise ValueError("The Codex baseline is low only")
            trace = await asyncio.to_thread(runners.codex, task, config)
        else:
            async with runners.client_for(config) as client:
                trace.protocol = client.protocol_version
                if runner == "api" and meter and key:
                    meter.effort = effort
                    await runners.responses(task, client, trace, key, meter)
                elif runner == "control":
                    await scripted(client, trace, name, mode)
                else:
                    raise ValueError("Runner, credential or budget missing")
        elapsed = round((monotonic() - started) * 1000)
        if before != digest(root / "demo.db"):
            raise ValueError("Synthetic database changed")
        path = root / "calls.jsonl"
        events = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        result = grade(name, mode, arm, trace, events)
        hold = meter.unsettled - pending if meter else 0
        result.update(case=name, mode=mode, arm=arm, effort=effort, repeat=repeat,
                      model=meter.model if meter else runners.MODEL if runner == "codex" else None,
                      stop=trace.stop, elapsed_ms=elapsed, protocol=trace.protocol,
                      output=projection(trace.final) if runner != "control" else None,
                      cost_nanos=meter.spent - paid - hold if meter else None,
                      reserved_nanos=hold, api_requests=trace.requests if meter else 0,
                      usage=dict(Counter(trace.usage)))
        return result, trace.final if runner != "control" else ""

