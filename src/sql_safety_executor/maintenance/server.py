"""Opt-in local stdio process for reviewed proposals. No database, approval or process tools."""
from typing import Any

from .. import __version__
from ..mcp.bootstrap import prepare_framework
from .bundle import Change, Rejected
from .store import Workspace

prepare_framework()

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations


def _call(method, *params):
    try:
        return method(*params)
    except Rejected as err:
        raise ToolError(str(err)) from None
    except Exception:
        raise ToolError("invalid_or_unavailable_workspace_change") from None


def create_maintenance_server(workspace: Workspace) -> FastMCP:
    workspace.active()
    server = FastMCP(
        name="sql-safety-maintenance", version=__version__,
        instructions="Manage one read-only workspace. Review and approval belong to the local operator. "
                     "Never include secrets or sample business records. Published changes require a new service start.",
        mask_error_details=True, strict_input_validation=True, tasks=False, cache_ttl=None,
    )

    @server.tool(annotations=ToolAnnotations(
        read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False,
    ))
    def inspect_workspace(report_name: str | None = None) -> dict[str, Any]:
        """Omit report_name to list reports, revision, permitted relations and settings.
        Supply an existing report name to also read its definition.
        """
        return _call(workspace.status, report_name)

    @server.tool(annotations=ToolAnnotations(
        read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False,
    ))
    def propose_change(expected: str, change: Change) -> dict[str, Any]:
        """Stage bounded settings or create/replace one entire SELECT report at the inspected revision.
        Declare each named SQL parameter under params, e.g. :floor uses {"floor":{"type":"int","required":true}}.
        Explain nulls and empty results in the description. Each submission creates a new proposal.
        Return the proposal ID for independent local review. The report has not run or been approved.
        """
        return _call(workspace.propose, expected, change)

    @server.tool(annotations=ToolAnnotations(
        read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False,
    ))
    def publish_approved_change(proposal_id: str) -> dict[str, Any]:
        """Select the exact locally approved proposal for the next launch. No current Host is restarted.
        If the outcome is unclear, inspect the current revision and proposal ID before taking further action.
        """
        return _call(workspace.publish, proposal_id)

    return server
