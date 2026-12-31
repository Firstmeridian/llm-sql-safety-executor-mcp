"""Check the synthetic routing cases with isolated ephemeral Codex clients."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import tempfile
from time import monotonic

from . import agent_routing as routing
from .agent_eval import runners


def run_case(name):
    with tempfile.TemporaryDirectory(prefix="report-client-") as tmp:
        root = Path(tmp)
        config = routing.fixture(root, name)
        before = routing.digest(root / "demo.db")
        start = monotonic()
        trace = runners.codex(routing.task_for(name), config)
        elapsed = round(1000 * (monotonic() - start))
        if before != routing.digest(root / "demo.db"):
            raise ValueError("Temporary database changed")
        path = root / "calls.jsonl"
        events = [json.loads(line) for line in path.read_text().splitlines()] if path.is_file() else []
        result = routing.evaluate(name, trace, events)
        return dict(result, task=name, model=runners.MODEL, effort="low", elapsed_ms=elapsed,
                    output=routing.safe_answer(trace.final), usage=dict(trace.usage), db_unchanged=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("cases", nargs="+", choices=list(routing.ARMS))
    args = parser.parse_args(argv)
    version = subprocess.check_output(["codex", "--version"], text=True).strip()
    meta = routing.identity(args.wheel)
    source = Path(__file__)
    meta.update(client=version, client_script=routing.digest(source), cases=args.cases)
    args.output.mkdir(mode=0o700, parents=True, exist_ok=False)
    (args.output / "protocol.json").write_text(json.dumps(meta, indent=2) + "\n")
    with (args.output / "trials.jsonl").open("x", encoding="utf-8") as out:
        for i, name in enumerate(args.cases):
            result = run_case(name)
            print(json.dumps(dict(result, trial=i+1)), file=out, flush=True)
            print(name, result["passed"], result["answer_issue"], result["tool_sequence"], flush=True)
    if meta["client_script"] != routing.digest(source) or any(
            meta[k] != v for k, v in routing.identity(args.wheel).items()):
        raise RuntimeError("Inputs changed during run")


if __name__ == "__main__":
    main()

