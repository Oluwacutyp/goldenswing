"""Reader degenerate audit (lane-read2): hostile frames/config
must fail closed — no crash, no fabricated evidence."""
import numpy as np
import pandas as pd

from goldenswing.reader import MarketReader, ReaderConfig, indicators, sessions
from goldenswing.reader import session_timeframes as st
from goldenswing.reader.state import MarketState


def _frame(n=60):
    idx = pd.date_range("2026-12-07", periods=n, freq="15min", tz="UTC")
    base = np.linspace(3700, 3720, n)
    return pd.DataFrame(
        {"open": base, "high": base + 2, "low": base - 2,
         "close": base + 1}, index=idx)


def test_duplicate_ohlc_columns_absent_not_crash():
    df = _frame()
    dup = pd.concat([df, df[["close"]]], axis=1)
    assert MarketReader().read(dup) == []
    assert indicators.true_range(dup).isna().all()
    # canonical ATR reads absent columns as 0 warm-up, never a crash
    assert (indicators.atr(dup).fillna(0) == 0).all()
    assert np.isnan(indicators.body_ratio(
        dup, pd.Series([1.0] * len(dup)))).all()


def test_bool_complex_timedelta_prices_absent():
    for bad in (True, np.array([3701 + 999j] * 60),
                pd.to_timedelta([3701] * 60, unit="s")):
        states = MarketReader().read(_frame().assign(close=bad))
        assert states == []  # reader4: no valid bar, no states
        # corrupt close is absent: never the fabricated 1.0/3701
        assert all(not np.isfinite(s.close) or s.close != 3701.0
                   for s in states)
        assert all(s.close != 1.0 for s in states)


def test_huge_config_capped_no_oom():
    cfg = ReaderConfig(atr_pct_window=10 ** 12, fractal_n=10 ** 12,
                       atr_period=10 ** 12).sanitized()
    assert cfg.atr_pct_window <= 1_000_000
    assert cfg.fractal_n <= 1000
    states = MarketReader(ReaderConfig(
        atr_pct_window=10 ** 12)).read(_frame())
    assert len(states) == 60
    # window > n is exactly window == n (trailing all-history)
    v = np.arange(10.0)
    assert (indicators.rolling_percentile(v, 10 ** 12)
            == indicators.rolling_percentile(v, 10)).all()


def test_indicator_junk_shapes_absent():
    assert len(indicators.ema(None, 5)) == 0
    assert len(indicators.ema(5.0, 5)) == 0
    assert len(indicators.ema([[1.0, 2.0], [3.0, 4.0]], 5)) == 0
    assert len(indicators.rolling_percentile(None, 5)) == 0
    assert len(indicators.rolling_percentile(5.0, 5)) == 0
    assert np.isnan(indicators.body_ratio(_frame(), 1.0)).all()
    assert np.isnan(indicators.body_ratio(
        _frame(), np.ones((60, 2)))).all()


def test_session_helpers_junk_absent():
    assert sessions.tag_sessions(123) == ([], [])
    assert sessions.tag_sessions("2026-12-07") == ([], [])
    assert len(st.trading_day_keys(None)) == 0
    assert len(st.trading_day_keys("junk")) == 0
    assert len(st.trading_day_keys(123)) == 0
    keys = st.trading_day_keys(["2026-12-07", "junk"])
    assert len(keys) == 2 and pd.isna(keys[1])
    assert len(st.trading_day_ids(None)) == 0
    assert len(st.trading_day_close_ns(["2026-12-07"])) == 1
    aware = pd.date_range("2026-12-07", periods=2, tz="UTC")
    assert len(st.trading_day_close_ns(aware)) == 2
    series = pd.Series(pd.date_range("2026-12-07", periods=3, tz="UTC"))
    assert len(st.trading_day_keys(series)) == 3


def test_state_nearest_junk_absent():
    ms = MarketState(index=0, timestamp=None, close=3700.0, atr=1.0,
                     trend="range", bias=0)
    ms.active_fvgs = None
    assert ms.nearest_fvg(1) is None
    ms.active_fvgs = [object(), None]
    assert ms.nearest_fvg(1) is None
    ms.active_obs = None
    assert ms.nearest_ob(1) is None


def test_snapshot_and_daily_junk_absent():
    r = MarketReader()
    snap = r._snapshot(
        t=0, ts=None, close=3700.0, atr=1.0, trend="range",
        swing_highs=None, swing_lows=None, pools=None, fvgs=None,
        obs=None, last_event=None, last_sweep=None,
        atr_pct=float("nan"), momentum=0, body=0, bull_disp=0,
        bear_disp=0, session="off", killzone=False, sess_hi=1,
        sess_lo=1, high=np.array([3701.0]), low=np.array([3699.0]))
    assert snap.atr_percentile == 50.0 and snap.vol_regime == "normal"
    assert r._daily_snapshots(None, None, ReaderConfig()) == {}
    assert r._daily_snapshots(
        _frame(), pd.date_range("2026-12-07", periods=3, tz="UTC"),
        ReaderConfig()) == {}
