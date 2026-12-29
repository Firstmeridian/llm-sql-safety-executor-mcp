"""Review a two-file revision of the packaged SQLite monthly report on synthetic orders."""
from __future__ import annotations

import argparse
import asyncio
from contextlib import closing, suppress
from dataclasses import replace
from difflib import unified_diff
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import stat
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from sql_safety_executor.config import ConfigError
from sql_safety_executor.onboarding import setup


FILES = ("skill_def.md", "query.sql")
MAX_BYTES = 8192
COLUMNS = ("date", "order_count", "revenue", "avg_order_value")
EXTRA = (
    (6, "2026-11-30 23:59:59", 990),
    # Include both a date-only lower bound and a timestamp at midnight.
    (7, "2026-12-01", 10), (8, "2026-12-01 00:00:00", None),
    (9, "2026-12-01 10:00:00", 20), (10, "2026-12-01 10:00:00", 20),
    (11, "2026-12-09 09:30:00", None), (12, "2026-12-09 13:20:00", None),
    (13, "2026-12-15 16:00:00", 0), (14, "2026-12-31 23:59:59", -5),
    (15, "2027-01-01", 700), (16, "2028-02-29 14:10:00", 25),
)
EXPECTED = {
    (2026, 1): [(stamp[:10], 1, price, price) for _, stamp, price in setup.ORDERS],
    (2026, 2): [],
    (2026, 12): [("2026-12-01", 4, 50, 16.67), ("2026-12-09", 2, 0, None),
                 ("2026-12-15", 1, 0, 0), ("2026-12-31", 1, -5, -5)],
    (2027, 1): [("2027-01-01", 1, 700, 700)],
    (2028, 2): [("2028-02-29", 1, 25, 25)],
}
INVALID = (
    {"year": 2026}, {"month": 1}, {"year": 0, "month": 1}, {"year": 10000, "month": 1},
    {"year": 2026, "month": 0}, {"year": 2026, "month": 13}, {"year": 2026, "month": "bad"},
    {"year": 2026, "month": 1, "extra": 1},
)


class DraftError(ValueError):
    def __init__(self, code: str, period: str | None = None):
        super().__init__(code)
        self.period = period


def baseline() -> dict[str, bytes]:
    demo = setup.demo_files()
    return {name: demo[f"{setup.DEMO_SKILL}/{name}"].encode() for name in FILES}


def start(directory: Path) -> None:
    files = baseline()
    try:
        directory.mkdir(mode=0o700)
    except FileExistsError:
        raise DraftError("destination_exists") from None
    created = []
    try:
        for name, content in files.items():
            path = directory / name
            with path.open("xb") as out:
                created.append(path)
                out.write(content)
    except OSError:
        for path in created:
            with suppress(OSError):
                path.unlink()
        with suppress(OSError):
            directory.rmdir()
        raise


def snapshot(directory: Path) -> dict[str, bytes]:
    """Stage bytes only. Never discover Skills or open a configuration here."""
    if (directory.is_symlink() or directory.is_junction() or not directory.is_dir()
            or {p.name for p in directory.iterdir()} != set(FILES)):
        raise DraftError("two_files_required")
    files = {}
    for name in FILES:
        path = directory / name
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise DraftError("regular_files_required")
        with path.open("rb") as source:
            if not os.path.samestat(info, os.fstat(source.fileno())):
                raise DraftError("draft_changed")
            data = source.read(MAX_BYTES + 1)
        if not data or len(data) > MAX_BYTES or b"\x00" in data:
            raise DraftError("invalid_file_size_or_content")
        try:
            data.decode("utf-8")
        except UnicodeError:
            raise DraftError("utf8_required") from None
        files[name] = data
    return files


def differences(original, draft):
    for name in FILES:
        for line in unified_diff(
            original[name].decode().splitlines(keepends=True), draft[name].decode().splitlines(keepends=True),
            fromfile=f"demo/{name}", tofile=f"draft/{name}",
            fromfiledate=sha256(original[name]).hexdigest(), tofiledate=sha256(draft[name]).hexdigest(),
        ):
            yield line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"


def _stage(skill: Path, draft: dict[str, bytes]):
    from sql_safety_executor.core.analysis import analyze_sql
    from sql_safety_executor.database.relations import RelationReference
    from sql_safety_executor.database.semantics import DialectContext
    from sql_safety_executor.skills.catalog import _parse_skill_md

    definition = skill / "skill_def.md"
    original = _parse_skill_md(definition, setup.MONTHLY)
    for name in FILES:
        (skill / name).write_bytes(draft[name])
    try:
        candidate = _parse_skill_md(definition, setup.MONTHLY)
    except (ValueError, TypeError, AttributeError, RecursionError):
        raise DraftError("invalid_definition") from None
    if candidate.params != original.params:
        raise DraftError("parameter_contract")
    if (not candidate.description or not candidate.version.strip() or candidate != replace(
            original, version=candidate.version, description=candidate.description)):
        raise DraftError("report_contract")

    # A flat scan of the small fixture also bounds rows before response clipping.
    read = analyze_sql(draft["query.sql"].decode().strip(), DialectContext("sqlite"))
    if (not read.complete or read.statement_kind != "select" or read.ctes or read.virtual_relations
            or len(read.scopes) != 1 or len(read.relation_uses) != 1
            or read.relations != (RelationReference("orders"),)):
        raise DraftError("single_orders_read_required")
    if read.parameters != original.params.keys():
        raise DraftError("sql_parameters")


async def _exercise(runtime):
    from sqlalchemy import event
    from sql_safety_executor.core.types import NullContext, OperationError
    from sql_safety_executor.skills.tools import execute_query_skill

    adapter = runtime.registry.get_adapter("demo")
    if not adapter.connect() or adapter._engine is None:
        raise DraftError("demo_unavailable")
    event.listen(adapter._engine, "connect",
                 lambda db, _: db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 16384))

    async def run(params):
        result = await execute_query_skill(runtime, setup.MONTHLY, params, NullContext(), connection_id="demo")
        return result.structured_content

    reports = {}
    for (year, month), expected in EXPECTED.items():
        period = f"{year}-{month:02d}"
        try:
            body = await run({"year": year, "month": month})
        except OperationError:
            raise DraftError("execution_failed", period) from None
        if (body.get("success") is not True or body.get("connection_id") != "demo"
                or body.get("skill_name") != setup.MONTHLY or body.get("db_type") != "sqlite"):
            raise DraftError("execution_failed", period)
        if body["truncated"] is not False:
            raise DraftError("truncated", period)
        if any(tuple(row) != COLUMNS or type(row["order_count"]) is not int for row in body["data"]):
            raise DraftError("columns", period)
        rows = [tuple(row.values()) for row in body["data"]]
        if rows != expected or body["row_count"] != len(expected) or body["total_rows"] != len(expected):
            raise DraftError("rows", period)
        reports[period] = len(rows)
    for params in INVALID:
        try:
            await run(params)
        except OperationError:
            continue
        raise DraftError("invalid_parameters_accepted")
    return reports


async def check(draft: dict[str, bytes]) -> dict:
    from sql_safety_executor import load_config
    from sql_safety_executor.core.runtime import GatewayRuntime

    with TemporaryDirectory(prefix="query-draft-") as parent:
        root = Path(parent) / "demo"
        main = setup.create(SimpleNamespace(backend="demo", dir=root))
        _stage(root / setup.DEMO_SKILL, draft)
        with main.open("a", encoding="utf-8") as out:
            out.write("\n[defaults.timeouts]\nquery_seconds = 1\n[limits]\nresult_rows = 5\nresult_chars = 2048\n")
        config = load_config(main)
        target = config.connections["demo"]
        db = root / "demo.db"
        if (len(config.connections) != 1 or target.db_type != "sqlite"
                or Path(target.sqlite_database_path) != db.resolve() or target.policy.allowed_tables != {"orders"}
                or target.policy.allow_mutations or config.skills.mutation.enabled
                or any(config.skills.publication_enabled(kind) for kind in ("query", "mutation"))):
            raise DraftError("unexpected_demo_scope")
        with closing(sqlite3.connect(db)) as connection, connection:
            connection.executemany("INSERT INTO orders VALUES(?, ?, ?)", EXTRA)
        before = db.read_bytes()
        with closing(GatewayRuntime(config)) as runtime:
            reports = await _exercise(runtime)
        if db.read_bytes() != before:
            raise DraftError("fixture_changed")
    return {"connection": "demo", "columns": COLUMNS, "rows_by_month": reports,
            "invalid_inputs_rejected": len(INVALID), "running_host": "unverified"}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "diff", "check"))
    parser.add_argument("--dir", type=Path, required=True, help="Two-file draft directory")
    args = parser.parse_args(argv)
    result = {"format_version": 1, "action": args.action, "skill": setup.MONTHLY, "published": False}
    try:
        if args.action == "start":
            start(args.dir)
        else:
            original, draft = baseline(), snapshot(args.dir)
            if args.action == "diff":
                print("".join(differences(original, draft)) or "No changes.\n", end="")
                return 0
            result["changed_files"] = [name for name in FILES if original[name] != draft[name]]
            result["sha256"] = {name: {"demo": sha256(original[name]).hexdigest(),
                                       "draft": sha256(draft[name]).hexdigest()} for name in FILES}
            result.update(asyncio.run(check(draft)))
        result["success"] = True
    except DraftError as error:
        result.update(success=False, error_code=str(error), period=error.period)
    except ConfigError as error:
        result.update(success=False, error_code=error.issues[0][1] if error.issues else "demo_unavailable")
    except (OSError, sqlite3.Error):
        result.update(success=False, error_code="file_or_database_error")
    print(json.dumps(result))
    return int(not result["success"])


if __name__ == "__main__":
    raise SystemExit(main())
