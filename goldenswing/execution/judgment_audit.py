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
    "_token_readings16", "_unwrap_slot_value", "_dict")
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
           "sealed", "stamped")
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


def _canon_key(value) -> str:
    """Slot/band identity: fullwidth and homoglyph
    respellings are the same key (judge9b: a fullwidth
    band split the bucket, a fullwidth "n" carried a
    second count beside the real one)."""
    if not isinstance(value, str):
        return ""
    text = str.__str__(value).strip()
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
