"""Backtest harness for the GoldenSwing detector.

Method (deliberately conservative):
- Signal at close of bar t -> enter at the OPEN of bar t+1 (no lookahead).
- Stop = the signal's structural invalidation.
- Target = nearest opposing liquidity pool beyond entry, with a 2R floor
  (if the nearest pool is closer than 2R, the target is 2R).
- If both stop and target are touched in the same bar, the STOP wins.
- Time stop: position closed at the close of bar t+72 (~3 trading days
  of H1 bars) if neither level is hit.
- Cost: $0.45 per ounce round-trip (spread + slippage), expressed in R as
  0.45 / risk-per-ounce.  Position size = 1% of equity at risk.
- Traded book: one position at a time, signals skipped while in a trade.
- Shadow book: EVERY signal simulated standalone (ignoring the position
  lock) purely to grade the score — this is what validates or refutes
  the "backed move" concept: high scores must outperform low scores.
"""
from __future__ import annotations

import argparse
import math
import os
import re
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from ..golden.detector import DetectorConfig, GoldenSignal, GoldenSwingDetector
from ..intelligence.data import (
    MAX_FRAME_COLUMNS,
    plain_numeric_dtype,
    plain_tz,
)
from ..live.shared_mechanisms import R_FLOOR, assess_r_floor, declare_ladder
from ..reader.reader import MarketReader
from .data import DEFAULT_CACHE, REPO_ROOT, _norm_name, load_gold_h1

HORIZON = 72          # bars (~3 days of H1)
COST_PER_OZ = 0.45    # round trip, dollars per ounce
RISK_PCT = 0.01       # 1% of equity per trade

# Round9 slice-A bounds (simulation core): geometry lives in the
# same price band the bars are judged in, an epsilon cost/ATR is
# corrupt quote precision (the geo6 ladder doctrine, now every
# arm), and horizon / R-multiples are bounded so the trail math
# cannot overflow into an infinite level.
_PRICE_LO, _PRICE_HI = 1e-7, 1e7
_MIN_COST = 1e-4
_MAX_HORIZON = 1_000_000
_MAX_R_MULT = 1e6
_MAX_TARGETS = 64
_MAX_GAP_RATIO = 10.0
_SECRET_RE = re.compile(
    r"(?i)(sk-[A-Za-z0-9_-]{16,}|bearer\s+[A-Za-z0-9._-]{16,}"
    r"|(api[_-]?key|password|passwd|secret|token)\s*[:=]\s*\S+"
    r"|[A-Za-z0-9+/=_-]{48,})")
_KIND_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,128}$")


def _cost_ok(cost: float) -> bool:
    """Declared zero, or a measurable cost: 0 < cost < 1e-4 is
    epsilon precision deleting friction, refused by the ladder
    arm since geo6 and by every arm now (bt9a)."""
    return cost == 0.0 or cost >= _MIN_COST


def _price_band(v: float | None) -> float | None:
    return v if v is not None and _PRICE_LO <= v <= _PRICE_HI else None


def _secret_shaped(text: str) -> bool:
    return bool(_SECRET_RE.search(text))


# ------------------------------------------------- degenerate-input seam
# Backtest-core audit: corrupt input reads ABSENT, never as evidence.
# A negative signal index wrapped to the LAST bar (lookahead), an inf
# high minted a target fill, a NaN bar booked NaN R into the shadow
# book, direction True / horizon -72 / partial_frac 2.0 all simulated.
# One seam for every simulator in this module (v1, v2, ladder) and
# for the metrics/book below; sibling backtest engines import these.
# Clean inputs pass through byte-identical.

def _fin(x) -> float | None:
    """Finite float or None.  Bools and strings are not numbers here.

    Lying subclasses read at their UNDERLYING value (bt6a): a float
    subclass whose __float__ claims 999 over a stored 90, or an int
    subclass whose __eq__ claims every direction, must never mint
    geometry the stored value does not carry."""
    if isinstance(x, (bool, np.bool_)):
        return None
    try:
        if isinstance(x, int):
            v = float(int.__int__(x))
        elif isinstance(x, float):
            v = float.__float__(x)
        elif isinstance(x, (np.integer, np.floating)):
            v = float(x.item())
        else:
            return None
    except (OverflowError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _plain_str(x) -> str | None:
    """Underlying plain str, or None (a strip/eq lie reads as stored)."""
    return str.__str__(x) if isinstance(x, str) else None


def _plain_items(x):
    """Underlying list/tuple items, or None.  A list subclass whose
    __iter__ yields targets it does not store is read as stored."""
    if isinstance(x, list):
        return list(list.__iter__(x))
    if isinstance(x, tuple):
        return list(tuple.__iter__(x))
    return None


def _vocab_key(x: str) -> str:
    """Canonical vocabulary key: fullwidth/homoglyph-adjacent,
    zero-width, combining-mark and case respellings of a name
    collapse to one key, so a respelled duplicate beside the
    honest name is visible as a duplicate (bt7a)."""
    # The loader's respelling key (bt8a): homoglyph (Cyrillic
    # "оpen") and separator ("o_pen"/"o pen") variants beside the
    # honest column are one ambiguous vocabulary, not two.
    return _norm_name(x)


def _plain_outcomes(outcomes) -> list:
    """Underlying items of a list/tuple container (a lying
    __iter__ yields trades it does not store); other iterables
    are consumed once as supplied."""
    if outcomes is None:
        return []
    items = _plain_items(outcomes)
    if items is not None:
        return items
    try:
        return list(outcomes)
    except TypeError:
        return []


_ASCII_FLOAT_RE = re.compile(
    r"^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$")
_ASCII_INT_RE = re.compile(r"^[+-]?[0-9]+$")


def _ascii_float(text):
    """CLI float, ASCII spelling only: float() happily reads
    fullwidth/Arabic digits and underscores (bt7a)."""
    if type(text) is not str or not _ASCII_FLOAT_RE.match(text):
        raise argparse.ArgumentTypeError(f"invalid number {text!r}")
    value = float(text)
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError(f"invalid number {text!r}")
    return value


def _ascii_int(text):
    if type(text) is not str or not _ASCII_INT_RE.match(text):
        raise argparse.ArgumentTypeError(f"invalid integer {text!r}")
    return int(text)


class _NoDupAction(argparse.Action):
    """Refuse a repeated flag instead of silently taking the
    last spelling (bt7a)."""

    def __call__(self, parser, namespace, values, option_string=None):
        seen = f"_{self.dest}_seen"
        if getattr(namespace, seen, False):
            parser.error(f"duplicate argument {option_string}")
        setattr(namespace, seen, True)
        setattr(namespace, self.dest,
                self.const if self.nargs == 0 else values)


def _write_report_file(path: Path, text: str) -> None:
    """Write a report without following a planted symlink,
    hardlink twin or FIFO at the output path (bt7a): the
    report path is fixed, so a link there is write-through
    to a victim file, never an honest report target."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        st = None
    if st is not None and (stat.S_ISLNK(st.st_mode)
                           or not stat.S_ISREG(st.st_mode)
                           or st.st_nlink > 1):
        raise ValueError(f"refusing to write report through {path}")
    # Open WITHOUT O_TRUNC and verify the fd first: a hardlink
    # swapped onto the path between lstat and open was truncated
    # through to its victim before any check could run (bt8a).
    fd = os.open(path, os.O_WRONLY | os.O_CREAT
                 | getattr(os, "O_NOFOLLOW", 0), 0o644)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1 or (
                st is not None
                and (info.st_dev, info.st_ino)
                != (st.st_dev, st.st_ino)):
            raise ValueError(
                f"refusing to write report through {path}")
        os.ftruncate(fd, 0)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fd = -1
            fh.write(text)
    finally:
        if fd >= 0:
            os.close(fd)


def _plain_context(x, _seen=frozenset(), _depth=0, _budget=None):
    """Plain unaliased copy of a signal's declared live_context.

    The coil/impulse facts the ladder TP geometry was measured
    from ride here; dropping them (the old snapshot) left the
    outcome signal unable to explain its own targets, while
    aliasing them would let caller mutation rewrite the book
    (bt6a).  Only plain fact data survives: dicts with plain
    str keys, lists/tuples, plain str/int, finite floats,
    bool/None.  Junk values and cycles read absent, never as
    evidence."""
    if _depth > 32:
        return _CONTEXT_DROP  # deep nesting: absent, never a crash
    # Breadth budget (bt9a): a 100k-item context rode the outcome
    # snapshot whole; facts beyond the budget read absent.
    if _budget is None:
        _budget = [512]
    if _budget[0] <= 0:
        return _CONTEXT_DROP
    _budget[0] -= 1
    if isinstance(x, dict):
        if id(x) in _seen:
            return {}
        seen = _seen | {id(x)}
        out = {}
        for k in dict.__iter__(x):
            key = _plain_str(k)
            if key is None or len(key) > 128 or _secret_shaped(key):
                continue
            val = _plain_context(dict.__getitem__(x, k), seen,
                                 _depth + 1, _budget)
            if val is not _CONTEXT_DROP:
                out[key] = val
        return out
    items = _plain_items(x)
    if items is not None:
        if id(x) in _seen:
            return [] if isinstance(x, list) else ()
        seen = _seen | {id(x)}
        vals = [_plain_context(v, seen, _depth + 1, _budget)
                for v in items]
        vals = [v for v in vals if v is not _CONTEXT_DROP]
        return vals if isinstance(x, list) else tuple(vals)
    if isinstance(x, str):
        text = str.__str__(x)
        if len(text) > 512 or _secret_shaped(text):
            return _CONTEXT_DROP
        return text
    if isinstance(x, bool) or x is None:
        return x
    if isinstance(x, (int, np.integer)):
        iv = _int_ok(x)
        return iv if iv is not None else _CONTEXT_DROP
    v = _fin(x)
    return v if v is not None else _CONTEXT_DROP


_CONTEXT_DROP = object()


def _pos(x) -> float | None:
    v = _fin(x)
    return v if v is not None and v > 0 else None


def _dir_ok(d) -> bool:
    v = _int_ok(d)
    return v in (1, -1)


def _int_ok(i) -> int | None:
    if isinstance(i, (bool, np.bool_)):
        return None
    if isinstance(i, int):
        return int.__int__(i)
    if isinstance(i, np.integer):
        return int(i.item())
    return None


def _targets(sig, entry: float | None = None,
             d: int | None = None) -> list[float] | None:
    """The signal's declared target levels, strict (geo4).

    ``None``/empty is the honest absence of pools (the declared
    R-rung/floor target applies).  Anything else must be a real
    list/tuple of finite positive prices AHEAD of the actual
    entry: a corrupt entry (NaN/inf/string/bool) or a level
    behind/at the fill is corrupt geometry, and silently
    dropping it re-plans the trade to a further target the
    signal never declared — refuse (``None``) instead."""
    raw = getattr(sig, "targets", None)
    if raw is None:
        return []
    items = _plain_items(raw)
    if items is None or len(items) > _MAX_TARGETS:
        return None  # a target flood is not a pool map (bt9a)
    out = []
    for p in items:
        v = _price_band(_pos(p))
        if v is None or (entry is not None and d is not None
                         and (v - entry) * d <= 0):
            return None
        out.append(v)
    return out


def _atr_buffer(sig, coeff: float) -> float | None:
    """Stop buffer from the signal ATR, or None to refuse.

    A corrupt ATR (NaN/inf/string/bool/negative/missing) must
    not silently read as a zero buffer: that tightens the stop
    inside the invalidation and inflates every R.  Zero buffer
    is honest only when the ATR measured 0 or the config
    coefficient is 0 (buffer disabled by declaration)."""
    buffer, _atr = _atr_measured(sig, coeff)
    return buffer


def _atr_measured(sig, coeff: float):
    """(buffer, atr-read-once): the snapshot carries the ATR the
    buffer was measured on, never a second flipping read."""
    if coeff == 0:
        return 0.0, None  # buffer disabled: ATR never read
    atr = _fin(getattr(sig, "atr", None))
    # Epsilon ATR (bt9a) silently deleted the buffer exactly as
    # epsilon spread deleted friction; absurd ATR is outside the
    # price band the bars live in.  Zero stays honest.
    if atr is None or atr < 0 or atr > _PRICE_HI \
            or 0.0 < atr < _MIN_COST:
        return None, atr
    return coeff * atr, atr


def _frame_snapshot(df):
    """(arrays, index-copy) or None: the bars AND the clock as
    stored, captured together before any signal/config getter
    can swap either (bt8a clock-swap TOCTOU)."""
    arrs = _frame_arrays(df)
    if arrs is None:
        return None
    return arrs, df.index.copy(deep=True)


def _frame_arrays(df):
    """(open, high, low, close, valid) float arrays, or None when the
    frame lacks usable OHLC columns.  ``valid`` marks geometrically
    possible bars (finite OHLC inside the measured magnitude band,
    body inside [low, high], on a clock that has already happened);
    a corrupt bar inside a trade's walk voids the outcome — unknown
    is not a hold, and it is not a fill either."""
    # Exact frame type: a DataFrame subclass overriding __getitem__
    # fabricated a high column (bt6a) — its stored bars are not
    # what the simulator would read, so it reads absent.  A junk-
    # column flood is likewise absent, never scanned (bt8a).
    if type(df) is not pd.DataFrame or not len(df) \
            or type(df.columns) is not pd.Index \
            or len(df.columns) > MAX_FRAME_COLUMNS:
        return None
    if isinstance(df.index, pd.DatetimeIndex) \
            and type(df.index) is not pd.DatetimeIndex:
        return None  # index subclass hid an unsorted/duplicate clock
    # A datetime clock that is unsorted, duplicated or NaT makes
    # positional order a lie (future bars read as past): absent.
    # An unproven tzinfo claiming UTC while shifting is a forged
    # clock (bt8a).  Non-datetime indexes (positional fixtures)
    # carry no clock claim — unless they smuggle one: an object
    # index of datetimes or a reversed RangeIndex is a claimed
    # order the positional walk would read backwards.
    if type(df.index) is pd.DatetimeIndex:
        if df.index.isna().any() \
                or not df.index.is_monotonic_increasing \
                or df.index.has_duplicates \
                or (df.index.tz is not None
                    and not plain_tz(df.index.tz)):
            return None
    elif type(df.index) is pd.RangeIndex:
        if df.index.step <= 0:
            return None
    elif type(df.index) is pd.Index:
        # Any other claimed order must itself be chronological
        # (bt9a): reversed/duplicated/NaN numeric labels, bool
        # labels and reversed date strings all simulated as if
        # row order were time.  A monotonic offset index left by
        # iloc slicing stays honest; plain text labels carry no
        # clock claim unless they spell dates.
        kind = df.index.dtype.kind
        if kind in "iuf":
            try:
                vals = np.asarray(df.index, dtype=float)
            except (TypeError, ValueError, OverflowError):
                return None
            if not np.isfinite(vals).all() \
                    or not df.index.is_monotonic_increasing \
                    or df.index.has_duplicates:
                return None
        elif df.index.dtype == object:
            import datetime as _dt
            for v in df.index:
                if type(v) in (pd.Timestamp, _dt.datetime, _dt.date):
                    return None
                if v is not None and type(v) is not str:
                    return None
                if type(v) is str and re.match(
                        r"^\d{4}-\d{2}-\d{2}", v):
                    return None
        else:
            return None
    else:
        # Timedelta/Period/Categorical/Multi/Interval indexes are
        # claimed orders the positional walk cannot honour.
        return None
    cols = ("open", "high", "low", "close")
    plain_cols = [_plain_str(c) for c in df.columns]
    vocab = [_vocab_key(c) if c is not None else None
             for c in plain_cols]
    if any(c is None for c in plain_cols) \
            or len(set(plain_cols)) != len(plain_cols) \
            or len(set(vocab)) != len(vocab) \
            or any(k in cols and c != k
                   for c, k in zip(plain_cols, vocab)) \
            or any(c not in plain_cols for c in cols):
        return None
    arrs = []
    for c in cols:
        series = df.iloc[:, plain_cols.index(c)]
        # Plain numeric dtype only (bt8a, the data8a doctrine):
        # kind alone let sparse/float16/longdouble/custom-
        # extension dress claim values over stored junk, and
        # string/bool/object prices are not prices.
        if not plain_numeric_dtype(series.dtype):
            return None
        try:
            # Copied arrays, read off the stored values directly
            # (never via the series name: an evil-str label's
            # __hash__ crashed to_numeric): a property getter on
            # the signal or config mutating the frame mid-
            # simulation, or CoW-shared read-only backing, must
            # not fabricate fills the stored bars never printed.
            arrs.append(np.array(
                series.to_numpy(dtype=float, na_value=np.nan),
                copy=True))
        except (TypeError, ValueError):
            return None
    o, h, l, cl = arrs
    valid = (np.isfinite(o) & np.isfinite(h) & np.isfinite(l)
             & np.isfinite(cl)
             & (o >= 1e-7) & (h >= 1e-7) & (l >= 1e-7)
             & (cl >= 1e-7)
             & (o <= 1e7) & (h <= 1e7) & (l <= 1e7)
             & (cl <= 1e7)
             & (h >= np.maximum(o, cl))
             & (l <= np.minimum(o, cl))
             # A 10000x within-bar range is a corrupt/
             # redenominated tape, not a fill (bt9a).
             & (h <= l * _MAX_GAP_RATIO))
    if type(df.index) is pd.DatetimeIndex and len(df):
        # Future bars are not history (bt8a): a bar whose open is
        # still ahead cannot fill, stop or time out a trade.
        idx = df.index
        now = pd.Timestamp.now(tz="UTC")
        if idx.tz is None:
            now = now.tz_localize(None)
        valid = valid & np.asarray(idx <= now)
        valid = valid & np.asarray(
            idx >= pd.Timestamp("1980-01-01", tz=idx.tz))
    return o, h, l, cl, valid


def _signal_head(df, sig, horizon, arrs=None, index=None):
    """Shared simulator head: (arrays, t, d, entry, invalidation,
    last) or None when the signal/frame/horizon cannot form a trade.
    Entry is the NEXT bar's open; a signal on the last bar (or a
    negative/wrapped index) has no entry bar and is refused.  The
    clock judged is the index snapshot captured with the arrays,
    before any signal getter could swap the frame's index to the
    stamp's clock (bt8a)."""
    if arrs is None:
        snap = _frame_snapshot(df)
        if snap is None:
            return None
        arrs, index = snap
    elif index is None:
        index = df.index.copy(deep=True)
    if sig is None:
        return None
    t = _int_ok(getattr(sig, "index", None))
    hz = _int_ok(horizon)
    d = getattr(sig, "direction", None)
    inv = _price_band(_pos(getattr(sig, "invalidation", None)))
    n = len(arrs[0])
    if t is None or hz is None or hz < 1 or hz > _MAX_HORIZON \
            or not _dir_ok(d) \
            or inv is None or not (0 <= t < n - 1):
        return None
    open_, _h, _l, _c, valid = arrs
    if not valid[t] or not valid[t + 1]:
        return None  # corrupt signal/entry bar: no signal, no fill
    entry = float(open_[t + 1])
    last = min(t + hz, n - 1)
    ok, stamp, gap_ok = _clock_ok(index, sig, t, last)
    if not ok:
        return None
    return arrs, t, _int_ok(d), entry, inv, last, stamp, gap_ok


def _risk_ok(risk: float, entry: float) -> bool:
    """Risk distance is a real price distance, not floating dust:
    an epsilon stop divided cost/target into ~1e8 R."""
    return math.isfinite(risk) and risk > max(1e-7, abs(entry) * 1e-10)


# Friction gate (live rule: spread/stop > 0.10 refuses at execution;
# the backtest bound is looser but finite): round-trip cost may not
# exceed the risk distance itself — cost/risk > 1 booked -46R on a
# 0.01 stop against the $0.45 cost.
MAX_COST_R = 1.0


def _friction_ok(cost: float, risk: float) -> bool:
    return cost <= MAX_COST_R * risk


def _clock_ok(idx, sig, t: int, last: int):
    """(ok, judged_stamp, gap_ok) against the frame clock.

    Only when the frame carries a DatetimeIndex: a signal timestamp
    that is present must BE bar t's stamp (a 2030 stamp on a 2026
    frame, or a stamp for another bar, is a different signal).
    Consecutive bars may not jump more than a long weekend
    (4 days) — but only bars the walk actually crosses are judged
    (bt9a): a hole after the exit voiding a determined trade is
    future selection, so ``gap_ok[k]`` is checked per walked bar,
    never pre-judged to the horizon.  The stamp returned is the
    one judged, pinned into the outcome so a flipping timestamp
    getter cannot rewrite it after the walk.  Positional frames
    and unstamped signals carry no clock claim."""
    gap_ok = np.ones(last + 1, dtype=bool)
    stamp = getattr(sig, "timestamp", None)
    if stamp is not None:
        # An unproven tzinfo claiming UTC while shifting is a
        # forged stamp on any frame, positional included (bt8a).
        tz = getattr(stamp, "tzinfo", None)
        if tz is not None and not plain_tz(tz):
            return False, None, gap_ok
    judged = None
    if stamp is not None:
        import datetime as _dt
        raw = _plain_str(stamp) if isinstance(stamp, str) else stamp
        # ASCII spelling only (bt9a): a fullwidth-digit stamp
        # parsed as the bar's clock while spelling another one.
        if isinstance(raw, str) and not raw.isascii():
            if type(idx) is pd.DatetimeIndex:
                return False, None, gap_ok
            raw = None
        if raw is not None and type(raw) in (
                str, _dt.datetime, _dt.date, pd.Timestamp,
                np.datetime64):
            try:
                ts = pd.Timestamp(raw)
            except (ValueError, TypeError, OverflowError):
                ts = None
            if ts is not None and not pd.isna(ts):
                judged = ts
        if type(idx) is pd.DatetimeIndex and judged is None:
            return False, None, gap_ok
    if type(idx) is not pd.DatetimeIndex:
        return True, judged, gap_ok
    if judged is not None:
        bar = idx[t]
        ts = judged
        if ts.tzinfo is None and bar.tzinfo is not None:
            ts = ts.tz_localize("UTC")
        elif ts.tzinfo is not None and bar.tzinfo is None:
            ts = ts.tz_convert("UTC").tz_localize(None)
        if ts != bar:
            return False, None, gap_ok
        judged = ts
    if last > t:
        gaps = idx[t + 1:last + 1] - idx[t:last]
        gap_ok[t + 1:last + 1] = np.asarray(
            gaps <= pd.Timedelta(days=4))
    return True, judged, gap_ok


def _walk_bar_ok(open_, close, gap_ok, k: int) -> bool:
    """Bar k may fill/stop/time-out the trade: no clock hole
    crossed into it, and its open is not a discontinuity from
    the previous close (bt9a: 100 -> 1e6 minted 99989R)."""
    if not gap_ok[k]:
        return False
    prev = float(close[k - 1])
    ratio = float(open_[k]) / prev if prev > 0 else 0.0
    return 1.0 / _MAX_GAP_RATIO <= ratio <= _MAX_GAP_RATIO


_STAMP_UNSET = object()


def _snapshot_signal(sig, t, d, inv, targets, atr=None,
                     stamp=_STAMP_UNSET):
    """Plain copy of the signal facts the trade was measured on.

    The outcome must not alias the caller's signal: mutating
    sig.score/index/targets after simulation rewrote book metrics
    (bt6a).  Fields are the plain values actually read; the stamp
    is the one the clock judged when the simulator passes it
    (bt9a flipping-getter pin)."""
    score = _fin(getattr(sig, "score", None))
    kind = _plain_str(getattr(sig, "kind", None)) or ""
    if not _KIND_RE.match(kind) or _secret_shaped(kind):
        kind = ""  # respelled/secret/overlong vocabulary: absent
    # The ATR the stop buffer was measured on, when the caller
    # already read it: a flipping atr property must not rewrite
    # the outcome's declared geometry after the walk (bt8a).
    atr = _fin(atr) if atr is not None \
        else _fin(getattr(sig, "atr", None))
    entry_ref = _price_band(_fin(getattr(sig, "entry_ref", None)))
    broker = _price_band(_fin(getattr(sig, "broker_stop", None)))
    factors = (_plain_items(getattr(sig, "factors", None)) or [])[:64]
    zone = _plain_items(getattr(sig, "entry_zone", None)) or []
    zone_f = tuple(v for v in (_price_band(_pos(z)) for z in zone) if v)
    if stamp is _STAMP_UNSET:
        stamp = getattr(sig, "timestamp", None)
    if isinstance(stamp, str):
        stamp = _plain_str(stamp)
        if stamp is not None and (not stamp.isascii()
                                  or _secret_shaped(stamp)):
            stamp = None
    elif stamp is not None:
        # Plain stamp only: an evil-tz object must not ride the
        # outcome into the book as its clock (bt8a).
        tz = getattr(stamp, "tzinfo", None)
        if tz is not None and not plain_tz(tz):
            stamp = None
        else:
            try:
                stamp = pd.Timestamp(stamp)
            except (ValueError, TypeError, OverflowError):
                stamp = None
            if stamp is not None and pd.isna(stamp):
                stamp = None
    ctx = getattr(sig, "live_context", None)
    return GoldenSignal(
        index=t, timestamp=stamp, direction=d,
        score=score if score is not None else 0.0, kind=kind,
        factors=[f for f in (_plain_str(x) for x in factors)
                 if f and len(f) <= 256 and not _secret_shaped(f)],
        entry_zone=zone_f if len(zone_f) == 2 else (0.0, 0.0),
        entry_ref=entry_ref if entry_ref is not None else 0.0,
        invalidation=inv,
        broker_stop=broker if broker is not None else 0.0,
        targets=list(targets),
        atr=atr if atr is not None else 0.0,
        sweep_index=_int_ok(getattr(sig, "sweep_index", None)),
        # The setup facts ride the snapshot (battery41): dropping
        # them left outcome.signal without the impulse geometry
        # its consumers index, and trend management stamping
        # into a missing attribute.
        live_context=_plain_context(ctx)
        if isinstance(ctx, dict) else {})


# --------------------------------------------------------------- simulation
@dataclass
class Outcome:
    signal: GoldenSignal
    entry_index: int
    exit_index: int
    exit_reason: str    # v1: "target"|"stop"|"timeout"; v2 adds "trail"
    r_net: float
    hold_bars: int
    partial_taken: bool = False   # v2: partial exit filled at first pool
    wicked_inv: bool = False      # v2: price crossed the *raw* invalidation
    ladder: bool = False          # v2-ladder: Nina ladder (opt-in) ran
    tp1_taken: bool = False       # v2-ladder: TP1 leg banked
    tp2_taken: bool = False       # v2-ladder: TP2 leg banked
    tp1_price: float | None = None  # v2-ladder: planned TP1 (floor-checked)
    tp2_price: float | None = None  # v2-ladder: planned TP2
    # Producer-emitted gross (harness single-charge lane):
    # r_net is NET of the producer's own friction.  When the
    # producer stamps these, gross is exact per trade —
    # r_gross on the producer's own R denominator
    # (r_risk_usd, USD/oz), precharged_spread_usd the total
    # friction USD/oz already subtracted, so
    # r_net == r_gross - precharged_spread_usd/r_risk_usd.
    # None = producer did not stamp; consumers must not
    # guess a universal scalar (QM $0.24, v2 banked-scaled
    # on a buffered denominator, configurable spreads).
    r_gross: float | None = None
    r_risk_usd: float | None = None
    precharged_spread_usd: float | None = None


def simulate_signal(df: pd.DataFrame, sig: GoldenSignal,
                    horizon: int = HORIZON, cost: float = COST_PER_OZ
                    ) -> Outcome | None:
    snap = _frame_snapshot(df)
    cost_f = _fin(cost)
    hz = _int_ok(horizon)
    head = _signal_head(df, sig, hz, snap[0], snap[1]) \
        if snap is not None and hz is not None else None
    if head is None or cost_f is None or cost_f < 0 \
            or not _cost_ok(cost_f):
        return None
    horizon = hz
    (open_, high, low, close, valid), t, d, entry, stop, last, \
        stamp, gap_ok = head
    risk = (entry - stop) * d
    if not _risk_ok(risk, entry) or not _friction_ok(cost_f, risk):
        return None  # gapped through the stop / friction eats risk
    # target: nearest pool beyond entry, 2R floor.  Pools that all sit
    # BEHIND the fill mean price already ran to target before entry —
    # the setup is spent, not re-armed with a fresh 2R target from the
    # gapped entry (the old check for this could never fire, because
    # the recomputed 2R target is always ahead of the entry open).
    targets = _targets(sig, entry, d)
    if targets is None:
        return None  # corrupt/behind target: refuse, never re-plan
    ahead = targets
    target = entry + d * 2.0 * risk
    if ahead:
        nearest = min(ahead, key=lambda p: abs(p - entry))
        if abs(nearest - entry) >= 2.0 * risk:
            target = nearest

    exit_price, exit_idx, reason = float(close[last]), last, "timeout"
    for k in range(t + 1, last + 1):
        if not valid[k] or not _walk_bar_ok(open_, close, gap_ok, k):
            return None  # corrupt/hole/discontinuity bar: unmeasured
        if d == 1:
            if low[k] <= stop:
                exit_price = stop if open_[k] > stop else open_[k]
                exit_idx, reason = k, "stop"
                break
            if high[k] >= target:
                exit_price = target if open_[k] < target else open_[k]
                exit_idx, reason = k, "target"
                break
        else:
            if high[k] >= stop:
                exit_price = stop if open_[k] < stop else open_[k]
                exit_idx, reason = k, "stop"
                break
            if low[k] <= target:
                exit_price = target if open_[k] > target else open_[k]
                exit_idx, reason = k, "target"
                break
    else:
        if last < t + horizon:
            return None  # horizon truncated by data end: unmeasured,
            # never booked as a timeout at the last bar
        exit_price, exit_idx, reason = float(close[last]), last, "timeout"

    r_gross = d * (exit_price - entry) / risk
    r_net = r_gross - cost_f / risk
    if not math.isfinite(r_net) or abs(r_net) > _MAX_R_MULT:
        return None
    return Outcome(signal=_snapshot_signal(sig, t, d, stop, targets,
                                           stamp=stamp),
                   entry_index=t + 1, exit_index=exit_idx,
                   exit_reason=reason, r_net=float(r_net),
                   hold_bars=exit_idx - t,
                   r_gross=float(r_gross), r_risk_usd=float(risk),
                   precharged_spread_usd=float(cost_f))


# ------------------------------------------------------- Phase-2 simulation
@dataclass
class ExitConfig:
    """Swing-horizon exits.  Phase 1 stopped trades AT the structural
    invalidation and let them scalp out in ~11 bars; Phase 2 gives the
    3-day swing room to breathe:

    - the stop sits beyond the structural invalidation by an ATR buffer;
    - half the position is banked at the first liquidity pool ahead
      (only when that pool is at least ``partial_min_r`` away);
    - once price has run +``trail_trigger_r``, the remainder trails
      ``trail_dist_r`` behind the best excursion (levels set from
      completed bars only — causal);
    - the 72-bar time stop still closes whatever is left.
    R is measured on the *buffered* stop, so 1% risk sizing automatically
    shrinks the position to pay for the wider stop.

    ``nina_ladder`` (opt-in, default False) replaces the partial+trail
    with the shared S1 Nina ladder (``live/shared_mechanisms.py`` — reused,
    never re-built here): TP1 at the first pool/structure, TP2 at the next
    structure at least 1.0R beyond TP1, TP3 an open runner on the same
    trail; fractions 50/25/25.  Before the ladder is declared, R is
    re-measured on the ACTUAL fill (the next bar's open — the price the
    trade happens at, never the signal bar's close) against the 1.50R
    floor (``R_FLOOR``: the hot-scalp conservative fallback, NOT a
    Nina number); the trade is refused when no target ahead clears the
    floor, and the first target is moved to the first clearing target
    when the nearest pool sits below it.  With no target ahead the
    floor cannot be measured — per the S1 contract the trade proceeds
    on the plain R-rung ladder floored at the NET 1.50R
    rung (TP1 entry + 1.50R + cost, TP2/runner +1.0R steps).
    Default False on purpose: the ladder is opt-in per playbook, so no
    other playbook's validated exits change when this flag is added.
    """

    horizon: int = HORIZON
    cost: float = COST_PER_OZ
    stop_buffer_atr: float = 0.25
    partial_frac: float = 0.5
    partial_min_r: float = 1.0
    trail_trigger_r: float = 1.5
    trail_dist_r: float = 1.0
    nina_ladder: bool = False

    def __post_init__(self):
        # Degenerate config reads as the standing default, never as a
        # fabricated exit shape (partial_frac 2.0 banked twice the
        # position, a negative buffer tightened the stop inside the
        # invalidation and inflated R, nina_ladder="false" ran the
        # ladder).  This config is shared with the live exit managers,
        # so the sanitize lives at construction; the simulators
        # re-validate at use because fields are mutated in the wild
        # (session_range sets exits.cost after construction).
        # Bounded ranges (bt9a): horizon/R-multiples at 1e308
        # overflowed the trail level to inf; epsilon cost deleted
        # friction.  Out-of-bound reads as the standing default.
        hz = _int_ok(self.horizon)
        self.horizon = hz if hz is not None \
            and 1 <= hz <= _MAX_HORIZON else HORIZON
        cost = _fin(self.cost)
        self.cost = cost if cost is not None and cost >= 0 \
            and _cost_ok(cost) else COST_PER_OZ
        buf = _fin(self.stop_buffer_atr)
        self.stop_buffer_atr = max(0.0, buf) if buf is not None \
            and buf <= _MAX_R_MULT else 0.25
        frac = _fin(self.partial_frac)
        self.partial_frac = min(1.0, max(0.0, frac)) \
            if frac is not None else 0.5
        pmr = _fin(self.partial_min_r)
        self.partial_min_r = max(0.0, pmr) if pmr is not None \
            and pmr <= _MAX_R_MULT else 1.0
        trig = _fin(self.trail_trigger_r)
        self.trail_trigger_r = trig \
            if trig is not None and 0.0 <= trig <= _MAX_R_MULT else 1.5
        dist = _fin(self.trail_dist_r)
        self.trail_dist_r = dist \
            if dist is not None and 0.0 <= dist <= _MAX_R_MULT else 1.0
        self.nina_ladder = self.nina_ladder is True

    def usable(self) -> bool:
        """Every field still in its valid range (post-mutation check)."""
        hz = _int_ok(self.horizon)
        cost, buf = _fin(self.cost), _fin(self.stop_buffer_atr)
        frac, pmr = _fin(self.partial_frac), _fin(self.partial_min_r)
        trig, dist = _fin(self.trail_trigger_r), _fin(self.trail_dist_r)
        return (hz is not None and 1 <= hz <= _MAX_HORIZON
                and cost is not None and cost >= 0 and _cost_ok(cost)
                and buf is not None and 0.0 <= buf <= _MAX_R_MULT
                and frac is not None and 0.0 <= frac <= 1.0
                and pmr is not None and 0.0 <= pmr <= _MAX_R_MULT
                and trig is not None and 0.0 <= trig <= _MAX_R_MULT
                and dist is not None and 0.0 <= dist <= _MAX_R_MULT
                and isinstance(self.nina_ladder, bool))


def _exits_plain(exits) -> ExitConfig | None:
    """Plain snapshot of an ExitConfig, each field read ONCE.

    A subclass property flipping cost/partial_frac between the
    usable() check and the exit walk banked at forged values
    (bt7a); the simulator only ever sees this plain copy.
    Out-of-range fields refuse, never clamp."""
    if exits is None:
        return ExitConfig()
    if not isinstance(exits, ExitConfig):
        return None
    hz = _int_ok(getattr(exits, "horizon", None))
    cost = _fin(getattr(exits, "cost", None))
    buf = _fin(getattr(exits, "stop_buffer_atr", None))
    frac = _fin(getattr(exits, "partial_frac", None))
    pmr = _fin(getattr(exits, "partial_min_r", None))
    trig = _fin(getattr(exits, "trail_trigger_r", None))
    dist = _fin(getattr(exits, "trail_dist_r", None))
    ladder = getattr(exits, "nina_ladder", None)
    if hz is None or not 1 <= hz <= _MAX_HORIZON \
            or cost is None or cost < 0 or not _cost_ok(cost) \
            or buf is None or not 0.0 <= buf <= _MAX_R_MULT \
            or frac is None or not 0.0 <= frac <= 1.0 \
            or pmr is None or not 0.0 <= pmr <= _MAX_R_MULT \
            or trig is None or not 0.0 <= trig <= _MAX_R_MULT \
            or dist is None or not 0.0 <= dist <= _MAX_R_MULT \
            or not isinstance(ladder, bool):
        return None
    return ExitConfig(horizon=hz, cost=cost, stop_buffer_atr=buf,
                      partial_frac=frac, partial_min_r=pmr,
                      trail_trigger_r=trig, trail_dist_r=dist,
                      nina_ladder=ladder)


def _simulate_signal_v2_ladder(df: pd.DataFrame, sig: GoldenSignal,
                               exits: ExitConfig,
                               arrs=None, index=None) -> Outcome | None:
    """``simulate_signal_v2`` with the shared S1 Nina ladder (opt-in).

    Same entry (next bar's open — the actual fill), same buffered stop,
    same cost, same 72-bar horizon, same stop-first ordering as v2.
    What changes is only the exit shape: TP1 banks 50% at the first
    pool/structure, TP2 banks 25% at the next structure at least 1.0R
    beyond TP1, and the last 25% is an open runner on v2's trail
    (``trail_trigger_r`` / ``trail_dist_r`` from the same config).

    Fill-R re-measurement (S1 ``assess_r_floor``, on the actual fill):
    the trade is refused when no target ahead clears the 1.50R floor,
    and TP1 moves to the first clearing target when the nearest pool
    sits below it.  When no target lies ahead at all the floor cannot
    be measured — per the S1 contract the gate refuses only what it
    can measure, so the trade proceeds on the plain R-rung ladder
    ``declare_ladder`` builds when no structural targets exist
    (TP1 at the net 1.50R rung — 1.50R plus cost —
    TP2/runner +1.0R steps).  Refusals are visible as ``None``
    outcomes, so a re-validation can count them.
    """
    if arrs is None:
        snap = _frame_snapshot(df)
        if snap is None:
            return None
        arrs, index = snap
    exits = _exits_plain(exits)
    if exits is None:
        return None
    head = _signal_head(df, sig, exits.horizon, arrs, index)
    if head is None:
        return None
    (open_, high, low, close, valid), t, d, entry, inv, last, \
        stamp, gap_ok = head
    buffer, atr = _atr_measured(sig, exits.stop_buffer_atr)
    if buffer is None:
        return None  # corrupt ATR: no silent zero buffer
    stop0 = inv - d * buffer
    if stop0 <= 0:
        return None  # buffered stop at/below zero is not a price
    risk = (entry - stop0) * d
    if not _risk_ok(risk, entry) or not _friction_ok(exits.cost, risk):
        return None
    targets = _targets(sig, entry, d)
    if targets is None:
        return None  # corrupt/behind target: refuse, never re-plan

    # R on the actual fill: refuse when the fill collapses R below the
    # floor, plan to the first clearing target when the nearest pool is
    # sub-floor.  (1.50R is the hot-scalp conservative fallback, NOT a
    # Nina number — see live/shared_mechanisms.R_FLOOR_NOTE.)  The
    # floor is NET: the round-trip cost is the spread term, so a
    # 1.50R-gross target that nets 1.455R does not clear it.
    floor = assess_r_floor(entry_fill=entry, stop=stop0, direction=d,
                           targets=targets, spread=exits.cost)
    if floor["decision"] == "refuse":
        return None
    planned_tp1 = floor["planned_target"]
    if planned_tp1 is None:
        # No target ahead: the floor cannot be measured, and the S1
        # contract refuses only what it can measure — proceed on the
        # plain R-rung ladder, TP1 at the NET floor rung
        # (1.50R + cost; a gross-1.50R rung nets below the floor).
        ladder = declare_ladder(entry=entry, stop=stop0, direction=d,
                                targets=[], spread=exits.cost)
    else:
        # The S1 ladder, declared on the floor-planned TP1: TP1 is the
        # first target at/above it, TP2 the next structure >= 1.0R
        # beyond TP1 (else the next R rung), the runner the next beyond
        # TP2 (else the next R rung).  Fractions are the desk's
        # standing 50/25/25.
        ahead = [p for p in targets
                 if (p - entry) * d >= (planned_tp1 - entry) * d]
        ladder = declare_ladder(entry=entry, stop=stop0, direction=d,
                                targets=ahead, spread=exits.cost)
    if ladder.tp1 is not None and \
            ((ladder.tp1 - entry) * d - exits.cost) / risk \
            < R_FLOOR - 1e-9:
        return None  # declared TP1 must clear the floor NET on the fill
    if ladder.tp1 is None or ladder.tp2 is None:
        return None
    tp1, tp2 = float(ladder.tp1), float(ladder.tp2)
    frac1 = float(ladder.legs[0]["fraction"])
    frac2 = float(ladder.legs[1]["fraction"])

    r_banked = 0.0
    rest_frac = 1.0
    tp1_done = tp2_done = False
    wicked = False
    best_r = 0.0
    trail_level: float | None = None
    exit_price, exit_idx, reason = float(close[last]), last, "timeout"

    for k in range(t + 1, last + 1):
        if not valid[k] or not _walk_bar_ok(open_, close, gap_ok, k):
            return None  # corrupt/hole/discontinuity bar: unmeasured
        # did price cross the raw invalidation this bar? (fact, recorded
        # regardless of what the buffered stop does with it)
        if (d == 1 and low[k] < inv) or (d == -1 and high[k] > inv):
            wicked = True
        # 1. stops first (conservative, as Phase 1): buffered structural
        #    stop, tightened by any trailing level set from bars < k.
        active_stop = stop0
        stop_is_trail = False
        if trail_level is not None and (
                (d == 1 and trail_level > active_stop)
                or (d == -1 and trail_level < active_stop)):
            active_stop, stop_is_trail = trail_level, True
        stop_hit = low[k] <= active_stop if d == 1 else high[k] >= active_stop
        if stop_hit:
            # gapped through the stop: take the open, else the stop level
            exit_price = (min(open_[k], active_stop) if d == 1
                          else max(open_[k], active_stop))
            exit_idx = k
            reason = "trail" if stop_is_trail else "stop"
            break
        # 2. TP1 bank (50%), then TP2 bank (25%) — a bar that gaps
        #    through both levels banks both, in order.
        if not tp1_done:
            crossed = high[k] >= tp1 if d == 1 else low[k] <= tp1
            if crossed:
                fill = tp1
                if (d == 1 and open_[k] > tp1) or \
                        (d == -1 and open_[k] < tp1):
                    fill = open_[k]  # gapped through: take the open
                r_banked += frac1 * d * (fill - entry) / risk
                rest_frac -= frac1
                tp1_done = True
        if tp1_done and not tp2_done:
            crossed = high[k] >= tp2 if d == 1 else low[k] <= tp2
            if crossed:
                fill = tp2
                if (d == 1 and open_[k] > tp2) or \
                        (d == -1 and open_[k] < tp2):
                    fill = open_[k]  # gapped through: take the open
                r_banked += frac2 * d * (fill - entry) / risk
                rest_frac -= frac2
                tp2_done = True
        # 3. update best excursion / trailing level for the NEXT bar —
        #    the runner (and any unbanked TP2 leg) rides this trail.
        fav = high[k] if d == 1 else low[k]
        best_r = max(best_r, d * (fav - entry) / risk)
        if best_r >= exits.trail_trigger_r:
            lvl = entry + d * (best_r - exits.trail_dist_r) * risk
            if trail_level is None or (d == 1 and lvl > trail_level) or \
                    (d == -1 and lvl < trail_level):
                trail_level = lvl
    else:
        if last < t + exits.horizon:
            return None  # truncated horizon: unmeasured, not timeout
        exit_price, exit_idx, reason = float(close[last]), last, "timeout"

    # Each banked leg is an extra exit: half the round-trip cost on
    # the banked fraction, on top of the base round trip.
    banked_frac = (frac1 if tp1_done else 0.0) \
        + (frac2 if tp2_done else 0.0)
    precharged = exits.cost * (1.0 + 0.5 * banked_frac)
    r_gross = r_banked + rest_frac * d * (exit_price - entry) / risk
    r_net = r_gross - precharged / risk
    if not math.isfinite(r_net) or abs(r_net) > _MAX_R_MULT:
        return None
    return Outcome(
        signal=_snapshot_signal(sig, t, d, inv, targets, atr=atr,
                                stamp=stamp),
                   entry_index=t + 1, exit_index=exit_idx,
                   exit_reason=reason, r_net=float(r_net),
                   hold_bars=exit_idx - t, partial_taken=tp1_done,
                   wicked_inv=wicked, ladder=True,
                   tp1_taken=tp1_done, tp2_taken=tp2_done,
                   tp1_price=tp1, tp2_price=tp2,
                   r_gross=float(r_gross), r_risk_usd=float(risk),
                   precharged_spread_usd=float(precharged))


def simulate_signal_v2(df: pd.DataFrame, sig: GoldenSignal,
                       exits: ExitConfig | None = None) -> Outcome | None:
    snap = _frame_snapshot(df)
    exits = _exits_plain(exits)
    if exits is None or snap is None:
        return None
    arrs, index = snap
    if exits.nina_ladder:
        return _simulate_signal_v2_ladder(df, sig, exits, arrs, index)
    head = _signal_head(df, sig, exits.horizon, arrs, index)
    if head is None:
        return None
    (open_, high, low, close, valid), t, d, entry, inv, last, \
        stamp, gap_ok = head
    buffer, atr = _atr_measured(sig, exits.stop_buffer_atr)
    if buffer is None:
        return None  # corrupt ATR: no silent zero buffer
    stop0 = inv - d * buffer
    if stop0 <= 0:
        return None  # buffered stop at/below zero is not a price
    risk = (entry - stop0) * d
    if not _risk_ok(risk, entry) or not _friction_ok(exits.cost, risk):
        return None
    targets = _targets(sig, entry, d)
    if targets is None:
        return None  # corrupt/behind target: refuse, never re-plan

    # partial target: nearest pool ahead at least partial_min_r away
    partial_price: float | None = None
    ahead = sorted((p for p in targets
                    if (p - entry) * d >= exits.partial_min_r * risk),
                   key=lambda p: abs(p - entry))
    if ahead and exits.partial_frac > 0:
        partial_price = float(ahead[0])

    r_banked = 0.0
    rest_frac = 1.0
    partial_done = False
    wicked = False
    best_r = 0.0
    trail_level: float | None = None
    exit_price, exit_idx, reason = float(close[last]), last, "timeout"

    for k in range(t + 1, last + 1):
        if not valid[k] or not _walk_bar_ok(open_, close, gap_ok, k):
            return None  # corrupt/hole/discontinuity bar: unmeasured
        # did price cross the raw invalidation this bar? (fact, recorded
        # regardless of what the buffered stop does with it)
        if (d == 1 and low[k] < inv) or (d == -1 and high[k] > inv):
            wicked = True
        # 1. stops first (conservative, as Phase 1): buffered structural
        #    stop, tightened by any trailing level set from bars < k.
        active_stop = stop0
        stop_is_trail = False
        if trail_level is not None:
            if (d == 1 and trail_level > active_stop) or \
                    (d == -1 and trail_level < active_stop):
                active_stop, stop_is_trail = trail_level, True
        stop_hit = low[k] <= active_stop if d == 1 else high[k] >= active_stop
        if stop_hit:
            if d == 1:
                exit_price = active_stop if open_[k] > active_stop else open_[k]
            else:
                exit_price = active_stop if open_[k] < active_stop else open_[k]
            exit_idx = k
            reason = "trail" if stop_is_trail else "stop"
            break
        # 2. partial bank at the first liquidity pool
        if not partial_done and partial_price is not None:
            crossed = high[k] >= partial_price if d == 1 else low[k] <= partial_price
            if crossed:
                fill = partial_price
                if (d == 1 and open_[k] > partial_price) or \
                        (d == -1 and open_[k] < partial_price):
                    fill = open_[k]  # gapped through: take the open
                r_banked += exits.partial_frac * d * (fill - entry) / risk
                rest_frac -= exits.partial_frac
                partial_done = True
                if rest_frac <= 0:
                    # partial_frac=1 banked the whole position:
                    # flat here — the book frees at this bar, not
                    # at the horizon
                    exit_price, exit_idx, reason = fill, k, "partial"
                    break
        # 3. update best excursion / trailing level for the NEXT bar
        fav = high[k] if d == 1 else low[k]
        best_r = max(best_r, d * (fav - entry) / risk)
        if best_r >= exits.trail_trigger_r:
            lvl = entry + d * (best_r - exits.trail_dist_r) * risk
            if trail_level is None or (d == 1 and lvl > trail_level) or \
                    (d == -1 and lvl < trail_level):
                trail_level = lvl
    else:
        if last < t + exits.horizon:
            return None  # truncated horizon: unmeasured, not timeout
        exit_price, exit_idx, reason = float(close[last]), last, "timeout"

    banked_frac = exits.partial_frac if partial_done else 0.0
    precharged = exits.cost * (1.0 + 0.5 * banked_frac)
    r_gross = r_banked + rest_frac * d * (exit_price - entry) / risk
    r_net = r_gross - precharged / risk
    if not math.isfinite(r_net) or abs(r_net) > _MAX_R_MULT:
        return None
    return Outcome(
        signal=_snapshot_signal(sig, t, d, inv, targets, atr=atr,
                                stamp=stamp),
                   entry_index=t + 1, exit_index=exit_idx,
                   exit_reason=reason, r_net=float(r_net),
                   hold_bars=exit_idx - t, partial_taken=partial_done,
                   wicked_inv=wicked,
                   r_gross=float(r_gross), r_risk_usd=float(risk),
                   precharged_spread_usd=float(precharged))


# ----------------------------------------------------------------- metrics
_MISSING = object()


def _outcome_plain(o) -> dict:
    """Every outcome/signal field read ONCE into plain values.

    A flipping r_net/score property was read for the dedupe key
    and again for the metrics, minting the second value (bt7a);
    all geometry/metric decisions use this snapshot."""
    sig = getattr(o, "signal", None)
    direction = getattr(sig, "direction", _MISSING) \
        if sig is not None else _MISSING
    score = getattr(sig, "score", _MISSING) \
        if sig is not None else _MISSING
    kind = getattr(sig, "kind", _MISSING) \
        if sig is not None else _MISSING
    reason = getattr(o, "exit_reason", _MISSING)
    entry = getattr(o, "entry_index", _MISSING)
    exit_idx = getattr(o, "exit_index", _MISSING)
    flags = {}
    for flag in ("partial_taken", "wicked_inv", "ladder",
                 "tp1_taken", "tp2_taken"):
        flags[flag] = getattr(o, flag, _MISSING)
    return {
        "has_sig": sig is not None,
        "idx": _int_ok(getattr(sig, "index", None))
        if sig is not None else None,
        "direction": _int_ok(direction)
        if direction is not _MISSING else None,
        "has_direction": direction is not _MISSING,
        "score": _fin(score) if score is not _MISSING else None,
        "has_score": score is not _MISSING,
        "kind": _plain_str(kind) if kind is not _MISSING else None,
        "has_kind": kind is not _MISSING,
        "entry": _int_ok(entry) if entry is not _MISSING else None,
        "has_entry": entry is not _MISSING,
        "exit": _int_ok(exit_idx)
        if exit_idx is not _MISSING else None,
        "has_exit": exit_idx is not _MISSING,
        "reason": _plain_str(reason)
        if reason is not _MISSING else None,
        "has_reason": reason is not _MISSING,
        "r": _fin(getattr(o, "r_net", None)),
        "hold": _fin(getattr(o, "hold_bars", None)),
        "flags": flags,
        "tp1_price": getattr(o, "tp1_price", None),
        "tp2_price": getattr(o, "tp2_price", None),
        "r_gross": _fin(getattr(o, "r_gross", None)),
        "r_risk_usd": _fin(getattr(o, "r_risk_usd", None)),
        "precharged_spread_usd": _fin(
            getattr(o, "precharged_spread_usd", None)),
    }


def _plain_geometry(p: dict) -> bool:
    """Signal/entry/exit ordering and declared vocabulary, on
    the plain snapshot: 0 <= signal < entry <= exit (entry ON
    the signal bar is lookahead geometry), direction exactly
    +/-1, score in the detector's 0-100 domain, hold within
    the measurable bound, TP flags coherent with the ladder.
    Bare R rows (no indices) stay measurable for slice callers
    that only carry r_net."""
    if p["has_reason"] and p["reason"] not in (
            "target", "stop", "timeout", "trail", "partial"):
        return False  # forged/respelled exit vocabulary
    # Exit-reason/R geometry (bt11b, family parity): a stop exit
    # at +5R / target exit at -5R is no simulator outcome here;
    # banked-leg slack mirrors summarize_family (stop <= +0.5R
    # after a partial, target/partial >= -1R after costs).
    if p["r"] is not None and (
            (p["reason"] == "stop" and p["r"] > 0.5)
            or (p["reason"] in ("target", "partial")
                and p["r"] < -1.0)):
        return False
    for value in p["flags"].values():
        if value is not _MISSING and not isinstance(value, bool):
            return False
    if p["has_direction"] and p["direction"] not in (1, -1):
        return False
    if p["has_score"] and (p["score"] is None
                           or not 0.0 <= p["score"] <= 100.0):
        return False
    if p["has_kind"] and p["kind"] is None:
        return False
    idx, entry, exit_idx = p["idx"], p["entry"], p["exit"]
    if (p["has_sig"] and idx is None) \
            or (p["has_entry"] and entry is None) \
            or (p["has_exit"] and exit_idx is None) \
            or (idx is not None and idx < 0) \
            or (entry is not None and entry < 0) \
            or (idx is not None and entry is not None
                and entry <= idx) \
            or (entry is not None and exit_idx is not None
                and exit_idx < entry) \
            or (idx is not None and exit_idx is not None
                and (exit_idx < idx
                     or exit_idx - idx > MAX_HOLD_BARS)):
        return False
    ladder = p["flags"]["ladder"] is True
    tp1 = p["flags"]["tp1_taken"] is True
    tp2 = p["flags"]["tp2_taken"] is True
    if (tp2 and not tp1) or ((tp1 or tp2) and not ladder):
        return False
    if ladder:
        if _pos(p["tp1_price"]) is None \
                or _pos(p["tp2_price"]) is None:
            return False
        partial = p["flags"]["partial_taken"]
        if partial is not _MISSING and partial is not tp1:
            return False
    elif p["tp1_price"] is not None or p["tp2_price"] is not None:
        return False  # TP prices without the ladder that declared them
    return True


def _geometry_ok(o) -> bool:
    return _plain_geometry(_outcome_plain(o))


# A single trade's R is bounded by its geometry (target/stop
# distances on real prices); 1e308 R overflowed equity/Sharpe into
# inf/nan.  Beyond this bound the row is corrupt, not a trade.
MAX_ABS_R = 1e6
MAX_HOLD_BARS = 1e6


_EPS_R = 1e-9


def _plain_key(p: dict):
    """Identity of a trade for dedupe (bt10b): signal+entry bars.
    An equal copy is the same trade listed twice, and so is a
    copy with R/score/exit tweaked — tweaking R on the same
    signal minted a second sample from one trade.  Bare rows
    (no signal) key on R alone, as in mtf12._summarize."""
    if p["idx"] is not None and p["entry"] is not None:
        return ("id", p["idx"], p["entry"])
    return ("bare", p["r"])


def _plain_sig(p: dict):
    """Conflict signature: copies of one identity that disagree
    on outcome facts are unmeasured, never cherry-picked by
    list order (bt10b)."""
    return (p["exit"], p["r"], p["score"], p["direction"],
            p["reason"], p["kind"],
            tuple(p["flags"][k] for k in sorted(p["flags"])),
            _pos(p["tp1_price"]), _pos(p["tp2_price"]),
            p["r_gross"], p["r_risk_usd"],
            p["precharged_spread_usd"])


def _outcome_key(o):
    return _plain_key(_outcome_plain(o))


def _measurable(outcomes) -> list[tuple[float, float | None]]:
    """(r_net, hold_bars|None) for outcomes with a bounded finite R
    — corrupt outcomes never poison the aggregates (and never
    crash them).  Aliased AND equal-copy outcomes count once.
    Hold is derived from signal->exit geometry when carried (a
    forged hold_bars=99999 read as avg_hold); bare R rows keep a
    bounded declared hold.  Rows sort chronologically by exit so
    drawdown follows trade order, not list order."""
    out = []
    seen_ids: set = set()
    by_key: dict = {}
    conflicted: set = set()
    for o in _plain_outcomes(outcomes):
        if id(o) in seen_ids:
            continue
        seen_ids.add(id(o))
        p = _outcome_plain(o)
        r = p["r"]
        if r is None or abs(r) > MAX_ABS_R or not _plain_geometry(p):
            continue       # junk never registers dedupe (bt10b)
        key = _plain_key(p)
        if key in by_key:
            if by_key[key] != _plain_sig(p):
                conflicted.add(key)
            continue
        by_key[key] = _plain_sig(p)
        idx, exit_idx = p["idx"], p["exit"]
        if idx is not None and exit_idx is not None:
            hold = float(exit_idx - idx)
            order = (exit_idx, idx)
        else:
            declared = p["hold"]
            hold = declared if declared is not None \
                and 0 <= declared <= MAX_HOLD_BARS else None
            order = (float("inf"), len(out))
        out.append((key, order, r, hold))
    out = [(order, r, hold) for key, order, r, hold in out
           if key not in conflicted]
    out.sort(key=lambda row: row[0])
    return [(r, hold) for _order, r, hold in out]


def _pf(rs: np.ndarray) -> float:
    wins = rs[rs > _EPS_R]
    losses = rs[rs < -_EPS_R]
    if len(losses):
        return float(wins.sum() / abs(losses.sum()))
    return float("inf") if len(wins) else 0.0


def book_metrics(outcomes: list[Outcome], years: float) -> dict:
    empty = {"trades": 0, "win_rate": 0.0, "pf": 0.0, "return_pct": 0.0,
             "max_dd_pct": 0.0, "sharpe": 0.0, "avg_r": 0.0,
             "avg_hold": 0.0}
    rows = _measurable(outcomes)
    if not rows:
        return empty
    rs = np.array([r for r, _ in rows])
    # Equity factor floored at zero: a trade worse than -100R at 1%
    # risk wipes the account (return -100%, drawdown 100%) — it does
    # not flip the equity curve negative and keep compounding.
    # Log-space curve: cumprod overflowed to inf (then inf/inf=nan
    # drawdown) on long winning books; return is capped finite.
    factors = np.maximum(0.0, 1.0 + RISK_PCT * rs)
    with np.errstate(divide="ignore"):
        log_curve = np.concatenate(
            [[0.0], np.cumsum(np.log(factors))])
    log_peak = np.maximum.accumulate(log_curve)
    dd = 1.0 - np.exp(np.minimum(0.0, log_curve - log_peak))
    final_log = float(log_curve[-1])
    return_pct = -100.0 if final_log == -math.inf else float(
        min(math.expm1(min(final_log, 30.0)) * 100.0, 1e15))
    yrs = _fin(years)
    # bounded span: epsilon years minted Sharpe 3e6, absurd years
    # are not a backtest window either — Sharpe reads absent (0)
    tpy = len(rs) / yrs if yrs is not None \
        and 1.0 / 366.0 <= yrs <= 200.0 else 0.0
    std = float(rs.std(ddof=1)) if len(rs) > 1 else 0.0
    # Epsilon variance is dust, not consistency: 1R +/- 1e-12
    # minted Sharpe 6e12 (bt10b).  Below the floor, and beyond
    # any reportable magnitude, Sharpe reads absent (0).
    sharpe = float(rs.mean() / std * math.sqrt(tpy)) \
        if std > 1e-6 * max(1.0, abs(float(rs.mean()))) \
        and tpy > 0 else 0.0
    if not math.isfinite(sharpe) or abs(sharpe) > 1e6:
        sharpe = 0.0
    holds = [h for _, h in rows if h is not None]
    return {
        "trades": int(len(rs)),
        "win_rate": float(np.mean(rs > _EPS_R) * 100.0),
        "pf": _pf(rs),
        "return_pct": return_pct,
        "max_dd_pct": float(dd.max() * 100.0),
        "sharpe": sharpe,
        "avg_r": float(rs.mean()),
        "avg_hold": float(np.mean(holds)) if holds else 0.0,
    }


def _plain_outcome_copy(o, p: dict) -> Outcome:
    """Plain Outcome frozen at the values admission judged.

    build_book returned the caller's objects, so a flipping
    r_net/score property admitted at 1.0R/70 minted 999R in the
    book_metrics call that followed (bt8a).  The copy carries
    the plain snapshot geometry plus the signal facts read once
    through _snapshot_signal, with score/kind/direction/index
    pinned to the judged plain values."""
    sig = getattr(o, "signal", None)
    inv = _pos(getattr(sig, "invalidation", None)) if sig else None
    targets = _targets(sig) if sig is not None else []
    snap = _snapshot_signal(
        sig, p["idx"], p["direction"], inv or 0.0,
        targets or [])
    snap.score = p["score"]
    snap.kind = p["kind"] or ""
    flags = p["flags"]
    return Outcome(
        signal=snap, entry_index=p["entry"], exit_index=p["exit"],
        exit_reason=p["reason"], r_net=p["r"],
        # Declared hold preserved (metrics re-derive it from
        # geometry when present); absent reads signal->exit.
        hold_bars=int(p["hold"]) if p["hold"] is not None
        and 0 <= p["hold"] <= MAX_HOLD_BARS
        else p["exit"] - p["idx"],
        partial_taken=flags["partial_taken"] is True,
        wicked_inv=flags["wicked_inv"] is True,
        ladder=flags["ladder"] is True,
        tp1_taken=flags["tp1_taken"] is True,
        tp2_taken=flags["tp2_taken"] is True,
        tp1_price=_pos(p["tp1_price"]),
        tp2_price=_pos(p["tp2_price"]),
        r_gross=p["r_gross"], r_risk_usd=p["r_risk_usd"],
        precharged_spread_usd=p["precharged_spread_usd"])


def build_book(outcomes: list[Outcome], threshold: float) -> list[Outcome]:
    """Greedy sequential book: one position at a time.

    A NaN threshold admitted every signal (``score < nan`` is False)
    and a NaN score passed every threshold the same way — both read
    absent now.  Outcomes whose exit precedes their signal are not
    trades and never enter the book."""
    th = _fin(threshold)
    if th is None:
        return []
    usable = []
    seen_ids: set = set()
    by_key: dict = {}
    conflicted: set = set()
    for o in _plain_outcomes(outcomes):
        if id(o) in seen_ids:
            continue
        seen_ids.add(id(o))
        p = _outcome_plain(o)
        idx, score = p["idx"], p["score"]
        exit_idx, r_net = p["exit"], p["r"]
        if idx is None or idx < 0 or score is None \
                or exit_idx is None or exit_idx <= idx \
                or r_net is None or abs(r_net) > MAX_ABS_R \
                or not _plain_geometry(p):
            continue       # junk never registers dedupe (bt10b)
        key = _plain_key(p)
        if key in by_key:
            if by_key[key] != _plain_sig(p):
                conflicted.add(key)
            continue
        by_key[key] = _plain_sig(p)
        usable.append((key, idx, score, exit_idx,
                       _plain_outcome_copy(o, p)))
    usable = [(idx, score, exit_idx, o)
              for key, idx, score, exit_idx, o in usable
              if key not in conflicted]
    book: list[Outcome] = []
    free_from = -1
    for idx, score, exit_idx, o in sorted(usable, key=lambda x: x[0]):
        if score < th or idx < free_from:
            continue
        book.append(o)
        free_from = exit_idx
    return book


def _check_run_frame(df, primary_threshold, thresholds=()):
    """Named refusal for frames a backtest cannot honestly run on:
    no clock, an unsorted/duplicated clock (span and signal indices
    would lie), or a degenerate threshold.  Returns the span years."""
    if type(df) is not pd.DataFrame or len(df) < 2 \
            or type(df.index) is not pd.DatetimeIndex \
            or df.index.isna().any() \
            or not df.index.is_monotonic_increasing \
            or df.index.has_duplicates \
            or (df.index.tz is not None
                and not plain_tz(df.index.tz)):
        raise ValueError(
            "backtest frame needs >=2 bars on a sorted, deduplicated "
            "DatetimeIndex")
    # A frame with no usable OHLC (missing/respelled columns,
    # dtype dress, all-NaN/inf/epsilon bars) or only future bars
    # is not a zero-signal measurement — it is no measurement,
    # and reporting it as one dressed junk as a result (bt8a).
    arrs = _frame_arrays(df)
    if arrs is None or not arrs[4].any():
        raise ValueError(
            "backtest frame carries no usable OHLC bars")
    now = pd.Timestamp.now(tz="UTC")
    if df.index.tz is None:
        now = now.tz_localize(None)
    if df.index[-1] > now:
        raise ValueError(
            "backtest frame carries future bars — not history")
    plain_thresholds = _plain_items(thresholds)
    primary = _fin(primary_threshold)
    if plain_thresholds is None or primary is None or any(
            _fin(t) is None for t in plain_thresholds):
        raise ValueError("backtest thresholds must be finite numbers")
    # Plain, deduplicated thresholds: a lying container/threshold
    # read once, and 60 beside 60.0 is one book, not two.
    deduped = tuple(dict.fromkeys(_fin(t) for t in plain_thresholds))
    span_days = (df.index[-1] - df.index[0]).total_seconds() / 86400.0
    return span_days / 365.25, primary, deduped


@dataclass
class BacktestResult:
    bars: int
    start: str
    end: str
    years: float
    n_signals: int
    books: dict[float, dict] = field(default_factory=dict)
    bands: list[dict] = field(default_factory=list)
    primary_threshold: float = 60.0


BANDS = [(35.0, 50.0), (50.0, 60.0), (60.0, 75.0), (75.0, 101.0)]


def run_backtest(df: pd.DataFrame, primary_threshold: float = 60.0,
                 thresholds: tuple[float, ...] = (50.0, 60.0, 70.0)
                 ) -> BacktestResult:
    years, primary_threshold, thresholds = _check_run_frame(
        df, primary_threshold, thresholds)
    # Snapshot: caller mutation between the frame check and the
    # simulate walk must not re-price the measurement (bt8a);
    # under CoW the copy keeps the checked values.
    df = df.copy(deep=True)
    reader = MarketReader()
    states = reader.read(df)
    detector = GoldenSwingDetector(
        DetectorConfig(emit_floor=35.0, golden_threshold=primary_threshold))
    signals = detector.scan(states)

    outcomes: list[Outcome] = []
    for sig in signals:
        o = simulate_signal(df, sig)
        if o is not None:
            outcomes.append(o)

    books = {}
    for th in thresholds:
        books[th] = book_metrics(build_book(outcomes, th), years)
    if primary_threshold not in books:
        books[primary_threshold] = book_metrics(
            build_book(outcomes, primary_threshold), years)

    bands: list[dict] = []
    for lo_b, hi_b in BANDS:
        sub = []
        for o in outcomes:
            score = _fin(o.signal.score)
            if score is not None and lo_b <= score < hi_b:
                sub.append(o)
        bands.append({"lo": lo_b, "hi": hi_b, **slice_stats(sub)})

    return BacktestResult(
        bars=len(df), start=str(df.index[0]), end=str(df.index[-1]),
        years=years, n_signals=len(outcomes), books=books, bands=bands,
        primary_threshold=primary_threshold,
    )


# ------------------------------------------------------------------ report

# ------------------------------------------------------ report validation
# A report is a claim about a measured book: impossible metrics
# (win% > 100, PF sign disagreeing with avg R, subsets larger
# than the evaluated signals, injected start/end strings) are
# forged, never printed (bt7a).  Fields are read once into a
# plain result copy; rendering only ever sees that copy.

def _plain_dict(x) -> dict | None:
    if not isinstance(x, dict):
        return None
    out = {}
    for k in dict.__iter__(x):
        key = _plain_str(k)
        if key is None:
            return None
        out[key] = dict.__getitem__(x, k)
    return out


def _pf_value(pf) -> float | None:
    """PF as a plain float: inf only when the STORED float is
    inf — Decimal('Infinity') and a float subclass whose __eq__
    claims inf over a stored 0.1 are dress, not a no-loss book
    (bt12b)."""
    if isinstance(pf, float) and math.isinf(float.__float__(pf)):
        return float("inf") if float.__float__(pf) > 0 else None
    return _fin(pf)


def _pf_coherent(n: int, win_rate: float, avg_r: float, pf) -> bool:
    if _pf_value(pf) == float("inf"):
        # All-win, or wins beside exactly-zero-R trades; epsilon
        # avg R is zero-R dressing, not a winning book (bt10b).
        return n > 0 and win_rate > 0.0 and avg_r > _EPS_R
    pf_f = _fin(pf)
    if pf_f is None or pf_f < 0:
        return False
    if n == 0:
        return pf_f == 0.0 and win_rate == 0.0 and avg_r == 0.0
    wins = win_rate * n / 100.0
    if abs(wins - round(wins)) > 1e-6:
        return False
    if win_rate == 100.0:
        return False  # all-win PF is inf, never finite
    if win_rate == 0.0:
        return pf_f == 0.0 and avg_r <= 0
    # PF above/below 1 is exactly the sign of total R.
    tol = 1e-9 * max(1.0, abs(avg_r))
    if not ((pf_f > 1.0 and avg_r > tol)
            or (pf_f < 1.0 and avg_r < -tol)
            or (pf_f == 1.0 and abs(avg_r) <= tol)):
        return False
    wins_i = round(wins)
    if pf_f == 1.0:
        # Gross win == gross loss, each win > epsilon (bt11b).
        return wins_i > 0 and n - wins_i > 0
    if pf_f == 0.0:
        return avg_r < 0
    # Gross geometry (bt9b): PF a hair above 1 on a huge avg R
    # implies gross wins beyond wins x MAX_ABS_R.  Epsilon gross
    # (bt11b): PF 1e12 on +5R implies a gross loss of 5e-12R —
    # no loss trade exists, PF would be inf; each win > _EPS_R
    # and at least one loss < -_EPS_R.
    total = avg_r * n
    gross_loss = abs(total) / abs(pf_f - 1.0)
    return pf_f * gross_loss <= wins_i * MAX_ABS_R * (1 + 1e-6) \
        and gross_loss <= (n - wins_i) * MAX_ABS_R * (1 + 1e-6) \
        and pf_f * gross_loss > wins_i * _EPS_R \
        and gross_loss > _EPS_R


def _book_geometry_ok(count, win_rate, pf, avg_r, return_pct,
                      max_dd_pct, sharpe) -> bool:
    """DD/return/Sharpe bounds implied by PF/win/avg (bt11b).

    Present fields only (None = absent, partial books stay
    measurable): gross win/loss follow from PF and total R.
    Drawdown is at least the largest implied loss's equity drop
    and at most the whole gross loss concentrated in one trade;
    return is at least the concentrated-extremes product (log
    concavity: one big win, one big loss, rest epsilon/zero);
    Sharpe is bounded by the minimum std the win/loss groups
    imply and by book_metrics' std floor, at the maximum
    trades-per-year its years floor allows.  PF 1 leaves gross
    magnitude free, so only the Sharpe floor bound applies."""
    if not count or count < 1:
        return True
    pf_inf = _pf_value(pf) == float("inf")
    pf_f = None if pf_inf else _fin(pf)
    if sharpe is not None and avg_r is not None and sharpe != 0.0:
        floor = 1e-6 * max(1.0, abs(avg_r))
        if abs(sharpe) > abs(avg_r) / floor \
                * math.sqrt(366.0 * count) * (1 + 1e-6):
            return False    # epsilon avg minting Sharpe
    if win_rate is None or avg_r is None or pf is None \
            or (not pf_inf and pf_f is None):
        return True
    wins = round(win_rate * count / 100.0)
    neg = count - wins
    total = avg_r * count
    if pf_inf:
        gross_win, gross_loss = total, 0.0
    elif pf_f == 0.0:
        gross_win, gross_loss = 0.0, -total
    elif pf_f == 1.0:
        return True         # gross magnitude unconstrained
    else:
        gross_loss = abs(total) / abs(pf_f - 1.0)
        gross_win = pf_f * gross_loss
    tol = 1e-6
    if max_dd_pct is not None and neg > 0 and gross_loss > 0:
        dd_lo = min(100.0, gross_loss / neg)
        dd_hi = min(100.0, gross_loss)
        if max_dd_pct < dd_lo * (1 - tol) - tol \
                or max_dd_pct > dd_hi * (1 + tol) + tol:
            return False
    if return_pct is not None:
        # Concentrated extremes minimize the equity product.
        win_conc = max(0.0, gross_win - max(0, wins - 1) * _EPS_R) \
            if wins else 0.0
        loss_conc = max(0.0, gross_loss
                        - max(0, neg - 1) * _EPS_R) if neg else 0.0
        factor = (1.0 + RISK_PCT * win_conc) \
            * max(0.0, 1.0 - RISK_PCT * loss_conc)
        ret_lo = (factor - 1.0) * 100.0
        if return_pct < ret_lo - tol * max(1.0, abs(ret_lo)):
            return False
        if pf_f == 0.0 and max_dd_pct is not None and abs(
                max_dd_pct + return_pct) > tol * max(
                    1.0, abs(return_pct)):
            return False    # no wins: DD is exactly -return
    if sharpe is not None and sharpe != 0.0 and count >= 2:
        a = gross_win / wins if wins else 0.0
        b = gross_loss / neg if neg else 0.0
        pop_var = (wins * (a - avg_r) ** 2
                   + neg * (b + avg_r) ** 2) / count
        std_min = math.sqrt(pop_var * count / (count - 1))
        if std_min > 0 and abs(sharpe) > abs(avg_r) / std_min \
                * math.sqrt(366.0 * count) * (1 + tol):
            return False
    return True


def _check_book_dict(b, cap: int, hold_cap: float = MAX_HOLD_BARS) -> dict:
    plain = _plain_dict(b)
    keys = {"trades", "win_rate", "pf", "return_pct", "max_dd_pct",
            "sharpe", "avg_r", "avg_hold"}
    if plain is None or set(plain) != keys:
        raise ValueError("backtest report book forged")
    trades = _int_ok(plain["trades"])
    vals = {k: _fin(plain[k]) for k in keys - {"trades", "pf"}}
    if trades is None or not 0 <= trades <= cap \
            or any(v is None for v in vals.values()) \
            or not 0.0 <= vals["win_rate"] <= 100.0 \
            or not -100.0 <= vals["return_pct"] <= 1e15 \
            or not 0.0 <= vals["max_dd_pct"] <= 100.0 \
            or abs(vals["avg_r"]) > MAX_ABS_R \
            or not 0.0 <= vals["avg_hold"] <= hold_cap \
            or not _pf_coherent(trades, vals["win_rate"],
                                vals["avg_r"], plain["pf"]):
        raise ValueError("backtest report book forged")
    if trades == 0 and any(v != 0.0 for v in vals.values()):
        raise ValueError("backtest report book forged")
    if vals["win_rate"] == 100.0 and trades > 0 and (
            vals["return_pct"] <= 0 or vals["max_dd_pct"] != 0.0):
        raise ValueError("backtest report book forged")
    # Composed coherence (bt9b): Sharpe carries avg R's sign
    # (mean/std), a non-positive avg R cannot compound to a
    # positive return (log-concavity), PF inf means no negative
    # trade so no drawdown, and a wiped book drew down 100%.
    if trades > 0 and (
            (vals["sharpe"] != 0.0 and (
                trades < 2 or vals["avg_r"] == 0.0
                or (vals["sharpe"] > 0) != (vals["avg_r"] > 0)))
            or (vals["avg_r"] <= 0 and vals["return_pct"] > 0)
            or (_pf_value(plain["pf"]) == float("inf")
                and vals["max_dd_pct"] != 0.0)
            or (vals["return_pct"] == -100.0
                and vals["max_dd_pct"] != 100.0)):
        raise ValueError("backtest report book forged")
    if trades > 0:
        # Geometry no sequence produces (bt10b): Sharpe beyond
        # reportable magnitude, drawdown 0 beside losing trades
        # (finite PF below all-win), avg_hold 0 for identified
        # trades (entry after signal, exit at/after entry), and
        # return beyond the Jensen bound (geometric mean of
        # 1+1%*R factors cannot exceed their arithmetic mean).
        if abs(vals["sharpe"]) > 1e6 or vals["avg_hold"] < 1.0 \
                or (_pf_value(plain["pf"]) != float("inf")
                    and vals["win_rate"] < 100.0
                    and (_fin(plain["pf"]) or 0.0) > 0
                    and vals["max_dd_pct"] == 0.0) \
                or (vals["avg_r"] < -_EPS_R
                    and vals["max_dd_pct"] == 0.0):
            raise ValueError("backtest report book forged")
        if not _book_geometry_ok(
                trades, vals["win_rate"], plain["pf"],
                vals["avg_r"], vals["return_pct"],
                vals["max_dd_pct"], vals["sharpe"]):
            raise ValueError("backtest report book forged")
        # avg_hold is a mean of integer holds (bt11b).
        if abs(vals["avg_hold"] * trades
               - round(vals["avg_hold"] * trades)) > 1e-6:
            raise ValueError("backtest report book forged")
        mean_factor = 1.0 + RISK_PCT * vals["avg_r"]
        if mean_factor > 0:
            bound = min(math.expm1(min(
                trades * math.log(mean_factor), 30.0)) * 100.0,
                1e15)
            if vals["return_pct"] > bound + 1e-6 * max(
                    1.0, abs(bound)):
                raise ValueError("backtest report book forged")
    pf = _pf_value(plain["pf"])
    return {"trades": trades, **vals, "pf": pf}


def _check_slice_dict(sl, cap: int) -> dict:
    plain = _plain_dict(sl)
    if plain is None or set(plain) != {"n", "win_rate", "avg_r", "pf"}:
        raise ValueError("backtest report slice forged")
    n = _int_ok(plain["n"])
    win, avg = _fin(plain["win_rate"]), _fin(plain["avg_r"])
    if n is None or not 0 <= n <= cap or win is None \
            or not 0.0 <= win <= 100.0 or avg is None \
            or abs(avg) > MAX_ABS_R \
            or not _pf_coherent(n, win, avg, plain["pf"]):
        raise ValueError("backtest report slice forged")
    pf = _pf_value(plain["pf"])
    return {"n": n, "win_rate": win, "avg_r": avg, "pf": pf}


def _check_bands(bands, n_signals: int) -> list[dict]:
    items = _plain_items(bands)
    if items is None or len(items) != len(BANDS):
        raise ValueError("backtest report bands forged")
    out, total = [], 0
    for band, (lo_b, hi_b) in zip(items, BANDS):
        plain = _plain_dict(band)
        if plain is None or set(plain) != {
                "lo", "hi", "n", "win_rate", "avg_r", "pf"} \
                or _fin(plain["lo"]) != lo_b \
                or _fin(plain["hi"]) != hi_b:
            raise ValueError("backtest report bands forged")
        checked = _check_slice_dict(
            {k: plain[k] for k in ("n", "win_rate", "avg_r", "pf")},
            n_signals)
        total += checked["n"]
        out.append({"lo": lo_b, "hi": hi_b, **checked})
    if total != n_signals:
        # Bands partition every simulated signal (score >= 35
        # into 35-101): empty bands beside 100 signals forged
        # the discrimination table (bt9b).
        raise ValueError("backtest report bands forged")
    return out


def _check_result_common(r) -> dict:
    bars = _int_ok(getattr(r, "bars", None))
    start = _plain_str(getattr(r, "start", None))
    end = _plain_str(getattr(r, "end", None))
    years = _fin(getattr(r, "years", None))
    n_signals = _int_ok(getattr(r, "n_signals", None))
    primary = _fin(getattr(r, "primary_threshold", None))
    books_raw = getattr(r, "books", None)
    if bars is None or bars < 2 or n_signals is None \
            or not 0 <= n_signals <= bars or years is None \
            or not 0.0 < years <= 10000.0 or primary is None \
            or not start or not end \
            or any(ord(ch) < 32 or ch == "|" for ch in start + end) \
            or not isinstance(books_raw, dict):
        raise ValueError("backtest report result forged")
    # Start/end are bar stamps, not free text (bt9b): a
    # secret-shaped or markdown start printed verbatim, and
    # years bore no relation to the stamped span.
    try:
        start_ts = pd.Timestamp(start)
        end_ts = pd.Timestamp(end)
    except (ValueError, TypeError, OverflowError):
        raise ValueError("backtest report result forged") from None
    if pd.isna(start_ts) or pd.isna(end_ts) or end_ts <= start_ts \
            or not re.fullmatch(
                r"[0-9]{4}-[0-9]{2}-[0-9]{2}([ T][0-9:.+-]+)?",
                start) \
            or not re.fullmatch(
                r"[0-9]{4}-[0-9]{2}-[0-9]{2}([ T][0-9:.+-]+)?",
                end):
        raise ValueError("backtest report result forged")
    span_years = (end_ts - start_ts).total_seconds() \
        / (365.25 * 86400.0)
    now = pd.Timestamp.now(tz="UTC")
    end_cmp = end_ts if end_ts.tzinfo is not None \
        else end_ts.tz_localize("UTC")
    if not 0.5 * span_years <= years <= 2.0 * span_years \
            or end_cmp > now + pd.Timedelta(days=1):
        raise ValueError("backtest report result forged")
    books = {}
    for k in dict.__iter__(books_raw):
        th = _fin(k)
        if th is None or th in books:
            raise ValueError("backtest report result forged")
        books[th] = _check_book_dict(
            dict.__getitem__(books_raw, k), n_signals, bars)
    if primary not in books:
        raise ValueError("backtest report result forged")
    return {"bars": bars, "start": start, "end": end, "years": years,
            "n_signals": n_signals, "books": books,
            "bands": _check_bands(getattr(r, "bands", None), n_signals),
            "primary_threshold": primary}


def build_report(r: BacktestResult) -> str:
    r = BacktestResult(**_check_result_common(r))
    p = r.books[r.primary_threshold]
    lines = [
        "# GoldenSwing — Backtest Report (Phase 1)",
        "",
        f"**Data:** GC=F hourly (yfinance), {r.bars:,} bars, {r.start} → {r.end} "
        f"({r.years:.2f} years). GC=F is a futures proxy for spot XAUUSD.",
        "",
        "**Method:** signal at close of bar t, entry at open of t+1, stop = "
        "structural invalidation, target = nearest opposing liquidity pool "
        "(2R floor), stop wins same-bar ties, 72-bar time stop, $0.45/oz "
        "round-trip cost, 1% risk, one position at a time (traded book).",
        "",
        f"**Signals simulated (shadow, score ≥ 35):** {r.n_signals}",
        "",
        f"## Traded book @ score ≥ {r.primary_threshold:g}",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Trades | {p['trades']} |",
        f"| Win rate | {p['win_rate']:.1f}% |",
        f"| Profit factor | {p['pf']:.2f} |",
        f"| Total return | {p['return_pct']:+.2f}% |",
        f"| Max drawdown | {p['max_dd_pct']:.2f}% |",
        f"| Sharpe (per-trade, annualised) | {p['sharpe']:.2f} |",
        f"| Avg R | {p['avg_r']:+.3f} |",
        f"| Avg hold | {p['avg_hold']:.0f} bars |",
        "",
        "## Threshold comparison (traded book)",
        "",
        "| Threshold | Trades | Win% | PF | Return | MaxDD | Sharpe | Avg R |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for th in sorted(r.books):
        b = r.books[th]
        lines.append(
            f"| ≥{th:g} | {b['trades']} | {b['win_rate']:.1f} | {b['pf']:.2f} | "
            f"{b['return_pct']:+.2f}% | {b['max_dd_pct']:.2f}% | {b['sharpe']:.2f} | "
            f"{b['avg_r']:+.3f} |")
    lines += [
        "",
        "## Score discrimination (shadow book — every signal, standalone)",
        "",
        "This is the test of the core concept: if 'backing' means anything, "
        "higher scores must produce better outcomes than lower scores.",
        "",
        "| Score band | Signals | Win% | Avg R | PF |",
        "|---|---|---|---|---|",
    ]
    for b in r.bands:
        lines.append(
            f"| {b['lo']:.0f}–{b['hi']:.0f} | {b['n']} | {b['win_rate']:.1f} | "
            f"{b['avg_r']:+.3f} | {b['pf']:.2f} |")
    lines += ["", "## Caveats", "",
              "- One instrument (gold), one timeframe (H1), one 2-year window "
              "that was strongly bullish for gold — long-heavy systems get a tailwind.",
              "- GC=F futures ≠ spot XAUUSD: spreads, roll and session gaps differ.",
              "- No slippage modelling beyond the flat $0.45/oz cost; news spikes "
              "would be worse in live trading.",
              "- Score weights are hand-set priors, NOT fitted to this data — "
              "which keeps the test honest but leaves performance on the table.",
              "- The detector fires on H1 bars; the 3-day horizon is the "
              "72-bar time stop, most trades exit earlier on target/stop.",
              ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="GoldenSwing backtest",
                                 allow_abbrev=False)
    ap.add_argument("--threshold", type=_ascii_float, default=60.0,
                    action=_NoDupAction)
    ap.add_argument("--refresh-data", action=_NoDupAction,
                    nargs=0, const=True, default=False)
    ap.add_argument("--cache", type=str, default=str(DEFAULT_CACHE),
                    action=_NoDupAction)
    args = ap.parse_args(argv)

    df = load_gold_h1(Path(args.cache), refresh=args.refresh_data)
    try:
        result = run_backtest(df, primary_threshold=args.threshold)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    report = build_report(result)
    out = REPO_ROOT / "BACKTEST.md"
    _write_report_file(out, report)
    print(report)
    print(f"\n[written to {out}]")


# ------------------------------------------------------------- Phase 2 run
def slice_stats(outcomes: list[Outcome]) -> dict:
    rows = _measurable(outcomes)
    if not rows:
        return {"n": 0, "win_rate": 0.0, "avg_r": 0.0, "pf": 0.0}
    rs = np.array([r for r, _ in rows])
    return {"n": int(len(rs)),
            "win_rate": float(np.mean(rs > _EPS_R) * 100.0),
            "avg_r": float(rs.mean()), "pf": _pf(rs)}


@dataclass
class BacktestResult2:
    bars: int
    start: str
    end: str
    years: float
    confirm_window: int
    n_signals: int
    books: dict[float, dict] = field(default_factory=dict)
    bands: list[dict] = field(default_factory=list)
    shadow_slices: dict[str, dict] = field(default_factory=dict)
    book_slices: dict[str, dict] = field(default_factory=dict)
    exit_mix: dict[str, float] = field(default_factory=dict)
    partial_rate: float = 0.0
    wicked_survivors: int = 0
    long_cont: dict = field(default_factory=dict)
    primary_threshold: float = 60.0


def run_backtest2(df: pd.DataFrame, primary_threshold: float = 60.0,
                  thresholds: tuple[float, ...] = (50.0, 60.0, 70.0),
                  confirm_window: int = 8,
                  exits: ExitConfig | None = None) -> BacktestResult2:
    years, primary_threshold, thresholds = _check_run_frame(
        df, primary_threshold, thresholds)
    df = df.copy(deep=True)  # checked-frame snapshot (bt8a)
    cw = _int_ok(confirm_window)
    if cw is None or cw < 0:
        raise ValueError("confirm_window must be a non-negative int")
    confirm_window = cw
    if exits is not None:
        exits = _exits_plain(exits)
        if exits is None:
            raise ValueError(
                "exits must be a usable ExitConfig (junk exits used to "
                "silently run zero signals)")
    reader = MarketReader()
    states = reader.read(df)
    detector = GoldenSwingDetector(DetectorConfig(
        emit_floor=35.0, golden_threshold=primary_threshold,
        require_sweep_confirmation=True, confirm_window=confirm_window,
        daily_veto=True))
    signals = detector.scan(states)

    outcomes: list[Outcome] = []
    for sig in signals:
        o = simulate_signal_v2(df, sig, exits)
        if o is not None:
            outcomes.append(o)

    books = {}
    for th in thresholds:
        books[th] = book_metrics(build_book(outcomes, th), years)
    if primary_threshold not in books:
        books[primary_threshold] = book_metrics(
            build_book(outcomes, primary_threshold), years)

    bands: list[dict] = []
    for lo_b, hi_b in BANDS:
        sub = []
        for o in outcomes:
            score = _fin(o.signal.score)
            if score is not None and lo_b <= score < hi_b:
                sub.append(o)
        st = slice_stats(sub)
        bands.append({"lo": lo_b, "hi": hi_b, **st})

    def sl(pred) -> dict:
        return slice_stats([o for o in outcomes if pred(o)])

    shadow_slices = {
        "all": sl(lambda o: True),
        "sweep_reversal": sl(lambda o: o.signal.kind == "sweep_reversal"),
        "continuation": sl(lambda o: o.signal.kind == "continuation"),
        "long": sl(lambda o: o.signal.direction == 1),
        "short": sl(lambda o: o.signal.direction == -1),
        "long_sweep": sl(lambda o: o.signal.kind == "sweep_reversal" and o.signal.direction == 1),
        "short_sweep": sl(lambda o: o.signal.kind == "sweep_reversal" and o.signal.direction == -1),
        "long_cont": sl(lambda o: o.signal.kind == "continuation" and o.signal.direction == 1),
        "short_cont": sl(lambda o: o.signal.kind == "continuation" and o.signal.direction == -1),
        "sweep_gte60": sl(lambda o: o.signal.kind == "sweep_reversal" and (_fin(o.signal.score) or 0.0) >= 60.0),
        "cont_gte60": sl(lambda o: o.signal.kind == "continuation" and (_fin(o.signal.score) or 0.0) >= 60.0),
    }

    book = build_book(outcomes, primary_threshold)
    book_slices = {
        "sweep_reversal": slice_stats([o for o in book if o.signal.kind == "sweep_reversal"]),
        "continuation": slice_stats([o for o in book if o.signal.kind == "continuation"]),
        "long": slice_stats([o for o in book if o.signal.direction == 1]),
        "short": slice_stats([o for o in book if o.signal.direction == -1]),
    }
    if book:
        reasons = [o.exit_reason for o in book]
        exit_mix = {r: 100.0 * reasons.count(r) / len(reasons)
                    for r in ("stop", "trail", "timeout", "target")}
        partial_rate = 100.0 * float(np.mean([o.partial_taken for o in book]))
        wicked_survivors = int(sum(
            1 for o in book if o.wicked_inv and o.exit_reason != "stop"))
    else:
        exit_mix, partial_rate, wicked_survivors = {}, 0.0, 0

    # ---- long-continuation standalone: real sleeve or bull artifact? ----
    lc = [o for o in outcomes
          if o.signal.kind == "continuation" and o.signal.direction == 1]
    mid = len(df) // 2
    lc_h1 = [o for o in lc if o.signal.index < mid]
    lc_h2 = [o for o in lc if o.signal.index >= mid]
    long_cont = {
        "shadow_all": slice_stats(lc),
        "shadow_h1": slice_stats(lc_h1),
        "shadow_h2": slice_stats(lc_h2),
        "book60_all": book_metrics(build_book(lc, 60.0), years),
        "book60_h1": book_metrics(build_book(lc_h1, 60.0), years / 2.0),
        "book60_h2": book_metrics(build_book(lc_h2, 60.0), years / 2.0),
        "book35_all": book_metrics(build_book(lc, 35.0), years),
    }

    return BacktestResult2(
        bars=len(df), start=str(df.index[0]), end=str(df.index[-1]),
        years=years, confirm_window=confirm_window,
        n_signals=len(outcomes), books=books, bands=bands,
        shadow_slices=shadow_slices, book_slices=book_slices,
        exit_mix=exit_mix, partial_rate=partial_rate,
        wicked_survivors=wicked_survivors, long_cont=long_cont,
        primary_threshold=primary_threshold,
    )


# Phase 1 reference numbers (from BACKTEST.md, same data/costs) for the
# side-by-side comparison in the Phase 2 report.
P1_BOOK60 = {"trades": 584, "win_rate": 25.2, "pf": 0.87, "return_pct": -49.82,
             "max_dd_pct": 61.09, "sharpe": -0.91, "avg_r": -0.101, "avg_hold": 11.0}
# Phase 1 diagnostics reported n / win% / avg R only (no PF) — kept exact.
P1_SHADOW = {
    "all": {"n": 1836, "win_rate": 26.5, "avg_r": -0.086},
    "sweep_reversal": {"n": 1551, "win_rate": 25.0, "avg_r": -0.113},
    "continuation": {"n": 285, "win_rate": 34.7, "avg_r": 0.062},
    "long": {"n": 949, "win_rate": 28.9, "avg_r": -0.026},
    "short": {"n": 887, "win_rate": 23.9, "avg_r": -0.151},
    "long_cont": {"n": 167, "win_rate": 38.3, "avg_r": 0.185},
}


def _fmt_slice(name: str, st: dict, p1: dict | None = None) -> str:
    base = (f"| {name} | {st['n']} | {st['win_rate']:.1f} | "
            f"{st['avg_r']:+.3f} | {st['pf']:.2f} |")
    if p1 is not None:
        base += f" {p1['n']} | {p1['win_rate']:.1f} | {p1['avg_r']:+.3f} | — |"
    return base


def _check_result2(r) -> BacktestResult2:
    common = _check_result_common(r)
    n_signals = common["n_signals"]
    primary_trades = common["books"][
        common["primary_threshold"]]["trades"]
    confirm = _int_ok(getattr(r, "confirm_window", None))
    shadow_raw = _plain_dict(getattr(r, "shadow_slices", None))
    book_raw = _plain_dict(getattr(r, "book_slices", None))
    shadow_keys = {"all", "sweep_reversal", "continuation", "long",
                   "short", "long_sweep", "short_sweep", "long_cont",
                   "short_cont", "sweep_gte60", "cont_gte60"}
    if confirm is None or confirm < 0 or shadow_raw is None \
            or set(shadow_raw) != shadow_keys or book_raw is None \
            or set(book_raw) != {"sweep_reversal", "continuation",
                                 "long", "short"}:
        raise ValueError("backtest report2 result forged")
    shadow = {k: _check_slice_dict(v, n_signals)
              for k, v in shadow_raw.items()}
    book_slices = {k: _check_slice_dict(v, primary_trades)
                   for k, v in book_raw.items()}
    if shadow["all"]["n"] != n_signals \
            or shadow["long"]["n"] + shadow["short"]["n"] \
            != n_signals \
            or shadow["sweep_reversal"]["n"] \
            + shadow["continuation"]["n"] != n_signals \
            or book_slices["long"]["n"] + book_slices["short"]["n"] \
            != primary_trades \
            or book_slices["sweep_reversal"]["n"] \
            + book_slices["continuation"]["n"] != primary_trades:
        raise ValueError("backtest report2 slices do not sum")
    # Weighted coherence (bt9b): slice counts partitioned while
    # long+short avg R both claimed +10 beside a -10 all-book.
    def _weighted(slices, whole_n, whole_avg, label):
        if sum(x["n"] for x in slices) != whole_n or abs(
                sum(x["n"] * x["avg_r"] for x in slices)
                - whole_n * whole_avg) > 1e-6 * max(
                    1.0, abs(whole_n * whole_avg)):
            raise ValueError(f"backtest report2 {label} forged")
    _all = shadow["all"]
    for _label, _parts in (
            ("direction", ("long", "short")),
            ("kind", ("sweep_reversal", "continuation"))):
        _weighted([shadow[k] for k in _parts],
                  _all["n"], _all["avg_r"], _label)
    for _whole, _parts in (
            ("sweep_reversal", ("long_sweep", "short_sweep")),
            ("continuation", ("long_cont", "short_cont")),
            ("long", ("long_sweep", "long_cont")),
            ("short", ("short_sweep", "short_cont"))):
        _weighted([shadow[k] for k in _parts],
                  shadow[_whole]["n"], shadow[_whole]["avg_r"],
                  _whole)
    if shadow["sweep_gte60"]["n"] > shadow["sweep_reversal"]["n"] \
            or shadow["cont_gte60"]["n"] \
            > shadow["continuation"]["n"]:
        raise ValueError("backtest report2 gte60 slices forged")
    # Bands partition the same shadow book (bt11b): weighted
    # band avg R must recompose shadow-all, and a gte60 subset
    # cannot be richer than its whole beyond the remainder's
    # MAX_ABS_R capacity (wins likewise).
    _weighted(common["bands"], _all["n"], _all["avg_r"], "bands")
    for _whole, _sub in (("sweep_reversal", "sweep_gte60"),
                         ("continuation", "cont_gte60")):
        whole, sub = shadow[_whole], shadow[_sub]
        rest = whole["n"] - sub["n"]
        whole_wins = round(whole["win_rate"] * whole["n"] / 100.0)
        sub_wins = round(sub["win_rate"] * sub["n"] / 100.0)
        if sub_wins > whole_wins \
                or whole_wins - sub_wins > rest \
                or abs(whole["n"] * whole["avg_r"]
                       - sub["n"] * sub["avg_r"]) \
                > rest * MAX_ABS_R + 1e-6 * max(
                    1.0, abs(whole["n"] * whole["avg_r"])):
            raise ValueError("backtest report2 gte60 slices forged")
    _primary_book = common["books"][common["primary_threshold"]]
    _weighted([book_slices[k] for k in ("long", "short")],
              primary_trades, _primary_book["avg_r"], "book")
    _weighted(
        [book_slices[k] for k in ("sweep_reversal", "continuation")],
        primary_trades, _primary_book["avg_r"], "book")
    mix_raw = _plain_dict(getattr(r, "exit_mix", None))
    partial = _fin(getattr(r, "partial_rate", None))
    wicked = _int_ok(getattr(r, "wicked_survivors", None))
    if mix_raw is None or not set(mix_raw) <= {
            "stop", "trail", "timeout", "target"} \
            or partial is None or not 0.0 <= partial <= 100.0 \
            or wicked is None or not 0 <= wicked <= primary_trades:
        raise ValueError("backtest report2 exit behaviour forged")
    exit_mix = {}
    for k, v in mix_raw.items():
        value = _fin(v)
        if value is None or not 0.0 <= value <= 100.0:
            raise ValueError("backtest report2 exit behaviour forged")
        exit_mix[k] = value
    if sum(exit_mix.values()) > 100.0 + 1e-6 \
            or (primary_trades > 0
                and abs(sum(exit_mix.values()) - 100.0) > 1e-6) \
            or (primary_trades == 0
                and (any(exit_mix.values()) or partial != 0.0)):
        raise ValueError("backtest report2 exit behaviour forged")
    # Exit/partial rates are counts over the traded book:
    # 33.3% of 10 trades is not a count (bt9b).
    if primary_trades and any(
            abs(v * primary_trades / 100.0
                - round(v * primary_trades / 100.0)) > 1e-6
            for v in (*exit_mix.values(), partial)):
        raise ValueError("backtest report2 exit behaviour forged")
    lc_raw = _plain_dict(getattr(r, "long_cont", None))
    if lc_raw is None or set(lc_raw) != {
            "shadow_all", "shadow_h1", "shadow_h2", "book60_all",
            "book60_h1", "book60_h2", "book35_all"}:
        raise ValueError("backtest report2 long_cont forged")
    long_cont = {
        "shadow_all": _check_slice_dict(lc_raw["shadow_all"],
                                        n_signals),
        "shadow_h1": _check_slice_dict(lc_raw["shadow_h1"], n_signals),
        "shadow_h2": _check_slice_dict(lc_raw["shadow_h2"], n_signals),
        "book60_all": _check_book_dict(lc_raw["book60_all"],
                                       n_signals, common["bars"]),
        "book60_h1": _check_book_dict(lc_raw["book60_h1"], n_signals,
                                       common["bars"]),
        "book60_h2": _check_book_dict(lc_raw["book60_h2"], n_signals,
                                       common["bars"]),
        "book35_all": _check_book_dict(lc_raw["book35_all"],
                                       n_signals, common["bars"]),
    }
    if long_cont["shadow_all"]["n"] != shadow["long_cont"]["n"] \
            or abs(long_cont["shadow_all"]["avg_r"]
                   - shadow["long_cont"]["avg_r"]) > 1e-9 * max(
                       1.0, abs(shadow["long_cont"]["avg_r"])) \
            or long_cont["shadow_h1"]["n"] + long_cont["shadow_h2"]["n"] \
            != long_cont["shadow_all"]["n"] \
            or abs(long_cont["shadow_h1"]["n"]
                   * long_cont["shadow_h1"]["avg_r"]
                   + long_cont["shadow_h2"]["n"]
                   * long_cont["shadow_h2"]["avg_r"]
                   - long_cont["shadow_all"]["n"]
                   * long_cont["shadow_all"]["avg_r"]) > 1e-6 * max(
                       1.0, abs(long_cont["shadow_all"]["n"]
                                * long_cont["shadow_all"]["avg_r"])) \
            or long_cont["book60_all"]["trades"] \
            > long_cont["shadow_all"]["n"] \
            or long_cont["book60_h1"]["trades"] \
            > long_cont["shadow_h1"]["n"] \
            or long_cont["book60_h2"]["trades"] \
            > long_cont["shadow_h2"]["n"]:
        raise ValueError("backtest report2 long_cont forged")
    return BacktestResult2(
        **common, confirm_window=confirm, shadow_slices=shadow,
        book_slices=book_slices, exit_mix=exit_mix,
        partial_rate=partial, wicked_survivors=wicked,
        long_cont=long_cont)


def build_report2(r: BacktestResult2) -> str:
    r = _check_result2(r)
    p = r.books[r.primary_threshold]
    q = P1_BOOK60
    lines = [
        "# GoldenSwing — Backtest Report (Phase 2)",
        "",
        f"**Data:** GC=F hourly (yfinance), {r.bars:,} bars, {r.start} → {r.end} "
        f"({r.years:.2f} years). Same data, same $0.45/oz cost, same 72-bar "
        "horizon, same 1% risk as Phase 1.",
        "",
        "**What changed (the Phase-1 diagnoses, applied):**",
        "1. Sweep reversals now require CONFIRMATION — displacement (body "
        ">= 1.0x ATR or a displacement FVG) AND a structure shift (CHoCH/BOS "
        "or trend flip) in the reversal direction, both at/after the sweep "
        f"bar, within {r.confirm_window} bars — otherwise the setup expires.",
        "2. Daily-bias veto: trades against the D1 trend state (daily "
        "fractal structure, EMA50 tilt while ranging) are blocked, except "
        "a confirmed sweep reversal at a major daily level.",
        "3. Swing exits: stop buffered 0.25x ATR beyond the structural "
        "invalidation, 50% banked at the first liquidity pool (>= 1R away), "
        "remainder trails 1.0R behind the best excursion once +1.5R is "
        "reached, 72-bar time stop kept. R is measured on the buffered "
        "stop.",
        "",
        f"**Signals simulated (shadow, score ≥ 35):** {r.n_signals} "
        f"(Phase 1: 1836)",
        "",
        f"## Traded book @ score ≥ {r.primary_threshold:.0f} — Phase 2 vs Phase 1",
        "",
        "| Metric | Phase 2 | Phase 1 |",
        "|---|---|---|",
        f"| Trades | {p['trades']} | {q['trades']} |",
        f"| Win rate | {p['win_rate']:.1f}% | {q['win_rate']:.1f}% |",
        f"| Profit factor | {p['pf']:.2f} | {q['pf']:.2f} |",
        f"| Total return | {p['return_pct']:+.2f}% | {q['return_pct']:+.2f}% |",
        f"| Max drawdown | {p['max_dd_pct']:.2f}% | {q['max_dd_pct']:.2f}% |",
        f"| Sharpe | {p['sharpe']:.2f} | {q['sharpe']:.2f} |",
        f"| Avg R | {p['avg_r']:+.3f} | {q['avg_r']:+.3f} |",
        f"| Avg hold (bars) | {p['avg_hold']:.0f} | {q['avg_hold']:.0f} |",
        "",
        "## Threshold comparison (traded book, Phase 2)",
        "",
        "| Threshold | Trades | Win% | PF | Return | MaxDD | Sharpe | Avg R |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for th in sorted(r.books):
        b = r.books[th]
        lines.append(
            f"| ≥{th:g} | {b['trades']} | {b['win_rate']:.1f} | {b['pf']:.2f} | "
            f"{b['return_pct']:+.2f}% | {b['max_dd_pct']:.2f}% | {b['sharpe']:.2f} | "
            f"{b['avg_r']:+.3f} |")
    lines += [
        "",
        "## Per-slice results (shadow book — every signal standalone)",
        "",
        "| Slice | P2 n | P2 Win% | P2 Avg R | P2 PF | P1 n | P1 Win% | P1 Avg R | P1 PF |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for key, label in (("all", "All signals"), ("sweep_reversal", "Sweep reversals"),
                       ("continuation", "Continuations"), ("long", "Longs"),
                       ("short", "Shorts"), ("long_cont", "Long continuation")):
        lines.append(_fmt_slice(label, r.shadow_slices[key],
                                P1_SHADOW.get(key)))
    lines += [
        "",
        "Phase-2-only shadow slices:",
        "",
        "| Slice | n | Win% | Avg R | PF |",
        "|---|---|---|---|---|",
    ]
    for key, label in (("long_sweep", "Long sweep reversals"),
                       ("short_sweep", "Short sweep reversals"),
                       ("short_cont", "Short continuations"),
                       ("sweep_gte60", "Sweep reversals @ ≥60"),
                       ("cont_gte60", "Continuations @ ≥60")):
        lines.append(_fmt_slice(label, r.shadow_slices[key]))
    lines += [
        "",
        f"## Traded-book slices @ ≥{r.primary_threshold:g} (Phase 2)",
        "",
        "| Slice | n | Win% | Avg R | PF |",
        "|---|---|---|---|---|",
    ]
    for key, label in (("sweep_reversal", "Sweep reversals"),
                       ("continuation", "Continuations"),
                       ("long", "Longs"), ("short", "Shorts")):
        lines.append(_fmt_slice(label, r.book_slices[key]))
    lines += [
        "",
        "## Exit behaviour (traded book, Phase 2)",
        "",
        f"- Exit mix: " + ", ".join(
            f"{k} {v:.1f}%" for k, v in sorted(r.exit_mix.items()) if v > 0)
        + " (Phase 1: stop 73%, target 25%, timeout 2%)",
        f"- Partial banked at first pool on {r.partial_rate:.1f}% of trades",
        f"- Trades that wicked through the raw invalidation but were NOT "
        f"stopped out (the ATR buffer doing its job): {r.wicked_survivors}",
        "",
        "## Score discrimination (shadow book — the core concept test)",
        "",
        "| Score band | Signals | Win% | Avg R | PF |",
        "|---|---|---|---|---|",
    ]
    for b in r.bands:
        lines.append(
            f"| {b['lo']:.0f}–{b['hi']:.0f} | {b['n']} | {b['win_rate']:.1f} | "
            f"{b['avg_r']:+.3f} | {b['pf']:.2f} |")
    lines += [
        "",
        "Phase 1 bands for reference: 35–50 −0.260R · 50–60 −0.084R · "
        "60–75 −0.042R · 75+ −0.120R.",
        "",
        "## Long-continuation standalone — real sleeve or bull artifact?",
        "",
        "The one Phase-1 slice with a pulse (+0.185R), run as its OWN book "
        "(one position at a time among long continuations only), with the "
        "Phase-2 exits. Both window halves reported separately — a sleeve "
        "that only works in one half is a regime artifact until proven "
        "otherwise.",
        "",
        "| Book | Trades | Win% | PF | Return | MaxDD | Sharpe | Avg R |",
        "|---|---|---|---|---|---|---|---|",
    ]
    lc = r.long_cont
    for key, label in (("book60_all", "≥60 full window"), ("book60_h1", "≥60 first half"),
                       ("book60_h2", "≥60 second half"), ("book35_all", "≥35 full window")):
        b = lc[key]
        lines.append(
            f"| {label} | {b['trades']} | {b['win_rate']:.1f} | {b['pf']:.2f} | "
            f"{b['return_pct']:+.2f}% | {b['max_dd_pct']:.2f}% | {b['sharpe']:.2f} | "
            f"{b['avg_r']:+.3f} |")
    lines += [
        "",
        "Shadow (all long-continuation signals, standalone): "
        f"full {lc['shadow_all']['n']} signals, avg R {lc['shadow_all']['avg_r']:+.3f}; "
        f"first half {lc['shadow_h1']['n']}, avg R {lc['shadow_h1']['avg_r']:+.3f}; "
        f"second half {lc['shadow_h2']['n']}, avg R {lc['shadow_h2']['avg_r']:+.3f}.",
        "",
        "## Caveats",
        "",
        "- Same single window as Phase 1: one instrument, one strongly "
        "bullish 2-year stretch for gold. Nothing here is validated out of "
        "sample.",
        "- Daily bars are UTC-calendar aggregates of hourly GC=F bars — "
        "an approximation of the futures daily candle.",
        "- Exit redesign changes the meaning of R vs Phase 1 (R is now "
        "measured on a wider, buffered stop), so avg-R comparisons across "
        "phases are indicative, not exact.",
        "- Score weights remain hand-set priors, not fitted.",
        "",
    ]
    return "\n".join(lines)


def main2(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(
        description="GoldenSwing Phase-2 backtest", allow_abbrev=False)
    ap.add_argument("--threshold", type=_ascii_float, default=60.0,
                    action=_NoDupAction)
    ap.add_argument("--confirm-window", type=_ascii_int, default=8,
                    action=_NoDupAction)
    ap.add_argument("--refresh-data", action=_NoDupAction,
                    nargs=0, const=True, default=False)
    ap.add_argument("--cache", type=str, default=str(DEFAULT_CACHE),
                    action=_NoDupAction)
    args = ap.parse_args(argv)

    df = load_gold_h1(Path(args.cache), refresh=args.refresh_data)
    try:
        result = run_backtest2(df, primary_threshold=args.threshold,
                               confirm_window=args.confirm_window)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    report = build_report2(result)
    out = REPO_ROOT / "BACKTEST2.md"
    _write_report_file(out, report)
    print(report)
    print(f"\n[written to {out}]")


if __name__ == "__main__":
    main()
