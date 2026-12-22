"""Setup lifecycle (blueprint §6).

A setup moves through explicit, auditable states:

``observed → formed → refined → armed → triggered → candidate →
approved/rejected → order_pending → filled → managed →
closed/invalidated/expired``

Every transition records the state, the timestamp, and the reason.
The setup carries its own immutable timeframe-role map (see
``roles.TimeframeRoleMap``) through every stage.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from itertools import pairwise

import pandas as pd

from ..charts.safe_json import redact_secret_text
from .data import (
    MAX_PRICE,
    MIN_PRICE,
    clean_text,
    exact_int,
    finite_number,
    plain_dict,
    plain_list,
    plain_str,
    redact_secrets,
    safe_text,
    to_utc,
)
from .roles import TimeframeRoleMap


def _redact_text(v):
    # Both redactors: the chart one and data's synonym/
    # plain-English one (reader12c seed/pin/recovery dress
    # rode setup identity/history reasons verbatim).
    return redact_secret_text(redact_secrets(v))

LIFECYCLE = (
    "observed", "formed", "refined", "armed", "triggered", "candidate",
    "approved", "rejected", "order_pending", "filled", "managed",
    "closed", "invalidated", "expired",
)

# Legal forward transitions (a rejection/invalidation/expiry may be
# recorded from any live state).
_AFTER = {
    "observed": ("formed", "rejected", "expired"),
    "formed": ("refined", "armed", "rejected", "invalidated", "expired"),
    "refined": ("armed", "rejected", "invalidated", "expired"),
    "armed": ("triggered", "rejected", "invalidated", "expired"),
    "triggered": ("candidate", "rejected", "invalidated", "expired"),
    "candidate": ("approved", "rejected", "invalidated", "expired"),
    "approved": ("order_pending", "rejected", "invalidated", "expired"),
    "order_pending": ("filled", "rejected", "invalidated", "expired"),
    "filled": ("managed", "closed", "invalidated", "expired"),
    "managed": ("closed", "invalidated", "expired"),
}


def _validate_geometry(direction, entry, stop, targets):
    """Exact setup geometry -> (direction, entry, stop, targets
    nearest-first).  Float/Decimal direction, huge ints, junk
    containers (None/generator/dict targets) are refused, never
    iterated into fabricated prices."""
    d = exact_int(direction, -1, 1)
    if d not in (1, -1):
        raise ValueError("setup direction must be exactly +1/-1")
    e, st = finite_number(entry), finite_number(stop)
    if e is None or not MIN_PRICE <= e <= MAX_PRICE:
        raise ValueError("setup entry must be finite positive, "
                         "within magnitude cap")
    if st is None or not MIN_PRICE <= st <= MAX_PRICE:
        raise ValueError("setup stop must be finite positive, "
                         "within magnitude cap")
    if (st - e) * d >= 0:
        raise ValueError("setup stop must sit on the loss side")
    risk = abs(e - st)
    # Relative geometry floors: a 1e-9 stop distance on a
    # 4000 entry (target 1e7) is fabricated R, not a setup;
    # a stop most of the price away is not risk either.
    if risk < e * 1e-6 or risk > e * 0.5:
        raise ValueError(
            "setup risk distance implausible vs entry")
    raw_targets = plain_list(targets)
    if raw_targets is None or len(raw_targets) > 64:
        raise ValueError("setup targets must be a bounded list")
    ts = []
    for t in raw_targets:
        ft = finite_number(t)
        if ft is None or not MIN_PRICE <= ft <= MAX_PRICE \
                or (ft - e) * d < e * 1e-6 \
                or abs(ft - e) > 200 * risk \
                or abs(ft - e) > 2 * e:
            raise ValueError(
                "setup targets must be finite, positive, ahead, "
                "within plausible R")
        ts.append(ft)
    if len(set(ts)) != len(ts):
        raise ValueError("setup targets must not repeat")
    ts.sort(reverse=d < 0)  # nearest first, either direction
    # Epsilon-spaced rungs are one rung stated twice (the
    # distance floor above is the risk floor, applied to
    # targets: a target nearer than it books an instant
    # fabricated hit, not a reward).
    if any(abs(b - a) < e * 1e-6
           for a, b in pairwise(ts)):
        raise ValueError("setup target rungs must not repeat "
                         "within epsilon")
    return d, e, st, ts


def validate_setup(setup) -> None:
    """Re-validate a Setup's fields (post-construction mutation is
    forgery, not a new setup).  Raises ValueError named."""
    if type(setup) is not Setup:
        # A subclass property can claim one entry while the
        # stored field holds another (stored-vs-claimed);
        # only the exact record validates.
        raise ValueError(f"not a Setup: {type(setup).__name__}")
    for name in ("setup_id", "playbook", "playbook_version"):
        v = clean_text(getattr(setup, name), 128)
        # Padded identity is a respelled identity (" qm_m5 "
        # is not qm_m5); a secret-shaped identity is forgery
        # past construction, which redacts at storage.
        if v is None or not v.strip() or v != v.strip() \
                or _redact_text(v) != v \
                or safe_text(v, 128) is None \
                or not v.isascii():
            # Homoglyph identity (Cyrillic м in qm_m5) renders
            # as the registered name and compares as another;
            # markdown identity is injection in every record
            # consumer.  Identity text is exact ASCII.
            raise ValueError(
                f"setup {name} must be bounded clean text")
    _validate_geometry(setup.direction, setup.entry, setup.stop,
                       setup.targets)
    if type(setup.role_map) is not TimeframeRoleMap:
        raise ValueError("setup role_map must be a TimeframeRoleMap")
    # Role map fields may have been forged past frozen=True.
    TimeframeRoleMap(**setup.role_map.as_dict())
    if not isinstance(setup.formed_ts, pd.Timestamp) \
            and not hasattr(setup.formed_ts, "tzinfo"):
        # A string formed_ts is forgery: to_utc parsing it in
        # validation while transition crashed on .isoformat
        # was two answers for one field.
        raise ValueError("setup formed_ts must be a timestamp")
    formed = to_utc(setup.formed_ts)
    if not 2000 <= formed.year <= 2100:
        # Outside the candle clock band [2000, 2100] a formed
        # stamp is ancient/future dressing, not a setup time.
        raise ValueError("setup formed_ts outside clock band")
    if plain_str(setup.state) not in LIFECYCLE:
        raise ValueError(f"unknown lifecycle state {setup.state!r}")
    history = plain_list(setup.history)
    if not history:
        raise ValueError("setup history must be a non-empty list")
    prev_state = None
    prev_ts = None
    for i, raw_h in enumerate(history):
        h = plain_dict(raw_h)
        if h is None or set(h) != {"state", "ts", "reason"}:
            raise ValueError(f"setup history[{i}] is malformed")
        h = {"state": plain_str(h["state"]), "ts": h["ts"],
             "reason": clean_text(h["reason"], 1024)}
        if h["state"] not in LIFECYCLE or h["reason"] is None \
                or not h["reason"].strip() \
                or safe_text(h["reason"], 1024) is None \
                or _redact_text(h["reason"]) != h["reason"]:
            # A secret/markdown history reason forged past
            # construction (which redacts at storage) must not
            # validate as an auditable lifecycle record.
            raise ValueError(f"setup history[{i}] is malformed")
        ts = to_utc(h["ts"])
        if not 2000 <= ts.year <= 2100:
            raise ValueError("setup history ts outside clock band")
        if ts < formed:
            raise ValueError("setup history ts precedes formation")
        if i == 0 and (h["state"] != "observed" or ts != formed):
            raise ValueError("setup history must start observed "
                             "at formation")
        if prev_state is not None and h["state"] not in _AFTER.get(
                prev_state, ()):
            raise ValueError(
                f"illegal transition {prev_state!r} -> "
                f"{h['state']!r} in history")
        if prev_ts is not None and ts < prev_ts \
                and h["state"] != "filled":
            # Lifecycle events occur in order; a refined event
            # stamped before the formed event, a rejection
            # predating formation, or a close stamped before
            # its fill/management is a rewritten history.
            # Only the fill itself may precede the candidate's
            # recording instant (the fill bar is a replay fact,
            # checked against formation above); everything
            # after the fill is at/after the fill stamp.
            raise ValueError(
                "setup history ts runs backwards at "
                f"{h['state']!r}")
        prev_state = h["state"]
        prev_ts = ts
    if prev_state != plain_str(setup.state):
        raise ValueError("setup state does not match its history")


@dataclass
class Setup:
    """One strategy opportunity with its own role map and lifecycle."""
    setup_id: str
    playbook: str
    playbook_version: str
    direction: int                 # +1 long, -1 short
    entry: float
    stop: float
    targets: list
    role_map: TimeframeRoleMap
    formed_ts: pd.Timestamp
    state: str = "observed"
    history: list = field(default_factory=list)

    def __post_init__(self):
        if type(self) is not Setup:
            raise ValueError(
                f"not a Setup: {type(self).__name__}")
        # A setup is born observed; a filled/closed initial state
        # (or junk history) is forgery, not a lifecycle.
        if plain_str(self.state) != "observed":
            raise ValueError(
                f"setup initial state must be 'observed', "
                f"got {self.state!r}")
        self.state = "observed"
        for name in ("setup_id", "playbook", "playbook_version"):
            plain = clean_text(getattr(self, name), 128)
            if plain is not None:
                # Redact at storage like thesis/reason: the
                # attribute itself must not carry a secret to
                # every consumer that prints it directly.
                setattr(self, name, _redact_text(plain))
        raw_history = plain_list(self.history)
        if raw_history is None:
            raise ValueError("setup history must be a list")
        # Copy plain: caller mutating the list/dicts it passed
        # (or a lying container inventing entries) must not
        # rewrite the setup's auditable lifecycle.
        self.history = [
            ({"state": plain_str(h.get("state")), "ts": h.get("ts"),
              "reason": _redact_text(
                  clean_text(h.get("reason"), 1024) or "") or None}
             if (h := plain_dict(raw)) is not None else raw)
            for raw in raw_history]
        (self.direction, self.entry, self.stop,
         self.targets) = _validate_geometry(
            self.direction, self.entry, self.stop, self.targets)
        if type(self.role_map) is TimeframeRoleMap:
            # Own copy: forging the caller's map afterwards
            # must not rewrite this setup's clocks.
            self.role_map = TimeframeRoleMap(
                **self.role_map.as_dict())
        self.formed_ts = to_utc(self.formed_ts)
        if not self.history:
            self.history = [{
                "state": "observed",
                "ts": self.formed_ts.isoformat(),
                "reason": "setup observed",
            }]
        validate_setup(self)

    def transition(self, new_state: str, reason: str,
                   ts: pd.Timestamp | None = None) -> None:
        """Move to ``new_state`` with an explicit reason.  Illegal
        transitions raise — the lifecycle is auditable, not
        freeform.  Atomic: everything is validated before any
        mutation, so a junk ts cannot half-move the setup."""
        validate_setup(self)
        new_state = plain_str(new_state)
        if new_state not in LIFECYCLE:
            raise ValueError(f"unknown lifecycle state {new_state!r}")
        reason = clean_text(reason, 1024)
        if reason is not None:
            reason = _redact_text(reason)
        if reason is None or not reason.strip() \
                or safe_text(reason, 1024) is None:
            raise ValueError(
                "transition reason must be bounded non-empty text")
        allowed = _AFTER.get(self.state, ())
        if new_state not in allowed:
            raise ValueError(
                f"illegal transition {self.state!r} -> {new_state!r}")
        when = self.formed_ts if ts is None else to_utc(ts)
        # Event time, not recording time: a fill bar can precede
        # the as_of at which the candidate was recorded.  Only
        # pre-formation is impossible — and pre-candidate
        # lifecycle events cannot run backwards.
        if new_state != "filled" and self.history:
            last_ts = to_utc(self.history[-1]["ts"])
            if when < last_ts:
                raise ValueError(
                    f"transition ts {when} precedes previous "
                    f"event {last_ts}")
        if when < self.formed_ts:
            raise ValueError(
                f"transition ts {when} precedes formation "
                f"{self.formed_ts}")
        entry = {"state": new_state, "ts": when.isoformat(),
                 "reason": reason}
        self.history.append(entry)
        self.state = new_state

    def as_dict(self) -> dict:
        # Serialize ONE validated snapshot: fields re-read
        # between validation and serialization (mutation /
        # TOCTOU) must not serialize a different setup than
        # the one that validated.  Free text is redacted at
        # this seam like the HTML seam (a secret-shaped id /
        # history reason must not ride bundle JSON).
        snap = copy_setup(self)
        role = snap.role_map.as_dict()
        role["expected_horizon"] = _redact_text(
            role["expected_horizon"])
        return {
            "setup_id": _redact_text(snap.setup_id),
            "playbook": _redact_text(snap.playbook),
            "playbook_version": _redact_text(
                snap.playbook_version),
            "direction": snap.direction,
            "entry": snap.entry,
            "stop": snap.stop,
            "targets": list(snap.targets),
            "role_map": role,
            "formed_ts": snap.formed_ts.isoformat(),
            "state": snap.state,
            "history": [
                {"state": h["state"],
                 "ts": h["ts"] if isinstance(h["ts"], str)
                 else to_utc(h["ts"]).isoformat(),
                 "reason": _redact_text(h["reason"])}
                for h in snap.history],
        }


def copy_setup(setup) -> Setup:
    """An owned, validated copy of ``setup`` (state and
    history preserved).  Callers holding the original must
    not be able to rewrite a record that already evaluated
    it by mutating the object they passed in."""
    validate_setup(setup)
    history = [
        {"state": plain_str(h["state"]),
         "ts": h["ts"] if isinstance(h["ts"], str)
         else to_utc(h["ts"]).isoformat(),
         "reason": _redact_text(
             clean_text(h["reason"], 1024) or "")}
        for h in (plain_dict(x) for x in plain_list(setup.history))]
    snap = Setup(
        setup_id=plain_str(setup.setup_id),
        playbook=plain_str(setup.playbook),
        playbook_version=plain_str(setup.playbook_version),
        direction=setup.direction, entry=setup.entry,
        stop=setup.stop, targets=plain_list(setup.targets),
        role_map=setup.role_map, formed_ts=setup.formed_ts)
    snap.history = history
    snap.state = plain_str(setup.state)
    validate_setup(snap)
    return snap
