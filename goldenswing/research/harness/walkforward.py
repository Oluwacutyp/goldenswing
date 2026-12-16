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
  degradation from in-sample is capped;
- evidence floors (bt5b): every window/fold side needs at least
  ``MIN_WINDOW_N`` samples, train AND validation expectancy must
  be positive (a non-positive reference has nothing to degrade
  from — it fails, it does not pass at degradation 0), the
  walk-forward verdict pools every fold's OOS samples and holds
  the pooled expectancy to the same 0.02R floor (an unweighted
  fold average let a small winning fold outvote a large losing
  one), and the playbook label is bound to the samples: a verdict
  stamped with a playbook the samples do not carry is refused.

This is measurement infrastructure.  Nothing here gates live trades,
demotes a playbook, or creates a shadow tier — verdicts are evidence
for a separate owner decision (research/ isolation contract).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .metrics import BacktestMetrics, compute_backtest, compute_relative_degradation
from .samples import (
    ExecutionAssumptions,
    TradeSample,
    ZeroFrictionError,
    ensure_not_zero_friction,
    exact_int,
    finite_number,
    validate_assumptions,
    validate_samples,
)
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
#: Minimum samples per window (OOS gate) / per fold side
#: (walk-forward).  Below five trades a window's expectancy is
#: one trade's opinion; both engines fail closed under it.
MIN_WINDOW_N = 5
MIN_FOLD_N = MIN_WINDOW_N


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
    pooled_oos_n: int = 0
    pooled_oos_expectancy_r: float = 0.0

    def summary(self) -> str:
        if self.insufficient_reason:
            return f"{self.playbook}: INSUFFICIENT — {self.insufficient_reason}"
        lines = [(f"{self.playbook}: walk-forward "
                 f"{'PASS' if self.passed else 'FAIL'} "
                 f"avg_val={self.avg_val_expectancy_r:+.3f}R "
                 f"avg_oos={self.avg_oos_expectancy_r:+.3f}R "
                 f"pooled_oos={self.pooled_oos_expectancy_r:+.3f}R"
                 f"(n={self.pooled_oos_n}) "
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


def _ensure_sample_friction(samples, assumptions, allow, context):
    """Bundle friction can be nonzero while a per-trade measured
    spread of 0.0 overrides it — every such sample then trades
    free and the E1 guard never sees it.  Same explicit opt-out."""
    if allow:
        return
    free = [s.sample_id for s in samples
            if s.friction_usd(assumptions) == 0.0]
    if free:
        raise ZeroFrictionError(
            f"ZERO-FRICTION samples refused in {context}: "
            f"{len(free)} sample(s) price at zero friction "
            f"(e.g. {free[0]}) via per-trade spread override; "
            "pass allow_zero_friction=True only for explicit "
            "frictionless analytics")


def _bind_playbook(samples, playbook: str, context: str) -> None:
    """The verdict's playbook label must be the samples' own:
    mixed pools and relabeled evidence are refused, never
    stamped.  An empty pool binds nothing (insufficiency is
    reported by the caller)."""
    carried = {s.playbook for s in samples}
    if carried and carried != {playbook}:
        raise ValueError(
            f"{context}: playbook label {playbook!r} does not "
            f"match the samples' playbook(s) {sorted(carried)} — "
            "a verdict is bound to the population it measured")


class WalkForwardEngine:
    def __init__(self, assumptions: ExecutionAssumptions,
                 min_pass_fraction: float = MIN_PASS_FRACTION) -> None:
        validate_assumptions(assumptions)
        self.assumptions = assumptions
        self.min_pass_fraction = self._check_fraction(min_pass_fraction)

    @staticmethod
    def _check_fraction(value) -> float:
        # The stated pass fraction is a floor, not a suggestion
        # (bt6b): tightening is legal, loosening below it —
        # by constructor or by mutating the attribute — would
        # let a minority of passing folds carry the verdict.
        v = finite_number(value)
        if v is None or not MIN_PASS_FRACTION <= v <= 1.0:
            raise ValueError(
                f"min_pass_fraction must be finite in "
                f"[{MIN_PASS_FRACTION}, 1], got {value!r} — the "
                "stated floor may be tightened, never loosened")
        return v

    def validate(self, samples: list[TradeSample], playbook: str,
                 n_splits: int = 3,
                 purge_seconds: float = DEFAULT_PURGE_SECONDS,
                 embargo_seconds: float = DEFAULT_EMBARGO_SECONDS,
                 allow_zero_friction: bool = False) -> WalkForwardResult:
        # Revalidate at use: mutated thresholds/assumptions
        # must not wave losers through.
        validate_assumptions(self.assumptions)
        self.min_pass_fraction = self._check_fraction(
            self.min_pass_fraction)
        samples = validate_samples(samples)
        if not isinstance(playbook, str) or not playbook:
            raise ValueError("playbook must be a non-empty string")
        _bind_playbook(samples, playbook, "WalkForwardEngine.validate")
        n_splits_i = exact_int(n_splits)
        if n_splits_i is None or n_splits_i < 1:
            raise ValueError(f"n_splits must be int >= 1, got {n_splits!r}")
        n_splits = n_splits_i
        ensure_not_zero_friction(self.assumptions,
                                allow=allow_zero_friction,
                                context="WalkForwardEngine.validate")
        _ensure_sample_friction(samples, self.assumptions,
                                allow_zero_friction,
                                "WalkForwardEngine.validate")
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
        pooled_oos_samples: list[TradeSample] = []
        for fold in folds:
            val = compute_backtest(fold.validation, self.assumptions)
            oos = compute_backtest(fold.oos, self.assumptions)
            pooled_oos_samples.extend(fold.oos)
            ok = (val.expectancy_r > MIN_FOLD_EXPECTANCY_R
                  and oos.expectancy_r >= MIN_FOLD_EXPECTANCY_R
                  and len(fold.train) >= MIN_FOLD_N
                  and val.n >= MIN_FOLD_N and oos.n >= MIN_FOLD_N)
            results.append(FoldResult(
                fold=fold.fold, train_n=len(fold.train), val=val, oos=oos,
                purged=fold.purged, embargoed=fold.embargoed,
                status="PASS" if ok else "FAIL"))
        avg_val = sum(f.val.expectancy_r for f in results) / len(results)
        avg_oos = sum(f.oos.expectancy_r for f in results) / len(results)
        pooled_oos = compute_backtest(pooled_oos_samples,
                                      self.assumptions)
        passes = sum(1 for f in results if f.status == "PASS")
        # Fewer folds than requested, or a fold thinned below the
        # evidence floor on any side by purge/embargo, is missing
        # evidence — it can never average into a pass.  The pooled
        # OOS expectancy (every fold's OOS trades, trade-weighted)
        # must clear the same 0.02R economic floor as the OOS
        # gate; the unweighted fold average alone let small
        # winning folds outvote large losing ones (bt5b).
        complete = (len(results) == n_splits and all(
            f.train_n >= MIN_FOLD_N and f.val.n >= MIN_FOLD_N
            and f.oos.n >= MIN_FOLD_N
            for f in results))
        passed = (complete
                  and passes / len(results) >= self.min_pass_fraction
                  and avg_oos >= MIN_ECONOMIC_OOS_EXPECTANCY_R
                  and pooled_oos.n >= MIN_FOLD_N
                  and pooled_oos.expectancy_r
                  >= MIN_ECONOMIC_OOS_EXPECTANCY_R)
        return WalkForwardResult(
            playbook=playbook, folds=results, passed=passed,
            avg_val_expectancy_r=avg_val, avg_oos_expectancy_r=avg_oos,
            degradation=compute_relative_degradation(avg_val, avg_oos),
            assumptions_provenance=self.assumptions.provenance,
            pooled_oos_n=pooled_oos.n,
            pooled_oos_expectancy_r=pooled_oos.expectancy_r)


class OOSGate:
    """Hard out-of-sample gate over one temporal split."""

    def __init__(self, assumptions: ExecutionAssumptions,
                 min_oos_expectancy_r: float =
                 MIN_ECONOMIC_OOS_EXPECTANCY_R,
                 max_degradation: float = MAX_OOS_DEGRADATION) -> None:
        validate_assumptions(assumptions)
        self.assumptions = assumptions
        self.min_oos_expectancy_r, self.max_degradation = \
            self._check_thresholds(min_oos_expectancy_r, max_degradation)

    @staticmethod
    def _check_thresholds(min_oos, max_deg) -> tuple[float, float]:
        # NaN thresholds made every comparison False, so the
        # gate passed losers.  Exact finite only.
        floor, cap = finite_number(min_oos), finite_number(max_deg)
        # Stated floors/caps may be tightened, never loosened
        # (bt6b): a negative economic floor or a degradation
        # cap of 99 waved losing OOS tails through a gate whose
        # whole purpose is refusing them — including via a
        # mutated attribute, rechecked here at use.
        if floor is None or floor < MIN_ECONOMIC_OOS_EXPECTANCY_R:
            raise ValueError(
                f"min_oos_expectancy_r must be finite and >= "
                f"the economic floor "
                f"{MIN_ECONOMIC_OOS_EXPECTANCY_R}R, got {min_oos!r}")
        if cap is None or not 0 <= cap <= MAX_OOS_DEGRADATION:
            raise ValueError(
                f"max_degradation must be finite in "
                f"[0, {MAX_OOS_DEGRADATION}], got {max_deg!r}")
        return floor, cap

    def evaluate(self, samples: list[TradeSample], playbook: str,
                 val_frac: float = 0.2, oos_frac: float = 0.2,
                 purge_seconds: float = DEFAULT_PURGE_SECONDS,
                 embargo_seconds: float = DEFAULT_EMBARGO_SECONDS,
                 allow_zero_friction: bool = False) -> OOSResult:
        validate_assumptions(self.assumptions)
        self.min_oos_expectancy_r, self.max_degradation = \
            self._check_thresholds(self.min_oos_expectancy_r,
                                   self.max_degradation)
        samples = validate_samples(samples)
        if not isinstance(playbook, str) or not playbook:
            raise ValueError("playbook must be a non-empty string")
        _bind_playbook(samples, playbook, "OOSGate.evaluate")
        ensure_not_zero_friction(self.assumptions,
                                allow=allow_zero_friction,
                                context="OOSGate.evaluate")
        _ensure_sample_friction(samples, self.assumptions,
                                allow_zero_friction,
                                "OOSGate.evaluate")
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
        for name, window in (("train", train), ("validation", val),
                             ("OOS", oos)):
            if window.n < MIN_WINDOW_N:
                reasons.append(
                    f"{name} window n={window.n} below evidence "
                    f"floor {MIN_WINDOW_N} after purge/embargo")
        # A non-positive train reference has nothing to degrade
        # from: it fails outright (degradation reads 1.0, never
        # the old 0.0 that waved losing in-sample books through
        # on a lucky OOS tail).  Validation must earn too.
        if train.expectancy_r <= 0:
            reasons.append(
                f"train expectancy {train.expectancy_r:+.3f}R not "
                "positive — no in-sample edge to validate")
        if val.expectancy_r <= 0:
            reasons.append(
                f"validation expectancy {val.expectancy_r:+.3f}R "
                "not positive")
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
