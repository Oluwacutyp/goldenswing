"""Geo4 slice B audit: invalidation/stop geometry hardening.

Chase cap fails closed on degenerate ATR/entry_ref, planned_stop
side/magnitude/buffer-default, profit-lock zone identity +
config caps, tightest effective stop, set_protection without
R-basis rewrite, narrative flag identity + side check, desks
plan side/direction/magnitude, judgment/management magnitude +
epsilon envelope, tick adopt/layer/modify envelope, management
trail never wider than the fill stop, duplicate partials,
funnel eligible identity + geometry classify, entry-gate
fingerprint distinctness + cooldown unknown-trigger.
"""
import pytest

from goldenswing.backtest.harness import ExitConfig
from goldenswing.execution import desks
from goldenswing.execution.entry_gates import EntryGate, signal_fingerprint
from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.funnel import classify_reason, verdict_blocks
from goldenswing.execution.judgment import DecisionStructure, verdict_from_structure
from goldenswing.execution.mt5 import select_order_type
from goldenswing.execution.tick_manager import TickAction, TickConfig, TickManager
from goldenswing.live.management import (
    compute_trailing_stop,
    evaluate_management,
    plan_management,
    remaining_after_partials,
)

NAN, INF = float("nan"), float("inf")


def req(**kw):
    base = {"symbol": "XAUUSD", "direction": 1, "volume": 0.01,
            "stop_loss": 3690.0, "entry_ref": 3700.0, "atr": 10.0,
            "targets": [3720.0]}
    base.update(kw)
    return OrderRequest(**base)


def opened(zone=None, cfg=None):
    tm = TickManager(tick=cfg) if cfg else TickManager()
    tm.open(ticket=1, request=req(), fill_price=3700.0, entry_bar=0,
            entry_zone=zone)
    return tm


# ------------------------------------------------------------ chase cap
def test_chase_cap_valid_atr_still_rests_limit():
    kind, level, _ = select_order_type(
        direction=1, price=3800.0, entry_ref=3700.0, atr=10.0,
        intent_family="market")
    assert (kind, level) == ("limit", 3700.0)
    kind, _, _ = select_order_type(
        direction=1, price=3704.0, entry_ref=3700.0, atr=10.0,
        intent_family="market")
    assert kind == "market"  # inside the cap: continuation


@pytest.mark.parametrize("atr", [NAN, 0.0, "10", -10.0, 1e308, True])
def test_chase_degenerate_atr_no_unlimited_market(atr):
    kind, level, why = select_order_type(
        direction=1, price=3800.0, entry_ref=3700.0, atr=atr,
        intent_family="market")
    assert kind == "limit" and level == 3700.0
    assert "unmeasurable" in why
    kind, level, _ = select_order_type(
        direction=-1, price=3600.0, entry_ref=3700.0, atr=atr,
        intent_family="market")
    assert kind == "limit" and level == 3700.0


def test_chase_missing_entry_ref_market_intent_refused():
    kind, _, _ = select_order_type(
        direction=1, price=3800.0, entry_ref=0.0, atr=10.0,
        intent_family="market")
    assert kind == "invalid"
    # Legacy no-level fallback (limit/None intent) is pinned.
    kind, _, _ = select_order_type(
        direction=1, price=2030.0, entry_ref=0.0, atr=10.0)
    assert kind == "market"


def test_chase_qm_skip_bucket_degenerate_atr_invalid():
    kind, _, _ = select_order_type(
        direction=1, price=3701.0, entry_ref=3700.0, atr=10.0,
        intent_family="limit", chase_skip_atr=0.25)
    assert kind == "invalid"  # measured bucket, valid ATR
    kind, _, _ = select_order_type(
        direction=1, price=3701.0, entry_ref=3700.0, atr=NAN,
        intent_family="limit", chase_skip_atr=0.25)
    assert kind == "invalid"  # bucket cannot be ruled out
    # Not past entry: the bucket does not bind, degenerate ATR
    # alone does not invalidate a pullback limit.
    kind, _, _ = select_order_type(
        direction=1, price=3690.0, entry_ref=3700.0, atr=NAN,
        intent_family="limit", chase_skip_atr=0.25)
    assert kind == "stop"


# ------------------------------------------------------------ planned_stop
def test_planned_stop_normal_and_buffer_default():
    assert TickManager.planned_stop(req()) == 3687.5
    ex = ExitConfig()
    ex.stop_buffer_atr = -1.0  # mutated after construction
    assert TickManager.planned_stop(req(), exits=ex) == 3687.5
    ex.stop_buffer_atr = NAN
    assert TickManager.planned_stop(req(), exits=ex) == 3687.5
    # Explicit zero buffer stays honoured.
    assert TickManager.planned_stop(
        req(), exits=ExitConfig(stop_buffer_atr=0.0)) == 3690.0


@pytest.mark.parametrize("kw", [
    {"atr": NAN}, {"atr": "10"}, {"atr": 0.0}, {"atr": -5.0},
    {"atr": True}, {"atr": 1e308},
    {"stop_loss": 3750.0},          # wrong side of entry_ref
    {"stop_loss": 3700.0},          # stop == entry
    {"stop_loss": 3699.9999999},    # epsilon stop
    {"stop_loss": 1.0},             # magnitude: ~100% away
    {"stop_loss": 1e308}, {"stop_loss": 1e-300, "atr": 0.0},
])
def test_planned_stop_degenerate_refused(kw):
    assert TickManager.planned_stop(req(**kw)) == 0.0


def test_planned_stop_short_mirror():
    assert TickManager.planned_stop(req(
        direction=-1, stop_loss=3710.0)) == 3712.5
    assert TickManager.planned_stop(req(
        direction=-1, stop_loss=3650.0)) == 0.0


# ------------------------------------------------------------ profit lock
def test_profit_lock_zone_below_entry_suppressed_not_burned():
    cfg = TickConfig(breakeven_trigger_r=99.0)
    tm = opened(zone=(3680.0, 3699.0), cfg=cfg)
    mods = [a for a in tm.on_tick(1, 3715.0)
            if a.kind == "modify_sl"]
    assert not mods or mods[0].level >= 3700.0
    assert tm.profit_lock_state(1)["done"] is False


def test_profit_lock_far_zone_ignored_still_locks():
    cfg = TickConfig(breakeven_trigger_r=99.0)
    tm = opened(zone=(3600.0, 3650.0), cfg=cfg)
    mods = [a for a in tm.on_tick(1, 3715.0)
            if a.kind == "modify_sl"]
    assert mods and mods[0].level >= 3700.0


def test_profit_lock_normal_zone_cap_unchanged():
    cfg = TickConfig(breakeven_trigger_r=99.0)
    tm = opened(zone=(3695.0, 3705.0), cfg=cfg)
    mods = [a for a in tm.on_tick(1, 3715.0)
            if a.kind == "modify_sl"]
    assert mods and mods[0].level == pytest.approx(3704.375)


def test_profit_lock_config_caps():
    assert TickConfig(profit_lock_trigger_r=0.0) \
        .profit_lock_trigger_r == 1.0
    assert TickConfig(profit_lock_fraction_of_risk=1e6) \
        .profit_lock_fraction_of_risk == 2.0
    tm = opened(cfg=TickConfig(profit_lock_trigger_r=0.0,
                               breakeven_trigger_r=99.0))
    mods = [a for a in tm.on_tick(1, 3695.0)
            if a.kind == "modify_sl"]
    assert not mods  # not armed underwater
    tm = opened(cfg=TickConfig(profit_lock_fraction_of_risk=1e6,
                               breakeven_trigger_r=99.0))
    mods = [a for a in tm.on_tick(1, 3715.0)
            if a.kind == "modify_sl"]
    assert not mods or mods[0].level < 3715.0
    # Mutated after construction: use-time caps re-apply.
    cfg = TickConfig(breakeven_trigger_r=99.0)
    object.__setattr__(cfg, "profit_lock_fraction_of_risk", 1e6)
    tm = opened(cfg=cfg)
    mods = [a for a in tm.on_tick(1, 3715.0)
            if a.kind == "modify_sl"]
    assert not mods or mods[0].level < 3715.0


# ------------------------------------------------- effective / protection
def test_effective_stop_tightest_governs():
    tm = TickManager()
    tm.adopt(ticket=1, symbol="XAUUSD", direction=1, volume=0.1,
             entry_price=100.0, sl=95.0)
    tm.apply(1, TickAction("modify_sl", level=105.0, reason="trail"))
    tm.note_external_stop(1, 96.0)  # external widen
    assert tm.effective_stop(1) == 105.0
    acts = tm.on_tick(1, 102.0)
    assert any(a.kind == "stop_hit" for a in acts)


def test_apply_envelope_and_widen_refused():
    tm = TickManager()
    tm.adopt(ticket=1, symbol="XAUUSD", direction=1, volume=0.1,
             entry_price=100.0, sl=95.0)
    tm.apply(1, TickAction("modify_sl", level=90.0, reason="trail"))
    assert tm.effective_stop(1) == 95.0
    tm.apply(1, TickAction("modify_sl", level=1e308, reason="trail"))
    assert tm.effective_stop(1) == 95.0


def test_set_protection_keeps_risk_basis():
    tm = TickManager()
    pos = tm.adopt(ticket=1, symbol="XAUUSD", direction=1,
                   volume=0.1, entry_price=100.0, sl=95.0)
    assert tm.set_protection(1, sl=97.0) is True
    assert pos.risk_price == 5.0 and pos.invalidation == 95.0
    assert tm.effective_stop(1) == 97.0


def test_set_protection_naked_establishes_basis():
    tm = TickManager()
    pos = tm.adopt(ticket=1, symbol="XAUUSD", direction=1,
                   volume=0.1, entry_price=100.0, sl=None)
    assert tm.set_protection(1, sl=95.0) is True
    assert pos.risk_price == 5.0 and pos.invalidation == 95.0
    assert tm.set_protection(1, sl=90.0) is False  # never widen


@pytest.mark.parametrize("sl", [100.0, 99.9999999, 1e308, 1.0])
def test_set_protection_degenerate_refused(sl):
    tm = TickManager()
    tm.adopt(ticket=1, symbol="XAUUSD", direction=1, volume=0.1,
             entry_price=100.0, sl=None)
    assert tm.set_protection(1, sl=sl) is False
    assert tm.protection_refusal(1)


def test_set_protection_widen_refused():
    tm = TickManager()
    tm.adopt(ticket=1, symbol="XAUUSD", direction=1, volume=0.1,
             entry_price=100.0, sl=105.0)
    assert tm.set_protection(1, sl=96.0) is False


# ------------------------------------------------------------ layers/adopt
def test_add_layer_degenerate_refused():
    tm = TickManager()
    tm.adopt(ticket=1, symbol="XAUUSD", direction=1, volume=0.1,
             entry_price=100.0, sl=95.0)
    assert tm.add_layer(1, entry=100.0, volume=0.01,
                        sl=99.9999999) is None
    assert tm.add_layer(1, entry=100.0, volume=1e308,
                        sl=1.0) is None
    assert tm.add_layer(1, entry=100.0, volume=0.01,
                        sl=40.0) is None  # >50% adverse
    assert tm.add_layer(1, entry=101.0, volume=0.01,
                        sl=96.0) is not None
    assert tm.position(1).volume == pytest.approx(0.11)


def test_adopt_huge_stop_is_naked_not_governing():
    tm = TickManager()
    pos = tm.adopt(ticket=1, symbol="XAUUSD", direction=1,
                   volume=0.1, entry_price=3700.0, sl=1e308)
    assert tm.effective_stop(1) != 1e308
    assert pos.risk_price == 0.0
    assert tm.on_tick(1, 3700.0) == []


def test_adopt_degenerate_entry_volume_raise():
    for kw in ({"entry_price": 1e308}, {"entry_price": 1e-300},
               {"volume": 1e308}, {"volume": 0.0}):
        base = {"ticket": 1, "symbol": "X", "direction": 1,
                "volume": 0.1, "entry_price": 100.0, "sl": 95.0}
        base.update(kw)
        with pytest.raises(ValueError):
            TickManager().adopt(**base)


# ------------------------------------------------------------ narrative
def test_narrative_flag_identity_and_side():
    tm = TickManager()
    tm.adopt(ticket=1, symbol="XAUUSD", direction=1, volume=0.1,
             entry_price=100.0, sl=95.0)
    tm.attach_narrative_plan(1, {"x": 1}, choch_extreme=90.0,
                             fvg={"top": 95.0, "bottom": 94.0})
    assert tm.check_narrative_invalidation(
        1, 89.0, fvg_mitigated="false") is False
    assert tm.check_narrative_invalidation(
        1, 89.0, fvg_mitigated=True) is True
    tm.attach_narrative_plan(1, {"x": 1}, choch_extreme=110.0,
                             fvg=None)
    assert tm.check_narrative_invalidation(1, 100.0) is False


# ------------------------------------------------------------ desks
def test_desks_build_plan_geometry():
    assert desks._build_plan(
        "swing", 1, 3700.0, 3710.0, None, "x", None).plan is None
    assert desks._build_plan(
        "swing", True, 3700.0, 3690.0, None, "x", None).plan is None
    assert desks._build_plan(
        "swing", 1, 3700.0, 1.0, None, "x", None).plan is None
    assert desks._build_plan(
        "swing", 1, 3700.0, 3699.9999999, None, "x",
        None).plan is None
    ev = desks._build_plan("swing", 1, 3700.0, 3690.0, None,
                           "x", None)
    assert ev.plan is not None and ev.plan["dir"] == 1


def test_desks_stop_for_direction():
    state = {"volatility": {"atr": 10.0},
             "swings": {"confirmed_high": {"price": 3710.0},
                        "confirmed_low": {"price": 3690.0}}}
    assert desks._stop_for(state, 0, 3700.0, 1.0, 3.0) is None
    assert desks._stop_for(state, True, 3700.0, 1.0, 3.0) is None
    assert desks._stop_for(state, 1, 3700.0, 1.0, 3.0) == 3688.5


# ------------------------------------------------------------ judgment
def _verdict(entry, stop, target=3720.0):
    st = DecisionStructure(
        reads=[("displacement", 1, "x"), ("confluence", 1, "y")],
        target_level=target)
    return verdict_from_structure(
        st, {"direction": 1, "entry": entry, "stop": stop})


@pytest.mark.parametrize("entry,stop", [
    (1e307, 9e306), (1e-300, 5e-301), (3700.0, 3700.0),
    (3700.0, "3690"), (3700.0, 3699.9999999), (3700.0, 3710.0),
])
def test_judgment_degenerate_geometry_abstains(entry, stop):
    assert _verdict(entry, stop)["decision"] == "abstain"


def test_judgment_normal_geometry_judges():
    v = _verdict(3700.0, 3690.0)
    assert v["decision"] in ("take", "abstain")
    assert v["reason_category"] != 3 or v["decision"] == "take"


# ------------------------------------------------------------ management
@pytest.mark.parametrize("entry,stop", [
    (1e307, 9e306), (1e-300, 5e-301), (3700.0, 3699.9999999),
    (3700.0, 3710.0),
])
def test_management_plan_degenerate_invalid(entry, stop):
    plan = plan_management(direction=1, entry_price=entry, stop=stop)
    assert plan.tp1 is None


def test_management_plan_bool_direction_invalid():
    plan = plan_management(direction=True, entry_price=3700.0,
                           stop=3690.0)
    assert plan.tp1 is None
    plan = plan_management(direction=1, entry_price=3700.0,
                           stop=3690.0)
    assert plan.tp1 == 3710.0


def test_management_trail_never_wider_than_fill_stop():
    act = evaluate_management(
        plan={"breakeven_at_r": 99.0, "trail_step_atr": 0.5,
              "time_stop_h1": 12},
        direction=1, entry_price=3700.0, stop=3690.0,
        current_price=3720.0, elapsed_h1=1, atr=10.0,
        structure_level=3660.0, current_sl=3600.0)
    assert act.new_sl is None or act.new_sl >= 3690.0
    act = evaluate_management(
        plan={"breakeven_at_r": 1.0, "trail_step_atr": 0.5,
              "time_stop_h1": 12},
        direction=1, entry_price=3700.0, stop=3690.0,
        current_price=3720.0, elapsed_h1=1, atr=10.0,
        structure_level=3715.0, current_sl=3690.0)
    assert act.new_sl is not None and 3690.0 < act.new_sl < 3720.0


def test_management_trailing_and_partials():
    assert compute_trailing_stop(
        direction=1, current_sl=3690.0, structure_level=3715.0,
        atr=NAN, trail_step_atr=0.5) == 3690.0
    assert remaining_after_partials(
        {"tp1_pct": 0.5}, ["tp1", "tp1"]) == 0.5
    assert remaining_after_partials(
        {"tp1_pct": 0.5, "tp2_pct": 0.25},
        ["tp1", "tp2", "tp1"]) == 0.25


# ------------------------------------------------------------ funnel/gates
def test_funnel_eligible_identity_and_geometry_classify():
    vb = verdict_blocks(analytical="qualified", eligible="false")
    assert vb["execution"]["eligible"] is False
    vb = verdict_blocks(analytical="qualified", eligible=True)
    assert vb["execution"]["eligible"] is True
    assert classify_reason(
        "geometry floor: invalidation inside noise") \
        == "risk.geometry"


def test_entry_gates_fingerprint_distinct():
    assert signal_fingerprint("pb", 1, NAN, NAN) \
        != signal_fingerprint("pb", 1, "x", INF)
    assert signal_fingerprint("pb", 1, 3700.004, 3699.996) \
        != signal_fingerprint("pb", 1, 3700.0, 3700.0)
    # Pinned shapes unchanged.
    assert signal_fingerprint("pb", 1, NAN, INF) \
        == "pb:+1:invalid:invalid"
    assert signal_fingerprint("pb", 1, 2000.0, 1990.0) \
        == "pb:+1:2000.000:1990.000"


def test_entry_gates_cooldown_unknown_trigger_no_lift():
    gate = EntryGate()
    gate.record_close(1_700_000_000.0, False, setup_key="S",
                      trigger_key="")
    ok, _ = gate.check_new_entry(1_700_000_010.0, "fp",
                                 setup_key="S", trigger_key="T")
    assert ok is False
    # Known last trigger + new trigger still revalidates.
    gate = EntryGate()
    gate.record_close(1_700_000_000.0, False, setup_key="S",
                      trigger_key="T1")
    ok, why = gate.check_new_entry(1_700_000_010.0, "fp",
                                   setup_key="S", trigger_key="T2")
    assert ok is True and why == "revalidated"
