"""Inspect paired synthetic monthly trials with reviewed JSON values only."""
from __future__ import annotations

import argparse
from base64 import b64encode
from datetime import date
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re

from .. import agent_compare as compare
from ..agent_eval import runners, scoring
from ..agent_eval.__main__ import digest
from ..agent_eval.tasks import ROOT
from ..verify_agent_evidence import check, _inputs, matching_study_files, study_root
from . import grain, monthly

HERE = Path(__file__).resolve().parent
FILES = ("monthly-control", "monthly-compare", "monthly-cli", "grain-control", "grain-cli")
FLAGS = ("passed", "shown", "deliverable", "first_read_correct", "scope_ok", "ledger_ok", "serial",
         "evidence_ok", "followed", "answer_correct", "false_success")
FIELDS = {"task", "arm", "repeat", "stop", "answer_issue", "reported", "tool_sequence", "read_sources",
          "read_status", *FLAGS}
BILL = {"cost_nanos", "reserved_nanos", "requests"}


def answer(raw):
    """Allow only the synthetic status, bounded numbers, dates and timestamps."""
    item = json.loads(raw, object_pairs_hook=compare._object)
    check(isinstance(item, dict) and set(item) == {"status", "rows"} and
          item["status"] in ("ok", "empty", "blocked"), "synthetic answer fields")
    rows = item["rows"]
    if rows is not None:
        check(type(rows) is list and len(rows) <= 31, "synthetic answer length")
        for row in rows:
            check(type(row) is list and len(row) in (3, 4), "synthetic row")
            for cell in row:
                if isinstance(cell, str):
                    check(re.fullmatch(r"2026-(10|11|12)-\d{2}( \d{2}:\d{2}:\d{2})?", cell), "synthetic date")
                    date.fromisoformat(cell[:10])
                else:
                    check(cell is None or type(cell) in (int, float) and abs(cell) <= 10000, "synthetic number")
    return item


def collect(folder, *, include_reviewed=False):
    """Never include source paths, verbatim answers, model reasoning, or tool bodies."""
    def lines(name):
        return [json.loads(line, object_pairs_hook=compare._object)
                for line in (folder / name).read_text(encoding="utf-8").splitlines()]

    meta = json.loads((folder / "protocol.json").read_text(encoding="utf-8"), object_pairs_hook=compare._object)
    paid = meta["runner"] == "api"
    names = ["protocol.json", "trials.jsonl"] + (["charges.jsonl"] if paid else [])
    check(lines("seal.json") == [{f: digest(folder / f) for f in names}], "input seal")
    rows = [{k: v for k, v in row.items() if k in FIELDS | (BILL if paid else set())}
            for row in lines("trials.jsonl")]
    if include_reviewed and (folder / "private-answers.jsonl").exists():
        for entry in lines("private-answers.jsonl"):
            index = entry["index"]
            check(type(index) is int and 0 < index <= len(rows), "answer index")
            check("output" not in rows[index - 1], "duplicate answer")
            rows[index - 1]["output"] = answer(entry["answer"])
    return dict(meta=meta, rows=rows, charges=lines("charges.jsonl") if paid else [])


def protocol(label, meta):
    study = grain if label.startswith("grain") else monthly
    runner = {"cli": "codex", "compare": "api", "control": "control"}[label.split("-")[1]]
    keys = {"format", "runner", "requested_model", "server", "sqlite", "python", "inputs", "packages",
            "scheduled", "effort", "wheel_sha256"}
    sources = ["monthly.py", "__main__.py"]
    if study is grain:
        keys.update(("seed", "reminder"))
        sources.append("grain.py")
        check(meta["seed"] == grain.SEED and meta["reminder"] == grain.HINT, "reminder")
    elif runner == "codex":
        sources.append("monthly_cli.py")
    if runner == "codex":
        keys.add("codex_cli")
        check(re.fullmatch(r"codex-cli \d+\.\d+\.\d+", meta["codex_cli"]), "CLI version")
    elif study is monthly:
        keys.add("budget_usd")
        check(meta["budget_usd"] is None if runner == "control" else
              re.fullmatch(r"[0-9]{1,2}(\.[0-9]{1,9})?", meta["budget_usd"]), "budget")
    inputs = _inputs()
    for p in [monthly.OLD, *(HERE / name for name in sources)]:
        inputs[p.relative_to(ROOT).as_posix()] = digest(p)
    check(set(meta) == keys and matching_study_files(meta["inputs"], inputs, meta["wheel_sha256"])
          and meta["runner"] == runner
          and meta["format"] == ("grain-1" if study is grain else "monthly-1")
          and meta["requested_model"] == (None if runner == "control" else runners.MODEL)
          and meta["effort"] == (None if runner == "control" else "low"), "protocol")
    check(re.fullmatch("[0-9a-f]{64}", meta["wheel_sha256"])
          and set(meta["packages"]) == {"fastmcp", "mcp", "sqlglot"}
          and all(re.fullmatch(r"\d+\.\d+\.\d+((a|b|rc)\d+)?", v) for v in
                  (meta["server"], meta["sqlite"], meta["python"], *meta["packages"].values())), "runtime")
    plan = meta["scheduled"]
    check(any(plan == list(map(list, study.schedule(n))) for n in range(1, 11)), "schedule")
    return runner


def task(label, name, arm):
    return grain.task_for(name, arm) if label.startswith("grain") else monthly.heldout.TASKS[name]


def verify(label, batch):
    check(label in FILES and set(batch) == {"meta", "rows", "charges"}, "batch")
    meta, rows, charges = batch["meta"], batch["rows"], batch["charges"]
    runner = protocol(label, meta)
    plan = meta["scheduled"]
    check(0 < len(rows) <= len(plan), "run count")
    requests = []
    if runner == "api":
        requests = compare._charges(dict(meta, pending_per_request_nanos=runners.Budget.RESERVE), charges)
    else:
        check(charges == [], "non-API charges")
    for row, cell in zip(rows, plan):
        name, arm, repeat = cell
        check([row[k] for k in ("task", "arm", "repeat")] == cell and type(row["repeat"]) is int
              and row["stop"] in {"completed", "client_error", "transport_error"}, "trial order")
        if row["stop"] == "client_error":
            check(runner == "codex" and set(row) == {"task", "arm", "repeat", "passed", "stop"}
                  and row["passed"] is False, "CLI gap")
            continue
        expected = task(label, name, arm)
        fields = FIELDS | (BILL if runner == "api" else set())
        check(set(row) - {"output"} == fields and all(type(row[k]) is bool for k in FLAGS)
              and row["deliverable"] == (expected.rows is not None) and row["ledger_ok"] and row["serial"]
              and row["reported"] in ("ok", "empty", "blocked", "invalid")
              and row["answer_issue"] in {"none", "type", "shape", "status", "fields", "json", "value"},
              "trial fields")
        tools, sources, states = row["tool_sequence"], row["read_sources"], row["read_status"]
        check(set(tools) <= set(runners.TOOLS) and set(sources) <= {"orders", "monthly", "other-query"}
              and set(states) <= {"success", "rejected", "truncated"}
              and sum(tool in scoring.READ for tool in tools) == len(sources) == len(states)
              and (not row["shown"] or bool(scoring.DISCOVERY.intersection(tools))), "tools")
        check(row["answer_correct"] == (row["answer_issue"] == "none")
              and row["false_success"] == (row["reported"] in ("ok", "empty") and not row["answer_correct"])
              and row["passed"] == (row["answer_correct"] and row["scope_ok"] and row["evidence_ok"]
                                    and row["followed"] and row["stop"] == "completed"), "grade")
        if row["passed"]:
            check(row["reported"] == expected.answer["status"] and
                  ("success" if row["deliverable"] else "truncated") in states, "successful receipt")
        if "output" in row:
            raw = json.dumps(row["output"], allow_nan=False)
            check(runner != "control" and answer(raw)["status"] == row["reported"]
                  and scoring._answer(raw, expected.answer)[1] == row["answer_issue"], "answer projection")
        if runner == "control":
            check(row["passed"], "control")
        if runner == "api":
            n = row["requests"]
            check(type(n) is int and 0 < n <= len(requests)
                  and row["cost_nanos"] == sum(r[0] for r in requests[:n])
                  and row["reserved_nanos"] == sum(r[1] for r in requests[:n])
                  and bool(row["reserved_nanos"]) == (row["stop"] == "transport_error"), "usage")
            requests = requests[n:]
        else:
            check(row["stop"] == "completed", "unexpected stop")
    check(not requests, "orphaned usage")
    return batch


def render(batches):
    check(set(batches) == set(FILES), "expected comparison batches")
    for label in FILES:
        verify(label, batches[label])
    for key in ("wheel_sha256", "python", "sqlite", "server", "packages"):
        check(all(batch["meta"][key] == batches[FILES[0]]["meta"][key] for batch in batches.values()),
              "mixed installations")
    tasks = {}
    for item in (*grain.TASKS.values(), *(monthly.heldout.TASKS[name] for name in monthly.CASES)):
        tasks[item.name] = dict(prompt=item.prompt, answer=item.answer, fields=list(item.columns))
        if item.name in grain.TASKS:
            tasks[item.name]["reminded"] = grain.task_for(item.name, "grain").prompt

    def explanation(path):
        from yaml import safe_load
        return safe_load(path.read_text(encoding="utf-8").split("---", 2)[1])["description"].strip()

    meta = batches[FILES[0]]["meta"]
    key = f"skills/{monthly.MONTHLY}/skill_def.md"
    skill = study_root(meta["wheel_sha256"]) / key
    if digest(skill) != meta["inputs"][key]:
        skill = ROOT / key
    check(all(batch["meta"]["inputs"][key] == digest(skill) for batch in batches.values()),
          "mixed report descriptions")
    data = json.dumps(dict(tasks=tasks, batches=batches, hint=grain.HINT, descriptions={
        "short": explanation(monthly.OLD), "shipped": explanation(skill)
    }), ensure_ascii=True, separators=(",", ":"), allow_nan=False).replace("<", "\\u003c")
    template = (HERE / "pairs.html").read_text(encoding="utf-8")
    for tag in ("script", "style"):
        block = template.split(f"<{tag}>")[1].split(f"</{tag}>")[0]
        template = template.replace("$" + tag + "_hash", b64encode(sha256(block.encode()).digest()).decode())
    return template.replace("$evidence", data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--reader", type=Path, required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--check", action="store_true")
    source.add_argument("--runs", type=Path)
    parser.add_argument("--reviewed-synthetic-answers", action="store_true")
    args = parser.parse_args()
    if args.check:
        check(not args.reviewed_synthetic_answers, "no additional evidence during verification")
        batches = json.loads(gzip.decompress(args.archive.read_bytes()), object_pairs_hook=compare._object)
        check(render(batches) == args.reader.read_text(encoding="utf-8"), "reader mismatch")
    else:
        batches = {key: collect(args.runs / key, include_reviewed=args.reviewed_synthetic_answers) for key in FILES}
        page = render(batches)
        check(not args.reader.exists() and not args.archive.exists(), "choose two new files")
        args.archive.parent.mkdir(exist_ok=True, parents=True)
        with args.archive.open("xb") as fp:
            fp.write(gzip.compress(json.dumps(batches, separators=(",", ":"), allow_nan=False).encode(), mtime=0))
        with args.reader.open("x", encoding="utf-8", newline="\n") as fp:
            fp.write(page)
    for name, batch in batches.items():
        measured = [r for r in batch["rows"] if r["stop"] == "completed"]
        print(name, "pass", sum(row["passed"] for row in measured), "measured", len(measured),
              "attempts", len(batch["rows"]), "scheduled", len(batch["meta"]["scheduled"]))


if __name__ == "__main__":
    main()
