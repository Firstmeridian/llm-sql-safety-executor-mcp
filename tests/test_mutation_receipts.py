"""Compare one-time approval, the MCP receipt and the persisted row independently."""

import json

from fastmcp import Client
from fastmcp.exceptions import ToolError
from mcp.types import ElicitResult, InputRequiredResult
import pytest

from sql_safety_executor.core import mutations
from sql_safety_executor.core.mutation_service import MutationService
from sql_safety_executor.core.types import NullContext, OperationError
from sql_safety_executor.mcp.context import ToolContext
from tests.test_mutation_skill_reload import (
    observed,
    reload_deployment as reload_deployment,
    write_mutation,
)
from tests.test_v38_config import bundle as bundle
from tests.test_v38_mrtr import PARAMS, SKILL, mrtr_server as mrtr_server, status


@pytest.mark.parametrize("mode", ["auto", "legacy"])
@pytest.mark.parametrize("fault,stored_n,outcome,error_code", [
    ("before-commit", 7, "unknown", "commit_outcome_unknown"),
    ("after-commit", 8, "unknown", "commit_outcome_unknown"),
    ("notification", 8, "committed", "response_preparation_failed"),
    ("audit", 8, "committed", None),
    ("notification-and-audit", 8, "committed", "response_preparation_failed"),
    ("none", 8, "committed", None),
])
async def test_admitted_write_receipt_survives_faults(
    reload_deployment, monkeypatch, mode, fault, stored_n, outcome, error_code,
):
    """Losing the same acknowledgement can leave two different database states."""
    server, runtime, _, path = reload_deployment()
    request = {
        "skill_name": "change-n", "params": {"order_id": 1, "new_n": 8},
        "connection_id": "demo",
    }
    async with Client(server, mode=mode) as client:
        preview = await client.call_tool("execute_mutation_skill", request)
        token = preview.structured_content["preview_token"]
        assert preview.structured_content["preview"]["current_n"] == observed(path) == 7
        assert preview.meta["preview_token_consumed"] is False
        assert len(runtime.tokens) == 1
        confirm = {**request, "confirm": True, "preview_token": token}

        # Exercise SQLAlchemy's actual commit path, including connection cleanup.
        adapter = runtime.registry.get_adapter("demo")
        dialect = adapter._engine.dialect
        commit = dialect.do_commit
        commits = []

        def attempt_commit(connection):
            commits.append("attempted")
            if fault != "before-commit":
                commit(connection)
            if fault in ("before-commit", "after-commit"):
                raise ConnectionError("private commit diagnostic")

        monkeypatch.setattr(dialect, "do_commit", attempt_commit)
        info = ToolContext.info

        async def fail_after_write(self, message):
            if commits:
                raise RuntimeError("private notification diagnostic")
            await info(self, message)

        audit = runtime.audit.log
        entries = []

        def record_audit(**kwargs):
            entries.append(kwargs)
            if "audit" in fault:
                raise OSError("private audit diagnostic")
            return audit(**kwargs)

        monkeypatch.setattr(runtime.audit, "log", record_audit)
        # The next request should reach admission without the injected outage.
        with monkeypatch.context() as notification:
            if "notification" in fault:
                notification.setattr(ToolContext, "info", fail_after_write)
            answer = await client.call_tool("execute_mutation_skill", confirm)
        payload = answer.structured_content
        assert payload["success"] is answer.meta["success"] is (error_code is None)
        assert payload["execution_outcome"] == answer.meta["execution_outcome"] == outcome
        assert payload.get("error_code") == answer.meta.get("error_code") == error_code
        assert answer.meta["preview_token_consumed"] is True
        assert answer.meta["preview_token_validated"] is True
        assert answer.meta["preview_token_id"] == preview.meta["preview_token_id"]
        assert answer.meta["audit_logged"] is ("audit" not in fault)
        if outcome == "committed":
            assert payload["result"]["rowcount"] == answer.meta["row_count"] == 1
        else:
            assert "result" not in payload and "row_count" not in answer.meta
        assert len(runtime.tokens) == 0 and observed(path) == stored_n

        with pytest.raises(ToolError, match="already been used"):
            await client.call_tool("execute_mutation_skill", confirm)
        assert commits == ["attempted"] and observed(path) == stored_n
        assert len(entries) == 1 and entries[0]["mode"] == "execute"
        assert entries[0]["result"]["execution_outcome"] == outcome
        # The audit describes the operation, even if preparing its receipt failed.
        assert entries[0]["result"]["success"] is (outcome == "committed")
        records = runtime.audit.log_path.read_text(encoding="utf-8")
        logged = [json.loads(line) for line in records.splitlines()]
        assert [entry["mode"] for entry in logged] == (
            ["preview"] if "audit" in fault else ["preview", "execute"]
        )
        if "audit" not in fault:
            assert logged[1]["execution_outcome"] == outcome
        for value in (payload, answer.meta, preview.meta, entries, records):
            assert token not in str(value) and "private " not in str(value)


@pytest.mark.parametrize("stage", ["validation", "preview-failed", "preview", "revalidation"])
async def test_audit_exception_preserves_proposal_and_validation_state(
    reload_deployment, monkeypatch, caplog, stage,
):
    """Best-effort audit can also fail before returning a normal receipt."""
    server, runtime, _, path = reload_deployment("imperative")
    request = {
        "skill_name": "change-n", "params": {"order_id": 1, "new_n": 8},
        "connection_id": "demo",
    }
    calls = []

    def fail_log(**entry):
        calls.append(entry["mode"])
        raise OSError("private audit details")

    async with Client(server) as client:
        admitted = stage == "revalidation"
        if admitted:
            preview = await client.call_tool("execute_mutation_skill", request)
            request.update(confirm=True, preview_token=preview.structured_content["preview_token"])
        implementation = runtime.catalog.get_skills_cache()["change-n"]._mutation_class
        if stage in ("validation", "revalidation"):
            monkeypatch.setattr(implementation, "validate", lambda *_: {"valid": False})
        elif stage == "preview-failed":
            monkeypatch.setattr(implementation, "preview", lambda *_: {"error": "No preview"})
        with monkeypatch.context() as outage:
            outage.setattr(runtime.audit, "log", fail_log)
            response = await client.call_tool("execute_mutation_skill", request)
        content = response.structured_content
        assert calls == ["execute" if admitted else "preview"]
        assert f"Mutation {calls[0]} audit failed: OSError" in caplog.text
        assert "private audit details" not in caplog.text + str(response)
        assert response.meta["audit_logged"] is False
        assert response.meta["preview_token_consumed"] is admitted
        assert content["execution_outcome"] == ("unknown" if admitted else "not_executed")
        assert observed(path) == 7
        if stage == "preview":
            assert content["success"] is True and len(runtime.tokens) == 1
            request.update(confirm=True, preview_token=content["preview_token"])
            await client.call_tool("execute_mutation_skill", request)
            assert observed(path) == 8
        else:
            assert content["success"] is False and "preview_token" not in content
            assert content["error_code"] == (
                "preview_failed" if stage == "preview-failed" else "validation_failed"
            )
        assert len(runtime.tokens) == 0


async def test_mrtr_preview_audit_exception_preserves_pending_review(mrtr_server, monkeypatch):
    runtime = mrtr_server.gateway_runtime
    request = {"skill_name": SKILL, "params": PARAMS, "connection_id": "demo"}
    tool = "request_mutation_approval"
    calls = []

    def fail_log(**entry):
        calls.append(entry["mode"])
        raise OSError("private audit details")

    async with Client(mrtr_server, elicitation_handler=lambda *_: None) as client:
        with monkeypatch.context() as outage:
            outage.setattr(runtime.audit, "log", fail_log)
            first = await client.session.call_tool(tool, request, allow_input_required=True)
        assert calls == ["preview"] and isinstance(first, InputRequiredResult)
        assert status(mrtr_server) == "pending" and len(runtime.tokens) == 1
        details = json.loads(first.input_requests["approval"].params.message.split("\n", 1)[1])
        assert details["params"] == PARAMS and details["connection_id"] == "demo"
        decision = {"approval": ElicitResult(action="accept", content={"approve": True})}
        answer = await client.session.call_tool(
            tool, request, request_state=first.request_state,
            input_responses=decision, allow_input_required=True,
        )
        assert answer.structured_content["execution_outcome"] == "committed"
        assert status(mrtr_server) == "confirmed" and len(runtime.tokens) == 0
        replay = await client.session.call_tool(
            tool, request, request_state=first.request_state,
            input_responses=decision, allow_input_required=True,
        )
        assert replay.is_error and status(mrtr_server) == "confirmed"


@pytest.mark.parametrize("kind", ["managed", "imperative"])
async def test_direct_service_uses_admitted_definition_after_reload(
    reload_deployment, monkeypatch, kind,
):
    """Direct application users do not have the MCP catalog middleware."""
    _, runtime, root, path = reload_deployment(kind)
    service = MutationService(runtime)
    params = {"order_id": 1, "new_n": 8}
    ctx = NullContext()
    pending = await service.prepare("change-n", params, ctx, "demo")
    other = await service.prepare("change-n", params, ctx, "demo")
    consume = mutations._consume_mutation_preview_token
    publications = []

    def publish_after_admission(*args, **kwargs):
        binding = consume(*args, **kwargs)
        write_mutation(root, offset=10, kind=kind)
        publications.append(runtime.reload_skills("mutation"))
        return binding

    with monkeypatch.context() as publication:
        publication.setattr(mutations, "_consume_mutation_preview_token", publish_after_admission)
        result = await service.execute(
            "change-n", params, ctx, pending.structured_content["preview_token"], "demo",
        )
    assert len(publications) == 1 and publications[0]["changed"] == ["change-n"]
    assert publications[0]["invalidated_previews"] == 1 and len(runtime.tokens) == 0
    assert result.meta["preview_token_consumed"] and observed(path) == 8
    with pytest.raises(OperationError, match="preview_token"):
        await service.execute("change-n", params, ctx, other.structured_content["preview_token"], "demo")
    assert observed(path) == 8
    fresh = await service.prepare("change-n", params, ctx, "demo")
    await service.execute("change-n", params, ctx, fresh.structured_content["preview_token"], "demo")
    assert observed(path) == 18


@pytest.mark.parametrize("fault", ["notification", "serialization"])
async def test_failed_preview_receipt_discards_only_the_unreturned_token(
    reload_deployment, monkeypatch, fault,
):
    server, runtime, _, path = reload_deployment()
    tool = "execute_mutation_skill"
    request = {
        "skill_name": "change-n", "params": {"order_id": 1, "new_n": 8},
        "connection_id": "demo",
    }
    async with Client(server) as client:
        first = await client.call_tool(tool, request)
        assert len(runtime.tokens) == 1
        implementation = runtime.catalog.get_skills_cache()["change-n"]._mutation_class
        normal_preview = implementation.preview
        info = ToolContext.info

        async def lose_notification(self, message):
            if len(runtime.tokens) == 2:
                raise RuntimeError("private notification error")
            await info(self, message)

        def invalid_preview(self, params):
            return {**normal_preview(self, params), "unserializable": object()}

        with monkeypatch.context() as outage:
            if fault == "notification":
                outage.setattr(ToolContext, "info", lose_notification)
            else:
                outage.setattr(implementation, "preview", invalid_preview)
            with pytest.raises(ToolError, match="Database query failed"):
                await client.call_tool(tool, request)
        assert len(runtime.tokens) == 1 and observed(path) == 7
        confirmation = {
            **request, "confirm": True, "preview_token": first.structured_content["preview_token"],
        }
        result = await client.call_tool(tool, confirmation)
        assert result.structured_content["execution_outcome"] == "committed"
        assert len(runtime.tokens) == 0 and observed(path) == 8
