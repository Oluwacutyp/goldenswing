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
- ``awaiting_confirmation`` — validity conviction holds under
  continuous re-judgment against current context.  The
  opportunity waits for the strategy's own next evaluation on
  its OWN trigger clock (from the registry spec — M15 for
  levels_h4_sup_buy — never a generic H1).  Non-terminal.
- ``expired`` (terminal) — validity conviction collapsed:
  the evidence (invalidation breach as overwhelming evidence,
  bias/structure/regime turning, level consumed, repeated
  refusals at the level as consumption evidence) argued the
  setup dead.  Never because bars passed or a count was hit.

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

Validity (owner correction 2026-12-12): no 6-bar window, no
3-refusal cap.  Age and refusal count are evidence inputs —
repeated refusals at the same level argue the level is being
consumed, with growing weight — and the opportunity dies only
when conviction collapses under re-judgment
(execution/validity.py).  It can wait days if the context
still argues for it.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone

#: The level was crossed at refusal time (the recorded fact).
OPP_ENTRY_CROSSED = "entry_level_already_crossed"
#: Setup still valid; waits for the strategy's own next
#: evaluation on its own trigger clock.
OPP_AWAITING_CONFIRMATION = "awaiting_confirmation"
#: Terminal: validity conviction collapsed.
OPP_EXPIRED = "expired"

#: DEPRECATED (owner 2026-12-12): the old re-evaluation cap.
#: Refusals are consumption evidence now, never a count kill.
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
    validity: object = None      # validity.ValidityState
    last_verdict: dict | None = None

    def _record(self, state: str, now: datetime, detail: str = "") -> None:
        self.state = state
        if type(self.history) is not list:
            # A forged history container must not crash the
            # order path or strand the record.
            try:
                self.history = list(self.history) \
                    if isinstance(self.history, (list, tuple)) \
                    else []
            except BaseException:  # noqa: BLE001
                self.history = []
        from ..finite import _clean_str
        self.history.append(
            {"state": state,
             "ts": datetime.isoformat(now)
             if isinstance(now, datetime) else None,
             "detail": _clean_str(_redact(detail))})


def _finite(value) -> float | None:
    if isinstance(value, (bool, str, bytes)):
        return None
    # Stored value only: a lying float subclass read three
    # times stored 1e308 as a score (judge9c).
    try:
        if isinstance(value, float):
            f = float.__float__(value)
        elif isinstance(value, int):
            f = float(int.__int__(value))
        elif type(value).__module__.startswith(
                ("numpy", "fractions", "decimal")):
            f = float(value)
        else:
            return None
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - hostile __float__
        return None
    return f if math.isfinite(f) else None


_SECRET_TEXT = None


def _redact(value, cap=500) -> str:
    global _SECRET_TEXT
    if type(value) is not str:
        return ""
    if _SECRET_TEXT is None:
        import re as _re
        _SECRET_TEXT = _re.compile(
            r"(?i)\b(?:token|secret|password|passwd|pwd|"
            r"api[_\- ]?key|authorization|bearer|credential)"
            r"\s*(?:[:=]|\s)\s*\S+"
            r"|\b(?:sk|pk)[-_][A-Za-z0-9_-]{6,}"
            r"|\bgh[pousr]_[A-Za-z0-9]{10,}"
            r"|\bxox[baprs]-[A-Za-z0-9-]{6,}"
            r"|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"
            r"|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\."
            r"[A-Za-z0-9_-]{4,}")
    return _SECRET_TEXT.sub("<redacted>", value[:cap])


def _stored_seq(value, cap):
    if isinstance(value, list):
        return list.__getitem__(value, slice(cap))
    if isinstance(value, tuple):
        return list(tuple.__getitem__(value, slice(cap)))
    return None


def _price(value) -> float | None:
    f = _finite(value)
    return f if f is not None and 1e-4 <= f <= 1e7 else None


def _name(value, *, allow_empty: bool = False) -> str | None:
    # Exact stored string: a lying str subclass borrowed
    # "M5"/"avoidable" by hash/eq (judge9c).
    if type(value) is not str or len(value) > 512 \
            or "\x00" in value:
        return None
    if not allow_empty and not value.strip():
        return None
    return value


def _key(value) -> str | None:
    """Tracker key: a bounded non-empty string, else None.
    Unhashable/junk keys raised TypeError into the order path
    (order4a) — they are simply unknown identities here."""
    name = _name(value)
    if name is None:
        return None
    # Respelled identity is one identity: "k"/"k " (judge7c),
    # zero-width and fullwidth respellings (judge8c) were two
    # live opportunities for one setup.  Case and separators
    # are the instance key's own facts and stay.
    import re as _re
    import unicodedata
    text = str.__str__(name)
    # Encoded spellings are the key they encode (judge10c:
    # "%6b1" / "&#107;1" were twin opportunities beside "k1").
    for _ in range(3):
        decoded = _re.sub(
            r"%([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1), 16)), text)
        decoded = _re.sub(
            r"&#x([0-9A-Fa-f]{1,6});",
            lambda m: chr(int(m.group(1), 16))
            if int(m.group(1), 16) <= 0x10FFFF else " ",
            decoded)
        decoded = _re.sub(
            r"&#([0-9]{1,7});",
            lambda m: chr(int(m.group(1)))
            if int(m.group(1)) <= 0x10FFFF else " ", decoded)
        if decoded == text:
            break
        text = decoded
    text = unicodedata.normalize("NFKD", text).strip()
    _confusable = {
        "\u0430": "a", "\u0435": "e", "\u043e": "o",
        "\u0440": "p", "\u0441": "c", "\u0445": "x",
        "\u0443": "y", "\u0455": "s", "\u0456": "i",
        "\u0458": "j", "\u04bb": "h",
        "\u03b1": "a", "\u03b5": "e", "\u03bf": "o",
        "\u03c1": "p", "\u03c4": "t", "\u03bd": "v",
        "\u03ba": "k", "\u03b9": "i", "\u03c7": "x",
        "\u03c5": "u", "\u03b7": "n"}
    text = "".join(
        _confusable.get(c, c) for c in text
        if unicodedata.category(c) not in ("Cf", "Mn", "Me"))
    return text or None


def _sound_conviction(validity) -> float | None:
    """Conviction from stored log-odds, never a subclass
    property: a forged validity object cannot journal a
    keep over a collapsed state."""
    from .validity import ValidityState, _sigmoid
    if not isinstance(validity, ValidityState):
        return None
    return _sigmoid(ValidityState._log_odds(validity))


def classify(*, direction: int, invalidation: float,
             live_bid: float | None, live_ask: float | None,
             age_s: float | None = None,
             validity_window_s: float | None = None,
             re_evaluations: int = 0,
             conviction: float | None = None
             ) -> tuple[str, bool, str]:
    """Re-evaluate a refused opportunity.  Returns (state,
    valid_at_execution, reason).

    Owner correction 2026-12-12: age and refusal count never
    expire anything — they are evidence on the record.  The
    opportunity dies when validity conviction collapses
    (``conviction`` from execution/validity.py re-judgment)
    or when the live price has breached the invalidation —
    overwhelming evidence that collapses conviction through
    the same arithmetic.  ``age_s`` / ``validity_window_s``
    are accepted for record compatibility and never kill.
    """
    # Unreadable is never valid (order4a): NaN bid/invalidation/
    # conviction compared False everywhere and read as "still
    # valid" (valid_at_execution=True); junk strings raised.
    # Direction/invalidation/conviction junk expires the
    # record; an unreadable live quote cannot prove validity
    # either — it waits, explicitly not valid.
    d = direction if isinstance(direction, int) \
        and not isinstance(direction, bool) \
        and direction in (1, -1) else 0
    inv = _price(invalidation)
    if d == 0 or inv is None:
        return (OPP_EXPIRED, False,
                ("opportunity unreadable (direction/invalidation) "
                 "— validity cannot be established, expired"))
    conv = None
    if conviction is not None:
        conv = _finite(conviction)
        if conv is None or not 0.0 <= conv <= 1.0:
            return (OPP_EXPIRED, False,
                    ("validity conviction unreadable — expired, "
                     "never valid on junk evidence"))
    bid = _price(live_bid) if live_bid is not None else None
    ask = _price(live_ask) if live_ask is not None else None
    live = bid if d > 0 else ask
    if live is not None and (
            not 0.1 <= live / inv <= 10.0
            or (bid is not None and ask is not None
                and ask - bid > live * 0.1)):
        # A foreign-scale quote (another instrument's price,
        # a points-as-price read, a crossed-wide book) cannot
        # prove this setup valid (judge10c).
        return (OPP_AWAITING_CONFIRMATION, False,
                ("live quote is foreign-scale against the "
                 "invalidation — validity unproven, awaiting "
                 "a measurable quote"))
    if live is None or (bid is not None and ask is not None
                        and bid > ask):
        return (OPP_AWAITING_CONFIRMATION, False,
                ("live quote unreadable — validity unproven, "
                 "awaiting a measurable quote"))
    breached = live <= inv if d > 0 else live >= inv
    if breached:
        return (OPP_EXPIRED, False,
                ("invalidation breached at execution: live price "
                 f"through {inv:.6f} — "
                 "overwhelming evidence, conviction collapsed"))
    if conv is not None and conv < 0.35:
        age = _finite(age_s)
        re_evals = re_evaluations if isinstance(
            re_evaluations, int) and not isinstance(
            re_evaluations, bool) and re_evaluations >= 0 else 0
        return (OPP_EXPIRED, True,
                (f"validity conviction collapsed to "
                 f"{conv:.6f} under re-judgment "
                 f"(age {age}s, {re_evals} "
                 "re-evaluations — evidence, not the reason)"))
    return (OPP_AWAITING_CONFIRMATION, True,
            ("setup still valid; awaits the strategy's own next "
             "evaluation on its own trigger clock"))


def _foreign_geometry(entry_f, inv_f, targets_f, d) -> bool:
    """Stop/target geometry at a foreign scale: a stop half
    the price away, a target 10x the entry, or a target R
    past 1000 is another instrument's geometry (judge10c)."""
    if entry_f is None or not d:
        return False
    if inv_f is not None and abs(entry_f - inv_f) \
            > entry_f * 0.5:
        return True
    for target in targets_f:
        if not 0.1 <= target / entry_f <= 10.0:
            return True
        if inv_f is not None and abs(entry_f - inv_f) > 0 \
                and abs(target - entry_f) \
                / abs(entry_f - inv_f) > 1000.0:
            return True
    return False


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
        k = _key(key)
        return self._live.get(k) if k is not None else None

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
        and re-evaluate at once.  No expiry is anchored — the
        opportunity lives while validity conviction holds.
        Each re-refusal at the same level is consumption
        evidence fed into the conviction state (the level is
        being spent), never a count cap.  An expired
        opportunity re-opens as a new cycle (a fresh candidate,
        freshly emitted by the playbook).

        Validation (order4a): junk identity/geometry/clock
        recorded an awaiting, valid opportunity (or raised).
        An unreadable record returns a detached expired
        opportunity — never stored, never valid, and it never
        mutates a live opportunity recorded under the key.
        A re-refusal whose geometry does not match the live
        record under its key is likewise not merged."""
        now_ok = isinstance(now, datetime) \
            and 2000 <= now.year <= 2100
        now_f = now if now_ok else datetime.now(timezone.utc)
        k = _key(key)
        if k is not None and _redact(k, 512) != k:
            k = None  # a secret-shaped key never stores
        pb = _name(playbook)
        if pb is not None:
            pb = _redact(pb, 512)
        d = direction if isinstance(direction, int) \
            and not isinstance(direction, bool) \
            and direction in (1, -1) else 0
        entry_f = _price(entry_ref)
        inv_f = _price(invalidation)
        atr_f = _finite(atr)
        atr_ok = atr_f is not None and 0.0 <= atr_f <= 1e7
        targets_f: list[float] = []
        _stored_targets = _stored_seq(targets, 65)
        targets_ok = _stored_targets is not None \
            and len(_stored_targets) <= 64
        if targets_ok:
            for t in _stored_targets:
                tf = _price(t)
                if tf is None or (d and entry_f is not None
                                  and (tf - entry_f) * d
                                  <= entry_f * 1e-5):
                    targets_ok = False
                    break
                targets_f.append(tf)
        alert_s = _name(alert_id, allow_empty=True)
        if alert_s is not None:
            alert_s = _redact(alert_s, 512)
        setup_s = _name(setup_key) if setup_key is not None else None
        if setup_s is not None:
            setup_s = _redact(setup_s, 512)
        trigger_s = _name(trigger_tf) \
            if trigger_tf is not None else None
        if trigger_s is not None and trigger_s not in (
                "M1", "M3", "M5", "M15", "M30", "H1", "H2",
                "H4", "D1", "W1", "MN1"):
            # A fake clock ("X9") awaited re-evaluation on
            # a timeframe nothing dispatches on (judge7c).
            trigger_s = None
        order_s = _name(order_type, allow_empty=True)
        if order_s is not None:
            order_s = _redact(order_s, 512)
        age_f = _finite(age_s) if age_s is not None else None
        if age_s is not None and (age_f is None or age_f < 0):
            age_f = None
        bid_f = _price(bid) if bid is not None else None
        ask_f = _price(ask) if ask is not None else None
        problems = []
        if k is None:
            problems.append("key is not a bounded name")
        if pb is None:
            problems.append("playbook is not a bounded name")
        if d == 0:
            problems.append("direction is not exactly +/-1")
        if entry_f is None:
            problems.append("entry_ref is not a finite price")
        if inv_f is None:
            problems.append("invalidation is not a finite price")
        if d and entry_f is not None and inv_f is not None \
                and (entry_f - inv_f) * d <= entry_f * 1e-5:
            # Epsilon-close invalidation/targets assessed
            # awaiting+valid (judge7c).
            problems.append("invalidation wrong side of / "
                            "epsilon-close to entry")
        if _foreign_geometry(entry_f, inv_f, targets_f, d):
            problems.append("geometry is foreign-scale")
        if atr_ok and entry_f is not None and atr_f > entry_f:
            atr_ok = False
        if not atr_ok:
            problems.append("atr is not a finite non-negative number")
        if not targets_ok:
            problems.append("targets are not ahead-of-entry prices")
        if alert_s is None or order_s is None \
                or (setup_key is not None and setup_s is None) \
                or (trigger_tf is not None and trigger_s is None):
            problems.append("identity fields are not bounded names")
        if not now_ok:
            problems.append("now is not a datetime")
        existing = self._live.get(k) if k is not None else None
        if not problems and existing is not None \
                and type(existing.state) is str \
                and existing.state != OPP_EXPIRED and (
                    existing.playbook != pb
                    or existing.direction != d
                    or abs(existing.entry_ref - entry_f)
                    > max(1e-9, entry_f * 1e-9)
                    or abs(existing.invalidation - inv_f)
                    > max(1e-9, inv_f * 1e-9)):
            problems.append(
                "geometry does not match the live record "
                "under this key")
        if problems:
            opp = Opportunity(
                key=k or "invalid", playbook=pb or "invalid",
                direction=d, entry_ref=entry_f or 0.0,
                invalidation=inv_f or 0.0, targets=targets_f,
                atr=atr_f if atr_ok else 0.0,
                trigger_tf=trigger_s, alert_id=alert_s or "",
                setup_key=setup_s, refused_at=now_f,
                bid=bid_f, ask=ask_f, order_type=order_s or "",
                age_s=age_f,
                reason_code="order.wrong_sided_price",
                valid_at_execution=False,
                validity_reason="unreadable refusal record: "
                                + "; ".join(problems))
            opp._record(OPP_EXPIRED, now_f, opp.validity_reason)
            return opp
        if existing is not None and type(existing.state) is str \
                and existing.state != OPP_EXPIRED:
            opp = existing
            # A forged count (junk/negative) must not crash
            # the order path or erase consumption evidence.
            prior_evals = opp.re_evaluations \
                if type(opp.re_evaluations) is int \
                and opp.re_evaluations >= 0 else 0
            opp.re_evaluations = min(10 ** 9, prior_evals + 1)
            opp.refused_at = now_f
            opp.alert_id = alert_s
            opp.bid, opp.ask = bid_f, ask_f
            opp.order_type = order_s
            opp.age_s = age_f
            # Current facts, not stale ones: a re-refusal on a
            # different trigger clock / targets / ATR must not
            # keep awaiting on the old clock and geometry.
            opp.targets = list(targets_f)
            opp.atr = atr_f
            opp.trigger_tf = trigger_s
            opp.setup_key = setup_s
            opp.expires_at = None  # nothing expires by clock
            opp.reason_code = "order.wrong_sided_price"
        else:
            opp = Opportunity(
                key=k, playbook=pb,
                direction=d, entry_ref=entry_f,
                invalidation=inv_f,
                targets=targets_f, atr=atr_f,
                trigger_tf=trigger_s, alert_id=alert_s,
                setup_key=setup_s, refused_at=now_f,
                bid=bid_f, ask=ask_f, order_type=order_s,
                age_s=age_f, reason_code="order.wrong_sided_price")
            # expires_at stays None: nothing expires by clock.
            # validity_window_s is recorded evidence only.
            opp.expires_at = None
            if existing is not None:
                opp.history.append(
                    {"state": OPP_EXPIRED,
                     "ts": datetime.isoformat(now_f),
                     "detail": "re-opened after expiry: new cycle"})
            self._live[k] = opp
        now = now_f
        bid, ask, age_s, order_type = bid_f, ask_f, age_f, order_s
        entry_ref, invalidation, direction = entry_f, inv_f, d
        from .validity import ValidityState as _VS
        if not isinstance(opp.validity, _VS):
            # Junk/forged validity object: fresh plain state,
            # never a property that lies or raises into the
            # order path.
            opp.validity = _VS(prior=0.6)
        if opp.re_evaluations > 0:
            # Repeated refusal at the level: consumption
            # evidence, growing with each oscillation.
            from .validity import Evidence, EvidenceWeights, rejudge
            verdict = rejudge(
                opp.validity,
                [Evidence(
                    "zone_consumption",
                    -min(0.9, 0.3 * opp.re_evaluations),
                    f"refused {opp.re_evaluations + 1}x at the "
                    "same level — level being consumed")],
                EvidenceWeights())
            opp.last_verdict = {
                "conviction": round(verdict.conviction, 3),
                "detail": verdict.detail}
        opp._record(OPP_ENTRY_CROSSED, now,
                    "pending refused order.wrong_sided_price: "
                    f"{order_type} at {float(entry_ref):.2f} "
                    f"(bid {bid}, ask {ask})")
        state, valid, reason = classify(
            direction=int(direction), invalidation=float(invalidation),
            live_bid=bid, live_ask=ask, age_s=age_s,
            validity_window_s=validity_window_s,
            re_evaluations=opp.re_evaluations,
            conviction=_sound_conviction(opp.validity))
        opp.valid_at_execution = valid
        opp.validity_reason = reason
        opp._record(state, now, reason)
        return opp

    def link_candidate(self, key: str) -> Opportunity | None:
        """The awaiting opportunity a fresh candidate re-evaluates,
        if any.  A link is a journaled fact, never a gate."""
        k = _key(key)
        opp = self._live.get(k) if k is not None else None
        if opp is not None and type(opp.state) is str \
                and opp.state == OPP_AWAITING_CONFIRMATION:
            return opp
        return None

    def sweep(self, now: datetime, rejudge=None
              ) -> list[Opportunity]:
        """Re-judge awaiting-confirmation opportunities.

        Owner correction 2026-12-12: the sweep never expires by
        clock.  ``rejudge`` (runner-supplied) reads current
        context and returns a conviction (or None to abstain);
        collapse expires, journaled with the evidence.  Without
        a rejudge callback nothing expires — time alone is not
        a verdict.  Returns the newly expired.
        """
        expired: list[Opportunity] = []
        if rejudge is None or not isinstance(now, datetime):
            return expired
        # Snapshot the WHOLE book before any callback
        # (judge9c identity/geometry, deepened judge10c): a
        # rejudge rewriting history, deleting its record and
        # planting a twin, or editing the next opportunity
        # applied its verdict to a book nobody recorded.
        # The one honest mutation is the judged record's own
        # validity state advancing under re-judgment (the
        # runner's validity.rejudge), plus setting it when
        # absent.
        import copy as _copy

        def _snap_opp(opp):
            fields = {}
            for attr in (
                    "key", "playbook", "direction", "entry_ref",
                    "invalidation", "trigger_tf", "alert_id",
                    "setup_key", "state", "refused_at",
                    "expires_at", "age_s", "valid_at_execution",
                    "validity_reason", "bid", "ask",
                    "order_type", "reason_code", "message",
                    "re_evaluations"):
                fields[attr] = getattr(opp, attr, None)
            fields["targets"] = (
                list(opp.targets)
                if isinstance(getattr(opp, "targets", None),
                              (list, tuple)) else None)
            fields["history"] = _copy.deepcopy(
                opp.history) if isinstance(
                    getattr(opp, "history", None), list) else None
            fields["last_verdict"] = _copy.deepcopy(
                getattr(opp, "last_verdict", None))
            fields["validity"] = getattr(opp, "validity", None)
            validity = fields["validity"]
            fields["validity_fields"] = (
                {a: _copy.deepcopy(getattr(validity, a, None))
                 for a in ("prior", "log_odds", "bars_judged",
                           "last_evidence", "last_movers",
                           "history")}
                if validity is not None else None)
            return fields

        def _restore_opp(opp, fields, *, own=False):
            for attr, value in fields.items():
                if attr in ("validity", "validity_fields"):
                    continue
                try:
                    setattr(opp, attr, _copy.deepcopy(value))
                except BaseException:  # noqa: BLE001,S110
                    pass
            if own:
                # Own validity may advance; a replacement is
                # only the honest set-when-absent.
                if fields["validity"] is not None:
                    try:
                        opp.validity = fields["validity"]
                    except BaseException:  # noqa: BLE001,S110
                        pass
            else:
                try:
                    opp.validity = fields["validity"]
                    validity = fields["validity"]
                    if validity is not None and \
                            fields["validity_fields"]:
                        for attr, value in \
                                fields["validity_fields"].items():
                            setattr(validity, attr,
                                    _copy.deepcopy(value))
                except BaseException:  # noqa: BLE001,S110
                    pass

        def _mutated(opp, fields, *, own=False):
            current = _snap_opp(opp)
            # A callback recording its own terminal
            # transition (census4c pin: history prefix
            # preserved, state expired) is honoured, never
            # overwritten by the verdict.
            terminal = own and fields["state"] == \
                OPP_AWAITING_CONFIRMATION and current["state"] \
                == OPP_EXPIRED and isinstance(
                    current["history"], list) and isinstance(
                    fields["history"], list) and current[
                    "history"][:len(fields["history"])] == \
                fields["history"] and len(
                    current["history"]) > len(fields["history"])
            for attr, value in fields.items():
                if terminal and attr in ("state", "history"):
                    continue
                if attr == "validity_fields":
                    if own:
                        continue
                    if current[attr] != value:
                        return True
                elif attr == "validity":
                    if own:
                        if value is not None \
                                and current[attr] is not value:
                            return True
                    elif current[attr] is not value:
                        return True
                elif current[attr] != value:
                    return True
            return False

        book_snapshot = {k: opp for k, opp in
                         list(self._live.items())}
        snapshots = {id(opp): _snap_opp(opp)
                     for opp in book_snapshot.values()}
        awaiting = [opp for opp in book_snapshot.values()
                    if type(opp.state) is str
                    and opp.state == OPP_AWAITING_CONFIRMATION]

        def _book_mutated(own):
            if {k: id(v) for k, v in self._live.items()} != \
                    {k: id(v) for k, v in
                     book_snapshot.items()}:
                return True
            return any(
                _mutated(opp, snapshots[id(opp)],
                         own=opp is own)
                for opp in book_snapshot.values())

        def _book_restore(own):
            self._live = dict(book_snapshot)
            for opp in book_snapshot.values():
                _restore_opp(opp, snapshots[id(opp)],
                             own=opp is own)

        for opp in awaiting:
            if _book_mutated(opp):
                _book_restore(opp)
                continue
            try:
                verdict = rejudge(opp)
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001 - abstains
                if _book_mutated(opp):
                    _book_restore(opp)
                continue
            if _book_mutated(opp):
                _book_restore(opp)
                continue
            if opp.state == OPP_EXPIRED:
                # Callback's own terminal record stands;
                # the verdict does not overwrite it.
                snapshots[id(opp)] = _snap_opp(opp)
                continue
            if verdict is None:
                continue
            if isinstance(verdict, list):
                verdict = list.__getitem__(verdict, slice(3))
            elif isinstance(verdict, tuple):
                verdict = list(tuple.__getitem__(
                    verdict, slice(3)))
            else:
                continue
            if len(verdict) != 2:
                continue
            conviction, detail = verdict
            conv = _finite(conviction)
            if conv is None or not 0.0 <= conv <= 1.0:
                continue
            from ..finite import _clean_str
            detail = _clean_str(_redact(detail))
            opp.last_verdict = {
                "conviction": round(conv, 4),
                "detail": detail}
            # The verdict's own writes become the new
            # baseline for the next record's scan.
            snapshots[id(opp)] = _snap_opp(opp)
            if conv < 0.35:
                opp._record(OPP_EXPIRED, now, detail)
                opp.validity_reason = detail
                snapshots[id(opp)] = _snap_opp(opp)
                expired.append(opp)
        return expired


# ------------------------------------------------------- missed opportunities
# P2 of the owner program (2026-12-11): the engine must learn from
# every outcome, including the ones it did not take.  A candidate
# that ends refused / expired / invalidated / market-closed is a
# MISSED opportunity — recorded here, on the same engine as the
# refused-opportunity tracker above, never a parallel store.  A
# miss is terminal history: a later fresh candidate at the same
# level is a NEW attempt, not a resurrection of the missed one,
# so misses are never voided — they are resolved (counterfactual
# computed) once enough bars have passed.
#
# The counterfactual is honest about what bars can say: a touch
# counts only when a bar's range actually reached the level, and
# when one bar's range covers BOTH the stop and the target the
# intra-bar order is unknown — the outcome is ``ambiguous``,
# never guessed.  The live runner resolves on its own M15 frame;
# the prove scripts resolve the seeded cases on M1 bars, which
# is strictly finer; the two must agree.

#: Median XAUUSDm spread, parent-verified 2026-12-11 against
#: the export itself (3-decimal quotes, tick ask-bid median
#: 0.20, M15 spread column median 240 points, point 0.001).
#: One spread is deducted per round trip in the counterfactual
#: R math, the same convention as the levels_qm replay.
SPREAD_COST_POINTS = 0.24

#: Counterfactual horizon, in bars of the resolution frame:
#: 16 M15 bars (4h) after the miss.  On M1 bars the caller
#: passes the equivalent count (240).  Past the horizon with
#: no event, the outcome is ``unresolved`` — not a win, not a
#: loss, just not yet judged.
MISS_HORIZON_BARS = 16

#: Avoidability verdicts.
MISS_AVOIDABLE = "avoidable"
MISS_UNAVOIDABLE = "unavoidable"
#: The refusal was RIGHT even though the trade would have
#: won — the geometry floor is a statistical gate, and one
#: winning instance never overturns it.  (Levels target-leg
#: calibration 2026-12-11 kept the floor at 1.00x ATR: the
#: 0.75–1.00x bucket has no edge, so a floor refusal there
#: is the gate doing its job.)
MISS_CORRECT_REFUSAL = "correct_refusal"
MISS_PENDING = "pending"

#: Counterfactual outcomes.
CF_TP1_HIT = "tp1_hit"
CF_TP2_HIT = "tp2_hit"
CF_STOP_HIT = "stop_hit"
CF_NO_ENTRY = "no_entry"
CF_AMBIGUOUS = "ambiguous"
CF_UNRESOLVED = "unresolved"


@dataclass
class Counterfactual:
    """What price actually did after a miss.

    Halves model (the owner's own journaling: TP1 partial +
    remainder): TP1 banks half at TP1's R; the remainder runs
    to TP2, the stop, or the horizon close (marked at the last
    close).  ``realized_r`` is NET of the spread.  ``outcome``
    is the FIRST event after the fill; ``tp2_hit`` /
    ``stop_hit`` / ``remainder_outcome`` say what happened to
    the remainder.  When no stop level exists (a reference
    claim with no GS candidate) ``realized_r`` is None — the
    touch facts are still recorded, the R is honestly absent.

    Remainder management (the owner's own rule, stated by the
    03:15 reference trade: "stop to BE, remainder BE"): once
    TP1 is banked the remainder's stop moves to the entry —
    breakeven.  The remainder can then only win (TP2) or
    close at breakeven (0R); it can never lose.  A bar that
    covers both the breakeven level and TP2 is ambiguous.
    """

    outcome: str
    tp1_hit: bool = False
    tp2_hit: bool = False
    stop_hit: bool = False
    entry_filled: bool = False
    realized_r: float | None = None
    realized_r_gross: float | None = None
    mae_r: float | None = None
    mfe_r: float | None = None
    bars_to_outcome: int | None = None
    entry_bar_ts: str | None = None
    exit_bar_ts: str | None = None
    remainder_outcome: str = ""
    note: str = ""

    def to_dict(self) -> dict:
        return {
            "outcome": self.outcome,
            "tp1_hit": self.tp1_hit, "tp2_hit": self.tp2_hit,
            "stop_hit": self.stop_hit,
            "entry_filled": self.entry_filled,
            "realized_r": self.realized_r,
            "realized_r_gross": self.realized_r_gross,
            "mae_r": self.mae_r, "mfe_r": self.mfe_r,
            "bars_to_outcome": self.bars_to_outcome,
            "entry_bar_ts": self.entry_bar_ts,
            "exit_bar_ts": self.exit_bar_ts,
            "remainder_outcome": self.remainder_outcome,
            "note": self.note,
        }


def _bar_ts(bar: dict) -> datetime | None:
    raw = dict.get(bar, "time")
    if isinstance(raw, bool) or not isinstance(
            raw, (str, datetime)):
        return None
    if isinstance(raw, str) and len(raw) > 128:
        return None
    if raw is None:
        return None
    try:
        import pandas as pd

        ts = pd.Timestamp(raw).to_pydatetime()
    except Exception:  # noqa: BLE001 — an unparseable bar time
        # is skipped by the caller, never guessed
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts


def evaluate_counterfactual(*, direction: int, entry: float,
                            stop: float | None,
                            targets: list | None,
                            bars: list[dict],
                            missed_at: datetime | None = None,
                            horizon_bars: int = MISS_HORIZON_BARS,
                            spread_points: float = SPREAD_COST_POINTS
                            ) -> Counterfactual:
    """Walk bars after a miss and say what the trade would
    have done.  Pure: no state, no I/O.

    ``bars`` are chronological {time, high, low, close} dicts
    (M1 preferred — finer touch timing; M15 is the fallback).
    A touch counts only when a bar's range actually reached
    the level.  The entry is a limit: it fills on the first
    bar whose range includes it.  After the fill, the first
    event wins; when one bar's range covers BOTH the stop and
    the first target the intra-bar order is unknown and the
    outcome is ``ambiguous``.  ``stop=None`` means no stop
    level exists (a reference claim): touches are recorded
    but R is None, never invented.
    """
    # Exec5: direction=0 read long, wrong-side target banked
    # negative-R "win", NaN bars / negative spread fabricated
    # net>gross, non-dict bars raised.  Junk = unresolved.
    if type(direction) is not int or direction not in (1, -1):
        return Counterfactual(outcome=CF_UNRESOLVED,
                              note="direction is not +1/-1")
    d = direction
    entry_f = _price(entry)
    stop_f = _price(stop) if stop is not None else None
    if entry_f is None or (stop is not None and stop_f is None):
        return Counterfactual(outcome=CF_UNRESOLVED,
                              note="entry/stop not a price")
    if stop_f is not None and (entry_f - stop_f) * d \
            <= entry_f * 1e-5:
        # Epsilon stop minted billion-R wins (judge7c:
        # risk 1e-9, TP1 read +1.76e9R).
        return Counterfactual(
            outcome=CF_UNRESOLVED,
            note="stop wrong side of / epsilon-close to entry")
    tgts = []
    _stored_tgts = _stored_seq(targets, 65) \
        if targets is not None else []
    if _stored_tgts is None:
        return Counterfactual(outcome=CF_UNRESOLVED,
                              note="targets not a list")
    if len(_stored_tgts) > 64:
        return Counterfactual(outcome=CF_UNRESOLVED,
                              note="targets oversized")
    for t in _stored_tgts:
        tf = _price(t)
        if tf is None or (tf - entry_f) * d <= entry_f * 1e-5:
            return Counterfactual(
                outcome=CF_UNRESOLVED,
                note="target wrong side / not a price")
        tgts.append(tf)
    # Nearest-first ladder, deduped: [103, 102] made TP1 the
    # far rung and TP2 the near one (judge6c).
    tgts = sorted(set(tgts), key=lambda x: (x - entry_f) * d)
    # Epsilon-apart rungs are one rung: [102, 102+1e-9] made
    # the remainder chase an epsilon TP2 into ambiguity
    # instead of closing at the single TP1 (judge8c).
    _ladder: list[float] = []
    for _tgt in tgts:
        if _ladder and abs(_tgt - _ladder[-1]) \
                <= entry_f * 1e-5:
            continue
        _ladder.append(_tgt)
    tgts = _ladder
    _spread = _finite(spread_points)
    if _spread is None or not 0 <= _spread <= 1000.0 \
            or _spread > entry_f * 0.01:
        return Counterfactual(outcome=CF_UNRESOLVED,
                              note="spread not measurable")
    spread_points = _spread
    tp1 = tgts[0] if tgts else None
    tp2 = tgts[1] if len(tgts) > 1 else None
    risk = abs(entry_f - stop_f) if stop_f is not None else None
    if risk is not None and tgts and max(
            abs((t - entry_f) / risk) for t in tgts) > 1000.0:
        # Foreign-scale geometry minted a 9e6R win (judge9c).
        return Counterfactual(
            outcome=CF_UNRESOLVED,
            note="target R is foreign-scale, not measurable")

    def _r(price: float) -> float | None:
        if risk is None or risk <= 0:
            return None
        return d * (float(price) - entry_f) / risk

    if missed_at is not None:
        if not isinstance(missed_at, datetime):
            return Counterfactual(
                outcome=CF_UNRESOLVED,
                note="missed_at is not a datetime")
        if missed_at.tzinfo is None:
            missed_at = missed_at.replace(tzinfo=timezone.utc)
    _stored_bars = _stored_seq(bars, 100001)
    if _stored_bars is None or len(_stored_bars) > 100000:
        return Counterfactual(outcome=CF_UNRESOLVED,
                              note="bars not a bounded list")
    usable = []
    _symbols = set()
    for bar in _stored_bars:
        if not isinstance(bar, dict):
            continue
        ts = _bar_ts(bar)
        if ts is None:
            continue
        # Bars are keyed by their OPEN: the bar opening exactly
        # at the miss is future price action (the evaluation
        # happens as it opens), so only bars that opened BEFORE
        # the miss are skipped.
        if missed_at is not None and ts < missed_at:
            continue
        _h = _price(dict.get(bar, "high"))
        _l = _price(dict.get(bar, "low"))
        _c = _price(dict.get(bar, "close"))
        if _h is None or _l is None or _c is None or _h < _l \
                or not _l <= _c <= _h:
            # Close outside its own range is a corrupt bar:
            # it marked the remainder at a price the bar
            # never traded (judge6c).
            continue
        for _sym_key in ("symbol", "instrument", "ticker"):
            _sym = dict.get(bar, _sym_key)
            if type(_sym) is str and _sym.strip():
                _symbols.add(_sym.strip().upper())
        usable.append({"ts": ts, "high": _h, "low": _l,
                       "close": _c})
    if len(_symbols) > 1:
        # Bars from two instruments walked as one market
        # (judge9c foreign-symbol input).
        return Counterfactual(
            outcome=CF_UNRESOLVED,
            note="bars carry conflicting symbols")
    # Chronological, one bar per instant (first wins): an
    # out-of-order / duplicate-instant list walked future
    # bars before past ones and let a respelled duplicate
    # rewrite the fill bar.
    usable.sort(key=lambda b: b["ts"])
    # Conflicting bars at one instant are dissent, never
    # first-wins (judge10c: a narrow first bar hid a
    # same-instant bar covering stop and target).
    deduped, by_ts = [], {}
    for bar in usable:
        prior = by_ts.get(bar["ts"])
        if prior is None:
            by_ts[bar["ts"]] = bar
            deduped.append(bar)
        elif (prior["high"], prior["low"], prior["close"]) \
                != (bar["high"], bar["low"], bar["close"]):
            # First bar wins for a respelled duplicate
            # (judge6c pin) — unless the duplicate covers
            # BOTH stop and TP1, where first-wins would
            # bank a win the same instant contradicts
            # (judge10c dissent).
            def _covers(b):
                hit_stop = stop_f is not None and (
                    b["low"] <= stop_f if d > 0
                    else b["high"] >= stop_f)
                hit_tp = tp1 is not None and (
                    b["high"] >= tp1 if d > 0
                    else b["low"] <= tp1)
                return hit_stop and hit_tp
            if _covers(bar) and not _covers(prior):
                prior["conflict"] = True
    usable = deduped
    if type(horizon_bars) is not int \
            or not 0 < horizon_bars <= 100000:
        # Junk horizon silently defaulted to 16 and judged
        # on a window nobody declared (judge7c).
        return Counterfactual(outcome=CF_UNRESOLVED,
                              note="horizon is not a bar count")
    _hor = horizon_bars
    usable = usable[:_hor]
    if any(bar.get("conflict") for bar in usable):
        return Counterfactual(
            outcome=CF_AMBIGUOUS,
            note=("conflicting bars at one instant — "
                  "intra-bar order unknown"))
    if any(bar["high"] - bar["low"] > entry_f
           or not 0.1 <= bar["high"] / entry_f <= 10.0
           or not 0.1 <= bar["low"] / entry_f <= 10.0
           for bar in usable):
        # A foreign-scale bar minted a 99800R excursion
        # (judge10c).
        return Counterfactual(
            outcome=CF_UNRESOLVED,
            note="a bar is foreign-scale against the entry")
    if not usable:
        return Counterfactual(
            outcome=CF_UNRESOLVED,
            note="no bars after the miss inside the horizon")

    filled_idx = None
    for i, bar in enumerate(usable):
        if d > 0 and bar["low"] <= entry_f:
            filled_idx = i
            break
        if d < 0 and bar["high"] >= entry_f:
            filled_idx = i
            break
    if filled_idx is None:
        return Counterfactual(
            outcome=CF_NO_ENTRY,
            note=(f"price never reached the entry "
                  f"{entry_f:.2f} in {len(usable)} bars"))

    entry_ts = usable[filled_idx]["ts"].isoformat()
    # MAE/MFE are measured ONLY while the trade is live — bars
    # after the exit belong to a trade that is already over.
    # The walk below tracks them as running values and snapshots
    # them at each return.
    mae = 0.0
    mfe = 0.0

    def _extend_excursion(bar: dict) -> None:
        nonlocal mae, mfe
        adverse = _r(bar["low"]) if d > 0 else _r(bar["high"])
        favour = _r(bar["high"]) if d > 0 else _r(bar["low"])
        if adverse is not None:
            mae = min(mae, adverse)
        if favour is not None:
            mfe = max(mfe, favour)

    def _hit_stop(bar: dict) -> bool:
        if stop_f is None:
            return False
        return bar["low"] <= stop_f if d > 0 else bar["high"] >= stop_f

    def _hit(price: float | None, bar: dict) -> bool:
        if price is None:
            return False
        return bar["high"] >= price if d > 0 else bar["low"] <= price

    spread_r = (float(spread_points) / risk
                if risk is not None and risk > 0 else 0.0)

    # The fill bar itself: the limit fills on the way to the
    # stop only when the price path crosses the entry first —
    # for a limit that is the approach from the entry side, so
    # a fill bar that also reaches the stop is a stop-out, not
    # an ambiguity.  The genuine ambiguity is stop AND target
    # in one bar after the fill: either could have come first.
    for j in range(filled_idx, len(usable)):
        bar = usable[j]
        _extend_excursion(bar)
        hit_s = _hit_stop(bar)
        hit_t1 = _hit(tp1, bar)
        _crossed = bar["low"] < entry_f if d > 0 \
            else bar["high"] > entry_f
        if j == filled_idx and hit_t1 and not hit_s \
                and _crossed:
            # Fill-bar TP with a strict cross through the
            # entry (judge9c): TP may have printed before
            # price ever reached the limit — intra-bar
            # order unknown, never a banked win.  An exact
            # touch at the entry extreme keeps the
            # established convention (judge8c fixture), and
            # fill-bar STOP crosses the entry first.
            return Counterfactual(
                outcome=CF_AMBIGUOUS, entry_filled=True,
                mae_r=mae, mfe_r=mfe,
                bars_to_outcome=0,
                entry_bar_ts=entry_ts,
                exit_bar_ts=bar["ts"].isoformat(),
                note=("fill bar also covered TP1 — TP may "
                      "precede the fill, intra-bar order "
                      "unknown"))
        if hit_s and hit_t1:
            return Counterfactual(
                outcome=CF_AMBIGUOUS, entry_filled=True,
                mae_r=mae, mfe_r=mfe,
                bars_to_outcome=j - filled_idx,
                entry_bar_ts=entry_ts,
                exit_bar_ts=bar["ts"].isoformat(),
                note=("one bar's range covered both the stop "
                      "and TP1 — intra-bar order unknown"))
        if hit_s:
            gross = -1.0
            return Counterfactual(
                outcome=CF_STOP_HIT, stop_hit=True,
                entry_filled=True, realized_r_gross=gross,
                realized_r=gross - spread_r,
                mae_r=mae, mfe_r=mfe,
                bars_to_outcome=j - filled_idx,
                entry_bar_ts=entry_ts,
                exit_bar_ts=bar["ts"].isoformat(),
                remainder_outcome="stop before TP1: full loss")
        if hit_t1:
            r_tp1 = _r(tp1)
            if r_tp1 is None:
                return Counterfactual(
                    outcome=CF_TP1_HIT, tp1_hit=True,
                    entry_filled=True, mae_r=mae, mfe_r=mfe,
                    bars_to_outcome=j - filled_idx,
                    entry_bar_ts=entry_ts,
                    exit_bar_ts=bar["ts"].isoformat(),
                    remainder_outcome="no stop level: R unmeasurable",
                    note=("TP1 reached; no stop level exists so "
                          "no R is computed"))
            # Single target: the whole position closes at TP1.
            # There is no remainder to run — running half to
            # the horizon close would invent a position the
            # plan never held.
            if tp2 is None:
                return Counterfactual(
                    outcome=CF_TP1_HIT, tp1_hit=True,
                    entry_filled=True,
                    realized_r_gross=r_tp1,
                    realized_r=r_tp1 - spread_r,
                    mae_r=mae, mfe_r=mfe,
                    bars_to_outcome=j - filled_idx,
                    entry_bar_ts=entry_ts,
                    exit_bar_ts=bar["ts"].isoformat(),
                    remainder_outcome=("single target: whole "
                                       "position closed at TP1"))
            # Remainder runs to TP2, breakeven, or the horizon.
            # The stop moved to the entry once TP1 banked, so
            # the remainder can only win or close at breakeven.
            half_banked = 0.5 * r_tp1
            for k in range(j, len(usable)):
                bar2 = usable[k]
                _extend_excursion(bar2)
                hit_t2 = _hit(tp2, bar2)
                hit_be = (bar2["low"] <= entry_f if d > 0
                          else bar2["high"] >= entry_f)
                if hit_be and hit_t2:
                    return Counterfactual(
                        outcome=CF_AMBIGUOUS, tp1_hit=True,
                        entry_filled=True, mae_r=mae, mfe_r=mfe,
                        bars_to_outcome=k - filled_idx,
                        entry_bar_ts=entry_ts,
                        exit_bar_ts=bar2["ts"].isoformat(),
                        note=("remainder bar covered both the "
                              "breakeven level and TP2 — intra-bar "
                              "order unknown"))
                if hit_t2:
                    r_tp2 = _r(tp2)
                    gross = half_banked + 0.5 * r_tp2
                    return Counterfactual(
                        outcome=CF_TP2_HIT, tp1_hit=True,
                        tp2_hit=True, entry_filled=True,
                        realized_r_gross=gross,
                        realized_r=gross - spread_r,
                        mae_r=mae, mfe_r=mfe,
                        bars_to_outcome=k - filled_idx,
                        entry_bar_ts=entry_ts,
                        exit_bar_ts=bar2["ts"].isoformat(),
                        remainder_outcome="TP2 hit")
                if hit_be and k == j:
                    # TP1 and breakeven in the SAME bar: the
                    # dip may precede TP1 (stop not yet moved,
                    # trade lives) or follow it (remainder
                    # closes at BE) — intra-bar order unknown,
                    # never guessed as a breakeven close.
                    return Counterfactual(
                        outcome=CF_AMBIGUOUS, tp1_hit=True,
                        entry_filled=True, mae_r=mae, mfe_r=mfe,
                        bars_to_outcome=k - filled_idx,
                        entry_bar_ts=entry_ts,
                        exit_bar_ts=bar2["ts"].isoformat(),
                        note=("TP1 bar also covered the "
                              "breakeven level — intra-bar "
                              "order unknown"))
                if hit_be:
                    gross = half_banked
                    return Counterfactual(
                        outcome=CF_TP1_HIT, tp1_hit=True,
                        entry_filled=True,
                        realized_r_gross=gross,
                        realized_r=gross - spread_r,
                        mae_r=mae, mfe_r=mfe,
                        bars_to_outcome=k - filled_idx,
                        entry_bar_ts=entry_ts,
                        exit_bar_ts=bar2["ts"].isoformat(),
                        remainder_outcome="stop moved to breakeven "
                                          "after TP1; remainder "
                                          "closed at breakeven")
            last_close_r = _r(usable[-1]["close"])
            gross = (half_banked + 0.5 * last_close_r
                     if last_close_r is not None else None)
            return Counterfactual(
                outcome=CF_TP1_HIT, tp1_hit=True,
                entry_filled=True,
                realized_r_gross=gross,
                realized_r=(gross - spread_r
                            if gross is not None else None),
                mae_r=mae, mfe_r=mfe,
                bars_to_outcome=j - filled_idx,
                entry_bar_ts=entry_ts,
                exit_bar_ts=usable[-1]["ts"].isoformat(),
                remainder_outcome="horizon end: remainder still "
                                  "open above breakeven, marked "
                                  "at the last close",
                note=(f"TP1 hit; remainder unresolved after "
                      f"{len(usable) - filled_idx} bars"))
    return Counterfactual(
        outcome=CF_UNRESOLVED, entry_filled=True,
        mae_r=mae, mfe_r=mfe,
        entry_bar_ts=entry_ts,
        note=(f"filled but neither stop nor TP1 reached in "
              f"{len(usable) - filled_idx} bars"))


def classify_avoidability(*, reason_code: str,
                          counterfactual: Counterfactual | None,
                          inv_x: float | None = None,
                          tgt_x: float | None = None
                          ) -> tuple[str, str]:
    """Was this miss avoidable?  Pure: the rules live here, in
    code — never decided case by case.

    - Unresolved / ambiguous counterfactual: pending — there is
      nothing to judge yet, or the bars cannot say.
    - Stop hit first / price never came back: unavoidable —
      the refusal saved a loss, or there was nothing to take.
    - Market closed: unavoidable — the trade could not have
      been placed at all.
    - Geometry floor + won: CORRECT REFUSAL, not avoidable —
      the floor is a statistical gate, calibrated on real
      setups (inversion 2,670; levels target-leg calibration
      2026-12-11 kept it at 1.00x ATR — the 0.75–1.00x bucket
      has no edge), and one winning instance never overturns
      it.  The single exception is a floor refusal whose
      recorded legs actually PASS the floor (a measurement
      bug): that refusal was wrong, and it is avoidable.
    - Desk / wrong-sided / stale-read / no-signal / friction
      + won: avoidable — a judgment, a recovery path, a read
      or a definition failed on an instance that then won.
    """
    outcome = getattr(counterfactual, "outcome", None)
    if counterfactual is None or type(outcome) is not str \
            or outcome not in (
            CF_TP1_HIT, CF_TP2_HIT, CF_STOP_HIT, CF_NO_ENTRY,
            CF_AMBIGUOUS, CF_UNRESOLVED):
        # A forged outcome ("win_minted") fell through to
        # the won branch and read avoidable (judge6c).
        return (MISS_PENDING,
                ("counterfactual outcome unreadable — "
                 "nothing to judge yet"))
    _cf_r = _finite(getattr(counterfactual, "realized_r", None))
    _cf_gross = _finite(
        getattr(counterfactual, "realized_r_gross", None))
    _mae = _finite(getattr(counterfactual, "mae_r", None))
    _mfe = _finite(getattr(counterfactual, "mfe_r", None))
    _bars_n = getattr(counterfactual, "bars_to_outcome", None)
    if (outcome in (CF_TP1_HIT, CF_TP2_HIT) and (
            getattr(counterfactual, "tp1_hit", None) is not True
            or getattr(counterfactual, "entry_filled", None)
            is not True
            or getattr(counterfactual, "stop_hit", None)
            is True
            or (outcome == CF_TP2_HIT and getattr(
                counterfactual, "tp2_hit", None) is not True)
            # A "win" at negative / foreign-scale R, or with
            # excursion fields denying it, is contradictory
            # (judge9c).
            or (getattr(counterfactual, "realized_r", None)
                is not None
                and (_cf_r is None or not 0.0 < _cf_r <= 1000.0))
            or (getattr(
                counterfactual, "realized_r_gross", None)
                is not None
                and (_cf_gross is None
                     or not 0.0 < _cf_gross <= 1000.0)))) \
            or (outcome == CF_STOP_HIT and (
                getattr(counterfactual, "tp1_hit", None)
                is True
                or getattr(counterfactual, "tp2_hit", None)
                is True
                or getattr(counterfactual, "stop_hit", None)
                is not True
                or getattr(counterfactual, "entry_filled", None)
                is not True
                or (getattr(counterfactual, "realized_r", None)
                    is not None
                    and (_cf_r is None
                         or not -1000.0 <= _cf_r < 0.0)))) \
            or (outcome == CF_NO_ENTRY and (
                getattr(counterfactual, "entry_filled", None)
                is True
                or getattr(counterfactual, "tp1_hit", None)
                is True
                or getattr(counterfactual, "stop_hit", None)
                is True
                or getattr(counterfactual, "realized_r", None)
                is not None)) \
            or (_mae is not None and not -1000.0 <= _mae <= 0.0) \
            or (_mfe is not None and not 0.0 <= _mfe <= 1000.0) \
            or (_bars_n is not None
                and (type(_bars_n) is not int
                     or not 0 <= _bars_n <= 100000)):
        # Outcome claims a result its own fields deny
        # (judge7c forged CF read avoidable at -5R; judge8c:
        # tp2 without tp2_hit, a win with stop_hit, a stop
        # that also banked TP1, a no-entry that filled).
        return (MISS_PENDING,
                ("counterfactual fields contradict its "
                 "outcome — nothing to judge yet"))
    if outcome in (CF_UNRESOLVED, CF_AMBIGUOUS):
        return (MISS_PENDING,
                ("not enough bars — or bars that cannot say — "
                "to judge the miss yet"))
    if outcome == CF_NO_ENTRY:
        return (MISS_UNAVOIDABLE,
                ("price never came back to the entry inside the "
                "window — nothing to take"))
    if outcome == CF_STOP_HIT:
        return (MISS_UNAVOIDABLE,
                ("the stop would have been hit first — the "
                "refusal saved a loss"))
    # The trade would have won (TP1 or TP2 hit).
    # Respelled known codes evaded their verdict
    # ("market-closed", "path.market_closed", zero-width,
    # "risk_geometry" — judge7c, beyond judge6c's trailing
    # space): one canonical identity per code.  Legs are
    # converted once (a lying __float__ was read 3x and
    # the original object retained).
    if isinstance(reason_code, str) \
            and len(reason_code) <= 128:
        import unicodedata
        _canon = unicodedata.normalize(
            "NFKC", str.__str__(reason_code)).strip().lower()
        _canon = "".join(
            c for c in _canon
            if unicodedata.category(c) not in ("Cf", "Mn"))
        _canon = "_".join(
            _canon.replace("-", " ").replace(".", " ")
            .replace("/", " ").split())
        _known = {
            "market_closed": "market_closed",
            "path_market_closed": "market_closed",
            "risk_geometry": "risk.geometry",
            "order_wrong_sided_price":
                "order.wrong_sided_price",
            "route_no_signal": "route.no_signal",
            "risk_friction": "risk_friction",
            "cost_gate": "cost_gate",
        }
        # Prefix / compact / leet dressings of a known code
        # are that code (judge10c: "path.risk.geometry",
        # "riskgeometry", "m4rket_closed" evaded their
        # verdict into avoidable).
        _compact = _canon.replace("_", "").translate(
            str.maketrans({"0": "o", "1": "i", "3": "e",
                           "4": "a", "5": "s", "7": "t"}))
        _compact_known = {
            "marketclosed": "market_closed",
            "pathmarketclosed": "market_closed",
            "riskgeometry": "risk.geometry",
            "orderwrongsidedprice":
                "order.wrong_sided_price",
            "routenoSignal".lower(): "route.no_signal",
            "riskfriction": "risk_friction",
            "costgate": "cost_gate",
        }
        if _canon in _known:
            reason_code = _known[_canon]
        elif _compact in _compact_known:
            reason_code = _compact_known[_compact]
        elif any(_canon == known or _canon.endswith(
                "_" + known) or _canon.startswith(known + "_")
                for known in _known):
            reason_code = _known[next(
                known for known in _known
                if _canon == known
                or _canon.endswith("_" + known)
                or _canon.startswith(known + "_"))]
        elif _canon.startswith("desk_") or _canon == "desk":
            reason_code = "desk." + _canon[5:]
        elif _canon.startswith("feed_") or _canon == "feed":
            reason_code = "feed:" + _canon[5:]
        else:
            reason_code = _canon
    else:
        reason_code = ""
    _inv = _finite(inv_x)
    inv_x = _inv if _inv is not None \
        and 0.0 <= _inv <= 100.0 else None
    _tgt = _finite(tgt_x)
    tgt_x = _tgt if _tgt is not None \
        and 0.0 <= _tgt <= 100.0 else None
    if reason_code == "market_closed":
        return (MISS_UNAVOIDABLE,
                ("the market was closed — the trade could not "
                "have been placed even though it would have won"))
    if reason_code == "risk.geometry":
        if (inv_x is not None and tgt_x is not None
                and inv_x >= 0.50 and tgt_x >= 1.00):
            return (MISS_AVOIDABLE,
                    ("the recorded legs pass the floor "
                    f"(invalidation {inv_x:.2f}x, target "
                    f"{tgt_x:.2f}x ATR) — the refusal itself "
                    "was wrong"))
        leg = ""
        if inv_x is not None and tgt_x is not None:
            # Boundary dressing (judge9c): 0.4999x rendered
            # "0.50x" beside the floor it failed.
            leg = (f" (invalidation {inv_x:.6g}x, target "
                   f"{tgt_x:.6g}x ATR)")
        return (MISS_CORRECT_REFUSAL,
                "the geometry floor refused a noise-sized "
                "setup and the gate did its job — one winning "
                "instance does not overturn a calibrated floor "
                "(levels target-leg calibration 2026-12-11: "
                "floor stays 1.00x ATR)" + leg)
    if str(reason_code).startswith("desk."):
        return (MISS_AVOIDABLE,
                ("the desk refused a setup that then won — the "
                "desk's judgment was wrong on this instance"))
    if reason_code == "order.wrong_sided_price":
        return (MISS_AVOIDABLE,
                ("the entry was crossed and the trade won — the "
                "recovery path did not place a valid trade"))
    if reason_code == "route.no_signal":
        return (MISS_AVOIDABLE,
                ("the route never fired on a setup that then "
                "won — definition gap"))
    if reason_code in ("risk_friction", "cost_gate"):
        return (MISS_AVOIDABLE,
                ("the cost gate blocked a trade that won net of "
                "spread"))
    if str(reason_code).startswith("feed:"):
        return (MISS_AVOIDABLE,
                ("refused on a stale or degraded read; the "
                "setup was valid and won"))
    return (MISS_AVOIDABLE,
            ("refused under an unclassified reason code and "
             "the trade won"))


@dataclass
class MissedOpportunity:
    """One non-taken opportunity and what happened next."""

    key: str
    playbook: str
    direction: int
    entry_ref: float
    invalidation: float | None
    targets: list
    atr: float
    trigger_tf: str | None
    score: float | None
    desk_decision: str | None
    desk_risk_class: str | None
    reason_code: str
    reason_detail: str
    missed_at: datetime | None
    inv_x: float | None = None
    tgt_x: float | None = None
    levels_source: str = "gs"
    state: str = "open"
    counterfactual: Counterfactual | None = None
    avoidability: str = MISS_PENDING
    avoidability_reason: str = "not yet resolved"
    history: list = field(default_factory=list)

    def to_dict(self) -> dict:
        def _num(value, cap=1e7):
            v = _finite(value)
            return v if v is not None and abs(v) <= cap else None

        targets = _stored_seq(self.targets, 64) or []
        return {
            "key": _redact(self.key, 512),
            "playbook": _redact(self.playbook, 512),
            "direction": self.direction
            if type(self.direction) is int
            and self.direction in (1, -1, 0) else 0,
            "entry": _num(self.entry_ref),
            "invalidation": _num(self.invalidation),
            "targets": [t for t in (_num(x) for x in targets)
                        if t is not None],
            "atr": _num(self.atr),
            "trigger_tf": self.trigger_tf
            if type(self.trigger_tf) is str
            and self.trigger_tf in (
                "M1", "M3", "M5", "M15", "M30", "H1", "H2",
                "H4", "D1", "W1", "MN1") else None,
            "score": _num(self.score, 1000.0),
            "desk_decision": _redact(self.desk_decision)
            if type(self.desk_decision) is str else None,
            "desk_risk_class": _redact(self.desk_risk_class)
            if type(self.desk_risk_class) is str else None,
            "reason_code": _redact(self.reason_code, 512),
            "reason_detail": _redact(self.reason_detail),
            "missed_at": (datetime.isoformat(self.missed_at)
                          if isinstance(self.missed_at, datetime)
                          else None),
            "inv_x": _num(self.inv_x, 100.0),
            "tgt_x": _num(self.tgt_x, 100.0),
            "levels_source": _redact(self.levels_source, 128),
            "state": self.state if type(self.state) is str
            and self.state in ("open", "resolved") else "resolved",
            "counterfactual": (
                self.counterfactual.to_dict()
                if isinstance(self.counterfactual,
                              Counterfactual) else None),
            "avoidability": self.avoidability
            if type(self.avoidability) is str
            and self.avoidability in (
                MISS_AVOIDABLE, MISS_UNAVOIDABLE,
                MISS_CORRECT_REFUSAL, MISS_PENDING)
            else MISS_PENDING,
            "avoidability_reason": _redact(
                self.avoidability_reason),
        }


class MissedTracker:
    """Every non-taken opportunity, with its counterfactual.

    Recorded at the refusal point (floor, desk, market-closed)
    or at expiry (a wrong-sided opportunity that lapsed
    without placement).  A miss is terminal history — a later
    fresh candidate at the same level is a new attempt, never
    a resurrection — so misses are resolved, never voided.
    Resolution is explicit (``resolve`` takes the bars), so
    the live runner feeds its own frames and the prove scripts
    feed export bars through the same function.
    """

    def __init__(self) -> None:
        self._missed: dict[str, MissedOpportunity] = {}

    def get(self, key: str) -> MissedOpportunity | None:
        k = _key(key)
        return self._missed.get(k) if k is not None else None

    def all(self) -> list[MissedOpportunity]:
        return list(self._missed.values())

    def open(self) -> list[MissedOpportunity]:
        return [m for m in self._missed.values()
                if type(m.state) is str and m.state == "open"]

    def resolved(self) -> list[MissedOpportunity]:
        return [m for m in self._missed.values()
                if type(m.state) is str
                and m.state == "resolved"]

    def record_miss(self, *, key: str, playbook: str,
                    direction: int, entry_ref: float,
                    invalidation: float | None,
                    targets: list, atr: float,
                    trigger_tf: str | None,
                    score: float | None = None,
                    desk_decision: str | None = None,
                    desk_risk_class: str | None = None,
                    reason_code: str, reason_detail: str = "",
                    missed_at: datetime | None = None,
                    inv_x: float | None = None,
                    tgt_x: float | None = None,
                    levels_source: str = "gs"
                    ) -> MissedOpportunity:
        """Record one non-taken opportunity.  Idempotent per
        key: a re-record of an open miss returns it unchanged
        (the first refusal is the fact); a resolved miss is
        never overwritten."""
        k = _key(key)
        if k is not None and _redact(k, 512) != k:
            k = None
        existing = self._missed.get(k) if k is not None else None
        if existing is not None and (
                existing.playbook != _redact(
                    _name(playbook) or "", 512)
                or existing.direction != direction
                or _price(entry_ref) is None
                or abs(existing.entry_ref - _price(entry_ref))
                > max(1e-9, _price(entry_ref) * 1e-9)):
            # Same key, different trade: not the first fact
            # re-recorded (judge10c, mirroring record_refusal).
            detached = MissedOpportunity(
                key=k, playbook=_redact(
                    _name(playbook) or "invalid", 512),
                direction=direction if isinstance(
                    direction, int) and not isinstance(
                    direction, bool)
                and direction in (1, -1) else 0,
                entry_ref=_price(entry_ref) or 0.0,
                invalidation=None, targets=[], atr=0.0,
                trigger_tf=None, score=None,
                desk_decision=None, desk_risk_class=None,
                reason_code="invalid", reason_detail="",
                missed_at=None, state="resolved",
                avoidability=MISS_UNAVOIDABLE,
                avoidability_reason=(
                    "geometry does not match the miss "
                    "under this key — not stored"))
            return detached
        if existing is not None:
            return existing
        # Junk never raises / never stores (order4a): an
        # unreadable miss is a detached resolved record.
        d = direction if isinstance(direction, int) \
            and not isinstance(direction, bool) \
            and direction in (1, -1) else 0
        entry_f = _price(entry_ref)
        inv_f = _price(invalidation) \
            if invalidation is not None else None
        atr_f = _finite(atr)
        targets_f = []
        _stored_targets = _stored_seq(targets, 65)
        targets_ok = _stored_targets is not None \
            and len(_stored_targets) <= 64
        if targets_ok:
            for t in _stored_targets:
                tf = _price(t)
                if tf is None:
                    targets_ok = False
                    break
                targets_f.append(tf)
        # A fake trigger clock ("X9") stored an open miss
        # awaiting resolution on a timeframe nothing
        # dispatches on — record_refusal already refused it
        # (judge8c).
        _trigger_ok = trigger_tf is None or (
            _name(trigger_tf) is not None
            and trigger_tf in (
                "M1", "M3", "M5", "M15", "M30", "H1", "H2",
                "H4", "D1", "W1", "MN1"))
        valid = k is not None and _name(playbook) is not None \
            and _trigger_ok \
            and d != 0 and entry_f is not None \
            and (invalidation is None or inv_f is not None) \
            and atr_f is not None and 0.0 <= atr_f <= 1e7 \
            and targets_ok and _name(reason_code) is not None \
            and not _foreign_geometry(
                entry_f, inv_f, targets_f, d) \
            and (missed_at is None
                 or (isinstance(missed_at, datetime)
                     and 2000 <= missed_at.year <= 2100))
        # Exec5: wrong-side invalidation/targets stored open
        # (record_refusal already refused these shapes).
        # A single wrong-side leg is the recorded fact of a
        # wrong-sided expiry; both legs wrong is incoherent.
        if valid and inv_f is not None \
                and (entry_f - inv_f) * d <= 0 \
                and targets_f and all(
                    (t - entry_f) * d <= 0 for t in targets_f):
            valid = False
        # Epsilon legs (judge9c): a miss whose stop/target
        # sits inside quote noise can never resolve — it
        # stayed open forever as pending evidence.
        if valid and entry_f is not None and (
                (inv_f is not None
                 and abs(entry_f - inv_f) <= entry_f * 1e-5)
                or any(abs(t - entry_f) <= entry_f * 1e-5
                       for t in targets_f)):
            valid = False
        # Single reads (judge9c triple-read TOCTOU).
        _score = _finite(score) if score is not None else None
        _inv_x = _finite(inv_x) if inv_x is not None else None
        _tgt_x = _finite(tgt_x) if tgt_x is not None else None
        miss = MissedOpportunity(
            key=k or "invalid",
            playbook=_redact(_name(playbook) or "invalid",
                             512), direction=d,
            entry_ref=entry_f or 0.0, invalidation=inv_f,
            targets=targets_f,
            atr=atr_f if atr_f is not None and atr_f >= 0 else 0.0,
            trigger_tf=_name(trigger_tf)
            if trigger_tf is not None else None,
            score=_score if _score is not None
            and abs(_score) <= 1000.0 else None,
            desk_decision=_redact(
                _name(desk_decision, allow_empty=True) or "")
            if desk_decision is not None else None,
            desk_risk_class=_redact(
                _name(desk_risk_class, allow_empty=True) or "")
            if desk_risk_class is not None else None,
            reason_code=_redact(
                _name(reason_code) or "invalid", 512),
            reason_detail=_redact(reason_detail),
            missed_at=missed_at
            if isinstance(missed_at, datetime) else None,
            inv_x=_inv_x if _inv_x is not None
            and 0.0 <= _inv_x <= 100.0 else None,
            tgt_x=_tgt_x if _tgt_x is not None
            and 0.0 <= _tgt_x <= 100.0 else None,
            levels_source=_redact(
                _name(levels_source, allow_empty=True) or "gs",
                128))
        if not valid:
            miss.state = "resolved"
            miss.avoidability = MISS_UNAVOIDABLE
            miss.avoidability_reason = \
                "unreadable miss record — not stored"
            return miss
        miss.history.append({
            "state": "open",
            "ts": (miss.missed_at.isoformat()
                   if miss.missed_at is not None else None),
            "detail": _redact(
                f"missed as {miss.reason_code}: "
                f"{miss.reason_detail}")})
        self._missed[k] = miss
        return miss

    def resolve(self, key: str, bars: list[dict], *,
                horizon_bars: int = MISS_HORIZON_BARS
                ) -> MissedOpportunity | None:
        """Compute the counterfactual for one open miss from
        the bars after it, and classify its avoidability.
        Returns the miss (or None when the key is unknown).
        A miss whose counterfactual is still pending stays
        open — resolution is re-attempted on later bars."""
        k = _key(key)
        miss = self._missed.get(k) if k is not None else None
        if miss is None:
            return None
        if type(miss.state) is str and miss.state == "resolved":
            return miss  # Exec5: resolved is terminal
        cf = evaluate_counterfactual(
            direction=miss.direction, entry=miss.entry_ref,
            stop=miss.invalidation, targets=miss.targets,
            bars=bars, missed_at=miss.missed_at,
            horizon_bars=horizon_bars)
        miss.counterfactual = cf
        verdict, reason = classify_avoidability(
            reason_code=miss.reason_code, counterfactual=cf,
            inv_x=miss.inv_x, tgt_x=miss.tgt_x)
        miss.avoidability = verdict
        miss.avoidability_reason = _redact(reason)
        if verdict != MISS_PENDING:
            miss.state = "resolved"
            miss.history.append({
                "state": "resolved",
                "ts": None,
                "detail": (f"counterfactual {cf.outcome}"
                           + (f" {cf.realized_r:+.6f}R net"
                              if cf.realized_r is not None
                              else "")
                           + f" — {verdict}: {reason}")})
        return miss

    def summary(self) -> dict:
        """The status-hub view: counts by verdict, what the
        avoidable misses cost (net R), and the recent misses
        newest first (8 max — the hub shows 5)."""
        def _sort_key(m):
            ts = m.missed_at
            if not isinstance(ts, datetime):
                return (False, datetime.min.replace(
                    tzinfo=timezone.utc))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            return (True, ts)

        items = sorted(self._missed.values(),
                       key=_sort_key, reverse=True)
        cost_r = 0.0
        for m in items:
            realized = _finite(getattr(
                m.counterfactual, "realized_r", None))
            if (type(m.avoidability) is str
                    and m.avoidability == MISS_AVOIDABLE
                    and realized is not None
                    and 0.0 < realized <= 1000.0
                    and getattr(m.counterfactual, "tp1_hit",
                                None) is True
                    and getattr(m.counterfactual,
                                "entry_filled", None) is True):
                # A forged 1e308 R minted the avoidable
                # cost; _finite was read 3x, so a lying
                # __float__ passed the bound then added
                # 1e308 (judge7c TOCTOU).
                cost_r += realized
        def _count(word):
            return sum(1 for m in items
                       if type(m.avoidability) is str
                       and m.avoidability == word)

        return {
            "total": len(items),
            "avoidable": _count(MISS_AVOIDABLE),
            "unavoidable": _count(MISS_UNAVOIDABLE),
            "correct_refusal": _count(MISS_CORRECT_REFUSAL),
            "pending": _count(MISS_PENDING),
            "avoidable_cost_r": round(cost_r, 4),
            "recent": [m.to_dict() for m in items[:8]],
        }
