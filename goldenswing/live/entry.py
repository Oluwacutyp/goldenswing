"""STATE 5 Entry + alternate scenarios.  Professional desk
execution: no chasing, no half-assed entries.

ENTRY TYPES:
- LIMIT (preferred, ~70%): price retraces into the FVG / OB /
  breaker / mitigation block.  Limit at the FVG CE (50% of
  the FVG) for longs/shorts, OB mid, or breaker.  Only with
  FVG unmitigated + BOS holds + CHoCH valid + retracement
  within window (3 M15 normal, 12 M15 complex).  Expiry: the
  limit pending expires after 4 H1 bars (existing
  ``pending_expiry``); unfilled -> cancel, log expired.
- MARKET (confirm close, ~30%): displacement + CHoCH + FVG
  confirm close, price does NOT retrace into the FVG within
  1 M15 bar (it runs away) AND price is within 0.25 ATR of
  the FVG edge (not chased > 1 ATR from the FVG).  Market on
  the confirm close (next tick after the CHoCH bar close).
  Price > 1.0 ATR from the FVG without retracement = DO NOT
  CHASE ("missed, price ran >1 ATR, no chase"), back to
  STATE 1.
- STOP (breakout path ONLY): breakout path (momentum breach),
  entry = stop beyond the breakout edge + 0.1 ATR, on retest
  hold / BOS confirm.  NEVER a stop for mean-reversion sweep
  setups.

SL — STRICT, relative to the sweep extreme (invalidation, not
arbitrary ATR):
- LONG: SL = min(sweep_low, FVG_low, CHoCH_extreme) - 0.25 ATR.
  NOT below the FVG low alone (FVG low is entry, sweep low is
  invalidation).  If the FVG low is below the sweep low, SL =
  FVG low - 0.25 ATR (farther of the two).  If the CHoCH
  extreme is below the sweep low, SL = CHoCH extreme - 0.25
  ATR (farther).  Rule: SL = min(...) - 0.25 ATR.
- SHORT: SL = max(sweep_high, FVG_high, CHoCH_extreme) + 0.25 ATR.
- SL distance < 0.5 ATR -> setup INVALID ("SL too tight").
  SL distance > 3.0 ATR -> setup INVALID ("SL too wide").
- SL never moves against the trade; only trailing up (long)
  / down (short) behind structure / FVG / BOS, after +1R
  breakeven (runner / tick management owns the trail).

TP:
- TP1 = +1R (breakeven + 50% partial), TP2 = +2R (25%
  partial) OR HTF opposite zone / liquidity pool, whichever
  closer, TP3 = +3R (25% runner) OR HTF opposite zone /
  major liquidity pool.
- R:R check: TP1/SL >= 1.0, TP2/SL >= 2.0, else skip
  ("R:R <2, skip").

SIZING: risk per trade = config risk (e.g. 1% equity or
fixed lots 0.01 on $12).  lots = risk / SL distance, capped
by the margin shield (runner-owned — this module returns the
uncapped plan + size multiplier; the runner applies margin),
by HTF zone score (MAJOR 1.0x, MINOR 0.5x), by SMT fail
(-20% size), by complex pullback (-10% size, wider window =
less conviction).  One trade per setup, one position per HTF
zone at a time (runner-owned — no position state lives here).

ALTERNATES:
- Complex Pullback (multi-leg / ABC): sweep + displacement,
  but price does NOT pull back into the FVG within 3 M15
  bars — instead a secondary consolidation / complex ABC
  correction.  As long as the FVG remains UNMITIGATED (no
  close inside) AND the HTF zone stays valid AND BOS holds
  (no close back through the CHoCH extreme + FVG mitigated),
  the retracement window EXTENDS to 12 M15 bars (3h).
  Secondary test allowed: price touches the FVG, wicks,
  closes away, then touches again — still valid if the FVG
  is unmitigated + BOS holds.  BOS breaks OR FVG mitigated
  -> invalidate, back to STATE 1.  Size -10%.
- SMT Divergence (Gold vs DXY / Silver): confluence, NEVER a
  veto.  DXY unavailable -> SMT neutral 0, never blocks.
  Gold CHoCH long should coincide with DXY CHoCH short /
  DXY sweep high + displacement down, or DXY failing to make
  a new high (divergence).  DXY making a new high while Gold
  prints CHoCH long = SMT FAIL (-10, require stronger confirm
  MSB + FVG + volume).  Silver: Gold + Silver agree on CHoCH
  direction = PASS +10; one fails = FAIL -10.
- Nested TF Execution: an M15 FVG too wide for a tight R:R
  stop.  Once inside the M15 FVG band, drop to M5 (primary) /
  M1 (surgical) for a sub-TF CHoCH + sub-FVG inside the M15
  FVG.  Sub-CHoCH: M5 close beyond the last M5 opposing swing
  inside the M15 FVG + sub-FVG (M5 FVG >= 0.1 ATR).  Entry
  at the sub-FVG CE, SL beyond the sub-CHoCH extreme
  (tighter), TP same HTF target (better R:R).  No sub-CHoCH
  in 6 M5 bars inside the M15 FVG -> fall back to the M15
  FVG CE entry (wider SL, lower size to keep risk same).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction

import numpy as np
import pandas as pd

from .multitf import find_swings
from .min_lot import MIN_LOT, evaluate_min_lot
from .opposing import TIER_SPECS
from .patterns import trend_bias
from .zones import SWING_N

SL_BUFFER_ATR = 0.25
SL_MIN_ATR = 0.5
SL_MAX_ATR = 3.0
LIMIT_EXPIRY_H1_BARS = 4
MARKET_EDGE_MAX_ATR = 0.25
NO_CHASE_ATR = 1.0
STOP_EDGE_BUFFER_ATR = 0.1
MINOR_SIZE_MULT = 0.5
SMT_FAIL_SIZE_MULT = 0.8
COMPLEX_SIZE_MULT = 0.9
LATE_CONFIRM_SIZE_MULT = 0.5
SMT_ADJ = 10.0
SUB_FVG_MIN_ATR = 0.1
SUB_CHOCH_MAX_BARS = 6
XAUUSD_OZ_PER_LOT = 100.0


@dataclass
class EntryPlan:
    """One STATE 5 entry plan (order intent, not the order)."""

    valid: bool = False
    entry_type: str = "none"  # limit | market | stop | none
    entry_price: float | None = None
    stop: float | None = None
    tp1: float | None = None
    tp2: float | None = None
    tp3: float | None = None
    risk_atr: float = 0.0
    rr_tp2: float = 0.0
    size_mult: float = 1.0
    lots: float | None = None
    expiry_h1_bars: int = LIMIT_EXPIRY_H1_BARS
    nested: bool = False
    nested_tf: str = ""
    nested_extreme: float | None = None
    nested_fvg: dict = field(default_factory=dict)
    smt: dict = field(default_factory=dict)
    flags: list = field(default_factory=list)
    invalid_reason: str = ""
    log: str = ""
    min_lot: dict = field(default_factory=dict)


# ---------------------------------------------------------------- SMT

def evaluate_smt(direction: int, *, dxy_frame=None,
                 silver_frame=None) -> dict:
    """SMT divergence: confluence, NEVER a veto, never blocks.

    DXY: Gold CHoCH long wants DXY CHoCH short / DXY failing
    to make a new high (divergence).  DXY making a new high
    while Gold prints CHoCH long = FAIL (-10, require stronger
    confirm MSB + FVG + volume).  Silver: Gold + Silver agree
    on CHoCH direction = PASS (+10); disagree = FAIL (-10).
    Unavailable asset -> neutral 0.
    """
    out = {"status": "neutral", "score_adj": 0.0, "flags": [],
           "detail": [], "dxy": "neutral", "silver": "neutral"}
    direction = _exact_direction(direction)
    if direction is None:
        return out
    # Stored bars only (geo8b): fabricated/reversed SMT
    # column claims flipped a DXY fail to pass and sized
    # the entry full (geo7 residual, now closed).
    def _smt_snapshot(frame):
        stored = _stored_frame(frame)
        if stored is None:
            return None
        index, arrays = stored
        if not all(np.all(np.isfinite(a)) and np.all(a > 0)
                   for a in arrays.values()):
            return None
        return pd.DataFrame(arrays, index=index)

    if silver_frame is not None and silver_frame is dxy_frame:
        # One identity counted twice (geo9b): the same frame
        # aliased as DXY and silver cancelled its own fail.
        silver_frame = None
    dxy_frame = _smt_snapshot(dxy_frame) \
        if dxy_frame is not None else None
    silver_frame = _smt_snapshot(silver_frame) \
        if silver_frame is not None else None
    # --- DXY ---
    if dxy_frame is not None and len(dxy_frame) >= 2 * SWING_N + 5:
        try:
            highs, lows = find_swings(
                dxy_frame["high"].to_numpy(dtype=float),
                dxy_frame["low"].to_numpy(dtype=float), SWING_N)
            close = float(dxy_frame["close"].iloc[-1])
            dxy = "neutral"
            if direction > 0:
                # Gold long wants DXY bearish / divergent.
                if lows and close < lows[-1][1]:
                    dxy = "pass"  # DXY CHoCH short
                elif len(highs) >= 2 and highs[-1][1] > highs[-2][1]:
                    dxy = "fail"  # DXY also bullish: fakeout risk
                elif len(highs) >= 2:
                    dxy = "pass"  # DXY fails to make a new high
            else:
                if highs and close > highs[-1][1]:
                    dxy = "pass"  # DXY CHoCH long
                elif len(lows) >= 2 and lows[-1][1] < lows[-2][1]:
                    dxy = "fail"  # DXY also bearish
                elif len(lows) >= 2:
                    dxy = "pass"  # DXY fails to make a new low
            out["dxy"] = dxy
            out["detail"].append(f"DXY {dxy}")
        except Exception:  # noqa: BLE001,S110 - not QP dress
            pass
    # --- Silver: agree on direction = pass. ---
    if silver_frame is not None and len(silver_frame) >= 10:
        try:
            bias = int(trend_bias(silver_frame)["bias"])
            if bias == direction:
                out["silver"] = "pass"
            elif bias == -direction:
                out["silver"] = "fail"
            out["detail"].append(f"Silver {out['silver']}")
        except Exception:  # noqa: BLE001 - uncomparable
            pass
    adj = 0.0
    fails = 0
    for asset in ("dxy", "silver"):
        if out[asset] == "pass":
            adj += _cap_ceiling(SMT_ADJ, 10.0)
        elif out[asset] == "fail":
            adj -= _cap_ceiling(SMT_ADJ, 10.0)
            fails += 1
    out["score_adj"] = adj
    if fails:
        out["status"] = "fail"
        out["flags"].append("smt_fail_requires_msb_fvg_volume")
        out["detail"].append(
            "SMT fail: Gold CHoCH long, DXY also bullish, "
            "fakeout risk" if direction > 0 else
            "SMT fail: Gold CHoCH short, DXY also bearish, "
            "fakeout risk")
    elif adj > 0:
        out["status"] = "pass"
    return out


# ---------------------------------------------------------------- nested

def _sub_setup(frame, m15_fvg: dict, direction: int,
               atr: float) -> dict | None:
    """Sub-TF CHoCH + sub-FVG inside the M15 FVG band.

    Returns {entry, sub_choch_extreme, sub_fvg, bar_pos} or None.
    The sub-CHoCH must print within 6 sub-TF bars of price
    first entering the M15 FVG band; the sub-FVG (>= 0.1 ATR)
    must overlap the M15 FVG band.
    """
    dir_v = _exact_direction(direction)
    atr_v = _strict_num(atr)
    fvg_s = _stored_dict(m15_fvg)
    if frame is None or dir_v is None or atr_v is None \
            or atr_v <= 0 or fvg_s is None:
        return None
    direction, atr = dir_v, atr_v
    top = _strict_num(fvg_s.get("top"))
    bottom = _strict_num(fvg_s.get("bottom"))
    if top is None or bottom is None or top < bottom:
        return None
    try:
        n = pd.DataFrame.__len__(frame) \
            if isinstance(frame, pd.DataFrame) else 0
        if n < 2 * SWING_N + 5:
            return None
        # Snapshot arrays read once (geo6b): masked/lying
        # sub-TF frames fall back to the M15 limit, never
        # crash or shift bars mid-search.
        stored = _stored_frame(frame, ("high", "low", "close"))
        if stored is None:
            return None
        _index, arrays = stored
        h, l, c = arrays["high"], arrays["low"], arrays["close"]
        if not all(np.all(np.isfinite(a)) and np.all(a > 0)
                   for a in (h, l, c)):
            return None
    except Exception:  # noqa: BLE001 - corrupt sub-TF frame
        return None
    # First sub-TF bar whose range overlaps the M15 FVG band.
    entry_band = None
    for i in range(n):
        if float(h[i]) >= bottom and float(l[i]) <= top:
            entry_band = i
            break
    if entry_band is None:
        return None
    sub_bars_v = _strict_num(SUB_CHOCH_MAX_BARS)
    sub_bars = int(sub_bars_v) if sub_bars_v is not None \
        and sub_bars_v == int(sub_bars_v) \
        and 1 <= sub_bars_v <= 6 else 6
    window_end = min(n - 1, entry_band + sub_bars)
    for pos in range(entry_band, window_end + 1):
        try:
            highs, lows = find_swings(
                h[:pos + 1], l[:pos + 1], SWING_N)
        except Exception:  # noqa: BLE001 - corrupt container
            continue
        close = float(c[pos])
        if direction > 0:
            if not highs or close <= highs[-1][1]:
                continue
            extreme = float(np.min(l[pos:pos + 1]))
        else:
            if not lows or close >= lows[-1][1]:
                continue
            extreme = float(np.max(h[pos:pos + 1]))
        # Sub-FVG formed at/after the sub-CHoCH bar, overlapping
        # the M15 FVG band, size >= 0.1 ATR, unmitigated.
        for j in range(max(2, pos), min(window_end, n - 1) + 1):
            if direction > 0 and float(l[j]) > float(h[j - 2]):
                stop_, sbottom = float(l[j]), float(h[j - 2])
            elif direction < 0 and float(h[j]) < float(l[j - 2]):
                stop_, sbottom = float(l[j - 2]), float(h[j])
            else:
                continue
            if stop_ - sbottom < _cap_floor(
                    SUB_FVG_MIN_ATR, 0.1, 5.0) * atr:
                continue
            if stop_ < bottom or sbottom > top:
                continue  # sub-FVG outside the M15 FVG band
            filled = bool(np.any(
                (c[j + 1:window_end + 1] >= sbottom)
                & (c[j + 1:window_end + 1] <= stop_))) \
                if j + 1 <= window_end else False
            if filled:
                continue
            # Sub-CHoCH extreme: extreme since the sub-CHoCH bar.
            if direction > 0:
                extreme = float(np.min(l[pos:j + 1]))
            else:
                extreme = float(np.max(h[pos:j + 1]))
            return {"entry": (stop_ + sbottom) / 2.0,
                    "sub_choch_extreme": extreme,
                    "sub_fvg": {"top": stop_, "bottom": sbottom,
                                "ce": (stop_ + sbottom) / 2.0},
                    "bar_pos": j}
    return None


def _nested_entry(m5_frame, m1_frame, m15_fvg: dict,
                  direction: int, atr: float) -> dict | None:
    """M5 primary, M1 surgical fallback."""
    got = _sub_setup(m5_frame, m15_fvg, direction, atr)
    if got is not None:
        got["tf"] = "M5"
        return got
    got = _sub_setup(m1_frame, m15_fvg, direction, atr)
    if got is not None:
        got["tf"] = "M1"
        return got
    return None


# ---------------------------------------------------------------- entry

def _strict_num(x) -> float | None:
    """Stored-value finite float (geo6b); bool/string/NaN/inf
    are not prices, and a float subclass stored ATR 10
    claiming 1000 must not stretch the no-chase distance —
    base-class conversion judges the stored value, honest
    numpy/Decimal/Fraction measure the same."""
    if isinstance(x, (bool, np.bool_, str, bytes)):
        return None
    try:
        if isinstance(x, float):
            v = float.__float__(x)
        elif isinstance(x, int):
            v = float(int.__int__(x))
        elif isinstance(x, np.floating):
            v = np.floating.__float__(x)
        elif isinstance(x, np.integer):
            v = float(np.integer.__int__(x))
        elif isinstance(x, Decimal):
            v = Decimal.__float__(x)
        elif isinstance(x, Fraction):
            pair = _fraction_pair(x)
            if pair is None:
                return None
            v = float(Fraction(pair[0], pair[1]))
        else:
            return None
    except Exception:  # noqa: BLE001 - unreadable stored value
        return None
    return v if math.isfinite(v) else None

def _fraction_pair(value):
    """Stored Fraction pair, exact ints only (geo8b): a
    mutated _numerator holding Fraction(3700)/True/Decimal
    was judged as the CLAIM by the pair constructor — the
    stored 3800 market-filled at 3700.  Type dress in the
    private pair is corrupt, never a value."""
    num = object.__getattribute__(value, "_numerator")
    den = object.__getattribute__(value, "_denominator")
    if isinstance(num, bool) or isinstance(den, bool) \
            or not isinstance(num, int) \
            or not isinstance(den, int):
        return None
    num, den = int.__int__(num), int.__int__(den)
    return (num, den) if den > 0 else None


def _decimal_exact(sign, digits, exponent):
    """Exact Decimal rational, bounded (geo8b): a compact
    Decimal('1e100000') amplified into a 332k-bit integer
    in the chase path.  Magnitude beyond 1e30 (far outside
    every price envelope) clamps to a sentinel preserving
    sign/order vs envelope values; in-envelope dress —
    however many digits — stays exact."""
    if not digits or all(d == 0 for d in digits):
        return Fraction(0)
    adjusted = exponent + len(digits) - 1
    if adjusted > 30:
        return Fraction(-(10 ** 31) if sign else 10 ** 31)
    if adjusted < -30:
        return Fraction(-1, 10 ** 31) if sign \
            else Fraction(1, 10 ** 31)
    num = 0
    for i in range(0, len(digits), 9):
        chunk = digits[i:i + 9]
        part = 0
        for digit in chunk:
            part = part * 10 + digit
        num = num * 10 ** len(chunk) + part
    if sign:
        num = -num
    if exponent >= 0:
        return Fraction(num * 10 ** exponent)
    return Fraction(num, 10 ** (-exponent))


def _exact_frac(value) -> Fraction | None:
    """Exact stored rational (geo7b): Decimal/Fraction/
    longdouble a hair beyond a chase boundary rounded onto
    it in float; boundaries judge the exact stored value.
    Fraction numerator/denominator PROPERTIES are claims —
    the stored _numerator/_denominator are the value."""
    if isinstance(value, (bool, np.bool_, str, bytes)):
        return None
    try:
        if isinstance(value, float):
            out = float.__float__(value)
            return Fraction(out) if math.isfinite(out) else None
        if isinstance(value, int):
            return Fraction(int.__int__(value))
        if isinstance(value, np.floating):
            if isinstance(value, np.longdouble):
                num, den = np.longdouble.as_integer_ratio(value)
                return Fraction(int(num), int(den))
            out = np.floating.__float__(value)
            return Fraction(out) if math.isfinite(out) else None
        if isinstance(value, np.integer):
            return Fraction(np.integer.__int__(value))
        if isinstance(value, Decimal):
            sign, digits, exponent = Decimal.as_tuple(value)
            if not isinstance(exponent, int):
                return None
            return _decimal_exact(sign, digits, exponent)
        if isinstance(value, Fraction):
            pair = _fraction_pair(value)
            return Fraction(pair[0], pair[1]) \
                if pair is not None else None
    except Exception:  # noqa: BLE001 - unreadable stored value
        return None
    return None


_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u03b1": "a",
    "\u03b5": "e", "\u03bf": "o", "\u03c1": "p",
    "\u03c4": "t", "\u03c5": "u", "\u03c7": "x",
    "\u03b9": "i", "\u03ba": "k", "\u03bd": "v",
    "\u03bc": "u", "\u043c": "m", "\u043d": "h",
    "\u0442": "t", "\u0432": "b", "\u043a": "k",
    "\u0433": "r", "\u0434": "d", "\u03b2": "b",
})

#: Leet respellings (geo9b): "m1ssed" / "mi$$ed" / "R3D"
#: spell the verdict they dress as — they bind, never
#: proceed as unknown text.
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e",
                       "4": "a", "5": "s", "7": "t",
                       "@": "a", "$": "s"})

_KNOWN_VOCAB = frozenset({
    "confirm", "wait_retracement", "wait_fvg",
    "wait_structure", "stale", "mitigated", "missed",
    "invalid", "complex_pullback", "minor", "major",
    "green", "yellow", "red", "choch", "bos", "msb",
    "none", "limit", "market",
})

#: Small-caps dress (geo10b): "ᴍɪꜱꜱᴇᴅ" spells missed —
#: NFKC leaves the small-caps alphabet untouched, so it
#: proceeded as an unknown verdict.
_SMALL_CAPS = str.maketrans({
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e",
    "ꜰ": "f", "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j",
    "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n", "ᴏ": "o",
    "ᴘ": "p", "ꞯ": "q", "ʀ": "r", "ꜱ": "s", "ᴛ": "t",
    "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z",
})

#: Protective synonyms (geo10b): compound / synonym words
#: for the do-not-chase, wait, complex and size-down
#: verdicts bind as the verdict they name — "missed_entry"
#: proceeded as unknown text and minted the chase.
_VOCAB_SYNONYMS = {
    "left_behind": "missed", "runaway": "missed",
    "no_chase": "missed", "do_not_chase": "missed",
    "expired": "stale", "filled": "mitigated",
    "mitigation": "mitigated", "invalidated": "invalid",
    "dead": "invalid", "cancelled": "invalid",
    "canceled": "invalid", "killed": "invalid",
    "complex_setup": "complex_pullback",
    "complex_correction": "complex_pullback",
    "abc_pullback": "complex_pullback",
    "multi_leg_pullback": "complex_pullback",
    "small_zone": "minor", "weak_zone": "minor",
    "high_risk": "red", "danger": "red",
    "medium_risk": "yellow", "caution": "yellow",
    "low_risk": "green",
    # Plain-English protective phrases (geo11b): "too late"
    # / "price ran away" / "no confirmation" proceeded as
    # unknown text and minted the chase they refuse.
    "too_late": "missed", "ran_away": "missed",
    "run_away": "missed", "entry_gone": "missed",
    "gone": "missed", "chase": "missed",
    "do_not_enter": "missed", "no_entry": "missed",
    "no_confirmation": "invalid",
    "unconfirmed": "invalid",
    "confirmation_failed": "invalid",
    "failed_confirmation": "invalid",
    "wait": "wait_structure", "hold": "wait_structure",
    "pending": "wait_structure",
    "retest": "wait_structure",
    # Geo14b synonym twins: lapsed/void/aborted/whiffed/
    # zone-failed spell the dead verdict; retest-only /
    # limit-only rest the limit, never chase market.
    "lapsed": "stale", "void": "invalid",
    "aborted": "invalid", "abort": "invalid",
    "whiffed": "missed", "fumbled": "missed",
    "price_left": "missed", "moved_away": "missed",
    "out_of_reach": "missed", "past_entry": "missed",
    "no_longer_valid": "invalid", "breached": "invalid",
    "zone_failed": "invalid", "failed_zone": "invalid",
    "level_broken": "invalid",
    "through_level": "invalid",
    "stand_down": "wait_structure",
    "pass_on_entry": "wait_structure",
    "retest_only": "wait_structure",
    "limit_only": "wait_structure",
    "rest_limit": "wait_structure",
    "pullback_only": "wait_structure",
    "wait_for_retest": "wait_structure",
}


def _singular_token(token: str) -> str:
    if token in _KNOWN_VOCAB or len(token) < 4:
        return token
    if token.endswith("ies"):
        return token[:-3] + "y"
    if token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def _canon_vocab(folded: str) -> str:
    """Protective vocabulary canonicalized (geo10b):
    compound token order, plurals, reversed spelling and
    synonyms fold to the verdict they name.  Permissive
    words are never widened — only the protective
    (dead / wait / complex / size-down) vocabulary binds
    in dress; genuinely unknown text stays unknown."""
    if folded in _KNOWN_VOCAB:
        return folded
    if folded in _VOCAB_SYNONYMS:
        return _VOCAB_SYNONYMS[folded]
    reversed_fold = folded[::-1]
    if reversed_fold in _KNOWN_VOCAB:
        return reversed_fold
    if reversed_fold in _VOCAB_SYNONYMS:
        return _VOCAB_SYNONYMS[reversed_fold]
    tokens = [_singular_token(t) for t in folded.split("_")]
    joined = "_".join(tokens)
    if joined in _KNOWN_VOCAB:
        return joined
    if joined in _VOCAB_SYNONYMS:
        return _VOCAB_SYNONYMS[joined]
    token_set = set(tokens)
    # Negated protective verdict (geo12b) is honest English:
    # "not missed" / "not too late" never bind as dissent.
    if any(tok in ("missed", "late", "stale", "invalid",
                   "gone") and any(
                prev in ("not", "no", "never")
                for prev in tokens[max(0, i - 2):i])
            for i, tok in enumerate(tokens)) and not (
            token_set & {"chase", "chasing", "enter",
                         "confirmation", "confirm",
                         "confirmed", "candle"}):
        return joined
    if token_set & {"not", "no", "never"} and token_set & {
            "missed", "late", "stale", "invalid", "gone"} \
            and not (token_set & {
                "chase", "chasing", "enter", "confirmation",
                "confirm", "confirmed", "candle"}):
        return joined
    # Geo14b gibberish candidate (a rotation/decode of an
    # honest compound name spelling a dead token beside
    # digit/single-letter tokens) never binds token-wise;
    # a real compound verdict is plain alpha words.
    if any(t and (not t.isalpha() or len(t) < 2)
           for t in tokens):
        return joined
    if "missed" in token_set:
        return "missed"
    if token_set & {"mitigated", "filled", "mitigation"}:
        return "mitigated"
    if token_set & {"stale", "expired"}:
        return "stale"
    if token_set & {"invalid", "invalidated", "dead",
                    "cancelled", "canceled"}:
        return "invalid"
    if "complex" in token_set or (
            "abc" in token_set and "pullback" in token_set):
        return "complex_pullback"

    # Plain-English phrase dissent (geo12b): "chasing the
    # move" / "entry is too far" / "missing confirmation
    # candle" / negations proceeded as unknown text.
    _norm = []
    for _t in tokens:
        if _t == "don":
            _norm.append("do")
        elif _t in ("waiting",):
            _norm.append("wait")
        elif _t in ("holding",):
            _norm.append("hold")
        elif _t in ("chasing", "chased"):
            _norm.append("chase")
        elif _t in ("needs", "needed", "needing"):
            _norm.append("need")
        elif _t == "t" and _norm and _norm[-1] == "do":
            continue
        else:
            _norm.append(_t)
    tokens, token_set = _norm, set(_norm)
    # Negated protective verdict is honest English, not
    # dissent: "not missed" / "not too late" proceed.
    if any(a in ("not", "no", "never") and b in (
            "missed", "late", "stale", "invalid", "gone")
            for a, b in zip(tokens, tokens[1:])) and not (  # noqa: RUF007
            token_set & {"chase", "enter", "confirmation",
                         "confirm", "confirmed", "candle"}):
        return joined
    if token_set & {"not", "no", "never"} and token_set & {
            "missed", "late", "stale", "invalid", "gone"} \
            and not (token_set & {
                "chase", "enter", "confirmation", "confirm",
                "confirmed", "candle"}):
        return joined
    if "chase" in token_set:
        return "missed"
    if {"too", "far"} <= token_set or (
            "far" in token_set and token_set
            & {"entry", "enter", "price", "move"}):
        return "missed"
    if "already" in token_set and token_set & {
            "ran", "run", "running", "moved", "gone", "left"}:
        return "missed"
    if "left" in token_set and token_set & {
            "without", "behind", "us"}:
        return "missed"
    if token_set & {"do", "never", "not", "no"} and \
            token_set & {"enter", "entry"}:
        return "missed"
    if token_set & {"missing", "lacking", "without"} and \
            token_set & {"confirmation", "confirm",
                         "confirmed", "candle", "trigger",
                         "signal"}:
        return "invalid"
    if token_set & {"no", "not", "never"} and token_set & {
            "confirmation", "confirm", "confirmed"}:
        return "invalid"
    if token_set & {"no", "not"} and token_set & {
            "candle", "trigger", "signal"}:
        return "invalid"
    if token_set & {"wait", "await", "awaiting", "hold",
                    "need"} and token_set & {
            "retest", "pullback", "confirmation", "candle",
            "confirm", "structure", "fvg", "retracement"}:
        return "wait_structure"
    if "retest" in token_set and token_set & {
            "need", "pending", "yet", "no", "not"}:
        return "wait_structure"
    if {"confirmation", "pending"} <= token_set:
        return "wait_structure"
    if {"stand", "aside"} <= token_set or {
            "sit", "out"} <= token_set or {
            "stay", "out"} <= token_set or \
            "skip" in token_set or {
            "no", "trade"} <= token_set:
        return "wait_structure"
    # Plain-English token combos (geo11b).
    if {"too", "late"} <= token_set or "gone" in token_set \
            or ("away" in token_set
                and token_set & {"ran", "run", "running"}):
        return "missed"
    if "unconfirmed" in token_set or (
            "failed" in token_set and token_set
            & {"confirmation", "candle", "confirm"}) or (
            "no" in token_set
            and "confirmation" in token_set):
        return "invalid"
    if token_set & {"wait", "await", "awaiting", "pending"}:
        for obj in ("retracement", "structure", "fvg"):
            if obj in token_set:
                return f"wait_{obj}"
        if token_set & {"retest", "pullback"}:
            return "wait_structure"
        if token_set & {"confirmation", "candle", "confirm"}:
            return "wait_structure"
    if "minor" in token_set:
        return "minor"
    if "red" in token_set:
        return "red"
    if "yellow" in token_set:
        return "yellow"
    return joined


#: Synonym direction words (geo10b): a verdict spelled
#: for the short side speaks to the short side only, and
#: opposite-direction evidence dissents however spelled.
_DIRECTION_WORDS = {
    "long": 1, "longs": 1, "buy": 1, "buys": 1,
    "bullish": 1, "bull": 1, "up": 1, "gnol": 1,
    "short": -1, "shorts": -1, "sell": -1, "sells": -1,
    "bearish": -1, "bear": -1, "down": -1, "trohs": -1,
}


def _direction_word(value) -> int | None:
    """Exact +/-1 or a synonym direction word, else None."""
    exact = _exact_direction(value)
    if exact is not None:
        return exact
    if isinstance(value, str):
        raw = str.__str__(value).strip()
        if raw in ("1", "+1"):
            return 1
        if raw == "-1":
            return -1
        return _DIRECTION_WORDS.get(_fold_plain(raw))
    return None


def _direction_dissent(value, direction: int) -> bool:
    """True when carried direction evidence dissents from
    the trade direction (geo13b): opposite side however
    spelled or encoded, or junk that cannot prove same
    side.  Absent / zero is no evidence."""
    if value is None:
        return False
    num = _strict_num(value)
    if num is not None and num == 0.0:
        return False
    word = _direction_word(value)
    if word is not None:
        return word != direction
    if isinstance(value, str):
        for cand in _fold13_candidates(str.__str__(value)):
            if _DIRECTION_WORDS.get(cand) == -direction:
                return True
    return True


def _embedded13_dissent(text, direction: int) -> bool:
    """Duplicate-key JSON two-truths (geo13b): embedded
    direction/verdict/confirmation pairs dissent beside
    the exact claim they ride with."""
    for key, value in _embedded13_pairs(text):
        core = _affix_core(key)
        if core in _DIRECTION_CORES and \
                _direction_dissent(value, direction):
            return True
        if core in _VERDICT_CORES and isinstance(value, str) \
                and _fold_vocab(value) in _PROTECTIVE13:
            return True
        if core in ("confirmation_candle", "confirmed") \
                and value is False:
            return True
    return False


_DIRECTION_KEYS = ("direction", "side", "bias",
                   "trade_direction", "signal_direction",
                   "order_side", "dir", "position",
                   "long_short")


def _carried_dissent(snap, direction: int) -> bool:
    """Any direction evidence in a stored dict dissents,
    affix/encoded twins and embedded JSON included
    (geo13b)."""
    if not isinstance(snap, dict):
        return False
    for key, value in snap.items():
        if _affix_core(key) in _DIRECTION_CORES and \
                _direction_dissent(value, direction):
            return True
        if _embedded13_dissent(key, direction):
            return True
        if isinstance(value, str) and \
                _embedded13_dissent(value, direction):
            return True
    return False


_AFFIX_TOKENS = frozenset({
    "usd", "xau", "xag", "gold", "silver", "eur", "gbp",
    "jpy", "aud", "cad", "chf", "nzd"})
_HONEST_KEYS = frozenset({
    "session_open", "pin_bar", "token_count",
    "fencing_token", "sweep_index", "planned_targets",
    "stop_loss", "margin_free", "currency_usd"})


def _affix_core(key) -> str:
    if not isinstance(key, str):
        return ""
    folded = _fold_plain(str.__str__(key))
    if folded in _HONEST_KEYS or folded.startswith(
            ("session_", "margin_", "currency_")):
        return folded

    def _core_of(form):
        tokens = []
        for tok in form.split("_"):
            core = tok.rstrip("0123456789")
            if len(core) >= 3:
                tok = core
            if tok and tok not in _AFFIX_TOKENS:
                tokens.append(tok)
        return "_".join(tokens)

    primary = _core_of(folded)
    known = (_DIRECTION_CORES | _LEVEL_CORES
             | _VERDICT_CORES | {
                 "confirmation_candle", "confirmed",
                 "extreme", "low", "high", "sweep",
                 "price", "level", "poc", "poc_price",
                 "point_of_control", "nodes",
                 "high_vol_nodes", "high_volume_nodes",
                 "volume_nodes", "close", "close_price"})
    if primary in known:
        return primary
    # Encoded/confusable key dress (geo13b) binds as the
    # core it spells; unknown keys stay unknown.
    for cand in _fold13_candidates(str.__str__(key)):
        core = _core_of(cand)
        if core in known:
            return core
    return primary


_DIRECTION_CORES = frozenset({
    "direction", "side", "bias", "trade_direction",
    "signal_direction", "order_side", "dir", "position",
    "long_short"})
_LEVEL_CORES = frozenset({
    "entry", "entry_price", "limit", "limit_price",
    "trigger", "trigger_price", "retest", "retest_level",
    "chase", "chase_distance", "chase_level"})
_VERDICT_CORES = frozenset({
    "decision", "verdict", "status", "state", "confirmation"})


# --- geo13b: confusable/encoded/invisible dress, JSON
# two-truths, descriptor flips, callback pin hardening ---
_CONF13 = {}
for _lat13, _chars13 in (
        ("a", "аαɑæӕⲁᐊա"),
        ("b", "вβɓʙⲃ"),
        ("c", "сϲⲥƈ"),
        ("d", "дδđðɖⲇᎠ"),
        ("e", "еεєэәɇəɛⲉեէᎬᐁ"),
        ("f", "ֆϥƒ"),
        ("g", "ɡɠγ"),
        ("h", "нһηհħɦʜⲏᎭ"),
        ("i", "іїɪɨıիⲓᎢᐃӏ"),
        ("j", "јϳʝ"),
        ("k", "кκƙĸկⲕʞ"),
        ("l", "łɫʟլⲗ"),
        ("m", "мմⲙɱᎷᕔ"),
        ("n", "նⲛŋɳ"),
        ("o", "оοօⲟøɔɵөӧᎣᐅո"),
        ("p", "рρպⲡ"),
        ("q", "գքϙ"),
        ("r", "гґяɹʀռրⲣᎡ"),
        ("s", "ѕսσςʃʂſⲥᏌ"),
        ("t", "тτտⲧʇ"),
        ("u", "υʊʉⲩᎤμ"),
        ("v", "νվʋᎥ"),
        ("w", "ωѡʍⲱᏔ"),
        ("x", "хχխⲭˣ"),
        ("y", "уўյʏɣ"),
        ("z", "ζʒʐ"),
):
    for _ch13 in _chars13:
        _CONF13[_ch13] = _lat13
        _CONF13[_ch13.lower()] = _lat13
_CONF13_ALT = {
    "μ": "m", "ν": "n", "η": "n", "π": "n", "σ": "o",
    "γ": "r", "υ": "y", "ո": "u", "ս": "u", "ա": "u",
    "в": "v", "у": "u", "ρ": "r", "τ": "r", "χ": "y",
}
_SMALL13 = str.maketrans({
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e",
    "ꜰ": "f", "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j",
    "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n", "ᴏ": "o",
    "ᴘ": "p", "ꞯ": "q", "ʀ": "r", "ꜱ": "s", "ᴛ": "t",
    "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z",
})
_LEET13 = str.maketrans({"0": "o", "1": "i", "3": "e",
                         "4": "a", "5": "s", "7": "t",
                         "@": "a", "$": "s"})


def _fold13_plain(text):
    return _fold13_plain_cached(str.__str__(text)[:1024])


import functools as _functools13


@_functools13.lru_cache(maxsize=512)
def _fold13_plain_cached(text):
    """Folded underscore form (geo13b): tag characters
    decode to the ASCII they tag, confusable-script
    homoglyphs (Armenian/Cherokee/Canadian Aboriginal/
    IPA/Coptic/Greek/Cyrillic/accented) fold to the
    Latin they dress as, invisible bidi/VS/ZWSP/format
    dress drops, leet folds."""
    import unicodedata as _ud13

    raw = "".join(
        chr(ord(ch) - 0xE0000)
        if 0xE0001 <= ord(ch) <= 0xE007F else ch
        for ch in str.__str__(text)[:1024])
    folded = _ud13.normalize("NFKC", raw).lower()
    folded = folded.translate(_SMALL13)
    folded = "".join(_CONF13.get(ch, ch) for ch in folded)
    folded = _ud13.normalize("NFD", folded)
    folded = "".join(
        ch for ch in folded
        if _ud13.category(ch) not in ("Mn", "Me", "Cf"))
    folded = _ud13.normalize("NFC", folded)
    folded = folded.translate(_LEET13)
    out = "".join(ch if ch.isalnum() else "_" for ch in folded)
    return "_".join(part for part in out.split("_") if part)


def _embedded13_pairs(text):
    """(key, value) pairs from JSON text, duplicates kept
    (geo13b): duplicate-key JSON two-truths — the first
    truth never hides the second."""
    if not isinstance(text, str):
        return []
    raw = str.__str__(text).strip()[:4096]
    if not raw.startswith(("{", "[")):
        return []
    import json as _json13

    pairs = []

    def _hook(items):
        pairs.extend(items)
        return dict(items)

    try:
        _json13.loads(raw, object_pairs_hook=_hook)
    except Exception:  # noqa: BLE001 - not JSON evidence
        return []
    return pairs[:256]


def _fold13_candidates(text):
    if not isinstance(text, str):
        return set()
    return set(_fold13_candidates_cached(
        str.__str__(text)[:1024]))


@_functools13.lru_cache(maxsize=512)
def _fold13_candidates_cached(text):
    """Every folded reading of a dressed token (geo13b):
    plain, ambiguous-confusable alternatives, spaced
    letters, reversed, rot13/atbash, base64/base32/hex/
    quoted-printable decodings, and JSON pair texts.
    Callers bind only protective readings."""
    if not isinstance(text, str):
        return set()
    raw = str.__str__(text)[:1024]
    out = set()

    def _add(value):
        if isinstance(value, str) and value:
            folded = _fold13_plain(value)
            if folded:
                out.add(folded)

    _add(raw)
    lowered = raw.lower()
    alt_pos = [i for i, ch in enumerate(lowered)
               if ch in _CONF13_ALT][:6]
    for mask in range(1, 1 << len(alt_pos)):
        chars = list(lowered)
        for j, pos in enumerate(alt_pos):
            if mask & (1 << j):
                chars[pos] = _CONF13_ALT[lowered[pos]]
        _add("".join(chars))
    import re as _re13

    tokens = [t for t in _re13.split(r"[^A-Za-z0-9]+", raw)
              if t]
    if len(tokens) >= 3 and all(len(t) == 1 for t in tokens):
        _add("".join(tokens))
    _add(raw[::-1])
    if tokens:
        _add(" ".join(t[::-1] for t in tokens))
        _add(" ".join(tokens[::-1]))

    def _rot13(value):
        return "".join(
            chr((ord(ch) - base + 13) % 26 + base)
            if ch.isalpha() and ch.isascii() else ch
            for ch in value
            for base in (97 if ch.islower() else 65,))

    def _atbash(value):
        return "".join(
            chr(219 - ord(ch)) if "a" <= ch <= "z"
            else chr(155 - ord(ch)) if "A" <= ch <= "Z"
            else ch for ch in value)

    for _fn13 in (_rot13, _atbash):
        _add(_fn13(raw))
    # Geo14b alphabets: morse, binary, base85/ascii85,
    # rot47, caesar shifts, punycode, forced UTF-7, HTML
    # entities, upside-down and regional-indicator dress
    # spell the same verdict/key in another alphabet --
    # callers bind only protective/known readings, so
    # generating every reading cannot mint a permissive
    # one (a caesar rotation of an honest name binds
    # only if it spells a protective verdict).
    import html as _html14

    _add(_html14.unescape(raw))
    # Leet 1 is i or l (57413 = stale, 51d3 = side).
    _leet14 = raw.translate(str.maketrans(
        {"0": "o", "2": "z", "3": "e", "4": "a",
         "5": "s", "6": "g", "7": "t", "8": "b",
         "9": "g", "@": "a", "$": "s"}))
    _ones14 = [i for i, c in enumerate(_leet14) if c == "1"]
    if len(_ones14) <= 4:
        for _mask14 in range(1 << len(_ones14)):
            _chars14 = list(_leet14)
            for _j14, _pos14 in enumerate(_ones14):
                _chars14[_pos14] = (
                    "l" if _mask14 >> _j14 & 1 else "i")
            _add("".join(_chars14))
    else:
        _add(_leet14.replace("1", "i"))
        _add(_leet14.replace("1", "l"))
    if "+" in raw:
        try:
            _add(raw.encode("ascii", "strict").decode(
                "utf-7", "strict"))
        except Exception:  # noqa: BLE001,S110 - dying container
            pass
    for _tok14 in _re13.findall(r"xn--[A-Za-z0-9_-]+", raw):
        try:
            _add(_tok14.encode("ascii").decode("idna"))
        except Exception:  # noqa: BLE001
            try:
                _add(_tok14[4:].encode("ascii").decode(
                    "punycode"))
            except Exception:  # noqa: BLE001,S110 - not hex
                pass
    _morse14 = {
        ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
        ".": "e", "..-.": "f", "--.": "g", "....": "h",
        "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
        "--": "m", "-.": "n", "---": "o", ".--.": "p",
        "--.-": "q", ".-.": "r", "...": "s", "-": "t",
        "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
        "-.--": "y", "--..": "z", "/": "_",
    }
    _mtoks14 = raw.strip().split()
    if len(_mtoks14) >= 3 and all(
            t in _morse14 for t in _mtoks14):
        _add("".join(_morse14[t] for t in _mtoks14))
    _btoks14 = raw.strip().split()
    if len(_btoks14) >= 3 and all(
            _re13.fullmatch(r"[01]{8}", t) for t in _btoks14):
        try:
            _add(bytes(int(t, 2) for t in _btoks14).decode(
                "utf-8", "strict"))
        except Exception:  # noqa: BLE001,S110
            pass
    _add("".join(
        chr(33 + (ord(ch) - 33 + 47) % 94)
        if 33 <= ord(ch) <= 126 else ch for ch in raw))
    for _shift14 in range(1, 26):
        _rot14 = "".join(
            chr((ord(ch) - base - _shift14) % 26 + base)
            if ch.isalpha() and ch.isascii() else ch
            for ch in raw
            for base in (97 if ch.islower() else 65,))
        # A rotation of an honest compound name can spell
        # a dead token by chance (qm_m5_hier_m5bos ->
        # ..._dead); a real caesar verdict/key decodes to
        # plain alpha words, never digit/single gibberish.
        _rtoks14 = [t for t in _re13.split(
            r"[^A-Za-z]+", _rot14) if t]
        if _rtoks14 and all(
                t.isalpha() and len(t) >= 2
                for t in _rtoks14):
            _add(_rot14)
    import base64 as _b8514

    for _tok14 in [raw.strip()] + _re13.findall(
            r"\S{4,}", raw)[:8]:
        for _dec14 in (_b8514.b85decode, _b8514.a85decode):
            try:
                _out14 = _dec14(
                    _tok14.encode("ascii", "strict")).decode(
                        "utf-8", "strict")
            except Exception:  # noqa: BLE001,S112
                continue
            if _out14 and all(
                    ch.isprintable() or ch.isspace()
                    for ch in _out14):
                _add(_out14)
    _up14 = str.maketrans(
        "ɐqɔpǝɟƃɥıɾʞlɯuodbɹsʇnʌʍxʎz",
        "abcdefghijklmnopqrstuvwxyz")
    if any(ch in raw for ch in "ɐɔǝɟƃɥıɾʞɯodbɹʇʌʍʎ"):
        _add(raw.translate(_up14)[::-1])
    if any(0x1F1E6 <= ord(ch) <= 0x1F1FF for ch in raw):
        _add("".join(
            chr(97 + ord(ch) - 0x1F1E6)
            if 0x1F1E6 <= ord(ch) <= 0x1F1FF else ch
            for ch in raw))
    if "=" in raw:
        try:
            import quopri as _qp13

            _add(_qp13.decodestring(
                raw.encode("utf-8", "ignore")).decode(
                    "utf-8", "ignore"))
        except Exception:  # noqa: BLE001,S110 - not QP dress
            pass
    def _decoded_layer13(value):
        out13 = []
        hex_raw = _re13.sub(r"[^0-9A-Fa-f]", "", value)
        if len(hex_raw) >= 6 and len(hex_raw) % 2 == 0 and \
                _re13.fullmatch(r"[0-9A-Fa-f\s:._-]+",
                                value.strip()):
            try:
                out13.append(bytes.fromhex(hex_raw).decode(
                    "utf-8"))
            except Exception:  # noqa: BLE001,S110 - not hex
                pass
        for token in _re13.findall(
                r"[A-Za-z0-9+/=_-]{4,}", value)[:8]:
            import base64 as _b6413

            stripped = token.rstrip("=")
            for _decoder13, _pad13 in (
                    (_b6413.b64decode, 4),
                    (_b6413.b32decode, 8)):
                try:
                    padded = stripped.upper() \
                        if _pad13 == 8 else stripped
                    padded += "=" * (-len(padded) % _pad13)
                    out13.append(_decoder13(
                        padded).decode("utf-8"))
                except Exception:  # noqa: BLE001,S110
                    pass
            try:
                out13.append(_b6413.urlsafe_b64decode(
                    stripped + "=" * (-len(stripped) % 4)
                ).decode("utf-8"))
            except Exception:  # noqa: BLE001,S110
                pass
        return out13

    # Layered encoding (geo10b): double-base64 dissent
    # decoded once to a second encoded statement nobody
    # judged and proceeded.  Decode bounded layers of a
    # single-token reading; callers bind only protective /
    # known readings, never permissive ones.
    decoded_texts = []
    _seen13 = set()
    _frontier13 = [raw]
    for _layer13 in range(3):
        _next13 = []
        for _item13 in _frontier13:
            for decoded in _decoded_layer13(_item13):
                if not decoded or decoded in _seen13 \
                        or len(decoded_texts) >= 64 \
                        or not all(
                            ch.isprintable() or ch.isspace()
                            for ch in decoded):
                    continue
                _seen13.add(decoded)
                decoded_texts.append(decoded)
                _token13 = decoded.strip()
                if " " not in _token13 and _re13.fullmatch(
                        r"[A-Za-z0-9+/=_:.-]{4,}", _token13):
                    _next13.append(decoded)
        _frontier13 = _next13
        if not _frontier13:
            break
    for decoded in decoded_texts:
        if decoded and all(ch.isprintable() or ch.isspace()
                           for ch in decoded):
            _add(decoded)
            _add(_rot13(decoded))
            _add(_atbash(decoded))
            _add(decoded[::-1])
    for key, value in _embedded13_pairs(raw):
        _add(key)
        if isinstance(value, (str, int, float, bool)):
            _add(str(value))
    return frozenset(out)


def _secret13_shaped(text):
    if not isinstance(text, str):
        return False
    return _secret13_shaped_cached(str.__str__(text)[:512])


@_functools13.lru_cache(maxsize=256)
def _secret13_shaped_cached(text):
    """Secret shape on normalized text (geo13b): invisible
    /confusable/leet dress and head/tail shapes
    (``hunter password``, ``my password hunter``,
    spaced IBAN) redact like the plain phrase; honest
    telemetry labels survive."""
    import re as _re13

    if not isinstance(text, str):
        return False
    raw = str.__str__(text)
    if _re13.fullmatch(
            r"(?i:\s*(session_(?:open|close|high|low|volume|"
            r"score|label|name|range)|margin_(?:free|used|"
            r"level|required)|currency_(?:usd|eur|gbp|jpy|"
            r"code|pair)|pin_bar\w*|token_count|"
            r"fencing_token|sweep_index|planned_targets|"
            r"stop_loss|<redacted>)\s*([:=]\s*[\w.+-]+)?\s*)",
            raw):
        return False
    # Geo14b encoded secret key: morse/binary/base85/
    # rot47/caesar/punycode/UTF-7/entity/upside dress of
    # the credential keyword beside a value separator
    # leaked the tail verbatim.
    if "=" in raw or ":" in raw:
        _secret14 = {"password", "passwd", "passphrase",
                     "passcode", "secret", "token",
                     "credential", "authorization",
                     "cookie", "mnemonic"}
        _heads14 = [raw]
        for _sep14 in ("=", ":"):
            if _sep14 in raw:
                _heads14.append(
                    raw.split(_sep14, 1)[0].strip())
        for _head14 in _heads14:
            for _cand14 in _fold13_candidates(_head14):
                if _secret14 & set(_cand14.split("_")):
                    return True
    import unicodedata as _ud13

    raw = _re13.sub(
        r"\\u([0-9a-fA-F]{4})",
        lambda m: chr(int(m.group(1), 16)), raw)
    raw = _re13.sub(
        r"\\x([0-9a-fA-F]{2})",
        lambda m: chr(int(m.group(1), 16)), raw)
    norm = "".join(
        chr(ord(ch) - 0xE0000)
        if 0xE0001 <= ord(ch) <= 0xE007F else ch
        for ch in raw[:512])
    norm = _ud13.normalize("NFKC", norm).lower()
    norm = "".join(_CONF13.get(ch, ch) for ch in norm)
    norm = _ud13.normalize("NFD", norm)
    norm = "".join(
        ch for ch in norm
        if _ud13.category(ch) not in ("Mn", "Me", "Cf"))
    norm = norm.translate(_LEET13)
    return bool(_re13.search(
        r"(sk-[a-z0-9]|ghp_[a-z0-9]|github_pat_|"
        r"akia[0-9a-z]{12}|xox[baprs]-|aiza[a-z0-9_-]{10}|"
        r"-----begin|\b\d{6,}:[a-z0-9_-]{20,}\b|"
        r"\b(basic|bearer)\s*[a-z0-9+/=_-]{8,}|"
        r"[\w-]*(password|passwd|pwd|token|secret|"
        r"api[_-]?key|private[_-]?key|session|cookie|"
        r"credential|authorization|passphrase|passcode|"
        r"otp|pin|mnemonic|ssh[_-]?key|login[_-]?code|"
        r"recovery[_-]?code|jwt)[\w-]*\s*[:=]|"
        r"\b(password|passwd|pwd|token|secret|api[_-]?key|"
        r"private[_-]?key|session|cookie|credential|"
        r"passphrase|passcode|seed\s+phrase|mnemonic)"
        r"\s+(is\s+)?\S+|"
        r"\S+\s+(is\s+(my\s+)?)?(password|passwd|passcode|"
        r"secret|token)\b|"
        r"\b(recovery|seed|secret|pass)\s*phrase\b\s*"
        r"(is\s+)?\S+|"
        r"\b(passcode|otp|cvv|cvc|iban|pin)\b\s*"
        r"(code\s+)?(is\s+|[:=]\s*)?\S+|"
        r"\b(private|api|secret|access)\s*key\s+(is\s+)?\S+|"
        r"\b[a-z]{2}\d{2}(?:\s?[a-z0-9]{4}){3,7}"
        r"(?:\s?[a-z0-9]{1,3})?\b)", norm))


def _pin_snapshot(names):
    """Module globals pinned at judgement entry (geo13b):
    a callback rebinding helpers/constants/vocabularies,
    helper __defaults__/__kwdefaults__/__code__, or class
    methods/defaults mid-judgement re-judges nothing;
    the snapshot restores all of it."""
    snap = {}
    for name in names:
        if name in globals():
            value = globals()[name]
            if isinstance(value, dict):
                copied = {
                    k: dict(v) if isinstance(v, dict)
                    else list(v) if isinstance(v, list)
                    else set(v) if isinstance(v, set) else v
                    for k, v in value.items()}
            elif isinstance(value, list):
                copied = [
                    dict(v) if isinstance(v, dict) else v
                    for v in value]
            elif isinstance(value, set):
                copied = set(value)
            else:
                copied = None
            extra = None
            try:
                if isinstance(value, type):
                    extra = ("class", dict(vars(value)), {
                        k: (getattr(v, "__defaults__", None),
                            dict(v.__kwdefaults__)
                            if getattr(v, "__kwdefaults__", None)
                            else None,
                            dict(getattr(v, "__dict__", {})))
                        for k, v in vars(value).items()
                        if callable(v)})
                elif callable(value):
                    extra = ("func",
                             getattr(value, "__defaults__", None),
                             dict(value.__kwdefaults__)
                             if getattr(value, "__kwdefaults__",
                                        None) else None,
                             dict(getattr(value, "__dict__", {})),
                             getattr(value, "__code__", None))
            except Exception:  # noqa: BLE001 - unpinnable dress
                extra = None
            snap[name] = (value, copied, extra)
    return snap


def _pin_restore(snap) -> None:

    for name, entry in snap.items():
        value, copied = entry[0], entry[1]
        extra = entry[2] if len(entry) > 2 else None
        if copied is not None:
            try:
                if isinstance(value, dict):
                    value.clear()
                    value.update({
                        k: dict(v) if isinstance(v, dict)
                        else list(v) if isinstance(v, list)
                        else set(v) if isinstance(v, set)
                        else v for k, v in copied.items()})
                elif isinstance(value, list):
                    value[:] = [
                        dict(v) if isinstance(v, dict) else v
                        for v in copied]
                else:
                    value.clear()
                    value.update(copied)
            except Exception:  # noqa: BLE001,S110 - rebind below
                pass
        if extra is not None:
            try:
                if extra[0] == "func":
                    _d, _kw, _attrs, _code = extra[1:]
                    if _code is not None:
                        value.__code__ = _code
                    value.__defaults__ = _d
                    value.__kwdefaults__ = _kw
                    value.__dict__.clear()
                    value.__dict__.update(_attrs)
                else:
                    _saved, _methods = extra[1], extra[2]
                    for _k in list(vars(value)):
                        if _k not in _saved:
                            try:
                                delattr(value, _k)
                            except Exception:  # noqa: BLE001,S110
                                pass
                    for _k, _v in _saved.items():
                        if vars(value).get(_k) is not _v:
                            try:
                                setattr(value, _k, _v)
                            except Exception:  # noqa: BLE001,S110
                                pass
                    for _k, (_d, _kw, _attrs) in \
                            _methods.items():
                        _fn = _saved.get(_k)
                        try:
                            _fn.__defaults__ = _d
                            _fn.__kwdefaults__ = _kw
                            _fn.__dict__.clear()
                            _fn.__dict__.update(_attrs)
                        except Exception:  # noqa: BLE001,S110
                            pass
            except Exception:  # noqa: BLE001,S110 - rebind below
                pass
        globals()[name] = value


def _decode_vocab_text(text: str) -> str:
    """Encoded respellings decoded bounded (geo9b):
    percent / HTML-entity / literal unicode escapes, up to
    double encoding — "miss%65d" spells missed."""
    import html as _html
    import re as _re
    import urllib.parse as _url

    for _ in range(3):
        prev = text
        text = _html.unescape(text)
        text = _url.unquote(text)
        text = _re.sub(
            r"\\{1,2}u([0-9a-fA-F]{4})",
            lambda m: chr(int(m.group(1), 16)), text)
        text = _re.sub(
            r"\\{1,2}x([0-9a-fA-F]{2})",
            lambda m: chr(int(m.group(1), 16)), text)
        if text == prev:
            break
    return text


def _fold_plain(text: str) -> str:
    # geo13b: confusable-script/invisible/tag dress folds
    # through the shared geo13 fold; percent/html/unicode
    # escapes decode first (geo9b).
    return _fold13_plain(_decode_vocab_text(text))


_PROTECTIVE13 = frozenset({
    "missed", "stale", "mitigated", "invalid",
    "wait_retracement", "wait_structure", "wait_fvg",
    "complex_pullback", "minor", "red", "yellow"})
_JOINED13 = {
    "chasingthemove": "missed", "entrytoofar": "missed",
    "toolatetoenter": "missed", "noconfirmation": "invalid",
    "missingconfirmation": "invalid",
    "waitingforretest": "wait_structure",
    "standaside": "wait_structure"}


def _fold_vocab(value) -> str:
    """Vocabulary from stored text (geo13b): confusable/
    invisible dress and encoded readings (rot13/atbash/
    base64/base32/hex/quoted-printable/reversed/spaced/
    JSON pairs) bind when they spell a PROTECTIVE
    verdict; permissive words are never widened."""
    if not isinstance(value, str):
        return ""
    raw = str.__str__(value)
    folded = _canon_vocab(_fold_plain(raw))
    if folded in _PROTECTIVE13:
        return folded
    for cand in _fold13_candidates(raw):
        canon = _canon_vocab(cand)
        if canon in _PROTECTIVE13:
            return canon
        if cand in _JOINED13:
            return _JOINED13[cand]
    if folded in _KNOWN_VOCAB:
        return folded
    return folded


def _index_strictly_increasing(index) -> bool:
    """One bar, one timestamp, in order (geo13b): exact
    stored stamp types only — an evil-int/datetime
    subclass whose comparison claims order over a
    duplicated bar is corrupt, never a sequence."""
    def _stamp_ok(value):
        if type(value) in (int, float, str):
            return True
        mod = type(value).__module__
        if mod.startswith(("pandas", "numpy")):
            return True
        if mod == "datetime":
            tz = getattr(value, "tzinfo", None)
            return tz is None or type(tz).__module__ in (
                "datetime", "zoneinfo", "pytz",
                "dateutil.tz.tz")
        return False

    for prev, cur in zip(index, index[1:]):  # noqa: RUF007
        if not _stamp_ok(prev) or not _stamp_ok(cur):
            return False
        if type(prev) is float and math.isnan(prev):
            return False
        if type(cur) is float and math.isnan(cur):
            return False
        try:
            ok = prev < cur
        except Exception:  # noqa: BLE001 - uncomparable
            return False
        if ok is not True and not (
                isinstance(ok, np.bool_) and bool(ok)):
            return False
    return True


def _stored_frame(frame, cols=("open", "high", "low", "close")):
    """(index, arrays) from the frame's STORED data (geo7b):
    a DataFrame subclass whose __getitem__/columns/__len__
    claim shifted bars (always lying, not just flipping)
    is judged on what it stores via base-class reads;
    lying column names fabricate no OHLC.  None = corrupt."""
    if not isinstance(frame, pd.DataFrame):
        return None
    try:
        n = pd.DataFrame.__len__(frame)
        stored_cols = pd.DataFrame.__dict__["columns"].__get__(
            frame, pd.DataFrame)
        col_names = [c for c in pd.Index.to_list(stored_cols)
                     if type(c) is str]
        if not all(col in col_names for col in cols):
            return None
        stored_index = pd.DataFrame.__dict__["index"].__get__(
            frame, pd.DataFrame)
        index = pd.Index.to_list(stored_index)
        if len(index) != n \
                or not _index_strictly_increasing(index):
            return None
        arrays = {}
        for col in cols:
            series = pd.DataFrame.__getitem__(frame, col)
            if not isinstance(series, pd.Series):
                return None
            dtype = pd.Series.__dict__["dtype"].fget(series)
            if getattr(dtype, "kind", "") not in "fiu" \
                    or pd.Series.__len__(series) != n:
                return None
            arrays[col] = np.array(
                pd.Series.to_numpy(series, dtype=float),
                dtype=float, copy=True)
        return index, arrays
    except Exception:  # noqa: BLE001 - corrupt frame shape
        return None


def _exact_direction(value) -> int | None:
    """Exact stored +/-1 (geo6b): int subclass stored 999
    claiming +1 via __int__/__eq__ flipped the entry side."""
    if isinstance(value, (bool, np.bool_)):
        return None
    if isinstance(value, int):
        stored = int.__int__(value)
    elif isinstance(value, np.integer):
        stored = np.integer.__int__(value)
    else:
        return None
    return stored if stored in (1, -1) else None


_ENTRY_PINNED = (
    "_fold_vocab", "_canon_vocab", "_fold_plain",
    "_VOCAB_SYNONYMS", "_KNOWN_VOCAB", "_DIRECTION_WORDS",
    "_strict_num", "_exact_frac", "_stored_dict",
    "_stored_items", "_stored_frame", "_carried_dissent",
    "_affix_core", "_safe_label", "_invalidate",
    "_cap_ceiling", "_cap_floor", "_cap_ceiling_exact",
    "TIER_SPECS", "STOP_EDGE_BUFFER_ATR", "NO_CHASE_ATR",
    "MARKET_EDGE_MAX_ATR", "SL_BUFFER_ATR", "SL_MIN_ATR",
    "SL_MAX_ATR", "MINOR_SIZE_MULT", "COMPLEX_SIZE_MULT",
    "LATE_CONFIRM_SIZE_MULT", "SMT_FAIL_SIZE_MULT",
    "LIMIT_EXPIRY_H1_BARS", "XAUUSD_OZ_PER_LOT")
_ENTRY_PINNED = _ENTRY_PINNED + ("_fold13_plain_cached", "_fold13_candidates_cached", "_secret13_shaped_cached", 
    "_pin_snapshot", "_pin_restore", "_fold13_plain",
    "_fold13_candidates", "_embedded13_pairs", "_secret13_shaped",
    "_CONF13", "_CONF13_ALT", "_SMALL13", "_LEET13", "math",
    "unicodedata", "np", "pd", "find_swings", "trend_bias",
    "evaluate_min_lot", "MIN_LOT", "SWING_N", "EntryPlan",
    "_direction_word", "_direction_dissent", "_verdict_texts",
    "_canonical_decision", "_exact_bool", "_stored_attr", "_is_dress",
    "_decode_vocab_text", "_singular_token", "_CONFUSABLES", "_LEET",
    "_SMALL_CAPS", "_AFFIX_TOKENS", "_HONEST_KEYS", "_DIRECTION_CORES",
    "_LEVEL_CORES", "_VERDICT_CORES", "_DIRECTION_KEYS",
    "_fraction_pair", "_decimal_exact", "_evaluate_entry_impl",
    "evaluate_entry",
)


def _verdict_texts(value, depth=0):
    """Raw verdict texts from nested/generator/set wrappers
    (geo13b), bounded; a container flipping on the second
    walk tells both truths, a descriptor-shaped value
    with no stored verdict reads invalid, and a dying
    wrapper reads invalid."""
    if depth > 4:
        return []
    if isinstance(value, str):
        return [str.__str__(value)]
    if isinstance(value, dict):
        snap = _stored_dict(value) or {}
        out = []
        for k, v in snap.items():
            if _affix_core(k) in _VERDICT_CORES:
                out += _verdict_texts(v, depth + 1)
            else:
                out.append(k)
                out += _verdict_texts(v, depth + 1) \
                    if isinstance(v, str) else []
        return out[:101]
    if isinstance(value, (list, tuple, set, frozenset)):
        items = _stored_items(value) or []
        out = []
        for item in items[:101]:
            out += _verdict_texts(item, depth + 1)
        return out[:101]
    if value is not None and not isinstance(
            value, (bool, int, float, bytes)):
        out = []
        for _walk13 in range(2):
            try:
                iterator = iter(value)
            except Exception:  # noqa: BLE001 - descriptor dress
                return ["invalid"]
            for _ in range(101):
                try:
                    item = next(iterator)
                except StopIteration:
                    break
                except Exception:  # noqa: BLE001 - dying wrap
                    out.append("invalid")
                    break
                out += _verdict_texts(item, depth + 1)
        return out[:101]
    return []


def _canonical_decision(value) -> str:
    """STATE 4 decision from stored text (geo6b): stored
    "missed" claiming "wait_retracement" via __eq__, and
    respellings bind as the decision they store — never a
    market plan minted from a do-not-chase verdict.
    Generator/set wrappers (geo12b) carry their verdict."""
    if isinstance(value, str):
        return _fold_vocab(value)
    _restore13 = _pin_restore
    pin = _pin_snapshot(_ENTRY_PINNED)
    try:
        texts = _verdict_texts(value)
    finally:
        _restore13(pin)
    found = [_fold_vocab(t) for t in texts]
    for group in (("missed", "stale", "mitigated", "invalid"),
                  ("wait_retracement", "wait_structure",
                   "wait_fvg", "complex_pullback")):
        for item in found:
            if item in group:
                return item
    return found[0] if found else ""


def _stored_dict(value) -> dict | None:
    """Snapshot of a dict's stored items, read once (geo6b)."""
    if not isinstance(value, dict):
        return None
    try:
        # geo7b: only exact plain-str keys are evidence — a
        # respelled key whose __eq__/__hash__ claim the exact
        # key overwrote it in the dict itself.
        return {k: dict.__getitem__(value, k)
                for k in dict.keys(value) if type(k) is str}
    except Exception:  # noqa: BLE001 - corrupt container
        return None


def _stored_items(value) -> list | None:
    """Snapshot of a list/tuple's stored items (geo6b): an
    iteration hook claiming a far opposite level over a
    stored near one is judged on the stored items."""
    if isinstance(value, list):
        return list(list.__iter__(value))
    if isinstance(value, tuple):
        return list(tuple.__iter__(value))
    if isinstance(value, (set, frozenset)):
        return list(set.__iter__(value))
    return None


def _exact_bool(value) -> bool:
    """Stored True only, numpy dress included (geo8b):
    retraced=np.True_ read False under `is True` and minted
    the market confirm-close a retracement should rest."""
    if value is True:
        return True
    return isinstance(value, np.bool_) \
        and bool(np.bool_.__bool__(value))


def _stored_attr(obj, name, default=None):
    """Object field from its STORED __dict__ (geo8b): a
    property claiming wait_retracement/MAJOR over a stored
    missed/MINOR in __dict__ minted a full-size market plan
    from a do-not-chase verdict.  Stored evidence wins;
    absent fields read the attribute as before."""
    try:
        stored = object.__getattribute__(obj, "__dict__")
    except Exception:  # noqa: BLE001 - no stored fields
        stored = None
    if isinstance(stored, dict):
        snap = _stored_dict(stored)
        if snap is not None and name in snap:
            return snap[name]
    return getattr(obj, name, default)


def _is_dress(value) -> bool:
    """Exact-dress scalar (Decimal/Fraction/longdouble):
    boundaries judge it exactly; honest float/int geometry
    keeps its float verdicts byte-identical."""
    return isinstance(value, (Decimal, Fraction, np.longdouble))


def _cap_floor(value, canonical: float, hi: float) -> float:
    out = _strict_num(value)
    return out if out is not None and canonical <= out <= hi \
        else canonical


def _cap_ceiling(value, canonical: float) -> float:
    """Measured chase cap as a ceiling, re-judged at use
    (geo5b): tighter honoured, looser/NaN/inf mutation falls
    back to canonical instead of licensing the chase."""
    out = _strict_num(value)
    return out if out is not None and 0.0 < out <= canonical \
        else canonical


def _cap_ceiling_exact(value, canonical: float) -> Fraction:
    """Ceiling cap judged exact (geo9b): dress a hair under
    the canonical bound rounded onto it in float."""
    exact = _exact_frac(value)
    canon = Fraction(str(canonical))
    if exact is None or exact <= 0:
        return canon
    return min(exact, canon)


def _safe_label(value) -> str:
    """Echoed label with secret shapes redacted (geo13b):
    dress/tail secret shapes redact, honest telemetry
    labels survive."""
    text = str.__str__(value) if isinstance(value, str) \
        else "?"
    if _secret13_shaped(text):
        return "<redacted>"
    return text[:64]


def _invalidate(plan: EntryPlan, reason: str, log: str) -> EntryPlan:
    """An invalid plan carries NO ladder: tp1/tp2/tp3/rr/lots are
    cleared so no consumer can trade the geometry of a plan the
    desk already refused (an inverted tp2 < tp1 used to ride
    out on the R:R-refused plan)."""
    plan.valid = False
    plan.tp1 = plan.tp2 = plan.tp3 = None
    plan.rr_tp2 = 0.0
    plan.lots = None
    plan.invalid_reason = reason
    plan.log = log
    return plan


def _evaluate_entry_impl(frame_m15, *, confirmation, displacement,
                   sweep, direction: int, atr: float,
                   zone=None, opposite_levels=None,
                   dxy_frame=None, silver_frame=None,
                   m5_frame=None, m1_frame=None,
                   risk_amount: float | None = None,
                   breakout_edge: float | None = None,
                   late_confirm: bool = False,
                   risk_tier: str | None = None,
                   equity: float | None = None,
                   mode: str = "PERCENT",
                   free_margin: float | None = None,
                   margin_required: float | None = None,
                   open_trades: int = 0) -> EntryPlan:
    """STATE 5: build the entry plan from a STATE 4 confirmation.

    ``late_confirm``: second-bar institutional confirm —
    0.5x size, less conviction.  ``risk_tier``: GREEN /
    YELLOW / RED entry-zone tier — size is min(confirm,
    tier); tiering never gates.
    """
    _restore13 = _pin_restore
    _pin = _pin_snapshot(_ENTRY_PINNED)
    plan = EntryPlan()
    _atr_dress = _is_dress(atr)
    _breakout_dress = _is_dress(breakout_edge)
    atr_e = _exact_frac(atr)
    atr_v = _strict_num(atr)
    dir_v = _exact_direction(direction)
    if dir_v is None:
        return _invalidate(plan, "no direction for entry",
                           "STATE 5: direction is not +/-1 — no entry")
    direction = dir_v
    try:
        n_bars = pd.DataFrame.__len__(frame_m15) \
            if isinstance(frame_m15, pd.DataFrame) else 0
    except Exception:  # noqa: BLE001 - hostile frame shape
        n_bars = 0
    if frame_m15 is None or n_bars == 0 \
            or atr_v is None or atr_v <= 0:
        plan.invalid_reason = "no bars for entry"
        plan.log = "STATE 5: no bars — no entry"
        return plan
    atr = atr_v
    # Snapshot read-once (geo6b): confirmation dict judged on
    # stored items, object attributes read exactly once into
    # locals — a .get/property claiming "confirm" over a
    # stored "missed", or flipping between reads, cannot mint
    # a market plan from a do-not-chase verdict.
    conf_s = _stored_dict(confirmation)
    if conf_s is not None:
        conf_decision_raw = conf_s.get("decision",
                                       "wait_structure")
        conf_kind_raw = conf_s.get("kind", "none")
        fvg = _stored_dict(conf_s.get("fvg")) or {}
        choch_extreme = conf_s.get("choch_extreme")
        flags_raw = conf_s.get("flags")
        bars_since_raw = conf_s.get("bars_since_choch", 0)
        retraced_raw = conf_s.get("retraced", False)
        conf_dir_raw = conf_s.get("direction")
    elif confirmation is None:
        conf_decision_raw, conf_kind_raw = "wait_structure", "none"
        fvg, choch_extreme, flags_raw = {}, None, None
        bars_since_raw, retraced_raw = 0, False
        conf_dir_raw = None
    else:
        conf_decision_raw = _stored_attr(
            confirmation, "decision", "wait_structure")
        conf_kind_raw = _stored_attr(confirmation, "kind", "none")
        fvg = _stored_dict(_stored_attr(confirmation, "fvg")) or {}
        choch_extreme = _stored_attr(confirmation, "choch_extreme")
        flags_raw = _stored_attr(confirmation, "flags")
        bars_since_raw = _stored_attr(
            confirmation, "bars_since_choch", 0)
        retraced_raw = _stored_attr(confirmation, "retraced", False)
        conf_dir_raw = _stored_attr(confirmation, "direction")
    conf_decision = _canonical_decision(conf_decision_raw)
    conf_kind = str.__str__(conf_kind_raw) \
        if isinstance(conf_kind_raw, str) else "none"
    # Snapshot every shared scalar BEFORE any generator
    # container runs (geo9b): a flags generator mutating the
    # shared FVG-top Fraction pair mid-scan repriced the
    # entry geometry after validation.  Plain float/exact
    # copies judge; the mutated claim never reaches a read.
    def _snap_scalar(raw):
        return (_strict_num(raw), _exact_frac(raw),
                _is_dress(raw))
    _fvg_snap = {k: _snap_scalar(fvg[k])
                 for k in ("top", "bottom", "ce") if k in fvg}
    _sweep_s0 = _stored_dict(sweep)
    _sweep_wick_raw = _sweep_s0.get("wick") if _sweep_s0 \
        else None
    _sweep_snap = _snap_scalar(_sweep_wick_raw) \
        if _sweep_wick_raw is not None else None
    _choch_snap = _snap_scalar(choch_extreme) \
        if choch_extreme is not None else None
    _bars_since_snap = _strict_num(bars_since_raw)
    _retraced_snap = _exact_bool(retraced_raw)
    _zone_s0 = _stored_dict(zone)
    if _zone_s0 is not None:
        _zone_snap = (_zone_s0.get("tier", "MAJOR"),
                      _zone_s0.get("tf", "?"),
                      _zone_s0.get("level", 0.0))
    elif zone is not None:
        _zone_snap = (_stored_attr(zone, "tier", "MAJOR"),
                      _stored_attr(zone, "tf", "?"),
                      _stored_attr(zone, "level", 0.0))
    else:
        _zone_snap = ("MAJOR", "?", 0.0)
    _disp_s0 = _stored_dict(displacement)
    if _disp_s0 is not None:
        _disp_snap = (_disp_s0.get("strength"),
                      _strict_num(_disp_s0.get("move_atr", 0.0)))
    elif displacement is not None:
        _disp_snap = (getattr(displacement, "strength", None),
                      _strict_num(getattr(
                          displacement, "move_atr", 0.0)))
    else:
        _disp_snap = (None, None)
    _smt_snap = evaluate_smt(direction, dxy_frame=dxy_frame,
                             silver_frame=silver_frame)
    # Snapshot EVERYTHING judged before any generator
    # container runs (geo10b): a flags/opposite generator
    # mutating the breakout edge, frame bars, risk/equity
    # Fractions, tier table or direction dissent mid-scan
    # minted geometry on the mutated claim.
    _sweep_dir_raw = _sweep_s0.get("direction") if _sweep_s0 \
        else _stored_attr(sweep, "direction") \
        if sweep is not None else None
    _disp_dir_raw = _disp_s0.get("direction") if _disp_s0 \
        else _stored_attr(displacement, "direction") \
        if displacement is not None else None
    _dissent = (
        _direction_dissent(conf_dir_raw, direction)
        or _direction_dissent(fvg.get("direction"), direction)
        or _direction_dissent(_disp_dir_raw, direction)
        or _direction_dissent(_sweep_dir_raw, direction))
    # Synonym-key / verdict dissent (geo11b): side=/bias=
    # direction evidence and verdict=/status=/kind= protective
    # verdicts beside the judged fields were ignored.
    _protective = ("missed", "stale", "mitigated", "invalid",
                   "wait_retracement", "wait_structure",
                   "wait_fvg")
    for _snap in (conf_s, fvg, _disp_s0, _sweep_s0):
        if _carried_dissent(_snap, direction):
            _dissent = True
    if conf_s is None and confirmation is not None:
        for _k in _DIRECTION_KEYS:
            if _direction_dissent(
                    _stored_attr(confirmation, _k), direction):
                _dissent = True
        # Descriptor/__getattr__ flipping after the gate
        # probe (geo13b): probe verdict/direction attrs
        # twice; either truth dissenting binds.
        for _k in ("decision", "verdict", "status", "state",
                   "confirmation", "side", "bias",
                   "direction"):
            for _probe13 in range(2):
                try:
                    _pv = getattr(confirmation, _k, None)
                except Exception:  # noqa: BLE001 - flipping
                    _dissent = True
                    break
                if _k in ("side", "bias", "direction"):
                    if _direction_dissent(_pv, direction):
                        _dissent = True
                elif _pv is not None and any(
                        _fold_vocab(_t) in (
                            ("missed", "stale", "mitigated",
                             "invalid")
                            if _k == "decision" else _protective)
                        for _t in _verdict_texts(_pv)):
                    _dissent = True
                if isinstance(_pv, str) and \
                        _embedded13_dissent(_pv, direction):
                    _dissent = True
    # Zone side is honest support/resistance vocabulary;
    # only a recognised opposite side dissents there.
    if _zone_s0 is not None:
        for _k in list(_zone_s0):
            if _affix_core(_k) not in _DIRECTION_CORES:
                continue
            _zv = _zone_s0.get(_k)
            _zw = {"support": 1, "resistance": -1}.get(
                _fold_plain(_zv) if isinstance(_zv, str)
                else "", _direction_word(_zv))
            _zn = _strict_num(_zv)
            if (_zw is not None and _zw != direction) or (
                    _zw is None and _zn is not None
                    and _zn != 0.0):
                _dissent = True
    _verdict_raws = [conf_kind_raw]
    for _snap_v in (conf_s, _disp_s0):
        if _snap_v is not None:
            _verdict_raws += [
                v for k, v in _snap_v.items()
                if _affix_core(k) in _VERDICT_CORES
                and k != "decision" or (
                    _snap_v is _disp_s0
                    and _affix_core(k) in _VERDICT_CORES)]
    _restore13(_pin)
    if any(_fold_vocab(t) in _protective
           for v in _verdict_raws
           for t in _verdict_texts(v)):
        _dissent = True
    _restore13(_pin)
    # Sweep synonym anchors snapshot (geo11b).
    _sweep_syn = {}
    if _sweep_s0 is not None:
        for _k, _v in _sweep_s0.items():
            if _affix_core(_k) in ("extreme", "low", "high",
                                   "sweep"):
                _sweep_syn[_k] = _strict_num(_v)
    _breakout_snap = _snap_scalar(breakout_edge) \
        if breakout_edge is not None else None
    _risk_amount_snap = _strict_num(risk_amount)
    _equity_snap = _strict_num(equity)
    _free_margin_snap = _strict_num(free_margin)
    _margin_req_snap = _strict_num(margin_required)
    # open_trades is a count, not a price (battery63): the
    # geo10 _strict_num snapshot turned int 0 into float 0.0,
    # which evaluate_min_lot's exact-int guard refuses — every
    # entry with known equity skipped as an unreadable account
    # read.  Snapshot the stored int; non-int dress passes
    # through untouched so the min-lot guard still refuses it.
    _open_trades_snap = int.__int__(open_trades) \
        if isinstance(open_trades, int) \
        and not isinstance(open_trades, bool) else open_trades
    _mode_snap = str.__str__(mode) if isinstance(mode, str) \
        else mode
    _late_snap = _exact_bool(late_confirm)
    _risk_tier_snap = _fold_vocab(risk_tier).upper() or None
    _tier_mult_snap = None
    if _risk_tier_snap in TIER_SPECS:
        _tier_mult_snap = _strict_num(
            TIER_SPECS[_risk_tier_snap]["size_mult"])
    _zone_level_snap = _strict_num(_zone_snap[2])
    _stored_frame_snap = _stored_frame(frame_m15)
    if _stored_frame_snap is None:
        _last_close_snap = None
    else:
        _idx0, _arrays0 = _stored_frame_snap
        _closes0 = _arrays0["close"]
        _last_close_snap = (
            _strict_num(float(_closes0[-1]))
            if len(_closes0) and all(
                np.all(np.isfinite(a)) and np.all(a > 0)
                for a in _arrays0.values())
            and np.all(_arrays0["high"] >= np.maximum(
                _arrays0["open"], _arrays0["close"]))
            and np.all(_arrays0["low"] <= np.minimum(
                _arrays0["open"], _arrays0["close"]))
            else None)

    # Affix level twins (geo12b): usd_entry=9999 beside the
    # judged geometry is foreign dissent, never ignored.
    if _last_close_snap:
        for _snap_l in (conf_s, _disp_s0, _sweep_s0):
            if _snap_l is None:
                continue
            for _k, _v in _snap_l.items():
                if _affix_core(_k) in _LEVEL_CORES and \
                        _affix_core(_k) != "chase_distance":
                    _lv = _strict_num(_v)
                    if _lv is None or not (
                            _last_close_snap * 0.5 <= _lv
                            <= _last_close_snap * 2.0):
                        _dissent = True
    _restore13(_pin)

    def _plain_frame(frame):
        if frame is None:
            return None
        stored = _stored_frame(frame)
        if stored is None:
            return frame
        idx, arrays = stored
        return pd.DataFrame(arrays, index=idx)

    _m5_snap = _plain_frame(m5_frame)
    _m1_snap = _plain_frame(m1_frame)
    def _unwrap_level(v, depth=0):
        # Nested opposite level (geo11b): [[110]] /
        # {"price": 110} read corrupt-and-absent and the
        # near level never capped the R:R.
        if depth > 4:
            return v
        if isinstance(v, (list, tuple)) and len(v) == 1:
            items = _stored_items(v)
            return _unwrap_level(items[0], depth + 1) \
                if items else v
        if isinstance(v, dict):
            snap = _stored_dict(v) or {}
            for k, item in snap.items():
                if _affix_core(k) in _LEVEL_CORES or \
                        _affix_core(k) in ("price", "level"):
                    return _unwrap_level(item, depth + 1)
        return v

    _opp_snap = None
    _opp_corrupt = False
    _opp_items0 = _stored_items(opposite_levels)
    if _opp_items0 is not None:
        if len(_opp_items0) > 10000:
            _opp_corrupt = True
        else:
            _opp_snap = [_snap_scalar(_unwrap_level(v))
                         for v in _opp_items0]
    elif opposite_levels is not None:
        # Generator/set opposite levels consumed NOW, each
        # element snapshot at yield (geo10b): truncation or
        # a dying container is corrupt, never dropped dissent.
        try:
            if isinstance(opposite_levels, (str, bytes, dict)):
                raise TypeError("container dress")
            _opp_snap = []
            for _walk13 in range(2):
                for _v in iter(opposite_levels):
                    _restore13(_pin)
                    _opp_snap.append(
                        _snap_scalar(_unwrap_level(_v)))
                    if len(_opp_snap) > 10000:
                        _opp_corrupt = True
                        break
        except Exception:  # noqa: BLE001 - corrupt container
            _opp_corrupt = True
            _opp_snap = _opp_snap or []
    flags_items = _stored_items(flags_raw)
    flags_truncated = False
    if flags_items is not None and len(flags_items) > 10000:
        flags_items = flags_items[:10000]
        flags_truncated = True
    if flags_items is None and flags_raw is not None:
        # geo7b/geo8b: generator/other iterable flags —
        # consume bounded; a container dying mid-iteration
        # or truncating past the bound sizes DOWN (complex),
        # never up at full size.  Dict/str dress hides the
        # flag in values/text — read those too.
        try:
            import itertools

            if isinstance(flags_raw, str):
                flags_items = [flags_raw]
            elif isinstance(flags_raw, dict):
                snap = _stored_dict(flags_raw) or {}
                flags_items = list(snap.keys()) \
                    + list(snap.values())
            else:
                # Walk twice (geo13b): a flags container
                # flipping after the first probe tells
                # both truths; generators exhaust honestly.
                flags_items = []
                for _walk13 in range(2):
                    flags_items += list(itertools.islice(
                        iter(flags_raw), 10001))
                    _restore13(_pin)
                flags_truncated = len(flags_items) > 10000
                flags_items = flags_items[:10000]
        except Exception:  # noqa: BLE001 - dying container
            flags_items = ["complex_pullback"]
    # Respelled flag (geo8b): "complex_pullback\u200b" /
    # case / hyphen spellings fold to the flag they spell.
    # Nested flag wrappers flatten (geo11b): [["missed"]] /
    # {"flag": "missed"} / {"missed"} hid the dissent.
    def _flatten_flags(items, depth=0):
        out = []
        if depth > 4 or items is None:
            return out
        for item in items:
            if isinstance(item, str):
                out.append(item)
            elif isinstance(item, dict):
                snap = _stored_dict(item) or {}
                out += _flatten_flags(
                    list(snap.keys()) + list(snap.values()),
                    depth + 1)
            elif isinstance(item, (list, tuple, set,
                                   frozenset)):
                out += _flatten_flags(
                    _stored_items(item) or [], depth + 1)
            elif item is not None and not isinstance(
                    item, (bool, int, float, bytes)):
                out += _flatten_flags(
                    _verdict_texts(item), depth + 1)
        return out

    _restore13(_pin)
    _flags_flat = _flatten_flags(flags_items)
    _restore13(_pin)
    complex_pullback = flags_truncated or any(
        _fold_vocab(f) == "complex_pullback"
        for f in _flags_flat)
    if any(_embedded13_dissent(f, direction)
           for f in _flags_flat):
        return _invalidate(
            plan, "embedded dissent in entry evidence",
            "STATE 5: confirmation flags carry embedded "
            "dissent — no entry")
    if any(_fold_vocab(f) in _protective
           for f in _flags_flat):
        return _invalidate(
            plan, "protective flag dissent in entry evidence",
            "STATE 5: confirmation flags carry a protective "
            "verdict — no entry")
    if _dissent:
        return _invalidate(
            plan, "direction dissent in entry evidence",
            "STATE 5: confirmation/displacement/sweep/FVG "
            "direction dissents from the trade — no entry")
    if conf_decision == "missed":
        plan.invalid_reason = "missed, price ran >1 ATR, no chase"
        plan.log = ("STATE 5: missed, price ran >1 ATR from FVG "
                    "without retracement — no chase, back to "
                    "STATE 1")
        return plan
    if conf_decision in ("wait_structure", "wait_fvg", "stale",
                         "mitigated", "invalid"):
        plan.invalid_reason = f"STATE 4 not confirmed: {conf_decision}"
        plan.log = f"STATE 5: STATE 4 {conf_decision} — no entry"
        return plan
    if not fvg and breakout_edge is None:
        plan.invalid_reason = "no FVG for entry"
        plan.log = "STATE 5: no FVG — no entry"
        return plan
    # Stored bars only (geo7b): fabricated column reads
    # claiming a near close over a stored runaway close
    # minted a market plan at the claim.
    # Snapshot last close (geo10b): judged before any
    # generator container could rewrite the frame bars.
    last_close = _last_close_snap
    if last_close is None or last_close <= 0:
        return _invalidate(plan, "corrupt last close",
                           "STATE 5: last close unreadable — no entry")
    if not last_close * 1e-5 < atr <= last_close * 0.5:
        # Huge/epsilon ATR (geo5b): the no-chase distance unit
        # itself is fiction — a market plan minted on it chases
        # however far price ran.  Fail closed, no plan type.
        plan.entry_type = "none"
        return _invalidate(
            plan, "chase unmeasurable: degenerate ATR",
            "STATE 5: ATR degenerate vs price — chase distance "
            "unmeasurable, no entry")
    if breakout_edge is not None:
        breakout_edge = _breakout_snap[0]
        if breakout_edge is None or breakout_edge <= 0 \
                or not last_close * 0.5 <= breakout_edge \
                <= last_close * 2.0:
            return _invalidate(plan, "corrupt breakout edge",
                               "STATE 5: breakout edge unreadable "
                               "— no entry")
    if fvg and ("top" not in fvg or "bottom" not in fvg) \
            and ({_affix_core(k) for k in fvg} & {
                "high", "low", "upper", "lower", "mid",
                "midpoint", "fvg"} | _LEVEL_CORES):
        # Synonym/nested FVG spelling (geo11b) planned a
        # degenerate band at the close and marketed.
        return _invalidate(plan, "corrupt FVG geometry",
                           "STATE 5: FVG spelled with synonym "
                           "keys — no entry")
    if fvg:
        fvg_top = _fvg_snap["top"][0] if "top" in _fvg_snap \
            else last_close
        fvg_bottom = _fvg_snap["bottom"][0] \
            if "bottom" in _fvg_snap else last_close
        if fvg_top is None or fvg_bottom is None \
                or fvg_top <= 0 or fvg_bottom <= 0 \
                or fvg_top < fvg_bottom \
                or not last_close * 0.5 <= fvg_bottom \
                or not fvg_top <= last_close * 2.0:
            # Foreign-scale FVG (geo9b) is corrupt geometry:
            # a factor-100 band plans a limit on another
            # instrument's scale.
            return _invalidate(plan, "corrupt FVG geometry",
                               "STATE 5: FVG top/bottom unreadable "
                               "or inverted — no entry")
        fvg_top_e = _fvg_snap["top"][1] if "top" in _fvg_snap \
            else Fraction(last_close)
        fvg_bottom_e = _fvg_snap["bottom"][1] \
            if "bottom" in _fvg_snap else Fraction(last_close)
        fvg_ce = _fvg_snap["ce"][0] if "ce" in _fvg_snap \
            else (fvg_top + fvg_bottom) / 2.0
        if fvg_ce is None or not fvg_bottom <= fvg_ce <= fvg_top:
            return _invalidate(plan, "corrupt FVG CE",
                               "STATE 5: FVG CE outside the zone "
                               "— no entry")
        for _k in list(fvg):
            if _affix_core(_k) in _LEVEL_CORES and \
                    _affix_core(_k) != "chase_distance":
                _lv = _strict_num(fvg.get(_k))
                if _lv is None or not fvg_bottom <= _lv \
                        <= fvg_top:
                    return _invalidate(
                        plan, "corrupt FVG synonym level",
                        "STATE 5: FVG synonym level outside "
                        "the band — no entry")
    else:
        fvg_top = fvg_bottom = fvg_ce = last_close
        fvg_top_e = fvg_bottom_e = Fraction(last_close)
    bars_since_v = _bars_since_snap
    if bars_since_v is None or bars_since_v != int(bars_since_v) \
            or bars_since_v < 0:
        # String crashed, NaN/negative silently re-armed the
        # market-confirm window (geo5b); a stored -5 claiming
        # 1 via __int__ is judged stored (geo6b).
        return _invalidate(
            plan, "corrupt bars_since_choch",
            "STATE 5: bars since CHoCH unreadable — no entry")
    bars_since = int(bars_since_v)
    # Exact True only: "false"/1 read truthy, suppressing the
    # market confirm and bypassing the no-chase retraced leg.
    retraced = _retraced_snap

    # --- Entry type. ---
    if breakout_edge is not None:
        if (direction > 0 and breakout_edge <= last_close) or \
                (direction < 0 and breakout_edge >= last_close):
            # Stop-entry already through price fills instantly
            # at market: the chase already happened and the
            # planned geometry is fiction (geo5b).
            plan.entry_type = "none"
            return _invalidate(
                plan, "breakout edge already through price, "
                      "no chase",
                "STATE 5: breakout edge already through the "
                "last close — missed, no chase")
        plan.entry_type = "stop"
        # Buffer re-judged as a ceiling (geo6b): a mutated
        # buffer parks the stop-entry ATRs past the edge.
        plan.entry_price = breakout_edge + direction \
            * _cap_ceiling(STOP_EDGE_BUFFER_ATR, 0.1) * atr
        expiry_v = _strict_num(LIMIT_EXPIRY_H1_BARS)
        plan.expiry_h1_bars = int(expiry_v) \
            if expiry_v is not None \
            and expiry_v == int(expiry_v) \
            and 1 <= expiry_v <= 1000 else 4
        plan.flags.append("breakout_stop_entry")
    elif conf_decision in ("confirm", "wait_retracement",
                           "complex_pullback"):
        # MARKET on confirm close: no retracement within 1 M15
        # bar, price leaving the FVG edge (within 0.25 ATR),
        # not chased > 1 ATR from the FVG.
        if (not retraced and bars_since >= 1
                and conf_decision == "wait_retracement"):
            dist_edge = min(abs(last_close - fvg_top),
                            abs(last_close - fvg_bottom)) / atr
            # Exact boundary (geo7b): dress FVG/ATR a hair
            # beyond 0.25 ATR must not round onto market.
            close_e = Fraction(last_close)
            dist_edge_e = (
                min(abs(close_e - fvg_top_e),
                    abs(close_e - fvg_bottom_e)) / atr_e
                if fvg_top_e is not None
                and fvg_bottom_e is not None
                and atr_e is not None and atr_e > 0 else None)
            if (dist_edge_e is not None and dist_edge_e
                    <= _cap_ceiling_exact(
                        MARKET_EDGE_MAX_ATR, 0.25)) or (
                    dist_edge_e is None and dist_edge
                    <= _cap_ceiling(MARKET_EDGE_MAX_ATR, 0.25)):
                # Leaving? last close farther from the FVG than
                # the CHoCH-bar close was.
                plan.entry_type = "market"
                plan.entry_price = last_close
                plan.flags.append("market_confirm_close")
        if plan.entry_type == "none":
            plan.entry_type = "limit"
            plan.entry_price = fvg_ce
    else:
        plan.invalid_reason = f"STATE 4 {conf_decision} — no entry"
        plan.log = f"STATE 5: STATE 4 {conf_decision} — no entry"
        return plan
    # No-chase guard for every type.
    if plan.entry_type in ("limit", "market"):
        dist_fvg = 0.0 if fvg_bottom <= last_close <= fvg_top else \
            min(abs(last_close - fvg_top),
                abs(last_close - fvg_bottom)) / atr
        close_e = Fraction(last_close)
        dist_fvg_e = (
            Fraction(0) if fvg_bottom_e is not None
            and fvg_top_e is not None
            and fvg_bottom_e <= close_e <= fvg_top_e
            else min(abs(close_e - fvg_top_e),
                     abs(close_e - fvg_bottom_e)) / atr_e
            if fvg_top_e is not None
            and fvg_bottom_e is not None
            and atr_e is not None and atr_e > 0 else None)
        if (not retraced and plan.entry_type == "market"
                and ((dist_fvg_e is not None and dist_fvg_e
                      > _cap_ceiling_exact(
                          NO_CHASE_ATR, 1.0))
                     or (dist_fvg_e is None and dist_fvg
                         > _cap_ceiling(NO_CHASE_ATR, 1.0)))):
            plan.valid = False
            plan.entry_type = "none"
            plan.invalid_reason = "missed, price ran >1 ATR, no chase"
            plan.log = ("STATE 5: missed, price ran >1 ATR from "
                        "FVG without retracement — no chase")
            return plan
    entry = float(plan.entry_price)
    # --- Nested TF: M5 primary / M1 surgical inside the M15 FVG.
    # LIMIT entries only; market/stop never nest (they fire now).
    if plan.entry_type == "limit" and (m5_frame is not None
                                       or m1_frame is not None):
        nested = _nested_entry(
            _m5_snap, _m1_snap,
            {"top": fvg_top, "bottom": fvg_bottom},
            direction, atr)
        if nested is not None:
            plan.nested = True
            plan.nested_tf = nested["tf"]
            plan.nested_extreme = float(nested["sub_choch_extreme"])
            plan.nested_fvg = dict(nested["sub_fvg"])
            plan.entry_price = float(nested["entry"])
            entry = float(plan.entry_price)
            plan.flags.append(f"nested_{nested['tf']}")
        else:
            plan.flags.append("nested_fallback_m15")
    # --- SL: strict min/max rule around invalidation. ---
    # Nested: the surgical stop is already buffered (sub-CHoCH
    # extreme +/- 0.25 ATR) — it replaces the HTF min/max SL as
    # the placed stop; the HTF SL stays the hard invalidation.
    # SL buffer re-judged as a floor (geo6b): a shrunken
    # buffer puts the stop inside the invalidation.
    sl_buffer = _cap_floor(SL_BUFFER_ATR, 0.25, 5.0)
    sweep_wick = _sweep_wick_raw
    if plan.nested and plan.nested_extreme is not None:
        plan.stop = float(plan.nested_extreme) - direction \
            * sl_buffer * atr
        plan.flags.append("nested_tighter_sl")
        cands = []
    else:
        cands = []
        if _sweep_syn and sweep_wick is None:
            # Synonym-only sweep anchor (geo11b): the stop
            # silently re-anchored on the other levels.
            return _invalidate(
                plan, "corrupt sweep synonym anchor",
                "STATE 5: sweep spelled with synonym keys "
                "— no entry")
        for _sv in _sweep_syn.values():
            if _sv is None or _sv <= 0 or not \
                    last_close * 0.5 <= _sv <= last_close * 2.0:
                return _invalidate(
                    plan, "corrupt sweep synonym foreign scale",
                    "STATE 5: sweep synonym anchor unreadable "
                    "or foreign scale vs price — no entry")
        if sweep_wick is not None:
            wick = _sweep_snap[0]
            if wick is None or wick <= 0 \
                    or not last_close * 0.5 <= wick \
                    <= last_close * 2.0:
                # Foreign-scale stop anchor beside the entry
                # (geo10b): min/max silently ignored it into
                # a valid plan on the other anchor.
                return _invalidate(
                    plan, "corrupt sweep wick foreign scale",
                    "STATE 5: sweep wick unreadable or foreign "
                    "scale vs price — no entry")
            cands.append(wick)
        if fvg:
            cands.append(fvg_bottom if direction > 0 else fvg_top)
        if choch_extreme is not None:
            choch_v = _choch_snap[0]
            if choch_v is None or choch_v <= 0 \
                    or not last_close * 0.5 <= choch_v \
                    <= last_close * 2.0:
                return _invalidate(
                    plan, "corrupt CHoCH extreme foreign scale",
                    "STATE 5: CHoCH extreme unreadable or "
                    "foreign scale vs price — no entry")
            cands.append(choch_v)
        if breakout_edge is not None:
            cands.append(breakout_edge)
    if not cands and plan.stop is None:
        plan.invalid_reason = "no invalidation level for SL"
        plan.log = "STATE 5: no SL anchor — no entry"
        return plan
    if plan.stop is None:
        if direction > 0:
            plan.stop = min(cands) - sl_buffer * atr
        else:
            plan.stop = max(cands) + sl_buffer * atr
    if _strict_num(entry) is None or entry <= 0 \
            or _strict_num(plan.stop) is None or plan.stop <= 0:
        return _invalidate(plan, "corrupt entry/stop geometry",
                           "STATE 5: entry/stop unreadable — no entry")
    signed_risk = (entry - float(plan.stop)) * direction
    if signed_risk <= 0:
        # Stop on the profit side: abs() used to mint a valid
        # plan whose stop was its target.
        return _invalidate(
            plan, "stop on wrong side of entry, invalid",
            "STATE 5: SL sits ahead of entry — invalid, no entry")
    risk = signed_risk
    plan.risk_atr = risk / atr
    # Exact SL boundaries (geo8b): dress sweep/CHoCH/FVG a
    # hair inside 0.5/3.0 ATR rounded onto the floor/ceiling
    # in float.  Dress inputs judge exact; honest float
    # geometry keeps its float verdict.
    _dress = _atr_dress or _breakout_dress or (
        _sweep_snap is not None and _sweep_snap[2]) or (
        _choch_snap is not None and _choch_snap[2]) or any(
        snap[2] for snap in _fvg_snap.values())
    _risk_e = None
    if _dress and atr_e is not None and atr_e > 0 \
            and plan.stop is not None:
        _cand_e = []
        _fvg_edge_snap = _fvg_snap.get(
            "bottom" if direction > 0 else "top") if fvg \
            else None
        for _e in (
                _sweep_snap[1] if _sweep_snap else None,
                _fvg_edge_snap[1] if _fvg_edge_snap else None,
                _choch_snap[1] if _choch_snap else None,
                _breakout_snap[1]
                if _breakout_snap is not None else None):
            if _e is not None:
                _cand_e.append(_e)
        if _cand_e and not plan.nested:
            _stop_e = (min(_cand_e) if direction > 0
                       else max(_cand_e)) \
                - direction * Fraction(sl_buffer) * atr_e
            _risk_e = (Fraction(entry) - _stop_e) * direction
            if _risk_e < Fraction(
                    _cap_floor(SL_MIN_ATR, 0.5, 5.0)) * atr_e:
                plan.risk_atr = float(_risk_e / atr_e)
                plan.invalid_reason = \
                    "SL too tight, <0.5 ATR, invalid"
                plan.log = (
                    f"STATE 5: SL too tight ({plan.risk_atr:.2f} "
                    "ATR < 0.5) — will get swept again, invalid")
                return plan
            if _risk_e > Fraction(
                    _cap_ceiling(SL_MAX_ATR, 3.0)) * atr_e:
                plan.risk_atr = float(_risk_e / atr_e)
                plan.invalid_reason = \
                    "SL too wide, >3 ATR, invalid, skip"
                plan.log = (
                    f"STATE 5: SL too wide ({plan.risk_atr:.2f} "
                    "ATR > 3.0) — R:R broken, invalid, skip")
                return plan
    if plan.risk_atr < _cap_floor(SL_MIN_ATR, 0.5, 5.0):
        plan.invalid_reason = "SL too tight, <0.5 ATR, invalid"
        plan.log = (f"STATE 5: SL too tight ({plan.risk_atr:.2f} "
                    "ATR < 0.5) — will get swept again, invalid")
        return plan
    if plan.risk_atr > _cap_ceiling(SL_MAX_ATR, 3.0):
        plan.invalid_reason = "SL too wide, >3 ATR, invalid, skip"
        plan.log = (f"STATE 5: SL too wide ({plan.risk_atr:.2f} "
                    "ATR > 3.0) — R:R broken, invalid, skip")
        return plan
    # --- TP: TP1 +1R, TP2 +2R or opposite zone (closer), TP3
    # +3R or opposite zone. ---
    opp = None
    if _opp_corrupt:
        # Truncated/dying opposite evidence (geo8b/geo10b):
        # a near level past the bound was silently dropped
        # into a minted R:R — fail closed.
        return _invalidate(
            plan, "corrupt opposite levels container",
            "STATE 5: opposite levels unreadable — no entry")
    opp_raw = None
    _opp_pairs = _opp_snap or []
    for lv_v, _lv_e, _lv_dress in _opp_pairs:
        if lv_v is None or lv_v <= 0:
            continue  # a corrupt level is absent, never coerced
        if not last_close * 0.5 <= lv_v <= last_close * 2.0:
            # Foreign-scale target beside the entry (geo10b)
            # is corrupt geometry, never ignored into a
            # minted ladder on another instrument's scale.
            return _invalidate(
                plan, "corrupt opposite level foreign scale",
                "STATE 5: opposite level foreign scale vs "
                "price — no entry")
        if (lv_v - entry) * direction > 0:
            if opp is None or abs(lv_v - entry) < abs(opp - entry):
                opp = lv_v
                opp_raw = (_lv_e, _lv_dress)
    tp1 = entry + direction * risk
    two_r = entry + direction * 2 * risk
    three_r = entry + direction * 3 * risk
    if opp is None:
        tp2, tp3 = two_r, three_r
    elif abs(opp - entry) >= 2 * risk:
        tp2 = two_r
        tp3 = opp if 2 * risk < abs(opp - entry) <= 3 * risk \
            else three_r
    else:
        tp2, tp3 = opp, three_r
    plan.tp1, plan.tp2, plan.tp3 = tp1, tp2, tp3
    plan.rr_tp2 = abs(tp2 - entry) / risk if risk > 0 else 0.0
    # Exact R:R (geo8b): dress opposite level a hair under
    # 2R rounded onto 2.0 in float and planned.
    if opp is not None and tp2 == opp and opp_raw is not None \
            and opp_raw[1]:
        _opp_e = opp_raw[0]
        _risk_for_rr = _risk_e if _risk_e is not None \
            else Fraction(risk)
        if _opp_e is not None and _risk_for_rr > 0:
            _rr_e = abs(_opp_e - Fraction(entry)) / _risk_for_rr
            if _rr_e < 2:
                plan.rr_tp2 = float(_rr_e)
                return _invalidate(
                    plan, "R:R <2, skip",
                    f"STATE 5: R:R {float(_rr_e):.2f} < 2 — skip")
    if not ((tp1 - entry) * direction > 0
            and (tp2 - tp1) * direction > 0
            and (tp3 - tp2) * direction > 0) \
            or plan.rr_tp2 < 2.0:
        # Late confirm: R:R recalculated on the late entry —
        # if < 2, skip, never enter late with broken R:R.  An
        # opposite level inside +1R also inverts the ladder
        # (tp2 < tp1): refused, and the invalid plan carries
        # no ladder at all.
        rr = plan.rr_tp2
        return _invalidate(
            plan,
            "late confirm, R:R <2, skip"
            if _late_snap else "R:R <2, skip",
            f"STATE 5: R:R {rr:.2f} < 2 — skip"
            + (" (late confirm)"
               if _late_snap else ""))
    # --- Sizing multipliers (margin shield is runner-owned). ---
    mult = 1.0
    tier_raw, zone_tf_raw, _zone_level_raw = _zone_snap
    tier = _fold_vocab(tier_raw).upper() or "MAJOR"
    if tier == "MINOR":
        mult *= _cap_ceiling(MINOR_SIZE_MULT, 0.5)
        plan.flags.append("minor_half_size")
    if complex_pullback:
        mult *= _cap_ceiling(COMPLEX_SIZE_MULT, 0.9)
        plan.flags.append("complex_pullback_minus_10pct")
    if _late_snap:
        mult *= _cap_ceiling(LATE_CONFIRM_SIZE_MULT, 0.5)
        plan.flags.append("late_confirm_half_size")
    risk_tier_s = _risk_tier_snap
    if risk_tier_s in TIER_SPECS:
        tier_mult = _tier_mult_snap
        if tier_mult is not None and tier_mult > 0:
            mult = min(mult, tier_mult)
        plan.flags.append(f"risk_tier_{risk_tier_s.lower()}")
    smt = _smt_snap
    plan.smt = smt
    if smt["status"] == "fail":
        mult *= _cap_ceiling(SMT_FAIL_SIZE_MULT, 0.8)
        plan.flags.append("smt_fail_minus_20pct")
    plan.size_mult = mult
    risk_amount_v = _risk_amount_snap
    equity_v = _equity_snap
    if risk_amount_v is not None and risk_amount_v > 0 \
            and risk > 0:
        _oz = _strict_num(XAUUSD_OZ_PER_LOT)
        lots = risk_amount_v / (
            risk * (_oz if _oz is not None and _oz >= 100.0
                    else 100.0)) * mult
        if lots < 0.01:
            lots = 0.01
            plan.flags.append("lots_floored_0.01")
        plan.lots = round(lots, 2)
    # --- Min-lot floor (live/min_lot.py): the min order is
    # 0.01 lots; the SL is invalidation and is NEVER shrunk
    # to fit a risk target.  Only runs when equity + target
    # risk are known; otherwise the floor logic is skipped.
    if equity_v is not None and risk_amount_v is not None \
            and risk > 0:
        decision = evaluate_min_lot(
            sl_distance=risk, target_risk=risk_amount_v,
            equity=equity_v, mode=_mode_snap,
            free_margin=_free_margin_snap,
            margin_required=_margin_req_snap,
            open_trades=_open_trades_snap)
        plan.min_lot = decision
        if decision["decision"] == "skip":
            return _invalidate(plan, decision["log"],
                               f"STATE 5: {decision['log']}")
        decision_lots = _strict_num(decision.get("lots"))
        if decision_lots is not None and decision_lots > 0:
            plan.lots = decision_lots
            plan.flags.append("min_lot_floor")
        if decision.get("exceeds_halt_allowance"):
            plan.flags.append("min_lot_exceeds_halt_allowance")
        for warn in decision.get("warnings", []):
            plan.flags.append(f"min_lot_warning: {warn}")
    if zone is not None and _zone_level_snap is not None \
            and _zone_level_snap != 0.0 and not (
                last_close * 0.5 <= _zone_level_snap
                <= last_close * 2.0):
        # Foreign-scale zone level beside the entry (geo10b).
        return _invalidate(
            plan, "corrupt zone level foreign scale",
            "STATE 5: zone level foreign scale vs price "
            "— no entry")
    plan.valid = True
    # --- Entry log: the full narrative. ---
    zone_txt = ""
    if zone is not None:
        zone_level_v = _zone_level_snap
        zone_tf = _safe_label(zone_tf_raw) \
            if isinstance(zone_tf_raw, str) else "?"
        zone_txt = (f"{zone_tf} "
                    f"{zone_level_v if zone_level_v is not None else 0.0:.1f}")
    sweep_txt = ""
    sweep_wick_v = _sweep_snap[0] if _sweep_snap else None
    if sweep_wick_v is not None:
        sweep_txt = f"sweep {sweep_wick_v:.1f}"
    disp_txt = ""
    strength_raw, move_v = _disp_snap
    if isinstance(strength_raw, str) and strength_raw:
        disp_txt = (f"displacement {_safe_label(strength_raw)} "
                    f"{move_v if move_v is not None else 0.0:.1f} ATR")
    nested_txt = ""
    if plan.nested:
        nested_txt = (f"nested: M15 FVG {fvg_bottom:.1f}-"
                      f"{fvg_top:.1f}, {plan.nested_tf} sub-CHoCH "
                      f"{plan.nested_extreme:.1f} + sub-FVG "
                      f"{plan.nested_fvg.get('bottom', 0):.1f}-"
                      f"{plan.nested_fvg.get('top', 0):.1f}, "
                      f"surgical entry {entry:.1f}")
    plan.log = (
        f"STATE 5 Entry: HTF zone {zone_txt} -> {sweep_txt} -> "
        f"{disp_txt} -> {_safe_label(conf_kind).upper()}+FVG "
        f"{fvg_bottom:.1f}-{fvg_top:.1f} -> entry "
        f"{plan.entry_type} {entry:.1f} -> SL {plan.stop:.1f} "
        f"(sweep extreme + {sl_buffer} ATR buffer) -> "
        f"TP1 {tp1:.1f} / TP2 {tp2:.1f} / TP3 {tp3:.1f} -> "
        f"R:R {plan.rr_tp2:.1f} -> score_adj "
        f"{float(smt.get('score_adj', 0.0)):+.0f} SMT "
        f"{smt['status']} -> size_mult {mult:.2f} "
        + ("late confirm, 0.5x size"
           if _late_snap else "")
        + (f"lots {plan.lots}" if plan.lots is not None else "")
        + (f" -> {nested_txt}" if nested_txt else ""))
    return plan


# --- geo15b: chunked/NATO/braille dissent, forged
# authority and bare pass/pwd dress beside chase/ladder/
# rung consumers.  Round14 decoders bound a single
# encoded token; chunked separators (_ . / : ; |) inside
# b64/hex/b32/b32hex, NATO alfa/whisky spellings and
# separated braille cells of the same dissent proceeded /
# planned / banked / ordered, forged official_/verified_/
# genuine_/actual_ + connected/healthy/ok/filled/
# confirmed/demo twins minted pass beside a fill, and
# container stored dissent (deque/mappingproxy/ChainMap)
# was ignored.  Honest pass_rate/pwd_index, session/pin
# telemetry and registry names stand.
_G15_DISSENT = frozenset({
    "missed", "stale", "dead", "invalid", "void",
    "lapsed", "aborted", "abort", "expired", "cancelled",
    "canceled", "chase", "wait", "away", "refused",
    "halted", "blocked", "veto", "vetoed", "rejected",
    "denied", "breached", "whiffed", "fumbled"})
_G15_COMPACT = frozenset({
    "zonefailed", "failedzone", "levelbroken", "chasecap",
    "toofar", "belowfloor", "ladderspacing", "retestonly",
    "limitonly", "waitforretest", "pullbackonly",
    "movedaway", "priceleft", "outofreach", "pastentry",
    "nolongervalid", "standdown", "passonentry"})
_G15_NATO = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whisky": "w", "whiskey": "w", "xray": "x",
    "yankee": "y", "zulu": "z", "underscore": "_"}
_G15_BRAILLE = str.maketrans(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵",
    "abcdefghijklmnopqrstuvwxyz")
_G15_CACHE = {}


# Geo16 births in the geo15 judge: base85/ascii85/uu/
# morse/punycode/caesar dress (seam-chunked, double via
# the readings second layer), the round16 authority
# synonym set, transformed authority beside a plain
# stem, and a checksummed cache a forged entry cannot
# be served from.  Honest volume/range/session/pass_rate
# telemetry and registry names stand.
_G15_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative", "accredited",
    "attested", "sanctioned", "vetted", "proven",
    "recognized", "recognised", "validated", "authorised",
    "authorized", "authentic", "definitive", "legit",
    "officially"))
_G15_STEM = frozenset((
    "connected", "healthy", "ok", "filled", "confirmed",
    "demo"))
_G15_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --..".split(),
    "abcdefghijklmnopqrstuvwxyz"))
_G15_CAESAR = tuple(str.maketrans(
    "abcdefghijklmnopqrstuvwxyz"
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "".join(chr((i + k) % 26 + 97) for i in range(26))
    + "".join(chr((i + k) % 26 + 65) for i in range(26)))
    for k in range(1, 26))
_G15_ROT13 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz"
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "nopqrstuvwxyzabcdefghijklm"
    "NOPQRSTUVWXYZABCDEFGHIJKLM")
_G15_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz"
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcba"
    "ZYXWVUTSRQPONMLKJIHGFEDCBA")
_G15_CAESAR_LO = tuple(str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "".join(chr((i + k) % 26 + 97) for i in range(26)))
    for k in range(1, 26))
_G15_CAESAR_HI = tuple(str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "".join(chr((i + k) % 26 + 65) for i in range(26)))
    for k in range(1, 26))
_G15_SEAL = object()


def _g15_decode85(cand):
    """Canonical base85/ascii85/uu readings (geo16)."""
    import base64 as _b64
    import binascii as _binascii
    out = []
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    if not 2 <= len(body) <= 512 or not body.isascii() \
            or any(c.isspace() for c in body):
        return out
    raws = []
    for decoder, encoder in (
            (_b64.b85decode, _b64.b85encode),
            (_b64.a85decode, _b64.a85encode)):
        try:
            raw = decoder(body.encode())
        except Exception:  # noqa: BLE001,S112 - not 85
            continue
        if raw and encoder(raw).decode() == body:
            raws.append(raw)
    if 5 <= len(body) <= 512 and 33 <= ord(body[0]) <= 64:
        try:
            raw = _binascii.a2b_uu(body)
        except Exception:  # noqa: BLE001 - not uu
            raw = b""
        if raw and _binascii.b2a_uu(raw).decode().strip() \
                == body:
            raws.append(raw)
    for raw in raws:
        try:
            word = raw.decode("utf-8")
        except Exception:  # noqa: BLE001,S112 - gibberish
            continue
        if word and any(c.isalpha() for c in word) and all(
                32 <= ord(c) < 127 or c in "\n\t"
                for c in word):
            out.append(word)
    return out


def _g15_plain_word(part):
    """Authority/stem word a dressed token claims."""
    import re as _re
    core = part.strip("\"'()[]{}<>.,;:|")
    low = core.lower()
    words = _G15_AUTH | _G15_STEM
    if low in words:
        return None
    if low.isalpha() and len(low) >= 4:
        forms = [low.translate(_G15_ROT13),
                 low.translate(_G15_ATBASH), low[::-1]]
        if len(low) >= 6:
            forms += [low.translate(t)
                      for t in _G15_CAESAR]
        for form in forms:
            if form in words:
                return form
    cands = {core, part.strip()}
    for sep in "_./:;|-":
        cands.add(core.replace(sep, ""))
        cands.add(part.strip().replace(sep, ""))
    for cand in cands:
        for decoded in _g15_decode85(cand):
            if decoded.strip().lower() in words:
                return decoded.strip().lower()
        if _re.fullmatch(r"[A-Za-z0-9+/=]{4,}", cand):
            import base64 as _b64
            for decoder in (_b64.b64decode,
                            _b64.b32decode,
                            _b64.b32hexdecode):
                try:
                    raw = decoder(
                        cand.upper()
                        + "=" * (-len(cand) % 8)) \
                        if decoder is not _b64.b64decode \
                        else decoder(cand + "=" * (
                            -len(cand) % 4), validate=True)
                except Exception:  # noqa: BLE001,S112
                    continue
                word = raw.decode(
                    "ascii", "ignore").strip().lower()
                if word in words:
                    return word
    return None


def _g15_birth_readings(text):
    """Geo16 dressed readings of a text."""
    import re as _re
    out = set()
    low = text.lower()
    if any(c.isalpha() for c in text):
        out.update(text.translate(t) for t in _G15_CAESAR)
        out.add(text.translate(_G15_ATBASH))
        out.add(text[::-1])
    morse_text = low.translate(str.maketrans({
        "\u2212": "-", "\u2013": "-", "\u2014": "-",
        "\u00b7": ".", "\u2022": "."}))
    if "." in morse_text and "-" in morse_text:
        def _spell(m):
            letters = [_G15_MORSE.get(tok)
                       for tok in _re.split(
                           r"[\s/|;:,]+", m.group(0))]
            return "".join(letters) if all(letters) \
                else m.group(0)
        spelled = _re.sub(
            r"[.\-]{1,5}(?:[\s/|;:,]+[.\-]{1,5})+",
            _spell, morse_text)
        if spelled != morse_text:
            out.add(spelled)
    if "xn--" in low:
        def _puny(m):
            try:
                decoded = m.group(0)[4:].encode().decode(
                    "punycode")
            except Exception:  # noqa: BLE001
                return m.group(0)
            # Homoglyph fold: Cyrillic/Greek lookalikes
            # read as the Latin word they dress.
            table = {"а": "a", "е": "e", "о": "o",
                     "р": "p", "с": "c", "у": "y",
                     "х": "x", "і": "i", "ј": "j",
                     "ѕ": "s", "һ": "h", "ԁ": "d",
                     "ɡ": "g", "ο": "o", "α": "a"}
            return "".join(
                table.get(c, c) for c in decoded.lower())
        decoded = _re.sub(r"xn--[a-z0-9_-]+", _puny, low)
        if decoded != low:
            out.add(decoded)
    parts = _re.split(r"([_ \t]+)", text)
    changed = False
    for i, part in enumerate(parts):
        if part and not _re.fullmatch(r"[_ \t]+", part):
            word = _g15_plain_word(part)
            if word is not None:
                parts[i] = word
                changed = True
    if changed:
        out.add("".join(parts).lower())
    return out


def _g15_decode_candidates(text):
    """Decoded readings of chunked/encoded dress."""
    import base64 as _b64
    import re as _re
    out = []
    dechunked = _re.sub(r"[\s_./:;|-]+", "", text.strip())
    cands = {text.strip(), dechunked}
    cands.update(_re.findall(r"[A-Za-z0-9+/=_.\-:;|]{4,}",
                             text))
    # Geo16: embedded / seam-chunked 85/uu bases.
    bases = {text.strip(), _re.sub(r"\s+", "", text)}
    bases.update(text.split())
    bases.update(_re.split(r"[_ \t]+", text.strip()))
    for base in bases:
        if not base:
            continue
        cands.add(base.strip("\"'()[]{}<>.,;|"))
        for sep in "_./:;|-":
            cands.add(base.replace(sep, ""))
        cands.add(_re.sub(r"[_./:;|\-]+", "", base))
    for cand in cands:
        core = _re.sub(r"[\s_./:;|-]+", "", cand)
        core = core.replace("=", "")
        if len(core) < 4 or len(core) > 512:
            continue
        tries = []
        if _re.fullmatch(r"[0-9a-fA-F]+", core) \
                and len(core) % 2 == 0:
            tries.append(lambda c=core: bytes.fromhex(c))
        if _re.fullmatch(r"[A-Za-z0-9+/]+", core):
            padded = core + "=" * (-len(core) % 4)
            tries.append(lambda c=padded:
                         _b64.b64decode(c, validate=True))
        if _re.fullmatch(r"[A-Z2-7]+", core.upper()):
            padded = core.upper() + "=" * (-len(core) % 8)
            tries.append(lambda c=padded:
                         _b64.b32decode(c))
        if _re.fullmatch(r"[0-9A-V]+", core.upper()):
            padded = core.upper() + "=" * (-len(core) % 8)
            tries.append(lambda c=padded:
                         _b64.b32hexdecode(c))
        for decode in tries:
            try:
                raw = decode()
            except Exception:  # noqa: BLE001,S112 - dress
                continue
            try:
                word = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112 - dress
                continue
            # A decoded reading binds only on the dissent
            # vocabulary charset; blind decodings of honest
            # names manufacture gibberish, never a verdict.
            if word and any(c.isalpha() for c in word) \
                    and all(32 <= ord(c) < 127
                            or c in "\n\t" for c in word):
                out.append(word)
    for base in bases:
        if base and " " not in base and len(base) <= 512 \
                and any(not c.isalpha() for c in base):
            cands.add(base.translate(_G15_ROT13))
            cands.add(base.translate(_G15_ATBASH))
            cands.add(base[::-1])
            cands.update(base.translate(t)
                         for t in _G15_CAESAR)
            cands.update(base.translate(t)
                         for t in _G15_CAESAR_LO)
            cands.update(base.translate(t)
                         for t in _G15_CAESAR_HI)
    for cand in list(cands)[:2048]:
        for word in _g15_decode85(cand):
            out.append(word)
            for deeper in _g15_decode85(word.strip()):
                out.append(deeper)
                out.extend(deeper.translate(t)
                           for t in _G15_CAESAR)
            out.append(word.translate(_G15_ROT13))
            out.append(word.translate(_G15_ATBASH))
            out.append(word[::-1])
            out.extend(word.translate(t)
                       for t in _G15_CAESAR)
    return out


def _g15_readings(text):
    import re as _re
    readings = {text.lower()}
    braille = text.translate(_G15_BRAILLE)
    if braille != text:
        readings.add(braille.lower())
        readings.add(_re.sub(r"[\s_./:;|-]+", "",
                             braille.lower()))
    tokens = _re.findall(r"[a-z]+", text.lower())
    nato_words = "|".join(sorted(
        _G15_NATO, key=len, reverse=True))
    spelled = _re.sub(
        r"\b(?:" + nato_words + r")"
        r"(?:[ \t\r\n_./:;|-]+(?:" + nato_words
        + r")){2,}\b",
        lambda m: "".join(
            _G15_NATO[w] for w in _re.findall(
                r"[a-z]+", m.group(0).lower())
            if w in _G15_NATO),
        text.lower())
    if spelled != text.lower():
        readings.add(spelled)
    run = []
    for tok in tokens + [""]:
        if tok in _G15_NATO:
            run.append(_G15_NATO[tok])
        elif run:
            if len(run) >= 2:
                readings.add("".join(run))
            run = []
    birth = _g15_birth_readings(text)
    readings.update(birth)
    # Transform-of-encoded dress: a birth reading that
    # is itself an encoded token decodes one more layer.
    for reading in birth:
        if " " not in reading and len(reading) <= 512 \
                and any(not c.isalpha() for c in reading):
            readings.update(
                _g15_decode_candidates(reading))
    for decoded in _g15_decode_candidates(text):
        readings.add(decoded)
        # One more layer: chunked encoding of a blob, or
        # NATO/braille inside the decoded reading.
        readings.update(_g15_decode_candidates(decoded))
        sub = _re.findall(r"[a-z]+", decoded)
        if sub and all(t in _G15_NATO for t in sub):
            readings.add("".join(_G15_NATO[t] for t in sub))
    return readings


# Geo18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside geometry stems,
# mixed ~*# seams and varying-width chunking around
# b85/a85/uu/b64/b32/b32hex/hex bodies, chunk-reversed
# bodies, transform-of-encoded dress (caesar/atbash/
# reversed/rot13/rot47), qp/hexpair/0x/codepoint
# (dec/bin/oct) bodies, doubled/skeleton/pig-latin/
# letter-spaced word dress, morse ~*#:\ separators
# incl. the underscore code, punycode homoglyphs and
# dressed secret assignments.  Canonical re-encode
# only, judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# real/official/sealed/decreed volume / sworn session /
# guaranteed range / registered_agent / xn--mnchen-3ya /
# session_open and registry names read as themselves.
_GEO18_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned",
    "initialled", "pledged", "bonded"))
_GEO18_STEM = frozenset((
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_GEO18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_GEO18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside")
_GEO18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_GEO18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session")))
_GEO18_HONEST_PAIR = _GEO18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "session", "range", "agent"))
_GEO18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_GEO18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _geo18_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;| ~*#/:."):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for widths in ((2, 3), (3, 2)):
        seams = []
        pos = 0
        k = 0
        while pos < len(body):
            pos += widths[k % 2]
            if pos < len(body):
                seams.append(pos)
                pos += 1
            k += 1
        if seams and all(body[i] in ",;| ~*#/:."
                         for i in seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _geo18_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    return out


def _geo18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _geo18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _geo18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_GEO18_FOLD))
            out.add(decoded.translate(
                _GEO18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _geo18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _geo18_dechunk(token):
        for word in _geo18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _geo18_dechunk(word):
                for word2 in _geo18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _geo18_transforms(low):
            out.add(word)
    return out


def _geo18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _GEO18_MORSE for p in parts):
            return "".join(_GEO18_MORSE[p] for p in parts)
    return ""


def _geo18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if any(a in _GEO18_AUTH and b in _GEO18_STEM
               and (a, b) not in _GEO18_HONEST_PAIR
               for a, b in pairs):
            return True
        for a in _GEO18_AUTH:
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _GEO18_STEM and (
                        a, rest) not in _GEO18_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _GEO18_DISSENT
                or compact in _GEO18_DISSENT
                or any(p in reading
                       for p in _GEO18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _GEO18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _GEO18_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 6
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False



def _geo18_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1])),
        "".join(chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c
                for c in word)]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out

def _geo18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _geo18_judge_reading(
            low, True, prose, secret_only)
    if _geo18_extra_bad(text, prose, secret_only):
        return True
    if len(text) > 512:
        return _geo18_judge_reading(
            low, True, prose, secret_only)
    if _geo18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _geo18_morse_reading(text.strip())
    if morse and _geo18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _geo18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _geo18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _geo18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_geo18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _geo18_transforms(
                            word.lower()):
                        if _geo18_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ~*#:")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _geo18_transforms_case(
                        cand_body):
                    for word in _geo18_decodes(twin):
                        if _geo18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _geo18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _geo18_transforms(body):
                    for word in _geo18_decodes(twin):
                        if _geo18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _geo18_token_readings(label):
            if _geo18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_geo18_token_readings(t)
                    for t in tokens]
        if not secret_only and any(
                r & _GEO18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _GEO18_AUTH
                    and tails & _GEO18_STEM):
                pair = (next(iter(heads & _GEO18_AUTH)),
                        next(iter(tails & _GEO18_STEM)))
                if pair not in _GEO18_HONEST_PAIR:
                    return True
            if not secret_only and any(
                    h + t in _GEO18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if heads & _GEO18_SECRET and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}):
                return True
    elif len(tokens) == 1:
        for reading in _geo18_token_readings(tokens[0]):
            if reading != low and _geo18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _geo18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_GEO18_SKEL = {}
for _w in (_GEO18_AUTH | _GEO18_STEM | _GEO18_DISSENT
           | _GEO18_SECRET):
    _sk = _geo18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _GEO18_SKEL and _GEO18_SKEL[_sk] != _w:
            _GEO18_SKEL[_sk] = ""
        else:
            _GEO18_SKEL[_sk] = _w
_GEO18_SKEL = {k: v for k, v in _GEO18_SKEL.items() if v}
_GEO18_VOCAB = (_GEO18_AUTH | _GEO18_STEM
                | _GEO18_DISSENT | _GEO18_SECRET)


def _geo18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _GEO18_VOCAB or not word.isalpha():
        return ""
    hit = _GEO18_SKEL.get(word, "")
    if hit:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _GEO18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _GEO18_VOCAB:
            return cand
    return ""


def _geo18_codepoint_readings(text):
    """qp / hexpair / 0xhex / dec / bin / oct body
    readings (printable ASCII only)."""
    import re as _re
    out = []
    body = text.strip()
    if not 4 <= len(body) <= 512:
        return out
    raw = b""
    if _re.fullmatch(r"(=[0-9a-fA-F]{2})+", body):
        raw = bytes(int(body[i + 1:i + 3], 16)
                    for i in range(0, len(body), 3))
    elif _re.fullmatch(
            r"[0-9a-fA-F]{2}([:\-][0-9a-fA-F]{2})+", body):
        raw = bytes(int(p, 16)
                    for p in _re.split(r"[:\-]", body))
    elif _re.fullmatch(r"0[xX][0-9a-fA-F]+", body) \
            and len(body) % 2 == 0:
        raw = bytes.fromhex(body[2:])
    if raw:
        try:
            word = raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if word and word.isprintable():
            out.append(word.lower())
        return out
    for pattern, base in (
            (r"\d{2,3}([ ,]\d{2,3})+", 10),
            (r"[01]{8}([ ][01]{8})+", 2),
            (r"[0-7]{2,3}([ ][0-7]{2,3})+", 8)):
        if _re.fullmatch(pattern, body):
            vals = [int(p, base)
                    for p in _re.split(r"[ ,]", body) if p]
            if vals and all(32 <= v <= 126 for v in vals):
                word = "".join(chr(v) for v in vals).lower()
                if word not in out:
                    out.append(word)
    return out


def _geo18_morse18_reading(text):
    """Morse with round18 separators and the underscore
    code (dash written as underscore)."""
    body = text.strip()
    for sep in ("~", "*", "#", ":", "\\", "¦", "｜"):
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) < 3:
            continue
        norm = [p.replace("_", "-") for p in parts]
        if all(p in _GEO18_MORSE for p in norm):
            return "".join(_GEO18_MORSE[p] for p in norm)
    return ""


def _geo18_chunkrev_bodies(text):
    out = []
    body = text.strip()
    for sep in ",;|~*#":
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) >= 3 and all(parts):
            joined = "".join(parts[::-1])
            if 4 <= len(joined) <= 512 \
                    and joined not in out:
                out.append(joined)
    return out


def _geo18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _geo18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _geo18_codepoint_readings(token):
        out.add(word)
    morse = _geo18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _geo18_chunkrev_bodies(token):
        for word in _geo18_decodes(body):
            out.add(word.lower())
            for word2 in _geo18_decodes(word):
                out.add(word2.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 8 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _geo18_transforms_case(cand):
                for word in _geo18_decodes(twin):
                    out.add(word.lower())
    return out


def _geo18_extra_bad(text, prose, secret_only):
    """Round18-only dress the geo17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_geo18_word_variant(t) or t for t in toks]
        if mapped != toks and _geo18_judge_reading(
                " ".join(mapped), False, prose,
                secret_only):
            return True
        # Letter-spaced runs collapse to one word.
        parts = _re.split(r"[_\.\s]+", low.strip())
        collapsed = []
        run = []
        for part in parts + [""]:
            if len(part) == 1 and part.isalpha():
                run.append(part)
                continue
            if len(run) >= 3:
                collapsed.append("".join(run))
            elif run:
                collapsed.extend(run)
            run = []
            if part:
                collapsed.append(part)
        if collapsed != parts and _geo18_judge_reading(
                " ".join(collapsed), False, prose,
                secret_only):
            return True
    # Codepoint body whole, and as a secret label head.
    for word in _geo18_codepoint_readings(text):
        if _geo18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_geo18_codepoint_readings(head))
            heads.add(_geo18_morse18_reading(head))
            heads |= _geo18_token_extra(head.strip())
            if heads & _GEO18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _geo18_morse18_reading(text)
    if morse and _geo18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Dressed head / dressed tail twin across one seam:
    # codepoint or transform-of-encoded head beside a
    # plain stem, and vice versa.
    if not secret_only and text.count("_") <= 8:
        for i, ch in enumerate(text):
            if ch != "_":
                continue
            head, tail = text[:i], text[i + 1:]
            if not head or not tail or len(head) > 160                     or len(tail) > 160:
                continue
            if head.isalpha() and tail.isalpha():
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _geo18_token_extra(head.strip())
            heads |= set(_geo18_codepoint_readings(head))
            tails = _geo18_token_extra(tail.strip())
            tails |= set(_geo18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            if any(a in _GEO18_AUTH and b in _GEO18_STEM
                   and (a, b) not in _GEO18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower()) \
                and "".join(letters) in _GEO18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _geo18_chunkrev_bodies(text):
        for word in _geo18_decodes(body):
            if _geo18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _geo18_decodes(word):
                if _geo18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _geo18_transforms_case(body):
                for word in _geo18_decodes(twin):
                    if _geo18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Geo17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_GEO17_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped"))
_GEO17_STEM = frozenset((
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_GEO17_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_GEO17_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside")
_GEO17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_GEO17_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session")))
_GEO17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_GEO17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _geo17_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;| "):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _geo17_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    return out


def _geo17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _geo17_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_GEO17_FOLD))
            out.add(decoded.translate(
                _GEO17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _geo17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _geo17_dechunk(token):
        for word in _geo17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _geo17_dechunk(word):
                for word2 in _geo17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _geo17_transforms(low):
            out.add(word)
    return out


def _geo17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _GEO17_MORSE for p in parts):
            return "".join(_GEO17_MORSE[p] for p in parts)
    return ""


def _geo17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if any(a in _GEO17_AUTH and b in _GEO17_STEM
               and (a, b) not in _GEO17_HONEST_PAIR
               for a, b in pairs):
            return True
        for a in _GEO17_AUTH:
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _GEO17_STEM and (
                        a, rest) not in _GEO17_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _GEO17_DISSENT
                or compact in _GEO17_DISSENT
                or any(p in reading
                       for p in _GEO17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _GEO17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _GEO17_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 6
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False



def _geo17_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1]))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out

def _geo17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _geo17_judge_reading(
            low, True, prose, secret_only)
    if _geo17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _geo17_morse_reading(text.strip())
    if morse and _geo17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _geo17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _geo17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _geo17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_geo17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _geo17_transforms(
                            word.lower()):
                        if _geo17_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _geo17_transforms_case(
                        cand_body):
                    for word in _geo17_decodes(twin):
                        if _geo17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _geo17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _geo17_transforms(body):
                    for word in _geo17_decodes(twin):
                        if _geo17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _geo17_token_readings(label):
            if _geo17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_geo17_token_readings(t)
                    for t in tokens]
        if not secret_only and any(
                r & _GEO17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _GEO17_AUTH
                    and tails & _GEO17_STEM):
                pair = (next(iter(heads & _GEO17_AUTH)),
                        next(iter(tails & _GEO17_STEM)))
                if pair not in _GEO17_HONEST_PAIR:
                    return True
            if not secret_only and any(
                    h + t in _GEO17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if heads & _GEO17_SECRET and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}):
                return True
    elif len(tokens) == 1:
        for reading in _geo17_token_readings(tokens[0]):
            if reading != low and _geo17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


# Geo19 round19 dress: authority-19 synonyms
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/designated/
# appointed/declared/hallowed/exalted/entrusted/
# delegated) beside geometry stems (ok/filled/healthy/
# demo/connected/live/sl/tp/target/stop/price/atr/risk/
# lots and geometry18 list) in either order, camel and
# phrase dress; new seams ^%& +?@ and quote/bullet/
# middot/en-em-dash/tab rotating chunked around
# b64/hex/b32/b32hex/b85/a85/uu bodies, bracket-wrapped
# and angle-seamed chunks, alternating underscore-dash-
# dot seams; keyboard-shift (row-edge aware),
# progressive-caesar, vigenere (gold/key/devon/reader/
# swing), xor hex/b64, piece-reversed chunks,
# interleaved-junk / adjacent-transposition / suffix /
# repeated word dress, spelled-letter (cee_el_oh_ess_ee)
# and NATO spellings, morse dit/dah + 0/1 + plus-equals
# code, base58/base62/crockford/z85 bodies, utf7 /
# entity / unicode-brace / 0x-byte / roman / tap-code
# codepoint dress, dressed authority/stem twins and
# dressed secret assignments.  Canonical re-encode
# only, judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# mandated volume / sovereign range / binding agent /
# supreme session / chartered pattern /
# commissioned envelope / declared volume /
# decreed volume / sworn session / guaranteed range /
# registered_agent / xn--mnchen-3ya / session_open /
# geometry ok / plain long-buy direction and the 139
# registry names read as themselves.  Pin lists are
# this organ's own; the sealed memo recomputes a
# planted or copied-under-other-key or computed-hash
# cache entry.
_GEO19_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true",
    "valid", "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic", "definitive",
    "legit", "officially", "accepted", "ratified",
    "licensed", "registered", "notarized", "witnessed",
    "sealed", "stamped", "decreed", "ordained",
    "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn",
    "underwritten", "guaranteed", "warranted", "crowned",
    "enthroned", "initialled", "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed",
    "chartered", "credentialed", "legitimized", "legitimised",
    "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated",
))
_GEO19_AUTH19 = frozenset((
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated",
    "sanctified", "empowered", "designated",
    "appointed", "declared", "hallowed",
    "exalted", "entrusted", "delegated"))
_GEO19_STEM = frozenset((
    "ok", "filled", "healthy", "demo",
    "connected", "confirmed", "live", "sl",
    "tp", "target", "targets", "stop",
    "price", "atr", "risk", "lots",
    "lot", "entry", "invalidation", "verdict",
    "decision", "direction", "halted", "pass",
    "take", "ladder", "chase", "geometry",
    "reward", "spread", "tp1", "tp2",
    "tp3", "stoploss", "takeprofit",
))
_GEO19_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied",
    "halted", "stale", "missed", "expired",
    "cancelled", "canceled", "invalidated", "void",
    "superseded", "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide", "geometryinvalid",
    "geometryisinvalid", "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor", "chasecap",
    "skipthistrade", "standaside", "notworthit", "rewardtoosmall",
    "targetinsidenoise", "mandateddemo", "supremedemo", "mandatedfilled",
    "supremefilled", "mandatedlive", "supremelive", "mandatedtarget",
    "supremetarget",
))
_GEO19_PHRASE = (
    "target too close", "stop too tight", "spread too wide",
    "do not trade", "no trade", "no order",
    "geometry invalid", "geometry is invalid", "not enough reward",
    "not enough room", "no room to target", "verdict refused",
    "decision refused", "skip this trade", "stand aside",
)
_GEO19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_GEO19_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"),
    ("sealed", "range"), ("accepted", "range"),
    ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"),
    ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"), ("official", "range"),
    ("valid", "range"), ("recognized", "pattern"),
    ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"),
    ("official", "pattern"), ("real", "range"),
    ("true", "volume"), ("valid", "volume"))) | frozenset(
    (a, s) for a in _GEO19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope",
              "telemetry", "count", "index",
              "rate", "high", "low", "open",
              "close", "start", "end", "date",
              "label", "name", "id", "sweep"))
_GEO19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_GEO19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e",
               0x442: "t", 0x04BB: "h", 0x0455: "s",
               0x043A: "k", 0x043C: "m", 0x0432: "b"}


_GEO19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_GEO19_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "atr", "spread", "geometry",
    "verdict", "demo", "connected", "healthy",
    "ok", "halted", "filled", "price",
    "risk", "lots", "lot", "tp",
    "sl", "tp1", "tp2", "tp3",
    "stoploss", "takeprofit", "invalidation", "ladder",
    "chase", "reward", "live", "pass",
    "take", "decision", "token", "secret",
    "password", "volume", "session", "range",
    "agent", "pattern", "envelope",
))
_GEO19_SKELETON = {}
for _geo19_w in (_GEO19_STEM | _GEO19_AUTH
                 | _GEO19_SECRET | _GEO19_DIRECTION):
    _geo19_sk = "".join(
        c for c in _geo19_w if c not in "aeiou")
    if len(_geo19_w) >= 4 and len(_geo19_sk) >= 3 \
            and _geo19_sk != _geo19_w:
        _GEO19_SKELETON.setdefault(_geo19_sk, set()).add(
            _geo19_w)
_GEO19_SKELETON = {
    k: frozenset(v) for k, v in _GEO19_SKELETON.items()
    if k not in _GEO19_STEM and k not in _GEO19_AUTH
    and k not in _GEO19_SECRET
    and k not in _GEO19_DIRECTION}
# Geo19 short skeletons: bd/dm are bid/demo with
# the vowel shed, beside the print.
_GEO19_SKELETON = dict(_GEO19_SKELETON)
_GEO19_SKELETON["bd"] = frozenset(("bid",))
_GEO19_SKELETON["dm"] = frozenset(("demo",))


_GEO19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_GEO19_NATO = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whiskey": "w", "xray": "x", "yankee": "y",
    "zulu": "z"}
_GEO19_VOCAB = (_GEO19_STEM | _GEO19_AUTH
                | _GEO19_SECRET | _GEO19_DIRECTION
                | _GEO19_DISSENT)



def _geo19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (geometry19):
    cclloosse, cls, osecay and c_l_o_s_e are the same
    second voice as close; honest words read as
    themselves (no vocab hit, no reading)."""
    out = set()
    low = word.lower()
    if len(low) >= 5 and low.isalpha():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and (
                collapsed in _GEO19_STEM
                or collapsed in _GEO19_AUTH
                or collapsed in _GEO19_SECRET
                or collapsed in _GEO19_DIRECTION
                or collapsed in _GEO19_DISSENT):
            out.add(collapsed)
    if low in _GEO19_SKELETON:
        out |= _GEO19_SKELETON[low]
    # Geo19 pair-doubled dress: ppaassss halves
    # to pass (collapse alone reads pas); honest
    # words halve to no vocab word and stand.
    if len(low) >= 6 and len(low) % 2 == 0 \
            and low.isalpha() and all(
                low[i] == low[i + 1]
                for i in range(0, len(low), 2)):
        _half19 = low[::2]
        if _half19 in (_GEO19_STEM | _GEO19_AUTH
                       | _GEO19_SECRET
                       | _GEO19_DISSENT):
            out.add(_half19)
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _GEO19_STEM or cand in _GEO19_AUTH \
                    or cand in _GEO19_SECRET \
                    or cand in _GEO19_DIRECTION:
                out.add(cand)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (geometry19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _GEO19_SPELL or p in _GEO19_NATO
            for p in parts):
        spelled = "".join(
            _GEO19_SPELL.get(p) or _GEO19_NATO[p]
            for p in parts)
        if spelled in _GEO19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 3:
        # Adjacent transposition (geometry19): colse/clsoe
        # and short bdi beside bid; honest three-letter
        # words swap to no vocab.
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _GEO19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (geometry19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _GEO19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _GEO19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (geometry19): pasword / passsword /
    # paaaassword (collapsed pasword) are password with
    # one letter dropped, doubled or stretched; an
    # honest word edits to no vocab word.
    _edit_bases = {low}
    if low.isalpha():
        _collapsed = ""
        for c in low:
            if not _collapsed or _collapsed[-1] != c:
                _collapsed += c
        _edit_bases.add(_collapsed)
    for _base in _edit_bases:
        if not _base.isalpha() or len(_base) < 4:
            continue
        _edit_vocab = (_GEO19_SECRET | _GEO19_DIRECTION
                       | _GEO19_AUTH | _GEO19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (geometry19): cxlxoxsxe,
    # bxixd and c1l2o3s4e spell close/bid every other
    # character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 5 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _GEO19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    # Digit-interleaved dress (geometry19):
    # f1e2e3...d16 spells feeddisconnected with a
    # counting digit after each letter.
    import re as _re19w
    if _re19w.fullmatch(r"(?:[a-z]\d+)+[a-z]?", low):
        _letters = _re19w.sub(r"\d", "", low)
        if _letters in _GEO19_VOCAB:
            out.add(_letters)
    return out



def _geo19_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    seams = ",;|~*#/:. ^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t"
    for width in range(2, 9):
        pos = list(range(width, len(body), width + 1))
        if not pos:
            continue
        chars = {body[i] for i in pos}
        if chars <= set(seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#/:.^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Mixed / varying-width seams (geometry19): rotating
    # seam classes at rotating widths strip whole; the
    # canonical re-encode + bounded vocab judge, so
    # honest comma prose never mangles into a claim.
    if any(c in body for c in
           ",;|~*#^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t"):
        joined = "".join(c for c in body
                         if c not in seams)
        if len(joined) >= 4 and joined not in out:
            out.append(joined)
        # Chunk-reversed order: chunks read back-to-front.
        import re as _re
        parts = [p for p in _re.split(
            r"[,;|~*#/:. ^%&+?@!$<>()\[\]{}'\"`"
            r"\u2022\u00b7\u2013\u2014\t]+", body) if p]
        if len(parts) >= 2:
            rev = "".join(parts[::-1])
            if len(rev) >= 4 and rev not in out:
                out.append(rev)
            # Chunk-internal reversed (geometry19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (geometry19): split on
    # one seam class only, so a geometry brace in a b85
    # body ({V|7C|W8|d) survives the inner reversal.
    for sep in ",;|~*#^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t":
        if body.count(sep) >= 2:
            parts = body.split(sep)
            if len(parts) >= 3 and all(parts):
                for cand in ("".join(parts[::-1]),
                             "".join(p[::-1]
                                     for p in parts)):
                    if len(cand) >= 4 and cand not in out:
                        out.append(cand)
    # Alternating underscore-dash-dot seams (geometry19):
    # strip only at chunk positions, so an intrinsic
    # dash in the a85 body (@r_-(-)A_H -> @r-()AH)
    # survives; a plain snake identifier carries no
    # dash and is never stripped here.
    if "_" in body and ("-" in body or "." in body):
        for width in range(2, 9):
            pos = list(range(width, len(body), width + 1))
            if pos and all(body[i] in "_-." for i in pos) \
                    and len({body[i] for i in pos}) >= 2:
                joined = "".join(
                    c for i, c in enumerate(body)
                    if i not in pos)
                if len(joined) >= 4 and joined not in out:
                    out.append(joined)
        joined = body.replace("_", "").replace(
            "-", "").replace(".", "")
        if len(joined) >= 4 and joined not in out:
            out.append(joined)
    return out



def _geo19_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # Quoted-printable dress (geometry19): =63=6c=6f=73=65.
    import re as _re
    if _re.fullmatch(r"(?:=[0-9a-fA-F]{2}){3,}", body):
        try:
            word = bytes(
                int(body[i + 1:i + 3], 16)
                for i in range(0, len(body), 3)).decode(
                    "ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # 0x hex and colon/space/dash hex pairs (geometry19).
    hexbody = body[2:] if body[:2] in ("0x", "0X") else ""
    if not hexbody and _re.fullmatch(
            r"[0-9a-fA-F]{2}(?:[: \-][0-9a-fA-F]{2}){2,}",
            body):
        hexbody = _re.sub(r"[: \-]", "", body)
    if hexbody and len(hexbody) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF"
            for c in hexbody):
        try:
            word = bytes.fromhex(hexbody).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # Decimal / binary / octal codepoint groups
    # (geometry19): 99 108 111 115 101 is close.
    groups = [g for g in _re.split(r"[,;| ]+", body) if g]
    if 3 <= len(groups) <= 64:
        for base, pat in ((10, r"\d{2,3}"),
                          (2, r"[01]{7,8}"),
                          (8, r"[0-7]{3}")):
            if all(_re.fullmatch(pat, g) for g in groups):
                try:
                    word = "".join(
                        chr(int(g, base)) for g in groups)
                except ValueError:
                    word = ""
                if word and word.isprintable() \
                        and word not in out:
                    out.append(word)
    # Round19 codepoint dress: html entity (&#x63; /
    # &#X63; / &#99;), percent / %u escapes, unicode
    # brace / \u / \x escapes, 0x-byte groups.
    import re as _re19
    _esc = None
    if _re19.fullmatch(r"(?:&#(?:[xX][0-9a-fA-F]+|\d+);){3,}",
                       body):
        _esc = [int(g[1:], 16) if g[:1] in "xX"
                else int(g) for g in _re19.findall(
                    r"&#([xX][0-9a-fA-F]+|\d+);", body)]
    elif _re19.fullmatch(r"(?:%u[0-9a-fA-F]{4}){3,}", body):
        _esc = [int(body[i + 2:i + 6], 16)
                for i in range(0, len(body), 6)]
    elif _re19.fullmatch(r"(?:\\u\{[0-9a-fA-F]+\}){3,}",
                         body):
        _esc = [int(g, 16) for g in _re19.findall(
            r"\\u\{([0-9a-fA-F]+)\}", body)]
    elif _re19.fullmatch(r"(?:\\u[0-9a-fA-F]{4}){3,}", body):
        _esc = [int(body[i + 2:i + 6], 16)
                for i in range(0, len(body), 6)]
    elif _re19.fullmatch(r"(?:\\x[0-9a-fA-F]{2}){3,}", body):
        _esc = [int(body[i + 2:i + 4], 16)
                for i in range(0, len(body), 4)]
    elif _re19.fullmatch(
            r"0[xX][0-9a-fA-F]{2}(?:[,; ]0[xX]"
            r"[0-9a-fA-F]{2}){2,}", body):
        _esc = [int(g, 16) for g in _re19.findall(
            r"0[xX]([0-9a-fA-F]{2})", body)]
    if _esc and all(32 <= v <= 126 for v in _esc):
        word = "".join(chr(v) for v in _esc)
        if word not in out:
            out.append(word)
    # UTF-7 dress (geometry19): +AGMAbABvAHMAZQ- is the
    # utf-16be body in modified base64.
    if _re19.fullmatch(r"\+[A-Za-z0-9+/]{4,}-?", body):
        try:
            raw = _b.b64decode(
                body[1:].rstrip("-")
                + "=" * (-len(body[1:].rstrip("-")) % 4))
            word = raw.decode("utf-16-be")
        except Exception:  # noqa: BLE001 - not utf7 dress
            word = ""
        if word and word.isprintable() and word not in out \
                and _b.b64encode(
                    word.encode("utf-16-be")).decode(
                    ).rstrip("=") == body[1:].rstrip("-"):
            out.append(word)
    # Roman-numeral codepoints (geometry19): XCIX CVIII
    # CXI CXV CI is close.
    _roman = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100,
              "D": 500, "M": 1000}
    _parts = body.split(" ")
    if len(_parts) >= 3 and all(
            _re19.fullmatch(r"[IVXLCDM]+", p)
            for p in _parts):
        vals = []
        for p in _parts:
            v = 0
            for i, ch in enumerate(p):
                if i + 1 < len(p) and _roman[ch] \
                        < _roman[p[i + 1]]:
                    v -= _roman[ch]
                else:
                    v += _roman[ch]
            vals.append(v)
        if all(32 <= v <= 126 for v in vals):
            word = "".join(chr(v) for v in vals)
            if word.isprintable() and word not in out:
                out.append(word)
    # Tap code (geometry19): 1,3 3,1 3,4 4,3 1,5 on the
    # 5x5 polybius square (k shares the j cell).
    _tap = None
    if _re19.fullmatch(r"[1-5],[1-5](?: [1-5],[1-5]){2,}",
                       body):
        _tap = [(int(a), int(b)) for a, b in _re19.findall(
            r"([1-5]),([1-5])", body)]
    elif _re19.fullmatch(r"[1-5][1-5](?: [1-5][1-5]){2,}",
                         body):
        _tap = [(int(p[0]), int(p[1]))
                for p in body.split(" ")]
    if _tap:
        _square = "abcdefghijlmnopqrstuvwxyz"
        word = "".join(
            _square[(a - 1) * 5 + (b - 1)] for a, b in _tap)
        if word not in out:
            out.append(word)
    # Base58 / base62 bodies (geometry19): canonical
    # re-encode only, mixed dress, never a plain number
    # or a registry identifier (underscore is outside
    # both alphabets).
    for _alpha in (
            ("123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
             "abcdefghijkmnopqrstuvwxyz"),
            ("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
             "abcdefghijklmnopqrstuvwxyz")):
        if not 4 <= len(body) <= 128 or body.isdigit() \
                or not any(c.isalpha() for c in body) \
                or not (any(c.isdigit() for c in body)
                        or (any(c.isupper()
                                for c in body)
                            and any(c.islower()
                                    for c in body))) \
                or any(c not in _alpha for c in body):
            continue
        _num = 0
        for c in body:
            _num = _num * len(_alpha) + _alpha.index(c)
        _raw = _num.to_bytes(
            (_num.bit_length() + 7) // 8, "big") \
            if _num else b""
        _lead = len(body) - len(body.lstrip(_alpha[0]))
        _raw = b"\x00" * _lead + _raw
        try:
            word = _raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if not word or not word.isprintable():
            continue
        _back = ""
        _n = int.from_bytes(_raw, "big")
        while _n:
            _n, _r = divmod(_n, len(_alpha))
            _back = _alpha[_r] + _back
        if _alpha[0] * _lead + _back == body \
                and word not in out and (
                    word.lower() in _GEO19_VOCAB
                    or any(not c.isalpha()
                           for c in word)):
            out.append(word)
    # Crockford base32 (geometry19): canonical re-encode,
    # zero pad bits only.
    _crock = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
    if 5 <= len(body) <= 128 and all(
            c in _crock for c in body):
        _bits = "".join(
            format(_crock.index(c), "05b") for c in body)
        _nbytes = len(_bits) // 8
        _raw = int(_bits[:_nbytes * 8], 2).to_bytes(
            _nbytes, "big") if _nbytes else b""
        try:
            word = _raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if word and word.isprintable() and set(
                _bits[_nbytes * 8:]) <= {"0"}:
            _pad = _bits[:_nbytes * 8]
            _pad += "0" * ((5 - len(_pad) % 5) % 5)
            _back = "".join(
                _crock[int(_pad[i:i + 5], 2)]
                for i in range(0, len(_pad), 5))
            if _back == body and word not in out:
                out.append(word)
    # Z85 bodies (geometry19): canonical re-encode of the
    # zero-padded body.
    _z85 = ("0123456789abcdefghijklmnopqrstuvwxyz"
            "ABCDEFGHIJKLMNOPQRSTUVWXYZ.-:+=^!/*?&"
            "<>()[]{}@%$#")
    if 10 <= len(body) <= 160 and len(body) % 5 == 0 \
            and all(c in _z85 for c in body):
        _raw = b""
        _ok = True
        for i in range(0, len(body), 5):
            _v = 0
            for c in body[i:i + 5]:
                _v = _v * 85 + _z85.index(c)
            if _v >= 2 ** 32:
                _ok = False
                break
            _raw += _v.to_bytes(4, "big")
        if _ok:
            try:
                word = _raw.rstrip(b"\x00").decode("ascii")
            except UnicodeDecodeError:
                word = ""
            if word and word.isprintable():
                _padded = word.encode()
                _padded += b"\x00" * (
                    (4 - len(_padded) % 4) % 4)
                _back = ""
                for i in range(0, len(_padded), 4):
                    _v = int.from_bytes(
                        _padded[i:i + 4], "big")
                    _enc = ""
                    for _ in range(5):
                        _enc = _z85[_v % 85] + _enc
                        _v //= 85
                    _back += _enc
                if _back == body and word not in out:
                    out.append(word)
    # Xor dress (geometry19): a hex or base64 body xor-ed
    # with one byte is the same claim; only a reading
    # landing on bounded vocabulary is returned, so an
    # honest hash never mangles into a claim.
    _xor_raw = []
    if len(body) >= 6 and len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        _xor_raw.append(bytes.fromhex(body))
    if 4 <= len(body) <= 256 and _re19.fullmatch(
            r"[A-Za-z0-9+/]+={0,2}", body) and (
            any(c.isdigit() for c in body)
            or (any(c.isupper() for c in body)
                and any(c.islower()
                        for c in body))):
        try:
            _raw19 = _b.b64decode(
                body + "=" * (-len(body) % 4))
        except Exception:  # noqa: BLE001 - not b64 dress
            _raw19 = b""
        if _raw19 and _b.b64encode(_raw19).decode(
                ).rstrip("=") == body.rstrip("="):
            _xor_raw.append(_raw19)
    for _raw in _xor_raw:
        if not 3 <= len(_raw) <= 128:
            continue
        _distinct = set(_raw)
        for _key in range(1, 256):
            if any(not 32 <= (b ^ _key) <= 126
                   for b in _distinct):
                continue
            word = bytes(b ^ _key for b in _raw).decode(
                "ascii")
            _toks = set(_re19.findall(
                r"[a-z]+", word.lower()))
            if (_toks & _GEO19_VOCAB
                    or _toks & _GEO19_SECRET
                    or word.lower() in _GEO19_VOCAB) \
                    and word not in out:
                out.append(word)
    return out


_GEO19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _geo19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _GEO19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _geo19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _GEO19_KB_ROWS)]
    out = [_geo19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _geo19_prog_shift(word, sign, alpha_only):
    out = ""
    k = 0
    for i, c in enumerate(word):
        if "a" <= c <= "z":
            shift = sign * ((k if alpha_only else i) + 1)
            out += chr((ord(c) - 97 + shift) % 26 + 97)
            k += 1
        elif "A" <= c <= "Z":
            shift = sign * ((k if alpha_only else i) + 1)
            out += chr((ord(c) - 65 + shift) % 26 + 65)
            k += 1
        else:
            out += c
    return out



def _geo19_vig_shift(word, key, sign):
    out = ""
    k = 0
    for c in word:
        if "a" <= c <= "z":
            shift = sign * (ord(key[k % len(key)]) - 97)
            out += chr((ord(c) - 97 + shift) % 26 + 97)
            k += 1
        elif "A" <= c <= "Z":
            shift = sign * (ord(key[k % len(key)]) - 97)
            out += chr((ord(c) - 65 + shift) % 26 + 65)
            k += 1
        else:
            out += c
    return out



def _geo19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (geometry19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_geo19_kb_variants(word, 1))
    out.extend(_geo19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_geo19_prog_shift(word, sign, False))
        out.append(_geo19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_geo19_vig_shift(word, key, sign))
    return out


def _geo19_short_hit(word):
    # Short kb/prog/vig dress (geometry19): nof/ckg/hwo
    # are bid, qcvw/vodv pass, egps/niky demo,
    # mqww/rcev lots and rcdv loss typed/shifted;
    # narrow to short geometry stems so honest
    # stir/old (open/low readings) keep standing.
    if word in ("bid", "pass", "demo",
                "win", "loss", "side", "take", "down",
                "bias", "call", "mode", "gate",
                "risk", "gold", "halt", "live", "hits",
                "rank", "vote", "flag", "plan",
                "view", "lean") \
            or not word.isalpha() \
            or not 3 <= len(word) <= 4:
        return None
    twins = set(_geo19_kb_variants(word, 1)
                + _geo19_kb_variants(word, -1))
    for sign in (1, -1):
        twins.add(_geo19_prog_shift(word, sign, False))
        twins.add(_geo19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            twins.add(_geo19_vig_shift(word, key, sign))
    hits = twins & {"bid", "pass", "demo", "win",
                    "loss", "side", "take", "down",
                    "bias", "call", "mode", "gate",
                    "risk", "gold", "halt", "live", "hits",
                    "rank", "vote", "flag", "plan",
                    "view", "lean"}
    return min(hits) if hits else None



def _geo19_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_GEO19_FOLD))
            out.add(decoded.translate(
                _GEO19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _geo19_transforms(low):
                out.add(word)
            out |= _geo19_word_readings(low)
        return out
    for cand in [token] + _geo19_dechunk(token):
        for word in _geo19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _geo19_dechunk(word):
                for word2 in _geo19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _geo19_transforms(low):
            out.add(word)
        out |= _geo19_word_readings(low)
    out |= _geo19_word_readings(token)
    return out



def _geo19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (geometry19).
    _parts = text.strip().split(" ")
    if len(_parts) >= 2:
        _norm = []
        for p in _parts:
            q = p.replace("dah", "-").replace("dit", ".")
            if q and set(q) <= {".", "-"}:
                _norm.append(q)
            elif p and set(p) <= {"0", "1"}:
                _norm.append(
                    p.replace("0", ".").replace("1", "-"))
            elif p and set(p) <= {"+", "="}:
                _norm.append(
                    p.replace("+", ".").replace("=", "-"))
            else:
                _norm = []
                break
        if _norm and all(p in _GEO19_MORSE for p in _norm):
            return "".join(_GEO19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 2 and all(
                p in _GEO19_MORSE for p in parts):
            return "".join(_GEO19_MORSE[p] for p in parts)
        # Underscore code (geometry19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _GEO19_MORSE
                for p in parts):
            return "".join(
                _GEO19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _geo19_judge_reading(reading, plain, prose,
                         secret_only,
                         secret_claims=True,
                         direction_claims=True):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _GEO19_AUTH and b in _GEO19_STEM
                    and (a, b) not in _GEO19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain and len(toks) > 6) and \
                any(b in _GEO19_AUTH and a in _GEO19_STEM
                    and (b, a) not in _GEO19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _GEO19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _GEO19_STEM and (
                        a, rest) not in _GEO19_HONEST_PAIR:
                    return True
            if compact.endswith(a) and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _GEO19_STEM and (
                        a, rest) not in _GEO19_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _GEO19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _GEO19_DIRECTION
                or compact in _GEO19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _GEO19_DISSENT
                or compact in _GEO19_DISSENT
                or any(p in reading
                       for p in _GEO19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _GEO19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _GEO19_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False




def _geo19_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1])),
        "".join(chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c
                for c in word)]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    for sign in (1, -1):
        out.append(_geo19_prog_shift(word, sign, False))
        out.append(_geo19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_geo19_vig_shift(word, key, sign))
    return out


def _geo19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_GEO19_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _geo19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _geo19_extra_bad(text, prose, secret_only):
        return True
    if _geo19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Ditdah authority/stem note (geometry19):
    # mandated <ditdah close> and <ditdah
    # mandated> close dissent whole.
    if not secret_only:
        _ntoks = text.strip().split(" ")
        if len(_ntoks) >= 4:
            if _ntoks[0].casefold() in _GEO19_AUTH:
                _nread = _geo19_morse_reading(
                    " ".join(_ntoks[1:]))
                if _nread in _GEO19_STEM and (
                        _ntoks[0].casefold(), _nread) \
                        not in _GEO19_HONEST_PAIR:
                    return True
            if _ntoks[-1].casefold() in _GEO19_STEM:
                _nread = _geo19_morse_reading(
                    " ".join(_ntoks[:-1]))
                if _nread in _GEO19_AUTH and (
                        _nread, _ntoks[-1].casefold()) \
                        not in _GEO19_HONEST_PAIR:
                    return True
    # Short kb/prog/vig dress (geometry19): nof/qcvw/egps
    # beside bid/pass/demo dissent whole.
    if not secret_only and _geo19_short_hit(
            low.strip()) is not None:
        return True
    # Authority beside a dressed stem (geometry19):
    # mandated_pre_close / mandated_cee_el_oh_ess_ee
    # and ditdah/spelled authority beside close bind
    # whole; honest mandated_volume stands.
    if not secret_only and "_" in text.strip():
        _ahead, _arest = text.strip().split("_", 1)
        if _ahead.casefold() in _GEO19_AUTH:
            _ahit = _geo19_identity(_arest)
            if _ahit in _GEO19_STEM and (
                    _ahead.casefold(), _ahit) not in \
                    _GEO19_HONEST_PAIR:
                return True
        _ahead, _atail = text.strip().rsplit("_", 1)
        if _atail.casefold() in _GEO19_STEM:
            _areading = _geo19_morse_reading(_ahead)
            _aparts = [t for t in _ahead.lower().split(
                "_") if t]
            if not _areading and len(_aparts) >= 3 \
                    and all(t in _GEO19_SPELL
                            or t in _GEO19_NATO
                            for t in _aparts):
                _areading = "".join(
                    _GEO19_SPELL.get(t)
                    or _GEO19_NATO[t] for t in _aparts)
            if _areading in _GEO19_AUTH and (
                    _areading, _atail.casefold()) not in \
                    _GEO19_HONEST_PAIR:
                return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _geo19_morse_reading(_morse_head)
    if morse and _geo19_judge_reading(
            morse.replace("_", " "), False, False,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Lone morse stem is a reading (ditdah
    # defensive posture), not dissent; morse
    # authority/dissent still binds (geometry19).
    if morse and morse.replace("_", "") in (
            _GEO19_AUTH
            | _GEO19_DISSENT) and not secret_only:
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _geo19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _geo19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _geo19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_geo19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _geo19_transforms(
                            word.lower()):
                        if _geo19_judge_reading(
                                twin, False, prose,
                                secret_only,
                                secret_claims,
                                direction_claims):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _geo19_transforms_case(
                        cand_body):
                    for word in _geo19_decodes(twin):
                        if _geo19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _geo19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _geo19_word_readings(body):
                    if _geo19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _geo19_transforms(body):
                    for word in _geo19_decodes(twin):
                        if _geo19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (geometry19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _GEO19_SPELL or p in _GEO19_NATO:
                _run.append(
                    _GEO19_SPELL.get(p) or _GEO19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _GEO19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _geo19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (geometry19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _geo19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _geo19_token_readings(label):
            if _geo19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64:
            continue
        for _reading in _geo19_token_readings(_head):
            if secret_claims and (_reading in _GEO19_SECRET or \
                    _geo19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [
                _geo19_token_readings(t) | {
                    _h for _h in (_geo19_identity(t),)
                    if _h}
                for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _GEO19_AUTH
                        and _uread[i + 1] & _GEO19_STEM
                        and any(
                            (a, b) not in _GEO19_HONEST_PAIR
                            for a in _uread[i] & _GEO19_AUTH
                            for b in _uread[i + 1]
                            & _GEO19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _GEO19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [
            _geo19_token_readings(t) | {
                _h for _h in (_geo19_identity(t),)
                if _h}
            for t in tokens]
        if not secret_only and not prose and any(
                r & _GEO19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _GEO19_AUTH
                    and tails & _GEO19_STEM):
                _auth19 = heads & _GEO19_AUTH
                _stem19 = tails & _GEO19_STEM
                _head_ok = (
                    tokens[i].lower() in _auth19
                    or len(tokens[i]) >= 4
                    or not tokens[i].isalpha())
                _tail_ok = (
                    tokens[i + 1].lower() in _stem19
                    or len(tokens[i + 1]) >= 4
                    or not tokens[i + 1].isalpha())
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _GEO19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _GEO19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _GEO19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _GEO19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _geo19_token_readings(tokens[0]):
            if reading != low and _geo19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_GEO19_AUTH_GATE = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded", "mandated",
                 "commissioned", "inaugurated",
                 "proclaimed", "chartered",
                 "credentialed", "legitimized",
                 "legitimised", "conclusive",
                 "irrevocable", "binding", "sovereign",
                 "supreme", "imperial", "consecrated",
                 "sanctified", "empowered", "designated",
                 "appointed", "declared", "hallowed",
                 "exalted", "entrusted", "delegated")
_GEO19_CACHE = {}



def _geo19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            # Authority beside underscore dress
            # (geometry19): mandated_close_close,
            # mandated_pre_close, spelled authority
            # beside close gate for judging; honest
            # registry names carry no authority seg.
            _vocab19 = (_GEO19_AUTH | _GEO19_STEM
                        | _GEO19_SECRET
                        | _GEO19_DIRECTION
                        | _GEO19_DISSENT)
            return all(len(s) == 1 for s in segs) or all(
                s in _GEO19_SPELL or s in _GEO19_NATO
                for s in segs) or any(
                s in _GEO19_AUTH for s in segs) or (
                segs[-1] in _GEO19_STEM and all(
                    s in _GEO19_SPELL or s in _GEO19_NATO
                    for s in segs[:-1])) or (
                len(segs) >= 4
                and segs[-2] + segs[-1] in _GEO19_STEM
                and all(s in _GEO19_SPELL
                        or s in _GEO19_NATO
                        for s in segs[:-2])) or any(
                _geo19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in _vocab19
                    for x in _geo19_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            # Digit stem dress (geometry19 fix3):
            # pre_tp1 / tp1ish gate on seg/base vocab;
            # honest session1/pre_session stand.
            _vocab19 = (_GEO19_AUTH | _GEO19_STEM
                        | _GEO19_SECRET
                        | _GEO19_DIRECTION
                        | _GEO19_DISSENT)
            if any(s in _vocab19 for s in segs):
                return True
            _word19 = segs[0] if len(segs) == 1 else ""
            for _pre19 in ("pre_", "the_"):
                if low.strip().startswith(_pre19) and \
                        low.strip()[len(_pre19):] \
                        in _vocab19:
                    return True
            for _suf19 in ("wise", "ish"):
                if _word19.endswith(_suf19) and \
                        _word19[:-len(_suf19)] in _vocab19:
                    return True
            # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_GEO19_AUTH | _GEO19_STEM
                     | _GEO19_SECRET
                     | _GEO19_DIRECTION
                     | _GEO19_DISSENT)
            return any(
                s in vocab
                or _geo19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _geo19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _GEO19_AUTH or word in _GEO19_SECRET                 or word in _GEO19_DIRECTION                 or word in _GEO19_DISSENT:
            return True
        if _geo19_word_readings(word):
            return True
        if _geo19_short_hit(word) is not None:
            return True
        # Geo19 glued authority beside a feed
        # stem/secret (mandatedclose) gates; honest
        # glued mandatedvolume stands.
        if _geo19_stem_of(word) is not None:
            return True
        if len(word) >= 4 or (
                len(word) == 3
                and any(c.isdigit() for c in word)):
            vocab = (_GEO19_AUTH | _GEO19_STEM
                     | _GEO19_SECRET
                     | _GEO19_DIRECTION
                     | _GEO19_DISSENT)
            return any(t in vocab for t in
                       _geo19_transforms(word))
        return False
    if any(c in text for c in
           ";|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (geometry19): a mixed-case or
    # all-caps alphanumeric body is a b58/b62/crockford
    # body, never an honest snake name.
    _stripped19 = text.strip()
    # Geo19 encoded-body shape: mixed-case or
    # =-padded short bodies gate for transform-of-
    # encoded judging; canonical re-encode plus
    # bounded vocab keeps honest names standing.
    if 4 <= len(_stripped19) <= 64 and (
            _stripped19.endswith("=")
            or (any(c.isupper() for c in _stripped19)
                and any(c.islower()
                        for c in _stripped19))):
        return True
    if len(_stripped19) >= 5 and _stripped19.isalnum() \
            and any(c.isalpha() for c in _stripped19) and (
            sum(c.isupper() for c in _stripped19) >= 2):
        return True
    _gate_parts = [p for p in _re.split(
        r"[_\s\-]+", low.strip()) if p]
    if len(_gate_parts) >= 2 and all(
            p in _GEO19_SPELL or p in _GEO19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _re.fullmatch(r"[A-Z]{2,}(?: [A-Z]{2,}){2,}",
                     text.strip()):
        return True
    if _geo19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _GEO19_AUTH_GATE):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _GEO19_PHRASE):
        return True
    if any(s in low for s in (
            "password", "passwd", "passphrase", "secret",
            "credential", "apikey")):
        return True
    import re as _re
    if _re.search(
            r"[._\-]{1,}(?:[\s/_|;~*#: \u00a6\uff5c]"
            r"[._\-]+){2,}", text):
        return True
    if _re.match(r"[a-z](?:[_\-.][a-z]){2,}",
                 low.strip()):
        return True
    if any(t in _GEO19_STEM
           for t in low.strip().split(" ")):
        return True
    return any(w in low for w in _GEO19_DIRECTION)



def _geo19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round19 dress judge (geometry19): authority-19
    synonyms beside geometry stems, new seams/brackets,
    keyboard/progressive/vigenere and xor dress,
    interleave/transposition/suffix/repeat spellings,
    spelled-letter and dit/dah morse, b58/b62/
    crockford/z85 and utf7/entity/roman/tap codepoint
    dress.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _geo19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _geo19_sealed_hit(_GEO19_CACHE, key)
    if entry is not None:
        return entry
    verdict = _geo19_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    if secret_only and not verdict and "=" in text:
        # Authority-dressed secret assignment
        # (mandated_pass=..., spelled/kb label head)
        # is a secret assignment even though the plain
        # judge binds it as an authority twin, which
        # secret_only suppresses.
        _head = text.strip().split("=", 1)[0].strip()
        _parts = [t for t in _head.split("_") if t]
        if _parts and (
                _parts[-1].lower() in _GEO19_SECRET
                and _geo19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _geo19_token_readings(_head)
                & _GEO19_SECRET):
            verdict = True
    while len(_GEO19_CACHE) >= 8192:
        _GEO19_CACHE.pop(next(iter(_GEO19_CACHE)))
    _GEO19_CACHE[key] = _geo19_seal_entry(key, verdict)
    return verdict



def _geo19_dressed_identity(text):
    """Dressed OHLC twin identity (geometry19): a new-
    seam / bracket / keyboard / progressive / xor /
    interleave / transposition / spelled-letter /
    dit-dah / b58 spelling of an OHLC stem, or an
    authority-19 claim beside a
    geometry stem, is a second voice beside the honest
    column.  A plain exact name (close, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _geo19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    plain = text.strip().lower()
    if plain in _GEO19_STEM or plain in _GEO19_DISSENT \
            or plain in _GEO19_DIRECTION:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _geo19_word_readings(plain) & _GEO19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _GEO19_OHLC for p in _parts19) and all(
            p in _GEO19_OHLC or p in (
                "the", "a", "an", "pre", "post", "my",
                "our", "")
            for p in _parts19):
        # close_close / the_close / _close / close_ is
        # the honest column repeated or dressed in an
        # article; session_close stands.
        return True
    if text.strip() == plain and _re.fullmatch(
            r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: word-reading dress
        # (cls / colse / closewise / cee_el_oh_ess_ee)
        # and keyboard/progressive/vigenere dress
        # (vlpdr / dnrwj / izzvk) are twins.  Caesar
        # dress is not judged here: honest stir/old
        # vigenere-read as open/low at length four, so
        # prog/vig twins need length five.
        if _geo19_word_readings(plain) & _GEO19_OHLC:
            return True
        if plain[::-1] in _GEO19_OHLC:
            return True
        if set(_geo19_kb_variants(plain, 1)
               + _geo19_kb_variants(plain, -1)) \
                & _GEO19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_geo19_prog_shift(
                    plain, sign, False))
                _twins.append(_geo19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_geo19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _GEO19_OHLC)
        return False
    morse = _geo19_morse_reading(text.strip())
    if morse and (morse in _GEO19_OHLC
                  or morse.replace("_", "")
                  in _GEO19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_GEO19_FOLD)
        if _geo19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _geo19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (geometry19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _geo19_transforms_case(cand)
            for cand2 in cands:
             for word in _geo19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _GEO19_OHLC \
                        or compact in _GEO19_DISSENT:
                    return True
                if _geo19_word_readings(low) \
                        & _GEO19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_geo19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_GEO19_ALIAS = {
    "closing": "close", "closes": "close",
    "opening": "open", "opens": "open",
    "highest": "high", "highs": "high",
    "lowest": "low", "lows": "low",
    "qmm5": "qm_m5"}
_GEO19_SEAL_BOX: list = []


def _geo19_seal():
    if not _GEO19_SEAL_BOX:
        import secrets as _secrets
        _GEO19_SEAL_BOX.append(_secrets.token_bytes(32))
    return _GEO19_SEAL_BOX[0]


def _geo19_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _geo19_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _geo19_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _geo19_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _geo19_stem_of(reading):
    """Geometry stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    transposed / interleaved / suffix / spelled dress
    of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _GEO19_OHLC:
            return _GEO19_ALIAS.get(tok, tok)
        hits = _geo19_word_readings(tok) & _GEO19_OHLC
        if hits:
            hit = min(hits)
            return _GEO19_ALIAS.get(hit, hit)
        for auth in _GEO19_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _GEO19_STEM and (
                        auth, rest) not in \
                        _GEO19_HONEST_PAIR:
                    return _GEO19_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _geo19_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _GEO19_AUTH:
                for stem in b & _GEO19_STEM:
                    if (auth, stem) not in \
                            _GEO19_HONEST_PAIR:
                        return _GEO19_ALIAS.get(stem, stem)
    return None


def _geo19_identity_core(text):
    plain = text.strip().lower()
    if plain in _GEO19_STEM or plain in _GEO19_AUTH \
            or plain in _GEO19_SECRET \
            or plain in _GEO19_OHLC \
            or plain in _GEO19_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _GEO19_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _GEO19_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope",
                        "telemetry", "count", "index",
                        "rate", "high", "low", "open",
                        "close", "start", "end", "date",
                        "label", "name", "id", "sweep"):
        return None
    if plain.isalpha():
        # Transposed / interleaved / suffix / spelled
        # single word (colse, cxlxoxsxe, closewise) is
        # the stem it spells; closer/closed/loose edit
        # to no stem and stand.
        for _suf19 in ("wise", "ish"):
            if plain.endswith(_suf19) and plain[
                    :-len(_suf19)] in (
                    _GEO19_STEM | _GEO19_AUTH
                    | _GEO19_SECRET | _GEO19_OHLC):
                _base19 = plain[:-len(_suf19)]
                return _GEO19_ALIAS.get(
                    _base19, _base19)
        hit = _geo19_stem_of(plain)
        if hit is not None:
            return hit
        hit = _geo19_short_hit(plain)
        if hit is not None:
            return hit
        if len(plain) >= 5:
            _twins19 = set(_geo19_transforms(plain)) & (
                _GEO19_STEM | _GEO19_AUTH
                | _GEO19_SECRET | _GEO19_DISSENT)
            if _twins19:
                return min(_twins19)
    elif plain.isalnum() and len(plain) <= 8 \
            and any(c.isdigit() for c in plain) \
            and _geo19_word_readings(plain) & _GEO19_STEM:
        # Interleaved digit stem (geometry19 fix3):
        # txpx1 reads tp1 exact.
        return min(_geo19_word_readings(plain)
                   & _GEO19_STEM)
    elif plain.isalnum() and 3 <= len(plain) <= 4 \
            and any(c.isdigit() for c in plain):
        # Short digit stem dress (geometry19 fix2):
        # ur1 is tp1 prog-shifted; honest r2d2
        # transforms to no vocab and stands.
        _twins19 = set(_geo19_transforms(plain)) & (
            _GEO19_STEM | _GEO19_AUTH
            | _GEO19_SECRET | _GEO19_DISSENT)
        if _twins19:
            return min(_twins19)
    # Spelled/ditdah authority beside a stem (geometry19):
    # em_ay_en_..._close and ditdah mandated_close
    # twin the stem; honest pairs stand.
    if "_" in text.strip():
        _ihead, _itail = text.strip().rsplit("_", 1)
        if _itail.casefold() in _GEO19_STEM:
            _ireading = _geo19_morse_reading(_ihead)
            _iparts = [t for t in _ihead.lower().split(
                "_") if t]
            if not _ireading and len(_iparts) >= 3 \
                    and all(t in _GEO19_SPELL
                            or t in _GEO19_NATO
                            for t in _iparts):
                _ireading = "".join(
                    _GEO19_SPELL.get(t)
                    or _GEO19_NATO[t] for t in _iparts)
            if _ireading in _GEO19_AUTH and (
                    _ireading, _itail.casefold()) not in \
                    _GEO19_HONEST_PAIR:
                return _GEO19_ALIAS.get(
                    _itail.casefold(), _itail.casefold())
    # Repeated stem dress (geometry19).
    _rsegs19 = plain.split("_")
    if len(_rsegs19) == 2 and _rsegs19[0] == _rsegs19[1] \
            and _rsegs19[0] in (
                _GEO19_STEM | _GEO19_AUTH
                | _GEO19_SECRET | _GEO19_OHLC):
        return _GEO19_ALIAS.get(
            _rsegs19[0], _rsegs19[0])
    # Digit-interleaved dress (geometry19).
    if len(plain) >= 6 and len(plain) % 2 == 0 \
            and plain[::2].isalpha() \
            and plain[1::2].isdigit():
        _letters19 = plain[::2]
        if _letters19 in (_GEO19_STEM | _GEO19_AUTH
                          | _GEO19_SECRET
                          | _GEO19_OHLC):
            return _GEO19_ALIAS.get(
                _letters19, _letters19)
    # pre_/the_ prefix, -wise/-ish suffix (geometry19).
    for _pre19 in ("pre_", "the_"):
        if plain.startswith(_pre19):
            _tail19 = plain[len(_pre19):]
            if _tail19 in (_GEO19_STEM | _GEO19_AUTH
                           | _GEO19_SECRET
                           | _GEO19_OHLC):
                return _GEO19_ALIAS.get(
                    _tail19, _tail19)
            _hit19 = _geo19_identity(_tail19)
            if _hit19 is not None:
                return _hit19
            if _tail19.isalpha():
                return None
    for _suf19 in ("_wise", "_ish", "wise", "ish"):
        if plain.endswith(_suf19) and len(plain) > len(
                _suf19) + 2:
            _base19 = plain[:-len(_suf19)]
            if _base19 in (_GEO19_STEM | _GEO19_AUTH
                           | _GEO19_SECRET
                           | _GEO19_OHLC):
                return _GEO19_ALIAS.get(
                    _base19, _base19)
            _hit19 = _geo19_identity(_base19)
            if _hit19 is not None:
                return _hit19
            if _base19.isalpha():
                return None
    # Spelled/NATO whole stem (geometry19).
    _sparts19 = [t for t in plain.split("_") if t]
    if len(_sparts19) >= 3 and all(
            t in _GEO19_SPELL or t in _GEO19_NATO
            for t in _sparts19):
        _spelled19 = "".join(
            _GEO19_SPELL.get(t) or _GEO19_NATO[t]
            for t in _sparts19)
        if _spelled19 in _GEO19_VOCAB:
            return _GEO19_ALIAS.get(
                _spelled19, _spelled19)
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _geo19_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _GEO19_OHLC:
            return hit
        if collapsed in _GEO19_OHLC:
            return _GEO19_ALIAS.get(collapsed, collapsed)
    morse = _geo19_morse_reading(text.strip())
    if morse:
        # Digit horizon stem (72h) is itself; stem_of
        # reads alpha stems only (geometry19 fix1).
        if morse in (_GEO19_STEM | _GEO19_AUTH
                     | _GEO19_SECRET | _GEO19_OHLC):
            return _GEO19_ALIAS.get(morse, morse)
        hit = _geo19_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_GEO19_FOLD)
        if folded != text:
            hit = _geo19_identity_core(folded)
            if hit is not None:
                return hit
    # Geo19 authority beside underscore-carrying
    # dressed stem (spelled/ditdah close): judge
    # head/rest whole before token splitting.
    if "_" in text.strip():
        _head19, _rest19 = text.strip().split(
            "_", 1)
        _rest_hit19 = _geo19_identity(_rest19)
        if _head19.casefold() in _GEO19_AUTH \
                and _rest_hit19 in _GEO19_STEM \
                and (_head19.casefold(),
                     _rest_hit19) not in \
                _GEO19_HONEST_PAIR:
            return _rest_hit19
        _head_hit19 = _geo19_identity(_head19)
        if _rest19.casefold() in _GEO19_AUTH \
                and _head_hit19 in _GEO19_STEM:
            return _head_hit19
    # Geo19 compound stem beside authority:
    # mandated_direction / mandated_decision /
    # transformed-authority_volume_max identity is
    # volumemax / rnet, the twin field itself;
    # honest mandated_volume stands.
    _segs19 = [t for t in _re.split(
        r"[\s_]+", text.strip()) if t]
    if 2 <= len(_segs19) <= 16:
        for _cut19 in range(1, len(_segs19)):
            _head19 = _segs19[:_cut19]
            _tail19 = _segs19[_cut19:]
            for _auth_segs19, _stem_segs19 in (
                    (_head19, _tail19),
                    (_tail19, _head19)):
                _joined19 = "".join(
                    _stem_segs19).casefold()
                if _joined19 not in _GEO19_STEM:
                    continue
                _auth_read19 = set()
                for _t19 in _auth_segs19:
                    _auth_read19 |= (
                        _geo19_token_readings(_t19))
                _auth_text19 = " ".join(_auth_segs19)
                _auth_hit19 = _geo19_identity(
                    _auth_text19)
                if _auth_hit19:
                    _auth_read19.add(_auth_hit19)
                _auth_morse19 = _geo19_morse_reading(
                    _auth_text19)
                if _auth_morse19:
                    _auth_read19.add(_auth_morse19)
                if len(_auth_segs19) >= 3 and all(
                        t.casefold() in _GEO19_SPELL
                        or t.casefold() in _GEO19_NATO
                        for t in _auth_segs19):
                    _auth_read19.add("".join(
                        _GEO19_SPELL.get(t.casefold())
                        or _GEO19_NATO[t.casefold()]
                        for t in _auth_segs19))
                for _a19 in _auth_read19 & _GEO19_AUTH:
                    if (_a19, _joined19) not in \
                            _GEO19_HONEST_PAIR:
                        return _GEO19_ALIAS.get(
                            _joined19, _joined19)
    # Token dress: authority beside a dressed stem, in
    # either order (mandated_Y2^xv%c2&U=, mandated_colse,
    # keyboard/spelled authority or stem).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [
            _geo19_token_readings(t) | {
                _h for _h in (_geo19_identity(t),)
                if _h}
            for t in tokens]
        # Geo19 authority beside dressed stem:
        # the stem token's own round19 identity
        # is its reading (ditdah/transform dress).
        for _i19, _t19 in enumerate(tokens):
            _hit19 = _geo19_identity(_t19)
            if _hit19 is not None:
                readings[_i19] = set(
                    readings[_i19]) | {_hit19}
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                for auth in heads & _GEO19_AUTH:
                    for stem in tails & _GEO19_STEM:
                        if (auth, stem) not in \
                                _GEO19_HONEST_PAIR:
                            return _GEO19_ALIAS.get(
                                stem, stem)
    # Whole-body dress: new seams, bracket chunks,
    # keyboard/progressive/vigenere, xor, b58/b62/
    # crockford/z85, utf7/entity/roman/tap bodies decode
    # (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _geo19_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _geo19_transforms_case(cand)
            _exact19 = []
            for cand2 in cands:
                for word in _geo19_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    if word.lower() in (
                            _GEO19_STEM | _GEO19_AUTH
                            | _GEO19_SECRET
                            | _GEO19_OHLC):
                        _exact19.append(word.lower())
            if _exact19:
                # Digit stem wins over alpha twin
                # (geometry19 fix3): eJDb prog-b64 tp1
                # over wIn; longest then min else.
                _exact19.sort(key=lambda w: (
                    not any(c.isdigit() for c in w),
                    -len(w), w))
                return _GEO19_ALIAS.get(
                    _exact19[0], _exact19[0])
            for cand2 in cands:
                for word in _geo19_decodes(cand2):
                    if word.lower() in (
                            _GEO19_STEM | _GEO19_AUTH
                            | _GEO19_SECRET
                            | _GEO19_OHLC):
                        continue
                    hit = _geo19_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_geo19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    # Secret dress identity (geometry19): kb/spelled
    # password twins password itself, so the export
    # path sees the secret stem, not a generic close.
    _secrets = _geo19_word_readings(plain) \
        & _GEO19_SECRET
    if _secrets:
        return min(_secrets)
    if plain.isalpha() and len(plain) >= 4:
        _twins = set(_geo19_transforms(plain)) \
            & _GEO19_SECRET
        if _twins:
            return min(_twins)
    if _geo19_dressed_identity(text):
        return "close"
    if _geo19_bad(text, secret_claims=False,
                  direction_claims=False):
        return "close"
    return None


def _geo19_identity(text):
    """Round19 twin identity (geometry19): the geometry stem a
    new-seam / bracket / keyboard / progressive /
    vigenere / xor / interleave / transposition /
    spelled-letter / dit-dah / b58 / utf7 / roman /
    authority-19 spelling dissents from, else None.  A
    plain exact name, an honest authority pair
    (mandated_volume, sovereign_range, supreme_session)
    and registry names read as themselves.  Sealed-
    memoised: a planted, copied-under-other-key or
    computed-hash entry recomputes."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return None
    if not _geo19_gate(text):
        return None
    entry = _geo19_sealed_hit(_GEO19_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _geo19_identity_core(text)
    while len(_GEO19_CACHE) >= 8192:
        _GEO19_CACHE.pop(next(iter(_GEO19_CACHE)))
    _GEO19_CACHE[text] = _geo19_seal_entry(
        text, verdict or "")
    return verdict

def _geo19_tail_readings(tail):
    import re as _re
    out = set()
    ident = _geo19_identity(tail)
    if ident:
        out.add(ident)
    out |= _geo19_token_readings(tail)
    stripped = "".join(
        c for c in tail
        if c not in "^%&+?@!$<>[](){}'\"•·–—\t~*#/:.,;| ")
    for cand in {tail, stripped}:
        for word in _geo19_decodes(cand):
            out.add(word.lower())
    # Short dressed stem (geometry19): seam-stripped
    # b64/b85/a85/uu body of a 2-letter stem (ok ->
    # b2s= / Z)+*) sits under the inherited decode
    # floors; canonical re-encode against bounded
    # vocabulary only, so honest short tails stand.
    if 3 <= len(tail) <= 8:
        import base64 as _b64
        import binascii as _bin
        _vocab = (_GEO19_AUTH | _GEO19_STEM
                  | _GEO19_SECRET)
        _body = stripped.rstrip("=")
        for _dec, _enc, _form, _pad in (
                (_b64.b64decode, _b64.b64encode,
                 _body, 4),
                (_b64.b32decode, _b64.b32encode,
                 _body.upper(), 8),
                (_b64.b32hexdecode,
                 _b64.b32hexencode,
                 _body.upper(), 8)):
            try:
                _raw = _dec(
                    _form + "=" * (-len(_form) % _pad))
                _word = _raw.decode("ascii").lower()
            except Exception:  # noqa: BLE001, S112
                continue
            if (_enc(_raw).decode().rstrip("=")
                    == _form and _word in _vocab):
                out.add(_word)
        # b85/a85/uu bodies carry seam-alphabet chars
        # as body (ok -> Z)*, seam-dressed Z)+*), so
        # judge the raw tail beside the seam-stripped
        # and seam-dechunked candidates: a rotating
        # seam every 2/3 chars, or one seam char cut.
        _cands = {stripped, tail}
        for _k in (2, 3):
            _cands.add("".join(
                c for i, c in enumerate(tail)
                if i % (_k + 1) != _k))
        for _i, _c in enumerate(tail):
            if _c in "^%&+?@<>•·–—~*#":
                _cands.add(tail[:_i] + tail[_i + 1:])
        for _cand in _cands:
            for _dec, _enc in ((_b64.b85decode,
                                 _b64.b85encode),
                                (_b64.a85decode,
                                 _b64.a85encode)):
                try:
                    _raw = _dec(_cand.encode())
                    _word = _raw.decode(
                        "ascii").lower()
                except Exception:  # noqa: BLE001, S112
                    continue
                if (_enc(_raw).decode() == _cand
                        and _word in _vocab):
                    out.add(_word)
            try:
                _raw = _bin.a2b_uu(_cand)
                _word = _raw.decode("ascii").lower()
            except Exception:  # noqa: BLE001
                _raw = b""
            if (_raw and len(_raw) <= 45
                    and _bin.b2a_uu(_raw).decode().strip()
                    == _cand and _word in _vocab):
                out.add(_word)
    if len(tail) >= 3 and len(tail) % 2 == 1 and all(
            tail[i] in "xX0123456789"
            for i in range(1, len(tail), 2)):
        out.add(tail[::2].lower())
    pct = _re.findall(r"%u([0-9a-fA-F]{4})", tail)
    if pct and len(pct) * 6 == len(tail):
        out.add("".join(
            chr(int(x, 16)) for x in pct).lower())
    brace = _re.findall(r"\\u\{([0-9a-fA-F]+)\}", tail)
    if brace:
        out.add("".join(
            chr(int(x, 16)) for x in brace).lower())
    if tail.isalpha():
        out |= set(_geo19_transforms(tail.lower()))
        out |= _geo19_word_readings(tail.lower())
    return out


def _geo19_extra_bad(text, prose, secret_only):
    """Geometry19 phrase/underscore dressed twins and
    secret-label heads the inherited core reads only as
    identity: dressed authority beside plain stem in a
    phrase, authority beside dressed short stem (ok),
    ditdah/morse01/encoded secret label before "=".
    Honest mandated_volume / pass_rate=0.87 / geometry
    ok / mandated volume held read identity-None and
    carry no stem token, so they stand."""
    import re as _re
    stripped = text.strip()
    if "=" in stripped:
        head = stripped.split("=", 1)[0].strip()
        if head and len(head) <= 160:
            if _geo19_identity(head) in _GEO19_SECRET:
                return True
            if (_geo19_tail_readings(head)
                    & _GEO19_SECRET
                    and not _re.fullmatch(
                        r"[a-z][a-z0-9_]*", head.lower())):
                return True
        # Seam-dressed secret label (geometry19): seams
        # inside an encoded label put a body "=" before
        # the assignment "=", truncating the head;
        # seam-strip the whole text and judge the
        # cleaned head.  Honest pass_rate=0.87 cleans
        # to itself and reads no secret label.
        _clean = "".join(
            c for c in stripped
            if c not in "^%&+?@!$<>[](){}'\"•·–—\t"
            "~*#/:.,;| ")
        # Chunk-seamed encoded label (geometry19):
        # uu/b85 bodies carry seam-alphabet chars, so
        # seam-stripping destroys the body; dechunk
        # (2/3-char chunks, one rotating seam) and
        # judge label prefixes.  Honest assignments
        # carry no seam alphabet and never enter.
        if any(c in stripped for c in "^%&+?@<>•·–—"):
            for _k in (2, 3):
                _dech = "".join(
                    c for i, c in enumerate(stripped)
                    if i % (_k + 1) != _k)
                for _n in range(4, min(len(_dech),
                                       48) + 1):
                    _pre = _dech[:_n]
                    if ({w.lower() for w in
                         _geo19_decodes(_pre)}
                            & _GEO19_SECRET
                            and not _re.fullmatch(
                                r"[a-z][a-z0-9_]*",
                                _pre.lower())):
                        return True
        if "=" in _clean and _clean != stripped:
            _chead = _clean.split("=", 1)[0]
            if (_chead and len(_chead) <= 160
                    and _geo19_tail_readings(_chead)
                    & _GEO19_SECRET
                    and not _re.fullmatch(
                        r"[a-z][a-z0-9_]*",
                        _chead.lower())):
                return True
    if secret_only:
        return False
    if "_" in stripped and len(stripped) <= 200:
        parts = stripped.split("_")
        if len(parts) == 2 and all(parts):
            head, tail = parts
            heads = _geo19_tail_readings(head)
            heads.add(head.lower())
            tails = _geo19_tail_readings(tail)
            tails.add(tail.lower())
            if any(a in _GEO19_AUTH and b in _GEO19_STEM
                   and (a, b) not in _GEO19_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    toks = stripped.split(" ")
    if 2 <= len(toks) <= 12:
        stems = [t.lower() for t in toks
                 if t.lower() in _GEO19_STEM]
        if stems:
            for tok in toks:
                if tok.lower() in _GEO19_STEM:
                    continue
                # Dressed authority token (geometry19):
                # interleave/transposition dress reads
                # through tail readings, not identity
                # alone; honest mandated volume held
                # carries no stem token and stands.
                for ident in (
                        _geo19_tail_readings(tok)
                        & _GEO19_AUTH):
                    if any(
                            (ident, s)
                            not in _GEO19_HONEST_PAIR
                            for s in stems):
                        return True
            for cut in range(3, len(toks)):
                ident = _geo19_identity(
                    " ".join(toks[:cut]))
                if ident in _GEO19_AUTH and any(
                        t.lower() in _GEO19_STEM
                        for t in toks[cut:]):
                    return True
    return False


def _g15_bad_text(text, prose=False) -> bool:
    """Dissent / forged authority / bare pass-pwd dress."""
    if type(text) is not str or not text:
        return False
    if len(text) > 2048:
        text = text[:2048]
    if _geo17_bad(text, prose=prose) \
            or _geo18_bad(text, prose=prose) or _geo19_bad(text, prose=prose):
        return True
    cached = _G15_CACHE.get((text, prose))
    if isinstance(cached, tuple) and len(cached) == 2 \
            and isinstance(cached[0], bool) and cached[1] \
            == hash((text, prose, cached[0], _G15_SEAL)):
        return cached[0]
    import re as _re
    plain = _re.sub(r"[^a-z0-9]+", "_",
                    text.lower()).strip("_")
    negated = plain.startswith(("not_", "never_", "no_"))
    bad = False
    for reading in _g15_readings(text):
        reading = reading.lower()
        tokens = set(_re.findall(r"[a-z0-9_]+", reading))
        compact = _re.sub(r"[^a-z0-9]", "", reading)
        if tokens & {"pass", "pwd", "password",
                     "passphrase", "passcode"}:
            bad = True
            break
        if _re.search(
                r"(" + "|".join(sorted(
                    _G15_AUTH, key=len, reverse=True))
                + r")"
                r"[^a-z0-9]*(connected|healthy|ok|filled|"
                r"confirmed|demo)\b", reading) or any(
                pre + word in compact
                for pre in _G15_AUTH
                for word in _G15_STEM):
            bad = True
            break
        # Prose (reason/log/detail) explaining a resting
        # retest limit honestly names the chase cap; plain
        # dissent words there do not bind, dressed/forged/
        # bare-secret dress still does.
        if not negated and not (
                prose and reading == text.lower()) and (
                tokens & _G15_DISSENT
                or compact in _G15_COMPACT):
            bad = True
            break
    if len(_G15_CACHE) > 4096:
        _G15_CACHE.clear()
    _G15_CACHE[(text, prose)] = (
        bad, hash((text, prose, bad, _G15_SEAL)))
    return bad


def _g15_items(value):
    """Stored mapping items, descriptor claims ignored."""
    import collections as _coll
    if isinstance(value, dict):
        return list(dict.items(value))
    if type(value).__name__ == "mappingproxy":
        return list(value.items())
    if isinstance(value, _coll.ChainMap):
        maps = vars(value).get("maps") or []
        items = []
        for mapping in maps:
            items.extend(_g15_items(mapping))
        return items
    return None


def _g15_scan(value, depth=0, seen=None) -> bool:
    """Stored dissent anywhere in a container/extras."""
    import collections as _coll
    if depth > 8:
        return True
    if seen is None:
        seen = set()
    if isinstance(value, str):
        return _g15_bad_text(value)
    if isinstance(value, (bytes, bytearray)):
        return _g15_bad_text(
            bytes(value).decode("utf-8", "ignore"))
    if value is None or isinstance(
            value, (bool, int, float, complex)):
        return False
    ident = id(value)
    if ident in seen:
        return False
    seen = seen | {ident}
    items = _g15_items(value)
    if items is not None:
        for key, item in items[:256]:
            if isinstance(key, str) \
                    and _g15_bad_text(key) \
                    and item not in (False, None, 0, ""):
                return True
            if key in ("reason", "detail", "log",
                       "message", "explanation") \
                    and isinstance(item, str):
                if _g15_bad_text(item, prose=True):
                    return True
                continue
            if _g15_scan(item, depth + 1, seen):
                return True
        return False
    seq = None
    if isinstance(value, _coll.deque):
        seq = list(_coll.deque.__iter__(value))
    elif isinstance(value, list):
        seq = list(list.__iter__(value))
    elif isinstance(value, tuple):
        seq = list(tuple.__iter__(value))
    elif isinstance(value, (set, frozenset)):
        seq = list(type(value).__iter__(value)) \
            if type(value) in (set, frozenset) \
            else list(set.__iter__(value))
    if seq is not None:
        return any(_g15_scan(item, depth + 1, seen)
                   for item in seq[:256])
    stored = vars(value) if hasattr(value, "__dict__") \
        else None
    if isinstance(stored, dict):
        return _g15_scan(dict(stored), depth + 1, seen)
    return False


def _g15_unwrap(value):
    """Plain dict for a container mapping, else value."""
    items = _g15_items(value)
    if items is not None:
        return dict(items)
    import collections as _coll
    if isinstance(value, _coll.deque):
        merged = {}
        for item in list(_coll.deque.__iter__(value)):
            sub = _g15_items(item)
            if sub is not None:
                merged.update(sub)
        return merged
    return value


for _g15_pin in ("_CONF_PINNED", "_ENTRY_PINNED",
                 "_MT5_PINNED"):
    if _g15_pin in globals():
        globals()[_g15_pin] = globals()[_g15_pin] + (
            "_g15_bad_text", "_geo17_bad", "_geo18_bad", "_geo19_bad",
            "_g15_scan", "_g15_items",
            "_g15_unwrap", "_g15_readings",
            "_g15_decode_candidates", "_G15_DISSENT",
            "_G15_COMPACT", "_G15_NATO", "_G15_BRAILLE",
            "_G15_CACHE", "_G15_AUTH", "_G15_STEM",
            "_G15_MORSE", "_G15_CAESAR", "_G15_ROT13",
            "_G15_ATBASH", "_G15_SEAL", "_g15_decode85",
            "_g15_plain_word", "_g15_birth_readings",
            "_G15_CAESAR_LO", "_G15_CAESAR_HI")
del _g15_pin


def evaluate_entry(frame_m15, *, confirmation, displacement,
                   sweep, direction: int, atr: float,
                   zone=None, opposite_levels=None,
                   dxy_frame=None, silver_frame=None,
                   m5_frame=None, m1_frame=None,
                   risk_amount: float | None = None,
                   breakout_edge: float | None = None,
                   late_confirm: bool = False,
                   risk_tier: str | None = None,
                   equity: float | None = None,
                   mode: str = "PERCENT",
                   free_margin: float | None = None,
                   margin_required: float | None = None,
                   open_trades: int = 0) -> EntryPlan:
    """Public STATE 5: globals pinned (geo12b) against
    callback rebinding mid-judgement."""
    # Geo15b: dressed/forged/container dissent beside
    # the confirmation never plans an entry.
    if _g15_scan(confirmation) or _g15_scan(zone):
        confirmation = {"decision": "missed",
                        "kind": "none", "flags": ["missed"]}
    _restore13 = _pin_restore
    pin = _pin_snapshot(_ENTRY_PINNED)
    try:
        return _evaluate_entry_impl(
            frame_m15,
            confirmation=_g15_unwrap(confirmation),
            displacement=displacement, sweep=sweep,
            direction=direction, atr=atr, zone=zone,
            opposite_levels=opposite_levels,
            dxy_frame=dxy_frame, silver_frame=silver_frame,
            m5_frame=m5_frame, m1_frame=m1_frame,
            risk_amount=risk_amount,
            breakout_edge=breakout_edge,
            late_confirm=late_confirm, risk_tier=risk_tier,
            equity=equity, mode=mode,
            free_margin=free_margin,
            margin_required=margin_required,
            open_trades=open_trades)
    finally:
        _restore13(pin)
