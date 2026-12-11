"""Refused-opportunity lifecycle (owner correction 2026-12-11).

A pending placement refused as order.wrong_sided_price is NEVER
automatically converted into a market order, and never silently
dropped.  The opportunity transitions into
ENTRY_LEVEL_ALREADY_CROSSED and is re-evaluated under the
strategy's own entry contract: is the original setup still
valid, has the entry opportunity expired, or is a different
entry configuration justified by the strategy's own rules?  A
different entry configuration is a NEW, independently validated
entry through the full decision path — never a conversion of
the refused order.  No order-type change happens in the order
path, ever.

States:
- ``ENTRY_LEVEL_ALREADY_CROSSED`` — the level was crossed at
  refusal time.  The recorded fact of the refusal, with the P0
  evidence.  Non-terminal.
- ``awaiting_confirmation`` — the re-evaluation found the setup
  still valid (invalidation not breached, candidate inside its
  validity window, re-evaluation bound not reached).  The
  opportunity waits for the strategy's own next evaluation on
  its OWN trigger clock (from the registry spec — M15 for
  levels_h4_sup_buy — never a generic H1).  Non-terminal.
- ``expired`` (terminal) — the setup is invalid (invalidation
  breached by the live price), the candidate aged past its
  validity window, or the re-evaluation bound was reached.

This tracker is the order path's own record.  It is NOT the
setup lifecycle store, and that is deliberate: desk-native
candidates are never registered in the SetupLifecycleStore —
that store's trigger evaluation routes every armed setup on
its own clock, so registering a desk candidate there would
double-route it (the desk route AND the store trigger).  The
tracker covers all routes uniformly (roster, desk, layers,
resting-limit) because every pending placement funnels through
``_place_pending_order``.  The store tracks pattern SETUPS
from scans; this tracker tracks refused ORDER opportunities.
The journal is the audit trail; the tracker is the live state.

Bounds (retries stay bounded):
- Validity window: 6 entry-clock bars — the setup lifecycle's
  own default (``validity_bars = 6``), reused, not invented.
  The window anchors at the FIRST refusal; re-entries never
  extend it.
- Re-evaluation cap: 3 re-entries per opportunity — a setup
  refused 3 times at the same level is oscillating on it.  A
  4th refusal expires it.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

#: The level was crossed at refusal time (the recorded fact).
OPP_ENTRY_CROSSED = "entry_level_already_crossed"
#: Setup still valid; waits for the strategy's own next
#: evaluation on its own trigger clock.
OPP_AWAITING_CONFIRMATION = "awaiting_confirmation"
#: Terminal: invalid, aged out, or the re-evaluation bound hit.
OPP_EXPIRED = "expired"

#: Re-evaluations allowed per opportunity (a 4th refusal
#: expires it).  The validity window is the primary bound;
#: this stops a level-oscillation from cycling the full window.
MAX_RE_EVALUATIONS = 3


@dataclass
class Opportunity:
    """One refused opportunity and its current state."""

    key: str
    playbook: str
    direction: int
    entry_ref: float
    invalidation: float
    targets: list
    atr: float
    trigger_tf: str | None
    alert_id: str
    setup_key: str | None
    state: str = OPP_ENTRY_CROSSED
    refused_at: datetime | None = None
    expires_at: datetime | None = None
    age_s: float | None = None
    valid_at_execution: bool | None = None
    validity_reason: str = ""
    bid: float | None = None
    ask: float | None = None
    order_type: str = ""
    reason_code: str = ""
    message: str = ""
    re_evaluations: int = 0
    history: list = field(default_factory=list)

    def _record(self, state: str, now: datetime, detail: str = "") -> None:
        self.state = state
        self.history.append(
            {"state": state, "ts": now.isoformat(), "detail": detail})


def classify(*, direction: int, invalidation: float,
             live_bid: float | None, live_ask: float | None,
             age_s: float | None, validity_window_s: float | None,
             re_evaluations: int) -> tuple[str, bool, str]:
    """Re-evaluate a refused opportunity under the strategy's
    own structural facts.  Returns (state, valid_at_execution,
    reason).  Pure: no state, no I/O — the strategy's entry
    contract (its invalidation, its entry clock, its declared
    intent) is the authority; nothing here invents a new entry
    or changes an order type."""
    # The setup is dead when the live price breached the
    # invalidation: a long sells at the bid, a short buys at the
    # ask — the side that would exit the trade is the judge.
    breached = False
    if direction > 0 and live_bid is not None:
        breached = float(live_bid) <= float(invalidation)
    elif direction < 0 and live_ask is not None:
        breached = float(live_ask) >= float(invalidation)
    if breached:
        return (OPP_EXPIRED, False,
                ("invalidation breached at execution: live price "
                 f"through {float(invalidation):.2f}"))
    if age_s is not None and validity_window_s is not None \
            and float(age_s) > float(validity_window_s):
        return (OPP_EXPIRED, True,
                ("aged past validity window: candidate age "
                 f"{float(age_s):.0f}s over "
                 f"{float(validity_window_s):.0f}s"))
    if int(re_evaluations) >= MAX_RE_EVALUATIONS:
        return (OPP_EXPIRED, True,
                ("re-evaluation bound reached: refused "
                 f"{int(re_evaluations) + 1} times at the same level"))
    return (OPP_AWAITING_CONFIRMATION, True,
            ("setup still valid; awaits the strategy's own next "
             "evaluation on its own trigger clock"))


class OpportunityTracker:
    """The live refused opportunities, keyed by instance.

    The key is the setup's instance key when one exists
    (touch timestamp + direction + level — unique per setup
    instance), else playbook:direction:entry (best effort).
    The tracker never gates the order path: a fresh candidate
    is evaluated on its own merits whether or not it links.
    """

    def __init__(self) -> None:
        self._live: dict[str, Opportunity] = {}

    def get(self, key: str) -> Opportunity | None:
        return self._live.get(key)

    def live(self) -> list[Opportunity]:
        return list(self._live.values())

    def record_refusal(self, *, key: str, playbook: str,
                       direction: int, entry_ref: float,
                       invalidation: float, targets: list,
                       atr: float, trigger_tf: str | None,
                       alert_id: str, setup_key: str | None,
                       bid: float | None, ask: float | None,
                       order_type: str, age_s: float | None,
                       validity_window_s: float | None,
                       now: datetime) -> Opportunity:
        """A wrong-sided refusal: enter ENTRY_LEVEL_ALREADY_CROSSED
        and re-evaluate at once.  A re-entry on a live
        opportunity keeps the ORIGINAL expiry (the window
        anchors at the first refusal); an expired opportunity
        re-opens as a new cycle (a fresh candidate, freshly
        emitted by the playbook)."""
        existing = self._live.get(key)
        if existing is not None and existing.state != OPP_EXPIRED:
            opp = existing
            opp.re_evaluations += 1
            opp.refused_at = now
            opp.alert_id = alert_id
            opp.bid, opp.ask = bid, ask
            opp.order_type = order_type
            opp.age_s = age_s
            opp.reason_code = "order.wrong_sided_price"
        else:
            opp = Opportunity(
                key=key, playbook=playbook,
                direction=int(direction), entry_ref=float(entry_ref),
                invalidation=float(invalidation),
                targets=list(targets or []), atr=float(atr or 0.0),
                trigger_tf=trigger_tf, alert_id=alert_id,
                setup_key=setup_key, refused_at=now,
                bid=bid, ask=ask, order_type=order_type,
                age_s=age_s, reason_code="order.wrong_sided_price")
            if validity_window_s is not None:
                opp.expires_at = now + timedelta(
                    seconds=float(validity_window_s))
            if existing is not None:
                opp.history.append(
                    {"state": OPP_EXPIRED, "ts": now.isoformat(),
                     "detail": "re-opened after expiry: new cycle"})
            self._live[key] = opp
        opp._record(OPP_ENTRY_CROSSED, now,
                    "pending refused order.wrong_sided_price: "
                    f"{order_type} at {float(entry_ref):.2f} "
                    f"(bid {bid}, ask {ask})")
        state, valid, reason = classify(
            direction=int(direction), invalidation=float(invalidation),
            live_bid=bid, live_ask=ask, age_s=age_s,
            validity_window_s=validity_window_s,
            re_evaluations=opp.re_evaluations)
        opp.valid_at_execution = valid
        opp.validity_reason = reason
        opp._record(state, now, reason)
        return opp

    def link_candidate(self, key: str) -> Opportunity | None:
        """The awaiting opportunity a fresh candidate re-evaluates,
        if any.  A link is a journaled fact, never a gate."""
        opp = self._live.get(key)
        if opp is not None and opp.state == OPP_AWAITING_CONFIRMATION:
            return opp
        return None

    def sweep(self, now: datetime) -> list[Opportunity]:
        """Expire awaiting-confirmation opportunities whose
        validity window lapsed.  Returns the newly expired."""
        expired: list[Opportunity] = []
        for opp in list(self._live.values()):
            if opp.state != OPP_AWAITING_CONFIRMATION:
                continue
            if opp.expires_at is not None and now > opp.expires_at:
                opp._record(
                    OPP_EXPIRED, now,
                    "validity window lapsed with no fresh candidate")
                opp.validity_reason = (
                    "validity window lapsed with no fresh candidate")
                expired.append(opp)
        return expired
