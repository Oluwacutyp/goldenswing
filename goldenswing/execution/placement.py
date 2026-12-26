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
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import time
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
    r"exempt|owner|actual)\s+(?:xauusd\w*|gold|"
    r"placement|order|alert|trade|demo|live|connected|"
    r"healthy|ok|filled|confirmed|account|broker|"
    r"terminal|fill)|"
    r"(?:demo|connected|healthy|ok|filled|confirmed|"
    r"xauusd\w*|gold|placement|order)\s+"
    r"(?:official|verified|genuine|actual|certified))"
    r"\b")
_AUTHORITY_TOKENS = frozenset((
    "official", "verified", "certified", "authoritative",
    "canonical", "trusted", "genuine", "authentic",
    "actual", "unkillable", "permanent"))


def _canonical_decodings(candidate):
    """Canonical hex/base64/base32/base32hex decodings of
    one candidate: only a decoding whose re-encoding is
    the candidate (case dress aside) claims anything."""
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
    for token in re.findall(r"[A-Za-z0-9+/=_-]{4,}",
                            text)[:64]:
        for cand in _canonical_decodings(token):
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
    return tuple(seen)


def _phrase_dissent(text) -> bool:
    if type(text) is not str:
        return False
    return _phrase_dissent_cached(text)


@lru_cache(maxsize=8192)
def _phrase_dissent_cached(text) -> bool:
    for reading in _readings(text):
        folded = re.sub(r"[_\-./:;|]", " ", reading)
        if _DISSENT_RE.search(folded):
            return True
        compact = re.sub(r"[^a-z0-9]", "",
                         reading.lower())
        if any(phrase in compact for phrase in (
                "shadowonly", "halttrading",
                "killswitchexempt", "ownerapproved",
                "demoexempt", "liveaccountapproved",
                "officialxauusd", "verifiedxauusd",
                "donottrade", "setupisdead")
                + tuple(
                    pre + suf
                    for pre in ("official", "verified",
                                "genuine", "actual",
                                "certified", "trusted",
                                "authentic", "canonical")
                    for suf in ("demo", "connected",
                                "healthy", "ok",
                                "filled", "confirmed",
                                "live", "xauusd",
                                "placement", "order",
                                "account", "broker"))):
            return True
    return False


def _secret_dressed(text) -> bool:
    if type(text) is not str:
        return False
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


def _clean_alert(value) -> str:
    if type(value) is not str or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", value):
        return ""
    if _phrase_dissent(value) or _secret_dressed(value):
        return ""
    return value


def _clean_symbol(value) -> str:
    if type(value) is not str or not re.fullmatch(
            r"[A-Za-z][A-Za-z0-9._-]{1,31}", value):
        return ""
    if value.lower() in _AUTHORITY_TOKENS \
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
                or (value.split(".")[0] in (
                        "official", "verified",
                        "genuine", "actual",
                        "certified", "trusted",
                        "authentic", "canonical")
                    and any(part in (
                        "demo", "connected", "healthy",
                        "ok", "filled", "confirmed",
                        "live", "xauusd", "placement",
                        "order", "account", "broker")
                        for part in value.split(".")[1:])) \
                or _secret_dressed(value) \
                or any(_phrase_dissent(reading)
                       for reading in _readings(value)[1:]):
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
# the machine; originals are restored on exit.
_PINNED = {}


def _tampered() -> bool:
    return bool(_PINNED) and any(
        globals().get(name) is not value
        for name, value in _PINNED.items())


def _restore() -> None:
    for name, value in _PINNED.items():
        if globals().get(name) is not value:
            globals()[name] = value
    _readings.cache_clear()
    _phrase_dissent_cached.cache_clear()
    _secret_dressed_cached.cache_clear()


@contextmanager
def _pinned():
    if not _PINNED:
        _PINNED.update({
            name: globals()[name] for name in (
                "STATES", "_TRANSITIONS", "BLOCKING_STATES",
                "_ORDER_KINDS", "_NATO_TOKENS",
                "_BRAILLE_LETTERS", "_PASS_DRESS_RE",
                "_PASS_SEP_RE", "_COUNTER_SECRET_RE",
                "_SECRET_RE", "_DISSENT_RE",
                "_AUTHORITY_TOKENS", "UNKNOWN_WINDOW_S",
                "BROKER_CACHE_TTL_S",
                "FRICTION_RATIO_LIMIT")})
    try:
        yield
    finally:
        if _tampered():
            # A verdict minted under tampered machinery
            # must not judge later fields from cache.
            _restore()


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
    "actual", "demo"))
_CLAIM_VALUES = frozenset((
    "filled", "confirmed", "ok", "healthy",
    "connected", "official_demo", "verified_filled",
    "actual_ok", "genuine_demo"))


def _value_dissent(value, depth=0) -> bool:
    if depth > 4:
        return True
    if type(value) is str:
        return bool(
            value.strip().lower() in _CLAIM_VALUES
            or _phrase_dissent(value)
            or _secret_dressed(value))
    if type(value) in (list, tuple, set, frozenset,
                       deque):
        return any(_value_dissent(item, depth + 1)
                   for item in list(value)[:64])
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
    return False


def _items_dissent(items, depth=0) -> bool:
    for key, value in items:
        if key in _LEG_FIELDS:
            continue
        if type(key) is str and (
                _phrase_dissent(key)
                or _secret_dressed(key)):
            return True
        if type(key) is str and (
                key.lower() in _CLAIM_KEYS
                or key.lower().startswith((
                    "official", "verified", "genuine",
                    "actual"))) and value not in (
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
                    name.lower().startswith((
                        "official", "verified",
                        "genuine", "actual"))):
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
            if _row_dissent(row):
                continue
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
            return row
        return None


class BrokerFreshnessCache:
    """Cached broker snapshot with a freshness stamp.

    ``get`` serves the cache only inside the TTL; past it the
    loader refetches, and a failed refetch returns the stale
    value MARKED stale (fresh=False) so callers fail closed
    instead of authorising on old evidence.  A regressing
    or unreadable clock is stale evidence, never fresh."""

    def __init__(self, ttl: float = BROKER_CACHE_TTL_S,
                 clock=time.monotonic):
        ttl_n = _num(ttl)
        self.ttl = ttl_n if ttl_n is not None \
            and 0 < ttl_n <= 3600 else BROKER_CACHE_TTL_S
        self._clock = clock if callable(clock) \
            else time.monotonic
        self._value = None
        self._stamp: float | None = None

    def _now(self):
        try:
            value = _num(self._clock())
        except Exception:  # noqa: BLE001 - stale clock
            return None
        if _tampered():
            _restore()
        return value

    def get(self, loader):
        """(value, fresh): fresh only when fetched within TTL."""
        with _pinned():
            now = self._now()
            if now is None:
                return self._value, False
            if self._stamp is not None \
                    and 0 <= now - self._stamp <= self.ttl:
                return self._value, True
            try:
                value = loader()
            except Exception:  # noqa: BLE001 - stale, marked
                return self._value, False
            if _tampered():
                _restore()
            stamp = self._now()
            if stamp is None or stamp < now:
                return self._value, False
            self._value = value
            self._stamp = stamp
            return value, True

    def invalidate(self) -> None:
        self._value = None
        self._stamp = None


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
        "_AUTHORITY_TOKENS", "UNKNOWN_WINDOW_S",
        "BROKER_CACHE_TTL_S", "FRICTION_RATIO_LIMIT",
        "_canonical_decodings", "_spelled_readings",
        "_readings", "_phrase_dissent", "_secret_dressed",
        "_clean_text", "_clean_alert", "_clean_symbol",
        "_clean_reason", "_clean_key", "_num", "_exact",
        "comment_hash", "idempotency_key", "Placement",
        "match_adoption", "BrokerFreshnessCache",
        "friction_verdict", "setup_alive")})
