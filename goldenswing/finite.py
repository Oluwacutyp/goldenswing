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


def sanitize_finite(obj):
    """Deep-copy ``obj`` into strict-JSON-safe data.

    Non-finite floats (and numpy scalars, via their ``item()``)
    become ``None`` — absent data, honestly absent, never a bare
    ``NaN``/``Infinity`` token that strict JSON parsers reject
    and lenient ones read back as poison.  Tuples become lists;
    dict keys become str.  Everything else passes through.
    """
    if obj is None or isinstance(obj, (str, bool)):
        return obj
    if isinstance(obj, int):
        return obj
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {str(k): sanitize_finite(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [sanitize_finite(v) for v in obj]
    item = getattr(obj, "item", None)
    if callable(item):  # numpy scalar
        try:
            return sanitize_finite(item())
        except (ValueError, TypeError):
            return None
    return obj
