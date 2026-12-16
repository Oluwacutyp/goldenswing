"""Shrink a bloated GoldenSwing journal WITHOUT touching the original.

Why: the engine streams the whole mt5_journal.jsonl at startup (the
"already-routed instances" lookup) and the self-audit reads it again every
hour. At ~2 GB that is minutes of dead time on every start.

What it keeps: every record, EXCEPT the four bulky book-keeping types
(book_judgment, scenario_relationship, scenario_scores, scenario_book)
when they are older than the cutoff. Evaluations, signals, trades,
candidate records, notes and everything else are kept untouched, so the
restart-idempotency lookup still sees every routed instance.

Usage (engine STOPPED):
    python compact_journal.py data\\mt5_journal.jsonl data\\mt5_journal.compact.jsonl
    python compact_journal.py SRC DST --keep-days 3
    python compact_journal.py SRC DST --cutoff 2026-12-09    # explicit date

The source file is only read. DST must not already exist.
"""
from __future__ import annotations  # noqa: I001 console guard imports precede this block




# cp1252 console guard (2026-12-12 emoji crash): before any print.
import contextlib as _contextlib
import os as _os
import sys as _sys

_os.environ.setdefault("PYTHONUTF8", "1")
_os.environ.setdefault("PYTHONIOENCODING", "utf-8:replace")
for _stream in (_sys.stdout, _sys.stderr):
    with _contextlib.suppress(Exception):
        _stream.reconfigure(encoding="utf-8", errors="replace")

import argparse
import datetime as dt
import json
import math
import os
import re
import sys
import time
import unicodedata
from collections import Counter
from pathlib import Path

DROP_TYPES = {
    b"book_judgment",
    b"scenario_relationship",
    b"scenario_scores",
    b"scenario_book",
}
TYPE_RE = re.compile(rb'"type":\s*"([^"]+)"')
# A single journal line past this is streamed verbatim and
# never dropped: loading a multi-GB torn line whole to decide
# its fate is the memory failure compaction exists to avoid.
_MAX_LINE_BYTES = 16_000_000


def _label(raw: bytes) -> str:
    """Display-only type label, terminal-safe: ANSI/bidi/
    zero-width bytes in a journal type must not forge the
    compaction report."""
    text = raw.decode("utf-8", "replace")
    text = re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]", "", text)
    text = re.sub(r"\x1b.", "", text)
    text = "".join(
        ch if ch >= " " and ch != "\x7f"
        and unicodedata.category(ch) != "Cf" else " "
        for ch in text)
    return " ".join(text.split())[:80] or "?"


def _keep_days_arg(value: str) -> int:
    # int() accepts unicode digits, underscores and signs
    # ("\u0663", "1_0", "+3"): a respelled keep window is not
    # the window the operator typed.  ASCII digits only.
    if not re.fullmatch(r"-?[0-9]+", value):
        raise argparse.ArgumentTypeError(
            f"--keep-days must be an ASCII integer, got {value!r}")
    return int(value)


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
        if not math.isfinite(value):
            raise ValueError("non-finite float")
        return value

    return json.loads(line.decode("utf-8-sig"),
                      parse_constant=reject_constant,
                      object_pairs_hook=no_duplicates,
                      parse_float=bounded_float)

TS_RE = re.compile(rb'"ts":\s*"(\d{4}-\d{2}-\d{2})')


def _is_droppable(line: bytes, cutoff: str) -> bool:
    """Strict top-level check for a regex drop candidate."""
    # Depth prescan: json.loads recursion behaviour varies
    # with the caller's stack; a deeply nested line is kept,
    # never dropped on a parse that may crash elsewhere.
    depth = 0
    in_str = False
    escaped = False
    for byte in line:
        if in_str:
            if escaped:
                escaped = False
            elif byte == 0x5C:  # backslash
                escaped = True
            elif byte == 0x22:  # quote
                in_str = False
        elif byte == 0x22:
            in_str = True
        elif byte in (0x5B, 0x7B):  # [ {
            depth += 1
            if depth > 64:
                return False
        elif byte in (0x5D, 0x7D):  # ] }
            depth -= 1
    try:
        # 1e999 is inf without spelling Infinity: a record
        # carrying it is kept, never dropped on a parse that
        # silently manufactured a non-finite value.
        rec = _strict_loads(line)
    except (ValueError, UnicodeDecodeError, RecursionError):
        return False
    if not isinstance(rec, dict):
        return False
    typ = rec.get("type")
    ts = rec.get("ts")
    if not isinstance(typ, str) or typ.encode() not in DROP_TYPES:
        return False
    if not isinstance(ts, str) or len(ts) < 10:
        return False
    # The whole stamp must be a real instant: "2020-01-01T99:99"
    # and "2020-01-01garbage" have a valid date prefix but are
    # not dates — dropping on the prefix destroys records whose
    # age was never proven.
    if not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}"
            r"([T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?"
            r"(Z|[+-]\d{2}:?\d{2})?)?", ts):
        return False
    try:
        parsed = dt.datetime.fromisoformat(
            ts.replace("Z", "+00:00").replace(" ", "T", 1)) \
            if len(ts) > 10 else None
        if parsed is not None and parsed.tzinfo is not None:
            # The cutoff is a UTC day: deciding on the local
            # date kept/dropped a day wrong at offsets.
            parsed = parsed.astimezone(dt.timezone.utc)
        day = (parsed.date() if parsed is not None
               else dt.date.fromisoformat(ts)).isoformat()
    except ValueError:
        return False
    return day < cutoff


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--keep-days", type=_keep_days_arg, default=None,
                    help="keep bulky types newer than this many days (default 3)")
    ap.add_argument("--cutoff", default=None,
                    help="YYYY-MM-DD: bulky types strictly older than this are dropped")
    args = ap.parse_args(argv)
    if args.cutoff is not None and args.keep_days is not None:
        # One silently winning over the other drops records the
        # operator's other flag said to keep.
        print("--cutoff and --keep-days conflict; pass one")
        return 2
    if args.keep_days is None:
        args.keep_days = 3

    src, dst = Path(args.src), Path(args.dst)
    if not src.is_file():
        print(f"source not found: {src}")
        return 2
    dst_absolute = dst if dst.is_absolute() else Path.cwd() / dst
    if any(a.is_symlink() for a in dst_absolute.parents):
        # Writing through a symlinked ancestor creates the
        # compacted journal in the link target, not where the
        # operator named it.
        print(f"destination is under a symlinked ancestor: {dst}")
        return 2
    if os.path.lexists(dst):
        # lexists, not exists: a DANGLING symlink dst used to be
        # written through, creating its target.
        print(f"refusing to overwrite existing {dst}")
        return 2
    if src.stat().st_size == 0:
        print(f"source is empty: {src}")
        return 2
    if not dst.parent.is_dir():
        print(f"destination directory not found: {dst.parent}")
        return 2
    if args.keep_days > 36525:
        # timedelta(days=10**18) overflowed as a traceback; a
        # century of keep-days is already beyond any journal.
        print(f"--keep-days implausibly large: {args.keep_days}")
        return 2
    if args.keep_days < 0:
        # A negative keep window puts the cutoff in the future and
        # drops bulky records from today — refuse, never guess.
        print(f"--keep-days must be >= 0, got {args.keep_days}")
        return 2
    if args.cutoff:
        # The cutoff is compared lexically against record dates;
        # garbage ("abc", "9999-99-99") sorts after every real
        # date and would drop ALL bulky records.  Only a real
        # ISO calendar date is a cutoff.
        try:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.cutoff):
                raise ValueError("not YYYY-MM-DD")
            cutoff = dt.date.fromisoformat(args.cutoff).isoformat()
        except ValueError:
            print(f"--cutoff must be a real YYYY-MM-DD date, "
                  f"got {args.cutoff!r}")
            return 2
    else:
        cutoff = (dt.datetime.now(dt.timezone.utc).date()
                  - dt.timedelta(days=args.keep_days)).isoformat()
    if cutoff > dt.datetime.now(dt.timezone.utc).date().isoformat():
        # A future cutoff drops today's (and future-dated) bulky
        # records — the same destruction a negative --keep-days
        # is refused for, spelled as a date.
        print(f"--cutoff {cutoff} is in the future; refusing")
        return 2
    cutoff_b = cutoff.encode()

    total = src.stat().st_size
    print(f"source {src}  {total/1e6:,.0f} MB; dropping bulky types older than {cutoff}")
    kept_n = dropped_n = blank_n = 0
    valid_kept = False
    kept_b = dropped_b = 0
    drop_by_type: Counter = Counter()
    keep_by_type: Counter = Counter()
    read = 0
    t0 = time.monotonic()
    next_report = 200_000_000

    try:
        # 0o600 from creation: a compacted journal carries the
        # same account facts as the original; umask-default
        # 0o644 would widen who can read it.
        dst_fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                         0o600)
        with open(src, "rb") as fin, os.fdopen(dst_fd, "wb") as fout:
            while True:
                line = fin.readline(_MAX_LINE_BYTES + 1)
                if not line:
                    break
                if len(line) > _MAX_LINE_BYTES \
                        and not line.endswith(b"\n"):
                    # Oversized line: stream it verbatim in
                    # chunks, never loaded whole, never dropped
                    # (its type/ts were never proven).
                    head = line[:160]
                    m = TYPE_RE.search(head)
                    label = _label(m.group(1) if m else b"?")
                    if line.strip():
                        kept_n += 1
                        if line.lstrip().startswith(b"{"):
                            valid_kept = True
                    while True:
                        read += len(line)
                        kept_b += len(line)
                        keep_by_type[label] += len(line)
                        fout.write(line)
                        if line.endswith(b"\n"):
                            break
                        line = fin.readline(1_000_000)
                        if not line:
                            break
                    continue
                read += len(line)
                if not line.strip():
                    blank_n += 1
                head = line[:160]
                m = TYPE_RE.search(head)
                typ = m.group(1) if m else b"?"
                drop = False
                if typ in DROP_TYPES:
                    d = TS_RE.search(head)
                    # unparseable/invalid ts -> keep (never drop what
                    # we cannot date: "2020-99-99" sorts before the
                    # cutoff lexically but is not a date at all)
                    if d and d.group(1) < cutoff_b:
                        try:
                            dt.date.fromisoformat(d.group(1).decode())
                        except ValueError:
                            pass
                        else:
                            # Regex head-match is only a candidate:
                            # a NESTED "type":"book_judgment" before
                            # the top-level "type":"open" dropped a
                            # trade record (journal4a).  Verify the
                            # top-level type/ts by strict parse
                            # before dropping anything; unparseable
                            # lines are kept.
                            drop = _is_droppable(line, cutoff)
                label = _label(typ)
                if drop:
                    dropped_n += 1
                    dropped_b += len(line)
                    drop_by_type[label] += len(line)
                else:
                    fout.write(line)
                    if line.strip():
                        kept_n += 1
                        if not valid_kept:
                            try:
                                valid_kept = isinstance(
                                    _strict_loads(line), dict)
                            except (ValueError, UnicodeDecodeError,
                                    RecursionError):
                                valid_kept = False
                    kept_b += len(line)
                    keep_by_type[label] += len(line)
                if read >= next_report:
                    next_report += 200_000_000
                    print(f"  {read/1e6:,.0f}/{total/1e6:,.0f} MB read, "
                          f"{time.monotonic()-t0:.0f}s")
            fout.flush()
            os.fsync(fout.fileno())
        if kept_n == 0 or not valid_kept:
            # Blank/garbage-only source, or every record
            # droppable: an empty (or record-free) result
            # renamed over the journal erases it under a
            # "done" success.  Refuse all of them.
            os.unlink(dst)
            if dropped_n and kept_n == 0:
                print("every record is droppable; refusing to "
                      f"write an empty journal: {src}")
            elif not valid_kept:
                print("source holds no valid records "
                      f"(blank/garbage lines only): {src}")
            else:
                print("source holds no records (blank lines "
                      f"only): {src}")
            return 2
        # The result name itself must survive a crash.
        try:
            dir_fd = os.open(dst.parent, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass
    except BaseException:
        # A partial compact file must not stand as the result
        # (and block every rerun as "already exists").
        try:
            os.unlink(dst)
        except OSError:
            pass
        raise

    print(f"\ndone in {time.monotonic()-t0:.0f}s")
    print(f"kept    {kept_n:,} records  {kept_b/1e6:,.1f} MB -> {dst}")
    print(f"dropped {dropped_n:,} records  {dropped_b/1e6:,.1f} MB")
    print("dropped bytes by type (MB):",
          {k: round(v / 1e6, 1) for k, v in drop_by_type.most_common()})
    print("biggest kept types (MB):",
          {k: round(v / 1e6, 1) for k, v in keep_by_type.most_common(8)})
    print("\nOriginal untouched. Next: stop the engine, rename the original "
          "to an archive name, rename the compact file to mt5_journal.jsonl.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
