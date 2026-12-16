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
import math
import os
import re
import stat
import tempfile
import threading
import time
import unicodedata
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
    | {f"COM{d}" for d in "0123456789\u00b9\u00b2\u00b3"}
    | {f"LPT{d}" for d in "0123456789\u00b9\u00b2\u00b3"})
_ILLEGAL_CHARS = frozenset('<>:"|?*')
_ENV_VAR_RE = re.compile(r"%[A-Za-z_][A-Za-z0-9_]*%")
_POSIX_ENV_RE = re.compile(
    r"\$(?:[A-Za-z_][A-Za-z0-9_]*|\{[A-Za-z_][A-Za-z0-9_]*\})")
_BIDI_CHARS = frozenset(
    "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\ufeff")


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
            len(text) == 1 or text[1] in "\\/"
            or text[1].isalnum() or text[1] in "_-."):
        # ~user is the same unexpanded-home shape as ~/ (win6c).
        raise ValueError(
            f"{what} starts with an unexpanded '~': {raw!r}")
    if _POSIX_ENV_RE.search(text):
        raise ValueError(
            f"{what} contains an unexpanded $VAR: {raw!r}")
    if _ENV_VAR_RE.search(text):
        raise ValueError(
            f"{what} contains an unexpanded %VAR%: {raw!r}")
    # Win32 device namespace (\\.\pipe\..., \\?\...) names a
    # device / bypasses normal path rules, never a state file.
    # The "." component was skipped below, so \\.
    # \pipe\evil validated as an ordinary relative path (win5c).
    if re.match(r"^[\\/]{2}[.?][\\/]", text):
        raise ValueError(
            f"{what} is in the Win32 device namespace: {raw!r}")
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
    if re.match(r"^[\\/]{2}[^\\/]", text):
        # UNC: \\server alone / \\server\\share name no file
        # (win6c); GLOBALROOT is the NT device namespace in
        # UNC clothing, never a share.
        if components[0].casefold() == "globalroot":
            raise ValueError(
                f"{what} is in the NT device namespace: {raw!r}")
        need = 2 if allow_dir else 3
        if len(components) < need:
            raise ValueError(
                f"{what} is a UNC server/share, not a "
                f"{'directory' if allow_dir else 'file'}: {raw!r}")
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
               if c in _ILLEGAL_CHARS or c in _BIDI_CHARS
               or ord(c) < 32 or ord(c) == 127]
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


def validate_state_dir(path: str | Path, *,
                       what: str = "state directory") -> Path:
    """A directory a store may own, or ValueError (win6c).

    ``""``/``"."``/``".."``/``"/"`` passed as a store directory
    named the cwd/root: clear()/cleanup_orphans() then deleted
    store-shaped files (and every ``*.tmp``) in a directory the
    store never owned.  A store dir must name a real component
    below some parent."""
    validated = validate_state_path(path, what=what, allow_dir=True)
    if validated.name in ("", ".", ".."):
        raise ValueError(
            f"{what} names no owned directory: {path!r}")
    return validated


def _clean_component(text: str, max_len: int) -> str:
    text = text.encode("utf-8", "replace").decode("utf-8")
    text = "".join(
        "-" if (c in _ILLEGAL_CHARS or c in "\\/"
                or c in _BIDI_CHARS
                or ord(c) < 32 or ord(c) == 127) else c
        for c in text)
    text = text.strip(". ")[:max_len].rstrip(". ")
    while len(text.encode("utf-8")) > 255 and text:
        text = text[:-1].rstrip(". ")
    return text


def sanitize_name_component(value, *, fallback: str = "run",
                            max_len: int = 64) -> str:
    """One safe filename component from an untrusted token
    (run_id and friends): separators, ADS colons, illegal and
    control characters, surrogates and trailing dots/spaces
    become ``-``; a reserved-device stem is prefixed; length
    is bounded.  Never empty, never a device, never a path."""
    if isinstance(max_len, bool) or not isinstance(max_len, int) \
            or max_len < 1:
        max_len = 64
    # A caller max_len past the component limit minted names no
    # filesystem accepts (win6c); bytes, not chars, are the limit.
    max_len = min(max_len, 255)
    text = _clean_component(
        str(value) if value is not None else "", max_len)
    # The fallback is untrusted-shaped input in EVERY branch:
    # the reserved branch interpolated it verbatim, so
    # sanitize("CON", fallback="../../evil") traversed (win6c).
    fb = _clean_component(
        str(fallback) if fallback is not None else "", max_len)
    if not fb or fb.split(".", 1)[0].upper() in _RESERVED_STEMS:
        fb = "run"
    if not text:
        return fb
    if text.split(".", 1)[0].upper() in _RESERVED_STEMS:
        text = _clean_component(f"{fb}-{text}", 255)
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

def _reject_constant(token):
    raise ValueError(f"non-strict JSON constant {token!r}")


def _no_duplicate_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key {key!r}")
        obj[key] = value
    return obj


def loads_state_json(text, *, nonfinite_as_none: bool = False):
    """Strict state JSON parse (win5c): bare NaN/Infinity and
    duplicate keys are corruption, never a value.  Lenient
    ``json.loads`` read ``{"halted": true, ..., "halted":
    false}`` last-wins — a duplicated key silently cleared a
    latched halt — and NaN back as poison.  Overflow exponents
    (``1e999`` -> inf without parse_constant firing) and absurd
    nesting (RecursionError escaping typed handlers) are the
    same corruption in respelt form (win6c)."""
    if isinstance(text, (bytes, bytearray)):
        text = bytes(text).decode("utf-8-sig")
    # Explicit depth bound: whether the C scanner raises
    # RecursionError at a given depth depends on the caller's
    # stack, so the same corrupt file crashed one load path
    # and parsed on another (win6c).
    depth = 0
    in_string = False
    escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char in "[{":
            depth += 1
            if depth > 200:
                raise ValueError("state JSON nested absurdly deep")
        elif char in "]}":
            depth -= 1

    def finite_float(token):
        value = float(token)
        if not math.isfinite(value):
            if nonfinite_as_none:
                return None
            raise ValueError(f"non-finite JSON number {token!r}")
        return value

    def bounded_int(token):
        if len(token.lstrip("-")) > 1000:
            raise ValueError("JSON integer token absurdly long")
        return int(token)

    try:
        return json.loads(
            text,
            parse_constant=(lambda token: None)
            if nonfinite_as_none else _reject_constant,
                          parse_float=finite_float,
                          parse_int=bounded_int,
                          object_pairs_hook=_no_duplicate_keys)
    except RecursionError as exc:
        raise ValueError("state JSON nested absurdly deep") from exc

#: A state file past this is corruption/planted bulk, not state:
#: reading it whole OOMs startup before any validation (win6c).
MAX_STATE_BYTES = 64 * 1024 * 1024


def read_state_bytes(path: str | Path, *,
                     max_bytes: int = MAX_STATE_BYTES) -> bytes:
    """Read a regular state file, refusing FIFO/device/dir.

    ``Path.read_bytes`` on a FIFO blocks until a writer appears
    — a planted FIFO at a state path wedged startup holding
    the store lock (win5c).  O_NONBLOCK makes the open itself
    prompt; fstat then refuses anything that is not a regular
    file (a symlink TO a regular file stays legitimate)."""
    path = validate_state_path(path, what="state read path")
    if isinstance(max_bytes, bool) \
            or not isinstance(max_bytes, int) or max_bytes < 1:
        raise ValueError(f"max_bytes must be an int >= 1: {max_bytes!r}")
    fd = os.open(str(path), os.O_RDONLY
                 | getattr(os, "O_NONBLOCK", 0)
                 | getattr(os, "O_BINARY", 0))
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise OSError(f"state path is not a regular file: {path}")
        if info.st_size > max_bytes:
            raise OSError(
                f"state file oversized ({info.st_size} > "
                f"{max_bytes} bytes): {path}")
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, 1 << 20)
            if not chunk:
                return b"".join(chunks)
            total += len(chunk)
            if total > max_bytes:
                raise OSError(
                    f"state file grew past {max_bytes} bytes: {path}")
            chunks.append(chunk)
    finally:
        os.close(fd)

def read_state_text(path: str | Path) -> str:
    return read_state_bytes(path).decode("utf-8-sig")


def _check_wire_keys(value, seen=None) -> None:
    """Refuse dicts whose keys collide AFTER JSON stringification
    ({1: .., "1": ..}, {True: .., "true": ..}): they serialize
    to duplicate wire keys and every reader keeps only one
    value — silent record loss at the seam (win5c).  Iterative:
    recursion died with RecursionError on absurd nesting before
    sanitize_finite's depth cap could degrade it (win6c)."""
    if seen is None:
        seen = set()
    stack = [value]
    while stack:
        node = stack.pop()
        if id(node) in seen:
            continue
        if isinstance(node, dict):
            seen.add(id(node))
            wire = set()
            for key, sub in node.items():
                if isinstance(key, str):
                    name = key
                elif key is True:
                    name = "true"
                elif key is False:
                    name = "false"
                elif key is None:
                    name = "null"
                elif isinstance(key, (int, float)):
                    name = json.dumps(key)
                else:
                    stack.append(sub)
                    continue  # json refuses exotic keys loudly
                if name in wire:
                    raise ValueError(
                        f"duplicate JSON wire key {name!r} after "
                        "key stringification")
                wire.add(name)
                stack.append(sub)
        elif isinstance(node, (list, tuple)):
            seen.add(id(node))
            stack.extend(node)

_append_locks: dict[str, threading.RLock] = {}
_append_locks_guard = threading.Lock()


def canonical_lock_key(path: str | Path) -> str:
    """Lock-dict key for a state path: case/unicode respellings
    of one file on a case-insensitive filesystem must share ONE
    lock (win6c); extra sharing on POSIX is harmless.  A
    symlink-loop parent raised RuntimeError out of resolve(),
    escaping every typed handler at the seam."""
    try:
        resolved = str(Path(path).resolve())
    except (OSError, RuntimeError) as exc:
        raise OSError(f"state path does not resolve: {path}: {exc}") \
            from exc
    return unicodedata.normalize("NFC", resolved).casefold()


def _lock_for(path: Path) -> threading.RLock:
    # Canonicalize unconditionally: a relative path whose
    # parent does not exist yet and the same file named
    # absolutely after mkdir must share ONE lock, or two
    # writers interleave lines into torn records.  RLock: the
    # seam's own operations (atomic write vs quarantine vs
    # append on one path) serialize against each other, and a
    # serializer callback re-entering the seam on the same
    # thread must not self-deadlock (conc4a).
    key = canonical_lock_key(path)
    with _append_locks_guard:
        return _append_locks.setdefault(key, threading.RLock())


def fsync_dir(path: Path) -> None:
    """Make a rename/creation durable where supported (POSIX).
    Windows has no directory fsync; the file fsync + replace
    still bounds the loss to the last write."""
    try:
        # O_NONBLOCK + fstat: os.open(FIFO, O_RDONLY) blocks
        # until a writer appears (win5c).
        fd = os.open(str(path), os.O_RDONLY
                     | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        return
    try:
        if not stat.S_ISDIR(os.fstat(fd).st_mode):
            return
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
    if isinstance(attempts, bool) \
            or not isinstance(attempts, int) \
            or not 1 <= attempts <= 100 or not callable(_sleep):
        # attempts=0/-3 with a PermissionError fell out of the
        # loop and returned None — a replace that never landed
        # reported as success (win5c).
        raise ValueError(
            f"attempts must be an exact int in [1, 100] with a "
            f"callable sleep, got {attempts!r}")
    # A FIFO/symlink/dir source replaced the destination WITH
    # that shape: state path became a FIFO wedging every later
    # read, or a symlink the next append wrote through (win6c).
    # Same-file (respelled/hardlink alias) replace deletes the
    # source name / errors on Windows — never a state update.
    if not stat.S_ISREG(os.lstat(src).st_mode):
        raise OSError(f"replace source is not a regular file: {src}")
    try:
        same = os.path.samefile(src, dst)
    except OSError:
        same = False
    if same:
        raise OSError(
            f"replace source and destination are one file: {dst}")
    delay = 0.02
    for attempt in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            _sleep(delay)
            delay = min(delay * 1.6, 0.4)


def atomic_write_text(path: str | Path, text: str) -> None:
    if not isinstance(text, str):
        # str(b"...") persisted the repr "b'...'" as state —
        # junk type silently became a different record (win5c).
        raise TypeError(
            f"atomic_write_text text must be str, "
            f"got {type(text).__name__}")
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
            data = text.encode("utf-8", "replace")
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
    _check_wire_keys(obj)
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
            # Only a regular file is evidence to move: a
            # directory named state.json was renamed aside
            # wholesale, and a FIFO was hard-linked into the
            # quarantine slot (win5c).  A symlink to a regular
            # file still quarantines (identity is the target).
            if not stat.S_ISREG(path.stat().st_mode):
                return None
            identity = _file_identity(path)
        except OSError:
            return None
        # Established naming: state.json -> state.corrupt, then
        # state.corrupt2, ... — never overwriting earlier evidence.
        n = 1
        while True:
            suffix = ".corrupt" if n == 1 else f".corrupt{n}"
            stem = path.stem
            # A near-255-byte name + ".corrupt" exceeds the
            # component limit and quarantine silently failed,
            # leaving corrupt state to be overwritten (win5c).
            while len((stem + suffix).encode(
                    "utf-8", "surrogatepass")) > 255 and stem:
                stem = stem[:-1]
            dest = path.with_name(stem + suffix)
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
    _check_wire_keys(record)
    path = validate_state_path(path, what="journal path")
    # ensure_ascii: a surrogate that survived sanitization
    # (via ``default=str`` on an exotic value) is \uXXXX-escaped
    # on disk, never raw bytes a strict reader chokes on.
    line = json.dumps(sanitize_finite(record), allow_nan=False,
                      ensure_ascii=True,
                      default=default) + "\n"
    with _lock_for(path):
        path.parent.mkdir(parents=True, exist_ok=True)
        # lstat FIRST (win6c): the torn-tail open ran before the
        # regular-file check, and a DANGLING symlink was appended
        # through, creating its target file wherever it pointed.
        # A symlink to an existing regular file is the pinned
        # alias spelling of one journal (conc4a) and still works.
        try:
            mode = path.lstat().st_mode
            existed = True
        except FileNotFoundError:
            mode = None
            existed = False
        if existed and stat.S_ISLNK(mode):
            try:
                mode = path.stat().st_mode
            except FileNotFoundError:
                raise OSError(
                    f"journal path is a dangling symlink: {path}")
        if existed and not stat.S_ISREG(mode):
            raise OSError(
                f"journal path is not a regular file: {path}")
        prefix = ""
        if existed and path.stat().st_size > 0:
            with path.open("rb") as fh:
                fh.seek(-1, os.SEEK_END)
                if fh.read(1) != b"\n":
                    prefix = "\n"
        # O_APPEND + one write of prefix+line: the kernel
        # positions at the true end atomically, so a second
        # process appending concurrently cannot interleave
        # inside this record the way buffered text writes can.
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT
                     | os.O_APPEND
                     | getattr(os, "O_NONBLOCK", 0), 0o666)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise OSError(
                    f"journal path is not a regular file: {path}")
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
