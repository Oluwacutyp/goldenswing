"""perf15 audit: shape-lazy indicator setups, content-key setup
caches, prep-cache LRU, stride WMA/mean-deviation parity.

The M1-close earners rescanned M15 setup collectors every
minute: indicator_setups computed all ~23 indicators for any
shape (0.11s on a live 3000-bar M15 frame) and candle_setups
re-derived stops per scan, while the setup frame changes
every 15 minutes.  Parity: same formulas, same setups; the
cache key is exact frame content (tick_volume included)."""
import numpy as np
import pandas as pd

from goldenswing.playbooks import hierarchy as H


def _frame(n=600, seed=7, vol=True):
    rng = np.random.default_rng(seed)
    c = 3700 + np.cumsum(rng.normal(0, 2.0, n))
    o = c + rng.normal(0, 0.5, n)
    h = np.maximum(o, c) + np.abs(rng.normal(0, 0.8, n))
    lo = np.minimum(o, c) - np.abs(rng.normal(0, 0.8, n))
    df = pd.DataFrame({
        "time": pd.date_range("2026-11-02", periods=n,
                              freq="15min", tz="UTC"),
        "open": o, "high": h, "low": lo, "close": c})
    if vol:
        df["tick_volume"] = rng.integers(10, 500, n).astype(float)
    return H._prep_frame("M15", H._norm(df)), df


def _same(got, ref):
    got, ref = np.asarray(got, float), np.asarray(ref, float)
    return bool(
        (np.isnan(got) == np.isnan(ref)).all()
        and (np.isinf(got) == np.isinf(ref)).all()
        and np.allclose(got[np.isfinite(got)],
                        ref[np.isfinite(ref)], rtol=0, atol=1e-9))


def test_wma_and_mean_deviation_parity():
    rng = np.random.default_rng(3)
    x = 3700 + np.cumsum(rng.normal(0, 1, 300))
    x[50] = np.nan
    x[120] = np.inf
    for n in (4, 10, 20):
        w = np.arange(1, n + 1, dtype=float)
        ref = pd.Series(x).rolling(n).apply(
            lambda v, w=w: np.dot(v, w) / w.sum(), raw=True).to_numpy()
        got = H._wma_series(x, n)
        assert _same(got, ref)
    ref = pd.Series(x).rolling(20).apply(
        lambda v: np.mean(np.abs(v - v.mean())), raw=True).to_numpy()
    got = H._mean_deviation(x, 20)
    assert _same(got, ref)
    assert np.isnan(H._wma_series(x[:3], 10)).all()
    assert np.isnan(H._mean_deviation(x[:3], 20)).all()


def test_indicator_lazy_junk_volume_and_unknown_shape():
    f, df = _frame()
    base = H.indicator_setups(f, "keltner_break")
    junk = df.copy()
    junk["tick_volume"] = "not-a-number"
    fj = H._prep_frame("M15", H._norm(junk))
    # shape-irrelevant junk column no longer kills the earner
    assert H.indicator_setups(fj, "keltner_break") == base
    assert H.indicator_setups(fj, "no_such_shape") == []
    # Volume-reading shapes fail closed on junk volume:
    # round8 made junk volume absent (no setups, no crash,
    # never fabricated unit volume) instead of raising out
    # of the collector.
    for shape in ("vwap_reclaim", "poc_reclaim", "obv_ema"):
        assert H.indicator_setups(fj, shape) == [], shape


def test_indicator_cache_hit_mutation_and_revision(monkeypatch):
    f, df = _frame(seed=11)
    calls = []
    orig = H._indicator_setups_uncached

    def counting(m15, shape):
        calls.append(shape)
        return orig(m15, shape)

    monkeypatch.setattr(H, "_indicator_setups_uncached", counting)
    a = H.indicator_setups(f, "bb_reversion")
    b = H.indicator_setups(f, "bb_reversion")
    assert a == b and calls == ["bb_reversion"]
    a.clear()  # caller mutation cannot poison the cache
    assert H.indicator_setups(f, "bb_reversion") == b
    assert calls == ["bb_reversion"]
    # revised bar: content key changes, collector reruns
    df2 = df.copy()
    df2.loc[df2.index[-1], "close"] += 5.0
    df2.loc[df2.index[-1], "high"] += 5.0
    f2 = H._prep_frame("M15", H._norm(df2))
    H.indicator_setups(f2, "bb_reversion")
    assert calls == ["bb_reversion", "bb_reversion"]
    # tick_volume is part of the key for volume shapes
    df3 = df.copy()
    df3["tick_volume"] = df3["tick_volume"] * 3
    f3 = H._prep_frame("M15", H._norm(df3))
    H.indicator_setups(f3, "vwap_reclaim")
    H.indicator_setups(f, "vwap_reclaim")
    assert calls[-2:] == ["vwap_reclaim", "vwap_reclaim"]


def test_candle_cache_hit_and_mutation(monkeypatch):
    f, _df = _frame(seed=13)
    calls = []
    orig = H._candle_setups_uncached

    def counting(fr, pattern, ha_candles=False):
        calls.append(pattern)
        return orig(fr, pattern, ha_candles)

    monkeypatch.setattr(H, "_candle_setups_uncached", counting)
    a = H.candle_setups(f, "bearish_harami", ha_candles=True)
    b = H.candle_setups(f, "bearish_harami", ha_candles=True)
    assert a == b and calls == ["bearish_harami"]
    a.clear()
    assert H.candle_setups(f, "bearish_harami",
                           ha_candles=True) == b
    assert calls == ["bearish_harami"]


def test_prep_cache_lru_no_clear_all():
    saved = dict(H._PREP_CACHE)
    try:
        H._PREP_CACHE.clear()
        for i in range(H._PREP_CACHE_MAX):
            H._cached(("t", i), lambda i=i: [i])
        assert H._cached(("t", 0), lambda: ["new"]) == [0]
        H._cached(("t", "extra"), lambda: ["extra"])
        # oldest untouched evicted; refreshed + rest retained
        assert ("t", 1) not in H._PREP_CACHE
        assert ("t", 0) in H._PREP_CACHE
        assert len(H._PREP_CACHE) == H._PREP_CACHE_MAX
    finally:
        H._PREP_CACHE.clear()
        H._PREP_CACHE.update(saved)
