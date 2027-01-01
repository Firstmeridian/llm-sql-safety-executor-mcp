"""Representative Git trees. Files rejected on Windows need never be created."""
import pytest

from scripts.validation.checkout_paths import check_paths


@pytest.mark.parametrize("name", [
    "MCP:AddServer.png", "Aux.json", "PRN", "nul.txt.gz", "com1.dll",
    "Lpt².doc", "con .md", "trailing.", "last ", "a\\b", "a?b", "a\nb",
])
def test_nonportable_names(name):
    with pytest.raises(ValueError, match="Windows"):
        check_paths(["ok", f"artifacts/{name}/image.png"])


@pytest.mark.parametrize("second", [
    "logs/SQLITEXorders.gz", "LOGS/another.txt", "images/e\u0301.png",
])
def test_collision_can_be_a_parent_or_a_file(second):
    with pytest.raises(ValueError, match="Conflicting"):
        check_paths(["logs/sqliteXorders.gz", "images/é.png", second])


def test_distinct_artifacts_remain_addressable():
    check_paths(["readme_pic/MCP-AddServer.png", "logs/sqliteXorders.gz",
                 "logs/uppercase-SQLITEXorders.gz", "docs/演练记录.md", "auxiliary.txt"])
