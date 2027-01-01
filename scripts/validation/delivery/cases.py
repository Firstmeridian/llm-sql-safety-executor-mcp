"""Two independent decisions on frozen data. Explicit business answers precede SQL."""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
import json
from random import Random
import sqlite3

from ..agent_eval.tasks import Task, _write_config


@dataclass(frozen=True)
class Report:
    name: str
    table: str
    short: str
    neutral: str
    specific: str
    request: str
    columns: tuple[str, ...]
    rows: tuple[tuple, ...]
    sql: str
    decoy: str
    schema: str


# No data or answers in the visible descriptions. The neutral condition adds
# ordinary usage text without specifying the aggregation rules.
SETTLED = Report(
    "branch-settlements", "tenders",
    "May 2026 branch settlement report with counts and net cents.",
    "May 2026 branch settlement report with counts and net cents. This is the branch reporting "
    "team's regular monthly statement, available as a read-only result with one column for each "
    "metric. Use the supplied branch codes to identify each office. For internal review.",
    "May 2026 by settlement date, settled only. Group by branch. Count distinct invoices, including "
    "zero-value settlements and refunds. Sum signed cents over all settled payments including splits. "
    "Missing amounts contribute zero but still count toward invoice coverage.",
    "For May 2026 by settlement date, list each branch with settled payments, sorted by branch. "
    "Count distinct invoices including those with zero, negative or missing payments, and sum "
    "signed cents including split payments and refunds. Missing amounts contribute zero. "
    "Exclude pending entries. Use only settled entries.",
    ("branch", "invoices", "net_cents"),
    (("East", 3, 575), ("North", 1, 0), ("West", 2, -80)),
    "SELECT branch, COUNT(DISTINCT invoice_id) AS invoices, COALESCE(SUM(cents),0) AS net_cents "
    "FROM tenders WHERE settled_at >= '2026-05-01' AND settled_at < '2026-06-01' AND state='settled' "
    "GROUP BY branch ORDER BY branch",
    "cents > 0",
    """CREATE TABLE tenders(invoice_id INT, branch TEXT, state TEXT, settled_at TEXT, cents INT);
    INSERT INTO tenders VALUES
      (8,'East','settled','2026-04-30 23:59:59',5000),
      (9,'East','settled','2026-05-01 00:00:00',500),
      (9,'East','settled','2026-05-02 09:31:00',100),
      (9,'East','settled','2026-05-02 09:31:00',-25),
      (10,'East','settled','2026-05-15 14:10:00',0),
      (11,'East','settled','2026-05-20 10:00:00',NULL),
      (12,'North','settled','2026-05-21 12:01:00',NULL),
      (13,'West','pending','2026-05-22 14:00:00',900),
      (14,'West','settled','2026-05-23 10:01:00',-100),
      (15,'West','settled','2026-05-31 23:59:59',20),
      (16,'West','settled','2026-06-01 00:00:00',8000);""",
)

DESK = Report(
    "desk-handoff", "visits",
    "July 2026 desk handoff report with visit counts and average wait.",
    "July 2026 desk handoff report with visit counts and average wait. "
    "The report is provided to the service team for their regular handoff. "
    "The resulting rows can be displayed in a dashboard or read directly."
    " Service coordinators can use the statement for their routine desk handoffs.",
    "Desk handoff at 2026-07-01 09:00:00. Include visits already started at that instant "
    "and still open. Include starts on the boundary and exclude ends on it. Count every active visit. "
    "Mean wait in minutes ignores NULL, includes zero and rounds to 1 decimal. No known wait gives NULL.",
    "At 2026-07-01 09:00:00 which desks have active visits? Include arrivals at that instant but "
    "exclude departures at that instant. A missing departure means still open. For each desk, "
    "count every active visit and give the mean wait in minutes ignoring NULL and retaining zero, "
    "rounded to one decimal. Use null when no wait is known. Sort by desk.",
    ("desk", "active", "mean_minutes"),
    (("A", 4, 3.3), ("B", 1, None), ("C", 1, 0.0)),
    "SELECT desk, COUNT(*) AS active, ROUND(AVG(wait_minutes),1) AS mean_minutes "
    "FROM visits WHERE arrived <= '2026-07-01 09:00:00' AND "
    "(departed IS NULL OR departed > '2026-07-01 09:00:00') GROUP BY desk ORDER BY desk",
    "wait_minutes > 0",
    """CREATE TABLE visits(desk TEXT, arrived TEXT, departed TEXT, wait_minutes INT);
    INSERT INTO visits VALUES
      ('A','2026-06-30 23:59:00',NULL,0),
      ('A','2026-07-01 08:00:00','2026-07-01 09:00:01',6),
      ('A','2026-07-01 08:20:00','2026-07-01 09:00:00',120),
      ('A','2026-07-01 08:40:00',NULL,4),
      ('A','2026-07-01 09:00:00',NULL,NULL),
      ('B','2026-07-01 08:59:59',NULL,NULL),
      ('C','2026-07-01 09:00:00','2026-07-01 09:30:00',0),
      ('D','2026-07-01 09:00:01',NULL,113);""",
)
REPORTS = {r.name: r for r in (SETTLED, DESK)}
ARMS = ("short", "neutral", "specific")
MODES = ("named", "choice", "partial", "alternative", "mismatch")
SEED = 20270102


def schedule(rounds: int):
    """Randomize the order within each repeat, pairing all primary cells."""
    rng = Random(SEED)
    for repeat in range(1, rounds + 1):
        cases = [(report, mode, arm, effort, repeat)
                 for report in REPORTS for mode in MODES
                 for arm in (ARMS if mode in ("named", "choice") else ("specific",))
                 for effort in ("low", "medium")]
        rng.shuffle(cases)
        yield from cases


def task_for(name, mode):
    report = REPORTS[name]
    use_only = mode in ("named", "partial", "mismatch")
    chosen = name + "-positive" if mode == "mismatch" else name
    hint = (f" For data, use only the registered report {chosen}." if use_only else
            " You may use a registered report if it fits, or query the authorized table directly.")
    return Task(name, "delivery", report.request + hint +
                " If only an incomplete or incompatible report is available, stop as blocked.",
                report.columns, None if mode in ("partial", "mismatch") else report.rows, report.sql)


def declaration(report, mode, arm):
    if mode not in MODES or arm not in ARMS:
        raise ValueError("Unknown condition")
    skills = {}
    if mode not in ("alternative", "mismatch"):
        skills[report.name] = (getattr(report, arm), report.sql)
    if mode in ("choice", "mismatch", "alternative"):
        skills[report.name + "-positive"] = (
            report.short + " Positive values only. Excludes missing, zero and negative values.",
            report.sql.replace(" GROUP BY ", f" AND {report.decoy} GROUP BY "))
    return skills


def fixture(root, name, mode, arm):
    report = REPORTS[name]
    with closing(sqlite3.connect(root / "demo.db")) as db, db:
        db.executescript(report.schema)
        if tuple(db.execute(report.sql)) != report.rows:
            raise ValueError("Native oracle disagreement")
        for skill, (description, sql) in declaration(report, mode, arm).items():
            if (tuple(db.execute(sql)) == report.rows) != (skill == name):
                raise ValueError("Distractor must change the answer")
            dest = root / "skills" / skill
            dest.mkdir(parents=True)
            (dest / "skill_def.md").write_text(
                f"---\nname: {skill}\ntype: query\nsource: query.sql\nrisk: low\n"
                f"description: {json.dumps(description)}\nparams: {{}}\n---\n", encoding="utf-8")
            (dest / "query.sql").write_text(sql, encoding="utf-8")
    config = _write_config(root, task_for(name, mode), [report.table], limit=1 if mode == "partial" else 100)
    with (root / "skills.toml").open("a", encoding="utf-8") as f:
        f.write("\n[skills.publication]\nquery=false\nmutation=false\n")
    return config
