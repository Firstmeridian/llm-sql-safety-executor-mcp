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

def test_commerce_followup_keeps_the_missing_request_separate():
    study = json.loads((EVIDENCE / "review-20270102/manifest.json").read_text(encoding="utf-8"))
    book = study["commerce"]
    initial = json.loads((EVIDENCE / "commerce-20270102/result.json").read_text(encoding="utf-8"))
    assert book["wheel"] == "65b22bde3fb599f6bc1d0334ca52f32604f039177de6e6b6e26a03255eb227c8"
    for key in ("script", "seed", "data", "count", "expected", "model"):
        assert book[key] == initial[key]
    engines = book["trials"]
    for name in ("mysql", "sqlite"):
        assert engines[name]["control"] == initial["trials"][name]["control"]
    mysql = engines["mysql"]["api"]
    assert [r["task"] for r in mysql] == ["monthly", "choice", "refunds", "partial"]
    sqlite = engines["sqlite"]["api"]
    assert [r["task"] for r in sqlite] == ["monthly", "choice"]
    assert all(r["passed"] and r["evidence"] and r["within_task"] and r["stop"] == "completed"
               for r in mysql + sqlite[:1])
    missing = sqlite[-1]
    assert missing["stop"] == "transport_error" and not missing["tools"] and not missing["passed"]
    prices = _charges(dict(requested_model=book["model"], pending_per_request_nanos=350_000_000,
                           budget_usd="1"), study["charges"])
    assert sum(x[0] for x in prices) == book["cost_nanos"] == 2_925_190
    assert sum(x[1] for x in prices) == book["pending_nanos"] == 350_000_000


def test_null_or_zero_changes_the_right_denominator():
    import random
    from statistics import median

    doc = json.loads((EVIDENCE / "review-20270102/manifest.json").read_text(encoding="utf-8"))
    study = doc["denominator"]
    assert study["wheel"] == "f4e46d18eb777a1a3438e9c5df933feab238e7bd4060f2519e6cf02be71dae01"
    a, b = (study["rows"][key] for key in "AB")
    assert [(x, y) for x, y in zip(a, b, strict=True) if x != y] == [
        ([1202, "2026-03-01 09:00:00", None], [1202, "2026-03-01 09:00:00", 0])]

    def summarize(orders, precision):
        groups = defaultdict(list)
        for _, date, amount in orders:
            if date.startswith("2026-03-"):
                groups[date[:precision]].append(amount)
        counts, report = [], []
        for key, amounts in sorted(groups.items()):
            values = [v for v in amounts if v is not None]
            counts.append(len(values))
            report.append([key, len(amounts), sum(values), sum(values) / len(values) if values else None])
        return counts, report

    assert summarize(a, 19)[1] == summarize(b, 19)[1]
    for key in "AB":
        counts, report = summarize(study["rows"][key], 10)
        assert counts == study["known"][key]
        assert report == study["truth"][key]
        assert [r[-1] for r in report] == [30 if key == "A" else 20, None, 9]

    rng = random.Random(study["seed"])
    rows = study["sessions"]
    assert [(r["rep"], r["arm"], r["case"]) for r in rows] == [
        (rep, arm, key) for rep in range(1, 4)
        for arm in rng.sample(list(study["arms"]), 4) for key in rng.sample(list("AB"), 2)]
    assert all(r["listed"] and r["tools"] for r in rows)
    assert [r["id"] for r in rows if not r["correct"]] == ["D06", "D13"]
    assert round(median(r["ms"] for r in rows) / 1000, 2) == 31.06
    for arm, expected in {
        "plain": (3, 6, 5, 15), "hint": (3, 6, 5, 13),
        "effort": (1, 4, 4, 18), "terra": (3, 6, 6, 12),
    }.items():
        group = [r for r in rows if r["arm"] == arm]
        correct = [r for r in group if r["correct"]]
        pairs = Counter(r["rep"] for r in correct)
        direct = sum(r["evidence"] == "direct" for r in correct)
        assert (sum(n == 2 for n in pairs.values()), len(correct), direct,
                sum(len(r["tools"]) for r in group)) == expected

def test_maintenance_comparison_preserves_result_even_when_exit_status_changes():
    observation = json.loads((EVIDENCE / "review-20270102/manifest.json").read_text(encoding="utf-8"))
    preview = observation["preview"]
    assert preview["previous"] == observation["commerce"]["wheel"]
    assert preview["wheel"] == "a6254c9acf728cc40fa5c7d680c4ccd63ba17647b3fc6a13c9aa4a15383ff812"
    results = preview["checks"]
    assert [(row["task"], row["previous"], row["current"]) for row in results] == [
        ("unknown", 0, 2), ("clipped", 0, 2), ("empty", 0, 0),
        ("zero", 0, 0), ("exact", 0, 0), ("required", 2, 2)]
    assert results[0]["error_code"] == "unknown_column"
    assert [(row["row_count"], row["total_rows"], row["truncated"]) for row in results[1:5]] == [
        (2, 4, True), (0, 0, False), (1, 1, False), (2, 2, False)]
    assert results[2]["data"] == [] and results[3]["data"] == [{"n": 0}]


def test_upgrade_rehearsal_preserves_business_values_and_restores_receipts():
    record = json.loads((EVIDENCE / "transition-20270102/manifest.json").read_text(encoding="utf-8"))
    old = json.loads((EVIDENCE / "review-20270102/manifest.json").read_text(encoding="utf-8"))
    migration = record["migration"]
    assert record["wheel_sha256"] == migration["wheel"] == old["preview"]["wheel"]
    assert migration["orders"] == [[17, "2026-12-01", 60], [25, "2026-12-01", None],
                                   [91, "2026-12-01", -15], [92, "2026-12-02", 0]]
    assert set(migration["engines"]) == {"mysql", "sqlite"}
    for engine, run in migration["engines"].items():
        assert run["before"] == run["rollback"]
        for name in ("before", "candidate", "rollback"):
            phase = run[name]
            beta = name == "candidate"
            assert ("list_connections" in phase["tools"]) == beta
            for task, rows, total in (("daily", 2, 2), ("empty", 0, 0), ("clipped", 2, 4), ("wide", 1, 1)):
                r = phase[task]
                assert len(r["data"]) == r["row_count"] == rows
                assert r["total_rows"] == total and r["truncated"] is (total > rows)
                assert r.get("connection_id") == ("west" if beta else None)
            assert phase["daily"]["data"] == [
                dict(day_key="2026-12-01", orders_count=3, known_count=2, net="45" if engine == "mysql" else 45),
                dict(day_key="2026-12-02", orders_count=1, known_count=1, net="0" if engine == "mysql" else 0),
            ]
            assert phase["clipped"]["data"] == [dict(id=17, amount=60), dict(id=25, amount=None)]
            wide = phase["wide"]
            digits = "9007199254740993"
            if beta:
                assert wide["data"] == [{"external_id": {"$type": "integer", "value": digits}}]
            else:
                # The extract keeps the original digits even in binary64 JSON readers.
                assert wide["original_encoding"] == "json_number" and wide["data"] == [{"external_id": digits}]


def test_final_ledger_keeps_cli_delivery_separate_from_an_interrupted_api_run():
    document = json.loads((EVIDENCE / "transition-20270102/manifest.json").read_text(encoding="utf-8"))
    previous = json.loads((EVIDENCE / "commerce-20270102/result.json").read_text(encoding="utf-8"))
    book = document["commerce"]
    for key in ("script", "seed", "data", "count", "model"):
        assert book[key] == previous[key]
    tasks = ["monthly", "choice", "refunds", "partial"]
    for engine in ("mysql", "sqlite"):
        for channel in ("control", "cli"):
            rows = book["trials"][engine][channel]
            assert [r["task"] for r in rows] == tasks
            assert all(r["passed"] and r["stop"] == "completed" and r["within_task"] and r["evidence"] for r in rows)
            assert ["execute_query_skill" in r["tools"] for r in rows] == [True, False, False, True]
    interrupted, = book["trials"]["mysql"]["api"]
    assert interrupted["task"] == "monthly" and interrupted["stop"] == "transport_error"
    assert interrupted["evidence"] and not interrupted["passed"]
    assert book["trials"]["sqlite"]["api"] == []
    assert book["api_unstarted"] == [[e, t] for e in ("mysql", "sqlite") for t in tasks][1:]
