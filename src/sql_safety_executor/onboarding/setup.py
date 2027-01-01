"""Create a standalone, read-only deployment without modifying any existing files."""
from __future__ import annotations

from contextlib import closing
from importlib.resources import files
import json
from pathlib import Path
import re
import sys

from ..config import ConfigError, load_config
from ..database.errors import MINIMUM_SQLITE_VERSION, SQLITE_RUNTIME_UNSUPPORTED

MINIMUM_SQLITE = ".".join(map(str, MINIMUM_SQLITE_VERSION))

MONTHLY = "sample-monthly-sales-report-sqlite"
DEMO_SKILL = f"skills/{MONTHLY}"
ORDERS = (
    (1, "2026-01-10 10:30:00", 1349.98),
    (2, "2026-01-11 14:20:00", 84.99),
    (3, "2026-01-12 09:15:00", 45.0),
    (4, "2026-01-13 16:45:00", 139.97),
    (5, "2026-01-14 11:00:00", 89.99),
)


def _text(value: str) -> str:
    if not value.strip() or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ConfigError.at(Path("init"), "text", "invalid_text")
    return json.dumps(value, ensure_ascii=False)


def _server(alias: str, *, demo: bool) -> str:
    return ('schema_version = 1\n[files]\nconnections = "connections.toml"\n'
            + ('skills = "skills.toml"\n' if demo else '')
            + f'[server]\ndefault_connection = "{alias}"\n'
            + ('[observability.logging]\nlevel = "WARNING"\n' if demo else ''))


def _read(alias: str, backend: str, tables: list[str]) -> str:
    if not re.fullmatch("[a-z][a-z0-9_]{0,63}", alias):
        raise ConfigError.at(Path("init"), "alias", "invalid_alias")
    names = ", ".join(_text(name) for name in tables)
    return (f'schema_version = 1\n[connections.{alias}]\ntype = "{backend}"\n'
            f'read.mode = "allowlist"\nread.tables = [{names}]\n')


def demo_files() -> dict[str, str]:
    template = files(__package__).joinpath("templates")
    return {
        "server.toml": _server("demo", demo=True),
        "connections.toml": _read("demo", "sqlite", ["orders"]) + 'sqlite.path = "demo.db"\n',
        "skills.toml": ('schema_version = 1\n[skills]\nenabled = true\ndirectory = "skills"\n'
                        '[skills.publication]\nquery = false\nmutation = false\n'
                        '[skills.audit]\npath = "audit.jsonl"\n'),
        **{f"{DEMO_SKILL}/{name}": template.joinpath(name).read_text(encoding="utf-8")
           for name in ("skill_def.md", "query.sql")},
        "README.md": template.joinpath("README.md").read_text(encoding="utf-8"),
    }


class SQLiteRuntimeError(ConfigError):
    """Report which process failed without forwarding raw tool or driver text."""

    def __init__(self, field: str, *, temporary: bool = False, version: str | None = None):
        import sqlite3

        super().__init__(f"{field}: {SQLITE_RUNTIME_UNSUPPORTED}", issues=((field, SQLITE_RUNTIME_UNSUPPORTED),))
        self.details = {"process": "temporary_mcp" if temporary else "cli",
                        "cli_sqlite": sqlite3.sqlite_version, "minimum": MINIMUM_SQLITE}
        if temporary and version:
            self.details["temporary_mcp_sqlite"] = version


def require_sqlite() -> None:
    try:
        import sqlite3
    except ImportError:
        raise ConfigError.at(Path("init"), "sqlite", "sqlite_import_failed") from None
    if sqlite3.sqlite_version_info < MINIMUM_SQLITE_VERSION:
        raise SQLiteRuntimeError("sqlite")


def _deployment(args) -> dict[str, str]:
    if args.backend != "mysql":
        require_sqlite()
    if args.backend == "demo":
        return demo_files()
    connection = _read(args.alias, args.backend, args.table)
    if args.backend == "sqlite":
        if not args.database.is_file():
            raise ConfigError.at(Path("init"), "database", "database_file_required")
        connection += f'sqlite.path = {_text(str(args.database.resolve()))}\n'
    else:
        if not re.fullmatch("[a-zA-Z_][a-zA-Z0-9_]*", args.password_env):
            raise ConfigError.at(Path("init"), "password_env", "invalid_env_name")
        connection += (f'mysql.host = {_text(args.host)}\nmysql.database = {_text(args.database)}\n'
                       f'mysql.user = {_text(args.user)}\nmysql.password.env = "{args.password_env}"\n')
        if args.port is not None:
            connection += f'mysql.port = {args.port}\n'
        if args.tls_ca:
            if not args.tls_ca.is_file():
                raise ConfigError.at(Path("init"), "tls_ca", "ca_file_required")
            connection += f'mysql.tls_ca = {_text(str(args.tls_ca.resolve()))}\n'
    if getattr(args, "single_file", False):
        return {"server.toml": connection.replace(
            "schema_version = 1\n", 'schema_version = 1\nlayout = "single"\n\n'
            '# This is a read-only list. Add one table or view name at a time.\n', 1)}
    return {"server.toml": _server(args.alias, demo=False), "connections.toml": connection}


def _seed(path: Path) -> None:
    import sqlite3

    with path.open("xb"):
        pass
    try:
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE orders(id INTEGER PRIMARY KEY, order_date TEXT NOT NULL, total_amount REAL)")
            db.executemany("INSERT INTO orders VALUES(?, ?, ?)", ORDERS)
    except (OSError, sqlite3.Error):
        path.unlink(missing_ok=True)
        raise ConfigError.at(path, "demo", "path_unavailable") from None


def create(args) -> Path:
    """Use exclusive creation, also for a pre-existing empty directory or a dangling link."""
    documents = _deployment(args)
    dest = args.dir.absolute()
    _text(str(dest))
    try:
        dest.mkdir(mode=0o700)
    except FileExistsError:
        raise ConfigError.at(dest, "dir", "destination_exists") from None
    created = []
    try:
        if args.backend == "demo":
            (dest / DEMO_SKILL).mkdir(parents=True)
        for name, text in documents.items():
            path = dest / name
            with path.open("x", encoding="utf-8", newline="\n") as out:
                created.append(path)
                out.write(text)
        main = dest / "server.toml"
        config = load_config(main)
        if args.backend == "demo":
            _seed(dest / "demo.db")
        return config.path
    except Exception:
        # Never recursively delete a user directory. Only remove files we created.
        from contextlib import suppress
        for path in created:
            with suppress(OSError):
                path.unlink()
        if args.backend == "demo":
            for folder in (dest / DEMO_SKILL, dest / "skills"):
                with suppress(OSError):
                    folder.rmdir()
        with suppress(OSError):
            dest.rmdir()
        raise


def host_snippet(config: Path, host: str, name: str, variables: tuple[str, ...] = (),
                 *, codex_required: bool = False, role: str = "standalone") -> str:
    """Keep the venv executable path. Resolving its symlink would select a different environment."""
    if not re.fullmatch("[a-zA-Z0-9_-]{1,64}", name):
        raise ConfigError.at(config, "name", "invalid_server_name")
    if any(not re.fullmatch("[a-zA-Z_][a-zA-Z0-9_]*", var) for var in variables):
        raise ConfigError.at(config, "env", "invalid_env_name")
    if codex_required and host != "codex":
        raise ConfigError.at(config, "format", "codex_format_required")
    command = str(Path(sys.executable).absolute())
    launch = {
        "standalone": ["serve", "--config"],
        "reader": ["serve", "--workspace"],
        "maintainer": ["maintenance", "serve", "--dir"],
    }[role]
    args = ["-I", "-m", "sql_safety_executor", *launch, str(config.resolve())]
    if host == "codex":
        words = ", ".join(_text(item) for item in args)
        snippet = f'[mcp_servers.{name}]\ncommand = {_text(command)}\nargs = [{words}]'
        if variables:
            snippet += f'\nenv_vars = {json.dumps(variables)}'
        if codex_required:
            snippet += "\nrequired = true\nstartup_timeout_sec = 90"
        return snippet
    entry = {"command": command, "args": args}
    if host == "vscode":
        entry["type"] = "stdio"
        if variables:
            entry["env"] = {var: "${env:" + var + "}" for var in variables}
    return json.dumps({"servers" if host == "vscode" else "mcpServers": {name: entry}},
                      ensure_ascii=False, indent=2)
