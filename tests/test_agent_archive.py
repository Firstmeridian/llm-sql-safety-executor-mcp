"""An archive must be independently reviewable without transmitting a conversation."""
import csv
import gzip
import json

import pytest

from scripts.validation import agent_archive as archive, agent_compare as page
from tests.test_agent_compare import LUNA, SOL, TASKS, study, write_lines, write_run


def scrub(directory):
    rows = page._read(directory)["trials.jsonl"]
    for row in rows:
        del row["private"]  # write_run checks that the HTML does not copy private fields.
    write_lines(directory / "trials.jsonl", rows)


@pytest.fixture
def sample(tmp_path):
    runs, extra = study(tmp_path)
    for _, d in runs + extra:
        scrub(d)
    return runs, extra


def control(tmp_path):
    d = write_run(tmp_path / "controls", SOL)
    scrub(d)
    data = page._read(d)
    meta = {k: v for k, v in data["inputs.json"].items() if k in archive.META}
    meta.update(runner="control")
    rows = data["trials.jsonl"]
    for row in rows:
        for k in archive.BILL:
            del row[k]
        row["usage"] = dict.fromkeys(page.TOKEN_FIELDS, 0)
    (d / "charges.jsonl").unlink()
    (d / "inputs.json").write_text(json.dumps(meta))
    write_lines(d / "trials.jsonl", rows)
    (d / "summary.json").write_text(json.dumps(page.batch_summary(rows)))
    return d


def test_fresh_round_trip_without_logs_paths_prompts_or_api_keys(tmp_path, sample, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    runs, extra = sample
    out = tmp_path / "archive"
    c = control(tmp_path)
    (c / "debug.log").write_text("Not included")
    args = ["--pack", str(out), "--control", str(c)]
    for group, option in ((runs, "--run"), (extra, "--supplement")):
        for n, d in group:
            args.extend([option, str(n), str(d)])
    archive.main(args)
    with pytest.raises(SystemExit):
        archive.main(args)
    raw = gzip.decompress((out / "batches.json.gz").read_bytes()).decode()
    assert "Not included" not in raw and str(tmp_path) not in raw
    assert all(t.prompt not in raw for t in TASKS.values())
    assert archive.verify(out) == page.compare(runs, extra)
    manifest = json.loads((out / "manifest.json").read_text())
    assert manifest["controls"]["en-heldout-v1"]["passed"] == 16
    assert manifest["results"]["stats"][LUNA]["pending"] == 350_000_000
    with (out / "by-task.csv").open(newline="") as csvfile:
        tasks = list(csv.DictReader(csvfile))
    assert len(tasks) == 48
    cash = next(r for r in tasks if r["model"] == LUNA and r["task"] == "close-cash")
    assert [cash[k] for k in ("measured", "interrupted", "supplements", "pending_nanos")] == [
        "1", "1", "1", "350000000"]
    target = tmp_path / "view.html"
    cmd = ["--archive", str(out), "--output", str(target)]
    archive.main(cmd)
    with pytest.raises(SystemExit):
        archive.main(cmd)
    assert target.read_text() == page.render(page.compare(runs, extra))


@pytest.mark.parametrize("member", ["manifest.json", "by-task.csv", "batches.json.gz"])
def test_mismatch_in_any_exported_file_stops_replay(tmp_path, sample, member):
    out = tmp_path / "archive"
    archive.pack(out, *sample)
    path = out / member
    if member == "manifest.json":
        m = json.loads(path.read_text())
        m["results"]["stats"][LUNA]["pending"] = 0
        path.write_text(json.dumps(m))
    else:
        path.write_bytes(path.read_bytes() + b"0")
    with pytest.raises(ValueError):
        archive.verify(out)


def test_extra_fields_must_be_reviewed_before_publication(tmp_path, sample):
    runs, _ = sample
    out = tmp_path / "archive"
    private = write_run(tmp_path / "raw", LUNA)
    with pytest.raises(ValueError, match="trial fields"):
        archive.pack(out, runs + [(3, private)])
    assert not out.exists()


@pytest.mark.parametrize("source,key,value", [
    ("inputs.json", "free_text", "raw"),
    ("inputs.json", "budget_usd", " 20.00"),
    ("trials.jsonl", "snapshot_listed", "raw"),
    ("trials.jsonl", "mcp_ms", "raw"),
    ("trials.jsonl", "rejected_reads", False),
    ("charges.jsonl", "payload", "raw"),
    ("summary.json", "log", "raw"),
])
def test_unknown_or_mistyped_values_are_not_exported(tmp_path, sample, source, key, value):
    runs, _ = sample
    d = runs[0][1]
    data = page._read(d)[source]
    if isinstance(data, list):
        data[0][key] = value
        write_lines(d / source, data)
    else:
        data[key] = value
        (d / source).write_text(json.dumps(data))
    with pytest.raises(ValueError):
        archive.pack(tmp_path / "archive", *sample)
    assert not (tmp_path / "archive").exists()


def test_controls_must_match_executable_and_suite(tmp_path, sample):
    c = control(tmp_path)
    with pytest.raises(ValueError, match="duplicate control"):
        archive.pack(tmp_path / "a", *sample, controls=[c, c])
    meta = json.loads((c / "inputs.json").read_text())
    meta["wheel_sha256"] = "b" * 64
    (c / "inputs.json").write_text(json.dumps(meta))
    with pytest.raises(ValueError, match="control task set"):
        archive.pack(tmp_path / "b", *sample, controls=[c])
