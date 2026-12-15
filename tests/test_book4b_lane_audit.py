"""Book4 slice B: degenerate fail-closed audit of management.

Corrupt geometry/state must never move (or widen) a stop, bank a
partial, upgrade a plan, or exit a position — and never raise into
the management path.  Junk reads as absent / no action.
"""
import math

import pandas as pd
import pytest

from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.tick_manager import TickAction, TickManager
from goldenswing.live import management as M
from goldenswing.live import management_profiles as P
from goldenswing.live import trend_management as T

NAN, INF = float("nan"), float("inf")
JUNK = [None, NAN, INF, -INF, True, "100", "x", 0, -5, [], {}]

PLAN = {"breakeven_at_r": 1.0, "tp1": 105, "tp1_r": 1, "tp1_pct": 0.5,
        "tp2": 110, "tp2_r": 2, "tp2_pct": 0.25, "time_stop_h1": 12,
        "trail_step_atr": 0.5}
BASE = {"plan": dict(PLAN), "direction": 1, "entry_price": 100.0, "stop": 95.0,
            "current_price": 106.0, "elapsed_h1": 1, "atr": 2.0}


def ev(**kw):
    return M.evaluate_management(**{**BASE, **kw})


# ---------------------------------------------------------- plan ladder
@pytest.mark.parametrize("direction", [True, 1.0, "1", None, 0, 2, NAN])
def test_plan_rejects_junk_direction(direction):
    plan = M.plan_management(direction=direction, entry_price=100, stop=95)
    assert plan.tp1 is None and "invalid" in plan.log


@pytest.mark.parametrize("entry,stop", [
    (True, 95), ("100", 95), (100, "95"), (-100, -105), (0, -5),
    (100, 105), (100, 100), (INF, 95), (100, NAN), (1e308, 1.0),
    (100, -5), (None, 95)])
def test_plan_rejects_junk_or_wrong_side_geometry(entry, stop):
    # Wrong-side stop (long stop above entry) used to build a full
    # ladder off abs(entry-stop); bool entry built TPs off 1.0.
    plan = M.plan_management(direction=1, entry_price=entry, stop=stop)
    assert plan.tp1 is None and plan.tp2 is None and plan.tp3 is None


def test_plan_short_wrong_side_and_valid_still_works():
    assert M.plan_management(direction=-1, entry_price=100,
                             stop=95).tp1 is None
    plan = M.plan_management(direction=-1, entry_price=100, stop=105)
    assert (plan.tp1, plan.tp2, plan.tp3) == (95.0, 90.0, 85.0)


def test_plan_junk_flags_do_not_select_late():
    plan = M.plan_management(direction=1, entry_price=100, stop=95,
                             late_confirm="false", high_vol="yes")
    assert plan.confirm_kind == "clean" and plan.size_mult == 1.0


# --------------------------------------------------------------- upgrade
@pytest.mark.parametrize("bars,r,vol", [
    (True, 2, 2), (-5, 2, 2), (0, INF, 2), (0, 2, INF), (0, NAN, 2),
    ("x", 2, 2), (0, "2", 2), (0, 2, "2"), (None, 2, 2), (1.5, 2, 2),
    (0, True, True), (3, 2, 2), (0, 0.5, 2), (0, 2, 1.0), (0, 2, None)])
def test_check_upgrade_fail_closed(bars, r, vol):
    # NaN current_r used to pass `r < 1.0` and upgrade the plan.
    assert M.check_upgrade(bars_since_entry_m15=bars, current_r=r,
                           volume_ratio=vol) is False


def test_check_upgrade_valid():
    assert M.check_upgrade(bars_since_entry_m15=2, current_r=1.0,
                           volume_ratio=1.5) is True


@pytest.mark.parametrize("entry,stop,direction", [
    (NAN, 95, 1), (100, INF, 1), ("100", 95, 1), (100, 95, True),
    (100, 95, 0), (100, 105, 1), (-100, -95, 1), (1e308, -1e308, 1),
    (None, 95, 1), (100, 95, -1)])
def test_upgrade_plan_junk_never_mutates(entry, stop, direction):
    plan = M.plan_management(direction=1, entry_price=100, stop=95,
                             late_confirm=True)
    before = (plan.tp2, plan.tp3, plan.max_r, plan.allow_runner)
    out = M.upgrade_plan(plan, entry_price=entry, stop=stop,
                         direction=direction)
    assert out.upgraded is False
    assert (out.tp2, out.tp3, out.max_r, out.allow_runner) == before


def test_upgrade_plan_none_plan_and_valid():
    assert M.upgrade_plan(None, entry_price=100, stop=95,
                          direction=1) is None
    plan = M.plan_management(direction=1, entry_price=100, stop=95,
                             late_confirm=True)
    out = M.upgrade_plan(plan, entry_price=100, stop=95, direction=1)
    assert out.upgraded and out.tp2 == 110.0 and out.tp3 == 115.0
    assert out.size_mult == 0.5


# --------------------------------------------------------------- helpers
@pytest.mark.parametrize("plan,r,atr", [
    ({"breakeven_at_r": "x"}, 1, 1), ({"breakeven_at_r": None}, 1, 1),
    ({"breakeven_at_r": NAN}, 5, 1), ({"breakeven_at_r": -5}, -4, 1),
    ({"breakeven_at_r": True}, 1, 1), (None, 5, 1), ({}, NAN, 1),
    ({}, INF, 1), ({}, "2", 1), ({}, 0.6, INF), ({}, 0.6, "x"),
    ({}, 0.6, NAN)])
def test_should_breakeven_fail_closed(plan, r, atr):
    assert M.should_breakeven(plan, r, atr) is False


def test_should_breakeven_valid_and_early():
    assert M.should_breakeven({}, 1.0, 1.0) is True
    assert M.should_breakeven({}, 0.6, 2.0) is True   # ATR HIGH early
    assert M.should_breakeven({"breakeven_at_r": 0.0}, 0.0) is True


@pytest.mark.parametrize("plan,r", [
    ({"tp1": 105, "tp1_r": "x"}, 2), ({"tp1": 105, "tp1_r": NAN}, 2),
    ({"tp1": 105, "tp1_r": -1}, 0), ({"tp1": 105}, 2),
    ({"tp1": "105", "tp1_r": 1}, 2), ({"tp1": -105, "tp1_r": 1}, 2),
    ({"tp1": 105, "tp1_r": True}, 1), (None, 2),
    ({"tp1": 105, "tp1_r": 1}, INF), ({"tp1": 105, "tp1_r": 1}, NAN)])
def test_partials_hit_fail_closed(plan, r):
    assert M.partials_hit(plan, r) == []


@pytest.mark.parametrize("plan,taken", [
    ({"tp1_pct": "x"}, ["tp1"]), ({"tp1_pct": NAN}, ["tp1"]),
    ({"tp1_pct": -1}, ["tp1"]), ({"tp1_pct": 2}, ["tp1"]),
    ({"tp1_pct": True}, ["tp1"]), (None, ["tp1"]), ({}, None),
    ({}, "tp1"), ({}, 123)])
def test_remaining_after_partials_bounded(plan, taken):
    out = M.remaining_after_partials(plan, taken)
    assert math.isfinite(out) and 0.0 <= out <= 1.0


def test_remaining_valid():
    assert M.remaining_after_partials(PLAN, ["tp1", "tp2"]) == 0.25


@pytest.mark.parametrize("kw", [
    {"structure_level": NAN}, {"structure_level": INF},
    {"structure_level": "110"}, {"structure_level": -110},
    {"atr": INF}, {"atr": "2"}, {"atr": NAN}, {"atr": -2},
    {"trail_step_atr": NAN}, {"trail_step_atr": -5},
    {"trail_step_atr": "x"}, {"trail_cap_price": "x"},
    {"direction": True}, {"direction": 0}])
def test_trailing_junk_keeps_current_stop(kw):
    # Negative trail step put the long stop ABOVE structure (120
    # behind a 110 swing) — a fabricated instant stop-out level.
    args = {"direction": 1, "current_sl": 95.0, "structure_level": 110.0,
                "atr": 2.0, "trail_step_atr": 0.5}
    args.update(kw)
    assert M.compute_trailing_stop(**args) == 95.0


@pytest.mark.parametrize("current", [NAN, INF, "95", None, True, 0, -95])
def test_trailing_junk_current_stop_is_absent(current):
    out = M.compute_trailing_stop(direction=1, current_sl=current,
                                  structure_level=110, atr=2,
                                  trail_step_atr=0.5)
    assert out is None


def test_trailing_valid_never_widens():
    assert M.compute_trailing_stop(direction=1, current_sl=95,
                                   structure_level=110, atr=2,
                                   trail_step_atr=0.5) == 109.0
    assert M.compute_trailing_stop(direction=1, current_sl=109.5,
                                   structure_level=110, atr=2,
                                   trail_step_atr=0.5) == 109.5
    assert M.compute_trailing_stop(direction=-1, current_sl=105,
                                   structure_level=90, atr=2,
                                   trail_step_atr=0.5) == 91.0


@pytest.mark.parametrize("elapsed,limit", [
    (NAN, 12), (12, NAN), (12, "x"), (True, 1), (12, 0), (12, -5),
    ("12", 12), (None, 12), (INF, 12), (12, INF)])
def test_time_stop_fail_closed(elapsed, limit):
    assert M.check_time_stop(elapsed, limit) is False


def test_invalidation_needs_real_bools():
    assert M.check_invalidation(through_choch="yes",
                                fvg_mitigated=1)[0] is False
    assert M.check_invalidation(through_choch=True,
                                fvg_mitigated=True)[0] is True


# ------------------------------------------------------ evaluate (STATE 6)
def test_evaluate_valid_baseline():
    a = ev()
    assert a.breakeven and a.partials == ["tp1"] and a.new_sl == 100.0


@pytest.mark.parametrize("kw", [
    {"direction": True}, {"direction": 1.0}, {"entry_price": "100"},
    {"entry_price": -100, "stop": -105, "current_price": -94},
    {"entry_price": 0, "stop": -5, "current_price": 6},
    {"stop": 105}, {"current_price": INF}, {"current_price": NAN},
    {"stop": -5}])
def test_evaluate_corrupt_geometry_no_action(kw):
    a = ev(**kw)
    assert not a.breakeven and a.partials == [] and a.new_sl is None
    assert a.exit is None and not a.upgraded


@pytest.mark.parametrize("current_sl", [NAN, INF, "103", True, -50, 0])
def test_evaluate_junk_current_sl_never_moves_stop(current_sl):
    # NaN current_sl used to emit new_sl=nan; a junk-tight read
    # could also widen an owner stop it could not actually read.
    assert ev(current_sl=current_sl).new_sl is None


def test_evaluate_owner_stop_never_widened():
    # Profit-locked owner stop at 103: breakeven (100) and a weak
    # structure trail must not pull it back.
    a = ev(current_sl=103.0, structure_level=102.0)
    assert a.new_sl is None
    a = ev(current_sl=103.0, structure_level=110.0)
    assert a.new_sl == 109.0 or a.new_sl is None  # never below 103
    assert a.new_sl is None or a.new_sl > 103.0


def test_evaluate_trail_never_through_current_price():
    # Structure read above price (corrupt) put new_sl=109 with
    # price at 106 — an instant stop-out, not a trail.
    a = ev(structure_level=110.0)
    assert a.new_sl is None or a.new_sl < 106.0
    a = ev(direction=-1, entry_price=100, stop=105, current_price=94,
           structure_level=90.0,
           plan={**PLAN, "tp1": 95})
    assert a.new_sl is None or a.new_sl > 94.0


@pytest.mark.parametrize("kw", [
    {"elapsed_h1": "x"}, {"elapsed_h1": None}, {"elapsed_h1": NAN},
    {"elapsed_h1": True}, {"atr_ratio": "x"}, {"atr_ratio": INF},
    {"choch_extreme": "99", "fvg_mitigated": True},
    {"choch_extreme": INF, "fvg_mitigated": True},
    {"choch_extreme": NAN, "fvg_mitigated": True},
    {"structure_level": "110"}, {"structure_level": INF},
    {"already_taken": None}, {"already_taken": 123},
    {"atr": "2", "structure_level": 104}, {"atr": INF,
                                            "structure_level": 104}])
def test_evaluate_junk_fields_no_raise_no_fabrication(kw):
    a = ev(**kw)
    assert a.exit is None
    assert a.new_sl is None or (math.isfinite(a.new_sl)
                                and a.new_sl > 95.0)


@pytest.mark.parametrize("plan", [
    {"breakeven_at_r": "x"}, {"breakeven_at_r": -5},
    {"tp1": 105, "tp1_r": "x"}, {"tp1": 105, "tp1_r": -1,
                                 "tp1_pct": 0.5},
    {"tp1_pct": "x", "tp1": 105, "tp1_r": 1},
    {"tp1_pct": -1, "tp1": 105, "tp1_r": 1},
    {"trail_step_atr": "x"}, {"trail_step_atr": -5},
    {"trail_cap_price": "x"}, {"trail_cap_price": INF},
    {"time_stop_h1": "x"}, {"time_stop_h1": NAN},
    {"time_stop_h1": 0}, {"time_stop_h1": -5}, "junk", 123, None])
def test_evaluate_corrupt_plan_no_raise_bounded(plan):
    a = ev(plan=plan, structure_level=104.0, elapsed_h1=99,
           current_price=99.0)
    assert a.exit is None or a.exit == "time_stop"
    assert 0.0 <= a.remaining_pct <= 1.0
    assert a.new_sl is None or math.isfinite(a.new_sl)


def test_evaluate_corrupt_plan_fields_at_profit():
    a = ev(plan={"breakeven_at_r": -5}, current_price=99.0)
    assert a.breakeven is False and a.new_sl is None
    a = ev(plan={"trail_step_atr": -5}, structure_level=104.0)
    assert a.new_sl is None or a.new_sl <= 104.0


def test_evaluate_junk_profile_no_raise():
    prof = P.profile_for()
    for kw in [{"profile": prof, "elapsed_mgmt_bars": "x"},
               {"profile": prof, "best_r": "x"},
               {"profile": prof, "best_r": NAN},
               {"profile": prof, "tf_state": "junk"},
               {"profile": prof, "tf_state": {
                   "last_structure_event": "junk"}},
               {"profile": prof, "tf_state": {"last_structure_event": {
                   "kind": "choch", "direction": "x"}}},
               {"profile": "junk"},
               {"profile": prof, "elapsed_mgmt_bars": INF}]:
        a = ev(**kw)
        assert a.new_sl is None or math.isfinite(a.new_sl)


def test_evaluate_late_upgrade_junk_volume_bars():
    late = {**PLAN, "confirm_kind": "late", "upgraded": False}
    for kw in [{"bars_since_entry_m15": -5, "volume_ratio": 2},
               {"bars_since_entry_m15": 1, "volume_ratio": INF},
               {"bars_since_entry_m15": "x", "volume_ratio": 2},
               {"bars_since_entry_m15": 1, "volume_ratio": "x"}]:
        assert ev(plan=dict(late), **kw).upgraded is False


# ------------------------------------------------------------- profiles
def test_profile_for_junk_flags():
    assert P.profile_for(late_confirm="false").name != "late_high_vol"
    assert P.profile_for(high_vol=1).name != "late_high_vol"
    assert P.profile_for(clock_tf=None).name == "trend"
    assert P.profile_for(late_confirm=True).name == "late_high_vol"


@pytest.mark.parametrize("last,current", [
    ("x", 5), (1, NAN), (True, 5), (1.5, 5), (1, INF), (1, "5")])
def test_mgmt_clock_due_junk(last, current):
    assert P.mgmt_clock_due(clock_tf="H1", last_mgmt_bar=last,
                            current_mgmt_bar=current) is False


def test_mgmt_clock_due_valid():
    assert P.mgmt_clock_due(clock_tf="H1", last_mgmt_bar=None,
                            current_mgmt_bar=5) is True
    assert P.mgmt_clock_due(clock_tf="H1", last_mgmt_bar=4,
                            current_mgmt_bar=5) is True
    assert P.mgmt_clock_due(clock_tf="H1", last_mgmt_bar=5,
                            current_mgmt_bar=5) is False


@pytest.mark.parametrize("entry,current", [
    ("x", 5), (0, INF), (True, 5), (0, NAN), (0, 1e308), (1.5, 5)])
def test_elapsed_h1_junk_is_zero(entry, current):
    assert P.elapsed_h1_bars(clock_tf="H1", entry_mgmt_bar=entry,
                             current_mgmt_bar=current) == 0


def test_elapsed_h1_valid():
    assert P.elapsed_h1_bars(clock_tf="M5", entry_mgmt_bar=0,
                             current_mgmt_bar=24) == 2
    assert P.elapsed_h1_bars(clock_tf="D1", entry_mgmt_bar=0,
                             current_mgmt_bar=1) == 24


@pytest.mark.parametrize("elapsed,best", [
    ("x", 0), (99, NAN), (99, INF), (True, 0), (99, "0"), (None, 0)])
def test_progress_due_fail_closed(elapsed, best):
    assert P.progress_due(P.profile_for(), elapsed_h1_bars=elapsed,
                          best_r=best) is False


@pytest.mark.parametrize("floor,total,through", [
    ("x", 0, False), (100, NAN, False), (100, -INF, False),
    (INF, 0, False), (100, True, False), (100, 0, "yes")])
def test_drift_fail_closed(floor, total, through):
    # -inf current_total / inf floor used to trigger a drift exit.
    assert P.drift_triggered(P.profile_for(), entry_floor=floor,
                             current_total=total,
                             through_invalidation=through) is False


def test_progress_and_drift_valid():
    prof = P.profile_for()
    assert P.progress_due(prof, elapsed_h1_bars=99, best_r=0.0)
    assert P.drift_triggered(prof, entry_floor=100, current_total=80,
                             through_invalidation=False)


def test_structural_verdicts_junk():
    prof = P.profile_for()
    for kw in [{"direction": "x", "elapsed_mgmt_bars": 99, "best_r": 0},
               {"direction": 1, "elapsed_mgmt_bars": "x", "best_r": 0},
               {"direction": 1, "elapsed_mgmt_bars": 99, "best_r": NAN},
               {"direction": True, "elapsed_mgmt_bars": 99, "best_r": 0},
               {"direction": 1, "elapsed_mgmt_bars": INF, "best_r": 0}]:
        v = P.structural_verdicts(prof, **kw)
        assert v["stall"] is False and v["validity_expired"] is False
        assert v["structure_break"] is False
    v = P.structural_verdicts(None, direction=1, elapsed_mgmt_bars=1,
                              best_r=0)
    assert v["stall"] is False and v["preserve"] is False
    # -1.5 event direction truncated to -1 and faked a break.
    v = P.structural_verdicts(prof, direction=1, elapsed_mgmt_bars=1,
                              best_r=2, tf_state={
                                  "last_structure_event": {
                                      "kind": "choch",
                                      "direction": -1.5}})
    assert v["structure_break"] is False


def test_structural_verdicts_valid_break():
    v = P.structural_verdicts(P.profile_for(), direction=1,
                              elapsed_mgmt_bars=99, best_r=0.0,
                              tf_state={"last_structure_event": {
                                  "kind": "choch", "direction": -1,
                                  "ts": 1}})
    assert v["stall"] and v["structure_break"] and v["validity_expired"]


BMP = {"policy_id": "x", "policy_version": 1, "horizon": "intraday",
           "management_tf": "H1", "policy_params": {},
           "profile": P.profile_for(), "invalidation_price": 95.0}


@pytest.mark.parametrize("kw", [
    {"targets": ("x",)}, {"targets": (NAN, INF, -5, True, "105")},
    {"targets": "105"}, {"invalidation_price": "x"},
    {"invalidation_price": NAN}, {"invalidation_price": -5},
    {"policy_version": "x"}, {"policy_version": True},
    {"policy_params": None}, {"partial_tiers": (("x", 0.5),)},
    {"partial_tiers": ((1, NAN), (-1, 0.5), (2, 2.0), "junk")},
    {"tier_min_volume": "x"}, {"tier_min_volume": NAN},
    {"invalidation_terms": "abc"},
    {"sleeve_targets": ("x", NAN),
         "policy_params": {"partial_source": "sleeve_target_hierarchy"}}])
def test_build_management_plan_junk_is_json_safe(kw):
    import json
    plan = P.build_management_plan(**{**BMP, **kw})
    json.dumps(plan, allow_nan=False)  # declared plan must be JSON-safe
    targets = plan["partial_schedule"]["targets"]
    assert all(isinstance(t, float) and math.isfinite(t) and t > 0
               for t in targets)
    price = plan["invalidation"]["price"]
    assert price is None or (math.isfinite(price) and price > 0)


def test_build_management_plan_valid():
    plan = P.build_management_plan(**BMP, targets=(105.0, 110.0),
                                   partial_tiers=((1.0, 0.5),))
    assert plan["partial_schedule"]["targets"] == [105.0, 110.0]
    assert plan["partial_schedule"]["tiers"] == [[1.0, 0.5]]
    assert plan["invalidation"]["price"] == 95.0


@pytest.mark.parametrize("records", [
    [{"type": "management_verdict", "horizon": "intraday",
      "validity_window_bars": "x", "management_tf": "H1"}],
    [{"type": "management_verdict", "horizon": "intraday",
      "validity_window_bars": NAN, "management_tf": "H1"}],
    [{"type": "signal", "decision": "management",
      "context": "junk", "reason": "thesis_exit"}],
    "junk", 123, [None, {"type": "management_verdict",
                         "stall": "yes"}]])
def test_management_census_junk(records):
    out = P.management_census(records)
    for cell in out["by_horizon"].values():
        minutes = cell["validity_window_minutes"]
        assert minutes is None or math.isfinite(minutes)
        assert cell["stall"] == 0 or records[0].get("stall") is True


# -------------------------------------------------------- trend organ
def _frame(close_last=None):
    lows = [105, 104, 103, 102, 101, 100, 101, 102, 103, 104,
            105, 106, 107, 108, 109, 110, 111, 112, 113, 114]
    frame = pd.DataFrame({"high": [x + 2 for x in lows], "low": lows,
                          "close": [x + 1 for x in lows]})
    if close_last is not None:
        frame.loc[len(frame) - 1, "close"] = close_last
    return frame


def test_trend_valid_trail_and_choch():
    out = T.evaluate(_frame(), direction=1, current_stop=95,
                     mode="trail", bars_since_entry=10)
    assert out["action"] == "trail" and out["new_stop"] == 99.8
    out = T.evaluate(_frame(close_last=99.0), direction=1,
                     current_stop=95, mode="choch", bars_since_entry=10)
    assert out["action"] == "exit"


@pytest.mark.parametrize("kw", [
    {"direction": True}, {"direction": "1"}, {"direction": 1.0},
    {"current_stop": NAN}, {"current_stop": "95"},
    {"current_stop": None}, {"current_stop": INF},
    {"current_stop": -5}, {"current_stop": 0},
    {"current_stop": True}])
def test_trend_junk_direction_or_stop_holds(kw):
    # current_stop=-5/True/"95" trailed off a stop nobody read —
    # that move can widen the owner's real stop.
    args = {"direction": 1, "current_stop": 95, "mode": "trail",
                "bars_since_entry": 10}
    args.update(kw)
    out = T.evaluate(_frame(), **args)
    assert out["action"] == "hold" and out["new_stop"] is None


@pytest.mark.parametrize("bars", [True, "10", 10.0, INF, NAN, None])
def test_trend_choch_junk_bars_holds(bars):
    out = T.evaluate(_frame(close_last=99.0), direction=1,
                     current_stop=95, mode="choch",
                     bars_since_entry=bars)
    assert out["action"] == "hold"


@pytest.mark.parametrize("frame", [
    None, pd.DataFrame(), pd.DataFrame({"x": [1] * 20}),
    pd.DataFrame({"high": ["a"] * 20, "low": ["b"] * 20,
                  "close": ["c"] * 20}),
    [1, 2, 3], {"high": [1] * 20}, "junk", 123])
def test_trend_corrupt_frame_holds(frame):
    out = T.evaluate(frame, direction=1, current_stop=95,
                     mode="trail_choch", bars_since_entry=10)
    assert out["action"] == "hold" and out["new_stop"] is None


def test_confirmed_swings_corrupt_frame_empty():
    for frame in [None, pd.DataFrame(), [1, 2], "junk"]:
        hi, lo = T.confirmed_swings(frame)
        assert len(hi) == len(lo) == 0


# ------------------------------------------------- tick manager residual
def _tm_with_position():
    tm = TickManager()
    req = OrderRequest(symbol="XAUUSD", direction=1, volume=0.1,
                       stop_loss=95.0, targets=(110.0,), atr=2.0)
    tm.open(ticket=111, request=req, fill_price=100.0, entry_bar=0)
    return tm


def test_bank_leg_overflow_total_is_unknown_not_inf():
    tm = _tm_with_position()
    assert tm.bank_leg(111, volume=0.01, price=105, entry=100,
                       stop=95, pnl_money=1e308)
    assert tm.bank_leg(111, volume=0.01, price=105, entry=100,
                       stop=95, pnl_money=1e308)
    assert tm.position(111).banked_pnl is None


def test_apply_forged_huge_tier_does_not_burn_tiers():
    tm = _tm_with_position()
    tm.apply(111, TickAction(
        "partial", level=105, volume=0.01,
        reason="partial_tier_999999999999999999999"))
    pos = tm.position(111)
    assert pos.tiers_done <= 1
    assert pos.volume == pytest.approx(0.09)
