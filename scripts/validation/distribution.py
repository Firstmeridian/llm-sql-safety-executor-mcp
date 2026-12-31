"""Check a clean release build against the public checkout without extracting either archive."""
from __future__ import annotations

import argparse
from hashlib import sha256
from pathlib import Path
import subprocess
import tarfile
import tomllib
from zipfile import ZipFile

from .input_identity import runtime_identity, validation_identity


ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = "docs/validation/v3.8/evidence/agent_eval_20261220"
SEMANTICS = "docs/validation/v3.8/cte_analysis_2026_10_15"


def required_sources(root: Path, tracked: set[str]) -> set[str]:
    # A live working tree may also contain a generated skills/SKILLS.md or
    # private Skill directories. Packaging must never pull these into Git.
    required = set(validation_identity(root)) & tracked
    required.update(("pyproject.toml", "uv.lock", "LICENSE", "README.md",
                     "docs/guides/FIRST_USE.md", "docs/guides/FIRST_USE_ZH.md",
                     "config/examples/sqlite/server.toml", "sample_data/demo.db"))
    required.update(f"{SEMANTICS}/{key}.json.gz" for key in (
        "adjacent_audit", "boundary_context_audit", "impact_matrix", "header_scan_matrix",
    ))
    required.add(f"{ARCHIVE}/manifest.json")
    for folder in (root / ARCHIVE, root / "docs/validation/v3.9/evidence",
                   root / "docs/validation/v3.9/reader"):
        prefix = folder.relative_to(root).as_posix() + "/"
        required.update(p for p in tracked if p.startswith(prefix))
    return required


def require(ok: bool, reason: str) -> None:
    if not ok:
        raise ValueError(reason)


def check_source(stream: tarfile.TarFile, root: Path, prefix: str, tracked: set[str],
                 required: set[str]) -> int:
    """Require regular, tracked, byte-for-byte source files and generated PKG-INFO."""
    names = set()
    for item in stream:
        require(item.name.startswith(prefix + "/") and item.isfile(), "unexpected source member")
        name = item.name[len(prefix) + 1:]
        require(name not in names, "duplicate source member")
        names.add(name)
        if name == "PKG-INFO":
            continue
        require(name in tracked, "source contains a file outside the Git index")
        require(not name.startswith(("local_archive/", "scripts/review_v381/"))
                and "AI_COLLABORATION_GUIDE.md" not in name, "unexpected maintenance or review file")
        if name.startswith("docs/validation/") and name.count("/") > 3:
            require(name in required, "unexpected historical attachment")
        payload = stream.extractfile(item)
        path = root / name
        require(payload is not None and not path.is_symlink() and path.is_file()
                and path.read_bytes() == payload.read(), f"source differs from checkout: {name}")
    missing = (required | {"PKG-INFO"}) - names
    require(not missing, f"missing source inputs: {sorted(missing)[:5]}")
    return len(names)


def check_wheel(wheel: ZipFile, package: str, prefix: str, runtime: dict[str, str]) -> int:
    files = wheel.namelist()
    expected = {f"{package}/{name}" for name in runtime}
    expected.update(f"{prefix}.dist-info/{name}" for name in (
        "METADATA", "WHEEL", "entry_points.txt", "licenses/LICENSE", "RECORD",
    ))
    require(len(files) == len(expected) and set(files) == expected, "unexpected wheel inventory")
    for name, digest in runtime.items():
        require(sha256(wheel.read(f"{package}/{name}")).hexdigest() == digest,
                f"installed asset differs from checkout: {name}")
    return len(files)


def verify(root: Path, dist: Path) -> tuple[int, int]:
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    prefix = project["name"].replace("-", "_") + "-" + project["version"]
    package = "sql_safety_executor"
    runtime = runtime_identity(root / "src" / package)
    tracked = set(subprocess.check_output(
        ["git", "-C", str(root), "ls-files", "-z"], encoding="utf-8",
    ).split("\0"))
    tracked.discard("")
    required = required_sources(root, tracked) | {f"src/{package}/{name}" for name in runtime}
    with tarfile.open(dist / f"{prefix}.tar.gz", "r:gz") as source:
        count = check_source(source, root, prefix, tracked, required)
    with ZipFile(dist / f"{prefix}-py3-none-any.whl") as wheel:
        members = check_wheel(wheel, package, prefix, runtime)
    return count, members


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, default=ROOT / "dist")
    sdist_count, wheel_count = verify(ROOT, parser.parse_args().dist)
    print(f"Verified {sdist_count} sdist members and {wheel_count} wheel members")
