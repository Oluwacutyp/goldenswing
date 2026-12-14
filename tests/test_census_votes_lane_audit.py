"""Census votes audit (2026-12-13): zero-vote earners on the
export window are named with cause, never silently dead.

Drive over the Dec-11 MT5 export (all 125 registered, live
shape): 99 earners voted (6,752 candidates), 0 errors, 26
zero.  Of the 26: qm_m15_daily votes 116 under formation/
trigger threading; trendline_retest votes under featurized
states; the vol/trend/auction/session/reversion/range
families need the runner's situation snapshot (set_situation
at dispatch) which a bare candidates() drive does not supply;
levels_qm/kijun_bounce/triple_top_m5/auction_rejection_hier/
ha_three_white_soldiers/levels_h4_sup_buy legitimately had
no setup in the window.  This pins that every zero-vote name
still belongs to a dispatched route family, so a future
registry change cannot strand one unrouted.
"""
from goldenswing.execution.mt5_runner import (
    AUCTION_JUDGMENT_ROUTE_NAMES,
    DESK_NATIVE_STEMS,
    EARNER_ROUTES,
    RANGE_JUDGMENT_ROUTE_NAMES,
    REVERSION_JUDGMENT_ROUTE_NAMES,
    SESSION_JUDGMENT_ROUTE_NAMES,
    TREND_JUDGMENT_ROUTE_NAMES,
    VOL_JUDGMENT_ROUTE_NAMES,
)
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY

ZERO_VOTE = {
    "trendline_retest", "range_sweep_reclaim", "range_qm",
    "range_mean_reversion", "range_compression_breakout",
    "narrative", "vol_expansion_escape", "vol_failed_expansion",
    "trend_impulse_pullback", "trend_momentum_acceleration",
    "auction_value_acceptance", "auction_value_rejection",
    "auction_lvn_traversal", "mean_reversion_extension_fade",
    "mean_reversion_failed_continuation",
    "session_opening_breakout", "session_opening_failure",
    "session_drive_reversal", "session_asia_sweep",
    "qm_m15_daily", "levels_h4_sup_buy", "levels_qm",
    "kijun_bounce", "triple_top_m5", "auction_rejection_hier",
    "ha_three_white_soldiers_m15_ha_hier",
}

SCHEDULED = (
    RANGE_JUDGMENT_ROUTE_NAMES | VOL_JUDGMENT_ROUTE_NAMES
    | TREND_JUDGMENT_ROUTE_NAMES | AUCTION_JUDGMENT_ROUTE_NAMES
    | REVERSION_JUDGMENT_ROUTE_NAMES
    | SESSION_JUDGMENT_ROUTE_NAMES)


def test_registry_is_129_unique():
    names = [s.name for s in PLAYBOOK_REGISTRY]
    assert len(names) == 129
    assert len(set(names)) == 129


def test_zero_vote_names_all_registered_and_routed():
    names = {s.name for s in PLAYBOOK_REGISTRY}
    assert ZERO_VOTE <= names
    routed = SCHEDULED | set(EARNER_ROUTES) | set(DESK_NATIVE_STEMS)
    # h1_roster names dispatch via the roster, not a stem set
    roster = {s.name for s in PLAYBOOK_REGISTRY
              if s.route == "h1_roster"}
    assert ZERO_VOTE <= routed | roster


def test_situation_families_are_scheduled_scans():
    situation = {
        "vol_expansion_escape", "vol_failed_expansion",
        "trend_impulse_pullback", "trend_momentum_acceleration",
        "auction_value_acceptance", "auction_value_rejection",
        "auction_lvn_traversal", "mean_reversion_extension_fade",
        "mean_reversion_failed_continuation",
        "session_opening_breakout", "session_opening_failure",
        "session_drive_reversal", "session_asia_sweep",
        "range_sweep_reclaim", "range_qm", "range_mean_reversion",
        "range_compression_breakout",
    }
    assert situation <= SCHEDULED
