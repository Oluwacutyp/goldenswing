"""FVG on higher timeframes: D1/H4 zone respect + stop-buffer sensitivity.

Resamples OANDA H1 -> H4/D1 (causal OHLC), then:
  1. Zone-respect rate per timeframe (touch -> hold 0.5 ATR or break)
  2. Entry test (limit at edge) with stop-buffer sweep:
     0.25 / 0.5 / 0.75 / 1.0 ATR beyond zone extreme
  3. Absolute target = 2.0 ATR from edge (multi-day swings need room)

Question: how must stop/ATR rules change when zones are multi-day
institutional commitments instead of intraday noise?
"""
import sys
from pathlib import Path

# Repo-rooted, never cwd: sys.path '.' imported whatever
# goldenswing the caller's directory happened to hold, and
# the relative CSV path read a different file per cwd.
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
DEFAULT_CSV = (REPO / 'data'
               / 'OANDA_XAU_USD_H1_20241001_20261012.csv')

from goldenswing.v2_confluence.fvg import FVGTracker


def load_h1(path):
    """Load OHLC, refusing unsound bars (scripts8c): duplicate
    header columns (DictReader last-wins priced closes at 999),
    extra/missing fields, blank rows, respelled floats
    (1_0/unicode digits), NaN/inf/non-positive prices,
    open/close outside [low, high], and non-increasing
    timestamps (out-of-order or aware/naive duplicate instants)
    used to flow through and exit 0 on a fabricated reading."""
    import csv
    import math
    import re
    from datetime import datetime, timedelta, timezone

    ts, o, h, l, c = [], [], [], [], []
    prev = None
    prev_close = None
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        try:
            header = next(reader)
        except StopIteration:
            raise ValueError("empty csv: no header") from None
        if len(header) != len(set(header)) or any(
                not col.strip() for col in header):
            raise ValueError(f"duplicate/blank header: {header!r}")
        required = ("ts", "open", "high", "low", "close")
        missing = [k for k in required if k not in header]
        if missing:
            raise ValueError(f"missing columns: {missing}")
        idx = {k: header.index(k) for k in required}
        for i, row in enumerate(reader):
            if not row or all(not cell.strip() for cell in row):
                raise ValueError(f"row {i}: blank row")
            if len(row) != len(header):
                raise ValueError(
                    f"row {i}: {len(row)} fields, "
                    f"header has {len(header)}")
            try:
                stamp = datetime.fromisoformat(
                    row[idx["ts"]].replace("Z", "+00:00"))
            except ValueError as exc:
                raise ValueError(f"row {i}: {exc}") from exc
            stamp = (stamp.replace(tzinfo=timezone.utc)
                     if stamp.tzinfo is None
                     else stamp.astimezone(timezone.utc))
            if prev is not None and stamp <= prev:
                raise ValueError(
                    f"row {i}: timestamps not strictly "
                    "increasing (duplicate/out-of-order bar)")
            if stamp > datetime.now(timezone.utc) \
                    + timedelta(days=1):
                # Future bars dressed as a current reading
                # (scripts9c).
                raise ValueError(
                    f"row {i}: future-stamped bar")
            prev = stamp
            vals = []
            for k in ("open", "high", "low", "close"):
                text = row[idx[k]]
                if not re.fullmatch(
                        r"[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)"
                        r"([eE][+-]?[0-9]{1,3})?", text):
                    raise ValueError(
                        f"row {i}: {k} is not a plain "
                        f"ASCII number: {text!r}")
                vals.append(float(text))
            if not all(math.isfinite(v) and 0.01 <= v <= 1e6
                       for v in vals):
                # Epsilon/huge prices are a foreign scale,
                # not gold bars (scripts9c).
                raise ValueError(
                    f"row {i}: OHLC outside sane price scale")
            if prev_close is not None and not (
                    0.1 <= vals[3] / prev_close <= 10.0):
                raise ValueError(
                    f"row {i}: close jumps a foreign scale "
                    f"({prev_close} -> {vals[3]})")
            prev_close = vals[3]
            if vals[1] < max(vals[0], vals[3]) or \
                    vals[2] > min(vals[0], vals[3]):
                raise ValueError(
                    f"row {i}: open/close outside [low, high]")
            ts.append(row[idx["ts"]])
            o.append(vals[0]); h.append(vals[1])
            l.append(vals[2]); c.append(vals[3])
    return ts, o, h, l, c


def resample(ts, o, h, l, c, n):
    """Causal OHLC resample: every n H1 bars -> 1 bar."""
    if type(n) is not int or n < 1:
        raise ValueError(f"resample width must be a positive int, got {n!r}")
    import math as _math

    if not (len(ts) == len(o) == len(h) == len(l) == len(c)):
        raise ValueError("resample series length mismatch")
    if any(type(v) not in (int, float)
           or not _math.isfinite(v) or v <= 0
           for series in (o, h, l, c) for v in series):
        raise ValueError("resample bars are not plain prices")
    ts2, o2, h2, l2, c2 = [], [], [], [], []
    for i in range(0, len(c) - n + 1, n):
        ts2.append(ts[i])
        o2.append(o[i])
        h2.append(max(h[i:i+n]))
        l2.append(min(l[i:i+n]))
        c2.append(c[i+n-1])
    return ts2, o2, h2, l2, c2


def atr(h, l, c, i, n=14):
    if i < n:
        return 0.0
    return sum(max(h[k]-l[k], abs(h[k]-c[k-1]), abs(l[k]-c[k-1]))
               for k in range(i-n+1, i+1)) / n


def run(tf_name, o, h, l, c, buf_mults=(0.25, 0.5, 0.75, 1.0)):
    import math as _math

    if type(tf_name) is not str or not tf_name.strip() \
            or len(tf_name) > 40:
        raise ValueError(f"unreadable timeframe: {tf_name!r}")
    if any(type(bm) not in (int, float)
           or not _math.isfinite(bm) or not 0 < bm <= 10
           for bm in buf_mults):
        raise ValueError(
            f"degenerate buffer multipliers: {buf_mults!r}")
    if not (len(o) == len(h) == len(l) == len(c)):
        raise ValueError("OHLC series length mismatch")
    n = len(c)
    tracker = FVGTracker(max_age_bars=60)
    events = []
    for i in range(n):
        tracker.on_bar(h[i], l[i], i)
        for z in tracker.active():
            if i <= z.formed_idx:
                continue
            t = (l[i] <= z.top and h[i] >= z.bottom) if z.direction == 1 \
                else (h[i] >= z.bottom and l[i] <= z.top)
            if t and not any(e[0] is z for e in events):
                events.append((z, i))

    # zone respect (touch -> hold 0.5 ATR or close-through break)
    holds = breaks = 0
    for z, ti in events:
        a = atr(h, l, c, ti)
        if a <= 0:
            continue
        for k in range(ti+1, min(ti+21, n)):
            if z.direction == 1:
                if c[k] < z.bottom:
                    breaks += 1; break
                if h[k] >= z.top + 0.5*a:
                    holds += 1; break
            else:
                if c[k] > z.top:
                    breaks += 1; break
                if l[k] <= z.bottom - 0.5*a:
                    holds += 1; break
    tot = holds + breaks
    if not tot:
        print(f"\n=== {tf_name}: {len(events)} touches, "
              f"INCONCLUSIVE (0 resolved) ===")
        return 0
    print(f"\n=== {tf_name}: {len(events)} touches, "
          f"respect {100*holds/tot:.1f}% ({holds}/{tot}) ===")

    # entry test per stop buffer
    for bm in buf_mults:
        rs = []
        for z, ti in events:
            a = atr(h, l, c, ti)
            if a <= 0:
                continue
            buf = bm * a
            edge = z.top if z.direction == 1 else z.bottom
            extreme = z.bottom if z.direction == 1 else z.top
            # fill: penetration >= 0.05 ATR (realistic)
            pen = (l[ti] <= edge - 0.05*a) if z.direction == 1 \
                else (h[ti] >= edge + 0.05*a)
            if not pen:
                continue
            # Gap-through bar never traded the edge: no
            # fill at the claimed limit price (scripts9c).
            if not l[ti] <= edge <= h[ti]:
                continue
            if z.direction == 1 and c[ti] < z.bottom:
                continue
            if z.direction == -1 and c[ti] > z.top:
                continue
            entry = edge
            stop = extreme - buf if z.direction == 1 else extreme + buf
            risk = abs(entry - stop)
            if risk <= 0:
                continue
            target = edge + 2.0*a if z.direction == 1 else edge - 2.0*a
            r = None
            for k in range(ti+1, min(ti+22, n)):
                if z.direction == 1 and c[k] < z.bottom:
                    r = (c[k]-entry)/risk; break
                if z.direction == -1 and c[k] > z.top:
                    r = (entry-c[k])/risk; break
                if z.direction == 1:
                    if l[k] <= stop: r = (stop-entry)/risk; break
                    if h[k] >= target: r = (target-entry)/risk; break
                else:
                    if h[k] >= stop: r = (entry-stop)/risk; break
                    if l[k] <= target: r = (entry-target)/risk; break
            if r is not None:
                # fix short target R sign
                rs.append(r)
        # recompute short target R correctly
        ntr = len(rs)
        if ntr:
            tot_r = sum(rs)
            wins = sum(1 for r in rs if r > 0)
            pf = sum(r for r in rs if r > 0) / (-sum(r for r in rs if r <= 0) or 1e-9)
            print(f"  buf {bm:.2f} ATR: {ntr} trades | {tot_r:+.1f}R | "
                  f"win {100*wins/ntr:.1f}% | PF {pf:.2f} | avg {tot_r/ntr:+.3f}R")
    return tot


def main(argv=None):
    if argv is not None and (type(argv) not in (list, tuple) or any(type(t) is not str for t in argv)):
        print("argv is not a list of strings — refusing", file=sys.stderr)
        return 2
    argv = list([] if argv is None else argv)
    if argv in (['-h'], ['--help']):
        print('usage: test_fvg_htf.py (no arguments)')
        return 0
    if argv:
        print('usage: test_fvg_htf.py (no arguments)',
              file=sys.stderr)
        return 2
    try:
        ts, o, h, l, c = load_h1(DEFAULT_CSV)
    except (OSError, ValueError) as exc:
        print(f'cannot load {DEFAULT_CSV}: {exc}',
              file=sys.stderr)
        return 2
    print(f"H1 bars: {len(c)}")
    resolved = 0
    for name, nb in (("H4", 4), ("D1", 24)):
        ts2, o2, h2, l2, c2 = resample(ts, o, h, l, c, nb)
        print(f"{name} bars: {len(c2)}")
        resolved += run(name, o2, h2, l2, c2) or 0
    if not resolved:
        print("INCONCLUSIVE: zero resolved FVG touches")
        return 3
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
