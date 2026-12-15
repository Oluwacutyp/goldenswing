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
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path

DROP_TYPES = {
    b"book_judgment",
    b"scenario_relationship",
    b"scenario_scores",
    b"scenario_book",
}
TYPE_RE = re.compile(rb'"type":\s*"([^"]+)"')
TS_RE = re.compile(rb'"ts":\s*"(\d{4}-\d{2}-\d{2})')


def _is_droppable(line: bytes, cutoff: str) -> bool:
    """Strict top-level check for a regex drop candidate."""
    def reject_constant(token):
        raise ValueError(token)

    def no_duplicates(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError(key)
            obj[key] = value
        return obj

    try:
        rec = json.loads(line.decode("utf-8-sig"),
                         parse_constant=reject_constant,
                         object_pairs_hook=no_duplicates)
    except (ValueError, UnicodeDecodeError):
        return False
    if not isinstance(rec, dict):
        return False
    typ = rec.get("type")
    ts = rec.get("ts")
    if not isinstance(typ, str) or typ.encode() not in DROP_TYPES:
        return False
    if not isinstance(ts, str) or len(ts) < 10:
        return False
    try:
        day = dt.date.fromisoformat(ts[:10]).isoformat()
    except ValueError:
        return False
    return day < cutoff


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--keep-days", type=int, default=3,
                    help="keep bulky types newer than this many days (default 3)")
    ap.add_argument("--cutoff", default=None,
                    help="YYYY-MM-DD: bulky types strictly older than this are dropped")
    args = ap.parse_args(argv)

    src, dst = Path(args.src), Path(args.dst)
    if not src.is_file():
        print(f"source not found: {src}")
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
    cutoff_b = cutoff.encode()

    total = src.stat().st_size
    print(f"source {src}  {total/1e6:,.0f} MB; dropping bulky types older than {cutoff}")
    kept_n = dropped_n = 0
    kept_b = dropped_b = 0
    drop_by_type: Counter = Counter()
    keep_by_type: Counter = Counter()
    read = 0
    t0 = time.monotonic()
    next_report = 200_000_000

    try:
        with open(src, "rb") as fin, open(dst, "xb") as fout:
            for line in fin:
                read += len(line)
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
                # Non-UTF8 type bytes crashed the counters
                # (journal4a); the label is display-only.
                label = typ.decode("utf-8", "replace")
                if drop:
                    dropped_n += 1
                    dropped_b += len(line)
                    drop_by_type[label] += len(line)
                else:
                    fout.write(line)
                    kept_n += 1
                    kept_b += len(line)
                    keep_by_type[label] += len(line)
                if read >= next_report:
                    next_report += 200_000_000
                    print(f"  {read/1e6:,.0f}/{total/1e6:,.0f} MB read, "
                          f"{time.monotonic()-t0:.0f}s")
            fout.flush()
            os.fsync(fout.fileno())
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
