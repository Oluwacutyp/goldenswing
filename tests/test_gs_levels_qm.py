"""Regression tests for LevelsQMPlaybook ("Levels H4 QM Buy M15").

The channel strategy, cracked on real MT5 data (M15 + H4,
2025-12-01 -> 2026-12-10, replay in
~/workspace/gs-levels-qm-verify/prove/replay_levels_qm.py, causal H4
— only H4 bars CLOSED before the decision bar count):

  M15 QM alone (bullish, first-touch, stop head - 0.25 ATR, neckline
  target, hold 16): n=100, win 58.0%, +52.74R net of spread
  (median $0.24/trade; +55.67R gross), PF 2.29, exp 0.527.
  QM level within 0.48 H4-ATR of a recent CONFIRMED H4 swing low
  ("at_level"): n=22, win 68.2%, +15.32R net (+15.98R gross),
  PF 3.13, exp 0.696 — the H4 component adds +32% expectancy
  per trade net, positive in both halves (H1 0.401, H2 0.866),
  Asia 6/7 wins.  (Original measurement on the 2025-12-01 ->
  2026-12-10 export at the 0.5 legacy tolerance.  Re-calibrated
  under Wilder 2026-12-11, fresh export to 2026-12-11: tolerance
  0.48, at_level n=21, win 66.7%, exp 0.692; +structure n=10,
  exp 1.099 — see gs-atr-recalib-verify/LANE_RECORD.md.)
  After-reclaim (variant 4) does NOT add value at the default stop
  (exp 0.333 < baseline 0.527 net) — it is evidence, never a gate.
  Variant C (sweep AND reclaim) fires only 3 times in 10 months —
  too rare to gate on.  Confirmation entry costs most of the
  opportunity (n 100 -> 23) for no per-trade gain — first-touch
  is the entry.

Synthetic bars are hand-built OHLC with chained opens.  The M15
series is the exact bullish mirror of the textbook QM in
test_qm_m5.py (price' = 200 - price, high/low swapped): head low
100 (bar 10) -> neckline high 111 (bar 17) -> failed dip to QM
level 104 (bar 23) -> close above the neckline (bar 27) ->
retracement touch of 104 (bar 31) -> neckline target 111 (bar 34).
The H4 frame carries one confirmed swing low at 103.8 (bar 17),
0.2 from the QM level — inside the 0.48 H4-ATR tolerance.
"""
from __future__ import annotations

import pandas as pd
import pytest

from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.levels_qm import (
    LEVEL_TOL_ATR,
    M15_PARAMS,
    LevelsQMPlaybook,
    h4_level_context,
)

# Bullish mirror of test_qm_m5.BEARISH (200 - price, high/low swapped).
BULLISH_M15 = [
    (110.0, 110.5, 109.5, 110.0),
    (110.0, 110.5, 108.5, 109.0),
    (109.0, 109.5, 107.5, 108.0),
    (108.0, 108.5, 106.5, 107.0),
    (107.0, 107.5, 105.5, 106.0),
    (106.0, 106.5, 104.5, 105.0),
    (105.0, 105.5, 103.5, 104.0),
    (104.0, 104.5, 102.5, 103.0),
    (103.0, 103.5, 101.5, 102.0),
    (102.0, 102.5, 100.5, 101.0),
    (101.0, 101.0, 100.0, 100.5),   # 10: HEAD low 100
    (100.5, 101.0, 100.5, 101.0),
    (101.0, 102.0, 101.0, 102.0),
    (102.0, 103.0, 102.0, 103.0),
    (103.0, 104.0, 103.0, 104.0),
    (104.0, 105.0, 104.0, 105.0),
    (105.0, 106.0, 105.0, 106.0),
    (106.0, 111.0, 106.0, 108.0),   # 17: NECKLINE high 111 (wick)
    (108.0, 109.0, 108.0, 109.0),
    (108.0, 109.0, 108.0, 108.0),
    (107.0, 108.0, 107.0, 108.0),
    (106.0, 107.0, 106.0, 107.0),
    (105.0, 106.0, 105.0, 106.0),
    (104.5, 105.0, 104.0, 104.5),   # 23: QM LEVEL low 104
    (104.5, 105.0, 104.5, 105.0),
    (105.0, 106.0, 105.0, 106.0),
    (106.0, 108.0, 106.0, 108.0),
    (108.0, 111.5, 108.0, 111.5),   # 27: BREAK close 111.5 > 111
    (109.5, 110.5, 110.0, 110.0),
    (108.0, 110.0, 108.0, 108.0),
    (106.0, 108.0, 106.0, 108.0),
    (105.0, 106.0, 103.7, 105.0),   # 31: TOUCH low 103.7 <= 104
    (105.0, 106.0, 105.0, 106.0),
    (106.0, 108.0, 106.0, 108.0),
    (108.0, 111.5, 108.0, 111.0),   # 34: TARGET high 111.5 >= 111
    (110.0, 111.0, 110.0, 111.0),
    (111.0, 111.5, 111.0, 111.5),
    (111.5, 112.0, 111.5, 112.0),
    (112.0, 112.5, 112.0, 112.5),
    (112.5, 113.0, 112.5, 113.0),
    (113.0, 113.5, 113.0, 113.5),
    (113.5, 114.0, 113.5, 114.0),
    (114.0, 114.5, 114.0, 114.5),
    (114.5, 115.0, 114.5, 115.0),
    (115.0, 115.5, 115.0, 115.5),
    (115.5, 116.0, 115.5, 116.0),
    (116.0, 116.5, 116.0, 116.5),
    (116.5, 117.0, 116.5, 117.0),
    (117.0, 117.5, 117.0, 117.5),
    (117.5, 118.0, 117.5, 118.0),
    (118.0, 118.5, 118.0, 118.5),
]

# H4 frame: one confirmed swing low at 103.8 (bar 17), 0.2 from the
# QM level.  Bars open 2026-05-28 00:00 UTC, 4h apart; the last bar
# (23) opens 2026-06-01 00:00 and closes 04:00 — before the M15
# touch at 2026-06-01 07:45.  The swing low at bar 17 is confirmed
# (bars 18-20 closed) and within the last 20 H4 bars.
H4_AT_LEVEL = [
    (108.0, 109.0, 107.0, 108.5),
    (108.5, 109.5, 107.5, 109.0),
    (109.0, 110.0, 108.0, 108.5),
    (108.5, 109.0, 107.5, 108.0),
    (108.0, 108.5, 107.0, 107.5),
    (107.5, 108.0, 106.5, 107.0),
    (107.0, 108.0, 106.5, 107.5),
    (107.5, 108.5, 107.0, 108.0),
    (108.0, 108.5, 107.0, 107.5),
    (107.5, 108.0, 106.5, 107.0),
    (107.0, 107.5, 106.0, 106.5),
    (106.5, 107.0, 106.0, 106.5),
    (106.5, 107.5, 106.0, 107.0),
    (107.0, 107.5, 106.5, 106.8),
    (106.8, 107.0, 105.5, 106.0),
    (106.0, 106.2, 104.5, 105.0),
    (105.0, 105.2, 104.0, 104.5),
    (104.5, 104.8, 103.8, 104.2),   # 17: SWING LOW 103.8
    (104.2, 105.0, 104.2, 104.8),
    (104.8, 105.5, 105.0, 105.2),
    (105.2, 106.0, 105.5, 105.8),
    (105.8, 106.5, 105.8, 106.2),
    (106.2, 107.0, 106.0, 106.8),
    (106.8, 107.5, 106.5, 107.2),
]

# Same shape, but the swing low sits at 90 — 14 points from the QM
# level, far outside any ATR tolerance.  No level, no trade.
H4_FAR_LEVEL = [list(r) for r in H4_AT_LEVEL]
H4_FAR_LEVEL[17] = (104.5, 104.8, 90.0, 104.2)
H4_FAR_LEVEL = [tuple(r) for r in H4_FAR_LEVEL]


def _df(rows, start, freq):
    idx = pd.date_range(start, periods=len(rows), freq=freq, tz="UTC")
    # Possible bars: range carries the close, open clamps
    # inside it (gap rows carry prev close as open).
    rows = [(min(max(r[0], min(r[2], r[3])), max(r[1], r[3])),
             max(r[1], r[3]), min(r[2], r[3]), r[3])
            for r in rows]
    return pd.DataFrame(
        {"open": [r[0] for r in rows], "high": [r[1] for r in rows],
         "low": [r[2] for r in rows], "close": [r[3] for r in rows],
         "volume": [1000.0] * len(rows)},
        index=idx,
    )


def _m15():
    return _df(BULLISH_M15, "2026-06-01", "15min")


def _h4(rows=H4_AT_LEVEL):
    return _df(rows, "2026-05-28", "4h")


def _ctx(df):
    return EngineContext(df=df, states=[], years=1.0, instrument="XAUUSD")


def _pb_with_h4(rows=H4_AT_LEVEL):
    pb = LevelsQMPlaybook()
    pb.set_h4_frame(_h4(rows))
    return pb


# ------------------------------------------------------------- level rule
def test_h4_level_found_at_touch_time():
    h4 = _h4()
    cutoff = pd.Timestamp("2026-06-01 07:45", tz="UTC")
    ctx = h4_level_context(h4, cutoff, qm_level=104.0)
    assert ctx is not None
    assert ctx.level_price == pytest.approx(103.8)
    assert ctx.level_dist_atr == pytest.approx(0.2 / ctx.atr_h4, rel=0.05)
    assert ctx.level_dist_atr <= LEVEL_TOL_ATR
    assert ctx.level_bar == 17


def test_h4_level_ignores_unconfirmed_pivots():
    """A fractal swing low is only usable once the three H4 bars
    after it have CLOSED.  At 08:00 on May 31 the low at bar 17 is
    not yet confirmed (bars 18-20 open) — no level.  At 12:00 bar
    20 has closed, so bar 17 is confirmed and the level is found."""
    h4 = _h4()
    early = h4_level_context(h4, pd.Timestamp("2026-05-31 08:00", tz="UTC"),
                             qm_level=104.0)
    assert early is None
    late = h4_level_context(h4, pd.Timestamp("2026-05-31 12:00", tz="UTC"),
                            qm_level=104.0)
    assert late is not None
    assert late.level_price == pytest.approx(103.8)


def test_h4_level_none_when_too_far():
    h4 = _h4(H4_FAR_LEVEL)
    cutoff = pd.Timestamp("2026-06-01 07:45", tz="UTC")
    ctx = h4_level_context(h4, cutoff, qm_level=104.0)
    assert ctx is None or ctx.level_dist_atr > LEVEL_TOL_ATR


# ------------------------------------------------------------- clean fires
def test_clean_levels_qm_fires():
    pb = _pb_with_h4()
    cands = pb.candidates(_ctx(_m15()))
    assert len(cands) == 1
    c = cands[0]
    assert c.playbook == "levels_qm"
    assert c.direction == 1
    assert c.signal_index == 31  # the retracement-touch bar
    sig = c.outcome.signal
    assert sig.entry_ref == pytest.approx(104.0)        # QM level
    assert sig.targets == [pytest.approx(111.0)]        # neckline target
    assert 99.0 < sig.invalidation < 100.0               # head - 0.25 ATR
    # Ladder simulation (NATIVE slice 0e0585b): the candidate
    # works the declared ladder, not the single neckline
    # target — TP1 (neckline 111, 50%) banks bar 34, TP2
    # (115.48, 25%) banks bar 44, the runner (119.96, 25%)
    # never reaches its rung; conviction validity holds to the
    # frame end (bar 50) — no bar-count timeout any more.
    assert c.outcome.exit_reason == "data_end"
    assert c.outcome.exit_index == 50
    assert c.outcome.hold_bars == 19
    # qmlevels lane: spread 0.24/risk charged in _simulate
    # (was gross 2.231; net 2.177).
    assert c.outcome.r_net == pytest.approx(2.177, rel=0.01)
    assert c.context["head"] == pytest.approx(100.0)
    assert c.context["neckline"] == pytest.approx(111.0)
    assert c.context["qm_level"] == pytest.approx(104.0)
    assert c.context["break_index"] == 27
    assert c.context["h4_level"] == pytest.approx(103.8)
    assert c.context["h4_level_dist_atr"] <= LEVEL_TOL_ATR
    assert "at_level" in c.context["tags"]


def test_no_fire_when_qm_far_from_level():
    pb = _pb_with_h4(H4_FAR_LEVEL)
    assert pb.candidates(_ctx(_m15())) == []


def test_no_fire_without_h4_frame():
    pb = LevelsQMPlaybook()  # no set_h4_frame: no H4 -> no signal
    assert pb.candidates(_ctx(_m15())) == []


def test_short_qm_does_not_fire():
    """Long only: a bearish M15 QM at a level is not this strategy.
    The bearish series is the mirror of BULLISH_M15 (the same
    mirror test_qm_m5 uses)."""
    bearish = [(200.0 - o, 200.0 - l, 200.0 - h, 200.0 - c)
               for (o, h, l, c) in BULLISH_M15]
    df = _df(bearish, "2026-06-01", "15min")
    pb = _pb_with_h4()
    assert pb.candidates(_ctx(df)) == []


# ------------------------------------------------------- cursor + parity
def test_batch_live_parity_synthetic():
    df = _m15()
    batch = sorted((c.signal_index, c.direction,
                    round(c.outcome.signal.entry_ref, 6))
                   for c in _pb_with_h4().candidates(_ctx(df)))
    live = []
    pb = _pb_with_h4()
    for t in range(len(df)):
        for sig in pb.live_signal([], t, df):
            live.append((sig.index, sig.direction,
                         round(sig.entry_ref, 6)))
    assert batch == sorted(live) == [(31, 1, 104.0)]


def test_live_signal_never_rewinds_cursor():
    df = _m15()
    pb = _pb_with_h4()
    assert pb.live_signal([], 20, df) == []
    assert pb._processed == 20
    assert pb.live_signal([], 15, df) == []      # rewind: no-op
    assert pb._processed == 20
    sigs = pb.live_signal([], 31, df)
    assert len(sigs) == 1 and sigs[0].index == 31
    assert pb.live_signal([], 31, df) == []      # same bar twice: no dup


# ------------------------------------------------------- gates + wiring
def test_check_live_signal_gates():
    df = _m15()
    pb = _pb_with_h4()
    sigs = []
    for t in range(len(df)):
        sigs += pb.live_signal([], t, df)
    assert len(sigs) == 1
    ok, _ = pb.check_live_signal(sigs[0], _ctx(df))
    assert ok
    # Tampered: neckline target moved to the entry -> 0R, must fail.
    sigs[0].targets = [sigs[0].entry_ref]
    ok, reason = pb.check_live_signal(sigs[0], _ctx(df))
    assert not ok and reason  # 0R target refused at the gate


def test_m15_params_are_calendar_equivalents():
    """M15 bar-count expiries are the M15 equivalents of the M5
    counts (one session ~= 10h = 40 M15 bars; half a session ~= 4h
    = 16 M15 bars).  ATR-relative thresholds are unchanged (scale-free)."""
    assert M15_PARAMS.swing_n == 3
    assert M15_PARAMS.atr_n == 14
    assert M15_PARAMS.min_leg_atr == 0.5
    assert M15_PARAMS.min_fail_atr == 0.25
    assert M15_PARAMS.stop_buffer_atr == 0.25
    assert M15_PARAMS.min_target_r == 1.0
    assert M15_PARAMS.max_pattern_bars == 40
    assert M15_PARAMS.max_retrace_bars == 16
    assert M15_PARAMS.max_hold_bars == 16
    assert M15_PARAMS.kind == "levels_qm"
    assert M15_PARAMS.name == "levels_qm"


def test_playbook_registered_native_m15():
    from goldenswing.execution.playbook_registry import (
        _BY_NAME,
        PLAYBOOK_NAMES,
    )

    assert "levels_qm" in PLAYBOOK_NAMES
    spec = _BY_NAME["levels_qm"]
    assert spec.playbook_class is LevelsQMPlaybook
    assert spec.native_tf == "M15"
    assert spec.route == "native"
