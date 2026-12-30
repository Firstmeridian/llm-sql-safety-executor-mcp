"""Verify the installed CLI's first report from a generated client entry.

Always exercise an existing SQLite file. Optionally start an isolated MySQL
server from a trusted Linux installation. No deployed profiles or hosts.
"""
from __future__ import annotations

import argparse
import asyncio
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib

import sql_safety_executor


CREATE = "CREATE TABLE orders(placed_on VARCHAR(10) NOT NULL, cents INTEGER)"
ORDERS = [
    ("2026-12-01", 3900), ("2026-12-01", None), ("2026-12-01", 11000),
    ("2026-12-22", None), ("2026-12-31", 0), ("2027-01-01", 100),
]
QUERY = """SELECT placed_on, COUNT(*) AS orders, COUNT(cents) AS known, SUM(cents) AS subtotal
    FROM orders WHERE placed_on LIKE '{}-%' GROUP BY placed_on ORDER BY placed_on"""
PASSWORD_VAR = "REPORT_DB_PASS"


def entry(root: Path, backend: str, options: list[str], password: str | None):
    work = root / "新建 配置"
    work.mkdir()
    directory = work / "试用 setup"
    config = directory / "server.toml"
    variables = {PASSWORD_VAR: password} if password else {}
    env = {key: os.environ[key] for key in ("PATH", "LANG", "LC_ALL", "SYSTEMROOT") if key in os.environ}

    def cli(*args):
        result = subprocess.run(
            [sys.executable, "-BI", "-m", "sql_safety_executor", *args], cwd=work,
            env={**env, "HOME": str(root), **variables}, timeout=60,
            capture_output=True, encoding="utf-8",
        )
        if password and password in result.stdout + result.stderr:
            raise AssertionError("Unexpected credential in CLI output")
        assert result.returncode == 0, (backend, args[:2], result.returncode)
        return result.stdout

    init = json.loads(cli("init", backend, "--dir", directory.name, *options, "--table", "orders", "--json"))
    assert init["ok"] and init["read_only"] and init["running_host"] == "unverified"
    status = json.loads(cli("config", "check", "--config", config, "--json"))
    assert status["ok"] and status["default_connection"] == "reporting"
    target = status["connections"]["reporting"]
    assert target["backend"] == backend and target["read_tables"] == ["orders"]
    assert not target["mutation_gates_open"] and not status["skills"]["enabled"]
    assert target["verified_mysql_tls_requested"] is (backend == "mysql")
    entries = []
    for fmt, key in (("codex", "mcp_servers"), ("vscode", "servers"), ("json", "mcpServers")):
        text = cli("config", "host", "--config", config, "--format", fmt)
        launch = (tomllib.loads(text) if fmt == "codex" else json.loads(text))[key]["sql-safety"]
        assert launch["command"] == sys.executable
        assert launch["args"] == ["-I", "-m", "sql_safety_executor", "serve", "--config", str(config.resolve())]
        entries.append(launch)
    codex, vscode, generic = entries
    assert codex.get("env_vars", []) == list(variables)
    if password:
        assert vscode["env"] == {PASSWORD_VAR: "${env:REPORT_DB_PASS}"} and "env" not in generic
        if any(password in p.read_text(encoding="utf-8") for p in directory.glob("*.toml")):
            raise AssertionError("Unexpected credential in generated settings")
    return codex, variables


async def check(root: Path, backend: str, options: list[str], password: str | None = None):
    from sql_safety_executor.mcp.bootstrap import prepare_framework
    prepare_framework()
    from fastmcp import Client
    from fastmcp.client.transports import StdioTransport

    launch, variables = entry(root, backend, options, password)
    # Start from outside the configuration directory, using the emitted
    # arguments unchanged. Release the session before stopping its database.
    transport = StdioTransport(command=launch["command"], args=launch["args"],
                               cwd=str(root), env=variables, keep_alive=False)
    async with Client(transport, init_timeout=60, timeout=60) as client:
        names = {tool.name for tool in await client.list_tools()}
        assert not names.intersection({"list_skills", "reload_skills", "execute_query_skill",
                                       "execute_mutation_skill", "request_mutation_approval"})
        info = (await client.call_tool("list_connections", {})).structured_content
        assert info["connection_count"] == 1 and info["default_connection_id"] == "reporting"
        probe = await client.call_tool("check_connection", {"connection_id": "reporting", "scope": "single"})
        report = probe.structured_content
        # A successful connection and a failed cleanup can coexist. That
        # instance can no longer run diagnostics, so it is not ready.
        assert report["complete"] and report["all_connected"] and not report["cleanup_failed"]
        assert report["results"]["reporting"]["connected"] is True
        # SUM(INT) is DECIMAL on MySQL. The public receipt preserves its
        # precision as text. NULL, an actual zero and no rows are distinct.
        december = [
            dict(placed_on="2026-12-01", orders=3, known=2, subtotal="14900" if backend == "mysql" else 14900),
            dict(placed_on="2026-12-22", orders=1, known=0, subtotal=None),
            dict(placed_on="2026-12-31", orders=1, known=1, subtotal="0" if backend == "mysql" else 0),
        ]
        observed = {}
        for month, expected in (("2026-12", december), ("2026-11", [])):
            reply = await client.call_tool("query", {"connection_id": "reporting", "sql": QUERY.format(month)})
            body = reply.structured_content
            assert body["success"] and body["db_type"] == backend and body["connection_id"] == "reporting"
            assert not body["truncated"] and body["row_count"] == body["total_rows"] == len(expected)
            observed[month] = body["data"]
            assert json.dumps(observed[month], sort_keys=True) == json.dumps(expected, sort_keys=True)
        return dict(backend=backend, protocol=client.protocol_version, reports=observed)


async def mysql(root: Path, base: Path):
    import pymysql
    from .mysql_endpoint import HOST, certificates, loopback, mysql_server

    admin, reader = secrets.token_hex(24), secrets.token_hex(24)
    with mysql_server(root, base) as sock:
        with pymysql.connect(unix_socket=str(sock), user="root", autocommit=True) as db, db.cursor() as cur:
            cur.execute("ALTER USER 'root'@'localhost' IDENTIFIED BY %s", (admin,))
            cur.execute("CREATE DATABASE reports")
            cur.execute("USE reports")
            cur.execute(CREATE)
            cur.executemany("INSERT INTO orders VALUES (%s, %s)", ORDERS)
            cur.execute("CREATE USER 'reader'@'127.0.0.1' IDENTIFIED BY %s", (reader,))
            cur.execute("GRANT SELECT ON reports.orders TO 'reader'@'127.0.0.1'")
    certificates(root)
    with loopback(root, base, admin, "valid.pem") as port:
        return await check(root, "mysql", [
            "--host", HOST, "--port", str(port), "--database", "reports", "--user", "reader",
            "--password-env", PASSWORD_VAR, "--tls-ca", "../trusted.pem",
        ], reader)


async def main(base: Path | None):
    package = Path(sql_safety_executor.__file__).resolve()
    if not __debug__ or "site-packages" not in package.parts or not package.is_relative_to(Path(sys.prefix).resolve()):
        raise RuntimeError("Use an installed wheel and enable assertions")
    with TemporaryDirectory(prefix="first-sqlite-") as folder:
        root = Path(folder)
        path = root / "日 报.db"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(CREATE)
            db.executemany("INSERT INTO orders VALUES (?, ?)", ORDERS)
        before = sha256(path.read_bytes()).digest()
        results = [await check(root, "sqlite", ["--database", "../日 报.db"])]
        assert sha256(path.read_bytes()).digest() == before
    assert not root.exists()
    if base:
        with TemporaryDirectory(dir="/tmp", prefix="first-mysql-") as folder:
            root = Path(folder)
            results.append(await mysql(root, base.resolve(strict=True)))
        assert not root.exists()
    print(json.dumps(dict(checks=results, cleaned_up=True)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mysql-basedir", type=Path, help="Trusted Linux MySQL 8 directory containing sbin/mysqld")
    asyncio.run(main(parser.parse_args().mysql_basedir))
