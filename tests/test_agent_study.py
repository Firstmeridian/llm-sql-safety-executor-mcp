"""Replay only reviewed, synthetic records. This module never calls a provider."""
import json

from scripts.validation import agent_study


def test_rebuild_reader_with_separate_trials_and_denominators():
    pages = agent_study.build()
    reader = agent_study.EVIDENCE.parent / "reader"
    for name, page in pages.items():
        assert page == (reader / name).read_text(encoding="utf-8")
        assert '/* REPORT_DATA */' not in page and "@script-hash@" not in page
        assert 'src="http' not in page
    data = json.loads(pages["index.html"].split('id="data">', 1)[1].split("</script>", 1)[0])
    primary = data["historical"]["primary"]
    luna = primary["gpt-6-luna"]
    assert (luna["first"], luna["complete"], luna["recovered"], luna["afterRejection"]) == (
        [115, 139], [121, 139], [9, 24], [9, 19])
    assert (luna["lost"], luna["wrong"], luna["falseClaim"]) == ([3, 115], [4, 125], [11, 133])
    assert primary["gpt-6.1-terra"]["afterRejection"] == [0, 0]
    assert data["historical"]["repeat"]["gpt-6-luna"]["complete"] == [39, 42]
    assert len(data["control"]) == len(data["cli"]) == 8
    assert len(data["api"]) == 44 and sum(r["passed"] for r in data["api"]) == 37
    assert sum(r["passed"] for r in data["cli"]) == 7
    followup = data["terms"]["pairs"]
    assert len(followup) == 10
    original = [data["api"][pair["before"] - 1] for pair in followup]
    assert sum(r["passed"] and r["deliverable"] for r in original) == 2
    assert all(pair["after"]["passed"] for pair in followup)
    paid = data["api"] + [pair["after"] for pair in followup]
    assert sum(r["api_requests"] for r in paid) == 195
    assert sum(r["cost_nanos"] for r in paid) == 119229370
    assert not any(r["reserved_nanos"] for r in paid)
