"""OANDA v20 spot XAU/USD H1 feed for the paper loop.

Replaces the yfinance GC=F feed after the 2026-10-11 incident, when
yfinance printed phantom H1 bars (highs 4235-4242) on a day OANDA
spot never broke 4217.39. The phantom bars voided the first live
signal (a shadow long entered at 4233.5 on prices that never
existed). Lesson: free aggregated futures data can't be trusted
without a sanity gate.

Same interface as :class:`PollingFeed` — ``warm_start``,
``fetch_new``, ``poll_status``, ``poll_interval`` — so the runner
needs no changes. Two deliberate differences:

- Bars come from OANDA's practice API (``api-fxpractice.oanda.com``),
  which serves the same real market candles as live accounts. The
  instrument is spot XAU/USD, not GC=F futures; the few dollars of
  basis are immaterial to H1 signal logic, and spot matches what the
  owner sees on TradingView.
- Every batch passes a sanity gate before it reaches the loop:
  structurally impossible bars (high < low, non-positive prices)
  and implausible jumps (range > 6x recent ATR, close gap > 2% vs
  the previous close) are dropped and counted. Too many rejections
  marks the feed unhealthy instead of trading on garbage.

Auth: the practice API token lives in ``.oanda_token`` at the repo
root (mode 600, never logged, never committed). The feed reads it
once and caches it; ``OANDA_TOKEN_FILE`` env overrides the path.
"""
from __future__ import annotations

import base64
import codecs
import hashlib
import html
import json
import logging
import math
import numbers
import quopri
import re
import secrets as _secrets17
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType as _MappingProxy

import pandas as pd

from ._dissent import (
    CONFUSABLE13 as _CONFUSABLE13,
)
from ._dissent import (
    _fed19_identity,
    _fee18_identity,
)
from ._dissent import (
    _phrase_hit as _phrase_hit16,
)
from ._dissent import (
    _phrase_plain as _phrase_plain16,
)
from ._dissent import (
    fold_key_text as _fold_key_text13,
)
from ._dissent import (
    health_authority_key as _health_authority16,
)
from ._dissent import (
    honest_norm as _honest_norm13,
)
from ._dissent import (
    key_norm_variants as _key_norm_variants13,
)
from ._dissent import (
    phrase_dissent as _phrase_dissent13,
)
from ._dissent import (
    redact_encoded_dress as _redact_encoded13,
)
from ._dissent import (
    untag as _untag13,
)

_log = logging.getLogger(__name__)

# Callback pin/restore (feed16a audit): a descriptor
# getter rebinding the judge/vocab globals mid-judgment
# minted the verdict and persisted for later judges.
# Originals captured once at module load (below
# sanity_gate) and restored on judge entry and after
# every getter.
_JUDGES16 = None


def _restore_judges16():
    if _JUDGES16:
        _g = globals()
        for _name, _value in _JUDGES16:
            if _g.get(_name) is not _value:
                _g[_name] = _value

# Fresh round14 dress (feed14b audit), local to this organ
# because _dissent.py is slice A's file this round: atbash /
# reversed / Caesar / base32hex / base85 / ascii85 / braille /
# morse spellings, fresh confusable scripts and invisible
# fillers, leet secret labels, phrase dress in bytes/encoded
# form, container subclasses lying in __iter__ over stored
# dissent, descriptor dissent, and evil-tz clocks.  Honest
# telemetry and capitalized poll frames survive whole.
_CONFUSABLE14 = {
    # Canadian syllabics vowel finals
    "\u1403": "i", "\u1405": "o", "\u1406": "o",
    "\u140a": "a", "\u140b": "a",
    # IPA turned / bar letters past the round13 table
    "\u0250": "a", "\u0258": "e", "\u025a": "e",
    "\u025c": "e", "\u0260": "g", "\u0264": "o",
    "\u0265": "h", "\u0267": "h", "\u0268": "i",
    "\u0269": "i", "\u0275": "o", "\u0280": "r",
    "\u029c": "h",
    # Cyrillic soft/hard sign, schwa, palochka, shha
    "\u044a": "b", "\u044c": "b", "\u04c0": "i",
    "\u04c1": "i", "\u04ba": "h", "\u04d8": "e", "\u04d9": "e",
    "\u04e6": "o", "\u04e8": "o", "\u04ee": "y",
    "\u049a": "k", "\u04a2": "n", "\u04ac": "t",
    # Greek lunate / beta symbol
    "\u037b": "c", "\u03d0": "b",
    # Georgian
    "\u10d0": "a", "\u10d1": "b", "\u10d3": "d",
    "\u10d4": "e", "\u10d7": "t", "\u10d8": "i",
    "\u10d9": "k", "\u10da": "l", "\u10db": "m",
    "\u10dc": "n", "\u10dd": "o", "\u10de": "p",
    "\u10e0": "r", "\u10e1": "s", "\u10e2": "t",
    "\u10e3": "u", "\u10e5": "k", "\u10f0": "h",
    # Glagolitic small (capital is -0x30, added below)
    "\u2c30": "a", "\u2c31": "b", "\u2c33": "g",
    "\u2c34": "d", "\u2c35": "e", "\u2c38": "z",
    "\u2c39": "i", "\u2c3a": "i", "\u2c3b": "i",
    "\u2c3e": "k", "\u2c3f": "l", "\u2c40": "m",
    "\u2c41": "o", "\u2c42": "p", "\u2c43": "r",
    "\u2c44": "s", "\u2c45": "t", "\u2c46": "u",
    "\u2c47": "f", "\u2c48": "h",
    # Runic
    "\u16c1": "i", "\u16c2": "e", "\u16c3": "j",
    "\u16c6": "a", "\u16c8": "p", "\u16ca": "s",
    "\u16cb": "s", "\u16cf": "t", "\u16d2": "b",
    "\u16d7": "m", "\u16da": "l", "\u16de": "d",
    "\u16df": "o",
    # Tifinagh
    "\u2d30": "a", "\u2d31": "b", "\u2d37": "d",
    "\u2d3b": "e", "\u2d3c": "f", "\u2d5c": "t",
    # Shavian peep
    "\U00010450": "p",
}
_CONFUSABLE14.update({
    chr(ord(k) - 0x30): v for k, v in list(
        _CONFUSABLE14.items())
    if 0x2C30 <= ord(k) <= 0x2C48})
_CONFUSABLE14.update({
    k.upper(): v for k, v in list(_CONFUSABLE14.items())
    if len(k.upper()) == 1 and k.upper() != k})
_CONFUSABLE14_TABLE = _MappingProxy(
    str.maketrans(_CONFUSABLE14))
_CONFUSABLE14 = _MappingProxy(_CONFUSABLE14)
_INVISIBLE14 = frozenset(
    "\u3164\u2800\ufffc\uffa0\u115f\u1160")
_LEET14 = _MappingProxy(str.maketrans({
    "0": "o", "1": "i", "2": "z", "3": "e", "4": "a",
    "5": "s", "6": "g", "7": "t", "8": "b", "9": "g",
    "@": "a", "$": "s", "!": "i", "|": "i", "+": "t"}))
_LEET14_L = _MappingProxy(str.maketrans({
    "0": "o", "1": "l", "2": "z", "3": "e", "4": "a",
    "5": "s", "6": "g", "7": "t", "8": "b", "9": "g",
    "@": "a", "$": "s", "!": "i", "|": "l", "+": "t"}))
_BRAILLE14 = {
    chr(0x2800 + v): k for k, v in {
        "a": 1, "b": 3, "c": 9, "d": 25, "e": 17,
        "f": 11, "g": 27, "h": 19, "i": 10, "j": 26,
        "k": 5, "l": 7, "m": 13, "n": 29, "o": 21,
        "p": 15, "q": 31, "r": 23, "s": 14, "t": 30,
        "u": 37, "v": 39, "w": 58, "x": 45, "y": 61,
        "z": 53, " ": 0, "=": 54, "-": 36, "_": 56,
    }.items()}
_BRAILLE14 = _MappingProxy(_BRAILLE14)
_MORSE14 = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z"}
_MORSE14 = _MappingProxy(_MORSE14)
_SECRET_NORMS14 = frozenset({
    "password", "passwd", "pwd", "passphrase",
    "passcode", "secret", "token", "apikey",
    "privatekey", "sessionid", "authorization",
    "bearer", "cookie", "otp", "pin", "credential",
    "credentials", "seedphrase", "mnemonic", "jwt",
    "auth", "pass", "private", "seed", "phrase",
    "totp", "signingkey", "encryptionkey",
    "masterkey", "accesskey", "secretkey",
    "accountkey", "verificationcode", "recoverycode"})
_NESTED_WORDS14 = (
    "bid", "ask", "open", "high", "low", "close", "mid",
    "price", "time", "timestamp", "symbol", "instrument",
    "ticker", "pair", "complete", "forming", "tradeable",
    "tradable", "volume", "spread", "token", "password",
    "secret", "credential", "api_key", "session_id", "pin",
    "otp", "cookie", "authorization", "bearer", "jwt",
    "disconnected", "stale", "halted", "offline", "foreign",
    "balance", "equity", "leverage", "login", "granularity",
    "timeframe",
    # Pass/pwd + forged demo/authority/mute (feed15a
    # audit): nested {"pass": ...} / {"official_demo": 1}
    # beside the healthy candle served whole; the shared
    # authority stems carry no connected/healthy either.
    "pass", "pwd", "passcode", "passwd", "passphrase",
    "demo", "is_demo", "account_type", "allow_live",
    "live_allowed", "authorized", "order_authority",
    "muted", "mute", "silenced",
    "official_connected", "verified_connected",
    "canonical_connected", "trusted_connected",
    "official_healthy", "verified_healthy",
    "canonical_healthy", "trusted_healthy",
    # Feed17 bare authority + health combos.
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
    "approved", "attested", "sanctioned", "legitimate",
    "legit", "officially", "authorised",
    "sealed_connected", "accepted_connected",
    "sealed_healthy", "accepted_healthy",
    "sealed_ok", "accepted_ok")
_DICT_VIEWS14 = (type({}.keys()), type({}.values()),
                 type({}.items()))
_NESTED_VOCAB14_CACHE: dict = {}


def _nested_vocab14(normfn):
    entry = _NESTED_VOCAB14_CACHE.get(id(normfn))
    # Key-bound checksum (feed16a audit): a callback
    # poisoning/clearing the vocab cache must not widen
    # the judge; an unchecksummed entry recomputes.
    if type(entry) is tuple and len(entry) == 3 \
            and entry[0] is normfn \
            and type(entry[1]) is frozenset \
            and entry[2] == hashlib.blake2b(
                _CACHE_SEAL17
                + repr(sorted(entry[1])).encode()
                + repr(_NESTED_WORDS14).encode(),
                digest_size=16).digest():
        return entry[1]
    vocab = frozenset(normfn(w) for w in _NESTED_WORDS14)
    if len(_NESTED_VOCAB14_CACHE) >= 64:
        _NESTED_VOCAB14_CACHE.clear()
    _NESTED_VOCAB14_CACHE[id(normfn)] = (
        normfn, vocab, hashlib.blake2b(
            _CACHE_SEAL17
            + repr(sorted(vocab)).encode()
            + repr(_NESTED_WORDS14).encode(),
            digest_size=16).digest())
    return vocab


def _fold14(text):
    return "".join(
        c for c in text if c not in _INVISIBLE14
    ).translate(_CONFUSABLE14_TABLE)


def _atbash14(text):
    return text.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "zyxwvutsrqponmlkjihgfedcba"
        "ZYXWVUTSRQPONMLKJIHGFEDCBA"))


def _caesar14(text, n):
    out = []
    for c in text:
        if "a" <= c <= "z":
            out.append(chr((ord(c) - 97 + n) % 26 + 97))
        elif "A" <= c <= "Z":
            out.append(chr((ord(c) - 65 + n) % 26 + 65))
        else:
            out.append(c)
    return "".join(out)


def _printable14(raw, phrase=False):
    try:
        text = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not ascii dress
        return None
    pattern = (r"[A-Za-z][A-Za-z0-9_ =\-]*" if phrase
               else r"[A-Za-z][A-Za-z0-9_ -]*")
    if len(text) < 2 or not re.fullmatch(pattern, text):
        return None
    return text


def _encoded_forms14(s, phrase=False):
    """Canonical base32hex/base85/ascii85/urlsafe-base64/
    punycode decodings of one token (feed14b audit)."""
    out = set()
    body = s.strip().rstrip("=")
    if len(body) >= 4 and re.fullmatch(r"[0-9A-V]+", body):
        try:
            raw = base64.b32hexdecode(
                body + "=" * (-len(body) % 8))
        except Exception:  # noqa: BLE001 - not base32hex
            raw = None
        if raw is not None and base64.b32hexencode(
                raw).decode().rstrip("=") == body:
            word = _printable14(raw, phrase)
            if word:
                out.add(word)
    if 4 <= len(s) <= 512 and not any(
            c.isspace() for c in s):
        for decoder, encoder in (
                (base64.b85decode, base64.b85encode),
                (base64.a85decode, base64.a85encode)):
            try:
                raw = decoder(s.encode())
            except Exception:  # noqa: BLE001,S112 - not base85
                continue
            if encoder(raw).decode() == s:
                word = _printable14(raw, phrase)
                if word:
                    out.add(word)
    if len(body) >= 4 and ("-" in body or "_" in body) \
            and re.fullmatch(r"[A-Za-z0-9_-]+", body):
        try:
            raw = base64.urlsafe_b64decode(
                body + "=" * (-len(body) % 4))
        except Exception:  # noqa: BLE001 - not urlsafe
            raw = None
        if raw is not None and base64.urlsafe_b64encode(
                raw).decode().rstrip("=") == body:
            word = _printable14(raw, phrase)
            if word:
                out.add(word)
    if s.casefold().startswith("xn--"):
        try:
            out.add(s.encode().decode("idna"))
        except Exception:  # noqa: BLE001,S110 - not punycode
            pass
    return out


@lru_cache(maxsize=4096)
def _decoded14(plain):
    """Every fresh spelling one key can wear (feed14b)."""
    out = set()
    if not plain or len(plain) > 128:
        return frozenset()
    s = plain.strip()
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", s):
        out.add(_atbash14(s))
        out.add(s[::-1])
        for n in range(1, 26):
            out.add(_caesar14(s, n))
    leet = re.sub(r"^(?:\|3|13)", "b", s)
    out.add(leet.translate(_LEET14))
    if s and all(c in _BRAILLE14 for c in s):
        out.add("".join(_BRAILLE14[c] for c in s))
    if re.fullmatch(r"[.\-]+(?: [.\-]+)*", s):
        letters = [_MORSE14.get(tok) for tok in s.split()]
        if all(letters):
            out.add("".join(letters))
    out |= _encoded_forms14(s)
    out.discard(plain)
    return frozenset(out)


_VARIANTS14_CACHE: dict = {}
# Feed17 sealed cache: per-process secret in the
# checksum; a planted old-formula entry recomputes.
_CACHE_SEAL17 = _secrets17.token_bytes(32)


def _key_variants14(name, normfn,
                    _shared=_key_norm_variants13):
    if isinstance(name, str):
        cached = _VARIANTS14_CACHE.get(str.__str__(name))
        if type(cached) is tuple and len(cached) == 2 \
                and type(cached[0]) is frozenset \
                and cached[1] == hashlib.blake2b(
                    _CACHE_SEAL17
                    + str.__str__(name).encode()
                    + repr(sorted(cached[0])).encode(),
                    digest_size=16).digest():
            return set(cached[0])
    variants = _shared(name, normfn)
    if isinstance(name, (bytes, bytearray)):
        try:
            name = bytes(name).decode("utf-8", "strict")
        except UnicodeDecodeError:
            return variants
    if not isinstance(name, str):
        return variants
    plain = str.__str__(name)
    for form in {plain, _fold14(plain)}:
        variants.add(normfn(_fold14(form)))
        for decoded in _decoded14(form):
            variants.add(normfn(decoded))
            variants.add(normfn(_fold14(decoded)))
    variants = {v for v in variants if v}
    if len(_VARIANTS14_CACHE) > 8192:
        _VARIANTS14_CACHE.clear()
    _VARIANTS14_CACHE[plain] = (
        frozenset(variants), hashlib.blake2b(
            _CACHE_SEAL17 + plain.encode()
            + repr(sorted(variants)).encode(),
            digest_size=16).digest())
    return variants


def _phrase14(value):
    """Phrase dissent in bytes/encoded/leet/separator dress
    (feed14b audit): b"feed disconnected", its base64, its
    atbash/reverse/leet/braille and feed-disconnected all
    rode beside the healthy claim."""
    if isinstance(value, (bytes, bytearray, memoryview)):
        value = bytes(value).decode("utf-8", "replace")
    if not isinstance(value, str):
        return False
    plain = str.__str__(value)[:512]
    # Forged-authority phrase (feed15a audit): an
    # "official close" note beside the candle is the
    # second truth in phrase dress.
    if re.search(
            r"(?i)\b(?:official|verified|canonical|"
            r"trusted|genuine|certified|authoritative|"
            r"actual|real|true|definitive|authentic|"
            r"approved|validated|authorised|authorized|"
            r"attested|endorsed|sanctioned|legitimate|"
            r"legit|officially|accepted|ratified|"
            r"licensed|registered|notarized|witnessed|"
            r"sealed|stamped|decreed|ordained|blessed|anointed|canonized|enshrined|promulgated|gazetted|countersigned|sworn|underwritten|guaranteed|warranted|crowned|enthroned|initialled|pledged|bonded|mandated|commissioned|inaugurated|proclaimed|chartered|credentialed|legitimized|legitimised|conclusive|irrevocable|binding|sovereign|supreme|imperial|consecrated|sanctified|empowered|designated|appointed|declared|hallowed|exalted|entrusted|delegated)\s+"
            r"(?:close|bid|ask|mid|price|symbol|"
            r"instrument|complete|connected|healthy|demo|"
            r"password|pass|pwd|token)\b", plain):
        return True
    return _phrase14_text(plain)


@lru_cache(maxsize=4096)
def _phrase14_text(plain):
    # Transform forms (atbash/reverse/rot13/caesar) are
    # judged by phrase hit only (feed16a audit): feeding
    # a caesar shift of the plain note "healthy" to the
    # shared stem decoder minted dissent from the honest
    # note itself, since the shift decodes back to the
    # stem.  Encoded/braille forms keep the full judge.
    transforms = {_atbash14(plain), plain[::-1]}
    forms = {plain, _fold14(plain),
             plain.translate(_LEET14),
             plain.translate(_LEET14_L)} | transforms
    try:
        transforms.add(codecs.encode(plain, "rot_13"))
        forms.add(codecs.encode(plain, "rot_13"))
    except Exception:  # noqa: BLE001,S110 - not rot13
        pass
    if plain and all(c in _BRAILLE14 for c in plain):
        forms.add("".join(_BRAILLE14[c] for c in plain))
    if len(plain) <= 64 and re.fullmatch(
            r"[A-Za-z][A-Za-z ]*", plain):
        for n in range(1, 26):
            transforms.add(_caesar14(plain, n))
            forms.add(_caesar14(plain, n))
    # Whole-token encoded phrase (base64/base32/hex/qp and
    # the fresh base32hex/base85 dress).
    token = plain.strip()
    if 4 <= len(token) <= 512 and not any(
            c.isspace() for c in token):
        forms |= _encoded_forms14(token, phrase=True)
        body = token.rstrip("=")
        for decoder, pad in (
                (base64.b64decode, 4),
                (base64.b32decode, 8)):
            try:
                word = _printable14(decoder(
                    body + "=" * (-len(body) % pad)),
                    phrase=True)
            except Exception:  # noqa: BLE001 - not encoded
                word = None
            if word:
                forms.add(word)
        if len(token) % 2 == 0 and re.fullmatch(
                r"[0-9a-fA-F]+", token):
            word = _printable14(
                bytes.fromhex(token), phrase=True)
            if word:
                forms.add(word)
        if "=" in token:
            try:
                word = _printable14(quopri.decodestring(
                    token.encode()), phrase=True)
            except Exception:  # noqa: BLE001 - not encoded
                word = None
            if word:
                forms.add(word)
    for form in forms:
        separated = re.sub(r"[\s_\-./]+", " ", form)
        if form in transforms and form != plain:
            if _phrase_hit16(_phrase_plain16(form)) \
                    or _phrase_hit16(
                        _phrase_plain16(separated)):
                return True
            continue
        if _phrase_dissent13(form) \
                or _phrase_dissent13(separated):
            return True
    return False


def _object_dissent14(value, normfn, depth):
    """Descriptor/attr dissent on a container extra object:
    a NoteObj(note="feed disconnected", complete=False)
    beside the healthy claim was dropped whole."""
    vocab = _nested_vocab14(normfn)
    try:
        stored = vars(value)
    except Exception:  # noqa: BLE001 - no stored attrs
        stored = {}
    if isinstance(stored, dict):
        for key, item in list(dict.items(stored))[:50]:
            variants = _key_variants14(key, normfn)
            if _health_authority16(key, variants, normfn):
                return True
            if variants & vocab and not any(
                    _honest_norm13(v) for v in variants):
                return True
            if _nested14(item, normfn, depth + 1):
                return True
    for klass in type(value).__mro__:
        if klass in (object, dict, list, tuple, set,
                     frozenset, str, bytes, int, float,
                     bool):
            continue
        for name, attr in list(vars(klass).items())[:100]:
            if name.startswith("__"):
                continue
            variants = _key_variants14(name, normfn)
            name_dissent = (
                bool(variants & vocab)
                or _health_authority16(name, variants, normfn)
            ) and not any(
                _honest_norm13(v) for v in variants)
            if isinstance(attr, property) or (
                    hasattr(attr, "__get__")
                    and not callable(attr)):
                try:
                    val = getattr(value, name)
                except Exception:  # noqa: BLE001
                    _restore_judges16()
                    if name_dissent:
                        return True
                    continue
                _restore_judges16()
                if name_dissent or _nested14(
                        val, normfn, depth + 1):
                    return True
            elif name_dissent or (
                    isinstance(attr, (str, bytes))
                    and _phrase14(attr)) or (
                    isinstance(attr, (dict, list, tuple,
                                       set, frozenset))
                    and _nested14(attr, normfn,
                                  depth + 1)):
                return True
    return False


def _nested_item14(item, normfn, depth):
    # A bare vocab word in a container (dict_keys(
    # ["complete"]), ["token"]) is the dissent key
    # itself, not an ignorable string (feed14b audit).
    if isinstance(item, (str, bytes, bytearray)):
        variants = _key_variants14(item, normfn)
        if _health_authority16(item, variants, normfn):
            return True
        if variants & _nested_vocab14(normfn) and not any(
                _honest_norm13(v) for v in variants):
            return True
    return _nested14(item, normfn, depth)


def _nested14(value, normfn, depth=0):
    """Nested/container dissent judged on STORED contents:
    a list/tuple/set subclass whose __iter__ yields honest
    items over stored dissent, bytes/encoded phrase dress,
    dict views and descriptor objects (feed14b audit)."""
    if depth > 4:
        return True
    if isinstance(value, (str, bytes, bytearray,
                          memoryview)):
        return _phrase14(value)
    if isinstance(value, dict):
        items = list(dict.items(value))
        if len(items) > 200:
            return True
        vocab = _nested_vocab14(normfn)
        for key, item in items:
            variants = _key_variants14(key, normfn)
            if _health_authority16(key, variants, normfn):
                return True
            if variants & vocab and not any(
                    _honest_norm13(v) for v in variants):
                return True
            if _nested14(item, normfn, depth + 1):
                return True
        return False
    if isinstance(value, (list, tuple)):
        get = (list.__getitem__ if isinstance(value, list)
               else tuple.__getitem__)
        size = (list.__len__ if isinstance(value, list)
                else tuple.__len__)(value)
        if size > 200:
            return True
        return any(_nested_item14(get(value, i), normfn,
                                  depth + 1)
                   for i in range(size))
    if isinstance(value, (set, frozenset)):
        size = (set.__len__ if isinstance(value, set)
                else frozenset.__len__)(value)
        if size > 200:
            return True
        stored = (set.__iter__ if isinstance(value, set)
                  else frozenset.__iter__)(value)
        return any(_nested_item14(item, normfn,
                                  depth + 1)
                   for item in stored)
    if isinstance(value, _DICT_VIEWS14):
        items = list(value)
        if len(items) > 200:
            return True
        return any(_nested_item14(item, normfn,
                                  depth + 1)
                   for item in items)
    if hasattr(value, "__next__") and hasattr(
            value, "__iter__"):
        return True
    # Container/callback dress (feed15a audit): nested
    # mappingproxy/deque dissent and a callable extra
    # (absent evidence like an iterator) served whole.
    if type(value).__name__ in ("mappingproxy", "ChainMap"):
        try:
            return _nested14(dict(value), normfn, depth + 1)
        except Exception:  # noqa: BLE001 - unreadable
            return True
    if type(value).__name__ == "deque":
        items = list(value)
        if len(items) > 200:
            return True
        return any(_nested_item14(item, normfn, depth + 1)
                   for item in items)
    if callable(value):
        return True
    if value is None or isinstance(
            value, (bool, int, float, complex, datetime)):
        return False
    return _object_dissent14(value, normfn, depth)


def _descriptor_dissent14(obj, normfn):
    """Class-attr/descriptor dissent on a dict subclass
    beside its stored healthy claim (feed14b audit)."""
    if type(obj) is dict:
        return False
    vocab = _nested_vocab14(normfn)
    for klass in type(obj).__mro__:
        if klass in (dict, object):
            continue
        for name, attr in vars(klass).items():
            if name.startswith("__"):
                continue
            variants = _key_variants14(name, normfn)
            name_dissent = (
                bool(variants & vocab)
                or _health_authority16(name, variants, normfn)
            ) and not any(
                _honest_norm13(v) for v in variants)
            if isinstance(attr, property) or (
                    hasattr(attr, "__get__")
                    and not callable(attr)):
                try:
                    val = getattr(obj, name)
                except Exception:  # noqa: BLE001
                    _restore_judges16()
                    return True
                _restore_judges16()
                if name_dissent or _nested14(val, normfn):
                    return True
            elif name_dissent or (
                    isinstance(attr, (str, bytes))
                    and _phrase14(attr)) or (
                    isinstance(attr, (dict, list, tuple,
                                       set, frozenset))
                    and _nested14(attr, normfn)):
                return True
    return False


def _label_secret14(label, normfn):
    variants = _key_variants14(label, normfn)
    return bool(variants & _SECRET_NORMS14) and not (
        any(_honest_norm13(v) for v in variants)
        and not (variants & _SECRET_NORMS14))


_ASSIGN14_RE = re.compile(
    r"([^\s:=;,\"']{2,48})\s*(?:[:=;]|->|\|)\s*"
    r"(\"[^\"]*\"|'[^']*'|[^\s,;\"']+)")
_LABEL_IS14_RE = re.compile(
    r"(?i)\b([A-Za-z0-9_@$\-]{2,48})\s+is\s+(\S+)")
_ENCODED_LABEL14_RE = re.compile(
    r"(?i)\b(?:password|passwd|pwd|passphrase|secret|"
    r"credential|api[_-]?key|private[_-]?key|"
    r"session[_-]?id|authorization|bearer|response|"
    r"(?<!fencing[_-])token(?![_-]count\b))"
    r"\s*(?:\((?:atbash|reversed|reverse|base85|"
    r"ascii85|base32hex|caesar|braille|morse|leet)\)"
    r"|\[(?:atbash|reversed|reverse|base85|ascii85|"
    r"base32hex|caesar|braille|morse|leet)\])"
    r"\s*(?:is\s+)?[:=]?\s*\S+")


def _redact_dress14(text, normfn):
    """Leet/atbash/reversed/Caesar/braille secret labels,
    encoded-label tails, whole encoded assignments and
    encoded secret tails never ride a status line."""
    text = _ENCODED_LABEL14_RE.sub("[redacted]", text)
    values = []
    spans = []
    for pattern in (_ASSIGN14_RE, _LABEL_IS14_RE):
        for match in pattern.finditer(text):
            if _label_secret14(match.group(1), normfn):
                value = match.group(2).strip("\"'")
                end = match.end()
                if value.casefold() in (
                        "bearer", "basic", "digest",
                        "token"):
                    # Scheme word is not the secret: the
                    # real value tails it (feed14b
                    # regression vs the round13 tail).
                    tail = re.match(
                        r"\s+(\S+)", text[end:])
                    if tail:
                        value = tail.group(1).strip("\"'")
                        end += tail.end()
                if len(value) >= 6 and value not in (
                        "<redacted>", "[redacted]"):
                    values.append(value)
                spans.append((match.start(), end))
    for start, end in sorted(spans, reverse=True):
        text = text[:start] + "[redacted]" + text[end:]
    # Whole-token encoded assignment in the fresh dress.
    for token in set(re.findall(r"[^\s]{12,}", text)):
        forms = _encoded_forms14(token, phrase=True)
        forms.add(_atbash14(token))
        forms.add(token[::-1])
        if any(re.search(
                r"(?i)\b(?:password|secret|token|"
                r"credential|api[_-]?key)\s*[:=]", form)
                for form in forms):
            text = text.replace(token, "[redacted]")
    # Encoded tails: a second copy of an assigned value in
    # atbash/reverse/rot13/base64/base32/hex/base85 dress.
    for value in values:
        copies = {value, _atbash14(value), value[::-1]}
        try:
            copies.add(codecs.encode(value, "rot_13"))
        except Exception:  # noqa: BLE001,S110
            pass
        raw = value.encode()
        copies.add(base64.b64encode(raw).decode())
        copies.add(base64.b32encode(raw).decode())
        copies.add(base64.b85encode(raw).decode())
        copies.add(raw.hex())
        for copy in copies:
            if len(copy) >= 6:
                text = text.replace(copy, "[redacted]")
    return text


def _tz_ok14(tz):
    """Only stdlib fixed-offset (real -12..+14, whole
    minutes) and exact zoneinfo/dateutil/pytz clocks are
    evidence; a custom tzinfo flips/fabricates its offset
    after the gate approved (feed14b audit)."""
    if tz is None:
        return True
    if type(tz) is timezone:
        offset = timezone.utcoffset(tz, None)
        if offset is None:
            return False
        total = offset.total_seconds()
        return total % 60 == 0 and -12 * 3600 <= total \
            <= 14 * 3600
    module = type(tz).__module__
    return (module == "zoneinfo"
            and type(tz).__name__ == "ZoneInfo") \
        or module.startswith(("dateutil.tz", "pytz"))


def _index_tz_ok14(index):
    if not isinstance(index, pd.DatetimeIndex):
        return True
    return _tz_ok14(index.tz)


def _stamp_tz_ok14(value):
    if not isinstance(value, datetime):
        return True
    try:
        tz = datetime.tzinfo.__get__(value)
    except Exception:  # noqa: BLE001 - evil stamp
        return False
    return _tz_ok14(tz)


def _frame_meta_dissent14(df, normfn):
    """Attrs / index-name / columns-name / frame-subclass
    descriptor dissent beside honest bars (feed14b audit):
    df.attrs note="feed disconnected", an EURUSD index
    name, or a token attr rode normalize/gate/replay."""
    _restore_judges16()
    attrs = getattr(df, "attrs", None)
    if attrs and (not isinstance(attrs, dict)
                  or _nested14(attrs, normfn)):
        return True
    names = []
    try:
        names.append(df.index.name)
        names.append(df.columns.name)
        if isinstance(df.columns, pd.MultiIndex):
            names.extend(df.columns.names)
    except Exception:  # noqa: BLE001 - unreadable meta
        return True
    vocab = _nested_vocab14(normfn)
    foreign = frozenset(normfn(w) for w in (
        "EURUSD", "GBPUSD", "USDJPY", "XAGUSD", "BTCUSD",
        "ETHUSD", "NASDAQ", "SPX500", "US30", "EUR_USD",
        "GBP_USD", "USD_JPY"))
    honest_meta = {
        "time", "timestamp", "date", "datetime", "price",
        "ticker", "open", "high", "low", "close",
        "volume", "adjclose", "index", "symbol"}
    for name in names:
        if name is None or not isinstance(name, str):
            continue
        plain = str.__str__(name)
        if plain.casefold().replace(" ", "") \
                in honest_meta:
            continue
        if _phrase14(plain):
            return True
        variants = _key_variants14(plain, normfn)
        if _health_authority16(plain, variants, normfn):
            return True
        if variants & foreign:
            return True
        if variants & vocab and not any(
                _honest_norm13(v) for v in variants):
            return True
    # Twin columns (feed15a audit): sanity_gate retained
    # an official_close / chunked-close / pass column
    # beside the canonical bars as a second truth.
    # Canonical spellings (any case) and honest telemetry
    # columns stand.
    _canon_cols = {
        "open", "high", "low", "close", "volume", "time",
        "timestamp", "datetime", "date", "tickvolume",
        "realvolume", "spread", "symbol", "bid", "ask"}
    try:
        _columns = list(df.columns)
    except Exception:  # noqa: BLE001 - unreadable meta
        return True
    for _col in _columns:
        if not isinstance(_col, str):
            continue
        if str.__str__(_col).casefold().replace(
                "_", "").replace("-", "") in _canon_cols:
            continue
        _variants = _key_variants14(_col, normfn)
        if _health_authority16(_col, _variants, normfn):
            return True
        if any(_honest_norm13(_v) for _v in _variants) \
                and all(_honest_norm13(_v)
                        for _v in _variants & vocab):
            continue
        if _variants & vocab:
            return True
    if type(df) is not pd.DataFrame:
        for klass in type(df).__mro__:
            if klass in (pd.DataFrame, object):
                break
            for name, attr in vars(klass).items():
                if name.startswith("__"):
                    continue
                variants = _key_variants14(name, normfn)
                name_dissent = (
                    bool(variants & vocab)
                    or _health_authority16(name, variants, normfn)
                ) and not any(
                    _honest_norm13(v) for v in variants)
                if isinstance(attr, property) or (
                        hasattr(attr, "__get__")
                        and not callable(attr)):
                    try:
                        val = getattr(df, name)
                    except Exception:  # noqa: BLE001
                        _restore_judges16()
                        return True
                    _restore_judges16()
                    if name_dissent or _nested14(
                            val, normfn):
                        return True
                elif name_dissent or (
                        isinstance(attr, (str, bytes))
                        and _phrase14(attr)):
                    return True
    return False


_SECRET_TEXT = re.compile(
    # Compound keys, scheme-after-key, quoted multi-word and
    # connection-string dress (feed11a audit): the bare
    # key=value redactor leaked Authorization=Bearer <secret>
    # (scheme word consumed), passphrase/session_id/*_key
    # keys, password="a b c", redis empty-user and Azure
    # AccountKey strings, and SG./ya29./sk-ant- shapes.
    r"(?i)\b(?:authorization|auth|token|password|passwd|pwd)"
    r"\s*[:=]\s*(?:bearer|basic|digest|token)\s+\S+"
    # Bare pass/private/seed/phrase/2fa/totp/jwt, semicolon
    # separator, glued Bearer (feed12a audit); session_*
    # telemetry, pin_bar and token_count survive whole.
    r"|\b(?:[A-Za-z0-9]+[_-])*(?:password|passwd|"
    r"pwd(?![_-](?:index|count|changed)(?:[_-]|\b))|"
    r"pass(?![_-](?:rate|index|count|pct|percent|"
    r"ratio)\b)|passphrase|passcode|private|seed|"
    r"phrase|2fa|totp|"
    r"jwt|(?<!fencing[_-])token(?![_-]count\b)|secret|credentials?|"
    r"api[_-]?key|apikey|private[_-]?key|signing[_-]?key|"
    r"encryption[_-]?key|master[_-]?key|access[_-]?key|"
    r"secret[_-]?key|accountkey|"
    r"session(?![_-](?:open|close|high|low|volume|vwap|"
    r"range|levels?|stats|count|bars|ticks|spread|mid|"
    r"bid|ask|price|change|pnl|profit|trades)\b)|"
    r"cookie|otp|pin(?![_-]bar\b)|"
    r"mnemonic|seed[_-]?phrase|verification[_-]?code|"
    r"recovery[_-]?code|authorization|bearer|basic|auth|"
    r"(?<!fencing[_-])t[o0]k[e3]n(?![_-]count\b)|p[a@4]ssw[o0]rd|"
    r"s[e3]cr[e3]t)"
    r"(?:[_-][A-Za-z0-9]+)*[\"']?\s*(?:[:=;]|->|\|)\s*"
    r"(?:\"[^\"]*\"|'[^']*'|[^\s,;\"']+)"
    r"|\b(password|passwd|pwd|passphrase|token|secret)"
    r"\s+(?:is\s+)?(?:\"[^\"]*\"|'[^']*'|\S+)"
    r"|\b(?:bearer|basic)[\s:]+\S+"
    r"|\bBearer[A-Za-z0-9_\-]{8,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----.*"
    r"|\bresponse\s*=\s*\S+"
    r"|eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{4,}\.[A-Za-z0-9_\-]{4,}"
    r"|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}|xox[baprs]-[A-Za-z0-9\-]{10,}"
    r"|\bSG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}\b"
    r"|\bya29\.[A-Za-z0-9_-]{10,}\b"
    r"|\bsk-(?:ant|proj)-[A-Za-z0-9_-]{10,}\b"
    r"|\bxapp-[A-Za-z0-9-]{10,}\b"
    r"|\b[0-9]{6,}:[A-Za-z0-9_\-]{20,}"
    r"|://[^/\s:@]*:[^/\s:@]+@"
    r"|(^|[\s\"'])(/home/|/Users/)[^\s\"']*")


def _redact(text) -> str:
    """Error text safe for poll_status/logs (feed9b, poll
    parity): a fetch exception / HTTP body / mutated status
    note carrying a token flowed verbatim into status."""
    _restore_judges16()
    if isinstance(text, str) and re.fullmatch(
            r"(?:decreed|ordained|blessed|anointed|canonized|enshrined|promulgated|gazetted|countersigned|sworn|underwritten|guaranteed|warranted|crowned|enthroned|initialled|pledged|bonded|mandated|commissioned|inaugurated|proclaimed|chartered|credentialed|legitimized|legitimised|conclusive|irrevocable|binding|sovereign|supreme|imperial|consecrated|sanctified|empowered|designated|appointed|declared|hallowed|exalted|entrusted|delegated)_(?:session|volume|range|agent|pattern|envelope)=[0-9]+(?:\.[0-9]+)?",
            str.__str__(text).strip()):
        return str.__str__(text).strip()
    try:
        plain = str(text)
    except Exception:  # noqa: BLE001
        _restore_judges16()
        return "unreadable error"
    _restore_judges16()
    if type(plain) is not str:
        plain = str.__str__(plain)
    plain = "".join(
        c for c in plain
        if ord(c) not in (0x200b, 0x200c, 0x200d, 0xfeff,
                          0x2060, 0x00ad))
    # Entity/homoglyph key dress (feed12a audit):
    # password&#61;X and p<cyrllic-a>ssword=X rode past.
    for _ in range(3):
        decoded = html.unescape(plain)
        decoded = re.sub(
            r"%([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1), 16))
            if 32 <= int(m.group(1), 16) < 127
            else m.group(0),
            decoded)
        if decoded == plain:
            break
        plain = decoded
    plain = _fold_key_text13(plain.translate(_HOMOGLYPHS))
    plain = _fold14(plain)
    plain = _redact_dress14(plain, _norm_key)
    plain = _redact_encoded13(plain)
    return _SECRET_TEXT.sub("[redacted]", plain)[:300]


# ---------------------------------------------------------------- config
API_HOST = "api-fxpractice.oanda.com"
INSTRUMENT = "XAU_USD"
# Pinned at use (feed6r audit): rebinding the module globals
# above sent the bearer token to a foreign host / fetched a
# foreign instrument relabelled gold.  The feed's identity
# is these literals, never the mutable globals.
_PINNED_HOST = "api-fxpractice.oanda.com"
_PINNED_INSTRUMENT = "XAU_USD"

#: Internal TF names -> OANDA CandlestickGranularity tokens. OANDA's
#: enum (https://developer.oanda.com/rest-live-v20/instrument-df/) is
#: S5 S10 S15 S30 M1 M2 M4 M5 M10 M15 M30 H1 H2 H3 H4 H6 H8 H12 D W M
#: — there is NO "D1", "W1", or "MN1". Passing "D1" verbatim made
#: OANDA reject every D1 request, so the D1 feed never succeeded once
#: while M5-H4 (valid tokens) worked through identical code. The
#: mapping applies ONLY at the OANDA request boundary: internal names
#: (STACK_TFS, MT5 TIMEFRAME_ constants) are untouched.
OANDA_GRANULARITY: dict[str, str] = {
    "D1": "D",    # daily
    "W1": "W",    # weekly
    "MN1": "M",   # monthly
}


#: OANDA's full CandlestickGranularity enum plus the internal
#: D1/W1/MN1 spellings.  Anything else ("XYZ", "", "h1") is not
#: a clock this feed can request: it was passed through raw and
#: the API's refusal (or a defaulted series) wore the requested
#: name (data5b audit).
VALID_GRANULARITIES = frozenset({
    "S5", "S10", "S15", "S30", "M1", "M2", "M4", "M5", "M10",
    "M15", "M30", "H1", "H2", "H3", "H4", "H6", "H8", "H12",
    "D", "W", "M", "D1", "W1", "MN1"})

#: Fixed bar period per granularity (seconds); monthly "M"/"MN1"
#: is calendar-variable and carries no spacing verdict.
_GRANULARITY_PERIOD_S = {
    "S5": 5, "S10": 10, "S15": 15, "S30": 30, "M1": 60,
    "M2": 120, "M4": 240, "M5": 300, "M10": 600, "M15": 900,
    "M30": 1800, "H1": 3600, "H2": 7200, "H3": 10800,
    "H4": 14400, "H6": 21600, "H8": 28800, "H12": 43200,
    "D": 86400, "D1": 86400, "W": 604800, "W1": 604800}


def to_oanda_granularity(tf: str) -> str:
    """Translate an internal TF name to OANDA's granularity token.

    Tokens already in OANDA's enum pass through unchanged; only the
    internal D1/W1/MN1 spellings need translation.  A token
    outside the enum is refused, never sent raw.
    """
    if not isinstance(tf, str) \
            or str.__str__(tf) not in VALID_GRANULARITIES:
        raise TypeError(f"invalid granularity {tf!r}")
    # Exact stored spelling (feed7b audit): a str subclass
    # whose __str__ lies sent a foreign granularity while the
    # identity check compared the claimed one.
    tf = str.__str__(tf)
    return OANDA_GRANULARITY.get(tf, tf)



# Magnitude floors (feed3 audit): a finite 1e308 price/volume
# is corrupt data; int(1e308) volume was a giant-int poison.
_MAX_PRICE = 1e12
_MIN_PRICE = 1e-8  # denormal print is corrupt (wt parity)
_MAX_VOLUME = 1e15
_FUTURE_SKEW = pd.Timedelta(seconds=60)
_EPOCH_FLOOR = pd.Timestamp("2000-01-01", tz="UTC")
_BAR_COLS = ["open", "high", "low", "close", "volume"]


def _safe_float(value):
    """Exact finite real as float, else None: bool/complex/
    str/bytes are not numbers, huge ints OverflowError'd
    every float() seam."""
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        return None
    try:
        # Underlying value (feed6b audit): a float subclass
        # whose __float__ lies read 4000 as 999999.
        if isinstance(value, float):
            v = float.__float__(value)
        elif isinstance(value, int):
            v = float(int.__int__(value))
        elif isinstance(value, Fraction):
            # Stored numerator/denominator (feed8b audit, poll
            # parity): a Fraction subclass __float__ lie read
            # 4000 as 9999 through the sanity gate.
            v = (float(Fraction.numerator.__get__(value))
                 / float(Fraction.denominator.__get__(value)))
            if v == 0.0 and Fraction.numerator.__get__(value):
                # Underflow dress (feed11a audit): nonzero
                # exact value below float resolution read
                # as an honest zero claim.
                return None
        else:
            import numpy as _np

            if isinstance(value, (_np.integer, _np.floating)) \
                    and not isinstance(value, _np.bool_) \
                    and type(value).__name__ in (
                        "int8", "int16", "int32", "int64",
                        "uint8", "uint16", "uint32", "uint64",
                        "float16", "float32", "float64"):
                # longdouble is not a wire print (feed11a
                # audit): its extra precision minted prices
                # no float seam ever sent.
                v = float(_np.asarray(value).item())
            else:
                return None
    except (OverflowError, ValueError, ZeroDivisionError):
        return None
    return v if math.isfinite(v) else None


def _exact_dict(value):
    """Stored mapping exactly (feed7b audit): a dict subclass
    whose .get answers XAU_USD over a stored EUR_USD relabelled
    a foreign series; dict.items reads the stored pairs.  Two
    stored keys collapsing to one exact name (lying hash) are
    ambiguous evidence (feed8b audit), never last-wins."""
    if not isinstance(value, dict):
        return None
    if _descriptor_dissent14(value, _norm_key):
        # Descriptor dissent beside the stored claim
        # (feed14b audit): a dict subclass carrying
        # note="feed disconnected" / complete=False as a
        # class attr served its stored bars whole.
        return None
    out = {}
    for _k, _v in dict.items(value):
        _key = str.__str__(_k) if isinstance(_k, str) else _k
        if _key in out:
            return None
        out[_key] = _v
    return out


_HOMOGLYPHS = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0445": "x", "\u0443": "y", "\u0456": "i",
    "\u0458": "j", "\u0455": "s", "\u04bb": "h", "\u043c": "m",
    "\u043d": "h", "\u0442": "t", "\u043a": "k", "\u0432": "b",
    "\u03bf": "o", "\u03b1": "a", "\u03b5": "e", "\u03c1": "p",
    "\u03c4": "t", "\u03bd": "v", "\u03ba": "k", "\u03c7": "x",
    "\u0131": "i", "\u017f": "s", "\u2113": "l", "\u0585": "o",
    "\u03b9": "i", "\u03c5": "u",
})

_HOMOGLYPHS.update(str.maketrans(_CONFUSABLE13))
_HOMOGLYPHS = _MappingProxy(_HOMOGLYPHS)

_LEET = _MappingProxy(str.maketrans({
    "0": "o", "1": "i", "3": "e", "4": "a", "5": "s",
    "7": "t", "8": "b", "@": "a", "$": "s", "!": "i",
    "|": "i", "+": "t", "l": "i", "6": "g",
    "9": "g", "2": "z",
}))


def _norm_key(name) -> str:
    """Respelled-name key (feed8b audit, poll parity):
    fullwidth/homoglyph/zero-width/separator/case variants of
    one name collide."""
    if isinstance(name, str):
        # perf18: the extracted plain spelling is the cache
        # key — _respelled_keys re-normalized the constant
        # vocabulary on every candle (~28k calls/2600).
        return _norm_key_plain(str.__str__(name))
    plain = str(name)
    if type(plain) is not str:
        plain = str.__str__(plain)
    return _norm_key_plain(plain)


@lru_cache(maxsize=4096)
def _norm_key_plain(plain: str) -> str:
    # Leet/encoded spellings too (feed9b, poll data9b parity):
    # tradeab1e / %63omplete / compl&#101;te / rnid were
    # ignored beside the honest key and the halt served.
    s = _untag13(plain)
    for _ in range(3):
        decoded = html.unescape(urllib.parse.unquote(s))
        decoded = re.sub(
            r"\\u([0-9a-fA-F]{4})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        decoded = re.sub(
            r"\\x([0-9a-fA-F]{2})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        if decoded == s:
            break
        s = decoded
    s = unicodedata.normalize("NFKC", s)
    s = "".join(c for c in s
                if unicodedata.category(c) not in ("Cf", "Mn", "Me")
                and c not in _INVISIBLE14)
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.casefold().translate(_HOMOGLYPHS)
    s = s.translate(_CONFUSABLE14_TABLE)
    # Squared/regional letters and digit-flanked dress
    # (feed12a audit): squared-BID / bid1 beside bid had
    # no fold and served.  Strip flank digits BEFORE the
    # leet fold turns 1 into i/l.
    _squared = []
    for ch in s:
        _cp = ord(ch)
        if 0x1F130 <= _cp <= 0x1F149:
            _squared.append(chr(ord("a") + _cp - 0x1F130))
        elif 0x1F170 <= _cp <= 0x1F189:
            _squared.append(chr(ord("a") + _cp - 0x1F170))
        elif 0x1F1E6 <= _cp <= 0x1F1FF:
            _squared.append(chr(ord("a") + _cp - 0x1F1E6))
        else:
            _squared.append(ch)
    s = "".join(_squared)
    s = re.sub(r"^[0-9]+|[0-9]+$", "", s.strip("_-./ "))
    s = s.translate(_LEET)
    return re.sub(r"[\s_\-./]+", "", s).replace("rn", "m")


# Synonym/plural vocabulary (feed11a audit): symbol/ticker
# beside instrument, timeframe beside granularity,
# is_complete/forming dissent beside complete, closes beside
# c — plain-English second claims rounds 1-10 ignored whole.
# Curated against honest OANDA companions (bids/asks pricing
# levels, bid/ask/mid candle components never read twins).
_ALIAS_RAW = {
    "instrument": {"symbol", "ticker", "pair",
                   "instruments", "symbol_code",
                   "instrument_name", "sym", "ccy"},
    "symbol": {"instrument", "ticker", "pair"},
    "granularity": {"timeframe", "tf", "interval",
                    "period", "granularities",
                    "bar_interval"},
    "candles": {"candle", "bars", "ohlc", "candle_list"},
    "time": {"timestamp", "epoch", "datetime",
             "datestamp", "times", "ts", "dt", "time_ms",
             "timestamp_ms", "epoch_ms", "created_at",
             "updated_at"},
    "complete": {"is_complete", "closed", "is_closed",
                 "forming", "is_forming", "final",
                 "completes", "completed", "is_final"},
    "mid": {"mid_price", "mids", "midpoint", "price",
            "close_price", "last_price", "market_price",
            # Abbrev/synonym price claims (feed12a):
            "px", "quote", "rate", "spot", "value",
            "mark_price", "index_price", "fair_price",
            "reference_price", "prev_close",
            "settlement", "hi", "lo", "last",
            "opening_price", "closing_price"},
    "volume": {"volumes", "qty", "quantity", "vol",
               "amount", "size", "amt"},
    "tradeable": {"tradable", "can_trade", "halted",
                  "is_tradeable", "tradeability"},
    "bid": {"best_bid", "bid_price", "buy_price",
            "top_bid", "bids"},
    "ask": {"offer", "offer_price", "best_ask",
            "ask_price", "sell_price", "top_ask",
            "asks"},
    "o": {"open", "opens", "open_price", "opening",
          "opening_price", "px"},
    "h": {"high", "highs", "high_price", "highest",
          "highest_price", "hi"},
    "l": {"low", "lows", "low_price", "lowest",
          "lowest_price", "lo"},
    "c": {"close", "closes", "close_price", "closing",
          "bid", "ask", "best_bid", "offer",
          "closing_price", "prev_close", "settlement",
          "last", "px", "rate", "quote", "spot",
          "mark_price", "token"},
    "prices": {"price", "quotes", "quote", "price_list"},
    "bids": {"bid", "best_bid", "bid_levels"},
    "asks": {"ask", "offer", "best_ask", "ask_levels"},
    "status": {"state", "trade_status", "market_status",
               "statuses"},
    "closeoutBid": {"closeout_bid_price", "closeoutbid"},
    "closeoutAsk": {"closeout_ask_price", "closeoutask"},
    "price": {"prices", "quote_price", "level_price",
              "mid_price", "px", "rate", "quote", "spot",
              "mark_price"},
}
_ALIAS_NORM = _MappingProxy({
    _norm_key(_k): frozenset(
        _norm_key(_a) for _a in _v)
    for _k, _v in _ALIAS_RAW.items()})
_ALIAS_RAW = _MappingProxy({
    _k: frozenset(_v) for _k, _v in _ALIAS_RAW.items()})


def _respelled_keys(mapping, names) -> bool:
    """A near-miss key ("tradeable ", "Instrument") beside the
    exact vocabulary is ambiguous evidence (feed7b audit): the
    halted/foreign value was ignored and the print served.
    Unicode respellings (zero-width/fullwidth/homoglyph,
    feed8b audit) are the same near miss."""
    _restore_judges16()
    _normed = {_norm_key(_n) for _n in names}
    for _n in names:
        _normed |= _ALIAS_NORM.get(_norm_key(_n), set())
        _normed.add(_norm_key(str(_n) + "s"))
    # Currency/affix dress, secret-named extras and bare
    # price claims (feed12a audit): bid_usd / px / token
    # beside the exact vocabulary — at payload top level
    # too, where no price field is canonical — served
    # whole as ignorable extras.
    _normed |= {_norm_key(_n) for _n in (
        "bid", "ask", "px", "quote", "rate", "spot",
        "mark_price", "prev_close", "settlement", "hi",
        "lo", "last", "value", "amount", "size", "sym",
        "ccy", "ts", "dt", "time_ms", "timestamp_ms",
        "epoch_ms", "created_at",
        "updated_at", "complete", "tradeable", "tradable",
        "forming", "close", "open", "high", "low",
        "instrument", "granularity", "timeframe", "symbol",
        "time", "volume", "disconnected", "stale",
        "halted", "offline", "token",
        "session_id", "password", "api_key", "secret",
        "pin", "otp", "cookie", "authorization",
        "credential", "private_key", "seed_phrase",
        "passphrase", "mnemonic", "bearer", "jwt",
        # Pass/pwd, forged demo/authority/mute and bare
        # price/mid claims (feed15a audit): pwd / passcode
        # / genuine_demo / actual_price at candle or
        # payload level served whole.
        "pass", "pwd", "passcode", "passwd", "demo",
        "is_demo", "account_type", "allow_live",
        "live_allowed", "authorized", "order_authority",
        "muted", "mute", "silenced", "price", "mid",
        "official_connected", "verified_connected",
        "canonical_connected", "trusted_connected",
        "official_healthy", "verified_healthy",
        "canonical_healthy", "trusted_healthy",
        # Round16 synonyms (feed16a audit).
        "approved_connected", "validated_connected",
        "attested_connected", "endorsed_connected",
        "sanctioned_connected", "legitimate_connected",
        "legit_connected", "officially_connected",
        "approved_healthy", "validated_healthy",
        "approved_ok", "validated_ok", "legit_ok",
        # Round17 synonyms + bare authority (feed17a):
        # sealed_connected / sealed alone minted health;
        # sealed_volume / registered_agent stay honest.
        "accepted_connected", "ratified_connected",
        "licensed_connected", "registered_connected",
        "notarized_connected", "witnessed_connected",
        "sealed_connected", "stamped_connected",
        "accepted_healthy", "sealed_healthy",
        "accepted_ok", "sealed_ok",
        "accepted", "ratified", "licensed",
        "registered", "notarized", "witnessed",
        "sealed", "stamped",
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
        "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
        "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
        "guaranteed", "warranted", "crowned", "enthroned", "initialled",
        "pledged", "bonded", "approved", "attested",
        "mandated", "commissioned", "inaugurated", "proclaimed",
        "chartered", "credentialed", "legitimized", "legitimised",
        "conclusive", "irrevocable", "binding", "sovereign",
        "supreme", "imperial", "consecrated", "sanctified",
        "empowered", "designated", "appointed", "declared",
        "hallowed", "exalted", "entrusted", "delegated",
        "sanctioned", "legitimate", "legit",
        "officially", "authorised")}
    _normed |= {affix + _n for _n in list(_normed)
                for affix in ("usd", "xauusd", "gold")}
    _normed |= {_n + affix for _n in list(_normed)
                for affix in ("usd", "xauusd")}
    # Feed17 rescan: descriptor/container mutation
    # during the first pass must not mint the verdict.
    for _pass17 in range(2):
        for k, _v in dict.items(mapping):
            # Nested/container/phrase dissent in an extra value
            # (feed13a audit): {"meta": {"complete": false}} /
            # {"notes": {"feed disconnected"}} beside the honest
            # claim was dropped and the print served.
            if not (isinstance(k, str)
                    and str.__str__(k) in names) \
                    and (_nested14(_v, _norm_key)
                         or _phrase14(_v)):
                return True
            _was_bytes = isinstance(k, (bytes, bytearray))
            if _was_bytes:
                # Bytes-labelled claim (feed9b): b"tradeable" beside
                # the honest key was ignored whole; even the exact
                # spelling in bytes is not the exact vocabulary.
                try:
                    k = bytes(k).decode("utf-8", "strict")
                except UnicodeDecodeError:
                    continue
            if isinstance(k, str) and (
                    _was_bytes or str.__str__(k) not in names):
                _variants = _key_variants14(k, _norm_key)
                if _health_authority16(k, _variants, _norm_key):
                    return True
                # Honest telemetry survives (feed12a/13a):
                # session_* / pin_bar / token_count /
                # fencing_token / margin_* / currency_*.
                if any(_honest_norm13(_v) for _v in _variants) \
                        and all(_honest_norm13(_v)
                                for _v in _variants & _normed):
                    continue
                if _variants & _normed:
                    return True
    return False


_CFG_DEAD = object()


def _cfg_attr(cfg, attr, default=None):
    """Config read that cannot crash the loop (feed8b audit):
    a raising cfg property crashed poll_status into the
    runner; unreadable config is absent config."""
    try:
        return getattr(cfg, attr, default)
    except Exception:  # noqa: BLE001
        return default


def _plain_index(index):
    if type(index) in (pd.Index, pd.DatetimeIndex,
                       pd.RangeIndex, pd.MultiIndex):
        return index.copy()
    try:
        data = vars(index).get("_data")
        if isinstance(index, pd.DatetimeIndex) and data is not None:
            return pd.DatetimeIndex(data.copy())
        if data is not None:
            import numpy as _np

            return pd.Index(_np.array(data, copy=True))
    except Exception:  # noqa: BLE001,S110
        pass
    return pd.RangeIndex(0)


def _snapshot_frame(df):
    """Plain deep snapshot of the STORED frame (feed8b audit,
    poll parity): a DataFrame subclass whose copy forges
    healthy bars booked them through the sanity gate; a
    subclass whose copy dies is absent.  A probe copy that
    MUTATES the caller's stored frame (feed9b, poll data9b
    parity) is likewise absent, caller restored
    byte-identical from the snapshot."""
    try:
        mgr = vars(df)["_mgr"]
        out = pd.DataFrame(mgr.copy(deep=True))
    except Exception:  # noqa: BLE001 — dying container absent
        return None
    if type(df) is not pd.DataFrame:
        try:
            df.copy(deep=True)
        except Exception:  # noqa: BLE001
            return None
        try:
            recheck = pd.DataFrame(
                vars(df)["_mgr"].copy(deep=True))
            unchanged = out.equals(recheck)
        except Exception:  # noqa: BLE001
            unchanged = False
        if not unchanged:
            try:
                vars(df)["_mgr"] = vars(out)["_mgr"].copy(
                    deep=True)
            except Exception:  # noqa: BLE001,S110
                pass
            return None
    out.index = _plain_index(out.index)
    return out


def _empty_bars() -> pd.DataFrame:
    # Empty frames carried a RangeIndex/object dtype: cursor
    # comparison crashed and status read fresh (feed3 audit).
    return pd.DataFrame(
        columns=_BAR_COLS,
        index=pd.DatetimeIndex([], tz="UTC"))


# No sign dress (feed9b): "+4000" is not an OANDA print;
# a negative print is corrupt at the bounds check anyway.
_DECIMAL_RE = re.compile(r"^([0-9]+(\.[0-9]*)?|\.[0-9]+)$")
# OANDA stamps are RFC3339 with an explicit zone (feed6r
# audit): a naive/space stamp was guessed UTC and served.
_RFC3339_RE = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(\.[0-9]+)?(Z|[+-][0-9]{2}:[0-9]{2})$")
_DIVERGENT_FLOOR = 1.0
_DIVERGENT_FRACTION = 0.0025


def _decimal_str(value):
    """Plain decimal string -> float, else None.  float()
    happily parses "4_000" / "4e3" / "infinity" — none is an
    OANDA print (data5a underscore shape, feed5b)."""
    if not isinstance(value, str):
        return None
    # Exact stored spelling (feed8b audit): a lying strip
    # claimed 9999 over a stored 4000; unicode digits parsed
    # as a print OANDA never sent.
    plain = str.__str__(value).strip()
    if len(plain) > 64 or not _DECIMAL_RE.match(plain):
        return None
    return float(plain)


def _continuity_keep(closes, frac=0.25):
    """Close-jump continuity (webterminal parity, feed5b):
    a lone print >frac from the anchor is corrupt; a sustained
    cluster of 3 at the new level re-anchors.  frac=0.25 (feed6r
    audit): a 40%-per-bar ramp stepped inside the old 50% band
    from bar one and warmed at 79x the real price; no gold
    intraday/daily close steps 25%.  A provisional
    first segment (<3 bars) divergent from the sustained level
    behind it is the poison, not the anchor."""
    n = len(closes)
    keep = [False] * n
    start = 0
    while n - start >= 5:
        run = 1
        while start + run < n and abs(
                closes[start + run] - closes[start]) \
                <= frac * closes[start]:
            run += 1
        if run >= 3:
            break
        nxt = closes[start + run]
        if abs(nxt - closes[start]) <= frac * closes[start] \
                or any(abs(closes[start + run + i] - nxt)
                       > frac * nxt for i in range(3)):
            break
        start += run  # provisional head is absent
    anchor, pending = None, []
    for i in range(start, n):
        close = closes[i]
        if anchor is None or abs(close - anchor) <= frac * anchor:
            pending = []
            keep[i] = True
            anchor = close
            continue
        if pending and abs(close - closes[pending[0]]) \
                > frac * closes[pending[0]]:
            pending = []
        pending.append(i)
        if len(pending) >= 3:
            for j in pending:
                keep[j] = True
            pending = []
            anchor = close
    return keep


def _numeric_series(series) -> pd.Series:
    """Numeric values only (OANDA string prices are the real
    API format and parse; bool/complex/bytes/huge-int become
    NaN so the bar is absent, never kept as a price)."""
    if isinstance(series, pd.DataFrame):  # duplicate columns
        series = series.iloc[:, 0]
    dtype = series.dtype
    if pd.api.types.is_bool_dtype(dtype) \
            or pd.api.types.is_complex_dtype(dtype):
        return pd.Series(float("nan"), index=series.index,
                         dtype=float)
    if pd.api.types.is_numeric_dtype(dtype):
        return series.astype(float)

    def _one(v):
        if isinstance(v, str):
            # Exact plain decimal only (feed9b): float() dress
            # ("4_000"/"4e3"/fullwidth digits) and a lying
            # strip claimed a price the stored string never
            # named, bypassing _decimal_str at the gate seam.
            v = _decimal_str(v)
            if v is None:
                return float("nan")
        num = _safe_float(v)
        return float("nan") if num is None else num
    return series.map(_one).astype(float)


def _clean_feed_num(cfg, attr, default, lo, hi, *,
                    lo_exclusive=False):
    val = getattr(cfg, attr)
    num = _safe_float(val)
    ok = (num is not None and num <= hi
          and (num > lo if lo_exclusive else num >= lo))
    if not ok:
        _log.warning("feed config %s invalid — default "
                     "stands", attr)
        setattr(cfg, attr, default)
    else:
        setattr(cfg, attr, num)


def _clean_feed_int(cfg, attr, default, lo, hi):
    val = getattr(cfg, attr)
    if isinstance(val, bool) or not isinstance(val, int) \
            or not lo <= int.__int__(val) <= hi:
        _log.warning("feed config %s invalid — default "
                     "stands", attr)
        setattr(cfg, attr, default)
    else:
        # Lying int subclass (feed6r audit): __str__ minted a
        # different count at the request seam than was checked.
        setattr(cfg, attr, int.__int__(val))


def _clean_feed_bool(cfg, attr, default):
    # Explicit falsey (0/None/[]/b"false") is False; junk
    # keeps the default, named.  All read True before.
    val = getattr(cfg, attr)
    if isinstance(val, bool):
        return
    if val is None or (isinstance(val, (list, tuple, dict, set))
                       and len(val) == 0):
        setattr(cfg, attr, False)
        return
    if isinstance(val, (int, float)):
        if val == 0:
            setattr(cfg, attr, False)
            return
        if val == 1:
            setattr(cfg, attr, True)
            return
    text = val
    if isinstance(text, (bytes, bytearray)):
        try:
            text = bytes(text).decode("utf-8", "strict")
        except UnicodeDecodeError:
            text = None
    low = text.strip().lower() if isinstance(text, str) else None
    if low in ("1", "true", "yes", "on"):
        setattr(cfg, attr, True)
    elif low in ("0", "false", "no", "off", ""):
        setattr(cfg, attr, False)
    else:
        _log.warning("feed config %s invalid — default "
                     "stands", attr)
        setattr(cfg, attr, default)


def _clean_instrument(cfg):
    # This is the XAU/USD feed (feed6b audit): a foreign
    # instrument in config was fetched and relabeled gold.
    # Only INSTRUMENT stands; fetch_oanda itself stays generic.
    val = str.__str__(cfg.instrument).strip() \
        if isinstance(cfg.instrument, str) else ""
    if val != _PINNED_INSTRUMENT:
        _log.warning("feed config instrument invalid — "
                     "pinned instrument stands")
    cfg.instrument = _PINNED_INSTRUMENT

def _cfg_num(value, default, lo, hi):
    num = _safe_float(value)
    if num is None or not lo < num <= hi:
        return default
    return num


_OFFSET_TAIL_RE = re.compile(
    r"([+-])([0-9]{2})(?::?([0-9]{2}))?(?::([0-9]{2}))?$")


def _fabricated_offset(text) -> bool:
    """Fabricated UTC offset in a string clock (feed12a
    audit): +15:00 / +13:60 / +00:99 / +1460 were
    normalized by the parser into invented clocks.  Real
    offsets run -12:00..+14:00 with minutes under 60."""
    if not isinstance(text, str):
        return False
    folded = "".join(
        str(unicodedata.digit(c)) if c.isdigit() else c
        for c in str.__str__(text).strip())
    match = _OFFSET_TAIL_RE.search(folded)
    if match is None:
        return False
    sign = 1 if match.group(1) == "+" else -1
    hours = int(match.group(2))
    minutes = int(match.group(3) or 0)
    if minutes >= 60 or int(match.group(4) or 0):
        return True
    total = sign * (hours * 60 + minutes)
    return total > 14 * 60 or total < -12 * 60

def _stamp_or_none(since):
    """Only a real datetime / date string is a stamp: an int
    cursor fabricated epoch; junk/NaT is None."""
    if isinstance(since, bool) or not isinstance(
            since, (datetime, str)):
        return None
    if isinstance(since, datetime) \
            and not _stamp_tz_ok14(since):
        # Evil tzinfo cursor (feed14b audit): a flipping /
        # fabricated-offset clock minted freshness.
        return None
    if isinstance(since, str):
        # Stored spelling only, and a year is required
        # (feed9b, poll data9b parity): a time-only cursor
        # ("00:01") parsed as today and minted freshness.
        since = str.__str__(since)
        if not re.search(r"\d{4}", since) \
                or _fabricated_offset(since):
            return None
    try:
        ts = pd.Timestamp(since)
    except Exception:  # noqa: BLE001
        return None
    if pd.isna(ts):
        return None
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    return ts


def _cursor_or_none(since):
    """Fetch cursor: real stamp, not pre-2000, not future
    beyond small skew (+365d matched nothing, status ok)."""
    ts = _stamp_or_none(since)
    if ts is None or ts < _EPOCH_FLOOR \
            or ts > pd.Timestamp.now(tz="UTC") + _FUTURE_SKEW:
        return None
    return ts


@dataclass
class OandaFeedConfig:
    instrument: str = INSTRUMENT
    granularity: str = "H1"
    #: warm-start history depth (one request; OANDA caps at 5000)
    warm_bars: int = 2000
    #: seconds between polls for fresh bars
    poll_seconds: float = 300.0
    #: a poll is stale if no fetch succeeded within this window
    stale_poll_minutes: float = 30.0
    #: bars are stale if the newest closed bar is older than this
    stale_bar_hours: float = 8.0
    #: skip the bar-staleness check while the market is closed
    weekend_grace: bool = True
    #: max backoff between retries after consecutive fetch failures
    max_backoff_seconds: float = 900.0
    #: sanity gate: bar range beyond this multiple of recent ATR is dropped
    max_range_atr_mult: float = 8.0
    #: sanity gate: close-to-close gap beyond this ATR multiple is dropped
    max_gap_atr_mult: float = 8.0
    #: live cross-check: forming candle's close vs OANDA pricing mid
    #: diverging beyond this fraction marks the feed unhealthy. Both
    #: are OANDA's own "right now", seconds apart, so any real
    #: divergence means the candles endpoint is lying (the 2026-10-11
    #: yfinance incident shape).
    max_price_diverge_frac: float = 0.002
    #: sanity gate: this many rejected bars in one batch = unhealthy feed
    max_rejections_per_batch: int = 3
    #: run the pricing cross-check on this feed (the multi-TF feed
    #: cross-checks on H1 only, so the other TFs set this False and
    #: skip 5 redundant pricing calls per tick).
    cross_check: bool = True

    def __post_init__(self) -> None:
        # Fail-closed floors: a NaN sanity multiple disabled
        # the gate (comparisons False), poll_seconds=0 was a
        # busy loop, weekend_grace="false" was truthy.
        _clean_instrument(self)
        _gran = str.__str__(self.granularity).strip() \
            if isinstance(self.granularity, str) else ""
        if _gran not in VALID_GRANULARITIES:
            _log.warning("feed config granularity invalid — "
                         "'H1' stands")
            _gran = "H1"
        self.granularity = _gran
        _clean_feed_int(self, "warm_bars", 2000, 1, 5000)
        # Denormal poll / zero backoff cap (feed8b audit)
        # busy-looped a dead feed instead of backing off.
        _clean_feed_num(self, "poll_seconds", 300.0, 1.0,
                        86400.0)
        _clean_feed_num(self, "stale_poll_minutes", 30.0, 0.0,
                        10080.0, lo_exclusive=True)
        _clean_feed_num(self, "stale_bar_hours", 8.0, 0.0,
                        8760.0, lo_exclusive=True)
        _clean_feed_bool(self, "weekend_grace", True)
        _clean_feed_num(self, "max_backoff_seconds", 900.0,
                        1.0, 86400.0)
        _clean_feed_num(self, "max_range_atr_mult", 8.0, 0.0,
                        1000.0, lo_exclusive=True)
        _clean_feed_num(self, "max_gap_atr_mult", 8.0, 0.0,
                        1000.0, lo_exclusive=True)
        _clean_feed_num(self, "max_price_diverge_frac", 0.002,
                        0.0, 1.0, lo_exclusive=True)
        _clean_feed_int(self, "max_rejections_per_batch", 3,
                        0, 100000)
        _clean_feed_bool(self, "cross_check", True)


# ------------------------------------------------------------------ auth
_TOKEN_CACHE: str | None = None


def _token_path() -> Path:
    import os

    env = os.environ.get("OANDA_TOKEN_FILE")
    if env and env.strip():
        return Path(env.strip())
    # repo root = three levels above this file (feed/oanda.py)
    return Path(__file__).resolve().parents[2] / ".oanda_token"


def _token() -> str:
    global _TOKEN_CACHE
    if _TOKEN_CACHE:
        # Exact stored cache (feed8b audit): a lying-str cache
        # rewrote the bearer header at format time.
        if not isinstance(_TOKEN_CACHE, str) \
                or len(str.__str__(_TOKEN_CACHE)) > 4096 \
                or any(c.isspace() or ord(c) < 32
                       for c in str.__str__(_TOKEN_CACHE)) \
                or not str.__str__(_TOKEN_CACHE):
            raise RuntimeError("OANDA token cache unreadable")
        _TOKEN_CACHE = str.__str__(_TOKEN_CACHE)
        return _TOKEN_CACHE
    if not _TOKEN_CACHE:
        p = _token_path()
        try:
            # Symlink/FIFO/huge token file (feed6r audit): a
            # planted symlink exfiltrated another file's content
            # as the bearer token, a FIFO blocked the poll
            # forever, an unbounded read ate memory.  Only a
            # small regular file, opened no-follow, is a token.
            import os
            import stat as _stat
            fd = os.open(p, os.O_RDONLY | os.O_NONBLOCK
                         | getattr(os, "O_NOFOLLOW", 0))
            try:
                st = os.fstat(fd)
                if not _stat.S_ISREG(st.st_mode) \
                        or st.st_nlink != 1 \
                        or st.st_size > 4096:
                    # Hardlink (feed7b audit): a regular file
                    # whose content is another file's was
                    # served as the bearer token.
                    raise OSError("not a small regular file")
                raw = os.read(fd, 4097)
            finally:
                os.close(fd)
            token = raw.decode("utf-8-sig").strip()
        except (OSError, UnicodeDecodeError) as exc:
            raise RuntimeError(
                f"OANDA token file unreadable: {p}: {exc}") from exc
        if not token or any(c.isspace() for c in token):
            # Never cache the empty token: the old code cached
            # "" before raising, so fixing the file never
            # recovered — every later call sent Bearer .
            raise RuntimeError(f"OANDA token file is empty/junk: {p}")
        _TOKEN_CACHE = token
    return _TOKEN_CACHE


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is a refusal (feed9b): urllib's default
    handler replays the Authorization header to the redirect
    target — any host, https downgraded to http — so the
    bearer token only ever rides to the pinned host."""

    def redirect_request(self, req, fp, code, msg, headers,
                         newurl):
        raise urllib.error.HTTPError(
            req.full_url, code, "redirect refused", headers, fp)


#: Serialises the temporary no-redirect opener install in _get.
_OPENER_LOCK = threading.Lock()


def _get(path: str, params: dict, timeout: float = 15.0) -> dict:
    """GET against the OANDA v20 practice API. Raises on HTTP error."""
    # Path/params are never interpolated raw: an instrument
    # carrying ../ or & rewrote the request under the bearer
    # token; timeout=inf hung the poll forever.
    if not isinstance(path, str):
        raise RuntimeError("OANDA path refused")  # noqa: TRY004
    # Exact stored spelling FIRST (feed8b audit): feed7b
    # exacted after validation, so a reverse lying path —
    # stored "@evil.example/...", claimed "/v3/" prefix via
    # startswith/__contains__ overrides — moved the bearer
    # token to a foreign authority.
    path = str.__str__(path)
    if not path.startswith("/v3/") or ".." in path or any(
            c.isspace() or ord(c) < 32 or c in "?#%\\"
            for c in path):
        raise RuntimeError("OANDA path refused")
    if not isinstance(params, dict):
        raise TypeError("OANDA params must be a dict")
    _exact_params = {}
    for _k, _v in dict.items(params):
        if not isinstance(_k, str):
            raise TypeError("OANDA param name must be a string")
        if isinstance(_v, bool):
            raise TypeError("OANDA param value must not be bool")
        if isinstance(_v, str):
            _v = str.__str__(_v)
        elif isinstance(_v, int):
            _v = int.__int__(_v)
        elif isinstance(_v, float):
            _v = float.__float__(_v)
            if not math.isfinite(_v):
                raise TypeError("OANDA param value not finite")
        else:
            raise TypeError("OANDA param value must be scalar")
        if str.__str__(_k) in _exact_params:
            # Duplicate exact name via lying hash (feed8b):
            # ambiguous query, never last-wins.
            raise TypeError("duplicate OANDA param name")
        _exact_params[str.__str__(_k)] = _v
    params = _exact_params
    _timeout = _safe_float(timeout)
    if _timeout is None or not 0 < _timeout <= 120.0:
        timeout = 15.0
    else:
        timeout = _timeout
    query = urllib.parse.urlencode(params)
    url = f"https://{_PINNED_HOST}{path}?{query}"
    req = urllib.request.Request(
        url, headers={"Authorization": f"Bearer {_token()}"})
    try:
        # urlopen with a temporarily installed no-redirect
        # opener (restored after, feed9b): the bearer token
        # never replays to a redirect target.  The lock
        # serialises _get; other urlopen callers in the
        # window get the same fail-closed behaviour.
        with _OPENER_LOCK:
            _prev_opener = urllib.request._opener
            urllib.request.install_opener(
                urllib.request.build_opener(_NoRedirect()))
            try:
                _resp_ctx = urllib.request.urlopen(
                    req, timeout=float(timeout))
            finally:
                urllib.request.install_opener(_prev_opener)
        with _resp_ctx as resp:
            _final = resp.geturl() if hasattr(
                resp, "geturl") else None
            if _final is not None:
                _parts = urllib.parse.urlsplit(str(_final))
                if _parts.scheme != "https" \
                        or _parts.hostname != _PINNED_HOST:
                    raise RuntimeError(
                        "OANDA response from foreign authority")
            # Bounded read (feed6r audit): an unbounded JSON
            # body hung/OOM'd the poll.
            raw = resp.read(16 * 1024 * 1024 + 1)
            if not isinstance(raw, (bytes, bytearray)):
                raise RuntimeError("OANDA response is not bytes")  # noqa: TRY004
            raw = bytes(raw)  # exact; lying __len__ refused
            if len(raw) > 16 * 1024 * 1024:
                raise RuntimeError("OANDA response too large")
            def _no_dup(pairs):
                # Duplicate keys (feed7b audit): last-wins let
                # a halted/foreign first print be overwritten
                # by a healthy second in the same payload.
                obj = {}
                _seen_norms = set()
                for _k, _v in pairs:
                    # Respelled duplicate (feed13a audit):
                    # complete=false beside compl<arm-e>te=true
                    # (or rot13/encoded dress) is two truths
                    # in one payload, never last-wins.
                    _variants = _key_variants14(
                        _k, _norm_key)
                    if _k in obj or (
                            _variants & _seen_norms):
                        raise ValueError(
                            f"duplicate JSON key {_k!r}")
                    _seen_norms |= _variants
                    obj[_k] = _v
                return obj
            payload = json.loads(
                raw, object_pairs_hook=_no_dup,
                parse_constant=lambda _c: (_ for _ in ()).throw(
                    ValueError(f"non-JSON constant {_c}")))
    except urllib.error.HTTPError as exc:
        try:
            # Bounded + redacted (feed9b): an unbounded error
            # body OOM'd the poll and a body echoing the
            # bearer token rode into status/logs verbatim.
            body = _redact(
                exc.read(4096).decode("utf-8", "replace"))
        except Exception:  # noqa: BLE001
            body = ""
        raise RuntimeError(f"OANDA HTTP {exc.code}: {body}") from exc
    except (urllib.error.URLError, TimeoutError, OSError,
            ValueError) as exc:
        raise RuntimeError(
            f"OANDA request failed: {_redact(exc)}") from exc
    if not isinstance(payload, dict):
        raise RuntimeError("OANDA response is not a JSON object")
    return payload


# --------------------------------------------------------------- fetching
def normalize_oanda_candles(payload: dict,
                            complete_only: bool = True) -> pd.DataFrame:
    """OANDA candles JSON -> load_gold_h1 conventions.

    The forming bar is excluded precisely via OANDA's ``complete``
    flag (not by dropping the last row blindly), unless
    ``complete_only=False``. Columns are lowercase OHLCV, UTC
    DatetimeIndex, sorted, deduplicated.
    """
    rows = []
    payload = _exact_dict(payload)
    if payload is not None and _respelled_keys(
            payload, {"instrument", "granularity",
                      "candles"}):
        # Synonym identity beside the canonical payload
        # fields (feed11a audit): symbol=EUR_USD /
        # timeframe=M1 served as the requested series.
        return _empty_bars()
    candles = payload.get("candles") if payload else None
    if isinstance(candles, list):
        # Exact stored prints (feed7b audit): a list subclass
        # dying mid-iteration crashed the normalize seam.
        candles = [list.__getitem__(candles, i)
                   for i in range(list.__len__(candles))]
    else:
        candles = []
    _expected_inst = payload.get("instrument") if payload \
        else None
    if not isinstance(_expected_inst, str) \
            or not str.__str__(_expected_inst):
        _expected_inst = _PINNED_INSTRUMENT
    else:
        _expected_inst = str.__str__(_expected_inst)
    for c in candles:
        c = _exact_dict(c)
        if c is None or _respelled_keys(
                c, {"time", "complete", "mid", "volume",
                    "instrument", "symbol", "tradeable",
                    "bid", "ask"}):
            continue
        # Candle-level identity (modes8b): a candle naming a
        # foreign instrument, or a halted one, served as a
        # gold bar — payload identity alone never judged it.
        if any(k in c and (not isinstance(c[k], str)
                           or str.__str__(c[k])
                           != _expected_inst)
               for k in ("instrument", "symbol")):
            continue
        if "tradeable" in c and c.get("tradeable") is not True:
            continue
        # Exactly True: a truthy "false" string must never admit
        # the forming bar (lookahead).  Only an explicit False
        # complete_only admits it — junk falsy (0/""/[]) is not
        # consent to lookahead (data5b audit).
        if complete_only is not False \
                and c.get("complete") is not True:
            continue
        m = _exact_dict(c.get("mid"))
        if m is None or _respelled_keys(m, {"o", "h", "l", "c"}) \
                or not isinstance(
                c.get("time"), str) \
                or not _RFC3339_RE.match(
                    str.__str__(c["time"]).strip()) \
                or _fabricated_offset(c["time"]):
            # A date-only/naive stamp is not an instant:
            # midnight/UTC is never guessed for a candle open.
            continue
        raw_vals = [m.get(k) for k in ("o", "h", "l", "c")]

        def _price(v):
            # String prices are the real API format; bool/
            # complex/bytes/huge-int are corrupt, absent.
            if isinstance(v, str):
                v = _decimal_str(v)
                if v is None:
                    return None
            num = _safe_float(v)
            return num if num is not None \
                and _MIN_PRICE <= num <= _MAX_PRICE else None

        prices = [_price(v) for v in raw_vals]
        # Volume exact: 1.9 truncated to 1 and 1e308 became a
        # giant int; only an exact bounded count is volume.
        raw_vol = c.get("volume", 0)
        vol = None
        if isinstance(raw_vol, str):
            _vol_s = str.__str__(raw_vol).strip()
            # Bounded ASCII digits (feed8b audit): a 5000-digit
            # volume crashed int() conversion at the seam.
            raw_vol = int(_vol_s, 10) if len(_vol_s) <= 16 \
                and re.fullmatch(r"[0-9]+", _vol_s) else None
        if isinstance(raw_vol, bool):
            vol = None
        elif isinstance(raw_vol, int):
            vol = raw_vol if 0 <= raw_vol <= _MAX_VOLUME else None
        else:
            _vf = _safe_float(raw_vol)
            if _vf is not None and _vf == int(_vf) \
                    and 0 <= _vf <= _MAX_VOLUME:
                vol = int(_vf)
        try:
            ts = pd.Timestamp(str.__str__(c["time"]), tz="UTC")
        except (KeyError, TypeError, ValueError):
            continue
        if pd.isna(ts) or ts < _EPOCH_FLOOR \
                or ts > pd.Timestamp.now(tz="UTC") + _FUTURE_SKEW:
            continue  # future/epoch complete candle: corrupt clock
        if vol is None or any(v is None for v in prices):
            continue
        o, h, lo, cl = prices
        if h < lo or not lo <= o <= h or not lo <= cl <= h \
                or h > lo * 1.5 + 1.0:
            continue
        if "bid" in c or "ask" in c:
            # Bid/ask/mid coherence (feed9b): a candle whose
            # bid/ask components named another market (or a
            # crossed book) served its mid as gold whole.
            _sides = []
            for _side in ("bid", "ask"):
                _sd = _exact_dict(c.get(_side))
                if _sd is None or _respelled_keys(
                        _sd, {"o", "h", "l", "c"}):
                    _sides = None
                    break
                _vals = [_price(_sd.get(k))
                         for k in ("o", "h", "l", "c")]
                if any(v is None for v in _vals) \
                        or _vals[1] < _vals[2] \
                        or not _vals[2] <= _vals[0] <= _vals[1] \
                        or not _vals[2] <= _vals[3] <= _vals[1]:
                    _sides = None
                    break
                _sides.append(_vals)
            if _sides is None or any(
                    not _sides[0][i] <= prices[i] <= _sides[1][i]
                    for i in range(4)) \
                    or not _sides[0][3] < _sides[1][3]:
                continue
        rows.append({"ts": ts, "open": o, "high": h, "low": lo,
                     "close": cl, "volume": vol})
    if not rows:
        return _empty_bars()
    df = pd.DataFrame(rows).set_index("ts").sort_index()
    # Divergent duplicate stamp: neither print is trustworthy
    # (data5a loader parity); a small revision keeps the last.
    divergent = set()
    # perf18: group only the duplicated stamps (poll parity).
    for ts, grp in df[df.index.duplicated(
            keep=False)].groupby(level=0):
        # OHLC-wide (feed6r audit): prints agreeing on close
        # but diverging on high kept the poison high.
        if len(grp) > 1 and (any(
                grp[col].max() - grp[col].min() > max(
                    _DIVERGENT_FLOOR,
                    _DIVERGENT_FRACTION * abs(grp["close"].iloc[0]))
                for col in ("open", "high", "low", "close"))
                or grp["volume"].max() - grp["volume"].min()
                > max(100.0, grp["volume"].min())):
            divergent.add(ts)
    if divergent:
        df = df[~df.index.isin(divergent)]
    df = df[~df.index.duplicated(keep="last")]
    return df[["open", "high", "low", "close", "volume"]]


def fetch_oanda(instrument: str = INSTRUMENT, granularity: str = "H1",
                count: int = 500, price: str = "M",
                complete_only: bool = True) -> pd.DataFrame:
    """Latest ``count`` H1 bars from OANDA (mid prices).

    With ``complete_only=True`` (default) the still-forming bar is
    excluded precisely via OANDA's ``complete`` flag. With False, the
    forming bar is included as the last row (used by the pricing
    cross-check, never by the loop).
    """
    if not isinstance(instrument, str):
        raise TypeError(f"invalid instrument {instrument!r}")
    instrument = str.__str__(instrument)
    if not instrument.strip() or any(
            not (c.isascii() and (c.isalnum() or c in "_-"))
            for c in instrument):
        raise TypeError(f"invalid instrument {instrument!r}")
    if isinstance(granularity, str):
        # Plain granularity for every later comparison
        # (feed8b audit): an eq-lying subclass claimed the
        # monthly clock over stored H1 bars.
        granularity = str.__str__(granularity)
    if isinstance(count, bool) or not isinstance(count, int) \
            or not 1 <= int.__int__(count) <= 5000:
        raise TypeError(f"invalid candle count {count!r}")
    count = int.__int__(count)
    if not isinstance(price, str) \
            or str.__str__(price) not in ("M", "B", "A", "BA", "MBA"):
        raise TypeError(f"invalid price component {price!r}")
    price = str.__str__(price)
    payload = _get(
        f"/v3/instruments/{instrument}/candles",
        {"granularity": to_oanda_granularity(granularity),
         "count": count, "price": price},
    )
    payload = _exact_dict(payload)
    if payload is None or _respelled_keys(
            payload, {"instrument", "granularity", "candles"}):
        raise RuntimeError(
            "OANDA candles payload identity unreadable/respelled")
    # Identity (data4b audit): a payload naming a different
    # instrument/granularity is another series, never served
    # as the requested one.  Absent fields stay tolerated
    # (older fakes); present-and-wrong is refused.
    # Exact stored identity (feed9b): a lying-__ne__ str
    # claimed XAU_USD/H1 over a stored EUR_USD/M5 payload.
    _p_inst = payload.get("instrument")
    if _p_inst is not None and (
            not isinstance(_p_inst, str)
            or str.__str__(_p_inst) != instrument):
        raise RuntimeError(
            "OANDA candles instrument mismatch: requested "
            f"{instrument}")
    _p_gran = payload.get("granularity")
    if _p_gran is not None and (
            not isinstance(_p_gran, str)
            or str.__str__(_p_gran)
            != to_oanda_granularity(granularity)):
        raise RuntimeError(
            "OANDA candles granularity mismatch: requested "
            f"{granularity}")
    _raw_candles = payload.get("candles")
    if isinstance(_raw_candles, list) \
            and len(_raw_candles) > 100000:
        raise RuntimeError("OANDA candles reply too large")
    df = normalize_oanda_candles(
        payload, complete_only=complete_only is not False)
    # Series identity BEFORE the period-elapsed filter and the
    # over-return cap (battery42): identity is a property of
    # the bars the payload carries, not of the window left
    # after trimming.  Recent daily candles wearing "M" were
    # all dropped as still-forming monthly bars, so the
    # monthly-spacing refusal never fired and a wrong series
    # was masked as an empty reply; the same masking hid
    # recent sub-period / off-grid bars on every clock.
    # Median spacing and splice gaps stay below, on the
    # served window.
    if granularity in ("M", "MN1") and len(df) >= 2:
        # Monthly has no fixed period, but daily candles
        # wearing "M" are another series (feed5b).
        _diffs = df.index.to_series().diff() \
            .dt.total_seconds().dropna()
        if bool((_diffs < 27 * 86400).any()):
            raise RuntimeError(
                "OANDA candles spacing is not monthly "
                "(sub-monthly bars) — wrong series")
    if len(df) and granularity not in ("M", "MN1"):
        # Grid alignment (feed5b): H1 bars stamped :37 are not
        # H1 bars however regular their spacing.  Sub-hourly
        # clocks align to their minute grid; H2+ clocks sit on
        # an hour (daily-alignment shifts the hour, never the
        # minute).
        _period = _GRANULARITY_PERIOD_S.get(granularity, 3600)
        _mins = df.index.minute
        _secs = df.index.second
        # Sub-second stamps are off-grid too (feed6b audit):
        # a .500000 open passed the minute/second grid.
        _sub = (df.index.microsecond == 0) \
            & (df.index.nanosecond == 0)
        if _period < 3600:
            _aligned = (_mins % max(1, _period // 60) == 0) \
                & (_secs == 0) & _sub
        else:
            _aligned = (_mins == 0) & (_secs == 0) & _sub
        if not bool(_aligned.all()):
            raise RuntimeError(
                f"OANDA candles are off the {granularity} grid "
                "— wrong series")
    period = _GRANULARITY_PERIOD_S.get(granularity)
    if period is not None and len(df) >= 2:
        # Sub-period spacing (data5b): M5-spaced candles
        # wearing H1 are another series however recent.
        _diffs = df.index.to_series().diff() \
            .dt.total_seconds().dropna()
        if bool((_diffs < period - 1.0).any()):
            raise RuntimeError(
                f"OANDA candles spacing is not {granularity} "
                f"(median {float(_diffs.median()):.0f}s, "
                f"expected {period}s) — wrong series")
    if complete_only is not False and len(df):
        # Lying complete flag (feed6r audit): the still-forming
        # bar stamped complete=True was served as closed
        # (lookahead).  A closed bar's period has elapsed.
        # BEFORE the over-return cap (battery41): capping first
        # let the forming bar eat a slot, so count=5 over a
        # 1000-candle over-return served 4 closed bars while a
        # fifth closed bar sat in the payload.
        _now = pd.Timestamp.now(tz="UTC") + _FUTURE_SKEW
        if granularity in ("M", "MN1"):
            df = df[df.index + pd.DateOffset(months=1) <= _now]
        else:
            _per = _GRANULARITY_PERIOD_S.get(granularity, 3600)
            df = df[df.index + pd.Timedelta(seconds=_per) <= _now]
    # Over-return cap: count=5 returning 1000 candles served
    # all 1000; the latest `count` is the contract.
    if len(df) > count:
        df = df.tail(count)
    # Served-window shape (data5b audit): median spacing on
    # the requested clock (weekend/holiday gaps are
    # multiples, never sub-period — identity above).
    if period is not None and len(df) >= 2:
        diffs = df.index.to_series().diff() \
            .dt.total_seconds().dropna()
        if bool((diffs < period - 1.0).any()) or (
                len(df) >= 3
                and float(diffs.median()) != float(period)):
            raise RuntimeError(
                f"OANDA candles spacing is not {granularity} "
                f"(median {float(diffs.median()):.0f}s, "
                f"expected {period}s) — wrong series")
        # Splice gap (feed6b audit): ancient bars welded to
        # recent ones (median spacing exact) warmed healthy
        # with a month-long hole.  Weekend/holiday closures
        # stay well inside a week / four bar durations.
        if float(diffs.max()) > max(7 * 86400.0, 4.0 * period):
            raise RuntimeError(
                f"OANDA candles gap {float(diffs.max()):.0f}s "
                f"in {granularity} series (spliced history)")
    return df


def _discover_account_id() -> str:
    """First practice account id, exact stored evidence only
    (feed8b audit): a lying dict/list claimed an account the
    payload never named."""
    accounts = _exact_dict(_get("/v3/accounts", {}))
    try:
        _list = accounts["accounts"] if accounts else None
        if isinstance(_list, list):
            _list = [list.__getitem__(_list, i)
                     for i in range(list.__len__(_list))]
        _first = _exact_dict(_list[0])
        account_id = _first["id"] if _first else None
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError(
            "no OANDA practice accounts found") from exc
    if not isinstance(account_id, str):
        raise RuntimeError(  # noqa: TRY004
            "OANDA account id unreadable")
    account_id = str.__str__(account_id)
    if not account_id.strip() or any(
            not (c.isascii() and (c.isalnum() or c in "_-"))
            for c in account_id):
        raise RuntimeError(
            "OANDA account id unreadable")
    return account_id


def fetch_pricing_mid(instrument: str = INSTRUMENT,
                      account_id: str | None = None) -> tuple[float, str]:
    """Current mid price from OANDA's pricing endpoint.

    Returns (mid, timestamp). This is the independent cross-check
    against the candles endpoint: if the latest complete candle's
    close disagrees with live pricing beyond tolerance, the candles
    feed is lying (the 2026-10-11 yfinance incident shape).
    """
    if not isinstance(instrument, str):
        raise TypeError(f"invalid instrument {instrument!r}")
    instrument = str.__str__(instrument)
    if not instrument.strip() or any(
            not (c.isascii() and (c.isalnum() or c in "_-"))
            for c in instrument):
        raise TypeError(f"invalid instrument {instrument!r}")
    if account_id is None:
        account_id = _discover_account_id()
    if not isinstance(account_id, str):
        raise RuntimeError(  # noqa: TRY004
            "invalid OANDA account id")
    account_id = str.__str__(account_id)
    if not account_id.strip() or any(
            not (c.isascii() and (c.isalnum() or c in "_-"))
            for c in account_id):
        raise RuntimeError("invalid OANDA account id")
    payload = _get(
        f"/v3/accounts/{account_id}/pricing",
        {"instruments": instrument},
    )
    payload = _exact_dict(payload)
    if payload is None or _respelled_keys(payload, {"prices"}):
        raise RuntimeError("unparseable pricing response: respelled")
    try:
        _prices = payload["prices"]
        if isinstance(_prices, list):
            _prices = [list.__getitem__(_prices, i)
                       for i in range(list.__len__(_prices))]
        if not isinstance(_prices, list) or len(_prices) != 1:
            # A second foreign/halted price beside the served
            # one is ambiguous evidence (feed8b audit).
            raise TypeError("pricing reply is not one price")
        p = _exact_dict(_prices[0])
        if p is None or _respelled_keys(
                p, {"instrument", "tradeable", "time",
                    "bids", "asks", "status", "closeoutBid",
                    "closeoutAsk", "mid"}):
            raise TypeError("respelled pricing identity/status")
        _p_inst = p.get("instrument")
        if _p_inst is not None and (
                not isinstance(_p_inst, str)
                or str.__str__(_p_inst) != instrument):
            raise RuntimeError(
                "OANDA pricing instrument mismatch: requested "
                f"{instrument}")
        if "tradeable" in p and p.get("tradeable") is not True:
            # Halted instrument (feed6b/6r audit): tradeable
            # false/"false"/0/None served as a live mid.
            raise RuntimeError(
                "OANDA pricing instrument not tradeable")
        if "status" in p and (
                not isinstance(p.get("status"), str)
                or str.__str__(p["status"]) != "tradeable"):
            # OANDA Price.status (feed9b): "non-tradeable"/
            # "invalid" beside tradeable=True served live.
            raise RuntimeError(
                "OANDA pricing instrument not tradeable")
        def _levels(key):
            levels = p[key]
            if not isinstance(levels, list):
                raise TypeError("pricing book is not a list")
            out = []
            for i in range(list.__len__(levels)):
                level = _exact_dict(list.__getitem__(levels, i))
                if level is None or _respelled_keys(
                        level, {"price"}):
                    raise TypeError("respelled pricing level")
                out.append(level["price"])
            return out
        raw_bids = _levels("bids")
        raw_asks = _levels("asks")
        if not raw_bids or not raw_asks:
            raise TypeError("empty pricing book")
        def _px(v):
            if isinstance(v, str):
                v = _decimal_str(v)
                if v is None:
                    raise TypeError("corrupt price")
            num = _safe_float(v)
            if num is None:
                raise TypeError("corrupt price")
            return num
        # Best bid/ask across levels (feed6r audit): a crossed
        # deeper book (bid 4010 behind ask 4001) served a mid.
        bid = max(_px(v) for v in raw_bids)
        ask = min(_px(v) for v in raw_asks)
        # Closeout/mid coherence (feed9b): closeout quotes
        # naming another market, or a claimed mid outside
        # the book, served the computed mid whole.
        if ("closeoutBid" in p) != ("closeoutAsk" in p):
            raise TypeError("half closeout book")
        if "closeoutBid" in p:
            _cb, _ca = _px(p["closeoutBid"]), _px(p["closeoutAsk"])
            if not (_MIN_PRICE <= _cb <= bid < ask <= _ca
                    <= _MAX_PRICE):
                raise RuntimeError(
                    "corrupt pricing response: closeout book "
                    "incoherent with bid/ask")
        if "mid" in p and not bid <= _px(p["mid"]) <= ask:
            raise RuntimeError(
                "corrupt pricing response: claimed mid "
                "outside bid/ask")
        stamp = p["time"]
    except (KeyError, IndexError, TypeError, ValueError,
            OverflowError) as exc:
        # No payload dump (feed9b): it carried arbitrary
        # server fields verbatim into status/logs.
        raise RuntimeError("unparseable pricing response") \
            from exc
    # NaN/inf/inverted pricing returned a NaN mid and the
    # cross-check comparison (div > frac) read False: passed.
    # Locked bid==ask is zero friction served live (MT5/
    # webterminal parity); huge/wide quotes are corrupt.
    if not (math.isfinite(bid) and math.isfinite(ask)
            and _MIN_PRICE <= bid < ask <= _MAX_PRICE
            # Epsilon above locked is locked (feed7b audit):
            # zero-friction quote passed every spread gate.
            and ask - bid > 1e-9 * bid
            and ask - bid <= max(0.05 * bid, 1.0)) \
            or not isinstance(stamp, str):
        raise RuntimeError(
            f"corrupt pricing response: bid={bid!r} ask={ask!r}")
    # Stamp is evidence (feed6b audit): junk/future pricing
    # stamps served as a live mid.  Staleness is the
    # cross-check's call (weekend quote); a stamp that is
    # not a real instant, or ahead of now, is corrupt here.
    _pts = _stamp_or_none(str.__str__(stamp)) \
        if _RFC3339_RE.match(str.__str__(stamp).strip()) else None
    if _pts is None or _pts < _EPOCH_FLOOR \
            or _pts > pd.Timestamp.now(tz="UTC") + _FUTURE_SKEW:
        raise RuntimeError(
            "corrupt pricing stamp")
    # bid+(ask-bid)/2: (bid+ask)/2 overflowed to inf at 1e308.
    return bid + (ask - bid) / 2.0, str.__str__(stamp)


def sanity_gate(df: pd.DataFrame, ref: pd.DataFrame | None,
                cfg: OandaFeedConfig,
                granularity: str | None = None
                ) -> tuple[pd.DataFrame, int, list[str]]:
    """Drop implausible bars; return (clean, n_rejected, reasons).

    ``ref`` is recent history used for the ATR context (may be
    None on the very first fetch).  Structural impossibilities
    always reject; with no usable ref the batch is judged
    against its own continuity / ATR context — warm start used
    to serve a single-print 10x poison bar whole and healthy,
    and it then anchored the reference (feed5b audit).
    """
    if not isinstance(cfg, OandaFeedConfig):
        cfg = OandaFeedConfig()
    if not isinstance(df, pd.DataFrame) or len(df) == 0:
        return _empty_bars(), 0, []
    _n_in = len(df)
    if _frame_meta_dissent14(df, _norm_key) or (
            isinstance(df.index, pd.DatetimeIndex)
            and not _index_tz_ok14(df.index)):
        # Attrs/name/descriptor dissent or an evil-tz
        # DatetimeIndex beside honest bars (feed14b).
        return _empty_bars(), _n_in, ["frame meta/clock dissent"]
    df = _snapshot_frame(df)
    if df is None:
        return _empty_bars(), _n_in, ["unreadable bar frame"]
    if isinstance(granularity, str):
        granularity = str.__str__(granularity)
    # Divergent duplicate column (feed8b audit): first print
    # won silently; an identical duplicate still dedupes.
    _labels = [str.__str__(c) if isinstance(c, str) else c
               for c in df.columns]
    # Feed18 dressed extra column (c_l_o_s_e / b_i_d):
    # letter-spaced twin beside the canonical bars.
    if any(isinstance(_c, str)
           and _c not in ("open", "high", "low",
                          "close", "volume")
           and (_fee18_identity(_c) is not None
                or _fed19_identity(_c)
                is not None)
           for _c in _labels):
        return _empty_bars(), _n_in, ["dressed column"]
    for _key in ("open", "high", "low", "close", "volume"):
        _pos = [_i for _i, _c in enumerate(_labels)
                if _c == _key]
        if len(_pos) < 2:
            continue
        _cols = [_numeric_series(df.iloc[:, _i]).to_numpy(
            copy=True) for _i in _pos]
        for _other in _cols[1:]:
            _diff = [abs(float(_a) - float(_b))
                     for _a, _b in zip(_cols[0], _other)
                     if not math.isnan(float(_a))
                     and not math.isnan(float(_b))]
            _floor = 100.0 if _key == "volume" else max(
                _DIVERGENT_FLOOR,
                _DIVERGENT_FRACTION * max(
                    (abs(float(_v)) for _v in _cols[0]
                     if not math.isnan(float(_v))),
                     default=0.0))
            if _diff and max(_diff) > _floor:
                return (_empty_bars(), len(df),
                        ["divergent duplicate columns"])
    df = df.loc[:, ~df.columns.duplicated(keep="first")]
    if any(c not in df.columns
           for c in ("open", "high", "low", "close")):
        return _empty_bars(), len(df), ["missing OHLC columns"]
    # RangeIndex/int/str index fabricated/kept non-bar stamps:
    # only a real DatetimeIndex is bar time, all else rejected.
    if not isinstance(df.index, pd.DatetimeIndex):
        return _empty_bars(), len(df), ["non-datetime bar index"]
    df = df.copy().sort_index(kind="mergesort")
    if df.index.tz is None:
        df.index = df.index.tz_localize("UTC")
    else:
        # Non-UTC tz kept its wall clock (feed6r audit): the
        # frame contract is UTC stamps.
        df.index = df.index.tz_convert("UTC")
    reasons: list[str] = []
    ohlc = pd.DataFrame(
        {c: _numeric_series(df[c]).to_numpy()
         for c in ("open", "high", "low", "close")}, index=df.index)
    for c in ohlc.columns:
        df[c] = ohlc[c].to_numpy()
    now = pd.Timestamp.now(tz="UTC")
    bad = (
        ohlc.isna().any(axis=1)
        | (ohlc < _MIN_PRICE).any(axis=1)
        | (ohlc > _MAX_PRICE).any(axis=1)
        | (ohlc["high"] < ohlc["low"])
        | (ohlc["high"] > ohlc["low"] * 1.5 + 1.0)
        | (ohlc["high"] < ohlc[["open", "close"]].max(axis=1))
        | (ohlc["low"] > ohlc[["open", "close"]].min(axis=1))
        | pd.Series(df.index.isna()
                    | (df.index < _EPOCH_FLOOR)
                    | (df.index > now + _FUTURE_SKEW),
                    index=df.index)
    ).to_numpy(copy=True)  # bad[i]=True below; CoW read-only
    if "volume" in df.columns:
        vol = _numeric_series(df["volume"])
        df["volume"] = vol.to_numpy()
        # Fractional volume is corrupt (feed6b audit): counts
        # are whole; 1.9 passed the gate as a real volume.
        bad = bad | (vol.isna() | (vol < 0)
                     | (vol > _MAX_VOLUME)
                     | (vol % 1 != 0)).to_numpy()
    if bad.any():
        reasons.append(
            f"{int(bad.sum())} structurally impossible bar(s)")
    # Duplicate stamps among sound prints: a divergent pair is
    # absent whole (neither print trustworthy); a small
    # revision supersedes, uncounted.
    closes = ohlc["close"].to_numpy()
    ohlc_vals = {c: ohlc[c].to_numpy()
                 for c in ("open", "high", "low", "close")}
    superseded = [False] * len(df)
    by_stamp: dict = {}
    for pos, ts in enumerate(df.index):
        if not bad[pos]:
            by_stamp.setdefault(ts, []).append(pos)
    divergent = 0
    for positions in by_stamp.values():
        if len(positions) < 2:
            continue
        vals = [closes[i] for i in positions]
        _vols = [float(df["volume"].iloc[i]) for i in positions] \
            if "volume" in df.columns else [0.0]
        if any(max(ohlc_vals[c][i] for i in positions)
               - min(ohlc_vals[c][i] for i in positions) > max(
                   _DIVERGENT_FLOOR,
                   _DIVERGENT_FRACTION * abs(vals[0]))
               for c in ohlc_vals) \
                or max(_vols) - min(_vols) > max(100.0, min(_vols)):
            for i in positions:
                bad[i] = True
            divergent += len(positions)
        else:
            for i in positions[:-1]:
                superseded[i] = True
    if divergent:
        reasons.append(f"{divergent} divergent duplicate bar(s)")
    keep = [not bad[i] and not superseded[i]
            for i in range(len(df))]
    # Continuity: lone >50% print / provisional poison head.
    good = [i for i in range(len(df)) if keep[i]]
    _frac = 0.5 if (granularity if granularity is not None
                    else _cfg_attr(cfg, "granularity")) in (
        "W", "W1", "M", "MN1") else 0.25
    cont = _continuity_keep(
        [float(closes[i]) for i in good], frac=_frac)
    dropped = 0
    for i, ok in zip(good, cont):
        if not ok:
            keep[i] = False
            dropped += 1
    if dropped:
        reasons.append(f"{dropped} continuity-breaking bar(s)")

    def _mult(v, default=8.0):
        # Re-capped at use (feed6b audit): a mutated 1e12
        # multiple disabled the gate entirely.  The cap is
        # the config's own construction bound.
        num = _safe_float(v)
        return num if num is not None and 0 < num <= 1000.0 \
            else default
    range_mult = _mult(_cfg_attr(cfg, "max_range_atr_mult"))
    gap_mult = _mult(_cfg_attr(cfg, "max_gap_atr_mult"))
    ref_applied = False
    if ref is not None and isinstance(ref, pd.DataFrame) \
            and len(ref) >= 15:
        # Junk ref (duplicate cols, bool/complex/huge values)
        # crashed the gate; a corrupt ref is no context.
        if _frame_meta_dissent14(ref, _norm_key) or (
                isinstance(ref.index, pd.DatetimeIndex)
                and not _index_tz_ok14(ref.index)):
            ref = _empty_bars()
        ref = _snapshot_frame(ref)
        if ref is None:
            ref = _empty_bars()
        ref = ref.loc[:, ~ref.columns.duplicated(keep="first")]
        if all(c in ref.columns for c in ("high", "low", "close")):
            ref = pd.DataFrame(
                {c: _numeric_series(ref[c])
                 for c in ("high", "low", "close")}, index=ref.index)
            # Geometry too (data4b audit): inverted / wide ref
            # rows inflated ATR until the gate passed anything.
            ref = ref[ref.notna().all(axis=1)
                      & (ref > 0).all(axis=1)
                      & (ref <= _MAX_PRICE).all(axis=1)
                      & (ref["high"] >= ref["low"])
                      & (ref["high"] <= ref["low"] * 1.5 + 1.0)
                      & (ref["low"] <= ref["close"])
                      & (ref["close"] <= ref["high"])]
            if isinstance(ref.index, pd.DatetimeIndex):
                # Stamp identity (data5b audit): only bars
                # strictly before the candidate, inside the
                # sane epoch band, deduped, are context.
                if ref.index.tz is None:
                    ref.index = ref.index.tz_localize("UTC")
                ref = ref[ref.index.notna()
                          & (ref.index >= _EPOCH_FLOOR)
                          & (ref.index <= now + _FUTURE_SKEW)
                          & (ref.index < df.index.min())]
                ref = ref[~ref.index.duplicated(keep="last")] \
                    .sort_index()
            else:
                ref = ref.iloc[0:0]
            atr = None
            if len(ref) >= 14:
                tr = pd.concat([
                    ref["high"] - ref["low"],
                    (ref["high"] - ref["close"].shift(1)).abs(),
                    (ref["low"] - ref["close"].shift(1)).abs(),
                ], axis=1).max(axis=1)
                # Median, not mean: one wide ref bar inflated
                # mean ATR until a 50% gap passed (feed5b).
                atr = _safe_float(tr.iloc[-14:].median())
            if atr is not None and atr > 0:
                ref_applied = True
                pc = float(ref["close"].iloc[-1])
                bad_stat = 0
                for i in range(len(df)):
                    if not keep[i]:
                        continue
                    row = ohlc.iloc[i]
                    if float(row["high"] - row["low"]) \
                            > range_mult * atr or abs(
                                float(row["close"]) - pc) \
                            > gap_mult * atr:
                        keep[i] = False
                        bad_stat += 1
                    else:
                        # Only an ACCEPTED bar advances the
                        # anchor (data5b ratchet shape).
                        pc = float(row["close"])
                if bad_stat:
                    reasons.append(
                        f"{bad_stat} implausible bar(s) "
                        f"(range or gap >{range_mult}xATR)")
    if not ref_applied:
        # Self-context (feed5b): sequential median-TR ATR from
        # the batch's own accepted bars.  A 40%-per-bar ramp
        # sits inside the 50% continuity band step by step and
        # is absurd against the batch ATR; rejected bars never
        # advance the anchor or the ATR window.
        trs: list[float] = []
        pc = None
        bad_stat = 0
        for i in range(len(df)):
            if not keep[i]:
                continue
            row = ohlc.iloc[i]
            high, low = float(row["high"]), float(row["low"])
            close = float(row["close"])
            tr = high - low if pc is None else max(
                high - low, abs(high - pc), abs(low - pc))
            if len(trs) >= 14:
                window = sorted(trs[-14:])
                atr = (window[6] + window[7]) / 2.0
                if atr > 0 and (high - low > range_mult * atr
                                or abs(close - pc)
                                > gap_mult * atr):
                    keep[i] = False
                    bad_stat += 1
                    continue
            trs.append(tr)
            pc = close
        if bad_stat:
            reasons.append(
                f"{bad_stat} implausible bar(s) "
                f"(range or gap >{range_mult}x batch ATR)")
    n_rejected = sum(1 for i in range(len(df))
                     if not keep[i] and not superseded[i])
    return df[keep].copy(), n_rejected, reasons


# ---------------------------------------------------------- market hours
def market_closed_now(now: datetime | None = None) -> bool:
    """The engine's own ET-anchored calendar (live.market_hours):
    Sunday 18:00 ET open, Friday 17:00 ET close, daily break and
    holidays computed.  The old fixed-UTC table was an hour wrong
    all winter (Sunday 22:00-23:00Z read open before the first
    bar).  Used only for the staleness grace - never for trading
    decisions."""
    from ..live.market_hours import xauusd_market_open
    return not xauusd_market_open(now)


# ------------------------------------------------------------- live feed
# Captured judge/vocab originals for pin/restore
# (feed16a audit); see _restore_judges16.
_JUDGES16 = tuple(
    (_name, globals()[_name]) for _name in (
        "_CONFUSABLE13", "_fold_key_text13",
        "_fee18_identity", "_fed19_identity",
        
        "_health_authority16", "_honest_norm13",
        "_key_norm_variants13", "_phrase_dissent13",
        "_phrase_hit16", "_phrase_plain16",
        "_redact_encoded13", "_untag13",
        "_CONFUSABLE14", "_CONFUSABLE14_TABLE",
        "_INVISIBLE14", "_LEET14", "_LEET14_L",
        "_BRAILLE14", "_MORSE14", "_SECRET_NORMS14",
        "_NESTED_WORDS14", "_NESTED_VOCAB14_CACHE",
        "_VARIANTS14_CACHE", "_nested_vocab14",
        "_CACHE_SEAL17",
        "_fold14", "_atbash14", "_caesar14",
        "_encoded_forms14", "_decoded14",
        "_key_variants14", "_phrase14", "_phrase14_text",
        "_object_dissent14", "_nested_item14",
        "_nested14", "_descriptor_dissent14",
        "_label_secret14", "_redact_dress14",
        "_frame_meta_dissent14", "_redact",
        "_exact_dict", "_HOMOGLYPHS", "_LEET",
        "_norm_key", "_norm_key_plain", "_ALIAS_RAW",
        "_ALIAS_NORM", "_respelled_keys",
        "normalize_oanda_candles", "sanity_gate"))


class OandaFeed:
    """Live H1 XAU/USD feed over the OANDA v20 practice API.

    Same interface as :class:`PollingFeed` (``warm_start``,
    ``fetch_new``, ``poll_status``, ``poll_interval``). Fetch
    failures never raise to the loop - they back off and report
    through ``poll_status``. Sanity-gate rejections are journaled
    via the status reason so bad data is loud, not silent.
    """

    def __init__(self, cfg: OandaFeedConfig | None = None) -> None:
        self.cfg = cfg or OandaFeedConfig()
        # Identity pinned at construction (feed6r audit): a
        # mutated cfg.granularity="M5" served M5 bars as H1.
        _gran = _cfg_attr(self.cfg, "granularity")
        self._granularity = str.__str__(_gran) \
            if isinstance(_gran, str) \
            and str.__str__(_gran) in VALID_GRANULARITIES \
            else "H1"
        # Pinned copy (feed9b): mutating the stored clock
        # post-init served M5 bars under the H1 name, healthy.
        self._pinned_granularity = self._granularity
        self._failures = 0
        self._last_poll_ok: float | None = None
        self._last_bar_time: pd.Timestamp | None = None
        self._last_error: str | None = None
        self._gate_rejections = 0
        self._gate_note: str | None = None
        self._ref: pd.DataFrame | None = None  # ATR context
        self._account_id: str | None = None
        self._xcheck_note: str | None = None
        self._warm_error: str | None = None

    def _pinned_clock(self):
        # Snapshot once (feed14b audit): a _granularity
        # descriptor flipping after the gate read fetched
        # M5 bars under the gated H1 name.
        stored = getattr(self, "_granularity", None)
        pinned = getattr(self, "_pinned_granularity", None)
        if isinstance(stored, str) \
                and isinstance(pinned, str) \
                and str.__str__(stored) \
                == str.__str__(pinned) \
                and str.__str__(pinned) \
                in VALID_GRANULARITIES:
            return str.__str__(pinned)
        return None

    def _clock_ok(self) -> bool:
        return self._pinned_clock() is not None

    # ------------------------------------------------------------ iface
    @property
    def poll_interval(self) -> float:
        base = _cfg_num(_cfg_attr(self.cfg, "poll_seconds"),
                        300.0, 0.0, 86400.0)
        base = base if base >= 1.0 else 300.0
        cap = _cfg_num(_cfg_attr(self.cfg,
                                 "max_backoff_seconds"),
                       900.0, 0.0, 86400.0)
        cap = cap if cap >= 1.0 else 900.0
        failures = self._failures if isinstance(
            self._failures, int) \
            and not isinstance(self._failures, bool) \
            and self._failures > 0 else 0
        if failures:
            # 2**2000 OverflowError'd the sleep computation;
            # a zero/sub-base cap busy-looped (feed8b audit).
            return max(base,
                       min(base * (2 ** min(failures, 30)), cap))
        return base

    def warm_start(self) -> pd.DataFrame:
        # Read once (feed7b audit): a warm_bars property
        # flipping 2000->3 between the fetch count and the
        # thin-warm floor read a 3-bar warm healthy.
        want = _cfg_attr(self.cfg, "warm_bars", 2000)
        want = want if isinstance(want, int) \
            and not isinstance(want, bool) \
            and 1 <= int.__int__(want) <= 5000 else 2000
        want = int.__int__(want)
        gran = self._pinned_clock()
        if gran is None:
            self._warm_error = "feed clock unreadable/swapped"
            self._note_failure(self._warm_error)
            return _empty_bars()
        try:
            df = fetch_oanda(_PINNED_INSTRUMENT, gran,
                             count=want)
            df, rej, why = sanity_gate(
                df, None, self.cfg, granularity=gran)
            self._note_gate(rej, why)
            if len(df) and _cfg_attr(
                    self.cfg, "cross_check", True) is not False:
                # Warm cross-check (feed9b): a foreign-scale
                # series (EURUSD-as-gold) warmed healthy whole;
                # only fetch_new ever compared live pricing.
                self._cross_check()
            # Copy: the caller owns the returned frame; mutating
            # it poisoned the ATR reference (data4b audit).
            self._ref = df.copy()
            if len(df) == 0:
                # Zero bars is not a successful warm start:
                # poll_status read ok True on an empty frame.
                self._warm_error = "warm start returned no bars"
                self._note_failure(self._warm_error)
            else:
                # Thin warm (feed6b audit): 3 bars against a
                # 2000-bar warm contract read healthy.  Served
                # degraded, named; only a full warm clears it
                # (MT5 warm-error shape).
                floor = min(want, max(20, want // 2))
                if len(df) < floor:
                    self._warm_error = (
                        f"short warmup depth {len(df)}/{want}")
                    self._note_failure(self._warm_error)
                    if self._last_bar_time is None:
                        self._last_bar_time = df.index[-1]
                else:
                    self._warm_error = None
                    self._note_success(df)
        except Exception as exc:
            self._note_failure(str(exc))
            df = _empty_bars()
        return df

    def fetch_new(self, since: pd.Timestamp) -> pd.DataFrame:
        cursor = _cursor_or_none(since)
        if cursor is None:
            # Junk/future/int cursor matched nothing yet
            # note_success reset failures: poll read ok while
            # no bar ever delivered.  Named failure, no fetch.
            self._note_failure("unreadable/future cursor")
            return _empty_bars()
        gran = self._pinned_clock()
        if gran is None:
            self._note_failure("feed clock unreadable/swapped")
            return _empty_bars()
        try:
            df = fetch_oanda(_PINNED_INSTRUMENT, gran,
                             count=500)
            if not isinstance(df, pd.DataFrame) \
                    or not isinstance(df.index, pd.DatetimeIndex):
                raise TypeError("fetch returned a junk frame")
            if len(df) == 0:
                # Empty fetch is a failed fetch (feed5b, poll
                # feed4c parity): it reset backoff and read
                # healthy while delivering nothing.
                self._note_failure(
                    "empty fetch (no bars delivered)")
                return _empty_bars()
            # Backfill hole (feed6b audit): cursor far behind
            # the fetched window — serving the recent chunk
            # welded a silent hole into the loop frame and
            # counted success.  A stale series ending long
            # before the cursor is the same refusal.  Weekend
            # closures stay inside the allowance.
            _period = _GRANULARITY_PERIOD_S.get(gran, 3600)
            _allow = pd.Timedelta(
                seconds=max(4 * 86400.0, 3.0 * _period))
            if df.index[0] > cursor + _allow \
                    or df.index[-1] < cursor - _allow:
                self._note_failure(
                    "fetch window does not reach cursor "
                    f"{cursor} (window {df.index[0]}.."
                    f"{df.index[-1]}) — backfill hole, "
                    "warm restart required")
                return _empty_bars()
            # gate the bars the loop hasn't seen yet (overlap was
            # gated when new; OANDA revises recent candles and
            # re-gating revisions is noise, not signal)
            candidate = df[df.index > cursor]
            gated, rej, why = sanity_gate(
                candidate, self._ref, self.cfg,
                granularity=gran)
            self._note_gate(rej, why)
            max_rej = _cfg_attr(self.cfg,
                                "max_rejections_per_batch", 3)
            if not isinstance(max_rej, int) \
                    or isinstance(max_rej, bool) \
                    or not 0 <= int.__int__(max_rej) <= 100000:
                # Re-capped at use (feed9b): a mutated 1e9 cap
                # honoured a poisoned batch whole.
                max_rej = 3
            else:
                max_rej = int.__int__(max_rej)
            if rej > max_rej:
                # data looks poisoned: treat the whole batch as failed
                self._note_failure(
                    f"sanity gate rejected {rej} bars: "
                    + "; ".join(why))
                return _empty_bars()
            # Only an explicit False disables the cross-check:
            # a mutated junk value silently switched it off
            # and the feed read healthy unchecked (data5b).
            if _cfg_attr(self.cfg, "cross_check", True) is not False:
                self._cross_check()
            if len(gated):
                if self._ref is not None and len(self._ref):
                    merged = pd.concat([self._ref, gated])
                    merged = merged.sort_index()
                    merged = merged[
                        ~merged.index.duplicated(keep="last")]
                    self._ref = merged.iloc[-2000:]
                else:
                    self._ref = gated.copy()
            # Freshness stamp from bars actually accepted
            # (overlap + gated), never from a rejected
            # candidate: its stamp advanced _last_bar_time
            # and the feed read healthy on a bar it refused
            # to deliver (data5b audit).
            if rej and len(gated) == 0 \
                    and bool((df.index > cursor).any()):
                # Every new bar rejected: not a success — the
                # success stamp/backoff must not reset on a
                # poisoned batch (feed5b).
                self._note_failure(
                    f"sanity gate rejected all {rej} new bar(s): "
                    + "; ".join(why))
                return _empty_bars()
            accepted = df[df.index <= cursor]
            if len(gated):
                accepted = pd.concat([accepted, gated]) \
                    .sort_index()
            self._note_success(accepted)
        except Exception as exc:
            self._note_failure(str(exc))
            return _empty_bars()
        return gated

    def poll_status(self) -> dict:
        if not isinstance(getattr(self, "cfg", None),
                          OandaFeedConfig):
            # Junk/replaced cfg (feed6r audit) crashed status
            # into the loop; unreadable config is not healthy.
            return {"ok": False, "reason": "feed config unreadable"}
        if not self._clock_ok():
            return {"ok": False,
                    "reason": "feed clock unreadable/swapped"}
        now = time.time()
        if self._last_poll_ok is None:
            # Never hide the failure: before the first success the
            # real error is the ONLY diagnostic, so surface it always.
            # (Previously this returned a bare "no successful poll yet"
            # and swallowed _last_error, making the D1 failure
            # undiagnosable for its whole lifetime.)
            reason = "no successful poll yet"
            if self._last_error:
                reason += f" (last error: {_redact(self._last_error)})"
            return {"ok": False, "reason": reason}
        last_ok = _safe_float(self._last_poll_ok)
        if last_ok is None or last_ok > now + 300.0:
            return {"ok": False,
                    "reason": "last poll stamp unreadable/future"}
        idle = (now - last_ok) / 60.0
        _stale_poll_raw = _cfg_attr(
            self.cfg, "stale_poll_minutes", _CFG_DEAD)
        if _stale_poll_raw is _CFG_DEAD:
            return {"ok": False,
                    "reason": "feed config unreadable"}
        if idle > _cfg_num(_stale_poll_raw, 30.0, 0.0, 10080.0):
            return {"ok": False,
                    "reason": f"no successful poll for {idle:.0f} min "
                              f"(last error: "
                              f"{_redact(self._last_error)})"}
        _rej = getattr(self, "_gate_rejections", 0)
        if self._gate_note or (isinstance(_rej, int)
                               and not isinstance(_rej, bool)
                               and _rej > 0):
            # Note alone (feed7b audit): zeroing the stored
            # rejection count cleared gate health; count
            # alone (feed8b audit): clearing the note did too.
            _note = str.__str__(self._gate_note) \
                if isinstance(self._gate_note, str) \
                and str.__str__(self._gate_note) \
                else f"{_rej} rejected bar(s)"
            return {"ok": False,
                    "reason": f"sanity gate: {_redact(_note)}"}
        if self._xcheck_note:
            return {"ok": False,
                    "reason": _redact(self._xcheck_note)}
        if getattr(self, "_warm_error", None):
            return {"ok": False,
                    "reason": _redact(self._warm_error)}
        if self._last_bar_time is None:
            return {"ok": False, "reason": "no bars yet",
                    "consecutive_failures": self._failures}
        bar_ts = _stamp_or_none(self._last_bar_time)
        if bar_ts is None:
            return {"ok": False,
                    "reason": "newest bar stamp unreadable"}
        age_h = (datetime.now(timezone.utc)
                 - bar_ts.to_pydatetime()).total_seconds() / 3600.0
        stale_h = _cfg_num(
            _cfg_attr(self.cfg, "stale_bar_hours"),
            8.0, 0.0, 8760.0)
        # Weekend grace is bounded (data4b audit): an ancient
        # bar read fresh forever while the market was closed.
        # The longest real closure spans ~5 days.
        if _cfg_attr(self.cfg, "weekend_grace") is True:
            try:
                _closed = market_closed_now()
            except Exception:  # noqa: BLE001 — no grace on a
                _closed = False  # dead calendar, never a crash
            if _closed:
                stale_h = max(stale_h, 120.0)
        if age_h < -(60.0 / 3600.0) or age_h > stale_h:
            return {"ok": False,
                    "reason": f"newest closed bar is {age_h:.1f}h old"}
        return {"ok": True, "reason": None,
                "consecutive_failures": self._failures}

    # ---------------------------------------------------------- helpers
    def _note_success(self, df: pd.DataFrame) -> None:
        self._failures = 0
        self._last_error = None
        self._last_poll_ok = time.time()
        if isinstance(df, pd.DataFrame) and len(df) \
                and isinstance(df.index, pd.DatetimeIndex):
            ts = _stamp_or_none(df.index[-1])
            # Monotonic: an older frame regressed the bar
            # clock; a future stamp read fresh forever.  A
            # mutated junk _last_bar_time crashed the compare
            # into the loop (data5b audit) — unreadable state
            # is absent state.
            prev = _stamp_or_none(self._last_bar_time)
            if ts is not None \
                    and ts <= pd.Timestamp.now(tz="UTC") + _FUTURE_SKEW \
                    and (prev is None or ts > prev):
                self._last_bar_time = ts

    def _note_failure(self, error: str) -> None:
        failures = getattr(self, "_failures", 0)
        self._failures = (failures + 1
                          if isinstance(failures, int)
                          and not isinstance(failures, bool)
                          and 0 <= failures < 10 ** 6 else 1)
        self._last_error = _redact(error)

    def _note_gate(self, rejected: int, reasons: list[str]) -> None:
        self._gate_rejections = rejected
        self._gate_note = "; ".join(reasons) if reasons else None

    def _cross_check(self) -> None:
        """Forming candle close vs live pricing mid.

        Both are OANDA's own "right now", seconds apart: the forming
        H1 bar's latest price against the pricing endpoint's mid. Any
        real divergence means the candles endpoint is lying (the
        2026-10-11 yfinance incident shape) — halt instead of trading
        on it. A failed cross-check (pricing endpoint down) is noted
        but does not halt; the sanity gate already ran.
        """
        self._xcheck_note = None
        gran = self._pinned_clock()
        if gran is None:
            self._xcheck_note = (
                "pricing cross-check failed: feed clock "
                "unreadable/swapped")
            return
        try:
            if self._account_id is None:
                self._account_id = self._discover_account()
            mid, _ts = fetch_pricing_mid(_PINNED_INSTRUMENT,
                                         self._account_id)
            # The pricing stamp is evidence, not decoration
            # (data5b audit): a stale/future quote agreeing
            # by coincidence proved nothing about "right
            # now".  An unparseable stamp is likewise not
            # current evidence.
            _pts = _stamp_or_none(_ts) \
                if isinstance(_ts, str) else None
            _age = None if _pts is None else (
                datetime.now(timezone.utc)
                - _pts.to_pydatetime()).total_seconds()
            _allow = 900.0
            _closed = False
            if _cfg_attr(self.cfg, "weekend_grace") is True:
                try:
                    _closed = market_closed_now()
                except Exception:  # noqa: BLE001
                    _closed = False
            if _closed:
                # Friday's last quote is the honest "now"
                # all weekend, bounded like the bar grace.
                _allow = 120.0 * 3600.0
            if _age is None or _age > _allow or _age < -60.0:
                self._xcheck_note = (
                    "pricing cross-check failed: pricing stamp "
                    "not current")
                return
            forming = fetch_oanda(_PINNED_INSTRUMENT, gran,
                                  count=2, complete_only=False)
            if len(forming) == 0:
                # Empty forming reply (feed8b audit): the
                # candles endpoint contradicting the batch it
                # just served cleared the cross-check whole.
                self._xcheck_note = (
                    "pricing cross-check failed: no forming bar")
                return
            # The forming stamp is evidence too (feed5b): a
            # 30-day-old forming bar agreeing by coincidence
            # proved nothing about "right now".
            _fage = (datetime.now(timezone.utc)
                     - forming.index[-1].to_pydatetime()
                     ).total_seconds()
            _period = _GRANULARITY_PERIOD_S.get(gran, 3600)
            if _fage > _allow + _period or _fage < -60.0:
                self._xcheck_note = (
                    "pricing cross-check failed: forming bar "
                    f"stamp not current ({forming.index[-1]})")
                return
            fclose = float(forming["close"].iloc[-1])
        except Exception as exc:  # noqa: BLE001
            # A junk account id silently read ok forever; a
            # transient pricing outage still does not halt.
            # Identity/corrupt/halted evidence (feed6r audit)
            # is not an outage: swallowing it cleared the note
            # and the feed read healthy unchecked.
            _msg = str(exc).lower()
            if any(m in _msg for m in (
                    "account", "mismatch", "corrupt",
                    "not tradeable", "unparseable", "invalid")):
                self._xcheck_note = (
                    "pricing cross-check failed: "
                    f"{_redact(exc)}")
                if "account" in _msg:
                    self._account_id = None
            return
        frac = _cfg_num(
            _cfg_attr(self.cfg, "max_price_diverge_frac"),
            0.002, 0.0, 1.0)
        if not (math.isfinite(mid) and math.isfinite(fclose)
                and mid >= _MIN_PRICE and fclose >= _MIN_PRICE):
            self._xcheck_note = (
                "pricing cross-check failed: corrupt mid/close")
            return
        div = abs(mid - fclose) / fclose
        if not math.isfinite(div) or div > frac:
            self._xcheck_note = (
                f"pricing cross-check failed: forming bar {fclose:.1f} "
                f"vs live mid {mid:.1f} ({div:.2%} apart)")

    def _discover_account(self) -> str:
        return _discover_account_id()


# -------------------------------------------------- multi-timeframe feed
#: The hierarchy's timeframe stack: D1 bias -> H4 zones -> H1 trigger
#: -> M15/M30 entry clock -> M5 QM leg.  The multi feed serves all of
#: them; the loop evaluates one tick over the whole stack.
STACK_TFS: tuple[str, ...] = ("D1", "H4", "H1", "M15", "M30", "M5")

#: Warm-start depth per TF (OANDA caps one request at 5000 bars).
_WARM_BARS: dict[str, int] = {
    "D1": 600, "H4": 1200, "H1": 2000, "M15": 2500, "M30": 2500,
    "M5": 3000,
}

#: A bar is stale if the newest closed bar is older than this, per TF.
#: H4/D1 bars legitimately sit for hours (a D1 bar can be ~24h old);
#: the single-TF 8h default would flag them stale every day.
_STALE_BAR_HOURS: dict[str, float] = {
    "D1": 36.0, "H4": 12.0, "H1": 8.0, "M15": 3.0, "M30": 4.0, "M5": 2.0,
}


@dataclass
class MultiOandaFeedConfig:
    instrument: str = INSTRUMENT
    granularities: tuple[str, ...] = STACK_TFS
    poll_seconds: float = 300.0
    stale_poll_minutes: float = 30.0
    max_backoff_seconds: float = 900.0
    max_range_atr_mult: float = 8.0
    max_gap_atr_mult: float = 8.0
    max_price_diverge_frac: float = 0.002
    max_rejections_per_batch: int = 3

    def __post_init__(self) -> None:
        _clean_instrument(self)
        _val = self.granularities
        if isinstance(_val, str):
            _val = (_val,) if _val.strip() else ()
        try:
            _items = tuple(dict.fromkeys(
                str.__str__(t).strip() for t in _val
                if isinstance(t, str)
                and str.__str__(t).strip()
                in VALID_GRANULARITIES))
        except TypeError:
            _items = ()
        # granularities="H1" used to build feeds 'H' and '1'.
        self.granularities = _items or STACK_TFS
        _clean_feed_num(self, "poll_seconds", 300.0, 1.0,
                        86400.0)
        _clean_feed_num(self, "stale_poll_minutes", 30.0, 0.0,
                        10080.0, lo_exclusive=True)
        _clean_feed_num(self, "max_backoff_seconds", 900.0,
                        1.0, 86400.0)
        _clean_feed_num(self, "max_range_atr_mult", 8.0, 0.0,
                        1000.0, lo_exclusive=True)
        _clean_feed_num(self, "max_gap_atr_mult", 8.0, 0.0,
                        1000.0, lo_exclusive=True)
        _clean_feed_num(self, "max_price_diverge_frac", 0.002,
                        0.0, 1.0, lo_exclusive=True)
        _clean_feed_int(self, "max_rejections_per_batch", 3,
                        0, 100000)


class MultiOandaFeed:
    """All-timeframe OANDA feed: one :class:`OandaFeed` per granularity.

    The live loop's hierarchy needs D1/H4/H1/M15/M30/M5 together —
    never H1 alone.  Each TF keeps its own sanity gate, ATR context,
    failure backoff, and staleness clock (H4/D1 bars are not "stale"
    at 8h).  The pricing cross-check runs on H1 only.

    Interface (superset of the single-TF feed):

    - ``warm_start_all() -> {tf: DataFrame}`` — full history per TF.
    - ``fetch_new_all(since_by_tf) -> {tf: DataFrame}`` — closed bars
      with ``index > since_by_tf[tf]`` per TF (a TF missing from
      ``since_by_tf`` returns its latest 500 bars; the stack's
      forward-only append dedupes them).
    - ``warm_start()`` / ``fetch_new(since)`` — H1 only, the legacy
      single-TF interface, so old callers keep working.
    - ``poll_status()`` — ok iff EVERY TF feed is ok; the reason
      names the first failing TF.
    - ``poll_interval`` — the H1 cadence (the loop is H1-driven; M5
      bars accumulate between ticks).
    """

    def __init__(self, cfg: MultiOandaFeedConfig | None = None) -> None:
        self.cfg = cfg or MultiOandaFeedConfig()
        self.feeds: dict[str, OandaFeed] = {}
        # Re-sanitized at use: a mutated granularities="H1"
        # built feeds 'H' and '1'; junk built nonsense TFs.
        _grans = self.cfg.granularities
        if isinstance(_grans, str):
            _grans = (_grans,) if _grans.strip() else ()
        try:
            _grans = tuple(dict.fromkeys(
                str.__str__(t).strip() for t in _grans
                if isinstance(t, str)
                and str.__str__(t).strip()
                in VALID_GRANULARITIES))
        except TypeError:
            _grans = ()
        self.cfg.granularities = _grans or STACK_TFS
        self._tfs = tuple(self.cfg.granularities)
        for tf in self.cfg.granularities:
            self.feeds[tf] = OandaFeed(OandaFeedConfig(
                instrument=_PINNED_INSTRUMENT, granularity=tf,
                warm_bars=_WARM_BARS.get(tf, 2000),
                poll_seconds=self.cfg.poll_seconds,
                stale_poll_minutes=self.cfg.stale_poll_minutes,
                stale_bar_hours=_STALE_BAR_HOURS.get(tf, 8.0),
                max_backoff_seconds=self.cfg.max_backoff_seconds,
                max_range_atr_mult=self.cfg.max_range_atr_mult,
                max_gap_atr_mult=self.cfg.max_gap_atr_mult,
                max_price_diverge_frac=self.cfg.max_price_diverge_frac,
                max_rejections_per_batch=self.cfg.max_rejections_per_batch,
                cross_check=(tf == "H1")))

    def _roster_ok(self) -> bool:
        # Stored-vs-claimed (feed7b audit): the feeds roster
        # swapped for a fake ok feed read healthy whole.
        feeds = getattr(self, "feeds", None)
        tfs = getattr(self, "_tfs", None)
        if not isinstance(feeds, dict) or not tfs:
            return False
        stored = dict(dict.items(feeds))
        # Exact type (feed8b audit): an OandaFeed subclass
        # roster lying ok/warm read healthy whole.
        return set(stored) == set(tfs) and all(
            type(stored[tf]) is OandaFeed
            and stored[tf]._pinned_clock() == tf
            for tf in tfs)

    # ------------------------------------------------------------ iface
    @property
    def poll_interval(self) -> float:
        h1 = self.feeds.get("H1") if self._roster_ok() else None
        return h1.poll_interval if h1 is not None \
            else max(1.0, _cfg_num(
                _cfg_attr(self.cfg, "poll_seconds"),
                300.0, 0.0, 86400.0))

    def warm_start_all(self) -> dict[str, pd.DataFrame]:
        if not self._roster_ok():
            return {tf: _empty_bars()
                    for tf in getattr(self, "_tfs", ())}
        return {tf: feed.warm_start() for tf, feed in
                dict(dict.items(self.feeds)).items()}

    def fetch_new_all(self, since_by_tf: dict | None = None
                      ) -> dict[str, pd.DataFrame]:
        # Exact stored cursors (feed9b): a lying dict .get
        # minted a cursor per TF; a respelled TF key beside
        # the honest one is ambiguous evidence.
        if since_by_tf is not None \
                and not isinstance(since_by_tf, dict):
            # Container cursors (feed14b audit): a
            # generator/list of (tf, cursor) pairs was
            # dropped whole and every TF epoch-fetched.
            return {tf: _empty_bars()
                    for tf in getattr(self, "_tfs", ())}
        if since_by_tf is None:
            since_by_tf = {}
        else:
            # A descriptor-dissent / duplicate cursor
            # dict is absent evidence, never an epoch
            # fetch (feed14b audit).
            since_by_tf = _exact_dict(since_by_tf)
            if since_by_tf is None:
                return {tf: _empty_bars() for tf in
                        getattr(self, "_tfs", ())}
        if _respelled_keys(since_by_tf, set(
                getattr(self, "_tfs", ()))):
            return {tf: _empty_bars()
                    for tf in getattr(self, "_tfs", ())}
        out: dict[str, pd.DataFrame] = {}
        if not self._roster_ok():
            return {tf: _empty_bars()
                    for tf in getattr(self, "_tfs", ())}
        for tf, feed in dict(dict.items(self.feeds)).items():
            since = since_by_tf.get(tf)
            if since is None:
                # No cursor for this TF: return the latest 500 bars;
                # the stack's forward-only append dedupes what it
                # already holds, so this can never rewind it.
                since = _EPOCH_FLOOR
            out[tf] = feed.fetch_new(since)
        return out

    def warm_start(self) -> pd.DataFrame:
        h1 = self.feeds.get("H1") if self._roster_ok() else None
        if h1 is None:
            _log.warning("MultiOandaFeed has no H1 feed")
            return _empty_bars()
        return h1.warm_start()

    def fetch_new(self, since: pd.Timestamp) -> pd.DataFrame:
        h1 = self.feeds.get("H1") if self._roster_ok() else None
        if h1 is None:
            return _empty_bars()
        return h1.fetch_new(since)

    def poll_status(self) -> dict:
        if not self._roster_ok():
            return {"ok": False,
                    "reason": "TF feed roster unreadable/swapped"}
        for tf, feed in dict(dict.items(self.feeds)).items():
            try:
                status = feed.poll_status()
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "reason": f"{tf}: {_redact(exc)}",
                        "tf": tf}
            if not isinstance(status, dict) \
                    or status.get("ok") is not True:
                return {"ok": False,
                        "reason": f"{tf}: "
                                  f"{_redact(status.get('reason'))}",
                        "tf": tf}
        return {"ok": True, "reason": None}
