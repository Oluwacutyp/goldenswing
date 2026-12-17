"""Registered earners (owner order 2026-12-12): measured
composition shapes live in the registry and on desk-native
routes; MACD stays unregistered (measured -0.046R); killzone
session extension on; structure downside-filter evidence in
census recorded-only."""
from goldenswing.execution.census_reads import RECORDED_ONLY_REASONS
from goldenswing.execution.evidence_map import CENSUS_EVIDENCE_ONLY, PLAYBOOK_EVIDENCE
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
    ROUTE_NATIVE,
    spec_for,
)
from goldenswing.playbooks import (
    AbcdLooseBiasPlaybook,
    AbcdStrictM15Playbook,
    BreakerMidpointH1Playbook,
    BreakerMidpointM15Playbook,
    BreakerSeqPlaybook,
    BumpRunDnM5Playbook,
    BumpRunDnM15Playbook,
    DiamondDnM15Playbook,
    DiamondDnPlaybook,
    DoubleTopM15Playbook,
    DoubleTopPlaybook,
    KijunBouncePlaybook,
    MMDisplacementPlaybook,
    ObMidpointH1Playbook,
    ObMidpointM15Playbook,
    OwnerShapePlaybook,
    PennantM5Playbook,
    RectangleDnBiasPlaybook,
    RectangleDnH4Playbook,
    SweepReclaimAPlaybook,
    TriangleBreakDnH1Playbook,
    TriangleBreakDnM5Playbook,
    TriangleBreakDnM15Playbook,
    TripleTopM5Playbook,
    TwoTouchSeqPlaybook,
)
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.killzone_open import OPEN_SESSIONS

EARNERS = ("owner_shape", "owner_ema_dir", "breaker_seq", "two_touch_seq",
           "mm_displacement", "kijun_bounce", "double_top",
           "sweep_reclaim_a", "rectangle_dn_bias", "diamond_dn",
           "abcd_loose_bias",
           # Multi-TF pattern earners (patterns-mtf lane): H1
           # rectangle/diamond/abcd above not duplicated.
           "pennant_m5", "triple_top_m5", "bump_run_dn_m5",
           "triangle_break_dn_m5", "double_top_m15",
           "abcd_strict_m15", "triangle_break_dn_m15",
           "bump_run_dn_m15", "diamond_dn_m15",
           "triangle_break_dn_h1", "rectangle_dn_h4",
           "trend_breakout_hold", "trend_combined_choch",
           "trend_ema_bounce_trail")
OB_EARNERS = ("ob_midpoint_m15", "ob_midpoint_h1",
              "breaker_midpoint_m15", "breaker_midpoint_h1",
              # Roster lane +2 hierarchy-composed roster earners.
              "fvg_midline_hier", "killzone_hier",
              # Families lane +1 hierarchy-composed family earner.
              "auction_rejection_hier",
              # QM/levels lane +3 hierarchy-composed QM earners.
              "qm_m5_hier", "qm_m15_hier", "qm_m15_daily_hier",
              # Weakest lane: fvg_limit earns only on H4.
              "fvg_limit_h4",
              # Hierarchy lane: HTF bias -> setup -> LTF trigger.
              "macd_hier_m1", "cisd_ha_hier", "cloud_hier_m1",
              "cloud_ha_hier", "fib_hier_m1",
              # Hierarchy2 +4, deadcensus merge +3.
              "sweep_reversal_ha_hier", "inversion_hier_m1",
              "qm_m5_hier_m1", "owner_shape_ha_hier",
              "ifvg_hier_m1", "bpr_hier_m1", "rsi_div_counter_m1",
              "stochrsi_hier_m1",
              # Indicators lane +10.
              "rsi_cross_hier_m1", "rsi_50_hier_m1",
              "stoch_hier_m1", "cci_hier_m1", "vwap_hier_m1",
              "poc_hier_m1", "keltner_hier_m1",
              "bb_squeeze_hier_m1", "donchian_hier_m1",
              "adx_ha_hier",
              "supertrend_hier_m1",  # indicator-depth lane
              "ema_cross_hier_m1",  # indicator-depth lane
              "williams_hier_m1",  # indicator-depth lane
              "aroon_hier_m1",  # indicator-depth lane
              "sar_hier_m1",  # indicator-depth lane
              "hull_ha_hier",  # indicator-depth lane
              "roc_hier_m1",  # indicator-depth lane
              "tsi_hier_m1",  # indicator-depth lane
              "ao_hier_m1",  # indicator-depth lane
              "macd_hist_hier_m1",  # indicator-depth lane
              "bb_reversion_counter_m1",  # indicator-depth lane
              "pivot_hier_m1",  # indicator-depth lane
              "obv_ha_hier",  # indicator-depth lane
              # Candle-hier lane +17.
              "bearish_engulfing_h1_hier_m1", "tweezer_top_h1_hier", "bearish_engulfing_m15_hier_m1", "bearish_harami_m15_hier_m1", "bullish_engulfing_m15_ha_hier", "dark_cloud_m15_hier_m1", "hanging_man_m15_hier_m1", "marubozu_bearish_m15_hier_m1", "shooting_star_m15_hier_m1", "tweezer_top_m15_hier_m1", "ha_three_black_crows_h1_ha_hier", "ha_bearish_harami_m15_hier_m1", "ha_hanging_man_m15_hier_m1", "ha_inverted_hammer_m15_ha_hier", "ha_three_black_crows_m15_hier_m1", "ha_three_white_soldiers_m15_ha_hier", "ha_tweezer_top_m15_hier_m1",
              # Paul setups lane +4 additive earners.
              "rbs_ha_hier", "left_shoulder_h4_m1",
              "fresh_level_h4",
              "left_shoulder_retest_counter_m1",
              # Remeasure lane +4 m5_bos rescues.
              "qm_m5_hier_m5bos", "ifvg_hier_m5bos",
              "ha_bearish_harami_m15_hier_m5bos",
              "cci_hier_m5bos",
              # Entry-approach lane +6 rescues.
              "keltner_hier_m1close",
              "ha_bearish_harami_m15_hier_m1close",
              "bb_reversion_counter_m1close",
              "ifvg_hier_retest",
              "ha_bearish_harami_m15_hier_retest",
              "qm_m5_hier_retest")
CLASSES = (PennantM5Playbook, TripleTopM5Playbook,
           BumpRunDnM5Playbook, TriangleBreakDnM5Playbook,
           DoubleTopM15Playbook, AbcdStrictM15Playbook,
           TriangleBreakDnM15Playbook, BumpRunDnM15Playbook,
           DiamondDnM15Playbook, TriangleBreakDnH1Playbook,
           RectangleDnH4Playbook,
           OwnerShapePlaybook, BreakerSeqPlaybook,
           TwoTouchSeqPlaybook, MMDisplacementPlaybook,
           KijunBouncePlaybook, DoubleTopPlaybook,
           SweepReclaimAPlaybook, RectangleDnBiasPlaybook,
           DiamondDnPlaybook, AbcdLooseBiasPlaybook,
           ObMidpointM15Playbook, ObMidpointH1Playbook,
           BreakerMidpointM15Playbook, BreakerMidpointH1Playbook)


def test_registry_57_earners_native_macd_absent():
    assert len(PLAYBOOK_NAMES) == 139  # indicator-depth +13 = 125; qmlevels lane +3 qm hier earners = 112; families lane +1 auction_rejection_hier = 109; roster lane +2 hier earners = 108  # SMC-depth +1 bpr; hierarchy2 lane: +4 hierarchy earners  # Paul setups lane +4 additive = 129
    for name in EARNERS:
        spec = spec_for(name)
        assert spec is not None and spec.route == ROUTE_NATIVE
        assert spec.entry_thesis == "market"
        assert name in PLAYBOOK_EVIDENCE
    # Entry-approach lane: the M1-close rescues enter at the
    # BOS close (market thesis, declared in the registry);
    # every other OB earner rests a limit, retest forms
    # included.
    m1close = {"keltner_hier_m1close",
               "ha_bearish_harami_m15_hier_m1close",
               "bb_reversion_counter_m1close"}
    for name in OB_EARNERS:
        spec = spec_for(name)
        assert spec is not None and spec.route == ROUTE_NATIVE
        assert spec.entry_thesis == (
            "market" if name in m1close else "limit"), name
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
    # Facts-only contract is signal=None (census7a): a PRESENT
    # blank signal is refused as direction-disagreeing before
    # the evidence checks below are ever reached, so the
    # unmeasured-shape verdicts are judged on the setup facts.
    sig = None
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
    assert tuple(MT5Runner._EARNERS) == EARNERS + OB_EARNERS
    for name, (cls, clock) in MT5Runner._EARNERS.items():
        spec = spec_for(name)
        assert spec.playbook_class is cls
        assert spec.native_tf == clock


def test_mtf_pattern_clocks_and_no_duplicates():
    clocks = {"pennant_m5": "M5", "triple_top_m5": "M5",
              "bump_run_dn_m5": "M5",
              "triangle_break_dn_m5": "M5",
              "double_top_m15": "M15",
              "abcd_strict_m15": "M15",
              "triangle_break_dn_m15": "M15",
              "bump_run_dn_m15": "M15",
              "diamond_dn_m15": "M15",
              "triangle_break_dn_h1": "H1",
              "rectangle_dn_h4": "H4"}
    for name, tf in clocks.items():
        spec = spec_for(name)
        assert spec is not None and spec.route == ROUTE_NATIVE
        assert spec.native_tf == tf, (name, spec.native_tf)
    # Same family, different clocks coexist; H1 shapes once each.
    assert len(PLAYBOOK_NAMES) == len(set(PLAYBOOK_NAMES)) == 139  # qmlevels lane +3 qm hier earners = 112; families lane +1 auction_rejection_hier = 109; roster lane +2 hier earners = 108  # SMC-depth +1 bpr; hierarchy2 lane: +4 hierarchy earners  # Paul setups lane +4 additive = 129
    for name in ("rectangle_dn_bias", "diamond_dn",
                 "abcd_loose_bias"):
        assert PLAYBOOK_NAMES.count(name) == 1
