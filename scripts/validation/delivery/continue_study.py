"""Explicitly run only unstarted cells after two unpriced API requests. Keep both ledgers intact."""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from decimal import Decimal
import json
import os
from pathlib import Path

from ..agent_eval.__main__ import digest
from ..agent_routing import Meter
from ..verify_agent_evidence import check
from .__main__ import identity, retain
from .review import FLAGS, compare, metrics, verify
from .trial import trial


def load(path):
    check(path.is_file() and not path.is_symlink(), "regular input")
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".jsonl":
        return [json.loads(line, object_pairs_hook=compare._object) for line in text.splitlines()]
    return json.loads(text, object_pairs_hook=compare._object)


def partial(directory, label, depth=0):
    """Validate a crashed prefix. An open tail has a price reservation but no observable answer."""
    check(depth < 8 and not (directory / "complete.json").exists(), "unfinished API study required")
    if (directory / "continuation.json").exists():
        prior = previous(directory, label, depth)
        prior["segments"] = [*prior.get("segments", []), len(prior["rows"])]
    else:
        meta = load(directory / "protocol.json")
        check(meta["runner"] == "api", "API study required")
        prior = dict(meta=meta, rows=[], ledger=[], label=label)
    rows, log = load(directory / "trials.jsonl"), load(directory / "charges.jsonl")
    charges = compare._charges(prior["meta"], log)
    tail = charges[sum(r["api_requests"] for r in rows):]
    if tail:
        check(tail[-1][1] and not any(c[1] for c in tail[:-1]) and len(tail) <= 9, "unassigned receipt")
        position = len(prior["rows"]) + len(rows)
        name, mode, arm, effort, repeat = prior["meta"]["schedule"][position]
        counts = Counter()
        for _, _, tokens in tail:
            counts.update(tokens)
        rows.append(dict(**dict.fromkeys(FLAGS, False), case=name, mode=mode, arm=arm, effort=effort,
                         repeat=repeat, model=prior["meta"]["requested_model"], elapsed_ms=None, protocol=None,
                         stop="unrecorded", reported="invalid", answer_issue="unrecorded", output=None,
                         sources=[], tools=[], states=[], usage=dict(counts), api_requests=len(tail),
                         reserved_nanos=tail[-1][1], cost_nanos=sum(r[0] for r in tail)))
    prior["rows"].extend(rows)
    prior["ledger"].extend(log)
    return verify(prior, partial=True)


def seal(directory, *names):
    return {k: digest(directory / k) for k in names}


def inputs(directory):
    return seal(directory, "continuation.json" if (directory / "continuation.json").is_file()
                else "protocol.json", "charges.jsonl", "trials.jsonl")


def previous(directory, label, depth=0):
    receipt = load(directory / "continuation.json")
    original = receipt["original"]
    check(original not in ("", ".", "..") and Path(original).name == original, "sibling directory")
    path = directory.parent / original
    check(not path.is_symlink() and receipt["sha256"] == inputs(path), "original receipts changed")
    batch = partial(path, label, depth + 1)
    check(receipt["next"] == len(batch["rows"]) + 1, "resume only unstarted cells")
    return batch


def resume_record(directory, label):
    batch = previous(directory, label)
    check(load(directory / "complete.json") == inputs(directory), "continuation receipts changed")
    batch["segments"] = [*batch.get("segments", []), len(batch["rows"])]
    batch["ledger"].extend(load(directory / "charges.jsonl"))
    batch["rows"].extend(load(directory / "trials.jsonl"))
    return verify(batch)


async def run(source, wheel, out, accept, keep):
    key = os.environ.pop("OPENAI_API_KEY", None)
    batch = partial(source, "audit")
    meta = batch["meta"]
    stats = metrics(batch["rows"])
    charged = stats["cost_nanos"] + stats["pending_nanos"]
    start = len(batch["rows"])
    print(json.dumps(dict(stats, next=start+1, remaining=len(meta["schedule"]) - start)), flush=True)
    if accept is None:
        return
    check(key and key.isascii() and key.isprintable() and " " not in key, "API key required")
    check(out.parent.resolve() == source.parent.resolve() and not source.is_symlink(), "sibling output required")
    check(accept == charged, "acknowledge known cost plus all pending charges in nanos")
    current = identity(wheel)
    check(all(v == meta[k] for k, v in current.items()), "same frozen inputs required")
    remaining = Decimal(meta["budget_usd"]) - Decimal(charged) / 10**9
    check(remaining >= Decimal(meta["pending_per_request_nanos"]) / 10**9, "insufficient budget")
    out.mkdir(exist_ok=False, mode=0o700)
    seal_before = inputs(source)
    (out / "continuation.json").write_text(json.dumps(dict(original=source.name, next=start+1, sha256=seal_before)))
    meter = Meter(remaining, out / "charges.jsonl")
    with (out / "trials.jsonl").open("x", encoding="utf-8") as fp:
        for i, cell in enumerate(meta["schedule"][start:], start+1):
            row, answer = await trial(cell, runner="api", meter=meter, key=key)
            print(json.dumps(row, allow_nan=False), file=fp, flush=True)
            retain(out, i, row, answer, keep)
            print(i, *cell, row["stop"], row["passed"], flush=True)
            check(meter.unsettled < 2*meter.reserve_nanos, "stop after two more unpriced calls")
    check(identity(wheel) == current and seal_before == seal(source, *seal_before), "inputs changed")
    (out / "complete.json").write_text(json.dumps(seal(out, "continuation.json", "trials.jsonl", "charges.jsonl")))
    print(json.dumps(metrics(resume_record(out, "combined")["rows"])))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--wheel", type=Path, required=True)
    parser.add_argument("--accept-nanos", type=int, help="Omit to inspect only. Includes unsettled reservations.")
    parser.add_argument("--keep", choices=("none", "selected", "all"), default="none")
    args = parser.parse_args()
    asyncio.run(run(args.batch, args.wheel, args.output, args.accept_nanos, args.keep))


if __name__ == "__main__":
    main()
