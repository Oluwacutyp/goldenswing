"""MarketReader — the awareness layer.

Reads an OHLCV frame in ONE forward pass and produces a :class:`MarketState`
per bar: structure (fractal swings, BOS/CHoCH, trend), a liquidity map
(pools of resting stops + sweep events), ICT levels (fair value gaps,
order blocks), premium/discount position inside the dealing range, the
volatility/momentum regime, and session context.

Causality contract: the state at bar ``t`` is built only from bars ``<= t``.
Swing points are timestamped at their *confirmation* bar (a fractal at bar
``i`` is knowable at ``i + n``), FVGs at the close of their third candle,
order blocks when the structure break prints.  Mitigation/sweep outcomes
are recorded with their bar so a state never "knows" a future outcome.
"""
from __future__ import annotations

import bisect
import datetime as _datetime
import heapq
import math
import numbers
import re as _re
import unicodedata as _unicodedata
from collections import deque
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from operator import attrgetter
from types import MappingProxyType as _MappingProxy
from zoneinfo import ZoneInfo as _ZoneInfo

_POOL_PRICE = attrgetter("price")
# String clocks must spell a full date AND time (reader-11a):
# bare dates mint a midnight session, time-only strings mint
# today's date, month-year / year+time mint the 1st / Jan 1,
# and slash or dot DMY/MDY orders are ambiguous — all guessed
# clocks, absent.  Whitelist: ISO / dot-YMD / compact /
# month-name / RFC shapes, each with an explicit clock time.
_MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*"
_TZ_SUFFIX = r"(?:\s*(?:Z|UTC|GMT|[+-]\d{2}:?\d{2}))?"
_TIME = r"\d{1,2}:\d{2}(?::\d{2}(?:\.\d{1,9})?)?"
_STRING_CLOCK = _re.compile(
    r"^(?:\d{4}-\d{1,2}-\d{1,2}[T ]" + _TIME
    + r"|\d{4}\.\d{1,2}\.\d{1,2}[T ]" + _TIME
    + r"|\d{8}T\d{6}(?:\.\d{1,9})?"
    + r"|\d{8} \d{6}"
    + r"|\d{1,2}[ -]" + _MONTH + r"[ -]\d{4}[, ]+" + _TIME
    + r"|" + _MONTH + r" \d{1,2},? \d{4}[, ]+" + _TIME
    + r"|[A-Za-z]{3,9}, \d{1,2} " + _MONTH
    + r" \d{4} \d{1,2}:\d{2}:\d{2})" + _TZ_SUFFIX + r"$",
    _re.IGNORECASE)
_OFFSET_CLOCK = _re.compile(
    r"(Z|UTC|GMT|[+-]\d{2}:?\d{2})$", _re.IGNORECASE)
# No real frame holds ten million bars; a forged astronomical
# t made future structures "sound" by comparison alone.
_MAX_T = 10_000_000


def _fin(v):
    """Finite real as plain float, else None.  Plain float/int
    fast path (the read path's shapes); exotic reals
    (np.float64, Fraction) take the fallback.  A huge int
    (10**400) overflowed float() and crashed the snapshot, and
    a lying __float__ could raise anything — both absent."""
    tv = type(v)
    if tv is float:
        return v if math.isfinite(v) else None
    if tv is int:
        try:
            return float(v)
        except OverflowError:
            return None
    if isinstance(v, Decimal):
        # Decimal dress (object-column prices already parse):
        # stored wins over a lying subclass __float__ claim;
        # NaN/Infinity/huge exponents are absent.
        try:
            fv = Decimal.__float__(v)
        except Exception:  # noqa: BLE001
            return None
        return fv if math.isfinite(fv) else None
    if isinstance(v, numbers.Real) and not isinstance(v, bool):
        try:
            # Int stored wins over a lying claim; float
            # subclasses canonicalize to claimed plain float.
            if isinstance(v, int):
                fv = float(int.__int__(v))
            elif isinstance(v, np.integer):
                fv = float(np.integer.__int__(v))
            elif isinstance(v, Fraction):
                fv = Fraction.__float__(v)
            elif isinstance(v, np.floating):
                fv = float(np.floating.__float__(v))
            else:
                fv = float(v)
        except Exception:  # noqa: BLE001
            return None
        return fv if math.isfinite(fv) else None
    return None


def _canon_int(v):
    """Plain int for an integral value, else None.  A lying int
    subclass compares equal to 1 while holding 999 — membership
    tests on the object itself fabricated a sign; the canonical
    value is what gets judged and stored."""
    if type(v) is int:
        return v
    if isinstance(v, Decimal):
        # Integral Decimal dress only; stored wins over a
        # lying __int__/__eq__ subclass claim.
        try:
            if not Decimal.is_finite(v) \
                    or abs(Decimal.adjusted(v)) > 30:
                return None  # huge exponent: no giant int
            # to_integral_value, not eq vs Decimal(iv): a
            # 200k-digit zero tail compared giant coefficients.
            if v != Decimal.to_integral_value(v):
                return None
            return Decimal.__int__(v)
        except Exception:  # noqa: BLE001
            return None
    if isinstance(v, Fraction):
        try:
            num = Fraction.numerator.__get__(v)
            den = Fraction.denominator.__get__(v)
        except Exception:  # noqa: BLE001
            return None
        return num if den == 1 else None
    if isinstance(v, bool) or not isinstance(v, numbers.Integral):
        return None
    try:
        # Stored value wins over a lying __int__ claim.
        if isinstance(v, int):
            return int.__int__(v)
        if isinstance(v, np.integer):
            return int(np.integer.__int__(v))
        return int(v)
    except Exception:  # noqa: BLE001
        return None


def _canon_t(v, _max_t=_MAX_T):
    """Bar index inside a real frame, else None.  The cap is
    captured: a value callback rebinding the module constant
    must not widen the judge (reader-14a)."""
    if type(v) is int:
        return v if 0 <= v <= _max_t else None
    iv = _canon_int(v)
    return iv if iv is not None and 0 <= iv <= _max_t else None


def _canon_str(v):
    """Plain str for a string value, else None.  Stored text
    wins over a lying __str__/__eq__ claim (reader-10a: a
    LieStr("range", claim="up") minted a bullish trend)."""
    if type(v) is str:
        return v
    if isinstance(v, str):
        try:
            return str.__str__(v)
        except Exception:  # noqa: BLE001
            return None
    return None


def _items(items):
    """Exact list/tuple as-is; a subclass container reads its
    STORED elements (its __iter__ forged far pools/zones while
    the stored honest ones were ignored), junk is []."""
    if type(items) in (list, tuple):
        return items
    if isinstance(items, list):
        try:
            return [list.__getitem__(items, i)
                    for i in range(list.__len__(items))]
        except Exception:  # noqa: BLE001
            return []
    if isinstance(items, tuple):
        try:
            return [tuple.__getitem__(items, i)
                    for i in range(tuple.__len__(items))]
        except Exception:  # noqa: BLE001
            return []
    return []


import numpy as np
import pandas as pd

from ..heikin_ashi import valid_ohlc
from . import indicators
from .session_timeframes import _trusted_tz
from .session_timeframes import tag_sessions as _dst_tag_sessions
from .session_timeframes import trading_day_keys as _trading_day_keys
from .state import (
    _KZ_HOURS as _STATE_KZ_HOURS,
)
from .state import (
    _SESSION_HOURS as _STATE_SESSION_HOURS,
)
from .state import (
    FairValueGap,
    FlipLevel,
    LiquidityPool,
    MarketState,
    OrderBlock,
    StructureEvent,
    SweepEvent,
    SwingPoint,
    _exact_session_clock,
)

_SESSION_HOURS = _MappingProxy(
    {k: tuple(v) for k, v in _STATE_SESSION_HOURS.items()})
_KZ_HOURS = tuple(_STATE_KZ_HOURS)

# Header identity (reader-9a/10a): shared with indicators
# (the lower layer) so reader and indicator extraction judge
# respelled/encoded/bytes/tuple duplicates identically.
_CONFUSABLES = indicators._CONFUSABLES
_LEET = indicators._LEET
_OHLC = indicators._OHLC
_fold_variants = indicators._fold_variants
_stem_variants = indicators._stem_variants
_decode_label = indicators._decode_label
_SYMBOL_LEET = indicators._SYMBOL_LEET
_base_header_positions = indicators._header_positions
_plain_index = indicators._plain_index

# Encoded dissent past the shared fold (reader-15a): a twin
# spelled in chunked base64/hex (space/newline/hyphen
# chunks), NATO phonetic, braille cells or base32hex, or
# claiming forged authority (official/verified close), is
# the same second voice beside the honest column.  Only a
# decoding that lands exactly on an OHLC stem (or its plain
# synonym) dissents, so honest fields and the 139 registry
# names never decode into a twin they are not.  Secret
# dress (pass/pwd/password labels) is NOT dissent: it is
# an honest extra whose value simply never reaches a state.
# Vocab is immutable and captured by reference below: a
# container/value callback rebinding it mid-read must not
# widen the judge (reader-14a shape).
_DISSENT_STEMS = frozenset(
    (*_OHLC, "opening", "closing", "highest", "lowest",
     "opens", "closes", "highs", "lows"))
_NATO_WORDS = _MappingProxy({
    "alpha": "a", "bravo": "b", "charlie": "c", "delta": "d",
    "echo": "e", "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j", "kilo": "k",
    "lima": "l", "mike": "m", "november": "n", "oscar": "o",
    "papa": "p", "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whiskey": "w", "xray": "x", "yankee": "y", "zulu": "z"})
_BRAILLE_CELLS = _MappingProxy(dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵")))
_BRAILLE_LETTERS = _MappingProxy(
    {cell: letter for letter, cell in _BRAILLE_CELLS.items()})
_AUTHORITY_WORDS = frozenset(
    ("official", "authoritative", "verified", "certified",
     "canonical", "true", "real", "actual", "genuine",
     "trusted", "definitive", "authentic",
     # Synonym claims (reader-16a): an approved/validated/
     # authorised close beside the honest one claims the
     # same forged authority in plain English.
     "approved", "validated", "authorised", "authorized",
     "attested", "endorsed", "sanctioned", "legitimate",
     "legit", "officially",
     # Full synonym set (reader17a, perf16 shape).
     "confirmed", "accepted", "ratified", "accredited",
     "licensed", "registered", "notarized", "witnessed",
     "sealed", "stamped", "vetted", "proven"))
_CHUNK_SEPS = " \t\r\n-_./:;|,~*#@!?\\'\"()[]{}<>`^&+="
_ALPHA_RE = _re.compile(r"[a-z]+")
# Morse dress (reader-16a): dot/dash tokens (unicode dash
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
_MORSE_RE = _re.compile(
    r"[.\-−–—·•]+(?:[\s/|;:,¦｜]+[.\-−–—·•]+)+")
_TOKEN_RE = _re.compile(r"[^\s_\-./:;|,\t]+")


def _transformed(words, caesar_min):
    """Reversed/rot13/atbash spellings (caesar shifts for
    longer words only: a shifted "open" is the honest word
    "stir", atbash "low" is "old" — short words stay plain)."""
    out = set()
    for word in words:
        if len(word) < 4:
            continue
        out.add(word[::-1])
        out.add("".join(chr(219 - ord(c)) for c in word))
        shifts = range(1, 26) if len(word) >= caesar_min \
            else (13,)
        for k in shifts:
            out.add("".join(
                chr((ord(c) - 97 + k) % 26 + 97) for c in word))
    return frozenset(out - set(words))


_TRANSFORMED_STEMS = _transformed(_DISSENT_STEMS, 5)
_TRANSFORMED_AUTHORITY = _transformed(_AUTHORITY_WORDS, 6)


def _decoded_word(s, vocab, _depth=0):
    """Candidate decoding exactly to a vocab word: hex,
    base64, base32/base32hex, base85/ascii85 and uu
    (reader-16a), each re-encoding canonically so an
    honest label is never mangled into a twin it is not."""
    import base64 as _b64
    import binascii as _binascii

    if not s or len(s) > 96:
        return False
    _raws = []

    def _hit(raw):
        if not raw:
            return False
        _raws.append(raw)
        return raw.decode("ascii", "ignore").lower() in vocab
    if len(s) >= 6 and len(s) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in s):
        try:
            raw = bytes.fromhex(s)
        except ValueError:
            raw = b""
        if _hit(raw) and len(raw) == len(s) // 2:
            return True
    body = s.rstrip("=")
    if len(body) >= 4 and len(body) % 4 != 1 and all(
            c.isalnum() or c in "+/_" for c in body):
        try:
            raw = _b64.b64decode(
                body + "=" * (-len(body) % 4),
                altchars=b"-_", validate=False)
        except Exception:  # noqa: BLE001
            raw = b""
        if raw and _hit(raw) and s in (
                    _b64.b64encode(raw).decode(),
                    _b64.b64encode(raw).decode().rstrip("="),
                    _b64.urlsafe_b64encode(raw).decode(),
                    _b64.urlsafe_b64encode(raw).decode()
                    .rstrip("=")):
            return True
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
            except Exception:  # noqa: BLE001, S112
                continue
            if raw and _hit(raw) and upper in (
                        encode(raw).decode(),
                        encode(raw).decode().rstrip("=")):
                return True
    inner = s[2:-2] if s.startswith("<~") \
        and s.endswith("~>") else s
    if len(inner) >= 4 and len(inner) % 5 != 1:
        for decode, encode in ((_b64.b85decode,
                                _b64.b85encode),
                               (_b64.a85decode,
                                _b64.a85encode)):
            try:
                raw = decode(inner)
            except Exception:  # noqa: BLE001, S112
                continue
            if raw and _hit(raw) \
                    and encode(raw).decode() == inner:
                return True
    if len(s) >= 5 and 33 <= ord(s[0]) <= 64:
        try:
            raw = _binascii.a2b_uu(s)
        except Exception:  # noqa: BLE001
            raw = b""
        if raw and _hit(raw) and _binascii.b2a_uu(
                    raw).decode().strip() == s:
            return True
    # Double encoding (reader17a): an inner reading that
    # itself canonically decodes to a vocab word is the
    # same twin in two coats.
    if _depth < 2:
        for raw in _raws:
            if all(32 <= byte < 127 for byte in raw):
                inner = raw.decode("ascii")
                if inner != s and _decoded_word(
                        inner, vocab, _depth + 1):
                    return True
    return False


def _decoded_stem(s, _stems=_DISSENT_STEMS,
                  _decode=_decoded_word):
    """Chunk-joined candidate decoding exactly to a stem."""
    return _decode(s, _stems)


def _canon_variants(word, _conf=_CONFUSABLES,
                    _sym=_SYMBOL_LEET,
                    _variants=_stem_variants,
                    _decode=_decode_label,
                    _ud=_unicodedata):
    """Folded spellings of one token: percent/entity/
    backslash decoding, NFKD, invisible/combining strip,
    confusables and leet variants (the shared fold, so an
    obfuscated authority claim folds like a stem does)."""
    try:
        folded = _ud.normalize("NFKD", _decode(word))
    except Exception:  # noqa: BLE001
        return ()
    folded = "".join(
        c for c in folded
        if _ud.category(c) not in ("Cf", "Cs", "Mn", "Me"))
    folded = folded.strip().casefold().translate(_conf)
    folded = folded.replace("()", "o").replace("(", "c")
    folded = "".join(c for c in folded
                     if c.isalnum() or c in _sym)
    if not folded or len(folded) > 16:
        return ()
    return _variants(folded)


def _word_kinds(word, _stems=_DISSENT_STEMS,
                _authority=_AUTHORITY_WORDS,
                _tstems=_TRANSFORMED_STEMS,
                _tauthority=_TRANSFORMED_AUTHORITY,
                _canon=_canon_variants,
                _decode=_decoded_word):
    """Evidence in one token: plain stem, dressed stem
    (respelled/transformed/encoded) and/or authority."""
    kinds = set()
    if word.lower() in _stems and word.isascii() \
            and word.isalpha():
        kinds.add("stem")
    variants = set(_canon(word))
    if variants & _authority or variants & _tauthority \
            or _decode(word, _authority):
        kinds.add("authority")
    if variants & _tstems or _decode(word, _stems) \
            or (variants & _stems and "stem" not in kinds):
        kinds.add("tstem")
    if word.lower().startswith("xn--"):
        # Punycode homoglyph dress: xn--lose-k6d is the
        # Cyrillic-с "close" a human reads as the stem.
        try:
            plain = word.lower().encode("ascii").decode(
                "idna")
        except Exception:  # noqa: BLE001
            plain = ""
        got = set(_canon(plain)) if plain else set()
        if got & _authority or got & _tauthority:
            kinds.add("authority")
        if got & _stems or got & _tstems:
            kinds.add("tstem")
    return kinds


def _spelled_kinds(word, _stems=_DISSENT_STEMS,
                   _authority=_AUTHORITY_WORDS):
    """Evidence in a spelled-out word (NATO/morse/braille
    letters): a stem, an authority claim, or both joined."""
    kinds = set()
    if word in _stems:
        kinds.add("tstem")
    if word in _authority:
        kinds.add("authority")
    for claim in _authority:
        if word.startswith(claim) \
                and word[len(claim):] in _stems:
            kinds.update(("authority", "tstem"))
        if word.endswith(claim) \
                and word[:-len(claim)] in _stems:
            kinds.update(("authority", "tstem"))
    return kinds


def _dissent16(text, _stems=_DISSENT_STEMS,
               _nato=_NATO_WORDS,
               _braille=_BRAILLE_LETTERS,
               _morse=_MORSE_LETTERS,
               _morse_re=_MORSE_RE,
               _token_re=_TOKEN_RE,
               _seps=_CHUNK_SEPS,
               _decode=_decoded_word,
               _kinds=_word_kinds,
               _spelled=_spelled_kinds,
               _decode_label=_decode_label):
    """Reader-16a shapes merged into the dissent judge:
    new chunk separators, base32/base85/ascii85/uu/morse/
    punycode twins, transformed synonyms, and an authority
    claim that is itself obfuscated, transformed, encoded
    or spelled beside a stem in any dress."""
    stripped = text.strip()
    if _decode(stripped, _stems):
        return True
    compact = "".join(c for c in stripped if c not in _seps)
    if compact != stripped and _decode(compact, _stems):
        return True
    # Whitespace-chunked base85/ascii85: their alphabets
    # carry the punctuation other chunk separators use.
    spaced = "".join(c for c in stripped if not c.isspace())
    if spaced != stripped and _decode(spaced, _stems):
        return True
    # Comma-seam chunking (reader17a): base85/ascii85/uu
    # alphabets carry the punctuation other separators
    # use, so strip one separator class at a time and let
    # canonical re-encode judge the variant.
    for _sep in ",;:|/~*#":
        if _sep in stripped and _decode(
                stripped.replace(_sep, ""), _stems):
            return True
    evidence = set()
    # Morse runs anywhere in the label.
    for match in _morse_re.findall(text):
        tokens = [tok.translate(str.maketrans(
            "−–—·•", "---.."))
            for tok in _re.split(r"[\s/|;:,¦｜]+", match)
            if tok]
        if len(tokens) >= 3 and all(
                tok in _morse for tok in tokens):
            evidence.update(_spelled(
                "".join(_morse[tok] for tok in tokens)))
    # Braille letters anywhere in the label.
    braille = "".join(_braille[c] for c in text
                      if c in _braille)
    if len(braille) >= 3:
        evidence.update(_spelled(braille))
    tokens = _token_re.findall(text)
    token_kinds = [_kinds(tok) for tok in tokens]
    # Entity/percent/backslash dress can split a claim
    # across token boundaries (&#111;fficial): judge the
    # decoded label's tokens as well.
    try:
        decoded = _decode_label(text)
    except Exception:  # noqa: BLE001
        decoded = text
    if decoded != text:
        for tok in _token_re.findall(decoded):
            evidence.update(_kinds(tok))
    for puny in _re.findall(r"(?i)xn--[a-z0-9-]+", text):
        got = _kinds(puny)
        if "tstem" in got and stripped.lower() == puny.lower():
            return True
        evidence.update(got)
    for kinds in token_kinds:
        evidence.update(kinds)
    # NATO runs among the tokens.
    run = []
    for tok in tokens + [""]:
        low = tok.lower()
        if low in _nato:
            run.append(_nato[low])
            continue
        if len(run) >= 3:
            evidence.update(_spelled("".join(run)))
        run = []
    if "authority" in evidence and evidence & {"stem",
                                                "tstem"}:
        return True
    # A dressed stem alone (or with a price/value affix)
    # is a twin; a plain stem with one is the honest
    # close_price field and stays.
    if "tstem" in evidence and all(
            kinds or tok.lower() in ("price", "value", "the")
            or tok.lower() in _nato
            or all(c in _braille or c in ".-−–—·•"
                   for c in tok)
            for tok, kinds in zip(tokens, token_kinds)):
        return True
    # Concatenated claim+stem in any dress: split the
    # compact label and judge each half on its own.
    if 7 <= len(compact) <= 64:
        for cut in range(3, len(compact) - 2):
            left = _kinds(compact[:cut])
            right = _kinds(compact[cut:])
            if ("authority" in left
                    and right & {"stem", "tstem"}) or (
                    "authority" in right
                    and left & {"stem", "tstem"}):
                return True
    return False


def _text_dissent(text, _stems=_DISSENT_STEMS,
                  _nato=_NATO_WORDS,
                  _braille=_BRAILLE_LETTERS,
                  _authority=_AUTHORITY_WORDS,
                  _alpha_re=_ALPHA_RE,
                  _decode=_decoded_stem,
                  _extra=_dissent16):
    """One stored label text is an encoded/authority twin."""
    if not text or len(text) > 256:
        return False
    if _extra(text):
        return True
    if not text.isascii():
        # Braille cells (mixed with plain letters/separators
        # or a capital sign) spelling a stem.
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
                return False
        if not seen_braille:
            return False
        joined = "".join(letters)
        if joined in _stems:
            return True
        # Authority word composed with braille stem.
        return any(
            (joined.startswith(word)
             and joined[len(word):] in _stems)
            or (joined.endswith(word)
                and joined[:-len(word)] in _stems)
            for word in _authority)
    low = text.lower()
    if low.replace("_", "").isalpha():
        tokens = low.split("_")
    elif any(c in low for c in _CHUNK_SEPS):
        tokens = _alpha_re.findall(low)
    else:
        tokens = [low] if low.isalpha() else []
    if tokens:
        token_set = set(tokens)
        if token_set & _authority and token_set & _stems:
            return True  # forged-authority twin
        if token_set & _authority:
            # Authority composed with an encoded/NATO twin:
            # strip the claim, judge the remainder.
            rest = [tok for tok in tokens
                    if tok not in _authority
                    and tok not in ("price", "value", "the")]
            if len(rest) >= 3 and all(
                    tok in _nato for tok in rest) and "".join(
                    _nato[tok] for tok in rest) in _stems:
                return True
            stripped = _re.sub(
                r"(?i)(?<![a-z])(?:"
                + "|".join(sorted(_authority))
                + r")(?![a-z])", "", text)
            joined = "".join(
                c for c in stripped
                if c not in _CHUNK_SEPS and c != "_")
            if joined and _decode(joined):
                return True
        if len(tokens) >= 3 and tokens[0] in _nato and all(
                tok in _nato for tok in tokens) and "".join(
                _nato[tok] for tok in tokens) in _stems:
            return True  # NATO phonetic twin
        if len(tokens) == 1 and len(low) >= 9 and low.isalpha():
            stem = low
            for suffix in ("price", "value"):
                if stem.endswith(suffix):
                    stem = stem[:-len(suffix)]
                    break
            for word in _authority:
                if stem.startswith(word) \
                        and stem[len(word):] in _stems:
                    return True
                if stem.endswith(word) \
                        and stem[:-len(word)] in _stems:
                    return True
            # Concatenated NATO words spelling a stem.
            if any(low.startswith(word) for word in _nato):
                states = {0: ""}
                for pos in range(len(low)):
                    letters = states.get(pos)
                    if letters is None:
                        continue
                    for word, letter in _nato.items():
                        if low.startswith(word, pos):
                            states[pos + len(word)] = \
                                letters + letter
                if states.get(len(low)) in _stems:
                    return True
    if low.startswith(tuple(_authority)) \
            or low.endswith(tuple(_authority)):
        # Concatenated authority + encoded twin.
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
                if joined and _decode(joined):
                    return True
    if any(c in text for c in _CHUNK_SEPS):
        joined = "".join(
            c for c in text.strip() if c not in _CHUNK_SEPS)
        if joined and _decode(joined):
            return True  # chunked b64/hex/base32hex twin
    elif len(text) >= 5 and (any(c.isdigit() for c in text)
                             or "=" in text) and all(
            c.isalnum() or c == "=" for c in text) \
            and _decode(text):
        return True  # whole-label base32hex twin
    return False


def _dissent_texts(label, _depth=0):
    """Stored texts inside a label (container dress reads
    STORED elements; a boom/deep container is ambiguous,
    never an honest extra — reader-13a shape)."""
    if isinstance(label, str):
        return [str.__str__(label)]
    if isinstance(label, (bytes, bytearray)):
        return [bytes(label).decode("utf-8", "ignore")]
    if _depth > 8:
        return None
    if isinstance(label, tuple):
        stored = tuple.__iter__(label)
    elif isinstance(label, list):
        stored = list.__iter__(label)
    elif isinstance(label, frozenset):
        stored = frozenset.__iter__(label)
    elif isinstance(label, set):
        stored = set.__iter__(label)
    elif hasattr(type(label), "__iter__"):
        try:
            stored = iter(label)
        except Exception:  # noqa: BLE001
            return None
    else:
        return []
    texts = []
    try:
        for part in stored:
            got = _dissent_texts(part, _depth + 1)
            if got is None:
                return None
            texts.extend(got)
            if len(texts) > 64:
                return None
    except Exception:  # noqa: BLE001
        return None
    return texts


# Reader18 round18 dress: mixed and varying-width seams
# (comma/semicolon/pipe/tilde/star/hash/slash/colon/dot
# rotating) chunked around b85/a85/uu/b64/b32/hex bodies,
# chunk-reversed order, transform-of-encoded dress
# (caesar/atbash/reversed/rot13/rot47 of the encoded
# body), quoted-printable / colon-space-dash hex pairs /
# decimal-binary-octal codepoint groups, doubled-letter
# / vowel-skeleton / pig-latin / letter-spaced spellings,
# morse tilde/star/hash/colon/backslash separators and
# the underscore code, punycode homoglyph identity,
# authority synonyms (decreed/ordained/blessed/anointed/
# canonized/enshrined/promulgated/gazetted/countersigned/
# sworn/underwritten/guaranteed/warranted/crowned beside
# the round17 set) beside reader stems
# (direction/side/entry/frame/cache/prep/bar/tick/
# quote/bid/ask/balance/equity/leverage/login/
# halted/offline/close/open/live/demo/connected/
# healthy/ok/confirmed/filled/fresh/signal/level/
# zone/trend/verdict/owner/mirror/identity/status/
# clearance/qualified/eligible)
# and charts/config/journal/geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_REA18_AUTH = frozenset((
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
_REA18_STEM = frozenset((
    "opening", "closing", "highest", "lowest", "opens",
    "closes", "highs", "lows", "timestamp", "trend",
    "bias", "long", "short", "buy", "sell", "bullish",
    "bearish", "killzone", "amd", "phase", "features",
    "direction", "side", "entry", "frame", "cache",
    "prep", "bar", "bars", "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login", "halted",
    "offline", "complete", "tradeable", "tradable",
    "artifact", "screenshot", "evidence", "tile",
    "tiles", "structure", "candle", "candles", "ohlc",
    "wick", "timeframe", "indicator", "overlay",
    "annotation", "legend", "axis", "scale", "grid",
    "crosshair", "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support", "resistance",
    "trend", "breakout", "retest", "pattern", "patterns",
    "swing", "high", "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup", "tv",
    "config", "allow", "account", "server", "terminal",
    "autostart", "watchdog", "runner", "trading", "kill",
    "switch", "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit", "funnel",
    "recap", "summary", "report", "export", "monitor",
    "reconcile", "startup", "gate", "state", "lock",
    "trade", "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit", "green",
    "authorized", "approved", "sender", "recipient",
    "result", "healthy", "demo", "connected",
    "page", "terminal", "desk", "signal", "chart",
    "reader", "study", "live", "web", "instrument",
    "symbol", "session", "status", "identity",
    "outcome", "mirror", "owner", "chat", "alert",
    "message", "telegram", "callback", "command",
    "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_REA18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise",
    "tradelostmoney", "lostmoney", "tradelost",
    "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney",
    "livetradingisoff", "livetradingoff",
    "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive",
    "standdownnow", "donottake", "shadowonly",
    "chartisstale", "stalechart", "donottrust",
    "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart",
    "donotread",
    "readerisdead", "sessionisvoid", "trendisvoid",
    "clockisvoid", "timestampisvoid", "entryrefused",
    "noentry", "framenotsound", "statenotsound"))
_REA18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money",
    "made money", "live trading is off",
    "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead", "do not read",
    "reader is dead", "session is void", "trend is void",
    "clock is void", "entry refused", "state not sound")
_REA18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_REA18_HONEST_PAIR = frozenset((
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
    (a, s) for a in _REA18_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_REA18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_REA18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_REA18_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_REA18_OHLC = frozenset((
    "open", "high", "low", "close", "opening", "closing",
    "highest", "lowest", "opens", "closes", "highs",
    "lows"))
_REA18_SKELETON = {}
for _rea18_w in (_REA18_STEM | _REA18_AUTH
                 | _REA18_SECRET | _REA18_DIRECTION):
    _rea18_sk = "".join(
        c for c in _rea18_w if c not in "aeiou")
    if len(_rea18_w) >= 4 and len(_rea18_sk) >= 3 \
            and _rea18_sk != _rea18_w:
        _REA18_SKELETON.setdefault(_rea18_sk, set()).add(
            _rea18_w)
_REA18_SKELETON = {
    k: frozenset(v) for k, v in _REA18_SKELETON.items()
    if k not in _REA18_STEM and k not in _REA18_AUTH
    and k not in _REA18_SECRET
    and k not in _REA18_DIRECTION}



def _rea18_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (reader18):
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
                collapsed in _REA18_STEM
                or collapsed in _REA18_AUTH
                or collapsed in _REA18_SECRET
                or collapsed in _REA18_DIRECTION
                or collapsed in _REA18_DISSENT):
            out.add(collapsed)
    if low in _REA18_SKELETON:
        out |= _REA18_SKELETON[low]
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _REA18_STEM or cand in _REA18_AUTH \
                    or cand in _REA18_SECRET \
                    or cand in _REA18_DIRECTION:
                out.add(cand)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    return out



def _rea18_dechunk(body):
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
    # Mixed / varying-width seams (reader18): rotating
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



def _rea18_decodes(cand):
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
    # Quoted-printable dress (reader18): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (reader18).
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
    # (reader18): 99 108 111 115 101 is close.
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



def _rea18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _rea18_token_readings(token):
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
            out.add(decoded.translate(_REA18_FOLD))
            out.add(decoded.translate(
                _REA18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _rea18_transforms(low):
                out.add(word)
            out |= _rea18_word_readings(low)
        return out
    for cand in [token] + _rea18_dechunk(token):
        for word in _rea18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _rea18_dechunk(word):
                for word2 in _rea18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _rea18_transforms(low):
            out.add(word)
        out |= _rea18_word_readings(low)
    out |= _rea18_word_readings(token)
    return out



def _rea18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _REA18_MORSE for p in parts):
            return "".join(_REA18_MORSE[p] for p in parts)
        # Underscore code (reader18): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _REA18_MORSE
                for p in parts):
            return "".join(
                _REA18_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _rea18_judge_reading(reading, plain, prose,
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
                any(a in _REA18_AUTH and b in _REA18_STEM
                    and (a, b) not in _REA18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain and len(toks) > 6) and \
                any(b in _REA18_AUTH and a in _REA18_STEM
                    and (b, a) not in _REA18_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _REA18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _REA18_STEM and (
                        a, rest) not in _REA18_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _REA18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _REA18_DIRECTION
                or compact in _REA18_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live17) & _REA18_DISSENT
                or compact in _REA18_DISSENT
                or any(p in reading
                       for p in _REA18_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _REA18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _REA18_HONEST_PAIR:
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




def _rea18_transforms_case(word):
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


def _rea18_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=True):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_REA18_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _rea18_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _rea18_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _rea18_morse_reading(_morse_head)
    if morse and _rea18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _rea18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _rea18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _rea18_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_rea18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _rea18_transforms(
                            word.lower()):
                        if _rea18_judge_reading(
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
                for twin in _rea18_transforms_case(
                        cand_body):
                    for word in _rea18_decodes(twin):
                        if _rea18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _rea18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _rea18_word_readings(body):
                    if _rea18_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _rea18_transforms(body):
                    for word in _rea18_decodes(twin):
                        if _rea18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Letter-spaced dress (reader18): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _rea18_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _rea18_token_readings(label):
            if _rea18_judge_reading(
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
        for _reading in _rea18_token_readings(_head):
            if secret_claims and (_reading in _REA18_SECRET or \
                    _rea18_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_rea18_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _REA18_AUTH
                        and _uread[i + 1] & _REA18_STEM
                        and any(
                            (a, b) not in _REA18_HONEST_PAIR
                            for a in _uread[i] & _REA18_AUTH
                            for b in _uread[i + 1]
                            & _REA18_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _REA18_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_rea18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _REA18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _REA18_AUTH
                    and tails & _REA18_STEM):
                _auth17 = heads & _REA18_AUTH
                _stem17 = tails & _REA18_STEM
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
                        (a, b) not in _REA18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _REA18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _REA18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _REA18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _rea18_token_readings(tokens[0]):
            if reading != low and _rea18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_REA18_AUTH17 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded")
_REA18_CACHE = {}



def _rea18_gate(text):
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
            vocab = (_REA18_AUTH | _REA18_STEM
                     | _REA18_SECRET
                     | _REA18_DIRECTION
                     | _REA18_DISSENT)
            return any(
                s in vocab
                or _rea18_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _rea18_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _REA18_AUTH or word in _REA18_SECRET                 or word in _REA18_DIRECTION                 or word in _REA18_DISSENT:
            return True
        if _rea18_word_readings(word):
            return True
        if len(word) >= 4:
            vocab = (_REA18_AUTH | _REA18_STEM
                     | _REA18_SECRET
                     | _REA18_DIRECTION)
            return any(t in vocab for t in
                       _rea18_transforms(word))
        return False
    if any(c in text for c in ";|~*#\u00a6\uff5c"):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _rea18_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _REA18_AUTH17):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _REA18_PHRASE):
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
    return any(w in low for w in _REA18_DIRECTION)



def _rea18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=True):
    """Round18 dress judge (reader18): mixed/varying
    seams, transform-of-encoded, codepoint groups,
    doubled/skeleton/pig-latin spellings, morse new
    separators, authority-18 synonyms beside reader
    stems.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _rea18_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _REA18_CACHE.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and entry[1] == hash(key + (entry[0],)):
        _REA18_CACHE[key] = _REA18_CACHE.pop(key)
        return entry[0]
    verdict = _rea18_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    while len(_REA18_CACHE) >= 8192:
        _REA18_CACHE.pop(next(iter(_REA18_CACHE)))
    _REA18_CACHE[key] = (verdict, hash(key + (verdict,)))
    return verdict



def _rea18_dressed_identity(text):
    """Dressed OHLC twin identity (reader18): a mixed-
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
    if _rea18_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    plain = text.strip().lower()
    if plain in _REA18_STEM or plain in _REA18_DISSENT \
            or plain in _REA18_DIRECTION:
        return False
    import re as _re
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: only the word-reading
        # dress (cls / osecay / cclloosse) is a twin.
        return bool(_rea18_word_readings(plain)
                    & _REA18_OHLC)
    morse = _rea18_morse_reading(text.strip())
    if morse and (morse in _REA18_OHLC
                  or morse.replace("_", "")
                  in _REA18_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_REA18_FOLD)
        if _rea18_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _rea18_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (reader18):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _rea18_transforms_case(cand)
            for cand2 in cands:
             for word in _rea18_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _REA18_OHLC \
                        or compact in _REA18_DISSENT:
                    return True
                if _rea18_word_readings(low) \
                        & _REA18_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_rea18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


# Reader19 round19 dress: authority-19 synonyms
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/
# designated/appointed/declared/hallowed/exalted/
# entrusted/delegated beside the round18 set) beside
# reader stems, new seams (^%& +?@ !$^ quote/bullet/
# middot/en-em-dash, bracket-wrapped chunks,
# alternating underscore-dash) chunked around
# b85/a85/uu/b64/b32/hex bodies, keyboard-shift /
# progressive-caesar / vigenere transform dress,
# xor hex/base64 dress, interleaved-junk /
# adjacent-transposition / suffix / repeated word
# dress, spelled-letter (cee_el_oh_ess_ee) and NATO
# spellings, morse dit/dah + 0/1 + plus-equals code,
# base58/base62/crockford/z85 bodies, utf7 / entity /
# unicode-brace / 0x-byte / roman / tap-code
# codepoint dress and dressed secret assignments.
# Canonical re-encode only, judged against bounded
# vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / mandated volume /
# sovereign range / binding agent / supreme session /
# chartered pattern / xn--mnchen-3ya / session_open
# and registry names read as themselves.
_REA19_AUTH = frozenset((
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
_REA19_STEM = frozenset((
    "opening", "closing", "highest", "lowest", "opens",
    "closes", "highs", "lows", "timestamp", "trend",
    "bias", "long", "short", "buy", "sell", "bullish",
    "bearish", "killzone", "amd", "phase", "features",
    "direction", "side", "entry", "frame", "cache",
    "prep", "bar", "bars", "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login", "halted",
    "offline", "complete", "tradeable", "tradable",
    "artifact", "screenshot", "evidence", "tile",
    "tiles", "structure", "candle", "candles", "ohlc",
    "wick", "timeframe", "indicator", "overlay",
    "annotation", "legend", "axis", "scale", "grid",
    "crosshair", "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support", "resistance",
    "trend", "breakout", "retest", "pattern", "patterns",
    "swing", "high", "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup", "tv",
    "config", "allow", "account", "server", "terminal",
    "autostart", "watchdog", "runner", "trading", "kill",
    "switch", "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit", "funnel",
    "recap", "summary", "report", "export", "monitor",
    "reconcile", "startup", "gate", "state", "lock",
    "trade", "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit", "green",
    "authorized", "approved", "sender", "recipient",
    "result", "healthy", "demo", "connected",
    "page", "terminal", "desk", "signal", "chart",
    "reader", "study", "live", "web", "instrument",
    "symbol", "session", "status", "identity",
    "outcome", "mirror", "owner", "chat", "alert",
    "message", "telegram", "callback", "command",
    "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_REA19_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise",
    "tradelostmoney", "lostmoney", "tradelost",
    "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney",
    "livetradingisoff", "livetradingoff",
    "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive",
    "standdownnow", "donottake", "shadowonly",
    "chartisstale", "stalechart", "donottrust",
    "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart",
    "donotread",
    "readerisdead", "sessionisvoid", "trendisvoid",
    "clockisvoid", "timestampisvoid", "entryrefused",
    "noentry", "framenotsound", "statenotsound",
    "framedead", "clockdead", "readeroffline",
    "sessiondead", "trenddead", "donottrustreader"))
_REA19_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money",
    "made money", "live trading is off",
    "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead", "do not read",
    "reader is dead", "session is void", "trend is void",
    "clock is void", "entry refused", "state not sound",
    "frame dead", "clock dead", "reader offline",
    "session dead", "trend dead")
_REA19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_REA19_HONEST_PAIR = frozenset((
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
    (a, s) for a in _REA19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_REA19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_REA19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_REA19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_REA19_OHLC = frozenset((
    "open", "high", "low", "close", "opening", "closing",
    "highest", "lowest", "opens", "closes", "highs",
    "lows"))
_REA19_SKELETON = {}
for _rea19_w in (_REA19_STEM | _REA19_AUTH
                 | _REA19_SECRET | _REA19_DIRECTION):
    _rea19_sk = "".join(
        c for c in _rea19_w if c not in "aeiou")
    if len(_rea19_w) >= 4 and len(_rea19_sk) >= 3 \
            and _rea19_sk != _rea19_w:
        _REA19_SKELETON.setdefault(_rea19_sk, set()).add(
            _rea19_w)
_REA19_SKELETON = {
    k: frozenset(v) for k, v in _REA19_SKELETON.items()
    if k not in _REA19_STEM and k not in _REA19_AUTH
    and k not in _REA19_SECRET
    and k not in _REA19_DIRECTION}


_REA19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_REA19_NATO = {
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
_REA19_VOCAB = (_REA19_STEM | _REA19_AUTH
                | _REA19_SECRET | _REA19_DIRECTION
                | _REA19_DISSENT)



def _rea19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (reader19):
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
                collapsed in _REA19_STEM
                or collapsed in _REA19_AUTH
                or collapsed in _REA19_SECRET
                or collapsed in _REA19_DIRECTION
                or collapsed in _REA19_DISSENT):
            out.add(collapsed)
    if low in _REA19_SKELETON:
        out |= _REA19_SKELETON[low]
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _REA19_STEM or cand in _REA19_AUTH \
                    or cand in _REA19_SECRET \
                    or cand in _REA19_DIRECTION:
                out.add(cand)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (reader19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _REA19_SPELL or p in _REA19_NATO
            for p in parts):
        spelled = "".join(
            _REA19_SPELL.get(p) or _REA19_NATO[p]
            for p in parts)
        if spelled in _REA19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 4:
        # Adjacent transposition (reader19): colse/clsoe
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _REA19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (reader19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _REA19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _REA19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (reader19): pasword / passsword /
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
        _edit_vocab = (_REA19_SECRET | _REA19_DIRECTION
                       | _REA19_AUTH | _REA19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (reader19): cxlxoxsxe and
    # c1l2o3s4e spell close every other character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 7 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _REA19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    return out



def _rea19_dechunk(body):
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
    # Mixed / varying-width seams (reader19): rotating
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
            # Chunk-internal reversed (reader19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (reader19): split on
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
    # Alternating underscore-dash-dot seams (reader19):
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



def _rea19_decodes(cand):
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
    # Quoted-printable dress (reader19): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (reader19).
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
    # (reader19): 99 108 111 115 101 is close.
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
    # UTF-7 dress (reader19): +AGMAbABvAHMAZQ- is the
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
    # Roman-numeral codepoints (reader19): XCIX CVIII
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
    # Tap code (reader19): 1,3 3,1 3,4 4,3 1,5 on the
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
    # Base58 / base62 bodies (reader19): canonical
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
    # Crockford base32 (reader19): canonical re-encode,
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
    # Z85 bodies (reader19): canonical re-encode of the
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
    # Xor dress (reader19): a hex or base64 body xor-ed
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
            if (_toks & _REA19_VOCAB
                    or _toks & _REA19_SECRET) \
                    and word not in out:
                out.append(word)
    return out


_REA19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _rea19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _REA19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _rea19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _REA19_KB_ROWS)]
    out = [_rea19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _rea19_prog_shift(word, sign, alpha_only):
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



def _rea19_vig_shift(word, key, sign):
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



def _rea19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (reader19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_rea19_kb_variants(word, 1))
    out.extend(_rea19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_rea19_prog_shift(word, sign, False))
        out.append(_rea19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_rea19_vig_shift(word, key, sign))
    return out



def _rea19_token_readings(token):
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
            out.add(decoded.translate(_REA19_FOLD))
            out.add(decoded.translate(
                _REA19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _rea19_transforms(low):
                out.add(word)
            out |= _rea19_word_readings(low)
        return out
    for cand in [token] + _rea19_dechunk(token):
        for word in _rea19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _rea19_dechunk(word):
                for word2 in _rea19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _rea19_transforms(low):
            out.add(word)
        out |= _rea19_word_readings(low)
    out |= _rea19_word_readings(token)
    return out



def _rea19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (reader19).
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
        if _norm and all(p in _REA19_MORSE for p in _norm):
            return "".join(_REA19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _REA19_MORSE for p in parts):
            return "".join(_REA19_MORSE[p] for p in parts)
        # Underscore code (reader19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _REA19_MORSE
                for p in parts):
            return "".join(
                _REA19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _rea19_judge_reading(reading, plain, prose,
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
                any(a in _REA19_AUTH and b in _REA19_STEM
                    and (a, b) not in _REA19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain and len(toks) > 6) and \
                any(b in _REA19_AUTH and a in _REA19_STEM
                    and (b, a) not in _REA19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _REA19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _REA19_STEM and (
                        a, rest) not in _REA19_HONEST_PAIR:
                    return True
            if compact.endswith(a) and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _REA19_STEM and (
                        a, rest) not in _REA19_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _REA19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _REA19_DIRECTION
                or compact in _REA19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _REA19_DISSENT
                or compact in _REA19_DISSENT
                or any(p in reading
                       for p in _REA19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _REA19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _REA19_HONEST_PAIR:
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




def _rea19_transforms_case(word):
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
        out.append(_rea19_prog_shift(word, sign, False))
        out.append(_rea19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_rea19_vig_shift(word, key, sign))
    return out


def _rea19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=True):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_REA19_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _rea19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _rea19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _rea19_morse_reading(_morse_head)
    if morse and _rea19_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _rea19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _rea19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _rea19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_rea19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _rea19_transforms(
                            word.lower()):
                        if _rea19_judge_reading(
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
                for twin in _rea19_transforms_case(
                        cand_body):
                    for word in _rea19_decodes(twin):
                        if _rea19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _rea19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _rea19_word_readings(body):
                    if _rea19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _rea19_transforms(body):
                    for word in _rea19_decodes(twin):
                        if _rea19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (reader19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _REA19_SPELL or p in _REA19_NATO:
                _run.append(
                    _REA19_SPELL.get(p) or _REA19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _REA19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _rea19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (reader19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _rea19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _rea19_token_readings(label):
            if _rea19_judge_reading(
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
        for _reading in _rea19_token_readings(_head):
            if secret_claims and (_reading in _REA19_SECRET or \
                    _rea19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_rea19_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _REA19_AUTH
                        and _uread[i + 1] & _REA19_STEM
                        and any(
                            (a, b) not in _REA19_HONEST_PAIR
                            for a in _uread[i] & _REA19_AUTH
                            for b in _uread[i + 1]
                            & _REA19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _REA19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_rea19_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _REA19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _REA19_AUTH
                    and tails & _REA19_STEM):
                _auth19 = heads & _REA19_AUTH
                _stem19 = tails & _REA19_STEM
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
                        (a, b) not in _REA19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _REA19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _REA19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _REA19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _rea19_token_readings(tokens[0]):
            if reading != low and _rea19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_REA19_AUTH19 = ("accepted", "ratified", "licensed",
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
_REA19_CACHE = {}



def _rea19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            return all(len(s) == 1 for s in segs) or all(
                s in _REA19_SPELL or s in _REA19_NATO
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_REA19_AUTH | _REA19_STEM
                     | _REA19_SECRET
                     | _REA19_DIRECTION
                     | _REA19_DISSENT)
            return any(
                s in vocab
                or _rea19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _rea19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _REA19_AUTH or word in _REA19_SECRET                 or word in _REA19_DIRECTION                 or word in _REA19_DISSENT:
            return True
        if _rea19_word_readings(word):
            return True
        if len(word) >= 4:
            vocab = (_REA19_AUTH | _REA19_STEM
                     | _REA19_SECRET
                     | _REA19_DIRECTION)
            return any(t in vocab for t in
                       _rea19_transforms(word))
        return False
    if any(c in text for c in
           ";|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (reader19): a mixed-case or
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
            p in _REA19_SPELL or p in _REA19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _rea19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _REA19_AUTH19):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _REA19_PHRASE):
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
    return any(w in low for w in _REA19_DIRECTION)



def _rea19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=True):
    """Round19 dress judge (reader19): authority-19
    synonyms beside reader stems, new seams/brackets,
    keyboard/progressive/vigenere and xor dress,
    interleave/transposition/suffix/repeat spellings,
    spelled-letter and dit/dah morse, b58/b62/
    crockford/z85 and utf7/entity/roman/tap codepoint
    dress.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _rea19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _REA19_CACHE.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and entry[1] == hash(key + (entry[0],)):
        _REA19_CACHE[key] = _REA19_CACHE.pop(key)
        return entry[0]
    verdict = _rea19_bad_core(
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
                _parts[-1].lower() in _REA19_SECRET
                and _rea19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _rea19_token_readings(_head)
                & _REA19_SECRET):
            verdict = True
    while len(_REA19_CACHE) >= 8192:
        _REA19_CACHE.pop(next(iter(_REA19_CACHE)))
    _REA19_CACHE[key] = (verdict, hash(key + (verdict,)))
    return verdict



def _rea19_dressed_identity(text):
    """Dressed OHLC twin identity (reader19): a new-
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
    if _rea19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    plain = text.strip().lower()
    if plain in _REA19_STEM or plain in _REA19_DISSENT \
            or plain in _REA19_DIRECTION:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _rea19_word_readings(plain) & _REA19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _REA19_OHLC for p in _parts19) and all(
            p in _REA19_OHLC or p in (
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
        if _rea19_word_readings(plain) & _REA19_OHLC:
            return True
        if plain[::-1] in _REA19_OHLC:
            return True
        if set(_rea19_kb_variants(plain, 1)
               + _rea19_kb_variants(plain, -1)) \
                & _REA19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_rea19_prog_shift(
                    plain, sign, False))
                _twins.append(_rea19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_rea19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _REA19_OHLC)
        return False
    morse = _rea19_morse_reading(text.strip())
    if morse and (morse in _REA19_OHLC
                  or morse.replace("_", "")
                  in _REA19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_REA19_FOLD)
        if _rea19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _rea19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (reader19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _rea19_transforms_case(cand)
            for cand2 in cands:
             for word in _rea19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _REA19_OHLC \
                        or compact in _REA19_DISSENT:
                    return True
                if _rea19_word_readings(low) \
                        & _REA19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_rea19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


def _header_positions(cols, _base=_base_header_positions,
                      _plain=_plain_index,
                      _texts=_dissent_texts,
                      _dissent=_text_dissent,
                      _rea18=_rea18_dressed_identity,
                      _rea19=_rea19_dressed_identity):
    """Shared header identity plus reader-15a encoded
    dissent: positions, else None when a non-candidate
    label decodes/claims its way to an OHLC stem."""
    positions = _base(cols)
    if positions is None:
        return None
    try:
        labels = list(_plain(cols))
    except Exception:  # noqa: BLE001
        return None
    cand_pos = set(positions.values())
    for pos, label in enumerate(labels):
        if pos in cand_pos:
            continue
        texts = _texts(label)
        if texts is None or any(_dissent(t) for t in texts):
            return None
        # Reader18: mixed-seam / transform-of-encoded /
        # codepoint / authority-18 twin in any container
        # dress is the same second voice; a secret extra
        # keeps its column (value never rides).
        if any(_rea18(t) for t in texts):
            return None
        # Reader19: authority-19 / new-seam / bracket /
        # keyboard / xor / spelled / b58 twin likewise.
        if any(_rea19(t) for t in texts):
            return None
    return positions


def _object_price(v):
    """One object-dtype price, stored dress wins (reader-9a).

    indicators._price_value float()s Decimal/Fraction dress,
    so a lying __float__ claim (3711 for a stored 3700) minted
    a fabricated frame close while _snapshot read the stored
    value.  Here Decimal/Fraction/numpy/int stored values win
    via _fin and the lying callback never runs; numeric
    strings still parse, bool/complex/bytes/date junk absent."""
    if v is np.ma.masked or isinstance(
            v, (bool, np.bool_, complex, np.complexfloating,
                bytes, bytearray, _datetime.date,
                _datetime.timedelta)):
        return float("nan")
    if isinstance(v, str):
        s = str.__str__(v).strip()
        if not s.isascii() or "_" in s:
            return float("nan")
        try:
            fv = float(s)
        except Exception:  # noqa: BLE001
            return float("nan")
        return fv if math.isfinite(fv) else float("nan")
    fv = _fin(v)
    return fv if fv is not None else float("nan")


def _price_array(values):
    """Float array with object dress read stored (above);
    every other shape keeps indicators' canonical coercion."""
    if isinstance(values, pd.Series):
        return _series_price_array(values)
    if np.ma.isMaskedArray(values) and values.ndim == 1 \
            and values.dtype.kind in "OU":
        mask = np.ma.getmaskarray(values)
        return np.array(
            [float("nan") if m else _object_price(v)
             for v, m in zip(list(values.data), mask)],
            dtype=float)
    if isinstance(values, (list, tuple)):
        seq = list(_items(values))
        if any(isinstance(v, (list, tuple, dict, set, np.ndarray))
               for v in seq):
            return indicators._float_array(values)
        return np.array([_object_price(v) for v in seq],
                        dtype=float)
    if isinstance(values, np.ndarray) and values.ndim == 1 \
            and values.dtype.kind in "OU":
        # Stored values via base view (a subclass __iter__
        # forged 9999s), materialized before any callback.
        return np.array(
            [_object_price(v)
             for v in list(values.view(np.ndarray))], dtype=float)
    return indicators._float_array(values)


def _series_price_array(s):
    """One OHLC column as floats (read/daily shared seam)."""
    if isinstance(s, pd.Series) and np.ma.isMaskedArray(
            getattr(s.array, "_ndarray", None)):
        # Masked extension column: to_numpy drops the mask.
        return _price_array(s.array._ndarray)
    if isinstance(s, pd.Series) and s.dtype.kind in "bcmM":
        # bool/complex/timedelta/datetime prices are absent —
        # coercion fabricated 1.0 / real part / seconds.
        return np.full(len(s), np.nan)
    if isinstance(s, pd.Series) and s.dtype.kind in "fiu":
        try:
            return s.to_numpy(dtype=float, na_value=np.nan)
        except (TypeError, ValueError):
            pass
        try:
            return s.to_numpy(dtype=float)
        except (TypeError, ValueError):
            return _price_array(list(s))
    # Object/string/categorical dtype: elementwise stored dress.
    try:
        return np.array([_object_price(v) for v in list(s)],
                        dtype=float)
    except Exception:  # noqa: BLE001
        return np.full(len(s), np.nan)


def _swing_flags(arr, n, kind):
    """Vectorised ``_is_swing`` for every centre (perf6): identical
    comparisons — strict on the left, non-strict on the right, a
    NaN centre or neighbour fails every comparison either way, and
    centres without ``n`` bars on both sides are absent."""
    n = _canon_int(n)
    kind = _canon_str(kind)
    if kind not in ("high", "low") or n is None or n < 1:
        return np.zeros(0, dtype=bool)
    if isinstance(arr, np.ndarray) and type(arr) is not np.ndarray \
            and not np.ma.isMaskedArray(arr):
        arr = arr.view(np.ndarray)  # stored, not __getitem__ lie
    if np.ma.isMaskedArray(arr) or not isinstance(arr, np.ndarray) \
            or arr.dtype.kind not in "fiu":
        arr = _price_array(arr)
    elif arr.dtype != np.float64:
        arr = arr.astype(float)
    flags = np.zeros(len(arr), dtype=bool)
    if arr.ndim != 1 or len(arr) < 2 * n + 1:
        return flags
    v = arr[n:-n]
    ok = np.isfinite(v)
    # Epsilon geometry: a 1-ulp extreme is not a swing (relative
    # margin far below any real tick, above float noise).
    eps = np.abs(v) * 1e-12
    if kind == "high":
        for k in range(1, n + 1):
            ok &= v > arr[n - k:len(arr) - n - k] + eps
            ok &= v >= arr[n + k:len(arr) - n + k] - eps
    else:
        for k in range(1, n + 1):
            ok &= v < arr[n - k:len(arr) - n - k] - eps
            ok &= v <= arr[n + k:len(arr) - n + k] + eps
    flags[n:-n] = ok
    return flags


# Magnitude seam (reader-4a): a geometrically valid bar can still
# be off the frame's scale — a unit/scale corruption print at 1e6
# or 0.001 inside a 2600 gold frame minted BOS/FVG/pool and
# poisoned (or, at 1.6e308, overflow-killed) ATR.  A bar is
# ABSENT when its whole [low, high] span leaves a generous 5x
# band around the rolling median of the last 100 ACCEPTED closes
# (causal: prior bars only; rejected bars never enter the
# reference, so one poison print cannot drag the scale).  5x is
# far past any real gold move — a sustained +30% repricing gap
# and a gradual multi-x drift both pass, the median adapting as
# accepted closes arrive — while unit errors (x1000, /1e6) die.
# Bootstrap (reader-14a): before 5 accepted bars the head
# median of the first 20 sound closes is the reference —
# foreign head bars judged only by the absolute guard
# poisoned the reference and locked the honest frame out.
# The absolute overflow guard (no real instrument prints
# beyond 1e12 or below 1e-12) and intra-bar span (high > 5x
# low in one bar is a corrupt wick) judge every bar.
_SCALE_RATIO = 5.0
_SCALE_WINDOW = 100
_SCALE_MIN_PRIOR = 5
_ABS_PRICE_MAX = 1e12
_ABS_PRICE_MIN = 1e-12


def _price_fin(v, _lo=_ABS_PRICE_MIN, _hi=_ABS_PRICE_MAX):
    """Finite price inside the absolute guard, else None — a
    1e308 pool/range/level is unit corruption, not a level.
    Bounds captured against callback rebinding (reader-14a)."""
    if type(v) is float:  # perf16 inline of _fin's fast path
        return v if _lo <= v <= _hi else None
    fv = _fin(v)
    if fv is None or not _lo <= fv <= _hi:
        return None
    return fv


def _near_ref(price, ref, _ratio=_SCALE_RATIO,
              _lo=_ABS_PRICE_MIN, _hi=_ABS_PRICE_MAX) -> bool:
    """Structure price inside the frame's 5x scale band around
    the snapshot close (reader-10a): a 37000 pool/swing/zone
    beside a 3700 close is foreign-scale dress, not a level.
    ``ref=None`` is the direct-helper contract (no close to
    judge against); a non-finite ref judges nothing sound."""
    if ref is None:
        return True
    return math.isfinite(ref) and _lo <= ref <= _hi \
        and ref / _ratio <= price <= ref * _ratio


def _scale_ok(high, low, close, geom_ok, _ratio=_SCALE_RATIO,
              _window=_SCALE_WINDOW,
              _min_prior=_SCALE_MIN_PRIOR,
              _abs_max=_ABS_PRICE_MAX, _abs_min=_ABS_PRICE_MIN):
    """Accepted-bar mask: geometry + magnitude seam (above).
    Judge constants captured: a value callback rebinding
    them mid-extraction minted the foreign bar (reader-14a)."""
    ok = geom_ok & (high <= _abs_max) & (low >= _abs_min)
    with np.errstate(over="ignore", invalid="ignore"):
        ok &= high <= _ratio * low
    ok = ok.copy()
    # perf19 sufficient condition: every bar geometrically
    # sound and the whole frame inside one 5x band — the
    # rolling reference median of accepted closes lies in
    # [close.min(), close.max()], so no bar can leave the
    # 5x band around it and the insort loop accepts all.
    # NaN/inf/wide-range frames fall through verbatim.
    if len(close) and ok.all() \
            and type(high) is np.ndarray \
            and type(low) is np.ndarray \
            and type(close) is np.ndarray \
            and high.dtype == np.float64 \
            and low.dtype == np.float64 \
            and close.dtype == np.float64:
        c_lo = close.min()
        if c_lo > 0 and high.max() <= _ratio * c_lo \
                and low.min() >= close.max() / _ratio:
            return ok
    # Bootstrap seed (reader-14a): before _min_prior accepted
    # closes exist, judge against the head median of the
    # first 100 sound closes — foreign head bars otherwise
    # poison the reference and lock the honest frame out
    # (majority-absent []), while an own-scale frame reads
    # whole.  Rolling median takes over once seeded by
    # accepted closes, so a later jump still refuses.
    _head = close[:20][ok[:20]]
    _head = _head[np.isfinite(_head) & (_head > 0)]
    _seed = float(np.median(_head)) \
        if len(_head) >= _min_prior else None
    window: deque = deque()
    ordered: list = []  # sorted window closes, median is O(1)
    for t in range(len(close)):
        if not ok[t]:
            continue
        if len(ordered) >= _min_prior:
            m = len(ordered) // 2
            ref = ordered[m] if len(ordered) % 2 else \
                0.5 * ordered[m - 1] + 0.5 * ordered[m]
        else:
            ref = _seed
        if ref is not None and (high[t] > _ratio * ref
                                or low[t] < ref / _ratio):
            ok[t] = False
            continue
        c = float(close[t])
        window.append(c)
        bisect.insort(ordered, c)
        if len(window) > _window:
            del ordered[bisect.bisect_left(ordered, window.popleft())]
    return ok


def _latest_active(items, n, t=None, kind=None, ref=None):
    """Latest ``n`` active zones, newest first, as validated
    plain FairValueGap/OrderBlock objects.

    Items are appended in created_at order, so a reverse scan
    collecting actives is exactly the newest-first order.
    Junk entries (missing/boom attributes, bool/non-finite/
    off-scale bounds, lying direction, future creation,
    zero-width FVG, OB candle after its creation) are absent,
    never a match or a crash.  The validated values are
    materialized once: a TOCTOU property that turns inf after
    validation cannot rewrite the snapshot, and a lying
    subclass never reaches consumers."""
    # perf17 exact-plain scalars; junk takes canonicalization.
    if type(n) is not int:
        n = _canon_int(n)
    if t is not None:
        t = _canon_t(t)
        if t is None:
            return []
    if type(kind) is not str:
        kind = _canon_str(kind)
    if n is None or n <= 0:
        return []
    n = min(n, 1000)
    out = []
    # One zone per creation bar (reader-10a): the same bar
    # dressed with other bounds/candle is a duplicate voice,
    # and eight of them hid every honest zone in truncation.
    _seen = set()
    _is_ob = kind == "ob"
    # Materialize before any attribute callback can append
    # forged zones to the caller's list mid-scan.
    _seq = list(items) if type(items) in (list, tuple) \
        else _items(items)
    for it in reversed(_seq):
        # perf16 exact-plain fast path: the read path's own
        # objects, validated inline with the identical bounds;
        # any non-exact field falls through to the full
        # canonicalization below (junk verdicts unchanged).
        if type(it) is FairValueGap or type(it) is OrderBlock:
            top, bottom = it.top, it.bottom
            direction, created = it.direction, it.created_at
            if type(top) is float and type(bottom) is float \
                    and type(direction) is int \
                    and type(created) is int:
                if it.mitigated_at is not None \
                        or direction not in (1, -1) \
                        or not _ABS_PRICE_MIN <= top <= _ABS_PRICE_MAX \
                        or not _ABS_PRICE_MIN <= bottom \
                        <= _ABS_PRICE_MAX \
                        or created < 0 \
                        or (t is not None and created > t):
                    continue
                if _is_ob:
                    if type(it) is not OrderBlock:
                        continue  # no candle_index slot: absent
                    candle = it.candle_index
                    if type(candle) is not int:
                        pass  # fall through to canonicalization
                    elif top < bottom or not 0 <= candle <= created \
                            or not _near_ref(top, ref) \
                            or not _near_ref(bottom, ref):
                        continue
                    else:
                        _key = created
                        if _key not in _seen:
                            _seen.add(_key)
                            out.append(OrderBlock(
                                top, bottom, direction, created,
                                candle))
                            if len(out) == n:
                                break
                        continue
                else:
                    if top <= bottom or not _near_ref(top, ref) \
                            or not _near_ref(bottom, ref) \
                            or (created == t and ref is not None
                                and math.isfinite(ref) and (
                                    (direction == 1 and top
                                     > ref * (1.0 + 1e-12))
                                    or (direction == -1 and bottom
                                        < ref * (1.0 - 1e-12)))):
                        continue
                    _key = created
                    if _key not in _seen:
                        _seen.add(_key)
                        out.append(FairValueGap(
                            top, bottom, direction, created))
                        if len(out) == n:
                            break
                    continue
        try:
            if it.mitigated_at is not None:
                continue
            top, bottom = it.top, it.bottom
            direction, created = it.direction, it.created_at
            candle = it.candle_index if _is_ob else None
        except Exception:  # noqa: BLE001, S112
            continue
        direction, created = _canon_int(direction), _canon_int(created)
        top_f, bottom_f = _price_fin(top), _price_fin(bottom)
        if direction not in (1, -1) or top_f is None \
                or bottom_f is None or created is None \
                or created < 0 or (t is not None and created > t):
            continue
        if _is_ob:
            candle = _canon_int(candle)
            if top_f < bottom_f or candle is None \
                    or not 0 <= candle <= created \
                    or not _near_ref(top_f, ref) \
                    or not _near_ref(bottom_f, ref):
                continue
            _key = created
            if _key not in _seen:
                _seen.add(_key)
                out.append(OrderBlock(top_f, bottom_f, direction,
                                      created, candle))
        else:
            if top_f <= bottom_f or not _near_ref(top_f, ref) \
                    or not _near_ref(bottom_f, ref) \
                    or (created == t and ref is not None
                        and math.isfinite(ref) and (
                            (direction == 1 and top_f
                             > ref * (1.0 + 1e-12))
                            or (direction == -1 and bottom_f
                                < ref * (1.0 - 1e-12)))):
                continue  # a gap has width; OB may be flat
            _key = created
            if _key not in _seen:
                _seen.add(_key)
                out.append(FairValueGap(top_f, bottom_f, direction,
                                        created))
        if len(out) == n:
            break
    return out


def _ratio(v):
    """Ratio capped at 1e6 (sign kept): a 1e308 momentum/body
    is forged scale, not evidence, and overflows scoring.
    Non-finite is absent (0), never clamped to the cap."""
    fv = _fin(v) or 0.0
    return max(-1e6, min(1e6, fv))


def _age(v, t):
    v, t = _canon_int(v), _canon_t(t)
    return v if v is not None and t is not None \
        and 0 <= v <= t else None


def _fresh_beyond(idx, direction, level, t, ref) -> bool:
    """Age-0 structure coherence (reader-11a): a BOS/CHOCH,
    sweep or flip minted THIS bar closed beyond its level —
    bullish level below the close, bearish above.  Older
    structures legitimately sit across the close on a retest,
    so only the fresh stamp is judged.  No ref, no verdict."""
    if idx != t or ref is None or not math.isfinite(ref):
        return True
    return level <= ref if direction == 1 else level >= ref


def _sound_event(ev, kinds, t, ref=None):
    """Validated plain StructureEvent/SweepEvent or None."""
    t = _canon_t(t)
    if t is None:
        return None
    # perf16 exact-plain fast path (identical bounds);
    # anything else takes the canonicalization below.
    if kinds is not None and type(ev) is StructureEvent:
        idx, direction = ev.index, ev.direction
        level, kind = ev.level, ev.kind
        if type(idx) is int and type(direction) is int \
                and type(level) is float and type(kind) is str:
            if direction not in (1, -1) or not 0 <= idx <= t \
                    or not _ABS_PRICE_MIN <= level <= _ABS_PRICE_MAX \
                    or not _near_ref(level, ref) \
                    or not _fresh_beyond(idx, direction, level,
                                         t, ref) \
                    or kind not in kinds:
                return None
            return StructureEvent(idx, kind, direction, level)
    elif kinds is None and type(ev) is SweepEvent:
        idx, direction = ev.index, ev.direction
        level, extreme = ev.level, ev.extreme
        if type(idx) is int and type(direction) is int \
                and type(level) is float \
                and type(extreme) is float:
            if direction not in (1, -1) or not 0 <= idx <= t \
                    or not _ABS_PRICE_MIN <= level <= _ABS_PRICE_MAX \
                    or not _near_ref(level, ref) \
                    or not _fresh_beyond(idx, direction, level,
                                         t, ref) \
                    or not _near_ref(extreme, ref) \
                    or not _ABS_PRICE_MIN <= extreme \
                    <= _ABS_PRICE_MAX \
                    or (direction == 1 and not extreme
                        < level * (1.0 - 1e-12)) \
                    or (direction == -1 and not extreme
                        > level * (1.0 + 1e-12)):
                return None
            return SweepEvent(idx, level, extreme, direction)
    try:
        idx, direction, level = ev.index, ev.direction, ev.level
        kind = getattr(ev, "kind", None)
        extreme = getattr(ev, "extreme", None)
    except Exception:  # noqa: BLE001
        return None
    idx, direction = _canon_int(idx), _canon_int(direction)
    level_f = _price_fin(level)
    if direction not in (1, -1) or idx is None \
            or not 0 <= idx <= t or level_f is None \
            or not _near_ref(level_f, ref) \
            or not _fresh_beyond(idx, direction, level_f, t, ref):
        return None
    if kinds is not None:
        kind = _canon_str(kind)
        if kind not in kinds:
            return None
        return StructureEvent(idx, kind, direction, level_f)
    extreme_f = _price_fin(extreme)
    if extreme_f is None or not _near_ref(extreme_f, ref) or (
            direction == 1
            and not extreme_f < level_f * (1.0 - 1e-12)) or (
            direction == -1
            and not extreme_f > level_f * (1.0 + 1e-12)):
        return None
    return SweepEvent(idx, level_f, extreme_f, direction)


def _sound_swings(items, kind, t, tail=None, ref=None):
    """Validated plain SwingPoints of one kind, order kept.

    One swing per bar index (reader-10a): the same index
    dressed with other prices/confirmations is a duplicate
    voice.  ``tail`` collects the last N sound unique swings
    scanning past duplicates/invalid rows, so a tail window
    full of duplicates cannot hide older honest swings."""
    t, kind = _canon_t(t), _canon_str(kind)
    if t is None or kind not in ("high", "low"):
        return []
    if tail is not None:
        tail = _canon_int(tail)
        if tail is None or tail <= 0:
            return []  # tail=0 is no swings, never all of them
    # Materialize before any attribute callback can append
    # forged swings to the caller's list mid-scan.
    seq = list(items) if type(items) in (list, tuple) \
        else _items(items)
    if tail is not None:
        seq = seq[::-1]
    out = []
    _seen = set()
    for s in seq:
        # perf16 exact-plain fast path (identical bounds)
        if type(s) is SwingPoint:
            price, idx = s.price, s.index
            conf, k = s.confirmed_at, s.kind
            if type(price) is float and type(idx) is int \
                    and type(conf) is int and type(k) is str:
                if k == kind and idx not in _seen \
                        and _ABS_PRICE_MIN <= price <= _ABS_PRICE_MAX \
                        and _near_ref(price, ref) \
                        and 0 <= idx < conf <= t:
                    _seen.add(idx)
                    out.append(SwingPoint(price, idx, conf, kind))
                    if tail is not None and len(out) == tail:
                        break
                continue
        try:
            price, idx, conf, k = (s.price, s.index,
                                   s.confirmed_at, s.kind)
        except Exception:  # noqa: BLE001, S112
            continue
        idx, conf = _canon_int(idx), _canon_int(conf)
        price_f = _price_fin(price)
        if _canon_str(k) != kind or idx is None or idx in _seen \
                or conf is None or price_f is None \
                or not _near_ref(price_f, ref) \
                or not 0 <= idx < conf <= t:
            continue
        _seen.add(idx)
        out.append(SwingPoint(price_f, idx, conf, kind))
        if tail is not None and len(out) == tail:
            break
    if tail is not None:
        out.reverse()
    return out


def _sound_flips(items, t, ref=None):
    """Validated plain active FlipLevels, order kept.

    One flip per break bar; a foreign-scale level beside
    the close is absent."""
    t = _canon_t(t)
    if t is None:
        return []

    def _coherent(price, direction, broken=None):
        return _near_ref(price, ref) and (
            broken is None
            or _fresh_beyond(broken, direction, price, t, ref))

    out = []
    _seen = set()
    _seq = list(items) if type(items) in (list, tuple) \
        else _items(items)
    for fl in _seq:
        # perf16 exact-plain fast path (identical bounds)
        if type(fl) is FlipLevel:
            price, direction = fl.price, fl.direction
            broken, swing_idx = fl.broken_at, fl.swing_index
            if type(price) is float and type(direction) is int \
                    and type(broken) is int \
                    and type(swing_idx) is int:
                if fl.active is True and broken not in _seen \
                        and _ABS_PRICE_MIN <= price <= _ABS_PRICE_MAX \
                        and direction in (1, -1) \
                        and _coherent(price, direction, broken) \
                        and 0 <= swing_idx <= broken <= t:
                    _seen.add(broken)
                    out.append(FlipLevel(price, broken, direction,
                                         swing_idx, True))
                continue
        try:
            if fl.active is not True:
                continue
            price, direction = fl.price, fl.direction
            broken, swing_idx = fl.broken_at, fl.swing_index
        except Exception:  # noqa: BLE001, S112
            continue
        price_f = _price_fin(price)
        direction = _canon_int(direction)
        broken, swing_idx = (_canon_int(broken),
                             _canon_int(swing_idx))
        if price_f is None or direction not in (1, -1) \
                or broken is None or broken in _seen \
                or swing_idx is None \
                or not _coherent(price_f, direction, broken) \
                or not 0 <= swing_idx <= broken <= t:
            continue
        _seen.add(broken)
        out.append(FlipLevel(price_f, broken, direction,
                             swing_idx, True))
    return out


@dataclass
class ReaderConfig:
    fractal_n: int = 2            # bars each side for a fractal swing
    atr_period: int = 14
    atr_pct_window: int = 252     # trailing window for ATR percentile
    range_lookback: int = 150     # bars for the dealing range
    displacement_min: float = 0.8  # body/ATR required for an OB displacement leg
    ob_search: int = 10           # bars back to find displacement / OB candle
    pool_merge_tol_atr: float = 0.1
    max_level_age: int = 300      # bars before an unmitigated FVG/OB expires
    max_pool_age: int = 800
    disp_body_atr: float = 1.0    # body/ATR that counts as displacement
    daily_fractal_n: int = 2      # fractal width on daily bars
    daily_ema_period: int = 50
    daily_min_days: int = 10      # completed days before an EMA-tilt bias
    flip_max_age: int = 30        # bars a broken S/R level stays a flip candidate

    def sanitized(self) -> ReaderConfig:
        """Degenerate fields fall back to defaults, never fabricate.

        fractal_n=0 made every bar a swing; fractal_n<0 indexed
        future bars (lookahead) then crashed; daily_ema_period=0
        divided by zero; NaN displacement thresholds compared
        false forever.  Clean configs pass through unchanged."""
        d = ReaderConfig()

        def _get(name):
            # A descriptor/boom/missing field is absent (default),
            # never a crash out of sanitized().
            try:
                return getattr(self, name)
            except Exception:  # noqa: BLE001
                return getattr(d, name)

        def _int(v, default, lo, hi=10_000_000):
            # Stored value wins; string/fractional fields are
            # degenerate (default), never parsed/truncated.
            if isinstance(v, (Decimal, Fraction)):
                iv = _canon_int(v)
                if iv is None:
                    return default
                return min(iv, hi) if iv >= lo else default
            if isinstance(v, (bool, np.bool_)) \
                    or not isinstance(v, numbers.Real):
                return default
            try:
                if isinstance(v, int):
                    iv = int.__int__(v)
                elif isinstance(v, np.integer):
                    iv = int(np.integer.__int__(v))
                elif isinstance(v, float):
                    # Stored float wins over a lying __float__
                    # claim for int fields (as _period).
                    fv = float.__float__(v)
                    if not math.isfinite(fv) or fv != int(fv):
                        return default
                    iv = int(fv)
                else:
                    fv = float(v)
                    if not math.isfinite(fv) or fv != int(fv):
                        return default
                    iv = int(fv)
            except Exception:  # noqa: BLE001
                return default
            # Cap: a huge window/period allocated frame-sized
            # padding per unit (atr_pct_window=1e9 OOM-killed
            # the reader); caps sit far past any real frame.
            return min(iv, hi) if iv >= lo else default

        def _float(v, default, lo, hi=None, exclusive=False):
            if isinstance(v, (bool, np.bool_)) \
                    or not isinstance(v, (numbers.Real, Decimal)):
                return default
            fv = _fin(v)
            if fv is None:
                return default
            if not math.isfinite(fv) \
                    or (fv <= lo if exclusive else fv < lo):
                return default
            # Cap: an unbounded merge tolerance fused every pool
            # on the frame into one level.
            return min(fv, hi) if hi is not None else fv

        # Plain construction, never replace(self): a subclass
        # __init__ re-junked sanitized fields (fractal_n=0)
        # and a data-descriptor property crashed replace().
        return ReaderConfig(
            fractal_n=_int(_get('fractal_n'), d.fractal_n, 1, 1000),
            atr_period=_int(_get('atr_period'), d.atr_period, 1, 100_000),
            atr_pct_window=_int(_get('atr_pct_window'), d.atr_pct_window, 1, 1_000_000),
            range_lookback=_int(_get('range_lookback'), d.range_lookback, 1, 1_000_000),
            # Zero displacement thresholds are degenerate, not
            # "everything counts": disp_body_atr=0 made every bar
            # a displacement candle, displacement_min=0 minted an
            # order block on every break.  Zero -> default.
            displacement_min=_float(_get('displacement_min'),
                                    d.displacement_min, 0.0,
                                    exclusive=True),
            ob_search=_int(_get('ob_search'), d.ob_search, 0, 100_000),
            pool_merge_tol_atr=_float(_get('pool_merge_tol_atr'),
                                      d.pool_merge_tol_atr, 0.0,
                                      hi=2.0),
            max_level_age=_int(_get('max_level_age'), d.max_level_age, 0),
            max_pool_age=_int(_get('max_pool_age'), d.max_pool_age, 0),
            disp_body_atr=_float(_get('disp_body_atr'), d.disp_body_atr,
                                 0.0, exclusive=True),
            daily_fractal_n=_int(_get('daily_fractal_n'), d.daily_fractal_n, 1, 1000),
            daily_ema_period=_int(_get('daily_ema_period'),
                                  d.daily_ema_period, 1, 100_000),
            daily_min_days=_int(_get('daily_min_days'), d.daily_min_days, 0, 100_000),
            flip_max_age=_int(_get('flip_max_age'), d.flip_max_age, 0),
        )


def _mint(cls, names, values):
    """Exact-structure copy without the validating
    constructor (perf22a): _snapshot_trusted already proved
    every field exact/sound, so the constructor is the
    identity on them; the copy still cannot be rewritten
    by later mutation of the running structure."""
    obj = object.__new__(cls)
    for name, value in zip(names, values):
        object.__setattr__(obj, name, value)
    return obj


_POOL_FIELDS = ("price", "side", "strength", "created_at",
                "swept_at", "cleared_at")
_FVG_FIELDS = ("top", "bottom", "direction", "created_at",
               "mitigated_at")
_OB_FIELDS = ("top", "bottom", "direction", "created_at",
              "candle_index", "mitigated_at")
_FLIP_FIELDS = ("price", "broken_at", "direction",
                "swing_index", "active")


# perf23a: direct slot mints for the snapshot copies
# (~25 per bar on a warm frame); identical objects to
# _mint(cls, fields, values) without the zip/setattr
# name lookups.  The classes are slots dataclasses,
# not frozen, so plain assignment is the slot write.
def _mint_pool(p):
    obj = object.__new__(LiquidityPool)
    obj.price = p.price
    obj.side = p.side
    obj.strength = p.strength
    obj.created_at = p.created_at
    obj.swept_at = None
    obj.cleared_at = None
    return obj


def _mint_fvg(g):
    obj = object.__new__(FairValueGap)
    obj.top = g.top
    obj.bottom = g.bottom
    obj.direction = g.direction
    obj.created_at = g.created_at
    obj.mitigated_at = None
    return obj


def _mint_ob(o):
    obj = object.__new__(OrderBlock)
    obj.top = o.top
    obj.bottom = o.bottom
    obj.direction = o.direction
    obj.created_at = o.created_at
    obj.candle_index = o.candle_index
    obj.mitigated_at = None
    return obj


def _mint_flip(f):
    obj = object.__new__(FlipLevel)
    obj.price = f.price
    obj.broken_at = f.broken_at
    obj.direction = f.direction
    obj.swing_index = f.swing_index
    obj.active = True
    return obj


def _pair_ok(hi, lo, close, blo, bhi) -> bool:
    """Range/session pair as __post_init__'s fast path
    accepts it: both NaN, or exact hi >= lo near the close
    (an absent close judges no scale)."""
    return (math.isnan(hi) and math.isnan(lo)) or (
        _ABS_PRICE_MIN <= hi <= _ABS_PRICE_MAX
        and _ABS_PRICE_MIN <= lo <= _ABS_PRICE_MAX
        and hi >= lo
        and (not math.isfinite(close)
             or (blo <= hi <= bhi and blo <= lo <= bhi)))


def _session_clock_coherent(ts, session, killzone,
                            _hours=_SESSION_HOURS,
                            _kz=_KZ_HOURS) -> bool:
    """state._coherent_claims' session leg, exact (perf22a):
    the claim must be possible at the timestamp's UTC hour.
    Only no-clock / naive / fixed-offset / ZoneInfo clocks
    earn the trusted mint; any other tz constructs normally
    (its _clean_timestamp verdict is the constructor's)."""
    if ts is None:
        return True
    tz = ts.tzinfo
    utc_fields = None
    if tz is None or tz is _datetime.timezone.utc or (
            type(tz) is _ZoneInfo
            and tz.key in ("UTC", "Etc/UTC")):
        hour = ts.hour
        utc_fields = (ts.year, ts.month, ts.day, hour)
    elif type(tz) is _datetime.timezone \
            or type(tz) is _ZoneInfo:
        try:
            plain = _datetime.datetime(
                ts.year, ts.month, ts.day, ts.hour, ts.minute,
                ts.second, tzinfo=tz, fold=ts.fold)
            _utc = plain.astimezone(_datetime.timezone.utc)
            # A DST-gap wall stamp never occurred: the
            # constructor re-derives it (off, no killzone),
            # the trusted mint must not bypass that verdict.
            if _utc.astimezone(tz).replace(
                    tzinfo=None) != plain.replace(tzinfo=None):
                return False
            hour = _utc.hour
            utc_fields = (_utc.year, _utc.month, _utc.day, hour)
        except Exception:  # noqa: BLE001 - constructor decides
            return False
    else:
        return False
    if hour == 0 and ts.hour == 0 and ts.minute == 0 \
            and ts.second == 0 and ts.microsecond == 0 \
            and tz is not None:
        # Midnight date-stamp placeholder: the WALL clock is
        # midnight UTC (reader-14a).  19:00 EST converting to
        # midnight UTC is a real asia instant, not a stamp.
        return True
    if hour in _hours.get(session, ()) and (
            not killzone or hour in _kz):
        return True
    # perf23a boundary hours: exact-clock claims mint
    # trusted (the constructor would re-derive the same
    # pair); forged claims still construct normally.
    return type(session) is str and type(killzone) is bool \
        and utc_fields is not None \
        and _exact_session_clock(*utc_fields) == (
            session, killzone)


class MarketReader:
    def __init__(self, config: ReaderConfig | None = None):
        self.cfg = config if isinstance(config, ReaderConfig) \
            else ReaderConfig()

    # -- fractal helper ----------------------------------------------------
    def _is_swing(self, arr: np.ndarray, i: int, n: int, kind: str) -> bool:
        # n<1 would make every bar a swing (n=0) or index future
        # bars (n<0, lookahead); out-of-range centre is absent.
        n, i, kind = _canon_int(n), _canon_int(i), _canon_str(kind)
        if kind not in ("high", "low") or n is None or i is None \
                or n < 1:
            return False
        if isinstance(arr, np.ndarray) \
                and type(arr) is not np.ndarray \
                and not np.ma.isMaskedArray(arr):
            arr = arr.view(np.ndarray)  # stored, not __getitem__ lie
        if np.ma.isMaskedArray(arr) \
                or not isinstance(arr, np.ndarray) \
                or arr.dtype.kind not in "fiu":
            arr = _price_array(arr)
        if arr.ndim != 1 or i < n or i + n >= len(arr):
            return False
        v = arr[i]
        if not math.isfinite(v):
            return False
        eps = abs(v) * 1e-12  # 1-ulp extreme is not a swing
        if kind == "high":
            return all(v > arr[k] + eps for k in range(i - n, i)) \
                and all(v >= arr[k] - eps
                        for k in range(i + 1, i + n + 1))
        return all(v < arr[k] - eps for k in range(i - n, i)) \
            and all(v <= arr[k] + eps
                    for k in range(i + 1, i + n + 1))

    def read(self, df: pd.DataFrame, *, _hp=_header_positions,
             _trusted=_trusted_tz, _tag=_dst_tag_sessions,
             _day_keys=_trading_day_keys, _scale=_scale_ok,
             _clock_re=_STRING_CLOCK, _off_re=_OFFSET_CLOCK,
             _ohlc=_OHLC) -> list[MarketState]:
        # Absent frame / absent OHLC columns / absent clock is
        # absent data — [], never a crash and never fabricated
        # states (a RangeIndex read as epoch-ns invented "asia"
        # sessions; a NaT index invented "off" states).
        if isinstance(df, pd.DataFrame) \
                and type(df) is not pd.DataFrame:
            # Lying subclass (__getitem__/columns/index overrides
            # minted +5000 closes): read the STORED bars as a
            # plain frame; exact frames take no copy (perf/CoW).
            # A boom surface stays absent (round7 contract).
            try:
                _ = df.columns, len(df), df.index
                df = pd.DataFrame(vars(df)["_mgr"].copy(deep=True))
            except Exception:  # noqa: BLE001
                return []
        try:
            _empty = not isinstance(df, pd.DataFrame) or len(df) == 0
            _cols = None if _empty else df.columns
        except Exception:  # noqa: BLE001
            return []  # boom frame shape is absent, never a crash
        if _empty:
            return []
        if isinstance(_cols, pd.MultiIndex):
            # "open" in a MultiIndex matches the first level and
            # df["open"] is a frame, not a series — ambiguous,
            # absent, never a crash.
            return []
        # Header identity from stored label texts (reader-9a):
        # missing/duplicate/respelled-duplicate OHLC is absent,
        # never a guessed series; eq/hash-lying labels cannot
        # shadow the honest column.
        _positions = _hp(_cols)
        if _positions is None:
            return []
        try:
            # Object-dtype callbacks could mutate the caller's
            # frame mid-extraction (a __float__ side effect
            # rewriting a not-yet-read column): snapshot the
            # stored blocks first.  Numeric frames take no copy.
            if any(df.iloc[:, _positions[c]].dtype.kind
                   not in "fiu" for c in _ohlc):
                df = pd.DataFrame(vars(df)["_mgr"].copy(deep=True))
            # Plain OHLC-only frame by POSITION: label lookup on
            # the caller's labels (eq/hash lies, stale "_ts")
            # never reaches extraction or the sort/dedup path.
            df = pd.DataFrame(
                {c: df.iloc[:, _positions[c]].array
                 for c in _OHLC}, index=df.index)
        except Exception:  # noqa: BLE001
            return []
        # cfg is read ONCE, after the frame snapshot above: a
        # flipping/mutating cfg property cannot rewrite the
        # bars or return fractal_n=2 to one check and 1000 to
        # another (reader-9a/10a).  Base-class sanitize: a
        # subclass overriding sanitized() must not bypass the
        # degenerate-field defaults.
        try:
            _cfg = self.cfg
        except Exception:  # noqa: BLE001
            _cfg = None
        cfg = ReaderConfig.sanitized(
            _cfg if isinstance(_cfg, ReaderConfig)
            else ReaderConfig())

        def _col(frame, name):
            return _series_price_array(frame[name])

        def _valid_mask(frame):
            o, h, lo, c = (_col(frame, "open"), _col(frame, "high"),
                           _col(frame, "low"), _col(frame, "close"))
            return _scale(h, lo, c, valid_ohlc(o, h, lo, c))

        index = df.index
        if isinstance(index, pd.DatetimeIndex):
            if type(index) is not pd.DatetimeIndex:
                # Lying subclass: is_monotonic/is_unique claims
                # bypassed sort/dedup (reversed/duplicate states)
                # and __iter__ minted 2030 timestamps (reader-9a).
                # Plain index over the stored stamps.
                try:
                    index = pd.DatetimeIndex(index)
                except Exception:  # noqa: BLE001
                    return []
                df.index = index
            if index.tz is not None and not _trusted(index.tz):
                # Spoofed tzinfo shifted the clock 12h into a
                # fabricated session — untrusted clock absent.
                return []
            try:
                index_utc = (index.tz_convert("UTC")
                             if index.tz is not None
                             else index.tz_localize("UTC"))
            except Exception:  # noqa: BLE001
                return []
        elif index.dtype.kind == "O" \
                and not isinstance(index, pd.MultiIndex):
            # Object / string / categorical index of datetimes
            # or timestamp strings (CSV round-trip shapes).
            # Ints/floats read as epoch-ns invented a 1970
            # clock, and bare dates have no intraday instant —
            # both absent, never fabricated.
            _aware_seen = _naive_seen = False
            _canon = []
            for v in index:
                if v is pd.NaT or isinstance(
                        v, (numbers.Number, bytes, bytearray,
                            tuple, list)) \
                        or (isinstance(v, _datetime.date)
                            and not isinstance(v, _datetime.datetime)):
                    return []
                if isinstance(v, _datetime.datetime):
                    # Stored fields/tzinfo win over subclass
                    # property lies; a spoofed tzinfo is an
                    # untrusted clock (reader-9a).
                    try:
                        if type(v) in (_datetime.datetime,
                                       pd.Timestamp):
                            _tz = v.tzinfo
                            _plain = v
                        else:
                            def g(name, _v=v):
                                return getattr(
                                    _datetime.datetime,
                                    name).__get__(_v)
                            _tz = g("tzinfo")
                            _plain = _datetime.datetime(
                                g("year"), g("month"), g("day"),
                                g("hour"), g("minute"), g("second"),
                                g("microsecond"), tzinfo=_tz)
                        _aware = _tz is not None \
                            and _tz.utcoffset(_plain) is not None
                    except Exception:  # noqa: BLE001
                        return []
                    if _aware and not _trusted(_tz):
                        return []
                    _aware_seen = _aware_seen or _aware
                    _naive_seen = _naive_seen or not _aware
                    _canon.append(_plain)
                elif isinstance(v, str):
                    _s = str.__str__(v).strip()
                    # Only a full date+time spelling is a clock
                    # (whitelist above); anything dateutil would
                    # complete by guessing a component is absent.
                    if not _s.isascii() \
                            or not _clock_re.match(_s):
                        return []
                    _off = _off_re.search(_s)
                    if _off and _off.group(1)[0] in "+-":
                        _dig = _off.group(1)[1:].replace(":", "")
                        _oh, _om = int(_dig[:2]), int(_dig[2:])
                        # No real zone sits past +14/-12 or
                        # carries 60+ offset minutes: pandas
                        # normalized +13:60 into a fabricated
                        # clock (reader-12a).
                        if _om >= 60 or _oh * 60 + _om > (
                                14 * 60 if _off.group(1)[0] == "+"
                                else 12 * 60):
                            return []
                    _aware = bool(_off)
                    _aware_seen = _aware_seen or _aware
                    _naive_seen = _naive_seen or not _aware
                    _canon.append(_s)
                else:
                    _canon.append(v)
            if _aware_seen and _naive_seen:
                # Naive assumed-UTC beside aware converted is
                # two clocks in one frame — absent.
                return []
            index_utc = pd.to_datetime(
                pd.Index(_canon, dtype=object),
                utc=True, errors="coerce")
        else:  # numeric / RangeIndex: no clock, no read
            return []
        if index_utc.isna().any():
            return []
        # Fast path (perf3): an already-UTC, monotonic, unique
        # clock with no "_ts" column sorts/dedupes to itself —
        # skip the assign/sort/drop round-trip (the caller's
        # frame is only read, never mutated).
        if isinstance(index, pd.DatetimeIndex) \
                and index.tz is not None \
                and str(index.tz) in ("UTC", "utc") \
                and index.is_monotonic_increasing \
                and index.is_unique and "_ts" not in df.columns:
            index_utc = index
        else:
            # MT5 feed frames carry an index NAMED "_ts";
            # assigning a "_ts" column then sorting by it is
            # ambiguous in pandas and killed engine startup
            # (battery 2026-12-13).  Clear the index name and
            # any stale "_ts" column first.
            df = df.drop(columns=["_ts"], errors="ignore")
            df.index = index_utc.rename(None)
            df = df.assign(_ts=index_utc) \
                .sort_values("_ts", kind="stable")
            # Duplicate timestamps: keep the last VALID read of
            # the bar (feed convention); a corrupt last copy
            # (NaN / off-scale) must not erase the valid bar.
            # Two states at one instant would let the second
            # "know" the first at the same close.  All copies
            # corrupt keeps the last (an absent bar).
            _valid = _valid_mask(df).tolist()
            _chosen: dict = {}
            for _pos, _ts in enumerate(df["_ts"]):
                _prev = _chosen.get(_ts)
                if _valid[_pos] or _prev is None \
                        or not _valid[_prev]:
                    _chosen[_ts] = _pos
            df = df.iloc[sorted(_chosen.values())]
            index_utc = pd.DatetimeIndex(df["_ts"])
            df = df.drop(columns=["_ts"])
            df.index = index_utc
        n_bars = len(df)
        if n_bars == 0:
            return []

        open_, high, low, close = (_col(df, "open"), _col(df, "high"),
                                   _col(df, "low"), _col(df, "close"))
        # Corrupt-bar seam: a non-finite / non-positive /
        # geometrically impossible / off-scale bar is ABSENT
        # (all-NaN), never evidence — an inf high minted an inf
        # swing/pool/range, negative prices flipped trend and
        # minted FVGs, a zero close dragged the EMA stack, a
        # 1e6 print minted BOS.  Clean frames identical.  A
        # frame with no valid bar at all is absent data — [],
        # never a page of fabricated range states.
        _geom = valid_ohlc(open_, high, low, close)
        ok = _scale(high, low, close, _geom)
        # Head-splice identity (reader-9a pin, kept under the
        # reader-14a bootstrap seed): >=5 geometrically valid
        # foreign-scale bars before the first accepted bar is
        # a spliced frame identity — absent, never a tail
        # read under a poisoned head.  Fewer is minority
        # corruption: absent bars, honest tail reads.
        if ok.any():
            _first = int(np.argmax(ok))
            if _first >= 5 and int(_geom[:_first].sum()) >= 5:
                return []
        if int(ok.sum()) * 2 <= n_bars:
            # Majority-absent frame (reader-9a): 5 foreign-scale
            # head bars poisoned the scale reference and erased
            # 955 honest bars into 960 fabricated states at 10x;
            # a spliced foreign tail / NaN majority carried a
            # stale close under fresh timestamps.  At best half
            # the frame is evidence — its identity is absent.
            # Minority corruption keeps the absent-bar contract.
            return []
        if not ok.all():
            open_ = np.where(ok, open_, np.nan)
            high = np.where(ok, high, np.nan)
            low = np.where(ok, low, np.nan)
            close = np.where(ok, close, np.nan)
        # Daily snapshots ALWAYS read the rebuilt float frame:
        # string prices that parsed valid in the arrays would
        # otherwise groupby-max lexicographically ("999" > "2600").
        df = pd.DataFrame(
            {"open": open_, "high": high, "low": low, "close": close},
            index=index_utc)

        # ATR/body from the extracted arrays (perf3): the
        # canonical atr_series on the identical coerced
        # columns indicators.atr would re-extract, and
        # body_ratio's identical elementwise arithmetic.
        from ..live.atr import atr_series as _atr_series

        atr_arr = np.asarray(
            _atr_series(high, low, close, cfg.atr_period),
            dtype=float)
        # Warm-up ATR is 0/NaN before seeding: percentile of that
        # read 100 ("expanded") — absent reads neutral 50.
        atr_for_pct = np.where(
            np.isfinite(atr_arr) & (atr_arr > 0), atr_arr, np.nan)
        atr_pct = indicators.rolling_percentile(atr_for_pct,
                                                cfg.atr_pct_window)
        # Percentile of a handful of samples is fabrication (the
        # first finite ATR read 100th percentile, "expanded"):
        # neutral 50 until the trailing window holds enough
        # finite ATR samples — 30, or the full window when the
        # configured window is smaller.
        _need = min(cfg.atr_pct_window, 30)
        if _need > 1:
            _finite_cum = np.concatenate(
                ([0], np.cumsum(np.isfinite(atr_for_pct))))
            _starts = np.maximum(
                0, np.arange(n_bars) - cfg.atr_pct_window + 1)
            _samples = _finite_cum[1:] - _finite_cum[_starts]
            atr_pct = np.where(_samples >= _need, atr_pct, 50.0)
        _a = np.where(np.isfinite(atr_arr) & (atr_arr > 0),
                      atr_arr, np.nan)
        with np.errstate(invalid="ignore", divide="ignore"):
            _br = (close - open_) / _a
        br = np.nan_to_num(
            np.where(np.isfinite(_br), _br, np.nan), nan=0.0)

        # EMA stack (9/21/50) for directional alignment gating.
        # Corrupt closes are NaN here; pandas ewm carries the last
        # honest EMA through the gap instead of being dragged.
        close_s = pd.Series(close, index=index_utc)
        ema9 = close_s.ewm(span=9, adjust=False).mean().to_numpy()
        ema21 = close_s.ewm(span=21, adjust=False).mean().to_numpy()
        ema50 = close_s.ewm(span=50, adjust=False).mean().to_numpy()

        index = index_utc
        # DST-aware session/killzone (session_timeframes is the
        # authority; the legacy fixed-UTC reader.sessions was an
        # hour wrong all summer and is backtest-only).  State
        # killzone stays a bool for its live consumers.
        _sess_names, _sess_kz = _tag(index_utc)
        sess_names = _sess_names
        sess_kz = [k is not None for k in _sess_kz]

        # ---- daily (higher-timeframe) context, completed days only -----
        # Trading day (18:00 ET reopen), not UTC calendar date:
        # UTC grouping split every session into two fragment
        # "days" (322 fragments vs 267 trading days on the export).
        bar_day = _day_keys(index_utc)
        snap_by_day = self._daily_snapshots(df, bar_day, cfg)
        # Perf6: day keys as ns ints — list(DatetimeIndex) builds
        # a Timestamp per bar; grouping/lookup are identical.
        snap_by_day = {day.value: v for day, v in snap_by_day.items()}
        # Perf3 locals: per-bar list reads instead of
        # DatetimeIndex/ndarray scalar construction.
        bar_days = bar_day.asi8.tolist()
        index_list = list(index_utc)
        atr_list = atr_arr.tolist()
        atr_pct_list = atr_pct.tolist()
        br_list = br.tolist()
        ok_list = ok.tolist()
        # EMA stack is absent (0) until 50 valid closes seed the
        # EMA50 leg — the ewm seed made a 2-bar-old frame read a
        # full bullish stack.
        valid_count_list = np.cumsum(ok).tolist()
        ema9_list = ema9.tolist()
        ema21_list = ema21.tolist()
        ema50_list = ema50.tolist()
        # Perf6: python-float OHLC for the per-bar loop (identical
        # values; ndarray scalar reads/conversions dominated) and
        # precomputed fractal flags for both swing kinds.
        high_list = high.tolist()
        low_list = low.tolist()
        close_list = close.tolist()
        swing_hi_flags = _swing_flags(high, cfg.fractal_n, "high").tolist()
        swing_lo_flags = _swing_flags(low, cfg.fractal_n, "low").tolist()

        # ---- running structures -------------------------------------------
        swing_highs: list[SwingPoint] = []
        swing_lows: list[SwingPoint] = []
        pools: list[LiquidityPool] = []
        fvgs: list[FairValueGap] = []
        obs: list[OrderBlock] = []
        flips: list[FlipLevel] = []
        trend = "range"
        trend_since: int | None = None
        last_sh: SwingPoint | None = None
        last_sl: SwingPoint | None = None
        sh_broken = sl_broken = True
        last_event: StructureEvent | None = None
        last_sweep: SweepEvent | None = None
        last_bull_disp: int | None = None
        last_bear_disp: int | None = None
        last_bull_disp_fvg: int | None = None
        last_bear_disp_fvg: int | None = None

        sess_key: tuple | None = None
        sess_hi = sess_lo = float("nan")

        # Perf6 dealing-range monotonic deques: (swing index, price)
        # for confirmed swings, max for highs / min for lows.  The
        # snapshot's hs/ls scan is exactly these deques' fronts
        # after expiring indices older than the lookback (appended
        # swings are confirmed by construction, and a back-popped
        # dominated entry expires no later than its dominator).
        range_hi_dq: deque = deque()
        range_lo_dq: deque = deque()
        range_lookback = cfg.range_lookback
        fractal_n = cfg.fractal_n
        max_level_age = cfg.max_level_age
        max_pool_age = cfg.max_pool_age
        flip_max_age = cfg.flip_max_age
        disp_body_atr = cfg.disp_body_atr
        _isfinite = math.isfinite

        states: list[MarketState] = []
        # perf19: the trusted snapshot is read()'s own fast
        # path, used only when nothing has overridden or
        # wrapped _snapshot (a wrap/subclass keeps the
        # original snapshot verbatim).
        _snapshot = self._snapshot_trusted \
            if type(self) is MarketReader and getattr(
                self._snapshot, "__func__", None) \
            is MarketReader._snapshot else self._snapshot
        _add_pool = self._add_pool
        _make_ob = self._make_order_block
        _append_state = states.append

        last_valid_close = float("nan")
        last_valid_atr = 0.0
        for t in range(n_bars):
            # Absent ATR (warm-up / corrupt) is 0, never 1e-9:
            # momentum divided by 1e-9 read ~1e10 ATRs and the
            # detector scored "momentum aligned" on warm-up bars.
            atr_t = atr_list[t]
            if _isfinite(atr_t) and atr_t > 0:
                last_valid_atr = atr_t
            a = last_valid_atr
            if ok_list[t]:
                last_valid_close = close_list[t]
            low_t, high_t, close_t = low_list[t], high_list[t], close_list[t]

            # -- 1. mitigation of levels created before t -------------------
            # Perf6: running lists hold ACTIVE structures only —
            # terminal ones are filtered out the bar they die
            # (order preserved; every consumer filtered them out
            # anyway, snapshots hold their own lists).  The
            # mitigated_at-is-None guards stay for safety.
            _died = False
            for g in fvgs:
                if g.mitigated_at is None and g.created_at < t:
                    if t - g.created_at > max_level_age:
                        g.mitigated_at = t
                        _died = True
                    elif g.direction == 1 and low_t <= g.bottom:
                        g.mitigated_at = t
                        _died = True
                    elif g.direction == -1 and high_t >= g.top:
                        g.mitigated_at = t
                        _died = True
            if _died:
                fvgs[:] = [g for g in fvgs if g.mitigated_at is None]
            _died = False
            for ob in obs:
                if ob.mitigated_at is None and ob.created_at < t:
                    if t - ob.created_at > max_level_age:
                        ob.mitigated_at = t
                        _died = True
                    elif ob.direction == 1 and close_t < ob.bottom:
                        ob.mitigated_at = t
                        _died = True
                    elif ob.direction == -1 and close_t > ob.top:
                        ob.mitigated_at = t
                        _died = True
            if _died:
                obs[:] = [o for o in obs if o.mitigated_at is None]

            # -- 2. liquidity pool interaction (sweep / clear) --------------
            _died = False
            for p in pools:
                if p.swept_at is not None or p.cleared_at is not None \
                        or p.created_at >= t:
                    continue
                if t - p.created_at > max_pool_age:
                    p.cleared_at = t
                    _died = True
                    continue
                _eps = p.price * 1e-12  # 1-ulp wick is no sweep
                if p.side == "bsl":
                    if high_t > p.price + _eps \
                            and close_t < p.price - _eps:
                        p.swept_at = t
                        _died = True
                        last_sweep = SweepEvent(
                            index=t, level=p.price, extreme=high_t, direction=-1
                        )
                    elif close_t > p.price + _eps:
                        p.cleared_at = t
                        _died = True
                else:  # ssl
                    if low_t < p.price - _eps \
                            and close_t > p.price + _eps:
                        p.swept_at = t
                        _died = True
                        last_sweep = SweepEvent(
                            index=t, level=p.price, extreme=low_t, direction=+1
                        )
                    elif close_t < p.price - _eps:
                        p.cleared_at = t
                        _died = True
            if _died:
                pools[:] = [p for p in pools
                            if p.swept_at is None
                            and p.cleared_at is None]

            # -- 3. fractal swing confirmation ------------------------------
            i = t - fractal_n
            if i >= fractal_n:
                if swing_hi_flags[i]:
                    sp = SwingPoint(price=high_list[i], index=i,
                                    confirmed_at=t, kind="high")
                    swing_highs.append(sp)
                    last_sh, sh_broken = sp, False
                    while range_hi_dq and range_hi_dq[-1][1] <= sp.price:
                        range_hi_dq.pop()
                    range_hi_dq.append((i, sp.price))
                    _add_pool(pools, sp.price, "bsl", t, a, cfg)
                if swing_lo_flags[i]:
                    sp = SwingPoint(price=low_list[i], index=i,
                                    confirmed_at=t, kind="low")
                    swing_lows.append(sp)
                    last_sl, sl_broken = sp, False
                    while range_lo_dq and range_lo_dq[-1][1] >= sp.price:
                        range_lo_dq.pop()
                    range_lo_dq.append((i, sp.price))
                    _add_pool(pools, sp.price, "ssl", t, a, cfg)

            # -- 4. structure break on close --------------------------------
            event_now: StructureEvent | None = None
            if last_sh is not None and not sh_broken \
                    and close_t > last_sh.price * (1.0 + 1e-12):
                kind = "CHOCH" if trend == "down" else "BOS"
                event_now = StructureEvent(index=t, kind=kind, direction=+1,
                                           level=last_sh.price)
                if trend != "up":
                    trend_since = t
                trend = "up"
                sh_broken = True
            elif last_sl is not None and not sl_broken \
                    and close_t < last_sl.price * (1.0 - 1e-12):
                kind = "CHOCH" if trend == "up" else "BOS"
                event_now = StructureEvent(index=t, kind=kind, direction=-1,
                                           level=last_sl.price)
                if trend != "down":
                    trend_since = t
                trend = "down"
                sl_broken = True
            if event_now is not None:
                last_event = event_now
                ob = _make_ob(event_now, t, open_, high, low,
                                              close, br, cfg)
                if ob is not None:
                    obs.append(ob)
                # -- S/R flip tracking: a broken level becomes a flip
                # candidate. Broken resistance (bullish break) -> support
                # (long setup on retest); broken support (bearish break)
                # -> resistance (short setup on retest).
                if event_now.direction == 1:
                    flips.append(FlipLevel(
                        price=event_now.level, broken_at=t, direction=+1,
                        swing_index=last_sh.index if last_sh else t))
                else:
                    flips.append(FlipLevel(
                        price=event_now.level, broken_at=t, direction=-1,
                        swing_index=last_sl.index if last_sl else t))
            # deactivate flip levels that price has reclaimed (closed back
            # beyond the level = the flip failed) or that are too old
            _died = False
            for fl in flips:
                if not fl.active:
                    continue
                if t - fl.broken_at > flip_max_age:
                    fl.active = False
                    _died = True
                elif fl.direction == -1 and close_t > fl.price + 0.2 * a:
                    fl.active = False  # reclaimed
                    _died = True
                elif fl.direction == 1 and close_t < fl.price - 0.2 * a:
                    fl.active = False  # lost
                    _died = True
            if _died:
                flips[:] = [f for f in flips if f.active]

            # -- 5. fair value gap creation (candles t-2, t-1, t) -----------
            # All three candles must be sound: a corrupt middle
            # bar minted a gap (and displacement-FVG age) across
            # a candle that never printed (reader-11a).
            if t >= 2 and ok_list[t] and ok_list[t - 1] \
                    and ok_list[t - 2]:
                if low_t > high_list[t - 2] * (1.0 + 1e-12):
                    fvgs.append(FairValueGap(top=low_t,
                                             bottom=high_list[t - 2],
                                             direction=+1, created_at=t))
                    if br_list[t] >= disp_body_atr:
                        last_bull_disp_fvg = t
                elif high_t < low_list[t - 2] * (1.0 - 1e-12):
                    fvgs.append(FairValueGap(top=low_list[t - 2],
                                             bottom=high_t,
                                             direction=-1, created_at=t))
                    if br_list[t] <= -disp_body_atr:
                        last_bear_disp_fvg = t

            # -- 5b. displacement candle tracking ---------------------------
            if br_list[t] >= disp_body_atr:
                last_bull_disp = t
            if br_list[t] <= -disp_body_atr:
                last_bear_disp = t

            # -- 6. session range -------------------------------------------
            # A corrupt bar is absent: it neither starts nor extends
            # the session range (max(nan, x) poisoned it forever).
            # Perf6: normalised day timestamp groups identically
            # to its calendar date; no per-bar date() construction.
            key = (bar_days[t], sess_names[t])
            if key != sess_key:
                sess_key = key
                sess_hi = high_t if ok_list[t] else float("nan")
                sess_lo = low_t if ok_list[t] else float("nan")
            elif ok_list[t]:
                sess_hi = high_t if not _isfinite(sess_hi) \
                    else max(sess_hi, high_t)
                sess_lo = low_t if not _isfinite(sess_lo) \
                    else min(sess_lo, low_t)

            # -- 6b. compaction (perf lane 2026-12-12) ----------------------
            # Inactive structures never reactivate (swept/cleared/
            # mitigated/flip-off are monotonic), so dropping them
            # from the running lists changes no state: earlier
            # snapshots hold their own lists of the same objects.
            # Without this every bar rescans every structure ever
            # created — quadratic on a 10k-bar M5 frame.
            if t % 128 == 127:
                # pools/fvgs/obs/flips are active-only already
                # (perf6 death-filter); swings still compact here.
                for _sw in (swing_highs, swing_lows):
                    _keep_from = 0
                    while (_keep_from < len(_sw) - 8
                           and _sw[_keep_from].index
                           < t - cfg.range_lookback):
                        _keep_from += 1
                    if _keep_from:
                        del _sw[:_keep_from]

            # -- 7. snapshot -------------------------------------------------
            d_bias, d_trend, d_sh, d_sl = snap_by_day.get(
                bar_days[t], (0, "range", None, None))
            _range_floor = t - range_lookback
            while range_hi_dq and range_hi_dq[0][0] < _range_floor:
                range_hi_dq.popleft()
            while range_lo_dq and range_lo_dq[0][0] < _range_floor:
                range_lo_dq.popleft()
            _range = (range_hi_dq[0][1], range_lo_dq[0][1]) \
                if range_hi_dq and range_lo_dq else None
            _append_state(
                _snapshot(
                    t=t, ts=index_list[t],
                    # Corrupt bar: close is the last honest close
                    # (known at t), NaN only before any valid bar.
                    close=last_valid_close,
                    atr=atr_t if _isfinite(atr_t) and atr_t > 0 else 0.0,
                    trend=trend, swing_highs=swing_highs, swing_lows=swing_lows,
                    pools=pools, fvgs=fvgs, obs=obs, last_event=last_event,
                    last_sweep=last_sweep, atr_pct=atr_pct_list[t],
                    momentum=(close_t - close_list[t - 10]) / a
                    if t >= 10 and a > 0 and ok_list[t] and ok_list[t - 10] else 0.0,
                    body=br_list[t],
                    # br is nan_to_num'd finite, so the 3-bar
                    # slice max is the direct max (perf6).
                    bull_disp=max(0.0, br_list[t],
                                  br_list[t - 1] if t >= 1 else 0.0,
                                  br_list[t - 2] if t >= 2 else 0.0),
                    bear_disp=max(0.0, -br_list[t],
                                  -br_list[t - 1] if t >= 1 else 0.0,
                                  -br_list[t - 2] if t >= 2 else 0.0),
                    session=sess_names[t], killzone=sess_kz[t],
                    sess_hi=sess_hi, sess_lo=sess_lo, high=high, low=low,
                    trend_since=trend_since,
                    bull_disp_age=(t - last_bull_disp) if last_bull_disp is not None else None,
                    bear_disp_age=(t - last_bear_disp) if last_bear_disp is not None else None,
                    bull_disp_fvg_age=(t - last_bull_disp_fvg) if last_bull_disp_fvg is not None else None,
                    bear_disp_fvg_age=(t - last_bear_disp_fvg) if last_bear_disp_fvg is not None else None,
                    daily_trend=d_trend, daily_bias=d_bias,
                    daily_swing_high=d_sh, daily_swing_low=d_sl,
                    ema_stack=(0 if valid_count_list[t] < 50 else
                               1 if ema9_list[t] > ema21_list[t] > ema50_list[t] else
                               -1 if ema9_list[t] < ema21_list[t] < ema50_list[t] else 0),
                    flips=flips, cfg=cfg, _range=_range,
                )
            )

        return states

    # -- daily context -------------------------------------------------------
    def _daily_snapshots(self, df: pd.DataFrame, bar_day: pd.DatetimeIndex,
                         cfg: ReaderConfig, *,
                         _hp=_header_positions,
                         _trusted=_trusted_tz,
                         _scale=_scale_ok) -> dict:
        """Per-trading-day bias snapshots built from COMPLETED days.

        Returns {day: (daily_bias, daily_trend, last_d1_swing_high,
        last_d1_swing_low)} where the entry for day ``j`` uses only days
        strictly before ``j`` — fractal swings on daily bars with the same
        confirmation lag as the H1 reader, trend from daily close breaks
        of confirmed swings, and a close-vs-EMA50 tilt while the daily
        structure is still "range".

        ``bar_day`` is the NY trading-day key (18:00 ET reopen)
        per bar — the real session candle, not a UTC fragment.
        """
        if isinstance(df, pd.DataFrame) \
                and type(df) is not pd.DataFrame:
            try:  # stored bars, not __getitem__ lies (read())
                _ = df.columns, len(df), df.index
                df = pd.DataFrame(vars(df)["_mgr"].copy(deep=True))
            except Exception:  # noqa: BLE001
                return {}
        if isinstance(bar_day, pd.DatetimeIndex) \
                and type(bar_day) is not pd.DatetimeIndex:
            try:
                bar_day = pd.DatetimeIndex(bar_day)
            except Exception:  # noqa: BLE001
                return {}
        if not isinstance(df, pd.DataFrame) or len(df) == 0 \
                or not isinstance(bar_day, pd.DatetimeIndex) \
                or len(bar_day) != len(df):
            # bar_day is a trading-day DatetimeIndex; a list of
            # strings/unhashables grouped into junk keys (or
            # crashed) — absent, never fabricated days.  An
            # unordered/NaT day sequence has no honest day order.
            return {}
        if bar_day.hasnans or not bar_day.is_monotonic_increasing \
                or (bar_day.tz is not None
                    and not _trusted(bar_day.tz)):
            return {}
        try:
            if not (bar_day == bar_day.normalize()).all():
                return {}  # noon keys are not day stamps
        except Exception:  # noqa: BLE001
            return {}
        if isinstance(df.index, pd.DatetimeIndex):
            # Day keys must belong to the bars' own clock: a
            # foreign (2030) key sequence over 2026 bars minted
            # daily bias under invented days (reader-12a).
            # Trading-day keys sit within ~a day of the bar.
            try:
                _bd = bar_day.tz_convert("UTC") \
                    if bar_day.tz is not None else bar_day
                _ix = df.index.tz_convert("UTC") \
                    if df.index.tz is not None else df.index
                if (np.abs(_bd.asi8 - _ix.asi8)
                        > 2 * 86_400_000_000_000).any():
                    return {}
            except Exception:  # noqa: BLE001
                return {}
        # Header identity + position extraction, as read()
        # (reader-9a): respelled duplicates are ambiguous.
        _positions = _hp(df.columns) \
            if not isinstance(df.columns, pd.MultiIndex) else None
        if _positions is None:
            return {}
        try:
            # Snapshot object-dress columns before cfg/value
            # callbacks can rewrite a not-yet-read column.
            if any(df.iloc[:, _positions[c]].dtype.kind
                   not in "fiu" for c in _OHLC):
                df = pd.DataFrame(vars(df)["_mgr"].copy(deep=True))
        except Exception:  # noqa: BLE001
            return {}
        cfg = ReaderConfig.sanitized(cfg) \
            if isinstance(cfg, ReaderConfig) else ReaderConfig()
        # Float frame always: string prices groupby-max
        # lexicographically ("999" > "2600"); object junk is
        # absent, Decimal/Fraction dress reads stored.  read()
        # already passes floats — this keeps direct callers
        # honest too.
        try:
            df = pd.DataFrame(
                {c: _series_price_array(
                    df.iloc[:, _positions[c]]) for c in _OHLC},
                index=df.index)
        except Exception:  # noqa: BLE001
            return {}
        # perf19 segment reduce (bar_day is monotonic, gated
        # above): identical to the groupby agg it replaces —
        # max/min skip NaN (all-NaN day reads NaN via the
        # -+inf substitution), close is the last VALID close
        # of the day (a corrupt final bar must not erase the
        # day's close / EMA tilt; inf counts, then the mask
        # below absents it).  reduceat/where return fresh
        # writable arrays, so the Copy-on-Write read-only
        # to_numpy trap (owner live 2026-12-17) cannot bite;
        # input columns are never mutated.
        _h = df["high"].to_numpy(dtype=float).copy()
        _l = df["low"].to_numpy(dtype=float).copy()
        _c = df["close"].to_numpy(dtype=float).copy()
        _o = df["open"].to_numpy(dtype=float)
        # Full-bar geometry (reader-12a): an open/close outside
        # [low, high] is a corrupt bar; it must not aggregate
        # into a daily swing/bias from its surviving columns.
        _bad_bar = ~(np.isfinite(_o) & np.isfinite(_h)
                     & np.isfinite(_l) & np.isfinite(_c)
                     & (_l <= _o) & (_o <= _h)
                     & (_l <= _c) & (_c <= _h))
        if _bad_bar.any():
            _h[_bad_bar] = np.nan
            _l[_bad_bar] = np.nan
            _c[_bad_bar] = np.nan
        _keys = bar_day.asi8
        _starts = np.flatnonzero(np.concatenate(
            ([True], _keys[1:] != _keys[:-1])))
        days = [bar_day[_s] for _s in _starts]
        d_high = np.maximum.reduceat(
            np.where(np.isnan(_h), -np.inf, _h), _starts)
        d_low = np.minimum.reduceat(
            np.where(np.isnan(_l), np.inf, _l), _starts)
        d_high = np.where(np.isneginf(d_high), np.nan, d_high)
        d_low = np.where(np.isposinf(d_low), np.nan, d_low)
        _ends = np.concatenate((_starts[1:], [len(_c)]))
        _valid = np.flatnonzero(~np.isnan(_c))
        _pos = np.searchsorted(_valid, _ends, side="left") - 1
        d_close = np.full(len(_starts), np.nan)
        if len(_valid):
            _hit = (_pos >= 0) & (_valid[np.maximum(_pos, 0)]
                                   >= _starts)
            d_close[_hit] = _c[_valid[_pos[_hit]]]
        # Direct-caller seam (read() passes sound/NaN bars): an
        # inf/non-positive/inverted daily bar is absent — an inf
        # close broke every swing and flipped the daily trend.
        for _arr in (d_high, d_low, d_close):
            _arr[~(np.isfinite(_arr) & (_arr > 0))] = np.nan
        _inverted = d_high < d_low
        d_high[_inverted] = np.nan
        d_low[_inverted] = np.nan
        d_close[(d_close > d_high) | (d_close < d_low)] = np.nan
        # Magnitude seam at daily scale too: unit-corruption days
        # (1e6 inside a 3700 frame) minted a daily swing/bias for
        # direct callers.  read() bars already passed the intraday
        # seam, so honest aggregates are unchanged.
        _geom = np.isfinite(d_high) & np.isfinite(d_low) \
            & np.isfinite(d_close) & (d_high >= d_low) \
            & (d_close <= d_high) & (d_close >= d_low)
        _ok = _scale(d_high, d_low, d_close, _geom)
        if int(_ok.sum()) * 2 <= len(days):
            # Majority-absent days: a foreign-scale head minted
            # the daily bias for every honest day after it.
            return {}
        d_high[~_ok] = np.nan
        d_low[~_ok] = np.nan
        d_close[~_ok] = np.nan
        d_ema = indicators.ema(d_close, cfg.daily_ema_period)
        n = cfg.daily_fractal_n

        d_hi_flags = _swing_flags(d_high, n, "high").tolist()
        d_lo_flags = _swing_flags(d_low, n, "low").tolist()
        snaps: dict = {}
        trend = "range"
        last_sh: float | None = None
        last_sl: float | None = None
        sh_broken = sl_broken = True
        for j, day in enumerate(days):
            # snapshot for day j: state after completing days 0..j-1
            if trend == "up":
                bias = 1
            elif trend == "down":
                bias = -1
            elif j >= cfg.daily_min_days and np.isfinite(d_ema[j - 1]):
                diff = d_close[j - 1] - d_ema[j - 1]
                bias = 1 if diff > 0 else -1 if diff < 0 else 0
            else:
                bias = 0
            snaps[day] = (bias, trend, last_sh, last_sl)

            # complete day j: fractal swing centred at j-n confirms now
            i = j - n
            if i >= n:
                if d_hi_flags[i]:
                    last_sh, sh_broken = float(d_high[i]), False
                if d_lo_flags[i]:
                    last_sl, sl_broken = float(d_low[i]), False
            # daily structure break on day j's close
            if last_sh is not None and not sh_broken \
                    and d_close[j] > last_sh * (1.0 + 1e-12):
                trend = "up"
                sh_broken = True
            elif last_sl is not None and not sl_broken \
                    and d_close[j] < last_sl * (1.0 - 1e-12):
                trend = "down"
                sl_broken = True
        return snaps

    # -- helpers -------------------------------------------------------------
    def _add_pool(self, pools: list[LiquidityPool], price: float, side: str,
                  t: int, atr_t: float, cfg: ReaderConfig) -> None:
        # Degenerate pool is absent: a NaN/inf/bool/huge/off-scale
        # price or a lying-junk side minted a phantom level, and
        # an inf ATR/tolerance fused a far pool into a real one,
        # destroying it.  Values are canonicalized once.
        # Materialize existing pools before any price/cfg/pool
        # callback can append a forged merge target.
        _existing = list(_items(pools)) \
            if isinstance(pools, list) else []
        if type(side) is not str:
            side = _canon_str(side)
        t = _canon_t(t)
        price_f = _price_fin(price)
        if not isinstance(pools, list) or side not in ("bsl", "ssl") \
                or price_f is None or t is None or t < 0:
            return
        # perf17 exact-plain config/atr; junk canonicalizes.
        tol_f = None
        if type(cfg) is ReaderConfig:
            try:
                _tol = cfg.pool_merge_tol_atr
            except Exception:  # noqa: BLE001
                _tol = None
            if type(_tol) is float and math.isfinite(_tol) \
                    and _tol >= 0:
                tol_f = min(_tol, 2.0)  # sanitized cap
        if tol_f is None:
            try:
                tol_atr = getattr(cfg, "pool_merge_tol_atr", None)
            except Exception:  # noqa: BLE001
                tol_atr = None
            tol_f = _fin(tol_atr)
            if tol_f is None or tol_f < 0:
                tol_f = ReaderConfig().pool_merge_tol_atr
            tol_f = min(tol_f, 2.0)  # sanitized cap
        if type(atr_t) is float:
            tol = tol_f * atr_t if math.isfinite(atr_t) \
                and atr_t > 0 else 0.0
        else:
            atr_f = _fin(atr_t)
            tol = tol_f * atr_f if atr_f is not None \
                and atr_f > 0 else 0.0
        for p in _existing:
            # perf17 exact-plain pool (identical bounds); any
            # non-exact field falls through to canonicalization.
            if type(p) is LiquidityPool:
                p_side, p_price = p.side, p.price
                p_strength = p.strength
                if type(p_side) is str and type(p_price) is float \
                        and type(p_strength) is int:
                    if p.swept_at is not None \
                            or p.cleared_at is not None \
                            or p_side != side \
                            or not _ABS_PRICE_MIN <= p_price \
                            <= _ABS_PRICE_MAX or p_strength < 1 \
                            or type(p.created_at) is not int \
                            or not 0 <= p.created_at <= t:
                        # A future-stamped pool is absent: it
                        # must not absorb the honest mint.
                        continue
                    if abs(p_price - price_f) <= tol:
                        try:
                            p.strength = min(p_strength + 1, 1_000_000)
                            p.price = max(p_price, price_f) \
                                if side == "bsl" \
                                else min(p_price, price_f)
                        except Exception:  # noqa: BLE001
                            return  # frozen merge target
                        return
                    continue
            try:
                if p.swept_at is not None or p.cleared_at is not None:
                    continue
                p_side, p_price, p_strength = p.side, p.price, p.strength
                p_created = p.created_at
            except Exception:  # noqa: BLE001, S112
                continue
            p_price_f = _price_fin(p_price)
            p_strength_i = _canon_int(p_strength)
            p_created_i = _canon_int(p_created)
            if _canon_str(p_side) != side or p_price_f is None \
                    or p_strength_i is None or p_strength_i < 1 \
                    or p_created_i is None \
                    or not 0 <= p_created_i <= t:
                continue
            if abs(p_price_f - price_f) <= tol:
                try:
                    p.strength = min(p_strength_i + 1, 1_000_000)
                    p.price = max(p_price_f, price_f) \
                        if side == "bsl" else min(p_price_f, price_f)
                except Exception:  # noqa: BLE001
                    return  # frozen merge target: no duplicate mint
                return
        try:
            # list.append: an evil append override silently
            # discarded the pool while the caller saw success.
            list.append(pools, LiquidityPool(
                price=price_f, side=side, strength=1, created_at=t))
        except Exception:  # noqa: BLE001
            return  # boom container is absent, never a crash

    def _make_order_block(self, event: StructureEvent, t: int,
                          open_: np.ndarray, high: np.ndarray,
                          low: np.ndarray, close: np.ndarray,
                          br: np.ndarray, cfg: ReaderConfig) -> OrderBlock | None:
        # Materialize every input before any event/value/cfg
        # callback can rewrite a not-yet-read input (a float
        # callback in open_ rewrote high[4] to 9999).
        def _snap_in(v):
            if isinstance(v, (list, tuple)):
                return list(_items(v))
            if isinstance(v, np.ndarray) and v.dtype.kind in "OU":
                return v.view(np.ndarray).copy()
            if np.ma.isMaskedArray(v):
                return v.copy()
            if isinstance(v, pd.Series) and v.dtype.kind not in "fiu":
                return list(v)
            return v

        open_, high, low, close, br = (
            _snap_in(open_), _snap_in(high), _snap_in(low),
            _snap_in(close), _snap_in(br))
        # Degenerate event/bar is absent: direction=True minted a
        # bullish OB, t past the arrays crashed, and a NaN-high
        # opposite candle minted a NaN-top zone.
        # Materialize every input before any event/value/cfg
        # callback can rewrite a not-yet-read input (a float
        # callback in open_ rewrote high[4] to 9999).
        def _snap_in(v):
            if isinstance(v, (list, tuple)):
                return list(_items(v))
            if isinstance(v, np.ndarray) and v.dtype.kind in "OU":
                return v.view(np.ndarray).copy()
            if np.ma.isMaskedArray(v):
                return v.copy()
            if isinstance(v, pd.Series) and v.dtype.kind not in "fiu":
                return list(v)
            return v

        open_, high, low, close, br = (
            _snap_in(open_), _snap_in(high), _snap_in(low),
            _snap_in(close), _snap_in(br))
        # perf17 exact-plain event; junk canonicalizes.
        if type(event) is StructureEvent \
                and type(event.direction) is int \
                and type(event.kind) is str:
            d, kind = event.direction, event.kind
        else:
            try:
                d = _canon_int(getattr(event, "direction", None))
                kind = _canon_str(getattr(event, "kind", None))
            except Exception:  # noqa: BLE001
                return None
        t = _canon_t(t)
        try:
            _ev_idx = _canon_int(getattr(event, "index", None))
            _ev_level = _price_fin(getattr(event, "level", None))
        except Exception:  # noqa: BLE001
            return None
        # The event must be THIS bar's break at a real level
        # (reader-12a): an old/foreign-scale event minted an
        # OB from a leg it never broke.
        if d not in (1, -1) or kind not in ("BOS", "CHOCH") \
                or t is None or t < 0 or _ev_idx != t \
                or _ev_level is None:
            return None
        # perf17: an exact float64 1-D array is read in place
        # (this function never mutates its arrays; _float_array
        # would copy all five per structure break).  Anything
        # else takes the canonical coercion.
        if type(open_) is not np.ndarray or open_.ndim != 1 \
                or open_.dtype.kind != "f" \
                or open_.dtype.itemsize != 8:
            open_ = _price_array(open_)
        if type(high) is not np.ndarray or high.ndim != 1 \
                or high.dtype.kind != "f" \
                or high.dtype.itemsize != 8:
            high = _price_array(high)
        if type(low) is not np.ndarray or low.ndim != 1 \
                or low.dtype.kind != "f" \
                or low.dtype.itemsize != 8:
            low = _price_array(low)
        if type(close) is not np.ndarray or close.ndim != 1 \
                or close.dtype.kind != "f" \
                or close.dtype.itemsize != 8:
            close = _price_array(close)
        if type(br) is not np.ndarray or br.ndim != 1 \
                or br.dtype.kind != "f" or br.dtype.itemsize != 8:
            br = _price_array(br)
        if t >= min(len(open_), len(high), len(low), len(close), len(br)):
            return None
        disp_min = ob_search = None
        if type(cfg) is ReaderConfig:
            try:
                _dm, _os = cfg.displacement_min, cfg.ob_search
            except Exception:  # noqa: BLE001
                _dm = _os = None
            if type(_dm) is float and math.isfinite(_dm) \
                    and _dm > 0:
                disp_min = _dm
            if type(_os) is int and _os >= 0:
                ob_search = _os
        if disp_min is None or ob_search is None:
            try:
                if disp_min is None:
                    disp_min = _fin(getattr(
                        cfg, "displacement_min", None))
                if ob_search is None:
                    ob_search = _canon_int(getattr(
                        cfg, "ob_search", None))
            except Exception:  # noqa: BLE001
                disp_min = ob_search = None
        if disp_min is None or disp_min <= 0:
            disp_min = ReaderConfig().displacement_min
        if ob_search is None or ob_search < 0:
            ob_search = ReaderConfig().ob_search
        ob_search = min(ob_search, 100_000)
        # strongest displacement bar in the leg, same direction as the break
        m, best = None, float(disp_min)
        for k in range(max(0, t - ob_search), t + 1):
            # An inf body ratio is absent evidence, not the
            # strongest displacement leg on the frame; neither
            # is a forged body ratio on a corrupt candle
            # (NaN/inverted/outside-geometry displacement bar).
            if math.isfinite(br[k]) and d * br[k] >= best \
                    and math.isfinite(open_[k]) \
                    and math.isfinite(high[k]) \
                    and math.isfinite(low[k]) \
                    and math.isfinite(close[k]) \
                    and _ABS_PRICE_MIN <= low[k] \
                    and high[k] <= _ABS_PRICE_MAX \
                    and low[k] <= min(open_[k], close[k]) \
                    and max(open_[k], close[k]) <= high[k]:
                m, best = k, d * br[k]
        if m is None:
            return None
        # last opposite candle before the displacement bar
        for j in range(m, max(-1, m - ob_search - 1), -1):
            top, bottom = float(high[j]), float(low[j])
            if not (math.isfinite(top) and math.isfinite(bottom)
                    and top >= bottom
                    and _ABS_PRICE_MIN <= bottom
                    and top <= _ABS_PRICE_MAX
                    and top >= max(open_[j], close[j])
                    and bottom <= min(open_[j], close[j])):
                continue
            if not (_near_ref(top, _ev_level)
                    and _near_ref(bottom, _ev_level)):
                continue
            if d == 1 and close[j] < open_[j]:
                return OrderBlock(top=top, bottom=bottom,
                                  direction=+1, created_at=t, candle_index=j)
            if d == -1 and close[j] > open_[j]:
                return OrderBlock(top=top, bottom=bottom,
                                  direction=-1, created_at=t, candle_index=j)
        return None

    def _snapshot(self, *, t, ts, close, atr, trend, swing_highs, swing_lows,
                  pools, fvgs, obs, last_event, last_sweep, atr_pct, momentum,
                  body, bull_disp, bear_disp, session, killzone, sess_hi,
                  sess_lo, high, low, trend_since=None, bull_disp_age=None,
                  bear_disp_age=None, bull_disp_fvg_age=None,
                  bear_disp_fvg_age=None, daily_trend="range", daily_bias=0,
                  daily_swing_high=None, daily_swing_low=None,
                  ema_stack=0, flips=None, cfg=None,
                  _range="unset", _trusted=_trusted_tz) -> MarketState:
        # Degenerate snapshot inputs are absent/neutral, never
        # fabricated state and never a crash.  Every value is
        # canonicalized once (plain float/int/str) and every
        # structure materialized as a validated plain object:
        # a lying subclass (EvilStr == everything, EvilInt(999)
        # == 1), a boom property, or a TOCTOU attribute that
        # turns inf after validation cannot reach consumers,
        # and a later sweep/mitigation cannot rewrite history.
        # Read-path values are sound and pass through unchanged.
        # perf17 exact-plain fast paths below (identical bounds);
        # any non-exact field falls through to the full
        # canonicalization (junk verdicts unchanged).
        t_i = _canon_t(t)
        t = t_i if t_i is not None else 0
        # Materialize every container before any attribute/
        # value/cfg callback can append forged structures to
        # the caller's lists mid-snapshot (reader-10a).
        swing_highs = list(swing_highs) \
            if type(swing_highs) in (list, tuple) \
            else _items(swing_highs)
        swing_lows = list(swing_lows) \
            if type(swing_lows) in (list, tuple) \
            else _items(swing_lows)
        pools = list(pools) if type(pools) in (list, tuple) \
            else _items(pools)
        fvgs = list(fvgs) if type(fvgs) in (list, tuple) \
            else _items(fvgs)
        obs = list(obs) if type(obs) in (list, tuple) \
            else _items(obs)
        flips = list(flips) if type(flips) in (list, tuple) \
            else _items(flips)

        # Timestamp: a real clock or None (tests pass None);
        # junk/NaT/lying-datetime-subclass is absent/canonical.
        # An exact Timestamp is never NaT (NaT's type is
        # NaTType) and an exact datetime is never NaT, so the
        # read path skips the pd.isna probe.
        if ts is not None:
            if type(ts) is _datetime.datetime or \
                    type(ts) is pd.Timestamp:
                # A spoofed tzinfo is an untrusted clock: absent,
                # never a fabricated offset for consumers.
                if ts.tzinfo is not None \
                        and not _trusted(ts.tzinfo):
                    ts = None
            elif isinstance(ts, _datetime.datetime):
                try:
                    # Base descriptors: a subclass .hour property
                    # lies about the stored clock.
                    g = lambda name: getattr(
                        _datetime.datetime, name).__get__(ts)
                    ts = _datetime.datetime(
                        g("year"), g("month"), g("day"), g("hour"),
                        g("minute"), g("second"), g("microsecond"),
                        tzinfo=g("tzinfo"))
                    if ts.tzinfo is not None \
                            and not _trusted(ts.tzinfo):
                        ts = None
                except Exception:  # noqa: BLE001
                    ts = None
            else:
                ts = None
        if type(close) is float:
            if not _ABS_PRICE_MIN <= close <= _ABS_PRICE_MAX:
                close = float("nan")
        else:
            close_f = _price_fin(close)
            close = close_f if close_f is not None else float("nan")
        if type(atr) is float:
            if not 0 < atr <= _ABS_PRICE_MAX:
                atr = 0.0
        else:
            atr_f = _fin(atr)
            atr = atr_f if atr_f is not None \
                and 0 < atr_f <= _ABS_PRICE_MAX else 0.0
        if not math.isfinite(close) or atr > _SCALE_RATIO * close:
            atr = 0.0  # foreign-scale ATR beside the close
        if type(trend) is not str:
            trend = _canon_str(trend)
        trend = trend if trend in ("up", "down", "range") else "range"
        if type(daily_trend) is not str:
            daily_trend = _canon_str(daily_trend)
        daily_trend = daily_trend if daily_trend in (
            "up", "down", "range") else "range"
        if type(daily_bias) is not int:
            daily_bias = _canon_int(daily_bias)
        daily_bias = daily_bias if daily_bias in (-1, 0, 1) else 0
        # Trend/bias must agree (range may carry an EMA-tilt
        # bias); a forged mismatch is absent, never direction.
        if (daily_trend == "up" and daily_bias != 1) or \
                (daily_trend == "down" and daily_bias != -1):
            daily_trend, daily_bias = "range", 0
        if type(ema_stack) is not int:
            ema_stack = _canon_int(ema_stack)
        ema_stack = ema_stack if ema_stack in (-1, 0, 1) else 0
        if type(daily_swing_high) is float:
            if not _ABS_PRICE_MIN <= daily_swing_high \
                    <= _ABS_PRICE_MAX:
                daily_swing_high = None
        elif daily_swing_high is not None:
            daily_swing_high = _price_fin(daily_swing_high)
        if type(daily_swing_low) is float:
            if not _ABS_PRICE_MIN <= daily_swing_low \
                    <= _ABS_PRICE_MAX:
                daily_swing_low = None
        elif daily_swing_low is not None:
            daily_swing_low = _price_fin(daily_swing_low)
        if daily_swing_high is not None \
                and not _near_ref(daily_swing_high, close):
            daily_swing_high = None
        if daily_swing_low is not None \
                and not _near_ref(daily_swing_low, close):
            daily_swing_low = None
        if daily_swing_high is not None \
                and daily_swing_low is not None \
                and daily_swing_high < daily_swing_low:
            daily_swing_high = daily_swing_low = None
        # Ratios cap at 1e6 (sign kept; _ratio): exact floats
        # clamp inline, non-finite is 0, junk canonicalizes.
        if type(momentum) is float:
            momentum = max(-1e6, min(1e6, momentum)) \
                if math.isfinite(momentum) else 0.0
            momentum = momentum or 0.0  # -0.0 reads plain 0.0
        else:
            momentum = _ratio(momentum)
        if type(body) is float:
            body = max(-1e6, min(1e6, body)) \
                if math.isfinite(body) else 0.0
            body = body or 0.0
        else:
            body = _ratio(body)
        _bull_fin = _fin(bull_disp) is not None
        _bear_fin = _fin(bear_disp) is not None
        if type(bull_disp) is float:
            bull_disp = max(0.0, min(1e6, bull_disp)) \
                if math.isfinite(bull_disp) else 0.0
        else:
            bull_disp = max(0.0, _ratio(bull_disp))
        if type(bear_disp) is float:
            bear_disp = max(0.0, min(1e6, bear_disp)) \
                if math.isfinite(bear_disp) else 0.0
        else:
            bear_disp = max(0.0, _ratio(bear_disp))
        # Displacement is the 3-bar max including this bar: a
        # body stronger than its own displacement window is
        # dissenting evidence (reader-12a).
        if _bull_fin:
            bull_disp = max(bull_disp, body)
        if _bear_fin:
            bear_disp = max(bear_disp, -body)
        if type(sess_hi) is float:
            sess_hi_f = sess_hi if _ABS_PRICE_MIN <= sess_hi \
                <= _ABS_PRICE_MAX else None
        else:
            sess_hi_f = _price_fin(sess_hi)
        if type(sess_lo) is float:
            sess_lo_f = sess_lo if _ABS_PRICE_MIN <= sess_lo \
                <= _ABS_PRICE_MAX else None
        else:
            sess_lo_f = _price_fin(sess_lo)
        if (sess_hi_f is None) != (sess_lo_f is None) or (
                sess_hi_f is not None and sess_lo_f is not None
                and (sess_hi_f < sess_lo_f
                     or not _near_ref(sess_hi_f, close)
                     or not _near_ref(sess_lo_f, close)
                     # The session range includes this bar: a
                     # close outside it is dissenting evidence.
                     or (math.isfinite(close) and not (
                         sess_lo_f - abs(close) * 1e-12 <= close
                         <= sess_hi_f + abs(close) * 1e-12)))):
            sess_hi_f = sess_lo_f = None
        sess_hi = sess_hi_f if sess_hi_f is not None else float("nan")
        sess_lo = sess_lo_f if sess_lo_f is not None else float("nan")
        if type(session) is not str:
            session = _canon_str(session)
        session = session if session in (
            "asia", "london", "overlap", "newyork", "off") else "off"
        if type(killzone) is not bool:
            # No bool subclass exists; np.bool_ canonicalizes.
            killzone = bool(killzone) if isinstance(
                killzone, np.bool_) else False
        if trend == "range":
            trend_since = None
        elif trend_since is not None and (
                type(trend_since) is not int
                or not 0 <= trend_since <= t):
            trend_since = _age(trend_since, t)
        if bull_disp_age is not None and (
                type(bull_disp_age) is not int
                or not 0 <= bull_disp_age <= t):
            bull_disp_age = _age(bull_disp_age, t)
        if bear_disp_age is not None and (
                type(bear_disp_age) is not int
                or not 0 <= bear_disp_age <= t):
            bear_disp_age = _age(bear_disp_age, t)
        if bull_disp_fvg_age is not None and (
                type(bull_disp_fvg_age) is not int
                or not 0 <= bull_disp_fvg_age <= t):
            bull_disp_fvg_age = _age(bull_disp_fvg_age, t)
        if bear_disp_fvg_age is not None and (
                type(bear_disp_fvg_age) is not int
                or not 0 <= bear_disp_fvg_age <= t):
            bear_disp_fvg_age = _age(bear_disp_fvg_age, t)

        last_event = _sound_event(
            last_event, ("BOS", "CHOCH"), t, ref=close)
        last_sweep = _sound_event(last_sweep, None, t, ref=close)
        # Trend is derived from the last break: a trend claim
        # dissenting from it (or a flip stamp after it, with
        # no break) is absent evidence, never direction.
        if last_event is not None:
            if last_event.index == t and trend != (
                    "up" if last_event.direction == 1
                    else "down"):
                trend, trend_since = "range", None
            elif trend_since is not None \
                    and trend_since > last_event.index:
                trend_since = None
        # 00:00:30 UTC is a real asia-bucket clock, not the
        # exact-midnight date-stamp placeholder.
        if ts is not None and ts.tzinfo is not None:
            try:
                _utc = ts.astimezone(_datetime.timezone.utc)
            except Exception:  # noqa: BLE001
                _utc = None
            if _utc is not None and _utc.hour == 0 \
                    and _utc.minute == 0 and (
                        _utc.second or _utc.microsecond):
                session, killzone = "asia", False

        # cfg: the read's already-sanitized config (perf3 —
        # re-sanitizing per bar dominated the snapshot).  Only
        # range_lookback is read here; validate that one field.
        try:
            _cfg = cfg if cfg is not None else self.cfg
        except Exception:  # noqa: BLE001
            _cfg = None
        _rl = None
        if type(_cfg) is ReaderConfig:
            try:
                _v = _cfg.range_lookback
            except Exception:  # noqa: BLE001
                _v = None
            if type(_v) is int:
                _rl = _v
        if _rl is None:
            try:
                _rl = _canon_int(getattr(_cfg, "range_lookback", None))
            except Exception:  # noqa: BLE001
                _rl = None
        range_lookback = _rl if _rl is not None and _rl >= 1 \
            else ReaderConfig().range_lookback
        range_lookback = min(range_lookback, 1_000_000)
        # Age 0 claims a displacement candle THIS bar: a body
        # under the displacement threshold dissents (13a).
        try:
            _thr = _fin(getattr(_cfg, "disp_body_atr", None))
        except Exception:  # noqa: BLE001
            _thr = None
        _disp_thr = _thr if _thr is not None and _thr > 0 \
            else ReaderConfig().disp_body_atr
        if bull_disp_age == 0 and body < _disp_thr:
            bull_disp_age = None
        if bear_disp_age == 0 and body > -_disp_thr:
            bear_disp_age = None

        # Absent reads neutral 50, never NaN state; a finite
        # out-of-range percentile clamps to the 0..100 scale.
        if type(atr_pct) is float:
            atr_pct = min(100.0, max(0.0, atr_pct)) \
                if math.isfinite(atr_pct) else 50.0
        else:
            atr_pct_f = _fin(atr_pct)
            atr_pct = min(100.0, max(0.0, atr_pct_f)) \
                if atr_pct_f is not None else 50.0
        # One partition pass over pools, materializing validated
        # plain pools (order preserved, stable sort ties equal).
        _above_c: list = []
        _below_c: list = []
        _pool_seen = set()
        if math.isfinite(close):
            for p in pools:
                # perf16 exact-plain fast path (identical bounds)
                if type(p) is LiquidityPool:
                    price, side = p.price, p.side
                    strength, created = p.strength, p.created_at
                    if type(price) is float and type(side) is str \
                            and type(strength) is int \
                            and type(created) is int:
                        if p.swept_at is None \
                                and p.cleared_at is None \
                                and side in ("bsl", "ssl") \
                                and _ABS_PRICE_MIN <= price \
                                <= _ABS_PRICE_MAX \
                                and 1 <= strength <= 1_000_000 \
                                and _near_ref(price, close) \
                                and 0 <= created <= t:
                            _key = (price, side, strength, created)
                            if _key in _pool_seen:
                                continue
                            _pool_seen.add(_key)
                            pool = LiquidityPool(
                                price, side, strength, created)
                            # Side coherence: bsl rests above,
                            # ssl below (eps as in sweep seam).
                            if price > close and (
                                    side == "bsl" or price
                                    <= close * (1 + 1e-12)):
                                _above_c.append(pool)
                            elif price < close and (
                                    side == "ssl" or price
                                    >= close * (1 - 1e-12)):
                                _below_c.append(pool)
                        continue
                try:
                    if p.swept_at is not None \
                            or p.cleared_at is not None:
                        continue
                    price, side = p.price, p.side
                    strength, created = p.strength, p.created_at
                except Exception:  # noqa: BLE001, S112
                    continue
                side = _canon_str(side)
                strength, created = (_canon_int(strength),
                                     _canon_int(created))
                price_f = _price_fin(price)
                if side not in ("bsl", "ssl") or price_f is None \
                        or strength is None \
                        or not 1 <= strength <= 1_000_000 \
                        or not _near_ref(price_f, close) \
                        or created is None \
                        or not 0 <= created <= t:
                    continue
                _key = (price_f, side, strength, created)
                if _key in _pool_seen:
                    continue
                _pool_seen.add(_key)
                pool = LiquidityPool(price_f, side, strength, created)
                if price_f > close and (
                        side == "bsl"
                        or price_f <= close * (1 + 1e-12)):
                    _above_c.append(pool)
                elif price_f < close and (
                        side == "ssl"
                        or price_f >= close * (1 - 1e-12)):
                    _below_c.append(pool)
        above = sorted(_above_c, key=_POOL_PRICE)[:6]
        below = sorted(_below_c, key=_POOL_PRICE, reverse=True)[:6]

        # Dealing range from confirmed swings inside the lookback;
        # read() passes its monotonic-deque fronts as _range (a
        # tuple, or None when either side is empty and the window
        # fallback applies).  External callers omit it.  A junk
        # _range pair is absent — window fallback, never a crash.
        _unset = _range == "unset" if type(_range) is str else (
            _range is not None
            and type(_range) not in (list, tuple)
            and _canon_str(_range) == "unset")
        if _unset:
            hs = [s.price
                  for s in _sound_swings(swing_highs, "high", t,
                                         ref=close)
                  if s.index >= t - range_lookback]
            ls = [s.price
                  for s in _sound_swings(swing_lows, "low", t,
                                         ref=close)
                  if s.index >= t - range_lookback]
            _range = (max(hs), min(ls)) if hs and ls else None
        r_hi = r_lo = None
        # Stored pair, not an evil tuple's __iter__ forgery.
        _pair = _items(_range) if isinstance(
            _range, (list, tuple)) else None
        if _pair is not None and len(_pair) == 2:
            _hi_f, _lo_f = _price_fin(_pair[0]), _price_fin(_pair[1])
            if _hi_f is not None and _lo_f is not None \
                    and _hi_f >= _lo_f \
                    and _near_ref(_hi_f, close) \
                    and _near_ref(_lo_f, close):
                r_hi, r_lo = _hi_f, _lo_f
        if r_hi is None:
            w = slice(max(0, t - 50), t + 1)
            _hw_all, _lw_all = _price_array(high), _price_array(low)
            # Arrays that do not reach bar t cannot speak for
            # its range: a 1-bar 9999 array minted a dealing
            # range beside a 3700 close at t=50 (reader-11a).
            if len(_hw_all) <= t or len(_lw_all) <= t:
                _hw_all = _lw_all = np.full(0, np.nan)
            hw = _hw_all[w]
            lw = _lw_all[w]
            # Absent close: the window's own bars are still
            # evidence, bounded by the absolute price guard —
            # an empty band nuked an honest range to NaN
            # beside a corrupt close (battery59).
            _band = (close / _SCALE_RATIO, close * _SCALE_RATIO) \
                if math.isfinite(close) else \
                (_ABS_PRICE_MIN, _ABS_PRICE_MAX)
            hw = hw[np.isfinite(hw) & (hw >= _band[0])
                    & (hw <= _band[1])]
            lw = lw[np.isfinite(lw) & (lw >= _band[0])
                    & (lw <= _band[1])]
            r_hi = float(np.max(hw)) if len(hw) else float("nan")
            r_lo = float(np.min(lw)) if len(lw) else float("nan")
        if math.isfinite(r_hi) and math.isfinite(r_lo) and r_hi > r_lo \
                and math.isfinite(close):
            eq = min(1.0, max(0.0, (close - r_lo) / (r_hi - r_lo)))
        else:
            eq = 0.5
        zone = "premium" if eq > 0.62 else "discount" if eq < 0.38 else "equilibrium"

        if atr_pct < 30:
            vol = "compressed"
        elif atr_pct > 72:
            vol = "expanded"
        else:
            vol = "normal"

        _sh_out = _sound_swings(swing_highs, "high", t, tail=8,
                                ref=close)
        _sl_out = _sound_swings(swing_lows, "low", t, tail=8,
                                ref=close)
        # One bar cannot swing high below its swing low: both
        # voices on a crossed index are absent (reader-13a).
        _crossed = {
            s.index for s in _sh_out
            for o in _sl_out
            if o.index == s.index and s.price <= o.price}
        if _crossed:
            _sh_out = [s for s in _sh_out
                       if s.index not in _crossed]
            _sl_out = [s for s in _sl_out
                       if s.index not in _crossed]
        _fvg_out = _latest_active(fvgs, 8, t, "fvg", ref=close)
        # FVG age 0 claims a displacement gap created this
        # bar, in this direction, on a displacement body.
        if bull_disp_fvg_age == 0 and not (
                body >= _disp_thr and any(
                    g.created_at == t and g.direction == 1
                    for g in _fvg_out)):
            bull_disp_fvg_age = None
        if bear_disp_fvg_age == 0 and not (
                body <= -_disp_thr and any(
                    g.created_at == t and g.direction == -1
                    for g in _fvg_out)):
            bear_disp_fvg_age = None
        # Positional construction (perf17): the kwargs dict
        # cost ~3x the dataclass init itself, per bar.  Field
        # order is MarketState's declaration order (features
        # keeps its default); tests/test_perf17a_lane_audit.py
        # pins that order so a field insertion fails loudly.
        return MarketState(
            t, ts, close, atr, trend,
            1 if trend == "up" else -1 if trend == "down" else 0,
            _sh_out, _sl_out,
            last_event,
            (t - last_event.index) if last_event else None,
            above, below, last_sweep,
            (t - last_sweep.index) if last_sweep else None,
            _fvg_out,
            _latest_active(obs, 8, t, "ob", ref=close),
            r_hi, r_lo, eq, zone, atr_pct, vol,
            momentum, body, bull_disp, bear_disp,
            bull_disp_age, bear_disp_age,
            bull_disp_fvg_age, bear_disp_fvg_age, trend_since,
            daily_trend, daily_bias,
            daily_swing_high, daily_swing_low, ema_stack,
            _sound_flips(flips, t, ref=close),
            session, killzone,
            sess_hi, sess_lo)


    def _snapshot_trusted(self, *, t, ts, close, atr, trend,
                          swing_highs, swing_lows, pools, fvgs,
                          obs, last_event, last_sweep, atr_pct,
                          momentum, body, bull_disp, bear_disp,
                          session, killzone, sess_hi, sess_lo,
                          high, low, trend_since=None,
                          bull_disp_age=None, bear_disp_age=None,
                          bull_disp_fvg_age=None,
                          bear_disp_fvg_age=None,
                          daily_trend="range", daily_bias=0,
                          daily_swing_high=None,
                          daily_swing_low=None, ema_stack=0,
                          flips=None, cfg=None, _range="unset",
                          _trusted=_trusted_tz):
        """perf19 trusted snapshot: read()'s private fast path.

        Byte-identical to _snapshot for the exact shapes
        read() itself constructs; ANY non-exact field falls
        through to _snapshot verbatim (validation runs before
        any clamp, so delegation sees the original values).
        Read-path invariants the gate relies on: running
        lists are active-only and append-ordered; dedup keys
        are unique by construction (one pool mint per side
        per bar, merges mutate in place; one FVG/OB/flip
        mint per bar, created/broken stamp in every key;
        swing indices unique per side), so latest-8 is the
        reversed tail and pools need no dedup set — top-6 by
        heapq.nsmallest on (price, seq) is the stable
        sorted(...)[:6] incl. price ties.  Mutable
        structures are always copied (they mutate later and
        must not rewrite snapshots); swings/events are
        frozen exact objects and are shared — normal
        assignment still raises, only object.__setattr__
        forgery could rewrite a shared swing, which no
        reader/consumer path does.
        """
        def _orig():
            return self._snapshot(
                t=t, ts=ts, close=close, atr=atr, trend=trend,
                swing_highs=swing_highs, swing_lows=swing_lows,
                pools=pools, fvgs=fvgs, obs=obs,
                last_event=last_event, last_sweep=last_sweep,
                atr_pct=atr_pct, momentum=momentum, body=body,
                bull_disp=bull_disp, bear_disp=bear_disp,
                session=session, killzone=killzone,
                sess_hi=sess_hi, sess_lo=sess_lo, high=high,
                low=low, trend_since=trend_since,
                bull_disp_age=bull_disp_age,
                bear_disp_age=bear_disp_age,
                bull_disp_fvg_age=bull_disp_fvg_age,
                bear_disp_fvg_age=bear_disp_fvg_age,
                daily_trend=daily_trend, daily_bias=daily_bias,
                daily_swing_high=daily_swing_high,
                daily_swing_low=daily_swing_low,
                ema_stack=ema_stack, flips=flips, cfg=cfg,
                _range=_range)

        # ---- gate: exact read-path shapes only ----
        if type(t) is not int or not 0 <= t <= _MAX_T \
                or type(close) is not float \
                or type(atr) is not float \
                or type(atr_pct) is not float \
                or type(momentum) is not float \
                or type(body) is not float \
                or type(bull_disp) is not float \
                or type(bear_disp) is not float \
                or type(sess_hi) is not float \
                or type(sess_lo) is not float \
                or type(killzone) is not bool \
                or type(trend) is not str \
                or trend not in ("up", "down", "range") \
                or type(session) is not str \
                or session not in ("asia", "london", "overlap",
                                   "newyork", "off") \
                or type(daily_trend) is not str \
                or daily_trend not in ("up", "down", "range") \
                or type(daily_bias) is not int \
                or daily_bias not in (-1, 0, 1) \
                or type(ema_stack) is not int \
                or ema_stack not in (-1, 0, 1) \
                or type(swing_highs) is not list \
                or type(swing_lows) is not list \
                or type(pools) is not list \
                or type(fvgs) is not list \
                or type(obs) is not list \
                or type(flips) is not list \
                or type(high) is not np.ndarray \
                or high.ndim != 1 or high.dtype != np.float64 \
                or len(high) <= t \
                or type(low) is not np.ndarray \
                or low.ndim != 1 or low.dtype != np.float64 \
                or len(low) <= t \
                or not (_range is None
                        or (type(_range) is tuple
                            and len(_range) == 2
                            and type(_range[0]) is float
                            and type(_range[1]) is float)) \
                or not (daily_swing_high is None
                        or type(daily_swing_high) is float) \
                or not (daily_swing_low is None
                        or type(daily_swing_low) is float):
            return _orig()
        if ts is not None:
            if type(ts) is not pd.Timestamp \
                    and type(ts) is not _datetime.datetime:
                return _orig()
            if ts.tzinfo is not None \
                    and not _trusted(ts.tzinfo):
                return _orig()
        for _age_v in (trend_since, bull_disp_age, bear_disp_age,
                       bull_disp_fvg_age, bear_disp_fvg_age):
            if _age_v is not None and not (
                    type(_age_v) is int and 0 <= _age_v <= t):
                return _orig()
        # perf21a: _near_ref(price, close) band once — an
        # out-of-abs-range close judges nothing near (empty
        # band), exactly _near_ref's verdict per price.
        if _ABS_PRICE_MIN <= close <= _ABS_PRICE_MAX:
            _blo, _bhi = close / _SCALE_RATIO, \
                close * _SCALE_RATIO
        else:
            _blo, _bhi = 1.0, -1.0
        # events: exact objects or absent; unsound -> None,
        # exactly as _sound_event's exact path verdicts.
        ev = last_event
        if ev is not None:
            if type(ev) is not StructureEvent \
                    or type(ev.index) is not int \
                    or type(ev.kind) is not str \
                    or type(ev.direction) is not int \
                    or type(ev.level) is not float:
                return _orig()
            if ev.direction not in (1, -1) \
                    or not 0 <= ev.index <= t \
                    or not _ABS_PRICE_MIN <= ev.level \
                    <= _ABS_PRICE_MAX \
                    or not (_blo <= ev.level <= _bhi) \
                    or not _fresh_beyond(ev.index, ev.direction,
                                         ev.level, t, close) \
                    or ev.kind not in ("BOS", "CHOCH"):
                ev = None
        sw = last_sweep
        if sw is not None:
            if type(sw) is not SweepEvent \
                    or type(sw.index) is not int \
                    or type(sw.direction) is not int \
                    or type(sw.level) is not float \
                    or type(sw.extreme) is not float:
                return _orig()
            if sw.direction not in (1, -1) \
                    or not 0 <= sw.index <= t \
                    or not _ABS_PRICE_MIN <= sw.level \
                    <= _ABS_PRICE_MAX \
                    or not (_blo <= sw.level <= _bhi) \
                    or not _fresh_beyond(sw.index, sw.direction,
                                         sw.level, t, close) \
                    or not (_blo <= sw.extreme <= _bhi) \
                    or not _ABS_PRICE_MIN <= sw.extreme \
                    <= _ABS_PRICE_MAX \
                    or (sw.direction == 1 and not sw.extreme
                        < sw.level * (1.0 - 1e-12)) \
                    or (sw.direction == -1 and not sw.extreme
                        > sw.level * (1.0 + 1e-12)):
                sw = None
        # swings: validate the shared tail-8.
        sh = swing_highs[-8:]
        sl = swing_lows[-8:]
        for _tail, _kind in ((sh, "high"), (sl, "low")):
            _seen_idx = set()
            for _s in _tail:
                if type(_s) is not SwingPoint \
                        or type(_s.price) is not float \
                        or not _ABS_PRICE_MIN <= _s.price \
                        <= _ABS_PRICE_MAX \
                        or not (_blo <= _s.price <= _bhi) \
                        or type(_s.index) is not int \
                        or _s.index in _seen_idx \
                        or type(_s.confirmed_at) is not int \
                        or type(_s.kind) is not str \
                        or _s.kind != _kind \
                        or not 0 <= _s.index < _s.confirmed_at <= t:
                    # Duplicate/foreign voices delegate: the
                    # original scans past them for honest ones.
                    return _orig()
                _seen_idx.add(_s.index)
        # pools: validate all, partition refs, heapq top-6.
        _above_c = []
        _below_c = []
        _pool_seen = set()
        if _ABS_PRICE_MIN <= close <= _ABS_PRICE_MAX:
            for _seq, _p in enumerate(pools):
                if type(_p) is not LiquidityPool \
                        or type(_p.price) is not float \
                        or not _ABS_PRICE_MIN <= _p.price \
                        <= _ABS_PRICE_MAX \
                        or type(_p.side) is not str \
                        or _p.side not in ("bsl", "ssl") \
                        or type(_p.strength) is not int \
                        or not 1 <= _p.strength <= 1_000_000 \
                        or type(_p.created_at) is not int \
                        or not 0 <= _p.created_at <= t \
                        or _p.swept_at is not None \
                        or _p.cleared_at is not None \
                        or not (_blo <= _p.price <= _bhi) \
                        or (_p.price, _p.side, _p.strength,
                            _p.created_at) in _pool_seen \
                        or (_p.side == "ssl" and _p.price
                            > close * (1 + 1e-12)) \
                        or (_p.side == "bsl" and _p.price
                            < close * (1 - 1e-12)):
                    return _orig()
                _pool_seen.add((_p.price, _p.side, _p.strength,
                                _p.created_at))
                if _p.price > close:
                    _above_c.append((_p.price, _seq, _p))
                elif _p.price < close:
                    _below_c.append((-_p.price, _seq, _p))
        # zones: validate the latest-8 tail (original scans
        # newest-first collecting valid actives; an invalid
        # in the tail delegates wholesale).
        _seen_created = set()
        for _g in fvgs[-8:]:
            if type(_g) is not FairValueGap \
                    or type(_g.top) is not float \
                    or type(_g.bottom) is not float \
                    or not _ABS_PRICE_MIN <= _g.top \
                    <= _ABS_PRICE_MAX \
                    or not _ABS_PRICE_MIN <= _g.bottom \
                    <= _ABS_PRICE_MAX \
                    or _g.top <= _g.bottom \
                    or type(_g.direction) is not int \
                    or _g.direction not in (1, -1) \
                    or type(_g.created_at) is not int \
                    or _g.created_at in _seen_created \
                    or not (_blo <= _g.top <= _bhi) \
                    or not (_blo <= _g.bottom <= _bhi) \
                    or (_g.created_at == t
                        and math.isfinite(close) and (
                            (_g.direction == 1 and _g.top
                             > close * (1.0 + 1e-12))
                            or (_g.direction == -1 and _g.bottom
                                < close * (1.0 - 1e-12)))) \
                    or not 0 <= _g.created_at <= t \
                    or _g.mitigated_at is not None:
                return _orig()
            _seen_created.add(_g.created_at)
        _seen_created = set()
        for _o in obs[-8:]:
            if type(_o) is not OrderBlock \
                    or type(_o.top) is not float \
                    or type(_o.bottom) is not float \
                    or not _ABS_PRICE_MIN <= _o.top \
                    <= _ABS_PRICE_MAX \
                    or not _ABS_PRICE_MIN <= _o.bottom \
                    <= _ABS_PRICE_MAX \
                    or _o.top < _o.bottom \
                    or type(_o.direction) is not int \
                    or _o.direction not in (1, -1) \
                    or type(_o.created_at) is not int \
                    or not 0 <= _o.created_at <= t \
                    or type(_o.candle_index) is not int \
                    or _o.created_at in _seen_created \
                    or not (_blo <= _o.top <= _bhi) \
                    or not (_blo <= _o.bottom <= _bhi) \
                    or not 0 <= _o.candle_index <= _o.created_at \
                    or _o.mitigated_at is not None:
                return _orig()
            _seen_created.add(_o.created_at)
        _seen_broken = set()
        for _f in flips:
            if type(_f) is not FlipLevel \
                    or type(_f.price) is not float \
                    or not _ABS_PRICE_MIN <= _f.price \
                    <= _ABS_PRICE_MAX \
                    or type(_f.direction) is not int \
                    or _f.direction not in (1, -1) \
                    or type(_f.broken_at) is not int \
                    or type(_f.swing_index) is not int \
                    or _f.broken_at in _seen_broken \
                    or not (_blo <= _f.price <= _bhi) \
                    or not _fresh_beyond(_f.broken_at,
                                         _f.direction, _f.price,
                                         t, close) \
                    or not 0 <= _f.swing_index <= _f.broken_at <= t \
                    or _f.active is not True:
                return _orig()
            _seen_broken.add(_f.broken_at)

        # Dissent gates (reader-13a): _snapshot's verdicts
        # are not the identity on these shapes, so delegate
        # verbatim instead of minting/constructing past them.
        if ev is not None and (
                (ev.index == t and trend != (
                    "up" if ev.direction == 1 else "down"))
                or (trend_since is not None
                    and trend_since > ev.index)):
            return _orig()
        if math.isfinite(close) and _ABS_PRICE_MIN <= sess_hi \
                <= _ABS_PRICE_MAX and _ABS_PRICE_MIN <= sess_lo \
                <= _ABS_PRICE_MAX and sess_hi >= sess_lo and not (
                    sess_lo - abs(close) * 1e-12 <= close
                    <= sess_hi + abs(close) * 1e-12):
            return _orig()
        if (bull_disp_age == 0 and body < 1.0) or (
                bear_disp_age == 0 and body > -1.0):
            return _orig()
        if bull_disp_fvg_age == 0 and not (
                body >= 1.0 and any(
                    type(g) is FairValueGap
                    and g.created_at == t and g.direction == 1
                    for g in fvgs[-8:])):
            return _orig()
        if bear_disp_fvg_age == 0 and not (
                body <= -1.0 and any(
                    type(g) is FairValueGap
                    and g.created_at == t and g.direction == -1
                    for g in fvgs[-8:])):
            return _orig()
        if any(o.index == s_.index and s_.price <= o.price
               for s_ in sh for o in sl):
            return _orig()
        if ts is not None and ts.tzinfo is not None:
            try:
                _utc = ts.astimezone(_datetime.timezone.utc)
            except Exception:  # noqa: BLE001
                return _orig()
            if _utc.hour == 0 and _utc.minute == 0 and (
                    _utc.second or _utc.microsecond):
                return _orig()

        # ---- scalar clamps, replicated exactly ----
        if not _ABS_PRICE_MIN <= close <= _ABS_PRICE_MAX:
            close = float("nan")
        if not 0 < atr <= _ABS_PRICE_MAX:
            atr = 0.0
        if not math.isfinite(close) or atr > _SCALE_RATIO * close:
            atr = 0.0
        if (daily_trend == "up" and daily_bias != 1) or \
                (daily_trend == "down" and daily_bias != -1):
            daily_trend, daily_bias = "range", 0
        if daily_swing_high is not None and not (
                _ABS_PRICE_MIN <= daily_swing_high
                <= _ABS_PRICE_MAX
                and (_blo <= daily_swing_high <= _bhi)):
            daily_swing_high = None
        if daily_swing_low is not None and not (
                _ABS_PRICE_MIN <= daily_swing_low
                <= _ABS_PRICE_MAX
                and (_blo <= daily_swing_low <= _bhi)):
            daily_swing_low = None
        if daily_swing_high is not None \
                and daily_swing_low is not None \
                and daily_swing_high < daily_swing_low:
            daily_swing_high = daily_swing_low = None
        momentum = (max(-1e6, min(1e6, momentum))
                    if math.isfinite(momentum) else 0.0) or 0.0
        body = (max(-1e6, min(1e6, body))
                if math.isfinite(body) else 0.0) or 0.0
        _bull_fin = math.isfinite(bull_disp)
        _bear_fin = math.isfinite(bear_disp)
        bull_disp = max(0.0, min(1e6, bull_disp)) \
            if _bull_fin else 0.0
        bear_disp = max(0.0, min(1e6, bear_disp)) \
            if _bear_fin else 0.0
        if _bull_fin:
            bull_disp = max(bull_disp, body)
        if _bear_fin:
            bear_disp = max(bear_disp, -body)
        _shi = sess_hi if _ABS_PRICE_MIN <= sess_hi \
            <= _ABS_PRICE_MAX else None
        _slo = sess_lo if _ABS_PRICE_MIN <= sess_lo \
            <= _ABS_PRICE_MAX else None
        if (_shi is None) != (_slo is None) or (
                _shi is not None and _slo is not None
                and (_shi < _slo or not (_blo <= _shi <= _bhi)
                     or not (_blo <= _slo <= _bhi))):
            _shi = _slo = None
        sess_hi = _shi if _shi is not None else float("nan")
        sess_lo = _slo if _slo is not None else float("nan")
        if trend == "range":
            trend_since = None
        atr_pct = min(100.0, max(0.0, atr_pct)) \
            if math.isfinite(atr_pct) else 50.0
        # perf22a: small partitions sort faster than
        # nsmallest; identical stable top-6 either way
        # (seq breaks every price tie).
        _top_above = sorted(_above_c)[:6] \
            if len(_above_c) <= 12 \
            else heapq.nsmallest(6, _above_c)
        _top_below = sorted(_below_c)[:6] \
            if len(_below_c) <= 12 \
            else heapq.nsmallest(6, _below_c)
        above = [_mint_pool(_x[2]) for _x in _top_above]
        below = [_mint_pool(_x[2]) for _x in _top_below]
        r_hi = r_lo = None
        if _range is not None:
            _a, _b = _range
            if _ABS_PRICE_MIN <= _a <= _ABS_PRICE_MAX \
                    and _ABS_PRICE_MIN <= _b <= _ABS_PRICE_MAX \
                    and (_blo <= _a <= _bhi) \
                    and (_blo <= _b <= _bhi) and _a >= _b:
                r_hi, r_lo = _a, _b
        if r_hi is None:
            _w = slice(max(0, t - 50), t + 1)
            _hw = high[_w]
            _lw = low[_w]
            # Absent close: the window's own bars are still
            # evidence, bounded by the absolute price guard —
            # an empty band nuked an honest range to NaN
            # beside a corrupt close (battery59).
            _band = (close / _SCALE_RATIO, close * _SCALE_RATIO) \
                if math.isfinite(close) else \
                (_ABS_PRICE_MIN, _ABS_PRICE_MAX)
            _hw = _hw[np.isfinite(_hw) & (_hw >= _band[0])
                      & (_hw <= _band[1])]
            _lw = _lw[np.isfinite(_lw) & (_lw >= _band[0])
                      & (_lw <= _band[1])]
            r_hi = float(np.max(_hw)) if len(_hw) \
                else float("nan")
            r_lo = float(np.min(_lw)) if len(_lw) \
                else float("nan")
        if math.isfinite(r_hi) and math.isfinite(r_lo) \
                and r_hi > r_lo and math.isfinite(close):
            eq = min(1.0, max(0.0, (close - r_lo) / (r_hi - r_lo)))
        else:
            eq = 0.5
        zone = "premium" if eq > 0.62 else \
            "discount" if eq < 0.38 else "equilibrium"
        vol = "compressed" if atr_pct < 30 else \
            "expanded" if atr_pct > 72 else "normal"
        fvg_out = [_mint_fvg(_g)
                   for _g in reversed(fvgs[-8:])]
        ob_out = [_mint_ob(_o)
                  for _o in reversed(obs[-8:])]
        flip_out = [_mint_flip(_f) for _f in flips]
        bias = 1 if trend == "up" else \
            -1 if trend == "down" else 0
        # perf22a trusted mint: everything above already
        # validated/clamped exactly as MarketState.__post_init__
        # would (its fast path then re-judged every structure
        # through _evidence_list/_coherent_claims — half the
        # read).  Mint directly ONLY where that re-judgment is
        # provably the identity: coherent session clock (else
        # the slow path re-derives it), range/session pairs
        # exact-or-both-NaN with hi >= lo near the close, pool
        # evidence keys unique across partitions with strength
        # the bar count allows (else _evidence_list drops or
        # dissent-cancels a voice), flips inside its 512 cap.
        # Swing/FVG/OB/flip keys are unique by the gates above
        # (index/created/broken stamps), events already sound
        # or absent, scalars clamped into the fast-path bands.
        # Any miss constructs normally, defenses whole.
        _pool_keys = set()
        _pools_ok = len(flips) <= 512
        if _pools_ok:
            for _p in above + below:
                _key = (round(_p.price, 6), _p.created_at)
                if _key in _pool_keys \
                        or _p.strength > t + 1:
                    _pools_ok = False
                    break
                _pool_keys.add(_key)
        if _pools_ok and _pair_ok(r_hi, r_lo, close, _blo, _bhi) \
                and _pair_ok(sess_hi, sess_lo, close, _blo, _bhi) \
                and not (killzone
                         and session in ("off", "newyork")) \
                and _session_clock_coherent(
                    ts, session, killzone):
            return MarketState._trusted(
                t, ts, close, atr, trend, bias,
                sh, sl, ev, (t - ev.index) if ev else None,
                above, below, sw,
                (t - sw.index) if sw else None,
                fvg_out, ob_out,
                r_hi, r_lo, eq, zone, atr_pct, vol,
                momentum, body, bull_disp, bear_disp,
                bull_disp_age, bear_disp_age,
                bull_disp_fvg_age, bear_disp_fvg_age,
                trend_since, daily_trend, daily_bias,
                daily_swing_high, daily_swing_low, ema_stack,
                flip_out, session, killzone, sess_hi, sess_lo)
        return MarketState(
            t, ts, close, atr, trend, bias,
            sh, sl, ev, (t - ev.index) if ev else None,
            above, below, sw, (t - sw.index) if sw else None,
            fvg_out, ob_out,
            r_hi, r_lo, eq, zone, atr_pct, vol,
            momentum, body, bull_disp, bear_disp,
            bull_disp_age, bear_disp_age,
            bull_disp_fvg_age, bear_disp_fvg_age, trend_since,
            daily_trend, daily_bias,
            daily_swing_high, daily_swing_low, ema_stack,
            flip_out, session, killzone, sess_hi, sess_lo)
