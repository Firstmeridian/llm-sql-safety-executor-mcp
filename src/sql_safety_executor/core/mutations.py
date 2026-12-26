"""One-time Mutation Skill admission, execution and receipts."""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Annotated, Any, Literal

from pydantic import Field

from sql_safety_executor.core.types import (
    ConnectionContext,
    OperationError as ToolError,
    OperationContext as Context,
    OperationResult as ToolResult,
)
from sql_safety_executor.database.errors import DatabaseQueryError
from sql_safety_executor.skills.catalog import SkillMetadata, validate_name, validate_params
from sql_safety_executor.skills.mutation import (
    MutationBase,
    MutationExecutionError,
    MutationExecutionResult,
    resolve_managed_plan_values,
    run_managed_mutation,
    validate_managed_preview,
    normalize_mutation_validation,
)

from sql_safety_executor.core.constants import (
    _CONNECTION_ID_FIELD,
    _MUTATION_PREVIEW_TOKEN_FIELD,
)

from sql_safety_executor.core.proposals import (
    _TOKEN_REJECTED,
    _consume_mutation_preview_token,
    _create_mutation_preview_token,
    _execution_binding_json,
    _preview_token_digest,
    _preview_token_id,
    _register_mutation_preview_token,
)
from sql_safety_executor.core.results import (
    _context_client_id,
    _require_boolean,
    _skill_tool_result,
)
from sql_safety_executor.skills.access import (
    _ensure_skill_profile_allowed,
    _ensure_skill_schema_ready,
    _mutation_connection_policy_state,
    _related_available_skill_names,
    _resolve_skill_connection,
    _managed_plan_policy_decision,
)


logger = logging.getLogger(__name__)
_MutationMode = Literal["preview", "execute"]


def _add_related_available_skills(runtime, meta, connection, payload) -> None:
    try:
        names = _related_available_skill_names(runtime, meta, connection)
    except Exception as exc:
        # Advisory discovery must not change the validation failure outcome.
        logger.warning(
            "Related Skill availability lookup failed: %s",
            exc.__class__.__name__,
        )
        return
    if names:
        payload["related_available_skills"] = names


@dataclass(frozen=True, repr=False)
class _MutationRequest:
    """Per-call data shared by preview, execution and their receipts.

    Constructed after setup. It holds no token and confers no admission.
    """

    meta: SkillMetadata
    connection: ConnectionContext
    params: dict[str, Any]
    client_id: str | None
    start_time: float

    def audit(self, runtime, mode: _MutationMode, result: dict) -> bool:
        """A failed best-effort audit must not hide a proposal or outcome."""
        try:
            return runtime.audit.log(
                skill_name=self.meta.name,
                params=self.params,
                mode=mode,
                result=dict(result),
                client_id=self.client_id,
                connection_id=self.connection.connection_id,
                db_type=self.connection.db_type,
            )
        except Exception as audit_error:
            logger.warning("Mutation %s audit failed: %s", mode, type(audit_error).__name__)
            return False

    def receipt(
        self,
        mode: _MutationMode,
        payload: dict[str, Any],
        *,
        audit_logged: bool,
        token_id: str | None = None,
        row_count: int | None = None,
    ) -> ToolResult:
        """All execute receipts here follow successful one-time admission.

        Early setup refusals are returned separately, before admission.
        A successful preview carries only the new token's digest in metadata.
        """
        admitted = mode == "execute"
        return _skill_tool_result(
            {
                "skill_name": self.meta.name,
                "mode": mode,
                "connection_id": self.connection.connection_id,
                "db_type": self.connection.db_type,
                **payload,
            },
            self.meta,
            mode=mode,
            start_time=self.start_time,
            connection=self.connection,
            row_count=row_count,
            audit_logged=audit_logged,
            preview_token_required=admitted or token_id is not None,
            preview_token_validated=admitted,
            preview_token_consumed=admitted,
            preview_token_id=token_id,
        )


async def execute_mutation_skill(
    runtime,
    skill_name: Annotated[
        str, Field(description="Name of the mutation skill to execute")
    ],
    params: Annotated[
        dict[str, Any],
        Field(description="Parameters for the skill (must match skill_def.md schema)"),
    ],
    ctx: Context,
    confirm: Annotated[
        bool, Field(description="False=preview (default), True=execute")
    ] = False,
    preview_token: Annotated[str | None, _MUTATION_PREVIEW_TOKEN_FIELD] = None,
    connection_id: Annotated[str | None, _CONNECTION_ID_FIELD] = None,
) -> ToolResult:
    """Execute a pre-defined mutation (write) skill."""
    try:
        resolved_confirm = _require_boolean(confirm, "confirm")
    except ValueError as exc:
        await ctx.warning(f"Mutation skill parameter error: {exc}")
        raise ToolError(str(exc)) from exc

    mode = "execute" if resolved_confirm else "preview"
    await ctx.info(f"Mutation skill '{skill_name}' mode={mode}")
    start_time = time.perf_counter()

    try:
        validate_name(skill_name)

        # Direct application calls do not have the MCP snapshot middleware.
        # Bind lookup and construction to the same published definition. The
        # generation guard still checks the live catalog at issue/consumption.
        catalog = runtime.catalog
        skills = catalog.get_skills_cache()
        if skill_name not in skills:
            raise FileNotFoundError(f"Skill '{skill_name}' not found")
        meta = skills[skill_name]
        if meta.type != "mutation":
            raise TypeError(
                f"Skill '{skill_name}' is type '{meta.type}', expected 'mutation'"
            )
        # Resolve the ordinary explicit/default target, then enforce
        # connection_ids and databases before adapter construction.
        # Skill metadata only narrows scope; it never grants writes.
        connection = _resolve_skill_connection(runtime, meta, connection_id)
        _, mutation_policy_allowed, mutation_policy_reason = (
            _mutation_connection_policy_state(runtime, meta, connection)
        )
        if not mutation_policy_allowed:
            raise ToolError(
                mutation_policy_reason
                or "Mutation is not authorized by target connection policy."
            )
        validated_params = validate_params(params, meta.params)

        _ensure_skill_profile_allowed(runtime, meta)
        try:
            _ensure_skill_schema_ready(runtime, meta, connection)
        except DatabaseQueryError as error:
            await ctx.warning(f"Mutation skill setup failed: {error.error_code}")
            return _skill_tool_result(
                {
                    **error.error_payload(),
                    "skill_name": skill_name,
                    "mode": mode,
                    "connection_id": connection.connection_id,
                    "db_type": connection.db_type,
                    "execution_outcome": "not_executed",
                },
                meta,
                mode=mode,
                start_time=start_time,
                connection=connection,
                preview_token_required=resolved_confirm,
                preview_token_validated=False,
                preview_token_consumed=False,
            )

        adapter = connection.adapter
        client_id = _context_client_id(ctx)

    except (
        ValueError,
        TypeError,
        FileNotFoundError,
        AttributeError,
        ImportError,
        SyntaxError,
        ToolError,
    ) as e:
        await ctx.warning(f"Mutation skill setup error: {e}")
        if resolved_confirm and isinstance(
            e, (ValueError, TypeError, FileNotFoundError, ToolError)
        ):
            raise ToolError(f"{e}; mutation request {_TOKEN_REJECTED}") from e
        if isinstance(e, ToolError):
            raise
        raise ToolError(str(e)) from e

    request = _MutationRequest(meta, connection, validated_params, client_id, start_time)
    if resolved_confirm:
        # Consume before any request-time Skill Python, including constructors.
        # An admitted request keeps its pinned catalog even through reload.
        execution_binding = _consume_mutation_preview_token(
            runtime,
            preview_token,
            skill_name=skill_name,
            skill_version=meta.version,
            skill_generation=meta._mutation_generation,
            params=validated_params,
            connection=connection,
        )
        token_id = _preview_token_id(preview_token or "")

    try:
        # Managed confirmation uses only the cached immutable plan. Preview
        # and admitted imperative confirmation need an application instance.
        mutation = (
            catalog.load_mutation(skill_name, adapter, runtime.audit)
            if not resolved_confirm or meta._managed_mutation_plan is None
            else None
        )
    except (ValueError, TypeError, FileNotFoundError, AttributeError,
            ImportError, SyntaxError, ToolError) as e:
        # Trusted Python has run: neither normal return nor an exception
        # establishes that this request produced no external side effects.
        await ctx.warning(f"Mutation skill construction error: {e}")
        if isinstance(e, ToolError):
            raise
        raise ToolError(str(e)) from e

    if resolved_confirm:
        return await _execute_admitted(
            runtime, request, ctx, mutation, execution_binding, token_id,
        )
    try:
        if mutation is None:
            raise RuntimeError("Mutation framework did not instantiate the preview Skill.")
        return await _preview(runtime, request, ctx, mutation)
    except ToolError:
        raise
    except Exception as error:
        raise ToolError(str(adapter._handle_error(error))) from error


def _validation_failure(
    runtime,
    request: _MutationRequest,
    validation: dict,
    *,
    token_id: str | None = None,
) -> ToolResult:
    # Only imperative Skills revalidate after admission. Their trusted setup
    # and validation callbacks may already have written to the database.
    admitted = token_id is not None
    mode = "execute" if admitted else "preview"
    failure = {
        "success": False,
        "error_code": "validation_failed",
        "execution_outcome": "unknown" if admitted else "not_executed",
        "error": (
            "Validation failed for mutation after trusted Skill setup or "
            "validation ran; the write outcome is unknown."
            if admitted else "Validation failed for mutation."
        ),
    }
    audit_logged = request.audit(runtime, mode, failure)
    payload = {**failure, "validation": validation}
    _add_related_available_skills(runtime, request.meta, request.connection, payload)
    return request.receipt(mode, payload, audit_logged=audit_logged, token_id=token_id)


async def _preview(
    runtime,
    request: _MutationRequest,
    ctx: Context,
    mutation: MutationBase,
) -> ToolResult:
    meta = request.meta
    connection = request.connection
    validated_params = request.params
    skill_name = meta.name
    plan_decision = _managed_plan_policy_decision(runtime, meta, connection)
    validation = (
        normalize_mutation_validation(mutation.validate(validated_params))
        if plan_decision.allowed else {"valid": False, "errors": [plan_decision.message]}
    )
    if not validation.get("valid", False):
        errors = validation.get("errors", ["Validation failed"])
        await ctx.warning(f"Validation failed: {errors}")
        return _validation_failure(runtime, request, validation)

    preview_result = mutation.preview(validated_params)
    if not isinstance(preview_result, dict):
        raise ToolError(
            "Mutation preview returned an invalid result; no "
            "preview token was issued."
        )
    if meta._managed_mutation_plan is not None:
        validate_managed_preview(preview_result)
    if "error" in preview_result or (
        "success" in preview_result and preview_result["success"] is not True
    ):
        raw_preview_error = preview_result.get("error")
        preview_error = (
            str(raw_preview_error).strip()
            if raw_preview_error is not None
            else ""
        )
        if not preview_error:
            preview_error = "Mutation preview reported failure."
        await ctx.warning(f"Preview failed: {preview_error}")
        failure = {
            "success": False,
            "error": preview_error,
            "execution_outcome": "not_executed",
            "error_code": "preview_failed",
        }
        audit_logged = request.audit(runtime, "preview", {**failure, "preview": False})
        return request.receipt(
            "preview", {**failure, "preview": preview_result}, audit_logged=audit_logged,
        )

    execution_binding = mutation.build_execution_binding(
        validated_params,
        validation,
        preview_result,
    )
    binding_json = _execution_binding_json(execution_binding)
    if meta._managed_mutation_plan is not None:
        # A binding callback may mutate the preview. Check again,
        # then resolve the exact JSON state stored with the token.
        validate_managed_preview(preview_result)
        try:
            statement_params, _ = resolve_managed_plan_values(
                meta._managed_mutation_plan,
                params=validated_params,
                execution_binding=json.loads(binding_json),
            )
        except (KeyError, TypeError, ValueError) as error:
            raise ToolError(
                "Managed mutation plan values could not be resolved; "
                "no preview token was issued and no write was attempted."
            ) from error
        preview_result = {
            **preview_result,
            "preview_sql": meta._managed_mutation_plan.sql,
            "bound_params": statement_params,
        }

    generated_token, expires_at, request_binding_json = (
        _create_mutation_preview_token(
            runtime,
            skill_name=skill_name,
            skill_version=meta.version,
            skill_generation=meta._mutation_generation,
            params=validated_params,
            connection=connection,
        )
    )
    _register_mutation_preview_token(
        runtime,
        generated_token,
        expires_at,
        request_binding_json,
        binding_json,
    )
    try:
        audit_logged = request.audit(runtime, "preview", {
            "success": True, "preview": True, "execution_outcome": "not_executed",
        })
        await ctx.info(f"Preview completed for '{skill_name}'")
        return request.receipt(
            "preview",
            {
                "success": True,
                "execution_outcome": "not_executed",
                "preview": {
                    key: value
                    for key, value in preview_result.items()
                    if key != "requires_confirmation"
                },
                "preview_token": generated_token,
                "preview_token_expires_at": datetime.fromtimestamp(
                    expires_at, timezone.utc,
                ).isoformat(),
                "idempotent": meta.idempotent,
            },
            row_count=preview_result.get("affected_rows_estimate"),
            audit_logged=audit_logged,
            token_id=_preview_token_id(generated_token),
        )
    except BaseException:
        # No receipt left this function. Reclaim only this proposal, including
        # on cancellation. Later transport loss is outside this boundary.
        runtime.tokens.consume_if_matches(
            _preview_token_digest(generated_token), request_binding_json, now=int(time.time()),
        )
        raise


async def _execute_admitted(
    runtime,
    request: _MutationRequest,
    ctx: Context,
    mutation: MutationBase | None,
    execution_binding: dict,
    token_id: str,
) -> ToolResult:
    meta = request.meta
    connection = request.connection
    adapter = connection.adapter
    validated_params = request.params
    # Managed confirmation executes only the cached plan. Its SQL predicate
    # and expected row count enforce the previewed state atomically.
    if meta._managed_mutation_plan is None:
        if mutation is None:
            raise RuntimeError(
                "Mutation framework did not instantiate the imperative Skill."
            )
        try:
            validation = normalize_mutation_validation(mutation.validate(validated_params))
        except ToolError as validation_error:
            validation = {
                "valid": False,
                "errors": [str(validation_error)],
            }
        except Exception as validation_error:
            validation = {
                "valid": False,
                "errors": [str(adapter._handle_error(validation_error))],
            }

        if not validation.get("valid", False):
            errors = validation.get("errors", ["Validation failed"])
            try:
                await ctx.warning(f"Validation failed: {errors}")
            except Exception as notification_error:
                logger.warning(
                    "Mutation validation notification failed: %s",
                    notification_error.__class__.__name__,
                )
            return _validation_failure(runtime, request, validation, token_id=token_id)

    try:
        if meta._managed_mutation_plan is not None:
            result = run_managed_mutation(
                plan=meta._managed_mutation_plan,
                adapter=adapter,
                audit_logger=runtime.audit,
                params=validated_params,
                execution_binding=execution_binding,
                skill_name=meta.name,
                mode="execute",
                client_id=request.client_id,
                connection_id=connection.connection_id,
                db_type=connection.db_type,
                classifier=runtime.classify_managed_plan,
            )
        else:
            # Invoke the framework method directly instead of using
            # virtual dispatch through the custom Skill instance.
            if mutation is None:
                raise RuntimeError(
                    "Mutation framework did not instantiate the imperative Skill."
                )
            result = MutationBase.run_execute(
                mutation,
                validated_params,
                skill_name=meta.name,
                mode="execute",
                client_id=request.client_id,
                connection_id=connection.connection_id,
                db_type=connection.db_type,
                execution_binding=execution_binding,
            )
        # The framework runners own result validation and outcome
        # classification. Keep only a narrow protocol-boundary guard
        # for framework tampering or regressions.
        expected_success_outcome = (
            "committed" if meta._managed_mutation_plan is not None else "unknown"
        )
        if (
            not isinstance(result, MutationExecutionResult)
            or result.get("success") is not True
            or result.execution_outcome != expected_success_outcome
        ):
            raise RuntimeError(
                "Mutation framework returned an invalid execution result."
            )
    except MutationExecutionError as failure:
        return request.receipt(
            "execute",
            {
                "success": False,
                "execution_outcome": failure.execution_outcome,
                "error_code": failure.error_code,
                "error": str(failure),
                "idempotent": meta.idempotent,
            },
            audit_logged=failure.audit_logged,
            token_id=token_id,
        )
    except Exception as execution_error:
        # A framework fault after entering the runner gives no rollback proof.
        failure_payload = {
            "success": False,
            "error": str(adapter._handle_error(execution_error)),
            "execution_outcome": "unknown",
            "error_code": "execution_outcome_unknown",
        }
        audit_logged = request.audit(runtime, "execute", failure_payload)
        return request.receipt(
            "execute", {**failure_payload, "idempotent": meta.idempotent},
            audit_logged=audit_logged, token_id=token_id,
        )

    return await _completed_receipt(runtime, request, ctx, result, token_id)


async def _completed_receipt(
    runtime,
    request: _MutationRequest,
    ctx: Context,
    result: MutationExecutionResult,
    token_id: str,
) -> ToolResult:
    """Receipt or notification failures must preserve the runner's evidence."""
    outcome = result.execution_outcome
    audit_logged = result.pop("_audit_logged", None)
    if not isinstance(audit_logged, bool):
        # An explicit False already records a failed attempt. Do not retry it.
        audit_logged = request.audit(
            runtime, "execute", {**result, "execution_outcome": outcome},
        )
    payload = {
        "success": True,
        "execution_outcome": outcome,
        "result": result,
        "idempotent": request.meta.idempotent,
    }
    try:
        await ctx.info(
            f"Mutation '{request.meta.name}' handler completed: "
            f"outcome={outcome}, rowcount={result.get('rowcount')}"
        )
        return request.receipt(
            "execute", payload, audit_logged=audit_logged, token_id=token_id,
            row_count=result.get("rowcount"),
        )
    except Exception as response_error:
        logger.error(
            "Mutation response handling failed after Skill outcome %s: %s",
            outcome, response_error.__class__.__name__,
        )
        # The original result may itself be unserializable.
        rowcount = result.get("rowcount")
        if type(rowcount) is not int:
            rowcount = None
        return request.receipt(
            "execute",
            {
                **payload,
                "success": False,
                "error_code": "response_preparation_failed",
                "error": (
                    "Mutation handling completed, but response preparation "
                    "did not complete normally; the database outcome shown "
                    "in execution_outcome has not been upgraded."
                ),
                "result": {"rowcount": rowcount} if rowcount is not None else {},
            },
            row_count=rowcount,
            audit_logged=audit_logged,
            token_id=token_id,
        )
