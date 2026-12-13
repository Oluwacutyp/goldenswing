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
import time
from pathlib import Path

from .finite import sanitize_finite

_append_locks: dict[str, threading.Lock] = {}
_append_locks_guard = threading.Lock()


def _lock_for(path: Path) -> threading.Lock:
    # Canonicalize unconditionally: a relative path whose
    # parent does not exist yet and the same file named
    # absolutely after mkdir must share ONE lock, or two
    # writers interleave lines into torn records.
    key = str(path.resolve())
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


def replace_with_retry(src: str | Path, dst: str | Path, *,
                       attempts: int = 12,
                       _sleep=time.sleep) -> None:
    """os.replace that survives a transiently-open destination.

    POSIX replace onto an open file is atomic and instant.
    Windows refuses (WinError 5/32, PermissionError) while any
    process holds the destination open — a reader mid-load, an
    antivirus scan, a backup agent — so a plain os.replace in
    the live state seam failed spuriously on the MT5 box and
    the write (risk state, desk ledger) was lost.  Bounded
    retry with backoff (~2.5s total) rides out the transient;
    a genuinely locked destination still raises, loudly.
    """
    delay = 0.02
    for attempt in range(max(1, attempts)):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            _sleep(delay)
            delay = min(delay * 1.6, 0.4)


def atomic_write_text(path: str | Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".",
                               suffix=".tmp",
                               dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8",
                       newline="") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        replace_with_retry(tmp, path)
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
    n = 1
    while True:
        dest = path.with_suffix(
            ".corrupt" if n == 1 else f".corrupt{n}")
        try:
            # link+unlink is exclusive: two concurrent
            # quarantines can never rename over each other's
            # evidence the way exists-check + rename could.
            os.link(path, dest)
        except FileExistsError:
            n += 1
            continue
        except OSError:
            # Filesystem without hard links: fall back to
            # rename, still refusing an occupied dest.
            if dest.exists():
                n += 1
                continue
            try:
                path.rename(dest)
            except OSError:
                return None
            break
        for attempt in range(12):
            try:
                path.unlink()
                break
            except PermissionError:
                # Windows: original held open transiently.
                if attempt == 11:
                    return None
                time.sleep(min(0.02 * 1.6 ** attempt, 0.4))
            except OSError:
                return None
        break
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
    if not isinstance(record, dict):
        # Every JSONL reader counts a non-object line as
        # damage: writing one is silent record loss, refused
        # loudly at the seam instead.
        raise TypeError(
            f"append_jsonl record must be a dict, "
            f"got {type(record).__name__}")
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
        # O_APPEND + one write of prefix+line: the kernel
        # positions at the true end atomically, so a second
        # process appending concurrently cannot interleave
        # inside this record the way buffered text writes can.
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT
                     | os.O_APPEND, 0o666)
        try:
            data = (prefix + line).encode("utf-8")
            while data:
                written = os.write(fd, data)
                data = data[written:]
            if fsync:
                os.fsync(fd)
        finally:
            os.close(fd)
        if not existed:
            fsync_dir(path.parent)
