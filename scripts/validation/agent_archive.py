"""Pack or verify a portable, strictly typed record of a held-out comparison."""
from __future__ import annotations

import argparse
import csv
from decimal import InvalidOperation
import gzip
from hashlib import sha256
import io
import json
import math
from pathlib import Path
import re

from . import agent_compare as page
from .agent_eval import heldout, tasks
from .verify_agent_evidence import check


FORMAT = "agent-comparison-v1"
MAX_BYTES = 32 * 1024 * 1024
META = set("inputs packages prompt_set prompt_sha256 python repeats runner server sqlite tasks wheel_sha256".split())
PAID = {"budget_usd", "pending_per_request_nanos", "requested_model", "effort"}
FLAGS = set("""
    passed answer_correct scope_ok ledger_ok evidence_ok followed deliverable first_read_correct
    false_empty false_success unsupported_success recovery_opportunity recovered serial report_denied
    snapshot_listed receipt_matched snapshot_verified
""".split())
COUNTS = set("calls read_calls explicit_read_aliases rejected_reads truncated_reads elapsed_ms trial".split())
LABELS = set("""
    answer_issue reported task mode protocol stop usage mcp_ms tool_sequence read_sources read_status
""".split())
BILL = {"cost_nanos", "reserved_nanos", "api_requests"}
SUITES = {s.PROMPT_SET: s.TASKS for s in (tasks, heldout)}
FILES = {"inputs.json", "trials.jsonl", "summary.json"}


def _public_fields(data, control):
    """Reject extra fields before serializing. Never collect arbitrary run directory contents."""
    expected = FILES if control else (FILES | {"charges.jsonl"})
    check(data.keys() == expected or not control and data.keys() == expected - {"summary.json"}, "batch files")
    meta = data["inputs.json"]
    check(meta.keys() == (META if control else META | PAID), "metadata fields")
    check(meta["packages"].keys() == {"mcp", "sqlglot", "fastmcp"}, "package fields")
    check(all(re.fullmatch(r"[0-9][a-zA-Z0-9.+_-]{0,39}", v)
              for v in (meta["server"], meta["python"], meta["sqlite"], *meta["packages"].values())),
          "runtime versions")
    if not control:
        check(re.fullmatch(r"[0-9]{1,2}(?:\.[0-9]{1,9})?", meta["budget_usd"]), "numeric budget")
    for r in data["trials.jsonl"]:
        check(r.keys() == FLAGS | COUNTS | LABELS | (set() if control else BILL), "trial fields")
        check(all(type(r[f]) is bool for f in FLAGS) and all(page._count(r[f]) for f in COUNTS),
              "trial flags and counters")
        check(type(r["mcp_ms"]) in (int, float) and math.isfinite(r["mcp_ms"]) and r["mcp_ms"] >= 0,
              "MCP time")
    # All other values (task names, hashes, labels, summaries and ledgers) are checked
    # against the reviewed sources or reconstructed by the same comparison verifier.


def _control(data, first, protocol):
    _public_fields(data, True)
    meta, rows = data["inputs.json"], data["trials.jsonl"]
    suite = SUITES[meta["prompt_set"]]
    expected = {k: first[k] for k in META}
    expected.update(runner="control", tasks=list(suite), repeats=1, prompt_set=meta["prompt_set"],
                    prompt_sha256={n: sha256(t.prompt.encode()).hexdigest() for n, t in suite.items()})
    check(page.digest(meta) == page.digest(expected), "control task set or installation")
    check([r["task"] for r in rows] == list(suite), "control coverage")
    for r in rows:
        task = suite[r["task"]]
        page.attempt(r, 1)
        check(r["passed"] and r["trial"] == 1 and r["stop"] == "completed"
              and r["mode"] == task.mode and r["reported"] == task.answer["status"]
              and r["deliverable"] == (task.rows is not None) and r["protocol"] == protocol
              and r["usage"].keys() == set(page.TOKEN_FIELDS)
              and all(page._count(v) and not v for v in r["usage"].values()), "control outcome")
        check(isinstance(r["read_sources"], list) and isinstance(r["read_status"], list)
              and len(r["read_sources"]) == len(r["read_status"]) == r["read_calls"]
              and all(s in page.SKILL_SOURCES | page.SQL_SOURCES for s in r["read_sources"])
              and all(s in {"success", "truncated", "rejected"} for s in r["read_status"]), "control path")
    check(page.digest(data["summary.json"]) == page.digest(page.batch_summary(rows)), "control summary")
    return meta["prompt_set"], dict(passed=len(rows), sha256=page.digest(data))


def validate(payload):
    check(payload.keys() == {"format", "runs", "supplements", "controls"} and payload["format"] == FORMAT,
          "archive schema")
    for group in ("runs", "supplements", "controls"):
        check(isinstance(payload[group], list), "batch list")
    for entry in payload["runs"] + payload["supplements"]:
        check(isinstance(entry, list) and len(entry) == 2, "batch entry")
        _public_fields(entry[1], False)
    report = page.compare_records(payload["runs"], payload["supplements"])
    first = payload["runs"][0][1]["inputs.json"]
    controls = dict(_control(data, first, report["protocol"]) for data in payload["controls"])
    check(len(controls) == len(payload["controls"]), "duplicate control set")
    return report, controls


def _csv(report):
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["model", "task", "objective", "observed_rounds", "measured", "interrupted", "missing",
                     "exact_answer", "strict_pass", "wrong_claim", "unbacked_claim", "stop_without_receipt",
                     "calls", "supplements", "known_nanos", "pending_nanos"])
    for model, rows in report["rows"].items():
        for task in report["tasks"]:
            n = len(report["rounds"])
            s = page._stats([r for r in rows if r["task"] == task["name"]], n)
            writer.writerow([model, task["name"], "answer" if task["deliverable"] else "stop",
                             n, s["n"], s["interrupted"], s["missing"], s["exact_answers"] + s["exact_stops"],
                             s["answered"] + s["stopped"], s["false_success"], s["unbacked"],
                             s["stop_without_receipt"], s["calls"], s["extra"], s["known"], s["pending"]])
    return out.getvalue().encode("utf-8")


def _manifest(report, controls, packed, table):
    return dict(format=FORMAT, wheel=report["wheel"], reviewed=report["reviewed"], identity=report["identity"],
                prompt_set=report["prompt_set"], protocol=report["protocol"], models=report["models"],
                rounds=report["rounds"], controls=controls, results=report["views"]["all"],
                files={"batches.json.gz": sha256(packed).hexdigest(), "by-task.csv": sha256(table).hexdigest()},
                comparison_sha256=page.digest(report))


def pack(directory, runs, supplements=(), controls=()):
    payload = dict(format=FORMAT, runs=[[n, page._read(Path(p))] for n, p in runs],
                   supplements=[[n, page._read(Path(p))] for n, p in supplements],
                   controls=[page._read(Path(p), control=True) for p in controls])
    report, identities = validate(payload)
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    check(len(raw) <= MAX_BYTES, "archive too large")
    packed = gzip.compress(raw, mtime=0)
    table = _csv(report)
    meta = _manifest(report, identities, packed, table)
    directory.mkdir(parents=True, exist_ok=False)
    (directory / "batches.json.gz").write_bytes(packed)
    (directory / "by-task.csv").write_bytes(table)
    (directory / "manifest.json").write_bytes((json.dumps(meta, indent=2, sort_keys=True) + "\n").encode())
    return verify(directory)


def verify(directory):
    def read(name):
        path = directory / name
        check(path.is_file() and not path.is_symlink() and path.stat().st_size <= MAX_BYTES, "archive member")
        return path.read_bytes()

    packed = read("batches.json.gz")
    table = read("by-task.csv")
    meta = json.loads(read("manifest.json"), object_pairs_hook=page._object)
    check(meta["files"]["batches.json.gz"] == sha256(packed).hexdigest(), "batch digest")
    with gzip.open(io.BytesIO(packed), "rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    check(len(raw) <= MAX_BYTES, "archive too large")
    payload = json.loads(raw, object_pairs_hook=page._object)
    report, controls = validate(payload)
    check(table == _csv(report), "per-task counts")
    check(page.digest(meta) == page.digest(_manifest(report, controls, packed, table)), "manifest totals")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--pack", type=Path, help="Create a new evidence directory")
    source.add_argument("--archive", type=Path, help="Recompute and verify an existing evidence directory")
    for flag in ("--run", "--supplement"):
        parser.add_argument(flag, action="append", nargs=2, metavar=("FIRST_ROUND", "DIR"), default=[])
    parser.add_argument("--control", action="append", type=Path, default=[], help="Complete --all or --heldout")
    parser.add_argument("--output", type=Path, help="Write a new, standalone comparison HTML page")
    args = parser.parse_args(argv)
    try:
        if args.output:
            check(args.output.suffix.lower() == ".html" and not args.output.exists(), "new .html file required")
        if args.pack:
            check(args.run, "at least one --run is required")
            report = pack(args.pack, [(int(n), p) for n, p in args.run],
                          [(int(n), p) for n, p in args.supplement], args.control)
        else:
            check(not (args.run or args.supplement or args.control), "use batch arguments only with --pack")
            report = verify(args.archive)
        if args.output:
            with args.output.open("x", encoding="utf-8", newline="\n") as out:
                out.write(page.render(report))
        print(f"Verified {len(report['models'])} models, {len(report['rounds'])} rounds, {report['wheel']}")
    except (OSError, EOFError, KeyError, TypeError, ValueError, AttributeError, InvalidOperation) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
