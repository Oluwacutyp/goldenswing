"""Backtest metrics over TradeSamples, friction always charged.

Shape after Nexus ``research/metrics.py`` ``compute_backtest`` /
``compute_relative_degradation`` (MIT), reduced to the numbers GS
measurements already report (n, win rate, total R, PF, expectancy)
plus max drawdown in R.  Every R here is NET of the assumptions'
friction — there is no gross path in this module.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from .samples import (
    ExecutionAssumptions,
    TradeSample,
    exact_int,
    finite_number,
    validate_assumptions,
    validate_samples,
)


@dataclass(frozen=True)
class BacktestMetrics:
    n: int
    wins: int
    win_rate: float
    total_r: float
    expectancy_r: float
    profit_factor: float | None  # None = no losses (undefined)
    max_drawdown_r: float
    gross_total_r: float
    friction_r: float          # total R paid to friction

    def __post_init__(self) -> None:
        n, wins = exact_int(self.n), exact_int(self.wins)
        if n is None or wins is None or n < 0 or not 0 <= wins <= n:
            raise ValueError("metrics counts corrupt")
        for name in ("win_rate", "total_r", "expectancy_r",
                     "max_drawdown_r", "gross_total_r", "friction_r"):
            if finite_number(getattr(self, name)) is None:
                raise ValueError(f"metrics {name} is not finite exact")
        if not 0.0 <= float(self.win_rate) <= 1.0 \
                or float(self.max_drawdown_r) < 0 \
                or float(self.friction_r) < 0:
            raise ValueError("metrics rates/drawdown/friction corrupt")
        if self.profit_factor is not None:
            pf = finite_number(self.profit_factor)
            if pf is None or pf < 0:
                raise ValueError("profit_factor must be finite >= 0 or None")
        # Cross-consistency: a hand-forged bundle (wins=10,
        # win_rate=0, expectancy=+99R on total=-5R) must not
        # read as a measured result anywhere it is summarized.
        def _close(a, b):
            return abs(float(a) - float(b)) <= 1e-9 * max(
                1.0, abs(float(a)), abs(float(b)))
        # Plain values only: a lying float/int subclass renders
        # its __float__/__format__ claim, not its stored value.
        for name in ("n", "wins", "win_rate", "total_r",
                     "expectancy_r", "max_drawdown_r",
                     "gross_total_r", "friction_r",
                     "profit_factor"):
            v = getattr(self, name)
            if v is not None and type(v) not in (int, float) \
                    and type(v).__module__ != "numpy":
                raise ValueError(f"metrics {name} is not plain")
        total = float(self.total_r)
        dd = float(self.max_drawdown_r)
        tol = 1e-9 * max(1.0, abs(total), dd)
        if n == 0:
            if wins or float(self.win_rate) or total \
                    or float(self.expectancy_r) or dd \
                    or float(self.gross_total_r) \
                    or float(self.friction_r) \
                    or self.profit_factor is not None:
                raise ValueError("metrics n=0 but non-zero results")
        else:
            if not _close(self.win_rate, wins / n) \
                    or not _close(self.expectancy_r, total / n) \
                    or not _close(total,
                                  float(self.gross_total_r)
                                  - float(self.friction_r)):
                raise ValueError("metrics internally inconsistent")
            # PF/drawdown geometry (bt9b): PF sign is total's
            # sign, PF None means no negative trade (so no
            # drawdown and a positive total unless all zero),
            # DD >= -total and DD <= gross loss.
            pf = self.profit_factor
            if abs(total) > n * 1e6 or dd > n * 1e6:
                raise ValueError("metrics magnitude forged")
            if dd < max(0.0, -total) - tol:
                raise ValueError("metrics drawdown forged")
            if wins == n:
                if pf is not None or total <= n * 1e-9 or dd > tol:
                    raise ValueError("metrics all-win geometry forged")
            elif wins == 0:
                if total > tol or abs(dd + total) > tol or (
                        pf is not None and float(pf) != 0.0) or (
                        pf is None and total != 0.0):
                    raise ValueError("metrics no-win geometry forged")
            elif pf is None:
                if total <= 0 or dd > tol:
                    raise ValueError(
                        "profit_factor None but losing trades")
            else:
                pf_f = float(pf)
                if pf_f == 0.0 or (pf_f < 1.0 and total >= 0) \
                        or (pf_f > 1.0 and total <= 0) \
                        or (pf_f == 1.0 and total != 0):
                    raise ValueError(
                        "profit_factor disagrees with total_r")
                if pf_f != 1.0 and dd > abs(total) / abs(
                        pf_f - 1.0) + tol:
                    raise ValueError("metrics drawdown forged")
                # DD >= largest loss >= gross_loss/negatives
                # (bt10b): PF2/+5R beside DD 0 is forged.
                neg = n - wins
                if pf_f != 1.0 and neg > 0 and dd < abs(total) / \
                        abs(pf_f - 1.0) / neg - tol:
                    raise ValueError("metrics drawdown forged")

    def summary(self) -> str:
        # Revalidate at render: a frozen bundle mutated via
        # object.__setattr__ must not print forged metrics.
        self.__post_init__()
        pf = "n/a" if self.profit_factor is None \
            else f"{float(self.profit_factor):.2f}"
        return (f"n={int(self.n)} win={float(self.win_rate):.1%} "
                f"total={float(self.total_r):+.2f}R PF={pf} "
                f"exp={float(self.expectancy_r):+.3f}R "
                f"maxDD={float(self.max_drawdown_r):.2f}R "
                f"(gross {float(self.gross_total_r):+.2f}R, "
                f"friction -{float(self.friction_r):.2f}R)")


def compute_backtest(samples: list[TradeSample],
                     assumptions: ExecutionAssumptions) -> BacktestMetrics:
    samples = validate_samples(samples)
    validate_assumptions(assumptions)
    # Equity realizes at exit: drawdown follows outcome order,
    # not decision order (bt9b).
    ordered = sorted(samples, key=lambda s: (
        s.outcome_ts, s.decision_ts, s.sample_id))
    net = [s.r_net(assumptions) for s in ordered]
    gross = [float(s.r_gross) for s in ordered]
    n = len(net)
    if n == 0:
        return BacktestMetrics(0, 0, 0.0, 0.0, 0.0, None, 0.0, 0.0, 0.0)
    wins = sum(1 for r in net if r > 1e-9)
    gross_win = math.fsum(r for r in net if r > 0)
    gross_loss = abs(math.fsum(r for r in net if r < 0))
    # No losses: PF is undefined/absent, never inf.
    pf = (gross_win / gross_loss) if gross_loss > 0 else None
    equity = peak = max_dd = 0.0
    for r in net:
        equity += r
        peak = max(peak, equity)
        max_dd = max(max_dd, peak - equity)
    total, gross_total = math.fsum(net), math.fsum(gross)
    friction = gross_total - total
    values = (total, gross_total, friction, max_dd, gross_win,
              gross_loss)
    if not all(math.isfinite(v) for v in values) \
            or (pf is not None and not math.isfinite(pf)) \
            or friction < 0:
        raise ValueError(
            "backtest metrics overflowed to non-finite — refusing "
            "to report inf/NaN totals")
    return BacktestMetrics(
        n=n, wins=wins, win_rate=wins / n, total_r=total,
        expectancy_r=total / n, profit_factor=pf,
        max_drawdown_r=max_dd, gross_total_r=gross_total,
        friction_r=friction)


def compute_relative_degradation(reference_exp: float,
                                 later_exp: float) -> float:
    """Relative expectancy drop reference -> later (Nexus shape).

    0.0 = no drop; 1.0 = expectancy fully gone; >1 = went negative.
    A non-positive reference has nothing to degrade from: returns
    1.0 (fully degraded / no edge), never 0.0 — the old shape
    read a losing reference with a lucky tail as zero
    degradation and the OOS gate passed it (bt5b).  Callers gate
    on the reference itself being positive.
    """
    ref, later = finite_number(reference_exp), finite_number(later_exp)
    if ref is None or later is None \
            or abs(ref) > 1e6 or abs(later) > 1e6:
        # Expectancy magnitude bound (the metrics/sample cap):
        # a forged 1e308 later beside an epsilon reference
        # short-circuited to 1.0 without ever being read
        # (battery59).
        raise ValueError(
            f"degradation inputs must be finite exact, got "
            f"{reference_exp!r} -> {later_exp!r}")
    if ref <= 1e-6:
        # Epsilon reference expectancy is no measured edge:
        # (1e-15 -> 1.0) minted degradation -1e15 and passed
        # the OOS gate as improvement (bt10b).
        return 1.0
    out = (ref - later) / ref
    if not math.isfinite(out):
        raise ValueError("degradation overflowed to non-finite")
    return out
