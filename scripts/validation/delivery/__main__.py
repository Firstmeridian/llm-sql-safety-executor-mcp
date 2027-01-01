"""Run a serial delivery assessment. Controls are offline. API calls require an explicit cap."""
from __future__ import annotations

import argparse
import asyncio
from decimal import Decimal
import json
import os
from pathlib import Path
import socket
import subprocess

from ..agent_eval.__main__ import digest, inputs
from ..agent_eval import runners
from ..agent_routing import Meter
from .cases import ARMS, MODES, REPORTS, SEED, schedule, task_for
from .trial import trial


def controls():
    for report in REPORTS:
        for mode in MODES:
            for arm in ARMS if mode in ("named", "choice") else ("specific",):
                yield report, mode, arm, None, 1


def identity(wheel):
    meta = inputs(wheel)
    # This experiment creates its own reports. The repository example is not used.
    meta["inputs"] = {name.replace("\\", "/"): h for name, h in meta["inputs"].items()
                      if not name.replace("\\", "/").startswith("skills/")}
    root = Path(__file__).resolve().parent
    for path in [root / name for name in ("cases.py", "trial.py", "__main__.py")] + [root.parent / "agent_routing.py"]:
        meta["inputs"][path.relative_to(root.parents[2]).as_posix()] = digest(path)
    return meta


def plan(args):
    if args.runner == "control":
        return list(controls())
    if args.runner == "codex":
        return [(name, mode, "specific", "low", n)
                for n in range(1, args.rounds + 1) for name in REPORTS for mode in MODES]
    return list(schedule(args.rounds))


def retain(directory, index, record, final, keep):
    """Local only. Synthetic fixtures only. Never capture history, tool bodies or reasoning."""
    if keep == "none" or not final:
        return
    if keep == "selected" and record["passed"] and not record["recovered"] and record["repeat"] > 1:
        return
    if len(final.encode("utf-8")) > 16_384:
        return
    path = directory / "private-answers.jsonl"
    with open(path, "a", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600)) as stream:
        print(json.dumps({"index": index, "answer": final}), file=stream)


async def run(args):
    key = os.environ.pop("OPENAI_API_KEY", None)
    if args.runner == "api":
        if not key or not key.isascii() or not key.isprintable() or " " in key:
            raise ValueError("Set OPENAI_API_KEY for paid runs")
        if (args.budget_usd is None or not args.budget_usd.is_finite()
                or not Decimal("0.35") <= args.budget_usd <= 20):
            raise ValueError("Set an explicit API budget between 0.35 and 20")
    elif args.budget_usd is not None:
        raise ValueError("Only the API runner accepts a budget")
    source = identity(args.wheel)
    planned = plan(args)
    out = args.output.resolve()
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    meta = dict(format="decision-1", **source, runner=args.runner, rounds=args.rounds, seed=SEED, schedule=planned,
                budget_usd=str(args.budget_usd) if args.runner == "api" else None,
                requested_model=runners.MODEL if args.runner != "control" else None,
                pending_per_request_nanos=runners.PRICING[runners.MODEL].reserve_nanos,
                prompts={f"{name}/{mode}": task_for(name, mode).prompt for name in REPORTS for mode in MODES})
    if args.runner == "codex":
        meta["client"] = subprocess.check_output(["codex", "--version"], text=True).strip()
    (out / "protocol.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    meter = Meter(args.budget_usd, out / "charges.jsonl") if args.runner == "api" else None
    with (out / "trials.jsonl").open("x", encoding="utf-8") as stream:
        for i, cell in enumerate(planned, 1):
            record, final = await trial(cell, runner=args.runner, meter=meter, key=key)
            print(json.dumps(record, allow_nan=False), file=stream, flush=True)
            retain(out, i, record, final, args.keep)
            print(i, *cell, record["stop"], record["passed"], record["answer_issue"],
                  f"USD incl. reservations {meter.spent / 1e9:.9f}" if meter else "", flush=True)
            if args.runner == "control" and (not record["passed"] or not record["description_seen"]):
                raise ValueError("Scripted control failed")
            if meter and meter.unsettled >= 2 * meter.reserve_nanos:
                raise RuntimeError("Two requests without usage receipts. Reconcile before another batch.")
    if source != identity(args.wheel):
        raise ValueError("Inputs changed")
    (out / "complete.json").write_text(json.dumps({p.name: digest(p) for p in sorted(out.iterdir())
                                                   if p.name in ("protocol.json", "trials.jsonl", "charges.jsonl")})
                                       + "\n", encoding="utf-8")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--wheel", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True, help="New private directory")
    p.add_argument("--runner", choices=("control", "codex", "api"), default="control")
    p.add_argument("--rounds", type=int, choices=range(1, 11), default=1)
    p.add_argument("--budget-usd", type=Decimal)
    p.add_argument("--keep", choices=("none", "selected", "all"), default="none",
                   help="Locally retain bounded final text from synthetic trials")
    args = p.parse_args()
    left, right = socket.socketpair()
    with left, right:
        left.send(b".")
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
