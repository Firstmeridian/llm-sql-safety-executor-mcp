"""Build CI's newer SQLite shared library in a caller-supplied directory on Linux."""

import argparse
import hashlib
import subprocess
import tempfile
import zipfile
from pathlib import Path

# Pin the amalgamation archives published at https://sqlite.org/download.html.
# Retain a slim build alongside the full collision-module build.
ARCHIVES = {
    "3.54.1": ("sqlite-amalgamation-3540100", "92281c86e2957f9b9305890f9ac04204caa7b677cc868dc326d942689df28e30"),
    "3.55.0": ("sqlite-amalgamation-3550000", "d1ae05ff834bde94ce8d795034d3727ea12fae09711b96703539ba580b824214"),
}
BASE_MODULES = ("FTS5", "COLUMN_METADATA", "RTREE")
EXTRA_MODULES = ("FTS3", "FTS4", "DBSTAT_VTAB", "GEOPOLY")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="destination for libsqlite3.so.0")
    parser.add_argument("--version", choices=ARCHIVES, default="3.54.1")
    parser.add_argument("--full", action="store_true", help="also build the six optional collision modules")
    args = parser.parse_args()
    name, expected = ARCHIVES[args.version]
    modules = BASE_MODULES + (EXTRA_MODULES if args.full else ())
    args.directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.directory) as temp:
        work = Path(temp)
        archive = work / "amalgamation.zip"
        subprocess.run(["curl", "--fail", "--location", "--silent", "--show-error", "--retry", "3",
                        "--output", str(archive), f"https://sqlite.org/2026/{name}.zip"], check=True)
        digest = hashlib.sha3_256(archive.read_bytes()).hexdigest()
        if digest != expected:
            raise SystemExit(f"Unexpected SQLite archive SHA3-256: {digest}")
        source = work / "sqlite3.c"
        with zipfile.ZipFile(archive) as zipped:
            source.write_bytes(zipped.read(f"{name}/sqlite3.c"))
        library = work / "libsqlite3.so.0"
        subprocess.run(["cc", "-O2", "-shared", "-fPIC", "-pthread",
                        *(f"-DSQLITE_ENABLE_{module}" for module in modules),
                        "-Wl,-soname,libsqlite3.so.0", str(source), "-ldl", "-lm",
                        "-o", str(library)], check=True)
        library.replace(args.directory / library.name)


if __name__ == "__main__":
    main()
