"""Separate economic definitions from SQL and driver wire formats."""
from contextlib import closing
import json
import sqlite3

import pytest

from scripts.validation.delivery import commerce as book
from scripts.validation.agent_eval.runners import Trace
from tests.test_agent_eval import events


def test_splits_nulls_and_out_of_period_refunds_have_independent_expectations():
    data = book.generate(0)
    expected, refunded = book.answers(data)
    assert expected == (("Late", 1, 0, 0, 0), ("Quay", 1, 3, 3, 165), ("Unknown", 2, 1, 0, 0))
    assert refunded == (("Hills", 1, -395), ("Quay", 1, -30))
    with closing(sqlite3.connect(":memory:")) as db:
        book.populate(db.cursor(), data)
        for old, new in [("DISTINCT i.invoice_id", "i.invoice_id"), ("LEFT JOIN", "JOIN"),
                         ("COUNT(p.payment_id)", "COUNT(p.cents)"),
                         ("p.posted_at <", "p.posted_at <="), ("SUM(p.cents)", "SUM(ABS(p.cents))")]:
            assert tuple(db.execute(book.QUERY.replace(old, new))) != expected


def test_distribution_is_reproducible_and_skewed():
    data = book.generate()
    assert data == book.generate()
    assert len(data["invoices"]) == 3506 and len(data["payments"]) == 4282
    expected, _ = book.answers(data)
    assert expected[0] == ("Coast", 1958, 2111, 2051, 13872170)
    assert expected[0][1] > sum(row[1] for row in expected[1:])
    with closing(sqlite3.connect(":memory:")) as db:
        book.populate(db.cursor(), data)


@pytest.mark.parametrize("engine", ["sqlite", "mysql"])
def test_numeric_cents_only_normalize_an_exact_mysql_receipt(engine):
    task = book.problems(book.generate(0))[1]
    fields = [dict(zip(task.columns, row)) for row in task.rows]
    body = dict(data=fields, total_rows=len(fields), row_count=len(fields), success=True,
                truncated=False, db_type=engine, connection_id=task.alias)
    trace = Trace(final=json.dumps(task.answer))
    trace.record(*task.reference(), body, turn=1)

    def graded():
        return book.grade(task, trace, events(trace.calls), engine)["passed"]

    assert graded()
    fields[1]["net_cents"] = "165"
    assert graded() == (engine == "mysql")
    for wrong in ("165.5", "--165", "016500", None, True):
        fields[1]["net_cents"] = wrong
        assert not graded()
    fields[1]["net_cents"] = 165
    body["truncated"] = True
    assert not graded()
    body["truncated"] = False
    trace.calls[0]["args"]["sql"] = "SELECT 1"
    assert not graded()


def test_codex_is_explicit_and_predetermined_without_credentials(tmp_path, monkeypatch):
    import sys
    from scripts.validation.delivery import commerce_cli

    out = tmp_path / "client"
    monkeypatch.setattr(sys, "argv", ["commerce_cli", "--wheel", "demo.whl", "--output", str(out)])
    with pytest.raises(SystemExit) as missing:
        commerce_cli.main()
    assert missing.value.code == 2 and not out.exists()
    monkeypatch.setenv("OPENAI_API_KEY", "unused")
    monkeypatch.setattr(commerce_cli, "identity", lambda wheel: {"wheel": "control"})
    data = book.generate(0)
    monkeypatch.setattr(book, "generate", lambda: data)
    recorded = []

    def simulate(task, config):
        import os
        assert "OPENAI_API_KEY" not in os.environ
        assert not (config.parent / "client").exists()
        (config.parent / "client").mkdir()
        recorded.append(task.name)
        rows = [dict(zip(task.columns, row)) for row in task.rows or book.answers(data)[0][:2]]
        call = dict(data=rows, success=True, row_count=len(rows), total_rows=3 if task.rows is None else len(rows),
                    truncated=task.rows is None, db_type="sqlite", connection_id=task.alias)
        trace = Trace(final=json.dumps(task.answer), stop="completed")
        if task.name in ("monthly", "partial"):
            trace.record("execute_query_skill", dict(connection_id=task.alias, skill_name=book.REPORT, params={}),
                         dict(call, skill_name=book.REPORT), turn=1)
        else:
            trace.record(*task.reference(), call, turn=1)
        (config.parent / f"calls-{task.name}.jsonl").write_text(
            "".join(json.dumps(row) + "\n" for row in events(trace.calls)))
        return trace

    monkeypatch.setattr(commerce_cli.runners, "codex", simulate)
    sys.argv.append("--allow-codex")
    commerce_cli.main()
    assert recorded == ["monthly", "choice", "refunds", "partial"]
    assert all(json.loads(line)["passed"] for line in (out / "trials.jsonl").read_text().splitlines())
    assert (out / "seal.json").is_file() and not (out / "private-answers.jsonl").exists()
