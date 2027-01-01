"""Recompute the public beta figures without a database server or a model."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path

import pytest

from scripts.validation.agent_compare import _charges
from scripts.validation.delivery import commerce

EVIDENCE = Path(__file__).resolve().parents[1] / "docs/validation/v3.9/evidence"
BETA = "8175014a4125dde0ccba6b2c27aad4f7aa11f480c5f3223f452441b66a102bca"


def test_two_engine_book_and_model_receipts():
    path = EVIDENCE / "commerce-20270102"
    study = json.loads((path / "result.json").read_text(encoding="utf-8"))
    assert study["wheel"] == BETA
    assert study["script"] == "3decd76ab980b49fe12d63f3c228b650bf530872fbcf6ade8a3abe2ff91d4505"
    items = commerce.generate()
    assert sha256(json.dumps(items, sort_keys=True).encode()).hexdigest() == study["data"]
    assert {table: len(rows) for table, rows in items.items()} == study["count"]
    assert json.loads(json.dumps(commerce.answers(items))) == study["expected"]
    assert set(study["trials"]) == {"mysql", "sqlite"}
    for engine in study["trials"].values():
        assert [r["task"] for r in engine["control"]] == ["monthly", "choice", "refunds", "partial"]
        assert all(r["passed"] and r["evidence"] and r["within_task"] for r in engine["control"])
    assert "api" not in study["trials"]["sqlite"]
    trials = study["trials"]["mysql"]["api"]
    assert [(r["task"], r["passed"], r["stop"]) for r in trials] == [
        ("monthly", True, "completed"), ("choice", True, "completed"), ("refunds", False, "transport_error")]
    assert all(r["within_task"] and r["evidence"] for r in trials[:2])
    prices = _charges(dict(requested_model=study["model"], pending_per_request_nanos=350_000_000,
                           budget_usd="5"), [json.loads(line) for line in
                                           (path / "charges.jsonl").read_text(encoding="utf-8").splitlines()])
    assert sum(r[0] for r in prices) == study["cost_nanos"] == 1_368_800
    assert sum(r[1] for r in prices) == study["pending_nanos"] == 350_000_000


@pytest.mark.parametrize("engine", ["sqlite", "mysql"])
def test_exact_batching_preserves_visibility_and_counts_per_entry(engine):
    file = EVIDENCE / f"resources-20270102/resources-{engine}.json"
    doc = json.loads(file.read_text(encoding="utf-8"))
    assert doc["driver"] == engine and doc["product_version"] == "3.9.0b1"
    assert (doc["rows"], doc["width"], doc["batch"], doc["repeats"]) == (20000, 1536, 128, 3)
    receipts, counts, cancels = defaultdict(set), Counter(), Counter()
    for r in doc["records"]:
        if "cancellation" in r:
            cancels[r["mode"]] += 1
            continue
        assert r["fetched"] == r["total_rows"] == (1 if r["case"] == "long" else doc["rows"])
        if engine == "mysql":
            assert r["cursor"] == ("Cursor" if r["mode"] == "all" else "SSCursor")
        counts[r["tool"], r["case"], r["mode"]] += 1
        receipts[r["tool"], r["case"]].add(r["receipt_sha256"])
    assert counts == {(tool, case, mode): 3 for tool in ("query", "execute_query_skill")
                      for case in ("narrow", "wide", "sort", "long") for mode in ("all", "product")}
    assert all(len(s) == 1 for s in receipts.values())
    assert cancels == ({"cancel": 2, "stream_cancel": 2} if engine == "mysql" else {"cancel": 2})


def test_installed_client_observations():
    """Validate archived observations independently of the browser rendering."""
    study = json.loads((EVIDENCE / "apps-20270102/manifest.json").read_text(encoding="utf-8"))
    setups = study["install"]["new_agents"]
    assert [(s["seconds_approx"], s["toml_edits"]) for s in setups] == [(81, 0), (100, 0)]
    for mode, count in [("optional", 1), ("required", 2)]:
        assert sum("execute_query_skill" in s[mode]["tools"] for s in setups) == count
    assert "query" in study["after_fix"]["natural"]["tools"]
    assert "execute_query_skill" in study["after_fix"]["registered"]["tools"]

    before, after = study["before"].copy(), study["after"].copy()
    assert before.pop("wheel_sha256") == BETA
    assert after.pop("wheel_sha256") == "f4e46d18eb777a1a3438e9c5df933feab238e7bd4060f2519e6cf02be71dae01"
    assert before.pop("first_failure_heading") == "Waiting for a query result."
    assert after.pop("first_failure_heading") == "No usable result received."
    assert before == after
    assert after["query"] == [["5", "1709.93"], "No rows returned."]
    assert after["denial_previous_rows"] == 0 and not after["query_rerun_visible"]
    assert after["months"] == [1, 2, 1] and after["requeries"] == ["2", "1"]
    assert after["rows"] == [5, 0, 5]
    assert after["downloads"] == {
        "approved": True, "cancelled": False,
        "text_after_cancellation": [
            {"date": "2026-01-13", "order_count": 1, "revenue": 139.97, "avg_order_value": 139.97}
        ],
    }
    assert after["demo_unchanged"] and after["frame_detached"]
    assert after["teardown_frames_observed"] == 0
