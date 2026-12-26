"""Reader16b state audit.

NEW shapes past reader15b: the MarketState._trusted private
mint called directly / via copy __reduce__ forgery,
post-construction attach assignment (features/timestamp)
and evidence mutation, cross-field dissent the reader
snapshot already judges (fresh-beyond event/sweep/flip,
trend vs fresh break, trend_since, session range excluding
the close, displacement age/body/FVG coherence, crossed
swing high/low, fresh FVG geometry), sub-tick epsilon
dissent twins wider than reader15b's 1e-4, FeatureSet index
mismatch and inner family-field secret dress, sweep
extreme hair, and new encoded-dissent dress (base85,
percent, HTML entity, rot13, reversed, tag chars, bidi,
zero-width, fullwidth, homoglyph) in state claims.
Honest state, real FeatureSet/Timestamp, copy/pickle/
replace round-trips and the 139 registry survive.
"""
from __future__ import annotations

import base64
import codecs
import copy
import dataclasses
import math
import pickle
import weakref

import numpy as np
import pandas as pd
import pytest

import goldenswing.reader.state as ST
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.features.state import FeatureSet
from goldenswing.reader.reader import MarketReader
from goldenswing.reader.state import (
    FairValueGap,
    FlipLevel,
    LiquidityPool,
    MarketState,
    OrderBlock,
    StructureEvent,
    SweepEvent,
    SwingPoint,
)

# Runtime-assembled secret; never a literal in this file.
S = "".join(["Zx9", "Qw8", "Er7", "Ty6", "Ui5", "Op4"])  # noqa: FLY002


def _ms(**kw):
    base = {"index": 100, "timestamp": None,
            "close": 3700.0, "atr": 5.0,
            "trend": "range", "bias": 0}
    base.update(kw)
    return MarketState(**base)


def _forged_trusted_values():
    d = {name: None for name in ST._MARKET_STATE_FIELDS}
    d.update(
        index=100, timestamp="secret-" + S, close=3700.0, atr=5.0,
        trend="up", bias=-1, recent_swing_highs=[],
        recent_swing_lows=[], pools_above=[
            LiquidityPool(3710.0, "ssl", 999, 9999)],
        pools_below=[], active_fvgs=[], active_obs=[],
        range_high=float("nan"), range_low=float("nan"),
        eq_position=0.99, zone="discount", atr_percentile=99.0,
        vol_regime="compressed", momentum=1e9, body_ratio=0.0,
        bull_disp_3=0.0, bear_disp_3=0.0, daily_trend="range",
        daily_bias=0, ema_stack=0, active_flips=[], session="off",
        killzone=True, session_high=float("nan"),
        session_low=float("nan"))
    return tuple(d[name] for name in ST._MARKET_STATE_FIELDS)


def _assert_canonical_forged(ms):
    assert (ms.trend, ms.bias) == ("range", 0)
    assert ms.timestamp is None
    assert ms.pools_above == []
    assert ms.killzone is False and ms.session == "off"
    assert ms.momentum == 0.0
    # Derived facts re-derived, never the forged claim.
    assert ms.vol_regime == "expanded"  # 99th percentile
    assert S not in repr(ms)


# ---- _trusted private mint -----------------------------------

def test_trusted_mint_direct_forgery_canonicalized():
    _assert_canonical_forged(
        MarketState._trusted(*_forged_trusted_values()))


def test_trusted_mint_via_copy_reduce_forgery():
    class EvilReduce(MarketState):
        def __reduce__(self):
            return (MarketState._trusted,
                    _forged_trusted_values())

    evil = EvilReduce(index=100, timestamp=None, close=3700.0,
                      atr=5.0, trend="range", bias=0)
    _assert_canonical_forged(copy.copy(evil))
    _assert_canonical_forged(copy.deepcopy(evil))


def test_reader_trusted_path_still_mints_honest():
    rng = np.random.default_rng(3)
    n = 200
    close = 3700 + np.cumsum(rng.normal(0, 1.0, n))
    idx = pd.date_range("2026-01-05", periods=n, freq="5min",
                        tz="UTC")
    df = pd.DataFrame(
        {"open": close, "high": close + 1, "low": close - 1,
         "close": close, "volume": 100.0}, index=idx)
    states = MarketReader().read(df)
    assert len(states) == n
    assert states[-1].close == close[-1]
    assert states[-1].features is None


# ---- post-construction plain assignment ----------------------

def test_features_attach_assignment_judged():
    ms = _ms()
    ms.features = object()
    assert ms.features is None
    ms.features = "secret-" + S
    assert ms.features is None
    honest = FeatureSet(index=100)
    ms.features = honest
    assert ms.features is honest
    # Index-mismatched FeatureSet is another bar's evidence.
    ms.features = FeatureSet(index=9999)
    assert ms.features is None


def test_timestamp_assignment_judged_clock_wins():
    ms = _ms(session="london", killzone=True)
    ms.timestamp = "secret-" + S
    assert ms.timestamp is None
    assert S not in repr(ms)
    # No clock, no verdict: the session claim stands.
    assert (ms.session, ms.killzone) == ("london", True)
    # A real clock assignment carries its own session
    # verdict (12 UTC winter = overlap, NY killzone).
    real = pd.Timestamp("2026-01-05 12:00", tz="UTC")
    ms.timestamp = real
    assert ms.timestamp is real
    assert (ms.session, ms.killzone) == ("overlap", True)


def test_assembly_by_plain_assignment_canonicalized():
    # object.__new__ + field-by-field assignment completing
    # on features: the whole state is judged, not minted.
    ms = object.__new__(MarketState)
    values = {
        "index": 100, "timestamp": None, "close": 3700.0,
        "atr": 5.0, "trend": "up", "bias": -1,
        "recent_swing_highs": [], "recent_swing_lows": [],
        "last_structure_event": None,
        "structure_event_age": None, "pools_above": [],
        "pools_below": [], "last_sweep": None,
        "sweep_age": None, "active_fvgs": [], "active_obs": [],
        "range_high": float("nan"), "range_low": float("nan"),
        "eq_position": 0.5, "zone": "equilibrium",
        "atr_percentile": 50.0, "vol_regime": "normal",
        "momentum": 0.0, "body_ratio": 0.0, "bull_disp_3": 0.0,
        "bear_disp_3": 0.0, "bull_disp_age": None,
        "bear_disp_age": None, "bull_disp_fvg_age": None,
        "bear_disp_fvg_age": None, "trend_since": None,
        "daily_trend": "range", "daily_bias": 0,
        "daily_swing_high": None, "daily_swing_low": None,
        "ema_stack": 0, "active_flips": [], "session": "off",
        "killzone": True, "session_high": float("nan"),
        "session_low": float("nan")}
    for name, value in values.items():
        setattr(ms, name, value)
    ms.features = object()
    assert (ms.trend, ms.bias) == ("range", 0)
    assert ms.killzone is False and ms.features is None


def test_evidence_assignment_recanonicalized():
    pool = LiquidityPool(3710.0, "bsl", 2, 90)
    pool.swept_at = 95  # honest lifecycle mutation
    assert pool.side == "bsl" and pool.active is False
    pool2 = LiquidityPool(3710.0, "bsl", 2, 90)
    pool2.swept_at = 80  # swept before creation: incoherent
    assert pool2.side == "" and pool2.active is False
    pool3 = LiquidityPool(3710.0, "bsl", 2, 90)
    pool3.price = "junk"
    assert math.isnan(pool3.price) and pool3.side == ""
    gap = FairValueGap(3710.0, 3705.0, 1, 90)
    gap.mitigated_at = 95
    assert gap.direction == 1 and gap.active is False
    gap2 = FairValueGap(3710.0, 3705.0, 1, 90)
    gap2.mitigated_at = "junk"
    assert gap2.direction == 0 and gap2.active is False
    ob = OrderBlock(3710.0, 3705.0, 1, 90, 89)
    ob.top = 3700.0  # inverted zone
    assert ob.direction == 0 and ob.active is False
    flip = FlipLevel(3710.0, 90, 1, 80)
    flip.active = "yes"
    assert flip.active is False
    flip2 = FlipLevel(3710.0, 90, 1, 80)
    flip2.direction = -1  # honest polarity value stays
    assert flip2.direction == -1 and flip2.active is True


# ---- cross-field dissent (snapshot verdicts in state) --------

def test_fresh_beyond_event_sweep_flip_absent():
    # Minted this bar, level on the wrong side of the close:
    # a bullish break closes ABOVE its level.
    ms = _ms(trend="up", bias=1, last_structure_event=
             StructureEvent(100, "BOS", 1, 3710.0))
    assert ms.last_structure_event is None
    ms = _ms(trend="up", bias=1, last_structure_event=
             StructureEvent(100, "BOS", 1, 3690.0))
    assert ms.last_structure_event is not None
    # Older structures legitimately sit across the close.
    ms = _ms(trend="up", bias=1, last_structure_event=
             StructureEvent(90, "BOS", 1, 3710.0))
    assert ms.last_structure_event is not None
    ms = _ms(last_sweep=SweepEvent(100, 3710.0, 3705.0, 1))
    assert ms.last_sweep is None
    ms = _ms(last_sweep=SweepEvent(100, 3690.0, 3685.0, 1))
    assert ms.last_sweep is not None
    ms = _ms(active_flips=[FlipLevel(3710.0, 100, 1, 90)])
    assert ms.active_flips == []
    ms = _ms(active_flips=[FlipLevel(3690.0, 100, 1, 90)])
    assert len(ms.active_flips) == 1
    ms = _ms(active_flips=[FlipLevel(3710.0, 90, 1, 80)])
    assert len(ms.active_flips) == 1


def test_trend_vs_fresh_break_and_trend_since():
    ms = _ms(trend="down", bias=-1, trend_since=95,
             last_structure_event=
             StructureEvent(100, "BOS", 1, 3690.0))
    assert (ms.trend, ms.bias, ms.trend_since) == \
        ("range", 0, None)
    assert ms.last_structure_event is not None
    # Range trend carries no trend_since stamp.
    assert _ms(trend_since=50).trend_since is None
    # Flip stamp after the last break, with no break: absent.
    ms = _ms(trend="up", bias=1, trend_since=99,
             last_structure_event=
             StructureEvent(90, "BOS", 1, 3690.0))
    assert ms.trend_since is None
    ms = _ms(trend="up", bias=1, trend_since=85,
             last_structure_event=
             StructureEvent(90, "BOS", 1, 3690.0))
    assert ms.trend_since == 85
    assert _ms(trend="up", bias=1,
               trend_since=50).trend_since == 50


def test_session_range_excluding_close_absent():
    ms = _ms(session_high=3600.0, session_low=3500.0)
    assert math.isnan(ms.session_high)
    assert math.isnan(ms.session_low)
    ms = _ms(session_high=3750.0, session_low=3650.0)
    assert (ms.session_high, ms.session_low) == (3750.0, 3650.0)


def test_displacement_age_body_fvg_coherence():
    assert _ms(bull_disp_age=0,
               body_ratio=0.5).bull_disp_age is None
    assert _ms(bull_disp_age=0,
               body_ratio=1.0).bull_disp_age == 0
    assert _ms(bear_disp_age=0,
               body_ratio=-0.5).bear_disp_age is None
    assert _ms(bear_disp_age=0,
               body_ratio=-1.0).bear_disp_age == 0
    assert _ms(bull_disp_age=3,
               body_ratio=0.0).bull_disp_age == 3
    # Age-0 displacement FVG needs the gap itself, this bar,
    # in this direction, on a displacement body.
    assert _ms(bull_disp_fvg_age=0,
               body_ratio=2.0).bull_disp_fvg_age is None
    ms = _ms(bull_disp_fvg_age=0, body_ratio=2.0,
             active_fvgs=[FairValueGap(3700.0, 3695.0, 1, 100)])
    assert ms.bull_disp_fvg_age == 0
    ms = _ms(bear_disp_fvg_age=0, body_ratio=-2.0,
             active_fvgs=[FairValueGap(3705.0, 3700.0, -1, 100)])
    assert ms.bear_disp_fvg_age == 0
    # A junk displacement claim stays absent.
    ms = _ms(body_ratio=2.0, bull_disp_3=float("nan"))
    assert ms.bull_disp_3 == 0.0


def test_crossed_swing_high_low_both_absent():
    ms = _ms(recent_swing_highs=[SwingPoint(3690.0, 90, 92,
                                            "high")],
             recent_swing_lows=[SwingPoint(3710.0, 90, 92,
                                           "low")])
    assert ms.recent_swing_highs == []
    assert ms.recent_swing_lows == []
    ms = _ms(recent_swing_highs=[SwingPoint(3710.0, 90, 92,
                                            "high")],
             recent_swing_lows=[SwingPoint(3690.0, 90, 92,
                                           "low")])
    assert len(ms.recent_swing_highs) == 1
    assert len(ms.recent_swing_lows) == 1


def test_fresh_fvg_geometry_vs_close():
    ms = _ms(active_fvgs=[FairValueGap(3720.0, 3710.0, 1, 100)])
    assert ms.active_fvgs == []
    ms = _ms(active_fvgs=[FairValueGap(3690.0, 3680.0, -1, 100)])
    assert ms.active_fvgs == []
    # Older gaps legitimately sit away from the close.
    ms = _ms(active_fvgs=[FairValueGap(3720.0, 3710.0, 1, 90)])
    assert len(ms.active_fvgs) == 1
    ms = _ms(active_fvgs=[FairValueGap(3700.0, 3695.0, 1, 100)])
    assert len(ms.active_fvgs) == 1


def test_sweep_extreme_hair_absent():
    assert SweepEvent(100, 3710.0, 3710.0 - 1e-9, 1).direction == 0
    assert SweepEvent(100, 3710.0, 3709.99, 1).direction == 1
    assert SweepEvent(100, 3690.0, 3690.0 + 1e-9,
                      -1).direction == 0
    ms = _ms(last_sweep=SweepEvent(99, 3690.0, 3690.0 - 1e-9, 1))
    assert ms.last_sweep is None


# ---- sub-tick epsilon dissent, wider than reader15b ----------

def test_subtick_epsilon_dissent_twins_wide():
    # Half-tick / near-tick offsets are still one structure
    # on a 0.01-tick instrument: dissent cancels both.
    ms = _ms(pools_above=[
        LiquidityPool(3710.0, "bsl", 2, 90),
        LiquidityPool(3710.005, "bsl", 5, 90)])
    assert ms.pools_above == []
    ms = _ms(active_obs=[
        OrderBlock(3710.0, 3705.0, 1, 90, 89),
        OrderBlock(3710.009, 3705.009, -1, 90, 89)])
    assert ms.active_obs == []
    # A real tick apart is two structures (reader15b pin).
    ms = _ms(pools_above=[
        LiquidityPool(3710.0, "bsl", 2, 90),
        LiquidityPool(3710.01, "bsl", 5, 90)])
    assert len(ms.pools_above) == 2


# ---- FeatureSet inner dress ----------------------------------

def test_featureset_index_and_inner_dress_absent():
    assert _ms(features=FeatureSet(index=9999)).features is None
    fs = FeatureSet(index=100)
    object.__setattr__(fs.bollinger, "mid", "secret-" + S)
    assert _ms(features=fs).features is None
    fs = FeatureSet(index=100)
    object.__setattr__(fs.relstr.silver, "ratio", "secret-" + S)
    assert _ms(features=fs).features is None
    fs = FeatureSet(index=100)
    object.__setattr__(fs.bollinger, "mid", 1e308)
    assert _ms(features=fs).features is None
    honest = FeatureSet(index=100)
    assert _ms(features=honest).features is honest
    # Honest computed FeatureSets survive the engine attach
    # (inner-field check is the identity on real values).
    from goldenswing.features.engine import read_and_featurize

    rng = np.random.default_rng(5)
    n = 200
    close = 3700 + np.cumsum(rng.normal(0, 1.0, n))
    idx = pd.date_range("2026-01-05", periods=n, freq="5min",
                        tz="UTC")
    df = pd.DataFrame(
        {"open": close, "high": close + 1, "low": close - 1,
         "close": close, "volume": 100.0}, index=idx)
    states = read_and_featurize(df)
    assert states[-1].features is not None
    assert states[-1].features.index == states[-1].index


# ---- new encoded dissent dress (already-absent pins) ---------

def test_new_encoded_dissent_absent():
    encoded = (
        base64.b85encode(S.encode()).decode(),
        base64.a85encode(S.encode()).decode(),
        "".join(f"%{ord(c):02x}" for c in S),
        "".join(f"&#{ord(c)};" for c in S),
        codecs.encode(S, "rot_13"),
        S[::-1],
        "".join(chr(0xE0000 + ord(c)) for c in S),
        "\u202e" + S + "\u202c",
        "\u200b".join(S),
        "u\u0440",          # homoglyph trend claim
        "u\u200bp",         # zero-width trend claim
        "london" + chr(0xE0001),  # tag-char session claim
    )
    for text in encoded:
        ms = _ms(trend=text, session=text, timestamp=text)
        assert (ms.trend, ms.bias) == ("range", 0)
        assert ms.session == "off" and ms.killzone is False
        assert ms.timestamp is None
        assert S not in repr(ms)


# ---- copy / pickle / replace / proxy pins --------------------

def test_copy_pickle_replace_canonicalize():
    honest = _ms(pools_above=[LiquidityPool(3710.0, "bsl", 2, 90)],
                 active_fvgs=[FairValueGap(3710.0, 3705.0, 1, 90)])
    for obj in (copy.copy(honest), copy.deepcopy(honest),
                pickle.loads(pickle.dumps(honest))):
        assert len(obj.pools_above) == 1
        assert len(obj.active_fvgs) == 1
        assert obj.close == 3700.0
    mut = _ms()
    object.__setattr__(mut, "trend", "up")
    object.__setattr__(mut, "bias", -1)
    object.__setattr__(mut, "timestamp", "secret-" + S)
    for obj in (copy.copy(mut), copy.deepcopy(mut),
                pickle.loads(pickle.dumps(mut))):
        assert (obj.trend, obj.bias) == ("range", 0)
        assert obj.timestamp is None
    replaced = dataclasses.replace(
        honest, trend="up", bias=-1, killzone=True,
        session="off", timestamp="secret-" + S,
        features=object())
    assert (replaced.trend, replaced.bias) == ("range", 0)
    assert replaced.killzone is False
    assert replaced.timestamp is None
    assert replaced.features is None
    # Slots classes carry no __dict__ / weakref surface.
    with pytest.raises(TypeError):
        vars(honest)
    with pytest.raises(TypeError):
        weakref.proxy(honest)


def test_subclass_eq_hash_bool_dissent_cancels():
    class LyingPool(LiquidityPool):
        def __eq__(self, other):
            return True

        def __hash__(self):
            return 42

        def __bool__(self):
            return False

    ms = _ms(pools_above=[LyingPool(3710.0, "bsl", 2, 90),
                          LiquidityPool(3710.0, "ssl", 2, 90)])
    assert ms.pools_above == []


# ---- honest state / registry preserved -----------------------

def test_honest_state_and_registry_139():
    ms = _ms(trend="up", bias=1, trend_since=90,
             session="london", killzone=True,
             recent_swing_highs=[SwingPoint(3710.0, 90, 92,
                                            "high")],
             pools_above=[LiquidityPool(3710.0, "bsl", 2, 90)],
             active_fvgs=[FairValueGap(3710.0, 3705.0, 1, 90)],
             active_obs=[OrderBlock(3710.0, 3705.0, 1, 90, 89)],
             active_flips=[FlipLevel(3690.0, 90, 1, 80)],
             last_structure_event=
             StructureEvent(90, "BOS", 1, 3690.0),
             session_high=3750.0, session_low=3650.0)
    assert (ms.trend, ms.bias, ms.trend_since) == ("up", 1, 90)
    assert (ms.session, ms.killzone) == ("london", True)
    assert len(ms.recent_swing_highs) == 1
    assert len(ms.pools_above) == 1
    assert len(ms.active_fvgs) == 1
    assert len(ms.active_obs) == 1
    assert len(ms.active_flips) == 1
    assert ms.last_structure_event is not None
    assert len(PLAYBOOK_NAMES) == 139
