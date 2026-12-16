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
from .samples import GS_EXPORT_MEDIAN_SPREAD_USD, exact_int, finite_number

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

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        # Exact types: NaN/inf/str/bool config minted labels
        # (every NaN comparison False = feasible).
        for name in ("take_profit_atr_mult", "stop_loss_atr_mult"):
            v = finite_number(getattr(self, name))
            if v is None or v <= 0:
                raise ValueError(f"{name} must be finite and positive")
        for name, lo in (("max_holding_bars", 1), ("embargo_bars", 0),
                         ("no_trade_stride_bars", 1)):
            v = exact_int(getattr(self, name))
            if v is None or v < lo:
                raise ValueError(f"{name} must be an int >= {lo}")
        friction = finite_number(self.friction_usd)
        if friction is None or friction < 0:
            raise ValueError("friction_usd must be finite and >= 0")
        mae = finite_number(self.max_allowed_mae_ratio)
        if mae is None or not (0.0 < mae <= 1.0):
            raise ValueError("max_allowed_mae_ratio must be in (0, 1]")
        for name in ("min_valid_atr", "time_expiry_min_atr"):
            v = finite_number(getattr(self, name))
            if v is None or v < 0:
                raise ValueError(f"{name} must be finite and >= 0")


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
    profit_factor: float | None  # None = no losses
    avg_holding_bars: float
    pathology_detected: bool
    pathology_reason: str = ""

    def __post_init__(self) -> None:
        for name in ("total_bars", "evaluated_samples",
                     "purged_samples", "buy_count", "sell_count",
                     "no_trade_count", "tp_hit_count", "sl_hit_count",
                     "time_expiry_count", "dual_hit_count"):
            v = exact_int(getattr(self, name))
            if v is None or v < 0:
                raise ValueError(f"metrics {name} corrupt")
        for name in ("win_rate", "r_expectancy", "avg_holding_bars"):
            if finite_number(getattr(self, name)) is None:
                raise ValueError(f"metrics {name} not finite exact")
        if not 0.0 <= float(self.win_rate) <= 1.0 \
                or float(self.avg_holding_bars) < 0:
            raise ValueError("metrics win_rate/avg_holding corrupt")
        if self.profit_factor is not None:
            pf = finite_number(self.profit_factor)
            if pf is None or pf < 0:
                raise ValueError("profit_factor finite >= 0 or None")
        if not isinstance(self.pathology_detected, bool) \
                or not isinstance(self.pathology_reason, str):
            raise ValueError("metrics pathology fields corrupt")  # noqa: TRY004 - domain validation

    def to_dict(self) -> dict:
        return asdict(self)

    def summary(self) -> str:
        return (f"bars={self.total_bars} evaluated={self.evaluated_samples} "
                f"purged={self.purged_samples} BUY={self.buy_count} "
                f"SELL={self.sell_count} NO_TRADE={self.no_trade_count} "
                f"tp={self.tp_hit_count} sl={self.sl_hit_count} "
                f"time={self.time_expiry_count} dual={self.dual_hit_count} "
                f"win={self.win_rate:.1%} exp={self.r_expectancy:+.3f}R "
                f"PF={'n/a' if self.profit_factor is None else format(float(self.profit_factor), '.2f')} "
                f"avg_hold={self.avg_holding_bars:.1f} bars"
                + (f" PATHOLOGY: {self.pathology_reason}"
                   if self.pathology_detected else ""))


def _numeric_column(bars: pd.DataFrame, col: str) -> np.ndarray:
    series = bars[col]
    if series.dtype == bool \
            or pd.api.types.is_complex_dtype(series.dtype) \
            or not pd.api.types.is_numeric_dtype(series):
        raise ValueError(f"bars column {col!r} must be numeric, "
                         f"got dtype {series.dtype}")
    return series.to_numpy(dtype=float)


def _validate_bars(bars) -> None:
    if not isinstance(bars, pd.DataFrame):
        raise ValueError("bars must be a DataFrame")  # noqa: TRY004 - domain validation
    if bars.columns.duplicated().any():
        raise ValueError("bars has duplicate columns")
    for col in ("high", "low", "close"):
        if col not in bars.columns:
            raise ValueError(f"bars missing required column {col!r}")
    highs = _numeric_column(bars, "high")
    lows = _numeric_column(bars, "low")
    closes = _numeric_column(bars, "close")
    for name, arr in (("high", highs), ("low", lows),
                      ("close", closes)):
        if not np.all(np.isfinite(arr)) or np.any(arr <= 0):
            raise ValueError(
                f"bars {name} must be finite positive prices")
    if np.any(highs < lows):
        raise ValueError("bars high < low")
    # Row order IS time order for labeling: an unsorted or
    # duplicated index labels the future as the past.  The
    # index IS the chronology claim whatever its dtype (bt6b,
    # same rule as forecast walk-forward): only a strictly
    # increasing datetime or finite numeric index is a time
    # order this labeler will trust — a reversed numeric or
    # lexical string index states no honest order.
    idx = bars.index
    if isinstance(idx, pd.DatetimeIndex):
        if idx.hasnans or not idx.is_monotonic_increasing \
                or idx.has_duplicates:
            raise ValueError(
                "bars time index must be strictly increasing")
    elif pd.api.types.is_numeric_dtype(idx.dtype) \
            and not pd.api.types.is_bool_dtype(idx.dtype) \
            and not pd.api.types.is_complex_dtype(idx.dtype):
        vals = idx.to_numpy(dtype=float)
        if not np.all(np.isfinite(vals)) or (
                len(vals) > 1 and not np.all(np.diff(vals) > 0)):
            raise ValueError(
                "bars numeric index must be finite and strictly "
                "increasing (reversed/shuffled rows label the "
                "future as the past)")
    else:
        raise ValueError(
            f"bars index dtype {idx.dtype} states no verifiable "
            "chronology — datetime or strictly increasing "
            "numeric index required")
    # A close/open outside [low, high] is a corrupt bar; it
    # minted SELL labels from a close 10x above the high.
    if np.any(closes < lows) or np.any(closes > highs):
        raise ValueError("bars close outside [low, high]")
    if "open" in bars.columns:
        opens = _numeric_column(bars, "open")
        if not np.all(np.isfinite(opens)) or np.any(opens <= 0) \
                or np.any(opens < lows) or np.any(opens > highs):
            raise ValueError("bars open outside [low, high]")
    if "atr" in bars.columns:
        atrs = _numeric_column(bars, "atr")
        if np.any(np.isinf(atrs)):
            raise ValueError("bars atr contains inf")
    if "spread_usd" in bars.columns:
        spreads = _numeric_column(bars, "spread_usd")
        # Negative spread inverted ask/bid entries; inf/NaN
        # spread is corrupt, never a silent fallback.
        if not np.all(np.isfinite(spreads)) or np.any(spreads < 0):
            raise ValueError(
                "bars spread_usd must be finite and >= 0")


class TripleBarrierLabeler:
    """Labels bars by which barrier price hits first, net of friction.

    Input frame: ``open/high/low/close`` (+ optional ``atr``,
    ``spread_usd``).  Output: a copy with ``label``,
    ``is_eval_sample``, ``is_purged``, ``exit_reason``,
    ``holding_bars``, ``realized_r`` (diagnostics always on — GS
    evidence discipline: every number traceable).
    """

    def __init__(self, config: TripleBarrierConfig | None = None) -> None:
        # Exact type: a subclass overriding validate() can
        # mint labels from a NaN/negative config (bt6b).
        if config is not None \
                and type(config) is not TripleBarrierConfig:
            raise ValueError(
                f"config must be TripleBarrierConfig, got "
                f"{type(config).__name__}")
        self.config = config if config is not None \
            else TripleBarrierConfig()
        self.config.validate()

    def label_bars(self, bars: pd.DataFrame) -> pd.DataFrame:
        if type(self.config) is not TripleBarrierConfig:
            raise ValueError(
                "config must be TripleBarrierConfig, got "
                f"{type(self.config).__name__}")
        self.config.validate()
        _validate_bars(bars)
        cfg = self.config
        highs = _numeric_column(bars, "high")
        lows = _numeric_column(bars, "low")
        closes = _numeric_column(bars, "close")
        atrs = (_numeric_column(bars, "atr") if "atr" in bars.columns
                else atr_series(highs, lows, closes))
        spreads = (_numeric_column(bars, "spread_usd")
                   if "spread_usd" in bars.columns
                   else np.full(len(bars), float(cfg.friction_usd)))
        n = len(bars)
        labels = np.full(n, LABEL_NO_TRADE, dtype=object)
        evaluated = np.zeros(n, dtype=bool)
        purged = np.ones(n, dtype=bool)
        reasons = np.full(n, "NOT_EVALUATED", dtype=object)
        holding = np.zeros(n, dtype=int)
        realized = np.zeros(n, dtype=float)

        i = 0
        while i < n:
            if i + cfg.max_holding_bars > n - 1:
                # Truncated horizon: the full holding window is
                # not in the data, so no label here is evaluated
                # — a time-expiry/NO_TRADE read off a partial
                # window (or a barrier hit that only looks final
                # because the tape ends) is censored evidence
                # dressed as an outcome (bt5b).  Every later bar
                # is truncated too.
                reasons[i] = "TRUNCATED_HORIZON"
                break
            atr = atrs[i]
            if not np.isfinite(atr) or atr <= cfg.min_valid_atr:
                reasons[i] = "INVALID_ATR"
                i += 1
                continue
            entry_spread = float(spreads[i])
            friction = max(float(cfg.friction_usd), entry_spread)
            half = entry_spread / 2.0
            buy_entry = closes[i] + half     # buy at ask
            sell_entry = closes[i] - half    # sell at bid
            tp_dist = atr * cfg.take_profit_atr_mult
            sl_dist = atr * cfg.stop_loss_atr_mult
            if not (np.isfinite(tp_dist) and np.isfinite(sl_dist)
                    and np.isfinite(buy_entry)
                    and np.isfinite(sell_entry)):
                reasons[i] = "INVALID_ATR"
                i += 1
                continue
            if tp_dist <= friction:
                reasons[i] = "FEASIBILITY_SKIPPED"
                i += min(cfg.no_trade_stride_bars, max(1, n - 1 - i))
                continue
            horizon = cfg.max_holding_bars
            evaluated[i] = True
            purged[i] = False
            label, reason = LABEL_NO_TRADE, "TIME_EXPIRY_NO_TRADE"
            exit_step, r = horizon, 0.0
            for step in range(horizon):
                h, lo = highs[i + 1 + step], lows[i + 1 + step]
                step_spread = float(spreads[i + 1 + step])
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
                    # NO_TRADE realized R is 0, never the
                    # hindsight best direction's profit.
                    r = 0.0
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
        """Metrics over a labeled frame.  Corrupt/forged values
        (inf/NaN realized_r, junk labels, bool masks forged as
        ints) read as PATHOLOGY with finite metrics — never a
        clean bill, never inf PF, never NO_TRADE wins."""
        if not isinstance(labeled, pd.DataFrame):
            raise ValueError("labeled must be a DataFrame")  # noqa: TRY004 - domain validation
        if labeled.columns.duplicated().any():
            raise ValueError("labeled has duplicate columns")
        for col in ("label", "is_eval_sample", "is_purged",
                    "exit_reason", "holding_bars", "realized_r"):
            if col not in labeled.columns:
                raise ValueError(f"labeled missing column {col!r}")
        n = len(labeled)
        corrupt: list[str] = []
        for col in ("is_eval_sample", "is_purged"):
            if labeled[col].dtype != bool:
                corrupt.append(f"{col} is not a bool mask")
        labels = labeled["label"].tolist()
        if not all(isinstance(v, str)
                   and v in (LABEL_BUY, LABEL_SELL, LABEL_NO_TRADE)
                   for v in labels):
            corrupt.append("label outside BUY/SELL/NO_TRADE")
        reasons_all = labeled["exit_reason"].tolist()
        if not all(isinstance(v, str) and v for v in reasons_all):
            corrupt.append("exit_reason corrupt")
        r_all = labeled["realized_r"]
        if r_all.dtype == bool \
                or not pd.api.types.is_numeric_dtype(r_all) \
                or not np.all(np.isfinite(
                    r_all.to_numpy(dtype=float))):
            corrupt.append("realized_r not finite numeric")
        holding_all = labeled["holding_bars"]
        if holding_all.dtype == bool \
                or not pd.api.types.is_numeric_dtype(holding_all) \
                or not np.all(np.isfinite(
                    holding_all.to_numpy(dtype=float))) \
                or np.any(holding_all.to_numpy(dtype=float) < 0) \
                or np.any(holding_all.to_numpy(dtype=float)
                          != np.floor(
                              holding_all.to_numpy(dtype=float))):
            corrupt.append("holding_bars corrupt")
        # Forged-frame consistency: a row cannot be both an
        # evaluated sample and purged, evaluated rows cannot
        # carry a not-evaluated reason, and a directional label
        # needs a holding period.
        ev_mask = labeled["is_eval_sample"].tolist() \
            if labeled["is_eval_sample"].dtype == bool else []
        pu_mask = labeled["is_purged"].tolist() \
            if labeled["is_purged"].dtype == bool else []
        hold_list = labeled["holding_bars"].tolist()
        # Label/reason/R consistency (bt6b): the labeler can
        # only mint the combinations below.  A BUY stopped out,
        # a NO_TRADE carrying hindsight profit, an invented
        # exit reason, or a row neither evaluated nor purged
        # is a forged frame — its expectancy is not evidence.
        r_list = labeled["realized_r"].tolist()
        directional_reasons = {
            LABEL_BUY: {"BUY_TP_HIT", "TIME_EXPIRY_BUY"},
            LABEL_SELL: {"SELL_TP_HIT", "TIME_EXPIRY_SELL"}}
        no_trade_reasons = {"DUAL_HIT_NEUTRALIZED", "SL_HIT",
                            "TIME_EXPIRY_NO_TRADE"}
        unevaluated_reasons = {"NOT_EVALUATED", "INVALID_ATR",
                               "FEASIBILITY_SKIPPED",
                               "TRUNCATED_HORIZON"}
        for j in range(n):
            if ev_mask and pu_mask and ev_mask[j] == pu_mask[j]:
                corrupt.append(
                    "row not exactly one of evaluated/purged")
                break
            if labels[j] in (LABEL_BUY, LABEL_SELL) and (
                    not ev_mask or not ev_mask[j]
                    or hold_list[j] == 0):
                corrupt.append(
                    "directional label without evaluated holding")
                break
            if not ev_mask:
                continue
            reason, r_val = reasons_all[j], r_list[j]
            if ev_mask[j]:
                if hold_list[j] == 0:
                    corrupt.append("evaluated row with no holding")
                    break
                if labels[j] in directional_reasons:
                    if reason not in directional_reasons[labels[j]] \
                            or not (isinstance(r_val, (int, float))
                                    and r_val > 0):
                        corrupt.append(
                            "directional label/reason/R "
                            "inconsistent")
                        break
                elif reason not in no_trade_reasons or not (
                        isinstance(r_val, (int, float))
                        and r_val <= 0) or (
                        reason == "TIME_EXPIRY_NO_TRADE"
                        and r_val != 0):
                    corrupt.append(
                        "NO_TRADE label/reason/R inconsistent")
                    break
            elif labels[j] != LABEL_NO_TRADE \
                    or reason not in unevaluated_reasons \
                    or hold_list[j] != 0 or r_val != 0:
                corrupt.append("unevaluated row carries a label/"
                               "outcome")
                break
        if corrupt:
            return TripleBarrierMetrics(
                total_bars=n, evaluated_samples=0, purged_samples=0,
                buy_count=0, sell_count=0, no_trade_count=0,
                tp_hit_count=0, sl_hit_count=0, time_expiry_count=0,
                dual_hit_count=0, win_rate=0.0, r_expectancy=0.0,
                profit_factor=None, avg_holding_bars=0.0,
                pathology_detected=True,
                pathology_reason="corrupt labeled frame: "
                + "; ".join(corrupt))
        ev = labeled[labeled["is_eval_sample"]]
        n_eval = len(ev)
        buy = int((ev["label"] == LABEL_BUY).sum())
        sell = int((ev["label"] == LABEL_SELL).sum())
        no_trade = int((ev["label"] == LABEL_NO_TRADE).sum())
        reasons = ev["exit_reason"]
        r = ev["realized_r"].to_numpy(dtype=float)
        directional = ev["label"].isin([LABEL_BUY, LABEL_SELL]) \
            .to_numpy()
        # Wins are directional only: a NO_TRADE row's R (cost
        # or forged profit) is never a win.
        wins = r[directional & (r > 0)]
        losses = r[r < 0]
        pf = (float(wins.sum()) / abs(float(losses.sum()))) \
            if len(losses) and losses.sum() else None
        if pf is not None and not np.isfinite(pf):
            pf = None
        pathology, why = False, ""
        if n_eval == 0:
            pathology, why = True, "zero evaluated samples"
        elif buy == 0:
            pathology, why = True, "zero BUY labels"
        elif sell == 0:
            pathology, why = True, "zero SELL labels"
        expectancy = float(r.mean()) if n_eval else 0.0
        if not np.isfinite(expectancy):
            pathology, why = True, "r expectancy not finite"
            expectancy = 0.0
        n_dir = int(directional.sum())
        return TripleBarrierMetrics(
            total_bars=n, evaluated_samples=n_eval,
            purged_samples=int(labeled["is_purged"].sum()),
            buy_count=buy, sell_count=sell, no_trade_count=no_trade,
            tp_hit_count=int(reasons.isin(
                ["BUY_TP_HIT", "SELL_TP_HIT"]).sum()),
            sl_hit_count=int((reasons == "SL_HIT").sum()),
            time_expiry_count=int(
                reasons.str.startswith("TIME_EXPIRY").sum()),
            dual_hit_count=int((reasons == "DUAL_HIT_NEUTRALIZED").sum()),
            win_rate=float(len(wins) / n_dir) if n_dir else 0.0,
            r_expectancy=expectancy,
            profit_factor=pf,
            avg_holding_bars=(float(ev["holding_bars"].mean())
                              if n_eval and np.isfinite(
                                  float(ev["holding_bars"].mean()))
                              else 0.0),
            pathology_detected=pathology, pathology_reason=why)
