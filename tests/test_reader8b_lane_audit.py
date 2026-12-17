"""Reader round8 slice B: indicators/state/sessions/session_timeframes.

Degenerate shapes rounds 2-7 missed: lying container accessors
(list/DataFrame/Series/DatetimeIndex subclasses whose iteration,
getitem, dtype, hour or asi8 claims differ from stored data),
module-spoofed forged tzinfo, epoch-int trading-day fabrication,
structured/longdouble/inf price dress, infinite generators, and
pandas Copy-on-Write read-only composition (owner live
2026-12-17 "assignment destination is read-only"): indicators
never mutate caller arrays/frames, outputs writeable-or-honest.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone, tzinfo
from typing import ClassVar

import numpy as np
import pandas as pd
import pytest

from goldenswing.reader import indicators, sessions
from goldenswing.reader import session_timeframes as st
from goldenswing.reader.state import FairValueGap, MarketState

UTC = timezone.utc


class LyingList(list):
    """Stored [3700, 3701, 3702]; iteration claims junk."""

    def __iter__(self):
        return iter([9999.0, 8888.0])


class LyingTuple(tuple):
    def __iter__(self):
        return iter([9999.0])


def _frame(n=30, readonly=False):
    idx = pd.date_range("2026-01-01", periods=n, freq="h", tz="UTC")
    base = 3700.0 + np.arange(n, dtype=float)
    df = pd.DataFrame(
        {"open": base, "high": base + 2, "low": base - 2,
         "close": base + 1}, index=idx)
    if readonly:
        for c in df.columns:
            arr = df[c].to_numpy(dtype=float).copy()
            arr.flags.writeable = False
            df[c] = arr
    return df


# ---- lying containers: stored data wins -----------------------------

def test_lying_list_tuple_iteration_stored_wins():
    assert indicators.ema(
        LyingList([3700.0, 3701.0, 3702.0]), 2).tolist() == \
        pytest.approx([3700.0, 3700.5, 3701.25])
    assert indicators._float_array(
        LyingTuple((3700.0, 3701.0))).tolist() == [3700.0, 3701.0]
    assert indicators.coerce_price_array(
        LyingList([3700.0])).tolist() == [3700.0]


def test_nearest_lying_list_stored_zones_win():
    gap = FairValueGap(3710.0, 3705.0, 1, 5)
    ms = MarketState(index=10, timestamp=None, close=3707.0, atr=1.0,
                     trend="up", bias=1,
                     active_fvgs=LyingList([gap]))
    assert ms.nearest_fvg(1) is gap


def test_lying_frame_getitem_stored_close_wins():
    class LyingDF(pd.DataFrame):
        _metadata: ClassVar[list] = []

        @property
        def _constructor(self):
            return LyingDF

        def __getitem__(self, key):
            if key == "close":
                return pd.Series([9999.0] * len(self),
                                 index=self.index)
            return super().__getitem__(key)

    df = LyingDF(_frame(30))
    # Stored bars: high-low = 4, close step 1 -> TR 4, never 6300.
    assert indicators.true_range(df).tolist() == \
        [4.0] * 30
    assert indicators.atr(df).iloc[-1] == pytest.approx(4.0)


def test_lying_series_dtype_stored_junk_absent():
    class LyingSeries(pd.Series):
        _metadata: ClassVar[list] = []

        @property
        def _constructor(self):
            return LyingSeries

        @property
        def dtype(self):
            return np.dtype("float64")

    s = LyingSeries([True, 3700 + 5j, b"3700"], dtype=object)
    out = indicators.coerce_price_array(s)
    assert np.isnan(out).all()


def test_lying_datetimeindex_hour_asi8_stored_wins():
    class LyingDTI(pd.DatetimeIndex):
        @property
        def hour(self):
            return np.array([8] * len(self))

        @property
        def asi8(self):
            return np.array([0] * len(self))

    idx = LyingDTI(pd.date_range("2026-01-05 23:00", periods=3,
                                 freq="h"))
    assert sessions.tag_sessions(idx) == (
        ["off", "asia", "asia"], [False] * 3)
    assert st.tag_sessions(idx) == (
        ["off", "asia", "asia"], [None] * 3)
    keys = st.trading_day_keys(idx)
    assert str(keys[0].date()) == "2026-01-06"  # 23Z = 18ET reopen
    close = st.trading_day_close_ns(idx)
    assert close[0] == st.trading_day_close_ns(
        pd.DatetimeIndex(idx))[0]


# ---- forged tzinfo: module spoof ------------------------------------

class _SpoofTZ(tzinfo):
    """Forged tzinfo claiming to live in pytz; offset lies."""

    def utcoffset(self, dt):
        return timedelta(hours=-16)

    def tzname(self, dt):
        return "SPOOF"

    def dst(self, dt):
        return timedelta(0)


_SpoofTZ.__module__ = "pytz.evil"


def test_module_spoofed_tzinfo_absent_both_labellers():
    forged = datetime(2026, 1, 5, 23, 0, tzinfo=_SpoofTZ())
    assert sessions.session_of(forged) == ("off", False)
    assert st.session_of(forged) == ("off", None)
    assert st.mapping_for(forged).trigger_tf == "M30"


def test_real_pytz_dateutil_zones_still_trusted():
    pytest.importorskip("pytz")
    pytest.importorskip("dateutil")
    import pytz
    from dateutil import tz as dtz

    ny = pytz.timezone("America/New_York")
    ts = ny.localize(datetime(2026, 1, 5, 3, 0))  # 08:00 UTC
    assert sessions.session_of(ts) == ("london", True)
    ts2 = datetime(2026, 1, 5, 3, 0,
                   tzinfo=dtz.gettz("America/New_York"))
    assert st.session_of(ts2)[1] == "london_kz"


# ---- epoch-int / generator clocks never fabricate days --------------

def test_trading_day_int_list_array_not_epoch():
    for junk in ([0, 86_400_000_000_000], (0,),
                 np.array([0, 1]), pd.Index([0, 1])):
        keys = st.trading_day_keys(junk)
        assert keys.isna().all() or len(keys) == 0
        close = st.trading_day_close_ns(junk)
        assert (close == np.iinfo(np.int64).min).all() \
            or len(close) == 0


def test_trading_day_generator_absent_not_consumed_forever():
    def gen():
        while True:
            yield datetime(2026, 1, 5, tzinfo=UTC)

    assert len(st.trading_day_keys(gen())) == 0
    assert len(st.trading_day_close_ns(gen())) == 0


def test_tag_sessions_huge_generator_capped():
    def gen():
        while True:
            yield datetime(2026, 1, 5, 8, 0)

    for tag in (sessions.tag_sessions, st.tag_sessions):
        names, _kzs = tag(_islice_gen(gen(), 1_000_005))
        assert len(names) <= 1_000_000


def _islice_gen(gen, n):
    for _ in range(n):
        yield next(gen)


# ---- price dress: structured / longdouble / inf ---------------------

def test_structured_array_price_absent():
    arr = np.array([(3700.0,), (3701.0,)], dtype=[("x", "f8")])
    assert np.isnan(indicators._float_array(arr)).all()


def test_nonfinite_numeric_price_absent_every_path():
    assert np.isnan(indicators._float_array(
        np.array([np.inf, -np.inf]))).all()
    assert np.isnan(indicators.coerce_price_array(
        pd.Series([np.inf, -np.inf]))).all()
    huge = np.array([1e4000], dtype=np.longdouble)
    assert np.isnan(indicators._float_array(huge)).all()
    assert np.isnan(indicators.coerce_price_array(
        pd.Series(huge))).all()
    masked = np.ma.masked_array([np.inf, 3700.0], mask=[0, 0])
    out = indicators._float_array(masked)
    assert math.isnan(out[0]) and out[1] == 3700.0


def test_denormal_and_huge_finite_stay_honest():
    out = indicators._float_array(np.array([5e-324, 1e308]))
    assert out[0] == 5e-324 and out[1] == 1e308


# ---- Copy-on-Write / read-only composition --------------------------

def test_indicators_readonly_frame_caller_unchanged_outputs_writeable():
    with pd.option_context("mode.copy_on_write", True):
        df = _frame(30, readonly=True)
        before = df.copy(deep=True)
        tr = indicators.true_range(df)
        atr = indicators.atr(df)
        body = indicators.body_ratio(df, atr)
        ema = indicators.ema(df["close"].to_numpy(dtype=float), 5)
        pct = indicators.rolling_percentile(
            df["close"].to_numpy(dtype=float), 10)
        pd.testing.assert_frame_equal(df, before)
        for out in (body, ema, pct):
            assert out.flags.writeable
        # Series outputs are pandas-mutable (CoW copies on write)
        # and writing them never touches the caller frame.
        tr2 = tr.copy(); tr2.iloc[0] = 99.0
        assert df["close"].iloc[0] == before["close"].iloc[0]
        assert tr.iloc[-1] == 4.0 and atr.iloc[-1] == 4.0


def test_aliased_readonly_columns_never_mutated():
    shared = np.full(20, 3700.0)
    shared.flags.writeable = False
    idx = pd.date_range("2026-01-01", periods=20, freq="h", tz="UTC")
    df = pd.DataFrame({"open": shared, "high": shared,
                       "low": shared, "close": shared}, index=idx)
    out = indicators._float_array(shared)
    out[0] = 1.0
    assert shared[0] == 3700.0
    assert indicators.true_range(df).iloc[-1] == 0.0
    assert (shared == 3700.0).all()


def test_composed_readonly_sessions_state_indicators():
    """Startup-shaped: readonly frame -> indicators + session tags
    + nearest zone; caller frame byte-identical throughout."""
    with pd.option_context("mode.copy_on_write", True):
        df = _frame(48, readonly=True)
        before = df.copy(deep=True)
        names, _kzs = st.tag_sessions(df.index)
        legacy, _legacy_kz = sessions.tag_sessions(df.index)
        keys = st.trading_day_keys(df.index)
        ids = st.trading_day_ids(df.index)
        assert len(names) == len(legacy) == len(keys) == 48
        assert ids.flags.writeable
        gap = FairValueGap(3710.0, 3705.0, 1, 5)
        ms = MarketState(index=47, timestamp=df.index[-1],
                         close=float(df["close"].iloc[-1]), atr=4.0,
                         trend="up", bias=1, active_fvgs=[gap])
        assert ms.nearest_fvg(1) is gap
        pd.testing.assert_frame_equal(df, before)


def test_future_and_nat_clocks_absent_or_honest():
    assert sessions.session_of(datetime(9999, 12, 31, 23)) == \
        ("off", False)
    assert st.session_of(datetime(9999, 12, 31, 23)) == ("off", None)
    idx = pd.DatetimeIndex([pd.NaT, "2026-01-05 08:00"], tz="UTC")
    assert sessions.tag_sessions(idx)[0] == ["off", "london"]
    assert st.tag_sessions(idx)[0][0] == "off"
    assert st.trading_day_keys(idx).isna()[0]
