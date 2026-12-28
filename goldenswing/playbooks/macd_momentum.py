"""MacdMomentumPlaybook — MACD Momentum Entry Engine [trade_w_samet].

Owner-shared 2026-12-12 (Pine v6 source + screenshots of it firing
on XAUUSD 1m: LONG A+ 88-96, TP3 FULL TARGET / SL / CLOSED TP1
labels, dashboard Momentum STRONG LONG / Trend OFF / Regime
TRENDING).  Ported faithfully from the source specification
(~/workspace/gs-macd-engine-verify/SPEC.md — every default below is
the source default), then measured on the real MT5 export; the
measured table lives in the lane record and the evidence map.

The engine, as coded in Pine:

  - MACD 12/26/9 (EMA/EMA; SMA/RMA/WMA selectable), confirmed-close
    only, non-repaint.  Four setup triggers: reversal cross,
    continuation cross, zero-line reclaim, momentum expansion
    (first renewed histogram expansion after contraction).
    Priority: zero reclaim > continuation > reversal > expansion.
  - Three scored gates, all Strict by default: momentum quality
    >= 75 (alignment 20 + histogram strength 25 + expansion 20 +
    slope 20 + acceleration 15, each component measured against
    its own EMA50 baseline), anti-chop regime >= 65 (ADX 35 +
    price efficiency 30 + EMA21/50 separation 20 + volatility
    expansion 15), entry qualification >= 75 (candle 25 + MACD
    separation 25 + persistence 20 + price impulse 15 + trigger
    context 15).
  - Composite setup score = 0.70 * (quality*0.75 + regime*0.25)
    + 0.30 * entry; grade A+ >= 85, A >= 70, B >= 55, else C.
    Unlike the FvgGold author score (proven inverted, dropped),
    this score is the engine's own gate arithmetic — it is kept,
    carried on the candidate, and its grade split is MEASURED in
    the replay rather than assumed.
  - Filters: zero-line trend direction (LONG only MACD > 0),
    absolute strength |histogram|/ATR*100 >= 1.0, directional
    candle, separation ratio >= 0.65 of baseline, persistence
    >= 1 bar, cooldown 8 bars, one active trade at a time.
    Trend bias OFF by default (chart EMA200 / HTF EMA / combined
    implemented, confirmed HTF values only).
  - Trade model: entry at the confirmed signal-bar close, exits
    from the following bar, three equal portions at TP1/TP2/TP3,
    stop closes the remainder, same-bar resolution Stop First
    (conservative).  Default risk model is XAUUSD Fixed Pips:
    SL 1000 pips ($10.00), TP 500/1000/1500 ($5/$10/$15) — an
    R ladder of 0.5/1.0/1.5.  The ATR variant (stop 1.5 ATR,
    TP 0.5/1.0/1.5R) is implemented and measured alongside.

Pine-semantics notes (verified against the source, not assumed):

  - ``ta.atr`` IS Wilder: RMA of true range seeded with the SMA of
    the first 14 — identical seeding to the repo's one ruler
    (``goldenswing.live.atr.atr_series``), so the port routes
    through it.  No second ATR.
  - Pine ``ta.ema``/``ta.rma`` seed with the SMA of the first
    ``length`` values and are na before; the port mirrors that
    (NaN warmup, no signal until every input is measured).
  - ``ta.dmi(14, 14)``: Wilder-smoothed +DM/-DM/TR, DI, DX, ADX =
    RMA(DX, 14).  Implemented in that shape.
  - Persistence is ``ta.barssince(not aligned)`` — the count of
    consecutive aligned bars ending now (nz -> 3 when alignment
    has never broken in the visible history).

Live-path notes (honest divergences):

  - The batch machine grades the Pine exit (thirds ladder, stop
    closes remainder).  Live, the runner's shared management
    applies to the broker position — the same divergence as
    fvg_edge_m15.  The candidate's targets carry the full ladder
    so shared management banks from the signal's own levels.
  - Geometry floor: the fixed $10 stop / $5 TP1 passes the floor
    (inv >= 0.30x ATR admission, tgt >= 1.00x ATR) only when ATR <= $5 at
    placement.  On M1 that is nearly always; on M15 (ATR ~8-12)
    TP1 is ~0.42-0.6x ATR and the floor refuses — measured per
    timeframe in the lane record.  The playbook does NOT bypass
    the floor and is NOT reshaped to pass it; the native route
    is M1, the clock the screenshots show and the geometry fits.
  - Entry is modeled at the signal-bar close; live execution is
    a market order at/after that close.  Replay charges the
    corrected $0.24/trade spread; slippage beyond spread is not
    modeled and is named as such in the record.

Iron rule: changing a threshold, weight, distance or gate is a
new experiment with its own measurement, not a refactor.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..backtest.harness import Outcome
from ..contextmap import HuntingGround
from ..golden.detector import GoldenSignal
from ..live.atr import atr_series
from .base import Candidate, EngineContext, Playbook
from .common import _float_array
from .signal_sanity import (
    context_of,
    direction_of,
    facts_match_signal,
    fin,
    fin_pos,
    instrument_ok,
    signal_sane,
)
from .sweep_reversal import strict_band_ok

#: Validated instrument (XAUUSD; the fixed-pips model is gold-only
#: by construction — the Pine itself warns on non-XAUUSD symbols).
VALIDATED_INSTRUMENTS = ("XAUUSD", "GC=F")

#: Corrected spread charged per filled trade in replay ($0.24).
SPREAD = 0.24

_MODE_MIN = {"Off": 0.0, "Loose": 45.0, "Balanced": 60.0,
             "Strict": 75.0}
_REGIME_MIN = {"Off": 0.0, "Loose": 35.0, "Balanced": 50.0,
               "Strict": 65.0}


@dataclass(frozen=True)
class MacdParams:
    """Every source input, at its source default."""
    # MACD core
    fast_length: int = 12
    slow_length: int = 26
    signal_length: int = 9
    macd_ma: str = "EMA"
    signal_ma: str = "EMA"
    # Entry engine
    signal_mode: str = "Early Trigger"   # or "Momentum Confirmed"
    confirmation_window: int = 3
    cooldown_bars: int = 8
    # Momentum quality
    quality_mode: str = "Strict"
    quality_lookback: int = 50
    hist_strength_target: float = 1.25
    hist_expansion_target: float = 1.20
    macd_slope_target: float = 1.20
    accel_target: float = 1.20
    # Trend bias
    trend_mode: str = "Off"  # Chart EMA | Higher Timeframe EMA |
    #                          Combined EMA
    trend_length: int = 200
    trend_slope_lookback: int = 3
    require_trend_slope: bool = False
    htf_minutes: int = 60
    trend_buffer_atr: float = 0.0
    # Anti-chop
    anti_chop_mode: str = "Strict"
    adx_di_length: int = 14
    adx_smoothing: int = 14
    adx_target: float = 25.0
    efficiency_length: int = 20
    efficiency_target: float = 0.35
    regime_fast_length: int = 21
    regime_slow_length: int = 50
    separation_target_atr: float = 0.30
    volatility_lookback: int = 50
    volatility_target: float = 0.90
    # Entry qualification
    enable_reversal: bool = True
    enable_continuation: bool = True
    enable_zero_reclaim: bool = True
    enable_expansion: bool = True
    qualification_mode: str = "Strict"
    candle_mode: str = "Directional"     # or "Strong Close"
    min_body_ratio: float = 0.35
    min_close_location: float = 0.65
    require_separation: bool = True
    min_separation_mult: float = 0.65
    require_persistence: bool = True
    min_persistence_bars: int = 1
    persistence_score_target: int = 3
    body_score_target: float = 0.60
    close_score_target: float = 0.80
    separation_score_target: float = 1.25
    price_impulse_target_atr: float = 0.35
    # Trade management
    risk_model: str = "XAUUSD Fixed Pips"  # or "ATR Based"
    trade_atr_length: int = 14
    stop_atr_mult: float = 1.50
    atr_tp_r: tuple = (0.50, 1.00, 1.50)
    xau_pip_size: float = 0.01
    fixed_stop_pips: int = 1000
    fixed_tp_pips: tuple = (500, 1000, 1500)
    same_bar_priority: str = "Stop First"  # or "Targets First"
    # Filters
    zero_line_filter: str = "Trend Direction"  # or "Off"
    use_abs_strength: bool = True
    norm_atr_length: int = 14
    min_abs_strength: float = 1.0

    def __post_init__(self):
        """Degenerate params fall back to the source defaults —
        a negative length must never become a lookahead slice,
        a NaN target never a free gate, the string "false"
        never an enabled trigger.  Valid params are untouched."""
        d = _PARAM_DEFAULTS
        def _int(name, lo=1, hi=10000):
            v = getattr(self, name)
            if type(v) is not int or not lo <= v <= hi:
                object.__setattr__(self, name, d[name])
        def _float(name, lo=None, hi=1e6):
            v = getattr(self, name)
            try:
                fv = float(v) if type(v) in (int, float) else None
            except (OverflowError, ValueError):
                fv = None
            if fv is None or not math.isfinite(fv) \
                    or (lo is not None and fv < lo) \
                    or fv > hi:
                object.__setattr__(self, name, d[name])
            else:
                object.__setattr__(self, name, fv)
        def _bool(name):
            # Exact switch only (round10): respelled/encoded
            # text (" yes ") and evil-str lies are not a
            # declared enable.
            v = getattr(self, name)
            if type(v) is bool:
                return
            if type(v) is int and v in (0, 1):
                object.__setattr__(self, name, bool(v))
            elif type(v) is str and v in ("true", "false"):
                # Canonical config text only; respelled forms
                # (" yes ", "TRUE") fall back to the default.
                object.__setattr__(self, name, v == "true")
            else:
                object.__setattr__(self, name, d[name])
        def _choice(name, allowed):
            v = getattr(self, name)
            if type(v) is not str or v not in allowed:
                object.__setattr__(self, name, d[name])
        for name in ("fast_length", "slow_length",
                     "signal_length", "confirmation_window",
                     "quality_lookback", "trend_length",
                     "trend_slope_lookback", "htf_minutes",
                     "adx_di_length", "adx_smoothing",
                     "efficiency_length", "regime_fast_length",
                     "regime_slow_length", "volatility_lookback",
                     "min_persistence_bars",
                     "persistence_score_target",
                     "trade_atr_length", "norm_atr_length",
                     "fixed_stop_pips"):
            _int(name)
        _int("cooldown_bars", lo=0)
        for name in ("hist_strength_target",
                     "hist_expansion_target",
                     "macd_slope_target", "accel_target",
                     "adx_target", "efficiency_target",
                     "separation_target_atr",
                     "volatility_target", "min_body_ratio",
                     "min_close_location", "min_separation_mult",
                     "body_score_target", "close_score_target",
                     "separation_score_target",
                     "price_impulse_target_atr", "stop_atr_mult",
                     "xau_pip_size", "min_abs_strength"):
            _float(name, lo=0.0)
        _float("trend_buffer_atr", lo=0.0)
        for name in ("min_body_ratio", "min_close_location",
                     "body_score_target", "close_score_target",
                     "efficiency_target", "volatility_target"):
            _float(name, lo=0.0, hi=1.0)
        _float("xau_pip_size", lo=1e-6, hi=1.0)
        for name in ("require_trend_slope", "enable_reversal",
                     "enable_continuation",
                     "enable_zero_reclaim", "enable_expansion",
                     "require_separation", "require_persistence",
                     "use_abs_strength"):
            _bool(name)
        _choice("macd_ma", ("EMA", "SMA", "RMA", "WMA"))
        _choice("signal_ma", ("EMA", "SMA", "RMA", "WMA"))
        _choice("signal_mode",
                ("Early Trigger", "Momentum Confirmed"))
        _choice("quality_mode", tuple(_MODE_MIN))
        _choice("qualification_mode", tuple(_MODE_MIN))
        _choice("anti_chop_mode", tuple(_REGIME_MIN))
        _choice("trend_mode", ("Off", "Chart EMA",
                               "Higher Timeframe EMA",
                               "Combined EMA"))
        _choice("candle_mode", ("Directional", "Strong Close"))
        _choice("risk_model", ("XAUUSD Fixed Pips", "ATR Based"))
        _choice("same_bar_priority",
                ("Stop First", "Targets First"))
        _choice("zero_line_filter", ("Trend Direction", "Off"))
        for name in ("atr_tp_r", "fixed_tp_pips"):
            v = getattr(self, name)
            def _ladder_ok(vals):
                try:
                    nums = [float(x) for x in vals]
                except (OverflowError, ValueError, TypeError):
                    return False
                return all(math.isfinite(x) and 0 < x <= 1e6
                           for x in nums) \
                    and nums[0] < nums[1] < nums[2]
            ok = type(v) in (tuple, list) and len(v) == 3 \
                and all(type(x) in (int, float) for x in v) \
                and _ladder_ok(v)
            if not ok:
                object.__setattr__(self, name, d[name])
            else:
                object.__setattr__(
                    self, name, tuple(float(x) for x in v)
                    if name == "atr_tp_r"
                    else tuple(int(x) if float(x).is_integer()
                               else float(x) for x in v))
        # Relation dress (round11): fast>=slow inverts the MACD
        # definition, a non-TF htf_minutes reads forming bars
        # as closed, and a zero quality target is a free gate.
        if self.fast_length >= self.slow_length:
            object.__setattr__(self, "fast_length",
                               d["fast_length"])
            object.__setattr__(self, "slow_length",
                               d["slow_length"])
        if self.regime_fast_length >= self.regime_slow_length:
            object.__setattr__(self, "regime_fast_length",
                               d["regime_fast_length"])
            object.__setattr__(self, "regime_slow_length",
                               d["regime_slow_length"])
        if self.htf_minutes not in (1, 5, 15, 60, 240, 1440):
            object.__setattr__(self, "htf_minutes",
                               d["htf_minutes"])
        for name in ("hist_strength_target",
                     "hist_expansion_target",
                     "macd_slope_target", "accel_target",
                     "adx_target", "efficiency_target",
                     "separation_target_atr",
                     "volatility_target", "min_separation_mult",
                     "body_score_target", "close_score_target",
                     "separation_score_target",
                     "price_impulse_target_atr", "stop_atr_mult",
                     "min_abs_strength"):
            if getattr(self, name) <= 0:
                object.__setattr__(self, name, d[name])


_PARAM_DEFAULTS = {
    f.name: f.default
    for f in MacdParams.__dataclass_fields__.values()}

DEFAULT_PARAMS = MacdParams()


# ----------------------------------------------------------------------
# Pine-faithful moving averages: SMA-seeded, NaN before the seed bar.
# ----------------------------------------------------------------------


def _shift1(x: np.ndarray, fill: float = np.nan,
            k: int = 1) -> np.ndarray:
    """k-bar shift; short input stays its own length (never a
    longer fake series)."""
    x = np.asarray(x, dtype=float)
    if len(x) == 0 or k < 1:
        return x.copy()
    if len(x) <= k:
        return np.full(len(x), fill)
    return np.concatenate([np.full(k, fill), x[:-k]])

def _sma(x: np.ndarray, n: int) -> np.ndarray:
    arr = _float_array(x)
    if arr is None:
        try:
            size = len(x)
        except Exception:  # noqa: BLE001
            size = 0
        return np.full(size if type(size) is int
                       and 0 <= size <= 10_000_000 else 0,
                       np.nan)
    x = arr
    out = np.full(len(x), np.nan)
    if isinstance(n, bool) or not isinstance(n, (int, np.integer)) \
            or n < 1:
        return out
    if len(x) >= n:
        cs = np.concatenate([[0.0], np.nancumsum(x)])
        out[n - 1:] = (cs[n:] - cs[:-n]) / n
    return out


def _seeded_ewm(x: np.ndarray, n: int, alpha: float) -> np.ndarray:
    """Pine ta.ema/ta.rma shape: first value = SMA of first n at
    bar n-1, then out = alpha*x + (1-alpha)*out_prev.  NaN before
    the seed; a NaN input after seeding propagates (Pine na)."""
    arr = _float_array(x)
    if arr is None:
        try:
            size = len(x)
        except Exception:  # noqa: BLE001
            size = 0
        return np.full(size if type(size) is int
                       and 0 <= size <= 10_000_000 else 0,
                       np.nan)
    x = arr
    out = np.full(len(x), np.nan)
    if isinstance(n, bool) or not isinstance(n, (int, np.integer)) \
            or n < 1 or n > 100_000 or len(x) < n \
            or not np.isfinite(alpha) or not 0 < alpha <= 1:
        return out
    seed_vals = x[:n][np.isfinite(x[:n])]
    if len(seed_vals) < n:
        return out
    seed = float(np.mean(seed_vals))
    if not math.isfinite(seed):
        return out
    s = pd.Series(np.concatenate([[seed], x[n:]]))
    out[n - 1:] = s.ewm(alpha=alpha, adjust=False).mean().to_numpy()
    return out


def _ema(x: np.ndarray, n: int) -> np.ndarray:
    if isinstance(n, bool) \
            or not isinstance(n, (int, np.integer)) or n < 1:
        arr = _float_array(x)
        return np.full(len(arr) if arr is not None else 0,
                       np.nan)
    return _seeded_ewm(x, int(n), 2.0 / (int(n) + 1))


def _rma(x: np.ndarray, n: int) -> np.ndarray:
    if isinstance(n, bool) \
            or not isinstance(n, (int, np.integer)) or n < 1:
        arr = _float_array(x)
        return np.full(len(arr) if arr is not None else 0,
                       np.nan)
    return _seeded_ewm(x, int(n), 1.0 / int(n))


def _wma(x: np.ndarray, n: int) -> np.ndarray:
    arr = _float_array(x)
    if arr is None:
        try:
            size = len(x)
        except Exception:  # noqa: BLE001
            size = 0
        return np.full(size if type(size) is int
                       and 0 <= size <= 10_000_000 else 0,
                       np.nan)
    x = arr
    out = np.full(len(x), np.nan)
    if isinstance(n, bool) or not isinstance(n, (int, np.integer)) \
            or n < 1:
        return out
    if len(x) >= n:
        w = np.arange(1, n + 1, dtype=float)
        out[n - 1:] = np.convolve(x, w[::-1], mode="valid") / w.sum()
    return out


def _ma(x: np.ndarray, n: int, kind: str) -> np.ndarray:
    if type(kind) is not str:
        arr = _float_array(x)
        return np.full(len(arr) if arr is not None else 0,
                       np.nan)
    if kind == "SMA":
        return _sma(x, n)
    if kind == "RMA":
        return _rma(x, n)
    if kind == "WMA":
        return _wma(x, n)
    if kind == "EMA":
        return _ema(x, n)
    # Unknown kind is absent, never a silent EMA (round11).
    arr = _float_array(x)
    return np.full(len(arr) if arr is not None else 0, np.nan)


def _adx(h: np.ndarray, l: np.ndarray, c: np.ndarray,
         di_len: int, smoothing: int) -> np.ndarray:
    """Pine ta.dmi(di_len, smoothing) ADX component: Wilder-
    smoothed +DM/-DM/TR (RMA), DI+/DI-, DX, ADX = RMA(DX)."""
    h, l, c = _float_array(h), _float_array(l), _float_array(c)
    if h is None or l is None or c is None \
            or not len(h) == len(l) == len(c):
        size = len(c) if c is not None else 0
        return np.full(size, np.nan)
    n = len(c)
    if isinstance(di_len, bool) or isinstance(smoothing, bool) \
            or not isinstance(di_len, (int, np.integer)) \
            or not isinstance(smoothing, (int, np.integer)) \
            or di_len < 1 or smoothing < 1 or n == 0:
        return np.full(len(c), np.nan)
    h, l, c = h[:n], l[:n], c[:n]
    up = np.zeros(n)
    dn = np.zeros(n)
    up[1:] = h[1:] - h[:-1]
    dn[1:] = l[:-1] - l[1:]
    plus_dm = np.where((up > dn) & (up > 0), up, 0.0)
    minus_dm = np.where((dn > up) & (dn > 0), dn, 0.0)
    prev_c = np.concatenate([[c[0]], c[:-1]])
    tr = np.maximum(h - l,
                    np.maximum(np.abs(h - prev_c), np.abs(l - prev_c)))
    # Pine ta.dmi smooths with ta.rma over the DM/TR series whose
    # first bar is na (no prior bar); seeding from bar 1 mirrors it
    # to within the warmup the Strict gates already sit out.
    tr_s = _rma(tr[1:], di_len)
    plus_s = _rma(plus_dm[1:], di_len)
    minus_s = _rma(minus_dm[1:], di_len)
    with np.errstate(invalid="ignore", divide="ignore"):
        plus_di = 100.0 * plus_s / tr_s
        minus_di = 100.0 * minus_s / tr_s
        dx = 100.0 * np.abs(plus_di - minus_di) / (plus_di + minus_di)
    adx_tail = _rma(np.nan_to_num(dx, nan=0.0), smoothing)
    # dx is na until DI seeds; ADX must stay na until smoothing
    # bars of real DX exist — re-mask the seeded window.
    first_dx = di_len - 1
    adx_tail[:first_dx + smoothing - 1] = np.nan
    out = np.full(n, np.nan)
    out[1:] = adx_tail
    return out


def _clamp01(v: np.ndarray) -> np.ndarray:
    return np.clip(v, 0.0, 1.0)


def _component(value: np.ndarray, baseline: np.ndarray,
               target_mult: float, points: float) -> np.ndarray:
    """f_componentScore: clamp(value/(baseline*target)) * points."""
    if not np.isfinite(target_mult) or not np.isfinite(points):
        return np.zeros(np.shape(value))
    safe_base = np.maximum(
        np.nan_to_num(baseline, nan=0.0, posinf=0.0, neginf=0.0),
        1e-7)
    return _clamp01(
        np.nan_to_num(value, nan=0.0, posinf=0.0, neginf=0.0)
        / (safe_base * max(target_mult, 0.01))) * points


def _target_score(value: np.ndarray, target: float,
                  points: float) -> np.ndarray:
    """f_targetScore: clamp(max(value,0)/target) * points."""
    if not np.isfinite(target) or not np.isfinite(points):
        return np.zeros(np.shape(value))
    return _clamp01(np.maximum(
        np.nan_to_num(value, nan=0.0, posinf=0.0, neginf=0.0), 0.0)
        / max(target, 1e-7)) * points


def _exact_score(score) -> float | None:
    if type(score) not in (int, float):
        return None
    try:
        out = float(score)
    except (OverflowError, ValueError):
        return None  # huge exact int: absent, never a crash
    return out if math.isfinite(out) else None


def grade_of(score: float) -> str:
    score = _exact_score(score)
    if score is None:
        return "C"
    if score >= 85.0:
        return "A+"
    if score >= 70.0:
        return "A"
    if score >= 55.0:
        return "B"
    return "C"


def regime_state_of(score: float) -> str:
    score = _exact_score(score)
    if score is None:
        return "CHOP"
    if score >= 65.0:
        return "TRENDING"
    if score >= 50.0:
        return "DEVELOPING"
    return "CHOP"


# ----------------------------------------------------------------------
# Indicator frame: every series the gates read, vectorized.
# ----------------------------------------------------------------------

def compute_indicators(o: np.ndarray, h: np.ndarray, l: np.ndarray,
                       c: np.ndarray, p: MacdParams,
                       times_s: np.ndarray | None = None) -> dict:
    # Exact numeric arrays of equal length (round10): string
    # bars coerced into prices and mismatched arrays silently
    # truncated to a fabricated prefix.  Junk reads as an
    # empty frame (every series NaN/absent downstream).
    try:
        # Masked bars are absent bars (round12): asarray
        # drops the mask and the hidden value votes.
        raw = [] if any(isinstance(a, np.ma.MaskedArray)
                        for a in (o, h, l, c)) else [
            np.asarray(a) for a in (o, h, l, c)]
    except (TypeError, ValueError):
        raw = []
    if len(raw) != 4 or any(
            a.dtype.kind not in "fiu" or a.ndim != 1
            for a in raw) or len({len(a) for a in raw}) != 1:
        n_hint = max((len(a) for a in raw if a.ndim >= 1),
                     default=max(
                         (len(a) for a in (o, h, l, c)
                          if hasattr(a, "__len__")), default=0))
        o = h = l = c = np.full(n_hint, np.nan)
    else:
        o, h, l, c = [a.astype(float).copy() for a in raw]
    n = len(o)
    if n:
        # Corrupt bar = absent (all-NaN): it fabricates no
        # candle/impulse score and poisons no recursion.
        sound = (np.isfinite(o) & np.isfinite(h)
                 & np.isfinite(l) & np.isfinite(c)
                 & (o > 0) & (h > 0) & (l > 0) & (c > 0)
                 & (h >= l))
        for arr in (o, h, l, c):
            arr[~sound] = np.nan
    fast = _ma(c, p.fast_length, p.macd_ma)
    slow = _ma(c, p.slow_length, p.macd_ma)
    macd = fast - slow
    signal = _ma(np.nan_to_num(macd, nan=0.0), p.signal_length,
                 p.signal_ma)
    # Signal MA seeds over the MACD series; MACD is na until the
    # slow MA seeds, so re-mask: signal is na until slow seed +
    # signal seed have both elapsed (Pine na propagation).
    first_macd = max(p.fast_length, p.slow_length) - 1
    signal[:first_macd + p.signal_length - 1] = np.nan
    hist = macd - signal

    atr = atr_series(h, l, c, p.norm_atr_length)
    safe_atr = np.maximum(atr, 1e-9)
    abs_strength = np.abs(np.nan_to_num(hist, nan=0.0)) / safe_atr * 100.0
    abs_strength[atr <= 0] = 0.0

    # Momentum measurements + EMA50 baselines.
    hist_abs = np.abs(np.nan_to_num(hist, nan=0.0))
    hist_exp = np.abs(np.nan_to_num(
        hist - _shift1(hist, np.nan), nan=0.0))
    slope = np.nan_to_num(
        macd - _shift1(macd, np.nan), nan=0.0)
    accel = np.nan_to_num(
        slope - _shift1(slope, 0.0), nan=0.0)
    base_hist = _ema(hist_abs, p.quality_lookback)
    base_exp = _ema(hist_exp, p.quality_lookback)
    base_slope = _ema(np.abs(slope), p.quality_lookback)
    base_accel = _ema(np.abs(accel), p.quality_lookback)

    bull_expand = (hist >= 0) & (hist > np.concatenate(
        [[np.nan], hist[:-1]]))
    bear_expand = (hist < 0) & (hist < np.concatenate(
        [[np.nan], hist[:-1]]))

    def quality(direction: int) -> np.ndarray:
        if direction == 1:
            align = np.where((macd > signal) & (hist > 0), 20.0, 0.0)
            strength = np.where(
                hist > 0,
                _component(hist_abs, base_hist,
                           p.hist_strength_target, 25.0), 0.0)
            expansion = np.where(
                bull_expand,
                _component(hist_exp, base_exp,
                           p.hist_expansion_target, 20.0), 0.0)
            slope_s = np.where(
                slope > 0,
                _component(np.abs(slope), base_slope,
                           p.macd_slope_target, 20.0), 0.0)
            accel_s = np.where(
                accel > 0,
                _component(np.abs(accel), base_accel,
                           p.accel_target, 15.0), 0.0)
        else:
            align = np.where((macd < signal) & (hist < 0), 20.0, 0.0)
            strength = np.where(
                hist < 0,
                _component(hist_abs, base_hist,
                           p.hist_strength_target, 25.0), 0.0)
            expansion = np.where(
                bear_expand,
                _component(hist_exp, base_exp,
                           p.hist_expansion_target, 20.0), 0.0)
            slope_s = np.where(
                slope < 0,
                _component(np.abs(slope), base_slope,
                           p.macd_slope_target, 20.0), 0.0)
            accel_s = np.where(
                accel < 0,
                _component(np.abs(accel), base_accel,
                           p.accel_target, 15.0), 0.0)
        return np.clip(align + strength + expansion + slope_s
                       + accel_s, 0.0, 100.0)

    # Anti-chop regime.
    adx = _adx(h, l, c, p.adx_di_length, p.adx_smoothing)
    dc = np.abs(np.nan_to_num(
        c - _shift1(c, np.nan), nan=0.0))
    avg_move = _sma(dc, p.efficiency_length)
    direct = np.abs(c - np.concatenate(
        [np.full(p.efficiency_length, np.nan),
         c[:-p.efficiency_length]])) if n > p.efficiency_length \
        else np.full(n, np.nan)
    with np.errstate(invalid="ignore", divide="ignore"):
        efficiency = np.where(
            avg_move * p.efficiency_length > 0,
            direct / (avg_move * p.efficiency_length), 0.0)
    ema_fast_r = _ema(c, p.regime_fast_length)
    ema_slow_r = _ema(c, p.regime_slow_length)
    separation_atr = np.abs(ema_fast_r - ema_slow_r) / safe_atr
    atr_base = _sma(np.where(atr > 0, atr, np.nan),
                    p.volatility_lookback)
    with np.errstate(invalid="ignore", divide="ignore"):
        vol_expansion = atr / np.maximum(
            np.nan_to_num(atr_base, nan=0.0), 1e-9)
    regime = np.clip(
        _target_score(adx, p.adx_target, 35.0)
        + _target_score(efficiency, p.efficiency_target, 30.0)
        + _target_score(separation_atr, p.separation_target_atr, 20.0)
        + _target_score(vol_expansion, p.volatility_target, 15.0),
        0.0, 100.0)
    regime_ready = np.isfinite(adx) & np.isfinite(ema_slow_r) \
        & np.isfinite(atr_base) & (atr > 0)

    # Entry qualification.
    candle_range = np.maximum(h - l, 1e-9)
    bull_body = np.maximum(c - o, 0.0) / candle_range
    bear_body = np.maximum(o - c, 0.0) / candle_range
    bull_close_loc = (c - l) / candle_range
    bear_close_loc = (h - c) / candle_range

    def persistence(aligned: np.ndarray) -> np.ndarray:
        """ta.barssince(not aligned): consecutive aligned bars
        ending now; nz -> persistence target when alignment has
        never broken in the visible history."""
        out = np.zeros(n)
        run = 0
        broken_seen = False
        for i in range(n):
            if aligned[i]:
                run += 1
                out[i] = run if broken_seen else \
                    p.persistence_score_target
            else:
                run = 0
                broken_seen = True
                out[i] = 0
        return out

    bull_aligned = (macd > signal) & (hist > 0)
    bear_aligned = (macd < signal) & (hist < 0)
    bull_persist = persistence(bull_aligned)
    bear_persist = persistence(bear_aligned)

    prev_c = _shift1(c, np.nan)
    bull_impulse = np.maximum(
        np.nan_to_num(c - prev_c, nan=0.0), 0.0) / safe_atr
    bear_impulse = np.maximum(
        np.nan_to_num(prev_c - c, nan=0.0), 0.0) / safe_atr

    def entry_score(direction: int,
                    candidate: np.ndarray) -> np.ndarray:
        if direction == 1:
            candle = (_target_score(bull_body, p.body_score_target,
                                    12.5)
                      + _target_score(bull_close_loc,
                                      p.close_score_target, 12.5))
            sep = np.where(
                hist > 0,
                _component(hist_abs, base_hist,
                           p.separation_score_target, 25.0), 0.0)
            persist = _target_score(
                bull_persist, float(p.persistence_score_target), 20.0)
            impulse = _target_score(bull_impulse,
                                    p.price_impulse_target_atr, 15.0)
        else:
            candle = (_target_score(bear_body, p.body_score_target,
                                    12.5)
                      + _target_score(bear_close_loc,
                                      p.close_score_target, 12.5))
            sep = np.where(
                hist < 0,
                _component(hist_abs, base_hist,
                           p.separation_score_target, 25.0), 0.0)
            persist = _target_score(
                bear_persist, float(p.persistence_score_target), 20.0)
            impulse = _target_score(bear_impulse,
                                    p.price_impulse_target_atr, 15.0)
        context = np.where(candidate, 15.0, 0.0)
        return np.clip(candle + sep + persist + impulse + context,
                       0.0, 100.0)

    # Triggers (confirmed close; every bar here is a closed bar).
    def cross_up(a: np.ndarray, b) -> np.ndarray:
        prev_a = _shift1(a, np.nan)
        if np.isscalar(b):
            return (prev_a <= b) & (a > b)
        prev_b = _shift1(b, np.nan)
        return (prev_a <= prev_b) & (a > b)

    def cross_dn(a: np.ndarray, b) -> np.ndarray:
        prev_a = _shift1(a, np.nan)
        if np.isscalar(b):
            return (prev_a >= b) & (a < b)
        prev_b = _shift1(b, np.nan)
        return (prev_a >= prev_b) & (a < b)

    bull_cross = cross_up(macd, signal)
    bear_cross = cross_dn(macd, signal)
    bull_zero = cross_up(macd, 0.0)
    bear_zero = cross_dn(macd, 0.0)
    hist_prev = _shift1(hist, np.nan)
    hist_prev2 = _shift1(hist, np.nan, 2)
    bull_exp_turn = (hist > 0) & (hist > hist_prev) \
        & (hist_prev <= hist_prev2)
    bear_exp_turn = (hist < 0) & (hist < hist_prev) \
        & (hist_prev >= hist_prev2)

    bull_types = np.full(n, "", dtype=object)
    bear_types = np.full(n, "", dtype=object)
    # Priority: zero reclaim > continuation > reversal > expansion
    # (applied last-wins in reverse priority order).
    if p.enable_expansion:
        m = ~bull_cross & ~bull_zero & bull_aligned & (slope > 0) \
            & bull_exp_turn
        bull_types[m] = "EXPANSION"
        m = ~bear_cross & ~bear_zero & bear_aligned & (slope < 0) \
            & bear_exp_turn
        bear_types[m] = "EXPANSION"
    if p.enable_reversal:
        bull_types[bull_cross & (macd < 0)] = "REVERSAL"
        bear_types[bear_cross & (macd > 0)] = "REVERSAL"
    if p.enable_continuation:
        bull_types[bull_cross & (macd >= 0)] = "CONTINUATION"
        bear_types[bear_cross & (macd <= 0)] = "CONTINUATION"
    if p.enable_zero_reclaim:
        bull_types[bull_zero & bull_aligned] = "ZERO RECLAIM"
        bear_types[bear_zero & bear_aligned] = "ZERO RECLAIM"

    return {
        "macd": macd, "signal": signal, "hist": hist, "atr": atr,
        "abs_strength": abs_strength,
        "quality_bull": quality(1), "quality_bear": quality(-1),
        "regime": regime, "regime_ready": regime_ready,
        "adx": adx, "efficiency": efficiency,
        "bull_types": bull_types, "bear_types": bear_types,
        "bull_aligned": bull_aligned, "bear_aligned": bear_aligned,
        "bull_expand": bull_expand, "bear_expand": bear_expand,
        "slope": slope,
        "bull_persist": bull_persist, "bear_persist": bear_persist,
        "bull_body": bull_body, "bear_body": bear_body,
        "bull_close_loc": bull_close_loc,
        "bear_close_loc": bear_close_loc,
        "base_hist": base_hist, "hist_abs": hist_abs,
        "_entry_score": entry_score,
        "ready": np.isfinite(macd) & np.isfinite(signal)
        & np.isfinite(base_hist) & regime_ready,
    }


# ----------------------------------------------------------------------
# The trade machine: signal conjunction + one-active-trade slot +
# thirds ladder, bar by bar, in Pine's per-bar order (armed state,
# trade exits, then final signal — a trade closing this bar blocks
# a new signal this bar, exactly as tradeSlotAvailable does).
# ----------------------------------------------------------------------

def _distances(p: MacdParams, atr_at_signal: float) -> tuple:
    """(stop_dist, [tp1, tp2, tp3] dists) for the risk model."""
    if p.risk_model == "ATR Based":
        atr_v = float(atr_at_signal) \
            if np.isfinite(atr_at_signal) else 0.0
        stop = max(atr_v * p.stop_atr_mult, 1e-9)
        tps = [stop * r for r in p.atr_tp_r]
    else:
        stop = p.fixed_stop_pips * p.xau_pip_size
        tps = [t * p.xau_pip_size for t in p.fixed_tp_pips]
    # Pine enforces a strictly increasing ladder.
    tps[1] = max(tps[1], tps[0] + 1e-9)
    tps[2] = max(tps[2], tps[1] + 1e-9)
    return stop, tps


def run_machine(o: np.ndarray, h: np.ndarray, l: np.ndarray,
                c: np.ndarray, p: MacdParams = DEFAULT_PARAMS,
                *, bias: np.ndarray | None = None,
                retest_long: np.ndarray | None = None,
                retest_short: np.ndarray | None = None,
                ind: dict | None = None) -> dict:
    """Run the engine over closed bars.

    ``bias`` (optional, per bar +1/-1/0) is the owner's H1+M15
    EMA200 direction gate: a LONG signal requires bias +1, SHORT
    requires -1.  ``retest_long``/``retest_short`` (optional bool
    per bar) gate entries on the M1 retest condition.  Absent
    arrays = gate off (the script-default configuration); the
    caller labels which configuration produced the numbers.
    Returns trades (closed), the still-open trade if any, every
    fired signal, and the end-of-frame dashboard state.
    """
    # Exact numeric arrays of equal length (round10): string
    # bars coerced into prices and mismatched arrays silently
    # truncated to a fabricated prefix.  Junk reads as an
    # empty frame (every series NaN/absent downstream).
    try:
        # Masked bars are absent bars (round12): asarray
        # drops the mask and the hidden value votes.
        raw = [] if any(isinstance(a, np.ma.MaskedArray)
                        for a in (o, h, l, c)) else [
            np.asarray(a) for a in (o, h, l, c)]
    except (TypeError, ValueError):
        raw = []
    if len(raw) != 4 or any(
            a.dtype.kind not in "fiu" or a.ndim != 1
            for a in raw) or len({len(a) for a in raw}) != 1:
        n_hint = max((len(a) for a in raw if a.ndim >= 1),
                     default=max(
                         (len(a) for a in (o, h, l, c)
                          if hasattr(a, "__len__")), default=0))
        o = h = l = c = np.full(n_hint, np.nan)
    else:
        o, h, l, c = [a.astype(float).copy() for a in raw]
    n = len(o)
    if n:
        sound = (np.isfinite(o) & np.isfinite(h)
                 & np.isfinite(l) & np.isfinite(c)
                 & (o > 0) & (h > 0) & (l > 0) & (c > 0)
                 & (h >= l))
        for arr in (o, h, l, c):
            arr[~sound] = np.nan
    def _gate_array(arr, kind):
        if arr is None:
            return None
        try:
            a = np.asarray(arr, dtype=float)
        except Exception:  # noqa: BLE001 — degenerate input is absent, never a crash
            return np.zeros(n, dtype=int if kind == "bias"
                            else bool)
        out = np.zeros(n, dtype=int if kind == "bias" else bool)
        m = min(n, len(a))
        if kind == "bias":
            vals = a[:m]
            out[:m] = np.where(vals == 1, 1,
                                np.where(vals == -1, -1, 0))
        else:
            out[:m] = np.isfinite(a[:m]) & (a[:m] != 0)
        return out
    bias = _gate_array(bias, "bias")
    retest_long = _gate_array(retest_long, "bool")
    retest_short = _gate_array(retest_short, "bool")
    ind = ind if ind is not None else compute_indicators(o, h, l, c, p)
    macd, hist = ind["macd"], ind["hist"]
    atr = ind["atr"]
    bull_raw = ind["bull_types"] != ""
    bear_raw = ind["bear_types"] != ""
    entry_score = ind["_entry_score"]
    # Entry score's trigger-context term depends on candidacy,
    # which in Momentum Confirmed mode depends on the armed state
    # — compute both candidate variants vectorized and pick per bar.
    bull_entry_cand = entry_score(1, bull_raw)
    bear_entry_cand = entry_score(-1, bear_raw)

    def composite(direction: int, entry: np.ndarray) -> np.ndarray:
        quality = ind["quality_bull" if direction == 1
                      else "quality_bear"]
        stage3 = quality if p.anti_chop_mode == "Off" else np.clip(
            quality * 0.75 + ind["regime"] * 0.25, 0.0, 100.0)
        return np.clip(stage3 * 0.70 + entry * 0.30, 0.0, 100.0)

    bull_comp_cand = composite(1, bull_entry_cand)
    bear_comp_cand = composite(-1, bear_entry_cand)

    sep_ratio = ind["hist_abs"] / np.maximum(
        np.nan_to_num(ind["base_hist"], nan=0.0), 1e-7)
    separation_pass = (not p.require_separation) | (
        sep_ratio >= p.min_separation_mult)
    abs_pass = (not p.use_abs_strength) | (
        ind["abs_strength"] >= p.min_abs_strength)
    anti_chop_pass = (p.anti_chop_mode == "Off") | (
        ind["regime"] >= _REGIME_MIN[p.anti_chop_mode])
    quality_min = _MODE_MIN[p.quality_mode]
    qual_min = _MODE_MIN[p.qualification_mode]

    # Trend bias (script's own engine; OFF by default — the
    # owner's H1+M15 EMA200 gate rides the ``bias`` array instead).
    bull_trend = np.ones(n, dtype=bool)
    bear_trend = np.ones(n, dtype=bool)
    if p.trend_mode != "Off":
        ema_t = _ema(c, p.trend_length)
        slope_bull = ema_t > np.concatenate(
            [np.full(p.trend_slope_lookback, np.nan),
             ema_t[:-p.trend_slope_lookback]])
        slope_bear = ema_t < np.concatenate(
            [np.full(p.trend_slope_lookback, np.nan),
             ema_t[:-p.trend_slope_lookback]])
        dist_req = atr * p.trend_buffer_atr
        chart_bull = (c > ema_t) & (c - ema_t >= dist_req) & (
            ~p.require_trend_slope | slope_bull)
        chart_bear = (c < ema_t) & (ema_t - c >= dist_req) & (
            ~p.require_trend_slope | slope_bear)
        if p.trend_mode == "Chart EMA":
            bull_trend, bear_trend = chart_bull, chart_bear
        else:
            # HTF EMA from confirmed higher-timeframe closes,
            # resampled from this frame by bar count ratio is not
            # knowable here; the runner/owner gate supplies bias.
            # Honest fallback: chart EMA (named in the record).
            bull_trend, bear_trend = chart_bull, chart_bear

    trades: list[dict] = []
    signals: list[dict] = []
    active: dict | None = None
    last_signal_bar = -10**9
    armed_dir = 0
    armed_bar = -10**9
    armed_type = ""
    last_result = "NONE"
    stats = {"closed": 0, "wins": 0, "losses": 0, "be": 0,
             "net_r": 0.0, "gross_profit_r": 0.0,
             "gross_loss_r": 0.0, "win_streak": 0, "loss_streak": 0,
             "max_win_streak": 0, "max_loss_streak": 0}

    for t in range(n):
        # --- armed state (Momentum Confirmed window) ---
        if bull_raw[t]:
            armed_dir, armed_bar = 1, t
            armed_type = str(ind["bull_types"][t])
        if bear_raw[t]:
            armed_dir, armed_bar = -1, t
            armed_type = str(ind["bear_types"][t])
        if armed_dir and t - armed_bar > p.confirmation_window:
            armed_dir, armed_type = 0, ""

        # --- trade exits (from the bar after entry) ---
        closed_this_bar = False
        if active is not None and t > active["signal_idx"]:
            d = active["direction"]
            stop_hit = (l[t] <= active["stop"] if d == 1
                        else h[t] >= active["stop"])
            tp_hit = [(h[t] >= tp if d == 1 else l[t] <= tp)
                      for tp in active["targets"]]
            close_stop = close_tp3 = False
            if stop_hit and p.same_bar_priority == "Stop First":
                close_stop = True
            else:
                for k in range(3):
                    if tp_hit[k] and not active["reached"][k]:
                        active["reached"][k] = True
                        active["reached_idx"][k] = t
                if active["reached"][2]:
                    close_tp3 = True
                elif stop_hit:
                    close_stop = True
            if close_stop or close_tp3:
                reached = sum(active["reached"])
                r_gross = sum(
                    active["tp_r"][k] for k in range(3)
                    if active["reached"][k]) / 3.0
                if close_stop:
                    r_gross -= (3 - reached) / 3.0
                r_net = r_gross - SPREAD / active["stop_dist"]
                reason = ("TP3" if close_tp3 else
                          "CLOSED_TP2" if reached == 2 else
                          "CLOSED_TP1" if reached == 1 else "SL")
                active.update(exit_idx=t, exit_reason=reason,
                              r_gross=round(r_gross, 4),
                              r_net=round(r_net, 4),
                              spread=float(SPREAD))
                trades.append(active)
                last_result = reason
                stats["closed"] += 1
                stats["net_r"] += r_net
                if r_net > 1e-4:
                    stats["wins"] += 1
                    stats["gross_profit_r"] += r_net
                    stats["win_streak"] += 1
                    stats["loss_streak"] = 0
                    stats["max_win_streak"] = max(
                        stats["max_win_streak"], stats["win_streak"])
                elif r_net < -1e-4:
                    stats["losses"] += 1
                    stats["gross_loss_r"] += abs(r_net)
                    stats["loss_streak"] += 1
                    stats["win_streak"] = 0
                    stats["max_loss_streak"] = max(
                        stats["max_loss_streak"], stats["loss_streak"])
                else:
                    stats["be"] += 1
                    stats["win_streak"] = stats["loss_streak"] = 0
                active = None
                closed_this_bar = True

        # --- final signal conjunction ---
        if not ind["ready"][t] or closed_this_bar \
                or active is not None:
            continue
        if t - last_signal_bar < p.cooldown_bars:
            continue
        for d in (1, -1):
            if p.signal_mode == "Early Trigger":
                candidate = bull_raw[t] if d == 1 else bear_raw[t]
                setup_type = str(ind["bull_types"][t] if d == 1
                                 else ind["bear_types"][t])
                entry_s = (bull_entry_cand[t] if d == 1
                           else bear_entry_cand[t])
                comp = (bull_comp_cand[t] if d == 1
                        else bear_comp_cand[t])
            else:
                aligned = (ind["bull_aligned"][t] if d == 1
                           else ind["bear_aligned"][t])
                hist_prev = hist[t - 1] if t else np.nan
                expanding = (hist[t] > hist_prev
                             and ind["slope"][t] > 0) if d == 1 else (
                                 hist[t] < hist_prev
                                 and ind["slope"][t] < 0)
                candidate = bool(armed_dir == d and t > armed_bar
                                 and aligned and expanding)
                setup_type = armed_type
                entry_s = (bull_entry_cand[t] if d == 1
                           else bear_entry_cand[t])
                comp = (bull_comp_cand[t] if d == 1
                        else bear_comp_cand[t])
            if not candidate:
                continue
            quality = (ind["quality_bull"][t] if d == 1
                       else ind["quality_bear"][t])
            if p.quality_mode != "Off" and quality < quality_min:
                continue
            if not anti_chop_pass[t] or not abs_pass[t] \
                    or not separation_pass[t]:
                continue
            if p.qualification_mode != "Off" and entry_s < qual_min:
                continue
            if p.zero_line_filter == "Trend Direction" and (
                    macd[t] <= 0 if d == 1 else macd[t] >= 0):
                continue
            if not (bull_trend[t] if d == 1 else bear_trend[t]):
                continue
            if bias is not None and int(bias[t]) != d:
                continue
            retest = retest_long if d == 1 else retest_short
            if retest is not None and not retest[t]:
                continue
            if p.candle_mode == "Directional":
                if not (c[t] > o[t] if d == 1 else c[t] < o[t]):
                    continue
            else:  # Strong Close
                body = ind["bull_body"][t] if d == 1 \
                    else ind["bear_body"][t]
                loc = ind["bull_close_loc"][t] if d == 1 \
                    else ind["bear_close_loc"][t]
                if body < p.min_body_ratio \
                        or loc < p.min_close_location:
                    continue
            persist = (ind["bull_persist"][t] if d == 1
                       else ind["bear_persist"][t])
            if p.require_persistence \
                    and persist < p.min_persistence_bars:
                continue
            # Fire: entry at this bar's close.
            entry = float(c[t])
            stop_dist, tp_dists = _distances(p, float(atr[t]))
            active = {
                "signal_idx": t, "direction": d,
                "setup_type": setup_type,
                "entry": entry,
                "stop": entry - d * stop_dist,
                "targets": [entry + d * x for x in tp_dists],
                "stop_dist": stop_dist,
                "tp_r": [x / stop_dist for x in tp_dists],
                "reached": [False, False, False],
                "reached_idx": [None, None, None],
                "score": round(float(comp), 2),
                "grade": grade_of(float(comp)),
                "quality": round(float(quality), 2),
                "regime": round(float(ind["regime"][t]), 2),
                "regime_state": regime_state_of(
                    float(ind["regime"][t])),
                "entry_score": round(float(entry_s), 2),
                "atr": float(atr[t]),
                "bias": int(bias[t]) if bias is not None else 0,
            }
            signals.append(active)
            last_signal_bar = t
            armed_dir, armed_type = 0, ""
            break

    # Dashboard end state (the Pine mini dashboard rows).
    if n == 0:
        return {"trades": trades, "open_trade": None,
                "signals": signals, "stats": stats,
                "dashboard": {
                    "momentum": "NEUTRAL", "trend": "OFF",
                    "regime": "OFF", "regime_score": 0.0,
                    "trade": "WAITING", "last": last_result,
                    "protection": (
                        "XAUUSD VERIFIED"
                        if p.risk_model == "XAUUSD Fixed Pips"
                        else "ATR MODE"),
                    "bias": 0},
                "indicators": ind}
    t = n - 1
    if ind["bull_aligned"][t] and ind["bull_expand"][t]:
        momentum = "STRONG LONG"
    elif ind["bull_aligned"][t]:
        momentum = "LONG"
    elif ind["bear_aligned"][t] and ind["bear_expand"][t]:
        momentum = "STRONG SHORT"
    elif ind["bear_aligned"][t]:
        momentum = "SHORT"
    else:
        momentum = "NEUTRAL"
    dashboard = {
        "momentum": momentum,
        "trend": ("OFF" if p.trend_mode == "Off" else
                  "BULLISH" if bull_trend[t] else
                  "BEARISH" if bear_trend[t] else "NEUTRAL"),
        "regime": ("OFF" if p.anti_chop_mode == "Off" else
                   regime_state_of(float(ind["regime"][t]))),
        "regime_score": round(float(ind["regime"][t]), 1),
        "trade": ("WAITING" if active is None else
                  ("LONG" if active["direction"] == 1 else "SHORT")
                  + " • " + ("TP2 REACHED" if active["reached"][1]
                             else "TP1 REACHED"
                             if active["reached"][0] else "ACTIVE")),
        "last": last_result,
        "protection": ("XAUUSD VERIFIED"
                       if p.risk_model == "XAUUSD Fixed Pips"
                       else "ATR MODE"),
        "bias": int(bias[t]) if bias is not None else 0,
    }
    return {"trades": trades, "open_trade": active,
            "signals": signals, "stats": stats,
            "dashboard": dashboard, "indicators": ind}


def dashboard_line(dashboard: dict) -> str:
    """One plain-words line for the status hub."""
    # Producer vocabulary only (round10): forged dashboard
    # fields were echoed unbounded into the status hub
    # (newline/secret injection), and a lying bias/score
    # coerced into a direction/grade.
    if type(dashboard) is not dict:
        dashboard = {}

    def _word(key, allowed, default):
        v = dashboard.get(key, default)
        return v if type(v) is str and v in allowed else default

    bias = dashboard.get("bias", 0)
    bias_word = {1: "long (H1+M15 above EMA200)",
                 -1: "short (H1+M15 below EMA200)",
                 0: "no direction (H1/M15 disagree)"}[
                     bias if type(bias) is int
                     and bias in (1, -1, 0) else 0]
    score = _exact_score(dashboard.get("regime_score", 0))
    score = score if score is not None \
        and 0.0 <= score <= 100.0 else 0.0
    momentum = _word("momentum",
                     ("STRONG LONG", "LONG", "STRONG SHORT",
                      "SHORT", "NEUTRAL"), "NEUTRAL")
    regime = _word("regime",
                   ("OFF", "TRENDING", "DEVELOPING", "CHOP"),
                   "OFF")
    trade = _word("trade",
                  ("WAITING", "LONG \u2022 ACTIVE",
                   "SHORT \u2022 ACTIVE",
                   "LONG \u2022 TP1 REACHED",
                   "SHORT \u2022 TP1 REACHED",
                   "LONG \u2022 TP2 REACHED",
                   "SHORT \u2022 TP2 REACHED"), "WAITING")
    last = _word("last",
                 ("NONE", "TP3", "CLOSED_TP2", "CLOSED_TP1",
                  "SL"), "NONE")
    return (f"MACD engine: momentum {momentum}, "
            f"regime {regime} ({score:.0f}), "
            f"bias {bias_word}, trade {trade}, last {last}")


# ----------------------------------------------------------------------
# Owner's method (2026-12-12): H1+M15 EMA200 direction, M1 entries
# on the retest.  "H1 candle above EMA200 = buy bias; M15 candle
# above EMA200 = buy bias.  Both above = we have a direction."
# ----------------------------------------------------------------------

def _ema200_side(df: pd.DataFrame, period_minutes: int,
                 entry_close_times: pd.DatetimeIndex) -> np.ndarray:
    """Per entry-bar side (+1/-1/0) of the last COMPLETED bar of
    ``df`` versus its EMA200.  A higher-timeframe bar counts only
    once it has closed (open + period <= entry bar close) — the
    confirmed-values rule, no lookahead."""
    out_len = len(entry_close_times)
    if type(period_minutes) not in (int, float) \
            or not 0 < period_minutes <= 1440:
        return np.zeros(out_len, dtype=int)
    try:
        if df["close"].dtype.kind not in "fiu":
            return np.zeros(out_len, dtype=int)
        close = df["close"].to_numpy(dtype=float).copy()
        index = df.index
    except Exception:  # noqa: BLE001 — degenerate input is absent, never a crash
        return np.zeros(out_len, dtype=int)
    close[~(np.isfinite(close) & (close > 0))] = np.nan
    ema = _ema(close, 200)
    side = np.where(np.isfinite(ema) & (close > ema), 1,
                    np.where(np.isfinite(ema) & (close < ema), -1, 0))
    try:
        completion = index + pd.Timedelta(
            minutes=float(period_minutes))
        comp_ns = pd.DatetimeIndex(completion).asi8
        q_ns = pd.DatetimeIndex(entry_close_times).asi8
    except Exception:  # noqa: BLE001 — degenerate input is absent, never a crash
        return np.zeros(out_len, dtype=int)
    nat = np.iinfo(np.int64).min
    keep = comp_ns != nat
    if not keep.any():
        return np.zeros(out_len, dtype=int)
    order = np.argsort(comp_ns[keep], kind="stable")
    comp_sorted = comp_ns[keep][order]
    side_sorted = side[keep][order]
    pos = np.searchsorted(comp_sorted, q_ns, side="right") - 1
    out = np.zeros(out_len, dtype=int)
    valid = (pos >= 0) & (q_ns != nat)
    out[valid] = side_sorted[pos[valid]]
    return out


def bias_series(entry_df: pd.DataFrame, h1_df: pd.DataFrame,
                m15_df: pd.DataFrame,
                entry_minutes: int = 1) -> np.ndarray:
    """+1 when H1 AND M15 last completed candles are both above
    their EMA200, -1 when both below, else 0 (no direction)."""
    if type(entry_minutes) not in (int, float) \
            or not 0 < entry_minutes <= 1440:
        return np.zeros(len(entry_df), dtype=int)
    # Foreign-scale bias frames never vote (round12): an FX
    # H1 beside gold entry bars is not this market's bias.
    try:
        def _med(df):
            if df["close"].dtype.kind not in "fiu":
                return None
            vals = df["close"].to_numpy(dtype=float)
            vals = vals[np.isfinite(vals) & (vals > 0)]
            return float(np.median(vals)) if len(vals) else None
        entry_med = _med(entry_df)
        for bias_df in (h1_df, m15_df):
            med = _med(bias_df)
            if entry_med is None or med is None \
                    or not 0.5 * entry_med <= med <= 2.0 * entry_med:
                return np.zeros(len(entry_df), dtype=int)
    except Exception:  # noqa: BLE001 - degenerate absent
        return np.zeros(len(entry_df), dtype=int)
    entry_close = entry_df.index + pd.Timedelta(
        minutes=float(entry_minutes))
    h1_side = _ema200_side(h1_df, 60, entry_close)
    m15_side = _ema200_side(m15_df, 15, entry_close)
    return np.where((h1_side == 1) & (m15_side == 1), 1,
                    np.where((h1_side == -1) & (m15_side == -1),
                             -1, 0))


def retest_series(o: np.ndarray, h: np.ndarray, l: np.ndarray,
                  c: np.ndarray, atr: np.ndarray, *,
                  window: int = 30,
                  tolerance_atr: float = 0.25) -> tuple:
    """M1 retest condition, defined precisely (owner: "buy signal
    on M1, taken when price retests on the 1min"; the screenshots
    plot EMA200 on the 1m chart — the line price retests).

    Long retest at bar t: within the previous ``window`` bars
    price came back to the M1 EMA200 (low <= EMA200 +
    tolerance_atr * ATR) and bar t closes back above EMA200 —
    the pullback touched the line and held.  Short mirror.
    Returns (retest_long, retest_short) bool arrays."""
    if any(isinstance(a, np.ma.MaskedArray)
           for a in (o, h, l, c, atr)):
        n0 = min((len(a) for a in (h, l, c, atr)
                  if hasattr(a, "__len__")), default=0)
        return (np.zeros(n0, dtype=bool),
                np.zeros(n0, dtype=bool))
    try:
        raw = [np.asarray(a) for a in (h, l, c, atr)]
    except (TypeError, ValueError):
        raw = []
    if len(raw) != 4 or any(a.dtype.kind not in "fiu"
                            or a.ndim != 1 for a in raw):
        n0 = max((len(a) for a in raw if a.ndim >= 1),
                 default=0)
        return (np.zeros(n0, dtype=bool),
                np.zeros(n0, dtype=bool))
    h, l, c, atr = [a.astype(float).copy() for a in raw]
    n = min(len(c), len(h), len(l), len(atr))
    c, h, l, atr = c[:n], h[:n], l[:n], atr[:n]
    if isinstance(window, bool) \
            or not isinstance(window, (int, np.integer)) \
            or window < 1 \
            or not np.isfinite(tolerance_atr) \
            or tolerance_atr < 0:
        return (np.zeros(n, dtype=bool),
                np.zeros(n, dtype=bool))
    c[~(np.isfinite(c) & (c > 0))] = np.nan
    ema = _ema(c, 200)
    tol = tolerance_atr * np.where(
        np.isfinite(atr) & (atr > 0), atr, np.nan)
    touched_long = np.isfinite(ema) & np.isfinite(tol) \
        & np.isfinite(l) & (l > 0) & (l <= ema + tol)
    touched_short = np.isfinite(ema) & np.isfinite(tol) \
        & np.isfinite(h) & (h > 0) & (h >= ema - tol)

    def recent(touched: np.ndarray) -> np.ndarray:
        # Any touch in bars [t-window, t-1].
        cs = np.concatenate([[0], np.cumsum(touched.astype(int))])
        out = np.zeros(len(c), dtype=bool)
        for t in range(len(c)):
            lo = max(0, t - window)
            out[t] = cs[t] - cs[lo] > 0
        return out

    retest_long = recent(touched_long) & np.isfinite(ema) \
        & (c > ema)
    retest_short = recent(touched_short) & np.isfinite(ema) \
        & (c < ema)
    return retest_long, retest_short


def _arrays(df: pd.DataFrame):
    try:
        return (df["open"].to_numpy(dtype=float),
                df["high"].to_numpy(dtype=float),
                df["low"].to_numpy(dtype=float),
                df["close"].to_numpy(dtype=float))
    except Exception:  # noqa: BLE001 — degenerate input is absent, never a crash
        empty = np.zeros(0)
        return empty, empty, empty, empty


class MacdMomentumPlaybook(Playbook):
    name = "macd_momentum"
    description = (
        "MACD Momentum Entry Engine [trade_w_samet] (owner-shared "
        "2026-12-12): MACD 12/26/9 four setup triggers behind "
        "Strict quality/regime/qualification score gates, "
        "composite score + grade, thirds ladder SL $10 / TP "
        "$5/$10/$15, one active trade — gated by the owner's "
        "H1+M15 EMA200 direction with M1 retest entries"
    )
    live = True
    # The Strict score gates are the filter; the composite score
    # ranks and grades, it does not re-gate.
    live_threshold = 0.0
    context_description = (
        "XAUUSD M1 entries.  Direction from H1+M15 EMA200 "
        "alignment (both above = longs only, both below = shorts "
        "only, disagreement = no direction); entry on the M1 "
        "retest of EMA200 with a qualified MACD-engine trigger; "
        "SL/TP from the engine's fixed-pips ladder.  Measured on "
        "the 2026-12-11 MT5 export — see the evidence map for the "
        "numbers and the floor interaction."
    )
    session_scope = "any"
    hunting_ground = HuntingGround()
    regime_scope = "both"  # anti-chop regime gate is its own scope

    def __init__(self, params: MacdParams = DEFAULT_PARAMS, *,
                 use_bias_gate: bool = True,
                 use_retest: bool = True,
                 retest_window: int = 30) -> None:
        self.params = params
        self.use_bias_gate = use_bias_gate
        self.use_retest = use_retest
        self.retest_window = retest_window
        self._h1_df: pd.DataFrame | None = None
        self._m15_df: pd.DataFrame | None = None
        self._last_dashboard: dict | None = None

    def set_bias_frames(self, h1_df, m15_df) -> None:
        """Thread the REAL H1/M15 frames for the EMA200 direction
        gate (the levels_h4 set_formation pattern).  Without them
        the bias gate cannot be measured and candidates() runs
        the engine-only configuration, labelled as such."""
        self._h1_df = h1_df
        self._m15_df = m15_df

    def _run(self, df: pd.DataFrame) -> dict:
        o, h, l, c = _arrays(df)
        ind = compute_indicators(o, h, l, c, self.params)
        bias = None
        if self.use_bias_gate and self._h1_df is not None \
                and self._m15_df is not None \
                and len(self._h1_df) and len(self._m15_df):
            bias = bias_series(df, self._h1_df, self._m15_df)
        retest_long = retest_short = None
        if self.use_retest:
            retest_long, retest_short = retest_series(
                o, h, l, c, ind["atr"], window=self.retest_window)
        result = run_machine(o, h, l, c, self.params, bias=bias,
                             retest_long=retest_long,
                             retest_short=retest_short, ind=ind)
        result["bias_gated"] = bias is not None
        self._last_dashboard = result["dashboard"]
        return result

    def dashboard_state(self, df: pd.DataFrame) -> dict:
        """The Pine mini-dashboard rows at the frame's last bar."""
        return self._run(df)["dashboard"]

    # ------------------------------------------------------- batch path
    def candidates(self, ctx: EngineContext) -> list[Candidate]:
        """One candidate per fired trade (closed, plus the
        still-open one marked ``open`` so the desk-native route
        executes a fresh signal promptly instead of after its
        simulated exit)."""
        df = ctx.df
        result = self._run(df)
        rows = list(result["trades"])
        if result["open_trade"] is not None:
            rows.append(result["open_trade"])
        out: list[Candidate] = []
        for tr in rows:
            t = tr["signal_idx"]
            d = tr["direction"]
            is_open = "exit_reason" not in tr
            reached = sum(tr["reached"])
            # Trade dict rounds r_net/r_gross to 4dp; the
            # candidate carries exact gross - SPREAD/stop_dist
            # so the producer stamp coheres (diff < 5e-5R).
            # Closed gross: banked thirds, minus the unbanked
            # remainder on any stop close — SL and
            # CLOSED_TP1/CLOSED_TP2 alike (run_machine rule;
            # only TP3 keeps the full banked sum).
            r_gross = sum(tr["tp_r"][k] for k in range(3)
                          if tr["reached"][k]) / 3.0
            if is_open:
                exit_idx = len(df) - 1
                exit_reason = "open"
            else:
                if tr["exit_reason"] != "TP3":
                    r_gross -= (3 - sum(tr["reached"])) / 3.0
                exit_idx = tr["exit_idx"]
                exit_reason = tr["exit_reason"]
            _spread = float(tr.get("spread", SPREAD)) \
                if not is_open else float(SPREAD)
            r_net = r_gross - _spread / tr["stop_dist"]
            sig = GoldenSignal(
                index=t, timestamp=df.index[t], direction=d,
                score=tr["score"], kind="macd_momentum",
                factors=[f"macd_{tr['setup_type'].lower()}"
                         .replace(" ", "_"),
                         f"grade_{tr['grade'].lower()}",
                         f"regime_{tr['regime_state'].lower()}"],
                entry_zone=(tr["entry"], tr["entry"]),
                entry_ref=tr["entry"], invalidation=tr["stop"],
                targets=list(tr["targets"]), atr=float(tr["atr"]),
            )
            atr_v = float(tr["atr"])
            inv_x = tr["stop_dist"] / atr_v if atr_v > 0 else 0.0
            tgt_x = (abs(tr["targets"][0] - tr["entry"]) / atr_v
                     if atr_v > 0 else 0.0)
            context = {
                "setup_type": tr["setup_type"], "grade": tr["grade"],
                "score": tr["score"], "quality": tr["quality"],
                "regime": tr["regime"],
                "regime_state": tr["regime_state"],
                "entry_score": tr["entry_score"],
                "entry": tr["entry"], "stop": tr["stop"],
                "targets": list(tr["targets"]), "direction": d,
                "bias": tr["bias"],
                "bias_gated": result["bias_gated"],
                "retest_gated": self.use_retest,
                "risk_model": self.params.risk_model,
                "reached": reached,
                "floor_inv_x": round(inv_x, 3),
                "floor_tgt_x": round(tgt_x, 3),
                "macd_engine": {
                    "setup": tr["setup_type"],
                    "grade": tr["grade"], "score": tr["score"],
                    "quality": tr["quality"],
                    "regime": f"{tr['regime_state']} "
                              f"({tr['regime']:.0f})",
                    "entry_score": tr["entry_score"],
                    "bias": {1: "long — H1+M15 above EMA200",
                             -1: "short — H1+M15 below EMA200",
                             0: "engine-only (no bias frames)"}[
                                 tr["bias"]],
                },
            }
            sig.live_context = dict(context)
            side = "LONG" if d == 1 else "SHORT"
            thesis = (
                f"macd_momentum {side} {tr['grade']} "
                f"{tr['score']:.0f} ({tr['setup_type'].lower()}): "
                f"quality {tr['quality']:.0f}, regime "
                f"{tr['regime_state'].lower()} {tr['regime']:.0f}, "
                f"entry score {tr['entry_score']:.0f}; entry "
                f"{tr['entry']:.2f}, stop {tr['stop']:.2f}, TP "
                f"{tr['targets'][0]:.2f}/{tr['targets'][1]:.2f}/"
                f"{tr['targets'][2]:.2f} in thirds; floor legs inv "
                f"{inv_x:.2f}x / TP1 {tgt_x:.2f}x ATR; exit "
                f"{exit_reason} {r_net:+.3f}R net"
            )
            out.append(Candidate(
                playbook=self.name,
                outcome=Outcome(
                    signal=sig, entry_index=t, exit_index=exit_idx,
                    exit_reason=exit_reason, r_net=r_net,
                    hold_bars=exit_idx - t,
                    tp1_taken=bool(tr["reached"][0]),
                    tp2_taken=bool(tr["reached"][1]),
                    r_gross=float(r_gross),
                    r_risk_usd=float(tr["stop_dist"]),
                    precharged_spread_usd=_spread),
                base_score=tr["score"], thesis=thesis,
                context=context))
        return out

    def check_live_signal(self, signal, ctx: EngineContext,
                          context: dict | None = None) -> tuple[bool, str]:
        ok, reason = instrument_ok(
            ctx, VALIDATED_INSTRUMENTS, "XAUUSD")
        if not ok:
            return False, (
                reason + " — the fixed-pips ladder is "
                "gold-only by construction")
        ok, reason = signal_sane(signal, ctx)
        if not ok:
            return False, reason
        ok, reason = strict_band_ok(signal, ctx)
        if not ok:
            return False, reason
        c = context_of(signal, context)
        need = ("entry", "stop", "targets", "direction", "score",
                "grade", "setup_type")
        missing = [k for k in need if k not in c]
        if missing:
            return False, f"missing setup facts: {missing}"
        ok, reason = facts_match_signal(signal, c)
        if not ok:
            return False, reason
        d = direction_of(c["direction"])
        entry, stop = fin_pos(c["entry"]), fin_pos(c["stop"])
        raw_targets = c["targets"]
        targets = [fin_pos(x) for x in raw_targets] \
            if isinstance(raw_targets, (list, tuple)) else [None]
        score = fin(c["score"])
        if entry is None or stop is None or score is None \
                or any(t is None for t in targets) \
                or not isinstance(c["grade"], str) or not c["grade"] \
                or not isinstance(c["setup_type"], str) \
                or not c["setup_type"]:
            return False, "setup facts degenerate"
        if len(targets) != 3:
            return False, f"ladder must carry 3 targets, got {targets}"
        risk = (entry - stop) * d
        if risk <= 0:
            return False, f"stop on the wrong side (risk {risk:.2f})"
        if any((t - entry) * d <= 0 for t in targets) or any(
                (targets[i + 1] - targets[i]) * d <= 0
                for i in range(len(targets) - 1)):
            return False, "ladder targets not ordered ahead of entry"
        if self.params.risk_model == "XAUUSD Fixed Pips":
            want_stop = (self.params.fixed_stop_pips
                         * self.params.xau_pip_size)
            if abs(risk - want_stop) > 0.01:
                return False, (
                    f"risk {risk:.2f} != fixed ${want_stop:.2f} — "
                    f"the validated ladder has a fixed stop")
            for k, pips in enumerate(self.params.fixed_tp_pips):
                want = pips * self.params.xau_pip_size
                got = (targets[k] - entry) * d
                if abs(got - want) > 0.01:
                    return False, (
                        f"TP{k + 1} distance {got:.2f} != "
                        f"${want:.2f} (fixed ladder)")
        bias_v = direction_of(c.get("bias", 0))
        if c.get("bias_gated") and bias_v != d:
            return False, (
                "bias gate on but signal direction disagrees with "
                "the H1+M15 EMA200 direction — scanner regression")
        return True, ""

    # ------------------------------------------------------- live path
    def live_signal(self, states: list, t: int, df=None) -> list:
        """Signal fired at closed bar ``t`` (stateless recompute —
        parity with the batch machine by construction)."""
        if df is None or t < 0 or t >= len(df):
            return []
        result = self._run(df.iloc[:t + 1])
        out = []
        for tr in result["signals"]:
            if tr["signal_idx"] != t:
                continue
            sig = GoldenSignal(
                index=t, timestamp=df.index[t],
                direction=tr["direction"], score=tr["score"],
                kind="macd_momentum",
                factors=[f"macd_{tr['setup_type'].lower()}"
                         .replace(" ", "_")],
                entry_zone=(tr["entry"], tr["entry"]),
                entry_ref=tr["entry"], invalidation=tr["stop"],
                targets=list(tr["targets"]), atr=float(tr["atr"]))
            sig.live_context = {
                "setup_type": tr["setup_type"], "grade": tr["grade"],
                "score": tr["score"], "quality": tr["quality"],
                "regime": tr["regime"],
                "regime_state": tr["regime_state"],
                "entry_score": tr["entry_score"],
                "entry": tr["entry"], "stop": tr["stop"],
                "targets": list(tr["targets"]),
                "direction": tr["direction"], "bias": tr["bias"],
                "bias_gated": result["bias_gated"],
                "retest_gated": self.use_retest,
                "risk_model": self.params.risk_model,
            }
            out.append(sig)
        return out
