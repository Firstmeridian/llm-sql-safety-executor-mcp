"""Delivery checks run on synthetic artifacts and need neither a Git worktree nor a package index."""
from hashlib import sha256
from io import BytesIO
import tarfile
import warnings
from zipfile import ZipFile

import pytest

from scripts.validation.distribution import check_source, check_wheel, required_sources


def test_generated_local_skill_catalog_stays_out_of_source_distribution(tmp_path):
    skills = tmp_path / "skills"
    skills.mkdir()
    (skills / "SKILLS.md").write_text("generated locally")
    (skills / "public").mkdir()
    (skills / "public/query.sql").write_text("SELECT 1")
    public = required_sources(tmp_path, {"skills/public/query.sql"})
    assert "skills/public/query.sql" in public
    assert "skills/SKILLS.md" not in public


@pytest.mark.parametrize("case,reason", [
    ("clean", None), ("missing", "missing source inputs"), ("changed", "differs"),
    ("extra", "outside the Git index"), ("duplicate", "duplicate"),
    ("review", "historical attachment"), ("snapshot", "maintenance or review"),
    ("symlink", "unexpected source member"),
])
def test_source_is_complete_and_only_includes_the_reviewed_inputs(tmp_path, case, reason):
    required = {"README.md", "src/demo.py", "docs/validation/v3.9/evidence/test/manifest.json"}
    tracked = required | {"docs/validation/v3.8/old/snapshot.json", "private/AI_COLLABORATION_GUIDE.md.gz"}
    for name in tracked:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"source")
    data = BytesIO()
    members = ["PKG-INFO", *sorted(required)]
    if case == "missing":
        members.remove("src/demo.py")
    members += {"extra": ["extra.txt"], "review": ["docs/validation/v3.8/old/snapshot.json"],
                "snapshot": ["private/AI_COLLABORATION_GUIDE.md.gz"], "duplicate": ["README.md"]}.get(case, [])
    with tarfile.open(fileobj=data, mode="w") as archive:
        for name in members:
            member = tarfile.TarInfo(f"release/{name}")
            if case == "symlink" and name == "src/demo.py":
                member.type = tarfile.SYMTYPE
                member.linkname = "README.md"
                archive.addfile(member)
            else:
                content = b"edit" if case == "changed" and name == "README.md" else b"source"
                member.size = len(content)
                archive.addfile(member, BytesIO(content))
    data.seek(0)
    with tarfile.open(fileobj=data) as archive:
        if reason:
            with pytest.raises(ValueError, match=reason):
                check_source(archive, tmp_path, "release", tracked, required)
        else:
            assert check_source(archive, tmp_path, "release", tracked, required) == len(members)


@pytest.mark.parametrize("case", ["clean", "missing", "duplicate", "changed", "extra"])
def test_wheel_keeps_only_runtime_assets_and_distribution_metadata(case):
    data = BytesIO()
    assets = {"templates/query.sql": sha256(b"query").hexdigest()}
    with ZipFile(data, "w") as bundle:
        for name in ("METADATA", "WHEEL", "entry_points.txt", "licenses/LICENSE", "RECORD"):
            bundle.writestr("release.dist-info/" + name, b"")
        if case != "missing":
            bundle.writestr("pkg/templates/query.sql", b"query" if case != "changed" else b"other")
        if case == "duplicate":
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                bundle.writestr("pkg/templates/query.sql", b"query")
        if case == "extra":
            bundle.writestr("pkg/demo.db", b"")
    with ZipFile(data) as bundle:
        if case == "clean":
            assert check_wheel(bundle, "pkg", "release", assets) == 6
        else:
            with pytest.raises(ValueError, match="differs" if case == "changed" else "inventory"):
                check_wheel(bundle, "pkg", "release", assets)
