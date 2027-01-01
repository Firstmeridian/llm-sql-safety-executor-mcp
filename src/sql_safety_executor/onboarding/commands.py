"""Small CLI front end for the same loader that the service uses."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shlex
import sys

from ..config import ConfigError, explain_config, load_config
from .inspect import SCHEMAS, plan, problems, summary
from .setup import create, host_snippet


def _json_option(parser) -> None:
    parser.add_argument("--json", action="store_true", help="Machine-readable result with format_version")


def register(commands, doctors) -> None:
    init = commands.add_parser("init", help="Create a new read-only setup. Start with init demo --dir my-demo")
    targets = init.add_subparsers(dest="backend", required=True)
    for target, description in (("demo", "Sample SQLite database and monthly sales report"),
                                ("sqlite", "Point at an existing SQLite file without opening it"),
                                ("mysql", "Use an existing MySQL database and a password variable")):
        p = targets.add_parser(target, help=description)
        p.add_argument("--dir", type=Path, required=True, help="New directory under an existing parent")
        _json_option(p)
        if target != "demo":
            p.add_argument("--single-file", action="store_true", help="Save one editable standalone server.toml")
            p.add_argument("--alias", default="reporting")
            p.add_argument("--table", action="append", required=True, help="Allowed table or view (repeatable)")
            p.add_argument("--database", type=Path if target == "sqlite" else str, required=True)
        if target == "mysql":
            p.add_argument("--host", required=True)
            p.add_argument("--port", type=int)
            p.add_argument("--user", required=True)
            p.add_argument("--password-env", required=True, metavar="NAME",
                           help="Name of an already set environment variable, never the password")
            p.add_argument("--tls-ca", type=Path, help="Verify server certificate and host against this CA")
    demo = doctors.add_parser("demo", help="Run the original demo via a temporary local MCP process")
    demo.add_argument("--dir", type=Path, required=True)
    _json_option(demo)
    admin = commands.add_parser("config", help="Check configuration or print a Host snippet (no service started)")
    actions = admin.add_subparsers(dest="action", required=True)
    for action, description in (("check", "Validate files and secret references without connecting"),
                                ("explain", "Show settings and their sources, including local paths"),
                                ("plan", "Compare two configurations on disk without applying them"),
                                ("host", "Print a ready-to-review Host entry without editing client files")):
        sub = actions.add_parser(action, help=description)
        sub.add_argument("--config", required=True, type=Path, help="Entry server.toml (candidate for plan)")
        if action in ("plan", "check"):
            _json_option(sub)
        if action == "plan":
            sub.add_argument("--baseline", type=Path, required=True, help="Previous server.toml")
        if action == "host":
            sub.add_argument("--format", choices=("codex", "vscode", "json"), required=True,
                             help="TOML, editor mcp.json, or mcpServers JSON")
            sub.add_argument("--name", default="sql-safety",
                             help="Client entry name (default: %(default)s), separate from the database alias")
            sub.add_argument("--codex-required", action="store_true",
                             help="Codex only: wait up to 90s for this server and fail startup if unavailable")
    wizard = actions.add_parser("wizard", help="Write an offline settings form. No configuration or network access.")
    wizard.add_argument("--output", required=True, type=Path, help="New HTML file")
    schema = actions.add_parser("schema", help="Print a JSON Schema for editor completion")
    schema.add_argument("file", choices=SCHEMAS)


def _run(args) -> dict | None:
    if args.command == "init":
        entry = create(args)
        next_args = (["doctor", "demo", "--dir", str(entry.parent), "--json"] if args.backend == "demo"
                     else ["config", "check", "--config", str(entry), "--json"])
        return {"config": str(entry), "backend": args.backend, "read_only": True,
                "next_args": next_args, "running_host": "unverified"}
    if args.command == "doctor":
        from .verify import verify_demo
        return verify_demo(args.dir)
    if args.action == "wizard":
        from importlib.resources import files
        source = files(__package__).joinpath("templates/wizard.html")
        try:
            with args.output.open("xb") as dest:
                dest.write(source.read_bytes())
        except FileExistsError:
            raise ConfigError.at(args.output, "output", "destination_exists") from None
        print("Open locally:", args.output.absolute())
        print("Review your TOML, then run config check --config PATH.")
        return None
    if args.action == "schema":
        print(json.dumps(SCHEMAS[args.file].model_json_schema(), indent=2))
        return None
    if args.action == "plan":
        return plan(args.baseline, args.config)
    config = load_config(args.config)
    if args.action == "host":
        variables = tuple(sorted({ref for source, ref in config.password_refs.values() if source == "env"}))
        print(host_snippet(config.path, args.format, args.name, variables,
                           codex_required=args.codex_required))
        if variables:
            print("Supply these environment variables in your Host before starting the service: "
                  + ", ".join(variables), file=sys.stderr)
    elif args.action == "explain":
        print(json.dumps(explain_config(config), ensure_ascii=False, indent=2))
    else:
        return summary(config)
    return None


def _command(*args: str, powershell: bool = os.name == "nt") -> str:
    """Keep the current venv even when its launcher is missing from PATH."""
    words = [str(Path(sys.executable).absolute()), "-I", "-m", "sql_safety_executor", *args]
    if powershell:
        return "& " + " ".join("'" + word.replace("'", "''") + "'" for word in words)
    return shlex.join(words)


def _display(args, data: dict) -> None:
    if args.command == "init":
        print("Created a read-only setup:", data["config"])
        print("Check the report" if args.backend == "demo" else "Check the configuration")
        print(_command(*data["next_args"][:-1]))  # The JSON form ends with --json.
        print("After a successful check, print a Host entry")
        print(_command("config", "host", "--config", data["config"], "--format", "codex"))
        print("Use --format vscode for VS Code or --format json for mcpServers clients.")
    elif args.command == "doctor":
        print(f"Temporary MCP verified: demo / {data['skill']} ({data['orders']} orders)")
        print(f"SQLite (minimum {data['minimum']}): CLI {data['cli_sqlite']}, temporary MCP {data['temporary_mcp_sqlite']}")
        print("Date        Orders  Revenue  Average")
        for row in data["january"]:
            print(f"{row['date']}  {row['order_count']:>6}  {row['revenue']:>7.2f}  {row['avg_order_value']:>7.2f}")
        print(f"January revenue: {data['january_revenue']}. February: 0 rows.")
        print("Your own Host has not been checked.")
    elif args.action == "check":
        print("Configuration valid. Database connectivity and Skill implementations were not checked.")
        print("Default connection:", data["default_connection"])
        for alias, info in data["connections"].items():
            print(f"{alias} ({info['backend']}): reads {info['read_mode']}, "
                  f"mutation gates {'open' if info['mutation_gates_open'] else 'closed'}")
        publish = data["skills"]["publication"]
        print(f"Skill publication ({publish['mode']}): query={publish['query']}, mutation={publish['mutation']}")
    elif args.action == "plan":
        for key in ("added", "removed", "modified", "changed_fields"):
            print(key + ":", ", ".join(data[key]) or "(none)")
        print("Restart required for configuration differences:", data["restart_for_config_changes"])
        print("Host unverified. Database data, Skill and certificate contents were not compared.")
        print("Use --json to compare read and write policies.")


def run(args: argparse.Namespace) -> int:
    as_json = getattr(args, "json", False)
    try:
        result = _run(args)
    except ConfigError as exc:
        errors = problems(exc)
        if not as_json:
            print(str(exc), file=sys.stderr)
    except Exception as exc:
        if args.command != "doctor" and not isinstance(exc, (OSError, ValueError, RuntimeError, ImportError)):
            raise
        code = "demo_check_failed" if args.command == "doctor" else "path_unavailable"
        errors = problems(ConfigError.at(Path("."), "", code))
        if not as_json:
            print(f"{code} ({type(exc).__name__})", file=sys.stderr)
    else:
        if result is not None:
            if as_json:
                print(json.dumps({"format_version": 1, "ok": True, **result}, ensure_ascii=True))
            else:
                _display(args, result)
        return 0
    if as_json:
        scope = {"running_host": "unverified"} if args.command == "doctor" else {}
        print(json.dumps({"format_version": 1, "ok": False, "errors": errors, **scope}))
    else:
        print(errors[0]["hint"], file=sys.stderr)
    return 2
