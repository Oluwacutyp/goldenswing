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

from ..finite import sanitize_finite as sanitize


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
    if isinstance(value, bool):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) and abs(v) < 1e15 else None


def clean_bar_dicts(bars) -> list:
    """LWC-ready bars: finite OHLC, ascending unique times.

    A corrupt bar is dropped (never invented, never drawn);
    a duplicate timestamp keeps the LAST bar (the freshest
    read of that bar); out-of-order input is sorted.
    """
    by_time = {}
    for bar in bars or []:
        if not isinstance(bar, dict):
            continue
        t = bar.get("time")
        if t is None or isinstance(t, bool):
            continue
        if isinstance(t, float) and not math.isfinite(t):
            continue
        ohlc = [_finite(bar.get(k))
                for k in ("open", "high", "low", "close")]
        if any(v is None or v <= 0 for v in ohlc) \
                or ohlc[1] < ohlc[2]:
            continue
        clean = dict(bar)
        clean.update(zip(("open", "high", "low", "close"), ohlc))
        vol = _finite(bar.get("volume"))
        if "volume" in clean:
            clean["volume"] = vol if vol is not None and vol > 0 else 0.0
        try:
            by_time[t] = clean
        except TypeError:  # unhashable time — absent bar
            continue
    try:
        ordered = sorted(by_time)
    except TypeError:  # mixed time types — string order, never crash
        ordered = sorted(by_time, key=str)
    return [by_time[t] for t in ordered]


def clean_bar_rows(rows) -> list:
    """Row-form bars ``[time, o, h, l, c, ...]``, same contract."""
    by_time = {}
    for row in rows or []:
        if not isinstance(row, (list, tuple)) or len(row) < 5:
            continue
        if row[0] is None or isinstance(row[0], bool):
            continue
        if isinstance(row[0], float) and not math.isfinite(row[0]):
            continue
        ohlc = [_finite(v) for v in row[1:5]]
        if any(v is None or v <= 0 for v in ohlc) \
                or ohlc[1] < ohlc[2]:
            continue
        clean = [row[0], *ohlc, *row[5:]]
        if len(clean) > 5:
            vol = _finite(clean[5])
            clean[5] = vol if vol is not None and vol > 0 else None
        try:
            by_time[row[0]] = clean
        except TypeError:  # unhashable time — absent bar
            continue
    try:
        ordered = sorted(by_time)
    except TypeError:  # mixed time types — ISO strings sort true
        ordered = sorted(by_time, key=str)
    return [by_time[t] for t in ordered]
