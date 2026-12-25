"""SQLite-backed setup identity and atomic trigger claims.

The database is a shared state file for processes on the same EC2 host. It
uses SQLite transactions and a UNIQUE setup_id; in-memory caches are never the
source of truth. A claimed trigger is not automatically released on timeout:
callers must reconcile broker state first, or a crash after order submission
could cause a duplicate order.

Order11c: every write and every restored row is validated
fail-closed.  Identity/direction/timestamps are exact (never
str()/int() coerced), encoded duplicate identities refuse,
incoherent geometry/times refuse, secret dress is redacted
before it persists, a divergent re-arm or event replay under a
used id is named corruption (never an idempotent no-op), and a
restored synonym-status / corrupt-payload row raises instead
of hiding from ``active()``.
"""
from __future__ import annotations

import base64
import json
import math
import os
import re
import sqlite3
import stat
import unicodedata
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

from ..state_io import loads_state_json
from .preflight import _canon, _key_canon, _redact, _respelled_keys


class SetupStoreError(RuntimeError):
    """Setup state cannot be safely read or changed."""


_STATUSES = frozenset({
    "armed", "touched", "claimed", "invalidated", "blocked",
    "order_reconciled"})
_CORE_KEYS = ("setup_id", "symbol", "strategy", "direction",
              "formation_ts", "armed_ts", "expires_at", "level",
              "zone_low", "zone_high", "stop", "structure_ts",
              "context_direction", "atr_m5", "description",
              "parent_setup_id", "zone", "cost_viability",
              "target_hierarchy", "updated_at")

_NUMBER_WORDS = {
    "zero": 0, "oh": 0, "one": 1, "two": 2, "three": 3,
    "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40,
    "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
    "ninety": 90}
_ORDINAL_WORDS = {
    "first": 1, "second": 2, "third": 3, "fourth": 4,
    "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8,
    "ninth": 9, "tenth": 10, "eleventh": 11, "twelfth": 12,
    "thirteenth": 13, "fourteenth": 14, "fifteenth": 15,
    "sixteenth": 16, "seventeenth": 17, "eighteenth": 18,
    "nineteenth": 19, "twentieth": 20, "thirtieth": 30,
    "fortieth": 40, "fiftieth": 50, "sixtieth": 60,
    "seventieth": 70, "eightieth": 80, "ninetieth": 90,
    "hundredth": 100, "thousandth": 1000}
for _tens, _tv in (("twenty", 20), ("thirty", 30),
                   ("forty", 40), ("fifty", 50),
                   ("sixty", 60), ("seventy", 70),
                   ("eighty", 80), ("ninety", 90)):
    for _unit, _uv in (("first", 1), ("second", 2),
                       ("third", 3), ("fourth", 4),
                       ("fifth", 5), ("sixth", 6),
                       ("seventh", 7), ("eighth", 8),
                       ("ninth", 9)):
        _ORDINAL_WORDS[_tens + _unit] = _tv + _uv
_ROMAN_RE = re.compile(
    r"m{0,3}(?:cm|cd|d?c{0,3})(?:xc|xl|l?x{0,3})"
    r"(?:ix|iv|v?i{0,3})")
_ROMAN_VALUES = {"i": 1, "v": 5, "x": 10, "l": 50,
                 "c": 100, "d": 500, "m": 1000}
_NUMBER_VOCAB = sorted(
    set(_NUMBER_WORDS) | set(_ORDINAL_WORDS)
    | {"hundred", "thousand", "dozen"},
    key=len, reverse=True)
_LEET_WORD = str.maketrans(
    {"0": "o", "1": "i", "3": "e", "4": "a", "5": "s",
     "7": "t", "8": "b", "@": "a", "$": "s"})


def _roman_value(token: str) -> int | None:
    if not token or not _ROMAN_RE.fullmatch(token):
        return None
    total, prev = 0, 0
    for char in reversed(token):
        value = _ROMAN_VALUES[char]
        total = total - value if value < prev else total + value
        prev = max(prev, value)
    return total or None


def _segment_number(token: str) -> list[str] | None:
    """Concatenated number words ("twentyone", "onehundred",
    "onetwo") segmented whole — order13c: the concatenated
    spelling armed beside the digit identity."""
    out, rest = [], token
    while rest:
        for word in _NUMBER_VOCAB:
            if rest.startswith(word) and len(word) < len(token):
                out.append(word)
                rest = rest[len(word):]
                break
        else:
            return None
    return out if len(out) > 1 else None


def _number_at(tokens, i):
    """(value, consumed) for a number-word / ordinal / roman /
    dozen / hundred-thousand composition at tokens[i]."""
    token = tokens[i]
    if token == "a" and i + 1 < len(tokens) \
            and tokens[i + 1] == "dozen":
        return 12, 2
    if token == "dozen":
        return 12, 1
    if token in _ORDINAL_WORDS:
        return _ORDINAL_WORDS[token], 1
    roman = _roman_value(token)
    if roman is not None:
        return roman, 1
    if token not in _NUMBER_WORDS \
            and token not in ("hundred", "thousand"):
        segments = _segment_number(token)
        if segments is None:
            return None
        if all(s in _NUMBER_WORDS and _NUMBER_WORDS[s] < 10
               for s in segments):
            return int("".join(
                str(_NUMBER_WORDS[s]) for s in segments)), 1
        parsed = _number_at(segments, 0)
        if parsed is None or parsed[1] != len(segments):
            return None
        return parsed[0], 1
    total, current, consumed, seen = 0, 0, 0, False
    while i + consumed < len(tokens):
        word = tokens[i + consumed]
        if word == "and" and seen and i + consumed + 1 < len(
                tokens) and tokens[i + consumed + 1] \
                in _NUMBER_WORDS:
            consumed += 1
            continue
        if word in _NUMBER_WORDS:
            value = _NUMBER_WORDS[word]
            current += value
            consumed += 1
            seen = True
            nxt = tokens[i + consumed] \
                if i + consumed < len(tokens) else ""
            if value >= 20 and _ORDINAL_WORDS.get(nxt, 99) < 10:
                current += _ORDINAL_WORDS[nxt]
                consumed += 1
            continue
        if word == "hundred":
            current = (current or 1) * 100
            consumed += 1
            seen = True
            continue
        if word == "thousand":
            total += (current or 1) * 1000
            current = 0
            consumed += 1
            seen = True
            continue
        if seen and _ORDINAL_WORDS.get(word, 99) < 10:
            current += _ORDINAL_WORDS[word]
            consumed += 1
        break
    return (total + current, consumed) if seen else None


def _plain_number_canon(text: str) -> str:
    """Identity with number dress folded (order12c plain
    English; order13c roman/ordinal/hundred/dozen/
    concatenated/leet-number spellings: "hs-i", "hs-first",
    "hs-one-hundred" and "hs-0ne" are "hs-1" armed twice).
    Whole tokens only — registry names carrying "one" as a
    substring never fold."""
    chunks = re.findall(r"[a-z0-9]+", text)
    tokens: list[str] = []
    for chunk in chunks:
        if chunk.isdigit() or chunk.isalpha():
            tokens.append(chunk)
            continue
        leet = chunk.translate(_LEET_WORD)
        if leet.isalpha() and (leet in _NUMBER_WORDS
                               or leet in _ORDINAL_WORDS):
            tokens.append(leet)
        else:
            tokens.extend(re.findall(r"[a-z]+|[0-9]+", chunk))
    out, i = [], 0
    while i < len(tokens):
        token = tokens[i]
        if token.isdigit():
            out.append(str(int(token)))
            i += 1
            continue
        parsed = _number_at(tokens, i)
        if parsed is not None:
            out.append(str(parsed[0]))
            i += parsed[1]
            continue
        if len(token) > 2:
            token = token.replace("rn", "m") \
                .replace("vv", "w").replace("cl", "d")
        out.append(token)
        i += 1
    return "".join(out)


def _identity_shape(decoded) -> bool:
    return decoded is not None and re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9 _-]*", decoded) \
        and any(c.isalpha() for c in decoded) \
        and (any(c in decoded for c in "-_ ")
             or any(c.isdigit() for c in decoded))


@lru_cache(maxsize=4096)
def _encoded_identity(text: str, _depth: int = 0) -> str | None:
    """Encoded identity dress decoded (order13c base64/hex;
    order14c base32/base85/ascii85, hex-spaced,
    quoted-printable and double-encoded spellings armed
    beside the plain identity).  Only readings that decode
    to a plain identity shape count; a hash-shaped id
    decoding to junk stands."""
    token = text.strip()
    candidates = []
    squashed = re.sub(r"[ :]", "", token)
    if len(squashed) >= 6 and len(squashed) % 2 == 0 \
            and re.fullmatch(r"[0-9a-fA-F]+", squashed) \
            and any(c.isdigit() for c in squashed) \
            and any(c in "abcdefABCDEF" for c in squashed) \
            and (squashed == token or re.fullmatch(
                r"(?:[0-9a-fA-F]{2}[ :])+[0-9a-fA-F]{2}",
                token)):
        try:
            candidates.append(
                bytes.fromhex(squashed).decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            pass
    if re.search(r"=[0-9a-fA-F]{2}", token):
        candidates.append(re.sub(
            r"=([0-9a-fA-F]{2})",
            lambda m: chr(int(m.group(1), 16)), token))
    if len(token) >= 8 and len(token) % 4 != 1 \
            and re.fullmatch(r"[A-Za-z0-9+/\-_]+={0,2}", token):
        try:
            raw = base64.b64decode(
                token + "=" * (-len(token) % 4),
                altchars=b"-_", validate=False)
            if base64.b64encode(raw).decode("ascii").rstrip("=") \
                    == token.rstrip("=") or base64.urlsafe_b64encode(
                        raw).decode("ascii").rstrip("=") \
                    == token.rstrip("="):
                candidates.append(raw.decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            pass
    core32 = token.rstrip("=")
    if len(core32) >= 8 and re.fullmatch(r"[A-Z2-7]+", core32) \
            and len(core32) % 8 != 1:
        try:
            raw = base64.b32decode(
                core32 + "=" * (-len(core32) % 8))
            if base64.b32encode(raw).decode("ascii").rstrip("=") \
                    == core32:
                candidates.append(raw.decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            pass
    if len(token) >= 5:
        for decode, encode in (
                (base64.b85decode, base64.b85encode),
                (base64.a85decode, base64.a85encode)):
            try:
                raw = decode(token)
                if encode(raw).decode("ascii") == token:
                    candidates.append(raw.decode("ascii"))
            except (ValueError, UnicodeDecodeError):
                pass
    for decoded in candidates:
        if not _identity_shape(decoded):
            continue
        if _depth < 2:
            nested = _encoded_identity(decoded, _depth + 1)
            if nested is not None:
                return nested
        return decoded.casefold()
    return None


_ROT13 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "nopqrstuvwxyzabcdefghijklm")
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")


def _number_word_fold(text: str) -> str:
    """Number words folded to digits, digit dress kept
    verbatim ("hs-one" -> "hs1", "hs-100" -> "hs100"):
    zero-stripping here would collapse hs-10 into hs-1
    through the reversal twin (order14c)."""
    chunks = re.findall(r"[a-z0-9]+", text)
    tokens: list[str] = []
    for chunk in chunks:
        if chunk.isdigit() or chunk.isalpha():
            tokens.append(chunk)
            continue
        leet = chunk.translate(_LEET_WORD)
        if leet.isalpha() and (leet in _NUMBER_WORDS
                               or leet in _ORDINAL_WORDS):
            tokens.append(leet)
        else:
            tokens.extend(re.findall(r"[a-z]+|[0-9]+", chunk))
    out, i = [], 0
    while i < len(tokens):
        token = tokens[i]
        if token.isdigit():
            out.append(token)
            i += 1
            continue
        parsed = _number_at(tokens, i)
        if parsed is not None:
            out.append(str(parsed[0]))
            i += parsed[1]
            continue
        # Glued number word ("fillone" is "fill-one"
        # reversed-then-folded): fold the suffix/prefix.
        glued = None
        for word in _NUMBER_VOCAB:
            if len(word) >= 3 and token.endswith(word) \
                    and len(token) - len(word) >= 3:
                glued = token[:-len(word)] + str(
                    _number_at([word], 0)[0])
                break
            if len(word) >= 3 and token.startswith(word) \
                    and len(token) - len(word) >= 3:
                glued = str(_number_at([word], 0)[0]) \
                    + token[len(word):]
                break
        if glued is not None:
            out.append(glued)
            i += 1
            continue
        if len(token) > 2:
            token = token.replace("rn", "m") \
                .replace("vv", "w").replace("cl", "d")
        out.append(token)
        i += 1
    return "".join(out)


@lru_cache(maxsize=4096)
def _identity_variants(folded: str) -> frozenset:
    """Involution-dress readings of one identity (order14c:
    rot13/reversed/atbash twins — the order13c named
    residual — armed/adopted twice).  Pairwise set
    intersection, never a single canon: reversal plus
    zero-stripping as one canon collapses hs-10 into
    hs-1.  Purely numeric identities have no variants (a
    reversed broker number is a different fill)."""
    if not any(c.isalpha() for c in folded):
        return frozenset()
    seen = {folded}
    frontier = [folded]
    while frontier and len(seen) < 64:
        current = frontier.pop()
        for variant in (current.translate(_ROT13),
                        current[::-1],
                        current.translate(_ATBASH),
                        _number_word_fold(current)):
            if variant and variant not in seen:
                seen.add(variant)
                frontier.append(variant)
    return frozenset(_number_word_fold(v) for v in seen)



_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u043d": "h",
    "\u043a": "k", "\u043c": "m", "\u0442": "t",
    "\u0432": "b", "\u0454": "e", "\u043f": "n",
    "\u0433": "r", "\u0501": "d", "\u04c0": "l",
    "\u0410": "A", "\u0412": "B", "\u0415": "E",
    "\u041a": "K", "\u041c": "M", "\u041d": "H",
    "\u041e": "O", "\u0420": "P", "\u0421": "C",
    "\u0422": "T", "\u0425": "X", "\u0405": "S",
    "\u0406": "I", "\u0408": "J", "\u0404": "E",
    "\u03b1": "a", "\u03b5": "e", "\u03b9": "i",
    "\u03ba": "k", "\u03bd": "v", "\u03bf": "o",
    "\u03c1": "p", "\u03c4": "t", "\u03c7": "x",
    "\u0391": "A", "\u0392": "B", "\u0395": "E",
    "\u0397": "H", "\u0399": "I", "\u039a": "K",
    "\u039c": "M", "\u039d": "N", "\u039f": "O",
    "\u03a1": "P", "\u03a4": "T", "\u03a7": "X",
    "\u0396": "Z", "\u0585": "o", "\u0578": "n",
    "\u0561": "a", "\u057d": "u", "\u0251": "a",
    "\u0261": "g", "\u0131": "i", "\u1d21": "w",
    "\u0280": "r", "\u1d0f": "o", "\u1d1b": "t",
    "\u1d0b": "k", "\u0274": "n", "\u1d18": "p",
    "\u1d04": "c", "\u1d07": "e", "\u1d00": "a",
    "\u0299": "b", "\u1d05": "d", "\u1d06": "e",
    "\u0493": "f", "\u0262": "g", "\u029c": "h",
    "\u026a": "i", "\u1d0a": "j", "\u029f": "l",
    "\u1d0d": "m", "\u1d0e": "n", "\u1d19": "r",
    "\u1d1c": "u", "\u1d20": "v",
    "\u028f": "y", "\u1d22": "z"})
_INVISIBLE_FILLERS = frozenset(
    "\u3164\u2800\u034f\u115f\u1160\uffa0")


def _fold_text(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text)
    folded = "".join(
        c for c in folded
        if not unicodedata.category(c).startswith("M")
        and unicodedata.category(c) != "Cf"
        and c not in _INVISIBLE_FILLERS)
    return folded.translate(_CONFUSABLES).casefold()


def _dup_key_canon(key: str) -> str:
    """Respelled field-name identity for duplicate-key
    dissent: homoglyph/invisible/separator/leet dress of
    one field beside the exact spelling is two truths."""
    folded = _fold_text(key)
    folded = folded.translate(str.maketrans(
        {"1": "l", "0": "o", "4": "a", "3": "e", "5": "s",
         "7": "t", "@": "a", "$": "s", "|": "l", "!": "l"}))
    return re.sub(r"[^a-z0-9]", "", folded)


_HONEST_KEYS = frozenset({
    "tokencount", "fencingtoken", "sweepindex",
    "plannedtargets", "pinbar"})
_STRONG_SECRET_PARTS = (
    "password", "passwd", "passphrase", "passcode",
    "apikey", "accesstoken", "authtoken", "bottoken",
    "privatekey", "signingkey", "masterkey",
    "encryptionkey", "sessionkey", "authkey", "accesskey",
    "seedphrase", "mnemonic", "authorization",
    "credential", "secret", "cookie", "sessionid",
    "chatid", "ownerid", "mirrorid", "accountid")
_WEAK_SECRET_SEGMENTS = frozenset({
    "pwd", "auth", "bearer", "token", "session", "passwd",
    "pin", "otp", "totp", "mfa", "jwt", "csrf", "xsrf",
    "passcode", "mnemonic"})


def _is_secret_key(key: str) -> bool:
    """Secret key dress without eating honest names
    (order12c pass_phrase/pwd/auth/bearer; order13c
    passcode/pin/otp/seed_phrase/jwt/signing_key and
    homoglyph/fullwidth/leet key spellings persisted
    verbatim while token_count/fencing_token/session_*/
    pin_bar must survive)."""
    folded = _fold_text(key).translate(
        str.maketrans({"@": "a", "$": "s"}))
    canon = re.sub(r"[^a-z0-9]", "", folded)
    if canon in _HONEST_KEYS or canon.translate(
            _LEET_WORD) in _HONEST_KEYS:
        return False
    if canon in ("key", "seed"):
        return True
    leet_canon = canon.translate(_LEET_WORD)
    segments = [s for s in re.split(
        r"[^a-z0-9]+|(?<=[a-z])(?=[A-Z])", folded) if s]
    if segments and segments[0] == "session" and not (
            set(segments[1:]) & _WEAK_SECRET_SEGMENTS
            or any(part in canon or part in leet_canon
                   for part in _STRONG_SECRET_PARTS)):
        return False  # session_london / session_range names
    if any(part in canon or part in leet_canon
           for part in _STRONG_SECRET_PARTS):
        return True
    if canon in _WEAK_SECRET_SEGMENTS \
            or leet_canon in _WEAK_SECRET_SEGMENTS:
        return True
    if set(segments) & _WEAK_SECRET_SEGMENTS or {
            s.translate(_LEET_WORD) for s in segments} \
            & _WEAK_SECRET_SEGMENTS:
        return True
    return canon.startswith(("pwd", "bearer")) \
        or leet_canon.startswith(("pwd", "bearer")) \
        or canon.endswith(
            ("token", "secret", "password", "passwd", "cookie")) \
        or leet_canon.endswith(
            ("token", "secret", "password", "passwd", "cookie"))


_HONEST_PHRASES = re.compile(
    r"(?i)\b(token count|fencing token|pin bar|sweep index|"
    r"planned targets|session (?:london|new york|asia|"
    r"tokyo|open|range|drive|scope|opening))\b")
_SECRET_SHAPE_RE = re.compile(
    r"(?i)\b(?:sk-[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{8,}"
    r"|github_pat_[A-Za-z0-9_]{8,}|AKIA[0-9A-Z]{16}"
    r"|xox[baprs]-[A-Za-z0-9-]{8,}"
    r"|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
    r"\.[A-Za-z0-9_-]{8,}"
    r"|(?:sk|rk)_(?:live|test)_[A-Za-z0-9_-]{8,}"
    r"|AIza[A-Za-z0-9_-]{8,}"
    r"|-----BEGIN[^-]*PRIVATE KEY-----\s*\S+)")
_BEARER_GLUED_RE = re.compile(
    r"(?i)\bBearer(?=[A-Za-z0-9_-]{8,}(?:\s|$|[^A-Za-z0-9_-]))"
    r"[A-Za-z0-9_-]+")


def _redact_shapes(text: str) -> str:
    """Token-shaped secrets with no label (order13c: sk-/
    ghp_/AKIA/JWT shapes and Bearer-glued values persisted
    verbatim; the <redacted> placeholder stands)."""
    text = _SECRET_SHAPE_RE.sub("<redacted>", text)
    return _BEARER_GLUED_RE.sub("Bearer=<redacted>", text)


def _protect_honest(text, redact):
    """Redact secret dress, keep honest bigrams (order12c:
    "token count 5" / "session london" read as credentials)."""
    if "\ue000" in text:
        return redact(text)
    held = []

    def _hold(m):
        held.append(m.group(0))
        return f"\ue000{len(held) - 1}\ue001"

    out = redact(_HONEST_PHRASES.sub(_hold, text))
    for i, phrase in enumerate(held):
        out = out.replace(f"\ue000{i}\ue001", phrase)
    return out


_EXTRA_SECRET_RE = re.compile(
    r"(?i)\b(p@ssw[o0]rd|pass[-_ ]?word|password|passwd|"
    r"passcode|pass[-_ ]?phrase|seed[-_ ]?phrase|mnemonic|"
    r"api[-_ ]?key|access[-_ ]?key|secret[-_ ]?key|"
    r"encryption[-_ ]?key|access[_-]?token|auth[_-]?token|"
    r"bot[_-]?token|private[-_ ]?key|signing[-_ ]?key|"
    r"master[-_ ]?key|authorization|credentials?|secret|"
    r"token|t0ken|bearer|b3arer|cookie|"
    r"pin|otp|totp|mfa|jwt|csrf|"
    r"session(?:[_-]?id)?|chat[_-]?id|owner[_-]?id|"
    r"account[_-]?id)\b(?:\s*[:=]\s*|\s+-\s+|\s+is\s+|\s+)"
    r"(?!(?:<redacted>|\[redacted\]))\S+")


def _identity_canon(value: str) -> str:
    encoded = _encoded_identity(value)
    if encoded is not None:
        return _plain_number_canon(_fold_text(encoded))
    return _plain_number_canon(
        _canon(value).translate(_CONFUSABLES))


def _identity_twin(a, b) -> bool:
    if type(a) is not str or type(b) is not str:
        return False
    if _identity_canon(a) == _identity_canon(b):
        return True
    def variants(value):
        encoded = _encoded_identity(value)
        if encoded is not None:
            return _identity_variants(_fold_text(encoded))
        return _identity_variants(
            _canon(value).translate(_CONFUSABLES))
    return bool(variants(a) & variants(b))


def _redact_honest(value: str) -> str:
    return _protect_honest(
        value, lambda t: _redact_shapes(_redact(
            _EXTRA_SECRET_RE.sub(r"\1=<redacted>", t))))


def _clean_identity(value, what="setup_id") -> str:
    if type(value) is not str or not value \
            or value != value.strip() or len(value) > 128 \
            or any(unicodedata.category(c) in ("Cc", "Cf")
                   for c in value) \
            or _redact_honest(value) != value:
        raise ValueError(f"{what} is not an identity")
    return value


def _clean_name(value, what) -> str:
    if type(value) is not str or not value \
            or value != value.strip() or len(value) > 64 \
            or any(unicodedata.category(c) in ("Cc", "Cf")
                   for c in value) \
            or _redact_honest(value) != value:
        raise ValueError(f"{what} is not a name")
    return value


def _parse_ts(value, what="timestamp") -> datetime:
    if hasattr(value, "to_pydatetime"):
        try:
            value = value.to_pydatetime()
        except Exception as exc:  # corrupt time
            raise ValueError(f"{what} is corrupt") from exc
    if isinstance(value, datetime):
        dt = value
    elif type(value) is str and value.strip() \
            and _redact_honest(value) == value:
        try:
            dt = datetime.fromisoformat(
                value.strip().replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"{what} is corrupt") from exc
    else:
        raise ValueError(f"{what} is corrupt")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _scrub(value, depth=0, budget=None):
    """Plain-data copy with secret dress redacted (order11c).

    Non-finite/huge/deep/hostile payloads refuse; secret keys
    and secret-shaped string values never persist verbatim."""
    if budget is None:
        budget = [10000]
    budget[0] -= 1
    if budget[0] < 0 or depth > 12:
        raise ValueError("payload is too deep or too large")
    if value is None or type(value) is bool:
        return value
    if isinstance(value, int) and type(value) is not bool:
        # Plain int stored: numpy/Decimal-dress scalars from
        # the live builders convert once, here, never via
        # default=str into a string fact (order11c).
        value = int(value)
        if abs(value) > 10 ** 15:
            raise ValueError("payload integer is foreign-scale")
        return value
    if isinstance(value, float):
        value = float(value)
        if not math.isfinite(value):
            raise ValueError("payload number is not finite")
        return value
    if type(value) is str:
        if len(value) > 10000:
            raise ValueError("payload string is oversized")
        return _redact_honest(value)
    if isinstance(value, datetime):
        return _parse_ts(value).isoformat()
    if type(value) in (list, tuple):
        if len(value) > 1000:
            raise ValueError("payload list is oversized")
        return [_scrub(v, depth + 1, budget) for v in value]
    if type(value) is dict:
        if len(value) > 1000:
            raise ValueError("payload mapping is oversized")
        out = {}
        seen = set()
        for key, item in value.items():
            if type(key) is not str or not key or len(key) > 128:
                raise ValueError("payload key is corrupt")
            canon = _key_canon(key)
            if canon in seen:
                raise ValueError(
                    "payload has respelled duplicate keys")
            seen.add(canon)
            if _is_secret_key(key):
                out[key] = "<redacted>"
            else:
                out[key] = _scrub(item, depth + 1, budget)
        return out
    raise ValueError(
        f"payload value is not plain data: {type(value).__name__}")


def _price(value, what) -> float:
    if type(value) not in (int, float) \
            or not math.isfinite(float(value)) \
            or not 1e-4 <= float(value) <= 1e7:
        raise ValueError(f"{what} is not a price")
    return float(value)


_TERMINAL_WORDS = frozenset({
    "filled", "invalidated", "blocked", "orderreconciled",
    "rejected", "expired", "cancelled", "canceled", "closed",
    "claimed", "touched", "executed", "done", "complete",
    "completed", "terminated", "dead", "killed", "settled",
    "orderfilled", "stoppedout", "tphit", "slhit",
    # Order14c partial/working/liquidated dress.
    "partiallyfilled", "partialfill", "partiallyclosed",
    "partialclose", "halfclosed", "working", "submitted",
    "pending", "pendingfill", "liquidated", "liquidation",
    "stophit", "targethit", "takeprofithit", "forceclosed",
    "marginclosed"})
_STATUS_KEYS = frozenset({
    "status", "stage", "state", "phase", "disposition",
    "lifecycle", "outcome", "result", "verdict"})


def _status_key_canon(key) -> bool:
    if type(key) is not str:
        return False
    canon = _dup_key_canon(key)
    return canon in _STATUS_KEYS or canon.endswith(
        ("status", "state", "stage", "phase", "outcome",
         "disposition", "lifecycle"))
_SYNONYM_LEG_KEYS = frozenset({
    "stopprice", "protectivestop", "slprice", "stoploss",
    "stoplossprice", "sl", "takeprofit", "takeprofitprice",
    "targetprice", "tpprice", "tp", "profittarget",
    "targetlevel", "stopvalue", "targetvalue", "slvalue",
    "tpvalue",
    # Order14c: protective_sl/owner_stop/target beside the
    # exact stop/level, and legs nested under meta/legs.
    "protectivesl", "ownerstop", "guardstop", "hardstop",
    "initialstop", "exitstop", "invalidationprice",
    "takeprofitlevel", "target", "profitlevel"})


def _terminal_value(value) -> bool:
    if type(value) in (list, tuple):
        return any(_terminal_value(v) for v in value)
    if type(value) is dict:
        return any(_terminal_value(v) for v in value.values())
    if type(value) is not str:
        return False
    canon = re.sub(r"[^a-z0-9]", "", _fold_text(value))
    leet = canon.translate(str.maketrans(
        {"1": "i", "3": "e", "0": "o", "4": "a", "5": "s",
         "7": "t"}))
    variants = {canon, leet, canon.translate(_ROT13),
                canon[::-1], canon.translate(_ATBASH)}
    encoded = _encoded_identity(value)
    if encoded is not None:
        variants.add(re.sub(r"[^a-z0-9]", "", encoded))
    else:
        # A bare terminal word has no separator/digit, so
        # the identity-shape gate refuses its base64 dress;
        # decode it here against the closed word set only.
        try:
            raw = base64.b64decode(
                value.strip() + "=" * (-len(value.strip()) % 4),
                altchars=b"-_", validate=False)
            if base64.b64encode(raw).decode(
                    "ascii").rstrip("=") == value.strip().rstrip("="):
                variants.add(re.sub(
                    r"[^a-z0-9]", "", raw.decode("ascii").casefold()))
        except (ValueError, UnicodeDecodeError):
            pass
    return bool(variants & _TERMINAL_WORDS)


def _nested_status_refusal(setup: dict, _depth=0) -> None:
    """A nested/synonym terminal status must not resurrect
    as armed (order12c payload/zone/setup status=filled;
    order13c meta/events/history/phase/disposition and
    zone.meta.state=filled hid the same way).  The honest
    zone object carries state="armed" and honest nested
    status="ok"/state="open" stand; a terminal value under
    a status-like key anywhere in the payload — or a
    top-level status disagreeing with armed — refuses."""
    if _depth > 12:
        raise ValueError("setup payload is too deep")
    for key, value in setup.items():
        if type(key) is not str:
            continue
        canon = _dup_key_canon(key)
        if _status_key_canon(key) and value is not None:
            if _depth == 0 and canon in (
                    "status", "stage", "state") and not (
                    type(value) is str
                    and value.strip().lower() == "armed"):
                raise ValueError(
                    f"setup {key} disagrees with an armed setup")
            if _terminal_value(value):
                raise ValueError(
                    "setup nested status is terminal")
        if type(value) is dict:
            _nested_status_refusal(value, _depth + 1)
        elif type(value) in (list, tuple):
            for item in value:
                if type(item) is dict:
                    _nested_status_refusal(item, _depth + 1)


def _synonym_leg_refusal(setup: dict, _depth: int = 0) -> None:
    """A synonym SL/TP leg beside the exact stop/level is
    ambiguous truth (order13c: stop_price/protective_stop/
    target_price in the arm payload were persisted and
    ignored while the computed geometry governed;
    order14c: protective_sl/owner_stop/target and legs
    nested under meta/legs hid the same way).  The honest
    zone/target_hierarchy objects are geometry, not legs."""
    if _depth > 12:
        raise ValueError("setup payload is too deep")
    for key, value in setup.items():
        if type(key) is str and _dup_key_canon(key) \
                in _SYNONYM_LEG_KEYS:
            raise ValueError(
                f"setup carries a synonym leg field: {key!r}")
        if _depth == 0 and key in ("zone", "target_hierarchy"):
            continue
        if type(value) is dict:
            _synonym_leg_refusal(value, _depth + 1)
        elif type(value) in (list, tuple):
            for item in value:
                if type(item) is dict:
                    _synonym_leg_refusal(item, _depth + 1)

def _validate_geometry(setup: dict, direction: int) -> None:
    level = stop = None
    if setup.get("level") is not None:
        level = _price(setup["level"], "level")
    if setup.get("stop") is not None:
        stop = _price(setup["stop"], "stop")
    zlo = zhi = None
    if setup.get("zone_low") is not None:
        zlo = _price(setup["zone_low"], "zone_low")
    if setup.get("zone_high") is not None:
        zhi = _price(setup["zone_high"], "zone_high")
    if (zlo is None) != (zhi is None) or (
            zlo is not None and zlo > zhi):
        raise ValueError("setup zone is incoherent")
    if level is not None and zlo is not None and not (
            zlo - 1e-9 <= level <= zhi + 1e-9):
        raise ValueError("setup level is outside its zone")
    if level is not None and stop is not None and (
            (level - stop) * direction <= 0
            or not 0.2 <= stop / level <= 5.0):
        raise ValueError(
            "setup stop is wrong-side or foreign-scale")
    if setup.get("atr_m5") is not None:
        atr = setup["atr_m5"]
        if type(atr) not in (int, float) \
                or not math.isfinite(float(atr)) \
                or not 0 <= float(atr) <= 1e7:
            raise ValueError("setup atr_m5 is corrupt")
    if setup.get("context_direction") is not None and (
            type(setup["context_direction"]) is not int
            or setup["context_direction"] not in (1, -1)):
        raise ValueError("setup context_direction is corrupt")
    zone = setup.get("zone")
    if zone is not None:
        if type(zone) is not dict:
            raise ValueError("setup zone object is corrupt")
        for key in ("low", "high", "level"):
            if zone.get(key) is not None:
                _price(zone[key], f"zone.{key}")
        if zone.get("low") is not None \
                and zone.get("high") is not None \
                and float(zone["low"]) > float(zone["high"]):
            raise ValueError("setup zone object is incoherent")


class SetupStore:
    def __init__(self, path: str | Path, *, timeout_s: float = 10.0):
        if not isinstance(path, (str, Path)) \
                or not str(path).strip():
            raise SetupStoreError("setup store path is corrupt")
        self.path = Path(path)
        if type(timeout_s) not in (int, float) \
                or not math.isfinite(float(timeout_s)) \
                or not 0 < float(timeout_s) <= 3600:
            raise SetupStoreError("setup store timeout is corrupt")
        self.timeout_s = max(0.1, float(timeout_s))
        if os.path.lexists(self.path):
            info = self.path.lstat()
            if not stat.S_ISREG(info.st_mode):
                raise SetupStoreError(
                    "setup store path is not a regular file")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with self._connect() as con:
                con.execute("""CREATE TABLE IF NOT EXISTS hot_scalp_setups (
                    setup_id TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    strategy TEXT NOT NULL,
                    direction INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    version INTEGER NOT NULL DEFAULT 1,
                    fencing_token INTEGER NOT NULL DEFAULT 0,
                    claimed_by TEXT,
                    formed_at TEXT NOT NULL,
                    armed_at TEXT NOT NULL,
                    touched_at TEXT,
                    triggered_at TEXT,
                    invalidated_at TEXT,
                    expires_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    terminal_reason TEXT
                )""")
                con.execute("""CREATE TABLE IF NOT EXISTS hot_scalp_events (
                    event_id TEXT PRIMARY KEY,
                    setup_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                )""")
                con.execute("CREATE INDEX IF NOT EXISTS idx_hot_scalp_active ON hot_scalp_setups(status, expires_at)")
        except sqlite3.Error as exc:
            raise SetupStoreError(f"setup store initialization failed: {exc}") from exc

    def _connect(self):
        con = sqlite3.connect(str(self.path), timeout=self.timeout_s,
                              isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA busy_timeout = 10000")
        con.execute("PRAGMA foreign_keys = ON")
        con.execute("PRAGMA journal_mode = WAL")
        con.execute("PRAGMA synchronous = FULL")
        return con

    @staticmethod
    def _now_text(now: Any = None) -> str:
        if now is None:
            return datetime.now(timezone.utc).isoformat()
        return _parse_ts(now, "now").isoformat()

    # -- restored-row validation ----------------------------------
    def _validate_row(self, item: dict) -> dict:
        try:
            _clean_identity(item.get("setup_id"))
            _clean_name(item.get("symbol"), "symbol")
            _clean_name(item.get("strategy"), "strategy")
            if type(item.get("direction")) is not int \
                    or item["direction"] not in (1, -1):
                raise ValueError("direction is corrupt")
            if item.get("status") not in _STATUSES:
                raise ValueError(
                    f"status is unknown: {item.get('status')!r}")
            if type(item.get("version")) is not int \
                    or item["version"] < 1 \
                    or type(item.get("fencing_token")) is not int \
                    or item["fencing_token"] < 0:
                raise ValueError("version/fencing is corrupt")
            formed = _parse_ts(item.get("formed_at"), "formed_at")
            armed = _parse_ts(item.get("armed_at"), "armed_at")
            expires = _parse_ts(item.get("expires_at"), "expires_at")
            _parse_ts(item.get("updated_at"), "updated_at")
            if formed > armed or formed > expires:
                raise ValueError("setup times are incoherent")
            for key in ("touched_at", "triggered_at",
                        "invalidated_at"):
                if item.get(key) is not None:
                    _parse_ts(item[key], key)
            if item["status"] == "claimed" and (
                    not item.get("claimed_by")
                    or item["fencing_token"] < 1):
                raise ValueError("claimed row has no claimant/token")
            payload = loads_state_json(item.pop("payload_json"))
            if type(payload) is not dict:
                raise ValueError("payload is not an object")
            payload = _scrub(payload)
            for key, column in (
                    ("setup_id", item["setup_id"]),
                    ("symbol", item["symbol"]),
                    ("strategy", item["strategy"]),
                    ("direction", item["direction"])):
                if payload.get(key) != column or (
                        key == "direction"
                        and type(payload.get(key)) is not int):
                    raise ValueError(
                        f"payload {key} disagrees with its row")
            _validate_geometry(payload, item["direction"])
            _synonym_leg_refusal(payload)
            if item["status"] in ("armed", "touched"):
                _nested_status_refusal(payload)
        except (ValueError, TypeError) as exc:
            raise SetupStoreError(
                f"restored setup row is corrupt: {exc}") from exc
        item["payload"] = payload
        for key in ("claimed_by", "terminal_reason"):
            if type(item.get(key)) is str:
                item[key] = _redact_honest(item[key])[:2000]
        return item

    def arm(self, setup: dict) -> dict:
        if type(setup) is not dict:
            raise ValueError("setup is not a mapping")
        required = ("setup_id", "symbol", "strategy", "direction",
                    "formation_ts", "armed_ts", "expires_at")
        if any(k not in setup for k in required):
            raise ValueError(f"setup missing required fields: {required}")
        if _respelled_keys(setup, _CORE_KEYS):
            raise ValueError("setup has respelled duplicate fields")
        setup_id = _clean_identity(setup["setup_id"])
        symbol = _clean_name(setup["symbol"], "symbol")
        strategy = _clean_name(setup["strategy"], "strategy")
        if type(setup["direction"]) is not int \
                or setup["direction"] not in (1, -1):
            raise ValueError("setup direction is not +1/-1")
        direction = setup["direction"]
        formed = _parse_ts(setup["formation_ts"], "formation_ts")
        armed = _parse_ts(setup["armed_ts"], "armed_ts")
        expires = _parse_ts(setup["expires_at"], "expires_at")
        if formed > armed or formed > expires:
            raise ValueError("setup times are incoherent")
        _validate_geometry(setup, direction)
        _nested_status_refusal(setup)
        _synonym_leg_refusal(setup)
        payload = _scrub(setup)
        payload.update({
            "setup_id": setup_id, "symbol": symbol,
            "strategy": strategy, "direction": direction,
            "formation_ts": formed.isoformat(),
            "armed_ts": armed.isoformat(),
            "expires_at": expires.isoformat()})
        payload_json = json.dumps(
            payload, sort_keys=True, separators=(",", ":"),
            allow_nan=False)
        now = self._now_text(setup.get("updated_at") or armed)
        try:
            with self._connect() as con:
                con.execute("BEGIN IMMEDIATE")
                rows = con.execute(
                    "SELECT setup_id FROM hot_scalp_setups"
                ).fetchall()
                for row in rows:
                    other = row["setup_id"]
                    if other != setup_id and type(other) is str \
                            and _identity_twin(other, setup_id):
                        raise SetupStoreError(
                            "setup_id is an encoded duplicate of "
                            "an existing setup")
                existing = con.execute(
                    "SELECT * FROM hot_scalp_setups "
                    "WHERE setup_id=?", (setup_id,)).fetchone()
                if existing is not None:
                    item = self._validate_row(dict(existing))
                    old = item["payload"]
                    core_old = (
                        item["symbol"], item["strategy"],
                        item["direction"], item["formed_at"],
                        item["expires_at"])
                    core_new = (
                        symbol, strategy, direction,
                        formed.isoformat(), expires.isoformat())
                    # Order12c: omitting the geometry /
                    # parent / structure first armed is a
                    # divergent re-arm, not the honest rescan
                    # (which may freshen clock/atr/description
                    # /cost estimate only).
                    def _zone_facts(zone):
                        if type(zone) is not dict:
                            return zone
                        return {k: v for k, v in zone.items()
                                if k != "freshness_s"}

                    geometry_diverges = any(
                        old.get(key) != payload.get(key)
                        for key in ("level", "stop", "zone_low",
                                    "zone_high",
                                    "parent_setup_id",
                                    "structure_ts",
                                    "context_direction",
                                    "target_hierarchy")) or (
                        _zone_facts(old.get("zone"))
                        != _zone_facts(payload.get("zone")))
                    if core_old != core_new or geometry_diverges:
                        raise SetupStoreError(
                            "setup_id already armed for a "
                            "different setup")
                    con.execute("COMMIT")
                    return {"inserted": False,
                            "status": item["status"],
                            "version": item["version"]}
                con.execute("""INSERT INTO hot_scalp_setups
                    (setup_id, symbol, strategy, direction, status,
                     version, formed_at, armed_at, expires_at,
                     updated_at, payload_json)
                    VALUES (?, ?, ?, ?, 'armed', 1, ?, ?, ?, ?, ?)""",
                    (setup_id, symbol, strategy, direction,
                     formed.isoformat(), armed.isoformat(),
                     expires.isoformat(), now, payload_json))
                con.execute("COMMIT")
            return {"inserted": True, "status": "armed",
                    "version": 1}
        except SetupStoreError:
            raise
        except sqlite3.Error as exc:
            raise SetupStoreError(f"could not arm setup: {exc}") from exc

    def active(self) -> list[dict]:
        try:
            with self._connect() as con:
                rows = con.execute("""SELECT setup_id, symbol, strategy,
                    direction, status, version, fencing_token, claimed_by,
                    formed_at, armed_at, touched_at, triggered_at,
                    invalidated_at, expires_at, updated_at, payload_json,
                    terminal_reason
                    FROM hot_scalp_setups
                    WHERE status IN ('armed','touched')
                       OR status NOT IN ('armed','touched','claimed',
                           'invalidated','blocked','order_reconciled')
                    ORDER BY formed_at, setup_id""").fetchall()
            out = []
            seen = []
            for row in rows:
                item = self._validate_row(dict(row))
                if any(_identity_twin(item["setup_id"], other)
                       for other in seen):
                    raise SetupStoreError(
                        "active setups carry encoded duplicate ids")
                seen.append(item["setup_id"])
                if item["status"] in ("armed", "touched"):
                    out.append(item)
            return out
        except SetupStoreError:
            raise
        except (sqlite3.Error, ValueError) as exc:
            raise SetupStoreError(f"could not read active setups: {exc}") from exc

    def get(self, setup_id: str) -> dict | None:
        setup_id = _clean_identity(setup_id)
        try:
            with self._connect() as con:
                row = con.execute("""SELECT setup_id, symbol, strategy,
                    direction, status, version, fencing_token, claimed_by,
                    formed_at, armed_at, touched_at, triggered_at,
                    invalidated_at, expires_at, updated_at, terminal_reason,
                    payload_json
                    FROM hot_scalp_setups WHERE setup_id=?""",
                    (setup_id,)).fetchone()
            if row is None:
                return None
            return self._validate_row(dict(row))
        except SetupStoreError:
            raise
        except (sqlite3.Error, ValueError) as exc:
            raise SetupStoreError(f"could not read setup: {exc}") from exc

    def _row_or_none(self, con, setup_id):
        row = con.execute(
            "SELECT * FROM hot_scalp_setups WHERE setup_id=?",
            (setup_id,)).fetchone()
        return None if row is None else self._validate_row(dict(row))

    def mark_touched(self, setup_id: str, now: Any) -> bool:
        setup_id = _clean_identity(setup_id)
        now_text = self._now_text(now)
        try:
            with self._connect() as con:
                con.execute("BEGIN IMMEDIATE")
                self._row_or_none(con, setup_id)
                cur = con.execute("""UPDATE hot_scalp_setups
                    SET status='touched', touched_at=COALESCE(touched_at, ?),
                        updated_at=?, version=version+1
                    WHERE setup_id=? AND status='armed'""",
                    (now_text, now_text, setup_id))
                con.execute("COMMIT")
            return cur.rowcount == 1
        except SetupStoreError:
            raise
        except sqlite3.Error as exc:
            raise SetupStoreError(f"could not mark setup touched: {exc}") from exc

    def terminate(self, setup_id: str, status: str, reason: str, now: Any) -> bool:
        # A clock kill is not a terminal status (survey finding
        # 1.6): a level lives until price invalidates it, so there
        # is no "expired" status any more and the store never sets
        # it.  The horizon lives on only as the setup's expires_at
        # staleness marker.
        allowed = {"invalidated", "blocked", "order_reconciled"}
        if status not in allowed:
            raise ValueError(f"invalid terminal status: {status}")
        setup_id = _clean_identity(setup_id)
        if type(reason) is not str or len(reason) > 2000:
            raise ValueError("terminal reason is corrupt")
        reason = _redact_honest(reason)
        now_text = self._now_text(now)
        try:
            with self._connect() as con:
                con.execute("BEGIN IMMEDIATE")
                self._row_or_none(con, setup_id)
                cur = con.execute("""UPDATE hot_scalp_setups
                    SET status=?, terminal_reason=?, updated_at=?, version=version+1,
                        invalidated_at=CASE WHEN ?='invalidated' THEN ? ELSE invalidated_at END
                    WHERE setup_id=? AND status IN ('armed','touched','claimed')""",
                    (status, reason, now_text, status,
                     now_text, setup_id))
                con.execute("COMMIT")
            return cur.rowcount == 1
        except SetupStoreError:
            raise
        except sqlite3.Error as exc:
            raise SetupStoreError(f"could not terminate setup: {exc}") from exc

    def claim_trigger(self, setup_id: str, claimant: str, now: Any) -> dict | None:
        """Atomically claim a touched setup once; return its fencing token.

        A claim is judged on STATUS (touched), never on the clock
        (survey finding 1.6): a level lives until price invalidates
        it, so a setup past its nominal horizon still claims.
        """
        setup_id = _clean_identity(setup_id)
        claimant = _clean_name(claimant, "claimant")
        now_text = self._now_text(now)
        try:
            with self._connect() as con:
                con.execute("BEGIN IMMEDIATE")
                item = self._row_or_none(con, setup_id)
                if item is None or item["status"] != "touched":
                    con.execute("ROLLBACK")
                    return None
                token = item["fencing_token"] + 1
                if token > 10 ** 9:
                    raise SetupStoreError("fencing token exhausted")
                cur = con.execute("""UPDATE hot_scalp_setups
                    SET status='claimed', claimed_by=?, fencing_token=?,
                        triggered_at=?, updated_at=?, version=version+1
                    WHERE setup_id=? AND status='touched' AND version=?""",
                    (claimant, token, now_text, now_text,
                     setup_id, item["version"]))
                if cur.rowcount != 1:
                    con.execute("ROLLBACK")
                    return None
                con.execute("COMMIT")
            return {"setup_id": setup_id, "claimant": claimant,
                    "fencing_token": token}
        except SetupStoreError:
            raise
        except sqlite3.Error as exc:
            raise SetupStoreError(f"could not claim trigger: {exc}") from exc

    def write_event_once(self, *, event_id: str, setup_id: str,
                         event_type: str, now: Any, payload: dict) -> bool:
        event_id = _clean_identity(event_id, "event_id")
        setup_id = _clean_identity(setup_id)
        event_type = _clean_name(event_type, "event_type")
        if type(payload) is not dict:
            raise ValueError("event payload is not a mapping")
        payload_json = json.dumps(
            _scrub(payload), sort_keys=True,
            separators=(",", ":"), allow_nan=False)
        now_text = self._now_text(now)
        try:
            with self._connect() as con:
                con.execute("BEGIN IMMEDIATE")
                # Order13c: an event under a roman/encoded
                # twin of a recorded event_id recorded twice;
                # an event naming a twin of an armed setup
                # orphaned beside it.
                for row in con.execute(
                        "SELECT setup_id FROM hot_scalp_setups"
                ).fetchall():
                    other = row["setup_id"]
                    if other != setup_id and type(other) is str \
                            and _identity_twin(other, setup_id):
                        raise SetupStoreError(
                            "event setup_id is an encoded twin "
                            "of an existing setup")
                existing = None
                for row in con.execute(
                        "SELECT event_id, setup_id, event_type, "
                        "payload_json FROM hot_scalp_events"
                ).fetchall():
                    if type(row["event_id"]) is str and (
                            row["event_id"] == event_id
                            or _identity_twin(
                                row["event_id"], event_id)):
                        existing = row
                        break
                if existing is not None:
                    try:
                        old_payload = loads_state_json(
                            existing["payload_json"])
                    except ValueError as exc:
                        raise SetupStoreError(
                            "restored event payload is corrupt"
                        ) from exc
                    if existing["setup_id"] != setup_id \
                            or existing["event_type"] != event_type \
                            or json.dumps(
                                _scrub(old_payload),
                                sort_keys=True,
                                separators=(",", ":"),
                                allow_nan=False) != payload_json:
                        raise SetupStoreError(
                            "event_id already recorded for a "
                            "different event")
                    con.execute("COMMIT")
                    return False
                con.execute("""INSERT INTO hot_scalp_events
                    (event_id, setup_id, event_type, created_at, payload_json)
                    VALUES (?, ?, ?, ?, ?)""",
                    (event_id, setup_id, event_type, now_text,
                     payload_json))
                con.execute("COMMIT")
            return True
        except SetupStoreError:
            raise
        except sqlite3.Error as exc:
            raise SetupStoreError(f"could not persist event: {exc}") from exc

    def resolve_claim_after_broker_reconciliation(self, *, setup_id: str,
                                                  fencing_token: int,
                                                  broker_order_exists: bool,
                                                  now: Any) -> bool:
        """Resolve a crashed execution claim only after an authoritative broker lookup.

        ``broker_order_exists=False`` means an order lookup was completed and
        positively found no matching order, not that the lookup failed.
        Ambiguous/unknown results are deliberately rejected.
        """
        if type(broker_order_exists) is not bool:
            raise ValueError("broker_order_exists must be an authoritative bool")
        setup_id = _clean_identity(setup_id)
        if type(fencing_token) is not int or fencing_token < 1:
            raise ValueError("fencing_token is not a token")
        now_text = self._now_text(now)
        target = "order_reconciled" if broker_order_exists else "touched"
        try:
            with self._connect() as con:
                con.execute("BEGIN IMMEDIATE")
                self._row_or_none(con, setup_id)
                cur = con.execute("""UPDATE hot_scalp_setups
                    SET status=?, claimed_by=NULL, updated_at=?, version=version+1,
                        terminal_reason=CASE WHEN ?='order_reconciled'
                            THEN 'broker_confirmed_order_exists' ELSE NULL END
                    WHERE setup_id=? AND status='claimed' AND fencing_token=?""",
                    (target, now_text, target, setup_id,
                     fencing_token))
                con.execute("COMMIT")
            return cur.rowcount == 1
        except SetupStoreError:
            raise
        except sqlite3.Error as exc:
            raise SetupStoreError(f"could not resolve claim: {exc}") from exc
