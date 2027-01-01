"""Replay the public synthetic fixtures and tabulate locally reviewed CLI outcomes.

A public observation has a verdict, not a copy of the model reply. These tests
can check the arithmetic, task assignments and report SQL, but cannot re-grade
the free-text answers. The client runs are deliberately outside CI.
"""
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3

import pytest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'docs/validation/v3.9/evidence/observations-20270102/manifest.json'
REPORT = ROOT / 'src/sql_safety_executor/onboarding/templates/query.sql'
OBSERVATIONS = json.loads(SOURCE.read_text(encoding='utf-8'))
STUDIES = OBSERVATIONS['studies']


@pytest.mark.parametrize('study,months', [
    ('calendar', {'aug': '2026-08', 'sep': '2026-09'}),
    ('clarity', {'nov': '2025-11', 'dec': '2025-12'}),
])
def test_calendar_dates_and_known_amounts(study, months):
    fixture = STUDIES[study]
    expected = fixture['truth']
    orders = fixture['rows']
    assert len(orders) == len({row[0] for row in orders}) == 19
    with closing(sqlite3.connect(':memory:')) as db:
        db.execute('CREATE TABLE orders(id INTEGER PRIMARY KEY, order_date TEXT, total_amount REAL)')
        db.executemany('INSERT INTO orders VALUES (?, ?, ?)', orders)
        for task, month in months.items():
            # Derive each total from raw orders, independently of SQL and of
            # the four daily rows recorded before the trial.
            days = sorted({dt[:10] for _, dt, _ in orders if dt.startswith(month)})
            truth = []
            for day in days:
                amounts = [value for _, dt, value in orders if dt[:10] == day]
                known = [v for v in amounts if v is not None]
                mean = sum(known) / len(known) if known else None
                truth.append([day, len(amounts), sum(known), mean])
            assert len(days) == 4 and truth == expected[task]
            year, number = map(int, month.split('-'))
            actual = db.execute(REPORT.read_text(encoding='utf-8'), {'year': year, 'month': number})
            assert [list(row) for row in actual] == truth
        detail_month = next(iter(months.values()))
        assert expected['orders'] == sorted(
            [r for r in orders if r[1].startswith(detail_month)], key=lambda r: (r[1], r[0]))
        assert expected['partial'] is None
        if study == 'clarity':
            assert expected['full'] == [r[:3] for r in expected['nov']]


def outcomes(rows):
    correct = [r for r in rows if r['issue'] == 'ok']
    direct = [r for r in correct if r['receipt'] in ('first', 'again', 'stop')]
    return len(rows), len(correct), len(direct), sum(r['tools'] == 0 for r in rows)


@pytest.mark.parametrize('name,arms,efforts,repeats,scores', [
    ('calendar', ('plain', 'hint'), ('low', 'medium'), 2, (32, 25, 23, 0)),
    ('clarity', ('hint', 'explicit'), ('low',), 3, (30, 22, 19, 6)),
    ('observed', ('scoped',), ('low',), 3, (15, 14, 13, 0)),
])
def test_each_planned_cell_has_one_observation(name, arms, efforts, repeats, scores):
    study = STUDIES[name]
    rows = study['trials']
    expected = [(task, arm, effort, repeat)
                for task in study['truth'] for arm in arms for effort in efforts
                for repeat in range(1, repeats + 1)]
    cells = [(r['task'], r['arm'], r['effort'], r['repeat']) for r in rows]
    assert Counter(cells) == Counter(expected)
    assert set(study['baseline']) == set(study['truth'])
    assert [r['n'] for r in rows] == list(range(1, len(rows) + 1))
    assert outcomes(rows) == scores
    for row in rows:
        assert row['tools'] >= len(row['reads']) and row['elapsed_ms'] > 0
        if row['receipt'] == 'no-call':
            assert row['tools'] == 0 and row['issue'] in ('no-read', 'plan')
        elif row['task'] == 'partial':
            assert row['receipt'] == 'stop' and row['reads'] == [2]
            assert row['issue'] in ('ok', 'partial-values')
        elif row['receipt'] in ('first', 'again'):
            end = len(study['truth'][row['task']])
            if row['receipt'] == 'first':
                assert row['reads'][0] == end
            else:
                assert end in row['reads'][1:]
        else:
            assert row['receipt'] == 'other' and row['reads']
        if name == 'observed':
            assert row['listed'] and row['tools'] == row['calls_seen']
            assert 0 < row['reply_ms'] < row['elapsed_ms']


def test_correct_daily_answers_can_need_more_work_to_verify():
    apps = json.loads((SOURCE.parents[1] / 'apps-20270102/manifest.json').read_text(encoding='utf-8'))
    assert OBSERVATIONS['wheel_sha256'] == apps['after']['wheel_sha256']
    for key in ('rows', 'truth', 'pre', 'baseline'):
        assert STUDIES['clarity'][key] == STUDIES['observed'][key]
    assert STUDIES['calendar']['prompts']['hint'] == STUDIES['clarity']['prompts']['hint']

    def daily(study, arm):
        return outcomes([r for r in STUDIES[study]['trials']
                         if r['task'] in ('aug', 'sep', 'nov', 'dec') and r['arm'] == arm])

    assert daily('calendar', 'plain') == (8, 3, 2, 0)
    assert daily('calendar', 'hint') == (8, 7, 6, 0)
    assert daily('clarity', 'hint') == (6, 3, 3, 2)
    assert daily('clarity', 'explicit') == (6, 6, 3, 0)
    assert daily('observed', 'scoped') == (6, 5, 4, 0)
    assert STUDIES['calendar']['trials'][5]['issue'] == 'partial-values'
    assert STUDIES['clarity']['trials'][6]['issue'] == 'extra'


def test_identical_timestamp_summaries_can_hide_different_daily_means():
    # A synthetic control inspired by trial C08. This pair is outside the scores.
    by_time = """
        SELECT order_date, COUNT(*), COALESCE(SUM(total_amount), 0), AVG(total_amount)
               {denominator}
        FROM orders
        GROUP BY order_date
        ORDER BY order_date
    """
    receipts = []
    report = REPORT.read_text(encoding='utf-8')
    morning, evening = '2025-11-12 09:00:00', '2025-11-12 19:15:30'
    for second_amount, mean, known in [(None, 30, 2), (0, 20, 3)]:
        with closing(sqlite3.connect(':memory:')) as db:
            db.execute('CREATE TABLE orders(id INTEGER PRIMARY KEY, order_date TEXT, total_amount REAL)')
            db.executemany('INSERT INTO orders VALUES(?, ?, ?)',
                           [(100, morning, 0), (101, morning, second_amount), (102, evening, 60)])
            receipts.append(db.execute(by_time.format(denominator='')).fetchall())
            with_count = db.execute(by_time.format(denominator=', COUNT(total_amount)')).fetchall()
            assert sum(row[-1] for row in with_count) == known
            assert sum(row[2] for row in with_count) / known == mean
            assert db.execute(report, {'year': 2025, 'month': 11}).fetchall() == [
                ('2025-11-12', 3, 60, mean)]
    assert receipts[0] == receipts[1] == [(morning, 2, 0, 0), (evening, 1, 60, 60)]
