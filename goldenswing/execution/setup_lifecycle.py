"""Persistent setup lifecycle (owner rulings 2026-10-30 §1).

Before this module, a candidate found by a scheduled scan was
journaled and DISCARDED: the record said "observed, never routed"
and nothing anywhere remembered the setup.  The trigger path —
the only route with order authority — evaluates patterns fresh
on the closing bar, so a scan setup that did not coincide with a
brand-new pattern at fire time could never be evaluated for
execution.  On 2026-10-30 the inversion playbook found valid
shorts at 01:00 and 06:00 UTC and fvg_limit at 16:00; all three
died as observations while the market cascaded.

The contract this module owns:

- PERSISTENCE: every roster candidate a live scan
  detects is registered here with its formation, trigger,
  invalidation and expiry facts, and survives restarts (atomic
  JSON beside the journal).  A registered setup is never
  silently dropped: it leaves the active set only through a
  journaled terminal transition (filled / rejected / expired /
  invalidated).

- LIFECYCLE: candidate_detected -> setup_armed -> trigger_fired
  -> execution_evaluated -> order_submitted -> filled, with
  rejected / expired / invalidated as terminal exits from the
  states where they apply.  Every transition is an event the
  runner journals with the setup's stable ID and parent ID.

- IDENTITY: the setup ID is candidate_lifecycle.instance_key —
  keyed on the pattern's touch timestamp, direction and level,
  invariant across rescans, restarts and frame-window slides.
  Re-detection of an active instance is a no-op, never a
  duplicate setup.

- AUTHORITY: this module grants none.  Registration is not an
  order; routing happens only when the declared trigger fires
  (the playbook's own trigger clock, same direction), and the
  routed candidate passes through the same decision flow and
  shared order path as any fresh candidate — every gate intact.
  Every registered setup is live (owner order 2026-11-25/27:
  nothing shadowed).

WS3 ADDENDUM (owner approval 2026-11-04, workstream 3 — H1
trigger handoff; runner flag ``h1_trigger_handoff_enabled``):

- THESIS LINK: a registered setup now also carries its parent
  thesis link (``thesis_id`` / ``thesis_version``), resolved
  through the Judgment Core's own child registration (the WS1
  linkage — same playbook/direction/entry/stop identity), so
  the journal chain reads parent thesis -> child setup ->
  armed -> trigger -> judgment -> execution -> broker outcome
  from the records alone.
"""
from __future__ import annotations

import base64
import copy
import html
import math
import os
import re
import unicodedata
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote

from ..state_io import (
    atomic_write_json,
    loads_state_json,
    read_state_text,
)

#: Lifecycle stages (the journaled event names).
STAGE_DETECTED = "candidate_detected"
STAGE_ARMED = "setup_armed"
STAGE_TRIGGER_FIRED = "trigger_fired"
STAGE_EVALUATED = "execution_evaluated"
STAGE_SUBMITTED = "order_submitted"
STAGE_FILLED = "filled"
STAGE_REJECTED = "rejected"
STAGE_EXPIRED = "expired"
STAGE_INVALIDATED = "invalidated"

#: Stages after which a setup leaves the active set.
TERMINAL_STAGES = frozenset(
    {STAGE_FILLED, STAGE_REJECTED, STAGE_EXPIRED, STAGE_INVALIDATED})

#: Stages in which a setup can still be routed / resolved.
#: trigger_fired / execution_evaluated are mid-route, not dead:
#: excluding them hid a firing setup from active() (order4c).
ACTIVE_STAGES = frozenset(
    {STAGE_DETECTED, STAGE_ARMED, STAGE_TRIGGER_FIRED,
     STAGE_EVALUATED, STAGE_SUBMITTED})

#: Legal transitions (order4c ordering): the lifecycle chain
#: detected -> armed -> trigger_fired -> execution_evaluated ->
#: order_submitted/filled, with re-arm exits (evaluated ->
#: armed after a transient refusal, submitted -> armed after a
#: pending cancel) and terminal exits from every active stage.
#: Anything else (detected -> filled, armed -> submitted,
#: backward jumps) is refused, never journaled as fact.
_ALLOWED_TRANSITIONS = {
    STAGE_DETECTED: frozenset(
        {STAGE_ARMED, STAGE_REJECTED, STAGE_EXPIRED,
         STAGE_INVALIDATED}),
    STAGE_ARMED: frozenset(
        {STAGE_TRIGGER_FIRED, STAGE_REJECTED, STAGE_EXPIRED,
         STAGE_INVALIDATED}),
    STAGE_TRIGGER_FIRED: frozenset(
        {STAGE_EVALUATED, STAGE_REJECTED, STAGE_EXPIRED,
         STAGE_INVALIDATED}),
    STAGE_EVALUATED: frozenset(
        {STAGE_ARMED, STAGE_SUBMITTED, STAGE_FILLED,
         STAGE_REJECTED, STAGE_EXPIRED, STAGE_INVALIDATED}),
    STAGE_SUBMITTED: frozenset(
        {STAGE_ARMED, STAGE_FILLED, STAGE_REJECTED,
         STAGE_EXPIRED, STAGE_INVALIDATED}),
}

#: The trigger kind for a setup, derived from its own trigger
#: clock — ``<tf>_trigger_fire``.  There is no H1 default: the
#: kind always names the playbook's own declared trigger clock
#: (owner order 2026-11-27).
_ALL_STAGES = frozenset({
    STAGE_DETECTED, STAGE_ARMED, STAGE_TRIGGER_FIRED,
    STAGE_EVALUATED, STAGE_SUBMITTED, STAGE_FILLED,
    STAGE_REJECTED, STAGE_EXPIRED, STAGE_INVALIDATED})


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
    r"tokyo|open|range|drive|scope|opening)"
    # Battery86: session:<name>/<count> is the honest
    # family/tag identity (session:london, session:1
    # setup id), never a credential; session=<token>
    # shapes outside this list still redact.
    r"|session\s*[:=]\s*(?:london|new york|asia|tokyo|"
    r"overlap|open|range|drive|scope|opening|\d{1,6})"
    r"(?![A-Za-z0-9_-]))\b")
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


def _identity_canon(value) -> str:
    if type(value) is not str:
        return ""
    text = value
    for _ in range(3):
        decoded = html.unescape(unquote(text))
        decoded = re.sub(
            r"\\x([0-9a-fA-F]{2})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        decoded = re.sub(
            r"\\u([0-9a-fA-F]{4})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        if decoded == text:
            break
        text = decoded
    encoded = _encoded_identity(text)
    if encoded is not None:
        text = encoded
    return _plain_number_canon(_fold_text(text))


def _identity_twin(a, b) -> bool:
    if type(a) is not str or type(b) is not str:
        return False
    if _identity_canon(a) == _identity_canon(b):
        return True
    def variants(value):
        encoded = _encoded_identity(value)
        return _identity_variants(_fold_text(
            encoded if encoded is not None else value))
    return bool(variants(a) & variants(b))


def _redact_text(value: str) -> str:
    return _protect_honest(
        value, lambda t: _redact_shapes(
            _SECRET_RE.sub(r"\1=<redacted>", t)))


def _scrub_secrets(value, depth=0):
    """Plain-data copy with secret dress redacted.  Order13c:
    bytes/set/generator/object context values and respelled
    duplicate keys persisted verbatim (or crashed the save
    seam) beside the exact field."""
    if depth > 12:
        raise ValueError("setup context is too deep")
    if value is None or type(value) is bool:
        return value
    if type(value) is str:
        if len(value) > 10000:
            raise ValueError("setup context string is oversized")
        return _redact_text(value)
    if isinstance(value, int):
        value = int(value)
        if abs(value) > 10 ** 15:
            raise ValueError("setup context integer is foreign")
        return value
    if isinstance(value, float):
        value = float(value)
        if not math.isfinite(value):
            raise ValueError("setup context number is not finite")
        return value
    if type(value) in (list, tuple):
        if len(value) > 1000:
            raise ValueError("setup context list is oversized")
        return [_scrub_secrets(v, depth + 1) for v in value]
    if type(value) is dict:
        if len(value) > 1000:
            raise ValueError("setup context mapping is oversized")
        out, seen = {}, set()
        for key, item in value.items():
            if type(key) is not str or not key or len(key) > 128:
                raise ValueError("setup context key is corrupt")
            canon = _dup_key_canon(key)
            if canon in seen:
                raise ValueError(
                    "setup context has respelled duplicate keys")
            seen.add(canon)
            out[key] = ("<redacted>" if _is_secret_key(key)
                        else _scrub_secrets(item, depth + 1))
        return out
    raise ValueError(
        f"setup context is not plain data: {type(value).__name__}")


_TERMINAL_CONTEXT_WORDS = frozenset({
    "filled", "invalidated", "blocked", "orderreconciled",
    "rejected", "expired", "cancelled", "canceled", "closed",
    "executed", "done", "complete", "completed",
    "terminated", "dead", "killed", "settled",
    # Order14c: partial/working/submitted beside an armed
    # stage re-dispatched the unfilled remainder at full
    # size; liquidated/stop-hit/half-closed resurrected.
    "partiallyfilled", "partialfill", "partiallyclosed",
    "partialclose", "halfclosed", "working", "submitted",
    "pending", "pendingfill", "liquidated", "liquidation",
    "stophit", "slhit", "tphit", "targethit",
    "takeprofithit", "forceclosed", "marginclosed",
    "orderfilled", "stoppedout"})
_STATUS_CONTEXT_KEYS = frozenset({
    "status", "stage", "state", "phase", "disposition",
    "lifecycle", "outcome", "result", "verdict"})


def _status_key_canon(key) -> bool:
    if type(key) is not str:
        return False
    canon = _dup_key_canon(key)
    return canon in _STATUS_CONTEXT_KEYS or canon.endswith(
        ("status", "state", "stage", "phase", "outcome",
         "disposition", "lifecycle"))


def _terminal_word(value) -> bool:
    if type(value) in (list, tuple):
        return any(_terminal_word(v) for v in value)
    if type(value) is dict:
        return any(_terminal_word(v) for v in value.values())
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
    return bool(variants & _TERMINAL_CONTEXT_WORDS)


def _terminal_context_refusal(value, depth=0) -> None:
    """A terminal status nested in live_context/management
    beside a detected stage is a resurrected setup
    (order13c); honest status="ok"/state="open" stand."""
    if depth > 12:
        raise ValueError("setup context is too deep")
    if type(value) is dict:
        for key, item in value.items():
            if _status_key_canon(key) and _terminal_word(item):
                raise ValueError(
                    "setup context carries a terminal status")
            _terminal_context_refusal(item, depth + 1)
    elif type(value) in (list, tuple):
        for item in value:
            _terminal_context_refusal(item, depth + 1)


def _exact_int(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and math.isfinite(value) \
            and value.is_integer():
        return int(value)
    return None


def trigger_kind_for(trigger_tf: str) -> str:
    # No silent H1 default and no junk clocks: a trigger kind
    # naming a clock nothing dispatches on strands the setup.
    if not isinstance(trigger_tf, str) or not re.fullmatch(
            r"[A-Za-z][A-Za-z0-9]*", trigger_tf):
        raise ValueError(
            f"trigger timeframe is not a clock: {trigger_tf!r}")
    return f"{trigger_tf.lower()}_trigger_fire"


@dataclass
class TrackedSetup:
    """One setup instance and its lifecycle facts.

    The signal fields mirror GoldenSignal so the runner can
    rebuild the exact candidate the detector emitted when the
    trigger fires — the persisted candidate is evaluated, not a
    fresh re-detection."""

    setup_id: str
    parent_setup_id: str
    playbook: str
    route: str
    direction: int
    kind: str = ""
    score: float = 0.0
    factors: list = field(default_factory=list)
    entry_zone: list = field(default_factory=list)  # [lo, hi]
    entry_ref: float = 0.0
    invalidation: float = 0.0
    targets: list = field(default_factory=list)
    atr: float = 0.0
    sweep_index: int | None = None
    live_context: dict = field(default_factory=dict)
    #: Step 18 (owner rulings 2026-10-30 §4): the setup's
    #: declared management block (management_horizon,
    #: management_policy_id, management_policy_version,
    #: management_context_timeframe, management_invalidation,
    #: management_target) — resolved at registration from the
    #: registry declaration + the signal, persisted with the
    #: setup, and carried into the position at fill.
    management: dict = field(default_factory=dict)
    formation_ts: str | None = None
    touch_ts: str | None = None
    created_ts: str | None = None
    #: Origination (family own-trigger path): the entry-clock bar
    #: ts of this setup's last own-trigger fire.  One fire per
    #: setup per entry-clock bar — mirrors _breakout_attempt_key
    #: for the hierarchy path.  Set by
    #: MT5Runner._evaluate_store_setup_triggers on fire; the
    #: check skips a setup whose last_fired_bar equals the
    #: just-closed entry-clock bar.
    last_fired_bar: str | None = None
    #: WS3 (owner approval 2026-11-04): the parent thesis link,
    #: resolved through the Judgment Core's child registration
    #: (WS1 linkage) at registration time — None when no live
    #: thesis had adopted this candidate as its child.
    thesis_id: str | None = None
    thesis_version: int | None = None
    #: The trigger kind names the setup's own trigger clock
    #: (derived in __post_init__ when not given explicitly).
    trigger_kind: str = ""
    trigger_tf: str = "H1"
    # Declared horizon evidence (owner 2026-12-12): validity_bars
    # / expiry_ts no longer expire the setup.  Conviction under
    # continuous re-judgment (execution/validity.py) decides;
    # the state below persists it across restarts.
    validity_bars: int = 6
    expiry_ts: str | None = None
    conviction_prior: float = 0.6
    conviction_log_odds: float | None = None
    conviction_bars_judged: int = 0
    conviction_detail: str = ""
    stage: str = STAGE_DETECTED
    alert_id: str | None = None
    ticket: int | None = None
    history: list = field(default_factory=list)

    def __post_init__(self) -> None:
        # Corrupt identity/state fails closed at construction:
        # a junk stage is neither active nor terminal (the
        # setup would strand forever, then resurrect), a junk
        # direction aliases a real side, an empty id collides
        # with every other empty id.
        for name in ("setup_id", "parent_setup_id", "playbook",
                     "route"):
            value = getattr(self, name)
            if type(value) is not str or not value.strip() \
                    or value != value.strip() or len(value) > 512 \
                    or any(unicodedata.category(c) in ("Cc", "Cf")
                           for c in value):
                raise ValueError(f"setup {name} is not a name")
        if _exact_int(self.direction) not in (1, -1):
            raise ValueError("setup direction is not +1/-1")
        self.direction = _exact_int(self.direction)
        if self.stage not in _ALL_STAGES:
            raise ValueError(f"setup stage is unknown: "
                             f"{self.stage!r}")
        if not isinstance(self.history, list) or any(
                not isinstance(h, dict) for h in self.history):
            raise ValueError("setup history is not a list of "
                             "events")
        for event in self.history:
            if event.get("stage") not in _ALL_STAGES \
                    or type(event.get("ts")) is not str \
                    or not event["ts"].strip() \
                    or ("detail" in event
                        and type(event["detail"]) is not str):
                raise ValueError("setup history event is corrupt")
        # Order13c: a terminal history under a detected
        # stage (or any history disagreeing with the stage)
        # resurrects a finished setup as active.
        if self.history and (
                self.history[-1].get("stage") != self.stage
                or any(h.get("stage") in TERMINAL_STAGES
                       for h in self.history[:-1])):
            raise ValueError(
                "setup history disagrees with its stage")
        if self.ticket is not None:
            ticket = _exact_int(self.ticket)
            if ticket is None or ticket <= 0:
                raise ValueError("setup ticket is not a ticket")
            self.ticket = ticket
        if _exact_int(self.validity_bars) is None \
                or _exact_int(self.validity_bars) < 0:
            raise ValueError("setup validity_bars is corrupt")
        # Declared horizon evidence, bounded: a forged
        # 10**9-bar horizon stamped ancient candidates fresh
        # through the provenance window.
        self.validity_bars = min(
            10000, _exact_int(self.validity_bars))
        for name in ("score", "entry_ref", "invalidation",
                     "atr", "conviction_prior"):
            value = getattr(self, name)
            if isinstance(value, (bool, str, bytes)):
                raise TypeError(f"setup {name} is not a number")
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError(
                    f"setup {name} is not a number") from exc
            if not math.isfinite(number):
                raise ValueError(f"setup {name} is not finite")
            setattr(self, name, number)
        if not isinstance(self.targets, (list, tuple, dict)) \
                or not isinstance(self.entry_zone,
                                  (list, tuple)) \
                or not isinstance(self.factors, (list, tuple)) \
                or not isinstance(self.live_context, dict) \
                or not isinstance(self.management, dict):
            raise TypeError("setup containers are corrupt")
        for value in self.entry_zone:
            if isinstance(value, (bool, str, bytes)):
                raise TypeError("setup entry_zone is corrupt")
            try:
                zone = float(value)
            except (TypeError, ValueError, OverflowError) as exc:
                raise TypeError(
                    "setup entry_zone is corrupt") from exc
            if not math.isfinite(zone):
                raise ValueError("setup entry_zone is corrupt")
        # Order4c validation: corrupt geometry/identity fields
        # fail closed at construction instead of persisting and
        # routing later (NaN target, inverted zone, junk factor
        # types, impossible conviction all rode through).
        if len(self.entry_zone) not in (0, 2) or (
                len(self.entry_zone) == 2 and not (
                    # [0, 0] is the producers' unknown-zone
                    # sentinel, not an inverted zone.
                    (float(self.entry_zone[0]) == 0.0
                     and float(self.entry_zone[1]) == 0.0)
                    or 1e-4 <= float(self.entry_zone[0])
                    <= float(self.entry_zone[1]))):
            raise ValueError("setup entry_zone is corrupt")
        _targets = (self.targets.values()
                    if isinstance(self.targets, dict)
                    else self.targets)
        for value in _targets:
            if isinstance(value, (bool, str, bytes)):
                raise TypeError("setup targets are corrupt")
            try:
                target = float(value)
            except (TypeError, ValueError, OverflowError) as exc:
                raise TypeError(
                    "setup targets are corrupt") from exc
            if not math.isfinite(target) or target < 1e-4:
                raise ValueError("setup targets are corrupt")
        if any(not isinstance(f, str) for f in self.factors):
            raise TypeError("setup factors are corrupt")
        if not isinstance(self.kind, str):
            raise TypeError("setup kind is corrupt")
        if self.atr < 0 or self.entry_ref < 0 \
                or self.invalidation < 0 \
                or 0 < self.entry_ref < 1e-4 \
                or 0 < self.invalidation < 1e-4:
            raise ValueError("setup geometry is corrupt")
        # Exec5: wrong-side geometry / huge score / target
        # flood persisted active and routed later.
        if abs(self.score) > 1e6 or self.entry_ref > 1e7 \
                or self.invalidation > 1e7 or self.atr > 1e7:
            raise ValueError("setup geometry is corrupt")
        _tvals = [float(v) for v in _targets]
        if len(_tvals) > 64 or any(t > 1e7 for t in _tvals):
            raise ValueError("setup targets are corrupt")
        if self.entry_ref > 0:
            if self.invalidation > 0 and \
                    (self.entry_ref - self.invalidation) \
                    * self.direction <= 0:
                raise ValueError("setup invalidation wrong side")
            if any((t - self.entry_ref) * self.direction <= 0
                   for t in _tvals):
                raise ValueError("setup target wrong side")
        for name in ("formation_ts", "touch_ts", "created_ts",
                     "last_fired_bar", "expiry_ts"):
            value = getattr(self, name)
            if value is not None and not isinstance(value, str):
                raise TypeError(f"setup {name} is corrupt")
        if self.thesis_id is not None and (
                type(self.thesis_id) is not str
                or not self.thesis_id.strip()
                or self.thesis_id != self.thesis_id.strip()):
            raise ValueError("setup thesis_id is corrupt")
        if self.thesis_version is not None:
            version = _exact_int(self.thesis_version)
            if version is None or version < 0:
                raise ValueError("setup thesis_version is corrupt")
            self.thesis_version = version
        if self.sweep_index is not None:
            sweep = _exact_int(self.sweep_index)
            if sweep is None or sweep < 0:
                raise ValueError("setup sweep_index is corrupt")
            self.sweep_index = sweep
        if self.alert_id is not None and (
                type(self.alert_id) is not str
                or not self.alert_id.strip()
                or self.alert_id != self.alert_id.strip()):
            raise ValueError("setup alert_id is corrupt")
        if not 0.0 <= self.conviction_prior <= 1.0:
            raise ValueError("setup conviction_prior is corrupt")
        # Mirror validity._prior: 0/1 are corrupt, not
        # certainty, and the prior lives in [0.05, 0.95].
        self.conviction_prior = (
            min(0.95, max(0.05, self.conviction_prior))
            if 0.0 < self.conviction_prior < 1.0 else 0.6)
        if self.conviction_log_odds is not None:
            if isinstance(self.conviction_log_odds,
                          (bool, str, bytes)):
                raise TypeError("setup conviction is corrupt")
            try:
                log_odds = float(self.conviction_log_odds)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError(
                    "setup conviction is corrupt") from exc
            if not math.isfinite(log_odds):
                raise ValueError("setup conviction is corrupt")
            # Cap at validity.LOG_ODDS_MAX: stale certainty
            # (1e308) sat at conviction 1.0 where a breach
            # could never collapse the binding read.
            self.conviction_log_odds = max(
                -3.0, min(3.0, log_odds))
        judged = _exact_int(self.conviction_bars_judged)
        if judged is None or judged < 0:
            raise ValueError("setup conviction_bars_judged corrupt")
        self.conviction_bars_judged = min(10 ** 9, judged)
        if not isinstance(self.conviction_detail, str):
            raise TypeError("setup conviction_detail is corrupt")
        # trigger_tf must name a real clock even when an
        # explicit trigger_kind rides along.
        trigger_kind_for(self.trigger_tf)
        # Break aliasing with the caller's containers: later
        # mutation of the source dict/list must not rewrite
        # the persisted setup.
        for name in ("factors", "entry_zone", "targets",
                     "live_context", "management", "history"):
            setattr(self, name,
                    copy.deepcopy(getattr(self, name)))
        # Secret dress never persists with the setup (order11c;
        # order13c conviction_detail/factors/kind carried it
        # verbatim and secret-shaped identities persisted).
        self.live_context = _scrub_secrets(self.live_context)
        self.management = _scrub_secrets(self.management)
        self.history = _scrub_secrets(self.history)
        _terminal_context_refusal(self.live_context)
        _terminal_context_refusal(self.management)
        self.conviction_detail = _redact_text(
            self.conviction_detail)[:2000]
        self.factors = [_redact_text(f)[:2000]
                        for f in self.factors]
        self.kind = _redact_text(self.kind)[:2000]
        for name in ("setup_id", "parent_setup_id", "playbook",
                     "route", "alert_id", "thesis_id"):
            value = getattr(self, name)
            if type(value) is str and _redact_text(value) != value:
                raise ValueError(f"setup {name} is not a name")
        # The trigger kind always names the setup's own trigger
        # clock — never a hardcoded H1 default.  An explicit
        # kind (from the registry spec) is kept; an empty one
        # is derived from trigger_tf.
        if not self.trigger_kind:
            self.trigger_kind = trigger_kind_for(self.trigger_tf)
        elif not isinstance(self.trigger_kind, str) \
                or not re.fullmatch(r"[A-Za-z0-9_]+",
                                    self.trigger_kind):
            raise ValueError("setup trigger_kind is corrupt")

    @property
    def active(self) -> bool:
        return self.stage in ACTIVE_STAGES

    @property
    def armed(self) -> bool:
        return self.stage in (STAGE_DETECTED, STAGE_ARMED)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "TrackedSetup":
        if type(d) is not dict:
            raise TypeError("setup record is not an object")
        known = {f for f in cls.__dataclass_fields__}
        unknown = [k for k in d if k not in known]
        if unknown:
            # A respelled stage key dropped here resurrected a
            # filled setup as detected (order11c); unknown keys
            # are corrupt state, never silently dropped.
            raise TypeError(
                f"setup record has unknown fields: {unknown!r}")
        setup = cls(**copy.deepcopy(d))
        if setup.history and \
                setup.history[-1].get("stage") != setup.stage:
            raise ValueError(
                "setup history disagrees with its stage")
        return setup


def sanitize_context(ctx) -> tuple[dict, int]:
    """JSON-safe subset of a signal's live_context.

    Returns (clean_dict, dropped_key_count).  Values that are
    not plain data (frames, objects) are dropped and COUNTED —
    the count rides on the setup record so a lossy rebuild is a
    journaled fact, never a silent one.  Non-finite floats are
    dropped too (they serialize as invalid JSON), key
    collisions after str() are counted rather than silently
    overwriting, and cyclic / over-deep structures are dropped
    instead of recursing to death."""

    budget = [10000]  # Exec5: shared DAG expanded unbounded

    def clean(v, depth, seen):
        budget[0] -= 1
        if budget[0] < 0:
            return False, None
        if v is None or type(v) is bool:
            return True, v
        if type(v) is int:
            return (abs(v) <= 10 ** 15, v)
        if type(v) is str:
            if len(v) > 10000:
                return False, None
            return True, _redact_text(v)
        if isinstance(v, float):
            return (math.isfinite(v), v if math.isfinite(v)
                    else None)
        if depth > 32 or id(v) in seen:
            return False, None
        if isinstance(v, (list, tuple)):
            seen = seen | {id(v)}
            out = []
            stored = list(list.__iter__(v)) \
                if isinstance(v, list) \
                else list(tuple.__iter__(v))
            for item in stored:
                ok, cv = clean(item, depth + 1, seen)
                if not ok:
                    return False, None
                out.append(cv)
            return True, out
        if isinstance(v, dict):
            seen = seen | {id(v)}
            out = {}
            canons = set()
            for k, item in dict.items(v):
                try:
                    ks = str(k)
                except Exception:  # noqa: BLE001 hostile key
                    return False, None
                if _is_secret_key(ks):
                    return False, None
                canon = _dup_key_canon(ks)
                if canon in canons:
                    return False, None
                canons.add(canon)
                ok, cv = clean(item, depth + 1, seen)
                if not ok or ks in out:
                    return False, None
                out[ks] = cv
            return True, out
        return False, None

    if ctx is None:
        return {}, 0
    if not isinstance(ctx, dict):
        return {}, 1
    out: dict = {}
    dropped = 0
    # Respelled duplicate keys at the top level: both
    # spellings drop (order13c) — keeping the first is
    # still one of two truths.
    canon_counts: dict = {}
    for k, _v in dict.items(ctx):
        if type(k) is not str:
            continue
        canon = _dup_key_canon(k)
        canon_counts[canon] = canon_counts.get(canon, 0) + 1
    for k, v in dict.items(ctx):
        try:
            ks = str(k)
        except Exception:  # noqa: BLE001 hostile key
            dropped += 1
            continue
        if _is_secret_key(ks) or canon_counts.get(
                _dup_key_canon(ks), 0) > 1:
            dropped += 1
            continue
        ok, cv = clean(v, 0, set())
        if ok and ks not in out:
            out[ks] = cv
        else:
            dropped += 1
    return out, dropped

class SetupLifecycleStore:
    """The active + recently-terminal setups, persisted.

    Persistence is an atomic JSON write (tmp + rename) beside
    the journal, so a crash mid-write never leaves a torn file.
    A store that cannot be read raises: the runner logs the
    failure loudly and starts empty (the journal still holds
    every candidate_detected event, so the audit trail survives
    even when the live set does not)."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._setups: dict[str, TrackedSetup] = {}
        # lexists + strict seam (win6c): a dangling symlink read
        # as a fresh empty roster, a FIFO blocked startup, and
        # duplicate "setups" keys dropped the live roster
        # last-wins.
        if os.path.lexists(self.path):
            raw = loads_state_json(read_state_text(self.path))
            if not isinstance(raw, dict) or not isinstance(
                    raw.get("setups"), list):
                raise TypeError(
                    "setup lifecycle state is not a setup map")
            for d in raw["setups"]:
                if not isinstance(d, dict):
                    raise TypeError(
                        "setup record is not an object")
                s = TrackedSetup.from_dict(d)
                if s.setup_id in self._setups or any(
                        _identity_twin(o.setup_id, s.setup_id)
                        for o in self._setups.values()):
                    # Duplicate (or encoded-duplicate) ids:
                    # last-wins would silently drop a live
                    # setup.  Corrupt state raises (order11c).
                    raise ValueError(
                        f"duplicate setup id in state: "
                        f"{s.setup_id!r}")
                if s.active and s.alert_id and any(
                        o.active and o.alert_id
                        and _identity_twin(o.alert_id, s.alert_id)
                        for o in self._setups.values()):
                    raise ValueError(
                        "duplicate active alert id in state")
                if s.active and s.ticket is not None and any(
                        o.active and o.ticket == s.ticket
                        for o in self._setups.values()):
                    # Size5c: register/transition refuse a second
                    # active owner of one broker ticket; a
                    # persisted file must not resurrect one.
                    raise ValueError(
                        f"duplicate active ticket in state: "
                        f"{s.ticket!r}")
                self._setups[s.setup_id] = s

    # -- persistence -------------------------------------------------
    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"setups": [s.to_dict() for s in
                              self._setups.values()]}
        atomic_write_json(self.path, payload)

    # -- registration --------------------------------------------------
    def register(self, setup: TrackedSetup, *, ts: str) -> bool:
        """Register a newly detected setup.  Returns False (and
        changes nothing) when an ACTIVE setup with the same ID
        already exists — re-detection is the same setup, not a
        new one.  A terminal setup with the same ID is replaced
        only when the new detection is a genuinely new instance
        (a later touch at the same level is the same instance
        key by construction, so a terminal record stays as the
        audit of the first life; the caller journals the
        re-detection on the scan record itself)."""
        if not isinstance(setup, TrackedSetup):
            raise TypeError("register expects a TrackedSetup")
        if type(ts) is not str or not ts.strip() or len(ts) > 128:
            return False
        if setup.stage in TERMINAL_STAGES:
            # A terminal record never resurrects as a fresh
            # detection under register().
            return False
        # Exec5: register() reset an order_submitted setup to
        # detected retaining its ticket (duplicate dispatch),
        # and two active setups could share one broker ticket.
        if setup.stage != STAGE_DETECTED:
            return False
        if setup.ticket is not None and any(
                s.active and s.ticket == setup.ticket
                for s in self._setups.values()):
            return False
        if setup.setup_id in self._setups or any(
                _identity_twin(o.setup_id, setup.setup_id)
                for o in self._setups.values()):
            return False
        if setup.alert_id and any(
                o.active and o.alert_id
                and _identity_twin(o.alert_id, setup.alert_id)
                for o in self._setups.values()):
            return False
        # Order4c: the store owns a COPY — later mutation of the
        # caller's object (targets, context, stage) must not
        # rewrite the persisted setup, and vice versa.  The
        # caller's stage/history still reflect registration.
        stored = copy.deepcopy(setup)
        stored.stage = STAGE_DETECTED
        stored.history.append(
            {"stage": STAGE_DETECTED, "ts": ts, "detail": ""})
        self._setups[stored.setup_id] = stored
        try:
            self.save()
        except Exception:
            # A failed persist must not leave a phantom setup
            # the disk never saw (retry would read duplicate).
            del self._setups[stored.setup_id]
            raise
        setup.stage = STAGE_DETECTED
        setup.history = copy.deepcopy(stored.history)
        return True

    # -- transitions ---------------------------------------------------
    def transition(self, setup_id: str, stage: str, *, ts: str,
                   detail: str = "", alert_id: str | None = None,
                   ticket: int | None = None) -> dict | None:
        """Move one setup to a new stage; returns the event dict
        for the runner to journal (None when the setup is unknown
        or already terminal — a terminal setup never moves
        again)."""
        if type(setup_id) is not str \
                or type(stage) is not str \
                or type(ts) is not str or not ts.strip() \
                or len(ts) > 128 \
                or type(detail) is not str or len(detail) > 10000:
            return None
        detail = _redact_text(detail)[:2000]
        s = self._setups.get(setup_id)
        if s is None or s.stage in TERMINAL_STAGES:
            return None
        if stage not in _ALL_STAGES:
            return None
        # Exec5: filled/submitted with no ticket ever recorded,
        # or a ticket another active setup already owns.
        _eff_ticket = ticket if ticket is not None else s.ticket
        _eff_alert = alert_id if alert_id is not None else s.alert_id
        if stage == STAGE_FILLED and _eff_ticket is None \
                and not _eff_alert:
            return None
        if ticket is not None and any(
                o is not s and o.active
                and o.ticket == _exact_int(ticket)
                for o in self._setups.values()):
            return None
        if stage not in _ALLOWED_TRANSITIONS.get(s.stage, ()):
            # Out-of-order jump (detected -> filled, backward
            # to detected, ...): refused, state untouched.
            return None
        clean_ticket = None
        if ticket is not None:
            clean_ticket = _exact_int(ticket)
            if clean_ticket is None or clean_ticket <= 0:
                return None
        if alert_id is not None and (
                type(alert_id) is not str
                or not alert_id.strip()
                or alert_id != alert_id.strip()):
            return None
        if alert_id is not None and any(
                o is not s and o.active and o.alert_id
                and _identity_twin(o.alert_id, alert_id)
                for o in self._setups.values()):
            return None
        prior = (s.stage, s.alert_id, s.ticket)
        s.stage = stage
        if alert_id is not None:
            s.alert_id = alert_id
        if ticket is not None:
            s.ticket = clean_ticket
        event = {"stage": stage, "ts": ts, "detail": detail}
        s.history.append(event)
        try:
            self.save()
        except Exception:
            s.stage, s.alert_id, s.ticket = prior
            s.history.pop()
            raise
        return {"setup_id": s.setup_id,
                "parent_setup_id": s.parent_setup_id,
                "playbook": s.playbook, **event}

    # -- thesis link ---------------------------------------------------
    def stamp_thesis(self, setup_id: str, thesis_id: str,
                     thesis_version: int | None) -> bool:
        """Record the parent thesis link on a registered setup
        (WS3: the link can resolve just after registration when
        the judgment cycle inside the scan's own record adopts
        the candidate).  Returns False for an unknown setup.
        Not a lifecycle transition — no history entry; the
        runner journals the link on the setup-event chain."""
        s = self._setups.get(setup_id)
        if s is None or s.stage in TERMINAL_STAGES:
            return False  # terminal records are audit, frozen
        if type(thesis_id) is not str \
                or not thesis_id.strip() \
                or thesis_id != thesis_id.strip():
            return False
        version = None
        if thesis_version is not None:
            version = _exact_int(thesis_version)
            if version is None or version < 0:
                return False
        prior = (s.thesis_id, s.thesis_version)
        s.thesis_id = thesis_id
        s.thesis_version = version
        try:
            self.save()
        except Exception:
            s.thesis_id, s.thesis_version = prior
            raise
        return True

    # -- lookups -------------------------------------------------------
    def get(self, setup_id: str) -> TrackedSetup | None:
        if not isinstance(setup_id, str):
            return None
        return self._setups.get(setup_id)

    def active(self, *, direction: int | None = None,
               armed_only: bool = False) -> list[TrackedSetup]:
        out = [s for s in self._setups.values() if s.active]
        if armed_only:
            out = [s for s in out if s.armed]
        if direction is not None:
            wanted = _exact_int(direction)
            if wanted not in (1, -1):
                return []
            out = [s for s in out if s.direction == wanted]
        out.sort(key=lambda s: (s.created_ts or "", s.setup_id))
        return out

    def by_ticket(self, ticket: int) -> TrackedSetup | None:
        wanted = _exact_int(ticket)
        if wanted is None or wanted <= 0:
            return None
        for s in self._setups.values():
            if s.ticket is not None and s.ticket == wanted:
                return s
        return None

    def by_alert_id(self, alert_id: str) -> TrackedSetup | None:
        if not isinstance(alert_id, str) or not alert_id.strip():
            return None
        for s in self._setups.values():
            if s.alert_id is not None and s.alert_id == alert_id:
                return s
        return None
