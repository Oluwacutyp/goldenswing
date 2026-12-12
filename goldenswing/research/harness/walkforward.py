"""Walk-forward validation + the hard OOS gate.

Ported shapes: Nexus ``research/walkforward.py`` and
``research/oos.py`` (MIT).  Kept invariants:
- zero-friction runs are refused (E1 guard) unless explicitly allowed;
- a fold PASSes only when validation expectancy > 0 AND its OOS
  window is non-negative (their BUG-244: val-only gating let verdicts
  rest on folds whose OOS lost money);
- a population too small for the requested folds returns an explicit
  ``insufficient_reason`` — never a silent pass/fail on zeroed metrics;
- the OOS gate's economic floor: OOS expectancy must clear 0.02R
  (below that, an edge is inside execution-cost noise), and relative
  degradation from in-sample is capped.

This is measurement infrastructure.  Nothing here gates live trades,
demotes a playbook, or creates a shadow tier — verdicts are evidence
for a separate owner decision (research/ isolation contract).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .metrics import BacktestMetrics, compute_backtest, compute_relative_degradation
from .samples import ExecutionAssumptions, TradeSample, ensure_not_zero_friction
from .splitting import (
    DEFAULT_EMBARGO_SECONDS,
    DEFAULT_PURGE_SECONDS,
    split_temporal,
    walk_forward_folds,
)

MIN_FOLD_EXPECTANCY_R = 0.0
MIN_PASS_FRACTION = 0.5
#: Nexus oos.py economic floor (edge round-2): ~0.01-0.02R/trade is
#: the friction model's own noise band.
MIN_ECONOMIC_OOS_EXPECTANCY_R = 0.02
MAX_OOS_DEGRADATION = 1.0


@dataclass(frozen=True)
class FoldResult:
    fold: int
    train_n: int
    val: BacktestMetrics
    oos: BacktestMetrics
    purged: int
    embargoed: int
    status: str                    # "PASS" | "FAIL"


@dataclass(frozen=True)
class WalkForwardResult:
    playbook: str
    folds: list[FoldResult]
    passed: bool
    avg_val_expectancy_r: float
    avg_oos_expectancy_r: float
    degradation: float
    assumptions_provenance: str
    insufficient_reason: str = ""

    def summary(self) -> str:
        if self.insufficient_reason:
            return f"{self.playbook}: INSUFFICIENT — {self.insufficient_reason}"
        lines = [(f"{self.playbook}: walk-forward "
                 f"{'PASS' if self.passed else 'FAIL'} "
                 f"avg_val={self.avg_val_expectancy_r:+.3f}R "
                 f"avg_oos={self.avg_oos_expectancy_r:+.3f}R "
                 f"degradation={self.degradation:.2f} "
                 f"[{self.assumptions_provenance}]")]
        for f in self.folds:
            lines.append(
                f"  fold {f.fold} {f.status} train_n={f.train_n} "
                f"purged={f.purged} embargoed={f.embargoed} | "
                f"val {f.val.summary()} | oos {f.oos.summary()}")
        return "\n".join(lines)


@dataclass(frozen=True)
class OOSResult:
    playbook: str
    passed: bool
    train: BacktestMetrics
    validation: BacktestMetrics
    oos: BacktestMetrics
    degradation: float
    purged: int
    embargoed: int
    assumptions_provenance: str
    reasons: list[str] = field(default_factory=list)

    def summary(self) -> str:
        verdict = "PASS" if self.passed else "FAIL"
        lines = [(f"{self.playbook}: OOS gate {verdict} "
                 f"degradation={self.degradation:.2f} "
                 f"purged={self.purged} embargoed={self.embargoed} "
                 f"[{self.assumptions_provenance}]"),
                 f"  train {self.train.summary()}",
                 f"  val   {self.validation.summary()}",
                 f"  oos   {self.oos.summary()}"]
        lines += [f"  reason: {r}" for r in self.reasons]
        return "\n".join(lines)


class WalkForwardEngine:
    def __init__(self, assumptions: ExecutionAssumptions,
                 min_pass_fraction: float = MIN_PASS_FRACTION) -> None:
        self.assumptions = assumptions
        self.min_pass_fraction = float(min_pass_fraction)

    def validate(self, samples: list[TradeSample], playbook: str,
                 n_splits: int = 3,
                 purge_seconds: float = DEFAULT_PURGE_SECONDS,
                 embargo_seconds: float = DEFAULT_EMBARGO_SECONDS,
                 allow_zero_friction: bool = False) -> WalkForwardResult:
        ensure_not_zero_friction(self.assumptions,
                                allow=allow_zero_friction,
                                context="WalkForwardEngine.validate")
        min_needed = (n_splits + 2) * 3
        if len(samples) < min_needed:
            return WalkForwardResult(
                playbook=playbook, folds=[], passed=False,
                avg_val_expectancy_r=0.0, avg_oos_expectancy_r=0.0,
                degradation=0.0,
                assumptions_provenance=self.assumptions.provenance,
                insufficient_reason=(
                    f"POPULATION_TOO_SMALL_FOR_FOLDS: {len(samples)} "
                    f"samples < {min_needed} required for {n_splits} folds"))
        folds = walk_forward_folds(samples, n_splits=n_splits,
                                   purge_seconds=purge_seconds,
                                   embargo_seconds=embargo_seconds)
        if not folds:
            return WalkForwardResult(
                playbook=playbook, folds=[], passed=False,
                avg_val_expectancy_r=0.0, avg_oos_expectancy_r=0.0,
                degradation=0.0,
                assumptions_provenance=self.assumptions.provenance,
                insufficient_reason=(
                    f"NO_FOLDS: {len(samples)} samples cannot form "
                    f"{n_splits} purged folds"))
        results: list[FoldResult] = []
        for fold in folds:
            val = compute_backtest(fold.validation, self.assumptions)
            oos = compute_backtest(fold.oos, self.assumptions)
            ok = (val.expectancy_r > MIN_FOLD_EXPECTANCY_R
                  and oos.expectancy_r >= MIN_FOLD_EXPECTANCY_R
                  and val.n > 0 and oos.n > 0)
            results.append(FoldResult(
                fold=fold.fold, train_n=len(fold.train), val=val, oos=oos,
                purged=fold.purged, embargoed=fold.embargoed,
                status="PASS" if ok else "FAIL"))
        avg_val = sum(f.val.expectancy_r for f in results) / len(results)
        avg_oos = sum(f.oos.expectancy_r for f in results) / len(results)
        passes = sum(1 for f in results if f.status == "PASS")
        passed = (passes / len(results) >= self.min_pass_fraction
                  and avg_oos >= MIN_FOLD_EXPECTANCY_R)
        return WalkForwardResult(
            playbook=playbook, folds=results, passed=passed,
            avg_val_expectancy_r=avg_val, avg_oos_expectancy_r=avg_oos,
            degradation=compute_relative_degradation(avg_val, avg_oos),
            assumptions_provenance=self.assumptions.provenance)


class OOSGate:
    """Hard out-of-sample gate over one temporal split."""

    def __init__(self, assumptions: ExecutionAssumptions,
                 min_oos_expectancy_r: float =
                 MIN_ECONOMIC_OOS_EXPECTANCY_R,
                 max_degradation: float = MAX_OOS_DEGRADATION) -> None:
        self.assumptions = assumptions
        self.min_oos_expectancy_r = float(min_oos_expectancy_r)
        self.max_degradation = float(max_degradation)

    def evaluate(self, samples: list[TradeSample], playbook: str,
                 val_frac: float = 0.2, oos_frac: float = 0.2,
                 purge_seconds: float = DEFAULT_PURGE_SECONDS,
                 embargo_seconds: float = DEFAULT_EMBARGO_SECONDS,
                 allow_zero_friction: bool = False) -> OOSResult:
        ensure_not_zero_friction(self.assumptions,
                                allow=allow_zero_friction,
                                context="OOSGate.evaluate")
        split = split_temporal(samples, val_frac=val_frac,
                               oos_frac=oos_frac,
                               purge_seconds=purge_seconds,
                               embargo_seconds=embargo_seconds)
        train = compute_backtest(split.train, self.assumptions)
        val = compute_backtest(split.validation, self.assumptions)
        oos = compute_backtest(split.oos, self.assumptions)
        degradation = compute_relative_degradation(train.expectancy_r,
                                                   oos.expectancy_r)
        reasons: list[str] = []
        if oos.n == 0:
            reasons.append("OOS window empty after purge/embargo")
        if oos.expectancy_r < self.min_oos_expectancy_r:
            reasons.append(
                f"OOS expectancy {oos.expectancy_r:+.3f}R below "
                f"economic floor {self.min_oos_expectancy_r:+.3f}R")
        if degradation > self.max_degradation:
            reasons.append(
                f"degradation {degradation:.2f} exceeds cap "
                f"{self.max_degradation:.2f}")
        return OOSResult(
            playbook=playbook, passed=not reasons, train=train,
            validation=val, oos=oos, degradation=degradation,
            purged=split.purged, embargoed=split.embargoed,
            assumptions_provenance=self.assumptions.provenance,
            reasons=reasons)
