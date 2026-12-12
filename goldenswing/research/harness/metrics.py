"""Backtest metrics over TradeSamples, friction always charged.

Shape after Nexus ``research/metrics.py`` ``compute_backtest`` /
``compute_relative_degradation`` (MIT), reduced to the numbers GS
measurements already report (n, win rate, total R, PF, expectancy)
plus max drawdown in R.  Every R here is NET of the assumptions'
friction — there is no gross path in this module.
"""
from __future__ import annotations

from dataclasses import dataclass

from .samples import ExecutionAssumptions, TradeSample


@dataclass(frozen=True)
class BacktestMetrics:
    n: int
    wins: int
    win_rate: float
    total_r: float
    expectancy_r: float
    profit_factor: float
    max_drawdown_r: float
    gross_total_r: float
    friction_r: float          # total R paid to friction

    def summary(self) -> str:
        return (f"n={self.n} win={self.win_rate:.1%} "
                f"total={self.total_r:+.2f}R PF={self.profit_factor:.2f} "
                f"exp={self.expectancy_r:+.3f}R "
                f"maxDD={self.max_drawdown_r:.2f}R "
                f"(gross {self.gross_total_r:+.2f}R, "
                f"friction -{self.friction_r:.2f}R)")


def compute_backtest(samples: list[TradeSample],
                     assumptions: ExecutionAssumptions) -> BacktestMetrics:
    ordered = sorted(samples, key=lambda s: (s.decision_ts, s.sample_id))
    net = [s.r_net(assumptions) for s in ordered]
    gross = [s.r_gross for s in ordered]
    n = len(net)
    if n == 0:
        return BacktestMetrics(0, 0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    wins = sum(1 for r in net if r > 0)
    gross_win = sum(r for r in net if r > 0)
    gross_loss = abs(sum(r for r in net if r < 0))
    pf = (gross_win / gross_loss) if gross_loss > 0 else (
        float("inf") if gross_win > 0 else 0.0)
    equity = peak = max_dd = 0.0
    for r in net:
        equity += r
        peak = max(peak, equity)
        max_dd = max(max_dd, peak - equity)
    total = sum(net)
    return BacktestMetrics(
        n=n, wins=wins, win_rate=wins / n, total_r=total,
        expectancy_r=total / n, profit_factor=pf,
        max_drawdown_r=max_dd, gross_total_r=sum(gross),
        friction_r=sum(gross) - total)


def compute_relative_degradation(reference_exp: float,
                                 later_exp: float) -> float:
    """Relative expectancy drop reference -> later (Nexus shape).

    0.0 = no drop; 1.0 = expectancy fully gone; >1 = went negative.
    A non-positive reference has nothing to degrade from: returns
    0.0 when later is no worse, 1.0 when it is.
    """
    if reference_exp <= 0:
        return 0.0 if later_exp >= reference_exp else 1.0
    return (reference_exp - later_exp) / reference_exp
