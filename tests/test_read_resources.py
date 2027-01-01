"""Check the offline experiment against the published read boundary and synthetic orders."""
from decimal import Decimal
import sys
from types import SimpleNamespace

import pytest
from pydantic_core import to_json

from scripts.validation import read_resources as experiment
from sql_safety_executor.config.models import Limits
from sql_safety_executor.core.results import ReadResultError, _prepare_read_result


@pytest.mark.parametrize("max_rows", [0, 1, 2, 3])
@pytest.mark.parametrize("max_chars", [0, 2, 12, 42, 16000])
def test_exact_batches_reproduce_read_contract(max_rows, max_chars):
    limits = Limits(result_rows=max_rows, result_chars=max_chars)
    runtime = SimpleNamespace(config=SimpleNamespace(server=SimpleNamespace(limits=limits)))
    lines = [{"name": '发票"\\\n', "amount": None}, {"id": 2**53, "raw": b"\xff"},
             {"amount": Decimal("12.30"), "float": float("inf")}]
    for n in range(len(lines) + 1):
        expected = _prepare_read_result(runtime, lines[:n])
        actual = experiment.reduce_rows(iter(lines[:n]), limits, early=False)
        assert to_json(actual) == to_json(expected)


def test_n_plus_one_cannot_certify_total_or_unread_tail():
    limits = Limits(result_rows=1)
    lines = [{"amount": 7}, {"amount": None}]
    known = experiment.reduce_rows(iter(lines[:1]), limits, early=True)
    assert known["total_rows"] == 1 and not known["truncated"]
    for tail in ([], [{"amount": object()}]):
        unknown = experiment.reduce_rows(iter(lines + tail), limits, early=True)
        assert unknown["total_rows"] is None and unknown["truncated"]
        assert unknown["data"] == lines[:1]
    with pytest.raises(ReadResultError) as caught:
        experiment.reduce_rows(iter(lines + [{"amount": object()}]), limits, early=False)
    assert caught.value.error_code == "result_encoding_failed"


@pytest.mark.skipif(sys.platform != "linux", reason="measures the Linux worker's /proc/self/status")
@pytest.mark.parametrize("tool", experiment.TOOLS)
def test_sqlite_trial_checks_real_handlers_and_reuses_after_interruption(tmp_path, tool):
    experiment.seed(tmp_path, None, 240, 512)
    records = {}
    for mode in ("all", "batch", "early", "cancel"):
        record = experiment.trial(tmp_path, None, tool, "wide", mode)
        experiment.verify(record, 240, 512)
        assert record["reused"]
        records[mode] = record
    assert records["batch"]["receipt_sha256"] == records["all"]["receipt_sha256"]
    assert records["early"]["total_rows"] is None
    assert records["cancel"]["cancellation"] == "query_timeout"
    sorted_rows = experiment.trial(tmp_path, None, tool, "sort", "early")
    experiment.verify(sorted_rows, 240, 512)
    assert sorted_rows["sqlite_where_calls"] > sorted_rows["fetched"]
