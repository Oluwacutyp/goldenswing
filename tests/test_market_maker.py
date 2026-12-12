import numpy as np
import pandas as pd

from goldenswing.playbooks.market_maker import (
    Context,
    gen_pools,
    gen_triggers,
    mm_triggers,
    run_cell,
    stats,
)


def frame(n=600, seed=3):
    rng = np.random.default_rng(seed)
    c = 4000 + np.cumsum(rng.normal(0, 2, n))
    o = np.roll(c, 1); o[0] = c[0]
    h = np.maximum(o, c) + rng.uniform(0.5, 2, n)
    lo = np.minimum(o, c) - rng.uniform(0.5, 2, n)
    return pd.DataFrame({
        "time": pd.date_range("2026-01-01", periods=n, freq="15min"),
        "open": o, "high": h, "low": lo, "close": c})


def test_stats_and_empty():
    assert stats([]) == {"n": 0}
    s = stats([1.5, -1.0, 1.5, -1.0])
    assert s["n"] == 4 and s["exp"] == 0.25 and s["pf"] == 1.5


def test_triggers_well_formed():
    df = frame()
    for t in gen_triggers(df):
        assert t.direction in (1, -1)
        assert (t.stop - t.entry) * t.direction < 0
        assert (t.target - t.entry) * t.direction > 0


def test_pools_and_mm_no_crash():
    df = frame()
    d1 = df.iloc[::96].copy()
    pools = gen_pools(df, d1)
    assert all(p.side in (1, -1) for p in pools)
    ctx = Context(bias=np.zeros(len(df), int),
                  keylevel=np.zeros(len(df), bool), struct={},
                  bos_by_bar={}, dealing_mid=np.full(len(df), 4000.0),
                  bias_htf=np.zeros(len(df), int))
    ts = mm_triggers(df, ctx, pools, "no_bias")
    s, trades = run_cell(df, ts)
    assert s["n"] == len(trades)
    exits = [r["exit"] for _, r in trades]
    starts = [t.index for t, _ in trades]
    assert all(a > b for a, b in zip(starts[1:], exits[:-1],
                                      strict=False))
