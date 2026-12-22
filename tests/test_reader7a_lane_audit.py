"""Reader round7 slice A: masked arrays, lying stored-vs-claimed
subclasses, boom config descriptors, forged nearest-zone /
snapshot consistency, epsilon geometry, respelled clocks/prices,
duplicate structures, and a composed honest/forged rehearsal."""
import math

import numpy as np
import pandas as pd

from goldenswing.reader import MarketReader, ReaderConfig, indicators
from goldenswing.reader.reader import _swing_flags
from goldenswing.reader.state import (
    FairValueGap,
    FlipLevel,
    LiquidityPool,
    MarketState,
    OrderBlock,
    SweepEvent,
    SwingPoint,
)

R = MarketReader()


class ClaimFloat(float):
    """Stored value differs from the claimed __float__."""

    def __float__(self):
        return 0.001


class ClaimInt(int):
    def __int__(self):
        return 1

    def __float__(self):
        return 3700.0


def _frame(close, start="2026-12-01", freq="5min"):
    c = np.asarray(close, dtype=float)
    o = np.concatenate(([c[0]], c[:-1]))
    return pd.DataFrame(
        {"open": o, "high": np.maximum(o, c) + 0.3,
         "low": np.minimum(o, c) - 0.3, "close": c},
        index=pd.date_range(start, periods=len(c), freq=freq, tz="UTC"))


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


# ---- masked arrays: masked values are absent, never evidence -----------

def test_masked_array_values_absent_everywhere():
    m = np.ma.masked_array([3700.0, 3701.0, 9999.0, 3702.0],
                           mask=[0, 0, 1, 0])
    arr = indicators._float_array(m)
    assert arr[0] == 3700.0 and np.isnan(arr[2])
    ema = indicators.ema(m, 2)
    assert np.isfinite(ema).all() and ema.max() < 3702.0
    pct = indicators.rolling_percentile(m, 4)
    assert pct[2] == 50.0  # masked bar itself is absent/neutral
    body = indicators.body_ratio(
        pd.DataFrame({"open": [3700.0], "close": [3701.0]}),
        np.ma.masked_array([1.0], mask=[1]))
    assert np.isnan(body[0])
    # A masked neighbour cannot confirm a swing.
    flags = _swing_flags(
        np.ma.masked_array([1.0, 3.0, 2.0, 1.0, 0.0],
                           mask=[0, 0, 1, 0, 0]), 1, "high")
    assert not flags.any()
    assert R._is_swing(
        np.ma.masked_array([1.0, 3.0, 2.0], mask=[0, 0, 1]),
        1, 1, "high") is False
    # Masked bool/complex are absent wholesale.
    assert np.isnan(indicators._float_array(
        np.ma.masked_array([True, False], mask=[0, 0]))).all()


# ---- lying subclasses: stored value wins over claimed ------------------

def test_lying_float_int_subclass_stored_value_wins():
    # Float subclass canonicalizes to its claimed plain float
    # (round6 contract), never the lying object itself.
    s = pd.Series([ClaimFloat(3700.0)] * 3, dtype=object)
    assert indicators.coerce_price_array(s).tolist() == [0.001] * 3
    # ClaimInt(1) claims 3700.0 via __float__.
    s = pd.Series([ClaimInt(1)] * 3, dtype=object)
    assert indicators.coerce_price_array(s).tolist() == [1.0] * 3
    # Config: int stored fractal wins over the __int__ claim.
    cfg = ReaderConfig(displacement_min=ClaimFloat(100.0),
                       fractal_n=ClaimInt(999)).sanitized()
    assert cfg.displacement_min == 0.001
    assert cfg.fractal_n == 999
    # Stored bounds win in the evidence dataclasses (reader12b
    # contract): the __float__ claim (0.001) never mints the
    # midpoint; honest plain bounds read identically.  The
    # snapshot seam still canonicalizes to the claimed plain
    # float (round6 contract above).
    g = FairValueGap(ClaimFloat(3710.0), ClaimFloat(3690.0), 1, 0)
    assert g.midpoint == 3700.0
    assert type(g.top) is float and type(g.bottom) is float
    assert FairValueGap(3710.0, 3690.0, 1, 0).midpoint == 3700.0
    assert _snap(close=ClaimFloat(3700.0)).close == 0.001
    assert indicators._period(ClaimInt(999), 50) == 999


def test_config_string_and_fractional_fields_default():
    cfg = ReaderConfig(fractal_n="3", atr_period=2.9,
                       displacement_min="0.5",
                       pool_merge_tol_atr="0.1").sanitized()
    d = ReaderConfig()
    assert cfg.fractal_n == d.fractal_n
    assert cfg.atr_period == d.atr_period
    assert cfg.displacement_min == d.displacement_min
    assert cfg.pool_merge_tol_atr == d.pool_merge_tol_atr
    # Integral floats / numpy scalars still work.
    cfg = ReaderConfig(fractal_n=3.0,
                       atr_period=np.int64(20)).sanitized()
    assert cfg.fractal_n == 3 and cfg.atr_period == 20
    assert indicators._period("3", 50) == 50
    assert indicators._period(2.9, 50) == 50


def test_config_boom_descriptor_fields_default_not_crash():
    for field in ("displacement_min", "pool_merge_tol_atr",
                  "daily_ema_period", "fractal_n"):
        cls = type("BoomCfg", (ReaderConfig,), {})
        obj = object.__new__(cls)
        obj.__dict__.update(ReaderConfig().__dict__)
        setattr(cls, field, property(
            lambda self: (_ for _ in ()).throw(RuntimeError("boom"))))
        cfg = ReaderConfig.sanitized(obj)
        assert getattr(cfg, field) == getattr(ReaderConfig(), field)
        states = MarketReader(obj).read(_frame([3700.0, 3701.0]))
        assert len(states) == 2


# ---- forged nearest zone: future / off-scale / TOCTOU -------------------

def _state(**over):
    kw = {"index": 5, "timestamp": None, "close": 3700.0, "atr": 2.0,
          "trend": "range", "bias": 0}
    kw.update(over)
    return MarketState(**kw)


def test_nearest_future_and_offscale_zones_absent():
    ms = _state(active_fvgs=[FairValueGap(3710.0, 3690.0, 1, 999)])
    assert ms.nearest_fvg(1) is None  # future creation: lookahead
    ms.active_fvgs = [FairValueGap(1e308, 1.0, 1, 0)]
    assert ms.nearest_fvg(1) is None  # off-scale bounds
    ms.active_fvgs = [FairValueGap(3710.0, 3690.0, 1, True)]
    assert ms.nearest_fvg(1) is None  # bool created_at is junk
    ms.active_obs = [OrderBlock(3710.0, 3690.0, 1, 5, 999)]
    assert ms.nearest_ob(1) is None  # candle after creation
    ms.active_obs = [OrderBlock(3710.0, 3690.0, 1, 999, 0)]
    assert ms.nearest_ob(1) is None
    ms = _state(index="junk",
                active_fvgs=[FairValueGap(3710.0, 3690.0, 1, 0)])
    assert ms.nearest_fvg(1) is None  # no honest clock, no zone
    ms = _state(close=1e308,
                active_fvgs=[FairValueGap(3710.0, 3690.0, 1, 0)])
    assert ms.nearest_fvg(1) is None


def test_nearest_toctou_zone_materialized_plain():
    class Flip:
        direction = 1
        mitigated_at = None
        created_at = 0
        bottom = 3690.0

        def __init__(self):
            self.n = 0

        @property
        def top(self):
            self.n += 1
            return 3710.0 if self.n == 1 else float("inf")

    flip = Flip()
    # Construction admits exact-plain evidence only: the duck
    # zone is absent from the stored state, never read, and
    # assigned after construction it stays absent (reader12b:
    # only real FairValueGap stored slots speak).
    ms = _state(active_fvgs=[flip])
    assert ms.active_fvgs == [] and flip.n == 0
    ms.active_fvgs = [flip]
    assert ms.nearest_fvg(1) is None and flip.n == 0

    # A FairValueGap subclass whose top property flips to inf
    # on a second read: stored slots win, the property is
    # never consulted, and nearest materializes a plain zone.
    class FlipZone(FairValueGap):
        @property
        def top(self):
            self.n += 1
            return 3710.0 if self.n == 1 else float("inf")

    zone = object.__new__(FlipZone)
    zone.n = 0
    for name, value in (("top", 3710.0), ("bottom", 3690.0),
                        ("direction", 1), ("created_at", 0),
                        ("mitigated_at", None)):
        FairValueGap.__dict__[name].__set__(zone, value)
    ms.active_fvgs = [zone]
    got = ms.nearest_fvg(1)
    assert got is not zone and zone.n == 0
    assert type(got) is FairValueGap
    assert (got.top, got.bottom, got.direction, got.created_at) == \
        (3710.0, 3690.0, 1, 0)
    # Honest plain zone keeps identity (existing consumer contract).
    live = FairValueGap(3710.0, 3690.0, 1, 0)
    ms.active_fvgs = [live]
    assert ms.nearest_fvg(1) is live


# ---- snapshot consistency / junk containers ------------------------------

def test_snapshot_boom_range_container_absent_not_crash():
    class BoomList(list):
        def __getitem__(self, i):
            raise RuntimeError("boom")

    class BoomLen(tuple):
        def __len__(self):
            raise RuntimeError("boom")

    for junk in (BoomList([3710.0, 3690.0]), BoomLen((3710.0, 3690.0))):
        s = _snap(_range=junk)
        assert math.isfinite(s.range_high) and s.range_high <= 3710.0


def test_snapshot_inconsistent_forged_fields_neutral():
    s = _snap(daily_bias=1, daily_trend="down")
    assert (s.daily_bias, s.daily_trend) == (0, "range")
    s = _snap(daily_bias=-1, daily_trend="up")
    assert (s.daily_bias, s.daily_trend) == (0, "range")
    # EMA-tilt bias with range trend is the honest shape: kept.
    s = _snap(daily_bias=1, daily_trend="range")
    assert (s.daily_bias, s.daily_trend) == (1, "range")
    # Sweep geometry: +1 swept lows (extreme below level), -1 above.
    assert _snap(last_sweep=SweepEvent(5, 3700.0, 3710.0, 1)) \
        .last_sweep is None
    assert _snap(last_sweep=SweepEvent(5, 3700.0, 3700.0, 1)) \
        .last_sweep is None
    assert _snap(last_sweep=SweepEvent(5, 3700.0, 3690.0, 1)) \
        .last_sweep is not None
    # Daily swing high below low / one-sided session range: absent.
    s = _snap(daily_swing_high=3600.0, daily_swing_low=3800.0)
    assert s.daily_swing_high is None and s.daily_swing_low is None
    s = _snap(sess_hi=3710.0, sess_lo=float("nan"))
    assert np.isnan(s.session_high) and np.isnan(s.session_low)
    # trend_since without a trend is forged.
    assert _snap(trend="range", trend_since=3).trend_since is None
    # A swing confirmed on its own bar is lookahead (fractal_n >= 1).
    s = _snap(swing_highs=[SwingPoint(3710.0, 5, 5, "high")])
    assert s.recent_swing_highs == []


def test_snapshot_huge_ratios_capped_finite():
    s = _snap(momentum=1e308, body=-1e308, bull_disp=1e308,
              bear_disp=1e308)
    for v in (s.momentum, s.body_ratio, s.bull_disp_3, s.bear_disp_3):
        assert math.isfinite(v) and abs(v) <= 1e6
    assert s.momentum > 0 and s.body_ratio < 0  # sign preserved


def test_snapshot_duplicate_structures_deduped():
    swing = SwingPoint(3710.0, 1, 3, "high")
    s = _snap(swing_highs=[swing, swing, swing])
    assert len(s.recent_swing_highs) == 1
    gap = FairValueGap(3710.0, 3690.0, 1, 1)
    assert len(_snap(fvgs=[gap, gap]).active_fvgs) == 1
    ob = OrderBlock(3710.0, 3690.0, 1, 1, 0)
    assert len(_snap(obs=[ob, ob]).active_obs) == 1
    pool = LiquidityPool(3710.0, "bsl", 1, 0)
    assert len(_snap(pools=[pool, pool]).pools_above) == 1
    flip = FlipLevel(3690.0, 4, 1, 1, True)
    assert len(_snap(flips=[flip, flip]).active_flips) == 1


def test_add_pool_frozen_or_boom_container_not_crash():
    from dataclasses import dataclass

    @dataclass(frozen=True)
    class FrozenPool:
        price: float = 3690.0
        side: str = "bsl"
        strength: int = 1
        created_at: int = 0
        swept_at = None
        cleared_at = None

    pools = [FrozenPool()]
    R._add_pool(pools, 3690.0, "bsl", 5, 2.0, ReaderConfig())
    assert len(pools) == 1  # merge target frozen: no duplicate mint

    class BoomAppend(list):
        def append(self, x):
            raise RuntimeError("boom")

    R._add_pool(BoomAppend(), 3690.0, "bsl", 5, 2.0, ReaderConfig())


# ---- respelled clocks / prices -------------------------------------------

def test_date_only_string_index_is_no_clock():
    df = pd.DataFrame(
        {"open": [3700.0] * 3, "high": [3701.0] * 3,
         "low": [3699.0] * 3, "close": [3700.0] * 3},
        index=["2026-12-01", "2026-12-02", "2026-12-03"])
    assert R.read(df) == []  # bare dates mint a midnight session
    df.index = ["2026/12/01", "2026/12/02", "2026/12/03"]
    assert R.read(df) == []
    # Honest timestamp strings still read.
    df.index = ["2026-12-01 00:00:00", "2026-12-01 00:05:00",
                "2026-12-01 00:10:00"]
    assert len(R.read(df)) == 3


def test_respelled_price_strings_absent():
    idx = pd.date_range("2026-12-01", periods=3, freq="5min", tz="UTC")
    for junk in ("٣٧٠٠", "３７００", "3_700", "inf", "-inf", "nan"):
        df = pd.DataFrame(index=idx)
        for col in ("open", "high", "low", "close"):
            df[col] = pd.Series([junk] * 3, index=idx, dtype=object)
        assert R.read(df) == [], junk
    # Plain ASCII numeric strings still parse (CSV round-trip).
    df = pd.DataFrame(index=idx)
    for col, v in (("open", "3700"), ("high", "3701.5"),
                   ("low", "3699.5"), ("close", "3700.25")):
        df[col] = pd.Series([v] * 3, index=idx, dtype=object)
    states = R.read(df)
    assert len(states) == 3 and states[0].close == 3700.25


def test_read_boom_frame_absent_not_crash():
    class BoomDF(pd.DataFrame):
        @property
        def columns(self):
            raise RuntimeError("boom")

        @property
        def _constructor(self):
            return BoomDF

    df = BoomDF({"open": [3700.0], "high": [3701.0],
                 "low": [3699.0], "close": [3700.0]},
                index=pd.date_range("2026-12-01", periods=1, tz="UTC"))
    assert R.read(df) == []


# ---- epsilon geometry ------------------------------------------------------

def test_epsilon_break_and_gap_do_not_mint():
    ulp = np.nextafter(3700.0, 4000.0) - 3700.0
    # Close 1 ulp above the swing high is not a BOS / trend flip.
    c = [3699.0, 3699.5, 3700.0, 3699.5, 3699.0, 3699.5,
         3700.0 + ulp, 3700.0 + ulp]
    df = _frame(c)
    df["high"] = np.maximum(df["open"], df["close"])
    df["low"] = np.minimum(df["open"], df["close"])
    states = R.read(df)
    assert states[-1].trend == "range" and states[-1].bias == 0
    assert states[-1].last_structure_event is None
    # A 1-ulp FVG is not a gap.
    df = pd.DataFrame(
        {"open": [3700.0, 3700.0, 3700.0 + 2 * ulp],
         "high": [3700.0, 3700.0 + 2 * ulp, 3700.0 + 3 * ulp],
         "low": [3699.0, 3699.0, 3700.0 + ulp],
         "close": [3700.0, 3700.0 + 2 * ulp, 3700.0 + 2 * ulp]},
        index=pd.date_range("2026-12-01", periods=3, freq="5min",
                            tz="UTC"))
    assert R.read(df)[-1].active_fvgs == []
    # A real tick-sized break still mints.
    c[-2:] = [3700.05, 3700.05]
    df = _frame(c)
    df["high"] = np.maximum(df["open"], df["close"])
    df["low"] = np.minimum(df["open"], df["close"])
    assert R.read(df)[-1].trend == "up"


# ---- composed rehearsal ----------------------------------------------------

def test_composed_honest_path_and_forged_cannot_mint():
    n = 400
    i = np.arange(n)
    leg = np.where((i % 360) < 25, 1.1,
                   np.where(((i - 180) % 360) < 25, -1.1, 0.0))
    c = 3700.0 + np.cumsum(0.55 * np.sin(i / 7.0) + leg)
    df = _frame(c)
    states = R.read(df)
    assert len(states) == n
    assert any(s.bias == 1 for s in states)
    assert any(s.active_fvgs or s.active_obs for s in states)
    assert all(s.session in ("asia", "london", "overlap",
                             "newyork", "off") for s in states)
    # Prefix causality: truncating future bars changes nothing past.
    prefix = R.read(df.iloc[:200])
    for a, b in zip(prefix, states[:200]):
        assert (a.close, a.trend, a.bias, a.session) == \
            (b.close, b.trend, b.bias, b.session)
    # Forged future zone / masked poison cannot mint on honest state.
    last = states[-1]
    last.active_fvgs = [FairValueGap(1e308, 1.0, 1, 10 ** 6)]
    assert last.nearest_fvg(1) is None
    poison = df.copy()
    poison.iloc[100] = [np.inf, np.inf, -np.inf, np.inf]
    poisoned = R.read(poison)
    assert all(math.isfinite(s.close) for s in poisoned)
    assert poisoned[100].close == poisoned[99].close
