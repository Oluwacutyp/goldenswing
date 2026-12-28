"""Levels H4 SUP Buy M15 — the reference bot's "Levels H4 SUP Buy
M15" (one of the six strategies of GOLDHUNTER API | BLACK LABEL),
built by the consolidated-desk lane (owner order 2026-12-11),
FIXED 2026-12-11 by the route-fix lane.

The strategy: H4 support levels (confirmed H4 swing lows, read by
:mod:`goldenswing.live.levels`) with the M15 entry — a buy when an
M15 bar touches an H4 support and closes above it (a hold), AND
the touch is QM-confirmed.  Longs only ("SUP Buy").

The FIXED construction (the qm construction — the decomposition
lane proved the desk route's -0.107 R/trade is fully accounted
for by four construction choices, ranked; the fix implements them
together, in that order):
- ENTRY: the H4 level itself (a resting limit), never the hold-bar
  close.  Entering at the hold-bar close flipped the trade from
  +3.15 to -2.93 pts/trade and skipped 60% of qm setups — by the
  time the level is confirmed held, the move is spent.
- SELECTIVITY: QM confirmation required — a bullish M15 Quasimodo
  touch (the same _QMEngine with M15_PARAMS the levels_qm route
  uses) on the hold bar or the bar before, with the QM level within
  0.5 H4-ATR of the H4 level.  A bare hold with no QM confirmation
  does not produce a candidate.
- EXIT: the structural neckline target (the confirming touch's
  neckline, a single target, full exit), never the fixed 1.5R TP1.
  The neckline must pay >= 1.0R from the level or the setup is
  skipped (the qm route's min_target_r gate, measured from the
  level).
- STOP / INVALIDATION: the confirming touch's head, minus the QM
  stop buffer (0.25x the touch bar's simple-mean ATR(14)) — a
  head-based invalidation, not level - 0.25 ATR.  With entry at the
  level and invalidation at level - 0.25 ATR the invalidation leg
  would be 0.25x ATR and the geometry floor (0.50x) would refuse
  every candidate; the head-based invalidation is what lets the
  fixed construction pass the floor.  The stop is otherwise
  UNCHANGED by this build (the decomposition proved it
  points-neutral; re-measure after).  The broker stop (invalidation
  - 0.25 ATR) is applied downstream by planned_stop, unchanged.
- RECLAIM: a broken H4 level is dead as support until an H4 close
  reclaims it AND the reclaim holds one more H4 bar.  A touch
  inside the reclaiming bar does not count.  The old validity was
  permanent-on-first-break with no reclaim state — fixed here.
  A hold that fails any gate (validity, QM confirmation, 1R gate)
  does NOT consume the (level, H4 bar) dedupe key, so a later hold
  on the same level in the same H4 bar can still fire.

One signal per (level, H4 bar): the level is constant within an H4
bar, so a second touch on the same level before the next H4 bar
closes is the same opportunity, not a new one.  This is a dedupe,
not a filter — the opportunity is recorded once.

The playbook is LIVE on the demo (owner directive 2026-10-22, and
the no-shadow order 2026-12-10).  Re-measured 2026-12-11 on the
fresh export (24,456 M15 bars, $0.24 spread) — see
~/workspace/gs-route-fix-verify/LANE_RECORD.md for the table.
"""
from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pandas as pd

from ..backtest.harness import Outcome
from ..contextmap import HuntingGround
from ..golden.detector import GoldenSignal
from ..live import levels as _lv
from ..live.trend_momentum import last_formation_bar
from .base import Candidate, EngineContext, Playbook
from .levels_qm import M15_PARAMS
from .qm_m5 import (
    SPREAD,
    _arrays,
    _Broken,
    _Pivot,
    _prune_restored,
    _QMEngine,
    _simulate,
    _Touch,
    _Triple,
)
from .signal_sanity import (
    bar_index,
    direction_of,
    fin_pos,
    signal_sane,
    snapshot_signal,
)
from .sweep_reversal import strict_band_ok

FORMATION_TF = "H4"
TRIGGER_TF = "M15"

#: Touch tolerance at the level (M15 ATR) — the same 0.05 ATR the
#: H4 level read uses for a test.
TOUCH_TOL_ATR = 0.05
#: ATR length for the M15 touch read (Wilder ATR(14)).
ATR_N = 14
#: Base score for a confirmed hold (the QM family's base_score and
#: the GoldenSignal.is_golden threshold: 60.0 = qualifying setup).
#: Unmeasured — forward live-demo performance is the measurement.
BASE_SCORE = 60.0
#: QM-confirmation tolerance: the confirming touch's QM level must
#: sit within this many H4-ATR of the H4 level (the same 0.5
#: H4-ATR the levels_qm route uses for at_level).
QM_TOL_H4_ATR = 0.5
#: The confirming QM touch may be on the hold bar or the bar
#: before it (the measurement: the [m-1, m] window is where the
#: edge is; a wider window dilutes it).
QM_WINDOW_BARS = 1
#: The neckline must pay at least this many R from the level or
#: the setup is skipped (the qm route's min_target_r, measured
#: from the level rather than from the QM level).
MIN_TARGET_R = 1.0
#: The M15 frame's spread column is in POINTS; the measured point
#: for XAUUSDm is 0.001 (3-decimal quotes — the spread correction
#: of 2026-12-11: tick ask-bid median 0.20, $0.24/trade, not
#: $2.40).  The runner's friction gate normalizes through the
#: broker spec's point live (gold_spec()'s 0.001 fallback) — the
#: same 0.001, since the point-size lane (2026-12-12) corrected
#: the fallback defaults that still claimed 0.01.
SPREAD_POINT = 0.001


class LevelsH4SupBuyPlaybook(Playbook):
    """H4 support buy on the M15 trigger, QM-confirmed.  Longs only."""

    name = "levels_h4_sup_buy"
    description = (
        "H4 support buy on M15: a confirmed H4 swing-low support, "
        "entered at the level (resting limit) on the M15 bar that "
        "touches it and closes above it (a hold), confirmed by a "
        "bullish M15 Quasimodo touch at the level; stop beyond the "
        "QM head, target the neckline"
    )
    live = True  # LIVE on the demo (owner directive 2026-10-22):
    # unmeasured — forward live-demo performance is the measurement.
    live_threshold = 0.0  # every qualifying hold is graded
    context_description = (
        "H4 support (confirmed swing low, swing_n=3) + M15 hold "
        "(touch within 0.05 ATR, close above the level), QM-confirmed "
        "(bullish M15 Quasimodo touch on the hold bar or the bar "
        "before, QM level within 0.5 H4-ATR of the support), entered "
        "at the level, stop beyond the QM head, target the neckline. "
        "Longs only. A broken H4 level is dead until an H4 close "
        "reclaims it AND the reclaim holds one more H4 bar. "
        "Session-agnostic UNTIL measured — timezone/session mapping "
        "is a separate task and must not be assumed here. "
        "EXECUTION (consolidated desk, 2026-12-11): the MT5 runner "
        "evaluates this playbook on its native M15 route "
        "(_run_levels_h4) over the real M15 frame with the real H4 "
        "frame threaded via set_formation — it is NOT fed H1 bars "
        "by the roster.  Re-measured 2026-12-11 on the fresh export "
        "(see gs-route-fix-verify/LANE_RECORD.md)."
    )
    #: Session-agnostic until measured (timezone mapping is Task 2).
    session_scope = "any"
    #: No measured context map yet — fires everywhere, no map bonuses.
    hunting_ground = HuntingGround(excluded=set(), bonuses={})
    regime_scope = "both"


    def check_live_signal(self, signal, ctx: EngineContext,
                          context: dict | None = None
                          ) -> tuple[bool, str]:
        # No fact gate of its own: the signal must still be a
        # tradable shape (exact direction/bar, invalidation on
        # the loss side, targets ahead) — a scanner regression
        # minting wrong-side geometry dies here, not at the desk.
        # Round8 slice C: ONE snapshot (the getattr pre-reads let
        # an evil __eq__ kind / flipping direction through) and
        # the STRICT band (live_band alone let atr 3000 make the
        # entry/risk bands vacuous).
        snap = snapshot_signal(signal)
        if snap is None:
            return False, "signal answers differently per read"
        if type(snap["kind"]) is not str or snap["kind"] != self.name:
            return False, (
                f"signal kind {snap['kind']!r} != {self.name!r}")
        if direction_of(snap["direction"]) != 1:
            return False, "levels_h4_sup_buy is long-only"
        frozen = SimpleNamespace(**snap)
        ok, reason = signal_sane(frozen, ctx)
        return strict_band_ok(frozen, ctx) if ok else (ok, reason)

    def __init__(self) -> None:
        self._processed = -1  # last TRIGGER bar scanned
        # Threaded by the runner per scan (the auction set_formation
        # idiom).  No formation frame = honestly produces nothing.
        self._formation_tf = FORMATION_TF
        self._formation_frame = None
        # (level price, H4 bar) already signalled — one signal per
        # (level, H4 bar): a repeat touch before the next H4 bar
        # closes is the same opportunity.
        self._signalled: set[tuple[float, int]] = set()
        # The persistent QM engine for the live path (the batch path
        # builds a fresh engine per candidates() call, so the two
        # can never drift — one machine, one params row).
        self._qm_engine = _QMEngine(M15_PARAMS)
        # The QM touches from the last scanned bar: the confirming
        # touch may be on the hold bar or the bar before it, so the
        # previous bar's touches ride into the next bar's read.
        self._qm_prev: list[_Touch] = []

    # -- threading (the set_formation idiom) -------------------

    def set_formation(self, frame, tf) -> None:
        """The formation clock + its frame for the scan about to
        run (the scan's own frame is the trigger clock's)."""
        # Respelled formation TF is not H4 (play7b).
        self._formation_tf = tf if tf == FORMATION_TF else ""
        self._formation_frame = frame if tf == FORMATION_TF \
            else None
        if self._formation_frame is not None:
            try:
                n_f = len(self._formation_frame)
            except TypeError:
                n_f = 0
            self._signalled = {(p_, f_) for p_, f_
                               in self._signalled if f_ < n_f}

    # -- detection ---------------------------------------------

    def _level_context(self, prep: _lv.PreparedLevels,
                       level: _lv.SupportLevel,
                       df: pd.DataFrame, m: int, f_idx: int,
                       atr_m15: np.ndarray,
                       h4_atr: np.ndarray | None = None) -> dict:
        """Structured H4 + M15 context for the level the touch bar
        held — the assessment record's evidence, computed from the
        real frames, never asserted.

        Every count is CAUSAL to the asking H4 bar ``f_idx``: the
        H4 tests, the last test and the validity read count only
        H4 bars closed by ``f_idx`` (the level's own ``tests``
        counts the whole threaded frame, which in a replay runs
        past the touch — the record must not).  Every claim names
        its source bar (H4 / M15 timestamps inline).  A piece
        that cannot be measured is recorded as unmeasured, never
        invented.

        The validity is a RECLAIM STATE MACHINE (route fix
        2026-12-11), not the old permanent-on-first-break: a level
        is intact until an H4 close goes below it (broken); a
        close back above it moves it to reclaiming; a second close
        above it confirms the reclaim (reclaimed, valid again); a
        close below it from reclaiming or reclaimed re-breaks it.
        Valid = intact or reclaimed.  A touch inside the
        reclaiming bar does not count.
        """
        h4 = prep.frame

        def _ts(idx: int) -> str:
            return str(df.index[idx])

        def _hts(idx: int) -> str:
            return str(h4.index[idx])

        atr = float(atr_m15[m]) if m < len(atr_m15) else 0.0
        tol_m15 = TOUCH_TOL_ATR * atr if atr > 0 else 0.0
        low = float(df["low"].iloc[m])
        close = float(df["close"].iloc[m])
        # --- H4: causal tests / last test / validity -----------
        h4_lows = np.asarray(h4["low"], dtype=float)
        h4_closes = np.asarray(h4["close"], dtype=float)
        if h4_atr is None:
            h4_atr = _lv.atr(h4)
        tol_h4 = _lv.TOUCH_TOL_ATR * float(h4_atr[level.bar_idx]) \
            if level.bar_idx < len(h4_atr) \
            and float(h4_atr[level.bar_idx]) > 0 else 0.0
        tests = 0
        last_test = -1
        # The reclaim state machine over the H4 closes from the
        # level's first appearance to the asking bar.
        state = "intact"
        broken_at = -1
        reclaim_at = -1
        reclaim_confirmed_at = -1
        for j in range(level.first_seen, f_idx + 1):
            if h4_lows[j] <= level.price + tol_h4 \
                    and h4_closes[j] > level.price:
                tests += 1
                last_test = j
            cj = h4_closes[j]
            if state == "intact" and cj < level.price:
                state = "broken"
                broken_at = j
            elif state == "broken" and cj > level.price:
                state = "reclaiming"
                reclaim_at = j
            elif state == "reclaiming" and cj > level.price:
                state = "reclaimed"
                reclaim_confirmed_at = j
            elif state in ("reclaiming", "reclaimed") and cj < level.price:
                state = "broken"
        if tests > 0:
            bars_since = int(f_idx - last_test)
            last_test_ts = _hts(last_test)
            fresh = (f"last tested {bars_since} H4 bar(s) ago "
                     f"({last_test_ts})")
        else:
            bars_since = None
            last_test_ts = None
            fresh = "fresh — never tested since formation"
        if state == "intact":
            valid = True
            validity = ("intact — no H4 close below the level since "
                        f"formation ({_hts(level.first_seen)})")
        elif state == "reclaimed":
            valid = True
            validity = ("reclaimed — an H4 close went below the level "
                        f"at {_hts(broken_at)} (H4 bar {broken_at}), "
                        "then closed back above it at "
                        f"{_hts(reclaim_at)} (H4 bar {reclaim_at}) and "
                        "held above it at "
                        f"{_hts(reclaim_confirmed_at)} "
                        f"(H4 bar {reclaim_confirmed_at})")
        elif state == "reclaiming":
            valid = False
            validity = ("reclaiming — an H4 close went below the level "
                        f"at {_hts(broken_at)} (H4 bar {broken_at}), "
                        "then closed back above it at "
                        f"{_hts(reclaim_at)} (H4 bar {reclaim_at}), "
                        "but the reclaim has not held one more H4 bar "
                        "yet")
        else:  # broken
            valid = False
            validity = ("broken — an H4 close went below the level "
                        f"at {_hts(broken_at)} (H4 bar {broken_at})")
        # --- M15: the approach into the level ------------------
        swept = low < level.price
        sweep_depth = (level.price - low) if swept else 0.0
        sweep_atr = (sweep_depth / atr) if swept and atr > 0 else 0.0
        prior: list[int] = []
        for k in range(max(0, m - 20), m):
            if float(df["low"].iloc[k]) <= level.price + tol_m15 \
                    and float(df["close"].iloc[k]) > level.price:
                prior.append(int(k))
        if m >= 3:
            descended = all(
                float(df["close"].iloc[k]) > level.price
                for k in range(m - 3, m))
        else:
            descended = False
        approach = ("price descended into the level from above "
                    "(the 3 closes before the touch bar were all "
                    "above it)" if descended else
                    "price was already around the level in the "
                    "bars before the touch bar")
        return {
            "level_price": float(level.price),
            "swing_low_bar_idx": int(level.bar_idx),
            "swing_low_bar_ts": _hts(level.bar_idx),
            "first_seen_idx": int(level.first_seen),
            "first_seen_ts": _hts(level.first_seen),
            "construction": ("confirmed swing low — lowest low, "
                             "3 bars each side"),
            "tests": int(tests),
            "last_test_idx": (int(last_test)
                              if last_test >= 0 else None),
            "last_test_ts": last_test_ts,
            "bars_since_last_test": bars_since,
            "freshness": fresh,
            "valid": bool(valid),
            "validity": validity,
            "level_state": state,
            "broken_at_idx": (int(broken_at)
                              if broken_at >= 0 else None),
            "broken_at_ts": (_hts(broken_at)
                             if broken_at >= 0 else None),
            "reclaim_at_idx": (int(reclaim_at)
                               if reclaim_at >= 0 else None),
            "reclaim_at_ts": (_hts(reclaim_at)
                              if reclaim_at >= 0 else None),
            "reclaim_confirmed_at_idx": (
                int(reclaim_confirmed_at)
                if reclaim_confirmed_at >= 0 else None),
            "reclaim_confirmed_at_ts": (
                _hts(reclaim_confirmed_at)
                if reclaim_confirmed_at >= 0 else None),
            "touch_bar_idx": int(m),
            "touch_bar_ts": _ts(m),
            "touch_low": float(low),
            "touch_close": float(close),
            "swept_below": bool(swept),
            "sweep_depth": float(sweep_depth),
            "sweep_depth_atr": float(sweep_atr),
            "prior_m15_touches": len(prior),
            "prior_m15_touch_bars": prior,
            "approach": approach,
        }

    def _detect_at(self, prep: _lv.PreparedLevels,
                   df: pd.DataFrame, m: int,
                   f_idx: int,
                   atr_m15: np.ndarray,
                   h4_atr: np.ndarray,
                   qm_touches: list[_Touch] | None = None) -> GoldenSignal | None:
        """The M15 hold at bar ``m`` against the H4 levels usable
        by formation bar ``f_idx``, QM-confirmed.  None when there
        is no hold, when the level is not valid (broken / still
        reclaiming), when no bullish QM touch confirms the level,
        or when the neckline pays < 1.0R from the level.

        A hold that fails any gate does NOT consume the (level,
        H4 bar) dedupe key — a later hold on the same level in the
        same H4 bar can still fire.  The key is consumed only when
        a signal is produced.

        The signal carries the trade's construction on
        ``sig._qm_touch``: the confirming touch re-based at the
        level (qm_level = the H4 level, touch_index = the hold
        bar), so the batch path simulates exactly the trade the
        live path places — entry at the level, stop beyond the
        head, neckline target, 16-bar hold.
        """
        if m < 0 or m >= len(df) or f_idx < 0:
            return None
        low = float(df["low"].iloc[m])
        close = float(df["close"].iloc[m])
        atr = float(atr_m15[m]) if m < len(atr_m15) else 0.0
        if atr <= 0:
            return None
        tol = TOUCH_TOL_ATR * atr
        # The nearest support to the bar's low (either side): a
        # touch is the low reaching the level within tolerance —
        # the level may sit a fraction above the low (the bar
        # dipped just through it) or just below it.
        level = prep.nearest_support(low, f_idx)
        if level is None:
            return None
        # Touch: the bar's low reached the level (within tolerance).
        if low > level.price + tol:
            return None
        # Hold: the bar closed ABOVE the level.  A close below it
        # is a broken level, not a trade.
        if close <= level.price:
            return None
        # Validity (the reclaim state machine): a broken level is
        # dead until reclaimed AND held one more H4 bar.  A failed
        # gate does not consume the dedupe key.
        ctx = self._level_context(prep, level, df, m, f_idx, atr_m15,
                                  h4_atr)
        if not ctx["valid"]:
            return None
        # QM confirmation: a bullish touch on the hold bar or the
        # bar before, with its QM level within 0.5 H4-ATR of the
        # H4 level.  A bare hold with no confirmation is not a
        # candidate.
        h4_atr_f = float(h4_atr[f_idx]) \
            if f_idx < len(h4_atr) else 0.0
        if h4_atr_f <= 0:
            return None
        qm_tol = QM_TOL_H4_ATR * h4_atr_f
        touch = None
        for cand in (qm_touches or []):
            if cand.direction != +1 \
                    or type(cand.direction) is not int \
                    or cand.touch_index not in (m, m - 1) \
                    or not 0 <= cand.break_index < cand.touch_index \
                    or fin_pos(cand.qm_level) is None \
                    or fin_pos(cand.head) is None \
                    or fin_pos(cand.neckline) is None \
                    or fin_pos(cand.atr) is None:
                continue
            if abs(cand.qm_level - level.price) <= qm_tol:
                touch = cand
                break
        if touch is None:
            return None
        # The trade's construction, re-based at the level: entry is
        # the H4 level (a resting limit), the stop is beyond the
        # confirming touch's head, the target is its neckline.
        trade_touch = replace(touch, qm_level=float(level.price),
                              touch_index=m)
        entry = float(level.price)
        stop = trade_touch.stop
        risk = trade_touch.risk
        if risk <= 0:
            return None
        # Geometry floor (fail-closed): invalidation must sit
        # >= 0.50xATR from entry.  A head a hair below the
        # level gives risk ~0 and R explodes (-46R on the
        # real export) — refuse at construction, live and
        # research paths alike.
        if touch.atr > 0 and risk < 0.50 * touch.atr:
            return None
        target = trade_touch.neckline
        target_r = trade_touch.target_r
        if target_r < MIN_TARGET_R:
            return None
        key = (level.price, f_idx)
        if key in self._signalled:
            return None
        self._signalled.add(key)
        ts = df.index[m] if hasattr(df.index[m], "isoformat") else m
        sig = GoldenSignal(
            index=m, timestamp=ts, direction=+1,
            score=BASE_SCORE, kind="levels_h4_sup_buy",
            factors=[
                (f"H4 support {level.price:.1f} held "
                 f"(swing low, bar {level.bar_idx}, "
                 f"{level.tests} prior H4 test(s))"),
                (f"M15 bar {m} touched within {tol:.2f} and closed "
                 f"above at {close:.1f}"),
                (f"QM-confirmed at the level (QM level "
                 f"{touch.qm_level:.1f}, head {touch.head:.1f}, "
                 f"neckline {touch.neckline:.1f}, break bar "
                 f"{touch.break_index}, touch bar "
                 f"{touch.touch_index})"),
            ],
            entry_zone=(entry, entry),
            entry_ref=entry,
            invalidation=stop,
            targets=[target],
            atr=touch.atr,
        )
        sig._qm_touch = trade_touch
        # Structured H4 + M15 context for the assessment record
        # (owner order 2026-12-11): the level's construction,
        # tests, freshness and validity from the real H4 frame,
        # the M15 approach into the level, the QM confirmation,
        # and the relationship between the two — every claim
        # computed here from the frames, with its source bar named.
        inv_x = risk / touch.atr if touch.atr > 0 else 0.0
        tgt_x = (target - entry) / touch.atr if touch.atr > 0 else 0.0
        ctx["qm_confirmation"] = {
            "qm_level": float(touch.qm_level),
            "head": float(touch.head),
            "neckline": float(touch.neckline),
            "break_index": int(touch.break_index),
            "break_ts": str(df.index[touch.break_index])
            if 0 <= touch.break_index < len(df) else None,
            "touch_index": int(touch.touch_index),
            "touch_ts": str(df.index[touch.touch_index])
            if 0 <= touch.touch_index < len(df) else None,
            "atr": float(touch.atr),
            "target_r_from_level": float(target_r),
            "tags": list(touch.tags or []),
        }
        ctx["relationship"] = (
            "M15 hold confirms the H4 support — the touch bar "
            f"closed above the level at {close:.2f} after touching "
            f"it" + ("; it swept below the level first, a rejection "
                     "that strengthens the confirmation"
                     if ctx["swept_below"] else
                     "; no sweep below the level, the low held "
                     "above it") +
            f"; a bullish QM touch at the level (QM level "
            f"{touch.qm_level:.1f}, head {touch.head:.1f}, neckline "
            f"{touch.neckline:.1f}) confirms the level as a buy")
        ctx["trade"] = (
            f"H4 support with {ctx['tests']} prior H4 hold(s) "
            f"({ctx['freshness']}) + M15 hold at the level, "
            f"QM-confirmed; entry {entry:.2f} (the level, resting "
            f"limit), stop {stop:.2f} (head {touch.head:.2f} - 0.25 "
            f"ATR, {inv_x:.2f}x ATR), TP {target:.2f} (the neckline, "
            f"{target_r:.2f}R, {tgt_x:.2f}x ATR), invalidation exit "
            "on a close below the head, hold 16 bars")
        sig.live_context = {"h4_level": ctx}
        return sig

    def _scan(self, df, start: int, end: int,
              engine: _QMEngine | None = None):
        """[(m, signal)] for trigger bars start..end.
        One causal code path for live_signal and candidates:
        each trigger bar's read sees formation bars closed by
        that trigger bar's close, and trigger bars <= itself.
        The QM engine advances through EVERY bar in the range
        (even bars with no usable formation bar — its pivot state
        must not drift), and the previous bar's touches ride into
        each bar's read (the confirming touch may be on the hold
        bar or the bar before it)."""
        if self._formation_frame is None:
            return []
        engine = engine if engine is not None else self._qm_engine
        prep = _lv.PreparedLevels(self._formation_frame)
        atr_m15 = _lv.atr(df, ATR_N)
        h4_atr = _lv.atr(self._formation_frame)
        o, h, l, c = _arrays(df)
        # The live path's persistent engine keeps its previous
        # bar's touches on the instance; a fresh batch engine
        # starts with none.
        prev = (list(self._qm_prev)
                if engine is self._qm_engine else [])
        out = []
        for m in range(start, end + 1):
            touches_m = engine.process(o, h, l, c, m, collect=True)
            qm_touches = prev + touches_m
            prev = touches_m
            f_idx = last_formation_bar(
                df, m, self._formation_frame,
                formation_tf=self._formation_tf,
                trigger_tf=TRIGGER_TF)
            if f_idx < 0:
                continue
            sig = self._detect_at(prep, df, m, f_idx, atr_m15,
                                  h4_atr, qm_touches)
            if sig is not None:
                out.append((m, sig))
        if engine is self._qm_engine:
            self._qm_prev = prev
        return out

    def live_signal(self, states: list, t: int, df=None) -> list:
        if df is None or isinstance(t, bool) \
                or not isinstance(t, (int, np.integer)) \
                or t < 0 or t >= len(df):
            return []
        t = int(t)
        if t <= self._processed:
            return []  # replayed bar: never rewind (fvg_limit rule)
        out = [sig for _m, sig in
               self._scan(df, self._processed + 1, t)]
        self._processed = t
        return out

    def candidates(self, ctx: EngineContext) -> list[Candidate]:
        """The research path: ctx.df is the TRIGGER frame
        and the formation frame must be threaded via
        set_formation (the family is a two-clock detector;
        unthreaded, it honestly produces nothing).

        The batch outcome is the QM trade machine (_simulate on
        the signal's re-based touch — entry at the level, stop
        beyond the head, neckline target), NET of spread charged
        inside _simulate (qmlevels lane: the entry-bar spread
        column subtraction here double-charged once the QM
        machine charged its own).  The old path simulated
        a next-bar-open entry with a flat $0.45/oz cost; the fixed
        construction is simulated as the trade it is.
        """
        df = ctx.df
        if df is None or len(df) < 30 \
                or self._formation_frame is None:
            return []
        o, h, l, c = _arrays(df)
        out: list[Candidate] = []
        # Batch research must not consume the live dedupe set
        # (play7b): a candidates() call used to silence the
        # live signal for that (level, H4 bar) forever.
        saved_signalled = set(self._signalled)
        try:
            scanned = self._scan(df, 0, len(df) - 1,
                                 engine=_QMEngine(M15_PARAMS))
        finally:
            self._signalled = saved_signalled
        for m, sig in scanned:
            if sig.index + 1 >= len(df):
                # The signal fired on the LAST bar: there is no
                # next bar to simulate an outcome on.  The live
                # route scans exactly this shape (the frame as of
                # the touch's own close) — a just-fired signal is
                # an OPEN trade, not a failed one.  Carry it as an
                # unresolved outcome (r_net 0.0, exit "open"); the
                # route's executor, not the simulator, decides it.
                oc = Outcome(signal=sig, entry_index=sig.index,
                             exit_index=sig.index, exit_reason="open",
                             r_net=0.0, hold_bars=0)
                out.append(Candidate(
                    playbook=self.name, outcome=oc,
                    base_score=float(sig.score),
                    thesis=(f"{self.name} long @ {sig.entry_ref:.1f} "
                            f"(bar {m}): {'; '.join(sig.factors)}"),
                    context=dict(sig.live_context
                                 if hasattr(sig, "live_context")
                                 else {})))
                continue
            touch = getattr(sig, "_qm_touch", None)
            if touch is None:
                continue
            sim = _simulate(touch, o, h, l, c)
            if sim is None:
                continue
            _, _, _, r, exit_idx, reason = sim
            oc = Outcome(signal=sig, entry_index=m,
                         exit_index=exit_idx, exit_reason=reason,
                         r_net=r, hold_bars=exit_idx - m,
                         r_gross=r + SPREAD / touch.risk,
                         r_risk_usd=float(touch.risk),
                         precharged_spread_usd=SPREAD)
            out.append(Candidate(
                playbook=self.name, outcome=oc,
                base_score=float(sig.score),
                thesis=(f"{self.name} long @ {sig.entry_ref:.1f} "
                        f"(bar {m}): {'; '.join(sig.factors)}"),
                context=dict(sig.live_context
                             if hasattr(sig, "live_context") else {})))
        return out

    def export_state(self) -> dict:
        return {"processed": self._processed,
                "signalled": [[p, f] for p, f in
                              sorted(self._signalled)],
                "pivots": [p.to_dict()
                           for p in self._qm_engine.pivots],
                "pending": [tr.to_dict()
                            for tr in self._qm_engine.pending],
                "broken": [br.to_dict()
                           for br in self._qm_engine.broken],
                "qm_prev": [_touch_dict(t)
                            for t in self._qm_prev]}

    def import_state(self, state: dict) -> None:
        state = state if isinstance(state, dict) else {}
        proc = state.get("processed", -1)
        self._processed = proc if type(proc) is int \
            and -1 <= proc <= 10 ** 7 else -1
        # Exact or absent (round6): float("3700.5")/int("3")/NaN
        # signalled entries fabricated already-traded levels.
        raw = state.get("signalled", [])
        self._signalled = set()
        if isinstance(raw, (list, tuple)):
            for entry in raw[-100000:]:
                if isinstance(entry, (list, tuple)) \
                        and len(entry) == 2:
                    price = fin_pos(entry[0])
                    bar = bar_index(entry[1])
                    if price is not None and bar is not None \
                            and bar <= self._processed:
                        self._signalled.add((price, bar))
        # {} means RESET (fresh load / rebase fast-forward): build
        # a FRESH engine, never keep stale streaming state.
        self._qm_engine = _QMEngine(M15_PARAMS)
        for attr, cls in (("pivots", _Pivot), ("pending", _Triple),
                          ("broken", _Broken)):
            raw = state.get(attr, [])
            setattr(self._qm_engine, attr,
                    [r for r in map(cls.from_dict, raw[-100_000:])
                     if r is not None]
                    if isinstance(raw, (list, tuple)) else [])
        _prune_restored(self._qm_engine, self._processed,
                        M15_PARAMS.swing_n)
        raw = state.get("qm_prev", [])
        # qm_prev is the LAST scanned bar's touches: a future
        # or ancient restored touch confirming the next hold
        # is forged state (play7b).
        prev, seen_prev = [], set()
        if isinstance(raw, (list, tuple)):
            for r in map(_touch_from_dict, raw[-1000:]):
                if r is None \
                        or r.touch_index != self._processed:
                    continue
                key = (r.direction, r.touch_index, r.qm_level,
                       r.head, r.neckline, r.break_index)
                if key in seen_prev:
                    continue
                seen_prev.add(key)
                prev.append(r)
        self._qm_prev = prev


def _touch_dict(t: _Touch) -> dict:
    """A _Touch as plain data (for export_state)."""
    return {"direction": int(t.direction),
            "touch_index": int(t.touch_index),
            "qm_level": float(t.qm_level),
            "head": float(t.head),
            "neckline": float(t.neckline),
            "break_index": int(t.break_index),
            "p0_index": int(t.p0_index),
            "p1_index": int(t.p1_index),
            "p2_index": int(t.p2_index),
            "atr": float(t.atr),
            "tags": list(t.tags or []),
            "stop_buffer_atr": float(t.stop_buffer_atr),
            "max_hold_bars": int(t.max_hold_bars),
            "min_target_r": float(t.min_target_r)}


def _touch_from_dict(d: dict) -> _Touch | None:
    """The inverse of _touch_dict, exact or absent (round6):
    coerced text/bool or wrong-side QM geometry fabricated a
    completed touch that never formed."""
    if not isinstance(d, dict):
        return None
    from .signal_sanity import facts_keys_ok
    if not facts_keys_ok(d, (
            "direction", "touch_index", "qm_level", "head",
            "neckline", "break_index", "p0_index", "p1_index",
            "p2_index", "atr", "tags", "stop_buffer_atr",
            "max_hold_bars", "min_target_r")):
        return None  # contradictory twin fact (round12)
    direction = direction_of(d.get("direction"))
    idx = {k: bar_index(d.get(k)) for k in
           ("touch_index", "break_index", "p0_index", "p1_index",
            "p2_index", "max_hold_bars")}
    price = {k: fin_pos(d.get(k)) for k in
             ("qm_level", "head", "neckline", "atr",
              "stop_buffer_atr", "min_target_r")}
    tags = d.get("tags")
    if tags is None:
        tags = []
    # Bounded exact tags + geometry (round10): secret/newline
    # tags journalled verbatim, atr/head/neckline at foreign
    # scale fabricated the confirming touch.
    if direction == 0 or None in idx.values() \
            or None in price.values() \
            or type(tags) not in (list, tuple) or len(tags) > 16 \
            or not all(t in ("sweep_head", "displacement_break")
                       for t in tags) \
            or len(set(tags)) != len(tags) \
            or price["qm_level"] < 100.0 \
            or price["atr"] > price["qm_level"] * 0.05 \
            or abs(price["qm_level"] - price["head"]) \
            > price["qm_level"] * 0.2 \
            or abs(price["neckline"] - price["qm_level"]) \
            > price["qm_level"] * 0.2 \
            or idx["max_hold_bars"] > 1000 \
            or price["stop_buffer_atr"] > 2.0 \
            or price["min_target_r"] > 100.0 \
            or not idx["p0_index"] < idx["p1_index"] \
            < idx["p2_index"] \
            or idx["p2_index"] + 3 > idx["break_index"] \
            or idx["break_index"] >= idx["touch_index"] \
            or (price["neckline"] - price["qm_level"]) \
            * direction <= 0 \
            or (price["qm_level"] - price["head"]) \
            * direction <= 0:
        return None
    return _Touch(direction=direction,
                  touch_index=idx["touch_index"],
                  qm_level=price["qm_level"], head=price["head"],
                  neckline=price["neckline"],
                  break_index=idx["break_index"],
                  p0_index=idx["p0_index"], p1_index=idx["p1_index"],
                  p2_index=idx["p2_index"], atr=price["atr"],
                  tags=list(tags),
                  stop_buffer_atr=price["stop_buffer_atr"],
                  max_hold_bars=idx["max_hold_bars"],
                  min_target_r=price["min_target_r"])
