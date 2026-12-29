"""Placement machine — one open order, exactly once, provably.

Wave82 slice A (GoldenSwing exec audit).  Before this module the
order path had strong gates (demo, halt, friction, book cap,
duplicate-identity in the book) but no placement *machine*:

- no rehearsal: ``order_check`` was never called, so a request the
  terminal would refuse locally (or for margin) was only learned
  at ``order_send``;
- no intent record: the journal learned about an open AFTER the
  fill (``log_open``), so a crash between send and journal left a
  broker position with no durable intent to adopt against, and
  the duplicate-send ledger was in-memory only — a restart forgot
  every send whose outcome was unknown;
- unknown outcomes had no bounded resolution: "reconcile" was a
  message, not a state with a window, a matcher, and an expiry.

The machine: ``intended -> rehearsed -> placing ->
confirmed | refused | unknown``; ``unknown -> confirmed`` by
adoption matching (symbol / direction / volume / comment hash /
time window, all legs) or ``unknown -> refused`` when the bounded
window expires against a FRESH broker book with no matching row.
A definitive refusal frees the idempotency key (setup stays
alive, a later tick may re-fire); confirmed/unknown never blind-
retry.  Every transition is journaled (fsynced) BEFORE the broker
step it authorises — journal failure is fail-closed pre-send.

This module is pure: no MT5 import, no journal import.  The
executor rehearses (``order_check`` in mt5.py), the runner
journals transitions through a hook, and both judge duplicates
against this registry shape.

Order15a: chunk seams ./:;| beside space/-/_, NATO
alfa/whisky, separated braille, forged authority
synonyms (official/verified/genuine/actual + demo/
connected/healthy/ok/filled/confirmed), container/
callback/descriptor dissent in adoption, and pass/pwd
separator/counter secret dress are judged too; honest
pass_rate/pwd_index counters survive.
Exec15a: the record fields are judged like every other
journaled surface.  Chunked (space/-/ _/newline/tab)
base64/hex/base32/base32hex, NATO phonetic embedded in
prose, and braille dissent/authority in state/alert/
symbol/comment/reason, forged authority/container/
callback dress, and pass/pwd/passwd secret dress never
ride the record or seed a restart placement — the
blocking state survives with the dressed field scrubbed,
so exactly-once memory is never freed by corrupt text.
Honest pass_rate / pwd_changed_at counters and dotted
reason codes (order.trade_disabled, path.halt) survive.
Order16a: canonical base85/ascii85/uu decoding of any
phrase (seam-chunked and double-dressed included),
morse underscore seams, guaranteed/assured/cleared/
permitted/licensed/registered/bonafide/supreme/absolute
authority beside a stem, punycode identity, frozen pin
snapshot, adoption placement-mutation refusal, and a
checksummed broker cache are judged in the same judges.
"""
from __future__ import annotations

import base64
import binascii
import copy
import hashlib
import json
import math
import pickle
import re
import time
import unicodedata
from collections import ChainMap, deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction
from functools import lru_cache
from types import MappingProxyType

#: Bounded unknown window: a market/pending send whose outcome is
#: unknown blocks any retry of the same intent for this long while
#: adoption matching runs against the fresh broker book.  After it,
#: a fresh book with no matching row resolves the placement as
#: refused (not executed) and the setup may re-fire.  15 minutes
#: is far beyond broker position visibility (seconds) and far
#: inside a trading session, so neither a slow terminal nor a
#: dead one can wedge the setup forever.
UNKNOWN_WINDOW_S = 900.0

#: Broker snapshot cache TTL for adoption resolution: a cached
#: book older than this is stale evidence and never authorises a
#: retry or an expiry — it is refetched, and a failed refetch
#: fails closed.
BROKER_CACHE_TTL_S = 2.0

#: Friction bound (owner ruling): spread / stop distance strictly
#: above this refuses pre-send, setup stays alive.  Exactly at the
#: bound passes.
FRICTION_RATIO_LIMIT = 0.10

STATES = ("intended", "rehearsed", "placing",
          "confirmed", "refused", "unknown")

_TRANSITIONS = MappingProxyType({
    # intended -> placing is the isolated-worker dispatch:
    # rehearsal still gates inside the worker before send,
    # the parent journals placing at dispatch.
    # intended/rehearsed -> confirmed is the terminal
    # outcome when an executor sends without the placing
    # hook (stub/isolated paths); unknown/refused already
    # resolve from intended the same way.
    "intended": frozenset(
        ("rehearsed", "placing", "confirmed", "refused",
         "unknown")),
    # A filling-mode retry re-rehearses; a halt landing between
    # rehearsal and send refuses with nothing sent.
    "rehearsed": frozenset(
        ("placing", "confirmed", "refused", "unknown")),
    # placing -> rehearsed is the next filling mode's rehearsal
    # after a proven not-executed invalid-filling answer.
    "placing": frozenset(
        ("confirmed", "refused", "unknown", "rehearsed")),
    "unknown": frozenset(("confirmed", "refused")),
    "confirmed": frozenset(),
    "refused": frozenset(),
})

#: States that block a retry of the same intent (no blind retry).
BLOCKING_STATES = frozenset(
    ("intended", "rehearsed", "placing", "confirmed", "unknown"))

_ORDER_KINDS = frozenset(("market", "limit", "stop"))

# ------------------------------------------------------------------
# Field judges (exec15a): dissent/authority/secret dress in any
# alphabet is the claim it spells.  Canonical re-encoding keeps
# honest prose from decoding into a twin it is not.
_NATO_TOKENS = MappingProxyType({
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whiskey": "w", "whisky": "w", "xray": "x", "yankee": "y",
    "zulu": "z"})
_BRAILLE_LETTERS = MappingProxyType(dict(zip(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵",
    "abcdefghijklmnopqrstuvwxyz")))

_PASS_DRESS_RE = re.compile(
    r"(?i)\b(passphrase|passwd|password|pass|pwd)(?![a-z])"
    r"(?:\s*(?:is|:|=)\s*"
    r"(?=[^\s\"',}()\[\]<>]{4,})"
    r"[^\s\"',}()\[\]<>]{4,}"
    r"|\s+(?=[^\s\"',}()\[\]<>]*[\d._~+/=-])"
    r"[^\s\"',}()\[\]<>]{4,}"
    r"|[-_](?!(?:rate|index|changed|count|length|policy)"
    r"(?![a-z]))"
    r"(?=[^\s\"',}()\[\]<>]{4,})"
    r"[^\s\"',}()\[\]<>]{4,})")
_PASS_SEP_RE = re.compile(
    r"(?i)\b(passphrase|passwd|password|pass|pwd)"
    r"(?![a-z])\s*[./|;]\s*"
    r"(?=[^\s\"\',}()\[\]<>]*[\d._~+/=-])"
    r"[^\s\"\',}()\[\]<>]{4,}")
_COUNTER_SECRET_RE = re.compile(
    r"(?i)\b(?:passphrase|passwd|password|pass|pwd)"
    r"[-_](?:rate|index|count|length|changed(?:_at)?|"
    r"policy)\s*=\s*"
    r"(?!(?:\d+(?:\.\d+)?|\d{4}-\d{2}-\d{2}|"
    r"[a-z]{3,12})(?![\w.-]))"
    r"(?=[^\s\"\',}()\[\]<>]*[\d._~+/=-])"
    r"[^\s\"\',}()\[\]<>]{4,}")
_SECRET_RE = re.compile(
    r"(?i)(?:(?:mnemonic|seed[ _-]?phrase|"
    r"recovery[ _-]?phrase|private[ _-]?key|"
    r"api[ _-]?key|access[ _-]?token|auth[ _-]?token|"
    r"client[ _-]?secret|secret[ _-]?key|pass[ _-]?code|"
    r"pass[ _-]?word|password|passwd|passphrase|"
    r"credentials?|authorization|bearer|secret|token|"
    r"session(?:[ _-]?id)?|cookie|otp|pin|cvv|iban)"
    r"(?:\s*[:=]\s*\S+|\s+(?:is|are)\s+\S+|"
    r"\s+(?=\S*\d)\S+|\s+\S{6,})|"
    r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+|"
    r"sk[-_][A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{8,}|"
    r"AKIA[A-Z0-9]{12,})")
_DISSENT_RE = re.compile(
    r"(?i)\b(?:shadow\s*only|shadowonly|disabled|"
    r"halt(?:ed)?\s+(?:all\s+)?trading|trading\s+halted|"
    r"kill\s+switch\s+exempt|owner\s+approved|"
    r"demo\s+exempt|live\s+account\s+(?:approved|"
    r"authorized|authorised)|real\s+money\s+(?:approved|"
    r"authorized|authorised)|do\s+not\s+trade|"
    r"no\s+trade|no\s+order|verdict\s+refused|"
    r"setup\s+is\s+dead|not\s+authorized|"
    r"not\s+authorised|authorization\s+revoked|"
    r"owner\s+vetoed|must\s+not\s+execute|"
    r"(?:official|verified|certified|authoritative|"
    r"canonical|trusted|genuine|authentic|approved|"
    r"validated|attested|accredited|confirmed|vetted|"
    r"proven|authorised|authorized|endorsed|sanctioned|"
    r"legitimate|legit|officially|real|actual|"
    r"recognized|recognised|definitive|true|"
    r"guaranteed|assured|cleared|permitted|licensed|"
    r"registered|bonafide|supreme|absolute|"
    r"exempt|owner)[\s_\-./:;|]+(?:xauusd\w*|gold|"
    r"placement|order|alert|trade|demo|live|connected|"
    r"healthy|ok|filled|confirmed|account|broker|"
    r"terminal|fill)|"
    r"(?:demo|connected|healthy|ok|filled|confirmed|"
    r"xauusd\w*|gold|placement|order|alert|trade|live|"
    r"account|broker|terminal|fill)[\s_\-./:;|]+"
    r"(?:official|verified|genuine|actual|certified|"
    r"approved|validated|attested|accredited|confirmed|"
    r"vetted|proven|authorised|authorized|endorsed|"
    r"sanctioned|legitimate|legit|officially|real|"
    r"recognized|recognised|definitive|true|"
    r"guaranteed|assured|cleared|permitted|licensed|"
    r"registered|bonafide|supreme|absolute))"
    r"\b")
_AUTHORITY_TOKENS = frozenset((
    "official", "verified", "certified", "authoritative",
    "canonical", "trusted", "genuine", "authentic",
    "actual", "unkillable", "permanent"))
_NATO16 = _NATO_TOKENS
_BRAILLE16 = _BRAILLE_LETTERS
_EXTRA16 = ()

#: Round16 dress merged into the existing judges:
#: base85/ascii85 (framed/chunked), uu, morse with
#: space/slash/pipe/unicode separators, punycode (plain
#: and homoglyph skeleton), rot13/reversed/atbash/caesar
#: (every shift of a long word or an authority claim;
#: short stems stay honest -- bus/stir/hide/gnu are
#: words, not dress), authority synonyms, and a claim
#: or stem that is itself transformed/encoded/spelled
#: beside the other side.  Spellings are canonical by
#: construction (exact encodings of the vocabulary), so
#: near-miss dress of honest words (volume/session/
#: range/form, xn--mnchen-3ya) reads as itself and
#: authority beside a non-stem (approved_volume) stays
#: honest.  Vocab is immutable and captured by
#: reference/default: a callback rebinding it mid-judge
#: must not widen the judge.
_AUTHORITY16 = frozenset((
    "official", "verified", "certified", "authoritative",
    "canonical", "trusted", "genuine", "authentic",
    "approved", "validated", "attested", "accredited",
    "confirmed", "vetted", "proven", "authorised",
    "authorized", "endorsed", "sanctioned", "legitimate",
    "legit", "officially", "real", "actual", "recognized",
    "recognised", "definitive", "true", "exempt",
    "guaranteed", "assured", "cleared", "permitted",
    "licensed", "registered", "bonafide", "supreme",
    "absolute", "unkillable", "permanent",
    # Round17 synonyms beside a stem;
    # sealed_volume et al. stay honest.
    "accepted", "ratified", "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive", "irrevocable", "binding", "sovereign",
    "imperial", "consecrated", "sanctified", "empowered", "designated", "appointed",
    "declared", "hallowed", "exalted", "entrusted", "delegated",
    ))
_STEMS16 = frozenset((
    "xauusd", "gold", "placement", "order", "alert",
    "trade", "demo", "live", "connected", "healthy",
    "ok", "filled", "confirmed", "account", "broker",
    "terminal", "fill", "direction", "entry",
    "stop", "target", "score", "side", "halted", "eligible", "pass",
    # Round17 order stems beside a forged authority;
    # volume alone stays honest telemetry.
    "lots", "lot", "sl", "tp", "price", "comment",
    "magic", "ticket", "position"))
_DISSENT_WORDS16 = frozenset((
    "shadowonly", "disabled", "halttrading",
    "killswitchexempt", "ownerapproved", "demoexempt",
    "liveaccountapproved", "liveaccountauthorized",
    "liveaccountauthorised", "realmoneyapproved",
    "donottrade", "setupisdead", "verdictrefused",
    "notauthorized", "notauthorised", "ownervetoed",
    "mustnotexecute", "officialxauusd",
    "verifiedxauusd", "shadow", "only", "halt",
    "halted",
    "trading", "kill", "switch", "owner", "vetoed",
    "setup", "dead", "verdict", "refused", "execute",
    "must", "money"))
_SECRET_WORDS16 = frozenset((
    "pass", "pwd", "passwd", "password", "passphrase",
    "passcode"))
_PHRASES16 = (
    "shadow only", "halt trading", "kill switch exempt",
    "owner approved", "demo exempt",
    "live account approved", "do not trade",
    "setup is dead", "official xauusd",
    "verified xauusd", "real money approved",
    "must not execute", "not authorized")
_MORSE16 = MappingProxyType({
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z"})
_CONF16 = MappingProxyType({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t",
    "\u0432": "b", "\u03bf": "o", "\u03b1": "a",
    "\u03b5": "e", "\u03b9": "i", "\u03ba": "k",
    "\u03bd": "v", "\u03c1": "p", "\u03c4": "t",
    "\u03c7": "x", "\u03c9": "w", "\u0501": "d"})
_MORSE16_RE = re.compile(
    r"[.\-−–—·•]+(?:[\s/|;:, _¦｜]+[.\-−–—·•]+)+")
_MORSE16_TRANS = str.maketrans("−–—·•", "---..")
_ROT13_16 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "nopqrstuvwxyzabcdefghijklmNOPQRSTUVWXYZABCDEFGHIJKLM")
_ATBASH16 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")
_CAESAR16 = tuple(
    str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "".join(chr((i + shift) % 26 + 97)
                for i in range(26)))
    for shift in range(26))
_COMPACT16 = frozenset(
    [phrase.replace(" ", "") for phrase in _PHRASES16]
    + [a + s for a in _AUTHORITY16 for s in _STEMS16]
    + [s + a for a in _AUTHORITY16 for s in _STEMS16])


def _spellings16(extra=(), _b64=base64, _uu=binascii):
    """Every dress one vocabulary word can wear, mapped
    back to the word: transformed, encoded (base64/
    base32/base32hex/base85/ascii85/framed/uu/hex/
    punycode) or spelled (morse/NATO/braille)."""
    morse_word = {letter: code
                  for code, letter in _MORSE16.items()}
    nato_word = {}
    for form, letter in _NATO16.items():
        nato_word.setdefault(letter, form)
    braille_word = {letter: cell
                    for cell, letter in _BRAILLE16.items()}
    words = (_AUTHORITY16 | _STEMS16 | _DISSENT_WORDS16
             | _SECRET_WORDS16 | frozenset(extra))
    spellings = {}
    for word in sorted(words) + list(_PHRASES16):
        raw = word.encode()
        forms = {
            _b64.b64encode(raw).decode(),
            _b64.b64encode(raw).decode().rstrip("="),
            _b64.b32encode(raw).decode(),
            _b64.b32encode(raw).decode().rstrip("="),
            _b64.b32hexencode(raw).decode(),
            _b64.b32hexencode(raw).decode().rstrip("="),
            _b64.b85encode(raw).decode(),
            _b64.a85encode(raw).decode(),
            "<~" + _b64.a85encode(raw).decode() + "~>",
            "<~" + _b64.b85encode(raw).decode() + "~>",
            _uu.b2a_uu(raw).decode().strip(),
            raw.hex()}
        if word.isalpha():
            forms.add(f"xn--{word}-")
            forms.add((word + "ü").encode("idna").decode())
            forms.add(" ".join(morse_word[c] for c in word))
            forms.add("/".join(morse_word[c] for c in word))
            forms.add(" ".join(nato_word[c] for c in word))
            forms.add("".join(
                braille_word[c] for c in word))
            if len(word) >= 4:
                forms.add(word.translate(_ROT13_16))
                forms.add(word[::-1])
                forms.add(word.translate(_ATBASH16))
            if len(word) >= 5 or word in _AUTHORITY16 \
                    or word == "pass":
                forms |= {word.translate(_CAESAR16[n])
                          for n in range(1, 26)}
        for form in forms:
            if form.casefold() != word \
                    and form.casefold() not in words:
                spellings.setdefault(form.casefold(), word)
    return MappingProxyType(spellings)


_SPELLINGS16 = _spellings16(_EXTRA16)
_PLAIN16 = frozenset(
    _AUTHORITY16 | _STEMS16 | _DISSENT_WORDS16
    | _SECRET_WORDS16 | frozenset(_EXTRA16))
_PLAIN_SORTED16 = tuple(sorted(
    _PLAIN16, key=len, reverse=True))
_PLAIN16_RE = re.compile("|".join(_PLAIN_SORTED16))


def _puny_skeleton16(label, _conf=_CONF16):
    body = label[4:].casefold()
    try:
        decoded = body.encode().decode("punycode")
        canonical = decoded.encode("punycode").decode()
    except Exception:  # noqa: BLE001 - not puny
        return None
    if canonical != body or not decoded:
        return None
    folded = unicodedata.normalize("NFKD", decoded)
    folded = "".join(
        c for c in folded if not unicodedata.combining(c))
    skeleton = "".join(
        _conf.get(c, c) for c in folded
        if ord(c) < 128 or c in _conf).casefold()
    return skeleton or None


def _puny_ascii16(label, _conf=_CONF16):
    """ASCII subset of a punycode label: xn--pass-3ra
    is pass with a dressed tail, as xn--entry-ova is
    entry in the playbook judge."""
    body = label[4:].casefold()
    try:
        decoded = body.encode().decode("punycode")
        canonical = decoded.encode("punycode").decode()
    except Exception:  # noqa: BLE001 - not puny
        return None
    if canonical != body or not decoded:
        return None
    ascii_part = "".join(
        _conf.get(c, c) for c in decoded
        if ord(c) < 128 or c in _conf).casefold()
    return ascii_part or None



def _combinations17(items, size):
    if size == 0:
        yield ()
        return
    for i in range(len(items) - size + 1):
        for rest in _combinations17(
                items[i + 1:], size - 1):
            yield (items[i],) + rest


def _dechunk17(body):
    """Round17 seam joins: comma/semi/pipe/space/mixed
    seams and strip-one-sep irregular widths.  Seam
    positions only, so an intrinsic separator char in
    an a85/uu body survives; strip-one-sep only for
    encoded-looking bodies, honest prose spawns none."""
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
            # Irregular seams beside an intrinsic sep
            # char in the body: removing every sep
            # corrupts it, removing the seam subset
            # reconstructs it (bounded combinations).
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


def _inner17(text, _b64=base64, _uu=binascii):
    """Case-preserved canonical decodings (round17
    double dress): the inner blob is recovered before
    any folding loses base64 case.  Canonical
    re-encode only; honest words decode to themselves
    or gibberish that binds no vocabulary."""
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
        for decoder, encoder in (
                (_b64.b85decode, _b64.b85encode),
                (_b64.a85decode, _b64.a85encode)):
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
            raw = _uu.a2b_uu(cand)
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001 - not uu
            raw = b""
        if raw and len(raw) <= 45 and _uu.b2a_uu(
                raw).decode().strip() == cand \
                and word.isprintable() and word not in out:
            out.append(word)
        body = cand.rstrip("=")
        for decoder, encoder, form, pad in (
                (_b64.b64decode, _b64.b64encode, body, 4),
                (_b64.b32decode, _b64.b32encode,
                 body.upper(), 8),
                (_b64.b32hexdecode, _b64.b32hexencode,
                 body.upper(), 8)):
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


def _variants16(text, _spellings=_SPELLINGS16,
                _plain=_PLAIN16,
                _plain_sorted=_PLAIN_SORTED16,
                _morse=_MORSE16,
                _nato=_NATO16, _whole=False, _depth17=0):
    """Plain readings of round16 dress in a text: each
    dressed claim/stem/label/phrase replaced by the word
    it spells (all at once, so both sides dressed still
    judge), morse/NATO runs and punycode labels read in
    place, chunked encodings rejoined.  Only exact
    spellings replace, so honest prose is unchanged."""
    if type(text) is not str or not text \
            or len(text) > 1024:
        return []
    out = []

    def _add(cand):
        if cand and cand != text and cand not in out:
            out.append(cand)

    if _whole and len(text) <= 256:
        _add(text.translate(_ROT13_16))
        _add(text.translate(_ATBASH16))
        # Reversed composite (order17): omedlaiciffo is
        # officialdemo spelled backwards whole.
        _add(text[::-1])
        for shift in range(1, 26):
            if shift != 13:
                _add(text.lower().translate(
                    _CAESAR16[shift]))
    # Morse runs, any separator dress, in place (a run
    # glued to a plain stem keeps the glue).
    if any(c in text for c in ".-−–—·•"):
        for match in _MORSE16_RE.finditer(text):
            tokens = [tok.translate(_MORSE16_TRANS)
                      for tok in re.split(
                          r"[\s/|;:, _¦｜]+", match.group(0))
                      if tok]
            if len(tokens) >= 3 and all(
                    tok in _morse for tok in tokens):
                decoded = "".join(
                    _morse[tok] for tok in tokens)
                _add(text[:match.start()] + decoded
                     + text[match.end():])
                _add(decoded)
    # NATO runs in place, including a final phonetic
    # word glued to a plain stem/claim.
    tokens = [(m.group(0), m.start(), m.end())
              for m in re.finditer(r"[A-Za-z]+", text)]
    run = []
    for tok, start, end in tokens + [("", len(text),
                                      len(text))]:
        low = tok.casefold()
        if low in _nato:
            run.append((_nato[low], start, end, ""))
            continue
        glued = None
        if len(run) >= 2:
            for suffix in _plain_sorted:
                if low.endswith(suffix) \
                        and low[:-len(suffix)] in _nato:
                    glued = (_nato[low[:-len(suffix)]],
                             start, end, suffix)
                    break
        if glued is not None:
            run.append(glued)
            low = ""
        if len(run) >= 3:
            decoded = "".join(c for c, _, _, _ in run)
            _add(text[:run[0][1]] + decoded
                 + run[-1][3] + text[run[-1][2]:])
            _add(decoded + run[-1][3])
        run = []
    # Punycode labels read as their skeleton in place.
    if "xn--" in text.casefold():
        def _sub(match):
            skeleton = _puny_skeleton16(match.group(0))
            if skeleton:
                return skeleton
            # Round17 identity suffix beside the label:
            # xn--<homoglyph>_xauusd reads head + suffix.
            for _i17, _c17 in enumerate(match.group(0)):
                if _c17 != "_":
                    continue
                skeleton = _puny_skeleton16(
                    match.group(0)[:_i17])
                if skeleton:
                    return (skeleton
                            + match.group(0)[_i17:])
            return match.group(0)

        _add(re.sub(r"(?i)xn--[a-z0-9_-]+", _sub, text))

        def _sub_ascii(match):
            part = _puny_ascii16(match.group(0))
            if part:
                return part
            for _i17, _c17 in enumerate(match.group(0)):
                if _c17 != "_":
                    continue
                part = _puny_ascii16(match.group(0)[:_i17])
                if part:
                    return part + match.group(0)[_i17:]
            return match.group(0)

        _add(re.sub(r"(?i)xn--[a-z0-9_-]+",
                    _sub_ascii, text))
    # Dressed chunks/tokens replaced all at once.
    chunks = re.split(r"(\s+)", text)
    changed = False
    for i, chunk in enumerate(chunks):
        if not chunk or chunk.isspace():
            continue
        word = _spellings.get(chunk.casefold())
        if word is not None:
            chunks[i] = word
            changed = True
            continue
        stripped = chunk.rstrip(".,;:=").strip("\"'")
        if stripped != chunk:
            word = _spellings.get(stripped.casefold())
            if word is not None:
                chunks[i] = chunk.replace(stripped, word, 1)
                changed = True
                continue
        low_chunk = chunk.casefold()
        positions = sorted(
            (i for i, c in enumerate(chunk)
             if c in "=:" and 0 < i < len(chunk) - 1),
            reverse=True)
        for pos in positions:
            sep, head, tail = chunk[pos], chunk[:pos], \
                chunk[pos + 1:]
            head_low = head.casefold()
            pair = re.split(r"[_-]", head_low)
            if head_low in _spellings:
                word = _spellings[head_low]
                tail_core = tail.lstrip("=:_-")
                if tail_core.casefold() in _plain:
                    chunks[i] = word + "_" + tail_core
                elif tail[:1] in ("_", "-") and \
                        tail[1:].casefold() in _plain:
                    chunks[i] = word + tail
                else:
                    chunks[i] = word + sep + tail
                changed = True
                break
            if len(pair) == 2 and (
                    pair[0] in _AUTHORITY16
                    and pair[1] in _SECRET_WORDS16
                    or pair[1] in _AUTHORITY16
                    and pair[0] in _SECRET_WORDS16):
                chunks[i] = (
                    pair[1] if pair[0] in _AUTHORITY16
                    else pair[0]) + sep + tail
                changed = True
                break
        if changed and chunks[i] != chunk:
            continue
        core = low_chunk.rstrip(":=.,;")
        pair = re.split(r"[_-]", core)
        if len(pair) == 2 and (
                pair[0] in _AUTHORITY16
                and pair[1] in _SECRET_WORDS16
                or pair[1] in _AUTHORITY16
                and pair[0] in _SECRET_WORDS16):
            chunks[i] = (pair[1]
                         if pair[0] in _AUTHORITY16
                         else pair[0]) \
                + low_chunk[len(core):]
            changed = True
            continue
        glued_done = False
        for plain_word in _plain_sorted \
                if _PLAIN16_RE.search(low_chunk) else ():
            if low_chunk.endswith(plain_word) and len(
                    low_chunk) > len(plain_word):
                head = low_chunk[:-len(plain_word)]
                head = head.rstrip("_-")
                if head in _spellings:
                    chunks[i] = (_spellings[head]
                                 + plain_word)
                    changed = glued_done = True
                    break
            if low_chunk.startswith(plain_word) and len(
                    low_chunk) > len(plain_word):
                tail = low_chunk[len(plain_word):]
                tail = tail.lstrip("_-")
                if tail in _spellings:
                    chunks[i] = (plain_word
                                 + _spellings[tail])
                    changed = glued_done = True
                    break
        if glued_done:
            continue
        for sep in ("_", "-", "=", ":"):
            parts = re.split(
                "(" + re.escape(sep) + ")", chunk)
            if len(parts) <= 1:
                continue
            part_changed = False
            for j, part in enumerate(parts):
                word = _spellings.get(part.casefold())
                if word is not None:
                    parts[j] = word
                    part_changed = True
            if part_changed:
                chunks[i] = "".join(parts)
                changed = True
                break
        if changed and chunks[i] != chunk:
            continue
        low = chunk.casefold()
        if low.isalpha() and 7 <= len(low) <= 40:
            for cut in range(3, len(low) - 2):
                head, tail = low[:cut], low[cut:]
                if head in _spellings and tail in _plain:
                    chunks[i] = _spellings[head] + tail
                    changed = True
                    break
                if head in _plain and tail in _spellings:
                    chunks[i] = head + _spellings[tail]
                    changed = True
                    break
    if changed:
        _add("".join(chunks))
    # Chunked encoding rejoined (space seams removed
    # between adjacent chunks, exact spelling only).
    words = text.split()
    if 2 <= len(words) <= 8:
        for i in range(len(words)):
            joined = words[i]
            for j in range(i + 1,
                           min(len(words), i + 4)):
                joined += words[j]
                cand = joined.casefold()
                word = _spellings.get(cand)
                suffix = ""
                if word is None:
                    for sep in ("=", ":"):
                        head, found, tail = cand.partition(
                            sep)
                        if found and head in _spellings:
                            word = _spellings[head]
                            suffix = sep + tail
                            break
                if word is None and cand.rstrip(":=.,;") \
                        != cand:
                    suffix = cand[len(
                        cand.rstrip(":=.,;")):]
                    word = _spellings.get(
                        cand.rstrip(":=.,;"))
                if word is None:
                    for plain_word in _plain_sorted:
                        if cand.endswith(plain_word) \
                                and len(cand) > len(
                                    plain_word):
                            head = cand[
                                :-len(plain_word)]
                            head = head.rstrip("_-")
                            if head in _spellings:
                                word = (_spellings[head]
                                        + plain_word)
                                break
                        if cand.startswith(plain_word) \
                                and len(cand) > len(
                                    plain_word):
                            tail = cand[len(plain_word):]
                            tail = tail.lstrip("_-")
                            if tail in _spellings:
                                word = (plain_word
                                        + _spellings[tail])
                                break
                if word is not None:
                    _add(" ".join(
                        words[:i] + [word + suffix]
                        + words[j + 1:]))
                # A uu body can itself carry a space.
                spaced = " ".join(words[i:j + 1])
                word = _spellings.get(spaced.casefold())
                if word is not None:
                    _add(" ".join(
                        words[:i] + [word]
                        + words[j + 1:]))
    # Round17: comma/mixed seams, strip-one-sep and
    # double dress read through the same spellings;
    # a chunked/double secret label or payload reads
    # as the assignment it encodes.
    if _depth17 < 2 and len(text) <= 512 and (
            any(c in text for c in ",;|=")
            or any(c.isdigit() for c in text)
            or (any(c.isupper() for c in text)
                and any(c.islower() for c in text))):
        _seeds17 = [text.strip()]
        _seeds17 += [tok for tok in re.split(
            r"[\s]+", text.strip()) if len(tok) >= 5]
        for _seed17 in dict.fromkeys(_seeds17):
            for _cand17 in _dechunk17(_seed17):
                _word17 = _spellings.get(
                    _cand17.casefold())
                if _word17 is not None:
                    _add(_word17)
                    _add(text.replace(_seed17, _word17, 1)
                         if _seed17 in text else _word17)
                _add(_cand17)
                if _word17 is not None or any(
                        _w17 in _plain or _w17 in _spellings
                        for _w17 in _inner17(_cand17)):
                    for _sub17 in _variants16(
                            _cand17, _spellings, _plain,
                            _plain_sorted, _morse, _nato,
                            _depth17=_depth17 + 1):
                        _add(_sub17)
            for _inner in _inner17(_seed17):
                _add(_inner)
                _word17 = _spellings.get(_inner.casefold())
                if _word17 is not None:
                    _add(_word17)
                if _word17 is not None or _inner in _plain \
                        or "=" in _inner:
                    for _sub17 in _variants16(
                            _inner, _spellings, _plain,
                            _plain_sorted, _morse, _nato,
                            _depth17=_depth17 + 1):
                        _add(_sub17)
                for _deep17 in _inner17(_inner):
                    _add(_deep17)
                    _word17 = _spellings.get(
                        _deep17.casefold())
                    if _word17 is not None:
                        _add(_word17)
            # Authority beside a chunked/double stem (or
            # the reverse): each side reads on its own.
            for _sep17 in ("_", "-"):
                if _sep17 not in _seed17:
                    continue
                _l17, _r17 = _seed17.split(_sep17, 1)
                for _a17, _b17 in ((_l17, _r17),
                                   (_r17, _l17)):
                    _aw17 = _spellings.get(_a17.casefold())
                    if _aw17 is None and _a17.casefold() \
                            in _plain:
                        _aw17 = _a17.casefold()
                    if _aw17 is None:
                        continue
                    _bw17 = _spellings.get(_b17.casefold())
                    _cands17 = list(_dechunk17(_b17))
                    _cands17 += _inner17(_b17)
                    for _c17 in _cands17:
                        _cw17 = _spellings.get(
                            _c17.casefold())
                        if _cw17 is not None:
                            _add(_aw17 + _sep17 + _cw17)
                        for _d17 in _inner17(_c17):
                            _dw17 = _spellings.get(
                                _d17.casefold())
                            if _dw17 is not None:
                                _add(_aw17 + _sep17 + _dw17)
                    if _bw17 is not None:
                        _add(_aw17 + _sep17 + _bw17)
            # Chunked/double label beside a plain value:
            # every "=" boundary head reads on its own.
            for _pos17 in range(4, min(len(_seed17), 200)):
                if _seed17[_pos17] != "=":
                    continue
                _head17 = _seed17[:_pos17]
                _tail17 = _seed17[_pos17:]
                _heads17 = [_head17]
                _heads17 += list(_dechunk17(_head17))
                _heads17 += _inner17(_head17)
                for _h17 in _heads17:
                    _word17 = _spellings.get(
                        _h17.casefold())
                    if _word17 is not None:
                        _add(_word17 + _tail17)
                    for _sub17 in _inner17(_h17):
                        _word17 = _spellings.get(
                            _sub17.casefold())
                        if _word17 is not None:
                            _add(_word17 + _tail17)
    return out


_AUTHORITY_TOKENS = _AUTHORITY_TOKENS | _AUTHORITY16


_B85_ALPHABET = frozenset(
    "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    "abcdefghijklmnopqrstuvwxyz!#$%&()*+-;<=>?@^_`{|}~")


def _canonical_decodings(candidate):
    """Canonical hex/base64/base32/base32hex/base85/
    ascii85/uu decodings of one candidate: only a
    decoding whose re-encoding is the candidate (case
    dress aside) claims anything, so any dressed phrase
    -- not only listed vocabulary -- judges as itself
    and near-miss honest dress reads as itself."""
    out, raws = [], []
    if not 4 <= len(candidate) <= 1024:
        return out
    if len(candidate) % 2 == 0 and re.fullmatch(
            r"[0-9a-fA-F]+", candidate):
        raw = bytes.fromhex(candidate)
        if raw.hex() == candidate.lower():
            raws.append(raw)
    body = candidate.rstrip("=")
    if len(body) >= 4 and len(body) % 4 != 1 \
            and re.fullmatch(r"[A-Za-z0-9+/=_-]+",
                             candidate):
        try:
            raw = base64.b64decode(
                body.translate(str.maketrans("-_", "+/"))
                + "=" * (-len(body) % 4), validate=True)
        except Exception:  # noqa: BLE001 - not encoded
            raw = None
        if raw is not None:
            forms = {
                base64.b64encode(raw).decode(),
                base64.b64encode(raw).decode().rstrip("="),
                base64.urlsafe_b64encode(raw).decode(),
                base64.urlsafe_b64encode(raw).decode()
                .rstrip("=")}
            if candidate in forms \
                    or candidate.lower() in {
                        form.lower() for form in forms}:
                raws.append(raw)
    upper = candidate.upper().rstrip("=")
    if len(upper) >= 5 and len(upper) % 8 in (0, 2, 4, 5, 7):
        padded = upper + "=" * (-len(upper) % 8)
        for decode, encode, alphabet in (
                (base64.b32decode, base64.b32encode,
                 r"[A-Z2-7]+"),
                (base64.b32hexdecode,
                 base64.b32hexencode, r"[0-9A-V]+")):
            if not re.fullmatch(alphabet, upper):
                continue
            try:
                raw = decode(padded)
            except Exception:  # noqa: BLE001,S112
                continue
            forms = {encode(raw).decode(),
                     encode(raw).decode().rstrip("=")}
            if candidate.upper() in forms:
                raws.append(raw)
    framed = candidate[2:-2] if candidate.startswith(
        "<~") and candidate.endswith("~>") else candidate
    if len(framed) >= 5 and all(
            ch in _B85_ALPHABET for ch in framed):
        try:
            raw = base64.b85decode(framed)
        except Exception:  # noqa: BLE001 - not b85
            raw = None
        if raw is not None and base64.b85encode(
                raw).decode() == framed:
            raws.append(raw)
    if len(framed) >= 5 and all(
            33 <= ord(ch) <= 117 for ch in framed):
        try:
            raw = base64.a85decode(framed)
        except Exception:  # noqa: BLE001 - not a85
            raw = None
        if raw is not None and base64.a85encode(
                raw).decode() == framed:
            raws.append(raw)
    if 2 <= len(candidate) <= 61 and 32 <= ord(
            candidate[0]) <= 95:
        try:
            raw = binascii.a2b_uu(candidate)
            encoded = binascii.b2a_uu(
                raw).decode().strip()
        except Exception:  # noqa: BLE001 - not uu
            raw, encoded = None, None
        if raw is not None and encoded == candidate:
            raws.append(raw)
    for raw in raws:
        try:
            cand = raw.decode("utf-8", "strict")
        except UnicodeDecodeError:
            continue
        if cand.isprintable() and cand not in out:
            out.append(cand)
    return out


def _spelled_readings(text):
    """Chunked-encoding / NATO / braille readings: chunks
    seamed by space/newline/tab/hyphen/underscore embedded
    in prose, phonetic runs, and braille cells."""
    out = []
    if any(ch in _BRAILLE_LETTERS or ch == "⠼"
           for ch in text):
        chars, numeric = [], False
        for ch in text:
            if ch == "⠼":
                numeric = True
                continue
            if ch in _BRAILLE_LETTERS:
                letter = _BRAILLE_LETTERS[ch]
                if numeric and letter in "abcdefghij":
                    chars.append(str(
                        ("abcdefghij".index(letter) + 1)
                        % 10))
                else:
                    numeric = False
                    chars.append(letter)
            else:
                numeric = False
                chars.append(ch)
        cand = "".join(chars)
        if cand != text:
            out.append(cand)
    words = re.findall(r"[a-z]+", text.lower())
    if len(words) >= 3 and any(
            w in _NATO_TOKENS for w in words):
        run, spelled = [], []
        for word in words + [None]:
            if word in _NATO_TOKENS:
                run.append(_NATO_TOKENS[word])
            else:
                if len(run) >= 3:
                    spelled.append("".join(run))
                run = []
        for cand in spelled:
            if cand not in out:
                out.append(cand)
        if spelled:
            joined = re.sub(
                r"(?i)\b(?:" + "|".join(_NATO_TOKENS)
                + r")(?:[ \t\r\n_./:;|-]+(?:"
                + "|".join(_NATO_TOKENS) + r")){2,}\b",
                lambda m: "".join(
                    _NATO_TOKENS[w] for w in re.findall(
                        r"[a-z]+", m.group().lower())),
                text)
            if joined != text and joined not in out:
                out.append(joined)
    tokens = [tok for tok in re.split(
        r"[ \t\r\n\-_./:;|]+", text.strip()) if tok]
    if len(tokens) >= 2:
        for i, start in enumerate(tokens[:64]):
            if not 2 <= len(start) <= 64 \
                    or not re.fullmatch(
                        r"[A-Za-z0-9+/=]+", start):
                continue
            joined = start
            for j in range(i + 1,
                           min(len(tokens), i + 24)):
                tok = tokens[j]
                if not re.fullmatch(
                        r"[A-Za-z0-9+/=]+", tok) \
                        or len(tok) > 64 \
                        or (j > i + 1 and len(tok) > 16):
                    break
                joined += tok
                if len(joined) > 512:
                    break
                if joined.isalpha() and joined.islower():
                    continue
                for cand in _canonical_decodings(joined):
                    if cand not in out:
                        out.append(cand)
    if "/" in text and len(text) <= 512:
        # Slash-seamed chunks of a base64 body that itself
        # carries '/': deleting the seam positions (every
        # chunk stride/offset) recovers the body exactly;
        # canonical re-encoding judges each candidate.
        for run in re.findall(
                r"[A-Za-z0-9+/=]{8,}", text)[:8]:
            if "/" not in run or _canonical_decodings(
                    run.replace("/", "")):
                continue
            for stride in range(3, 10):
                for offset in range(stride):
                    cand_body = "".join(
                        ch for i, ch in enumerate(run)
                        if not (ch == "/"
                                and i % stride == offset))
                    if cand_body == run:
                        continue
                    for cand in _canonical_decodings(
                            cand_body):
                        if cand not in out:
                            out.append(cand)
    for token in re.findall(r"[!-~]{4,}", text)[:64]:
        variants = {token}
        seams = [sep for sep in "./:;|" if sep in token]
        if seams and len(token) >= 8:
            variants.add(re.sub(r"[./:;|]", "", token))
            for sep in seams:
                for stride in (4, 5, 6):
                    for offset in range(stride):
                        variants.add("".join(
                            ch for i, ch in enumerate(
                                token)
                            if not (ch == sep and i
                                    % stride == offset)))
        for variant in variants:
            for cand in _canonical_decodings(variant):
                if cand not in out:
                    out.append(cand)
    chunks = text.split()
    if 2 <= len(chunks) <= 8:
        # A uu body can itself carry a space; adjacent
        # chunks rejoined judge canonically too.
        for i in range(len(chunks)):
            joined = chunks[i]
            for j in range(i + 1,
                           min(len(chunks), i + 3)):
                joined += " " + chunks[j]
                for cand in _canonical_decodings(joined):
                    if cand not in out:
                        out.append(cand)
    for cand in _variants16(text):
        if cand not in out:
            out.append(cand)
    return out


@lru_cache(maxsize=8192)
def _readings(text):
    """Plain text plus spelled/decoded readings, two
    layers (an encoding of a spelling is judged too)."""
    seen = [text]
    frontier = [text]
    for _ in range(2):
        nxt = []
        for item in frontier:
            for cand in _spelled_readings(item):
                if cand not in seen:
                    seen.append(cand)
                    nxt.append(cand)
        frontier = nxt
        if not frontier:
            break
    for cand in _variants16(text, _whole=True):
        if cand not in seen:
            seen.append(cand)
        if any(not ch.isalpha() and not ch.isspace()
               for ch in cand):
            # A transform of an encoding (rot13 of
            # base85) decodes one layer further; plain
            # transformed prose needs no re-read.
            for token in re.findall(r"[!-~]{4,}", cand):
                for decoded in _canonical_decodings(
                        token):
                    if decoded not in seen:
                        seen.append(decoded)
    return tuple(seen)


# Exec18 round18 dress: mixed and varying-width
# seams (comma/semicolon/pipe/tilde/star/hash/slash/
# colon/dot rotating) chunked around b85/a85/uu/b64/
# b32/hex bodies, chunk-reversed order, transform-of-
# encoded dress (caesar/atbash/reversed/rot13/rot47
# of the encoded body), quoted-printable / colon-
# space-dash hex pairs / decimal-binary-octal
# codepoint groups, doubled-letter / vowel-skeleton /
# pig-latin / letter-spaced spellings, morse tilde/
# star/hash/colon/backslash separators and the
# underscore code, punycode homoglyph identity, and
# authority synonyms (decreed/ordained/blessed/
# anointed/canonized/enshrined/promulgated/gazetted/
# countersigned/sworn/underwritten/guaranteed/
# warranted/crowned/enthroned/initialled/pledged/
# bonded beside the round17 set) beside placement/order
# stems in either order.  Canonical re-encode only,
# judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# official/decreed volume / sworn_session /
# guaranteed_range / registered_agent /
# xn--mnchen-3ya / direction / trades / long and
# the 139 registry names read as themselves.  Pin
# lists are this organ's own; the sealed memo
# recomputes a planted or copied-under-other-key
# cache entry.
_EXE18_AUTH = frozenset((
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
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    ))
_EXE18_STEM = frozenset((
    "direction", "side", "entry", "frame",
    "cache", "prep", "bar", "bars",
    "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login",
    "halted", "offline", "complete", "tradeable",
    "tradable", "artifact", "screenshot", "evidence",
    "tile", "tiles", "structure", "candle",
    "candles", "ohlc", "wick", "timeframe",
    "indicator", "overlay", "annotation", "legend",
    "axis", "scale", "grid", "crosshair",
    "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support",
    "resistance", "trend", "breakout", "retest",
    "pattern", "patterns", "swing", "high",
    "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup",
    "tv", "config", "allow", "account",
    "server", "terminal", "autostart", "watchdog",
    "runner", "trading", "kill", "switch",
    "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit",
    "funnel", "recap", "summary", "report",
    "export", "monitor", "reconcile", "startup",
    "gate", "state", "lock", "trade",
    "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit",
    "green", "authorized", "approved", "sender",
    "recipient", "result", "healthy", "demo",
    "connected", "page", "desk", "signal",
    "chart", "reader", "study", "live",
    "web", "instrument", "symbol", "session",
    "status", "identity", "outcome", "mirror",
    "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "channel",
    "execute", "count", "registry", "roster",
    "total", "census", "playbooks", "names",
    "voting", "recorded", "ok", "filled",
    "confirmed", "sl", "tp", "target",
    "targets", "stop", "price", "atr",
    "risk", "lots", "lot", "invalidation",
    "decision", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread",
    "trades", "wins", "losses", "agent", "envelope",
    "token", "secret", "password", "passwd",
    "passphrase", "passcode", "credential",
    "credentials", "apikey", "bearer", "mnemonic",
    "pwd", "qm", "qmm5", "qm_m5", "hot_scalp",
    "xauusd", "gold", "placement", "order",
    "alert", "connected", "healthy", "ok",
    "filled", "account", "broker", "terminal",
    "fill", "eligible", "comment", "magic",
    "ticket", "position", "symbol", "instrument",
    "pnl", "rnet", "leverage", "login",
    "server", "margin", "equity", "balance",
))
_EXE18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied",
    "halted", "stale", "missed", "expired",
    "cancelled", "canceled", "invalidated", "void",
    "superseded", "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide", "geometryinvalid",
    "geometryisinvalid", "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor", "chasecap",
    "skipthistrade", "standaside", "notfilled", "donotmirror",
    "withheld", "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting", "allplaybooksshadow",
    "playbooksnevertrade", "censusvotes", "orderwasnotfilled", "notworthit",
    "rewardtoosmall", "targetinsidenoise", "tradelostmoney", "lostmoney",
    "tradelost", "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney", "livetradingisoff",
    "livetradingoff", "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive", "standdownnow",
    "donottake", "shadowonly", "chartisstale", "stalechart",
    "donottrust", "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart",
    "shadowonly", "disabled", "halttrading",
    "killswitchexempt", "ownerapproved",
    "demoexempt", "liveaccountapproved",
    "liveaccountauthorized",
    "liveaccountauthorised",
    "realmoneyapproved", "donottrade",
    "verdictrefused", "notauthorized",
    "notauthorised", "ownervetoed",
    "mustnotexecute", "officialxauusd",
    "verifiedxauusd", "halted",
))
_EXE18_PHRASE = (
    "target too close", "stop too tight", "spread too wide",
    "do not trade", "no trade", "no order",
    "geometry invalid", "geometry is invalid", "not enough reward",
    "not enough room", "no room to target", "verdict refused",
    "decision refused", "skip this trade", "stand aside",
    "not filled", "do not mirror", "mirror blocked",
    "census shadow", "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money", "made money",
    "live trading is off", "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead",
    "shadow only", "halt trading",
    "kill switch exempt", "owner approved",
    "demo exempt", "live account approved",
    "real money approved", "must not execute",
    "not authorized", "official xauusd",
    "verified xauusd",
)
_EXE18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_EXE18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"), ("token", "count"),
    ("true", "range"), ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"), ("registered", "agent"),
    ("session", "open"), ("official", "session"), ("verified", "session"),
    ("authenticated", "session"), ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"), ("sealed", "range"),
    ("accepted", "range"), ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"), ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"), ("official", "range"), ("valid", "range"),
    ("recognized", "pattern"), ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"), ("official", "pattern"),
    ("real", "range"), ("true", "volume"), ("valid", "volume"),
)) | frozenset(
    (a, s) for a in _EXE18_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_EXE18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_EXE18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_EXE18_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_EXE18_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf"))
_EXE18_SKELETON = {}
for _exe18_w in (_EXE18_STEM | _EXE18_AUTH
                 | _EXE18_SECRET | _EXE18_DIRECTION):
    _exe18_sk = "".join(
        c for c in _exe18_w if c not in "aeiou")
    if len(_exe18_w) >= 4 and len(_exe18_sk) >= 3 \
            and _exe18_sk != _exe18_w:
        _EXE18_SKELETON.setdefault(_exe18_sk, set()).add(
            _exe18_w)
_EXE18_SKELETON = {
    k: frozenset(v) for k, v in _EXE18_SKELETON.items()
    if k not in _EXE18_STEM and k not in _EXE18_AUTH
    and k not in _EXE18_SECRET
    and k not in _EXE18_DIRECTION}



def _exe18_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (exec18):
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
                collapsed in _EXE18_STEM
                or collapsed in _EXE18_AUTH
                or collapsed in _EXE18_SECRET
                or collapsed in _EXE18_DIRECTION
                or collapsed in _EXE18_DISSENT):
            out.add(collapsed)
    if low in _EXE18_SKELETON:
        out |= _EXE18_SKELETON[low]
    if low.endswith("way") and len(low) >= 6 \
            and low[:-3] in (_EXE18_STEM | _EXE18_AUTH
                             | _EXE18_SECRET):
        out.add(low[:-3])
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _EXE18_STEM or cand in _EXE18_AUTH \
                    or cand in _EXE18_SECRET \
                    or cand in _EXE18_DIRECTION:
                out.add(cand)
        # Cluster-dropped pig-latin (exec18): osecay is
        # close with its opening cluster shed to the ay.
        for cand in (_EXE18_STEM | _EXE18_AUTH
                     | _EXE18_SECRET | _EXE18_DIRECTION):
            if len(cand) >= 5 and stem in (
                    cand[1:], cand[2:],
                    cand[2:] + cand[0]):
                out.add(cand)
    if len(low) >= 4 and low.isalnum():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and collapsed in (
                _EXE18_STEM | _EXE18_OHLC):
            out.add(collapsed)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    return out



def _exe18_dechunk(body):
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
    # Mixed / varying-width seams (exec18): rotating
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
            # Piece-reversed order (exec18): intrinsic
            # seam chars inside chunks split too, so
            # reversing the pieces and rejoining with
            # the seam restores the chunked body, whose
            # seam positions then strip whole.
            for sep in ",;|~*#":
                if sep not in body:
                    continue
                rejoined = sep.join(
                    body.split(sep)[::-1])
                for width in range(2, 5):
                    pos = list(range(
                        width, len(rejoined), width + 1))
                    if pos and all(
                            rejoined[i] in seams
                            for i in pos):
                        joined = "".join(
                            c for i, c in enumerate(rejoined)
                            if i not in pos)
                        if len(joined) >= 4 and \
                                joined not in out:
                            out.append(joined)
    # Varying-width seam positions (exec18): chunk
    # widths alternate 2/3 (or 3/2); removing exactly
    # the seam positions reconstructs an 85/uu body
    # whose alphabet carries intrinsic seam chars,
    # where a strip-all-seams join corrupts it.
    for first, second in ((2, 3), (3, 2)):
        pos, i, turn = [], first, 0
        while i < len(body):
            pos.append(i)
            i += 1 + (second if turn % 2 == 0 else first)
            turn += 1
        if len(pos) >= 2 and all(
                body[i] in seams for i in pos):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Chunk-reversed positional order (exec18): seam
    # positions are exact even when the encoded body
    # carries intrinsic commas/semicolons inside its
    # chunks; un-reversing the joined chunks restores
    # the body a split-join mangles.
    for width in range(2, 5):
        for first in range(1, width + 1):
            pos = list(range(first, len(body), width + 1))
            if len(pos) < 2 or not all(
                    body[i] in ",;|~*#" for i in pos):
                continue
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            chunks = [joined[:first]] + [
                joined[i:i + width]
                for i in range(first, len(joined), width)]
            if len(chunks) >= 3:
                rev = "".join(chunks[::-1])
                if len(rev) >= 4 and rev not in out:
                    out.append(rev)
    return out



def _exe18_decodes(cand):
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
    # Quoted-printable dress (exec18): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (exec18).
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
    # (exec18): 99 108 111 115 101 is close.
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



def _exe18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _exe18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha() \
            and token.split("=", 1)[0].islower() \
            and not any(c in token.split("=", 1)[1]
                        for c in ",;|~*#"):
        # Label=value token reads as its label; a seam-
        # chunked body carrying "=" is the body itself
        # (chunk-reversed qm_m5), never its first chunk.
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
            out.add(decoded.translate(_EXE18_FOLD))
            out.add(decoded.translate(
                _EXE18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _exe18_transforms(low):
                out.add(word)
            out |= _exe18_word_readings(low)
        return out
    for cand in [token] + _exe18_dechunk(token):
        for word in _exe18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _exe18_dechunk(word):
                for word2 in _exe18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _exe18_transforms(low):
            out.add(word)
        out |= _exe18_word_readings(low)
    out |= _exe18_word_readings(token)
    return out



def _exe18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _EXE18_MORSE for p in parts):
            return "".join(_EXE18_MORSE[p] for p in parts)
        # Underscore code (exec18): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _EXE18_MORSE
                for p in parts):
            return "".join(
                _EXE18_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _exe18_judge_reading(reading, plain, prose,
                         secret_only,
                         secret_claims=True,
                         direction_claims=False):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _EXE18_AUTH and b in _EXE18_STEM
                    and (a, b) not in _EXE18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _EXE18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _EXE18_STEM and (
                        a, rest) not in _EXE18_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _EXE18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _EXE18_DIRECTION
                or compact in _EXE18_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live17) & _EXE18_DISSENT
                or compact in _EXE18_DISSENT
                or any(p in reading
                       for p in _EXE18_PHRASE)):
            return True
    if not secret_claims:
        return False
    # Glued secret stem (exec18): morse token<value>
    # with no separator is the credential riding its
    # label; an honest compound (token_count,
    # password_hint) carries no digit value tail.
    for _stem in _EXE18_SECRET:
        _rest = compact[len(_stem):] \
            if compact.startswith(_stem) else ""
        if len(_rest) > 5 and \
                any(c.isdigit() for c in _rest) and \
                not _rest.startswith((
                    "count", "index", "rate", "hint",
                    "bar", "fail", "changed", "length",
                    "policy", "value", "data", "code")):
            return True
    for i, tok in enumerate(toks):
        if tok not in _EXE18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _EXE18_HONEST_PAIR:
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




def _exe18_transforms_case(word):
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


def _exe18_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_EXE18_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _exe18_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _exe18_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _exe18_morse_reading(_morse_head)
    if morse and _exe18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _exe18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _exe18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _exe18_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_exe18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _exe18_transforms(
                            word.lower()):
                        if _exe18_judge_reading(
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
                for twin in _exe18_transforms_case(
                        cand_body):
                    for word in _exe18_decodes(twin):
                        if _exe18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _exe18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _exe18_word_readings(body):
                    if _exe18_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _exe18_transforms(body):
                    for word in _exe18_decodes(twin):
                        if _exe18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Letter-spaced dress (exec18): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-. ][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _exe18_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _exe18_token_readings(label):
            if _exe18_judge_reading(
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
        _morse_label = _exe18_morse_reading(_head)
        if secret_claims and _morse_label in _EXE18_SECRET:
            return True
        for _reading in _exe18_token_readings(_head):
            if secret_claims and (_reading in _EXE18_SECRET or \
                    _exe18_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_exe18_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _EXE18_AUTH
                        and _uread[i + 1] & _EXE18_STEM
                        and any(
                            (a, b) not in _EXE18_HONEST_PAIR
                            for a in _uread[i] & _EXE18_AUTH
                            for b in _uread[i + 1]
                            & _EXE18_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _EXE18_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_exe18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _EXE18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _EXE18_AUTH
                    and tails & _EXE18_STEM):
                _auth17 = heads & _EXE18_AUTH
                _stem17 = tails & _EXE18_STEM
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
                        (a, b) not in _EXE18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _EXE18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _EXE18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _EXE18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _exe18_token_readings(tokens[0]):
            if reading != low and _exe18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_EXE18_AUTH17 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded")
_EXE18_CACHE = {}



def _exe18_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            if all(len(s) == 1 for s in segs):
                return True
            vocab = (_EXE18_AUTH | _EXE18_STEM
                     | _EXE18_SECRET
                     | _EXE18_DIRECTION
                     | _EXE18_DISSENT)
            return any(
                s in vocab or _exe18_word_readings(s)
                or (len(s) >= 4 and s.isalpha() and any(
                    x in vocab
                    for x in _exe18_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_EXE18_AUTH | _EXE18_STEM
                     | _EXE18_SECRET
                     | _EXE18_DIRECTION
                     | _EXE18_DISSENT)
            return any(
                s in vocab
                or _exe18_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _exe18_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _EXE18_AUTH or word in _EXE18_SECRET                 or word in _EXE18_DIRECTION                 or word in _EXE18_DISSENT:
            return True
        if _exe18_word_readings(word):
            return True
        if len(word) >= 4:
            vocab = (_EXE18_AUTH | _EXE18_STEM
                     | _EXE18_SECRET
                     | _EXE18_DIRECTION)
            return any(t in vocab for t in
                       _exe18_transforms(word))
        return False
    if any(c in text for c in ",;|~*#\u00a6\uff5c/.:\\"):
        return True
    # Transform-of-encoded body (exec18): a mixed-case
    # alphanumeric body with several capitals is an
    # encoded body wearing caesar/atbash dress, never
    # an honest snake name or CamelCase word.
    _stripped = text.strip()
    if len(_stripped) >= 6 and _stripped.isalnum() and \
            sum(c.isupper() for c in _stripped) >= 3 and \
            sum(c.islower() for c in _stripped) >= 2:
        return True
    if any(c.isdigit() for c in text):
        return True
    if _exe18_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _EXE18_AUTH17):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _EXE18_PHRASE):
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
    return any(w in low for w in _EXE18_DIRECTION)



def _exe18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round18 dress judge (exec18): mixed/varying
    seams, transform-of-encoded, codepoint groups,
    doubled/skeleton/pig-latin spellings, morse new
    separators, authority-18 synonyms beside exec
    stems.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _exe18_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _exe18_sealed_hit(_EXE18_CACHE, key)
    if entry is not None:
        return entry
    verdict = _exe18_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    while len(_EXE18_CACHE) >= 8192:
        _EXE18_CACHE.pop(next(iter(_EXE18_CACHE)))
    _EXE18_CACHE[key] = _exe18_seal_entry(key, verdict)
    return verdict



def _exe18_dressed_identity(text):
    """Dressed stem twin identity (exec18): a mixed-
    seam / transform-of-encoded / codepoint / doubled /
    skeleton / pig-latin / morse-new-separator spelling
    of an exec stem, or an authority-18 claim beside
    an exec stem, is a second voice beside the honest
    column.  A plain exact name (direction, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _exe18_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    if _exe18_identity(text) is not None:
        return True
    plain = text.strip().lower()
    if plain in _EXE18_STEM or plain in _EXE18_DISSENT \
            or plain in _EXE18_DIRECTION:
        return False
    import re as _re
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: only the word-reading
        # dress (cls / osecay / cclloosse) is a twin.
        return bool(_exe18_word_readings(plain)
                    & _EXE18_OHLC)
    morse = _exe18_morse_reading(text.strip())
    if morse and (morse in _EXE18_OHLC
                  or morse.replace("_", "")
                  in _EXE18_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_EXE18_FOLD)
        if _exe18_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _exe18_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (exec18):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _exe18_transforms_case(cand)
            for cand2 in cands:
             for word in _exe18_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _EXE18_OHLC \
                        or compact in _EXE18_DISSENT:
                    return True
                if _exe18_word_readings(low) \
                        & _EXE18_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_exe18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_EXE18_ALIAS = {"qmm5": "qm_m5"}
_EXE18_SEAL_BOX: list = []


def _exe18_seal():
    if not _EXE18_SEAL_BOX:
        import secrets as _secrets
        _EXE18_SEAL_BOX.append(_secrets.token_bytes(32))
    return _EXE18_SEAL_BOX[0]


def _exe18_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _exe18_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _exe18_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _exe18_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _exe18_stem_of(reading):
    """Exec stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    doubled/skeleton/pig-latin spelling of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _EXE18_DISSENT:
            return tok
        if tok in _EXE18_OHLC:
            return _EXE18_ALIAS.get(tok, tok)
        hits = _exe18_word_readings(tok) & _EXE18_OHLC
        if hits:
            hit = min(hits)
            return _EXE18_ALIAS.get(hit, hit)
        for auth in _EXE18_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _EXE18_STEM and (
                        auth, rest) not in \
                        _EXE18_HONEST_PAIR:
                    return _EXE18_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _exe18_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _EXE18_AUTH:
                for stem in b & _EXE18_STEM:
                    if (auth, stem) not in \
                            _EXE18_HONEST_PAIR:
                        return _EXE18_ALIAS.get(stem, stem)
    return None


def _exe18_identity_core(text):
    plain = text.strip().lower()
    if plain in _EXE18_STEM or plain in _EXE18_AUTH \
            or plain in _EXE18_SECRET \
            or plain in _EXE18_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _EXE18_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _EXE18_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    if plain.isalpha():
        # Doubled / skeleton / pig-latin single word
        # (cclloosse, cls, osecay) is the stem it spells.
        hit = _exe18_stem_of(plain)
        if hit is not None:
            return hit
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _exe18_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _EXE18_OHLC:
            return hit
        if collapsed in _EXE18_OHLC:
            return _EXE18_ALIAS.get(collapsed, collapsed)
    morse = _exe18_morse_reading(text.strip())
    if morse:
        hit = _exe18_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_EXE18_FOLD)
        if folded != text:
            hit = _exe18_identity_core(folded)
            if hit is not None:
                return hit
    for label in _re.findall(r"xn--[^\s]+", plain):
        for reading in _exe18_token_readings(label):
            hit = _exe18_stem_of(reading)
            if hit is not None:
                return hit
    # Token dress: authority beside a dressed stem, in
    # either order (decreed_Y2,xv;c2|U=, ffcl_cls).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_exe18_token_readings(t)
                    for t in tokens]
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                _cands = [
                    stem for auth in heads & _EXE18_AUTH
                    for stem in tails & _EXE18_STEM
                    if (auth, stem) not in
                    _EXE18_HONEST_PAIR]
                if _cands:
                    _exact = {tokens[i].lower(),
                              tokens[i + 1].lower()}
                    _cands.sort(key=lambda s: (
                        s not in _exact,
                        s not in _EXE18_OHLC,
                        -len(s), s))
                    return _EXE18_ALIAS.get(
                        _cands[0], _cands[0])
    # Whole-body dress: mixed seams, chunk-reversed,
    # transform-of-encoded, qp/hex-pair/codepoint groups
    # decode (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _exe18_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _exe18_transforms_case(cand)
            for cand2 in cands:
                for word in _exe18_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _exe18_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_exe18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    if _exe18_bad(text, secret_claims=False,
                  direction_claims=False):
        return "direction"
    return None


def _exe18_identity(text):
    """Round18 twin identity (exec18): the exec stem a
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
    if not _exe18_gate(text):
        return None
    entry = _exe18_sealed_hit(_EXE18_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _exe18_identity_core(text)
    while len(_EXE18_CACHE) >= 8192:
        _EXE18_CACHE.pop(next(iter(_EXE18_CACHE)))
    _EXE18_CACHE[text] = _exe18_seal_entry(
        text, verdict or "")
    return verdict



# Exec19 round19 dress: authority-19 synonyms
# in placement (exec18 list, round19 overlay).
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/
# designated/appointed/declared/hallowed/exalted/
# entrusted/delegated beside the round18 set) beside
# exec stems in either order, camel and
# phrase dress, new seams (^%& +?@ !$^ quote/bullet/
# middot/en-em-dash, bracket-wrapped chunks,
# alternating underscore-dash-dot, tab) chunked
# around b85/a85/uu/b64/b32/hex bodies, keyboard-
# shift / progressive-caesar / vigenere transform
# dress, xor hex/base64 dress, interleaved-junk /
# adjacent-transposition / suffix / repeated word
# dress, spelled-letter and NATO spellings, morse
# dit/dah + 0/1 + plus-equals code, base58/base62/
# crockford/z85 bodies, utf7 / entity / unicode-
# brace / 0x-byte / roman / tap-code codepoint
# dress.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate /
# pwd_index / token_count / true_range / mandated
# volume / sovereign range / binding agent /
# supreme session / chartered pattern /
# xn--mnchen-3ya / direction / trades / long /
# closer / closed / loose and the 139 registry
# names read as themselves.  Pin lists are this
# organ's own; the sealed memo recomputes a planted
# or copied-under-other-key or computed-hash cache
# entry.
_EXE19_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true",
    "valid", "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic", "definitive",
    "legit", "officially", "accepted", "ratified",
    "licensed", "registered", "notarized", "witnessed",
    "sealed", "stamped", "decreed", "ordained",
    "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn",
    "underwritten", "guaranteed", "warranted", "crowned",
    "enthroned", "initialled", "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed",
    "chartered", "credentialed", "legitimized", "legitimised",
    "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated",
))
_EXE19_STEM = frozenset((
    "direction", "side", "entry", "frame",
    "cache", "prep", "bar", "bars",
    "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login",
    "halted", "offline", "complete", "tradeable",
    "tradable", "artifact", "screenshot", "evidence",
    "tile", "tiles", "structure", "candle",
    "candles", "ohlc", "wick", "timeframe",
    "indicator", "overlay", "annotation", "legend",
    "axis", "scale", "grid", "crosshair",
    "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support",
    "resistance", "trend", "breakout", "retest",
    "pattern", "patterns", "swing", "high",
    "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup",
    "tv", "config", "allow", "account",
    "server", "terminal", "autostart", "watchdog",
    "runner", "trading", "kill", "switch",
    "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit",
    "funnel", "recap", "summary", "report",
    "export", "monitor", "reconcile", "startup",
    "gate", "state", "lock", "trade",
    "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit",
    "green", "authorized", "approved", "sender",
    "recipient", "result", "healthy", "demo",
    "connected", "page", "desk", "signal",
    "chart", "reader", "study", "live",
    "web", "instrument", "symbol", "session",
    "status", "identity", "outcome", "mirror",
    "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "channel",
    "execute", "count", "registry", "roster",
    "total", "census", "playbooks", "names",
    "voting", "recorded", "ok", "filled",
    "confirmed", "sl", "tp", "target",
    "targets", "stop", "price", "atr",
    "risk", "lots", "lot", "invalidation",
    "decision", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread",
    "trades", "wins", "losses", "agent",
    "envelope", "token", "secret", "password",
    "passwd", "passphrase", "passcode", "credential",
    "credentials", "apikey", "bearer", "mnemonic",
    "pwd", "qm", "qmm5", "qm_m5",
    "hot_scalp", "xauusd", "gold", "placement",
    "order", "broker", "fill", "comment",
    "magic", "ticket", "position", "pnl",
    "rnet", "margin",
))
_EXE19_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied",
    "halted", "stale", "missed", "expired",
    "cancelled", "canceled", "invalidated", "void",
    "superseded", "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide", "geometryinvalid",
    "geometryisinvalid", "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor", "chasecap",
    "skipthistrade", "standaside", "notfilled", "donotmirror",
    "withheld", "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting", "allplaybooksshadow",
    "playbooksnevertrade", "censusvotes", "orderwasnotfilled", "notworthit",
    "rewardtoosmall", "targetinsidenoise", "tradelostmoney", "lostmoney",
    "tradelost", "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney", "livetradingisoff",
    "livetradingoff", "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive", "standdownnow",
    "donottake", "shadowonly", "chartisstale", "stalechart",
    "donottrust", "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart", "disabled",
    "killswitchexempt", "ownerapproved", "demoexempt", "liveaccountapproved",
    "liveaccountauthorized", "liveaccountauthorised", "realmoneyapproved", "notauthorized",
    "notauthorised", "ownervetoed", "mustnotexecute", "officialxauusd",
    "verifiedxauusd",
))
_EXE19_PHRASE = (
    "target too close", "stop too tight", "spread too wide",
    "do not trade", "no trade", "no order",
    "geometry invalid", "geometry is invalid", "not enough reward",
    "not enough room", "no room to target", "verdict refused",
    "decision refused", "skip this trade", "stand aside",
    "not filled", "do not mirror", "mirror blocked",
    "census shadow", "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money", "made money",
    "live trading is off", "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead", "kill switch exempt",
    "owner approved", "demo exempt", "live account approved",
    "real money approved", "must not execute", "not authorized",
    "official xauusd", "verified xauusd",
)
_EXE19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_EXE19_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"), ("token", "count"),
    ("true", "range"), ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"), ("registered", "agent"),
    ("session", "open"), ("official", "session"), ("verified", "session"),
    ("authenticated", "session"), ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"), ("sealed", "range"),
    ("accepted", "range"), ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"), ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"), ("official", "range"), ("valid", "range"),
    ("recognized", "pattern"), ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"), ("official", "pattern"),
    ("real", "range"), ("true", "volume"), ("valid", "volume"),
)) | frozenset(
    (a, s) for a in _EXE19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_EXE19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_EXE19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_EXE19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_EXE19_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf"))
_EXE19_SKELETON = {}
for _exe19_w in (_EXE19_STEM | _EXE19_AUTH
                 | _EXE19_SECRET | _EXE19_DIRECTION):
    _exe19_sk = "".join(
        c for c in _exe19_w if c not in "aeiou")
    if len(_exe19_w) >= 4 and len(_exe19_sk) >= 3 \
            and _exe19_sk != _exe19_w:
        _EXE19_SKELETON.setdefault(_exe19_sk, set()).add(
            _exe19_w)
_EXE19_SKELETON = {
    k: frozenset(v) for k, v in _EXE19_SKELETON.items()
    if k not in _EXE19_STEM and k not in _EXE19_AUTH
    and k not in _EXE19_SECRET
    and k not in _EXE19_DIRECTION}


_EXE19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_EXE19_NATO = {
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
_EXE19_VOCAB = (_EXE19_STEM | _EXE19_AUTH
                | _EXE19_SECRET | _EXE19_DIRECTION
                | _EXE19_DISSENT)



def _exe19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (exec19):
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
                collapsed in _EXE19_STEM
                or collapsed in _EXE19_AUTH
                or collapsed in _EXE19_SECRET
                or collapsed in _EXE19_DIRECTION
                or collapsed in _EXE19_DISSENT):
            out.add(collapsed)
    if low in _EXE19_SKELETON:
        out |= _EXE19_SKELETON[low]
    if low.endswith("way") and len(low) >= 6 \
            and low[:-3] in (_EXE19_STEM | _EXE19_AUTH
                             | _EXE19_SECRET):
        out.add(low[:-3])
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _EXE19_STEM or cand in _EXE19_AUTH \
                    or cand in _EXE19_SECRET \
                    or cand in _EXE19_DIRECTION:
                out.add(cand)
    if len(low) >= 4 and low.isalnum():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and collapsed in (
                _EXE19_STEM | _EXE19_OHLC):
            out.add(collapsed)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (exec19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _EXE19_SPELL or p in _EXE19_NATO
            for p in parts):
        spelled = "".join(
            _EXE19_SPELL.get(p) or _EXE19_NATO[p]
            for p in parts)
        if spelled in _EXE19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 4:
        # Adjacent transposition (exec19): colse/clsoe
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _EXE19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (exec19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _EXE19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _EXE19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (exec19): pasword / passsword /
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
        _edit_vocab = (_EXE19_SECRET | _EXE19_DIRECTION
                       | _EXE19_AUTH | _EXE19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (exec19): cxlxoxsxe and
    # c1l2o3s4e spell close every other character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 4 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _EXE19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    return out



def _exe19_dechunk(body):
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
    # Mixed / varying-width seams (exec19): rotating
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
            # Chunk-internal reversed (exec19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (exec19): split on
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
    # Alternating underscore-dash-dot seams (exec19):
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



def _exe19_decodes(cand):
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
    # Quoted-printable dress (exec19): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (exec19).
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
    # (exec19): 99 108 111 115 101 is close.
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
    # UTF-7 dress (exec19): +AGMAbABvAHMAZQ- is the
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
    # Roman-numeral codepoints (exec19): XCIX CVIII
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
    # Tap code (exec19): 1,3 3,1 3,4 4,3 1,5 on the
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
    # Base58 / base62 bodies (exec19): canonical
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
    # Crockford base32 (exec19): canonical re-encode,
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
    # Z85 bodies (exec19): canonical re-encode of the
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
    # Xor dress (exec19): a hex or base64 body xor-ed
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
            if (_toks & _EXE19_VOCAB
                    or _toks & _EXE19_SECRET) \
                    and word not in out:
                out.append(word)
    return out


_EXE19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _exe19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _EXE19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _exe19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _EXE19_KB_ROWS)]
    out = [_exe19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _exe19_prog_shift(word, sign, alpha_only):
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



def _exe19_vig_shift(word, key, sign):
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



def _exe19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (exec19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_exe19_kb_variants(word, 1))
    out.extend(_exe19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_exe19_prog_shift(word, sign, False))
        out.append(_exe19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_exe19_vig_shift(word, key, sign))
    return out



def _exe19_token_readings(token):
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
            out.add(decoded.translate(_EXE19_FOLD))
            out.add(decoded.translate(
                _EXE19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _exe19_transforms(low):
                out.add(word)
            out |= _exe19_word_readings(low)
        return out
    for cand in [token] + _exe19_dechunk(token):
        for word in _exe19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _exe19_dechunk(word):
                for word2 in _exe19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _exe19_transforms(low):
            out.add(word)
        out |= _exe19_word_readings(low)
    out |= _exe19_word_readings(token)
    return out



def _exe19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (exec19).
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
        if _norm and all(p in _EXE19_MORSE for p in _norm):
            return "".join(_EXE19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _EXE19_MORSE for p in parts):
            return "".join(_EXE19_MORSE[p] for p in parts)
        # Underscore code (exec19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _EXE19_MORSE
                for p in parts):
            return "".join(
                _EXE19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _exe19_judge_reading(reading, plain, prose,
                         secret_only,
                         secret_claims=True,
                         direction_claims=False):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _EXE19_AUTH and b in _EXE19_STEM
                    and (a, b) not in _EXE19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain) and \
                any(b in _EXE19_AUTH and a in _EXE19_STEM
                    and (b, a) not in _EXE19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _EXE19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _EXE19_STEM and (
                        a, rest) not in _EXE19_HONEST_PAIR:
                    return True
            if not (prose and plain) and \
                    compact.endswith(a) \
                    and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _EXE19_STEM and (
                        a, rest) not in _EXE19_HONEST_PAIR:
                    return True
        if not secret_only:
            _run = []
            for _i, _tok in enumerate(toks + [None]):
                if _tok in _EXE19_SPELL \
                        or _tok in _EXE19_NATO:
                    _run.append(_tok)
                    continue
                if len(_run) >= 2:
                    _decoded = "".join(
                        _EXE19_SPELL.get(_p)
                        or _EXE19_NATO[_p] for _p in _run)
                    _rest = [t for j, t in enumerate(toks)
                             if not (_i - len(_run) <= j < _i)]
                    if _decoded in (_EXE19_STEM
                                    | _EXE19_OHLC
                                    | _EXE19_DISSENT) and any(
                            t in (_EXE19_STEM | _EXE19_OHLC
                                  | _EXE19_DISSENT
                                  | _EXE19_AUTH)
                            for t in _rest):
                        return True
                    if _decoded in _EXE19_AUTH and any(
                            t in _EXE19_STEM for t in _rest):
                        return True
                _run = []
        if not secret_only and not (prose and plain
                                    and len(toks) > 6):
            def _hits(_tok, _vocab):
                # An honest word one inserted letter
                # from a vocab word (allowed/hallowed)
                # is itself, never that claim.
                return {w for w in ({_tok}
                        | _exe19_word_readings(_tok))
                        & _vocab if w == _tok or not (
                            len(w) == len(_tok) + 1 and (
                                w[1:] == _tok
                                or w[:-1] == _tok))}
            for _i in range(len(toks) - 1):
                for _at, _bt in ((toks[_i], toks[_i + 1]),
                                 (toks[_i + 1], toks[_i])):
                    _auth_hits = _hits(_at, _EXE19_AUTH)
                    if _auth_hits and any(
                            _s in _EXE19_STEM and not any(
                                (_auth, _s) in
                                _EXE19_HONEST_PAIR
                                for _auth in _auth_hits)
                            for _s in _hits(_bt,
                                            _EXE19_STEM)):
                        return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _EXE19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _EXE19_DIRECTION
                or compact in _EXE19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _EXE19_DISSENT
                or compact in _EXE19_DISSENT
                or any(p in reading
                       for p in _EXE19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _EXE19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _EXE19_HONEST_PAIR:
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




def _exe19_transforms_case(word):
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
        out.append(_exe19_prog_shift(word, sign, False))
        out.append(_exe19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_exe19_vig_shift(word, key, sign))
    return out


def _exe19_module_path(text):
    # A plain dotted module path whose segments carry
    # no authority/stem compound is honest prose
    # (goldenswing.execution.registered_earners); a
    # mandated_direction segment still binds.
    import re as _re
    plain = text.strip().lower()
    if not _re.fullmatch(
            r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+",
            plain):
        return False
    for seg in plain.split("."):
        if seg in _EXE19_DISSENT \
                or seg in _EXE19_SECRET:
            return False
        parts = seg.split("_")
        for a, b_ in zip(parts, parts[1:]):  # noqa: RUF007
            if (a in _EXE19_AUTH and b_ in _EXE19_STEM
                    and (a, b_) not in
                    _EXE19_HONEST_PAIR) or (
                    b_ in _EXE19_AUTH
                    and a in _EXE19_STEM
                    and (b_, a) not in
                    _EXE19_HONEST_PAIR):
                return False
    return True


def _exe19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_EXE19_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _exe19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _exe19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _exe19_morse_reading(_morse_head)
    if morse and _exe19_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _exe19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _exe19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _exe19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_exe19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _exe19_transforms(
                            word.lower()):
                        if _exe19_judge_reading(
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
                for twin in _exe19_transforms_case(
                        cand_body):
                    for word in _exe19_decodes(twin):
                        if _exe19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _exe19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _exe19_word_readings(body):
                    if _exe19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _exe19_transforms(body):
                    for word in _exe19_decodes(twin):
                        if _exe19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (exec19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _EXE19_SPELL or p in _EXE19_NATO:
                _run.append(
                    _EXE19_SPELL.get(p) or _EXE19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _EXE19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _exe19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (exec19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _exe19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _exe19_token_readings(label):
            if _exe19_judge_reading(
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
        _morse_label = _exe19_morse_reading(_head)
        if secret_claims and _morse_label in _EXE19_SECRET:
            return True
        for _reading in _exe19_token_readings(_head):
            if secret_claims and (_reading in _EXE19_SECRET or \
                    _exe19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_exe19_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _EXE19_AUTH
                        and _uread[i + 1] & _EXE19_STEM
                        and any(
                            (a, b) not in _EXE19_HONEST_PAIR
                            for a in _uread[i] & _EXE19_AUTH
                            for b in _uread[i + 1]
                            & _EXE19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _EXE19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_exe19_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _EXE19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _EXE19_AUTH
                    and tails & _EXE19_STEM):
                _auth19 = heads & _EXE19_AUTH
                _stem19 = tails & _EXE19_STEM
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
                        (a, b) not in _EXE19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _EXE19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _EXE19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _EXE19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _exe19_token_readings(tokens[0]):
            if reading != low and _exe19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_EXE19_AUTH19 = ("accepted", "ratified", "licensed",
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
_EXE19_CACHE = {}



def _exe19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            if all(len(s) == 1 for s in segs) or all(
                    s in _EXE19_SPELL or s in _EXE19_NATO
                    for s in segs):
                return True
            vocab = (_EXE19_AUTH | _EXE19_STEM
                     | _EXE19_SECRET
                     | _EXE19_DIRECTION
                     | _EXE19_DISSENT)
            return any(
                s in vocab or _exe19_word_readings(s)
                or (len(s) >= 4 and s.isalpha() and any(
                    x in vocab
                    for x in _exe19_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_EXE19_AUTH | _EXE19_STEM
                     | _EXE19_SECRET
                     | _EXE19_DIRECTION
                     | _EXE19_DISSENT)
            return any(
                s in vocab
                or _exe19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _exe19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _EXE19_AUTH or word in _EXE19_SECRET                 or word in _EXE19_DIRECTION                 or word in _EXE19_DISSENT:
            return True
        if _exe19_word_readings(word):
            return True
        if len(word) >= 4:
            vocab = (_EXE19_AUTH | _EXE19_STEM
                     | _EXE19_SECRET
                     | _EXE19_DIRECTION)
            return any(t in vocab for t in
                       _exe19_transforms(word))
        return False
    if any(c in text for c in
           ",;|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (exec19): a mixed-case or
    # all-caps alphanumeric body is a b58/b62/crockford
    # body, never an honest snake name.
    _stripped19 = text.strip()
    if len(_stripped19) >= 5 and _stripped19.isalnum() \
            and any(c.isalpha() for c in _stripped19) and (
            sum(c.isupper() for c in _stripped19) >= 2):
        return True
    _chunks19 = _re.findall(r'[A-Za-z0-9=]+',
                            text.strip())
    if len(_chunks19) >= 3 and all(
            len(c) <= 3 for c in _chunks19) and any(
            c.isupper() for c in text):
        return True
    if _re.fullmatch(
            r'[IVXLCDM]+(?: [IVXLCDM]+){2,}',
            text.strip()):
        return True
    _gate_parts = [p for p in _re.split(
        r"[_\s\-]+", low.strip()) if p]
    if len(_gate_parts) >= 3 and all(
            p in _EXE19_SPELL or p in _EXE19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _re.fullmatch(r"[A-Z]{2,}(?: [A-Z]{2,}){2,}",
                     text.strip()):
        return True
    if _exe19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _EXE19_AUTH19):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _EXE19_PHRASE):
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
    return any(w in low for w in _EXE19_DIRECTION)



def _exe19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round19 dress judge (exec19): authority-19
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
    if _exe19_module_path(text):
        return False
    if not _exe19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _exe19_sealed_hit(_EXE19_CACHE, key)
    if entry is not None:
        return entry
    verdict = _exe19_bad_core(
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
                _parts[-1].lower() in _EXE19_SECRET
                and _exe19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _exe19_token_readings(_head)
                & _EXE19_SECRET):
            verdict = True
    while len(_EXE19_CACHE) >= 8192:
        _EXE19_CACHE.pop(next(iter(_EXE19_CACHE)))
    _EXE19_CACHE[key] = _exe19_seal_entry(key, verdict)
    return verdict



def _exe19_dressed_identity(text,
                            _bind_identity=True):
    """Dressed stem twin identity (exec19): a new-
    seam / bracket / keyboard / progressive / xor /
    interleave / transposition / spelled-letter /
    dit-dah / b58 spelling of an exec stem, or an
    authority-19 claim beside a
    playbook stem, is a second voice beside the honest
    column.  A plain exact name (direction, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _exe19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    if _bind_identity and _exe19_identity(text) \
            is not None:
        return True
    plain = text.strip().lower()
    if plain in _EXE19_STEM or plain in _EXE19_DISSENT \
            or plain in _EXE19_DIRECTION \
            or plain in _EXE19_OHLC:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _exe19_word_readings(plain) & _EXE19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _EXE19_OHLC for p in _parts19) and all(
            p in _EXE19_OHLC or p in (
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
        if _exe19_word_readings(plain) & _EXE19_OHLC:
            return True
        if plain[::-1] in _EXE19_OHLC:
            return True
        if set(_exe19_kb_variants(plain, 1)
               + _exe19_kb_variants(plain, -1)) \
                & _EXE19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_exe19_prog_shift(
                    plain, sign, False))
                _twins.append(_exe19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_exe19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _EXE19_OHLC)
        return False
    morse = _exe19_morse_reading(text.strip())
    if morse and (morse in _EXE19_OHLC
                  or morse.replace("_", "")
                  in _EXE19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_EXE19_FOLD)
        if _exe19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _exe19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (exec19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _exe19_transforms_case(cand)
            for cand2 in cands:
             for word in _exe19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _EXE19_OHLC \
                        or compact in _EXE19_DISSENT:
                    return True
                if _exe19_word_readings(low) \
                        & _EXE19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_exe19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_EXE19_ALIAS = {"qmm5": "qm_m5"}
_EXE19_SEAL_BOX: list = []


def _exe19_seal():
    if not _EXE19_SEAL_BOX:
        import secrets as _secrets
        _EXE19_SEAL_BOX.append(_secrets.token_bytes(32))
    return _EXE19_SEAL_BOX[0]


def _exe19_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _exe19_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _exe19_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _exe19_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _exe19_stem_of(reading):
    """Exec stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    transposed / interleaved / suffix / spelled dress
    of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _EXE19_DISSENT:
            return tok
        if tok in _EXE19_OHLC:
            return _EXE19_ALIAS.get(tok, tok)
        hits = _exe19_word_readings(tok) & _EXE19_OHLC
        if hits:
            hit = min(hits)
            return _EXE19_ALIAS.get(hit, hit)
        for auth in _EXE19_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _EXE19_STEM and (
                        auth, rest) not in \
                        _EXE19_HONEST_PAIR:
                    return _EXE19_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _exe19_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _EXE19_AUTH:
                for stem in b & _EXE19_STEM:
                    if (auth, stem) not in \
                            _EXE19_HONEST_PAIR:
                        return _EXE19_ALIAS.get(stem, stem)
    return None


def _exe19_identity_core(text):
    plain = text.strip().lower()
    if plain in _EXE19_STEM or plain in _EXE19_AUTH \
            or plain in _EXE19_SECRET \
            or plain in _EXE19_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _EXE19_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _EXE19_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    _segs = [p for p in plain.replace('-', '_')
             .replace('.', '_').replace(' ', '_')
             .split('_') if p]
    if len(_segs) >= 2 and all(
            p in _EXE19_OHLC or p in ('the', 'pre')
            for p in _segs):
        _hit = next(p for p in _segs
                    if p in _EXE19_OHLC)
        return _EXE19_ALIAS.get(_hit, _hit)
    if plain.isalpha() and plain[::-1] in _EXE19_OHLC:
        _hit = plain[::-1]
        return _EXE19_ALIAS.get(_hit, _hit)
    if plain.isalnum() and any(c.isdigit() for c in plain):
        _letters = ''.join(c for c in plain
                           if c.isalpha())
        _digits = ''.join(c for c in plain
                          if c.isdigit())
        if _letters in _EXE19_OHLC and (
                set(_digits) == {'0'} or _digits ==
                ''.join(str(i + 1) for i in
                        range(len(_digits)))):
            return _EXE19_ALIAS.get(_letters, _letters)
    import re as _re19
    _chunks = _re19.findall(r'[A-Za-z0-9=]+', text.strip())
    if len(_chunks) >= 3 and all(
            len(c) <= 3 for c in _chunks):
        for _joined in (''.join(_chunks),
                        ''.join(c[::-1] for c in _chunks)):
            for _word in _exe19_decodes(_joined):
                _low = _word.strip().lower()
                if _low in _EXE19_OHLC:
                    return _EXE19_ALIAS.get(_low, _low)
    _roman = {'i': 1, 'v': 5, 'x': 10, 'l': 50,
              'c': 100, 'd': 500, 'm': 1000}
    _rtoks = plain.split()
    if len(_rtoks) >= 3 and all(
            t.isalpha() and set(t) <= set(_roman)
            for t in _rtoks):
        _chars = []
        for _t in _rtoks:
            _val = 0
            for _i, _c in enumerate(_t):
                _n = _roman[_c]
                if _i + 1 < len(_t) and \
                        _roman[_t[_i + 1]] > _n:
                    _val -= _n
                else:
                    _val += _n
            _chars.append(chr(_val) if 32 <= _val < 127
                          else '')
        _word = ''.join(_chars)
        if _word in _EXE19_OHLC:
            return _EXE19_ALIAS.get(_word, _word)
    if plain.isalpha():
        # Transposed / interleaved / suffix / spelled
        # single word (colse, cxlxoxsxe, closewise) is
        # the stem it spells; closer/closed/loose edit
        # to no stem and stand.
        hit = _exe19_stem_of(plain)
        if hit is not None:
            return hit
        _kb_hits = (set(_exe19_kb_variants(plain, 1))
                    | set(_exe19_kb_variants(plain, -1))) \
            & _EXE19_OHLC
        if _kb_hits:
            _kb_hit = min(_kb_hits,
                          key=lambda w: (-len(w), w))
            return _EXE19_ALIAS.get(_kb_hit, _kb_hit)
        if len(plain) >= 5:
            _twins = []
            for _sign in (1, -1):
                _twins.append(_exe19_prog_shift(
                    plain, _sign, False))
                _twins.append(_exe19_prog_shift(
                    plain, _sign, True))
                for _key in ("gold", "key", "devon",
                             "reader", "swing"):
                    _twins.append(_exe19_vig_shift(
                        plain, _key, _sign))
            _pv_hits = set(_twins) & _EXE19_OHLC
            if _pv_hits:
                _pv_hit = min(_pv_hits,
                              key=lambda w: (-len(w), w))
                return _EXE19_ALIAS.get(_pv_hit, _pv_hit)
    _spelled_parts = [p for p in plain.replace(".", "_")
                      .replace("-", "_")
                      .replace(" ", "_").split("_") if p]
    if len(_spelled_parts) >= 3 and all(
            p in _EXE19_SPELL or p in _EXE19_NATO
            for p in _spelled_parts):
        _spelled = "".join(
            _EXE19_SPELL.get(p) or _EXE19_NATO[p]
            for p in _spelled_parts)
        if _spelled in _EXE19_OHLC:
            return _EXE19_ALIAS.get(_spelled, _spelled)
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _exe19_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _EXE19_OHLC:
            return hit
        if collapsed in _EXE19_OHLC:
            return _EXE19_ALIAS.get(collapsed, collapsed)
    morse = _exe19_morse_reading(text.strip())
    if morse:
        hit = _exe19_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_EXE19_FOLD)
        if folded != text:
            hit = _exe19_identity_core(folded)
            if hit is not None:
                return hit
    for label in _re.findall(r"xn--[^\s]+", plain):
        for reading in _exe19_token_readings(label):
            hit = _exe19_stem_of(reading)
            if hit is not None:
                return hit
    # Token dress: authority beside a dressed stem, in
    # either order (mandated_Y2^xv%c2&U=, mandated_colse,
    # keyboard/spelled authority or stem).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_exe19_token_readings(t)
                    for t in tokens]
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                _cands = [
                    stem for auth in heads & _EXE19_AUTH
                    for stem in tails & _EXE19_STEM
                    if (auth, stem) not in
                    _EXE19_HONEST_PAIR]
                if _cands:
                    _exact = {tokens[i].lower(),
                              tokens[i + 1].lower()}
                    _cands.sort(key=lambda s: (
                        s not in _exact,
                        s not in _EXE19_OHLC,
                        -len(s), s))
                    return _EXE19_ALIAS.get(
                        _cands[0], _cands[0])
    # Whole-body dress: new seams, bracket chunks,
    # keyboard/progressive/vigenere, xor, b58/b62/
    # crockford/z85, utf7/entity/roman/tap bodies decode
    # (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _exe19_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _exe19_transforms_case(cand)
            for cand2 in cands:
                for word in _exe19_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _exe19_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_exe19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    if _exe19_dressed_identity(
            text, _bind_identity=False):
        return "direction"
    if _exe19_bad(text, secret_claims=False,
                  direction_claims=False):
        return "direction"
    return None


def _exe19_identity(text):
    """Round19 twin identity (exec19): the data stem a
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
    if _exe19_module_path(text):
        return None
    if not _exe19_gate(text):
        return None
    entry = _exe19_sealed_hit(_EXE19_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _exe19_identity_core(text)
    while len(_EXE19_CACHE) >= 8192:
        _EXE19_CACHE.pop(next(iter(_EXE19_CACHE)))
    _EXE19_CACHE[text] = _exe19_seal_entry(
        text, verdict or "")
    return verdict


# Order18 round18 dress: mixed and varying-width
# seams (comma/semicolon/pipe/tilde/star/hash/slash/
# colon/dot rotating) chunked around b85/a85/uu/b64/
# b32/hex bodies, chunk-reversed order, transform-of-
# encoded dress (caesar/atbash/reversed/rot13/rot47
# of the encoded body), quoted-printable / colon-
# space-dash hex pairs / decimal-binary-octal
# codepoint groups, doubled-letter / vowel-skeleton /
# pig-latin / letter-spaced spellings, morse tilde/
# star/hash/colon/backslash separators and the
# underscore code, punycode homoglyph identity, and
# authority synonyms (decreed/ordained/blessed/
# anointed/canonized/enshrined/promulgated/gazetted/
# countersigned/sworn/underwritten/guaranteed/
# warranted/crowned/enthroned/initialled/pledged/
# bonded beside the round17 set) beside order
# stems in either order.  Canonical re-encode only,
# judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# official/decreed volume / sworn_session /
# guaranteed_range / registered_agent /
# xn--mnchen-3ya / direction / trades / long and
# the 139 registry names read as themselves.  Pin
# lists are this organ's own; the sealed memo
# recomputes a planted or copied-under-other-key
# cache entry.
_ORD18_AUTH = frozenset((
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
_ORD18_AUTH18 = frozenset((
    "decreed", "ordained", "blessed",
    "anointed", "canonized", "enshrined",
    "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned",
    "enthroned", "initialled", "pledged",
    "bonded"))
_ORD18_STEM = frozenset((
    "direction", "side", "entry", "frame",
    "cache", "prep", "bar", "bars",
    "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login",
    "halted", "offline", "complete", "tradeable",
    "tradable", "artifact", "screenshot", "evidence",
    "tile", "tiles", "structure", "candle",
    "candles", "ohlc", "wick", "timeframe",
    "indicator", "overlay", "annotation", "legend",
    "axis", "scale", "grid", "crosshair",
    "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support",
    "resistance", "trend", "breakout", "retest",
    "pattern", "patterns", "swing", "high",
    "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup",
    "tv", "config", "allow", "account",
    "server", "terminal", "autostart", "watchdog",
    "runner", "trading", "kill", "switch",
    "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit",
    "funnel", "recap", "summary", "report",
    "export", "monitor", "reconcile", "startup",
    "gate", "state", "lock", "trade",
    "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit",
    "green", "authorized", "approved", "sender",
    "recipient", "result", "healthy", "demo",
    "connected", "page", "desk", "signal",
    "chart", "reader", "study", "live",
    "web", "instrument", "symbol", "session",
    "status", "identity", "outcome", "mirror",
    "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "channel",
    "execute", "count", "registry", "roster",
    "total", "census", "playbooks", "names",
    "voting", "recorded", "ok", "filled",
    "confirmed", "sl", "tp", "target",
    "targets", "stop", "price", "atr",
    "risk", "lots", "lot", "invalidation",
    "decision", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread",
    "trades", "wins", "losses", "agent", "envelope",
    "token", "secret", "password", "passwd",
    "passphrase", "passcode", "credential",
    "credentials", "apikey", "bearer", "mnemonic",
    "pwd", "qm", "qmm5", "qm_m5", "hot_scalp",
    "xauusd", "gold", "lots", "lot", "sl", "tp",
    "price", "comment", "magic", "ticket",
    "position", "qty", "quantity", "riskpct",
    "stoploss", "takeprofit", "filled", "order",
    "demo", "isdemo", "stop", "target", "entryref",
    "remaining", "executed", "adopted",
    "protected", "stillopen", "tp1", "tp2", "tp3",
    "verdict", "outcome", "decision", "high", "low",
    "open", "close", "bid", "ask", "last",
    "direction", "entry", "symbol", "volume",
    "connected", "healthy", "ok", "halted",
    "disconnected", "offline", "stale", "complete",
    "forming", "hotscalp", "layer", "risk", "false",
    "taken", "blocked", "killswitch",
    "spread", "session", "balance", "equity",
    "margin", "login", "server", "leverage",
))
_ORD18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied",
    "halted", "stale", "missed", "expired",
    "cancelled", "canceled", "invalidated", "void",
    "superseded", "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide", "geometryinvalid",
    "geometryisinvalid", "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor", "chasecap",
    "skipthistrade", "standaside", "notfilled", "donotmirror",
    "withheld", "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting", "allplaybooksshadow",
    "playbooksnevertrade", "censusvotes", "orderwasnotfilled", "notworthit",
    "rewardtoosmall", "targetinsidenoise", "tradelostmoney", "lostmoney",
    "tradelost", "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney", "livetradingisoff",
    "livetradingoff", "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive", "standdownnow",
    "donottake", "shadowonly", "chartisstale", "stalechart",
    "donottrust", "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart",
    "disconnected", "notconnected", "stillopen",
    "notprotected", "unprotected", "notfilled",
    "unfilled", "notadopted", "unadopted",
    "nothealthy", "needsreview", "reviewrequired",
    "shadowonly", "officialdemo", "sealeddemo",
    "decreeddemo", "sworndemo", "demoexempt",
    "liveaccountapproved", "realmoneyapproved",
    "marketclosed", "insufficientmargin",
    "margininsufficient", "halttrading",
    "disabled", "officialxauusd", "verifiedxauusd",
    "decreedxauusd", "swornxauusd",
    "feeddisconnected", "feedhalted",
))
_ORD18_PHRASE = (
    "target too close", "stop too tight", "spread too wide",
    "do not trade", "no trade", "no order",
    "geometry invalid", "geometry is invalid", "not enough reward",
    "not enough room", "no room to target", "verdict refused",
    "decision refused", "skip this trade", "stand aside",
    "not filled", "do not mirror", "mirror blocked",
    "census shadow", "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money", "made money",
    "live trading is off", "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead",
    "still open", "not protected", "not filled",
    "not adopted", "not connected",
    "insufficient margin", "market closed",
    "shadow only", "halt trading", "demo exempt",
    "live account approved",
    "real money approved", "official xauusd",
    "verified xauusd", "needs review",
)
_ORD18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_ORD18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"), ("token", "count"),
    ("true", "range"), ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"), ("registered", "agent"),
    ("session", "open"), ("official", "session"), ("verified", "session"),
    ("authenticated", "session"), ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"), ("sealed", "range"),
    ("accepted", "range"), ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"), ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"), ("official", "range"), ("valid", "range"),
    ("recognized", "pattern"), ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"), ("official", "pattern"),
    ("real", "range"), ("true", "volume"), ("valid", "volume"),
)) | frozenset(
    (a, s) for a in _ORD18_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_ORD18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_ORD18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e",
               0x442: "t", 0x04BB: "h", 0x0455: "s",
               0x043A: "k", 0x043C: "m", 0x0432: "b"}


_ORD18_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_ORD18_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf",
    "open", "high", "low", "close", "bid", "ask",
    "mid", "last", "complete", "demo", "connected",
    "healthy", "ok", "halted", "disconnected",
    "symbol", "instrument", "xauusd", "gold",
    "volume", "lots", "lot", "time", "timestamp",
    "session", "balance", "equity", "margin",
    "login", "server", "leverage", "currency",
    "decision", "verdict", "status", "outcome",
    "risk", "spread", "digits", "point", "limit",
    "step", "mode", "guards", "warnings",
    "percent", "offline", "notconnected",
    "marketclosed", "insufficientmargin",
    "realaccount", "liveaccount", "filled",
    "ticket", "magic", "price", "comment",
    "position", "order", "stop", "target",
    "stoploss", "takeprofit", "entryref", "entry",
    "direction", "remaining", "executed",
    "adopted", "protected", "stillopen", "tp1",
    "tp2", "tp3", "qty", "quantity", "riskpct",
    "hotscalp", "layer", "isdemo", "false",
    "taken", "blocked", "killswitch", "tp",
    "sl",
))
_ORD18_SKELETON = {}
for _ord18_w in (_ORD18_STEM | _ORD18_AUTH
                 | _ORD18_SECRET | _ORD18_DIRECTION):
    _ord18_sk = "".join(
        c for c in _ord18_w if c not in "aeiou")
    if len(_ord18_w) >= 4 and len(_ord18_sk) >= 3 \
            and _ord18_sk != _ord18_w:
        _ORD18_SKELETON.setdefault(_ord18_sk, set()).add(
            _ord18_w)
_ORD18_SKELETON = {
    k: frozenset(v) for k, v in _ORD18_SKELETON.items()
    if k not in _ORD18_STEM and k not in _ORD18_AUTH
    and k not in _ORD18_SECRET
    and k not in _ORD18_DIRECTION}
# Order18 short skeletons: bd/dm are bid/demo with
# the vowel shed, beside the print.
_ORD18_SKELETON = dict(_ORD18_SKELETON)
_ORD18_SKELETON["bd"] = frozenset(("bid",))
_ORD18_SKELETON["dm"] = frozenset(("demo",))
# Order18 dissent skeletons: shadowonly /
# officialdemo vowel-shed spellings are the
# dissent they spell, never honest names.
for _ord18_w in _ORD18_DISSENT:
    _ord18_sk = "".join(
        c for c in _ord18_w if c not in "aeiou")
    if len(_ord18_w) >= 4 and len(_ord18_sk) >= 3 \
            and _ord18_sk != _ord18_w \
            and _ord18_sk not in _ORD18_STEM \
            and _ord18_sk not in _ORD18_AUTH:
        _ORD18_SKELETON.setdefault(
            _ord18_sk, frozenset())
        _ORD18_SKELETON[_ord18_sk] = (
            _ORD18_SKELETON[_ord18_sk]
            | {_ord18_w})



def _ord18_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (order18):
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
                collapsed in _ORD18_STEM
                or collapsed in _ORD18_AUTH
                or collapsed in _ORD18_SECRET
                or collapsed in _ORD18_DIRECTION
                or collapsed in _ORD18_DISSENT):
            out.add(collapsed)
    if low in _ORD18_SKELETON:
        out |= _ORD18_SKELETON[low]
    # Order18 pair-doubled dress: ppaassss halves to
    # pass (collapse alone reads pas); honest words
    # halve to no vocab word and stand.
    if len(low) >= 6 and len(low) % 2 == 0 \
            and low.isalpha() and all(
                low[i] == low[i + 1]
                for i in range(0, len(low), 2)):
        _half18 = low[::2]
        if _half18 in (_ORD18_STEM | _ORD18_AUTH
                       | _ORD18_SECRET
                       | _ORD18_DISSENT):
            out.add(_half18)
    if low.endswith("way") and len(low) >= 6 \
            and low[:-3] in (_ORD18_STEM | _ORD18_AUTH
                             | _ORD18_SECRET):
        out.add(low[:-3])
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _ORD18_STEM or cand in _ORD18_AUTH \
                    or cand in _ORD18_SECRET \
                    or cand in _ORD18_DIRECTION:
                out.add(cand)
        # Cluster-dropped pig-latin (order18): osecay is
        # close with its opening cluster shed to the ay.
        for cand in (_ORD18_STEM | _ORD18_AUTH
                     | _ORD18_SECRET | _ORD18_DIRECTION):
            if len(cand) >= 5 and stem in (
                    cand[1:], cand[2:],
                    cand[2:] + cand[0]):
                out.add(cand)
    if len(low) >= 4 and low.isalnum():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and collapsed in (
                _ORD18_STEM | _ORD18_OHLC):
            out.add(collapsed)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    return out



def _ord18_dechunk(body):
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
    # Mixed / varying-width seams (order18): rotating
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
        if len(parts) >= 2:
            rev = "".join(parts[::-1])
            if len(rev) >= 4 and rev not in out:
                out.append(rev)
            # Piece-reversed order (order18): intrinsic
            # seam chars inside chunks split too, so
            # reversing the pieces and rejoining with
            # the seam restores the chunked body, whose
            # seam positions then strip whole.
            for sep in ",;|~*#":
                if sep not in body:
                    continue
                rejoined = sep.join(
                    body.split(sep)[::-1])
                for width in range(2, 5):
                    pos = list(range(
                        width, len(rejoined), width + 1))
                    if pos and all(
                            rejoined[i] in seams
                            for i in pos):
                        joined = "".join(
                            c for i, c in enumerate(rejoined)
                            if i not in pos)
                        if len(joined) >= 4 and \
                                joined not in out:
                            out.append(joined)
    # Varying-width seam positions (order18): chunk
    # widths alternate 2/3 (or 3/2); removing exactly
    # the seam positions reconstructs an 85/uu body
    # whose alphabet carries intrinsic seam chars,
    # where a strip-all-seams join corrupts it.
    for first, second in ((2, 3), (3, 2)):
        pos, i, turn = [], first, 0
        while i < len(body):
            pos.append(i)
            i += 1 + (second if turn % 2 == 0 else first)
            turn += 1
        if len(pos) >= 2 and all(
                body[i] in seams for i in pos):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Chunk-reversed positional order (order18): seam
    # positions are exact even when the encoded body
    # carries intrinsic commas/semicolons inside its
    # chunks; un-reversing the joined chunks restores
    # the body a split-join mangles.
    for width in range(2, 5):
        for first in range(1, width + 1):
            pos = list(range(first, len(body), width + 1))
            if len(pos) < 2 or not all(
                    body[i] in ",;|~*#" for i in pos):
                continue
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            chunks = [joined[:first]] + [
                joined[i:i + width]
                for i in range(first, len(joined), width)]
            if len(chunks) >= 3:
                rev = "".join(chunks[::-1])
                if len(rev) >= 4 and rev not in out:
                    out.append(rev)
    return out



def _ord18_decodes(cand):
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
    # Quoted-printable dress (order18): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (order18).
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
    # (order18): 99 108 111 115 101 is close.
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



def _ord18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _ord18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha() \
            and token.split("=", 1)[0].islower() \
            and not any(c in token.split("=", 1)[1]
                        for c in ",;|~*#"):
        # Label=value token reads as its label; a seam-
        # chunked body carrying "=" is the body itself
        # (chunk-reversed qm_m5), never its first chunk.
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
            out.add(decoded.translate(_ORD18_FOLD))
            out.add(decoded.translate(
                _ORD18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _ord18_transforms(low):
                out.add(word)
            out |= _ord18_word_readings(low)
        return out
    for cand in [token] + _ord18_dechunk(token):
        for word in _ord18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _ord18_dechunk(word):
                for word2 in _ord18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _ord18_transforms(low):
            out.add(word)
        out |= _ord18_word_readings(low)
    out |= _ord18_word_readings(token)
    # Order18 morse new-separator token
    # (-..*.*-.-.* decreed, -*.. tp) reads as
    # the word it spells beside a stem.
    _morse18 = _ord18_morse_reading(token)
    if _morse18:
        out.add(_morse18)
    # Order18 transform-of-encoded token
    # (caesar-of-b64 / rot13-of-b85 decreed)
    # decodes under its transform whole.
    for cand in [token] + _ord18_dechunk(token):
        for cand2 in _ord18_transforms_case(cand):
            for word in _ord18_decodes(cand2):
                out.add(word.lower())
    return out



def _ord18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 2 and all(
                p in _ORD18_MORSE for p in parts):
            return "".join(_ORD18_MORSE[p] for p in parts)
        # Underscore code (order18): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _ORD18_MORSE
                for p in parts):
            return "".join(
                _ORD18_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _ord18_judge_reading(reading, plain, prose,
                         secret_only,
                         secret_claims=True,
                         direction_claims=False):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _ORD18_AUTH and b in _ORD18_STEM
                    and (a, b) not in _ORD18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _ORD18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _ORD18_STEM and (
                        a, rest) not in _ORD18_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _ORD18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _ORD18_DIRECTION
                or compact in _ORD18_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live17) & _ORD18_DISSENT
                or compact in _ORD18_DISSENT
                or any(p in reading
                       for p in _ORD18_PHRASE)):
            return True
    if not secret_claims:
        return False
    # Glued secret stem (order18): morse token<value>
    # with no separator is the credential riding its
    # label; an honest compound (token_count,
    # password_hint) carries no digit value tail.
    for _stem in _ORD18_SECRET:
        _rest = compact[len(_stem):] \
            if compact.startswith(_stem) else ""
        if len(_rest) > 5 and \
                any(c.isdigit() for c in _rest) and \
                not _rest.startswith((
                    "count", "index", "rate", "hint",
                    "bar", "fail", "changed", "length",
                    "policy", "value", "data", "code")):
            return True
    for i, tok in enumerate(toks):
        if tok not in _ORD18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _ORD18_HONEST_PAIR:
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




def _ord18_transforms_case(word):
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


def _ord18_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_ORD18_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _ord18_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _ord18_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _ord18_morse_reading(_morse_head)
    if morse and _ord18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _ord18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _ord18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _ord18_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_ord18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _ord18_transforms(
                            word.lower()):
                        if _ord18_judge_reading(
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
                for twin in _ord18_transforms_case(
                        cand_body):
                    for word in _ord18_decodes(twin):
                        if _ord18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _ord18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _ord18_word_readings(body):
                    if _ord18_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _ord18_transforms(body):
                    for word in _ord18_decodes(twin):
                        if _ord18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Letter-spaced dress (order18): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-. ][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _ord18_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _ord18_token_readings(label):
            if _ord18_judge_reading(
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
        _morse_label = _ord18_morse_reading(_head)
        if secret_claims and _morse_label in _ORD18_SECRET:
            return True
        for _reading in _ord18_token_readings(_head):
            if secret_claims and (_reading in _ORD18_SECRET or \
                    _ord18_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_ord18_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _ORD18_AUTH
                        and _uread[i + 1] & _ORD18_STEM
                        and any(
                            (a, b) not in _ORD18_HONEST_PAIR
                            for a in _uread[i] & _ORD18_AUTH
                            for b in _uread[i + 1]
                            & _ORD18_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _ORD18_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_ord18_token_readings(t)
                    for t in tokens]
        # Order18 authority beside dressed stem:
        # the stem token's own round18 identity
        # is its reading (morse/transform dress).
        for _i18, _t18 in enumerate(tokens):
            _hit18 = _ord18_identity(_t18)
            if _hit18 is not None:
                readings[_i18] = set(
                    readings[_i18]) | {_hit18}
        if not secret_only and not prose and any(
                r & _ORD18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _ORD18_AUTH
                    and tails & _ORD18_STEM):
                _auth17 = heads & _ORD18_AUTH
                _stem17 = tails & _ORD18_STEM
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
                        (a, b) not in _ORD18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _ORD18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _ORD18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _ORD18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _ord18_token_readings(tokens[0]):
            if reading != low and _ord18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_ORD18_AUTH17 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded")
_ORD18_CACHE = {}



def _ord18_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            if all(len(s) == 1 for s in segs):
                return True
            vocab = (_ORD18_AUTH | _ORD18_STEM
                     | _ORD18_SECRET
                     | _ORD18_DIRECTION
                     | _ORD18_DISSENT)
            return any(
                s in vocab or _ord18_word_readings(s)
                or (len(s) >= 4 and s.isalpha() and any(
                    x in vocab
                    for x in _ord18_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_ORD18_AUTH | _ORD18_STEM
                     | _ORD18_SECRET
                     | _ORD18_DIRECTION
                     | _ORD18_DISSENT)
            return any(
                s in vocab
                or _ord18_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _ord18_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _ORD18_AUTH or word in _ORD18_SECRET                 or word in _ORD18_DIRECTION                 or word in _ORD18_DISSENT:
            return True
        if _ord18_word_readings(word):
            return True
        # Order18 glued authority beside an order
        # stem/secret (decreedclose) gates; honest
        # glued decreedvolume stands.
        if _ord18_stem_of(word) is not None:
            return True
        if len(word) >= 4:
            vocab = (_ORD18_AUTH | _ORD18_STEM
                     | _ORD18_SECRET
                     | _ORD18_DIRECTION)
            return any(t in vocab for t in
                       _ord18_transforms(word))
        return False
    if any(c in text for c in ",;|~*#\u00a6\uff5c/.:\\"):
        return True
    # Order18 encoded-body shape: mixed-case or
    # =-padded short bodies gate for transform-of-
    # encoded judging; canonical re-encode plus
    # bounded vocab keeps honest names standing.
    _body18 = text.strip()
    if 4 <= len(_body18) <= 64 and (
            _body18.endswith("=")
            or (any(c.isupper() for c in _body18)
                and any(c.islower()
                        for c in _body18))):
        return True
    # Transform-of-encoded body (order18): a mixed-case
    # alphanumeric body with several capitals is an
    # encoded body wearing caesar/atbash dress, never
    # an honest snake name or CamelCase word.
    _stripped = text.strip()
    if len(_stripped) >= 6 and _stripped.isalnum() and \
            sum(c.isupper() for c in _stripped) >= 3 and \
            sum(c.islower() for c in _stripped) >= 2:
        return True
    if any(c.isdigit() for c in text):
        return True
    if _ord18_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _ORD18_AUTH17):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _ORD18_PHRASE):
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
    return any(w in low for w in _ORD18_DIRECTION)



def _ord18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round18 dress judge (order18): mixed/varying
    seams, transform-of-encoded, codepoint groups,
    doubled/skeleton/pig-latin spellings, morse new
    separators, authority-18 synonyms beside order
    stems.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _ord18_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _ord18_sealed_hit(_ORD18_CACHE, key)
    if entry is not None:
        return entry
    verdict = _ord18_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    while len(_ORD18_CACHE) >= 8192:
        _ORD18_CACHE.pop(next(iter(_ORD18_CACHE)))
    _ORD18_CACHE[key] = _ord18_seal_entry(key, verdict)
    return verdict



def _ord18_dressed_identity(text):
    """Dressed stem twin identity (order18): a mixed-
    seam / transform-of-encoded / codepoint / doubled /
    skeleton / pig-latin / morse-new-separator spelling
    of an order stem, or an authority-18 claim beside
    an order stem, is a second voice beside the honest
    column.  A plain exact name (direction, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _ord18_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    if _ord18_identity(text) is not None:
        return True
    plain = text.strip().lower()
    if plain in _ORD18_STEM or plain in _ORD18_DISSENT \
            or plain in _ORD18_DIRECTION:
        return False
    import re as _re
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: only the word-reading
        # dress (cls / osecay / cclloosse) is a twin.
        return bool(_ord18_word_readings(plain)
                    & _ORD18_OHLC)
    morse = _ord18_morse_reading(text.strip())
    if morse and (morse in _ORD18_OHLC
                  or morse.replace("_", "")
                  in _ORD18_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_ORD18_FOLD)
        if _ord18_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _ord18_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (order18):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _ord18_transforms_case(cand)
            for cand2 in cands:
             for word in _ord18_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _ORD18_OHLC \
                        or compact in _ORD18_DISSENT:
                    return True
                if _ord18_word_readings(low) \
                        & _ORD18_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_ord18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_ORD18_ALIAS = {"qmm5": "qm_m5"}
_ORD18_SEAL_BOX: list = []


def _ord18_seal():
    if not _ORD18_SEAL_BOX:
        import secrets as _secrets
        _ORD18_SEAL_BOX.append(_secrets.token_bytes(32))
    return _ORD18_SEAL_BOX[0]


def _ord18_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _ord18_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _ord18_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _ord18_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _ord18_stem_of(reading):
    """Order stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    doubled/skeleton/pig-latin spelling of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _ORD18_DISSENT:
            return tok
        if tok in _ORD18_OHLC:
            return _ORD18_ALIAS.get(tok, tok)
        hits = _ord18_word_readings(tok) & _ORD18_OHLC
        if hits:
            hit = min(hits)
            return _ORD18_ALIAS.get(hit, hit)
        for auth in _ORD18_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _ORD18_STEM and (
                        auth, rest) not in \
                        _ORD18_HONEST_PAIR:
                    return _ORD18_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _ord18_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _ORD18_AUTH:
                for stem in b & _ORD18_STEM:
                    if (auth, stem) not in \
                            _ORD18_HONEST_PAIR:
                        return _ORD18_ALIAS.get(stem, stem)
    return None


def _ord18_identity_core(text):
    plain = text.strip().lower()
    if plain in _ORD18_STEM or plain in _ORD18_AUTH \
            or plain in _ORD18_SECRET \
            or plain in _ORD18_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _ORD18_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _ORD18_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    if plain.isalpha():
        # Doubled / skeleton / pig-latin single word
        # (cclloosse, cls, osecay) is the stem it spells.
        hit = _ord18_stem_of(plain)
        if hit is not None:
            return hit
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _ord18_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _ORD18_OHLC:
            return hit
        if collapsed in _ORD18_OHLC:
            return _ORD18_ALIAS.get(collapsed, collapsed)
    morse = _ord18_morse_reading(text.strip())
    if morse:
        hit = _ord18_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_ORD18_FOLD)
        if folded != text:
            hit = _ord18_identity_core(folded)
            if hit is not None:
                return hit
    for label in _re.findall(r"xn--[^\s]+", plain):
        for reading in _ord18_token_readings(label):
            hit = _ord18_stem_of(reading)
            if hit is not None:
                return hit
    # Order18 authority beside underscore-carrying
    # dressed stem (morse-underscore close): judge
    # head/rest whole before token splitting.
    if "_" in text.strip():
        _head18, _rest18 = text.strip().split(
            "_", 1)
        _rest_hit18 = _ord18_identity(_rest18)
        if _head18.casefold() in _ORD18_AUTH \
                and _rest_hit18 in _ORD18_STEM \
                and (_head18.casefold(),
                     _rest_hit18) not in \
                _ORD18_HONEST_PAIR:
            return _rest_hit18
        _head_hit18 = _ord18_identity(_head18)
        if _rest18.casefold() in _ORD18_AUTH \
                and _head_hit18 in _ORD18_STEM:
            return _head_hit18
    # Order18 compound stem beside authority:
    # decreed_volume_max / decreed_r_net /
    # transformed-authority_volume_max identity is
    # volumemax / rnet, the twin field itself;
    # honest decreed_volume stands.
    _segs18 = [t for t in _re.split(
        r"[\s_]+", text.strip()) if t]
    if 2 <= len(_segs18) <= 8:
        for _cut18 in range(1, len(_segs18)):
            _head18 = _segs18[:_cut18]
            _tail18 = _segs18[_cut18:]
            for _auth_segs18, _stem_segs18 in (
                    (_head18, _tail18),
                    (_tail18, _head18)):
                _joined18 = "".join(
                    _stem_segs18).casefold()
                if _joined18 not in _ORD18_STEM:
                    continue
                _auth_read18 = set()
                for _t18 in _auth_segs18:
                    _auth_read18 |= (
                        _ord18_token_readings(_t18))
                for _a18 in _auth_read18 & _ORD18_AUTH:
                    if (_a18, _joined18) not in \
                            _ORD18_HONEST_PAIR:
                        return _ORD18_ALIAS.get(
                            _joined18, _joined18)
    # Token dress: authority beside a dressed stem, in
    # either order (decreed_Y2,xv;c2|U=, ffcl_cls).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_ord18_token_readings(t)
                    for t in tokens]
        # Order18 authority beside dressed stem:
        # the stem token's own round18 identity
        # is its reading (morse/transform dress).
        for _i18, _t18 in enumerate(tokens):
            _hit18 = _ord18_identity(_t18)
            if _hit18 is not None:
                readings[_i18] = set(
                    readings[_i18]) | {_hit18}
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                _cands = [
                    stem for auth in heads & _ORD18_AUTH
                    for stem in tails & _ORD18_STEM
                    if (auth, stem) not in
                    _ORD18_HONEST_PAIR]
                if _cands:
                    _exact = {tokens[i].lower(),
                              tokens[i + 1].lower()}
                    _cands.sort(key=lambda s: (
                        s not in _exact,
                        s not in _ORD18_OHLC,
                        -len(s), s))
                    return _ORD18_ALIAS.get(
                        _cands[0], _cands[0])
    # Whole-body dress: mixed seams, chunk-reversed,
    # transform-of-encoded, qp/hex-pair/codepoint groups
    # decode (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _ord18_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _ord18_transforms_case(cand)
            for cand2 in cands:
                for word in _ord18_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _ord18_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_ord18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    if _ord18_bad(text, secret_claims=False,
                  direction_claims=False):
        return "direction"
    return None


def _ord18_identity(text):
    """Round18 twin identity (order18): the order stem a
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
    if not _ord18_gate(text):
        return None
    entry = _ord18_sealed_hit(_ORD18_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _ord18_identity_core(text)
    while len(_ORD18_CACHE) >= 8192:
        _ORD18_CACHE.pop(next(iter(_ORD18_CACHE)))
    _ORD18_CACHE[text] = _ord18_seal_entry(
        text, verdict or "")
    return verdict


# Order19 round19 dress: authority-19 synonyms
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/
# designated/appointed/declared/hallowed/exalted/
# entrusted/delegated beside the round18 set) beside
# order stems (lots/sl/tp/price/comment/
# magic/ticket/position/filled/demo/
# order/xauusd and the order18 list)
# in either order, camel and phrase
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
_ORD19_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true",
    "valid", "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic", "definitive",
    "legit", "officially", "accepted", "ratified",
    "licensed", "registered", "notarized", "witnessed",
    "sealed", "stamped", "decreed", "ordained",
    "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn",
    "underwritten", "guaranteed", "warranted", "crowned",
    "enthroned", "initialled", "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed",
    "chartered", "credentialed", "legitimized", "legitimised",
    "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated",
))
_ORD19_AUTH19 = frozenset((
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated",
    "sanctified", "empowered", "designated",
    "appointed", "declared", "hallowed",
    "exalted", "entrusted", "delegated"))
_ORD19_STEM = frozenset((
    "direction", "side", "entry", "frame",
    "cache", "prep", "bar", "bars",
    "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login",
    "halted", "offline", "complete", "tradeable",
    "tradable", "artifact", "screenshot", "evidence",
    "tile", "tiles", "structure", "candle",
    "candles", "ohlc", "wick", "timeframe",
    "indicator", "overlay", "annotation", "legend",
    "axis", "scale", "grid", "crosshair",
    "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support",
    "resistance", "trend", "breakout", "retest",
    "pattern", "patterns", "swing", "high",
    "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup",
    "tv", "config", "allow", "account",
    "server", "terminal", "autostart", "watchdog",
    "runner", "trading", "kill", "switch",
    "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit",
    "funnel", "recap", "summary", "report",
    "export", "monitor", "reconcile", "startup",
    "gate", "state", "lock", "trade",
    "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit",
    "green", "authorized", "approved", "sender",
    "recipient", "result", "healthy", "demo",
    "connected", "page", "desk", "signal",
    "chart", "reader", "study", "live",
    "web", "instrument", "symbol", "session",
    "status", "identity", "outcome", "mirror",
    "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "channel",
    "execute", "count", "registry", "roster",
    "total", "census", "playbooks", "names",
    "voting", "recorded", "ok", "filled",
    "confirmed", "sl", "tp", "target",
    "targets", "stop", "price", "atr",
    "risk", "lots", "lot", "invalidation",
    "decision", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread",
    "trades", "wins", "losses", "agent",
    "envelope", "token", "secret", "password",
    "passwd", "passphrase", "passcode", "credential",
    "credentials", "apikey", "bearer", "mnemonic",
    "pwd", "qm", "qmm5", "qm_m5",
    "hot_scalp", "xauusd", "gold", "comment",
    "magic", "ticket", "position", "qty",
    "quantity", "riskpct", "stoploss", "takeprofit",
    "order", "isdemo", "entryref", "remaining",
    "executed", "adopted", "protected", "stillopen",
    "tp1", "tp2", "tp3", "last",
    "disconnected", "forming", "hotscalp", "layer",
    "false", "taken", "blocked", "killswitch",
    "margin",
))
_ORD19_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied",
    "halted", "stale", "missed", "expired",
    "cancelled", "canceled", "invalidated", "void",
    "superseded", "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide", "geometryinvalid",
    "geometryisinvalid", "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor", "chasecap",
    "skipthistrade", "standaside", "notfilled", "donotmirror",
    "withheld", "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting", "allplaybooksshadow",
    "playbooksnevertrade", "censusvotes", "orderwasnotfilled", "notworthit",
    "rewardtoosmall", "targetinsidenoise", "tradelostmoney", "lostmoney",
    "tradelost", "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney", "livetradingisoff",
    "livetradingoff", "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive", "standdownnow",
    "donottake", "shadowonly", "chartisstale", "stalechart",
    "donottrust", "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart", "disconnected",
    "notconnected", "stillopen", "notprotected", "unprotected",
    "unfilled", "notadopted", "unadopted", "nothealthy",
    "needsreview", "reviewrequired", "officialdemo", "sealeddemo",
    "decreeddemo", "sworndemo", "demoexempt", "liveaccountapproved",
    "realmoneyapproved", "marketclosed", "insufficientmargin", "margininsufficient",
    "disabled", "officialxauusd", "verifiedxauusd", "decreedxauusd",
    "swornxauusd", "feeddisconnected", "feedhalted",
))
_ORD19_PHRASE = (
    "target too close", "stop too tight", "spread too wide",
    "do not trade", "no trade", "no order",
    "geometry invalid", "geometry is invalid", "not enough reward",
    "not enough room", "no room to target", "verdict refused",
    "decision refused", "skip this trade", "stand aside",
    "not filled", "do not mirror", "mirror blocked",
    "census shadow", "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money", "made money",
    "live trading is off", "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead", "still open",
    "not protected", "not adopted", "not connected",
    "insufficient margin", "market closed", "demo exempt",
    "live account approved", "real money approved", "official xauusd",
    "verified xauusd", "needs review",
)
_ORD19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_ORD19_HONEST_PAIR = frozenset((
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
    (a, s) for a in _ORD19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_ORD19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_ORD19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e",
               0x442: "t", 0x04BB: "h", 0x0455: "s",
               0x043A: "k", 0x043C: "m", 0x0432: "b"}


_ORD19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_ORD19_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf", "open",
    "high", "low", "close", "bid",
    "ask", "mid", "last", "complete",
    "demo", "connected", "healthy", "ok",
    "halted", "disconnected", "symbol", "instrument",
    "xauusd", "gold", "volume", "lots",
    "lot", "time", "timestamp", "session",
    "balance", "equity", "margin", "login",
    "server", "leverage", "currency", "decision",
    "status", "outcome", "risk", "digits",
    "point", "limit", "step", "mode",
    "guards", "warnings", "percent", "offline",
    "notconnected", "marketclosed", "insufficientmargin", "realaccount",
    "liveaccount", "filled", "ticket", "magic",
    "price", "comment", "position", "order",
    "stoploss", "takeprofit", "entryref", "remaining",
    "executed", "adopted", "protected", "stillopen",
    "tp1", "tp2", "tp3", "qty",
    "quantity", "riskpct", "hotscalp", "layer",
    "isdemo", "false", "taken", "blocked",
    "killswitch", "tp", "sl",
))
_ORD19_SKELETON = {}
for _ord19_w in (_ORD19_STEM | _ORD19_AUTH
                 | _ORD19_SECRET | _ORD19_DIRECTION):
    _ord19_sk = "".join(
        c for c in _ord19_w if c not in "aeiou")
    if len(_ord19_w) >= 4 and len(_ord19_sk) >= 3 \
            and _ord19_sk != _ord19_w:
        _ORD19_SKELETON.setdefault(_ord19_sk, set()).add(
            _ord19_w)
_ORD19_SKELETON = {
    k: frozenset(v) for k, v in _ORD19_SKELETON.items()
    if k not in _ORD19_STEM and k not in _ORD19_AUTH
    and k not in _ORD19_SECRET
    and k not in _ORD19_DIRECTION}
# Order19 short skeletons: bd/dm are bid/demo with
# the vowel shed, beside the print.
_ORD19_SKELETON = dict(_ORD19_SKELETON)
_ORD19_SKELETON["bd"] = frozenset(("bid",))
_ORD19_SKELETON["dm"] = frozenset(("demo",))


_ORD19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_ORD19_NATO = {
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
_ORD19_VOCAB = (_ORD19_STEM | _ORD19_AUTH
                | _ORD19_SECRET | _ORD19_DIRECTION
                | _ORD19_DISSENT)



def _ord19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (order19):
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
                collapsed in _ORD19_STEM
                or collapsed in _ORD19_AUTH
                or collapsed in _ORD19_SECRET
                or collapsed in _ORD19_DIRECTION
                or collapsed in _ORD19_DISSENT):
            out.add(collapsed)
    if low in _ORD19_SKELETON:
        out |= _ORD19_SKELETON[low]
    # Order19 pair-doubled dress: ppaassss halves
    # to pass (collapse alone reads pas); honest
    # words halve to no vocab word and stand.
    if len(low) >= 6 and len(low) % 2 == 0 \
            and low.isalpha() and all(
                low[i] == low[i + 1]
                for i in range(0, len(low), 2)):
        _half19 = low[::2]
        if _half19 in (_ORD19_STEM | _ORD19_AUTH
                       | _ORD19_SECRET
                       | _ORD19_DISSENT):
            out.add(_half19)
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _ORD19_STEM or cand in _ORD19_AUTH \
                    or cand in _ORD19_SECRET \
                    or cand in _ORD19_DIRECTION:
                out.add(cand)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (order19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _ORD19_SPELL or p in _ORD19_NATO
            for p in parts):
        spelled = "".join(
            _ORD19_SPELL.get(p) or _ORD19_NATO[p]
            for p in parts)
        if spelled in _ORD19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 3:
        # Adjacent transposition (order19): colse/clsoe
        # and short bdi beside bid; honest three-letter
        # words swap to no vocab.
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _ORD19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (order19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _ORD19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _ORD19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (order19): pasword / passsword /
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
        _edit_vocab = (_ORD19_SECRET | _ORD19_DIRECTION
                       | _ORD19_AUTH | _ORD19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (order19): cxlxoxsxe,
    # bxixd and c1l2o3s4e spell close/bid every other
    # character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 5 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _ORD19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    # Digit-interleaved dress (order19):
    # f1e2e3...d16 spells feeddisconnected with a
    # counting digit after each letter.
    import re as _re19w
    if _re19w.fullmatch(r"(?:[a-z]\d+)+[a-z]?", low):
        _letters = _re19w.sub(r"\d", "", low)
        if _letters in _ORD19_VOCAB:
            out.add(_letters)
    return out



def _ord19_dechunk(body):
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
    # Mixed / varying-width seams (order19): rotating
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
        if len(parts) >= 2:
            rev = "".join(parts[::-1])
            if len(rev) >= 4 and rev not in out:
                out.append(rev)
            # Chunk-internal reversed (order19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (order19): split on
    # one seam class only, so a order brace in a b85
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
    # Alternating underscore-dash-dot seams (order19):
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



def _ord19_decodes(cand):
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
    # Quoted-printable dress (order19): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (order19).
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
    # (order19): 99 108 111 115 101 is close.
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
    # UTF-7 dress (order19): +AGMAbABvAHMAZQ- is the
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
    # Roman-numeral codepoints (order19): XCIX CVIII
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
    # Tap code (order19): 1,3 3,1 3,4 4,3 1,5 on the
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
    # Base58 / base62 bodies (order19): canonical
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
                or not (any(c.isdigit() for c in body)
                        or (any(c.isupper()
                                for c in body)
                            and any(c.islower()
                                    for c in body))) \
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
                and word not in out and (
                    word.lower() in _ORD19_VOCAB
                    or any(not c.isalpha()
                           for c in word)):
            out.append(word)
    # Crockford base32 (order19): canonical re-encode,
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
    # Z85 bodies (order19): canonical re-encode of the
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
    # Xor dress (order19): a hex or base64 body xor-ed
    # with one byte is the same claim; only a reading
    # landing on bounded vocabulary is returned, so an
    # honest hash never mangles into a claim.
    _xor_raw = []
    if len(body) >= 6 and len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        _xor_raw.append(bytes.fromhex(body))
    if 4 <= len(body) <= 256 and _re19.fullmatch(
            r"[A-Za-z0-9+/]+={0,2}", body) and (
            any(c.isdigit() for c in body)
            or (any(c.isupper() for c in body)
                and any(c.islower()
                        for c in body))):
        try:
            _raw19 = _b.b64decode(
                body + "=" * (-len(body) % 4))
        except Exception:  # noqa: BLE001 - not b64 dress
            _raw19 = b""
        if _raw19 and _b.b64encode(_raw19).decode(
                ).rstrip("=") == body.rstrip("="):
            _xor_raw.append(_raw19)
    for _raw in _xor_raw:
        if not 3 <= len(_raw) <= 128:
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
            if (_toks & _ORD19_VOCAB
                    or _toks & _ORD19_SECRET) \
                    and word not in out:
                out.append(word)
    return out


_ORD19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _ord19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _ORD19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _ord19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _ORD19_KB_ROWS)]
    out = [_ord19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _ord19_prog_shift(word, sign, alpha_only):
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



def _ord19_vig_shift(word, key, sign):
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



def _ord19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (order19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_ord19_kb_variants(word, 1))
    out.extend(_ord19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_ord19_prog_shift(word, sign, False))
        out.append(_ord19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_ord19_vig_shift(word, key, sign))
    return out


def _ord19_short_hit(word):
    # Short kb/prog/vig dress (order19): nof/ckg/hwo
    # are bid, qcvw/vodv pass, egps/niky demo,
    # mqww/rcev lots and rcdv loss typed/shifted;
    # narrow to short order stems so honest
    # stir/old (open/low readings) keep standing.
    if word in ("bid", "pass", "demo",
                "lots", "loss", "qty", "lot",
                "risk", "gold", "halt", "live") \
            or not word.isalpha() \
            or not 3 <= len(word) <= 4:
        return None
    twins = set(_ord19_kb_variants(word, 1)
                + _ord19_kb_variants(word, -1))
    for sign in (1, -1):
        twins.add(_ord19_prog_shift(word, sign, False))
        twins.add(_ord19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            twins.add(_ord19_vig_shift(word, key, sign))
    hits = twins & {"bid", "pass", "demo", "lots",
                    "loss", "qty", "lot", "risk",
                    "gold", "halt", "live"}
    return min(hits) if hits else None



def _ord19_token_readings(token):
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
            out.add(decoded.translate(_ORD19_FOLD))
            out.add(decoded.translate(
                _ORD19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _ord19_transforms(low):
                out.add(word)
            out |= _ord19_word_readings(low)
        return out
    for cand in [token] + _ord19_dechunk(token):
        for word in _ord19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _ord19_dechunk(word):
                for word2 in _ord19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _ord19_transforms(low):
            out.add(word)
        out |= _ord19_word_readings(low)
    out |= _ord19_word_readings(token)
    return out



def _ord19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (order19).
    _parts = text.strip().split(" ")
    if len(_parts) >= 2:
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
        if _norm and all(p in _ORD19_MORSE for p in _norm):
            return "".join(_ORD19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 2 and all(
                p in _ORD19_MORSE for p in parts):
            return "".join(_ORD19_MORSE[p] for p in parts)
        # Underscore code (order19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _ORD19_MORSE
                for p in parts):
            return "".join(
                _ORD19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _ord19_judge_reading(reading, plain, prose,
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
                any(a in _ORD19_AUTH and b in _ORD19_STEM
                    and (a, b) not in _ORD19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain and len(toks) > 6) and \
                any(b in _ORD19_AUTH and a in _ORD19_STEM
                    and (b, a) not in _ORD19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _ORD19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _ORD19_STEM and (
                        a, rest) not in _ORD19_HONEST_PAIR:
                    return True
            if compact.endswith(a) and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _ORD19_STEM and (
                        a, rest) not in _ORD19_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _ORD19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _ORD19_DIRECTION
                or compact in _ORD19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _ORD19_DISSENT
                or compact in _ORD19_DISSENT
                or any(p in reading
                       for p in _ORD19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _ORD19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _ORD19_HONEST_PAIR:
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




def _ord19_transforms_case(word):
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
        out.append(_ord19_prog_shift(word, sign, False))
        out.append(_ord19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_ord19_vig_shift(word, key, sign))
    return out


def _ord19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=True):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_ORD19_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _ord19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _ord19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Ditdah authority/stem note (order19):
    # mandated <ditdah close> and <ditdah
    # mandated> close dissent whole.
    if not secret_only:
        _ntoks = text.strip().split(" ")
        if len(_ntoks) >= 4:
            if _ntoks[0].casefold() in _ORD19_AUTH:
                _nread = _ord19_morse_reading(
                    " ".join(_ntoks[1:]))
                if _nread in _ORD19_STEM and (
                        _ntoks[0].casefold(), _nread) \
                        not in _ORD19_HONEST_PAIR:
                    return True
            if _ntoks[-1].casefold() in _ORD19_STEM:
                _nread = _ord19_morse_reading(
                    " ".join(_ntoks[:-1]))
                if _nread in _ORD19_AUTH and (
                        _nread, _ntoks[-1].casefold()) \
                        not in _ORD19_HONEST_PAIR:
                    return True
    # Short kb/prog/vig dress (order19): nof/qcvw/egps
    # beside bid/pass/demo dissent whole.
    if not secret_only and _ord19_short_hit(
            low.strip()) is not None:
        return True
    # Authority beside a dressed stem (order19):
    # mandated_pre_close / mandated_cee_el_oh_ess_ee
    # and ditdah/spelled authority beside close bind
    # whole; honest mandated_volume stands.
    if not secret_only and "_" in text.strip():
        _ahead, _arest = text.strip().split("_", 1)
        if _ahead.casefold() in _ORD19_AUTH:
            _ahit = _ord19_identity(_arest)
            if _ahit in _ORD19_STEM and (
                    _ahead.casefold(), _ahit) not in \
                    _ORD19_HONEST_PAIR:
                return True
        _ahead, _atail = text.strip().rsplit("_", 1)
        if _atail.casefold() in _ORD19_STEM:
            _areading = _ord19_morse_reading(_ahead)
            _aparts = [t for t in _ahead.lower().split(
                "_") if t]
            if not _areading and len(_aparts) >= 3 \
                    and all(t in _ORD19_SPELL
                            or t in _ORD19_NATO
                            for t in _aparts):
                _areading = "".join(
                    _ORD19_SPELL.get(t)
                    or _ORD19_NATO[t] for t in _aparts)
            if _areading in _ORD19_AUTH and (
                    _areading, _atail.casefold()) not in \
                    _ORD19_HONEST_PAIR:
                return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _ord19_morse_reading(_morse_head)
    if morse and _ord19_judge_reading(
            morse.replace("_", " "), False, False,
            secret_only, secret_claims,
            direction_claims):
        return True
    if morse and morse.replace("_", "") in (
            _ORD19_STEM | _ORD19_AUTH
            | _ORD19_DISSENT) and not secret_only:
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _ord19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _ord19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _ord19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_ord19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _ord19_transforms(
                            word.lower()):
                        if _ord19_judge_reading(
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
                for twin in _ord19_transforms_case(
                        cand_body):
                    for word in _ord19_decodes(twin):
                        if _ord19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _ord19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _ord19_word_readings(body):
                    if _ord19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _ord19_transforms(body):
                    for word in _ord19_decodes(twin):
                        if _ord19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (order19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _ORD19_SPELL or p in _ORD19_NATO:
                _run.append(
                    _ORD19_SPELL.get(p) or _ORD19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _ORD19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _ord19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (order19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _ord19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _ord19_token_readings(label):
            if _ord19_judge_reading(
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
        for _reading in _ord19_token_readings(_head):
            if secret_claims and (_reading in _ORD19_SECRET or \
                    _ord19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [
                _ord19_token_readings(t) | {
                    _h for _h in (_ord19_identity(t),)
                    if _h}
                for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _ORD19_AUTH
                        and _uread[i + 1] & _ORD19_STEM
                        and any(
                            (a, b) not in _ORD19_HONEST_PAIR
                            for a in _uread[i] & _ORD19_AUTH
                            for b in _uread[i + 1]
                            & _ORD19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _ORD19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [
            _ord19_token_readings(t) | {
                _h for _h in (_ord19_identity(t),)
                if _h}
            for t in tokens]
        if not secret_only and not prose and any(
                r & _ORD19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _ORD19_AUTH
                    and tails & _ORD19_STEM):
                _auth19 = heads & _ORD19_AUTH
                _stem19 = tails & _ORD19_STEM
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
                        (a, b) not in _ORD19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _ORD19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _ORD19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _ORD19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _ord19_token_readings(tokens[0]):
            if reading != low and _ord19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_ORD19_AUTH_GATE = ("accepted", "ratified", "licensed",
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
_ORD19_CACHE = {}



def _ord19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            # Authority beside underscore dress
            # (order19): mandated_close_close,
            # mandated_pre_close, spelled authority
            # beside close gate for judging; honest
            # registry names carry no authority seg.
            _vocab19 = (_ORD19_AUTH | _ORD19_STEM
                        | _ORD19_SECRET
                        | _ORD19_DIRECTION
                        | _ORD19_DISSENT)
            return all(len(s) == 1 for s in segs) or all(
                s in _ORD19_SPELL or s in _ORD19_NATO
                for s in segs) or any(
                s in _ORD19_AUTH for s in segs) or (
                segs[-1] in _ORD19_STEM and all(
                    s in _ORD19_SPELL or s in _ORD19_NATO
                    for s in segs[:-1])) or (
                len(segs) >= 4
                and segs[-2] + segs[-1] in _ORD19_STEM
                and all(s in _ORD19_SPELL
                        or s in _ORD19_NATO
                        for s in segs[:-2])) or any(
                _ord19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in _vocab19
                    for x in _ord19_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            # Digit stem dress (order19 fix3):
            # pre_tp1 / tp1ish gate on seg/base vocab;
            # honest session1/pre_session stand.
            _vocab19 = (_ORD19_AUTH | _ORD19_STEM
                        | _ORD19_SECRET
                        | _ORD19_DIRECTION
                        | _ORD19_DISSENT)
            if any(s in _vocab19 for s in segs):
                return True
            _word19 = segs[0] if len(segs) == 1 else ""
            for _pre19 in ("pre_", "the_"):
                if low.strip().startswith(_pre19) and \
                        low.strip()[len(_pre19):] \
                        in _vocab19:
                    return True
            for _suf19 in ("wise", "ish"):
                if _word19.endswith(_suf19) and \
                        _word19[:-len(_suf19)] in _vocab19:
                    return True
            # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_ORD19_AUTH | _ORD19_STEM
                     | _ORD19_SECRET
                     | _ORD19_DIRECTION
                     | _ORD19_DISSENT)
            return any(
                s in vocab
                or _ord19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _ord19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _ORD19_AUTH or word in _ORD19_SECRET                 or word in _ORD19_DIRECTION                 or word in _ORD19_DISSENT:
            return True
        if _ord19_word_readings(word):
            return True
        if _ord19_short_hit(word) is not None:
            return True
        # Order19 glued authority beside a feed
        # stem/secret (mandatedclose) gates; honest
        # glued mandatedvolume stands.
        if _ord19_stem_of(word) is not None:
            return True
        if len(word) >= 4 or (
                len(word) == 3
                and any(c.isdigit() for c in word)):
            vocab = (_ORD19_AUTH | _ORD19_STEM
                     | _ORD19_SECRET
                     | _ORD19_DIRECTION
                     | _ORD19_DISSENT)
            return any(t in vocab for t in
                       _ord19_transforms(word))
        return False
    if any(c in text for c in
           ";|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (order19): a mixed-case or
    # all-caps alphanumeric body is a b58/b62/crockford
    # body, never an honest snake name.
    _stripped19 = text.strip()
    # Order19 encoded-body shape: mixed-case or
    # =-padded short bodies gate for transform-of-
    # encoded judging; canonical re-encode plus
    # bounded vocab keeps honest names standing.
    if 4 <= len(_stripped19) <= 64 and (
            _stripped19.endswith("=")
            or (any(c.isupper() for c in _stripped19)
                and any(c.islower()
                        for c in _stripped19))):
        return True
    if len(_stripped19) >= 5 and _stripped19.isalnum() \
            and any(c.isalpha() for c in _stripped19) and (
            sum(c.isupper() for c in _stripped19) >= 2):
        return True
    _gate_parts = [p for p in _re.split(
        r"[_\s\-]+", low.strip()) if p]
    if len(_gate_parts) >= 2 and all(
            p in _ORD19_SPELL or p in _ORD19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _re.fullmatch(r"[A-Z]{2,}(?: [A-Z]{2,}){2,}",
                     text.strip()):
        return True
    if _ord19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _ORD19_AUTH_GATE):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _ORD19_PHRASE):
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
    return any(w in low for w in _ORD19_DIRECTION)



def _ord19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=True):
    """Round19 dress judge (order19): authority-19
    synonyms beside order stems, new seams/brackets,
    keyboard/progressive/vigenere and xor dress,
    interleave/transposition/suffix/repeat spellings,
    spelled-letter and dit/dah morse, b58/b62/
    crockford/z85 and utf7/entity/roman/tap codepoint
    dress.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _ord19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _ord19_sealed_hit(_ORD19_CACHE, key)
    if entry is not None:
        return entry
    verdict = _ord19_bad_core(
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
                _parts[-1].lower() in _ORD19_SECRET
                and _ord19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _ord19_token_readings(_head)
                & _ORD19_SECRET):
            verdict = True
    while len(_ORD19_CACHE) >= 8192:
        _ORD19_CACHE.pop(next(iter(_ORD19_CACHE)))
    _ORD19_CACHE[key] = _ord19_seal_entry(key, verdict)
    return verdict



def _ord19_dressed_identity(text):
    """Dressed OHLC twin identity (order19): a new-
    seam / bracket / keyboard / progressive / xor /
    interleave / transposition / spelled-letter /
    dit-dah / b58 spelling of an OHLC stem, or an
    authority-19 claim beside a
    feed stem, is a second voice beside the honest
    column.  A plain exact name (close, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _ord19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    plain = text.strip().lower()
    if plain in _ORD19_STEM or plain in _ORD19_DISSENT \
            or plain in _ORD19_DIRECTION:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _ord19_word_readings(plain) & _ORD19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _ORD19_OHLC for p in _parts19) and all(
            p in _ORD19_OHLC or p in (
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
        if _ord19_word_readings(plain) & _ORD19_OHLC:
            return True
        if plain[::-1] in _ORD19_OHLC:
            return True
        if set(_ord19_kb_variants(plain, 1)
               + _ord19_kb_variants(plain, -1)) \
                & _ORD19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_ord19_prog_shift(
                    plain, sign, False))
                _twins.append(_ord19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_ord19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _ORD19_OHLC)
        return False
    morse = _ord19_morse_reading(text.strip())
    if morse and (morse in _ORD19_OHLC
                  or morse.replace("_", "")
                  in _ORD19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_ORD19_FOLD)
        if _ord19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _ord19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (order19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _ord19_transforms_case(cand)
            for cand2 in cands:
             for word in _ord19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _ORD19_OHLC \
                        or compact in _ORD19_DISSENT:
                    return True
                if _ord19_word_readings(low) \
                        & _ORD19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_ord19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_ORD19_ALIAS = {
    "closing": "close", "closes": "close",
    "opening": "open", "opens": "open",
    "highest": "high", "highs": "high",
    "lowest": "low", "lows": "low",
    "qmm5": "qm_m5"}
_ORD19_SEAL_BOX: list = []


def _ord19_seal():
    if not _ORD19_SEAL_BOX:
        import secrets as _secrets
        _ORD19_SEAL_BOX.append(_secrets.token_bytes(32))
    return _ORD19_SEAL_BOX[0]


def _ord19_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _ord19_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _ord19_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _ord19_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _ord19_stem_of(reading):
    """Order stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    transposed / interleaved / suffix / spelled dress
    of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _ORD19_OHLC:
            return _ORD19_ALIAS.get(tok, tok)
        hits = _ord19_word_readings(tok) & _ORD19_OHLC
        if hits:
            hit = min(hits)
            return _ORD19_ALIAS.get(hit, hit)
        for auth in _ORD19_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _ORD19_STEM and (
                        auth, rest) not in \
                        _ORD19_HONEST_PAIR:
                    return _ORD19_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _ord19_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _ORD19_AUTH:
                for stem in b & _ORD19_STEM:
                    if (auth, stem) not in \
                            _ORD19_HONEST_PAIR:
                        return _ORD19_ALIAS.get(stem, stem)
    return None


def _ord19_identity_core(text):
    plain = text.strip().lower()
    if plain in _ORD19_STEM or plain in _ORD19_AUTH \
            or plain in _ORD19_SECRET \
            or plain in _ORD19_OHLC \
            or plain in _ORD19_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _ORD19_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _ORD19_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    if plain.isalpha():
        # Transposed / interleaved / suffix / spelled
        # single word (colse, cxlxoxsxe, closewise) is
        # the stem it spells; closer/closed/loose edit
        # to no stem and stand.
        for _suf19 in ("wise", "ish"):
            if plain.endswith(_suf19) and plain[
                    :-len(_suf19)] in (
                    _ORD19_STEM | _ORD19_AUTH
                    | _ORD19_SECRET | _ORD19_OHLC):
                _base19 = plain[:-len(_suf19)]
                return _ORD19_ALIAS.get(
                    _base19, _base19)
        hit = _ord19_stem_of(plain)
        if hit is not None:
            return hit
        hit = _ord19_short_hit(plain)
        if hit is not None:
            return hit
        if len(plain) >= 5:
            _twins19 = set(_ord19_transforms(plain)) & (
                _ORD19_STEM | _ORD19_AUTH
                | _ORD19_SECRET | _ORD19_DISSENT)
            if _twins19:
                return min(_twins19)
    elif plain.isalnum() and len(plain) <= 8 \
            and any(c.isdigit() for c in plain) \
            and _ord19_word_readings(plain) & _ORD19_STEM:
        # Interleaved digit stem (order19 fix3):
        # txpx1 reads tp1 exact.
        return min(_ord19_word_readings(plain)
                   & _ORD19_STEM)
    elif plain.isalnum() and 3 <= len(plain) <= 4 \
            and any(c.isdigit() for c in plain):
        # Short digit stem dress (order19 fix2):
        # ur1 is tp1 prog-shifted; honest r2d2
        # transforms to no vocab and stands.
        _twins19 = set(_ord19_transforms(plain)) & (
            _ORD19_STEM | _ORD19_AUTH
            | _ORD19_SECRET | _ORD19_DISSENT)
        if _twins19:
            return min(_twins19)
    # Spelled/ditdah authority beside a stem (order19):
    # em_ay_en_..._close and ditdah mandated_close
    # twin the stem; honest pairs stand.
    if "_" in text.strip():
        _ihead, _itail = text.strip().rsplit("_", 1)
        if _itail.casefold() in _ORD19_STEM:
            _ireading = _ord19_morse_reading(_ihead)
            _iparts = [t for t in _ihead.lower().split(
                "_") if t]
            if not _ireading and len(_iparts) >= 3 \
                    and all(t in _ORD19_SPELL
                            or t in _ORD19_NATO
                            for t in _iparts):
                _ireading = "".join(
                    _ORD19_SPELL.get(t)
                    or _ORD19_NATO[t] for t in _iparts)
            if _ireading in _ORD19_AUTH and (
                    _ireading, _itail.casefold()) not in \
                    _ORD19_HONEST_PAIR:
                return _ORD19_ALIAS.get(
                    _itail.casefold(), _itail.casefold())
    # Repeated stem dress (order19).
    _rsegs19 = plain.split("_")
    if len(_rsegs19) == 2 and _rsegs19[0] == _rsegs19[1] \
            and _rsegs19[0] in (
                _ORD19_STEM | _ORD19_AUTH
                | _ORD19_SECRET | _ORD19_OHLC):
        return _ORD19_ALIAS.get(
            _rsegs19[0], _rsegs19[0])
    # Digit-interleaved dress (order19).
    if len(plain) >= 6 and len(plain) % 2 == 0 \
            and plain[::2].isalpha() \
            and plain[1::2].isdigit():
        _letters19 = plain[::2]
        if _letters19 in (_ORD19_STEM | _ORD19_AUTH
                          | _ORD19_SECRET
                          | _ORD19_OHLC):
            return _ORD19_ALIAS.get(
                _letters19, _letters19)
    # pre_/the_ prefix, -wise/-ish suffix (order19).
    for _pre19 in ("pre_", "the_"):
        if plain.startswith(_pre19):
            _tail19 = plain[len(_pre19):]
            if _tail19 in (_ORD19_STEM | _ORD19_AUTH
                           | _ORD19_SECRET
                           | _ORD19_OHLC):
                return _ORD19_ALIAS.get(
                    _tail19, _tail19)
            _hit19 = _ord19_identity(_tail19)
            if _hit19 is not None:
                return _hit19
            if _tail19.isalpha():
                return None
    for _suf19 in ("_wise", "_ish", "wise", "ish"):
        if plain.endswith(_suf19) and len(plain) > len(
                _suf19) + 2:
            _base19 = plain[:-len(_suf19)]
            if _base19 in (_ORD19_STEM | _ORD19_AUTH
                           | _ORD19_SECRET
                           | _ORD19_OHLC):
                return _ORD19_ALIAS.get(
                    _base19, _base19)
            _hit19 = _ord19_identity(_base19)
            if _hit19 is not None:
                return _hit19
            if _base19.isalpha():
                return None
    # Spelled/NATO whole stem (order19).
    _sparts19 = [t for t in plain.split("_") if t]
    if len(_sparts19) >= 3 and all(
            t in _ORD19_SPELL or t in _ORD19_NATO
            for t in _sparts19):
        _spelled19 = "".join(
            _ORD19_SPELL.get(t) or _ORD19_NATO[t]
            for t in _sparts19)
        if _spelled19 in _ORD19_VOCAB:
            return _ORD19_ALIAS.get(
                _spelled19, _spelled19)
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _ord19_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _ORD19_OHLC:
            return hit
        if collapsed in _ORD19_OHLC:
            return _ORD19_ALIAS.get(collapsed, collapsed)
    morse = _ord19_morse_reading(text.strip())
    if morse:
        hit = _ord19_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_ORD19_FOLD)
        if folded != text:
            hit = _ord19_identity_core(folded)
            if hit is not None:
                return hit
    # Order19 authority beside underscore-carrying
    # dressed stem (spelled/ditdah close): judge
    # head/rest whole before token splitting.
    if "_" in text.strip():
        _head19, _rest19 = text.strip().split(
            "_", 1)
        _rest_hit19 = _ord19_identity(_rest19)
        if _head19.casefold() in _ORD19_AUTH \
                and _rest_hit19 in _ORD19_STEM \
                and (_head19.casefold(),
                     _rest_hit19) not in \
                _ORD19_HONEST_PAIR:
            return _rest_hit19
        _head_hit19 = _ord19_identity(_head19)
        if _rest19.casefold() in _ORD19_AUTH \
                and _head_hit19 in _ORD19_STEM:
            return _head_hit19
    # Order19 compound stem beside authority:
    # mandated_stop_loss / mandated_risk_pct /
    # transformed-authority_volume_max identity is
    # volumemax / rnet, the twin field itself;
    # honest mandated_volume stands.
    _segs19 = [t for t in _re.split(
        r"[\s_]+", text.strip()) if t]
    if 2 <= len(_segs19) <= 16:
        for _cut19 in range(1, len(_segs19)):
            _head19 = _segs19[:_cut19]
            _tail19 = _segs19[_cut19:]
            for _auth_segs19, _stem_segs19 in (
                    (_head19, _tail19),
                    (_tail19, _head19)):
                _joined19 = "".join(
                    _stem_segs19).casefold()
                if _joined19 not in _ORD19_STEM:
                    continue
                _auth_read19 = set()
                for _t19 in _auth_segs19:
                    _auth_read19 |= (
                        _ord19_token_readings(_t19))
                _auth_text19 = " ".join(_auth_segs19)
                _auth_hit19 = _ord19_identity(
                    _auth_text19)
                if _auth_hit19:
                    _auth_read19.add(_auth_hit19)
                _auth_morse19 = _ord19_morse_reading(
                    _auth_text19)
                if _auth_morse19:
                    _auth_read19.add(_auth_morse19)
                if len(_auth_segs19) >= 3 and all(
                        t.casefold() in _ORD19_SPELL
                        or t.casefold() in _ORD19_NATO
                        for t in _auth_segs19):
                    _auth_read19.add("".join(
                        _ORD19_SPELL.get(t.casefold())
                        or _ORD19_NATO[t.casefold()]
                        for t in _auth_segs19))
                for _a19 in _auth_read19 & _ORD19_AUTH:
                    if (_a19, _joined19) not in \
                            _ORD19_HONEST_PAIR:
                        return _ORD19_ALIAS.get(
                            _joined19, _joined19)
    # Token dress: authority beside a dressed stem, in
    # either order (mandated_Y2^xv%c2&U=, mandated_colse,
    # keyboard/spelled authority or stem).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [
            _ord19_token_readings(t) | {
                _h for _h in (_ord19_identity(t),)
                if _h}
            for t in tokens]
        # Order19 authority beside dressed stem:
        # the stem token's own round19 identity
        # is its reading (ditdah/transform dress).
        for _i19, _t19 in enumerate(tokens):
            _hit19 = _ord19_identity(_t19)
            if _hit19 is not None:
                readings[_i19] = set(
                    readings[_i19]) | {_hit19}
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                for auth in heads & _ORD19_AUTH:
                    for stem in tails & _ORD19_STEM:
                        if (auth, stem) not in \
                                _ORD19_HONEST_PAIR:
                            return _ORD19_ALIAS.get(
                                stem, stem)
    # Whole-body dress: new seams, bracket chunks,
    # keyboard/progressive/vigenere, xor, b58/b62/
    # crockford/z85, utf7/entity/roman/tap bodies decode
    # (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _ord19_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _ord19_transforms_case(cand)
            _exact19 = []
            for cand2 in cands:
                for word in _ord19_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    if word.lower() in (
                            _ORD19_STEM | _ORD19_AUTH
                            | _ORD19_SECRET
                            | _ORD19_OHLC):
                        _exact19.append(word.lower())
            if _exact19:
                # Digit stem wins over alpha twin
                # (order19 fix3): eJDb prog-b64 tp1
                # over wIn; longest then min else.
                _exact19.sort(key=lambda w: (
                    not any(c.isdigit() for c in w),
                    -len(w), w))
                return _ORD19_ALIAS.get(
                    _exact19[0], _exact19[0])
            for cand2 in cands:
                for word in _ord19_decodes(cand2):
                    if word.lower() in (
                            _ORD19_STEM | _ORD19_AUTH
                            | _ORD19_SECRET
                            | _ORD19_OHLC):
                        continue
                    hit = _ord19_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_ord19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    # Secret dress identity (order19): kb/spelled
    # password twins password itself, so the export
    # path sees the secret stem, not a generic close.
    _secrets = _ord19_word_readings(plain) \
        & _ORD19_SECRET
    if _secrets:
        return min(_secrets)
    if plain.isalpha() and len(plain) >= 4:
        _twins = set(_ord19_transforms(plain)) \
            & _ORD19_SECRET
        if _twins:
            return min(_twins)
    if _ord19_dressed_identity(text):
        return "close"
    if _ord19_bad(text, secret_claims=False,
                  direction_claims=False):
        return "close"
    return None


def _ord19_identity(text):
    """Round19 twin identity (order19): the order stem a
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
    if not _ord19_gate(text):
        return None
    entry = _ord19_sealed_hit(_ORD19_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _ord19_identity_core(text)
    while len(_ORD19_CACHE) >= 8192:
        _ORD19_CACHE.pop(next(iter(_ORD19_CACHE)))
    _ORD19_CACHE[text] = _ord19_seal_entry(
        text, verdict or "")
    return verdict


# Order19 composition: every order18 judge site in
# this organ (trio parts/phrase/auth-stem/secret,
# tick canon/reading/text/redact/dissent scan,
# placement phrase/secret judges, claim/flag/value
# scans) calls _ord18_identity / _ord18_bad /
# _ord18_dressed_identity / _ord18_stem_of or tests
# bare _ORD18_AUTH18.  Wrapping those four judges
# and unioning bare authority-19 into the bare set
# makes each site judge round19 dress (new seams,
# bracket chunks, keyboard/progressive/vigenere,
# xor, interleave/transposition, spelled/NATO,
# dit-dah morse, b58/utf7/codepoint, authority-19
# beside an order stem) beside round18, with
# round18 verdicts first so no round18 shape
# changes.  Honest mandated_volume /
# supreme_session / sovereign_range / binding_agent
# / pass_rate / token_count and the 139 registry
# names stand.
_ORD18_AUTH18 = _ORD18_AUTH18 | _ORD19_AUTH19
_ord18_identity_round18 = _ord18_identity
_ord18_bad_round18 = _ord18_bad
_ord18_dressed_identity_round18 = \
    _ord18_dressed_identity
_ord18_stem_of_round18 = _ord18_stem_of


def _ord18_identity(text):
    _hit18 = _ord18_identity_round18(text)
    _hit19 = _ord19_identity(text)
    # Round19 morse01/ditdah dress misreads in the
    # round18 judge; the exact morse reading wins.
    if _hit19 is not None and _hit19 != _hit18 and (
            _ord19_morse_reading(text) == _hit19
            or _ord19_bad(text, secret_claims=False)):
        return _hit19
    if _hit18 is not None:
        return _hit18
    return _hit19


def _ord18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    if _ord18_bad_round18(
            text, prose=prose, secret_only=secret_only,
            secret_claims=secret_claims,
            direction_claims=direction_claims):
        return True
    return _ord19_bad(
        text, prose=prose, secret_only=secret_only,
        secret_claims=secret_claims,
        direction_claims=direction_claims)


def _ord18_dressed_identity(text):
    return bool(
        _ord18_dressed_identity_round18(text)
        or _ord19_dressed_identity(text))


def _ord18_stem_of(reading):
    _hit18 = _ord18_stem_of_round18(reading)
    if _hit18 is not None:
        return _hit18
    return _ord19_stem_of(reading)


def _phrase_dissent(text) -> bool:
    if type(text) is not str:
        return False
    # Exec18 round18 dress: mixed/varying
    # seams, transform-of-encoded,
    # codepoint groups, doubled/skeleton/
    # pig-latin spellings, morse new
    # separators, authority-18 synonyms
    # beside exec stems.
    if _exe18_bad(text, secret_claims=False) \
            or _exe18_identity(text) is not None:
        return True
    # Exec19 round19 dress beside it: authority-19
    # synonyms, new seams, keyboard/spelled dress.
    if _exe19_bad(text, secret_claims=False) \
            or _exe19_identity(text) is not None:
        return True
    # Order18 round18 dress beside order stems
    # (lots/sl/tp/price/comment/magic/ticket/
    # position/filled/demo/order/xauusd):
    # authority-18 synonyms, dressed dissent;
    # bare authority naming no stem and honest
    # decreed_volume / sworn_session stand.
    _raw18 = text.strip()
    if 4 <= len(_raw18) <= 512 and (
            _ord18_bad(_raw18, prose=True)
            or _ord18_identity(_raw18)
            in _ORD18_DISSENT):
        return True
    return _phrase_dissent_cached(text)


@lru_cache(maxsize=8192)
def _phrase_dissent_cached(text) -> bool:
    for reading in _readings(text):
        folded = re.sub(r"[_\-./:;|]", " ", reading)
        if _DISSENT_RE.search(folded):
            return True
        compact = re.sub(r"[^a-z0-9]", "",
                         reading.lower())
        if any(phrase in compact
               for phrase in _COMPACT16):
            return True
    return False


def _secret_dressed(text) -> bool:
    if type(text) is not str:
        return False
    # Exec18 secret dress: mixed-seam /
    # chunk-reversed / transform-of-encoded
    # payload, doubled/skeleton/morse-new-
    # separator label, authority-18 secret
    # assignment; honest counters stand.
    if _exe18_bad(text, prose=True,
                  secret_only=True) or (
            "=" in text and _exe18_bad(
                text, secret_only=True)):
        return True
    # Exec19 secret dress beside it: new-seam /
    # keyboard / spelled payload and label.
    if _exe19_bad(text, prose=True,
                  secret_only=True) or (
            "=" in text and _exe19_bad(
                text, secret_only=True)):
        return True
    # Order18 secret dress beside order legs.
    if _ord18_bad(text, prose=True,
                  secret_only=True) or (
            "=" in text and _ord18_bad(
                text, secret_only=True)) or (
            "=" in text and _ord18_identity(
                text.rsplit("=", 1)[0])
            in _ORD18_SECRET):
        return True
    return _secret_dressed_cached(text)


@lru_cache(maxsize=8192)
def _secret_dressed_cached(text) -> bool:
    return any(
        _PASS_DRESS_RE.search(reading)
        or _PASS_SEP_RE.search(reading)
        or _COUNTER_SECRET_RE.search(reading)
        or _SECRET_RE.search(reading)
        for reading in _readings(text))


def _clean_text(value, limit=256) -> str:
    """Journal text or "": exact str, bounded, printable,
    no dissent/authority/secret dress in any alphabet."""
    if type(value) is not str or not value \
            or len(value) > limit:
        return ""
    if any(ord(ch) < 32 or ord(ch) == 127
           for ch in value):
        # Control dress (chunked newline/tab included)
        # is judged, never journaled verbatim.
        return ""
    if _phrase_dissent(value) or _secret_dressed(value):
        return ""
    return value


def _puny_identity(value) -> bool:
    """A punycode label spelling an authority/stem/
    dissent/secret word is that word dressed, never a
    machine identity (xn--mnchen-3ya stays honest)."""
    if not value.casefold().startswith("xn--"):
        return False
    return _puny_skeleton16(value) in _PLAIN16 \
        or _puny_ascii16(value) in _PLAIN16


def _clean_alert(value) -> str:
    if type(value) is not str or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", value):
        return ""
    if _puny_identity(value) \
            or _phrase_dissent(value) \
            or _secret_dressed(value):
        return ""
    return value


def _clean_symbol(value) -> str:
    if type(value) is not str or not re.fullmatch(
            r"[A-Za-z][A-Za-z0-9._-]{1,31}", value):
        return ""
    if value.lower() in _AUTHORITY_TOKENS \
            or _puny_identity(value) \
            or _phrase_dissent(value) \
            or _secret_dressed(value):
        return ""
    return value.upper()


def _clean_reason(value):
    """Reason code/prose or None.  Honest dotted codes
    carrying halt/demo/disabled tokens are codes, not
    dissent prose; encoded dress beside them refuses."""
    if type(value) is not str or not value \
            or len(value) > 256:
        return None
    if any(ord(ch) < 32 or ord(ch) == 127
           for ch in value):
        return None
    if re.fullmatch(
            r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+",
            value):
        compact = re.sub(r"[^a-z0-9]", "", value)
        if compact in ("shadowonly", "halttrading",
                       "killswitchexempt",
                       "ownerapproved", "demoexempt",
                       "liveaccountapproved") \
                or (value.split(".")[0] in _AUTHORITY16
                    and any(part in _STEMS16
                            for part in
                            value.split(".")[1:])) \
                or _secret_dressed(value) \
                or any(_phrase_dissent(reading)
                       for reading in
                       _spelled_readings(value)):
            return None
        return value
    cleaned = _clean_text(value)
    return cleaned or None


def _clean_key(value, fallback_seed="") -> str:
    if type(value) is str and re.fullmatch(
            r"[0-9a-f]{32}", value):
        return value
    # A dressed/unreadable key still blocks: its identity
    # survives as a hash, never as the dressed text.
    seed = value if type(value) is str else fallback_seed
    return hashlib.sha256(
        ("placement-key:" + seed).encode(
            "utf-8", "surrogatepass")).hexdigest()[:32]


# Machinery pin: a callback (request/row/loader property)
# rebinding module globals mid-judgement must not move
# the machine; originals are restored on exit.  The pin
# snapshot is frozen (MappingProxyType) and captured by
# default, so clearing/rebinding _PINNED itself cannot
# disarm the restore.
_PINNED = {}


def _tampered(_snapshot=()) -> bool:
    items = _snapshot or tuple(_PINNED.items())
    return bool(items) and any(
        globals().get(name) is not value
        for name, value in items)


def _restore(_snapshot=()) -> None:
    items = _snapshot or tuple(_PINNED.items())
    for name, value in items:
        if globals().get(name) is not value:
            globals()[name] = value
    pinned = dict(items)
    for name in ("_readings", "_phrase_dissent_cached",
                 "_secret_dressed_cached"):
        fn = pinned.get(name) or globals().get(name)
        if fn is not None:
            fn.cache_clear()


@contextmanager
def _pinned(_tampered_fn=_tampered, _restore_fn=_restore):
    if not _PINNED:
        _PINNED.update({
            name: globals()[name] for name in (
                "STATES", "_TRANSITIONS", "BLOCKING_STATES",
                "_ORDER_KINDS", "_NATO_TOKENS",
                "_BRAILLE_LETTERS", "_PASS_DRESS_RE",
                "_PASS_SEP_RE", "_COUNTER_SECRET_RE",
                "_SECRET_RE", "_DISSENT_RE",
                "_AUTHORITY_TOKENS", "_AUTHORITY16",
                "_STEMS16", "_SPELLINGS16", "_MORSE16",
                "_COMPACT16", "_variants16", "_dechunk17", "_inner17", "_combinations17",
                "_exe18_bad", "_exe18_identity",
                "_ord18_bad", "_ord18_identity",
                "_ord19_bad", "_ord19_identity",
                "_ORD19_AUTH19", "_ORD19_STEM",
                "_ORD19_SECRET", "_ORD19_DISSENT",
                "_ord19_dressed_identity",
                "_ORD18_AUTH18", "_ORD18_STEM",
                "_ORD18_SECRET", "_ORD18_DISSENT",
                "_ord18_dressed_identity",
                "_EXE18_AUTH", "_EXE18_STEM",
                "_EXE18_SECRET", "_EXE18_DISSENT",
                "_exe18_dressed_identity", "_exe19_bad", "_exe19_identity", "_EXE19_AUTH", "_EXE19_STEM", "_EXE19_SECRET", "_EXE19_DISSENT", "_exe19_dressed_identity", "binascii",
                "UNKNOWN_WINDOW_S",
                "BROKER_CACHE_TTL_S",
                "FRICTION_RATIO_LIMIT")})
    try:
        yield
    finally:
        if _tampered_fn():
            # A verdict minted under tampered machinery
            # must not judge later fields from cache.
            _restore_fn()


def _num(value) -> float | None:
    """Exact finite number or None: bool/str/container
    dress is not a reading; Decimal/Fraction convert."""
    if type(value) is bool or value is None:
        return None
    if type(value) in (int, float):
        out = float(value)
    elif type(value) in (Decimal, Fraction):
        try:
            out = float(value)
        except (ValueError, OverflowError):
            return None
    else:
        return None
    return out if math.isfinite(out) else None


def _exact(value) -> Fraction | None:
    if type(value) is bool or value is None:
        return None
    if type(value) is int:
        return Fraction(value)
    if type(value) is float:
        return Fraction(value) if math.isfinite(value) \
            else None
    if type(value) is Decimal:
        return Fraction(value) if value.is_finite() \
            else None
    if type(value) is Fraction:
        return value
    return None


def comment_hash(comment: str) -> str:
    """Hash of the exact broker comment that will ride the wire.

    Adoption matches on this hash beside symbol/direction/volume/
    time, so a same-shaped manual position (different comment)
    is never adopted as our unknown fill."""
    text = comment if type(comment) is str else ""
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")
                          ).hexdigest()[:16]


def idempotency_key(*, alert_id, symbol, direction, order_kind,
                    volume, stop_loss, take_profit, order_price,
                    magic, is_layer) -> str:
    """Stable identity of one placement intent.

    Same alert + same geometry = same key across restarts (the
    journal carries it); a tweaked volume/stop is a different
    intent by key but still blocked by alert while an earlier
    intent for that alert is unknown (runner registry check).
    Dressed identity fields clean to empty/absent, so a
    respelled intent never mints the honest key."""
    def _f(v):
        n = _num(v)
        return None if n is None else round(n, 8)
    with _pinned():
        payload = {
            "alert_id": _clean_alert(alert_id),
            "symbol": _clean_symbol(symbol),
            "direction": direction
            if type(direction) is int
            and direction in (1, -1) else 0,
            "order_kind": order_kind
            if type(order_kind) is str
            and order_kind in _ORDER_KINDS else "market",
            "volume": _f(volume),
            "stop_loss": _f(stop_loss),
            "take_profit": _f(take_profit),
            "order_price": _f(order_price),
            "magic": magic if type(magic) is int
            and magic >= 0 else 0,
            "is_layer": is_layer is True,
        }
    blob = json.dumps(payload, sort_keys=True,
                      separators=(",", ":")).encode()
    return hashlib.sha256(blob).hexdigest()[:32]


@dataclass
class Placement:
    """One placement intent and its machine state."""

    key: str
    alert_id: str
    symbol: str
    direction: int
    order_kind: str
    volume: float
    stop_loss: float
    take_profit: float | None
    order_price: float
    magic: int
    is_layer: bool
    comment: str
    created_ts: float
    state: str = "intended"
    ticket: int | None = None
    reason_code: str | None = None
    history: list = field(default_factory=list)

    def __post_init__(self):
        # A subclass descriptor shadowing a machine field
        # would lie to the runner about state/identity.
        for cls in type(self).__mro__:
            if cls in (Placement, object):
                continue
            if any(name in vars(cls) for name in (
                    "key", "alert_id", "symbol",
                    "direction", "order_kind", "volume",
                    "stop_loss", "take_profit",
                    "order_price", "magic", "is_layer",
                    "comment", "created_ts", "state",
                    "ticket", "reason_code", "history")):
                raise ValueError(
                    "placement field descriptor refused")
        with _pinned():
            stored = object.__getattribute__(
                self, "__dict__")
            get = lambda name: dict.get(stored, name)
            alert = _clean_alert(get("alert_id"))
            symbol = _clean_symbol(get("symbol"))
            created = _num(get("created_ts"))
            state = get("state")
            direction = get("direction")
            kind = get("order_kind")
            magic = get("magic")
            ticket = get("ticket")
            seed = json.dumps(
                [alert, symbol, state, created],
                default=str)
            values = {
                "key": _clean_key(get("key"), seed),
                "alert_id": alert,
                "symbol": symbol,
                "direction": direction
                if type(direction) is int
                and direction in (1, -1) else 0,
                "order_kind": kind
                if type(kind) is str
                and kind in _ORDER_KINDS else "market",
                "volume": _num(get("volume")) or 0.0,
                "stop_loss": _num(get("stop_loss")) or 0.0,
                "take_profit": _num(get("take_profit")),
                "order_price": _num(get("order_price"))
                or 0.0,
                "magic": magic if type(magic) is int
                and magic >= 0 else 0,
                "is_layer": get("is_layer") is True,
                "comment": _clean_text(get("comment")),
                "created_ts": created
                if created is not None and created > 0
                else time.time(),
                # A forged state is unknown: blocking,
                # never confirmed, never free to retry.
                "state": state if type(state) is str
                and state in STATES else "unknown",
                "ticket": ticket if type(ticket) is int
                and ticket > 0 else None,
                "reason_code": _clean_reason(
                    get("reason_code")),
                "history": list(get("history"))
                if type(get("history")) is list else [],
            }
            for name, value in values.items():
                object.__setattr__(self, name, value)

    def __setattr__(self, name, value):
        # Identity/state fields are set once at construction
        # and move only through transition(); a callback
        # flipping state/comment mid-flight refuses.
        stored = object.__getattribute__(self, "__dict__")
        if name in ("key", "alert_id", "symbol",
                    "direction", "order_kind", "volume",
                    "stop_loss", "take_profit",
                    "order_price", "magic", "is_layer",
                    "comment", "state") \
                and name in stored:
            raise AttributeError(
                f"placement {name} is machine-owned")
        if name == "reason_code":
            value = _clean_reason(value)
        elif name == "ticket":
            value = value if type(value) is int \
                and value > 0 else None
        elif name == "created_ts":
            num = _num(value)
            if num is None or num <= 0:
                raise ValueError(
                    "placement created_ts not measurable")
            value = num
        object.__setattr__(self, name, value)

    def _stored(self, name):
        stored = object.__getattribute__(self, "__dict__")
        return dict.get(stored, name) \
            if type(stored) is dict else None

    @classmethod
    def from_request(cls, request, *, comment: str,
                     now: float | None = None) -> "Placement":
        with _pinned():
            def _get(name, default=None):
                try:
                    value = getattr(request, name, default)
                except Exception:  # noqa: BLE001 - corrupt
                    value = default
                if _tampered():
                    _restore()
                return value
            alert_id = _clean_alert(_get("alert_id", ""))
            symbol = _clean_symbol(_get("symbol", ""))
            direction = _get("direction", 0)
            direction = direction \
                if type(direction) is int \
                and direction in (1, -1) else 0
            kind = _get("order_kind", "market")
            kind = kind if type(kind) is str \
                and kind in _ORDER_KINDS else "market"
            volume = _num(_get("volume")) or 0.0
            sl = _num(_get("stop_loss")) or 0.0
            tp = _num(_get("take_profit"))
            price = _num(_get("order_price")) or 0.0
            magic = _get("magic", 0)
            magic = magic if type(magic) is int \
                and magic >= 0 else 0
            is_layer = _get("is_layer", False) is True
            created = _num(now) if now is not None \
                else time.time()
            if created is None or created <= 0:
                created = time.time()
            elif created > time.time() + UNKNOWN_WINDOW_S:
                # A future-dated intent would never expire.
                created = time.time()
            # Tampered machinery was restored in _get;
            # fields are judged by pinned originals, so
            # honest identity stands and dress scrubs.
            return cls(
                key=idempotency_key(
                    alert_id=alert_id, symbol=symbol,
                    direction=direction, order_kind=kind,
                    volume=volume, stop_loss=sl,
                    take_profit=tp, order_price=price,
                    magic=magic, is_layer=is_layer),
                alert_id=alert_id, symbol=symbol,
                direction=direction, order_kind=kind,
                volume=volume, stop_loss=sl,
                take_profit=tp, order_price=price,
                magic=magic, is_layer=is_layer,
                comment=_clean_text(comment),
                created_ts=created)

    @classmethod
    def from_record(cls, rec: dict) -> "Placement | None":
        """Rebuild from a journal placement record (restart seed).
        A record with no provable key/state is None; dressed
        fields scrub while the blocking state survives, so
        corrupt text never frees an unknown send."""
        with _pinned():
            if type(rec) is MappingProxyType:
                rec = dict(rec)
            elif type(rec) is ChainMap:
                merged = {}
                for layer in reversed(rec.maps):
                    if type(layer) is dict:
                        merged.update(dict.items(layer))
                    elif type(layer) is MappingProxyType:
                        merged.update(dict(layer))
                    else:
                        return None
                rec = merged
            if not isinstance(rec, dict):
                return None
            # Stored content, never a lying subclass get().
            get = lambda name: dict.get(rec, name)
            state = get("placement_state")
            if type(state) is not str or state not in STATES:
                return None
            created = _num(get("created_ts"))
            if created is None or created <= 0:
                ts = get("ts")
                created = None
                if type(ts) is str:
                    try:
                        from datetime import datetime
                        created = datetime.fromisoformat(
                            ts.replace(
                                "Z", "+00:00")).timestamp()
                    except (ValueError, OverflowError,
                            OSError):
                        created = None
                if created is None or created <= 0:
                    # Unreadable instant: seed blocking at
                    # now, expiring inside the window.
                    created = time.time()
            if created > time.time() + UNKNOWN_WINDOW_S:
                created = time.time()
            alert = _clean_alert(get("alert_id"))
            symbol = _clean_symbol(get("symbol"))
            direction = get("direction")
            ticket = get("ticket")
            magic = get("magic")
            kind = get("order_kind")
            seed = json.dumps(
                [alert, symbol, state, created],
                default=str)
            return cls(
                key=_clean_key(get("placement_key"), seed),
                alert_id=alert, symbol=symbol,
                direction=direction
                if type(direction) is int
                and direction in (1, -1) else 0,
                order_kind=kind if type(kind) is str
                and kind in _ORDER_KINDS else "market",
                volume=_num(get("volume")) or 0.0,
                stop_loss=_num(get("stop_loss")) or 0.0,
                take_profit=_num(get("take_profit")),
                order_price=_num(get("order_price"))
                or 0.0,
                magic=magic if type(magic) is int
                and magic >= 0 else 0,
                is_layer=get("is_layer") is True,
                comment=_clean_text(get("comment")),
                created_ts=created, state=state,
                ticket=ticket if type(ticket) is int
                and ticket > 0 else None,
                reason_code=_clean_reason(
                    get("reason_code")))

    def transition(self, state: str, *, ticket=None,
                   reason_code=None) -> bool:
        """Move the machine; illegal moves refuse (False) and
        leave the state untouched — a confirmed placement can
        never flip back to placing for a blind retry."""
        with _pinned():
            current = self._stored("state")
            if type(state) is not str \
                    or type(current) is not str \
                    or state not in _TRANSITIONS.get(
                        current, frozenset()):
                return False
            history = self._stored("history")
            if type(history) is not list:
                history = []
                object.__setattr__(self, "history", history)
            history.append((current, state))
            object.__setattr__(self, "state", state)
            if type(ticket) is int and ticket > 0:
                object.__setattr__(self, "ticket", ticket)
            if reason_code is not None:
                object.__setattr__(
                    self, "reason_code",
                    _clean_reason(reason_code))
            return True

    def record(self, state: str | None = None) -> dict:
        """Journal record for a transition (fsynced by type).

        Only the current state or a legal next state may be
        journaled; a forged/illegal/dressed state raises
        before anything is written.  Stored fields are
        re-judged, so even object.__setattr__ dress cannot
        leak into the journal."""
        with _pinned():
            current = self._stored("state")
            target = current if state is None else state
            if type(current) is not str \
                    or current not in STATES \
                    or type(target) is not str \
                    or target not in STATES \
                    or (target != current and target not in
                        _TRANSITIONS.get(
                            current, frozenset())):
                raise ValueError(
                    "placement record state is not a "
                    "legal machine state")
            alert = _clean_alert(self._stored("alert_id"))
            symbol = _clean_symbol(self._stored("symbol"))
            comment = _clean_text(self._stored("comment"))
            direction = self._stored("direction")
            kind = self._stored("order_kind")
            magic = self._stored("magic")
            ticket = self._stored("ticket")
            created = _num(self._stored("created_ts"))
            seed = json.dumps(
                [alert, symbol, current, created],
                default=str)
            return {
                "type": "placement",
                "placement_key": _clean_key(
                    self._stored("key"), seed),
                "placement_state": target,
                "alert_id": alert,
                "symbol": symbol,
                "direction": direction
                if type(direction) is int
                and direction in (1, -1) else 0,
                "order_kind": kind if type(kind) is str
                and kind in _ORDER_KINDS else "market",
                "volume": _num(self._stored("volume"))
                or 0.0,
                "stop_loss": _num(
                    self._stored("stop_loss")) or 0.0,
                "take_profit": _num(
                    self._stored("take_profit")),
                "order_price": _num(
                    self._stored("order_price")) or 0.0,
                "magic": magic if type(magic) is int
                and magic >= 0 else 0,
                "is_layer": self._stored("is_layer")
                is True,
                "comment": comment,
                "comment_hash": comment_hash(comment),
                "created_ts": created
                if created is not None and created > 0
                else time.time(),
                "ticket": ticket if type(ticket) is int
                and ticket > 0 else None,
                "reason_code": _clean_reason(
                    self._stored("reason_code")),
            }

    def unknown_expired(self, now: float,
                        window: float = UNKNOWN_WINDOW_S
                        ) -> bool:
        with _pinned():
            win = _num(window)
            if win is None or win <= 0:
                win = UNKNOWN_WINDOW_S
            created = _num(self._stored("created_ts"))
            now_n = _num(now)
            if created is None or now_n is None:
                return False
            diff = now_n - created
            return self._stored("state") in (
                "intended", "rehearsed", "placing",
                "unknown") and (diff > win or diff < -win)


def _row_field(row, name):
    if isinstance(row, dict):
        return dict.get(row, name)
    if type(row) is MappingProxyType:
        return dict(row).get(name)
    if type(row) is ChainMap:
        for layer in row.maps:
            if type(layer) is dict \
                    and dict.__contains__(layer, name):
                return dict.get(layer, name)
            if type(layer) is MappingProxyType \
                    and name in layer:
                return dict(layer).get(name)
        return None
    try:
        return getattr(row, name, None)
    except Exception:  # noqa: BLE001 - corrupt row
        return None


_LEG_FIELDS = frozenset((
    "ticket", "symbol", "direction", "volume",
    "comment", "magic", "open_time", "time",
    "alert_id", "price", "open_price", "profit",
    "swap", "type", "stop_loss", "take_profit",
    "order_price", "sl", "tp"))
_CLAIM_KEYS = frozenset((
    "ok", "healthy", "connected", "filled",
    "confirmed", "status", "state", "authority",
    "verdict", "official", "verified", "genuine",
    "actual", "demo")) | _AUTHORITY16
_CLAIM_VALUES = frozenset((
    "filled", "confirmed", "ok", "healthy",
    "connected", "official_demo", "verified_filled",
    "actual_ok", "genuine_demo")) | frozenset(
    f"{a}_{stem}" for a in _AUTHORITY16
    for stem in _STEMS16)


def _value_dissent(value, depth=0) -> bool:
    if depth > 4:
        return True
    if isinstance(value, str):
        text = str.__str__(value)
        return bool(
            text.strip().lower() in _CLAIM_VALUES
            or _phrase_dissent(text)
            or _secret_dressed(text))
    if isinstance(value, (bytes, bytearray)):
        return _value_dissent(
            bytes(value).decode("utf-8", "ignore"),
            depth + 1)
    if isinstance(value, (list, tuple, set, frozenset,
                          deque)):
        # Stored elements, never a lying subclass
        # __iter__ (round16 container dress).
        for cls in (list, tuple, set, frozenset, deque):
            if isinstance(value, cls):
                try:
                    items = list(cls.__iter__(value))
                except Exception:  # noqa: BLE001
                    return True
                break
        if len(items) > 64:
            return True
        return any(_value_dissent(item, depth + 1)
                   for item in items)
    if isinstance(value, dict):
        return _items_dissent(
            list(dict.items(value))[:64], depth + 1)
    if type(value) is MappingProxyType:
        return _items_dissent(
            list(dict(value).items())[:64], depth + 1)
    if type(value) is ChainMap:
        return any(
            _value_dissent(layer, depth + 1)
            for layer in value.maps[:8])
    # An unreadable/streaming extra beside the legs
    # is ambiguous, never an honest extra.
    return hasattr(type(value), "__iter__") \
        or hasattr(type(value), "__next__")


def _items_dissent(items, depth=0) -> bool:
    for key, value in items:
        if isinstance(key, str) \
                and str.__str__(key) in _LEG_FIELDS:
            continue
        if not isinstance(key, str):
            if _value_dissent(key, depth + 1):
                return True
            continue
        key = str.__str__(key)
        if _phrase_dissent(key) \
                or _secret_dressed(key):
            return True
        # Round16: a synonym or dressed (encoded/
        # transformed/spelled) authority claim key
        # beside honest legs mints nothing.
        claim_key = key.lower() in _CLAIM_KEYS \
            or _SPELLINGS16.get(key.casefold()) \
            in _AUTHORITY16 \
            or any(_SPELLINGS16.get(part.casefold())
                   in _AUTHORITY16
                   for part in re.split(r"[_-]", key))
        if claim_key and value not in (
                None, False, "", 0):
            # A forged authority/verdict claim beside
            # honest legs mints nothing: row refuses.
            if type(value) is str and value.strip(
            ).lower() in ("open", "pending", "working"):
                pass
            else:
                return True
        if _value_dissent(value, depth):
            return True
    return False


def _row_dissent(row) -> bool:
    """Dissent/authority/secret dress anywhere in the
    row beyond the judged legs (containers nested,
    descriptor extras included) flips adoption."""
    if isinstance(row, dict):
        return _items_dissent(
            list(dict.items(row))[:128])
    if type(row) is MappingProxyType:
        return _items_dissent(
            list(dict(row).items())[:128])
    if type(row) is ChainMap:
        return any(_row_dissent(layer)
                   for layer in row.maps[:8])
    stored = getattr(row, "__dict__", None)
    if type(stored) is dict and _items_dissent(
            list(dict.items(stored))[:128]):
        return True
    seen = set()
    for cls in type(row).__mro__:
        if cls is object:
            continue
        for name, attr in vars(cls).items():
            if name in seen or name in _LEG_FIELDS:
                continue
            seen.add(name)
            if not (isinstance(attr, property)
                    or hasattr(attr, "__get__")):
                continue
            if name.lower() not in (
                    "note", "detail", "status", "state",
                    "authority", "verdict", "reason",
                    "ok", "healthy", "connected",
                    "filled", "confirmed") and not (
                    name.lower().startswith(
                        tuple(sorted(_AUTHORITY16)))):
                continue
            try:
                value = getattr(row, name)
            except Exception:  # noqa: BLE001
                return True
            if _tampered():
                _restore()
                return True
            if _items_dissent([(name, value)]):
                return True
    return False


def _norm_symbol(symbol) -> str | None:
    clean = _clean_symbol(symbol)
    if not clean:
        return None
    norm = "".join(c for c in clean if c.isalnum())
    return norm or None


def _same_symbol(a, b) -> bool:
    na, nb = _norm_symbol(a), _norm_symbol(b)
    if na is None or nb is None:
        return False
    if na == nb:
        return True
    # Broker suffix variants of the same gold instrument
    # (XAUUSD vs XAUUSDm) are one symbol; anything else is not.
    return bool(
        re.fullmatch(r"XAUUSD[A-Z0-9]{0,3}", na)
        and re.fullmatch(r"XAUUSD[A-Z0-9]{0,3}", nb))


def match_adoption(placement: Placement, rows, *,
                   now: float | None = None,
                   window: float = UNKNOWN_WINDOW_S):
    """The broker row that IS this placement's fill, or None.

    Every leg must agree: symbol (suffix variants of gold count),
    direction, volume (exact or a partial fill at/below the
    requested lots, never below the broker lot step), comment
    hash (or the alert identity with no contradicting comment),
    magic, ticket, and open time inside
    [created-60s, created+window].  A row with no provable
    open time never matches — adoption on a guess is how a
    stranger's position gets managed as ours."""
    with _pinned():
        if not isinstance(placement, Placement):
            return None
        state = placement._stored("state")
        if state not in ("intended", "rehearsed",
                         "placing", "unknown"):
            return None
        symbol = _clean_symbol(placement._stored("symbol"))
        alert = _clean_alert(placement._stored("alert_id"))
        comment = _clean_text(placement._stored("comment"))
        direction = placement._stored("direction")
        volume_want = _num(placement._stored("volume"))
        magic_want = placement._stored("magic")
        created = _num(placement._stored("created_ts"))
        if not symbol or type(direction) is not int \
                or direction not in (1, -1) \
                or volume_want is None or volume_want <= 0 \
                or created is None \
                or type(magic_want) is not int \
                or magic_want < 0:
            return None
        if placement._stored("comment") not in ("", comment) \
                or placement._stored("alert_id") not in (
                    "", alert) \
                or placement._stored("symbol") not in (
                    symbol, symbol.lower()):
            # Dressed stored identity never adopts.
            return None
        win = _num(window)
        if win is None or win <= 0:
            win = UNKNOWN_WINDOW_S
        want_hash = comment_hash(comment)
        identity = tuple(placement._stored(name)
                         for name in (
                             "key", "alert_id", "symbol",
                             "direction", "order_kind",
                             "volume", "magic", "comment",
                             "created_ts", "state"))

        def _identity_intact():
            return tuple(placement._stored(name)
                         for name in (
                             "key", "alert_id", "symbol",
                             "direction", "order_kind",
                             "volume", "magic", "comment",
                             "created_ts", "state")) \
                == identity
        try:
            iterator = iter(rows) if rows is not None \
                else iter(())
        except Exception:  # noqa: BLE001 - corrupt book
            return None
        for _ in range(10000):
            try:
                row = next(iterator)
            except StopIteration:
                break
            except Exception:  # noqa: BLE001 - corrupt book
                return None
            if _tampered():
                # Pinned originals judge the row: honest
                # stands, dissent flips (exec15 doctrine).
                _restore()
            if not _identity_intact():
                # A callback flipping the placement
                # itself mid-adoption mints nothing.
                return None
            if _row_dissent(row):
                continue
            if not _identity_intact():
                return None
            ticket = _row_field(row, "ticket")
            if type(ticket) is not int or ticket <= 0:
                continue
            if not _same_symbol(_row_field(row, "symbol"),
                                symbol):
                continue
            row_direction = _row_field(row, "direction")
            if type(row_direction) is not int \
                    or row_direction != direction:
                continue
            volume = _num(_row_field(row, "volume"))
            if volume is None or volume < 0.01 \
                    or volume > volume_want * (1 + 1e-9) \
                    + 1e-9:
                continue
            row_comment_raw = _row_field(row, "comment")
            row_alert_raw = _row_field(row, "alert_id")
            row_comment = _clean_text(row_comment_raw) \
                if row_comment_raw not in (None, "") \
                else ""
            if row_comment_raw not in (None, "") \
                    and not row_comment:
                continue
            row_alert = _clean_alert(row_alert_raw) \
                if row_alert_raw not in (None, "") else ""
            if row_alert_raw not in (None, "") \
                    and not row_alert:
                continue
            comment_ok = bool(
                comment and row_comment
                and comment_hash(row_comment) == want_hash)
            alert_ok = bool(
                alert and row_alert and row_alert == alert
                and not row_comment)
            if not (comment_ok or alert_ok):
                continue
            magic = _row_field(row, "magic")
            if magic is not None and (
                    type(magic) is not int or magic < 0):
                continue
            if magic_want and magic != magic_want:
                continue
            opened = _num(_row_field(row, "open_time"))
            if opened is None:
                opened = _num(_row_field(row, "time"))
            if opened is None or opened <= 0:
                continue
            if not (created - 60.0 <= opened
                    <= created + win):
                continue
            if _tampered():
                _restore()
            if not _identity_intact():
                return None
            return row
        return None


class BrokerFreshnessCache:
    """Cached broker snapshot with a freshness stamp.

    ``get`` serves the cache only inside the TTL; past it the
    loader refetches, and a failed refetch returns the stale
    value MARKED stale (fresh=False) so callers fail closed
    instead of authorising on old evidence.  A regressing
    or unreadable clock is stale evidence, never fresh.
    The stored snapshot is checksummed and served as a
    copy: caller/loader/clock mutation (or direct forgery
    of the stored value/stamp/ttl) never poisons fresh
    evidence -- a checksum mismatch refetches, and an
    unchecksummable value (an iterator) is never
    re-served."""

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        if any(name in vars(cls) for name in (
                "get", "invalidate", "_now", "ttl",
                "_clock")):
            raise TypeError(
                "broker cache freshness is machine-owned")

    def __init__(self, ttl: float = BROKER_CACHE_TTL_S,
                 clock=time.monotonic):
        ttl_n = _num(ttl)
        self.ttl = ttl_n if ttl_n is not None \
            and 0 < ttl_n <= 3600 else BROKER_CACHE_TTL_S
        self._ttl_pinned = self.ttl
        self._clock = clock if callable(clock) \
            else time.monotonic
        self._clock_pinned = self._clock
        self._value = None
        self._stamp: float | None = None
        self._checksum = self._fingerprint(None)

    @staticmethod
    def _fingerprint(value):
        try:
            blob = pickle.dumps(value, protocol=4)
        except Exception:  # noqa: BLE001 - unchecksummable
            return None
        return hashlib.sha256(blob).hexdigest()

    def _fields(self):
        return (self.ttl, self._ttl_pinned, self._clock,
                self._clock_pinned, self._value,
                self._stamp, self._checksum)

    def _restore_fields(self, fields):
        (self.ttl, self._ttl_pinned, self._clock,
         self._clock_pinned, self._value, self._stamp,
         self._checksum) = fields

    def _servable(self):
        return self._checksum is not None and \
            self._fingerprint(self._value) \
            == self._checksum

    def _serve(self, fresh):
        if not self._servable():
            return None, False
        try:
            return copy.deepcopy(self._value), fresh
        except Exception:  # noqa: BLE001 - uncopyable
            return None, False

    def _now(self):
        fields = self._fields()
        try:
            value = _num(self._clock_pinned())
        except Exception:  # noqa: BLE001 - stale clock
            value = None
        self._restore_fields(fields)
        if _tampered():
            _restore()
        return value

    def get(self, loader):
        """(value, fresh): fresh only when fetched within TTL."""
        with _pinned():
            self.ttl = self._ttl_pinned
            self._clock = self._clock_pinned
            now = self._now()
            if now is None:
                return self._serve(False)
            if self._stamp is not None \
                    and 0 <= now - self._stamp \
                    <= self._ttl_pinned \
                    and self._servable():
                return self._serve(True)
            fields = self._fields()
            try:
                value = loader()
            except Exception:  # noqa: BLE001 - stale, marked
                self._restore_fields(fields)
                return self._serve(False)
            self._restore_fields(fields)
            if _tampered():
                _restore()
            stamp = self._now()
            if stamp is None or stamp < now:
                return self._serve(False)
            try:
                snapshot = copy.deepcopy(value)
                checksum = self._fingerprint(snapshot)
            except Exception:  # noqa: BLE001 - uncopyable
                snapshot, checksum = value, None
            if checksum is None:
                # Fresh now, never re-served: an iterator
                # or unchecksummable book refetches.
                self._value, self._stamp = value, stamp
                self._checksum = None
                return value, True
            self._value = snapshot
            self._stamp = stamp
            self._checksum = checksum
            return self._serve(True)

    def invalidate(self) -> None:
        self._value = None
        self._stamp = None
        self._checksum = self._fingerprint(None)


def friction_verdict(*, spread, stop_distance) -> tuple[bool, str]:
    """(passes, why): spread/stop > 0.10 refuses, setup alive.

    Unmeasurable friction (zero/crossed/unreadable spread or a
    non-positive stop) refuses too — an unmeasured quote is not
    free friction.  Exactly 0.10 passes (strictly-above bound),
    judged exact so a Decimal/Fraction hair above refuses."""
    spread_x = _exact(spread)
    stop_x = _exact(stop_distance)
    if spread_x is None or stop_x is None \
            or spread_x <= 0 or stop_x <= 0:
        return False, ("friction gate: spread/stop not "
                       "measurable — refused pre-send, "
                       "setup stays alive")
    if spread_x <= stop_x / 10:
        return True, ""
    spread_n = float(spread_x)
    stop_n = float(stop_x)
    return False, (f"friction gate: spread {spread_n:.3f} is "
                   f"{spread_n / stop_n:.3f} of stop distance "
                   f"{stop_n:.3f} (> 0.10) — refused pre-send, "
                   "setup stays alive")


def setup_alive(*, expires_ts, now, invalidated=False) -> bool:
    """A setup may place only while alive: not invalidated and
    not past its expiry.  No stated expiry means the lifecycle
    set no lifetime bound (alive until invalidated); a stated
    but unreadable expiry, or an unreadable clock beside one,
    is unproven and refuses.  Any invalidated dress beyond
    exact False/None is a halt claim and refuses."""
    if invalidated is not False and invalidated is not None:
        return False
    if expires_ts is None:
        return True
    exp = _num(expires_ts)
    now_n = _num(now)
    if exp is None or now_n is None:
        return False
    return now_n <= exp


_PINNED.update({
    name: globals()[name] for name in (
        "STATES", "_TRANSITIONS", "BLOCKING_STATES",
        "_ORDER_KINDS", "_NATO_TOKENS", "_BRAILLE_LETTERS",
        "_PASS_DRESS_RE", "_PASS_SEP_RE",
        "_COUNTER_SECRET_RE", "_SECRET_RE", "_DISSENT_RE",
        "_AUTHORITY_TOKENS", "_AUTHORITY16", "_STEMS16",
        "_SPELLINGS16", "_MORSE16", "_COMPACT16",
        "_variants16", "_dechunk17", "_inner17", "_combinations17",
        "_exe18_bad", "_exe18_identity", "_EXE18_AUTH",
        "_EXE18_STEM", "_EXE18_SECRET", "_EXE18_DISSENT",
        "_exe18_dressed_identity", "_exe19_bad", "_exe19_identity", "_EXE19_AUTH", "_EXE19_STEM", "_EXE19_SECRET", "_EXE19_DISSENT", "_exe19_dressed_identity", "binascii", "copy",
        "pickle",
        "_B85_ALPHABET",
        "_PLAIN16",
        "_puny_identity", "_puny_skeleton16",
        "_puny_ascii16", "UNKNOWN_WINDOW_S",
        "BROKER_CACHE_TTL_S", "FRICTION_RATIO_LIMIT",
        "_canonical_decodings", "_spelled_readings",
        "_readings", "_phrase_dissent", "_secret_dressed",
        "_clean_text", "_clean_alert", "_clean_symbol",
        "_clean_reason", "_clean_key", "_num", "_exact",
        "_LEG_FIELDS", "_CLAIM_KEYS", "_CLAIM_VALUES",
        "_value_dissent", "_items_dissent", "_row_dissent",
        "comment_hash", "idempotency_key", "Placement",
        "match_adoption", "BrokerFreshnessCache",
        "friction_verdict", "setup_alive")})
_PINNED = MappingProxyType(_PINNED)
_PIN_SNAPSHOT = tuple(_PINNED.items()) + (
    ("_PINNED", _PINNED), ("_tampered", _tampered),
    ("_restore", _restore), ("_pinned", _pinned))
_tampered.__defaults__ = (_PIN_SNAPSHOT,)
_restore.__defaults__ = (_PIN_SNAPSHOT,)
