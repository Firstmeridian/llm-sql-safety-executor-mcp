"""Test the three local deployment paths with a uv-managed Python. No Host is modified."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import platform
import shlex
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic
import tomllib


ROOT = Path(__file__).resolve().parents[2]
PACKAGE = "llm-sql-safety-executor-mcp"
BIN = "Scripts" if os.name == "nt" else "bin"
EXE = ".exe" if os.name == "nt" else ""
MANAGED = "3.12.14"


def main(root: Path) -> None:
    if sys.flags.optimize or platform.python_version() != MANAGED:
        raise RuntimeError(f"Run with unoptimized, uv-managed Python {MANAGED}")
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["name"] == PACKAGE
    env = {k: v for k, v in os.environ.items() if k not in {
        "VIRTUAL_ENV", "PYTHONPATH", "PYTHONHOME", "UV_PROJECT_ENVIRONMENT", "UV_PYTHON",
    }}
    tools, launchers = root / "tools", root / "commands"
    env.update(UV_TOOL_DIR=str(tools), UV_TOOL_BIN_DIR=str(launchers),
               PIP_DISABLE_PIP_VERSION_CHECK="1", UV_NO_PROGRESS="1")

    def run(*args, cwd=root, capture=False):
        return subprocess.run(
            [str(a) for a in args], check=True, cwd=cwd, env=env, timeout=300,
            stdout=subprocess.PIPE if capture else None, encoding="utf-8" if capture else None,
        ).stdout

    dist = root / "dist"
    run("uv", "build", "--python", sys.executable, "--out-dir", dist, cwd=ROOT)
    wheel, = dist.glob("*.whl")
    digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
    print(json.dumps(dict(system=platform.system(), machine=platform.machine(), wheel=digest,
                          python=platform.python_version(), sqlite=sqlite3.sqlite_version)), flush=True)

    def verify(label: str, environment: Path, commands: Path) -> None:
        started = monotonic()
        python = environment / BIN / ("python" + EXE)
        for name in ("sql-safety-executor", PACKAGE):
            assert run(commands / (name + EXE), "--version", capture=True).strip() == project["version"]
        # Use a real console launcher with redirected output and non-ASCII
        # paths. The isolated module checks below use a separate directory.
        folder = root / f"{label} 月报 📊"
        launcher = commands / ("sql-safety-executor" + EXE)
        receipt = run(launcher, "init", "demo", "--dir", folder, capture=True)
        config = folder / "server.toml"
        assert str(config.resolve()) in receipt
        fragment = run(launcher, "config", "host", "--format", "codex", "--config", config, capture=True)
        endpoint = tomllib.loads(fragment)["mcp_servers"]["sql-safety"]
        assert Path(endpoint["args"][-1]).samefile(config)
        assert Path(endpoint["command"]).parent.samefile(python.parent)
        # The next steps must also work when no launcher is on PATH.
        for line, step in ((receipt.splitlines()[2], ["doctor", "demo", "--dir", str(config.resolve().parent)]),
                           (receipt.splitlines()[4], ["config", "host", "--config", str(config.resolve()),
                                                      "--format", "codex"])):
            argv = [endpoint["command"], "-I", "-m", "sql_safety_executor", *step]
            if os.name == "nt":
                assert line == "& " + " ".join("'" + s.replace("'", "''") + "'" for s in argv)
            else:
                assert shlex.split(line) == argv
        # Use the interpreter of this installation and a fresh working directory per route.
        run(python, "-BI", ROOT / "scripts" / "verify_installed.py", "--first-use")
        print(json.dumps(dict(route=label, verified=True, seconds=round(monotonic() - started, 2))), flush=True)

    # One verified dependency set for the pip and uv tool trials, including OS-specific wheels.
    requirements, house = root / "runtime.txt", root / "wheels"
    run("uv", "export", "--locked", "--no-dev", "--no-emit-project",
        "--format", "requirements-txt", "--output-file", requirements, cwd=ROOT, capture=True)
    venv = root / "pip"
    run(sys.executable, "-I", "-m", "venv", venv)
    pip = [venv / BIN / ("python" + EXE), "-I", "-m", "pip"]
    run(*pip, "download", "--require-hashes", "--only-binary=:all:", "-r", requirements, "-d", house)
    offline = ["--no-index", "--find-links", house, wheel]
    run(*pip, "install", *offline)
    run(*pip, "check")
    verify("pip", venv, venv / BIN)

    interpreter = ["--managed-python", "--python", MANAGED]
    run("uv", "tool", "install", "--offline", *interpreter, *offline)
    verify("uv-tool", tools / PACKAGE, launchers)

    checkout = root / "checkout"
    env["UV_PROJECT_ENVIRONMENT"] = str(checkout)
    run("uv", "sync", "--locked", "--no-dev", "--no-editable", *interpreter, cwd=ROOT)
    verify("uv-sync", checkout, checkout / BIN)


if __name__ == "__main__":
    with TemporaryDirectory(prefix="first-use-") as directory:
        main(Path(directory))
