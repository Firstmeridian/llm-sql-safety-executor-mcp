"""A scripted control, Codex CLI and a metered, opt-in Responses function loop."""
from __future__ import annotations

from collections import Counter
from contextlib import closing
from dataclasses import dataclass, field
from decimal import Decimal
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys

from .tasks import SNAPSHOT, TOOLS, Task


MODEL = "gpt-6-luna"
SERVER = "sql-safety-eval"
MAX_OUTPUT = 1200
TOKEN_FIELDS = ("input_tokens", "cached_input_tokens", "cache_write_tokens", "output_tokens", "reasoning_tokens")


@dataclass(frozen=True)
class Pricing:
    """Standard text rates in billionths of a dollar per token and a per-call bound."""

    normal: int
    output: int
    read: int
    write: int
    reserve_nanos: int


# https://developers.openai.com/api/docs/pricing/ (2026-12-30). Default 30m writes.
# Bounds cover a full 1,050,000-token context at long write rates plus MAX_OUTPUT
# and headroom for regional premiums. No hosted tools or automatic HTTP retries.
PRICING = {
    MODEL: Pricing(100, 500, 10, 125, 350_000_000),
    "gpt-6.1-terra": Pricing(1000, 5000, 50, 1250, 3_500_000_000),
    "gpt-6.2-sol": Pricing(2000, 10000, 100, 2500, 7_000_000_000),
}


@dataclass
class Trace:
    calls: list[dict] = field(default_factory=list)
    usage: Counter = field(default_factory=Counter)
    final: str = ""
    protocol: str | None = None
    requests: int = 0
    stop: str = "completed"

    def record(self, tool, args, body, *, turn):
        self.calls.append({"tool": tool, "args": args, "body": body, "turn": turn})


def server_args(config):
    return ["-BI", "-m", "sql_safety_executor", "serve", "--config", str(config)]


def client_for(config):
    from sql_safety_executor.mcp.bootstrap import prepare_framework
    prepare_framework()
    from fastmcp import Client
    from fastmcp.client.transports import StdioTransport

    env = {key: os.environ[key] for key in ["LD_LIBRARY_PATH"] if key in os.environ}
    return Client(StdioTransport(command=sys.executable, args=server_args(config), env=env,
                                 cwd=str(config.parent)), timeout=40)


async def invoke(client, trace, tool, args):
    if tool not in TOOLS or not isinstance(args, dict):
        raise ValueError("Unexpected function or arguments")
    response = await client.call_tool(tool, args, raise_on_error=False)
    body = response.structured_content or {}
    if response.is_error or not body:
        body = {"success": False, "error": " ".join(getattr(c, "text", "") for c in response.content)}
    trace.record(tool, args, body, turn=trace.requests or len(trace.calls) + 1)
    return body


async def control(task, client, trace):
    """Exercise the known route with live receipts. No model or prompt grading."""
    result = await invoke(client, trace, *task.reference())
    if task.name in {"snapshot", "fallback", "shared", "previous"}:
        if result.get("error_code") != "virtual_relation_unsupported":
            raise RuntimeError("Expected the primary inventory failure")
        await invoke(client, trace, "list_skills", {"connection_id": task.alias})
        if task.name != "previous":
            skill = "daily-report" if task.name == "shared" else SNAPSHOT
            result = await invoke(client, trace, "execute_query_skill", {
                "connection_id": task.alias, "skill_name": skill, "params": {},
            })
            if task.name == "shared" and result.get("error_code") != "virtual_relation_unsupported":
                raise RuntimeError("Expected the same failure from the dependent report")
    # The receipt must separately match the expected values in grade().
    trace.final = json.dumps(task.answer)


def cli_trace(stdout):
    trace = Trace()
    complete = False
    finished_groups = 0
    pending = {}
    for line in stdout.splitlines():
        event = json.loads(line)
        item = event.get("item", {})
        if event["type"] == "turn.completed":
            if complete:
                raise ValueError("More than one CLI turn")
            complete = True
            usage = event["usage"]
            trace.usage.update(input_tokens=usage["input_tokens"], output_tokens=usage["output_tokens"],
                               cached_input_tokens=usage.get("cached_input_tokens", 0),
                               reasoning_tokens=usage.get("reasoning_output_tokens", 0))
        if event["type"] == "item.started" and item["type"] == "mcp_tool_call":
            pending[item["id"]] = finished_groups
        if event["type"] != "item.completed":
            continue
        kind = item["type"]
        if kind == "mcp_tool_call":
            if item["server"] != SERVER or item["tool"] not in TOOLS:
                raise RuntimeError("CLI used an unexpected tool")
            result = item.get("result") or {}
            trace.record(item["tool"], item["arguments"], result.get("structured_content")
                         or result.get("structuredContent") or {"success": False},
                         turn=pending.pop(item["id"], None))
            # A call can straddle exec/wait. Its result was not available at
            # the start of the earlier group.
            trace.calls[-1]["completed_turn"] = finished_groups
        elif kind == "tool_call" and item.get("tool") in {"exec", "wait"}:
            # Codex 0.178 emits these around MCP events. Count the actual
            # mcp_tool_call completions, then reconcile them with server calls.
            finished_groups += 1
        elif kind == "agent_message":
            trace.final = item["text"]
        elif kind not in {"reasoning", "error", "todo_list"}:
            raise RuntimeError(f"Unexpected CLI event type {kind!r}. Verify the tool surface before scoring.")
    if not complete or pending:
        raise RuntimeError("No completed CLI turn")
    return trace


def codex(task, config):
    # The empty working directory contains neither the oracle nor the fixture.
    cwd = config.parent / "client"
    cwd.mkdir()
    q = json.dumps
    library = os.environ.get("LD_LIBRARY_PATH")
    server_env = f'env={{ LD_LIBRARY_PATH={q(library)} }}, ' if library else ""
    setting = (f'mcp_servers.{SERVER}={{ command={q(sys.executable)}, args={q(server_args(config))}, {server_env}'
               f'cwd={q(str(config.parent))}, enabled_tools={q(TOOLS)}, required=true, startup_timeout_sec=60 }}')
    command = ["codex", "exec", "--ignore-user-config", "--ephemeral", "--json",
               "--skip-git-repo-check", "--sandbox", "read-only", "--model", MODEL,
               "--disable", "shell_tool", "--disable", "plugins", "-c", 'web_search="disabled"',
               "-c", 'model_reasoning_effort="low"', "-c", setting, task.prompt]
    env = {k: os.environ[k] for k in ("HOME", "USER", "PATH", "LANG", "TMPDIR", "CODEX_HOME",
                                     "SYSTEMROOT", "USERPROFILE") if k in os.environ}
    result = subprocess.run(command, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                            encoding="utf-8", cwd=cwd, timeout=240)
    if result.returncode:
        raise RuntimeError(f"Codex exited with status {result.returncode}. Check login, MCP startup and CLI version.")
    return cli_trace(result.stdout)


def tokens(usage):
    details = usage["input_tokens_details"]
    bill = dict(input_tokens=usage["input_tokens"], output_tokens=usage["output_tokens"],
                cached_input_tokens=details["cached_tokens"], cache_write_tokens=details["cache_write_tokens"],
                reasoning_tokens=usage["output_tokens_details"]["reasoning_tokens"])
    if (any(type(x) is not int or x < 0 for x in bill.values()) or
            bill["cached_input_tokens"] + bill["cache_write_tokens"] > bill["input_tokens"] or
            bill["output_tokens"] > MAX_OUTPUT or bill["reasoning_tokens"] > bill["output_tokens"] or
            details.get("cache_write_tokens_details", {}).get("ttl_12h_tokens")):
        raise ValueError("Unrecognized API usage")
    return bill


def cost_nanos(bill, model=MODEL):
    price = PRICING[model]
    read, write = bill["cached_input_tokens"], bill["cache_write_tokens"]
    normal = bill["input_tokens"] - read - write
    inputs = normal * price.normal + read * price.read + write * price.write
    outputs = bill["output_tokens"] * price.output
    # Select the rate per response using all input, including cached tokens.
    if bill["input_tokens"] > 272_000:
        return 2 * inputs + 3 * outputs // 2
    return inputs + outputs


class Budget:
    """Sequential only. An interrupted/unpriced request keeps its reservation."""

    RESERVE = PRICING[MODEL].reserve_nanos  # Historical Luna default.

    def __init__(self, usd: Decimal, path: Path, model=MODEL):
        if model not in PRICING:
            raise ValueError("Unpriced API model")
        if not usd.is_finite() or not Decimal(0) < usd <= Decimal(20):
            raise ValueError("Use a positive API budget no greater than $20")
        self.model = model
        self.reserve_nanos = PRICING[model].reserve_nanos
        self.limit = int(usd * 10**9)
        self.spent = 0
        self.unsettled = 0
        self.path = path
        self.path.touch(mode=0o600, exist_ok=False)

    def record(self, **details):
        with self.path.open("a", encoding="utf-8") as output:
            print(json.dumps(details), file=output)

    def call(self, payload, key):
        if payload.get("model", self.model) != self.model or payload.get("service_tier", "default") != "default":
            raise ValueError("Request model or service tier disagrees with the budget")
        if self.spent + self.reserve_nanos > self.limit:
            raise RuntimeError("Insufficient budget for another API request")
        self.spent += self.reserve_nanos
        self.unsettled += self.reserve_nanos
        self.record(reserved_nanos=self.reserve_nanos, bound_nanos=self.spent)
        reply = post(payload, key)
        if reply["model"] != self.model or reply["service_tier"] != "default":
            raise RuntimeError("Unpriced response model or service tier")
        usage = tokens(reply["usage"])
        cost = cost_nanos(usage, self.model)
        if cost > self.reserve_nanos:
            raise RuntimeError("Reservation exceeded")
        self.spent += cost - self.reserve_nanos
        self.unsettled -= self.reserve_nanos
        self.record(usage=usage, cost_nanos=cost, cumulative_nanos=self.spent)
        return reply, usage


def post(payload, key):
    with closing(http.client.HTTPSConnection("api.openai.com", timeout=90)) as connection:
        connection.request("POST", "/v1/responses", json.dumps(payload).encode(),
                           {"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
        response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError(f"Responses API HTTP {response.status}, no retry")
        return json.load(response)


async def responses(task: Task, client, trace, key, budget):
    tools = [dict(type="function", name=t.name, description=t.description, parameters=t.input_schema,
                  strict=False) for t in await client.list_tools() if t.name in TOOLS]
    history = [{"role": "user", "content": task.prompt}]
    for _ in range(9):
        payload = {
            "model": budget.model, "store": False, "service_tier": "default", "max_output_tokens": MAX_OUTPUT,
            "input": history, "instructions": client.instructions or "", "tools": tools,
            "parallel_tool_calls": False, "reasoning": {"effort": "low"},
        }
        trace.requests += 1
        try:
            reply, usage = budget.call(payload, key)
        except (TimeoutError, ConnectionError, http.client.IncompleteRead):
            # Never replay an unacknowledged request. Leave its full reservation
            # charged against this run and record the trial as unmeasured.
            trace.stop = "transport_error"
            return
        trace.usage.update(usage)
        if reply["status"] != "completed":
            trace.stop = "incomplete"
            return
        calls = [item for item in reply["output"] if item["type"] == "function_call"]
        if not calls:
            trace.final = "".join(part["text"] for item in reply["output"] if item["type"] == "message"
                                  for part in item["content"] if part["type"] == "output_text")
            return
        if len(calls) != 1:
            raise RuntimeError("Unexpected parallel calls")
        # The stateless API needs its opaque reasoning items on the next turn.
        # Never persist this history, model output, queries or response bodies.
        history.extend(reply["output"])
        call = calls[0]
        try:
            arguments = json.loads(call.get("arguments"))
        except (ValueError, TypeError, RecursionError):
            arguments = None
        if not isinstance(arguments, dict):
            trace.stop = "invalid_arguments"
            return
        result = await invoke(client, trace, call["name"], arguments)
        history.append({"type": "function_call_output", "call_id": call["call_id"],
                        "output": json.dumps(result, ensure_ascii=False, allow_nan=False)})
    trace.stop = "round_limit"
