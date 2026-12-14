"""Owner-shape producer tests (UNREGISTERED, 2026-12-12).

Pins machinery, not profitability: exact equivalence of the fast
paths with the lane primitives they mirror, the all-align /
confirmation / structure gates, candidate shape + evidence +
floor legs, verdict-first assessment render, one-active slot,
non-repaint live parity, and the registry at 43 with
owner_shape absent.  Measured expectancy lives in
~/workspace/gs-owner-shape-verify/LANE_RECORD.md.
"""
from __future__ import annotations

import copy
from itertools import pairwise

import numpy as np
import pandas as pd
import pytest

from goldenswing.execution.geometry_floor import (
    MIN_INVALIDATION_ATR,
    MIN_TARGET_ATR,
)
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.owner_method import (
    bos_events,
    confirmation_candle,
    swings,
)
from goldenswing.playbooks.owner_shape import (
    FLOOR_MIN_INVALIDATION_ATR,
    FLOOR_MIN_TARGET_ATR,
    OwnerShapePlaybook,
    _bos_events_fast,
    _confirmation,
    _swings_fast,
    floor_legs,
    gen_shape_triggers,
    render_assessment,
)


def _frame(n, freq, seed, drift, vol=1.0, start=3000.0):
    rng = np.random.default_rng(seed)
    close = start + np.cumsum(rng.normal(drift, vol, n))
    open_ = np.concatenate([[close[0]], close[:-1]])
    high = np.maximum(open_, close) + rng.uniform(0, 0.5, n)
    low = np.minimum(open_, close) - rng.uniform(0, 0.5, n)
    idx = pd.date_range("2026-01-01", periods=n, freq=freq,
                        tz="UTC")
    return pd.DataFrame(
        {"open": open_, "high": high, "low": low, "close": close},
        index=idx)


@pytest.fixture(scope="module")
def frames():
    # One consistent span on every clock (62.5 days); H4 SMA200
    # warmup means the first possible candidate is ~bar 3200 M15.
    return {
        "m15": _frame(6000, "15min", 7, 0.05),
        "m5": _frame(18000, "5min", 107, 0.017, 0.6),
        "h1": _frame(1500, "1h", 207, 0.2, 2.0),
        "h4": _frame(375, "4h", 307, 0.8, 4.0),
    }


@pytest.fixture(scope="module")
def producer(frames):
    pb = OwnerShapePlaybook()
    pb.set_frames(frames["m5"], frames["h1"], frames["h4"])
    return pb


@pytest.fixture(scope="module")
def cands(producer, frames):
    out = producer.candidates(
        EngineContext(df=frames["m15"], states=[], years=0.0))
    assert out, "synthetic aligned drift must produce candidates"
    return out


# ------------------------------------------------- equivalence pins

def test_fast_swings_and_bos_match_lane_primitives():
    df = _frame(3000, "5min", 42, 0.01, 1.0)
    h = df["high"].to_numpy(float)
    lo = df["low"].to_numpy(float)
    assert _swings_fast(h, lo) == swings(h, lo)
    assert _bos_events_fast(df) == bos_events(df)


def test_array_confirmation_matches_lane_primitive():
    df = _frame(2000, "15min", 43, 0.0, 1.5)
    arrays = tuple(df[k].to_numpy(float) for k in
                   ("open", "high", "low", "close"))
    for i in range(2, len(df)):
        for d in (1, -1):
            assert _confirmation(*arrays, i, d) == \
                confirmation_candle(df, i, d)


def test_floor_constants_mirror_geometry_floor():
    # Producer-side selection stays at the measured 0.50x repair
    # shape; admission floor loosened to 0.30x by declared
    # measurement (invfloor lane). Producer must never emit
    # geometry the admission floor refuses.
    assert FLOOR_MIN_INVALIDATION_ATR >= MIN_INVALIDATION_ATR
    assert FLOOR_MIN_TARGET_ATR == MIN_TARGET_ATR
    legs = floor_legs(100.0, 99.0, 101.5, 1, 2.0)
    assert legs["floor_inv_x"] == 0.5
    assert legs["floor_tgt_x"] == 0.75
    assert legs["floor_passed"] is False  # target leg refuses
    assert floor_legs(100.0, 98.0, 103.0, 1, 2.0)["floor_passed"]


# ------------------------------------------------------- registry

def test_registered_registry_43():
    # Registered 2026-12-12 on the owner order (nothing for
    # decorations): owner_shape + six composition earners.
    assert len(PLAYBOOK_NAMES) == 129  # indicator-depth +13 = 125; qmlevels lane +3 qm hier earners = 112; families lane +1 auction_rejection_hier = 109; roster lane +2 hier earners = 108  # deadcensus merge +3, indicators +10 = 87  # Paul setups lane +4 additive = 129
    assert "owner_shape" in PLAYBOOK_NAMES


# ---------------------------------------------------------- gates

def test_no_frames_no_candidates(frames):
    pb = OwnerShapePlaybook()
    assert not pb.frames_threaded
    assert pb.candidates(EngineContext(
        df=frames["m15"], states=[], years=0.0)) == []
    assert pb.live_signal([], 5000, df=frames["m15"]) == []


def test_invalid_confirmation_mode_refused():
    with pytest.raises(ValueError):
        OwnerShapePlaybook(confirmation_tf="H1")


def test_triggers_only_adoptable_kinds_and_causal(frames):
    trig = gen_shape_triggers(frames["m15"])
    assert trig
    close = frames["m15"]["close"].to_numpy(float)
    for t in trig:
        assert t.kind in ("break_retest", "breaker")
        assert t.entry == close[t.index]  # entry at trigger close
        assert abs(t.target - t.entry) == pytest.approx(
            1.5 * abs(t.entry - t.stop))


def test_every_candidate_carries_the_full_shape(cands, producer,
                                                frames):
    ctx = EngineContext(df=frames["m15"], states=[], years=0.0)
    for cand in cands:
        c = cand.context
        ev = c["owner_shape"]
        d = c["direction"]
        assert cand.playbook == "owner_shape"
        assert ev["trigger"] in ("break_retest", "breaker")
        for tf in ("H4", "H1", "M15"):
            fact = ev["direction_alignment"][tf]
            assert fact["direction"] == d, tf
            assert fact["sma50"] is not None
            assert fact["sma200"] is not None
        assert ev["confirmation"]["tf"] == "M15"
        assert ev["confirmation"]["pattern"] in (
            "engulfing", "pin", "inside_break")
        assert "m5_confirmation" in ev  # read carried either way
        assert ev["structure_shift"]["direction"] == d
        assert ev["structure_shift"]["bars_ago_m15"] <= 3
        assert c["targets"] == [c["target"]]
        assert c["floor_inv_x"] is not None
        assert c["floor_tgt_x"] is not None
        assert c["score_kind"] == "sleeve_placeholder"
        sig = cand.outcome.signal
        assert sig.entry_ref == c["entry"]
        assert sig.invalidation == c["stop"]
        assert sig.live_context["owner_shape"] == ev
        ok, why = producer.check_live_signal(sig, ctx, c)
        assert ok, why


def test_assessment_render_verdict_first(cands):
    for cand in cands:
        render = cand.context["assessment"]["render"]
        first = render.splitlines()[0]
        verdict = cand.context["assessment"]["verdict"]
        assert verdict in ("signal", "rejected")
        assert first.startswith(
            "🟢 SIGNAL" if verdict == "signal" else "⛔ REJECTED")
        assert "Direction (SMA200+50 all-align)" in render
        assert "Structure: M5 BOS" in render
        assert "Geometry floor legs" in render
        assert render_assessment(cand.context) == render


def test_one_active_trade_slot(cands):
    for prev, nxt in pairwise(cands):
        assert nxt.signal_index > prev.exit_index


def test_check_live_signal_catches_regressions(cands, producer,
                                               frames):
    ctx = EngineContext(df=frames["m15"], states=[], years=0.0)
    cand = cands[0]
    sig = cand.outcome.signal

    bad = copy.deepcopy(cand.context)
    bad["owner_shape"]["direction_alignment"]["H4"]["direction"] \
        = -bad["direction"]
    ok, why = producer.check_live_signal(sig, ctx, bad)
    assert not ok and "direction alignment" in why  # wording: direction modes

    bad = copy.deepcopy(cand.context)
    bad["target"] = bad["entry"]  # not 1.5R
    ok, why = producer.check_live_signal(sig, ctx, bad)
    assert not ok and "1.5R" in why

    bad = copy.deepcopy(cand.context)
    bad["owner_shape"]["trigger"] = "ifvg"  # rejected kind
    ok, why = producer.check_live_signal(sig, ctx, bad)
    assert not ok and "rejected kinds" in why

    bad = copy.deepcopy(cand.context)
    bad["owner_shape"]["structure_shift"] = None
    ok, why = producer.check_live_signal(sig, ctx, bad)
    assert not ok and "market structure" in why


def test_m5_or_m15_variant_is_a_superset_gate(frames):
    def indices(**kw):
        pb = OwnerShapePlaybook(one_active=False, **kw)
        pb.set_frames(frames["m5"], frames["h1"], frames["h4"])
        return {c.signal_index for c in pb.candidates(
            EngineContext(df=frames["m15"], states=[], years=0.0))}
    assert indices() <= indices(confirmation_tf="M5_or_M15")


def test_live_signal_non_repaint_parity(cands, producer, frames):
    # The candidate known at its trigger close is the candidate
    # the full-frame batch scan books — same entry/stop/target.
    cand = cands[0]
    t = cand.signal_index
    sigs = producer.live_signal([], t, df=frames["m15"])
    assert len(sigs) == 1
    sig = sigs[0]
    assert sig.index == t
    assert sig.entry_ref == cand.context["entry"]
    assert sig.invalidation == cand.context["stop"]
    assert sig.targets == [cand.context["target"]]
    assert sig.direction == cand.direction
    # A bar with no candidate stays silent.
    assert producer.live_signal([], t - 1, df=frames["m15"]) == []
