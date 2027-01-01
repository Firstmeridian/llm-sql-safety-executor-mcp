"""Check the installed wheel's backend routing and SQLite floor on 3.45.1."""

import argparse
import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import sysconfig
import tempfile
from contextlib import closing
from pathlib import Path

from fastmcp import Client

import sql_safety_executor


def fixture_config(directory: Path, live_mysql: bool, *, mixed: bool) -> Path:
    server = directory / "server.toml"
    server.write_text(
        'schema_version=1\n[files]\nconnections="connections.toml"\nskills="skills.toml"\n'
        '[server]\ndefault_connection="mysql_probe"\n'
    )
    (directory / "skills.toml").write_text('schema_version=1\n[skills]\nenabled=false\n')
    host = os.environ["RELEASE_MYSQL_HOST"] if live_mysql else "127.0.0.1"
    user = os.environ["RELEASE_MYSQL_USER"] if live_mysql else "fixture"
    password = '{env="RELEASE_MYSQL_PASSWORD"}' if live_mysql else '{value="unused"}'
    sqlite = (
        '[connections.sqlite_probe]\ntype="sqlite"\nsqlite.path="untouched.sqlite"\n'
        'read.mode="all"\n'
    ) if mixed else ""
    (directory / "connections.toml").write_text(
        f'schema_version=1\n{sqlite}[connections.mysql_probe]\ntype="mysql"\nread.mode="all"\n'
        f'mysql.host={json.dumps(host)}\nmysql.user={json.dumps(user)}\n'
        f'mysql.database="mysql"\nmysql.password={password}\n'
    )
    return server


async def check(config: Path, live_mysql: bool, *, mixed: bool) -> None:
    server = sql_safety_executor.create_server(sql_safety_executor.load_config(config))
    async with Client(server) as client:
        listed = (await client.call_tool("list_connections", {})).structured_content
        routes = {row["connection_id"]: row["db_type"] for row in listed["connections"]}
        expected_routes = {"mysql_probe": "mysql"}
        if mixed:
            expected_routes["sqlite_probe"] = "sqlite"
        assert routes == expected_routes, routes
        sql = "SELECT 7 AS n"
        if mixed:
            sqlite_call = await client.call_tool("query", {"connection_id": "sqlite_probe", "sql": sql})
            sqlite_result = sqlite_call.structured_content
            assert sqlite_result.get("success") is False, f"Expected SQLite version refusal, got {sqlite_result!r}"
            assert sqlite_result.get("error_code") == "sqlite_runtime_unsupported", sqlite_result
            diagnostic = json.dumps(sqlite_result)
            assert sqlite3.sqlite_version in diagnostic and "3.53.1" in diagnostic, sqlite_result
            assert not (config.parent / "untouched.sqlite").exists(), "Unsupported SQLite created a database"
            print(f"SQLite {sqlite3.sqlite_version} query returned the expected 3.53.1 minimum diagnostic.")
        if live_mysql:
            mysql_call = await client.call_tool("query", {"connection_id": "mysql_probe", "sql": sql})
            mysql_result = mysql_call.structured_content
            assert mysql_result["success"] and mysql_result["data"] == [{"n": 7}], mysql_result
            deployment = "mixed" if mixed else "MySQL-only"
            print(f"MySQL query returned 7 in the {deployment} deployment.", flush=True)


async def check_deployments(directory: Path, live_mysql: bool) -> None:
    await check(fixture_config(directory, live_mysql, mixed=True), live_mysql, mixed=True)
    if live_mysql:
        await check(fixture_config(directory, live_mysql, mixed=False), live_mysql, mixed=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mysql-env", action="store_true", help="Also query the configured RELEASE_MYSQL_* test service.")
    args = parser.parse_args()
    with closing(sqlite3.connect(":memory:")) as connection:
        source_id = connection.execute("SELECT sqlite_source_id()").fetchone()[0]
    print(f"{sys.executable}: SQLite {sqlite3.sqlite_version} ({source_id})", flush=True)
    if sqlite3.sqlite_version != "3.45.1":
        parser.exit(1, f"Expected the SQLite 3.45.1 negative control, loaded {sqlite3.sqlite_version}\n")
    package = Path(sql_safety_executor.__file__).resolve()
    if not package.is_relative_to(Path(sysconfig.get_path("purelib")).resolve()):
        parser.exit(1, f"Expected this environment's installed wheel, imported {package}\n")
    print(f"Installed package: {package}", flush=True)
    with tempfile.TemporaryDirectory(prefix="sqlite-minimum-") as temp:
        probe = subprocess.run(
            [sys.executable, "-I", "-m", "sql_safety_executor", "doctor", "sqlite", "--json"],
            text=True, capture_output=True, cwd=temp,
        )
        diagnostic = json.loads(probe.stdout)
        assert probe.returncode == 1 and diagnostic["ok"] is False
        assert diagnostic["error"] == "sqlite_runtime_unsupported"
        assert (diagnostic["sqlite"], diagnostic["minimum"]) == (sqlite3.sqlite_version, "3.53.1")
        assert not any(Path(temp).iterdir())
        asyncio.run(check_deployments(Path(temp), args.mysql_env))
