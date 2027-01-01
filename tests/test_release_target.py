"""The archive and release steps can be rehearsed with no publisher credentials."""
from pathlib import Path
import re
import tomllib

import pytest
import yaml

from scripts.validation.release_target import validate


ROOT = Path(__file__).resolve().parents[1]
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
VERSION = PROJECT["version"]
REF = f"refs/tags/v{VERSION}"
MANUAL = dict(EXPECTED_VERSION=VERSION, EXPECTED_COMMIT="3"*40, RELEASE_MODE="rehearse",
              GITHUB_SHA="3"*40, GITHUB_EVENT_NAME="workflow_dispatch", GITHUB_REF="refs/heads/test")


def test_only_an_explicit_publish_uses_a_tag():
    validate(PROJECT, MANUAL)
    validate(PROJECT, dict(MANUAL, RELEASE_MODE="publish", GITHUB_REF=REF))


@pytest.mark.parametrize("patch", [
    {"GITHUB_REF": "refs/heads/main"}, {"GITHUB_REF": REF + "0"},
    {"RELEASE_MODE": "upload"}, {"GITHUB_EVENT_NAME": "push"},
    {"EXPECTED_COMMIT": "4"*40}, {"EXPECTED_COMMIT": "3"*8, "GITHUB_SHA": "3"*8},
    {"EXPECTED_VERSION": "1.0.0"}, {"EXPECTED_VERSION": VERSION + "\n"},
])
def test_different_or_partial_inputs_cannot_select_a_release(patch):
    with pytest.raises(ValueError):
        validate(PROJECT, {**MANUAL, "GITHUB_REF": REF, "RELEASE_MODE": "publish", **patch})


def test_no_default_upload_and_no_build_or_checkout_in_publisher():
    doc = yaml.load((ROOT / ".github/workflows/pypi.yml").read_text(), Loader=yaml.BaseLoader)
    assert set(doc["on"]) == {"workflow_dispatch"}
    assert doc["on"]["workflow_dispatch"]["inputs"]["mode"]["default"] == "rehearse"
    build, publish = (doc["jobs"][n] for n in ("build", "publish"))
    assert doc["permissions"] == {"contents": "read"} and "permissions" not in build
    assert publish["permissions"] == {"id-token": "write"}
    assert publish["needs"] == "build" and publish["environment"] == "pypi"
    for guard in ["inputs.mode == 'publish'", "github.ref_type == 'tag'", "github.sha == inputs.commit",
                  "github.ref_name == format('v{0}', inputs.version)"]:
        assert guard in publish["if"]
    for job in (build, publish):
        for step in job["steps"]:
            if "uses" in step:
                assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", step["uses"])
            assert "inputs." not in step.get("run", "")
    assert all("checkout" not in step.get("uses", "") for step in publish["steps"])
    assert build["steps"][-1]["with"]["name"] == publish["steps"][0]["with"]["name"]
    body = "\n".join(s.get("run", "") for s in publish["steps"])
    assert "uv build" not in body and body.index("sha256sum --check") < body.index("uv publish")
    assert "--trusted-publishing always" in body
    assert any("uv publish --dry-run --trusted-publishing never" in s.get("run", "") for s in build["steps"])
