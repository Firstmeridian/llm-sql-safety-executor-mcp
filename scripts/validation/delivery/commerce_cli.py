"""Optional Codex CLI confirmation with fictional invoices. No configured connection is used."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic

from ..agent_eval import runners
from ..agent_eval.__main__ import digest, inputs
from ..verify_agent_evidence import check
from . import commerce
from .__main__ import retain


def identity(wheel):
    package = inputs(wheel)
    return {
        **package, "format": "commerce-cli-1", "runner": "codex", "requested_model": runners.MODEL,
        "effort": "low", "codex_cli": subprocess.check_output(["codex", "--version"], text=True).strip(),
        "fixture": digest(Path(commerce.__file__)), "script": digest(Path(__file__)),
    }


def exercise(root, data, engine, options, writer, answers):
    for task in commerce.problems(data):
        config = commerce.setup(root, options, task.name)
        started = monotonic()
        cwd = root / "client"
        try:
            trace = runners.codex(task, config)
        except (RuntimeError, subprocess.TimeoutExpired) as err:
            if isinstance(err, RuntimeError) and not str(err).startswith("Codex exited with status "):
                raise
            writer(dict(task=task.name, stop="client_error", passed=False), "")
            return False
        finally:
            if cwd.exists():
                cwd.rename(root / f"client-{task.name}")
        log = root / f"calls-{task.name}.jsonl"
        events = [json.loads(s) for s in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
        grade = commerce.grade(task, trace, events, engine)
        grade["elapsed_ms"] = round(1000 * (monotonic() - started))
        writer(grade, trace.final if answers else "")
    return True


def run(args):
    os.environ.pop("OPENAI_API_KEY", None)
    data = commerce.generate()
    meta = identity(args.wheel)
    schedule = {"mysql": args.mysql_basedir.resolve()} if args.mysql_basedir else {}
    schedule["sqlite"] = None
    plan = [[name, t.name] for name in schedule for t in commerce.problems(data)]
    header = dict(meta, scheduled=plan, seed=commerce.SEED,
                  data=sha256(json.dumps(data, sort_keys=True).encode()).hexdigest())
    out = args.output
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    (out / "protocol.json").write_text(json.dumps(header, indent=2) + "\n", encoding="utf-8")
    done = 0
    with (out / "trials.jsonl").open("x", encoding="utf-8") as stream:
        def write(grade, final):
            nonlocal done
            check(plan[done] == [engine, grade["task"]], "unexpected task order")
            done += 1
            row = dict(grade, engine=engine, version=version)
            print(json.dumps(row, sort_keys=True), file=stream, flush=True)
            if final:
                retain(out, done, dict(row, repeat=1, recovered=False), final, "selected")
            print(engine, version, grade["task"], grade["stop"], grade["passed"], flush=True)

        for engine, base in schedule.items():
            with TemporaryDirectory(prefix="sales-") as directory:
                root = Path(directory)
                with commerce.source(root, data, base) as (actual, version, options):
                    check(actual == engine, "unexpected engine")
                    ok = exercise(root, data, actual, options, write, args.keep_selected)
            check(not root.exists(), "temporary database still present")
            if not ok:
                break
    check(meta == identity(args.wheel), "inputs changed")
    seal = {name: digest(out / name) for name in ("protocol.json", "trials.jsonl")}
    (out / "seal.json").write_text(json.dumps(seal) + "\n", encoding="utf-8")
    if not ok:
        raise SystemExit(2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--mysql-basedir", type=Path, help="Also start a disposable MySQL server")
    parser.add_argument("--allow-codex", action="store_true", required=True, help="Spend Codex quota")
    parser.add_argument("--keep-selected", action="store_true", help="Keep bounded synthetic answers locally")
    run(parser.parse_args())


if __name__ == "__main__":
    main()
