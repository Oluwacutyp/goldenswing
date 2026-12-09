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
