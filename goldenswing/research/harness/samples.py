"""Research samples + execution-friction assumptions.

Ported shape: NexusTradingForexBot (Opselon, MIT)
``src/nexus_scalp/research/models.py`` — ``ExecutionAssumptions``,
``ZeroFrictionError`` / ``ensure_not_zero_friction`` (their E1 guard),
and the ``ResearchSample`` decision/outcome timestamp pair.  Rewritten
in GS idiom (frozen dataclasses, pandas-era plain floats; no pydantic).

GS differences, deliberate:
- Friction is denominated in USD per ounce (the MT5 export's spread
  column, median 240 points = $0.24/oz on XAUUSDm, which is quoted
  to 3 decimals so 1 point = $0.001 — corroborated by the export's
  tick file, ask-bid median $0.20), not Nexus ticks.
- A sample carries ``r_gross`` and ``risk_usd`` separately so friction
  is charged per trade in units of THAT trade's risk
  (``net = gross - friction_usd / risk_usd``) — the convention the
  levels_qm measurement used.  A sample whose risk is unknown cannot
  be friction-charged and is refused, never silently zero-costed.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

#: XAUUSDm MT5 point size: quoted to 3 decimals, so 1 point =
#: $0.001/oz and the spread column's 240 points = $0.24/oz (tick
#: ask-bid median in the same export: $0.20).  A 0.01 point here
#: charges 10x the real friction.
XAUUSD_POINT_USD = 0.001
#: Median spread of the 2026-12-11 MT5 export (M15/H4/M5 all 240 pts
#: x $0.001 = $0.24/oz).
GS_EXPORT_MEDIAN_SPREAD_USD = 0.24


class ZeroFrictionError(ValueError):
    """A research run priced every fill at zero transaction cost."""


@dataclass(frozen=True)
class ExecutionAssumptions:
    """Friction charged to every sample, USD per ounce.

    ``spread_usd`` is the round-trip spread paid; ``slippage_usd`` is
    adverse slippage on top.  Both default to the GS export median
    shape ONLY via :meth:`gs_export` — the bare constructor defaults
    to zero so a caller who forgets friction trips the refusal
    instead of silently inheriting a number.
    """

    spread_usd: float = 0.0
    slippage_usd: float = 0.0
    provenance: str = "EXPLICIT"

    def __post_init__(self) -> None:
        for name in ("spread_usd", "slippage_usd"):
            v = getattr(self, name)
            if not math.isfinite(v) or v < 0:
                raise ValueError(f"{name} must be finite and >= 0, got {v!r}")

    @property
    def friction_usd(self) -> float:
        return self.spread_usd + self.slippage_usd

    @classmethod
    def gs_export(cls, slippage_usd: float = 0.0) -> ExecutionAssumptions:
        """The measured export friction: median spread $0.24/oz."""
        return cls(
            spread_usd=GS_EXPORT_MEDIAN_SPREAD_USD,
            slippage_usd=slippage_usd,
            provenance="GS_MT5_EXPORT_20261211_MEDIAN_SPREAD",
        )

    def with_perturbation(self, spread: float = 0.0,
                          slippage: float = 0.0) -> ExecutionAssumptions:
        """A NEW bundle with added stress (Nexus robustness shape)."""
        return ExecutionAssumptions(
            spread_usd=self.spread_usd + spread,
            slippage_usd=self.slippage_usd + slippage,
            provenance=self.provenance + "+STRESS",
        )


def ensure_not_zero_friction(assumptions: ExecutionAssumptions, *,
                             allow: bool = False, context: str = "") -> None:
    """Refuse a zero-friction run unless explicitly allowed (E1 guard).

    Zero friction = spread AND slippage both zero.  ``allow=True`` is
    the explicit opt-out for analytical frictionless comparisons; it
    is never the default anywhere in this package.
    """
    if assumptions.friction_usd == 0.0 and not allow:
        raise ZeroFrictionError(
            "ZERO-FRICTION run refused: spread_usd=0 and slippage_usd=0 "
            "would silently overstate performance. Pass real friction "
            "(e.g. ExecutionAssumptions.gs_export()) or allow=True for "
            "explicit frictionless analytics."
            + (f" Context: {context}" if context else ""))


@dataclass(frozen=True)
class TradeSample:
    """One closed, pre-simulated trade as a research observation.

    ``decision_ts`` is when the setup was knowable (touch/signal bar);
    ``outcome_ts`` is when its result became known (exit bar).  The
    purge machinery keys off the pair: a sample whose outcome horizon
    crosses a fold boundary leaks and is purged from train.
    ``r_gross`` is the playbook simulator's R before friction;
    ``risk_usd`` is |entry - stop| in USD/oz for friction charging.
    """

    sample_id: str
    playbook: str
    direction: int                 # +1 long | -1 short
    decision_ts: datetime
    outcome_ts: datetime
    r_gross: float
    risk_usd: float
    entry_index: int = -1
    exit_index: int = -1
    exit_reason: str = ""
    spread_usd: float | None = None   # per-trade spread if measured

    def __post_init__(self) -> None:
        if self.direction not in (1, -1):
            raise ValueError(f"direction must be +1/-1, got {self.direction}")
        if self.outcome_ts < self.decision_ts:
            raise ValueError(
                f"sample {self.sample_id}: outcome before decision "
                f"({self.outcome_ts} < {self.decision_ts})")
        if not math.isfinite(self.r_gross):
            raise ValueError(f"sample {self.sample_id}: r_gross not finite")
        if not math.isfinite(self.risk_usd) or self.risk_usd <= 0:
            raise ValueError(
                f"sample {self.sample_id}: risk_usd must be > 0 to "
                f"charge friction, got {self.risk_usd!r}")

    def friction_usd(self, assumptions: ExecutionAssumptions) -> float:
        """Per-trade measured spread wins over the bundle spread;
        slippage from the bundle always applies."""
        spread = self.spread_usd if self.spread_usd is not None \
            else assumptions.spread_usd
        return spread + assumptions.slippage_usd

    def r_net(self, assumptions: ExecutionAssumptions) -> float:
        return self.r_gross - self.friction_usd(assumptions) / self.risk_usd
