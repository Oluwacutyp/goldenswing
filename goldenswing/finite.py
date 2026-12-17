"""Finite clamp seam.

Python's ``max(lo, min(hi, nan))`` returns ``hi`` — a corrupt
reading clamps to MAXIMUM support/score/size. Every score,
strength, conviction and sizing clamp routes through here:
non-finite (or non-numeric) input yields the caller's neutral
default, never an extreme.
"""
from __future__ import annotations

import math
from decimal import Decimal
from fractions import Fraction


def _safe_float(x) -> float | None:
    """float(x) if x is an honest finite number, else None.

    Total: a huge int (10**400) raises OverflowError in float()
    and crashed NewsCalendar(cache_ttl_sec=10**400) and
    preprint_action through here (feed3 lane).  A bool is never
    a measurement (the cache-ts doctrine) and bytes never parse;
    a numeric string from config/JSON still does.

    Subclasses read at their STORED value (size6a): float()/str()
    dispatched to lying overrides, so a fraction stored 0.001
    claiming 100 clamped to the sizing cap.  Arbitrary objects
    with a __float__ are absent evidence, never a measurement."""
    if isinstance(x, (bool, bytes)) \
            or type(x).__name__ == "bool_":
        return None
    try:
        if isinstance(x, float):
            v = float.__float__(x)
        elif isinstance(x, int):
            v = float(int.__int__(x))
        elif isinstance(x, str):
            v = float(str.__str__(x))
        elif isinstance(x, Decimal):
            v = float(Decimal.__str__(x))
        elif type(x) is Fraction:
            v = x.numerator / x.denominator
        elif type(x).__module__ == "numpy":
            item = x.item()
            if type(item) not in (int, float):
                return None
            v = float(item)
        else:
            return None
    except (TypeError, ValueError, OverflowError,
            ZeroDivisionError):
        return None
    return v if math.isfinite(v) else None


def clamp_finite(x, lo: float, hi: float, default: float) -> float:
    v = _safe_float(x)
    if v is None:
        d = _safe_float(default)
        return d if d is not None else 0.0
    lo_v, hi_v = _safe_float(lo), _safe_float(hi)
    if lo_v is not None and hi_v is not None and lo_v > hi_v:
        # Inverted bounds clamp nothing honestly (size6a):
        # max(lo, min(hi, v)) returned lo — past the cap hi.
        d = _safe_float(default)
        return d if d is not None else 0.0
    if lo_v is None or hi_v is None:
        # A degenerate bound clamps nothing honestly; the value
        # itself is finite, so it stands unclamped rather than
        # raising OverflowError on float(10**400).
        return v
    return max(lo_v, min(hi_v, v))


def finite_or(x, default: float) -> float:
    v = _safe_float(x)
    if v is not None:
        return v
    d = _safe_float(default)
    return d if d is not None else 0.0


def _clean_str(text: str) -> str:
    """A str with no lone surrogates: valid surrogate PAIRS
    combine into their code point, lone surrogates become
    U+FFFD.  A surrogate-carrying journal value otherwise
    round-trips through ensure_ascii JSON and crashes the
    first strict utf-8 encode downstream (console, Telegram,
    report file) — the record must degrade at the seam."""
    # perf17c: surrogates are non-ASCII by definition, so an
    # ASCII string (the journal/chart overwhelming case) is
    # already clean — one C scan instead of a per-char Python
    # genexpr on every key and string value, three times per
    # journal append.  Unbound str.isascii reads the stored
    # characters, never a subclass override.
    if str.isascii(text):
        return text
    if not any(0xD800 <= ord(c) <= 0xDFFF for c in text):
        return text
    combined = text.encode(
        "utf-16", "surrogatepass").decode("utf-16", "replace")
    return "".join(
        "\ufffd" if 0xD800 <= ord(c) <= 0xDFFF else c
        for c in combined)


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
    # perf17c exact-type fast paths first (the journal/chart
    # payload shape); subclasses fall through to the original
    # isinstance chain with identical verdicts.
    kind = type(obj)
    if kind is str:
        return _clean_str(obj)
    if kind is float:
        return obj if math.isfinite(obj) else None
    if kind is int or obj is None or kind is bool:
        return obj
    if isinstance(obj, bool):
        return obj
    if isinstance(obj, str):
        return _clean_str(obj)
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
        return {_clean_str(str(k)):
                sanitize_finite(v, _depth + 1, seen)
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
