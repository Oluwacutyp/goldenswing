"""Crash-journaled multi-file publish.

A publish that swaps several files (vertical bundle +
sidecar, gate verdict + basis sidecar, context map) used
to be single-transaction only while the process lived:
a crash mid-swap left a sha mismatch a validator refused
but nothing recovered. This module journals the swap so
the next run recovers deterministically:

- stage every new file + copy-backup every original,
  fsync both, then write the journal (schema, txid,
  per-file old/new sha256, staged/backup names, modes)
  and fsync journal + directory. That is the prepare
  point: before it, targets are untouched; after it,
  recovery can always finish the job one way or other.
- swap staged -> target in caller order (commit marker
  last), fsync directory, delete backups + journal.
- recovery (recover_publish): if the commit file (last
  in journal order) already carries its new sha, roll
  FORWARD (swap remaining staged files, verified by
  sha); otherwise roll BACK to the backups. Either way
  the directory ends byte-identical to the pre- or
  post-publish state, never a mix. A target carrying
  neither old nor new sha is foreign modification:
  recovery refuses by name and keeps the journal.
  Staged/backup bytes that do not match the journal sha
  likewise refuse; nothing is guessed.
- a journal already present blocks a new publish until
  recovered (publish refuses naming recovery owed), and
  readers use journal_blocks() to refuse half-published
  state instead of validating a mix.

Legacy directories without a journal are untouched by
recovery except orphan stage/backup cleanup (a crash
before the prepare point leaves only orphans; targets
were never swapped). Charge/populations unchanged:
this moves bytes, it stamps nothing.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import secrets
import stat as _stat
from pathlib import Path

JOURNAL_NAME = ".publish-journal.json"
LOCK_NAME = ".publish-journal.lock"
_SCHEMA = "publish-journal/1"
_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-]*")
_SHA_RE = re.compile(r"[0-9a-f]{64}")
_TXID_RE = re.compile(r"[0-9a-f]{16}")
_STAGE_PREFIX = ".journal-stage-"
_BACKUP_PREFIX = ".journal-backup-"


class PublishRefused(ValueError):
    """Named refusal; journal (if any) is kept."""


class SimulatedCrash(BaseException):
    """Test fault: process death. Publish must not run
    rollback/cleanup for this; the journal recovers."""


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _fsync_dir(directory: Path) -> None:
    fd = os.open(str(directory), os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write_fsync(path: Path, raw: bytes, mode: int) -> None:
    fd = os.open(str(path),
                 os.O_WRONLY | os.O_CREAT | os.O_EXCL
                 | getattr(os, "O_NOFOLLOW", 0), mode)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
    except BaseException:
        try:
            os.unlink(path)
        except OSError:
            pass
        raise
    os.chmod(path, mode)


def _regular(path: Path) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return (_stat.S_ISREG(info.st_mode)
            and info.st_nlink == 1)


def _check_dir(directory) -> Path:
    if type(directory) is not str \
            and not isinstance(directory, Path):
        raise PublishRefused(
            f"publish dir junk: {type(directory).__name__}")
    directory = Path(directory)
    _abs = directory if directory.is_absolute() \
        else Path.cwd() / directory
    if directory.is_symlink() or not directory.is_dir() \
            or any(parent.is_symlink()
                   for parent in _abs.parents):
        raise PublishRefused(
            f"publish dir missing/aliased: {directory}")
    return directory


def _check_name(name) -> str:
    if type(name) is not str or not _NAME_RE.fullmatch(name) \
            or ".." in name or name == JOURNAL_NAME \
            or name != name.strip() or name.endswith(".") \
            or len(name.encode("utf-8")) > 200:
        raise PublishRefused(f"publish file name junk: {name!r}")
    return name


def _journal_path(directory: Path) -> Path:
    return directory / JOURNAL_NAME


def _load_journal(directory: Path) -> dict | None:
    """Parsed+validated journal, None when absent.
    Junk journal refuses by name (never guessed away)."""
    path = _journal_path(directory)
    if not os.path.lexists(path):
        return None
    if not _regular(path):
        raise PublishRefused(
            f"publish journal aliased: {path}; "
            "recovery owed, refusing")
    def _no_dupes(pairs):
        doc = {}
        for k, v in pairs:
            if k in doc:
                raise ValueError(f"duplicate key {k!r}")
            doc[k] = v
        return doc

    def _no_constant(name):
        raise ValueError(f"non-finite constant {name}")

    try:
        doc = json.loads(
            path.read_bytes().decode("utf-8"),
            object_pairs_hook=_no_dupes,
            parse_constant=_no_constant)
    except (OSError, ValueError, UnicodeDecodeError,
            RecursionError) as exc:
        raise PublishRefused(
            f"publish journal unreadable: {exc}; "
            "recovery owed, refusing") from exc
    if type(doc) is not dict or set(doc) != {
            "schema", "txid", "files"} \
            or doc.get("schema") != _SCHEMA \
            or type(doc.get("txid")) is not str \
            or not _TXID_RE.fullmatch(doc["txid"]) \
            or type(doc.get("files")) is not list \
            or not doc["files"]:
        raise PublishRefused(
            "publish journal schema junk; recovery owed, "
            "refusing")
    txid = doc["txid"]
    seen = set()
    for entry in doc["files"]:
        if type(entry) is not dict or set(entry) != {
                "name", "staged", "backup", "new_sha256",
                "old_sha256", "mode"}:
            raise PublishRefused(
                "publish journal entry junk; recovery "
                "owed, refusing")
        name = _check_name(entry["name"])
        if name in seen:
            raise PublishRefused(
                "publish journal duplicate file; "
                "recovery owed, refusing")
        seen.add(name)
        if entry["staged"] != f"{_STAGE_PREFIX}{txid}-{name}" \
                or type(entry["new_sha256"]) is not str \
                or not _SHA_RE.fullmatch(entry["new_sha256"]) \
                or type(entry["mode"]) is not int \
                or isinstance(entry["mode"], bool) \
                or not 0 <= entry["mode"] <= 0o7777:
            raise PublishRefused(
                "publish journal entry junk; recovery "
                "owed, refusing")
        if entry["old_sha256"] is None:
            if entry["backup"] is not None:
                raise PublishRefused(
                    "publish journal backup junk; "
                    "recovery owed, refusing")
        elif type(entry["old_sha256"]) is not str \
                or not _SHA_RE.fullmatch(entry["old_sha256"]) \
                or entry["backup"] != \
                f"{_BACKUP_PREFIX}{txid}-{name}":
            raise PublishRefused(
                "publish journal backup junk; recovery "
                "owed, refusing")
    return doc


def journal_blocks(directory, names=None) -> str | None:
    """Reader guard: refusal naming recovery owed when a
    journal covers any of `names` (all files when None),
    else None. Read-only; junk journal also blocks."""
    try:
        directory = _check_dir(directory)
        doc = _load_journal(directory)
    except PublishRefused as exc:
        return str(exc)
    if doc is None:
        return None
    covered = [e["name"] for e in doc["files"]]
    if names is not None:
        if type(names) is str:
            names = [names]
        covered = [n for n in covered if n in set(names)]
        if not covered:
            return None
    return ("publish journal present for "
            + ", ".join(covered)
            + "; crash recovery owed before reading "
            "(recover_publish), refusing half-published "
            "state")


def _acquire_lock(directory: Path):
    """flock held on an fd: kernel releases on process
    death, so a crash never bricks the directory and a
    live publisher is never recovered under. Returns
    the fd (close to release); lock file persists."""
    path = directory / LOCK_NAME
    if os.path.lexists(path) and not _regular(path):
        raise PublishRefused(
            f"publish lock aliased: {path}")
    fd = os.open(str(path), os.O_RDWR | os.O_CREAT
                 | getattr(os, "O_NOFOLLOW", 0), 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        os.close(fd)
        raise PublishRefused(
            "publish lock held by a live publisher/"
            "recovery; refusing") from exc
    return fd


def _release_lock(fd) -> None:
    if fd is not None:
        try:
            os.close(fd)
        except OSError:
            pass


def _cleanup(directory: Path, doc: dict) -> None:
    for entry in doc["files"]:
        for key in ("staged", "backup"):
            name = entry[key]
            if name is not None:
                try:
                    os.unlink(directory / name)
                except OSError:
                    pass
    try:
        os.unlink(_journal_path(directory))
    except OSError:
        pass
    _fsync_dir(directory)


def _recheck(directory: Path, entry, state) -> None:
    """Foreign modification between classify/backup and
    swap must not be silently overwritten."""
    target = directory / entry["name"]
    if state == "missing":
        if os.path.lexists(target):
            raise PublishRefused(
                f"publish recovery: {entry['name']} "
                "reappeared foreign; journal kept")
        return
    expected = entry["new_sha256"] if state == "new" \
        else entry["old_sha256"]
    if expected is None:
        if os.path.lexists(target):
            raise PublishRefused(
                f"publish recovery: {entry['name']} "
                "foreign; journal kept")
        return
    if not _regular(target) or _sha(
            target.read_bytes()) != expected:
        raise PublishRefused(
            f"publish recovery: {entry['name']} changed "
            "foreign before swap; journal kept")


def recover_publish(directory, _lock_held=False) -> dict:
    """Recover a crashed publish deterministically.

    Returns {action: none|orphans_cleaned|rolled_back|
    rolled_forward, files: [...]}. Idempotent: a second
    call after recovery is action=none. Refuses (journal
    kept) on foreign modification or staged/backup sha
    mismatch -- recovery never guesses."""
    directory = _check_dir(directory)
    _fd = None if _lock_held else _acquire_lock(directory)
    try:
        return _recover_locked(directory)
    finally:
        _release_lock(_fd)


def _recover_locked(directory: Path) -> dict:
    doc = _load_journal(directory)
    if doc is None:
        orphans = []
        _orphan_re = re.compile(
            r"(?:\.journal-(?:stage|backup)-[0-9a-f]{16}-"
            r"[A-Za-z0-9][A-Za-z0-9_.+\- ]*"
            r"|\.journal-tmp-[0-9a-f]{16})")
        for child in sorted(directory.iterdir()):
            if _orphan_re.fullmatch(child.name) \
                    and _regular(child):
                os.unlink(child)
                orphans.append(child.name)
        if orphans:
            _fsync_dir(directory)
            return {"action": "orphans_cleaned",
                    "files": orphans}
        return {"action": "none", "files": []}

    entries = doc["files"]
    # Classify every target before touching anything.
    states = []
    for entry in entries:
        target = directory / entry["name"]
        if os.path.lexists(target):
            if not _regular(target):
                raise PublishRefused(
                    f"publish recovery: target aliased "
                    f"{entry['name']}; journal kept")
            current = _sha(target.read_bytes())
            if current == entry["new_sha256"]:
                states.append("new")
            elif entry["old_sha256"] is not None \
                    and current == entry["old_sha256"]:
                states.append("old")
            else:
                raise PublishRefused(
                    f"publish recovery: {entry['name']} "
                    "carries neither old nor new sha "
                    "(foreign modification); journal kept, "
                    "refusing to guess")
        elif entry["old_sha256"] is None:
            states.append("old")
        else:
            states.append("missing")

    commit_new = states[-1] == "new" and \
        entries[-1]["old_sha256"] != \
        entries[-1]["new_sha256"]
    if commit_new:
        # Roll forward: remaining staged files verified
        # by sha before any swap.
        for entry, state in zip(entries, states):
            if state == "new":
                continue
            staged = directory / entry["staged"]
            if not _regular(staged) or _sha(
                    staged.read_bytes()) \
                    != entry["new_sha256"]:
                raise PublishRefused(
                    f"publish recovery: staged "
                    f"{entry['name']} missing/sha "
                    "mismatch; journal kept")
        for entry, state in zip(entries, states):
            if state != "new":
                _recheck(directory, entry, state)
                os.chmod(directory / entry["staged"],
                         entry["mode"])
                os.replace(directory / entry["staged"],
                           directory / entry["name"])
        _fsync_dir(directory)
        _cleanup(directory, doc)
        return {"action": "rolled_forward",
                "files": [e["name"] for e in entries]}
    # Roll back: backups verified by sha before any swap.
    for entry, state in zip(entries, states):
        if state == "old":
            continue
        if entry["old_sha256"] is None:
            continue  # created by publish; unlink below
        backup = directory / entry["backup"]
        if not _regular(backup) or _sha(
                backup.read_bytes()) \
                != entry["old_sha256"]:
            raise PublishRefused(
                f"publish recovery: backup "
                f"{entry['name']} missing/sha mismatch; "
                "journal kept")
    for entry, state in reversed(list(zip(entries, states))):
        if state == "old":
            continue
        target = directory / entry["name"]
        _recheck(directory, entry, state)
        if entry["old_sha256"] is None:
            os.unlink(target)
        else:
            os.chmod(directory / entry["backup"],
                     entry["mode"])
            os.replace(directory / entry["backup"], target)
    _fsync_dir(directory)
    _cleanup(directory, doc)
    return {"action": "rolled_back",
            "files": [e["name"] for e in entries]}


def publish_files(directory, writes, *, _crash_hook=None):
    """Journaled publish of [(name, bytes), ...] in order
    (commit marker last). Returns the txid.

    Refuses when a journal is already present (recovery
    owed), on aliased targets, junk names/bytes. A normal
    OSError mid-swap rolls back through the journal; a
    SimulatedCrash from _crash_hook (test fault) leaves
    journal+staged+backups exactly as process death
    would, for recover_publish."""
    directory = _check_dir(directory)
    if _load_journal(directory) is not None:
        raise PublishRefused(
            "publish journal present; crash recovery "
            "owed before publishing (recover_publish)")
    if type(writes) is not list or not writes:
        raise PublishRefused("publish writes junk/empty")
    prepared = []
    seen = set()
    for item in writes:
        if type(item) is not tuple or len(item) != 2:
            raise PublishRefused("publish write junk")
        name, raw = item
        name = _check_name(name)
        if name in seen:
            raise PublishRefused(
                f"publish duplicate file {name}")
        seen.add(name)
        if type(raw) is not bytes:
            raise PublishRefused(
                f"publish bytes junk for {name}")
        target = directory / name
        if os.path.lexists(target) and not _regular(target):
            raise PublishRefused(
                f"publish target aliased: {name}")
        prepared.append((name, raw))

    txid = secrets.token_hex(8)
    _lock_fd = _acquire_lock(directory)
    entries = []
    staged_paths = []
    try:
        for name, raw in prepared:
            target = directory / name
            mode = (target.stat().st_mode & 0o7777
                    if target.exists() else 0o644)
            staged = f"{_STAGE_PREFIX}{txid}-{name}"
            _write_fsync(directory / staged, raw, mode)
            staged_paths.append(directory / staged)
            backup = None
            old_sha = None
            if target.exists():
                old_raw = target.read_bytes()
                old_sha = _sha(old_raw)
                backup = f"{_BACKUP_PREFIX}{txid}-{name}"
                _write_fsync(directory / backup,
                             old_raw, mode)
                staged_paths.append(directory / backup)
            entries.append({
                "name": name, "staged": staged,
                "backup": backup,
                "new_sha256": _sha(raw),
                "old_sha256": old_sha, "mode": mode})
        doc = {"schema": _SCHEMA, "txid": txid,
               "files": entries}
        journal_raw = (json.dumps(
            doc, indent=2, sort_keys=True,
            allow_nan=False) + "\n").encode("utf-8")
        tmp = directory / f".journal-tmp-{txid}"
        _write_fsync(tmp, journal_raw, 0o644)
        os.replace(tmp, _journal_path(directory))
        _fsync_dir(directory)
    except BaseException:
        # Before the prepare point targets are untouched;
        # staged/backup/journal-tmp are orphans. Remove
        # what we made (a real crash here leaves orphans
        # recover_publish cleans; same end state).
        for path in staged_paths:
            try:
                os.unlink(path)
            except OSError:
                pass
        try:
            os.unlink(directory / f".journal-tmp-{txid}")
        except OSError:
            pass
        _release_lock(_lock_fd)
        raise

    try:
        for index, entry in enumerate(entries):
            _recheck(directory, entry, "old")
            os.chmod(directory / entry["staged"],
                     entry["mode"])
            os.replace(directory / entry["staged"],
                       directory / entry["name"])
            if _crash_hook is not None:
                _crash_hook(index, entry["name"])
        _fsync_dir(directory)
    except SimulatedCrash:
        _release_lock(_lock_fd)
        raise
    except (OSError, KeyboardInterrupt) as exc:
        try:
            result = recover_publish(directory, _lock_held=True)
        except PublishRefused as rb_exc:
            raise PublishRefused(
                f"publish failed ({exc}) and rollback "
                f"refused: {rb_exc}") from exc
        _release_lock(_lock_fd)
        raise PublishRefused(
            f"publish failed and "
            f"{result['action'].replace('_', ' ')}: "
            f"{exc}") from exc
    _cleanup(directory, doc)
    _release_lock(_lock_fd)
    return txid
