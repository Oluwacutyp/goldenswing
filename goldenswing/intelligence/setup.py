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

import math
from dataclasses import dataclass, field

import pandas as pd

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
        if self.direction not in (1, -1) \
                or isinstance(self.direction, bool):
            raise ValueError("setup direction must be exactly +1/-1")
        for name, v in (("entry", self.entry), ("stop", self.stop)):
            if not isinstance(v, (int, float)) \
                    or isinstance(v, bool) or not math.isfinite(v) \
                    or v <= 0:
                raise ValueError(f"setup {name} must be finite positive")
        if (self.stop - self.entry) * self.direction >= 0:
            raise ValueError("setup stop must sit on the loss side")
        for t in self.targets or []:
            if not isinstance(t, (int, float)) \
                    or isinstance(t, bool) or not math.isfinite(t) \
                    or t <= 0 or (t - self.entry) * self.direction <= 0:
                raise ValueError(
                    "setup targets must be finite, positive, ahead")
        if self.state not in LIFECYCLE:
            raise ValueError(f"unknown lifecycle state {self.state!r}")
        if not self.history:
            self.history.append({
                "state": "observed",
                "ts": pd.Timestamp(self.formed_ts).isoformat(),
                "reason": "setup observed",
            })

    def transition(self, new_state: str, reason: str,
                   ts: pd.Timestamp | None = None) -> None:
        """Move to ``new_state`` with an explicit reason.  Illegal
        transitions raise — the lifecycle is auditable, not freeform."""
        if new_state not in LIFECYCLE:
            raise ValueError(f"unknown lifecycle state {new_state!r}")
        allowed = _AFTER.get(self.state, ())
        if new_state not in allowed:
            raise ValueError(
                f"illegal transition {self.state!r} -> {new_state!r}")
        self.state = new_state
        self.history.append({
            "state": new_state,
            "ts": pd.Timestamp(ts or self.formed_ts).isoformat(),
            "reason": reason,
        })

    def as_dict(self) -> dict:
        return {
            "setup_id": self.setup_id,
            "playbook": self.playbook,
            "playbook_version": self.playbook_version,
            "direction": self.direction,
            "entry": self.entry,
            "stop": self.stop,
            "targets": list(self.targets),
            "role_map": self.role_map.as_dict(),
            "formed_ts": pd.Timestamp(self.formed_ts).isoformat(),
            "state": self.state,
            "history": list(self.history),
        }
