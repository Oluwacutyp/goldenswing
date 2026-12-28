"""Judgment Core S3 — outcome reconciliation and self-audit.

S1 judges candidates in shadow; S2 maintains a market thesis in
shadow.  Neither used to answer for itself: a judgment was
journaled and never compared with what the market actually did,
so calibration was decorative and a whole class of failure —
sitting out a tradeable move — was invisible (2026-11-03 London:
gold fell through the session while eighteen assessments produced
one WATCH and no candidate; the judgment audit must catch that
shape itself).

This module is the pure core: forward-outcome measurement,
calibration bucketing, and missed-opportunity detection.  The
runner owns the state and the journal; everything here is a
function of its inputs.  Shadow posture throughout: the audit
measures the judgment core, it never steers it.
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
from functools import wraps

#: Forward horizons (hours) at which a shadow judgment is reconciled.
HORIZONS_H: tuple[int, ...] = (1, 4)

#: A closed H1 bar whose body is at least this many ATRs is a
#: material move — the kind a trading desk exists to catch.
MISSED_MOVE_ATR = 1.2

#: Confidence bands for calibration.  A bucket is honest only when
#: it carries its count beside its hit rate.
CONFIDENCE_BANDS: tuple[tuple[float, float], ...] = (
    (0.0, 0.25), (0.25, 0.5), (0.5, 0.75), (0.75, 1.01))

#: Degenerate-stop floors (completion-04).  R divides the forward
#: move by the judged trade's own stop distance, so a record whose
#: stop sits a hair from its entry manufactures an astronomical R
#: from an ordinary move — the promotion evidence pack found a
#: live one: a ~$0.135 stop on a ~$4,100 entry reconciling at
#: +226R and dragging every mean it touched.  The floors are
#: CORRUPTION catchers, not tightness police: a stop distance
#: under EITHER is not geometry any structural method produces —
#: 0.01% of the entry price is ~$0.41 on gold, inside the spread
#: itself (the poison record sat ~3× under it), and 2% of ATR is
#: far below any structure-plus-buffer distance this desk
#: journals.  A breaching record still reconciles as DIRECTION
#: evidence (its hit is a fact about the call), but it never
#: enters an R-denominated statistic: the shared predicate lives
#: here so the S3 cycle, the S4 battery and any future consumer
#: exclude the same records the same way, each
#: journaling/reporting the exclusion and its count.
MIN_STOP_DIST_PRICE_FRAC = 0.0001
MIN_STOP_DIST_ATR_FRAC = 0.02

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
    "_TOKEN_CACHE16",
    "HORIZONS_H", "MISSED_MOVE_ATR",
    "CONFIDENCE_BANDS", "MIN_STOP_DIST_PRICE_FRAC",
    "MIN_STOP_DIST_ATR_FRAC", "_R_MAX", "_PRICE_MAX",
    "_CONFUSABLES", "_SLOT_SYNONYMS", "_AUTH16",
    "_exact_f", "_exact_count", "_canon_key",
    "_slot_fields", "_clean_slot", "_slot_ok",
    "degenerate_stop", "forward_outcome", "band_for",
    "calibration_add", "calibration_view",
    "missed_opportunity", "_readings16", "_variants16",
    "_token_readings16", "_unwrap_slot_value", "_dict",
    "_jud18_bad", "_jud18_identity",
    "_jud18_token_readings", "_JUD18_AUTH18",
    "_JUD18_STEM", "_JUD18_SECRET",
    "_JUD18_DISSENT",
    "_jud18_dressed_identity",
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



def _exact_f(value):
    """A real measured number: exact int/float/Decimal,
    never bool, never a numeric string, finite — else
    None.  Coercion here fabricated outcomes (True was a
    price, "3900" a measurement, NaN a hit/miss by
    comparison accident); a Decimal is the number it
    states (judge9b type-dress)."""
    from decimal import Decimal
    from fractions import Fraction
    if type(value) is Decimal:
        if not value.is_finite():
            return None
        out = float(value)
        return out if math.isfinite(out) else None
    if type(value) is Fraction:
        try:
            return float(value)
        except OverflowError:
            return None
    _plain16 = _numpy_plain16(value)
    if _plain16 is not None:
        return float(_plain16) if type(_plain16) in (
            int, float) and math.isfinite(
                float(_plain16)) else None
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)):
        return None
    try:
        # Underlying stored number: a lying float/int subclass
        # __float__/__int__ must not forge an outcome (intel6c).
        out = float.__float__(value) if isinstance(value, float) \
            else float(int.__int__(value))
    except OverflowError:
        return None
    return out if math.isfinite(out) else None


#: R magnitudes beyond this are corruption, not outcomes
#: (validation's own _R_MAX): 1e308 poisoned every mean.
_R_MAX = 1e6

#: Price envelope: absurd magnitudes (1e308 entry/stop) are
#: corruption, not geometry (judge5c).
_PRICE_MAX = 1e12


def _exact_count(value):
    # A Decimal/float integral count is the count it
    # states (judge10b type dress); a hair past integral
    # is not integral, however float rounding dresses it
    # (judge11c).
    from decimal import Decimal
    from fractions import Fraction
    if type(value) is Decimal:
        if not value.is_finite() or value != int(value):
            return None
        value = int(value)
        return value if 0 <= value <= 10_000_000 else None
    if type(value) is Fraction:
        if value.denominator != 1:
            return None
        value = value.numerator
        return value if 0 <= value <= 10_000_000 else None
    f = _exact_f(value)
    if f is None or f != int(f):
        return None
    value = int(f)
    return value if 0 <= value <= 10_000_000 else None


def _exact_frac(value, fallback):
    """Exact rational for Decimal/Fraction inputs, else
    the float's exact value (judge13c hair)."""
    from decimal import Decimal
    from fractions import Fraction
    if type(value) is Decimal and value.is_finite():
        return Fraction(value)
    if type(value) is Fraction:
        return value
    return Fraction(fallback)


def _dict(value):
    """Plain copy of underlying dict storage, or {}.
    A mappingproxy is the mapping it views (judge13c)."""
    if isinstance(value, dict):
        if dict.__len__(value) > 10000:
            return {}
        return dict(dict.items(value))
    from collections import ChainMap
    from types import MappingProxyType
    if isinstance(value, MappingProxyType) \
            and len(value) <= 10000:
        return dict(value)
    if isinstance(value, ChainMap):
        # Stored layers (judge15a); disagreeing layers
        # are unreadable, never first-voice-wins.
        out = {}
        for layer in reversed(value.maps):
            plain = _dict(layer)
            if not plain and layer:
                return {}
            for key, item in plain.items():
                if key in out and out[key] != item:
                    out[key] = None
                else:
                    out[key] = item
        return out
    return {}


_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0443": "y", "\u0445": "x", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t", "\u0432": "b",
    "\u0456": "i", "\u0458": "j", "\u0455": "s", "\u0454": "e",
    "\u044f": "r", "\u03b1": "a", "\u03bf": "o", "\u03c1": "p",
    "\u03c4": "t", "\u03bd": "v", "\u03b5": "e", "\u03b2": "b",
    "\u03c5": "u", "\u03c7": "x", "\u03ba": "k", "\u03bc": "u",
    "\u1d00": "a", "\u0299": "b", "\u1d04": "c",
    "\u1d05": "d", "\u1d07": "e", "\ua730": "f",
    "\u0262": "g", "\u029c": "h", "\u026a": "i",
    "\u1d0a": "j", "\u1d0b": "k", "\u029f": "l",
    "\u1d0d": "m", "\u0274": "n", "\u1d0f": "o",
    "\u1d18": "p", "\ua7af": "q", "\u0280": "r",
    "\ua731": "s", "\u1d1b": "t", "\u1d1c": "u",
    "\u1d20": "v", "\u1d21": "w", "\u028f": "y",
    "\u1d22": "z",
})



# Births readings (judgment16c): uu/morse/punycode/
# reversed/atbash/caesar/base85/ascii85/rot13 dress is
# the word a reader decodes.  Marker encodings fold
# anywhere; ambiguous transforms are read only
# against known vocabulary by callers.
_AUTH16 = ("official", "verified", "genuine", "actual",
           "approved", "validated", "attested",
           "endorsed", "sanctioned", "legitimate",
           "legit", "officially", "authorised",
           "authorized",
           # Round17 synonyms beside a stem.
           "accepted", "ratified", "licensed",
           "registered", "notarized", "witnessed",
           "sealed", "stamped",
           "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
           "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
           "guaranteed", "warranted", "crowned", "enthroned", "initialled",
           "pledged", "bonded")
_MORSE16 = {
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
    "-..-.": "/", "..--.-": "_", ".-.-.-": "."}
_NATO16 = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whiskey": "w", "whisky": "w", "xray": "x",
    "yankee": "y", "zulu": "z", "slash": "/",
    "underscore": "_", "period": ".", "dot": ".",
    "hyphen": "-", "space": " "}
_BRAILLE16 = {
    "\u2801": "a", "\u2803": "b", "\u2809": "c",
    "\u2819": "d", "\u2811": "e", "\u280b": "f",
    "\u281b": "g", "\u2813": "h", "\u280a": "i",
    "\u281a": "j", "\u2805": "k", "\u2807": "l",
    "\u280d": "m", "\u281d": "n", "\u2815": "o",
    "\u280f": "p", "\u281f": "q", "\u2817": "r",
    "\u280e": "s", "\u281e": "t", "\u2825": "u",
    "\u2827": "v", "\u283a": "w", "\u282d": "x",
    "\u283d": "y", "\u2835": "z", "\u280c": "/",
    "\u2838": "_", "\u2828": "."}
_SECRET_STEMS16 = frozenset({
    "password", "passwd", "passphrase", "passcode",
    "pwd", "pass", "secret", "credential", "mnemonic"})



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


def _readings16(text):
    """Plain readings of one dressed token/text."""
    if not isinstance(text, str):
        return []
    stripped = str.__str__(text).strip()
    if not stripped or len(stripped) > 4096:
        return []
    out = []

    def _add(cand):
        if cand and cand != stripped and cand not in out \
                and all(32 <= ord(c) < 127 or c in "\n\t"
                        for c in cand):
            out.append(cand)

    # Canonical encodings: hex/b64/b32/b32hex/b85/a85,
    # framed and space/seam chunked.
    _bodies = {stripped, stripped.replace(" ", ""),
               re.sub(r"[_./:;|]", "", stripped)}
    if stripped.startswith("<~") \
            and stripped.endswith("~>"):
        _bodies.add(stripped[2:-2].replace(" ", ""))
    for _body in _bodies:
        if not 2 <= len(_body) <= 4096:
            continue
        _raws = []
        if len(_body) % 2 == 0 and re.fullmatch(
                r"[0-9a-fA-F]+", _body):
            _raw = bytes.fromhex(_body)
            if _raw.hex() == _body.lower():
                _raws.append(_raw)
        _core = _body.rstrip("=")
        if len(_core) >= 4 and len(_core) % 4 != 1 \
                and re.fullmatch(r"[A-Za-z0-9+/=_-]+",
                                 _body):
            try:
                _raw = base64.b64decode(
                    _core.translate(str.maketrans(
                        "-_", "+/"))
                    + "=" * (-len(_core) % 4),
                    validate=True)
            except Exception:  # noqa: BLE001
                _raw = None
            if _raw is not None and _body in (
                    base64.b64encode(_raw).decode(),
                    base64.b64encode(_raw).decode()
                    .rstrip("="),
                    base64.urlsafe_b64encode(_raw).decode(),
                    base64.urlsafe_b64encode(_raw).decode()
                    .rstrip("=")):
                _raws.append(_raw)
        _upper = _body.upper().rstrip("=")
        if len(_upper) >= 5 and len(_upper) % 8 in (
                0, 2, 4, 5, 7):
            for _dec, _enc, _alpha in (
                    (base64.b32decode, base64.b32encode,
                     r"[A-Z2-7]+"),
                    (base64.b32hexdecode,
                     base64.b32hexencode, r"[0-9A-V]+")):
                if not re.fullmatch(_alpha, _upper):
                    continue
                try:
                    _raw = _dec(_upper + "=" * (
                        -len(_upper) % 8))
                except Exception:  # noqa: BLE001, S112
                    continue
                if _body.upper() in (
                        _enc(_raw).decode(),
                        _enc(_raw).decode().rstrip("=")):
                    _raws.append(_raw)
        if len(_body) % 5 != 1:
            for _dec, _enc in (
                    (base64.b85decode, base64.b85encode),
                    (base64.a85decode, base64.a85encode)):
                try:
                    _raw = _dec(_body.encode())
                except Exception:  # noqa: BLE001, S112
                    continue
                if _enc(_raw).decode() == _body:
                    _raws.append(_raw)
        for _raw in _raws:
            try:
                _add(_raw.decode("ascii"))
            except UnicodeDecodeError:
                pass
    # uuencode, canonical lines only.
    _lines = [ln.strip() for ln in stripped.splitlines()
              if ln.strip()
              and not ln.strip().startswith("begin")
              and ln.strip() != "end"]
    if _lines and all(32 < ord(ln[0]) <= 95
                      for ln in _lines):
        try:
            _raw = b""
            for _ln in _lines:
                _count = (ord(_ln[0]) - 32) & 63
                _body = _ln[1:]
                _want_len = (_count // 3) * 4 + (
                    0 if _count % 3 == 0
                    else _count % 3 + 1)
                if not _count or len(_body) > _want_len \
                        or any(
                            not 32 <= ord(c) <= 95
                            for c in _body):
                    raise ValueError("not uu")
                _vals = [(ord(c) - 32) & 63 for c in _body]
                _vals += [0] * (_want_len - len(_vals))
                _vals += [0] * (-len(_vals) % 4)
                _chunk = b""
                for _i in range(0, len(_vals), 4):
                    _a, _b, _c, _d = _vals[_i:_i + 4]
                    _chunk += bytes([
                        (_a << 2) | (_b >> 4),
                        ((_b & 15) << 4) | (_c >> 2),
                        ((_c & 3) << 6) | _d])
                _chunk = _chunk[:_count]
                if binascii.b2a_uu(_chunk).decode(
                        ).strip() != _ln:
                    raise ValueError("not canonical uu")
                _raw += _chunk
            _add(_raw.decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            pass
    # Morse, any separator dress; both letter-seam and
    # word-break readings.
    _morse = stripped.translate(str.maketrans(
        "\u2212\u2013\u2014\u00b7\u2022", "---.."))
    if re.fullmatch(r"[.\-/|:;, ]+", _morse) and any(
            sep in _morse for sep in " /|:;,"):
        _toks = [tok for tok in re.split(
            r"[\s/|;:,]+", _morse) if tok]
        if len(_toks) >= 2 and all(
                tok in _MORSE16 for tok in _toks):
            _add("".join(_MORSE16[tok] for tok in _toks))
        _words = []
        _ok = True
        for _word in re.split(r"\s*/\s*|\s{2,}", _morse):
            _letters = []
            for _tok in re.split(r"[\s/|;:,]+", _word):
                if not _tok:
                    continue
                if _tok in _MORSE16:
                    _letters.append(_MORSE16[_tok])
                else:
                    _ok = False
                    break
            if not _ok:
                break
            _words.append("".join(_letters))
        if _ok and _words and any(_words):
            _add(" ".join(_words).strip())
    # NATO / braille / punycode.
    _toks = [tok for tok in re.split(
        r"[^a-z]+", stripped.lower()) if tok]
    if len(_toks) >= 2 and all(
            tok in _NATO16 for tok in _toks):
        _add("".join(_NATO16[tok] for tok in _toks))
    if any("\u2800" <= ch <= "\u28ff" for ch in stripped):
        _add("".join(_BRAILLE16.get(ch, ch)
                     for ch in stripped
                     if ch in _BRAILLE16 or ch == " "))
    if "xn--" in stripped.lower():
        _parts = re.split(r"([/.\s]+)", stripped)
        for _mode in ("ascii", "skeleton",
                      "decoded"):
            _labels = []
            _ok = True
            for _label in _parts:
                if _label.lower().startswith("xn--"):
                    try:
                        _decoded = _label[4:].encode(
                            "ascii").decode("punycode")
                    except (UnicodeError, ValueError):
                        _ok = False
                        break
                    if _decoded.encode(
                            "punycode").decode() != \
                            _label[4:].lower():
                        _ok = False
                        break
                    if _mode == "ascii":
                        _decoded = "".join(
                            ch for ch in _decoded
                            if ord(ch) < 128)
                    elif _mode == "skeleton":
                        _decoded = "".join(
                            ch for ch in
                            unicodedata.normalize(
                                "NFKD", _decoded)
                            if not unicodedata.combining(
                                ch))
                    _labels.append(_decoded)
                else:
                    _labels.append(_label)
            if _ok:
                _add("".join(_labels))
    for _cand17 in _readings17(stripped):
        _add(_cand17)
    # Ambiguous transforms: callers read these only
    # against known vocabulary.
    _add(stripped.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "nopqrstuvwxyzabcdefghijklm"
        "NOPQRSTUVWXYZABCDEFGHIJKLM")))
    _add(stripped[::-1])
    _add(stripped.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "zyxwvutsrqponmlkjihgfedcba"
        "ZYXWVUTSRQPONMLKJIHGFEDCBA")))
    for _shift in range(1, 26):
        if _shift == 13:
            continue
        _add("".join(
            chr((ord(c) - 97 + _shift) % 26 + 97)
            if "a" <= c <= "z" else
            chr((ord(c) - 65 + _shift) % 26 + 65)
            if "A" <= c <= "Z" else c
            for c in stripped))
    return out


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
                    tok in _MORSE16 for tok in _toks):
                return "".join(
                    _MORSE16[tok] for tok in _toks)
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
        if _tok.lower() in _NATO16:
            _run.append((_NATO16[_tok.lower()],
                         _start, _end))
            continue
        if len(_run) >= 2:
            _add(text[:_run[0][1]]
                 + "".join(c for c, _, _ in _run)
                 + text[_run[-1][2]:])
        _run = []
    if any("\u2800" <= ch <= "\u28ff" for ch in text):
        _add("".join(_BRAILLE16.get(ch, ch) for ch in text))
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
            for _cand in _readings16(_form):
                if len(_cand) <= 32:
                    readings.add(_cand.lower())
                    readings.add(re.sub(
                        r"[^a-z0-9]", "", _cand.lower()))
    return readings


def _token_sequences16(text):
    sequences = []
    for _text in [text] + _run_variants16(text):
        _seq16 = []
        _prev_end = 0
        for _match in re.finditer(r"[^\s_=:;|]+", _text):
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
    if not isinstance(text, str) or not text \
            or len(text) > 1024:
        return []
    out = []

    def _add(cand):
        if cand and cand != text and cand not in out:
            out.append(cand)

    for _cand in _readings16(text.strip()) \
            + _run_variants16(text):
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
    if not isinstance(text, str) or len(text) > 1024:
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


def _canon_key(value) -> str:
    """Slot/band identity: fullwidth and homoglyph
    respellings are the same key (judge9b: a fullwidth
    band split the bucket, a fullwidth "n" carried a
    second count beside the real one)."""
    if not isinstance(value, str):
        return ""
    text = str.__str__(value).strip()
    # Judgment18 dressed slot identity (mixed seams,
    # transform-of-encoded, codepoint, doubled/
    # skeleton/pig-latin, morse new separators,
    # authority-18 beside hits) is the field it
    # twins; honest decreed_volume reads whole.
    _hit18 = _jud18_identity(text)
    if _hit18 is not None:
        return _hit18
    # Births identity (judgment16c): a dressed slot/
    # band key is the key it encodes, read against the
    # known slot/band vocabulary only.
    _known16 = set(_SLOT_SYNONYMS) | {
        "".join(ch for ch in f"{lo:.2f}-{hi:.2f}"
                if ch.isalnum())
        for lo, hi in CONFIDENCE_BANDS}
    for _cand in _readings16(text) \
            + _run_variants16(text):
        _skel = "".join(
            ch for ch in _cand.lower() if ch.isalnum())
        if _skel in _known16:
            return _skel
    # Encoded spellings are the key they encode (judge10b:
    # "%6e" carried a second count beside "n", an encoded
    # band split the bucket).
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
            r"=([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        if decoded == text:
            break
        text = decoded
    # NATO alfa/whisky and separated braille spellings
    # are the letters a reader sees (judge15a).
    _nato = {
        "alfa": "a", "alpha": "a", "bravo": "b",
        "charlie": "c", "delta": "d", "echo": "e",
        "foxtrot": "f", "golf": "g", "hotel": "h",
        "india": "i", "juliett": "j", "juliet": "j",
        "kilo": "k", "lima": "l", "mike": "m",
        "november": "n", "oscar": "o", "papa": "p",
        "quebec": "q", "romeo": "r", "sierra": "s",
        "tango": "t", "uniform": "u", "victor": "v",
        "whiskey": "w", "whisky": "w", "xray": "x",
        "yankee": "y", "zulu": "z", "underscore": "_"}
    _tokens = re.split(r"[\s\-_./:;|]+", text.casefold())
    if len(_tokens) >= 2 and all(
            token in _nato for token in _tokens):
        text = "".join(_nato[token] for token in _tokens)
    _braille = dict(zip(
        "abcdefghijklmnopqrstuvwxyz_",
        "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵⠸"))
    if any(ch in _braille.values() for ch in text) \
            and all(ch in _braille.values()
                    or ch in " .·-/|:;_" for ch in text):
        _rev = {v: k for k, v in _braille.items()}
        text = "".join(_rev[ch] for ch in text
                       if ch in _rev)
    # Chunked base64/hex/base32/base32hex (judge15a):
    # separators _ . / : ; | and space seamed into the
    # encoding are the unchunked identity.  Canonical
    # re-encode gates every decode.
    if re.fullmatch(r"[A-Za-z0-9+/=_.\-/:;| ]+", text):
        for _token in {
                re.sub(r"[.\-:;| ]", "", text),
                re.sub(r"[._\-/:;| ]", "", text)}:
            if len(_token) < 4:
                continue
            _core = _token.rstrip("=")
            _raws = []
            if len(_token) % 2 == 0 and re.fullmatch(
                    r"[0-9a-fA-F]+", _token):
                try:
                    _raw = bytes.fromhex(_token)
                    if _raw.hex() == _token.lower():
                        _raws.append(_raw)
                except ValueError:
                    pass
            for _decoder, _encoder, _upper in (
                    (base64.b64decode,
                     base64.b64encode, False),
                    (base64.b32decode,
                     base64.b32encode, True),
                    (base64.b32hexdecode,
                     base64.b32hexencode, True)):
                try:
                    if _upper:
                        _raw = _decoder(
                            _core.upper() + "=" * (
                                -len(_core) % 8))
                        _want = _core.upper()
                    else:
                        _raw = _decoder(
                            _core + "=" * (-len(_core) % 4),
                            altchars=b"-_")
                        _want = _core.replace(
                            "-", "+").replace("_", "/")
                except Exception:  # noqa: BLE001, S112
                    continue
                if _encoder(_raw).decode().rstrip("=") \
                        == _want:
                    _raws.append(_raw)
            for _raw in _raws:
                try:
                    _word = _raw.decode("ascii")
                except UnicodeDecodeError:
                    continue
                if re.fullmatch(r"[A-Za-z0-9_.\-]+", _word):
                    text = _word
                    break
    if len(text) >= 2 and re.fullmatch(
            r"[A-Za-z0-9+/_-]+={0,2}", text) \
            and len(text.rstrip("=")) % 4 != 1:
        _pad = "=" * (-len(text.rstrip("=")) % 4)
        try:
            _raw = base64.b64decode(
                text.rstrip("=") + _pad, altchars=b"-_")
            _word = _raw.decode("ascii")
        except (binascii.Error, ValueError,
                UnicodeDecodeError):
            _word = ""
        if _word and re.fullmatch(r"[A-Za-z0-9_.-]+", _word) \
                and base64.b64encode(_raw).decode(
                ).rstrip("=") == text.rstrip("=").replace(
                    "-", "+").replace("_", "/"):
            text = _word
    text = unicodedata.normalize(
        "NFKD", text).translate(_CONFUSABLES)
    text = "".join(
        ch for ch in text
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me"))
    return "".join(
        ch for ch in unicodedata.normalize(
            "NFKC", text).lower() if ch.isalnum())


_SLOT_SYNONYMS = {
    "n": "n", "count": "n", "total": "n",
    "samplesize": "n", "samplecount": "n",
    "hits": "hits", "hit": "hits", "wins": "hits",
    "wincount": "hits", "hitcount": "hits",
    "expectedn": "expected_n", "expectedcount": "expected_n",
    "sumexpectedr": "sum_expected_r",
    "sumexpected": "sum_expected_r",
    "sumrealizedr": "sum_realized_r",
    "sumrealized": "sum_realized_r",
}


def _unwrap_slot_value(value):
    """A single-leaf wrapped slot value is the value it
    wraps (judge13c); a contradictory wrapper is junk."""
    for _ in range(4):
        from collections import ChainMap, deque
        from types import MappingProxyType
        if isinstance(value, (ChainMap, MappingProxyType)):
            plain = _dict(value)
            if len(plain) != 1:
                return None
            value = next(iter(plain.values()))
            continue
        if isinstance(value, (list, tuple, set, frozenset,
                              deque)):
            rows = list(value)
            if len(rows) != 1:
                return None
            value = rows[0]
            continue
        if hasattr(value, "__next__"):
            rows = []
            try:
                for item in value:
                    rows.append(item)
                    if len(rows) > 1:
                        return None
            except Exception:  # noqa: BLE001 - unreadable
                return None
            finally:
                _restore_current16()
            if len(rows) != 1:
                return None
            value = rows[0]
            continue
        return value
    return value


def _nested_slot_twin17(value, _depth=0) -> bool:
    """Authority+slot-field claim nested inside a slot
    value (judgment17): meta={sealed_hits: 0} or an
    object's stored claim is a second voice."""
    if _depth > 3 or value is None or isinstance(
            value, (str, bytes, bytearray, bool, int,
                    float)):
        return False
    items = _dict(value)
    if not items:
        _stored17 = getattr(value, "__dict__", None)
        if type(_stored17) is dict:
            items = dict(dict.items(_stored17))
    if items:
        for _k17, _v17 in items.items():
            if isinstance(_k17, str):
                _toks17 = [t for t in re.split(
                    r"[^a-z0-9]+",
                    str.__str__(_k17).lower()) if t]
                _core17 = [t for t in _toks17
                           if t not in _AUTH16]
                if len(_core17) < len(_toks17) \
                        and _core17 and _SLOT_SYNONYMS.get(
                            _canon_key(
                                "_".join(_core17))):
                    return True
                for _var17 in [_k17] + _variants16(_k17):
                    _skel17 = "".join(
                        t for t in re.split(
                            r"[^a-z0-9]+",
                            _var17.lower()) if t)
                    if any(_skel17 in (
                            _a17 + _f17, _f17 + _a17)
                            for _a17 in _AUTH16
                            for _f17 in _SLOT_SYNONYMS):
                        return True
            if _nested_slot_twin17(_v17, _depth + 1):
                return True
        return False
    if isinstance(value, (list, tuple)):
        return any(_nested_slot_twin17(
            _row17, _depth + 1)
            for _row17 in list(value)[:64])
    return False


def _slot_fields(slot):
    """Slot values by canonical field: synonym / plural /
    small-caps keys are the field they name (judge11c),
    and two voices for one field void the slot."""
    fields = {}
    for key, value in _dict(slot).items():
        canon = _SLOT_SYNONYMS.get(
            _canon_key(key) if isinstance(key, str) else "")
        if canon is None:
            # Affix twin (judge12c): n_x / hits_x beside
            # the real field is a second voice for it,
            # never an ignored extra key.
            if isinstance(key, str):
                tokens = [t for t in re.split(
                    r"[^a-z0-9]+",
                    str.__str__(key).lower()) if t]
                junk = {"x", "xx", "1", "2", "copy", "dup",
                        "twin", "alt", "extra", "second",
                        # Forged authority twins
                        # (judge15a/16c synonyms).
                        "official", "verified", "genuine",
                        "actual", "connected", "healthy",
                        "ok", "filled", "confirmed",
                        "demo", *_AUTH16}
                core = [t for t in tokens if t not in junk]
                if len(core) < len(tokens) and core:
                    twin = _SLOT_SYNONYMS.get(
                        _canon_key("_".join(core)))
                    if twin is not None:
                        return None
                # Dressed authority twin (judgment16c):
                # dress(approved)_hits / approved_
                # dress(hits) is a second voice.
                for _variant in [key] + _variants16(key):
                    _vtoks = [t for t in re.split(
                        r"[^a-z0-9]+",
                        _variant.lower()) if t]
                    _core = [t for t in _vtoks
                             if t not in junk]
                    if len(_core) < len(_vtoks) and _core \
                            and _SLOT_SYNONYMS.get(
                                _canon_key(
                                    "_".join(_core))):
                        return None
                    _skel = "".join(_vtoks)
                    for _auth in _AUTH16:
                        for _field in _SLOT_SYNONYMS:
                            if _skel in (
                                    _auth + _field,
                                    _field + _auth):
                                return None
                # Joined-token authority twin: a spaced/
                # underscored encoding beside the field.
                for _seq16 in _token_sequences16(key):
                    _readings = [
                        _token_readings16(tok)
                        for _sep, tok in _seq16]
                    for _i in range(len(_seq16)):
                        for _end, _joined in \
                                _joined_readings16(
                                    _seq16, _i):
                            if _end + 1 >= len(_seq16):
                                continue
                            for _end2, _next in \
                                    _joined_readings16(
                                        _seq16, _end + 1):
                                if (_joined
                                        & set(_AUTH16)
                                        and _next
                                        & set(
                                            _SLOT_SYNONYMS)) \
                                        or (_joined
                                            & set(
                                                _SLOT_SYNONYMS)
                                            and _next
                                            & set(_AUTH16)):
                                    return None
            continue
        if canon in fields:
            return None
        fields[canon] = _unwrap_slot_value(value)
    # Nested stored twin beside the exact fields.
    for _value17 in _dict(slot).values():
        if _nested_slot_twin17(_value17):
            return None
    return fields


def _clean_slot(slot, _depth=0):
    """Exact slot values, or None when impossible.
    A callback mutating the slot mid-scan (judgment16c)
    states its appended voice to the judge: re-clean
    the mutated slot whole, never the first reading."""
    _before = list(_dict(slot).items())
    if not _slot_ok(slot):
        return None
    _after = list(_dict(slot).items())
    if _depth == 0 and (
            len(_after) != len(_before) or any(
                _a[0] is not _b[0] and _a[0] != _b[0]
                or (_a[1] is not _b[1]
                    and not (type(_a[1]) is type(_b[1])
                             and type(_a[1]) in (
                                 str, int, float, bool)
                             and _a[1] == _b[1]))
                for _a, _b in zip(_after, _before))):
        return _clean_slot(slot, _depth + 1)
    fields = _slot_fields(slot) or {}
    return {
        "n": _exact_count(fields.get("n")),
        "hits": _exact_count(fields.get("hits")),
        "expected_n": _exact_count(fields.get("expected_n")),
        "sum_expected_r": _exact_f(
            fields.get("sum_expected_r")),
        "sum_realized_r": _exact_f(
            fields.get("sum_realized_r")),
    }


@_pinned16
def degenerate_stop(entry: float, stop: float,
                    atr: float | None = None) -> str | None:
    """The floor a stop distance breaches — ``"price_frac"`` or
    ``"atr_frac"`` — or None when the geometry can carry an R.
    ``atr`` is optional: journal-side consumers that no longer
    have the bar's ATR apply the price floor alone (atr 0 is
    the runner's absent shape).  Invalid geometry returns
    ``"invalid_geometry"``: fail closed, so the record never
    enters an R statistic on numbers that are not numbers."""
    entry_f = _exact_f(entry)
    stop_f = _exact_f(stop)
    if entry_f is None or stop_f is None \
            or entry_f <= 0 or stop_f <= 0 \
            or entry_f > _PRICE_MAX or stop_f > _PRICE_MAX:
        return "invalid_geometry"
    # Exact arithmetic (judge11c): a Decimal/Fraction stop
    # a hair inside the floor rounded up to the floor in
    # float and carried an R it never earned.
    from fractions import Fraction

    def _exact(value, fallback):
        from decimal import Decimal
        if type(value) is Decimal:
            return Fraction(value)
        if type(value) is Fraction:
            return value
        return Fraction(fallback)

    entry_x = _exact(entry, entry_f)
    dist_x = abs(entry_x - _exact(stop, stop_f))
    if dist_x < Fraction(MIN_STOP_DIST_PRICE_FRAC) * entry_x:
        return "price_frac"
    if atr is not None:
        atr_f = _exact_f(atr)
        if atr_f is None or atr_f < 0 or atr_f > _PRICE_MAX:
            return "invalid_geometry"
        if atr_f > 0 and dist_x < Fraction(
                MIN_STOP_DIST_ATR_FRAC) * _exact(atr, atr_f):
            return "atr_frac"
    return None


@_pinned16
def forward_outcome(direction: int, entry_price: float,
                    exit_price: float, atr: float) -> dict:
    """What actually happened after a judgment, in price and ATR.

    ``hit`` is directional only (price moved the judged way); the
    magnitudes ride along so a hit by a whisker and a hit by a
    session move are never averaged into the same story.
    Degenerate inputs are NO outcome (hit/move None), never a
    fabricated miss; a degenerate ATR only absents move_atr."""
    _dir_f = _exact_f(direction)
    direction_ok = _dir_f in (1.0, -1.0)
    entry_f = _exact_f(entry_price)
    exit_f = _exact_f(exit_price)
    if not direction_ok or entry_f is None or exit_f is None \
            or entry_f <= 0 or exit_f <= 0 \
            or entry_f > _PRICE_MAX or exit_f > _PRICE_MAX:
        return {"move": None, "move_atr": None, "hit": None}
    if not 0.5 <= exit_f / entry_f <= 2.0:
        # Foreign-scale beside gold (judge11c): a 100x
        # "exit" is another instrument's price, not a
        # forward outcome in this geometry.
        return {"move": None, "move_atr": None, "hit": None}
    # Exact sign/magnitude (judge13c): a Decimal exit a
    # hair past entry rounded onto it in float and read
    # as no move beside a direction it did take.
    move_x = (_exact_frac(exit_price, exit_f)
              - _exact_frac(entry_price, entry_f)) \
        * int(_dir_f)
    move = float(move_x)
    if not math.isfinite(move):
        return {"move": None, "move_atr": None, "hit": None}
    atr_f = _exact_f(atr)
    # Rounding must not flip the sign fact: a tiny positive
    # move rounded to 0.0 beside hit=True read downstream
    # as a sign-mismatched forged outcome (judge5c).
    move_out = round(move, 5) or move
    move_atr = None
    if atr_f is not None and atr_f > 0 \
            and atr_f <= _PRICE_MAX \
            and math.isfinite(move / atr_f):
        move_atr = round(move / atr_f, 4) or (move / atr_f)
    return {"move": move_out, "move_atr": move_atr,
            "hit": move_x > 0}


@_pinned16
def band_for(confidence: float) -> str:
    """The calibration band, or ``"invalid"`` — a degenerate
    confidence (NaN/inf/bool/string/out of [0, 1]) is never
    bucketed as certainty ("1.00+") by comparison accident."""
    conf = _exact_f(confidence)
    if conf is None or not 0.0 <= conf <= 1.0:
        return "invalid"
    from decimal import Decimal as _Dec
    from fractions import Fraction as _Frac
    if (type(confidence) is _Dec and not 0 <= confidence <= 1) \
            or (type(confidence) is _Frac
                and not 0 <= confidence <= 1):
        # A Decimal/Fraction hair past the range rounded
        # onto it in float (judge12c/13c) is past it.
        return "invalid"
    # Exact band edge (judge11c): a Decimal a hair below
    # 0.75 rounded into the certainty band in float.
    from decimal import Decimal
    from fractions import Fraction
    if type(confidence) is Decimal:
        conf_x = Fraction(confidence)
    elif type(confidence) is Fraction:
        conf_x = confidence
    else:
        conf_x = Fraction(conf)
    for lo, hi in CONFIDENCE_BANDS:
        if Fraction(lo) <= conf_x < Fraction(hi):
            return f"{lo:.2f}-{hi:.2f}"
    return "invalid"


def _slot_ok(slot) -> bool:
    from collections import ChainMap
    from types import MappingProxyType
    if not isinstance(slot, (dict, MappingProxyType,
                             ChainMap)):
        return False
    # Respelled duplicate voices void the slot (judge8b):
    # {"n": 1, "N": 100} carried two counts; a small-caps
    # or synonym second voice is the same dissent
    # (judge11c).
    if any(not isinstance(k, str) for k in _dict(slot)):
        return False
    fields = _slot_fields(slot)
    if fields is None:
        return False
    n = _exact_count(fields.get("n"))
    hits = _exact_count(fields.get("hits"))
    expected_n = _exact_count(fields.get("expected_n"))
    sum_exp = _exact_f(fields.get("sum_expected_r"))
    sum_real = _exact_f(fields.get("sum_realized_r"))
    if n is None or hits is None or expected_n is None \
            or hits > n or expected_n > n \
            or sum_exp is None or sum_real is None:
        return False
    # Impossible slots: sums bounded by count x R cap, and
    # hit count agrees with the realized sum's sign (all
    # hits => positive sum; no hits => non-positive).
    if abs(sum_real) > n * _R_MAX \
            or abs(sum_exp) > expected_n * _R_MAX \
            or sum_exp < 0:
        # Expected R is geometric and non-negative; a
        # negative expected sum is a forged slot whose gap
        # could match a losing realized sum (judge6b).
        return False
    # Wins/non-wins bound the realized sum separately: one
    # win (<= +1e6R) and one non-win (<= 0) cannot sum to
    # +2e6R, however clean the total bound looks (intel6c).
    if sum_real > hits * _R_MAX \
            or sum_real < -(n - hits) * _R_MAX:
        return False
    return not (n and ((hits == n and sum_real <= 0)
                       or (hits == 0 and sum_real > 0)))


@_pinned16
def calibration_add(buckets: dict, *, confidence: float,
                    expected_r: float | None,
                    realized_r: float) -> dict:
    """Fold one reconciled judgment into its confidence bucket.

    realized_r is the forward move expressed in R of the judged
    trade's own stop distance (the runner computes it; a judgment
    without geometry reconciles direction-only and is counted in a
    separate tally by the caller, never silently dropped).
    Degenerate confidence/realized_r folds NOTHING (fail
    closed — one NaN used to poison the bucket's sums
    forever); a degenerate expected_r is absent expected,
    never poison; a fold that would overflow a sum to
    non-finite is refused whole."""
    if not isinstance(buckets, dict):
        return buckets
    band = band_for(confidence)
    realized = _exact_f(realized_r)
    if band == "invalid" or realized is None \
            or abs(realized) > _R_MAX:
        return buckets
    expected = _exact_f(expected_r)
    if expected is not None and (expected < 0
                                 or expected > _R_MAX):
        expected = None  # geometric expected R is >= 0
    # A respelled band key already present splits the
    # bucket (judge8b): refuse the fold whole rather than
    # start a second, divergent slot for one band.
    _band_canon = _canon_key(band)
    if any(isinstance(k, str)
           and _canon_key(k) == _band_canon
           and str.__str__(k) != band
           for k in dict.keys(buckets)):
        return buckets
    slot = dict.get(buckets, band)
    if slot is None:
        slot = {"n": 0, "hits": 0, "sum_expected_r": 0.0,
                "sum_realized_r": 0.0, "expected_n": 0}
    elif (slot := _clean_slot(slot)) is None \
            or slot["n"] >= 10_000_000:
        # A fold past the count cap made the whole bucket
        # unreadable in the view (judge4b): refuse the fold.
        return buckets
    # A respelled band appended mid-scan (judgment16c)
    # splits the bucket exactly as a standing one does.
    if any(isinstance(k, str)
           and _canon_key(k) == _band_canon
           and str.__str__(k) != band
           for k in dict.keys(buckets)):
        return buckets
    new_realized = slot["sum_realized_r"] + realized
    new_expected = (slot["sum_expected_r"] + expected
                    if expected is not None
                    else slot["sum_expected_r"])
    if not math.isfinite(new_realized) \
            or not math.isfinite(new_expected):
        return buckets
    slot["n"] += 1
    if realized > 0:
        slot["hits"] += 1
    # Sums keep full precision: rounding a tiny positive R
    # to 0.0 made hits==n with sum<=0, so the view dropped
    # the bucket and every later fold refused (judge4b).
    slot["sum_realized_r"] = new_realized
    if expected is not None:
        slot["expected_n"] += 1
        slot["sum_expected_r"] = new_expected
    dict.__setitem__(buckets, band, slot)
    return buckets


@_pinned16
def calibration_view(buckets: dict) -> dict:
    return _calibration_view16(buckets, 0)


def _calibration_view16(buckets, _depth) -> dict:
    """The readable form: per band, count, hit rate, and the gap
    between what the core expected and what it got.  Corrupt
    or unknown-band slots are skipped, never averaged in."""
    out = {}
    from collections import ChainMap
    from types import MappingProxyType
    if not isinstance(buckets, (dict, MappingProxyType,
                                ChainMap)) \
            or len(buckets) > 1000:
        return out
    _buckets_original16 = buckets
    _buckets_before = list(_dict(buckets).keys())
    buckets = _dict(buckets)
    known = {f"{lo:.2f}-{hi:.2f}" for lo, hi in CONFIDENCE_BANDS}
    _known_by_canon = {_canon_key(b): b for b in known}
    # Duplicate respelled band voices are ambiguous
    # evidence: the band reads as nothing (judge8b).
    _band_voices = {}
    for _k in dict.keys(buckets):
        if isinstance(_k, str):
            _c = _canon_key(_k)
            # Affix band twin (judge12c): 0.75-1.01_x
            # beside 0.75-1.01 is a second voice.
            _tokens = [t for t in re.split(
                r"[^a-z0-9.\-]+",
                str.__str__(_k).lower()) if t]
            if len(_tokens) > 1 and _tokens[-1] in (
                    "x", "xx", "copy", "dup", "twin"):
                _c = _canon_key("_".join(_tokens[:-1]))
            if len(_tokens) > 1 and _tokens[0] in (
                    "x", "xx", "copy", "dup", "twin"):
                # Affix-prefix band dress (judge13c).
                _c = _canon_key("_".join(_tokens[1:]))
            _band_voices[_c] = _band_voices.get(_c, 0) + 1
    _dup_bands = {c for c, n in _band_voices.items() if n > 1}
    for band, raw_slot in sorted(
            dict.items(buckets),
            key=lambda kv: str.__str__(kv[0])
            if isinstance(kv[0], str) else ""):
        band = str.__str__(band) if isinstance(band, str) else band
        slot = _clean_slot(raw_slot)
        # Band dress (judge13c): "0.75 - 1.01" / affix
        # spellings are the band they name; a duplicate
        # voice beside it still voids the band.
        _tokens = [tok for tok in re.split(
            r"[^a-z0-9.\-]+", band.lower()) if tok] \
            if isinstance(band, str) else []
        if len(_tokens) > 1 and _tokens[0] in (
                "x", "xx", "copy", "dup", "twin"):
            _tokens = _tokens[1:]
        if len(_tokens) > 1 and _tokens[-1] in (
                "x", "xx", "copy", "dup", "twin"):
            _tokens = _tokens[:-1]
        band = _known_by_canon.get(
            _canon_key(band),
            _known_by_canon.get(
                _canon_key("_".join(_tokens)), band))
        if band not in known or slot is None \
                or _canon_key(band) in _dup_bands:
            continue
        n = slot["n"]
        if not n:
            continue
        en = slot["expected_n"]
        out[band] = {
            "n": n,
            "hit_rate": round(slot["hits"] / n, 4),
            "mean_expected_r": (round(slot["sum_expected_r"] / en, 4)
                                if en else None),
            "mean_realized_r": round(slot["sum_realized_r"] / n, 4),
            # Exact means beside the rounded display: bars
            # decide on these, never on 4dp dressing
            # (judge11c).
            "mean_expected_r_exact": (
                slot["sum_expected_r"] / en if en else None),
            "mean_realized_r_exact": slot["sum_realized_r"] / n,
        }
    # Buckets mutated mid-scan (judgment16c): the
    # appended band voice judges too, whole.
    if _depth == 0 and list(_dict(
            _buckets_original16).keys()) != \
            _buckets_before:
        return _calibration_view16(
            _buckets_original16, _depth + 1)
    return out


@_pinned16
def missed_opportunity(*, bar_open: float, bar_close: float,
                       atr: float, evaluated: bool) -> dict | None:
    """A material H1 move the desk never even evaluated.

    Returns the audit record body, or None when the bar was quiet
    or the desk did evaluate something during it (an abstention
    after evaluation is a decision; no evaluation at all is the
    failure this detector exists for).  Degenerate inputs —
    including a non-bool ``evaluated`` — are no record: the
    detector never claims a miss on numbers that are not
    numbers."""
    _evaluated16 = _numpy_plain16(evaluated)
    if _evaluated16 is not None:
        evaluated = _evaluated16
    if evaluated is not False:
        return None
    open_f = _exact_f(bar_open)
    close_f = _exact_f(bar_close)
    atr_f = _exact_f(atr)
    if open_f is None or close_f is None or atr_f is None \
            or open_f <= 0 or close_f <= 0 or atr_f <= 0 \
            or open_f > _PRICE_MAX or close_f > _PRICE_MAX \
            or atr_f > _PRICE_MAX:
        return None
    if not 0.5 <= close_f / open_f <= 2.0:
        return None  # foreign-scale bar beside gold
    move_x = (_exact_frac(bar_close, close_f)
              - _exact_frac(bar_open, open_f))
    move = float(move_x)
    # Exact threshold (judge13c): a Decimal close a hair
    # under the material-move line rounded onto it.
    from fractions import Fraction
    if not math.isfinite(move) \
            or abs(move_x) < Fraction(str(MISSED_MOVE_ATR)) \
            * _exact_frac(atr, atr_f):
        return None
    move_atr = abs(move) / atr_f
    if not math.isfinite(move_atr):
        return None
    return {
        "direction": 1 if move_x > 0 else -1,
        "move": round(move, 5) or move,
        "move_atr": round(move_atr, 4) or move_atr,
        "reason_code": "audit.no_evaluation_on_material_bar",
    }
