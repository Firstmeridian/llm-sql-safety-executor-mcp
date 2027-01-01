"""Use an installed, unmodified demo to exercise the public stdio path."""
from __future__ import annotations

import asyncio
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import re
import socket
import sys

from ..config import ConfigError
from ..database.errors import MINIMUM_SQLITE_VERSION, SQLITE_RUNTIME_UNSUPPORTED
from .setup import DEMO_SKILL, MINIMUM_SQLITE, MONTHLY, ORDERS, SQLiteRuntimeError, demo_files, require_sqlite

_VERSION = r"[0-9]{1,3}(?:\.[0-9]{1,4}){2,3}"


def _check_runtime_failure(tool: str, body: dict) -> None:
    """Keep the typed failure even if a future server changes its message."""
    if (body.get("success") is not False or body.get("error_code") != SQLITE_RUNTIME_UNSUPPORTED
            or body.get("connection_id") != "demo" or body.get("db_type") != "sqlite"):
        return
    # This receipt only exposes versions inside the fixed DatabaseQueryError
    # message. Never forward arbitrary text or classify failures by wording.
    message = body.get("error")
    match = re.fullmatch(
        rf"SQLite runtime ({_VERSION}) is unsupported\. "
        rf"SQLite {re.escape(MINIMUM_SQLITE)} or newer is required\.",
        message if isinstance(message, str) else "",
    )
    version = match[1] if match and tuple(map(int, match[1].split("."))) < MINIMUM_SQLITE_VERSION else None
    raise SQLiteRuntimeError(tool, temporary=True, version=version)


def _check_files(root: Path) -> None:
    require_sqlite()
    expected = demo_files()
    try:
        folder = root / "skills"
        skill = root / DEMO_SKILL
        if (folder.is_symlink() or skill.is_symlink()
                or set(folder.iterdir()) != {skill}
                or {f.name for f in skill.iterdir()} != {"skill_def.md", "query.sql"}):
            raise ValueError
        for name, text in expected.items():
            if name == "README.md":
                continue
            target = root / name
            if target.is_symlink() or not target.is_file() or target.stat().st_size > 16384:
                raise ValueError
            actual = target.read_text(encoding="utf-8")
            if actual != text:
                # Existing alpha demos keep their wording, SQL and deployment.
                if (name != f"{DEMO_SKILL}/skill_def.md" or sha256(actual.encode()).hexdigest()
                        != "909ebd06d5858469b64b57d7927aa303a426b1e369ec0d36cc21a43764a751e1"):
                    raise ValueError
        db = root / "demo.db"
        if db.is_symlink() or not db.is_file():
            raise ValueError
    except (OSError, ValueError):
        raise ConfigError.at(root, "demo", "demo_changed") from None


def _check_signalling(root: Path) -> None:
    """Detect a denied Unix wakeup before the stdio client waits on a timeout."""
    if sys.platform == "win32":
        return
    try:
        left, right = socket.socketpair()
        with left, right:
            # The default Unix event loop uses a socket pair for cross-thread
            # notifications. Some environments permit creation but deny sends.
            left.send(b".")
    except PermissionError:
        raise ConfigError.at(root, "stdio", "local_signalling_restricted") from None
    except OSError:
        # Do not infer a permission restriction from a transient probe failure.
        pass


def verify_demo(directory: Path) -> dict:
    root = directory.resolve()
    _check_files(root)
    _check_signalling(root)
    try:
        with asyncio.Runner() as runner:
            return runner.run(_report(root))
    except ConfigError:
        raise
    except Exception:
        raise ConfigError.at(root, "stdio", "demo_session_failed") from None


async def _report(root: Path) -> dict:
    import sqlite3

    from ..mcp.bootstrap import prepare_framework
    prepare_framework()
    from fastmcp import Client
    from fastmcp.client.transports import StdioTransport

    def require(condition: bool, field: str) -> None:
        if not condition:
            raise ConfigError.at(root, field, "demo_check_failed")

    transport = StdioTransport(
        command=sys.executable,
        args=["-I", "-m", "sql_safety_executor", "serve", "--config", str(root / "server.toml")],
        cwd=str(root),
    )
    async with Client(transport, init_timeout=60, timeout=60) as client:
        tools = {tool.name for tool in await client.list_tools()}
        require(not tools.intersection({"reload_skills", "execute_mutation_skill", "request_mutation_approval"}),
                "tools")

        async def call(tool: str, **params) -> dict:
            response = await client.call_tool(tool, {"connection_id": "demo", **params}, raise_on_error=False)
            body = response.structured_content or {}
            require(not response.is_error and isinstance(body, dict), tool)
            _check_runtime_failure(tool, body)
            require(body.get("connection_id") == "demo" and body.get("success") is True, tool)
            return body

        listing = await call("list_skills")
        require([s["name"] for s in listing["skills"]] == [MONTHLY], "list_skills")
        count = await call("query", sql="SELECT sqlite_version() AS runtime, COUNT(*) AS n FROM orders")
        rows = count.get("data")
        require(isinstance(rows, list) and len(rows) == 1 and isinstance(rows[0], dict)
                and count.get("truncated") is False, "query")
        runtime = count["data"][0].get("runtime")
        require(isinstance(runtime, str) and re.fullmatch(_VERSION, runtime) is not None
                and tuple(map(int, runtime.split("."))) >= MINIMUM_SQLITE_VERSION
                and rows == [{"n": len(ORDERS), "runtime": runtime}], "query")
        expected = [{"date": date[:10], "order_count": 1, "revenue": amount, "avg_order_value": amount}
                    for _, date, amount in ORDERS]
        reports = {}
        for month, rows in ((1, expected), (2, [])):
            result = await call("execute_query_skill", skill_name=MONTHLY, params={"year": 2026, "month": month})
            require(result.get("skill_name") == MONTHLY and result["truncated"] is False
                    and result["row_count"] == result["total_rows"] == len(rows)
                    and result["data"] == rows, f"month_{month}")
            reports[month] = result["data"]
    january = reports[1]
    return {"connection": "demo", "skill": MONTHLY, "orders": count["data"][0]["n"],
            "january": january, "january_revenue": str(sum(Decimal(str(r["revenue"])) for r in january)),
            "february": reports[2], "transport": "stdio", "running_host": "unverified",
            "cli_sqlite": sqlite3.sqlite_version, "temporary_mcp_sqlite": runtime, "minimum": MINIMUM_SQLITE}
