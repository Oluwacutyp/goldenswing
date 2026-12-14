"""The route fix for levels_h4_sup_buy (2026-12-11): the desk
route's construction changed to the qm construction — entry at the
H4 level (resting limit), QM confirmation required, neckline target,
head-based invalidation, reclaim gate.  These tests prove the fixed
construction on synthetic frames carrying a REAL QM pattern (the
shared _QMEngine, M15_PARAMS), not a fabricated touch — except the
1R-gate test, which isolates the gate with a fabricated touch
(the engine's own 1R gate is the levels_qm tests' domain).

Frames: H4 (30 bars, a confirmed swing low at 3665, H4 bar 10,
first seen bar 13) + M15 (480 bars).  The M15 path forms a bullish
QM before the touch bar (300): head (swing low) 3660 at bar 250,
neckline (swing high) 3680 at bar 258, QM level (swing low) 3665
at bar 266, break (close above 3680) at bar 286, touch + hold at
bar 300 (low 3664, close 3668).  After the touch the price runs
to the neckline (bar 302 high 3681), so the candidate's outcome
is a target hit.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from goldenswing.execution.geometry_floor import assess_geometry
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.levels_h4 import LevelsH4SupBuyPlaybook
from goldenswing.playbooks.qm_m5 import _Touch

LEVEL = 3665.0
HEAD = 3660.0
NECKLINE = 3680.0
TOUCH_BAR = 300


def _h4_frame(*, closes_overrides: dict | None = None):
    """H4 (30 bars): a confirmed swing low at LEVEL (bar 10, first
    seen bar 13), intact unless ``closes_overrides`` breaks it."""
    idx = pd.date_range("2026-12-01", periods=30, freq="4h", tz="UTC")
    closes = np.full(30, 3700.0)
    closes[8], closes[9], closes[10] = 3685.0, 3672.0, 3668.0
    closes[11], closes[12], closes[13] = 3674.0, 3686.0, 3695.0
    lows = closes - 4.0
    highs = closes + 4.0
    lows[10] = LEVEL
    if closes_overrides:
        for j, c in closes_overrides.items():
            closes[j] = c
            # The low stays above the level (no new swing low is
            # created); only the CLOSE moves, which is what breaks
            # / reclaims a level.
            lows[j] = max(LEVEL + 1.0, c - 4.0)
            highs[j] = max(highs[j], c)
            lows[j] = min(lows[j], c)
    return pd.DataFrame({"open": closes, "high": highs, "low": lows,
                         "close": closes}, index=idx)


def _m15_path():
    """The M15 close path: flat 3700, then the QM pattern, then the
    touch bar (300) and the run to the neckline."""
    close = np.full(480, 3700.0)
    path = {
        240: 3698, 241: 3695, 242: 3692, 243: 3689, 244: 3686,
        245: 3683, 246: 3680, 247: 3677, 248: 3673, 249: 3667,
        250: 3661,  # head (low 3660)
        251: 3665, 252: 3669, 253: 3673, 254: 3675, 255: 3676,
        256: 3677, 257: 3678, 258: 3679,  # neckline (high 3680)
        259: 3677, 260: 3675, 261: 3672, 262: 3670, 263: 3669,
        264: 3668, 265: 3667, 266: 3666,  # QM level (low 3665)
        267: 3668, 268: 3670, 269: 3672, 270: 3673, 271: 3674,
        272: 3675, 273: 3676, 274: 3677, 275: 3677, 276: 3678,
        277: 3678, 278: 3679, 279: 3679, 280: 3679, 281: 3680,
        282: 3680, 283: 3680, 284: 3680, 285: 3680,
        286: 3681,  # break (first close above 3680)
        287: 3681, 288: 3680, 289: 3678, 290: 3676, 291: 3674,
        292: 3672, 293: 3670, 294: 3669, 295: 3668, 296: 3668,
        297: 3668, 298: 3668, 299: 3667,
        300: 3668,  # touch + hold (low 3664, close 3668)
        301: 3670, 302: 3678,  # target hit (high 3681)
    }
    for i, c in path.items():
        close[i] = c
    close[303:] = 3685.0
    return close


def _m15_frame(*, no_qm: bool = False, extra_holds: tuple = ()):
    """M15 (480 bars) from the path; ``no_qm`` replaces the pattern
    with a smooth descent (a hold at the level, no QM touch)."""
    idx = pd.date_range("2026-12-01", periods=480, freq="15min",
                        tz="UTC")
    close = _m15_path()
    if no_qm:
        # A monotone descent to the level — no pivots, no QM
        # pattern — but the hold at bar 300 is kept.
        for i in range(240, 300):
            close[i] = 3700.0 - (3700.0 - 3668.0) * (i - 240) / 60.0
        close[300] = 3668.0
        close[301:] = 3685.0
    high = close + 1.0
    low = close - 1.0
    # The touch bar: a wick down to the QM level, closing above it.
    low[TOUCH_BAR] = 3664.0
    high[TOUCH_BAR] = 3669.0
    close[TOUCH_BAR] = 3668.0
    # The target bar: the high reaches the neckline.
    high[302] = 3681.0
    for m in extra_holds:
        # An extra hold at the level on bar m (same H4 bar as the
        # touch when m is in 288..303): the low sits just ABOVE
        # the level (within the 0.05-ATR hold tolerance, so it IS
        # a hold) but above the QM level (so it is NOT a touch) —
        # a hold with no QM confirmation, which must not consume
        # the dedupe key.
        low[m] = LEVEL + 0.05
        close[m] = LEVEL + 3.0
        high[m] = LEVEL + 4.0
    return pd.DataFrame({"open": close, "high": high, "low": low,
                         "close": close}, index=idx)


def _candidates(h4, m15):
    pb = LevelsH4SupBuyPlaybook()
    pb.set_formation(h4, "H4")
    ctx = EngineContext(df=m15, states=[], years=1.0,
                        instrument="XAUUSD")
    return pb.candidates(ctx)


# ------------------------------------------------------- the fixed route


def test_entry_is_the_level_not_the_hold_close():
    cands = _candidates(_h4_frame(), _m15_frame())
    assert len(cands) == 1, f"expected 1 candidate, got {len(cands)}"
    sig = cands[0].outcome.signal
    assert sig.entry_ref == pytest.approx(LEVEL)
    assert sig.entry_zone == (LEVEL, LEVEL)
    # The hold bar closed at 3668 — the old construction entered
    # there; the fixed construction enters at the level.
    assert sig.entry_ref != pytest.approx(3668.0)


def test_stop_is_head_based_and_target_is_the_neckline():
    cands = _candidates(_h4_frame(), _m15_frame())
    sig = cands[0].outcome.signal
    atr = sig.atr
    assert atr > 0
    assert sig.invalidation == pytest.approx(HEAD - 0.25 * atr)
    # Not level - 0.25 ATR (the old stop).
    assert sig.invalidation != pytest.approx(LEVEL - 0.25 * atr)
    assert sig.targets == [pytest.approx(NECKLINE)]
    assert len(sig.targets) == 1  # a single target, full exit


def test_candidate_simulates_the_qm_machine():
    cands = _candidates(_h4_frame(), _m15_frame())
    oc = cands[0].outcome
    assert oc.entry_index == TOUCH_BAR
    # Ladder exit (2026-12-12): neckline leg banks at bar 302,
    # runner remainder rides conviction to data end — no
    # single-target full exit, no clock timeout.
    assert oc.exit_reason == "data_end"
    assert oc.r_net > (NECKLINE - LEVEL) / (
        oc.signal.entry_ref - oc.signal.invalidation)


def test_fixed_candidate_passes_the_geometry_floor():
    cands = _candidates(_h4_frame(), _m15_frame())
    sig = cands[0].outcome.signal
    geo = assess_geometry(entry=sig.entry_ref,
                          invalidation=sig.invalidation,
                          targets=sig.targets, direction=+1,
                          atr=sig.atr)
    assert not geo.refused, geo.detail


def test_no_signal_without_qm_confirmation():
    # A bare hold at the level (no QM pattern anywhere in the
    # frame) is not a candidate.
    assert _candidates(_h4_frame(), _m15_frame(no_qm=True)) == []


def test_qm_confirmation_may_be_on_the_bar_before_the_hold():
    # The touch is at bar 300; a hold one bar later (301) with the
    # touch at m-1 still confirms.  Bar 300 is made a touch but not
    # a hold (close below the level, low at the QM level), and bar
    # 301 is made a hold (wick to the level, close above it) — so
    # only the bar-301 hold can fire, on the m-1 touch.
    m15 = _m15_frame()
    m15.loc[m15.index[TOUCH_BAR], "close"] = LEVEL - 1.0
    m15.loc[m15.index[TOUCH_BAR], "low"] = LEVEL - 2.0
    m15.loc[m15.index[TOUCH_BAR + 1], "low"] = LEVEL - 1.0
    m15.loc[m15.index[TOUCH_BAR + 1], "close"] = LEVEL + 3.0
    m15.loc[m15.index[TOUCH_BAR + 1], "high"] = LEVEL + 4.0
    m15.loc[m15.index[TOUCH_BAR], "open"] = LEVEL - 1.0
    m15.loc[m15.index[TOUCH_BAR + 1], "open"] = LEVEL + 3.0
    cands = _candidates(_h4_frame(), m15)
    assert len(cands) == 1
    assert cands[0].outcome.signal.index == 301
    assert cands[0].outcome.signal.entry_ref == pytest.approx(LEVEL)


def test_failed_gate_does_not_consume_the_dedupe_key():
    # A hold at bar 296 (same H4 bar as the touch, no QM touch at
    # 296 or 295) fails the confirmation gate and must NOT consume
    # the (level, H4 bar) key — the bar-300 hold then fires.
    m15 = _m15_frame(extra_holds=(296,))
    cands = _candidates(_h4_frame(), m15)
    assert len(cands) == 1
    assert cands[0].outcome.signal.index == TOUCH_BAR


def test_live_signal_and_candidates_agree():
    h4, m15 = _h4_frame(), _m15_frame()
    pb = LevelsH4SupBuyPlaybook()
    pb.set_formation(h4, "H4")
    # Advance the live path bar by bar to the touch bar.
    live = []
    for t in range(TOUCH_BAR + 1):
        live.extend(pb.live_signal([], t, df=m15))
    assert len(live) == 1
    assert live[0].entry_ref == pytest.approx(LEVEL)
    assert live[0].index == TOUCH_BAR
    batch = _candidates(h4, m15)
    assert len(batch) == 1
    assert batch[0].outcome.signal.entry_ref == live[0].entry_ref
    assert batch[0].outcome.signal.invalidation == \
        live[0].invalidation


# ------------------------------------------------------- the reclaim rule


def test_broken_level_produces_no_candidate():
    # H4 bars 15-17 all close below the level: broken at the
    # asking bar and never reclaimed.
    h4 = _h4_frame(closes_overrides={15: LEVEL - 5.0,
                                     16: LEVEL - 3.0,
                                     17: LEVEL - 3.0})
    assert _candidates(h4, _m15_frame()) == []


def test_reclaiming_level_produces_no_candidate():
    # Break at bar 15, still below at 16, reclaim close at 17 —
    # the reclaim has not held one more H4 bar yet.
    h4 = _h4_frame(closes_overrides={15: LEVEL - 5.0,
                                     16: LEVEL - 3.0,
                                     17: LEVEL + 5.0})
    assert _candidates(h4, _m15_frame()) == []


def test_reclaimed_level_fires_again():
    # Break at bar 15, reclaim close at 16, held above at 17 —
    # the level is valid again and the touch fires.
    h4 = _h4_frame(closes_overrides={15: LEVEL - 5.0,
                                     16: LEVEL + 5.0,
                                     17: LEVEL + 7.0})
    cands = _candidates(h4, _m15_frame())
    assert len(cands) == 1
    ctx = cands[0].outcome.signal.live_context["h4_level"]
    assert ctx["valid"] is True
    assert ctx["level_state"] == "reclaimed"
    assert "reclaimed" in ctx["validity"]


def test_rebroken_level_produces_no_candidate():
    # Break at 15, reclaim at 16, re-break at 17: dead again.
    h4 = _h4_frame(closes_overrides={15: LEVEL - 5.0,
                                     16: LEVEL + 5.0,
                                     17: LEVEL - 3.0})
    assert _candidates(h4, _m15_frame()) == []


# ------------------------------------------------------- the 1R gate


def test_neckline_paying_under_1r_from_the_level_is_skipped():
    # The engine emits the touch (its target_r from the QM level
    # is >= 1.0), but from the H4 level — which sits ABOVE the QM
    # level — the neckline pays < 1.0R, so the playbook skips it.
    # (A fabricated confirming touch isolates the gate.)
    from goldenswing.live import levels as _lv
    from goldenswing.live.trend_momentum import last_formation_bar
    h4, m15 = _h4_frame(), _m15_frame()
    pb = LevelsH4SupBuyPlaybook()
    pb.set_formation(h4, "H4")
    prep = _lv.PreparedLevels(h4)
    atr_m15 = _lv.atr(m15, 14)
    h4_atr = _lv.atr(h4)
    m = TOUCH_BAR
    f_idx = last_formation_bar(m15, m, h4, formation_tf="H4",
                               trigger_tf="M15")
    # The H4 level is 3665; the touch's QM level is 3660 (5 below
    # it, within 0.5 H4-ATR) with a neckline at 3668: from the
    # level the neckline pays (3668-3665)/(3665-3657.25) = 0.39R.
    touch = _Touch(direction=+1, touch_index=m, qm_level=3660.0,
                   head=3658.0, neckline=3668.0, break_index=286,
                   p0_index=250, p1_index=258, p2_index=266, atr=3.0)
    sig = pb._detect_at(prep, m15, m, f_idx, atr_m15, h4_atr,
                        [touch])
    assert sig is None
