"""Exchange FTS5 files between installed-wheel interpreters in a temporary directory."""
from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import sysconfig
import tempfile

import sql_safety_executor
from sql_safety_executor.database.errors import DatabaseQueryError
from sql_safety_executor.database.models import ConnectionPolicy, DatabaseConfig
from sql_safety_executor.database.sqlite import SQLiteAdapter


def require_runtime(version: str) -> None:
    if sqlite3.sqlite_version != version:
        raise RuntimeError(f"Expected SQLite {version}, loaded {sqlite3.sqlite_version}")
    package = Path(sql_safety_executor.__file__).resolve()
    if not package.is_relative_to(Path(sysconfig.get_path("purelib")).resolve()):
        raise RuntimeError(f"Expected installed wheel, found {package}")


def create(path: Path, *, locale: bool, populate: bool, rename: bool = False) -> None:
    if path.exists():
        raise FileExistsError(path)
    with closing(sqlite3.connect(path)) as db, db:
        options = "content='',contentless_unindexed=1" + (",locale=1" if locale else "")
        db.execute(f"CREATE VIRTUAL TABLE original USING fts5(body,label UNINDEXED,{options})")
        if populate:
            db.execute("INSERT INTO original(rowid,body,label) VALUES"
                       "(17,'sun','alpha'),(25,'moon','other'),(91,'sun sun',NULL)")
        if rename:
            db.execute("ALTER TABLE original RENAME TO docs")


def verify(path: Path, *, table: str, empty: bool = False, incomplete: bool = False) -> None:
    """Compare count, IDs and stored labels. Incomplete storage must fail closed."""
    digest = hashlib.sha256(path.read_bytes()).digest()
    policy = ConnectionPolicy(allowed_tables=frozenset({table}), default_schema="main")
    adapter = SQLiteAdapter(config=DatabaseConfig(
        "fixture", "sqlite", 5, 5, policy, sqlite_database_path=str(path),
    ))
    sql = f"FROM {table} WHERE {table} MATCH 'sun'"
    checks = (
        (f"SELECT COUNT(*) {sql}", [(0 if empty else 2,)]),
        (f"SELECT rowid,label {sql} ORDER BY rowid", [] if empty else [(17, "alpha"), (91, None)]),
    )
    try:
        if not adapter.connect():
            raise RuntimeError(f"Could not open {path.name}")
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            for query, expected in checks:
                try:
                    native = db.execute(query).fetchall()
                except sqlite3.OperationalError as exc:
                    assert incomplete and "docs_content" in str(exc) and "label" in query, exc
                else:
                    assert not (incomplete and "label" in query), "Recheck the old rename fixture"
                    assert native == expected, (path.name, query, native)
                try:
                    rows = adapter.execute_read(query, policy=policy)
                except DatabaseQueryError as exc:
                    assert incomplete and exc.error_code == "virtual_relation_unsupported", exc
                else:
                    assert not incomplete and rows == expected, (path.name, query, rows)
    finally:
        adapter.close()
    assert hashlib.sha256(path.read_bytes()).digest() == digest
    print(f"SQLite {sqlite3.sqlite_version} checked {path.name}, incomplete={incomplete}", flush=True)


def exchange(floor_python: Path) -> None:
    require_runtime("3.55.0")
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        create(folder / "new.sqlite", locale=True, populate=True, rename=True)
        env = os.environ.copy()
        env.pop("LD_LIBRARY_PATH", None)
        subprocess.run([floor_python, "-I", __file__, "--floor-worker", folder], env=env, check=True)
        verify(folder / "old-empty.sqlite", table="original", empty=True)
        verify(folder / "old-rename.sqlite", table="docs", incomplete=True)
        migrate = folder / "to-migrate.sqlite"
        if not migrate.is_file():
            raise FileNotFoundError(migrate)
        with closing(sqlite3.connect(migrate)) as db, db:
            db.execute("ALTER TABLE original RENAME TO docs")
        verify(migrate, table="docs")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("File exchange checks require Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--floor-python", type=Path, help="installed wheel interpreter loading SQLite 3.53.1")
    mode.add_argument("--floor-worker", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.floor_worker:
        require_runtime("3.53.1")
        root = args.floor_worker
        verify(root / "new.sqlite", table="docs")
        # The floor creates the legacy layout but cannot populate this combination.
        create(root / "old-empty.sqlite", locale=True, populate=False)
        create(root / "old-rename.sqlite", locale=False, populate=True, rename=True)
        create(root / "to-migrate.sqlite", locale=False, populate=True)
    else:
        exchange(args.floor_python)
