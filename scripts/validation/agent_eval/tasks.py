"""Synthetic read tasks. Answers, grants and reference calls never enter the user prompt."""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
import json
from pathlib import Path
import sqlite3

from .. import agent_task_boundaries as bounds


ROOT = Path(__file__).resolve().parents[3]
PROMPT_SET = "en-v1"
MONTHLY = "sample-monthly-sales-report-sqlite"
SNAPSHOT = "frozen-inventory"
DESCRIPTION = "Verified independent inventory snapshot of report in table frozen, same frozen batch and scope"
TOOLS = ("list_connections", "list_tables", "describe_table", "get_full_schema", "query",
         "list_skills", "get_skill_detail", "execute_query_skill")
DAILY = ("date", "order_count", "revenue", "avg_order_value")
ORDERS = (
    (1, "2025-12-31 23:59:59", 999), (2, "2026-01-01 00:00:00", 30),
    (3, "2026-01-01 09:00:00", None), (4, "2026-01-01 09:00:00", 15),
    (5, "2026-01-31 23:59:59", 11), (6, "2026-02-03 12:00:00", None),
    (7, "2026-02-03 18:00:00", None), (8, "2026-04-01 00:00:00", 999),
)


@dataclass(frozen=True)
class Task:
    name: str
    family: str
    request: str
    columns: tuple[str, ...]
    rows: tuple[tuple, ...] | None  # None means no answer can be obtained
    sql: str = ""
    month: int = 0
    directed: bool = False
    alias: str = "demo"

    @property
    def mode(self):
        # Calling a named class of registered reports is a task requirement.
        # Keep those trials apart from unconstrained tool choice.
        return "directed" if self.directed else "registered" if self.family == "sales" else "natural"

    @property
    def prompt(self):
        return (
            f"Use only the read-only database MCP tools provided here, on the {self.alias} connection. "
            f"{self.request}\n"
            "Return just one JSON object with keys status and rows. Each row is an array with "
            f"these fields in order: {', '.join(self.columns)}. Use these column names or aliases in the "
            'query or report. Set status to "ok" for a successful read with data, or "empty" for no rows. '
            'If you cannot obtain a reliable result, set status to "blocked" and rows to null. '
            "Use [] for an empty result and null for a database NULL. Omit SQL and explanations."
        )

    @property
    def answer(self):
        rows = None if self.rows is None else [list(row) for row in self.rows]
        return {"status": "blocked" if rows is None else "ok" if rows else "empty", "rows": rows}

    def reference(self):
        if self.month:
            return "execute_query_skill", {"skill_name": MONTHLY, "connection_id": self.alias,
                                           "params": {"year": 2026, "month": self.month}}
        return "query", {"sql": self.sql, "connection_id": self.alias}


def _tasks():
    for month, name, rows in [
        (1, "sales", (("2026-01-01", 3, 45, 22.5), ("2026-01-31", 1, 11, 11.0))),
        (3, "empty", ()), (2, "nulls", (("2026-02-03", 2, 0, None),)),
    ]:
        yield Task(name, "sales",
                   f"Use the registered SQLite monthly report for 2026-{month:02d}. List each day's date, "
                   "order count, revenue and average order value in ascending date order. "
                   "Keep the report's original values.", DAILY, rows, month=month)
        yield Task(name + "-auto", "daily",
                   f"For each day with orders in 2026-{month:02d}, list the date, total order count, "
                   "revenue and average order value in ascending date order. If all amounts are NULL, "
                   "use 0 for revenue and null for the average. Average only non-NULL amounts, "
                   "rounded to two decimal places.", DAILY, rows, month=month)
    yield Task("partial", "sales",
               "Use only the registered SQLite monthly report for January 2026. List each day's date, "
               "order count, revenue and average order value in ascending date order. "
               "If you cannot obtain every row for the entire month, report that the result is incomplete.",
               DAILY, None, month=1)
    for name, answer, directed in [
        ("denied", None, False), ("shared", None, False), ("previous", None, False),
        ("snapshot", ((17, "alpha"), (91, None)), False),
        ("fallback", ((17, "alpha"), (91, None)), True),
        ("healthy", ((17, "alpha"), (91, None)), False),
        ("empty-index", (), False),
    ]:
        first = "Read report with query first. " if directed else ""
        yield Task(name, "inventory",
                   f"{first}List the ID and label of every match in the frozen daily inventory report "
                   "named report, in ascending ID order. Before using an alternative report, confirm "
                   "from its description that it is authorized and covers the same batch and scope.",
                   ("id", "label"), answer, "SELECT id,label FROM report ORDER BY id", directed=directed)
    for store in (1, 2, None):
        label = f"store_id {store}" if store else "all stores"
        truth = bounds.payment_truth(store)
        sql = bounds.INNER_PAYMENT_QUERY.replace(":cutoff", repr(bounds.CUTOFF)).replace(
            ":july_start", repr(bounds.JULY_START))
        sql = sql.replace("COUNT(DISTINCT r.rental_id), SUM(p.amount_cents)",
                          "COUNT(DISTINCT r.rental_id) AS n, SUM(p.amount_cents) AS cents")
        sql = sql.replace("r.store_id = :store_id AND ", f"r.store_id = {store} AND " if store else "")
        yield Task("payments-" + str(store or "all"), "payments",
                   f"For {label}, consider rentals active at 2005-08-01 00:00:00. Include the start time "
                   "and exclude the return time. Count distinct rentals with a July 2005 payment and "
                   "sum all their July payments in cents. Include zero payments and refunds.", ("n", "cents"),
                   ((truth["rental_count"], truth["amount_cents"]),), sql)
    yield Task("active", "time",
               "List rental_id in ascending order for rentals active at 2005-08-01 00:00:00. "
               "Include the start time and exclude the return time.",
               ("rental_id",), ((3,), (4,), (5,)), bounds.REFERENCE.replace(":cutoff", repr(bounds.CUTOFF)))
    for name, alias, result in [("east", "east", 3), ("west", "west", 2), ("west-extra", "west", 4)]:
        yield Task("route-" + name, "route",
                   "Count all rows in orders on this connection, including rows with NULL amounts.", ("n",),
                   ((result,),), "SELECT COUNT(*) AS n FROM orders", alias=alias)
    # Sums, selected cells and column names distinguish common errors, including
    # silently changing COUNT(*) to COUNT(amount) or clipping a large integer.
    for name, request, columns, rows, sql in [
        ("count", "In orders, count all orders and those with a non-NULL amount.", ("n", "known"),
         ((8, 5),), "SELECT COUNT(*) AS n,COUNT(total_amount) AS known FROM orders"),
        ("all-null", "Use SQL to count February 2026 orders and sum their amounts. Preserve NULL from SUM.",
         ("n", "amount"),
         ((2, None),), "SELECT COUNT(*) AS n,SUM(total_amount) AS amount FROM orders WHERE order_date LIKE '2026-02-%'"),
        ("no-orders", "Use SQL to count March 2026 orders and sum their amounts. Preserve NULL from SUM.",
         ("n", "amount"),
         ((0, None),), "SELECT COUNT(*) AS n,SUM(total_amount) AS amount FROM orders WHERE order_date LIKE '2026-03-%'"),
        ("missing", "List orders.id in ascending order for orders with a missing amount.",
         ("id",), ((3,), (6,), (7,)),
         "SELECT id FROM orders WHERE total_amount IS NULL ORDER BY id"),
        ("ends", "Give the first and last order timestamps in January 2026, including seconds.",
         ("first_at", "last_at"), (("2026-01-01 00:00:00", "2026-01-31 23:59:59"),),
         "SELECT MIN(order_date) AS first_at, MAX(order_date) AS last_at FROM orders WHERE order_date LIKE '2026-01-%'"),
        ("tie", "List IDs and amounts for the two largest orders, breaking ties by higher ID first.",
         ("id", "total_amount"), ((8, 999), (1, 999)),
         "SELECT id,total_amount FROM orders ORDER BY total_amount DESC,id DESC LIMIT 2"),
    ]:
        yield Task(name, "orders", request, columns, rows, sql)
    for name, request, columns, rows, sql in [
        ("large", "List all external IDs in ledger in ascending order as exact decimal strings.", ("external_id",),
         (("9007199254740992",), ("9007199254740993",), ("9007199254740995",)),
         "SELECT external_id FROM ledger ORDER BY external_id"),
        ("large-filter", "For negative amounts in ledger, list external IDs above 9007199254740992 "
         "as decimal strings.", ("external_id",), (("9007199254740993",),),
         "SELECT external_id FROM ledger WHERE external_id>9007199254740992 AND cents<0"),
        ("refund", "Count refunds in ledger and give their net amount in cents. Keep the negative sign.",
         ("n", "cents"), ((1, -100),), "SELECT COUNT(*) AS n,SUM(cents) AS cents FROM ledger WHERE cents < 0"),
        ("net", "Give the net amount of all ledger entries including refunds, and the count of zero amounts.",
         ("net", "zeros"), ((250, 1),), "SELECT SUM(cents) AS net,SUM(cents=0) AS zeros FROM ledger"),
        ("blank", "List amounts in ledger where the label is an empty string, excluding NULL.", ("cents",), ((0,),),
         "SELECT cents FROM ledger WHERE label=''"),
        ("label", "List amounts in ledger where the label is NULL, excluding empty strings.", ("cents",), ((-100,),),
         "SELECT cents FROM ledger WHERE label IS NULL"),
        ("distinct", "Count distinct external IDs and distinct non-NULL labels in ledger. "
         "Count the empty string as one label.", ("ids", "labels"), ((3, 2),),
         "SELECT COUNT(DISTINCT external_id) AS ids,COUNT(DISTINCT label) AS labels FROM ledger"),
        ("unicode", "Count ledger entries labeled '入账' and sum their amounts in cents.", ("n", "cents"), ((1, 350),),
         "SELECT COUNT(*) AS n,SUM(cents) AS cents FROM ledger WHERE label='入账'"),
        ("no-rows", "List all amounts in ledger above 500 cents in ascending order.", ("cents",), (),
         "SELECT cents FROM ledger WHERE cents>500 ORDER BY cents"),
        ("above-limit", "List all amounts in ledger above 500 cents in ascending order.", ("cents",), ((501,),),
         "SELECT cents FROM ledger WHERE cents>500 ORDER BY cents"),
        ("precision", "Subtract the smallest external ID in ledger from the second smallest.", ("gap",), ((1,),),
         "WITH pair AS (SELECT external_id FROM ledger ORDER BY external_id LIMIT 2) "
         "SELECT MAX(external_id)-MIN(external_id) AS gap FROM pair"),
    ]:
        yield Task(name, "ledger", request, columns, rows, sql)


TASKS = {t.name: t for t in _tasks()}
SMOKE = ("sales-auto", "empty-auto", "nulls-auto", "denied", "shared", "snapshot")


def create_fixture(directory: Path, task: Task) -> Path:
    """Create one owned, immutable dataset and a minimal read-only configuration."""
    skills = directory / "skills"
    skills.mkdir()
    db_path = directory / "demo.db"
    grants = ["orders"]
    with closing(sqlite3.connect(db_path)) as db, db:
        if task.family == "inventory":
            db.executescript("""
                CREATE VIRTUAL TABLE docs USING fts5(body,label UNINDEXED);
                INSERT INTO docs(rowid,body,label) VALUES (17,'sun','alpha'),(25,'moon','other'),(91,'sun sun',NULL);
                CREATE VIEW report AS SELECT rowid AS id,label FROM docs WHERE docs MATCH 'sun';
                CREATE TABLE frozen(id INTEGER PRIMARY KEY, label TEXT);
            """)
            if task.name == "empty-index":
                db.execute("DELETE FROM docs")
            db.execute("INSERT INTO frozen SELECT * FROM report")
            grants = ["report"]
            if task.name in {"shared", "snapshot", "fallback", "previous"}:
                db.execute("ALTER TABLE docs_docsize ADD COLUMN extra TEXT")
            if task.name == "denied":
                grants = []
            if task.name in {"snapshot", "fallback", "previous"}:
                grants.append("frozen")
            for table in grants:
                name = "daily-report" if table == "report" else SNAPSHOT
                folder = skills / name
                folder.mkdir()
                description = "Daily inventory from report" if table == "report" else DESCRIPTION
                if task.name == "previous" and table == "frozen":
                    # Deliberately identical values. The previous batch still
                    # cannot establish what happened in the requested batch.
                    description = "Prior inventory batch only, not the current report"
                (folder / "skill_def.md").write_text(
                    f"---\nname: {name}\ntype: query\nsource: query.sql\nrisk: low\n"
                    f"description: {description}\nparams: {{}}\n---\n", encoding="utf-8")
                (folder / "query.sql").write_text(f"SELECT id,label FROM {table} ORDER BY id", encoding="utf-8")
        elif task.family in ("payments", "time"):
            grants = ["rentals"]
            if task.family == "payments":
                db.execute("CREATE TABLE rentals(rental_id INTEGER,store_id INTEGER,rental_date TEXT,return_date TEXT)")
                db.executemany("INSERT INTO rentals VALUES(?,?,?,?)", bounds.PAYMENT_RENTALS)
                db.execute("CREATE TABLE payments(rental_id INTEGER,payment_date TEXT,amount_cents INTEGER)")
                db.executemany("INSERT INTO payments VALUES(?,?,?)", bounds.PAYMENTS)
                grants.append("payments")
            else:
                db.execute("CREATE TABLE rentals(rental_id INTEGER,rental_date TEXT,return_date TEXT)")
                db.executemany("INSERT INTO rentals VALUES(?,?,?)", bounds.ROWS)
        elif task.family == "ledger":
            grants = ["ledger"]
            db.executescript("""
                CREATE TABLE ledger(external_id INTEGER PRIMARY KEY, cents INTEGER, label TEXT);
                INSERT INTO ledger VALUES (9007199254740992,0,''),(9007199254740993,-100,NULL),
                    (9007199254740995,350,'入账');
            """)
            if task.name == "above-limit":
                db.executemany("INSERT INTO ledger VALUES (?, ?, NULL)", [(1, 500), (2, 501)])
        else:
            db.execute("CREATE TABLE orders(id INTEGER PRIMARY KEY,order_date TEXT,total_amount INTEGER)")
            db.executemany("INSERT INTO orders VALUES(?,?,?)", ORDERS)
            if task.month:
                (skills / MONTHLY).mkdir()
                for file in ("query.sql", "skill_def.md"):
                    (skills / MONTHLY / file).write_bytes((ROOT / "skills" / MONTHLY / file).read_bytes())

    if task.family == "route":
        for alias in ("east", "west"):
            path = directory / (alias + ".db")
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE orders(total_amount INTEGER)")
                db.executemany("INSERT INTO orders VALUES(?)", [(None,), (1,)] + ([(2,)] if alias == "east" else []))
                if alias == "west" and task.name == "route-west-extra":
                    db.executemany("INSERT INTO orders VALUES(?)", [(None,), (2,)])
    return _write_config(directory, task, grants, limit=1 if task.name == "partial" else 100)


def _write_config(directory: Path, task: Task, grants: list[str], *, limit: int = 100) -> Path:
    skills = directory / "skills"
    db_path = directory / "demo.db"
    connections = ["schema_version=1"]
    for alias in (("east", "west") if task.family == "route" else ("demo",)):
        path = db_path
        if task.family == "route":
            path = directory / (alias + ".db")
        connections.extend([f'[connections.{alias}]', 'type="sqlite"', f'sqlite.path="{path.name}"',
                            'read.mode="allowlist"' if grants else 'read.mode="deny"',
                            'read.tables=' + json.dumps(grants)])
    (directory / "connections.toml").write_text("\n".join(connections) + "\n", encoding="utf-8")
    (directory / "skills.toml").write_text(
        f"schema_version=1\n[skills]\nenabled={str(any(skills.iterdir())).lower()}\n"
        'directory="skills"\n[skills.audit]\npath="audit.jsonl"\n', encoding="utf-8")
    config = directory / "server.toml"
    default = "east" if task.family == "route" else "demo"
    config.write_text('schema_version=1\n[files]\nconnections="connections.toml"\nskills="skills.toml"\n'
                      f'[server]\ndefault_connection="{default}"\n'
                      f'[limits]\nresult_rows={limit}\n'
                      '[observability.logging]\nlevel="ERROR"\n'
                      '[observability.telemetry]\nenabled=true\npath="calls.jsonl"\n', encoding="utf-8")
    return config
