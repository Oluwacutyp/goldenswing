"""Manipulation-leg / liquidity-test filter — entry selection, NOT a veto.

A real trader reads the market, not just the setup.  When price
approaches a prior high/low (liquidity — the Asia range edge, a
confirmed swing level), the FIRST interpretation is a sweep /
manipulation candidate, NOT a breakout to chase:

- Test FAILS (wick beyond the level, close back inside, no
  follow-through) -> the push was manipulation.  The engine does
  NOT enter in the push direction by chasing past the level.  It
  waits for the post-manipulation retest (entry AT the level) or the
  real leg, and reversal setups in the opposite direction stay open.
- Test HOLDS (close beyond the level with displacement, and the
  next bar holds beyond it) -> the break is real.  Breakout entries
  are allowed again.

This is ENTRY SELECTION, not a veto and not an AMD veto: AMD stays a
tag, never a gate.  The filter blocks only the CHASE — an entry
beyond a level whose most recent test failed.  Retest entries (at
the level) and opposite-direction reversals always pass.  Once the
test resolves (real break holds, or the failed test ages out), the
block lifts on its own.

Pure function of closed bars: no persistent state, nothing to
desync.  The caller (the MT5 runner's signal path) passes the
closed frame on the trade's OWN entry clock, the signal's
direction / entry level / ATR, and gets ``(blocked, reason)`` —
an H1 sweep failure is not the same fact as an M15 sweep
failure, so the frame is never H1 by default (survey
finding 2.2).
"""
from __future__ import annotations

import math
import unicodedata
from decimal import Decimal
from fractions import Fraction

import numpy as np
import pandas as pd

from ..reader.session_timeframes import session_of
from .hierarchy import TF_MINUTES
from ..playbooks.common import confirmed_swings

#: How far back a level test still counts, in H1 bars.  What the
#: number MEANS is 8 hours of market time — a failed test older
#: than this is stale, the market has moved on — so on another
#: clock the same window is more bars (see :func:`_lookback_bars`):
#: 8 H1 bars, 32 M15 bars, 96 M5 bars.  The window is time, not
#: bars; keeping "8 bars" on every clock would shrink the
#: protection to 40 minutes on M5.
LOOKBACK_BARS = 8
#: A sweep must wick beyond the level by this x ATR to count (dust
#: wicks are not manipulation).
SWEEP_MARGIN_ATR = 0.10
#: A confirmed break needs this body (displacement, not a drift).
BREAK_BODY_ATR = 0.5
#: An entry beyond the level by more than this x ATR is a chase.
CHASE_TOLERANCE_ATR = 0.25


def _strict_num(value) -> float | None:
    """Stored-value finite number or None (geo5b/geo6b):
    bool/str/NaN/inf are corrupt, never coerced, and a float
    subclass stored 103 claiming at-level 102 (or stored ATR
    1 claiming 100, stretching the chase tolerance) is judged
    on the STORED value via base-class conversion — honest
    numpy/Decimal/Fraction producers measure the same."""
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



def _index_strictly_increasing(index) -> bool:
    """One bar, one timestamp, in order (geo13b): exact
    stored stamp types only — evil-int/datetime dress
    claiming order over a duplicated bar is corrupt."""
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
    claiming +1 via __int__/__eq__ flipped the push side."""
    if isinstance(value, (bool, np.bool_)):
        return None
    if isinstance(value, int):
        stored = int.__int__(value)
    elif isinstance(value, np.integer):
        stored = np.integer.__int__(value)
    else:
        return None
    return stored if stored in (1, -1) else None


def _cap_ceiling(value, canonical: float) -> float:
    """Measured cap as a ceiling, re-judged at use (geo5b):
    tighter honoured, looser/NaN/inf/string mutation falls
    back to canonical instead of unblocking the chase."""
    out = _strict_num(value)
    return out if out is not None and 0.0 < out <= canonical \
        else canonical


def _cap_ceiling_exact(value, canonical: float) -> Fraction:
    """Ceiling cap judged exact (geo9b): dress a hair under
    the canonical tolerance rounded onto it in float."""
    exact = _exact_frac(value)
    canon = Fraction(str(canonical))
    if exact is None or exact <= 0:
        return canon
    return min(exact, canon)


def _cap_floor(value, canonical: float, hi: float) -> float:
    """Measured threshold as a floor: a smaller mutation would
    lift the block on weaker evidence, so it falls back."""
    out = _strict_num(value)
    return out if out is not None and canonical <= out <= hi \
        else canonical


def _asia_range(highs, lows, index) -> tuple[float, float] | None:
    """High/low of the most recent Asia session block in the
    snapshot arrays.  Today's Asia block if present, else
    yesterday's (the frame may start after Asia opened).  None
    when no Asia bar exists at all."""
    sessions = [session_of(ts)[0] for ts in index]
    asia_idx = [i for i, s in enumerate(sessions) if s == "asia"]
    if not asia_idx:
        return None
    # Most recent Asia block = the trailing run of Asia bars ending
    # at the last Asia bar (the block is contiguous by construction).
    last_asia = asia_idx[-1]
    start = last_asia
    while start - 1 >= 0 and sessions[start - 1] == "asia":
        start -= 1
    hi = _strict_num(float(np.max(highs[start:last_asia + 1])))
    lo = _strict_num(float(np.min(lows[start:last_asia + 1])))
    if hi is None or lo is None or hi <= 0 or lo <= 0 or hi < lo:
        return None
    return hi, lo


def _key_levels(o, h, l, c, index) -> list[dict]:
    """Liquidity levels from the snapshot arrays: Asia range
    edges + most recent swing high/low.  Each level carries
    its push direction (beyond the level = the manipulation
    push direction for a high, the mirror for a low)."""
    levels: list[dict] = []
    rng = _asia_range(h, l, index)
    if rng is not None:
        hi, lo = rng
        levels.append({"level": hi, "push": 1, "label": "asia_high"})
        levels.append({"level": lo, "push": -1, "label": "asia_low"})
    n = len(c)
    if n >= 2 * 3 + 5:
        highs, lows = confirmed_swings(h, l, n - 1 - 3, n=3)
        if highs:
            levels.append({"level": highs[-1][1], "push": 1,
                           "label": "swing_high"})
        if lows:
            levels.append({"level": lows[-1][1], "push": -1,
                           "label": "swing_low"})
    return levels


def _latest_test(o, h, l, c, level: float, push: int,
                 atr: float,
                 lookback: int = LOOKBACK_BARS) -> str | None:
    """Most recent test of ``level`` in the last ``lookback``
    snapshot bars.  Returns ``"sweep_fail"`` (wick beyond,
    close back inside — the push was manipulation),
    ``"confirmed_break"`` (close beyond with displacement,
    next bar holds beyond — the break is real), or None."""
    n = len(c)
    # One extra bar back: a confirmed break is a (break, hold) PAIR,
    # so a break whose hold bar is the first in-window bar still counts.
    start = max(0, n - lookback - 1)
    latest: tuple[int, str] | None = None
    for i in range(start, n):
        if push == 1:  # testing a high
            if h[i] > level + _cap_ceiling(
                    SWEEP_MARGIN_ATR, 0.10) * atr \
                    and c[i] < level:
                latest = (i, "sweep_fail")
            if i + 1 < n and c[i] > level \
                    and atr > 0 and abs(c[i] - o[i]) >= \
                    _cap_floor(BREAK_BODY_ATR, 0.5, 5.0) * atr \
                    and c[i + 1] > level:
                latest = (i + 1, "confirmed_break")
        else:  # testing a low
            if l[i] < level - _cap_ceiling(
                    SWEEP_MARGIN_ATR, 0.10) * atr \
                    and c[i] > level:
                latest = (i, "sweep_fail")
            if i + 1 < n and c[i] < level \
                    and atr > 0 and abs(c[i] - o[i]) >= \
                    _cap_floor(BREAK_BODY_ATR, 0.5, 5.0) * atr \
                    and c[i + 1] < level:
                latest = (i + 1, "confirmed_break")
    return latest[1] if latest is not None else None


def _lookback_bars(tf: str) -> int:
    """Bars covering the lookback window on clock ``tf``.

    The window is 8 hours of market time (``LOOKBACK_BARS`` H1
    bars): 8 on H1, 32 on M15, 96 on M5, 2 on H4.  A clock slower
    than the window (D1: 8 hours is a third of a bar) keeps 1
    bar — the most recent test still counts, older ones age out.
    An unknown clock reads as H1.
    """
    # Stored tf text only (geo6b): a str subclass stored "M5"
    # claiming "H1" via __eq__/__hash__ shrank the lookback
    # window; respelled clocks read as the H1 default.
    # geo7b: respelled clock ("M5\u200b", fullwidth, combining
    # mark) folds to the clock it spells — it must not shrink
    # the M5 lookback to the H1 default and age out the test.
    if isinstance(tf, str):
        import html as _html
        import re as _re
        import urllib.parse as _url

        raw = str.__str__(tf)
        for _ in range(3):
            prev = raw
            raw = _url.unquote(_html.unescape(raw))
            raw = _re.sub(
                r"\\u([0-9a-fA-F]{4})",
                lambda m: chr(int(m.group(1), 16)), raw)
            if raw == prev:
                break
        raw = "".join(
            chr(ord(ch) - 0xE0000)
            if 0xE0001 <= ord(ch) <= 0xE007F else ch
            for ch in raw)
        folded = unicodedata.normalize("NFKC", raw).lower()
        folded = folded.translate(_SMALL13)
        folded = "".join(
            _CONF13.get(ch, ch) for ch in folded)
        # Homoglyph clock letters (geo9b): Cyrillic em in
        # "М15" read unknown and shrank the lookback to H1.
        # Small-caps dress (geo10b) likewise: "ᴍ15" is M15.
        folded = folded.translate(str.maketrans({
            "\u043c": "m", "\u043d": "h", "\u0442": "t",
            "\u0432": "b", "\u0430": "a", "\u0435": "e",
            "\u043e": "o", "\u0440": "p", "\u0441": "c",
            "\u0445": "x", "\u0443": "y", "\u0456": "i",
            "\u0455": "s", "ᴍ": "m", "ʜ": "h", "ᴅ": "d",
            "ᴡ": "w", "ɪ": "i", "ɴ": "n", "ᴏ": "o",
            "ʀ": "r", "ꜱ": "s", "ᴛ": "t", "ᴇ": "e",
            "ᴀ": "a", "ᴄ": "c", "ꜰ": "f", "ᴜ": "u"}))
        # Word clocks (geo10b): "quarter_hour" /
        # "fifteen_minutes" spell M15 — unknown-clock H1
        # shrank the lookback and aged out the failed test.
        _word_clock = {
            "quarter_hour": "M15", "quarter-hour": "M15",
            "fifteen_minutes": "M15", "fifteen_minute": "M15",
            "five_minutes": "M5", "five_minute": "M5",
            "thirty_minutes": "M30", "half_hour": "M30",
            "sixty_minutes": "H1", "hour": "H1",
            "five-min": "M5", "fifteen-min": "M15",
            "thirty-min": "M30",
            "one_hour": "H1", "four_hours": "H4",
            "five minutes": "M5", "fifteen minutes": "M15",
            "thirty minutes": "M30", "one hour": "H1",
            "four hours": "H4", "quarter hour": "M15",
            "half hour": "M30",
            "day": "D1", "daily": "D1", "week": "W1",
            "weekly": "W1", "month": "MN", "monthly": "MN",
        }.get(folded.strip())
        if _word_clock is not None:
            folded = _word_clock.lower()
        folded = unicodedata.normalize("NFD", folded)
        folded = "".join(
            ch for ch in folded
            if unicodedata.category(ch) not in ("Mn", "Me", "Cf"))
        tf = "".join(ch for ch in folded.upper() if ch.isalnum())
        # Leet digits in the count (geo9b): "Ml5"/"M1S"/"Hl"
        # spell M15/M15/H1 — the count letters fold to the
        # digits they dress as, unit letters untouched.
        _leet_digit = {"I": "1", "L": "1", "S": "5", "O": "0",
                       "Z": "2", "G": "6", "B": "8"}
        _m = _re.fullmatch(r"(MN|MIN|HR|M|H|D|W)(.+)", tf)
        _r = _re.fullmatch(r"(.+?)(MN|MIN|HR|M|H|D|W)", tf)
        if _m is not None and not _m.group(2).isdigit():
            tf = _m.group(1) + "".join(
                _leet_digit.get(ch, ch) for ch in _m.group(2))
        elif _r is not None and not _r.group(1).isdigit() \
                and any(ch.isdigit() for ch in _r.group(1)):
            tf = "".join(
                _leet_digit.get(ch, ch) for ch in _r.group(1)) \
                + _r.group(2)
    else:
        tf = ""
    # Generic/reversed clocks (geo8b): "5m"/"M05"/"5min"/
    # "M2" read unknown and shrank the lookback to the H1
    # default, ageing out the failed test.  Any spelled
    # duration measures its own minutes; junk stays H1.
    import re

    # Bare minute count (geo11b): tf="15" / "5" read the
    # H1 default and aged out the failed test.
    if tf.isdigit() and int(tf) in (1, 5, 15, 30, 60):
        tf = f"M{tf}" if int(tf) < 60 else "H1"
    match = re.fullmatch(
        r"(?:(MINUTES|MINUTE|MINS|MIN|MN|M|HOURS|HOUR|HR|H|D|W)"
        r"(\d+)|(\d+)(MINUTES|MINUTE|MINS|MIN|MN|M|HOURS|"
        r"HOUR|HR|H|D|W))", tf)
    if match is not None:
        unit = match.group(1) or match.group(4)
        count = int(match.group(2) or match.group(3))
        per = {"M": 1.0, "MIN": 1.0, "MINS": 1.0,
               "MINUTE": 1.0, "MINUTES": 1.0, "H": 60.0,
               "HR": 60.0, "HOUR": 60.0, "HOURS": 60.0,
               "D": 1440.0, "W": 10080.0, "MN": 43200.0}[unit]
        raw_minutes = count * per if count > 0 else 60.0
    elif tf == "MN":
        raw_minutes = 43200.0
    else:
        raw_minutes = TF_MINUTES.get(tf, 60.0)
    minutes = _strict_num(raw_minutes)
    if minutes is None or not 1.0 <= minutes <= 43200.0:
        minutes = 60.0
    lookback_v = _strict_num(LOOKBACK_BARS)
    lookback = int(lookback_v) if lookback_v is not None \
        and lookback_v == int(lookback_v) \
        and 1 <= lookback_v <= 1000 else 8
    return max(1, round(lookback * 60.0 / minutes))



_MAN_PINNED = (
    "_strict_num", "_exact_frac", "_stored_frame",
    "_exact_direction", "_cap_ceiling", "_cap_floor",
    "_cap_ceiling_exact", "_key_levels", "_latest_test",
    "_lookback_bars", "_safe_repr", "CHASE_TOLERANCE_ATR",
    "LOOKBACK_BARS", "TF_MINUTES")
_MAN_PINNED = _MAN_PINNED + ("_fold13_plain_cached", "_fold13_candidates_cached", "_secret13_shaped_cached", 
    "_pin_snapshot", "_pin_restore", "_fold13_plain",
    "_fold13_candidates", "_embedded13_pairs", "_secret13_shaped",
    "_CONF13", "_CONF13_ALT", "_SMALL13", "_LEET13", "math",
    "unicodedata", "np", "pd", "session_of", "confirmed_swings",
    "_fraction_pair", "_decimal_exact", "_index_strictly_increasing",
    "_asia_range", "_latest_test", "_chase_blocked_impl",
    "chase_blocked", "BREAK_BODY_ATR", "SWEEP_MARGIN_ATR",
)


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


def _safe_repr(value) -> str:
    """Reason repr with secret shapes redacted (geo13b):
    dress/tail shapes redact, honest labels survive."""
    text = repr(value)[:200]
    inner = text[1:-1] if len(text) >= 2 and \
        text[0] in ("\x27", "\x22") and text[-1] == text[0] else text
    if _secret13_shaped(inner):
        return "'<redacted>'"
    return text


def _chase_blocked_impl(df, direction: int, entry_ref: float,
                  atr_value: float, tf: str = "H1"
                  ) -> tuple[bool, str]:
    """Is this signal chasing a manipulation push past a failed test?

    ``df`` is the CLOSED frame on the trade's own entry clock
    (``tf`` names it; "H1" is the default, for the H1-clocked
    callers).  A signal is a chase when its direction matches a
    level's push direction AND its entry sits beyond that level
    (past the chase tolerance) while the level's most recent test
    FAILED.  Retest entries (at the level) and opposite-direction
    reversals are never blocked.
    """
    # Pinned: no frame = no levels = no block.  Everything
    # else degenerate fails CLOSED named (geo5b): inf ATR made
    # the tolerance infinite, string ATR/entry crashed, junk
    # direction read as "opposite" and passed, NaN bars made
    # every test comparison False and passed.
    _restore13 = _pin_restore
    _pin = _pin_snapshot(_MAN_PINNED)
    try:
        n_bars = pd.DataFrame.__len__(df) \
            if isinstance(df, pd.DataFrame) else 0
    except Exception:  # noqa: BLE001 - hostile frame shape
        n_bars = 0
    if df is None or n_bars < 2:
        return False, ""
    dir_v = _exact_direction(direction)
    if dir_v is None:
        return True, (f"chase unmeasurable: direction "
                      f"{_safe_repr(direction)} — waiting, "
                      "no chase selected blind")
    direction = dir_v
    entry = _strict_num(entry_ref)
    if entry is None or not 1e-4 <= entry <= 1e7:
        return True, (f"chase unmeasurable: entry "
                      f"{_safe_repr(entry_ref)} — waiting, "
                      "no chase selected blind")
    entry_e = _exact_frac(entry_ref)
    entry_ref = entry
    # Snapshot ATR BEFORE the frame read (geo10b): an
    # index-comparison callback flipping the ATR Fraction
    # stretched the chase tolerance after validation.
    atr_raw = _strict_num(atr_value)
    atr_e = _exact_frac(atr_value)
    lookback = _lookback_bars(tf)
    try:
        # Snapshot read-once (geo6b): columns, index and OHLC
        # arrays are copied out exactly once and every level /
        # test read judges the snapshot — a frame subclass
        # whose __getitem__ shifts after validation (TOCTOU)
        # or a masked/object column cannot move the level
        # between the check and the use.  The whole frame is
        # validated, not only the lookback window: levels are
        # derived from all of it.
        stored = _stored_frame(df)
        if stored is None:
            raise ValueError("corrupt OHLC shape")
        index, arrays = stored
        o, h = arrays["open"], arrays["high"]
        low, c = arrays["low"], arrays["close"]
        if not all(np.all(np.isfinite(a)) and np.all(a > 0)
                   and np.all(a <= 1e7)
                   for a in (o, h, low, c)) \
                or not np.all(h >= np.maximum(o, c)) \
                or not np.all(low <= np.minimum(o, c)):
            raise ValueError("corrupt OHLC bars")
        _restore13(_pin)
        levels = _key_levels(o, h, low, c, index)
        _restore13(_pin)
        # Foreign-scale entry (geo9b): an entry a factor-100
        # off the frame's price scale sat nowhere near any
        # level and slipped the chase check unblocked.
        _last_close = _strict_num(float(c[-1])) if len(c) \
            else None
        if _last_close is None or not (
                _last_close * 0.5 <= entry_ref
                <= _last_close * 2.0):
            return True, (
                "chase unmeasurable: entry foreign scale vs "
                "frame close — waiting, no chase selected "
                "blind")
    except Exception:  # noqa: BLE001 - corrupt frame, fail closed
        return True, ("chase unmeasurable: corrupt entry-clock "
                      "frame — waiting for the retest / real leg")
    atr_ok = atr_raw is not None and (
        entry_e * Fraction(1, 100000) < atr_e
        <= entry_e * Fraction(1, 2)
        if entry_e is not None and atr_e is not None
        else entry_ref * 1e-5 < atr_raw <= entry_ref * 0.5)
    atr = atr_raw if atr_ok else 0.0
    tol_e = (_cap_ceiling_exact(CHASE_TOLERANCE_ATR, 0.25)
             * atr_e if atr_ok and atr_e is not None
             else Fraction(0))
    for lv in levels:
        level = _strict_num(lv["level"])
        push, label = lv["push"], lv["label"]
        if direction != push:
            continue  # opposite direction: reversal, always allowed
        if level is None or not 1e-4 <= level <= 1e7:
            return True, (f"chase unmeasurable: {label} level "
                          "corrupt — waiting for the retest / "
                          "real leg")
        test = _latest_test(o, h, low, c, level, push, atr,
                            lookback)
        if test != "sweep_fail":
            continue  # no failed test: nothing to protect against
        beyond = entry_e is not None and (
            entry_e > Fraction(level) + tol_e if push == 1
            else entry_e < Fraction(level) - tol_e)
        if push == 1 and beyond:
            return True, (
                f"manipulation: {label} {level:.1f} swept and failed, "
                f"entry {entry_ref:.1f} chases past it — waiting for "
                f"the retest / real leg")
        if push == -1 and beyond:
            return True, (
                f"manipulation: {label} {level:.1f} swept and failed, "
                f"entry {entry_ref:.1f} chases past it — waiting for "
                f"the retest / real leg")
    return False, ""


def chase_blocked(df, direction: int, entry_ref: float,
                  atr_value: float, tf: str = "H1"
                  ) -> tuple[bool, str]:
    """Public chase gate: globals pinned (geo12b) against
    callback rebinding mid-judgement."""
    _restore13 = _pin_restore
    pin = _pin_snapshot(_MAN_PINNED)
    try:
        return _chase_blocked_impl(
            df, direction, entry_ref, atr_value, tf=tf)
    finally:
        _restore13(pin)
