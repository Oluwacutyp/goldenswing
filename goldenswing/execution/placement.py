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
"""
from __future__ import annotations

import hashlib
import json
import math
import time
from dataclasses import dataclass, field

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

_TRANSITIONS = {
    # intended -> placing is the isolated-worker dispatch:
    # rehearsal still gates inside the worker before send,
    # the parent journals placing at dispatch.
    "intended": {"rehearsed", "placing", "refused", "unknown"},
    # A filling-mode retry re-rehearses; a halt landing between
    # rehearsal and send refuses with nothing sent.
    "rehearsed": {"placing", "refused", "unknown"},
    # placing -> rehearsed is the next filling mode's rehearsal
    # after a proven not-executed invalid-filling answer.
    "placing": {"confirmed", "refused", "unknown", "rehearsed"},
    "unknown": {"confirmed", "refused"},
    "confirmed": set(),
    "refused": set(),
}

#: States that block a retry of the same intent (no blind retry).
BLOCKING_STATES = frozenset(
    ("intended", "rehearsed", "placing", "confirmed", "unknown"))


def _num(value) -> float | None:
    if type(value) is bool or value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return out if math.isfinite(out) else None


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
    intent for that alert is unknown (runner registry check)."""
    def _f(v):
        n = _num(v)
        return None if n is None else round(n, 8)
    payload = {
        "alert_id": alert_id if type(alert_id) is str else "",
        "symbol": symbol if type(symbol) is str else "",
        "direction": direction if direction in (1, -1) else 0,
        "order_kind": order_kind if type(order_kind) is str
        else "market",
        "volume": _f(volume),
        "stop_loss": _f(stop_loss),
        "take_profit": _f(take_profit),
        "order_price": _f(order_price),
        "magic": magic if type(magic) is int else 0,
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

    @classmethod
    def from_request(cls, request, *, comment: str,
                     now: float | None = None) -> "Placement":
        alert_id = getattr(request, "alert_id", "")
        alert_id = alert_id if type(alert_id) is str else ""
        symbol = getattr(request, "symbol", "")
        symbol = symbol if type(symbol) is str else ""
        direction = getattr(request, "direction", 0)
        direction = direction if direction in (1, -1) else 0
        kind = getattr(request, "order_kind", "market")
        kind = kind if type(kind) is str and kind else "market"
        volume = _num(getattr(request, "volume", None)) or 0.0
        sl = _num(getattr(request, "stop_loss", None)) or 0.0
        tp = _num(getattr(request, "take_profit", None))
        price = _num(getattr(request, "order_price", None)) or 0.0
        magic = getattr(request, "magic", 0)
        magic = magic if type(magic) is int else 0
        is_layer = getattr(request, "is_layer", False) is True
        return cls(
            key=idempotency_key(
                alert_id=alert_id, symbol=symbol,
                direction=direction, order_kind=kind,
                volume=volume, stop_loss=sl, take_profit=tp,
                order_price=price, magic=magic,
                is_layer=is_layer),
            alert_id=alert_id, symbol=symbol,
            direction=direction, order_kind=kind, volume=volume,
            stop_loss=sl, take_profit=tp, order_price=price,
            magic=magic, is_layer=is_layer,
            comment=comment if type(comment) is str else "",
            created_ts=float(now if now is not None
                             else time.time()))

    @classmethod
    def from_record(cls, rec: dict) -> "Placement | None":
        """Rebuild from a journal placement record (restart seed).
        A corrupt record is None, never a guessed placement."""
        if not isinstance(rec, dict):
            return None
        key = rec.get("placement_key")
        state = rec.get("placement_state")
        if type(key) is not str or not key \
                or state not in STATES:
            return None
        created = _num(rec.get("created_ts"))
        if created is None:
            # Journal ts is the fallback instant.
            ts = rec.get("ts")
            created = None
            if type(ts) is str:
                try:
                    from datetime import datetime
                    created = datetime.fromisoformat(
                        ts.replace("Z", "+00:00")).timestamp()
                except (ValueError, OverflowError, OSError):
                    created = None
            if created is None:
                return None
        direction = rec.get("direction")
        ticket = rec.get("ticket")
        return cls(
            key=key,
            alert_id=rec.get("alert_id")
            if type(rec.get("alert_id")) is str else "",
            symbol=rec.get("symbol")
            if type(rec.get("symbol")) is str else "",
            direction=direction if direction in (1, -1) else 0,
            order_kind=rec.get("order_kind")
            if type(rec.get("order_kind")) is str else "market",
            volume=_num(rec.get("volume")) or 0.0,
            stop_loss=_num(rec.get("stop_loss")) or 0.0,
            take_profit=_num(rec.get("take_profit")),
            order_price=_num(rec.get("order_price")) or 0.0,
            magic=rec.get("magic")
            if type(rec.get("magic")) is int else 0,
            is_layer=rec.get("is_layer") is True,
            comment=rec.get("comment")
            if type(rec.get("comment")) is str else "",
            created_ts=created, state=state,
            ticket=ticket if type(ticket) is int
            and ticket > 0 else None,
            reason_code=rec.get("reason_code")
            if type(rec.get("reason_code")) is str else None)

    def transition(self, state: str, *, ticket=None,
                   reason_code=None) -> bool:
        """Move the machine; illegal moves refuse (False) and
        leave the state untouched — a confirmed placement can
        never flip back to placing for a blind retry."""
        if state not in _TRANSITIONS.get(self.state, set()):
            return False
        self.history.append((self.state, state))
        self.state = state
        if type(ticket) is int and ticket > 0:
            self.ticket = ticket
        if type(reason_code) is str and reason_code:
            self.reason_code = reason_code
        return True

    def record(self, state: str | None = None) -> dict:
        """Journal record for a transition (fsynced by type)."""
        return {
            "type": "placement",
            "placement_key": self.key,
            "placement_state": state or self.state,
            "alert_id": self.alert_id,
            "symbol": self.symbol,
            "direction": self.direction,
            "order_kind": self.order_kind,
            "volume": self.volume,
            "stop_loss": self.stop_loss,
            "take_profit": self.take_profit,
            "order_price": self.order_price,
            "magic": self.magic,
            "is_layer": self.is_layer,
            "comment": self.comment,
            "comment_hash": comment_hash(self.comment),
            "created_ts": self.created_ts,
            "ticket": self.ticket,
            "reason_code": self.reason_code,
        }

    def unknown_expired(self, now: float,
                        window: float = UNKNOWN_WINDOW_S) -> bool:
        return self.state in ("intended", "rehearsed", "placing",
                              "unknown") \
            and _num(now) is not None \
            and float(now) - self.created_ts > window


def _row_field(row, name):
    if isinstance(row, dict):
        return row.get(name)
    return getattr(row, name, None)


def _norm_symbol(symbol) -> str | None:
    if type(symbol) is not str:
        return None
    norm = "".join(c for c in symbol.upper() if c.isalnum())
    return norm or None


def _same_symbol(a, b) -> bool:
    na, nb = _norm_symbol(a), _norm_symbol(b)
    if na is None or nb is None:
        return False
    if na == nb:
        return True
    # Broker suffix variants of the same gold instrument
    # (XAUUSD vs XAUUSDm) are one symbol; anything else is not.
    return na.startswith("XAUUSD") and nb.startswith("XAUUSD")


def match_adoption(placement: Placement, rows, *,
                   now: float | None = None,
                   window: float = UNKNOWN_WINDOW_S):
    """The broker row that IS this placement's fill, or None.

    Every leg must agree: symbol (suffix variants of gold count),
    direction, volume (exact or a partial fill at/below the
    requested lots), comment hash (or the alert identity the
    comment carries), magic when the row states one, and open
    time inside [created-60s, created+window].  A row with no
    provable open time never matches — adoption on a guess is
    how a stranger's position gets managed as ours."""
    if placement.state not in ("intended", "rehearsed",
                               "placing", "unknown"):
        return None
    want_hash = comment_hash(placement.comment)
    for row in rows or ():
        if not _same_symbol(_row_field(row, "symbol"),
                            placement.symbol):
            continue
        direction = _row_field(row, "direction")
        if direction not in (1, -1) \
                or direction != placement.direction:
            continue
        volume = _num(_row_field(row, "volume"))
        if volume is None or volume <= 0 \
                or volume > placement.volume * (1 + 1e-9) + 1e-9:
            continue
        row_comment = _row_field(row, "comment")
        row_alert = _row_field(row, "alert_id")
        comment_ok = (
            type(row_comment) is str and row_comment
            and comment_hash(row_comment) == want_hash) or (
            type(row_alert) is str and row_alert
            and placement.alert_id
            and row_alert == placement.alert_id)
        if not comment_ok:
            continue
        magic = _row_field(row, "magic")
        if type(magic) is int and placement.magic \
                and magic != placement.magic:
            continue
        opened = _num(_row_field(row, "open_time"))
        if opened is None:
            opened = _num(_row_field(row, "time"))
        if opened is None or opened <= 0:
            continue
        if not (placement.created_ts - 60.0 <= opened
                <= placement.created_ts + window):
            continue
        return row
    return None


class BrokerFreshnessCache:
    """Cached broker snapshot with a freshness stamp.

    ``get`` serves the cache only inside the TTL; past it the
    loader refetches, and a failed refetch returns the stale
    value MARKED stale (fresh=False) so callers fail closed
    instead of authorising on old evidence."""

    def __init__(self, ttl: float = BROKER_CACHE_TTL_S,
                 clock=time.monotonic):
        self.ttl = ttl if _num(ttl) and ttl > 0 \
            else BROKER_CACHE_TTL_S
        self._clock = clock
        self._value = None
        self._stamp: float | None = None

    def get(self, loader):
        """(value, fresh): fresh only when fetched within TTL."""
        now = self._clock()
        if self._stamp is not None \
                and now - self._stamp <= self.ttl:
            return self._value, True
        try:
            value = loader()
        except Exception:  # noqa: BLE001 - stale, marked
            return self._value, False
        self._value = value
        self._stamp = self._clock()
        return value, True

    def invalidate(self) -> None:
        self._value = None
        self._stamp = None


def friction_verdict(*, spread, stop_distance) -> tuple[bool, str]:
    """(passes, why): spread/stop > 0.10 refuses, setup alive.

    Unmeasurable friction (zero/crossed/unreadable spread or a
    non-positive stop) refuses too — an unmeasured quote is not
    free friction.  Exactly 0.10 passes (strictly-above bound)."""
    spread_n = _num(spread)
    stop_n = _num(stop_distance)
    if spread_n is None or stop_n is None \
            or spread_n <= 0 or stop_n <= 0:
        return False, ("friction gate: spread/stop not "
                       "measurable — refused pre-send, "
                       "setup stays alive")
    if spread_n <= stop_n * FRICTION_RATIO_LIMIT * (1 + 1e-12):
        return True, ""
    return False, (f"friction gate: spread {spread_n:.3f} is "
                   f"{spread_n / stop_n:.3f} of stop distance "
                   f"{stop_n:.3f} (> 0.10) — refused pre-send, "
                   "setup stays alive")


def setup_alive(*, expires_ts, now, invalidated=False) -> bool:
    """A setup may place only while alive: not invalidated and
    not past its expiry.  No stated expiry means the lifecycle
    set no lifetime bound (alive until invalidated); a stated
    but unreadable expiry, or an unreadable clock beside one,
    is unproven and refuses."""
    if invalidated is True:
        return False
    if expires_ts is None:
        return True
    exp = _num(expires_ts)
    now_n = _num(now)
    if exp is None or now_n is None:
        return False
    return now_n <= exp
