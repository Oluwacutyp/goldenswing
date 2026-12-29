"""FX history ingest — one canonical frame shape for every lawful source.

The owner's currency-pairs method (playbooks/owner_method.py) is
symbol-agnostic and measured on gold; the pairs version needs
per-pair M5/M15/H1/H4 history with spread.  Whichever archive route
the owner picks (his MT5 box export, HistData, Dukascopy, OANDA
practice, an API), the bars land here first and leave in ONE shape:

- index: tz-aware UTC bar-open timestamps, strictly increasing
- columns: open/high/low/close (bid, the MT5 convention), volume,
  spread_price (ask-bid in PRICE units, NaN when the source does
  not report spread — never 0, which would fake a free trade),
  source_bars (lower bars composed into this bar; resample only)

Spread discipline (the 10x point lesson, execution/risk.py): MT5
reports spread in POINTS, and a point is per-symbol (gold 0.001,
EURUSD 0.00001, USDJPY 0.001).  Points are converted to price only
with an explicitly supplied, measured point for that symbol.
Without one, spread_price stays NaN and the raw points ride along
in spread_points for later conversion — never assumed.

Timezone discipline: HistData stamps fixed EST (UTC-5, no DST);
MT5 export CSVs from /export_all are already UTC; Dukascopy is UTC.
Each loader states its conversion; nothing guesses.
"""
from __future__ import annotations

import base64 as _b64
import binascii as _binascii
import codecs as _codecs
import datetime as _dt
import html
import math
import os
import re
import unicodedata
import urllib.parse
from pathlib import Path
from types import MappingProxyType as _MappingProxy

import numpy as np
import pandas as pd

from ..intelligence.data import redact_secrets, symbol_scale_ok

#: The seven majors the pairs method needs first, then the crosses
#: that come free/cheap on the same routes.
MAJORS = ("EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD",
          "NZDUSD", "USDCHF")
CROSSES = ("EURGBP", "EURJPY", "GBPJPY", "EURCHF", "AUDJPY",
           "EURAUD", "GBPCHF", "CADJPY")

TF_MINUTES = {"M1": 1, "M5": 5, "M15": 15, "M30": 30,
              "H1": 60, "H4": 240, "D1": 1440}
_RESAMPLE_RULE = {"M5": "5min", "M15": "15min", "H1": "1h",
                  "H4": "4h", "D1": "1D"}

CANONICAL_COLUMNS = ["open", "high", "low", "close", "volume",
                     "spread_price"]


def _pin_machinery():
    """Snapshot module vocab/code/defaults before an external
    callback (frame copy probe, stream read, __fspath__): a
    callback rebinding CANONICAL_COLUMNS / _clean_numeric /
    load_mt5_export_csv.__defaults__ mid-ingest must not
    change the gates the bars are judged by, or the next
    call (data14a).  Entry state is pinned, so a caller's
    own monkeypatch before the call still stands."""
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


def _label(path) -> str:
    """Path for an error line, credential-shaped segments
    redacted: a bundle named "token=....zip" must not ride
    its own refusal into the record (data14a)."""
    return _redact(str(path))

#: Bars stamped before this are epoch fabrications (an integer
#: index / epoch-seconds value coerced to a timestamp), never FX
#: history — absent, not 1970 bars.
_EPOCH_FLOOR = pd.Timestamp("1980-01-01", tz="UTC")
#: Magnitude/clock caps mirroring intelligence.data.sound_bars:
#: a finite 1e308 price or a year-2200 stamp is corrupt data.
_MAX_PRICE = 1e7
_MIN_PRICE = 1e-7
_MAX_VOLUME = 1e15
_TIME_CEIL = pd.Timestamp("2100-12-31", tz="UTC")
_NUMERIC_STR = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$")
#: Ingest bounds (data8b): a CSV beyond this is not an MT5 export
#: (years of M1 is tens of MB); an in-memory frame beyond this is
#: not a bar frame this ingest can honestly process.
_MAX_CSV_BYTES = 256 * 1024 * 1024
_MAX_FRAME_ROWS = 20_000_000

_HOMOGLYPHS = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0445": "x", "\u0443": "y", "\u0456": "i",
    "\u0458": "j", "\u0455": "s", "\u04bb": "h", "\u043c": "m",
    "\u043d": "h", "\u0442": "t", "\u043a": "k", "\u0432": "b",
    "\u03bf": "o", "\u03b1": "a", "\u03b5": "e", "\u03c1": "p",
    "\u03c4": "t", "\u03bd": "v", "\u03ba": "k", "\u03c7": "x",
    "\u0131": "i", "\u017f": "s", "\u2113": "l", "\u0585": "o",
    "\u03b9": "i", "\u03c5": "u", "\u00f8": "o",
    "\u0142": "l", "\u0251": "a", "\u0261": "g",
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
    "0": "o", "1": "i", "3": "e", "4": "a", "5": "s",
    "7": "t", "8": "b", "@": "a", "$": "s", "!": "i",
    "|": "i", "+": "t", "l": "i",
})


def _fold_name(name) -> str:
    plain = str.__str__(name) if isinstance(name, str) else str(name)
    s = plain
    for _ in range(8):
        decoded = html.unescape(urllib.parse.unquote(s))
        decoded = re.sub(
            r"\\u([0-9a-fA-F]{4})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        decoded = re.sub(
            r"\\x([0-9a-fA-F]{2})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        decoded = re.sub(
            r"\\U([0-9a-fA-F]{8})",
            lambda m: chr(int(m.group(1), 16))
            if int(m.group(1), 16) < 0x110000 else m.group(0),
            decoded)
        decoded = re.sub(
            r"%u([0-9a-fA-F]{4})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        if decoded == s:
            break
        s = decoded
    s = unicodedata.normalize("NFKC", s)
    s = "".join(c for c in s
                if unicodedata.category(c)
                not in ("Cf", "Cc", "Cs", "Mn", "Me"))
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.translate(_HOMOGLYPHS).casefold().translate(_LEET)
    # Separator/quote/bracket dressing ("point:", "[point]",
    # "point;") is one identity with the plain name (data14a:
    # duplicate JSON keys in that dress were served).
    return re.sub(r"[\s_\-./:;|\"'()\[\]{}=<>+]+", "",
                  s).replace("rn", "m")


#: Vocabulary whose encoded spellings (base64/hex/rot13/
#: reversed) are the same name: bar/claim/manifest/secret
#: words.  "cG9pbnQ=" beside "point" in a manifest, or
#: "dG9rZW4=" carrying a credential, is that field wearing
#: an encoding — never an ignorable extra (data14a).
_KNOWN_WORDS = (
    "open", "high", "low", "close", "volume", "spread",
    "bid", "ask", "time", "symbol", "instrument", "ticker",
    "pair", "asset", "underlying", "contract", "currency",
    "base_currency", "quote_currency", "units", "unit",
    "timezone", "tz", "utc_offset", "symbols",
    "broker_symbol", "point", "digits", "bars", "count",
    "file", "first", "last", "kind", "manifest", "author",
    "token", "secret", "password", "passwd", "apikey",
    "credential", "login", "auth", "bearer", "session",
    "cookie", "private", "accesskey", "spread_price",
    "spread_points", "source_bars", "real_volume",
)
_KNOWN_FOLDED = frozenset(_fold_name(w) for w in _KNOWN_WORDS)

_DISSENT_STEMS = _MappingProxy({
    **{w.replace("_", ""): w for w in _KNOWN_WORDS},
    "opening": "open", "opens": "open",
    "highest": "high", "highs": "high",
    "lowest": "low", "lows": "low",
    "closing": "close", "closes": "close",
    "pass": "pass", "pwd": "pwd",
    "passphrase": "passphrase"})
_AUTHORITY_STEMS = _MappingProxy({
    k: v for k, v in _DISSENT_STEMS.items()
    if v in ("open", "high", "low", "close", "symbol",
             "instrument", "ticker", "pair", "asset",
             "underlying", "contract", "currency",
             "base_currency", "quote_currency", "units",
             "unit", "timezone", "tz", "utc_offset",
             "symbols", "broker_symbol", "point", "digits",
             "time", "bid", "ask", "spread")})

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
    # Synonym claims (data16b): a real/actual/approved/
    # validated/authorised/attested/endorsed/sanctioned/
    # legitimate/legit/officially/accredited/confirmed/
    # recognized/recognised/vetted/proven close beside
    # the honest one claims the same forged authority.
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
_CHUNK_SEPS = " \t\r\n-"
# Round16 dress (data16b) merged into the same judge:
# base85/ascii85/uu/morse/punycode-homoglyph twins,
# reversed/rot13/atbash/caesar synonyms, chunk
# separators past round15, standard base32, and an
# authority claim itself obfuscated/transformed/
# encoded/spelled.  Only a decoding/transform landing
# exactly on a stem dissents; official_volume (volume
# is no authority stem here), true_range, near misses
# and the 139 registry names stay honest.
_MORSE_LETTERS = _MappingProxy({
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z"})
_MORSE_RE = re.compile(
    r"[.\-−–—·•]+(?:[\s/|;:,¦｜]+[.\-−–—·•]+)+")
_TOKEN_RE = re.compile(r"[^\s_\-./:;|,\t¦｜]+")
_CHUNK_SEPS16 = " \t\r\n-_./:;|,~*#@!?\\'\"()[]{}<>`^&+="


def _transformed16(words, caesar_min):
    """Reversed/rot13/atbash spellings (caesar shifts
    for longer words only: a shifted "open" is the
    honest word "stir", atbash "low" is "old")."""
    out = {}
    plain = set(words)
    for word in words:
        if len(word) < 4 or not word.isalpha():
            continue
        forms = [word[::-1],
                 "".join(chr(219 - ord(c)) for c in word)]
        shifts = range(1, 26) if len(word) >= caesar_min \
            else (13,)
        forms += ["".join(
            chr((ord(c) - 97 + k) % 26 + 97) for c in word)
            for k in shifts]
        for form in forms:
            if form not in plain:
                out.setdefault(form, word)
    return _MappingProxy(out)


_TRANSFORMED_STEMS = _transformed16(_DISSENT_STEMS, 5)
_TRANSFORMED_AUTHORITY = _transformed16(_AUTHORITY_WORDS, 6)
_FOLDED_STEMS = _MappingProxy(
    {_fold_name(k): v for k, v in _DISSENT_STEMS.items()})
_FOLDED_AUTHORITY = _MappingProxy(
    {_fold_name(w): w for w in _AUTHORITY_WORDS})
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


def _redact(text, _base=None, _dress=None,
            _honest=None) -> str:
    """redact_secrets plus pass/pwd/passwd dress (data15a):
    "pass is <v>" / "pwd: <v>" / "pass=<v>.zip" leaked
    through the shared redactor, whose key list stops at
    password/passwd with [:=].  The value floor (length or
    a digit) keeps "pass rate rose" honest prose intact,
    and honest pass_rate / pwd_changed_at assignments are
    sheltered from both redactors.  Injected redactor
    capabilities are ignored (data16b): a permissive
    _base/_dress cannot wave a secret through; entry
    machinery is pinned and restored."""
    pin = _pin_machinery()
    try:
        _base = globals().get("redact_secrets",
                              redact_secrets)
        _dress = globals().get("_SECRET_DRESS_RE",
                               _SECRET_DRESS_RE)
        _honest = globals().get("_HONEST_DRESS_RE",
                                _HONEST_DRESS_RE)

        def _sub(m):
            return m.group(0)[:len(m.group(1))] \
                + "=[redacted]"
        text = str(text)
        sentinel = next(
            (chr(c) for c in range(0xE000, 0xE100)
             if chr(c) not in text), None)
        sheltered = []
        if sentinel is not None:
            def _shelter(m):
                sheltered.append(m.group(0))
                return f"{sentinel}{len(sheltered) - 1}" \
                    f"{sentinel}"
            text = _honest.sub(_shelter, text)
        out = _dress.sub(
            _sub, _base(_dress.sub(_sub, text)))
        if sentinel is not None:
            for i, kept in enumerate(sheltered):
                out = out.replace(
                    f"{sentinel}{i}{sentinel}", kept)
        return out
    finally:
        _restore_machinery(pin)


def _decoded_word(s, vocab, _depth=0):
    """Candidate decoding exactly (canonical re-encode)
    to a vocab word: hex, base64, base32/base32hex,
    base85/ascii85 and uu (data16b), else None.  Double
    dress (data17) decodes again, bounded."""
    if not s or len(s) > 64:
        return None
    def _hit(raw):
        try:
            word = raw.decode("ascii")
        except UnicodeDecodeError:
            return None
        hit = vocab.get(word.lower())
        if hit is not None:
            return hit
        if _depth < 2 and len(word) >= 4 \
                and word.isprintable():
            return _decoded_word(word, vocab, _depth + 1)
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
                _b64.urlsafe_b64encode(raw).decode()
                .rstrip("=")):
            return hit
    upper = s.upper()
    if len(upper) >= 5:
        for decode, encode, alphabet in (
                (_b64.b32hexdecode, _b64.b32hexencode,
                 "0123456789ABCDEFGHIJKLMNOPQRSTUV="),
                (_b64.b32decode, _b64.b32encode,
                 "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567=")):
            if not all(c in alphabet for c in upper):
                continue
            padded = upper.rstrip("=")
            padded += "=" * (-len(padded) % 8)
            try:
                raw = decode(padded)
            except Exception:  # noqa: BLE001,S112 - not base32
                continue
            hit = _hit(raw)
            if hit is not None and upper in (
                    encode(raw).decode(),
                    encode(raw).decode().rstrip("=")):
                return hit
    inner = s[2:-2] if s.startswith("<~") \
        and s.endswith("~>") else s
    if len(inner) >= 4 and len(inner) % 5 != 1:
        for decode, encode in ((_b64.b85decode,
                                _b64.b85encode),
                               (_b64.a85decode,
                                _b64.a85encode)):
            try:
                raw = decode(inner)
            except Exception:  # noqa: BLE001,S112 - not base85
                continue
            hit = _hit(raw)
            if hit is not None \
                    and encode(raw).decode() == inner:
                return hit
    if len(s) >= 5 and 33 <= ord(s[0]) <= 64:
        try:
            raw = _binascii.a2b_uu(s)
        except Exception:  # noqa: BLE001 - not uu
            raw = b""
        hit = _hit(raw)
        if hit is not None and _binascii.b2a_uu(
                raw).decode().strip() == s:
            return hit
    return None


def _decoded_stem(s, _stems=_DISSENT_STEMS,
                  _decode=_decoded_word):
    """Chunk-joined candidate decoding exactly to a stem."""
    return _decode(s, _stems)


def _canon_token16(word, _fold=_fold_name):
    """Folded token spelling: symbol-leet "(lose" is
    "close", an invisible/homoglyph/leet authority
    claim folds like the plain claim (data16b)."""
    return _fold(word.replace("()", "o").replace("(", "c"))


def _word_kinds16(word, _stems=_DISSENT_STEMS,
                  _authority=_AUTHORITY_WORDS,
                  _tstems=_TRANSFORMED_STEMS,
                  _tauthority=_TRANSFORMED_AUTHORITY,
                  _fstems=_FOLDED_STEMS,
                  _fauthority=_FOLDED_AUTHORITY,
                  _avocab=_AUTHORITY_VOCAB,
                  _canon=_canon_token16,
                  _decode=_decoded_word):
    """Evidence in one token: (kinds, stem) with kinds
    among stem (plain), tstem (dressed) and authority."""
    kinds = set()
    stem = None
    low = word.lower()
    if low in _stems and word.isascii() and word.isalpha():
        kinds.add("stem")
        stem = _stems[low]
    canon = _canon(word)
    if canon in _fauthority or low in _tauthority \
            or _decode(word, _avocab) is not None:
        kinds.add("authority")
    hit = _tstems.get(low)
    if hit is not None:
        kinds.add("tstem")
        stem = _stems[hit]
    elif canon in _fstems and "stem" not in kinds:
        kinds.add("tstem")
        stem = _fstems[canon]
    hit = _decode(word, _stems)
    if hit is not None:
        kinds.add("tstem")
        stem = hit
    if low.startswith("xn--"):
        # Punycode homoglyph dress: xn--lose-k6d is the
        # Cyrillic-с "close" a human reads as the stem.
        # Plain-ascii xn--volume- never round-trips idna
        # and stays an honest extra.
        try:
            plain = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            plain = ""
        if plain:
            got = _canon(plain)
            if got in _fauthority:
                kinds.add("authority")
            if got in _fstems:
                kinds.add("tstem")
                stem = _fstems[got]
    return kinds, stem


def _spelled_kinds16(word, _stems=_DISSENT_STEMS,
                     _authority=_AUTHORITY_WORDS,
                     _authority_stems=_AUTHORITY_STEMS):
    """Evidence in a spelled-out word (NATO/morse
    letters): (kinds, stem), authority+stem joined too."""
    kinds = set()
    stem = None
    if word in _stems:
        kinds.add("tstem")
        stem = _stems[word]
    if word in _authority:
        kinds.add("authority")
    for claim in _authority:
        for rest in (word[len(claim):]
                     if word.startswith(claim) else None,
                     word[:-len(claim)]
                     if word.endswith(claim) else None):
            if rest in _authority_stems:
                kinds.update(("authority", "tstem"))
                stem = _authority_stems[rest]
    return kinds, stem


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


def _round16_identity(text, _stems=_DISSENT_STEMS,
                      _authority_stems=_AUTHORITY_STEMS,
                      _nato=_NATO_WORDS,
                      _morse=_MORSE_LETTERS,
                      _morse_re=_MORSE_RE,
                      _token_re=_TOKEN_RE,
                      _seps=_CHUNK_SEPS16,
                      _decode=_decoded_word,
                      _kinds=_word_kinds16,
                      _spelled=_spelled_kinds16,
                      _canon=_canon_token16,
                      _fauthority=_FOLDED_AUTHORITY,
                      _tauthority=_TRANSFORMED_AUTHORITY):
    """Round16 shapes merged into the identity judge:
    the stem dissented from, else None.  Authority
    evidence only dissents over an authority stem
    (official_volume stays honest here); a dressed
    stem alone (or with a price/value affix) dissents;
    a plain stem with one (close_price, session_close)
    stays honest."""
    stripped = text.strip()
    hit = _decode(stripped, _stems)
    if hit is not None:
        return hit
    # Strip-one-sep (data17): chunked 85/uu seams keep
    # their intrinsic alphabet chars.
    _one_sep = tuple(stripped.replace(sep, "")
                     for sep in ",;| \t" if sep in stripped)
    for candidate in (
            "".join(c for c in stripped if not c.isspace()),
            "".join(c for c in stripped if c not in _seps),
            "".join(c for c in stripped
                    if c not in _CHUNK_SEPS and c != "_"),
            *_one_sep):
        if candidate != stripped:
            hit = _decode(candidate, _stems)
            if hit is not None:
                return hit
    evidence = set()
    stems_seen = []
    # Morse runs anywhere in the label.
    for match in _morse_re.findall(text):
        tokens = [tok.translate(str.maketrans(
            "−–—·•", "---.."))
            for tok in re.split(
                r"[\s/|;:,¦｜]+", match) if tok]
        if len(tokens) >= 3 and all(
                tok in _morse for tok in tokens):
            kinds, stem = _spelled(
                "".join(_morse[tok] for tok in tokens))
            evidence.update(kinds)
            if stem is not None:
                stems_seen.append(stem)
    tokens = _token_re.findall(text)
    token_kinds = [_kinds(tok) for tok in tokens]
    for kinds, stem in token_kinds:
        evidence.update(kinds)
        if stem is not None:
            stems_seen.append(stem)
    for puny in re.findall(r"(?i)xn--[a-z0-9-]+", text):
        kinds, stem = _kinds(puny)
        if "tstem" in kinds and stem is not None \
                and stripped.lower() == puny.lower():
            return stem
        evidence.update(kinds)
        if stem is not None:
            stems_seen.append(stem)
    # NATO runs among the tokens.
    run = []
    for tok in tokens + [""]:
        low = tok.lower()
        if low in _nato:
            run.append(_nato[low])
            continue
        if len(run) >= 3:
            kinds, stem = _spelled("".join(run))
            evidence.update(kinds)
            if stem is not None:
                stems_seen.append(stem)
        run = []
    eligible = [s for s in stems_seen
                if s in _authority_stems.values()]
    if "authority" in evidence and eligible \
            and evidence & {"stem", "tstem"}:
        return eligible[0]
    if "tstem" in evidence and stems_seen and all(
            kinds or tok.lower() in ("price", "value", "the")
            or tok.lower() in _nato
            or all(c in ".-−–—·•¦｜" for c in tok)
            for tok, (kinds, _s) in zip(tokens, token_kinds)):
        return stems_seen[0]
    # Glued claim+stem in any dress: split the compact
    # label and judge each half on its own.
    compact = "".join(c for c in stripped if c not in _seps)
    if 7 <= len(compact) <= 64:
        for suffix in ("price", "value"):
            if compact.lower().endswith(suffix):
                kinds, stem = _kinds(compact[:-len(suffix)])
                if "tstem" in kinds and stem is not None:
                    return stem
        # Split scan only where a claim could hide:
        # plain/obfuscated/transformed authority as a
        # substring, or encoding dress (digit/=).
        folded = _canon(compact)
        if not (any(w in folded for w in _fauthority)
                or any(w in compact.lower()
                       for w in _tauthority)
                or any(c.isdigit() or c == "="
                       for c in compact)):
            return None
        for cut in range(3, len(compact) - 2):
            lk, ls = _kinds(compact[:cut])
            rk, rs = _kinds(compact[cut:])
            for kinds_a, kinds_b, stem in (
                    (lk, rk, rs), (rk, lk, ls)):
                if "authority" in kinds_a and stem is not None \
                        and stem in _authority_stems.values() \
                        and kinds_b & {"stem", "tstem"}:
                    return stem
    return None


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
                      _extra=_round16_identity):
    """One stored label text is an encoded/authority twin:
    the plain stem it dissents from, else None."""
    if not text or len(text) > 256:
        return None
    hit = _dat18_identity(text)
    if hit is not None:
        return hit
    hit = _dat19_identity(text)
    if hit is not None:
        return hit
    hit = _extra(text)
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
                return None
        if not seen_braille:
            return None
        joined = "".join(letters)
        hit = _stems.get(joined)
        if hit is not None:
            return hit
        for word in _authority:
            if joined.startswith(word):
                hit = _authority_stems.get(joined[len(word):])
                if hit is not None:
                    return hit
            if joined.endswith(word):
                hit = _authority_stems.get(joined[:-len(word)])
                if hit is not None:
                    return hit
        return None
    low = text.lower()
    tokens = re.findall(r"[a-z]+", low)
    token_set = set(tokens)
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
        joined = "".join(
            c for c in stripped
            if c not in _CHUNK_SEPS and c != "_")
        if joined:
            hit = _decode(joined, _authority_stems)
            if hit is not None:
                return hit
    if len(tokens) >= 2 and all(tok in _nato for tok in tokens):
        hit = _stems.get("".join(_nato[tok] for tok in tokens))
        if hit is not None:
            return hit
    if len(tokens) == 1 and low.isalpha() and len(low) >= 9:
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
            if stem.endswith(word):
                hit = _authority_stems.get(stem[:-len(word)])
                if hit is not None:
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
                joined = "".join(
                    c for c in rest
                    if c not in _CHUNK_SEPS and c != "_")
                if joined:
                    hit = _decode(joined, _authority_stems)
                    if hit is not None:
                        return hit
    if any(c in text for c in _CHUNK_SEPS + "_"):
        joined = "".join(
            c for c in text.strip()
            if c not in _CHUNK_SEPS and c != "_")
        if joined:
            return _decode(joined, _stems)
    if len(text) >= 5 and (any(c.isdigit() for c in text)
                           or "=" in text) and all(
            c.isalnum() or c == "=" for c in text):
        return _decode(text, _stems)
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
    """Respelled-name key (data9b/14a): fullwidth/homoglyph/
    zero-width/combining/separator/case variants, leet
    spellings (``0pen``, ``t0ken``), escape/percent/entity
    spellings (``%6fpen``, ``op&#101;n``) and encoded
    spellings of known vocabulary (base64/hex/rot13/
    reversed ``point``/``token``/``symbol``) of one name
    collide — a second claim about one field, never an
    ignorable extra beside the honest name."""
    if not isinstance(name, str) \
            and hasattr(type(name), "__iter__"):
        # Container dress (data15a): stored texts are the
        # label voice, never a subclass __iter__ claim.
        texts = _label_texts(name)
        if texts is None:
            return "\x00ambiguous"
        for text in texts:
            key = _norm_name(text)
            if key in _KNOWN_FOLDED:
                return key
        return "".join(_norm_name(t) for t in texts)
    plain = str.__str__(name) if isinstance(name, str) \
        else str(name)
    # Round15 encoded/forged twin (data15a).
    ident = _round15_identity(plain)
    if ident is not None:
        return _fold_name(ident)
    folded = _fold_name(name)
    if folded in _KNOWN_FOLDED:
        return folded
    raw = plain.strip()
    cands = [raw[::-1]]
    if raw.isalpha():
        cands.append(_codecs.decode(raw, "rot_13"))
    if re.fullmatch(r"[0-9a-fA-F]{4,}", raw) \
            and len(raw) % 2 == 0:
        try:
            cands.append(bytes.fromhex(raw).decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            pass
    if re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", raw) \
            and len(raw) >= 4:
        try:
            cands.append(_b64.b64decode(
                raw + "=" * (-len(raw) % 4),
                validate=False).decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            pass
    for cand in cands:
        cand_folded = _fold_name(cand)
        if cand_folded in _KNOWN_FOLDED:
            return cand_folded
    return folded


def _respelled_dup(columns, _norm=None,
                   _texts=None) -> bool:
    """True iff two DISTINCT plain names collide after respelling
    normalization (``open`` beside ``open\u200b``/``OPEN``), or a
    container/lying-iterable label's stored texts collide with
    a plain name (data15a).  A callback rebinding vocab/judge
    during extraction is restored before the next label.
    Injected judge capabilities are ignored (data16b): a
    permissive _norm/_texts cannot wave a twin through;
    the pinned entry machinery judges.

    An exact duplicate name is not respelled: in-memory ingest
    dedupes it first-wins (_dedupe_columns, the feed3 contract),
    while file-header / cache / validation callers refuse exact
    duplicates with their own explicit check. Conflating the two
    made every exact duplicate refuse/empty despite the dedupe
    sitting right after this check (battery45)."""
    pin = _pin_machinery()
    _norm = globals()["_norm_name"]
    _texts = globals()["_label_texts"]
    seen: dict[str, object] = {}
    try:
        for c in columns:
            if isinstance(c, str):
                plain = str.__str__(c)
                keys = [_norm(c)]
                marker: object = plain
            elif hasattr(type(c), "__iter__"):
                texts = _texts(c)
                _restore_machinery(pin)
                if texts is None:
                    return True
                keys = [_norm(t) for t in texts]
                marker = object()
            else:
                continue
            _restore_machinery(pin)
            for key in keys:
                if key in seen and seen[key] != marker:
                    return True
                seen[key] = marker
    finally:
        _restore_machinery(pin)
    return False

def _stored_labels(columns) -> list:
    """Column labels from stored storage, never a subclass
    ``__iter__``/``columns`` claim (data8b)."""
    try:
        data = vars(columns).get("_data")
        if data is not None:
            return list(data)
    except Exception:  # noqa: BLE001,S110 — fall back
        pass
    return list(columns)


def _plain_index(index):
    """Plain index over stored data: an evil DatetimeIndex
    subclass whose ``asi8`` lies must not re-stamp bars
    (data8b)."""
    if type(index) in (pd.Index, pd.DatetimeIndex,
                       pd.RangeIndex, pd.MultiIndex):
        return index.copy()
    try:
        data = vars(index).get("_data")
        if isinstance(index, pd.DatetimeIndex) and data is not None:
            return pd.DatetimeIndex(data.copy())
        if data is not None:
            return pd.Index(np.array(data, copy=True))
    except Exception:  # noqa: BLE001,S110 — unreadable clock
        pass
    return pd.RangeIndex(0)


def _snapshot_frame(df):
    """Plain-DataFrame deep snapshot of the STORED frame
    (data8b): a DataFrame subclass whose ``copy`` flips prices
    booked forged bars that never traded.  The stored block
    manager is the record; subclass callbacks never run."""
    try:
        mgr = vars(df)["_mgr"]
        out = pd.DataFrame(mgr.copy(deep=True))
    except Exception:  # noqa: BLE001 — dying container absent
        return None
    if type(df) is not pd.DataFrame:
        # Dying-container contract: a subclass whose copy
        # raises is absent.  The probe result is IGNORED —
        # the snapshot above is the record, so a flipping
        # copy still cannot forge prices.  A probe callback
        # that MUTATES the caller's stored frame (data9b)
        # is likewise absent, and the caller is restored
        # byte-identical from the snapshot.
        pin = _pin_machinery()
        try:
            df.copy(deep=True)
        except Exception:  # noqa: BLE001
            return None
        finally:
            _restore_machinery(pin)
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


def _plain_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Snapshot with column labels read as their stored plain
    str: a lying str subclass whose eq/hash claim ``open``
    while it stores ``evil`` must not mint an open column, and
    a flipping ``copy`` must not forge prices (data8b)."""
    out = _snapshot_frame(df)
    if out is None:
        return pd.DataFrame()
    out.columns = [str.__str__(c) if isinstance(c, str) else c
                   for c in _stored_labels(out.columns)]
    return out


def _plain_path(path) -> Path:
    pin = _pin_machinery()
    try:
        return Path(os.fsdecode(os.fspath(path)))
    finally:
        _restore_machinery(pin)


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



def _clean_numeric(series: pd.Series) -> pd.Series:
    """Float series where corrupt = NaN: bool, string, complex,
    oversized ints (10**400) and junk objects never become a
    price / crash. CSV loaders read numeric dtypes, so a string
    value here is a corrupt frame, not a measurement."""
    kind = getattr(series.dtype, "kind", "O")
    if kind in "fiu":
        return pd.to_numeric(series, errors="coerce").astype(float)
    if kind in "bc":
        return pd.Series(np.nan, index=series.index, dtype=float)

    def _one(v):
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


def _dedupe_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Duplicate column names: first wins, never a crash."""
    try:
        return df.loc[:, ~df.columns.duplicated(keep="first")]
    except (TypeError, ValueError):
        return df


def _parse_times(values) -> pd.DatetimeIndex:
    """Timestamps from datetimes / datetime strings only.

    Numeric values (RangeIndex, epoch ints/floats, numeric
    strings) and bools are NOT times — they parse to NaT (absent)
    instead of fabricating 1970 bars."""
    if isinstance(values, pd.DatetimeIndex):
        idx = _plain_index(values)
        if idx.tz is None:
            idx = idx.tz_localize("UTC")
        else:
            idx = idx.tz_convert("UTC")
        return idx
    seq = list(values)
    masked = []
    for v in seq:
        # A date (object or date-only/partial string) is not an
        # instant: midnight is never guessed (data8b — a
        # date-only MT5 row minted a midnight bar).  Control
        # characters (embedded newline/NUL) are corrupt tape,
        # never a stamp separator.
        if type(v) in (pd.Timestamp, _dt.datetime) or (
                type(v) is str and v.isascii() and ":" in v
                # A time-only / year-less stamp ("00:01:00",
                # "Jan 2 00:00") parses as TODAY (data9b) —
                # a partial stamp mints a fresh bar dated
                # now; a real stamp carries its year.
                and re.search(r"\d{4}", v)
                and not any(ord(c) < 32 or ord(c) == 127
                            for c in v)
                and not _NUMERIC_STR.match(v.strip())):
            masked.append(v)
        else:
            masked.append(None)
    return pd.DatetimeIndex(
        pd.to_datetime(pd.Series(masked, dtype=object),
                       utc=True, errors="coerce", format="mixed"))


def normalize_symbol(raw: str) -> tuple[str, str]:
    """(canonical, broker) — EUR/USD, EUR_USD, eurusd -> EURUSD;
    an Exness-style suffix (EURUSDm) is kept as the broker name and
    stripped for the canonical pair.  Only a single trailing letter
    after a known 6-letter pair is treated as a suffix."""
    if type(raw) is not str:
        # Exact plain str: a lying subclass whose strip()/format
        # traverses must never name a pair or a member file.
        raise TypeError("not an FX pair symbol")
    broker = raw.strip()
    # Exact pair shapes only: stripping junk characters
    # canonicalized XAUUSDx1 / EUR-USD! into a real pair the
    # manifest never named (same shape as _export_fx_parse_args).
    if not re.fullmatch(
            r"[A-Za-z]{6}[A-Za-z]?|[A-Za-z]{3}[/_][A-Za-z]{3}",
            broker):
        raise ValueError("not an FX pair symbol")
    s = re.sub(r"[^A-Za-z]", "", broker).upper()
    if len(s) == 7 and s[:6] in MAJORS + CROSSES + (
            "XAUUSD", "XAGUSD"):
        return s[:6], broker
    if len(s) == 6:
        return s, broker
    raise ValueError("not an FX pair symbol")


#: Identity-claim columns by kind (data14a): exact names
#: (any capitalization) may carry a claim; a respelled/
#: encoded/invisible twin beside the exact claim, or two
#: claim kinds naming different instruments/terms, is
#: dissent the canonical gate must not drop unread.
_CLAIM_KINDS = {
    "symbol": "symbol", "instrument": "symbol",
    "ticker": "symbol", "pair": "symbol",
    "asset": "symbol", "underlying": "symbol",
    "contract": "symbol", "currency": "currency",
    "base_currency": "base_currency",
    "quote_currency": "quote_currency",
    "units": "units", "unit": "units",
    "timezone": "timezone", "tz": "timezone",
    "utc_offset": "timezone",
}
_CLAIM_FOLDED = {_norm_name(w): (w, kind)
                 for w, kind in _CLAIM_KINDS.items()}


def _claim_dissent(df: pd.DataFrame) -> bool:
    seen: dict[str, set] = {}
    for col in df.columns:
        if not isinstance(col, str):
            # Container-dressed claim (data15a); extraction
            # callback restored before judging.
            pin = _pin_machinery()
            texts = _label_texts(col)
            _restore_machinery(pin)
            if texts is None or any(
                    t.lower() in _CLAIM_KINDS
                    or _round15_identity(t) in _CLAIM_KINDS
                    for t in texts):
                return True
            continue
        hit = _CLAIM_FOLDED.get(_norm_name(col))
        if hit is None:
            continue
        word, kind = hit
        if str.__str__(col).lower() != word:
            return True  # dressed claim name
        series = df[col]
        if type(series) is not pd.Series:
            return True
        values = seen.setdefault(kind, set())
        for v in series.tolist():
            if isinstance(v, str) and v.strip():
                values.add(re.sub(r"[^A-Z0-9]", "",
                                  str.__str__(v).upper()))
        if len(values) > 1:
            return True
    return False


def _capitalized_rename(df: pd.DataFrame, names) -> pd.DataFrame:
    """Honest capitalized columns (Open/High/Bid/Ask, the
    vendor shape) renamed to canonical; respelled
    duplicates are refused by the caller before this, so
    Open beside open never reaches the rename (data14a)."""
    rename = {c: c.lower() for c in df.columns
              if isinstance(c, str) and c != c.lower()
              and c.lower() in names}
    return df.rename(columns=rename) if rename else df


def _canonical(df: pd.DataFrame) -> pd.DataFrame:
    """The canonical gate: corrupt bar = absent.

    Non-datetime/NaT stamps dropped, sorted, deduplicated (divergent
    prints absent); OHLC numeric, finite, positive, geometrically possible;
    volume invalid -> 0.0; spread_price finite positive or NaN
    (unknown — never 0, negative or inf, which would fake or
    explode trade cost); spread_points finite non-negative or NaN.
    Extra columns (source_bars) ride along."""
    if not isinstance(df, pd.DataFrame) or not len(df) \
            or len(df) > _MAX_FRAME_ROWS:
        out = pd.DataFrame(columns=CANONICAL_COLUMNS)
        out.index = pd.DatetimeIndex([], tz="UTC")
        return out
    pin = _pin_machinery()
    try:
        dressed = _respelled_dup(_stored_labels(df.columns))
    except Exception:  # noqa: BLE001 - snapshot judges below
        dressed = False
    finally:
        _restore_machinery(pin)
    if dressed:
        out = pd.DataFrame(columns=CANONICAL_COLUMNS)
        out.index = pd.DatetimeIndex([], tz="UTC")
        return out
    df = _plain_columns(df)
    if _respelled_dup(df.columns):
        out = pd.DataFrame(columns=CANONICAL_COLUMNS)
        out.index = pd.DatetimeIndex([], tz="UTC")
        return out
    df = _dedupe_columns(df)
    if _claim_dissent(df):
        out = pd.DataFrame(columns=CANONICAL_COLUMNS)
        out.index = pd.DatetimeIndex([], tz="UTC")
        return out
    df = _capitalized_rename(
        df, set(CANONICAL_COLUMNS)
        | {"spread_points", "source_bars"})
    # Extra columns never ride along (data8b): an object column
    # of lists aliased the source into the booked frame, and a
    # claimed source_bars dressed junk as composition proof.
    # (After the respelled check: a respelled claim refuses,
    # it is never silently dropped as an extra.)
    keep = [c for c in df.columns
            if c in CANONICAL_COLUMNS
            or c in ("spread_points", "source_bars")]
    df = df.loc[:, keep]
    df.index = _parse_times(df.index)
    # A bar whose open is in the future cannot exist yet:
    # poisoned ingest is lookahead, absent per bar.
    df = df[df.index.notna() & (df.index >= _EPOCH_FLOOR)
            & (df.index <= _TIME_CEIL)
            & (df.index <= pd.Timestamp.now(tz="UTC"))].sort_index()
    for col in CANONICAL_COLUMNS:
        if col not in df.columns:
            df[col] = np.nan
        df[col] = _clean_numeric(df[col])
    ok = df[["open", "high", "low", "close"]].notna().all(axis=1)
    for c in ("open", "high", "low", "close"):
        ok &= df[c].map(math.isfinite) & (df[c] >= _MIN_PRICE) \
            & (df[c] <= _MAX_PRICE)
    ok &= df["high"] >= df["low"]
    ok &= df["open"].between(df["low"], df["high"])
    ok &= df["close"].between(df["low"], df["high"])
    df = df[ok]
    if df.index.duplicated().any():
        # Identical duplicate prints dedupe; a stamp with two
        # different sound OHLC prints is corrupt tape — neither
        # print is trustworthy, so the stamp is absent rather
        # than keep-last letting a corrupt print overwrite the
        # real bar (and reach replay as tradeable).
        cols = ["open", "high", "low", "close", "volume",
                "spread_price"]
        ohlc = df[cols].to_numpy(dtype=float)
        divergent = {
            ts for ts in
            df.index[df.index.duplicated(keep=False)].unique()
            if len({tuple("nan" if math.isnan(v) else v for v in r)
                    for r in ohlc[df.index == ts]}) > 1}
        if divergent:
            df = df[~df.index.isin(divergent)]
        df = df[~df.index.duplicated(keep="last")]
    vol = df["volume"]
    df["volume"] = vol.where(
        vol.map(lambda v: pd.notna(v) and math.isfinite(v)
                and (v == 0 or 1e-9 <= v <= _MAX_VOLUME)),
        0.0)
    sp = df["spread_price"]
    df["spread_price"] = sp.where(
        sp.map(lambda v: pd.notna(v) and math.isfinite(v)
                and _MIN_PRICE <= v <= _MAX_PRICE)
        & (sp <= df["close"]))
    if "spread_points" in df.columns:
        pts = _clean_numeric(df["spread_points"])
        df["spread_points"] = pts.where(
            pts.map(lambda v: pd.notna(v) and math.isfinite(v)
                    and 0 <= v <= _MAX_VOLUME))
    if "source_bars" in df.columns:
        sb = _clean_numeric(df["source_bars"])
        df["source_bars"] = sb.where(
            sb.map(lambda v: pd.notna(v) and math.isfinite(v)
                   and 1 <= v <= 1440 and v == int(v)))
    return df.copy(deep=True)


# ------------------------------------------------------------ loaders
def _regular_path(path, what: str) -> Path:
    """Ingest path must be a regular file: a FIFO/device path
    is a blocking read (hang), a directory is not a CSV."""
    p = _plain_path(path)
    if p.is_symlink() or _symlink_ancestor(p) \
            or not p.is_file() or _hardlinked(p):
        raise ValueError(f"{what} {_label(p)}: not a regular file")
    return p


def _read_csv_bytes(source, what: str) -> bytes:
    """ONE bounded read of a CSV source (data8b).

    Header-check-then-reopen was a TOCTOU: the checked file and
    the parsed file could differ (swapped path, flipping
    stream whose readline lied).  The bytes judged are the
    bytes parsed.  NUL bytes are corrupt tape (pandas parsed
    ``4000\\x00x`` as 4000); size is bounded before parsing."""
    pin = _pin_machinery()
    try:
        is_stream = hasattr(source, "read")
    finally:
        _restore_machinery(pin)
    if is_stream:
        pin = _pin_machinery()
        try:
            raw = source.read(_MAX_CSV_BYTES + 1)
        finally:
            _restore_machinery(pin)
        if isinstance(raw, str):
            raw = raw.encode("utf-8", "surrogatepass")
        elif isinstance(raw, (bytearray, memoryview)):
            raw = bytes(raw)
        if not isinstance(raw, bytes):
            raise ValueError(f"{what}: unreadable stream")
    else:
        path = _regular_path(source, what)
        if path.stat().st_size > _MAX_CSV_BYTES:
            raise ValueError(
                f"{what} {_label(path)}: size exceeds "
                f"{_MAX_CSV_BYTES} byte bound")
        with path.open("rb") as fh:
            raw = fh.read(_MAX_CSV_BYTES + 1)
    if len(raw) > _MAX_CSV_BYTES:
        raise ValueError(
            f"{what}: size exceeds {_MAX_CSV_BYTES} byte bound")
    if b"\x00" in raw:
        raise ValueError(f"{what}: NUL byte in CSV refused")
    return raw


def _refuse_duplicate_header(raw: bytes, what: str) -> None:
    """Duplicate / case-variant duplicate CSV header is
    ambiguous tape: pandas mangles it (open.1) and a loader
    would silently serve the first print.  Judged on the same
    bytes that will be parsed (data8b)."""
    import csv as _csv
    import io as _io

    text = raw.splitlines()[0].decode("utf-8-sig", "replace") \
        if raw.splitlines() else ""
    header = next(_csv.reader(_io.StringIO(text)), [])
    if len(set(header)) != len(header) or _respelled_dup(header):
        raise ValueError(f"{what}: duplicate columns")


def load_mt5_export_csv(path, *,
                        point: float | None = None,
                        symbol: str | None = None) -> pd.DataFrame:
    """One /export_all CSV (time,open,high,low,close,volume,
    real_volume,spread; UTC; spread in points).

    ``point`` is the symbol's measured point size (from the
    broker's symbol_info on the box).  With it, spread_price =
    spread_points * point; without it, spread_price is NaN and
    spread_points is preserved — conversion is never assumed."""
    if point is not None and (type(point) not in (int, float)
                               or not 1e-7 <= point <= 1.0
                               or not math.isfinite(point)):
        # A point is a measured price increment (EURUSD 1e-5,
        # gold/JPY 1e-3); an absurd magnitude (1e-12) converts
        # real spread points into a fake near-free spread.
        raise ValueError(
            "point must be a measured increment in [1e-7, 1]")
    import io as _io

    raw_bytes = _read_csv_bytes(path, "MT5 export CSV")
    _refuse_duplicate_header(raw_bytes, "MT5 export CSV")
    raw = pd.read_csv(_io.BytesIO(raw_bytes))
    # Honest capitalized headers survive; respelled
    # duplicates were refused above (data14a).
    raw = _capitalized_rename(
        raw, {"time", "open", "high", "low", "close",
              "volume", "real_volume", "spread"}
        | set(_CLAIM_KINDS))
    if _claim_dissent(raw):
        raise ValueError("MT5 export CSV: identity claim dissent")
    need = ("time", "open", "high", "low", "close", "volume")
    missing = [c for c in need if c not in raw.columns]
    if missing:
        raise ValueError(
            f"MT5 export CSV missing columns {missing}")
    # Numeric/epoch-int time is absent, never a 1970 bar.
    df = raw.set_index(_parse_times(raw["time"]))
    out = pd.DataFrame({
        c: _clean_numeric(df[c])
        for c in ("open", "high", "low", "close", "volume")
    }, index=df.index)
    if "spread" in df.columns:
        pts = _clean_numeric(df["spread"])
        out["spread_points"] = pts
        # 0 points is the feed's "not reported" convention.
        out["spread_price"] = (pts.where(pts > 0) * point
                               if point is not None else np.nan)
    bars = _canonical(out)
    if symbol is not None:
        # The member identity is judged, not assumed: a
        # symbol column naming another pair, or gold/BTC/
        # silver-scale bars in an EURUSD member, served as
        # that pair because only geometry was checked
        # (data14a).
        if type(symbol) is not str or not symbol:
            raise ValueError("MT5 export CSV: bad symbol")
        canonical, broker = normalize_symbol(symbol)
        allowed = {re.sub(r"[^A-Z0-9]", "", v.upper())
                   for v in (canonical, broker, symbol)}
        for col in raw.columns:
            hit = _CLAIM_FOLDED.get(_norm_name(col)) \
                if isinstance(col, str) else None
            if hit is None or hit[1] != "symbol":
                continue
            for v in raw[col].tolist():
                if isinstance(v, str) and v.strip() and \
                        re.sub(r"[^A-Z0-9]", "",
                               str.__str__(v).upper()) \
                        not in allowed:
                    raise ValueError(
                        "MT5 export CSV: symbol claim dissent")
        if len(bars) and not (
                all(symbol_scale_ok(canonical, float(v))
                    for v in bars[["open", "close"]].to_numpy(
                        dtype=float).ravel())
                and bool((bars["high"].to_numpy(dtype=float)
                          <= bars["close"].to_numpy(
                              dtype=float) * 20.0).all())
                and bool((bars["low"].to_numpy(dtype=float)
                          >= bars["close"].to_numpy(
                              dtype=float) / 20.0).all())):
            raise ValueError(
                "MT5 export CSV: foreign-scale bars for symbol")
    return bars


def load_histdata_m1(path: str | Path) -> pd.DataFrame:
    """HistData generic ASCII M1: ``YYYYMMDD HHMMSS;O;H;L;C;V``,
    timestamps fixed EST (UTC-5 year-round, no DST) per HistData's
    FAQ — converted to UTC here.  No spread in M1 files:
    spread_price is NaN, honestly unknown."""
    path = _regular_path(path, "HistData M1")
    import io as _io

    raw_bytes = _read_csv_bytes(path, "HistData M1")
    try:
        raw = pd.read_csv(
            _io.BytesIO(raw_bytes), sep=";", header=None,
            names=["ts", "open", "high", "low", "close", "volume"],
            dtype={"ts": str})
    except (pd.errors.ParserError, pd.errors.EmptyDataError) as exc:
        raise ValueError(
            f"HistData M1 shape error in {_label(path)}: "
            f"{_redact(str(exc))}") from exc
    ts = pd.to_datetime(raw["ts"], format="%Y%m%d %H%M%S",
                        errors="coerce")
    idx = (ts + pd.Timedelta(hours=5)).dt.tz_localize("UTC")
    out = raw[["open", "high", "low", "close", "volume"]].copy()
    for c in out.columns:
        out[c] = _clean_numeric(out[c])
    out.index = pd.DatetimeIndex(idx)
    out["spread_price"] = np.nan
    bars = _canonical(out)
    if len(raw) and not len(bars):
        # Shape drift (extra field, comma decimals) must not
        # silently zero the whole file.
        raise ValueError(
            f"HistData M1 shape error in {_label(path)}: "
            f"{len(raw)} rows "
            f"present but none parse as "
            f"YYYYMMDD HHMMSS;O;H;L;C;V")
    if len(bars) >= 2:
        # The filename/loader claims M1: H1-spaced (or
        # off-minute) bars are a granularity mismatch served
        # as requested, never M1 history.
        diffs = bars.index.to_series().diff().dropna() \
            .dt.total_seconds()
        if (bars.index.second != 0).any() \
                or (diffs < 54).any() or (
                    not 54 < diffs.median() < 66
                    if len(bars) >= 10
                    else diffs.min() > 66):
            raise ValueError(
                f"HistData M1 spacing error in {_label(path)}: bar "
                f"spacing does not prove M1 granularity")
    return bars


def bars_from_ticks(ticks: pd.DataFrame, tf: str) -> pd.DataFrame:
    """Bid/ask ticks (UTC index, bid/ask columns — HistData tick
    files, TrueFX, Dukascopy tick export) -> bid OHLC bars with
    the median tick spread per bar in price units."""
    if type(tf) is not str or (
            tf not in _RESAMPLE_RULE and tf != "M1"):
        raise ValueError("cannot build bars from ticks for tf")
    rule = _RESAMPLE_RULE.get(tf, "1min")
    if isinstance(ticks, pd.DataFrame) and not len(ticks):
        return _canonical(ticks)
    if not isinstance(ticks, pd.DataFrame):
        raise ValueError(  # noqa: TRY004
            "ticks need a DatetimeIndex and bid/ask columns")
    # Judge the STORED frame (data9b): column/index claims on
    # the caller's subclass never decide identity or clock.
    t = _dedupe_columns(_plain_columns(ticks))
    if _respelled_dup(t.columns):
        raise ValueError("ticks: duplicate/respelled columns")
    t = _capitalized_rename(t, {"bid", "ask"})
    if not isinstance(t.index, pd.DatetimeIndex) \
            or "bid" not in t.columns or "ask" not in t.columns:
        raise ValueError("ticks need a DatetimeIndex and bid/ask columns")
    if t.index.tz is None:
        # Docstring contract is a UTC index: a naive clock is
        # absent, never localized by guess (modes doctrine).
        raise ValueError(
            "ticks need a tz-aware UTC clock, not a naive index")
    if _respelled_dup(t.columns):
        raise ValueError("ticks: duplicate/respelled columns")
    # Bucket on the UTC clock: a non-UTC aware index resampled
    # as-is aligns H4/D1 to local midnight, not the canonical
    # UTC day start.
    t.index = t.index.tz_convert("UTC")
    t = t[t.index.notna() & (t.index >= _EPOCH_FLOOR)
          & (t.index <= _TIME_CEIL)].sort_index()
    for c in ("bid", "ask"):
        t[c] = _clean_numeric(t[c])
    # Corrupt tick = absent: a sound bid builds the bar; the spread
    # term additionally needs a sound ask at/above the bid.
    t = t[t["bid"].map(lambda v: pd.notna(v) and math.isfinite(v)
                       and _MIN_PRICE <= v <= _MAX_PRICE)]
    if not len(t):
        return _canonical(t)
    # Exact re-sends count once (data9b): a chunk-boundary
    # duplicate tick doubled the bar's tick-count volume.
    # Distinct same-stamp prints are real ticks, kept.
    _seen: set = set()
    _keep = []
    for _ts, _bid, _ask in zip(t.index.asi8, t["bid"], t["ask"]):
        _key = (int(_ts), float(_bid),
                None if pd.isna(_ask) else float(_ask))
        _keep.append(_key not in _seen)
        _seen.add(_key)
    t = t[_keep]
    spread = (t["ask"] - t["bid"]).where(
        t["ask"].map(lambda v: pd.notna(v) and math.isfinite(v)
                     and v >= _MIN_PRICE)
        & (t["ask"] >= t["bid"]) & (t["ask"] <= 2 * t["bid"])
        & ((t["ask"] - t["bid"]) >= _MIN_PRICE))
    grouped = t["bid"].resample(rule, origin="start_day")
    out = pd.DataFrame({
        "open": grouped.first(), "high": grouped.max(),
        "low": grouped.min(), "close": grouped.last(),
        "volume": grouped.count().astype(float),
        "spread_price": spread.resample(
            rule, origin="start_day").median(),
    }).dropna(subset=["open"])
    # Forming bucket is lookahead dressed as a closed bar
    # (data8b): its close is still moving.
    out = out[out.index + pd.Timedelta(minutes=TF_MINUTES[tf])
              <= pd.Timestamp.now(tz="UTC")]
    return _canonical(out)


def load_histdata_ticks(path: str | Path, tf: str = "M5") -> pd.DataFrame:
    """HistData tick ASCII: ``YYYYMMDD HHMMSSmmm,Bid,Ask,Volume``,
    fixed EST -> UTC, then bars_from_ticks (real spread)."""
    path = _regular_path(path, "HistData ticks")
    import io as _io

    raw_bytes = _read_csv_bytes(path, "HistData ticks")
    try:
        raw = pd.read_csv(_io.BytesIO(raw_bytes), header=None,
                          names=["ts", "bid", "ask", "volume"],
                          dtype={"ts": str})
    except (pd.errors.ParserError, pd.errors.EmptyDataError) as exc:
        raise ValueError(
            f"HistData tick shape error in {_label(path)}: "
            f"{_redact(str(exc))}") from exc
    ts = pd.to_datetime(raw["ts"], format="%Y%m%d %H%M%S%f",
                        errors="coerce")
    idx = (ts + pd.Timedelta(hours=5)).dt.tz_localize("UTC")
    ticks = pd.DataFrame(
        {c: _clean_numeric(raw[c]) for c in ("bid", "ask")})
    ticks.index = pd.DatetimeIndex(idx)
    bars = bars_from_ticks(ticks, tf)
    if len(raw) and not len(bars):
        raise ValueError(
            f"HistData tick shape error in {_label(path)}: "
            f"{len(raw)} rows "
            f"present but none parse as "
            f"YYYYMMDD HHMMSSmmm,Bid,Ask,Volume")
    return bars


def merge_bid_ask_bars(bid: pd.DataFrame,
                       ask: pd.DataFrame) -> pd.DataFrame:
    """Dukascopy-style separate BID and ASK bar frames (same TF,
    UTC) -> canonical bid bars; spread_price is the per-bar
    ask-close minus bid-close (the honest bar-level estimate the
    two-sided archive supports)."""
    bid_c = _canonical(bid)
    ask_c = _canonical(ask)
    if len(bid_c) >= 2 and len(ask_c) >= 2:
        steps = []
        for frame in (bid_c, ask_c):
            diffs = frame.index.to_series().diff().dropna() \
                .dt.total_seconds()
            steps.append(float(diffs.median()))
        # Same-TF contract: an M5 ask frame joined onto H1 bid
        # bars prices spread from a different granularity.
        if min(steps) <= 0 or max(steps) > 1.1 * min(steps):
            raise ValueError(
                f"bid/ask bar spacing mismatch "
                f"({steps[0]:g}s vs {steps[1]:g}s): "
                f"granularity mismatch refused")
    joined = bid_c.join(ask_c[["close"]].rename(
        columns={"close": "ask_close"}), how="inner")
    out = joined[["open", "high", "low", "close", "volume"]].copy()
    spread = joined["ask_close"] - joined["close"]
    out["spread_price"] = spread.where(spread > 0)
    return _canonical(out)


# ------------------------------------------------------------ compose
def resample_bars(df: pd.DataFrame, tf: str) -> pd.DataFrame:
    """Compose M5/M15/H1/H4/D1 from finer canonical bars, aligned
    to UTC day start (the engine's _aggregate convention).
    spread_price is the median of the composed bars; source_bars
    counts them so a thin bar is visible, never hidden."""
    if type(tf) is not str or tf not in _RESAMPLE_RULE:
        raise ValueError("no resample rule for tf")
    rule = _RESAMPLE_RULE[tf]
    df = _canonical(df)
    if len(df) == 1:
        # One bar cannot prove its own timeframe — composing it
        # (e.g. a lone D1 bar into M5) fabricates finer bars.
        raise ValueError(
            f"cannot resample a single bar to {tf}: one bar "
            f"cannot prove the source timeframe")
    if len(df) >= 2:
        diffs_min = df.index.to_series().diff().dropna() \
            .dt.total_seconds() / 60.0
        step_min = diffs_min.median()
        if step_min > TF_MINUTES[tf]:
            raise ValueError(
                f"cannot resample {step_min:.0f}min bars down to "
                f"{tf}: finer bars cannot be reconstructed from "
                f"coarser ones")
        # Composition is exact only when the source step divides
        # the target (M5->H1, H1->H4): 90min bars composed into
        # H4 buckets fabricate a timeframe the tape never had.
        # A print finer than the median step is off-grid tape.
        if TF_MINUTES[tf] % step_min != 0 \
                or diffs_min.min() < 0.9 * step_min:
            raise ValueError(
                f"cannot resample {step_min:g}min bars to {tf}: "
                f"source step does not divide the target "
                f"timeframe (or off-grid prints are present)")
        # Off-grid source (:02 M5 bars) composed into a bucket
        # labelled :00 fabricates the bucket open.
        if step_min < 1440 and (df.index.asi8
                % int(step_min * 60 * 1_000_000_000) != 0).any():
            raise ValueError(
                f"cannot resample off-grid {step_min:g}min "
                f"bars to {tf}: source stamps are not "
                f"aligned to the timeframe grid")
    g = df.resample(rule, origin="start_day")
    out = pd.DataFrame({
        "open": g["open"].first(), "high": g["high"].max(),
        "low": g["low"].min(), "close": g["close"].last(),
        "volume": g["volume"].sum(),
        "spread_price": g["spread_price"].median(),
        "source_bars": g["close"].count(),
    }).dropna(subset=["open"])
    # Forming bucket dropped (data8b): composing the current
    # partial bucket booked a still-moving close as history.
    # A thin HISTORICAL bucket stays, visible via source_bars.
    out = out[out.index + pd.Timedelta(minutes=TF_MINUTES[tf])
              <= pd.Timestamp.now(tz="UTC")]
    return _canonical(out)


def compose_method_frames(m1_or_m5: pd.DataFrame,
                          source_tf: str) -> dict[str, pd.DataFrame]:
    """The pairs-method frame set {M5,M15,H1,H4} from one fine
    frame.  M5 source composes upward; M1 source also yields M5."""
    if type(source_tf) is not str or source_tf not in ("M1", "M5"):
        raise ValueError("method frames compose from M1 or M5 only")
    frames = {}
    if source_tf == "M1":
        frames["M5"] = resample_bars(m1_or_m5, "M5")
    else:
        canon = _canonical(m1_or_m5)  # snapshot inside (data9b)
        # Forming M5 bar trimmed (bt8c): resample drops forming
        # composed buckets, the native M5 frame must not keep
        # its still-moving close either.
        canon = canon[canon.index + pd.Timedelta(minutes=5)
                      <= pd.Timestamp.now(tz="UTC")]
        if not len(canon):
            raise ValueError("source_tf='M5' frame has no closed bars")
        if len(canon) >= 2:
            step = canon.index.to_series().diff().median() \
                .total_seconds() / 60.0
            if step != TF_MINUTES["M5"]:
                # M1 (or H1) bars labelled M5: the M5 frame
                # would be a granularity mismatch served as
                # requested while coarser frames compose fine.
                raise ValueError(
                    f"source_tf='M5' but bar spacing is "
                    f"{step:g}min, not 5min")
        frames["M5"] = canon
    for tf in ("M15", "H1", "H4"):
        frames[tf] = resample_bars(m1_or_m5, tf)
    return frames


# ------------------------------------------------------------ validate
def validate_frame(df: pd.DataFrame, tf: str) -> dict:
    """The acceptance read on any ingested frame: span, bar count,
    duplicates dropped upstream are counted by the caller, OHLC
    invariant breaks, intra-week gaps, bars per trading day, and
    spread coverage.  A frame that fails invariants is named, not
    silently repaired."""
    # Junk in -> ok=False with reasons, never a raise: this is
    # the acceptance read, it must survive what it rejects.
    report: dict = {"tf": tf, "bars": 0, "reasons": []}
    if type(tf) is not str or tf not in TF_MINUTES:
        report.update(ok=False, why="unknown tf",
                      reasons=["unknown tf"])
        return report
    minutes = TF_MINUTES[tf]
    if not isinstance(df, pd.DataFrame) or len(df) == 0:
        report.update(ok=False, why="empty frame",
                      reasons=["empty frame"])
        return report
    report["bars"] = len(df)
    reasons: list[str] = report["reasons"]
    df = _plain_columns(df)
    if _respelled_dup(df.columns):
        reasons.append("duplicate/respelled columns")
    if df.columns.duplicated().any():
        reasons.append("duplicate columns")
        df = _dedupe_columns(df)
    df = _capitalized_rename(
        df, set(CANONICAL_COLUMNS)
        | {"spread_points", "source_bars"})
    idx = df.index
    if not isinstance(idx, pd.DatetimeIndex) or idx.isna().any() \
            or any(c not in df.columns
                   for c in ("open", "high", "low", "close")):
        reasons.append("no sound clock / OHLC columns")
        report.update(ok=False, why="; ".join(reasons),
                      ohlc_violations=len(df))
        return report
    if idx.tz is None:
        reasons.append("tz-naive index (canonical is UTC)")
    elif str(idx.tz) != "UTC":
        reasons.append(f"index tz {idx.tz} is not UTC")
    elif len(idx) and idx.max() > pd.Timestamp.now(tz="UTC"):
        reasons.append("future bars (open not yet reached)")
    elif len(idx) and idx.max() + pd.Timedelta(
            minutes=minutes) > pd.Timestamp.now(tz="UTC"):
        # Last bar still forming (data8b): its close is not
        # history yet, however sound its geometry.
        reasons.append("last bar still forming (not closed)")
    # Canonical shape: volume/spread_price columns are part of
    # the contract — absent columns are not 0% coverage on an
    # otherwise ok frame.
    for col in ("volume", "spread_price"):
        if col not in df.columns:
            reasons.append(f"missing canonical column {col}")
    if "source_bars" in df.columns:
        sb = _clean_numeric(df["source_bars"])
        if not sb.map(lambda v: pd.notna(v)
                      and math.isfinite(v)
                      and 1 <= v <= minutes
                      and v == int(v)).all():
            reasons.append("impossible source_bars values")
    if len(idx) and idx.min() < (
            _EPOCH_FLOOR if idx.tz is not None
            else _EPOCH_FLOOR.tz_localize(None)):
        reasons.append("pre-1980 bars (epoch fabrication?)")
    if len(idx) and idx.max() > (
            _TIME_CEIL if idx.tz is not None
            else _TIME_CEIL.tz_localize(None)):
        reasons.append("post-2100 bars (future fabrication?)")
    report["first"] = str(idx.min())
    report["last"] = str(idx.max())
    report["span_days"] = round(
        (idx.max() - idx.min()).total_seconds() / 86400.0, 1)
    ohlc = pd.DataFrame(
        {c: _clean_numeric(df[c])
         for c in ("open", "high", "low", "close")})
    finite_pos = ohlc.map(
        lambda v: pd.notna(v) and math.isfinite(v)
        and _MIN_PRICE <= v <= _MAX_PRICE).all(axis=1)
    bad = int((~finite_pos |
               (ohlc["high"] < ohlc[["open", "close"]].max(axis=1)) |
               (ohlc["low"] > ohlc[["open", "close"]].min(axis=1)) |
               (ohlc["high"] < ohlc["low"])).sum())
    report["duplicate_timestamps"] = int(idx.duplicated().sum())
    report["unsorted"] = bool(not idx.is_monotonic_increasing)
    # Granularity proof: one bar cannot prove its timeframe,
    # finer prints than the TF are a mismatch, and a median
    # step other than the TF (H4 bars validated as H1) is a
    # mismatch — none of these is an ok frame for that TF.
    if len(idx) < 2:
        reasons.append(
            "single bar cannot prove its timeframe")
    else:
        diffs_min = idx.to_series().diff().dropna() \
            .dt.total_seconds() / 60.0
        # Unsorted/duplicate clocks give non-positive diffs;
        # those are already reasons above, spacing uses the
        # positive steps only.
        pos = diffs_min[diffs_min > 0]
        if len(pos) and (pos.min() < 0.9 * minutes
                         or pos.median() >= 1.1 * minutes
                         or pos.median() <= 0.9 * minutes):
            reasons.append(
                f"bar spacing (min {pos.min():g}min, median "
                f"{pos.median():g}min) does not prove {tf}")
    if minutes <= 60 and len(idx):
        if (idx.asi8 % int(minutes * 60 * 1_000_000_000) != 0).any():
            reasons.append(
                f"bar stamps off the {tf} grid (misaligned clock)")
    elif minutes == 240 and len(idx) and (
            (idx.minute != 0).any() or (idx.second != 0).any()
            or (idx.microsecond != 0).any()
            or (idx.nanosecond != 0).any()):
        reasons.append("bar stamps off the H4 grid (not hour-aligned)")
    report["ohlc_violations"] = bad
    diffs = idx.to_series().diff().dt.total_seconds() / 60.0
    # Gaps inside the trading week (weekend gaps are the calendar,
    # not missing data): a gap starting Mon-Thu longer than 2 bars.
    gap_mask = diffs.iloc[1:].to_numpy() > 2 * minutes
    gap_pairs = list(zip(idx[:-1][gap_mask], idx[1:][gap_mask]))
    # The daily rollover break (17:00-18:00 ET = 22:00-23:00Z
    # winter, 21:00-22:00Z summer) and the weekend are the
    # calendar, not missing data: a gap spanning a 17:00 ET
    # boundary or starting Fri/Sat/Sun is not counted.  The old
    # fixed 21:00Z boundary counted every winter break as
    # missing data (dayroll lane 2026-12-13).
    def _spans_daily_break(a, b):
        from zoneinfo import ZoneInfo
        ny = a.tz_convert(ZoneInfo("America/New_York")) \
            if a.tzinfo is not None else a
        boundary = ny.normalize() + pd.Timedelta(hours=17)
        if boundary <= ny:
            boundary += pd.Timedelta(days=1)
        return boundary < (b.tz_convert(boundary.tz)
                           if b.tzinfo is not None else b)
    intraweek = [(a, b) for a, b in gap_pairs
                 if a.weekday() < 4 and not _spans_daily_break(a, b)]
    report["intraweek_gaps_over_2bars"] = len(intraweek)
    # Bars per TRADING day (18:00 ET open): UTC-date grouping
    # split Sunday evening into a stub day and understated
    # the median (dayroll lane).
    from ..live.day_context import trading_day_keys
    try:
        per_day = df.groupby(trading_day_keys(idx)).size()
    except (TypeError, ValueError, AttributeError):  # junk clock
        per_day = df.groupby(idx.normalize()).size()
    trading = per_day[per_day > 1]
    report["median_bars_per_trading_day"] = (
        float(trading.median()) if len(trading) else 0.0)
    report["expected_bars_per_day"] = 1440 // minutes
    spread = _clean_numeric(df["spread_price"]) \
        if "spread_price" in df.columns else pd.Series(
            np.nan, index=df.index, dtype=float)
    known = spread.map(
        lambda v: pd.notna(v) and math.isfinite(v)
        and _MIN_PRICE <= v <= _MAX_PRICE)
    if "close" in df.columns:
        known &= spread <= _clean_numeric(df["close"])
    # Present-but-impossible spread (<=0, inf) is a violation;
    # NaN is honestly unknown and only lowers coverage.
    def _bool_count(col):
        if col not in df.columns:
            return 0
        s = df[col]
        if getattr(s.dtype, "kind", "O") == "b":
            return len(s)
        return int(s.map(
            lambda v: isinstance(v, (bool, np.bool_))).sum())

    bad_spread = int((spread.notna() & ~known).sum()) \
        + _bool_count("spread_price")
    report["spread_violations"] = bad_spread
    if bad_spread:
        reasons.append(f"{bad_spread} impossible spread_price values")
    if "volume" in df.columns:
        vol = _clean_numeric(df["volume"])
        bad_vol = int((vol.notna() & vol.map(
            lambda v: not math.isfinite(v) or v < 0
            or v > _MAX_VOLUME)).sum()) \
            + _bool_count("volume")
    else:
        bad_vol = 0
    report["volume_violations"] = bad_vol
    if bad_vol:
        reasons.append(f"{bad_vol} impossible volume values")
    if bad:
        reasons.append(f"{bad} OHLC violations")
    if report["duplicate_timestamps"]:
        reasons.append("duplicate timestamps")
    if report["unsorted"]:
        reasons.append("unsorted index")
    report["spread_coverage_pct"] = round(
        100.0 * float(known.mean()), 1)
    if float(known.mean()) < 0.5:
        # A median spread measured on a sliver of bars is not
        # the pair's spread — charging it to every trade fakes
        # the cost model.  Thin coverage is not ok.
        reasons.append(
            f"spread coverage {report['spread_coverage_pct']}% "
            "below 50% (median spread unmeasured)")
    if len(idx) > 1:
        max_gap_days = float(
            (idx[1:] - idx[:-1]).max().total_seconds() / 86400.0)
        report["max_gap_days"] = round(max_gap_days, 1)
        if max_gap_days > 14.0:
            reasons.append(
                f"interior hole {max_gap_days:.1f}d exceeds 14d "
                "(not calendar)")
    report["median_spread_price"] = (
        float(spread[known].median())
        if known.any() else None)
    report["ok"] = not reasons
    if reasons:
        report["why"] = "; ".join(reasons)
    return report


def digits_from_price_strings(prices: list[str]) -> int:
    # Iterating a caller container is a callback surface:
    # rebinding vocab/code mid-iteration must not change
    # the measurement or the next call (data14a).
    pin = _pin_machinery()
    try:
        return _digits_from_price_strings(prices)
    finally:
        _restore_machinery(pin)


def _digits_from_price_strings(prices: list[str]) -> int:
    """Measured quote digits from raw price strings as the source
    printed them (EURUSD '1.08505' -> 5, USDJPY '151.234' -> 3,
    gold '3721.496' -> 3).  Point = 10^-digits.  Measured from the
    artifact, never assumed from the pair name."""
    digits = []
    for p in prices or []:
        if type(p) is not str:
            continue
        s = p.strip()
        # ASCII digits only: str.isdigit() accepts Arabic-Indic
        # and other Unicode digits no quote ever printed.
        if "." in s and s.replace(".", "", 1).lstrip("+-") \
                .isascii() and s.replace(".", "", 1) \
                .lstrip("+-").isdigit():
            n = len(s.split(".")[1])
            if n <= 12:  # no real quote prints 5000 decimals
                digits.append(n)
    if not digits:
        raise ValueError("no decimal price strings to measure")
    # A lone outlier print (one 12-decimal string among twenty
    # 5-decimal quotes) is corrupt tape, not a re-measurement of
    # the point (bt8c): the measured digits need support.
    from collections import Counter
    counts = Counter(digits)
    supported = [d for d, c in counts.items()
                 if c >= 2 or len(digits) < 3]
    if not supported:
        raise ValueError("no supported decimal price strings")
    return max(supported)


# ------------------------------------------------------------ /export_fx
def load_export_fx(path: str | Path) -> tuple[dict, dict]:
    """An /export_fx ZIP (or its extracted directory) ->
    ({canonical_symbol: {tf: canonical frame}}, manifest).

    Spread converts with the manifest's measured point per symbol
    — the export carries it precisely so ingest never assumes a
    pip size.  A symbol/TF the broker had no history for is absent
    from the frames and present in the manifest with count 0: the
    depth answer stays on the record.
    """
    import io
    import json
    import zipfile

    if type(path) is not str and not isinstance(path, Path):
        raise ValueError("export_fx: not a path")
    path = _plain_path(path)
    if _symlink_ancestor(path):
        raise ValueError(
            f"export_fx {_label(path)}: symlinked ancestor refused")
    zf = None

    _schema_exact = frozenset((
        "kind", "symbols", "broker_symbol", "point",
        "digits", "bars", "count", "file", "first",
        "last"))
    _schema_folded = frozenset(
        _norm_name(w) for w in _schema_exact)

    def _no_dup_keys(pairs):
        obj = {}
        seen = set()
        for key, value in pairs:
            # Exact AND respelled duplicates (point vs
            # point\u200b) are one ambiguous key.  A schema
            # field in dressed form alone (approved_point,
            # base85 point, Point) is the same unjudged
            # claim riding the record (data16b).
            norm = _norm_name(key)
            if key in obj or norm in seen or (
                    norm in _schema_folded
                    and key not in _schema_exact):
                raise ValueError(
                    f"export_fx {_label(path)}: duplicate manifest key")
            seen.add(norm)
            obj[key] = value
        return obj

    # A manifest is a few KB of symbol records; a decompressed
    # manifest beyond this is a zip bomb, refused on size
    # before its bytes are read into memory.
    _MANIFEST_CAP = 1_048_576
    try:
        if path.is_dir() and not path.is_symlink():
            # Extracted-directory form: a symlinked manifest or
            # member escapes the export directory (path
            # traversal by symlink) — refuse, never follow.
            mpath = path / "manifest.json"
            if mpath.is_symlink() or not mpath.is_file() \
                    or _hardlinked(mpath):
                raise ValueError(
                    f"export_fx {_label(path)}: manifest.json is a symlink "
                    f"or not a regular file")
            if mpath.stat().st_size > _MANIFEST_CAP:
                raise ValueError(
                    f"export_fx {_label(path)}: manifest size exceeds "
                    f"{_MANIFEST_CAP} bytes")
            manifest = json.loads(
                mpath.read_text(encoding="utf-8-sig"),
                object_pairs_hook=_no_dup_keys)
            names = [q.name for q in path.iterdir()]
            names += [f"{q.parent.name}/{q.name}"
                      for q in path.glob("*/*")]
        else:
            if path.is_symlink() or not path.is_file() \
                    or _hardlinked(path):
                raise ValueError(
                    f"export_fx {_label(path)}: not a regular file")
            zf = zipfile.ZipFile(path)
            names = zf.namelist()
            dup = sorted({n for n in names if names.count(n) > 1})
            if dup:
                raise ValueError(
                    f"export_fx {_label(path)}: duplicate zip members")
            if zf.getinfo("manifest.json").file_size \
                    > _MANIFEST_CAP:
                raise ValueError(
                    f"export_fx {_label(path)}: manifest size exceeds "
                    f"{_MANIFEST_CAP} bytes")
            manifest = json.loads(
                zf.read("manifest.json"),
                object_pairs_hook=_no_dup_keys)
    except ValueError:
        raise
    except Exception as exc:  # missing/bad manifest, bad zip
        raise ValueError(
            f"export_fx {_label(path)}: cannot read manifest: "
            f"{_redact(str(exc))}") from exc

    def _bad(msg):
        return ValueError(f"export_fx {_label(path)}: {msg}")

    if not isinstance(manifest, dict) \
            or not isinstance(manifest.get("symbols"), dict) \
            or not manifest["symbols"] \
            or len(manifest["symbols"]) > 128:
        raise _bad("manifest must be an object with a non-empty "
                   "'symbols' object")

    def _secret_keys(obj):
        # Secret-named fields AND secret/path-shaped values
        # (bt8c): auth/bearer/session/private-key spellings and
        # a credential assignment or home path riding under an
        # innocent key ("note", "source_path") flow into reports
        # exactly like a token field would.
        if isinstance(obj, dict):
            for k, v in obj.items():
                norm = _norm_name(k)
                if norm != "author" and any(
                        _norm_name(word) in norm for word in (
                            "token", "secret", "password",
                            "passwd", "apikey", "credential",
                            "login", "auth", "bearer", "session",
                            "cookie", "private", "accesskey")):
                    return True
                # pass/pwd/passphrase dress (data15a), incl.
                # encoded spellings; honest pass_rate /
                # pwd_changed_at / password_length survive.
                if isinstance(k, str):
                    tokens = [t for t in re.split(
                        r"[^a-z]+", str.__str__(k).lower()) if t]
                    if tokens and tokens[0] in (
                            "pass", "pwd", "passwd",
                            "passphrase", "password") and not (
                            len(tokens) > 1 and all(
                                t in ("rate", "changed", "at",
                                      "count", "length",
                                      "policy")
                                for t in tokens[1:])):
                        return True
                    if _round15_identity(str.__str__(k)) in (
                            "pass", "pwd", "passwd",
                            "passphrase", "password", "token",
                            "secret"):
                        return True
                if _secret_keys(v):
                    return True
        elif isinstance(obj, list):
            return any(_secret_keys(v) for v in obj)
        elif isinstance(obj, str):
            # Encoded assignment dress (data14a): percent /
            # entity / invisible / homoglyph spellings of
            # "token=..." under an innocent key are the same
            # credential riding into the record.
            variants = {obj}
            decoded = obj
            for _ in range(3):
                decoded = html.unescape(
                    urllib.parse.unquote(decoded))
                variants.add(decoded)
            variants |= {
                "".join(c for c in v
                        if unicodedata.category(c)
                        not in ("Cf", "Cc", "Cs", "Mn", "Me")
                        ).translate(_HOMOGLYPHS)
                for v in list(variants)}
            return any(_secret_text(v) for v in variants)
        return False

    def _secret_text(obj):
        return bool(re.search(
            r"(password|passwd|token|secret|api[_-]?key|bearer)"
            r"\s*[:=]", obj, re.IGNORECASE)
            # pass/pwd dress (data15a): "pass is <v>" /
            # "pwd: <v>" / bare credential-shaped value;
            # "pass rate rose" prose stays honest.
            or re.search(
                r"\b(passphrase|passwd|password|pass|pwd)\b"
                r"\s*(?:is|:|=)\s*(?=\S{8,}|\S*\d)\S{4,}",
                obj, re.IGNORECASE)
            or re.search(
                r"\b(pass|pwd)\s+(?=\S{8,})(?=\S*\d)\S+",
                obj, re.IGNORECASE)
            # Shaped secrets under innocent keys (data9b):
            # a bearer credential, a JWT, an AWS-style key
            # id, a private-key block, URL credentials.
            or re.search(r"bearer\s+[A-Za-z0-9._\-]{8,}",
                         obj, re.IGNORECASE)
            or re.search(
                r"eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{4,}"
                r"\.[A-Za-z0-9_\-]{4,}", obj)
            or re.search(r"AKIA[0-9A-Z]{16}", obj)
            or "PRIVATE KEY-----" in obj
            or re.search(r"://[^/\s:@]+:[^/\s:@]+@", obj)
            or re.search(
                r"(^|[\s\"'])(/home/|/Users/|[A-Za-z]:\\Users\\)",
                obj))

    if _secret_keys(manifest):
        # A manifest is evidence that flows into reports: a
        # secret-named field riding in it must never be served
        # back out as part of the measurement record.
        raise _bad("manifest carries secret-named fields")
    if manifest.get("kind") is not None \
            and manifest.get("kind") != "export_fx":
        raise _bad("manifest kind is not export_fx")

    frames: dict[str, dict[str, pd.DataFrame]] = {}
    consumed: set[str] = set()
    for canonical, entry in manifest["symbols"].items():
        if not isinstance(canonical, str) or not canonical \
                or not isinstance(entry, dict):
            raise _bad("symbol: entry must be an object")
        broker = entry.get("broker_symbol")
        if not isinstance(broker, str) or not broker \
                or "/" in broker or "\\" in broker or ".." in broker:
            raise _bad("symbol: bad broker_symbol")
        # Symbol identity: the manifest key must BE the canonical
        # form of the broker symbol whose bars are in the member
        # files. EURUSD keyed over GBPUSD members would serve
        # another pair's bars as the requested pair.
        try:
            broker_canonical, _ = normalize_symbol(broker)
            key_canonical, _ = normalize_symbol(canonical)
        except (TypeError, ValueError):
            raise _bad(
                "symbol: unusable symbol/broker")
        if key_canonical != canonical \
                or broker_canonical != canonical:
            raise _bad(
                f"symbol: broker_symbol is "
                f"{broker_canonical}, not {key_canonical}")
        point = entry.get("point")
        if point is not None and (type(point) not in (int, float)
                                   or not 1e-7 <= point <= 1.0
                                   or not math.isfinite(point)):
            raise _bad("symbol: bad point")
        digits = entry.get("digits")
        if digits is not None:
            if isinstance(digits, bool) \
                    or not isinstance(digits, int) \
                    or not 0 <= digits <= 12:
                raise _bad("symbol: bad digits")
            if point is not None and not math.isclose(
                    point, 10.0 ** -digits, rel_tol=1e-9):
                # point/digits are two records of one measured
                # increment; disagreement means one is corrupt
                # and spread conversion would be fabricated.
                raise _bad(
                    "symbol: point disagrees with digits")
        bars_info = entry.get("bars")
        if not isinstance(bars_info, dict):
            raise _bad("symbol: 'bars' must be an object")
        per_tf = {}
        for tf, info in bars_info.items():
            if tf not in TF_MINUTES:
                raise _bad("symbol: unknown timeframe")
            if not isinstance(info, dict) \
                    or isinstance(info.get("count"), bool) \
                    or not isinstance(info.get("count"), int) \
                    or not 0 <= info["count"] <= 10_000_000:
                raise _bad(f"symbol {tf}: bad count")
            prefix = f"mt5-{broker}-{tf}-"
            matches = [n for n in names
                       if n.startswith(prefix) and n.endswith(".csv")]
            if not info["count"]:
                if matches:
                    # Depth record says no history, yet a member
                    # file is present: the manifest and the
                    # archive disagree — neither is evidence.
                    raise _bad(
                        f"symbol {tf}: manifest count 0 but "
                        f"member present")
                continue
            if not matches:
                raise _bad(
                    f"symbol {tf}: manifest count "
                    f"{info['count']} but no member {prefix}*.csv")
            if len(matches) > 1:
                raise _bad(
                    f"symbol {tf}: duplicate members")
            name = matches[0]
            if info.get("file") is not None \
                    and info.get("file") != name:
                raise _bad(
                    f"symbol {tf}: manifest file "
                    f"disagrees with member")
            consumed.add(name)
            # Member size is bounded by the manifest count
            # before any bytes are read: a decompression bomb
            # or a swapped giant file is refused on its size,
            # not after it is in memory. ~1KB/row is generous
            # for an MT5 export row.
            size_cap = (info["count"] + 1) * 1024 + 65536
            if zf is None:
                member = path / name
                if member.is_symlink() or not member.is_file() \
                        or _hardlinked(member):
                    raise _bad(
                        f"symbol {tf}: member is a "
                        f"symlink or not a regular file")
                if member.stat().st_size > size_cap:
                    raise _bad(
                        f"symbol {tf}: member size "
                        f"exceeds manifest count bound")
            elif zf.getinfo(name).file_size > size_cap:
                raise _bad(
                    f"symbol {tf}: member size "
                    f"exceeds manifest count bound")
            try:
                raw = (path / name).read_bytes() if zf is None \
                    else zf.read(name)
                per_tf[tf] = load_mt5_export_csv(
                    io.BytesIO(raw), point=point,
                    symbol=broker)
            except Exception as exc:
                raise _bad(
                    f"symbol {tf} member: "
                    f"{_redact(str(exc))}") from exc
            # Manifest depth is evidence: count is the rows the
            # export wrote. A member whose raw row count disagrees
            # (truncated, swapped, inflated depth claim) or that
            # cleans to nothing is not the export it claims to be.
            raw_rows = max(0, len([ln for ln in
                                   raw.splitlines() if ln.strip()]) - 1)
            if raw_rows != info["count"] \
                    or len(per_tf[tf]) != info["count"]:
                # Every written row must be a sound bar: a
                # member that is mostly corrupt rows cleaning
                # to a handful of bars is not the depth the
                # manifest claims, and those bars must not
                # reach replay wearing the manifest's label.
                raise _bad(
                    f"symbol {tf}: manifest count "
                    f"{info['count']} but member has "
                    f"{raw_rows} rows / {len(per_tf[tf])} sound bars")
            if info["count"] >= 3:
                # TF identity (data9b): hourly bars in an M5
                # member served as M5 — the tape must prove
                # the manifest's granularity (median step +
                # grid), like the native loader.
                _diffs = per_tf[tf].index.to_series().diff() \
                    .dropna().dt.total_seconds() / 60.0
                _mins = TF_MINUTES[tf]
                if not 0.9 * _mins < float(_diffs.median()) \
                        < 1.1 * _mins or (
                        _mins <= 60 and (
                            per_tf[tf].index.asi8
                            % int(_mins * 60 * 1_000_000_000)
                            != 0).any()) or (
                        _mins == 240 and (
                            (per_tf[tf].index.minute != 0).any()
                            or (per_tf[tf].index.second != 0)
                            .any())):
                    raise _bad(
                        f"symbol {tf}: bar spacing does not "
                        f"prove {tf} granularity")
            for key, stamp in (("first", per_tf[tf].index[0]),
                               ("last", per_tf[tf].index[-1])):
                claimed = info.get(key)
                if claimed is None:
                    continue
                try:
                    claimed_ts = pd.Timestamp(claimed)
                except Exception:  # noqa: BLE001 — junk claim
                    claimed_ts = pd.NaT
                if pd.isna(claimed_ts) or claimed_ts.tzinfo is None \
                        or claimed_ts.tz_convert("UTC") != stamp:
                    raise _bad(
                        f"symbol {tf}: manifest {key} "
                        f"!= member {key} bar {stamp}")
        for tf, frame in per_tf.items():
            info = bars_info[tf]
            if info["count"] > 1:
                span_min = (frame.index[-1] - frame.index[0]) \
                    .total_seconds() / 60.0
                if span_min < (info["count"] - 1) * TF_MINUTES[tf]:
                    raise _bad(
                        f"symbol {tf}: count/span arithmetic "
                        f"impossible for {tf}")
        if per_tf:
            frames[canonical] = per_tf
    # An mt5-*.csv member the manifest never lists (another
    # pair/TF riding in the archive) means archive and
    # manifest disagree — neither is evidence.
    unlisted = [n for n in names
                if n.rsplit("/", 1)[-1].startswith("mt5-")
                and n.endswith(".csv")
                and n not in consumed]
    if unlisted:
        raise _bad("unlisted member(s) not in manifest")
    return frames, manifest


def _export_fx_member_names(path: Path) -> list[str]:
    import zipfile

    if path.is_dir():
        return [p.name for p in path.iterdir()]
    with zipfile.ZipFile(path) as zf:
        return zf.namelist()


def to_replay_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Canonical frame -> the owner-method replay shape (``time``
    column + OHLCV, RangeIndex), identical to what the gold replay
    loads from the /export_all CSVs.  The symbol-agnostic method
    framework runs on FX frames through this one adapter; spread
    rides along as ``spread_price`` for simulate()."""
    # The adapter is a gate, not a passthrough: corrupt/unsorted/
    # duplicated bars never reach replay wearing a canonical label.
    out = _canonical(df).reset_index(names="time")
    cols = ["time", "open", "high", "low", "close", "volume"]
    if "spread_price" in out.columns:
        cols.append("spread_price")
    return out[cols].sort_values("time").reset_index(drop=True)
