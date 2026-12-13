"""Reader-organs lane audit: corrupt bars / clocks / configs are
absent, never fabricated evidence (probe-confirmed on base)."""
import numpy as np
import pandas as pd
import pytest

from goldenswing.reader import indicators, sessions
from goldenswing.reader import session_timeframes as st
from goldenswing.reader.reader import MarketReader, ReaderConfig
from goldenswing.reader.state import FairValueGap, MarketState


def frame(n=60):
    idx = pd.date_range("2026-01-05", periods=n, freq="1h", tz="UTC")
    base = 2600 + np.cumsum(np.sin(np.arange(n) / 3) * 2)
    return pd.DataFrame(
        {"open": base, "high": base + 3, "low": base - 3,
         "close": base + 1, "volume": 100.0}, index=idx)


def test_inf_high_mints_no_swing_pool_or_range():
    d = frame()
    d.iloc[30, 1] = np.inf
    last = MarketReader().read(d)[-1]
    assert all(np.isfinite(s.price) for s in last.recent_swing_highs)
    assert all(np.isfinite(p.price) for p in last.pools_above)
    assert np.isfinite(last.range_high)
    assert last.eq_position != 0.0 or last.close <= last.range_low


def test_negative_and_inverted_prices_fabricate_nothing():
    for d in (frame().assign(open=lambda x: -x["open"], high=lambda x: -x["low"],
                             low=lambda x: -x["high"],
                             close=lambda x: -x["close"]),
              frame().assign(high=lambda x: x["low"] - 5)):
        last = MarketReader().read(d)[-1]
        assert last.trend == "range" and last.bias == 0
        assert last.active_fvgs == [] and last.pools_above == []
        assert last.momentum == 0.0 and last.ema_stack == 0
        assert np.isnan(last.close)


def test_zero_close_does_not_flip_trend_or_ema_stack():
    clean = MarketReader().read(frame())[-1]
    d = frame()
    d.iloc[30, 3] = 0.0
    last = MarketReader().read(d)[-1]
    assert last.trend == clean.trend
    assert last.ema_stack == clean.ema_stack


def test_warmup_atr_absent_not_fabricated():
    states = MarketReader().read(frame())
    for s in states[:13]:
        assert s.atr == 0.0
        assert s.atr_percentile == 50.0
        assert s.vol_regime == "normal"
        assert s.momentum == 0.0
    assert states[20].atr > 0


def test_absent_frame_columns_clock():
    assert MarketReader().read(None) == []
    assert MarketReader().read(frame().drop(columns=["close"])) == []
    assert MarketReader().read(frame().reset_index(drop=True)) == []
    assert MarketReader().read(
        frame().set_axis([pd.NaT] * 60)) == []
    # duplicate timestamps keep last read, one state per instant
    dup = pd.concat([frame(), frame().iloc[:5]])
    assert len(MarketReader().read(dup)) == 60


def test_string_prices_absent_not_crash():
    d = frame().assign(close=["x"] * 60)
    states = MarketReader().read(d)
    assert len(states) == 60
    assert all(s.trend == "range" for s in states)


@pytest.mark.parametrize("cfg", [
    ReaderConfig(fractal_n=0), ReaderConfig(fractal_n=-1),
    ReaderConfig(daily_ema_period=0), ReaderConfig(atr_period=0),
    ReaderConfig(disp_body_atr=np.nan),
    ReaderConfig(pool_merge_tol_atr=np.inf),
])
def test_degenerate_config_sanitized(cfg):
    clean = MarketReader().read(frame())[-1]
    last = MarketReader(cfg).read(frame())[-1]
    assert len(last.recent_swing_highs) == len(clean.recent_swing_highs)
    assert last.trend == clean.trend


def test_prefix_causality_with_corrupt_bar():
    d = frame(120)
    d.iloc[80, 1] = np.inf
    full = MarketReader().read(d)
    pref = MarketReader().read(d.iloc[:60])
    assert pref[-1].trend == full[59].trend
    assert [p.price for p in pref[-1].pools_above] == \
        [p.price for p in full[59].pools_above]
    assert pref[-1].last_structure_event == full[59].last_structure_event


def test_indicators_degenerate():
    assert np.isfinite(indicators.ema(np.array([1.0, 2.0, 3.0]), 0)).all()
    assert np.isfinite(indicators.ema(np.array([1.0, 2.0, 3.0]), -1)).all()
    tr = indicators.true_range(frame().assign(high=np.inf))
    assert tr.isna().all()
    br = indicators.body_ratio(frame().assign(close=np.inf),
                               indicators.atr(frame()))
    assert np.isnan(br).all()
    pct = indicators.rolling_percentile(np.array([1.0, 2.0, 3.0]), 0)
    assert np.isfinite(pct).all()


def test_legacy_sessions_degenerate_and_tz():
    assert sessions.session_of(None) == ("off", False)
    assert sessions.session_of(pd.NaT) == ("off", False)
    assert sessions.session_of("2026-01-05") == ("off", False)
    # 12:00 New York summer = 16:00 UTC: newyork bucket, no KZ —
    # the wall hour must not be read as a UTC hour.
    assert sessions.session_of(
        pd.Timestamp("2026-07-01 12:00", tz="America/New_York")) == \
        ("newyork", False)
    assert sessions.tag_sessions(None) == ([], [])


def test_session_timeframes_attach_degenerate():
    assert st.attach_session_context(None, "2026-01-05") is None

    class Sig:
        live_context = "junk"

    sig = st.attach_session_context(
        Sig(), pd.Timestamp("2026-01-05", tz="UTC"))
    assert sig.live_context["session"]["session"] == "asia"
    m = st.mapping_for(pd.Timestamp("2026-01-05", tz="UTC"),
                       amd_phase=123, playbook=object())
    assert m.amd_phase is None and m.playbook is None


def test_nearest_zone_degenerate():
    ms = MarketState(
        index=0, timestamp=None, close=float("nan"), atr=1.0,
        trend="range", bias=0,
        active_fvgs=[FairValueGap(top=2610, bottom=2600, direction=1,
                                  created_at=0)])
    assert ms.nearest_fvg(1) is None
    ms.close = 2605.0
    assert ms.nearest_fvg(0) is None
    assert ms.nearest_fvg(1) is not None
    ms.active_fvgs = [FairValueGap(top=np.inf, bottom=2600, direction=1,
                                   created_at=0)]
    assert ms.nearest_fvg(1) is None
