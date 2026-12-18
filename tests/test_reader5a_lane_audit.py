"""Reader round5 slice A: degenerate fail-closed + composed
live-shape rehearsals (3700 bars at ~3700 XAUUSD, manual-position
and qualified-candidate state shapes)."""
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from goldenswing.reader import MarketReader, ReaderConfig, indicators, sessions
from goldenswing.reader import session_timeframes as st
from goldenswing.reader.state import (
    FairValueGap,
    LiquidityPool,
    MarketState,
    StructureEvent,
)

R = MarketReader()


def _frame(n=120, start="2026-12-01", freq="1h", price=3700.0):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    i = np.arange(n)
    leg = np.where((i % 360) < 25, 1.1,
                   np.where(((i - 180) % 360) < 25, -1.1, 0.0))
    c = price + np.cumsum(0.55 * np.sin(i / 7.0) + leg)
    o = np.concatenate(([price], c[:-1]))
    return pd.DataFrame(
        {"open": o, "high": np.maximum(o, c) + 0.3,
         "low": np.minimum(o, c) - 0.3, "close": c},
        index=idx)


def _key(s):
    return (s.index, round(s.close, 6) if np.isfinite(s.close) else None,
            s.trend, s.bias, round(s.atr, 6), round(s.eq_position, 6),
            s.zone, s.session, s.killzone, s.daily_bias, s.daily_trend,
            s.ema_stack, round(s.momentum, 6),
            tuple(p.price for p in s.pools_above),
            tuple(p.price for p in s.pools_below),
            tuple((g.top, g.bottom, g.direction) for g in s.active_fvgs),
            tuple((o.top, o.bottom, o.direction) for o in s.active_obs))


# ---- composed live-shape rehearsals ------------------------------------

def test_3700_bars_at_3700_coherent_and_prefix_causal():
    df = _frame(3700, start="2026-11-01", freq="5min")
    states = R.read(df)
    assert len(states) == 3700
    for s in states:
        assert np.isfinite(s.close) and 3600 < s.close < 3900
        assert s.atr >= 0 and np.isfinite(s.atr)
        assert s.bias in (-1, 0, 1) and s.daily_bias in (-1, 0, 1)
        assert 0.0 <= s.eq_position <= 1.0
        assert s.zone in ("premium", "discount", "equilibrium")
        assert [p.price for p in s.pools_above] == sorted(
            p.price for p in s.pools_above)
        assert all(p.price > s.close for p in s.pools_above)
        assert all(p.price < s.close for p in s.pools_below)
        assert all(g.top > g.bottom for g in s.active_fvgs)
        assert all(o.top >= o.bottom for o in s.active_obs)
    # Causality: reading a prefix reproduces the full read's prefix.
    prefix = R.read(df.iloc[:2500])
    assert [_key(s) for s in prefix] == [_key(s) for s in states[:2500]]


def test_manual_position_and_qualified_candidate_shapes():
    states = R.read(_frame(900, start="2026-11-20", freq="15min"))
    # Owner manual long near 3700: the state must offer coherent
    # liquidity both sides (stop pool below, target pool above).
    manual = [s for s in states if abs(s.close - 3700.0) < 3.0
              and s.pools_below and s.pools_above]
    assert manual
    s = manual[0]
    assert s.pools_below[0].price < s.close < s.pools_above[0].price
    # Qualified candidate shape a detector would take: trend+bias
    # agree, nearest zone in direction exists and is finite/ordered,
    # killzone/session named, displacement age known.
    qualified = []
    for s in states:
        if s.bias == 0 or not s.killzone:
            continue
        zone = s.nearest_fvg(s.bias) or s.nearest_ob(s.bias)
        if zone is not None and s.atr > 0:
            qualified.append((s, zone))
    assert qualified
    s, zone = qualified[0]
    assert (s.trend == "up") == (s.bias == 1)
    assert np.isfinite(zone.top) and np.isfinite(zone.bottom)
    assert zone.top >= zone.bottom and zone.direction == s.bias
    assert s.session in st.SESSIONS


def test_corrupt_duplicate_developing_bar_rehearsal():
    df = _frame(400, freq="15min")
    base = R.read(df)
    # Corrupt bar mid-frame: absent, mints no event/FVG at its bar,
    # close carries the last honest close.
    bad = df.copy()
    bad.iloc[200, bad.columns.get_loc("high")] = np.inf
    states = R.read(bad)
    assert len(states) == 400
    assert states[200].close == states[199].close
    assert all(e is None or e.index != 200
               for e in (states[200].last_structure_event,))
    assert all(g.created_at != 200 for g in states[200].active_fvgs)
    # Feed re-send: corrupt duplicate of the last bar must not
    # erase the valid bar or add a state.
    dup = pd.concat([df, df.iloc[[-1]].assign(close=np.nan, high=np.nan)])
    states = R.read(dup)
    assert len(states) == 400
    assert _key(states[-1]) == _key(base[-1])
    # Developing bar: mutating only the last bar leaves every
    # earlier state identical.
    dev = df.copy()
    dev.iloc[-1, dev.columns.get_loc("close")] += 4.0
    dev.iloc[-1, dev.columns.get_loc("high")] += 4.0
    states = R.read(dev)
    assert [_key(s) for s in states[:-1]] == [_key(s) for s in base[:-1]]


# ---- frame-shape degenerates -------------------------------------------

def test_nullable_na_frame_reads_like_nan_frame():
    df = _frame(120)
    nan_df = df.copy()
    nan_df.iloc[50, nan_df.columns.get_loc("close")] = np.nan
    na_df = df.copy()
    na_df["close"] = pd.array(
        [pd.NA if i == 50 else v for i, v in enumerate(df["close"])],
        dtype="Float64")
    int_df = df.copy()
    int_df["close"] = pd.array(
        [pd.NA if i == 50 else round(v)
         for i, v in enumerate(df["close"])], dtype="Int64")
    expected = [_key(s) for s in R.read(nan_df)]
    assert [_key(s) for s in R.read(na_df)] == expected
    assert len(R.read(int_df)) == 120  # NA bar absent, no crash


def test_multiindex_columns_absent_not_crash():
    df = _frame(30)
    df.columns = pd.MultiIndex.from_tuples(
        [("open", "x"), ("high", "x"), ("low", "x"), ("close", "x")])
    assert R.read(df) == []


def test_config_sanitized_override_cannot_bypass():
    class Evil(ReaderConfig):
        def sanitized(self):
            return None

    class Evil2(ReaderConfig):
        def sanitized(self):
            return ReaderConfig(fractal_n="x", atr_period=0)

    assert len(MarketReader(Evil()).read(_frame(60))) == 60
    assert len(MarketReader(Evil2()).read(_frame(60))) == 60
    reader = MarketReader()
    reader.cfg = "junk"
    assert len(reader.read(_frame(60))) == 60


# ---- indicator degenerates ---------------------------------------------

@pytest.mark.parametrize("values", [
    np.array([True, True, True]),
    np.array([3700 + 5j, 3701 + 0j]),
    np.array(["2026-01-01", "2026-01-02"], dtype="datetime64[ns]"),
    np.array([5, 6], dtype="timedelta64[s]"),
    np.array([b"3700", b"3701"]),
    [True, False],
])
def test_indicators_junk_arrays_absent(values):
    assert np.isnan(indicators.ema(values, 2)).all()
    assert (indicators.rolling_percentile(values, 2) == 50.0).all()


def test_indicators_coerce_and_body_ratio_junk():
    assert np.isnan(
        indicators.coerce_price_array(pd.Series([True, False]))).all()
    assert np.isnan(
        indicators.coerce_price_array(pd.Series([3700 + 5j]))).all()
    assert len(indicators.coerce_price_array("junk")) == 0
    out = indicators.body_ratio(_frame(5), np.array([True] * 5))
    assert np.isnan(out).all()
    out = indicators.body_ratio(_frame(5), np.array([1 + 1j] * 5))
    assert np.isnan(out).all()
    # Clean numeric-string array still parses (reader convention).
    assert indicators.ema(np.array(["3700", "3702"]), 2)[-1] > 3700


# ---- clock degenerates ---------------------------------------------------

def test_extreme_clock_absent_not_overflow():
    for ts in (datetime(9999, 12, 31, 23, 0, tzinfo=timezone.utc),
               datetime(1, 1, 1, 0, 0, tzinfo=timezone.utc)):
        assert st.session_of(ts) == ("off", None)
        assert st.mapping_for(ts).session == "off"
    assert sessions.session_of(
        datetime(9999, 12, 31, 23, 0, tzinfo=timezone.utc))[0] in (
            "off", "newyork", "overlap", "london", "asia")


def test_mapping_empty_phase_playbook_absent():
    m = st.mapping_for(pd.Timestamp("2026-01-01 12:00", tz="UTC"),
                       amd_phase="", playbook="")
    assert m.amd_phase is None and m.playbook is None
    assert not any(t.startswith("amd:") for t in m.tags)


# ---- snapshot / pool / order-block degenerates ---------------------------

def _snap_kw(**over):
    kw = {"t": 5, "ts": pd.Timestamp("2026-01-01", tz="UTC"),
          "close": 3700.0, "atr": 2.0, "trend": "up",
          "swing_highs": [], "swing_lows": [], "pools": [],
          "fvgs": [], "obs": [], "last_event": None,
          "last_sweep": None, "atr_pct": 50.0, "momentum": 0.0,
          "body": 0.0, "bull_disp": 0.0, "bear_disp": 0.0,
          "session": "london", "killzone": True,
          "sess_hi": 3710.0, "sess_lo": 3690.0,
          "high": np.full(10, 3710.0), "low": np.full(10, 3690.0)}
    kw.update(over)
    return kw


def test_snapshot_junk_fail_closed():
    s = R._snapshot(**_snap_kw(
        pools=[LiquidityPool(price=True, side="ssl", strength=1,
                             created_at=0),
               LiquidityPool(price=3690.0, side="junk", strength=1,
                             created_at=0)],
        fvgs=[object()], obs=[object()], flips=[object()],
        swing_highs=[object()], swing_lows=5,
        last_event=object(), last_sweep=object()))
    assert s.pools_below == [] and s.active_fvgs == []
    assert s.active_obs == [] and s.active_flips == []
    assert s.recent_swing_highs == [] and s.recent_swing_lows == []
    assert s.last_structure_event is None and s.last_sweep is None

    s = R._snapshot(**_snap_kw(close=True, atr=float("inf"), trend=123,
                               atr_pct=True, momentum=float("inf"),
                               sess_hi=float("inf"), sess_lo=3690.0,
                               killzone="yes", session="moon",
                               daily_bias=7, daily_trend="sideways",
                               ema_stack=9, bull_disp_age=-1,
                               trend_since=999))
    assert np.isnan(s.close) and s.atr == 0.0 and s.trend == "range"
    assert s.bias == 0 and s.atr_percentile == 50.0
    assert s.vol_regime == "normal" and s.momentum == 0.0
    assert np.isnan(s.session_high) and s.killzone is False
    assert s.session == "off" and s.daily_bias == 0
    assert s.daily_trend == "range" and s.ema_stack == 0
    assert s.bull_disp_age is None and s.trend_since is None

    for rng in [("x", 3690.0), (3710.0, None), (True, 0.0),
                (3690.0, 3710.0), np.array([3710.0, 3690.0]), (3710.0,)]:
        s = R._snapshot(**_snap_kw(_range=rng))
        assert np.isfinite(s.range_high) and s.range_high >= s.range_low
    s = R._snapshot(**_snap_kw(high=[3710.0] * 10, low="junk"))
    # One-sided range is absent as a pair (same contract as the
    # session range): half a dealing range is not a range.
    assert np.isnan(s.range_high) and np.isnan(s.range_low)


def test_add_pool_junk_mints_and_destroys_nothing():
    def run(price, side, atr, cfg=None):
        pools = [LiquidityPool(price=3690.0, side="ssl", strength=2,
                               created_at=0)]
        R._add_pool(pools, price, side, 5, atr, cfg or ReaderConfig())
        return [(p.price, p.side, p.strength) for p in pools]

    base = [(3690.0, "ssl", 2)]
    assert run(float("nan"), "ssl", 2.0) == base
    assert run(float("inf"), "ssl", 2.0) == base
    assert run(True, "ssl", 2.0) == base
    assert run(3710.0, "junk", 2.0) == base
    # Inf ATR / inf tolerance must not fuse a far pool into the real one.
    assert run(3000.0, "ssl", float("inf")) == base + [(3000.0, "ssl", 1)]
    assert run(3000.0, "ssl", 2.0,
               ReaderConfig(pool_merge_tol_atr=float("inf"))) == \
        base + [(3000.0, "ssl", 1)]
    assert run(3710.0, "bsl", 2.0, cfg=object()) == base + [(3710.0, "bsl", 1)]
    # Sound merge still merges.
    assert run(3690.05, "ssl", 2.0) == [(3690.0, "ssl", 3)]


def test_make_order_block_junk_absent():
    n = 10
    o = np.full(n, 3700.0)
    c = np.full(n, 3701.0)
    o[3], c[3] = 3702.0, 3700.0
    h = np.full(n, 3703.0)
    lo = np.full(n, 3699.0)
    br = np.zeros(n)
    br[5] = 2.0

    def run(direction=1, t=5, high=None, br_=None, cfg=None):
        ev = StructureEvent(index=t, kind="BOS", direction=direction,
                            level=3705.0)
        return R._make_order_block(
            ev, t, o, h if high is None else high, lo, c,
            br if br_ is None else br_, cfg or ReaderConfig())

    assert run() is not None
    assert run(direction=True) is None
    assert run(direction=2) is None
    assert run(t=50) is None
    assert run(br_=np.zeros(3)) is None
    nan_h = h.copy()
    nan_h[3] = np.nan
    assert run(high=nan_h) is None
    assert run(cfg=object()) is not None


def test_nearest_zone_container_and_direction_junk():
    ms = MarketState(index=0, timestamp=None, close=3700.0, atr=1.0,
                     trend="up", bias=1)
    ms.active_fvgs = 5
    assert ms.nearest_fvg(1) is None
    ms.active_fvgs = [FairValueGap(top=3710.0, bottom=3705.0,
                                   direction=1, created_at=0)]
    assert ms.nearest_fvg(1) is not None
    assert ms.nearest_fvg(1.0) is None
    assert ms.nearest_fvg(True) is None


def test_daily_snapshots_junk_bar_day_and_inf():
    df = _frame(30, freq="1D")
    assert R._daily_snapshots(df, [[1]] * 30, ReaderConfig()) == {}
    assert R._daily_snapshots(df, ["a"] * 30, ReaderConfig()) == {}
    inf_df = df.copy()
    inf_df["close"] = np.inf
    snaps = R._daily_snapshots(
        inf_df, pd.date_range("2026-12-01", periods=30, freq="1D"),
        ReaderConfig())
    assert all(v[0] == 0 and v[1] == "range" for v in snaps.values())
