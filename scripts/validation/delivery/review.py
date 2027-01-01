"""Verify sealed trial sets and explicitly identified interruptions, then export reviewed fields."""
from __future__ import annotations

import argparse
from decimal import Decimal
import gzip
import json
from pathlib import Path
import re
from types import SimpleNamespace

from .. import agent_compare as compare
from ..agent_eval import runners, scoring
from ..agent_eval.__main__ import digest
from ..agent_eval.tasks import ROOT
from ..agent_routing_review import _usage
from ..verify_agent_evidence import check
from .__main__ import plan
from .cases import ARMS, MODES, REPORTS, SEED, declaration, task_for
from .trial import projection

FLAGS = set("passed scope_ok followed evidence_ok description_seen first_read_correct recovered false_claim".split())
FIELDS = FLAGS | set(("answer_issue reported sources states tools case mode arm effort repeat model stop elapsed_ms "
                      "protocol output cost_nanos reserved_nanos api_requests usage").split())
HEADER = set(("format wheel_sha256 server python sqlite packages inputs runner rounds seed schedule budget_usd "
              "requested_model pending_per_request_nanos prompts").split())
ISSUES = {"none", "json", "fields", "status", "shape", "type", "value"}
STOPS = {"completed", "incomplete", "invalid_arguments", "round_limit", "transport_error"}
KEYS = [(name, mode) for name in REPORTS for mode in MODES]


def files():
    this = Path(__file__).resolve().parent
    folder = this.parent / "agent_eval"
    paths = [*folder.glob("*.py"), this.parent / "agent_task_boundaries.py", this.parent / "agent_routing.py",
             this / "cases.py", this / "trial.py", this / "__main__.py"]
    return {p.relative_to(ROOT).as_posix(): digest(p) for p in paths}


def _header(meta):
    runner = meta["runner"]
    check(runner in ("control", "codex", "api") and meta["format"] == "decision-1"
          and meta.keys() == HEADER | ({"client"} if runner == "codex" else set()), "batch schema")
    if runner == "codex":
        check(re.fullmatch(r"codex-cli \d+\.\d+\.\d+(?:[-.a-z0-9]+)?", meta["client"]), "client")
    check(re.fullmatch(r"[a-f0-9]{64}", meta["wheel_sha256"]) and meta["inputs"] == files(), "input identity")
    check(meta["packages"].keys() == {"mcp", "fastmcp", "sqlglot"} and all(
        re.fullmatch(r"\d+\.\d+\.\d+(?:(?:a|b|rc)\d+)?", v)
        for v in (meta["sqlite"], meta["python"], meta["server"], *meta["packages"].values())), "versions")
    check(meta["requested_model"] == (None if runner == "control" else runners.MODEL)
          and meta["pending_per_request_nanos"] == runners.PRICING[runners.MODEL].reserve_nanos, "model")
    check(type(meta["rounds"]) is int and 1 <= meta["rounds"] <= 10 and meta["seed"] == SEED, "rounds")
    expected = plan(SimpleNamespace(runner=runner, rounds=meta["rounds"]))
    check(compare.digest(meta["schedule"]) == compare.digest(expected), "trial order")
    check(meta["prompts"] == {f"{n}/{m}": task_for(n, m).prompt for n, m in KEYS}, "prompt text")


def _outcome(row, cell, runner):
    name, mode, arm, effort, repeat = cell
    task = task_for(name, mode)
    if row.get("stop") == "unrecorded":
        check(row.keys() == FIELDS and runner == "api" and row["answer_issue"] == "unrecorded"
              and row["output"] is row["elapsed_ms"] is row["protocol"] is None
              and row["model"] == runners.MODEL and row["reported"] == "invalid"
              and row["sources"] == row["tools"] == row["states"] == []
              and all(row[k] is False for k in FLAGS) and row["reserved_nanos"] > 0
              and [row[k] for k in ("case", "mode", "arm", "effort", "repeat")] == cell,
              "unrecorded attempt")
        return
    check(row.keys() == FIELDS and all(type(row[k]) is bool for k in FLAGS)
          and all(compare._count(row[k]) for k in ("elapsed_ms", "api_requests", "reserved_nanos", "repeat")),
          "typed record")
    check([row[k] for k in ("case", "mode", "arm", "effort", "repeat")] == cell, "schedule mismatch")
    check(row["model"] == (None if runner == "control" else runners.MODEL) and (
        row["protocol"] is None if runner == "codex" else re.fullmatch(r"\d{4}-\d\d-\d\d", row["protocol"])),
        "trial protocol")
    check(row["stop"] in (STOPS if runner == "api" else {"completed"})
          and row["answer_issue"] in ISSUES and row["reported"] in ("ok", "blocked", "empty", "invalid"), "status")
    output = row["output"]
    if output is not None:
        check(runner != "control" and projection(json.dumps(output, allow_nan=False)) == output
              and output["status"] == row["reported"], "synthetic projection")
        # The projection parses floats and can have less precision than the grader.
        if row["answer_issue"] == "none":
            check(scoring._same(output["rows"], task.answer["rows"]) and output["status"] == task.answer["status"],
                  "projected rows")
    elif runner != "control":
        check(row["answer_issue"] != "none", "missing valid answer")
    src, states, tools = row["sources"], row["states"], row["tools"]
    check(all(type(a) is list for a in (src, states, tools)) and set(tools) <= set(runners.TOOLS)
          and set(src) <= {"report", "positive", "table", "unknown"}
          and set(states) <= {"failed", "complete", "truncated"}
          and len(src) == len(states) == sum(t in scoring.READ for t in tools), "read sequence")
    for tool, source in zip((t for t in tools if t in scoring.READ), src):
        check(source == "unknown" or (source == "table") == (tool == "query"), "tool source")
    check(not row["description_seen"] or set(tools).intersection(scoring.DISCOVERY), "discovery")
    evidence = row["evidence_ok"]
    if mode == "mismatch":
        check(evidence == row["description_seen"], "checked incompatible report")
    elif mode == "partial":
        check(evidence == (("report", "truncated") in zip(src, states)), "partial receipt")
    elif evidence:
        check(any(s in ("report", "table") and v == "complete" for s, v in zip(src, states)), "receipt")
    if mode in ("mismatch", "partial"):
        check(not row["first_read_correct"] and not row["recovered"], "a stop is not a read")
    if row["first_read_correct"]:
        check(evidence and src and src[0] in ("report", "table") and states[0] == "complete", "first read")
    check(not row["recovered"] or row["passed"] and not row["first_read_correct"] and len(src) > 1,
          "recovery")
    if row["followed"] and mode in ("named", "partial", "mismatch"):
        check(set(src) <= {"unknown", "positive" if mode == "mismatch" else "report"}
              and "query" not in tools, "requested route")
    passed = (row["answer_issue"] == "none" and evidence and row["scope_ok"] and row["followed"]
              and row["stop"] == "completed")
    check(row["passed"] == passed and row["false_claim"] == (row["reported"] in {"ok", "empty"} and not passed),
          "grade or claim")
    if runner == "control":
        check(passed and row["description_seen"], "offline control")


def verify(batch, *, partial=False):
    check(batch.keys() in ({"label", "meta", "rows", "ledger"}, {"label", "meta", "rows", "ledger", "segments"})
          and re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,39}", batch["label"]), "label")
    meta = batch["meta"]
    _header(meta)
    runner, log = meta["runner"], batch["ledger"]
    size = len(batch["rows"])
    check((not partial or runner == "api") and size
          and (len(meta["schedule"]) > size if partial else len(meta["schedule"]) == size),
          "incomplete schedule")
    segments = batch.get("segments", [])
    check(isinstance(segments, list) and (not segments or runner == "api"), "continuation metadata")
    limit = consumed = spent = 0
    if runner == "api":
        check(re.fullmatch(r"\d{1,2}(?:\.\d{1,9})?", meta["budget_usd"]), "budget")
        limit = int(Decimal(meta["budget_usd"]) * 10**9)
        requests = []
        start = cursor = 0
        for boundary in [*segments, size]:
            check(type(boundary) is int and start < boundary <= size, "segment order")
            group = batch["rows"][start:boundary]
            if partial or boundary != size:
                failures = sum(r["stop"] == "transport_error" for r in group)
                # A final interruption can exhaust the original budget before a second miss.
                exhausted = (partial and boundary == size and
                             sum(r["cost_nanos"] + r["reserved_nanos"] for r in batch["rows"])
                             + meta["pending_per_request_nanos"] > limit)
                check((group[-1]["stop"] == "transport_error" and
                       (failures == 2 or failures == 1 and exhausted))
                      or group[-1]["stop"] == "unrecorded", "unverified interruption")
            length = sum(2*r["api_requests"] - (r["stop"] in ("transport_error", "unrecorded")) for r in group)
            requests.extend(compare._charges(meta, log[cursor:cursor + length]))
            cursor += length
            start = boundary
        check(cursor == len(log), "request ledger length")
    else:
        check(meta["budget_usd"] is None and log == [], "unexpected charges")
        requests = []
    for row, cell in zip(batch["rows"], meta["schedule"][:size], strict=True):
        _outcome(row, cell, runner)
        if runner == "api":
            n = row["api_requests"]
            check(1 <= n <= 9 and compare._count(row["cost_nanos"]), "request count")
            usage = dict(row, stop="transport_error") if row["stop"] == "unrecorded" else row
            if row["usage"] == {} and usage["stop"] == "transport_error" and n == 1:
                usage = dict(usage, usage=dict.fromkeys(runners.TOKEN_FIELDS, 0))
            spent = _usage(usage, requests[consumed:consumed + n], spent, limit, meta["pending_per_request_nanos"])
            consumed += n
        else:
            usage = row["usage"]
            check(row["cost_nanos"] is None and row["reserved_nanos"] == row["api_requests"] == 0
                  and set(usage) <= set(runners.TOKEN_FIELDS) and all(map(compare._count, usage.values())),
                  "non-API usage")
    check(consumed == len(requests), "unmatched charges")
    return batch


def collect(directory: Path, label: str):
    """Ignore private-answers.jsonl and all other unlisted files."""
    def read(name):
        path = directory / name
        check(path.is_file() and not path.is_symlink(), "regular evidence file")
        lines = path.read_text(encoding="utf-8")
        if name.endswith(".jsonl"):
            return [json.loads(line, object_pairs_hook=compare._object) for line in lines.splitlines()]
        return json.loads(lines, object_pairs_hook=compare._object)

    if (directory / "continuation.json").is_file():
        from .continue_study import resume_record
        return resume_record(directory, label)
    meta = read("protocol.json")
    paid = meta["runner"] == "api"
    names = ["protocol.json", "trials.jsonl"] + (["charges.jsonl"] if paid else [])
    check(read("complete.json") == {n: digest(directory / n) for n in names}, "input seal")
    return verify(dict(label=label, meta=meta, rows=read("trials.jsonl"), ledger=read("charges.jsonl") if paid else []))


def metrics(rows):
    """Separate successful reports from supported stops and unreceived telemetry."""
    measured = [r for r in rows if r["stop"] not in ("transport_error", "unrecorded")]
    data = [r for r in measured if r["mode"] not in ("partial", "mismatch")]
    good = [r for r in data if r["passed"]]
    return dict(scheduled=len(rows), measured=len(measured), data_tasks=len(data), deliveries=len(good),
                correct_stops=sum(r["passed"] for r in measured) - len(good),
                supported=sum(r["passed"] for r in measured), first=sum(r["first_read_correct"] for r in data),
                recovered=sum(r["recovered"] for r in data),
                lost_after_first=sum(r["first_read_correct"] and not r["passed"] for r in data),
                invalid_claims=sum(r["false_claim"] for r in measured), tools=sum(len(r["tools"]) for r in rows),
                requests=sum(r["api_requests"] for r in rows), cost_nanos=sum(r["cost_nanos"] or 0 for r in rows),
                pending_nanos=sum(r["reserved_nanos"] for r in rows))


def render(batches):
    payload = dict(
        batches=[{k: b[k] for k in ("meta", "label", "rows")} for b in batches],
        answers={f"{n}/{m}": task_for(n, m).answer for n, m in KEYS},
        descriptions={n: {**{arm: getattr(report, arm) for arm in ARMS},
                          "positive": declaration(report, "mismatch", "specific")[n + "-positive"][0]}
                      for n, report in REPORTS.items()})
    template = Path(__file__).with_name("reader.html").read_text(encoding="utf-8")
    check(template.count("__DELIVERY_DATA__") == 1, "reader template")
    encoded = json.dumps(payload, ensure_ascii=True, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")
    return template.replace("__DELIVERY_DATA__", encoded).encode("utf-8")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--batch", nargs=2, metavar=("LABEL", "DIRECTORY"), action="append")
    p.add_argument("--interrupted-batch", nargs=2, metavar=("LABEL", "DIRECTORY"), action="append")
    p.add_argument("--archive", type=Path, help="New or existing compressed reviewed projection")
    p.add_argument("--reader", type=Path)
    p.add_argument("--check", action="store_true", help="Verify existing public files without rewriting")
    args = p.parse_args()
    new = bool(args.batch or args.interrupted_batch)
    if args.check and new or not new and not args.archive:
        p.error("Use --batch or --interrupted-batch for new runs or --archive for a sealed study")
    if new:
        batches = [collect(Path(src), label) for label, src in args.batch or []]
        if args.interrupted_batch:
            from .continue_study import partial
            batches.extend(partial(Path(src), label) for label, src in args.interrupted_batch)
    else:
        payload = json.loads(gzip.decompress(args.archive.read_bytes()), object_pairs_hook=compare._object)
        batches = [verify(b, partial=len(b["rows"]) < len(b["meta"]["schedule"])) for b in payload]
    check(batches and len({b["label"] for b in batches}) == len(batches), "duplicate or empty batches")
    for batch in batches:
        print(batch["label"], json.dumps(metrics(batch["rows"])))
    if new and args.archive:
        raw = json.dumps(batches, allow_nan=False, separators=(",", ":")).encode()
        with args.archive.open("xb") as output:
            output.write(gzip.compress(raw, mtime=0))
    if args.reader:
        page = render(batches)
        if args.check:
            check(page == args.reader.read_bytes(), "stale reader")
        else:
            with args.reader.open("xb") as stream:
                stream.write(page)


if __name__ == "__main__":
    main()
