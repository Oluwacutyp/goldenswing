"""The v0.3 desks in the Python engine (gs-core v0.3 port).

Reference: gs-core/src/desks.rs (three desks, one position slot each, all
obeying the D1+H4 anchor), gs-core/src/trader.rs (break-even +1R, time
stop, anchor-flip close, 3-bar cooldown, per-desk R stats) and
gs-core/src/risk.rs (0.5% per trade, 3% daily loss stop, max 3 open).

Measurement mapping (verified against the live keeper): the desks read the
situation keeper's per-TF states — discrete bias, AMD phase range for
range_pos, last_structure_event (BOS/CHOCH break; MSCH does not),
velocity_atr momentum, ATR14, confirmed swings. H2 is NOT in the live
stack (STACK_TFS is six TFs), so the swing desk derives its H2 frame from
the H1 frame at evaluation time — the exact ``_aggregate`` convention —
and a test pins that derivation byte-equal to ``load_frames``' H2 on the
real fixture.

Risk reconciliation pinned here (harder wins, except where an owner ruling
says otherwise): desk sizing min(Kelly, 0.5%); the 3% daily loss is a
warning only, never a halt (owner ruling 2026-10-23 — the 15% daily
drawdown is the sole account-level hard halt); the 15-min scalp cap beats
the scalp desk's 1h max hold.
"""
from __future__ import annotations

import pandas as pd
import pytest

from goldenswing.execution.desks import (
    DESK_RISK_CAP,
    DESK_ROLE_MAPS,
    DESK_TRIGGER_TF,
    DeskState,
    DeskStats,
    daily_loss_state,
    desk_risk_cap,
    effective_max_hold_secs,
    evaluate_desk,
    h2_frame_from_h1,
    liquidity_levels,
    manage_positions,
)
from goldenswing.live.situation import build_tf_state


# ------------------------------------------------------------ fixtures
def _state(*, bias=1, regime_confidence=0.8, event=None,
           confirmed_high=None, confirmed_low=None, atr=5.0,
           velocity_atr=0.3, range_high=None, range_low=None):
    return {
        "tf": None, "readiness": "ready", "bars": 100,
        "last_close": "2026-09-11T08:00:00+00:00", "bias": bias,
        "direction_word": "up" if bias == 1 else "down",
        "structure_phase": "clean_trend",
        "regime_label": "up/clean_trend/normal/accumulation/overlap",
        "regime_confidence": regime_confidence,
        "last_structure_event": event,
        "swings": {"confirmed_high": confirmed_high,
                   "confirmed_low": confirmed_low,
                   "pending_high": None, "pending_low": None},
        "volatility": {"atr": atr, "atr_ratio": 1.0,
                       "atr_state": "normal"},
        "momentum": {"velocity_atr": velocity_atr, "band": "normal",
                     "displacement": None, "candle_character": None,
                     "divergence": None, "reason": ""},
        "phase": {"label": None, "direction": None,
                  "range_high": range_high, "range_low": range_low,
                  "reason": ""},
        "freshness_s": 60.0,
    }


def _event(kind, direction):
    return {"kind": kind, "direction": direction,
            "ts": "2026-09-11T08:00:00+00:00", "level": 4000.0,
            "against_bias": False}


def _swing(price):
    return {"price": price, "ts": "2026-09-11T06:00:00+00:00"}


def _situation(per_tf):
    return {"situation_id": "sit-desk-test",
            "created_at": "2026-09-11T08:40:00+00:00",
            "per_tf": per_tf, "relationships": []}


def _frame(rows):
    """OHLCV frame from (open, high, low, close) rows, hourly index."""
    idx = pd.date_range("2026-09-10T00:00:00Z", periods=len(rows),
                        freq="h", tz="UTC")
    df = pd.DataFrame(rows, index=idx,
                      columns=["open", "high", "low", "close"])
    df["volume"] = 100
    return df


# ------------------------------------------------------------ H2 derivation
def test_h2_derivation_matches_load_frames_on_real_data():
    from goldenswing.intelligence.data import load_frames

    as_of = pd.Timestamp("2026-09-11T08:40:00Z", tz="UTC")
    frames = load_frames(
        as_of,
        m1_dir="/home/hatch/workspace/gs-vertical-slice-verify/data")
    derived = h2_frame_from_h1(frames["H1"], as_of=as_of)
    expected = frames["H2"]
    # load_frames tails every frame to a bounded history (300 H2
    # bars); the derivation is the same _aggregate convention, so
    # the overlap is byte-equal.
    pd.testing.assert_frame_equal(derived.tail(len(expected)), expected)


def test_h2_derivation_is_closed_bars_only():
    h1 = _frame([(4000.0, 4002.0, 3998.0, 4001.0)] * 6)
    as_of = pd.Timestamp("2026-09-10T05:30:00Z", tz="UTC")
    h2 = h2_frame_from_h1(h1, as_of=as_of)
    # 6 H1 bars = 3 H2 windows, but the 04:00–06:00 window has not
    # closed by 05:30 — only the two closed windows survive.
    assert len(h2) == 2
    assert h2.index[-1] == pd.Timestamp("2026-09-10T02:00:00Z",
                                        tz="UTC")


def test_h2_state_builds_from_the_frame_with_bias():
    # Rising swing structure: higher highs + higher lows on the last
    # two confirmed swings each side → discrete bias +1.
    rows = []
    closes = [3950.0, 3952.0, 3948.0, 3955.0, 3962.0, 3968.0,
              3964.0, 3960.0, 3966.0, 3972.0, 3978.0, 3974.0,
              3970.0, 3976.0, 3982.0, 3988.0, 3984.0, 3980.0,
              3986.0, 3992.0, 3998.0, 3994.0, 3990.0, 3996.0,
              4000.0]
    for c in closes:
        rows.append((c - 0.5, c + 2.0, c - 2.0, c))
    frame = _frame(rows)
    state = build_tf_state("H2", frame)
    assert state["bias"] == 1
    assert state["volatility"]["atr"] is not None


# ------------------------------------------------------------ swing desk
def _swing_situation():
    return _situation({
        "D1": _state(bias=1, atr=20.0, confirmed_high=_swing(4080.0),
                     confirmed_low=_swing(3900.0)),
        "H4": _state(bias=1, atr=20.0, confirmed_high=_swing(4060.0),
                     confirmed_low=_swing(3980.0)),
        "H2": _state(bias=1, atr=10.0, range_high=4100.0,
                     range_low=3900.0),
    })


def test_swing_desk_plans_with_the_anchor():
    ev = evaluate_desk(
        "swing", situation=_swing_situation(), frames={},
        price=4000.0, spread=0.2, utc_hour=10)
    plan = ev.plan
    assert plan is not None, ev.reason
    assert plan["dir"] == 1
    # Stop from the H4 swing low (3980) less 0.15 x H4 ATR (20).
    assert plan["sl"] == pytest.approx(3977.0)
    # Target: the nearest D1/H4 pool beyond 1.5R — the H4 pool at
    # 4060 (60 pts, nearer than the D1 pool at 4080).
    assert plan["tp"] == pytest.approx(4060.0)
    assert plan["rr"] == pytest.approx(60.0 / 23.0)
    assert plan["management_horizon"] == "swing"
    assert plan["risk_cap"] == pytest.approx(DESK_RISK_CAP)
    # The forecast cap is a no-op until a Python forecast graduates.
    assert plan["forecast_cap"]["applied"] is False
    assert "no graduated Python forecast" in plan["forecast_cap"]["reason"]


def test_swing_desk_skips_when_extended():
    sit = _swing_situation()
    sit["per_tf"]["H2"]["phase"]["range_high"] = 4010.0
    sit["per_tf"]["H2"]["phase"]["range_low"] = 3900.0
    # price 4000 is at range_pos (4000-3900)/110 = 0.91 > 0.8.
    ev = evaluate_desk("swing", situation=sit, frames={},
                       price=4000.0, spread=0.2, utc_hour=10)
    assert ev.plan is None
    assert "range_pos" in ev.reason


def test_swing_desk_skips_without_an_anchor():
    sit = _swing_situation()
    sit["per_tf"]["H4"]["bias"] = -1
    ev = evaluate_desk("swing", situation=sit, frames={},
                       price=4000.0, spread=0.2, utc_hour=10)
    assert ev.plan is None
    assert "no D1+H4 anchor" in ev.reason


def test_swing_desk_skips_when_range_unmeasured():
    sit = _swing_situation()
    sit["per_tf"]["H2"]["phase"]["range_high"] = None
    sit["per_tf"]["H2"]["phase"]["range_low"] = None
    ev = evaluate_desk("swing", situation=sit, frames={},
                       price=4000.0, spread=0.2, utc_hour=10)
    assert ev.plan is None
    assert "range" in ev.reason


def test_swing_desk_falls_back_to_the_structural_rr():
    sit = _swing_situation()
    # No pool beyond 1.5R on D1/H4: the D1 high sits inside it.
    sit["per_tf"]["D1"]["swings"]["confirmed_high"] = _swing(4010.0)
    sit["per_tf"]["H4"]["swings"]["confirmed_high"] = _swing(4005.0)
    ev = evaluate_desk("swing", situation=sit, frames={},
                       price=4000.0, spread=0.2, utc_hour=10)
    plan = ev.plan
    assert plan is not None, ev.reason
    assert plan["rr"] == pytest.approx(2.5)
    assert plan["tp"] == pytest.approx(4000.0 + 2.5 * 23.0)


# ------------------------------------------------------------ intraday desk
def _intraday_situation():
    return _situation({
        "D1": _state(bias=1, atr=20.0),
        "H4": _state(bias=1, atr=20.0),
        "H1": _state(bias=1, atr=10.0, range_high=4100.0,
                     range_low=3900.0),
        "M15": _state(bias=1, atr=5.0, velocity_atr=0.3,
                      event=_event("bos", 1),
                      confirmed_low=_swing(3990.0)),
    })


def test_intraday_desk_plans_on_an_m15_break():
    ev = evaluate_desk(
        "intraday", situation=_intraday_situation(), frames={},
        price=4000.0, spread=0.2, utc_hour=10)
    plan = ev.plan
    assert plan is not None, ev.reason
    assert plan["dir"] == 1
    assert plan["sl"] == pytest.approx(3989.25)
    assert plan["management_horizon"] == "intraday"
    assert plan["rr"] >= 1.5


def test_intraday_desk_skips_a_break_against_the_anchor():
    sit = _intraday_situation()
    sit["per_tf"]["M15"]["last_structure_event"] = _event("bos", -1)
    ev = evaluate_desk("intraday", situation=sit, frames={},
                       price=4000.0, spread=0.2, utc_hour=10)
    assert ev.plan is None
    assert "break" in ev.reason


def test_intraday_desk_msch_is_not_a_break():
    sit = _intraday_situation()
    sit["per_tf"]["M15"]["last_structure_event"] = _event("msch", 1)
    ev = evaluate_desk("intraday", situation=sit, frames={},
                       price=4000.0, spread=0.2, utc_hour=10)
    assert ev.plan is None


def test_intraday_desk_skips_on_wide_spread():
    ev = evaluate_desk(
        "intraday", situation=_intraday_situation(), frames={},
        price=4000.0, spread=2.0, utc_hour=10)
    assert ev.plan is None
    assert "spread" in ev.reason


def test_intraday_desk_needs_positive_momentum():
    sit = _intraday_situation()
    sit["per_tf"]["M15"]["momentum"]["velocity_atr"] = -0.2
    ev = evaluate_desk("intraday", situation=sit, frames={},
                       price=4000.0, spread=0.2, utc_hour=10)
    assert ev.plan is None
    assert "momentum" in ev.reason


# ------------------------------------------------------------ scalp desk
def _scalp_situation():
    return _situation({
        "D1": _state(bias=1, atr=20.0),
        "H4": _state(bias=1, atr=20.0),
        "H1": _state(bias=1, atr=10.0, confirmed_high=_swing(4010.0)),
        "M15": _state(bias=1, atr=5.0, confirmed_high=_swing(4008.0)),
        "M5": _state(bias=1, atr=2.0, event=_event("bos", 1),
                     confirmed_low=_swing(3996.0)),
        "M1": _state(bias=1, atr=1.0),
    })


def test_scalp_desk_plans_inside_its_session():
    ev = evaluate_desk(
        "scalp", situation=_scalp_situation(), frames={},
        price=4000.0, spread=0.1, utc_hour=9)
    plan = ev.plan
    assert plan is not None, ev.reason
    assert plan["dir"] == 1
    assert plan["sl"] == pytest.approx(3995.7)
    assert plan["management_horizon"] == "scalp"
    assert plan["rr"] >= 1.4


def test_scalp_desk_skips_outside_its_session():
    ev = evaluate_desk(
        "scalp", situation=_scalp_situation(), frames={},
        price=4000.0, spread=0.1, utc_hour=22)
    assert ev.plan is None
    assert "session" in ev.reason


def test_scalp_desk_needs_m1_with_the_anchor():
    sit = _scalp_situation()
    sit["per_tf"]["M1"]["bias"] = -1
    ev = evaluate_desk("scalp", situation=sit, frames={},
                       price=4000.0, spread=0.1, utc_hour=9)
    assert ev.plan is None
    assert "M1" in ev.reason


# ------------------------------------------------------------ levels / stops
def test_liquidity_levels_come_from_the_frame_swings():
    rows = [(4000.0, 4002.0, 3998.0, 4001.0)] * 4 + \
           [(4001.0, 4010.0, 4000.0, 4005.0)] + \
           [(4005.0, 4007.0, 4003.0, 4004.0)] * 4 + \
           [(4004.0, 4006.0, 4002.0, 4003.0)] * 4
    frame = _frame(rows)
    above, below = liquidity_levels(frame)
    assert 4010.0 in above
    assert below == []


def test_stop_refused_when_the_swing_is_too_far():
    sit = _intraday_situation()
    # M15 swing low 3900: stop distance 100 = 20 ATR > 3.5 max.
    sit["per_tf"]["M15"]["swings"]["confirmed_low"] = _swing(3900.0)
    ev = evaluate_desk("intraday", situation=sit, frames={},
                       price=4000.0, spread=0.2, utc_hour=10)
    assert ev.plan is None
    assert "stop" in ev.reason


# ------------------------------------------------------------ risk reconciliation
def test_desk_sizing_cap_is_half_a_percent():
    assert DESK_RISK_CAP == pytest.approx(0.005)
    # Kelly above the cap is cut to the cap; below it rides.
    assert desk_risk_cap(0.02, 0.02) == pytest.approx(0.005)
    assert desk_risk_cap(0.003, 0.02) == pytest.approx(0.003)


def test_daily_loss_three_percent_is_warning_only():
    state = daily_loss_state(-3.5)
    assert state["halt"] is False
    assert state["warning"] is True
    assert "15%" in state["reason"]
    assert daily_loss_state(-1.0)["warning"] is False
    assert daily_loss_state(-16.0)["halt"] is True  # the 15% halt


def test_scalp_cap_beats_the_scalp_desk_max_hold():
    # The desk's own 1h max hold loses to the runner's 15-min scalp cap.
    assert effective_max_hold_secs("scalp", scalp_cap_minutes=15.0) == 900
    assert effective_max_hold_secs("intraday") == 12 * 3600
    assert effective_max_hold_secs("swing") == 72 * 3600


def test_desk_role_maps_name_their_own_clocks():
    assert DESK_TRIGGER_TF == {"swing": "H2", "intraday": "M15",
                               "scalp": "M5"}
    swing = DESK_ROLE_MAPS["swing"]
    assert swing["trigger_tf"] == "H2"
    assert swing["invalidation_tf"] == "H4"
    assert DESK_ROLE_MAPS["intraday"]["trigger_tf"] == "M15"
    assert DESK_ROLE_MAPS["scalp"]["trigger_tf"] == "M5"


# ------------------------------------------------------------ trader shapes
def test_three_bar_cooldown_after_a_loss_only():
    st = DeskState("intraday")
    now = 1_700_000_000
    st.record_close(-1.2, now)
    assert st.in_cooldown(now + 3 * 900 - 1) is True
    assert st.in_cooldown(now + 3 * 900) is False
    assert st.stats.n == 1 and st.stats.wins == 0
    assert st.stats.sum_r == pytest.approx(-1.2)
    st2 = DeskState("swing")
    st2.record_close(2.0, now)
    assert st2.in_cooldown(now + 1) is False
    assert st2.stats.wins == 1


def test_desk_stats_accumulate_r():
    stats = DeskStats()
    stats.record_close(1.5)
    stats.record_close(-1.0)
    stats.record_close(0.5)
    assert (stats.n, stats.wins) == (3, 2)
    assert stats.sum_r == pytest.approx(1.0)


def test_manage_time_stop_and_anchor_flip():
    positions = [{
        "ticket": 11, "desk": "swing", "dir": 1, "entry": 4000.0,
        "risk_pts": 20.0, "opened": 1_700_000_000,
    }, {
        "ticket": 12, "desk": "intraday", "dir": 1, "entry": 4000.0,
        "risk_pts": 20.0, "opened": 1_700_000_000,
    }, {
        "ticket": 13, "desk": "scalp", "dir": 1, "entry": 4000.0,
        "risk_pts": 5.0, "opened": 1_700_000_000,
    }]
    # Held 73h, anchor still +1: every desk is past its max hold.
    actions = manage_positions(
        positions, anchor_side=1, now=1_700_000_000 + 73 * 3600)
    assert [(a["ticket"], a["reason"]) for a in actions] == [
        (11, "desk_time_stop"), (12, "desk_time_stop"),
        (13, "desk_time_stop")]
    # Anchor flipped to -1 after 10 minutes (nothing past its hold):
    # swing + intraday close on the flip; the scalp desk never
    # flip-closes (the Rust trader excludes it).
    actions = manage_positions(positions, anchor_side=-1,
                               now=1_700_000_000 + 600)
    assert [(a["ticket"], a["reason"]) for a in actions] == [
        (11, "desk_anchor_flip"), (12, "desk_anchor_flip")]
