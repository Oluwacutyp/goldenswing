"""Finite clamp seam.

Python's ``max(lo, min(hi, nan))`` returns ``hi`` — a corrupt
reading clamps to MAXIMUM support/score/size. Every score,
strength, conviction and sizing clamp routes through here:
non-finite (or non-numeric) input yields the caller's neutral
default, never an extreme.
"""
from __future__ import annotations

import math


def clamp_finite(x, lo: float, hi: float, default: float) -> float:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return float(default)
    if not math.isfinite(v):
        return float(default)
    return max(float(lo), min(float(hi), v))


def finite_or(x, default: float) -> float:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return float(default)
    return v if math.isfinite(v) else float(default)


def sanitize_finite(obj, _depth: int = 0, _seen: frozenset = frozenset()):
    """Deep-copy ``obj`` into strict-JSON-safe data. Total: never raises.

    Non-finite floats (and numpy scalars, via their ``item()``)
    become ``None`` — absent data, honestly absent, never a bare
    ``NaN``/``Infinity`` token that strict JSON parsers reject
    and lenient ones read back as poison.  Tuples/sets become
    lists; dict keys become str; dates become ISO strings.
    Anything with no honest JSON form (arbitrary objects, bytes,
    cycles, absurd nesting) becomes ``None`` — passing it through
    only moved the crash into ``json.dumps`` at the surface,
    where one exotic value blanked the whole page/response.
    """
    if obj is None or isinstance(obj, (str, bool)):
        return obj
    if isinstance(obj, int):
        return obj
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if _depth > 32:
        return None
    if isinstance(obj, dict):
        if id(obj) in _seen:
            return None
        seen = _seen | {id(obj)}
        return {str(k): sanitize_finite(v, _depth + 1, seen)
                for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set, frozenset)):
        if id(obj) in _seen:
            return None
        seen = _seen | {id(obj)}
        items = obj
        if isinstance(obj, (set, frozenset)):
            items = sorted(obj, key=repr)
        return [sanitize_finite(v, _depth + 1, seen) for v in items]
    isoformat = getattr(obj, "isoformat", None)
    if callable(isoformat):  # datetime / date / time
        try:
            text = isoformat()
        except Exception:  # noqa: BLE001 — degenerate date-like
            return None
        return text if isinstance(text, str) else None
    item = getattr(obj, "item", None)
    if callable(item):  # numpy scalar
        try:
            return sanitize_finite(item(), _depth + 1, _seen)
        except Exception:  # noqa: BLE001 — degenerate scalar
            return None
    # Decimal and friends: a finite float form or absent.
    try:
        value = float(obj)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) else None
