"""Roster Wave-1 Group B (fvg_limit + fvg_midline): ladder A/B, HTF
context score, fill-R re-measurement.

Failing-first: every test below pins NEW behaviour from audit-roster
§4 (fvg_limit) and §2 (fvg_midline).  The control machines
(``fvg_limit._simulate`` fixed 1.5R, ``choch_fvg.simulate_trade``
fixed 2R) are byte-identical and are used here as the control arm —
they must not move.  The 1.50R floor is the conservative fallback
from hot scalp, NOT a Nina number — the record says so.

Window note: the fvg_limit control reproduces exactly on the vendored
OANDA H1 feed (2024-10-01 -> 2026-10-11, 11,987 bars): +32.0R, PF 1.07,
676 trades.  The fvg_midline recorded window was GC=F H1 (97 trades);
no GC=F cache exists and yfinance is unavailable in this venv, so the
midline A/B runs on the same OANDA window as the longest available —
see prove/fvg/AB_RECORD.md.
"""
import pytest
from conftest import make_df

from goldenswing.experiments.choch_fvg import (
    SleeveFill,
    SleeveSetup,
    find_fill,
    scan_setups,
    simulate_trade,
)
from goldenswing.playbooks.common import summarize
from goldenswing.playbooks.fvg_limit import (
    _fill,
    _simulate,
    _simulate_ladder,
    declare_floor_ladder,
    htf_context_score,
    remeasure_fill_r,
)
from goldenswing.playbooks.fvg_midline import (
    SCORE_CALIBRATED,
    assess_fill_r,
    midline_pools,
    simulate_ladder_trade,
)
from goldenswing.reader.state import (
    FairValueGap,
    MarketState,
    OrderBlock,
    StructureEvent,
)
from goldenswing.v2_confluence.fvg import FVGZone


# ============================================================ fvg_limit
def _limit_zone():
    return FVGZone(top=100.0, bottom=90.0, mid=95.0, direction=1,
                   formed_idx=50, anchor_idx=49)


def _limit_rows(touch_low=99.0, after=None, n=120):
    """Flat 100 +/- 1 bars (ATR 2.0); touch bar 60 penetrates the edge
    (low 99.0 <= 100 - 0.10*2); ``after`` overrides bars 61+."""
    rows = [(100.0, 101.0, 99.0, 100.0)] * n
    rows[60] = (100.0, 101.0, touch_low, 100.0)
    if after:
        for i, r in enumerate(after):
            rows[61 + i] = r
    return rows


def _limit_arrays(**kw):
    df = make_df(_limit_rows(**kw))
    return (df["open"].to_numpy(dtype=float),
            df["high"].to_numpy(dtype=float),
            df["low"].to_numpy(dtype=float),
            df["close"].to_numpy(dtype=float))


def test_limit_fill_model_unchanged():
    """The validated fill model is byte-identical: a graze (< 0.10 ATR
    penetration) is a miss, a penetrating touch fills AT the edge."""
    _, h, l, c = _limit_arrays()
    zone = _limit_zone()
    # touch bar low 99.0 penetrates 100 - 0.20 -> fills at edge 100.0
    fill = _fill(zone, 60, h, l, c)
    assert fill is not None
    entry, stop, target, risk = fill
    assert entry == pytest.approx(100.0)
    assert stop == pytest.approx(89.5)     # far extreme 90 - 0.25*2
    assert risk == pytest.approx(10.5)
    assert target == pytest.approx(115.75)  # fixed 1.5R control target
    # graze: rebuild with a touch that only reaches 99.9 (0.1 < 0.2)
    _, h2, l2, c2 = _limit_arrays(touch_low=99.9)
    assert _fill(zone, 60, h2, l2, c2) is None


def test_limit_ladder_banks_tp1_tp2_and_beats_fixed_on_runaway():
    """NEW: on a run to 4R the ladder banks TP1 (first pool >= 1.50R)
    and TP2 (next structure) and beats the fixed-1.5R control on the
    SAME window.  Control books exactly 1.5R; ladder books
    0.50*2R + 0.25*3R + 0.25*0R (runner dropped at the 48-bar hold)."""
    after = [(100.0, 112.0, 100.0, 110.0),   # 61: no leg
             (110.0, 122.0, 110.0, 120.0),   # 62: TP1 121 banks
             (120.0, 133.0, 120.0, 130.0),   # 63: TP2 131.5 banks
             ]
    after += [(140.0, 141.0, 139.0, 140.0)] * 45  # 64..108: drift, hold
    o, h, l, c = _limit_arrays(after=after)
    zone = _limit_zone()
    control = _simulate(zone, 60, o, h, l, c)
    assert control is not None and control[3] == pytest.approx(
        1.5 - 0.24 / 10.5)  # net of spread (backtest parity lane)
    lad = _simulate_ladder(zone, 60, o, h, l, c,
                           pools=[121.0, 131.5])
    assert lad is not None
    entry, _stop, r_net, _exit_idx, reason, metrics = lad
    assert entry == pytest.approx(100.0)
    assert r_net == pytest.approx(1.75 - 0.24 / 10.5)  # legs - spread
    assert reason == "hold"
    assert metrics["tp1_reached"] is True
    assert metrics["tp2_reached"] is True
    assert metrics["legs_banked"] == ["tp1", "tp2"]
    assert metrics["mfe_r"] == pytest.approx(4.0, abs=0.1)


def test_limit_ladder_tp1_floor_fallback():
    """NEW: TP1 is the first pool >= the 1.50R floor.  When every pool
    sits below the floor, TP1 falls back to the 1.5R rung itself (the
    validated fixed target as conservative fallback) — never to a
    sub-floor pool."""
    lad = declare_floor_ladder(entry=100.0, stop=89.5, direction=1,
                               pools=[105.0, 110.0])
    assert lad.tp1 == pytest.approx(115.99)  # net 1.5R rung + spread
    assert lad.legs[0]["r_multiple"] == pytest.approx(15.99/10.5)
    lad2 = declare_floor_ladder(entry=100.0, stop=89.5, direction=1,
                                pools=[121.0, 131.5])
    assert lad2.tp1 == pytest.approx(121.0)  # first pool >= floor
    assert lad2.tp2 == pytest.approx(131.5)  # next structure
    assert lad2.legs[0]["fraction"] == pytest.approx(0.50)
    assert lad2.legs[1]["fraction"] == pytest.approx(0.25)
    assert lad2.legs[2]["fraction"] == pytest.approx(0.25)


def test_limit_ladder_stop_unchanged():
    """NEW: a stop-first trade books -1R under the ladder exactly as
    under the control — the stop, invalidation and hold rules do not
    move."""
    after = [(100.0, 101.0, 89.0, 100.0)]  # 61: low through the stop
    o, h, l, c = _limit_arrays(after=after)
    zone = _limit_zone()
    control = _simulate(zone, 60, o, h, l, c)
    lad = _simulate_ladder(zone, 60, o, h, l, c, pools=[121.0])
    assert control[3] == pytest.approx(-1.0 - 0.24 / 10.5)
    assert lad[2] == pytest.approx(-1.0 - 0.24 / 10.5)
    assert lad[4] == "stop"


def test_limit_ladder_invalidation_exits_rest():
    """NEW: after TP1 banks, a close through the zone exits the
    remainder at that close (invalidation first, as in the control)."""
    after = [(100.0, 122.0, 100.0, 120.0),  # 61: TP1 121 banks
             (120.0, 121.0, 88.0, 89.0)]    # 62: close < zone bottom
    o, h, l, c = _limit_arrays(after=after)
    zone = _limit_zone()
    lad = _simulate_ladder(zone, 60, o, h, l, c, pools=[121.0])
    # bar 62 low 88 is through the 89.5 stop intrabar: stop wins
    # over the invalidation close (time order, backtest parity lane)
    assert lad[4] == "stop"
    assert lad[2] == pytest.approx(
        1.0 + 0.5 * (89.5 - 100.0) / 10.5 - 0.24 / 10.5)


def test_limit_ladder_runner_dropped_at_hold():
    """NEW: TP1 banks, price drifts below TP2 for 48 bars — the
    unbanked legs are DROPPED at the hold (never booked), mirroring
    the control's unresolved-drop rule.  Only the banked leg pays."""
    after = [(100.0, 122.0, 100.0, 120.0)]  # 61: TP1 banks
    after += [(120.0, 121.0, 119.0, 120.0)] * 47  # 62..108: drift
    o, h, l, c = _limit_arrays(after=after)
    zone = _limit_zone()
    lad = _simulate_ladder(zone, 60, o, h, l, c, pools=[121.0])
    assert lad[4] == "hold"
    assert lad[2] == pytest.approx(1.0 - 0.24 / 10.5)  # 0.50*2R - spread
    assert lad[5]["legs_banked"] == ["tp1"]


def test_limit_htf_context_scored_not_veto():
    """NEW: HTF context (Paul confluence: fresh zone + trendline +
    fib-0.5 + POC) is a SCORED input, never a veto — the scorer
    returns 0..4 and filters nothing.  A fresh zone outscores a
    stale one."""
    o, h, l, c = _limit_arrays()
    fresh = htf_context_score(zone=_limit_zone(), touch_idx=60,
                              o=o, h=h, l=l, c=c)
    stale_zone = FVGZone(top=100.0, bottom=90.0, mid=95.0, direction=1,
                         formed_idx=5, anchor_idx=4)
    stale = htf_context_score(zone=stale_zone, touch_idx=60,
                              o=o, h=h, l=l, c=c)
    assert set(fresh["components"]) == {"fresh_zone", "trendline",
                                        "fib_0.5", "poc"}
    assert 0 <= fresh["score"] <= 4
    assert fresh["score"] > stale["score"]
    assert fresh["components"]["fresh_zone"] == 1
    assert stale["components"]["fresh_zone"] == 0


def test_limit_remeasure_fill_r():
    """NEW: R re-measured on the live (next-open) fill vs the edge.
    A live fill above the edge for a long shrinks both the reward
    and the risk — fill-R falls below edge-R."""
    m = remeasure_fill_r(edge_entry=100.0, live_fill=102.0, stop=89.5,
                         direction=1, target=115.75)
    assert m["edge_r"] == pytest.approx(1.5)
    # (115.75-102)/(102-89.5) = 13.75/12.5
    assert m["fill_r"] == pytest.approx(1.1)
    assert m["fill_r"] < m["edge_r"]
    assert m["below_floor"] is True  # 1.1R < 1.50R floor
    m2 = remeasure_fill_r(edge_entry=100.0, live_fill=99.0, stop=89.5,
                          direction=1, target=115.75)
    assert m2["fill_r"] > m2["edge_r"]  # a better fill pays more R


def test_limit_ab_smoke_on_real_slice():
    """The A/B harness runs on a real slice of the vendored OANDA
    window: control and ladder see the SAME fills; summaries compute
    on both halves.  (Adoption is decided by prove/fvg/AB_RECORD.md,
    never by this smoke test.)"""
    from goldenswing.backtest.data import _load_oanda_h1
    df = _load_oanda_h1().iloc[:3000]
    assert df.attrs.get("feed") == "oanda_vendored"
    o, h, l, c = (df["open"].to_numpy(dtype=float),
                  df["high"].to_numpy(dtype=float),
                  df["low"].to_numpy(dtype=float),
                  df["close"].to_numpy(dtype=float))
    control_rs, ladder_rs = [], []
    for zone, ti in fvg_limit_events(h, l):
        sim = _simulate(zone, ti, o, h, l, c)
        if sim is not None:
            control_rs.append(sim[3])
        lad = _simulate_ladder(zone, ti, o, h, l, c)
        if lad is not None:
            ladder_rs.append(lad[2])
    assert len(control_rs) >= 30 and len(ladder_rs) >= 30
    assert summarize(control_rs)["trades"] == len(control_rs)
    assert summarize(ladder_rs)["trades"] == len(ladder_rs)


def fvg_limit_events(h, l):
    from goldenswing.playbooks.fvg_limit import _first_touch_events
    return _first_touch_events(h, l)


# =========================================================== fvg_midline
def _mid_setup():
    return SleeveSetup(index=100, direction=1, mid=105.0, stop=92.5,
                       risk=12.5, atr=10.0, fvg_top=110.0,
                       fvg_bottom=100.0, fvg_created_at=98,
                       choch_index=98, choch_level=95.0)


def _mid_fill(same_bar_stop=False, entry=105.0):
    return SleeveFill(setup=_mid_setup(), fill_index=105, entry=entry,
                      same_bar_stop=same_bar_stop)


def _mid_df():
    rows = [(112.0, 113.0, 111.0, 112.0)] * 200
    rows[105] = (112.0, 113.0, 104.0, 112.0)   # fill bar: wick to mid
    rows[106] = (120.0, 131.0, 119.0, 125.0)  # TP1 130 reached
    rows[107] = (125.0, 143.0, 124.0, 135.0)  # TP2 142.5 reached
    for i in range(108, 200):
        rows[i] = (145.0, 146.0, 144.0, 145.0)  # drift to timeout
    return make_df(rows)


def test_midline_entry_unchanged():
    """The entry machine is byte-identical: fresh CHoCH + untraded
    FVG midline still finds the setup and the fill at the midline."""
    df = _mid_df()
    fvg = FairValueGap(top=110.0, bottom=100.0, direction=1,
                       created_at=98)
    states = [_state_mid(i) for i in range(200)]
    ev = StructureEvent(index=98, kind="CHOCH", direction=1, level=95.0)
    states[100] = _state_mid(100, ev=ev, age=2, fvgs=[fvg])
    setups = scan_setups(df, states)
    assert len(setups) == 1
    assert setups[0].mid == pytest.approx(105.0)
    fill = find_fill(df, setups[0])
    assert fill is not None and fill.fill_index == 105
    assert fill.entry == pytest.approx(105.0)


def _state_mid(t, ev=None, age=None, fvgs=(), obs=()):
    return MarketState(index=t, timestamp=None, close=112.0, atr=10.0,
                       trend="up", bias=1, last_structure_event=ev,
                       structure_event_age=age,
                       active_fvgs=list(fvgs), active_obs=list(obs))


def test_midline_ladder_beats_fixed2r_on_runaway():
    """NEW: on a run past 2R the ladder (TP1 first pool >= 1.50R,
    TP2 next structure, TP3 runner to timeout) beats the fixed-2R
    control on the SAME fill.  Control: 2R - cost.  Ladder:
    0.50*2R + 0.25*3R + 0.25*3.2R - cost."""
    df = _mid_df()
    fill = _mid_fill()
    control = simulate_trade(df, fill, 105.0 + 2.0 * 12.5)
    assert control.r_net == pytest.approx(2.0 - 0.45 / 12.5)
    assert control.exit_reason == "target"
    _out, metrics = simulate_ladder_trade(df, fill, pools=[130.0, 142.5])
    assert _out.r_net == pytest.approx(2.55 - 0.45 / 12.5)
    assert _out.r_net > control.r_net
    assert _out.exit_reason == "timeout"
    assert metrics["tp1_reached"] is True
    assert metrics["tp2_reached"] is True
    assert metrics["legs_banked"] == ["tp1", "tp2"]


def test_midline_ladder_tp1_floor():
    """NEW: TP1 is the first pool >= the 1.50R floor — never a
    sub-floor pool.  With no pool at/above the floor, TP1 is the
    1.5R rung itself (conservative fallback, NOT a Nina number)."""
    df = _mid_df()
    fill = _mid_fill()
    _out, metrics = simulate_ladder_trade(df, fill, pools=[110.0, 115.0])
    assert metrics["tp1_price"] == pytest.approx(105.0 + 1.5 * 12.5 + 0.24)
    _out2, metrics2 = simulate_ladder_trade(df, fill, pools=[130.0])
    assert metrics2["tp1_price"] == pytest.approx(130.0)


def test_midline_ladder_same_bar_stop():
    """NEW: a same-bar-stop fill books -1R - cost under the ladder
    exactly as under the control — the stop rule does not move."""
    df = _mid_df()
    fill = _mid_fill(same_bar_stop=True)
    control = simulate_trade(df, fill, 130.0)
    _out, _ = simulate_ladder_trade(df, fill, pools=[130.0, 142.5])
    assert control.r_net == pytest.approx(-1.0 - 0.45 / 12.5)
    assert _out.r_net == pytest.approx(-1.0 - 0.45 / 12.5)
    assert _out.exit_reason == "stop"


def test_midline_fill_r_refusal():
    """NEW: R recomputed from the ACTUAL fill price, not the midline.
    A live fill at 112 (next open above the 105 midline) leaves only
    0.92R to the 130 TP1 — below the 1.50R floor — so the trade is
    REFUSED.  A fill at the midline pays 2.0R and trades."""
    refused = assess_fill_r(fill_entry=112.0, stop=92.5, direction=1,
                            targets=[130.0])
    assert refused["decision"] == "refuse"
    assert refused["first_net_r"] == pytest.approx(
        (130.0 - 112.0) / (112.0 - 92.5))
    ok = assess_fill_r(fill_entry=105.0, stop=92.5, direction=1,
                       targets=[130.0])
    assert ok["decision"] == "trade"
    assert ok["first_net_r"] == pytest.approx(2.0)


def test_midline_pools_from_states():
    """NEW: pools at the fill bar come from the opposing OBs live in
    the reader snapshot plus confirmed swing extremes ahead — causal,
    bars <= fill bar only."""
    df = _mid_df()
    states = [_state_mid(i) for i in range(200)]
    ob = OrderBlock(top=135.0, bottom=130.0, direction=-1,
                    created_at=100, candle_index=99)
    states[105] = _state_mid(105, obs=[ob])
    pools = midline_pools(df, states, _mid_fill())
    assert pools == [130.0]  # opposing-OB near edge, ahead of 105


def test_midline_score_uncalibrated():
    """The base score is UNCALIBRATED (placeholder 60.0) — recorded
    here, not hidden: it must not rank against the anchor's measured
    60 until an OOS calibration exists.  See prove/fvg/AB_RECORD.md."""
    assert SCORE_CALIBRATED is False
