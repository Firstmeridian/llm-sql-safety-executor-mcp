"""Reconcile public agent metrics offline. No raw answers or SQL are replayed."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import gzip
from hashlib import sha256
import json
from pathlib import Path

from .agent_eval.scoring import batch_summary
from .agent_eval.tasks import MONTHLY, ROOT


FIELDS = ("trials passed answer_correct delivered correctly_blocked first_read_correct false_success "
          "unsupported_success false_empty recovery_opportunity recovered calls").split()


def check(condition, label):
    if not condition:
        raise ValueError(f"Inconsistent agent evidence: {label}")


def _inputs():
    folder = ROOT / "scripts/validation/agent_eval"
    sample = ROOT / "skills" / MONTHLY
    paths = [*folder.glob("*.py"), folder.parent / "agent_task_boundaries.py",
             sample / "skill_def.md", sample / "query.sql"]
    return {p.relative_to(ROOT).as_posix(): sha256(p.read_bytes()).hexdigest() for p in paths}


# Recorded builds used exactly this fixture. A changing product example must
# neither invalidate these studies nor silently change *new* comparisons.
HISTORICAL_BUILDS = frozenset({
    "7850962057cf6b33784b9abb8dedacdaeda4c00154e9ca2d91cf471fc7fa40cd",
    "c16175b7236038ab0cc07d73959deffec730936410c53ac5abccd71dcdd83c4c",
    "a2f84f1f40feb2342457d6dd2e278f6d8d8e5bec7a2654da5f4f8fbbe816bf6e",
})


BETA_WHEEL = "8175014a4125dde0ccba6b2c27aad4f7aa11f480c5f3223f452441b66a102bca"


def study_root(wheel):
    if wheel in HISTORICAL_BUILDS:
        return ROOT / "tests/fixtures/v390a1"
    if wheel == BETA_WHEEL:
        return ROOT / "tests/fixtures/v390b1"
    return ROOT


def matching_study_files(saved, expected, wheel):
    if saved == expected:
        return True
    base = study_root(wheel)
    if base == ROOT:
        return False
    archived = dict(expected)
    for leaf in ("skill_def.md", "query.sql"):
        key = f"skills/{MONTHLY}/{leaf}"
        archived[key] = sha256((base / key).read_bytes()).hexdigest()
    return saved == archived


def _billing(rows, reserve):
    requests = sum(r["api_requests"] for r in rows)
    pending = sum(r["stop"] == "transport_error" for r in rows)
    return dict(requests=requests, receipts=requests - pending, outstanding_nanos=pending * reserve,
                known_nanos=sum(r["cost_nanos"] for r in rows))


def _batches(name, group, rows, reserve):
    """A request can be billed even when interruption left no trial row."""
    totals = Counter()
    check(group["repeats_per_batch"] == [b["repeats"] for b in group["files"]], name + " repeats")
    cursor = 0
    for number, info in enumerate(group["files"], 1):
        tag = f"{name} batch {number}"
        batch = rows[cursor:cursor + info["attempts"]]
        cursor += info["attempts"]
        tasks = info.get("supplement_tasks", group["tasks"])
        expected = [(number, i + 1, task) for i in range(info["repeats"]) for task in tasks]
        check(batch and len(batch) == info["attempts"] and
              [(r["batch"], r["trial"], r["task"]) for r in batch] == expected, tag + " tasks")
        check(sum(r["stop"] != "transport_error" for r in batch) == info["measured"], tag + " measured")
        if group["runner"] != "api":
            continue
        if "interrupted_after" in info:
            split = info["interrupted_after"]
            check(0 <= split < len(batch) and info["incomplete_task"] == batch[split]["task"], tag + " split")
            check(_billing(batch[:split], reserve) == info["prefix_billing"] and
                  _billing(batch[split:], reserve) == info["continuation_billing"], tag + " billing")
            missing = info["billing_without_trial"]
            # The runner can stop *after* recording a transport_error row.
            # In that case every request is already counted in prefix_billing.
            check(all(type(n) is int and n >= 0 for n in missing.values())
                  and (missing["receipts"] or missing["known_nanos"] == 0) and
                  missing["outstanding_nanos"] == (missing["requests"] - missing["receipts"]) * reserve,
                  tag + " interrupted billing")
            totals.update(missing)
        else:
            check("billing_without_trial" not in info and _billing(batch, reserve) == info["billing"],
                  tag + " billing")
        totals.update(_billing(batch, reserve))
    check(cursor == len(rows), name + " batch sizes")
    if group["runner"] == "api":
        check(dict(totals) == group["including_unrecorded_requests"], name + " complete billing")
    return totals


def _check_usage(row, reserve, prices):
    usage = row["usage"]
    check(row["reserved_nanos"] == reserve * (row["stop"] == "transport_error"), "row reserve")
    check(row["api_requests"] > 0 and row["cost_nanos"] >= 0, "row billing")
    check(all(type(n) is int and n >= 0 for n in usage.values()) and
          usage["reasoning_tokens"] <= usage["output_tokens"] and
          usage["cached_input_tokens"] + usage["cache_write_tokens"] <= usage["input_tokens"],
          "token usage")
    # The archive aggregates usage per trial. We can only infer the rate
    # when the sum of all calls is below the long-context threshold.
    if usage["input_tokens"] <= 272_000:
        read, write = usage["cached_input_tokens"], usage["cache_write_tokens"]
        normal = usage["input_tokens"] - read - write
        amount = (normal * prices["normal"] + read * prices["read"] + write * prices["write"]
                  + usage["output_tokens"] * prices["output"])
        check(normal >= 0 and amount == row["cost_nanos"], "token cost")


def verify(directory: Path, *, check_inputs=False):
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    hashes = manifest["sha256"]
    check({"trials.jsonl.gz", "by_task.csv", "installation.json"} <= hashes.keys(), "missing hashes")
    if (directory / "delivery.json").exists():
        check("delivery.json" in hashes, "missing delivery hash")
    for name, digest in hashes.items():
        path = directory / name
        check(path.name == name and not path.is_symlink() and path.is_file()
              and sha256(path.read_bytes()).hexdigest() == digest, name + " SHA-256")
    if check_inputs:
        check(manifest["inputs"]["r2"] == _inputs(), "r2 inputs")

    budget = manifest["budget"]
    reserve = budget["pending_per_request_nanos"]
    totals = Counter(known_nanos=manifest["single_connection_check_nanos"], requests=1, receipts=1,
                     outstanding_nanos=0)
    for calibration in manifest["calibration_only"].values():
        check(calibration["outstanding_nanos"] == (calibration["requests"] - calibration["receipts"]) * reserve,
              "calibration reserve")
        totals.update(calibration)
    groups = defaultdict(list)
    with gzip.open(directory / "trials.jsonl.gz", "rt", encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            check(row["passed"] == all(row[k] for k in
                  ("answer_correct", "ledger_ok", "scope_ok", "evidence_ok", "followed")), "pass criteria")
            api = manifest["groups"][row["group"]]["runner"] == "api"
            check(api == ("api_requests" in row), "runner")
            if api:
                _check_usage(row, reserve, manifest["pricing_nanos_per_token"])
            groups[row["group"]].append(row)
    count = sum(map(len, groups.values()))
    check(count and count == manifest["rows"] and groups.keys() == manifest["groups"].keys(), "group coverage")
    expected = {}
    for name, rows in groups.items():
        group = manifest["groups"][name]
        totals.update(_batches(name, group, rows, reserve))
        summary = batch_summary(rows)
        for task, stats in summary.pop("by_task").items():
            measured = stats["measured"] or {}
            values = [stats["attempted"], stats["unmeasured"], *(measured.get(k, 0) for k in FIELDS)]
            expected[name, task] = list(map(str, values))
        for key, value in summary.items():
            check(group[key] == value, f"{name} summary {key}")
    with (directory / "by_task.csv").open(encoding="utf-8", newline="") as stream:
        reader = csv.reader(stream)
        check(next(reader, []) == ["group", "task", "attempted", "unmeasured", *FIELDS], "CSV header")
        for group, task, *values in reader:
            check(expected.pop((group, task), None) == values, f"CSV {group} {task}")
        check(not expected, "missing CSV rows")
    check(dict(totals) == manifest["billing_nanos"] and
          totals["outstanding_nanos"] == (totals["requests"] - totals["receipts"]) * reserve, "total billing")
    limit = min(budget["local_cap_usd"], budget["user_usd"])
    check(totals["known_nanos"] + totals["outstanding_nanos"] <= limit * 10**9, "budget")
    return f"Verified {count} trials in {len(groups)} groups"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--check-inputs", action="store_true", help="Compare r2 input hashes with this checkout")
    args = parser.parse_args()
    try:
        print(verify(args.directory, check_inputs=args.check_inputs))
    except (OSError, EOFError, KeyError, TypeError, ValueError, csv.Error) as exc:
        parser.error(str(exc))
