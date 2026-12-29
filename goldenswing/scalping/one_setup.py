"""One-setup scalping department: bias first, 1m break, proof.

Native GoldenSwing department built from a benchmark Stephanie fed
the team (a scalping tutorial she corrected Merlin on: the method
is 5-minute based: 5m direction/bias + support/resistance zone
with rejection wicks decides buy-only or sell-only, then the
1-minute structure breakout aligned with that bias is the trigger
(buy: HH/HL breaking prior highs/resistance; sell: trendline +
support break through lows; three confirmations = 5m bias +
trendline + support/resistance). Wait for the break, no early
entry. Targets in the video are zone-discretionary ~1:3-1:5 buy,
~1:4 sell, breakeven at the prior zone, retest = second-entry
continuation. Candle-close requirement, minimum break distance,
sizing and session rules are NOT fixed in the video: the values
below are GoldenSwing's own, defined and tested here, not
attributed to him. Later videos from the same channel add:
break-retest entries, prop-firm drawdown sizing/daily lockout,
minimum ~1:2.5-1:3 R, optional Fib 0.5-0.618 confluence,
predefined TP/SL (no fear-cut), one setup, fixed-% risk, daily
caps, journal, A+ setups only, cooldown. Marketing claims are
unverified and nothing here repeats them. No liquidity-sweep/FVG
rule is attributed to him (a channel report claiming that
conflicts with the timestamp recheck).
Benchmark credit lives in README/docs only; nothing here copies the
presenter's funnel, claims, or branding, and no profit is claimed.

Pipeline, in order, never reordered:
  1. 5m bias (EMA stack + swing structure) + S/R zone rejection
     wicks -> buy-only or sell-only.
  2. 1m structure-breakout trigger aligned with bias; three
     confirmations (5m bias + trendline + S/R break).
  3. Checklist: displacement, overextension, spread, slippage,
     session, volatility, stop geometry -> entry / invalidation /
     target / R.
  4. Psychology guardrails as enforceable state: max trades/day,
     daily loss lockout, revenge-trade cooldown, loss-streak pause.
  5. Replay/backtest simulator, candle-by-candle, no lookahead,
     pessimistic same-bar fills, costs charged, proof stats
     (sample, winrate, avg R, total R, max drawdown in R).
  6. Scanner: alert only when bias + break + filters all align.

This department has NO order path. ``live_allowed`` is False and
stays False; the forecast gate state is untouched. Output is a
plan/alert/replay record for the desk to weigh, never a fill.
"""
from __future__ import annotations

import bisect
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Iterable, Mapping, Optional, Sequence

live_allowed = False


@dataclass(frozen=True)
class Bar:
    time: datetime
    open: float
    high: float
    low: float
    close: float

    def __post_init__(self):
        for v in (self.open, self.high, self.low, self.close):
            if not math.isfinite(v) or v <= 0:
                raise ValueError("bar prices must be finite and positive")
        if self.high < max(self.open, self.close) or \
                self.low > min(self.open, self.close) or \
                self.high < self.low:
            raise ValueError("bar geometry impossible")

    @property
    def range(self) -> float:
        return self.high - self.low

    @property
    def body(self) -> float:
        return abs(self.close - self.open)


@dataclass(frozen=True)
class ScalpConfig:
    bias_timeframe_minutes: int = 5    # direction/zone clock
    trigger_timeframe_minutes: int = 1  # structure-break clock
    min_break_atr: float = 0.05        # ours: min close beyond level
    require_candle_close: bool = True  # ours
    min_confirmations: int = 3         # A+ only: bias+trendline+S/R
    use_fib_confluence: bool = False   # optional, off by default
    risk_pct: float = 0.5              # fixed-% risk (ours/prop)
    prop_max_daily_drawdown_pct: float = 2.0
    ema_fast: int = 9
    ema_slow: int = 21
    swing_lookback: int = 10
    min_displacement: float = 0.5      # body / range of trigger bar
    max_extension_atr: float = 1.5     # close beyond level, in ATR
    atr_period: int = 14
    stop_buffer_atr: float = 0.1
    target_r: float = 3.0  # min ~1:2.5-1:3, zone 1:3-1:5
    min_risk_atr: float = 0.2
    max_risk_atr: float = 2.0
    max_spread_frac_risk: float = 0.15
    max_slippage_frac_risk: float = 0.10
    session_hours_utc: tuple = tuple(range(7, 21))  # London+NY
    max_hold_bars: int = 30


def _ema(values: Sequence[float], period: int) -> Optional[float]:
    if len(values) < period or period < 1:
        return None
    k = 2.0 / (period + 1)
    out = sum(values[:period]) / period
    for v in values[period:]:
        out = v * k + out * (1 - k)
    return out


def _atr(bars: Sequence[Bar], period: int) -> Optional[float]:
    if len(bars) < period + 1:
        return None
    trs = []
    for prev, cur in zip(bars[-period - 1:-1], bars[-period:]):
        trs.append(max(cur.high - cur.low,
                       abs(cur.high - prev.close),
                       abs(cur.low - prev.close)))
    return sum(trs) / len(trs)


def higher_timeframe_bias(bars: Sequence[Bar],
                          cfg: ScalpConfig = ScalpConfig()) -> str:
    """'long' | 'short' | 'neutral'. Direction is decided here,
    before any 1-minute trigger is even looked at."""
    closes = [b.close for b in bars]
    fast, slow = _ema(closes, cfg.ema_fast), _ema(closes, cfg.ema_slow)
    if fast is None or slow is None or len(bars) < cfg.swing_lookback + 2:
        return "neutral"
    recent = bars[-cfg.swing_lookback:]
    prior = bars[-2 * cfg.swing_lookback:-cfg.swing_lookback] or recent
    hh = max(b.high for b in recent) > max(b.high for b in prior)
    hl = min(b.low for b in recent) > min(b.low for b in prior)
    lh = max(b.high for b in recent) < max(b.high for b in prior)
    ll = min(b.low for b in recent) < min(b.low for b in prior)
    if fast > slow and closes[-1] > slow and (hh or hl):
        return "long"
    if fast < slow and closes[-1] < slow and (lh or ll):
        return "short"
    return "neutral"


@dataclass(frozen=True)
class Plan:
    direction: str            # long | short
    entry: float
    invalidation: float
    target: float
    risk: float
    reward_r: float
    broken_level: float
    checklist: tuple          # ((name, passed, detail), ...)
    confirmations: int = 0
    breakeven_level: float = 0.0   # prior zone / broken level
    retest_entry: float = 0.0      # break-retest second entry
    live_allowed: bool = False

    @property
    def ok(self) -> bool:
        return all(p for _, p, _ in self.checklist)


def zone_rejection(bias_bars: Sequence[Bar], bias: str) -> tuple:
    """5m support/resistance zone + rejection wicks.
    Returns (zone_level, rejection_count). Long: support zone =
    lowest lows cluster, rejection = long lower wicks closing back
    up. Short mirrored at resistance."""
    if len(bias_bars) < 10:
        return (0.0, 0)
    recent = bias_bars[-20:]
    if bias == "long":
        rejects = [b for b in recent
                   if (min(b.open, b.close) - b.low) > 0.5 * b.range
                   and b.close > b.open]
        zone = min((b.low for b in rejects),
                   default=min(b.low for b in recent))
        count = len(rejects)
    else:
        rejects = [b for b in recent
                   if (b.high - max(b.open, b.close)) > 0.5 * b.range
                   and b.close < b.open]
        zone = max((b.high for b in rejects),
                   default=max(b.high for b in recent))
        count = len(rejects)
    return (zone, count)


def _trendline_ok(bars: Sequence[Bar], bias: str) -> bool:
    """Rising swing lows (long) / falling swing highs (sell)."""
    if len(bars) < 12:
        return False
    half = len(bars) // 2
    if bias == "long":
        return min(b.low for b in bars[half:]) > \
            min(b.low for b in bars[:half])
    return max(b.high for b in bars[half:]) < \
        max(b.high for b in bars[:half])


def _fib_ok(bias_bars: Sequence[Bar], bias: str, entry: float) -> bool:
    """Optional Fib 0.5-0.618 retracement confluence (off default)."""
    recent = bias_bars[-30:]
    hi, lo = max(b.high for b in recent), min(b.low for b in recent)
    if hi <= lo:
        return False
    if bias == "long":
        zone_lo, zone_hi = hi - 0.618 * (hi - lo), hi - 0.5 * (hi - lo)
    else:
        zone_lo, zone_hi = lo + 0.5 * (hi - lo), lo + 0.618 * (hi - lo)
    return zone_lo <= entry <= zone_hi


def position_size(balance: float, risk_distance: float,
                  cfg: ScalpConfig = ScalpConfig(),
                  daily_drawdown_used_pct: float = 0.0) -> float:
    """Fixed-% risk sizing with prop daily-drawdown cap. Returns
    units such that units*risk_distance = risk amount; 0 when the
    prop daily drawdown budget is spent. Paper sizing only."""
    if balance <= 0 or risk_distance <= 0:
        return 0.0
    remaining = cfg.prop_max_daily_drawdown_pct - daily_drawdown_used_pct
    if remaining <= 0:
        return 0.0
    risk_pct = min(cfg.risk_pct, remaining)
    return balance * risk_pct / 100.0 / risk_distance


def evaluate(bias_bars: Sequence[Bar], trigger_bars: Sequence[Bar],
             *, spread: float = 0.0, slippage: float = 0.0,
             cfg: ScalpConfig = ScalpConfig()) -> Optional[Plan]:
    """5m bias/zone -> 1m break -> three confirmations -> checklist.
    Wait for the break: no close beyond the level, no plan (no
    early entry). A returned Plan with ok=False names every failed
    filter; it is never silently upgraded. TP/SL are predefined in
    the plan (no fear-cut rule exists in this department)."""
    bias = higher_timeframe_bias(bias_bars, cfg)
    if bias == "neutral" or len(trigger_bars) < cfg.swing_lookback + 2:
        return None
    trigger = trigger_bars[-1]
    prior = trigger_bars[-cfg.swing_lookback - 1:-1]
    atr = _atr(trigger_bars, cfg.atr_period)
    if atr is None or atr <= 0:
        return None
    zone, rejections = zone_rejection(bias_bars, bias)
    if bias == "long":
        level = max(b.high for b in prior)   # prior highs/resistance
        if trigger.close <= level + cfg.min_break_atr * atr:
            return None                      # wait for the break
        entry = trigger.close
        invalidation = min(trigger.low, level) - \
            cfg.stop_buffer_atr * atr        # tight stop (ours)
        risk = entry - invalidation
        target = entry + cfg.target_r * risk if risk > 0 else entry
        extension = (trigger.close - level) / atr
    else:
        level = min(b.low for b in prior)    # support / prior lows
        if trigger.close >= level - cfg.min_break_atr * atr:
            return None
        entry = trigger.close
        invalidation = max(trigger.high, level) + \
            cfg.stop_buffer_atr * atr
        risk = invalidation - entry
        target = entry - cfg.target_r * risk if risk > 0 else entry
        extension = (level - trigger.close) / atr
    hour = trigger.time.astimezone(timezone.utc).hour \
        if trigger.time.tzinfo else trigger.time.hour
    trendline = _trendline_ok(bias_bars, bias)
    confirmations = 1 + int(trendline) + 1  # bias + trendline + S/R
    checks = (
        ("bias_5m", True, f"{bias}-only"),
        ("zone_rejection", rejections >= 1,
         f"zone={zone:.5f} rejections={rejections}"),
        ("trendline", trendline, "aligned" if trendline else "against"),
        ("break_1m_close", True, f"level={level:.5f}"),
        ("three_confirmations", confirmations >= cfg.min_confirmations,
         f"{confirmations}/3"),
        ("displacement",
         trigger.range > 0 and
         trigger.body / trigger.range >= cfg.min_displacement,
         f"body/range={trigger.body / trigger.range:.2f}"
         if trigger.range else "zero range"),
        ("not_overextended", extension <= cfg.max_extension_atr,
         f"extension={extension:.2f}atr"),
        ("risk_geometry",
         cfg.min_risk_atr * atr <= risk <= cfg.max_risk_atr * atr,
         f"risk={risk / atr:.2f}atr"),
        ("min_reward_r", cfg.target_r >= 2.5, f"target={cfg.target_r}R"),
        ("spread", risk > 0 and
         spread <= cfg.max_spread_frac_risk * risk,
         f"spread={spread:.5f}"),
        ("slippage", risk > 0 and
         slippage <= cfg.max_slippage_frac_risk * risk,
         f"slippage={slippage:.5f}"),
        ("session_ours", hour in cfg.session_hours_utc,
         f"hour_utc={hour}"),
        ("fib_confluence",
         not cfg.use_fib_confluence or _fib_ok(bias_bars, bias, entry),
         "on" if cfg.use_fib_confluence else "off"),
    )
    return Plan(bias, entry, invalidation, target, risk,
                cfg.target_r, level, checks,
                confirmations=confirmations,
                breakeven_level=level, retest_entry=level)


@dataclass
class Guardrails:
    """Psychology as enforceable state, not advice."""
    max_trades_per_day: int = 3
    daily_loss_limit_r: float = 2.0
    cooldown_minutes: int = 30
    max_consecutive_losses: int = 2
    _day: object = field(default=None, repr=False)
    _trades: int = field(default=0, repr=False)
    _realized_r: float = field(default=0.0, repr=False)
    _loss_streak: int = field(default=0, repr=False)
    _last_exit: Optional[datetime] = field(default=None, repr=False)
    journal: list = field(default_factory=list, repr=False)

    def _roll(self, when: datetime):
        if self._day != when.date():
            self._day, self._trades = when.date(), 0
            self._realized_r, self._loss_streak = 0.0, 0

    def may_trade(self, when: datetime) -> tuple:
        self._roll(when)
        reasons = []
        if self._trades >= self.max_trades_per_day:
            reasons.append("max_trades_per_day")
        if self._realized_r <= -abs(self.daily_loss_limit_r):
            reasons.append("daily_loss_lockout")
        if self._loss_streak >= self.max_consecutive_losses:
            reasons.append("loss_streak_pause")
        if self._last_exit is not None and \
                (when - self._last_exit).total_seconds() < \
                self.cooldown_minutes * 60:
            reasons.append("cooldown")
        return (not reasons, tuple(reasons))

    def record(self, when: datetime, realized_r: float):
        self._roll(when)
        self._trades += 1
        self._realized_r += realized_r
        self._loss_streak = self._loss_streak + 1 if realized_r < 0 else 0
        self._last_exit = when
        self.journal.append((when.isoformat(), realized_r,
                             self._realized_r))


@dataclass(frozen=True)
class ReplayTrade:
    direction: str
    entry_time: datetime
    entry: float
    exit_time: datetime
    exit: float
    realized_r: float
    exit_reason: str          # target | invalidation | timeout


@dataclass(frozen=True)
class ReplayResult:
    trades: tuple
    sample: int
    winrate: Optional[float]
    avg_r: Optional[float]
    total_r: float
    max_drawdown_r: float
    live_allowed: bool = False

    def summary(self) -> str:
        if not self.sample:
            return "replay: no trades (sample=0), no claim made"
        return (f"replay: sample={self.sample} "
                f"winrate={self.winrate:.1%} avgR={self.avg_r:+.2f} "
                f"totalR={self.total_r:+.2f} "
                f"maxDD={self.max_drawdown_r:.2f}R "
                f"(paper only, live_allowed=False)")


def replay(bias_bars: Sequence[Bar], trigger_bars: Sequence[Bar],
           *, spread: float = 0.0, slippage: float = 0.0,
           cfg: ScalpConfig = ScalpConfig(),
           guardrails: Optional[Guardrails] = None) -> ReplayResult:
    """Candle-by-candle, no lookahead: a setup seen on bar i enters
    at bar i+1 open plus costs; same-bar stop+target resolves to
    the stop (pessimistic). Bias uses only bias bars closed by the
    trigger time."""
    guard = guardrails or Guardrails()
    trades, i = [], cfg.swing_lookback + cfg.atr_period + 1
    bias_times = [b.time for b in bias_bars]
    while i < len(trigger_bars) - 1:
        trigger = trigger_bars[i]
        # Bisect + bounded windows: real 1m series are thousands of
        # bars; rescanning all bias bars and re-running EMA over the
        # whole history per bar is O(n^2) and made real-data replay
        # impractical. Windows keep every input evaluate() reads
        # (EMA21, swing 10, zone 20, fib 30) with wide margin.
        cut = bisect.bisect_right(bias_times, trigger.time)
        closed_bias = bias_bars[max(0, cut - 400):cut]
        plan = evaluate(closed_bias,
                        trigger_bars[max(0, i - 199):i + 1],
                        spread=spread, slippage=slippage, cfg=cfg)
        if plan is None or not plan.ok:
            i += 1
            continue
        allowed, _ = guard.may_trade(trigger.time)
        if not allowed:
            i += 1
            continue
        cost = spread + slippage
        nxt = trigger_bars[i + 1]
        entry = nxt.open + cost if plan.direction == "long" \
            else nxt.open - cost
        risk = abs(entry - plan.invalidation)
        if risk <= 0:
            i += 1
            continue
        target = entry + cfg.target_r * risk \
            if plan.direction == "long" else entry - cfg.target_r * risk
        exit_bar, exit_price, reason, exit_idx = None, None, "timeout", i + 1
        for j in range(i + 1, min(len(trigger_bars), i + 1 + cfg.max_hold_bars)):
            exit_idx = j
            bar = trigger_bars[j]
            hit_stop = bar.low <= plan.invalidation \
                if plan.direction == "long" else bar.high >= plan.invalidation
            hit_target = bar.high >= target \
                if plan.direction == "long" else bar.low <= target
            if hit_stop:      # pessimistic: stop wins same-bar ties
                exit_bar, exit_price, reason = bar, plan.invalidation, \
                    "invalidation"
                break
            if hit_target:
                exit_bar, exit_price, reason = bar, target, "target"
                break
            exit_bar, exit_price = bar, bar.close
        move = exit_price - entry if plan.direction == "long" \
            else entry - exit_price
        realized = move / risk
        trades.append(ReplayTrade(plan.direction, nxt.time, entry,
                                  exit_bar.time, exit_price, realized,
                                  reason))
        guard.record(exit_bar.time, realized)
        i = exit_idx + 1
    total = sum(t.realized_r for t in trades)
    equity = peak = max_dd = 0.0
    for t in trades:
        equity += t.realized_r
        peak = max(peak, equity)
        max_dd = max(max_dd, peak - equity)
    wins = sum(1 for t in trades if t.realized_r > 0)
    return ReplayResult(
        tuple(trades), len(trades),
        wins / len(trades) if trades else None,
        total / len(trades) if trades else None,
        total, max_dd)


def scan(symbols: Mapping[str, Mapping]) -> tuple:
    """Scanner alert condition: bias + break + every filter.
    Input per symbol: {bias_bars (5m), trigger_bars (1m), spread, slippage}.
    Returns ((symbol, plan), ...) for aligned setups only."""
    alerts = []
    for symbol, feed in symbols.items():
        plan = evaluate(feed["bias_bars"], feed["trigger_bars"],
                        spread=feed.get("spread", 0.0),
                        slippage=feed.get("slippage", 0.0))
        if plan is not None and plan.ok:
            alerts.append((symbol, plan))
    return tuple(alerts)
