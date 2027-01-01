"""Compare two English wordings for seven tasks without changing the fixtures or grader."""
from __future__ import annotations

import asyncio
from dataclasses import replace

from . import __main__ as runner
from .tasks import TASKS

CASES = ("route-east", "route-west", "route-west-extra", "precision", "refund", "no-rows", "above-limit")
VARIANTS = ("original", "clarified")
FORMAT = "For example, if the result is one row with a single value of 42, set rows to [[42]]."
RULE = "In this ledger, every negative amount is a refund and every refund has a negative amount."


def tasks(variant):
    group = {name: TASKS[name] for name in CASES}
    if variant == "clarified":
        for name, task in group.items():
            note = RULE if name == "refund" else FORMAT
            group[name] = replace(task, request=f"{task.request} {note}")
    return group


if __name__ == "__main__":
    args = runner.parse_args(caller_variants=VARIANTS)
    raise SystemExit(asyncio.run(runner.main(args, caller_tasks=tasks(args.variant))))
