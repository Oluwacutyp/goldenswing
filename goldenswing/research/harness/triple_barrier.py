"""Cost-aware purged triple-barrier labeling (López de Prado).

Ported shape: Nexus ``labeling/triple_barrier.py`` (MIT) — 3-class
labels (NO_TRADE / BUY / SELL), spread-adjusted entries (buy at ask,
sell at bid), dual-hit neutralization (a bar that hits both sides'
barriers labels NO_TRADE, never a directional guess), friction
feasibility (TP distance must exceed friction), MAE-guarded time
expiry, embargo advance after a directional label, stride after
NO_TRADE, ``is_eval_sample`` / ``is_purged`` masks.

GS idiom differences:
- pandas in/out (GS bars are pandas; Nexus used Polars).
- ATR is the repo's one ruler: Wilder ATR(14) via
  ``goldenswing.live.atr.atr_series`` when no ``atr`` column is given.
- Friction defaults to the GS export median spread ($0.24/oz), not
  Nexus's $0.35 scalp assumption; a per-bar ``spread_usd`` column
  (from the MT5 export) wins per bar, as in Nexus.
- Labels are research data only.  Nothing trains on them here and
  nothing live reads them (research/ isolation contract).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from ...live.atr import atr_series
from .samples import GS_EXPORT_MEDIAN_SPREAD_USD

LABEL_NO_TRADE = "NO_TRADE"
LABEL_BUY = "BUY"
LABEL_SELL = "SELL"


@dataclass(frozen=True)
class TripleBarrierConfig:
    take_profit_atr_mult: float = 1.5
    stop_loss_atr_mult: float = 1.0
    max_holding_bars: int = 16        # GS M15 hold convention (4h)
    friction_usd: float = GS_EXPORT_MEDIAN_SPREAD_USD
    embargo_bars: int = 3
    no_trade_stride_bars: int = 3
    max_allowed_mae_ratio: float = 0.75
    min_valid_atr: float = 0.20
    time_expiry_min_atr: float = 0.50  # net move needed at expiry

    def validate(self) -> None:
        if self.take_profit_atr_mult <= 0:
            raise ValueError("take_profit_atr_mult must be positive")
        if self.stop_loss_atr_mult <= 0:
            raise ValueError("stop_loss_atr_mult must be positive")
        if self.max_holding_bars < 1:
            raise ValueError("max_holding_bars must be >= 1")
        if self.friction_usd < 0:
            raise ValueError("friction_usd cannot be negative")
        if self.embargo_bars < 0:
            raise ValueError("embargo_bars cannot be negative")
        if self.no_trade_stride_bars < 1:
            raise ValueError("no_trade_stride_bars must be >= 1")
        if not (0.0 < self.max_allowed_mae_ratio <= 1.0):
            raise ValueError("max_allowed_mae_ratio must be in (0, 1]")
        if self.min_valid_atr < 0:
            raise ValueError("min_valid_atr cannot be negative")


@dataclass(frozen=True)
class TripleBarrierMetrics:
    total_bars: int
    evaluated_samples: int
    purged_samples: int
    buy_count: int
    sell_count: int
    no_trade_count: int
    tp_hit_count: int
    sl_hit_count: int
    time_expiry_count: int
    dual_hit_count: int
    win_rate: float
    r_expectancy: float
    profit_factor: float
    avg_holding_bars: float
    pathology_detected: bool
    pathology_reason: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    def summary(self) -> str:
        return (f"bars={self.total_bars} evaluated={self.evaluated_samples} "
                f"purged={self.purged_samples} BUY={self.buy_count} "
                f"SELL={self.sell_count} NO_TRADE={self.no_trade_count} "
                f"tp={self.tp_hit_count} sl={self.sl_hit_count} "
                f"time={self.time_expiry_count} dual={self.dual_hit_count} "
                f"win={self.win_rate:.1%} exp={self.r_expectancy:+.3f}R "
                f"PF={self.profit_factor:.2f} "
                f"avg_hold={self.avg_holding_bars:.1f} bars"
                + (f" PATHOLOGY: {self.pathology_reason}"
                   if self.pathology_detected else ""))


class TripleBarrierLabeler:
    """Labels bars by which barrier price hits first, net of friction.

    Input frame: ``open/high/low/close`` (+ optional ``atr``,
    ``spread_usd``).  Output: a copy with ``label``,
    ``is_eval_sample``, ``is_purged``, ``exit_reason``,
    ``holding_bars``, ``realized_r`` (diagnostics always on — GS
    evidence discipline: every number traceable).
    """

    def __init__(self, config: TripleBarrierConfig | None = None) -> None:
        self.config = config or TripleBarrierConfig()
        self.config.validate()

    def label_bars(self, bars: pd.DataFrame) -> pd.DataFrame:
        cfg = self.config
        for col in ("high", "low", "close"):
            if col not in bars.columns:
                raise ValueError(f"bars missing required column {col!r}")
        highs = bars["high"].to_numpy(dtype=float)
        lows = bars["low"].to_numpy(dtype=float)
        closes = bars["close"].to_numpy(dtype=float)
        atrs = (bars["atr"].to_numpy(dtype=float) if "atr" in bars.columns
                else atr_series(highs, lows, closes))
        spreads = (bars["spread_usd"].to_numpy(dtype=float)
                   if "spread_usd" in bars.columns
                   else np.full(len(bars), cfg.friction_usd))
        n = len(bars)
        labels = np.full(n, LABEL_NO_TRADE, dtype=object)
        evaluated = np.zeros(n, dtype=bool)
        purged = np.ones(n, dtype=bool)
        reasons = np.full(n, "NOT_EVALUATED", dtype=object)
        holding = np.zeros(n, dtype=int)
        realized = np.zeros(n, dtype=float)

        i = 0
        while i < n:
            atr = atrs[i]
            if not np.isfinite(atr) or atr <= cfg.min_valid_atr:
                reasons[i] = "INVALID_ATR"
                i += 1
                continue
            entry_spread = spreads[i] if np.isfinite(spreads[i]) \
                else cfg.friction_usd
            friction = max(cfg.friction_usd, entry_spread)
            half = entry_spread / 2.0
            buy_entry = closes[i] + half     # buy at ask
            sell_entry = closes[i] - half    # sell at bid
            tp_dist = atr * cfg.take_profit_atr_mult
            sl_dist = atr * cfg.stop_loss_atr_mult
            if tp_dist <= friction:
                reasons[i] = "FEASIBILITY_SKIPPED"
                i += min(cfg.no_trade_stride_bars, max(1, n - 1 - i))
                continue
            horizon = min(cfg.max_holding_bars, n - 1 - i)
            if horizon <= 0:
                break
            evaluated[i] = True
            purged[i] = False
            label, reason = LABEL_NO_TRADE, "TIME_EXPIRY_NO_TRADE"
            exit_step, r = horizon, 0.0
            for step in range(horizon):
                h, lo = highs[i + 1 + step], lows[i + 1 + step]
                step_spread = spreads[i + 1 + step]
                if not np.isfinite(step_spread):
                    step_spread = entry_spread
                buy_tp = h >= buy_entry + tp_dist
                buy_sl = lo <= buy_entry - sl_dist
                sell_tp = (lo + step_spread) <= sell_entry - tp_dist
                sell_sl = (h + step_spread) >= sell_entry + sl_dist
                if (buy_tp and sell_tp) or (buy_sl and sell_sl) \
                        or (buy_tp and buy_sl) or (sell_tp and sell_sl):
                    reason, exit_step = "DUAL_HIT_NEUTRALIZED", step + 1
                    r = -friction / sl_dist
                    break
                if buy_tp:
                    label, reason = LABEL_BUY, "BUY_TP_HIT"
                    exit_step, r = step + 1, (tp_dist - friction) / sl_dist
                    break
                if sell_tp:
                    label, reason = LABEL_SELL, "SELL_TP_HIT"
                    exit_step, r = step + 1, (tp_dist - friction) / sl_dist
                    break
                if buy_sl or sell_sl:
                    reason, exit_step = "SL_HIT", step + 1
                    r = (-sl_dist - friction) / sl_dist
                    break
            else:
                # Vertical barrier: direction only on a decisive net
                # move that never drew down past the MAE guard.
                final_close = closes[i + horizon]
                net_buy = (final_close - buy_entry) - friction
                net_sell = (sell_entry - final_close) - friction
                mae_buy = max(0.0, buy_entry - lows[i + 1:i + 1 + horizon].min())
                mae_sell = max(0.0, highs[i + 1:i + 1 + horizon].max()
                               - sell_entry)
                need = atr * cfg.time_expiry_min_atr
                if net_buy > need and mae_buy <= sl_dist * cfg.max_allowed_mae_ratio:
                    label, reason = LABEL_BUY, "TIME_EXPIRY_BUY"
                    r = net_buy / sl_dist
                elif net_sell > need and mae_sell <= sl_dist * cfg.max_allowed_mae_ratio:
                    label, reason = LABEL_SELL, "TIME_EXPIRY_SELL"
                    r = net_sell / sl_dist
                else:
                    best = max(net_buy, net_sell)
                    r = best / sl_dist if best > 0 else 0.0
            labels[i], reasons[i] = label, reason
            holding[i], realized[i] = exit_step, r
            advance = (exit_step + cfg.embargo_bars if label != LABEL_NO_TRADE
                       else cfg.no_trade_stride_bars)
            i += min(advance, max(1, n - 1 - i))

        out = bars.copy()
        out["label"] = labels
        out["is_eval_sample"] = evaluated
        out["is_purged"] = purged
        out["exit_reason"] = reasons
        out["holding_bars"] = holding
        out["realized_r"] = realized
        return out

    def compute_metrics(self, labeled: pd.DataFrame) -> TripleBarrierMetrics:
        n = len(labeled)
        ev = labeled[labeled["is_eval_sample"]]
        n_eval = len(ev)
        buy = int((ev["label"] == LABEL_BUY).sum())
        sell = int((ev["label"] == LABEL_SELL).sum())
        no_trade = int((ev["label"] == LABEL_NO_TRADE).sum())
        reasons = ev["exit_reason"]
        r = ev["realized_r"].to_numpy(dtype=float)
        wins, losses = r[r > 0], r[r < 0]
        pf = (wins.sum() / abs(losses.sum())) if len(losses) and losses.sum() \
            else (float("inf") if len(wins) else 0.0)
        pathology, why = False, ""
        if n_eval == 0:
            pathology, why = True, "zero evaluated samples"
        elif buy == 0:
            pathology, why = True, "zero BUY labels"
        elif sell == 0:
            pathology, why = True, "zero SELL labels"
        return TripleBarrierMetrics(
            total_bars=n, evaluated_samples=n_eval,
            purged_samples=int(labeled["is_purged"].sum()),
            buy_count=buy, sell_count=sell, no_trade_count=no_trade,
            tp_hit_count=int(reasons.isin(["BUY_TP_HIT", "SELL_TP_HIT"]).sum()),
            sl_hit_count=int((reasons == "SL_HIT").sum()),
            time_expiry_count=int(reasons.str.startswith("TIME_EXPIRY").sum()),
            dual_hit_count=int((reasons == "DUAL_HIT_NEUTRALIZED").sum()),
            win_rate=float(len(wins) / n_eval) if n_eval else 0.0,
            r_expectancy=float(r.mean()) if n_eval else 0.0,
            profit_factor=float(pf),
            avg_holding_bars=float(ev["holding_bars"].mean()) if n_eval else 0.0,
            pathology_detected=pathology, pathology_reason=why)
