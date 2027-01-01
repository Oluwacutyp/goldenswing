"""FVG x Confluence backtest integration.

Architecture: the simulation loop feeds one closed bar at a time into
FVGTracker.on_bar(high, low, idx). After feeding bar i, tracker state
reflects everything known through bar i — so signal evaluation at bar i
is causal by construction. No lookahead possible.

At each bar:
  1. tracker.on_bar(h[i], l[i], i)          # update zones + lifecycle
  2. factors = fvg_factors(tracker)          # active zones -> Factor objects
  3. factors += structure_factors(...)       # swing levels (causal)
  4. zone = score_confluence(...)            # independence-aware scoring

Evaluation: for every FVG zone formed, did price respect it (touch zone
then move >= 0.5 ATR favorably within 24 bars) or violate it (close
through)? Split by confluence score.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.v2_confluence.fvg import FVGTracker
from goldenswing.v2_confluence.engine import Factor, score_confluence


def load_ohlc(path):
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


MIN_BARS = 200
DEFAULT_CSV = (Path(__file__).resolve().parents[1] / 'data'
               / 'OANDA_XAU_USD_H1_20241001_20261012.csv')


def atr(high, low, close, i, n=14):
    if i < n:
        return 0.0
    trs = []
    for k in range(i - n + 1, i + 1):
        trs.append(max(high[k] - low[k],
                       abs(high[k] - close[k - 1]),
                       abs(low[k] - close[k - 1])))
    return sum(trs) / n


def swing_levels(high, low, i, lookback=50):
    """Causal swing highs/lows over lookback bars ending at i. Returns Factors."""
    if i < lookback:
        return []
    factors = []
    win_h, win_l = high[i - lookback:i], low[i - lookback:i]
    sh, sl = max(win_h), min(win_l)
    # anchor = bar where the extreme occurred
    ah = i - lookback + win_h.index(sh)
    al = i - lookback + win_l.index(sl)
    factors.append(Factor('structure', sh, ah, 'swing_high_resistance'))
    factors.append(Factor('structure', sl, al, 'swing_low_support'))
    return factors


def fvg_factors(tracker: FVGTracker):
    """Active FVG zones -> confluence Factors."""
    out = []
    for z in tracker.active():
        label = 'bullish' if z.direction == 1 else 'bearish'
        out.append(Factor('fvg', z.mid, z.anchor_idx, label))
    return out



def _duplicate_flag(argv, flags):
    """Duplicate flags refuse: argparse last-wins silently
    replaced the first stated value (scripts7c).  argv=None
    means the real CLI argv, exactly as parse_args sees it."""
    toks = list(sys.argv[1:] if argv is None else argv)
    if any(t in ("-h", "--help") for t in toks
           if type(t) is str):
        return None
    seen = set()
    for tok in toks:
        if type(tok) is not str:
            return "non-text"
        if tok == "--":
            break
        name = tok.split("=", 1)[0]
        if name in flags:
            if name in seen:
                return name
            seen.add(name)
    return None



class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print("usage: bad_input", file=sys.stderr)
        raise SystemExit(2)


def _argv_guard(parser, argv, repeat=()):
    """Hostile argv named generically, never echoed:
    --help-plus-junk exit 0, unknown/positional echo and
    non-list/non-str crash in duplicate-only parse_args
    (hostile18)."""
    if argv is None:
        tokens = list(sys.argv[1:])
    elif type(argv) in (str, bytes):
        parser.error("argv must be a token list")
    else:
        try:
            tokens = list(argv)
        except TypeError:
            parser.error("argv must be a token list")
    seen = set()
    for tok in tokens:
        if type(tok) is not str:
            parser.error("argv must be plain strings")
        if tok == "--":
            break
        if tok.startswith("--") and len(tok) > 2:
            name = tok[2:].split("=", 1)[0]
            if name in seen and name not in repeat:
                parser.error("duplicate flag")
            seen.add(name)
        elif tok.startswith("-") and tok != "-" \
                and not tok[1].isdigit():
            if tok != "-h":
                parser.error("unknown flag")
            if "h" in seen:
                parser.error("duplicate flag")
            seen.add("h")
    if ("help" in seen or "h" in seen) and len(tokens) > 1:
        parser.error("--help takes no other arguments")
    return tokens


def main(argv=None) -> int:
    if argv is not None and type(argv) not in (list, tuple):
        print('argv is not a list — refusing', file=sys.stderr)
        return 2
    if _duplicate_flag(argv, ('--csv',)):
        print('duplicate flag — refusing',
              file=sys.stderr)
        return 2
    ap = _Parser(description=__doc__, allow_abbrev=False)
    ap.add_argument('--csv', type=Path, default=DEFAULT_CSV)
    args = ap.parse_args(_argv_guard(ap, argv))
    try:
        ts, o, h, l, c = load_ohlc(args.csv)
    except (OSError, ValueError) as exc:
        print(f"cannot load {args.csv}: {exc}", file=sys.stderr)
        return 2
    n = len(c)
    print(f"Loaded {n} H1 bars")
    if n < MIN_BARS:
        print(f"INCONCLUSIVE: {n} bars below the {MIN_BARS}-bar "
              f"floor — no confluence reading is possible.")
        return 3

    tracker = FVGTracker(max_age_bars=100)
    results = []  # (score, respected: bool)

    # Track zones formed during the loop for outcome evaluation
    pending = {}  # formed_idx -> (zone, entry_bar)

    for i in range(n):
        # 1. Feed the closed bar — tracker state now causal through bar i
        new_zones = tracker.on_bar(h[i], l[i], i)

        # 2-4. Build factors and score confluence at current price
        a = atr(h, l, c, i)
        if a <= 0:
            continue
        factors = fvg_factors(tracker) + swing_levels(h, l, i)
        zone = score_confluence(
            price=c[i],
            structure=[f for f in factors if f.category == 'structure'],
            fvg=[f for f in factors if f.category == 'fvg'],
            atr=a,
        )

        # Record newly formed zones for outcome tracking
        for z in new_zones:
            # confluence score AT formation (causal), evaluated at zone mid
            fz = [Factor('fvg', z.mid, z.anchor_idx,
                         'bullish' if z.direction == 1 else 'bearish')]
            sz = swing_levels(h, l, i)
            zscore = score_confluence(price=z.mid, structure=sz, fvg=fz, atr=a)
            pending[z.formed_idx] = (z, zscore.score, i, False)  # 4th: touched?

        # 5. Evaluate pending zones:
        #    - must first TRADE INTO the zone (touch)
        #    - then: hold (favorable 0.5 ATR move) or break (close through)?
        for fidx in list(pending.keys()):
            z, score, entry, touched = pending[fidx]
            if i <= entry:
                continue
            if not touched:
                # check touch: bar traded into the zone
                if z.direction == 1 and l[i] <= z.top and h[i] >= z.bottom:
                    pending[fidx] = (z, score, entry, True)
                elif z.direction == -1 and h[i] >= z.bottom and l[i] <= z.top:
                    pending[fidx] = (z, score, entry, True)
                elif i - entry >= 48:
                    del pending[fidx]  # never touched: no trade, no outcome
                continue
            # touched: hold or break?
            a_now = atr(h, l, c, i) or a
            if z.direction == 1:
                if c[i] < z.bottom:
                    results.append((score, False)); del pending[fidx]
                elif h[i] >= z.top + 0.5 * a_now:
                    results.append((score, True)); del pending[fidx]
            else:
                if c[i] > z.top:
                    results.append((score, False)); del pending[fidx]
                elif l[i] <= z.bottom - 0.5 * a_now:
                    results.append((score, True)); del pending[fidx]
            if fidx in pending and i - entry >= 48:
                del pending[fidx]  # touched but neither: inconclusive

    # Report by confluence score
    from collections import defaultdict
    by_score = defaultdict(lambda: [0, 0])  # score -> [respected, violated]
    for score, respected in results:
        by_score[score][0 if respected else 1] += 1

    print(f"\nEvaluated {len(results)} touched FVG zones (hold=+0.5 ATR, break=close through):")
    print(f"{'Score':<8} {'N':<6} {'Respect%':<10}")
    for s in sorted(by_score):
        r, v = by_score[s]
        tot = r + v
        print(f"{s:<8} {tot:<6} {100*r/tot:<10.1f}")
    if not results:
        print("INCONCLUSIVE: zero touched FVG zones evaluated — "
              "the confluence split says nothing.")
        return 3
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
