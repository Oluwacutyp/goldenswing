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

import pandas as pd

from .data import (
    MAX_PRICE,
    clean_text,
    exact_int,
    finite_number,
    plain_dict,
    plain_list,
    plain_str,
    to_utc,
)
from .roles import TimeframeRoleMap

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
    if e is None or not 0 < e <= MAX_PRICE:
        raise ValueError("setup entry must be finite positive, "
                         "within magnitude cap")
    if st is None or not 0 < st <= MAX_PRICE:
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
        if ft is None or not 0 < ft <= MAX_PRICE \
                or (ft - e) * d <= 0 \
                or abs(ft - e) > 200 * risk \
                or abs(ft - e) > 2 * e:
            raise ValueError(
                "setup targets must be finite, positive, ahead, "
                "within plausible R")
        ts.append(ft)
    if len(set(ts)) != len(ts):
        raise ValueError("setup targets must not repeat")
    ts.sort(reverse=d < 0)  # nearest first, either direction
    return d, e, st, ts


def validate_setup(setup) -> None:
    """Re-validate a Setup's fields (post-construction mutation is
    forgery, not a new setup).  Raises ValueError named."""
    if not isinstance(setup, Setup):
        raise ValueError(f"not a Setup: {type(setup).__name__}")  # noqa: TRY004
    for name in ("setup_id", "playbook", "playbook_version"):
        v = clean_text(getattr(setup, name), 128)
        if v is None or not v.strip():
            raise ValueError(
                f"setup {name} must be bounded clean text")
    _validate_geometry(setup.direction, setup.entry, setup.stop,
                       setup.targets)
    if not isinstance(setup.role_map, TimeframeRoleMap):
        raise ValueError("setup role_map must be a TimeframeRoleMap")  # noqa: TRY004
    # Role map fields may have been forged past frozen=True.
    TimeframeRoleMap(**setup.role_map.as_dict())
    if not isinstance(setup.formed_ts, pd.Timestamp) \
            and not hasattr(setup.formed_ts, "tzinfo"):
        # A string formed_ts is forgery: to_utc parsing it in
        # validation while transition crashed on .isoformat
        # was two answers for one field.
        raise ValueError("setup formed_ts must be a timestamp")
    formed = to_utc(setup.formed_ts)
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
                or not h["reason"].strip():
            raise ValueError(f"setup history[{i}] is malformed")
        ts = to_utc(h["ts"])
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
        if prev_ts is not None and ts < prev_ts and h["state"] in (
                "formed", "refined", "armed", "triggered",
                "candidate", "approved", "order_pending"):
            # Lifecycle events occur in order; a refined event
            # stamped before the formed event is a rewritten
            # history.  (Fill/exit event times may precede the
            # candidate's recording instant — those are replay
            # facts, checked against formation above.)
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
                setattr(self, name, plain)
        raw_history = plain_list(self.history)
        if raw_history is None:
            raise ValueError("setup history must be a list")
        # Copy plain: caller mutating the list/dicts it passed
        # (or a lying container inventing entries) must not
        # rewrite the setup's auditable lifecycle.
        self.history = [
            ({"state": plain_str(h.get("state")), "ts": h.get("ts"),
              "reason": clean_text(h.get("reason"), 1024)}
             if (h := plain_dict(raw)) is not None else raw)
            for raw in raw_history]
        (self.direction, self.entry, self.stop,
         self.targets) = _validate_geometry(
            self.direction, self.entry, self.stop, self.targets)
        if isinstance(self.role_map, TimeframeRoleMap):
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
        if reason is None or not reason.strip():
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
        if new_state in ("formed", "refined", "armed",
                         "triggered", "candidate", "approved",
                         "order_pending") and self.history:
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
        validate_setup(self)
        _d, _e, _st, _ts = _validate_geometry(
            self.direction, self.entry, self.stop, self.targets)
        return {
            "setup_id": plain_str(self.setup_id),
            "playbook": plain_str(self.playbook),
            "playbook_version": plain_str(self.playbook_version),
            "direction": _d,
            "entry": _e,
            "stop": _st,
            "targets": _ts,
            "role_map": self.role_map.as_dict(),
            "formed_ts": to_utc(self.formed_ts).isoformat(),
            "state": plain_str(self.state),
            "history": [
                {"state": plain_str(h["state"]),
                 "ts": plain_str(h["ts"])
                 if isinstance(h["ts"], str)
                 else to_utc(h["ts"]).isoformat(),
                 "reason": clean_text(h["reason"], 1024)}
                for h in (plain_dict(x) for x in
                          plain_list(self.history))],
        }
