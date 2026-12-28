"""Range-regime playbooks (D1 flat + defined range).

Traders don't wait out a range — they read every candle in it.
Three of these playbooks trade the RANGE regime only
(``regime_scope = "range"``); the confluence gate enforces regime
separation, so a range playbook can never fire in a TREND verdict
and a trend playbook can never fire in a RANGE verdict.  The
fourth — compression breakout — is the boundary playbook
(``regime_scope = "both"``): it trades the breakout moment itself,
and the signal path only runs it after the boundary machine
confirmed the breakout (2 H1 closes beyond + M15 BOS), when the
verdict is BREAKOUT_TREND.

Shared anatomy (all four):

- The range comes from the incremental ``RangeDetector`` fed with
  the terminal's native H4 frame (threaded in by the runner via
  ``set_h4_frame``) + the H1 frame. No H4 -> no range -> no
  signal. There is NO H4-resample fallback: resampled H4
  fabricates TF structure.
- Every signal points at the range structure: edge-sweep / QM /
  rejection entries stop beyond the edge extreme (+ buffer) and
  target the range mid (or the opposite edge for breakouts, the
  measured move).  Stops and targets are prices, not wishes.
- Scores are the playbook's own quality score (60-78).  The
  runner's ``min_score`` floor (60), confluence, manipulation
  filter, cost gate, margin/shield still apply downstream — nothing
  here loosens a gate.
- ``live_signal`` is causal: only bars ``<= t`` inform a signal at
  ``t``.  ``candidates`` scans the same detectors bar by bar with a
  range recomputed every 24 bars (causal cache) and pre-simulates
  with the standard harness.

Patterns (mutually exclusive on the same bar by construction — CLAIM
REFUTED on the recorded window, Wave-3 Group F): the QM/sweep overlap
fired on 7 bars and the sweep/mean-reversion overlap on 6 bars, so
``range_qm`` and ``range_mean_reversion`` now STAND DOWN whenever
``range_sweep_reclaim`` fires on the same bar (the confirmed sweep is
the stronger read); pinned by ``test_qm_stands_down_when_sweep_fires_
same_bar`` / ``test_meanrev_stands_down_when_sweep_fires_same_bar``.

- ``range_sweep_reclaim``: sweep bar wicks BEYOND the edge level and
  closes back INSIDE; confirm bar closes further inside.  Trade
  back to mid.  RANGE EXIT (adopted Wave-3): TP1 mid, TP2 opposite
  edge, 50/50, no runner — the mid is the trade, not a partial.
- ``range_qm``: QM head beyond the edge, pullback inside, failed
  retest (lower high / higher low), close through the neckline.
  Trade to mid.  Wave-3 v2 control PF 1.15 full, H1 1.21 /
  H2 1.09 included target-already-passed signals (trigger close
  beyond mid); with the intel4b geometry seam refusing those,
  the recorded window re-measures PF 1.28 full, H1 1.42 /
  H2 1.14 — clears PF 1.10 on both halves. The range exit is
  still worse on H2.
- ``range_mean_reversion``: rejection wick INSIDE the edge band
  (touched the band, never exceeded the level) + close back
  inside.  Trade to mid.  DEMOTED Wave-3 (live=False): v2 control
  PF 0.99 full, H1 0.83 / H2 1.32 — weakest range signal, and the
  3x wick filter is worse than 2x on the same window.
- ``range_compression_breakout``: range compressed + entry bar
  CLOSES beyond the edge with displacement.  Trade outward, target
  the measured move (edge +/- width), stop beyond the breakout
  bar's OPPOSITE extreme + 0.25 ATR (Wave-3 §15b — never inside
  the edge).  Live exit stays v2; the ladder was measured and
  rejected (H2 R worse than the v2 control).
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from ..backtest.harness import COST_PER_OZ, HORIZON, Outcome, simulate_signal_v2
from ..contextmap import HuntingGround
from ..golden.detector import GoldenSignal
from ..live.range import (RangeDef, RangeDetector,
                          _float_columns, detect_range)
from ..live.shared_mechanisms import R_FLOOR
from .base import Candidate, EngineContext, Playbook
from .sweep_reversal import strict_band_ok
from .signal_sanity import signal_sane

STOP_BUFFER_ATR = 0.25
MIN_SWEEP_ATR = 0.15    # sweep must clear the edge by this much (noise)
RANGE_RECOMPUTE_BARS = 24  # candidates(): range cache refresh cadence
# Range-exit trail (runner leg only — the breakout's TP3): same v2
# trail shape (trigger 1.5R, distance 1.0R).
RANGE_TRAIL_TRIGGER_R = 1.5
RANGE_TRAIL_DIST_R = 1.0
_INF = float("inf")


#: Exact scalar types (round10): Decimal/lying-subclass dress
#: fabricated prices through float() coercion.
_EXACT_NUMBERS = (int, float, np.float16, np.float32, np.float64,
                  np.int8, np.int16, np.int32, np.int64,
                  np.uint8, np.uint16, np.uint32, np.uint64)
_EXACT_INTS = (int, np.int8, np.int16, np.int32, np.int64,
               np.uint8, np.uint16, np.uint32, np.uint64)


def _fin_pos(value) -> float | None:
    # Bool/np.bool_/string is not a price or an ATR.
    if type(value) not in _EXACT_NUMBERS:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return out if math.isfinite(out) and 0 < out <= 10 ** 7 \
        else None


def _fin_nonneg(value) -> float | None:
    if type(value) not in _EXACT_NUMBERS:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return out if math.isfinite(out) and 0 <= out <= 10 ** 7 \
        else None


def _direction(value) -> int | None:
    if type(value) not in _EXACT_INTS:
        return None
    out = int(value)
    return out if out in (1, -1) else None


def _range_sound(rd) -> bool:
    # One snapshot read (round10): re-reading rd.high/low/mid
    # after validation let a flipping property validate one
    # range and trade another.
    if rd is None:
        return False
    high = _fin_pos(getattr(rd, "high", None))
    low = _fin_pos(getattr(rd, "low", None))
    mid = _fin_pos(getattr(rd, "mid", None))
    atr = _fin_pos(getattr(rd, "atr", None))
    return None not in (high, low, mid, atr) \
        and high > low and low <= mid <= high \
        and high - low <= low * 0.5 and atr <= low * 0.05


def _arrays(df):
    """OHLC arrays with corrupt bars absent (all-NaN).

    A corrupt bar (non-finite / non-positive / high<low /
    body outside the range) must neither mint a sweep head, a
    wick ratio, a breakout close nor a QM neckline — NaN
    comparisons are false everywhere downstream, so absence
    is the honest reading.  Clean bars pass byte-identical.

    Bool/string columns coerced under dtype=float and a
    close above the high minted signals from impossible
    bars; both read absent now."""
    try:
        if df.columns.duplicated().any() or any(
                df[c].dtype.kind not in "fiu"
                for c in ("open", "high", "low", "close")):
            n = len(df)
            return tuple(np.full(n, np.nan) for _ in range(4))
        opens = df["open"].to_numpy(dtype=float)
        highs = df["high"].to_numpy(dtype=float)
        lows = df["low"].to_numpy(dtype=float)
        closes = df["close"].to_numpy(dtype=float)
    except Exception:  # noqa: BLE001 — absent bars
        return tuple(np.full(0, np.nan) for _ in range(4))
    sound = (np.isfinite(opens) & np.isfinite(highs)
             & np.isfinite(lows) & np.isfinite(closes)
             & (opens > 0) & (highs > 0) & (lows > 0)
             & (closes > 0) & (highs >= lows)
             & (closes >= lows) & (closes <= highs)
             & (opens >= lows - 0.01 * closes)
             & (opens <= highs + 0.01 * closes))
    if not sound.all():
        opens = np.where(sound, opens, np.nan)
        highs = np.where(sound, highs, np.nan)
        lows = np.where(sound, lows, np.nan)
        closes = np.where(sound, closes, np.nan)
    return opens, highs, lows, closes


def _wick_ratio(o: float, h: float, l: float, c: float,
                direction: int) -> float:
    """Rejection-wick size / body size (inf when body is ~0).

    A corrupt bar reads 0.0 — an inf high must not mint
    an inf rejection ratio.
    """
    if _direction(direction) is None:
        return 0.0
    if any(_fin_pos(v) is None for v in (o, h, l, c)) or h < l \
            or not l <= c <= h \
            or not l - 0.01 * c <= o <= h + 0.01 * c:
        return 0.0
    body = abs(c - o)
    wick = (h - max(o, c)) if direction < 0 else (min(o, c) - l)
    if wick <= 0:
        return 0.0
    if body < 1e-9:
        return float("inf")
    return wick / body


def attainable_r_to_target(*, entry_fill: float, stop: float,
                           direction: int, target: float) -> float:
    """R from the ACTUAL fill to a target, on the traded (buffered) stop.

    The attainable-entry check (§12b/§13b/§14b/§15): a sweep that
    already reclaimed most of the range leaves <1.50R to the mid and
    is not a trade — but only where the measurement supports refusing
    (see ``_RangeBase.enforce_attainable_r``: adopted for the breakout
    only; for sweep/QM/mean-reversion the 1.50R floor refuses 51%/90%
    of signals and the refused set is net positive, so the check is
    measured-and-rejected, not live).  ``R_FLOOR`` is the hot-scalp
    conservative fallback, not a Paul/Nina number.
    """
    direction = _direction(direction)
    if direction is None:
        return 0.0
    entry = _fin_pos(entry_fill)
    stop_v = _fin_pos(stop)
    target_v = _fin_pos(target)
    if entry is None or stop_v is None or target_v is None:
        return 0.0
    risk = (entry - stop_v) * direction
    if risk <= 0 or not 0.5 * entry <= target_v <= 2.0 * entry \
            or not 0.5 * entry <= stop_v <= 2.0 * entry:
        return 0.0  # foreign-scale geometry (round12)
    return direction * (target_v - entry) / risk


def compression_score(*, width_atr: float, displacement_atr: float,
                      confirm_body_atr: float) -> float:
    """Breakout score from range width, displacement size and
    confirmation strength (§15d) — replacing the hardcoded 64.0.

    Components use the family's existing ad-hoc scale (base 60 +
    ``min(cap, k * x / atr)`` shapes, same as the sibling scores).
    The width component saturates at ~6x ATR, the MEDIAN range width
    measured on the recorded validation window — that normalisation
    is grounded, the weights are NOT calibrated OOS: this score is
    uncalibrated, same status as the other three range scores, and
    must not be presented as measured.  Cap 78.0, the family cap.
    """
    raw = (width_atr, displacement_atr, confirm_body_atr)
    if any(isinstance(v, (bool, np.bool_, str, bytes, bytearray))
           or _fin_nonneg(v) is None
           and not (isinstance(v, float) and math.isinf(v))
           for v in raw):
        # NaN/string/bool inputs read the base 60.0 — exactly
        # the runner's min_score floor. Unmeasured is 0.
        # (+inf keeps the pinned degenerate read: term 0.)
        return 0.0

    def _term(value):
        v = _fin_nonneg(value)
        return v if v is not None else 0.0
    width_part = min(5.0, 5.0 * _term(width_atr) / 6.0)
    disp_part = min(10.0, 10.0 * _term(displacement_atr))
    body_part = min(5.0, 5.0 * _term(confirm_body_atr))
    return min(60.0 + disp_part + width_part + body_part, 78.0)


def _breakout_absorption(o, h, l, c, v, t: int, level: float,
                         direction: int, atr_value: float) -> dict:
    """Paul §7 absorption read on the breakout bar: volume + the
    displacement back against the level (same thresholds as the
    killzone/judas absorption read — volume >= median of the prior
    20 bars, rejection >= 0.25 ATR).

    SCORED EVIDENCE ONLY — never a gate, never a veto, never a
    score change.  Without volume the read is "unavailable"
    (score None): a displacement-only number is not the same read.
    """
    a = _fin_pos(atr_value) or 0.0
    if _direction(direction) is None \
            or isinstance(t, (bool, np.bool_)) \
            or not isinstance(t, (int, np.integer)) \
            or t < 0 or _fin_pos(level) is None:
        return {"volume_ratio": None, "rejection_atr": 0.0,
                "body_atr": 0.0, "score": None,
                "read": "unavailable"}
    try:
        bar = (float(o[t]), float(h[t]), float(l[t]),
               float(c[t]))
    except Exception:  # noqa: BLE001 — degenerate absent
        bar = (float("nan"),) * 4
    if any(_fin_pos(x) is None for x in bar):
        return {"volume_ratio": None, "rejection_atr": 0.0,
                "body_atr": 0.0, "score": None,
                "read": "unavailable"}
    if a > 0:
        if direction == 1:
            rejection = (float(c[t]) - float(l[t])) / a
        else:
            rejection = (float(h[t]) - float(c[t])) / a
        body = (float(c[t]) - float(o[t])) * direction / a
    else:
        rejection = 0.0
        body = 0.0
    volume_ratio = None
    if v is not None:
        vols = [float(x) for x in v[max(0, t - 20):t]
                if math.isfinite(float(x)) and float(x) >= 0]
        if len(vols) >= 5 and math.isfinite(float(v[t])) \
                and float(v[t]) >= 0:
            med = float(np.median(vols))
            if med > 0:
                volume_ratio = float(v[t]) / med
    points = 0
    if volume_ratio is not None and volume_ratio >= 1.0:
        points += 1
    if rejection >= 0.25:
        points += 1
    if volume_ratio is None:
        read = "unavailable"
        score = None
    elif points == 2:
        read = "absorbed"
        score = 2
    elif points == 1:
        read = "partial"
        score = 1
    else:
        read = "none"
        score = 0
    return {"volume_ratio": volume_ratio, "rejection_atr": rejection,
            "body_atr": body, "score": score, "read": read}


def simulate_range_exit(df: pd.DataFrame, sig: GoldenSignal, *,
                        tp2_price: float, tp1_price: float | None = None,
                        runner: bool = False,
                        frac1: float = 0.5) -> Outcome | None:
    """The RANGE exit (§12a/§13a/§14a/§15a), inside this file — the
    shared harness is NOT modified.

    TP1 banks ``frac1`` at the first structural target (the range
    mid for fades; the 1.50R rung for the breakout, passed in as
    ``tp1_price``), TP2 banks the rest at the second structural
    target (the opposite edge for fades; the measured move for the
    breakout) and CLOSES the trade — runner none, a range trade
    closes at the opposite edge by definition.  With ``runner=True``
    (breakout only) TP2 banks 25% and the last 25% rides v2's trail
    as an open runner (TP3).  Same entry (next bar's open — the
    actual fill), same buffered stop, same cost, same 72-bar horizon
    and same stop-first ordering as v2; only the exit shape changes.
    """
    t = getattr(sig, "index", None)
    d = _direction(getattr(sig, "direction", None))
    if isinstance(t, (bool, np.bool_)) \
            or not isinstance(t, (int, np.integer)) or t < 0 \
            or d is None \
            or _fin_pos(getattr(sig, "invalidation", None)) is None \
            or _fin_pos(tp2_price) is None \
            or (tp1_price is not None
                and _fin_pos(tp1_price) is None):
        return None
    t = int(t)
    frac1 = _fin_nonneg(frac1)
    if frac1 is None or not 0.0 < frac1 < 1.0:
        return None
    if runner is not True and runner is not False:
        return None
    if runner and frac1 + 0.25 > 1.0:
        return None  # fractions would sum past the position
    # atr="5" crashed on `sig.atr > 0`; atr=True read 1.0.
    atr_v = _fin_nonneg(getattr(sig, "atr", None))
    if atr_v is None:
        return None
    try:
        n = len(df)
        open_, high, low, close = _arrays(df)
    except Exception:  # noqa: BLE001 — degenerate absent
        return None
    if t + 1 >= n:
        return None
    entry = _fin_pos(open_[t + 1])
    if entry is None:
        return None
    stop0 = sig.invalidation - d * STOP_BUFFER_ATR * atr_v \
        if atr_v > 0 else sig.invalidation
    risk = (entry - stop0) * d
    if risk <= 0:
        return None
    targets = getattr(sig, "targets", None)
    tp1_raw = targets[0] if tp1_price is None and targets \
        else tp1_price
    tp1 = _fin_pos(tp1_raw)
    tp2 = _fin_pos(tp2_price)
    if tp1 is None or tp2 is None:
        return None
    if (tp1 - entry) * d <= 0 or (tp2 - entry) * d <= 0 \
            or (tp2 - tp1) * d <= 0:
        return None  # behind/at entry, or tp2 == tp1: one level
        # is not a two-rung ladder (both legs banking it double-
        # counts the same exit)
    last = min(t + HORIZON, n - 1)
    r_banked = 0.0
    rest_frac = 1.0
    tp1_done = tp2_done = False
    best_r = 0.0
    trail_level: float | None = None
    exit_price, exit_idx, reason = float(close[last]), last, "timeout"
    for k in range(t + 1, last + 1):
        if any(_fin_pos(arr[k]) is None
               for arr in (open_, high, low, close)) \
                or not 0.5 * entry <= open_[k] <= 2.0 * entry:
            return None  # corrupt/foreign bar: unmeasured,
            # never skipped so a later bar banks through it
        active_stop = stop0
        stop_is_trail = False
        if trail_level is not None and (
                (d == 1 and trail_level > active_stop)
                or (d == -1 and trail_level < active_stop)):
            active_stop, stop_is_trail = trail_level, True
        stop_hit = low[k] <= active_stop if d == 1 \
            else high[k] >= active_stop
        if stop_hit:
            exit_price = (min(open_[k], active_stop) if d == 1
                          else max(open_[k], active_stop))
            exit_idx = k
            reason = "trail" if stop_is_trail else "stop"
            break
        if not tp1_done:
            crossed = high[k] >= tp1 if d == 1 else low[k] <= tp1
            if crossed:
                fill = tp1
                if (d == 1 and open_[k] > tp1) or \
                        (d == -1 and open_[k] < tp1):
                    fill = open_[k]
                r_banked += frac1 * d * (fill - entry) / risk
                rest_frac -= frac1
                tp1_done = True
        if tp1_done and not tp2_done:
            crossed = high[k] >= tp2 if d == 1 else low[k] <= tp2
            if crossed:
                fill = tp2
                if (d == 1 and open_[k] > tp2) or \
                        (d == -1 and open_[k] < tp2):
                    fill = open_[k]
                frac2 = (1.0 - frac1) if not runner else 0.25
                r_banked += frac2 * d * (fill - entry) / risk
                rest_frac -= frac2
                tp2_done = True
                if not runner:
                    exit_price, exit_idx, reason = fill, k, "target"
                    break
        fav = high[k] if d == 1 else low[k]
        if math.isfinite(fav):
            best_r = max(best_r, d * (fav - entry) / risk)
        if runner and best_r >= RANGE_TRAIL_TRIGGER_R:
            lvl = entry + d * (best_r - RANGE_TRAIL_DIST_R) * risk
            if trail_level is None or (d == 1 and lvl > trail_level) \
                    or (d == -1 and lvl < trail_level):
                trail_level = lvl
    else:
        if last < t + HORIZON:
            return None  # truncated horizon: unmeasured, never
            # booked as a timeout at the last available bar
        exit_price, exit_idx, reason = float(close[last]), last, "timeout"
    if _fin_pos(exit_price) is None or not math.isfinite(r_banked):
        return None
    r_gross = r_banked + rest_frac * d * (exit_price - entry) / risk
    r_net = r_gross - COST_PER_OZ / risk
    return Outcome(signal=sig, entry_index=t + 1, exit_index=exit_idx,
                   exit_reason=reason, r_net=float(r_net),
                   hold_bars=exit_idx - t, partial_taken=tp1_done,
                   ladder=True, tp1_taken=tp1_done, tp2_taken=tp2_done,
                   tp1_price=tp1, tp2_price=tp2,
                   r_gross=float(r_gross), r_risk_usd=float(risk),
                   precharged_spread_usd=float(COST_PER_OZ))


def _sweep_reclaim_fires_at(o, h, l, c, j: int,
                            range_def: RangeDef) -> bool:
    """Does the sweep_reclaim detector fire at bar ``j``?  The exact
    sweep conditions, factored out so QM and mean-reversion can stand
    down on the same bar (the mutual-exclusion fix, §13d)."""
    if isinstance(j, bool) or not isinstance(j, int) or j < 2 \
            or not _range_sound(range_def):
        return False
    atr = range_def.atr
    s = j - 1
    short = h[s] > range_def.high + MIN_SWEEP_ATR * atr \
        and c[s] < range_def.high \
        and c[j] < c[s] and c[j] < range_def.high
    long = l[s] < range_def.low - MIN_SWEEP_ATR * atr \
        and c[s] > range_def.low \
        and c[j] > c[s] and c[j] > range_def.low
    return bool(short or long)


def _to_signal(*, index, timestamp, direction, score, kind, factors,
               entry_ref, invalidation, targets, atr,
               context: dict) -> GoldenSignal | None:
    # Central seam: no signal with a corrupt entry,
    # invalidation, target, atr or score ever leaves
    # the range family, whatever a detector read. Geometry is
    # part of the seam: a long with invalidation ABOVE entry
    # and targets below minted a signal whose stop/target
    # sides were inverted; score=999 and np.bool_/string
    # fields passed float() coercion.
    direction = _direction(direction)
    score_v = _fin_nonneg(score)
    entry_v = _fin_pos(entry_ref)
    inval_v = _fin_pos(invalidation)
    atr_v = _fin_pos(atr)
    if direction is None or score_v is None or score_v > 100.0 \
            or entry_v is None or inval_v is None or atr_v is None \
            or isinstance(index, (bool, np.bool_)) \
            or not isinstance(index, (int, np.integer)) or index < 0 \
            or not isinstance(kind, str) or not kind \
            or not isinstance(factors, (list, tuple)) \
            or not all(isinstance(f, str) for f in factors) \
            or not isinstance(context, dict) \
            or not isinstance(targets, (list, tuple)) or not targets:
        return None
    target_vals = [_fin_pos(t) for t in targets]
    if any(t is None for t in target_vals):
        return None
    if (inval_v - entry_v) * direction >= 0 or any(
            (t - entry_v) * direction <= 0 for t in target_vals) \
            or any((target_vals[i + 1] - target_vals[i])
                   * direction < 0
                   for i in range(len(target_vals) - 1)):
        return None
    sig = GoldenSignal(
        index=int(index), timestamp=timestamp, direction=direction,
        score=score_v, kind=kind, factors=list(factors),
        entry_zone=(entry_v, entry_v),
        entry_ref=entry_v, invalidation=inval_v,
        targets=target_vals, atr=atr_v)
    sig.live_context = dict(context)
    return sig


class _RangeBase(Playbook):
    """Shared range detection + scan plumbing for range playbooks."""

    regime_scope = "range"
    session_scope = "any"
    hunting_ground = HuntingGround(excluded=set(), bonuses={})
    # Wave-3 adoption flags (measured on the recorded window; see the
    # A/B tests in tests/test_gs_roster_range.py — never hand-set):
    # - range_exit_live: the range exit (TP1 mid / TP2 opposite edge,
    #   no runner; breakout: TP1 1.50R rung / TP2 measured move /
    #   TP3 runner) is the production exit.  Only the sweep adopts
    #   it (H2 R -6.8 -> +18.1, PF 0.85 -> 1.53, full not worse).
    #   QM and mean-reversion keep the v2 control (range exit worse
    #   on H2 for both); the breakout keeps v2 too (ladder H2 R
    #   worse than control) — its live arm is v2 + the structural
    #   stop + the attainable-R refusal below.
    # - enforce_attainable_r: refuse when R from the actual fill to
    #   the primary target is below the 1.50R floor.  Adopted for
    #   the breakout only (improves every half); measured-and-
    #   rejected for sweep/QM/mean-reversion (refuses 51%/90% of
    #   signals and the refused set is net positive).
    range_exit_live = False
    enforce_attainable_r = False


    def check_live_signal(self, signal, ctx: EngineContext,
                          context: dict | None = None
                          ) -> tuple[bool, str]:
        # No fact gate of its own: the signal must still be a
        # tradable shape (exact direction/bar, invalidation on
        # the loss side, targets ahead) — a scanner regression
        # minting wrong-side geometry dies here, not at the desk.
        ok, reason = signal_sane(signal, ctx)
        return strict_band_ok(signal, ctx) if ok else (ok, reason)

    def __init__(self) -> None:
        self._processed = -1  # last bar run through live_signal
        # Native H4 frame, threaded in by the runner
        # (``MT5Runner`` sets it from ``TimeframeStack`` before
        # calling ``live_signal``). No H4 -> no range -> no signal:
        # there is NO H4-resample fallback anywhere on this path.
        self._h4 = None
        self._detector = RangeDetector()

    def set_h4_frame(self, h4) -> None:
        """Thread the terminal's native H4 frame into the playbook.

        Cheap (stores a reference); the incremental detector does
        the work in ``_range_upto``. Called by the runner on every
        signal evaluation — the stack frame grows as bars close.
        """
        self._h4 = h4

    # -- detection hook: subclasses implement _detect_at(j) -> signal
    def _detect_at(self, o, h, l, c, j: int, range_def: RangeDef,
                   ts, v=None) -> GoldenSignal | None:
        raise NotImplementedError

    def _range_upto(self, df, j: int) -> RangeDef | None:
        """Range as of H1 bar ``j``, via the incremental detector.

        H4 is causally sliced: only H4 bars CLOSED by H1 bar ``j``
        (open-stamped: index + 240min <= H1 close) feed the
        detector — no lookahead. The detector only processes
        newly appended bars, so a full-history fast-forward is
        O(n) total, not O(n^2) like the old per-bar full-prefix
        ``detect_range`` calls.
        """
        if self._h4 is None or isinstance(j, bool) \
                or not isinstance(j, int):
            return None
        try:
            if not isinstance(df.index, pd.DatetimeIndex) \
                    or not df.index.is_monotonic_increasing \
                    or df.index.hasnans \
                    or not isinstance(self._h4.index,
                                      pd.DatetimeIndex) \
                    or not self._h4.index.is_monotonic_increasing \
                    or self._h4.index.hasnans \
                    or j < 0 or j >= len(df):
                return None
        except Exception:  # noqa: BLE001 — degenerate absent
            return None
        # CAUSAL CUT (gs-clock pass): only H4 bars CLOSED by H1
        # bar ``j`` (open-stamped: index + 240min <= H1 close =
        # index[j] + 60min, i.e. index <= index[j] - 180min) feed
        # the detector — no lookahead.  The cut is a prefix COUNT
        # from an int64-ns searchsorted; no DataFrame slice is
        # materialised (the iloc slices + the detector re-slicing
        # them cost ~0.9ms per call in pandas machinery, paid per
        # bar per range playbook whenever the cached range is
        # None).  Validation above already proved both clocks
        # monotonic and NaT-free, so the ns cut is the identical
        # cut the Timestamp searchsorted gave.
        cutoff_ns = int(df.index.asi8[j]) - 180 * 60 * 1_000_000_000
        pos = int(self._h4.index.asi8.searchsorted(cutoff_ns,
                                  side="right")) \
            if cutoff_ns >= -9_223_372_036_854_775_808 else 0
        self._detector.update_upto(self._h4, pos, df, j + 1)
        return self._detector.detect()

    def _scan(self, df, start: int, end: int):
        """Yield signals for bars ``start..end`` (inclusive).

        One causal code path for ``live_signal`` and
        ``candidates``: the range is recomputed from bars ``<= j``
        only, cached and refreshed every ``RANGE_RECOMPUTE_BARS``
        bars (edges move slowly; the cache is never fed a bar
        past ``j``).  Yields ``(j, signal, range_def)``.
        """
        if isinstance(start, bool) or not isinstance(start, int) \
                or isinstance(end, bool) \
                or not isinstance(end, int):
            return
        start = max(0, start)
        try:
            end = min(end, len(df) - 1)
        except Exception:  # noqa: BLE001 — degenerate absent
            return
        if end < start:
            return
        # Window fast path: every detector reads at most the 20
        # bars before ``j`` (QM head search / absorption volume),
        # so on a short scan (the live per-bar call) the full
        # frame's sound-mask in _arrays is O(frame) work for a
        # <=21-bar read.  Column views + a soundness pre-check of
        # exactly the window the detectors can touch give the
        # identical arrays _arrays would (views when clean; a
        # corrupt bar OUTSIDE the window is never read).  Any
        # corrupt bar inside the window, or any extraction
        # failure, falls back to the full _arrays path verbatim.
        arrays = None
        lo = max(0, start - 20)
        if end - lo <= 256:
            try:
                names = ("open", "high", "low", "close", "volume") \
                    if "volume" in df.columns else \
                    ("open", "high", "low", "close")
                cols = _float_columns(df, names)
                if cols is not None:
                    o, h, l, c = cols[:4]
                    vols = cols[4] if len(cols) > 4 else None
                    sound = True
                    for i in range(lo, end + 1):
                        oi, hi, li, ci = o[i], h[i], l[i], c[i]
                        if not (0 < oi < _INF and 0 < hi < _INF
                                and 0 < li < _INF and 0 < ci < _INF
                                and hi >= li):
                            sound = False
                            break
                    if sound:
                        arrays = (o, h, l, c, vols)
            except Exception:  # noqa: BLE001 — full path decides
                arrays = None
        if arrays is None:
            try:
                o, h, l, c = _arrays(df)
                vols = df["volume"].to_numpy(dtype=float) \
                    if "volume" in df.columns else None
            except Exception:  # noqa: BLE001 — degenerate absent
                return
        else:
            o, h, l, c, vols = arrays
        cached: RangeDef | None = None
        cached_at = -1
        for j in range(start, end + 1):
            # The LAST bar always gets a fresh range: compression
            # is fast-moving state, and a 24-bar-stale cache could
            # miss a compression that formed in the last few bars
            # (exactly when the breakout playbook needs it).
            if cached is None or j - cached_at >= RANGE_RECOMPUTE_BARS \
                    or j == end:
                cached = self._range_upto(df, j)
                cached_at = j
            if not _range_sound(cached):
                continue
            sig = self._detect_at(o, h, l, c, j, cached, df.index[j],
                                  v=vols)
            if sig is not None:
                yield j, sig, cached

    def live_signal(self, states: list, t: int, df=None) -> list:
        if df is None or isinstance(t, bool) \
                or not isinstance(t, int) \
                or t < 0 or t >= len(df):
            return []
        if t <= self._processed:
            return []  # replayed bar: never rewind (fvg_limit rule)
        out = [sig for _j, sig, _r in
               self._scan(df, self._processed + 1, t)]
        self._processed = t
        return out

    def candidates(self, ctx: EngineContext,
                   exit_mode: str | None = None) -> list[Candidate]:
        """Pre-simulated candidates.

        ``exit_mode``: "control" (v2 partial+trail, the base behaviour)
        or "range" (the range exit).  Default (``None``) is the arm
        the Wave-3 A/B adopted for this playbook
        (``range_exit_live``): range for the sweep, control for the
        other three.  The attainable-R refusal
        (``enforce_attainable_r``) applies in both modes — it is an
        entry gate, not an exit variant.
        """
        df = getattr(ctx, "df", None)
        try:
            if df is None or len(df) < 40:
                return []
        except Exception:  # noqa: BLE001 — degenerate absent
            return []
        mode = exit_mode or ("range" if self.range_exit_live else "control")
        opens = df["open"].to_numpy(dtype=float)
        out: list[Candidate] = []
        for j, sig, cached in self._scan(df, 0, len(df) - 1):
            if self.enforce_attainable_r:
                if j + 1 >= len(df):
                    continue
                stop0 = sig.invalidation - sig.direction \
                    * STOP_BUFFER_ATR * sig.atr
                fill_r = attainable_r_to_target(
                    entry_fill=float(opens[j + 1]), stop=stop0,
                    direction=sig.direction, target=sig.targets[0])
                if fill_r < R_FLOOR:
                    continue
            if mode == "range":
                oc = self._range_outcome(df, sig, cached)
            else:
                oc = simulate_signal_v2(df, sig)
            if oc is None:
                continue
            side = "long" if sig.direction > 0 else "short"
            out.append(Candidate(
                playbook=self.name, outcome=oc,
                base_score=float(sig.score),
                thesis=(f"{self.name} {side} @ {sig.entry_ref:.1f} "
                        f"(bar {j}): {'; '.join(sig.factors)}"),
                context={"range": cached.to_dict(),
                         **dict(sig.live_context or {})}))
        return out

    def _range_outcome(self, df, sig, range_def):
        """The range exit for one signal (§12a/§13a/§14a/§15a)."""
        if self.name == "range_compression_breakout":
            # TP1 = the 1.50R rung on the actual fill, TP2 = the
            # measured move, TP3 = open runner on v2's trail.
            d = sig.direction
            entry = float(df["open"].to_numpy(dtype=float)[sig.index + 1]) \
                if sig.index + 1 < len(df) else None
            if entry is None:
                return None
            stop0 = sig.invalidation - d * STOP_BUFFER_ATR * sig.atr \
                if sig.atr > 0 else sig.invalidation
            risk = (entry - stop0) * d
            if risk <= 0:
                return None
            tp1 = entry + d * R_FLOOR * risk
            return simulate_range_exit(df, sig, tp2_price=sig.targets[0],
                                       tp1_price=tp1, runner=True)
        # Fades: TP1 = mid (sig.targets[0]), TP2 = opposite edge.
        tp2 = range_def.low if sig.direction < 0 else range_def.high
        return simulate_range_exit(df, sig, tp2_price=tp2)

    def export_state(self) -> dict:
        return {"processed": self._processed}

    def import_state(self, state: dict) -> None:
        proc = state.get("processed", -1) \
            if isinstance(state, dict) else -1
        self._processed = proc if type(proc) is int \
            and -1 <= proc <= 10 ** 7 else -1


class RangeSweepReclaimPlaybook(_RangeBase):
    name = "range_sweep_reclaim"
    # Wick alone never fires: the boundary machine must have
    # CONFIRMED the sweep on this edge (wick + close inside + M15
    # BOS reclaim + FVG), enforced by the confluence gate against
    # the verdict's sweep_confirmed_edges.
    requires_sweep_confirmation = True
    description = (
        "Range edge sweep (wick beyond the edge, close back inside) "
        "+ reclaim confirm (close further inside). Trade back to mid; "
        "stop beyond the sweep extreme."
    )
    live = True
    live_threshold = 60.0
    # Wave-3: the range exit is ADOPTED for this playbook (H2 R
    # -6.8 -> +18.1, PF 0.85 -> 1.53; full R +9.3 -> +22.7).
    range_exit_live = True
    context_description = (
        "RANGE regime only (D1 flat + defined range). Sweep bar must "
        "wick beyond the edge level by >= 0.15 ATR and close back "
        "inside; confirm bar closes further inside. Stop beyond the "
        "sweep extreme + 0.25 ATR; target the range mid."
    )

    def _detect_at(self, o, h, l, c, j, range_def, ts, v=None):
        if j < 2:
            return None
        atr = range_def.atr
        s = j - 1  # sweep bar
        # §12c breakout-contradiction read, as SCORED EVIDENCE first:
        # a compressed range means the sweep may be the breakout's
        # first leg, not a fade.  The signal still fires; the factor
        # rides the thesis/context for the next calibration.  The
        # block variant was measured and rejected (H2 R worse than
        # the adopted range-only arm), so there is no block here.
        factors_extra = ["compressed_range_breakout_contradiction"] \
            if range_def.compressed else []
        # Short: sweep above the high edge.
        if h[s] > range_def.high + MIN_SWEEP_ATR * atr \
                and c[s] < range_def.high \
                and c[j] < c[s] and c[j] < range_def.high:
            depth = h[s] - range_def.high
            score = 60.0 + min(10.0, 20.0 * depth / atr)
            if abs(c[j] - o[j]) > 0.5 * atr:
                score += 5.0
            return _to_signal(
                index=j, timestamp=ts, direction=-1,
                score=min(score, 78.0), kind=self.name,
                factors=["range_sweep_reclaim", "sweep_high",
                         "reclaim"] + factors_extra,
                entry_ref=c[j],
                invalidation=h[s] + STOP_BUFFER_ATR * atr,
                targets=[range_def.mid], atr=atr,
                context={"range": range_def.to_dict(),
                         "sweep_bar": s, "sweep_extreme": float(h[s]),
                         "edge": range_def.high})
        # Long: sweep below the low edge.
        if l[s] < range_def.low - MIN_SWEEP_ATR * atr \
                and c[s] > range_def.low \
                and c[j] > c[s] and c[j] > range_def.low:
            depth = range_def.low - l[s]
            score = 60.0 + min(10.0, 20.0 * depth / atr)
            if abs(c[j] - o[j]) > 0.5 * atr:
                score += 5.0
            return _to_signal(
                index=j, timestamp=ts, direction=+1,
                score=min(score, 78.0), kind=self.name,
                factors=["range_sweep_reclaim", "sweep_low",
                         "reclaim"] + factors_extra,
                entry_ref=c[j],
                invalidation=l[s] - STOP_BUFFER_ATR * atr,
                targets=[range_def.mid], atr=atr,
                context={"range": range_def.to_dict(),
                         "sweep_bar": s, "sweep_extreme": float(l[s]),
                         "edge": range_def.low})
        return None


class RangeQMPlaybook(_RangeBase):
    name = "range_qm"
    description = (
        "Quasimodo at a range edge: head beyond the edge, pullback "
        "inside, failed retest, close through the neckline. Trade "
        "to mid; stop beyond the head. "
        "WAVE-3 VERDICT re-measured intel4b (geometry seam "
        "refuses target-already-passed triggers): v2 control "
        "PF 1.28 full, H1 1.42 / H2 1.14 on the recorded "
        "window — clears PF 1.10 on both halves; the range "
        "exit is still worse on H2, and the playbook is LIVE "
        "(no-shadow "
        "owner order 2026-12-10). The QM stands down when a sweep "
        "fires on the same bar (§13d mutual-exclusion fix)."
    )
    # Wave-3: LIVE (no-shadow owner order 2026-12-10) — see the
    # verdict in description.
    live = True
    live_threshold = 60.0
    context_description = (
        "RANGE regime only (D1 flat + defined range). QM head must "
        "print beyond the edge level; the failed retest must not "
        "exceed the head; the trigger is a close through the "
        "neckline. Stop beyond the head + 0.25 ATR; target mid."
    )

    def _detect_at(self, o, h, l, c, j, range_def, ts, v=None):
        atr = range_def.atr
        # §13d mutual exclusion (PROVED FALSE pre-fix: 7 double-fire
        # bars on the recorded window): when the sweep_reclaim
        # detector fires on this bar, the QM stands down — one fires,
        # the other stands down, and the confirmed sweep is the
        # stronger read.
        if _sweep_reclaim_fires_at(o, h, l, c, j, range_def):
            return None
        # Search the last 20 bars for head -> pullback -> failed
        # retest, with the neckline break closing at j.
        lo = max(0, j - 20)
        # Short QM at the high edge.
        for p0 in range(lo, j - 2):
            head = h[p0]
            if head <= range_def.high:
                continue  # head must exceed the edge
            if p0 + 2 >= j:
                continue  # need room for pullback + retest bars
            # Pullback low after the head.
            p1 = int(np.argmin(l[p0 + 1:j])) + p0 + 1
            if p1 + 1 >= j:
                continue  # no room for a retest bar
            neckline = l[p1]
            if neckline >= range_def.high:
                continue  # pullback must come back inside
            # Failed retest: highest high after the pullback.
            p2 = int(np.argmax(h[p1 + 1:j])) + p1 + 1
            if h[p2] >= head:
                continue  # retest exceeded the head: not QM
            if h[p2] < range_def.high - 0.5 * atr:
                continue  # never tested the edge zone
            if c[j] < neckline:
                # §13c: score the failed retest by depth (how far
                # into the edge zone the retest reached) in addition
                # to head depth.  Weighting is the conservative
                # fallback, uncalibrated — same status as the
                # sibling scores, never presented as measured.
                retest_depth = (h[p2] - range_def.high) / atr
                score = 62.0 + min(
                    10.0, 10.0 * (head - range_def.high) / atr) \
                    + min(5.0, 5.0 * retest_depth)
                return _to_signal(
                    index=j, timestamp=ts, direction=-1,
                    score=min(score, 76.0), kind=self.name,
                    factors=["range_qm", "qm_high", "neckline_break"],
                    entry_ref=c[j],
                    invalidation=head + STOP_BUFFER_ATR * atr,
                    targets=[range_def.mid], atr=atr,
                    context={"range": range_def.to_dict(),
                             "head": float(head),
                             "neckline": float(neckline),
                             "retest_depth_atr": float(retest_depth),
                             "retest_bar": int(p2),
                             "edge": range_def.high})
        # Long QM at the low edge (mirror).
        for p0 in range(lo, j - 2):
            head = l[p0]
            if head >= range_def.low:
                continue
            if p0 + 2 >= j:
                continue
            p1 = int(np.argmax(h[p0 + 1:j])) + p0 + 1
            if p1 + 1 >= j:
                continue
            neckline = h[p1]
            if neckline <= range_def.low:
                continue
            p2 = int(np.argmin(l[p1 + 1:j])) + p1 + 1
            if l[p2] <= head:
                continue
            if l[p2] > range_def.low + 0.5 * atr:
                continue
            if c[j] > neckline:
                retest_depth = (range_def.low - l[p2]) / atr
                score = 62.0 + min(
                    10.0, 10.0 * (range_def.low - head) / atr) \
                    + min(5.0, 5.0 * retest_depth)
                return _to_signal(
                    index=j, timestamp=ts, direction=+1,
                    score=min(score, 76.0), kind=self.name,
                    factors=["range_qm", "qm_low", "neckline_break"],
                    entry_ref=c[j],
                    invalidation=head - STOP_BUFFER_ATR * atr,
                    targets=[range_def.mid], atr=atr,
                    context={"range": range_def.to_dict(),
                             "head": float(head),
                             "neckline": float(neckline),
                             "retest_depth_atr": float(retest_depth),
                             "retest_bar": int(p2),
                             "edge": range_def.low})
        return None


class RangeMeanReversionPlaybook(_RangeBase):
    name = "range_mean_reversion"
    description = (
        "Rejection wick inside the edge band (touched the band, "
        "never exceeded the level) + close back inside. Trade to "
        "mid; stop beyond the wick extreme. "
        "WAVE-3 VERDICT: v2 control PF 0.99 full, H1 0.83 / H2 1.32 "
        "on the recorded window; the range exit is worse, and the "
        "3x wick filter is worse than 2x — the exit fix is the open "
        "work, and the playbook is LIVE (no-shadow owner order "
        "2026-12-10). Weakest range signal by construction (wick "
        "only, no sweep, no displacement)."
    )
    # Wave-3: LIVE (no-shadow owner order 2026-12-10) — see the
    # verdict in description.
    live = True
    live_threshold = 60.0
    # §14c quality-control knob: the wick/body floor.  Default 2.0
    # (as shipped); the 3x candidate was tested on the same window
    # and rejected (full R and PF both worse), so 2.0 stays.
    wick_min_ratio = 2.0
    context_description = (
        "RANGE regime only (D1 flat + defined range). The rejection "
        "bar's extreme must stay inside the edge band (level not "
        "exceeded — beyond the level is a sweep, handled by "
        "range_sweep_reclaim) with wick >= 2x body. Stop beyond "
        "the wick extreme + 0.25 ATR; target the mid."
    )

    def _detect_at(self, o, h, l, c, j, range_def, ts, v=None):
        atr = range_def.atr
        # Mutual exclusion (§13d, same fix as QM): when the confirmed
        # sweep fires on this bar, the wick-only signal stands down.
        if _sweep_reclaim_fires_at(o, h, l, c, j, range_def):
            return None
        # Short: rejection at the high edge band, bar j.
        if range_def.high - 0.5 * atr <= h[j] <= range_def.high \
                and c[j] < range_def.high \
                and _wick_ratio(o[j], h[j], l[j], c[j], -1) \
                >= self.wick_min_ratio:
            wick = h[j] - max(o[j], c[j])
            score = 60.0 + min(8.0, 8.0 * wick / atr)
            return _to_signal(
                index=j, timestamp=ts, direction=-1,
                score=min(score, 74.0), kind=self.name,
                factors=["range_mean_reversion", "rejection_high"],
                entry_ref=c[j],
                invalidation=h[j] + STOP_BUFFER_ATR * atr,
                targets=[range_def.mid], atr=atr,
                context={"range": range_def.to_dict(),
                         "edge": range_def.high})
        # Long: rejection at the low edge band, bar j.
        if range_def.low <= l[j] <= range_def.low + 0.5 * atr \
                and c[j] > range_def.low \
                and _wick_ratio(o[j], h[j], l[j], c[j], +1) \
                >= self.wick_min_ratio:
            wick = min(o[j], c[j]) - l[j]
            score = 60.0 + min(8.0, 8.0 * wick / atr)
            return _to_signal(
                index=j, timestamp=ts, direction=+1,
                score=min(score, 74.0), kind=self.name,
                factors=["range_mean_reversion", "rejection_low"],
                entry_ref=c[j],
                invalidation=l[j] - STOP_BUFFER_ATR * atr,
                targets=[range_def.mid], atr=atr,
                context={"range": range_def.to_dict(),
                         "edge": range_def.low})
        return None


class RangeCompressionBreakoutPlaybook(_RangeBase):
    name = "range_compression_breakout"
    # BOUNDARY playbook: it trades the breakout moment itself, so
    # its scope is "both" — it passes the regime gate in a RANGE
    # verdict AND in a BREAKOUT_TREND verdict.  This is NOT a
    # mixing loophole: the signal path only ever runs for it after
    # the boundary machine confirmed the breakout (2 H1 closes
    # beyond + M15 BOS), at which point the verdict is
    # BREAKOUT_TREND.  The other three range playbooks stay
    # range-scoped and never fire in a trend verdict.
    regime_scope = "both"
    description = (
        "Compressed range + close beyond the edge with displacement. "
        "Trade outward; target the measured move (edge +/- width); "
        "stop beyond the breakout bar's opposite extreme + 0.25 ATR "
        "(Wave-3 §15b — never inside the edge). Score is computed "
        "from range width, displacement and confirmation (§15d, "
        "uncalibrated). Live exit stays v2 with the attainable-R "
        "refusal to the measured move; the ladder was measured and "
        "rejected. "
        "WAVE-3 VERDICT (coordinator, 2026-12-10): the v2 + new "
        "stop + refusal arm clears PF 1.10 on both halves (full "
        "+5.7R PF 3.78, H1 4.07 / H2 3.48) but on n=7 total trades "
        "with H2 n=3: PF on 3 trades is not a measurement of an "
        "edge, and the H2-R margin over the v2 control is 0.1R. "
        "The programme's trade-count standard (Wave-2 rule: >=30 "
        "trades per half) is what makes a PF number evidence; "
        "3 trades cannot clear it. The structural stop, the "
        "refusal, the absorption read and the computed score stay "
        "in the code — the playbook is LIVE (no-shadow owner order "
        "2026-12-10) and can be re-tested on a longer window, "
        "never on this one."
    )
    # Wave-3: the attainable-R refusal IS adopted for this playbook
    # (v2 + new stop + refusal: full R +5.7, PF 3.78, H1 4.07 /
    # H2 3.48 — improves on the v2 control on every half; n=7,
    # thin, stated in the record).
    enforce_attainable_r = True
    # Wave-3 (coordinator): LIVE (no-shadow owner order
    # 2026-12-10) — see the verdict in description.  The arm
    # numbers are real but n=3 in H2 cannot establish an edge.
    live = True
    live_threshold = 60.0
    context_description = (
        "RANGE regime only (D1 flat + defined range, compressed). "
        "The breakout bar must close beyond the edge by >= 0.25 ATR "
        "with the prior bar inside, and print a fresh 10-bar "
        "extreme (displacement). Stop beyond the breakout bar's "
        "opposite extreme + 0.25 ATR; target edge +/- width "
        "(measured move)."
    )

    def _detect_at(self, o, h, l, c, j, range_def, ts, v=None):
        if not range_def.compressed:
            return None
        if j < 11:
            return None
        atr = range_def.atr
        # Long breakout above the high edge.
        if c[j] > range_def.high + STOP_BUFFER_ATR * atr \
                and c[j - 1] <= range_def.high \
                and c[j] > float(np.max(h[max(0, j - 10):j])):
            # §15b: stop beyond the breakout bar's OPPOSITE extreme
            # + buffer — never 0.25 ATR inside the edge, where the
            # hunt goes.  Conservative fallback until measured; the
            # measurement on the recorded window supports it (v2 +
            # new stop: full R +4.4 / PF 2.32 vs +0.7 / 1.15).
            absorption = _breakout_absorption(
                o, h, l, c, v, j, range_def.high, +1, atr)
            factors = ["range_compression_breakout",
                       "breakout_high", "displacement"]
            if absorption["read"] in ("absorbed", "partial"):
                factors.append(f"absorption_{absorption['read']}")
            return _to_signal(
                index=j, timestamp=ts, direction=+1,
                score=compression_score(
                    width_atr=range_def.width / atr,
                    displacement_atr=(c[j] - range_def.high) / atr,
                    confirm_body_atr=abs(c[j] - o[j]) / atr),
                kind=self.name,
                factors=factors,
                entry_ref=c[j],
                invalidation=l[j] - STOP_BUFFER_ATR * atr,
                targets=[range_def.high + range_def.width],
                atr=atr,
                context={"range": range_def.to_dict(),
                         "edge": range_def.high,
                         "absorption": absorption})
        # Short breakout below the low edge.
        if c[j] < range_def.low - STOP_BUFFER_ATR * atr \
                and c[j - 1] >= range_def.low \
                and c[j] < float(np.min(l[max(0, j - 10):j])):
            absorption = _breakout_absorption(
                o, h, l, c, v, j, range_def.low, -1, atr)
            factors = ["range_compression_breakout",
                       "breakout_low", "displacement"]
            if absorption["read"] in ("absorbed", "partial"):
                factors.append(f"absorption_{absorption['read']}")
            return _to_signal(
                index=j, timestamp=ts, direction=-1,
                score=compression_score(
                    width_atr=range_def.width / atr,
                    displacement_atr=(range_def.low - c[j]) / atr,
                    confirm_body_atr=abs(c[j] - o[j]) / atr),
                kind=self.name,
                factors=factors,
                entry_ref=c[j],
                invalidation=h[j] + STOP_BUFFER_ATR * atr,
                targets=[range_def.low - range_def.width],
                atr=atr,
                context={"range": range_def.to_dict(),
                         "edge": range_def.low,
                         "absorption": absorption})
        return None


RANGE_PLAYBOOKS = (
    RangeSweepReclaimPlaybook,
    RangeQMPlaybook,
    RangeMeanReversionPlaybook,
    RangeCompressionBreakoutPlaybook,
)
