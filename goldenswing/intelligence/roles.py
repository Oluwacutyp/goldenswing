"""Strategy-specific timeframe-role maps (blueprint §6).

Each setup instance stores an IMMUTABLE role map.  Later stages
(pending tracking, re-evaluation, chart rendering, position
management, journaling) consume the stored map — they never look
the clocks up again from a family default.

Exact blueprint §6 names:
- ``context_tf`` — broader market environment
- ``formation_tf`` — where the opportunity develops
- ``refinement_tf`` (optional) — where the setup becomes more precise
- ``trigger_tf`` — where the actual triggering condition occurs
- ``entry_tf`` — where execution is assessed
- ``management_tf`` — where the trade is monitored
- ``invalidation_tf`` — the conditions that invalidate the thesis
  (may reference more than one clock; stored as a single string,
  comma-separated if several)
- ``expected_horizon`` — how long the thesis is expected to take
"""
from __future__ import annotations

from dataclasses import dataclass

from .data import valid_tf


@dataclass(frozen=True)
class TimeframeRoleMap:
    """Immutable per-setup timeframe-role map (blueprint §6)."""
    context_tf: str
    formation_tf: str
    refinement_tf: str | None
    trigger_tf: str
    entry_tf: str
    management_tf: str
    invalidation_tf: str
    expected_horizon: str

    def __post_init__(self):
        # Exact clocks only: a list/W1 entry_tf crashed or silently
        # disabled closed-bar filtering downstream.
        for name in ("context_tf", "formation_tf", "trigger_tf",
                     "entry_tf", "management_tf"):
            if not valid_tf(getattr(self, name)):
                raise ValueError(
                    f"role map {name} must be a known timeframe, "
                    f"got {getattr(self, name)!r}")
        if self.refinement_tf is not None \
                and not valid_tf(self.refinement_tf):
            raise ValueError(
                f"role map refinement_tf {self.refinement_tf!r}")
        inv = self.invalidation_tf
        if not isinstance(inv, str) or not inv or not all(
                valid_tf(p.strip()) for p in inv.split(",")):
            raise ValueError(f"role map invalidation_tf {inv!r}")
        if not isinstance(self.expected_horizon, str) \
                or not self.expected_horizon.strip():
            raise ValueError("role map expected_horizon must be text")

    def as_dict(self) -> dict:
        return {
            "context_tf": self.context_tf,
            "formation_tf": self.formation_tf,
            "refinement_tf": self.refinement_tf,
            "trigger_tf": self.trigger_tf,
            "entry_tf": self.entry_tf,
            "management_tf": self.management_tf,
            "invalidation_tf": self.invalidation_tf,
            "expected_horizon": self.expected_horizon,
        }
