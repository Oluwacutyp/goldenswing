"""Pin the executing-vs-shadow registry and standing rules.

- Executing (21): the registry in canonical order minus the ten
  demoted playbooks — the 7 live H1-roster playbooks in
  signal-path order (sweep_reversal, fvg_midline, trendline_retest,
  fvg_limit, killzone_open, judas_swing, range_sweep_reclaim),
  then the scheduled families and the two native-clock
  playbooks (qm_m5, qm_d1) — live=True.
  FUNNEL §3 (2026-10-23): EXECUTE_PLAYBOOK_NAMES is DERIVED from
  the one playbook registry; the four range playbooks were
  missing from the hand-maintained list (14), which made them
  unkillable via Telegram and silently dropped their persisted
  kill entries — the registry derivation is the fix, and this
  test pins the full 21.
- Shadow (10): inversion, turtle_soup, v_reversal, retracement_trap,
  order_block — demoted by the ROSTER audit 2026-12-10 after
  re-scope experiments failed to restore PF >= 1.10 on both halves —
  plus range_qm and range_mean_reversion (Wave-3: same bar, range
  exit worse), range_compression_breakout (Wave-3, coordinator
  judgement: the v2 + new stop + refusal arm clears PF 1.10 on both
  halves but on n=7 total trades with H2 n=3 — PF on 3 trades is
  not a measurement of an edge), and narrative (Wave-3: 0 trades on
  both arms over the full window — the chain never gets past STATE 2,
  displacement never validates; what would restore it is a
  chain-machine fix, not an exit change), plus
  trend_momentum_acceleration (TREND S4, 2026-12-11: D1 swing
  edge unrestorable, PF 0.24/0.34 on H2).  The shadow book still
  grades them, so the demotion is evidence, not a silent drop.  This SUPERSEDES the owner directive
  2026-10-22 (empty shadow tier; backtests never a binary
  kill/adopt gate) FOR THESE TEN ONLY: the audit is the later
  decision, and the demotion rests on the re-scope experiments,
  not on a backtest alone.  A playbook leaves execution via the
  per-playbook kill switch or a demotion — never silently.
- Hard veto stays OFF globally (HARD_VETO_ENABLED is False).
- AMD missed-manipulation fallback still exists.
- Session/timeframe mapping still exists (killzones, M15/M30 entry).
"""
from goldenswing.execution.mt5_config import (
    EXECUTE_PLAYBOOK_NAMES,
    SHADOW_PLAYBOOK_NAMES,
)
from goldenswing.features.phases import _fallback_manipulation
from goldenswing.live.hierarchy import HARD_VETO_ENABLED
from goldenswing.playbooks import (
    FVGLimitPlaybook,
    FVGMidlinePlaybook,
    InversionPlaybook,
    JudasSwingPlaybook,
    KillzoneOpenPlaybook,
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
    assert tuple(EXECUTE_PLAYBOOK_NAMES) == (
        "sweep_reversal", "fvg_midline", "trendline_retest", "fvg_limit",
        "killzone_open", "judas_swing",
        "range_sweep_reclaim",
        # Pass 7a: the volatility-expansion family joins the
        # registry (scheduled shadow route — its playbooks are
        # live=False by design; see tests/test_vol_expansion.py).
        "vol_expansion_escape", "vol_failed_expansion",
        # Pass 7b: the trend/momentum family (same posture;
        # see tests/test_trend_momentum.py).  This pin was
        # NOT updated by 7b — it failed on pristine bf02501
        # with exactly the trend pair missing; 7c restores
        # it while adding its own names.  TREND S4
        # (2026-12-11) demotes trend_momentum_acceleration
        # to shadow (D1 swing edge unrestorable), so only
        # the pullback executes now.
        "trend_impulse_pullback",
        # Pass 7c: the auction/value family (same posture;
        # see tests/test_auction_value.py).
        "auction_value_acceptance", "auction_value_rejection",
        "auction_lvn_traversal",
        # Pass 7d: the mean reversion family (same posture;
        # see tests/test_mean_reversion.py).
        "mean_reversion_extension_fade",
        "mean_reversion_failed_continuation",
        # Pass 7e: the session / opening range family (same
        # posture; see tests/test_session_range.py).
        "session_opening_breakout", "session_opening_failure",
        "session_drive_reversal", "session_asia_sweep",
        "qm_m5", "qm_d1")
    for cls in (SweepReversalPlaybook, FVGMidlinePlaybook,
                TrendlineRetestPlaybook, FVGLimitPlaybook,
                KillzoneOpenPlaybook,
                JudasSwingPlaybook,
                RangeSweepReclaimPlaybook,
                QMM5Playbook, QMD1Playbook):
        assert cls.live is True, cls.name
    # ROSTER-demoted 2026-12-10 (audit): live=False, shadow tier.
    # TREND-demoted 2026-12-11 (S4): trend_momentum_acceleration,
    # live=False, shadow tier (D1 swing edge unrestorable).
    for cls in (InversionPlaybook, TurtleSoupPlaybook,
                VReversalPlaybook, RetracementTrapPlaybook,
                OrderBlockPlaybook, RangeQMPlaybook,
                RangeMeanReversionPlaybook,
                RangeCompressionBreakoutPlaybook, NarrativePlaybook,
                TrendMomentumAccelerationPlaybook):
        assert cls.live is False, cls.name


def test_shadow_tier_holds_only_demoted_roster():
    """The shadow tier holds exactly the demoted playbooks
    (ROSTER audit 2026-12-10 — re-scope experiments failed to
    restore PF >= 1.10 on both halves — plus the TREND S4
    demotion 2026-12-11).  Nothing else is shadowed:
    a playbook leaves execution via the per-playbook kill switch
    or a demotion — never silently."""
    assert tuple(SHADOW_PLAYBOOK_NAMES) == (
        "inversion", "turtle_soup", "v_reversal",
        "retracement_trap", "order_block",
        "range_qm", "range_mean_reversion",
        "range_compression_breakout", "narrative",
        "trend_momentum_acceleration")
    assert QMM5Playbook.live is True
    assert QMD1Playbook.live is True  # Daily QM: promoted by the directive


def test_hard_veto_stays_off():
    assert HARD_VETO_ENABLED is False


def test_amd_fallback_exists():
    assert callable(_fallback_manipulation)


def test_session_timeframe_mapping_exists():
    assert callable(session_timeframes.mapping_for)
    assert callable(session_timeframes.compose)
