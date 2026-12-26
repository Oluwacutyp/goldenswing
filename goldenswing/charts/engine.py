"""Chart engine — TradingView Lightweight Charts signal charts
(JS canvas primary rung; matplotlib is the stamped no-browser
fallback — see charts/study_page.py).

One public entry point::

    png: bytes = render(df, state, signal, style="classic")

``df`` is the full OHLCV frame the states were read from, ``state`` the
:class:`~goldenswing.reader.state.MarketState` at the signal bar and
``signal`` the :class:`~goldenswing.golden.detector.GoldenSignal` (may be
``None`` — the chart then shows the market read without trade levels).

Four styles ("chart classes") — plus the phone-first alert style:

- ``classic``     — TradingView-light candlesticks.
- ``heikin_ashi`` — Heikin-Ashi candles on the same light theme (levels
                    and zones still read off the real state).
- ``line``        — close line/area with full structure overlay.
- ``blueprint``   — dark study view: candles subdued, levels/zones at
                    full strength.  The "read the thesis" chart.
- ``signal``      — the ALERT chart, phone-first: portrait 1200x1500,
                    a big-type header band (direction / score / entry /
                    stop / targets — the trade, first), then clean
                    candles with ONLY the trade levels (entry zone,
                    entry, stop, targets, 2R).  No zones, pools, fibs,
                    trendlines, swing labels, killzone shading, or
                    annotation box — the thesis text already rides in
                    the alert caption; the chart must survive phone
                    width without zooming.

Determinism: fixed figure size/DPI, no wall-clock text anywhere in the
figure, pinned PNG metadata — the same (df, state, signal, style)
renders byte-identical output.

What gets drawn (when the state carries it): candles + volume panel,
swing markers with HH/HL/LH/LL labels, liquidity pools (dashed,
labelled BSL/SSL), FVG and order-block zones (shaded from creation bar),
premium/discount shading of the dealing range + EQ line, killzone
session shading, trendlines (Phase-4 family state), Bollinger bands and
the Ichimoku cloud (when the aligned FeatureSet history is passed via
``features``), Fib levels (when price is at/near them, always on
blueprint), entry zone + entry/stop/target lines, and the annotation
box carrying the full thesis: direction, score, entry/stop/targets and
the detector's backing-factor list.
"""
from __future__ import annotations

import copy
import io
import math
import re
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from fractions import Fraction

import numpy as np
import pandas as pd

from ._mpl import dissent15 as _dissent12
from ._mpl import dissent15 as _dissent15
from ._mpl import plt as _mpl
from ._mpl import rect as _rect
from ._mpl import scrub_claim_secret_text as _scrub10
from ._mpl import twin_column12 as _twin_column12
from .safe_json import redact_secret_text

from ..heikin_ashi import heikin_ashi_frame
from ..reader import session_timeframes as sessions  # Step 3: DST-aware authority (was fixed-UTC sessions)
from .signal_model import (  # Step 7: one shared signal-view model
    MAX_ROLE_OVERLAYS,
    ROLE_CONTEXT,
    ROLE_ENTRY,
    ROLE_ORDER,
    ROLE_TRADE,
    admit_level_bounds,
    chart_targets,
    context_study_from_state,
    decollide_label_ys,
    label_spec,
    panel_role,
    score_text,
    trade_label_specs,
)

STYLES = ("classic", "heikin_ashi", "line", "blueprint", "signal")

#: Zone-drawing relevance caps for the study renderer: how many
#: active FVG / OB rectangles one panel may draw, nearest to the
#: decision price first (see the zones block in ``render``).
_ZONE_CAP_FVG = 6
_ZONE_CAP_OB = 4

_FIGSIZE = (16, 10)          # at 100 dpi -> 1600x1000 px
_DPI = 100
_SIGNAL_FIGSIZE = (12, 15)   # phone-first alert chart -> 1200x1500 px

def _fin(x):
    """Finite exact-numeric float, else None.

    Only genuinely numeric types count (int/float/Decimal/
    Fraction/numpy scalars): an arbitrary ``__float__`` or a
    float subclass whose ``__float__`` lies about its stored
    NaN is corrupt, not a level; a string price and a 10**400
    int are corrupt too."""
    if type(x) not in (int, float, Decimal, Fraction) and not (
            isinstance(x, (np.integer, np.floating))
            and not isinstance(x, np.bool_)):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError, OverflowError):
        return None
    return v if math.isfinite(v) and abs(v) < 1e15 else None


def _price(x):
    v = _fin(x)
    return v if v is not None and v > 0 else None


def _direction(x):
    """Exactly +/-1, else 0 (FLAT — never a fabricated side).
    A lying ``__eq__``/``__int__`` object is not a direction."""
    v = _fin(x)
    if v not in (1.0, -1.0):
        return 0
    # Decimal/Fraction/longdouble hair past +/-1 floats onto
    # the boundary: exact value must BE the direction (10a)
    if type(x) in (Decimal, Fraction) and x not in (1, -1):
        return 0
    if type(x).__name__ == "longdouble" and x not in (1, -1):
        return 0
    return int(v)


# Cyrillic/Greek lookalikes of Latin letters: a respelled label
# ("\u0415NTRY" with Cyrillic IE) is the same claim to every
# reader, so it canonicalizes to the same text — never a second,
# visually identical label the dedupe/matrix checks cannot see.
_CONFUSABLES = str.maketrans({
    "\u0410": "A", "\u0412": "B", "\u0415": "E", "\u041a": "K",
    "\u041c": "M", "\u041d": "H", "\u041e": "O", "\u0420": "P",
    "\u0421": "C", "\u0422": "T", "\u0425": "X",
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0443": "y", "\u0445": "x",
    "\u0391": "A", "\u0392": "B", "\u0395": "E", "\u0397": "H",
    "\u0399": "I", "\u039a": "K", "\u039c": "M", "\u039d": "N",
    "\u039f": "O", "\u03a1": "P", "\u03a4": "T", "\u03a7": "X",
    "\u0396": "Z", "\u03bf": "o", "\u03b1": "a",
})

def _text(x, cap=256):
    """Bounded single-line text, canonicalized.

    Exact ``str`` only (a subclass can lie through iteration /
    slicing), sliced BEFORE cleaning so a huge label costs
    O(cap), NFKC-normalized so fullwidth respellings are the
    same label, and format/bidi/zero-width/line-separator
    characters stripped so a label can never visually reorder
    itself into a different claim or inject extra lines."""
    if type(x) is not str:
        return ""
    clean = unicodedata.normalize(
        "NFKC", x[:cap]).translate(_CONFUSABLES)
    clean = "".join(
        c if unicodedata.category(c) not in
        ("Cc", "Cf", "Cs", "Zl", "Zp") and ord(c) != 127 else " "
        for c in clean)
    clean = clean.encode("utf-8", "replace").decode("utf-8")
    # a credential-shaped label (token=... / Bearer ...) is
    # redacted at the same seam the page JSON uses: drawn
    # chart text is still published text (chart7a)
    return _scrub10(redact_secret_text(
        _scrub10(clean[:cap])))[:cap]


def _mpl_safe(x, cap=512):
    """Text for a matplotlib draw: single-line, with ``$``
    escaped so caller text can never enter mathtext and render
    as a formula the chart never claimed."""
    return _text(x, cap).replace("$", r"\$")


def _score(x):
    """A detector score is 0-100; anything else is unavailable,
    never a 15-digit fabricated score in the header."""
    v = _fin(x)
    if v is None or not 0.0 <= v <= 100.0:
        return None
    if type(x) in (Decimal, Fraction) and not 0 <= x <= 100:
        return None
    if type(x).__name__ == "longdouble" and not 0 <= x <= 100:
        return None
    return v


def _exact_int(x):
    """Exact bounded int (numpy integers count), else None."""
    if type(x) is int or (isinstance(x, np.integer)
                          and not isinstance(x, np.bool_)):
        v = int(x)
        return v if abs(v) < 10 ** 15 else None
    return None


def _seq(x, cap):
    """Snapshot of an exact list/tuple, capped, else ().  A
    subclass can return different items on every slice."""
    return list(x[:cap]) if type(x) in (list, tuple) else []


def _dict(x):
    """The dict itself iff it is exactly a dict, else {}."""
    return x if type(x) is dict else {}


def _ts_text(value, fmt="%Y-%m-%d %H:%M UTC"):
    """Formatted real timestamp, else bounded text / "".

    An arbitrary ``strftime`` object claiming a future time is
    not a timestamp the chart may print."""
    if isinstance(value, (pd.Timestamp, datetime)):
        try:
            ts = pd.Timestamp(value)
        except (TypeError, ValueError, OverflowError):
            return ""
        if pd.isna(ts) or not 1970 <= ts.year <= 2100:
            # a year-2200/1800 clock printed as the live bar
            # time is a fabricated provenance (chart7a)
            return ""
        return ts.strftime(fmt)
    ts = _parse_iso_clock(value)
    return ts.strftime(fmt) if ts is not None else ""


_ISO_CLOCK_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}"
    r"(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?"
    r"(?:Z|[+-]\d{2}:?\d{2})?)?$")


def _parse_iso_clock(value):
    """A real ISO clock or None: free text ("now" / "today" /
    "LIVE") parsed by pd.Timestamp into a fabricated live
    provenance (chart8a)."""
    if type(value) is not str or not _ISO_CLOCK_RE.match(
            value.strip()):
        return None
    try:
        ts = pd.Timestamp(value.strip())
    except (TypeError, ValueError, OverflowError):
        return None
    if pd.isna(ts) or not 1970 <= ts.year <= 2100:
        return None
    return ts


_TIMEFRAMES = frozenset({
    "M1", "M2", "M3", "M5", "M10", "M15", "M30",
    "H1", "H2", "H3", "H4", "H6", "H8", "H12",
    "D1", "W1", "MN1"})


def _timeframe(x, default="H1"):
    """A known timeframe label, else UNKNOWN: a free-text
    clock ("LIVE") drawn in the title is a forged panel
    identity (chart8a). Empty keeps the caller's default."""
    text = _text(x, 32).upper()
    if not text:
        return default
    return text if text in _TIMEFRAMES else "UNKNOWN"


def _instrument(x, default="XAUUSD"):
    """A symbol-shaped instrument, else UNKNOWN: free text
    ("TAKEUSD") in the header is a verdict wearing a symbol's
    place (chart8a)."""
    text = _text(x, 32).upper()
    if not text:
        # non-empty input scrubbed to nothing was a claim
        # wearing a symbol's place, not an absent symbol
        return "UNKNOWN" if type(x) is str and x.strip() \
            else default
    # leet/separated respellings are the same claim (T4KEUSD,
    # TA.KE, 5ELL): fold before the vocab check (chart9a)
    folded = "".join(ch for ch in text.translate(str.maketrans(
        {"0": "O", "1": "I", "3": "E", "4": "A", "5": "S",
         "7": "T", "@": "A", "$": "S"})) if ch.isalnum())
    return text if re.fullmatch(
        r"[A-Z0-9]{2,15}(?:[._/-][A-Z0-9]{1,10})?", text) \
        and not any(w in folded for w in ("TAKE", "LIVE", "PASS", "BUY", "SELL", "SIGNAL",
            "ENTERNOW", "EXECUTENOW", "EXITNOW", "GOLONG",
            "GOSHORT", "EKAT", "EVIL", "LANGIS", "TAKENOW",
            "EXECUTE", "ENTER")) \
        else "UNKNOWN"


def _numeric_dtype(series) -> bool:
    """Genuinely numeric column (bool/boolean/string/category/
    complex/datetime dtypes are not prices, however eagerly
    ``to_numeric`` would coerce them into bars)."""
    try:
        return bool(pd.api.types.is_numeric_dtype(series.dtype)
                    and not pd.api.types.is_bool_dtype(series.dtype)
                    and not pd.api.types.is_complex_dtype(
                        series.dtype))
    except (TypeError, ValueError, AttributeError):
        return False


def _window(x, default, *, lo=1, hi=10000):
    """Exact bounded window/margin; window=0 is junk, never
    "the whole frame" (iloc[-0:] silently was)."""
    v = _fin(x)
    if v is None or v != int(v):
        return default
    v = int(v)
    return v if lo <= v <= hi else default


def _col_array(view, col):
    """One price column as floats, corrupt reads as NaN:
    duplicate columns, string/bool dtypes, non-finite and
    absurd magnitudes never compute."""
    cols = list(getattr(view, "columns", []))
    if cols.count(col) != 1:
        return None
    series = view[col]
    if not _numeric_dtype(series):
        return np.full(len(view), np.nan)
    v = pd.to_numeric(series, errors="coerce").to_numpy(dtype=float)
    return np.where(np.isfinite(v) & (v > 0) & (v < 1e15), v, np.nan)


def _ohlc(view):
    """(o, h, l, c) arrays with impossible bars masked NaN, or
    None when the frame has no usable OHLC columns."""
    arrs = [_col_array(view, c)
            for c in ("open", "high", "low", "close")]
    if any(a is None for a in arrs):
        return None
    o, h, l, c = arrs
    sound = (np.isfinite(o) & np.isfinite(h) & np.isfinite(l)
             & np.isfinite(c) & (h >= np.maximum(o, c))
             & (l <= np.minimum(o, c)))
    return tuple(np.where(sound, a, np.nan) for a in arrs)


def _frame_usable(frame) -> bool:
    """At least one bar that could have traded, on an honest
    clock: an unsorted/duplicate/NaT DatetimeIndex would draw
    future bars inside the signal window (lookahead) or the
    same bar twice, so it is not chartable at all."""
    if frame is None or not isinstance(frame, pd.DataFrame) \
            or len(frame) == 0 or len(frame) > 2000000 \
            or len(frame.columns) > 64:
        return False
    idx = frame.index
    if not isinstance(idx, pd.DatetimeIndex):
        # a RangeIndex / string / epoch-int clock is not a bar
        # clock: duplicate, descending and year-2099 string
        # stamps all drew as an honest live edge (chart9a)
        return False
    if (idx.isna().any() or not idx.is_monotonic_increasing
            or idx.has_duplicates
            or not 1970 <= idx[0].year <= 2100
            or not 1970 <= idx[-1].year <= 2100
            or idx[-1].timestamp() > time.time() + 2 * 86400):
        # a bar dated years ahead drawn as the live edge is a
        # fabricated future (chart8a; 2d broker-clock tolerance)
        return False
    _attrs = frame.attrs if type(
        getattr(frame, "attrs", None)) is dict else {}
    if _dissent12(_attrs, ("gs_positions",), budget=1024) \
            or any(_twin_column12(str(c))
                   for c in list(frame.columns)[:64]):
        return False  # twin column / dissent beside the bars
    arrs = _ohlc(frame)
    return arrs is not None and bool(np.isfinite(arrs[3]).any())


def _gold_scale_ok(frame, instrument) -> bool:
    """Gold-labelled bars at a foreign scale (EURUSD 1.08,
    BTC 97000, silver 30) are not gold (chart12a): the median
    sound close must sit in a gold-plausible band.  A foreign
    instrument honestly named keeps its own scale."""
    inst = _instrument(instrument)
    if inst not in ("XAUUSD", "XAU/USD", "GOLD", "XAU"):
        return True
    if not _frame_usable(frame):
        return True  # unusable judged by the caller
    arrs = _ohlc(frame)
    closes = arrs[3][np.isfinite(arrs[3])]
    if len(closes) == 0:
        return True
    median = float(np.median(closes))
    return 100.0 <= median <= 30000.0


def _require_gold_scale(frame, instrument):
    if not _gold_scale_ok(frame, instrument):
        raise ValueError("bars are not at a gold scale")


def _sound_bounds(view):
    """(lo, hi) from sound bars only, else None."""
    arrs = _ohlc(view)
    if arrs is None:
        return None
    lows = arrs[2][np.isfinite(arrs[2])]
    highs = arrs[1][np.isfinite(arrs[1])]
    if len(lows) == 0 or len(highs) == 0:
        return None
    return float(lows.min()), float(highs.max())


def _volume_array(view):
    cols = list(getattr(view, "columns", []))
    for col in ("volume", "tick_volume", "real_volume"):
        if cols.count(col) != 1:
            continue
        series = view[col]
        if not _numeric_dtype(series):
            return None
        v = pd.to_numeric(series, errors="coerce") \
            .to_numpy(dtype=float)
        v = np.where(np.isfinite(v) & (v >= 0) & (v < 1e15),
                     v, np.nan)
        if np.isfinite(v).any() and float(np.nanmax(v)) > 0:
            return v
        return None
    return None


_THEMES = {
    "classic": dict(bg="#ffffff", grid="#e6e8ee", text="#131722",
                    up="#26a69a", down="#ef5350", candle_alpha=1.0),
    "heikin_ashi": dict(bg="#ffffff", grid="#e6e8ee", text="#131722",
                        up="#26a69a", down="#ef5350", candle_alpha=1.0),
    "line": dict(bg="#ffffff", grid="#e6e8ee", text="#131722",
                 up="#26a69a", down="#ef5350", candle_alpha=1.0),
    "blueprint": dict(bg="#131722", grid="#232a38", text="#d1d4dc",
                      up="#26a69a", down="#ef5350", candle_alpha=0.38),
    "signal": dict(bg="#ffffff", grid="#e6e8ee", text="#131722",
                   up="#1b7f75", down="#d43d3a", candle_alpha=1.0),
}


@dataclass(frozen=True)
class ForecastNote:
    """Optional ensemble-forecaster context for the annotation box."""

    prob_direction: float | None = None  # P(big move in signal direction)
    rank_pct: float | None = None        # percentile of that prob vs
                                         # history (0-100, higher =
                                         # forecaster likes it more)
    text: str | None = None

    def line(self) -> str | None:
        parts = []
        if isinstance(self.text, str) and self.text:
            parts.append(_text(self.text, 512))
        prob = _fin(self.prob_direction)
        if type(self.prob_direction) in (Decimal, Fraction) \
                and not 0 <= self.prob_direction <= 1:
            prob = None  # Decimal hair past 1 floats onto 1.00
        if type(self.prob_direction).__name__ == "longdouble" \
                and not 0 <= self.prob_direction <= 1:
            prob = None
        if prob is not None and 0.0 <= prob <= 1.0:
            # boundary dressing: 0.999 is not certainty 1.00
            # and 0.004 is not impossibility 0.00 (chart8a)
            _exact_boundary = prob in (0.0, 1.0) and not (
                type(self.prob_direction) in (Decimal, Fraction)
                and self.prob_direction not in (0, 1))
            shown = (f"{prob:.2f}" if _exact_boundary
                     or 0.005 <= prob <= 0.995
                     else ">0.99" if prob > 0.995 else "<0.01")
            parts.append(f"P(move) {shown}")
        rank = _fin(self.rank_pct)
        if type(self.rank_pct) in (Decimal, Fraction) \
                and not 0 <= self.rank_pct <= 100:
            rank = None
        if type(self.rank_pct).__name__ == "longdouble" \
                and not 0 <= self.rank_pct <= 100:
            rank = None
        if rank is not None and 0.0 <= rank <= 100.0:
            top = 100.0 - rank
            shown_top = ("<0.1" if top < 0.05
                         else _boundary_fmt(top, 1)
                         if top < 1.0 or top > 99.0
                         else _boundary_fmt(top, 0))
            parts.append(f"rank: top {shown_top}% of bars")
        if not parts:
            return None
        return "Forecaster: " + " · ".join(parts)


def heikin_ashi(df: pd.DataFrame) -> pd.DataFrame:
    """Heikin-Ashi candles (shared seam; corrupt bars absent,
    recursion reseeds instead of blanking the rest)."""
    return heikin_ashi_frame(df)


# ------------------------------------------------------------------ helpers
def _swing_labels(points, kind: str) -> list[tuple[int, float, str]]:
    """(index, price, label) for a swing series, labelled vs the
    previous swing of the same kind: HH/LH for highs, HL/LL lows.
    Duplicate bars (contradictory second reads) and unbounded
    series are absent, never two labels on one bar."""
    out = []
    prev = None
    clean = []
    seen = set()
    for p in _seq(points, 2000):
        index = _exact_int(getattr(p, "index", None))
        price = _price(getattr(p, "price", None))
        if index is None or index < 0 or price is None \
                or index in seen:
            continue
        seen.add(index)
        clean.append((index, price))
    for index, price in sorted(clean):
        if prev is None:
            lab = "H" if kind == "high" else "L"
        elif kind == "high":
            lab = "HH" if price > prev else "EH" if price == prev else "LH"
        else:
            lab = "HL" if price > prev else "EL" if price == prev else "LL"
        out.append((index, price, lab))
        prev = price
    return out


def _fmt(x: float) -> str:
    v = _fin(x)
    if v is None:
        return "—"
    if v != 0 and abs(v) < 0.1:
        # a sub-tick price formatted "0.0" claims a zero level
        # that never existed (chart7a)
        return f"{v:.6g}"
    return f"{v:,.1f}"


def _boundary_fmt(v, digits=2):
    """Fixed-point text that never dresses a near-boundary
    value as the boundary itself (1.4999 -> "1.50", 0.9996 ->
    "1.000", top 99.96% -> "100.0"): when rounding would cross
    an integer boundary the value has not reached, one more
    digit carries the truth (chart9a)."""
    text = f"{v:.{digits}f}"
    # floor hairs (chart15a): 1.4999 at 1dp dressed as the
    # 1.5 floor, 0.4999 as 0.50 -- rounding UP onto a
    # boundary (integer / half / trailing-zero) the value
    # has not reached carries one more digit, never the
    # boundary itself; an exact boundary keeps its form
    while float(text) != v and abs(float(text)) > abs(v) \
            and digits < 10 and (
                float(text) == int(float(text))
                or abs(float(text) * 2
                       - round(float(text) * 2)) < 1e-12
                or text.endswith("0")):
        digits += 1
        text = f"{v:.{digits}f}"
    while float(text) != v and float(text) == int(float(text)) \
            and digits < 6:
        # 99.9996 at 1dp -> "100.0", at 2dp still "100.00":
        # keep adding digits until the boundary dressing ends
        digits += 1
        text = f"{v:.{digits}f}"
    if float(text) != v and text.endswith("0"):
        # 1.4999 -> "1.50" and 0.9996 -> "1.000" both claim
        # a boundary (the 1.50R floor, full retracement) the
        # value has not reached; an exact boundary keeps its
        # plain form
        return f"{v:.{digits + 1}f}"
    return text


# ------------------------------------------------------------------- render

def _close_new_figs_on_error(fn):
    """A failed render must not leak its figures: repeated
    refusals accumulated pyplot figures until the process
    ballooned.  Only figures this call created are closed."""
    import functools

    @functools.wraps(fn)
    def _wrapped(*args, **kwargs):
        before = set(_mpl().get_fignums())
        try:
            return fn(*args, **kwargs)
        except BaseException:
            for num in set(_mpl().get_fignums()) - before:
                _mpl().close(num)
            raise
    return _wrapped

def _signal_snapshot(signal):
    """One-read snapshot of the signal fields a render claims.

    A flipping ``entry_ref`` property gave the drawn ENTRY
    level one price and the annotation box another — the same
    chart claiming two entries (chart7a). Every field is read
    exactly once here; levels and annotation share the copy.
    """
    from types import SimpleNamespace as _NS

    def _copy_seq(v):
        if type(v) in (list, tuple):
            return list(v[:1000])
        if type(v).__name__ == "deque" \
                and type(v).__module__ == "collections":
            return list(v)[:1000]
        if hasattr(v, "__next__") and hasattr(v, "__iter__"):
            # a generator consumed by the first reader hid its
            # dissent from every later one (chart10a)
            out = []
            for item in v:
                out.append(item)
                if len(out) >= 1000:
                    break
            return out
        return v

    zone = getattr(signal, "entry_zone", None)
    _kind = getattr(signal, "kind", "")
    _factors_raw = getattr(signal, "factors", None)
    _factors = _copy_seq(_factors_raw)
    _known = ("direction", "entry_ref", "invalidation",
              "targets", "entry_zone", "kind", "score",
              "factors", "atr", "is_golden", "index",
              "timestamp", "broker_stop", "sweep_index",
              "live_context", "_dissent12")
    _dissent = bool(getattr(signal, "_dissent12", False)) \
        or _dissent12(signal, _known, budget=4096) \
        or _dissent15(_kind) \
        or _dissent12(
            _factors_raw if type(_factors_raw) in (list, tuple)
            else _factors, budget=100000)
    return _NS(
        _dissent12=_dissent,
        direction=getattr(signal, "direction", None),
        entry_ref=getattr(signal, "entry_ref", None),
        invalidation=getattr(signal, "invalidation", None),
        targets=_copy_seq(getattr(signal, "targets", None)),
        entry_zone=(tuple(zone[:2])
                    if type(zone) in (list, tuple) else zone),
        kind=_kind,
        score=getattr(signal, "score", None),
        factors=_factors,
        atr=getattr(signal, "atr", None),
        is_golden=getattr(signal, "is_golden", None))

def _state_snapshot(state):
    """One-read snapshot of the state fields a render claims.

    A flipping ``timestamp`` property gave the annotation one
    bar time and the title another; a trendline callback
    mutating the state mid-render rewrote the thesis after the
    candles were drawn (chart8a). Sequences are copied; the
    objects in them are read once each by their draw blocks.
    """
    from types import SimpleNamespace as _NS

    def _copy_seq(v):
        if type(v) in (list, tuple):
            return list(v[:2000])
        if hasattr(v, "__next__") and hasattr(v, "__iter__"):
            out = []
            for item in v:
                out.append(item)
                if len(out) >= 2000:
                    break
            return out
        return v

    _known = ("index", "timestamp", "range_high", "range_low",
              "close", "active_fvgs", "active_obs",
              "pools_above", "pools_below",
              "recent_swing_highs", "recent_swing_lows",
              "features", "trend", "vol_regime", "session",
              "atr", "bias", "last_structure_event",
              "structure_event_age", "last_sweep", "sweep_age",
              "eq_position", "zone", "atr_percentile",
              "momentum", "body_ratio", "bull_disp_3",
              "bear_disp_3", "bull_disp_age", "bear_disp_age",
              "bull_disp_fvg_age", "bear_disp_fvg_age",
              "trend_since", "daily_trend", "daily_bias",
              "daily_swing_high", "daily_swing_low", "ema_stack",
              "active_flips", "killzone", "session_high",
              "session_low", "_dissent12")
    _dissent = bool(getattr(state, "_dissent12", False)) \
        or _dissent12(state, _known, budget=4096)
    return _NS(
        _dissent12=_dissent,
        index=getattr(state, "index", None),
        timestamp=getattr(state, "timestamp", None),
        range_high=getattr(state, "range_high", None),
        range_low=getattr(state, "range_low", None),
        close=getattr(state, "close", None),
        active_fvgs=_copy_seq(getattr(state, "active_fvgs", None)),
        active_obs=_copy_seq(getattr(state, "active_obs", None)),
        pools_above=_copy_seq(getattr(state, "pools_above", None)),
        pools_below=_copy_seq(getattr(state, "pools_below", None)),
        recent_swing_highs=_copy_seq(
            getattr(state, "recent_swing_highs", None)),
        recent_swing_lows=_copy_seq(
            getattr(state, "recent_swing_lows", None)),
        features=getattr(state, "features", None),
        trend=getattr(state, "trend", ""),
        vol_regime=getattr(state, "vol_regime", ""),
        session=getattr(state, "session", ""))


def _align_state_ts(state, df, sig_i):
    """The drawn bar's own time is the provenance: a state
    timestamp years away from the signal bar (2099 over 2026
    bars, or a stale stamp over fresh bars) dressed the chart
    as another moment (chart9a). A stamp within one bar
    interval of the signal bar (its close) stands."""
    try:
        bar_ts = df.index[sig_i]
    except Exception:  # noqa: BLE001 -- degenerate frame/index
        return state
    raw = getattr(state, "timestamp", None)
    ts = None
    if isinstance(raw, (pd.Timestamp, datetime)):
        try:
            ts = pd.Timestamp(raw)
        except (TypeError, ValueError, OverflowError):
            ts = None
    else:
        ts = _parse_iso_clock(raw)
    if ts is not None and not pd.isna(ts):
        if ts.tzinfo is None and bar_ts.tzinfo is not None:
            ts = ts.tz_localize("UTC")
        elif ts.tzinfo is not None and bar_ts.tzinfo is None:
            ts = ts.tz_convert("UTC").tz_localize(None)
        gaps = np.diff(df.index.asi8) / 1e9
        gaps = gaps[gaps > 0]
        allowance = float(np.median(gaps)) if len(gaps) else 86400.0
        if abs((ts - bar_ts).total_seconds()) <= max(
                allowance, 60.0):
            return state
    state.timestamp = bar_ts
    return state



_PIN_HELPERS12 = (
    "_text", "_mpl_safe", "_scrub10", "_dissent12",
    "_dissent15",
    "_instrument", "_timeframe", "_fin", "_price",
    "_clean_volume",
    "_direction", "_score", "_boundary_fmt", "_fmt",
    "_annotation_lines", "_signal_snapshot",
    "_state_snapshot", "_clean_lc", "_fresh_str",
    "redact_secret_text", "_rect", "_mpl", "_CONFUSABLES",
    "_ISO_CLOCK_RE", "_TIMEFRAMES", "STYLES",
    "_gold_scale_ok", "_require_gold_scale")


def _pin_restore(fn):
    """Restore theme/constant pins after a render: a caller
    callback flipping _THEMES mid-render must not poison the
    next honest chart (chart10a).  Rebinding a helper/regex/
    vocabulary mid-render (chart12a) discards the render
    whole -- a forged clean PNG is never returned -- and the
    machinery is restored for the next honest chart."""
    import functools

    @functools.wraps(fn)
    def _wrapped(*args, **kwargs):
        themes = {k: dict(v) for k, v in _THEMES.items()}
        pins = (_ZONE_CAP_FVG, _ZONE_CAP_OB, _FIGSIZE, _DPI,
                _SIGNAL_FIGSIZE)
        helpers = {k: globals().get(k) for k in _PIN_HELPERS12}
        from . import _mpl as _mpl_mod
        from . import artifact as _art_mod
        from . import screenshot as _shot_mod
        from . import structure as _struct_mod
        from . import studies as _studies_mod
        from . import tiles as _tiles_mod
        foreign = []
        for _mod, _names in (
                (_mpl_mod, ("_CLAIM10", "_SECRET10",
                            "scrub_claim_secret_text",
                            "dissent12", "dissent14", "dissent15",
                            "scrub14", "scrub15",
                            "twin_column12", "re", "base64",
                            "html", "unicodedata",
                            "rect", "fancy_box")),
                (_art_mod, ("_text", "_scrub10")),
                (_shot_mod, ("_scrub10", "stamp_png_text",
                             "read_png_text")),
                (_struct_mod, ("_text", "_dissent12",
                               "_dissent15", "_scrub10",
                               "_twin_column12")),
                (_studies_mod, ("study_series", "study_levels",
                                "_dissent12", "_dissent15",
                                "_twin_column12")),
                (_tiles_mod, ("_text", "_scrub12", "_scrub14",
                              "_scrub15", "_fancy_box",
                              "_rect"))):
            for _name in _names:
                foreign.append((_mod, _name,
                                getattr(_mod, _name, None)))
        try:
            result = fn(*args, **kwargs)
        finally:
            _THEMES.clear()
            _THEMES.update(themes)
            globals().update({
                "_ZONE_CAP_FVG": pins[0], "_ZONE_CAP_OB": pins[1],
                "_FIGSIZE": pins[2], "_DPI": pins[3],
                "_SIGNAL_FIGSIZE": pins[4]})
        changed = any(globals().get(k) is not v
                      for k, v in helpers.items())
        for _mod, _name, _val in foreign:
            if getattr(_mod, _name, None) is not _val:
                # vocabularies are def-time snapshots in the
                # scrub itself, so clearing one cannot forge
                # output; restore it without discarding.  A
                # rebound helper function can forge: discard.
                if _name not in ("_CLAIM10", "_SECRET10"):
                    changed = True
                setattr(_mod, _name, _val)
        for k, v in helpers.items():
            globals()[k] = v
        if changed:
            raise ValueError(
                "render machinery was rebound mid-render")
        return result
    return _wrapped

@_pin_restore
@_close_new_figs_on_error
def _render_mpl(df: pd.DataFrame, state, signal=None, *, style: str = "classic",
           window: int = 120, margin: int = 12, features=None,
           forecast: ForecastNote | None = None, instrument: str = "XAUUSD",
           timeframe: str = "H1", mode: str | None = None) -> bytes:
    """Render the signal chart to PNG bytes.

    The classic family renders 1600x1000; the ``signal`` style renders
    1200x1500 (phone-first portrait).  See the module docstring.

    ``features``: optional full list[FeatureSet] aligned 1:1 with ``df``
    — enables the Bollinger / Ichimoku series overlays (a single
    point-in-time FeatureSet only carries the current bar's values).
    """
    if type(style) is not str or style not in STYLES:
        raise ValueError(
            f"unknown style; expected one of {STYLES}")
    # pins captured BEFORE any caller callback runs: a flipping
    # property mutated the shared theme mid-snapshot and the
    # copy below picked up invisible ink (chart10a)
    theme = dict(_THEMES[style])
    zone_caps = (_ZONE_CAP_FVG, _ZONE_CAP_OB)
    figsize, dpi = _FIGSIZE, _DPI
    if signal is not None:
        signal = _signal_snapshot(signal)
    state = _state_snapshot(state)
    if getattr(signal, "_dissent12", False) \
            or getattr(state, "_dissent12", False):
        signal = None  # phrase/twin dissent: no trade claim
    _require_gold_scale(df, instrument)
    if style == "signal":
        return _render_signal(df, state, signal, window=window,
                             margin=margin, instrument=instrument,
                             timeframe=timeframe, mode=mode)
    # Snapshot the machinery a callback could mutate mid-render
    # (chart8a): theme/caps are copies, the frame is copied
    # below once validated.
    window = _window(window, 120)
    margin = _window(margin, 12, lo=0, hi=100)
    instrument = _instrument(instrument)
    timeframe = _timeframe(timeframe)
    if not _frame_usable(df):
        raise ValueError("chart frame has no usable bars")
    df = df.copy(deep=True)
    sig_i = _exact_int(getattr(state, "index", None))
    if sig_i is None or not 0 <= sig_i < len(df):
        raise ValueError("state index is outside the frame")
    state = _align_state_ts(state, df, sig_i)
    start = max(0, sig_i - window + 1)
    end = sig_i + 1                       # bars drawn: [start, sig_i]
    x_lo, x_hi = start - 0.6, sig_i + margin + 0.4
    view = df.iloc[start:end]
    if _sound_bounds(view) is None:
        # No sound bar inside the signal window (a sound bar
        # after sig_i does not count): refuse before a figure
        # exists, so repeated refusals leak no figures.
        raise ValueError("chart frame has no usable bars")

    fig, (ax, axv) = _mpl().subplots(
        2, 1, figsize=figsize, dpi=dpi, sharex=True,
        gridspec_kw=dict(height_ratios=[4.2, 1.0], hspace=0.04))
    fig.patch.set_facecolor(theme["bg"])
    for a in (ax, axv):
        a.set_facecolor(theme["bg"])
        a.tick_params(colors=theme["text"], labelsize=8)
        for spine in a.spines.values():
            spine.set_color(theme["grid"])
        a.grid(True, color=theme["grid"], linewidth=0.5, alpha=0.7)
        a.set_xlim(x_lo, x_hi)

    ts = df.index
    # ---------- session shading (killzones) -------------------------------
    run_start = None
    for i in range(start, end):
        try:
            _name, kz = sessions.session_of(ts[i])
        except Exception:
            kz = None
        if kz and run_start is None:
            run_start = i
        if (not kz or i == end - 1) and run_start is not None:
            run_end = i if not kz else i + 1
            ax.axvspan(run_start - 0.5, run_end - 0.5,
                       color="#f7b924", alpha=0.07, zorder=0)
            axv.axvspan(run_start - 0.5, run_end - 0.5,
                        color="#f7b924", alpha=0.07, zorder=0)
            run_start = None

    # ---------- premium / discount --------------------------------------
    rh = _price(getattr(state, "range_high", None))
    rl = _price(getattr(state, "range_low", None))
    if rh is not None and rl is not None and rh > rl:
        eq = 0.5 * (rh + rl)
        ax.axhspan(eq, rh, color="#ef5350", alpha=0.045, zorder=0)
        ax.axhspan(rl, eq, color="#26a69a", alpha=0.045, zorder=0)
        ax.axhline(eq, color=theme["text"], linewidth=0.7,
                   linestyle=(0, (4, 3)), alpha=0.45)
        ax.text(x_lo + 0.4, rh, " PREMIUM", va="top", fontsize=7.5,
                color="#ef5350", alpha=0.8)
        ax.text(x_lo + 0.4, eq, " EQ", va="bottom", fontsize=7.5,
                color=theme["text"], alpha=0.7)
        ax.text(x_lo + 0.4, rl, " DISCOUNT", va="bottom", fontsize=7.5,
                color="#26a69a", alpha=0.8)

    o, h, l, c = _ohlc(view)
    xs = np.arange(start, end, dtype=float)

    # ---------- Ichimoku cloud + Bollinger (feature history) -------------
    if type(features) in (list, tuple) \
            and len(features) == len(df):
        # Aligned 1:1 with df or absent: a window-length list
        # sliced [start:end] misaligned every band (and crashed
        # on the boolean mask) while claiming feature history.
        fwin = list(features[start:end])
        ct = np.array([_price(getattr(getattr(f, "ichimoku", None),
                                     "cloud_top", None))
                       or np.nan for f in fwin], dtype=float)
        cb = np.array([_price(getattr(getattr(f, "ichimoku", None),
                                     "cloud_bottom", None))
                       or np.nan for f in fwin], dtype=float)
        ok = np.isfinite(ct) & np.isfinite(cb)
        if ok.sum() > 1:
            ax.fill_between(xs[ok], cb[ok], ct[ok],
                            where=ct[ok] >= cb[ok],
                            color="#26a69a", alpha=0.10, zorder=1,
                            interpolate=True)
            ax.fill_between(xs[ok], cb[ok], ct[ok],
                            where=ct[ok] < cb[ok],
                            color="#ef5350", alpha=0.10, zorder=1,
                            interpolate=True)
        bu = np.array([_price(getattr(getattr(f, "bollinger", None),
                                     "upper", None))
                       or np.nan for f in fwin], dtype=float)
        bm = np.array([_price(getattr(getattr(f, "bollinger", None),
                                     "mid", None))
                       or np.nan for f in fwin], dtype=float)
        bl = np.array([_price(getattr(getattr(f, "bollinger", None),
                                     "lower", None))
                       or np.nan for f in fwin], dtype=float)
        for arr, ls in ((bu, "-"), (bm, ":"), (bl, "-")):
            okb = np.isfinite(arr)
            if okb.sum() > 1:
                ax.plot(xs[okb], arr[okb], color="#5b8def", linewidth=0.8,
                        linestyle=ls, alpha=0.65, zorder=2)

    # ---------- zones: FVG + order blocks --------------------------------
    # Relevance cap (2026-11-05): EVERY active zone used to draw
    # its own full-width rectangle, so a live accumulated state
    # tiled the panel into stacked bands and buried the candles.
    # A study shows the zones NEAR the decision price: at most
    # _ZONE_CAP_FVG / _ZONE_CAP_OB, nearest first. The state
    # itself is untouched — this is a drawing rule, not a read.
    close_v = _price(getattr(state, "close", None))

    def _zones(attr):
        items = _seq(getattr(state, attr, None), 2000)
        out = []
        seen = set()
        for z in items:
            top = _price(getattr(z, "top", None))
            bottom = _price(getattr(z, "bottom", None))
            created = _exact_int(getattr(z, "created_at", None))
            zdirection = _direction(getattr(z, "direction", None))
            mid_raw = getattr(z, "midpoint", None)
            mid = _price(mid_raw) if mid_raw is not None else None
            if top is None or bottom is None or top <= bottom \
                    or not zdirection \
                    or created is None \
                    or not 0 <= created <= sig_i \
                    or (mid_raw is not None
                        and (mid is None or not bottom <= mid <= top)) \
                    or (top, bottom, created) in seen:
                # A zone created after the signal bar is
                # lookahead; a zero-height zone or a midpoint
                # outside the band is a level that never existed.
                continue
            seen.add((top, bottom, created))
            if mid is None:
                mid = 0.5 * (top + bottom)
            out.append((abs(mid - close_v)
                        if close_v is not None else 0.0,
                        zdirection, top, bottom, mid, created))
        out.sort(key=lambda x: x[0])
        return out

    for _dist, _zd, top, bottom, mid, created in \
            _zones("active_fvgs")[:zone_caps[0]]:
        col = theme["up"] if _zd == 1 else theme["down"]
        ax.add_patch(_rect(
            (max(created, start) - 0.5, bottom),
            x_hi - max(created, start), top - bottom,
            facecolor=col, alpha=0.16, edgecolor=col, linewidth=0.6,
            zorder=1))
        ax.text(x_hi - 0.3, mid, "FVG ", ha="right", va="center",
                fontsize=7.5, color=col)
    for _dist, _zd, top, bottom, mid, created in \
            _zones("active_obs")[:zone_caps[1]]:
        col = theme["up"] if _zd == 1 else theme["down"]
        ax.add_patch(_rect(
            (max(created, start) - 0.5, bottom),
            x_hi - max(created, start), top - bottom,
            facecolor=col, alpha=0.07, edgecolor=col, linewidth=1.1,
            zorder=1))
        ax.text(x_hi - 0.3, mid, "OB ", ha="right",
                va="center", fontsize=7.5, color=col)

    # ---------- candles / line -------------------------------------------
    if style == "line":
        finite_l = l[np.isfinite(l)]
        ax.fill_between(xs, c,
                        float(finite_l.min()) if len(finite_l) else 0.0,
                        color="#2962ff", alpha=0.07, zorder=2)
        ax.plot(xs, c, color="#2962ff", linewidth=1.6, zorder=4)
    else:
        if style == "heikin_ashi":
            ha = heikin_ashi(view)
            ha_arrs = _ohlc(ha) if hasattr(ha, "columns") else None
            bo, bh, bl, bc = ha_arrs if ha_arrs is not None \
                else (o, h, l, c)
        else:
            bo, bh, bl, bc = o, h, l, c
        alpha = theme["candle_alpha"]
        for i in range(len(xs)):
            if not np.isfinite(bc[i]):
                continue  # impossible/corrupt bar: absent
            up = bc[i] >= bo[i]
            col = theme["up"] if up else theme["down"]
            ax.plot([xs[i], xs[i]], [bl[i], bh[i]], color=col,
                    linewidth=0.9, alpha=alpha, zorder=3,
                    solid_capstyle="round")
            lo_b, hi_b = min(bo[i], bc[i]), max(bo[i], bc[i])
            ax.add_patch(_rect(
                (xs[i] - 0.32, lo_b), 0.64, max(hi_b - lo_b, 1e-9),
                facecolor=col, edgecolor=col, alpha=alpha, zorder=3))

    # ---------- volume -----------------------------------------------------
    vol = _volume_array(view)
    if vol is not None:
        vcol = [theme["up"] if cc >= oo else theme["down"]
                for oo, cc in zip(o, c)]
        # volume on a bar that never traded is not volume
        vol = np.where(np.isfinite(c), vol, np.nan)
        axv.bar(xs, np.nan_to_num(vol), width=0.64, color=vcol,
                alpha=0.75 if style != "blueprint" else 0.45)
        axv.set_ylabel("Vol", fontsize=8, color=theme["text"])
        axv.set_ylim(0, float(np.nanmax(vol)) * 1.15)

    # ---------- swings --------------------------------------------------
    for pts, kind in ((getattr(state, "recent_swing_highs", None),
                       "high"),
                      (getattr(state, "recent_swing_lows", None),
                       "low")):
        for idx, price, lab in _swing_labels(pts, kind):
            if not (start <= idx <= sig_i):
                continue
            printed = h[idx - start] if kind == "high" \
                else l[idx - start]
            if not np.isfinite(printed) or abs(price - printed) \
                    > max(1e-9, abs(printed) * 1e-12):
                continue  # swing priced where price never printed
            above = kind == "high"
            ax.plot([idx], [price], marker="v" if above else "^",
                    markersize=5, color=theme["text"], alpha=0.75, zorder=5)
            ax.annotate(lab, (idx, price),
                        xytext=(0, 7 if above else -13),
                        textcoords="offset points", ha="center",
                        fontsize=7.5, color=theme["text"], alpha=0.85,
                        zorder=5)

    # ---------- liquidity pools ----------------------------------------
    _close_v = close_v
    for attr, col, tag, va in (
            ("pools_above", "#e08a00", "BSL", "bottom"),
            ("pools_below", "#00838f", "SSL", "top")):
        seen_pools = set()
        for pool in _seq(getattr(state, attr, None), 64):
            price = _price(getattr(pool, "price", None))
            strength = _exact_int(getattr(pool, "strength", None))
            if price is None or strength is None \
                    or not 0 <= strength < 10 ** 6 \
                    or _close_v is None \
                    or (attr == "pools_above" and price <= _close_v) \
                    or (attr == "pools_below" and price >= _close_v) \
                    or price in seen_pools:
                continue  # a pool on the wrong side is not a pool
            seen_pools.add(price)
            ax.axhline(price, color=col, linewidth=1.0,
                       linestyle=(0, (6, 3)), alpha=0.85, zorder=2)
            ax.text(x_lo + 0.4, price,
                    f" {tag} {_fmt(price)} x{strength}", va=va,
                    fontsize=7.5, color=col)

    # ---------- trendlines ------------------------------------------------
    fs = getattr(state, "features", None)
    if fs is not None:
        trendlines = getattr(getattr(fs, "trendlines", None),
                             "active", None)
        if type(trendlines) in (list, tuple):
            for line in list(trendlines[:64]):
                anchor = _exact_int(
                    getattr(line, "anchor1_index", None))
                if anchor is None or not 0 <= anchor <= sig_i:
                    continue
                xa = max(start, anchor)
                xb = sig_i + margin
                try:
                    ya = _price(line.price_at(xa))
                    yb = _price(line.price_at(xb))
                except Exception:
                    continue
                if ya is None or yb is None:
                    continue
                col = "#7e57c2" if _direction(
                    getattr(line, "direction", None)) == 1 \
                    else "#5c6bc0"
                ax.plot([xa, xb], [ya, yb], color=col, linewidth=1.2,
                        linestyle="-" if _text(getattr(
                            line, "state", ""), 32) == "ACTIVE"
                        else (0, (5, 3)), alpha=0.9, zorder=2)
        # ---------- Fib (when relevant; always on blueprint) -------------
        fib = getattr(fs, "fib", None)
        levels = getattr(fib, "levels", None)
        relevant = any(getattr(fib, k, None) is True for k in
                       ("at_fib", "in_ote_long", "in_ote_short"))
        if type(levels) in (list, tuple) \
                and (relevant or style == "blueprint"):
            _seen_frac = set()
            for item in list(levels[:64]):
                try:
                    frac, price = item
                except (TypeError, ValueError):
                    continue
                frac_v, price_v = _fin(frac), _price(price)
                if frac_v is None or price_v is None \
                        or not 0 <= frac_v <= 2 \
                        or frac_v in _seen_frac:
                    continue
                _seen_frac.add(frac_v)
                ax.axhline(price_v, color="#8d6e00", linewidth=0.6,
                           linestyle=(0, (2, 3)), alpha=0.55, zorder=1)
                ax.text(x_hi - 0.3, price_v,
                        f"{_boundary_fmt(frac_v, 3)} ",
                        ha="right", va="bottom", fontsize=7,
                        color="#8d6e00")

    # ---------- trade levels ----------------------------------------------
    sig_entry = _price(getattr(signal, "entry_ref", None)) \
        if signal is not None else None
    sig_stop = _price(getattr(signal, "invalidation", None)) \
        if signal is not None else None
    sig_targets = []
    if signal is not None:
        d = _direction(getattr(signal, "direction", None))
        zone = getattr(signal, "entry_zone", None)
        if type(zone) in (list, tuple) and len(zone) >= 2:
            zlo, zhi = _price(zone[0]), _price(zone[1])
            if zlo is not None and zhi is not None and zlo < zhi:
                ax.add_patch(_rect(
                    (sig_i - 1.5, zlo), margin + 2.0, zhi - zlo,
                    facecolor="#f7b924", alpha=0.30,
                    edgecolor="#f7b924", linewidth=0.8, zorder=2))
        if sig_entry is not None:
            ax.axhline(sig_entry, color="#f7b924", linewidth=1.4,
                       zorder=4)
            ax.text(x_hi - 0.3, sig_entry,
                    f" ENTRY {_fmt(sig_entry)}", ha="right",
                    va="bottom" if d == 1 else "top", fontsize=8.5,
                    color="#b8860b", fontweight="bold")
            ax.plot([sig_i], [sig_entry], marker="o", markersize=7,
                    color="#f7b924", markeredgecolor=theme["text"],
                    zorder=6)
        if sig_stop is not None:
            ax.axhline(sig_stop, color="#d32f2f", linewidth=1.4,
                       zorder=4)
            ax.text(x_hi - 0.3, sig_stop, " STOP ", ha="right",
                    va="top" if d == 1 else "bottom", fontsize=8.5,
                    color="#d32f2f", fontweight="bold")
        shown, _total = chart_targets(
            getattr(signal, "targets", None), entry=sig_entry,
            direction=d)
        sig_targets = [t for _r, t in shown]
        for rank, t in shown:
            ax.axhline(t, color="#2e7d32", linewidth=1.1,
                       linestyle=(0, (6, 3)), zorder=3)
            ax.text(x_hi - 0.3, t, f" T{rank} {_fmt(t)}", ha="right",
                    va="bottom" if d == 1 else "top", fontsize=8.5,
                    color="#2e7d32")
        if d != 0 and sig_entry is not None and sig_stop is not None \
                and (sig_stop - sig_entry) * d < 0:
            risk = abs(sig_entry - sig_stop)
            if risk > 0:
                t2r = sig_entry + d * 2.0 * risk
                ax.axhline(t2r, color="#2e7d32", linewidth=0.8,
                           linestyle=(0, (2, 2)), alpha=0.7, zorder=3)
                ax.text(x_hi - 0.3, t2r, " 2R ", ha="right",
                        va="bottom" if d == 1 else "top", fontsize=8,
                        color="#2e7d32")

    # ---------- y limits (include visible levels, clamped) ---------------
    bounds = _sound_bounds(view)
    if bounds is None:
        raise ValueError("chart frame has no usable bars")
    lo_v, hi_v = bounds
    cand = [v for v in (sig_stop, sig_entry) if v is not None] \
        + sig_targets
    # Admission tested against the ORIGINAL candle bounds — the
    # old loop re-tested against the growing bounds, so a
    # staircase of levels ratcheted the axis (see signal_model.
    # admit_level_bounds; the 540791314 ladder charts).
    lo_v, hi_v = admit_level_bounds(lo_v, hi_v, cand, mult=1.6)
    pad = 0.07 * max(hi_v - lo_v, abs(hi_v) * 0.002, 1e-6)
    ax.set_ylim(lo_v - pad, hi_v + pad)

    # ---------- annotation box --------------------------------------------
    lines = [_mpl_safe(x) for x in _annotation_lines(
        state, signal, forecast, instrument, mode)]
    ax.text(0.008, 0.992, "\n".join(lines), transform=ax.transAxes,
            va="top", ha="left", fontsize=8.6, family="monospace",
            color=theme["text"], zorder=7,
            bbox=dict(boxstyle="round,pad=0.45", facecolor=theme["bg"],
                      edgecolor=theme["text"], alpha=0.88))

    # ---------- axes polish -------------------------------------------------
    ticks = np.linspace(start, sig_i, 6).astype(int)
    axv.set_xticks(ticks)
    axv.set_xticklabels(
        [_mpl_safe(_ts_text(ts[i], "%m-%d %H:%M") or _text(str(ts[i]) if type(ts[i]) in (int, float) else "", 32), 32) for i in ticks], fontsize=8)
    ax.set_ylabel("Price", fontsize=9, color=theme["text"])
    style_label = {"classic": "Candles", "heikin_ashi": "Heikin-Ashi",
                   "line": "Line + structure",
                   "blueprint": "Blueprint (study)",
                   "signal": "Signal (alert)"}[style]
    ts_txt = _ts_text(getattr(state, "timestamp", ""))
    ax.set_title(_mpl_safe(
        f"{instrument} · {timeframe} · {style_label} · {ts_txt}"),
        fontsize=11, color=theme["text"], loc="left")

    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=dpi, facecolor=theme["bg"],
                metadata={"Software": "GoldenSwing charts"})
    _mpl().close(fig)
    return buf.getvalue()


# ------------------------------------------------------------------ signal
# The phone-first alert chart.  Hierarchy: the TRADE first (direction,
# score, entry, stop, targets as big type in a header band), then clean
# price action with only the trade's own levels.  The "why" (pools,
# zones, fibs, backing factors) rides in the alert caption text — this
# chart must read at phone width without zooming, so it draws nothing
# else.  Deterministic like the other styles: fixed size/DPI, no
# wall-clock text, pinned PNG metadata.
@_pin_restore
def _render_signal(df: pd.DataFrame, state, signal=None, *, window: int = 64,
                   margin: int = 12, instrument: str = "XAUUSD",
                   timeframe: str = "H1", mode: str | None = None) -> bytes:
    theme = dict(_THEMES["signal"])
    if signal is not None:
        signal = _signal_snapshot(signal)
    state = _state_snapshot(state)
    if getattr(signal, "_dissent12", False) \
            or getattr(state, "_dissent12", False):
        signal = None
    _require_gold_scale(df, instrument)
    window = _window(window, 64)
    margin = _window(margin, 12, lo=0, hi=100)
    instrument = _instrument(instrument)
    timeframe = _timeframe(timeframe)
    if not _frame_usable(df):
        raise ValueError("chart frame has no usable bars")
    df = df.copy(deep=True)
    sig_i = _exact_int(getattr(state, "index", None))
    if sig_i is None or not 0 <= sig_i < len(df):
        raise ValueError("state index is outside the frame")
    state = _align_state_ts(state, df, sig_i)
    start = max(0, sig_i - window + 1)
    x_lo, x_hi = start - 0.6, sig_i + margin + 0.4
    view = df.iloc[start:sig_i + 1]

    fig = _mpl().figure(figsize=_SIGNAL_FIGSIZE, dpi=_DPI)
    fig.patch.set_facecolor(theme["bg"])
    gs = fig.add_gridspec(2, 1, height_ratios=[1.55, 8.0], hspace=0.03,
                          left=0.055, right=0.965, top=0.985, bottom=0.045)
    axh = fig.add_subplot(gs[0])
    ax = fig.add_subplot(gs[1])
    for a in (axh, ax):
        a.set_facecolor(theme["bg"])
    axh.axis("off")

    d = _direction(getattr(signal, "direction", None)) \
        if signal is not None else 0
    dir_col = theme["up"] if d == 1 else theme["down"] if d == -1 \
        else theme["text"]
    axh.set_facecolor("#e9f6f3" if d == 1 else "#fdecea" if d == -1
                      else theme["bg"])
    entry_v = _price(getattr(signal, "entry_ref", None)) \
        if signal is not None else None
    stop_v = _price(getattr(signal, "invalidation", None)) \
        if signal is not None else None
    shown_t, _total_t = chart_targets(
        getattr(signal, "targets", None), entry=entry_v, direction=d) \
        if signal is not None else ([], 0)
    zone_pair = None
    zone = getattr(signal, "entry_zone", None) \
        if signal is not None else None
    if type(zone) in (list, tuple) and len(zone) >= 2:
        zlo, zhi = _price(zone[0]), _price(zone[1])
        if zlo is not None and zhi is not None and zlo < zhi:
            zone_pair = (zlo, zhi)

    ts_txt = _ts_text(getattr(state, "timestamp", ""))
    if signal is not None:
        arrow = "▲ LONG" if d == 1 else "▼ SHORT" if d == -1 \
            else "FLAT"
        golden = "  ★ GOLDEN" \
            if getattr(signal, "is_golden", None) is True else ""
        axh.text(0.015, 0.88,
                 _mpl_safe(f"{arrow} {instrument}{golden}"),
                 transform=axh.transAxes, va="top", ha="left",
                 fontsize=24, fontweight="bold", color=dir_col)
        score = _score(getattr(signal, "score", None))
        axh.text(0.985, 0.88,
                 f"score {int(score)}" if score is not None
                 else "score unavailable",
                 transform=axh.transAxes, va="top", ha="right",
                 fontsize=20, fontweight="bold", color=theme["text"])
        risk = abs(entry_v - stop_v) \
            if entry_v is not None and stop_v is not None \
            and d != 0 and (stop_v - entry_v) * d < 0 else 0.0
        axh.text(0.015, 0.60, f"ENTRY  {_fmt(entry_v)}",
                 transform=axh.transAxes, va="top", ha="left",
                 fontsize=19, fontweight="bold", color="#8a6d00")
        if zone_pair is not None:
            axh.text(0.52, 0.60,
                     f"zone {_fmt(zone_pair[0])}–{_fmt(zone_pair[1])}",
                     transform=axh.transAxes, va="top", ha="left",
                     fontsize=14, color=theme["text"])
        risk_txt = f"STOP  {_fmt(stop_v)}"
        atr = _fin(getattr(signal, "atr", None))
        if atr is not None and atr > 0 and risk > 0 \
                and math.isfinite(risk / atr) and risk / atr <= 1000:
            risk_txt += (f"    risk {_fmt(risk)} "
                             f"({_boundary_fmt(risk / atr)}× ATR)")
        axh.text(0.015, 0.36, risk_txt,
                 transform=axh.transAxes, va="top", ha="left",
                 fontsize=17, fontweight="bold", color=theme["down"])
        if shown_t:
            tg = "    ".join(f"T{rank} {_fmt(t)}"
                             for rank, t in shown_t)
            axh.text(0.015, 0.13, tg,
                     transform=axh.transAxes, va="top", ha="left",
                     fontsize=15, fontweight="bold", color=theme["up"])
        kind = _text(getattr(signal, "kind", ""), 128)
        axh.text(0.985, 0.06, _mpl_safe(f"{kind} · {ts_txt}"),
                 transform=axh.transAxes, va="bottom", ha="right",
                 fontsize=11, color=theme["text"], alpha=0.75)
    else:
        axh.text(0.015, 0.80,
                 _mpl_safe(f"{instrument} · {timeframe}"),
                 transform=axh.transAxes, va="top", ha="left",
                 fontsize=22, fontweight="bold", color=theme["text"])
        axh.text(0.015, 0.45, _mpl_safe(f"market read · {ts_txt}"),
                 transform=axh.transAxes, va="top", ha="left",
                 fontsize=14, color=theme["text"], alpha=0.8)

    ax.tick_params(colors=theme["text"], labelsize=11)
    for spine in ax.spines.values():
        spine.set_color(theme["grid"])
    ax.grid(True, color=theme["grid"], linewidth=0.6, alpha=0.7)
    ax.set_xlim(x_lo, x_hi)

    o, h, l, c = _ohlc(view)
    xs = np.arange(start, sig_i + 1, dtype=float)
    for i in range(len(xs)):
        if not np.isfinite(c[i]):
            continue
        up = c[i] >= o[i]
        col = theme["up"] if up else theme["down"]
        ax.plot([xs[i], xs[i]], [l[i], h[i]], color=col, linewidth=1.7,
                zorder=3, solid_capstyle="round")
        lo_b, hi_b = min(o[i], c[i]), max(o[i], c[i])
        ax.add_patch(_rect(
            (xs[i] - 0.36, lo_b), 0.72, max(hi_b - lo_b, 1e-9),
            facecolor=col, edgecolor=col, zorder=3))

    bounds = _sound_bounds(view)
    if bounds is None:
        _mpl().close(fig)
        raise ValueError("chart frame has no usable bars")
    lo_v, hi_v = bounds
    if signal is not None:
        if zone_pair is not None:
            ax.add_patch(_rect(
                (sig_i - 1.5, zone_pair[0]), margin + 2.0,
                zone_pair[1] - zone_pair[0],
                facecolor="#f7b924", alpha=0.28, edgecolor="#f7b924",
                linewidth=1.0, zorder=2))
        if entry_v is not None:
            ax.axhline(entry_v, color="#c99700", linewidth=2.6,
                       zorder=4)
            ax.text(x_hi - 0.3, entry_v,
                    f" ENTRY {_fmt(entry_v)}", ha="right",
                    va="bottom" if d == 1 else "top", fontsize=13,
                    fontweight="bold", color="#8a6d00",
                    bbox=dict(boxstyle="round,pad=0.25",
                              facecolor="#fff8e1",
                              edgecolor="#c99700", alpha=0.95),
                    zorder=6)
            ax.plot([sig_i], [entry_v], marker="o", markersize=10,
                    color="#f7b924", markeredgecolor=theme["text"],
                    markeredgewidth=1.2, zorder=7)
        if stop_v is not None:
            ax.axhline(stop_v, color=theme["down"], linewidth=2.6,
                       zorder=4)
            ax.text(x_hi - 0.3, stop_v, " STOP ", ha="right",
                    va="top" if d == 1 else "bottom", fontsize=13,
                    fontweight="bold", color="#ffffff",
                    bbox=dict(boxstyle="round,pad=0.25",
                              facecolor=theme["down"],
                              edgecolor="none", alpha=0.95), zorder=6)
        risk = abs(entry_v - stop_v) \
            if entry_v is not None and stop_v is not None \
            and d != 0 and (stop_v - entry_v) * d < 0 else 0.0
        # target labels: merge ones that would collide
        groups: list[list[tuple[int, float]]] = []
        min_sep = 0.30 * risk if risk > 0 else 0.0
        for rank, t in sorted(shown_t, key=lambda x: x[1]):
            if groups and min_sep > 0 \
                    and t - groups[-1][-1][1] < min_sep:
                groups[-1].append((rank, t))
            else:
                groups.append([(rank, t)])
        for grp in groups:
            mid = sum(t for _, t in grp) / len(grp)
            txt = " · ".join(f"T{rank} {_fmt(t)}"
                             for rank, t in sorted(grp))
            for _, t in grp:
                ax.axhline(t, color=theme["up"], linewidth=1.8,
                           linestyle=(0, (7, 3)), zorder=3)
            ax.text(x_hi - 0.3, mid, f" {txt}", ha="right",
                    va="center", fontsize=12.5,
                    fontweight="bold", color=theme["up"], zorder=6)
        if d != 0 and risk > 0 and entry_v is not None:
            t2r = entry_v + d * 2.0 * risk
            ax.axhline(t2r, color=theme["up"], linewidth=1.0,
                       linestyle=(0, (2, 2)), alpha=0.75, zorder=3)
            if not any(abs(t2r - t) < 0.25 * risk
                       for _r, t in shown_t):
                ax.text(x_hi - 0.3, t2r, " 2R ", ha="right",
                        va="bottom" if d == 1 else "top",
                        fontsize=11, color=theme["up"], zorder=6)
        cand = [v for v in (stop_v, entry_v) if v is not None] \
            + [t for _r, t in shown_t]
        lo_v, hi_v = admit_level_bounds(lo_v, hi_v, cand, mult=1.2)
    pad = 0.06 * max(hi_v - lo_v, abs(hi_v) * 0.002, 1e-6)
    ax.set_ylim(lo_v - pad, hi_v + pad)

    ticks = np.linspace(start, sig_i, 5).astype(int)
    ts_idx = df.index
    ax.set_xticks(ticks)
    ax.set_xticklabels(
        [_mpl_safe(_ts_text(ts_idx[i], "%m-%d %H:%M"), 32) for i in ticks], fontsize=10.5)

    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=_DPI, facecolor=theme["bg"],
                metadata={"Software": "GoldenSwing charts"})
    _mpl().close(fig)
    return buf.getvalue()

def _annotation_lines(state, signal, forecast, instrument, mode) -> list[str]:
    ts_txt = _ts_text(getattr(state, "timestamp", ""))
    instrument = _instrument(instrument)
    if signal is None:
        # enum fields, not free text: a verdict respelled into
        # trend/vol/session is not a market read (chart8a)
        trend = _text(getattr(state, "trend", ""), 64).lower()
        trend = trend if trend in (
            "up", "down", "flat", "mixed", "unknown",
            "bullish", "bearish") else "unknown"
        vol = _text(getattr(state, "vol_regime", ""), 64).lower()
        vol = vol if vol in (
            "normal", "expansion", "contraction", "high", "low",
            "unknown") else "unknown"
        session = _text(getattr(state, "session", ""), 64).lower()
        session = session if session in (
            "asia", "london", "new_york", "new york", "ny",
            "overlap", "closed", "unknown") else "unknown"
        return [f"{instrument} — market read @ {ts_txt}",
                f"trend {trend} · {vol} vol · {session}"]
    signal = _signal_snapshot(signal)
    if getattr(signal, "_dissent12", False) \
            or getattr(state, "_dissent12", False) \
            or _dissent12(state, (
                "index", "timestamp", "range_high", "range_low",
                "close", "active_fvgs", "active_obs",
                "pools_above", "pools_below",
                "recent_swing_highs", "recent_swing_lows",
                "features", "trend", "vol_regime", "session",
                "atr", "bias", "last_structure_event",
                "structure_event_age", "last_sweep", "sweep_age",
                "eq_position", "zone", "atr_percentile",
                "momentum", "body_ratio", "bull_disp_3",
                "bear_disp_3", "bull_disp_age", "bear_disp_age",
                "bull_disp_fvg_age", "bear_disp_fvg_age",
                "trend_since", "daily_trend", "daily_bias",
                "daily_swing_high", "daily_swing_low",
                "ema_stack", "active_flips", "killzone",
                "session_high", "session_low", "_dissent12"),
                budget=4096):
        return [(f"{instrument} — signal unavailable "
                 f"(dissent) @ {ts_txt}"),
                "trend unknown · unknown vol · unknown"]
    d = _direction(getattr(signal, "direction", None))
    arrow = "LONG ▲" if d == 1 else "SHORT ▼" if d == -1 \
        else "DIRECTION UNKNOWN"
    golden = " · ★ GOLDEN" \
        if getattr(signal, "is_golden", None) is True else ""
    score = _score(getattr(signal, "score", None))
    # floor, never round: 99.6 is not a minted 100
    score_txt = f"{int(score)}" if score is not None else "unavailable"
    # Every signal field read ONCE: a flipping property gave the
    # Entry line one price and the risk/target math another.
    entry_v = _price(getattr(signal, "entry_ref", None))
    stop_v = _price(getattr(signal, "invalidation", None))
    kind_txt = _text(getattr(signal, "kind", ""), 128)
    targets_raw = getattr(signal, "targets", None)
    zone = getattr(signal, "entry_zone", None)
    zone_vals = []
    if type(zone) in (list, tuple):
        zone_vals = [v for v in (_price(x) for x in zone[:2])
                     if v is not None]
    zone_txt = (f" (zone {_fmt(zone_vals[0])}–"
                f"{_fmt(zone_vals[1])})"
                if len(zone_vals) == 2
                and zone_vals[0] < zone_vals[1] else "")
    mode_txt = _text(mode, 64)
    lines = [
        f"{arrow} {instrument} — score {score_txt}{golden}",
        f"{kind_txt}"
        + (f" · mode: {mode_txt}" if mode_txt else "")
        + f" · {ts_txt}",
        f"Entry {_fmt(entry_v)}{zone_txt}",
        f"Stop  {_fmt(stop_v)}",
    ]
    shown_t, _total = chart_targets(
        targets_raw, entry=entry_v, direction=d)
    if entry_v is not None:
        # a foreign-scale target beside an honest one (1.08 /
        # 999999 on gold) is fabricated geometry (chart10a)
        shown_t = [(r, t) for r, t in shown_t
                   if entry_v / 10 <= t <= entry_v * 10]
    if shown_t:
        lines.append("Targets " + " · ".join(
            f"T{rank} {_fmt(t)}" for rank, t in shown_t))
    atr_v = _fin(getattr(signal, "atr", None))
    if entry_v is not None and stop_v is not None and d != 0 \
            and (stop_v - entry_v) * d < 0 \
            and atr_v is not None and atr_v > 0:
        risk = abs(entry_v - stop_v)
        ratio = risk / atr_v
        if math.isfinite(ratio) and ratio <= 1000:
            lines.append(
                f"Risk dist {_fmt(risk)} "
                f"({_boundary_fmt(ratio)}x ATR)")
        else:
            # a denormal ATR minted "infx ATR" geometry
            lines.append(f"Risk dist {_fmt(risk)}")
    lines.append("Backing:")
    raw_factors = getattr(signal, "factors", None)
    if hasattr(raw_factors, "__next__"):
        _gen = []
        for _item in raw_factors:
            _gen.append(_item)
            if len(_gen) >= 100000:
                break
        raw_factors = _gen
    if type(raw_factors) in (set, frozenset) and raw_factors:
        # unordered dissent stated, never an empty Backing:
        lines.append(" \u2022 factors unavailable (unordered set)")
        raw_factors = ()
    elif raw_factors is not None and type(raw_factors) not in (
            list, tuple):
        lines.append(" \u2022 factors unavailable")
        raw_factors = ()
    factors = raw_factors if type(
        raw_factors) in (list, tuple) else ()
    # the count is the TRUE total: capping the scan at 100
    # first understated 1000 factors as "+92 more" and hid
    # the dissent beyond the cap (chart9a)
    total_factors = sum(1 for f in list(factors[:100000])
                        if type(f) is str)
    factors = [_text(f, 256) for f in list(factors[:100])
               if type(f) is str]
    for f in factors[:8]:
        lines.append(f" • {f}")
    if total_factors > 8:
        lines.append(f" • … +{total_factors - 8} more")
    # Only the real ForecastNote: a duck-typed line() callback
    # returned a forged verdict and could mutate the render
    # machinery while doing it (chart8a).
    if type(forecast) is ForecastNote:
        fl = forecast.line()
        if type(fl) is str and _text(fl, 512):
            lines.append(_text(fl, 512))
    return lines


#: Renderer rung that produced the last render()/render_mt5_signal
#: PNG ("lightweight-charts-…+<browser>" or "matplotlib-fallback").
_LAST_RENDER_RUNG: str | None = None


def last_render_rung() -> str | None:
    """Rung label for the most recent render / study-trio PNG."""
    return _LAST_RENDER_RUNG


def render(df: pd.DataFrame, state, signal=None, *, style: str = "classic",
           window: int = 120, margin: int = 12, features=None,
           forecast: ForecastNote | None = None, instrument: str = "XAUUSD",
           timeframe: str = "H1", mode: str | None = None) -> bytes:
    """Render the signal chart to PNG bytes.

    Renderer ladder (CHARTS r2): the page is built once by
    ``charts.study_page`` (TradingView Lightweight Charts, JS
    canvas) and screenshotted by the first available browser
    rung; when no browser rung exists or the shot fails, the
    matplotlib renderer (``_render_mpl``) draws the same read
    and the PNG is stamped ``matplotlib-fallback``. Geometry is
    unchanged: classic family 1600x1000, ``signal`` 1200x1500.
    ``GS_CHART_RENDERER=matplotlib`` pins the fallback rung.
    """
    global _LAST_RENDER_RUNG
    if type(style) is not str or style not in STYLES:
        raise ValueError(
            f"unknown style; expected one of {STYLES}")
    _require_gold_scale(df, instrument)
    from . import study_page
    try:
        model = study_page.build_render_model(
            df, state, signal, style=style,
            window=64 if style == "signal" and window == 120 else window,
            margin=margin, features=features,
            annotation_lines=_annotation_lines(
                state, signal, forecast, instrument, mode),
            instrument=instrument, timeframe=timeframe)
        shot = study_page.screenshot_page(
            study_page.build_chart_page(model),
            width=model["width"], height=model["height"])
        if shot is None:
            raise RuntimeError("no browser rung available")
        png, rung = shot
        _LAST_RENDER_RUNG = f"lightweight-charts-{rung}"
        return study_page.stamp(png, rung)
    except Exception:
        _LAST_RENDER_RUNG = "matplotlib-fallback"
        return study_page.stamp(
            _render_mpl(df, state, signal, style=style, window=window,
                        margin=margin, features=features,
                        forecast=forecast, instrument=instrument,
                        timeframe=timeframe, mode=mode), None)


def render_to_file(path, df, state, signal=None, **kwargs) -> str:
    """Render and write the PNG to ``path``; returns the path.

    Every component is opened O_NOFOLLOW (ancestors as
    directories, relative to the previous dir fd) and the
    final file must be a regular file with a single link: a
    symlink (final or ancestor), a hardlink to another file,
    or a FIFO planted at the chart path must never redirect
    (or block) the write onto another file (write-through)."""
    import os
    import stat as _stat
    from pathlib import Path

    if type(path) is str:
        raw = path
    elif isinstance(path, os.PathLike):
        raw = os.fspath(path)
    else:
        raw = None
    if type(raw) is not str or not raw or "\x00" in raw \
            or len(raw) > 4096:
        raise ValueError("chart path is not usable")
    _fname = raw.replace("\\", "/").rsplit("/", 1)[-1]
    if _scrub10(redact_secret_text(_fname)) != _fname \
            or "8858363750" in _fname:
        # a secret/recipient-bearing filename publishes the
        # secret to every directory listing (chart12a)
        raise ValueError("chart path is not usable")
    target = Path(raw)
    data = render(df, state, signal, **kwargs)
    if type(data) is not bytes:
        raise ValueError("renderer did not return PNG bytes")
    # No O_TRUNC yet: it would truncate a hardlinked victim
    # before the link check below can refuse.
    flags = os.O_WRONLY | os.O_CREAT
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    if hasattr(os, "O_NONBLOCK"):
        flags |= os.O_NONBLOCK
    # Ancestor components are opened one by one with
    # O_NOFOLLOW|O_DIRECTORY relative to the previous dir fd:
    # O_NOFOLLOW on the final component alone let a symlinked
    # parent directory redirect the write anywhere (ancestor
    # write-through), and a path-string open races a swap.
    dir_fds = []
    try:
        if hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_DIRECTORY"):
            parts = target.parts
            if target.is_absolute():
                cur = os.open(target.anchor,
                              os.O_RDONLY | os.O_DIRECTORY)
                dir_fds.append(cur)
                parts = parts[1:]
            else:
                cur = os.open(".", os.O_RDONLY | os.O_DIRECTORY)
                dir_fds.append(cur)
            for part in parts[:-1]:
                if part in ("", "."):
                    continue
                cur = os.open(
                    part,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                    dir_fd=cur)
                dir_fds.append(cur)
            fd = os.open(parts[-1], flags, 0o644, dir_fd=cur)
        else:
            fd = os.open(target, flags, 0o644)
    except BaseException:
        for _dfd in dir_fds:
            os.close(_dfd)
        raise
    try:
        st = os.fstat(fd)
        if not _stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise ValueError(
                "chart path is not a single-link regular file")
        os.ftruncate(fd, 0)
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise OSError("short write on chart path")
            view = view[written:]
    finally:
        os.close(fd)
        for _dfd in dir_fds:
            os.close(_dfd)
    return str(target)


# ------------------------------------------------------------------ MT5
# Multi-timeframe signal chart for the MT5 engine: the WHOLE hierarchy
# stack, never H1-only.  Panels, top to bottom:
#   H4  — structure: H4 candles + H4 POI zone band + D1 bias note.
#   H1  — trigger: H1 candles + trigger bar marked (BOS/MSCH/CHoCH).
#   M15/M30 — entry: entry-clock candles + entry bar marked.
# Every panel shares the same entry / stop / targets / 2R / fill lines,
# so the trade reads identically at every timeframe.  A missing frame
# renders its panel with an explicit "unavailable" label — bars are
# never invented.  Every level drawn comes from the caller.
_MT5_STYLES = ("classic", "blueprint")


def _mt5_candles(ax, view, xs, theme) -> None:
    """Candlesticks for one panel's window view.

    Impossible/corrupt bars are absent — no candle is drawn for
    a bar that never traded."""
    arrs = _ohlc(view)
    if arrs is None:
        return
    o, h, l, c = arrs
    for i in range(min(len(xs), len(c))):
        if not np.isfinite(c[i]):
            continue
        up = c[i] >= o[i]
        col = theme["up"] if up else theme["down"]
        ax.plot([xs[i], xs[i]], [l[i], h[i]], color=col, linewidth=0.9,
                zorder=3, solid_capstyle="round")
        lo_b, hi_b = min(o[i], c[i]), max(o[i], c[i])
        ax.add_patch(_rect(
            (xs[i] - 0.32, lo_b), 0.64, max(hi_b - lo_b, 1e-9),
            facecolor=col, edgecolor=col, zorder=3))


def _mt5_trade_levels(ax, x_hi, *, entry: float, stop: float,
                      broker_stop: float | None,
                      targets: list[float], direction: int, risk: float,
                      fill_price: float | None, theme) -> list[dict]:
    """Shared entry / stops / targets / 2R / fill LINES on one panel.

    Draws the lines now and returns the label specs. Labels are drawn
    later (``_mt5_edge_labels``), after a canvas draw finalizes axes
    positions, so de-collision works in real pixels — entry and stop
    a couple of points apart no longer stack into one illegible blob
    at the right edge. ``stop`` is the structural invalidation;
    ``broker_stop`` is the broker stop when one is known, else None.
    """
    specs: list[dict] = []
    entry, stop = _price(entry), _price(stop)
    broker_stop, fill_price = _price(broker_stop), _price(fill_price)
    direction = _direction(direction)
    # Risk is DERIVED from the levels actually drawn (broker
    # stop first, as the caller computes it), never trusted
    # from the argument: a stale/huge risk minted a 2R line at
    # a price no stop geometry supports, and a wrong-side stop
    # has no 2R at all.
    risk = 0.0
    if direction != 0 and entry is not None:
        for stop_v in (broker_stop, stop):
            if stop_v is not None \
                    and (stop_v - entry) * direction < 0:
                risk = abs(entry - stop_v)
                break

    def _line(value, color, width, style, label, bold=False, size=9):
        if value is None:
            return
        ax.axhline(value, color=color, linewidth=width,
                   linestyle=style, zorder=4 if bold else 3)
        specs.append({"value": float(value), "text": label,
                      "color": color, "bold": bold, "size": size})

    _line(entry, "#f7b924", 1.6, "-", f" ENTRY {_fmt(entry)}", bold=True)
    _line(stop, "#d32f2f", 1.6, "-",
          f" STOP {_fmt(stop)} (structural)", bold=True)
    if broker_stop is not None:
        _line(broker_stop, "#ff7043", 1.6, "-",
              f" BROKER SL {_fmt(broker_stop)}", bold=True)
    # Ladder-aware (2026-11-05): a hot_scalp signal carries every
    # planned hierarchy leg; drawing them all tiled the live
    # panels into green bands (ticket 540791314's fill charts).
    # The chart draws the operative targets + the ladder top,
    # labeled with their TRUE ranks (signal_model.chart_targets);
    # the caller states the full leg count in the header box.
    _shown, _total = chart_targets(targets, entry=entry,
                                   direction=direction)
    for rank, t in _shown:
        _line(t, "#2e7d32", 1.1, (0, (6, 3)),
              f" T{rank} {_fmt(t)}"
              + (" (ladder top)" if rank == _total and _total > 3
                 else ""))
    if direction != 0 and risk > 0 and entry is not None:
        _line(_price(entry + direction * 2.0 * risk), "#2e7d32",
              0.8, (0, (2, 2)), " 2R ", size=8)
    if fill_price is not None:
        _line(fill_price, "#7e57c2", 1.4, (0, (8, 3)),
              f" FILL {_fmt(fill_price)}", bold=True)
    return specs


def _mt5_edge_labels(ax, x_hi, specs: list[dict]) -> None:
    """Draw right-edge level labels, de-collided in display pixels.

    Call only after a canvas draw: ``transData`` needs finalized
    axes positions. This is the ONE right-edge label pass: trade
    levels, nearby-zone levels, Fib levels and the OTE label all
    arrive here as specs, so no label set can land on another —
    the step-7 pass covered trade labels only, and study labels
    drawn raw at the same edge still piled into the trade labels
    (the 2026-10-28 qm_m5 chart). Labels keep their line's color
    and value; a shifted label gets a short vertical leader back
    to its line.
    """
    if _fin(x_hi) is None:
        return
    specs = [sp for sp in (specs or [])
             if type(sp) is dict
             and _fin(sp.get("value")) is not None]
    if not specs:
        return
    orig = [ax.transData.transform((0, _fin(s["value"])))[1]
            for s in specs]
    bbox = ax.bbox
    adj = decollide_label_ys(orig, min_gap=18.0,
                             top=bbox.y1 - 4, bottom=bbox.y0 + 4)
    for s, o_px, a_px in zip(specs, orig, adj):
        a_val = ax.transData.inverted().transform((0, a_px))[1]
        _c = s.get("color")
        # an alpha-hex colour (#RRGGBB00) is invisible ink and
        # a 1pt label is not a label: both dressed a drawn
        # level as labelled while nothing could be read
        # (chart9a)
        _alpha_ok = not (
            isinstance(_c, str) and _c.startswith("#")
            and len(_c) in (5, 9)
            and _c[-2 if len(_c) == 9 else -1:].strip("0") == "")
        color = _c if isinstance(_c, str) and _alpha_ok and (
            _c in ("k", "r", "g", "b", "c", "m", "y", "w",
                   "black", "red", "green", "blue", "white",
                   "gray", "grey", "orange", "purple")
            or (len(_c) in (4, 7, 9) and _c.startswith("#")
                and all(ch in "0123456789abcdefABCDEF"
                        for ch in _c[1:]))) else "#131722"
        size = _fin(s.get("size"))
        size = size if size is not None and 7 <= size <= 72 else 9.0
        if abs(a_px - o_px) > 1.0:
            ax.plot([x_hi - 0.3, x_hi - 0.3],
                    [_fin(s["value"]), a_val],
                    color=color, linewidth=0.7, zorder=5)
        ax.text(x_hi - 0.3, a_val, _mpl_safe(s.get("text"), 256),
                ha="right", va="center",
                fontsize=size, color=color,
                fontweight="bold" if s.get("bold") is True
                else "normal", zorder=6)


def _mt5_panel_ylim(view, *, entry: float, stop: float,
                    broker_stop: float | None = None,
                    targets: list[float], fill_price: float | None,
                    zone: dict | None,
                    extra: list[float] | None = None,
                    ) -> tuple[float, float]:
    """Y limits from the panel's own sound candles + levels.

    (0.0, 1.0) is the no-usable-bars sentinel — callers render
    the panel unavailable instead of charting that axis."""
    bounds = _sound_bounds(view) if hasattr(view, "columns") else None
    if bounds is None:
        return (0.0, 1.0)
    lo_v, hi_v = bounds
    cand = [v for v in (_price(stop), _price(entry))
            if v is not None]
    for seq in (targets, extra):
        if type(seq) in (list, tuple):
            cand += [v for v in (_price(t) for t in seq[:1000])
                     if v is not None]
    for v in (_price(broker_stop), _price(fill_price)):
        if v is not None:
            cand.append(v)
    if type(zone) is dict:
        cand += [v for v in (_price(zone.get("top")),
                             _price(zone.get("bottom")))
                 if v is not None]
    lo_v, hi_v = admit_level_bounds(lo_v, hi_v, cand, mult=1.6)
    pad = 0.07 * max(hi_v - lo_v, 1e-9)
    return lo_v - pad, hi_v + pad


def _swing_ts_text(value) -> str:
    """ISO text of a real timestamp, else "" — an arbitrary
    ``isoformat()``/string rode into the page model as the
    zone's source time (injection + fabricated provenance)."""
    if isinstance(value, (pd.Timestamp, datetime)):
        try:
            ts = pd.Timestamp(value)
        except (TypeError, ValueError, OverflowError):
            return ""
        if pd.isna(ts) or not 1970 <= ts.year <= 2100:
            return ""
        _ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts
        return "" if _ts.timestamp() > time.time() + 2 * 86400 \
            else ts.isoformat()
    ts = _parse_iso_clock(value)
    if ts is None:
        return ""
    _ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts
    return "" if _ts.timestamp() > time.time() + 2 * 86400 \
        else ts.isoformat()


def zones_to_study_dicts(zones, entry: float, signal_zone, cap: int = 8) -> list[dict]:
    """ZoneCache zones -> chart-ready dicts, nearest-first, capped.

    Zones whose level falls inside the signal zone's band are skipped
    (the band already shows that ground). Only dicts come out, so the
    renderer never imports the cache's types.
    """
    cap = _window(cap, 8, lo=0, hi=1000)
    entry_v = _price(entry)
    sig_lo = sig_hi = 0.0
    if type(signal_zone) is dict:
        lo_v, hi_v = _price(signal_zone.get("bottom")), \
            _price(signal_zone.get("top"))
        # an inverted band is absent, never silently swapped
        # into a coherent zone (chart8a)
        if lo_v is not None and hi_v is not None and lo_v < hi_v:
            sig_lo, sig_hi = lo_v, hi_v
    out = []
    seen_z = set()
    _zone_items = zones
    if hasattr(_zone_items, "__next__"):
        _zone_items = [z for _, z in zip(
            range(2000), _zone_items)]
    elif type(_zone_items) in (set, frozenset):
        # a set of zones silently emptied hid every zone it
        # attested (chart11a): materialize deterministically
        _zone_items = sorted(
            _zone_items,
            key=lambda z: (_price(getattr(z, "level", None))
                           or 0.0,
                           _text(getattr(z, "side", ""), 32)))
    for z in _seq(_zone_items, 2000):
        if _dissent12(z, ("level", "side", "tf", "tier",
                          "swing_ts", "instrument", "symbol"),
                      budget=1024):
            continue  # dissent/twin zone is not gold geometry
        _insts = {_text(getattr(z, a, None) or "", 32).upper()
                  for a in ("instrument", "symbol")}
        _insts.discard("")
        if len(_insts) > 1:
            continue  # instrument/symbol twins disagree
        lvl = _price(getattr(z, "level", None))
        if lvl is None:
            continue
        _inst = _text(
            getattr(z, "instrument", None)
            or getattr(z, "symbol", None) or "", 32).upper()
        if _inst and _inst not in (
                "XAUUSD", "XAU/USD", "GOLD", "XAU"):
            continue  # foreign instrument at gold scale (11a)
        if entry_v is not None and not (
                entry_v / 10 <= lvl <= entry_v * 10):
            continue  # foreign scale beside honest (chart10a)
        if sig_lo and sig_hi and sig_lo <= lvl <= sig_hi:
            continue
        _swing_ts = getattr(z, "swing_ts", None)
        _side = _text(getattr(z, "side", ""), 32)
        _tf = _text(getattr(z, "tf", ""), 32).upper()
        _tf = _tf if _tf in _TIMEFRAMES else ""
        if (lvl, _side, _tf) in seen_z:
            continue
        seen_z.add((lvl, _side, _tf))
        _tier = _text(getattr(z, "tier", ""), 32).upper()
        out.append({"level": lvl,
                    "tier": _tier if _tier in ("MAJOR", "MINOR")
                    else "",
                    "side": _side if _side in
                    ("support", "resistance") else "",
                    # Source timeframe + formation time ride along
                    # (2026-11-05): the context role labels every
                    # HTF level with where it came from, and age
                    # is computed against the frame, never guessed.
                    "tf": _tf,
                    "swing_ts": _swing_ts_text(_swing_ts)})
    # one level claimed as both support and resistance is
    # contradictory dissent: neither twin stands (chart11a)
    _sides = {}
    for d in out:
        if d["side"]:
            _sides.setdefault(d["level"], set()).add(d["side"])
    out = [d for d in out
           if len(_sides.get(d["level"], ())) <= 1]
    if entry_v is not None:
        out.sort(key=lambda d: abs(d["level"] - entry_v))
    return out[:cap]


def _mt5_sessions(ax, view, theme) -> None:
    """Killzone shading for one panel, from its own bar timestamps."""
    ts = view.index
    run_start = None
    n = len(view)
    for i in range(n):
        try:
            _name, kz = sessions.session_of(ts[i])
        except Exception:
            continue
        if kz and run_start is None:
            run_start = i
        if (not kz or i == n - 1) and run_start is not None:
            run_end = i if not kz else i + 1
            ax.axvspan(run_start - 0.5, run_end - 0.5,
                       color="#f7b924", alpha=0.07, zorder=0)
            run_start = None


def _mt5_premium_discount(ax, x_lo, x_hi, range_low, range_high, theme) -> None:
    """Dealing-range premium/discount shading + equilibrium line."""
    range_low, range_high = _price(range_low), _price(range_high)
    if range_low is None or range_high is None \
            or range_high <= range_low:
        return  # inverted range: absent, never swapped
    eq = 0.5 * (range_low + range_high)
    ax.axhspan(eq, range_high, color="#ef5350", alpha=0.045, zorder=0)
    ax.axhspan(range_low, eq, color="#26a69a", alpha=0.045, zorder=0)
    ax.axhline(eq, color=theme["text"], linewidth=0.7,
               linestyle=(0, (4, 3)), alpha=0.45, zorder=1)
    ax.text(x_lo + 0.4, range_high, " PREMIUM", va="top", fontsize=7.5,
            color="#ef5350", alpha=0.8)
    ax.text(x_lo + 0.4, eq, " EQ", va="bottom", fontsize=7.5,
            color=theme["text"], alpha=0.7)
    ax.text(x_lo + 0.4, range_low, " DISCOUNT", va="bottom", fontsize=7.5,
            color="#26a69a", alpha=0.8)


def _mt5_nearby_lines(ax, x_hi, nearby_zones, theme) -> list[dict]:
    """Cache zone levels as horizontal lines (MAJOR solid, rest dashed).

    Lines are drawn now; labels come back as specs for the shared
    post-draw de-collision pass (``_mt5_edge_labels``) — a zone label
    drawn raw at the right edge lands on top of a trade label
    whenever the zone sits near the entry, which is the common case.
    """
    specs: list[dict] = []
    seen_n = set()
    for z in _seq(nearby_zones, 200):
        if type(z) is not dict:
            continue
        lvl = _price(z.get("level"))
        if lvl is None:
            continue
        side = _text(z.get("side", ""), 32)
        if side not in ("support", "resistance") \
                or lvl in seen_n:
            continue  # unknown side is not a zone read
        seen_n.add(lvl)
        tier = _text(z.get("tier", ""), 32).upper()
        tier = tier if tier in ("MAJOR", "MINOR") else ""
        col = (theme["up"] if side == "support"
               else theme["down"] if side == "resistance"
               else theme["text"])
        major = tier == "MAJOR"
        ax.axhline(lvl, color=col, linewidth=1.0 if major else 0.6,
                   linestyle="-" if major else (0, (6, 3)),
                   alpha=0.8, zorder=2)
        _tf = _text(z.get("tf", ""), 32).upper()
        _tf = _tf if _tf in _TIMEFRAMES else ""
        specs.append({"value": lvl,
                      "text": f" {_tf + ' ' if _tf else ''}{tier} "
                              f"{lvl:.1f} ",
                      "color": col, "bold": False, "size": 7.5})
    return specs


def _mt5_fib(ax, x_hi, fib_levels, ote_band, theme) -> list[dict]:
    """Auto-Fib retracement lines + the OTE band, on the H1 panel.

    Lines and the OTE span are drawn now; labels come back as specs
    for the shared post-draw de-collision pass (``_mt5_edge_labels``),
    same reason as ``_mt5_nearby_lines``: raw right-edge labels
    collide with the trade labels they sit next to.
    """
    specs: list[dict] = []
    raw_f = _seq(fib_levels, 200)
    seen_frac = set()
    for item in raw_f:
        try:
            frac, price = item
        except (TypeError, ValueError):
            continue
        frac_v, price_v = _fin(frac), _price(price)
        if frac_v is None or price_v is None \
                or not 0 <= frac_v <= 2 or frac_v in seen_frac:
            continue
        seen_frac.add(frac_v)
        ax.axhline(price_v, color="#8d6e00", linewidth=0.6,
                   linestyle=(0, (4, 3)), zorder=2)
        specs.append({"value": price_v,
                      "text": f" {_boundary_fmt(frac_v, 3)} ",
                      "color": "#8d6e00", "bold": False, "size": 7.5})
    if type(ote_band) in (list, tuple) and len(ote_band) >= 2:
        lo, hi = _price(ote_band[0]), _price(ote_band[1])
        if lo is not None and hi is not None and lo < hi:
            ax.axhspan(lo, hi, color="#8d6e00", alpha=0.10, zorder=1)
            specs.append({"value": float(hi), "text": " OTE ",
                          "color": "#8d6e00", "bold": True, "size": 7.5})
    return specs


#: The QM pattern's color family — one hue, three linestyles,
#: distinct from zones (amber), fib (gold-brown), sessions and
#: the trade levels.
_QM_COLOR = "#8e24aa"


def _mt5_qm_pattern(ax, x_hi, pattern: dict, view_index,
                    theme) -> list[dict]:
    """Draw the QM pattern's geometry on the entry panel: head
    (dotted), neckline (dashed) and the QM level (dash-dot),
    plus a touch marker when the touch bar is inside the view.

    Labels come back as specs for the shared post-draw
    de-collision pass (``_mt5_edge_labels``) — the QM labels
    obey the same whole-surface rule as every other label set.
    The caller owns the guard: ``pattern`` arrives only for a
    confirmed, this-signal QM (see the runner's
    _qm_pattern_for_chart); the renderer draws what it is
    given, like every other study."""
    specs: list[dict] = []
    if type(pattern) is not dict:
        return specs
    for key, style, bold in (("head", (0, (1, 2)), True),
                             ("neckline", (0, (5, 3)), True),
                             ("level", (0, (6, 2, 1, 2)), False)):
        price = _price(pattern.get(key))
        if price is None:
            continue
        ax.axhline(price, color=_QM_COLOR, linewidth=0.9,
                   linestyle=style, zorder=2)
        specs.append({"value": price,
                      "text": f" QM {key.upper()} {_fmt(price)} ",
                      "color": _QM_COLOR, "bold": bold,
                      "size": 7.5})
    touch_ts = pattern.get("touch_ts")
    if touch_ts is not None and view_index is not None:
        try:
            pos = view_index.get_loc(pd.Timestamp(touch_ts))
            if isinstance(pos, (int, np.integer)) \
                    and not isinstance(pos, bool) \
                    and 0 <= pos < len(view_index):
                ax.axvline(float(pos), color=_QM_COLOR, linewidth=0.8,
                           linestyle=(0, (2, 2)), alpha=0.75, zorder=1)
                ax.text(float(pos), 0.985, " QM TOUCH ",
                        transform=ax.get_xaxis_transform(),
                        ha="center", va="top", fontsize=7.5,
                        color="#ffffff", fontweight="bold",
                        bbox=dict(boxstyle="round,pad=0.2",
                                  facecolor=_QM_COLOR,
                                  edgecolor="none", alpha=0.9),
                        zorder=6)
        except Exception:
            pass  # touch outside the visible window: lines only
    return specs


#: Session levels' color family — the A-jay reference blue for
#: session highs, muted grey for session lows; the range band is
#: the same blue at low alpha.
_SESSION_HIGH_COLOR = "#1a5fd7"
_SESSION_LOW_COLOR = "#555555"
_SESSION_BAND = "#2563eb"


def _mt5_session_levels(ax, x_hi, levels, theme) -> list[dict]:
    """Named session levels as horizontal lines (high blue dashed,
    low grey dashed).  Labels come back as specs for the shared
    post-draw de-collision pass, like every other level set."""
    specs: list[dict] = []
    seen_s = set()
    for lvl in _seq(levels, 64):
        if type(lvl) is not dict:
            continue
        hi, lo = _price(lvl.get("high")), _price(lvl.get("low"))
        if hi is None or lo is None or hi < lo \
                or (hi, lo) in seen_s:
            continue
        seen_s.add((hi, lo))
        # weekday session labels only: free text here is a
        # verdict wearing a session level's name (chart8a)
        _days = ("Monday", "Tuesday", "Wednesday", "Thursday",
                 "Friday", "Saturday", "Sunday")
        _lh = _text(lvl.get("label_high"), 64)
        _lh = _lh if _lh in tuple(f"{d} H" for d in _days) \
            else "SESSION H"
        _ll = _text(lvl.get("label_low"), 64)
        _ll = _ll if _ll in tuple(f"{d} L" for d in _days) \
            else "SESSION L"
        ax.axhline(hi, color=_SESSION_HIGH_COLOR, linewidth=0.9,
                   linestyle=(0, (6, 3)), alpha=0.85, zorder=2)
        specs.append({"value": hi,
                      "text": f" {_lh} {_fmt(hi)} ",
                      "color": _SESSION_HIGH_COLOR, "bold": True,
                      "size": 7.5})
        ax.axhline(lo, color=_SESSION_LOW_COLOR, linewidth=0.9,
                   linestyle=(0, (6, 3)), alpha=0.85, zorder=2)
        specs.append({"value": lo,
                      "text": f" {_ll} {_fmt(lo)} ",
                      "color": _SESSION_LOW_COLOR, "bold": False,
                      "size": 7.5})
    return specs


def _mt5_session_range(ax, view_len, offset, band, theme
                       ) -> list[dict]:
    """The prior session's range as a blue band over its bars.

    Bars outside the visible window are clamped, not invented:
    a session wholly outside the window draws nothing."""
    specs: list[dict] = []
    if type(band) is not dict:
        return specs
    top, bottom = _price(band.get("top")), _price(band.get("bottom"))
    start_bar = _exact_int(band.get("start_bar"))
    end_bar = _exact_int(band.get("end_bar"))
    offset, view_len = _exact_int(offset), _exact_int(view_len)
    if top is None or bottom is None or top <= bottom \
            or start_bar is None or end_bar is None \
            or offset is None or view_len is None \
            or view_len <= 0 or start_bar > end_bar:
        return specs
    x0 = max(start_bar - offset, 0) - 0.5
    x1 = min(end_bar - offset, view_len - 1) + 0.5
    if x1 <= x0:
        return specs
    ax.add_patch(_rect(
        (x0, bottom), x1 - x0, top - bottom,
        facecolor=_SESSION_BAND, alpha=0.18, edgecolor="none",
        zorder=1))
    _days = ("Monday", "Tuesday", "Wednesday", "Thursday",
             "Friday", "Saturday", "Sunday")
    _lab = _text(band.get("label"), 64)
    _lab = _lab if _lab in tuple(
        f"{d} range" for d in _days) + tuple(
        f"{d} range (forming)" for d in _days) \
        else "SESSION RANGE"
    specs.append({"value": top,
                  "text": f" {_lab} {_fmt(top)} ",
                  "color": _SESSION_HIGH_COLOR, "bold": True,
                  "size": 7.5})
    return specs


def _mt5_expected_path(ax, view_len, offset, path, theme
                       ) -> list[dict]:
    """The expected path: a polyline through measured points to
    the named session target, arrowed at the target with a $
    marker.  The endpoint sits three bars past the last bar (the
    role margin is twelve) and is a projection — the label says
    so by naming the target level, never a price that will be.
    """
    specs: list[dict] = []
    view_len, offset = _exact_int(view_len), _exact_int(offset)
    if type(path) is not dict or view_len is None \
            or view_len <= 0 or offset is None or offset < 0:
        return specs
    target_price = _price(path.get("target_price"))
    points = path.get("points")
    if target_price is None \
            or type(points) not in (list, tuple) \
            or not 2 <= len(points) <= 200:
        return specs
    xs: list[float] = []
    ys: list[float] = []
    prev_bar = None
    for i, pt in enumerate(points):
        if type(pt) is not dict:
            return []
        price = _price(pt.get("price"))
        bar = pt.get("bar")
        if price is None:
            return []
        if bar is None:
            # Exactly one projected endpoint, last, AT the
            # named target price — anything else is a drawn
            # path to a level the label does not name.
            if i != len(points) - 1 or abs(price - target_price) \
                    > max(1e-9, abs(target_price) * 1e-12):
                return []
            xs.append(float(view_len - 1 + 3))
        elif _exact_int(bar) is not None \
                and bar < offset + view_len \
                and (prev_bar is None or bar > prev_bar):
            # Measured points only, in time order: a future/
            # unsorted/huge bar drew a lookahead polyline (or
            # crashed on float(10**400)). Points before the
            # window are simply not drawn.
            prev_bar = bar
            if bar < offset:
                continue
            xs.append(float(bar - offset))
        else:
            return []
        ys.append(price)
    if len(xs) < 2 or points[-1].get("bar") is not None:
        return specs
    ax.plot(xs, ys, color="#111111", linewidth=1.6, zorder=4)
    ax.annotate("", xy=(xs[-1], ys[-1]), xytext=(xs[-2], ys[-2]),
                arrowprops=dict(arrowstyle="->", color="#111111",
                                lw=1.6), zorder=4)
    ax.text(xs[-1] + 0.3, ys[-1], r"\$", fontsize=11,
            color="#2e7d32", fontweight="bold", ha="left",
            va="center", zorder=6)
    _days = ("Monday", "Tuesday", "Wednesday", "Thursday",
             "Friday", "Saturday", "Sunday")
    _tlab = _text(path.get("target_label"), 64)
    _tlab = _tlab if _tlab in tuple(
        f"{d} {s}" for d in _days for s in ("H", "L")) \
        else "TARGET"
    specs.append({"value": target_price,
                  "text": f" {_tlab} {_fmt(target_price)} $ ",
                  "color": "#111111", "bold": True, "size": 8.0})
    return specs

def _clocks_snapshot(clocks):
    """One-read clocks copy: a flipping entry_tf gave the
    provenance stamp one clock and the panel another."""
    if clocks is None:
        return None
    from types import SimpleNamespace as _NS

    return _NS(
        management_tf=getattr(clocks, "management_tf", ""),
        context_tf=getattr(clocks, "context_tf", ""),
        entry_tf=getattr(clocks, "entry_tf", ""),
        formation_tf=getattr(clocks, "formation_tf", ""),
        source=getattr(clocks, "source", ""),
        context_hold=getattr(clocks, "context_hold", None))


@_pin_restore
@_close_new_figs_on_error
def _render_mt5_signal_mpl(h1: pd.DataFrame, *, zone: dict | None,
                       entry: float, stop: float,
                       targets: list[float] | None = None,
                       direction: int = 0, verdict: dict | None = None,
                       playbook: str = "", score: float | None = None,
                       decision_score: float | None = None,
                       broker_stop: float | None = None,
                       instrument: str = "XAUUSD",
                       fill_price: float | None = None,
                       window: int = 120,
                       h4: pd.DataFrame | None = None,
                       entry_frame: pd.DataFrame | None = None,
                       entry_clock: str | None = None,
                       style: str = "classic",
                       h4_window: int = 60,
                       entry_window: int = 60,
                       nearby_zones: list[dict] | None = None,
                       fib_levels: list[tuple[float, float]] | None = None,
                       fib_range: tuple[float, float] | None = None,
                       ote_band: tuple[float, float] | None = None,
                       qm_pattern: dict | None = None,
                       clocks=None,
                       frames: dict | None = None) -> list[bytes]:
    """Render the MT5 multi-timeframe signal chart to PNG bytes.

    THREE PNGs, one per panel (H4 structure / H1 trigger /
    entry-TF entry), all sharing the same trade levels — owner
    order 2026-10-31 ("It should be 3 PNG"): each timeframe is
    its own full-size image, not a squished third of one tall
    stack.  ``h1`` is required; ``h4`` and
    ``entry_frame`` are optional — a missing frame renders its panel
    with an explicit "unavailable" label, never with invented bars.
    ``entry_clock`` defaults to the verdict's entry clock (M15/M30).
    ``style`` is ``"classic"`` or ``"blueprint"`` (the two MT5 chart
    classes).  Every level drawn comes from the caller — nothing is
    inferred, estimated, or defaulted.  Step 7: ``decision_score``
    (the score recorded for the signal) is what the page shows;
    ``score`` is only the legacy fallback for old callers, and no
    score at all renders as "Score unavailable", never a placeholder.
    ``broker_stop`` is the broker stop when one is known (fill /
    pending charts); signal charts pass None and the page says so.
    Panel roles come from the route + entry clock (see
    ``charts.signal_model``): on native routes H1 is context, not
    the trigger.

    Studies (at most four, all caller-supplied except sessions,
    which shade the panels' own bar timestamps):
    - signal zone band (H4 panel) + ``nearby_zones`` cache levels
      (all panels);
    - ``fib_levels`` auto-Fib retracements + ``ote_band`` (H1 panel),
      computed by the engine's feature pipeline on the H1 frame;
    - ``fib_range`` dealing-range premium/discount shading (H1 panel);
    - killzone session shading (all panels, from bar timestamps);
    - ``qm_pattern`` — the signal's own QM geometry (head /
      neckline / level / touch) on the entry panel, when the
      caller passes it.  The caller owns the staleness guard:
      a pattern is passed only for a confirmed, this-signal QM.
    """
    if type(style) is not str or style not in _MT5_STYLES:
        raise ValueError(
            f"unknown MT5 chart style; expected one of "
            f"{_MT5_STYLES}")
    theme = dict(_THEMES[style])
    if clocks is None and not _frame_usable(h1):
        raise ValueError("render_mt5_signal needs a non-empty H1 frame")
    window = _window(window, 120)
    h4_window = _window(h4_window, 60)
    entry_window = _window(entry_window, 60)
    entry, stop = _price(entry), _price(stop)
    broker_stop, fill_price = _price(broker_stop), _price(fill_price)
    direction = _direction(direction)
    playbook = _text(playbook, 128)
    instrument = _instrument(instrument)
    _require_gold_scale(h1, instrument)
    verdict = verdict if type(verdict) is dict else {}
    if _dissent12(verdict, ("trigger", "bias_d1", "bias_h4",
                            "zone", "entry_clock",
                            "formation_ts", "first_touch_ts"),
                  budget=4096) \
            or _dissent12(verdict.get("trigger")):
        verdict = {}
        direction = 0
        fill_price = None
    targets = [t for t in (_price(x) for x in
                           (targets[:1000]
                            if type(targets) in (list, tuple)
                            else ()))
               if t is not None]
    risk = (abs(entry - broker_stop)
            if entry is not None and broker_stop is not None
            else abs(entry - stop)
            if entry is not None and stop is not None else 0.0)
    shown_score = score_text(decision_score, fallback=score)
    _clock = entry_clock if isinstance(entry_clock, str) \
        and entry_clock else verdict.get("entry_clock")
    clock = _timeframe(_clock, default="M15")
    clocks = _clocks_snapshot(clocks)
    if clocks is not None:
        clock = _timeframe(
            getattr(clocks, "entry_tf", ""), default=clock)
    bias_d1 = _direction(verdict.get("bias_d1", 0))
    bias_h4 = _direction(verdict.get("bias_h4", 0))
    trigger = _text(verdict.get("trigger"), 128) or "?"

    if clocks is not None:
        # SPEC §8.1: the panels are the resolved role clocks —
        # management / context / entry — drawn from the frame
        # map.  The zone band rides the context panel; the fib
        # study rides whichever panel IS H1 (the frame it was
        # computed on), and is skipped when no panel is H1 —
        # never drawn on a wrong frame.
        global _LAST_CHART_PROVENANCE
        all_frames = dict(frames) if type(frames) is dict else {}
        if all_frames.get("H1") is None and h1 is not None:
            all_frames["H1"] = h1
        mgmt_tf = _timeframe(
            getattr(clocks, "management_tf", ""), default="H1")
        ctx_tf = _timeframe(
            getattr(clocks, "context_tf", ""), default="H4")
        entry_tf = _timeframe(
            getattr(clocks, "entry_tf", ""), default=clock)
        role_frames = [all_frames.get(mgmt_tf),
                       all_frames.get(ctx_tf),
                       all_frames.get(entry_tf)]
        if not any(_frame_usable(f) for f in role_frames):
            raise ValueError(
                "render_mt5_signal needs at least one non-empty "
                "role frame")
        _LAST_CHART_PROVENANCE = _chart_provenance(
            clocks, None, None, style=f"signal-{style}")
        panels = [
            [role_frames[0], window,
             f"{mgmt_tf} — trade", False, None, mgmt_tf == "H1"],
            [role_frames[1], h4_window,
             f"{ctx_tf} — context · D1 bias {bias_d1:+d}"
             f" · H4 bias {bias_h4:+d}", True, None,
             ctx_tf == "H1"],
            [role_frames[2], entry_window,
             f"{entry_tf} — entry", False, "ENTRY",
             entry_tf == "H1"],
        ]
        if trigger != "?":
            for _p, _tf in zip(panels, (mgmt_tf, ctx_tf, entry_tf)):
                if _tf == "H1":
                    _p[4] = f"TRIGGER {trigger}"
                    break
        panel_tfs = [mgmt_tf, ctx_tf, entry_tf]
    else:
        h1_role = panel_role("H1", playbook=playbook,
                             entry_clock=clock)
        h1_title = f"H1 — {h1_role}"
        if trigger != "?":
            h1_title += f": {trigger}"
        panels = [
            # (frame, window, title, zone band?, marker, is H1?)
            (h4, h4_window,
             f"H4 — structure · D1 bias {bias_d1:+d} · "
             f"H4 bias {bias_h4:+d}", True, None, False),
            (h1, window, h1_title, False,
             f"TRIGGER {trigger}" if trigger != "?" else None, True),
            (entry_frame, entry_window, f"{clock} — entry", False,
             "ENTRY", False),
        ]
        panel_tfs = ["H4", "H1", clock]
    verdict_box_done = False
    panel_pngs: list[bytes] = []
    for _pi, (frame, win, title, show_zone, marker, is_h1) \
            in enumerate(panels):
        is_entry_panel = _pi == 2
        # One figure per panel (the 3-PNG order): full width,
        # readable height, the shared header line on each so a
        # saved or forwarded panel still names its signal.
        fig = _mpl().figure(figsize=(16, 5.6), dpi=_DPI)
        fig.patch.set_facecolor(theme["bg"])
        fig.suptitle(_mpl_safe(
            f"{instrument} · MT5 signal · {playbook} · "
            f"{shown_score}"),
                     fontsize=12, color=theme["text"], x=0.02,
                     ha="left")
        ax = fig.add_subplot(1, 1, 1)
        fig.subplots_adjust(left=0.05, right=0.97, top=0.84,
                            bottom=0.13)
        panel_specs: list[dict] = []
        panel_x_hi = 0.0
        ax.set_facecolor(theme["bg"])
        ax.tick_params(colors=theme["text"], labelsize=8)
        for spine in ax.spines.values():
            spine.set_color(theme["grid"])
        ax.grid(True, color=theme["grid"], linewidth=0.5, alpha=0.7)
        ax.set_title(_mpl_safe(title), fontsize=11,
                     color=theme["text"], loc="left")
        if not _frame_usable(frame):
            # Missing/all-corrupt frame: label the gap, never
            # invent bars or a fabricated axis.
            ax.set_xlim(0, 10)
            ax.set_ylim(0, 1)
            ax.text(5, 0.5, _mpl_safe(
                f"{title.split(' —')[0]} frame unavailable — "
                "panel not charted (no bars invented)"),
                    ha="center", va="center", fontsize=10,
                    color=theme["text"], alpha=0.8)
            ax.set_xticks([])
            ax.set_yticks([])
            _buf = io.BytesIO()
            fig.savefig(_buf, format="png", dpi=_DPI,
                        facecolor=theme["bg"],
                        metadata={"Software": "GoldenSwing charts"})
            _mpl().close(fig)
            panel_pngs.append(_buf.getvalue())
            continue
        view = frame.iloc[-win:]
        xs = np.arange(len(view), dtype=float)
        x_lo, x_hi = -0.6, len(view) - 1 + 12.4
        ax.set_xlim(x_lo, x_hi)
        _mt5_candles(ax, view, xs, theme)
        _mt5_sessions(ax, view, theme)
        if show_zone and type(zone) is dict:
            ztop, zbot = _price(zone.get("top")), _price(zone.get("bottom"))
            if ztop is not None and zbot is not None and ztop > zbot:
                ax.axhspan(zbot, ztop, color="#f7b924", alpha=0.25,
                           zorder=1)
                ax.axhline(ztop, color="#b8860b", linewidth=0.9,
                           linestyle=(0, (4, 3)), zorder=2)
                ax.axhline(zbot, color="#b8860b", linewidth=0.9,
                           linestyle=(0, (4, 3)), zorder=2)
                ax.text(x_lo + 0.4, ztop, _mpl_safe(
                    f" {panel_tfs[_pi]} ZONE "
                    f"{_text(zone.get('kind', ''), 64)} "
                    f"{_fmt(zbot)}–{_fmt(ztop)}"),
                        va="bottom", fontsize=8.5, color="#8a6d00",
                        fontweight="bold")
        study_specs = _mt5_nearby_lines(ax, x_hi, nearby_zones, theme)
        if is_h1:
            if type(fib_range) in (list, tuple) \
                    and len(fib_range) >= 2:
                _mt5_premium_discount(ax, x_lo, x_hi, fib_range[0],
                                      fib_range[1], theme)
            study_specs += _mt5_fib(ax, x_hi, fib_levels, ote_band,
                                    theme)
        qm_extra: list[float] = []
        if is_entry_panel and type(qm_pattern) is dict:
            study_specs += _mt5_qm_pattern(
                ax, x_hi, qm_pattern, view.index, theme)
            qm_extra = [v for v in (_price(qm_pattern.get(k))
                                    for k in ("head", "neckline",
                                              "level"))
                        if v is not None]
        lo_v, hi_v = _mt5_panel_ylim(
            view, entry=entry, stop=stop, broker_stop=broker_stop,
            targets=targets, fill_price=fill_price,
            zone=zone if show_zone else None,
            extra=qm_extra)
        ax.set_ylim(lo_v, hi_v)
        panel_x_hi = x_hi
        panel_specs = _mt5_trade_levels(
            ax, x_hi, entry=entry, stop=stop, broker_stop=broker_stop,
            targets=targets, direction=direction, risk=risk,
            fill_price=fill_price, theme=theme) + study_specs
        if marker is not None:
            last = len(view) - 1
            ax.axvspan(last - 0.5, last + 0.5, color="#7e57c2",
                       alpha=0.12, zorder=1)
            ax.text(last, hi_v - 0.02 * (hi_v - lo_v),
                    _mpl_safe(f" {marker} "),
                    ha="center", va="top", fontsize=8.5,
                    color="#ffffff", fontweight="bold",
                    bbox=dict(boxstyle="round,pad=0.25",
                              facecolor="#7e57c2", edgecolor="none",
                              alpha=0.95), zorder=6)
            if fill_price is not None:
                ax.plot([last], [fill_price], marker="o", markersize=7,
                        color="#7e57c2",
                        markeredgecolor=theme["text"], zorder=6)
        # Verdict box on the first available panel (H4 preferred).
        # Lines come from study_page.mt5_verdict_lines — the ONE
        # builder both rungs read, so they can never disagree.
        if not verdict_box_done:
            from .study_page import mt5_verdict_lines
            vlines = mt5_verdict_lines(
                direction=direction, instrument=instrument,
                playbook=playbook, shown_score=shown_score,
                verdict=verdict, bias_d1=bias_d1, bias_h4=bias_h4,
                trigger=trigger, clock=clock, entry=entry, stop=stop,
                broker_stop=broker_stop, fill_price=fill_price,
                targets=targets)
            ax.text(0.008, 0.992,
                    "\n".join(_mpl_safe(x) for x in vlines),
                    transform=ax.transAxes, va="top", ha="left",
                    fontsize=8.6, family="monospace",
                    color=theme["text"], zorder=7,
                    bbox=dict(boxstyle="round,pad=0.45",
                              facecolor=theme["bg"],
                              edgecolor=theme["text"], alpha=0.88))
            verdict_box_done = True
        ticks = np.linspace(0, len(view) - 1, 5).astype(int)
        ts = view.index
        ax.set_xticks(ticks)
        ax.set_xticklabels(
            [_mpl_safe(_ts_text(ts[i], "%m-%d %H:%M"), 32) for i in ticks], fontsize=8)
        ax.set_ylabel("Price", fontsize=9, color=theme["text"])

        # Labels last: a canvas draw finalizes axes positions, so
        # the de-collision pass measures real pixels, not estimates.
        fig.canvas.draw()
        _mt5_edge_labels(ax, panel_x_hi, panel_specs)
        buf = io.BytesIO()
        fig.savefig(buf, format="png", dpi=_DPI,
                    facecolor=theme["bg"],
                    metadata={"Software": "GoldenSwing charts"})
        _mpl().close(fig)
        panel_pngs.append(buf.getvalue())
    return panel_pngs



def render_mt5_signal(h1: pd.DataFrame, **kwargs) -> list[bytes]:
    """The MT5 study trio: JS-canvas rung first, matplotlib fallback.

    Same inputs, panels, studies and geometry (1600x560 per
    panel) as ``_render_mt5_signal_mpl`` — the pages are built
    by ``charts.study_page.build_mt5_study_models`` and
    screenshotted; the trio never mixes rungs, and a fallback
    trio is stamped ``matplotlib-fallback`` on every panel.
    Validation errors (unknown style, empty frames) raise from
    the matplotlib path's checks before any fallback swallows
    them: they are caller errors, not renderer failures.
    """
    global _LAST_RENDER_RUNG, _LAST_CHART_PROVENANCE
    style = kwargs.get("style", "classic")
    if type(style) is not str or style not in _MT5_STYLES:
        raise ValueError(
            f"unknown MT5 chart style; expected one of "
            f"{_MT5_STYLES}")
    clocks = kwargs.get("clocks")
    if clocks is None and not _frame_usable(h1):
        raise ValueError("render_mt5_signal needs a non-empty H1 frame")
    _require_gold_scale(h1, kwargs.get("instrument", "XAUUSD"))
    from . import study_page
    try:
        models = study_page.build_mt5_study_models(h1, **kwargs)
        if clocks is not None and not any(
                m.get("bars") for m in models):
            raise ValueError(
                "render_mt5_signal needs at least one non-empty "
                "role frame")
        pngs, rung = [], None
        for model in models:
            shot = study_page.screenshot_page(
                study_page.build_chart_page(model),
                width=model["width"], height=model["height"])
            if shot is None:
                raise RuntimeError("no browser rung available")
            png, rung = shot
            pngs.append(study_page.stamp(png, rung))
        if clocks is not None:
            _LAST_CHART_PROVENANCE = _chart_provenance(
                clocks, None, None, style=f"signal-{style}")
        _LAST_RENDER_RUNG = f"lightweight-charts-{rung}"
        return pngs
    except ValueError:
        raise
    except Exception:
        _LAST_RENDER_RUNG = "matplotlib-fallback"
        return [study_page.stamp(png, None)
                for png in _render_mt5_signal_mpl(h1, **kwargs)]


# ------------------------------------------------------------------ roles
# Role-based alert charts (owner spec, 2026-11-05): the three PNGs
# an alert sends each have ONE job, and all three read the
# canonical studies in charts.signal_model — the same model the
# HTML signal view reads, so the mediums cannot disagree.
#
#   A · Trade — fill overview: the position's truth on its
#       management timeframe. Planned vs actual are different
#       visual objects, always: planned targets are dashed and
#       labeled "(planned)"; the fill, the broker stop's step
#       path through every confirmed modification, partial legs
#       and the exit are the actuals. The structural invalidation
#       and the broker SL are separate lines with separate names.
#   B · H1 — context: why the market presented the opportunity.
#       Swings, the last structure event, the RELEVANT active
#       zones (nearest, capped, with age), the nearest pool each
#       side, HTF cache levels labeled with their source TF.
#   C · Entry timeframe — entry precision: the formation, up
#       close. Zone boundaries, the trigger candle, the fill,
#       the stop/target geometry, and ONLY the indicator
#       families the strategy's recorded evidence used.
#
# Visual language (the alert default): light background, green /
# red candles, subtle grey grid, price axis on the RIGHT, time
# axis at the bottom, a separate volume pane, at most
# MAX_ROLE_OVERLAYS study families per panel, and every
# right-edge label through the ONE de-collision pass
# (_mt5_edge_labels) — whole-surface, no exceptions. The legacy
# render_mt5_signal stays as the named study profiles
# (classic / blueprint) for callers that ask for the full study.
_ROLE_FIGSIZE = (12.42, 15.0)  # 1242x1500; match TV rung
_ROLE_MARGIN = 12


def _hhmm(ts_epoch: float) -> str:
    v = _fin(ts_epoch)
    if v is None or not 0 <= v <= 4102444800:
        return "--:--"
    return datetime.fromtimestamp(
        v, tz=timezone.utc).strftime("%H:%M")


def _ts_to_pos(index, ts_epoch) -> int | None:
    """Panel-frame position of the bar containing a timestamp.

    None when the timestamp predates the frame or lies beyond
    the last bar's own interval — a future event clamped onto
    the last bar is a lookahead marker, never placed by
    guessing."""
    v = _fin(ts_epoch)
    if v is None or not 0 <= v <= 4102444800:
        return None
    try:
        if isinstance(index, pd.DatetimeIndex) and (
                index.isna().any() or index.has_duplicates):
            return None  # NaT/duplicate clock: position is a guess
        ns = index.asi8
        if len(ns) == 0 or np.any(np.diff(ns) < 0):
            return None  # unsorted clock: position would be a guess
        target = int(v * 1e9)
        if target < int(ns[0]):
            return None
        if len(ns) > 1:
            gaps = np.diff(ns)
            gaps = gaps[gaps > 0]
            allowance = int(np.median(gaps)) if len(gaps) \
                else 3600 * 10 ** 9
        else:
            allowance = 86400 * 10 ** 9
        if target >= int(ns[-1]) + allowance:
            return None
        pos = int(np.searchsorted(ns, target, side="right")) - 1
    except Exception:
        return None
    return pos if 0 <= pos < len(index) else None


def _role_scaffold(title: str, header: str):
    """Figure + price/volume axes in the alert visual language."""
    # a copy: the shared theme dict let a callback recolour
    # every later panel/render mid-flight (chart9a)
    theme = dict(_THEMES["classic"])
    fig = _mpl().figure(figsize=_ROLE_FIGSIZE, dpi=_DPI)
    fig.patch.set_facecolor(theme["bg"])
    # Portrait fallback uses the same 1242x1500 canvas as the
    # Lightweight Charts rung. Keep the header compact: the old
    # landscape top=0.80 left a large empty band when rendered
    # portrait and pushed useful candles below the phone fold.
    gs = fig.add_gridspec(2, 1, height_ratios=[4.4, 1.0], hspace=0.05,
                          left=0.045, right=0.965, top=0.895,
                          bottom=0.075)
    ax = fig.add_subplot(gs[0])
    axv = fig.add_subplot(gs[1], sharex=ax)
    for a in (ax, axv):
        a.set_facecolor(theme["bg"])
        a.tick_params(colors=theme["text"], labelsize=9)
        for spine in a.spines.values():
            spine.set_color(theme["grid"])
        a.grid(True, color=theme["grid"], linewidth=0.5, alpha=0.7)
    ax.yaxis.tick_right()
    ax.yaxis.set_label_position("right")
    axv.yaxis.tick_right()
    axv.yaxis.set_label_position("right")
    _mpl().setp(ax.get_xticklabels(), visible=False)
    fig.text(0.045, 0.978, _mpl_safe(header), fontsize=15.0,
             fontweight="bold",
             color=theme["text"], ha="left", va="top")
    fig.text(0.045, 0.948, _mpl_safe(title), fontsize=13.0,
             color=theme["text"], ha="left", va="top")
    return fig, ax, axv, theme


def _role_scaffold_sub(title: str, header: str):
    """Scaffold with ONE sub-pane under the price axis (SPEC
    §8.4): used when a declared study lives on the sub pane."""
    theme = dict(_THEMES["classic"])  # copy, as _role_scaffold
    fig = _mpl().figure(figsize=_ROLE_FIGSIZE, dpi=_DPI)
    fig.patch.set_facecolor(theme["bg"])
    # Same portrait canvas and compact header as _role_scaffold.
    gs = fig.add_gridspec(3, 1, height_ratios=[3.6, 0.85, 0.75],
                          hspace=0.05, left=0.045, right=0.965,
                          top=0.895, bottom=0.075)
    ax = fig.add_subplot(gs[0])
    axsub = fig.add_subplot(gs[1], sharex=ax)
    axv = fig.add_subplot(gs[2], sharex=ax)
    for a in (ax, axsub, axv):
        a.set_facecolor(theme["bg"])
        a.tick_params(colors=theme["text"], labelsize=9)
        for spine in a.spines.values():
            spine.set_color(theme["grid"])
        a.grid(True, color=theme["grid"], linewidth=0.5, alpha=0.7)
    ax.yaxis.tick_right()
    ax.yaxis.set_label_position("right")
    axsub.yaxis.tick_right()
    axv.yaxis.tick_right()
    axv.yaxis.set_label_position("right")
    _mpl().setp(ax.get_xticklabels(), visible=False)
    _mpl().setp(axsub.get_xticklabels(), visible=False)
    fig.text(0.045, 0.978, _mpl_safe(header), fontsize=15.0,
             fontweight="bold",
             color=theme["text"], ha="left", va="top")
    fig.text(0.045, 0.948, _mpl_safe(title), fontsize=13.0,
             color=theme["text"], ha="left", va="top")
    return fig, ax, axsub, axv, theme


def _draw_studies_mpl(ax, *, panel_frame, view, studies,
                      study_frames, specs, legend, theme) -> list:
    """Declared price-pane studies on their OWN clocks (§8.4).

    Series studies are computed on the study's clock frame and
    as-of aligned onto the panel view; level studies draw their
    own frame's levels.  A study whose frame is missing is named
    in the legend as unavailable — never drawn from the wrong
    frame, never silently dropped.  Returns the sub-pane specs
    for the caller to draw on the sub axis."""
    from .studies import asof_align, study_levels, study_series
    sub_specs: list = []
    xs = np.arange(len(view), dtype=float)
    colors = {"bollinger": "#2962ff", "atr_band": "#00838f",
              "vwap": "#8e24aa"}
    for spec in _seq(studies, 64):
        # one read per field: a flipping kind computed one
        # study and legend-labelled another (chart8a)
        kind = _text(getattr(spec, "kind", None), 64)
        if kind in ("ema_pair", "qm"):
            continue  # dedicated paths in the role renderers
        src_tf = _text(getattr(spec, "clock_tf", ""), 32).upper()
        src_tf = src_tf if src_tf in _TIMEFRAMES else ""
        label = _text(getattr(spec, "label", ""), 128) or kind
        pane = getattr(spec, "pane", "")
        params = getattr(spec, "params", None)
        src = None
        if type(study_frames) is dict and src_tf:
            src = study_frames.get(src_tf)
        if src is None and not src_tf:
            src = panel_frame
        if not _frame_usable(src):
            legend.append(f"{label} · {src_tf} — frame "
                          f"unavailable, study not drawn")
            continue
        if pane == "sub":
            sub_specs.append((spec, src))
            continue
        if kind == "volume_profile":
            levels = study_levels(src, "volume_profile")
            if not levels:
                legend.append(f"{label} · {src_tf} — no "
                              f"value area yet")
                continue
            for name, price in levels.items():
                price = _price(price)
                if price is None:
                    continue
                name = _text(name, 32)
                ax.axhline(price, color="#7e57c2",
                           linewidth=1.6 if name == "POC" else 1.0,
                           linestyle="-" if name == "POC"
                           else (0, (4, 3)), alpha=0.85, zorder=3)
                specs.append(label_spec(
                    price, f" {name} {_fmt(price)} ", "#7e57c2",
                    size=8.0))
            if "POC" in levels:
                legend.append(f"{label} · {src_tf} · POC "
                              f"{_fmt(_price(levels.get('POC')))}")
            else:
                legend.append(f"{label} · {src_tf}")
            continue
        comps = study_series(src, kind, params)
        if not comps:
            legend.append(f"{label} · {src_tf} — not "
                          f"computable on this frame")
            continue
        color = colors.get(kind, "#5a6472")
        last_seen = None
        for comp_values in comps.values():
            aligned = asof_align(src.index, comp_values,
                                 view.index)
            ax.plot(xs, aligned, color=color, linewidth=1.0,
                    alpha=0.85, zorder=3)
            finite = aligned[np.isfinite(aligned)]
            if len(finite):
                last_seen = float(finite[-1])
        if last_seen is not None:
            legend.append(f"{label} · {src_tf} · "
                          f"{_fmt(last_seen)}")
    return sub_specs


def _draw_sub_studies_mpl(axsub, *, view, sub_specs, theme) -> None:
    """Sub-pane studies (AO): bars colored by direction of
    travel, zero line through — the same read the HTML pane
    renders (§8.4 parity)."""
    from .studies import asof_align, study_series
    xs = np.arange(len(view), dtype=float)
    for spec, src in _seq(sub_specs, 16):
        _kind = _text(getattr(spec, "kind", ""), 64)
        comps = study_series(src, _kind,
                             getattr(spec, "params", None))
        if not comps or _kind not in comps:
            continue
        values = asof_align(src.index, comps[_kind],
                            view.index)
        colors = []
        prev = None
        for v in values:
            if not np.isfinite(v):
                colors.append("#9aa3b2")
            else:
                colors.append(theme["up"] if prev is None
                              or v >= prev else theme["down"])
                prev = v
        axsub.bar(xs, np.nan_to_num(values), width=0.64,
                  color=colors, alpha=0.8)
        axsub.axhline(0.0, color=theme["text"], linewidth=0.7,
                      alpha=0.6)
        axsub.set_ylabel(_text(_kind, 32).upper(), fontsize=8.5,
                         color=theme["text"])


def _role_volume(axv, view, xs, theme) -> bool:
    """Volume pane from the frame's own volume column.

    False (and an empty pane) when the frame carries no usable
    volume — inf/string/duplicate volume is not volume."""
    vol = _volume_array(view)
    if vol is None:
        return False
    arrs = _ohlc(view)
    if arrs is None:
        return False
    o, _h, _l, c = arrs
    vcol = [theme["up"] if cc >= oo else theme["down"]
            for oo, cc in zip(o, c)]
    vol = np.where(np.isfinite(c), vol, np.nan)
    if not np.isfinite(vol).any():
        return False
    axv.bar(xs, np.nan_to_num(vol), width=0.64, color=vcol,
            alpha=0.75)
    axv.set_ylabel("Vol", fontsize=8.5, color=theme["text"])
    axv.set_ylim(0, float(np.nanmax(vol)) * 1.15)
    return True


def _role_time_axis(axv, view) -> None:
    n = len(view)
    if n == 0:
        axv.set_xticks([])
        return
    ticks = np.linspace(0, n - 1, 5).astype(int)
    ts = view.index
    axv.set_xticks(ticks)
    axv.set_xticklabels(
        [_mpl_safe(_ts_text(ts[i], "%m-%d %H:%M") or _text(str(ts[i]) if type(ts[i]) in (int, float) else "", 32), 32) for i in ticks], fontsize=9)


def _role_finish(fig, ax, x_hi, specs) -> bytes:
    fig.canvas.draw()
    _mt5_edge_labels(ax, x_hi, specs)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=_DPI,
                facecolor=fig.get_facecolor(),
                metadata={"Software": "GoldenSwing charts"})
    _mpl().close(fig)
    return buf.getvalue()


def _role_unavailable(title: str, header: str, tf: str) -> bytes:
    """A role whose frame is missing: labeled, never invented."""
    fig, ax, axv, theme = _role_scaffold(title, header)
    axv.set_visible(False)
    ax.set_xlim(0, 10)
    ax.set_ylim(0, 1)
    ax.text(5, 0.5, _mpl_safe(
            f"{_text(tf, 32)} frame unavailable — panel not "
            "charted (no bars invented)"),
            ha="center", va="center",
            fontsize=11, color=theme["text"], alpha=0.8)
    ax.set_xticks([])
    ax.set_yticks([])
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=_DPI,
                facecolor=theme["bg"],
                metadata={"Software": "GoldenSwing charts"})
    _mpl().close(fig)
    return buf.getvalue()


def build_context_study(h1, *, entry: float, verdict,
                        nearby_zones) -> object | None:
    """ContextStudy for role B, from the CONTEXT frame's own state.

    Featurizes the frame it is handed — since Pass 10 that is the
    resolved context clock's frame (§8.2: the roster's context is
    the H4 state, not an H1 slice) — and converts the last state
    through signal_model, relevance caps and all.  None when the
    featurizer cannot read the frame: the role then renders
    candles + trade references only, and says the structure read
    is unavailable in its header."""
    try:
        from ..features.engine import read_and_featurize
        states = read_and_featurize(h1, None)
        if not states:
            return None
        st = states[-1]
    except Exception:
        return None
    v = verdict if type(verdict) is dict else {}
    if _dissent12(v, ("trigger", "bias_d1", "bias_h4", "zone",
                      "entry_clock", "formation_ts",
                      "first_touch_ts"), budget=4096) \
            or _dissent12(v.get("trigger")):
        v = {}
    htf = []
    seen_n = set()
    for z in _seq(nearby_zones, 200):
        if type(z) is not dict:
            continue
        lvl = _price(z.get("level"))
        if lvl is None or lvl in seen_n:
            continue
        seen_n.add(lvl)
        htf.append((lvl, _text(z.get("tf", ""), 32),
                    _text(z.get("tier", ""), 32)))
        if len(htf) >= 4:
            break
    return context_study_from_state(
        st, entry=_price(entry), trigger=_text(v.get("trigger"), 256),
        bias_d1=_direction(v.get("bias_d1", 0)),
        bias_h4=_direction(v.get("bias_h4", 0)), htf_levels=htf)


def _trend_geometry_levels(ctx: dict) -> dict:
    """The trend family's geometry as chart levels, from
    the signal's live_context (Slice S4, audit §3(j)/
    §4(j)).  Pullback: impulse origin/extreme, defended
    swing, turn swing.  Acceleration: impulse origin,
    broken swing.  {} when the signal carries no trend
    geometry — the study is then uncomputable, never
    invented."""
    if type(ctx) is not dict:
        return {}
    levels: dict[str, float] = {}

    def _put(name, value):
        price = _price(value)
        if price is not None:
            levels[name] = price

    def _sub(key):
        v = ctx.get(key)
        return v if type(v) is dict else {}

    if ctx.get("hypothesis") == "impulse_pullback":
        imp, pb, turn = _sub("impulse"), _sub("pullback"), _sub("turn")
        _put("Impulse origin", imp.get("origin_price"))
        _put("Impulse extreme", imp.get("extreme_price"))
        _put("Defended swing", pb.get("extreme_price"))
        _put("Turn swing", turn.get("swing_price"))
    elif ctx.get("hypothesis") == "momentum_acceleration":
        acc = _sub("acceleration")
        _put("Impulse origin", acc.get("origin_price"))
        _put("Broken swing", acc.get("broken_swing"))
    return levels


def build_entry_study(*, sig, verdict, qm_pattern=None,
                      playbook: str = "", declared_studies=(),
                      clocks=None):
    """EntryStudy for role C, from the signal's recorded evidence.

    Overlays are declared from evidence, never from habit: the
    QM geometry when the caller passes this signal's confirmed
    pattern; the EMA pair when the recorded factors name it.
    Formation / touch timestamps pass through only when the
    verdict actually carries them.

    Pass 10 (§8.4): the playbook/family's DECLARED studies (the
    registry's ``chart_studies``) compose with the evidence
    overlays into the EntryStudy's StudySpec set, each stamped
    with the clock it draws on via the resolved ChartClocks.
    An undeclared declared-name raises — a study that cannot
    resolve is a loud chart failure, never a silent skip.  With
    nothing declared this stays the default resolver, exactly
    as before."""
    from .signal_model import (EntryStudy, resolve_study_specs,
                               study_spec)
    v = verdict if type(verdict) is dict else {}
    _v_dissent = _dissent12(
        v, ("trigger", "bias_d1", "bias_h4", "zone",
            "entry_clock", "formation_ts", "first_touch_ts"),
        budget=4096) or _dissent12(v.get("trigger"))
    if _v_dissent:
        v = {}
        qm_pattern = None
    zone = v.get("zone") if type(v.get("zone")) is dict else {}
    raw_zone = getattr(sig, "entry_zone", None)
    zlo = zhi = None
    if type(raw_zone) in (list, tuple) and len(raw_zone) >= 2:
        a, b = _price(raw_zone[0]), _price(raw_zone[1])
        if a is not None and b is not None and a < b:
            zlo, zhi = a, b
    overlays: list[str] = []
    if type(qm_pattern) is dict and qm_pattern:
        overlays.append("qm")
    raw_factors = getattr(sig, "factors", None)
    factors = [_text(f, 256) for f in
               (raw_factors[:100]
                if type(raw_factors) in (list, tuple) else ())
               if isinstance(f, str)]
    if _v_dissent:
        factors = []
    evidence = " ".join(factors + [_text(v.get("trigger"), 256)])
    if "EMA" in evidence and "ema_pair" not in overlays:
        overlays.append("ema_pair")
    studies: list = []
    if type(declared_studies) in (list, tuple) \
            and declared_studies:
        if clocks is not None:
            studies.extend(resolve_study_specs(
                declared_studies, clocks))
        else:
            studies.extend(study_spec(n)
                           for n in declared_studies[:64])
    seen = {s.kind for s in studies}
    for kind in overlays:
        if kind in seen:
            continue
        seen.add(kind)
        spec = study_spec(kind)
        if clocks is not None:
            spec = resolve_study_specs([spec], clocks)[0]
        studies.append(spec)
    # Slice S4 (audit §3(j)/§4(j)): the trend_geometry
    # study draws the family's own geometry from the
    # signal's live_context — the impulse origin/extreme,
    # defended swing and turn swing (pullback) / the
    # broken swing and origin (acceleration) — as flat
    # levels on the formation clock.  The levels ride
    # the spec's params; the study reads them from there
    # (charts/studies.py:study_series).  No geometry in
    # the signal means no levels — the study is then
    # uncomputable and the renderers say so, never a
    # level from the wrong signal.
    if any(s.kind == "trend_geometry" for s in studies):
        levels = _trend_geometry_levels(
            getattr(sig, "live_context", None))
        if levels:
            from dataclasses import replace as _replace_spec
            studies = [
                _replace_spec(
                    s, params={**(s.params or {}),
                               "levels": levels})
                if s.kind == "trend_geometry" else s
                for s in studies]
    reasons: list[str] = []
    if _text(v.get("trigger"), 256):
        reasons.append(f"trigger: {_text(v['trigger'], 256)}")
    reasons.extend(factors[:3])

    def _num(x):
        v_ = _fin(x)
        return v_ if v_ is not None \
            and 0 <= v_ <= 4102444800 else None

    return EntryStudy(
        entry_zone=(zlo, zhi) if zlo is not None else None,
        zone_kind=_text(zone.get("kind", ""), 64),
        formation_ts=_num(v.get("formation_ts",
                                zone.get("formation_ts"))),
        first_touch_ts=_num(v.get("first_touch_ts",
                                  zone.get("first_touch_ts"))),
        trigger_label=_text(v.get("trigger"), 256),
        overlays=tuple(overlays),
        qm_pattern=qm_pattern,
        reason_lines=tuple(reasons),
        studies=tuple(studies))


def _hdr(instrument: str, playbook: str, score_line: str) -> str:
    return " · ".join(
        x for x in (_instrument(instrument, default=""),
                    _text(playbook, 128),
                    _text(score_line, 128)) if x)


def _zone_pair(zone):
    """(low, high) from a recorded entry zone, else None:
    string/NaN/inverted bounds are not a band to draw."""
    if type(zone) not in (list, tuple) or len(zone) < 2:
        return None
    a, b = _price(zone[0]), _price(zone[1])
    if a is None or b is None or a >= b:
        return None
    return (a, b)


def _epoch(x):
    v = _fin(x)
    return v if v is not None and 0 <= v <= 4102444800 else None


def _clean_volume(x, _fin16=_fin):
    """Lot label volume (sizing14c): the funnel record
    cap is 1000 lots — 500k lots drawn on a chart label
    is inflated sizing, and a Decimal/Fraction hair past
    the cap must not round onto it in float64.
    Sizing16c: a numpy-scalar subclass __float__ callback
    returned 0.01 for a stored 5000 and rebound _fin so
    every later volume minted clean — exact numpy scalar
    types only, like Decimal/Fraction subclasses."""
    if isinstance(x, np.generic) \
            and type(x) not in (
                np.float16, np.float32, np.float64,
                np.longdouble, np.int8, np.int16,
                np.int32, np.int64, np.uint8, np.uint16,
                np.uint32, np.uint64):
        return None
    v = (_fin16 or _fin)(x)
    if v is None or not 0 < v <= 1000:
        return None
    if type(x) in (Decimal, Fraction) \
            and not 0 < x <= 1000:
        return None
    if type(x).__name__ == "longdouble" \
            and not 0 < x <= 1000:
        return None
    return v


def _clean_lc(lc):
    """A sanitized copy of a lifecycle study.

    The canonical LifecycleStudy sanitizes on construction, but
    a duck-typed / mutated lifecycle carried raw strings, inf
    levels, generators and dicts straight into float()/plot()
    calls — crashing the chart or drawing a level nobody
    recorded. The caller's object is never mutated."""
    from types import SimpleNamespace as _NS

    def _events(raw, price_key="level"):
        out = []
        seen = set()
        for ev in _seq(raw, 1000):
            ts = _epoch(getattr(ev, "ts", None))
            level = _price(getattr(ev, price_key, None))
            if ts is None or level is None:
                continue
            vol = _clean_volume(getattr(ev, "volume", None))
            reason = _text(getattr(ev, "reason", ""), 128)
            key = (ts, level, vol, reason)
            if key in seen:
                continue  # the same event twice is one event
            seen.add(key)
            out.append(_NS(
                ts=ts, level=level, price=level,
                volume=vol, reason=reason))
        return tuple(sorted(out, key=lambda e: e.ts))

    _lc_known = ("direction", "entry_ref", "structural_stop",
                 "targets", "entry_zone", "state", "ticket",
                 "volume", "fill_price", "fill_ts",
                 "initial_broker_stop", "current_broker_stop",
                 "stop_events", "partials", "exit_price",
                 "exit_ts", "exit_reason", "broker_stop")
    _lc_dissent = _dissent12(lc, _lc_known, budget=4096) \
        or _dissent12(getattr(lc, "exit_reason", ""))
    zone = _zone_pair(getattr(lc, "entry_zone", None))
    # One read: a flipping state property passed the whitelist
    # on its first story and printed its second (chart8a).
    claimed_state = _text(getattr(lc, "state", ""), 32)
    state = claimed_state if claimed_state in (
        "planned", "open", "closed") else "planned"
    fill_price = _price(getattr(lc, "fill_price", None))
    fill_ts = _epoch(getattr(lc, "fill_ts", None))
    exit_price = _price(getattr(lc, "exit_price", None))
    exit_ts = _epoch(getattr(lc, "exit_ts", None))
    if exit_ts is not None and fill_ts is not None \
            and exit_ts < fill_ts:
        exit_price = exit_ts = None  # exit before fill: absent
    # Claimed state never beats proven state: an explicit
    # "planned" with a proven fill/exit is open/closed. A
    # junk claimed state keeps the round-6 planned default.
    if claimed_state == "planned" and (
            exit_price is not None or exit_ts is not None):
        state = "closed"
    elif claimed_state == "planned" and (
            fill_price is not None or fill_ts is not None):
        state = "open"
    stop_events = _events(getattr(lc, "stop_events", None))
    partials = _events(getattr(lc, "partials", None), "price")
    if fill_ts is not None:
        stop_events = tuple(
            e for e in stop_events if e.ts >= fill_ts)
        partials = tuple(e for e in partials if e.ts >= fill_ts)
    if exit_ts is not None:
        stop_events = tuple(
            e for e in stop_events if e.ts <= exit_ts)
        partials = tuple(e for e in partials if e.ts <= exit_ts)
    if _lc_dissent:
        # phrase/twin dissent beside the exact fill: the fill
        # claim does not stand (chart12a) -- planned only
        state = "planned"
        fill_price = fill_ts = None
        exit_price = exit_ts = None
        stop_events = ()
        partials = ()
    return _NS(
        direction=_direction(getattr(lc, "direction", None)),
        entry_ref=_price(getattr(lc, "entry_ref", None)),
        structural_stop=_price(
            getattr(lc, "structural_stop", None)),
        targets=tuple(v for v in (
            _price(t) for t in _seq(
                getattr(lc, "targets", None), 1000))
            if v is not None),
        entry_zone=zone,
        state=state,
        ticket=_exact_int(getattr(lc, "ticket", None)),
        volume=_clean_volume(getattr(lc, "volume", None)),
        fill_price=fill_price,
        fill_ts=fill_ts,
        initial_broker_stop=_price(
            getattr(lc, "initial_broker_stop", None)),
        current_broker_stop=_price(
            getattr(lc, "current_broker_stop", None)),
        stop_events=stop_events,
        partials=partials,
        exit_price=exit_price,
        exit_ts=exit_ts,
        exit_reason="" if _lc_dissent else _text(
            getattr(lc, "exit_reason", ""), 128))


@_pin_restore
@_close_new_figs_on_error
def _render_role_trade(frame, lc, *, instrument: str, tf_label: str,
                       playbook: str, score_line: str,
                       fresh: str = "") -> bytes:
    """Role A — the position's truth on its management timeframe."""
    lc = _clean_lc(lc)
    header = _hdr(instrument, playbook, score_line)
    title = f"A · Trade — fill overview · {_text(tf_label, 32)}"
    if _text(fresh, 128):
        title += f" · {_text(fresh, 128)}"
    fig, ax, axv, theme = _role_scaffold(title, header)
    fill_pos = _ts_to_pos(frame.index, lc.fill_ts)
    # Window anchor may fall back to the last bar; the fill
    # MARKER may not — a future fill clamped onto the last bar
    # drew an execution on a bar that never saw it.
    anchor = fill_pos if fill_pos is not None else len(frame) - 1
    start = max(0, anchor - 46)
    view = frame.iloc[start:]
    offset = start
    xs = np.arange(len(view), dtype=float)
    x_lo, x_hi = -0.6, len(view) - 1 + _ROLE_MARGIN + 0.4
    ax.set_xlim(x_lo, x_hi)
    axv.set_xlim(x_lo, x_hi)
    _mt5_candles(ax, view, xs, theme)
    _role_volume(axv, view, xs, theme)
    _role_time_axis(axv, view)

    _zp = _zone_pair(getattr(lc, "entry_zone", None))
    if _zp is not None:
        zlo, zhi = _zp
        ax.axhspan(zlo, zhi, color="#f7b924", alpha=0.20, zorder=1)
        ax.text(x_lo + 0.4, zhi, f" ENTRY ZONE {_fmt(zlo)}–{_fmt(zhi)}",
                va="bottom", fontsize=8.5, color="#8a6d00",
                fontweight="bold", zorder=5,
                bbox=dict(boxstyle="round,pad=0.2", facecolor="#ffffff",
                          edgecolor="none", alpha=0.75))

    specs = trade_label_specs(lc, fmt=_fmt)
    # An event no bar contains (future / pre-frame) is not a
    # level this panel may label: the marker was already
    # gated, the FILL/EXIT lines and ledger were not (chart8a).
    exit_pos = _ts_to_pos(frame.index, lc.exit_ts)
    specs = [s for s in specs
             if not s["text"].startswith(" PARTIAL")
             and not (s["text"].startswith(" FILL")
                      and fill_pos is None)
             and not (s["text"].startswith(" EXIT")
                      and exit_pos is None)]
    fill_x = (fill_pos - offset) if lc.fill_price is not None \
        and fill_pos is not None else None
    first_ev_x = None
    if lc.stop_events:
        fx = _ts_to_pos(frame.index, lc.stop_events[0].ts)
        first_ev_x = (fx - offset) if fx is not None else None
    for s in specs:
        text = s["text"]
        v = s["value"]
        if text.startswith(" PARTIAL"):
            continue  # marker only — a partial is an event, not a level
        if text.startswith(" FILL"):
            ax.axhline(v, color="#7e57c2", linewidth=1.5,
                       linestyle=(0, (8, 3)), zorder=3)
        elif text.startswith(" BROKER SL") and "(initial)" in text \
                and first_ev_x is not None:
            # The initial stop governed only until the first
            # confirmed modification — draw it for that span
            # only, then the step path takes over.
            ax.plot([x_lo, first_ev_x], [v, v], color="#e65100",
                    linewidth=1.5, linestyle=(0, (6, 3)), zorder=3)
        elif text.startswith(" BROKER SL"):
            # (initial) dashed, (now) solid — the two broker stops
            # must be distinguishable at a glance, not just by label.
            ax.axhline(v, color=s["color"], linewidth=1.8,
                       linestyle=(0, (6, 3)) if "(initial)" in text
                       else "-", zorder=4)
        elif text.startswith(" T"):
            ax.axhline(v, color="#2e7d32", linewidth=1.1,
                       linestyle=(0, (6, 3)), zorder=2)
        elif text.startswith(" EXIT"):
            ax.axhline(v, color="#37474f", linewidth=1.4, zorder=3)
        else:
            ax.axhline(v, color=s["color"], linewidth=1.8, zorder=4)

    # The broker stop's step path through every confirmed move.
    if lc.initial_broker_stop is not None and lc.stop_events:
        px = [float(fill_x) if fill_x is not None else 0.0]
        py = [float(lc.initial_broker_stop)]
        for ev in lc.stop_events:
            ex = _ts_to_pos(frame.index, ev.ts)
            if ex is None or ex < offset:
                continue
            px.append(float(ex - offset))
            py.append(float(ev.level))
        if len(px) > 1:
            px.append(float(len(view) - 1))
            py.append(py[-1])
            ax.step(px, py, where="post", color="#ff7043",
                    linewidth=2.0, zorder=5)
            ax.plot(px[1:-1], py[1:-1], marker="o", markersize=5,
                    color="#ff7043", markeredgecolor=theme["text"],
                    zorder=6)

    if lc.fill_price is not None and fill_x is not None:
        ax.plot([fill_x], [lc.fill_price], marker="D", markersize=8,
                color="#7e57c2", markeredgecolor=theme["text"],
                zorder=7)
    for p in lc.partials:
        px_ = _ts_to_pos(frame.index, p.ts) if p.ts else None
        if px_ is None or px_ < offset:
            continue
        ax.plot([px_ - offset], [p.price],
                marker="v" if lc.direction == 1 else "^",
                markersize=9, color="#7e57c2",
                markeredgecolor=theme["text"], zorder=7)
    if lc.exit_price is not None:
        ex = _ts_to_pos(frame.index, lc.exit_ts)
        if ex is not None and ex >= offset:
            ax.plot([ex - offset], [lc.exit_price], marker="X",
                    markersize=11, color="#37474f",
                    markeredgecolor="#ffffff", zorder=7)

    # Ledger box: state, ticket, and every lifecycle event with
    # its time — the chart's audit trail, in the chart.
    arrow = "▲ LONG" if lc.direction == 1 else \
        "▼ SHORT" if lc.direction == -1 else "FLAT"
    lines = [(f"{arrow} {_instrument(instrument, default='')} · "
              f"{_text(playbook, 128)} · "
              f"{_text(score_line, 128)}")]
    if lc.state == "planned":
        lines.append("plan — no fill yet · broker SL pending "
                     "at placement")
    else:
        _ticket = lc.ticket if lc.ticket is not None \
            and 0 <= lc.ticket < 10 ** 15 else "unknown"
        state_line = (f"ticket {_ticket} · "
                      f"{_text(lc.state, 32).upper() or 'UNKNOWN'}")
        _vol = _fin(getattr(lc, "volume", None))
        if _vol is not None and 0 < _vol <= 1000:
            state_line += f" · {_vol:g} lots"
        lines.append(state_line)
    if lc.fill_price is not None and lc.fill_ts \
            and fill_pos is not None:
        lines.append(f"{_hhmm(lc.fill_ts)} fill @ "
                     f"{_fmt(lc.fill_price)}")
    for ev in list(lc.stop_events)[:64]:
        if _ts_to_pos(frame.index, getattr(ev, "ts", None)) \
                is None:
            continue
        _reason = _text(getattr(ev, "reason", ""), 128)
        lines.append(f"{_hhmm(getattr(ev, 'ts', None))} SL → "
                     f"{_fmt(getattr(ev, 'level', None))}"
                     + (f" ({_reason})" if _reason else ""))
    for p in list(lc.partials)[:64]:
        if _ts_to_pos(frame.index, getattr(p, "ts", None)) \
                is None:
            continue
        _pv = _fin(getattr(p, "volume", None))
        lines.append(
            f"{_hhmm(p.ts) if getattr(p, 'ts', None) else '--:--'} "
            f"partial {_pv:g} @ {_fmt(getattr(p, 'price', None))}"
            if _pv is not None and 0 < _pv <= 1000 else
            f"{_hhmm(p.ts) if getattr(p, 'ts', None) else '--:--'} "
            f"partial @ {_fmt(getattr(p, 'price', None))}")
    if lc.exit_price is not None and exit_pos is not None:
        lines.append(f"{_hhmm(lc.exit_ts) if lc.exit_ts else '--:--'} "
                     f"exit {_fmt(lc.exit_price)}"
                     + (f" — {_text(lc.exit_reason, 128)}"
                        if _text(getattr(lc, "exit_reason", ""), 128)
                        else ""))
    _shown, _total = chart_targets(lc.targets, entry=lc.entry_ref,
                                   direction=lc.direction)
    if _total > len(_shown):
        lines.append(f"targets: {_total} planned legs — first "
                     f"{len(_shown) - 1} + ladder top charted")
    ax.text(0.008, 0.985,
            "\n".join(_mpl_safe(x) for x in lines),
            transform=ax.transAxes,
            va="top", ha="left", fontsize=8.6, family="monospace",
            color=theme["text"], zorder=8,
            bbox=dict(boxstyle="round,pad=0.45", facecolor=theme["bg"],
                      edgecolor=theme["text"], alpha=0.9))

    bounds = _sound_bounds(view)
    lo_v, hi_v = bounds if bounds is not None else (0.0, 1.0)
    cand = [v for v in (lc.entry_ref, lc.structural_stop)
            if v is not None]
    cand += [t for _r, t in _shown]
    for v in (lc.fill_price, lc.initial_broker_stop,
              lc.current_broker_stop, lc.exit_price):
        if v is not None:
            cand.append(v)
    cand += [p.price for p in lc.partials]
    if _zp is not None:
        cand += list(_zp)
    lo_v, hi_v = admit_level_bounds(lo_v, hi_v, cand, mult=1.6)
    pad = 0.07 * max(hi_v - lo_v, 1e-9)
    ax.set_ylim(lo_v - pad, hi_v + pad)
    return _role_finish(fig, ax, x_hi, specs)


def _attained(frame, price, upto=None) -> bool:
    """Price printed as a high or low in the frame (up to bar
    ``upto`` when given): a level the bars never printed is not
    structure this panel may draw."""
    price = _price(price)
    if price is None or not isinstance(frame, pd.DataFrame):
        return False
    arrs = _ohlc(frame)
    if arrs is None:
        return False
    hi, lo = arrs[1], arrs[2]
    if upto is not None:
        hi, lo = hi[:upto + 1], lo[:upto + 1]
    tol = max(1e-9, abs(price) * 1e-12)
    return bool(np.any(np.isfinite(hi) & (np.abs(hi - price) <= tol))
                or np.any(np.isfinite(lo)
                          & (np.abs(lo - price) <= tol)))


@_pin_restore
@_close_new_figs_on_error
def _render_role_context(h1, ctx, lc, *, instrument: str,
                         playbook: str, score_line: str,
                         window: int = 120, tf_label: str = "H1",
                         study_frames=None,
                         fresh: str = "", workspace=None) -> bytes:
    """Role B — context: the structure behind the trade, on the
    resolved context clock (SPEC §8.1/§8.2)."""
    header = _hdr(instrument, playbook, score_line)
    title = f"B · {_text(tf_label, 32)} — context"
    ctx_trigger = _text(getattr(ctx, "trigger", ""), 128) \
        if ctx is not None else ""
    if ctx is not None:
        title += (f" · D1 {_direction(getattr(ctx, 'bias_d1', 0)):+d} "
                  f"/ H4 {_direction(getattr(ctx, 'bias_h4', 0)):+d}"
                  + (f" / {ctx_trigger}" if ctx_trigger else ""))
    else:
        title += " · structure read unavailable"
    if _text(fresh, 128):
        title += f" · {_text(fresh, 128)}"
    window = _window(window, 120)
    lc = _clean_lc(lc)
    studies = tuple(_seq(getattr(ctx, "studies", None), 64)) \
        if ctx is not None else ()
    if any(getattr(s, "pane", "") == "sub" for s in studies):
        fig, ax, axsub, axv, theme = _role_scaffold_sub(
            title, header)
    else:
        fig, ax, axv, theme = _role_scaffold(title, header)
        axsub = None
    view = h1.iloc[-window:]
    offset = len(h1) - len(view)
    xs = np.arange(len(view), dtype=float)
    x_lo, x_hi = -0.6, len(view) - 1 + _ROLE_MARGIN + 0.4
    ax.set_xlim(x_lo, x_hi)
    axv.set_xlim(x_lo, x_hi)
    _mt5_candles(ax, view, xs, theme)
    _role_volume(axv, view, xs, theme)
    _role_time_axis(axv, view)
    specs: list[dict] = []
    _arrs = _ohlc(view)

    if ctx is not None:
        _seen_zones = set()
        for z in _seq(getattr(ctx, "zones", None), 200):
            top = _price(getattr(z, "top", None))
            bottom = _price(getattr(z, "bottom", None))
            created = _exact_int(getattr(z, "created_bar", None))
            kind = _text(getattr(z, "kind", ""), 32)
            zdirection = _direction(getattr(z, "direction", None))
            if top is None or bottom is None or top <= bottom \
                    or created is None \
                    or not 0 <= created < len(h1) \
                    or kind not in ("FVG", "OB") \
                    or zdirection == 0 \
                    or (top, bottom, created, kind) in _seen_zones:
                continue  # future/corrupt zone: lookahead, absent
            _seen_zones.add((top, bottom, created, kind))
            age = len(h1) - 1 - created  # derived, never claimed
            col = theme["up"] if zdirection == 1 else theme["down"]
            x0 = max(created - offset, 0) - 0.5
            ax.add_patch(_rect(
                (x0, bottom), x_hi - x0, top - bottom,
                facecolor=col,
                alpha=0.10 if kind == "FVG" else 0.06,
                edgecolor=col, linewidth=0.7, zorder=1))
            specs.append(label_spec(
                0.5 * (top + bottom),
                f" {kind} · {_text(tf_label, 32)} · {age}b ", col,
                size=8.0))
        _last_close = None
        if _arrs is not None and np.isfinite(_arrs[3]).any():
            _last_close = float(_arrs[3][np.isfinite(_arrs[3])][-1])
        _seen_pools = set()
        for item in _seq(getattr(ctx, "pools", None), 200):
            try:
                price, side, strength = item
            except (TypeError, ValueError):
                continue
            price = _price(price)
            side = _text(side, 32)
            strength = _exact_int(strength)
            if price is None or side not in ("above", "below") \
                    or strength is None \
                    or not 0 <= strength < 10 ** 6 \
                    or _last_close is None \
                    or (side == "above" and price <= _last_close) \
                    or (side == "below" and price >= _last_close) \
                    or (price, side) in _seen_pools:
                continue
            _seen_pools.add((price, side))
            col = "#e08a00" if side == "above" else "#00838f"
            ax.axhline(price, color=col, linewidth=1.0,
                       linestyle=(0, (6, 3)), alpha=0.85, zorder=2)
            specs.append(label_spec(
                price,
                f" {'BSL' if side == 'above' else 'SSL'} "
                f"{_fmt(price)} x{strength}", col, size=8.5))
        _seen_htf = set()
        for item in _seq(getattr(ctx, "htf_levels", None), 200):
            try:
                price, tf, tier = item
            except (TypeError, ValueError):
                continue
            price = _price(price)
            if price is None:
                continue
            tf, tier = _text(tf, 32), _text(tier, 32)
            if (price, tf, tier) in _seen_htf:
                continue
            _seen_htf.add((price, tf, tier))
            ax.axhline(price, color="#7e57c2",
                       linewidth=1.0 if tier == "MAJOR" else 0.7,
                       linestyle="-" if tier == "MAJOR" else (0, (6, 3)),
                       alpha=0.8, zorder=2)
            specs.append(label_spec(
                price, f" {tf} {tier} {_fmt(price)} ", "#7e57c2",
                size=8.0))
        _seen_swings = set()
        for item in _seq(getattr(ctx, "swings", None), 500):
            try:
                bar, price, lab = item
            except (TypeError, ValueError):
                continue
            price = _price(price)
            bar = _exact_int(bar)
            lab = _text(lab, 8)
            if price is None or bar is None \
                    or lab not in ("H", "L", "HH", "LH", "HL", "LL",
                                   "EH", "EL") \
                    or (bar, lab) in _seen_swings:
                continue
            x = bar - offset
            if not (0 <= x < len(view)):
                continue
            _printed = None
            if _arrs is not None:
                _printed = _arrs[1][x] if lab in (
                    "H", "HH", "LH", "EH") else _arrs[2][x]
            if _printed is None or not np.isfinite(_printed) \
                    or abs(price - _printed) > max(
                        1e-9, abs(_printed) * 1e-12):
                continue  # swing where price never printed
            _seen_swings.add((bar, lab))
            above = lab in ("H", "HH", "LH", "EH")
            ax.plot([x], [price], marker="v" if above else "^",
                    markersize=5, color=theme["text"], alpha=0.75,
                    zorder=5)
            ax.annotate(lab, (x, price),
                        xytext=(0, 7 if above else -13),
                        textcoords="offset points", ha="center",
                        fontsize=7.5, color=theme["text"], alpha=0.85,
                        zorder=5)
        ev = getattr(ctx, "structure_event", None)
        if type(ev) is dict:
            bar = _exact_int(ev.get("bar"))
            level = _price(ev.get("level"))
            kind = _text(ev.get("kind"), 32).lower()
            direction = _direction(ev.get("direction"))
            if level is not None and direction != 0 \
                    and kind in ("break", "failed_break", "sweep",
                                 "bos", "choch") \
                    and bar is not None \
                    and _attained(h1, level, upto=bar):
                x = bar - offset
                if 0 <= x < len(view):
                    ax.axvline(x, color="#37474f", linewidth=0.9,
                               linestyle=(0, (4, 3)), alpha=0.65,
                               zorder=2)
                    ax.plot([x, x_hi], [level, level],
                            color="#37474f", linewidth=0.8,
                            linestyle=(0, (4, 3)), alpha=0.7,
                            zorder=2)
                    ax.text(x, 0.985, _mpl_safe(
                        f" {kind} "
                        f"{'↑' if direction > 0 else '↓'} "),
                        transform=ax.get_xaxis_transform(),
                        ha="center", va="top", fontsize=8,
                        color="#ffffff", fontweight="bold",
                        bbox=dict(boxstyle="round,pad=0.2",
                                  facecolor="#37474f",
                                  edgecolor="none", alpha=0.9),
                        zorder=6)
                    specs.append(label_spec(
                        level, f" {kind} {_fmt(level)} ",
                        "#37474f", size=8.0))
        _trigger = ctx_trigger
        if _trigger:
            last = len(view) - 1
            ax.axvspan(last - 0.5, last + 0.5, color="#7e57c2",
                       alpha=0.10, zorder=1)
            ax.text(last, 0.985, _mpl_safe(f" TRIGGER {_trigger} "),
                    transform=ax.get_xaxis_transform(), ha="center",
                    va="top", fontsize=8.5, color="#ffffff",
                    fontweight="bold",
                    bbox=dict(boxstyle="round,pad=0.25",
                              facecolor="#7e57c2", edgecolor="none",
                              alpha=0.95), zorder=6)

    # Workspace structure — measured on this panel's frame:
    # named session levels, the prior session's range band, and
    # the expected path to the session target.  Nothing here is
    # drawn from a signal's study layer; the frame is the source.
    if type(workspace) is dict:
        # Workspace overlays are measured on THIS frame: a level
        # the frame never printed is fabricated, however it is
        # labelled, and is absent rather than drawn.
        _lvls = [lvl for lvl in _seq(
            workspace.get("session_levels"), 64)
            if type(lvl) is dict
            and _attained(h1, lvl.get("high"))
            and _attained(h1, lvl.get("low"))]
        specs += _mt5_session_levels(ax, x_hi, _lvls, theme)
        sr = workspace.get("session_range")
        band = sr.get("prior") if type(sr) is dict else None
        if type(band) is dict and not (
                _attained(h1, band.get("top"))
                and _attained(h1, band.get("bottom"))):
            band = None
        specs += _mt5_session_range(ax, len(view), offset, band,
                                    theme)
        path = workspace.get("expected_path")
        if type(path) is dict:
            _tp = _price(path.get("target_price"))
            _pts = _seq(path.get("points"), 200)
            _pts_ok = _tp is not None and _attained(h1, _tp)
            for _pt in _pts:
                if type(_pt) is not dict:
                    _pts_ok = False
                    break
                _bar = _exact_int(_pt.get("bar"))
                _pp = _price(_pt.get("price"))
                if _pp is None:
                    _pts_ok = False
                    break
                if _bar is not None:
                    if not 0 <= _bar < len(h1) or _arrs is None:
                        _pts_ok = False
                        break
                    _x = _bar - offset
                    if 0 <= _x < len(view) and not (
                            _arrs[2][_x] - 1e-9 <= _pp
                            <= _arrs[1][_x] + 1e-9):
                        _pts_ok = False
                        break
            if _pts_ok:
                specs += _mt5_expected_path(
                    ax, len(view), offset, path, theme)

    # Trade references — thin, muted, named as references.
    _ref_entry = _price(getattr(lc, "entry_ref", None))
    _ref_stop = _price(getattr(lc, "structural_stop", None))
    if _ref_entry is not None:
        specs.append(label_spec(_ref_entry,
                                f" ENTRY {_fmt(_ref_entry)} (ref)",
                                "#b8860b", size=8.5))
        ax.axhline(_ref_entry, color="#f7b924", linewidth=1.0,
                   alpha=0.8, zorder=3)
    if _ref_stop is not None:
        specs.append(label_spec(
            _ref_stop,
            f" STOP {_fmt(_ref_stop)} (ref)", "#d32f2f",
            size=8.5))
        ax.axhline(_ref_stop, color="#d32f2f", linewidth=1.0,
                   alpha=0.8, zorder=3)
    shown, _total = chart_targets(lc.targets, entry=lc.entry_ref,
                                  direction=lc.direction)
    for rank, t in shown:
        ax.axhline(t, color="#2e7d32", linewidth=0.9,
                   linestyle=(0, (6, 3)), alpha=0.8, zorder=2)
        specs.append(label_spec(t, f" T{rank} {_fmt(t)} (ref)",
                                "#2e7d32", size=8.5))

    if studies:
        legend: list[str] = []
        sub_specs = _draw_studies_mpl(
            ax, panel_frame=h1, view=view, studies=studies,
            study_frames=study_frames, specs=specs, legend=legend,
            theme=theme)
        if axsub is not None and sub_specs:
            _draw_sub_studies_mpl(axsub, view=view,
                                  sub_specs=sub_specs, theme=theme)
        if legend:
            ax.text(0.008, 0.02,
                    "\n".join(_mpl_safe(x) for x in legend),
                    transform=ax.transAxes, va="bottom", ha="left",
                    fontsize=8.4, family="monospace",
                    color=theme["text"], zorder=8,
                    bbox=dict(boxstyle="round,pad=0.4",
                              facecolor=theme["bg"],
                              edgecolor=theme["text"], alpha=0.88))

    bounds = _sound_bounds(view)
    lo_v, hi_v = bounds if bounds is not None else (0.0, 1.0)
    cand = [v for v in (_ref_entry, _ref_stop)
            if v is not None] + [t for _r, t in shown]
    if ctx is not None:
        for _attr in ("pools", "htf_levels"):
            for _item in _seq(getattr(ctx, _attr, None), 200):
                try:
                    _pv = _price(_item[0])
                except (TypeError, IndexError, KeyError):
                    _pv = None
                if _pv is not None:
                    cand.append(_pv)
        _seen_zones = set()
        for z in _seq(getattr(ctx, "zones", None), 200):
            cand += [v for v in (_price(getattr(z, "top", None)),
                                 _price(getattr(z, "bottom", None)))
                     if v is not None]
    if type(workspace) is dict:
        raw_lvls = workspace.get("session_levels")
        for lvl in raw_lvls[:64] if type(
                raw_lvls) in (list, tuple) else ():
            if type(lvl) is dict:
                cand += [v for v in (_price(lvl.get("high")),
                                     _price(lvl.get("low")))
                         if v is not None]
        sr = workspace.get("session_range")
        band = sr.get("prior") if type(sr) is dict else None
        if type(band) is dict:
            cand += [v for v in (_price(band.get("top")),
                                 _price(band.get("bottom")))
                     if v is not None]
        path = workspace.get("expected_path")
        if type(path) is dict:
            tp = _price(path.get("target_price"))
            if tp is not None:
                cand.append(tp)
    lo_v, hi_v = admit_level_bounds(lo_v, hi_v, cand, mult=1.6)
    pad = 0.07 * max(hi_v - lo_v, 1e-9)
    ax.set_ylim(lo_v - pad, hi_v + pad)
    return _role_finish(fig, ax, x_hi, specs)


def _ema(values: np.ndarray, span: int) -> np.ndarray:
    """EMA identical to the evidence pipeline's (pandas ewm).

    A corrupt (NaN) bar reseeds the recursion on the next sound
    bar instead of poisoning every later value — the same
    absent-bar rule the Heikin-Ashi seam uses."""
    span = _window(span, 9, lo=1, hi=1000)
    arr = np.asarray(values, dtype=float)
    out = np.full(len(arr), np.nan)
    start = None
    for i in range(len(arr) + 1):
        sound = i < len(arr) and np.isfinite(arr[i]) \
            and abs(arr[i]) < 1e15
        if sound and start is None:
            start = i
        if not sound and start is not None:
            out[start:i] = pd.Series(arr[start:i]).ewm(
                span=span, adjust=False).mean().to_numpy(dtype=float)
            start = None
    return out


@_pin_restore
@_close_new_figs_on_error
def _render_role_entry(frame, es, lc, *, instrument: str,
                       tf_label: str, playbook: str,
                       score_line: str, window: int = 44,
                       study_frames=None, fresh: str = "") -> bytes:
    """Role C — the entry, up close, with only the used studies."""
    window = _window(window, 44)
    header = _hdr(instrument, playbook, score_line)
    title = f"C · {_text(tf_label, 32)} — entry precision"
    if _text(fresh, 128):
        title += f" · {_text(fresh, 128)}"
    lc = _clean_lc(lc)
    studies = tuple(_seq(getattr(es, "studies", None), 64))
    if any(getattr(s, "pane", "") == "sub" for s in studies):
        fig, ax, axsub, axv, theme = _role_scaffold_sub(
            title, header)
    else:
        fig, ax, axv, theme = _role_scaffold(title, header)
        axsub = None
    fill_pos = _ts_to_pos(frame.index, lc.fill_ts)
    anchor = fill_pos if fill_pos is not None else len(frame) - 1
    start = max(0, anchor - (window - 8))
    view = frame.iloc[start:]
    offset = start
    xs = np.arange(len(view), dtype=float)
    x_lo, x_hi = -0.6, len(view) - 1 + _ROLE_MARGIN + 0.4
    ax.set_xlim(x_lo, x_hi)
    axv.set_xlim(x_lo, x_hi)
    _mt5_candles(ax, view, xs, theme)
    _role_volume(axv, view, xs, theme)
    _role_time_axis(axv, view)
    specs: list[dict] = []

    _ezp = _zone_pair(getattr(es, "entry_zone", None))
    if _ezp is not None:
        zlo, zhi = _ezp
        ax.add_patch(_rect(
            (x_lo, zlo), x_hi - x_lo, zhi - zlo, facecolor="#f7b924",
            alpha=0.22, edgecolor="#f7b924", linewidth=0.8, zorder=1))
        for zb in (zlo, zhi):
            ax.axhline(zb, color="#b8860b", linewidth=0.9,
                       linestyle=(0, (4, 3)), zorder=2)
        _zk = _text(getattr(es, "zone_kind", ""), 64)
        ax.text(x_lo + 0.4, zhi, _mpl_safe(
            f" {_zk + ' ' if _zk else ''}ZONE "
            f"{_fmt(zlo)}–{_fmt(zhi)}"),
                va="bottom", fontsize=8.5, color="#8a6d00",
                fontweight="bold", zorder=5,
                bbox=dict(boxstyle="round,pad=0.2", facecolor="#ffffff",
                          edgecolor="none", alpha=0.75))
    _formed = _epoch(getattr(es, "formation_ts", None))
    _touch = _epoch(getattr(es, "first_touch_ts", None))
    if _formed is not None and _touch is not None \
            and _touch < _formed:
        _touch = None  # touch before formation never happened
    for ts_val, tag, col in (
            (_formed, "FORMED", "#b8860b"),
            (_touch, "FIRST TOUCH", "#00838f")):
        if ts_val is None:
            continue
        pos = _ts_to_pos(frame.index, ts_val)
        if pos is None:
            continue
        x = pos - offset
        if not (0 <= x < len(view)):
            continue
        ax.axvline(x, color=col, linewidth=0.9,
                   linestyle=(0, (2, 2)), alpha=0.8, zorder=2)
        ax.text(x, 0.985, f" {tag} {_hhmm(ts_val)} ",
                transform=ax.get_xaxis_transform(), ha="center",
                va="top", fontsize=7.5, color="#ffffff",
                fontweight="bold",
                bbox=dict(boxstyle="round,pad=0.2", facecolor=col,
                          edgecolor="none", alpha=0.9), zorder=6)
    trig_x = anchor - offset
    # The trigger span sits on the fill bar, or on the last bar
    # for a planned (unfilled) read — never on the last bar
    # pretending a future fill happened there.
    _trig_known = fill_pos is not None or lc.fill_ts is None
    if _trig_known:
        ax.axvspan(trig_x - 0.5, trig_x + 0.5, color="#7e57c2",
                   alpha=0.12, zorder=1)
    _tl = _text(getattr(es, "trigger_label", ""), 128)
    if _tl and _trig_known:
        ax.text(trig_x, 0.985, _mpl_safe(f" TRIGGER {_tl} "),
                transform=ax.get_xaxis_transform(), ha="center",
                va="top", fontsize=8.5, color="#ffffff",
                fontweight="bold",
                bbox=dict(boxstyle="round,pad=0.25",
                          facecolor="#7e57c2", edgecolor="none",
                          alpha=0.95), zorder=6)

    legend: list[str] = []
    _overlays = getattr(es, "overlays", ())
    _overlays = _overlays if type(_overlays) in (list, tuple) \
        else ()
    if "ema_pair" in _overlays:
        arrs = _ohlc(frame)
        closes = arrs[3] if arrs is not None else np.array([])
        e9 = _ema(closes, 9)
        e21 = _ema(closes, 21)
        sl = slice(offset, offset + len(view))
        ax.plot(xs, e9[sl], color="#2962ff", linewidth=1.1,
                alpha=0.9, zorder=3)
        ax.plot(xs, e21[sl], color="#ff6d00", linewidth=1.1,
                alpha=0.9, zorder=3)
        legend.append(f"EMA9 {_fmt(e9[anchor])} · "
                      f"EMA21 {_fmt(e21[anchor])}")
    if "qm" in _overlays and type(
            getattr(es, "qm_pattern", None)) is dict:
        specs += _mt5_qm_pattern(ax, x_hi, es.qm_pattern,
                                 view.index, theme)
    if studies:
        sub_specs = _draw_studies_mpl(
            ax, panel_frame=frame, view=view, studies=studies,
            study_frames=study_frames, specs=specs, legend=legend,
            theme=theme)
        if axsub is not None and sub_specs:
            _draw_sub_studies_mpl(axsub, view=view,
                                  sub_specs=sub_specs, theme=theme)

    _entry = _price(getattr(lc, "entry_ref", None))
    _stop = _price(getattr(lc, "structural_stop", None))
    if _entry is not None:
        ax.axhline(_entry, color="#c99700", linewidth=1.8,
                   zorder=4)
        specs.append(label_spec(_entry,
                                f" ENTRY {_fmt(_entry)}",
                                "#8a6d00", bold=True))
    if _stop is not None:
        ax.axhline(_stop, color="#d32f2f", linewidth=1.8,
                   zorder=4)
        specs.append(label_spec(
            _stop, f" STOP {_fmt(_stop)} (structural)",
            "#d32f2f", bold=True))
    shown, _total = chart_targets(lc.targets, entry=lc.entry_ref,
                                  direction=lc.direction)
    for rank, t in shown:
        ax.axhline(t, color="#2e7d32", linewidth=1.1,
                   linestyle=(0, (6, 3)), zorder=3)
        specs.append(label_spec(t, f" T{rank} {_fmt(t)} (planned)",
                                "#2e7d32"))
    _fill = _price(getattr(lc, "fill_price", None))
    if _fill is not None and fill_pos is not None:
        ax.axhline(_fill, color="#7e57c2", linewidth=1.5,
                   linestyle=(0, (8, 3)), zorder=4)
        specs.append(label_spec(_fill,
                                f" FILL {_fmt(_fill)}",
                                "#7e57c2", bold=True))
        if fill_pos is not None:
            ax.plot([trig_x], [_fill], marker="D", markersize=8,
                    color="#7e57c2", markeredgecolor=theme["text"],
                    zorder=7)

    _reasons = getattr(es, "reason_lines", ())
    box_lines = legend + [_text(x, 256)
                          for x in _seq(_reasons, 16)
                          if type(x) is str]
    if box_lines:
        ax.text(0.008, 0.02,
                "\n".join(_mpl_safe(x) for x in box_lines),
                transform=ax.transAxes, va="bottom", ha="left",
                fontsize=8.4, family="monospace", color=theme["text"],
                zorder=8,
                bbox=dict(boxstyle="round,pad=0.4",
                          facecolor=theme["bg"],
                          edgecolor=theme["text"], alpha=0.88))

    bounds = _sound_bounds(view)
    lo_v, hi_v = bounds if bounds is not None else (0.0, 1.0)
    cand = [v for v in (_entry, _stop)
            if v is not None] + [t for _r, t in shown]
    if _fill is not None:
        cand.append(_fill)
    if _ezp is not None:
        cand += list(_ezp)
    lo_v, hi_v = admit_level_bounds(lo_v, hi_v, cand, mult=1.6)
    pad = 0.07 * max(hi_v - lo_v, 1e-9)
    ax.set_ylim(lo_v - pad, hi_v + pad)
    return _role_finish(fig, ax, x_hi, specs)


def _fresh_str(tf: str, freshness) -> str:
    """The §8.4 freshness stamp for one role (mpl titles).

    Only the runner's shapes ride (mirroring tv_page): a real
    non-future last-bar stamp and a known health word — free
    text forged freshness on the mpl rung (chart8a)."""
    if type(freshness) is not dict:
        return ""
    row = freshness.get(tf)
    if type(row) is not dict:
        return ""
    if _dissent12(row, ("quality", "last_bar", "bars",
                       "age_s", "age_seconds", "lag_s",
                       "source", "tf", "checked_at"),
                  budget=1024):
        # stale/do-not-send/twin beside the all-clear: the
        # healthy claim does not stand (chart12a)
        return "data stale"
    bits = []
    last = row.get("last_bar")
    parsed = _parse_iso_clock(last)
    if parsed is None and type(last) is str:
        # The runner's own stamp is yearless "%m-%d %H:%M"
        # (_chart_freshness); tv_page learned it in
        # battery58, the mpl rung never did, so every honest
        # header lost its last-bar stamp.  Yearless takes
        # the current year, stepping back when that lands
        # in the future -- judged against the clock below
        # exactly like an ISO stamp, never free text.
        try:
            _base = datetime.strptime(
                last.strip(), "%m-%d %H:%M")
        except ValueError:
            _base = None
        if _base is not None:
            _now = datetime.now(timezone.utc)
            for _year in (_now.year, _now.year - 1):
                try:
                    _cand = _base.replace(
                        year=_year, tzinfo=timezone.utc)
                except ValueError:
                    continue
                if _cand.timestamp() <= time.time() + 120:
                    parsed = pd.Timestamp(_cand)
                    break
    if parsed is not None:
        if parsed.tzinfo is None:
            parsed = parsed.tz_localize("UTC")
        if parsed.timestamp() <= time.time() + 120:
            bits.append(f"last bar {_text(last, 64)}")
    _raw_q = row.get("quality")
    quality = _raw_q.strip().casefold() \
        if type(_raw_q) is str else ""
    if quality not in ("fresh", "live", "current", "good",
                       "valid", "up-to-date", "uptodate",
                       "realtime", "real-time", "active"):
        quality = _text(_raw_q, 64).casefold()
    if quality in ("fresh", "live", "current", "good", "valid",
                   "up-to-date", "uptodate", "realtime",
                   "real-time", "active", "healthy", "ok"):
        # synonym all-clear over ancient bars (chart11a) is
        # judged against the clock exactly like healthy/ok;
        # a recent bar keeps the canonical healthy word
        _synonym = quality not in ("healthy", "ok")
        # Healthy over an ancient last bar (or no stamp at
        # all) is a forged all-clear on the mpl rung too:
        # freshness is judged against the clock (chart9a,
        # mirroring tv_page._fresh_line).
        if parsed is None:
            quality = "unknown"
        else:
            _tf_s = {"M1": 60, "M5": 300, "M15": 900,
                     "M30": 1800, "H1": 3600, "H4": 14400,
                     "D1": 86400}.get(tf, 3600)
            if time.time() - parsed.timestamp() > max(
                    2 * _tf_s, 86400):
                quality = "stale"
            elif _synonym:
                quality = "healthy"
    if quality in ("healthy", "degraded", "halt", "ok",
                   "stale", "missing", "unknown", "closed"):
        bits.append(f"data {quality}")
    return " · ".join(bits)


def _clean_roles(roles):
    """Known roles, deduped, order kept; junk -> the trio."""
    if type(roles) not in (list, tuple):
        return list(ROLE_ORDER)
    out = []
    for role in list(roles[:16]):
        if type(role) is str and role in ROLE_ORDER \
                and role not in out:
            out.append(role)
    return out or list(ROLE_ORDER)


@_pin_restore
@_close_new_figs_on_error
def _render_mt5_roles_mpl(*, frames: dict, lifecycle, context=None,
                          entry_study=None, instrument: str = "XAUUSD",
                          playbook: str = "", score_line: str = "",
                          entry_clock: str = "M15",
                          roles=ROLE_ORDER, clocks=None,
                          freshness: dict = None,
                          workspace=None) -> list[bytes]:
    """The role trio, matplotlib rung: one PNG per role.

    ``frames`` maps timeframe -> OHLCV frame (the stack the alert
    already holds); ``lifecycle`` is the canonical LifecycleStudy;
    ``context`` / ``entry_study`` are the role B / C studies (None
    renders the role without its study layer — candles and trade
    truth only, never an invented study). A missing frame renders
    its role as an explicit unavailable panel.

    Frames are selected by the resolved ChartClocks (SPEC §8.1):
    role A the management clock, role B the context clock, role C
    the entry clock.  No clocks → the legacy derivation (A/C on
    the entry clock, B on H1), preserved for direct callers; the
    runner always passes resolved clocks.
    """
    from .signal_model import ChartClocks, EntryStudy
    eff = _clocks_snapshot(clocks) or ChartClocks(
        management_tf=_timeframe(entry_clock, default="M15"),
        context_tf="H1",
        entry_tf=_timeframe(entry_clock, default="M15"),
        source="legacy_entry_clock")
    # One lifecycle read for the trio: a flipping lifecycle
    # gave each panel a different position (chart8a).
    lifecycle = _clean_lc(lifecycle)
    if type(frames) is not dict:
        frames = {}
    for _f in list(frames.values())[:16]:
        _require_gold_scale(_f, instrument)
    roles = _clean_roles(roles)
    header = _hdr(instrument, playbook, score_line)
    out: list[bytes] = []
    for role in roles[:16]:
        if role == ROLE_TRADE:
            tf = _timeframe(getattr(eff, "management_tf", ""), default="")
            frame = frames.get(tf)
            if not _frame_usable(frame):
                out.append(_role_unavailable(
                    f"A · Trade — fill overview · {tf}",
                    header, tf))
            else:
                out.append(_render_role_trade(
                    frame, lifecycle, instrument=instrument,
                    tf_label=tf, playbook=playbook,
                    score_line=score_line,
                    fresh=_fresh_str(tf, freshness)))
        elif role == ROLE_CONTEXT:
            tf = _timeframe(getattr(eff, "context_tf", ""), default="")
            frame = frames.get(tf)
            if not _frame_usable(frame):
                out.append(_role_unavailable(
                    f"B · {tf} — context", header, tf))
            else:
                out.append(_render_role_context(
                    frame, context, lifecycle,
                    instrument=instrument, playbook=playbook,
                    score_line=score_line, tf_label=tf,
                    study_frames=frames,
                    fresh=_fresh_str(tf, freshness),
                    workspace=workspace))
        elif role == ROLE_ENTRY:
            tf = _timeframe(getattr(eff, "entry_tf", ""), default="")
            frame = frames.get(tf)
            if not _frame_usable(frame):
                out.append(_role_unavailable(
                    f"C · {tf} — entry precision", header, tf))
            else:
                out.append(_render_role_entry(
                    frame, entry_study or EntryStudy(),
                    lifecycle, instrument=instrument,
                    tf_label=tf, playbook=playbook,
                    score_line=score_line, study_frames=frames,
                    fresh=_fresh_str(tf, freshness)))
    return out


# ------------------------------------------------------------- rung ladder
#: The renderer rung that produced the last render_mt5_roles
#: output, one entry per role PNG — the record that keeps a
#: fallback render from ever being mistaken for the TV render.
#: Also stamped into every PNG's own metadata (tEXt "Renderer").
_LAST_ROLE_RUNGS: list = []
_LAST_TV_ERROR: str | None = None

#: The chart provenance of the most recent roles/signal render
#: (SPEC §8.4 + Pass 10): the resolved clocks, their source (any
#: fallback is VISIBLE here), and every study drawn with the
#: clock it drew on.  The runner journals this per chart so a
#: fill alert's clocks are auditable after the fact.
_LAST_CHART_PROVENANCE: dict | None = None


def last_role_render_rungs() -> list:
    """Rung labels for the most recent render_mt5_roles call."""
    return list(_LAST_ROLE_RUNGS)


def last_tv_error() -> str | None:
    """Why the TV rung last fell back (None when it rendered)."""
    return _LAST_TV_ERROR


def last_chart_provenance() -> dict | None:
    """Resolver output of the most recent chart render (a copy —
    conc4c: handing out the module global let a caller mutate
    what the runner journals, and aliased one render's record
    into another reader's hands)."""
    prov = _LAST_CHART_PROVENANCE
    return copy.deepcopy(prov) if prov is not None else None


def _chart_provenance(clocks, context, entry_study, *,
                      style: str) -> dict:
    # TF/source/kind are whitelisted shapes, not free text: a
    # claim word (TAKE/LIVE) in a clock field rode the PNG
    # provenance stamp as the chart's own identity (chart9a)
    def _tf(v):
        t = _text(v, 32).upper()
        return t if t in _TIMEFRAMES else "UNKNOWN" if t else ""

    studies = []
    for src in (context, entry_study):
        raw = getattr(src, "studies", None)
        for s in raw[:64] if type(raw) in (list, tuple) else ():
            kind = _text(getattr(s, "kind", ""), 64).lower()
            studies.append({
                "kind": kind if kind in (
                    "bollinger", "atr_band", "vwap", "ao",
                    "ema_pair", "trend_geometry",
                    "volume_profile", "qm") else "unknown",
                "pane": _text(getattr(s, "pane", ""), 32)
                if _text(getattr(s, "pane", ""), 32) in (
                    "price", "sub") else "price",
                "clock_tf": _tf(getattr(s, "clock_tf", "")),
                "label": _text(getattr(s, "label", ""), 128)})
    source = _text(getattr(clocks, "source", ""), 64).lower()
    return {"style": _text(style, 64)
            if _text(style, 64) in (
                "roles", "classic", "blueprint", "signal",
                "signal-classic", "signal-blueprint")
            else "unknown",
            "clocks": {
        "management_tf": _tf(getattr(clocks, "management_tf", "")),
        "context_tf": _tf(getattr(clocks, "context_tf", "")),
        "entry_tf": _tf(getattr(clocks, "entry_tf", "")),
        "formation_tf": _tf(getattr(clocks, "formation_tf", "")),
        "source": source if source.replace("_", "").isalnum()
        and not any(w in source for w in (
            "take", "live", "signal", "pass")) else "unknown",
        "context_hold": getattr(clocks, "context_hold", None)
        is True},
        "studies": studies}


def _provenance_stamps(prov: dict) -> dict:
    """PNG tEXt stamps carrying the provenance on the artifact
    itself (§8.4: freshness/provenance rendered from the model)."""
    c = prov.get("clocks") if type(prov) is dict else {}
    if type(c) is not dict:
        c = {}
    clocks_line = (f"A={_text(c.get('management_tf'), 32)} "
                   f"B={_text(c.get('context_tf'), 32)} "
                   f"C={_text(c.get('entry_tf'), 32)} · "
                   f"{_text(c.get('source'), 32)}")
    if c.get("context_hold"):
        clocks_line += " · context-hold"
    studies = prov.get("studies") or []
    studies_line = ",".join(
        f"{_text(s.get('kind'), 64)}@"
        f"{_text(s.get('clock_tf'), 32) or 'panel'}"
        for s in studies[:64] if type(s) is dict) \
        if type(studies) in (list, tuple) else ""
    return {"Chart-Clocks": clocks_line,
            "Chart-Studies": studies_line or "none"}


def render_mt5_roles(*, frames: dict, lifecycle, context=None,
                     entry_study=None, instrument: str = "XAUUSD",
                     playbook: str = "", score_line: str = "",
                     entry_clock: str = "M15",
                     roles=ROLE_ORDER, clocks=None,
                     freshness: dict = None,
                     workspace=None) -> list[bytes]:
    """The role trio: one PNG per role, in ROLE_ORDER.

    Renderer ladder (implementation-ladder doctrine): the pages
    are built ONCE by ``tv_page`` (TradingView Lightweight
    Charts) and screenshotted by the first available browser rung
    (system browser, then self-provisioned Chromium — see
    ``screenshot``); when no browser rung exists or a shot fails,
    the whole trio falls back to the matplotlib rung
    (``_render_mt5_roles_mpl``) — an alert never fails because
    the pretty rung is missing, and the trio never mixes rungs.
    The rung used is recorded per PNG (``last_role_render_rungs``
    + the PNG's own "Renderer" metadata stamp).

    ``workspace`` is the ``charts.structure`` measurement for the
    context frame (or None: no workspace overlays).  It rides
    both rungs, so the TV page and the matplotlib fallback draw
    the same session levels, range band and expected path.
    """
    global _LAST_ROLE_RUNGS, _LAST_TV_ERROR, _LAST_CHART_PROVENANCE
    roles = _clean_roles(roles)
    from . import screenshot, tv_page
    from .signal_model import ChartClocks
    eff = _clocks_snapshot(clocks) or ChartClocks(
        management_tf=_timeframe(entry_clock, default="M15"),
        context_tf="H1",
        entry_tf=_timeframe(entry_clock, default="M15"),
        source="legacy_entry_clock")
    if type(frames) is dict:
        for _f in list(frames.values())[:16]:
            _require_gold_scale(_f, instrument)
    prov = _chart_provenance(eff, context, entry_study,
                             style="roles")
    _LAST_CHART_PROVENANCE = prov
    stamps = _provenance_stamps(prov)
    kw = dict(frames=frames, lifecycle=lifecycle, context=context,
              entry_study=entry_study, instrument=instrument,
              playbook=playbook, score_line=score_line,
              entry_clock=entry_clock, roles=roles, clocks=clocks,
              freshness=freshness, workspace=workspace)
    try:
        pages = tv_page.build_role_pages(**kw)
        if type(pages) not in (list, tuple) \
                or len(pages) != len(roles):
            raise RuntimeError("role pages do not match roles")
        pngs: list = []
        rungs: list = []
        for role, page in zip(roles, pages):
            shot = screenshot.screenshot_html(
                page, width=tv_page.PAGE_W, height=tv_page.PAGE_H)
            if shot is None:
                raise RuntimeError("no browser rung available")
            png, rung = shot
            rungs.append(rung)
            pngs.append(screenshot.stamp_png_text(png, {
                "Software": "GoldenSwing charts",
                "Renderer": (f"lightweight-charts-"
                             f"{tv_page.LWC_VERSION}+{rung}"),
                "Chart-Role": role, **stamps}))
        _LAST_ROLE_RUNGS = rungs
        _LAST_TV_ERROR = None
        return pngs
    except Exception as exc:  # the fallback rung is the contract
        _LAST_TV_ERROR = _text(
            f"{type(exc).__name__}: {exc}", 512)
        _LAST_ROLE_RUNGS = ["matplotlib"] * len(roles)
        return [screenshot.stamp_png_text(png, {
                    "Renderer": "matplotlib-fallback",
                    "Chart-Role": role, **stamps})
                for png, role in zip(_render_mt5_roles_mpl(**kw),
                                     roles)]
