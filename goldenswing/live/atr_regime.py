"""Dynamic ATR Regime: the engine adapts to volatility,
never static thresholds.

Baseline ATR: rolling median H4 ATR14 over the last 100 H4
bars.  Current ATR: H4 ATR14 now.  Ratio = current /
baseline.

Volatility regimes (ratio):
- NORMAL: < 1.25
- ELEVATED: 1.25-1.5
- HIGH: > 1.5
- EXTREME: > 2.0

All ATR-based thresholds scale with CURRENT ATR, never
fixed $: POI band = 0.5 x current ATR, SL buffer = 0.25 x
current ATR, sweep wick >= 0.25 x current ATR, displacement
>= 1.5 x current ATR, FVG >= 0.25 x current ATR.  No
hardcoded $ stops.

HIGH volatility (> 1.5x) tightens the demand:
- Displacement threshold raises 1.5 -> 1.75 x current ATR
  (demand > 1.75x to separate institutional from retail
  panic).
- Volume validation raises 1.5x -> 2.0x average.
- Confirmation window M15 -> M5 fast path.
- POI band / SL buffer stay 0.5x / 0.25x current ATR
  (wider in $, same in ATR).

PRE-ENTRY (setup not yet filled), baseline $15 -> $25,
mid-risk entry:
- SL buffer = 0.25 x current ATR = 0.25 x $25 = $6.25
  (vs $3.75 at baseline).  SL = min(sweep, FVG, CHoCH) -
  $6.25 (long).  SL distance = entry-to-sweep + buffer.
  Size = risk / SL distance, so lots get SMALLER (risk
  fixed, wider SL -> fewer lots).
- Time-stop = baseline_time_stop / ratio, clamped:
  8 / 1.67 = 4.8 -> 5 H1 bars (mid-risk).  GREEN 12 ->
  7 H1.  RED 6 -> 4 H1.  Never below 3 H1, never above
  baseline.
- TPs in R stay the same (R is SL distance, R scales
  with ATR), but in $ they are wider.  TP before an
  opposing zone still respects opposing - 0.1 ATR buffer
  (buffer also scales with current ATR).
- Displacement 1.75x current ATR, volume >= 2.0x avg,
  M5 fast path.

IN-TRADE (already open, ATR jumps):
- SL NEVER widens / NEVER moves against the trade.  The
  original SL stays at its entry-time buffer.  Do NOT move
  SL further away to chase volatility.
- Time-stop SHORTENS dynamically: remaining = max(1,
  new_total - elapsed).  If elapsed >= new total, exit at
  the next tick.
- Trailing TIGHTENS: trailing step 0.5 ATR -> 0.25 ATR
  (current ATR), trail behind M5 structure (not H1).
- TPs stay (do not move TPs further away on an ATR jump).
- Breakeven EARLY: if ATR HIGH and the trade is +0.5R or
  more, move SL to breakeven early (not waiting +1R).
"""

from __future__ import annotations

import copy
import math

import numpy as np
import pandas as pd

from .atr import atr_series as _wilder_atr_series

NORMAL_MAX = 1.25
ELEVATED_MAX = 1.5
HIGH_MAX = 2.0
BASELINE_BARS = 100
ATR_PERIOD = 14
DISP_MIN_NORMAL = 1.5
DISP_MIN_HIGH = 1.75
VOLUME_SPIKE_NORMAL = 1.5
VOLUME_SPIKE_HIGH = 2.0
TIME_STOP_MIN_H1 = 3
EARLY_BREAKEVEN_R = 0.5


def _num(value) -> float | None:
    """Finite float or None; bool/np.bool_/string is not an ATR
    read (finite_or parsed "5" and np.True_ as measurements)."""
    # Exact plain / numpy scalars only: a float subclass
    # whose __float__ claims 10 while its value is 999 is
    # not a measurement (intel6b).
    if type(value) not in (int, float) and not (
            isinstance(value, (np.integer, np.floating))
            and type(value).__module__ == "numpy"):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return out if math.isfinite(out) else None


def wilder_atr_series(frame) -> pd.Series:
    """Per-bar Wilder ATR(14) series — the ONE ruler for the regime
    baseline (re-calibrated 2026-12-11, see
    ``gs-atr-recalib-verify/LANE_RECORD.md``: the Wilder/legacy
    baseline medians agree to ~1-3%, regime labels agree 94-97%
    at unchanged thresholds, so the switch is safe).

    Same contract as the old legacy series: bars before ``ATR_PERIOD
    - 1`` are NaN (unmeasured), so consumers' ``.dropna()`` keeps
    working exactly as before.
    """
    if not isinstance(frame, pd.DataFrame) or len(frame) < 2 \
            or not all(
            col in frame for col in ("high", "low", "close")) \
            or frame.columns.duplicated().any() \
            or any(frame[col].dtype.kind not in "fiu"
                   for col in ("high", "low", "close")):
        # String/bool columns coerced under dtype=float and a
        # duplicate column crashed the seam; both are absent.
        return pd.Series(dtype=float)
    h = frame["high"].to_numpy(dtype=float)
    l = frame["low"].to_numpy(dtype=float)
    c = frame["close"].to_numpy(dtype=float)
    # Impossible bars (non-finite/non-positive/high<low/close
    # outside) carry no ATR: NaN them so they cannot mint a
    # baseline. Wilder recursion over NaN stays NaN-honest via
    # atr_series' own finite handling; dropna() then excludes.
    if isinstance(frame.index, pd.DatetimeIndex) and (
            frame.index.hasnans
            or frame.index.has_duplicates
            or not frame.index.is_monotonic_increasing
            or (len(frame) > 1
                and (frame.index[-128:][1:]
                     - frame.index[-128:][:-1]).max()
                > pd.Timedelta(days=14))):
        # Reversed/duplicate/spliced clocks: ATR over bars in
        # no order minted a baseline (intel6b).
        return pd.Series(dtype=float)
    sound = (np.isfinite(h) & np.isfinite(l) & np.isfinite(c)
             & (h > 0) & (l > 0) & (c > 0) & (h >= l)
             & (c >= l) & (c <= h)
             & (l >= 0.01) & (h <= 1e7))
    if not sound.all():
        h = np.where(sound, h, np.nan)
        l = np.where(sound, l, np.nan)
        c = np.where(sound, c, np.nan)
    out = _wilder_atr_series(h, l, c)
    out[:ATR_PERIOD - 1] = np.nan
    return pd.Series(out, index=frame.index)


def baseline_atr(h4_frame) -> float:
    """Rolling median H4 ATR14 over the last 100 H4 bars (Wilder)."""
    s = wilder_atr_series(h4_frame)
    window = s.tail(BASELINE_BARS).dropna()
    # Coverage: the baseline is a median over the last 100
    # H4 bars. One ATR sample (14 bars) or a dropna reaching
    # far behind the window counted partial coverage whole
    # (intel6b); under 80 measured values in the window the
    # baseline is unmeasured (0 -> HIGH, never NORMAL).
    if len(window) < 80:
        return 0.0
    return float(window.median())


def atr_regime(current_atr: float, baseline: float) -> dict:
    """Volatility regime from current vs baseline ATR."""
    # Corrupt (bool/negative/non-finite) or missing ATR is
    # UNMEASURED volatility, never a fabricated NORMAL with
    # loosened thresholds off a fake read: it is treated as
    # HIGH (tightened demand, fast path) until a real baseline
    # proves otherwise. Ratio stays None — no measurement was
    # made, and a sentinel number would be journaled as one.
    cur_v, base_v = _num(current_atr), _num(baseline)
    # Absurd magnitudes (1e308 vs 1e308, 1e-300 vs 1e-300)
    # ratioed to a fabricated NORMAL calm (intel6b).
    if cur_v is None or base_v is None \
            or not 1e-4 <= cur_v <= 1e6 \
            or not 1e-4 <= base_v <= 1e6:
        return {"ratio": None, "regime": "HIGH",
                "current": cur_v if cur_v
                and 1e-4 <= cur_v <= 1e6 else None,
                "baseline": base_v if base_v
                and 1e-4 <= base_v <= 1e6 else None,
                "log": "ATR regime: HIGH (unmeasured ATR/baseline"
                       " — treated HIGH, never NORMAL)"}
    current_atr, baseline = cur_v, base_v
    ratio = current_atr / baseline
    if ratio > HIGH_MAX:
        regime = "EXTREME"
    elif ratio > ELEVATED_MAX:
        regime = "HIGH"
    elif ratio >= NORMAL_MAX:
        regime = "ELEVATED"
    else:
        regime = "NORMAL"
    return {"ratio": ratio, "regime": regime,
            "current": current_atr, "baseline": baseline,
            "log": (f"ATR regime: {regime}, ratio {ratio:.2f}x, "
                    f"current ${current_atr:.2f} vs baseline "
                    f"${baseline:.2f}")}


def scaled_thresholds(regime: str) -> dict:
    """HIGH/EXTREME demand more: displacement 1.75x, volume
    2.0x, M5 fast path.  NORMAL/ELEVATED keep 1.5x / 1.5x /
    M15."""
    # Unknown regime is not NORMAL: junk read the loosest
    # thresholds (1.5/1.5/no fast path). Unmeasured volatility
    # demands the HIGH bar until it proves otherwise.
    high = type(regime) is not str \
        or regime not in ("NORMAL", "ELEVATED")
    return {"disp_min_atr": DISP_MIN_HIGH if high
            else DISP_MIN_NORMAL,
            "volume_spike_min": VOLUME_SPIKE_HIGH if high
            else VOLUME_SPIKE_NORMAL,
            "fast_path": high}


def scaled_time_stop(baseline_h1: int, ratio: float) -> int:
    """Time-stop = baseline / ratio, clamped: never below 3
    H1, never above baseline.  8 / 1.67 -> 5, 12 / 1.67 ->
    7, 6 / 1.67 -> 4."""
    base_v = _num(baseline_h1)
    if base_v is None or base_v != int(base_v):
        return 0
    baseline_h1 = int(base_v)
    if baseline_h1 <= 0 or baseline_h1 > 1000:
        return 0
    # Unmeasured ratio (nan/inf/str/bool/<=0) is not ratio 1.0:
    # volatility nobody measured gets the SHORTEST stop, never
    # the full baseline handed back as if calm were proven.
    ratio = _num(ratio)
    if ratio is None or ratio <= 0:
        return min(TIME_STOP_MIN_H1, baseline_h1)
    if ratio <= 1.0:
        return baseline_h1
    scaled = int(round(baseline_h1 / ratio))
    # Floor is 3 H1 but NEVER above baseline: a 2-bar baseline
    # scaled by high vol must shorten, not lengthen to 3.
    floor = min(TIME_STOP_MIN_H1, baseline_h1)
    return max(floor, min(baseline_h1, scaled))


def remaining_time_stop(elapsed_h1: int, new_total_h1: int) -> int:
    """Remaining time-stop after an in-trade ATR jump: max(1,
    new_total - elapsed).  0 means the stop already passed
    the new total -> exit at the next tick."""
    # Unmeasured elapsed is not zero elapsed: finite_or's inf
    # default is itself non-finite and collapses to 0.0, which
    # handed back the full stop (battery13).  Corrupt elapsed
    # means the stop is treated as already passed.
    elapsed_v = _num(elapsed_h1)
    total_v = _num(new_total_h1)
    # Negative/fractional elapsed is corrupt, not zero
    # elapsed handing back the full stop (intel6b).
    if elapsed_v is None or total_v is None \
            or elapsed_v < 0 or elapsed_v != int(elapsed_v) \
            or total_v != int(total_v) or total_v > 1000:
        return 0
    elapsed_h1 = elapsed_v
    new_total_h1 = total_v
    if new_total_h1 <= 0:
        return 0
    if elapsed_h1 >= new_total_h1:
        return 0
    return max(1, int(new_total_h1 - elapsed_h1))


def apply_in_trade_atr(plan: dict, *, ratio: float,
                       current_r: float, elapsed_h1: int,
                       entry_sl: float) -> dict:
    """In-trade ATR-jump rules applied to a management-plan
    dict (from ``plan_management`` / ``asdict``).

    - SL NEVER widens: ``sl_locked`` keeps the original SL;
      the plan's SL is never moved further away.
    - Time-stop shortens: remaining = max(1, new_total -
      elapsed); 0 -> exit at the next tick.
    - Trailing tightens in HIGH: step 0.25 ATR, M5 structure.
    - Early breakeven: HIGH + >= +0.5R -> breakeven now.
    Returns the adjusted plan dict (never mutates input).
    """
    ratio_v = _num(ratio)
    # Unmeasured ratio in-trade is an unmeasured ATR jump:
    # treated HIGH (shortest stop, tightened trail, early
    # breakeven), never ratio 1.0 calm.
    unmeasured = ratio_v is None or ratio_v <= 0
    ratio = ratio_v if not unmeasured else None
    current_r = _num(current_r) or 0.0
    if abs(current_r) > 1e4:
        current_r = 0.0
    elapsed_v = _num(elapsed_h1)
    if type(plan) is not dict:
        # A junk plan is not a plan to fabricate defaults into:
        # nothing is locked, and the trade exits — the wrapper
        # cannot state a stop it was never given.
        return {"sl_locked": False, "exit_now": True,
                "in_trade_atr_log": "in-trade ATR: plan unmeasured"
                " — no stop stated, exit now"}
    # Deep copy: a shallow copy aliased nested plan dicts, so
    # adjusting the returned plan mutated the caller's.
    out = copy.deepcopy(plan)
    sl_v = _num(entry_sl)
    if sl_v is not None and 0.01 <= sl_v <= 1e7:
        out["sl_locked"] = True
        out["sl"] = sl_v
    else:
        # A NaN/junk entry SL locked as sl=nan: downstream
        # comparisons against NaN are all False, so the stop
        # silently never fired. Unmeasured SL is absent and
        # named, never locked.
        out["sl_locked"] = False
        out.pop("sl", None)
    regime = "HIGH" if unmeasured or ratio > ELEVATED_MAX else (
        "ELEVATED" if ratio >= NORMAL_MAX else "NORMAL")
    notes = []
    jumped = unmeasured or ratio > 1.0
    if jumped:
        stop_v = _num(out.get("time_stop_h1"))
        if stop_v is None or stop_v != int(stop_v) \
                or stop_v <= 0 or stop_v > 1000:
            # No stated baseline stop: shortest, never a
            # fabricated 12-bar default.
            new_total = TIME_STOP_MIN_H1
            notes.append("time-stop unmeasured — shortest")
        else:
            new_total = scaled_time_stop(int(stop_v), ratio)
        out["time_stop_h1"] = new_total
        if elapsed_v is None or elapsed_v < 0:
            # Unmeasured elapsed is not zero elapsed: the stop
            # is treated as already passed (remaining_time_stop
            # contract), never the full shortened stop back.
            remaining = 0
        else:
            remaining = remaining_time_stop(elapsed_v, new_total)
        out["time_stop_remaining_h1"] = remaining
        if remaining == 0:
            out["exit_now"] = True
            notes.append("time-stop expired on ATR jump")
        else:
            notes.append(f"ATR HIGH in-trade, time-stop "
                         f"shortened, remaining {remaining} H1")
        if unmeasured:
            notes.append("ATR ratio unmeasured — treated HIGH")
    if regime == "HIGH" and current_r >= EARLY_BREAKEVEN_R:
        out["breakeven_now"] = True
        notes.append("ATR HIGH, early breakeven at +0.5R")
    if regime == "HIGH":
        out["trail_step_atr"] = 0.25
        out["trail_tf"] = "M5"
        notes.append("trailing tightened: 0.25 ATR, M5 structure")
    if not out["sl_locked"]:
        notes.append("entry SL unmeasured — not locked")
    head = ("ATR jumped in-trade, SL locked, never widens"
            if jumped else
            "ATR in-trade, no jump, SL locked, never widens")
    out["in_trade_atr_log"] = (head
                               + ("; " + "; ".join(notes)
                                  if notes else ""))
    return out
