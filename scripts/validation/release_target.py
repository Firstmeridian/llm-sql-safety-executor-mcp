"""Validate a manually selected release before any job has publishing permission."""
from __future__ import annotations

import os
from pathlib import Path
import re
import tomllib


def validate(project, env):
    version = project["version"]
    commit = env["EXPECTED_COMMIT"]
    mode = env["RELEASE_MODE"]
    if project["name"] != "llm-sql-safety-executor-mcp" or (
        not re.fullmatch(r"\d+\.\d+\.\d+(?:(?:a|b|rc)\d+)?", version)
        or version != env["EXPECTED_VERSION"]
    ):
        raise ValueError("Select the exact project version from pyproject.toml")
    if not re.fullmatch("[0-9a-f]{40}", commit) or commit != env["GITHUB_SHA"]:
        raise ValueError("Select the reviewed full commit SHA")
    if mode not in ("publish", "rehearse") or env["GITHUB_EVENT_NAME"] != "workflow_dispatch":
        raise ValueError("Manual release selection required")
    if mode == "publish" and env["GITHUB_REF"] != f"refs/tags/v{version}":
        raise ValueError("Publishing requires the matching version tag")


if __name__ == "__main__":
    with Path("pyproject.toml").open("rb") as stream:
        validate(tomllib.load(stream)["project"], os.environ)
