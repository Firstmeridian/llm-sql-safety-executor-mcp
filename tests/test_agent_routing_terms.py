"""The wording study is post-hoc and must not rewrite the baseline or other reports."""
import csv
from decimal import Decimal
import json
from pathlib import Path

import pytest

from scripts.validation import agent_routing_terms as terms
from tests.test_agent_routing_review import simulated


@pytest.fixture(autouse=True)
def historical_skill(monkeypatch):
    # This contrast substitutes exactly the alpha wording, down to its line break.
    monkeypatch.setattr(terms.study, "ROOT", terms.study.ROOT / "tests/fixtures/v390a1")


@pytest.mark.parametrize("name", terms.CASES)
def test_only_the_description_is_changed(tmp_path, name):
    before = {}
    config = terms.ORIGINAL(tmp_path, name)
    for path in tmp_path.rglob("*"):
        if path.is_file():
            before[path.relative_to(tmp_path)] = path.read_bytes()
    after = tmp_path / "altered"
    after.mkdir()
    assert terms.fixture(after, name).name == config.name
    files = {p.relative_to(after): p.read_bytes() for p in after.rglob("*") if p.is_file()}
    skill = Path("skills") / terms.study.MONTHLY / "skill_def.md"
    assert {k for k in before if before[k] != files[k]} == {skill}
    assert files.keys() == before.keys()
    body = files[skill].decode().replace("\r\n", "\n")
    assert body.replace(terms.EXPANDED, terms.BASE) == before[skill].decode().replace("\r\n", "\n")


@pytest.mark.parametrize("name", ("mixed-E", "partial-T"))
async def test_exposed_description_and_completion(tmp_path, name):
    from fastmcp import Client
    from sql_safety_executor import create_server, load_config

    config = terms.fixture(tmp_path, name)
    trace = terms.runners.Trace()
    task = terms.study.task_for(name)
    async with Client(create_server(load_config(config))) as client:
        listing = await terms.runners.invoke(client, trace, "list_skills", {"connection_id": "demo"})
        descriptions = {r["name"]: r["description"] for r in listing["skills"]}
        assert descriptions[terms.study.MONTHLY] == terms.EXPANDED
        if name == "mixed-E":
            assert "Only positive totals" in descriptions[terms.study.DECOY]
        detail = await terms.runners.invoke(client, trace, "get_skill_detail",
                                            {"connection_id": "demo", "skill_name": terms.study.MONTHLY})
        assert detail["skill"]["description"] == terms.EXPANDED
        result = await terms.runners.invoke(client, trace, *task.reference())
        limit = 2 if name == "partial-T" else 4
        assert result["truncated"] is (limit == 2)
        assert result["total_rows"] == 4 and result["row_count"] == limit
        assert result["data"] == [dict(zip(task.columns, r)) for r in terms.study.MIXED[:limit]]


def test_budget_includes_prior_pending_and_known_costs():
    data = {"trials": [{"reserved_nanos": 7000000000, "cost_nanos": 100000000}]}
    assert terms.cap(Decimal("0.9"), data) == Decimal("0.9")
    for amount in ("0.34999999", "NaN", "0.900000001", "8"):
        with pytest.raises(ValueError):
            terms.cap(Decimal(amount), data)


def test_offline_followup_checks_ten_pairs_and_prices(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(terms.runners, "post", lambda *_: pytest.fail("unexpected paid request"))
    baseline = tmp_path / "before"
    baseline.mkdir()
    simulated(baseline)
    original = terms.review.verify(baseline)
    directory = tmp_path / "after"
    directory.mkdir()
    price = terms.runners.PRICING[terms.study.LUNA].reserve_nanos
    meta = terms.identity(original, Decimal("1"))
    (directory / "protocol.json").write_text(json.dumps(meta))
    prior = terms.selected(original)
    # Synthetic API ledger is homogeneous. The first 20 requests match the
    # expected usage of these ten simulated two-request conversations.
    charges = (baseline / f"{terms.study.LUNA}.jsonl").read_text().splitlines()[:40]
    assert json.loads(charges[0])["reserved_nanos"] == price
    (directory / "charges.jsonl").write_text("\n".join(charges) + "\n")
    trials = directory / "trials.jsonl"
    records = [json.dumps(row) for _, row in prior]
    trials.write_text("\n".join(records) + "\n")
    values = terms.pairs(original, directory)
    (directory / "pairs.csv").write_text(values)
    parsed = list(csv.DictReader(values.splitlines()))
    assert len(parsed) == 10
    assert [int(p["reference"]) for p in parsed] == [4, 5, 9, 16, 26, 27, 31, 35, 39, 43]
    assert all(p["before_description"] != p["after_description"] == terms.EXPANDED for p in parsed)
    assert [p["after_reported"] for p in parsed if p["task"] == "partial-T"] == ["blocked"]
    args = ["--baseline", str(baseline), "--output", str(directory)]
    terms.main(args)
    (directory / "pairs.csv").write_text(values.replace("blocked", "empty", 1))
    with pytest.raises(ValueError, match="CSV"):
        terms.main(args)
    trials.write_text("\n".join(records[:-1]))
    with pytest.raises(ValueError, match="count"):
        terms.pairs(original, directory)
    trials.write_text("\n".join(records[::-1]))
    with pytest.raises(ValueError, match="order"):
        terms.pairs(original, directory)
    with pytest.raises(SystemExit):
        terms.main([*args, "--api"])
