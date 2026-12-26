"""A tiny offline archive, including a request interrupted before it got a trial row."""
import gzip
from hashlib import sha256
import json

import pytest

from scripts.validation.agent_eval.scoring import batch_summary, grade
from scripts.validation.agent_eval.tasks import TASKS
from scripts.validation.verify_agent_evidence import _inputs, verify


@pytest.fixture
def archive(tmp_path):
    trial = grade(TASKS["denied"], '{"status":"blocked","rows":null}', [], [])
    trial.update(group="example", task="denied", mode="natural", elapsed_ms=7, batch=1, trial=1,
                 stop="completed", api_requests=1, reserved_nanos=0, cost_nanos=2000,
                 usage=dict(input_tokens=10, cached_input_tokens=0, cache_write_tokens=0,
                            output_tokens=2, reasoning_tokens=1))
    summary = batch_summary([trial])
    summary.pop("by_task")
    zero = dict(known_nanos=0, outstanding_nanos=0, requests=0, receipts=0)
    pending = 350_000_000
    batch = dict(attempts=1, measured=1, repeats=1, interrupted_after=0, incomplete_task="denied",
                 prefix_billing=zero, continuation_billing=dict(zero, known_nanos=2000, requests=1, receipts=1),
                 billing_without_trial=dict(zero, requests=1, outstanding_nanos=pending))
    complete = dict(known_nanos=2000, outstanding_nanos=pending, requests=2, receipts=1)
    group = dict(summary, runner="api", tasks=["denied"], repeats_per_batch=[1],
                 files=[batch], including_unrecorded_requests=complete)
    (tmp_path / "trials.jsonl.gz").write_bytes(gzip.compress(json.dumps(trial).encode()))
    (tmp_path / "by_task.csv").write_text(
        "group,task,attempted,unmeasured,trials,passed,answer_correct,delivered,correctly_blocked,"
        "first_read_correct,false_success,unsupported_success,false_empty,recovery_opportunity,recovered,calls\n"
        "example,denied,1,0,1,0,1,0,0,0,0,0,0,0,0,0\n")
    (tmp_path / "installation.json").write_text("{}")
    return dict(rows=1, groups={"example": group}, inputs={"r1": {}, "r2": _inputs()},
                sha256={p.name: sha256(p.read_bytes()).hexdigest() for p in tmp_path.iterdir()},
                pricing_nanos_per_token=dict(normal=100, read=10, write=125, output=500),
                budget=dict(local_cap_usd=1, user_usd=2, pending_per_request_nanos=pending),
                single_connection_check_nanos=100, calibration_only={},
                billing_nanos=dict(complete, known_nanos=2100, requests=3, receipts=2))


def test_archive_reconciles_incomplete_billing_and_only_checks_current_inputs_on_request(tmp_path, archive):
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(archive))
    assert verify(tmp_path, check_inputs=True).startswith("Verified 1 trials")
    archive["inputs"]["r2"].popitem()
    path.write_text(json.dumps(archive))
    verify(tmp_path)
    with pytest.raises(ValueError, match="r2 inputs"):
        verify(tmp_path, check_inputs=True)


@pytest.mark.parametrize("defect", [
    "SHA-256", "missing hashes", "CSV", "summary", "token cost", "complete billing", "total billing", "budget",
    "interrupted billing", "token usage",
])
def test_archive_rejects_inconsistent_metrics(tmp_path, archive, defect):
    group = archive["groups"]["example"]
    if defect == "SHA-256":
        (tmp_path / "installation.json").unlink()
    elif defect == "missing hashes":
        del archive["sha256"]["trials.jsonl.gz"]
    elif defect == "CSV":
        table = tmp_path / "by_task.csv"
        table.write_text(table.read_text().splitlines()[0])
        archive["sha256"][table.name] = sha256(table.read_bytes()).hexdigest()
    elif defect == "summary":
        group["natural"]["passed"] = 1
    elif defect == "token cost":
        archive["pricing_nanos_per_token"]["normal"] = 10
    elif defect == "token usage":
        path = tmp_path / "trials.jsonl.gz"
        row = json.loads(gzip.decompress(path.read_bytes()))
        row["usage"]["reasoning_tokens"] = 3
        path.write_bytes(gzip.compress(json.dumps(row).encode()))
        archive["sha256"][path.name] = sha256(path.read_bytes()).hexdigest()
    elif defect == "interrupted billing":
        group["files"][0]["billing_without_trial"]["known_nanos"] = 100
    elif defect == "complete billing":
        group["including_unrecorded_requests"]["outstanding_nanos"] = 0
    elif defect == "total billing":
        archive["billing_nanos"]["known_nanos"] -= 100
    elif defect == "budget":
        archive["budget"]["user_usd"] = 0.35
    (tmp_path / "manifest.json").write_text(json.dumps(archive))
    with pytest.raises(ValueError, match=defect):
        verify(tmp_path)
