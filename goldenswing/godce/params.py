"""GOD Conviction Engine — parameter set.

Faithful port of the Pine inputs from GOD-CE-SLIM.pine (itself logic-identical
to the full GOD Conviction Engine). Standard risk profile. ASOC self-optimization
is deliberately OFF by default (in-sample adaptive tuning gets its own experiment).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, fields


@dataclass(frozen=True)
class GodceParams:
    # ── Core engine ──
    fastLen: int = 9
    medLen: int = 21
    slowLen: int = 50
    trendLen: int = 200
    hmaLen: int = 50
    atrLen: int = 14
    adxLen: int = 14
    adxMin: int = 18
    zLen: int = 20
    volLen: int = 20
    useVolImb: bool = True
    useVolConf: bool = False
    useKillzone: bool = False
    # ── Pattern ──
    useIchimoku: bool = True
    useHs: bool = True
    hsAtrTol: int = 2
    # ── Macro ──
    useMacro: bool = True
    # ── Elastic / regime ──
    useElastic: bool = True
    minElastic: int = 5
    maxElastic: int = 55
    regTrendTh: float = 0.20
    regimeLen: int = 20
    # ── Liquidity / sessions ──
    swingLen: int = 10
    eqTolerance: float = 0.30
    useWeekOpen: bool = True
    # ── SMC zones ──
    maxOBs: int = 5
    maxFVGs: int = 5
    fvgMinPct: int = 20
    zoneMaxAge: int = 120
    eqTol: float = 0.30  # EQH/EQL ATR tolerance
    qGravity: float = 0.50
    qCorePct: float = 0.35
    useLiqHier: bool = True
    maxLiqTier: int = 4
    # ── Oscillators ──
    macdFast: int = 12
    macdSlow: int = 26
    macdSig: int = 9
    rsiLen: int = 14
    rsiOBLvl: int = 70
    rsiOSLvl: int = 30
    # ── Wyckoff / dark pool / ASOC ──
    useWyckoff: bool = True
    useVolDiv: bool = True
    useDarkPool: bool = True
    useASOC: bool = False          # deliberately OFF in v1 (own experiment later)
    asocWindow: int = 20
    optStep: float = 1.0
    useFactorGate: bool = True
    minFactors: int = 4
    # ── Risk & Hydra ──
    baseThresh: float = 70.0       # Standard profile
    slMult: float = 1.0
    trailATR: float = 1.2
    tp1RR: float = 1.5
    tp2RR: float = 3.0
    usePVS: bool = True
    accBalance: float = 10000.0
    riskPct: float = 1.0
    tickValue: float = 1.0
    useHydra: bool = True
    moveBEat50: bool = True
    useProfitLock: bool = True
    beOffsetR: float = 0.10
    useSpikeShield: bool = True
    useCircuitBreaker: bool = True
    maxDailyLossR: float = 3.0
    maxTradesDay: int = 4
    # ── Router ──
    useRouter: bool = True
    modeDwell: int = 2
    spikeAtrMult: float = 2.2
    # ── Trap intelligence ──
    useTrapEngine: bool = True
    useBeyondFvg: bool = True
    useInvFvg: bool = True
    blockSusBreak: bool = True
    trapMemoryBars: int = 12
    brkLookback: int = 6
    trapVolMult: float = 1.15
    maxInvFvgs: int = 4
    costBps: float = 4.0
    useCostGate: bool = True
    minNetRR: float = 0.6
    # ── Backtest-only knobs (not pine inputs) ──
    warmupBars: int = 600          # no trading before this many bars
    fillAtClose: bool = True       # pine fills at confirmed bar close

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        """Exact types + sane ranges (back9c): a NaN threshold
        made every comparison False, a negative length or a
        string bool type-dressed a parameter search into a
        different engine than the one stated.  Re-run at use:
        a frozen dataclass can still be mutated via
        ``object.__setattr__``."""
        if type(self) is not GodceParams:
            raise ValueError("GodceParams subclass refused")
        for f in fields(self):
            value = getattr(self, f.name)
            if f.type is bool or f.type == "bool":
                if type(value) is not bool:
                    raise ValueError(
                        f"{f.name} must be bool, got {value!r}")
            elif f.type is int or f.type == "int":
                if type(value) is not int:
                    raise ValueError(
                        f"{f.name} must be an exact int, "
                        f"got {value!r}")
            else:
                if type(value) not in (int, float) \
                        or not math.isfinite(float(value)):
                    raise ValueError(
                        f"{f.name} must be finite, got {value!r}")
        for name in ("fastLen", "medLen", "slowLen", "trendLen",
                     "hmaLen", "atrLen", "adxLen", "zLen",
                     "volLen", "hsAtrTol", "minElastic",
                     "maxElastic", "regimeLen", "swingLen",
                     "maxOBs", "maxFVGs", "zoneMaxAge",
                     "maxLiqTier", "macdFast", "macdSlow",
                     "macdSig", "rsiLen", "asocWindow",
                     "minFactors", "maxTradesDay", "modeDwell",
                     "trapMemoryBars", "brkLookback",
                     "maxInvFvgs"):
            if getattr(self, name) < 1:
                raise ValueError(f"{name} must be >= 1")
        if self.warmupBars < 0 or self.adxMin < 0:
            raise ValueError("warmupBars/adxMin must be >= 0")
        if self.minElastic > self.maxElastic:
            raise ValueError("minElastic exceeds maxElastic")
        if not self.rsiOSLvl < self.rsiOBLvl:
            raise ValueError("rsiOSLvl must sit below rsiOBLvl")
        if not self.macdFast < self.macdSlow:
            raise ValueError("macdFast must sit below macdSlow")
        if not 0 <= self.fvgMinPct <= 100:
            raise ValueError("fvgMinPct must be in [0, 100]")
        for name in ("eqTolerance", "eqTol", "optStep",
                     "trailATR", "beOffsetR", "spikeAtrMult",
                     "trapVolMult", "costBps", "minNetRR"):
            if getattr(self, name) < 0:
                raise ValueError(f"{name} must be >= 0")
        for name in ("slMult", "tp1RR", "tp2RR", "accBalance",
                     "tickValue", "maxDailyLossR", "qGravity"):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be > 0")
        if not 0.0 <= self.regTrendTh <= 1.0 \
                or not 0.0 <= self.qCorePct <= 1.0:
            raise ValueError(
                "regTrendTh/qCorePct must be in [0, 1]")
        if not 0.0 <= self.baseThresh <= 100.0:
            raise ValueError("baseThresh must be in [0, 100]")
        if not 0.0 < self.riskPct <= 100.0:
            raise ValueError("riskPct must be in (0, 100]")


DEFAULT = GodceParams()

# Regime codes (pine regimeStr → int)
REGIME_RANGING = 0
REGIME_TREND_BULL = 1
REGIME_TREND_BEAR = 2
REGIME_VOLATILE = 3
REGIME_CHOPPY = 4
REGIME_BREAKOUT = 5
REGIME_REVERSAL = 6

REGIME_NAMES = {
    REGIME_RANGING: "RANGING",
    REGIME_TREND_BULL: "TRENDING BULL",
    REGIME_TREND_BEAR: "TRENDING BEAR",
    REGIME_VOLATILE: "VOLATILE",
    REGIME_CHOPPY: "CHOPPY",
    REGIME_BREAKOUT: "BREAKOUT",
    REGIME_REVERSAL: "REVERSAL",
}

# Router mode codes (pine M_* constants)
M_FLAT = 0
M_MOM = 1
M_MEAN = 2
M_POST = 3
M_BRK = 4
M_LEG = 5

MODE_NAMES = {
    M_FLAT: "FLAT",
    M_MOM: "MOMENTUM",
    M_MEAN: "MEAN-REV",
    M_POST: "POST-SPIKE",
    M_BRK: "BREAKOUT",
    M_LEG: "LEGACY",
}
