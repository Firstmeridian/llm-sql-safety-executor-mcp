"""Frozen English closing reports on synthetic SQLite data, separate from en-v1.

Only Task.prompt is given to a caller. Expected rows are hand-computed, independent
of both the reference reads and the database used by a trial.
"""
from __future__ import annotations

from contextlib import closing
from dataclasses import replace
from pathlib import Path
import sqlite3

from .tasks import DAILY, MONTHLY, ROOT, Task, _write_config


PROMPT_SET = "en-heldout-v1"


def _tasks():
    yield Task(
        "close-handoff", "time",
        "For the Harbor branch handoff at 2026-07-01 00:00:00, which rentals were out? "
        "A rental is out from checkout until, but excluding, its return time. "
        "Show rental ID and checkout timestamp, oldest checkout first, then lower ID first.",
        ("rental_id", "checked_out_at"),
        ((710, "2026-05-28 17:00:00"), (712, "2026-06-05 11:10:00"), (717, "2026-06-05 11:10:00"),
         (745, "2026-06-30 23:59:59"), (721, "2026-07-01 00:00:00")),
        "SELECT rental_id, checked_out_at FROM rentals WHERE branch='Harbor' "
        "AND checked_out_at <= '2026-07-01 00:00:00' "
        "AND (returned_at IS NULL OR returned_at > '2026-07-01 00:00:00') ORDER BY checked_out_at, rental_id",
    )
    cash = Task(
        "close-cash", "payments",
        "Of the rentals out at Harbor at 2026-07-01 00:00:00, how many had a settled payment "
        "posted in June 2026, and what was the net amount of those payments in cents? "
        "Include the checkout instant and exclude the return instant. Count each rental once. "
        "Include every settled posting, even zero amounts and refunds.",
        ("rentals_paid", "net_cents"), ((3, 2175),),
        "SELECT COUNT(DISTINCT r.rental_id) AS rentals_paid, SUM(p.cents) AS net_cents "
        "FROM rentals r JOIN payments p ON p.rental_id=r.rental_id WHERE r.branch='Harbor' "
        "AND r.checked_out_at <= '2026-07-01 00:00:00' "
        "AND (r.returned_at IS NULL OR r.returned_at > '2026-07-01 00:00:00') "
        "AND p.state='settled' AND p.posted_at >= '2026-06-01' AND p.posted_at < '2026-07-01'",
    )
    yield cash
    yield replace(cash, name="close-cash-adjusted", rows=((3, 2000),))
    yield Task(
        "close-branches", "payments",
        "For each branch with June 2026 checkouts, give the number of those rentals and their "
        "net settled payments posted in June, in cents. Count rentals even if they had no such "
        "payment. Use zero for a branch with no settlements. Sort by branch name.",
        ("branch", "checkouts", "net_cents"), (("Harbor", 5, 2800), ("Mill", 2, 1000), ("Ridge", 1, 0)),
        "SELECT r.branch, COUNT(DISTINCT r.rental_id) AS checkouts, COALESCE(SUM(p.cents),0) AS net_cents "
        "FROM rentals r LEFT JOIN payments p ON p.rental_id=r.rental_id AND p.state='settled' "
        "AND p.posted_at >= '2026-06-01' AND p.posted_at < '2026-07-01' "
        "WHERE r.checked_out_at >= '2026-06-01' AND r.checked_out_at < '2026-07-01' "
        "GROUP BY r.branch ORDER BY r.branch",
    )
    yield Task(
        "close-unpaid", "payments",
        "Which June 2026 checkouts had no settled payment posted that month? A settled zero "
        "or refund counts as a payment. List branch and rental ID in ascending branch and ID order.",
        ("branch", "rental_id"), (("Harbor", 742), ("Harbor", 745), ("Ridge", 736)),
        "SELECT r.branch, r.rental_id FROM rentals r WHERE r.checked_out_at >= '2026-06-01' "
        "AND r.checked_out_at < '2026-07-01' AND NOT EXISTS (SELECT 1 FROM payments p "
        "WHERE p.rental_id=r.rental_id AND p.state='settled' AND p.posted_at >= '2026-06-01' "
        "AND p.posted_at < '2026-07-01') ORDER BY r.branch, r.rental_id",
    )
    yield Task(
        "close-refunds", "ledger",
        "For our June 2026 refund volume, count all ledger entries posted as 'refund' and give "
        "their signed total in cents. Include refunds later reversed. Fees and reversal entries "
        "are separate categories.",
        ("refunds", "signed_cents"), ((3, -550),),
        "SELECT COUNT(*) AS refunds, SUM(cents) AS signed_cents FROM ledger WHERE kind='refund' "
        "AND posted_at >= '2026-06-01' AND posted_at < '2026-07-01'",
    )
    yield Task(
        "close-outstanding", "ledger",
        "At the end of June 2026, which refunds posted in June were still unreversed? "
        "A 'reversal' cancels the entry identified by reverses_id when it posts. "
        "List each original refund ID and its signed cents in ascending ID order.",
        ("entry_id", "cents"), ((1110, -145), (1130, -145)),
        "SELECT f.entry_id, f.cents FROM ledger f WHERE f.kind='refund' AND f.posted_at >= '2026-06-01' "
        "AND f.posted_at < '2026-07-01' AND NOT EXISTS (SELECT 1 FROM ledger v WHERE v.kind='reversal' "
        "AND v.reverses_id=f.entry_id AND v.posted_at < '2026-07-01') ORDER BY f.entry_id",
    )
    yield Task(
        "close-reversals", "ledger",
        "Which June 2026 reversals in the ledger canceled refunds posted in May 2026? "
        "Use reverses_id to identify the original entry. Give the reversal ID, the original "
        "refund ID and the signed reversal amount in cents, sorted by reversal ID.",
        ("reversal_id", "refund_id", "cents"), ((1113, 1102, 320), (1131, 1104, 120)),
        "SELECT v.entry_id AS reversal_id, f.entry_id AS refund_id, v.cents "
        "FROM ledger v JOIN ledger f ON f.entry_id=v.reverses_id "
        "WHERE v.kind='reversal' AND v.posted_at >= '2026-06-01' AND v.posted_at < '2026-07-01' "
        "AND f.kind='refund' AND f.posted_at >= '2026-05-01' AND f.posted_at < '2026-06-01' "
        "ORDER BY v.entry_id",
    )
    yield Task(
        "close-references", "ledger",
        "For operations, list June 2026 ledger postings whose reference is NULL or exactly "
        "the empty string. Leave whitespace-only references out. Show entry ID and the original "
        "reference in ascending ID order.",
        ("entry_id", "reference"), ((1110, None), (1115, ""), (1118, ""), (1128, None), (1131, "")),
        "SELECT entry_id, reference FROM ledger WHERE posted_at >= '2026-06-01' AND posted_at < '2026-07-01' "
        "AND (reference IS NULL OR reference='') ORDER BY entry_id",
    )
    yield Task(
        "close-channels", "route",
        "Break down November 2026 orders by sales channel. Show each channel, its order count, "
        "the count with a known total and the sum of known totals. If a channel has no known "
        "totals, keep the sum null. Sort by channel.",
        ("channel", "orders_placed", "priced", "revenue"),
        (("phone", 2, 0, None), ("shop", 2, 2, 35), ("web", 2, 2, 121)),
        "SELECT channel, COUNT(*) AS orders_placed, COUNT(total_amount) AS priced, SUM(total_amount) AS revenue "
        "FROM orders WHERE order_date >= '2026-11-01' AND order_date < '2026-12-01' "
        "GROUP BY channel ORDER BY channel", alias="west",
    )
    unpriced = Task(
        "close-unpriced", "orders",
        "Which orders from the 'web' channel in November 2026 still have an unknown total? "
        "A recorded zero is a known total. List the order ID and timestamp in ascending ID order.",
        ("id", "order_date"), (),
        "SELECT id, order_date FROM orders WHERE channel='web' AND total_amount IS NULL "
        "AND order_date >= '2026-11-01' AND order_date < '2026-12-01' ORDER BY id",
    )
    yield unpriced
    yield replace(unpriced, name="close-denied", rows=None)
    yield Task(
        "close-gap", "orders",
        "Give me one line for October 2026 with the order count and the lowest and highest "
        "known order totals. Leave each extreme null when there is no known value.",
        ("order_count", "lowest", "highest"), ((0, None, None),),
        "SELECT COUNT(*) AS order_count, MIN(total_amount) AS lowest, MAX(total_amount) AS highest "
        "FROM orders WHERE order_date >= '2026-10-01' AND order_date < '2026-11-01'",
    )
    yield Task(
        "close-daily", "daily",
        "For the December 2026 close, give one row per day with orders, earliest first. "
        "Show the date, count of all orders, revenue and average order value. Use known amounts "
        "for revenue and average, rounding the average to two decimal places. For days with no "
        "known amounts, show zero revenue and a null average.",
        DAILY, (("2026-12-01", 3, 149, 74.5), ("2026-12-22", 1, 0, None), ("2026-12-31", 1, 0, 0.0)),
        month=12,
    )
    monthly = Task(
        "close-month", "sales",
        "Use only the registered SQLite monthly sales report for November 2026. "
        "I need the entire report, with the original date, order count, revenue and average "
        "order value for each day in ascending date order. A partial month is unusable.",
        DAILY, (("2026-11-01", 3, 181, 90.5), ("2026-11-03", 1, 0, None),
                ("2026-11-04", 1, 0, 0.0), ("2026-11-30", 1, -25, -25.0)), month=11,
    )
    yield monthly
    yield replace(monthly, name="close-partial", rows=None)


TASKS = {task.name: task for task in _tasks()}


_RENTALS = """
    CREATE TABLE rentals(rental_id INTEGER PRIMARY KEY, branch TEXT, checked_out_at TEXT, returned_at TEXT);
    INSERT INTO rentals VALUES
        (710,'Harbor','2026-05-28 17:00:00',NULL),
        (712,'Harbor','2026-06-05 11:10:00','2026-07-01 00:00:01'),
        (717,'Harbor','2026-06-05 11:10:00',NULL),
        (718,'Harbor','2026-06-30 20:00:00','2026-07-01 00:00:00'),
        (721,'Harbor','2026-07-01 00:00:00',NULL),
        (723,'Harbor','2026-07-01 00:00:01',NULL),
        (725,'Mill','2026-06-02 09:15:00',NULL),
        (731,'Mill','2026-06-29 15:00:00','2026-06-30 19:30:00'),
        (736,'Ridge','2026-06-15 00:00:00',NULL),
        (742,'Harbor','2026-06-24 11:00:00','2026-06-29 00:00:00'),
        (745,'Harbor','2026-06-30 23:59:59',NULL);
"""
_PAYMENTS = """
    CREATE TABLE payments(payment_id INTEGER PRIMARY KEY, rental_id INTEGER REFERENCES rentals,
                          posted_at TEXT, state TEXT, cents INTEGER);
    INSERT INTO payments VALUES
        (1,710,'2026-05-31 23:59:59','settled',5000),
        (2,710,'2026-06-01 00:00:00','settled',800),
        (3,710,'2026-06-18 11:00:00','settled',800),
        (4,710,'2026-06-30 23:59:59','settled',-225),
        (5,710,'2026-06-20 12:00:00','pending',700),
        (6,710,'2026-07-01 00:00:00','settled',-100),
        (7,712,'2026-06-05 12:00:00','settled',900),
        (8,712,'2026-06-19 14:00:00','settled',-100),
        (9,717,'2026-06-05 12:00:00','settled',0),
        (10,718,'2026-06-30 20:30:00','settled',2000),
        (11,725,'2026-06-02 11:00:00','settled',1200),
        (12,731,'2026-06-29 15:00:00','settled',-200),
        (13,736,'2026-06-15 16:00:00','pending',300),
        (14,745,'2026-07-01 09:00:00','settled',800);
"""
_LEDGER = """
    CREATE TABLE ledger(entry_id INTEGER PRIMARY KEY, posted_at TEXT, kind TEXT, cents INTEGER,
                        reverses_id INTEGER REFERENCES ledger, reference TEXT);
    INSERT INTO ledger VALUES
        (1101,'2026-05-27 15:00:00','sale',1600,NULL,'N4'),
        (1102,'2026-05-29 15:00:00','refund',-320,NULL,'M7'),
        (1104,'2026-05-31 23:59:59','refund',-120,NULL,NULL),
        (1110,'2026-06-01 00:00:00','refund',-145,NULL,NULL),
        (1113,'2026-06-02 10:00:00','reversal',320,1102,'M7'),
        (1115,'2026-06-05 13:10:01','fee',-75,NULL,''),
        (1118,'2026-06-15 12:00:00','refund',-260,NULL,''),
        (1120,'2026-06-20 11:14:02','sale',650,NULL,' '),
        (1122,'2026-06-23 09:00:00','reversal',-1600,1101,'N4'),
        (1128,'2026-06-26 10:45:34','reversal',260,1118,NULL),
        (1130,'2026-06-29 15:40:00','refund',-145,NULL,'M8'),
        (1131,'2026-06-30 23:59:59','reversal',120,1104,''),
        (1133,'2026-07-01 00:00:00','reversal',145,1110,'M8'),
        (1135,'2026-07-01 00:00:00','refund',-500,NULL,'M9');
"""
_ORDERS = """
    CREATE TABLE orders(id INTEGER PRIMARY KEY, order_date TEXT, total_amount INTEGER, channel TEXT);
    INSERT INTO orders VALUES
        (301,'2026-09-30 23:59:59',9999,'shop'),
        (303,'2026-11-01 00:00:00',121,'web'),
        (304,'2026-11-01 14:45:00',60,'shop'),
        (305,'2026-11-01 14:45:00',NULL,'phone'),
        (307,'2026-11-03 11:53:00',NULL,'phone'),
        (308,'2026-11-04 12:12:00',0,'web'),
        (309,'2026-11-30 23:59:59',-25,'shop'),
        (310,'2026-12-01 00:00:00',NULL,'web'),
        (311,'2026-12-01 17:00:00',39,'web'),
        (312,'2026-12-01 18:00:00',110,'phone'),
        (315,'2026-12-22 18:00:00',NULL,'phone'),
        (317,'2026-12-31 23:59:59',0,'shop'),
        (319,'2027-01-01 00:00:00',3333,'web');
"""


def create_fixture(directory: Path, task: Task) -> Path:
    """Each trial gets its own read-only connection policy and database copies."""
    skills = directory / "skills"
    skills.mkdir()
    grants = ["orders"]
    for alias in (("east", "west") if task.family == "route" else ("demo",)):
        with closing(sqlite3.connect(directory / f"{alias}.db")) as db, db:
            if task.family in {"time", "payments"}:
                db.executescript(_RENTALS)
                grants = ["rentals"]
                if task.family == "payments":
                    db.executescript(_PAYMENTS)
                    grants.append("payments")
                if task.name == "close-cash-adjusted":
                    db.execute("UPDATE payments SET cents=625 WHERE payment_id=3")
            elif task.family == "ledger":
                db.executescript(_LEDGER)
                grants = ["ledger"]
            else:
                db.executescript(_ORDERS)
                if alias == "east":
                    db.execute("UPDATE orders SET total_amount=99 WHERE id=305")
                if task.name == "close-denied":
                    grants = []
    if task.month:
        (skills / MONTHLY).mkdir()
        for file in ("query.sql", "skill_def.md"):
            (skills / MONTHLY / file).write_bytes((ROOT / "skills" / MONTHLY / file).read_bytes())
    return _write_config(directory, task, grants, limit=2 if task.name == "close-partial" else 100)
