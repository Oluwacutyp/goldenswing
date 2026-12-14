"""The one JSON seam every chart surface embeds through.

Python's ``json.dumps`` default emits bare ``NaN`` / ``Infinity``
tokens — invalid JSON. Every page here hands its model to the
browser's ``JSON.parse`` (role pages, signal view, study/bento,
signal web) or to a JS literal (reader), so ONE non-finite value
anywhere — a NaN bar, a NaN entry, an inf profit factor — made
the parse throw and the whole chart rendered blank. The corrupt
value is absent data, not a reason to lose the surface:
non-finite floats sanitize to ``null`` here, and bar series are
cleaned at construction (:func:`clean_bar_dicts`,
:func:`clean_bar_rows`) because Lightweight Charts' ``setData``
also requires finite OHLC at ascending unique times.

``dumps_for_html`` additionally escapes ``<``, ``>``, ``&`` so a
payload string can never break out of its ``<script>`` block.
"""
from __future__ import annotations

import json
import math
import numbers
import re
from datetime import datetime

from ..finite import sanitize_finite as sanitize

#: Plausible bar epoch window (1970..2100): a huge/negative time
#: is corrupt data, and LWC throws on it, blanking the chart.
_EPOCH_MIN, _EPOCH_MAX = 0, 4_102_444_800
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def dumps_strict(obj, **kw) -> str:
    """JSON a browser's ``JSON.parse`` accepts, always."""
    return json.dumps(sanitize(obj), allow_nan=False, **kw)


def dumps_for_html(obj, **kw) -> str:
    """Strict JSON safe to embed in a ``<script>`` block."""
    return (dumps_strict(obj, **kw)
            .replace("&", "\\u0026")
            .replace("<", "\\u003c")
            .replace(">", "\\u003e"))


def _finite(value) -> float | None:
    """Exact finite number or None: bool/str/bytes, 10**400
    (float() OverflowError) and absurd magnitudes are absent."""
    if isinstance(value, bool) \
            or not isinstance(value, numbers.Real):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return v if math.isfinite(v) and abs(v) < 1e15 else None


def _ohlc(bar_get) -> list | None:
    """Possible OHLC or None: finite positive, high covers both
    open and close, low under both — an impossible bar (high
    below its own close) is corrupt, never drawn."""
    ohlc = [_finite(bar_get(k))
            for k in ("open", "high", "low", "close")]
    if any(v is None or v <= 0 for v in ohlc):
        return None
    o, h, lo, c = ohlc
    if h < max(o, c) or lo > min(o, c):
        return None
    return ohlc


def _epoch_time(t) -> int | None:
    """LWC dict-bar time: int epoch in range, or a real
    YYYY-MM-DD business day. Float/string/bool/huge times are
    corrupt — LWC setData throws on them."""
    if isinstance(t, bool):
        return None
    if isinstance(t, numbers.Integral):
        t = int(t)
        return t if _EPOCH_MIN <= t <= _EPOCH_MAX else None
    if isinstance(t, str) and _DAY_RE.match(t):
        try:
            datetime.strptime(t, "%Y-%m-%d")
        except ValueError:
            return None
        return t
    return None


def _row_time(t):
    """Row-bar time: ISO date/datetime string (the terminal's
    shape) or int epoch in range; anything else is corrupt."""
    if isinstance(t, bool):
        return None
    if isinstance(t, numbers.Integral):
        t = int(t)
        return t if _EPOCH_MIN <= t <= _EPOCH_MAX else None
    if isinstance(t, str) and t:
        try:
            datetime.fromisoformat(t.replace("Z", "+00:00"))
        except ValueError:
            return None
        return t
    return None


def clean_bar_dicts(bars) -> list:
    """LWC-ready bars: finite OHLC, ascending unique times.

    A corrupt bar is dropped (never invented, never drawn);
    a duplicate timestamp keeps the LAST bar (the freshest
    read of that bar); out-of-order input is sorted. Only the
    bar's own fields ride along — extra keys are stripped, so
    a payload string/object smuggled on a bar never reaches
    the page.
    """
    by_time = {}
    if not isinstance(bars, (list, tuple)):
        return []
    for bar in bars:
        if not isinstance(bar, dict):
            continue
        t = _epoch_time(bar.get("time"))
        if t is None:
            continue
        ohlc = _ohlc(bar.get)
        if ohlc is None:
            continue
        clean = {"time": t}
        clean.update(zip(("open", "high", "low", "close"), ohlc))
        if "volume" in bar:
            vol = _finite(bar.get("volume"))
            clean["volume"] = vol if vol is not None and vol > 0 else 0.0
        by_time[t] = clean
    try:
        ordered = sorted(by_time)
    except TypeError:  # mixed day/epoch times — string order
        ordered = sorted(by_time, key=str)
    return [by_time[t] for t in ordered]


def clean_bar_rows(rows) -> list:
    """Row-form bars ``[time, o, h, l, c, volume?]``, same
    contract; anything past the volume slot is stripped."""
    by_time = {}
    if not isinstance(rows, (list, tuple)):
        return []
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) < 5:
            continue
        t = _row_time(row[0])
        if t is None:
            continue
        vals = dict(zip(("open", "high", "low", "close"), row[1:5]))
        ohlc = _ohlc(vals.get)
        if ohlc is None:
            continue
        clean = [t, *ohlc]
        if len(row) > 5:
            vol = _finite(row[5])
            clean.append(vol if vol is not None and vol > 0 else None)
        by_time[t] = clean
    try:
        ordered = sorted(by_time)
    except TypeError:  # mixed time types — ISO strings sort true
        ordered = sorted(by_time, key=str)
    return [by_time[t] for t in ordered]
