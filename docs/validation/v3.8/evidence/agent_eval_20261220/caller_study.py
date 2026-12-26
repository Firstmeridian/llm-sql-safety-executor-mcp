"""Reproduce one block of the caller wording study with the existing evaluator.

Defaults to the offline control. Each CLI invocation runs just one block.
The original r2 tasks, strict grading and model settings stay unchanged.
"""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from scripts.validation.agent_eval import __main__ as runner

CASES = ("route-east", "route-west", "route-west-extra", "precision", "refund", "no-rows", "above-limit")
FORMAT = "格式示例：如果结果只有一行一列且值为 42，rows 应写为 [[42]]。"
RULE = "本题只有退款记为负金额，所有负金额都是退款。"
VARIANTS = ("original", "clarified")
ROUNDS = 6


def tasks(variant):
    result = {}
    for name in CASES:
        task = runner.TASKS[name]
        note = RULE if name == "refund" else FORMAT
        result[name] = replace(task, request=task.request + note) if variant == "clarified" else task
    return result


def identity(variant):
    return {
        "caller_study_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
        "variant": variant,
        "prompts": {key: sha256(task.prompt.encode()).hexdigest() for key, task in tasks(variant).items()},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", choices=VARIANTS, required=True)
    parser.add_argument("--wheel", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--runner", choices=("control", "api"), default="control")
    parser.add_argument("--budget-usd")
    args = parser.parse_args()
    fee = ["--budget-usd", args.budget_usd] if args.budget_usd else []
    block = runner.parse_args(["--runner", args.runner, "--wheel", args.wheel,
                               "--output", str(args.output), "--tasks", *CASES, *fee])
    versions = identity(args.variant)
    original = runner.TASKS
    runner.TASKS = tasks(args.variant)
    try:
        result = asyncio.run(runner.main(block))
    finally:
        runner.TASKS = original
    with (args.output / "caller.json").open("x", encoding="utf-8") as out:
        json.dump(versions, out, indent=2, sort_keys=True)
    return result


if __name__ == "__main__":
    raise SystemExit(main())
