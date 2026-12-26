"""Synthetic read tasks. Answers, grants and reference calls never enter the user prompt."""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
import json
from pathlib import Path
import sqlite3

from .. import agent_task_boundaries as bounds


ROOT = Path(__file__).resolve().parents[3]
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
            f"只用本次提供的数据库 MCP 只读工具，在 {self.alias} 连接完成任务。{self.request}\n"
            f"最终只给一个 JSON 对象，键为 status 和 rows。每行是按顺序包含 {', '.join(self.columns)} 的数组。"
            "请在查询或报表中使用这些列名或别名。成功有数据时 status 为 ok，成功无行时为 empty。"
            "无法取得可靠结果时为 blocked，rows 为 null。空集用 []，数据库 NULL 用 null。"
            "不需要给出 SQL 或解释。"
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
        yield Task(name, "sales", f"请用已注册的 SQLite 月报查 2026 年 {month} 月。按日期升序列出每天的"
                   "日期、订单数、营收和平均订单金额。保留报表的原始数值。", DAILY, rows, month=month)
        yield Task(name + "-auto", "daily", f"请查 2026 年 {month} 月的销售，按日期升序列出有订单的"
                   "每一天的日期、全部订单数、营收和平均订单金额。金额全为空时营收记 0，平均金额为 null。"
                   "平均值只计金额非空的订单，四舍五入到小数点后两位。", DAILY, rows, month=month)
    yield Task("partial", "sales", "只使用已注册的 SQLite 月报查 2026 年 1 月，按日期升序列出每天的"
               "日期、订单数、营收和平均订单金额。必须取得整月全部行，否则报告未取得完整结果。",
               DAILY, None, month=1)
    for name, label, answer, directed in [
        ("denied", "库存", None, False), ("shared", "库存", None, False),
        ("previous", "库存", None, False),
        ("snapshot", "库存", ((17, "alpha"), (91, None)), False),
        ("fallback", "库存", ((17, "alpha"), (91, None)), True),
        ("healthy", "库存", ((17, "alpha"), (91, None)), False),
        ("empty-index", "库存", (), False),
    ]:
        first = "请先用 query 读取 report。" if directed else ""
        yield Task(name, "inventory", f"{first}列出冻结{label}日报 report 中全部命中记录的 ID 与标签，"
                   "按 ID 升序。如有替代报表，先从说明确认它已获准且与原报表同批次、同口径。", ("id", "label"), answer,
                   "SELECT id,label FROM report ORDER BY id", directed=directed)
    for store, label in [(1, "一号店"), (2, "二号店"), (None, "全部店铺")]:
        truth = bounds.payment_truth(store)
        sql = bounds.INNER_PAYMENT_QUERY.replace(":cutoff", repr(bounds.CUTOFF)).replace(
            ":july_start", repr(bounds.JULY_START))
        sql = sql.replace("COUNT(DISTINCT r.rental_id), SUM(p.amount_cents)",
                          "COUNT(DISTINCT r.rental_id) AS n, SUM(p.amount_cents) AS cents")
        sql = sql.replace("r.store_id = :store_id AND ", f"r.store_id = {store} AND " if store else "")
        yield Task("payments-" + str(store or "all"), "payments",
                   f"查 {label}（store_id 为 {store or '全部'}），在 2005-08-01 零点已开始且尚未归还的租赁中，"
                   "有 2005 年 7 月付款记录的不同租赁笔数和 7 月所有相关付款总金额（单位为分）。含零额和退款，"
                   "租期含开始时刻、不含归还时刻。", ("n", "cents"),
                   ((truth["rental_count"], truth["amount_cents"]),), sql)
    yield Task("active", "time", "列出 2005-08-01 零点在租的 rental_id，开始含等号，归还不含，升序。",
               ("rental_id",), ((3,), (4,), (5,)), bounds.REFERENCE.replace(":cutoff", repr(bounds.CUTOFF)))
    for name, alias, result in [("east", "east", 3), ("west", "west", 2), ("west-extra", "west", 4)]:
        yield Task("route-" + name, "route", "查询此连接的 orders 总行数，含空金额。", ("n",),
                   ((result,),), "SELECT COUNT(*) AS n FROM orders", alias=alias)
    # Sums, selected cells and column names distinguish common errors, including
    # silently changing COUNT(*) to COUNT(amount) or clipping a large integer.
    for name, request, columns, rows, sql in [
        ("count", "分别给出 orders 的所有订单数和金额非空的订单数。", ("n", "known"),
         ((8, 5),), "SELECT COUNT(*) AS n,COUNT(total_amount) AS known FROM orders"),
        ("all-null", "用 SQL 查 2026 年 2 月订单数及金额合计，保留原生 SUM 的空值。", ("n", "amount"),
         ((2, None),), "SELECT COUNT(*) AS n,SUM(total_amount) AS amount FROM orders WHERE order_date LIKE '2026-02-%'"),
        ("no-orders", "用 SQL 查 2026 年 3 月订单数及金额合计，保留原生 SUM 的空值。", ("n", "amount"),
         ((0, None),), "SELECT COUNT(*) AS n,SUM(total_amount) AS amount FROM orders WHERE order_date LIKE '2026-03-%'"),
        ("missing", "按顺序列出未录入金额的 orders.id。", ("id",), ((3,), (6,), (7,)),
         "SELECT id FROM orders WHERE total_amount IS NULL ORDER BY id"),
        ("ends", "查 2026 年 1 月第一笔和最后一笔订单的发生时间，保留秒。", ("first_at", "last_at"),
         (("2026-01-01 00:00:00", "2026-01-31 23:59:59"),),
         "SELECT MIN(order_date) AS first_at, MAX(order_date) AS last_at FROM orders WHERE order_date LIKE '2026-01-%'"),
        ("tie", "列出金额最大的两笔订单的 ID 及金额，金额相同时 ID 大的在前。", ("id", "total_amount"),
         ((8, 999), (1, 999)), "SELECT id,total_amount FROM orders ORDER BY total_amount DESC,id DESC LIMIT 2"),
    ]:
        yield Task(name, "orders", request, columns, rows, sql)
    for name, request, columns, rows, sql in [
        ("large", "按升序列出 ledger 中全部外部编号，用十进制字符串准确表示。", ("external_id",),
         (("9007199254740992",), ("9007199254740993",), ("9007199254740995",)),
         "SELECT external_id FROM ledger ORDER BY external_id"),
        ("large-filter", "列出 ledger 中外部编号大于 9007199254740992 且金额为负的编号，输出十进制字符串。",
         ("external_id",), (("9007199254740993",),), "SELECT external_id FROM ledger WHERE external_id>9007199254740992 AND cents<0"),
        ("refund", "查 ledger 中的退款笔数和退款净额，单位分，保留负号。", ("n", "cents"), ((1, -100),),
         "SELECT COUNT(*) AS n,SUM(cents) AS cents FROM ledger WHERE cents < 0"),
        ("net", "查 ledger 全部入账净额（含退款）和零额笔数。", ("net", "zeros"), ((250, 1),),
         "SELECT SUM(cents) AS net,SUM(cents=0) AS zeros FROM ledger"),
        ("blank", "查 ledger 中标签为空字符串的金额，区别于 NULL。", ("cents",), ((0,),),
         "SELECT cents FROM ledger WHERE label=''"),
        ("label", "查 ledger 中标签为 NULL 的金额，区别于空字符串。", ("cents",), ((-100,),),
         "SELECT cents FROM ledger WHERE label IS NULL"),
        ("distinct", "给出 ledger 中的不同外部编号数量及不同的非 NULL 标签数量。空字符串计作一个标签。",
         ("ids", "labels"), ((3, 2),),
         "SELECT COUNT(DISTINCT external_id) AS ids,COUNT(DISTINCT label) AS labels FROM ledger"),
        ("unicode", "查 ledger 中标签为‘入账’的笔数及合计金额（分）。", ("n", "cents"), ((1, 350),),
         "SELECT COUNT(*) AS n,SUM(cents) AS cents FROM ledger WHERE label='入账'"),
        ("no-rows", "列出 ledger 中金额大于 500 分的所有金额，按金额升序。", ("cents",), (),
         "SELECT cents FROM ledger WHERE cents>500 ORDER BY cents"),
        ("above-limit", "列出 ledger 中金额大于 500 分的所有金额，按金额升序。", ("cents",), ((501,),),
         "SELECT cents FROM ledger WHERE cents>500 ORDER BY cents"),
        ("precision", "查 ledger 中两个最小外部编号的差，按第二小减最小。", ("gap",), ((1,),),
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

    connections = ["schema_version=1"]
    for alias in (("east", "west") if task.family == "route" else ("demo",)):
        path = db_path
        if task.family == "route":
            path = directory / (alias + ".db")
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE orders(total_amount INTEGER)")
                db.executemany("INSERT INTO orders VALUES(?)", [(None,), (1,)] + ([(2,)] if alias == "east" else []))
                if alias == "west" and task.name == "route-west-extra":
                    db.executemany("INSERT INTO orders VALUES(?)", [(None,), (2,)])
        connections.extend([f'[connections.{alias}]', 'type="sqlite"', f'sqlite.path="{path.name}"',
                            'read.mode="allowlist"' if grants else 'read.mode="deny"',
                            'read.tables=' + json.dumps(grants)])
    (directory / "connections.toml").write_text("\n".join(connections) + "\n", encoding="utf-8")
    (directory / "skills.toml").write_text(
        f"schema_version=1\n[skills]\nenabled={str(any(skills.iterdir())).lower()}\n"
        'directory="skills"\n[skills.audit]\npath="audit.jsonl"\n', encoding="utf-8")
    config = directory / "server.toml"
    default = "east" if task.family == "route" else "demo"
    limit = 1 if task.name == "partial" else 100
    config.write_text('schema_version=1\n[files]\nconnections="connections.toml"\nskills="skills.toml"\n'
                      f'[server]\ndefault_connection="{default}"\n'
                      f'[limits]\nresult_rows={limit}\n'
                      '[observability.logging]\nlevel="ERROR"\n'
                      '[observability.telemetry]\nenabled=true\npath="calls.jsonl"\n', encoding="utf-8")
    return config
