"""Paired follow-up on one December close. The default is a no-model control.

Keep this outside the frozen agent_eval package. Nothing from this exploratory
study is pooled with en-heldout-v1, even when the natural prompt is identical.
"""
from __future__ import annotations

import asyncio
from dataclasses import replace

from .agent_eval import __main__ as runner
from .agent_eval.heldout import TASKS
from .agent_eval.tasks import Task


ORDERS = ("natural-first", "registered-first")
ROUTE = "Use only the registered SQLite monthly sales report for that month."


def pair(order: str) -> dict[str, Task]:
    if order not in ORDERS:
        raise ValueError("Unknown presentation order")
    natural = replace(TASKS["close-daily"], name="daily-natural")
    registered = replace(natural, name="daily-registered", family="sales",
                         request=f"{natural.request} {ROUTE}")
    cases = [natural, registered]
    if order == "registered-first":
        cases.reverse()
    return {case.name: case for case in cases}


def main(argv=None):
    args = runner.parse_args(argv, caller_variants=ORDERS)
    # Select the held-out data generator, not the January development fixture.
    # The trial names and caller_variant keep these runs out of the main archive.
    args.heldout = True
    return asyncio.run(runner.main(args, caller_tasks=pair(args.variant)))


if __name__ == "__main__":
    raise SystemExit(main())
