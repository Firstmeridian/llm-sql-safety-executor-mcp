"""One explicit configuration entry for service and offline administration."""

import argparse
from contextlib import closing
from io import TextIOWrapper
import json
import logging
import platform
import sys
from pathlib import Path
from . import __version__
from .config import ConfigError, load_config
from .onboarding import commands as onboarding
from .maintenance import commands as maintenance


def _check_sqlite(required: list[str], as_json: bool) -> int:
    """Inspect this Python process without loading configuration or opening a file."""
    result: dict = {
        "format_version": 1,
        "executable": sys.executable,
        "python": platform.python_version(),
        "server": __version__,
    }
    hint = ""
    try:
        import sqlite3
    except ImportError:
        hint = "Choose a Python build with sqlite3 support and run this check again."
        result["error"] = "sqlite_import_failed"
    else:
        from .database.errors import MINIMUM_SQLITE_VERSION, SQLITE_RUNTIME_UNSUPPORTED

        result.update(sqlite=sqlite3.sqlite_version, minimum=".".join(map(str, MINIMUM_SQLITE_VERSION)))
        if sqlite3.sqlite_version_info < MINIMUM_SQLITE_VERSION:
            result["error"] = SQLITE_RUNTIME_UNSUPPORTED
            hint = ("Use a separate Python runtime with SQLite " + result["minimum"] +
                    " or newer. Point the Host at that interpreter. MySQL aliases are unaffected.")
        else:
            try:
                with closing(sqlite3.connect(":memory:")) as db:
                    modules = {row[0] for row in db.execute("PRAGMA module_list")}
            except sqlite3.Error:
                result["error"] = "sqlite_probe_failed"
                hint = "This Python could not inspect an in-memory SQLite connection."
            else:
                missing = sorted({name.lower() for name in required} - modules)
                result.update(modules=sorted(modules), missing_modules=missing)
                if missing:
                    result["error"] = "sqlite_module_missing"
                    hint = "Choose a SQLite build that registers the required modules."
    ok = not hint
    if as_json:
        print(json.dumps({**result, "ok": ok, "hint": hint}, ensure_ascii=True))
    else:
        print(f"Python {result['python']} ({sys.executable}), server {__version__}")
        if "sqlite" in result:
            print(f"SQLite {result['sqlite']} (minimum {result['minimum']})")
        if "modules" in result:
            print("Registered modules:", ", ".join(result["modules"]) or "(none)")
        if result.get("missing_modules"):
            print("Missing modules:", ", ".join(result["missing_modules"]))
        print("SQLite runtime check passed." if ok else f"{result['error']}. {hint}")
    return 0 if ok else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="sql-safety-executor",
        description="Start with a synthetic monthly report. Use init demo --dir my-demo, then doctor demo --dir my-demo.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="Run one stdio service process")
    entry = serve.add_mutually_exclusive_group(required=True)
    entry.add_argument("--config", type=Path)
    entry.add_argument("--workspace", type=Path, help="Use the published read-only deployment at startup")
    maintenance.register(commands)
    doctor = commands.add_parser("doctor", help="Check the local runtime or verify your demo report")
    doctors = doctor.add_subparsers(dest="backend", required=True)
    check = doctors.add_parser("sqlite", help="Check the SQLite library loaded by this Python")
    check.add_argument("--require-module", action="append", default=[], metavar="NAME",
                       help="Also require a registered SQLite module, e.g. fts5 (repeatable)")
    check.add_argument("--json", action="store_true", help="Print a machine-readable diagnostic")
    onboarding.register(commands, doctors)
    args = parser.parse_args(argv)
    if (argv is None and args.command != "serve" and sys.stdout is sys.__stdout__
            and isinstance(sys.stdout, TextIOWrapper) and not sys.stdout.isatty()):
        # A redirected launcher can otherwise use a legacy Windows code page.
        # Leave the terminal, stdio transport and embedded callers alone.
        sys.stdout.reconfigure(encoding="utf-8")
    if args.command == "doctor" and args.backend == "sqlite":
        return _check_sqlite(args.require_module, args.json)
    try:
        if args.command == "maintenance":
            return maintenance.run(args)
        if args.command != "serve":
            return onboarding.run(args)
        if args.workspace:
            from .maintenance.store import Workspace
            config = Workspace(args.workspace).active()
        else:
            config = load_config(args.config)
        settings = config.server.observability.logging
        handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
        if settings.path:
            Path(settings.path).parent.mkdir(parents=True, exist_ok=True)
            handlers.append(logging.FileHandler(settings.path, encoding="utf-8"))
        logging.basicConfig(
            level=settings.level,
            handlers=handlers,
            format="%(asctime)s %(name)s %(levelname)s %(message)s",
        )
        from .mcp.server import create_server

        server = create_server(config)
        server.run(transport="stdio", show_banner=False, log_level=settings.level)
        return 0
    except ConfigError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        print(
            f"Service failed ({type(exc).__name__}); consult sanitized diagnostics.",
            file=sys.stderr,
        )
        return 1
