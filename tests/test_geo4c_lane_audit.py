"""Geo4 slice C audit: target/ladder consumers refuse corrupt
geometry instead of silently re-planning around it.

Harness corrupt/behind targets refuse (never dropped to a
further target); NaN ATR is not a zero buffer.  FVG pools are
strict and the floor is net of spread; gap legs fill at the
open; intrabar TP banks before the invalidation close; a
corrupt bar voids.  Killzone leg R is recomputed from the fill
price, behind legs refuse, corrupt bars void.  Fib behind/inf/
truncated refuse.  Narrative/range truncated horizons are
unmeasured.  An invalid entry plan carries no ladder.
Assessment render is strict and shows planned_targets.
Signal model dedups rungs, filters targets by the fill, and
refuses a corrupt direction.
"""
import math
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

NAN, INF = float("nan"), float("inf")


def df_bars(rows):
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"],
                        dtype=float)


def sig(**kw):
    d = {"index": 0, "direction": 1, "invalidation": 90.0, "targets": [120.0],
             "atr": 4.0, "score": 70.0, "kind": "continuation"}
    d.update(kw)
    return NS(**d)


# ------------------------------------------------------------- harness
from goldenswing.backtest.harness import ExitConfig, simulate_signal, simulate_signal_v2

ROWS = ([(100, 101, 99, 100), (100, 101, 99, 100),
         (100, 131, 99, 130)] + [(130, 131, 129, 130)] * 80)


@pytest.mark.parametrize("tgts", [
    [NAN], [INF], ["120"], [True], [80.0, 120.0], [100.0, 120.0],
    [120.0, NAN], "120", 120.0,
])
def test_harness_corrupt_or_behind_targets_refuse(tgts):
    df = df_bars(ROWS)
    assert simulate_signal(df, sig(targets=tgts)) is None
    assert simulate_signal_v2(
        df, sig(targets=tgts), ExitConfig(nina_ladder=True)) is None
    assert simulate_signal_v2(df, sig(targets=tgts)) is None


def test_harness_valid_and_absent_targets_still_trade():
    df = df_bars(ROWS)
    assert simulate_signal(df, sig()) is not None
    assert simulate_signal(df, sig(targets=[])) is not None
    assert simulate_signal(df, sig(targets=None)) is not None
    assert simulate_signal_v2(
        df, sig(), ExitConfig(nina_ladder=True)) is not None


@pytest.mark.parametrize("atr", [NAN, INF, "4", True, -1.0, None])
def test_harness_corrupt_atr_no_zero_buffer(atr):
    rows = ([(100, 101, 99, 100), (100, 101, 99, 100),
             (100, 125, 99, 124)] + [(124, 125, 123, 124)] * 80)
    assert simulate_signal_v2(df_bars(rows), sig(atr=atr)) is None
    assert simulate_signal_v2(
        df_bars(rows), sig(atr=atr),
        ExitConfig(nina_ladder=True)) is None


def test_harness_zero_atr_and_zero_coeff_are_honest_zero():
    rows = ([(100, 101, 99, 100), (100, 101, 99, 100),
             (100, 125, 99, 124)] + [(124, 125, 123, 124)] * 80)
    assert simulate_signal_v2(df_bars(rows), sig(atr=0.0)) is not None
    assert simulate_signal_v2(
        df_bars(rows), sig(atr=NAN),
        ExitConfig(stop_buffer_atr=0.0)) is not None


def test_harness_ladder_gap_and_stop_first_controls():
    rows = ([(100, 101, 99, 100), (100, 101, 99, 100),
             (140, 141, 139, 140)] + [(140, 141, 139, 140)] * 80)
    o = simulate_signal_v2(df_bars(rows), sig(targets=[120.0, 135.0]),
                           ExitConfig(nina_ladder=True, cost=0.0))
    assert o is not None and o.r_net == pytest.approx(40 / 11)
    rows = ([(100, 101, 99, 100), (100, 101, 99, 100),
             (100, 140, 80, 100)] + [(100, 101, 99, 100)] * 80)
    o = simulate_signal_v2(df_bars(rows), sig(targets=[120.0, 135.0]),
                           ExitConfig(nina_ladder=True, cost=0.0))
    assert o is not None and o.exit_reason == "stop" and not o.tp1_taken


# ----------------------------------------------------------------- fvg
from goldenswing.playbooks.fvg_limit import (
    _simulate,
    _simulate_ladder,
    declare_floor_ladder,
)
from goldenswing.v2_confluence.fvg import FVGZone


@pytest.mark.parametrize("pools", [[INF], [NAN], ["120"], [True],
                                   [90.0], [100.0]])
def test_fvg_pool_strict(pools):
    # Corrupt/behind pools are absent structure: TP1 is the net
    # floor rung, never the corrupt pool itself.
    lad = declare_floor_ladder(entry=100.0, stop=90.0, direction=1,
                               pools=pools)
    assert lad.tp1 == pytest.approx(115.24)
    assert all(math.isfinite(leg["price"]) for leg in lad.legs)


def test_fvg_pool_container_strict():
    lad = declare_floor_ladder(entry=100.0, stop=90.0, direction=1,
                               pools="120")
    assert lad.tp1 is None and lad.legs == []


def test_fvg_net_floor_spread_param():
    # 115 is exactly 1.50R gross; any spread nets it below floor,
    # so TP1 is the net floor rung, not the pool.
    lad = declare_floor_ladder(entry=100.0, stop=90.0, direction=1,
                               pools=[115.0])
    assert lad.tp1 == pytest.approx(115.24)
    assert (lad.tp1 - 100.0 - 0.24) / 10.0 == pytest.approx(1.5)
    # Explicit zero spread: the gross rung is the net rung.
    lad = declare_floor_ladder(entry=100.0, stop=90.0, direction=1,
                               pools=[115.0], spread=0.0)
    assert lad.tp1 == pytest.approx(115.0)
    # A pool clearing net is TP1 itself.
    lad = declare_floor_ladder(entry=100.0, stop=90.0, direction=1,
                               pools=[116.0, 130.0])
    assert lad.tp1 == pytest.approx(116.0)
    # Corrupt spread / direction / geometry: no ladder.
    for kw in ({"spread": NAN}, {"spread": -0.1}, {"direction": 0},
               {"direction": True}, {"entry": NAN}, {"stop": 110.0}):
        args = {"entry": 100.0, "stop": 90.0, "direction": 1, "pools": [120.0]}
        args.update(kw)
        assert declare_floor_ladder(**args).tp1 is None


def _zone():
    return FVGZone(top=100.0, bottom=95.0, mid=97.5, direction=1,
                   formed_idx=19, anchor_idx=18)


def _flat(n=80):
    return (np.full(n, 100.0), np.full(n, 101.0),
            np.full(n, 99.0), np.full(n, 100.0))


def test_fvg_ladder_gap_fills_at_open():
    o, h, l, c = _flat()
    o[21:] = 130.0; h[21:] = 131.0; l[21:] = 129.0; c[21:] = 130.0
    res = _simulate_ladder(_zone(), 20, o, h, l, c,
                           pools=[115.0, 130.0])
    assert res is not None and res[2] > 4.0
    assert res[5]["banked_fraction"] == pytest.approx(0.75)
    assert res[5]["dropped_fraction"] == pytest.approx(0.25)


def test_fvg_ladder_tp_banks_before_invalidation_close():
    o, h, l, c = _flat()
    o[21], h[21], l[21], c[21] = 100.0, 120.0, 94.6, 94.9
    res = _simulate_ladder(_zone(), 20, o, h, l, c,
                           pools=[115.0, 130.0])
    assert res is not None
    assert res[5]["tp1_reached"] is True
    assert res[4] == "invalidation"


def test_fvg_inf_bar_voids_ladder_and_control():
    o, h, l, c = _flat()
    h[21] = INF
    o[22:] = 120.0; h[22:] = 121.0; l[22:] = 119.0; c[22:] = 120.0
    assert _simulate(_zone(), 20, o, h, l, c) is None
    assert _simulate_ladder(_zone(), 20, o, h, l, c,
                            pools=[115.0, 130.0]) is None


def test_fvg_corrupt_pools_fall_back_to_floor_rung():
    o, h, l, c = _flat()
    o[21:] = 130.0; h[21:] = 131.0; l[21:] = 129.0; c[21:] = 130.0
    res = _simulate_ladder(_zone(), 20, o, h, l, c, pools=[INF])
    assert res is not None
    assert math.isfinite(res[5]["tp1_price"])


# ------------------------------------------------------------ killzone
from goldenswing.live.shared_mechanisms import LadderDeclaration
from goldenswing.playbooks.killzone_open import (
    declare_nina_ladder,
    simulate_ladder_exit,
)


def _kz_arrays():
    # Honest scale: entry 1000, risk 50 (5% — the simulator's
    # corruption band); tp1 1075 = 1.5R, tp2 1125 = 2.5R.
    o = np.array([1000.0] * 60)
    h = np.array([1010.0, 1080.0] + [1080.0] * 58)
    l = np.array([990.0] * 60)
    c = np.array([1000.0, 1075.0] + [1075.0] * 58)
    return o, h, l, c


def test_killzone_r_multiple_recomputed_from_price():
    bad = LadderDeclaration(tp1=1075.0, tp2=1125.0, runner=1175.0,
                            legs=[
        {"role": "tp1", "price": 1075.0, "fraction": 0.5,
         "r_multiple": 100.0},
        {"role": "tp2", "price": 1125.0, "fraction": 0.25,
         "r_multiple": 2.5}])
    res = simulate_ladder_exit(1, 1000.0, 950.0, 960.0, bad,
                               *_kz_arrays(), 0, max_hold=48)
    assert res is not None and res[0] < 5
    # 0.5*1.5 banked + 0.5 runner at 1075 close - spread/risk
    assert res[0] == pytest.approx(1.5 - 0.24 / 50.0)


def test_killzone_behind_or_corrupt_leg_refused():
    o, h, l, c = _kz_arrays()
    for legs in (
            [{"role": "tp1", "price": 950.0, "fraction": 0.5,
              "r_multiple": 1.5},
             {"role": "tp2", "price": 1125.0, "fraction": 0.25,
              "r_multiple": 2.5}],
            [{"role": "tp1", "price": NAN, "fraction": 0.5},
             {"role": "tp2", "price": 1125.0, "fraction": 0.25}],
            [{"role": "tp1", "price": 1125.0, "fraction": 0.5},
             {"role": "tp2", "price": 1075.0, "fraction": 0.25}],
            [{"role": "tp1", "price": 1075.0, "fraction": 0.9},
             {"role": "tp2", "price": 1125.0, "fraction": 0.9}],
            [{"role": "tp1", "price": 1075.0, "fraction": 0.5},
             {"role": "tp1", "price": 1125.0, "fraction": 0.25}],
    ):
        lad = LadderDeclaration(tp1=1075.0, tp2=1125.0, runner=1175.0,
                                legs=legs)
        assert simulate_ladder_exit(
            1, 1000.0, 950.0, 960.0, lad, o, h, l, c, 0,
            max_hold=48) is None


def test_killzone_corrupt_bar_voids():
    o, h, l, c = _kz_arrays()
    h[1] = NAN; c[1] = NAN
    good = declare_nina_ladder(entry=1000.0, stop=950.0, direction=1,
                               levels_ahead=[1075.0, 1150.0])
    assert simulate_ladder_exit(1, 1000.0, 950.0, 960.0, good,
                                o, h, l, c, 0, max_hold=48) is None


def test_killzone_gap_leg_fills_at_open():
    o, h, l, c = _kz_arrays()
    o[1:] = 1150.0; h[1:] = 1160.0; l[1:] = 1140.0; c[1:] = 1150.0
    good = declare_nina_ladder(entry=1000.0, stop=950.0, direction=1,
                               levels_ahead=[1075.0, 1125.0])
    res = simulate_ladder_exit(1, 1000.0, 950.0, 960.0, good,
                               o, h, l, c, 0, max_hold=48)
    # both legs gap-fill at 1150: (0.5+0.25)*3R + 0.25*3R runner
    assert res is not None
    assert res[0] == pytest.approx(3.0 - 0.24 / 50.0)


# ----------------------------------------------------------------- fib
from goldenswing.playbooks.fib_extension import simulate_ladder as fib_ladder
from goldenswing.playbooks.owner_method import Trigger

TRIG = Trigger(kind="fib", index=0, direction=1, entry=100.0,
               stop=90.0, target=110.0, zone=(103.82, 107.64))


def test_fib_behind_inf_truncated_refuse():
    assert fib_ladder(np.array([101.0, 120.0]), np.array([99.0, 99.0]),
                      np.array([100.0, 119.0]), TRIG, 95.0,
                      open_=np.array([100.0, 100.0])) is None
    assert fib_ladder(np.array([101.0, 120.0]), np.array([99.0, 99.0]),
                      np.array([100.0, 119.0]), TRIG, 110.0) is None
    assert fib_ladder(np.array([101.0, INF]), np.array([99.0, 99.0]),
                      np.array([100.0, 119.0]), TRIG, 120.0) is None
    assert fib_ladder(np.array([101.0, 105.0]), np.array([99.0, 99.0]),
                      np.array([100.0, 104.0]), TRIG, 120.0,
                      timeout=96) is None


def test_fib_measured_exit_before_truncation_books():
    res = fib_ladder(np.array([101.0, 121.0]), np.array([99.0, 99.0]),
                     np.array([100.0, 120.0]), TRIG, 120.0, timeout=96)
    assert res is not None and res["why"] == "both_targets"
    # full timeout available: books the timeout close
    n = 97
    res = fib_ladder(np.full(n, 105.0), np.full(n, 99.0),
                     np.full(n, 104.0), TRIG, 120.0, timeout=96)
    assert res is not None and res["why"] == "timeout"


def test_fib_gap_fills_at_open():
    res = fib_ladder(np.array([101.0, 131.0]), np.array([99.0, 129.0]),
                     np.array([100.0, 130.0]), TRIG, 120.0,
                     open_=np.array([100.0, 130.0]))
    assert res is not None
    assert res["r"] == pytest.approx(3.0 - 0.24 / 10.0)


# ----------------------------------------------------- narrative/range
from goldenswing.playbooks.narrative import _simulate_state5_ladder
from goldenswing.playbooks.range_regime import simulate_range_exit


def test_narrative_truncated_timeout_unmeasured():
    # Producer frames carry a datetime clock; a RangeIndex
    # frame is not a narrative chart.
    def _dated(rows):
        df = df_bars(rows)
        df.index = pd.date_range("2026-01-05", periods=len(rows),
                                 freq="15min", tz="UTC")
        return df
    # Plan risk on the entry's scale (battery78): the
    # default invalidation 90 is 10% of entry 100 and the
    # ladder refuses it as foreign geometry (pinned
    # below); an honest plan stop sits within 5%.
    plan = sig(targets=[115.0, 125.0, 135.0],
               invalidation=96.0)
    df = _dated([(100, 101, 99, 100)] * 6)
    assert _simulate_state5_ladder(df, plan) is None
    # exit before the data ends is measured even when short
    df = _dated([(100, 101, 99, 100), (100, 101, 99, 100),
                 (100, 136, 99, 135)] + [(135, 136, 134, 135)] * 3)
    oc = _simulate_state5_ladder(df, plan)
    assert oc is not None and oc.exit_reason == "tp3"
    assert _simulate_state5_ladder(
        df, sig(targets=[115.0, 125.0, 135.0])) is None


def test_range_truncated_timeout_unmeasured():
    df = df_bars([(100, 101, 99, 100)] * 6)
    assert simulate_range_exit(df, sig(targets=[110.0]),
                               tp2_price=120.0) is None
    df = df_bars([(100, 101, 99, 100), (100, 101, 99, 100),
                  (100, 121, 99, 120)] + [(120, 121, 119, 120)] * 3)
    oc = simulate_range_exit(df, sig(targets=[110.0]), tp2_price=120.0)
    assert oc is not None and oc.exit_reason == "target"


def test_range_duplicate_rung_and_corrupt_bar_refuse():
    df = df_bars([(100, 101, 99, 100), (100, 101, 99, 100),
                  (100, 121, 99, 120)] + [(120, 121, 119, 120)] * 80)
    assert simulate_range_exit(df, sig(targets=[110.0]),
                               tp2_price=110.0) is None
    bad = df.copy()
    bad.iloc[2, bad.columns.get_loc("high")] = INF
    assert simulate_range_exit(bad, sig(targets=[110.0]),
                               tp2_price=120.0) is None


# --------------------------------------------------------------- entry
from goldenswing.live.entry import evaluate_entry


def _entry_frame():
    return pd.DataFrame({"open": [100.0] * 5, "high": [101.0] * 5,
                         "low": [99.0] * 5, "close": [100.0] * 5})


def test_entry_inverted_ladder_invalid_carries_no_ladder():
    plan = evaluate_entry(
        _entry_frame(),
        confirmation={"decision": "confirm", "kind": "x",
                      "fvg": {"top": 102.0, "bottom": 98.0, "ce": 100.0},
                      "choch_extreme": 90.0, "bars_since_choch": 0,
                      "retraced": True},
        displacement={}, sweep={}, direction=1, atr=10.0,
        opposite_levels=[105.0])
    assert not plan.valid
    assert plan.tp1 is None and plan.tp2 is None and plan.tp3 is None
    assert plan.rr_tp2 == 0.0 and plan.lots is None


def test_entry_wrong_side_stop_and_corrupt_inputs_invalid():
    plan = evaluate_entry(
        _entry_frame(),
        confirmation={"decision": "confirm", "kind": "x",
                      "choch_extreme": 110.0, "bars_since_choch": 0,
                      "retraced": True},
        displacement={}, sweep={}, direction=1, atr=10.0,
        breakout_edge=99.0)
    assert not plan.valid and plan.tp1 is None
    for kw in ({"direction": 0}, {"direction": 2},
               {"direction": "1"}, {"atr": NAN}, {"atr": INF}):
        args = {
            "confirmation": {"decision": "confirm", "kind": "x",
                          "fvg": {"top": 102.0, "bottom": 98.0,
                                  "ce": 100.0},
                          "choch_extreme": 90.0,
                          "bars_since_choch": 0, "retraced": True},
            "displacement": {}, "sweep": {}, "direction": 1, "atr": 10.0}
        args.update(kw)
        plan = evaluate_entry(_entry_frame(), **args)
        assert not plan.valid and plan.tp1 is None


def test_entry_valid_plan_ladder_ordered():
    plan = evaluate_entry(
        _entry_frame(),
        confirmation={"decision": "confirm", "kind": "x",
                      "fvg": {"top": 102.0, "bottom": 98.0, "ce": 100.0},
                      "choch_extreme": 90.0, "bars_since_choch": 0,
                      "retraced": True},
        displacement={}, sweep={}, direction=1, atr=10.0,
        opposite_levels=[NAN, "130", 140.0])
    assert plan.valid, plan.log
    assert plan.tp1 < plan.tp2 < plan.tp3


# ------------------------------------------------------ assessment
from goldenswing.execution.assessment_render import render_assessment


def _record(cand):
    return {"playbook": "x",
            "assessment": {"verdict": "signal", "reason_text": "r"},
            "candidate": cand, "decision": {}}


def test_render_string_targets_not_chars():
    txt = render_assessment(_record(
        {"direction": 1, "entry": 100.0, "stop": 90.0,
         "targets": "3700"}))
    geo = [ln for ln in txt.splitlines() if "target" in ln]
    assert geo == []


def test_render_corrupt_geometry_absent():
    txt = render_assessment(_record(
        {"direction": 0, "entry": NAN, "stop": INF,
         "targets": [NAN, True, "120", 80.0]}))
    geo = [ln for ln in txt.splitlines()
           if any(k in ln for k in ("side", "entry", "stop", "target"))]
    joined = " ".join(geo)
    for bad in ("nan", "inf", "SHORT", "LONG", "1.00", "120.00",
                 "80.00"):
        assert bad not in joined


def test_render_direction_string_no_side_no_crash():
    txt = render_assessment(_record(
        {"direction": "x", "entry": 100.0, "targets": [120.0]}))
    assert "SHORT" not in txt and "LONG" not in txt


def test_render_planned_targets_shown_over_raw():
    txt = render_assessment(_record(
        {"direction": 1, "entry": 100.0, "stop": 90.0,
         "targets": [101.0, 102.0],
         "planned_targets": [130.0, 145.0]}))
    assert "130.00" in txt and "145.00" in txt
    assert "101.00" not in txt
    # planned empty = targetless plan: raw never substituted
    txt = render_assessment(_record(
        {"direction": 1, "entry": 100.0, "stop": 90.0,
         "targets": [130.0], "planned_targets": []}))
    assert "130.00" not in txt


def test_render_behind_and_duplicate_targets_dropped():
    txt = render_assessment(_record(
        {"direction": 1, "entry": 100.0, "stop": 90.0,
         "targets": [80.0, 120.0, 120.0]}))
    assert txt.count("120.00") == 1
    assert "80.00" not in txt


# -------------------------------------------------------- signal model
from goldenswing.charts.signal_model import (
    LifecycleStudy,
    chart_targets,
    effective_r,
    trade_label_specs,
)


def test_chart_duplicate_rungs_deduped():
    shown, total = chart_targets([120.0, 120.0, 120.0, 130.0],
                                 entry=100.0, direction=1)
    assert total == 2
    assert shown == [(1, 120.0), (2, 130.0)]


def test_chart_targets_filtered_by_fill_true_rank():
    lc = LifecycleStudy(direction=1, entry_ref=100.0,
                        structural_stop=90.0, targets=(105.0, 130.0),
                        fill_price=110.0, initial_broker_stop=100.0)
    texts = [s["text"] for s in trade_label_specs(
        lc, fmt=lambda v: f"{v:.2f}")]
    assert not any("105" in t for t in texts)
    assert any("T2" in t and "130" in t for t in texts)


def test_effective_r_direction_strict_and_net_spread():
    assert effective_r(entry=100.0, broker_stop=90.0,
                       targets=[115.0], direction=2) is None
    assert effective_r(entry=100.0, broker_stop=90.0,
                       targets=[115.0], direction="1") is None
    assert effective_r(entry=100.0, broker_stop=90.0,
                       targets=[115.0], direction=True) is None
    # unknown direction still infers from the broker stop
    assert effective_r(entry=100.0, broker_stop=90.0,
                       targets=[115.0]) == pytest.approx(1.5)
    # measured spread makes it net: gross 1.50R nets below floor
    r = effective_r(entry=100.0, broker_stop=90.0, targets=[115.0],
                    direction=1, spread=0.24)
    assert r is not None and r < 1.5
    assert effective_r(entry=100.0, broker_stop=90.0,
                       targets=[115.0], direction=1,
                       spread=NAN) is None
    assert math.isfinite(r)
