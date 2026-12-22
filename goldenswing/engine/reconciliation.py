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

import copy
import hashlib
import html
import json
import math
import re
import time
import unicodedata
from dataclasses import dataclass, field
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


_HOMOGLYPHS = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h",
    "\u03b1": "a", "\u03b5": "e", "\u03b9": "i",
    "\u03ba": "k", "\u03bd": "v", "\u03bf": "o",
    "\u03c1": "p", "\u03c4": "t", "\u03c7": "x",
})
_SECRET_RE = re.compile(
    r"(?i)\b(password|passwd|api[_-]?key|access[_-]?token|"
    r"auth[_-]?token|bot[_-]?token|private[_-]?key|"
    r"authorization|credentials?|secret|token|bearer|cookie|"
    r"session(?:[_-]?id)?|chat[_-]?id|owner[_-]?id|"
    r"account[_-]?id)\b\s*(?:[:=]|\s+is\s+|\s+)\s*\S+")

_NUMBER_WORDS = {
    "zero": 0, "oh": 0, "one": 1, "two": 2, "three": 3,
    "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40,
    "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
    "ninety": 90}


def _plain_number_canon(text: str) -> str:
    """Identity with plain-English numbers folded (order12c:
    "hs-one" and "hs-1" armed twice; "fill one"/"fill 1"
    adopted twice).  Whole tokens only — registry names
    carrying "one" as a substring never fold."""
    tokens = re.findall(r"[a-z]+|[0-9]+", text)
    out, i = [], 0
    while i < len(tokens):
        tok = tokens[i]
        if tok in _NUMBER_WORDS:
            value = _NUMBER_WORDS[tok]
            if value >= 20 and i + 1 < len(tokens) \
                    and _NUMBER_WORDS.get(tokens[i + 1], 99) < 10:
                value += _NUMBER_WORDS[tokens[i + 1]]
                i += 1
            out.append(str(value))
        elif tok.isdigit():
            out.append(str(int(tok)))
        else:
            out.append(tok)
        i += 1
    return "".join(out)

_HONEST_KEYS = frozenset({
    "tokencount", "fencingtoken", "sweepindex",
    "plannedtargets", "pinbar"})
_STRONG_SECRET_PARTS = (
    "password", "passwd", "passphrase", "apikey",
    "accesstoken", "authtoken", "bottoken", "privatekey",
    "authorization", "credential", "secret", "cookie",
    "sessionid", "chatid", "ownerid", "mirrorid",
    "accountid")
_WEAK_SECRET_SEGMENTS = frozenset({
    "pwd", "auth", "bearer", "token", "session", "passwd"})


def _is_secret_key(key: str) -> bool:
    """Secret key dress without eating honest names
    (order12c: pass_phrase/pwd/auth/bearer persisted
    verbatim while token_count/fencing_token/session_*
    registry names were redacted/dropped)."""
    canon = re.sub(r"[^a-z0-9]", "", key.lower())
    if canon in _HONEST_KEYS:
        return False
    segments = [s for s in re.split(
        r"[^a-z0-9]+|(?<=[a-z])(?=[A-Z])", key) if s]
    segments = [s.lower() for s in segments]
    if segments and segments[0] == "session" and not (
            set(segments[1:]) & _WEAK_SECRET_SEGMENTS
            or any(part in canon
                   for part in _STRONG_SECRET_PARTS)):
        return False  # session_london / session_range names
    if any(part in canon for part in _STRONG_SECRET_PARTS):
        return True
    if canon in _WEAK_SECRET_SEGMENTS:
        return True
    if set(segments) & _WEAK_SECRET_SEGMENTS:
        return True
    return canon.startswith(("pwd", "bearer")) or canon.endswith(
        ("token", "secret", "password", "passwd", "cookie"))


_HONEST_PHRASES = re.compile(
    r"(?i)\b(token count|fencing token|pin bar|sweep index|"
    r"planned targets|session (?:london|new york|asia|"
    r"tokyo|open|range|drive|scope|opening))\b")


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
        text, lambda t: _SECRET_RE.sub(
            r"\1=<redacted>", t))[:2000]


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
        for key, item in value.items():
            if type(key) is not str or len(key) > 128:
                raise ValueError("order data key is corrupt")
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
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text
                   if not unicodedata.category(c).startswith("M")
                   and unicodedata.category(c) != "Cf")
    text = text.translate(_HOMOGLYPHS).casefold().strip()
    if re.fullmatch(r"\+?\d+(?:\.0+)?", text):
        return str(int(text.split(".")[0]))
    canon = _plain_number_canon(text)
    return canon or None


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
        canon = _id_canon(key)
        if canon is None:
            return None
        matches = [e for k, e in self.outbox.items()
                   if _id_canon(k) == canon]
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
        if broker_result == "filled":
            fill_id = _clean_id(detail.get("broker_fill_id"))
            if fill_id is None:
                return self._hold(entry, key,
                                  "filled without fill id")
            if any(_id_canon(seen) == fill_id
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
        and drained/adopted on the stale verdict)."""
        try:
            return (
                self._generation, self.phase,
                tuple((k, e.status, copy.deepcopy(e.data),
                       e.broker_order_id, e.broker_fill_id,
                       e.attempts)
                      for k, e in self.outbox.items()),
                tuple(sorted(self.seen_fill_ids)),
                tuple((e.idempotency_key, e.priority,
                       copy.deepcopy(e.data), e.enqueued_at)
                      for e in self.holding),
                tuple(sorted(self.processed_override_ids)))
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
                outcomes.append(self._hold(
                    entry, entry.idempotency_key,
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
        if any(_id_canon(done) == _clean_id(command_id)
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
            if any(_id_canon(seen) == fill_id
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
        if any(_id_canon(e.idempotency_key) == _clean_id(key)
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
                    extras = [e for e in self.holding
                              if e not in snapshot]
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
