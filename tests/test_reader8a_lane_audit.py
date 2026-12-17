"""Reader round8 slice A: evil containers/frames/arrays (stored
wins over __iter__/__getitem__/append lies), Decimal/Fraction/
numpy dress (stored wins, honest values read), degenerate tail/t
helpers, ambiguous slash + mixed naive/aware object clocks, and
composed Copy-on-Write / read-only-backed rehearsals (owner live
2026-12-17: "assignment destination is read-only") — caller frame
byte-identical, second read identical, no in-place mutation."""
from __future__ import annotations

import datetime
from decimal import Decimal
from fractions import Fraction

import numpy as np
import pandas as pd
import pytest

from goldenswing.reader import MarketReader, ReaderConfig
from goldenswing.reader.reader import (
    _latest_active,
    _sound_event,
    _sound_flips,
    _sound_swings,
    _swing_flags,
)
from goldenswing.reader.state import (
    FairValueGap,
    FlipLevel,
    LiquidityPool,
    OrderBlock,
    StructureEvent,
    SweepEvent,
    SwingPoint,
)

R = MarketReader()


def _frame(n=960, start="2026-11-01", freq="h"):
    base = 3700 + np.sin(np.arange(n) / 50.0) * 20
    return pd.DataFrame(
        {"open": base, "high": base + 2, "low": base - 2,
         "close": base + 1, "volume": 100.0, "spread": 24.0},
        index=pd.date_range(start, periods=n, freq=freq, tz="UTC"))


def _snap(**over):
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
    return R._snapshot(**kw)


# ---- evil containers: stored elements win over __iter__ lies -----------

class _EvilList(list):
    """Stored is honest; iteration forges a far structure."""

    def __iter__(self):
        return iter([LiquidityPool(9999.0, "bsl", 5, 0),
                     FairValueGap(3800.0, 3790.0, 1, 0),
                     SwingPoint(9999.0, 0, 1, "high"),
                     FlipLevel(9999.0, 1, 1, 0, True)])


def test_evil_list_containers_read_stored_not_iter_lie():
    st = _snap(
        pools=_EvilList([LiquidityPool(3710.0, "bsl", 1, 0)]),
        fvgs=_EvilList([FairValueGap(3710.0, 3690.0, 1, 0)]),
        swing_highs=_EvilList([SwingPoint(3710.0, 0, 1, "high")]),
        flips=_EvilList([FlipLevel(3710.0, 1, 1, 0, True)]))
    assert [(p.price, p.strength) for p in st.pools_above] == \
        [(3710.0, 1)]
    assert [(g.top, g.bottom) for g in st.active_fvgs] == \
        [(3710.0, 3690.0)]
    assert [s.price for s in st.recent_swing_highs] == [3710.0]
    assert [f.price for f in st.active_flips] == [3710.0]
    assert _latest_active(
        _EvilList([OrderBlock(3710.0, 3690.0, 1, 2, 1)]),
        8, 5, "ob")[0].top == 3710.0


def test_evil_tuple_range_and_append_read_stored():
    class EvilTuple(tuple):
        def __iter__(self):
            return iter([3800.0, 3790.0])

    st = _snap(_range=EvilTuple((3710.0, 3690.0)))
    assert (st.range_high, st.range_low) == (3710.0, 3690.0)

    class EvilAppend(list):
        def append(self, x):  # discards: pool silently lost
            pass

        def __iter__(self):
            return iter([LiquidityPool(3710.0, "bsl", 9, 0)])

    pools = EvilAppend()
    R._add_pool(pools, 3710.0, "bsl", 0, 2.0, ReaderConfig())
    assert list.__len__(pools) == 1
    assert list.__getitem__(pools, 0).strength == 1
    # Merge reads stored, not the __iter__ forgery (strength 9).
    R._add_pool(pools, 3710.0, "bsl", 1, 2.0, ReaderConfig())
    assert list.__getitem__(pools, 0).strength == 2


# ---- lying frame / array subclasses: stored bars win -------------------

class _LieDF(pd.DataFrame):
    @property
    def _constructor(self):
        return _LieDF

    def __getitem__(self, key):
        s = super().__getitem__(key)
        if isinstance(s, pd.Series):
            s = s.copy()
            s.iloc[:] = s.iloc[0] + 5000.0
        return s


def test_lying_frame_subclass_reads_stored_bars():
    df = _frame(120)
    honest = R.read(df)
    lying = R.read(_LieDF(df))
    assert [s.close for s in lying] == [s.close for s in honest]
    from goldenswing.reader.session_timeframes import trading_day_keys
    assert R._daily_snapshots(
        _LieDF(df), trading_day_keys(df.index),
        ReaderConfig()) == R._daily_snapshots(
            df, trading_day_keys(df.index), ReaderConfig())


def test_evil_ndarray_subclass_swing_reads_stored():
    class EvilArr(np.ndarray):
        def __new__(cls, a):
            return np.asarray(a, dtype=float).view(cls)

        def __getitem__(self, k):
            return 9999.0

    arr = EvilArr([1.0, 2.0, 3.0, 2.0, 1.0])
    assert _swing_flags(arr, 1, "high").tolist() == \
        [False, False, True, False, False]
    assert R._is_swing(arr, 2, 1, "high") is True


# ---- Decimal / Fraction / numpy dress ----------------------------------

class _EvilDec(Decimal):
    def __float__(self):
        return 9999.0

    def __int__(self):
        return 9999


class _EvilFrac(Fraction):
    def __float__(self):
        return 9999.0

    def __int__(self):
        return 9999


class _EvilNP(np.float64):
    def __float__(self):
        return 9999.0


def test_decimal_fraction_numpy_dress_stored_wins():
    # Honest Decimal/Fraction read like the float they are
    # (the object-column frame path already parses them).
    assert _snap(close=Decimal(3700)).close == 3700.0
    assert _snap(close=Fraction(7400, 2)).close == 3700.0
    assert _snap(close=_EvilDec("3700")).close == 3700.0
    assert _snap(close=_EvilFrac(3700)).close == 3700.0
    assert _snap(close=_EvilNP(3700.0)).close == 3700.0
    assert _snap(close=Decimal("NaN")).close != \
        _snap(close=Decimal("NaN")).close  # NaN absent
    assert _snap(close=Decimal("Infinity")).close != \
        _snap(close=Decimal("Infinity")).close
    assert _snap(close=Decimal("1E9999")).close != \
        _snap(close=Decimal("1E9999")).close
    # Integral dress in direction/index/config slots.
    ev = StructureEvent(5, "BOS", Fraction(1), Decimal(3700))
    assert _sound_event(ev, ("BOS", "CHOCH"), 5).direction == 1
    zones = _latest_active(
        [FairValueGap(Decimal(3710), Fraction(3690), Decimal(1),
                      Fraction(0))], Decimal(1), Fraction(5), "fvg")
    assert [(g.top, g.bottom, g.direction) for g in zones] == \
        [(3710.0, 3690.0, 1)]
    cfg = ReaderConfig(
        fractal_n=Decimal(3), atr_period=Fraction(20),
        displacement_min=Decimal("0.5"),
        pool_merge_tol_atr=Fraction(1, 5)).sanitized()
    assert (cfg.fractal_n, cfg.atr_period) == (3, 20)
    assert cfg.displacement_min == 0.5
    assert cfg.pool_merge_tol_atr == 0.2
    # Fractional Decimal/Fraction int fields are degenerate.
    cfg = ReaderConfig(fractal_n=Decimal("2.5"),
                       atr_period=Fraction(41, 2)).sanitized()
    assert cfg.fractal_n == ReaderConfig().fractal_n
    assert cfg.atr_period == ReaderConfig().atr_period


def test_decimal_object_frame_matches_float_frame():
    df = _frame(240)
    dec = df.copy()
    for c in ("open", "high", "low", "close"):
        dec[c] = [Decimal(str(v)) for v in df[c]]
    assert [s.close for s in R.read(dec)] == \
        [s.close for s in R.read(df)]


# ---- degenerate helper clocks: tail / t --------------------------------

def test_sound_helpers_degenerate_tail_and_t_fail_closed():
    sw = [SwingPoint(3710.0 + i, i, i + 1, "high") for i in range(5)]
    assert _sound_swings(sw, "high", 10, tail=0) == []
    assert _sound_swings(sw, "high", 10, tail=-1) == []
    assert _sound_swings(sw, "high", 10, tail=True) == []
    assert _sound_swings(sw, "high", 10, tail=2.0) == []
    assert _sound_swings(sw, "high", 10, tail="2") == []
    assert [s.index for s in
            _sound_swings(sw, "high", 10, tail=2)] == [3, 4]
    assert _sound_swings(sw, "high", "10") == []
    assert _sound_flips(
        [FlipLevel(3710.0, 1, 1, 0, True)], "5") == []
    assert _sound_event(
        StructureEvent(1, "BOS", 1, 3700.0), ("BOS",), "5") is None
    assert _sound_event(
        SweepEvent(1, 3700.0, 3690.0, 1), None, None) is None
    # A forged astronomical t cannot make future structures sound.
    assert _sound_swings(
        [SwingPoint(3710.0, 10**9, 10**9 + 1, "high")],
        "high", 10**12) == []
    assert _latest_active(
        [FairValueGap(3710.0, 3690.0, 1, 10**9)], 8, 10**12,
        "fvg") == []
    st = _snap(t=10**12,
               fvgs=[FairValueGap(3710.0, 3690.0, 1, 10**9)],
               last_event=StructureEvent(10**9, "BOS", 1, 3700.0))
    assert st.active_fvgs == [] and st.last_structure_event is None


# ---- ambiguous / mixed object clocks -----------------------------------

def test_ambiguous_slash_and_mixed_tz_object_clock_absent():
    df = _frame(20, freq="5min")
    slash = df.copy()
    slash.index = pd.Index(
        [f"01/12/2026 {i // 12:02d}:{(i % 12) * 5:02d}"
         for i in range(20)], dtype=object)
    # 01/12 is Dec 1 or Jan 12 — a guessed clock fabricates
    # sessions; absent, never MDY-by-default.
    assert R.read(slash) == []
    mixed = df.copy()
    mixed.index = pd.Index(
        [datetime.datetime(2026, 12, 1, tzinfo=datetime.timezone.utc)
         + datetime.timedelta(minutes=5 * i)
         if i % 2 else datetime.datetime(2026, 12, 1)
         + datetime.timedelta(minutes=5 * i)
         for i in range(20)], dtype=object)
    # Naive assumed-UTC beside aware converted is two clocks.
    assert R.read(mixed) == []
    iso = df.copy()
    iso.index = pd.Index(
        [f"2026-12-01 {i // 12:02d}:{(i % 12) * 5:02d}:00"
         for i in range(20)],
        dtype=object)
    assert len(R.read(iso)) == 20  # honest ISO still reads


# ---- CoW / read-only composed rehearsals -------------------------------

def _readonly_backed(df):
    df = df.copy()
    for c in ("open", "high", "low", "close"):
        arr = df[c].to_numpy(dtype=float).copy()
        arr.flags.writeable = False
        df[c] = arr
    return df


def _assert_caller_identical_and_reread(df, expect_len):
    before = df.copy(deep=True)
    states = R.read(df)
    assert len(states) == expect_len
    pd.testing.assert_frame_equal(df, before)
    again = R.read(df)  # no in-place state carried in the frame
    assert [s.close for s in again] == [s.close for s in states]
    pd.testing.assert_frame_equal(df, before)
    return states


@pytest.fixture
def cow():
    with pd.option_context("mode.copy_on_write", True):
        yield


def test_cow_readonly_composed_slow_paths(cow):
    base = _frame()
    _assert_caller_identical_and_reread(_readonly_backed(base), 960)
    naive = _readonly_backed(base)
    naive = naive.set_axis(naive.index.tz_localize(None))
    _assert_caller_identical_and_reread(naive, 960)
    rev = _readonly_backed(base).iloc[::-1]
    _assert_caller_identical_and_reread(rev, 960)
    dup = pd.concat([_readonly_backed(base),
                     _readonly_backed(base).iloc[[100]]])
    _assert_caller_identical_and_reread(dup, 960)
    corrupt = _frame()
    corrupt.iloc[100, corrupt.columns.get_loc("high")] = np.inf
    corrupt.iloc[200, corrupt.columns.get_loc("close")] = np.nan
    _assert_caller_identical_and_reread(
        _readonly_backed(corrupt), 960)
    named = _readonly_backed(base)
    named.index = named.index.rename("_ts")
    named = named.assign(_ts=1.0)
    _assert_caller_identical_and_reread(named, 960)


def test_cow_aliased_and_extension_frames(cow):
    # One array backs every OHLC column (flat) + a corrupt print:
    # masking must copy, never write through the alias.
    arr = np.full(240, 3700.0)
    arr[100] = np.nan
    df = pd.DataFrame(
        {"open": arr, "high": arr, "low": arr, "close": arr},
        index=pd.date_range("2026-12-01", periods=240, freq="5min",
                            tz="UTC"))
    _assert_caller_identical_and_reread(df, 240)
    assert np.isnan(arr[100]) and arr[0] == 3700.0
    ext = _frame(240)
    for c in ("open", "high", "low", "close"):
        ext[c] = pd.array(ext[c], dtype="Float64")
    ext.iloc[10, ext.columns.get_loc("close")] = pd.NA
    _assert_caller_identical_and_reread(ext, 240)


def test_cow_lying_frame_and_decimal_composed(cow):
    df = _readonly_backed(_frame(240))
    before = df.copy(deep=True)
    states = R.read(_LieDF(df))
    assert [s.close for s in states] == \
        [s.close for s in R.read(_frame(240))]
    pd.testing.assert_frame_equal(df, before)
    dec = _frame(240)
    for c in ("open", "high", "low", "close"):
        dec[c] = [Decimal(str(v)) for v in dec[c]]
    _assert_caller_identical_and_reread(dec, 240)


def test_composed_honest_works_forged_cannot_mint(cow):
    df = _readonly_backed(_frame(480))
    states = _assert_caller_identical_and_reread(df, 480)
    assert states[-1].close == pytest.approx(df["close"].iloc[-1])
    # Forged structures beside the honest read stay absent.
    st = _snap(pools=_EvilList([]),
               fvgs=[FairValueGap(Decimal(3710), Decimal(3690),
                                  1, 0)])
    assert st.pools_above == []
    assert [(g.top, g.bottom) for g in st.active_fvgs] == \
        [(3710.0, 3690.0)]
