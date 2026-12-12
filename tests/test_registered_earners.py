"""Registered earners (owner order 2026-12-12): measured
composition shapes live in the registry and on desk-native
routes; MACD stays unregistered (measured -0.046R); killzone
session extension on; structure downside-filter evidence in
census recorded-only."""
from types import SimpleNamespace

from goldenswing.execution.census_reads import RECORDED_ONLY_REASONS
from goldenswing.execution.evidence_map import CENSUS_EVIDENCE_ONLY, PLAYBOOK_EVIDENCE
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
    ROUTE_NATIVE,
    spec_for,
)
from goldenswing.playbooks import (
    AbcdLooseBiasPlaybook,
    BreakerSeqPlaybook,
    DiamondDnPlaybook,
    DoubleTopPlaybook,
    KijunBouncePlaybook,
    MMDisplacementPlaybook,
    OwnerShapePlaybook,
    RectangleDnBiasPlaybook,
    SweepReclaimAPlaybook,
    TwoTouchSeqPlaybook,
)
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.killzone_open import OPEN_SESSIONS

EARNERS = ("owner_shape", "breaker_seq", "two_touch_seq",
           "mm_displacement", "kijun_bounce", "double_top",
           "sweep_reclaim_a", "rectangle_dn_bias", "diamond_dn",
           "abcd_loose_bias")
CLASSES = (OwnerShapePlaybook, BreakerSeqPlaybook,
           TwoTouchSeqPlaybook, MMDisplacementPlaybook,
           KijunBouncePlaybook, DoubleTopPlaybook,
           SweepReclaimAPlaybook, RectangleDnBiasPlaybook,
           DiamondDnPlaybook, AbcdLooseBiasPlaybook)


def test_registry_46_earners_native_macd_absent():
    assert len(PLAYBOOK_NAMES) == 46
    for name in EARNERS:
        spec = spec_for(name)
        assert spec is not None and spec.route == ROUTE_NATIVE
        assert spec.entry_thesis == "market"
        assert name in PLAYBOOK_EVIDENCE
    # Measured -0.046R: registering it would be bleeding.
    assert spec_for("macd_momentum") is None
    assert "macd_momentum" not in PLAYBOOK_NAMES


def test_earners_live_and_fail_closed_without_frames():
    import pandas as pd
    frame = pd.DataFrame(
        {"open": [1.0] * 400, "high": [1.1] * 400,
         "low": [0.9] * 400, "close": [1.0] * 400},
        index=pd.date_range("2026-01-01", periods=400,
                            freq="15min", tz="UTC"))
    for cls in CLASSES:
        pb = cls()
        assert pb.live is True
        assert pb.candidates(EngineContext(
            df=frame, states=[], years=0.0)) == []


def test_check_live_signal_rejects_unmeasured_shapes():
    ctx = EngineContext(df=None, states=[], years=0.0)
    sig = SimpleNamespace(live_context=None)
    # B grade never produced: strict A+-only is the shape.
    pb = SweepReclaimAPlaybook()
    ok, why = pb.check_live_signal(sig, ctx, {
        "entry": 100.0, "stop": 98.0, "target": 104.0,
        "direction": 1, "sweep_reclaim_a": {"grade": "B"}})
    assert not ok and "A+" in why
    # Conviction below advance threshold is a scanner regression.
    pb = BreakerSeqPlaybook()
    ok, why = pb.check_live_signal(sig, ctx, {
        "entry": 100.0, "stop": 98.0, "target": 103.0,
        "direction": 1,
        "breaker_seq": {"trigger": "breaker", "conviction": 2.0}})
    assert not ok and "conviction" in why
    # Retest entry measured negative, never produced.
    pb = MMDisplacementPlaybook()
    ok, why = pb.check_live_signal(sig, ctx, {
        "entry": 100.0, "stop": 98.0, "target": 103.0,
        "direction": 1,
        "mm_displacement": {"trigger": "mm2_retest"}})
    assert not ok and "displacement" in why
    # Chart-pattern downside earners are short-only; upside
    # mirrors measured dead, never produced.
    for cls, name in ((RectangleDnBiasPlaybook,
                       "rectangle_dn_bias"),
                      (DiamondDnPlaybook, "diamond_dn")):
        pb = cls()
        ok, why = pb.check_live_signal(sig, ctx, {
            "entry": 100.0, "stop": 98.0, "target": 103.0,
            "direction": 1, name: {"variant": name}})
        assert not ok and "short" in why
    # Wrong variant never produced (ungated rectangle != bias).
    pb = RectangleDnBiasPlaybook()
    ok, why = pb.check_live_signal(sig, ctx, {
        "entry": 100.0, "stop": 101.0, "target": 98.5,
        "direction": -1,
        "rectangle_dn_bias": {"variant": "rectangle_dn"}})
    assert not ok and "variant" in why
    # Double top is short-only.
    pb = DoubleTopPlaybook()
    ok, why = pb.check_live_signal(sig, ctx, {
        "entry": 100.0, "stop": 98.0, "target": 103.0,
        "direction": 1, "double_top": {"trigger": "double_top"}})
    assert not ok and "short" in why


def test_killzone_session_extension_on_off_gated():
    assert OPEN_SESSIONS == ("asia", "london", "overlap",
                             "newyork")
    assert "off" not in OPEN_SESSIONS


def test_structure_downside_filter_census_evidence():
    assert "internal_external_structure" in RECORDED_ONLY_REASONS
    assert "internal_external_structure" in CENSUS_EVIDENCE_ONLY
    assert "-0.104R" in RECORDED_ONLY_REASONS[
        "internal_external_structure"]


def test_runner_earner_routes_match_registry():
    from goldenswing.execution.mt5_runner import MT5Runner
    assert tuple(MT5Runner._EARNERS) == EARNERS
    for name, (cls, clock) in MT5Runner._EARNERS.items():
        spec = spec_for(name)
        assert spec.playbook_class is cls
        assert spec.native_tf == clock
