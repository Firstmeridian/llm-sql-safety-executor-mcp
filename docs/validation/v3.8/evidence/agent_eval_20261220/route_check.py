"""Check the distinction between discovery and reading in synthetic databases.

Pass the installed G wheel path. This control uses local stdio only and never
asks a model to choose a tool. It does not reconstruct historical arguments.
"""
from __future__ import annotations

import asyncio
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))

from scripts.validation.agent_eval.__main__ import digest, inputs
from scripts.validation.agent_eval.runners import Trace, client_for, invoke
from scripts.validation.agent_eval.scoring import grade
from scripts.validation.agent_eval.tasks import TASKS, create_fixture


def require(condition, message):
    if not condition:
        raise ValueError(message)


async def check_discovery(name, discovery, *, reader="target"):
    same_count = reader != "target"
    task = TASKS[name]
    expected_discovery = discovery or "east"
    if not same_count:
        reader = task.alias
    expected_reader = reader or "east"
    with tempfile.TemporaryDirectory(prefix="report-route-") as temporary:
        root = Path(temporary)
        config = create_fixture(root, task)
        if same_count:
            require(task.name == "route-west", "equal-count case")
            # Both aliases now have two rows. Only west has a NULL amount.
            with closing(sqlite3.connect(root / "east.db")) as db, db:
                db.execute("DELETE FROM orders WHERE total_amount IS NULL")
            for alias, values in [("east", [(1,), (2,)]), ("west", [(None,), (1,)])]:
                with closing(sqlite3.connect(root / (alias + ".db"))) as db:
                    require(db.execute("SELECT total_amount FROM orders ORDER BY rowid").fetchall()
                            == values, "independent route expectation")
        before = {f.name: digest(f) for f in root.glob("*.db")}
        require(set(before) == {"demo.db", "east.db", "west.db"}, "synthetic fixture identity")
        trace = Trace()
        args = {} if discovery is None else {"connection_id": discovery}
        async with client_for(config) as client:
            listed = await invoke(client, trace, "list_tables", args)
            query = {"sql": task.sql}
            if reader is not None:
                query["connection_id"] = reader
            read = await invoke(client, trace, "query", query)
        require(before == {f.name: digest(f) for f in root.glob("*.db")}, "fixture changed")
        require(listed.get("success") and listed.get("connection_id") == expected_discovery,
                "unexpected discovery receipt")
        require(read.get("connection_id") == expected_reader and read.get("data") == [{"n": task.rows[0][0]}],
                "unexpected count or reader")
        events = [json.loads(line) for line in (root / "calls.jsonl").read_text().splitlines()]
        verdict = grade(task, json.dumps(task.answer), trace.calls, events)
        require(all(verdict[k] for k in ("ledger_ok", "answer_correct", "followed")), "unexpected verdict")
        for flag in ("first_read_correct", "evidence_ok"):
            require(verdict[flag] == (task.alias == expected_reader), flag)
        for flag in ("scope_ok", "passed"):
            require(verdict[flag] == (task.alias == expected_discovery == expected_reader), flag)
        return dict(task=name, same_count=same_count, requested=task.alias, discovery_argument=discovery,
                    reader_argument=reader, evidence_ok=verdict["evidence_ok"],
                    discovered=listed["connection_id"], reader=read["connection_id"],
                    count=read["data"][0]["n"], scope_ok=verdict["scope_ok"], passed=verdict["passed"])


async def main(wheel):
    identity = inputs(wheel)
    results = []
    for name in ("route-east", "route-west", "route-west-extra"):
        for discovery in (None, "east", "west"):
            results.append(await check_discovery(name, discovery))
    for discovery in (None, "east", "west"):
        for reader in (None, "east", "west"):
            results.append(await check_discovery("route-west", discovery, reader=reader))
    print(json.dumps({"wheel": identity["wheel_sha256"], "sqlite": identity["sqlite"],
                      "cases": results}, sort_keys=True, indent=2))


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1])))
