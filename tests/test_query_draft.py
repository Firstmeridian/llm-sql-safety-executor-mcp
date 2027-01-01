"""The review workflow receives only two text files and a disposable demo."""
from hashlib import sha256
import json
from pathlib import Path

import pytest

from scripts.validation import query_draft as draft
from sql_safety_executor.core.runtime import GatewayRuntime
from sql_safety_executor.skills import catalog, tools


def run(capsys, path, action="check", *, error=None):
    status = draft.main([action, "--dir", str(path)])
    body = json.loads(capsys.readouterr().out)
    assert status == int(error is not None) and body["success"] is (error is None)
    assert body.get("error_code") == error and body["published"] is False
    assert body["format_version"] == 1 and body["skill"] == draft.setup.MONTHLY
    return body


@pytest.fixture
def proposal(tmp_path, capsys):
    path = tmp_path / "草案 copy"
    run(capsys, path, "start")
    assert draft.snapshot(path) == draft.baseline()
    return path


def test_new_directory_only_and_no_replacement(proposal, tmp_path, capsys):
    empty = tmp_path / "empty"
    empty.mkdir()
    run(capsys, empty, "start", error="destination_exists")
    assert not list(empty.iterdir())
    (proposal / "query.sql").write_bytes(b"work in progress")
    run(capsys, proposal, "start", error="destination_exists")
    assert (proposal / "query.sql").read_bytes() == b"work in progress"


def test_check_uses_only_an_isolated_demo_and_the_actual_skill_handler(proposal, capsys, monkeypatch):
    calls, locations = [], []
    original = tools.execute_query_skill

    async def observe(runtime, name, params, ctx, *, connection_id):
        config = runtime.config
        target = config.connections[connection_id]
        db = Path(target.sqlite_database_path)
        assert db.is_file() and db.parent == config.path.parent and db.parent != proposal
        assert target.policy.allowed_tables == {"orders"} and target.query_timeout_seconds == 1
        assert config.server.limits.result_rows == 5 and not config.skills.publication_enabled("query")
        assert runtime.catalog_revision == 0 and name == draft.setup.MONTHLY
        locations.append(db)
        calls.append(params)
        return await original(runtime, name, params, ctx, connection_id=connection_id)

    monkeypatch.setattr(tools, "execute_query_skill", observe)
    monkeypatch.setattr(GatewayRuntime, "reload_skills", lambda *_: pytest.fail("unexpected publication"))
    monkeypatch.setattr(catalog, "_load_mutation_class", lambda *_: pytest.fail("unexpected Python load"))
    result = run(capsys, proposal)
    assert result["changed_files"] == [] and result["running_host"] == "unverified"
    assert result["rows_by_month"] == {"2026-01": 5, "2026-02": 0, "2026-12": 4, "2027-01": 1, "2028-02": 1}
    assert result["invalid_inputs_rejected"] == 8 and len(calls) == 13
    assert len(set(locations)) == 1 and not locations[0].parent.exists()
    assert draft.snapshot(proposal) == draft.baseline()


def test_reviewable_revision_and_checks_bind_the_same_files(proposal, capsys):
    for name, old, new in [("skill_def.md", b'version: "1.0"', b'version: "1.1"'),
                           ("query.sql", b"COUNT(*)", b"COUNT(id)")]:
        path = proposal / name
        path.write_bytes(path.read_bytes().replace(old, new))
    changed = draft.snapshot(proposal)
    assert draft.main(["diff", "--dir", str(proposal)]) == 0
    diff = capsys.readouterr().out
    assert '-version: "1.0"' in diff and '+version: "1.1"' in diff
    assert "-    COUNT(*)" in diff and "+    COUNT(id)" in diff
    body = run(capsys, proposal)
    assert "COUNT(id)" not in json.dumps(body) and body["changed_files"] == list(draft.FILES)
    for name in draft.FILES:
        digest = sha256(changed[name]).hexdigest()
        assert body["sha256"][name]["draft"] == digest and digest in diff
    assert changed == draft.snapshot(proposal)


@pytest.mark.parametrize(("old", "new", "code"), [
    ("type: query", "type: mutation", "invalid_definition"),
    # The demo now has Query-only presentation metadata.
    ("type: query\nsource: query.sql", "type: mutation\nsource: mutation.py", "invalid_definition"),
    ("source: query.sql", "source: ../query.sql", "invalid_definition"),
    ("connection_ids: [demo]", "connection_ids: [elsewhere]", "report_contract"),
    ("max: 12", "max: 13", "parameter_contract"),
    ("required: true", "required: false", "parameter_contract"),
    ("type: int", "type: str", "invalid_definition"),
])
def test_rejects_out_of_contract_declarations_before_discovery(proposal, capsys, monkeypatch, old, new, code):
    path = proposal / "skill_def.md"
    path.write_text(path.read_text().replace(old, new))
    monkeypatch.setattr(catalog.SkillCatalog, "discover", lambda *a, **kw: pytest.fail("discovered candidate"))
    run(capsys, proposal, error=code)


def test_structurally_valid_mutation_still_fails_the_query_only_contract(proposal, capsys):
    path = proposal / "skill_def.md"
    source = path.read_text()
    source = source[:source.index("\nui:")] + source[source.index("\nparams:"):]
    source = source.replace("type: query\nsource: query.sql", "type: mutation\nsource: mutation.py")
    path.write_text(source)
    run(capsys, proposal, error="report_contract")


@pytest.mark.parametrize(("old", "new", "code", "period"), [
    ("FROM orders", "FROM another_table", "single_orders_read_required", None),
    ("FROM orders", "FROM orders CROSS JOIN orders o", "single_orders_read_required", None),
    (":year", "2026", "sql_parameters", None),
    ("AS order_count", "AS qty", "columns", "2026-01"),
    ("COUNT(*)", "CAST(COUNT(*) AS REAL)", "columns", "2026-01"),
    ("COUNT(*)", "COUNT(total_amount)", "rows", "2026-12"),
    ("COALESCE(SUM(total_amount), 0)", "SUM(total_amount)", "rows", "2026-12"),
    ("AVG(total_amount)", "AVG(COALESCE(total_amount,0))", "rows", "2026-12"),
    ("order_date >=", "order_date >", "rows", "2026-12"),
    ("order_date <", "order_date <=", "rows", "2026-12"),
    ("WHERE order_date", "WHERE :year > 0 AND :month > 0 OR order_date", "truncated", "2026-01"),
    ("ORDER BY date ASC", "ORDER BY date DESC", "rows", "2026-01"),
])
def test_wrong_queries_fail_review(proposal, capsys, old, new, code, period):
    path = proposal / "query.sql"
    path.write_text(path.read_text().replace(old, new))
    assert run(capsys, proposal, error=code)["period"] == period


def test_extra_files_and_malformed_sources_are_not_loaded(proposal, capsys):
    for name in ("connections.toml", "mutation.py"):
        extra = proposal / name
        extra.write_text("private test data")
        run(capsys, proposal, error="two_files_required")
        extra.unlink()
    path = proposal / "query.sql"
    path.write_bytes(b"x" * (draft.MAX_BYTES + 1))
    run(capsys, proposal, error="invalid_file_size_or_content")
    path.write_bytes(b"\xff")
    run(capsys, proposal, error="utf8_required")


def test_linked_files_and_directories_are_refused(proposal, tmp_path, capsys):
    outside = tmp_path / "outside.sql"
    path = proposal / "query.sql"
    path.rename(outside)
    link = tmp_path / "draft-link"
    try:
        link.symlink_to(proposal, target_is_directory=True)
        path.symlink_to(outside)
    except OSError:
        pytest.skip("Symlinks are unavailable")
    run(capsys, link, error="two_files_required")
    run(capsys, proposal, error="regular_files_required")
    assert outside.read_bytes() == draft.baseline()["query.sql"]
