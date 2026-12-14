"""Fade prior-day VA reference lane (round 5).

Round 4 measured the reference choice as the fade family's
big lever: the anchored developing value cannot exist before
day bar 9 (MIN_BARS=10) and episodes are born median bar
16/23, while the prior day's completed value area is known
at day start (147 vs 71 days reach >= 2 ATR beyond the edge;
first such bar median 9 vs birth 16).  This lane builds the
prior-day reference as a selectable arm wired exactly like
``exit_mode``: ``reference_mode="developing_anchor"`` is the
control (today's behaviour, the default) and
``"prior_day"`` swaps ONLY the reference — the prior trading
day's completed H1 profile through ``live/volume_profile``
(the day object's own construction), fixed all day.  Every
other term (2.0 ATR extension, stall trio, defended swing
outside the reference edge, targets POC -> opposite edge,
stop, gate) is unchanged; no parameter was tuned.

Causality is the contract: the prior-day reference at any
bar of a day is a function of the prior day's bars only —
mutating the current day (or appending a future day) cannot
move it, and it equals ``volume_profile(prior day)`` exactly.
Absent stays absent: no prior day, or an unmeasurable prior
profile, means no episodes that day.  The stall's migration
leg stays the developing-value read and confirms only when
both developing states are measurable — unmeasurable
migration is not "value did not migrate".
"""
from __future__ import annotations

import pandas as pd
import pytest
from conftest import extend_flat
from test_mean_reversion import _BASE, _CHURN_A, _h1_frame, _m15_from_h1, _set_tail

from goldenswing.live import mean_reversion as mrev
from goldenswing.live.volume_profile import volume_profile
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.mean_reversion import (
    MeanReversionExtensionFadePlaybook,
    MeanReversionFailedContinuationPlaybook,
)

# Day 1: 23 balanced bars (2026-01-05 00:00-22:00 UTC = one
# NY trading day).  Day 2 opens at bar 23 (23:00 UTC).
_DAY1 = _BASE + _BASE + [2000]


def _early_extension_h1():
    """Day 2 extends immediately: close >= 2 ATR beyond the
    prior VAH by day bar 2, extreme day bar 3 — before
    developing value is measurable at all (day bar 9)."""
    closes = _DAY1 + [2004, 2007, 2010.5, 2013.5] + _CHURN_A \
        + [2012.0, 2012.4, 2011.8, 2012.2]
    vols = [100] * 23 + [100] * 4 + [5] * 12
    rng = {27 + i: (c + 0.25, c - 0.25)
           for i, c in enumerate(closes[27:])}
    return _h1_frame(closes, vols, ranges=rng)


def _late_stall_h1():
    """Day 2 balances inside prior value, extends late
    (extreme day bar 14, developing value measurable), then
    churns on low volume — the stall shape against the
    prior-day reference."""
    closes = _DAY1 + _BASE + [2004, 2007, 2010.5, 2013.5] \
        + _CHURN_A
    vols = [100] * 23 + [100] * 11 + [100] * 4 + [5] * 8
    rng = {38 + i: (c + 0.25, c - 0.25)
           for i, c in enumerate(_CHURN_A)}
    return _h1_frame(closes, vols, ranges=rng)


def _prior_prep(h1):
    return mrev.PreparedReversion(
        h1, reference_mode=mrev.REFERENCE_PRIOR_DAY)


def test_prior_reference_is_prior_day_profile_exactly():
    h1 = _early_extension_h1()
    prep = _prior_prep(h1)
    ref = prep.prior_value_at(23)
    vp = volume_profile(h1.iloc[:23])
    assert ref["poc"] == pytest.approx(vp["poc"])
    assert ref["vah"] == pytest.approx(vp["vah"])
    assert ref["val"] == pytest.approx(vp["val"])
    assert ref["day_key"] == "2026-01-05"
    assert ref["bars"] == 23
    assert ref["reference"] == "prior_day"
    # Fixed for the whole day.
    assert prep.prior_value_at(len(h1) - 1) == ref


def test_prior_reference_is_causal():
    """Mutating the current day and appending a future day
    cannot move the reference; truncating at the read bar
    gives the same reference and episode ref."""
    h1 = _early_extension_h1()
    ref = _prior_prep(h1).prior_value_at(30)
    mutated = h1.copy().astype(float)
    mutated.iloc[23:] = mutated.iloc[23:] * 1.05
    assert _prior_prep(mutated).prior_value_at(30) == ref
    truncated = h1.iloc[:31]
    prep_t = _prior_prep(truncated)
    assert prep_t.prior_value_at(30) == ref
    ep_full = mrev.reversion_episode_at(_prior_prep(h1), 30)
    ep_trunc = mrev.reversion_episode_at(prep_t, 30)
    assert ep_trunc["ref"] == ep_full["ref"]
    assert ep_trunc["first_bar"] == ep_full["first_bar"]


def test_episode_born_before_developing_value_exists():
    """The lever itself: prior-day mode births the episode
    at day bar 2 while developing value is still
    unmeasurable; developing-anchor mode has no episode on
    the same bars (its anchor never forms)."""
    h1 = _early_extension_h1()
    prep = _prior_prep(h1)
    assert prep.value_at(25)["status"] != "ok"
    ep = mrev.reversion_episode_at(prep, 25)
    assert ep["phase"] == mrev.PHASE_EXTENDED
    assert ep["first_bar"] == 25
    assert ep["direction"] == 1
    assert ep["ref"]["reference"] == "prior_day"
    assert ep["extension_atr_first"] >= \
        mrev.EXTENSION_MIN_ATR
    assert ep["identity"].endswith("|prior_day")
    control = mrev.PreparedReversion(h1)
    assert mrev.reversion_episode_at(control, 25) is None


def test_no_prior_day_no_episode():
    """First day in frame: absent stays absent, even on a
    violent extension."""
    h1 = _h1_frame(_BASE + [2010, 2020, 2030, 2040],
                   [100] * 15)
    prep = _prior_prep(h1)
    assert prep.prior_value_at(14) is None
    assert mrev.reversion_episode_at(prep, 14) is None


def test_unmeasurable_prior_profile_no_episode():
    """A prior day shorter than volume_profile's own
    MIN_BARS gate carries no reference."""
    closes = _BASE[:6] + [2000] * 17 + [2020, 2030, 2040]
    # First trading day truncated to 6 bars by dropping the
    # rest of day 1: build the frame on explicit stamps.
    idx = pd.date_range("2026-01-05 17:00", periods=6,
                        freq="1h").append(
        pd.date_range("2026-01-05 23:00", periods=20,
                      freq="1h"))
    bars, prev = [], closes[0]
    for i, c in enumerate(closes):
        bars.append((prev, max(prev, c) + 0.5,
                     min(prev, c) - 0.5, c, 100))
        prev = c
    h1 = pd.DataFrame(
        bars, columns=["open", "high", "low", "close",
                       "volume"], index=idx)
    prep = _prior_prep(h1)
    assert prep.prior_value_at(len(h1) - 1) is None
    assert mrev.reversion_episode_at(
        prep, len(h1) - 1) is None


def test_stall_needs_measurable_developing_value():
    """Extreme printed before developing value exists and
    never renewed: the migration leg is unmeasurable, so
    the stall never confirms (the episode expires on the
    clock instead) — stated, not papered over."""
    h1 = _early_extension_h1()
    prep = _prior_prep(h1)
    for j in range(27, len(h1)):
        ep = mrev.reversion_episode_at(prep, j)
        assert ep is None or \
            ep["phase"] != mrev.PHASE_STALLED
    ep = mrev.reversion_episode_at(prep, len(h1) - 1)
    assert ep["phase"] == mrev.PHASE_EXPIRED


def test_stall_confirms_against_prior_reference():
    h1 = _late_stall_h1()
    prep = _prior_prep(h1)
    ep = mrev.reversion_episode_at(prep, len(h1) - 1)
    assert ep["phase"] == mrev.PHASE_STALLED
    assert ep["ref"]["reference"] == "prior_day"
    assert ep["extreme_close"] == pytest.approx(2013.5)
    # Defended swing, if any, sits outside prior value
    # (the V-FC1 rule against the new reference edge).
    assert ep["defended_swing"] is None or \
        ep["defended_swing"] > ep["ref"]["vah"]


def test_close_back_inside_prior_value_closes_episode():
    closes = _DAY1 + [2004, 2007, 2010.5, 2013.5, 2001.0]
    h1 = _h1_frame(closes, [100] * len(closes))
    prep = _prior_prep(h1)
    ep = mrev.reversion_episode_at(prep, len(h1) - 1)
    assert ep["phase"] == mrev.PHASE_CLOSED


def test_unknown_reference_mode_rejected():
    h1 = _early_extension_h1()
    with pytest.raises(ValueError):
        mrev.PreparedReversion(h1, reference_mode="sideways")
    pb = MeanReversionExtensionFadePlaybook()
    pb.set_formation(h1, "H1")
    m15 = _m15_from_h1(h1)
    with pytest.raises(ValueError):
        pb.candidates(
            EngineContext(df=m15, states=[], years=1.0),
            reference_mode="sideways")


def test_default_reference_mode_is_prior_day():
    """The A/B earned the flip under the lane record's
    pre-registered adoption rule (M15 control, fade+FC
    combined: H2 R/PF improve, full R no regress, H2 > 0);
    the developing anchor stays the selectable control."""
    assert MeanReversionExtensionFadePlaybook \
        .default_reference_mode == "prior_day"
    assert MeanReversionFailedContinuationPlaybook \
        .default_reference_mode == "prior_day"
    assert mrev.REFERENCE_DEVELOPING == "developing_anchor"


def test_candidates_prior_day_arm_fires_fade():
    """Wiring: candidates(reference_mode="prior_day") runs
    the same fade construction against prior value and the
    signal context names the reference."""
    h1 = _late_stall_h1()
    m15 = _m15_from_h1(h1, extra_bars=8)
    tail_start = len(m15) - 8
    m15 = _set_tail(m15, tail_start,
                    [2011.8, 2011.2, 2011.7, 2011.3,
                     2010.6, 2010.2, 2009.8, 2009.4])
    pb = MeanReversionExtensionFadePlaybook()
    pb.set_formation(h1, "H1")
    pb.set_situation({
        "situation_id": "sit-prior-va",
        "per_tf": {"H1": {"bias": 0,
                          "structure_phase": "range"}},
        "location": {"value": {}},
        "relationships": []})
    cands = pb.candidates(
        EngineContext(df=extend_flat(m15), states=[], years=1.0),
        exit_mode="control", cost=0.24,
        reference_mode="prior_day")
    assert len(cands) == 1
    ctx = cands[0].context
    assert ctx["reference_mode"] == "prior_day"
    assert ctx["extension"]["ref"]["reference"] == \
        "prior_day"
    assert ctx["extension"]["ref"]["day_key"] == \
        "2026-01-05"


def test_pending_state_reads_prior_day_default():
    """The arm stream (runner wiring) reads the flipped
    default: a stalled prior-day episode arms with the
    prior reference named on the record."""
    h1 = _late_stall_h1()
    m15 = _m15_from_h1(h1, extra_bars=8)
    pb = MeanReversionExtensionFadePlaybook()
    pb.set_formation(h1, "H1")
    pb.set_situation({
        "situation_id": "sit-prior-va",
        "per_tf": {"H1": {"bias": 0,
                          "structure_phase": "range"}},
        "location": {"value": {}},
        "relationships": []})
    arm = pb.pending_state(m15)
    assert arm is not None
    assert arm["episode"]["ref"]["reference"] == "prior_day"
    assert arm["identity"].endswith("|prior_day|" + arm["phase"])
