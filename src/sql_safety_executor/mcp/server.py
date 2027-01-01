"""FastMCP composition root; application services remain protocol-independent."""

from __future__ import annotations
from sql_safety_executor import __version__

from .contracts import TOOL_DEFINITIONS
from .context import ToolContext
from .bootstrap import prepare_framework

prepare_framework()

import inspect
from contextlib import asynccontextmanager
from typing import Annotated, Literal, get_type_hints

from fastmcp import Context, FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.tools import ToolResult
from fastmcp.server.middleware import Middleware
from mcp.server.request_state import RequestStateSecurity
from mcp.types import ToolAnnotations
from pydantic import Field

from sql_safety_executor.config import AppConfig
from sql_safety_executor.core import diagnostics, mutations, queries, schema
from sql_safety_executor.core.runtime import GatewayRuntime
from sql_safety_executor.core.types import OperationError
from sql_safety_executor.database.diagnostics import ConnectionReport
from sql_safety_executor.prompts import render
from sql_safety_executor.skills import tools as skill_tools
from sql_safety_executor.skills.reload import reload_skills
from .apps import register_apps, result_metadata, tool_app


class _CatalogSnapshotMiddleware(Middleware):
    def __init__(self, runtime):
        self.runtime = runtime

    async def on_call_tool(self, context, call_next):
        with self.runtime.catalog_snapshot():
            return await call_next(context)


def _handler(function, runtime):
    async def handler(**kwargs):
        try:
            kwargs["ctx"] = ToolContext(kwargs["ctx"])
            result = await function(runtime, **kwargs)
            return ToolResult(
                structured_content=result.structured_content,
                meta=result_metadata(result, runtime.config.server.apps.enabled),
            )
        except OperationError as exc:
            raise ToolError(str(exc)) from None

    hints = get_type_hints(function, include_extras=True)
    params = []
    for name, param in inspect.signature(function).parameters.items():
        if name == "runtime":
            continue
        annotation = Context if name == "ctx" else hints.get(name, param.annotation)
        default = param.default
        if function.__name__ == "list_skills" and name == "detail_level":
            default = runtime.config.skills.discovery.default_detail
        if function.__name__ == "list_skills" and name == "available_only":
            default = runtime.config.skills.discovery.available_only
        if function is reload_skills and name == "skill_type":
            skills = runtime.config.skills
            # Keep the legacy schema when the publication table is omitted.
            if skills.publication is not None:
                if not skills.publication_enabled("query"):
                    # Omitting the argument must never trigger a Python import.
                    annotation = Annotated[
                        Literal["mutation"],
                        Field(description="Publish trusted Mutation code and invalidate affected previews."),
                    ]
                    default = inspect.Parameter.empty
                elif not skills.publication_enabled("mutation"):
                    annotation = Annotated[
                        Literal["query"],
                        Field(description="Publish Query changes and preserve Mutation code and previews."),
                    ]
        if name == "sql":
            maximum = runtime.config.server.limits.sql_chars
            annotation = Annotated[
                str,
                Field(
                    min_length=1,
                    max_length=maximum or None,
                    description="Read-only SQL query (SELECT, DESCRIBE or non-ANALYZE EXPLAIN).",
                ),
            ]
        params.append(param.replace(annotation=annotation, default=default))
    handler.__name__ = function.__name__
    handler.__signature__ = inspect.Signature(params, return_annotation=ToolResult)
    handler.__annotations__ = {p.name: p.annotation for p in params}
    handler.__annotations__["return"] = ToolResult
    return handler


def create_server(config: AppConfig) -> FastMCP:
    runtime = GatewayRuntime(config)

    @asynccontextmanager
    async def lifespan(server):
        try:
            runtime.start()
            yield {"runtime": runtime}
        finally:
            runtime.close()

    try:
        server = FastMCP(
            name="sql-safety-executor",
            version=__version__,
            instructions=render.instructions(config),
            lifespan=lifespan,
            mask_error_details=True,
            strict_input_validation=True,
            tasks=False,
            cache_ttl=None,
            request_state_security=RequestStateSecurity.ephemeral(
                ttl=config.skills.mutation.preview.ttl_seconds
            ),
        )
        definitions = TOOL_DEFINITIONS
        functions = [
            diagnostics.list_connections,
            queries.query,
            diagnostics.check_connection,
            schema.list_tables,
            schema.describe_table,
            schema.get_full_schema,
        ]
        if config.server.tools.table_summary:
            functions.append(schema.get_table_summary)
        if config.server.tools.schema_enabled:
            functions.append(schema.sample)
        if config.skills.enabled:
            server.add_middleware(_CatalogSnapshotMiddleware(runtime))
            functions.extend(
                [
                    skill_tools.list_skills,
                    skill_tools.get_skill_detail,
                    skill_tools.execute_query_skill,
                ]
            )
            if (
                config.skills.publication_enabled("query")
                or config.skills.publication_enabled("mutation")
            ):
                functions.append(reload_skills)
            if config.skills.mutation.enabled:
                functions.append(mutations.execute_mutation_skill)
        for function in functions:
            spec = definitions[function.__name__]
            output_schema = spec.get("output_schema")
            if output_schema == "$ConnectionReport":
                output_schema = ConnectionReport.model_json_schema()
            annotations = ToolAnnotations.model_validate(spec["annotations"])
            server.tool(
                _handler(function, runtime),
                name=function.__name__,
                description=render.tool_description(function.__name__),
                annotations=annotations,
                output_schema=output_schema,
                timeout=runtime.tool_timeout,
                app=tool_app(function.__name__, config.server.apps.enabled),
            )
        if config.server.apps.enabled:
            register_apps(server)
        if config.skills.mutation.mrtr.enabled:
            from .mrtr import register_mrtr

            register_mrtr(server, runtime)
        if config.server.observability.telemetry.enabled:
            from sql_safety_executor.observability.telemetry import (
                ToolTelemetryMiddleware,
            )

            server.add_middleware(ToolTelemetryMiddleware(runtime))

        assistant_prompt = render.assistant(config)

        @server.prompt(name="sql_assistant")
        def sql_assistant() -> str:
            """System prompt for SQL query assistance."""
            return assistant_prompt

        setattr(server, "gateway_runtime", runtime)
        return server
    except BaseException:
        runtime.close()
        raise
