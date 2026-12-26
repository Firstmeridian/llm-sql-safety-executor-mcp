"""Check Git paths on Linux before users check out the same tree on Windows or macOS."""
import re
import sys
import unicodedata


_RESERVED = re.compile(r"(?:aux|con|prn|nul|com[1-9¹²³]|lpt[1-9¹²³])(?: *\.|$)", re.I)
_INVALID = re.compile(r'[<>:"\\|?*\x00-\x1f]|[ .]$')


def check_paths(paths):
    spellings = {}
    for path in paths:
        parent = ""
        for name in path.split("/"):
            if not name or _RESERVED.match(name) or _INVALID.search(name):
                raise ValueError(f"Non-portable Windows file name in {path!r}")
            parent += "/" + name
            key = unicodedata.normalize("NFC", parent).casefold()
            other = spellings.setdefault(key, parent)
            if other != parent:
                raise ValueError(f"Conflicting checkout paths {other!r} and {parent!r}")


if __name__ == "__main__":
    data = sys.stdin.buffer.read()
    if not data.endswith(b"\0"):
        sys.exit("Expected NUL-separated paths from git ls-files -z")
    names = data[:-1].decode("utf-8").split("\0")
    check_paths(names)
    print(f"Checked {len(names)} checkout paths")
