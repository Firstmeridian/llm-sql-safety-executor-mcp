"""Shared release-input identity for the runner and its evidence collectors.

Hash maintained package assets as well as Python/prompts. Directory links are
recorded without following them; selected file links also bind their contents.
Frontend dependencies and generated test/build output are not source inputs.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
from collections.abc import Set


RUNTIME_SUFFIXES = {'.py', '.md', '.html', '.js', '.css', '.json', '.svg', '.txt', '.sql', '.toml'}
FRONTEND_SUFFIXES = {'.ts', '.tsx', '.js', '.mjs', '.cjs', '.css', '.html', '.json', '.md'}
FRONTEND_OUTPUTS = {'node_modules', 'dist', '.cache', 'test-results', 'playwright-report'}


def file_identity(path: Path) -> str:
    if path.is_symlink():
        target = os.fsencode(path.readlink())
        value = (b'file-link\0' + target + b'\0' + path.read_bytes()
                 if path.is_file() else b'link\0' + target)
    else:
        value = path.read_bytes()
    return hashlib.sha256(value).hexdigest()


def tree_identity(root: Path, suffixes: Set[str], *, ignored: Set[str] = frozenset()) -> dict[str, str]:
    """Return relative file hashes without traversing linked directories."""
    result = {}
    if root.is_symlink() and not root.is_file():
        return {'.': file_identity(root)}
    for directory, names, files in os.walk(root, followlinks=False):
        base = Path(directory)
        names[:] = sorted(name for name in names if name not in ignored)
        for name in names:
            path = base / name
            if path.is_symlink():
                result[str(path.relative_to(root))] = file_identity(path)
        for name in sorted(files):
            path = base / name
            if (path.is_symlink() and not path.is_file()) or path.suffix in suffixes:
                result[str(path.relative_to(root))] = file_identity(path)
    return dict(sorted(result.items()))


def runtime_identity(package: Path) -> dict[str, str]:
    return tree_identity(package, RUNTIME_SUFFIXES)


def validation_identity(root: Path) -> dict[str, str]:
    selections = (
        ('tests', {'.py', '.yml', '.yaml', '.cjs'}),
        ('tests/fixtures', {'.sql', '.md', '.json', '.html', '.csv', '.txt', '.js', '.ts', '.css'}),
        ('skills', {'.py', '.sql', '.md'}),
        # Replayed by the delivery study, including the pre-rendered pages.
        ('docs/validation/v3.9/evidence', {'.gz', '.csv', '.json', '.jsonl'}),
        ('docs/validation/v3.9/reader', {'.html'}),
        ('agent-skills', {'.md', '.yaml'}),
        ('config/examples', {'.toml'}),
        ('examples', {'.py'}),
        ('scripts/dev', {'.py'}),
        ('scripts/validation', {'.py', '.yml', '.yaml', '.html', '.toml'}),
        ('.github/workflows', {'.py', '.yml', '.yaml'}),
        ('frontend', FRONTEND_SUFFIXES),
    )
    result = {}
    for directory, suffixes in selections:
        for relative, digest in tree_identity(
            root / directory, suffixes,
            ignored=FRONTEND_OUTPUTS if directory == 'frontend' else frozenset(),
        ).items():
            name = directory if relative == '.' else directory + '/' + relative
            result[name] = digest
    # The build embeds the English README and license. Deployment tests run
    # examples from both READMEs.
    # Checkout attributes can change the contents of an otherwise identical tree.
    for relative in ('scripts/verify_installed.py', 'scripts/setup_sqlite_demo.py',
                     'docs/validation/v3.9/FIRST_RUN.html', 'docs/validation/v3.9/V3_9_0B1_ZH.html',
                     'sample_data/demo.db', 'mcp_config.json', '.gitignore', 'frontend/.gitignore',
                     '.gitattributes', 'README.md', 'README_ZH.md', 'LICENSE'):
        path = root / relative
        if path.is_file():
            result[relative] = file_identity(path)
    return dict(sorted(result.items()))
