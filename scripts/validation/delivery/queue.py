"""Run a finite, reviewed local batch of synthetic tasks. No service, retries or implicit model spend."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tomllib

from ..agent_eval.__main__ import digest
from ..agent_eval.runners import MODEL, PRICING
from ..verify_agent_evidence import check, _inputs
from .review import collect, files, metrics


@dataclass(frozen=True)
class Job:
    name: str
    suite: str
    runner: str = "control"
    rounds: int = 1
    model: str | None = None
    budget_usd: str | None = None
    keep: str = "none"

    def __post_init__(self):
        check(re.fullmatch(r"[a-z][a-z0-9-]{0,38}", self.name), "job name")
        check(self.suite in ("decision", "heldout") and self.runner in ("control", "codex", "api"),
              "suite or runner")
        check(type(self.rounds) is int and 1 <= self.rounds <= 10 and (self.runner != "control" or self.rounds == 1),
              "round count")
        check(self.keep == "none" or self.suite == "decision" and self.runner != "control"
              and self.keep in ("selected", "all"), "answer retention")
        if self.runner == "api":
            check(self.model in PRICING and (self.suite == "heldout" or self.model == MODEL), "priced model")
            check(isinstance(self.budget_usd, str) and re.fullmatch(r"[0-9]{1,2}(?:\.[0-9]{1,9})?", self.budget_usd)
                  and PRICING[self.model].reserve_nanos <= self.cap * 10**9 <= 20 * 10**9, "budget in USD")
        else:
            check(self.model is None and self.budget_usd is None, "unexpected API fields")

    @property
    def cap(self):
        return Decimal(self.budget_usd or "0")

    def command(self, wheel, directory):
        package = "delivery" if self.suite == "decision" else "agent_eval"
        args = [sys.executable, "-B", "-m", f"scripts.validation.{package}", "--runner", self.runner,
                "--wheel", str(wheel), "--output", str(directory)]
        if self.suite == "decision":
            args += ["--rounds", str(self.rounds), "--keep", self.keep]
        else:
            args += ["--heldout", "--repeats", str(self.rounds)]
            if self.model:
                args += ["--model", self.model]
        if self.budget_usd:
            args += ["--budget-usd", self.budget_usd]
        return args


def load(path):
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    check(set(data) == {"format_version", "jobs"} and type(data["format_version"]) is int
          and data["format_version"] == 1 and isinstance(data["jobs"], list)
          and 1 <= len(data["jobs"]) <= 24, "queue manifest")
    jobs = [Job(**item) for item in data["jobs"]]
    check(len({item.name for item in jobs}) == len(jobs), "duplicate job")
    return jobs


def receipt(job, directory):
    if job.suite == "decision":
        batch = collect(directory, job.name)
        check(batch["meta"]["runner"] == job.runner and batch["meta"]["rounds"] == job.rounds,
              "unexpected decision runner")
        data = metrics(batch["rows"])
        names = ["complete.json"]
    else:
        names = ["inputs.json", "trials.jsonl", "summary.json"]
        if job.runner == "api":
            names.append("charges.jsonl")
        rows = [json.loads(line) for line in (directory / names[1]).read_text(encoding="utf-8").splitlines()]
        data = dict(scheduled=len(rows), supported=sum(r["passed"] for r in rows),
                    cost_nanos=sum(r.get("cost_nanos", 0) for r in rows),
                    pending_nanos=sum(r.get("reserved_nanos", 0) for r in rows))
    return dict(name=job.name, files={n: digest(directory / n) for n in names}, **data)


def execute(path, wheel, out, *, run=False, resume=False, max_usd=Decimal(0), allow_codex=False):
    def snapshot():
        return {"plan": digest(path), "wheel": digest(wheel), "inputs": files() | _inputs(),
                "runner": digest(Path(__file__)), "review": digest(Path(__file__).with_name("review.py"))}

    fingerprint = snapshot()
    jobs = load(path)
    ceiling = sum((j.cap for j in jobs), Decimal(0))
    print(json.dumps({"jobs": [j.name for j in jobs], "sum_budget_usd": str(ceiling),
                      "wheel": fingerprint["wheel"]}), flush=True)
    if not run:
        return []
    check(max_usd.is_finite() and 0 <= ceiling <= max_usd <= 20, "explicit batch ceiling required")
    check(allow_codex or not any(j.runner == "codex" for j in jobs), "use --allow-codex to spend CLI quota")
    check(not out.is_symlink(), "queue path")
    identity = out / "queue.json"
    if not resume:
        out.mkdir(parents=True, mode=0o700, exist_ok=False)
        with identity.open("x", encoding="utf-8") as fp:
            json.dump(fingerprint, fp, sort_keys=True)
    lock = out / ".active"
    with lock.open("x", encoding="utf-8") as fp:
        fp.write(str(os.getpid()))
    records = []
    try:
        check(json.loads(identity.read_text(encoding="utf-8")) == fingerprint, "queue inputs have changed")
        for job in jobs:
            folder, seal = out / f"run-{job.name}", out / f"done-{job.name}.json"
            if folder.exists() or seal.exists():
                check(resume and not folder.is_symlink() and seal.is_file() and not seal.is_symlink(),
                      f"{job.name} is unfinished. Inspect the ledger before planning a new batch")
                result = receipt(job, folder)
                check(result == json.loads(seal.read_text(encoding="utf-8")), "completed job changed")
            else:
                check(fingerprint == snapshot(), "changed input before launch")
                env = os.environ.copy()
                if job.runner != "api":
                    env.pop("OPENAI_API_KEY", None)
                try:
                    subprocess.run(job.command(wheel, folder), check=True, env=env)
                except subprocess.CalledProcessError as failure:
                    # The held-out runner returns 2 after writing a complete summary
                    # with unmeasured trials. Retain its ledger and block further spend.
                    if not (job.suite == "heldout" and job.runner == "api" and failure.returncode == 2
                            and (folder / "summary.json").is_file() and
                            json.loads((folder / "summary.json").read_text(encoding="utf-8"))["unmeasured"]):
                        raise
                result = receipt(job, folder)
                check(fingerprint == snapshot(), "changed input during job")
                with seal.open("x", encoding="utf-8") as fp:
                    json.dump(result, fp, sort_keys=True)
            records.append(result)
            print(json.dumps(result), flush=True)
            check(not result["pending_nanos"], "usage pending. Inspect the batch before continuing")
        check(fingerprint == snapshot(), "changed input during batch")
    finally:
        lock.unlink(missing_ok=True)
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--wheel", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--run", action="store_true", help="Default only shows jobs, budget and wheel")
    parser.add_argument("--allow-codex", action="store_true", help="Allow an explicit Codex CLI job")
    parser.add_argument("--max-usd", type=Decimal, default=Decimal(0), help="Sum of all per-job budgets")
    parser.add_argument("--resume", action="store_true", help="Only continue after sealed jobs")
    args = parser.parse_args()
    execute(args.plan, args.wheel, args.output, run=args.run, resume=args.resume, max_usd=args.max_usd,
            allow_codex=args.allow_codex)


if __name__ == "__main__":
    main()
