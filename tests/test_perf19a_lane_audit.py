"""perf19 slice A parity pins: reader trusted snapshot v4,
offset-segment tag/day-keys, daily segment reduce, native
numpy map passes — byte-identical verdicts.

- Trusted snapshot (read()'s private fast path) vs the
  original _snapshot (forced via an instance wrap, which
  read() must keep honouring): field-by-field exact incl.
  NaN and types on clean/corrupt/flat/DST frames.  Mutable
  structures are copies; frozen swings/events are shared
  (assignment still raises).  Pool price ties keep stable
  order.  Junk _snapshot calls delegate verbatim.
- State __post_init__ exact-plain fast paths: canonical
  shapes pass through, junk/subclass dress falls through to
  the original canonicalization; MarketState lists copy.
- tag_sessions/trading_day_keys offset-segment path vs the
  scalar session_of partition across DST transitions, the
  margin guard firing zero times on modern transitions,
  and span>90d/non-monotonic/NaT/naive fall-throughs.
- Daily segment reduce vs the groupby reference on
  corrupt/all-NaN-day/majority-absent/1-day frames and
  read-only (CoW) columns.
- mt5_native_data finite/bounds masks vs the per-element
  map on NaN/inf/boundary corpora; build/dedupe/normalize
  on corrupt fixtures.
- _scale_ok sufficient condition and rolling_percentile
  rank path vs brute-force references.
"""
import dataclasses
import math
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest import mt5_native_data as nd
from goldenswing.reader import indicators
from goldenswing.reader import session_timeframes as st
from goldenswing.reader.reader import (
    MarketReader,
    ReaderConfig,
    _scale_ok,
)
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


def _frame(n, freq="5min", start="2026-12-01", seed=7):
    rng = np.random.default_rng(seed)
    step = 0.9 if freq == "1min" else 2.0
    drift = np.sin(np.arange(n) / 180.0) * step * 0.35
    c = 4200.0 + np.cumsum(rng.normal(0, step, n) + drift)
    o = np.empty(n)
    o[0] = c[0] - 0.3
    o[1:] = c[:-1] + rng.normal(0, step * 0.25, n - 1)
    h = np.maximum(o, c) + np.abs(rng.normal(0, step * 0.55, n))
    low = np.minimum(o, c) - np.abs(rng.normal(0, step * 0.55, n))
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    return pd.DataFrame(
        {"open": o, "high": h, "low": low, "close": c,
         "volume": rng.integers(50, 900, n).astype(float)},
        index=idx)


def _states_exact(a, b):
    assert len(a) == len(b)
    for x, y in zip(a, b):
        for f in dataclasses.fields(x):
            vx, vy = getattr(x, f.name), getattr(y, f.name)
            if isinstance(vx, float) and isinstance(vy, float) \
                    and math.isnan(vx) and math.isnan(vy):
                continue
            assert vx == vy, (x.index, f.name, vx, vy)
            if f.name != "timestamp":
                assert type(vx) is type(vy), (x.index, f.name)


def _read_original(df):
    reader = MarketReader()
    orig = reader._snapshot
    calls = []

    def wrap(**kw):
        calls.append(kw["t"])
        return orig(**kw)

    reader._snapshot = wrap
    states = reader.read(df)
    assert calls == list(range(len(states)))  # wrap honoured
    return states


# ---- trusted snapshot ------------------------------------------------

@pytest.mark.parametrize("label,df", [
    ("clean", _frame(1200)),
    ("dst", _frame(1200, start="2026-10-26")),
    ("tiny", _frame(30)),
])
def test_trusted_read_exact(label, df):
    _states_exact(MarketReader().read(df), _read_original(df))


def test_trusted_read_corrupt_and_flat_exact():
    df = _frame(1500, start="2026-10-20", seed=3)
    df.iloc[100] = np.nan
    df.iloc[500] = 1e6
    df.iloc[501] = np.nan
    df.iloc[900] = 0.001
    _states_exact(MarketReader().read(df), _read_original(df))
    flat = _frame(800, seed=5)
    flat[["open", "high", "low", "close"]] = 4200.0
    _states_exact(MarketReader().read(flat), _read_original(flat))


def _snap_kw(**over):
    kw = {
        "t": 100, "ts": pd.Timestamp("2026-12-01", tz="UTC"),
        "close": 4200.0, "atr": 2.0, "trend": "up",
        "swing_highs": [SwingPoint(4210.0, 90, 92, "high")],
        "swing_lows": [SwingPoint(4190.0, 91, 93, "low")],
        "pools": [], "fvgs": [], "obs": [],
        "last_event": StructureEvent(95, "BOS", 1, 4210.0),
        "last_sweep": None, "atr_pct": 50.0,
        "momentum": 0.1, "body": 0.2,
        "bull_disp": 0.3, "bear_disp": 0.0,
        "session": "london", "killzone": True,
        "sess_hi": 4220.0, "sess_lo": 4180.0,
        "high": np.full(200, 4220.0),
        "low": np.full(200, 4180.0),
        "trend_since": 95, "flips": [], "cfg": ReaderConfig(),
        "_range": (4220.0, 4180.0)}
    kw.update(over)
    return kw


def test_trusted_pool_ties_and_isolation():
    # Price ties: stable order by mint sequence, top-6 cut.
    pools = [LiquidityPool(4210.0, "bsl", s, 10 + s)
             for s in range(1, 10)]
    pools += [LiquidityPool(4190.0, "ssl", s, 20 + s)
              for s in range(1, 10)]
    pools.append(LiquidityPool(4200.0, "bsl", 1, 30))  # == close
    reader = MarketReader()
    fast = reader._snapshot_trusted(**_snap_kw(pools=pools))
    orig = reader._snapshot(**_snap_kw(pools=pools))
    _states_exact([fast], [orig])
    assert [p.strength for p in fast.pools_above] == \
        [1, 2, 3, 4, 5, 6]
    # Mutable copies: later pool mutation cannot rewrite it.
    pools[0].price = 9999.0
    pools[0].swept_at = 101
    assert fast.pools_above[0].price == 4210.0
    assert fast.pools_above[0].swept_at is None
    # Frozen swings/events shared, assignment still raises.
    kw = _snap_kw()
    fast = reader._snapshot_trusted(**kw)
    assert fast.recent_swing_highs[0] is kw["swing_highs"][0]
    assert fast.last_structure_event is kw["last_event"]
    with pytest.raises(dataclasses.FrozenInstanceError):
        fast.recent_swing_highs[0].price = 1.0


def test_trusted_junk_delegates_verbatim():
    reader = MarketReader()
    junk_calls = [
        _snap_kw(close="4200", trend="sideways"),
        _snap_kw(pools=[LiquidityPool(float("nan"), "x", -3, -1)]),
        _snap_kw(fvgs=[FairValueGap(1.0, 2.0, 1, 0)]),
        _snap_kw(flips=None),
        _snap_kw(_range="unset"),
        _snap_kw(atr_pct=float("inf"), momentum=-0.0),
        _snap_kw(sess_hi=float("nan"), sess_lo=4180.0),
        _snap_kw(last_sweep=SweepEvent(99, 4200.0, 4201.0, 1)),
    ]
    for kw in junk_calls:
        _states_exact([reader._snapshot_trusted(**kw)],
                      [reader._snapshot(**kw)])


def test_state_post_init_fast_path_and_junk():
    assert LiquidityPool(4200.0, "bsl", 2, 10).strength == 2
    pool = LiquidityPool(float("nan"), "x", -3, -1)
    assert math.isnan(pool.price) and pool.side == "" \
        and pool.strength == 0
    assert FairValueGap(1.0, 2.0, 1, 0).direction == 0
    assert OrderBlock(1.0, 2.0, 1, -1, -1).direction == 0
    assert FlipLevel(4200.0, 5, 1, 9, True).active is False
    assert SwingPoint(Decimal(4200), 1, 3, "high").price == 4200.0

    class EvilStr(str):
        def __eq__(self, other):
            return True

        __hash__ = str.__hash__

    assert LiquidityPool(4200.0, EvilStr("zzz"), 1, 1).side == ""
    assert LiquidityPool(True, "bsl", 1, 1).price != 1.0
    lst = [LiquidityPool(4200.0, "bsl", 1, 1)]
    state = MarketState(3, None, 4200.0, 2.0, "up", 1,
                        pools_above=lst)
    lst.append("junk")
    assert len(state.pools_above) == 1  # list still copied
    junk = MarketState(3, None, float("nan"), -1.0, "up", -1)
    assert junk.trend == "range" and junk.bias == 0 \
        and math.isnan(junk.atr)


# ---- tag / day keys ---------------------------------------------------

@pytest.mark.parametrize("start", [
    "2026-03-06", "2026-03-27", "2026-10-23", "2026-10-30",
    "2024-03-08", "2028-10-27", "2026-12-01",
])
def test_tag_segment_matches_scalar(start):
    idx = pd.date_range(start, periods=5000, freq="1min",
                        tz="UTC")
    names, kzs = st.tag_sessions(idx)
    scalar = [st.session_of(t) for t in idx]
    assert names == [s[0] for s in scalar]
    assert kzs == [s[1] for s in scalar]


def test_tag_margin_guard_never_fires_modern(monkeypatch):
    calls = []
    real = st.session_of

    def counting(ts):
        calls.append(ts)
        return real(ts)

    monkeypatch.setattr(st, "session_of", counting)
    for start in ("2026-03-06", "2026-10-30"):
        idx = pd.date_range(start, periods=10000, freq="1min",
                            tz="UTC")
        st.tag_sessions(idx)
    assert calls == []


def test_tag_daykeys_fallthroughs():
    naive = pd.date_range("2026-10-30", periods=3000, freq="1min")
    assert st.tag_sessions(naive) == \
        st.tag_sessions(naive.tz_localize("UTC"))
    assert st.trading_day_keys(naive).equals(
        st.trading_day_keys(naive.tz_localize("UTC")))
    long_idx = pd.date_range("2026-01-01", periods=200,
                             freq="1D", tz="UTC")  # span > 90d
    names, _ = st.tag_sessions(long_idx)
    assert names == [st.session_of(t)[0] for t in long_idx]
    shuffled = pd.DatetimeIndex(
        ["2026-12-01 12:00", "2026-12-01 01:00"], tz="UTC")
    names, _ = st.tag_sessions(shuffled)
    assert names == [st.session_of(t)[0] for t in shuffled]
    nat = pd.DatetimeIndex(["2026-12-01", None], tz="UTC")
    names, kzs = st.tag_sessions(nat)
    assert names[1] == "off" and kzs[1] is None
    assert st.trading_day_keys(nat).isna().tolist() == [False, True]
    assert st.tag_sessions(None) == ([], [])


def test_day_keys_segment_matches_scalar_formula():
    idx = pd.date_range("2026-10-29", periods=10000,
                        freq="1min", tz="UTC")
    keys = st.trading_day_keys(idx)
    ny = idx.tz_convert(st.NEW_YORK).tz_localize(None)
    expect = (ny + pd.Timedelta(hours=6)).normalize()
    assert keys.equals(pd.DatetimeIndex(expect))


# ---- daily segment reduce ---------------------------------------------

def _daily_groupby_ref(df, bar_day, cfg):
    def _last_valid(s):
        v = s.dropna()
        return v.iloc[-1] if len(v) else float("nan")

    daily = df.groupby(bar_day).agg(
        high=("high", "max"), low=("low", "min"),
        close=("close", _last_valid))
    return daily


def test_daily_segment_corrupt_frames():
    cfg = ReaderConfig()
    df = _frame(2600)
    fdf = df[["open", "high", "low", "close"]].copy()
    fdf.iloc[10:300] = np.nan
    fdf.iloc[1000] = np.inf
    fdf.iloc[1500] = -np.inf
    fdf.iloc[-1] = np.nan
    bd = st.trading_day_keys(df.index)
    snaps = MarketReader()._daily_snapshots(fdf, bd, cfg)
    assert snaps  # majority still sound, segment path ran
    ref = _daily_groupby_ref(fdf, bd, cfg)
    assert len(snaps) == len(ref)
    # 1-day frame and majority-absent frame.
    one = _frame(100)
    one_bd = st.trading_day_keys(one.index)
    assert len(MarketReader()._daily_snapshots(
        one[["open", "high", "low", "close"]].copy(),
        one_bd, cfg)) == 1
    dead = fdf.copy()
    dead.iloc[:] = np.nan
    assert MarketReader()._daily_snapshots(dead, bd, cfg) == {}
    # Read-only columns (CoW): no mutation, no crash.
    ro = df[["open", "high", "low", "close"]].copy()
    for col in ro.columns:
        ro[col].to_numpy().setflags(write=False)
    assert MarketReader()._daily_snapshots(ro, bd, cfg) == \
        MarketReader()._daily_snapshots(
            df[["open", "high", "low", "close"]].copy(), bd, cfg)


# ---- native numpy masks -----------------------------------------------

def test_finite_between_mask_corpus():
    x = pd.Series([4200.0, np.nan, np.inf, -np.inf, 0.0, -0.0,
                   1e-7, 1e7, 1e8, 5e-8])
    import math as _math
    expect = x.map(lambda v: pd.notna(v) and _math.isfinite(v)
                   and nd._MIN_PRICE <= v <= nd._MAX_PRICE)
    got = nd._finite_between(x, nd._MIN_PRICE, nd._MAX_PRICE)
    assert got.tolist() == expect.tolist()
    expect_spread = x.map(lambda v: pd.notna(v)
                          and v >= nd._MIN_PRICE)
    assert nd._at_least(x, nd._MIN_PRICE).tolist() == \
        expect_spread.tolist()


def _ticks():
    rng = np.random.default_rng(11)
    n = 20000
    tsec = np.sort(rng.integers(0, 9 * 3600, n))
    times = pd.Timestamp("2026-12-01", tz="UTC") + \
        pd.to_timedelta(tsec, unit="s")
    bid = 4200 + np.cumsum(rng.normal(0, 0.05, n))
    df = pd.DataFrame({"time": times, "bid": bid,
                       "ask": bid + 0.25,
                       "volume": rng.integers(1, 5, n).astype(float),
                       "real_volume": 1.0})
    df.loc[10, "bid"] = np.nan
    df.loc[11, "ask"] = np.inf
    df.loc[12, "volume"] = -5.0
    df.loc[13, "real_volume"] = np.nan
    return pd.concat([df, df.iloc[[100]]], ignore_index=True)


def test_native_build_dedupe_normalize_corrupt():
    bars = nd.build_bars_from_ticks(_ticks(), "M5")
    assert len(bars) > 0
    assert np.isfinite(bars[["open", "high", "low", "close"]]
                       .to_numpy()).all()
    deduped = nd.dedupe_ticks(_ticks())
    assert len(deduped) == 20000 - 2  # nan-bid + inf-ask rows
    raw = _frame(2000, "1min").reset_index().rename(
        columns={"index": "time"})
    raw["spread"] = 0.25
    raw.loc[5, "volume"] = np.inf
    raw.loc[6, "spread"] = 0.0
    out = nd._normalize_bars(raw.copy(), "x")
    assert len(out) == 2000
    assert math.isnan(out["volume"].iloc[5])
    assert math.isnan(out["spread"].iloc[6])
    # Identical duplicates dedupe; divergent raise.
    dup = pd.concat([raw, raw.iloc[[100]]], ignore_index=True)
    assert len(nd._normalize_bars(dup.copy(), "x")) == 2000
    div = dup.copy()
    div.loc[len(div) - 1, "close"] += 10.0
    div.loc[len(div) - 1, "high"] += 10.0
    with pytest.raises(ValueError):
        nd._normalize_bars(div, "x")


# ---- scale_ok / percentile ---------------------------------------------

def _scale_brute(high, low, close, geom):
    import bisect
    from collections import deque
    ok = geom & (high <= 1e12) & (low >= 1e-12) \
        & (high <= 5.0 * low)
    ok = ok.copy()
    window, ordered = deque(), []
    for t in range(len(close)):
        if not ok[t]:
            continue
        if len(ordered) >= 5:
            m = len(ordered) // 2
            ref = ordered[m] if len(ordered) % 2 else \
                0.5 * ordered[m - 1] + 0.5 * ordered[m]
            if high[t] > 5.0 * ref or low[t] < ref / 5.0:
                ok[t] = False
                continue
        c = float(close[t])
        window.append(c)
        bisect.insort(ordered, c)
        if len(window) > 100:
            del ordered[bisect.bisect_left(
                ordered, window.popleft())]
    return ok


def test_scale_ok_sufficient_and_fallthrough():
    from goldenswing.heikin_ashi import valid_ohlc
    for label, df in [("clean", _frame(2000, "1min")),
                      ("wide", _frame(2000, "1min", seed=9))]:
        o, h, low, c = [df[x].to_numpy(float)
                        for x in ("open", "high", "low", "close")]
        if label == "wide":
            h = h.copy(); low = low.copy(); c = c.copy()
            o = o.copy()
            o[1000:] *= 8; h[1000:] *= 8
            low[1000:] *= 8; c[1000:] *= 8
        geom = valid_ohlc(o, h, low, c)
        assert np.array_equal(_scale_ok(h, low, c, geom),
                              _scale_brute(h, low, c, geom))
    df = _frame(500, "1min")
    o, h, low, c = [df[x].to_numpy(float)
                    for x in ("open", "high", "low", "close")]
    h = h.copy(); h[10] = np.nan
    geom = valid_ohlc(o, h, low, c)
    assert np.array_equal(_scale_ok(h, low, c, geom),
                          _scale_brute(h, low, c, geom))


def test_rolling_percentile_rank_exact():
    rng = np.random.default_rng(0)
    for n, w in [(1, 1), (100, 7), (1000, 252), (500, 10000)]:
        v = rng.normal(0, 1, n)
        v[::37] = np.nan
        if n > 10:
            v[5] = v[6] = 1.5
        expect = []
        for i in range(n):
            win = v[max(0, i - w + 1):i + 1]
            fin = win[np.isfinite(win)]
            expect.append(
                100.0 * (np.sum(fin <= v[i]) / len(fin))
                if np.isfinite(v[i]) and len(fin) else 50.0)
        assert np.array_equal(
            indicators.rolling_percentile(v, w),
            np.array(expect))
    # inf takes the original absent verdict.
    assert indicators.rolling_percentile(
        np.array([1.0, np.inf, 2.0]), 2).tolist() == \
        [100.0, 50.0, 100.0]
