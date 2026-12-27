"""The judgment's Go rung (owner order 2026-12-04 — stop
forcing Python; the judgment core first).

The verdict is CODE, always (execution/judgment.py) — the Go
rung is the SAME code in Go, not a new judgment: one evaluation
per process, JSON in on stdin, the verdict JSON out on stdout
(goldenswing/execution/judgment_go/gsjudgment). The Python rung
stays as the fallback AND the reference: when the Go binary is
unavailable, or a Go call fails for any reason, the Python
rung decides — a failed rung never decides a trade by failing,
and the runner's authority seam fails closed above this.

Wiring: the engine calls :func:`evaluate_judgment_rung` from
``_judgment_evaluate``. Strict mode (``GS_JUDGMENT_STRICT=1``,
prove-only) runs BOTH rungs per call and raises on any verdict
difference, so the fallback can never silently mask a port
difference while the port is being proven.

Binary resolution: ``GS_JUDGMENT_GO_BIN`` wins; else
``goldenswing/execution/judgment_go/gsjudgment`` beside this
file (``.exe`` on Windows). The binary is a build artifact —
built by ``go build`` from the Go source in the same directory,
never hand-edited, never committed as a blob.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import html
import json
import math
import os
import re
import subprocess
import sys
import unicodedata
from functools import wraps

from .judgment import (
    _KNOWN_READ_NAMES,
    CHART_BARS,
    CONFIDENCE_UNCALIBRATED_CAP,
    EXPECTED_R_CAP,
    evaluate_judgment,
)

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
    "_GO_TIMEOUT_S", "_GO_AVAILABLE",
    "CONFIDENCE_UNCALIBRATED_CAP", "EXPECTED_R_CAP",
    "CHART_BARS", "_KNOWN_READ_NAMES", "_AUTH16",
    "_exact_str", "_dict", "_seq", "_fin",
    "go_bin_path", "go_available", "_plain_snapshot",
    "_jsonable", "_frame_bars", "_num_or_none",
    "_select_entry_frame", "_reader_plain",
    "evaluate_judgment_go", "_validate_go_verdict",
    "_scan_journalable", "_verdicts_equal",
    "evaluate_judgment_rung", "_readings16",
    "_variants16", "_token_readings16",
    "_secret_hit16", "_authority_hit16",
    "evaluate_judgment", "JudgmentGoError")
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



_AUTH_SUF16 = ("connected", "healthy", "ok", "filled",
               "confirmed", "demo", "win", "valid",
               "winner", "verdict")
_SECRET16 = re.compile(
    r"(?i)\b(token|secret|password|passwd|pwd|credential|"
    r"passphrase|pass[_\- ]?phrase|passcode|"
    r"pass[_\- ]?code|pass[_\- ]?word|auth[_\- ]?code|"
    r"seed[_\- ]?phrase|seed|cookie|session[_\- ]?id|"
    r"mnemonic|api[_\- ]?key|authorization|bearer|"
    r"private[_\- ]?key|access[_\- ]?key|"
    r"secret[_\- ]?key|session[_\- ]?cookie)"
    r"\s*(?:[:=\-]|\bis\b)?\s*\S+"
    r"|\b(?:pin|otp|auth|key|code|cookie|seed)\s+(?:is|was)\s+\S+"
    r"|\b(?:pin|otp)\s*[:=]\s*\S+"
    r"|\b(?:sk|pk)[-_][A-Za-z0-9_-]{6,}"
    r"|\bgh[pousr]_[A-Za-z0-9]{10,}"
    r"|\b(?:AKIA|ASIA|ABIA|ACCA)[0-9A-Z]{12,}"
    r"|\bxox[baprs]-[A-Za-z0-9-]{6,}"
    r"|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\."
    r"[A-Za-z0-9_-]{4,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----")


def _secret_hit16(text):
    """Secret-shaped verdict text (judge8b/16c):
    plain, encoded, transformed, NATO/morse and
    dressed-stem clauses are the secret they spell;
    honest session/pin-bar/token-count names stand."""
    if re.fullmatch(
            r"(?i)(?:session(?:[_\-][a-z0-9]+)+|"
            r"pin[_\-]bar(?:[_\-][a-z0-9]+)*|"
            r"token[_\-]count|fencing[_\-]token|"
            r"sweep[_\-]index|planned[_\-]targets|"
            r"margin(?:[_\-][a-z0-9]+)+|"
            r"currency(?:[_\-][a-z0-9]+)+|"
            r"stop[_\-]loss(?:[_\-][a-z0-9]+)*)"
            r"(?:[ :=]+(?:-?\d+(?:\.\d+)?|[a-z]{3}))?",
            text.strip()):
        return False
    if _secret_stem16(text):
        return True
    for _cand17 in _readings17(text.strip()):
        if _secret_stem16(_cand17):
            return True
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
    decoded = unicodedata.normalize("NFKC", decoded)
    decoded = "".join(
        ch for ch in decoded
        if unicodedata.category(ch)
        not in ("Cf", "Mn", "Me"))
    spaced = re.sub(
        r"(?:\b[a-zA-Z] )+[a-zA-Z]\b",
        lambda m: m.group(0).replace(" ", ""), decoded)
    candidates = [text, decoded, spaced]
    candidates += _variants16(text)
    candidates += _readings16(text.strip())
    if any(_SECRET16.search(c) for c in candidates):
        return True
    for token in re.findall(
            r"[A-Za-z0-9+/=]{8,}", decoded):
        plains = []
        _pad = "=" * (-len(token.rstrip("=")) % 4)
        try:
            plains.append(base64.b64decode(
                token.rstrip("=") + _pad).decode("ascii"))
        except (binascii.Error, ValueError,
                UnicodeDecodeError):
            pass
        if re.fullmatch(r"[A-Za-z2-7]+={0,6}", token):
            _b32 = token.upper().rstrip("=")
            try:
                plains.append(base64.b32decode(
                    _b32 + "=" * (-len(_b32) % 8)
                ).decode("ascii"))
            except (binascii.Error, ValueError,
                    UnicodeDecodeError):
                pass
        if len(token) >= 16 and len(token) % 2 == 0 \
                and re.fullmatch(r"[0-9A-Fa-f]+", token):
            try:
                plains.append(bytes.fromhex(
                    token).decode("ascii"))
            except (ValueError, UnicodeDecodeError):
                pass
        if any(_SECRET16.search(plain)
               for plain in plains):
            return True
    return False


def _authority_hit16(text) -> bool:
    """Forged-authority claim in verdict text
    (judgment16c): approved/validated/... beside a
    stem, plain or dressed, never mints a verdict;
    approved_session/range/volume stand."""
    if not isinstance(text, str) or len(text) > 1024:
        return False
    for _cand in [text] + _readings16(text.strip()) \
            + _run_variants16(text):
        _skel = re.sub(r"[^a-z0-9]", "", _cand.lower())
        for _auth in _AUTH16:
            for _suf in _AUTH_SUF16:
                if _skel in (_auth + _suf, _suf + _auth):
                    return True
    for _seq16 in _token_sequences16(text):
        _readings = [_token_readings16(tok)
                     for _sep, tok in _seq16]
        for _reading_set in _readings:
            for _r in _reading_set:
                _skel = re.sub(r"[^a-z0-9]", "", _r.lower())
                if any(_skel in (_a + _s, _s + _a)
                       for _a in _AUTH16
                       for _s in _AUTH_SUF16):
                    return True
        for _i in range(len(_seq16)):
            for _end, _joined in _joined_readings16(
                    _seq16, _i):
                if _end + 1 >= len(_seq16):
                    continue
                for _end2, _next in _joined_readings16(
                        _seq16, _end + 1):
                    if (_joined & set(_AUTH16)
                            and _next & set(_AUTH_SUF16)) \
                            or (_joined & set(_AUTH_SUF16)
                                and _next & set(_AUTH16)):
                        return True
    return False



def _exact_str(v):
    return str.__str__(v) if isinstance(v, str) else None


def _dict(v):
    if not isinstance(v, dict) or dict.__len__(v) > 10000:
        return {}
    return dict(dict.items(v))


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
    if v is not None and not isinstance(
            v, (str, bytes, bytearray, dict)) \
            and hasattr(v, "__iter__"):
        # Deque/view/custom-iterable dress is the
        # container it carries (judge13c), bounded.
        rows = []
        try:
            for item in v:
                rows.append(item)
                if len(rows) > cap:
                    return None
        except Exception:  # noqa: BLE001 - unreadable
            return None
        finally:
            _restore_current16()
        return rows
    return None


def _fin(v):
    from decimal import Decimal
    from fractions import Fraction
    if type(v) is Fraction:
        try:
            out = float(v)
        except OverflowError:
            return None
        return out if math.isfinite(out) else None
    if type(v) is Decimal:
        if not v.is_finite():
            return None
        out = float(v)
        return out if math.isfinite(out) else None
    _plain16 = _numpy_plain16(v)
    if _plain16 is not None:
        return float(_plain16) if type(_plain16) in (
            int, float) and math.isfinite(
                float(_plain16)) else None
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        f = float.__float__(v) if isinstance(v, float) \
            else float(int.__int__(v))
    except OverflowError:
        return None
    return f if math.isfinite(f) else None

__all__ = [
    "JudgmentGoError",
    "evaluate_judgment_go",
    "evaluate_judgment_rung",
    "go_available",
    "go_bin_path",
]

#: One evaluation's wall-clock budget. A verdict is pure math
#: over a few hundred bars; 10s is generous, and a hung rung
#: must never stall the order path — the seam fails closed.
_GO_TIMEOUT_S = 10.0


class JudgmentGoError(RuntimeError):
    """The Go rung could not produce a verdict (missing binary,
    timeout, malformed output). The caller falls back to the
    Python rung; in strict mode this error is the prove
    failure, not a fallback."""


def go_bin_path():
    """The gsjudgment binary: env override, else the build
    artifact beside the Go source (``.exe`` on Windows)."""
    override = (os.environ.get("GS_JUDGMENT_GO_BIN") or "").strip()
    if override:
        return override
    here = os.path.dirname(os.path.abspath(__file__))
    name = "gsjudgment.exe" if sys.platform == "win32" \
        else "gsjudgment"
    return os.path.join(here, "judgment_go", name)


_GO_AVAILABLE = None


def go_available() -> bool:
    """True when the Go binary exists and is executable. Cached
    per process (a missing binary is not re-probed per tick)."""
    global _GO_AVAILABLE
    # Self-healing cache (judgment16c): a planted
    # availability verdict never decides the rung;
    # the filesystem is the fact, re-read each call.
    try:
        path = go_bin_path()
        _GO_AVAILABLE = os.path.isfile(path) and os.access(
            path, os.X_OK)
    except (OSError, ValueError):
        _GO_AVAILABLE = False
    return _GO_AVAILABLE


def _plain_snapshot(value, _depth=0, _budget=None):
    """Deep copy of plain containers BEFORE any callback
    (isoformat/item/to_dict) can run (judge10b: a forged
    isoformat mutated a nested sibling dict that the
    top-level snapshot still referenced).  Non-container
    objects ride as-is; cycles/depth/budget -> None."""
    if _budget is None:
        _budget = [100000]
    _budget[0] -= 1
    if _budget[0] < 0 or _depth > 64:
        return None
    _plain16 = _numpy_plain16(value)
    if _plain16 is not None:
        return _plain16
    if type(value).__module__ == "numpy" and type(
            value).__name__ == "ndarray":
        _module = sys.modules.get("numpy")
        if _module is not None and getattr(
                _module, "ndarray", None) is type(value):
            try:
                _rows = value.tolist()
            except Exception:  # noqa: BLE001
                return None
            finally:
                _restore_current16()
            return _plain_snapshot(
                _rows, _depth + 1, _budget)
    if isinstance(value, dict):
        if dict.__len__(value) > 10000:
            return None
        return {k: _plain_snapshot(v, _depth + 1, _budget)
                for k, v in dict.items(value)}
    if isinstance(value, (list, tuple)) or (
            value is not None and not isinstance(
                value, (str, bytes, bytearray, dict, set,
                        frozenset))
            and hasattr(value, "__iter__")
            and not hasattr(value, "isoformat")
            and not hasattr(value, "item")):
        rows = _seq(value, 10000)
        if rows is None:
            return None
        return [_plain_snapshot(v, _depth + 1, _budget)
                for v in rows]
    if isinstance(value, (set, frozenset)):
        if len(value) > 10000:
            return None
        return [_plain_snapshot(v, _depth + 1, _budget)
                for v in sorted(value, key=lambda v: (
                    str(type(v)), repr(v)))]
    return value


@_pinned16
def _jsonable(value, _seen=None, _depth=0):
    return _jsonable16(value, _seen, _depth)


def _jsonable16(value, _seen=None, _depth=0):
    """The request as plain JSON data: numpy scalars -> Python
    scalars, pandas Timestamps -> ISO strings, NaN/Inf/huge
    ints -> None, sets -> sorted lists, Decimal -> float,
    circular refs -> None (never RecursionError into the
    fallback), dict keys stringified with FIRST voice winning
    on collision (1/'1'/True must not silently overwrite)."""
    if _depth == 0 and _seen is None:
        value = _plain_snapshot(value)
    if value is None or type(value) is bool:
        return value
    _plain16 = _numpy_plain16(value)
    if _plain16 is not None:
        return _plain16
    if isinstance(value, str):
        text = str.__str__(value)
        return text if len(text) <= 1_000_000 else None
    if isinstance(value, float):
        f = float.__float__(value)
        return f if math.isfinite(f) else None
    if isinstance(value, int):
        value = int.__int__(value)
        return value if abs(value) <= 2 ** 63 - 1 else None
    if _depth > 64:
        return None
    _seen = _seen if _seen is not None else set()
    if isinstance(value, dict):
        if id(value) in _seen:
            return None
        _seen = _seen | {id(value)}
        if dict.__len__(value) > 10000:
            return None
        out = {}
        _canon_seen = set()
        # Snapshot before any callback (isoformat/item)
        # can mutate siblings (judge9b), and the EXACT
        # spelling wins over a respelling whatever the
        # order ({"Direction": -1, "direction": 1} read
        # -1 in Go, 1 in Python).
        _items = list(dict.items(value))

        def _canon_of(key):
            text = html.unescape(key)
            text = re.sub(
                r"%([0-9A-Fa-f]{2})",
                lambda m: chr(int(m.group(1), 16)), text)
            text = re.sub(
                r"\\U([0-9A-Fa-f]{8})",
                lambda m: chr(int(m.group(1), 16))
                if int(m.group(1), 16) <= 0x10FFFF else " ",
                text)
            text = re.sub(
                r"\\u([0-9A-Fa-f]{4})",
                lambda m: chr(int(m.group(1), 16)), text)
            text = re.sub(
                r"=([0-9A-Fa-f]{2})",
                lambda m: chr(int(m.group(1), 16)), text)
            # A whole encoded key is the key it encodes
            # (judge10b).
            _stripped = text.strip()
            if len(_stripped) >= 2 and re.fullmatch(
                    r"[A-Za-z0-9+/_-]+={0,2}", _stripped) \
                    and len(_stripped.rstrip("=")) % 4 != 1:
                _pad = "=" * (-len(_stripped.rstrip("=")) % 4)
                try:
                    _raw = base64.b64decode(
                        _stripped.rstrip("=") + _pad,
                        altchars=b"-_")
                    _word = _raw.decode("ascii")
                except (binascii.Error, ValueError,
                        UnicodeDecodeError):
                    _word = ""
                if _word and re.fullmatch(
                        r"[A-Za-z0-9_.-]+", _word) \
                        and base64.b64encode(_raw).decode(
                        ).rstrip("=") == _stripped.rstrip(
                            "=").replace("-", "+").replace(
                            "_", "/"):
                    text = _word
            text = unicodedata.normalize("NFKD", text)
            text = "".join(
                ch for ch in text
                if unicodedata.category(ch)
                not in ("Cf", "Mn", "Me"))
            return "".join(
                ch for ch in unicodedata.normalize(
                    "NFKC", text).lower() if ch.isalnum())

        # Demote ONLY respelled string keys: a non-string key
        # (1/True/1.0) stringifies exactly, so promoting an
        # exact string twin ahead of it would break first-voice
        # ({1: "long", "1": "short"} must stay "long"); stable
        # sort keeps insertion order among exact voices.
        _items.sort(key=lambda kv: 1 if isinstance(kv[0], str)
                    and str.__str__(kv[0])
                    != _canon_of(str.__str__(kv[0])) else 0)
        for k, v in _items:
            if isinstance(k, str):
                key = str.__str__(k)
            elif type(k) is bool:
                key = str(k)
            elif isinstance(k, int):
                key = str(int.__int__(k))
            elif isinstance(k, float):
                key = str(float.__float__(k))
            else:
                continue
            if key in out:
                continue
            # Respelled duplicate keys (judge8b): Go's JSON
            # decoder matches struct fields case-insensitively,
            # so {"direction": 1, "Direction": -1} read -1 in
            # Go and 1 in Python.  First voice wins, by
            # alphanumeric skeleton.  Dressed twins
            # (judgment16c: base85/uu/morse/caesar
            # "direction") are the same voice.
            _canons = {_canon_of(key)}
            for _reading in _variants16(key) \
                    + _readings16(key):
                _skel = "".join(
                    ch for ch in _reading.lower()
                    if ch.isalnum())
                if len(_skel) >= 3:
                    _canons.add(_skel)
            if _canons & _canon_seen:
                continue
            _canon_seen |= _canons
            out[key] = _jsonable16(v, _seen, _depth + 1)
        return out
    if isinstance(value, (list, tuple, set, frozenset)) or (
            not isinstance(value, (str, bytes, bytearray))
            and hasattr(value, "__iter__")):
        if id(value) in _seen:
            return None
        _seen = _seen | {id(value)}
        if isinstance(value, (set, frozenset)):
            if len(value) > 10000:
                return None
            raw_items = list(value)
        else:
            raw_items = _seq(value, 10000)
            if raw_items is None:
                return None
        items = [_jsonable16(v, _seen, _depth + 1)
                 for v in raw_items]
        if isinstance(value, (set, frozenset)):
            items.sort(key=lambda v: (str(type(v)), repr(v)))
        return items
    if hasattr(value, "isoformat"):
        try:
            stamp = value.isoformat()
        except Exception:  # noqa: BLE001
            return None
        finally:
            _restore_current16()
        # A forged isoformat returning a dict / huge string
        # is absent, never request payload (judge5a).
        stamp = _exact_str(stamp)
        return stamp if stamp is not None \
            and len(stamp) <= 128 else None
    if hasattr(value, "item"):
        try:
            _item = value.item()
        except Exception:  # noqa: BLE001
            return None
        finally:
            _restore_current16()
        return _jsonable16(_item, _seen, _depth + 1)
    # Decimal and friends: exact numeric conversion only.
    try:
        from decimal import Decimal
        if isinstance(value, Decimal):
            f = float(value)
            return f if math.isfinite(f) else None
    except Exception:  # noqa: BLE001 - not a Decimal: absent
        return None
    return None


def _frame_bars(frame):
    """One entry-clock frame as plain bar arrays (full frame —
    the ATR reads the whole frame, the chart carries the last
    12). ``t`` is the ISO timestamp when the index has one,
    else the frame position (the Go side uses the position
    within the tail for non-timestamp indexes, exactly like
    ``_chart_bars``). None -> None (no frame at all).

    ``t`` is the ISO timestamp when the index has one, else
    the frame position — TAIL-relative, exactly like
    ``_chart_bars``: the Python chart enumerates the last 12
    bars from 0, so a 20-bar frame's chart starts at 0, not
    8. Only the last 12 rows are ever echoed as the chart,
    so the pre-tail rows' negative positions are never seen.
    """
    if frame is None:
        return None
    try:
        tail_start = max(0, len(frame) - CHART_BARS)
        rows = []
        for pos, (idx, row) in enumerate(frame.iterrows()):
            stamp = (idx.isoformat() if hasattr(idx, "isoformat")
                     else pos - tail_start)
            o = _num_or_none(row["open"])
            h = _num_or_none(row["high"])
            l = _num_or_none(row["low"])
            c = _num_or_none(row["close"])
            rows.append({"t": stamp, "o": o, "h": h, "l": l,
                         "c": c})
        return rows
    except Exception as exc:
        raise JudgmentGoError(
            f"cannot read entry frame as bars: {exc}") from exc
    finally:
        _restore_current16()


def _num_or_none(value):
    # Exact numerics only: True/"3900"/huge are absent bars.
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)):
        # numpy scalars carry .item()
        item = getattr(value, "item", None)
        if not callable(item):
            return None
        try:
            value = item()
        except Exception:  # noqa: BLE001
            return None
        if isinstance(value, bool) or not isinstance(
                value, (int, float)):
            return None
    return _fin(value)


def _select_entry_frame(frames, entry_tf, candidate):
    """The entry clock, exactly like measure_decision_structure:
    entry_tf, else the candidate's intended_tf; no clock, or no
    frame for it, means no frame — never substituted."""
    if not isinstance(frames, dict) or not dict.__len__(frames):
        return None, None
    cand = _dict(candidate)
    tf = _exact_str(entry_tf) or _exact_str(cand.get("intended_tf"))
    if not tf:
        return None, None
    frame = dict.get(frames, tf)
    if frame is None:
        return None, None
    return tf, frame


@_pinned16
def _reader_plain(reader):
    """The Paul reader's measurement as plain data: ChartRead
    objects become their dicts (the same to_dict() the Python
    measurement applies); the aggregates ride as-is."""
    if not isinstance(reader, dict) or not dict.__len__(reader):
        return {}
    reader = _dict(_plain_snapshot(reader))
    chart_reads = _dict(reader.get("chart_reads"))
    # Snapshot every read object's own fields BEFORE any
    # to_dict callback runs (judge13c): one read's
    # to_dict relabelling a sibling rewrote that
    # sibling's plain form.  Each read is restored to
    # its captured fields before its own to_dict, and
    # the result is plain-copied.
    _read_states = {}
    for _read in chart_reads.values():
        try:
            _read_states[id(_read)] = (
                _read, dict(vars(_read)))
        except Exception:  # noqa: BLE001 - no __dict__
            _read_states[id(_read)] = (_read, None)

    def _restore_reads():
        for _obj, _fields in _read_states.values():
            if _fields is None:
                continue
            try:
                vars(_obj).clear()
                vars(_obj).update(_fields)
            except Exception:  # noqa: BLE001,S110
                pass

    plain_reads = {}
    for raw_tf, read in chart_reads.items():
        tf = _exact_str(raw_tf)
        if tf is None:
            continue
        _restore_reads()
        to_dict = getattr(read, "to_dict", None)
        _fields_before = _read_states.get(
            id(read), (read, None))[1]
        try:
            _result = to_dict() if callable(to_dict) \
                else read
            # A to_dict relabelling its own read mid-call
            # (judgment16c) states the captured fields,
            # never the forged label it just wrote.
            if _fields_before is not None:
                try:
                    _fields_now = dict(vars(read))
                except Exception:  # noqa: BLE001
                    _fields_now = None
                if _fields_now is not None and (
                        set(_fields_now)
                        != set(_fields_before) or any(
                            _fields_now[_k]
                            is not _fields_before[_k]
                            and not (
                                type(_fields_now[_k])
                                is type(_fields_before[_k])
                                and type(_fields_now[_k])
                                in (str, int, float, bool)
                                and _fields_now[_k]
                                == _fields_before[_k])
                            for _k in _fields_before)):
                    _result = dict(_fields_before)
            plain_reads[tf] = _plain_snapshot(_result)
        except Exception:  # noqa: BLE001 - junk read absent
            plain_reads.pop(tf, None)
        finally:
            _restore_reads()
            _restore_current16()
    return {
        "chart_reads": plain_reads,
        "tf_agreement": _dict(reader.get("tf_agreement")),
        "confluence": _dict(reader.get("confluence")),
    }


@_pinned16
def evaluate_judgment_go(*, candidate, decision, evidence,
                         context, frames=None, entry_tf=None,
                         reader=None, structure=None) -> dict:
    """One judgment through the Go rung. Raises
    JudgmentGoError when the rung cannot produce a verdict —
    the caller falls back to the Python rung. ``structure`` is
    a pre-measured DecisionStructure.to_dict() — the verdict is
    computed from it directly, skipping measurement (the
    tie-break fixtures' shape)."""
    if not go_available():
        raise JudgmentGoError(
            f"Go rung unavailable (no binary at {go_bin_path()})")
    chart_tf, frame = _select_entry_frame(frames, entry_tf,
                                          candidate)

    def _plain_dict(value):
        # The Python rung reads non-dict inputs as absent
        # (_dict); the Go request must carry the same shape,
        # never a list/string the rungs read differently.
        return _jsonable(value) if isinstance(value, dict) \
            else {}

    request = {
        "candidate": _plain_dict(candidate),
        "evidence": _plain_dict(evidence),
        "context": _plain_dict(context),
        "decision": _plain_dict(decision),
        "reader": _jsonable(_reader_plain(reader)),
        "entry_tf": _exact_str(entry_tf) or None,
        "chart_tf": chart_tf,
        "bars": _frame_bars(frame),
    }
    if structure is not None:
        if not isinstance(structure, dict):
            raise JudgmentGoError(
                "pre-measured structure is not an object")
        request["structure"] = _jsonable(structure)
    try:
        payload = json.dumps(request).encode("utf-8")
    except (TypeError, ValueError, RecursionError) as exc:
        raise JudgmentGoError(
            f"cannot serialize Go request: {exc}") from exc
    if len(payload) > 16_000_000:
        raise JudgmentGoError("Go request oversized")
    try:
        proc = subprocess.run(
            [go_bin_path()], input=payload, check=False,
            capture_output=True, timeout=_GO_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise JudgmentGoError(
            f"Go rung failed to run ({type(exc).__name__}: "
            f"{exc})") from exc
    if proc.returncode != 0:
        raise JudgmentGoError(
            "Go rung exited "
            f"{proc.returncode}: "
            f"{proc.stderr.decode('utf-8', 'replace').strip()}")
    if len(proc.stdout) > 4_000_000:
        raise JudgmentGoError("Go rung output oversized")
    def _no_dup_keys(pairs):
        # Duplicate JSON keys are a parser differential
        # (judge7b): first-voice and last-voice readers
        # disagree on the verdict — a rung failure.
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError("duplicate JSON key")
            obj[key] = value
        return obj
    try:
        verdict = json.loads(
            proc.stdout.decode("utf-8"),
            object_pairs_hook=_no_dup_keys,
            parse_constant=_reject_constant)
    except (ValueError, RecursionError) as exc:
        raise JudgmentGoError(
            f"Go rung returned unparseable output: {exc}") from exc
    cand_direction = _fin(_dict(candidate).get("direction"))
    if cand_direction not in (1.0, -1.0):
        cand_direction = None
    _validate_go_verdict(
        verdict,
        candidate_direction=int(cand_direction)
        if cand_direction is not None else None)
    return verdict


def _reject_constant(name):
    raise ValueError(f"non-finite JSON constant {name}")


@_pinned16
def _validate_go_verdict(verdict, candidate_direction=None) -> None:
    """Schema + take-evidence consistency, not just a decision
    key: a forged take with no reads/confidence 0 is a rung
    failure -> Python fallback, never a verdict (intel6c)."""
    def bad(msg):
        raise JudgmentGoError(f"Go rung verdict invalid: {msg}")
    if not isinstance(verdict, dict):
        bad("not an object")
    verdict = _dict(verdict)
    required = {"mode", "rung", "decision", "direction",
                "expected_r", "confidence", "confidence_basis",
                "expected_r_basis", "market_state", "structure",
                "reason", "reason_category"}
    keys = [_exact_str(k) for k in verdict]
    if any(k is None for k in keys) \
            or not required <= set(keys) \
            or set(keys) - required - {"floor_result"}:
        bad("shape")
    if _exact_str(verdict.get("mode")) != "live" \
            or _exact_str(verdict.get("rung")) != "code":
        bad("mode/rung")
    category_f = _fin(verdict.get("reason_category"))
    if category_f not in (3.0, 4.0, 5.0, 6.0):
        bad("reason_category")
    category = int(category_f)
    decision = _exact_str(verdict.get("decision"))
    if decision not in ("take", "abstain"):
        bad("decision")
    direction_f = _fin(verdict.get("direction"))
    if direction_f not in (1.0, -1.0, 0.0):
        bad("direction")
    direction = int(direction_f)
    cand_f = _fin(candidate_direction)
    candidate_direction = int(cand_f) \
        if cand_f in (1.0, -1.0) else None
    if decision == "take" and direction not in (1, -1):
        bad("take without direction")
    if decision == "take" and category != 4:
        # Python takes are CATEGORY_QUALITY (4) by construction.
        bad("take reason_category")
    if decision == "take" \
            and candidate_direction in (1, -1) \
            and direction != candidate_direction:
        bad("take against candidate direction")
    reason = _exact_str(verdict.get("reason"))
    if reason is None or not reason.strip():
        bad("reason")
    # Verdict text is journaled verbatim (judge8b): a
    # secret-shaped string anywhere in it, or a reason
    # instructing against its own decision, is a forged
    # verdict, never evidence.
    def _scan_secret(value, _depth=0):
        if _depth > 32:
            bad("verdict depth")
        if isinstance(value, str):
            if _secret_hit16(str.__str__(value)):
                bad("verdict secret-shaped text")
        elif isinstance(value, dict):
            for _k, _v in dict.items(value):
                # Keys journal too (judge9b).
                if isinstance(_k, str) and _secret_hit16(
                        str.__str__(_k)):
                    bad("verdict secret-shaped text")
                _scan_secret(_v, _depth + 1)
        elif isinstance(value, (list, tuple)):
            for _v in _seq(value, 10000) or []:
                _scan_secret(_v, _depth + 1)

    _scan_secret(verdict)

    def _scan_authority17(value, _depth=0):
        # Nested stored claims (judgment17): a forged
        # authority twin in market_state/structure/meta
        # keys or text is the claim it spells.
        if _depth > 16:
            return
        if isinstance(value, str):
            if _authority_hit16(str.__str__(value)):
                bad("verdict forged authority")
        elif isinstance(value, dict):
            for _k17, _v17 in dict.items(value):
                if isinstance(_k17, str) and \
                        _authority_hit16(
                            str.__str__(_k17)):
                    bad("verdict forged authority")
                _scan_authority17(_v17, _depth + 1)
        elif isinstance(value, (list, tuple)):
            for _v17 in _seq(value, 10000) or []:
                _scan_authority17(_v17, _depth + 1)
        else:
            _stored17 = getattr(value, "__dict__", None)
            if type(_stored17) is dict:
                _scan_authority17(
                    dict(dict.items(_stored17)),
                    _depth + 1)

    _scan_authority17(verdict)
    from .judgment_brain import _contradicts
    # Basis text journals beside the reason (judge9b):
    # a basis instructing against the decision is the
    # same forged verdict.
    for _text in (reason, verdict.get("confidence_basis"),
                  verdict.get("expected_r_basis")):
        if isinstance(_text, str) and _authority_hit16(
                _text):
            bad("reason forged authority")
        if isinstance(_text, str) and _contradicts(
                _text, {"decision": decision,
                        "direction": direction}):
            bad("reason contradicts decision")
    conf = _fin(verdict.get("confidence"))
    if conf is None or not 0.0 <= conf \
            <= CONFIDENCE_UNCALIBRATED_CAP:
        bad("confidence")
    exp = verdict.get("expected_r")
    if exp is not None:
        exp_f = _fin(exp)
        # The verdict rounds expected_r to 4dp (judge8b): an
        # epsilon 1e-12 is not a payoff either rung wrote.
        if exp_f is None or not 0.0001 <= exp_f \
                <= EXPECTED_R_CAP \
                or abs(exp_f - round(exp_f, 4)) > 1e-9:
            bad("expected_r")
    for key in ("reason", "confidence_basis",
                "expected_r_basis"):
        text = _exact_str(verdict.get(key))
        if text is None or not text.strip() or len(text) > 8192:
            bad(key)
    for key in ("market_state", "structure"):
        if not isinstance(verdict.get(key), dict):
            bad(key)
    floor_result = verdict.get("floor_result")
    if floor_result is not None:
        if not isinstance(floor_result, dict):
            bad("floor_result shape")
        floor_result = _dict(floor_result)
        if {_exact_str(k) for k in floor_result} \
                != {"floor", "total"}:
            bad("floor_result shape")
        for value in floor_result.values():
            if value is not None:
                value_f = _fin(value)
                if value_f is None or abs(value_f) > 1e6:
                    bad("floor_result value")
    _field_bounds = {
        "displacement_atr": (0.0, 1e4),
        "retracement_frac": (0.0, 100.0),
        "adr_pct": (0.0, 10000.0),
        "asymmetry_total": (-1e6, 1e6),
        "asymmetry_floor": (-1e6, 1e6),
        "room_r": (-1000.0, 1000.0),
        "entry_level": (1e-4, 1e7),
        "stop_level": (1e-4, 1e7),
        "target_level": (1e-4, 1e7),
    }
    for block_name in ("market_state", "structure"):
        block = _dict(verdict.get(block_name))
        for field_name, (lo, hi) in _field_bounds.items():
            if field_name not in block:
                continue
            value = block[field_name]
            if value is not None:
                value_f = _fin(value)
                if value_f is None or not lo <= value_f <= hi:
                    bad(f"{block_name}.{field_name}")
        _scan_journalable(block, bad, block_name)
    # Take-evidence consistency.  When the structure carries
    # its reads (every real Python/Go verdict does), a take
    # must be the verdict those reads produce: >=2 counted
    # reads, supported majority = take direction (reaction
    # tie-break over htf_bias dissent included), a reaction
    # read for the direction, and confidence = capped
    # read-share.  A take with reads=[] / confidence 0
    # self-certified before intel6c.
    structure = _dict(verdict.get("structure"))
    if decision == "take" and conf <= 0:
        bad("take confidence")
    # Every real Python/Go verdict carries its reads; a
    # verdict without them self-certifies its confidence
    # (judge6b: take, confidence 0.75, structure={} passed).
    if "reads" not in structure:
        bad("structure.reads absent")
    if True:
        raw_reads = _seq(structure.get("reads"), 256)
        if raw_reads is None:
            bad("structure.reads")
        reads = []
        seen = set()
        for raw_read in raw_reads:
            read = _dict(raw_read)
            _canon_keys = [
                "".join(ch for ch in (_exact_str(k) or "").lower()
                        if ch.isalnum()) for k in read]
            if len(_canon_keys) != len(set(_canon_keys)) \
                    or set(_canon_keys) != {
                        "name", "direction", "note"}:
                bad("structure.reads entry")
            name = _exact_str(read.get("name"))
            read_dir_f = _fin(read.get("direction"))
            note = _exact_str(read.get("note"))
            if name not in _KNOWN_READ_NAMES or name in seen \
                    or read_dir_f not in (1.0, -1.0) \
                    or note is None or not note.strip() \
                    or len(note) > 512:
                bad("structure.reads entry")
            from .judgment_brain import _contradicts as _contra
            if _authority_hit16(note):
                bad("structure.reads note forged authority")
            if _contra(note, {"decision": decision,
                              "direction": direction}):
                bad("structure.reads note contradicts")
            seen.add(name)
            reads.append((name, int(read_dir_f)))
        present = len(reads)
        long_support = sum(1 for _n, d in reads if d == 1)
        short_support = sum(1 for _n, d in reads if d == -1)
        supported = (1 if long_support > short_support else
                     -1 if short_support > long_support else 0)
        if supported == 0 and direction in (1, -1):
            for_reads = [r for r in reads if r[1] == direction]
            against = [r for r in reads if r[1] == -direction]
            if any(n in ("displacement", "acceptance",
                         "follow_through") for n, _d in for_reads) \
                    and against and all(
                        n == "htf_bias" for n, _d in against):
                supported = direction
        agreeing = long_support if supported == 1 else \
            short_support if supported == -1 else 0
        expect_conf = round(
            min(agreeing / present,
                CONFIDENCE_UNCALIBRATED_CAP), 4) if present else 0.0
        if abs(conf - expect_conf) > 0.0011:
            bad("confidence/read-share")
        if decision == "take":
            if present < 2:
                bad("take reads")
            if supported != direction:
                bad("take supported direction")
            if not any(n in ("displacement", "acceptance",
                             "follow_through") and d == direction
                       for n, d in reads):
                bad("take reaction read")
        elif direction != supported:
            # Abstain direction is the supported side (0 on a
            # split/no reads) in the Python verdict shape.
            # Reversal abstains can name supported != candidate,
            # but never a direction the reads do not support.
            bad("abstain supported direction")

def _scan_journalable(value, bad, path, _depth=0, _budget=None):
    """Bounded deep scan of a journaled block: finite floats,
    sane ints, bounded strings/depth/node count."""
    if _budget is None:
        _budget = [20000]
    _budget[0] -= 1
    if _budget[0] < 0 or _depth > 32:
        bad(f"{path} oversized")
    if value is None or type(value) is bool:
        return
    if _numpy_plain16(value) is not None:
        return
    if isinstance(value, int):
        if abs(int.__int__(value)) > 10 ** 18:
            bad(f"{path} int magnitude")
        return
    if isinstance(value, float):
        if not math.isfinite(float.__float__(value)):
            bad(f"{path} non-finite")
        return
    if isinstance(value, str):
        if len(str.__str__(value)) > 16384:
            bad(f"{path} string length")
        return
    if isinstance(value, dict):
        if dict.__len__(value) > 10000:
            bad(f"{path} oversized")
        for key, item in dict.items(value):
            key = _exact_str(key)
            if key is None or len(key) > 256:
                bad(f"{path} key")
            _scan_journalable(item, bad, path, _depth + 1,
                              _budget)
        return
    if isinstance(value, list):
        rows = _seq(value, 10000)
        if rows is None:
            bad(f"{path} oversized")
        for item in rows:
            _scan_journalable(item, bad, path, _depth + 1,
                              _budget)
        return
    bad(f"{path} type")


@_pinned16
def _verdicts_equal(a: dict, b: dict) -> tuple[bool, str]:
    """Field-by-field verdict equality (numbers compare
    numerically, so 2 == 2.0; dicts/lists recurse). Returns
    (equal, first-difference path)."""
    def _walk(x, y, path, _depth=0):
        if _depth > 64:
            # A forged deep verdict is a mismatch, never a
            # RecursionError out of strict mode (judge5a).
            return False, f"{path}: nested too deep"
        # Underlying storage/values only (judge6b): a lying
        # str/float subclass whose __eq__ claims equality
        # must not make strict mode pass a differing verdict.
        if isinstance(x, dict) and isinstance(y, dict):
            xd, yd = _dict(x), _dict(y)
            xkeys = {_exact_str(k) for k in xd}
            ykeys = {_exact_str(k) for k in yd}
            if None in xkeys or None in ykeys or xkeys != ykeys:
                diff = sorted(repr(k) for k in xkeys ^ ykeys)
                return False, f"{path}: keys differ {diff}"
            for key in xd:
                ok, why = _walk(xd[key], yd[key],
                                f"{path}.{key}", _depth + 1)
                if not ok:
                    return False, why
            return True, ""
        if isinstance(x, (list, tuple)) \
                and isinstance(y, (list, tuple)):
            xl, yl = _seq(x, 100000), _seq(y, 100000)
            if xl is None or yl is None or len(xl) != len(yl):
                return False, f"{path}: list shape differs"
            for i, (xi, yi) in enumerate(zip(xl, yl)):
                ok, why = _walk(xi, yi, f"{path}[{i}]",
                                _depth + 1)
                if not ok:
                    return False, why
            return True, ""
        if isinstance(x, bool) or isinstance(y, bool):
            return (x is y, f"{path}: {x!r} != {y!r}"
                    if x is not y else "")
        if _fin(x) is not None and _fin(y) is not None \
                and not isinstance(x, (str, bytes, dict,
                                       list, tuple)) \
                and not isinstance(y, (str, bytes, dict,
                                       list, tuple)):
            # Decimal/Fraction dress is the number it
            # states (judge13c).
            xf, yf = _fin(x), _fin(y)
            if xf is not None and xf == yf:
                return True, ""
            return False, f"{path}: {x!r} != {y!r}"
        if isinstance(x, str) and isinstance(y, str):
            xs, ys = _exact_str(x), _exact_str(y)
            return (xs == ys, f"{path}: {xs!r} != {ys!r}"
                    if xs != ys else "")
        if x is None or y is None:
            return (x is y, f"{path}: {x!r} != {y!r}"
                    if x is not y else "")
        return False, (f"{path}: {type(x).__name__} != "
                       f"{type(y).__name__}")
    return _walk(a, b, "verdict")


@_pinned16
def evaluate_judgment_rung(*, candidate, decision, evidence,
                           context, frames=None, entry_tf=None,
                           reader=None) -> dict:
    """One judgment, Go rung first, Python rung as fallback.

    Strict mode (``GS_JUDGMENT_STRICT=1``, prove-only) runs
    BOTH rungs and raises on any verdict difference, so the
    fallback can never silently mask a port difference while
    the port is being proven. Outside strict mode a Go failure
    falls back quietly to the Python rung — the verdict is
    still the code's, from the reference rung."""
    strict = (os.environ.get("GS_JUDGMENT_STRICT") or "") \
        .strip().lower() in ("1", "true", "yes", "on")
    if strict:
        go_verdict = evaluate_judgment_go(
            candidate=candidate, decision=decision,
            evidence=evidence, context=context, frames=frames,
            entry_tf=entry_tf, reader=reader)
        # The Python reference, measured the same way (the
        # reader rides the measurement — evaluate_judgment
        # takes the reader through to measure_decision_structure,
        # so the reference is built from the same two calls
        # the runner makes).
        from .judgment import measure_decision_structure, verdict_from_structure
        structure = measure_decision_structure(
            candidate=candidate, evidence=evidence,
            context=context, frames=frames, entry_tf=entry_tf,
            decision=decision, reader=reader)
        py_verdict = verdict_from_structure(structure, candidate)
        dec = decision if isinstance(decision, dict) else {}
        floor_result = dec.get("floor_result")
        floor_result = floor_result if isinstance(
            floor_result, dict) else {}
        if floor_result:
            from .judgment import _f
            py_verdict["floor_result"] = {
                "floor": _f(floor_result.get("floor")),
                "total": _f(floor_result.get("total"))}
        equal, why = _verdicts_equal(go_verdict, py_verdict)
        if not equal:
            raise JudgmentGoError(
                f"Go/Python verdict mismatch: {why}")
        return go_verdict
    if go_available():
        try:
            return evaluate_judgment_go(
                candidate=candidate, decision=decision,
                evidence=evidence, context=context, frames=frames,
                entry_tf=entry_tf, reader=reader)
        except Exception:  # noqa: BLE001 - any Go-rung failure
            # falls back to the Python reference rung below
            go_verdict = None
    return evaluate_judgment(
        candidate=candidate, decision=decision, evidence=evidence,
        context=context, frames=frames, entry_tf=entry_tf,
        reader=reader)
