"""Pin the registry and standing rules.

- Executing (139 registered + 2 connected routes = 141 live
  order paths): ALL registered playbooks — there is NO shadow
  tier (owner order 2026-12-10: no shadow means no shadow, under
  any name — not a grading tier, not a holding pen, not "flagged
  off").  A playbook is live and trading, or it is being fixed
  while staying live.  The 7 live H1-roster playbooks in
  signal-path order (sweep_reversal, fvg_midline, trendline_retest,
  fvg_limit, killzone_open, judas_swing, range_sweep_reclaim),
  then the scheduled families and the native-clock playbooks
  (qm_m5, qm_m15, qm_m15_daily, levels_h4_sup_buy, qm_d1,
  levels_qm, fvg_edge_m15, owner_shape, breaker_seq,
  two_touch_seq, mm_displacement, kijun_bounce, double_top,
  sweep_reclaim_a, rectangle_dn_bias, diamond_dn,
  abcd_loose_bias, trend_breakout_hold, trend_combined_choch,
  trend_ema_bounce_trail) — all live=True, including the ten
  playbooks the ROSTER/TREND audits had demoted (inversion,
  turtle_soup, v_reversal, retracement_trap, order_block,
  range_qm, range_mean_reversion, range_compression_breakout,
  narrative, trend_momentum_acceleration): their edges are still
  unrestored and their fix work is still open, but they trade
  live while it runs.
  FUNNEL §3 (2026-10-23): EXECUTE_PLAYBOOK_NAMES is DERIVED from
  the one playbook registry; the four range playbooks were
  missing from the hand-maintained list (14), which made them
  unkillable via Telegram and silently dropped their persisted
  kill entries — the registry derivation is the fix, and this
  test pins the full roster (64 at the FUNNEL fix, 125 after
  the 2026-12-12/13 measured-earner registrations).
- No shadow tier exists.  A playbook leaves execution only via
  the per-playbook kill switch (``disabled_playbooks``), an
  operator control — never silently, never by a rule.
- Hard veto stays OFF globally (HARD_VETO_ENABLED is False).
- AMD missed-manipulation fallback still exists.
- Session/timeframe mapping still exists (killzones, M15/M30 entry).
"""
from goldenswing.execution.mt5_config import EXECUTE_PLAYBOOK_NAMES
from goldenswing.features.phases import _fallback_manipulation
from goldenswing.live.hierarchy import HARD_VETO_ENABLED
from goldenswing.playbooks import (
    FVGLimitPlaybook,
    FVGMidlinePlaybook,
    InversionPlaybook,
    JudasSwingPlaybook,
    KillzoneOpenPlaybook,
    LevelsQMPlaybook,
    NarrativePlaybook,
    OrderBlockPlaybook,
    QMD1Playbook,
    QMM5Playbook,
    RangeCompressionBreakoutPlaybook,
    RangeMeanReversionPlaybook,
    RangeQMPlaybook,
    RangeSweepReclaimPlaybook,
    RetracementTrapPlaybook,
    SweepReversalPlaybook,
    TrendlineRetestPlaybook,
    TrendMomentumAccelerationPlaybook,
    TurtleSoupPlaybook,
    VReversalPlaybook,
)
from goldenswing.reader import session_timeframes


def test_full_roster_executes_and_is_live():
    """All 139 registered playbooks execute and are live — no
    shadow tier (owner order 2026-12-10)."""
    assert tuple(EXECUTE_PLAYBOOK_NAMES) == (
        "sweep_reversal", "fvg_midline", "trendline_retest", "fvg_limit",
        "inversion",
        "killzone_open", "judas_swing",
        "turtle_soup", "v_reversal",
        "retracement_trap", "order_block",
        "range_sweep_reclaim",
        "range_qm", "range_mean_reversion",
        "range_compression_breakout", "narrative",
        # Pass 7a: the volatility-expansion family joins the
        # registry (see tests/test_vol_expansion.py).
        "vol_expansion_escape", "vol_failed_expansion",
        # Pass 7b: the trend/momentum family
        # (see tests/test_trend_momentum.py).
        "trend_impulse_pullback", "trend_momentum_acceleration",
        # Pass 7c: the auction/value family
        # (see tests/test_auction_value.py).
        "auction_value_acceptance", "auction_value_rejection",
        "auction_lvn_traversal",
        # Pass 7d: the mean reversion family
        # (see tests/test_mean_reversion.py).
        "mean_reversion_extension_fade",
        "mean_reversion_failed_continuation",
        # Pass 7e: the session / opening range family
        # (see tests/test_session_range.py).
        "session_opening_breakout", "session_opening_failure",
        "session_drive_reversal", "session_asia_sweep",
        # Desk lane: three new strategies join the registry
        # (see tests/test_gs_desk.py).
        "qm_m5", "qm_m15", "qm_m15_daily",
        "levels_h4_sup_buy", "qm_d1",
        # Levels H4 QM Buy M15 (see tests/test_gs_levels_qm.py).
        "levels_qm",
        # FvgGold entry shape on M15 (see tests/test_fvg_edge_m15.py).
        "fvg_edge_m15",
        # Registered earners 2026-12-12 (owner order: nothing for
        # decorations) — measured composition shapes, desk-native.
        "owner_shape",
        # Owner-method lane 2026-12-12: his EMA200 H1+M15
        # direction on owner-shape triggers (registry 106).
        "owner_ema_dir", "breaker_seq", "two_touch_seq",
        "mm_displacement", "kijun_bounce", "double_top",
        "sweep_reclaim_a",
        # Chart-pattern sheet earners 2026-12-12.
        "rectangle_dn_bias", "diamond_dn", "abcd_loose_bias",
        # Multi-TF pattern earners 2026-12-12 (pattern x TF).
        "pennant_m5", "triple_top_m5", "bump_run_dn_m5",
        "triangle_break_dn_m5", "double_top_m15",
        "abcd_strict_m15", "triangle_break_dn_m15",
        "bump_run_dn_m15", "diamond_dn_m15",
        "triangle_break_dn_h1", "rectangle_dn_h4",
        "trend_breakout_hold", "trend_combined_choch",
        "trend_ema_bounce_trail", "ob_midpoint_m15",
        "ob_midpoint_h1", "breaker_midpoint_m15",
        "breaker_midpoint_h1",
        # Roster/families/QM hierarchy earners 2026-12-12/13
        # (registry 106 -> 112).
        "fvg_midline_hier", "killzone_hier",
        "auction_rejection_hier", "qm_m5_hier", "qm_m15_hier",
        "qm_m15_daily_hier",
        # Hierarchy / indicator / candle earners 2026-12-12
        # (registry 64 -> 105).
        "fvg_limit_h4", "macd_hier_m1", "cisd_ha_hier",
        "cloud_hier_m1", "cloud_ha_hier", "fib_hier_m1",
        "sweep_reversal_ha_hier", "inversion_hier_m1",
        "qm_m5_hier_m1", "owner_shape_ha_hier", "ifvg_hier_m1",
        "bpr_hier_m1", "rsi_div_counter_m1", "stochrsi_hier_m1",
        "rsi_cross_hier_m1", "rsi_50_hier_m1", "stoch_hier_m1",
        "cci_hier_m1", "vwap_hier_m1", "poc_hier_m1",
        "keltner_hier_m1", "bb_squeeze_hier_m1",
        "donchian_hier_m1", "adx_ha_hier",
        # Indicator-depth earners 2026-12-12 (registry
        # 112 -> 125).
        "supertrend_hier_m1", "ema_cross_hier_m1",
        "williams_hier_m1", "aroon_hier_m1", "sar_hier_m1",
        "hull_ha_hier", "roc_hier_m1", "tsi_hier_m1",
        "ao_hier_m1", "macd_hist_hier_m1",
        "bb_reversion_counter_m1", "pivot_hier_m1",
        "obv_ha_hier",
        "bearish_engulfing_h1_hier_m1", "tweezer_top_h1_hier",
        "bearish_engulfing_m15_hier_m1",
        "bearish_harami_m15_hier_m1",
        "bullish_engulfing_m15_ha_hier", "dark_cloud_m15_hier_m1",
        "hanging_man_m15_hier_m1", "marubozu_bearish_m15_hier_m1",
        "shooting_star_m15_hier_m1", "tweezer_top_m15_hier_m1",
        "ha_three_black_crows_h1_ha_hier",
        "ha_bearish_harami_m15_hier_m1",
        "ha_hanging_man_m15_hier_m1",
        "ha_inverted_hammer_m15_ha_hier",
        "ha_three_black_crows_m15_hier_m1",
        "ha_three_white_soldiers_m15_ha_hier",
        "ha_tweezer_top_m15_hier_m1",
        # Paul setups lane +4 additive (registry 125 -> 129).
        "rbs_ha_hier", "left_shoulder_h4_m1", "fresh_level_h4",
        "left_shoulder_retest_counter_m1",
        # Remeasure lane +4 M5 BOS rescue (registry 129 -> 133).
        "qm_m5_hier_m5bos", "ifvg_hier_m5bos",
        "ha_bearish_harami_m15_hier_m5bos", "cci_hier_m5bos",
        # Entry-approach lane +6 wire rescues (registry
        # 133 -> 139): M1-close market + retest-limit forms.
        "keltner_hier_m1close",
        "ha_bearish_harami_m15_hier_m1close",
        "bb_reversion_counter_m1close", "ifvg_hier_retest",
        "ha_bearish_harami_m15_hier_retest",
        "qm_m5_hier_retest")
    for cls in (SweepReversalPlaybook, FVGMidlinePlaybook,
                TrendlineRetestPlaybook, FVGLimitPlaybook,
                KillzoneOpenPlaybook,
                JudasSwingPlaybook,
                RangeSweepReclaimPlaybook,
                QMM5Playbook, QMD1Playbook, LevelsQMPlaybook,
                InversionPlaybook, TurtleSoupPlaybook,
                VReversalPlaybook, RetracementTrapPlaybook,
                OrderBlockPlaybook, RangeQMPlaybook,
                RangeMeanReversionPlaybook,
                RangeCompressionBreakoutPlaybook, NarrativePlaybook,
                TrendMomentumAccelerationPlaybook):
        assert cls.live is True, cls.name



def test_hard_veto_stays_off():
    assert HARD_VETO_ENABLED is False


def test_amd_fallback_exists():
    assert callable(_fallback_manipulation)


def test_session_timeframe_mapping_exists():
    assert callable(session_timeframes.mapping_for)
    assert callable(session_timeframes.compose)
