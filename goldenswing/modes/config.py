"""Mode configurations: one market read, three execution modes.

Every mode runs the SAME MarketReader, the SAME FeatureEngine and the
SAME detector (Phase-2 flags + Combo A families).  A mode changes only:

- the bar timeframe (which also rescales every bar-count parameter of
  the reader/features — 48 bars of AMD base is 48h on H1, 12h on M15,
  4h on M5; that rescaling is inherent to "same read, faster clock"
  and is documented, not hidden);
- the entry filters (killzones, setup kinds, displacement strength);
- the exit style and horizon;
- nothing about costs: $0.45/oz round trip in every mode, so the
  cost-as-R damage at small timeframes is visible, not assumed away.

Each mode's harness run is independent: its own data frame, its own
reader pass, its own detector instance.  No state is shared between
modes.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from ..backtest.ablation import P2_FLAGS
from ..backtest.validation import COMBO_A
from ..golden.detector import DetectorConfig

#: Score a signal needs to be traded, in every mode (the Combo A book
#: was built at this gate).
GOLDEN_THRESHOLD = 60.0


@dataclass(frozen=True)
class ModeConfig:
    name: str
    interval: str                 # yfinance interval: "1h" | "15m" | "5m"
    period: str                   # yfinance period: "2y" | "60d"
    threshold: float = GOLDEN_THRESHOLD
    killzone_only: bool = False
    allowed_kinds: frozenset | None = None  # None = every setup kind
    min_displacement: float = 0.0  # min |disp_3| (ATR bodies) in trade dir
    exit_style: str = "swing_v2"   # "swing_v2" | "nearest_pool"
    horizon: int = 72              # max hold, bars of the mode timeframe
    stop_buffer_atr: float = 0.25  # for the nearest_pool simulator
    cost_per_oz: float = 0.45      # round trip, same as swing — on purpose

    def __post_init__(self):
        # Degenerate config is refused loudly at construction, never
        # silently re-shaped: a NaN min_displacement used to switch
        # the displacement filter OFF (nan > 0 is False), a string
        # allowed_kinds substring-matched setup kinds ("cont" passed
        # "continuation"), killzone_only="false" read truthy, a
        # negative cost added R to every trade, junk exit_style fell
        # into the scalp simulator in the runner.
        for name in ("name", "interval", "period"):
            v = getattr(self, name)
            if not isinstance(v, str) or not v:
                raise ValueError(f"ModeConfig.{name} must be a "
                                 f"non-empty str, got {v!r}")
        if self.exit_style not in ("swing_v2", "nearest_pool"):
            raise ValueError(f"ModeConfig.exit_style unknown: "
                             f"{self.exit_style!r}")
        if not isinstance(self.killzone_only, bool):
            # 1 / "true" used to coerce to False, silently turning
            # the killzone filter OFF — refuse, never re-shape.
            raise ValueError(  # noqa: TRY004 - config refusal shape
                f"ModeConfig.killzone_only must be bool, "
                f"got {self.killzone_only!r}")
        kinds = self.allowed_kinds
        if isinstance(kinds, str):
            kinds = frozenset({kinds})
        elif kinds is not None:
            try:
                kinds = frozenset(k for k in kinds
                                  if isinstance(k, str))
            except TypeError:
                raise ValueError("ModeConfig.allowed_kinds must be "
                                 "None, a kind, or an iterable of kinds")
        object.__setattr__(self, "allowed_kinds", kinds)
        if isinstance(self.horizon, bool) \
                or not isinstance(self.horizon, int) or self.horizon < 1:
            raise ValueError(f"ModeConfig.horizon must be int >= 1, "
                             f"got {self.horizon!r}")
        for name, lo, strict in (("threshold", 0.0, True),
                                 ("min_displacement", 0.0, False),
                                 ("stop_buffer_atr", 0.0, False),
                                 ("cost_per_oz", 0.0, False)):
            v = getattr(self, name)
            # threshold <= 0 trades every scanned signal: refused.
            if isinstance(v, bool) or not isinstance(v, (int, float)) \
                    or not math.isfinite(v) \
                    or (v <= lo if strict else v < lo):
                raise ValueError(f"ModeConfig.{name} degenerate: {v!r}")

    def detector_config(self, route_table: object = None) -> DetectorConfig:
        """The one detector every mode shares (Combo A + Phase-2
        flags), optionally carrying a Phase-5 route table."""
        return DetectorConfig(
            emit_floor=35.0, golden_threshold=self.threshold,
            feature_families=COMBO_A, route_table=route_table,
            **P2_FLAGS)


#: Swing — the system as validated in Phase 3.5: H1 signals, v2 swing
#: exits (buffered structural stop, partial at first pool, trail),
#: 72-bar (~3 day) horizon.
SWING = ModeConfig(
    name="swing", interval="1h", period="2y",
    exit_style="swing_v2", horizon=72)

#: Scalp — M15 through the same read.  Entries only inside the
#: London/NY killzones (the hours where M15 gold actually moves);
#: target is the nearest mapped liquidity pool, max hold 8 bars (2h).
SCALP = ModeConfig(
    name="scalp", interval="15m", period="60d",
    killzone_only=True, exit_style="nearest_pool", horizon=8)

#: Fast scalp — M5, momentum continuation ONLY: trend-aligned
#: displacement follow-through (no sweep reversals, no counter-trend —
#: the daily veto is already in the shared detector).  Requires a
#: displacement-strength bar in the trade direction (|disp_3| >= 1.0
#: ATR), killzones only, max hold 6 bars (30 min).
FAST_SCALP = ModeConfig(
    name="fast_scalp", interval="5m", period="60d",
    killzone_only=True, allowed_kinds=frozenset({"continuation"}),
    min_displacement=1.0, exit_style="nearest_pool", horizon=6)

MODES = (SWING, SCALP, FAST_SCALP)
