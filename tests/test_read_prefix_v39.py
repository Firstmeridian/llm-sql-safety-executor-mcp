"""Read-result limits retain a prefix without changing validation or error precedence."""
from decimal import Decimal
import gc
from types import SimpleNamespace
import weakref

from pydantic_core import to_json
import pytest
from sqlalchemy import create_engine

from sql_safety_executor.config.models import Limits
from sql_safety_executor.core import results


def prepare(rows, row_limit, char_limit):
    limits = Limits(result_rows=row_limit, result_chars=char_limit)
    runtime = SimpleNamespace(config=SimpleNamespace(server=SimpleNamespace(limits=limits)))
    return results._prepare_read_result(runtime, rows)


@pytest.mark.parametrize("row_limit", [0, 1, 2, 3])
@pytest.mark.parametrize("delta", [-1, 0, 1, None])
def test_exact_prefix_accounting_includes_encoded_values(row_limit, delta):
    rows = [{"amount": None, "memo": '账单"\\\n'}, {"amount": Decimal("1.20"), "raw": b"\xff"},
            {"amount": -(2**53)}]
    expected = [{"amount": None, "memo": '账单"\\\n'},
                {"amount": "1.20", "raw": {"$type": "binary", "encoding": "base64", "data": "/w=="}},
                {"amount": {"$type": "integer", "value": "-9007199254740992"}}]
    bound = len(to_json(expected[:2]).decode()) + delta if delta is not None else 0
    eligible = min(row_limit or 3, 3)
    size = min(eligible, 3 if delta is None else 1 if delta < 0 else 2)
    reasons = (["row_limit"] if eligible < 3 else []) + (["char_limit"] if size < eligible else [])
    actual = prepare(rows, row_limit, bound)
    assert actual == {
        "data": expected[:size], "row_count": size, "total_rows": 3, "truncated": bool(reasons),
        **({"truncation_reason": "+".join(reasons)} if reasons else {}),
        "truncation_note": (f"Showing {size}/3 fetched rows. Truncation limits the returned data only; "
                            "add WHERE/LIMIT/ORDER BY to limit database work and stabilize ordering."
                            if reasons else None),
    }
    assert prepare([], row_limit, bound) == {
        "data": [], "row_count": 0, "total_rows": 0, "truncated": False, "truncation_note": None}


@pytest.mark.parametrize("row_limit,char_limit", [(1, 0), (0, 2), (1, 2)])
@pytest.mark.parametrize("invalid", [object(), "\ud800", {42: "invalid key"}])
def test_truncated_tail_must_still_be_representable(row_limit, char_limit, invalid):
    with pytest.raises(results.ReadResultError) as caught:
        prepare([{"v": "x" * 20000}, {"v": invalid}], row_limit, char_limit)
    assert caught.value.error_code == "result_encoding_failed"


def test_normalization_errors_take_priority_over_json_sizing(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    try:
        with engine.connect() as connection:
            duplicate = connection.exec_driver_sql("SELECT 7 AS n, 99 AS n").one()
    finally:
        engine.dispose()

    def fail_sizing(row):
        raise ValueError("private details")

    monkeypatch.setattr(results, "to_json", fail_sizing)
    with pytest.raises(results.ReadResultError) as duplicate_error:
        prepare([{"n": 0}, duplicate], 1, 20)
    assert duplicate_error.value.error_code == "duplicate_result_columns"
    with pytest.raises(results.ReadResultError) as size_error:
        prepare([{"n": 0}], 1, 20)
    assert size_error.value.error_code == "result_encoding_failed"
    assert "private details" not in str(size_error.value)


@pytest.mark.parametrize("row_limit,char_limit", [(1, 0), (0, 2), (1, 2)])
def test_discarded_normalized_rows_are_released_during_validation(monkeypatch, row_limit, char_limit):
    class TrackedRow(dict):
        pass

    original = results._serialize_result
    references = []

    def track(value):
        normalized = original(value)
        if isinstance(value, dict):
            if len(references) == 99:
                gc.collect()
                # The retained prefix and most recent temporary may still be live.
                assert sum(ref() is not None for ref in references) <= 2
            normalized = TrackedRow(normalized)
            references.append(weakref.ref(normalized))
        return normalized

    monkeypatch.setattr(results, "_serialize_result", track)
    result = prepare([{"n": i} for i in range(100)], row_limit, char_limit)
    assert result["total_rows"] == len(references) == 100
    if char_limit:
        assert result["data"] == [] and "first row exceeds" in result["truncation_note"]
    else:
        assert result["data"] == [{"n": 0}]
