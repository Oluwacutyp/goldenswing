"""STATE 4 LTF confirmation: CHoCH/BOS + FVG must overlap in
PRICE and TIME before STATE 5 Entry.  No premature entries.

M5/M15 LTF, causal closed bars only.

CHoCH vs BOS:
- CHoCH (Change of Character): FIRST break against the prior
  trend (downtrend LH/LL -> CHoCH = close above last LH).
  Reversal signal — stronger for STATE 4 after a sweep (a
  sweep IS a reversal).  Score +10 vs BOS.
- BOS (Break of Structure): continuation break (uptrend HH/HL
  -> BOS = close above last HH).  Valid for STATE 4 if the
  displacement was continuation (breakout path) or if CHoCH
  already happened and BOS confirms.
- MSB (Market Structure Break): confirmed reversal = CHoCH +
  BOS in the same direction (CHoCH breaks the LH, then BOS
  breaks the HH).  Strongest, +15, STATE 4 passes immediately
  with FVG.

CHoCH/BOS criteria:
- Break price: close beyond the last opposing swing by
  >= 0.1 x ATR_H4 (meaningful, not a wick).
- Break bar: body-dominated, body/wick >= 1.2, close in the
  break direction.  Wick-only (wick beyond + close back
  inside) is NOT CHoCH/BOS.
- Displacement confirm: the break bar must be part of the
  displacement leg or immediately after it (within the time
  overlap window below), never an isolated chop break.

FVG criteria:
- FVG from the STATE 3 displacement leg, size >= 0.25 x ATR_H4.
- Same direction as CHoCH/BOS (bullish FVG for long, bearish
  for short).  CE (50%) recorded as the ideal entry.

PRICE OVERLAP (CHoCH + FVG must overlap in price):
- CHoCH/BOS break price WITHIN the FVG or within 0.25 x ATR
  of an FVG edge.  Break price > 0.5 ATR from the FVG =
  "CHoCH far from FVG, no overlap, awaiting retracement" —
  do NOT enter; wait for retracement into the FVG (<= 3 M15
  bars normal, <= 12 M15 complex).
- Entry zone = the FVG itself (entry at FVG CE / band), NOT
  the CHoCH break price.  CHoCH proves structure; FVG is entry.
- Close THROUGH the FVG (beyond the far side) before CHoCH =
  FVG MITIGATED / INVERTED: filled + reverses back to the
  entry side = Inversion FVG (valid, +5, entry at the inverted
  FVG); filled + stays through = MITIGATED, back to STATE 3
  (await a new FVG) or STATE 1 if displacement invalidated.
- After CHoCH, a close INSIDE the FVG band = the retracement
  arriving = entry trigger (LIMIT), NOT invalidation.  A
  close THROUGH the far side after CHoCH = the level failed
  (invalid), unless it reverses back = inversion (valid).

TIME OVERLAP (CHoCH + FVG must overlap in time):
- CHoCH/BOS within <= 3 M15 bars (45 min) OR <= 6 M5 bars
  (30 min) AFTER displacement FVG formation.  CHoCH > 3 M15
  bars after the FVG = FVG STALE ("FVG stale, CHoCH too
  late, awaiting new FVG"), back to STATE 3.
- FVG must be unmitigated-or-inverted at CHoCH time: a fill
  before CHoCH without reversal = mitigated, invalid.
- Retracement window: after CHoCH/BOS, price must retrace
  into the FVG within <= 3 M15 bars for entry (STATE 5).  No
  retracement in 3 bars + price > 1.0 ATR from the FVG =
  complex-pullback check (FVG unmitigated + BOS holds ->
  extend to 12 M15 bars) else MISSED ("missed retracement,
  FVG left behind, awaiting new setup"), back to STATE 1 / 3,
  do NOT chase.
- CHoCH BEFORE the FVG: still valid IF the FVG forms within
  1 M15 bar after CHoCH and the CHoCH break price is within
  the FVG.  FVG > 1 bar after CHoCH = invalid, CHoCH stale.

Transition STATE 4 -> STATE 5: ALL of CHoCH/BOS valid + FVG
valid + price overlap + time overlap + FVG unmitigated-or-
inverted + retracement into FVG (or entry at FVG on confirm
close).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction

import numpy as np
import pandas as pd

from .multitf import find_swings
from .zones import SWING_N
from .patterns import trend_bias

BREAK_MIN_ATR = 0.1
BREAK_BODY_WICK_MIN = 1.2
PRICE_OVERLAP_ATR = 0.25
PRICE_FAR_ATR = 0.5
TIME_OVERLAP_M15 = 3
TIME_OVERLAP_M5 = 6
RETRACE_WINDOW_M15 = 3
COMPLEX_WINDOW_M15 = 12
CHoCH_BEFORE_FVG_MAX = 1
MISSED_RUNAWAY_ATR = 1.0
CHoCH_ADJ = 10.0
MSB_ADJ = 15.0
INVERSION_ADJ = 5.0

#: STATE 4 decisions that DEFER the trade (survey 3.4): the
#: retracement / structure is still awaited — the setup is
#: re-evaluated on the next fire, its lifecycle untouched.
CONFIRM_WAIT_DECISIONS = frozenset({
    "wait_retracement", "wait_structure", "wait_fvg",
    "complex_pullback",
})

#: STATE 4 decisions that KILL the chain for this fire
#: (survey 3.4): the setup is dead — MISSED means do NOT chase.
CONFIRM_DEAD_DECISIONS = frozenset({
    "stale", "mitigated", "missed", "invalid",
})


def _strict_num(value) -> float | None:
    """Stored-value finite number or None (geo6b): a float
    subclass stored 10 claiming ATR 1000 stretched every
    overlap/missed distance; base-class conversion judges
    the stored value, honest numpy/Decimal/Fraction measure
    the same, bool/string/junk never coerce."""
    if isinstance(value, (bool, np.bool_, str, bytes)):
        return None
    try:
        if isinstance(value, float):
            out = float.__float__(value)
        elif isinstance(value, int):
            out = float(int.__int__(value))
        elif isinstance(value, np.floating):
            out = np.floating.__float__(value)
        elif isinstance(value, np.integer):
            out = float(np.integer.__int__(value))
        elif isinstance(value, Decimal):
            out = Decimal.__float__(value)
        elif isinstance(value, Fraction):
            # geo7b: __float__ reads numerator/denominator
            # property claims; judge the stored pair.
            pair = _fraction_pair(value)
            if pair is None:
                return None
            out = float(Fraction(pair[0], pair[1]))
        else:
            return None
    except Exception:  # noqa: BLE001 - unreadable stored value
        return None
    return out if math.isfinite(out) else None


def _exact_direction(value) -> int | None:
    """Exact stored +/-1 (geo6b): int subclass stored 999
    claiming -1 via __int__/__eq__ proved a false
    other-direction verdict and dropped the dead gate."""
    if isinstance(value, (bool, np.bool_)):
        return None
    if isinstance(value, int):
        stored = int.__int__(value)
    elif isinstance(value, np.integer):
        stored = np.integer.__int__(value)
    else:
        return None
    return stored if stored in (1, -1) else None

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
        except Exception:  # noqa: BLE001,S110 - not QP dress
            pass
    for _tok14 in _re13.findall(r"xn--[A-Za-z0-9_-]+", raw):
        try:
            _add(_tok14.encode("ascii").decode("idna"))
        except Exception:  # noqa: BLE001 - uncomparable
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


_CONF_PINNED = (
    "_fold_vocab", "_canon_vocab", "_fold_plain",
    "_VOCAB_SYNONYMS", "_KNOWN_VOCAB", "_DIRECTION_WORDS",
    "_strict_num", "_exact_frac", "_stored_dict",
    "_stored_frame", "_carried_dissent", "_affix_core",
    "_cap_ceiling", "_cap_floor", "_cap_ceiling_exact",
    "find_swings", "trend_bias", "SWING_N",
    "BREAK_MIN_ATR", "BREAK_BODY_WICK_MIN", "PRICE_FAR_ATR",
    "TIME_OVERLAP_M15", "RETRACE_WINDOW_M15",
    "COMPLEX_WINDOW_M15", "CHoCH_BEFORE_FVG_MAX",
    "MISSED_RUNAWAY_ATR", "CHoCH_ADJ", "MSB_ADJ",
    "INVERSION_ADJ", "CONFIRM_WAIT_DECISIONS",
    "CONFIRM_DEAD_DECISIONS")
_CONF_PINNED = _CONF_PINNED + ("_fold13_plain_cached", "_fold13_candidates_cached", "_secret13_shaped_cached", 
    "_pin_snapshot", "_pin_restore", "_fold13_plain",
    "_fold13_candidates", "_embedded13_pairs", "_secret13_shaped",
    "_CONF13", "_CONF13_ALT", "_SMALL13", "_LEET13", "math",
    "unicodedata", "np", "pd", "ConfirmVerdict", "_direction_word",
    "_direction_dissent", "_canonical_decision", "_decode_vocab_text",
    "_singular_token", "_CONFUSABLES", "_LEET", "_SMALL_CAPS",
    "_AFFIX_TOKENS", "_HONEST_KEYS", "_DIRECTION_CORES",
    "_LEVEL_CORES", "_VERDICT_CORES", "_DIRECTION_KEYS",
    "_fraction_pair", "_decimal_exact", "_evaluate_confirmation_impl",
    "evaluate_confirmation", "confirmation_gate_action",
    "_confirmation_gate_action_impl", "_exact_direction",
    "_last_opposing_swing", "_prior_trend", "_body_wick", "_fvg_state",
    "_find_breaks",
)


def _canonical_decision(value) -> str:
    """Decision vocabulary from the STORED text (geo6b):
    respellings bind as the decision they store.  Nested
    wrappers and generator/set containers (geo11b/geo12b)
    carry the verdict they wrap; a container callback
    rebinding the vocab helpers mid-walk re-judges nothing
    (raw text is collected, globals restored, then folded).
    Unknown stored text stays unknown."""
    if isinstance(value, str):
        return _fold_vocab(value)
    _restore13 = _pin_restore
    pin = _pin_snapshot(_CONF_PINNED)
    found_raw = []

    def _walk(v, depth):
        if depth > 4 or len(found_raw) > 100:
            return
        if isinstance(v, str):
            found_raw.append(str.__str__(v))
        elif isinstance(v, dict):
            _restore13(pin)
            snap = _stored_dict(v) or {}
            for k, item in snap.items():
                if _affix_core(k) in _VERDICT_CORES:
                    _walk(item, depth + 1)
                else:
                    found_raw.append(k)
        elif isinstance(v, (list, tuple, set, frozenset)):
            items = (list.__iter__(v) if isinstance(v, list)
                     else tuple.__iter__(v)
                     if isinstance(v, tuple)
                     else set.__iter__(v)
                     if isinstance(v, set)
                     else frozenset.__iter__(v))
            for item in items:
                _walk(item, depth + 1)
        elif v is not None and not isinstance(
                v, (bool, int, float, bytes)):
            # Generator/other iterable wrapper (geo13b):
            # walk twice — a container flipping after the
            # gate probe tells both truths; descriptor
            # dress with no stored verdict reads invalid.
            for _walk13 in range(2):
                try:
                    iterator = iter(v)
                except Exception:  # noqa: BLE001 - descriptor
                    found_raw.append("invalid")
                    return
                for _ in range(101):
                    try:
                        item = next(iterator)
                    except StopIteration:
                        break
                    except Exception:  # noqa: BLE001 - dying
                        found_raw.append("invalid")
                        break
                    _restore13(pin)
                    _walk(item, depth + 1)

    try:
        _walk(value, 0)
    finally:
        _restore13(pin)
    found = [_fold_vocab(raw) for raw in found_raw]
    for group in (("missed", "stale", "mitigated", "invalid"),
                  ("wait_retracement", "wait_structure",
                   "wait_fvg", "complex_pullback")):
        for item in found:
            if item in group:
                return item
    return found[0] if found else ""


def _stored_dict(value) -> dict | None:
    """Snapshot of a dict's stored items, read once (geo6b):
    .get claims / TOCTOU flips are judged on stored items."""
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


def _cap_ceiling(value, canonical: float) -> float:
    """Measured chase cap as a ceiling, re-judged at use
    (geo5b): looser/NaN/inf mutation falls back to canonical."""
    out = _strict_num(value)
    return out if out is not None and 0.0 < out <= canonical \
        else canonical


def _cap_floor(value, canonical: float, hi: float) -> float:
    out = _strict_num(value)
    return out if out is not None and canonical <= out <= hi \
        else canonical


def _cap_ceiling_exact(value, canonical: float) -> Fraction:
    """Ceiling cap judged exact (geo9b): dress a hair under
    the canonical bound rounded onto it in float."""
    exact = _exact_frac(value)
    canon = Fraction(str(canonical))
    if exact is None or exact <= 0:
        return canon
    return min(exact, canon)


def _confirmation_gate_action_impl(confirm_decision, *, direction: int,
                             verdict_direction: int
                             ) -> tuple[str, str]:
    """The STATE 4 verdict as a live order-path action.

    Returns ``("proceed", "")`` when the machine has nothing to
    say: no verdict (it never evaluated — no sweep + displacement
    on the entry frame), ``"confirm"`` (STATE 4 -> STATE 5), a
    verdict in the OTHER direction (the machine evaluated the
    verdict's direction, never the candidate's opposite one), or
    a verdict this gate does not know (fail-open — an unknown
    verdict never refuses a trade by itself).  ``("wait",
    "path.confirmation_wait")`` when the retracement / structure
    is still awaited; ``("dead", "path.confirmation_dead")``
    when the chain is dead.
    """
    decision = _canonical_decision(confirm_decision)
    # Embedded duplicate-key JSON direction dissent
    # (geo13b) binds beside the exact claim.
    _cand13 = _direction_word(direction)
    if _cand13 is not None and isinstance(
            confirm_decision, str) and \
            _embedded13_dissent(confirm_decision, _cand13):
        return "dead", "path.confirmation_dead"
    if not decision or decision == "confirm":
        return "proceed", ""
    # Synonym direction words (geo10b) speak to their own
    # side; junk still cannot prove other-side.
    cand_dir = _direction_word(direction)
    verdict_dir = _direction_word(verdict_direction)
    # A verdict in the OTHER direction does not speak to this
    # candidate.  Junk direction on either side cannot prove
    # that, so a dead/wait verdict binds (geo5b: NaN crashed,
    # "MISSED"/"missed " read unknown and proceeded — the
    # do-not-chase verdict silently dropped).
    if cand_dir is not None and verdict_dir is not None \
            and cand_dir != verdict_dir:
        return "proceed", ""
    # Canonical verdicts from the code (geo8b): rebound/
    # emptied module sets dropped the do-not-chase gate.
    if decision in ("stale", "mitigated", "missed", "invalid"):
        return "dead", "path.confirmation_dead"
    if decision in ("wait_retracement", "wait_structure",
                    "wait_fvg", "complex_pullback"):
        return "wait", "path.confirmation_wait"
    return "proceed", ""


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


def _g15_bad_text(text, prose=False) -> bool:
    """Dissent / forged authority / bare pass-pwd dress."""
    if type(text) is not str or not text:
        return False
    if len(text) > 2048:
        text = text[:2048]
    if _geo17_bad(text, prose=prose) \
            or _geo18_bad(text, prose=prose):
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
            "_g15_bad_text", "_geo17_bad", "_geo18_bad",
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


def confirmation_gate_action(confirm_decision, *, direction: int,
                             verdict_direction: int
                             ) -> tuple[str, str]:
    """Public gate: module globals pinned (geo12b) so a
    container callback rebinding helpers/constants
    mid-judgement cannot re-judge the verdict."""
    # Geo15b: chunked/NATO/braille dissent, forged
    # authority, bare pass/pwd and container stored
    # dissent never proceed; honest containers stand.
    if direction == verdict_direction \
            and _g15_scan(confirm_decision):
        return ("dead", "path.confirmation_dead")
    _restore13 = _pin_restore
    pin = _pin_snapshot(_CONF_PINNED)
    try:
        return _confirmation_gate_action_impl(
            _g15_unwrap(confirm_decision)
            if _g15_items(confirm_decision) is not None
            else confirm_decision,
            direction=direction,
            verdict_direction=verdict_direction)
    finally:
        _restore13(pin)


@dataclass
class ConfirmVerdict:
    """One STATE 4 evaluation."""

    decision: str = "wait_structure"  # confirm | wait_retracement |
    # wait_fvg | wait_structure | stale | mitigated | missed |
    # invalid | complex_pullback
    kind: str = "none"  # choch | bos | msb | none
    break_price: float | None = None
    break_pos: int = -1
    choch_extreme: float | None = None
    fvg: dict = field(default_factory=dict)
    inversion: bool = False
    overlap_atr: float = 0.0
    bars_after_fvg: int = 0
    bars_since_choch: int = 0
    retraced: bool = False
    entry_price: float | None = None
    score_adj: float = 0.0
    flags: list = field(default_factory=list)
    log: str = ""


def _last_opposing_swing(frame, pos: int, direction: int):
    """Last opposing swing before bar ``pos`` (exclusive).

    Long: last swing HIGH (the LH to break for CHoCH, the HH
    for BOS).  Short: last swing LOW.  Returns (price, kind)
    where kind is informational only.
    """
    if pos < 2 * SWING_N + 5:
        return None
    sub = frame.iloc[:pos]
    try:
        highs, lows = find_swings(
            sub["high"].to_numpy(dtype=float),
            sub["low"].to_numpy(dtype=float), SWING_N)
    except Exception:  # noqa: BLE001 - hostile frame shape
        return None
    if direction > 0:
        return float(highs[-1][1]) if highs else None
    return float(lows[-1][1]) if lows else None


def _prior_trend(frame, pos: int) -> int:
    """Trend before bar ``pos`` (exclusive): +1 / -1 / 0."""
    if pos < 2 * SWING_N + 5:
        return 0
    try:
        return int(trend_bias(frame.iloc[:pos])["bias"])
    except Exception:  # noqa: BLE001 - corrupt frame, fail closed
        return 0


def _body_wick(row) -> float:
    # Stored values only (geo6b): a lying float element
    # claiming a body-dominated bar is judged stored.
    vals = [_strict_num(row[k])
            for k in ("open", "high", "low", "close")]
    if any(v is None or v <= 0 for v in vals):
        return 0.0  # corrupt bar is never body-dominated
    o, h, l, c = vals
    body = abs(c - o)
    wick = (h - max(o, c)) + (min(o, c) - l)
    return body / wick if wick > 0 else float("inf")


def _fvg_state(frame, fvg: dict, direction: int, *,
               upto_pos: int | None = None) -> str:
    """FVG state over bars after formation up to ``upto_pos``:
    'clean' (no close inside / through), 'filled' (a close
    inside or through, price stayed through), 'inverted'
    (filled, then a close back on the entry side)."""
    if not fvg:
        return "missing"
    top, bottom = _strict_num(fvg.get("top")), \
        _strict_num(fvg.get("bottom"))
    bar_pos_v = _strict_num(fvg.get("bar_pos", -1))
    if top is None or bottom is None or bar_pos_v is None \
            or bar_pos_v != int(bar_pos_v):
        return "filled"  # corrupt reference: fail closed
    start = int(bar_pos_v) + 1
    end = len(frame) - 1 if upto_pos is None \
        else min(upto_pos, len(frame) - 1)
    if start > end:
        return "clean"
    c = frame["close"].to_numpy(dtype=float)
    filled_at = None
    for i in range(start, end + 1):
        if bottom <= float(c[i]) <= top:
            filled_at = i
            break
        # Close THROUGH the far side also fills the FVG.
        if direction > 0 and float(c[i]) < bottom:
            filled_at = i
            break
        if direction < 0 and float(c[i]) > top:
            filled_at = i
            break
    if filled_at is None:
        return "clean"
    # Inversion: a later close back on the entry side.
    for i in range(filled_at + 1, end + 1):
        if direction > 0 and float(c[i]) > top:
            return "inverted"
        if direction < 0 and float(c[i]) < bottom:
            return "inverted"
    return "filled"


def _find_breaks(frame, direction: int, atr: float, *,
                 start_pos: int, end_pos: int) -> list[dict]:
    """CHoCH / BOS break events in [start_pos, end_pos].

    Each event: close beyond the last opposing swing by
    >= 0.1 ATR, break bar body/wick >= 1.2, close in the break
    direction.  Wick-only breaks are excluded by the close
    requirement.  Kind: CHoCH when the prior trend opposes the
    break (or is flat — first break out of a range), BOS when
    the prior trend already runs with the break.
    """
    out = []
    for pos in range(start_pos, end_pos + 1):
        swing = _last_opposing_swing(frame, pos, direction)
        if swing is None:
            continue
        row = frame.iloc[pos]
        close = float(row["close"])
        if not np.isfinite(close) or close <= 0 \
                or not np.isfinite(swing) or swing <= 0:
            continue
        beyond = (close - swing) * direction / atr
        if not np.isfinite(beyond) or beyond < _cap_floor(
                BREAK_MIN_ATR, 0.1, 2.0):
            continue
        if _body_wick(row) < _cap_floor(
                BREAK_BODY_WICK_MIN, 1.2, 10.0):
            continue
        trend = _prior_trend(frame, pos)
        kind = "bos" if trend == direction else "choch"
        out.append({"pos": pos, "price": close, "swing": swing,
                    "kind": kind, "beyond_atr": beyond,
                    "ts": str(frame.index[pos])})
    return out


def _evaluate_confirmation_impl(frame, *, displacement, direction: int,
                          atr: float) -> ConfirmVerdict:
    """STATE 4: CHoCH/BOS + FVG price + time overlap."""
    _restore13 = _pin_restore
    _pin = _pin_snapshot(_CONF_PINNED)
    base = ConfirmVerdict()
    atr_e = _exact_frac(atr)
    atr_v = _strict_num(atr)
    dir_v = _exact_direction(direction)
    try:
        n_bars = pd.DataFrame.__len__(frame) \
            if isinstance(frame, pd.DataFrame) else 0
    except Exception:  # noqa: BLE001 - hostile frame shape
        n_bars = 0
    if frame is None or n_bars < 2 or atr_v is None \
            or atr_v <= 0 or dir_v is None:
        base.decision = "invalid"
        base.log = "no bars for STATE 4 confirmation"
        return base
    atr, direction = atr_v, dir_v
    # Snapshot read-once (geo6b): displacement/FVG dicts judged
    # on stored items; the frame is copied into a plain frame
    # from validated arrays so a lying/masked frame cannot
    # shift bars between the break search and the missed
    # distance, and corrupt bars invalidate instead of
    # crashing or confirming blind.
    disp = _stored_dict(displacement) or {}
    fvg = _stored_dict(disp.get("fvg")) or {}
    if not fvg:
        base.decision = "wait_fvg"
        base.log = "FVG without CHoCH/BOS — awaiting FVG"
        return base
    # Snapshot FVG geometry + direction dissent BEFORE the
    # frame read (geo10b): an index-comparison callback
    # mutating the shared FVG-top Fraction from foreign
    # scale to near re-priced the geometry after validation.
    _fvg_snap = {k: (_strict_num(fvg.get(k)),
                     _exact_frac(fvg.get(k)))
                 for k in ("top", "bottom", "ce", "bar_pos")}
    # Affix twins (geo12b): usd_side / decision2 /
    # usd_confirmation_candle / xau_chase level dissent
    # binds like the plain keys.
    _verdicts = [v for k, v in disp.items()
                 if _affix_core(k) in _VERDICT_CORES]
    _dissent = _carried_dissent(disp, direction) \
        or any(_embedded13_dissent(_v, direction)
               for _v in _verdicts if isinstance(_v, str)) \
        or _carried_dissent(fvg, direction) \
        or any(_canonical_decision(v) in (
            "missed", "stale", "mitigated", "invalid",
            "wait_retracement", "wait_structure",
            "wait_fvg", "complex_pullback")
            for v in _verdicts) \
        or any(v is False for k, v in disp.items()
               if _affix_core(k) in (
                   "confirmation_candle", "confirmed")) \
        or any(_strict_num(v) is None
               or not 0.5 <= _strict_num(v) / max(
                   _fvg_snap["top"][0] or 1.0, 1e-9) <= 2.0
               for snap_ in (disp, fvg)
               for k, v in snap_.items()
               if _affix_core(k) in _LEVEL_CORES
               and k not in ("entry_price",)
               and _affix_core(k) != "chase_distance")
    _restore13(_pin)
    if _dissent:
        base.decision = "invalid"
        base.log = ("STATE 4: displacement/FVG direction "
                    "dissents from the trade — invalid")
        return base
    try:
        stored = _stored_frame(frame)
        if stored is None:
            raise ValueError("corrupt OHLC shape")
        index, arrays = stored
        if not all(np.all(np.isfinite(a)) and np.all(a > 0)
                   and np.all(a <= 1e7)
                   for a in arrays.values()) \
                or not np.all(arrays["high"] >= np.maximum(
                    arrays["open"], arrays["close"])) \
                or not np.all(arrays["low"] <= np.minimum(
                    arrays["open"], arrays["close"])):
            raise ValueError("corrupt OHLC bars")
        frame = pd.DataFrame(arrays, index=index)
        _restore13(_pin)
    except Exception:  # noqa: BLE001 - corrupt frame, fail closed
        base.decision = "invalid"
        base.log = ("STATE 4: corrupt entry-clock frame — "
                    "chase distance unmeasurable, invalid")
        return base
    n = n_bars
    top, top_e = _fvg_snap["top"]
    bottom, bottom_e = _fvg_snap["bottom"]
    fvg_pos_v = _fvg_snap["bar_pos"][0] \
        if "bar_pos" in fvg else -1.0
    _last_close = float(arrays["close"][-1]) if n else 0.0
    if top is None or bottom is None or top <= 0 or bottom <= 0 \
            or top < bottom \
            or fvg_pos_v is None \
            or fvg_pos_v != int(fvg_pos_v) \
            or not 0 <= int(fvg_pos_v) < n \
            or not _last_close * 0.5 <= bottom \
            or not top <= _last_close * 2.0 \
            or not bottom * 1e-5 < atr <= top * 0.5:
        # Corrupt FVG reference / degenerate ATR (geo5b): the
        # overlap and missed distances measured against it are
        # fiction — invalid, never wait/confirm on junk.
        base.decision = "invalid"
        base.log = ("STATE 4: FVG geometry or ATR degenerate — "
                    "chase distance unmeasurable, invalid")
        return base
    fvg_pos = int(fvg_pos_v)
    # Plain snapshot values ride out: no lying element can
    # re-price the FVG for the STATE 5 consumer.
    fvg = dict(fvg, top=top, bottom=bottom, bar_pos=fvg_pos,
               ce=_fvg_snap["ce"][0])
    base.fvg = fvg
    # Break events from 1 bar before FVG formation (CHoCH-before-
    # FVG case) to the last bar.
    breaks = _find_breaks(frame, direction, atr,
                          start_pos=max(0, fvg_pos - 1), end_pos=n - 1)
    if not breaks:
        # CHoCH without FVG is the mirror case; here the FVG
        # exists but no structure break yet.
        base.decision = "wait_structure"
        base.log = "FVG without CHoCH/BOS — awaiting structure"
        return base
    # MSB: a CHoCH event followed by a BOS event, same direction.
    kinds = [b["kind"] for b in breaks]
    msb = "choch" in kinds and "bos" in kinds and \
        kinds.index("bos") > kinds.index("choch")
    first = breaks[0]
    # CHoCH-before-FVG: valid only if the FVG forms within 1 bar
    # after CHoCH and the break price is inside the FVG.
    if first["pos"] < fvg_pos:
        if fvg_pos - first["pos"] > _cap_ceiling(
                CHoCH_BEFORE_FVG_MAX, 1.0):
            base.decision = "stale"
            base.log = ("CHoCH stale: FVG formed > 1 M15 bar "
                        "after CHoCH — awaiting new FVG")
            return base
        if not (bottom <= first["price"] <= top):
            base.decision = "stale"
            base.log = ("CHoCH before FVG but break price outside "
                        "the FVG — CHoCH stale")
            return base
        base.flags.append("choch_before_fvg")
    # Time overlap: break within <= 3 M15 bars after FVG.
    bars_after = first["pos"] - fvg_pos
    base.bars_after_fvg = max(0, bars_after)
    if bars_after > _cap_ceiling(TIME_OVERLAP_M15, 3.0):
        base.decision = "stale"
        base.log = (f"FVG stale, CHoCH too late "
                    f"({bars_after} M15 bars after FVG > 3) — "
                    "awaiting new FVG")
        return base
    # FVG state AT CHoCH time: unmitigated-or-inverted only.
    # The CHoCH bar itself is EXCLUDED: its close inside the
    # FVG is the price overlap, not a pre-CHoCH fill.
    state_at_choch = _fvg_state(frame, fvg, direction,
                                upto_pos=first["pos"] - 1)
    if state_at_choch == "filled":
        # The CHoCH bar itself closes back on the entry side
        # (above the FVG top for a long / below the bottom
        # for a short): the fill inverted AT the CHoCH bar —
        # that is an inversion, not a mitigation.
        choch_close = float(frame["close"].iloc[first["pos"]])
        reversed_at_choch = (choch_close > top) \
            if direction > 0 else (choch_close < bottom)
        if reversed_at_choch:
            state_at_choch = "inverted"
    if state_at_choch == "filled":
        base.decision = "mitigated"
        base.log = ("FVG mitigated before CHoCH, invalidated — "
                    "back to STATE 3 (await new FVG)")
        return base
    if state_at_choch == "inverted":
        base.inversion = True
        base.score_adj += _cap_ceiling(INVERSION_ADJ, 5.0)
        base.flags.append("inversion_fvg")
    # Price overlap: break price within FVG or <= 0.25 ATR of an
    # FVG edge.  > 0.5 ATR away = wait for retracement.
    if bottom <= first["price"] <= top:
        overlap = 0.0
    else:
        overlap = min(abs(first["price"] - top),
                      abs(first["price"] - bottom)) / atr
    base.overlap_atr = overlap
    overlap_e = (
        Fraction(0) if bottom_e is not None
        and top_e is not None
        and bottom_e <= Fraction(first["price"]) <= top_e
        else min(abs(Fraction(first["price"]) - top_e),
                 abs(Fraction(first["price"]) - bottom_e)) / atr_e
        if top_e is not None and bottom_e is not None
        and atr_e is not None and atr_e > 0 else None)
    base.break_price = first["price"]
    base.break_pos = first["pos"]
    # CHoCH extreme = the broken swing level (BOS-hold reference).
    base.choch_extreme = float(first["swing"])
    if (overlap_e is not None and overlap_e
            > _cap_ceiling_exact(PRICE_FAR_ATR, 0.5)) or (
            overlap_e is None
            and overlap > _cap_ceiling(PRICE_FAR_ATR, 0.5)):
        base.decision = "wait_retracement"
        base.kind = "msb" if msb else first["kind"]
        base.log = (f"CHoCH far from FVG, no overlap "
                    f"({overlap:.2f} ATR > 0.5), awaiting "
                    "retracement into FVG")
        return base
    # Kind + score: CHoCH +10 vs BOS; MSB +15 (strongest).
    if msb:
        base.kind = "msb"
        base.score_adj += _cap_ceiling(MSB_ADJ, 15.0)
    elif first["kind"] == "choch":
        base.kind = "choch"
        base.score_adj += _cap_ceiling(CHoCH_ADJ, 10.0)
    else:
        base.kind = "bos"
    # Retracement: after CHoCH, a close inside the FVG band =
    # the retracement arriving (LIMIT entry trigger).  A close
    # THROUGH the far side after CHoCH = level failed (unless
    # it reverses = inversion, still valid).
    bars_since = (n - 1) - first["pos"]
    base.bars_since_choch = bars_since
    c = frame["close"].to_numpy(dtype=float)
    retraced = False
    through = False
    for i in range(first["pos"] + 1, n):
        if bottom <= float(c[i]) <= top:
            retraced = True
            break
        if direction > 0 and float(c[i]) < bottom:
            through = True
            break
        if direction < 0 and float(c[i]) > top:
            through = True
            break
    base.retraced = retraced
    if through and not retraced:
        # Through + reversal = inversion; through + stays = fail.
        state_now = _fvg_state(frame, fvg, direction)
        if state_now == "inverted":
            base.inversion = True
            base.score_adj += _cap_ceiling(INVERSION_ADJ, 5.0)
            base.flags.append("inversion_fvg")
        else:
            base.decision = "mitigated"
            base.log = ("FVG mitigated: price closed through the "
                        "FVG after CHoCH — back to STATE 3")
            return base
    if retraced or base.inversion:
        base.decision = "confirm"
        ce_v = _strict_num(fvg.get("ce", (top + bottom) / 2.0))
        base.entry_price = ce_v if ce_v is not None \
            and bottom <= ce_v <= top else (top + bottom) / 2.0
        base.log = (f"STATE 4 confirmed: {base.kind.upper()} "
                    f"{first['price']:.1f} + FVG "
                    f"{bottom:.1f}-{top:.1f}, overlap "
                    f"{overlap:.1f} ATR, time "
                    f"{max(0, bars_after)} M15 bars, -> STATE 5 "
                    "Entry")
        return base
    # No retracement yet: normal window (3 M15) vs complex
    # pullback (12 M15, FVG unmitigated + BOS holds).
    last_close = float(c[-1])
    dist_to_fvg = 0.0 if bottom <= last_close <= top else \
        min(abs(last_close - top), abs(last_close - bottom)) / atr
    dist_to_fvg_e = (
        Fraction(0) if bottom_e is not None
        and top_e is not None
        and bottom_e <= Fraction(last_close) <= top_e
        else min(abs(Fraction(last_close) - top_e),
                 abs(Fraction(last_close) - bottom_e)) / atr_e
        if top_e is not None and bottom_e is not None
        and atr_e is not None and atr_e > 0 else None)
    bos_holds = True
    # BOS holds = no close back through the CHoCH extreme
    # (the broken swing level) after CHoCH.
    for i in range(first["pos"] + 1, n):
        if direction > 0 and float(c[i]) < first["swing"]:
            bos_holds = False
            break
        if direction < 0 and float(c[i]) > first["swing"]:
            bos_holds = False
            break
    if not bos_holds:
        base.decision = "invalid"
        base.log = ("BOS broken: price closed back through the "
                    "CHoCH extreme — invalidate, back to STATE 1")
        return base
    state_now = _fvg_state(frame, fvg, direction)
    if state_now == "filled":
        base.decision = "mitigated"
        base.log = ("FVG mitigated while awaiting retracement — "
                    "back to STATE 3")
        return base
    if bars_since <= _cap_ceiling(RETRACE_WINDOW_M15, 3.0):
        base.decision = "wait_retracement"
        base.log = ("CHoCH without retracement yet — awaiting "
                    "retracement into FVG "
                    f"({bars_since}/3 M15 bars)")
        return base
    if bars_since <= _cap_ceiling(COMPLEX_WINDOW_M15, 12.0):
        base.decision = "complex_pullback"
        base.flags.append("complex_pullback")
        base.log = ("complex pullback, FVG unmitigated, BOS "
                    "holds, window extended to 12 M15")
        return base
    if (dist_to_fvg_e is not None and dist_to_fvg_e
            > _cap_ceiling_exact(MISSED_RUNAWAY_ATR, 1.0)) or (
            dist_to_fvg_e is None and dist_to_fvg
            > _cap_ceiling(MISSED_RUNAWAY_ATR, 1.0)):
        base.decision = "missed"
        base.log = (f"missed retracement, FVG left behind "
                    f"(price {dist_to_fvg:.1f} ATR away, "
                    f"{bars_since} M15 bars) — no chase")
        return base
    base.decision = "missed"
    base.log = ("retracement window exhausted (12 M15 bars, "
                "complex pullback) — awaiting new setup")
    return base


def evaluate_confirmation(frame, *, displacement, direction: int,
                          atr: float) -> ConfirmVerdict:
    """Public STATE 4: globals pinned (geo12b) against
    callback rebinding mid-judgement."""
    _restore13 = _pin_restore
    pin = _pin_snapshot(_CONF_PINNED)
    try:
        return _evaluate_confirmation_impl(
            frame, displacement=displacement,
            direction=direction, atr=atr)
    finally:
        _restore13(pin)
