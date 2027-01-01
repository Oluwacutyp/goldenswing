"""FVG entry A/B test: limit-at-touch vs. confirmation.

Question: when price reaches an active FVG zone, fire immediately or wait?

  Entry A (limit):  on first touch, fill at zone edge. No confirmation.
  Entry B (confirm): on first touch, wait for a rejection signal —
                    next bar closes back above zone top (bullish) with a
                    lower wick into the zone. Enter at that bar's close.
                    No signal within 5 bars -> skip.

Shared (isolates the entry variable):
  Stop:        beyond zone extreme + 0.25 ATR (catastrophic backstop)
  Invalidation: close through the zone -> exit immediately at close
  Target:      1.5R fixed
  Risk:        1R per trade, results in R multiples

Causal throughout: tracker fed bar-by-bar, signals only from closed bars.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.v2_confluence.fvg import FVGTracker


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


def atr(h, l, c, i, n=14):
    if i < n:
        return 0.0
    return sum(max(h[k] - l[k], abs(h[k] - c[k-1]), abs(l[k] - c[k-1]))
               for k in range(i - n + 1, i + 1)) / n


def simulate(zones_events, o, h, l, c, mode, min_pen_atr=0.0, offset_atr=0.0):
    """zones_events: list of (zone, touch_idx). Returns list of R multiples.

    Fill realism via two mechanisms (use one, not both):
      min_pen_atr: limit at edge; fills ONLY if touch bar penetrates the edge
                   by >= min_pen_atr (queue-priority proxy).
      offset_atr:  limit placed offset_atr INSIDE the zone; fills iff the bar
                   trades at-or-through the limit price. The offset IS the
                   certainty — price demonstrably traded there.
    Fill price is always the limit price.
    """
    if mode not in ('limit', 'confirm', 'confirmation'):
        # An unknown mode used to fall into the confirmation
        # branch and report its numbers under the typed name.
        raise ValueError(f'unknown simulate mode: {mode!r}')
    import math as _math
    for _name, _val in (('min_pen_atr', min_pen_atr),
                        ('offset_atr', offset_atr)):
        if type(_val) not in (int, float) \
                or not _math.isfinite(_val) or _val < 0:
            raise ValueError(
                f'{_name} must be finite and >= 0, got {_val!r}')
    n = len(c)
    if not (len(o) == len(h) == len(l) == n):
        raise ValueError("OHLC series length mismatch")
    results = []
    for zone, touch_idx in zones_events:
        # Type dress refused (scripts9c): direction "1" fell
        # into the bearish branch and minted R; Decimal/str
        # zone prices crashed or claimed stored values.
        if type(getattr(zone, "direction", None)) is not int \
                or zone.direction not in (1, -1) \
                or type(getattr(zone, "top", None)) \
                not in (int, float) \
                or type(getattr(zone, "bottom", None)) \
                not in (int, float) \
                or not _math.isfinite(zone.top) \
                or not _math.isfinite(zone.bottom) \
                or not zone.top > zone.bottom > 0:
            raise ValueError(f"degenerate zone: {zone!r}")
        if type(touch_idx) is not int \
                or not 0 <= touch_idx < n:
            raise ValueError(
                f"touch index out of range: {touch_idx!r}")
        a = atr(h, l, c, touch_idx)
        if a <= 0:
            continue
        buf = 0.25 * a
        if zone.direction == 1:  # bullish
            edge, extreme = zone.top, zone.bottom
            limit = edge - offset_atr * a      # inside = below the top
        else:
            edge, extreme = zone.bottom, zone.top
            limit = edge + offset_atr * a      # inside = above the bottom

        # --- entry ---
        if mode == 'limit':
            if offset_atr > 0:
                filled = (l[touch_idx] <= limit) if zone.direction == 1 \
                    else (h[touch_idx] >= limit)
            else:
                min_pen = min_pen_atr * a
                filled = (l[touch_idx] <= edge - min_pen) if zone.direction == 1 \
                    else (h[touch_idx] >= edge + min_pen)
            # Gap-through: the touch bar must actually trade
            # the limit price.  A bar gapping far beyond the
            # zone never traded the edge, yet filled there
            # and booked +1.5R on recovery (scripts9c).
            if not l[touch_idx] <= limit <= h[touch_idx]:
                continue
            if zone.direction == 1 and c[touch_idx] < zone.bottom:
                continue
            if zone.direction == -1 and c[touch_idx] > zone.top:
                continue
            if not filled:
                continue  # missed: queue never cleared / level never reached
            entry_px = limit
            entry_idx = touch_idx
        else:  # confirmation
            entry_px, entry_idx = None, None
            for j in range(touch_idx + 1, min(touch_idx + 6, n)):
                touched = (l[j] <= zone.top and h[j] >= zone.bottom) if zone.direction == 1 \
                    else (h[j] >= zone.bottom and l[j] <= zone.top)
                if not touched:
                    continue
                if zone.direction == 1:
                    # rejection: wick into zone, close back above top
                    if l[j] < zone.top and c[j] > zone.top and c[j] > o[j]:
                        entry_px, entry_idx = c[j], j
                        break
                else:
                    if h[j] > zone.bottom and c[j] < zone.bottom and c[j] < o[j]:
                        entry_px, entry_idx = c[j], j
                        break
            if entry_px is None:
                continue  # no confirmation: no trade

        # --- stop / target ---
        # ABSOLUTE geometry: stop and target fixed from the zone, not from entry.
        # This isolates the offset's true cost: worse entry = smaller R per
        # winner, larger R per loser, with stop always -1R by construction.
        # (R-defined targets would mechanically pull closer with worse entries,
        #  flattering the offset — a measurement artifact, not edge.)
        if zone.direction == 1:
            stop = extreme - buf
            target = edge + 1.0 * a
            risk = entry_px - stop
        else:
            stop = extreme + buf
            target = edge - 1.0 * a
            risk = stop - entry_px
        if risk <= 0:
            continue

        # --- walk forward ---
        r = None
        for k in range(entry_idx + 1, min(entry_idx + 49, n)):
            # invalidation first: close through the zone
            if zone.direction == 1 and c[k] < zone.bottom:
                r = (c[k] - entry_px) / risk
                break
            if zone.direction == -1 and c[k] > zone.top:
                r = (entry_px - c[k]) / risk
                break
            # stop / target (stop-first on ambiguity)
            if zone.direction == 1:
                if l[k] <= stop:
                    r = (stop - entry_px) / risk
                    break
                if h[k] >= target:
                    r = 1.5
                    break
            else:
                if h[k] >= stop:
                    r = (entry_px - stop) / risk
                    break
                if l[k] <= target:
                    r = 1.5
                    break
        if r is not None:
            results.append(r)
    return results


def summarize(name, rs):
    import math as _math

    if type(name) is not str or not name.strip() \
            or len(name) > 80:
        raise ValueError(f"unreadable summary name: {name!r}")
    rs = list(rs)
    if any(type(r) not in (int, float)
           or not _math.isfinite(r) or abs(r) > 1e6
           for r in rs):
        # NaN/inf/bool R printed as a PF reading (scripts9c).
        raise ValueError("degenerate R in summary")
    n = len(rs)
    if not n:
        print(f"{name}: no trades")
        return 0
    wins = [r for r in rs if r > 0]
    tot = sum(rs)
    pf_num = sum(wins)
    pf_den = -sum(r for r in rs if r <= 0) or 1e-9
    print(f"{name}: {n} trades | total {tot:+.1f}R | win {100*len(wins)/n:.1f}% | "
          f"PF {pf_num/pf_den:.2f} | avg {tot/n:+.3f}R")
    return n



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
    if n < MIN_BARS:
        print(f"INCONCLUSIVE: {n} bars below the {MIN_BARS}-bar "
              f"floor — no entry A/B reading is possible.")
        return 3

    tracker = FVGTracker(max_age_bars=100)
    touch_events = []  # (zone, touch_idx) — first touch only

    for i in range(n):
        new_zones = tracker.on_bar(h[i], l[i], i)
        # detect first touch of any active zone
        for z in tracker.active():
            if i <= z.formed_idx:
                continue
            touched = (l[i] <= z.top and h[i] >= z.bottom) if z.direction == 1 \
                else (h[i] >= z.bottom and l[i] <= z.top)
            if touched and not any(ev[0] is z for ev in touch_events):
                touch_events.append((z, i))

    print(f"{len(touch_events)} first-touch events")
    measured = 0
    print("--- fill-realism via penetration threshold (limit at edge) ---")
    for pen in (0.0, 0.05, 0.10, 0.20):
        rs = simulate(touch_events, o, h, l, c, 'limit', min_pen_atr=pen)
        measured += summarize(f"pen>={pen:.2f} ATR", rs)
    print("--- offset inside zone (offset IS the fill certainty) ---")
    for off in (0.0, 0.02, 0.05, 0.10):
        rs = simulate(touch_events, o, h, l, c, 'limit', offset_atr=off)
        measured += summarize(f"offset {off:.2f} ATR", rs)
    if not touch_events or not measured:
        print("INCONCLUSIVE: zero first-touch trades measured — "
              "the A/B comparison says nothing.")
        return 3
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
