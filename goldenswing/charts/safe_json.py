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
from datetime import datetime, timezone
from itertools import islice

from ..finite import sanitize_finite as sanitize

#: Plausible bar epoch window (1970..2100): a huge/negative time
#: is corrupt data, and LWC throws on it, blanking the chart.
_EPOCH_MIN, _EPOCH_MAX = 0, 4_102_444_800
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


#: JS numbers are IEEE doubles: an int beyond 2**53 parses back
#: as a different number, and 10**400 parses as Infinity — the
#: exact poison this seam exists to keep out. Absurd ints (and
#: the 4300-digit int->str crash) are absent data, like NaN.
_MAX_SAFE_INT = 2 ** 53


def _clean_json(obj, depth=0, seen=frozenset(), budget=None):
    """Bounded strict-JSON copy, total on degenerate input.

    ``sanitize`` alone passed huge ints through (Infinity in
    JS, ValueError past 4300 digits) and crashed on a dict key
    whose ``__str__`` raises. Keys are whitelisted here: str
    keys ride (bounded), exact int/float/bool/None keys take
    their JSON spelling, anything else is dropped with its
    entry — never a crash, never a payload key.
    """
    if budget is None:
        budget = [2_000_000]
    if depth > 32 or budget[0] <= 0:
        return None
    budget[0] -= 1
    if obj is None or isinstance(obj, bool):
        return obj
    if isinstance(obj, int):
        # Exact underlying value: a lying __int__/__float__ must
        # not forge the embedded number (web5b).
        plain = int.__int__(obj)
        return plain if abs(plain) <= _MAX_SAFE_INT else None
    if isinstance(obj, float):
        plain = float.__float__(obj)
        return plain if math.isfinite(plain) \
            and abs(plain) < 1e15 else None
    if isinstance(obj, str):
        # Strings charge the budget by length and cap at 4096:
        # a 1MB string rode the page whole before (web5b).
        budget[0] -= min(len(obj), 4096)
        if budget[0] < 0:
            return None
        return sanitize(str.__str__(obj))[:4096]
    if isinstance(obj, dict):
        if id(obj) in seen:
            return None
        seen = seen | {id(obj)}
        out = {}
        try:
            items = islice(obj.items(), 100_000)
            for k, v in items:
                if isinstance(k, str):
                    key = sanitize(str.__str__(k))[:512]
                elif isinstance(k, bool):
                    key = "true" if k else "false"
                elif k is None:
                    key = "null"
                elif isinstance(k, int) \
                        and abs(int.__int__(k)) <= _MAX_SAFE_INT:
                    key = str(int.__int__(k))
                elif isinstance(k, float) \
                        and math.isfinite(float.__float__(k)) \
                        and abs(float.__float__(k)) < 1e15:
                    key = repr(float.__float__(k))
                else:
                    continue
                # Duplicate keys after truncation / type spelling
                # (1 vs "1"): first wins, never a silent overwrite
                # by a later forged twin.
                if key not in out:
                    out[key] = _clean_json(
                        v, depth + 1, seen, budget)
        except Exception:  # noqa: BLE001 — degenerate mapping
            return None
        return out
    if isinstance(obj, (list, tuple, set, frozenset)):
        if id(obj) in seen:
            return None
        seen = seen | {id(obj)}
        if isinstance(obj, (set, frozenset)):
            try:
                items = sorted(islice(obj, 100_000), key=repr)
            except Exception:  # noqa: BLE001 — evil __repr__
                return None
            try:
                return [_clean_json(v, depth + 1, seen, budget)
                        for v in items]
            except Exception:  # noqa: BLE001 — lying sequence
                return None
        try:
            return [_clean_json(v, depth + 1, seen, budget)
                    for v in islice(obj, 1_000_000)]
        except Exception:  # noqa: BLE001 — lying sequence
            return None
    # Dates, numpy scalars, Decimal: sanitize's leaf handling,
    # then re-clean its result (a huge-int item() is absent).
    try:
        leaf = sanitize(obj)
    except Exception:  # noqa: BLE001 — degenerate leaf
        return None
    if leaf is obj:
        return None
    return _clean_json(leaf, depth + 1, seen, budget)


def dumps_strict(obj, **kw) -> str:
    """JSON a browser's ``JSON.parse`` accepts, always."""
    kw.pop("allow_nan", None)   # never caller-overridable
    kw.pop("default", None)     # cleaned data needs no default
    return json.dumps(_clean_json(obj), allow_nan=False, **kw)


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
        if isinstance(value, int):
            v = float(int.__int__(value))
        elif isinstance(value, float):
            v = float.__float__(value)
        elif type(value).__module__ == "numpy" \
                or type(value).__module__ == "fractions":
            v = float(value)
        else:
            return None  # custom Real: lying __float__ refused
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


def _instant(t) -> float | None:
    """Epoch seconds of a bar time, or None: int epoch, a real
    YYYY-MM-DD day, or an ISO datetime (naive read as UTC) —
    all inside the plausible 1970..2100 window. A year-9999
    stamp is corrupt however well-formed, and the same instant
    spelled three ways (``Z``, ``+00:00``, ``+01:00`` shifted)
    is ONE bar: dedup/order key on the instant, never the
    string, or LWC setData throws on duplicate/unsorted times
    and the whole chart blanks."""
    if isinstance(t, bool):
        return None
    if isinstance(t, numbers.Integral):
        v = int(t)
        return float(v) if _EPOCH_MIN <= v <= _EPOCH_MAX else None
    if isinstance(t, str) and t:
        try:
            parsed = datetime.fromisoformat(
                t.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        try:
            v = parsed.timestamp()
        except (OverflowError, OSError, ValueError):
            return None
        return v if _EPOCH_MIN <= v <= _EPOCH_MAX else None
    return None


def _epoch_time(t):
    """LWC dict-bar time: int epoch or YYYY-MM-DD day, in range."""
    if isinstance(t, bool):
        return None
    if isinstance(t, numbers.Integral):
        t = int(t)
        return t if _EPOCH_MIN <= t <= _EPOCH_MAX else None
    if isinstance(t, str) and _DAY_RE.match(t) \
            and _instant(t) is not None:
        return t
    return None


def _row_time(t):
    """Row-bar time: ISO date/datetime string or int epoch."""
    return t if _instant(t) is not None else None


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
    for bar in islice(bars, 100_000):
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
            clean["volume"] = vol if vol is not None and 0 < vol <= 1e12 else 0.0
        by_time[_instant(t)] = clean
    return [by_time[t] for t in sorted(by_time)]


def clean_bar_rows(rows) -> list:
    """Row-form bars ``[time, o, h, l, c, volume?]``, same
    contract; anything past the volume slot is stripped."""
    by_time = {}
    if not isinstance(rows, (list, tuple)):
        return []
    for row in islice(rows, 100_000):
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
            clean.append(vol if vol is not None and 0 < vol <= 1e12 else None)
        by_time[_instant(t)] = clean
    return [by_time[t] for t in sorted(by_time)]
