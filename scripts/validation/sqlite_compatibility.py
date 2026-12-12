"""Run the SQLite authorizer regressions against an installed project wheel."""

import argparse
import sqlite3
import sys
import sysconfig
from contextlib import closing
from pathlib import Path

MINIMUM_VERSION = (3, 53, 1)
FLOOR = ".".join(map(str, MINIMUM_VERSION))
FTS_COLLISION_MODULES = {"dbstat", "fts3tokenize", "fts4aux", "geopoly", "fts3", "fts4"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("expected_version", nargs="?", default=FLOOR,
                        help=f"exact SQLite version for this CI environment (default {FLOOR})")
    parser.add_argument("--runtime-only", action="store_true",
                        help="check the interpreter without requiring an installed wheel or pytest")
    parser.add_argument("--require-fts-collision-modules", action="store_true",
                        help="require all six built-in modules used by the FTS5 report collision tests")
    args = parser.parse_args()

    with closing(sqlite3.connect(":memory:")) as connection:
        source_id = connection.execute("SELECT sqlite_source_id()").fetchone()[0]
        modules = {name for (name,) in connection.execute("PRAGMA module_list")}
    print(f"{sys.executable}: Python {sys.version.split()[0]}, "
          f"SQLite {sqlite3.sqlite_version} ({source_id})", flush=True)
    if sqlite3.sqlite_version_info < MINIMUM_VERSION:
        parser.exit(1, f"Supported SQLite CI requires {FLOOR} or later; loaded {sqlite3.sqlite_version}\n")
    if sqlite3.sqlite_version != args.expected_version:
        parser.exit(1, f"Expected SQLite {args.expected_version}, loaded {sqlite3.sqlite_version}\n")
    print(f"Registered SQLite modules: {', '.join(sorted(modules))}", flush=True)
    if args.require_fts_collision_modules:
        missing = FTS_COLLISION_MODULES - modules
        if missing:
            parser.exit(1, f"SQLite {sqlite3.sqlite_version} is missing required FTS collision modules: "
                           f"{', '.join(sorted(missing))}\n")
    if args.runtime_only:
        return 0

    import pytest
    import sql_safety_executor

    package = Path(sql_safety_executor.__file__).resolve()
    print(f"Installed package: {package}", flush=True)
    if not package.is_relative_to(Path(sysconfig.get_path("purelib")).resolve()):
        parser.exit(1, f"Expected the installed wheel in this environment, imported {package}\n")

    tests = Path(__file__).resolve().parents[2] / "tests"
    return pytest.main([
        "-q", "-ra",
        str(tests / "test_sqlite_cte_count_v382.py"),
        str(tests / "test_sqlite_virtual_reads_v382.py"),
        str(tests / "test_sqlite_trigger_cte_v382.py"),
        str(tests / "test_external_read_review_v382.py"),
        str(tests / "test_fts_schema_identity_v383.py"),
        str(tests / "test_fts_rank_reports_v383.py"),
        str(tests / "test_fts_module_collisions_v383.py"),
    ])


if __name__ == "__main__":
    sys.exit(main())
