"""XAUUSD H1 data via GC=F (COMEX front-month gold futures) on yfinance.

Fetches 2 years of hourly bars once and caches them as CSV under the
repo's ``data/`` directory (git-ignored).  GC=F is a futures proxy for
spot XAUUSD — spreads/rolls differ slightly from a spot feed.

When the cache is absent and yfinance is unavailable (or the fetch
fails), the loader falls back to the vendored OANDA spot feed
(``data/OANDA_XAU_USD_H1_20241001_20261012.csv``, shipped with the
repo) — same shape, recorded in ``df.attrs["feed"]``.  The vendored
feed is NEVER written into the GCF cache path: spot bars must not
be mislabelled as futures.
"""
from __future__ import annotations

import base64 as _b64
import binascii as _binascii
import codecs as _codecs
import csv as _csv
import datetime as _dt
import html as _html
import io
import logging
import os
import re
import stat
import tempfile
import unicodedata
from pathlib import Path
from types import MappingProxyType as _MappingProxy
from urllib.parse import unquote as _unquote

import numpy as np
import pandas as pd

from ..intelligence.data import (
    MAX_CSV_BYTES,
    MAX_CSV_COLUMNS,
    MAX_CSV_LINE,
    MAX_FRAME_COLUMNS,
    claim_columns_ok,
    plain_numeric_dtype,
    plain_tz,
    redact_secrets,
    sound_bars,
    symbol_scale_ok,
)

logger = logging.getLogger(__name__)


def _pin_machinery():
    """Snapshot module vocab/code/defaults before an external
    callback (vendor download, __fspath__, log handler): a
    callback rebinding _SYMBOL_BAND / _scale_ok.__code__ /
    load_gold_h1.__defaults__ mid-load must not change the
    gates the returned tape is judged by, or the next call
    (data14a).  Entry state is pinned, so a caller's own
    monkeypatch before the call still stands."""
    pinned = {}
    for name, value in list(globals().items()):
        if name.startswith("__"):
            continue
        if type(value) is dict:
            value = dict(value)
        elif type(value) is list:
            value = list(value)
        elif type(value) is set:
            value = set(value)
        pinned[name] = value
    fns = {}
    for value in pinned.values():
        if callable(value) \
                and getattr(value, "__module__", None) == __name__ \
                and hasattr(value, "__code__"):
            fns[id(value)] = (value, value.__code__,
                              value.__defaults__,
                              value.__kwdefaults__)
    return pinned, fns


def _restore_machinery(pin) -> None:
    pinned, fns = pin
    g = globals()
    for name in list(g):
        if name not in pinned and not name.startswith("__"):
            del g[name]
    for name, value in pinned.items():
        if type(value) is dict:
            value = dict(value)
        elif type(value) is list:
            value = list(value)
        elif type(value) is set:
            value = set(value)
        g[name] = value
    for fn, code, defaults, kwdefaults in fns.values():
        fn.__code__ = code
        fn.__defaults__ = defaults
        fn.__kwdefaults__ = kwdefaults


def _warn(message, *args) -> None:
    pin = _pin_machinery()
    try:
        logger.warning(message, *args)
    finally:
        _restore_machinery(pin)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CACHE = REPO_ROOT / "data" / "GCF_H1_2y.csv"
#: Vendored OANDA spot H1 feed, shipped with the repo (2024-10-01 ->
#: 2026-10-11).  The fallback when the GC=F cache is absent and
#: yfinance cannot fetch — the GC=F cache is a git-ignored fetch
#: artifact that never ships, so a fresh checkout has no cache.
VENDORED_OANDA_H1 = REPO_ROOT / "data" / "OANDA_XAU_USD_H1_20241001_20261012.csv"

OHLCV = ["open", "high", "low", "close", "volume"]

#: Magnitude caps mirroring intelligence.data.sound_bars: a finite
#: 1e308 price/volume is corrupt data, not a measurement.
_MAX_PRICE = 1e7
#: Below the smallest measured point (1e-7) a price/spread is
#: an epsilon/denormal fabrication, not a measurement.
_MIN_PRICE = 1e-7
_MAX_VOLUME = 1e15
_EPOCH_FLOOR = pd.Timestamp("1980-01-01", tz="UTC")
_TIME_CEIL = pd.Timestamp("2100-12-31", tz="UTC")
_NUMERIC_STR = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$")
# Full ASCII instant only: "now"/"today" read the wall clock,
# "12:00" fabricated today, "2026-01-05" guessed midnight and
# "+00:60" normalized to another offset (data9a).
_INSTANT_STR = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}"
    r"(:[0-9]{2}(\.[0-9]{1,9})?)?"
    r"\s*(Z|(?P<off>[+-][0-9]{2}:?[0-9]{2}))?$")


def _instant_text(v) -> bool:
    if type(v) is not str or not v.isascii():
        return False
    m = _INSTANT_STR.match(v.strip())
    if not m:
        return False
    off = m.group("off")
    if off:
        digits = off[1:].replace(":", "")
        oh, om = int(digits[:2]), int(digits[2:])
        if om > 59 or oh * 60 + om > 14 * 60:
            return False
    return True

_HOMOGLYPHS = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0445": "x", "\u0443": "y", "\u0456": "i",
    "\u0458": "j", "\u0455": "s", "\u04bb": "h", "\u043c": "m",
    "\u043d": "h", "\u0442": "t", "\u043a": "k", "\u0432": "b",
    "\u03bf": "o", "\u03b1": "a", "\u03b5": "e", "\u03c1": "p",
    "\u03c4": "t", "\u03bd": "v", "\u03ba": "k", "\u03c7": "x",
    # Dotless-i / slashed-o / stroked-l / Armenian-o twins
    # ("hıgh", "vølume", "cłose", "օpen") folded apart from
    # the real column and served beside it (data10a).
    "\u0131": "i", "\u00f8": "o", "\u0142": "l",
    "\u0585": "o", "\u0251": "a", "\u0261": "g",
    # Small-capital twins ("ᴏᴘᴇɴ") render as the plain
    # letter; NFKD does not fold them (data11a).
    "\u1d00": "a", "\u0299": "b", "\u1d04": "c",
    "\u1d05": "d", "\u1d07": "e", "\ua730": "f",
    "\u0262": "g", "\u029c": "h", "\u026a": "i",
    "\u1d0a": "j", "\u1d0b": "k", "\u029f": "l",
    "\u1d0d": "m", "\u0274": "n", "\u1d0f": "o",
    "\u1d18": "p", "\u0280": "r", "\ua731": "s",
    "\u1d1b": "t", "\u1d1c": "u", "\u1d20": "v",
    "\u1d21": "w", "\u028f": "y", "\u1d22": "z",
})


_LEET = str.maketrans({
    "0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t",
    "@": "a", "$": "s", "!": "i"})


_DISSENT_STEMS = _MappingProxy({
    "open": "open", "opening": "open", "opens": "open",
    "high": "high", "highest": "high", "highs": "high",
    "low": "low", "lowest": "low", "lows": "low",
    "close": "close", "closing": "close", "closes": "close",
    "volume": "volume", "spread": "spread", "bid": "bid",
    "ask": "ask", "symbol": "symbol",
    "instrument": "instrument", "ticker": "ticker",
    "currency": "currency", "units": "units",
    "unit": "unit", "timezone": "timezone", "tz": "tz",
    "pair": "pair", "asset": "asset",
    "underlying": "underlying", "contract": "contract",
    "basecurrency": "base_currency",
    "quotecurrency": "quote_currency",
    "utcoffset": "utc_offset", "pass": "pass", "pwd": "pwd",
    "passwd": "passwd", "passphrase": "passphrase",
    "password": "password", "token": "token",
    "secret": "secret"})
_AUTHORITY_STEMS = _MappingProxy({
    k: v for k, v in _DISSENT_STEMS.items()
    if v not in ("volume", "spread", "bid", "ask", "pass",
                 "pwd", "passwd", "passphrase", "password",
                 "token", "secret")})

# Encoded/forged dissent (data15a): chunked (space/newline/
# tab/hyphen) base64/hex, NATO phonetic, braille and
# base32hex spellings of a bar/identity stem, and forged-
# authority twins (official/verified/canonical/true/
# certified/trusted/genuine + stem, composed with the
# encodings), beside the honest column are the same second
# voice.  Only a decoding landing exactly on a stem
# dissents, so honest fields, near-miss encodings and the
# 139 registry names never decode into a twin they are
# not; official_volume / true_range / canonical_form stay
# honest extras.  Vocab is immutable and captured by
# reference: a container/value callback rebinding it
# mid-load must not widen the judge.
_NATO_WORDS = _MappingProxy({
    "alpha": "a", "bravo": "b", "charlie": "c", "delta": "d",
    "echo": "e", "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j", "kilo": "k",
    "lima": "l", "mike": "m", "november": "n", "oscar": "o",
    "papa": "p", "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whiskey": "w", "xray": "x", "yankee": "y", "zulu": "z"})
_BRAILLE_LETTERS = _MappingProxy(dict(zip(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵",
    "abcdefghijklmnopqrstuvwxyz")))
_AUTHORITY_WORDS = frozenset((
    "official", "authoritative", "verified", "certified",
    "canonical", "true", "genuine", "trusted",
    "definitive", "authentic",
    # Synonym claims (data16a): a real/actual/approved/
    # validated/accredited/confirmed/recognized/vetted/
    # proven close beside the honest one claims the same
    # forged authority in plain English.  Volume/spread/
    # bid/ask stay excluded from authority stems, so
    # real_volume / approved_volume stay honest extras.
    "real", "actual", "approved", "validated",
    "authorised", "authorized", "attested", "endorsed",
    "sanctioned", "legitimate", "legit", "officially",
    "accredited", "confirmed", "recognized",
    "recognised", "vetted", "proven",
    # Round17 synonyms (data17): accepted/ratified/
    # licensed/registered/notarized/witnessed/sealed/
    # stamped close claims the same forged authority.
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    # Round18 synonyms (data18): decreed/ordained/
    # blessed/anointed/canonized/enshrined/promulgated/
    # gazetted/countersigned/sworn/underwritten/
    # guaranteed/warranted/crowned/enthroned/
    # initialled/pledged/bonded close claims the same
    # forged authority in either order.
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned",
    "initialled", "pledged", "bonded",
    # Round19 synonyms (data19): mandated/
    # commissioned/inaugurated/proclaimed/chartered/
    # credentialed/legitimized/legitimised/conclusive/
    # irrevocable/binding/sovereign/supreme/imperial/
    # consecrated/sanctified/empowered/designated/
    # appointed/declared/hallowed/exalted/entrusted/
    # delegated close claims the same forged
    # authority in either order.
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign", "supreme",
    "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated"))
_CHUNK_SEPS = " \t\r\n-_./:;|,"
# Morse dress (data16a): dot/dash tokens (unicode dash
# and dot variants included) spelling a stem or an
# authority claim are the same second voice.
_MORSE_LETTERS = _MappingProxy({
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z"})


def _transformed(words, caesar_min):
    """Reversed/rot13/atbash spellings (caesar shifts for
    longer words only: a shifted "open" is the honest
    word "stir", atbash "low" is "old" — short words
    stay plain, data16a)."""
    out = {}
    for word, stem in words.items():
        if len(word) < 4:
            continue
        forms = [word[::-1],
                 "".join(chr(219 - ord(c)) for c in word)]
        shifts = range(1, 26) if len(word) >= caesar_min \
            else (13,)
        forms += ["".join(
            chr((ord(c) - 97 + k) % 26 + 97) for c in word)
            for k in shifts]
        for form in forms:
            if form not in words:
                out.setdefault(form, stem)
    return _MappingProxy(out)


_TRANSFORMED_STEMS = _transformed(_DISSENT_STEMS, 5)
_TRANSFORMED_AUTHORITY = _transformed(
    {w: w for w in _AUTHORITY_WORDS}, 6)
_AUTHORITY_VOCAB = _MappingProxy(
    {w: w for w in _AUTHORITY_WORDS})
_SECRET_DRESS_RE = re.compile(
    r"(?i)\b(passphrase|passwd|password|pass|pwd)(?![a-z])"
    r"(?:\s*(?:is|:|=)\s*|\s+"
    r"|[-_](?!(?:rate|changed|count|length|policy)"
    r"(?![a-z])))"
    r"(?=[^\s\"\',}]{8,}|[^\s\"\',}]*\d)"
    r"[^\s\"\',}]{4,}")
_HONEST_DRESS_RE = re.compile(
    r"(?i)\b(?:pass_rate|pwd_changed_at|password_length"
    r"|pass_count|pwd_count)\s*[:=]\s*[^\s\"\',}]+")


def _redact(text, _base=redact_secrets,
            _dress=_SECRET_DRESS_RE,
            _honest=_HONEST_DRESS_RE) -> str:
    """redact_secrets plus pass/pwd/passwd dress (data15a):
    "pass is <v>" / "pwd: <v>" / "pass=<v>.zip" leaked
    through the shared redactor, whose key list stops at
    password/passwd with [:=].  The value floor (length or
    a digit) keeps "pass rate rose" honest prose intact,
    and honest pass_rate / pwd_changed_at assignments are
    sheltered from both redactors."""
    def _sub(m):
        return m.group(0)[:len(m.group(1))] + "=[redacted]"
    text = str(text)
    sentinel = next(
        (chr(c) for c in range(0xE000, 0xE100)
         if chr(c) not in text), None)
    sheltered = []
    if sentinel is not None:
        def _shelter(m):
            sheltered.append(m.group(0))
            return f"{sentinel}{len(sheltered) - 1}{sentinel}"
        text = _honest.sub(_shelter, text)
    out = _dress.sub(_sub, _base(_dress.sub(_sub, text)))
    if sentinel is not None:
        for i, kept in enumerate(sheltered):
            out = out.replace(f"{sentinel}{i}{sentinel}", kept)
    return out


def _decoded_stem(s, _stems=_DISSENT_STEMS, _depth=0):
    """Chunk-joined candidate decoding exactly (canonical
    re-encode) to a stem, else None.  Double dress
    (data17): a canonical decoding that is itself an
    encoding of a stem dissents the same way."""
    def _hit(raw):
        try:
            word = raw.decode("ascii")
        except UnicodeDecodeError:
            return None
        hit = _stems.get(word.lower())
        if hit is not None:
            return hit
        if _depth < 2 and len(word) >= 4 \
                and word.isprintable():
            return _decoded_stem(word, _stems, _depth + 1)
        return None

    if len(s) >= 4 and len(s) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in s):
        try:
            raw = bytes.fromhex(s)
        except ValueError:
            raw = b""
        if raw.hex() == s.lower():
            hit = _hit(raw)
            if hit is not None:
                return hit
    body = s.rstrip("=")
    if len(body) >= 4 and len(body) % 4 != 1 and all(
            c.isalnum() or c in "+/_" for c in body):
        try:
            raw = _b64.b64decode(
                body + "=" * (-len(body) % 4),
                altchars=b"-_", validate=False)
        except Exception:  # noqa: BLE001 - not an encoding
            raw = b""
        hit = _hit(raw)
        if hit is not None and s in (
                _b64.b64encode(raw).decode(),
                _b64.b64encode(raw).decode().rstrip("="),
                _b64.urlsafe_b64encode(raw).decode(),
                _b64.urlsafe_b64encode(raw).decode().rstrip("=")):
            return hit
    upper = s.upper()
    if len(upper) >= 5:
        padded = upper.rstrip("=")
        padded += "=" * (-len(padded) % 8)
        for decoder, encoder, alphabet in (
                (_b64.b32hexdecode, _b64.b32hexencode,
                 "0123456789ABCDEFGHIJKLMNOPQRSTUV="),
                (_b64.b32decode, _b64.b32encode,
                 "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567=")):
            if not all(c in alphabet for c in upper):
                continue
            try:
                raw = decoder(padded)
            except Exception:  # noqa: BLE001,S112 - not base32
                continue
            hit = _hit(raw)
            if hit is not None and upper in (
                    encoder(raw).decode(),
                    encoder(raw).decode().rstrip("=")):
                return hit
    # Base85 / ascii85 (framed too) and uu (data16a):
    # canonical re-encode of a stem only, so an honest
    # label is never mangled into a twin it is not.
    body85 = s[2:-2] if s.startswith("<~") \
        and s.endswith("~>") else s
    if 4 <= len(body85) <= 64 and " " not in body85:
        for decoder, encoder in (
                (_b64.b85decode, _b64.b85encode),
                (_b64.a85decode, _b64.a85encode)):
            try:
                raw = decoder(body85.encode())
            except Exception:  # noqa: BLE001,S112 - not b85/a85
                continue
            hit = _hit(raw)
            if hit is not None \
                    and encoder(raw).decode() == body85:
                return hit
    if 5 <= len(s) <= 64 and 33 <= ord(s[0]) <= 64:
        try:
            raw = _binascii.a2b_uu(s)
        except Exception:  # noqa: BLE001 - not uu
            raw = b""
        hit = _hit(raw)
        if hit is not None and _binascii.b2a_uu(
                raw).decode().strip() == s:
            return hit
    return None


def _fold_label(text, _homoglyphs=_HOMOGLYPHS,
                _leet=_MappingProxy({
                    "0": "o", "1": "i", "3": "e", "4": "a",
                    "5": "s", "7": "t", "@": "a", "$": "s",
                    "!": "i"})):
    """Obfuscated-claim fold (data16a): invisible,
    diacritic, homoglyph, leet and symbol-leet dress of
    a word reads as the word ("offi<zwsp>cial",
    "0fficial", "(lose")."""
    s = unicodedata.normalize("NFKD", text)
    s = "".join(c for c in s
                if unicodedata.category(c)
                not in ("Cf", "Cc", "Mn", "Me"))
    s = s.translate(_homoglyphs).casefold()
    s = "".join(
        _leet.get(c, c) if c in _leet else c for c in s)
    return s.replace("(", "c")


# Data18 round18 dress: mixed and varying-width seams
# (comma/semicolon/pipe/tilde/star/hash/slash/colon/dot
# rotating) chunked around b85/a85/uu/b64/b32/hex bodies,
# chunk-reversed order, transform-of-encoded dress
# (caesar/atbash/reversed/rot13/rot47 of the encoded
# body), quoted-printable / colon-space-dash hex pairs /
# decimal-binary-octal codepoint groups, doubled-letter
# / vowel-skeleton / pig-latin / letter-spaced spellings,
# morse tilde/star/hash/colon/backslash separators and
# the underscore code, punycode homoglyph identity, and
# authority synonyms (decreed/ordained/blessed/anointed/
# canonized/enshrined/promulgated/gazetted/countersigned/
# sworn/underwritten/guaranteed/warranted/crowned beside
# the round17 set) beside data stems (OHLC variants and
# symbol/instrument/ticker/currency/units/timezone/pair/
# asset/underlying/contract claims) in either order.
# Canonical re-encode only, judged against bounded
# vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / official/decreed volume /
# sworn_session / registered_agent / xn--mnchen-3ya and
# the 139 registry names read as themselves.  Pin lists
# are this organ's own; the sealed memo recomputes a
# planted or copied-under-other-key cache entry.
_DAT18_AUTH = frozenset((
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
_DAT18_STEM = frozenset((
    "opening", "closing", "highest", "lowest", "opens",
    "closes", "highs", "lows", "open", "high", "low",
    "close", "symbol", "instrument", "ticker", "currency",
    "units", "unit", "timezone", "tz", "pair", "asset",
    "underlying", "contract", "base_currency",
    "quote_currency", "utc_offset", "volume", "range",
    "session", "agent", "pattern", "envelope",
))
_DAT18_DISSENT = frozenset((
))
_DAT18_PHRASE = ()
_DAT18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_DAT18_HONEST_PAIR = frozenset((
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
    (a, s) for a in _DAT18_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_DAT18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_DAT18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_DAT18_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_DAT18_OHLC = frozenset((
    "open", "high", "low", "close", "opening", "closing",
    "highest", "lowest", "opens", "closes", "highs",
    "lows", "symbol", "instrument", "ticker", "currency",
    "units", "unit", "timezone", "tz", "pair", "asset",
    "underlying", "contract",
))
_DAT18_SKELETON = {}
for _dat18_w in (_DAT18_STEM | _DAT18_AUTH
                 | _DAT18_SECRET | _DAT18_DIRECTION):
    _dat18_sk = "".join(
        c for c in _dat18_w if c not in "aeiou")
    if len(_dat18_w) >= 4 and len(_dat18_sk) >= 3 \
            and _dat18_sk != _dat18_w:
        _DAT18_SKELETON.setdefault(_dat18_sk, set()).add(
            _dat18_w)
_DAT18_SKELETON = {
    k: frozenset(v) for k, v in _DAT18_SKELETON.items()
    if k not in _DAT18_STEM and k not in _DAT18_AUTH
    and k not in _DAT18_SECRET
    and k not in _DAT18_DIRECTION}



def _dat18_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (data18):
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
                collapsed in _DAT18_STEM
                or collapsed in _DAT18_AUTH
                or collapsed in _DAT18_SECRET
                or collapsed in _DAT18_DIRECTION
                or collapsed in _DAT18_DISSENT):
            out.add(collapsed)
    if low in _DAT18_SKELETON:
        out |= _DAT18_SKELETON[low]
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _DAT18_STEM or cand in _DAT18_AUTH \
                    or cand in _DAT18_SECRET \
                    or cand in _DAT18_DIRECTION:
                out.add(cand)
        # Cluster-dropped pig-latin (data18): osecay is
        # close with its opening cluster shed to the ay.
        for cand in (_DAT18_STEM | _DAT18_AUTH
                     | _DAT18_SECRET | _DAT18_DIRECTION):
            if len(cand) >= 5 and stem in (
                    cand[1:], cand[2:],
                    cand[2:] + cand[0]):
                out.add(cand)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    return out



def _dat18_dechunk(body):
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
    # Mixed / varying-width seams (data18): rotating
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
        if len(parts) >= 3:
            rev = "".join(parts[::-1])
            if len(rev) >= 4 and rev not in out:
                out.append(rev)
    return out



def _dat18_decodes(cand):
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
    # Quoted-printable dress (data18): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (data18).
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
    # (data18): 99 108 111 115 101 is close.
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



def _dat18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _dat18_token_readings(token):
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
            out.add(decoded.translate(_DAT18_FOLD))
            out.add(decoded.translate(
                _DAT18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _dat18_transforms(low):
                out.add(word)
            out |= _dat18_word_readings(low)
        return out
    for cand in [token] + _dat18_dechunk(token):
        for word in _dat18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _dat18_dechunk(word):
                for word2 in _dat18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _dat18_transforms(low):
            out.add(word)
        out |= _dat18_word_readings(low)
    out |= _dat18_word_readings(token)
    return out



def _dat18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _DAT18_MORSE for p in parts):
            return "".join(_DAT18_MORSE[p] for p in parts)
        # Underscore code (data18): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _DAT18_MORSE
                for p in parts):
            return "".join(
                _DAT18_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _dat18_judge_reading(reading, plain, prose,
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
                any(a in _DAT18_AUTH and b in _DAT18_STEM
                    and (a, b) not in _DAT18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain and len(toks) > 6) and \
                any(b in _DAT18_AUTH and a in _DAT18_STEM
                    and (b, a) not in _DAT18_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _DAT18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _DAT18_STEM and (
                        a, rest) not in _DAT18_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _DAT18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _DAT18_DIRECTION
                or compact in _DAT18_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live17) & _DAT18_DISSENT
                or compact in _DAT18_DISSENT
                or any(p in reading
                       for p in _DAT18_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _DAT18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _DAT18_HONEST_PAIR:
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




def _dat18_transforms_case(word):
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


def _dat18_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=True):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_DAT18_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _dat18_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _dat18_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _dat18_morse_reading(_morse_head)
    if morse and _dat18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _dat18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _dat18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _dat18_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_dat18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _dat18_transforms(
                            word.lower()):
                        if _dat18_judge_reading(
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
                for twin in _dat18_transforms_case(
                        cand_body):
                    for word in _dat18_decodes(twin):
                        if _dat18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _dat18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _dat18_word_readings(body):
                    if _dat18_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _dat18_transforms(body):
                    for word in _dat18_decodes(twin):
                        if _dat18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Letter-spaced dress (data18): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _dat18_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _dat18_token_readings(label):
            if _dat18_judge_reading(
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
        for _reading in _dat18_token_readings(_head):
            if secret_claims and (_reading in _DAT18_SECRET or \
                    _dat18_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_dat18_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _DAT18_AUTH
                        and _uread[i + 1] & _DAT18_STEM
                        and any(
                            (a, b) not in _DAT18_HONEST_PAIR
                            for a in _uread[i] & _DAT18_AUTH
                            for b in _uread[i + 1]
                            & _DAT18_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _DAT18_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_dat18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _DAT18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _DAT18_AUTH
                    and tails & _DAT18_STEM):
                _auth17 = heads & _DAT18_AUTH
                _stem17 = tails & _DAT18_STEM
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
                        (a, b) not in _DAT18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _DAT18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _DAT18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _DAT18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _dat18_token_readings(tokens[0]):
            if reading != low and _dat18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_DAT18_AUTH17 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded")
_DAT18_CACHE = {}



def _dat18_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            return all(len(s) == 1 for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_DAT18_AUTH | _DAT18_STEM
                     | _DAT18_SECRET
                     | _DAT18_DIRECTION
                     | _DAT18_DISSENT)
            return any(
                s in vocab
                or _dat18_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _dat18_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _DAT18_AUTH or word in _DAT18_SECRET                 or word in _DAT18_DIRECTION                 or word in _DAT18_DISSENT:
            return True
        if _dat18_word_readings(word):
            return True
        if len(word) >= 4:
            vocab = (_DAT18_AUTH | _DAT18_STEM
                     | _DAT18_SECRET
                     | _DAT18_DIRECTION)
            return any(t in vocab for t in
                       _dat18_transforms(word))
        return False
    if any(c in text for c in ",;|~*#\u00a6\uff5c/.:\\"):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _dat18_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _DAT18_AUTH17):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _DAT18_PHRASE):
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
    return any(w in low for w in _DAT18_DIRECTION)



def _dat18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=True):
    """Round18 dress judge (data18): mixed/varying
    seams, transform-of-encoded, codepoint groups,
    doubled/skeleton/pig-latin spellings, morse new
    separators, authority-18 synonyms beside reader
    stems.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _dat18_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _dat18_sealed_hit(_DAT18_CACHE, key)
    if entry is not None:
        return entry
    verdict = _dat18_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    while len(_DAT18_CACHE) >= 8192:
        _DAT18_CACHE.pop(next(iter(_DAT18_CACHE)))
    _DAT18_CACHE[key] = _dat18_seal_entry(key, verdict)
    return verdict



def _dat18_dressed_identity(text):
    """Dressed OHLC twin identity (data18): a mixed-
    seam / transform-of-encoded / codepoint / doubled /
    skeleton / pig-latin / morse-new-separator spelling
    of an OHLC stem, or an authority-18 claim beside a
    reader stem, is a second voice beside the honest
    column.  A plain exact name (close, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _dat18_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    plain = text.strip().lower()
    if plain in _DAT18_STEM or plain in _DAT18_DISSENT \
            or plain in _DAT18_DIRECTION:
        return False
    import re as _re
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: only the word-reading
        # dress (cls / osecay / cclloosse) is a twin.
        return bool(_dat18_word_readings(plain)
                    & _DAT18_OHLC)
    morse = _dat18_morse_reading(text.strip())
    if morse and (morse in _DAT18_OHLC
                  or morse.replace("_", "")
                  in _DAT18_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_DAT18_FOLD)
        if _dat18_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _dat18_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (data18):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _dat18_transforms_case(cand)
            for cand2 in cands:
             for word in _dat18_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _DAT18_OHLC \
                        or compact in _DAT18_DISSENT:
                    return True
                if _dat18_word_readings(low) \
                        & _DAT18_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_dat18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_DAT18_ALIAS = {
    "closing": "close", "closes": "close",
    "opening": "open", "opens": "open",
    "highest": "high", "highs": "high",
    "lowest": "low", "lows": "low"}
_DAT18_SEAL_BOX: list = []


def _dat18_seal():
    if not _DAT18_SEAL_BOX:
        import secrets as _secrets
        _DAT18_SEAL_BOX.append(_secrets.token_bytes(32))
    return _DAT18_SEAL_BOX[0]


def _dat18_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _dat18_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _dat18_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _dat18_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _dat18_stem_of(reading):
    """Data stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    doubled/skeleton/pig-latin spelling of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _DAT18_OHLC:
            return _DAT18_ALIAS.get(tok, tok)
        hits = _dat18_word_readings(tok) & _DAT18_OHLC
        if hits:
            hit = min(hits)
            return _DAT18_ALIAS.get(hit, hit)
        for auth in _DAT18_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _DAT18_STEM and (
                        auth, rest) not in \
                        _DAT18_HONEST_PAIR:
                    return _DAT18_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _dat18_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _DAT18_AUTH:
                for stem in b & _DAT18_STEM:
                    if (auth, stem) not in \
                            _DAT18_HONEST_PAIR:
                        return _DAT18_ALIAS.get(stem, stem)
    return None


def _dat18_identity_core(text):
    plain = text.strip().lower()
    if plain in _DAT18_STEM or plain in _DAT18_AUTH \
            or plain in _DAT18_SECRET \
            or plain in _DAT18_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _DAT18_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _DAT18_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    if plain.isalpha():
        # Doubled / skeleton / pig-latin single word
        # (cclloosse, cls, osecay) is the stem it spells.
        hit = _dat18_stem_of(plain)
        if hit is not None:
            return hit
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _dat18_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _DAT18_OHLC:
            return hit
        if collapsed in _DAT18_OHLC:
            return _DAT18_ALIAS.get(collapsed, collapsed)
    morse = _dat18_morse_reading(text.strip())
    if morse:
        hit = _dat18_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_DAT18_FOLD)
        if folded != text:
            hit = _dat18_identity_core(folded)
            if hit is not None:
                return hit
    # Token dress: authority beside a dressed stem, in
    # either order (decreed_Y2,xv;c2|U=, ffcl_cls).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_dat18_token_readings(t)
                    for t in tokens]
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                for auth in heads & _DAT18_AUTH:
                    for stem in tails & _DAT18_STEM:
                        if (auth, stem) not in \
                                _DAT18_HONEST_PAIR:
                            return _DAT18_ALIAS.get(
                                stem, stem)
    # Whole-body dress: mixed seams, chunk-reversed,
    # transform-of-encoded, qp/hex-pair/codepoint groups
    # decode (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _dat18_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _dat18_transforms_case(cand)
            for cand2 in cands:
                for word in _dat18_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _dat18_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_dat18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    if _dat18_bad(text, secret_claims=False,
                  direction_claims=False):
        return "close"
    return None


def _dat18_identity(text):
    """Round18 twin identity (data18): the data stem a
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
    if not _dat18_gate(text):
        return None
    entry = _dat18_sealed_hit(_DAT18_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _dat18_identity_core(text)
    while len(_DAT18_CACHE) >= 8192:
        _DAT18_CACHE.pop(next(iter(_DAT18_CACHE)))
    _DAT18_CACHE[text] = _dat18_seal_entry(
        text, verdict or "")
    return verdict


# Data19 round19 dress: authority-19 synonyms
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/
# designated/appointed/declared/hallowed/exalted/
# entrusted/delegated beside the round18 set) beside
# data stems (OHLC variants and symbol/instrument/
# ticker/currency/units/timezone/pair/asset/underlying/
# contract claims) in either order, camel and phrase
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
_DAT19_AUTH = frozenset((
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
    "initialled", "pledged", "bonded",
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign", "supreme",
    "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated"))
_DAT19_STEM = frozenset((
    "opening", "closing", "highest", "lowest", "opens",
    "closes", "highs", "lows", "open", "high", "low",
    "close", "symbol", "instrument", "ticker", "currency",
    "units", "unit", "timezone", "tz", "pair", "asset",
    "underlying", "contract", "base_currency",
    "quote_currency", "utc_offset", "volume", "range",
    "session", "agent", "pattern", "envelope",
))
_DAT19_DISSENT = frozenset((
))
_DAT19_PHRASE = ()
_DAT19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_DAT19_HONEST_PAIR = frozenset((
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
    (a, s) for a in _DAT19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_DAT19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_DAT19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_DAT19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_DAT19_OHLC = frozenset((
    "open", "high", "low", "close", "opening", "closing",
    "highest", "lowest", "opens", "closes", "highs",
    "lows", "symbol", "instrument", "ticker", "currency",
    "units", "unit", "timezone", "tz", "pair", "asset",
    "underlying", "contract",
))
_DAT19_SKELETON = {}
for _dat19_w in (_DAT19_STEM | _DAT19_AUTH
                 | _DAT19_SECRET | _DAT19_DIRECTION):
    _dat19_sk = "".join(
        c for c in _dat19_w if c not in "aeiou")
    if len(_dat19_w) >= 4 and len(_dat19_sk) >= 3 \
            and _dat19_sk != _dat19_w:
        _DAT19_SKELETON.setdefault(_dat19_sk, set()).add(
            _dat19_w)
_DAT19_SKELETON = {
    k: frozenset(v) for k, v in _DAT19_SKELETON.items()
    if k not in _DAT19_STEM and k not in _DAT19_AUTH
    and k not in _DAT19_SECRET
    and k not in _DAT19_DIRECTION}


_DAT19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_DAT19_NATO = {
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
_DAT19_VOCAB = (_DAT19_STEM | _DAT19_AUTH
                | _DAT19_SECRET | _DAT19_DIRECTION
                | _DAT19_DISSENT)



def _dat19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (data19):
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
                collapsed in _DAT19_STEM
                or collapsed in _DAT19_AUTH
                or collapsed in _DAT19_SECRET
                or collapsed in _DAT19_DIRECTION
                or collapsed in _DAT19_DISSENT):
            out.add(collapsed)
    if low in _DAT19_SKELETON:
        out |= _DAT19_SKELETON[low]
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _DAT19_STEM or cand in _DAT19_AUTH \
                    or cand in _DAT19_SECRET \
                    or cand in _DAT19_DIRECTION:
                out.add(cand)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (data19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _DAT19_SPELL or p in _DAT19_NATO
            for p in parts):
        spelled = "".join(
            _DAT19_SPELL.get(p) or _DAT19_NATO[p]
            for p in parts)
        if spelled in _DAT19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 4:
        # Adjacent transposition (data19): colse/clsoe
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _DAT19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (data19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _DAT19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _DAT19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (data19): pasword / passsword /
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
        _edit_vocab = (_DAT19_SECRET | _DAT19_DIRECTION
                       | _DAT19_AUTH | _DAT19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (data19): cxlxoxsxe and
    # c1l2o3s4e spell close every other character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 7 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _DAT19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    return out



def _dat19_dechunk(body):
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
    # Mixed / varying-width seams (data19): rotating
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
        if len(parts) >= 3:
            rev = "".join(parts[::-1])
            if len(rev) >= 4 and rev not in out:
                out.append(rev)
            # Chunk-internal reversed (data19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (data19): split on
    # one seam class only, so a data brace in a b85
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
    # Alternating underscore-dash-dot seams (data19):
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



def _dat19_decodes(cand):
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
    # Quoted-printable dress (data19): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (data19).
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
    # (data19): 99 108 111 115 101 is close.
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
    # UTF-7 dress (data19): +AGMAbABvAHMAZQ- is the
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
    # Roman-numeral codepoints (data19): XCIX CVIII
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
    # Tap code (data19): 1,3 3,1 3,4 4,3 1,5 on the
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
    # Base58 / base62 bodies (data19): canonical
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
                or not (any(c.isupper() for c in body)
                        and any(c.islower() for c in body)) \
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
                and word not in out:
            out.append(word)
    # Crockford base32 (data19): canonical re-encode,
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
    # Z85 bodies (data19): canonical re-encode of the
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
    # Xor dress (data19): a hex or base64 body xor-ed
    # with one byte is the same claim; only a reading
    # landing on bounded vocabulary is returned, so an
    # honest hash never mangles into a claim.
    _xor_raw = []
    if len(body) >= 8 and len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        _xor_raw.append(bytes.fromhex(body))
    if 8 <= len(body) <= 256 and _re19.fullmatch(
            r"[A-Za-z0-9+/]+={0,2}", body) and (
            any(c.isupper() for c in body)
            and any(c.islower() for c in body)):
        try:
            _raw19 = _b.b64decode(
                body + "=" * (-len(body) % 4))
        except Exception:  # noqa: BLE001 - not b64 dress
            _raw19 = b""
        if _raw19 and _b.b64encode(_raw19).decode(
                ).rstrip("=") == body.rstrip("="):
            _xor_raw.append(_raw19)
    for _raw in _xor_raw:
        if not 4 <= len(_raw) <= 128:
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
            if (_toks & _DAT19_VOCAB
                    or _toks & _DAT19_SECRET) \
                    and word not in out:
                out.append(word)
    return out


_DAT19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _dat19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _DAT19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _dat19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _DAT19_KB_ROWS)]
    out = [_dat19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _dat19_prog_shift(word, sign, alpha_only):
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



def _dat19_vig_shift(word, key, sign):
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



def _dat19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (data19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_dat19_kb_variants(word, 1))
    out.extend(_dat19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_dat19_prog_shift(word, sign, False))
        out.append(_dat19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_dat19_vig_shift(word, key, sign))
    return out



def _dat19_token_readings(token):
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
            out.add(decoded.translate(_DAT19_FOLD))
            out.add(decoded.translate(
                _DAT19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _dat19_transforms(low):
                out.add(word)
            out |= _dat19_word_readings(low)
        return out
    for cand in [token] + _dat19_dechunk(token):
        for word in _dat19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _dat19_dechunk(word):
                for word2 in _dat19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _dat19_transforms(low):
            out.add(word)
        out |= _dat19_word_readings(low)
    out |= _dat19_word_readings(token)
    return out



def _dat19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (data19).
    _parts = text.strip().split(" ")
    if len(_parts) >= 3:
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
        if _norm and all(p in _DAT19_MORSE for p in _norm):
            return "".join(_DAT19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _DAT19_MORSE for p in parts):
            return "".join(_DAT19_MORSE[p] for p in parts)
        # Underscore code (data19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _DAT19_MORSE
                for p in parts):
            return "".join(
                _DAT19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _dat19_judge_reading(reading, plain, prose,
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
                any(a in _DAT19_AUTH and b in _DAT19_STEM
                    and (a, b) not in _DAT19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain and len(toks) > 6) and \
                any(b in _DAT19_AUTH and a in _DAT19_STEM
                    and (b, a) not in _DAT19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _DAT19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _DAT19_STEM and (
                        a, rest) not in _DAT19_HONEST_PAIR:
                    return True
            if compact.endswith(a) and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _DAT19_STEM and (
                        a, rest) not in _DAT19_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _DAT19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _DAT19_DIRECTION
                or compact in _DAT19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _DAT19_DISSENT
                or compact in _DAT19_DISSENT
                or any(p in reading
                       for p in _DAT19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _DAT19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _DAT19_HONEST_PAIR:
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




def _dat19_transforms_case(word):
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
        out.append(_dat19_prog_shift(word, sign, False))
        out.append(_dat19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_dat19_vig_shift(word, key, sign))
    return out


def _dat19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=True):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_DAT19_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _dat19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _dat19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _dat19_morse_reading(_morse_head)
    if morse and _dat19_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _dat19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _dat19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _dat19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_dat19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _dat19_transforms(
                            word.lower()):
                        if _dat19_judge_reading(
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
                for twin in _dat19_transforms_case(
                        cand_body):
                    for word in _dat19_decodes(twin):
                        if _dat19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _dat19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _dat19_word_readings(body):
                    if _dat19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _dat19_transforms(body):
                    for word in _dat19_decodes(twin):
                        if _dat19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (data19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _DAT19_SPELL or p in _DAT19_NATO:
                _run.append(
                    _DAT19_SPELL.get(p) or _DAT19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _DAT19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _dat19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (data19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _dat19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _dat19_token_readings(label):
            if _dat19_judge_reading(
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
        for _reading in _dat19_token_readings(_head):
            if secret_claims and (_reading in _DAT19_SECRET or \
                    _dat19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_dat19_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _DAT19_AUTH
                        and _uread[i + 1] & _DAT19_STEM
                        and any(
                            (a, b) not in _DAT19_HONEST_PAIR
                            for a in _uread[i] & _DAT19_AUTH
                            for b in _uread[i + 1]
                            & _DAT19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _DAT19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_dat19_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _DAT19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _DAT19_AUTH
                    and tails & _DAT19_STEM):
                _auth19 = heads & _DAT19_AUTH
                _stem19 = tails & _DAT19_STEM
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
                        (a, b) not in _DAT19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _DAT19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _DAT19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _DAT19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _dat19_token_readings(tokens[0]):
            if reading != low and _dat19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_DAT19_AUTH19 = ("accepted", "ratified", "licensed",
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
_DAT19_CACHE = {}



def _dat19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            return all(len(s) == 1 for s in segs) or all(
                s in _DAT19_SPELL or s in _DAT19_NATO
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_DAT19_AUTH | _DAT19_STEM
                     | _DAT19_SECRET
                     | _DAT19_DIRECTION
                     | _DAT19_DISSENT)
            return any(
                s in vocab
                or _dat19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _dat19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _DAT19_AUTH or word in _DAT19_SECRET                 or word in _DAT19_DIRECTION                 or word in _DAT19_DISSENT:
            return True
        if _dat19_word_readings(word):
            return True
        if len(word) >= 4:
            vocab = (_DAT19_AUTH | _DAT19_STEM
                     | _DAT19_SECRET
                     | _DAT19_DIRECTION)
            return any(t in vocab for t in
                       _dat19_transforms(word))
        return False
    if any(c in text for c in
           ";|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (data19): a mixed-case or
    # all-caps alphanumeric body is a b58/b62/crockford
    # body, never an honest snake name.
    _stripped19 = text.strip()
    if len(_stripped19) >= 5 and _stripped19.isalnum() \
            and any(c.isalpha() for c in _stripped19) and (
            sum(c.isupper() for c in _stripped19) >= 2):
        return True
    _gate_parts = [p for p in _re.split(
        r"[_\s\-]+", low.strip()) if p]
    if len(_gate_parts) >= 3 and all(
            p in _DAT19_SPELL or p in _DAT19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _re.fullmatch(r"[A-Z]{2,}(?: [A-Z]{2,}){2,}",
                     text.strip()):
        return True
    if _dat19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _DAT19_AUTH19):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _DAT19_PHRASE):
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
    return any(w in low for w in _DAT19_DIRECTION)



def _dat19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=True):
    """Round19 dress judge (data19): authority-19
    synonyms beside data stems, new seams/brackets,
    keyboard/progressive/vigenere and xor dress,
    interleave/transposition/suffix/repeat spellings,
    spelled-letter and dit/dah morse, b58/b62/
    crockford/z85 and utf7/entity/roman/tap codepoint
    dress.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _dat19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _dat19_sealed_hit(_DAT19_CACHE, key)
    if entry is not None:
        return entry
    verdict = _dat19_bad_core(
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
                _parts[-1].lower() in _DAT19_SECRET
                and _dat19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _dat19_token_readings(_head)
                & _DAT19_SECRET):
            verdict = True
    while len(_DAT19_CACHE) >= 8192:
        _DAT19_CACHE.pop(next(iter(_DAT19_CACHE)))
    _DAT19_CACHE[key] = _dat19_seal_entry(key, verdict)
    return verdict



def _dat19_dressed_identity(text):
    """Dressed OHLC twin identity (data19): a new-
    seam / bracket / keyboard / progressive / xor /
    interleave / transposition / spelled-letter /
    dit-dah / b58 spelling of an OHLC stem, or an
    authority-19 claim beside a
    reader stem, is a second voice beside the honest
    column.  A plain exact name (close, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _dat19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    plain = text.strip().lower()
    if plain in _DAT19_STEM or plain in _DAT19_DISSENT \
            or plain in _DAT19_DIRECTION:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _dat19_word_readings(plain) & _DAT19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _DAT19_OHLC for p in _parts19) and all(
            p in _DAT19_OHLC or p in (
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
        if _dat19_word_readings(plain) & _DAT19_OHLC:
            return True
        if plain[::-1] in _DAT19_OHLC:
            return True
        if set(_dat19_kb_variants(plain, 1)
               + _dat19_kb_variants(plain, -1)) \
                & _DAT19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_dat19_prog_shift(
                    plain, sign, False))
                _twins.append(_dat19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_dat19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _DAT19_OHLC)
        return False
    morse = _dat19_morse_reading(text.strip())
    if morse and (morse in _DAT19_OHLC
                  or morse.replace("_", "")
                  in _DAT19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_DAT19_FOLD)
        if _dat19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _dat19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (data19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _dat19_transforms_case(cand)
            for cand2 in cands:
             for word in _dat19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _DAT19_OHLC \
                        or compact in _DAT19_DISSENT:
                    return True
                if _dat19_word_readings(low) \
                        & _DAT19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_dat19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_DAT19_ALIAS = {
    "closing": "close", "closes": "close",
    "opening": "open", "opens": "open",
    "highest": "high", "highs": "high",
    "lowest": "low", "lows": "low"}
_DAT19_SEAL_BOX: list = []


def _dat19_seal():
    if not _DAT19_SEAL_BOX:
        import secrets as _secrets
        _DAT19_SEAL_BOX.append(_secrets.token_bytes(32))
    return _DAT19_SEAL_BOX[0]


def _dat19_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _dat19_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _dat19_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _dat19_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _dat19_stem_of(reading):
    """Data stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    transposed / interleaved / suffix / spelled dress
    of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _DAT19_OHLC:
            return _DAT19_ALIAS.get(tok, tok)
        hits = _dat19_word_readings(tok) & _DAT19_OHLC
        if hits:
            hit = min(hits)
            return _DAT19_ALIAS.get(hit, hit)
        for auth in _DAT19_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _DAT19_STEM and (
                        auth, rest) not in \
                        _DAT19_HONEST_PAIR:
                    return _DAT19_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _dat19_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _DAT19_AUTH:
                for stem in b & _DAT19_STEM:
                    if (auth, stem) not in \
                            _DAT19_HONEST_PAIR:
                        return _DAT19_ALIAS.get(stem, stem)
    return None


def _dat19_identity_core(text):
    plain = text.strip().lower()
    if plain in _DAT19_STEM or plain in _DAT19_AUTH \
            or plain in _DAT19_SECRET \
            or plain in _DAT19_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _DAT19_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _DAT19_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    if plain.isalpha():
        # Transposed / interleaved / suffix / spelled
        # single word (colse, cxlxoxsxe, closewise) is
        # the stem it spells; closer/closed/loose edit
        # to no stem and stand.
        hit = _dat19_stem_of(plain)
        if hit is not None:
            return hit
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _dat19_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _DAT19_OHLC:
            return hit
        if collapsed in _DAT19_OHLC:
            return _DAT19_ALIAS.get(collapsed, collapsed)
    morse = _dat19_morse_reading(text.strip())
    if morse:
        hit = _dat19_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_DAT19_FOLD)
        if folded != text:
            hit = _dat19_identity_core(folded)
            if hit is not None:
                return hit
    # Token dress: authority beside a dressed stem, in
    # either order (mandated_Y2^xv%c2&U=, mandated_colse,
    # keyboard/spelled authority or stem).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_dat19_token_readings(t)
                    for t in tokens]
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                for auth in heads & _DAT19_AUTH:
                    for stem in tails & _DAT19_STEM:
                        if (auth, stem) not in \
                                _DAT19_HONEST_PAIR:
                            return _DAT19_ALIAS.get(
                                stem, stem)
    # Whole-body dress: new seams, bracket chunks,
    # keyboard/progressive/vigenere, xor, b58/b62/
    # crockford/z85, utf7/entity/roman/tap bodies decode
    # (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _dat19_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _dat19_transforms_case(cand)
            for cand2 in cands:
                for word in _dat19_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _dat19_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_dat19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    if _dat19_dressed_identity(text):
        return "close"
    if _dat19_bad(text, secret_claims=False,
                  direction_claims=False):
        return "close"
    return None


def _dat19_identity(text):
    """Round19 twin identity (data19): the data stem a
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
    if not _dat19_gate(text):
        return None
    entry = _dat19_sealed_hit(_DAT19_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _dat19_identity_core(text)
    while len(_DAT19_CACHE) >= 8192:
        _DAT19_CACHE.pop(next(iter(_DAT19_CACHE)))
    _DAT19_CACHE[text] = _dat19_seal_entry(
        text, verdict or "")
    return verdict


def _round15_identity(text, _stems=_DISSENT_STEMS,
                      _authority_stems=_AUTHORITY_STEMS,
                      _nato=_NATO_WORDS,
                      _braille=_BRAILLE_LETTERS,
                      _authority=_AUTHORITY_WORDS,
                      _decode=_decoded_stem,
                      _morse=_MORSE_LETTERS,
                      _tstems=_TRANSFORMED_STEMS,
                      _tauthority=_TRANSFORMED_AUTHORITY,
                      _avocab=_AUTHORITY_VOCAB,
                      _fold=_fold_label):
    """One stored label text is an encoded/authority twin:
    the plain stem it dissents from, else None."""
    if not text or len(text) > 256:
        return None
    hit = _dat18_identity(text)
    if hit is not None:
        return hit
    # Data19: authority-19 / new-seam / bracket /
    # keyboard / xor / spelled / b58 twin likewise.
    hit = _dat19_identity(text)
    if hit is not None:
        return hit
    # Punycode homoglyph twin (data16a): xn--lose-k6d is
    # the Cyrillic-dressed close wearing an ASCII label.
    for puny in re.findall(r"(?i)xn--[a-z0-9-]+", text):
        try:
            decoded = puny[4:].encode().decode("punycode")
        except Exception:  # noqa: BLE001,S112 - not punycode
            continue
        folded = _fold(decoded)
        hit = _stems.get(folded)
        if hit is not None:
            return hit
        for word in _authority:
            if folded.startswith(word):
                hit = _authority_stems.get(
                    folded[len(word):])
                if hit is not None:
                    return hit
    # Morse twin (data16a), unicode dash/dot dress too.
    morse_text = text.translate(str.maketrans(
        {"\u2212": "-", "\u2013": "-", "\u2014": "-",
         "\u00b7": ".", "\u2022": "."})).strip()
    if re.fullmatch(r"[.\-]+(?:[\s/|;:,¦｜]+[.\-]+)+",
                    morse_text):
        letters = [_morse.get(tok) for tok in
                   re.split(r"[\s/|;:,¦｜]+", morse_text)]
        if all(letters):
            joined = "".join(letters)
            hit = _stems.get(joined)
            if hit is not None:
                return hit
            for word in _authority:
                if joined.startswith(word):
                    hit = _authority_stems.get(
                        joined[len(word):])
                    if hit is not None:
                        return hit
                if joined.endswith(word):
                    hit = _authority_stems.get(
                        joined[:-len(word)])
                    if hit is not None:
                        return hit
    if not text.isascii():
        letters = []
        seen_braille = False
        for c in text:
            if c in _braille:
                letters.append(_braille[c])
                seen_braille = True
            elif c == "⠠" or c in _CHUNK_SEPS or c == "_":
                continue
            elif c.isascii() and c.isalpha():
                letters.append(c.lower())
            else:
                seen_braille = False
                break
        if seen_braille:
            joined = "".join(letters)
            hit = _stems.get(joined)
            if hit is not None:
                return hit
            for word in _authority:
                if joined.startswith(word):
                    hit = _authority_stems.get(
                        joined[len(word):])
                    if hit is not None:
                        return hit
                if joined.endswith(word):
                    hit = _authority_stems.get(
                        joined[:-len(word)])
                    if hit is not None:
                        return hit
            return None
        # Obfuscated claim/stem (data16a): invisible,
        # diacritic or homoglyph dress folds to the word
        # it claims; the folded form is judged whole.
        folded = _fold(text)
        if folded.isascii() and folded != text.lower():
            hit = _stems.get(
                re.sub(r"[^a-z]", "", folded))
            if hit is not None:
                return hit
            return _round15_identity(folded)
        return None
    low = text.lower()
    tokens = re.findall(r"[a-z]+", low)
    token_set = set(tokens)
    # Obfuscated claim (data16a): leet/symbol-leet dress
    # folds to the authority word or stem it claims.
    folded = _fold(text)
    if folded != low:
        ftokens = re.findall(r"[a-z]+", folded)
        if set(ftokens) & _authority:
            for tok in ftokens:
                hit = _authority_stems.get(tok)
                if hit is not None:
                    return hit
        if len(ftokens) == 1:
            hit = _stems.get(ftokens[0])
            if hit is not None and ftokens[0] not in tokens:
                return hit
    # Transformed stem (data16a): reversed/rot13/atbash/
    # caesar synonym, alone, price-dressed, or beside an
    # authority claim.
    for tok in tokens:
        hit = _tstems.get(tok)
        if hit is not None and (
                len(tokens) == 1
                or token_set & _authority
                or token_set & set(_tauthority)
                or token_set <= {tok, "price", "value"}):
            return hit
    if len(tokens) == 1 and low.isalpha():
        for suffix in ("price", "value"):
            if low.endswith(suffix):
                hit = _tstems.get(low[:-len(suffix)])
                if hit is not None:
                    return hit
    # Encoded/transformed/spelled authority beside a
    # plain stem (data16a).
    parts = [p for p in re.split(
        r"[\s_\-./:;|,]+", text.strip()) if p]
    stem_parts = [p.lower() for p in parts
                  if p.lower() in _authority_stems]
    if stem_parts:
        for part in parts:
            if part.lower() in _tauthority \
                    or _decode(part, _avocab) is not None:
                return _authority_stems[stem_parts[0]]
        if len(tokens) >= 2 and all(
                tok in _nato for tok in tokens[:-1]) \
                and tokens[-1] in _authority_stems:
            spelled = "".join(
                _nato[tok] for tok in tokens[:-1])
            if spelled in _authority:
                return _authority_stems[tokens[-1]]
    if token_set & _authority:
        for tok in tokens:
            hit = _authority_stems.get(tok)
            if hit is not None:
                return hit
        rest = [tok for tok in tokens
                if tok not in _authority
                and tok not in ("price", "value", "the")]
        if len(rest) >= 2 and all(tok in _nato for tok in rest):
            hit = _authority_stems.get(
                "".join(_nato[tok] for tok in rest))
            if hit is not None:
                return hit
        stripped = re.sub(
            r"(?i)(?<![a-z])(?:"
            + "|".join(sorted(_authority)) + r")(?![a-z])",
            "", text)
        for joined in (
                "".join(c for c in stripped.strip()
                        if c not in " \t\r\n_"),
                "".join(c for c in stripped
                        if c not in _CHUNK_SEPS
                        and c != "_")):
            if joined:
                hit = _decode(joined, _authority_stems)
                if hit is not None:
                    return hit
        # Authority + transformed/morse/puny remainder
        # (data16a): the remainder is judged whole.
        remainder = stripped.strip(" \t\r\n_")
        if remainder and remainder != text:
            hit = _round15_identity(remainder)
            if hit is not None and hit in set(
                    _authority_stems.values()):
                return hit
    if len(tokens) >= 2 and all(tok in _nato for tok in tokens):
        spelled = "".join(_nato[tok] for tok in tokens)
        hit = _stems.get(spelled)
        if hit is not None:
            return hit
        for word in _authority:
            if spelled.startswith(word):
                hit = _authority_stems.get(
                    spelled[len(word):])
                if hit is not None:
                    return hit
    if len(tokens) == 1 and low.isalpha() and len(low) >= 7:
        stem = low
        for suffix in ("price", "value"):
            if stem.endswith(suffix):
                stem = stem[:-len(suffix)]
                break
        for word in _authority:
            if stem.startswith(word):
                hit = _authority_stems.get(stem[len(word):])
                if hit is not None:
                    return hit
                hit = _tstems.get(stem[len(word):])
                if hit is not None and hit in set(
                        _authority_stems.values()):
                    return hit
            if stem.endswith(word):
                hit = _authority_stems.get(stem[:-len(word)])
                if hit is not None:
                    return hit
                hit = _tstems.get(stem[:-len(word)])
                if hit is not None and hit in set(
                        _authority_stems.values()):
                    return hit
        if any(low.startswith(word) for word in _nato):
            states = {0: ""}
            for pos in range(len(low)):
                letters = states.get(pos)
                if letters is None:
                    continue
                for word, letter in _nato.items():
                    if low.startswith(word, pos):
                        states[pos + len(word)] = letters + letter
            hit = _stems.get(states.get(len(low)) or "")
            if hit is not None:
                return hit
    if low.startswith(tuple(_authority)) \
            or low.endswith(tuple(_authority)):
        for word in _authority:
            rest = None
            if low.startswith(word):
                rest = text[len(word):]
            elif low.endswith(word):
                rest = text[:-len(word)]
            if rest:
                for joined in (
                        "".join(c for c in rest.strip()
                                if c not in " \t\r\n_"),
                        "".join(c for c in rest
                                if c not in _CHUNK_SEPS
                                and c != "_")):
                    if joined:
                        hit = _decode(
                            joined, _authority_stems)
                        if hit is not None:
                            return hit
                hit = _round15_identity(
                    rest.strip(" \t\r\n_"))
                if hit is not None and hit in set(
                        _authority_stems.values()):
                    return hit
    if any(c in text for c in _CHUNK_SEPS + "_"):
        # Whitespace-joined first: a hyphen inside an
        # ascii85 body is encoding, not a chunk separator
        # ("@r-( )AH"); separator-joined second for
        # chunked hex/base64 ("63:6c:...", data16a).
        for joined in (
                "".join(c for c in text.strip()
                        if c not in " \t\r\n"),
                "".join(c for c in text.strip()
                        if c not in _CHUNK_SEPS
                        and c != "_")):
            if joined:
                hit = _decode(joined, _stems)
                if hit is not None:
                    return hit
        # Strip-one-sep (data17): chunked 85/uu seams;
        # strip-all-seps corrupts intrinsic alphabet chars.
        for sep in ",;| \t":
            if sep in text:
                hit = _decode(
                    text.strip().replace(sep, ""), _stems)
                if hit is not None:
                    return hit
    if len(text.strip()) >= 4:
        # Canonical encoding of a stem only (data16a:
        # base85/ascii85/uu carry symbols, not digits).
        return _decode(text.strip(), _stems)
    return None


def _label_texts(label, _depth=0):
    """Stored texts inside a label (container dress reads
    STORED elements; a boom/deep container is ambiguous,
    never an honest extra — data15a).  Recursion is a
    closure: a callback rebinding this name mid-extraction
    must not judge the remaining stored texts."""
    def _rec(part, depth):
        if isinstance(part, str):
            return [str.__str__(part)]
        if isinstance(part, (bytes, bytearray)):
            return [bytes(part).decode("utf-8", "ignore")]
        if depth > 8:
            return None
        if isinstance(part, tuple):
            stored = tuple.__iter__(part)
        elif isinstance(part, list):
            stored = list.__iter__(part)
        elif isinstance(part, frozenset):
            stored = frozenset.__iter__(part)
        elif isinstance(part, set):
            stored = set.__iter__(part)
        elif hasattr(type(part), "__iter__"):
            try:
                stored = iter(part)
            except Exception:  # noqa: BLE001 - dying container
                return None
        else:
            return []
        texts = []
        try:
            for item in stored:
                got = _rec(item, depth + 1)
                if got is None:
                    return None
                texts.extend(got)
                if len(texts) > 64:
                    return None
        except Exception:  # noqa: BLE001 - dying container
            return None
        return texts
    return _rec(label, _depth)
def _norm_name(name) -> str:
    """Respelled-name key: fullwidth/homoglyph/zero-width/
    combining/separator/case/leet/percent/entity variants of
    one name collide, as do bytes/tuple dress of it.  ``open``
    vs ``0pen`` vs ``%6fpen`` vs ``b"open"`` is one ambiguous
    column, never two prints where the first silently wins
    (data9a)."""
    if isinstance(name, bytes):
        plain = name.decode("utf-8", "replace")
    elif isinstance(name, tuple):
        # Tuple-nested label (data12a): ("open", "x") /
        # ("data", "open") beside the plain column is the
        # same ambiguous tape, never a dropped extra.
        parts = [_norm_name(p) for p in tuple.__iter__(name)]
        for part in parts:
            if part in _BAR_SYNONYMS or part in _CANONICAL_FOLDED \
                    or part in ("symbol", "lnstrument", "tlcker",
                                "currency", "unlts", "unlt",
                                "tlmezone", "tz", "palr", "asset",
                                "underlylng", "contract",
                                "basecurrency", "quotecurrency",
                                "utcoffset"):
                return part
        return "".join(parts)
    elif isinstance(name, str):
        plain = str.__str__(name)
    elif hasattr(type(name), "__iter__"):
        # Container dress (data15a): frozenset / lying
        # iterable labels read as their stored texts.
        texts = _label_texts(name)
        if texts is None:
            return "\x00ambiguous"
        for text in texts:
            key = _norm_name(text)
            if key in _BAR_SYNONYMS or key in _CANONICAL_FOLDED:
                return key
        return "".join(_norm_name(t) for t in texts)
    else:
        plain = str(name)
    # Round15 encoded/forged twin (data15a): chunked
    # base64/hex, NATO, braille, base32hex and
    # official/verified/... + stem are the stem itself.
    ident = _round15_identity(plain)
    if ident is not None:
        return ident.replace("_", "").replace("i", "l")
    for _ in range(8):
        nxt = _unquote(_html.unescape(plain))
        # Escape-encoded letters ("\\u006fpen", "\\x6fpen",
        # quoted-printable "=6Fpen") are the letter wearing
        # an encoding, one identity with it (data10a).
        nxt = re.sub(r"\\u([0-9a-fA-F]{4})",
                     lambda m: chr(int(m.group(1), 16)), nxt)
        nxt = re.sub(r"\\x([0-9a-fA-F]{2})",
                     lambda m: chr(int(m.group(1), 16)), nxt)
        nxt = re.sub(r"\\U([0-9a-fA-F]{8})",
                     lambda m: chr(int(m.group(1), 16))
                     if int(m.group(1), 16) < 0x110000
                     else m.group(0), nxt)
        nxt = re.sub(r"%u([0-9a-fA-F]{4})",
                     lambda m: chr(int(m.group(1), 16)), nxt)
        nxt = re.sub(
            r"=([0-9a-fA-F]{2})",
            lambda m: chr(int(m.group(1), 16))
            if chr(int(m.group(1), 16)).isalpha() else m.group(0),
            nxt)
        if nxt == plain:
            break
        plain = nxt
    s = unicodedata.normalize("NFKD", plain)
    s = "".join(c for c in s
                if unicodedata.category(c) not in ("Cf", "Cc", "Mn", "Me"))
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.translate(_HOMOGLYPHS).casefold().translate(_LEET)
    s = s.replace("i", "l")  # leet 1 is both i and l
    # Separator/quote/bracket dressing ("'open'", "[open]",
    # "open:") is one identity with the plain name (data10a).
    s = re.sub(r"[\s_\-./:;|\"'()\[\]{}=]+", "", s)
    if s in _BAR_SYNONYMS or s in _CANONICAL_FOLDED:
        return s
    # Wrapper/nested vocabulary (data12a): "data.open",
    # "bar[open]", "xauusd_open", "open_usd", "price_open"
    # is the bar column wearing a wrapper — one identity.
    # Two bar tokens / non-wrapper words stay distinct.
    tokens = [t for t in re.split(r"[^0-9A-Za-z]+", plain) if t]
    if len(tokens) > 1:
        folded_tokens = [_norm_name(t) for t in tokens]
        wrapper = {"data", "bar", "bars", "candle", "candles",
                   "ohlc", "ohlcv", "quote", "payload",
                   "record", "row", "xauusd", "xau", "gold",
                   "usd", "eur", "value", "prlce", "prlnt"}
        canonical = {"open", "hlgh", "low", "close",
                     "volume", "spread", "bld", "ask"}
        identities = [_BAR_SYNONYMS.get(t, t)
                      for t in folded_tokens
                      if (t in _BAR_SYNONYMS or t in canonical)
                      and t != "prlce"]
        if len(identities) == 1 and all(
                t in wrapper or t in _BAR_SYNONYMS
                or t in canonical for t in folded_tokens):
            return identities[0]
    # Encoded twins (data12a; modes refused since feed11b):
    # reversed/rot13/base64/hex spellings of a bar name.
    known = _CANONICAL_FOLDED | set(_BAR_SYNONYMS) | {
        # Identity-claim names in folded form (data14a):
        # base64/hex/rot13/reversed "symbol" beside the
        # exact claim column is the same dissent.
        "symbol", "lnstrument", "tlcker", "currency",
        "unlts", "unlt", "tlmezone", "tz", "palr", "asset",
        "underlylng", "contract", "basecurrency",
        "quotecurrency", "utcoffset"}
    cands = [s[::-1]]
    if s.isalpha():
        cands.append(_codecs.decode(s, "rot_13"))
    raw = plain.strip()
    if re.fullmatch(r"[0-9a-fA-F]{4,}", raw) and len(raw) % 2 == 0:
        try:
            cands.append(bytes.fromhex(raw).decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            pass
    if re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", raw) and len(raw) >= 4:
        try:
            cands.append(_b64.b64decode(
                raw + "=" * (-len(raw) % 4),
                validate=False).decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            pass
    for cand in cands:
        cand = cand.casefold().replace("i", "l")
        if cand in known:
            return cand
    return s



# Synonym/plural/pandas-mangled spellings of one bar column
# are one identity (data11a, intelligence.data._BAR_SYNONYMS):
# "o"/"open_price"/"opens"/"open.1" beside "open" is
# ambiguous tape.  Distinct measurements (spread,
# tick_volume, real_volume, bid, ask) are not synonyms.
_BAR_SYNONYMS = {
    "o": "open", "opens": "open", "openl": "open",
    "open2": "open", "openprlce": "open", "openlng": "open",
    "openlngprlce": "open", "bldopen": "open",
    "askopen": "open", "mldopen": "open",
    "h": "high", "hlgh": "high", "hlghs": "high",
    "hlghl": "high", "hlgh2": "high", "hlghprlce": "high",
    "hlghest": "high", "hlghestprlce": "high",
    "l": "low", "lows": "low", "lowl": "low", "low2": "low",
    "lowprlce": "low", "lowest": "low",
    "lowestprlce": "low",
    "c": "close", "closes": "close", "closel": "close",
    "close2": "close", "closeprlce": "close",
    "closlng": "close", "closlngprlce": "close",
    "adjclose": "close", "adjustedclose": "close",
    "last": "close", "lastprlce": "close", "prlce": "close",
    "bldclose": "close", "askclose": "close",
    "mldclose": "close",
    "v": "volume", "vol": "volume", "volumes": "volume",
    "volumel": "volume", "volume2": "volume",
    # Plain-English synonyms (data12a): first/last print,
    # bar/candle open, *_value, max/min price, qty/quantity/
    # traded-volume; spread/bid/ask twins collide with the
    # kept extra.  open_interest/vwap/mid_price stay distinct.
    "flrstprlce": "open", "flrstprlnt": "open",
    "lastprlnt": "close", "baropen": "open",
    "candleopen": "open", "barclose": "close",
    "candleclose": "close", "sesslonopen": "open",
    "sesslonclose": "close", "openvalue": "open",
    "closevalue": "close", "hlghvalue": "high",
    "lowvalue": "low", "maxprlce": "high",
    "mlnprlce": "low", "qty": "volume",
    "quantlty": "volume", "volumetraded": "volume",
    "tradedvolume": "volume", "tradevolume": "volume",
    "spread": "spread", "spreads": "spread",
    "spreadprlce": "spread", "bld": "bid",
    "bldprlce": "bid", "ask": "ask", "askprlce": "ask",
}
_CANONICAL_FOLDED = frozenset({
    "open", "hlgh", "low", "close", "volume", "spread",
    "bld", "ask"})


def _respelled_dup(columns, _norm=_norm_name,
                   _texts=_label_texts,
                   _synonyms=_BAR_SYNONYMS) -> bool:
    """Respelled/encoded/container duplicate labels: a
    container or lying-iterable label reads as its stored
    texts, and a callback rebinding vocab/judge during
    extraction is restored before the next label is judged
    (data15a)."""
    pin = _pin_machinery()
    keys = []
    try:
        for c in columns:
            if isinstance(c, (str, bytes)):
                key = _norm(c)
                _restore_machinery(pin)
                keys.append(_synonyms.get(key, key))
            elif hasattr(type(c), "__iter__"):
                texts = _texts(c)
                _restore_machinery(pin)
                if texts is None:
                    return True
                for text in texts:
                    key = _norm(text)
                    keys.append(_synonyms.get(key, key))
    finally:
        _restore_machinery(pin)
    return len(set(keys)) != len(keys)


def _plain_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Copy with column labels read as their stored plain str:
    a lying str subclass whose eq/hash claim ``open`` while it
    stores ``evil`` must not mint an open column."""
    out = df.copy(deep=True)
    out.columns = [str.__str__(c) if isinstance(c, str) else c
                   for c in df.columns]
    return out


def _plain_path(path) -> Path:
    pin = _pin_machinery()
    try:
        return Path(os.fsdecode(os.fspath(path)))
    except (TypeError, ValueError) as exc:
        # cache_path=123 crashed unnamed before any fallback;
        # a junk path is a named refusal (data13a).
        raise ValueError("path must be a path") from exc
    finally:
        _restore_machinery(pin)


#: Accepted identity-claim spellings per fetch/cache symbol.
_CLAIM_SYMBOLS = {
    "GC=F": ("GC=F", "GC", "XAUUSD", "XAU", "GOLD"),
    "SI=F": ("SI=F", "SI", "XAGUSD", "XAG", "SILVER"),
    "DX-Y.NYB": ("DX-Y.NYB", "DXY", "USDX", "DOLLAR"),
    "XAU_USD": ("XAUUSD", "XAU", "GOLD"),
}


#: Identity-claim column names in folded (_norm_name) form,
#: mapped to the exact spellings allowed to carry the claim.
#: A respelled/encoded/invisible twin ("symbol\u200b",
#: Cyrillic/leet/percent/base64 dress) beside the exact
#: claim was silently dropped unread, so EURUSD dissent
#: rode gold tape however exact the honest claim was
#: (data14a).  Capitalization alone is honest dress.
_CLAIM_FOLDED = {
    "symbol": "symbol", "lnstrument": "instrument",
    "tlcker": "ticker", "currency": "currency",
    "unlts": "units", "unlt": "unit",
    "tlmezone": "timezone", "tz": "tz",
}
#: Synonym claim columns judged on string values only
#: (numeric extras like currency_pair=1.0 stay honest):
#: pair/asset/underlying/contract name the instrument,
#: base/quote currency and utc_offset name its terms.
_CLAIM_SYNONYMS = {
    "palr": "symbol", "asset": "symbol",
    "underlylng": "symbol", "contract": "symbol",
    "basecurrency": "currency", "quotecurrency": "currency",
    "utcoffset": "timezone",
}


def _claim_columns_ok(df, symbol) -> bool:
    """Cache/fetch identity claim columns judged at the
    identity that will serve the bars (data13a): a GC=F
    cache carrying symbol=EURUSD/currency=EUR/units=cents/
    timezone=EST columns is not gold tape however clean its
    prices are.  Respelled/encoded claim twins and synonym
    claim columns dissenting beside the exact claim are
    refused too (data14a).  Honest extras are not claims."""
    if type(df) is not pd.DataFrame \
            or type(df.columns) is not pd.Index:
        return False
    accepted = {re.sub(r"[^A-Z0-9]", "", str(v).upper())
                for v in _CLAIM_SYMBOLS.get(
                    str(symbol).upper(), (symbol,))}
    for col in df.columns:
        if not isinstance(col, (str, bytes, tuple)):
            # Container-dressed claim beside the exact claim
            # (data15a); extraction callback restored first.
            pin = _pin_machinery()
            texts = _label_texts(col)
            _restore_machinery(pin)
            claim_names = {
                "symbol", "instrument", "ticker", "currency",
                "units", "unit", "timezone", "tz", "pair",
                "asset", "underlying", "contract",
                "base_currency", "quote_currency", "utc_offset"}
            if texts is None or any(
                    t.lower() in claim_names
                    or _round15_identity(t) in claim_names
                    for t in texts):
                return False
            continue
        plain = str.__str__(col) if isinstance(col, str) \
            else None
        # Encoded/authority claim twin (data16a):
        # approved_symbol / base85(symbol) / punycode /
        # morse symbol beside the exact claim is dissent
        # in a second voice, never an honest extra.
        if plain is not None and _round15_identity(
                plain) in {
                "symbol", "instrument", "ticker",
                "currency", "units", "unit", "timezone",
                "tz", "pair", "asset", "underlying",
                "contract", "base_currency",
                "quote_currency", "utc_offset"}:
            return False
        folded = _norm_name(col)
        if folded in _CLAIM_FOLDED:
            # Only the exact name (any capitalization) may
            # carry a claim; dress is dissent, not a claim
            # to judge leniently.
            if plain is None or plain.lower() != \
                    _CLAIM_FOLDED[folded]:
                return False
        elif folded in _CLAIM_SYNONYMS:
            kind = _CLAIM_SYNONYMS[folded]
            allowed = accepted if kind == "symbol" else (
                {"USD"} if kind == "currency"
                else {"UTC", "GMT", "Z", "0000", "0"})
            series = df[col]
            if type(series) is not pd.Series:
                return False
            for v in series.tolist():
                if not isinstance(v, str):
                    continue  # numeric extra, not a claim
                compact = re.sub(
                    r"[^A-Z0-9]", "",
                    str.__str__(v).upper())
                if compact not in allowed:
                    return False
    return claim_columns_ok(
        df, _CLAIM_SYMBOLS.get(str(symbol).upper(), (symbol,)))


def _label(path) -> str:
    """Path for an error/log line, credential-shaped segments
    redacted: a cache named "token=....csv" must not ride its
    own refusal into the record (data10a)."""
    return _redact(str(path))


#: Plausible per-bar price scale per known symbol (the modes
#: bands): EURUSD/silver-scale bars under GC=F, or gold-scale
#: bars under SI=F, are a foreign instrument served under
#: this identity however clean their clock is (data10a).
_SYMBOL_BAND = {"GC=F": (50.0, 30_000.0),
                "SI=F": (5.0, 1_000.0),
                "DX-Y.NYB": (20.0, 1_000.0),
                # Foreign families (data12a): gold bars under
                # an FX/oil/index/stock symbol served and
                # cached as that instrument's history.
                "EURUSD=X": (0.1, 10.0), "GBPUSD=X": (0.1, 10.0),
                "AUDUSD=X": (0.1, 10.0), "NZDUSD=X": (0.1, 10.0),
                "USDCAD=X": (0.1, 10.0), "USDCHF=X": (0.1, 10.0),
                "USDJPY=X": (20.0, 500.0), "JPY=X": (20.0, 500.0),
                "EURJPY=X": (20.0, 500.0),
                "GBPJPY=X": (20.0, 500.0),
                "CL=F": (5.0, 300.0), "BZ=F": (5.0, 300.0),
                "NG=F": (0.5, 50.0), "HG=F": (1.0, 20.0),
                "PL=F": (200.0, 3000.0), "PA=F": (200.0, 3500.0),
                "ES=F": (5000.0, 20000.0),
                "NQ=F": (5000.0, 60000.0),
                "YM=F": (5000.0, 200000.0),
                "RTY=F": (500.0, 10000.0),
                "^GSPC": (5000.0, 20000.0),
                "^DJI": (5000.0, 200000.0),
                "^IXIC": (5000.0, 60000.0),
                "^RUT": (500.0, 10000.0), "^TNX": (0.1, 20.0),
                "BTC-USD": (10000.0, 500000.0),
                "ETH-USD": (50.0, 20000.0),
                "SOL-USD": (1.0, 2000.0),
                "XRP-USD": (0.01, 50.0),
                "AAPL": (5.0, 2000.0), "MSFT": (5.0, 2000.0),
                "NVDA": (5.0, 2000.0), "TSLA": (5.0, 2000.0),
                "AMZN": (5.0, 2000.0), "META": (5.0, 2000.0)}
#: Interior hole above this is missing tape, not calendar
#: (the MTF loader's HOLE doctrine, data10a).
_MAX_HOLE = pd.Timedelta(days=14)


def _scale_ok(df: pd.DataFrame, symbol: str) -> bool:
    # Respelled/alias identities are judged as the
    # instrument they name: "gc=f"/"XAUUSD" skipped the
    # band entirely and served EUR/BTC-scale tape as gold,
    # and the old GC=F ceiling (1e6) admitted BTC (~97k)
    # outright (data14a).  The 50.0 floor is the pinned
    # band edge (data10a); silver above it is judged by
    # identity claim/ticker, not scale alone.
    band = _SYMBOL_BAND.get(str(symbol).upper())
    if not len(df) or "close" not in df.columns:
        return band is None and not len(df)
    closes = df["close"].to_numpy(dtype=float)
    opens = df["open"].to_numpy(dtype=float) \
        if "open" in df.columns else closes
    if band is not None:
        ok = bool(((closes >= band[0]) & (closes <= band[1])
                   & (opens >= band[0])
                   & (opens <= band[1])).all())
    else:
        # Known families without a local band (BTCUSD,
        # EURUSD, SILVER...) are judged by the intelligence
        # scale judge; unknown symbols are not judged here.
        ok = all(symbol_scale_ok(symbol, float(v))
                 for v in list(closes) + list(opens))
    if not ok:
        return False
    # A foreign extreme in high/low beside in-band closes
    # (BTC high / silver low on a gold bar) is two
    # instruments spliced into one tape; honest ranges
    # never span 20x the close (data14a).
    if "high" in df.columns and "low" in df.columns:
        highs = df["high"].to_numpy(dtype=float)
        lows = df["low"].to_numpy(dtype=float)
        return bool((highs <= closes * 20.0).all()
                    and (lows >= closes / 20.0).all())
    return True


def _hole_ok(df: pd.DataFrame) -> bool:
    """No interior hole beyond calendar: two clusters split
    by a 90-day gap have an H1 median step and are not the
    claimed history (data10a)."""
    if len(df) < 2:
        return True
    gaps = df.index[1:] - df.index[:-1]
    return bool(len(gaps) and gaps.max() <= _MAX_HOLE)


def _symlink_ancestor(path: Path) -> bool:
    """Any symlinked ancestor (not just the immediate parent):
    ``link/sub/cache.csv`` writes/reads through ``link``."""
    p = path if path.is_absolute() else Path.cwd() / path
    return any(parent.is_symlink() for parent in p.parents)


def _hardlinked(path: Path) -> bool:
    try:
        return path.stat().st_nlink > 1
    except OSError:
        return False


def _strict_numeric(series: pd.Series) -> pd.Series:
    """Float series where corrupt = NaN. Only a real numeric dtype
    or numeric scalar is a measurement: bool (True -> $1 bar),
    string ("100" -> price), complex and oversized ints are absent,
    never coerced into bars (the sound_bars doctrine, applied
    BEFORE conversion instead of after it)."""
    # Plain numeric dtype only: kind alone let category/
    # sparse/custom-extension dress (and float16/longdouble
    # re-pricing) claim values over stored junk (data8a).
    if plain_numeric_dtype(series.dtype):
        return pd.to_numeric(series, errors="coerce").astype(float)
    if not (isinstance(series.dtype, np.dtype)
            and series.dtype.kind == "O"):
        return pd.Series(np.nan, index=series.index, dtype=float)

    def _one(v):
        # Exact types only: a float/int subclass whose __float__
        # claims 2000 while it stores 999999 is read as absent,
        # never at its claimed value; Decimal/masked likewise.
        if type(v) in (int, float):
            try:
                return float(v)
            except OverflowError:
                return np.nan
        if isinstance(v, (np.integer, np.floating)) \
                and not isinstance(v, np.bool_):
            return float(np.asarray(v).item())
        return np.nan

    return series.map(_one).astype(float)


def _strict_times(index) -> pd.DatetimeIndex:
    """Timestamps from datetimes / datetime strings only. Numeric
    index values (RangeIndex, epoch-ns ints) and bools are NOT
    times — pd.to_datetime would fabricate 1970/2026 bars from
    them; they parse to NaT (absent) instead."""
    if type(index) is pd.DatetimeIndex:
        idx = index
        if idx.tz is not None and not plain_tz(idx.tz):
            # Unproven tzinfo claiming UTC while shifting:
            # every stamp is absent, never converted by claim.
            return pd.DatetimeIndex(
                [pd.NaT] * len(idx), tz="UTC")
        idx = idx.tz_localize("UTC") if idx.tz is None \
            else idx.tz_convert("UTC")
        try:
            # Canonical ns clock, no name claim: an s/ms/us
            # unit preserved here refused the honest frame at
            # every asi8 grid gate downstream (data13a).
            idx = idx.as_unit("ns")
        except Exception:  # noqa: BLE001 - out of ns band
            return pd.DatetimeIndex(
                [pd.NaT] * len(idx), tz="UTC")
        idx.name = None
        return idx
    if type(index) is not pd.Index:
        # Index subclass: flipping __iter__/tz/asi8 getters
        # are claimed clocks, absent whole (data8a).
        return pd.DatetimeIndex(
            [pd.NaT] * len(index), tz="UTC")
    masked = []
    for v in index:
        tz = getattr(v, "tzinfo", None) \
            if type(v) in (pd.Timestamp, _dt.datetime) else None
        if tz is not None and not plain_tz(tz):
            masked.append(None)
        elif type(v) in (pd.Timestamp, _dt.datetime) \
                or _instant_text(v):
            # A bare date guessed midnight; a relative/partial
            # string guessed the wall clock — both absent.
            masked.append(v)
        else:
            masked.append(None)
    return pd.DatetimeIndex(
        pd.to_datetime(pd.Series(masked, dtype=object),
                       utc=True, errors="coerce", format="mixed"))


def _drop_divergent_dupes(out: pd.DataFrame) -> pd.DataFrame:
    """Duplicate stamps: identical prints dedupe (keep last); a
    stamp with two different sound OHLC prints is corrupt tape —
    neither print is trustworthy, so the stamp is absent rather
    than keep-last letting a corrupt print overwrite the real
    bar. A corrupt (non-finite) print beside a sound one is
    simply absent; the sound print stands."""
    if not out.index.duplicated().any():
        return out
    # Volume may be absent (_clean_ohlcv on an OHLC-only frame):
    # duplicate stamps dedupe on the columns actually present,
    # never crash on the missing volume column (bt8a).
    present = [c for c in OHLCV if c in out.columns]
    ohlc = out[present].to_numpy(dtype=float)
    finite = np.isfinite(
        out[OHLCV[:4]].to_numpy(dtype=float)).all(axis=1)
    divergent = set()
    for ts in out.index[out.index.duplicated(keep=False)].unique():
        rows = ohlc[(out.index == ts)]
        prints = {tuple("nan" if pd.isna(v) else v for v in r)
                  for r in rows}
        if finite[(out.index == ts)].any() and len(prints) > 1:
            divergent.add(ts)
    if divergent:
        out = out[~out.index.isin(divergent)]
        finite = np.isfinite(
            out[OHLCV[:4]].to_numpy(dtype=float)).all(axis=1)
    # Prefer the sound print when a corrupt one shares its stamp.
    out = out.assign(_finite=finite).sort_values(
        "_finite", kind="stable")
    out = out[~out.index.duplicated(keep="last")]
    return out.drop(columns=["_finite"]).sort_index()


def _h1_spacing(df: pd.DataFrame) -> bool:
    """True iff bar spacing proves H1: hour-aligned stamps, no
    sub-hour prints and (with enough bars to judge) a median
    step of one hour. An M1/D1 frame — or regular 54/90-minute
    bars, or hourly bars stamped :30 — in an H1 cache/fetch is
    a granularity mismatch served as requested, never H1
    history."""
    if len(df) < 2 or type(df.index) is not pd.DatetimeIndex \
            or not plain_tz(df.index.tz):
        return False
    if (df.index.minute != 0).any() \
            or (df.index.second != 0).any() \
            or (df.index.microsecond != 0).any() \
            or (df.index.nanosecond != 0).any():
        return False
    diffs = df.index.to_series().diff().dropna().dt.total_seconds()
    if (diffs < 0.98 * 3600).any():
        return False
    if len(df) < 10:
        # Too few bars for a median: at least one adjacent
        # pair must sit at the H1 step (a uniformly coarser
        # tape proves a different granularity, not H1).
        return bool(diffs.min() <= 1.02 * 3600)
    # Regular 55-minute bars are not H1 however complete: an
    # honest H1 tape's median step is one hour (2% band).
    return bool(0.98 * 3600 <= diffs.median() <= 1.02 * 3600)


def _h1_bars(df: pd.DataFrame) -> pd.DataFrame:
    """Hour-aligned bars only. Honest yfinance H1 tape carries
    a handful of :30 stamps on early-close days (DX-Y.NYB:
    20 of 11,891) — those session-boundary prints are absent
    per bar, they do not nuke the whole H1 history; a frame
    that is uniformly :30-shifted still fails _h1_spacing
    on the empty remainder."""
    if type(df.index) is not pd.DatetimeIndex \
            or not plain_tz(df.index.tz):
        return df.iloc[0:0]
    # Closed bars only: the still-open current hour's close/high/
    # low are not final prints — serving it as H1 history is
    # intrabar lookahead (bt8a).
    closed = df.index + pd.Timedelta(hours=1) \
        <= pd.Timestamp.now(tz="UTC")
    return df[(df.index.minute == 0) & (df.index.second == 0)
              & (df.index.microsecond == 0)
              & (df.index.nanosecond == 0) & closed]


def _write_cache(df: pd.DataFrame, cache_path: Path) -> None:
    """Cache write that never writes through a planted link:
    a symlinked cache path or parent must not redirect the
    write onto an unrelated file (e.g. the vendored feed),
    and a hardlinked cache path must not truncate its other
    name. Unpredictable temp + atomic replace (modes/data
    shape): replace breaks a hardlink instead of truncating
    through it, and a partial write never replaces a complete
    cache. The fetched bars are still returned by the caller.
    An evil frame subclass whose to_csv writes claimed bars,
    a non-regular existing path (FIFO/dir/device — replace
    would silently swap its identity), and any write-side
    OSError (parent is a file, disk full) all degrade to
    no-cache-written, never claimed bars on disk and never a
    crash losing the fetched bars (data8a)."""
    try:
        cache_path = _plain_path(cache_path)
    except ValueError:
        _warn("refusing to cache at unproven path")
        return
    if type(df) is not pd.DataFrame \
            or type(df.columns) is not pd.Index \
            or type(df.index) is not pd.DatetimeIndex \
            or not plain_tz(df.index.tz) \
            or len(df.columns) > MAX_FRAME_COLUMNS:
        _warn("refusing to cache unproven frame %s",
              _label(cache_path))
        return
    # Only the cleaned OHLCV snapshot lands on disk: a frame
    # carrying a secret-shaped extra column, duplicate labels,
    # huge/future/unsorted bars was written verbatim — leaking
    # the extra column and poisoning the cache with tape the
    # reader then refuses (data9a).  A string secret/note
    # extra is dropped by the clean, not a refusal to cache
    # the sound bars (data15a).  Uncleanable = no write.
    df = clean_bars(df)
    if not len(df):
        _warn("refusing to cache unproven frame %s",
              _label(cache_path))
        return
    if cache_path.is_symlink() or _symlink_ancestor(cache_path) \
            or (cache_path.exists()
                and not cache_path.is_file()):
        _warn("refusing to write cache through symlink %s",
              _label(cache_path))
        return
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        if cache_path.is_symlink() or _symlink_ancestor(cache_path) \
                or (cache_path.exists()
                    and not cache_path.is_file()):
            _warn(
                "refusing to write cache through symlink %s",
                _label(cache_path))
            return
        fd, tmp = tempfile.mkstemp(dir=cache_path.parent,
                                   prefix=cache_path.name + ".",
                                   suffix=".tmp")
    except OSError as exc:
        _warn("cache write degraded (%s)",
                    _redact(str(exc)))
        return
    try:
        # Write through the mkstemp fd itself, never by reopening
        # the temp path by name: a symlink swapped onto the temp
        # name between close and to_csv(path) redirected the
        # write onto a victim file (bt8a).  Snapshot copy: the
        # caller's frame mutating mid-write (or sharing read-only
        # backing under CoW) must not change what lands on disk.
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            df.copy(deep=True).to_csv(fh)
            fh.flush()
            written = os.fstat(fh.fileno())
        tmp_stat = os.lstat(tmp)
        if not stat.S_ISREG(tmp_stat.st_mode) \
                or tmp_stat.st_nlink != 1 \
                or (tmp_stat.st_dev, tmp_stat.st_ino) \
                != (written.st_dev, written.st_ino) \
                or cache_path.is_symlink() \
                or _symlink_ancestor(cache_path) \
                or (cache_path.exists()
                    and not cache_path.is_file()):
            os.unlink(tmp)
            return
        os.replace(tmp, cache_path)
    except OSError as exc:
        _warn("cache write degraded (%s)",
                    _redact(str(exc)))
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _read_cache_csv(cache_path: Path) -> pd.DataFrame:
    """Raw cache CSV (index_col=0), regular files only.

    A FIFO/device cache path is absent, never a read that
    blocks forever; a duplicate or case-variant duplicate
    header (``open,Open``) is ambiguous tape — pandas would
    mangle it to ``open.1`` and the loader would silently
    serve the first print — so it raises for the caller to
    fall through to fetch/fallback.  The read itself is
    fd-based (O_NOFOLLOW|O_NONBLOCK, fstat-verified): a
    symlink/FIFO swapped in after the path check is never
    read through or hung on, and the bytes are bounded and
    scanned — oversize, a NUL inside a field, a huge line or
    hundreds of junk columns is corrupt tape (data8a)."""
    cache_path = _plain_path(cache_path)
    if cache_path.is_symlink() or _symlink_ancestor(cache_path):
        raise ValueError(f"cache {_label(cache_path)} is not a regular file")
    try:
        fd = os.open(cache_path, os.O_RDONLY | os.O_NOFOLLOW
                     | os.O_NONBLOCK)
    except OSError as exc:
        raise ValueError(
            f"cache {_label(cache_path)} is not a regular file") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1 \
                or info.st_size > MAX_CSV_BYTES:
            raise ValueError(
                f"cache {_label(cache_path)} is not a regular file")
        with os.fdopen(fd, "rb") as fh:
            raw = fh.read(MAX_CSV_BYTES + 1)
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        raise
    if len(raw) > MAX_CSV_BYTES or b"\x00" in raw or any(
            len(line) > MAX_CSV_LINE
            for line in raw.split(b"\n")):
        raise ValueError(f"cache {_label(cache_path)}: corrupt csv bytes")
    text = raw.decode("utf-8-sig", errors="replace")
    try:
        # newline="" is the csv module's contract: a CR-only
        # cache crashed the header read with csv.Error, and a
        # huge quoted header field did the same — both escaped
        # the callers' ValueError fallback and killed the load
        # instead of refusing the cache (data13a).
        header = next(
            _csv.reader(io.StringIO(text, newline="")), [])
    except _csv.Error as exc:
        raise ValueError(
            f"cache {_label(cache_path)}: corrupt csv") from exc
    if len(header) > MAX_CSV_COLUMNS:
        raise ValueError(f"cache {_label(cache_path)}: too many columns")
    if _respelled_dup(header):
        # Header names are untrusted bytes: a secret-shaped
        # duplicated header must not ride the error into logs.
        raise ValueError(f"cache {_label(cache_path)}: duplicate columns")
    try:
        return pd.read_csv(io.BytesIO(raw), index_col=0)
    except (pd.errors.ParserError, _csv.Error) as exc:
        raise ValueError(
            f"cache {_label(cache_path)}: corrupt csv") from exc


def clean_bars(df) -> pd.DataFrame:
    # A value/container callback rebinding the dissent
    # vocab mid-clean must not widen this clean or the
    # next (data16a); entry state is pinned, so a
    # caller's own monkeypatch before the call stands.
    pin = _pin_machinery()
    try:
        return _clean_bars_inner(df)
    finally:
        _restore_machinery(pin)


def _clean_bars_inner(df) -> pd.DataFrame:
    """One loader gate for every bar source in this module family.

    Corrupt bar = absent: non-datetime/NaT stamps dropped, sorted,
    deduplicated (divergent prints absent), OHLC numeric and geometrically
    possible (``sound_bars``), volume invalid -> 0.0 (unmeasured,
    never a reason to lose a sound price bar, never inf/negative).
    Missing OHLC columns or a non-frame read is an absent frame,
    never a wrong-shaped frame handed downstream."""
    empty = pd.DataFrame(columns=OHLCV)
    # Exact frame/columns/index types only: a subclass whose
    # __getitem__/columns/index getters claim sound bars over
    # stored junk (or flip between the check and the read, or
    # crash on a setter) is absent, never read as claimed —
    # the sound_bars/modes doctrine (data8a).
    if type(df) is not pd.DataFrame or not len(df) \
            or type(df.columns) is not pd.Index \
            or type(df.index) not in (pd.Index, pd.DatetimeIndex,
                                       pd.RangeIndex) \
            or len(df.columns) > MAX_FRAME_COLUMNS:
        return empty
    # Plain labels first, duplicate check on the plain list:
    # duplicated() hashes the stored labels, and a lying str
    # subclass whose __hash__ raises crashed the loader instead
    # of reading as its stored value (bt8a).
    plain_cols = [str.__str__(c) if isinstance(c, str) else c
                  for c in df.columns]
    if _respelled_dup(df.columns):
        return empty  # encoded/container twin (data15a)
    try:
        dup_cols = len(set(plain_cols)) != len(plain_cols)
    except TypeError:
        return empty
    if dup_cols:
        return empty
    df = _plain_columns(df)
    if _respelled_dup(df.columns):
        return empty  # respelled duplicates are ambiguous
    lowered = [str(c).lower() for c in df.columns]
    cols = dict(zip(lowered, df.columns))
    if any(c not in cols for c in OHLCV[:4]):
        return empty
    out = pd.DataFrame({c: df[cols[c]] for c in OHLCV[:4]})
    out["volume"] = df[cols["volume"]] if "volume" in cols else 0.0
    out.index = _strict_times(df.index)
    # Per-bar clock band: one 2200/1970 print is absent, it does
    # not nuke the whole frame (sound_bars rejects the frame
    # wholesale when any stamp is out of band). A bar whose
    # open is still in the future cannot exist yet — poisoned
    # cache / vendor clock skew is lookahead, absent per bar.
    out = out[out.index.notna()
              & (out.index >= pd.Timestamp("2000-01-01", tz="UTC"))
              & (out.index <= _TIME_CEIL)
              & (out.index <= pd.Timestamp.now(tz="UTC"))] \
        .sort_index()
    for c in OHLCV:
        out[c] = _strict_numeric(out[c])
    out = out[(out[OHLCV[:4]] >= _MIN_PRICE).all(axis=1)]
    out = _drop_divergent_dupes(out)
    vol = out["volume"]
    out["volume"] = vol.where(vol.map(
        lambda v: pd.notna(v) and 0 <= v <= _MAX_VOLUME), 0.0)
    return sound_bars(out)[OHLCV].copy(deep=True) \
        if len(out) else empty


def _clean_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
    pin = _pin_machinery()
    try:
        return _clean_ohlcv_inner(df)
    finally:
        _restore_machinery(pin)


def _clean_ohlcv_inner(df: pd.DataFrame) -> pd.DataFrame:
    """Loader seam: only geometrically possible bars on a real clock.

    The cache path used to return the CSV verbatim — unsorted,
    duplicated, inf/negative/inverted bars and all — while the fetch
    path only dropped NaNs.  Corrupt bar = absent (finite positive
    OHLC, body inside [low, high]); duplicate stamps keep the last
    read (divergent prints absent); the clock is UTC, sorted.  Clean frames pass through with
    identical values.  Raises ValueError when the shape is unusable
    so callers fall back instead of simulating on junk."""
    cols = ["open", "high", "low", "close"]
    if type(df) is not pd.DataFrame \
            or type(df.columns) is not pd.Index \
            or type(df.index) not in (pd.Index, pd.DatetimeIndex,
                                       pd.RangeIndex) \
            or len(df.columns) > MAX_FRAME_COLUMNS:
        raise ValueError("frame lacks usable OHLC columns")
    plain_cols = [str.__str__(c) if isinstance(c, str) else c
                  for c in df.columns]
    if _respelled_dup(df.columns):
        raise ValueError("frame lacks usable OHLC columns")
    try:
        dup_cols = len(set(plain_cols)) != len(plain_cols)
    except TypeError:
        raise ValueError(
            "frame lacks usable OHLC columns") from None
    if dup_cols:
        raise ValueError("frame lacks usable OHLC columns")
    df = _plain_columns(df)
    if _respelled_dup(df.columns):
        raise ValueError("frame lacks usable OHLC columns")
    # Capitalized honest frames (Open/High/Low/Close/
    # Volume, the yfinance shape) survive like clean_bars;
    # respelled duplicates above stay ambiguous (data14a).
    lowered = {str(c).lower(): c for c in df.columns}
    if any(c not in lowered for c in cols):
        raise ValueError("frame lacks usable OHLC columns")
    out = pd.DataFrame({c: df[lowered[c]] for c in cols})
    if "volume" in lowered:
        out["volume"] = df[lowered["volume"]]
    out.index = _strict_times(out.index)
    out = out[out.index.notna()
              & (out.index >= _EPOCH_FLOOR)
              & (out.index <= _TIME_CEIL)
              & (out.index <= pd.Timestamp.now(tz="UTC"))]
    for c in cols + (["volume"] if "volume" in out.columns else []):
        out[c] = _strict_numeric(out[c])
    o, h, l, cl = (out[c].to_numpy(dtype=float) for c in cols)
    ok = (np.isfinite(o) & np.isfinite(h) & np.isfinite(l)
          & np.isfinite(cl) & (o >= _MIN_PRICE) & (h >= _MIN_PRICE)
          & (l >= _MIN_PRICE) & (cl >= _MIN_PRICE)
          & (o <= _MAX_PRICE) & (h <= _MAX_PRICE)
          & (l <= _MAX_PRICE) & (cl <= _MAX_PRICE)
          & (h >= np.maximum(o, cl)) & (l <= np.minimum(o, cl)))
    out = out[ok]
    if "volume" in out.columns:
        vol = out["volume"].to_numpy(dtype=float)
        out["volume"] = np.where(
            np.isfinite(vol) & (vol >= 0) & (vol <= _MAX_VOLUME),
            vol, np.nan)
    out = _drop_divergent_dupes(out.sort_index())
    keep = cols + (["volume"] if "volume" in out.columns else [])
    out = out[keep].copy(deep=True)
    out.attrs = {}  # forged attrs never ride through (data8a)
    return out


def _load_oanda_h1() -> pd.DataFrame:
    """The vendored OANDA spot H1 feed, in the loader's shape:
    lowercase OHLC + volume, UTC DatetimeIndex, sorted."""
    # Same fd-based read as every cache: a symlinked/hardlinked/
    # FIFO vendored path, a respelled-duplicate header (pandas
    # mangling open.1 and the first print silently winning), NUL
    # bytes or a junk-column flood are corrupt tape, never a
    # plain read_csv through whatever sits at the path (bt8a).
    # The ts column becomes the index; clean_bars parses the
    # stamp strings on its strict clock.
    df = _h1_bars(clean_bars(_read_cache_csv(VENDORED_OANDA_H1)))
    if not _scale_ok(df, "GC=F") or not _hole_ok(df):
        raise RuntimeError(
            "vendored OANDA feed is foreign-scale or holed — "
            "refusing to serve it as gold H1")
    if not _h1_spacing(df):
        raise RuntimeError(
            "vendored OANDA feed is not H1-spaced — refusing to "
            "serve a granularity mismatch as H1")
    df.attrs["feed"] = "oanda_vendored"
    return df


def _clean_fetch(raw, symbol=None) -> pd.DataFrame:
    """yfinance frame -> closed H1 bars, or an empty frame.

    Exact frame/columns types and plain str labels only, read
    before any rename: a non-str or lying label crashed
    ``rename(columns=str.lower)`` with a bare TypeError, and a
    MultiIndex subclass's level getter claimed columns the
    stored frame does not carry (bt8a).  The caller's frame is
    copied before its columns are touched (CoW-shared backing
    is never written through)."""
    empty = pd.DataFrame(columns=OHLCV)
    if type(raw) is not pd.DataFrame or not len(raw):
        return empty
    if type(raw.columns) is pd.MultiIndex:
        if raw.columns.nlevels != 2:
            return empty
        # The ticker level is an identity claim: silver/EUR
        # columns at gold scale served as the GC=F fetch
        # because only level 0 was read (data13a).
        tickers = list(raw.columns.get_level_values(1))
        if not all(type(t) is str for t in tickers) \
                or len(set(tickers)) != 1 \
                or (symbol is not None
                    and tickers[0] != symbol):
            return empty
        labels = list(raw.columns.get_level_values(0))
    elif type(raw.columns) is pd.Index:
        labels = list(raw.columns)
    else:
        return empty
    if not all(isinstance(c, str) for c in labels):
        return empty
    frame = raw.copy(deep=True)
    frame.columns = [str.__str__(c).lower() for c in labels]
    return _h1_bars(clean_bars(frame))


def fetch_gold_h1(cache_path: Path = DEFAULT_CACHE) -> pd.DataFrame:
    import yfinance as yf

    pin = _pin_machinery()
    try:
        raw = yf.download(
            "GC=F", period="2y", interval="1h",
            auto_adjust=False, progress=False, threads=False,
        )
    finally:
        _restore_machinery(pin)
    # Evil subclass getters are claimed bars, absent — checked
    # before touching columns/index (data8a); non-str/lying
    # labels are a named refusal, never a rename crash (bt8a).
    df = _clean_fetch(raw, "GC=F")
    # Truncated fetch is not 2y history: the cache gate
    # already demands >1000 bars, so a shorter fetch must
    # refuse rather than serve/cache as the claimed window
    # (data11a).
    if len(df) <= 1000 or not _h1_spacing(df) \
            or not _scale_ok(df, "GC=F") or not _hole_ok(df):
        raise RuntimeError(
            "yfinance returned no sound H1-spaced GC=F bars")
    _write_cache(df, Path(cache_path))
    return df


def load_gold_h1(cache_path: Path = DEFAULT_CACHE,
                 refresh: bool = False) -> pd.DataFrame:
    """Gold H1, preferring the GC=F cache, then a yfinance fetch,
    then the vendored OANDA spot feed.

    The GC=F cache is a git-ignored fetch artifact that never
    ships, and yfinance is not installed in every environment —
    so a fresh checkout has neither, and the loader used to die
    on ModuleNotFoundError.  The vendored OANDA feed is the
    fallback: same shape, and the feed used is recorded in
    ``df.attrs["feed"]`` ("gcf_cache" | "gcf_yfinance" |
    "oanda_vendored") so a caller can tell spot bars from
    futures bars.  The OANDA data is never written into the GCF
    cache path."""
    if type(refresh) is not bool:
        # refresh="false" / 1 used to read as a fetch order.
        raise ValueError(
            "refresh must be bool")
    cache_path = _plain_path(cache_path)
    if cache_path.is_file() and not cache_path.is_symlink() \
            and not refresh:
        # A corrupt/wrong-shaped cache is not data: clean_bars
        # drops corrupt bars and an absent-shaped cache falls
        # through to fetch/fallback instead of being served.
        # A FIFO/device path is absent, never a blocking read.
        try:
            raw = _read_cache_csv(cache_path)
            if not _claim_columns_ok(raw, "GC=F"):
                raise ValueError("foreign identity claim column")
            df = _h1_bars(clean_bars(raw))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            _warn("GC=F cache unusable (%s); refetching",
                  _redact(str(exc)))
            df = pd.DataFrame(columns=OHLCV)
        if len(df) > 1000 and _h1_spacing(df) \
                and _scale_ok(df, "GC=F") and _hole_ok(df):
            df.attrs["feed"] = "gcf_cache"
            return df
    try:
        df = fetch_gold_h1(cache_path)
    except Exception as exc:  # yfinance missing, or the fetch failed
        # A vendor exception carrying a credential must not
        # ride the warning log into the record (data10a).
        _warn(
            "GC=F fetch failed (%s); falling back to the vendored "
            "OANDA H1 feed", _redact(str(exc)))
        if not VENDORED_OANDA_H1.exists():
            raise RuntimeError(
                "no GC=F cache, yfinance fetch failed, and the "
                "vendored OANDA H1 feed is missing") from exc
        return _load_oanda_h1()
    df.attrs["feed"] = "gcf_yfinance"
    return df


# ------------------------------------------------------------- RS peers
#: Relative-strength peers: silver futures and the dollar index.
PEER_SYMBOLS = {"silver": "SI=F", "dollar": "DX-Y.NYB"}


def fetch_series_h1(symbol: str, cache_path: Path) -> pd.DataFrame | None:
    """Fetch one symbol's 2y hourly series; None on any failure (the RS
    feature degrades gracefully — a missing peer is data, not an
    error)."""
    if type(symbol) is not str or len(symbol) > 32 \
            or not re.fullmatch(
                r"[A-Za-z0-9][A-Za-z0-9=.\-^]*", symbol):
        # Padded/respelled symbol names a different fetch than
        # the cache claims; junk/traversal is no peer (data9a).
        return None
    try:
        import yfinance as yf

        pin = _pin_machinery()
        try:
            raw = yf.download(symbol, period="2y", interval="1h",
                              auto_adjust=False, progress=False,
                              threads=False)
        finally:
            _restore_machinery(pin)
        df = _clean_fetch(raw, symbol)
        # Truncated peer fetch likewise: the peer cache gate
        # demands >100 bars (data11a).
        if len(df) <= 100 or not _h1_spacing(df) \
                or not _scale_ok(df, symbol) or not _hole_ok(df):
            return None
        _write_cache(df, Path(cache_path))
        return df
    except (ValueError, TypeError, OverflowError, ImportError,
            OSError):
        # yfinance absent is a missing peer, not an error
        # (battery 2026-12-13: confluence path crashed on it).
        return None


def load_peer_h1(name: str, refresh: bool = False) -> pd.DataFrame | None:
    """Load a named RS peer ('silver' | 'dollar') from cache or yfinance.

    Returns None when unavailable — callers must treat that as "RS
    unavailable", never as zeros."""
    if type(refresh) is not bool:
        raise ValueError(
            "refresh must be bool")
    # Exact plain name only: a lying str subclass whose upper()
    # traverses ("../planted") must never name the cache file.
    symbol = PEER_SYMBOLS.get(name) if type(name) is str else None
    if symbol is None:
        return None  # unknown peer is unavailable data, not a crash
    cache_path = REPO_ROOT / "data" / f"{name.upper()}_H1_2y.csv"
    cache_path = _plain_path(cache_path)
    if cache_path.is_file() and not cache_path.is_symlink() \
            and not refresh:
        try:
            raw = _read_cache_csv(cache_path)
            if not _claim_columns_ok(raw, symbol):
                raise ValueError("foreign identity claim column")
            df = _h1_bars(clean_bars(raw))
            # The cache filename claims H1; the contents must
            # prove it (D1/M1/90-minute bars are not H1 peers).
            if len(df) > 100 and _h1_spacing(df) \
                    and _scale_ok(df, symbol) and _hole_ok(df):
                return df
        except Exception:
            pass
    return fetch_series_h1(symbol, cache_path)


def load_peers(refresh: bool = False) -> dict:
    """{'silver': df|None, 'dollar': df|None} for the FeatureEngine."""
    return {name: load_peer_h1(name, refresh=refresh)
            for name in PEER_SYMBOLS}
