"""Manipulation-leg / liquidity-test filter tests.

The filter is entry selection, NOT a veto: it blocks only the chase
(entry beyond a level whose most recent test failed).  Retest entries
(at the level) and opposite-direction reversals always pass.  A
confirmed break (close beyond + displacement + next bar holds) lifts
the block.
"""
from __future__ import annotations

import pandas as pd

from goldenswing.live.manipulation import chase_blocked

# Winter Monday (2026-01-05): Asia 00:00-07:00 UTC.  14 flat Asia bars
# (00:00-06:00 opens need ATR history, so the series starts 2026-01-04
# 17:00 UTC in the off session).
OFF = [(100.0, 100.5, 99.5, 100.0)] * 7
ASIA = [(101.0, 102.0, 100.0, 101.0)] * 7  # Asia range 100-102


def _df(rows, start="2026-01-04 17:00"):
    idx = pd.date_range(start, periods=len(rows), freq="h", tz="UTC")
    return pd.DataFrame(
        {"open": [r[0] for r in rows], "high": [r[1] for r in rows],
         "low": [r[2] for r in rows], "close": [r[3] for r in rows],
         "volume": [1000.0] * len(rows)},
        index=idx,
    )


def test_asia_sweep_fail_blocks_chase_long():
    # London bar sweeps above the Asia high (102) and closes back
    # inside -> manipulation.  A long chasing past 102 is blocked.
    df = _df(OFF + ASIA + [
        (101.0, 103.5, 101.0, 101.5),   # sweep wick above 102, close inside
        (101.5, 102.0, 101.0, 101.8),   # drift
    ])
    blocked, reason = chase_blocked(df, direction=1, entry_ref=103.0,
                                     atr_value=1.0)
    assert blocked is True
    assert "manipulation" in reason


def test_asia_sweep_fail_allows_retest_and_reversal():
    df = _df(OFF + ASIA + [
        (101.0, 103.5, 101.0, 101.5),   # sweep + close back inside
        (101.5, 102.0, 101.0, 101.8),
    ])
    # Retest entry AT the level: allowed (the post-manipulation entry).
    blocked, _ = chase_blocked(df, direction=1, entry_ref=102.0,
                               atr_value=1.0)
    assert blocked is False
    # Opposite direction (reversal short): allowed.
    blocked, _ = chase_blocked(df, direction=-1, entry_ref=99.0,
                               atr_value=1.0)
    assert blocked is False


def test_confirmed_break_lifts_the_block():
    # Sweep fails, then price breaks the level with displacement and
    # the next bar holds beyond it -> the break is real, chase allowed.
    df = _df(OFF + ASIA + [
        (101.0, 103.5, 101.0, 101.5),   # sweep + close back inside
        (101.5, 102.0, 101.0, 101.8),
        (101.8, 104.0, 101.5, 103.5),   # break: close beyond + body
        (103.5, 104.5, 103.0, 104.0),   # holds beyond
    ])
    blocked, _ = chase_blocked(df, direction=1, entry_ref=104.5,
                               atr_value=1.0)
    assert blocked is False


def test_swing_low_sweep_fail_blocks_chase_short():
    # A swing low is swept and fails -> a short chasing past it blocks.
    # Build a swing low at bar 20 (confirmed by bars 21-23), then a
    # sweep bar that wicks below it and closes back above.
    rows = [(100.0, 100.5, 99.5, 100.0)] * 14 + [
        (100.0, 100.5, 99.0, 99.5),     # 14
        (99.5, 100.0, 98.0, 98.5),      # 15
        (98.5, 99.0, 97.0, 97.5),       # 16: swing low 97 (confirms @19)
        (97.5, 98.5, 97.2, 98.0),       # 17
        (98.0, 99.0, 97.5, 98.5),       # 18
        (98.5, 99.5, 98.0, 99.0),       # 19: swing low confirmed
        (99.0, 99.5, 95.5, 98.0),       # 20: sweep wick below 97, close back
        (98.0, 98.5, 97.5, 98.2),       # 21
    ]
    df = _df(rows)
    blocked, reason = chase_blocked(df, direction=-1, entry_ref=96.0,
                                     atr_value=1.0)
    assert blocked is True
    assert "manipulation" in reason
    # A long (reversal) is allowed.
    blocked, _ = chase_blocked(df, direction=1, entry_ref=99.0,
                               atr_value=1.0)
    assert blocked is False


def test_no_test_no_block():
    # No sweep, no break: clean level, chase allowed.
    df = _df(OFF + ASIA + [
        (101.0, 101.5, 100.5, 101.2),
        (101.2, 101.8, 100.8, 101.5),
    ])
    blocked, _ = chase_blocked(df, direction=1, entry_ref=103.0,
                               atr_value=1.0)
    assert blocked is False


def test_stale_sweep_fail_ages_out():
    # Sweep failed 10 bars ago (> 8-bar lookback), nothing since:
    # the block has aged out.
    df = _df(OFF + ASIA + [
        (101.0, 103.5, 101.0, 101.5),   # sweep + close back inside
    ] + [(101.5, 102.0, 101.0, 101.5)] * 10)
    blocked, _ = chase_blocked(df, direction=1, entry_ref=103.0,
                               atr_value=1.0)
    assert blocked is False


# ------------------------------------------------- survey finding 2.2:
# the chase is judged on the trade's own entry clock, not H1.
# M15 frames: same winter Monday, 15-minute bars — 28 OFF bars
# (17:00-23:45), 28 Asia bars (00:00-06:45, range 100-102),
# then London bars from 07:00.
OFF15 = [(100.0, 100.5, 99.5, 100.0)] * 28
ASIA15 = [(101.0, 102.0, 100.0, 101.0)] * 28
DRIFT15 = (101.5, 102.0, 101.0, 101.5)
SWEEP15 = (101.0, 103.5, 101.0, 101.5)  # wick above 102, close inside


def _df15(rows, start="2026-01-04 17:00"):
    idx = pd.date_range(start, periods=len(rows), freq="15min", tz="UTC")
    return pd.DataFrame(
        {"open": [r[0] for r in rows], "high": [r[1] for r in rows],
         "low": [r[2] for r in rows], "close": [r[3] for r in rows],
         "volume": [1000.0] * len(rows)},
        index=idx,
    )


def test_m15_frame_judges_the_chase_not_h1():
    # The H1 frame shows a sweep failure above the Asia high — but
    # the M15 frame shows NO failed test at all.  The chase is
    # judged on the trade's own clock (M15): not blocked.  The H1
    # frame alone WOULD block (the control) — an H1 sweep failure
    # is not the same fact as an M15 sweep failure.
    h1 = _df(OFF + ASIA + [
        (101.0, 103.5, 101.0, 101.5),   # sweep wick above 102
        (101.5, 102.0, 101.0, 101.8),
    ])
    blocked, _ = chase_blocked(h1, direction=1, entry_ref=103.0,
                               atr_value=1.0, tf="H1")
    assert blocked is True
    m15 = _df15(OFF15 + ASIA15 + [DRIFT15, DRIFT15])
    blocked, _ = chase_blocked(m15, direction=1, entry_ref=103.0,
                               atr_value=1.0, tf="M15")
    assert blocked is False


def test_m15_sweep_fail_blocks_on_m15():
    # The M15 frame itself shows the sweep failure: the chase
    # past the level is blocked on M15's own evidence.
    m15 = _df15(OFF15 + ASIA15 + [SWEEP15, DRIFT15])
    blocked, reason = chase_blocked(m15, direction=1, entry_ref=103.0,
                                    atr_value=1.0, tf="M15")
    assert blocked is True
    assert "manipulation" in reason


def test_lookback_is_eight_hours_on_every_clock():
    # The lookback is 8 HOURS of market time, not 8 bars: on M15
    # a sweep failure 10 bars ago is only 2.5 hours old, so it
    # still blocks; 40 bars ago is 10 hours old, so it has aged
    # out.  (On H1 the same 8-hour window is 8 bars — the
    # existing stale test pins that.)
    recent = _df15(OFF15 + ASIA15 + [SWEEP15] + [DRIFT15] * 10)
    blocked, _ = chase_blocked(recent, direction=1, entry_ref=103.0,
                               atr_value=1.0, tf="M15")
    assert blocked is True
    stale = _df15(OFF15 + ASIA15 + [SWEEP15] + [DRIFT15] * 40)
    blocked, _ = chase_blocked(stale, direction=1, entry_ref=103.0,
                               atr_value=1.0, tf="M15")
    assert blocked is False


def test_missing_frame_is_not_blocked():
    # No frame, no chase evidence — the check returns
    # not-blocked, never a substitute frame (finding 2.1's rule).
    assert chase_blocked(None, 1, 103.0, 1.0, tf="M15") == (False, "")
    empty = _df15([])
    assert chase_blocked(empty, 1, 103.0, 1.0, tf="M15") == (False, "")
