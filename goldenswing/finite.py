"""Finite clamp seam.

Python's ``max(lo, min(hi, nan))`` returns ``hi`` — a corrupt
reading clamps to MAXIMUM support/score/size. Every score,
strength, conviction and sizing clamp routes through here:
non-finite (or non-numeric) input yields the caller's neutral
default, never an extreme.
"""
from __future__ import annotations

import math
import re
import sys
from datetime import date, datetime, time
from decimal import Decimal
from fractions import Fraction

_SECRET_ASSIGN_RE = re.compile(
    r"(?i)\b(?:password|passwd|pwd|passphrase|secret|"
    r"credential|api[_-]?key|private[_-]?key|session[_-]?id|"
    r"authorization|bearer|token)\s*(?:is\s*)?[:=]\s*\S+")


def _is_numpy_scalar(x) -> bool:
    """Exact numpy scalar, never a forged __module__ claim
    (perf24c: class Claim: __module__='numpy' clamped to cap)."""
    np = sys.modules.get("numpy")
    return np is not None and isinstance(x, np.generic)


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
        elif _is_numpy_scalar(x):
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
        # Secret assignment dress never persists (perf24c).
        if _SECRET_ASSIGN_RE.search(obj):
            return "[redacted]"
        return _clean_str(obj)
    if kind is float:
        return obj if math.isfinite(obj) else None
    if kind is int or obj is None or kind is bool:
        return obj
    if isinstance(obj, bool):
        return bool(obj)
    if isinstance(obj, str):
        plain = str.__str__(obj)
        if _SECRET_ASSIGN_RE.search(plain):
            return "[redacted]"
        return _clean_str(plain)
    if isinstance(obj, int):
        return int.__int__(obj)
    if isinstance(obj, float):
        v = float.__float__(obj)
        return v if math.isfinite(v) else None
    if _depth > 32:
        return None
    if isinstance(obj, dict):
        if id(obj) in _seen:
            return None
        seen = _seen | {id(obj)}
        # Underlying items (perf24c): a dict subclass whose
        # items() hides stored secret/dissent was believed.
        return {_clean_str(
                    k if type(k) is str else str.__str__(k)
                    if isinstance(k, str) else repr(type(k))):
                sanitize_finite(v, _depth + 1, seen)
                for k, v in dict.items(obj)}
    if isinstance(obj, (list, tuple, set, frozenset)):
        if id(obj) in _seen:
            return None
        seen = _seen | {id(obj)}
        # Underlying iteration (perf24c lying __iter__).
        if isinstance(obj, list):
            items = list(list.__iter__(obj))
        elif isinstance(obj, tuple):
            items = list(tuple.__iter__(obj))
        elif isinstance(obj, frozenset):
            items = sorted(frozenset.__iter__(obj), key=repr)
        else:
            items = sorted(set.__iter__(obj), key=repr)
        return [sanitize_finite(v, _depth + 1, seen) for v in items]
    if type(obj) in (datetime, date, time):
        text = obj.isoformat()
        return text if type(text) is str and not \
            _SECRET_ASSIGN_RE.search(text) else None
    if _is_numpy_scalar(obj):
        try:
            return sanitize_finite(obj.item(), _depth + 1, _seen)
        except Exception:  # noqa: BLE001 — degenerate scalar
            return None
    # Decimal and friends: a finite float form or absent.
    try:
        value = float(obj)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) else None
