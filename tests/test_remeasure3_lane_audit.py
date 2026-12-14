"""Remeasure3 pin: registry 129 under current geometry/chase rules.

All 129 earners driven over the Dec-11 export, outcomes walked
prior basis (entry_ref/invalidation/first target, 72-bar horizon,
stop-first, $0.45 cost, truncated unmeasured) vs current rules
(invalidation >=0.30 ATR, planned target net >=1.50R from declared
targets, chase >0.5 ATR rests a retest limit). Layer room is
admission-only (max_positions cap) and does not change per-
candidate R. Bare drive supplies no live census/zone extension
map, so r-floor refusals are a lower bound on admission, not
earner death. Sign flips among placed candidates are pinned.
"""
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY

SIGN_FLIPS = {
    "turtle_soup", "qm_m5", "qm_m15", "qm_m15_hier",
    "qm_m15_daily_hier",
}
ZERO_CANDIDATE = {
    "trendline_retest", "range_sweep_reclaim", "range_qm",
    "range_mean_reversion", "range_compression_breakout",
    "narrative", "vol_expansion_escape", "vol_failed_expansion",
    "trend_impulse_pullback", "trend_momentum_acceleration",
    "auction_value_acceptance", "auction_value_rejection",
    "auction_lvn_traversal", "mean_reversion_extension_fade",
    "mean_reversion_failed_continuation", "session_opening_breakout",
    "session_opening_failure", "session_drive_reversal",
    "session_asia_sweep", "qm_m15_daily", "levels_h4_sup_buy",
    "levels_qm", "kijun_bounce", "triple_top_m5",
    "auction_rejection_hier", "ha_three_white_soldiers_m15_ha_hier",
}


def test_registry_129_and_flips_subset():
    names = [s.name for s in PLAYBOOK_REGISTRY]
    assert len(names) == 129
    assert len(set(names)) == 129
    assert SIGN_FLIPS <= set(names)
    assert ZERO_CANDIDATE <= set(names)
    assert not (SIGN_FLIPS & ZERO_CANDIDATE)
