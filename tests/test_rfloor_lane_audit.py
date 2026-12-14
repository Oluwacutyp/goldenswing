"""r_floor target-extension lane audit (owner live 2026-12-14).

Live: triangle_break_dn_m15 SHORT entry 3680.89 stop 3691.85
target 3664.44 refused r_floor 1.47R net < 1.50R, while the
same card's census carried a head_shoulders target 3659.45
and a double_bottom neckline 3658.57 — real levels beyond the
first target the planner never used.  Desk proposed, order
path refused: planner/order disagreement.
"""
from goldenswing.live.shared_mechanisms import assess_r_floor

ENTRY, STOP, TARGET = 3680.89, 3691.85, 3664.44
HS_TARGET, DB_NECKLINE = 3659.45, 3658.57
SPREAD = 0.24


def _assess(**kw):
    base = {"entry_fill": ENTRY, "stop": STOP, "direction": -1,
            "targets": [TARGET], "spread": SPREAD}
    base.update(kw)
    return assess_r_floor(**base)


def test_owner_numbers_refuse_without_extension():
    res = _assess()
    assert res["decision"] == "refuse"
    assert abs(res["first_net_r"] - 1.47) < 0.02


def test_owner_numbers_extend_to_census_level():
    res = _assess(extension_levels=[
        (HS_TARGET, "census head_shoulders target"),
        (DB_NECKLINE, "census double_bottom neckline")])
    assert res["decision"] == "plan_further"
    assert res["planned_target"] == HS_TARGET
    assert res["planned_net_r"] >= 1.50
    assert "head_shoulders" in res["extension_source"]
    assert "3659.45" in res["reason"]


def test_extension_never_invents_or_uses_junk():
    for junk in ([(float("nan"), "x")], [("3659.45", "x")],
                 [(True, "x")], [(3700.0, "wrong side")],
                 [(3666.0, "nearer than first target")],
                 [(3664.2, "beyond but still sub-floor")],
                 [None], ["junk"], [{}]):
        res = _assess(extension_levels=junk)
        assert res["decision"] == "refuse", junk


def test_extension_dict_shape_and_source_named():
    res = _assess(extension_levels=[
        {"level": HS_TARGET,
         "source": "census head_shoulders target"}])
    assert res["decision"] == "plan_further"
    assert res["extension_source"] == \
        "census head_shoulders target"


def test_non_marginal_miss_never_extends():
    # Ticket 646323819 shape: first leg 0.94R is not a
    # near-miss; an unrelated level must not rescue it.
    res = assess_r_floor(
        entry_fill=3783.4, stop=3786.0, direction=-1,
        targets=[3780.9], spread=0.05,
        extension_levels=[(3775.0, "census range_low")])
    assert res["decision"] == "refuse"


def test_declared_further_target_still_wins():
    res = _assess(targets=[TARGET, 3650.0],
                  extension_levels=[(HS_TARGET, "census")])
    assert res["decision"] == "plan_further"
    assert res["planned_target"] == 3650.0
    assert not res.get("extension_source")


def test_runner_collects_owner_census_levels():
    from types import SimpleNamespace

    from goldenswing.execution.mt5_runner import MT5Runner

    census = {"chart_patterns": {"active": [
        {"kind": "double_bottom", "direction": 1,
         "status": "broken", "neckline": DB_NECKLINE,
         "target": 3675.87},
        {"kind": "head_shoulders", "direction": -1,
         "status": "broken", "neckline": 3703.54,
         "target": HS_TARGET},
        {"kind": "double_top", "direction": -1,
         "status": "broken", "neckline": 3704.04,
         "target": 3692.83}], "event": None},
        "premium_discount": {"range_low": 3658.57,
                             "range_high": 3730.43, "eq": 3694.5},
        "breaker_blocks": {"freshest": [
            {"level": 3702.68, "top": 3704.95,
             "bottom": 3700.41}]},
        "mitigation_blocks": {"freshest": []}}
    fake = SimpleNamespace(
        _census_for_record=lambda **kw: census,
        _zone_dicts=list,
        _opposing_dict=lambda d: None,
        _swallow_note=lambda *a: None)
    pb = SimpleNamespace(name="triangle_break_dn_m15")
    sig = SimpleNamespace(direction=-1, live_context={})
    levels = MT5Runner._r_floor_extension_levels(fake, pb, sig)
    res = _assess(extension_levels=levels)
    assert res["decision"] == "plan_further"
    assert res["planned_target"] == HS_TARGET
    assert "head_shoulders" in res["extension_source"]


def test_desk_shares_planned_geometry_verdict():
    from goldenswing.execution.consolidated_desk import (
        DeskProposal,
        classify_trade_risk,
    )
    # TP1 sub-floor, TP2 clears: order path plans further,
    # desk must not flag tp1_below_floor.
    proposal = DeskProposal(
        playbook="triangle_break_dn_m15", direction=-1,
        entry=ENTRY, stop=STOP, tp1=TARGET, tp2=HS_TARGET,
        invalidation=f"close beyond {STOP}")
    risk = classify_trade_risk(proposal)
    assert "tp1_below_floor" not in risk.factors
    # No rung clears: factor stands.
    proposal2 = DeskProposal(
        playbook="triangle_break_dn_m15", direction=-1,
        entry=ENTRY, stop=STOP, tp1=3666.0,
        invalidation=f"close beyond {STOP}")
    assert "tp1_below_floor" in \
        classify_trade_risk(proposal2).factors


def test_first_target_clearing_unchanged():
    res = assess_r_floor(entry_fill=ENTRY, stop=STOP,
                         direction=-1, targets=[3659.45],
                         spread=SPREAD,
                         extension_levels=[(3600.0, "census")])
    assert res["decision"] == "trade"
    assert res["planned_target"] == 3659.45
