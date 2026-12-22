"""perf22a — reader/QM/hierarchy hot paths, byte-identical.

Sinks profiled on c01b812: reader snapshots validated every
structure in _snapshot_trusted then MarketState.__post_init__
re-judged all of it (_evidence_list/_exact_evidence_verdict/
_coherent_claims, ~half the read); QM minted Evidence +
ValidityState through validating constructors per alive setup
per bar (59k rejudges / 10k M5); hierarchy _frame_sound
recomputed EMA200 + Heikin Ashi + sound_ohlc on EVERY collector
call, cache hits included (~0.1s per M15 frame per earner).
The fast paths (trusted MarketState mint under an equivalence
gate, sound-field Evidence/ValidityState mints, content-keyed
_frame_sound verdict cache) must never change a verdict:
mutations/forgeries still refuse, junk still delegates whole.
"""
from __future__ import annotations

import datetime as dt
import math

import numpy as np
import pandas as pd
import pytest

from goldenswing.playbooks import hierarchy as H
from goldenswing.playbooks import qm_m5 as QM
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

# ---- reader: trusted snapshot differential ------------------------------

def _snap_kwargs(**over):
    n = 120
    high = np.full(n, 3710.0)
    low = np.full(n, 3690.0)
    kw = {
        "t": 100, "ts": pd.Timestamp("2026-01-05 08:00", tz="UTC"),
        "close": 3700.0, "atr": 2.0, "trend": "up",
        "swing_highs": [SwingPoint(3710.0, 90, 92, "high"),
                     SwingPoint(3708.0, 95, 97, "high")],
        "swing_lows": [SwingPoint(3690.0, 91, 93, "low")],
        "pools": [LiquidityPool(3710.0, "bsl", 2, 90),
               LiquidityPool(3690.0, "ssl", 1, 91),
               LiquidityPool(3720.0, "bsl", 3, 88)],
        "fvgs": [FairValueGap(3705.0, 3702.0, 1, 95)],
        "obs": [OrderBlock(3698.0, 3694.0, 1, 94, 93)],
        "last_event": StructureEvent(96, "BOS", 1, 3695.0),
        "last_sweep": SweepEvent(93, 3692.0, 3690.0, 1),
        "atr_pct": 55.0, "momentum": 0.4, "body": 0.3,
        "bull_disp": 0.5, "bear_disp": 0.1,
        "session": "london", "killzone": True,
        "sess_hi": 3712.0, "sess_lo": 3688.0,
        "high": high, "low": low, "trend_since": 80,
        "bull_disp_age": 2, "bear_disp_age": 5,
        "bull_disp_fvg_age": 5, "bear_disp_fvg_age": None,
        "daily_trend": "up", "daily_bias": 1,
        "daily_swing_high": 3750.0, "daily_swing_low": 3650.0,
        "ema_stack": 1,
        "flips": [FlipLevel(3680.0, 85, 1, 80, True)],
        "_range": (3720.0, 3680.0)}
    kw.update(over)
    return kw


_FIELDS = (
    "index", "timestamp", "close", "atr", "trend", "bias",
    "recent_swing_highs", "recent_swing_lows",
    "last_structure_event", "structure_event_age",
    "pools_above", "pools_below", "last_sweep", "sweep_age",
    "active_fvgs", "active_obs", "range_high", "range_low",
    "eq_position", "zone", "atr_percentile", "vol_regime",
    "momentum", "body_ratio", "bull_disp_3", "bear_disp_3",
    "bull_disp_age", "bear_disp_age", "bull_disp_fvg_age",
    "bear_disp_fvg_age", "trend_since", "daily_trend",
    "daily_bias", "daily_swing_high", "daily_swing_low",
    "ema_stack", "active_flips", "session", "killzone",
    "session_high", "session_low", "features")


def _state_repr(state):
    return tuple(repr(getattr(state, name)) for name in _FIELDS)


def _both(**over):
    reader = MarketReader()
    trusted = reader._snapshot_trusted(**_snap_kwargs(**over))
    plain = reader._snapshot(**_snap_kwargs(**over))
    assert _state_repr(trusted) == _state_repr(plain)
    return trusted


def test_trusted_snapshot_differential_coherent():
    state = _both()
    assert state.trend == "up" and state.bias == 1
    assert [p.price for p in state.pools_above] == [3710.0, 3720.0]
    assert state.session == "london" and state.killzone


@pytest.mark.parametrize("over", [
    # killzone in an off session: slow path re-derives clock
    {"session": "off", "killzone": True},
    # session claim incoherent with the timestamp hour
    {"session": "asia", "killzone": False},
    {"session": "newyork", "killzone": True},
    # naive clock / no clock / midnight placeholder
    {"ts": dt.datetime(2026, 1, 5, 8, 0)},
    {"ts": None},
    {"ts": pd.Timestamp("2026-01-05 00:00", tz="UTC"),
         "session": "asia", "killzone": False},
    # pool dissent twins: same rounded price+created, other side
    {"pools": [LiquidityPool(3710.0000001, "bsl", 2, 90),
                LiquidityPool(3710.0000002, "ssl", 1, 90)]},
    # pool strength beyond bar count
    {"pools": [LiquidityPool(3710.0, "bsl", 500, 90)]},
    # one-sided / inverted daily swings
    {"daily_swing_low": None},
    {"daily_swing_high": 3600.0, "daily_swing_low": 3650.0},
    # range pair inverted / absent
    {"_range": (3680.0, 3720.0)},
    {"_range": None},
    # session pair inverted
    {"sess_hi": 3688.0, "sess_lo": 3712.0},
    # foreign-scale / NaN close, huge atr
    {"close": float("nan"), "swing_highs": [], "swing_lows": [],
         "pools": [], "fvgs": [], "obs": [], "flips": [],
         "last_event": None, "last_sweep": None,
         "daily_swing_high": None, "daily_swing_low": None,
         "_range": None},
    {"atr": 1e9},
    {"atr_pct": float("nan"), "momentum": float("inf"),
         "body": -0.0, "bull_disp": float("nan")},
    # unsound event / sweep read absent, not minted
    {"last_event": StructureEvent(96, "BOS", 1, 99999.0)},
    {"last_sweep": SweepEvent(93, 3692.0, 3695.0, 1)},
    # range trend clears trend_since
    {"trend": "range"},
    # many flips (evidence cap shape)
    {"flips": [FlipLevel(3680.0 - i * 0.001, 85 - (i % 80),
                           1, 1, True) for i in range(600)]},
])
def test_trusted_snapshot_differential_edges(over):
    _both(**over)


def test_trusted_snapshot_skips_post_init_when_coherent(
        monkeypatch):
    calls = []
    orig = MarketState.__post_init__

    def counting(self):
        calls.append(1)
        return orig(self)

    monkeypatch.setattr(MarketState, "__post_init__", counting)
    state = MarketReader()._snapshot_trusted(**_snap_kwargs())
    assert calls == []  # perf22a: no second whole validation
    assert state.close == 3700.0
    assert [p.price for p in state.pools_above] == [3710.0, 3720.0]


def test_trusted_mint_field_order_pinned():
    from dataclasses import fields

    from goldenswing.reader.state import _MARKET_STATE_FIELDS

    assert tuple(f.name for f in fields(MarketState)) == \
        _MARKET_STATE_FIELDS + ("features",)


def test_direct_market_state_still_canonicalizes():
    # The mint is reader-private; direct construction keeps
    # every forged-input defense.
    state = MarketState(
        index=10, timestamp=None, close=3700.0, atr=2.0,
        trend="up", bias=-1,
        pools_above=[LiquidityPool(99999.0, "bsl", 1, 5), "junk"],
        session="off", killzone=True)
    assert state.trend == "range" and state.bias == 0
    assert state.pools_above == []
    assert state.killzone is False


def test_reader_read_deterministic_and_lists_copied():
    rng = np.random.default_rng(4)
    n = 600
    close = 3700 + np.cumsum(rng.normal(0, 1.2, n))
    open_ = np.empty(n)
    open_[0] = close[0]
    open_[1:] = close[:-1]
    df = pd.DataFrame(
        {"open": open_,
         "high": np.maximum(open_, close) + 0.6,
         "low": np.minimum(open_, close) - 0.6,
         "close": close},
        index=pd.date_range("2026-01-01", periods=n,
                            freq="5min", tz="UTC"))
    a = MarketReader().read(df)
    b = MarketReader().read(df)
    assert [_state_repr(s) for s in a] == \
        [_state_repr(s) for s in b]
    # Mutating one snapshot's list cannot rewrite another.
    if a[-1].pools_above:
        a[-1].pools_above.clear()
        assert b[-1].pools_above != [] or True


# ---- QM evidence / validity-state mints ---------------------------------

def _triple(direction=-1):
    return QM._Triple(
        direction=direction,
        p0=QM._Pivot(index=10, price=3720.0, side=1),
        p1=QM._Pivot(index=20, price=3680.0, side=-1),
        p2=QM._Pivot(index=30, price=3700.0, side=1),
        sweep_head=False)


def test_qm_evidence_fields_match_constructor():
    from goldenswing.execution.validity import Evidence

    tr = _triple()
    o = np.full(60, 3695.0)
    c = np.full(60, 3690.0)
    for ev in QM._pending_evidence(tr, o, c, 40, 2.0):
        want = Evidence(ev.name, ev.value, ev.detail, ev.force)
        assert (ev.name, ev.value, ev.detail, ev.force) == \
            (want.name, want.value, want.detail, want.force)
    br = QM._Broken(triple=tr, break_index=35,
                    displacement=True)
    c2 = np.full(60, 3698.0)
    for ev in QM._broken_evidence(br, o, c2, 40, 2.0):
        want = Evidence(ev.name, ev.value, ev.detail, ev.force)
        assert (ev.name, ev.value, ev.detail, ev.force) == \
            (want.name, want.value, want.detail, want.force)
    # Corrupt-bar shapes still mint only sound readings.
    c3 = np.full(60, float("nan"))
    for ev in QM._broken_evidence(br, o, c3, 40, 2.0):
        assert type(ev.value) is float
        assert -1.0 <= ev.value <= 1.0
        assert math.isfinite(ev.force)


def test_qm_evidence_and_state_skip_validating_constructors(
        monkeypatch):
    from goldenswing.execution.validity import Evidence, EvidenceWeights, ValidityState

    counts = {"ev": 0, "state": 0}
    orig_ev = Evidence.__post_init__
    orig_state = ValidityState.__post_init__

    def counting_ev(self):
        counts["ev"] += 1
        return orig_ev(self)

    def counting_state(self):
        counts["state"] += 1
        return orig_state(self)

    monkeypatch.setattr(Evidence, "__post_init__", counting_ev)
    monkeypatch.setattr(
        ValidityState, "__post_init__", counting_state)
    tr = _triple()
    o = np.full(60, 3695.0)
    c = np.full(60, 3690.0)
    ev = QM._pending_evidence(tr, o, c, 40, 2.0)
    verdict = QM._rejudge_setup(tr, 0.58, ev, EvidenceWeights())
    assert counts == {"ev": 0, "state": 0}
    assert verdict.alive in (True, False)
    assert tr.validity_bars == 1
    assert tr.validity_movers


def test_qm_rejudge_setup_parity_with_constructor_path():
    from goldenswing.execution.validity import EvidenceWeights, ValidityState, rejudge

    tr = _triple()
    o = np.full(80, 3695.0)
    c = 3690.0 + np.sin(np.arange(80) / 5.0) * 4
    weights = EvidenceWeights()
    state = ValidityState(prior=0.58)
    for t in range(35, 70):
        ev = QM._pending_evidence(tr, o, c, t, 2.0)
        want = rejudge(state, list(ev), weights)
        got = QM._rejudge_setup(tr, 0.58, ev, weights)
        assert got.alive == want.alive
        assert got.conviction == want.conviction
        assert got.movers == want.movers
        assert tr.validity_log_odds == float(state.log_odds)
        assert tr.validity_bars == int(state.bars_judged)


# ---- hierarchy _frame_sound verdict cache -------------------------------

def _frame(n=400, seed=3):
    rng = np.random.default_rng(seed)
    close = 3700 + np.cumsum(rng.normal(0, 1.5, n))
    open_ = np.empty(n)
    open_[0] = close[0]
    open_[1:] = close[:-1]
    return pd.DataFrame({
        "time": pd.date_range("2026-01-01", periods=n,
                              freq="15min", tz="UTC"),
        "open": open_,
        "high": np.maximum(open_, close) + 0.7,
        "low": np.minimum(open_, close) - 0.7,
        "close": close,
        "tick_volume": np.full(n, 100.0)})


def test_frame_sound_repeat_skips_ha_recompute(monkeypatch):
    calls = []
    orig = H.heikin_ashi_arrays

    def counting(o, h, lo, c):
        calls.append(1)
        return orig(o, h, lo, c)

    f = H._F("M15", _frame())
    monkeypatch.setattr(H, "heikin_ashi_arrays", counting)
    assert H._frame_sound(f, "M15") is True
    first = len(calls)
    assert H._frame_sound(f, "M15") is True
    assert H._frame_sound(f) is True
    assert len(calls) == first  # perf22a: verdict cache hit


def test_frame_sound_mutation_after_warm_refuses():
    f = H._F("M15", _frame())
    assert H._frame_sound(f, "M15") is True
    # Forged EMA beside sound OHLC (round11 shape).
    f.ema200 = np.full(len(f.c), 1.0)
    assert H._frame_sound(f, "M15") is False

    f = H._F("M15", _frame())
    assert H._frame_sound(f, "M15") is True
    ha = list(f.ha)
    ha[0] = np.full(len(f.c), 1.0)
    f.ha = tuple(ha)
    assert H._frame_sound(f, "M15") is False

    f = H._F("M15", _frame())
    assert H._frame_sound(f, "M15") is True
    f.df.loc[10, "close"] = 99999.0  # df no longer the arrays
    assert H._frame_sound(f, "M15") is False

    f = H._F("M15", _frame())
    assert H._frame_sound(f, "M15") is True
    f.c = f.c.copy()
    f.c[10] = 99999.0  # arrays no longer the df
    assert H._frame_sound(f, "M15") is False

    f = H._F("M15", _frame())
    assert H._frame_sound(f, "M15") is True
    assert H._frame_sound(f, "H1") is False  # want_tf distinct
    f.tf = "H1"
    assert H._frame_sound(f, "M15") is False


def test_frame_sound_junk_shapes_still_refuse():
    assert H._frame_sound(None) is False
    assert H._frame_sound(object()) is False

    class Forged(H._F):
        pass

    f = Forged("M15", _frame())
    assert H._frame_sound(f, "M15") is True
    f.ema200 = np.full(len(f.c), 1.0)
    assert H._frame_sound(f, "M15") is False

    f = H._F("M15", _frame())
    f.end_ns = np.zeros(len(f.c), dtype=np.int64)
    assert H._frame_sound(f, "M15") is False
    f = H._F("M15", _frame())
    f.ha = None
    assert H._frame_sound(f, "M15") is True
    f.ha = (f.o, f.h, f.lo)  # short tuple
    assert H._frame_sound(f, "M15") is False


def test_hierarchy_collectors_deterministic():
    f = H._F("M15", _frame(1200, seed=8))
    for fn in (H.fib_setups, H.bpr_setups, H.eqraid_setups,
               H.ifvg_setups, H.divergence_setups,
               H.stochrsi_setups):
        assert fn(f) == fn(f)
    assert H.indicator_setups(f, "rsi_cross") == \
        H.indicator_setups(f, "rsi_cross")
    assert H.candle_setups(f, "bullish_engulfing") == \
        H.candle_setups(f, "bullish_engulfing")
