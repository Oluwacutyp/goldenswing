"""Durable state-file seam — one way state reaches disk.

Every persisted store (risk guards, desk ledger, trade journal,
forecast calibration, validity weights, warm-resume store) used
to hand-roll its own write: fixed tmp names two writers could
collide on, no fsync (a power loss could resurrect a zero-length
or stale file after ``replace``), bare ``NaN`` tokens strict
parsers reject, appends concatenated onto a torn final line so
the crash fragment AND the next record both vanished, and
quarantine renames that overwrote the previous quarantine.

The seam, modelled on ThesisStateStore (the one store that
already did this right):

- :func:`atomic_write_text` / :func:`atomic_write_json` —
  unique tmp in the same directory, flush + fsync, replace,
  fsync the directory where the platform supports it.  JSON is
  strict: non-finite floats sanitize to ``null`` (absent data),
  never bare ``NaN``.
- :func:`append_jsonl` — one strict-JSON line, thread-safe per
  path; a torn final line (crash mid-append, no trailing
  newline) is quarantined with a newline first so the fragment
  stays one countable bad line and the new record survives.
  ``fsync=True`` for money records (open/close), off for
  high-volume evaluation chatter.
- :func:`quarantine` — rename a corrupt state file aside,
  NEVER overwriting an earlier quarantine.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path

from .finite import sanitize_finite

_append_locks: dict[str, threading.Lock] = {}
_append_locks_guard = threading.Lock()


def _lock_for(path: Path) -> threading.Lock:
    key = str(path.resolve()) if path.parent.exists() else str(path)
    with _append_locks_guard:
        return _append_locks.setdefault(key, threading.Lock())


def fsync_dir(path: Path) -> None:
    """Make a rename/creation durable where supported (POSIX).
    Windows has no directory fsync; the file fsync + replace
    still bounds the loss to the last write."""
    try:
        fd = os.open(str(path), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def atomic_write_text(path: str | Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".",
                               suffix=".tmp",
                               dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    fsync_dir(path.parent)


def atomic_write_json(path: str | Path, obj, **kw) -> None:
    """Atomic strict-JSON write: non-finite -> null, always."""
    kw.setdefault("allow_nan", False)
    atomic_write_text(
        path, json.dumps(sanitize_finite(obj), **kw))


def quarantine(path: str | Path) -> Path | None:
    """Rename ``path`` aside as evidence; never overwrite an
    earlier quarantine.  Returns the quarantine path or None."""
    path = Path(path)
    if not path.exists():
        return None
    # Established naming: state.json -> state.corrupt, then
    # state.corrupt2, ... — never overwriting earlier evidence.
    dest = path.with_suffix(".corrupt")
    n = 1
    while dest.exists():
        n += 1
        dest = path.with_suffix(f".corrupt{n}")
    try:
        path.rename(dest)
    except OSError:
        return None
    fsync_dir(path.parent)
    return dest


def append_jsonl(path: str | Path, record: dict, *,
                 fsync: bool = False, default=None) -> None:
    """Append one strict-JSON record line, torn-tail safe.

    If the file does not end in a newline, a previous append
    died mid-line: the fragment is terminated first so it
    remains exactly one bad line for readers to count, instead
    of swallowing this record into the same unparseable line.
    """
    path = Path(path)
    line = json.dumps(sanitize_finite(record), allow_nan=False,
                      default=default) + "\n"
    with _lock_for(path):
        path.parent.mkdir(parents=True, exist_ok=True)
        prefix = ""
        try:
            if path.stat().st_size > 0:
                with path.open("rb") as fh:
                    fh.seek(-1, os.SEEK_END)
                    if fh.read(1) != b"\n":
                        prefix = "\n"
        except FileNotFoundError:
            pass
        existed = path.exists()
        with path.open("a", encoding="utf-8") as fh:
            fh.write(prefix + line)
            fh.flush()
            if fsync:
                os.fsync(fh.fileno())
        if not existed:
            fsync_dir(path.parent)
