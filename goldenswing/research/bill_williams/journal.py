"""Bill Williams — the family's OWN journal stream
(Pass 8, SPEC §6.6).  An append-only JSONL file the
research line owns outright: it is not the live
journal, feeds no census, and nothing on the live
path reads it.  Record types:

- ``bw_read`` — a sparse annotation (alligator state
  change or a fractal confirmation bar), the full
  research read from ``indicators.annotate``;
- ``bw_signal`` — one strategy signal (any ablation
  variant, or the full rule's abstain arm) with its
  paired outcome;
- ``bw_evaluation`` — one snapshot of the family's
  own promotion evaluation over the stream.

Damaged lines are counted on read, never guessed at
(the live journal's discipline, kept here too).
Round6: 1e999 read back as inf, duplicate keys read
last-wins, appends glued onto a torn tail and wrote
through symlinks/FIFOs, non-str keys wrote duplicate
wire keys, and any class merely NAMED float64 was
trusted as numpy.  All fail closed now: strict
snapshot validation before any write, one locked
fsynced write (rolled back on error), torn tail
refused, symlink/FIFO/device paths refused, bounded
streaming strict read.
"""
from __future__ import annotations

import json
import math
import os
import stat
from pathlib import Path

__all__ = ["append_records", "read_records"]

# A BW record is an annotation, not a blob store: a line past
# this is damaged on read and refused on append, never loaded
# whole to decide its fate.
_MAX_LINE_BYTES = 16_000_000
_MAX_DEPTH = 64
_MAX_NODES = 1_000_000


def _plain_str(value) -> str:
    # Snapshot bypassing a subclass __str__/__eq__ lie; lone
    # surrogates cannot be written as UTF-8 and poison every
    # downstream reader, so they are corrupt, never escaped in.
    plain = str.encode(value, "utf-8", "surrogatepass").decode(
        "utf-8", "surrogatepass")
    if any(0xD800 <= ord(ch) <= 0xDFFF for ch in plain):
        raise ValueError("lone surrogate in journal record")
    return plain


def _snapshot(value, depth: int, seen: set, budget: list):
    """Exact plain-JSON snapshot of a record value, or ValueError.

    Keys must be exact str: {1:..,"1":..}, {True:..,"true":..}
    and lying str-subclass keys all wrote DUPLICATE wire keys
    that strict readers reject (or last-wins launder).  Numpy
    scalars convert only when the type really is numpy's — a
    local class named float64 is not a measurement.
    """
    budget[0] -= 1
    if budget[0] < 0:
        raise ValueError("journal record too large")
    if depth > _MAX_DEPTH:
        raise ValueError("journal record nesting too deep")
    if value is None or type(value) is bool:
        return value
    if type(value) is int:
        if abs(value) > 10 ** 30:
            raise ValueError("journal integer out of range")
        return value
    if type(value) is float:
        if not math.isfinite(value):
            raise ValueError("non-finite value in journal record")
        return value
    if isinstance(value, str):
        return _plain_str(value)
    if isinstance(value, (int, float)) \
            and not isinstance(value, bool):
        # int/float subclass: snapshot the plain value, never
        # trust a lying __repr__/__eq__ at the encoder.
        plain = int.__int__(value) if isinstance(value, int) \
            else float.__float__(value)
        return _snapshot(plain, depth, seen, budget)
    if isinstance(value, dict):
        if id(value) in seen:
            raise ValueError("circular journal record")
        seen.add(id(value))
        try:
            out = {}
            for key, sub in dict.items(value):
                if type(key) is not str:
                    raise ValueError(
                        "journal record keys must be exact str, "
                        f"got {type(key).__name__}")
                out[_plain_str(key)] = _snapshot(
                    sub, depth + 1, seen, budget)
            return out
        finally:
            seen.discard(id(value))
    if isinstance(value, (list, tuple)):
        if id(value) in seen:
            raise ValueError("circular journal record")
        seen.add(id(value))
        try:
            return [_snapshot(v, depth + 1, seen, budget)
                    for v in list(value)]
        finally:
            seen.discard(id(value))
    kind = type(value).__name__
    module = type(value).__module__ or ""
    if module == "numpy" or module.startswith("numpy."):
        if kind in ("int64", "int32", "int16", "int8",
                    "uint64", "uint32", "uint16", "uint8"):
            return _snapshot(int(value), depth, seen, budget)
        if kind in ("float64", "float32", "float16"):
            return _snapshot(float(value), depth, seen, budget)
        if kind == "bool_":
            return bool(value)
        if kind == "str_":
            return _plain_str(str(value))
    raise ValueError(
        f"unserializable journal value {type(value).__name__}")


def _path_text(path) -> str:
    if isinstance(path, (str, os.PathLike)):
        text = os.fspath(path)
    else:
        raise TypeError(
            f"journal path must be str/PathLike, "
            f"got {type(path).__name__}")
    if type(text) is not str or not text or "\x00" in text:
        raise ValueError(f"invalid journal path {path!r}")
    if any(0xD800 <= ord(ch) <= 0xDFFF for ch in text):
        raise ValueError("journal path carries lone surrogates")
    return text


def _open_append(text: str) -> tuple[int, int]:
    """Open for append without ever writing through a symlink,
    FIFO or device.  Returns (fd, parent_dir_fd or -1).

    POSIX walks each ancestor with O_NOFOLLOW (creating missing
    directories 0o700 on the way), so an ancestor swapped for a
    symlink mid-open cannot redirect the write; the final
    component is O_NOFOLLOW|O_NONBLOCK and fstat-verified a
    regular file, so a FIFO never blocks the writer.
    """
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
        p = Path(text)
        if p.is_symlink():
            raise ValueError(f"journal path is a symlink: {text}")
        p.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(text, os.O_RDWR | os.O_APPEND | os.O_CREAT,
                     0o600)
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            raise ValueError(
                f"journal path is not a regular file: {text}")
        return fd, -1
    parts = Path(text).parts
    if Path(text).is_absolute():
        dir_fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
        parts = parts[1:]
    else:
        dir_fd = os.open(".", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts[:-1]:
            try:
                next_fd = os.open(
                    part,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                    dir_fd=dir_fd)
            except FileNotFoundError:
                os.mkdir(part, 0o700, dir_fd=dir_fd)
                next_fd = os.open(
                    part,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                    dir_fd=dir_fd)
            os.close(dir_fd)
            dir_fd = next_fd
        fd = os.open(
            parts[-1],
            os.O_RDWR | os.O_APPEND | os.O_CREAT
            | os.O_NOFOLLOW | os.O_NONBLOCK,
            0o600, dir_fd=dir_fd)
    except BaseException:
        os.close(dir_fd)
        raise
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        os.close(dir_fd)
        raise ValueError(
            f"journal path is not a regular file: {text}")
    return fd, dir_fd


def _lock(fd: int, exclusive: bool) -> None:
    try:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_EX if exclusive
                    else fcntl.LOCK_SH)
    except (ImportError, OSError):
        pass  # best effort off POSIX; single-write still atomic-ish


def append_records(path, records: list[dict]) -> int:
    """Append records as JSON lines; returns the count
    written.  Creates parent directories as needed.
    Records must be a list of dicts with finite values:
    a bare string used to write one line per character,
    and NaN/Infinity literals poisoned the stream for
    every strict JSON reader downstream.  All lines are
    validated before any is written, then written in one
    locked, fsynced write — a failure rolls the file back
    to its prior size instead of leaving a partial batch
    under a raised error.  A torn tail (no trailing
    newline) is refused, never glued onto: gluing destroyed
    both the torn record and the first new one.  An empty
    batch creates nothing."""
    if type(records) not in (list, tuple) \
            or not all(isinstance(r, dict) for r in records):
        raise ValueError("records must be a list of dicts")
    text = _path_text(path)
    if not records:
        return 0
    lines = []
    for rec in records:
        try:
            snap = _snapshot(rec, 0, set(), [_MAX_NODES])
            line = json.dumps(snap, allow_nan=False)
        except (TypeError, ValueError, RecursionError) as exc:
            raise ValueError(
                f"journal record not strict-JSON: {exc}") from None
        if len(line.encode("utf-8")) > _MAX_LINE_BYTES:
            raise ValueError("journal record line too large")
        lines.append(line)
    payload = ("\n".join(lines) + "\n").encode("utf-8")
    fd, dir_fd = _open_append(text)
    try:
        _lock(fd, exclusive=True)
        size = os.fstat(fd).st_size
        if size:
            tail = os.pread(fd, 1, size - 1) \
                if hasattr(os, "pread") else b"\n"
            if tail != b"\n":
                raise ValueError(
                    f"journal has a torn tail (no trailing "
                    f"newline): {text}; repair it before appending")
        try:
            view = memoryview(payload)
            while view:
                view = view[os.write(fd, view):]
            os.fsync(fd)
        except BaseException:
            # Never leave a partial batch standing as written.
            try:
                os.ftruncate(fd, size)
                os.fsync(fd)
            except OSError:
                pass
            raise
        if dir_fd >= 0:
            try:
                os.fsync(dir_fd)
            except OSError:
                pass
    finally:
        os.close(fd)
        if dir_fd >= 0:
            os.close(dir_fd)
    return len(lines)


def _strict_loads(line: bytes):
    def reject_constant(token):
        raise ValueError(token)

    def no_duplicates(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError(key)
            obj[key] = value
        return obj

    def bounded_float(token):
        value = float(token)
        if not math.isfinite(value):  # 1e999 -> inf, no literal
            raise ValueError("non-finite float")
        return value

    def bounded_int(token):
        if len(token.lstrip("-")) > 30:
            raise ValueError("integer out of range")
        return int(token)

    # Depth prescan: parser recursion behaviour varies with the
    # caller's stack; a deeply nested line is damaged, never a
    # crash and never a record.
    depth = 0
    in_str = False
    escaped = False
    for byte in line if line.count(b"{") + line.count(b"[") \
            > _MAX_DEPTH else b"":
        if in_str:
            if escaped:
                escaped = False
            elif byte == 0x5C:
                escaped = True
            elif byte == 0x22:
                in_str = False
        elif byte == 0x22:
            in_str = True
        elif byte in (0x5B, 0x7B):
            depth += 1
            if depth > _MAX_DEPTH:
                raise ValueError("nesting too deep")
        elif byte in (0x5D, 0x7D):
            depth -= 1
    rec = json.loads(line.decode("utf-8"),
                     parse_constant=reject_constant,
                     object_pairs_hook=no_duplicates,
                     parse_float=bounded_float,
                     parse_int=bounded_int)
    # Lone surrogates survive json.loads but crash every UTF-8
    # consumer downstream: damaged, not a record.
    # Raw UTF-8 cannot carry a surrogate; only a \u escape can.
    stack = [rec] if b"\\u" in line else []
    while stack:
        node = stack.pop()
        if isinstance(node, str):
            _plain_str(node)
        elif isinstance(node, dict):
            stack.extend(node.keys())
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return rec


def read_records(path) -> tuple[list[dict], int]:
    """Read the stream back: (records, damaged_lines).
    A missing file is an empty stream, not an error.
    Invalid UTF-8, NaN/Infinity/1e999, duplicate keys
    (last-wins could launder a record's type), lone
    surrogates and oversized lines are damaged lines,
    counted — never a crash, never a record.  A directory,
    FIFO or device at the path is an OSError, never a hang
    or an unbounded read.  The file is streamed, not loaded
    whole, and a size change mid-read raises instead of
    returning a torn snapshot as truth."""
    text = _path_text(path)
    try:
        fd = os.open(text, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    except FileNotFoundError:
        return [], 0
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise OSError(
                f"journal path is not a regular file: {text}")
        _lock(fd, exclusive=False)
        out: list[dict] = []
        damaged = 0
        read = 0
        first = True
        with os.fdopen(os.dup(fd), "rb") as fh:
            while True:
                line = fh.readline(_MAX_LINE_BYTES + 1)
                if not line:
                    break
                read += len(line)
                if len(line) > _MAX_LINE_BYTES \
                        and not line.endswith(b"\n"):
                    # Oversized: one damaged line, skipped in
                    # bounded chunks, never loaded whole.
                    damaged += 1
                    while not line.endswith(b"\n"):
                        line = fh.readline(1_000_000)
                        if not line:
                            break
                        read += len(line)
                    first = False
                    continue
                if first and line.startswith(b"\xef\xbb\xbf"):
                    line = line[3:]  # encoding artifact, not data
                first = False
                if not line.strip():
                    continue
                try:
                    rec = _strict_loads(line)
                except Exception:  # noqa: BLE001 - damaged line
                    damaged += 1
                    continue
                if isinstance(rec, dict):
                    out.append(rec)
                else:
                    damaged += 1
        after = os.fstat(fd)
        if read != info.st_size or after.st_size != info.st_size \
                or after.st_mtime_ns != info.st_mtime_ns:
            raise OSError(
                f"journal changed during read: {text}")
        return out, damaged
    finally:
        os.close(fd)
