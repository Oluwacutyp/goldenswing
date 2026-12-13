"""Perf6 lane audit: reader + trendlines parity-exact optimisations.

Each test pins a fast path against the original computation it
replaced (swing flags vs _is_swing, deque range vs hs/ls scan,
active-only lists, per-kind priors/seen vs the stream scan,
finite-mask validation vs the elementwise loop).
"""
from types import SimpleNamespace

import numpy as np
import pandas as pd

from goldenswing.features import trendlines as tl
from goldenswing.features.config import FeatureConfig
from goldenswing.reader.reader import MarketReader, ReaderConfig, _swing_flags
from goldenswing.reader.state import SwingPoint


def _frame(n=400, seed=3, corrupt=False):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2026-01-05", periods=n, freq="15min", tz="UTC")
    base = 4000 + np.cumsum(rng.normal(0, 1, n))
    df = pd.DataFrame(
        {"open": base, "high": base + abs(rng.normal(0, 1, n)),
         "low": base - abs(rng.normal(0, 1, n)),
         "close": base + rng.normal(0, .5, n),
         "volume": rng.integers(0, 5000, n).astype(float)}, index=idx)
    df["high"] = np.maximum(df["high"], df[["open", "close"]].max(axis=1))
    df["low"] = np.minimum(df["low"], df[["open", "close"]].min(axis=1))
    if corrupt and n > 60:
        df.iloc[10, 1] = np.inf
        df.iloc[20, 2] = np.nan
        df.iloc[30, 3] = -5
        df.iloc[40, 1] = df.iloc[40, 2]  # flat bar, equal extremes
    return df


def test_swing_flags_match_is_swing():
    reader = MarketReader()
    rng = np.random.default_rng(5)
    for n in (1, 2, 3, 5):
        for kind in ("high", "low"):
            for trial in range(6):
                arr = 4000 + np.cumsum(rng.normal(0, 1, 120))
                if trial == 1:
                    arr[::17] = np.nan
                elif trial == 2:
                    arr[::13] = np.inf
                elif trial == 3:
                    arr[:] = 4000.0  # all equal: strict-left fails
                flags = _swing_flags(arr, n, kind)
                expect = [reader._is_swing(arr, i, n, kind)
                          for i in range(len(arr))]
                assert flags.tolist() == expect


def test_swing_flags_junk_n_and_tiny():
    arr = np.arange(10.0)
    for n in (0, -1, True, 2.5, "2", None):
        assert not _swing_flags(arr, n, "high").any()
    assert not _swing_flags(np.arange(4.0), 2, "high").any()
    assert not _swing_flags(np.array([]), 1, "low").any()


def test_snapshot_range_tuple_and_none_match_unset():
    reader = MarketReader()
    df = _frame(60)
    high = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    swings_h = [SwingPoint(price=4010.0, index=10, confirmed_at=12,
                           kind="high"),
                SwingPoint(price=4020.0, index=30, confirmed_at=32,
                           kind="high")]
    swings_l = [SwingPoint(price=3990.0, index=11, confirmed_at=13,
                           kind="low"),
                SwingPoint(price=3980.0, index=31, confirmed_at=33,
                           kind="low")]
    kw = {"t": 40, "ts": df.index[40], "close": 4005.0, "atr": 2.0,
          "trend": "range", "swing_highs": swings_h,
          "swing_lows": swings_l, "pools": [], "fvgs": [], "obs": [],
          "last_event": None, "last_sweep": None, "atr_pct": 50.0,
          "momentum": 0.0, "body": 0.0, "bull_disp": 0.0,
          "bear_disp": 0.0, "session": "london", "killzone": False,
          "sess_hi": 4025.0, "sess_lo": 3975.0, "high": high,
          "low": low, "cfg": ReaderConfig()}
    unset = reader._snapshot(**kw)
    tup = reader._snapshot(**kw, _range=(4020.0, 3980.0))
    assert (unset.range_high, unset.range_low) == (4020.0, 3980.0)
    assert tup == unset
    # None = window fallback, same as unset with no swings in range
    kw_empty = {**kw, "swing_highs": [], "swing_lows": []}
    assert reader._snapshot(**kw, _range=None).range_high == \
        reader._snapshot(**kw_empty).range_high
    assert reader._snapshot(**kw, _range=None).range_low == \
        reader._snapshot(**kw_empty).range_low


def test_reader_range_matches_brute_force_swing_scan():
    # Recompute hs/ls from the full confirmed-swing history the
    # states expose cumulatively (recent lists are tails of it).
    df = _frame(600, seed=9)
    cfg = ReaderConfig(range_lookback=40)
    states = MarketReader(cfg).read(df)
    seen_h, seen_l = {}, {}
    for t, s in enumerate(states):
        for sp in s.recent_swing_highs:
            seen_h[sp.index] = sp
        for sp in s.recent_swing_lows:
            seen_l[sp.index] = sp
        hs = [sp.price for sp in seen_h.values()
              if sp.index >= t - 40 and sp.confirmed_at <= t]
        ls = [sp.price for sp in seen_l.values()
              if sp.index >= t - 40 and sp.confirmed_at <= t]
        if hs and ls:
            assert s.range_high == max(hs)
            assert s.range_low == min(ls)


def test_reader_running_lists_active_only_at_snapshot():
    # Snapshot lists hold shared objects that mutate later, so
    # pin active-only at snapshot-call time, not after the read.
    reader = MarketReader()
    orig = reader._snapshot
    checked = []

    def wrap(**kw):
        assert all(p.swept_at is None and p.cleared_at is None
                   for p in kw["pools"])
        assert all(g.mitigated_at is None for g in kw["fvgs"])
        assert all(o.mitigated_at is None for o in kw["obs"])
        assert all(f.active for f in kw["flips"])
        checked.append(kw["t"])
        return orig(**kw)

    reader._snapshot = wrap
    states = reader.read(_frame(800, seed=4, corrupt=True))
    assert checked == list(range(len(states)))


def _sp(kind, price, index, conf):
    return SimpleNamespace(kind=kind, price=price, index=index,
                           confirmed_at=conf)


def _junk_states(n=60):
    out = []
    for t in range(n):
        out.append(SimpleNamespace(
            index=t, atr=2.0,
            recent_swing_highs=[_sp("high", 4010 - t * 0.1,
                                    max(0, t - 2), t)],
            recent_swing_lows=[_sp("low", 3990 + t * 0.1,
                                   max(0, t - 2), t)]))
    return out


def test_trendline_priors_stream_fallback_matches_by_kind():
    df = _frame(120, seed=6)
    states = _junk_states(120)
    fast = tl._Builder(df, FeatureConfig())
    fast_out = [fast.update(t, s) for t, s in enumerate(states)]
    # Subclass shape: stream fed directly, by-kind left empty.
    slow = tl._Builder(df, FeatureConfig())
    orig_ingest = slow._ingest

    def stream_only(s):
        new = orig_ingest(s)
        slow._stream_by_kind = {"high": [], "low": []}
        slow._seen_by_kind = {"high": set(), "low": set()}
        return new

    slow._ingest = stream_only
    slow_out = [slow.update(t, s) for t, s in enumerate(states)]
    assert slow_out == fast_out
    assert [ln.snapshot() for ln in slow.lines] == \
        [ln.snapshot() for ln in fast.lines]


def test_trendline_seen_rebuild_after_direct_seen_add():
    df = _frame(60, seed=6)
    b = tl._Builder(df, FeatureConfig())
    b.seen.add(("high", 5))  # subclass-style direct add
    s = SimpleNamespace(index=10, atr=2.0,
                        recent_swing_highs=[_sp("high", 4010.0, 5, 7)],
                        recent_swing_lows=[])
    assert b._ingest(s) == []
    assert b.stream == []


def test_valid_between_finite_mask_matches_elementwise():
    df = _frame(200, seed=8, corrupt=True)
    b = tl._Builder(df, FeatureConfig())
    high, low, close = b.high, b.low, b.close
    for i1, i2 in [(0, 10), (5, 45), (9, 60), (19, 80), (29, 35),
                   (39, 120), (100, 199)]:
        for d in (1, -1):
            p1 = float(close[i1])
            slope = 0.01 * d
            tol = b.cfg.tl_tol_atr * 2.0
            expect = True
            for k in range(i1 + 1, i2):
                if not (np.isfinite(low[k]) and np.isfinite(high[k])
                        and np.isfinite(close[k])):
                    expect = False
                    break
                lp = p1 + slope * (k - i1)
                if d == 1 and (low[k] < lp - tol or close[k] < lp - tol):
                    expect = False
                    break
                if d == -1 and (high[k] > lp + tol
                                or close[k] > lp + tol):
                    expect = False
                    break
            assert b._valid_between(i1, p1, slope, d, i2, 2.0) == expect


def test_builder_extend_refreshes_derived_arrays():
    small = _frame(50, seed=6)
    big = _frame(120, seed=6)
    b = tl._Builder(small, FeatureConfig())
    b.extend(big)
    fresh = tl._Builder(big, FeatureConfig())
    assert b._finite.tolist() == fresh._finite.tolist()
    assert b._close_l == fresh._close_l
    states = _junk_states(120)
    assert [b.update(t, s) for t, s in enumerate(states)] == \
        [fresh.update(t, s) for t, s in enumerate(states)]


def test_reader_disp3_matches_slice_definition():
    # bull/bear_disp_3 via states vs body_ratio history slice max
    states = MarketReader().read(_frame(300, seed=12, corrupt=True))
    br = [s.body_ratio for s in states]
    for t, s in enumerate(states):
        window = br[max(0, t - 2):t + 1]
        assert s.bull_disp_3 == max(0.0, max(window))
        assert s.bear_disp_3 == max(0.0, max(-v for v in window))
