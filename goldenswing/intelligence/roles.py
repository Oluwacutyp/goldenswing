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

from .data import TF_MINUTES, clean_text, plain_str, plain_tf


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
        # Exact clocks only, stored plain: a list/W1 entry_tf
        # crashed or silently disabled closed-bar filtering, and
        # a lying str subclass claiming "M5" over another value
        # serialized as that other clock (intel6a).
        for name in ("context_tf", "formation_tf", "trigger_tf",
                     "entry_tf", "management_tf"):
            plain = plain_tf(getattr(self, name))
            if plain is None:
                raise ValueError(
                    f"role map {name} must be a known timeframe, "
                    f"got {getattr(self, name)!r}")
            object.__setattr__(self, name, plain)
        if self.refinement_tf is not None:
            plain = plain_tf(self.refinement_tf)
            if plain is None:
                raise ValueError(
                    f"role map refinement_tf {self.refinement_tf!r}")
            object.__setattr__(self, "refinement_tf", plain)
        inv = plain_str(self.invalidation_tf)
        parts = [p.strip() for p in inv.split(",")] \
            if inv is not None else []
        if not parts or not all(plain_tf(p) for p in parts) \
                or len(set(parts)) != len(parts):
            raise ValueError(f"role map invalidation_tf {inv!r}")
        object.__setattr__(self, "invalidation_tf", ",".join(parts))
        horizon = clean_text(self.expected_horizon, 128)
        if horizon is None or not horizon.strip():
            raise ValueError(
                "role map expected_horizon must be bounded text")
        object.__setattr__(self, "expected_horizon", horizon)
        # Clock coherence (every registered map satisfies it):
        # context is the broadest clock, formation inside it,
        # trigger inside formation, entry assessed on the
        # trigger clock, managed/invalidated on the formation
        # clock, refinement between trigger and context.  An
        # M1-context/D1-formation/D1-entry map is incoherent,
        # not a strategy.
        m = TF_MINUTES
        if not (m[self.context_tf] >= m[self.formation_tf]
                >= m[self.trigger_tf]
                and self.entry_tf == self.trigger_tf
                and self.management_tf == self.formation_tf
                and all(m[self.entry_tf] <= m[p]
                        <= m[self.context_tf] for p in parts)):
            raise ValueError(
                "role map clocks incoherent: "
                f"{self.context_tf}/{self.formation_tf}/"
                f"{self.trigger_tf}/{self.entry_tf}/"
                f"{self.management_tf}/{inv}")
        if self.refinement_tf is not None and not (
                m[self.trigger_tf] <= m[self.refinement_tf]
                <= m[self.context_tf]):
            raise ValueError(
                "role map refinement_tf outside trigger..context")

    def as_dict(self) -> dict:
        # Re-validate: fields forged past frozen=True are
        # refused, not serialized.
        TimeframeRoleMap(
            context_tf=self.context_tf,
            formation_tf=self.formation_tf,
            refinement_tf=self.refinement_tf,
            trigger_tf=self.trigger_tf, entry_tf=self.entry_tf,
            management_tf=self.management_tf,
            invalidation_tf=self.invalidation_tf,
            expected_horizon=self.expected_horizon)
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
