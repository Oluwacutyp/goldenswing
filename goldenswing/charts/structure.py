"""Workspace structure: causal measurements on a bars frame.

Every function here measures what the bars themselves show — swings,
breaks, liquidity sweeps, fair-value gaps, named session levels,
session ranges, volatility regime, and the expected path to the
session target.  Nothing is inferred from outside the frame, nothing
is synthesized, and nothing uses a bar that does not exist yet:

- a swing is reported only once ``right`` bars exist after its
  extreme (unconfirmed swings in the last ``right`` bars are
  invisible, by construction);
- a session counts as completed only when the frame holds a bar
  from a later day;
- a break / sweep / FVG is timestamped at the bar that confirmed
  it, never at the bar it anticipates.

Callers that replay history slice the frame to the as-of time
FIRST and then call :func:`measure_workspace` — the measurement
cannot see the future because the future is not in the frame.

All payloads are JSON-safe (ISO timestamps, plain floats/ints).
``missing`` names everything that could not be measured and why —
a missing overlay is stated, never faked.
"""
from __future__ import annotations

import math
import time
import unicodedata
from dataclasses import asdict, dataclass
from decimal import Decimal
from fractions import Fraction

import numpy as np
import pandas as pd

from ._mpl import dissent15 as _dissent12
from ._mpl import dissent15 as _dissent15
from ._mpl import scrub_claim_secret_text as _scrub10
from ._mpl import twin_column12 as _twin_column12
from .safe_json import redact_secret_text

__all__ = [
    "SwingPoint",
    "swing_points",
    "label_swings",
    "detect_breaks",
    "detect_liquidity",
    "detect_fvgs",
    "session_levels",
    "session_range_band",
    "volatility_regime",
    "expected_path",
    "measure_workspace",
    "mtf_state",
]

_SWING_CAP = 40
_BREAK_CAP = 20
_SWEEP_CAP = 20
_FVG_CAP = 12


@dataclass(frozen=True)
class SwingPoint:
    """One confirmed fractal swing: bar position, time, price."""

    index: int
    ts: pd.Timestamp
    price: float
    kind: str  # "high" | "low"


def _fin(x):
    """Finite exact-numeric float, else None: an arbitrary
    ``__float__`` or a lying float subclass is not a price."""
    if type(x) not in (int, float, Decimal, Fraction) and not (
            isinstance(x, (np.integer, np.floating))
            and not isinstance(x, np.bool_)):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError, OverflowError):
        return None
    return v if math.isfinite(v) and abs(v) < 1e15 else None


def _numeric_dtype(series) -> bool:
    """A genuinely numeric column: bool/boolean, string,
    category, datetime/timedelta and complex dtypes are not
    prices, however eagerly ``to_numeric`` would coerce them."""
    try:
        return bool(pd.api.types.is_numeric_dtype(series.dtype)
                    and not pd.api.types.is_bool_dtype(series.dtype)
                    and not pd.api.types.is_complex_dtype(
                        series.dtype))
    except (TypeError, ValueError, AttributeError):
        return False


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

def _text(x, cap=64):
    """Bounded single-line canonical text: exact str only,
    sliced before cleaning, NFKC-normalized (fullwidth
    respellings are the same label), format/bidi/zero-width
    characters stripped."""
    if type(x) is not str:
        return ""
    clean = unicodedata.normalize(
        "NFKC", x[:cap]).translate(_CONFUSABLES)
    clean = "".join(
        c if unicodedata.category(c) not in
        ("Cc", "Cf", "Cs", "Zl", "Zp") and ord(c) != 127 else " "
        for c in clean)
    clean = clean.encode("utf-8", "replace").decode("utf-8")
    return _scrub10(redact_secret_text(
        _scrub10(clean[:cap])))[:cap]


def _exact_int(x):
    if type(x) is int or (isinstance(x, np.integer)
                          and not isinstance(x, np.bool_)):
        v = int(x)
        return v if abs(v) < 10 ** 15 else None
    return None


def _seq(x, cap):
    if type(x) in (list, tuple):
        return list(x[:cap])
    if type(x).__name__ == "deque" \
            and type(x).__module__ == "collections":
        return list(x)[:cap]
    if type(x) in (set, frozenset):
        # a set of swings silently emptied hid dissent
        # (chart11a): materialize in swing order
        return sorted(
            x, key=lambda v: (
                _exact_int(getattr(v, "index", None)) or 0,
                _fin(getattr(v, "price", None)) or 0.0,
                _text(getattr(v, "kind", ""), 32)))[:cap]
    if hasattr(x, "__next__") and hasattr(x, "__iter__"):
        # a generator of swings dropped whole hid every break
        # it attested (chart10a): consume bounded
        out = []
        for item in x:
            out.append(item)
            if len(out) >= cap:
                break
        return out
    return []


def _dict(x):
    return x if type(x) is dict else {}


_FRAME_CAP = 50000  # bars; bounds every scan, keeps real M5 history whole


def _count(x, default, *, lo=0, hi=100000):
    """Exact bounded int config, else the default."""
    v = _fin(x)
    if v is None or v != int(v):
        return default
    v = int(v)
    return v if lo <= v <= hi else default


def _stored_frame(frame):
    """Plain-DataFrame snapshot of the STORED bars.

    A DataFrame subclass whose ``sort_index``/``columns`` claim
    different bars than it stores minted swings from a frame
    that never traded; the stored block manager is the record.
    """
    if type(frame) is pd.DataFrame:
        return frame
    try:
        mgr = vars(frame)["_mgr"].copy(deep=True)
        out = pd.DataFrame(mgr)
        attrs = vars(frame).get("_attrs")
        out.attrs = dict(attrs) if type(attrs) is dict else {}
        return out
    except Exception as exc:
        raise ValueError(
            "workspace structure needs a non-empty frame") from exc


def _duplicate_keep(stamps, cols, sound, positions):
    """Keep mask resolving duplicate stamps (sorted clock).

    Identical sound copies dedupe to the one representative
    whose original position keeps the kept sequence consecutive
    (re-delivery invariance is exact, append or prepend);
    divergent sound copies make the stamp absent; corrupt
    copies never vote.  Unique stamps keep the sound verdict.
    """
    keep = sound.copy()
    _uniq, starts, counts = np.unique(
        stamps, return_index=True, return_counts=True)
    groups = list(zip(starts.tolist(), counts.tolist()))
    # Next unique sound stamp's (group index, position), for
    # choosing a representative that lands consecutively
    # before it when no previous kept bar anchors the choice.
    next_unique = [None] * len(groups)
    nxt = None
    for gi in range(len(groups) - 1, -1, -1):
        next_unique[gi] = nxt
        start, count = groups[gi]
        if count == 1 and sound[start]:
            nxt = (gi, int(positions[start]))
    prev_pos = None
    for gi, (start, count) in enumerate(groups):
        if count == 1:
            if sound[start]:
                prev_pos = int(positions[start])
            continue
        keep[start:start + count] = False
        rows = [r for r in range(start, start + count)
                if sound[r]]
        distinct = {tuple(cols[c][r] for c in
                           ("open", "high", "low", "close"))
                    for r in rows}
        if len(distinct) != 1:
            continue
        cand = sorted(rows, key=lambda r: int(positions[r]))
        chosen = None
        targets = []
        if prev_pos is not None:
            targets.append(prev_pos + 1)
        if next_unique[gi] is not None:
            ngi, npos = next_unique[gi]
            targets.append(npos - (ngi - gi))
        for target in targets:
            chosen = next(
                (r for r in cand
                 if int(positions[r]) == target), None)
            if chosen is not None:
                break
        if chosen is None and prev_pos is not None:
            chosen = next(
                (r for r in cand
                 if int(positions[r]) > prev_pos), None)
        if chosen is None:
            chosen = cand[-1]
        keep[chosen] = True
        prev_pos = int(positions[chosen])
    return keep


def _frame(frame) -> pd.DataFrame:
    """A sorted, validated copy of the bars frame.

    The clock must be a real DatetimeIndex (a RangeIndex read as
    epoch-ns invented 1970 sessions; NaT invented a weekday).
    A divergent duplicate stamp is ambiguous evidence — every
    sound row claiming it is absent, never whichever an unstable
    sort left last (twenty forged duplicates minted a 900
    session high).  An identical re-delivery is the same bar
    twice, not ambiguity: it dedupes to one (the codebase-wide
    divergent-vs-identical contract), and a corrupt copy beside
    a sound one leaves the sound bar standing.
    A corrupt bar (non-finite
    or non-positive OHLC, high below low) is absent — dropped, so
    one inf high can never mint an inf swing / session level /
    FVG the JSON payload then cannot carry. Clean frames pass
    through byte-identical apart from the sort.
    """
    if frame is None or not isinstance(frame, pd.DataFrame):
        raise ValueError(
            "workspace structure needs a non-empty frame")
    frame = _stored_frame(frame)
    _attrs = frame.attrs if type(
        getattr(frame, "attrs", None)) is dict else {}
    if _dissent12(_attrs, ("gs_positions",), budget=1024) \
            or any(_twin_column12(str(c))
                   for c in list(frame.columns)[:64]):
        raise ValueError("frame carries dissent beside its bars")
    if len(frame) == 0 or len(frame) > 500000 \
            or len(frame.columns) > 64:
        raise ValueError("workspace structure needs a non-empty frame")
    for col in ("open", "high", "low", "close"):
        if col not in frame or list(frame.columns).count(col) != 1:
            raise ValueError(f"frame is missing column {col!r}")
    if not isinstance(frame.index, pd.DatetimeIndex):
        raise ValueError("frame index is not a clock")
    _years = frame.index.year
    if len(_years) and (int(_years.min()) < 1970
                        or int(_years.max()) > 2100):
        # a year-2200/1800 frame measured as the live
        # workspace is fabricated provenance (chart7a)
        raise ValueError("frame clock is outside 1970..2100")
    _stamps = frame.index[~frame.index.isna()]
    if len(_stamps) and _stamps.max().timestamp() \
            > time.time() + 2 * 86400:
        # bars dated years ahead measured as the live
        # workspace (chart8a; 2d broker-clock tolerance)
        raise ValueError("frame clock is in the future")
    # Positions the caller frame already carries (measure_
    # workspace re-frames its own cleaned frame per overlay):
    # re-deriving them as arange made the neighbours of a
    # dropped corrupt bar "consecutive" again and minted the
    # FVG the direct call refused.  Only a strictly increasing
    # exact-int vector of the right length rides along.
    carried = frame.attrs.get("gs_positions") \
        if hasattr(frame, "attrs") else None
    if isinstance(carried, np.ndarray) \
            and carried.dtype.kind in "iu" \
            and len(carried) == len(frame) \
            and int(carried.min(initial=0)) >= 0 \
            and int(carried.max(initial=0)) <= 10 ** 7 \
            and not frame.index.isna().any() \
            and (len(carried) < 2
                 or bool(np.all(np.diff(carried.astype(np.int64)) > 0))):
        carried = carried.astype(np.int64).copy()
    else:
        carried = None
    order = np.argsort(frame.index.asi8, kind="stable") \
        if isinstance(frame.index, pd.DatetimeIndex) else None
    out = frame.sort_index()
    # Original bar positions ride along: a dropped corrupt bar
    # must not make its neighbours "consecutive" — a fractal /
    # FVG spanning a bar that never traded is fabricated.
    positions = carried[order] if carried is not None \
        and order is not None else np.arange(len(out))
    keep = ~out.index.isna()
    out, positions = out[keep], positions[keep]
    cols = {}
    for col in ("open", "high", "low", "close"):
        series = out[col]
        if not _numeric_dtype(series):
            # String/bool/category/complex prices are corrupt
            # reads, not numbers to coerce into bars that never
            # traded (pandas boolean -> 1.0, string -> parsed).
            cols[col] = np.full(len(out), np.nan)
        else:
            cols[col] = pd.to_numeric(series, errors="coerce") \
                .to_numpy(dtype=float)
    sound = np.ones(len(out), dtype=bool)
    for v in cols.values():
        sound &= np.isfinite(v) & (v > 0) & (v < 1e15)
    # Impossible bars are absent: a high below the close (or a
    # low above it) never traded and must not mint swings,
    # session levels or FVGs.
    sound &= cols["high"] >= np.maximum(cols["open"], cols["close"])
    sound &= cols["low"] <= np.minimum(cols["open"], cols["close"])
    if not out.index.is_unique:
        sound = _duplicate_keep(out.index.asi8, cols, sound,
                                positions)
    if not sound.all():
        out, positions = out[sound], positions[sound]
    if len(out) == 0:
        raise ValueError("workspace structure needs a non-empty frame")
    if len(out) > _FRAME_CAP:
        # Bounded work: every measurement here is recent-structure
        # reading; an unbounded frame made liquidity quadratic.
        out = out.iloc[-_FRAME_CAP:]
        positions = positions[-_FRAME_CAP:]
    out = out.copy()
    out.attrs["gs_positions"] = positions
    return out


def _positions(df):
    pos = df.attrs.get("gs_positions") if hasattr(df, "attrs") else None
    if isinstance(pos, np.ndarray) and len(pos) == len(df) \
            and pos.dtype.kind in "iu" \
            and int(pos.min(initial=0)) >= 0 \
            and int(pos.max(initial=0)) <= 10 ** 7:
        return pos
    return np.arange(len(df))


def _clean_swings(swings, df):
    """Only swings the frame itself attests survive: exact int
    index in range, kind high/low, the price IS that bar's
    high/low, and the timestamp IS that bar's stamp. A swing
    priced where price never printed minted breaks/sweeps from
    a level that never existed; a negative index wrapped to the
    last bars and minted breaks from before the swing existed.
    Survivors are snapshotted into plain SwingPoints so a
    subclass cannot change its story between checks."""
    n = len(df)
    high = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    out = []
    seen = set()
    for s in _seq(swings, 20000):
        if not isinstance(s, SwingPoint):
            continue
        if _dissent15(s, ("index", "ts", "price", "kind"),
                      budget=256):
            continue
        raw_kind = s.kind
        kind = raw_kind if type(raw_kind) is str else ""
        index = _exact_int(s.index)
        if kind not in ("high", "low") or index is None:
            continue
        if not 0 <= index < n or (index, kind) in seen:
            continue
        price = _fin(s.price)
        if price is None or price <= 0:
            continue
        printed = high[index] if kind == "high" else low[index]
        if abs(price - printed) > max(1e-9, abs(printed) * 1e-12):
            continue
        try:
            ts = pd.Timestamp(s.ts)
        except (TypeError, ValueError, OverflowError):
            continue
        if pd.isna(ts) or ts != df.index[index]:
            continue
        seen.add((index, kind))
        out.append(SwingPoint(index, df.index[index],
                              float(printed), kind))
    return out[-2000:]


def _iso(ts) -> str:
    if not isinstance(ts, pd.Timestamp):
        return ""
    try:
        ts = pd.Timestamp(ts)
    except (TypeError, ValueError, OverflowError):
        return ""
    return "" if pd.isna(ts) or not 1970 <= ts.year <= 2100 \
        else ts.isoformat()


# ------------------------------------------------------------------ swings
def swing_points(frame, *, left: int = 2, right: int = 2
                 ) -> list[SwingPoint]:
    """Confirmed fractal swings, in time order.

    A high at bar ``i`` is a swing high iff it is the maximum of
    ``high[i-left : i+right+1]`` and strictly above its left
    neighbour; a low is the mirror.  Bars in the last ``right``
    positions can never confirm, so they never yield a swing —
    that is the causality guarantee, not a bug.  Consecutive
    swings of the same kind collapse to the more extreme one.
    """
    left = _count(left, 2, lo=1, hi=50)
    right = _count(right, 2, lo=1, hi=50)
    df = _frame(frame)
    high = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    n = len(df)
    raw: list[SwingPoint] = []
    pos = _positions(df)
    for i in range(left, n - right):
        if pos[i + right] - pos[i - left] != left + right:
            continue  # window spans a dropped corrupt bar
        window_h = high[i - left:i + right + 1]
        window_l = low[i - left:i + right + 1]
        if high[i] == window_h.max() and high[i] > high[i - 1]:
            raw.append(SwingPoint(i, df.index[i], float(high[i]),
                                  "high"))
        elif low[i] == window_l.min() and low[i] < low[i - 1]:
            raw.append(SwingPoint(i, df.index[i], float(low[i]),
                                  "low"))
    out: list[SwingPoint] = []
    for p in raw:
        if out and out[-1].kind == p.kind:
            keep = (p if (p.price > out[-1].price
                          if p.kind == "high"
                          else p.price < out[-1].price)
                    else out[-1])
            out[-1] = keep
        else:
            out.append(p)
    return out[-2000:]


def label_swings(points) -> list[dict]:
    """HH/EH/LH for highs, HL/EL/LL for lows, vs the previous
    swing of the same kind.  An equal swing is EH/EL — labelling
    it LH/LL claimed a lower extreme that never printed (the
    equal-highs pool is the liquidity fact, not a downtrend)."""
    out = []
    prev: dict[str, float] = {}
    clean = []
    _seen = set()
    for p in _seq(points, 20000):
        if not isinstance(p, SwingPoint):
            continue
        if _dissent12(p, ("index", "ts", "price", "kind"),
                      budget=256):
            continue
        raw_kind = p.kind
        kind = raw_kind if type(raw_kind) is str else ""
        index = _exact_int(p.index)
        price = _fin(p.price)
        if kind not in ("high", "low") or index is None \
                or index < 0 or price is None or price <= 0:
            continue
        if (index, kind) in _seen:
            continue  # contradictory duplicate: first read stands
        raw_ts = p.ts
        if not isinstance(raw_ts, pd.Timestamp):
            continue  # a junk ts is an injection vector, not a time
        try:
            ts = pd.Timestamp(raw_ts)
        except (TypeError, ValueError, OverflowError):
            continue
        if pd.isna(ts) or not 1970 <= ts.year <= 2100:
            continue
        _seen.add((index, kind))
        clean.append(SwingPoint(index, ts, price, kind))
    last_ts = None
    for p in sorted(clean, key=lambda q: q.index):
        if last_ts is not None and p.ts <= last_ts:
            # a later bar stamped at/before an earlier swing
            # is a clock that contradicts the bar order; its
            # HH/HL claim is unattested (chart7a)
            continue
        last_ts = p.ts
        kind = p.kind
        if kind not in prev:
            lab = "H" if kind == "high" else "L"
        elif kind == "high":
            price = _fin(p.price)
            # an epsilon higher high is an equal high, not a
            # higher-high trend claim (chart8a)
            tol = max(1e-9, abs(prev[kind]) * 1e-12)
            lab = "HH" if price > prev[kind] + tol else \
                "EH" if price >= prev[kind] - tol else "LH"
        else:
            price = _fin(p.price)
            tol = max(1e-9, abs(prev[kind]) * 1e-12)
            lab = "HL" if price > prev[kind] + tol else \
                "EL" if price >= prev[kind] - tol else "LL"
        out.append({"bar": int(p.index), "ts": _iso(p.ts),
                    "price": _fin(p.price), "kind": kind,
                    "label": lab})
        prev[kind] = _fin(p.price)
    return out[-2000:]


# ------------------------------------------------------- breaks / liquidity
def detect_breaks(frame, swings, *, fail_bars: int = 5
                  ) -> list[dict]:
    """Breaks of swing extremes, and the breaks that failed.

    A break is the first close beyond a prior swing extreme
    (above a swing high, below a swing low), timestamped at that
    close's bar.  A failed break is a break followed within
    ``fail_bars`` bars by a close back inside the level — the
    break is still recorded (it happened), the failure is a
    second, linked event.  Returns the most recent
    ``_BREAK_CAP`` events, oldest first.
    """
    fail_bars = _count(fail_bars, 5, hi=1000)
    df = _frame(frame)
    close = df["close"].to_numpy(dtype=float)
    n = len(df)
    events: list[dict] = []
    for s in _clean_swings(swings, df):
        # A right=2 fractal is knowable only at bar index+2;
        # a break on index+1 was reported in replay before the
        # swing it broke could have been known (lookahead).
        tail = close[s.index + 2:]
        if len(tail) == 0:
            continue
        _tol = max(1e-9, abs(_fin(s.price)) * 1e-12)
        if s.kind == "high":
            # an epsilon close beyond the swing is not a
            # break (chart9a; same tolerance as label/FVG)
            above = tail > _fin(s.price) + _tol
            if not above.any():
                continue
            j = s.index + 2 + int(np.argmax(above))
            events.append({"kind": "break", "direction": 1,
                           "level": _fin(s.price), "bar": int(j),
                           "ts": _iso(df.index[j]),
                           "swing_bar": int(s.index)})
            window = close[j + 1: j + 1 + fail_bars]
            back = window < _fin(s.price) - _tol
            if back.any():
                k = j + 1 + int(np.argmax(back))
                events.append({"kind": "failed_break",
                               "direction": 1,
                               "level": _fin(s.price),
                               "bar": int(k),
                               "ts": _iso(df.index[k]),
                               "swing_bar": int(s.index),
                               "break_bar": int(j)})
        else:
            below = tail < _fin(s.price) - _tol
            if not below.any():
                continue
            j = s.index + 2 + int(np.argmax(below))
            events.append({"kind": "break", "direction": -1,
                           "level": _fin(s.price), "bar": int(j),
                           "ts": _iso(df.index[j]),
                           "swing_bar": int(s.index)})
            window = close[j + 1: j + 1 + fail_bars]
            back = window > _fin(s.price) + _tol
            if back.any():
                k = j + 1 + int(np.argmax(back))
                events.append({"kind": "failed_break",
                               "direction": -1,
                               "level": _fin(s.price),
                               "bar": int(k),
                               "ts": _iso(df.index[k]),
                               "swing_bar": int(s.index),
                               "break_bar": int(j)})
    events.sort(key=lambda e: (e["bar"], e["kind"] != "break"))
    return events[-_BREAK_CAP:]


def detect_liquidity(frame, swings) -> list[dict]:
    """Liquidity sweeps: a wick past a prior swing extreme with
    the close back inside it, on the same bar.

    Above-side: high beyond the swing high, close below it (a
    sell-side pool swept).  Below-side is the mirror.  Each sweep
    bar is its own event; the most recent ``_SWEEP_CAP`` are
    returned, oldest first.
    """
    df = _frame(frame)
    high = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    close = df["close"].to_numpy(dtype=float)
    events: list[dict] = []
    for s in _clean_swings(swings, df):
        _tol = max(1e-9, abs(_fin(s.price)) * 1e-12)
        if s.kind == "high":
            hits = np.where(
                (high[s.index + 2:] > _fin(s.price) + _tol)
                & (close[s.index + 2:]
                   < _fin(s.price) - _tol))[0]
            # Only a swing's most recent sweeps can survive the
            # final cap; collecting every hit of every swing is
            # the quadratic blowup on a long frame.
            for h in hits[-_SWEEP_CAP:]:
                j = s.index + 2 + int(h)
                events.append({"kind": "sweep", "side": "above",
                               "level": _fin(s.price),
                               "bar": int(j),
                               "ts": _iso(df.index[j]),
                               "wick": float(high[j] - _fin(s.price)),
                               "swing_bar": int(s.index)})
        else:
            hits = np.where(
                (low[s.index + 2:] < _fin(s.price) - _tol)
                & (close[s.index + 2:]
                   > _fin(s.price) + _tol))[0]
            for h in hits[-_SWEEP_CAP:]:
                j = s.index + 2 + int(h)
                events.append({"kind": "sweep", "side": "below",
                               "level": _fin(s.price),
                               "bar": int(j),
                               "ts": _iso(df.index[j]),
                               "wick": float(_fin(s.price) - low[j]),
                               "swing_bar": int(s.index)})
    events.sort(key=lambda e: e["bar"])
    return events[-_SWEEP_CAP:]


# --------------------------------------------------------------------- FVGs
def detect_fvgs(frame) -> list[dict]:
    """Fair-value gaps (3-bar) with causal mitigation.

    Bullish: low[i] > high[i-2]; bearish: high[i] < low[i-2].
    A gap is mitigated at the first later bar whose range trades
    into it (low <= bottom for bullish, high >= top for bearish);
    otherwise it stays open.  The most recent ``_FVG_CAP`` gaps,
    oldest first.
    """
    df = _frame(frame)
    high = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    n = len(df)
    gaps: list[dict] = []
    pos = _positions(df)
    for i in range(2, n):
        if pos[i] - pos[i - 2] != 2:
            continue  # not three consecutive traded bars
        if len(gaps) > 60:
            gaps = gaps[-30:]  # only recent gaps are ever read
        if low[i] > high[i - 2] + max(
                1e-9, abs(high[i - 2]) * 1e-12):
            gaps.append({"direction": 1,
                         "top": float(low[i]),
                         "bottom": float(high[i - 2]),
                         "created_bar": int(i),
                         "created_ts": _iso(df.index[i]),
                         "mitigated_bar": None,
                         "mitigated_ts": None,
                         "status": "open"})
        elif high[i] < low[i - 2] - max(
                1e-9, abs(low[i - 2]) * 1e-12):
            gaps.append({"direction": -1,
                         "top": float(low[i - 2]),
                         "bottom": float(high[i]),
                         "created_bar": int(i),
                         "created_ts": _iso(df.index[i]),
                         "mitigated_bar": None,
                         "mitigated_ts": None,
                         "status": "open"})
    for g in gaps[-30:]:
        for j in range(g["created_bar"] + 1, n):
            if g["direction"] == 1 and low[j] <= g["bottom"]:
                g["mitigated_bar"] = int(j)
                g["mitigated_ts"] = _iso(df.index[j])
                g["status"] = "mitigated"
                break
            if g["direction"] == -1 and high[j] >= g["top"]:
                g["mitigated_bar"] = int(j)
                g["mitigated_ts"] = _iso(df.index[j])
                g["status"] = "mitigated"
                break
    return gaps[-_FVG_CAP:]


# ------------------------------------------------------------ session levels
def _day_groups(frame) -> list[tuple[object, int, int]]:
    """(trading-day date, first bar, last bar) per NY trading
    day.  UTC-calendar grouping made Sunday evening a stub
    "Sunday" session completed at UTC midnight and cut it out
    of Monday's levels (dayroll lane 2026-12-13).  A stamp in
    the closed weekend keys to Saturday/Sunday — there is no
    such session, so it is absent, never a stub level that
    becomes the prior range (battery3 lane 2026-12-13)."""
    from ..live.day_context import trading_day_keys
    idx = frame.index
    days: list[tuple[object, int, int]] = []
    cur = None
    seen = set()
    for i, key in enumerate(trading_day_keys(idx)):
        d = key.date() if key is not None else None
        if d is None or d.weekday() >= 5:
            cur = None
            continue
        if d != cur and d in seen:
            # The same trading day reappearing after another day
            # (corrupt clock/key mapping): its later bars are not
            # a second session, and must never become the
            # "completed prior" of the day still forming.
            cur = ("dup", d)
            continue
        if d != cur:
            days.append((d, i, i))
            seen.add(d)
            cur = d
        elif days and days[-1][0] == d:
            days[-1] = (d, days[-1][1], i)
    return days


def _completed_days(df, days):
    """Completed day groups, partial first session excluded.

    A frame starting mid-session presented its stub first day
    as a completed session's high/low (chart8a): the first
    group is partial when it starts at a different time of
    day than the next session (beyond a DST hour) and holds
    fewer bars."""
    completed = days[:-1] if len(days) > 1 else []
    if len(days) > 1 and completed:
        _date, first, last = days[0]
        _ndate, nfirst, nlast = days[1]
        start_tod = df.index[first].hour * 3600 \
            + df.index[first].minute * 60
        next_tod = df.index[nfirst].hour * 3600 \
            + df.index[nfirst].minute * 60
        diff = abs(start_tod - next_tod)
        diff = min(diff, 86400 - diff)
        if diff > 3600 and (last - first) < (nlast - nfirst):
            completed = completed[1:]
    return completed


def session_levels(frame, *, count: int = 2) -> list[dict]:
    """Named levels of the last ``count`` COMPLETED sessions.

    A trading day is completed only when the frame holds a bar
    from a later day — the levels of the day still forming are never
    presented as finished.  Each level carries the weekday name
    the owner reads on the chart ("Friday H", "Thursday L").
    """
    count = _count(count, 2, hi=30)
    df = _frame(frame)
    high = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    days = _day_groups(df)
    completed = _completed_days(df, days)
    out: list[dict] = []
    for date, first, last in (completed[-count:] if count else []):
        hi_bar = first + int(np.argmax(high[first:last + 1]))
        lo_bar = first + int(np.argmin(low[first:last + 1]))
        weekday = date.strftime("%A")
        out.append({"date": date.isoformat(), "weekday": weekday,
                    "label_high": f"{weekday} H",
                    "label_low": f"{weekday} L",
                    "high": float(high[hi_bar]),
                    "low": float(low[lo_bar]),
                    "high_bar": int(hi_bar), "low_bar": int(lo_bar),
                    "high_ts": _iso(df.index[hi_bar]),
                    "low_ts": _iso(df.index[lo_bar]),
                    "start_bar": int(first), "end_bar": int(last)})
    return out


def session_range_band(frame) -> dict:
    """The session range band: the most recent completed session
    as the band, plus the developing range of the day in progress.

    ``prior`` is None when no session has completed yet;
    ``current`` is None when the frame holds no session bar
    at all (weekend stamps only).
    """
    df = _frame(frame)
    high = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    days = _day_groups(df)
    if not days:
        return {"prior": None, "current": None}
    prior = None
    completed = _completed_days(df, days)
    if completed:
        date, first, last = completed[-1]
        prior = {"top": float(high[first:last + 1].max()),
                 "bottom": float(low[first:last + 1].min()),
                 "label": f"{date.strftime('%A')} range",
                 "date": date.isoformat(),
                 "start_bar": int(first), "end_bar": int(last)}
    date, first, last = days[-1]
    current = {"top": float(high[first:last + 1].max()),
               "bottom": float(low[first:last + 1].min()),
               "label": f"{date.strftime('%A')} range (forming)",
               "date": date.isoformat(),
               "start_bar": int(first), "end_bar": int(last),
               "developing": True}
    return {"prior": prior, "current": current}


# ------------------------------------------------------- volatility regime
def volatility_regime(frame, *, period: int = 14, window: int = 50,
                      expand: float = 1.5, contract: float = 0.7
                      ) -> dict:
    """ATR vs its own trailing median: expansion / contraction /
    normal, with the current run's start.

    ATR is Wilder's EMA of true range (past bars only); the
    median runs over the trailing ``window`` ATR values.  The run
    walks back from the last bar while the regime label holds.
    """
    period = _count(period, 14, lo=1, hi=1000)
    window = _count(window, 50, lo=1, hi=5000)
    if period < 2 or window < 2:
        # period=1 / window=1: ATR vs itself fabricated a
        # "normal" regime ratio of exactly 1.0 (chart9a)
        period = max(period, 2)
        window = max(window, 2)
        _degenerate_cfg = True
    else:
        _degenerate_cfg = False
    expand = _fin(expand)
    contract = _fin(contract)
    if expand is None or not 1.0 < expand <= 100.0:
        expand = 1.5
    if contract is None or not 0.0 < contract < 1.0:
        contract = 0.7
    df = _frame(frame)
    high = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    close = df["close"].to_numpy(dtype=float)
    prev = np.empty_like(close)
    prev[0] = close[0]
    prev[1:] = close[:-1]
    pos = _positions(df)
    if len(pos) > 1:
        gap = np.diff(pos) != 1
        prev[1:][gap] = close[1:][gap]  # no prev close across a hole
    tr = np.maximum.reduce([high - low, np.abs(high - prev),
                            np.abs(low - prev)])
    atr = pd.Series(tr).ewm(alpha=1.0 / period, adjust=False,
                            min_periods=1).mean().to_numpy(dtype=float)
    med = pd.Series(atr).rolling(window, min_periods=1).median() \
        .to_numpy(dtype=float)
    ratio = atr / np.where(med > 0, med, np.nan)
    last = float(ratio[-1]) if len(ratio) else float("nan")

    def _label(r: float) -> str:
        if not np.isfinite(r):
            return "unknown"
        if r >= expand:
            return "expansion"
        if r <= contract:
            return "contraction"
        return "normal"

    _eps = max(1e-12, abs(float(close[-1])) * 1e-12) \
        if len(close) else 1e-12
    if _degenerate_cfg or len(df) <= period \
            or not np.isfinite(atr[-1]) \
            or atr[-1] <= _eps \
            or not np.isfinite(med[-1]) or med[-1] <= _eps:
        # One bar (or a flat frame) has no regime: ratio 1.0
        # against itself fabricated a "normal" read.
        last = float("nan")
    regime = _label(last)
    run_start = len(df) - 1
    while run_start > 0 and _label(float(ratio[run_start - 1])) == regime:
        run_start -= 1
    return {"regime": regime,
            "atr": float(atr[-1]) if np.isfinite(atr[-1]) else None,
            "median_atr": (float(med[-1])
                           if np.isfinite(med[-1]) else None),
            "ratio": last if np.isfinite(last) else None,
            "run_start_bar": int(run_start),
            "run_start_ts": _iso(df.index[run_start]),
            "run_bars": int(len(df) - run_start)}


# ------------------------------------------------------------ expected path
def expected_path(frame, levels, *, target: str = "prior_low",
                  swing_cap: int = 3) -> dict | None:
    """The drawn path to the session target, from measured points.

    Waypoints are real: the last bar's close, then the most
    recent swing points inside the current session (at most
    ``swing_cap``), in time order.  The endpoint is the named
    session level (the prior session's low, or high) at a
    projected time — marked ``projected: true`` — three median
    bar intervals past the last bar.  The path is an annotation
    joining measured structure to a measured level, not a
    forecast: it says where the target sits, never that price
    will go there.  Returns None when no session level exists.
    """
    if type(target) is not str \
            or target not in ("prior_high", "prior_low"):
        return None
    levels = _seq(levels, 100000)[-1000:]
    if not levels:
        return None
    swing_cap = _count(swing_cap, 3, hi=20)
    df = _frame(frame)
    prior = levels[-1]
    if type(prior) is not dict:
        return None
    key = "high" if target == "prior_high" else "low"
    target_price = _fin(prior.get(key))
    end_bar = _exact_int(prior.get("end_bar"))
    if target_price is None or target_price <= 0 \
            or end_bar is None or not 0 <= end_bar < len(df):
        return None
    # The named level must be a session this frame actually
    # completed, at the price that session actually printed —
    # a caller dict alone fabricated a target (and its label)
    # from a session that never happened, including the day
    # still forming presented as prior.
    real = None
    for cand in session_levels(df, count=30):
        if cand["end_bar"] == end_bar \
                and abs(cand[key] - target_price) <= max(
                    1e-9, abs(target_price) * 1e-12) \
                and type(prior.get("date")) is str \
                and cand.get("date") == prior.get("date"):
            real = cand
            break
    if real is None:
        return None
    target_price = real[key]
    target_label = _text(real.get(f"label_{key}"), 128)
    swings = swing_points(df)
    current_start = end_bar + 1
    recent = [s for s in swings if s.index >= current_start]
    recent = recent[-swing_cap:] if swing_cap else []
    points: list[dict] = []
    last_i = len(df) - 1
    points.append({"bar": int(last_i), "ts": _iso(df.index[last_i]),
                   "price": float(df["close"].iloc[last_i]),
                   "kind": "close", "projected": False})
    for s in recent:
        points.append({"bar": int(s.index), "ts": _iso(s.ts),
                       "price": float(s.price), "kind": "swing",
                       "projected": False})
    points.sort(key=lambda p: (p["bar"] if p["bar"] is not None
                               else 1 << 30))
    deduped = []
    seen_bars = set()
    for pt in points:
        if pt["bar"] in seen_bars:
            continue
        seen_bars.add(pt["bar"])
        deduped.append(pt)
    points = deduped
    idx = df.index
    if len(idx) > 1:
        deltas = np.diff(idx.asi8) / 1e9
        step = float(np.median(deltas[deltas > 0])) \
            if np.any(deltas > 0) else 3600.0
    else:
        step = 3600.0
    # A years-wide median gap projected the endpoint past the
    # Timestamp range and crashed the measurement.
    step = min(max(step, 1.0), 30 * 86400.0)
    try:
        end_ts = pd.Timestamp(idx[-1]) + pd.Timedelta(
            seconds=3 * step)
    except (TypeError, ValueError, OverflowError):
        return None
    points.append({"bar": None, "ts": _iso(end_ts),
                   "price": target_price, "kind": "target",
                   "projected": True})
    return {"target": target, "target_label": target_label,
            "target_price": target_price, "marker": "$",
            "points": points}


# ------------------------------------------------------------------- whole
def measure_workspace(frame, *, session_count: int = 2) -> dict:
    """The whole workspace measurement for one frame.

    ``missing`` names every overlay that could not be measured
    and why.  Bars are capped in the docstrings of the pieces;
    the payload carries the most recent of each.
    """
    df = _frame(frame)
    missing: list[dict] = []
    swings = swing_points(df)
    labeled = label_swings(swings)
    levels = session_levels(df, count=session_count)
    band = session_range_band(df)
    vol = volatility_regime(df)
    path = expected_path(df, levels)
    if len(df) < 5:
        missing.append({"what": "swings",
                        "reason": f"only {len(df)} bars; need 5+"})
    if not levels:
        missing.append({"what": "session_levels",
                        "reason": "no completed session in the frame"})
    if band["prior"] is None:
        missing.append({"what": "session_range",
                        "reason": "no completed session in the frame"})
    if path is None:
        missing.append({"what": "expected_path",
                        "reason": "no session level to target"})
    vol_col = next((c for c in ("tick_volume", "volume",
                                "real_volume")
                    if list(df.columns).count(c) == 1), None)
    vol_ok = False
    if vol_col is not None:
        _v = pd.to_numeric(df[vol_col], errors="coerce") \
            .to_numpy(dtype=float) \
            if _numeric_dtype(df[vol_col]) else np.array([])
        vol_ok = bool(len(_v) and np.isfinite(_v).any()
                      and (np.nanmax(np.where(
                          np.isfinite(_v), _v, -np.inf)) > 0))
    if not vol_ok:
        missing.append({"what": "volume",
                        "reason": "frame carries no usable volume"})
    return {"as_of": _iso(df.index[-1]), "bars": int(len(df)),
            "swings": labeled[-_SWING_CAP:],
            "breaks": detect_breaks(df, swings),
            "liquidity": detect_liquidity(df, swings),
            "fvgs": detect_fvgs(df),
            "session_levels": levels,
            "session_range": band,
            "volatility": vol,
            "expected_path": path,
            "missing": missing}


def mtf_state(frame, *, tf: str) -> dict:
    """One timeframe's measured state, from ITS OWN frame.

    Trend comes from that TF's own swing labels (last two highs
    and last two lows); regime from its own ATR; range position
    from its own prior session range.  Nothing is borrowed from
    another timeframe.
    """
    tf = _text(tf, 32) or "unknown"
    try:
        df = _frame(frame)
    except ValueError as exc:
        return {"tf": tf, "available": False,
                "reason": str(exc)}
    _tf_seconds = {"M1": 60, "M2": 120, "M3": 180, "M5": 300,
                   "M10": 600, "M15": 900, "M30": 1800,
                   "H1": 3600, "H2": 7200, "H3": 10800,
                   "H4": 14400, "H6": 21600, "H8": 28800,
                   "H12": 43200, "D1": 86400, "W1": 604800,
                   "MN1": 2592000}
    if tf not in _tf_seconds:
        # an unknown clock label measured as available state
        # is a forged timeframe identity (chart8a)
        return {"tf": tf, "available": False,
                "reason": f"unknown timeframe {tf}"}
    if len(df) < 2:
        return {"tf": tf, "available": False,
                "reason": "frame has fewer than 2 bars"}
    if len(df) > 1:
        _deltas = np.diff(df.index.asi8) / 1e9
        _deltas = _deltas[_deltas > 0]
        _median = float(np.median(_deltas)) if len(_deltas) \
            else 0.0
        if not 0.75 * _tf_seconds[tf] <= _median \
                <= 1.33 * _tf_seconds[tf]:
            # an H1 frame labelled M1/D1 is a forged clock:
            # the state would be read as another timeframe's
            # own measurement (chart7a)
            return {"tf": tf, "available": False,
                    "reason": f"frame bar interval "
                              f"{_median:.0f}s is not {tf}"}
    swings = label_swings(swing_points(df))
    highs = [s for s in swings if s["kind"] == "high"]
    lows = [s for s in swings if s["kind"] == "low"]
    if len(highs) >= 2 and len(lows) >= 2:
        _tol = lambda v: max(1e-9, abs(v) * 1e-12)
        up = (highs[-1]["price"]
              > highs[-2]["price"] + _tol(highs[-2]["price"])
              and lows[-1]["price"]
              > lows[-2]["price"] + _tol(lows[-2]["price"]))
        down = (highs[-1]["price"]
                < highs[-2]["price"] - _tol(highs[-2]["price"])
                and lows[-1]["price"]
                < lows[-2]["price"] - _tol(lows[-2]["price"]))
        trend = "up" if up else "down" if down else "mixed"
    else:
        # Fewer than two highs and two lows is no trend read at
        # all — "flat" claimed a measured sideways market.
        trend = "unknown"
    levels = session_levels(df, count=1)
    band = session_range_band(df)
    pos = None
    if band["prior"] is not None:
        top = band["prior"]["top"]
        bot = band["prior"]["bottom"]
        if top > bot:
            # unclamped: clamping dressed a close far beyond
            # the prior range as exactly at its top/bottom,
            # hiding the breakout extent (chart9a)
            pos = (float(df["close"].iloc[-1]) - bot) / (top - bot)
    vol = volatility_regime(df)
    return {"tf": tf, "available": True, "bars": int(len(df)),
            "last_ts": _iso(df.index[-1]),
            "trend": trend,
            "last_swing": swings[-1] if swings else None,
            "regime": vol["regime"],
            "range_position": pos,
            "session": levels[-1] if levels else None}
