"""LevelsQMPlaybook — "Levels H4 QM Buy M15" (LIVE on demo, measured).

The channel strategy, cracked on real MT5 XAUUSD data (M15 + H4,
2025-12-01 -> 2026-12-10; replay script
``~/workspace/gs-levels-qm-verify/prove/replay_levels_qm.py``).
A bullish M15 Quasimodo that forms AT an H4 level.  Long only.

THE FIVE QUESTIONS, answered by measurement (causal H4 — only H4
bars CLOSED before the decision bar count; an earlier replay run
that used bars with open <= T leaked unconfirmed pivots and
overstated the reclaim variant — the numbers below are the
causal run, NET of spread: the export's spread column, median
240 points = $0.24/trade (XAUUSDm point = 0.001; corrected
2026-12-11 — the first run deducted $2.40/trade at a 0.01 point,
10x the real cost, and every net figure below was re-measured at
$0.24; see gs-levels-qm-verify/PARENT_VERIFY.md), deducted per
trade in units of that trade's risk.
Gross R is shown in parentheses where the parity matters — the
playbook's own r_net is NET of the flat $0.24/risk charged
inside qm_m5._simulate since the qmlevels lane; the live
engine's friction gate separately handles costs at order time):

1. H4 LEVELS: fractal swing lows (swing_n=3) on H4 bars closed
   before the touch, within the last 20 H4 bars.  The QM level must
   sit within 0.48 H4-ATR(14) of the nearest such swing low
   (re-calibrated under Wilder 2026-12-11; was 0.5 on the legacy
   mean-TR ruler).
   A second definition also works: the previous DAY low (n=24,
   exp 0.859 net) — recorded as a hierarchy rung, not this
   playbook's gate.  Equal lows fired NEVER (n=0) under the
   tested definition — untested, not disproven.  H4 bullish order
   block needs an OB detector and is untested.
2. QM FORMATION: the shared QM engine's bullish QM (head low ->
   neckline high -> failed dip to the QM level -> close above the
   neckline -> retracement touch), on M15 with the M15 params row
   (calendar-structural equivalents of the M5 counts).
3. LOCATION: the QM level must be AT the level.  After-sweep is a
   SUBSET of at_level (all 8 swept touches were at_level) — tag,
   never gate.  After-reclaim does NOT add value (exp 0.333 net
   < baseline 0.527) — tag, never gate.  Variant C, the full
   sweep-AND-reclaim chain the independent corroboration preferred,
   fires only 3 times in 10 months (exp 0.575 net) — too rare to
   gate on, and no better per trade than at_level alone.
4. CONFIRMATION: first-touch entry (resting limit at the QM level).
   A confirmation entry costs most of the opportunity (qm_alone
   n 100 -> 23, exp 0.483 vs 0.527 net; at_level n 22 -> 6,
   exp 0.645 vs 0.696 net) for no per-trade gain.
5. MANAGEMENT: stop = head - 0.25 M15 ATR (engine default);
   target = the broken neckline (>= 1.0R gate); max hold 16 M15
   bars (4h — hold 32 adds nothing: at_level exp 0.669 vs 0.696).
   MEASURED alternatives, all in-sample and NOT implemented
   (switching on this data would be curve-fitting — a future
   out-of-sample A/B): 0.15 ATR stop (at_level exp 0.827, n=22);
   0.5 ATR stop (exp 0.879, win 80.0%, n=15); stop below the
   lower of head and H4 level at 0.5 ATR (exp 1.021, win 91.7%,
   n=12).

MEASURED (causal H4, first-touch, stop 0.25 ATR, neckline, hold 16,
NET of spread; gross in parentheses):
  M15 QM alone:            n=100, win 58.0%, +52.74R, PF 2.29, exp 0.527
                           (gross +55.67R, PF 2.40, exp 0.557)
  at_level (THIS playbook): n=22, win 68.2%, +15.32R, PF 3.13, exp 0.696
                           (gross +15.98R, PF 3.28, exp 0.726)
    halves: H1 exp 0.401 (n=8), H2 exp 0.866 (n=14) — positive both.
    sessions: Asia 6/7 wins (exp 1.237), overlap exp 0.550 (n=14),
    London n=0, NY n=0 — the reference trade was Asia 03:15 UTC.
  after_sweep:             n=8,  win 75.0%, +6.88R,  PF 4.36, exp 0.859
                           (gross +7.09R, PF 4.55, exp 0.886)
    (subset of at_level — no additional filtering value)
  after_reclaim:           n=20, win 55.0%, +6.66R,  PF 1.82, exp 0.333
                           (gross +8.23R, PF 2.20, exp 0.433)
    (BELOW baseline — not a gate)
  sweep_reclaim (Variant C): n=3, win 66.7%, +1.72R, PF 2.67,
    exp 0.575 — the full chain is RARE, not a gate.
  prev_day_low (2nd H4 definition): n=24, win 66.7%, +20.61R,
    PF 3.49, exp 0.859.
  H4 higher lows (variant 3, structure): n=58, win 62.1%, +41.14R,
    PF 2.90, exp 0.709 (gross +43.86R, PF 3.18, exp 0.769) —
    supported as a SEPARATE variant, recorded in the discovery
    ledger; not this playbook's gate.
  at_level+structure:     n=10, win 80.0%, +11.01R, PF 6.37,
    exp 1.101 — best per-trade combination, n too small to gate on.

DISTINCTNESS: genuinely distinct from qm_m5 and qm_d1 — a different
timeframe (M15) AND a different filter (H4 level).  qm_m5 has no H4
filter; qm_d1 is daily.  The M15 QM engine row is shared (one
engine, one simulator, one gate); only the H4-level filter and the
long-only rule are new.

H4 FRAME: threaded in by the runner via :meth:`set_h4_frame` (the
range family's precedent).  No H4 -> no signal.  There is NO
H4-resample fallback anywhere on this path.  A fractal swing low at
H4 bar j is only usable once bar j+3 has CLOSED.

STATUS: LIVE on the demo (owner doctrine 2026-11-25: no shadow —
the strategy is measured positive, forward live-demo performance
is the measurement, the same as qm_m5).  The Dec 11 03:15 UTC
reference trade is OUTSIDE the export used here; validate against
it when a fresh export covering Dec 11 arrives (owner cannot
export right now).
"""
from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..backtest.harness import Outcome
from ..contextmap import HuntingGround
from .base import Candidate, EngineContext, sound_ohlc_frame
from .qm_checklist import checklist_evidence
from .qm_m5 import (
    SPREAD,
    QMParams,
    QMPlaybookBase,
    _arrays,
    _atr,
    _QMEngine,
    _simulate,
    _to_signal,
)
from .signal_sanity import context_of, fin, fin_pos

#: H4 fractal swing_n (same fractal definition as the QM engine).
SWING_N_H4 = 3
#: H4 ATR window (same as the QM engine's ATR_N).
ATR_N_H4 = 14
#: Recent H4 swing lows considered (last 20 H4 bars ~= 3.3 days).
LEVEL_LOOKBACK_H4 = 20
#: "At level" tolerance in H4 ATR — 0.48, re-calibrated under Wilder
#: 2026-12-11 (see gs-atr-recalib-verify/LANE_RECORD.md): 0.48
#: reproduces the legacy-0.5 population (n=21 vs 22, Jaccard 0.955,
#: exp 0.692 vs 0.696; +structure byte-identical n=10, exp 1.099).
LEVEL_TOL_ATR = 0.48
#: H4 bars for the break-then-reclaim evidence tag.
RECLAIM_LOOKBACK_H4 = 10
#: Base score is a documented placeholder, NOT a measured score —
#: the same as every other sleeve until OOS calibrates it.
SLEEVE_BASE_SCORE = 60.0

#: M15 parameter row: ATR-relative thresholds identical to M5
#: (scale-free); legacy clock counts 40/16/16 for replay A/B
#: only — live validity is conviction re-judgment, age weight 0.
M15_PARAMS = QMParams(
    swing_n=3, atr_n=14, min_leg_atr=0.5, min_fail_atr=0.25,
    stop_buffer_atr=0.25, min_target_r=1.0,
    max_pattern_bars=40, max_retrace_bars=16, max_hold_bars=16,
    displacement_body_atr=1.0, min_stop_atr=0.25, max_stop_atr=3.5,
    base_score=SLEEVE_BASE_SCORE, kind="levels_qm", name="levels_qm",
)

#: Engine universe (XAUUSD M15 bars).  The feed universe, NOT a
#: validation claim — the replay window is the measurement.
VALIDATED_INSTRUMENTS = ("XAUUSD", "GC=F")


@dataclass(frozen=True)
class H4LevelContext:
    """The H4 level facts for one M15 touch (all causal — only H4
    bars CLOSED before the touch time)."""

    level_price: float
    level_bar: int
    level_dist_atr: float
    atr_h4: float
    reclaimed: bool
    structure_up: bool

    @property
    def at_level(self) -> bool:
        # Forged context facts read as not-at-level (round10):
        # a negative distance/ATR minted the level gate.
        dist, atr = self.level_dist_atr, self.atr_h4
        price, bar = self.level_price, self.level_bar
        return type(dist) in (int, float) \
            and type(atr) in (int, float) \
            and type(price) in (int, float) \
            and type(bar) is int and bar >= 0 \
            and price >= 100.0 and atr > 0 \
            and 0.0 <= dist <= LEVEL_TOL_ATR


def h4_swing_lows(h4_df) -> list[tuple[int, float]]:
    """Fractal swing lows (swing_n=3) on the H4 frame.

    Returns [(low_price)] in bar order.  A low at bar i
    is a pivot only when strictly lower than every other low in
    [i-3, i+3] — ties are never pivots.  The pivot is only USABLE
    once bar i+3 has closed; that causality is enforced by the
    caller (see :func:`h4_level_context`), not here.
    """
    try:
        from .base import sound_ohlc_frame
        if not sound_ohlc_frame(h4_df):
            return []
    except Exception:  # noqa: BLE001 - corrupt is absent
        return []
    low = h4_df["low"].to_numpy(dtype=float)
    out: list[tuple[int, float]] = []
    for i in range(SWING_N_H4, len(low) - SWING_N_H4):
        if low[i] < min(low[k] for k in range(i - SWING_N_H4,
                                             i + SWING_N_H4 + 1)
                        if k != i):
            out.append((i, float(low[i])))
    return out


def h4_level_context(h4_df, cutoff, qm_level) -> H4LevelContext | None:
    """H4 level facts usable at time ``cutoff`` for a QM at
    ``qm_level``.

    Causal: an H4 bar (timestamped by OPEN) is only usable once it
    has closed (open + 4h <= cutoff), and a fractal swing low at
    bar j is only confirmed once bar j+3 has closed.  Returns None
    when there is no usable H4 frame, no confirmed swing low in
    the lookback, or no usable ATR.
    """
    if h4_df is None or len(h4_df) < 20 \
            or not sound_ohlc_frame(h4_df):
        return None
    qm_level = fin_pos(qm_level)
    if qm_level is None:
        return None
    idx = h4_df.index
    # Live frames are UTC DatetimeIndex (TimeframeStack contract).
    # A RangeIndex frame (time as a column — the re-measurement
    # drive shape) used to die here with UFuncTypeError comparing
    # a float step to a timedelta, swallowed by earner
    # containment; degenerate shapes fail closed instead.
    if not isinstance(idx, pd.DatetimeIndex) or idx.hasnans:
        return None
    if not idx.is_monotonic_increasing or idx.has_duplicates \
            or len(idx) < 2:
        return None
    times = idx.values
    step = np.median(np.diff(times))
    # The frame must actually be H4 (play7b): an M15/D1 frame
    # in the H4 slot read its own clock as formation.
    if not np.timedelta64(235, "m") <= step \
            <= np.timedelta64(245, "m") \
            or np.min(np.diff(times)) < np.timedelta64(120, "m"):
        return None
    if not isinstance(cutoff, (pd.Timestamp,)) and not hasattr(
            cutoff, "tzinfo"):
        return None
    try:
        cut_ts = pd.Timestamp(cutoff)
    except (TypeError, ValueError):
        return None
    if pd.isna(cut_ts):
        return None
    if cut_ts.tzinfo is None:
        cut_ts = cut_ts.tz_localize("UTC")
    else:
        cut_ts = cut_ts.tz_convert("UTC")
    cut = cut_ts.to_datetime64()
    # Last CLOSED H4 bar: open + step <= cutoff.
    hc = int(np.searchsorted(times + step, cut, side="right") - 1)
    if hc < ATR_N_H4:
        return None
    # Stale H4 feed: last closed bar far behind the cutoff is
    # not a level read (TF + long weekend, play7b).
    if cut - (times[hc] + step) > np.timedelta64(100, "h"):
        return None
    h = h4_df["high"].to_numpy(dtype=float)
    l = h4_df["low"].to_numpy(dtype=float)
    c = h4_df["close"].to_numpy(dtype=float)
    atr_h4 = _atr(h, l, c, hc, ATR_N_H4)
    if not np.isfinite(atr_h4) or atr_h4 <= 0:
        return None
    # Confirmed swing lows within the lookback (j <= hc - 3).
    recent = [(j, p) for (j, p) in h4_swing_lows(h4_df)
              if hc - LEVEL_LOOKBACK_H4 <= j <= hc - SWING_N_H4]
    if not recent:
        return None
    level_bar, level_price = min(
        recent, key=lambda jp: abs(jp[1] - qm_level))
    dist = abs(level_price - qm_level) / atr_h4
    # Reclaim (evidence only): the nearest level was broken (an H4
    # close below it) and then reclaimed (an H4 close back above
    # it) within the last RECLAIM_LOOKBACK_H4 closed bars.
    reclaimed = False
    lo = max(0, hc - RECLAIM_LOOKBACK_H4 + 1)
    closes = c[lo:hc + 1]
    if np.any(closes < level_price) and np.any(closes > level_price):
        brk = max(k for k in range(lo, hc + 1) if c[k] < level_price)
        rcl = max(k for k in range(lo, hc + 1) if c[k] > level_price)
        reclaimed = rcl > brk
    # Structure (evidence only): the last two confirmed swing lows
    # ascending (H4 higher lows).
    confirmed = [p for (j, p) in h4_swing_lows(h4_df)
                 if j <= hc - SWING_N_H4]
    structure_up = (len(confirmed) >= 2
                    and confirmed[-1] > confirmed[-2])
    return H4LevelContext(
        level_price=level_price, level_bar=level_bar,
        level_dist_atr=dist, atr_h4=atr_h4, reclaimed=reclaimed,
        structure_up=structure_up)


class LevelsQMPlaybook(QMPlaybookBase):
    """Levels H4 QM Buy M15: bullish M15 QM at a confirmed H4 level.

    Uses the ONE shared QM engine (:class:`_QMEngine`) with the M15
    params row; the H4-level filter and the long-only rule are the
    only new machinery.  The H4 frame is threaded in via
    :meth:`set_h4_frame` (range precedent); no H4 -> no signal.
    """

    params = M15_PARAMS
    name = "levels_qm"
    description = (
        "Levels H4 QM Buy M15: bullish M15 Quasimodo at a confirmed "
        "H4 swing-low level — head low -> neckline high -> failed dip "
        "to the QM level -> close above the neckline -> limit at the "
        "QM level, stop beyond the head, target the broken neckline. "
        "The QM level must sit within 0.5 H4-ATR of a recent "
        "confirmed H4 swing low (causal: only H4 bars closed before "
        "the touch count). Long only."
    )
    live = True  # LIVE on the demo (owner doctrine 2026-11-25):
    # measured positive on a year of real MT5 data (see module
    # docstring); forward live-demo performance is the measurement.
    live_threshold = 0.0  # every qualifying touch is graded
    context_description = (
        "Levels H4 QM Buy M15, MEASURED on MT5 XAUUSD M15+H4 "
        "2025-12-01 -> 2026-12-10 (causal H4, net of spread): "
        "at_level n=22, win 68.2%, +15.32R, PF 3.13, exp 0.696 vs "
        "M15 QM alone n=100, win 58.0%, +52.74R, PF 2.29, "
        "exp 0.527 — the H4 level adds +32% expectancy per trade, "
        "positive in both halves (H1 0.401, H2 0.866), Asia 6/7 "
        "wins.  First-touch entry; confirmation costs the "
        "opportunity.  Stop head - 0.25 M15 ATR, target the broken "
        "neckline (>= 1.0R), max hold 16 M15 bars.  Reclaim is "
        "evidence only (exp 0.333 < baseline at the default stop); "
        "sweep-and-reclaim fires only 3x in 10 months.  Long only."
    )
    session_scope = "any"
    hunting_ground = HuntingGround(excluded=set(), bonuses={})

    def __init__(self) -> None:
        super().__init__()
        self._h4 = None

    def set_h4_frame(self, h4) -> None:
        """Thread the terminal's native H4 frame into the playbook.

        Owns a copy (round11): caller mutation after
        threading rewrote the H4 level read.  Called by the
        runner on every signal evaluation.
        No H4 -> no signal: there is NO H4-resample fallback
        anywhere on this path.
        """
        self._h4 = h4.copy(deep=True) \
            if type(h4) is pd.DataFrame else h4

    # ------------------------------------------------------- batch path
    def candidates(self, ctx: EngineContext) -> list[Candidate]:
        if self._h4 is None or not self._frame_ok(ctx.df):
            return []
        o, h, l, c = _arrays(ctx.df)
        engine = _QMEngine(self.params)
        out: list[Candidate] = []
        _n = len(o)
        _t0 = time.monotonic()
        for t in range(_n):
            if t and t % 2000 == 0:
                print(f"levels_qm candidates: bar {t}/{_n} "
                      f"({time.monotonic() - _t0:.0f}s, "
                      f"{len(out)} touches so far)", flush=True)
            for touch in engine.process(o, h, l, c, t, collect=True):
                if touch.direction != 1:
                    continue  # long only
                touch_time = ctx.df.index[touch.touch_index]
                h4_ctx = h4_level_context(self._h4, touch_time,
                                          touch.qm_level)
                if h4_ctx is None or not h4_ctx.at_level:
                    continue
                tags = ["at_level"]
                # Sweep (evidence only): wicked below the level and
                # closed back above it between the head and the touch.
                if (l[touch.p0_index:touch.touch_index + 1].min()
                        < h4_ctx.level_price
                        and c[touch.touch_index] >= h4_ctx.level_price):
                    tags.append("swept")
                if h4_ctx.reclaimed:
                    tags.append("reclaimed")
                if h4_ctx.structure_up:
                    tags.append("h4_higher_lows")
                sim = _simulate(touch, o, h, l, c)
                if sim is None:
                    continue
                entry, stop, target, r, exit_idx, reason = sim
                sig = _to_signal(
                    touch, ctx.df.index[touch.touch_index], self.params,
                    checklist=checklist_evidence(
                        touch, o, h, l, c,
                        timestamp=ctx.df.index[touch.touch_index],
                        h4_level=True))
                sig.live_context.update({
                    "h4_level": h4_ctx.level_price,
                    "h4_level_bar": h4_ctx.level_bar,
                    "h4_level_dist_atr": h4_ctx.level_dist_atr,
                    "h4_atr": h4_ctx.atr_h4,
                    "tags": list(sig.live_context.get("tags", [])) + tags,
                })
                outcome = Outcome(
                    signal=sig, entry_index=touch.touch_index,
                    exit_index=exit_idx, exit_reason=reason, r_net=r,
                    hold_bars=exit_idx - touch.touch_index,
                    r_gross=r + SPREAD / touch.risk,
                    r_risk_usd=float(touch.risk),
                    precharged_spread_usd=SPREAD,
                )
                thesis = (
                    f"{self.name} long (touch bar {touch.touch_index}): "
                    f"H4 level {h4_ctx.level_price:.1f} (H4 bar "
                    f"{h4_ctx.level_bar}, "
                    f"{h4_ctx.level_dist_atr:.2f} H4-ATR away) -> head "
                    f"{touch.head:.1f} (bar {touch.p0_index}) -> "
                    f"neckline {touch.neckline:.1f} (bar "
                    f"{touch.p1_index}) -> failed dip to QM level "
                    f"{touch.qm_level:.1f} (bar {touch.p2_index}) -> "
                    f"close through neckline (bar {touch.break_index}) "
                    f"-> limit at QM level {entry:.1f}, stop {stop:.1f}, "
                    f"target neckline {target:.1f} "
                    f"({touch.target_r:.2f}R)"
                    + (f", tags: {','.join(tags)}" if tags else "")
                )
                out.append(Candidate(
                    playbook=self.name, outcome=outcome,
                    base_score=self.params.base_score, thesis=thesis,
                    context=dict(sig.live_context)))
        return out

    def check_live_signal(self, signal, ctx: EngineContext,
                          context: dict | None = None) -> tuple[bool, str]:
        ok, reason = super().check_live_signal(signal, ctx, context)
        if not ok:
            return ok, reason
        c = context_of(signal, context)
        for k in ("h4_level", "h4_level_dist_atr"):
            if k not in c:
                return False, f"missing H4 level fact: {k}"
        if fin_pos(c["h4_level"]) is None:
            return False, "H4 level fact degenerate"
        dist = fin(c["h4_level_dist_atr"])
        if dist is None or dist < 0:
            return False, "H4 level distance degenerate"
        if dist > LEVEL_TOL_ATR:
            return False, (
                f"H4 level {dist:.2f} ATR away, "
                f"outside the {LEVEL_TOL_ATR} ATR tolerance")
        atr_h4 = fin_pos(c.get("h4_atr"))
        qm_level = fin_pos(c.get("qm_level"))
        if atr_h4 is None or qm_level is None or abs(
                abs(fin_pos(c["h4_level"]) - qm_level) / atr_h4
                - dist) > 1e-6:
            return False, "H4 level distance != stored facts"
        return True, ""

    # ------------------------------------------------------- live path
    def live_signal(self, states: list, t: int, df=None) -> list:
        """Incremental check at closed M15 bar ``t``.

        Returns the signal(s) whose QM level was touched on bar
        ``t`` AND sits at a confirmed H4 level — the same signal
        the batch path books the trade from.  No H4 -> no signal.
        """
        if df is None or isinstance(t, bool) \
                or not isinstance(t, (int, np.integer)) or t < 0 \
                or self._h4 is None or not self._frame_ok(df):
            return []
        t = int(t)
        o, h, l, c = _arrays(df)
        if t >= len(o):
            return []
        if t <= self._processed:
            return []
        out: list = []
        for t2 in range(self._processed + 1, t + 1):
            for touch in self._engine.process(o, h, l, c, t2,
                                              collect=(t2 == t)):
                if touch.direction != 1:
                    continue
                touch_time = df.index[t2]
                h4_ctx = h4_level_context(self._h4, touch_time,
                                          touch.qm_level)
                if h4_ctx is None or not h4_ctx.at_level:
                    continue
                tags = ["at_level"]
                if (l[touch.p0_index:touch.touch_index + 1].min()
                        < h4_ctx.level_price
                        and c[touch.touch_index] >= h4_ctx.level_price):
                    tags.append("swept")
                if h4_ctx.reclaimed:
                    tags.append("reclaimed")
                if h4_ctx.structure_up:
                    tags.append("h4_higher_lows")
                sig = _to_signal(
                    touch, df.index[t2], self.params,
                    checklist=checklist_evidence(
                        touch, o, h, l, c, timestamp=df.index[t2],
                        h4_level=True))
                sig.live_context.update({
                    "h4_level": h4_ctx.level_price,
                    "h4_level_bar": h4_ctx.level_bar,
                    "h4_level_dist_atr": h4_ctx.level_dist_atr,
                    "h4_atr": h4_ctx.atr_h4,
                    "tags": list(sig.live_context.get("tags", [])) + tags,
                })
                out.append(sig)
        self._processed = t
        return out
