"""Local, single-owner workspace. A new HEAD only selects a snapshot for future starts."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from difflib import unified_diff
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from uuid import uuid4

from .bundle import Change, Rejected, initial, render, apply, require, validate

MAX_SIZE = 4 * 1024 * 1024


def _canonical(value: dict) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def _digest(value: dict) -> str:
    return sha256(_canonical(value)).hexdigest()


def _now():
    return datetime.now(timezone.utc).isoformat()


def _id(value):
    require(isinstance(value, str) and re.fullmatch("[a-f0-9]{64}", value), "invalid_revision")
    return value


def _read(path: Path) -> bytes:
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= MAX_SIZE, "missing_or_invalid_file")
    return path.read_bytes()


def _load(folder: Path, key: str):
    raw = _read(folder / _id(key))
    require(sha256(raw).hexdigest() == key, "record_changed")
    return json.loads(raw)


def _write(path: Path, data: bytes) -> None:
    require(len(data) <= MAX_SIZE, "record_too_large")
    with path.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _save(folder, data):
    key = _digest(data)
    path = folder / key
    if path.exists():
        _load(folder, key)
    else:
        _write(path, _canonical(data))
    return key


def _manifest(data):
    files = render(data)
    return {name: sha256(content).hexdigest() for name, content in files.items()}


def _snapshot(root: Path, data: dict) -> str:
    # Normalize object ordering once, including the initial TOML loaded by the operator.
    data = json.loads(_canonical(data))
    snapshot = {"files": _manifest(data), "data": data}
    key = _digest(snapshot)
    path = root / "versions" / key
    if not path.exists():
        with TemporaryDirectory(dir=root) as stage:
            folder = Path(stage) / "version"
            (folder / "skills").mkdir(parents=True)
            for name, content in render(data).items():
                (folder / name).parent.mkdir(exist_ok=True)
                _write(folder / name, content)
            _write(folder / "manifest.json", _canonical(snapshot))
            validate(folder, data)
            folder.rename(path)
    _inspect(root, key)
    return key


def _inspect(root: Path, key: str):
    directory = root / "versions" / _id(key)
    require(directory.is_dir() and not directory.is_symlink(), "invalid_snapshot")
    raw = _read(directory / "manifest.json")
    require(sha256(raw).hexdigest() == key, "manifest_changed")
    record = json.loads(raw)
    data = record["data"]
    expected = record["files"]
    require(_manifest(data) == expected, "rendering_changed_review_required")
    seen = set()
    directories = {"skills", *("skills/" + name for name in data["reports"])}
    for path in directory.rglob("*"):
        name = path.relative_to(directory).as_posix()
        require(not path.is_symlink(), "snapshot_changed")
        if path.is_dir():
            require(name in directories, "snapshot_changed")
        elif name != "manifest.json":
            require(name in expected and sha256(_read(path)).hexdigest() == expected[name], "snapshot_changed")
            seen.add(name)
    require(seen == expected.keys(), "snapshot_incomplete")
    return data, validate(directory, data)


@dataclass(frozen=True)
class Workspace:
    root: Path

    def _check(self):
        for path in [self.root, *(self.root / name for name in ("versions", "history", "proposals", "approvals"))]:
            require(path.is_dir() and not path.is_symlink(), "invalid_workspace")

    @contextmanager
    def _writer(self):
        self._check()
        lock = self.root / "publishing.lock"
        try:
            _write(lock, str(os.getpid()).encode())
        except FileExistsError:
            raise Rejected("workspace_busy") from None
        try:
            yield
        finally:
            lock.unlink()

    def _current(self):
        self._check()
        head = _id(_read(self.root / "HEAD").decode())
        return head, _load(self.root / "history", head)

    def _advance(self, snapshot, previous, reason, proposal=None):
        record = dict(snapshot=snapshot, previous=previous, action=reason, proposal=proposal, at=_now())
        revision = _save(self.root / "history", record)
        with TemporaryDirectory(dir=self.root) as folder:
            pending = Path(folder) / "HEAD"
            _write(pending, revision.encode())
            os.replace(pending, self.root / "HEAD")
        return dict(revision=revision, **record, running_host="unverified", restart_required=True)

    def create(self, config: Path):
        data = initial(config.resolve())
        try:
            self.root.mkdir(mode=0o700)
        except FileExistsError:
            raise Rejected("workspace_exists") from None
        for name in ("versions", "history", "proposals", "approvals"):
            (self.root / name).mkdir()
        _write(self.root / ".gitignore", b"*\n")
        with self._writer():
            return self._advance(_snapshot(self.root, data), None, "initialize")

    def active(self):
        _, head = self._current()
        return _inspect(self.root, head["snapshot"])[1]

    def status(self, report_name=None):
        revision, head = self._current()
        data, cfg = _inspect(self.root, head["snapshot"])
        alias, db = next(iter(cfg.connections.items()))
        report = None
        if report_name is not None:
            require(report_name in data["reports"], "report_not_found")
            report = data["reports"][report_name]
        return dict(revision=revision, **head, running_host="unverified", alias=alias, backend=db.db_type,
                    tables=sorted(db.policy.allowed_tables), reports=sorted(data["reports"]), report=report,
                    query_seconds=db.query_timeout_seconds, result_rows=cfg.server.limits.result_rows,
                    result_chars=cfg.server.limits.result_chars, apps_enabled=cfg.server.apps.enabled)

    def propose(self, expected: str, change: Change):
        require(len(_canonical(change.model_dump())) <= 65536, "proposal_too_large")
        with self._writer():
            head, before = self._current()
            require(head == expected, "stale_revision")
            data, _ = _inspect(self.root, before["snapshot"])
            apply(data, change)
            key = _snapshot(self.root, data)
            require(key != before["snapshot"], "unchanged")
            identifier = _save(self.root / "proposals", dict(
                baseline=head, candidate=key, action=change.operation,
                report=change.report.name if change.report else None,
                nonce=uuid4().hex, at=_now()))
            return dict(id=identifier, baseline=head, candidate=key, state="pending_local_review", published=False)

    def _pending(self, identifier):
        head, before = self._current()
        proposal = _load(self.root / "proposals", identifier)
        require(head == proposal["baseline"], "stale_revision")
        prior, _ = _inspect(self.root, before["snapshot"])
        candidate, cfg = _inspect(self.root, proposal["candidate"])
        return proposal, prior, candidate, cfg

    def review(self, identifier):
        proposal, prior, candidate, _ = self._pending(identifier)
        left, right = render(prior), render(candidate)
        diff = []
        for name in sorted(left.keys() | right.keys()):
            old, new = (side.get(name, b"").decode().splitlines(keepends=True) for side in (left, right))
            for line in unified_diff(old, new, fromfile="current/" + name, tofile="proposed/" + name):
                diff.append(line)
                if not line.endswith("\n"):
                    diff.append("\n\\ No newline at end of file\n")
        return dict(id=identifier, **proposal, diff="".join(diff), published=False)

    async def preview(self, identifier, params):
        from ..core.runtime import GatewayRuntime
        from ..core.types import NullContext
        from ..skills.tools import execute_query_skill

        proposal, _, _, cfg = self._pending(identifier)
        require(proposal["report"], "report_proposal_required")
        runtime = GatewayRuntime(cfg)
        try:
            result = await execute_query_skill(runtime, proposal["report"], params, NullContext(),
                                               connection_id=cfg.server.server.default_connection)
            return dict(id=identifier, published=False, result=result.structured_content)
        finally:
            runtime.close()

    def approve(self, identifier, minutes=60):
        require(type(minutes) is int and 1 <= minutes <= 1440, "invalid_approval_duration")
        with self._writer():
            self._pending(identifier)
            path = self.root / "approvals" / identifier
            require(not path.exists(), "already_reviewed")
            approved_at = datetime.fromisoformat(_now())
            expires = (approved_at + timedelta(minutes=minutes)).isoformat()
            _write(path, _canonical(dict(id=identifier, at=approved_at.isoformat(), expires=expires)))
            return dict(id=identifier, approved=True, expires=expires, published=False)

    def revoke(self, identifier):
        with self._writer():
            self._pending(identifier)
            path = self.root / "approvals" / identifier
            require(path.is_file(), "approval_required")
            path.unlink()
            return dict(id=identifier, approved=False, published=False)

    def publish(self, identifier):
        with self._writer():
            proposal, _, _, _ = self._pending(identifier)
            path = self.root / "approvals" / identifier
            require(path.is_file(), "approval_required")
            try:
                receipt = json.loads(_read(path))
                require(receipt["id"] == identifier, "approval_required")
                start = datetime.fromisoformat(receipt["at"])
                end = datetime.fromisoformat(receipt["expires"])
                current = datetime.fromisoformat(_now())
            except (TypeError, KeyError, ValueError):
                raise Rejected("approval_required") from None
            require(start.tzinfo == end.tzinfo == current.tzinfo and start <= current < end
                    and end - start <= timedelta(days=1), "approval_expired_or_clock_changed")
            return self._advance(proposal["candidate"], proposal["baseline"], "publish", identifier)

    def rollback(self, expected):
        with self._writer():
            head, current = self._current()
            require(head == expected, "stale_revision")
            require(current["previous"], "no_previous_revision")
            previous = _load(self.root / "history", current["previous"])
            _inspect(self.root, previous["snapshot"])
            return self._advance(previous["snapshot"], head, "rollback")
