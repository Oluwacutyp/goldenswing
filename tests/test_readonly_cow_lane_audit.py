"""Owner live 2026-12-17: MT5 engine FAILED to start:
"assignment destination is read-only" after pull.

Root shape: in-place assignment into an array obtained via
Series.to_numpy() — under pandas Copy-on-Write / pandas 3 that
array is read-only (and pre-CoW it silently mutated the caller's
frame columns through shared memory).  Every site must copy at
extraction; caller frames stay byte-identical.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest


@pytest.fixture
def cow():
    with pd.option_context("mode.copy_on_write", True):
        yield


def _frame(n=24 * 40, freq="h", start="2026-11-01"):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    base = 3700 + np.sin(np.arange(n) / 50.0) * 20
    return pd.DataFrame(
        {"open": base, "high": base + 2, "low": base - 2,
         "close": base + 1, "volume": 100.0,
         "real_volume": 0.0, "spread": 24.0}, index=idx)


def _readonly_frame(n=24 * 40, freq="h", start="2026-11-01"):
    df = _frame(n, freq, start)
    for c in df.columns:
        arr = df[c].to_numpy(dtype=float).copy()
        arr.flags.writeable = False
        df[c] = arr
    return df


def test_reader_daily_under_cow(cow):
    from goldenswing.reader.reader import MarketReader
    df = _frame()
    before = df.copy(deep=True)
    states = MarketReader().read(df)
    assert states
    pd.testing.assert_frame_equal(df, before)


def test_reader_daily_readonly_backed():
    from goldenswing.reader.reader import MarketReader
    df = _readonly_frame()
    # pandas may copy on assignment pre-CoW; CoW test pins it.
    assert MarketReader().read(df)


def test_oanda_sanity_gate_duplicate_under_cow(cow):
    from goldenswing.feed.oanda import OandaFeedConfig, sanity_gate
    df = _frame(200)
    # Divergent duplicate stamp, no volume column: bad[] write
    # into the direct to_numpy() result.
    dup = df.iloc[[100]].copy()
    dup["high"] = dup["high"] + 50
    df = pd.concat([df, dup]).drop(columns=["volume"])
    before = df.copy(deep=True)
    clean, rejected, _ = sanity_gate(df, None, OandaFeedConfig())
    assert rejected >= 2
    assert len(clean) < len(df)
    pd.testing.assert_frame_equal(df, before)


def test_poll_normalize_caller_unchanged(cow):
    from goldenswing.feed.poll import normalize_bars
    df = _frame(200).drop(columns=["volume", "real_volume",
                                    "spread"])
    df.loc[df.index[10], "close"] = np.nan
    before = df.copy(deep=True)
    out = normalize_bars(df)
    assert len(out)
    pd.testing.assert_frame_equal(df, before)


def test_mt5_clean_and_frame_structured_rates(cow):
    from goldenswing.feed.mt5 import MT5Feed
    df = _frame(200)
    df.loc[df.index[5], "volume"] = -3
    before = df.copy(deep=True)
    clean = MT5Feed._clean_bars(df)
    assert (clean["volume"] >= 0).all()
    pd.testing.assert_frame_equal(df, before)
    # MT5 structured-array-shaped rates (copy_rates_from shape).
    rates = np.zeros(200, dtype=[("time", "i8"), ("open", "f8"),
                                  ("high", "f8"), ("low", "f8"),
                                  ("close", "f8"),
                                  ("tick_volume", "i8"),
                                  ("spread", "i4"),
                                  ("real_volume", "i8")])
    rates["time"] = (df.index.view("int64") // 10**9)
    for c in ("open", "high", "low", "close"):
        rates[c] = df[c].to_numpy(dtype=float)
    rates["tick_volume"] = 100
    rates.flags.writeable = False
    feed = MT5Feed.__new__(MT5Feed)
    out = feed._frame(rates)
    assert len(out) == 200


def test_indicators_float_array_never_aliases_caller():
    from goldenswing.reader import indicators
    src = np.array([3700.0, 3701.0, np.nan])
    src.flags.writeable = False
    out = indicators._float_array(src)
    assert out.flags.writeable
    out[0] = 1.0
    assert src[0] == 3700.0
    s = pd.Series(src)
    out2 = indicators.coerce_price_array(s)
    assert out2.flags.writeable


def test_trend_macd_breadth_scans_readonly(cow):
    from goldenswing.live.trend_momentum import PreparedFrame
    from goldenswing.playbooks import macd_momentum, strategy_breadth
    from goldenswing.playbooks.trend_following import TrendContext
    h1 = _readonly_frame(24 * 30)
    m15 = _readonly_frame(96 * 30, "15min")
    m15["time"] = m15.index
    h1t = h1.copy()
    h1t["time"] = h1t.index
    ctx = TrendContext({"H1": h1t, "D1": h1t, "H4": h1t}, "H1")
    assert len(ctx.c) == len(h1)
    prep = PreparedFrame(h1)
    assert prep.n == len(h1)
    o, h, l, c = (h1[k].to_numpy(dtype=float)
                  for k in ("open", "high", "low", "close"))
    ind = macd_momentum.compute_indicators(
        o, h, l, c, macd_momentum.MacdParams())
    assert len(ind["macd"]) == len(h1)
    trades = strategy_breadth.ichimoku_trades(m15, h1t, h1t)
    assert isinstance(trades, dict)


def test_composed_warmup_reader_playbooks(cow):
    """Startup-shaped: MT5 clean -> reader -> trend scan."""
    from goldenswing.feed.mt5 import MT5Feed
    from goldenswing.playbooks.trend_following import TrendContext
    from goldenswing.reader.reader import MarketReader
    raw = _frame(24 * 40)
    raw.loc[raw.index[100], "high"] = np.inf
    clean = MT5Feed._clean_bars(raw)
    states = MarketReader().read(clean)
    assert states
    timed = clean.copy()
    timed["time"] = timed.index
    ctx = TrendContext({"H1": timed, "D1": timed, "H4": timed},
                       "H1")
    assert len(ctx.c) == len(clean)
