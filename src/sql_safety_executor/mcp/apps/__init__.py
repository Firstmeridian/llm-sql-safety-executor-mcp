"""Optional presentation adapter; query execution and authorization stay in core."""

from importlib.resources import files

from sql_safety_executor.core.results import _serialize_result

RESULT_VIEWER_URI = "ui://sql-safety-executor/results-v1.html"
CONTEXT_KEY = "sql-safety-executor/apps"
VIEWER_TOOLS = frozenset({"query", "execute_query_skill"})


def result_viewer_html() -> str:
    return files(__package__).joinpath("assets/result_viewer.html").read_text(encoding="utf-8")


def tool_app(name: str, enabled: bool):
    """Declare every audience explicitly: omission means model AND app."""
    if not enabled:
        return None
    from fastmcp.apps import AppConfig as MCPAppConfig

    return MCPAppConfig(
        resource_uri=RESULT_VIEWER_URI if name in VIEWER_TOOLS else None,
        visibility=["model", "app"] if name == "execute_query_skill" else ["model"],
    )


def result_metadata(result, enabled: bool) -> dict:
    """Project only public fields captured by this execution's Catalog snapshot.

    Presentation parameters belong to the View, not diagnostic telemetry. Never
    serialize the complete SkillMetadata or fetch a newer Catalog here.
    """
    metadata = dict(result.meta)
    context = result.query_context
    if enabled and context is not None:
        metadata[CONTEXT_KEY] = _serialize_result({
            "version": 1,
            "skill_name": context.skill_name,
            "skill_version": context.skill_version,
            "definition_signature": context.definition_signature,
            "parameter_schema": context.parameter_schema,
            "parameters": context.parameters,
            "ui": context.ui,
            "connection_id": context.connection_id,
            "db_type": context.db_type,
        })
    return metadata


def register_apps(server) -> None:
    from fastmcp.apps import AppConfig as MCPAppConfig, ResourceCSP

    html = result_viewer_html()

    @server.resource(
        RESULT_VIEWER_URI,
        name="sql_result_viewer",
        title="SQL Results",
        description="Tables, charts and reviewed Query Skill parameter forms.",
        mime_type="text/html;profile=mcp-app",
        app=MCPAppConfig(csp=ResourceCSP(), prefers_border=True),
    )
    def sql_result_viewer() -> str:
        return html
