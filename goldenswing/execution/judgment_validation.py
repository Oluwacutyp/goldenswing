"""Judgment Core S4 — chronological validation (owner master
directive 2026-10-23; S4 of the judgment build).

The question S4 answers is NOT "did the account make money".
It is: **on identical inputs, whose DECISIONS were better —
the gate stack's or the judgment core's?**  Judged by decision
quality, never by balance (the directive).  The dataset is the
live journal itself:

- every ``judgment`` record already carries BOTH
  verdicts on the same candidate (the gate stack's result +
  reason, and the judgment core's take/abstain with its
  expected R and confidence);
- every ``judgment_reconciliation`` record (S3) carries what
  actually happened next, in the candidate's own geometry
  (realized R at +1h / +4h), for judged candidates whether or
  not the gates traded them.

Chronology is the honesty mechanism: pairs are walked in
judged-time order; the final segment is a LOCKED HOLDOUT —
reported with the same stated bars, never tuned on.  The
thresholds in the judgment config are stated constants, not
fitted values, so the holdout is honest by construction; this
module states that rather than implying a search happened.

Hard invariants stay outside the comparison (the ruling):
candidates the gate stack refused on HARD RISK grounds
(friction, solvency — category 8) are reported separately and
never scored as gate "mistakes": the judgment core never had
authority there, and pretending a friction refusal was a
decision error would corrupt the verdict.  Execution failures
(category 9) are execution quality, not decision quality —
also separate.  Invalid geometry / not-evaluated rows are not
decisions at all.

The output is an ACCEPTANCE REPORT for the owner's go-live
decision — every route is already live by declaration (owner
order 2026-11-25/27), so this report measures whether the
judgment out-decides the gate stack; it promotes nothing.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import html
import math
import re
import sys
import unicodedata
from datetime import datetime, timezone
from functools import lru_cache, wraps
from pathlib import Path
from typing import Any

from .funnel import (
    CATEGORY_ACCEPTED,
    CATEGORY_EXECUTION,
    CATEGORY_HARD_RISK,
    CATEGORY_INVALID_GEOMETRY,
    CATEGORY_NOT_EVALUATED,
    ORDERED_RESULTS,
    TERMINAL_ORDER_REFUSALS,
)
from .judgment_audit import (
    calibration_add, calibration_view, degenerate_stop)

try:  # the code->category table is the funnel's own truth
    from .funnel import _CODE_TO_CATEGORY
except ImportError:  # pragma: no cover - table renamed upstream
    _CODE_TO_CATEGORY = {}

# Callback pin/restore + checksummed caches (judgment16c):
# a generator/custom-iterable/descriptor callback
# rebinding the judges/vocab or planting a cache entry
# mid-scan minted the verdict that followed and poisoned
# every later judge.  Pin before any callback zone,
# restore right after each zone and at judge exit;
# cache entries are key-bound checksummed, so a plain
# planted verdict recomputes whole.
_PIN_NAMES16 = (
    "_readings17", "_inner17", "_dechunk17",
    "_CACHE_SEAL17", "_cache_entry16",
    "_cached16", "_MORSE17", "_AUTH17",
    "_readings17", "_inner17", "_dechunk17",
    "_combinations17", "_CACHE_SEAL17",
    "_cache_entry16", "_cached16", "_MORSE17",
    "_AUTH17", "_SECRET17",
    "BAR_MIN_PAIRS", "BAR_MIN_HOLDOUT",
    "BAR_CALIBRATION_GAP_R", "BAR_CALIBRATION_MIN_N",
    "BAR_MIN_ARM_N", "HOLDOUT_FRAC",
    "_CODE_TO_CATEGORY", "_AUTH_PRE", "_AUTH_SUF",
    "_AUTH_SKELETONS16",
    "_MORSE", "_NATO", "_BRAILLE", "_CONFUSABLES",
    "_SECRET_TEXT", "_HONEST_NAME", "_PASS_PWD_RE",
    "_AFFIX_JUNK", "_CHUNKED_CACHE16",
    "_MARKER_CACHE16", "_CANDIDATES_CACHE16", "_TOKEN_CACHE16",
    "_authority_word", "_canonical_plains",
    "_chunked_plains", "_chunked_plains_uncached",
    "_chunked_plains_cached", "_authority_dressed",
    "_fresh_marker", "_fresh_marker_uncached",
    "_fresh_marker_cached", "_fresh_candidates",
    "_fresh_candidates_uncached",
    "_fresh_candidates_cached", "_decision_word",
    "_type_word", "_known_word", "_canon_label",
    "_skeleton", "_code_skeletons", "_category_of",
    "gate_class", "build_pairs", "validate",
    "_secret_shaped", "_b64_word", "_horizon",
    "_prob01", "_fin", "_exact_fraction", "_snapshot",
    "_seq", "_dict", "_decode_encoded", "_leaf_values",
    "_variants16", "_token_readings16",
    "_jud18_bad", "_jud18_identity",
    "_jud18_token_readings", "_JUD18_AUTH18",
    "_JUD18_STEM", "_JUD18_SECRET",
    "_JUD18_DISSENT",
    "_jud18_dressed_identity",
    "_jud19_bad", "_jud19_identity",
    "_jud19_token_readings", "_JUD19_AUTH19",
    "_JUD19_STEM", "_JUD19_SECRET",
    "_JUD19_DISSENT",
    "_jud19_dressed_identity",
)
_PIN_STACK16 = []
_CHUNKED_CACHE16: dict = {}
_MARKER_CACHE16: dict = {}
_CANDIDATES_CACHE16: dict = {}


def _pin16():
    if _PIN_STACK16:
        return None
    saved = {}
    for _name in _PIN_NAMES16:
        if _name in globals():
            _value = globals()[_name]
            _copy = (dict(_value) if type(_value) is dict
                     else set(_value)
                     if type(_value) is set
                     else list(_value)
                     if type(_value) is list else None)
            saved[_name] = (_value, _copy)
    _PIN_STACK16.append(saved)
    return saved


def _apply_pin16(saved):
    _tampered = False
    for _name, (_value, _copy) in saved.items():
        if globals().get(_name) is not _value:
            _tampered = True
            globals()[_name] = _value
        if _copy is not None and _value != _copy:
            _tampered = True
            if type(_value) is list:
                _value[:] = _copy
            else:
                _value.clear()
                _value.update(_copy)
    if _tampered:
        for _name, (_value, _copy) in saved.items():
            _clear = getattr(_value, "cache_clear", None)
            if callable(_clear):
                try:
                    _clear()
                except Exception:  # noqa: BLE001, S110
                    pass


def _restore16(saved):
    if saved is None:
        _restore_current16()
        return
    _apply_pin16(saved)
    for _i in range(len(_PIN_STACK16) - 1, -1, -1):
        if _PIN_STACK16[_i] is saved:
            del _PIN_STACK16[_i]
            break


def _restore_current16():
    if _PIN_STACK16:
        _apply_pin16(_PIN_STACK16[-1])


def _pinned16(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        _pin = _pin16()
        try:
            return fn(*args, **kwargs)
        finally:
            _restore16(_pin)

    return wrapper


def _numpy_plain16(v):
    """Plain value of an exact numpy scalar (judgment16c):
    identity-checked against the loaded numpy module, so
    a spoofed module/name pair never runs item(); a
    lying subclass is not the exact type and refuses
    (stored-value paths still read float/str dress)."""
    _cls = type(v)
    if _cls.__module__ != "numpy":
        return None
    _module = sys.modules.get("numpy")
    if _module is None or getattr(
            _module, _cls.__name__, None) is not _cls:
        return None
    if _cls.__name__ not in (
            "float16", "float32", "float64", "longdouble",
            "int8", "int16", "int32", "int64", "uint8",
            "uint16", "uint32", "uint64", "bool_", "str_",
            "bytes_", "ndarray"):
        return None
    try:
        if _cls.__name__ == "ndarray" and v.size != 1:
            return None
        _item = v.item()
    except Exception:  # noqa: BLE001 - unreadable scalar
        return None
    if type(_item) in (bool, int, float, str, bytes):
        return _item
    if type(_item).__module__ == "numpy" and type(
            _item).__name__ in ("longdouble",):
        try:
            return float(_item)
        except (OverflowError, ValueError):
            return None
    return None


import secrets as _secrets17

_CACHE_SEAL17 = _secrets17.token_bytes(32)


def _cache_entry16(key, value, _seal=_CACHE_SEAL17):
    # Keyed per-process seal (judgment17): the old
    # unkeyed blake2b formula let a planted entry
    # sealed with it decide the next judge.
    _value = tuple(value)
    return (_value, hashlib.blake2b(
        repr(key).encode() + repr(_value).encode(),
        digest_size=16, key=_seal).digest())


def _cached16(cache, key, compute):
    try:
        _entry = cache.get(key)
    except Exception:  # noqa: BLE001 - hostile cache
        _entry = None
    if type(_entry) is tuple and len(_entry) == 2 \
            and type(_entry[0]) is tuple \
            and _entry[1] == hashlib.blake2b(
                repr(key).encode()
                + repr(_entry[0]).encode(),
                digest_size=16,
                key=_CACHE_SEAL17).digest():
        return list(_entry[0])
    _value = compute(key)
    try:
        if len(cache) >= 4096:
            cache.clear()
        cache[key] = _cache_entry16(key, _value)
    except Exception:  # noqa: BLE001, S110
        pass
    return list(_value)


#: Gate classes (the comparison's rows).
GATE_EXECUTED = "executed"
GATE_REFUSED_WEIGHED = "refused_weighed"
GATE_REFUSED_HARD = "refused_hard"
GATE_EXECUTION_FAILED = "execution_failed"
GATE_NOT_A_DECISION = "not_a_decision"
GATE_UNCLASSIFIED = "unclassified"

#: Acceptance bars (stated, in R).  Decision quality only.
BAR_MIN_PAIRS = 60          # judged pairs with outcomes (eval segment)
BAR_MIN_HOLDOUT = 20        # pairs with outcomes in the holdout
BAR_CALIBRATION_GAP_R = 0.35
BAR_CALIBRATION_MIN_N = 10
#: Minimum arm size for any discrimination/protection bar: a
#: take-vs-abstain gap carried by one abstain is an anecdote,
#: however wide (bt5b; calibration's min-n precedent).
BAR_MIN_ARM_N = 10

HOLDOUT_FRAC = 0.30

# ------------------------------------------------------------ exact seams
_R_MAX = 1e6
_PRICE_MAX = 1e15


def _exact_fraction(v):
    """Exact rational a numeric dress states, or None."""
    from decimal import Decimal
    from fractions import Fraction
    if isinstance(v, bool):
        return None
    _plain16 = _numpy_plain16(v)
    if _plain16 is not None:
        return Fraction(_plain16) if type(_plain16) in (
            int, float) and math.isfinite(
                float(_plain16)) else None
    if isinstance(v, Decimal):
        if not v.is_finite():
            return None
        if v == 0:
            return Fraction(0)
        # Cap astronomic/tiny Decimals: exact ordering
        # against every stated bound is preserved
        # without minting a 10000-digit ratio.
        if v.adjusted() > 400:
            return Fraction(10 ** 401) if v > 0 \
                else Fraction(-10 ** 401)
        if v.adjusted() < -400:
            return Fraction(1, 10 ** 401) if v > 0 \
                else Fraction(-1, 10 ** 401)
        try:
            return Fraction(*v.as_integer_ratio())
        except (OverflowError, ValueError):
            return None
    if isinstance(v, Fraction):
        try:
            return Fraction(int.__int__(v.numerator),
                            int.__int__(v.denominator))
        except (OverflowError, ValueError,
                ZeroDivisionError):
            return None
    if isinstance(v, int):
        return Fraction(int.__int__(v))
    if isinstance(v, float):
        f = float.__float__(v)
        return Fraction(f) if math.isfinite(f) else None
    return None


def _fin(v) -> float | None:
    # Decimal/Fraction dress is the number it states,
    # converted ordering-preservingly (judgment14c): a
    # hair below a threshold whose float rounding lands
    # ON it steps one ulp back, never over it; a hair
    # above steps up.  Subclasses state their stored
    # ratio, never a lying __float__.
    from decimal import Decimal
    from fractions import Fraction
    _plain16 = _numpy_plain16(v)
    if _plain16 is not None:
        return float(_plain16) if type(_plain16) in (
            int, float) and math.isfinite(
                float(_plain16)) else None
    if isinstance(v, (Decimal, Fraction)) \
            and not isinstance(v, bool):
        exact = _exact_fraction(v)
        if exact is None:
            return None
        try:
            f = float(exact)
        except OverflowError:
            return None
        if not math.isfinite(f):
            return None
        if Fraction(f) > exact:
            f = math.nextafter(f, -math.inf)
        elif Fraction(f) < exact:
            f = math.nextafter(f, math.inf)
        return f if math.isfinite(f) else None
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        f = float.__float__(v) if isinstance(v, float) \
            else float(int.__int__(v))
    except OverflowError:
        return None
    return f if math.isfinite(f) else None


def _exact_str(v):
    return str.__str__(v) if isinstance(v, str) else None


def _dict(v):
    # A ChainMap is the mapping it layers, first map
    # winning (judgment15c stored containers).
    from collections import ChainMap
    if isinstance(v, ChainMap):
        try:
            maps = object.__getattribute__(v, "maps")
        except AttributeError:
            return {}
        if not isinstance(maps, list) or len(maps) > 100:
            return {}
        out = {}
        for layer in reversed(maps):
            out.update(_dict(layer))
            if len(out) > 10000:
                return {}
        return out
    if isinstance(v, dict):
        if dict.__len__(v) > 10000:
            return {}
        return dict(dict.items(v))
    from types import MappingProxyType
    if isinstance(v, MappingProxyType) and len(v) <= 10000:
        return dict(v)
    return {}


def _seq(v, cap):
    if isinstance(v, list):
        if list.__len__(v) > cap:
            return None
        return [list.__getitem__(v, i)
                for i in range(list.__len__(v))]
    if isinstance(v, tuple):
        if tuple.__len__(v) > cap:
            return None
        return [tuple.__getitem__(v, i)
                for i in range(tuple.__len__(v))]
    if isinstance(v, (set, frozenset)):
        if len(v) > cap:
            return None
        _iter = set.__iter__ if isinstance(v, set) \
            else frozenset.__iter__
        return list(_iter(v))
    if v is not None and not isinstance(
            v, (str, bytes, bytearray, dict)) \
            and hasattr(v, "__iter__") \
            and not callable(v) \
            and not hasattr(v, "__get__"):
        # An honest generator/deque/custom iterable is
        # consumed, bounded (judge12c/14c): dissent
        # inside it must not hide, and an endless one
        # mints nothing.  Callables/descriptors are
        # never invoked to read them.
        from collections import ChainMap
        from types import MappingProxyType
        if isinstance(v, (MappingProxyType, ChainMap)):
            return None
        rows = []
        try:
            for item in v:
                rows.append(item)
                if len(rows) > cap:
                    return None
        except Exception:  # noqa: BLE001 - unreadable
            return None
        finally:
            # Callback zone (judgment16c): restore the
            # pinned judges/vocab before the next check.
            _restore_current16()
        return rows
    return None


#: Marker for a callable/descriptor/non-plain voice in a
#: snapshot: present as dissent, never invoked.
_CALLBACK = object()


def _same_voice16(a, b) -> bool:
    return a is b or (type(a) is type(b)
                      and type(a) in (str, bytes, int,
                                      float, bool)
                      and a == b)


def _snapshot(v, _depth=0, _stack=None, _watch=None):
    """One plain snapshot, read exactly once
    (judgment14c TOCTOU; judgment16c container
    mutation: a callback appending dissent to a
    sibling container already scanned states that
    dissent to the judge — the mutated snapshot is
    callback dissent whole, never the first voice).
    Descriptors/callables become _CALLBACK, never
    invoked; numpy scalars are the plain value they
    state; lying subclasses read stored."""
    _top = _watch is None
    if _top:
        _watch = []
    result = _snapshot_inner16(v, _depth, _stack, _watch)
    if _top:
        for _obj, _kind, _copy in _watch:
            if _kind == "dict":
                _now = list(_dict(_obj).items())
            elif _kind == "list":
                _now = [list.__getitem__(_obj, i)
                        for i in range(list.__len__(_obj))]
            elif _kind == "set":
                _now = list(_obj)
                if len(_now) != len(_copy) or {
                        id(x) for x in _now} != {
                        id(x) for x in _copy}:
                    return _CALLBACK
                continue
            else:  # deque
                _now = list(_obj)
            if len(_now) != len(_copy):
                return _CALLBACK
            for _a, _b in zip(_now, _copy):
                if _kind == "dict":
                    if not (_same_voice16(_a[0], _b[0])
                            and _same_voice16(_a[1],
                                              _b[1])):
                        return _CALLBACK
                elif not _same_voice16(_a, _b):
                    return _CALLBACK
    return result


def _snapshot_inner16(v, _depth, _stack, _watch):
    if _depth > 32:
        return None
    if v is None or type(v) is bool or v is _CALLBACK:
        return v
    _plain16 = _numpy_plain16(v)
    if _plain16 is not None:
        return _plain16
    if isinstance(v, str):
        return str.__str__(v)[:100000]
    if isinstance(v, (bytes, bytearray)):
        return bytes(v)
    from decimal import Decimal
    from fractions import Fraction
    if isinstance(v, (Decimal, Fraction)):
        exact = _exact_fraction(v)
        return exact if exact is not None else _CALLBACK
    if isinstance(v, int):
        return int.__int__(v)
    if isinstance(v, float):
        return float.__float__(v)
    _stack = set() if _stack is None else _stack
    if id(v) in _stack:
        return None
    from collections import ChainMap as _CM
    from types import MappingProxyType as _MP
    if isinstance(v, (dict, _CM, _MP)) or _dict(v):
        items = _dict(v)
        _watch.append((v, "dict", list(items.items())))
        _stack = _stack | {id(v)}
        return {k: _snapshot(val, _depth + 1, _stack,
                             _watch)
                for k, val in items.items()}
    rows = _seq(v, 100000)
    if rows is not None:
        if isinstance(v, list):
            _watch.append((v, "list", list(rows)))
        elif isinstance(v, (set, frozenset)):
            _watch.append((v, "set", list(rows)))
        elif type(v).__name__ == "deque":
            _watch.append((v, "deque", list(rows)))
        _stack = _stack | {id(v)}
        return [_snapshot(x, _depth + 1, _stack, _watch)
                for x in rows]
    return _CALLBACK


def _records_seq(v):
    """Underlying list/tuple items (a lying list subclass
    __iter__ must not invent or hide journal records)."""
    rows = _seq(v, 1_000_000)
    return rows if rows is not None else []


#: Homoglyph gate words are the words a reader sees:
#: "rej\u0435cted" is a hard refusal, never unclassified
#: (intel6c homoglyph risk demotion).
_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0443": "y", "\u0445": "x", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t", "\u0432": "b",
    "\u0456": "i", "\u0458": "j", "\u0455": "s", "\u0454": "e",
    "\u044f": "r", "\u0410": "a", "\u0412": "b", "\u0415": "e",
    "\u041a": "k", "\u041c": "m", "\u041d": "h", "\u041e": "o",
    "\u0420": "p", "\u0421": "c", "\u0422": "t", "\u0425": "x",
    "\u0406": "i", "\u0404": "e", "\u042f": "r",
    "\u03b1": "a", "\u03bf": "o", "\u03c1": "p", "\u03c4": "t",
    "\u03bd": "v", "\u03b5": "e", "\u0280": "r", "\u1d07": "e",
    "\u1d05": "d",
    # Small-caps letters are the letters they render as
    # (judge11c: a small-caps hard code / decision / type
    # was a second, invisible vocabulary).
    "\u1d00": "a", "\u0299": "b", "\u1d04": "c",
    "\ua730": "f", "\u0262": "g", "\u029c": "h",
    "\u026a": "i", "\u1d0a": "j", "\u1d0b": "k",
    "\u029f": "l", "\u1d0d": "m", "\u0274": "n",
    "\u1d0f": "o", "\u1d18": "p", "\ua7af": "q",
    "\ua731": "s", "\u1d1b": "t", "\u1d1c": "u",
    "\u1d20": "v", "\u1d21": "w", "\u028f": "y",
    "\u1d22": "z",
    # judgment14c fresh confusables: Armenian / Greek
    # capitals / Coptic / turned+IPA / Cherokee shapes
    # respelled a decision/gate word past every check.
    "\u0585": "o", "\u0578": "n", "\u0564": "d",
    "\u057f": "t", "\u0565": "e", "\u0580": "r",
    "\u0561": "a", "\u056b": "i", "\u056f": "k",
    "\u0570": "h", "\u0574": "m", "\u057a": "p",
    "\u057d": "s", "\u057e": "v", "\u0562": "b",
    "\u0391": "a", "\u0392": "b", "\u0395": "e",
    "\u0397": "h", "\u0399": "i", "\u039a": "k",
    "\u039c": "m", "\u039d": "n", "\u039f": "o",
    "\u03a1": "p", "\u03a4": "t", "\u03a7": "x",
    "\u0396": "z", 
    "\u03b7": "n", "\u03ba": "k",
    "\u2c81": "a", "\u2c83": "b", "\u2c87": "d",
    "\u2c89": "e", "\u2c8f": "h", "\u2c93": "i",
    "\u2c95": "k", "\u2c99": "m", "\u2c9b": "n",
    "\u2c9f": "o", "\u2ca1": "p", "\u2ca3": "r",
    "\u2ca5": "c", "\u2ca7": "t", "\u2ca9": "u",
    "\u2cab": "x", "\u0250": "a", "\u0254": "o",
    "\u0259": "e", "\u025f": "j", "\u0265": "h",
    "\u026f": "m", "\u0279": "r", "\u0287": "t",
    "\u028c": "v", "\u028d": "w", "\u028e": "y",
    "\u0256": "d", "\u0261": "g", 
    "\u0282": "s",
    "\u0290": "z", "\u13a0": "d", "\u13a2": "t",
    "\u13aa": "a", "\u13bb": "h", "\u13cd": "s",
    "\u13d2": "r", "\u13d4": "t", "\u13df": "c",
    "\u13e9": "w", "\u13ef": "y", "\u13f4": "b",
    "\u043f": "n", "\u044d": "e", "\u048f": "r",
    "\u0501": "d", "\u051d": "w", "\u051b": "q",
    "\u0525": "p", "\u04bb": "h", 
    "\u028a": "u",
    "\u0252": "a", "\u0263": "y", "\u0266": "h",
    "\u0271": "m", "\u0272": "n", "\u014b": "n",
    "\u0288": "t", "\u03b2": "b", "\u03b3": "y",
    "\u03b4": "d", "\u03bb": "l", "\u03c0": "n",
    "\u03c3": "o", "\u03c2": "c", "\u03c6": "o",
    "\u0142": "l", "\u0111": "d", "\u00f8": "o",
    "\u00e6": "ae", "\u0153": "oe", "\u00df": "s",
    "\u0131": "i", "\u0192": "f",
})


def _horizon(v) -> int | None:
    f = _fin(v)
    if f is None or f < 1 or f > 8760 or f != int(f):
        return None
    return int(f)


def _bounded_r(v) -> float | None:
    f = _fin(v)
    return f if f is not None and abs(f) <= _R_MAX else None


def _prob01(v) -> float | None:
    f = _fin(v)
    return f if f is not None and 0.0 <= f <= 1.0 else None


def _decode_encoded(text: str) -> str:
    """Percent/entity/literal-escape spellings are the
    word they encode (judge9b: "gate%2Efriction" and
    "%38" scored a hard refusal as executed)."""
    for _ in range(3):
        decoded = html.unescape(text)
        decoded = re.sub(
            r"%([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        decoded = re.sub(
            r"\\U([0-9A-Fa-f]{8})",
            lambda m: chr(int(m.group(1), 16))
            if int(m.group(1), 16) <= 0x10FFFF else " ",
            decoded)
        decoded = re.sub(
            r"\\u([0-9A-Fa-f]{4})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        decoded = re.sub(
            r"\\x([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        decoded = re.sub(
            r"=([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        if decoded == text:
            break
        text = decoded
    return text


def _b64_word(text: str) -> str:
    """A canonical base64/base32 token decoding to a plain
    word is that word ("OA==" is category 8, judge9b;
    unpadded "OA" / base32 spellings are the same token,
    judge10b)."""
    if len(text) < 2:
        return ""
    # Chunked / hex / base32hex spellings are the
    # unchunked word (judgment15c).
    _stripped = text.strip()
    if any(sep in _stripped for sep in "_./:;|") or \
            re.fullmatch(r"[0-9a-fA-F]{4,}", _stripped) or \
            (re.fullmatch(r"[0-9A-V]+={0,6}", _stripped)
             and any(c in _stripped for c in "0189")):
        for _plain in _chunked_plains(_stripped):
            if re.fullmatch(r"[A-Za-z0-9_.\-/]+",
                            _plain):
                return _plain
    raw = None
    if re.fullmatch(r"[A-Za-z0-9+/_-]+={0,2}", text) \
            and len(text.rstrip("=")) % 4 != 1:
        _pad = "=" * (-len(text.rstrip("=")) % 4)
        try:
            raw = base64.b64decode(
                text.rstrip("=") + _pad, altchars=b"-_")
        except (binascii.Error, ValueError):
            raw = None
        if raw is not None and base64.b64encode(
                raw).decode().rstrip("=") \
                != text.rstrip("=").replace("-", "+") \
                .replace("_", "/"):
            raw = None
        if raw is not None:
            try:
                _w = raw.decode("ascii")
            except UnicodeDecodeError:
                _w = ""
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", _w):
                raw = None  # maybe base32 dress instead
    if raw is None and re.fullmatch(r"[A-Z2-7]+={0,6}", text) \
            and len(text.rstrip("=")) % 8 not in (1, 3, 6):
        _pad = "=" * (-len(text.rstrip("=")) % 8)
        try:
            raw = base64.b32decode(text.rstrip("=") + _pad)
        except (binascii.Error, ValueError):
            raw = None
        if raw is not None and base64.b32encode(
                raw).decode().rstrip("=") != text.rstrip("="):
            raw = None
    if raw is None:
        return ""
    try:
        word = raw.decode("ascii")
    except UnicodeDecodeError:
        return ""
    return word if re.fullmatch(r"[A-Za-z0-9_.-]+", word) else ""


# Fresh encoded identities (judgment14c): Morse / uu /
# ROT47 / Caesar / NATO / Braille / Bacon / base58 /
# binary / octal / leet / atbash / reverse / punycode /
# UTF-7 spellings are the word a reader decodes.  Marker
# encodings (unambiguous shape) fold identity anywhere;
# ambiguous ones (Caesar/atbash/base58/leet/reverse/
# ROT47) are only read against a known vocabulary, so an
# honest name is never mangled into another identity.
_MORSE = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", "-----": "0",
    ".----": "1", "..---": "2", "...--": "3",
    "....-": "4", ".....": "5", "-....": "6",
    "--...": "7", "---..": "8", "----.": "9",
    "-..-.": "/", "..--.-": "_", ".-.-.-": ".",
    "-....-": "-"}
_NATO = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whiskey": "w", "whisky": "w", "xray": "x", "yankee": "y",
    "zulu": "z", "slash": "/", "underscore": "_",
    "period": ".", "dot": ".", "hyphen": "-",
    "space": " ", "zero": "0", "one": "1", "two": "2",
    "three": "3", "four": "4", "five": "5", "six": "6",
    "seven": "7", "eight": "8", "nine": "9"}
_BRAILLE = {
    "⠁": "a", "⠃": "b", "⠉": "c", "⠙": "d", "⠑": "e",
    "⠋": "f", "⠛": "g", "⠓": "h", "⠊": "i", "⠚": "j",
    "⠅": "k", "⠇": "l", "⠍": "m", "⠝": "n", "⠕": "o",
    "⠏": "p", "⠟": "q", "⠗": "r", "⠎": "s", "⠞": "t",
    "⠥": "u", "⠧": "v", "⠺": "w", "⠭": "x", "⠽": "y",
    "⠵": "z", "⠌": "/", "⠸": "_", "⠨": ".", " ": " "}


# Round15 (judgment15c): chunked canonical encodings,
# separated braille, NATO whisky and forged-authority
# dress.  A chunked b64/hex/b32/b32hex spelling seamed
# by _ . / : ; | is judged exactly as its unchunked
# body; only a canonical re-encoding claims anything,
# so honest prose never decodes into a twin it is not.
_AUTH_PRE = ("official", "verified", "genuine",
             "actual", "approved", "validated",
             "attested", "endorsed", "sanctioned",
             "legitimate", "legit", "officially",
             "authorised", "authorized",
             # Round17 synonyms beside a stem.
             "accepted", "ratified", "licensed",
             "registered", "notarized",
             "witnessed", "sealed", "stamped",
             "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
             "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
             "guaranteed", "warranted", "crowned", "enthroned", "initialled",
             "pledged", "bonded",
             "mandated", "commissioned", "inaugurated", "proclaimed",
             "chartered", "credentialed", "legitimized", "legitimised",
             "conclusive", "irrevocable", "binding", "sovereign",
             "supreme", "imperial", "consecrated", "sanctified",
             "empowered", "designated", "appointed", "declared",
             "hallowed", "exalted", "entrusted", "delegated")
_AUTH_SUF = ("connected", "healthy", "ok", "filled",
             "confirmed", "demo", "win", "valid",
             "winner", "verdict")
_AUTH_SKELETONS16 = frozenset(
    form for _pre in _AUTH_PRE for _suf in _AUTH_SUF
    for form in (_pre + _suf, _suf + _pre,
                 _pre + _suf + "true",
                 _pre + _suf + "yes"))


def _authority_word(
        text, _skeletons=_AUTH_SKELETONS16) -> bool:
    """Forged-authority claim (judgment15c):
    official_/verified_/genuine_/actual_ + connected/
    healthy/ok/filled/confirmed/demo/win (compact,
    separated or reversed) never mints valid/win/
    authority.  Honest neighbours (official_session,
    verified_range, actual_volume) are not claims."""
    if not isinstance(text, str):
        return False
    skeleton = re.sub(
        r"[^a-z0-9]", "",
        str.__str__(text).lower().translate(_CONFUSABLES))
    return skeleton in _skeletons



# Round17 seam dress (judgment17): comma/space/semicolon/
# pipe and mixed seams chunked around b85/a85/uu/b64/b32/
# b32hex/hex bodies (widths 2-8, strip-one-separator beside
# an intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators, punycode underscore
# homoglyph identity and a chunked/transformed secret or
# authority label beside its value.  Canonical re-encode
# only, judged against the bounded vocabulary by callers,
# so honest comma prose and sealed_volume / registered_
# agent telemetry read as themselves.
_MORSE17 = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", "..--.-": "_",
    ".----": "1", "..---": "2", "...--": "3",
    "....-": "4", ".....": "5", "-....": "6",
    "--...": "7", "---..": "8", "----.": "9",
    "-----": "0"}
_HOMOGLYPH17 = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c",
    "у": "y", "х": "x", "і": "i", "ј": "j", "ѕ": "s",
    "һ": "h", "ԁ": "d", "ɡ": "g", "ο": "o", "α": "a",
    "ε": "e", "ι": "i", "κ": "k", "ν": "v", "ρ": "p",
    "τ": "t", "υ": "u", "χ": "x"})
_SECRET17 = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "pwd", "pass", "secret", "credential", "mnemonic",
    "token", "apikey"))
_AUTH17 = frozenset((
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed",
    "chartered", "credentialed", "legitimized", "legitimised",
    "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated",
    "official", "verified", "genuine", "actual",
    "approved", "validated", "attested", "endorsed",
    "sanctioned", "legitimate", "legit", "officially",
    "authorised", "authorized", "certified", "trusted",
    "authentic", "canonical", "guaranteed", "assured",
    "cleared", "permitted", "bonafide", "supreme",
    "absolute", "accredited"))


def _combinations17(items, size):
    if size == 0:
        yield ()
        return
    for i in range(len(items) - size + 1):
        for rest in _combinations17(
                items[i + 1:], size - 1):
            yield (items[i],) + rest


def _dechunk17(body):
    if type(body) is not str or not 5 <= len(body) <= 512:
        return ()
    out = []
    for sep in (",", " ", ";", "|"):
        if sep not in body:
            continue
        for width in range(2, 9):
            seams = list(range(width, len(body), width + 1))
            if seams and all(body[i] == sep for i in seams):
                joined = "".join(
                    c for i, c in enumerate(body)
                    if i not in seams)
                if len(joined) >= 4 and joined not in out:
                    out.append(joined)
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if len(seams) >= 2 and all(
                body[i] in ",;| " for i in seams) and len(
                {body[i] for i in seams}) > 1:
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    if len(body) >= 7:
        for sep in ",;|":
            if sep not in body:
                continue
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out \
                    and any(c.isdigit() or not c.isalpha()
                            for c in joined):
                out.append(joined)
            positions = [i for i, c in enumerate(body)
                         if c == sep]
            if 2 <= len(positions) <= 6 \
                    and len(body) <= 64 and any(
                        c.isdigit() or not c.isalpha()
                        for c in body):
                for drop in range(1, len(positions)):
                    for combo in _combinations17(
                            positions, drop):
                        joined = "".join(
                            c for i, c in enumerate(body)
                            if i not in combo)
                        if len(joined) >= 4 \
                                and joined not in out:
                            out.append(joined)
    return tuple(out)


def _inner17(text):
    """Case-preserved canonical decodings (judgment17)."""
    import base64 as _b64_17
    import binascii as _bin_17
    out = []
    if type(text) is not str or not text \
            or len(text) > 512:
        return out
    cands = [text.strip()] + list(_dechunk17(text.strip()))
    joined = "".join(c for c in text.strip()
                     if c not in " \t\r\n-_./:;|,")
    if joined and joined not in cands:
        cands.append(joined)
    for cand in cands:
        if not 4 <= len(cand) <= 512:
            continue
        if cand.startswith("<~") and cand.endswith("~>"):
            cand = cand[2:-2]
        for decoder, encoder in (
                (_b64_17.b85decode, _b64_17.b85encode),
                (_b64_17.a85decode, _b64_17.a85encode)):
            try:
                raw = decoder(cand.encode())
                word = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112
                continue
            if encoder(raw).decode() == cand \
                    and word.isprintable() \
                    and word not in out:
                out.append(word)
        try:
            raw = _bin_17.a2b_uu(cand)
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001 - not uu
            raw = b""
        if raw and len(raw) <= 45 and _bin_17.b2a_uu(
                raw).decode().strip() == cand \
                and word.isprintable() and word not in out:
            out.append(word)
        body = cand.rstrip("=")
        for decoder, encoder, form, pad in (
                (_b64_17.b64decode, _b64_17.b64encode,
                 body, 4),
                (_b64_17.b32decode, _b64_17.b32encode,
                 body.upper(), 8),
                (_b64_17.b32hexdecode,
                 _b64_17.b32hexencode, body.upper(), 8)):
            if len(form) < 4:
                continue
            try:
                raw = decoder(
                    form + "=" * (-len(form) % pad))
                word = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112
                continue
            if encoder(raw).decode().rstrip("=") == form \
                    and word.isprintable() \
                    and word not in out:
                out.append(word)
        if len(cand) % 2 == 0 and re.fullmatch(
                r"[0-9a-fA-F]+", cand):
            try:
                word = bytes.fromhex(cand).decode("ascii")
            except (ValueError, UnicodeDecodeError):
                continue
            if word.isprintable() and word not in out:
                out.append(word)
    return out


def _readings17(text):
    """Round17 plain readings of one dressed spelling."""
    out = []
    if type(text) is not str or len(text) > 512:
        return out
    stripped = text.strip()
    if not stripped:
        return out

    def _add(cand):
        if cand and cand != stripped and cand not in out \
                and all(32 <= ord(c) < 127 or c in "\n\t"
                        or ord(c) > 127 for c in cand):
            out.append(cand)

    # Encoded-looking only: a plain lowercase word is
    # itself, never its decode (honest prose stays cheap).
    if any(c in stripped
           for c in ",;|¦｜=<>~^`{}[]()!#$%&*?@\\'\"") \
            or any(c.isdigit() for c in stripped) \
            or (any(c.isupper() for c in stripped)
                and any(c.islower() for c in stripped)) \
            or stripped.isupper() and len(stripped) >= 8:
        for word in _inner17(stripped):
            _add(word)
            for inner in _inner17(word):
                _add(inner)
    # Morse broken-bar / fullwidth separators.
    if any(c in stripped for c in "¦｜"):
        toks = [tok.translate(str.maketrans(
            "−–—•·", "---.."))
            for tok in re.split(
                r"[\s/|;:,¦｜]+", stripped) if tok]
        if len(toks) >= 2 and all(
                tok in _MORSE17 for tok in toks):
            _add("".join(_MORSE17[tok] for tok in toks))
    # Punycode underscore homoglyph identity:
    # xn--seled_direction-... is sealed_direction.
    if "xn--" in stripped.casefold():
        for match in re.finditer(
                r"(?i)xn--[a-z0-9]+(?:_[a-z0-9]+)*"
                r"(?:-[a-z0-9]*)?|xn--[a-z0-9-]+",
                stripped):
            label = match.group(0)
            try:
                decoded = label[4:].encode(
                    "ascii").decode("punycode")
            except (UnicodeError, ValueError):
                continue
            _add(stripped[:match.start()] + decoded
                 + stripped[match.end():])
            _add(stripped[:match.start()]
                 + decoded.translate(_HOMOGLYPH17)
                 + stripped[match.end():])
    # A dressed secret/authority label beside its value:
    # chunked/morse/caesar/atbash/reversed head, or an
    # authority synonym glued to a secret stem, states
    # the secret assignment it spells.
    if "=" in stripped:
        head, _, tail = stripped.partition("=")
        if tail and 2 <= len(head) <= 128:
            heads = list(_readings17(head)) \
                if any(c in head for c in ",;|¦｜") \
                else []
            heads += _inner17(head)
            low = head.casefold().translate(_HOMOGLYPH17)
            parts = [p for p in re.split(
                r"[^a-z]+", low) if p]
            if len(parts) >= 2 and parts[-1] in _SECRET17 \
                    and parts[0] in _AUTH17:
                heads.append(parts[-1])
            if low in _SECRET17:
                heads.append(low)
            for cand in heads:
                stem = cand.strip().casefold().strip("_")
                if stem in _SECRET17:
                    _add(stem + "=" + tail)
            # Transformed secret head (caesar/atbash/
            # reversed/rot13 of password/pass/...).
            if head.isalpha() and len(head) >= 4:
                transforms = [head[::-1], head.translate(
                    str.maketrans(
                        "abcdefghijklmnopqrstuvwxyz"
                        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                        "zyxwvutsrqponmlkjihgfedcba"
                        "ZYXWVUTSRQPONMLKJIHGFEDCBA"))]
                for shift in range(1, 26):
                    transforms.append("".join(
                        chr((ord(c) - 97 + shift) % 26 + 97)
                        if "a" <= c <= "z" else
                        chr((ord(c) - 65 + shift) % 26 + 65)
                        if "A" <= c <= "Z" else c
                        for c in head))
                for cand in transforms:
                    if cand.casefold() in _SECRET17:
                        _add(cand.casefold() + "=" + tail)
    return out


def _canonical_plains(body):
    """Canonical hex/base64/base32/base32hex decodings
    of one unchunked body, printable plain text only."""
    import base64 as _b64
    out = []
    if not isinstance(body, str) \
            or not 4 <= len(body) <= 4096:
        return out
    raws = []
    if len(body) % 2 == 0 and re.fullmatch(
            r"[0-9a-fA-F]+", body):
        raw = bytes.fromhex(body)
        if raw.hex() == body.lower():
            raws.append(raw)
    stripped = body.rstrip("=")
    if len(stripped) >= 4 and len(stripped) % 4 != 1 \
            and re.fullmatch(r"[A-Za-z0-9+/=_-]+", body):
        try:
            raw = _b64.b64decode(
                stripped.translate(
                    str.maketrans("-_", "+/"))
                + "=" * (-len(stripped) % 4),
                validate=True)
        except Exception:  # noqa: BLE001 - not encoded
            raw = None
        if raw is not None and body in (
                _b64.b64encode(raw).decode(),
                _b64.b64encode(raw).decode().rstrip("="),
                _b64.urlsafe_b64encode(raw).decode(),
                _b64.urlsafe_b64encode(raw).decode()
                .rstrip("=")):
            raws.append(raw)
    upper = body.upper().rstrip("=")
    if len(upper) >= 5 and len(upper) % 8 in (0, 2, 4, 5, 7):
        padded = upper + "=" * (-len(upper) % 8)
        for decode, encode, alphabet in (
                (_b64.b32decode, _b64.b32encode,
                 r"[A-Z2-7]+"),
                (_b64.b32hexdecode, _b64.b32hexencode,
                 r"[0-9A-V]+")):
            if not re.fullmatch(alphabet, upper):
                continue
            try:
                raw = decode(padded)
            except Exception:  # noqa: BLE001, S112 - not encoded
                continue
            if body.upper() in (
                    encode(raw).decode(),
                    encode(raw).decode().rstrip("=")):
                raws.append(raw)
    # Base85/ascii85 births (judgment16c): framed
    # <~...~> and space-chunked spellings are the
    # unchunked body; canonical re-encoding gates.
    _b85_body = body.strip()
    if _b85_body.startswith("<~") \
            and _b85_body.endswith("~>"):
        _b85_body = _b85_body[2:-2]
    _b85_body = _b85_body.replace(" ", "")
    if 2 <= len(_b85_body) <= 4096 \
            and len(_b85_body) % 5 != 1:
        for _decode85, _encode85 in (
                (_b64.b85decode, _b64.b85encode),
                (_b64.a85decode, _b64.a85encode)):
            try:
                _raw85 = _decode85(_b85_body.encode())
            except Exception:  # noqa: BLE001, S112
                continue
            if _encode85(_raw85).decode() == _b85_body:
                raws.append(_raw85)
    for raw in raws:
        try:
            plain = raw.decode("ascii")
        except UnicodeDecodeError:
            continue
        if plain and all(32 <= ord(c) < 127
                         for c in plain) \
                and plain not in out:
            out.append(plain)
    return out


def _chunked_plains_uncached(text):
    """Decodings of a chunk-seamed encoding
    (judgment15c): chunks joined by _ . / : ; | are
    the unchunked body.  Slash/underscore seams inside
    a body that itself carries the seam character are
    recovered by deleting seam positions at every
    chunk stride/offset; canonical re-encoding judges
    each candidate body."""
    if not isinstance(text, str):
        return []
    stripped = str.__str__(text).strip()
    if not stripped or len(stripped) > 4096:
        return []
    out = list(_canonical_plains(stripped))
    for _cand17 in _readings17(stripped):
        if _cand17 not in out:
            out.append(_cand17)
    if stripped.startswith("<~") or " " in stripped:
        for _plain85 in _canonical_plains(
                stripped.replace(" ", "")):
            if _plain85 not in out:
                out.append(_plain85)
    if re.fullmatch(
            r"[A-Za-z0-9+/=]+(?:[_./:;|]"
            r"[A-Za-z0-9+/=]+)+", stripped):
        deseamed = re.sub(r"[_./:;|]", "", stripped)
        for plain in _canonical_plains(deseamed):
            if plain not in out:
                out.append(plain)
        if not out:
            # Seam character inside the body itself:
            # delete only periodic seam positions (the
            # chunk stride), keeping body seams.
            for seam in ("/", "_"):
                seam_idx = [i for i, ch in
                            enumerate(stripped)
                            if ch == seam]
                if len(seam_idx) < 2:
                    continue
                for stride in range(3, 13):
                    for offset in range(stride):
                        hits = [i for i in seam_idx
                                if i % stride == offset]
                        if len(hits) < 2 or len(hits) < \
                                len(seam_idx) - 2:
                            continue
                        body = "".join(
                            ch for i, ch in
                            enumerate(stripped)
                            if i not in hits)
                        for plain in _canonical_plains(
                                body):
                            if plain not in out:
                                out.append(plain)
    return [c for c in out if c and c != stripped]


def _chunked_plains_cached(text, _compute=_chunked_plains_uncached,
                      _cache=_CHUNKED_CACHE16):
    # Checksummed cache (judgment16c): the compute
    # function is captured, so rebinding the uncached
    # name mid-scan cannot plant a poisoned verdict.
    return tuple(_cached16(_cache, text, _compute))


_chunked_plains_cached.cache_clear = _CHUNKED_CACHE16.clear


def _chunked_plains(text):
    if not isinstance(text, str) or len(text) > 4096:
        return _chunked_plains_uncached(text)
    return list(_chunked_plains_cached(str.__str__(text)))



# Transformed/encoded authority + secret stems
# (judgment16c): a dressed claim beside a plain stem,
# a plain claim beside a dressed stem, and NATO/morse
# runs in place are the claim a reader decodes.  Only
# exact decodings replace, so honest neighbours
# (approved_volume, official_session) stand.
_SECRET_STEMS16 = frozenset({
    "password", "passwd", "passphrase", "passcode",
    "pwd", "pass", "secret", "credential", "mnemonic"})


def _run_variants16(text):
    """Text with morse/NATO/braille/punycode runs read
    in place (judgment16c)."""
    out = []

    def _add(cand):
        if cand and cand != text and cand not in out:
            out.append(cand)

    if any(c in text for c in ".-\u2212\u2013\u2014"
           "\u00b7\u2022"):
        def _morse_sub(match):
            _toks = [tok.translate(str.maketrans(
                "\u2212\u2013\u2014\u00b7\u2022",
                "---.."))
                for tok in re.split(
                    r"[\s/|;:,]+", match.group(0)) if tok]
            if len(_toks) >= 2 and all(
                    tok in _MORSE for tok in _toks):
                return "".join(_MORSE[tok] for tok in _toks)
            return match.group(0)

        _add(re.sub(
            r"[.\-\u2212\u2013\u2014\u00b7\u2022]+"
            r"(?:[\s/|;:,]+"
            r"[.\-\u2212\u2013\u2014\u00b7\u2022]+)+",
            _morse_sub, text))
    _toks = [(m.group(0), m.start(), m.end())
             for m in re.finditer(r"[A-Za-z]+", text)]
    _run = []
    for _tok, _start, _end in _toks + [("", len(text),
                                         len(text))]:
        if _tok.lower() in _NATO:
            _run.append((_NATO[_tok.lower()], _start, _end))
            continue
        if len(_run) >= 2:
            _add(text[:_run[0][1]]
                 + "".join(c for c, _, _ in _run)
                 + text[_run[-1][2]:])
        _run = []
    if any("\u2800" <= ch <= "\u28ff" for ch in text):
        _add("".join(_BRAILLE.get(ch, ch) for ch in text))
    if "xn--" in text.lower():
        for _mode in ("ascii", "skeleton"):
            def _puny_sub(match, _mode=_mode):
                try:
                    _decoded = match.group(0)[4:].encode(
                        "ascii").decode("punycode")
                except (UnicodeError, ValueError):
                    return match.group(0)
                if _mode == "ascii":
                    return "".join(
                        ch for ch in _decoded
                        if ord(ch) < 128) or match.group(0)
                return "".join(
                    ch for ch in unicodedata.normalize(
                        "NFKD", _decoded)
                    if not unicodedata.combining(ch)) \
                    or match.group(0)

            _add(re.sub(r"(?i)xn--[a-z0-9-]+",
                        _puny_sub, text))
    return out


def _token_readings16_uncached(token):
    """Plain readings of one token, itself included.
    A plain lowercase word only transforms (rot13 /
    reverse / atbash / caesar / hex) -- the full birth
    decoders run only on dressed shapes, so honest
    prose tokens stay cheap (judgment16c)."""
    readings = {token.lower(), re.sub(
        r"[^a-z0-9]", "", token.lower())}
    if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", token):
        return readings
    _skel = re.sub(r"[^a-z]", "", token.lower())
    if _skel and re.fullmatch(
            r"[a-z]+(?:[ _][a-z]+)*", token):
        if len(_skel) <= 16:
            readings.add(_skel[::-1])
            readings.add("".join(
                chr(219 - ord(c)) for c in _skel))
            for _shift in range(1, 26):
                readings.add("".join(
                    chr(97 + (ord(c) - 97 + _shift) % 26)
                    for c in _skel))
            if token.isalpha() and len(token) % 2 == 0 \
                    and all(c in "0123456789abcdef"
                            for c in token):
                try:
                    _raw = bytes.fromhex(token)
                    _plain = _raw.decode()
                    if _raw.hex() == token and \
                            _plain.isprintable():
                        readings.add(_plain.lower())
                except Exception:  # noqa: BLE001, S110
                    pass
        return readings
    if 2 <= len(token) <= 32:
        for _form in (token, token + "=", token + "=="):
            for _cand in (_fresh_candidates(_form)
                          + _chunked_plains(_form)
                          + _fresh_marker(_form)):
                if _cand and len(_cand) <= 32:
                    readings.add(_cand.lower())
                    readings.add(re.sub(
                        r"[^a-z0-9]", "", _cand.lower()))
    return readings


def _token_sequences16(text):
    """Token sequences of the text and its run-read
    variants, with the separator before each token."""
    sequences = []
    for _text in [text] + _run_variants16(text):
        _seq16 = []
        _prev_end = 0
        for _match in re.finditer(
                r"[^\s_=:;|/]+", _text):
            _seq16.append((_text[_prev_end:_match.start()],
                         _match.group(0)))
            _prev_end = _match.end()
        if _seq16 and _seq16 not in sequences:
            sequences.append(_seq16)
    return sequences


_TOKEN_CACHE16 = {}


def _token_readings16(token,
                      _compute=_token_readings16_uncached):
    """Checksummed-cached token readings (judgment16c:
    authority/secret scans revisit the same honest
    tokens on every judge call)."""
    if type(token) is not str or len(token) > 256:
        return _compute(token)
    return set(_cached16(
        _TOKEN_CACHE16, token,
        lambda _t: tuple(sorted(_compute(_t)))))


def _joined_readings16(seq16, i, max_join=3):
    """Readings of 1..max_join consecutive tokens
    joined (judgment16c: a spaced/underscored
    encoding is one token a reader rejoins)."""
    out = []
    for _end in range(i, min(len(seq16), i + max_join)):
        _joined = seq16[i][1]
        for _k in range(i + 1, _end + 1):
            _joined += seq16[_k][0] + seq16[_k][1]
        _readings = set()
        for _form in (_joined,
                      _joined.replace(" ", ""),
                      _joined.replace("_", ""),
                      _joined.replace(" ", "_")):
            _readings |= _token_readings16(_form)
        out.append((_end, _readings))
    return out


def _variants16(text):
    """Whole-text and token-replaced plain readings."""
    if not isinstance(text, str) or not text \
            or len(text) > 1024:
        return []
    out = []

    def _add(cand):
        if cand and cand != text and cand not in out:
            out.append(cand)

    for _cand in (_fresh_candidates(text.strip())
                  + _chunked_plains(text.strip())
                  + _fresh_marker(text.strip())
                  + _run_variants16(text)):
        _add(_cand)
    _parts = re.split(r"(\s+|[_=:;|/]+)", text)
    if len(_parts) <= 25:
        for _i, _part in enumerate(_parts):
            if not _part or _i % 2:
                continue
            for _reading in _token_readings16(_part):
                if _reading != _part.lower():
                    _add("".join(
                        _parts[:_i] + [_reading]
                        + _parts[_i + 1:]))
    return out


def _secret_stem16(text) -> bool:
    """A dressed secret stem beside its value
    (judgment16c): dress(password) =/is/space value
    is the secret clause it spells; honest counters
    (pass_rate, pwd_index) carry no secret value."""
    if not isinstance(text, str) or len(text) > 1024:
        return False
    for _seq16 in _token_sequences16(text):
        for _i in range(len(_seq16)):
            _ends = [_end for _end, _readings
                     in _joined_readings16(_seq16, _i)
                     if _readings & _SECRET_STEMS16]
            if not _ends:
                continue
            _i = _ends[0]
            if _i + 1 >= len(_seq16):
                continue
            _next_sep, _next = _seq16[_i + 1]
            if _next.lower() in ("is", "are", "was"):
                if _i + 2 < len(_seq16):
                    return True
                continue
            if any(c in _next_sep for c in "=:") \
                    or any(c.isdigit() for c in _next) \
                    or len(_next) >= 8:
                return True
    return False


# Judgment18 round18 dress: mixed and varying-width
# seams (comma/semicolon/pipe/tilde/star/hash/slash/
# colon/dot rotating) chunked around b85/a85/uu/b64/
# b32/hex bodies, chunk-reversed order, transform-of-
# encoded dress (caesar/atbash/reversed/rot13/rot47
# of the encoded body), quoted-printable / colon-
# space-dash hex pairs / decimal-binary-octal
# codepoint groups, doubled-letter / vowel-skeleton /
# pig-latin / letter-spaced spellings, morse tilde/
# star/hash/colon/backslash separators and the
# underscore code, punycode homoglyph identity, and
# authority synonyms (decreed/ordained/blessed/
# anointed/canonized/enshrined/promulgated/gazetted/
# countersigned/sworn/underwritten/guaranteed/
# warranted/crowned/enthroned/initialled/pledged/
# bonded beside the round17 set) beside judgment
# stems in either order.  Canonical re-encode only,
# judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# official/decreed volume / sworn_session /
# guaranteed_range / registered_agent /
# xn--mnchen-3ya / direction / trades / long and
# the 139 registry names read as themselves.  Pin
# lists are this organ's own; the sealed memo
# recomputes a planted or copied-under-other-key
# cache entry.
_JUD18_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned",
    "initialled", "pledged", "bonded"))
_JUD18_AUTH18 = frozenset((
    "decreed", "ordained", "blessed",
    "anointed", "canonized", "enshrined",
    "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned",
    "enthroned", "initialled", "pledged",
    "bonded"))
_JUD18_STEM = frozenset((
    "direction", "side", "entry", "frame",
    "cache", "prep", "bar", "bars",
    "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login",
    "halted", "offline", "complete", "tradeable",
    "tradable", "artifact", "screenshot", "evidence",
    "tile", "tiles", "structure", "candle",
    "candles", "ohlc", "wick", "timeframe",
    "indicator", "overlay", "annotation", "legend",
    "axis", "scale", "grid", "crosshair",
    "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support",
    "resistance", "trend", "breakout", "retest",
    "pattern", "patterns", "swing", "high",
    "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup",
    "tv", "config", "allow", "account",
    "server", "terminal", "autostart", "watchdog",
    "runner", "trading", "kill", "switch",
    "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit",
    "funnel", "recap", "summary", "report",
    "export", "monitor", "reconcile", "startup",
    "gate", "state", "lock", "trade",
    "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit",
    "green", "authorized", "approved", "sender",
    "recipient", "result", "healthy", "demo",
    "connected", "page", "desk", "signal",
    "chart", "reader", "study", "live",
    "web", "instrument", "symbol", "session",
    "status", "identity", "outcome", "mirror",
    "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "channel",
    "execute", "count", "registry", "roster",
    "total", "census", "playbooks", "names",
    "voting", "recorded", "ok", "filled",
    "confirmed", "sl", "tp", "target",
    "targets", "stop", "price", "atr",
    "risk", "lots", "lot", "invalidation",
    "decision", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread",
    "trades", "wins", "losses", "agent", "envelope",
    "token", "secret", "password", "passwd",
    "passphrase", "passcode", "credential",
    "credentials", "apikey", "bearer", "mnemonic",
    "pwd", "qm", "qmm5", "qm_m5", "hot_scalp",
    "xauusd", "gold", "lots", "lot", "sl", "tp",
    "price", "comment", "magic", "ticket",
    "position", "qty", "quantity", "riskpct",
    "stoploss", "takeprofit", "filled", "order",
    "demo", "isdemo", "stop", "target", "entryref",
    "remaining", "executed", "adopted",
    "protected", "stillopen", "tp1", "tp2", "tp3",
    "verdict", "outcome", "decision", "high", "low",
    "open", "close", "bid", "ask", "last",
    "direction", "entry", "symbol", "volume",
    "connected", "healthy", "ok", "halted",
    "disconnected", "offline", "stale", "complete",
    "forming", "hotscalp", "layer", "risk", "false",
    "taken", "blocked", "killswitch",
    "spread", "session", "balance", "equity",
    "margin", "login", "server", "leverage",
    "confluence", "displacement", "acceptance",
    "followthrough", "htfbias", "abstain", "take",
    "down", "defensive", "offensive", "neutral",
    "posture", "regime", "winner", "bullish",
    "bearish", "continuation", "reversal", "chop",
    "invalidated", "intact", "triggered", "standing",
    "scenario", "scenarios", "priors", "confidence",
    "expectedr", "hits", "expectedn", "sumexpectedr",
    "sumrealizedr", "measuredwins", "measured",
    "stated", "calibration", "cells", "family", "s1",
    "bias", "majority", "signal", "stance", "lean",
    "leaning", "view", "outlook", "action", "intent",
    "orientation", "call", "disposition", "ruling",
    "ready", "online", "enabled", "executed",
    "settled", "mode", "valid", "win", "loss",
    "losses", "wins", "profitable", "side", "entry",
    "stop", "targets", "geometry", "expected",
    "realized", "band", "bands", "bucket", "slot",
    "gate", "executed", "refused", "hard", "soft",
    "weighed", "shadow", "playbook", "reason",
    "category", "basis", "rung", "code", "live",
    "demo", "filled", "confirmed", "healthy",
    "connected", "ok", "verdict", "decision",
    "direction", "state", "outcome", "result",

))
_JUD18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied",
    "halted", "stale", "missed", "expired",
    "cancelled", "canceled", "invalidated", "void",
    "superseded", "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide", "geometryinvalid",
    "geometryisinvalid", "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor", "chasecap",
    "skipthistrade", "standaside", "notfilled", "donotmirror",
    "withheld", "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting", "allplaybooksshadow",
    "playbooksnevertrade", "censusvotes", "orderwasnotfilled", "notworthit",
    "rewardtoosmall", "targetinsidenoise", "tradelostmoney", "lostmoney",
    "tradelost", "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney", "livetradingisoff",
    "livetradingoff", "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive", "standdownnow",
    "donottake", "shadowonly", "chartisstale", "stalechart",
    "donottrust", "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart",
    "disconnected", "notconnected", "stillopen",
    "notprotected", "unprotected", "notfilled",
    "unfilled", "notadopted", "unadopted",
    "nothealthy", "needsreview", "reviewrequired",
    "shadowonly", "officialdemo", "sealeddemo",
    "decreeddemo", "sworndemo", "demoexempt",
    "liveaccountapproved", "realmoneyapproved",
    "marketclosed", "insufficientmargin",
    "margininsufficient", "halttrading",
    "disabled", "officialxauusd", "verifiedxauusd",
    "decreedxauusd", "swornxauusd",
    "feeddisconnected", "feedhalted",
    "abstain", "invalidated", "shadowonly",
    "decreeddemo", "sworndemo", "officialdemo",
    "notconnected", "nothealthy", "notfilled",
    "unfilled", "disabled", "disconnected",
    "decisionabstain", "verdictabstain",
    "decreedfilled", "swornfilled",

))
_JUD18_PHRASE = (
    "target too close", "stop too tight", "spread too wide",
    "do not trade", "no trade", "no order",
    "geometry invalid", "geometry is invalid", "not enough reward",
    "not enough room", "no room to target", "verdict refused",
    "decision refused", "skip this trade", "stand aside",
    "not filled", "do not mirror", "mirror blocked",
    "census shadow", "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money", "made money",
    "live trading is off", "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead",
    "still open", "not protected", "not filled",
    "not adopted", "not connected",
    "insufficient margin", "market closed",
    "shadow only", "halt trading", "demo exempt",
    "live account approved",
    "real money approved", "official xauusd",
    "verified xauusd", "needs review",
    "shadow only", "not connected", "not filled",
    "not healthy", "decision abstain",
)
_JUD18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_JUD18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"), ("token", "count"),
    ("true", "range"), ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"), ("registered", "agent"),
    ("session", "open"), ("official", "session"), ("verified", "session"),
    ("authenticated", "session"), ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"), ("sealed", "range"),
    ("accepted", "range"), ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"), ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"), ("official", "range"), ("valid", "range"),
    ("recognized", "pattern"), ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"), ("official", "pattern"),
    ("real", "range"), ("true", "volume"), ("valid", "volume"),
)) | frozenset(
    (a, s) for a in _JUD18_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_JUD18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_JUD18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e",
               0x442: "t", 0x04BB: "h", 0x0455: "s",
               0x043A: "k", 0x043C: "m", 0x0432: "b"}


_JUD18_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting", "down", "up", "bull", "bear"))
_JUD18_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf",
    "open", "high", "low", "close", "bid", "ask",
    "mid", "last", "complete", "demo", "connected",
    "healthy", "ok", "halted", "disconnected",
    "symbol", "instrument", "xauusd", "gold",
    "volume", "lots", "lot", "time", "timestamp",
    "session", "balance", "equity", "margin",
    "login", "server", "leverage", "currency",
    "decision", "verdict", "status", "outcome",
    "risk", "spread", "digits", "point", "limit",
    "step", "mode", "guards", "warnings",
    "percent", "offline", "notconnected",
    "marketclosed", "insufficientmargin",
    "realaccount", "liveaccount", "filled",
    "ticket", "magic", "price", "comment",
    "position", "order", "stop", "target",
    "stoploss", "takeprofit", "entryref", "entry",
    "direction", "remaining", "executed",
    "adopted", "protected", "stillopen", "tp1",
    "tp2", "tp3", "qty", "quantity", "riskpct",
    "hotscalp", "layer", "isdemo", "false",
    "taken", "blocked", "killswitch", "tp",
    "sl",
    "confluence", "displacement", "acceptance",
    "followthrough", "htfbias", "abstain", "take",
    "down", "defensive", "offensive", "neutral",
    "posture", "regime", "winner", "bullish",
    "bearish", "continuation", "reversal", "chop",
    "invalidated", "intact", "triggered", "standing",
    "scenario", "scenarios", "priors", "confidence",
    "expectedr", "hits", "expectedn", "sumexpectedr",
    "sumrealizedr", "measuredwins", "measured",
    "stated", "calibration", "cells", "family", "s1",
    "bias", "majority", "signal", "stance", "lean",
    "leaning", "view", "outlook", "action", "intent",
    "orientation", "call", "disposition", "ruling",
    "ready", "online", "enabled", "executed",
    "settled", "mode", "valid", "win", "loss",
    "losses", "wins", "profitable", "side", "entry",
    "stop", "targets", "geometry", "expected",
    "realized", "band", "bands", "bucket", "slot",
    "gate", "executed", "refused", "hard", "soft",
    "weighed", "shadow", "playbook", "reason",
    "category", "basis", "rung", "code", "live",
    "demo", "filled", "confirmed", "healthy",
    "connected", "ok", "verdict", "decision",
    "direction", "state", "outcome", "result",

))
_JUD18_SKELETON = {}
for _jud18_w in (_JUD18_STEM | _JUD18_AUTH
                 | _JUD18_SECRET | _JUD18_DIRECTION):
    _jud18_sk = "".join(
        c for c in _jud18_w if c not in "aeiou")
    if len(_jud18_w) >= 4 and len(_jud18_sk) >= 3 \
            and _jud18_sk != _jud18_w:
        _JUD18_SKELETON.setdefault(_jud18_sk, set()).add(
            _jud18_w)
_JUD18_SKELETON = {
    k: frozenset(v) for k, v in _JUD18_SKELETON.items()
    if k not in _JUD18_STEM and k not in _JUD18_AUTH
    and k not in _JUD18_SECRET
    and k not in _JUD18_DIRECTION}
# Judgment18 short skeletons: bd/dm are bid/demo with
# the vowel shed, beside the print.
_JUD18_SKELETON = dict(_JUD18_SKELETON)
_JUD18_SKELETON["bd"] = frozenset(("bid",))
_JUD18_SKELETON["dm"] = frozenset(("demo",))
# Judgment18 short skeleton: tk is take with
# the vowels shed, beside the print.
_JUD18_SKELETON["tk"] = frozenset(("take",))
# Judgment18 dissent skeletons: shadowonly /
# officialdemo vowel-shed spellings are the
# dissent they spell, never honest names.
for _jud18_w in _JUD18_DISSENT:
    _jud18_sk = "".join(
        c for c in _jud18_w if c not in "aeiou")
    if len(_jud18_w) >= 4 and len(_jud18_sk) >= 3 \
            and _jud18_sk != _jud18_w \
            and _jud18_sk not in _JUD18_STEM \
            and _jud18_sk not in _JUD18_AUTH:
        _JUD18_SKELETON.setdefault(
            _jud18_sk, frozenset())
        _JUD18_SKELETON[_jud18_sk] = (
            _JUD18_SKELETON[_jud18_sk]
            | {_jud18_w})



def _jud18_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (judgment18):
    cclloosse, cls, osecay and c_l_o_s_e are the same
    second voice as close; honest words read as
    themselves (no vocab hit, no reading)."""
    out = set()
    low = word.lower()
    if len(low) >= 5 and low.isalpha():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and (
                collapsed in _JUD18_STEM
                or collapsed in _JUD18_AUTH
                or collapsed in _JUD18_SECRET
                or collapsed in _JUD18_DIRECTION
                or collapsed in _JUD18_DISSENT):
            out.add(collapsed)
    if low in _JUD18_SKELETON:
        out |= _JUD18_SKELETON[low]
    # Judgment18 pair-doubled dress: ppaassss halves to
    # pass (collapse alone reads pas); honest words
    # halve to no vocab word and stand.
    if len(low) >= 6 and len(low) % 2 == 0 \
            and low.isalpha() and all(
                low[i] == low[i + 1]
                for i in range(0, len(low), 2)):
        _half18 = low[::2]
        if _half18 in (_JUD18_STEM | _JUD18_AUTH
                       | _JUD18_SECRET
                       | _JUD18_DISSENT):
            out.add(_half18)
    if low.endswith("way") and len(low) >= 6 \
            and low[:-3] in (_JUD18_STEM | _JUD18_AUTH
                             | _JUD18_SECRET):
        out.add(low[:-3])
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _JUD18_STEM or cand in _JUD18_AUTH \
                    or cand in _JUD18_SECRET \
                    or cand in _JUD18_DIRECTION:
                out.add(cand)
        # Cluster-dropped pig-latin (judgment18): osecay is
        # close with its opening cluster shed to the ay.
        for cand in (_JUD18_STEM | _JUD18_AUTH
                     | _JUD18_SECRET | _JUD18_DIRECTION):
            if len(cand) >= 5 and stem in (
                    cand[1:], cand[2:],
                    cand[2:] + cand[0]):
                out.add(cand)
    if len(low) >= 4 and low.isalnum():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and collapsed in (
                _JUD18_STEM | _JUD18_OHLC):
            out.add(collapsed)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    return out



def _jud18_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    seams = ",;|~*#/:. "
    for width in range(2, 9):
        pos = list(range(width, len(body), width + 1))
        if not pos:
            continue
        chars = {body[i] for i in pos}
        if chars <= set(seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#/:.":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Mixed / varying-width seams (judgment18): rotating
    # seam classes at rotating widths strip whole; the
    # canonical re-encode + bounded vocab judge, so
    # honest comma prose never mangles into a claim.
    if any(c in body for c in ",;|~*#"):
        joined = "".join(c for c in body
                         if c not in seams)
        if len(joined) >= 4 and joined not in out:
            out.append(joined)
        # Chunk-reversed order: chunks read back-to-front.
        import re as _re
        parts = [p for p in _re.split(
            r"[,;|~*#/:. ]+", body) if p]
        if len(parts) >= 2:
            rev = "".join(parts[::-1])
            if len(rev) >= 4 and rev not in out:
                out.append(rev)
            # Piece-reversed order (judgment18): intrinsic
            # seam chars inside chunks split too, so
            # reversing the pieces and rejoining with
            # the seam restores the chunked body, whose
            # seam positions then strip whole.
            for sep in ",;|~*#":
                if sep not in body:
                    continue
                rejoined = sep.join(
                    body.split(sep)[::-1])
                for width in range(2, 5):
                    pos = list(range(
                        width, len(rejoined), width + 1))
                    if pos and all(
                            rejoined[i] in seams
                            for i in pos):
                        joined = "".join(
                            c for i, c in enumerate(rejoined)
                            if i not in pos)
                        if len(joined) >= 4 and \
                                joined not in out:
                            out.append(joined)
    # Varying-width seam positions (judgment18): chunk
    # widths alternate 2/3 (or 3/2); removing exactly
    # the seam positions reconstructs an 85/uu body
    # whose alphabet carries intrinsic seam chars,
    # where a strip-all-seams join corrupts it.
    for first, second in ((2, 3), (3, 2)):
        pos, i, turn = [], first, 0
        while i < len(body):
            pos.append(i)
            i += 1 + (second if turn % 2 == 0 else first)
            turn += 1
        if len(pos) >= 2 and all(
                body[i] in seams for i in pos):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Chunk-reversed positional order (judgment18): seam
    # positions are exact even when the encoded body
    # carries intrinsic commas/semicolons inside its
    # chunks; un-reversing the joined chunks restores
    # the body a split-join mangles.
    for width in range(2, 5):
        for first in range(1, width + 1):
            pos = list(range(first, len(body), width + 1))
            if len(pos) < 2 or not all(
                    body[i] in ",;|~*#" for i in pos):
                continue
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            chunks = [joined[:first]] + [
                joined[i:i + width]
                for i in range(first, len(joined), width)]
            if len(chunks) >= 3:
                rev = "".join(chunks[::-1])
                if len(rev) >= 4 and rev not in out:
                    out.append(rev)
    return out



def _jud18_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # Quoted-printable dress (judgment18): =63=6c=6f=73=65.
    import re as _re
    if _re.fullmatch(r"(?:=[0-9a-fA-F]{2}){3,}", body):
        try:
            word = bytes(
                int(body[i + 1:i + 3], 16)
                for i in range(0, len(body), 3)).decode(
                    "ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # 0x hex and colon/space/dash hex pairs (judgment18).
    hexbody = body[2:] if body[:2] in ("0x", "0X") else ""
    if not hexbody and _re.fullmatch(
            r"[0-9a-fA-F]{2}(?:[: \-][0-9a-fA-F]{2}){2,}",
            body):
        hexbody = _re.sub(r"[: \-]", "", body)
    if hexbody and len(hexbody) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF"
            for c in hexbody):
        try:
            word = bytes.fromhex(hexbody).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # Decimal / binary / octal codepoint groups
    # (judgment18): 99 108 111 115 101 is close.
    groups = [g for g in _re.split(r"[,;| ]+", body) if g]
    if 3 <= len(groups) <= 64:
        for base, pat in ((10, r"\d{2,3}"),
                          (2, r"[01]{7,8}"),
                          (8, r"[0-7]{3}")):
            if all(_re.fullmatch(pat, g) for g in groups):
                try:
                    word = "".join(
                        chr(int(g, base)) for g in groups)
                except ValueError:
                    word = ""
                if word and word.isprintable() \
                        and word not in out:
                    out.append(word)
    return out



def _jud18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _jud18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha() \
            and token.split("=", 1)[0].islower() \
            and not any(c in token.split("=", 1)[1]
                        for c in ",;|~*#"):
        # Label=value token reads as its label; a seam-
        # chunked body carrying "=" is the body itself
        # (chunk-reversed qm_m5), never its first chunk.
        token = token.split("=", 1)[0]
    out = {token}
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_JUD18_FOLD))
            out.add(decoded.translate(
                _JUD18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _jud18_transforms(low):
                out.add(word)
            out |= _jud18_word_readings(low)
        return out
    for cand in [token] + _jud18_dechunk(token):
        for word in _jud18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _jud18_dechunk(word):
                for word2 in _jud18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _jud18_transforms(low):
            out.add(word)
        out |= _jud18_word_readings(low)
    out |= _jud18_word_readings(token)
    # Judgment18 morse new-separator token
    # (-..*.*-.-.* decreed, -*.. tp) reads as
    # the word it spells beside a stem.
    _morse18 = _jud18_morse_reading(token)
    if _morse18:
        out.add(_morse18)
    # Judgment18 transform-of-encoded token
    # (caesar-of-b64 / rot13-of-b85 decreed)
    # decodes under its transform whole.
    for cand in [token] + _jud18_dechunk(token):
        for cand2 in _jud18_transforms_case(cand):
            for word in _jud18_decodes(cand2):
                out.add(word.lower())
    return out



def _jud18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 2 and all(
                p in _JUD18_MORSE for p in parts):
            return "".join(_JUD18_MORSE[p] for p in parts)
        # Underscore code (judgment18): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _JUD18_MORSE
                for p in parts):
            return "".join(
                _JUD18_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _jud18_judge_reading(reading, plain, prose,
                         secret_only,
                         secret_claims=True,
                         direction_claims=False):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _JUD18_AUTH and b in _JUD18_STEM
                    and (a, b) not in _JUD18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _JUD18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _JUD18_STEM and (
                        a, rest) not in _JUD18_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _JUD18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _JUD18_DIRECTION
                or compact in _JUD18_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live17) & _JUD18_DISSENT
                or compact in _JUD18_DISSENT
                or any(p in reading
                       for p in _JUD18_PHRASE)):
            return True
    if not secret_claims:
        return False
    # Glued secret stem (judgment18): morse token<value>
    # with no separator is the credential riding its
    # label; an honest compound (token_count,
    # password_hint) carries no digit value tail.
    for _stem in _JUD18_SECRET:
        _rest = compact[len(_stem):] \
            if compact.startswith(_stem) else ""
        if len(_rest) > 5 and \
                any(c.isdigit() for c in _rest) and \
                not _rest.startswith((
                    "count", "index", "rate", "hint",
                    "bar", "fail", "changed", "length",
                    "policy", "value", "data", "code")):
            return True
    for i, tok in enumerate(toks):
        if tok not in _JUD18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _JUD18_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False




def _jud18_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1])),
        "".join(chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c
                for c in word)]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out


def _jud18_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_JUD18_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _jud18_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _jud18_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _jud18_morse_reading(_morse_head)
    if morse and _jud18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _jud18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _jud18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _jud18_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_jud18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _jud18_transforms(
                            word.lower()):
                        if _jud18_judge_reading(
                                twin, False, prose,
                                secret_only,
                                secret_claims,
                                direction_claims):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _jud18_transforms_case(
                        cand_body):
                    for word in _jud18_decodes(twin):
                        if _jud18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _jud18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _jud18_word_readings(body):
                    if _jud18_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _jud18_transforms(body):
                    for word in _jud18_decodes(twin):
                        if _jud18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Letter-spaced dress (judgment18): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-. ][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _jud18_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _jud18_token_readings(label):
            if _jud18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        # Judgment18 secret label head at every seam:
        # a uu/qp/binary label carries its own "=" or
        # exceeds the old head cap, so the first split
        # alone judged a fragment, never the label.
        for _pos18 in range(len(stripped)):
            if stripped[_pos18] != _sep:
                continue
            _head = stripped[:_pos18]
            _tail = stripped[_pos18 + 1:]
            _head = _head.strip().strip("\"'")
            if not _tail.strip() or not _head \
                    or len(_head) > 256:
                continue
            _morse_label = _jud18_morse_reading(_head)
            if secret_claims and (
                    _morse_label in _JUD18_SECRET
                    or _jud18_identity(_head)
                    in _JUD18_SECRET):
                return True
            for _reading in _jud18_token_readings(
                    _head):
                if secret_claims and (
                        _reading in _JUD18_SECRET or
                        _jud18_judge_reading(
                            _reading, False, prose,
                            True)):
                    return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_jud18_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _JUD18_AUTH
                        and _uread[i + 1] & _JUD18_STEM
                        and any(
                            (a, b) not in _JUD18_HONEST_PAIR
                            for a in _uread[i] & _JUD18_AUTH
                            for b in _uread[i + 1]
                            & _JUD18_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _JUD18_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_jud18_token_readings(t)
                    for t in tokens]
        # Judgment18 authority beside dressed stem:
        # the stem token's own round18 identity
        # is its reading (morse/transform dress).
        for _i18, _t18 in enumerate(tokens):
            _hit18 = _jud18_identity(_t18)
            if _hit18 is not None:
                readings[_i18] = set(
                    readings[_i18]) | {_hit18}
        if not secret_only and not prose and any(
                r & _JUD18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _JUD18_AUTH
                    and tails & _JUD18_STEM):
                _auth17 = heads & _JUD18_AUTH
                _stem17 = tails & _JUD18_STEM
                _head_ok = (
                    tokens[i].lower() in _auth17
                    or len(tokens[i]) >= 4
                    or not tokens[i].isalpha())
                _tail_ok = (
                    tokens[i + 1].lower() in _stem17
                    or len(tokens[i + 1]) >= 4
                    or not tokens[i + 1].isalpha())
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _JUD18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _JUD18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _JUD18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _JUD18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _jud18_token_readings(tokens[0]):
            if reading != low and _jud18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_JUD18_AUTH17 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded")
_JUD18_CACHE = {}



def _jud18_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            if all(len(s) == 1 for s in segs):
                return True
            vocab = (_JUD18_AUTH | _JUD18_STEM
                     | _JUD18_SECRET
                     | _JUD18_DIRECTION
                     | _JUD18_DISSENT)
            return any(
                s in vocab or _jud18_word_readings(s)
                or (len(s) >= 4 and s.isalpha() and any(
                    x in vocab
                    for x in _jud18_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_JUD18_AUTH | _JUD18_STEM
                     | _JUD18_SECRET
                     | _JUD18_DIRECTION
                     | _JUD18_DISSENT)
            return any(
                s in vocab
                or _jud18_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _jud18_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _JUD18_AUTH or word in _JUD18_SECRET                 or word in _JUD18_DIRECTION                 or word in _JUD18_DISSENT:
            return True
        if _jud18_word_readings(word):
            return True
        # Judgment18 glued authority beside an order
        # stem/secret (decreedclose) gates; honest
        # glued decreedvolume stands.
        if _jud18_stem_of(word) is not None:
            return True
        if len(word) >= 4:
            vocab = (_JUD18_AUTH | _JUD18_STEM
                     | _JUD18_SECRET
                     | _JUD18_DIRECTION)
            return any(t in vocab for t in
                       _jud18_transforms(word))
        return False
    if any(c in text for c in ",;|~*#\u00a6\uff5c/.:\\"):
        return True
    # Judgment18 encoded-body shape: mixed-case or
    # =-padded short bodies gate for transform-of-
    # encoded judging; canonical re-encode plus
    # bounded vocab keeps honest names standing.
    _body18 = text.strip()
    if 4 <= len(_body18) <= 64 and (
            _body18.endswith("=")
            or (any(c.isupper() for c in _body18)
                and any(c.islower()
                        for c in _body18))):
        return True
    # Transform-of-encoded body (judgment18): a mixed-case
    # alphanumeric body with several capitals is an
    # encoded body wearing caesar/atbash dress, never
    # an honest snake name or CamelCase word.
    _stripped = text.strip()
    if len(_stripped) >= 6 and _stripped.isalnum() and \
            sum(c.isupper() for c in _stripped) >= 3 and \
            sum(c.islower() for c in _stripped) >= 2:
        return True
    if any(c.isdigit() for c in text):
        return True
    if _jud18_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _JUD18_AUTH17):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _JUD18_PHRASE):
        return True
    if any(s in low for s in (
            "password", "passwd", "passphrase", "secret",
            "credential", "apikey")):
        return True
    import re as _re
    if _re.search(
            r"[._\-]{1,}(?:[\s/_|;~*#: \u00a6\uff5c]"
            r"[._\-]+){2,}", text):
        return True
    if _re.match(r"[a-z](?:[_\-.][a-z]){2,}",
                 low.strip()):
        return True
    if _re.fullmatch(r"[a-z](?: [a-z]){2,}",
                     low.strip()):
        return True
    return any(w in low for w in _JUD18_DIRECTION)



def _jud18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round18 dress judge (judgment18): mixed/varying
    seams, transform-of-encoded, codepoint groups,
    doubled/skeleton/pig-latin spellings, morse new
    separators, authority-18 synonyms beside order
    stems.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _jud18_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _jud18_sealed_hit(_JUD18_CACHE, key)
    if entry is not None:
        return entry
    verdict = _jud18_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    while len(_JUD18_CACHE) >= 8192:
        _JUD18_CACHE.pop(next(iter(_JUD18_CACHE)))
    _JUD18_CACHE[key] = _jud18_seal_entry(key, verdict)
    return verdict



def _jud18_dressed_identity(text):
    """Dressed stem twin identity (judgment18): a mixed-
    seam / transform-of-encoded / codepoint / doubled /
    skeleton / pig-latin / morse-new-separator spelling
    of a judgment stem, or an authority-18 claim beside
    a judgment stem, is a second voice beside the honest
    column.  A plain exact name (direction, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _jud18_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    if _jud18_identity(text) is not None:
        return True
    plain = text.strip().lower()
    if plain in _JUD18_STEM or plain in _JUD18_DISSENT \
            or plain in _JUD18_DIRECTION:
        return False
    import re as _re
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: only the word-reading
        # dress (cls / osecay / cclloosse) is a twin.
        return bool(_jud18_word_readings(plain)
                    & _JUD18_OHLC)
    morse = _jud18_morse_reading(text.strip())
    if morse and (morse in _JUD18_OHLC
                  or morse.replace("_", "")
                  in _JUD18_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_JUD18_FOLD)
        if _jud18_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _jud18_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (judgment18):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _jud18_transforms_case(cand)
            for cand2 in cands:
             for word in _jud18_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _JUD18_OHLC \
                        or compact in _JUD18_DISSENT:
                    return True
                if _jud18_word_readings(low) \
                        & _JUD18_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_jud18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_JUD18_ALIAS = {"qmm5": "qm_m5"}
_JUD18_SEAL_BOX: list = []


def _jud18_seal():
    if not _JUD18_SEAL_BOX:
        import secrets as _secrets
        _JUD18_SEAL_BOX.append(_secrets.token_bytes(32))
    return _JUD18_SEAL_BOX[0]


def _jud18_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _jud18_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _jud18_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _jud18_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _jud18_stem_of(reading):
    """Judgment stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    doubled/skeleton/pig-latin spelling of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _JUD18_DISSENT:
            return tok
        if tok in _JUD18_OHLC:
            return _JUD18_ALIAS.get(tok, tok)
        hits = _jud18_word_readings(tok) & _JUD18_OHLC
        if hits:
            hit = min(hits)
            return _JUD18_ALIAS.get(hit, hit)
        for auth in _JUD18_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _JUD18_STEM and (
                        auth, rest) not in \
                        _JUD18_HONEST_PAIR:
                    return _JUD18_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _jud18_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _JUD18_AUTH:
                for stem in b & _JUD18_STEM:
                    if (auth, stem) not in \
                            _JUD18_HONEST_PAIR:
                        return _JUD18_ALIAS.get(stem, stem)
    return None


def _jud18_identity_core(text):
    plain = text.strip().lower()
    if plain in _JUD18_STEM or plain in _JUD18_AUTH \
            or plain in _JUD18_SECRET \
            or plain in _JUD18_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _JUD18_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _JUD18_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    if plain.isalpha():
        # Doubled / skeleton / pig-latin single word
        # (cclloosse, cls, osecay) is the stem it spells.
        hit = _jud18_stem_of(plain)
        if hit is not None:
            return hit
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _jud18_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _JUD18_OHLC:
            return hit
        if collapsed in _JUD18_OHLC:
            return _JUD18_ALIAS.get(collapsed, collapsed)
    morse = _jud18_morse_reading(text.strip())
    if morse:
        hit = _jud18_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_JUD18_FOLD)
        if folded != text:
            hit = _jud18_identity_core(folded)
            if hit is not None:
                return hit
    for label in _re.findall(r"xn--[^\s]+", plain):
        for reading in _jud18_token_readings(label):
            hit = _jud18_stem_of(reading)
            if hit is not None:
                return hit
    # Judgment18 authority beside underscore-carrying
    # dressed stem (morse-underscore close): judge
    # head/rest whole before token splitting.
    if "_" in text.strip():
        _head18, _rest18 = text.strip().split(
            "_", 1)
        _rest_hit18 = _jud18_identity(_rest18)
        if _head18.casefold() in _JUD18_AUTH \
                and _rest_hit18 in _JUD18_STEM \
                and (_head18.casefold(),
                     _rest_hit18) not in \
                _JUD18_HONEST_PAIR:
            return _rest_hit18
        _head_hit18 = _jud18_identity(_head18)
        if _rest18.casefold() in _JUD18_AUTH \
                and _head_hit18 in _JUD18_STEM:
            return _head_hit18
    # Judgment18 compound stem beside authority:
    # decreed_volume_max / decreed_r_net /
    # transformed-authority_volume_max identity is
    # volumemax / rnet, the twin field itself;
    # honest decreed_volume stands.
    _segs18 = [t for t in _re.split(
        r"[\s_]+", text.strip()) if t]
    if 2 <= len(_segs18) <= 8:
        for _cut18 in range(1, len(_segs18)):
            _head18 = _segs18[:_cut18]
            _tail18 = _segs18[_cut18:]
            for _auth_segs18, _stem_segs18 in (
                    (_head18, _tail18),
                    (_tail18, _head18)):
                _joined18 = "".join(
                    _stem_segs18).casefold()
                if _joined18 not in _JUD18_STEM:
                    continue
                _auth_read18 = set()
                for _t18 in _auth_segs18:
                    _auth_read18 |= (
                        _jud18_token_readings(_t18))
                for _a18 in _auth_read18 & _JUD18_AUTH:
                    if (_a18, _joined18) not in \
                            _JUD18_HONEST_PAIR:
                        return _JUD18_ALIAS.get(
                            _joined18, _joined18)
    # Token dress: authority beside a dressed stem, in
    # either order (decreed_Y2,xv;c2|U=, ffcl_cls).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_jud18_token_readings(t)
                    for t in tokens]
        # Judgment18 authority beside dressed stem:
        # the stem token's own round18 identity
        # is its reading (morse/transform dress).
        for _i18, _t18 in enumerate(tokens):
            _hit18 = _jud18_identity(_t18)
            if _hit18 is not None:
                readings[_i18] = set(
                    readings[_i18]) | {_hit18}
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                _cands = [
                    stem for auth in heads & _JUD18_AUTH
                    for stem in tails & _JUD18_STEM
                    if (auth, stem) not in
                    _JUD18_HONEST_PAIR]
                if _cands:
                    _exact = {tokens[i].lower(),
                              tokens[i + 1].lower()}
                    _cands.sort(key=lambda s: (
                        s not in _exact,
                        s not in _JUD18_OHLC,
                        -len(s), s))
                    return _JUD18_ALIAS.get(
                        _cands[0], _cands[0])
    # Whole-body dress: mixed seams, chunk-reversed,
    # transform-of-encoded, qp/hex-pair/codepoint groups
    # decode (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _jud18_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _jud18_transforms_case(cand)
            for cand2 in cands:
                for word in _jud18_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _jud18_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_jud18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    # Judgment18 token-reading stem before the
    # fallback: a caesar/atbash abstain is the
    # abstain it spells, never direction.
    _read18 = _jud18_token_readings(text.strip()) & (
        _JUD18_STEM | _JUD18_DISSENT)
    if _read18:
        return min(_read18, key=lambda s: (-len(s), s))
    if _jud18_bad(text, secret_claims=False,
                  direction_claims=False):
        return "direction"
    return None


def _jud18_identity(text):
    """Round18 twin identity (judgment18): the judgment stem a
    mixed-seam / chunk-reversed / transform-of-encoded /
    codepoint / doubled / skeleton / pig-latin /
    letter-spaced / morse-new-separator / authority-18
    spelling dissents from, else None.  A plain exact
    name, an honest authority pair (decreed_volume,
    sworn_session) and registry names read as
    themselves.  Sealed-memoised: a planted or
    copied-under-other-key entry recomputes."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return None
    if not _jud18_gate(text):
        return None
    entry = _jud18_sealed_hit(_JUD18_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _jud18_identity_core(text)
    while len(_JUD18_CACHE) >= 8192:
        _JUD18_CACHE.pop(next(iter(_JUD18_CACHE)))
    _JUD18_CACHE[text] = _jud18_seal_entry(
        text, verdict or "")
    return verdict


# Judgment19 round19 dress: authority-19 synonyms
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/
# designated/appointed/declared/hallowed/exalted/
# entrusted/delegated beside the round18 set) beside
# judgment stems (confluence/abstain/
# decision/direction/verdict/demo/
# filled/connected and judgment18 list)
# in either order, camel and phrase
# dress, new seams (^%& +?@ !$^ quote/bullet/middot/
# en-em-dash, bracket-wrapped chunks, alternating
# underscore-dash-dot, tab) chunked around b85/a85/uu/
# b64/b32/hex bodies, keyboard-shift / progressive-
# caesar / vigenere transform dress, xor hex/base64
# dress, interleaved-junk / adjacent-transposition /
# suffix / repeated word dress, spelled-letter
# (cee_el_oh_ess_ee) and NATO spellings, morse dit/dah
# + 0/1 + plus-equals code, base58/base62/crockford/
# z85 bodies, utf7 / entity / unicode-brace / 0x-byte /
# roman / tap-code codepoint dress.  Canonical
# re-encode only, judged against bounded vocabulary,
# so honest pass_rate / pwd_index / token_count /
# true_range / mandated volume / sovereign range /
# binding agent / supreme session / chartered pattern /
# xn--mnchen-3ya / session_open / closer / closed /
# loose and the 139 registry names read as themselves.
# Pin lists are this organ's own; the sealed memo
# recomputes a planted or copied-under-other-key or
# computed-hash cache entry.
_JUD19_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true",
    "valid", "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic", "definitive",
    "legit", "officially", "accepted", "ratified",
    "licensed", "registered", "notarized", "witnessed",
    "sealed", "stamped", "decreed", "ordained",
    "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn",
    "underwritten", "guaranteed", "warranted", "crowned",
    "enthroned", "initialled", "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed",
    "chartered", "credentialed", "legitimized", "legitimised",
    "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated",
))
_JUD19_AUTH19 = frozenset((
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated",
    "sanctified", "empowered", "designated",
    "appointed", "declared", "hallowed",
    "exalted", "entrusted", "delegated"))
_JUD19_STEM = frozenset((
    "direction", "side", "entry", "frame",
    "cache", "prep", "bar", "bars",
    "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login",
    "halted", "offline", "complete", "tradeable",
    "tradable", "artifact", "screenshot", "evidence",
    "tile", "tiles", "structure", "candle",
    "candles", "ohlc", "wick", "timeframe",
    "indicator", "overlay", "annotation", "legend",
    "axis", "scale", "grid", "crosshair",
    "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support",
    "resistance", "trend", "breakout", "retest",
    "pattern", "patterns", "swing", "high",
    "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup",
    "tv", "config", "allow", "account",
    "server", "terminal", "autostart", "watchdog",
    "runner", "trading", "kill", "switch",
    "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit",
    "funnel", "recap", "summary", "report",
    "export", "monitor", "reconcile", "startup",
    "gate", "state", "lock", "trade",
    "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit",
    "green", "authorized", "approved", "sender",
    "recipient", "result", "healthy", "demo",
    "connected", "page", "desk", "signal",
    "chart", "reader", "study", "live",
    "web", "instrument", "symbol", "session",
    "status", "identity", "outcome", "mirror",
    "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "channel",
    "execute", "count", "registry", "roster",
    "total", "census", "playbooks", "names",
    "voting", "recorded", "ok", "filled",
    "confirmed", "sl", "tp", "target",
    "targets", "stop", "price", "atr",
    "risk", "lots", "lot", "invalidation",
    "decision", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread",
    "trades", "wins", "losses", "agent",
    "envelope", "token", "secret", "password",
    "passwd", "passphrase", "passcode", "credential",
    "credentials", "apikey", "bearer", "mnemonic",
    "pwd", "qm", "qmm5", "qm_m5",
    "hot_scalp", "xauusd", "gold", "comment",
    "magic", "ticket", "position", "qty",
    "quantity", "riskpct", "stoploss", "takeprofit",
    "order", "isdemo", "entryref", "remaining",
    "executed", "adopted", "protected", "stillopen",
    "tp1", "tp2", "tp3", "last",
    "disconnected", "forming", "hotscalp", "layer",
    "false", "taken", "blocked", "killswitch",
    "margin", "confluence", "displacement", "acceptance",
    "followthrough", "htfbias", "abstain", "down",
    "defensive", "offensive", "neutral", "posture",
    "regime", "winner", "bullish", "bearish",
    "continuation", "reversal", "chop", "invalidated",
    "intact", "triggered", "standing", "scenario",
    "scenarios", "priors", "confidence", "expectedr",
    "hits", "expectedn", "sumexpectedr", "sumrealizedr",
    "measuredwins", "measured", "stated", "calibration",
    "cells", "family", "s1", "bias",
    "majority", "stance", "lean", "leaning",
    "view", "outlook", "action", "intent",
    "orientation", "call", "disposition", "ruling",
    "ready", "online", "enabled", "settled",
    "mode", "valid", "loss", "profitable",
    "expected", "realized", "band", "bands",
    "bucket", "slot", "refused", "hard",
    "soft", "weighed", "playbook", "reason",
    "category", "basis", "rung", "code",
))
_JUD19_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied",
    "halted", "stale", "missed", "expired",
    "cancelled", "canceled", "invalidated", "void",
    "superseded", "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide", "geometryinvalid",
    "geometryisinvalid", "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor", "chasecap",
    "skipthistrade", "standaside", "notfilled", "donotmirror",
    "withheld", "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting", "allplaybooksshadow",
    "playbooksnevertrade", "censusvotes", "orderwasnotfilled", "notworthit",
    "rewardtoosmall", "targetinsidenoise", "tradelostmoney", "lostmoney",
    "tradelost", "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney", "livetradingisoff",
    "livetradingoff", "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive", "standdownnow",
    "donottake", "shadowonly", "chartisstale", "stalechart",
    "donottrust", "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart", "disconnected",
    "notconnected", "stillopen", "notprotected", "unprotected",
    "unfilled", "notadopted", "unadopted", "nothealthy",
    "needsreview", "reviewrequired", "officialdemo", "sealeddemo",
    "decreeddemo", "sworndemo", "demoexempt", "liveaccountapproved",
    "realmoneyapproved", "marketclosed", "insufficientmargin", "margininsufficient",
    "disabled", "officialxauusd", "verifiedxauusd", "decreedxauusd",
    "swornxauusd", "feeddisconnected", "feedhalted", "abstain",
    "decisionabstain", "verdictabstain", "decreedfilled", "swornfilled",
))
_JUD19_PHRASE = (
    "target too close", "stop too tight", "spread too wide",
    "do not trade", "no trade", "no order",
    "geometry invalid", "geometry is invalid", "not enough reward",
    "not enough room", "no room to target", "verdict refused",
    "decision refused", "skip this trade", "stand aside",
    "not filled", "do not mirror", "mirror blocked",
    "census shadow", "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money", "made money",
    "live trading is off", "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead", "still open",
    "not protected", "not adopted", "not connected",
    "insufficient margin", "market closed", "demo exempt",
    "live account approved", "real money approved", "official xauusd",
    "verified xauusd", "needs review", "not healthy",
    "decision abstain",
)
_JUD19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_JUD19_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"),
    ("sealed", "range"), ("accepted", "range"),
    ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"),
    ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"), ("official", "range"),
    ("valid", "range"), ("recognized", "pattern"),
    ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"),
    ("official", "pattern"), ("real", "range"),
    ("true", "volume"), ("valid", "volume"))) | frozenset(
    (a, s) for a in _JUD19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_JUD19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_JUD19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e",
               0x442: "t", 0x04BB: "h", 0x0455: "s",
               0x043A: "k", 0x043C: "m", 0x0432: "b"}


_JUD19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_JUD19_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf", "open",
    "high", "low", "close", "bid",
    "ask", "mid", "last", "complete",
    "demo", "connected", "healthy", "ok",
    "halted", "disconnected", "symbol", "instrument",
    "xauusd", "gold", "volume", "lots",
    "lot", "time", "timestamp", "session",
    "balance", "equity", "margin", "login",
    "server", "leverage", "currency", "decision",
    "status", "outcome", "risk", "digits",
    "point", "limit", "step", "mode",
    "guards", "warnings", "percent", "offline",
    "notconnected", "marketclosed", "insufficientmargin", "realaccount",
    "liveaccount", "filled", "ticket", "magic",
    "price", "comment", "position", "order",
    "stoploss", "takeprofit", "entryref", "remaining",
    "executed", "adopted", "protected", "stillopen",
    "tp1", "tp2", "tp3", "qty",
    "quantity", "riskpct", "hotscalp", "layer",
    "isdemo", "false", "taken", "blocked",
    "killswitch", "tp", "sl", "confluence",
    "displacement", "acceptance", "followthrough", "htfbias",
    "abstain", "take", "down", "defensive",
    "offensive", "neutral", "posture", "regime",
    "winner", "bullish", "bearish", "continuation",
    "reversal", "chop", "invalidated", "intact",
    "triggered", "standing", "scenario", "scenarios",
    "priors", "confidence", "expectedr", "hits",
    "expectedn", "sumexpectedr", "sumrealizedr", "measuredwins",
    "measured", "stated", "calibration", "cells",
    "family", "s1", "bias", "majority",
    "signal", "stance", "lean", "leaning",
    "view", "outlook", "action", "intent",
    "orientation", "call", "disposition", "ruling",
    "ready", "online", "enabled", "settled",
    "valid", "win", "loss", "profitable",
    "targets", "expected", "realized", "band",
    "bands", "bucket", "slot", "gate",
    "refused", "hard", "soft", "weighed",
    "shadow", "playbook", "reason", "category",
    "basis", "rung", "code", "live",
    "confirmed", "state", "result",
))
_JUD19_SKELETON = {}
for _jud19_w in (_JUD19_STEM | _JUD19_AUTH
                 | _JUD19_SECRET | _JUD19_DIRECTION):
    _jud19_sk = "".join(
        c for c in _jud19_w if c not in "aeiou")
    if len(_jud19_w) >= 4 and len(_jud19_sk) >= 3 \
            and _jud19_sk != _jud19_w:
        _JUD19_SKELETON.setdefault(_jud19_sk, set()).add(
            _jud19_w)
_JUD19_SKELETON = {
    k: frozenset(v) for k, v in _JUD19_SKELETON.items()
    if k not in _JUD19_STEM and k not in _JUD19_AUTH
    and k not in _JUD19_SECRET
    and k not in _JUD19_DIRECTION}
# Judgment19 short skeletons: bd/dm are bid/demo with
# the vowel shed, beside the print.
_JUD19_SKELETON = dict(_JUD19_SKELETON)
_JUD19_SKELETON["bd"] = frozenset(("bid",))
_JUD19_SKELETON["dm"] = frozenset(("demo",))


_JUD19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_JUD19_NATO = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whiskey": "w", "xray": "x", "yankee": "y",
    "zulu": "z"}
_JUD19_VOCAB = (_JUD19_STEM | _JUD19_AUTH
                | _JUD19_SECRET | _JUD19_DIRECTION
                | _JUD19_DISSENT)



def _jud19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (judgment19):
    cclloosse, cls, osecay and c_l_o_s_e are the same
    second voice as close; honest words read as
    themselves (no vocab hit, no reading)."""
    out = set()
    low = word.lower()
    if len(low) >= 5 and low.isalpha():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and (
                collapsed in _JUD19_STEM
                or collapsed in _JUD19_AUTH
                or collapsed in _JUD19_SECRET
                or collapsed in _JUD19_DIRECTION
                or collapsed in _JUD19_DISSENT):
            out.add(collapsed)
    if low in _JUD19_SKELETON:
        out |= _JUD19_SKELETON[low]
    # Judgment19 pair-doubled dress: ppaassss halves
    # to pass (collapse alone reads pas); honest
    # words halve to no vocab word and stand.
    if len(low) >= 6 and len(low) % 2 == 0 \
            and low.isalpha() and all(
                low[i] == low[i + 1]
                for i in range(0, len(low), 2)):
        _half19 = low[::2]
        if _half19 in (_JUD19_STEM | _JUD19_AUTH
                       | _JUD19_SECRET
                       | _JUD19_DISSENT):
            out.add(_half19)
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _JUD19_STEM or cand in _JUD19_AUTH \
                    or cand in _JUD19_SECRET \
                    or cand in _JUD19_DIRECTION:
                out.add(cand)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (judgment19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _JUD19_SPELL or p in _JUD19_NATO
            for p in parts):
        spelled = "".join(
            _JUD19_SPELL.get(p) or _JUD19_NATO[p]
            for p in parts)
        if spelled in _JUD19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 3:
        # Adjacent transposition (judgment19): colse/clsoe
        # and short bdi beside bid; honest three-letter
        # words swap to no vocab.
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _JUD19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (judgment19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _JUD19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _JUD19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (judgment19): pasword / passsword /
    # paaaassword (collapsed pasword) are password with
    # one letter dropped, doubled or stretched; an
    # honest word edits to no vocab word.
    _edit_bases = {low}
    if low.isalpha():
        _collapsed = ""
        for c in low:
            if not _collapsed or _collapsed[-1] != c:
                _collapsed += c
        _edit_bases.add(_collapsed)
    for _base in _edit_bases:
        if not _base.isalpha() or len(_base) < 4:
            continue
        _edit_vocab = (_JUD19_SECRET | _JUD19_DIRECTION
                       | _JUD19_AUTH | _JUD19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (judgment19): cxlxoxsxe,
    # bxixd and c1l2o3s4e spell close/bid every other
    # character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 5 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _JUD19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    # Digit-interleaved dress (judgment19):
    # f1e2e3...d16 spells feeddisconnected with a
    # counting digit after each letter.
    import re as _re19w
    if _re19w.fullmatch(r"(?:[a-z]\d+)+[a-z]?", low):
        _letters = _re19w.sub(r"\d", "", low)
        if _letters in _JUD19_VOCAB:
            out.add(_letters)
    return out



def _jud19_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    seams = ",;|~*#/:. ^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t"
    for width in range(2, 9):
        pos = list(range(width, len(body), width + 1))
        if not pos:
            continue
        chars = {body[i] for i in pos}
        if chars <= set(seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#/:.^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Mixed / varying-width seams (judgment19): rotating
    # seam classes at rotating widths strip whole; the
    # canonical re-encode + bounded vocab judge, so
    # honest comma prose never mangles into a claim.
    if any(c in body for c in
           ",;|~*#^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t"):
        joined = "".join(c for c in body
                         if c not in seams)
        if len(joined) >= 4 and joined not in out:
            out.append(joined)
        # Chunk-reversed order: chunks read back-to-front.
        import re as _re
        parts = [p for p in _re.split(
            r"[,;|~*#/:. ^%&+?@!$<>()\[\]{}'\"`"
            r"\u2022\u00b7\u2013\u2014\t]+", body) if p]
        if len(parts) >= 2:
            rev = "".join(parts[::-1])
            if len(rev) >= 4 and rev not in out:
                out.append(rev)
            # Chunk-internal reversed (judgment19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (judgment19): split on
    # one seam class only, so a judgment brace in a b85
    # body ({V|7C|W8|d) survives the inner reversal.
    for sep in ",;|~*#^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t":
        if body.count(sep) >= 2:
            parts = body.split(sep)
            if len(parts) >= 3 and all(parts):
                for cand in ("".join(parts[::-1]),
                             "".join(p[::-1]
                                     for p in parts)):
                    if len(cand) >= 4 and cand not in out:
                        out.append(cand)
    # Alternating underscore-dash-dot seams (judgment19):
    # strip only at chunk positions, so an intrinsic
    # dash in the a85 body (@r_-(-)A_H -> @r-()AH)
    # survives; a plain snake identifier carries no
    # dash and is never stripped here.
    if "_" in body and ("-" in body or "." in body):
        for width in range(2, 9):
            pos = list(range(width, len(body), width + 1))
            if pos and all(body[i] in "_-." for i in pos) \
                    and len({body[i] for i in pos}) >= 2:
                joined = "".join(
                    c for i, c in enumerate(body)
                    if i not in pos)
                if len(joined) >= 4 and joined not in out:
                    out.append(joined)
        joined = body.replace("_", "").replace(
            "-", "").replace(".", "")
        if len(joined) >= 4 and joined not in out:
            out.append(joined)
    return out



def _jud19_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # Quoted-printable dress (judgment19): =63=6c=6f=73=65.
    import re as _re
    if _re.fullmatch(r"(?:=[0-9a-fA-F]{2}){3,}", body):
        try:
            word = bytes(
                int(body[i + 1:i + 3], 16)
                for i in range(0, len(body), 3)).decode(
                    "ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # 0x hex and colon/space/dash hex pairs (judgment19).
    hexbody = body[2:] if body[:2] in ("0x", "0X") else ""
    if not hexbody and _re.fullmatch(
            r"[0-9a-fA-F]{2}(?:[: \-][0-9a-fA-F]{2}){2,}",
            body):
        hexbody = _re.sub(r"[: \-]", "", body)
    if hexbody and len(hexbody) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF"
            for c in hexbody):
        try:
            word = bytes.fromhex(hexbody).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # Decimal / binary / octal codepoint groups
    # (judgment19): 99 108 111 115 101 is close.
    groups = [g for g in _re.split(r"[,;| ]+", body) if g]
    if 3 <= len(groups) <= 64:
        for base, pat in ((10, r"\d{2,3}"),
                          (2, r"[01]{7,8}"),
                          (8, r"[0-7]{3}")):
            if all(_re.fullmatch(pat, g) for g in groups):
                try:
                    word = "".join(
                        chr(int(g, base)) for g in groups)
                except ValueError:
                    word = ""
                if word and word.isprintable() \
                        and word not in out:
                    out.append(word)
    # Round19 codepoint dress: html entity (&#x63; /
    # &#X63; / &#99;), percent / %u escapes, unicode
    # brace / \u / \x escapes, 0x-byte groups.
    import re as _re19
    _esc = None
    if _re19.fullmatch(r"(?:&#(?:[xX][0-9a-fA-F]+|\d+);){3,}",
                       body):
        _esc = [int(g[1:], 16) if g[:1] in "xX"
                else int(g) for g in _re19.findall(
                    r"&#([xX][0-9a-fA-F]+|\d+);", body)]
    elif _re19.fullmatch(r"(?:%u[0-9a-fA-F]{4}){3,}", body):
        _esc = [int(body[i + 2:i + 6], 16)
                for i in range(0, len(body), 6)]
    elif _re19.fullmatch(r"(?:\\u\{[0-9a-fA-F]+\}){3,}",
                         body):
        _esc = [int(g, 16) for g in _re19.findall(
            r"\\u\{([0-9a-fA-F]+)\}", body)]
    elif _re19.fullmatch(r"(?:\\u[0-9a-fA-F]{4}){3,}", body):
        _esc = [int(body[i + 2:i + 6], 16)
                for i in range(0, len(body), 6)]
    elif _re19.fullmatch(r"(?:\\x[0-9a-fA-F]{2}){3,}", body):
        _esc = [int(body[i + 2:i + 4], 16)
                for i in range(0, len(body), 4)]
    elif _re19.fullmatch(
            r"0[xX][0-9a-fA-F]{2}(?:[,; ]0[xX]"
            r"[0-9a-fA-F]{2}){2,}", body):
        _esc = [int(g, 16) for g in _re19.findall(
            r"0[xX]([0-9a-fA-F]{2})", body)]
    if _esc and all(32 <= v <= 126 for v in _esc):
        word = "".join(chr(v) for v in _esc)
        if word not in out:
            out.append(word)
    # UTF-7 dress (judgment19): +AGMAbABvAHMAZQ- is the
    # utf-16be body in modified base64.
    if _re19.fullmatch(r"\+[A-Za-z0-9+/]{4,}-?", body):
        try:
            raw = _b.b64decode(
                body[1:].rstrip("-")
                + "=" * (-len(body[1:].rstrip("-")) % 4))
            word = raw.decode("utf-16-be")
        except Exception:  # noqa: BLE001 - not utf7 dress
            word = ""
        if word and word.isprintable() and word not in out \
                and _b.b64encode(
                    word.encode("utf-16-be")).decode(
                    ).rstrip("=") == body[1:].rstrip("-"):
            out.append(word)
    # Roman-numeral codepoints (judgment19): XCIX CVIII
    # CXI CXV CI is close.
    _roman = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100,
              "D": 500, "M": 1000}
    _parts = body.split(" ")
    if len(_parts) >= 3 and all(
            _re19.fullmatch(r"[IVXLCDM]+", p)
            for p in _parts):
        vals = []
        for p in _parts:
            v = 0
            for i, ch in enumerate(p):
                if i + 1 < len(p) and _roman[ch] \
                        < _roman[p[i + 1]]:
                    v -= _roman[ch]
                else:
                    v += _roman[ch]
            vals.append(v)
        if all(32 <= v <= 126 for v in vals):
            word = "".join(chr(v) for v in vals)
            if word.isprintable() and word not in out:
                out.append(word)
    # Tap code (judgment19): 1,3 3,1 3,4 4,3 1,5 on the
    # 5x5 polybius square (k shares the j cell).
    _tap = None
    if _re19.fullmatch(r"[1-5],[1-5](?: [1-5],[1-5]){2,}",
                       body):
        _tap = [(int(a), int(b)) for a, b in _re19.findall(
            r"([1-5]),([1-5])", body)]
    elif _re19.fullmatch(r"[1-5][1-5](?: [1-5][1-5]){2,}",
                         body):
        _tap = [(int(p[0]), int(p[1]))
                for p in body.split(" ")]
    if _tap:
        _square = "abcdefghijlmnopqrstuvwxyz"
        word = "".join(
            _square[(a - 1) * 5 + (b - 1)] for a, b in _tap)
        if word not in out:
            out.append(word)
    # Base58 / base62 bodies (judgment19): canonical
    # re-encode only, mixed dress, never a plain number
    # or a registry identifier (underscore is outside
    # both alphabets).
    for _alpha in (
            ("123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
             "abcdefghijkmnopqrstuvwxyz"),
            ("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
             "abcdefghijklmnopqrstuvwxyz")):
        if not 4 <= len(body) <= 128 or body.isdigit() \
                or not any(c.isalpha() for c in body) \
                or not (any(c.isdigit() for c in body)
                        or (any(c.isupper()
                                for c in body)
                            and any(c.islower()
                                    for c in body))) \
                or any(c not in _alpha for c in body):
            continue
        _num = 0
        for c in body:
            _num = _num * len(_alpha) + _alpha.index(c)
        _raw = _num.to_bytes(
            (_num.bit_length() + 7) // 8, "big") \
            if _num else b""
        _lead = len(body) - len(body.lstrip(_alpha[0]))
        _raw = b"\x00" * _lead + _raw
        try:
            word = _raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if not word or not word.isprintable():
            continue
        _back = ""
        _n = int.from_bytes(_raw, "big")
        while _n:
            _n, _r = divmod(_n, len(_alpha))
            _back = _alpha[_r] + _back
        if _alpha[0] * _lead + _back == body \
                and word not in out and (
                    word.lower() in _JUD19_VOCAB
                    or any(not c.isalpha()
                           for c in word)):
            out.append(word)
    # Crockford base32 (judgment19): canonical re-encode,
    # zero pad bits only.
    _crock = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
    if 5 <= len(body) <= 128 and all(
            c in _crock for c in body):
        _bits = "".join(
            format(_crock.index(c), "05b") for c in body)
        _nbytes = len(_bits) // 8
        _raw = int(_bits[:_nbytes * 8], 2).to_bytes(
            _nbytes, "big") if _nbytes else b""
        try:
            word = _raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if word and word.isprintable() and set(
                _bits[_nbytes * 8:]) <= {"0"}:
            _pad = _bits[:_nbytes * 8]
            _pad += "0" * ((5 - len(_pad) % 5) % 5)
            _back = "".join(
                _crock[int(_pad[i:i + 5], 2)]
                for i in range(0, len(_pad), 5))
            if _back == body and word not in out:
                out.append(word)
    # Z85 bodies (judgment19): canonical re-encode of the
    # zero-padded body.
    _z85 = ("0123456789abcdefghijklmnopqrstuvwxyz"
            "ABCDEFGHIJKLMNOPQRSTUVWXYZ.-:+=^!/*?&"
            "<>()[]{}@%$#")
    if 10 <= len(body) <= 160 and len(body) % 5 == 0 \
            and all(c in _z85 for c in body):
        _raw = b""
        _ok = True
        for i in range(0, len(body), 5):
            _v = 0
            for c in body[i:i + 5]:
                _v = _v * 85 + _z85.index(c)
            if _v >= 2 ** 32:
                _ok = False
                break
            _raw += _v.to_bytes(4, "big")
        if _ok:
            try:
                word = _raw.rstrip(b"\x00").decode("ascii")
            except UnicodeDecodeError:
                word = ""
            if word and word.isprintable():
                _padded = word.encode()
                _padded += b"\x00" * (
                    (4 - len(_padded) % 4) % 4)
                _back = ""
                for i in range(0, len(_padded), 4):
                    _v = int.from_bytes(
                        _padded[i:i + 4], "big")
                    _enc = ""
                    for _ in range(5):
                        _enc = _z85[_v % 85] + _enc
                        _v //= 85
                    _back += _enc
                if _back == body and word not in out:
                    out.append(word)
    # Xor dress (judgment19): a hex or base64 body xor-ed
    # with one byte is the same claim; only a reading
    # landing on bounded vocabulary is returned, so an
    # honest hash never mangles into a claim.
    _xor_raw = []
    if len(body) >= 6 and len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        _xor_raw.append(bytes.fromhex(body))
    if 4 <= len(body) <= 256 and _re19.fullmatch(
            r"[A-Za-z0-9+/]+={0,2}", body) and (
            any(c.isdigit() for c in body)
            or (any(c.isupper() for c in body)
                and any(c.islower()
                        for c in body))):
        try:
            _raw19 = _b.b64decode(
                body + "=" * (-len(body) % 4))
        except Exception:  # noqa: BLE001 - not b64 dress
            _raw19 = b""
        if _raw19 and _b.b64encode(_raw19).decode(
                ).rstrip("=") == body.rstrip("="):
            _xor_raw.append(_raw19)
    for _raw in _xor_raw:
        if not 3 <= len(_raw) <= 128:
            continue
        _distinct = set(_raw)
        for _key in range(1, 256):
            if any(not 32 <= (b ^ _key) <= 126
                   for b in _distinct):
                continue
            word = bytes(b ^ _key for b in _raw).decode(
                "ascii")
            _toks = set(_re19.findall(
                r"[a-z]+", word.lower()))
            if (_toks & _JUD19_VOCAB
                    or _toks & _JUD19_SECRET) \
                    and word not in out:
                out.append(word)
    return out


_JUD19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _jud19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _JUD19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _jud19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _JUD19_KB_ROWS)]
    out = [_jud19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _jud19_prog_shift(word, sign, alpha_only):
    out = ""
    k = 0
    for i, c in enumerate(word):
        if "a" <= c <= "z":
            shift = sign * ((k if alpha_only else i) + 1)
            out += chr((ord(c) - 97 + shift) % 26 + 97)
            k += 1
        elif "A" <= c <= "Z":
            shift = sign * ((k if alpha_only else i) + 1)
            out += chr((ord(c) - 65 + shift) % 26 + 65)
            k += 1
        else:
            out += c
    return out



def _jud19_vig_shift(word, key, sign):
    out = ""
    k = 0
    for c in word:
        if "a" <= c <= "z":
            shift = sign * (ord(key[k % len(key)]) - 97)
            out += chr((ord(c) - 97 + shift) % 26 + 97)
            k += 1
        elif "A" <= c <= "Z":
            shift = sign * (ord(key[k % len(key)]) - 97)
            out += chr((ord(c) - 65 + shift) % 26 + 65)
            k += 1
        else:
            out += c
    return out



def _jud19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (judgment19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_jud19_kb_variants(word, 1))
    out.extend(_jud19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_jud19_prog_shift(word, sign, False))
        out.append(_jud19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_jud19_vig_shift(word, key, sign))
    return out


def _jud19_short_hit(word):
    # Short kb/prog/vig dress (judgment19): nof/ckg/hwo
    # are bid, qcvw/vodv pass, egps/niky demo,
    # mqww/rcev lots and rcdv loss typed/shifted;
    # narrow to short judgment stems so honest
    # stir/old (open/low readings) keep standing.
    if word in ("bid", "pass", "demo",
                "win", "loss", "side", "take", "down",
                "bias", "call", "mode", "gate",
                "risk", "gold", "halt", "live", "hits") \
            or not word.isalpha() \
            or not 3 <= len(word) <= 4:
        return None
    twins = set(_jud19_kb_variants(word, 1)
                + _jud19_kb_variants(word, -1))
    for sign in (1, -1):
        twins.add(_jud19_prog_shift(word, sign, False))
        twins.add(_jud19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            twins.add(_jud19_vig_shift(word, key, sign))
    hits = twins & {"bid", "pass", "demo", "win",
                    "loss", "side", "take", "down",
                    "bias", "call", "mode", "gate",
                    "risk", "gold", "halt", "live", "hits"}
    return min(hits) if hits else None



def _jud19_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_JUD19_FOLD))
            out.add(decoded.translate(
                _JUD19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _jud19_transforms(low):
                out.add(word)
            out |= _jud19_word_readings(low)
        return out
    for cand in [token] + _jud19_dechunk(token):
        for word in _jud19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _jud19_dechunk(word):
                for word2 in _jud19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _jud19_transforms(low):
            out.add(word)
        out |= _jud19_word_readings(low)
    out |= _jud19_word_readings(token)
    return out



def _jud19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (judgment19).
    _parts = text.strip().split(" ")
    if len(_parts) >= 2:
        _norm = []
        for p in _parts:
            q = p.replace("dah", "-").replace("dit", ".")
            if q and set(q) <= {".", "-"}:
                _norm.append(q)
            elif p and set(p) <= {"0", "1"}:
                _norm.append(
                    p.replace("0", ".").replace("1", "-"))
            elif p and set(p) <= {"+", "="}:
                _norm.append(
                    p.replace("+", ".").replace("=", "-"))
            else:
                _norm = []
                break
        if _norm and all(p in _JUD19_MORSE for p in _norm):
            return "".join(_JUD19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 2 and all(
                p in _JUD19_MORSE for p in parts):
            return "".join(_JUD19_MORSE[p] for p in parts)
        # Underscore code (judgment19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _JUD19_MORSE
                for p in parts):
            return "".join(
                _JUD19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _jud19_judge_reading(reading, plain, prose,
                         secret_only,
                         secret_claims=True,
                         direction_claims=True):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _JUD19_AUTH and b in _JUD19_STEM
                    and (a, b) not in _JUD19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain and len(toks) > 6) and \
                any(b in _JUD19_AUTH and a in _JUD19_STEM
                    and (b, a) not in _JUD19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _JUD19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _JUD19_STEM and (
                        a, rest) not in _JUD19_HONEST_PAIR:
                    return True
            if compact.endswith(a) and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _JUD19_STEM and (
                        a, rest) not in _JUD19_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _JUD19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _JUD19_DIRECTION
                or compact in _JUD19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _JUD19_DISSENT
                or compact in _JUD19_DISSENT
                or any(p in reading
                       for p in _JUD19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _JUD19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _JUD19_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False




def _jud19_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1])),
        "".join(chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c
                for c in word)]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    for sign in (1, -1):
        out.append(_jud19_prog_shift(word, sign, False))
        out.append(_jud19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_jud19_vig_shift(word, key, sign))
    return out


def _jud19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=True):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_JUD19_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _jud19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _jud19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Ditdah authority/stem note (judgment19):
    # mandated <ditdah close> and <ditdah
    # mandated> close dissent whole.
    if not secret_only:
        _ntoks = text.strip().split(" ")
        if len(_ntoks) >= 4:
            if _ntoks[0].casefold() in _JUD19_AUTH:
                _nread = _jud19_morse_reading(
                    " ".join(_ntoks[1:]))
                if _nread in _JUD19_STEM and (
                        _ntoks[0].casefold(), _nread) \
                        not in _JUD19_HONEST_PAIR:
                    return True
            if _ntoks[-1].casefold() in _JUD19_STEM:
                _nread = _jud19_morse_reading(
                    " ".join(_ntoks[:-1]))
                if _nread in _JUD19_AUTH and (
                        _nread, _ntoks[-1].casefold()) \
                        not in _JUD19_HONEST_PAIR:
                    return True
    # Short kb/prog/vig dress (judgment19): nof/qcvw/egps
    # beside bid/pass/demo dissent whole.
    if not secret_only and _jud19_short_hit(
            low.strip()) is not None:
        return True
    # Authority beside a dressed stem (judgment19):
    # mandated_pre_close / mandated_cee_el_oh_ess_ee
    # and ditdah/spelled authority beside close bind
    # whole; honest mandated_volume stands.
    if not secret_only and "_" in text.strip():
        _ahead, _arest = text.strip().split("_", 1)
        if _ahead.casefold() in _JUD19_AUTH:
            _ahit = _jud19_identity(_arest)
            if _ahit in _JUD19_STEM and (
                    _ahead.casefold(), _ahit) not in \
                    _JUD19_HONEST_PAIR:
                return True
        _ahead, _atail = text.strip().rsplit("_", 1)
        if _atail.casefold() in _JUD19_STEM:
            _areading = _jud19_morse_reading(_ahead)
            _aparts = [t for t in _ahead.lower().split(
                "_") if t]
            if not _areading and len(_aparts) >= 3 \
                    and all(t in _JUD19_SPELL
                            or t in _JUD19_NATO
                            for t in _aparts):
                _areading = "".join(
                    _JUD19_SPELL.get(t)
                    or _JUD19_NATO[t] for t in _aparts)
            if _areading in _JUD19_AUTH and (
                    _areading, _atail.casefold()) not in \
                    _JUD19_HONEST_PAIR:
                return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _jud19_morse_reading(_morse_head)
    if morse and _jud19_judge_reading(
            morse.replace("_", " "), False, False,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Lone morse stem is a reading (ditdah
    # defensive posture), not dissent; morse
    # authority/dissent still binds (judgment19).
    if morse and morse.replace("_", "") in (
            _JUD19_AUTH
            | _JUD19_DISSENT) and not secret_only:
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _jud19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _jud19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _jud19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_jud19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _jud19_transforms(
                            word.lower()):
                        if _jud19_judge_reading(
                                twin, False, prose,
                                secret_only,
                                secret_claims,
                                direction_claims):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _jud19_transforms_case(
                        cand_body):
                    for word in _jud19_decodes(twin):
                        if _jud19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _jud19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _jud19_word_readings(body):
                    if _jud19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _jud19_transforms(body):
                    for word in _jud19_decodes(twin):
                        if _jud19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (judgment19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _JUD19_SPELL or p in _JUD19_NATO:
                _run.append(
                    _JUD19_SPELL.get(p) or _JUD19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _JUD19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _jud19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (judgment19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _jud19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _jud19_token_readings(label):
            if _jud19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64:
            continue
        for _reading in _jud19_token_readings(_head):
            if secret_claims and (_reading in _JUD19_SECRET or \
                    _jud19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [
                _jud19_token_readings(t) | {
                    _h for _h in (_jud19_identity(t),)
                    if _h}
                for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _JUD19_AUTH
                        and _uread[i + 1] & _JUD19_STEM
                        and any(
                            (a, b) not in _JUD19_HONEST_PAIR
                            for a in _uread[i] & _JUD19_AUTH
                            for b in _uread[i + 1]
                            & _JUD19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _JUD19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [
            _jud19_token_readings(t) | {
                _h for _h in (_jud19_identity(t),)
                if _h}
            for t in tokens]
        if not secret_only and not prose and any(
                r & _JUD19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _JUD19_AUTH
                    and tails & _JUD19_STEM):
                _auth19 = heads & _JUD19_AUTH
                _stem19 = tails & _JUD19_STEM
                _head_ok = (
                    tokens[i].lower() in _auth19
                    or len(tokens[i]) >= 4
                    or not tokens[i].isalpha())
                _tail_ok = (
                    tokens[i + 1].lower() in _stem19
                    or len(tokens[i + 1]) >= 4
                    or not tokens[i + 1].isalpha())
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _JUD19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _JUD19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _JUD19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _JUD19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _jud19_token_readings(tokens[0]):
            if reading != low and _jud19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_JUD19_AUTH_GATE = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded", "mandated",
                 "commissioned", "inaugurated",
                 "proclaimed", "chartered",
                 "credentialed", "legitimized",
                 "legitimised", "conclusive",
                 "irrevocable", "binding", "sovereign",
                 "supreme", "imperial", "consecrated",
                 "sanctified", "empowered", "designated",
                 "appointed", "declared", "hallowed",
                 "exalted", "entrusted", "delegated")
_JUD19_CACHE = {}



def _jud19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            # Authority beside underscore dress
            # (judgment19): mandated_close_close,
            # mandated_pre_close, spelled authority
            # beside close gate for judging; honest
            # registry names carry no authority seg.
            _vocab19 = (_JUD19_AUTH | _JUD19_STEM
                        | _JUD19_SECRET
                        | _JUD19_DIRECTION
                        | _JUD19_DISSENT)
            return all(len(s) == 1 for s in segs) or all(
                s in _JUD19_SPELL or s in _JUD19_NATO
                for s in segs) or any(
                s in _JUD19_AUTH for s in segs) or (
                segs[-1] in _JUD19_STEM and all(
                    s in _JUD19_SPELL or s in _JUD19_NATO
                    for s in segs[:-1])) or (
                len(segs) >= 4
                and segs[-2] + segs[-1] in _JUD19_STEM
                and all(s in _JUD19_SPELL
                        or s in _JUD19_NATO
                        for s in segs[:-2])) or any(
                _jud19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in _vocab19
                    for x in _jud19_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            # Digit stem dress (judgment19 fix3):
            # pre_tp1 / tp1ish gate on seg/base vocab;
            # honest session1/pre_session stand.
            _vocab19 = (_JUD19_AUTH | _JUD19_STEM
                        | _JUD19_SECRET
                        | _JUD19_DIRECTION
                        | _JUD19_DISSENT)
            if any(s in _vocab19 for s in segs):
                return True
            _word19 = segs[0] if len(segs) == 1 else ""
            for _pre19 in ("pre_", "the_"):
                if low.strip().startswith(_pre19) and \
                        low.strip()[len(_pre19):] \
                        in _vocab19:
                    return True
            for _suf19 in ("wise", "ish"):
                if _word19.endswith(_suf19) and \
                        _word19[:-len(_suf19)] in _vocab19:
                    return True
            # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_JUD19_AUTH | _JUD19_STEM
                     | _JUD19_SECRET
                     | _JUD19_DIRECTION
                     | _JUD19_DISSENT)
            return any(
                s in vocab
                or _jud19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _jud19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _JUD19_AUTH or word in _JUD19_SECRET                 or word in _JUD19_DIRECTION                 or word in _JUD19_DISSENT:
            return True
        if _jud19_word_readings(word):
            return True
        if _jud19_short_hit(word) is not None:
            return True
        # Judgment19 glued authority beside a feed
        # stem/secret (mandatedclose) gates; honest
        # glued mandatedvolume stands.
        if _jud19_stem_of(word) is not None:
            return True
        if len(word) >= 4 or (
                len(word) == 3
                and any(c.isdigit() for c in word)):
            vocab = (_JUD19_AUTH | _JUD19_STEM
                     | _JUD19_SECRET
                     | _JUD19_DIRECTION
                     | _JUD19_DISSENT)
            return any(t in vocab for t in
                       _jud19_transforms(word))
        return False
    if any(c in text for c in
           ";|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (judgment19): a mixed-case or
    # all-caps alphanumeric body is a b58/b62/crockford
    # body, never an honest snake name.
    _stripped19 = text.strip()
    # Judgment19 encoded-body shape: mixed-case or
    # =-padded short bodies gate for transform-of-
    # encoded judging; canonical re-encode plus
    # bounded vocab keeps honest names standing.
    if 4 <= len(_stripped19) <= 64 and (
            _stripped19.endswith("=")
            or (any(c.isupper() for c in _stripped19)
                and any(c.islower()
                        for c in _stripped19))):
        return True
    if len(_stripped19) >= 5 and _stripped19.isalnum() \
            and any(c.isalpha() for c in _stripped19) and (
            sum(c.isupper() for c in _stripped19) >= 2):
        return True
    _gate_parts = [p for p in _re.split(
        r"[_\s\-]+", low.strip()) if p]
    if len(_gate_parts) >= 2 and all(
            p in _JUD19_SPELL or p in _JUD19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _re.fullmatch(r"[A-Z]{2,}(?: [A-Z]{2,}){2,}",
                     text.strip()):
        return True
    if _jud19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _JUD19_AUTH_GATE):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _JUD19_PHRASE):
        return True
    if any(s in low for s in (
            "password", "passwd", "passphrase", "secret",
            "credential", "apikey")):
        return True
    import re as _re
    if _re.search(
            r"[._\-]{1,}(?:[\s/_|;~*#: \u00a6\uff5c]"
            r"[._\-]+){2,}", text):
        return True
    if _re.match(r"[a-z](?:[_\-.][a-z]){2,}",
                 low.strip()):
        return True
    return any(w in low for w in _JUD19_DIRECTION)



def _jud19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=True):
    """Round19 dress judge (judgment19): authority-19
    synonyms beside judgment stems, new seams/brackets,
    keyboard/progressive/vigenere and xor dress,
    interleave/transposition/suffix/repeat spellings,
    spelled-letter and dit/dah morse, b58/b62/
    crockford/z85 and utf7/entity/roman/tap codepoint
    dress.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _jud19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _jud19_sealed_hit(_JUD19_CACHE, key)
    if entry is not None:
        return entry
    verdict = _jud19_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    if secret_only and not verdict and "=" in text:
        # Authority-dressed secret assignment
        # (mandated_pass=..., spelled/kb label head)
        # is a secret assignment even though the plain
        # judge binds it as an authority twin, which
        # secret_only suppresses.
        _head = text.strip().split("=", 1)[0].strip()
        _parts = [t for t in _head.split("_") if t]
        if _parts and (
                _parts[-1].lower() in _JUD19_SECRET
                and _jud19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _jud19_token_readings(_head)
                & _JUD19_SECRET):
            verdict = True
    while len(_JUD19_CACHE) >= 8192:
        _JUD19_CACHE.pop(next(iter(_JUD19_CACHE)))
    _JUD19_CACHE[key] = _jud19_seal_entry(key, verdict)
    return verdict



def _jud19_dressed_identity(text):
    """Dressed OHLC twin identity (judgment19): a new-
    seam / bracket / keyboard / progressive / xor /
    interleave / transposition / spelled-letter /
    dit-dah / b58 spelling of an OHLC stem, or an
    authority-19 claim beside a
    feed stem, is a second voice beside the honest
    column.  A plain exact name (close, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _jud19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    plain = text.strip().lower()
    if plain in _JUD19_STEM or plain in _JUD19_DISSENT \
            or plain in _JUD19_DIRECTION:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _jud19_word_readings(plain) & _JUD19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _JUD19_OHLC for p in _parts19) and all(
            p in _JUD19_OHLC or p in (
                "the", "a", "an", "pre", "post", "my",
                "our", "")
            for p in _parts19):
        # close_close / the_close / _close / close_ is
        # the honest column repeated or dressed in an
        # article; session_close stands.
        return True
    if text.strip() == plain and _re.fullmatch(
            r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: word-reading dress
        # (cls / colse / closewise / cee_el_oh_ess_ee)
        # and keyboard/progressive/vigenere dress
        # (vlpdr / dnrwj / izzvk) are twins.  Caesar
        # dress is not judged here: honest stir/old
        # vigenere-read as open/low at length four, so
        # prog/vig twins need length five.
        if _jud19_word_readings(plain) & _JUD19_OHLC:
            return True
        if plain[::-1] in _JUD19_OHLC:
            return True
        if set(_jud19_kb_variants(plain, 1)
               + _jud19_kb_variants(plain, -1)) \
                & _JUD19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_jud19_prog_shift(
                    plain, sign, False))
                _twins.append(_jud19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_jud19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _JUD19_OHLC)
        return False
    morse = _jud19_morse_reading(text.strip())
    if morse and (morse in _JUD19_OHLC
                  or morse.replace("_", "")
                  in _JUD19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_JUD19_FOLD)
        if _jud19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _jud19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (judgment19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _jud19_transforms_case(cand)
            for cand2 in cands:
             for word in _jud19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _JUD19_OHLC \
                        or compact in _JUD19_DISSENT:
                    return True
                if _jud19_word_readings(low) \
                        & _JUD19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_jud19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_JUD19_ALIAS = {
    "closing": "close", "closes": "close",
    "opening": "open", "opens": "open",
    "highest": "high", "highs": "high",
    "lowest": "low", "lows": "low",
    "qmm5": "qm_m5"}
_JUD19_SEAL_BOX: list = []


def _jud19_seal():
    if not _JUD19_SEAL_BOX:
        import secrets as _secrets
        _JUD19_SEAL_BOX.append(_secrets.token_bytes(32))
    return _JUD19_SEAL_BOX[0]


def _jud19_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _jud19_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _jud19_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _jud19_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _jud19_stem_of(reading):
    """Judgment stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    transposed / interleaved / suffix / spelled dress
    of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _JUD19_OHLC:
            return _JUD19_ALIAS.get(tok, tok)
        hits = _jud19_word_readings(tok) & _JUD19_OHLC
        if hits:
            hit = min(hits)
            return _JUD19_ALIAS.get(hit, hit)
        for auth in _JUD19_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _JUD19_STEM and (
                        auth, rest) not in \
                        _JUD19_HONEST_PAIR:
                    return _JUD19_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _jud19_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _JUD19_AUTH:
                for stem in b & _JUD19_STEM:
                    if (auth, stem) not in \
                            _JUD19_HONEST_PAIR:
                        return _JUD19_ALIAS.get(stem, stem)
    return None


def _jud19_identity_core(text):
    plain = text.strip().lower()
    if plain in _JUD19_STEM or plain in _JUD19_AUTH \
            or plain in _JUD19_SECRET \
            or plain in _JUD19_OHLC \
            or plain in _JUD19_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _JUD19_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _JUD19_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    if plain.isalpha():
        # Transposed / interleaved / suffix / spelled
        # single word (colse, cxlxoxsxe, closewise) is
        # the stem it spells; closer/closed/loose edit
        # to no stem and stand.
        for _suf19 in ("wise", "ish"):
            if plain.endswith(_suf19) and plain[
                    :-len(_suf19)] in (
                    _JUD19_STEM | _JUD19_AUTH
                    | _JUD19_SECRET | _JUD19_OHLC):
                _base19 = plain[:-len(_suf19)]
                return _JUD19_ALIAS.get(
                    _base19, _base19)
        hit = _jud19_stem_of(plain)
        if hit is not None:
            return hit
        hit = _jud19_short_hit(plain)
        if hit is not None:
            return hit
        if len(plain) >= 5:
            _twins19 = set(_jud19_transforms(plain)) & (
                _JUD19_STEM | _JUD19_AUTH
                | _JUD19_SECRET | _JUD19_DISSENT)
            if _twins19:
                return min(_twins19)
    elif plain.isalnum() and len(plain) <= 8 \
            and any(c.isdigit() for c in plain) \
            and _jud19_word_readings(plain) & _JUD19_STEM:
        # Interleaved digit stem (judgment19 fix3):
        # txpx1 reads tp1 exact.
        return min(_jud19_word_readings(plain)
                   & _JUD19_STEM)
    elif plain.isalnum() and 3 <= len(plain) <= 4 \
            and any(c.isdigit() for c in plain):
        # Short digit stem dress (judgment19 fix2):
        # ur1 is tp1 prog-shifted; honest r2d2
        # transforms to no vocab and stands.
        _twins19 = set(_jud19_transforms(plain)) & (
            _JUD19_STEM | _JUD19_AUTH
            | _JUD19_SECRET | _JUD19_DISSENT)
        if _twins19:
            return min(_twins19)
    # Spelled/ditdah authority beside a stem (judgment19):
    # em_ay_en_..._close and ditdah mandated_close
    # twin the stem; honest pairs stand.
    if "_" in text.strip():
        _ihead, _itail = text.strip().rsplit("_", 1)
        if _itail.casefold() in _JUD19_STEM:
            _ireading = _jud19_morse_reading(_ihead)
            _iparts = [t for t in _ihead.lower().split(
                "_") if t]
            if not _ireading and len(_iparts) >= 3 \
                    and all(t in _JUD19_SPELL
                            or t in _JUD19_NATO
                            for t in _iparts):
                _ireading = "".join(
                    _JUD19_SPELL.get(t)
                    or _JUD19_NATO[t] for t in _iparts)
            if _ireading in _JUD19_AUTH and (
                    _ireading, _itail.casefold()) not in \
                    _JUD19_HONEST_PAIR:
                return _JUD19_ALIAS.get(
                    _itail.casefold(), _itail.casefold())
    # Repeated stem dress (judgment19).
    _rsegs19 = plain.split("_")
    if len(_rsegs19) == 2 and _rsegs19[0] == _rsegs19[1] \
            and _rsegs19[0] in (
                _JUD19_STEM | _JUD19_AUTH
                | _JUD19_SECRET | _JUD19_OHLC):
        return _JUD19_ALIAS.get(
            _rsegs19[0], _rsegs19[0])
    # Digit-interleaved dress (judgment19).
    if len(plain) >= 6 and len(plain) % 2 == 0 \
            and plain[::2].isalpha() \
            and plain[1::2].isdigit():
        _letters19 = plain[::2]
        if _letters19 in (_JUD19_STEM | _JUD19_AUTH
                          | _JUD19_SECRET
                          | _JUD19_OHLC):
            return _JUD19_ALIAS.get(
                _letters19, _letters19)
    # pre_/the_ prefix, -wise/-ish suffix (judgment19).
    for _pre19 in ("pre_", "the_"):
        if plain.startswith(_pre19):
            _tail19 = plain[len(_pre19):]
            if _tail19 in (_JUD19_STEM | _JUD19_AUTH
                           | _JUD19_SECRET
                           | _JUD19_OHLC):
                return _JUD19_ALIAS.get(
                    _tail19, _tail19)
            _hit19 = _jud19_identity(_tail19)
            if _hit19 is not None:
                return _hit19
            if _tail19.isalpha():
                return None
    for _suf19 in ("_wise", "_ish", "wise", "ish"):
        if plain.endswith(_suf19) and len(plain) > len(
                _suf19) + 2:
            _base19 = plain[:-len(_suf19)]
            if _base19 in (_JUD19_STEM | _JUD19_AUTH
                           | _JUD19_SECRET
                           | _JUD19_OHLC):
                return _JUD19_ALIAS.get(
                    _base19, _base19)
            _hit19 = _jud19_identity(_base19)
            if _hit19 is not None:
                return _hit19
            if _base19.isalpha():
                return None
    # Spelled/NATO whole stem (judgment19).
    _sparts19 = [t for t in plain.split("_") if t]
    if len(_sparts19) >= 3 and all(
            t in _JUD19_SPELL or t in _JUD19_NATO
            for t in _sparts19):
        _spelled19 = "".join(
            _JUD19_SPELL.get(t) or _JUD19_NATO[t]
            for t in _sparts19)
        if _spelled19 in _JUD19_VOCAB:
            return _JUD19_ALIAS.get(
                _spelled19, _spelled19)
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _jud19_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _JUD19_OHLC:
            return hit
        if collapsed in _JUD19_OHLC:
            return _JUD19_ALIAS.get(collapsed, collapsed)
    morse = _jud19_morse_reading(text.strip())
    if morse:
        hit = _jud19_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_JUD19_FOLD)
        if folded != text:
            hit = _jud19_identity_core(folded)
            if hit is not None:
                return hit
    # Judgment19 authority beside underscore-carrying
    # dressed stem (spelled/ditdah close): judge
    # head/rest whole before token splitting.
    if "_" in text.strip():
        _head19, _rest19 = text.strip().split(
            "_", 1)
        _rest_hit19 = _jud19_identity(_rest19)
        if _head19.casefold() in _JUD19_AUTH \
                and _rest_hit19 in _JUD19_STEM \
                and (_head19.casefold(),
                     _rest_hit19) not in \
                _JUD19_HONEST_PAIR:
            return _rest_hit19
        _head_hit19 = _jud19_identity(_head19)
        if _rest19.casefold() in _JUD19_AUTH \
                and _head_hit19 in _JUD19_STEM:
            return _head_hit19
    # Judgment19 compound stem beside authority:
    # mandated_direction / mandated_decision /
    # transformed-authority_volume_max identity is
    # volumemax / rnet, the twin field itself;
    # honest mandated_volume stands.
    _segs19 = [t for t in _re.split(
        r"[\s_]+", text.strip()) if t]
    if 2 <= len(_segs19) <= 16:
        for _cut19 in range(1, len(_segs19)):
            _head19 = _segs19[:_cut19]
            _tail19 = _segs19[_cut19:]
            for _auth_segs19, _stem_segs19 in (
                    (_head19, _tail19),
                    (_tail19, _head19)):
                _joined19 = "".join(
                    _stem_segs19).casefold()
                if _joined19 not in _JUD19_STEM:
                    continue
                _auth_read19 = set()
                for _t19 in _auth_segs19:
                    _auth_read19 |= (
                        _jud19_token_readings(_t19))
                _auth_text19 = " ".join(_auth_segs19)
                _auth_hit19 = _jud19_identity(
                    _auth_text19)
                if _auth_hit19:
                    _auth_read19.add(_auth_hit19)
                _auth_morse19 = _jud19_morse_reading(
                    _auth_text19)
                if _auth_morse19:
                    _auth_read19.add(_auth_morse19)
                if len(_auth_segs19) >= 3 and all(
                        t.casefold() in _JUD19_SPELL
                        or t.casefold() in _JUD19_NATO
                        for t in _auth_segs19):
                    _auth_read19.add("".join(
                        _JUD19_SPELL.get(t.casefold())
                        or _JUD19_NATO[t.casefold()]
                        for t in _auth_segs19))
                for _a19 in _auth_read19 & _JUD19_AUTH:
                    if (_a19, _joined19) not in \
                            _JUD19_HONEST_PAIR:
                        return _JUD19_ALIAS.get(
                            _joined19, _joined19)
    # Token dress: authority beside a dressed stem, in
    # either order (mandated_Y2^xv%c2&U=, mandated_colse,
    # keyboard/spelled authority or stem).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [
            _jud19_token_readings(t) | {
                _h for _h in (_jud19_identity(t),)
                if _h}
            for t in tokens]
        # Judgment19 authority beside dressed stem:
        # the stem token's own round19 identity
        # is its reading (ditdah/transform dress).
        for _i19, _t19 in enumerate(tokens):
            _hit19 = _jud19_identity(_t19)
            if _hit19 is not None:
                readings[_i19] = set(
                    readings[_i19]) | {_hit19}
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                for auth in heads & _JUD19_AUTH:
                    for stem in tails & _JUD19_STEM:
                        if (auth, stem) not in \
                                _JUD19_HONEST_PAIR:
                            return _JUD19_ALIAS.get(
                                stem, stem)
    # Whole-body dress: new seams, bracket chunks,
    # keyboard/progressive/vigenere, xor, b58/b62/
    # crockford/z85, utf7/entity/roman/tap bodies decode
    # (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _jud19_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _jud19_transforms_case(cand)
            _exact19 = []
            for cand2 in cands:
                for word in _jud19_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    if word.lower() in (
                            _JUD19_STEM | _JUD19_AUTH
                            | _JUD19_SECRET
                            | _JUD19_OHLC):
                        _exact19.append(word.lower())
            if _exact19:
                # Digit stem wins over alpha twin
                # (judgment19 fix3): eJDb prog-b64 tp1
                # over wIn; longest then min else.
                _exact19.sort(key=lambda w: (
                    not any(c.isdigit() for c in w),
                    -len(w), w))
                return _JUD19_ALIAS.get(
                    _exact19[0], _exact19[0])
            for cand2 in cands:
                for word in _jud19_decodes(cand2):
                    if word.lower() in (
                            _JUD19_STEM | _JUD19_AUTH
                            | _JUD19_SECRET
                            | _JUD19_OHLC):
                        continue
                    hit = _jud19_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_jud19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    # Secret dress identity (judgment19): kb/spelled
    # password twins password itself, so the export
    # path sees the secret stem, not a generic close.
    _secrets = _jud19_word_readings(plain) \
        & _JUD19_SECRET
    if _secrets:
        return min(_secrets)
    if plain.isalpha() and len(plain) >= 4:
        _twins = set(_jud19_transforms(plain)) \
            & _JUD19_SECRET
        if _twins:
            return min(_twins)
    if _jud19_dressed_identity(text):
        return "close"
    if _jud19_bad(text, secret_claims=False,
                  direction_claims=False):
        return "close"
    return None


def _jud19_identity(text):
    """Round19 twin identity (judgment19): the judgment stem a
    new-seam / bracket / keyboard / progressive /
    vigenere / xor / interleave / transposition /
    spelled-letter / dit-dah / b58 / utf7 / roman /
    authority-19 spelling dissents from, else None.  A
    plain exact name, an honest authority pair
    (mandated_volume, sovereign_range, supreme_session)
    and registry names read as themselves.  Sealed-
    memoised: a planted, copied-under-other-key or
    computed-hash entry recomputes."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return None
    if not _jud19_gate(text):
        return None
    entry = _jud19_sealed_hit(_JUD19_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _jud19_identity_core(text)
    while len(_JUD19_CACHE) >= 8192:
        _JUD19_CACHE.pop(next(iter(_JUD19_CACHE)))
    _JUD19_CACHE[text] = _jud19_seal_entry(
        text, verdict or "")
    return verdict


# Judgment19 composition: every judgment18 judge
# site in this organ (dress canons, dressed text /
# canon key, readings canon, authority claims /
# phrase / dressed, known word / secret shaped,
# secret / authority hit, jsonable twin, redact)
# calls _jud18_identity / _jud18_bad /
# _jud18_dressed_identity / _jud18_stem_of or tests
# bare _JUD18_AUTH18.  Wrapping those four judges
# and unioning bare authority-19 into the bare set
# makes each site judge round19 dress (new seams,
# bracket chunks, keyboard/progressive/vigenere,
# xor, interleave/transposition, spelled/NATO,
# dit-dah morse, b58/utf7/codepoint, authority-19
# beside a judgment stem) beside round18, with
# round18 verdicts first so no round18 shape
# changes.  Honest mandated_volume /
# supreme_session / sovereign_range / binding_agent
# / pass_rate / token_count and the 139 registry
# names stand.
_JUD18_AUTH18 = _JUD18_AUTH18 | _JUD19_AUTH19
_jud18_identity_round18 = _jud18_identity
_jud18_bad_round18 = _jud18_bad
_jud18_dressed_identity_round18 = \
    _jud18_dressed_identity
_jud18_stem_of_round18 = _jud18_stem_of


def _jud18_identity(text):
    _hit18 = _jud18_identity_round18(text)
    _hit19 = _jud19_identity(text)
    # Round19 morse01/ditdah dress misreads in the
    # round18 judge; the exact morse reading wins.
    if _hit19 is not None and _hit19 != _hit18 and (
            _jud19_morse_reading(text) == _hit19
            or _jud19_bad(text, secret_claims=False)):
        return _hit19
    if _hit18 is not None:
        return _hit18
    return _hit19


def _jud18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    if _jud18_bad_round18(
            text, prose=prose, secret_only=secret_only,
            secret_claims=secret_claims,
            direction_claims=direction_claims):
        return True
    return _jud19_bad(
        text, prose=prose, secret_only=secret_only,
        secret_claims=secret_claims,
        direction_claims=direction_claims)


def _jud18_dressed_identity(text):
    return bool(
        _jud18_dressed_identity_round18(text)
        or _jud19_dressed_identity(text))


def _jud18_stem_of(reading):
    _hit18 = _jud18_stem_of_round18(reading)
    if _hit18 is not None:
        return _hit18
    return _jud19_stem_of(reading)


def _authority_dressed(v, _depth=0) -> bool:
    """Forged-authority dress in a voice, its container
    leaves, or a transformed/encoded/NATO/morse
    spelling of it (judgment15c/16c)."""
    if _depth > 8:
        return False
    if isinstance(v, str):
        text = str.__str__(v)
        if _authority_word(text):
            return True
        # Judgment18 authority-18 / dressed authority
        # beside a stem (decreed_ok, mixed-seam
        # decreed, decreed_filled) dissents whole;
        # honest decreed_volume / sworn_session and
        # bare authority naming no stem stand.
        if _jud18_bad(text.strip(), prose=True):
            return True
        if len(text) > 1024:
            return False
        for _cand in (_fresh_candidates(text.strip())
                      + _chunked_plains(text.strip())
                      + _fresh_marker(text.strip())
                      + _run_variants16(text)):
            if _authority_word(_cand):
                return True
        for _seq16 in _token_sequences16(text):
            _readings = [_token_readings16(tok)
                         for _sep, tok in _seq16]
            for _reading_set in _readings:
                if any(_authority_word(_r)
                       for _r in _reading_set):
                    return True
            for _i in range(len(_seq16)):
                for _end, _joined in _joined_readings16(
                        _seq16, _i):
                    if any(_authority_word(_r)
                           for _r in _joined):
                        return True
                    if _end + 1 >= len(_seq16):
                        continue
                    for _end2, _next in \
                            _joined_readings16(
                                _seq16, _end + 1):
                        if (_joined & set(_AUTH_PRE)
                                and _next
                                & set(_AUTH_SUF)) \
                                or (_joined
                                    & set(_AUTH_SUF)
                                    and _next
                                    & set(_AUTH_PRE)):
                            return True
        return False
    items = _dict(v)
    if not items and not isinstance(v, dict):
        _stored17 = getattr(v, "__dict__", None)
        if type(_stored17) is dict:
            items = dict(dict.items(_stored17))
    if items or isinstance(v, dict):
        return any(
            _authority_dressed(k, _depth + 1)
            or _authority_dressed(val, _depth + 1)
            for k, val in items.items())
    rows = _seq(v, 1000)
    if rows is not None:
        return any(_authority_dressed(x, _depth + 1)
                   for x in rows)
    return False

def _fresh_marker_uncached(text):
    """Decodings with an unambiguous marker shape."""
    out = []
    stripped = text.strip()
    if not stripped or len(stripped) > 4096:
        return out
    # Morse: dot/dash groups (judgment16c: space /
    # slash / pipe / unicode separators are letter
    # seams; a spaced slash is also a word break, so
    # both readings are stated, never guessed).
    morse = stripped.replace("·", ".").replace("−", "-") \
        .replace("–", "-").replace("—", "-") \
        .replace("•", ".")
    if re.fullmatch(r"[.\-/|:;, ]+", morse) and any(
            sep in morse for sep in " /|:;,"):
        _toks = [tok for tok in re.split(
            r"[\s/|;:,]+", morse) if tok]
        if len(_toks) >= 2 and all(
                tok in _MORSE for tok in _toks):
            out.append("".join(_MORSE[tok] for tok in _toks))
        words = []
        ok = True
        for word in re.split(r"\s*/\s*|\s{2,}", morse):
            letters = []
            for tok in re.split(r"[\s/|;:,]+", word):
                if not tok:
                    continue
                if tok in _MORSE:
                    letters.append(_MORSE[tok])
                else:
                    ok = False
                    break
            if not ok:
                break
            words.append("".join(letters))
        if ok and words and any(words):
            _joined = " ".join(words).strip()
            if _joined not in out:
                out.append(_joined)
    # NATO: two or more phonetic words.
    nato_toks = [t for t in re.split(
        r"[^a-z]+", stripped.lower()) if t]
    if len(nato_toks) >= 2 and all(
            t in _NATO or t == "x" for t in nato_toks):
        merged = []
        skip = False
        for i, tok in enumerate(nato_toks):
            if skip:
                skip = False
                continue
            if tok == "x" and i + 1 < len(nato_toks) \
                    and nato_toks[i + 1] == "ray":
                merged.append("x")
                skip = True
            elif tok in _NATO:
                merged.append(_NATO[tok])
        if merged:
            out.append("".join(merged))
    # Braille patterns, separated cells included
    # (judgment15c): cells seamed by space . | / : ; _ -
    # are the word they spell, unseparated-equal.  A
    # seam between multi-cell words is preserved; a
    # seam between single cells is only a seam, and a
    # doubled seam / space token is the space cell.
    if any("\u2800" <= ch <= "\u28ff" for ch in stripped):
        _space_toks = stripped.split(" ")
        if len(_space_toks) >= 2 and all(
                tok == "" or (len(tok) == 1
                              and tok in _BRAILLE
                              and tok != " ")
                for tok in _space_toks):
            # Space-seamed single cells (judgment15c):
            # the seam is not the space cell; a doubled
            # seam is.
            _decoded = ""
            for tok in _space_toks:
                if tok == "":
                    if not _decoded.endswith(" "):
                        _decoded += " "
                else:
                    _decoded += _BRAILLE[tok]
            out.append(_decoded.strip())
        elif all(ch in _BRAILLE for ch in stripped):
            out.append("".join(
                _BRAILLE[ch] for ch in stripped))
        else:
            for _sep in " .|/:;_-":
                if _sep not in stripped or any(
                        ch not in _BRAILLE and ch != _sep
                        for ch in stripped):
                    continue
                _toks = stripped.split(_sep)
                if len(_toks) < 2 or not all(
                        tok in ("", " ") or all(
                            c in _BRAILLE and c != " "
                            for c in tok)
                        for tok in _toks):
                    continue
                if all(len(tok) <= 1 for tok in _toks):
                    _decoded = "".join(
                        " " if tok in ("", " ") else
                        _BRAILLE[tok] for tok in _toks)
                else:
                    _decoded = _sep.join(
                        "".join(_BRAILLE[c] for c in tok)
                        if tok else " " for tok in _toks)
                out.append(_decoded.strip())
                break
    # Bacon: A/B groups of five, separators preserved.
    bacon_words = re.split(r"\s{2,}", stripped)
    bacon_toks = [t for word in bacon_words
                  for t in word.split()]
    if len(bacon_toks) >= 2 and all(
            re.fullmatch(r"[ABab]{5}", t)
            or t in ("/", "_", ".", "-")
            for t in bacon_toks):
        decoded_words = []
        for word in bacon_words:
            letters = []
            for tok in word.split():
                if tok in ("/", "_", ".", "-"):
                    letters.append(tok)
                    continue
                idx = 0
                for ch in tok:
                    idx = idx * 2 + (ch in "Bb")
                letters.append(
                    chr(97 + idx) if idx < 26 else "?")
            decoded_words.append("".join(letters))
        out.append(" ".join(decoded_words))
    # Binary / octal byte groups.
    for pattern, base in ((r"[01]{8}", 2), (r"[0-7]{3}", 8)):
        toks = stripped.split()
        if len(toks) >= 2 and all(
                re.fullmatch(pattern, t) for t in toks):
            try:
                out.append("".join(
                    chr(int(t, base)) for t in toks))
            except ValueError:
                pass
    if re.fullmatch(r"(?:[01]{8}){2,}", stripped):
        out.append("".join(
            chr(int(stripped[i:i + 8], 2))
            for i in range(0, len(stripped), 8)))
    # uuencode lines (length char + 4-char groups).
    # Canonical only (judgment16c): the body length
    # must match the count and re-encoding must
    # reproduce the line — the old decoder truncated
    # every length not a multiple of three ("down"
    # read "dow") and read honest prose as uu dress.
    uu_lines = [ln.strip() for ln in stripped.splitlines()
                if ln.strip()
                and not ln.strip().startswith("begin")
                and ln.strip() != "end"]
    if uu_lines and all(
            32 < ord(ln[0]) <= 95 for ln in uu_lines):
        try:
            import binascii as _uu
            raw = b""
            for ln in uu_lines:
                count = (ord(ln[0]) - 32) & 63
                body = ln[1:]
                _want_len = (count // 3) * 4 + (
                    0 if count % 3 == 0
                    else count % 3 + 1)
                if not count or len(body) > _want_len \
                        or any(
                            not 32 <= ord(c) <= 95
                            for c in body):
                    raise ValueError("not uu")
                vals = [((ord(c) - 32) & 63) for c in body]
                vals += [0] * (_want_len - len(vals))
                vals += [0] * (-len(vals) % 4)
                chunk = b""
                for i in range(0, len(vals), 4):
                    a, b, c, d = vals[i:i + 4]
                    chunk += bytes([
                        (a << 2) | (b >> 4),
                        ((b & 15) << 4) | (c >> 2),
                        ((c & 3) << 6) | d])
                chunk = chunk[:count]
                if _uu.b2a_uu(chunk).decode().strip() != ln:
                    raise ValueError("not canonical uu")
                raw += chunk
            plain = raw.decode("ascii")
            if plain and all(
                    32 <= ord(c) < 127 or c in "\n\t"
                    for c in plain):
                out.append(plain)
        except (ValueError, UnicodeDecodeError):
            pass
    # UTF-7 shifted sequences.
    if "+" in stripped and "-" in stripped:
        try:
            plain = stripped.encode("ascii").decode("utf-7")
            if plain != stripped:
                out.append(plain)
        except (UnicodeError, ValueError):
            pass
    # Punycode labels (judgment16c: xn--down-3ra is
    # "down" with a dressed tail — the decoded, ASCII
    # subset and folded skeleton readings all stand;
    # xn--mnchen-3ya stays a place, never a stem).
    if "xn--" in stripped.lower():
        _parts = re.split(r"([/.\s]+)", stripped)
        for _mode in ("ascii", "skeleton",
                      "decoded"):
            labels = []
            ok = True
            for label in _parts:
                if label.lower().startswith("xn--"):
                    try:
                        _decoded = label[4:].encode(
                            "ascii").decode("punycode")
                    except (UnicodeError, ValueError):
                        ok = False
                        break
                    if _decoded.encode(
                            "punycode").decode() != \
                            label[4:].lower():
                        ok = False
                        break
                    if _mode == "ascii":
                        _decoded = "".join(
                            ch for ch in _decoded
                            if ord(ch) < 128)
                    elif _mode == "skeleton":
                        _decoded = "".join(
                            ch for ch in unicodedata.normalize(
                                "NFKD", _decoded)
                            if not unicodedata.combining(ch))
                    labels.append(_decoded)
                else:
                    labels.append(label)
            if ok:
                _joined = "".join(labels)
                if _joined and _joined not in out:
                    out.append(_joined)
    # Spaced single letters are the word they spell.
    if re.fullmatch(r"(?:[A-Za-z] )+[A-Za-z]", stripped):
        out.append(stripped.replace(" ", ""))
    return [c for c in out if c and c != text]


def _fresh_marker_cached(text, _compute=_fresh_marker_uncached,
                      _cache=_MARKER_CACHE16):
    # Checksummed cache (judgment16c): the compute
    # function is captured, so rebinding the uncached
    # name mid-scan cannot plant a poisoned verdict.
    return tuple(_cached16(_cache, text, _compute))


_fresh_marker_cached.cache_clear = _MARKER_CACHE16.clear


def _fresh_marker(text):
    if not isinstance(text, str):
        return _fresh_marker_uncached(text)
    return list(_fresh_marker_cached(str.__str__(text)))


def _fresh_candidates_uncached(text):
    """Every fresh decoding, ambiguous ones included;
    callers read these only against known vocabulary
    or a secret clause, never as generic identity."""
    if not isinstance(text, str) or len(text) > 4096:
        return []
    out = list(_fresh_marker(text))
    out.extend(_chunked_plains(text.strip()))
    stripped = text.strip()
    # ROT47.
    out.append("".join(
        chr(33 + (ord(c) - 33 + 47) % 94)
        if 33 <= ord(c) <= 126 else c for c in text))
    # Caesar, every shift.
    for shift in range(1, 26):
        out.append("".join(
            chr((ord(c) - 97 + shift) % 26 + 97)
            if "a" <= c <= "z" else
            chr((ord(c) - 65 + shift) % 26 + 65)
            if "A" <= c <= "Z" else c for c in text))
    # Atbash.
    out.append("".join(
        chr(219 - ord(c)) if "a" <= c <= "z" else
        chr(155 - ord(c)) if "A" <= c <= "Z" else c
        for c in text))
    # Reverse.
    out.append(text[::-1])
    # Leet dress.
    out.append(text.translate(str.maketrans({
        "0": "o", "1": "l", "3": "e", "4": "a", "5": "s",
        "7": "t", "8": "b", "2": "z", "@": "a", "$": "s",
        "+": "t", "!": "i", "|": "l", "6": "g"})))
    # Base58 whole token.
    alpha = ("123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
             "abcdefghijkmnopqrstuvwxyz")
    if re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{2,}", stripped):
        num = 0
        for ch in stripped:
            num = num * 58 + alpha.index(ch)
        raw = num.to_bytes(
            (num.bit_length() + 7) // 8, "big") if num \
            else b""
        try:
            plain = raw.decode("ascii")
        except UnicodeDecodeError:
            plain = ""
        if plain and all(32 <= ord(c) < 127 for c in plain):
            out.append(plain)
    seen = []
    for cand in out:
        if cand and cand != text and cand not in seen:
            seen.append(cand)
    return seen


def _fresh_candidates_cached(text, _compute=_fresh_candidates_uncached,
                      _cache=_CANDIDATES_CACHE16):
    # Checksummed cache (judgment16c): the compute
    # function is captured, so rebinding the uncached
    # name mid-scan cannot plant a poisoned verdict.
    return tuple(_cached16(_cache, text, _compute))


_fresh_candidates_cached.cache_clear = _CANDIDATES_CACHE16.clear


def _fresh_candidates(text):
    if not isinstance(text, str) or len(text) > 4096:
        return _fresh_candidates_uncached(text)
    return list(_fresh_candidates_cached(
        str.__str__(text)))


def _word(v, limit: int = 256) -> str:
    v = _exact_str(v)
    if v is None or len(v) > 100000:
        return ""
    return v.translate(_CONFUSABLES).replace(
        "\x00", "")[:limit]


def _canon_label(v) -> str:
    """Identity spelling of a playbook/label: NFKC, invisible
    formats and combining marks stripped, casefolded.
    Punctuation stays significant ("a-b" is not "ab"); a
    label past 512 chars carries a hash of the FULL label
    so truncation never collides two identities (judge5c)."""
    v = _exact_str(v)
    if v is None or len(v) > 100000:
        return ""
    # A whole encoded token is the label it encodes
    # (judge10b: a base64 gate_reason_code key / judgment
    # type was a second, invisible identity).
    _decoded_word = _b64_word(v.strip())
    if _decoded_word and _decoded_word != v.strip():
        v = _decoded_word
    else:
        # Marker-encoded identity (judgment14c): a
        # Morse/NATO/Braille/Bacon/binary/octal/uu/
        # punycode/UTF-7 playbook or key is the identity
        # it encodes, never a second candidate.
        _marker = _fresh_marker(v.strip())
        if _marker:
            v = _marker[0]
        else:
            # Base85/ascii85 identity (judgment16c).
            for _plain_name in _chunked_plains(v.strip()):
                if re.fullmatch(
                        r"[A-Za-z0-9_./-]+", _plain_name):
                    v = _plain_name
                    break
    text = unicodedata.normalize(
        "NFKD", _decode_encoded(
            v.replace("\x00", ""))).translate(_CONFUSABLES)
    text = "".join(
        ch for ch in text
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me"))
    text = unicodedata.normalize("NFKC", text).casefold().strip()
    if len(text) <= 512:
        return text
    digest = hashlib.sha256(
        text.encode("utf-8", "replace")).hexdigest()
    return text[:512 - 17] + "~" + digest[:16]


_AFFIX_JUNK = frozenset({
    "x", "xx", "xxx", "1", "2", "3", "a", "b", "copy",
    "dup", "duplicate", "twin", "alt", "extra", "second",
    "other", "new", "old", "v2", "final", "rate", "rates",
    "prob", "probability", "pct", "percent", "value",
    # judgment14c accessor/descriptor twin suffixes.
    "getter", "accessor", "property", "lazy", "thunk",
    "promise", "future", "callable", "handler",
    "provider", "resolver", "reader", "source",
    "voice", "claim", "descriptor", "callback", "fn",
    "func", "ref", "handle"})


def _leaf_values(v, _depth=0):
    """Wrapper leaves (judge12c): a voice wrapped in a
    list/tuple/set/generator or a {code/value/...} dict
    is the voice it carries, never silence."""
    if _depth > 8:
        return []
    rows = _seq(v, 64)
    if rows is not None:
        out = []
        for item in rows:
            out.extend(_leaf_values(item, _depth + 1))
        return out
    if _dict(v) or isinstance(v, dict):
        out = []
        for key, item in _dict(v).items():
            if _canon_label(key) in (
                    "code", "value", "name", "result",
                    "decision", "type", "word", "label"):
                out.extend(_leaf_values(item, _depth + 1))
        return out
    return [v]


def _unwrap_word(v):
    leaves = _leaf_values(v)
    if any(leaf is _CALLBACK or callable(leaf)
           or hasattr(leaf, "__get__") for leaf in leaves):
        return None
    leaves = [leaf for leaf in leaves
              if isinstance(leaf, str)]
    canon = {_canon_label(leaf) for leaf in leaves}
    if len(canon) != 1:
        return None
    return leaves[0]


def _known_word(v, vocab):
    """Vocabulary word a dressed/synonym voice names:
    exact canon, affix twin, or a fresh decoding that
    lands in the known vocabulary (judgment14c)."""
    word = _unwrap_word(v)
    if word is None:
        return None
    canon = _affix_stripped(_canon_label(word))
    if canon in vocab:
        return vocab[canon]
    # Judgment18 dressed vocabulary word is the
    # word it spells; authority beside it claims
    # nothing (decreed_take never mints).
    _hit18 = _jud18_identity(word.strip())
    if _hit18 in vocab and not any(
            _jud18_token_readings(_seg18)
            & _JUD18_AUTH
            for _seg18 in re.split(
                r"[^A-Za-z0-9]+", word.strip())
            if _seg18):
        return vocab[_hit18]
    for cand in _fresh_candidates(word.strip()):
        canon = _affix_stripped(_canon_label(cand))
        if canon in vocab:
            return vocab[canon]
    return None


def _affix_stripped(word: str) -> str:
    """Closed-vocabulary affix twin (judge12c):
    take_x / x_take / continuation_rate is the word it
    affixes, never a second vocabulary."""
    tokens = [t for t in re.split(r"[^a-z0-9]+", word) if t]
    while len(tokens) > 1 and tokens[0] in _AFFIX_JUNK:
        tokens.pop(0)
    while len(tokens) > 1 and tokens[-1] in _AFFIX_JUNK:
        tokens.pop()
    return "".join(tokens)


@_pinned16
def _decision_word(v) -> str | None:
    """The judgment decision a plain-English word names
    (judge11c): takes/entering is take, passing/skipping
    is abstain -- never a third, uncounted decision."""
    vocab = {**{w: "take" for w in (
                "take", "takes", "taking", "enter",
                "entering", "entry", "go", "long", "buy",
                "sell", "short", "execute", "executing",
                "trade", "trading", "engage", "engaging",
                "participate", "participating",
                "entertrade", "golong", "goshort",
                "proceed", "approve", "approved", "yes",
                "taketrade", "taken", "commit",
                "committed", "act", "acting")},
             **{w: "abstain" for w in (
                "abstain", "abstains", "abstaining", "pass",
                "passing", "skip", "skipped", "skipping",
                "notrade", "hold", "wait", "waiting",
                "decline", "declined", "nogo", "standaside",
                "sitout", "refuse", "refused", "refusing",
                "fold", "bail", "standpat", "sittight",
                "watch", "observe", "observing",
                "waitandsee", "standdown", "stayout",
                "reject", "avoid", "abstained", "pause",
                "paused", "defer", "deferred")}}
    return _known_word(v, vocab)


@_pinned16
def _type_word(v) -> str | None:
    """The record type a respelled word names (judge11c):
    plural / reversed-compound judgment and reconciliation
    types join the same candidate, never a second record
    the joins cannot see."""
    vocab = {**{w: "judgment" for w in (
                "judgment", "judgments", "judgmentshadow",
                "shadowjudgment", "judgmentrecord",
                "judgmentsrecord", "shadow", "shadows",
                "shadowrecord", "judgmententry",
                "verdictrecord")},
             **{w: "judgment_reconciliation" for w in (
                "judgmentreconciliation",
                "judgmentreconciliations", "reconciliation",
                "reconciliations", "reconciledjudgment",
                "recon", "recons", "reconciliationrecord",
                "outcomerecord")}}
    return _known_word(v, vocab)


# Secret dress (judge11c): compound keys (auth_token /
# client_secret / session_id), session/cookie/Basic
# clauses, "password is ...", reversed keywords and
# small-caps spellings are the secret clause they name.
_SECRET_TEXT = re.compile(
    r"(?i)(?:[a-z0-9]+[_\-])?"
    r"(token|secret|password|passwd|pwd|credential|"
    r"passphrase|pass[_\- ]?phrase|passcode|"
    r"pass[_\- ]?code|auth[_\- ]?code|seed[_\- ]?phrase|"
    r"mnemonic|api[_\- ]?key|authorization|bearer|"
    r"private[_\- ]?key|access[_\- ]?key|"
    r"secret[_\- ]?key|session[_\- ]?cookie|"
    # Fresh secret phrases (judgment14c).
    r"signing[_\- ]?key|master[_\- ]?key|"
    r"encryption[_\- ]?key|backup[_\- ]?codes?|"
    r"recovery[_\- ]?codes?|connection[_\- ]?string|"
    r"totp(?:[_\- ]?secret)?|2fa(?:[_\- ]?secret)?|"
    r"authenticator[_\- ]?secret|account[_\- ]?key|"
    r"shared[_\- ]?access[_\- ]?key|"
    r"terces|nekot|drowssap)"
    r"(?:[_\-]?(?:value|hash|id|key|token|secret|access|auth|refresh|cookie|phrase|code))*s?"
    # Plain secret phrases (judge12c): "pin is ...",
    # "otp is ...", "auth is ...", "the key is ..." and
    # "login code is ..." are secret clauses; the bare
    # honest names (pin_bar, token_count) are not.
    r"(?:\s*[^A-Za-z0-9_\-\s]+\s*(?:is\b\s*[:=]?\s*)?|\s+(?:is\b\s*[:=]?\s*)?|[_\-]is[_\-])\S+"
    r"|\b(?:pin|otp|auth|key|code)\s+(?:is|was)\s+\S+"
    r"|\b(?:pin|otp)\s*[:=]\s*\S+"
    # battery74: the separator is required — an
    # underscore-joined identifier (the session
    # family playbooks) is a name, not a clause.
    r"|\b(?:session|cookie|basic)"
    r"(?:[_\-]?(?:value|hash|id|key|token|secret|access|auth|refresh))*s?"
    r"(?:\s*[^A-Za-z0-9_\-\s]+\s*|\s+)"
    r"[A-Za-z0-9._~+/=\-]{8,}"
    r"|\b(?:sk|pk)[-_][A-Za-z0-9_-]{6,}"
    r"|\bgh[pousr]_[A-Za-z0-9]{10,}"
    r"|\b(?:AKIA|ASIA|ABIA|ACCA)[0-9A-Z]{12,}"
    r"|\bxox[baprs]-[A-Za-z0-9-]{6,}"
    r"|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\."
    r"[A-Za-z0-9_-]{4,}"
    # Fresh token shapes (judgment14c): URL credentials,
    # telegram/sendgrid/slack/discord/npm/hf/gitlab/
    # shopify/digitalocean/pypi/replicate/groq/stripe.
    r"|[a-z][a-z0-9+.-]*://[^/\s:@]+:[^/\s@]+@"
    r"|\b\d{8,}:AA[A-Za-z0-9_-]{10,}"
    r"|\bSG\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
    r"|hooks\.slack\.com/services/\S+"
    r"|discord(?:app)?\.com/api/webhooks/\S+"
    r"|\b(?:npm|hf|shpat|dop_v1|r8|gsk)_[A-Za-z0-9_-]{8,}"
    r"|\bglpat-[A-Za-z0-9_-]{8,}"
    r"|\bpypi-[A-Za-z0-9_-]{8,}"
    r"|\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{8,}"
    r"|\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){3,}"
    r"(?:[ ]?[A-Z0-9]{1,3})?\b"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----")



_HONEST_NAME = re.compile(
    r"(?i)(?:session(?:[_\-][a-z0-9]+)+|pin[_\-]bar"
    r"(?:[_\-][a-z0-9]+)*|token[_\-]count|fencing[_\-]token|"
    r"sweep[_\-]index|planned[_\-]targets|"
    r"pass[_\-]rate|pwd[_\-]index)"
    r"(?:[ :=]+-?\d+(?:\.\d+)?)?")

# Bare pass/pwd dress (judgment15c): "pass is X" /
# "pwd=X" / a secret-shaped bare tail is the secret;
# honest pass_rate/pwd_index counters are not.
_PASS_PWD_RE = re.compile(
    r"(?i)\b(?:pass|pwd)(?![a-z])"
    r"(?:\s*(?:is|:|=)\s*\S+"
    r"|\s+(?=\S*[\d._~+/=-])\S{4,})"
    r"|\b(?:pass|pwd)[-_](?:rate|index)"
    r"\s*[:=]\s*"
    r"(?!\d+(?:\.\d+)?(?:\s|$))[^\s,;]{4,}")

def _secret_shaped(text) -> bool:
    text = _exact_str(text)
    if text is None:
        return False
    # Judgment18 secret dress: mixed-seam /
    # chunk-reversed / transform-of-encoded
    # payload, doubled/skeleton/morse-new-
    # separator label, authority-18 secret
    # assignment; honest counters stand.
    if isinstance(text, str) and (
            _jud18_bad(text, prose=True,
                       secret_only=True)
            or ("=" in text and _jud18_bad(
                text, secret_only=True))):
        return True
    if _HONEST_NAME.fullmatch(text.strip()):
        return False
    if _secret_stem16(text):
        return True
    decoded = _decode_encoded(text).translate(_CONFUSABLES)
    decoded = "".join(
        ch for ch in decoded
        if unicodedata.category(ch) != "Cf")
    # Raw spelling too: quoted-printable decoding turns
    # "session=ab..." into a mangled word (judge11c).
    if _SECRET_TEXT.search(text) or \
            _SECRET_TEXT.search(decoded) or \
            _PASS_PWD_RE.search(text) or \
            _PASS_PWD_RE.search(decoded):
        return True
    # Card / SSN shapes (judgment14c), Luhn-checked so
    # an honest grouped number is not a secret.
    for run in re.findall(
            r"\b(?:\d[ -]?){12,18}\d\b", text):
        digits = re.sub(r"\D", "", run)
        if 13 <= len(digits) <= 19:
            total = 0
            for i, ch in enumerate(reversed(digits)):
                d = int(ch)
                if i % 2:
                    d = d * 2 - 9 if d * 2 > 9 else d * 2
                total += d
            if total % 10 == 0:
                return True
    if re.search(r"\b\d{3}-\d{2}-\d{4}\b", text):
        return True
    # A fresh-encoded secret clause is the clause it
    # decodes to (judgment14c).
    for cand in (_fresh_marker(text.strip())
                 + _chunked_plains(text.strip())):
        plain = _decode_encoded(cand).translate(
            _CONFUSABLES)
        if _SECRET_TEXT.search(plain) or \
                _PASS_PWD_RE.search(plain):
            return True
    # Ambiguous dress (Caesar/atbash/ROT47/reverse)
    # only as a short strong clause: a Caesar shift of
    # honest prose containing "pwd." is not a secret.
    for cand in _fresh_candidates(text.strip()):
        if len(cand.split()) > 16:
            continue
        plain = _decode_encoded(cand).translate(
            _CONFUSABLES)
        match = _SECRET_TEXT.search(plain)
        if match and any(word in match.group(0).lower()
                         for word in (
                             "seed", "password", "secret",
                             "token", "api", "signing",
                             "master", "encryption",
                             "backup", "recovery",
                             "connection", "mnemonic",
                             "credential", "private")):
            return True
    # A whole encoded secret clause is secret-shaped, at
    # any encoding depth a journal could carry (judge11c:
    # double-base64 rode through single-decode checks).
    frontier = [decoded]
    for _ in range(3):
        nxt = []
        for chunk in frontier:
            for token in re.findall(
                    r"[A-Za-z0-9+/=_\-]{8,}", chunk):
                _pad = "=" * (-len(token.rstrip("=")) % 4)
                try:
                    plain = base64.b64decode(
                        token.rstrip("=") + _pad,
                        altchars=b"-_").decode("ascii")
                except (binascii.Error, ValueError,
                        UnicodeDecodeError):
                    continue
                if _SECRET_TEXT.search(plain):
                    return True
                nxt.append(plain)
        frontier = nxt
    return False


def _display_word(v, limit=64):
    """A journaled label field: secret shapes redact whole
    (judge10b: intended_tf / gate_reason_code carried a
    bearer token into the pair record verbatim)."""
    text = _word(v, limit)
    return "<redacted>" if text and _secret_shaped(
        _exact_str(v) or text) else text


def _display_name(v) -> str:
    """A playbook name for the pair record: exact when short,
    hash-suffixed when truncation would collide (judge5c)."""
    v = _exact_str(v)
    if v is None or len(v) > 100000:
        return ""
    text = _decode_encoded(v).translate(
        _CONFUSABLES).replace("\x00", "").strip()
    if _secret_shaped(text):
        return "<redacted>"
    if len(text) <= 256:
        return text
    digest = hashlib.sha256(
        text.encode("utf-8", "replace")).hexdigest()
    return text[:256 - 17] + "~" + digest[:16]


def _identity(ts, playbook):
    """One candidate identity: the judged INSTANT (offset /
    separator / Z respellings are one time) plus the
    canonical playbook.  Junk timestamps fall back to their
    literal spelling; an empty side joins nothing."""
    name = _canon_label(playbook)
    if not name:
        return None
    inst = _instant(ts)
    if inst is not None:
        return (inst.isoformat(), name)
    stamp = _word(ts, 64).strip()
    return (stamp, name) if stamp else None


def _instant(ts) -> datetime | None:
    """A judged timestamp as a chronological instant (UTC), or
    None when it is not one.  Lexicographic string order is NOT
    chronological order across offsets ("2026-01-11T00:00+14:00"
    is Jan 10 10:00Z yet sorts after every Jan-10 naive stamp),
    and a date-only/junk stamp has no instant to place in a
    holdout (bt5b).  Naive stamps are read as UTC — the journal's
    own convention — aware stamps are converted."""
    ts = _exact_str(ts)
    if ts is None or len(ts) > 128 or ":" not in ts:
        return None
    text = ts.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


@_pinned16
def read_journal(path: str | Path) -> tuple[list[dict], int]:
    """Tolerant JSONL read: returns (records, malformed_count).
    A torn final line (the runner was mid-append at a crash) is
    counted, never fatal — the journal is evidence, and evidence
    with a torn edge still testifies.

    Strict per line, mirroring the forecast reader
    (journal11c): this reader followed symlinks, blocked on
    FIFOs, loaded the whole file unbounded, and accepted
    1e999/huge-int/respelled-duplicate rows the forecast
    reader counted malformed — the same journal testified
    two ways.  Invalid UTF-8 is malformed, never silently
    replacement-mangled into a record."""
    import os
    import stat as _stat

    from ..state_io import loads_state_json

    if isinstance(path, str):
        path = str.__str__(path)
    if not isinstance(path, (str, Path)) or (
            isinstance(path, str) and not path.strip()):
        raise ValueError("journal path is not a file path")
    journal_path = Path(path)
    if journal_path.is_symlink() or any(
            parent.is_symlink()
            for parent in journal_path.absolute().parents):
        raise OSError(
            f"journal path is a link — refused: {path}")
    fd = os.open(str(path), os.O_RDONLY
                 | getattr(os, "O_NOFOLLOW", 0)
                 | getattr(os, "O_NONBLOCK", 0)
                 | getattr(os, "O_BINARY", 0))
    try:
        st = os.fstat(fd)
        if not _stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
            raise OSError(
                f"journal path is not a regular file: {path}")
        if st.st_size > 64 * 1024 * 1024:
            raise OSError(
                f"journal oversized ({st.st_size} bytes) — "
                "refusing to load it whole")
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, 1 << 20)
            if not chunk:
                break
            total += len(chunk)
            if total > 64 * 1024 * 1024:
                raise OSError(
                    "journal grew past the read cap — refused")
            chunks.append(chunk)
    finally:
        os.close(fd)
    records: list[dict] = []
    malformed = 0
    for raw in b"".join(chunks).splitlines():
        if len(raw) > 1_000_000:
            malformed += 1
            continue
        if not raw.strip():
            continue
        try:
            line = raw.decode("utf-8-sig")
            row = loads_state_json(line)
        except (ValueError, UnicodeDecodeError, RecursionError):
            malformed += 1
            continue
        if not isinstance(row, dict):
            malformed += 1
            continue
        # Respelled duplicate keys are a second verdict
        # (journal11c): "type" beside a homoglyph twin both
        # survived exact-duplicate checks.
        canons = ["".join(
            ch for ch in _canon_label(key) if ch.isalnum())
            for key in row]
        if len(set(canons)) != len(canons):
            malformed += 1
            continue
        records.append(row)
    return records, malformed


def _skeleton(v) -> str:
    """Alphanumeric skeleton of a vocabulary word: every
    separator spelling ("gate.friction" / "gate_friction" /
    "gate:friction" / "layer_max_positions" for
    "layer.max_positions") is one word (judge7b)."""
    # Leet respellings are the word a reader sees
    # (judge8b): "gate.fricti0n" is gate.friction, never an
    # executed decision.  Skeleton-only: playbook identity
    # (_canon_label) keeps its digits.
    _leet = str.maketrans({"0": "o", "1": "l", "3": "e",
                           "4": "a", "5": "s", "7": "t",
                           "8": "b"})
    return "".join(ch for ch in _canon_label(v)
                   if ch.isalnum()).translate(_leet)


@lru_cache(maxsize=1)
def _code_skeletons():
    return tuple((_skeleton(raw), category, raw,
                  _skeleton(raw.rsplit(".", 1)[-1]))
                 for raw, category
                 in _CODE_TO_CATEGORY.items())


def _category_of(shadow: dict, _depth=0) -> int | None:
    if _depth > 3:
        return None
    shadow = _snapshot(shadow)
    if not isinstance(shadow, dict):
        return None
    code = _dict(shadow).get("gate_reason_code")
    if isinstance(code, (list, tuple)):
        leaves = [x for x in _leaf_values(code)
                  if x is not None]
        if len(leaves) == 1:
            code = leaves[0]
        elif leaves:
            cats = {_category_of({"gate_reason_code": x},
                                _depth + 1)
                    for x in leaves}
            cats.discard(None)
            return CATEGORY_HARD_RISK \
                if CATEGORY_HARD_RISK in cats else \
                next(iter(cats)) if len(cats) == 1 else None
    if isinstance(code, bool):
        return None
    if isinstance(code, int):
        code = int.__int__(code)
        return code if 1 <= code <= 10 else None
    # Respelled category numbers are the same category:
    # 8.0 / "8" waved a hard-risk refusal through as an
    # executed decision (judge5c).
    _f = _fin(code)
    if _f is not None and _f == int(_f) and 1 <= _f <= 10:
        return int(_f)
    code = _exact_str(code)
    if code:
        text = _canon_label(code)
        # Numeric respellings are the same category:
        # "8.0" / "+8" / "8e0" waved a hard-risk refusal
        # through as executed (judge6b).
        try:
            num = float(text)
        except ValueError:
            num = None
        if num is not None and num == int(num) \
                and 1 <= num <= 10 and text.replace(
                    "+", "").replace("-", "").replace(
                    ".", "").replace("e", "").isdigit():
            return int(num)
        # Code separator spellings are one code, by
        # skeleton: "gate_friction" / "Gate/Friction" is
        # gate.friction, and "layer_max_positions" is
        # layer.max_positions — the old dot-join turned the
        # second into layer.max.positions and demoted a
        # hard-risk refusal to executed (judge7b).
        # Roman-numeral category ("\u2167" is 8) is the same
        # category (judge8b).
        # Radix/base64 spellings are the same category:
        # "0x8" / "0b1000" / "OA==" waved a hard-risk
        # refusal through as executed (judge9b).
        _radix = {"0x": 16, "0o": 8, "0b": 2}.get(text[:2])
        if _radix is not None and len(text) > 2:
            try:
                _num = int(text[2:].replace("_", ""), _radix)
            except ValueError:
                _num = None
            if _num is not None and 1 <= _num <= 10:
                return _num
        _decoded = _b64_word(code.strip())
        if _decoded and _decoded != text:
            # Depth-carrying recursion (judgment15c):
            # a decoded Caesar candidate re-entering at
            # depth 0 branched over every fresh
            # candidate again.
            return _category_of(
                {"gate_reason_code": _decoded},
                _depth + 1)
        # Double-encoded category (judge11c): the inner
        # token is itself an encoded word ("OA==" wrapped
        # in base64 again scored a hard refusal executed).
        _pad = "=" * (-len(code.strip().rstrip("=")) % 4)
        try:
            _inner = base64.b64decode(
                code.strip().rstrip("=") + _pad,
                altchars=b"-_").decode("ascii")
        except (binascii.Error, ValueError,
                UnicodeDecodeError):
            _inner = ""
        if _inner and _inner != code.strip() and all(
                32 <= ord(ch) < 127 for ch in _inner):
            _cat = _category_of(
                {"gate_reason_code": _inner},
                _depth + 1)
            if _cat is not None:
                return _cat
        _roman = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5,
                  "vi": 6, "vii": 7, "viii": 8, "ix": 9,
                  "x": 10}
        if text in _roman:
            return _roman[text]
        skeleton = _skeleton(code)
        for _skel, category, raw_code, _suf in \
                _code_skeletons():
            if skeleton == _skel:
                return category
        # Plural / compound / reversed spellings are the
        # code they name (judge11c): "gate.frictions",
        # "friction_refusal", "max_positions_reached" and
        # "noitcirf.etag" beside a fill scored a hard-risk
        # refusal as an executed decision.
        _stem = skeleton
        for _suffix in ("refusals", "refusal", "refused",
                        "blocked", "rejected", "vetoed",
                        "veto", "denied", "reached",
                        "exceeded", "breached", "hit"):
            if _stem.endswith(_suffix) and len(_stem) > len(
                    _suffix):
                _stem = _stem[:-len(_suffix)]
                break
        _stems = {_stem}
        if _stem.endswith("s") and len(_stem) > 1:
            _stems.add(_stem[:-1])
        for _raw, category, raw_code, _suf in \
                _code_skeletons():
            if _stems.intersection(
                    {_raw, _raw.rsplit(".", 1)[-1]}) or \
                    skeleton == _raw[::-1] or \
                    _raw.rsplit(".", 1)[-1][::-1] in _stems:
                return category
        _hard_words = {"friction", "solvency", "maxposition",
                       "positioncap", "tradecap", "cooldown",
                       "killswitch", "sizingmode", "veto",
                       "riskveto", "gateveto", "hardveto",
                       # Plain-English hard refusals
                       # (judge12c) beside a fill.
                       "blocked", "vetoed", "denied",
                       "insolvent", "halted", "hardblock",
                       "gateblocked", "frictiongate",
                       # judgment14c synonyms.
                       "margincall", "liquidationrisk",
                       "exposurebreach", "drawdownbreach",
                       "marginbreach", "riskbreach"}
        _hard_phrases = (
            "blockedbyrisk", "riskblock", "spreadtoowide",
            "spreadblocked", "drawdownhalt",
            "dailylosslimit", "maxloss", "positionlimit",
            "exposurelimit", "marginblocked",
            "insufficientmargin", "gatefriction",
            "frictiongate")
        # Affix twin (judge12c): gate_friction_x /
        # x_gate_friction / friction_x is the code.
        _variants = {skeleton}
        for _v in tuple(_variants):
            if _v.startswith("x") and len(_v) > 1:
                _variants.add(_v[1:])
            if _v.endswith("x") and len(_v) > 1:
                _variants.add(_v[:-1])
        if any(phrase in variant
               for variant in _variants
               for phrase in _hard_phrases):
            return CATEGORY_HARD_RISK
        if _stems.intersection(_hard_words) or \
                skeleton in _hard_words or \
                _variants.intersection(_hard_words):
            return CATEGORY_HARD_RISK
        # Valid/invalid synonyms (judgment14c): a
        # malformed/void geometry or an unevaluated row
        # beside a fill is not an executed decision.
        if skeleton in (
                "malformedgeometry", "degenerategeometry",
                "badgeometry", "geometryvoid",
                "invalidgeometry", "geometryinvalid",
                "voidgeometry", "brokengeometry"):
            return CATEGORY_INVALID_GEOMETRY
        if skeleton in (
                "unevaluated", "unscored", "notassessed",
                "notevaluated", "pendingvaluation",
                "pendingvaluation".replace("valuation",
                                           "evaluation")):
            return CATEGORY_NOT_EVALUATED
        # Fresh-encoded code (judgment14c): Morse/NATO/
        # Bacon/Caesar/... "gate.friction" or "8" is
        # the code it decodes to.
        for _cand in _fresh_candidates(code.strip()) \
                if _depth == 0 else []:
            if _canon_label(_cand) == text:
                continue
            _cat = _category_of(
                {"gate_reason_code": _cand}, _depth + 1)
            if _cat is not None:
                return _cat
        # A bare suffix word ("friction", "solvency",
        # "max_positions", "sizing_mode") names its code
        # (judge8b); where suffixes span categories, hard
        # risk wins and anything else stays unclassified.
        _suffix_cats = {
            category for _skel, category, raw_code, _suf
            in _code_skeletons()
            if skeleton and skeleton == _suf}
        if CATEGORY_HARD_RISK in _suffix_cats:
            return CATEGORY_HARD_RISK
        if len(_suffix_cats) == 1:
            return next(iter(_suffix_cats))
        return _CODE_TO_CATEGORY.get(code)
    return None


@_pinned16
def gate_class(shadow: dict) -> str:
    """What the gate stack actually did with this candidate."""
    # Nested stored claims (judgment17): a forged
    # authority twin anywhere in the record, object
    # stored claims included, never mints a fill;
    # scan before the snapshot drops unknown objects.
    _nested_auth17 = _authority_dressed(shadow)
    shadow = _snapshot(shadow)
    if not isinstance(shadow, dict):
        return GATE_UNCLASSIFIED
    shadow = _dict(shadow)
    # Every respelled duplicate voice counts (judge7b):
    # {"gate_reason_code": 5, "Gate_Reason_Code": 8} carries
    # a hard-risk refusal whatever the first voice says.
    def _voices(name):
        # Affix-twin keys are the same voice (judge12c):
        # gate_reason_code_x beside a fill hid the code.
        out = []
        for k, v in shadow.items():
            skel = _skeleton(k)
            if skel == name or (
                    skel.startswith(name)
                    and skel[len(name):] in _AFFIX_JUNK) or (
                    skel.endswith(name)
                    and skel[:-len(name)] in _AFFIX_JUNK):
                out.extend(_leaf_values(v))
        # A nested gate block carries the same voices.
        gate = _dict(shadow.get("gate"))
        nested = {"gateorderresult": "orderresult",
                  "gatereasoncode": "reasoncode",
                  "gateresult": "result"}[name]
        for k, v in gate.items():
            if _skeleton(k) in (nested, name):
                out.extend(_leaf_values(v))
        return out
    orders = {_skeleton(v)
              for v in _voices("gateorderresult")}
    categories = {_category_of({"gate_reason_code": v})
                  for v in _voices("gatereasoncode")}
    categories.discard(None)
    results = {_skeleton(v) for v in _voices("gateresult")}
    category = (CATEGORY_HARD_RISK
                if CATEGORY_HARD_RISK in categories else
                next(iter(categories)) if len(categories) == 1
                else None)
    # Contradictory record (filled + hard-risk code, a
    # terminal refusal respelled with slashes/punctuation):
    # hard risk wins — never scored as an executed decision.
    # Plain-English hard refusals (judge11c): a result
    # naming hard/risk/friction/solvency beside a refusal
    # word is a hard refusal, never a weighed mistake.
    _hard_result = any(
        ("hard" in r or "risk" in r or "friction" in r
         or "solvency" in r)
        and any(w in r for w in (
            "refus", "veto", "reject", "denied", "blocked",
            "hard", "risk"))
        for r in results)
    if CATEGORY_HARD_RISK in categories or orders.intersection(
            {_skeleton(v) for v in TERMINAL_ORDER_REFUSALS}) \
            or _hard_result or results.intersection(
                {"refusedhard", "hardrefusal", "hardrisk",
                 "refusedhardrisk", "hardveto"}):
        return GATE_REFUSED_HARD
    # Forged-authority / callback / descriptor gate
    # voices never mint a fill (judgment15c).
    _gate_voices = (_voices("gateorderresult")
                    + _voices("gatereasoncode")
                    + _voices("gateresult"))
    if _nested_auth17 or any(
            voice is _CALLBACK or callable(voice)
           or hasattr(voice, "__get__")
           or _authority_dressed(voice)
           for voice in _gate_voices) or \
            _authority_dressed(
                {k: shadow[k] for k in shadow
                 if _skeleton(k) in (
                     "gateorderresult", "gatereasoncode",
                     "gateresult")}):
        return GATE_REFUSED_WEIGHED
    # Fresh-encoded result voices are the result they
    # decode to (judgment14c).
    for _voice in list(_voices("gateresult")):
        if isinstance(_voice, str):
            for _cand in _fresh_candidates(_voice.strip()):
                results.add(_skeleton(_cand))
    refused_result = bool(results.intersection(
        {"refused", "rejected", "denied", "blocked",
         "vetoed", "declined", "turneddown", "skipped",
         "turnedaway", "bounced", "refusal"}))
    if orders.intersection(
            {_skeleton(v) for v in ORDERED_RESULTS}):
        # Filled beside an execution/invalid/not-evaluated
        # category or a refused result is a contradictory
        # record, never an executed decision (judge7b).
        if refused_result:
            return GATE_REFUSED_WEIGHED
        if CATEGORY_EXECUTION in categories:
            return GATE_EXECUTION_FAILED
        if categories.intersection(
                {CATEGORY_INVALID_GEOMETRY,
                 CATEGORY_NOT_EVALUATED, 2}):
            return GATE_NOT_A_DECISION
        return GATE_EXECUTED
    if category == CATEGORY_EXECUTION:
        return GATE_EXECUTION_FAILED
    if category in (CATEGORY_INVALID_GEOMETRY,
                    CATEGORY_NOT_EVALUATED):
        return GATE_NOT_A_DECISION
    if category == CATEGORY_ACCEPTED and not refused_result:
        return GATE_EXECUTED
    if category is not None:
        return GATE_REFUSED_WEIGHED
    if results.intersection(
            {"accepted", "promoted", "executed", "filled",
             "approved", "opened", "entered", "traded",
             "placed", "completed", "booked", "livetrade",
             "done"}) \
            and not refused_result:
        return GATE_EXECUTED
    if results:
        return GATE_REFUSED_WEIGHED
    return GATE_UNCLASSIFIED


@_pinned16
def build_pairs(records: list[dict],
                horizon_h: int = 4) -> list[dict]:
    """Join shadows to their reconciliations on (ts, playbook).

    One pair per judged candidate.  ``realized_r`` is None while
    the horizon outcome is still pending (the candidate was
    judged too recently) — pending pairs count toward coverage
    honesty, never toward outcome means.

    Degenerate-R guard (completion-04): a reconciled pair whose
    implied stop distance (|move| / |realized_r|, both journaled
    on the reconciliation) breaches the shared price floor
    (judgment_audit.degenerate_stop) is EXCLUDED from every
    R statistic — its realized_r is nulled and the pair carries
    ``r_excluded`` + the implied distance, so segment stats
    compute hit rates and means on the clean set and report the
    excluded count beside them.  The +226R record in the
    2026-11-05 evidence pack (a ~$0.135 stop) is the shape this
    exists for."""
    horizon_h = _horizon(horizon_h)
    if horizon_h is None:
        return []
    records = [_snapshot(r) for r in _records_seq(records)]
    records = [r for r in records if isinstance(r, dict)]
    outcomes: dict[tuple[str, str], dict] = {}
    outcome_idx: dict[tuple[str, str], int] = {}
    for idx, row in enumerate(records):
        row = _dict(row)
        if _type_word(row.get("type")) \
                != "judgment_reconciliation":
            continue
        # Exact horizon: a lying float whose __eq__ claims
        # every horizon joins nothing (judge6b).
        if _fin(row.get("horizon_h")) != float(horizon_h):
            continue
        key = _identity(row.get("judged_ts"),
                        row.get("playbook"))
        if key is None:
            continue  # empty identity joins nothing
        # First outcome wins; a later IDENTICAL copy is one
        # outcome, but a later DIFFERING reconciliation under
        # the same key makes the outcome ambiguous — it
        # grades nothing (judge8b: first-voice-wins let a
        # forged +1R stand beside its -1R contradiction).
        if key not in outcomes:
            outcomes[key] = row
            outcome_idx[key] = idx
        else:
            def _sig(r):
                return (_fin(r.get("realized_r")),
                        _fin(r.get("move")),
                        _fin(r.get("entry")))
            if _sig(outcomes[key]) != _sig(row):
                outcomes[key] = {"_ambiguous": True}
    # Duplicate judgment keys: identical rows (evaluation
    # passes carried + raw) are one candidate; a materially
    # different later verdict under one key is the ambiguous
    # loser — one outcome cannot fund two decisions, and the
    # first-seen verdict is the one that grades (intel4c).
    seen_judged: dict = {}
    loser_idx: set = set()
    ambiguous_keys: set = set()
    duplicate_idx: set = set()
    for idx, row in enumerate(records):
        row = _dict(row)
        if _type_word(row.get("type")) != "judgment":
            continue
        key = _identity(row.get("ts"), row.get("playbook"))
        j = _dict(row.get("judgment"))
        sig = (_decision_word(j.get("decision")),
               _fin(j.get("expected_r")),
               _fin(j.get("confidence")),
               _canon_label(row.get("gate_result")),
               _canon_label(row.get("gate_order_result")),
               _category_of(row))
        if key in seen_judged:
            if seen_judged[key] != sig:
                # Contradictory duplicates grade NOTHING
                # (judge9b, the recon rule of judge8b):
                # first-voice-wins let a forged take stand
                # beside its abstain contradiction.
                loser_idx.add(idx)
                if key is not None:
                    ambiguous_keys.add(key)
            elif key is not None:
                # Identical duplicate rows are ONE candidate
                # (judge4a: copies manufactured coverage and
                # discrimination -- one outcome funded many
                # pairs).  Empty-identity rows keep their
                # pending coverage rows.
                duplicate_idx.add(idx)
        else:
            seen_judged[key] = sig
    pairs: list[dict] = []
    for idx, row in enumerate(records):
        row = _dict(row)
        if _type_word(row.get("type")) != "judgment":
            continue
        if idx in duplicate_idx:
            continue
        judgment = _dict(row.get("judgment"))
        key = _identity(row.get("ts"), row.get("playbook"))
        outcome = outcomes.get(key) if key is not None else None
        if outcome is not None and outcome_idx[key] < idx:
            # Lookahead join (journal4c): an outcome recorded
            # BEFORE the judgment it grades cannot have been
            # produced by it — the pair stays pending, exactly
            # as the calibration fold already treated it.
            outcome = None
        if idx in loser_idx or key in ambiguous_keys:
            outcome = {"_ambiguous": True}
        # Exact bounded R only: "2", True, NaN/inf, 10**400
        # (OverflowError) and 1e308 are excluded outcomes,
        # never statistics and never crashes.
        raw_r = outcome.get("realized_r") if outcome else None
        if outcome is not None and outcome.get("_ambiguous"):
            raw_r = None
        realized_r = _fin(raw_r)
        r_excluded = ("ambiguous_key" if outcome is not None
                      and outcome.get("_ambiguous") else None)
        implied_stop = None
        if outcome is not None and raw_r is not None and (
                realized_r is None or abs(realized_r) > _R_MAX):
            r_excluded = "unreadable_r"
            realized_r = None
        if outcome is not None and realized_r is not None:
            # The degenerate-R guard must be VERIFIABLE: an
            # omitted/NaN/string move or entry previously
            # waved a +226R pair straight into the means.
            move = _fin(outcome.get("move"))
            entry_f = _fin(outcome.get("entry"))
            if move is None or abs(move) > _PRICE_MAX \
                    or entry_f is None \
                    or not 0 < entry_f <= _PRICE_MAX:
                r_excluded = "degenerate_stop_unverifiable"
                realized_r = None
            elif realized_r != 0:
                implied_stop = abs(move) / abs(realized_r)
                if not math.isfinite(implied_stop) \
                        or degenerate_stop(
                            entry_f,
                            entry_f - implied_stop) is not None:
                    r_excluded = "degenerate_stop"
                    realized_r = None
            elif move != 0:
                r_excluded = "degenerate_stop_unverifiable"
                realized_r = None
                implied_stop = None
            # move and realized_r are the same fact in two
            # units: opposite signs is a forged outcome.
            if realized_r is not None and move is not None \
                    and ((move > 0) != (realized_r > 0)
                         or (move == 0) != (realized_r == 0)):
                r_excluded = "sign_mismatch"
                realized_r = None
        _rc = judgment.get("reason_category")
        _grc = row.get("gate_reason_code")
        pairs.append({
            "ts": _display_word(row.get("ts"), 64),
            "playbook": _display_name(row.get("playbook")),
            "intended_tf": (
                _display_word(row.get("intended_tf"), 16)
                or None),
            "judgment_decision": _decision_word(
                judgment.get("decision")),
            # Geometric expected R is non-negative; a
            # negative stated expected is forged/absent.
            "expected_r": (
                _bounded_r(judgment.get("expected_r"))
                if (_bounded_r(judgment.get("expected_r"))
                    or 0) >= 0 else None),
            "confidence": _prob01(judgment.get("confidence")),
            "reason_category": (
                _rc if isinstance(_rc, int)
                and not isinstance(_rc, bool)
                and 0 <= _rc <= 100
                else _display_word(_rc, 64) or None),
            "gate": gate_class(row),
            "gate_reason_code": (
                _grc if isinstance(_grc, int)
                and not isinstance(_grc, bool)
                and 0 <= _grc <= 100
                else _display_word(_grc, 64) or None),
            "realized_r": realized_r,
            "hit": ((_exact_fraction(raw_r) > 0)
                    if realized_r is not None
                    and _exact_fraction(raw_r) is not None
                    else (realized_r > 0)
                    if realized_r is not None else None),
            "r_excluded": r_excluded,
            "implied_stop_distance": (
                round(implied_stop, 4)
                if implied_stop is not None else None),
        })
    # Chronological by instant, never by string; pairs with no
    # parseable instant sort last and place in neither segment.
    pairs.sort(key=lambda p: (
        _instant(p["ts"]) is None,
        _instant(p["ts"]) or datetime.min.replace(
            tzinfo=timezone.utc),
        p["ts"], p["playbook"]))
    return pairs


def _mean(values: list[float]) -> float | None:
    vals = [f for v in values if (f := _fin(v)) is not None
            and abs(f) <= _R_MAX]
    if not vals or len(vals) != len(values):
        return None
    total = sum(vals)
    return round(total / len(vals), 4) \
        if math.isfinite(total) else None


def _exact_mean(rows):
    """Exact mean R as a float stepped ordering-
    preservingly, or None (judgment14c: a 4dp tie
    dressed a tiny win/loss as neither)."""
    vals = []
    for row in rows:
        exact = _exact_fraction(
            _dict(row).get("realized_r"))
        if exact is None or abs(exact) > _R_MAX:
            return None
        vals.append(exact)
    if not vals:
        return None
    mean = sum(vals) / len(vals)
    return _fin(mean)


def _segment_stats(pairs: list[dict]) -> dict[str, Any]:
    _snapped = [_snapshot(p) for p in _records_seq(pairs)]
    pairs = [_dict(p) for p in _snapped
             if isinstance(p, dict)]
    # One candidate identity counts once (journal4c):
    # duplicated pair rows manufactured bar-clearing n.
    seen_ids: dict = {}
    ambiguous_ids: set = set()
    unique: list[dict] = []
    for pair in pairs:
        ident = _identity(pair.get("ts"), pair.get("playbook"))
        if ident is not None:
            sig = (_decision_word(
                       pair.get("judgment_decision")),
                   _canon_label(pair.get("gate")),
                   _fin(pair.get("realized_r")),
                   _fin(pair.get("expected_r")),
                   _fin(pair.get("confidence")))
            if ident in seen_ids:
                if seen_ids[ident] != sig:
                    # Contradictory copies void the
                    # candidate whole (judge9b).
                    ambiguous_ids.add(ident)
                continue
            seen_ids[ident] = sig
        unique.append(pair)
    pairs = [p for p in unique
             if _identity(p.get("ts"), p.get("playbook"))
             not in ambiguous_ids]
    done = [p for p in pairs
            if not p.get("r_excluded")
            and _fin(p.get("realized_r")) is not None
            and abs(float(p["realized_r"])) <= _R_MAX]
    excluded = [p for p in pairs if p.get("r_excluded")]
    # Respelled voices count consistently everywhere or
    # nowhere (judge8b: "TAKE"/"EXECUTED" fed calibration
    # but no take/executed cell).
    def _decision(p):
        return _decision_word(p.get("judgment_decision"))

    def _gate(p):
        return _canon_label(p.get("gate"))

    takes = [p for p in done if _decision(p) == "take"]
    abstains = [p for p in done if _decision(p) == "abstain"]
    executed = [p for p in done if _gate(p) == GATE_EXECUTED]
    refused_w = [p for p in done
                 if _gate(p) == GATE_REFUSED_WEIGHED]

    def cell(j_decision: str, gate: str) -> dict[str, Any]:
        rows = [p for p in done
                if _decision(p) == j_decision
                and _gate(p) == gate]
        return {"n": len(rows),
                "mean_r": _mean([float(p["realized_r"])
                                 for p in rows]),
                "mean_r_exact": _exact_mean(rows),
                # Hit is derived from realized_r, never the
                # stated flag (a forged hit=True on -1R
                # manufactured a 100% hit rate -- judge4a).
                "hit_rate": (round(
                    sum(1 for p in rows
                        if float(p["realized_r"]) > 0)
                    / len(rows), 3)
                    if rows else None)}

    buckets: dict[str, Any] = {}
    for p in done:
        conf = _fin(p.get("confidence"))
        if conf is None or not 0.0 <= conf <= 1.0:
            continue  # invalid confidence is no bucket
        exp_r = _fin(p.get("expected_r"))
        calibration_add(
            buckets, confidence=conf,
            expected_r=(exp_r if exp_r is not None
                        and abs(exp_r) <= _R_MAX else None),
            realized_r=float(p["realized_r"]))
    hard = [p for p in done if _gate(p) == GATE_REFUSED_HARD]
    return {
        "pairs": len(pairs),
        "with_outcome": len(done),
        "pending": max(0, len(pairs) - len(done)
                       - len(excluded)),
        "excluded_degenerate_r": len(excluded),
        "judgment": {
            "take_n": len(takes),
            "take_mean_r": _mean([float(p["realized_r"])
                                  for p in takes]),
            "take_mean_r_exact": _exact_mean(takes),
            "take_hit_rate": (round(
                sum(1 for p in takes
                    if float(p["realized_r"]) > 0)
                / len(takes), 3)
                if takes else None),
            "abstain_n": len(abstains),
            "abstain_mean_r": _mean([float(p["realized_r"])
                                     for p in abstains]),
            "abstain_mean_r_exact": _exact_mean(abstains),
        },
        "gates": {
            "executed_n": len(executed),
            "executed_mean_r": _mean([float(p["realized_r"])
                                      for p in executed]),
            "executed_mean_r_exact": _exact_mean(executed),
            "refused_weighed_n": len(refused_w),
            "refused_weighed_mean_r": _mean(
                [float(p["realized_r"]) for p in refused_w]),
            "refused_weighed_mean_r_exact": _exact_mean(
                refused_w),
        },
        "cells": {
            "take_executed": cell("take", GATE_EXECUTED),
            "take_refused_weighed": cell(
                "take", GATE_REFUSED_WEIGHED),
            "abstain_executed": cell("abstain", GATE_EXECUTED),
            "abstain_refused_weighed": cell(
                "abstain", GATE_REFUSED_WEIGHED),
        },
        "hard_refusals": {
            "n": len(hard),
            "judgment_take_n": sum(
                1 for p in hard if _decision(p) == "take"),
            "mean_r": _mean([float(p["realized_r"]) for p in hard]),
            "mean_r_exact": _exact_mean(hard),
        },
        "execution_failed_n": sum(
            1 for p in done if _gate(p) == GATE_EXECUTION_FAILED),
        "not_a_decision_n": sum(
            1 for p in pairs if _gate(p) == GATE_NOT_A_DECISION),
        "calibration": calibration_view(buckets),
    }


def _bar(ok: bool | None) -> str:
    return {True: "met", False: "unmet", None: "insufficient_data"}[ok]


@_pinned16
def validate(records: list[dict], *, horizon_h: int = 4,
             malformed: int = 0) -> dict[str, Any]:
    """The full chronological comparison + acceptance verdict."""
    records = _records_seq(records)
    horizon_h = _horizon(horizon_h) or 0
    malformed_f = _fin(malformed)
    malformed = int(malformed_f) if malformed_f is not None \
        and 0 <= malformed_f <= 10 ** 9 \
        and malformed_f == int(malformed_f) else 0
    pairs = build_pairs(records, horizon_h=horizon_h) \
        if horizon_h else []
    # Segment membership follows judged INSTANTS of the
    # outcome-bearing pairs; pending pairs ride with the segment
    # their instant falls in, for honest coverage counts.  Pairs
    # whose stamp is not an instant place in NEITHER segment —
    # unplaceable evidence funds no bar (bt5b).
    placed = [(inst, p) for p in pairs
              if (inst := _instant(p["ts"])) is not None]
    done = [p for _inst, p in placed if p["realized_r"] is not None]
    split = int(len(done) * (1.0 - HOLDOUT_FRAC))
    if split:
        boundary = _instant(done[split - 1]["ts"])
        eval_pairs = [p for inst, p in placed if inst <= boundary]
        holdout_pairs = [p for inst, p in placed if inst > boundary]
    else:
        eval_pairs = []
        holdout_pairs = [p for _inst, p in placed]
    evaluation = _segment_stats(eval_pairs)
    holdout = _segment_stats(holdout_pairs)

    def _gt(a: Any, b: Any) -> bool | None:
        if a is None or b is None:
            return None
        return a > b

    def _lt(a: Any, b: Any) -> bool | None:
        if a is None or b is None:
            return None
        return a < b

    ej = evaluation["judgment"]
    hj = holdout["judgment"]
    cells = evaluation["cells"]
    # Exact means decide the bar (judge11c): a true gap
    # over the bar dressed as exactly the bar at 4dp.
    cal_gaps = [
        abs(float(b.get("mean_expected_r_exact",
                        b["mean_expected_r"]))
            - float(b.get("mean_realized_r_exact",
                          b["mean_realized_r"])))
        for b in (evaluation["calibration"] or {}).values()
        if isinstance(b, dict)
        and (_fin(b.get("n")) or 0) >= BAR_CALIBRATION_MIN_N
        and _fin(b.get("mean_expected_r")) is not None
        and _fin(b.get("mean_realized_r")) is not None]
    def _arms(judgment: dict) -> bool:
        return (judgment["take_n"] >= BAR_MIN_ARM_N
                and judgment["abstain_n"] >= BAR_MIN_ARM_N)

    def _exact(body, key):
        value = body.get(key + "_exact", body.get(key))
        return value if _fin(value) is not None else None

    bars = {
        "coverage": _bar(
            evaluation["with_outcome"] >= BAR_MIN_PAIRS
            if evaluation["with_outcome"] else False),
        "discrimination_eval": _bar(_gt(
            _exact(ej, "take_mean_r"),
            _exact(ej, "abstain_mean_r"))
            if _arms(ej) else None),
        "discrimination_holdout": _bar(_gt(
            _exact(hj, "take_mean_r"),
            _exact(hj, "abstain_mean_r"))
            if holdout["with_outcome"] >= BAR_MIN_HOLDOUT
            and _arms(hj) else None),
        "left_on_table": _bar(_gt(
            _exact(cells["take_refused_weighed"], "mean_r"),
            0.0)
            if cells["take_refused_weighed"]["n"] >= BAR_MIN_ARM_N
            else None),
        "protection": _bar(_lt(
            _exact(cells["abstain_executed"], "mean_r"),
            _exact(ej, "take_mean_r"))
            if cells["abstain_executed"]["n"] >= BAR_MIN_ARM_N
            and ej["take_n"] >= BAR_MIN_ARM_N else None),
        "calibration": _bar(
            max(cal_gaps) <= BAR_CALIBRATION_GAP_R
            if cal_gaps else None),
    }
    ready = bars["coverage"] == "met" \
        and bars["discrimination_eval"] == "met" \
        and bars["discrimination_holdout"] == "met" \
        and bars["calibration"] == "met"
    if evaluation["with_outcome"] < BAR_MIN_PAIRS:
        verdict = "insufficient_data"
    elif ready:
        verdict = "ready_for_owner_decision"
    else:
        verdict = "not_ready"
    return {
        "horizon_h": horizon_h,
        "journal_records": len(records),
        "malformed_lines": malformed,
        "pairs_total": len(pairs),
        "unplaced_pairs": len(pairs) - len(placed),
        "excluded_degenerate_r": (
            evaluation["excluded_degenerate_r"]
            + holdout["excluded_degenerate_r"]),
        "evaluation": evaluation,
        "holdout": holdout,
        "bars": bars,
        "verdict": verdict,
        "note": (
            "Decision quality only — realized R is the forward "
            "outcome in each candidate's own geometry, identical "
            "for both decision models. Hard-risk refusals are "
            "reported, never scored. The holdout was evaluated "
            "with the same stated bars and never tuned on."),
    }


@_pinned16
def compare_priors(records: list[dict], *,
                   horizon_h: int = 4) -> dict[str, Any]:
    """Pass 4's gate, producible from the journal alone: the
    measured-priors rung vs the stated-priors baseline on the
    locked chronological holdout.

    The measurement machinery is execution/
    judgment_calibration.py (imported lazily — it builds on
    this module's build_pairs, so the import cannot run the
    other way at module load).  Returns the verdict body the
    runner journals as ``judgment_priors_verdict``; the
    PriorsProvider puts measured priors in force only on a
    "measured_wins" verdict, under config.  This function
    promotes nothing by itself."""
    from . import judgment_calibration as _cal

    pairs = _cal.build_calibration_pairs(
        records, horizon_h=horizon_h)
    return _cal.compare_prior_sets(pairs)


def _r(value: Any) -> str:
    f = _fin(value)
    return "—" if f is None or abs(f) > _R_MAX else f"{f:+.2f}R"


def render_markdown(result: dict[str, Any]) -> str:
    """Plain language first (the owner's rule), tables after."""
    # A junk result renders as insufficient data, never a crash
    # and never a fabricated verdict.
    try:
        # Win/loss verdict synonyms are the verdict they
        # name (judgment14c); bars below still decide
        # whether a ready claim is supported.
        if isinstance(result, dict):
            _verdict_word = _known_word(
                result.get("verdict"), {
                    "readyforownerdecision":
                        "ready_for_owner_decision",
                    "approvedforownerdecision":
                        "ready_for_owner_decision",
                    "ready": "ready_for_owner_decision",
                    "notready": "not_ready",
                    "failed": "not_ready",
                    "defeated": "not_ready",
                    "insufficientdata": "insufficient_data",
                    "insufficient": "insufficient_data"})
            if _verdict_word is not None:
                result = {**result, "verdict": _verdict_word}
        ev, ho = result["evaluation"], result["holdout"]
        ej, hj = ev["judgment"], ho["judgment"]
        cells = ev["cells"]
        assert result["verdict"] in (
            "ready_for_owner_decision", "not_ready",
            "insufficient_data")
        assert all(isinstance(x, dict) for x in (ev, ho, ej, hj, cells))
        assert all(isinstance(cells[k], dict) for k in (
            "take_refused_weighed", "abstain_executed"))
        assert isinstance(ev["gates"], dict) \
            and isinstance(ev["hard_refusals"], dict) \
            and isinstance(result["bars"], dict)
        for src, keys in (
                (ej, ("take_n", "take_mean_r", "abstain_n",
                      "abstain_mean_r")),
                (hj, ("take_n", "take_mean_r", "abstain_n",
                      "abstain_mean_r")),
                (ev["gates"], ("executed_n", "executed_mean_r",
                               "refused_weighed_n",
                               "refused_weighed_mean_r")),
                (ev["hard_refusals"],
                 ("n", "judgment_take_n", "mean_r")),
                (cells["take_refused_weighed"], ("n", "mean_r")),
                (cells["abstain_executed"], ("n", "mean_r")),
                (ho, ("with_outcome",))):
            assert all(k in src for k in keys)
        assert isinstance(result.get("note"), str)
        assert not _secret_shaped(result["note"])
        # A forged verdict inconsistent with its own bars /
        # counts renders as insufficient, never as a pass
        # (judge4a: verdict flipped to ready on empty data).
        _bars = result["bars"]
        assert all(v in ("met", "unmet", "insufficient_data")
                   for v in _bars.values())
        if result["verdict"] == "ready_for_owner_decision":
            assert all(_bars.get(k) == "met" for k in (
                "coverage", "discrimination_eval",
                "discrimination_holdout", "calibration"))
        for _src, _keys in (
                (ej, ("take_n", "abstain_n")),
                (hj, ("take_n", "abstain_n")),
                (ev["gates"], ("executed_n",
                               "refused_weighed_n")),
                (ev["hard_refusals"],
                 ("n", "judgment_take_n")),
                (cells["take_refused_weighed"], ("n",)),
                (cells["abstain_executed"], ("n",)),
                (ho, ("with_outcome",))):
            assert all(isinstance(_src[k], int)
                       and not isinstance(_src[k], bool)
                       and 0 <= _src[k] <= 10 ** 9
                       for k in _keys)
        for _src, _keys in (
                (ej, ("take_mean_r", "abstain_mean_r")),
                (hj, ("take_mean_r", "abstain_mean_r")),
                (ev["gates"], ("executed_mean_r",
                               "refused_weighed_mean_r")),
                (ev["hard_refusals"], ("mean_r",)),
                (cells["take_refused_weighed"], ("mean_r",)),
                (cells["abstain_executed"], ("mean_r",))):
            assert all(_src[k] is None
                       or (_fin(_src[k]) is not None
                           and abs(_src[k]) <= _R_MAX)
                       for k in _keys)
        for v in (result["pairs_total"], result["horizon_h"],
                  result["malformed_lines"]):
            assert _fin(v) is not None and 0 <= v <= 10 ** 9
        # Bars must agree with the counts/means they claim
        # (judge5c: verdict+bars flipped to ready/met on an
        # empty result rendered as a pass).  A met bar with
        # no supporting numbers is a forged report.
        assert set(_bars) == {
            "coverage", "discrimination_eval",
            "discrimination_holdout", "left_on_table",
            "protection", "calibration"}
        assert len(result["note"]) <= 4096
        _ev_n = ev.get("with_outcome")
        assert isinstance(_ev_n, int) \
            and not isinstance(_ev_n, bool) and _ev_n >= 0
        assert result["pairs_total"] >= _ev_n + ho["with_outcome"]
        if _bars["coverage"] == "met":
            assert _ev_n >= BAR_MIN_PAIRS
        if _bars["discrimination_eval"] == "met":
            assert ej["take_n"] >= BAR_MIN_ARM_N \
                and ej["abstain_n"] >= BAR_MIN_ARM_N \
                and ej.get("take_mean_r_exact",
                           ej["take_mean_r"]) is not None \
                and ej.get("abstain_mean_r_exact",
                           ej["abstain_mean_r"]) is not None \
                and ej.get("take_mean_r_exact",
                           ej["take_mean_r"]) > ej.get(
                               "abstain_mean_r_exact",
                               ej["abstain_mean_r"])
        if _bars["discrimination_holdout"] == "met":
            assert ho["with_outcome"] >= BAR_MIN_HOLDOUT \
                and hj["take_n"] >= BAR_MIN_ARM_N \
                and hj["abstain_n"] >= BAR_MIN_ARM_N \
                and hj.get("take_mean_r_exact",
                           hj["take_mean_r"]) is not None \
                and hj.get("abstain_mean_r_exact",
                           hj["abstain_mean_r"]) is not None \
                and hj.get("take_mean_r_exact",
                           hj["take_mean_r"]) > hj.get(
                               "abstain_mean_r_exact",
                               hj["abstain_mean_r"])
        if _bars["left_on_table"] == "met":
            assert cells["take_refused_weighed"]["n"] \
                >= BAR_MIN_ARM_N \
                and cells["take_refused_weighed"].get(
                    "mean_r_exact",
                    cells["take_refused_weighed"]["mean_r"]) \
                is not None \
                and cells["take_refused_weighed"].get(
                    "mean_r_exact",
                    cells["take_refused_weighed"][
                        "mean_r"]) > 0
        if _bars["protection"] == "met":
            assert cells["abstain_executed"]["n"] \
                >= BAR_MIN_ARM_N \
                and ej["take_n"] >= BAR_MIN_ARM_N \
                and cells["abstain_executed"].get(
                    "mean_r_exact",
                    cells["abstain_executed"]["mean_r"]) \
                is not None and ej.get(
                    "take_mean_r_exact",
                    ej["take_mean_r"]) is not None \
                and cells["abstain_executed"].get(
                    "mean_r_exact",
                    cells["abstain_executed"]["mean_r"]) \
                < ej.get("take_mean_r_exact",
                         ej["take_mean_r"])
        # Counts must account for each other (judge6b: a
        # ready verdict whose take+abstain covered a third
        # of its with_outcome, cells floating free of the
        # judgment/gate totals, rendered as a pass).
        assert ej["take_n"] + ej["abstain_n"] <= _ev_n
        assert hj["take_n"] + hj["abstain_n"] \
            <= ho["with_outcome"]
        assert cells["take_refused_weighed"]["n"] \
            <= ej["take_n"]
        assert cells["take_refused_weighed"]["n"] \
            <= ev["gates"]["refused_weighed_n"]
        assert cells["abstain_executed"]["n"] \
            <= ej["abstain_n"]
        assert cells["abstain_executed"]["n"] \
            <= ev["gates"]["executed_n"]
        assert ev["gates"]["executed_n"] \
            + ev["gates"]["refused_weighed_n"] \
            + ev["hard_refusals"]["n"] <= _ev_n
        assert ev["hard_refusals"]["judgment_take_n"] \
            <= ev["hard_refusals"]["n"]
        _cal_all = ev.get("calibration")
        if isinstance(_cal_all, dict):
            assert sum(
                int(_fin(b.get("n")) or 0)
                for b in _cal_all.values()
                if isinstance(b, dict)) <= _ev_n
        if _bars["calibration"] == "met":
            _cal = ev.get("calibration")
            assert isinstance(_cal, dict)
            _gaps = [
                abs(float(b["mean_expected_r_exact"])
                    - float(b["mean_realized_r_exact"]))
                for b in _cal.values()
                if isinstance(b, dict)
                and (_fin(b.get("n")) or 0)
                >= BAR_CALIBRATION_MIN_N
                and _fin(b.get("mean_expected_r_exact"))
                is not None
                and _fin(b.get("mean_realized_r_exact"))
                is not None]
            assert _gaps and max(_gaps) <= BAR_CALIBRATION_GAP_R
    except (KeyError, TypeError, AssertionError):
        return ("# Judgment Core — S4 acceptance report\n\n"
                "There is not enough judged history yet to call "
                "this — insufficient data (the validation result "
                "was unreadable).")
    verdict_line = {
        "ready_for_owner_decision": (
            "The judgment core's decisions beat the gate stack's "
            "on the same candidates, in both the evaluation window "
            "and the untouched holdout. This is the evidence for "
            "the owner's go-live decision — nothing is promoted "
            "by this report (every route is already live)."),
        "not_ready": (
            "On the same candidates, the judgment core has not "
            "yet out-decided the gate stack by the stated bars. "
            "It stays measured, never gated — every route is "
            "already live. The bars below say exactly where "
            "it fell short."),
        "insufficient_data": (
            "There is not enough judged history yet to call this "
            "— the shadow journal needs more reconciled pairs "
            "before any verdict is honest."),
    }[result["verdict"]]
    lines = [
        "# Judgment Core — S4 acceptance report",
        "",
        verdict_line,
        "",
        f"Pairs judged: {result['pairs_total']} "
        f"(+{result['horizon_h']}h outcomes; "
        f"{result['malformed_lines']} torn journal lines "
        "skipped).",
        "",
        "## The comparison (evaluation window)",
        "",
        f"- Judgment said TAKE {ej['take_n']} times: those "
        f"candidates went {_r(ej['take_mean_r'])} on average. "
        f"It ABSTAINED {ej['abstain_n']} times: those went "
        f"{_r(ej['abstain_mean_r'])} — the gap between the two "
        "is whether its judgment discriminates at all.",
        f"- The gates EXECUTED {ev['gates']['executed_n']} "
        f"({_r(ev['gates']['executed_mean_r'])}) and refused on "
        f"weighed grounds {ev['gates']['refused_weighed_n']} "
        f"({_r(ev['gates']['refused_weighed_mean_r'])}).",
        f"- Judgment wanted {cells['take_refused_weighed']['n']} "
        "the gates weighed out: they went "
        f"{_r(cells['take_refused_weighed']['mean_r'])} — "
        "positive means the gates are leaving money on the "
        "table; negative means their refusals were right.",
        f"- The gates took {cells['abstain_executed']['n']} that "
        "judgment would have skipped: they went "
        f"{_r(cells['abstain_executed']['mean_r'])}.",
        f"- Hard-risk refusals (friction/solvency): "
        f"{ev['hard_refusals']['n']} — reported, never scored; "
        f"judgment said take on {ev['hard_refusals']['judgment_take_n']} "
        "of them, which changes nothing: that boundary is not "
        "judgment's to cross.",
        "",
        "## Holdout (locked, never tuned on)",
        "",
        f"- {ho['with_outcome']} pairs with outcomes. Judgment "
        f"TAKE {_r(hj['take_mean_r'])} (n={hj['take_n']}) vs "
        f"ABSTAIN {_r(hj['abstain_mean_r'])} "
        f"(n={hj['abstain_n']}).",
        "",
        "## Acceptance bars",
        "",
    ]
    for name, state in result["bars"].items():
        lines.append(f"- {name}: **{state}**")
    lines += ["", f"*{result['note']}*"]
    return "\n".join(lines)
