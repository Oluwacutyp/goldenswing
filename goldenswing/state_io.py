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
import re
import tempfile
import threading
import time
from pathlib import Path

from .finite import sanitize_finite

#: Windows reserved device names: a file (or directory) whose
#: stem is one of these — with ANY extension — is the device,
#: not a file.  ``CON.jsonl`` writes to the console, ``NUL``
#: discards the journal silently, ``COM1``/``LPT9`` block on a
#: serial/parallel port.  Superscript COM/LPT digits are
#: reserved by the same Win32 rule.
_RESERVED_STEMS = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {f"COM{d}" for d in "123456789\u00b9\u00b2\u00b3"}
    | {f"LPT{d}" for d in "123456789\u00b9\u00b2\u00b3"})
_ILLEGAL_CHARS = frozenset('<>:"|?*')
_ENV_VAR_RE = re.compile(r"%[A-Za-z_][A-Za-z0-9_]*%")


def validate_state_path(path: str | Path, *,
                        what: str = "state path",
                        allow_dir: bool = False) -> Path:
    """A path the package may CREATE a file at, or ValueError.

    Windows-degenerate shapes fail closed with a clear error
    instead of a silent write to a device / a different file
    than the one named: reserved device stems (CON/NUL/COM1/
    LPT9 + any extension, any component), trailing dot/space
    (Win32 strips them — the file created is not the file
    named, and two spellings collide), ADS colons
    (``j.jsonl:hidden``), drive-relative paths (``C:j.jsonl``
    resolves against a per-drive cwd nobody here controls),
    NUL/control/illegal characters, unexpanded ``~``/``%VAR%``
    (a literal ``~`` directory is never what was meant), and
    components past the 255-byte filesystem limit.  Legitimate
    Windows shapes — ``C:\\data\\j.jsonl``, UNC shares, spaces
    and unicode inside a name — pass untouched.  Applied on
    every platform: a journal created on Linux under a device
    name is unreadable-by-name on the MT5 box it moves to.
    """
    raw = os.fspath(path) if isinstance(
        path, (str, os.PathLike)) else None
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"{what} is empty: {path!r}")
    if "\x00" in raw:
        raise ValueError(f"{what} contains a NUL byte: {raw!r}")
    text = raw
    # Drive prefix: C:\ or C:/ is absolute and fine; C:foo is
    # drive-relative and refused.  UNC \\srv\share is fine.
    if len(text) >= 2 and text[1] == ":" and text[0].isalpha():
        if len(text) == 2 or text[2] not in "\\/":
            raise ValueError(
                f"{what} is drive-relative (resolves against "
                f"a per-drive cwd): {raw!r}")
        text = text[2:]
    if text.startswith("~") and (
            len(text) == 1 or text[1] in "\\/"):
        raise ValueError(
            f"{what} starts with an unexpanded '~': {raw!r}")
    if _ENV_VAR_RE.search(text):
        raise ValueError(
            f"{what} contains an unexpanded %VAR%: {raw!r}")
    parts = re.split(r"[\\/]+", text)
    # Leading/trailing separators produce empty edge parts;
    # a trailing separator means the path names a directory,
    # not a file this seam may create (unless the caller is
    # validating a directory path itself).
    if parts and parts[-1] == "" and len(parts) > 1 \
            and not allow_dir:
        raise ValueError(
            f"{what} ends in a separator (names a directory, "
            f"not a file): {raw!r}")
    components = [p for p in parts if p != ""]
    if not components:
        raise ValueError(f"{what} names no file: {raw!r}")
    for i, comp in enumerate(components):
        last = i == len(components) - 1
        if comp in (".", ".."):
            if last and not allow_dir:
                raise ValueError(
                    f"{what} names no file: {raw!r}")
            continue
        if comp != comp.rstrip(". "):
            raise ValueError(
                f"{what} component {comp!r} ends in a dot or "
                f"space (Win32 strips it — a different file "
                f"would be created): {raw!r}")
        stem = comp.split(".", 1)[0].rstrip(". ").upper()
        if stem in _RESERVED_STEMS:
            raise ValueError(
                f"{what} component {comp!r} is a Windows "
                f"reserved device name — writing it would go "
                f"to the device, not a file: {raw!r}")
        bad = [c for c in comp
               if c in _ILLEGAL_CHARS or ord(c) < 32
               or ord(c) == 127]
        if bad:
            kind = ("an ADS colon" if bad == [":"]
                    else f"illegal character {bad[0]!r}")
            raise ValueError(
                f"{what} component {comp!r} contains {kind}: "
                f"{raw!r}")
        if len(comp.encode("utf-8", "surrogatepass")) > 255:
            raise ValueError(
                f"{what} component exceeds the 255-byte "
                f"filesystem limit: {comp[:40]!r}...")
    return Path(path)


def sanitize_name_component(value, *, fallback: str = "run",
                            max_len: int = 64) -> str:
    """One safe filename component from an untrusted token
    (run_id and friends): separators, ADS colons, illegal and
    control characters, surrogates and trailing dots/spaces
    become ``-``; a reserved-device stem is prefixed; length
    is bounded.  Never empty, never a device, never a path."""
    text = str(value) if value is not None else ""
    text = text.encode("utf-8", "replace").decode("utf-8")
    text = "".join(
        "-" if (c in _ILLEGAL_CHARS or c in "\\/"
                or ord(c) < 32 or ord(c) == 127) else c
        for c in text)
    text = text.strip(". ")[:max_len].rstrip(". ")
    if not text:
        return fallback
    if text.split(".", 1)[0].upper() in _RESERVED_STEMS:
        text = f"{fallback}-{text}"
    return text


def safe_tmp_prefix(name: str) -> str:
    """mkstemp prefix for a sibling temp of ``name``.

    The naive ``name + "."`` prefix makes the TEMP file a
    device when the target stem is reserved (``CON.<rand>.tmp``
    is still CON) and overflows the component limit for a
    near-255-char target.  The prefix is sanitized + bounded;
    uniqueness is mkstemp's random infix, not the prefix."""
    return sanitize_name_component(
        Path(str(name)).name, fallback="state",
        max_len=48) + "."

_append_locks: dict[str, threading.RLock] = {}
_append_locks_guard = threading.Lock()


def _lock_for(path: Path) -> threading.RLock:
    # Canonicalize unconditionally: a relative path whose
    # parent does not exist yet and the same file named
    # absolutely after mkdir must share ONE lock, or two
    # writers interleave lines into torn records.  RLock: the
    # seam's own operations (atomic write vs quarantine vs
    # append on one path) serialize against each other, and a
    # serializer callback re-entering the seam on the same
    # thread must not self-deadlock (conc4a).
    key = str(path.resolve())
    with _append_locks_guard:
        return _append_locks.setdefault(key, threading.RLock())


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
    # A reserved/ADS/trailing-dot destination is a device or
    # a different file than named: refuse before any replace.
    validate_state_path(dst, what="replace destination")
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
    path = validate_state_path(path)
    # Serialize against append/quarantine/other writers on the
    # same path (conc4a): quarantine's link+unlink racing this
    # replace could unlink the fresh state just landed.
    with _lock_for(path):
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=safe_tmp_prefix(path.name),
                                   suffix=".tmp",
                                   dir=str(path.parent))
        try:
            # Bytes, surrogate-safe: a lone surrogate in state text
            # (a mangled broker string) degrades to U+FFFD instead
            # of crashing the write and losing the whole record.
            data = str(text).encode("utf-8", "replace")
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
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
    try:
        path = validate_state_path(path, what="quarantine path")
    except ValueError:
        # A device/ADS path has no file to preserve; linking
        # CON.corrupt would write the console.  Refuse.
        return None
    # Serialize against the seam's writers on this path, and
    # verify identity before unlink/rename (conc4a): a writer
    # in ANOTHER process can still replace the path between
    # link and unlink — unlinking then deletes the FRESH state,
    # not the corrupt evidence.  Only the exact inode captured
    # here may be removed; a different inode at the path is a
    # new file that stays.
    with _lock_for(path):
        try:
            identity = _file_identity(path)
        except OSError:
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
                    if _file_identity(path) != identity:
                        return None  # fresh file; not ours to move
                except OSError:
                    return None
                try:
                    path.rename(dest)
                except OSError:
                    return None
                break
            try:
                replaced = _file_identity(path) != identity
            except OSError:
                replaced = True  # already gone; evidence is linked
            if replaced:
                break  # fresh state at path stays; dest is evidence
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


def _file_identity(path: Path) -> tuple[int, int]:
    st = path.stat()
    return (st.st_dev, st.st_ino)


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
    path = validate_state_path(path, what="journal path")
    # ensure_ascii: a surrogate that survived sanitization
    # (via ``default=str`` on an exotic value) is \uXXXX-escaped
    # on disk, never raw bytes a strict reader chokes on.
    line = json.dumps(sanitize_finite(record), allow_nan=False,
                      ensure_ascii=True,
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
                if written <= 0:
                    # A zero/negative write (full or degenerate
                    # fd) spun here forever holding the append
                    # lock, wedging every later writer (conc4a).
                    raise OSError(
                        "append_jsonl: os.write made no progress "
                        f"({written} bytes) writing {path}")
                data = data[written:]
            if fsync:
                os.fsync(fd)
        finally:
            os.close(fd)
        if not existed:
            fsync_dir(path.parent)
