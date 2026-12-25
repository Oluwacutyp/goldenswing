"""Broker reconciliation + LIVE fence.

States: an order that times out after send is UNCONFIRMED, never
rejected.  A broker query that times out is UNKNOWN — a third state,
neither found nor not found.  No resubmit, no cancel, no adoption on
UNKNOWN.

Reconciliation (by original idempotency key, coalesced single-flight):
- Working -> adopt as working, attach protection.
- Filled -> adopt fill + protection, dedup by broker_fill_id.
- Rejected / Cancelled -> resolve + free the slot.
- Confirmed absent -> resubmit SAME key only if still valid.
- Broker unavailable / UNKNOWN after bounded retries -> RECOVERY_HOLD.

``reconciliation_complete`` is a quorum-committed fence before LIVE.
LIVE is a replicated phase fence, not a node-local flag.  After the
fence, the holding queue drains bounded/paced, management first,
with TTL / invalidation / margin / setup / costs revalidated before
sequence assignment.

Ambiguous timeouts: bounded retries (3, backoff + jitter, ~5 min
deadline), then RECOVERY_HOLD + slow retries + an authenticated,
idempotent admin override via the admin queue (command_id, target
still-UNKNOWN check, override_resolved frame).  Mode flips to LIVE
only when ALL items are resolved — never forced by a command.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import html
import json
import math
import re
import time
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from urllib.parse import unquote


def _exact_int(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and math.isfinite(value) \
            and value.is_integer():
        return int(value)
    return None


_SECRET_RE = re.compile(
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


def _redact_text(value) -> str:
    text = value if type(value) is str else str(value)
    return _protect_honest(
        text, lambda t: _redact_shapes(_SECRET_RE.sub(
            r"\1=<redacted>", t)))[:2000]


def _scrub(value, depth=0):
    """Order-data copy with secret dress redacted (order11c)."""
    if depth > 12:
        raise ValueError("order data is too deep")
    if value is None or type(value) is bool:
        return value
    if isinstance(value, int):
        value = int(value)
        if abs(value) > 10 ** 15:
            raise ValueError("order data integer is foreign-scale")
        return value
    if isinstance(value, float):
        value = float(value)
        if not math.isfinite(value):
            raise ValueError("order data number is not finite")
        return value
    if type(value) is str:
        if len(value) > 10000:
            raise ValueError("order data string is oversized")
        return _redact_text(value)
    if type(value) in (list, tuple):
        if len(value) > 1000:
            raise ValueError("order data list is oversized")
        return [_scrub(v, depth + 1) for v in value]
    if type(value) is dict:
        out = {}
        seen = set()
        for key, item in value.items():
            if type(key) is not str or len(key) > 128:
                raise ValueError("order data key is corrupt")
            canon = _dup_key_canon(key)
            if canon in seen:
                raise ValueError(
                    "order data has respelled duplicate keys")
            seen.add(canon)
            out[key] = ("<redacted>" if _is_secret_key(key)
                        else _scrub(item, depth + 1))
        return out
    raise ValueError("order data is not plain data")


def _id_canon(value) -> str | None:
    """Identity under encoding dress (order11c): percent/entity
    decoding, invisible/homoglyph/case folding, separator
    squash and numeric dress ("0123" / "+123" / "123.0" /
    unicode digits are one broker fill)."""
    if type(value) is int:
        return str(value) if value >= 0 else None
    if type(value) is not str or not value.strip() \
            or len(value) > 512:
        return None
    text = value
    for _ in range(3):
        decoded = html.unescape(unquote(text))
        if decoded == text:
            break
        text = decoded
    encoded = _encoded_identity(text)
    if encoded is not None:
        text = encoded
    text = _fold_text(text).strip()
    if re.fullmatch(r"\+?\d+(?:\.0+)?", text):
        return str(int(text.split(".")[0]))
    canon = _plain_number_canon(text)
    return canon or None


def _identity_twin(a, b) -> bool:
    if type(a) is not str or type(b) is not str:
        return False
    canon_a, canon_b = _id_canon(a), _id_canon(b)
    if canon_a is not None and canon_a == canon_b:
        return True
    def variants(value):
        encoded = _encoded_identity(value)
        return _identity_variants(_fold_text(
            encoded if encoded is not None else value))
    return bool(variants(a) & variants(b))


def _clean_id(value) -> str | None:
    """A broker/command identity or None: empty and junk ids
    must never alias a real fill/order.  Returns the canonical
    identity, so encoded spellings dedup as one."""
    return _id_canon(value)


@dataclass
class OutboxEntry:
    idempotency_key: str
    data: dict
    status: str = "PENDING"  # PENDING | UNCONFIRMED | UNKNOWN | RESOLVED
    broker_order_id: str | None = None
    broker_fill_id: str | None = None
    attempts: int = 0
    last_error: str = ""


@dataclass
class HoldingEntry:
    idempotency_key: str
    data: dict
    priority: int = 0  # higher = management / risk-reducing first
    enqueued_at: float = field(default_factory=time.time)


class Reconciler:
    """Pure reconciliation state machine (no sockets, no broker calls).

    The caller supplies ``broker_query(key)`` returning one of:
    ``working`` | ``filled`` | ``rejected`` | ``cancelled`` |
    ``absent`` | ``unknown``.  This class owns the transitions,
    dedup, fence and holding-queue drain.
    """

    MAX_RETRIES = 3
    RECONCILE_DEADLINE_S = 300.0

    def __init__(self):
        self.outbox: dict[str, OutboxEntry] = {}
        self.seen_fill_ids: set[str] = set()
        self.holding: list[HoldingEntry] = []
        self.holding_capacity = 1024
        self.processed_override_ids: set[str] = set()
        self.phase = "RECONCILING"
        self.reconciliation_complete = False
        self.started_at = time.time()
        self._generation = 0

    @staticmethod
    def _status(entry) -> str | None:
        status = getattr(entry, 'status', None)
        if type(status) is not str:
            return None
        canon = status.strip().upper()
        return canon if canon in ('PENDING', 'UNCONFIRMED',
                                  'UNKNOWN', 'RESOLVED') else None

    def _find(self, key):
        if type(key) is not str:
            return None
        entry = self.outbox.get(key)
        if entry is not None:
            return entry
        if _id_canon(key) is None:
            return None
        matches = [e for k, e in self.outbox.items()
                   if _identity_twin(k, key)]
        return matches[0] if len(matches) == 1 else None

    # ---------------------------------------------------------- outbox
    def submit(self, key: str, data: dict) -> OutboxEntry:
        if _clean_id(key) is None or type(key) is not str:
            raise ValueError("idempotency key is not an identity")
        if type(data) is not dict:
            raise TypeError("outbox data is not a mapping")
        clean = _scrub(data)
        existing = self._find(key)
        if existing is not None:
            # Idempotent re-submit of the SAME intent returns
            # the live entry; a different intent under a used
            # (or encoded-duplicate) key would erase an
            # UNKNOWN order from the fence (order11c).
            if existing.data != clean:
                raise ValueError(
                    "idempotency key already used for a "
                    "different order")
            return existing
        entry = OutboxEntry(idempotency_key=key, data=clean)
        self.outbox[key] = entry
        self._generation += 1
        if self.phase == "LIVE":
            # New unresolved work re-opens the fence: LIVE was
            # earned for the old book, not this one.
            self.phase = "RECONCILING"
            self.reconciliation_complete = False
        return entry

    def mark_unconfirmed(self, key: str) -> None:
        entry = self._find(key)
        # Only a sent-but-unanswered order becomes UNCONFIRMED;
        # a RESOLVED entry never resurrects.  A restored
        # synonym spelling still counts (order11c).
        if entry is not None and self._status(entry) == "PENDING":
            entry.status = "UNCONFIRMED"
            self._generation += 1

    def unresolved(self) -> list[OutboxEntry]:
        # Anything not exactly RESOLVED is unresolved: a
        # restored lowercase/junk status must never earn the
        # LIVE fence over an unknown order (order11c).
        return [e for e in self.outbox.values()
                if self._status(e) != "RESOLVED"]

    # ---------------------------------------------------------- reconcile
    def reconcile_one(self, key: str, broker_result: str,
                      broker_detail: dict | None = None) -> dict:
        """Reconcile one entry against broker truth.  Returns an
        outcome dict: {action, key, ...}.  ``action`` is one of
        adopt_working, adopt_fill, resolve, resubmit_same_key,
        hold_unknown, duplicate_fill.  Only UNCONFIRMED/UNKNOWN
        entries move: a RESOLVED entry re-asked must never
        produce a second adoption or a resubmit, and adoption
        requires the broker identity it claims to adopt."""
        entry = self._find(key)
        if entry is None:
            return {"action": "not_found", "key": key}
        status = self._status(entry)
        if status == "RESOLVED":
            return {"action": "already_resolved", "key": key}
        if status == "PENDING":
            return {"action": "not_sent", "key": key}
        if status not in ("UNCONFIRMED", "UNKNOWN"):
            return self._hold(entry, key,
                              "restored order status is corrupt")
        if broker_detail is not None and type(
                broker_detail) is not dict:
            broker_result = "unknown"
            broker_detail = {"error": "broker detail is corrupt"}
        detail = broker_detail or {}
        if broker_result == "working":
            order_id = _clean_id(detail.get("broker_order_id"))
            if order_id is None:
                return self._hold(entry, key,
                                  "working without order id")
            entry.status = "RESOLVED"
            entry.broker_order_id = order_id
            self._generation += 1
            return {"action": "adopt_working", "key": key}
        if broker_result in ("filled", "partially_filled",
                             "partial_fill"):
            # Order14c: a partial fill held UNKNOWN forever
            # (fence blocked, fill never adopted); it adopts
            # exactly once under its fill identity, and a
            # second verdict on the same fill is the
            # duplicate, never a second adoption.
            fill_id = _clean_id(detail.get("broker_fill_id"))
            if fill_id is None:
                return self._hold(entry, key,
                                  "filled without fill id")
            if any(_identity_twin(seen, fill_id)
                   for seen in self.seen_fill_ids):
                entry.status = "RESOLVED"
                self._generation += 1
                return {"action": "duplicate_fill", "key": key,
                        "broker_fill_id": fill_id}
            self.seen_fill_ids.add(fill_id)
            entry.status = "RESOLVED"
            self._generation += 1
            entry.broker_fill_id = fill_id
            entry.broker_order_id = _clean_id(
                detail.get("broker_order_id"))
            return {"action": "adopt_fill", "key": key,
                    "broker_fill_id": fill_id}
        if broker_result in ("rejected", "cancelled"):
            entry.status = "RESOLVED"
            self._generation += 1
            return {"action": "resolve", "key": key,
                    "outcome": broker_result}
        if broker_result == "absent":
            entry.status = "RESOLVED"
            self._generation += 1
            return {"action": "resubmit_same_key", "key": key}
        # unknown / timeout / broker unavailable / junk verdict
        return self._hold(entry, key,
                          detail.get("error", "timeout"))

    def _book_snapshot(self):
        """Whole-book fingerprint (order12c: callbacks that
        mutated the book DIRECTLY — holding append, sibling
        rewrite, entry.data rewrite — bumped no generation
        and drained/adopted on the stale verdict; order13c:
        last_error / holding_capacity / fence flag rewrites
        and swapping the entry OBJECT for an equal copy
        adopted the same way)."""
        try:
            return (
                self._generation, self.phase,
                self.reconciliation_complete,
                self.holding_capacity, self.started_at,
                tuple((k, id(e), e.idempotency_key, e.status,
                       copy.deepcopy(e.data),
                       e.broker_order_id, e.broker_fill_id,
                       e.attempts, e.last_error)
                      for k, e in self.outbox.items()),
                tuple(sorted(self.seen_fill_ids)),
                tuple((id(e), e.idempotency_key, e.priority,
                       copy.deepcopy(e.data), e.enqueued_at)
                      for e in self.holding),
                tuple(sorted(self.processed_override_ids)),
            # Order14c: a callback monkeypatching a method
            # onto the instance (or mutating class caps)
            # adopted on the forged verdict — instance
            # extras and class caps are book state too.
            tuple(sorted(
                (k, id(v)) for k, v in self.__dict__.items()
                if k not in ("outbox", "seen_fill_ids",
                             "holding", "holding_capacity",
                             "processed_override_ids", "phase",
                             "reconciliation_complete",
                             "started_at", "_generation"))),
            type(self).MAX_RETRIES,
            type(self).RECONCILE_DEADLINE_S)
        except Exception:  # noqa: BLE001 — unjudgeable book
            return None

    def _hold(self, entry: OutboxEntry, key: str,
              error) -> dict:
        attempts = entry.attempts
        entry.attempts = (attempts + 1
                          if type(attempts) is int
                          and 0 <= attempts < 10 ** 9 else 1)
        entry.last_error = _redact_text(error)
        entry.status = "UNKNOWN"
        self._generation += 1
        return {"action": "hold_unknown", "key": key,
                "attempts": entry.attempts}
    def reconcile_all(self, broker_query) -> list[dict]:
        """Reconcile every unresolved entry via ``broker_query(key)``.

        ``broker_query`` returns (result, detail).  Single-flight is
        the caller's job (one call per key here); this method never
        calls it twice for the same key in one pass.
        """
        outcomes: list[dict] = []
        for entry in list(self.unresolved()):
            if self._status(entry) not in (
                    "UNCONFIRMED", "UNKNOWN"):
                continue  # never sent / corrupt: not reconcilable
            snapshot = self._book_snapshot()
            try:
                result, detail = broker_query(
                    entry.idempotency_key)
            except Exception as exc:  # noqa: BLE001 — UNKNOWN
                result, detail = "unknown", {
                    "error": f"broker query failed: {exc}"}
            if snapshot is None \
                    or self._book_snapshot() != snapshot \
                    or entry not in self.outbox.values():
                # Callback TOCTOU (order11c): the book moved
                # during the query, so its verdict was judged
                # against a stale book — hold, never adopt.
                # Hold the CURRENT book entry: a callback
                # that swapped the entry object left the new
                # copy UNCONFIRMED while the orphaned old
                # object took the UNKNOWN (order13c).
                current = self.outbox.get(
                    entry.idempotency_key, entry)
                outcomes.append(self._hold(
                    current, entry.idempotency_key,
                    "broker book changed during query"))
                continue
            outcomes.append(self.reconcile_one(
                entry.idempotency_key, result, detail))
        return outcomes

    def blocked_by_unknown(self) -> bool:
        return any(self._status(e) not in ("PENDING", "RESOLVED")
                   for e in self.outbox.values())

    def retries_exhausted(self, key: str) -> bool:
        entry = self._find(key)
        return bool(entry and type(entry.attempts) is int
                    and entry.attempts >= self.MAX_RETRIES)

    # ---------------------------------------------------------- admin override
    def admin_override(self, *, command_id: str, key: str,
                       resolution: str, detail: dict | None = None,
                       reason: str = "") -> dict:
        """Authenticated admin override for a still-UNKNOWN entry.

        ``resolution`` is "mark_absent" or "adopt".  Idempotent on
        ``command_id``; rejected unless the target is still UNKNOWN.
        Returns a frame dict the caller journals as override_resolved.
        Validation and frame serialization happen BEFORE any state
        moves, so a corrupt detail cannot half-resolve the entry."""
        if _clean_id(command_id) is None \
                or type(command_id) is not str:
            return {"action": "rejected",
                    "reason": "command_id is not an identity",
                    "key": key}
        if any(_identity_twin(done, command_id)
               for done in self.processed_override_ids):
            return {"action": "duplicate_override",
                    "command_id": command_id}
        entry = self._find(key)
        if entry is None or self._status(entry) != "UNKNOWN":
            return {"action": "rejected",
                    "reason": "target is not currently UNKNOWN",
                    "key": key}
        if detail is not None and type(detail) is not dict:
            return {"action": "rejected",
                    "reason": "detail is not a mapping",
                    "key": key}
        if resolution not in ("mark_absent", "adopt"):
            return {"action": "rejected",
                    "reason": f"unknown resolution {resolution!r}",
                    "key": key}
        fill_id = None
        if resolution == "adopt":
            fill_id = _clean_id(
                (detail or {}).get("broker_fill_id"))
            if fill_id is None:
                return {"action": "rejected",
                        "reason": "adopt requires full broker "
                                  "details",
                        "key": key}
            if any(_identity_twin(seen, fill_id)
                   for seen in self.seen_fill_ids):
                return {"action": "rejected",
                        "reason": "fill already adopted",
                        "key": key}
        if type(reason) is not str:
            return {"action": "rejected",
                    "reason": "reason is not text", "key": key}
        try:
            clean_detail = _scrub(detail or {})
        except ValueError:
            return {"action": "rejected",
                    "reason": "detail is not journalable",
                    "key": key}
        frame = {"type": "override_resolved",
                 "command_id": command_id, "key": key,
                 "resolution": resolution,
                 "reason": _redact_text(reason),
                 "detail": clean_detail}
        try:
            frame["frame_hash"] = hashlib.sha256(
                json.dumps(frame, sort_keys=True).encode(
                    "utf-8")).hexdigest()
        except (TypeError, ValueError):
            return {"action": "rejected",
                    "reason": "detail is not journalable",
                    "key": key}
        self.processed_override_ids.add(_clean_id(command_id))
        entry.status = "RESOLVED"
        self._generation += 1
        if fill_id is not None:
            self.seen_fill_ids.add(fill_id)
            entry.broker_fill_id = fill_id
        return {"action": "override_resolved", "frame": frame}
    # ---------------------------------------------------------- fence + drain
    def try_complete(self) -> bool:
        """Return True and flip to LIVE only when ALL items resolved."""
        if self.unresolved():
            return False
        if self.blocked_by_unknown():
            return False
        self.reconciliation_complete = True
        self.phase = "LIVE"
        return True

    def enqueue_holding(self, key: str, data: dict, priority: int = 0) -> dict:
        priority_v = _exact_int(priority)
        if _clean_id(key) is None or type(key) is not str \
                or type(data) is not dict \
                or priority_v is None \
                or not -10 ** 6 <= priority_v <= 10 ** 6:
            return {"action": "shed", "key": key,
                    "reason": "holding entry is corrupt"}
        try:
            clean = _scrub(data)
        except ValueError:
            return {"action": "shed", "key": key,
                    "reason": "holding entry is corrupt"}
        if any(_identity_twin(e.idempotency_key, key)
               for e in self.holding):
            return {"action": "held", "key": key,
                    "reason": "already_held"}
        if len(self.holding) >= self.holding_capacity:
            return {"action": "shed", "key": key,
                    "reason": "holding_queue_full"}
        self.holding.append(HoldingEntry(
            idempotency_key=key, data=clean,
            priority=priority_v))
        self._generation += 1
        return {"action": "held", "key": key}

    def drain_holding(self, *, batch_size: int = 16,
                      revalidate=None) -> list[dict]:
        """Drain bounded/paced, management (high priority) first.

        ``revalidate(entry)`` returns True if the entry is still
        valid (TTL / invalidation / margin / setup / costs).  Invalid
        entries are dropped with an explicit outcome, never silently.
        """
        if self.phase != "LIVE" or self.unresolved():
            return []
        size = _exact_int(batch_size)
        if size is None or size < 0:
            return []
        size = min(size, self.holding_capacity)
        def _priority(entry):
            value = _exact_int(getattr(entry, "priority", None))
            return value if value is not None else -10 ** 9
        ordered = sorted(
            self.holding,
            key=lambda e: (-_priority(e),
                           e.enqueued_at
                           if type(e.enqueued_at) in (int, float)
                           and math.isfinite(e.enqueued_at)
                           else 0.0))
        batch, rest = ordered[:size], ordered[size:]
        snapshot = list(ordered)
        out: list[dict] = []
        kept: list[HoldingEntry] = []
        for index, entry in enumerate(batch):
            if revalidate is not None:
                snapshot = self._book_snapshot()
                try:
                    valid = revalidate(entry)
                except Exception:  # noqa: BLE001 — keep, retry
                    # A failed revalidation is UNKNOWN, not
                    # stale: the entry stays held, never
                    # silently dropped with the batch.
                    valid = None
                moved = (
                    snapshot is None
                    or self._book_snapshot() != snapshot
                    or self.phase != "LIVE"
                    or bool(self.unresolved()))
                if moved:
                    # Callback TOCTOU (order11c): the book
                    # moved during judgement — nothing judged
                    # against the stale book drains, and every
                    # held entry (including callback-added
                    # ones) survives.
                    # Order13c: extras were read against the
                    # snapshot TUPLE, so every held entry was
                    # an "extra" and h1 duplicated in the
                    # book — the next drain drained it twice.
                    extras = [e for e in self.holding
                              if all(e is not o
                                     and not _identity_twin(
                                         e.idempotency_key,
                                         o.idempotency_key)
                                     for o in ordered)]
                    self.holding = (kept + batch[index:] + rest
                                    + extras)
                    out.append({"action": "hold_revalidate_error",
                                "key": entry.idempotency_key})
                    return out
                if valid is False:
                    out.append({"action": "dropped_stale",
                                "key": entry.idempotency_key})
                    continue
                if valid is not True:
                    # Truthy junk ("false") is not a verdict.
                    kept.append(entry)
                    out.append({"action": "hold_revalidate_error",
                                "key": entry.idempotency_key})
                    continue
            out.append({"action": "drain",
                        "key": entry.idempotency_key})
        self.holding = kept + rest
        return out
