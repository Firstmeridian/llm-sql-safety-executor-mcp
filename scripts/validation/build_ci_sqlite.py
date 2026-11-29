"""Build CI's newer SQLite shared library in a caller-supplied directory on Linux."""

import argparse
import hashlib
import subprocess
import tempfile
import zipfile
from pathlib import Path

# https://sqlite.org/download.html (archive) and https://sqlite.org/releaselog/3_54_1.html
ARCHIVE = "sqlite-amalgamation-3540100"
ARCHIVE_SHA3_256 = "92281c86e2957f9b9305890f9ac04204caa7b677cc868dc326d942689df28e30"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="destination for libsqlite3.so.0")
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.directory) as temp:
        work = Path(temp)
        archive = work / "amalgamation.zip"
        subprocess.run(["curl", "--fail", "--location", "--silent", "--show-error", "--retry", "3",
                        "--output", str(archive), f"https://sqlite.org/2026/{ARCHIVE}.zip"], check=True)
        digest = hashlib.sha3_256(archive.read_bytes()).hexdigest()
        if digest != ARCHIVE_SHA3_256:
            raise SystemExit(f"Unexpected SQLite archive SHA3-256: {digest}")
        source = work / "sqlite3.c"
        with zipfile.ZipFile(archive) as zipped:
            source.write_bytes(zipped.read(f"{ARCHIVE}/sqlite3.c"))
        library = work / "libsqlite3.so.0"
        subprocess.run(["cc", "-O2", "-shared", "-fPIC", "-pthread", "-DSQLITE_ENABLE_FTS5",
                        "-DSQLITE_ENABLE_COLUMN_METADATA", "-DSQLITE_ENABLE_RTREE",
                        "-Wl,-soname,libsqlite3.so.0", str(source), "-ldl", "-lm",
                        "-o", str(library)], check=True)
        library.replace(args.directory / library.name)


if __name__ == "__main__":
    main()
