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
import json
import math
import time
from dataclasses import dataclass, field


def _exact_int(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and math.isfinite(value) \
            and value.is_integer():
        return int(value)
    return None


def _clean_id(value) -> str | None:
    """A broker/command identity or None: empty and junk ids
    must never alias a real fill/order."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value) if value >= 0 else None
    if isinstance(value, str) and value.strip():
        return value
    return None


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

    # ---------------------------------------------------------- outbox
    def submit(self, key: str, data: dict) -> OutboxEntry:
        if _clean_id(key) is None or not isinstance(key, str):
            raise ValueError("idempotency key is not an identity")
        if not isinstance(data, dict):
            raise TypeError("outbox data is not a mapping")
        existing = self.outbox.get(key)
        if existing is not None:
            # Idempotent re-submit of the SAME intent returns
            # the live entry; a different intent under a used
            # key would erase an UNKNOWN order from the fence.
            if existing.data != data:
                raise ValueError(
                    "idempotency key already used for a "
                    "different order")
            return existing
        entry = OutboxEntry(idempotency_key=key,
                            data=copy.deepcopy(data))
        self.outbox[key] = entry
        if self.phase == "LIVE":
            # New unresolved work re-opens the fence: LIVE was
            # earned for the old book, not this one.
            self.phase = "RECONCILING"
            self.reconciliation_complete = False
        return entry

    def mark_unconfirmed(self, key: str) -> None:
        entry = self.outbox.get(key)
        # Only a sent-but-unanswered order becomes UNCONFIRMED;
        # a RESOLVED entry never resurrects.
        if entry is not None and entry.status == "PENDING":
            entry.status = "UNCONFIRMED"

    def unresolved(self) -> list[OutboxEntry]:
        return [e for e in self.outbox.values()
                if e.status in ("UNCONFIRMED", "UNKNOWN", "PENDING")]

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
        entry = self.outbox.get(key)
        if entry is None:
            return {"action": "not_found", "key": key}
        if entry.status == "RESOLVED":
            return {"action": "already_resolved", "key": key}
        if entry.status == "PENDING":
            return {"action": "not_sent", "key": key}
        if broker_detail is not None and not isinstance(
                broker_detail, dict):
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
            return {"action": "adopt_working", "key": key}
        if broker_result == "filled":
            fill_id = _clean_id(detail.get("broker_fill_id"))
            if fill_id is None:
                return self._hold(entry, key,
                                  "filled without fill id")
            if fill_id in self.seen_fill_ids:
                entry.status = "RESOLVED"
                return {"action": "duplicate_fill", "key": key,
                        "broker_fill_id": fill_id}
            self.seen_fill_ids.add(fill_id)
            entry.status = "RESOLVED"
            entry.broker_fill_id = fill_id
            entry.broker_order_id = _clean_id(
                detail.get("broker_order_id"))
            return {"action": "adopt_fill", "key": key,
                    "broker_fill_id": fill_id}
        if broker_result in ("rejected", "cancelled"):
            entry.status = "RESOLVED"
            return {"action": "resolve", "key": key,
                    "outcome": broker_result}
        if broker_result == "absent":
            entry.status = "RESOLVED"
            return {"action": "resubmit_same_key", "key": key}
        # unknown / timeout / broker unavailable / junk verdict
        return self._hold(entry, key,
                          str(detail.get("error", "timeout")))

    def _hold(self, entry: OutboxEntry, key: str,
              error: str) -> dict:
        entry.attempts += 1
        entry.last_error = error
        entry.status = "UNKNOWN"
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
            if entry.status == "PENDING":
                continue  # never sent: nothing to reconcile
            try:
                result, detail = broker_query(
                    entry.idempotency_key)
            except Exception as exc:  # noqa: BLE001 — UNKNOWN
                result, detail = "unknown", {
                    "error": f"broker query failed: {exc}"}
            outcomes.append(self.reconcile_one(
                entry.idempotency_key, result, detail))
        return outcomes

    def blocked_by_unknown(self) -> bool:
        return any(e.status == "UNKNOWN" for e in self.outbox.values())

    def retries_exhausted(self, key: str) -> bool:
        entry = self.outbox.get(key)
        return bool(entry and entry.attempts >= self.MAX_RETRIES)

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
                or not isinstance(command_id, str):
            return {"action": "rejected",
                    "reason": "command_id is not an identity",
                    "key": key}
        if command_id in self.processed_override_ids:
            return {"action": "duplicate_override",
                    "command_id": command_id}
        entry = self.outbox.get(key)
        if entry is None or entry.status != "UNKNOWN":
            return {"action": "rejected",
                    "reason": "target is not currently UNKNOWN",
                    "key": key}
        if detail is not None and not isinstance(detail, dict):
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
            if fill_id in self.seen_fill_ids:
                return {"action": "rejected",
                        "reason": "fill already adopted",
                        "key": key}
        frame = {"type": "override_resolved",
                 "command_id": command_id, "key": key,
                 "resolution": resolution, "reason": reason,
                 "detail": copy.deepcopy(detail or {})}
        try:
            frame["frame_hash"] = hashlib.sha256(
                json.dumps(frame, sort_keys=True).encode(
                    "utf-8")).hexdigest()
        except (TypeError, ValueError):
            return {"action": "rejected",
                    "reason": "detail is not journalable",
                    "key": key}
        self.processed_override_ids.add(command_id)
        entry.status = "RESOLVED"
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
        if _clean_id(key) is None or not isinstance(key, str) \
                or not isinstance(data, dict) \
                or _exact_int(priority) is None:
            return {"action": "shed", "key": key,
                    "reason": "holding entry is corrupt"}
        if any(e.idempotency_key == key for e in self.holding):
            return {"action": "held", "key": key,
                    "reason": "already_held"}
        if len(self.holding) >= self.holding_capacity:
            return {"action": "shed", "key": key,
                    "reason": "holding_queue_full"}
        self.holding.append(HoldingEntry(
            idempotency_key=key, data=copy.deepcopy(data),
            priority=_exact_int(priority)))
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
        ordered = sorted(self.holding,
                         key=lambda e: (-e.priority,
                                        e.enqueued_at))
        batch, rest = ordered[:size], ordered[size:]
        out: list[dict] = []
        kept: list[HoldingEntry] = []
        for entry in batch:
            if revalidate is not None:
                try:
                    valid = revalidate(entry)
                except Exception:  # noqa: BLE001 — keep, retry
                    # A failed revalidation is UNKNOWN, not
                    # stale: the entry stays held, never
                    # silently dropped with the batch.
                    kept.append(entry)
                    out.append({"action": "hold_revalidate_error",
                                "key": entry.idempotency_key})
                    continue
                if not valid:
                    out.append({"action": "dropped_stale",
                                "key": entry.idempotency_key})
                    continue
            out.append({"action": "drain",
                        "key": entry.idempotency_key})
        self.holding = kept + rest
        return out
