"""Tier 1 vs Tier 3: does volatility expansion veto FVG setups? Does Daily
alignment amplify them? H4 FVG zones split two ways:

  A. Regime at formation: EXPANSION (ATR/ATR20 > 2.0, hysteresis exit 1.7)
     vs NORMAL. Expectation: expansion kills zone respect -> Tier 1 veto justified.
  B. Daily alignment: H4 zone within 0.5 ATR of a D1 swing level vs isolated.
     Expectation: aligned zones hold better -> HTF bonus justified.

Outcome: touch -> hold 0.5 ATR (respect) or close-through (violate).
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
    if type(n) is not int or n < 1:
        raise ValueError(f'resample width must be a positive int, got {n!r}')
    import math as _math

    if not (len(ts) == len(o) == len(h) == len(l) == len(c)):
        raise ValueError("resample series length mismatch")
    if any(type(v) not in (int, float)
           or not _math.isfinite(v) or v <= 0
           for series in (o, h, l, c) for v in series):
        raise ValueError("resample bars are not plain prices")
    ts2, o2, h2, l2, c2 = [], [], [], [], []
    for i in range(0, len(c) - n + 1, n):
        ts2.append(ts[i]); o2.append(o[i])
        h2.append(max(h[i:i+n])); l2.append(min(l[i:i+n])); c2.append(c[i+n-1])
    return ts2, o2, h2, l2, c2


def atr(h, l, c, i, n=14):
    if i < n:
        return 0.0
    return sum(max(h[k]-l[k], abs(h[k]-c[k-1]), abs(l[k]-c[k-1]))
               for k in range(i-n+1, i+1)) / n


def atr_ratio(h, l, c, i, fast=14, slow=20):
    """ATR[i] / SMA(ATR, slow). Hysteresis applied by caller."""
    if i < slow + 14:
        return 1.0
    now = atr(h, l, c, i, fast)
    past = sum(atr(h, l, c, k, fast) for k in range(i-slow+1, i+1)) / slow
    return now / past if past > 0 else 1.0


def d1_swings(h, l, i, lookback=20):
    """D1 swing high/low over lookback bars ending at i (causal)."""
    if i < lookback:
        return []
    wh, wl = h[i-lookback:i], l[i-lookback:i]
    return [(max(wh), i-lookback+wh.index(max(wh))),
            (min(wl), i-lookback+wl.index(min(wl)))]


def main(argv=None):
    if argv is not None and (type(argv) not in (list, tuple) or any(type(t) is not str for t in argv)):
        print("argv is not a list of strings — refusing", file=sys.stderr)
        return 2
    argv = list([] if argv is None else argv)
    if argv in (['-h'], ['--help']):
        print('usage: test_tier1_veto.py (no arguments)')
        return 0
    if argv:
        print('usage: test_tier1_veto.py (no arguments)',
              file=sys.stderr)
        return 2
    try:
        ts, o, h, l, c = load_h1(DEFAULT_CSV)
    except (OSError, ValueError) as exc:
        print(f'cannot load {DEFAULT_CSV}: {exc}',
              file=sys.stderr)
        return 2
    _, o4, h4, l4, c4 = resample(ts, o, h, l, c, 4)
    _, od, hd, ld, cd = resample(ts, o, h, l, c, 24)
    n4, nd = len(c4), len(cd)

    tracker = FVGTracker(max_age_bars=60)
    zones = []  # (zone, formed_idx)
    for i in range(n4):
        for z in tracker.on_bar(h4[i], l4[i], i):
            zones.append((z, i))

    # regime state with hysteresis, evaluated at formation
    # Calibrated: H4 99th pct ATR-ratio ~= 1.57. Enter expansion at 1.6, exit 1.4.
    expansion = False
    regime_at = {}
    for i in range(n4):
        r = atr_ratio(h4, l4, c4, i)
        if not expansion and r > 1.6:
            expansion = True
        elif expansion and r < 1.4:
            expansion = False
        regime_at[i] = expansion

    # outcome per zone
    def outcome(z, fi):
        a = atr(h4, l4, c4, fi)
        if a <= 0:
            return None
        for k in range(fi+1, min(fi+22, n4)):
            if z.direction == 1:
                if c4[k] < z.bottom: return (False, a)
                if h4[k] >= z.top + 0.5*a: return (True, a)
            else:
                if c4[k] > z.top: return (False, a)
                if l4[k] <= z.bottom - 0.5*a: return (True, a)
        return None

    # A: regime split
    for name, pred in (("EXPANSION", lambda fi: regime_at[fi]),
                       ("NORMAL", lambda fi: not regime_at[fi])):
        holds = viol = 0
        for z, fi in zones:
            oc = outcome(z, fi)
            if oc is None or not pred(fi):
                continue
            holds, viol = (holds+1, viol) if oc[0] else (holds, viol+1)
        tot = holds + viol
        print(f"Regime {name}: {tot} zones, respect "
              f"{100*holds/tot:.1f}% ({holds}/{tot})" if tot else f"Regime {name}: no zones")

    # B: daily alignment split (map H4 idx -> D1 idx)
    holds_a = viol_a = holds_i = viol_i = 0
    for z, fi in zones:
        oc = outcome(z, fi)
        if oc is None:
            continue
        respected, a = oc
        di = fi // 6  # 6 H4 bars per D1
        aligned = False
        if di < nd:
            for px, _ in d1_swings(hd, ld, di):
                if abs(px - z.mid) <= 0.5 * a:
                    aligned = True
                    break
        if aligned:
            holds_a, viol_a = (holds_a+1, viol_a) if respected else (holds_a, viol_a+1)
        else:
            holds_i, viol_i = (holds_i+1, viol_i) if respected else (holds_i, viol_i+1)
    ta, ti = holds_a+viol_a, holds_i+viol_i
    if ta:
        print(f"Daily-aligned: {ta} zones, respect {100*holds_a/ta:.1f}%")
    else:
        print("Daily-aligned: 0 zones, INCONCLUSIVE")
    if ti:
        print(f"Isolated 4H:   {ti} zones, respect {100*holds_i/ti:.1f}%")
    else:
        print("Isolated 4H:   0 zones, INCONCLUSIVE")
    if not zones or not (ta or ti):
        print("INCONCLUSIVE: zero resolved FVG zones")
        return 3
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
