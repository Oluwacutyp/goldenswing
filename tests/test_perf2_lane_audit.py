"""Perf lane: optimized hot paths equal their brute-force
references exactly (day positions, histogram binning,
cross-clock visibility, body domination, swing prefix,
day grouping, defended swing)."""
import numpy as np
import pandas as pd

from goldenswing.live import day_context
from goldenswing.live.developing_value import DevelopingSeries
from goldenswing.live.mean_reversion import PreparedReversion, _defended_swing
from goldenswing.live.trend_momentum import (
    TF_DELTAS,
    PreparedFrame,
    first_bar_after,
    last_formation_bar,
    last_visible_bar,
)
from goldenswing.live.volume_profile import profile_histogram


def _frame(n=600, freq="15min", corrupt=False, nat=False,
           unsorted=False, undated=False, seed=3):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2026-01-05", periods=n, freq=freq,
                        tz="UTC")
    base = 4000 + np.cumsum(rng.normal(0, 1, n))
    df = pd.DataFrame({
        "open": base,
        "high": base + np.abs(rng.normal(0, 1, n)),
        "low": base - np.abs(rng.normal(0, 1, n)),
        "close": base + rng.normal(0, .5, n),
        "volume": rng.integers(0, 5000, n).astype(float)},
        index=idx)
    df["high"] = np.maximum(
        df["high"], df[["open", "close"]].max(axis=1))
    df["low"] = np.minimum(
        df["low"], df[["open", "close"]].min(axis=1))
    if corrupt:
        df.iloc[50, 1] = np.inf
        df.iloc[120, 4] = -3
        df.iloc[200, 2] = np.nan
    if nat:
        ix = list(df.index)
        ix[80] = pd.NaT
        df.index = pd.DatetimeIndex(ix)
    if unsorted:
        df = df.iloc[::-1]
    if undated:
        df = df.reset_index(drop=True)
    return df


def test_trading_day_keys_equal_scalar():
    for df in (_frame(), _frame(freq="1h"), _frame(nat=True)):
        keys = day_context.trading_day_keys(df.index)
        want = [None if pd.isna(ts)
                else day_context.trading_day_key(ts)
                for ts in df.index]
        assert keys == want
    naive = _frame()
    naive.index = naive.index.tz_localize(None)
    assert day_context.trading_day_keys(naive.index) == [
        day_context.trading_day_key(ts) for ts in naive.index]


def test_day_positions_equal_scan():
    for df in (_frame(), _frame(nat=True),
               _frame(unsorted=True), _frame(undated=True),
               _frame(freq="1h")):
        s = DevelopingSeries(df)
        for j in range(0, len(df), 17):
            key = s._keys[j]
            if key is None:
                want = list(range(j + 1)) if s._undated else []
            else:
                want = [i for i in range(j + 1)
                        if s._keys[i] == key]
            assert s.day_positions(j) == want
        assert s.day_positions(-1) == []
        assert s.day_positions(len(df)) == []
        assert s.day_positions(True) == []


def test_histogram_equal_where_loop():
    for df in (_frame(), _frame(corrupt=True),
               _frame(freq="1h", seed=9)):
        hist, status = profile_histogram(df)
        if hist is None:
            continue
        centers, bin_vol, edges = hist
        lo = float(df["low"].min())
        hi = float(df["high"].max())
        want_edges = np.linspace(lo, hi, 25)
        want_centers = (want_edges[:-1] + want_edges[1:]) / 2
        want = np.zeros(24)
        low = df["low"].to_numpy(dtype=float)
        high = df["high"].to_numpy(dtype=float)
        vol = df["volume"].to_numpy(dtype=float)
        for i in range(len(df)):
            touched = np.where((want_centers >= low[i])
                               & (want_centers <= high[i]))[0]
            if len(touched):
                want[touched] += vol[i] / len(touched)
            else:
                mid = (low[i] + high[i]) / 2.0
                want[int(np.argmin(
                    np.abs(want_centers - mid)))] += vol[i]
        assert status == "ok"
        assert np.array_equal(centers, want_centers)
        assert np.array_equal(edges, want_edges)
        assert np.array_equal(bin_vol, want)


def test_histogram_narrow_bar_nearest_bin():
    df = _frame(60)
    df["high"] = df["open"] + 0.001
    df["low"] = df["open"] - 0.001
    df.iloc[0, 1] = df.iloc[0, 0] + 100
    hist, status = profile_histogram(df)
    assert status == "ok" and hist is not None
    assert np.isclose(hist[1].sum(), df["volume"].sum())


def test_visibility_equal_shifted_ends():
    m15 = _frame(800, "15min")
    h1 = _frame(300, "1h", seed=5)
    for m in range(0, 800, 37):
        want = int((h1.index + TF_DELTAS["H1"]).searchsorted(
            m15.index[m] + TF_DELTAS["M15"],
            side="right")) - 1
        assert last_formation_bar(
            m15, m, h1, formation_tf="H1",
            trigger_tf="M15") == want
    for f in range(0, 300, 29):
        want = int((m15.index + TF_DELTAS["M15"]).searchsorted(
            h1.index[f] + TF_DELTAS["H1"], side="right")) - 1
        assert last_visible_bar(
            h1, f, m15, formation_tf="H1",
            trigger_tf="M15") == want
        want_first = int(m15.index.searchsorted(
            h1.index[f] + TF_DELTAS["H1"], side="left"))
        assert first_bar_after(
            h1, f, m15, formation_tf="H1",
            trigger_tf="M15") == want_first
    # Degenerate clocks stay absent, never guessed.
    bad = _frame(100, unsorted=True)
    assert last_formation_bar(
        bad, 10, h1, formation_tf="H1",
        trigger_tf="M15") == -1
    assert last_formation_bar(
        m15, -1, h1, formation_tf="H1",
        trigger_tf="M15") == -1
    assert last_formation_bar(
        m15, True, h1, formation_tf="H1",
        trigger_tf="M15") == -1


def test_body_dominated_and_swings_equal_reference():
    for df in (_frame(freq="1h"), _frame(corrupt=True)):
        p = PreparedFrame(df)
        for j in range(len(df)):
            o, h, l, c = p.o[j], p.h[j], p.l[j], p.c[j]
            for d in (1, -1):
                if not np.isfinite(c):
                    want = False
                else:
                    body = (c - o) * d
                    wick = (h - max(o, c)) + (min(o, c) - l)
                    want = body > 0 and body >= 1.5 * max(
                        wick, 0.0)
                assert p.body_dominated(j, d) == bool(want)
        for j in range(0, len(df), 31):
            for highs in (True, False):
                src = p.swing_highs if highs else p.swing_lows
                want = [(pp, v) for pp, v in src
                        if pp + p.swing_n <= j]
                assert p.swings_known(j, highs=highs) == want
        assert p.body_dominated(0, 0) is False
        assert p.body_dominated(0, True) is False
        assert p.body_dominated(-1, 1) is False


def test_group_days_equal_positional_reference():
    df = _frame(500, "1h")
    days = day_context.group_days(df)
    keys = [day_context.trading_day_key(ts)
            for ts in df.index]
    for key, sub in days.items():
        want_pos = [i for i, k in enumerate(keys) if k == key]
        assert len(sub) == len(want_pos)
        assert list(sub.index) == [df.index[i]
                                   for i in want_pos]
        assert np.array_equal(
            sub["close"].to_numpy(dtype=float),
            df["close"].to_numpy(dtype=float)[want_pos])
    assert day_context.group_days(None) == {}


def test_defended_swing_equal_full_scan():
    prep = PreparedReversion(_frame(500, "1h", seed=11))
    for j in range(50, 500, 23):
        for d in (1, -1):
            extreme = float(prep.f.c[j]) + d * 5
            edge = float(prep.f.c[j]) - d * 5
            got = _defended_swing(prep, j, d, extreme, edge)
            known = prep.f.swings_known(j, highs=d < 0)
            best = None
            for pos, price in known:
                if (extreme - price) * d <= 0:
                    continue
                if (price - edge) * d <= 0:
                    continue
                if best is None or pos > best[0]:
                    best = (pos, price)
            want = (None, None) if best is None else (
                float(best[1]), int(best[0]))
            assert got == want
