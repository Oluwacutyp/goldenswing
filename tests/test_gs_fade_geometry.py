"""Fade-geometry lane: the defended swing must be breakable.

Diagnosis (gs-fade-geometry-verify/LANE_RECORD.md): on the
2025-12-01 -> 2026-12-11 export the failed continuation never
fired because the defended swing sat INSIDE the anchored value
in 71 of 72 episodes (median 1.54 H1 ATR inside the edge).  A
formation close through an inside-value swing is also a close
back inside value, and CLOSED is adjudicated before BROKE —
so the break was unreachable by construction, not rare in the
market.  The defended swing is therefore the most recent
confirmed counter-swing on the EXTENSION side of the anchored
value edge (the last structure shelf outside value); when no
such swing exists the episode honestly has no break level.
"""
from __future__ import annotations

import pytest
from test_mean_reversion import _fc_h1, _mirror_h1, _stall_h1

from goldenswing.live import mean_reversion as mrev


def test_defended_swing_inside_value_is_not_defended():
    """The stall fixture's only confirmed swing lows sit inside
    (below) the anchored value: the episode must report no
    defended swing rather than an unbreakable one."""
    h1 = _stall_h1()
    prep = mrev.PreparedReversion(h1)
    ep = mrev.reversion_episode_at(prep, 22)
    assert ep["phase"] == mrev.PHASE_STALLED
    assert ep["defended_swing"] is None or \
        ep["defended_swing"] > ep["ref"]["vah"]


def test_defended_swing_mirrors_below_value():
    """Down-extension mirror: a defended swing must sit below
    the anchored VAL, never inside value."""
    h1 = _mirror_h1(_stall_h1())
    prep = mrev.PreparedReversion(h1)
    ep = mrev.reversion_episode_at(prep, 22)
    assert ep["direction"] == -1
    assert ep["defended_swing"] is None or \
        ep["defended_swing"] < ep["ref"]["val"]


def test_break_through_outside_value_shelf_still_breaks():
    """Guard: the FC fixture's defended swing (2013.5) sits
    outside the anchored VAH, so the break still fires."""
    h1 = _fc_h1()
    prep = mrev.PreparedReversion(h1)
    ep = mrev.reversion_episode_at(prep, 22)
    assert ep["phase"] == mrev.PHASE_BROKE
    assert ep["defended_swing"] == pytest.approx(2013.5)
    assert ep["defended_swing"] > ep["ref"]["vah"]
    assert ep["break_bar"] == 21
