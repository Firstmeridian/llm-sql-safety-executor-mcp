"""Local operator actions. Only the explicit maintenance serve command accepts proposals over MCP."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path


def register(commands):
    parser = commands.add_parser("maintenance", help="Manage a separate local read-only workspace")
    sub = parser.add_subparsers(dest="operation", required=True)

    def action(name, help_text):
        command = sub.add_parser(name, help=help_text)
        command.add_argument("--dir", required=True, type=Path, help="Private workspace directory")
        return command

    create = action("init", "Import one compact read-only server.toml into a new workspace")
    create.add_argument("--config", type=Path, required=True)
    action("status", "Inspect the selected revision and its available reports")
    action("serve", "Start only the maintenance MCP over stdio")
    host = action("host", "Generate an entry for a new Host process")
    host.add_argument("--format", choices=("codex", "vscode", "json"), required=True)
    host.add_argument("--role", choices=("reader", "maintainer"), required=True)
    propose = action("propose", "Validate and stage a JSON change without applying it")
    propose.add_argument("--input", type=Path, required=True)
    propose.add_argument("--expected", required=True, help="Current revision shown by status")
    for command, description in [
        ("review", "Show an exact local diff"), ("test", "Run the proposed SELECT locally on the configured data"),
        ("approve", "Approve one proposal for subsequent publication"), ("revoke", "Withdraw an unused approval"),
        ("publish", "Select one approved proposal for the next service start"),
    ]:
        cmd = action(command, description)
        cmd.add_argument("--id", required=True, help="Full proposal ID")
        if command == "approve":
            cmd.add_argument("--minutes", type=int, default=60, help="Approval lifetime in minutes (1 to 1440)")
        if command == "test":
            cmd.description = (
                "Run the draft locally. Exit 0 requires a successful, untruncated result. "
                "Check the returned values before approving."
            )
            cmd.add_argument("--params", type=Path, help="JSON object file for report parameters")
    undo = action("rollback", "Select the previous snapshot for the next start")
    undo.add_argument("--expected", required=True, help="Current revision shown by status")


def _json(path: Path):
    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError
        return dict(pairs)
    with path.open("rb") as stream:
        raw = stream.read(65537)
    if len(raw) <= 65536:
        value = json.loads(raw.decode(), object_pairs_hook=unique)
        if isinstance(value, dict):
            return value
    raise ValueError


def run(args):
    from .bundle import Change, Rejected
    from .store import Workspace

    workspace = Workspace(args.dir)
    action = args.operation
    if action == "serve":
        from .server import create_maintenance_server
        create_maintenance_server(workspace).run(transport="stdio", show_banner=False, log_level="WARNING")
        return 0
    if action == "host":
        from ..onboarding.setup import host_snippet
        variables = tuple(ref for kind, ref in workspace.active().password_refs.values() if kind == "env")
        role = args.role
        print(host_snippet(args.dir, args.format, "sql-safety-" + role, variables, role=role))
        return 0
    from ..core.types import OperationError
    result: dict
    try:
        if action == "init":
            result = workspace.create(args.config)
        elif action == "status":
            result = workspace.status()
        elif action == "propose":
            result = workspace.propose(args.expected, Change.model_validate(_json(args.input)))
        elif action == "test":
            params = _json(args.params) if args.params else {}
            result = asyncio.run(workspace.preview(args.id, params))
        elif action == "approve":
            result = workspace.approve(args.id, args.minutes)
        elif action == "rollback":
            result = workspace.rollback(args.expected)
        else:
            result = {"review": workspace.review, "revoke": workspace.revoke,
                      "publish": workspace.publish}[action](args.id)
        if action == "review":
            print("Proposal", result["id"], "based on", result["baseline"])
            # Escape terminal controls in untrusted descriptions and SQL.
            for line in result["diff"].split("\n"):
                print("".join(c if c.isprintable() else ascii(c)[1:-1] for c in line))
        else:
            print(json.dumps(result, ensure_ascii=True, allow_nan=False, indent=2))
        if action == "test":
            # Preserve the full receipt even if the query returned a structured
            # error, or ran successfully but only a prefix is available to review.
            receipt = result["result"]
            if receipt.get("success") is not True or receipt.get("truncated") is not False:
                return 2
        return 0
    except Rejected:
        raise
    except OperationError:
        raise Rejected("report_execution_failed") from None
    except (ValueError, OSError, TypeError, RecursionError):
        raise Rejected("invalid_workspace_or_document") from None
