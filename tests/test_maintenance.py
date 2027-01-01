"""A maintenance client can submit approved reports, but cannot approve its own work."""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from contextlib import closing

import pytest

from sql_safety_executor.cli import main
from sql_safety_executor.maintenance.bundle import Change, Rejected
from sql_safety_executor.maintenance.store import Workspace
from tests.test_single_config import INTRO, SQLITE, MYSQL

# Include equality at two thresholds, a real zero, an unknown and a refund.
AMOUNTS = (100, 101, 0, None, 130, -25)


@pytest.fixture
def source(tmp_path):
    with closing(sqlite3.connect(tmp_path / "reports.db")) as db, db:
        db.execute("create table orders(order_id integer primary key, amount int)")
        db.executemany("insert into orders(amount) values(?)", [(v,) for v in AMOUNTS])
    source = tmp_path / "original.toml"
    source.write_text(INTRO + SQLITE)
    return source


@pytest.fixture
def space(tmp_path, source):
    env = Workspace(tmp_path / "workspace")
    env.create(source)
    return env


def create(**overrides):
    report = dict(name="daily-count", description="Count orders with a known amount above the threshold",
                  params={"floor": {"type": "int", "required": True}},
                  sql="SELECT COUNT(*) AS orders FROM orders WHERE amount > :floor")
    return {"operation": "create", "report": {**report, **overrides}}


def test_no_implicit_publish_or_outdated_approval(space, source):
    current = space.status()["revision"]
    proposal = space.propose(current, Change.model_validate(create()))
    other = space.propose(current, Change(operation="configure", settings={"result_rows": 10}))
    assert not space.status()["reports"] and source.read_text() == INTRO + SQLITE
    assert "SELECT COUNT" in space.review(proposal["id"])["diff"]
    with pytest.raises(Rejected, match="approval_required"):
        space.publish(proposal["id"])
    space.approve(proposal["id"])
    space.approve(other["id"])
    space.revoke(other["id"])
    with pytest.raises(Rejected, match="approval_required"):
        space.publish(other["id"])
    space.approve(other["id"])
    head = space.publish(proposal["id"])
    assert head["restart_required"] and head["running_host"] == "unverified"
    assert space.status("daily-count")["report"]["sql"] == create()["report"]["sql"]
    with pytest.raises(Rejected, match="stale_revision"):
        space.publish(other["id"])
    with pytest.raises(Rejected, match="stale_revision"):
        space.rollback(current)
    rollback = space.rollback(head["revision"])
    assert rollback["revision"] != current and space.status()["reports"] == []
    with pytest.raises(Rejected, match="stale_revision"):
        space.publish(proposal["id"])


@pytest.mark.parametrize("operation,fields", [
    ("configure", {"settings": {"result_rows": 0}}),
    ("configure", {"settings": {"apps_enabled": 1}}),
    ("configure", {"settings": {"read": {"mode": "all"}}}),
    ("configure", {"settings": {"query_seconds": 121}}),
    ("configure", {"settings": {"result_rows": 10}, "report": create()["report"]}),
    ("edit", {"report": create()["report"]}),
    ("create", {"report": create(sql="SELECT * FROM orders")["report"]}),
    ("create", {"report": create(params={}, sql="SELECT * FROM customers")["report"]}),
    ("create", {"report": create(params={}, sql="DELETE FROM orders")["report"]}),
    ("create", {"report": create(type="mutation")["report"]}),
    ("create", {"report": create(ui={"html": "label"})["report"]}),
    ("create", {"report": create(name="./other")["report"]}),
])
def test_invalid_proposals_leave_no_selected_changes(space, operation, fields):
    current = space.status()
    with pytest.raises(ValueError):
        space.propose(current["revision"], Change.model_validate({"operation": operation, **fields}))
    assert current == space.status() and not list((space.root / "proposals").iterdir())


@pytest.mark.parametrize("file", ["skills/secret", "server.toml", "manifest.json", "skills/daily-count/query.sql"])
def test_changed_candidate_cannot_be_activated(space, file):
    before = space.status()
    item = space.propose(before["revision"], Change.model_validate(create()))
    space.approve(item["id"])
    target = space.root / "versions" / item["candidate"] / file
    target.write_text("stale edit\n")
    with pytest.raises(Rejected):
        space.publish(item["id"])
    assert space.status() == before


def test_only_import_a_compact_read_only_allowlist(tmp_path):
    for i, entry in enumerate([
        INTRO + SQLITE + "mutation.enabled=true",
        INTRO + SQLITE + "[skills]\nenabled=false\n",
        INTRO + SQLITE.replace("allowlist", "all").replace('read.tables=["orders"]', ""),
        INTRO + MYSQL.replace('env="ONLY_FOR_TEST"', 'value="private_sample"'),
    ]):
        path = tmp_path / "input.toml"
        path.write_text(entry)
        directory = tmp_path / str(i)
        with pytest.raises(Rejected):
            Workspace(directory).create(path)
        assert not directory.exists()


def test_mysql_environment_reference_survives_without_persisting_the_value(tmp_path, monkeypatch):
    monkeypatch.setenv("ONLY_FOR_TEST", "private_sample")
    path = tmp_path / "input.toml"
    path.write_text(INTRO + MYSQL + 'read.mode="allowlist"\nread.tables=["orders"]\n')
    env = Workspace(tmp_path / "mysql")
    env.create(path)
    status = env.status()
    assert status["alias"] == "east" and "ONLY_FOR_TEST" not in json.dumps(status)
    assert all("private_sample" not in x.read_text() for x in env.root.rglob("*") if x.is_file())
    assert env.active().password_refs["east"] == ("env", "ONLY_FOR_TEST")


def test_operator_preview_and_edit_only_use_candidate(space, capsys, tmp_path):
    def invoke(*args):
        assert main(["maintenance", *args, "--dir", space.root.as_posix()]) == 0
        return json.loads(capsys.readouterr().out)

    for action, sql, checks in [
        ("create", create()["report"]["sql"], {100: 2, 130: 0, 0: 3}),
        ("edit", "SELECT COUNT(*) AS orders FROM orders WHERE amount >= :floor", {100: 3, 130: 1, 0: 4}),
    ]:
        item = create(sql=sql, description="报表 --- 说明")
        item["operation"] = action
        path = tmp_path / "change.json"
        path.write_text(json.dumps(item))
        revision = invoke("status")["revision"]
        identifier = invoke("propose", "--input", str(path), "--expected", revision)["id"]
        params = tmp_path / "params.json"
        for floor, expected in checks.items():
            known = (v for v in AMOUNTS if v is not None)
            assert sum(v > floor if action == "create" else v >= floor for v in known) == expected
            params.write_text(json.dumps({"floor": floor}))
            trial = invoke("test", "--id", identifier, "--params", str(params))
            assert trial["result"]["data"] == [{"orders": expected}] and not trial["published"]
        assert invoke("status")["revision"] == revision
        invoke("approve", "--id", identifier)
        invoke("publish", "--id", identifier)
        assert invoke("status")["revision"] != revision


@pytest.mark.parametrize("sql,code,expected", [
    ("SELECT cost FROM orders", 2, {"success": False, "error_code": "unknown_column"}),
    ("SELECT amount FROM orders ORDER BY order_id", 2,
     {"success": True, "truncated": True, "total_rows": 6, "row_count": 2,
      "data": [{"amount": 100}, {"amount": 101}]}),
    ("SELECT amount FROM orders WHERE amount > 130", 0,
     {"success": True, "truncated": False, "row_count": 0, "data": []}),
    ("SELECT COUNT(*) AS n FROM orders WHERE amount > 130", 0,
     {"success": True, "truncated": False, "row_count": 1, "data": [{"n": 0}]}),
    ("SELECT amount FROM orders WHERE amount > 100 ORDER BY amount", 0,
     {"success": True, "truncated": False, "row_count": 2, "data": [{"amount": 101}, {"amount": 130}]}),
])
def test_preview_exit_status_requires_complete_receipt(space, capsys, sql, code, expected):
    settings = Change(operation="configure", settings={"result_rows": 2})
    key = space.propose(space.status()["revision"], settings)["id"]
    space.approve(key)
    space.publish(key)
    before = space.status()
    report = Change.model_validate(create(sql=sql, params={}))
    draft = space.propose(before["revision"], report)["id"]

    actual = main(["maintenance", "test", "--dir", str(space.root), "--id", draft])
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["id"] == draft and receipt["published"] is False
    assert {k: receipt["result"][k] for k in expected} == expected
    assert actual == code
    assert space.status() == before
    with pytest.raises(Rejected, match="approval_required"):
        space.publish(draft)


def test_profile_settings_and_serialization_guard(space):
    original = space.status()
    change = Change.model_validate({"operation": "configure", "settings": {
        "result_rows": 15, "result_chars": 500, "query_seconds": 10, "apps_enabled": True}})
    proposal = space.propose(original["revision"], change)
    space.approve(proposal["id"])
    with space._writer(), pytest.raises(Rejected, match="busy"):
        space.publish(proposal["id"])
    space.publish(proposal["id"])
    status = space.status()
    assert status["apps_enabled"] and status["result_rows"] == 15 and status["result_chars"] == 500
    assert status["query_seconds"] == 10 and status["tables"] == original["tables"]
    assert not space.active().skills.publication_enabled("query")


@pytest.fixture
def client(space):
    from sql_safety_executor.mcp.bootstrap import prepare_framework
    prepare_framework()
    from fastmcp import Client
    from fastmcp.client.transports import StdioTransport

    def client(*args):
        env = {k: os.environ[k] for k in ("LD_LIBRARY_PATH",) if k in os.environ}
        return Client(StdioTransport(command=sys.executable, args=["-BI", "-m", "sql_safety_executor",
                                                                   *args, str(space.root)], env=env,
                                     cwd=str(space.root.parent)), timeout=60)

    return client


async def test_stdio_preview_approval_publish_and_restart(space, client):
    def contents():
        return {path.relative_to(space.root): path.read_bytes() if path.is_file() else None
                for path in space.root.rglob("*")}

    async with client("maintenance", "serve", "--dir") as admin, client("serve", "--workspace") as live:
        tools = await admin.list_tools()
        admin_tools = {tool.name for tool in tools}
        assert admin_tools == {"inspect_workspace", "propose_change", "publish_approved_change"}
        # Check what the client actually receives. Some clients prompt even on
        # inspection if the read-only annotation is absent.
        assert {
            tool.name: (a.read_only_hint, a.destructive_hint, a.idempotent_hint, a.open_world_hint)
            for tool in tools if (a := tool.annotations) is not None
        } == {
            "inspect_workspace": (True, False, True, False),
            "propose_change": (False, False, False, False),
            "publish_approved_change": (False, True, False, False),
        }
        before = contents()
        status = (await admin.call_tool("inspect_workspace", {})).structured_content
        assert status["reports"] == [] and contents() == before
        request = {"expected": status["revision"], "change": create()}
        result = (await admin.call_tool("propose_change", request)).structured_content
        args = {"proposal_id": result["id"]}
        assert (await admin.call_tool("publish_approved_change", args, raise_on_error=False)).is_error
        assert (await space.preview(result["id"], {"floor": 0}))["result"]["data"] == [{"orders": 3}]
        space.approve(result["id"])
        published = (await admin.call_tool("publish_approved_change", args)).structured_content
        assert published["restart_required"]
        before = contents()
        current = (await admin.call_tool("inspect_workspace", {"report_name": "daily-count"})).structured_content
        assert current["report"]["sql"] == create()["report"]["sql"]
        assert contents() == before
        assert not (admin_tools | {"reload_skills"}) & {tool.name for tool in await live.list_tools()}
        execute = {"skill_name": "daily-count", "params": {"floor": 100}}
        assert (await live.call_tool("execute_query_skill", execute, raise_on_error=False)).is_error
        async with client("serve", "--workspace") as updated:
            response = await updated.call_tool("execute_query_skill", execute)
            assert response.structured_content["data"] == [{"orders": 2}]
        space.rollback(published["revision"])
        assert space.status()["reports"] == []


async def test_row_limit_publication_and_rollback_only_affect_new_readers(space, client):
    pairs = [{"a": a, "b": b} for a in range(1, 7) for b in range(1, 7)]

    async def check(reader, rows):
        sql = ("SELECT a.order_id AS a, b.order_id AS b FROM orders a "
               "CROSS JOIN orders b ORDER BY a.order_id, b.order_id")
        reply = (await reader.call_tool("query", {"connection_id": "west", "sql": sql})).structured_content
        assert reply["data"] == pairs[:rows]
        assert reply["row_count"] == rows and reply["total_rows"] == 36
        assert reply["truncated"] == (rows < 36)

    async with client("serve", "--workspace") as initial:
        await check(initial, 36)
        change = Change(operation="configure", settings={"result_rows": 25})
        key = space.propose(space.status()["revision"], change)["id"]
        space.approve(key)
        published = space.publish(key)
        await check(initial, 36)
    async with client("serve", "--workspace") as limited:
        await check(limited, 25)
        space.rollback(published["revision"])
        await check(limited, 25)
    async with client("serve", "--workspace") as restored:
        await check(restored, 36)


def test_display_sql_edits_as_separate_lines_without_a_final_line_break(space):
    first = space.propose(space.status()["revision"], Change.model_validate(create()))
    space.approve(first["id"])
    head = space.publish(first["id"])
    changed = create(sql="SELECT COUNT(*) AS orders FROM orders WHERE amount >= :floor")
    changed["operation"] = "edit"
    changed["report"]["description"] = "Threshold --- inclusive"
    edit = space.propose(head["revision"], Change.model_validate(changed))
    lines = space.review(edit["id"])["diff"].splitlines()
    assert "-" + create()["report"]["sql"] in lines
    assert "+" + changed["report"]["sql"] in lines
    assert lines.count("\\ No newline at end of file") == 2


@pytest.mark.parametrize("patch", [
    {"name": "con"}, {"name": "com1"}, {"name": "nul"},
    {"description": "altered\u0085line"},
])
def test_review_must_survive_filesystem_and_yaml_conversion(space, patch):
    with pytest.raises((Rejected, ValueError)):
        space.propose(space.status()["revision"], Change.model_validate(create(**patch)))
    assert not space.status()["reports"]


def test_publish_checks_the_approval_window_and_requires_review_after_expiry(space, monkeypatch):
    from sql_safety_executor.maintenance import store
    before = space.status()["revision"]
    item = space.propose(before, Change.model_validate(create()))["id"]
    for bad in [0, -1, 1441, True]:
        with pytest.raises(Rejected, match="invalid_approval_duration"):
            space.approve(item, bad)
    monkeypatch.setattr(store, "_now", lambda: "2027-01-02T00:00:00+00:00")
    assert space.approve(item, 10)["expires"] == "2027-01-02T00:10:00+00:00"
    for when in ("2027-01-01T23:59:00+00:00", "2027-01-02T00:10:00+00:00"):
        monkeypatch.setattr(store, "_now", lambda: when)
        with pytest.raises(Rejected, match="expired"):
            space.publish(item)
        assert space.status()["revision"] == before
    space.revoke(item)
    space.approve(item)
    assert space.publish(item)["revision"] != before
