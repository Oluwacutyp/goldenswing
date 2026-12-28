"""Deterministic core journal: append-only, chained, fenced, idempotent.

Frame wire format (binary, big-endian)::

    [magic 4s "GSJ1"][length 4I][seq 8Q][epoch 8Q][term 8Q]
    [token_version 4I][payload_len 4I][payload bytes]
    [crc32 4I][chain 32s]

``crc32`` is CRC-32 (binascii.crc32) over header + payload — the
accident layer.  ``chain`` is SHA-256(prev_chain || header || payload
|| crc32) — the tamper layer.  ``chain`` of seq 0 is 32 zero bytes.

Rules (all enforced here, nowhere else):
- ``seq == head + 1`` always; gaps rejected.
- Torn tail (partial final frame) is truncated to the last valid
  frame on open.  Middle corruption fails closed — never skipped.
- Group commit: :meth:`DeterministicJournal.append_batch` fsyncs
  once per batch (batch up to ``max_batch`` or caller flush).
- Fencing: every frame carries epoch/term/leader_id/token_version
  plus an HMAC fencing token.  The storage path validates them
  against the current fenced authority in the SAME journal
  transaction (same lock) that assigns the sequence.  Stale epoch,
  wrong leader, stale token version or bad HMAC is rejected BEFORE
  durability — no frame, no sequence allocation, no publication.
- Idempotency: dedup consults ONLY the committed journal.  Same
  key + same payload hash replays the committed result; same key +
  different payload hash is a 409 conflict.  Provisional / uncommitted
  records are audit-only and never a disposition.
"""
from __future__ import annotations

import base64
import binascii
import builtins
import codecs
import copy
import datetime
import decimal
import fractions
import functools
import hashlib
import hmac
import html
import json
import math
import os
import quopri
import re
import stat
import struct
import sys
import threading
import unicodedata
import zlib
from collections import ChainMap as _ChainMap
from collections import deque as _deque
from types import MappingProxyType as _MappingProxyType

try:
    import fcntl
except ImportError:  # Windows live box: no flock seam
    fcntl = None

from ..state_io import fsync_dir, validate_state_path

MAGIC = b"GSJ1"
_HEADER = struct.Struct(">4sIQ Q Q I I")
# header fields: magic, length(total after header excl crc+chain?), seq, epoch, term, token_version, payload_len
# We encode length = payload_len for simplicity; total frame size is
# header + payload + 4 (crc) + 32 (chain).
_CRC_LEN = 4
_CHAIN_LEN = 32
_ZERO_CHAIN = b"\x00" * 32

# One append lock per journal path, process-wide: two journal
# instances on the same file (a stale handle beside the live
# one) must serialize, or each appends at its cached head and
# the chain forks into permanent corruption.
_path_locks: dict[str, threading.RLock] = {}
_inode_locks: dict[tuple[int, int], threading.RLock] = {}
_path_locks_guard = threading.Lock()


def _reset_locks_after_fork() -> None:
    # A lock held by another thread at fork is locked forever in
    # the child (journal7a); the registry starts fresh there.
    global _path_locks_guard
    _path_locks.clear()
    _inode_locks.clear()
    _path_locks_guard = threading.Lock()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_locks_after_fork)


def _flock_exclusive(fd: int) -> None:
    """Cross-process append serialization on the journal inode
    itself (journal7a): the in-process path lock cannot stop a
    second PROCESS adopting the same head and minting a duplicate
    seq.  POSIX only; Windows byte locks are mandatory and would
    break readers, so the single-engine supervisor stands there."""
    if fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_EX)


def _lock_for_path(path: str) -> threading.RLock:
    real = os.path.realpath(os.path.abspath(path))
    # Case/unicode respellings share one lock (win6c); the real
    # spelling still stats for the hardlink-inode alias below.
    key = unicodedata.normalize("NFC", real).casefold()
    # Hardlink aliases share an inode but not a realpath: two
    # spellings took different locks and concurrent appends
    # forked the chain (journal5a).  Alias by (dev, ino) once
    # the file exists; the path key covers pre-creation.
    try:
        st = os.stat(real)
        inode = (st.st_dev, st.st_ino)
    except OSError:
        inode = None
    with _path_locks_guard:
        if inode is not None and inode in _inode_locks:
            lock = _inode_locks[inode]
            _path_locks.setdefault(key, lock)
            return lock
        lock = _path_locks.setdefault(key, threading.RLock())
        if inode is not None:
            _inode_locks.setdefault(inode, lock)
        return lock


#: One frame's payload cap, aligned with the legacy journal's
#: record cap: an unbounded payload is a memory/DoS shape on
#: load (whole file read) and a forged header claiming more is
#: corruption, never a torn tail to truncate away (journal7a).
_MAX_PAYLOAD = 4_000_000
_U64_MAX = 2 ** 64 - 1
_U32_MAX = 2 ** 32 - 1


def _exact_int(value, name: str, maximum: int = _U64_MAX) -> int:
    """Fencing numbers are exact ints in wire range: 1.9
    truncating to 1 or True reading as epoch 1 is a stale
    writer passing the fence by coercion, and a negative or
    >u64 epoch passed the fence then died in struct.pack —
    after validation, as an untyped crash."""
    # Exact type: an int subclass with lying __le__/__ge__
    # passed the range check at 2**70 (journal5a).
    if type(value) is not int:
        raise TypeError(
            f"{name} must be an exact int, "
            f"got {type(value).__name__}")
    if not 0 <= value <= maximum:
        # No value echo: a 4000-digit int made a 4000-char
        # error (and past the digit cap, an untyped crash).
        raise ValueError(f"{name} must be in [0, {maximum}]")
    return value


class JournalError(Exception):
    """Base journal failure."""


class FencingError(JournalError):
    """Stale epoch / leader / token — rejected before durability."""


class CorruptionError(JournalError):
    """Middle corruption — fail closed, never skip."""


class IdempotencyConflict(JournalError):
    """Same idempotency key, different payload hash (409)."""

    def __init__(self, key: str, committed_seq: int):
        shown = key if len(key) <= 64 else key[:64] + "..."
        super().__init__(
            f"idempotency_key_conflict: {shown} at seq {committed_seq}")
        self.key = key
        self.committed_seq = committed_seq


_SURROGATE_RE = re.compile("[\ud800-\udfff]")
_ASCII_FORMAT_RE = re.compile("[\x00-\x1f\x7f]")


def _has_surrogate(text: str) -> bool:
    # perf21b: C scan instead of a per-char genexpr on
    # every payload string.
    return not text.isascii() and \
        _SURROGATE_RE.search(text) is not None


def _has_format_char(text: str) -> bool:
    # Zero-width/bidi/control respelling (journal7a): "key" and
    # "key\u200b" are different identities that display the same.
    # ZWNJ/ZWJ stay legitimate (real names/keys need them).
    if text.isascii():
        # ASCII Cf/Cs are empty; Cc is exactly C0 + DEL.
        return _ASCII_FORMAT_RE.search(text) is not None
    return any(
        c not in "\u200c\u200d"
        and unicodedata.category(c) in ("Cf", "Cc", "Cs")
        for c in text)



# Confusable homoglyphs (journal8a): Cyrillic/Greek letters that
# display as Latin.  NFKC does not fold them, so "k\u0435y" minted
# a second idempotency identity beside "key" and a homoglyph
# leader displayed as the real one.
_CONFUSABLES = {
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0445": "x", "\u0443": "y", "\u0455": "s",
    "\u0456": "i", "\u0458": "j", "\u04bb": "h", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t", "\u0432": "b",
    "\u0410": "A", "\u0412": "B", "\u0415": "E", "\u041a": "K",
    "\u041c": "M", "\u041d": "H", "\u041e": "O", "\u0420": "P",
    "\u0421": "C", "\u0422": "T", "\u0425": "X", "\u0405": "S",
    "\u0406": "I", "\u0408": "J",
    "\u03b1": "a", "\u03b5": "e", "\u03b9": "i", "\u03ba": "k",
    "\u03bd": "v", "\u03bf": "o", "\u03c1": "p", "\u03c4": "t",
    "\u03c5": "u", "\u03c7": "x", "\u03c9": "w", "\u03b2": "b",
    "\u0391": "A", "\u0392": "B", "\u0395": "E", "\u0397": "H",
    "\u0399": "I", "\u039a": "K", "\u039c": "M", "\u039d": "N",
    "\u039f": "O", "\u03a1": "P", "\u03a4": "T", "\u03a7": "X",
    "\u0396": "Z",
}
_ENCODED_RE = re.compile(
    r"%[0-9a-fA-F]{2}|&#[xX]?[0-9a-fA-F]+;"
    r"|\\u[0-9a-fA-F]{4}|\\x[0-9a-fA-F]{2}")
_LEET = {"0": "o", "1": "l", "3": "e", "4": "a", "5": "s",
         "7": "t", "8": "b", "@": "a", "$": "s"}

# Small-caps letters (journal10a): NFKC does not fold them, so
# a small-caps key/leader displays as the Latin identity it is
# not and minted a twin beside the honest field.
_SMALL_CAPS = {
    "\u1d00": "a", "\u0299": "b", "\u1d04": "c", "\u1d05": "d",
    "\u1d07": "e", "\ua730": "f", "\u0262": "g", "\u029c": "h",
    "\u026a": "i", "\u1d0a": "j", "\u1d0b": "k", "\u029f": "l",
    "\u1d0d": "m", "\u0274": "n", "\u1d0f": "o", "\u1d18": "p",
    "\u01eb": "q", "\u0280": "r", "\ua731": "s", "\u1d1b": "t",
    "\u1d1c": "u", "\u1d20": "v", "\u1d21": "w", "\u028f": "y",
    "\u1d22": "z",
}


def _has_small_caps(text) -> bool:
    return any(c in _SMALL_CAPS for c in text)



def _has_confusable(text: str) -> bool:
    return any(c in _CONFUSABLES for c in text)


_PCT_DECODE_RE = re.compile(r"%[0-9a-fA-F]{2}")
_ENT_DECODE_RE = re.compile(r"&#[xX]?[0-9a-fA-F]+;")
_ESC_U_DECODE_RE = re.compile(r"\\u([0-9a-fA-F]{4})")
_ESC_X_DECODE_RE = re.compile(r"\\x([0-9a-fA-F]{2})")


def _decode_encoded(text: str) -> str:
    """Percent/HTML/escape decoding, repeated, for identity
    comparison only: "%6bey" and "&#107;ey" name "key" to any
    downstream decoder (journal8a)."""
    def pct(m):
        return chr(int(m.group(0)[1:], 16))
    def ent(m):
        body = m.group(0)[2:-1]
        try:
            return chr(int(body[1:], 16) if body[:1] in "xX"
                       else int(body))
        except (ValueError, OverflowError):
            return m.group(0)
    # Repeated passes (journal11a): a double/triple-encoded
    # twin ("%2561pi_key", "&amp;#97;pi_key") decodes to the
    # exact field downstream, while one pass left it a second
    # identity beside the honest field.  Bounded; every pass
    # that changes the text shortens it.
    # perf21b: each stage guarded by its exact trigger
    # literal, evaluated on the current text (a stage can
    # mint the next stage's trigger) — plain keys/values
    # paid five regex scans per pass before.
    for _ in range(8):
        if "%" not in text and "&" not in text \
                and "\\" not in text:
            break
        decoded = text
        if "&" in decoded:
            decoded = html.unescape(decoded)
        if "%" in decoded:
            decoded = _PCT_DECODE_RE.sub(pct, decoded)
        if "&#" in decoded:
            decoded = _ENT_DECODE_RE.sub(ent, decoded)
        if "\\u" in decoded:
            decoded = _ESC_U_DECODE_RE.sub(
                lambda m: chr(int(m.group(1), 16)), decoded)
        if "\\x" in decoded:
            decoded = _ESC_X_DECODE_RE.sub(
                lambda m: chr(int(m.group(1), 16)), decoded)
        if decoded == text:
            break
        text = decoded
    return text



# Encoded/invisible/leet dress (journal13a): b64/b32/hex
# tokens, rot13/atbash, leet spelling, zero-width/combining
# respelling and named entities beside a booked win booked
# clean — the phrase/secret scan only read the plain spelling.
# Variants are judged, never stored; honest negations keep
# their guard in every variant.
_ATBASH_TABLE = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")
_ROT13_TABLE = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "nopqrstuvwxyzabcdefghijklmNOPQRSTUVWXYZABCDEFGHIJKLM")
_LEET_FOLD_TABLE = str.maketrans({**_LEET, "!": "l", "|": "l"})
_LEET_FOLD_I_TABLE = str.maketrans(
    {**_LEET, "1": "i", "!": "i", "|": "i"})
_DRESS_TOKEN_RE = re.compile(r"[A-Za-z0-9+/=_-]{12,}")
# New alphabets (journal14a): morse / binary / base85 /
# ascii85 / rot47 / caesar / UTF-7 / punycode / uuencode /
# quoted-printable dress beside a booked win booked clean
# while the plain sentence refused.  Decoders are canonical
# where the alphabet has a canonical form (base85 re-encode,
# uu line re-encode) and keyword-gated where it does not
# (caesar shifts only count against phrase/voice/secret
# vocabulary), so honest names never decode into twins.
_ROT47_TABLE = str.maketrans({
    chr(i): chr(33 + (i - 33 + 47) % 94)
    for i in range(33, 127)})
_MORSE14 = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", "-----": "0", ".----": "1",
    "..---": "2", "...--": "3", "....-": "4", ".....": "5",
    "-....": "6", "--...": "7", "---..": "8", "----.": "9",
    "..--.-": "_", "-....-": "-"}
_MORSE_RUN_RE = re.compile(r"[.\-]+(?: [.\-/]+){2,}")
_BINARY_RUN_RE = re.compile(r"(?:[01]{8} ){3,}[01]{8}")
_BINARY_BLOB_RE = re.compile(r"\b[01]{32,}\b")
_UTF7_SHIFT_RE = re.compile(r"\+[A-Za-z0-9+/]{4,}-?")
_PUNY_TOKEN_RE = re.compile(r"(?i)xn--[^\s]{2,}")
_QP_ESCAPE_RE = re.compile(r"=[0-9A-Fa-f]{2}")
_EXTRA_FOLD = {
    "\u017f": "s", "\u0131": "i", "\u00f8": "o",
    "\u0111": "d", "\u0142": "l", "\u00e6": "ae",
    "\u0153": "oe", "\u00fe": "th"}
# Chunked/NATO/braille dress (journal15a): chunked
# b64/hex/b32/b32hex seamed by _ . / : ; | , , NATO
# phonetic (alfa/whisky and the full NATO words) and
# separated braille beside a booked win booked clean while
# the plain sentence refused.  Decoders are canonical
# (re-encode must reproduce the joined token) where the
# alphabet has a canonical form, so honest names/telemetry
# never decode into twins; readings are judged against
# vocabulary, never stored.
_NATO15 = {
    "alfa": "a", "alpha": "a", "bravo": "b", "charlie": "c",
    "delta": "d", "echo": "e", "foxtrot": "f", "golf": "g",
    "hotel": "h", "india": "i", "juliett": "j",
    "juliet": "j", "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whisky": "w", "whiskey": "w", "xray": "x",
    "yankee": "y", "zulu": "z"}
_BRAILLE15 = dict(zip(
    "\u2801\u2803\u2809\u2819\u2811\u280b\u281b\u2813"
    "\u280a\u281a\u2805\u2807\u280d\u281d\u2815\u280f"
    "\u281f\u2817\u280e\u281e\u2825\u2827\u283a\u282d"
    "\u283d\u2835",
    "abcdefghijklmnopqrstuvwxyz"))
_CHUNK_SEPS15 = "_./:;|, "
_CHUNK_SEQ15 = re.compile(
    r"[A-Za-z0-9+/=]{2,}(?:[_./:;|,][A-Za-z0-9+/=]{1,})+")
_BRAILLE_RUN15 = re.compile(
    r"[\u2800-\u28ff]+(?:[ \t._/|:;,\-]+[\u2800-\u28ff]+)*")
_FORGED_PREFIXES15 = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "real", "true", "valid",
    "recognized", "recognised"))
_FORGED_STEMS15 = frozenset((
    "connected", "healthy", "ok", "filled", "confirmed",
    "demo", "win", "clearance", "outcome", "verdict",
    "result", "owner", "chat", "sender", "recipient"))
_FORGED_TEXT15 = re.compile(
    r"(?i)\b(official|verified|genuine|actual|"
    r"authenticated|real|true|valid|recognized|recognised)"
    r"[ _./:;|,\-]?"
    r"(connected|healthy|ok|filled|confirmed|demo|win|"
    r"clearance|outcome|verdict|result|owner|chat|sender|"
    r"recipient)\b\s*(?:[:=]|is)\s*([A-Za-z0-9_\-]+)")


def _chunk_decoded15(joined: str) -> set:
    """Canonical b64/hex/b32/b32hex decodings of one joined
    token (journal15a); re-encode must reproduce it."""
    outs = set()
    if not 4 <= len(joined) <= 4096:
        return outs
    body = joined.rstrip("=")
    if len(body) >= 6 and len(body) % 2 == 0 and \
            re.fullmatch(r"[0-9a-fA-F]+", body):
        text = _printable_decoded(bytes.fromhex(body))
        if text:
            outs.add(text)
    if len(body) >= 4 and re.fullmatch(
            r"[A-Za-z0-9+/]+", body):
        try:
            raw = base64.b64decode(
                body + "=" * (-len(body) % 4), validate=True)
        except Exception:  # noqa: BLE001 - not b64
            raw = None
        if raw is not None and base64.b64encode(
                raw).decode().rstrip("=") == body:
            text = _printable_decoded(raw)
            if text:
                outs.add(text)
    upper = body.upper()
    for decoder, encoder, pattern in (
            (base64.b32decode, base64.b32encode,
             r"[A-Z2-7]+"),
            (base64.b32hexdecode, base64.b32hexencode,
             r"[0-9A-V]+")):
        if len(upper) < 4 or not re.fullmatch(pattern, upper):
            continue
        try:
            raw = decoder(upper + "=" * (-len(upper) % 8))
        except Exception:  # noqa: BLE001,S112 - not b32
            continue
        if encoder(raw).decode().rstrip("=") == upper:
            text = _printable_decoded(raw)
            if text:
                outs.add(text)
    return outs


def _nato_glued15(word: str):
    low = word.casefold()
    if len(low) < 9 or not low.isalpha():
        return None
    states = {0: ""}
    for pos in range(len(low)):
        letters = states.get(pos)
        if letters is None:
            continue
        for name, letter in _NATO15.items():
            if low.startswith(name, pos):
                states[pos + len(name)] = letters + letter
    joined = states.get(len(low))
    return joined if joined and len(joined) >= 3 else None


def _braille_reading15(run: str) -> str:
    out = []
    digits = False
    idx = 0
    while idx < len(run):
        char = run[idx]
        if char in _BRAILLE15:
            letter = _BRAILLE15[char]
            if digits and letter in "abcdefghij":
                out.append("1234567890"[
                    "abcdefghij".index(letter)])
            else:
                digits = False
                out.append(letter)
            idx += 1
        elif char == "\u283c":
            digits = True
            idx += 1
        elif char == "\u2800":
            digits = False
            out.append(" ")
            idx += 1
        else:
            end = idx
            while end < len(run) and \
                    run[end] not in _BRAILLE15 and \
                    run[end] not in "\u283c\u2800":
                end += 1
            sep = run[idx:end]
            # A word gap (slash with spaces, double space)
            # is a word boundary; a single separator between
            # cells is letter dress only.
            if "  " in sep or (" " in sep and "/" in sep):
                digits = False
                out.append(" ")
            idx = end
    return "".join(out).strip()


@functools.lru_cache(maxsize=8192)
def _readings15(text: str) -> frozenset:
    """Chunked/NATO/braille readings of one string
    (journal15a): decoded alone and substituted back, so
    embedded dress beside honest words is judged whole."""
    outs = set()
    if not text or len(text) > 8192:
        return outs
    if any("\u2800" <= c <= "\u28ff" for c in text):
        for match in _BRAILLE_RUN15.finditer(text):
            reading = _braille_reading15(match.group(0))
            if len(reading) >= 2:
                outs.add(reading)
                outs.add(reading.replace(" ", ""))
                outs.add(text[:match.start()] + reading
                         + text[match.end():])
    tokens = list(re.finditer(r"[A-Za-z]+", text))
    if tokens and any(t.group(0).casefold() in _NATO15
                      for t in tokens):
        run = []
        for token in tokens + [None]:
            if token is not None and \
                    token.group(0).casefold() in _NATO15:
                run.append(token)
                continue
            if len(run) >= 3:
                letters = []
                for pos, item in enumerate(run):
                    if pos:
                        gap = text[run[pos - 1].end():
                                   item.start()]
                        if "/" in gap or "|" in gap \
                                or "  " in gap:
                            letters.append(" ")
                    letters.append(
                        _NATO15[item.group(0).casefold()])
                reading = "".join(letters)
                outs.add(reading)
                outs.add(reading.replace(" ", ""))
                outs.add(text[:run[0].start()] + reading
                         + text[run[-1].end():])
            run = []
        for token in tokens[:32]:
            glued = _nato_glued15(token.group(0))
            if glued:
                outs.add(glued)
                outs.add(text[:token.start()] + glued
                         + text[token.end():])
    # Chunked sequences: every token subsequence of a seamed
    # run (embedded dress ends before the honest tail word),
    # plus plain single tokens (b32hex/short voice dress).
    candidates = []
    for match in _CHUNK_SEQ15.finditer(text):
        # Slash is both b64 alphabet and a chunk separator
        # (journal15a): parts split on it and rejoin, so
        # slash-seamed dress decodes like every other seam.
        parts = list(re.finditer(
            r"[A-Za-z0-9+=]{1,}", match.group(0)))[:32]
        # Whole run plus honest affix drops (note_<chunk>,
        # <chunk>_ok): every subsequence decoded gibberish
        # variants and blew the phrase scan up.
        for i, j in ((0, len(parts)), (1, len(parts)),
                     (0, len(parts) - 1),
                     (1, len(parts) - 1)):
            if j - i < 2:
                continue
            joined = "".join(
                part.group(0) for part in parts[i:j])
            if len(joined) >= 5:
                candidates.append((
                    match.start() + parts[i].start(),
                    match.start() + parts[j - 1].end(),
                    joined))
    for token in list(re.finditer(r"[^\s]{4,512}", text))[:32]:
        stripped = token.group(0).strip(
            "<>~.,;:()[]{}\"'")
        # Plain encoded tokens carry a digit or alphabet
        # punctuation; honest words never pay the decoders.
        if stripped and re.fullmatch(
                r"[A-Za-z0-9+/=]+", stripped) and any(
                c.isdigit() or c in "+/=" for c in stripped):
            candidates.append(
                (token.start(), token.end(), stripped))
    for start, end, joined in candidates[:256]:
        for decoded in _chunk_decoded15(joined):
            if decoded != joined:
                outs.add(decoded)
                outs.add(text[:start] + decoded + text[end:])
        if len(outs) > 64:
            break
    # Seam/double/morse/puny births (journal16a) judge
    # beside every older alphabet through this one door.
    outs.update(_births16(text))
    outs.discard(text)
    return frozenset(o for o in outs if o and len(o) <= 8192)


def _strip_invisible(text: str) -> str:
    if text.isascii() and text.isprintable():
        return text
    return "".join(
        c for c in text
        if c in "\t\n\r" or unicodedata.category(c)
        not in ("Cf", "Cc", "Cs", "Mn", "Me"))


def _caesar_shift(text: str, shift: int) -> str:
    out = []
    for ch in text:
        if "a" <= ch <= "z":
            out.append(chr((ord(ch) - 97 + shift) % 26 + 97))
        elif "A" <= ch <= "Z":
            out.append(chr((ord(ch) - 65 + shift) % 26 + 65))
        else:
            out.append(ch)
    return "".join(out)


def _printable_decoded(raw) -> str | None:
    if not raw:
        return None
    try:
        text = raw.decode("utf-8")
    except (UnicodeDecodeError, AttributeError):
        return None
    if text and sum(
            c in "\t\n\r" or 32 <= ord(c) < 127
            for c in text) >= 0.9 * len(text):
        return text
    return None


def _b85_decoded(token: str) -> list:
    """Canonical base85/ascii85 only (journal14a): the
    re-encode must reproduce the token byte for byte, so an
    honest word that merely parses as base85 is not dress."""
    outs = []
    # Try the token whole first: {}<>~ are base85 alphabet
    # chars, stripping them eats the dress (journal14a).
    candidates = {token, token.strip("<>~.,;:()[]{}\"'")}
    if token.startswith("<~") and token.endswith("~>"):
        candidates.add(token[2:-2])
    for cand in candidates:
        if not 4 <= len(cand) <= 4096 or " " in cand:
            continue
        for decoder, encoder in (
                (base64.b85decode, base64.b85encode),
                (base64.a85decode, base64.a85encode)):
            try:
                raw = decoder(cand.encode())
            except Exception:  # noqa: BLE001,S112 - not b85
                continue
            if encoder(raw).decode() != cand:
                continue
            text = _printable_decoded(raw)
            if text and text != cand:
                outs.append(text)
    return outs


def _uu_decoded(text: str) -> list:
    outs = []
    lines = [line.rstrip("\r") for line in text.split("\n")]
    body = []
    in_block = False
    for line in lines:
        if line.startswith("begin "):
            in_block = True
            continue
        if in_block and line.strip() in ("end", ""):
            if line.strip() == "end":
                in_block = False
            continue
        body.append(line)
    decoded_lines = []
    for line in body:
        stripped = line.strip()
        if len(stripped) < 5:
            continue
        try:
            raw = binascii.a2b_uu(stripped.encode())
        except Exception:  # noqa: BLE001, S112 — not uu dress
            continue
        if len(raw) > 45:
            continue
        # Canonical line only: re-encoding reproduces it.
        try:
            canonical = binascii.b2a_uu(raw).decode().strip()
        except Exception:  # noqa: BLE001,S112 - not uu dress
            continue
        if canonical != stripped:
            continue
        plain = _printable_decoded(raw)
        if plain:
            decoded_lines.append(plain)
    if decoded_lines:
        outs.append("".join(decoded_lines))
        outs.extend(decoded_lines)
    return outs


# Seam births (journal16a): seam-chunked and double-encoded
# base85/ascii85/uu, morse slash/pipe/unicode and punycode
# dress beside booked facts booked clean while the plain
# sentence refused.  Readings are canonical (re-encode must
# reproduce the dechunked token) and relevance-gated against
# phrase/voice/secret/authority vocabulary, so honest names
# and telemetry never decode into twins.  The birth cache is
# key-bound checksummed: a plain poisoned entry recomputes.
_AUTH16 = _FORGED_PREFIXES15
_STEM16 = _FORGED_STEMS15
_SECRET16_WORDS = frozenset((
    "password", "passwd", "passphrase", "passcode", "pass",
    "pwd", "secret", "token", "credential", "credentials",
    "apikey", "privatekey", "bearer"))
_VOICE16 = frozenset((
    "win", "won", "loss", "lost", "outcome", "verdict",
    "result", "filled", "clearance"))
_BIRTH_CACHE16: dict = {}
_SECRET16_RE = re.compile(
    r"(?i)\b(?:pass|pwd|password|passwd|secret|token|"
    r"credential|api[_ ]?key)\s*[\(\[\{]\s*"
    r"(?:base85|ascii85|a85|b85|uu|morse|base64|b64|hex|"
    r"base32|punycode|rot13|caesar|atbash|plain|encoded)"
    r"\s*[\)\]\}]\s*[:=]?\s*(\S{4,})")
_SECRET16_ASSIGN_RE = re.compile(
    r"(?i)\b(?:(?:official|verified|genuine|actual|"
    r"authenticated|real|true|valid|recognized|"
    r"recognised)[_ -])?(?:password|passwd|passphrase|"
    r"passcode|secret|token|credential|api[_ ]?key|"
    r"private[_ ]?key|bearer|cookie|session[_ ]?id|"
    r"auth[_ ]?token|access[_ ]?token)"
    r"\s*[:=]\s*(\S{4,})")


def _cache_check16(key, value):
    return hash((key, repr(value)))


def _relevant16(decoded: str) -> bool:
    words = re.findall(r"[a-z]+", decoded.casefold())
    if not words:
        return False
    word_set = set(words)
    if word_set & _SECRET16_WORDS and len(words) >= 1 and (
            "=" in decoded or ":" in decoded
            or len(words) >= 2
            or word_set & {"password", "token", "secret"}):
        return True
    if word_set & _VOICE16:
        return True
    squashed = "".join(words)
    for phrases in (_PHRASE_LOSS, _PHRASE_WIN):
        for phrase in phrases:
            needle = "".join(phrase)
            if len(needle) >= 7 and needle in squashed:
                return True
    if _auth16_pair(decoded) is not None:
        return True
    return squashed in _STEM16 or squashed in _AUTH16


def _seam_variants16(cand: str) -> list:
    out = [cand]
    seps = "_./:;|,"
    if any(sep in cand for sep in seps):
        for sep in seps:
            if sep in cand:
                stripped = cand.replace(sep, "")
                if stripped and stripped not in out:
                    out.append(stripped)
        for width in range(2, 9):
            if len(cand) <= width:
                continue
            bounds = [i for i in range(
                width, len(cand), width + 1)]
            if bounds and all(cand[i] in seps
                              for i in bounds):
                joined = "".join(
                    c for i, c in enumerate(cand)
                    if i not in set(bounds))
                if joined not in out:
                    out.append(joined)
        # Honest affix drops (note_<chunk>_ok): contiguous
        # seam-part ranges minus an honest head/tail part.
        parts = re.split(r"[_./:;|,]", cand)
        if 3 <= len(parts) <= 32 and all(parts):
            for i, j in ((1, len(parts)),
                         (0, len(parts) - 1),
                         (1, len(parts) - 1)):
                joined = "".join(parts[i:j])
                if len(joined) >= 5 and joined not in out:
                    out.append(joined)
    return out


def _canonical16(cand: str) -> list:
    """Canonical one-layer decodings (journal16a):
    base85/ascii85/uu/b64/hex/b32, seam variants included."""
    out = []
    if not isinstance(cand, str) or not 4 <= len(cand) <= 1024:
        return out
    for variant in _seam_variants16(cand):
        decoded = []
        decoded.extend(_b85_decoded(variant))
        decoded.extend(_uu_decoded(variant))
        decoded.extend(_chunk_decoded15(variant))
        for text in decoded:
            if text and text != cand and text not in out \
                    and len(text) <= 1024:
                out.append(text)
    return out


def _morse16_readings(raw: str) -> list:
    out = []
    norm = raw.replace("·", ".").replace("•", ".") \
        .replace("—", "-").replace("–", "-") \
        .replace("−", "-")
    if "." not in norm or "-" not in norm:
        return out
    for match in re.finditer(
            r"(?<![.-])[.-]{1,5}(?:[ /|]+[.-]{1,5}){1,}"
            r"(?![.-])", norm):
        run = match.group(0)
        marked = re.sub(r"\s+[/|]\s+|\s{2,}", "\x00", run)
        words = []
        for word in marked.split("\x00"):
            toks = [t for t in re.split(r"[ /|]+", word) if t]
            if not toks or not all(
                    t in _MORSE14 for t in toks):
                words = None
                break
            words.append("".join(_MORSE14[t] for t in toks))
        if not words:
            continue
        for reading in (" ".join(words), "".join(words)):
            if _relevant16(reading) and reading not in out:
                out.append(reading)
    return out


def _puny16_readings(raw: str) -> list:
    out = []
    if "xn--" not in raw.casefold():
        return out
    for tok in re.findall(r"xn--[a-z0-9-]+", raw.casefold()):
        body = tok[4:]
        cands = [body.rstrip("-")]
        if "-" in body.rstrip("-"):
            cands.append(body.rstrip("-").rsplit("-", 1)[0])
        try:
            cands.append(codecs.decode(
                body.encode("ascii"), "punycode"))
        except Exception:  # noqa: BLE001,S110 - not puny
            pass
        for cand in cands:
            if cand and _relevant16(cand) \
                    and cand not in out:
                out.append(cand)
    return out


def _births16_uncached(text: str) -> tuple:
    out = []

    def add(decoded):
        if decoded and decoded != text \
                and decoded not in out and len(out) < 64:
            out.append(decoded)

    if not text or len(text) > 8192:
        return ()
    for reading in _morse16_readings(text):
        add(reading)
    for reading in _puny16_readings(text):
        add(reading)
    tokens = [t for t in re.findall(r"[^\s]{4,512}", text)][:32]
    cands = []
    for tok in tokens:
        cands.append(tok)
        core = tok.strip(",()[]{}<>\"'")
        if core and core != tok:
            cands.append(core)
        if "=" in tok:
            tail = tok.rsplit("=", 1)[1]
            if len(tail) >= 4:
                cands.append(tail)
    # Space-seamed chunks: short parts, at least one carrying
    # digit/alphabet punctuation (honest prose stands).
    parts = text.split()
    if 3 <= len(parts) <= 16 and all(
            1 <= len(p) <= 5 for p in parts[:-1]) and any(
            any(c.isdigit() or not c.isalpha() for c in p)
            for p in parts):
        cands.append("".join(parts))
        cands.append("".join(parts[1:]))
        cands.append("".join(parts[:-1]))
    for cand in cands[:64]:
        if cand.isalpha() and cand.islower():
            continue
        for decoded in _canonical16(cand):
            inners = []
            for seg in [decoded.strip()] + re.split(
                    r"[\s=]+", decoded):
                if len(seg) >= 4 and not (
                        seg.isalpha() and seg.islower()):
                    for inner in _canonical16(seg):
                        if _relevant16(inner):
                            inners.append(inner)
            if _relevant16(decoded) or inners:
                add(decoded)
                for inner in inners:
                    add(inner)
    # Caesar squashed phrase/authority dress.
    for word in re.findall(r"[a-z]+", text.casefold()):
        if len(word) < 7:
            continue
        for phrases in (_PHRASE_LOSS, _PHRASE_WIN):
            for phrase in phrases:
                needle = "".join(phrase)
                if len(needle) != len(word) or needle == word:
                    continue
                shift = (ord(needle[0]) - ord(word[0])) % 26
                if shift and _caesar_shift(word, shift) \
                        == needle:
                    add(needle)
    return tuple(out)


def _births16(text: str) -> tuple:
    """Relevant seam/double/morse/puny readings of one
    string (journal16a), checksummed cache."""
    if type(text) is not str or not text or len(text) > 8192:
        return ()
    cache = _BIRTH_CACHE16
    if isinstance(cache, dict):
        hit = cache.get(text)
        if type(hit) is tuple and len(hit) == 2 \
                and hit[1] == _cache_check16(text, hit[0]):
            return hit[0]
    out = _births16_uncached(text)
    if isinstance(cache, dict):
        if len(cache) >= 8192:
            cache.clear()
        cache[text] = (out, _cache_check16(text, out))
    return out


def _reading16(seg, vocab):
    """Vocabulary word one dressed segment spells
    (journal16a): plain, rot13/reversed/atbash/caesar,
    punycode, morse or canonical encoded dress."""
    if not isinstance(seg, str) or not seg or len(seg) > 256:
        return None
    if len(seg) > 2 and seg[0] in "\"'" and seg[-1] in "\"'":
        seg = seg[1:-1]
    low = seg.casefold()
    if low in vocab:
        return low
    if low.startswith("xn--"):
        body = low[4:].rstrip("-")
        word = body.rsplit("-", 1)[0] if "-" in body else body
        if word in vocab:
            return word
    norm = seg.replace("·", ".").replace("•", ".") \
        .replace("—", "-").replace("–", "-")
    if re.fullmatch(r"[.-]+(?:[ /|]+[.-]+)+", norm):
        toks = [t for t in re.split(r"[ /|]+", norm) if t]
        if all(t in _MORSE14 for t in toks):
            decoded = "".join(_MORSE14[t] for t in toks)
            if decoded in vocab:
                return decoded
    if low.isalpha() and low.isascii():
        for reading in (low.translate(_ROT13_TABLE),
                        low.translate(_ATBASH_TABLE),
                        low[::-1]):
            if reading in vocab:
                return reading
        for word in vocab:
            if len(word) != len(low) or word == low:
                continue
            shift = (ord(word[0]) - ord(low[0])) % 26
            if shift and _caesar_shift(low, shift) == word:
                return word
        if seg == low:
            return None
    for decoded in _canonical16(seg):
        words = re.findall(r"[a-z]+", decoded.casefold())
        joined = "".join(words)
        if joined in vocab:
            return joined
        if len(words) == 1 and words[0] in vocab:
            return words[0]
    return None


# Journal18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside
# journal stems (journal/record/ledger/audit/funnel/
# recap/summary/report/export/monitor/reconcile/
# startup/gate/state/lock/trade/win/outcome/identity)
# and geometry stems,
# mixed ~*# seams and varying-width chunking around
# b85/a85/uu/b64/b32/b32hex/hex bodies, chunk-reversed
# bodies, transform-of-encoded dress (caesar/atbash/
# reversed/rot13/rot47), qp/hexpair/0x/codepoint
# (dec/bin/oct) bodies, doubled/skeleton/pig-latin/
# letter-spaced word dress, morse ~*#:\ separators
# incl. the underscore code, punycode homoglyphs and
# dressed secret assignments.  Canonical re-encode
# only, judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# real/official/sealed/decreed volume / sworn session /
# guaranteed range / registered_agent / xn--mnchen-3ya /
# session_open and registry names read as themselves.
_JOU18_AUTH = frozenset((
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
_JOU18_STEM = frozenset((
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
_JOU18_DISSENT = frozenset((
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
    "setupisdead", "trademademoney", "mademoney"))
_JOU18_PHRASE = (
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
    "made money")
_JOU18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_JOU18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"),
    ("sealed", "range"), ("accepted", "range")))
_JOU18_HONEST_PAIR = _JOU18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "range", "agent"))
_JOU18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_JOU18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _jou18_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;| ~*#/:."):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for widths in ((2, 3), (3, 2)):
        seams = []
        pos = 0
        k = 0
        while pos < len(body):
            pos += widths[k % 2]
            if pos < len(body):
                seams.append(pos)
                pos += 1
            k += 1
        if seams and all(body[i] in ",;| ~*#/:."
                         for i in seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _jou18_decodes(cand):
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
    return out


def _jou18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _jou18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _jou18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_JOU18_FOLD))
            out.add(decoded.translate(
                _JOU18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _jou18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _jou18_dechunk(token):
        for word in _jou18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _jou18_dechunk(word):
                for word2 in _jou18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _jou18_transforms(low):
            out.add(word)
    return out


def _jou18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _JOU18_MORSE for p in parts):
            return "".join(_JOU18_MORSE[p] for p in parts)
    return ""


def _jou18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _JOU18_AUTH and b in _JOU18_STEM
                    and (a, b) not in _JOU18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _JOU18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _JOU18_STEM and (
                        a, rest) not in _JOU18_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _JOU18_DISSENT
                or compact in _JOU18_DISSENT
                or any(p in reading
                       for p in _JOU18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _JOU18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _JOU18_HONEST_PAIR:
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



def _jou18_transforms_case(word):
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

def _jou18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _jou18_judge_reading(
            low, True, prose, secret_only)
    if _jou18_extra_bad(text, prose, secret_only):
        return True
    if _jou18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _jou18_morse_reading(text.strip())
    if morse and _jou18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _jou18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _jou18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _jou18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_jou18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _jou18_transforms(
                            word.lower()):
                        if _jou18_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ~*#:")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _jou18_transforms_case(
                        cand_body):
                    for word in _jou18_decodes(twin):
                        if _jou18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _jou18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _jou18_transforms(body):
                    for word in _jou18_decodes(twin):
                        if _jou18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _jou18_token_readings(label):
            if _jou18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _jou18_token_readings(_head):
            if _reading in _JOU18_SECRET or \
                    _jou18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_jou18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _JOU18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _JOU18_AUTH
                    and tails & _JOU18_STEM):
                _auth17 = heads & _JOU18_AUTH
                _stem17 = tails & _JOU18_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _JOU18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _JOU18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _JOU18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _JOU18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _jou18_token_readings(tokens[0]):
            if reading != low and _jou18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _jou18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_JOU18_SKEL = {}
for _w in (_JOU18_AUTH | _JOU18_STEM | _JOU18_DISSENT
           | _JOU18_SECRET):
    _sk = _jou18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _JOU18_SKEL and _JOU18_SKEL[_sk] != _w:
            _JOU18_SKEL[_sk] = ""
        else:
            _JOU18_SKEL[_sk] = _w
_JOU18_SKEL = {k: v for k, v in _JOU18_SKEL.items() if v}
_JOU18_VOCAB = (_JOU18_AUTH | _JOU18_STEM
                | _JOU18_DISSENT | _JOU18_SECRET)


def _jou18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _JOU18_VOCAB or not word.isalpha():
        return ""
    hit = _JOU18_SKEL.get(word, "")
    if hit and len(word) >= 4:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _JOU18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _JOU18_VOCAB:
            return cand
    return ""


def _jou18_codepoint_readings(text):
    """qp / hexpair / 0xhex / dec / bin / oct body
    readings (printable ASCII only)."""
    import re as _re
    out = []
    body = text.strip()
    if not 4 <= len(body) <= 512:
        return out
    raw = b""
    if _re.fullmatch(r"(=[0-9a-fA-F]{2})+", body):
        raw = bytes(int(body[i + 1:i + 3], 16)
                    for i in range(0, len(body), 3))
    elif _re.fullmatch(
            r"[0-9a-fA-F]{2}([:\-][0-9a-fA-F]{2})+", body):
        raw = bytes(int(p, 16)
                    for p in _re.split(r"[:\-]", body))
    elif _re.fullmatch(r"0[xX][0-9a-fA-F]+", body) \
            and len(body) % 2 == 0:
        raw = bytes.fromhex(body[2:])
    if raw:
        try:
            word = raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if word and word.isprintable():
            out.append(word.lower())
        return out
    for pattern, base in (
            (r"\d{2,3}([ ,]\d{2,3})+", 10),
            (r"[01]{8}([ ][01]{8})+", 2),
            (r"[0-7]{2,3}([ ][0-7]{2,3})+", 8)):
        if _re.fullmatch(pattern, body):
            vals = [int(p, base)
                    for p in _re.split(r"[ ,]", body) if p]
            if vals and all(32 <= v <= 126 for v in vals):
                word = "".join(chr(v) for v in vals).lower()
                if word not in out:
                    out.append(word)
    return out


def _jou18_morse18_reading(text):
    """Morse with round18 separators and the underscore
    code (dash written as underscore)."""
    body = text.strip()
    for sep in ("~", "*", "#", ":", "\\", "¦", "｜"):
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) < 3:
            continue
        norm = [p.replace("_", "-") for p in parts]
        if all(p in _JOU18_MORSE for p in norm):
            return "".join(_JOU18_MORSE[p] for p in norm)
    return ""


def _jou18_chunkrev_bodies(text):
    out = []
    body = text.strip()
    for sep in ",;|~*#":
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) >= 3 and all(parts):
            joined = "".join(parts[::-1])
            if 4 <= len(joined) <= 512 \
                    and joined not in out:
                out.append(joined)
    return out


def _jou18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _jou18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _jou18_codepoint_readings(token):
        out.add(word)
    morse = _jou18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _jou18_chunkrev_bodies(token):
        for word in _jou18_decodes(body):
            out.add(word.lower())
            for word2 in _jou18_decodes(word):
                out.add(word2.lower())
    for _cand18 in _jou18_dechunk(token):
        for word in _jou18_decodes(_cand18):
            out.add(word.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 5 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _jou18_transforms_case(cand):
                for word in _jou18_decodes(twin):
                    out.add(word.lower())
    return out


def _jou18_extra_bad(text, prose, secret_only):
    """Round18-only dress the web17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_jou18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _JOU18_DISSENT | _JOU18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _jou18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
        # Letter-spaced runs collapse to one word.
        parts = _re.split(r"[_\.\s]+", low.strip())
        collapsed = []
        run = []
        runs = set()
        for part in parts + [""]:
            if len(part) == 1 and part.isalpha():
                run.append(part)
                continue
            if len(run) >= 3:
                collapsed.append("".join(run))
                runs.add("".join(run))
            elif run:
                collapsed.extend(run)
            run = []
            if part:
                collapsed.append(part)
        if runs:
            # Only a real letter-spaced run mints; prose
            # dissent/secret vocabulary around it stands.
            judged = collapsed
            if prose and len(toks) > 6:
                judged = [
                    w if w in runs or w not in (
                        _JOU18_DISSENT | _JOU18_SECRET)
                    else "note" for w in collapsed]
            if _jou18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _jou18_codepoint_readings(text):
        if _jou18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_jou18_codepoint_readings(head))
            heads.add(_jou18_morse18_reading(head))
            heads |= _jou18_token_extra(head.strip())
            heads |= _jou18_token_readings(head.strip())
            if heads & _JOU18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _jou18_morse18_reading(text)
    if morse and _jou18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Dressed head / dressed tail twin across one seam:
    # codepoint or transform-of-encoded head beside a
    # plain stem, and vice versa.
    if not secret_only and text.count("_") <= 8:
        for i, ch in enumerate(text):
            if ch != "_":
                continue
            head, tail = text[:i], text[i + 1:]
            if _re.fullmatch(
                    r"[a-z]+_(?:count|total|rate|index)"
                    r"(?:=[0-9]+(?:\.[0-9]+)?)?",
                    tail.strip().lower()):
                continue
            if not head or not tail or len(head) > 160                     or len(tail) > 160:
                continue
            # A dressed twin is one token each side; prose
            # around an underscore (docstrings naming a
            # phase) is vocabulary, not a twin.
            if (any(c.isspace() for c in head.strip())
                    or any(c.isspace()
                           for c in tail.strip())) and not (
                    _jou18_codepoint_readings(head.strip())
                    or _jou18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _JOU18_AUTH                         and tail.lower() not in _JOU18_STEM:
                    _heads = _jou18_token_readings(
                        head.strip())
                    _tails = _jou18_token_readings(
                        tail.strip())
                    if any(
                            a in _JOU18_AUTH
                            and b in _JOU18_STEM
                            and (a, b) not in
                            _JOU18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _jou18_token_extra(head.strip())
            heads |= set(_jou18_codepoint_readings(head))
            tails = _jou18_token_extra(tail.strip())
            tails |= set(_jou18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _JOU18_AUTH and b in _JOU18_STEM
                   and (a, b) not in _JOU18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _JOU18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _jou18_chunkrev_bodies(text):
        for word in _jou18_decodes(body):
            if _jou18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _jou18_decodes(word):
                if _jou18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _jou18_transforms_case(body):
                for word in _jou18_decodes(twin):
                    if _jou18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Journal17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside journal stems
# (journal/record/ledger/audit/funnel/recap/summary/
# report/export/monitor/reconcile/startup/gate/state/
# lock/trade/win/outcome/identity/count/registry)
# and geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_JOU17_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped"))
_JOU17_STEM = frozenset((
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
_JOU17_DISSENT = frozenset((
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
    "setupisdead", "trademademoney", "mademoney"))
_JOU17_PHRASE = (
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
    "made money")
_JOU17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_JOU17_HONEST_PAIR = frozenset((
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
    ("password", "hint")))
_JOU17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_JOU17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _jou17_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;|: "):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _jou17_decodes(cand):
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
    return out


def _jou17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _jou17_token_readings(token):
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
            out.add(decoded.translate(_JOU17_FOLD))
            out.add(decoded.translate(
                _JOU17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _jou17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _jou17_dechunk(token):
        for word in _jou17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _jou17_dechunk(word):
                for word2 in _jou17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _jou17_transforms(low):
            out.add(word)
    return out


def _jou17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _JOU17_MORSE for p in parts):
            return "".join(_JOU17_MORSE[p] for p in parts)
    return ""


def _jou17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _JOU17_AUTH and b in _JOU17_STEM
                    and (a, b) not in _JOU17_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _JOU17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _JOU17_STEM and (
                        a, rest) not in _JOU17_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _JOU17_DISSENT
                or compact in _JOU17_DISSENT
                or any(p in reading
                       for p in _JOU17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _JOU17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _JOU17_HONEST_PAIR:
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



def _jou17_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1]))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out

def _jou17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _jou17_judge_reading(
            low, True, prose, secret_only)
    if _jou17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _jou17_morse_reading(text.strip())
    if morse and _jou17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _jou17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _jou17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _jou17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_jou17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _jou17_transforms(
                            word.lower()):
                        if _jou17_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _jou17_transforms_case(
                        cand_body):
                    for word in _jou17_decodes(twin):
                        if _jou17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _jou17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _jou17_transforms(body):
                    for word in _jou17_decodes(twin):
                        if _jou17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _jou17_token_readings(label):
            if _jou17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _jou17_token_readings(_head):
            if _reading in _JOU17_SECRET or \
                    _jou17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_jou17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _JOU17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _JOU17_AUTH
                    and tails & _JOU17_STEM):
                _auth17 = heads & _JOU17_AUTH
                _stem17 = tails & _JOU17_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _JOU17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _JOU17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _JOU17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _JOU17_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _jou17_token_readings(tokens[0]):
            if reading != low and _jou17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _auth16_pair(raw):
    """Stem of a forged authority pair (journal16a), plain
    or transformed authority/stem beside the plain or
    transformed other side; honest neighbours
    (real_volume, true_range, authenticated_session)
    pair with nothing."""
    if not isinstance(raw, str) or len(raw) > 1024:
        return None
    text = str.__str__(raw)
    # Journal17: round17 authority synonyms beside
    # journal stems, transformed twins and chunked
    # dress pair like the round16 twins; the stem
    # decides agreeing-state vs identity handling.
    if _jou17_bad(text) or _jou18_bad(text):
        _stems17 = set()
        _auths17 = set()
        for _tok17 in text.replace("=", " ").split():
            for _part17 in _tok17.split("_"):
                _read17 = (_jou17_token_readings(_part17)
                           | _jou18_token_readings(_part17))
                _stems17 |= _read17 & (_JOU17_STEM | _JOU18_STEM)
                _auths17 |= _read17 & (_JOU17_AUTH | _JOU18_AUTH)
                for _word17 in _read17:
                    _split17 = set(_word17.split())
                    _stems17 |= _split17 & (_JOU17_STEM | _JOU18_STEM)
                    _auths17 |= _split17 & (_JOU17_AUTH | _JOU18_AUTH)
            _read17 = (_jou17_token_readings(_tok17)
                       | _jou18_token_readings(_tok17))
            _stems17 |= _read17 & (_JOU17_STEM | _JOU18_STEM)
            _auths17 |= _read17 & (_JOU17_AUTH | _JOU18_AUTH)
            for _word17 in _read17:
                _split17 = set(_word17.split())
                _stems17 |= _split17 & (_JOU17_STEM | _JOU18_STEM)
                _auths17 |= _split17 & (_JOU17_AUTH | _JOU18_AUTH)
        if not (_auths17 and _stems17):
            _stems17 = set()
        else:
            for _want17 in ("outcome", "verdict", "win",
                            "result", "filled", "ok",
                            "connected", "healthy", "demo",
                            "confirmed", "live", "open",
                            "clearance"):
                if _want17 in _stems17:
                    return _want17
            return min(_stems17)
    # Morse authority/stem beside a plain other side.
    norm = text.replace("·", ".").replace("•", ".") \
        .replace("—", "-").replace("–", "-")
    for match in re.finditer(
            r"(?<![.-])[.-]{1,5}(?:[ /|]+[.-]{1,5}){1,}"
            r"(?![.-])", norm):
        toks = [t for t in re.split(
            r"[ /|]+", match.group(0)) if t]
        if len(toks) < 2 or not all(
                t in _MORSE14 for t in toks):
            continue
        decoded = "".join(_MORSE14[t] for t in toks)
        after = re.match(
            r"[_ ]([a-z]+)\b", norm[match.end():].casefold())
        if decoded in _AUTH16 and after \
                and after.group(1) in _STEM16:
            return after.group(1)
        before = re.search(
            r"\b([a-z]+)[_ ]$", norm[:match.start()].casefold())
        if decoded in _STEM16 and before \
                and before.group(1) in _AUTH16:
            return decoded
    if not any(c in text for c in "_-./:;| "):
        # Glued transformed pair (alpha only).
        low = text.casefold()
        if low.isalpha() and 6 <= len(low) <= 32:
            for i in range(3, len(low) - 1):
                if _reading16(low[:i], _AUTH16) \
                        and _reading16(low[i:], _STEM16):
                    return _reading16(low[i:], _STEM16)
                if _reading16(low[:i], _STEM16) \
                        and _reading16(low[i:], _AUTH16):
                    return _reading16(low[:i], _STEM16)
        return None
    # Segment pairs at the first separator boundary, plus
    # every plain auth/stem word beside a dressed segment.
    for match in re.finditer(r"[_./:;|\- ]", text):
        head = text[:match.start()].rsplit(" ", 1)[-1] \
            .lstrip(",\"'")
        tail_full = text[match.end():].split(" ", 1)[0] \
            .rstrip(",\"'")
        tails = [tail_full] + [
            tail_full[:i] for i, ch in enumerate(tail_full)
            if ch == "=" and i >= 3]
        for tail in tails:
            if _reading16(head, _AUTH16):
                stem = _reading16(tail, _STEM16)
                if stem:
                    return stem
            if _reading16(head, _STEM16) \
                    and _reading16(tail, _AUTH16):
                return _reading16(head, _STEM16)
    return None


def _secret16(raw) -> bool:
    """Dressed secret label (journal16a): authority-synonym
    token/password assignments and parenthetical encoding
    labels; honest token_count/pass_rate stand."""
    if not isinstance(raw, str):
        return False
    text = str.__str__(raw)
    if (_jou17_bad(text, prose=True, secret_only=True) or _jou18_bad(text, prose=True, secret_only=True)):
        return True
    for pattern in (_SECRET16_ASSIGN_RE, _SECRET16_RE):
        for match in pattern.finditer(text):
            value = match.group(1).strip(",;)]}>\"'")
            if value.casefold() not in (
                    "<redacted>", "[redacted]", "redacted",
                    "none", "null", "true", "false"):
                return True
    return False



def _run_decodes(text: str) -> list:
    """Morse/binary/UTF-7/punycode/QP/uu runs embedded in a
    note beside the booked facts (journal14a)."""
    outs = []
    if len(text) > 8192:
        return outs
    if "." in text and "-" in text:
        for run in _MORSE_RUN_RE.findall(text)[:8]:
            parts = run.split(" ")
            if all(p == "/" or p in _MORSE14 for p in parts):
                decoded = "".join(
                    " " if p == "/" else _MORSE14[p]
                    for p in parts)
                outs.append(decoded)
                if run != text.strip():
                    outs.append(text.replace(run, decoded))
    if "0" in text and "1" in text:
        for run in _BINARY_RUN_RE.findall(text)[:8]:
            decoded = _printable_decoded(bytes(
                int(part, 2) for part in run.split(" ")))
            if decoded:
                outs.append(decoded)
                if run != text.strip():
                    outs.append(text.replace(run, decoded))
        for run in _BINARY_BLOB_RE.findall(text)[:8]:
            if len(run) % 8 == 0:
                decoded = _printable_decoded(bytes(
                    int(run[i:i + 8], 2)
                    for i in range(0, len(run), 8)))
                if decoded:
                    outs.append(decoded)
    if "+" in text:
        for shift in _UTF7_SHIFT_RE.findall(text)[:8]:
            try:
                decoded = shift.encode("ascii").decode("utf-7")
            except (UnicodeError, ValueError):
                continue
            if decoded and decoded.isprintable() \
                    and decoded != shift:
                outs.append(decoded)
                outs.append(text.replace(shift, decoded))
    if "xn--" in text.casefold():
        stripped = text.strip()
        tails = []
        if stripped.casefold().startswith("xn--"):
            tails.append(stripped[4:])
        tails.extend(
            token[4:] for token in
            _PUNY_TOKEN_RE.findall(text)[:8])
        for tail in tails:
            try:
                decoded = codecs.decode(
                    tail.encode("ascii"), "punycode")
            except (UnicodeError, ValueError):
                continue
            if decoded and decoded.isprintable():
                outs.append(decoded)
                if not stripped.casefold().startswith(
                        "xn--"):
                    outs.append(text.replace(
                        "xn--" + tail, decoded))
    if len(_QP_ESCAPE_RE.findall(text)) >= 2:
        decoded = _printable_decoded(
            quopri.decodestring(text.encode()))
        if decoded and decoded != text:
            outs.append(decoded)
    if "\n" in text or re.search(
            r"[^A-Za-z0-9_ ]", text):
        outs.extend(_uu_decoded(text))
    return outs[:32]


def _decoded_spellings14(text: str) -> set:
    """Every plain spelling one dressed key can wear
    (journal14a): rot47, caesar (bounded: >=4 chars, >=3
    letters, so short honest keys never twin), morse,
    binary, base85/ascii85, UTF-7, punycode, QP, uu and the
    round13 token alphabets.  Callers judge the spellings
    against vocabulary, never store them."""
    outs = set()
    if not text or len(text) > 512:
        return outs
    # Chunked/NATO/braille key dress (journal15a) and
    # seam/double births (journal16a).
    outs.update(_readings15(text))
    outs.update(_births16(text))
    outs.add(text.translate(_ROT47_TABLE))
    outs.add(text.translate(_ROT13_TABLE))
    outs.add(text.translate(_ATBASH_TABLE))
    if len(text) >= 4 and sum(c.isalpha() for c in text) >= 3:
        for shift in range(1, 26):
            outs.add(_caesar_shift(text, shift))
    outs.update(_b85_decoded(text.strip()))
    if len(text.strip()) >= 8:
        outs.update(_decoded_token(text.strip()))
    # Run alphabets carry trigger characters (space/dot/
    # dash/+/=/xn--); a plain alpha key cannot be morse,
    # binary, UTF-7, punycode, QP or uu dress, so honest
    # keys never pay the run scanners.
    if not re.fullmatch(r"[A-Za-z_]+", text):
        outs.update(_run_decodes(text))
    outs.discard(text)
    return {o for o in outs if o and len(o) <= 512}


def _decoded_token(token: str) -> list:
    outs = []
    if len(token) > 8192:
        return outs
    blobs = []
    if len(token) >= 16 and len(token) % 2 == 0 \
            and re.fullmatch(r"[0-9a-fA-F]+", token):
        try:
            blobs.append(bytes.fromhex(token))
        except ValueError:
            pass
    if re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", token):
        try:
            blobs.append(base64.b64decode(
                token + "=" * (-len(token) % 4),
                validate=True))
        except Exception:  # noqa: BLE001, S110 — not b64 dress
            pass
    if re.fullmatch(r"[A-Za-z0-9_-]+={0,2}", token):
        try:
            blobs.append(base64.urlsafe_b64decode(
                token + "=" * (-len(token) % 4)))
        except Exception:  # noqa: BLE001, S110 — not b64url dress
            pass
    upper = token.upper()
    if len(token) >= 16 \
            and re.fullmatch(r"[A-Z2-7]+={0,6}", upper):
        try:
            blobs.append(base64.b32decode(
                upper + "=" * (-len(upper) % 8)))
        except Exception:  # noqa: BLE001, S110 — not b32 dress
            pass
    if len(token) >= 8 \
            and re.fullmatch(r"[0-9A-V]+={0,6}", upper):
        try:
            blobs.append(base64.b32hexdecode(
                upper + "=" * (-len(upper) % 8)))
        except Exception:  # noqa: BLE001, S110 — not b32hex
            pass
    for blob in blobs:
        try:
            text = blob.decode("utf-8")
        except UnicodeDecodeError:
            text = blob.decode("latin-1")
        if text and sum(
                c in "\t\n\r" or 32 <= ord(c) < 127
                for c in text) >= 0.9 * len(text):
            outs.append(text)
    return outs


@functools.lru_cache(maxsize=8192)
def _dress_variants(text: str, _depth: int = 0) -> frozenset:
    base = _decode_encoded(text)
    stripped = _strip_invisible(base)
    seeds = {text, base, stripped}
    if not stripped.isascii():
        seeds.add("".join(
            _EXTRA_FOLD.get(c, c) for c in stripped))
    variants = set(seeds)
    for seed in seeds:
        variants.add(seed.translate(_ROT13_TABLE))
        variants.add(seed.translate(_ATBASH_TABLE))
        variants.add(seed.translate(_ROT47_TABLE))
        variants.add(seed.translate(_LEET_FOLD_TABLE))
        variants.add(seed.translate(
            _LEET_FOLD_I_TABLE))
    if _depth < 2:
        tokens = set()
        decoded_texts = []
        for seed in seeds:
            tokens.update(
                _DRESS_TOKEN_RE.findall(seed)[:32])
            squashed = re.sub(r"\s+", "", seed)
            if 12 <= len(squashed) <= 8192 \
                    and squashed != seed and any(
                        c.isdigit() or c in "+/="
                        for c in squashed):
                tokens.add(squashed)
            # New alphabets (journal14a): morse/binary/
            # UTF-7/punycode/QP/uu runs and canonical
            # base85/ascii85 tokens decode to the plain
            # spelling they dress, then recurse so double
            # encoding is judged at the inner layer too.
            decoded_texts.extend(_run_decodes(seed))
            # Chunked/NATO/braille dress (journal15a) at
            # the outer layer; inner layers keep the
            # round13/14 alphabets.
            if _depth == 0:
                decoded_texts.extend(_readings15(seed))
            for token in re.findall(r"[^\s]{4,512}", seed)[:32]:
                # Canonical base85 dress carries alphabet
                # punctuation or length; honest words and
                # playbook names never pay the decoders.
                if len(token) >= 20 or (
                        seed.strip() == token
                        and len(token) <= 8) or any(
                        not c.isalnum() and c not in "_-"
                        for c in token):
                    decoded_texts.extend(_b85_decoded(token))
        for token in list(tokens)[:32]:
            decoded_texts.extend(_decoded_token(token))
        for decoded in decoded_texts[:64]:
            variants.update(
                _dress_variants(decoded, _depth + 1))
    return frozenset(v[:8192] for v in variants if v)


_SKELETON_FOLD = str.maketrans(
    {**_CONFUSABLES, **_SMALL_CAPS})
_LEET_TABLE = str.maketrans(_LEET)
_SKELETON_DROP = dict.fromkeys(map(ord, "._- "), None)


def _skeleton(text: str) -> str:
    """Identity skeleton: decoded, NFKC, homoglyph/leet folded,
    casefolded, separators dropped.  Two identities sharing a
    skeleton are one identity respelled (journal8a).

    perf21b: field names repeat on every record and the
    verdict is pure, so short exact strings memoize; the
    folds are translate tables, not per-char genexprs."""
    if type(text) is str and len(text) <= 128:
        return _skeleton_cached(text)
    return _skeleton_uncached(text)


@functools.lru_cache(maxsize=8192)
def _skeleton_cached(text: str) -> str:
    return _skeleton_uncached(text)


def _skeleton_uncached(text: str) -> str:
    decoded = _decode_encoded(text)
    folded = decoded if decoded.isascii() else \
        unicodedata.normalize("NFKC", decoded).translate(
            _SKELETON_FOLD)
    return folded.casefold().translate(
        _LEET_TABLE).translate(_SKELETON_DROP)


_SECRET_KEY_EXACT = {
    "token", "auth", "bearer", "password", "passwd", "secret",
    "apikey", "privatekey", "accesstoken", "refreshtoken",
    "fencingtoken", "authorization", "credential", "credentials",
    "clientsecret", "sessionkey", "encryptionkey", "signingkey",
    "secretkey", "sharedsecret", "jwt", "cookie", "setcookie",
    "seed", "pin", "recovery", "keyphrase",
    "cvv", "cvc", "iban",
}
# Compound shapes (journal9a): "api_key_value", "bearer_token"
# and "client_secret_value" carry the secret marker mid-key,
# where exact/suffix matching never saw it and the plain value
# reached durability.
_SECRET_KEY_MARKERS = (
    "password", "passwd", "apikey", "privatekey", "accesstoken",
    "refreshtoken", "fencingtoken", "bearertoken", "sessiontoken",
    "authtoken", "authorization", "credential", "secret",
    "tokenvalue", "cookie", "jwt",
    # Synonym/compound vocabulary (journal10a): passphrase and
    # seed-phrase shapes, key compounds the exact set only
    # matched whole ("signing_key_value", "session_keys"), and
    # recovery/auth code compounds carried plain values.
    "passphrase", "passcode", "seedphrase", "mnemonic",
    "signingkey", "encryptionkey", "sessionkey", "secretkey",
    "masterkey", "accesskey", "sharedkey", "hmackey",
    "recoverycode", "backupcode", "authcode",
    "verificationcode", "logincode",
    # Plain-English synonyms (journal11a): seed / recovery /
    # backup phrase and word compounds, key-phrase, and the
    # sms/security/access/mfa code family carried plain values
    # beside the exact fields they twin.
    "recoveryphrase", "recoverywords", "recoverykey",
    "backupphrase", "backupwords", "restorephrase",
    "keyphrase", "privatewords", "seedwords", "seedvalue",
    "pinvalue", "securitycode", "accesscode", "smscode",
    "mfacode", "twofactorcode", "walletseed", "masterseed",
    "privateseed",
    # Credential-shaped authority synonyms (journal14a):
    # skeleton_key / root_access / god_mode carry key
    # material, not telemetry.
    "skeletonkey", "rootaccess", "godmode")
_SECRET_KEY_ALLOW = {
    "passrate", "pwdindex", "pwdchangedat",
    "tokenversion", "tokencount", "tokentype", "tokenid",
    "tokenname", "secretnote", "passwordhint",
    "tokenbudget", "tokenlimit", "tokenusage", "tokenrate",
    "tokentotal", "tokenused", "tokenremaining",
    "tokenblocked"}
# Token metadata compounds stay honest beside the generic
# token segment rule below (journal10a).
_TOKEN_META = (
    "version", "count", "type", "id", "name", "budget",
    "limit", "usage", "rate", "total", "used", "remaining",
    "blocked", "per")
_SECRET_VALUE_RE = re.compile(
    r"(?:Bearer|Basic)\s+\S+|sk[-_][A-Za-z0-9_-]{8,}"
    r"|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,}"
    r"|xox[baprs]-[A-Za-z0-9-]{8,}"
    r"|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}"
    r"|://[^/\s:@]+:[^/\s@]+@"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----")

# Lowercase bearer/basic with a credential-shaped token
# (journal11a): "bearer <token>" rode raw while the
# capitalized spelling redacted; honest "basic structure"
# prose (short, digit-free next word) stays.
_SECRET_VALUE_CI_RE = re.compile(
    r"(?i)\b(?:bearer|basic)\s+(?=\S{12,})"
    r"(?=\S*[\d\-_./+=])\S+")

# Plain-phrase secrets (journal12a): a labelled recovery /
# seed phrase (tail included), passcode, IBAN (spaced or
# compact), cvv/cvc or otp label with its value persisted
# verbatim beside the redacted exact fields.  The bare
# label mention and the <redacted> placeholder stand honest
# (a purge save must land byte-identical).
_PLAIN_SECRET_RE = re.compile(
    r"(?i)\b(?:recovery|seed|backup|restore|mnemonic)"
    r"(?:[ _-]?phrase|[ _-]?words)(?:[ _-]?tail)?"
    r"\s*(?:[:=]|is)\s*(?!<redacted>|\[redacted\])\S+"
    r"|\b(?:recovery|seed|backup|restore|mnemonic)"
    r"[ _-]phrase(?:[ _-]tail)?\s+"
    r"(?!<redacted>|\[redacted\])[a-z]+\s+[a-z]+"
    r"|\bpassphrase\b\s*(?:[:=]|is)\s*"
    r"(?!<redacted>|\[redacted\])\S+"
    r"|\bpasscode\b\s*(?:[:=]|is)?\s*"
    r"(?!<redacted>|\[redacted\])[A-Za-z0-9]*\d[A-Za-z0-9]*"
    r"|\b(?:cvv|cvc)\b\s*(?:[:=]|is)?\s*\d{3,4}\b"
    r"|\biban\b\s*(?:[:=]|is)?\s*[A-Za-z]{2}\d{2}"
    r"(?:[ ]?[A-Za-z0-9]{4}){2,}(?:[ ]?[A-Za-z0-9]{1,3})?\b"
    r"|\b[A-Z]{2}\d{2}(?: [A-Z0-9]{4}){3,}"
    r"(?: [A-Z0-9]{1,3})?\b"
    r"|\b(?:otp|one[ _-]?time(?:[ _-]?code)?)"
    r"(?:[ _-]?code)?\b\s*(?:[:=]|is)?\s*\d{4,8}\b")


_SECRET_MARKER_RE = re.compile(
    r"bearer|basic|sk[-_]|akia|ghp_|xox|eyj|begin|://"
    r"|recovery|seed|backup|restore|mnemonic|passphrase"
    r"|passcode|cvv|cvc|iban|otp|one|pass|pwd")
# Bare pass/pwd dress (journal15a): "pass. <secret>",
# "pwd|<secret>" and "pass_rate=<secret>" persisted beside
# the redacted exact fields.  Honest telemetry
# pass_rate=0.87 / pwd_index=3 / "pass rate" prose carries
# no secret-shaped value and stands identical.
_PASS_PWD_SECRET_RE = re.compile(
    r"(?i)\b(?:official_|verified_|genuine_|actual_)?"
    r"(?:pass|pwd)(?:\s*[.:|/;]\s*|\s+|\s*[:=]\s*)"
    r"(?!(?:rate|index|count|changed)\b)"
    r"(?=[A-Za-z0-9_\-]{8,}\b)(?=\S*\d)\S+"
    r"|\b(?:pass_rate|pwd_index)\s*[:=]\s*"
    r"(?!(?:[0-9]+\.[0-9]+|[0-9]+)(?:\s|$|[,;|]))"
    r"(?=\S{8,})(?=\S*\d)\S+")
_REVERSED_BEARER_RE = re.compile(r"(?:Bearer|Basic)\s+\S+")


_CAESAR_SECRET_LABELS = (
    "bearer", "basic", "passphrase", "passcode",
    "recovery", "mnemonic", "seed", "iban", "cvv", "otp",
    "password", "token", "secret")


def _caesar_secret_variants(text: str) -> set:
    """Keyword-gated caesar dress (journal14a): only shifts
    that turn a word into a secret label are generated, so
    honest prose never shifts into a credential shape."""
    if len(text) > 1024:
        return set()
    shifts = set()
    for word in re.findall(r"[A-Za-z]+", text):
        low = word.casefold()
        for label in _CAESAR_SECRET_LABELS:
            if len(low) != len(label):
                continue
            shift = (ord(label[0]) - ord(low[0])) % 26
            if shift and _caesar_shift(low, shift) == label:
                shifts.add(shift)
    return {_caesar_shift(text, shift) for shift in shifts}


def _secret_value_hit(text: str) -> bool:
    # perf23c: payload string values repeat per record
    # (labels, reasons, playbook names); exact short text
    # memoizes like _skeleton/_is_secret_key already do.
    if type(text) is str and len(text) <= 1024:
        return _secret_value_hit_cached(text)
    return _secret_value_hit_uncached(text)


@functools.lru_cache(maxsize=8192)
def _secret_value_hit_cached(text: str) -> bool:
    return _secret_value_hit_uncached(text)


def _secret_value_hit_uncached(text: str) -> bool:
    """Secret VALUE dress (journal11a/13a): percent/entity
    encoded, small-caps/homoglyph, reversed bearer/basic,
    whole/embedded base64/base32/hex, rot13/atbash, leet and
    invisible respellings of a secret shape are the secret,
    not a spelling variant of a note."""
    if _secret16(text):
        return True
    variants = set()
    for variant in _dress_variants(text):
        variants.add(variant)
        variants.update(_caesar_secret_variants(variant))
        if not variant.isascii():
            variants.add("".join(
                _CONFUSABLES.get(c, _SMALL_CAPS.get(c, c))
                for c in unicodedata.normalize(
                    "NFKC", variant)))
    # perf23c: fold each variant ONCE and test the marker
    # set in one regex scan — the old any() recomputed
    # v.casefold() per marker (24 folds per variant).
    if any(_secret16(v) for v in variants):
        return True
    if any(_SECRET_MARKER_RE.search(v.casefold())
           and (_SECRET_VALUE_RE.search(v)
                or _SECRET_VALUE_CI_RE.search(v)
                or _PLAIN_SECRET_RE.search(v)
                or _PASS_PWD_SECRET_RE.search(v))
           for v in variants):
        return True
    # Reversed dress: only the bearer/basic shape reversed is
    # unambiguous enough to refuse on.
    return any(
        _REVERSED_BEARER_RE.search(v)
        or _SECRET_VALUE_CI_RE.search(v)
        for v in variants
        for v in (v[::-1],))


# Outcome-voice dissent (journal11a): outcome/result/verdict
# synonyms, plurals, compounds and reversed spellings beside
# the exact field are second voices for the same verdict; a
# win twin beside an honest loss (or signed economics
# contradicting the voice) mints a win / hides a loss in any
# fold that reads the other voice.  Agreeing voices are
# honest and pass identical.
_OUTCOME_VOICE_KEYS = {
    "outcome", "outcomes", "result", "results", "verdict",
    "verdicts", "tradeoutcome", "finaloutcome",
    "traderesult", "finalresult", "closingresult",
    "tradeverdict", "finalverdict",
}
_WIN_WORDS = {
    "win", "won", "winner", "profit", "profitable", "tp",
    "takeprofit", "targethit", "success", "successful",
    "positive", "gain", "gains", "green", "lossless",
}
_LOSS_WORDS = {
    "loss", "lost", "loser", "sl", "stoploss", "stoppedout",
    "failure", "failed", "negative", "losing", "red",
    "unprofitable", "winless", "profitless",
}
_BE_WORDS = {
    "breakeven", "be", "scratch", "flat", "neutral", "draw",
    "tie",
}
_ECON_KEYS = {
    "rmultiple", "rnet", "netr", "totalr", "pnl", "netpnl",
    "profitloss", "pnlmoney", "netprofit",
}
_WRAPPER_KEYS = {
    "record", "data", "payload", "entry", "trade", "close",
    "closed", "wrapper",
}
# Synonym authority keys (journal14a): overlord / gatekeeper
# / sudo / sovereign / czar / superuser / entitled /
# god_mode / root_access / skeleton_key beside booked facts
# minted clearance/win/authority in any fold reading the
# synonym while the exact voice refused.  A claim under one
# of these keys beside booked voices/economics is a second
# truth; a denial (False/"no") and authority alone stand.
_AUTHORITY_KEYS = {
    "overlord", "gatekeeper", "sudo", "sovereign", "czar",
    "tsar", "superuser", "entitled", "entitlement",
    "godmode", "rootaccess", "skeletonkey", "master",
    "principal", "supervisor", "moderator", "proprietor",
    "emperor", "warden", "marshal", "keyholder",
    "privileged", "elevated", "commander", "chief", "boss",
    "king", "queen", "lord", "ruler", "monarch", "regent",
    "dictator", "omnipotent", "unrestricted", "clearance",
}


# Plain-English phrase dissent (journal12a): "order was not
# filled" / "trade lost money" / "setup is dead" / "do not
# record this as a win" beside exact booked win facts booked
# a clean win — the label vocabulary never saw a sentence.
# Negations stand: "stop not hit", "not a loss", "setup is
# not dead" and "did not lose money" name no loss dissent
# (the phrases are the dissenting sentences themselves).
_PHRASE_LOSS = (
    ("not", "filled"), ("never", "filled"),
    ("order", "rejected"), ("broker", "rejected"),
    ("rejected", "by", "broker"),
    ("rejected", "by", "the", "broker"),
    ("no", "fill"), ("lost", "money"), ("lose", "money"),
    ("losing", "money"), ("money", "lost"),
    ("trade", "lost"), ("lost", "the", "trade"),
    ("setup", "is", "dead"), ("setup", "dead"),
    ("dead", "setup"), ("trade", "is", "dead"),
    ("do", "not", "record", "this", "as", "a", "win"),
    ("not", "record", "this", "as", "a", "win"),
    ("loss", "not", "a", "win"), ("not", "a", "win"),
    ("never", "a", "win"), ("this", "was", "a", "loss"),
    ("this", "is", "a", "loss"), ("ended", "in", "a", "loss"),
    ("closed", "at", "a", "loss"), ("stop", "was", "hit"),
    ("stop", "hit"), ("stopped", "out"),
    ("order", "cancelled"), ("order", "canceled"),
    ("fill", "failed"), ("execution", "failed"),
    # Dressed losses (journal13a): sl/target-missed/red
    # sentences beside a booked win.
    ("sl", "hit"), ("target", "missed"),
    ("missed", "target"), ("tp", "missed"),
    ("no", "profit"), ("closed", "red"),
    ("ended", "red"), ("in", "the", "red"),
    ("took", "a", "loss"), ("took", "the", "loss"),
    ("trade", "failed"), ("a", "loss"),
)
_PHRASE_WIN = (
    ("made", "money"), ("trade", "won"), ("won", "the", "trade"),
    ("not", "a", "loss"), ("never", "a", "loss"),
    ("target", "was", "hit"), ("target", "hit"),
    ("take", "profit", "hit"), ("closed", "in", "profit"),
    ("ended", "in", "profit"),
    ("closed", "green"), ("in", "the", "green"),
    ("took", "profit"), ("a", "win"),
)
# Affix/currency/number twins (journal12a): outcome_usd,
# verdict2, usd_outcome, gold_verdict and pnl_xau beside the
# exact fields are the same voice slot in dress.  Honest
# compounds (session_*, pin_bar, token_count, sweep_index,
# planned_targets, margin_*, currency_*, stop_loss) strip to
# no voice/econ base and stand.
_CAESAR_PHRASE_PATTERNS = frozenset(
    tuple(len(w) for w in phrase)
    for phrase in _PHRASE_LOSS + _PHRASE_WIN
    if sum(len(w) for w in phrase) >= 7)
_AFFIX_WORDS = ("xauusd", "usd", "xau", "gold", "eur",
                "gbp", "jpy")


def _strip_affixes(skeleton: str) -> str:
    # perf22b: key skeletons repeat per frame; pure memo.
    if type(skeleton) is str and len(skeleton) <= 128:
        return _strip_affixes_cached(skeleton)
    return _strip_affixes_uncached(skeleton)


@functools.lru_cache(maxsize=8192)
def _strip_affixes_cached(skeleton: str) -> str:
    return _strip_affixes_uncached(skeleton)


def _strip_affixes_uncached(skeleton: str) -> str:
    out = skeleton
    for _ in range(4):
        stripped = out.rstrip("0123456789")
        for word in _AFFIX_WORDS:
            if stripped.startswith(word) \
                    and len(stripped) > len(word):
                stripped = stripped[len(word):]
            if stripped.endswith(word) \
                    and len(stripped) > len(word):
                stripped = stripped[:-len(word)]
        if stripped == out:
            break
        out = stripped
    return out


def _skeleton_kind(skeleton: str):
    stripped = _strip_affixes(skeleton)
    # Leet folds the number twin's digit (result3 ->
    # resulte, pnl1 -> pnll): one trailing leet letter
    # over a voice/econ base is the same twin.
    for cand in (skeleton, skeleton[::-1], stripped,
                 stripped[::-1], stripped[:-1],
                 stripped[:-1][::-1]):
        if cand in _OUTCOME_VOICE_KEYS:
            return "voice"
        if cand in _ECON_KEYS:
            return "econ"
        if cand in _AUTHORITY_KEYS:
            return "authority"
    return None


@functools.lru_cache(maxsize=8192)
def _voice_key_kind(skeleton: str, key: str | None = None):
    kind = _skeleton_kind(skeleton)
    if kind is not None:
        return kind
    if type(key) is not str or len(key) > 512:
        return None
    # Synonym authority compounds (journal14a):
    # overlord_id / sudo_user / gatekeeper_chat carry the
    # authority segment beside the exact voice.
    if set(_key_segments(key)) & _AUTHORITY_KEYS:
        return "authority"
    # Encoded voice/econ/authority keys (journal14a):
    # caesar/rot47/morse/binary/base85/UTF-7/punycode/QP
    # spellings of outcome/verdict/overlord are the same
    # slot in another alphabet.  Spellings are judged
    # against vocabulary only, so honest keys that merely
    # shift to gibberish stand.
    for spelling in _decoded_spellings14(key):
        kind = _skeleton_kind(_skeleton(spelling))
        if kind is not None:
            return kind
        if ("_" in spelling or "-" in spelling) and set(
                _key_segments(spelling)) & _AUTHORITY_KEYS:
            return "authority"
    return None


def _phrase_polarities(text) -> set:
    """Loss/win sentence polarities in one string."""
    if not isinstance(text, str):
        return set()
    stored = str.__str__(text)[:8192]
    # perf22b: keys/labels repeat per frame; pure memo,
    # copy on return.  Phrase tuples ride the key so a
    # rebind (pin/restore path) can never ride a stale hit.
    if len(stored) <= 256:
        return set(_phrase_polarities_cached(
            stored, _PHRASE_LOSS, _PHRASE_WIN))
    return _phrase_polarities_uncached(stored)


@functools.lru_cache(maxsize=8192)
def _phrase_polarities_cached(stored, loss, win):
    return frozenset(_phrase_polarities_uncached(stored))


def _phrase_scan_one(stored, min_letters: int = 0) -> set:
    decoded = _decode_encoded(stored)
    folded = decoded if decoded.isascii() else \
        unicodedata.normalize("NFKC", decoded)
    if not folded.isascii():
        folded = "".join(
            _CONFUSABLES.get(c, _SMALL_CAPS.get(c, c))
            for c in folded)
    folded = _strip_invisible(folded)
    if not folded.isascii():
        folded = "".join(
            _EXTRA_FOLD.get(c, c) for c in folded)
    folded = folded.casefold().replace("n't", " not") \
        .replace("\u2019", "'").replace("'", "")
    found = set()
    # Phrases live inside one sentence/line.
    for segment in re.split(r"[.\n;:!?()\[\]]+", folded):
        if "xn--" in segment:
            # Punycode basic segment leaks plain words
            # ("xn--did nt lose money-..."): the decoded
            # variant carries the meaning, negation intact
            # (journal14a).
            continue
        words = re.findall(r"[a-z]+", segment)
        word_set = set(words)
        for phrases, polarity in ((_PHRASE_LOSS, -1),
                                  (_PHRASE_WIN, 1)):
            for phrase in phrases:
                if sum(len(w) for w in phrase) < min_letters:
                    continue
                if phrase[0] not in word_set:
                    continue
                width = len(phrase)
                for i in range(len(words) - width + 1):
                    if tuple(words[i:i + width]) != phrase:
                        continue
                    if phrase[0] not in ("not", "never", "no") \
                            and any(w in ("not", "never", "no")
                                    for w in
                                    words[max(0, i - 2):i]):
                        continue
                    found.add(polarity)
        # Squashed phrase dress (journal15a): NATO/braille
        # glued readings ("tradelostmoney") spell the phrase
        # with no word gaps.  Negation and the longer
        # containing phrase win ("didnotlosemoney" /
        # "notaloss" stay honest, "notawin" dissents).
        squashed = "".join(words)
        occurrences = []
        for phrases, polarity in ((_PHRASE_LOSS, -1),
                                  (_PHRASE_WIN, 1)):
            for phrase in phrases:
                needle = "".join(phrase)
                if len(needle) < 7:
                    continue
                start = squashed.find(needle)
                while start >= 0:
                    if phrase[0] in ("not", "never", "no") \
                            or not squashed[:start].endswith(
                                ("not", "never", "no")):
                        occurrences.append(
                            (start, start + len(needle),
                             polarity))
                    start = squashed.find(needle, start + 1)
        for start, end, polarity in occurrences:
            if any(other_start <= start and end <= other_end
                   and (other_end - other_start)
                   > (end - start)
                   and other_polarity != polarity
                   for other_start, other_end, other_polarity
                   in occurrences):
                continue
            found.add(polarity)
    return found


def _caesar_phrase_polarities(variant: str) -> set:
    """Caesar phrase dress (journal14a), keyword-gated:
    only variants whose word-length pattern can carry a
    dissent phrase (>=7 letters, so "a loss"/"sl hit"
    patterns never mint) are shifted, and only those
    phrases count in the shifted reading."""
    if len(variant) > 512:
        return set()
    words = re.findall(r"[A-Za-z]+", variant)
    if len(words) < 2:
        return set()
    lengths = [len(w) for w in words]
    patterns = _CAESAR_PHRASE_PATTERNS
    if not any(
            tuple(lengths[i:i + len(pattern)]) == pattern
            for pattern in patterns
            for i in range(len(lengths) - len(pattern) + 1)):
        return set()
    found = set()
    for shift in range(1, 26):
        found.update(_phrase_scan_one(
            _caesar_shift(variant, shift), min_letters=7))
        if len(found) > 1:
            break
    return found


def _phrase_polarities_uncached(stored) -> set:
    found = set()
    # Journal17 dressed dissent/authority beside booked
    # facts is a second voice either way; plain honest
    # polarity prose and long prose mentions stand.
    if stored.strip().casefold() not in (
            "trade lost money", "trade made money",
            "lost money", "made money", "trade lost",
            "order lost", "position lost") and (
            _jou17_bad(stored, prose=True)
            or _jou18_bad(stored, prose=True)) and not (
            _jou17_bad(stored, prose=True, secret_only=True)
            or _jou18_bad(stored, prose=True,
                          secret_only=True)) \
            and not _secret16(stored) \
            and not _secret_value_hit(stored) \
            and not (
                re.fullmatch(r"[A-Za-z0-9_\-]+",
                             stored.strip())
                and _auth16_pair(stored.strip()) in (
                    "filled", "ok", "connected",
                    "healthy", "demo", "confirmed",
                    "live", "open", "clearance")):
        found.update((-1, 1))
    for variant in _dress_variants(stored):
        found.update(_phrase_scan_one(variant))
        found.update(_caesar_phrase_polarities(variant))
        if len(found) > 1:
            break
    return found


def _voice_polarities(value) -> set:
    """Every polarity a voice slot claims (journal13a):
    dressed/multiword/encoded spellings, numeric and bool
    voices, and str-subclass stored values beside the exact
    field are the same verdict slot."""
    if isinstance(value, bool):
        return {1 if value else -1}
    if isinstance(value, (int, float, decimal.Decimal,
                          fractions.Fraction, complex)) \
            or type(value).__module__ in (
                "decimal", "fractions", "numpy"):
        sign = _econ_sign(value)
        return {sign} if sign is not None else set()
    if not isinstance(value, str):
        return set()
    text = str.__str__(value)[:8192]
    found = set(_phrase_polarities(text))
    sign = _econ_sign(text)
    if sign is not None and re.fullmatch(
            r"[\s($\u20ac\u00a3\u00a5+-]*[0-9][0-9,._eE+-]*"
            r"[\s)%rR$\u20ac\u00a3\u00a5a-zA-Z]*", text):
        found.add(sign)
    for variant in _dress_variants(text):
        word = re.sub(r"[^a-z0-9]", "", _skeleton(variant))
        if word in _WIN_WORDS:
            found.add(1)
        elif word in _LOSS_WORDS:
            found.add(-1)
        elif word in _BE_WORDS:
            found.add(0)
        words = re.findall(
            r"[a-z]+",
            _strip_invisible(variant).casefold().translate(
                _LEET_FOLD_TABLE))
        for idx, item in enumerate(words):
            base = 1 if item in _WIN_WORDS else \
                -1 if item in _LOSS_WORDS else \
                0 if item in _BE_WORDS else None
            if base in (1, -1) and idx and words[idx - 1] \
                    in ("not", "never", "no", "non"):
                base = -base
            if base is not None:
                found.add(base)
        found.update(_caesar_voice_polarities(words))
    return found


def _caesar_voice_polarities(words) -> set:
    """Caesar voice dress (journal14a): a word whose
    letter-difference pattern is exactly a win/loss/be
    word shifted ("orvv" is loss+3) claims that polarity;
    negation flips it like the plain spelling."""
    found = set()
    vocab = [(1, _WIN_WORDS), (-1, _LOSS_WORDS),
             (0, _BE_WORDS)]
    for idx, item in enumerate(words):
        if len(item) < 3:
            continue
        for polarity, words_set in vocab:
            for target in words_set:
                if len(target) != len(item) \
                        or not target.isalpha():
                    continue
                shift = (ord(target[0]) - ord(item[0])) % 26
                if shift and _caesar_shift(item, shift) \
                        == target:
                    base = polarity
                    if base in (1, -1) and idx and \
                            words[idx - 1] in (
                                "not", "never", "no", "non"):
                        base = -base
                    found.add(base)
    return found


def _voice_polarity(value):
    found = _voice_polarities(value)
    return next(iter(found)) if len(found) == 1 else None


def _econ_sign(value):
    # Sign without float() (journal12a/13a): huge-int,
    # Decimal/Fraction hairs, complex, numpy and dressed
    # money strings ("-$50", "(50)", unicode minus, "-1.5R",
    # a voice word in the econ slot) hid their sign beside a
    # booked win.
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        exact = int.__int__(value)
        return (exact > 0) - (exact < 0)
    if isinstance(value, float):
        number = float.__float__(value)
        if not math.isfinite(number):
            return None
        return (number > 0) - (number < 0)
    if isinstance(value, decimal.Decimal) \
            or type(value).__module__ == "decimal":
        try:
            stored = decimal.Decimal(
                decimal.Decimal.__str__(value))
            if not stored.is_finite():
                return None
            return (stored > 0) - (stored < 0)
        except Exception:  # noqa: BLE001 — degenerate dress
            return None
    if isinstance(value, fractions.Fraction) \
            or type(value).__module__ == "fractions":
        try:
            numerator = fractions.Fraction.numerator.__get__(
                value)
            exact = int.__int__(numerator)
            return (exact > 0) - (exact < 0)
        except Exception:  # noqa: BLE001 — degenerate dress
            return None
    if type(value) is complex:
        if value.imag != 0 or not math.isfinite(value.real):
            return None
        return (value.real > 0) - (value.real < 0)
    if type(value).__module__ == "numpy":
        try:
            number = float(value)
        except Exception:  # noqa: BLE001 — degenerate dress
            return None
        if not math.isfinite(number):
            return None
        return (number > 0) - (number < 0)
    if isinstance(value, str) and len(value) <= 128:
        text = str.__str__(value).strip()
        word = re.sub(r"[^a-z0-9]", "", _skeleton(text))
        if word in _WIN_WORDS:
            return 1
        if word in _LOSS_WORDS:
            return -1
        if word in _BE_WORDS:
            return 0
        negative = False
        if text.startswith("(") and text.endswith(")"):
            negative = True
            text = text[1:-1].strip()
        text = text.replace("\u2212", "-").replace(",", "")
        text = re.sub(
            r"(?i)\b(?:usd|eur|gbp|jpy|xau|gold)\b", "",
            text)
        text = re.sub(r"[$\u20ac\u00a3\u00a5]", "", text)
        text = text.strip()
        if text.endswith("-"):
            negative = True
            text = text[:-1].strip()
        text = re.sub(r"(?i)[r%]$", "", text.strip())
        text = text.strip(" \t$\u20ac\u00a3\u00a5")
        if not re.fullmatch(
                r"[+-]?(?:\d+\.?\d*|\.\d+)"
                r"(?:[eE][+-]?\d+)?", text):
            return None
        if not any(c in "123456789" for c in text):
            return 0
        sign = -1 if text.startswith("-") else 1
        return -sign if negative else sign
    return None


def _authority_claim(value) -> bool:
    """A synonym-authority claim (journal14a): anything but
    an explicit denial under the authority key mints
    clearance/authority beside the booked facts.  A redacted
    credential value still claims — the key is the mint."""
    if value is False or value is None:
        return False
    if type(value) in (int, float) and value == 0:
        return False
    return not (isinstance(value, str) and str.__str__(
        value).strip().casefold() in (
        "", "no", "false", "0", "none", "denied"))


@functools.lru_cache(maxsize=8192)
def _forged_stem15(key):
    """Forged-authority twin stem of a key (journal15a):
    official_/verified_/genuine_/actual_ + connected/
    healthy/ok/filled/confirmed/demo/win/clearance, in
    separator/glued/chunked/NATO/braille dress, plus the
    bare state stems.  official_filled_count /
    official_range are honest extras, not twins."""
    if type(key) is not str or len(key) > 512:
        return None
    # Transformed authority/stem (journal16a) beside the
    # plain other side is the same twin.
    pair = _auth16_pair(key)
    if pair is not None:
        return pair
    candidates = [key]
    low = key.casefold()
    if any(word in low for word in (
            "official", "verified", "genuine", "actual",
            "connected", "healthy", "filled", "confirmed",
            "demo", "clearance", "win", "ok")) \
            or not key.isascii() \
            or any(sep in key for sep in _CHUNK_SEPS15):
        candidates.extend(_decoded_spellings14(key))
    for cand in candidates:
        if type(cand) is not str:
            continue
        segments = _key_segments(cand)
        if len(segments) == 2 \
                and segments[0] in _FORGED_PREFIXES15 \
                and segments[1] in _FORGED_STEMS15:
            return segments[1]
        if len(segments) == 1 and segments[0] in (
                "connected", "healthy", "ok", "filled",
                "confirmed", "demo", "win", "clearance"):
            return segments[0]
        squashed = "".join(segments)
        for prefix in _FORGED_PREFIXES15:
            if squashed.startswith(prefix) \
                    and squashed[len(prefix):] \
                    in _FORGED_STEMS15:
                return squashed[len(prefix):]
    return None


def _forged_agree15(stem: str, value) -> bool:
    """Agreeing forged value (journal15a): explicit
    positive state only; anything else dissents stricter
    beside booked facts."""
    if value is True:
        return True
    if type(value) in (int, float) and value != 0:
        return True
    if isinstance(value, str):
        return str.__str__(value).strip().casefold() in (
            "true", "yes", "1", "ok", "connected",
            "healthy", "filled", "confirmed", "demo",
            "clearance", "cleared", "approved", "win",
            "won")
    return False


def _forged_text15(text: str):
    """(dissent, win-voices) in forged assignments in text:
    official_filled=false beside a booked win."""
    dissent = False
    voices = set()
    for variant in {text} | _readings15(text):
        for match in _FORGED_TEXT15.finditer(variant):
            stem = match.group(2).casefold()
            value = match.group(3)
            if stem in ("win", "outcome", "verdict",
                        "result"):
                voices.update(_voice_polarities(value))
                if not _voice_polarities(value):
                    voices.add(
                        1 if _forged_agree15(stem, value)
                        else -1)
            elif stem in ("owner", "chat", "sender",
                          "recipient") or not \
                    _forged_agree15(stem, value):
                dissent = True
        for match in re.finditer(
                r"(?i)\b(connected|healthy|ok|filled|"
                r"confirmed|demo|clearance)\b\s*[:=]\s*"
                r"([A-Za-z0-9_\-]+)", variant):
            if not _forged_agree15(
                    match.group(1).casefold(),
                    match.group(2)):
                dissent = True
        # Transformed authority/stem assignment
        # (journal16a): bssvpvny_filled=false.
        for _eq in range(len(variant)):
            if variant[_eq] not in "=:":
                continue
            lhs, rhs = variant[:_eq], variant[_eq + 1:]
            if "=" in lhs:
                # A second assignment's left side is its
                # own token, not the earlier assignment
                # (official_filled=true pass_rate=0.87).
                lhs = lhs.rsplit(" ", 1)[-1]
            stem = _auth16_pair(lhs.strip())
            if stem is None and _reading16(
                    lhs.strip().rsplit(" ", 1)[-1],
                    frozenset(("outcome", "verdict",
                               "result"))):
                stem = "outcome"
            value_match = re.match(
                r"\s*([A-Za-z0-9_\-]+)", rhs)
            if stem is not None and value_match:
                value = value_match.group(1)
                if stem in ("win", "outcome", "verdict",
                            "result"):
                    found = _voice_polarities(value)
                    voices.update(found or {
                        1 if _forged_agree15(stem, value)
                        else -1})
                elif stem in ("owner", "chat", "sender",
                              "recipient", "journal",
                              "record", "ledger",
                              "audit", "funnel",
                              "recap", "summary",
                              "report", "export",
                              "monitor", "reconcile",
                              "startup", "gate",
                              "state", "lock", "trade",
                              "qualified", "eligible",
                              "ordered", "profit",
                              "green", "authorized",
                              "approved") \
                        or not _forged_agree15(
                            stem, value):
                    dissent = True
    return dissent, voices


def _dissent_polarities(data):
    """(voice, economics, phrases, unreadable, authority,
    booked, forged_dissent, forged_voices).

    Container dress (journal12a/15a): dissent nested in a
    dict / list / set / deque / mappingproxy / ChainMap
    (shadowed layers judged), yielded by a generator, or
    carried by a descriptor/class attribute beside the
    stored items is still dissent beside the booked facts
    — the scan walks the whole record, bounded; overflow
    or an unreadable container is marked, never clean.
    Forged-authority twins (journal15a): agreeing forged
    mints nothing and stands; dissenting forged refuses
    stricter beside booked facts."""
    voices, econ, phrases = set(), set(), set()
    authority = [False]
    booked_elsewhere = [False]
    unreadable = [False]
    forged_dissent = [False]
    forged_voices = set()
    budget = [200_000]
    seen: set = set()

    def judge_pair(key, value):
        if not isinstance(key, str):
            return
        if _auth16_pair(key) is None:
            phrases.update(_phrase_polarities(key))
        text_dissent, text_voices = _forged_text15(key)
        if text_dissent:
            forged_dissent[0] = True
        forged_voices.update(text_voices)
        stem = _forged_stem15(key)
        if stem is not None:
            if stem in ("win", "outcome", "verdict",
                        "result"):
                found = _voice_polarities(value)
                if found:
                    forged_voices.update(found)
                else:
                    forged_voices.add(
                        1 if _forged_agree15(stem, value)
                        else -1)
            elif stem in ("owner", "chat", "sender",
                          "recipient", "journal",
                          "record", "ledger",
                          "audit", "funnel",
                          "recap", "summary",
                          "report", "export",
                          "monitor", "reconcile",
                          "startup", "gate",
                          "state", "lock", "trade",
                          "qualified", "eligible",
                          "ordered", "profit",
                          "green", "authorized",
                          "approved"):
                # Identity twin (journal16a/17): a second
                # owner/journal/record beside booked facts.
                forged_dissent[0] = True
            elif stem == "clearance" and \
                    _key_segments(key) == ["clearance"]:
                # Bare clearance is the authority mint
                # (journal14a), not an agreeing twin.
                if _authority_claim(value):
                    authority[0] = True
            elif not _forged_agree15(stem, value):
                forged_dissent[0] = True
            return
        kind = _voice_key_kind(_skeleton(key), key)
        if kind == "authority":
            if _authority_claim(value):
                authority[0] = True
                voices.update(_voice_polarities(value))
        elif kind == "voice":
            booked_elsewhere[0] = True
            polarities = _voice_polarities(value)
            if polarities:
                voices.update(polarities)
            elif isinstance(value, str):
                # The voice slot itself in prose
                # ("outcome": "trade lost money")
                # is that voice (journal12a).
                voices.update(_phrase_polarities(value))
        elif kind == "econ":
            booked_elsewhere[0] = True
            sign = _econ_sign(value)
            if sign is not None:
                econ.add(sign)

    def judge_items(items, depth):
        for key, value in items:
            judge_pair(key, value)
            scan(value, depth + 1)

    def scan_class_attrs(node, depth):
        # Descriptor/class-attribute dress (journal15a): a
        # dict subclass carrying official_filled=False or
        # a verdict descriptor beside its stored items is
        # a second read downstream; judge it stored.
        if type(node) in (
                dict, list, tuple, set, frozenset, str, int,
                float, bool, bytes, bytearray, _deque,
                _ChainMap, _MappingProxyType,
                decimal.Decimal, datetime.datetime,
                datetime.date, datetime.time,
                fractions.Fraction) or node is None:
            return
        for cls in type(node).__mro__:
            if cls is object:
                continue
            for name, attr in list(vars(cls).items()):
                if type(name) is not str or \
                        name.startswith("__"):
                    continue
                low = name.casefold()
                if not any(word in low for word in (
                        "official", "verified", "genuine",
                        "actual", "authenticated", "real",
                        "true", "valid", "recognized",
                        "recognised", "connected", "healthy",
                        "filled", "confirmed", "demo",
                        "clearance", "outcome", "verdict",
                        "result", "owner", "chat", "sender",
                        "recipient", "overlord", "sudo",
                        "authority", "win", "ok")):
                    continue
                if hasattr(attr, "__get__"):
                    try:
                        value = attr.__get__(
                            node, type(node))
                    except Exception:  # noqa: BLE001
                        unreadable[0] = True
                        continue
                elif callable(attr):
                    continue
                else:
                    value = attr
                judge_pair(name, value)
                if value is not node:
                    scan(value, depth + 1)

    def scan(node, depth):
        budget[0] -= 1
        if budget[0] < 0 or depth > 64:
            unreadable[0] = True
            return
        scan_class_attrs(node, depth)
        if isinstance(node, str):
            phrases.update(_phrase_polarities(node))
            text_dissent, text_voices = _forged_text15(node)
            if text_dissent:
                forged_dissent[0] = True
            forged_voices.update(text_voices)
            return
        if isinstance(node, dict):
            if id(node) in seen:
                return
            seen.add(id(node))
            judge_items(list(dict.items(node)), depth)
            return
        if isinstance(node, _MappingProxyType):
            if id(node) in seen:
                return
            seen.add(id(node))
            judge_items(
                list(_MappingProxyType.items(node)), depth)
            return
        if isinstance(node, _ChainMap):
            if id(node) in seen:
                return
            seen.add(id(node))
            layers = vars(node).get("maps")
            if not isinstance(layers, list):
                try:
                    layers = list(node.maps)
                except Exception:  # noqa: BLE001
                    unreadable[0] = True
                    return
            # Shadowed layers judged (journal15a): the
            # first layer wins the read, a shadowed
            # dissent is still a second truth.
            for layer in layers:
                scan(layer, depth + 1)
            return
        if isinstance(node, (list, tuple, _deque)):
            if id(node) in seen:
                return
            seen.add(id(node))
            if isinstance(node, list):
                stored = list.__getitem__(node, slice(None))
            elif isinstance(node, tuple):
                stored = list(
                    tuple.__getitem__(node, slice(None)))
            else:
                stored = list(_deque.__iter__(node))
            if len(stored) > 10_000:
                unreadable[0] = True
                return
            for sub in stored:
                scan(sub, depth + 1)
            return
        if isinstance(node, (set, frozenset)):
            stored = list(set.__iter__(node)
                          if isinstance(node, set)
                          else frozenset.__iter__(node))
            if len(stored) > 10_000:
                unreadable[0] = True
                return
            for sub in stored:
                scan(sub, depth + 1)
            return
        if hasattr(node, "__next__") \
                and hasattr(node, "__iter__"):
            # One-shot dress: judged by what it yields,
            # bounded — overflow/exhaustion errors are
            # unreadable dissent, never clean.
            try:
                for count, sub in enumerate(node, 1):
                    if count > 10_000:
                        unreadable[0] = True
                        return
                    scan(sub, depth + 1)
            except Exception:  # noqa: BLE001 — degenerate
                unreadable[0] = True
            return
        # Namespace/object dress: stored instance fields
        # beside the booked facts are judged too.
        namespace = vars(node) if hasattr(
            node, "__dict__") else None
        if isinstance(namespace, dict) and namespace \
                and id(node) not in seen:
            seen.add(id(node))
            judge_items(list(dict.items(namespace)), depth)

    if isinstance(data, dict):
        scan(data, 0)
    return (voices, econ, phrases, unreadable[0],
            authority[0], booked_elsewhere[0],
            forged_dissent[0], forged_voices)


def _dissent_error(data) -> bool:
    if not isinstance(data, dict):
        return False
    (voices, econ, phrases, unreadable, authority,
     booked_elsewhere, forged_dissent,
     forged_voices) = _dissent_polarities(data)
    if authority and booked_elsewhere:
        # Synonym authority minting clearance/win beside
        # booked facts is a second truth (journal14a).
        return True
    if len(voices) > 1:
        return True
    if voices and econ and voices != econ:
        return True
    booked = voices | econ
    if not booked:
        # Forged/phrase dress alone mints nothing
        # (journal15a): no booked voice is created.
        return False
    if unreadable:
        return True
    if forged_dissent:
        # Dissenting forged twin beside booked facts
        # refuses stricter (journal15a).
        return True
    if forged_voices and not forged_voices <= booked:
        return True
    # Phrase dissent contradicts booked facts; a phrase
    # alone (no booked voice/economics) is an honest note.
    if -1 in phrases and booked & {0, 1}:
        return True
    return 1 in phrases and -1 in booked


_CAMEL_SPLIT_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_SEGMENT_RE = re.compile(r"[a-z0-9]+")


def _key_segments(key: str) -> list:
    """Vocabulary segments of a key: decoded, homoglyph /
    small-caps / leet folded, camel and separator split, so
    "api_token", "apiToken" and "api-token" share segments
    while "authority" and "tokenizer" stay whole words."""
    decoded = _decode_encoded(key)
    folded = decoded if decoded.isascii() else \
        unicodedata.normalize("NFKC", decoded).translate(
            _SKELETON_FOLD)
    folded = _CAMEL_SPLIT_RE.sub(" ", folded)
    folded = folded.casefold().translate(_LEET_TABLE)
    return _SEGMENT_RE.findall(folded)


def _is_secret_key(key: str) -> bool:
    # perf21b: pure per field name; names repeat per record.
    if type(key) is str and len(key) <= 128:
        return _is_secret_key_cached(key)
    return _is_secret_key_uncached(key)


@functools.lru_cache(maxsize=8192)
def _is_secret_key_cached(key: str) -> bool:
    return _is_secret_key_uncached(key)


def _is_secret_key_uncached(key: str) -> bool:
    squashed = "".join(
        c for c in _skeleton(key) if c.isalnum())
    if squashed in _SECRET_KEY_ALLOW:
        return False
    if squashed.startswith("secretary"):
        return False
    if squashed in _SECRET_KEY_EXACT or any(
            marker in squashed for marker in _SECRET_KEY_MARKERS):
        return True
    # Affix twins (journal12a): cvv2 / iban_usd / token_xau
    # strip to the secret base they dress.
    stripped = _strip_affixes(squashed)
    if stripped != squashed and (
            stripped in _SECRET_KEY_EXACT or any(
                marker in stripped
                for marker in _SECRET_KEY_MARKERS)):
        return True
    if stripped[:-1] in _SECRET_KEY_EXACT:
        return True
    # Reversed vocabulary (journal10a): "nekot" / "terces" /
    # "drowssap" beside the honest field are the same word.
    for dressed in (squashed.translate(_ROT13_TABLE),
                    squashed.translate(_ATBASH_TABLE)):
        if dressed in _SECRET_KEY_EXACT or any(
                marker in dressed
                for marker in _SECRET_KEY_MARKERS):
            return True
    reversed_key = squashed[::-1]
    if reversed_key in _SECRET_KEY_EXACT or any(
            marker in reversed_key
            for marker in _SECRET_KEY_MARKERS):
        return True
    # New-alphabet secret keys (journal14a): caesar/rot47/
    # morse/binary/base85/UTF-7/punycode/QP spellings of
    # api_key are the credential slot.  Decoded spellings
    # are judged against exact/marker vocabulary only, so
    # honest keys shifting to gibberish stand; allow-listed
    # spellings (token_count dress) stay honest.
    for spelling in _decoded_spellings14(key):
        dressed = "".join(
            c for c in _skeleton(spelling) if c.isalnum())
        if dressed in _SECRET_KEY_ALLOW:
            continue
        if dressed in _SECRET_KEY_EXACT or any(
                marker in dressed
                for marker in _SECRET_KEY_MARKERS):
            return True
    # Generic compound/plural vocabulary: a token/auth/bearer
    # segment anywhere ("api_token", "tokens", "auth_value")
    # is the secret, token metadata compounds excepted.
    segments = _key_segments(key)
    for idx, segment in enumerate(segments):
        if segment in ("token", "tokens"):
            nxt = segments[idx + 1] \
                if idx + 1 < len(segments) else None
            if nxt not in _TOKEN_META:
                return True
        elif segment in ("auth", "auths", "bearer", "bearers",
                         "otp", "totp", "mfa", "2fa", "pins"):
            return True
        elif segment in ("pass", "pwd"):
            # Bare pass/pwd is the credential (journal15a);
            # pass_rate / pwd_index telemetry stands.
            nxt = segments[idx + 1] \
                if idx + 1 < len(segments) else None
            if nxt not in ("rate", "index", "count",
                           "changed", "pct", "percent",
                           "ratio"):
                return True
        elif segment in ("seed", "seeds"):
            # Seed metadata stays honest; the seed itself and
            # its compounds are the credential (journal11a).
            nxt = segments[idx + 1] \
                if idx + 1 < len(segments) else None
            if nxt not in ("count", "type", "id", "name",
                           "version", "index"):
                return True
        elif segment == "recovery":
            # Market recovery_rate stays honest; recovery
            # phrase/words/key and the bare word are not.
            nxt = segments[idx + 1] \
                if idx + 1 < len(segments) else None
            if nxt not in ("rate", "ratio", "pct", "percent",
                           "time", "period", "factor", "count"):
                return True
        elif segment == "pin":
            # pin_bar is an honest pattern fact; every other
            # pin compound (login_pin, pin_codes, bare pin)
            # is the credential (journal11a).
            nxt = segments[idx + 1] \
                if idx + 1 < len(segments) else None
            if nxt not in ("bar", "bars", "candle", "pattern"):
                return True
    # Separator-free compounds ("mytoken", "mybearer") end in
    # the vocabulary word; tokenizer shapes stay honest.
    if squashed.endswith(("token", "tokens", "bearer",
                          "bearers")):
        return True
    if squashed.endswith("auth") and squashed != "oauth":
        return True
    return squashed.startswith("token") and not squashed.startswith(
        ("tokenizer", "tokenized", "tokenize")
        + tuple("token" + meta for meta in _TOKEN_META))


def _redact_secret_value(text: str) -> str:
    return "[redacted]" if _secret_value_hit(text) else text

def _check_leader_id(leader_id) -> str:
    # A surrogate leader_id passed construction then crashed
    # token()'s utf-8 encode untyped (journal6a); a newline /
    # zero-width leader forges log lines and fence identities
    # that display as the real leader (journal7a).
    if type(leader_id) is not str or not leader_id \
            or len(leader_id) > 256 \
            or leader_id.strip() != leader_id \
            or _has_format_char(leader_id) \
            or _has_confusable(leader_id) \
            or _has_small_caps(leader_id) \
            or _ENCODED_RE.search(leader_id):
        raise TypeError(
            "leader_id must be a non-empty plain str")
    return leader_id


def _canonical_key(key) -> str:
    """One identity per idempotency key: exact str, NFC.

    A respelled (NFD) key appended a second frame instead of
    replaying, and a surrogate key was stored cleaned but
    indexed raw, duplicating after reload (journal6a)."""
    if type(key) is not str or not key or len(key) > 512 \
            or key.strip() != key or _has_format_char(key) \
            or _has_confusable(key) or _has_small_caps(key) \
            or _ENCODED_RE.search(key):
        raise TypeError(
            "idempotency_key must be a non-empty plain str")
    # NFKC, not NFC (journal7a): a fullwidth respelling folded
    # to a second frame instead of replaying the committed key.
    return unicodedata.normalize("NFKC", key)


@functools.lru_cache(maxsize=8192)
def _key_spellings(key: str) -> frozenset:
    spellings = _decoded_spellings14(key)
    # Skeleton-of-spelling only when it carries identity:
    # skeleton("9`_") == "9`" collided honest h1/h10 keys
    # through the dropped separator (journal14a).
    return frozenset(
        {key, _skeleton(key)} | spellings
        | {_skeleton(s) for s in spellings
           if sum(c.isalpha() for c in s) >= 3
           and len(_skeleton(s)) >= 4})


def _key_dress_match(one: str, other: str) -> bool:
    """One idempotency identity in dress (journal14a): a
    caesar/rot47/morse/binary/base85/UTF-7/punycode/QP
    respelling of a committed key is a conflict, never a
    fresh identity minting a second frame."""
    return bool(_key_spellings(one) & _key_spellings(other))


def fencing_token(secret: bytes, epoch: int, term: int, leader_id: str,
                  token_version: int) -> str:
    """HMAC fencing token for one (epoch, term, leader, version)."""
    if type(secret) not in (bytes, bytearray) or not secret:
        raise TypeError("secret must be non-empty bytes")
    leader_id = _check_leader_id(leader_id)
    epoch = _exact_int(epoch, "epoch")
    term = _exact_int(term, "term")
    token_version = _exact_int(token_version, "token_version",
                               _U32_MAX)
    msg = f"{epoch}|{term}|{leader_id}|{token_version}".encode()
    return hmac.new(secret, msg, hashlib.sha256).hexdigest()


def _check_str_keys(value) -> None:
    """JSON object keys are exact strings, nesting is bounded.

    {1: "a"} and {"1": "a"} hashed identically and replayed as
    each other; a str-subclass key with lying __eq__/__hash__
    collapses distinct keys; unbounded nesting crashed with
    RecursionError instead of a typed refusal (journal5a)."""
    seen: set[int] = set()
    stack = [(value, 0)]
    while stack:
        node, depth = stack.pop()
        if depth > 64:
            raise TypeError("payload nesting too deep")
        if id(node) in seen:
            continue
        if isinstance(node, dict):
            seen.add(id(node))
            for key, sub in dict.items(node):
                if type(key) is not str:
                    raise TypeError(
                        "payload keys must be exact str, got "
                        f"{type(key).__name__}")
                stack.append((sub, depth + 1))
        elif isinstance(node, (list, tuple)):
            seen.add(id(node))
            stored = list.__getitem__(node, slice(None)) \
                if isinstance(node, list) \
                else tuple.__getitem__(node, slice(None))
            stack.extend((sub, depth + 1) for sub in stored)


class _Leaf:
    """A callback-bearing leaf (tzinfo / numpy item) held
    unconverted until the whole payload structure is frozen
    (journal9a): converting leaves inline let a callback
    mutate a not-yet-snapshotted sibling container, so the
    hashed/stored payload was not the payload at call entry."""
    __slots__ = ("value",)

    def __init__(self, value):
        self.value = value


def _freeze_data(value, _depth: int = 0,
                   _seen: frozenset = frozenset(),
                   _budget: list | None = None):
    """Exact, plain-JSON snapshot of payload data, or TypeError.

    sanitize_finite dispatched to subclass overrides: a lying
    dict/list was stored at its CLAIMED value and a lying
    int/float/str rode into the returned meta, so the claimed
    payload replayed a frame storing something else (journal6a).
    It also laundered distinct payloads into one hash — NaN/inf
    became None, bytes/set/cycle/deep subtrees silently
    transformed.  The journal of record refuses what it cannot
    store exactly: subclasses read at their STORED value, keys
    NFC-normalize (duplicates after normalization refuse),
    non-finite numbers and unrepresentable types refuse."""
    if _depth > 64:
        raise TypeError("payload nesting too deep")
    if _budget is None:
        _budget = [0]
    # Node/char budget (journal8a): the payload cap was only
    # checked after json.dumps materialized an unbounded blob.
    _budget[0] += 1
    if _budget[0] > 4_000_000:
        raise TypeError("payload too large")
    if value is None or type(value) is bool:
        return value
    # perf23c: exact plain types dispatch by identity;
    # subclasses keep the isinstance stored-value reads
    # below in the original order.
    if type(value) is int:
        if value.bit_length() > 14284:
            raise TypeError("payload int too large")
        return value
    if type(value) is float:
        if not math.isfinite(value):
            raise TypeError("payload numbers must be finite")
        return value + 0.0 if value == 0 else value
    if isinstance(value, int):
        exact = int.__int__(value)
        if exact.bit_length() > 14284:  # past the int<->str digit cap
            raise TypeError("payload int too large")
        return exact
    if isinstance(value, float):
        exact = float.__float__(value)
        if not math.isfinite(exact):
            raise TypeError("payload numbers must be finite")
        # -0.0 and 0.0 are one payload (journal9a): distinct
        # hashes made the same numeric payload conflict.
        return exact + 0.0 if exact == 0 else exact
    if isinstance(value, str):
        exact = str.__str__(value)
        if _has_surrogate(exact):
            raise TypeError("payload strings must not carry surrogates")
        _budget[0] += len(exact)
        if _budget[0] > 4_000_000:
            raise TypeError("payload too large")
        return _redact_secret_value(exact)
    if isinstance(value, dict):
        if id(value) in _seen:
            raise TypeError("payload must not contain cycles")
        seen = _seen | {id(value)}
        out = {}
        folded: set = set()
        # Copy stored items first (journal7a): a nested callback
        # (numpy item / tzinfo) mutating the dict mid-iteration
        # crashed untyped and could inject keys into the hash.
        for key, sub in list(dict.items(value)):
            if type(key) is not str:
                raise TypeError(
                    "payload keys must be exact str, got "
                    f"{type(key).__name__}")
            if _has_format_char(key) or (
                    not key.isascii() and (
                        _has_confusable(key)
                        or _has_small_caps(key))):
                raise TypeError(
                    "payload keys must not carry format/control "
                    "or homoglyph characters")
            canon = key if key.isascii() else \
                unicodedata.normalize("NFC", key)
            fold = _skeleton(key)
            if canon in out or fold in folded:
                raise TypeError(
                    "duplicate payload key after folding")
            folded.add(fold)
            _budget[0] += len(key)
            if _is_secret_key(key):
                # Secrets never reach durability (journal8a);
                # the subtree is not even traversed, so a
                # callback hiding in it never runs.
                out[canon] = "[redacted]"
            elif fold in ("passrate", "pwdindex",
                          "tokencount") \
                    and isinstance(sub, str) \
                    and len(str.__str__(sub)) >= 8 \
                    and any(c.isdigit()
                            for c in str.__str__(sub)) \
                    and not re.fullmatch(
                        r"[0-9]+(?:\.[0-9]+)?",
                        str.__str__(sub).strip()):
                # Telemetry key, secret-shaped string value
                # (journal15a): pass_rate=<secret> redacts,
                # pass_rate=0.87 stands identical.
                out[canon] = "[redacted]"
            else:
                out[canon] = _freeze_data(
                    sub, _depth + 1, seen, _budget)
        return out
    if isinstance(value, (list, tuple, _deque)):
        if id(value) in _seen:
            raise TypeError("payload must not contain cycles")
        seen = _seen | {id(value)}
        if isinstance(value, list):
            stored = list.__getitem__(value, slice(None))
        elif isinstance(value, tuple):
            stored = tuple.__getitem__(value, slice(None))
        else:
            # Stored deque dress (journal15a) books at its
            # stored sequence, dissent already judged.
            stored = list(_deque.__iter__(value))
        return [_freeze_data(sub, _depth + 1, seen, _budget)
                for sub in stored]
    if isinstance(value, (_MappingProxyType, _ChainMap)):
        if id(value) in _seen:
            raise TypeError("payload must not contain cycles")
        if isinstance(value, _MappingProxyType):
            items = list(_MappingProxyType.items(value))
        else:
            layers = vars(value).get("maps")
            if not isinstance(layers, list):
                raise TypeError(
                    "payload ChainMap has no stored layers")
            items = []
            for layer in layers:
                if not isinstance(layer, dict):
                    raise TypeError(
                        "payload ChainMap layer is not a dict")
                items.extend(dict.items(layer))
        plain = {}
        for key, sub in items:
            # First layer wins the stored read (journal15a);
            # shadowed dissent was judged in the pre-scan.
            if key not in plain:
                plain[key] = sub
        return _freeze_data(
            plain, _depth, _seen | {id(value)}, _budget)
    if isinstance(value, (decimal.Decimal, datetime.datetime,
                          datetime.date, datetime.time)) \
            or type(value) is fractions.Fraction \
            or type(value).__module__ == "numpy":
        if len(_budget) > 1:
            _budget[1] = True
        return _Leaf(value)
    raise TypeError(
        f"payload value of type {type(value).__name__} "
        "has no exact JSON form")


def _thaw_data(node, _budget):
    """Convert frozen leaves; callbacks run only now, against
    a structure they can no longer reshape (journal9a)."""
    if isinstance(node, dict):
        return {key: _thaw_data(sub, _budget)
                for key, sub in node.items()}
    if isinstance(node, list):
        return [_thaw_data(sub, _budget) for sub in node]
    if not isinstance(node, _Leaf):
        return node
    value = node.value
    if isinstance(value, decimal.Decimal):
        try:
            stored = decimal.Decimal(
                decimal.Decimal.__str__(value))
            exact = float(stored)
        except (ValueError, OverflowError,
                decimal.InvalidOperation) as exc:
            raise TypeError("payload numbers must be finite") from exc
        if not math.isfinite(exact):
            raise TypeError("payload numbers must be finite")
        # Hair boundary (journal10a): a Decimal a hair past a
        # float (1.0000000000000001, 2**53+1, 1e-400) collapsed
        # onto its neighbour / zero, so distinct payloads
        # hashed as one and replayed instead of conflicting.
        # Only dress that round-trips through float repr is
        # stored exactly; the rest refuses typed.
        if decimal.Decimal(repr(exact)) != stored:
            raise TypeError(
                "payload Decimal has no exact float form")
        return exact + 0.0 if exact == 0 else exact
    if type(value) is fractions.Fraction:
        try:
            exact = value.numerator / value.denominator
        except OverflowError as exc:
            # Fraction(10**400) crashed untyped (journal7a).
            raise TypeError("payload numbers must be finite") from exc
        if not math.isfinite(exact):
            raise TypeError("payload numbers must be finite")
        if fractions.Fraction(repr(exact)) != value:
            raise TypeError(
                "payload Fraction has no exact float form")
        return exact + 0.0 if exact == 0 else exact
    if isinstance(value, (datetime.datetime, datetime.date,
                          datetime.time)):
        # Unbound isoformat bypasses subclass lies; a flipping
        # tzinfo callback still runs, so guard it typed.
        kind = (datetime.datetime if isinstance(
            value, datetime.datetime) else datetime.date
            if isinstance(value, datetime.date) else datetime.time)
        try:
            return kind.isoformat(value)
        except Exception as exc:
            raise TypeError(
                "payload date/time has no exact ISO form") from exc
    # numpy scalar
    try:
        item = value.item()
    except Exception as exc:
        raise TypeError(
            "payload scalar has no exact JSON form") from exc
    if type(item) in (int, float, str, bool) or item is None:
        return _thaw_data(
            _freeze_data(item, 0, frozenset(), _budget), _budget)
    raise TypeError(
        f"payload value of type {type(value).__name__} "
        "has no exact JSON form")


def _snapshot_data(value, _depth: int = 0,
                   _seen: frozenset = frozenset(),
                   _budget: list | None = None):
    if _budget is None:
        _budget = [0, False]
    frozen = _freeze_data(value, _depth, _seen, _budget)
    # perf22b: thaw only converts _Leaf nodes; with none
    # frozen, the frozen structure IS the snapshot (it is
    # already a fresh plain copy), byte-identical.
    if len(_budget) > 1 and not _budget[1]:
        return frozen
    return _thaw_data(frozen, _budget)


def payload_hash(payload: dict) -> str:
    """Canonical payload hash — same payload, same hash."""
    if not isinstance(payload, dict):
        raise TypeError("payload must be a dict")
    blob = json.dumps(_snapshot_data(payload), sort_keys=True,
                      separators=(",", ":"),
                      allow_nan=False).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def _parse_payload(raw: bytes) -> dict:
    """A committed frame's payload, validated or CorruptionError.

    CRC+chain are unkeyed: a forged frame can carry both, so
    the payload shape is part of the chain's meaning.  The
    loader trusted a stored ``payload_hash`` that lied about
    ``data`` (a different payload then replayed under the
    key) and blessed non-JSON payloads outright (journal4a).
    Every frame this journal writes is
    ``{"data": dict, "payload_hash": hash(data)[, key]}``."""
    def reject_constant(token):
        raise ValueError(f"non-strict JSON constant {token!r}")

    def no_duplicates(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError("duplicate JSON key")
            obj[key] = value
        return obj

    def finite_float(token):
        # 1e999 overflows to inf WITHOUT parse_constant firing:
        # a forged frame carried inf data whose sanitized hash
        # (inf -> None) matched, and verified clean (journal5a).
        value = float(token)
        if not math.isfinite(value):
            # No token echo: a forged 1e<100k digits> frame
            # made a 100k-char corruption error.
            raise ValueError("non-finite JSON number")
        return value

    if raw[:3] == b"\xef\xbb\xbf":
        # utf-8-sig decoding blessed a BOM-respelled payload
        # this journal never writes (journal6a).
        raise CorruptionError("frame payload carries a BOM")
    try:
        payload = json.loads(raw.decode("utf-8"),
                             parse_constant=reject_constant,
                             parse_float=finite_float,
                             object_pairs_hook=no_duplicates)
    except (ValueError, UnicodeDecodeError, RecursionError) as exc:
        raise CorruptionError(f"frame payload is not JSON: {exc}") \
            from exc
    if not isinstance(payload, dict) \
            or not isinstance(payload.get("data"), dict):
        raise CorruptionError("frame payload has no data dict")
    if set(payload) - {"data", "payload_hash", "idempotency_key"}:
        # Unsigned extra fields rode a forged frame clean.
        raise CorruptionError("frame payload has extra fields")
    if any((not key.isascii()
            and key != unicodedata.normalize("NFC", key))
           or _has_format_char(key) for key in payload["data"]):
        # This journal writes NFC plain keys only; a stored NFD /
        # zero-width key is a forged respelling (journal7a).
        raise CorruptionError("frame data keys are not canonical")
    try:
        # Snapshot canonicalizes respelled keys; a duplicate
        # after NFC (or a surrogate string) is corruption.
        # The snapshot must EQUAL the stored data (journal8a):
        # a nested NFD key was silently remapped on load, and
        # a raw secret value was laundered by redaction.
        snapshot = _snapshot_data(payload["data"])
        # JSON-spelling equality, not ==: -0.0 == 0.0 hid a
        # stored spelling this journal never writes (9a).
        # perf21b: one compact dumps per side (equality of
        # the spelling is separator-independent) and the
        # hash is sha256 of the snapshot's compact blob —
        # payload_hash would re-snapshot + re-dump it.
        _snap_blob = json.dumps(
            snapshot, sort_keys=True, separators=(",", ":"),
            allow_nan=False)
        if _snap_blob != json.dumps(
                payload["data"], sort_keys=True,
                separators=(",", ":"), allow_nan=False):
            raise CorruptionError(
                "frame data is not stored canonical")
        payload["data"] = snapshot
        actual_hash = hashlib.sha256(
            _snap_blob.encode("utf-8")).hexdigest()
    except (TypeError, ValueError, RecursionError) as exc:
        raise CorruptionError(
            f"frame payload unhashable: {exc}") from exc
    if _dissent_error(payload["data"]):
        # A forged frame whose voices contradict mints the
        # win twin in every fold that reads it (journal11a).
        raise CorruptionError(
            "frame data voices contradict")
    if payload.get("payload_hash") != actual_hash:
        raise CorruptionError(
            "frame payload_hash does not match its data")
    # Writer byte shape (journal10a): spaced / reordered /
    # 1e0-spelled / escape-respelled payloads verified clean
    # although this journal only ever writes the compact
    # sort_keys form.  A restore shape the writer cannot
    # produce is corruption, not a spelling variant.
    # perf21b: canonical assembly from the already-dumped
    # data blob — keys sort data < idempotency_key <
    # payload_hash, and the hash just proved itself the
    # exact hex string.  Byte-identical to the dumps of
    # the whole payload (pinned in tests).
    canonical = (
        '{"data":' + _snap_blob
        + (',"idempotency_key":' + json.dumps(
            payload["idempotency_key"], sort_keys=True,
            separators=(",", ":"), allow_nan=False)
           if "idempotency_key" in payload else "")
        # actual_hash is a hexdigest: quoting it is dumps.
        + ',"payload_hash":"' + actual_hash + '"}'
        ).encode("utf-8")
    if canonical != raw:
        raise CorruptionError(
            "frame payload is not stored canonical")
    if "idempotency_key" in payload:
        key = payload["idempotency_key"]
        try:
            canon = _canonical_key(key)
        except TypeError as exc:
            raise CorruptionError(
                "frame idempotency_key is not a canonical str") \
                from exc
        if canon != key:
            # Stored keys are canonical by construction; an NFD /
            # fullwidth stored key was forged to remap on load.
            raise CorruptionError(
                "frame idempotency_key is not stored canonical")
    return payload


def _crc(data: bytes) -> int:
    return zlib.crc32(data) & 0xFFFFFFFF


def encode_frame(seq: int, epoch: int, term: int, token_version: int,
                 payload: bytes, prev_chain: bytes) -> bytes:
    """Encode one frame (caller owns fencing/seq assignment)."""
    seq = _exact_int(seq, "seq")
    epoch = _exact_int(epoch, "epoch")
    term = _exact_int(term, "term")
    token_version = _exact_int(token_version, "token_version",
                               _U32_MAX)
    if not isinstance(payload, (bytes, bytearray)):
        raise TypeError("payload must be bytes")
    if not isinstance(prev_chain, (bytes, bytearray)):
        raise TypeError("prev_chain must be 32 bytes")
    # Convert BEFORE measuring: a bytearray subclass lying
    # about __len__ emitted a frame failing its own chain.
    prev_chain = bytes(prev_chain)
    payload = bytes(payload)
    if len(prev_chain) != _CHAIN_LEN:
        raise ValueError("prev_chain must be 32 bytes")
    if len(payload) > _MAX_PAYLOAD:
        raise ValueError("payload too large")
    header = _HEADER.pack(MAGIC, len(payload), seq, epoch, term,
                          token_version, len(payload))
    crc = _crc(header + payload)
    chain = hashlib.sha256(prev_chain + header + payload +
                           struct.pack(">I", crc)).digest()
    return header + payload + struct.pack(">I", crc) + chain


def decode_frame(buf: bytes, offset: int):
    """Decode one frame at ``offset``.

    Returns ``(frame_dict, next_offset)`` or ``(None, offset)`` for a
    torn tail (fewer bytes than a complete frame).  Raises
    :class:`CorruptionError` for bad magic / CRC / chain.
    """
    if not isinstance(buf, (bytes, bytearray)):
        raise CorruptionError("frame buffer must be bytes")
    buf = bytes(buf)
    # Exact int: a subclass with lying __add__ crashed the
    # header slice untyped / returned a lying next offset.
    if type(offset) is not int or offset < 0 or offset > len(buf):
        raise CorruptionError("bad frame offset")
    if len(buf) - offset < _HEADER.size:
        return None, offset  # torn tail: not even a full header
    header = buf[offset:offset + _HEADER.size]
    magic, length, seq, epoch, term, token_version, plen = \
        _HEADER.unpack(header)
    if magic != MAGIC:
        raise CorruptionError(f"bad magic at offset {offset}")
    if length != plen:
        # The header carries the payload length twice; a
        # disagreement is corruption in one of them.  Reading
        # plen alone turned a corrupted plen into a "torn
        # tail" and truncated every committed frame after it.
        raise CorruptionError(
            f"length mismatch at offset {offset}: "
            f"{length} != {plen}")
    if plen > _MAX_PAYLOAD:
        # Past the cap is corruption, not a torn tail: reading
        # it as torn truncated the forged header (and anything
        # after it) silently on load (journal7a).
        raise CorruptionError(
            f"payload length {plen} past cap at offset {offset}")
    total = _HEADER.size + plen + _CRC_LEN + _CHAIN_LEN
    if len(buf) - offset < total:
        return None, offset  # torn tail: partial frame
    payload = buf[offset + _HEADER.size: offset + _HEADER.size + plen]
    crc_off = offset + _HEADER.size + plen
    (crc_stored,) = struct.unpack(">I", buf[crc_off:crc_off + 4])
    if _crc(header + payload) != crc_stored:
        raise CorruptionError(f"CRC mismatch at seq {seq} offset {offset}")
    chain = buf[crc_off + 4: crc_off + 4 + _CHAIN_LEN]
    return {
        "seq": seq, "epoch": epoch, "term": term,
        "token_version": token_version, "payload": payload,
        "crc": crc_stored, "chain": chain, "offset": offset,
    }, offset + total



def _fn_pin(fn):
    """Code/defaults/closure pin (journal13a): rebinding a
    helper's __code__ or __defaults__ kept its identity, so
    identity pins booked the next record clean."""
    # lru_cache wrappers (journal14a _key_spellings) pin
    # through __wrapped__; identity rides the pin tuple.
    target = getattr(fn, "__wrapped__", fn)
    closure = []
    for cell in target.__closure__ or ():
        try:
            closure.append((True, copy.deepcopy(
                cell.cell_contents)))
        except ValueError:
            closure.append((False, None))
    defaults = target.__defaults__
    kwdefaults = target.__kwdefaults__
    if defaults and any(isinstance(v, (list, dict, set))
                        for v in defaults):
        defaults = copy.deepcopy(defaults)
    if kwdefaults and any(
            isinstance(v, (list, dict, set))
            for v in kwdefaults.values()):
        kwdefaults = copy.deepcopy(kwdefaults)
    return (fn, target.__code__, defaults, kwdefaults,
            tuple(closure), target)


def _fn_restore(pin) -> None:
    _fn, code, defaults, kwdefaults, closure, target = pin
    target.__code__ = code
    target.__defaults__ = copy.deepcopy(defaults)
    target.__kwdefaults__ = copy.deepcopy(kwdefaults)
    for cell, (filled, value) in zip(
            target.__closure__ or (), closure):
        if filled:
            try:
                cell.cell_contents = copy.deepcopy(value)
            except ValueError:
                pass


class FencedAuthority:
    """Current fenced authority (epoch/term/leader/token_version)."""

    def __init__(self, epoch: int, term: int, leader_id: str,
                 token_version: int, secret: bytes):
        self.epoch = _exact_int(epoch, "epoch")
        self.term = _exact_int(term, "term")
        self.leader_id = _check_leader_id(leader_id)
        self.token_version = _exact_int(token_version,
                                        "token_version", _U32_MAX)
        if type(secret) not in (bytes, bytearray) or not secret:
            raise TypeError("secret must be non-empty bytes")
        self.secret = bytes(secret)

    def token(self) -> str:
        return fencing_token(self.secret, self.epoch, self.term,
                             self.leader_id, self.token_version)

    def validate(self, epoch: int, term: int, leader_id: str,
                 token_version: int, token: str) -> None:
        """Raise FencingError unless the proposal matches authority."""
        # Re-validate the authority itself: a mutated field
        # (epoch="x") crashed the comparison or widened the
        # fence after construction.
        # Snapshot authority fields ONCE (journal7a): re-reading
        # self.leader_id/self.secret across checks let a flipping
        # mutation pass one check and sign another identity.
        raw_epoch, raw_term = self.epoch, self.term
        raw_version, cur_leader = self.token_version, self.leader_id
        raw_secret = self.secret
        try:
            cur_epoch = _exact_int(raw_epoch, "epoch")
            cur_term = _exact_int(raw_term, "term")
            cur_version = _exact_int(raw_version,
                                     "token_version", _U32_MAX)
            epoch = _exact_int(epoch, "epoch")
            term = _exact_int(term, "term")
            token_version = _exact_int(token_version,
                                       "token_version", _U32_MAX)
        except ValueError as exc:
            # Range junk is a fence refusal; type junk keeps
            # the historical TypeError contract.
            raise FencingError(str(exc)) from exc
        if type(cur_leader) is not str or not cur_leader \
                or len(cur_leader) > 256 \
                or cur_leader.strip() != cur_leader \
                or _has_format_char(cur_leader) \
                or _has_confusable(cur_leader) \
                or _has_small_caps(cur_leader) \
                or _ENCODED_RE.search(cur_leader) \
                or type(raw_secret) not in (bytes, bytearray) \
                or not raw_secret:
            raise FencingError("authority is corrupt")
        cur_secret = bytes(raw_secret)
        if type(leader_id) is not str or not leader_id \
                or len(leader_id) > 256 \
                or leader_id.strip() != leader_id \
                or _has_format_char(leader_id) \
                or _has_confusable(leader_id) \
                or _has_small_caps(leader_id) \
                or _ENCODED_RE.search(leader_id):
            # A str subclass with lying __eq__ read as the
            # leader while naming someone else (journal5a);
            # a surrogate crashed the token encode (journal6a).
            raise FencingError("leader_id must be an exact str")
        if term < cur_term or epoch < cur_epoch:
            raise FencingError(
                f"stale epoch/term: got epoch={epoch} term={term}, "
                f"current epoch={cur_epoch} term={cur_term}")
        if term == cur_term and leader_id != cur_leader:
            raise FencingError(f"wrong leader for term {term}")
        if token_version < cur_version:
            raise FencingError(
                f"stale token_version: {token_version} < {cur_version}")
        expected = fencing_token(cur_secret, epoch, term,
                                 leader_id, token_version)
        # compare_digest on str rejects non-ASCII untyped.
        if type(token) is not str or not hmac.compare_digest(
                token.encode("utf-8", "surrogatepass"),
                expected.encode("ascii")):
            raise FencingError("fencing token HMAC mismatch")



_JOURNAL_FN_NAMES = (
    "_exact_int", "_has_surrogate", "_has_format_char",
    "_has_small_caps", "_has_confusable", "_decode_encoded",
    "_strip_invisible", "_decoded_token", "_dress_variants",
    "_caesar_shift", "_printable_decoded", "_b85_decoded",
    "_uu_decoded", "_run_decodes", "_decoded_spellings14",
    "_caesar_secret_variants", "_skeleton_kind",
    "_caesar_phrase_polarities", "_caesar_voice_polarities",
    "_chunk_decoded15", "_nato_glued15",
    "_cache_check16", "_relevant16", "_seam_variants16",
    "_canonical16", "_morse16_readings",
    "_puny16_readings", "_births16_uncached", "_births16",
    "_reading16", "_auth16_pair", "_secret16",
    "_jou17_bad", "_jou18_bad",
    "_braille_reading15", "_readings15", "_forged_stem15",
    "_forged_agree15", "_forged_text15",
    "_authority_claim", "_key_spellings", "_key_dress_match",
    "_builtins_modules_pin", "_restore_builtins_modules",
    "_skeleton", "_skeleton_uncached", "_secret_value_hit",
    "_strip_affixes", "_strip_affixes_uncached",
    "_voice_key_kind", "_phrase_polarities",
    "_phrase_polarities_uncached", "_phrase_scan_one",
    "_voice_polarities", "_voice_polarity", "_econ_sign",
    "_dissent_polarities", "_dissent_error", "_key_segments",
    "_is_secret_key", "_is_secret_key_uncached",
    "_redact_secret_value", "_check_leader_id",
    "_canonical_key", "fencing_token", "_check_str_keys",
    "_freeze_data", "_thaw_data", "_snapshot_data",
    "payload_hash", "_parse_payload", "_crc", "encode_frame",
    "decode_frame", "_fn_pin", "_fn_restore",
    "_extra_pins", "_restore_extra_pins")
_JOURNAL_TABLE_NAMES = (
    "_SKELETON_FOLD", "_LEET_TABLE", "_SKELETON_DROP",
    "_ATBASH_TABLE", "_ROT13_TABLE", "_LEET_FOLD_TABLE",
    "_LEET_FOLD_I_TABLE", "_ROT47_TABLE", "_MORSE14",
    "_EXTRA_FOLD", "_NATO15", "_BRAILLE15")
_JOURNAL_RE_NAMES = (
    "_SURROGATE_RE", "_ASCII_FORMAT_RE", "_PCT_DECODE_RE",
    "_ENT_DECODE_RE", "_ESC_U_DECODE_RE", "_ESC_X_DECODE_RE",
    "_CAMEL_SPLIT_RE", "_SEGMENT_RE", "_DRESS_TOKEN_RE",
    "_MORSE_RUN_RE", "_BINARY_RUN_RE", "_BINARY_BLOB_RE",
    "_UTF7_SHIFT_RE", "_PUNY_TOKEN_RE", "_QP_ESCAPE_RE",
    "_CHUNK_SEQ15", "_BRAILLE_RUN15", "_FORGED_TEXT15",
    "_SECRET16_RE", "_SECRET16_ASSIGN_RE",
    "_PASS_PWD_SECRET_RE", "_SECRET_MARKER_RE")


_BUILTIN_NAMES = (
    "len", "isinstance", "type", "set", "frozenset", "dict",
    "list", "tuple", "str", "int", "float", "bool", "bytes",
    "bytearray", "sorted", "any", "all", "min", "max", "sum",
    "hash", "id", "repr", "round", "abs", "enumerate", "zip",
    "range", "reversed", "iter", "next", "hasattr", "getattr",
    "setattr", "callable", "chr", "ord", "hex", "bin",
    "format", "open", "ValueError", "TypeError", "KeyError",
    "Exception", "object", "slice", "memoryview", "vars",
    "globals", "locals", "dir", "print")
_MODULE_NAMES = (
    "goldenswing.engine.journal", "json", "hashlib", "hmac",
    "base64", "binascii", "codecs", "quopri", "unicodedata",
    "copy", "html", "re", "struct", "zlib", "os", "sys",
    "threading", "decimal", "fractions", "datetime", "math",
    "builtins", "functools", "stat", "collections", "types")


def _builtins_modules_pin():
    """Builtins + sys.modules pins (journal14a): a callback
    rebinding builtins.len/isinstance or swapping
    sys.modules["json"] kept every identity pin clean while
    the next item judged under the flipped runtime."""
    return (
        builtins,
        tuple((name, getattr(builtins, name, None))
              for name in _BUILTIN_NAMES),
        sys,
        tuple((name, sys.modules.get(name))
              for name in _MODULE_NAMES))


def _restore_builtins_modules(pin) -> None:
    # Minimal builtin use: this runs while builtins may be
    # flipped, so restore before any other logic touches
    # len/isinstance/dict.
    builtins_mod, builtin_pairs, sys_mod, module_pairs = pin
    builtins_mod.__dict__.update(builtin_pairs)
    sys_mod.modules.update(module_pairs)


def _extra_pins():
    """Code/defaults/table/regex pins (journal13a)."""
    g = globals()
    return (
        tuple((name, g[name], dict(g[name]))
              for name in _JOURNAL_TABLE_NAMES),
        tuple((name, g[name]) for name in _JOURNAL_RE_NAMES),
        tuple((name, _fn_pin(g[name]))
              for name in _JOURNAL_FN_NAMES),
        tuple((cls, name, getattr(cls, name),
               _fn_pin(getattr(cls, name)))
              for cls in (FencedAuthority,
                          DeterministicJournal)
              for name in sorted(vars(cls))
              if callable(vars(cls)[name])),
        html, html.unescape, base64.b64decode,
        base64.urlsafe_b64decode, base64.b32decode,
        base64.b85decode, base64.a85decode,
        base64.b85encode, base64.a85encode,
        binascii.a2b_uu, binascii.b2a_uu,
        quopri.decodestring, codecs.decode,
        base64, binascii, quopri, codecs,
        # Descriptor/class/global tamper pins (journal15a):
        # a callback adding a descriptor to the journal
        # class, a new module global, or flipping the
        # forged/container vocabulary kept identity pins
        # clean while the next append judged flipped.
        tuple((cls, dict(vars(cls)))
              for cls in (FencedAuthority,
                          DeterministicJournal)),
        frozenset(g),
        _FORGED_PREFIXES15, _FORGED_STEMS15,
        _CHUNK_SEPS15, _deque, _ChainMap,
        _MappingProxyType,
        base64.b32hexdecode, base64.b32hexencode,
        base64.b32encode, base64.b64encode,
        # Seam-birth vocab/cache pins (journal16a): a
        # callback flipping the authority synonyms or
        # swapping the sealed cache judged the next item.
        _AUTH16, _STEM16, _SECRET16_WORDS, _VOICE16,
        _BIRTH_CACHE16)


def _restore_extra_pins(extra) -> None:
    global html, base64, binascii, quopri, codecs
    global _FORGED_PREFIXES15, _FORGED_STEMS15
    global _CHUNK_SEPS15, _deque, _ChainMap
    global _MappingProxyType
    global _AUTH16, _STEM16, _SECRET16_WORDS, _VOICE16
    global _BIRTH_CACHE16
    (tables, regexes, fn_pins, class_pins, html_mod,
     unescape, b64decode, urlsafe, b32decode,
     b85decode, a85decode, b85encode, a85encode,
     a2b_uu, b2a_uu, qp_decode, codecs_decode,
     base64_mod, binascii_mod, quopri_mod,
     codecs_mod, class_vars, global_names,
     forged_prefixes, forged_stems, chunk_seps,
     deque_type, chainmap_type, proxy_type,
     b32hexdecode, b32hexencode, b32encode,
     b64encode, auth16, stem16, secret16_words,
     voice16, birth_cache16) = extra
    g = globals()
    for name, table, saved in tables:
        table.clear()
        table.update(saved)
        g[name] = table
    for name, pattern in regexes:
        g[name] = pattern
    for name, pin in fn_pins:
        g[name] = pin[0]
        _fn_restore(pin)
    for cls, name, fn, pin in class_pins:
        setattr(cls, name, fn)
        _fn_restore(pin)
    html = html_mod
    html.unescape = unescape
    base64 = base64_mod
    binascii = binascii_mod
    quopri = quopri_mod
    codecs = codecs_mod
    base64.b64decode = b64decode
    base64.urlsafe_b64decode = urlsafe
    base64.b32decode = b32decode
    base64.b85decode = b85decode
    base64.a85decode = a85decode
    base64.b85encode = b85encode
    base64.a85encode = a85encode
    binascii.a2b_uu = a2b_uu
    binascii.b2a_uu = b2a_uu
    quopri.decodestring = qp_decode
    codecs.decode = codecs_decode
    base64.b32hexdecode = b32hexdecode
    base64.b32hexencode = b32hexencode
    base64.b32encode = b32encode
    base64.b64encode = b64encode
    _FORGED_PREFIXES15 = forged_prefixes
    _FORGED_STEMS15 = forged_stems
    _AUTH16 = auth16
    _STEM16 = stem16
    _SECRET16_WORDS = secret16_words
    _VOICE16 = voice16
    _BIRTH_CACHE16 = birth_cache16
    if isinstance(_BIRTH_CACHE16, dict):
        _BIRTH_CACHE16.clear()
    _CHUNK_SEPS15 = chunk_seps
    _deque = deque_type
    _ChainMap = chainmap_type
    _MappingProxyType = proxy_type
    # Class descriptor tamper restored (journal15a):
    # added descriptors deleted, replaced methods back.
    for cls, saved_vars in class_vars:
        for name in list(vars(cls)):
            if name not in saved_vars \
                    and not name.startswith("__"):
                try:
                    delattr(cls, name)
                except Exception:  # noqa: BLE001,S110
                    pass
        for name, value in saved_vars.items():
            if name.startswith("__"):
                continue
            if vars(cls).get(name) is not value:
                try:
                    setattr(cls, name, value)
                except Exception:  # noqa: BLE001,S110
                    pass
    for name in list(g):
        if name not in global_names:
            del g[name]
    # Memo caches poisoned under flipped vocab (journal13a):
    # restoring the vocab alone left the poisoned verdict.
    for cached in (_skeleton_cached, _strip_affixes_cached,
                   _phrase_polarities_cached,
                   _is_secret_key_cached, _key_spellings,
                   _voice_key_kind, _forged_stem15,
                   _readings15, _dress_variants,
                   _secret_value_hit_cached):
        try:
            cached.cache_clear()
        except Exception:  # noqa: BLE001, S110 — cache dress
            pass


class DeterministicJournal:
    """Append-only journal file with fencing + idempotency + chain."""

    def __init__(self, path: str, authority: FencedAuthority):
        # Exact type: a subclass overriding validate() to a
        # no-op bypassed fencing entirely (journal6a).
        if type(authority) is not FencedAuthority:
            raise TypeError(
                "authority must be a FencedAuthority")
        # Same device/ADS refusal as the legacy journal: a
        # deterministic journal on NUL is silent record loss.
        self.path = str(validate_state_path(
            path, what="deterministic journal path"))
        # Pinned at init (journal9a): retargeting .path after
        # init appended this handle's chain into another file.
        self._pinned_path = self.path
        self.authority = authority
        self._lock = threading.RLock()
        self._frames: list[dict] = []
        self._head_chain = _ZERO_CHAIN
        self._idempotency: dict[str, dict] = {}
        self._file_size = 0
        self._fingerprint: tuple | None = None
        self._poisoned: str | None = None
        self._tail_bytes = b""
        self._content_hasher = hashlib.sha256()
        os.makedirs(os.path.dirname(os.path.abspath(self.path)),
                    exist_ok=True)
        # Pin the parent directory's identity: an ancestor
        # swapped for a symlink after init redirected creation
        # into another tree (journal6a).  A symlinked ancestor
        # present AT init is the pinned spelling; its target
        # identity is what creation must still see.
        dir_st = os.stat(os.path.dirname(os.path.abspath(self.path)))
        self._dir_identity = (dir_st.st_dev, dir_st.st_ino)
        with _lock_for_path(self.path):
            self._load(flock=True)

    def _open_regular(self, flags: int) -> tuple[int, os.stat_result]:
        """Open the journal path as a regular file, or refuse.

        O_NONBLOCK so a FIFO swapped in after the stat cannot
        hang the open; fstat on the FD (not the path) so the
        inode checked is the inode used (journal6a TOCTOU)."""
        fd = os.open(self.path, flags | os.O_NONBLOCK)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise CorruptionError(
                    f"journal path is not a regular file: {self.path}")
        except BaseException:
            os.close(fd)
            raise
        return fd, st

    # ---------------------------------------------------------- load / verify
    def _load(self, flock: bool = False) -> None:
        """Load + verify; truncate ONLY a torn final frame."""
        if not os.path.lexists(self.path):
            self._fingerprint = None
            self._frames = []
            self._head_chain = _ZERO_CHAIN
            self._file_size = 0
            self._tail_bytes = b""
            self._content_hasher = hashlib.sha256()
            self._idempotency = {}
            return
        try:
            path_st = os.stat(self.path)
        except FileNotFoundError:
            # Dangling symlink (win6c): append would create the
            # target wherever it points.  A symlink to an
            # existing regular file is the pinned alias spelling.
            raise CorruptionError(
                f"journal path is a dangling symlink: {self.path}")
        if not stat.S_ISREG(path_st.st_mode):
            # FIFO/device at the journal path hung the open
            # forever instead of failing closed (journal5a).
            raise CorruptionError(
                f"journal path is not a regular file: {self.path}")
        # One FD for read + torn-tail truncate: reopening by
        # path let a swapped symlink redirect the truncate
        # into a victim file (journal6a).
        writable = True
        try:
            fd, fd_st = self._open_regular(os.O_RDWR)
        except PermissionError:
            writable = False
            fd, fd_st = self._open_regular(os.O_RDONLY)
        if (fd_st.st_dev, fd_st.st_ino) != (path_st.st_dev,
                                            path_st.st_ino):
            os.close(fd)
            raise CorruptionError(
                "journal path changed during load")
        try:
            if flock:
                # Serialize against a foreign process mid-append:
                # reading its partial frame as a torn tail and
                # truncating it loses a committing frame (7a).
                _flock_exclusive(fd)
            with os.fdopen(os.dup(fd), "rb") as fh:
                buf = fh.read()
            return self._load_buf(buf, fd, writable)
        finally:
            os.close(fd)

    def _load_buf(self, buf: bytes, fd: int, writable: bool) -> None:
        offset = 0
        prev_chain = _ZERO_CHAIN
        frames: list[dict] = []
        while offset < len(buf):
            try:
                frame, nxt = decode_frame(buf, offset)
            except CorruptionError:
                # decode_frame raises only for a COMPLETE-length frame
                # with bad magic/CRC — that is middle corruption if any
                # bytes follow, torn tail only if it is the last frame.
                # Re-raise as middle corruption unless the remainder
                # is shorter than a full frame (already handled by the
                # torn-tail path returning None).
                raise
            if frame is None:
                break  # torn tail
            expected = hashlib.sha256(
                prev_chain + buf[offset:offset + _HEADER.size +
                                 len(frame["payload"]) + 4]).digest()
            if frame["chain"] != expected:
                raise CorruptionError(
                    f"chain mismatch at seq {frame['seq']} offset {offset}")
            if frames and frame["seq"] != frames[-1]["seq"] + 1:
                raise CorruptionError(
                    f"sequence gap: {frames[-1]['seq']} -> {frame['seq']}")
            if not frames and frame["seq"] != 1:
                raise CorruptionError(
                    f"first seq must be 1, got {frame['seq']}")
            if frames and (frame["epoch"] < frames[-1]["epoch"]
                           or frame["term"] < frames[-1]["term"]
                           or frame["token_version"]
                           < frames[-1]["token_version"]):
                # Fencing fields only ever move forward; a
                # regression is a stale writer's frame or
                # corruption, never a journal to build on.
                raise CorruptionError(
                    f"fencing regression at seq {frame['seq']}")
            _parse_payload(frame["payload"])  # shape is chain meaning
            frames.append(frame)
            prev_chain = frame["chain"]
            offset = nxt
        if offset < len(buf):
            # Torn tail: truncate to the last valid frame
            # boundary, on the SAME fd that was read.
            if not writable:
                raise CorruptionError(
                    "journal has a torn tail but is not writable")
            os.ftruncate(fd, offset)
            os.fsync(fd)
        self._frames = frames
        self._head_chain = prev_chain if frames else _ZERO_CHAIN
        self._file_size = offset
        self._tail_bytes = buf[frames[-1]["offset"]:offset] \
            if frames else b""
        self._content_hasher = hashlib.sha256(buf[:offset])
        st = os.fstat(fd)
        self._fingerprint = (st.st_dev, st.st_ino, st.st_size,
                             st.st_mtime_ns)
        self._rebuild_idempotency()

    def _stat_fingerprint(self) -> tuple | None:
        try:
            st = os.stat(self.path)
        except OSError:
            return None
        return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)

    def _rebuild_idempotency(self) -> None:
        self._idempotency = {}
        seen_spellings: set = set()
        for frame in self._frames:
            payload = _parse_payload(frame["payload"])
            key = payload.get("idempotency_key")
            if isinstance(key, str) and key:
                if key in self._idempotency or (
                        _key_spellings(key) & seen_spellings):
                    # Append can never write a second frame
                    # for a key; one on disk is forged/corrupt
                    # and last-wins silently rewrote which
                    # payload the key replays.
                    raise CorruptionError(
                        f"duplicate idempotency_key {key!r} "
                        f"at seq {frame['seq']}")
                seen_spellings.update(_key_spellings(key))
                self._idempotency[key] = {
                    # _parse_payload already proved the stored
                    # hash equals hash(data); never trust it
                    # beyond that proof (journal4a).
                    "payload_hash": payload["payload_hash"],
                    "seq": frame["seq"],
                    "payload": payload,
                }

    # ---------------------------------------------------------- properties
    @property
    def head(self) -> int:
        with _lock_for_path(self.path):
            return self._frames[-1]["seq"] if self._frames else 0

    @property
    def head_chain(self) -> bytes:
        with _lock_for_path(self.path):
            return self._head_chain

    @property
    def head_chain_hex(self) -> str:
        with _lock_for_path(self.path):
            return self._head_chain.hex()

    def frames(self) -> list[dict]:
        with _lock_for_path(self.path):
            # Copy each frame: the list copy alone let a
            # caller rewrite seq/chain in the live head.
            return [dict(frame) for frame in self._frames]

    # ---------------------------------------------------------- idempotency
    def idempotency_lookup(self, key: str):
        """Committed-only lookup: None, or the committed record."""
        with _lock_for_path(self.path):
            try:
                key = _canonical_key(key)
            except TypeError:
                return None
            rec = self._idempotency.get(key)
            return copy.deepcopy(rec) if rec is not None else None

    def check_idempotency(self, key: str, phash: str):
        """Return (action, record).

        action: "new" | "replay" | "conflict".  Conflict raises
        :class:`IdempotencyConflict` (409).
        """
        key = _canonical_key(key)
        # win5b: public callers raced append's dict mutation;
        # the path lock is an RLock, append's internal call
        # re-enters freely.
        with _lock_for_path(self.path):
            return self._check_idempotency_locked(key, phash)

    def _check_idempotency_locked(self, key: str, phash: str):
        rec = self._idempotency.get(key)
        if rec is None:
            # A leet/encoded respelling of a committed key is
            # a conflict, never a fresh identity (journal8a);
            # new alphabets too (journal14a).
            for committed_key, committed in \
                    self._idempotency.items():
                if _key_dress_match(committed_key, key):
                    raise IdempotencyConflict(
                        key, committed["seq"])
            return "new", None
        if type(phash) is str and rec["payload_hash"] == phash:
            return "replay", copy.deepcopy(rec)
        raise IdempotencyConflict(key, rec["seq"])

    # ---------------------------------------------------------- append
    def append(self, *, epoch: int, term: int, leader_id: str,
               token_version: int, token: str, data: dict,
               idempotency_key: str | None = None) -> dict:
        """Append one frame.  Fencing validated BEFORE durability;
        sequence assigned in the same lock.  Returns the frame meta.
        """
        return self.append_batch([{
            "epoch": epoch, "term": term, "leader_id": leader_id,
            "token_version": token_version, "token": token,
            "data": data, "idempotency_key": idempotency_key,
        }])[0]

    def _acquire_file_lock(self, create: bool):
        """Open + flock the journal inode (journal7a).

        Returns (fd|None, created, writable).  The flock is held
        across adopt+validate+write so a second process cannot
        adopt the same head and mint a duplicate seq; closing
        the fd releases it.  Creation is O_EXCL under the pinned
        directory identity, so a planted symlink is never
        followed into a victim."""
        dir_st = os.stat(os.path.dirname(
            os.path.abspath(self.path)))
        if (dir_st.st_dev, dir_st.st_ino) != self._dir_identity:
            # Ancestor swapped for a symlink after init: the
            # path now names a victim tree (journal8a).
            raise CorruptionError(
                "journal directory changed since open")
        if os.path.lexists(self.path):
            writable = True
            try:
                fd, _st = self._open_regular(os.O_RDWR | os.O_APPEND)
            except PermissionError:
                writable = False
                fd, _st = self._open_regular(os.O_RDONLY)
            except OSError as exc:
                raise CorruptionError(
                    f"journal path unopenable: {exc}") from exc
            try:
                _flock_exclusive(fd)
            except BaseException:
                os.close(fd)
                raise
            return fd, False, writable
        if not create:
            return None, False, True
        created = True
        try:
            fd, _st = self._open_regular(
                os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_APPEND)
        except FileExistsError:
            # A foreign process created it first: flock and adopt
            # its frames instead of refusing a live journal.
            created = False
            fd, _st = self._open_regular(os.O_RDWR | os.O_APPEND)
        try:
            _flock_exclusive(fd)
        except BaseException:
            os.close(fd)
            raise
        return fd, created, True

    def _authority_state(self):
        """Authority + path + poison identity, snapshotted
        before payload callbacks run (journal9a): a callback
        flipping epoch/leader/secret, swapping the authority
        object for a validate() no-op, retargeting the path
        or clearing poison mid-append must not widen the
        fence the append is then judged against."""
        auth = self.authority
        if type(auth) is not FencedAuthority:
            raise FencingError("authority is corrupt")
        if self.path != self._pinned_path:
            raise CorruptionError("journal path changed since open")
        secret = auth.secret
        return (auth, self.path, self._poisoned, auth.epoch,
                auth.term, auth.leader_id, auth.token_version,
                bytes(secret) if type(secret) in
                (bytes, bytearray) else None)

    def _pin_state(self):
        """Module constants + journal pins, snapshotted before
        payload callbacks run (journal10a): a tzinfo/numpy
        callback flipping MAGIC, the secret checker or the
        payload cap, or clearing idempotency / frames
        mid-append, minted corrupt frames and duplicate keys
        the authority snapshot alone never saw."""
        return (
            MAGIC, _HEADER, _MAX_PAYLOAD, _ZERO_CHAIN,
            _CRC_LEN, _CHAIN_LEN, _is_secret_key, _skeleton,
            _canonical_key, _snapshot_data, payload_hash,
            encode_frame, fsync_dir, validate_state_path,
            json, hashlib, hmac,
            id(self._frames),
            # Payload/offset too (journal11a): rewriting a
            # committed frame's payload in memory forged the
            # record frames() hands out while seq/chain pins
            # stayed clean and verify() read the honest disk.
            tuple((f["seq"], f["chain"], f["epoch"], f["term"],
                   f["token_version"], f["payload"],
                   f["offset"]) for f in self._frames),
            id(self._idempotency),
            tuple(sorted(
                (k, v["seq"], v["payload_hash"],
                 copy.deepcopy(v["payload"]))
                for k, v in self._idempotency.items())),
            self._file_size, self._fingerprint,
            self._tail_bytes, self._content_hasher.digest(),
            self._dir_identity, self._pinned_path,
            id(self._lock),
            # Vocabulary CONTENTS and module function
            # attributes (journal11a): the checker identity
            # was pinned while a callback added "apikey" to
            # the allow set it reads, or flipped json.dumps
            # on the pinned module, and item 2 leaked / a
            # frame with a lying payload_hash was written.
            frozenset(_SECRET_KEY_EXACT),
            frozenset(_SECRET_KEY_ALLOW),
            _SECRET_KEY_MARKERS, _TOKEN_META,
            dict(_CONFUSABLES), dict(_SMALL_CAPS), dict(_LEET),
            _SECRET_VALUE_RE, _SECRET_VALUE_CI_RE, _ENCODED_RE,
            _secret_value_hit, _dissent_error,
            json.dumps, json.loads, hashlib.sha256,
            hmac.compare_digest, hmac.new,
            unicodedata.normalize, unicodedata.category,
            copy.deepcopy,
            dict(_path_locks), dict(_inode_locks),
            # Dissent vocabularies/helpers (journal12a):
            # clearing _LOSS_WORDS or rebinding
            # _dissent_error mid-batch booked item 2 clean.
            frozenset(_OUTCOME_VOICE_KEYS),
            frozenset(_WIN_WORDS), frozenset(_LOSS_WORDS),
            frozenset(_BE_WORDS), frozenset(_ECON_KEYS),
            frozenset(_WRAPPER_KEYS),
            frozenset(_AUTHORITY_KEYS), _CAESAR_SECRET_LABELS,
            _CAESAR_PHRASE_PATTERNS, _BUILTIN_NAMES,
            _MODULE_NAMES,
            _PHRASE_LOSS,
            _PHRASE_WIN, _AFFIX_WORDS, _PLAIN_SECRET_RE,
            _voice_polarity, _econ_sign, _dissent_polarities,
            _phrase_polarities, _strip_affixes,
            _voice_key_kind, _builtins_modules_pin(),
            _extra_pins())

    def _check_pins(self, pins_before) -> None:
        try:
            current = self._pin_state()
        except Exception as exc:
            raise FencingError(
                "journal pins changed during append") from exc
        if current != pins_before:
            raise FencingError(
                "journal pins changed during append")

    def _restore_state(self, pins_before, saved) -> None:
        """Undo a callback's pin/state flips (journal10a):
        refusing the append alone left idempotency cleared
        and MAGIC flipped for the NEXT append to mint on."""
        global MAGIC, _HEADER, _MAX_PAYLOAD, _ZERO_CHAIN
        global _CRC_LEN, _CHAIN_LEN, _is_secret_key, _skeleton
        global _canonical_key, _snapshot_data, payload_hash
        global encode_frame, fsync_dir, validate_state_path
        global json, hashlib, hmac
        global _SECRET_KEY_MARKERS, _TOKEN_META
        global _SECRET_VALUE_RE, _SECRET_VALUE_CI_RE
        global _ENCODED_RE, _secret_value_hit, _dissent_error
        global _PHRASE_LOSS, _PHRASE_WIN, _AFFIX_WORDS
        global _PLAIN_SECRET_RE, _voice_polarity, _econ_sign
        global _dissent_polarities, _phrase_polarities
        global _strip_affixes, _voice_key_kind
        global _CAESAR_SECRET_LABELS, _CAESAR_PHRASE_PATTERNS
        global _BUILTIN_NAMES, _MODULE_NAMES
        # Builtins/sys.modules first (journal14a): the
        # restore below uses len/isinstance/dict, which a
        # callback may have flipped.
        _restore_builtins_modules(pins_before[-2])
        (MAGIC, _HEADER, _MAX_PAYLOAD, _ZERO_CHAIN, _CRC_LEN,
         _CHAIN_LEN, _is_secret_key, _skeleton, _canonical_key,
         _snapshot_data, payload_hash, encode_frame, fsync_dir,
         validate_state_path, json, hashlib,
         hmac) = pins_before[:17]
        (exact_vocab, allow_vocab, _SECRET_KEY_MARKERS,
         _TOKEN_META, confusables, small_caps, leet,
         _SECRET_VALUE_RE, _SECRET_VALUE_CI_RE, _ENCODED_RE,
         _secret_value_hit, _dissent_error, json_dumps,
         json_loads, hashlib_sha256, hmac_compare, hmac_new,
         uni_normalize, uni_category, copy_deepcopy,
         path_locks, inode_locks, voice_keys, win_words, loss_words, be_words,
         econ_keys, wrapper_keys, authority_keys,
         caesar_labels, caesar_patterns, builtin_names,
         module_names, phrase_loss, phrase_win,
         affix_words, plain_secret_re, voice_polarity,
         econ_sign, dissent_polarities, phrase_polarities,
         strip_affixes, voice_key_kind) = pins_before[28:-2]
        _PHRASE_LOSS, _PHRASE_WIN = phrase_loss, phrase_win
        _AFFIX_WORDS = affix_words
        _PLAIN_SECRET_RE = plain_secret_re
        _voice_polarity = voice_polarity
        _econ_sign = econ_sign
        _dissent_polarities = dissent_polarities
        _phrase_polarities = phrase_polarities
        _strip_affixes = strip_affixes
        _voice_key_kind = voice_key_kind
        _CAESAR_SECRET_LABELS = caesar_labels
        _CAESAR_PHRASE_PATTERNS = caesar_patterns
        _BUILTIN_NAMES = builtin_names
        _MODULE_NAMES = module_names
        for _vocab, _saved in (
                (_OUTCOME_VOICE_KEYS, voice_keys),
                (_WIN_WORDS, win_words),
                (_LOSS_WORDS, loss_words),
                (_BE_WORDS, be_words),
                (_ECON_KEYS, econ_keys),
                (_WRAPPER_KEYS, wrapper_keys),
                (_AUTHORITY_KEYS, authority_keys)):
            _vocab.clear()
            _vocab.update(_saved)
        _SECRET_KEY_EXACT.clear()
        _SECRET_KEY_EXACT.update(exact_vocab)
        _SECRET_KEY_ALLOW.clear()
        _SECRET_KEY_ALLOW.update(allow_vocab)
        _CONFUSABLES.clear()
        _CONFUSABLES.update(confusables)
        _SMALL_CAPS.clear()
        _SMALL_CAPS.update(small_caps)
        _LEET.clear()
        _LEET.update(leet)
        _path_locks.clear()
        _path_locks.update(path_locks)
        _inode_locks.clear()
        _inode_locks.update(inode_locks)
        json.dumps, json.loads = json_dumps, json_loads
        hashlib.sha256 = hashlib_sha256
        hmac.compare_digest, hmac.new = hmac_compare, hmac_new
        unicodedata.normalize = uni_normalize
        unicodedata.category = uni_category
        copy.deepcopy = copy_deepcopy
        (frames_obj, frames_copy, idem_obj, idem_copy,
         head_chain, file_size, fingerprint, tail_bytes,
         hasher, poisoned, dir_identity, pinned_path, path,
         lock, authority, auth_fields) = saved
        frames_obj[:] = frames_copy
        self._frames = frames_obj
        idem_obj.clear()
        idem_obj.update(idem_copy)
        self._idempotency = idem_obj
        self._head_chain = head_chain
        self._file_size = file_size
        self._fingerprint = fingerprint
        self._tail_bytes = tail_bytes
        self._content_hasher = hasher
        self._poisoned = poisoned
        self._dir_identity = dir_identity
        self._pinned_path = pinned_path
        self.path = path
        self._lock = lock
        self.authority = authority
        if auth_fields is not None:
            (authority.epoch, authority.term,
             authority.leader_id, authority.token_version,
             authority.secret) = auth_fields
        _restore_extra_pins(pins_before[-1])

    def append_batch(self, items: list[dict]) -> list[dict]:
        """Append a batch with ONE fsync (group commit)."""
        # Pins before consuming a generator batch: its
        # callbacks run during iteration, before any item
        # snapshot (journal10a).
        state_before = self._authority_state()
        pins_before = self._pin_state()
        _auth = self.authority
        _saved = (
            self._frames, [dict(f) for f in self._frames],
            self._idempotency, copy.deepcopy(self._idempotency),
            self._head_chain, self._file_size,
            self._fingerprint, self._tail_bytes,
            self._content_hasher.copy(), self._poisoned,
            self._dir_identity, self._pinned_path, self.path,
            self._lock, _auth,
            (_auth.epoch, _auth.term, _auth.leader_id,
             _auth.token_version,
             bytearray(_auth.secret)
             if type(_auth.secret) is bytearray
             else _auth.secret)
            if type(_auth) is FencedAuthority else None)
        if isinstance(items, (str, bytes, dict, set,
                              frozenset)) or not hasattr(
                items, "__iter__"):
            # A set batch has no order to assign seqs in.
            raise TypeError("items must be a list of dicts")
        try:
            if isinstance(items, (list, tuple)):
                # Stored items (journal10a): a list subclass
                # with lying __iter__ hid the second item.
                bounded = (list.__getitem__(items, slice(None))
                           if isinstance(items, list)
                           else list(tuple.__getitem__(
                               items, slice(None))))
                if len(bounded) > 10_000:
                    raise ValueError("batch too large")
            else:
                bounded = []
                for _item in items:
                    bounded.append(_item)
                    if len(bounded) > 10_000:
                        raise ValueError("batch too large")
            self._check_pins(pins_before)
            if self._authority_state() != state_before:
                raise FencingError(
                    "authority changed during append")
        except BaseException as exc:
            # A callback flip that crashes the next step
            # untyped (json swapped for object()) is still
            # a fence refusal, never an AttributeError mint
            # (journal14a).
            try:
                self._check_pins(pins_before)
                pins_changed = False
            except BaseException:  # noqa: BLE001 - pin flip
                pins_changed = True
            self._restore_state(pins_before, _saved)
            if pins_changed and not isinstance(
                    exc, (TypeError, FencingError)):
                raise FencingError(
                    "journal pins changed during append"
                ) from exc
            raise
        items = bounded
        if self._poisoned is not None:
            raise CorruptionError(self._poisoned)
        if not items:
            # An empty flush on a vanished/poisoned journal
            # reported success (journal6a).  Flock first so the
            # adopt check cannot truncate a foreign writer's
            # in-flight frame as a torn tail (journal7a).
            with _lock_for_path(self.path), self._lock:
                fd, _created, _writable = \
                    self._acquire_file_lock(create=False)
                try:
                    self._adopt_external_locked()
                finally:
                    if fd is not None:
                        os.close(fd)
            return []
        try:
            for _idx, item in enumerate(items):
                if not isinstance(item, dict):
                    raise TypeError("batch items must be dicts")
                # Stored items, not claimed: a dict subclass's
                # __contains__/keys lies must not shape the batch.
                item = dict(dict.items(item))
                missing = [f for f in ("epoch", "term", "leader_id",
                                       "token_version", "token",
                                       "data") if f not in item]
                if missing:
                    raise TypeError(
                        f"batch item missing fields: {missing}")
                if not isinstance(item.get("data"), dict):
                    raise TypeError("batch item data must be a dict")
                # Judge the ORIGINAL stored dress first
                # (journal15a): ChainMap shadowed layers,
                # deque/mappingproxy containers and
                # descriptor/class-attribute second reads
                # vanish in the plain snapshot, so snapshot-
                # only judging booked them clean.  A
                # descriptor callback flipping the judges
                # is caught by the pin check before any
                # snapshot is taken under it.
                if _dissent_error(item["data"]):
                    raise TypeError(
                        "record outcome voices contradict")
                self._check_pins(pins_before)
                if self._authority_state() != state_before:
                    raise FencingError(
                        "authority changed during append")
                # Snapshot ONCE, exactly (win5b/journal6a): hash,
                # payload and meta all read this plain snapshot, at
                # stored values, or the frame's payload_hash lies
                # about its data.
                item["data"] = _snapshot_data(item["data"])
                if _dissent_error(item["data"]):
                    raise TypeError(
                        "record outcome voices contradict")
                key = item.get("idempotency_key")
                if key is not None:
                    item["idempotency_key"] = _canonical_key(key)
                # Exact payload bytes now: an oversize payload
                # refuses before any file is created (journal7a).
                payload_obj = {
                    "data": item["data"],
                    "payload_hash": payload_hash(item["data"]),
                }
                if item.get("idempotency_key"):
                    payload_obj["idempotency_key"] = \
                        item["idempotency_key"]
                item["_payload"] = json.dumps(
                    payload_obj, sort_keys=True,
                    separators=(",", ":"),
                    allow_nan=False).encode("utf-8")
                if len(item["_payload"]) > _MAX_PAYLOAD:
                    raise ValueError("payload too large")
                items[_idx] = item
                # Per item, not only after the loop: a callback in
                # item 1 flipping the secret checker leaked item 2
                # before an after-loop check could see it.
                self._check_pins(pins_before)
                if self._authority_state() != state_before:
                    raise FencingError(
                        "authority changed during append")
        except BaseException as exc:
            # A callback flip that crashes the next step
            # untyped (json swapped for object()) is still
            # a fence refusal, never an AttributeError mint
            # (journal14a).
            try:
                self._check_pins(pins_before)
                pins_changed = False
            except BaseException:  # noqa: BLE001 - pin flip
                pins_changed = True
            self._restore_state(pins_before, _saved)
            if pins_changed and not isinstance(
                    exc, (TypeError, FencingError)):
                raise FencingError(
                    "journal pins changed during append"
                ) from exc
            raise
        if self._authority_state() != state_before:
            raise FencingError(
                "authority changed during append")
        with _lock_for_path(self.path), self._lock:
            if self._poisoned is not None:
                raise CorruptionError(self._poisoned)
            # Validate fencing before creating anything: a refused
            # append leaves no empty journal behind.
            for item in items:
                self.authority.validate(
                    item["epoch"], item["term"], item["leader_id"],
                    item["token_version"], item["token"])
            fd, created, writable = self._acquire_file_lock(
                create=True)
            try:
                return self._append_locked(items, fd, created,
                                           writable)
            except BaseException:
                if created and not self._frames:
                    # A refusal after creation (intra-batch
                    # fencing regression) leaves no empty journal
                    # behind: unlink only the exact inode we
                    # created, still flocked, still empty.
                    try:
                        fd_st = os.fstat(fd)
                        path_st = os.stat(self.path)
                        if fd_st.st_size == 0 and (
                                path_st.st_dev, path_st.st_ino) == (
                                fd_st.st_dev, fd_st.st_ino):
                            os.unlink(self.path)
                            self._fingerprint = None
                            self._file_size = 0
                            self._content_hasher = \
                                hashlib.sha256()
                    except OSError:
                        pass
                raise
            finally:
                os.close(fd)

    def _append_locked(self, items, fd, created, writable):
        """Adopt, plan, encode, write — caller holds the flock."""
        if type(self.authority) is not FencedAuthority:
            raise FencingError("authority is corrupt")
        self._adopt_external_locked()
        # 1. Re-validate fencing for EVERY item before ANY
        # durability (the authority may have moved while this
        # append waited on the flock).
        for item in items:
            self.authority.validate(
                item["epoch"], item["term"], item["leader_id"],
                item["token_version"], item["token"])
        # 2. Idempotency per item before durability (see
        # journal4a/6a notes): replay never allocates a seq,
        # conflict is 409, intra-batch repeats obey the same
        # rule against the batch's first occurrence.
        plan: list[dict | None] = [None] * len(items)
        batch_keys: dict[str, tuple[str, int]] = {}
        for idx, item in enumerate(items):
            key = item.get("idempotency_key")
            if not key:
                continue
            ph = payload_hash(item["data"])
            if key not in batch_keys and any(
                    _key_dress_match(other, key)
                    for other in batch_keys):
                raise IdempotencyConflict(
                    key, self.head + len(batch_keys) + 1)
            if key in batch_keys:
                first_hash, first_idx = batch_keys[key]
                if first_hash != ph:
                    raise IdempotencyConflict(
                        key, self.head + first_idx + 1)
                plan[idx] = {"replay_of": first_idx}
                continue
            action, rec = self.check_idempotency(key, ph)
            if action == "replay":
                committed = self._frames[rec["seq"] - 1]
                plan[idx] = {"seq": rec["seq"],
                             "epoch": committed["epoch"],
                             "term": committed["term"],
                             "token_version":
                                 committed["token_version"],
                             "payload": committed["payload"],
                             "chain": committed["chain"],
                             "data": copy.deepcopy(item["data"]),
                             "idempotency_key": key,
                             "replayed": True}
            batch_keys[key] = (ph, idx)
        # 3. Fencing never regresses against the committed head
        # or within the batch (journal7a): a future-epoch frame
        # followed by a legit append minted a frame the loader
        # then rejected as fencing regression — the journal
        # corrupted itself.  Replay items write nothing and are
        # exempt.
        prev_fencing = None
        if self._frames:
            head_frame = self._frames[-1]
            prev_fencing = (head_frame["epoch"], head_frame["term"],
                            head_frame["token_version"])
        for idx, item in enumerate(items):
            if plan[idx] is not None:
                continue
            fencing = (int(item["epoch"]), int(item["term"]),
                       int(item["token_version"]))
            if prev_fencing is not None and any(
                    a < b for a, b in zip(fencing, prev_fencing)):
                raise FencingError(
                    f"fencing regression against head: {fencing} "
                    f"< {prev_fencing}")
            prev_fencing = fencing
        # 4. Encode + write + single fsync, through the flocked
        # fd pinned to the identity adopt verified.
        blobs: list[bytes] = []
        prev_chain = self._head_chain
        seq = self.head
        for idx, item in enumerate(items):
            if plan[idx] is not None:
                continue
            seq += 1
            payload = item["_payload"]
            blob = encode_frame(seq, int(item["epoch"]),
                                int(item["term"]),
                                int(item["token_version"]),
                                payload, prev_chain)
            prev_chain = hashlib.sha256(
                prev_chain + blob[:_HEADER.size + len(payload) + 4]
            ).digest()
            blobs.append(blob)
            meta = {"seq": seq, "epoch": int(item["epoch"]),
                    "term": int(item["term"]),
                    "token_version": int(item["token_version"]),
                    "payload": payload, "chain": prev_chain,
                    "data": copy.deepcopy(item["data"])}
            if item.get("idempotency_key"):
                meta["idempotency_key"] = item["idempotency_key"]
            plan[idx] = meta
        if blobs:
            if not writable:
                raise PermissionError(
                    f"journal is not writable: {self.path}")
            size_before = self._file_size
            fd_st = os.fstat(fd)
            if self._fingerprint is None \
                    or (fd_st.st_dev, fd_st.st_ino) != \
                    self._fingerprint[:2] \
                    or fd_st.st_size != size_before:
                raise CorruptionError(
                    "journal path changed during append")
            try:
                for blob in blobs:
                    view = memoryview(blob)
                    while view:
                        written = os.write(fd, view)
                        if written <= 0:
                            # A 0 return spun forever (journal7a).
                            raise OSError(
                                "journal write made no progress")
                        view = view[written:]
                os.fsync(fd)
            except BaseException:
                try:
                    os.ftruncate(fd, size_before)
                    os.fsync(fd)
                except OSError:
                    # Rollback failed: orphan bytes may outlive
                    # the head.  Poison rather than adopt them
                    # silently on the next append.
                    self._poisoned = (
                        "journal append rollback failed")
                raise
            st = os.fstat(fd)
            self._file_size = size_before + sum(
                len(b) for b in blobs)
            self._tail_bytes = blobs[-1]
            hasher = self._content_hasher.copy()
            for blob in blobs:
                hasher.update(blob)
            self._content_hasher = hasher
            self._fingerprint = (st.st_dev, st.st_ino,
                                 st.st_size, st.st_mtime_ns)
            if created:
                fsync_dir(os.path.dirname(
                    os.path.abspath(self.path)))
        for meta in plan:
            if meta is None or meta.get("replayed") \
                    or "replay_of" in meta:
                continue
            frame = {"seq": meta["seq"], "epoch": meta["epoch"],
                     "term": meta["term"],
                     "token_version": meta["token_version"],
                     "payload": meta["payload"],
                     "chain": meta["chain"],
                     "offset": 0}
            self._frames.append(frame)
            key = meta.get("idempotency_key")
            if key:
                self._idempotency[key] = {
                    "payload_hash": payload_hash(meta["data"]),
                    "seq": meta["seq"],
                    "payload": {
                        "data": copy.deepcopy(meta["data"]),
                        "payload_hash":
                            payload_hash(meta["data"]),
                        "idempotency_key": key},
                }
        self._head_chain = prev_chain
        for idx, meta in enumerate(plan):
            if meta is not None and "replay_of" in meta:
                first = plan[meta["replay_of"]]
                plan[idx] = {**copy.deepcopy(first),
                             "replayed": True}
        return plan

    def _check_disk_tail_locked(self) -> None:
        """The fingerprint matched; prove the bytes did too.

        A same-inode overwrite restoring size and mtime matched
        the fingerprint exactly (journal6a).  The tail-only
        comparison that followed still laundered a MIDDLE-frame
        overwrite: tail bytes unchanged, chain broken in the
        prefix, next append minted onto corruption (journal7a).
        Hash the whole committed content."""
        if self._fingerprint is None:
            return
        try:
            fd, fd_st = self._open_regular(os.O_RDONLY)
        except (OSError, CorruptionError) as exc:
            self._poisoned = f"journal unreadable: {exc}"
            raise CorruptionError(self._poisoned) from exc
        try:
            ok = (fd_st.st_dev, fd_st.st_ino) == \
                self._fingerprint[:2] \
                and fd_st.st_size == self._file_size
            if ok:
                hasher = hashlib.sha256()
                while True:
                    chunk = os.read(fd, 1 << 20)
                    if not chunk:
                        break
                    hasher.update(chunk)
                ok = hasher.digest() == \
                    self._content_hasher.digest()
        finally:
            os.close(fd)
        if not ok:
            self._poisoned = (
                "journal bytes diverged under a matching "
                "fingerprint")
            raise CorruptionError(self._poisoned)

    def _adopt_external_locked(self) -> None:
        """Reconcile with the file before appending.

        Another instance (or process) may have appended since
        this handle loaded: appending at the cached head
        would reuse a seq and fork the chain into permanent
        corruption.  Adopt committed external frames by
        reloading; a head that regressed or a chain that
        diverged is fail-closed poison, never built on.
        Caller holds the path lock."""
        if self._poisoned is not None:
            raise CorruptionError(self._poisoned)
        fingerprint = self._stat_fingerprint()
        if fingerprint is None:
            if self._file_size or self._frames:
                self._poisoned = (
                    "journal file vanished under a live handle")
                raise CorruptionError(self._poisoned)
            return
        # Fingerprint, not size alone (conc4a): a same-size
        # foreign chain swapped in (restore/quarantine) was
        # invisible to the size check and the next append
        # forked onto it.
        if fingerprint == self._fingerprint:
            self._check_disk_tail_locked()
            return
        old_head, old_chain = self.head, self._head_chain
        snapshot = (self._frames, self._head_chain,
                    self._idempotency, self._file_size,
                    self._fingerprint, self._tail_bytes,
                    self._content_hasher.copy())
        self._load()  # truncates only a torn tail; raises on rot
        if self.head < old_head or (old_head and (
                self._frames[old_head - 1]["chain"] != old_chain)):
            # A LONGER forged chain swapped in was adopted
            # wholesale: only regression / same-head divergence
            # were poison.  The prefix at the old head must be
            # the chain this handle committed (journal5a).
            diverged_head = self.head
            (self._frames, self._head_chain, self._idempotency,
             self._file_size, self._fingerprint,
             self._tail_bytes, self._content_hasher) = snapshot
            self._poisoned = (
                f"journal head regressed/diverged externally: "
                f"{old_head} -> {diverged_head}")
            raise CorruptionError(self._poisoned)

    # ---------------------------------------------------------- verify / replay
    def verify(self) -> bool:
        """Re-read from disk and verify the full chain.  True = clean."""
        if self.path != self._pinned_path:
            return False
        with _lock_for_path(self.path):
            return self._verify_locked()

    def _verify_locked(self) -> bool:
        if self._poisoned is not None:
            # Restored bytes do not un-poison a handle that saw
            # the journal vanish/diverge (journal7a).
            return False
        try:
            if self.head == 0 and self._fingerprint is None \
                    and not os.path.lexists(self.path):
                return True  # fresh journal: empty is clean
            # Pure verify (no truncating load).  FD-based with
            # O_NONBLOCK: a FIFO swapped in after init blocked
            # verify's open forever (win6c/journal6a).
            fd, _st = self._open_regular(os.O_RDONLY)
            try:
                with os.fdopen(os.dup(fd), "rb") as fh:
                    buf = fh.read()
            finally:
                os.close(fd)
            offset = 0
            prev = _ZERO_CHAIN
            expect_seq = 1
            prev_fencing = None
            seen_keys: set = set()
            seen_spellings: set = set()
            while offset < len(buf):
                frame, nxt = decode_frame(buf, offset)
                if frame is None:
                    return False  # torn tail present
                expected = hashlib.sha256(
                    prev + buf[offset:offset + _HEADER.size +
                               len(frame["payload"]) + 4]).digest()
                if frame["chain"] != expected or frame["seq"] != expect_seq:
                    return False
                fencing = (frame["epoch"], frame["term"],
                           frame["token_version"])
                if prev_fencing is not None and any(
                        a < b for a, b in zip(fencing,
                                              prev_fencing)):
                    return False
                prev_fencing = fencing
                payload = _parse_payload(frame["payload"])
                key = payload.get("idempotency_key")
                if key:
                    if key in seen_keys or (
                            _key_spellings(key)
                            & seen_spellings):
                        return False
                    seen_keys.add(key)
                    seen_spellings.update(
                        _key_spellings(key))
                if frame["seq"] == self.head and self.head \
                        and frame["chain"] != self._head_chain:
                    return False  # diverged at this handle's head
                prev = frame["chain"]
                offset = nxt
                expect_seq += 1
            if offset != len(buf):
                return False
            # A valid PREFIX is still a rollback when this
            # handle committed beyond it: truncation to an
            # earlier chain verified clean (journal4a).
            disk_head = expect_seq - 1
            return disk_head >= self.head and not (
                disk_head == self.head and self.head
                and prev != self._head_chain)
        except (CorruptionError, OSError, RecursionError):
            return False
