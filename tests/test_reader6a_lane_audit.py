"""Reader round6 slice A: lying subclasses, huge ints, TOCTOU /
boom properties, config __init__ bypass, mapping forgery, and a
composed prefix-causal / corrupt-bar / aliasing rehearsal."""
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from goldenswing.reader import MarketReader, ReaderConfig, indicators, sessions
from goldenswing.reader import session_timeframes as st
from goldenswing.reader.state import (
    FairValueGap,
    FlipLevel,
    LiquidityPool,
    MarketState,
    OrderBlock,
    StructureEvent,
    SweepEvent,
    SwingPoint,
)

R = MarketReader()
HUGE = 10 ** 400


class EvilStr(str):
    """Compares equal to everything."""

    def __eq__(self, other):
        return True

    __hash__ = str.__hash__


class EvilInt(int):
    def __eq__(self, other):
        return True

    __hash__ = int.__hash__


class EvilFloat(float):
    def __float__(self):
        return 1.0


def _boom():
    raise RuntimeError("boom")


class BoomFloat:
    __float__ = staticmethod(_boom)


def _frame(n=400, start="2026-12-01", freq="5min", price=3700.0):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    i = np.arange(n)
    leg = np.where((i % 360) < 25, 1.1,
                   np.where(((i - 180) % 360) < 25, -1.1, 0.0))
    c = price + np.cumsum(0.55 * np.sin(i / 7.0) + leg)
    o = np.concatenate(([price], c[:-1]))
    return pd.DataFrame(
        {"open": o, "high": np.maximum(o, c) + 0.3,
         "low": np.minimum(o, c) - 0.3, "close": c},
        index=idx)


def _key(s):
    return (s.index, s.close, s.trend, s.bias, s.atr, s.eq_position,
            s.zone, s.session, s.killzone, s.daily_bias, s.ema_stack,
            tuple(p.price for p in s.pools_above + s.pools_below),
            tuple((g.top, g.bottom, g.direction) for g in s.active_fvgs),
            tuple((o.top, o.bottom, o.direction) for o in s.active_obs),
            tuple((f.price, f.direction) for f in s.active_flips))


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


# ---- lying subclasses / huge ints in the snapshot -----------------------

def test_snapshot_lying_str_fields_never_fabricate():
    s = _snap(trend=EvilStr("junk"), session=EvilStr("junk"),
              daily_trend=EvilStr("junk"))
    assert (s.trend, s.bias, s.session, s.daily_trend) == \
        ("range", 0, "off", "range")
    # Honest subclass values still canonicalize to plain str.
    s = _snap(trend=EvilStr("up"), session=EvilStr("london"))
    assert s.trend == "up" and type(s.trend) is str and s.bias == 1
    assert s.session == "london" and type(s.session) is str


def test_snapshot_huge_ints_absent_not_crash():
    s = _snap(close=HUGE, momentum=HUGE, atr=HUGE, atr_pct=HUGE,
              sess_hi=HUGE, daily_swing_high=HUGE)
    assert np.isnan(s.close) and s.momentum == 0.0 and s.atr == 0.0
    assert s.atr_percentile == 50.0 and np.isnan(s.session_high)
    assert s.daily_swing_high is None
    s = _snap(close=1e308, _range=(1e308, 1.0))
    assert np.isnan(s.close)  # past the absolute price guard
    assert s.range_high <= 1e12 and s.zone == "equilibrium"


def test_snapshot_forged_structures_absent_or_canonical():
    class NearEvilFloat(float):
        def __float__(self):
            return 3690.0

    s = _snap(
        pools=[LiquidityPool(3690.0, EvilStr("junk"), 1, 0),
               LiquidityPool(1e308, "bsl", 1, 0),
               LiquidityPool(3690.0, "ssl", 10 ** 30, 0),
               LiquidityPool(EvilFloat(3690.0), "ssl", 1, 0),
               LiquidityPool(NearEvilFloat(1.0), "ssl", 1, 0)],
        fvgs=[FairValueGap(3710.0, 3705.0, EvilInt(999), 0),
              FairValueGap(3705.0, 3705.0, 1, 0)],  # zero width
        obs=[OrderBlock(3710.0, 3705.0, 1, 0, candle_index=99),
             OrderBlock(3705.0, 3705.0, 1, 0, candle_index=0)],
        flips=[FlipLevel(3690.0, 1, 1, swing_index="junk"),
               FlipLevel(3690.0, 1, EvilInt(999), swing_index=0)],
        swing_highs=[SwingPoint(3710.0, 1, 2, EvilStr("junk"))],
        last_event=StructureEvent(1, EvilStr("junk"), 1, 3700.0),
        last_sweep=SweepEvent(1, 3700.0, 1e308, 1))
    assert s.pools_above == []
    # Only the near-scale canonicalized evil-float pool
    # survives, as plain float 3690.0 (its __float__), never
    # the lying object itself.  The far-scale 1.0 canonical
    # value beside a 3700 close is foreign geometry: absent
    # (near-ref scale guard, battery59).
    assert [(p.price, type(p.price), p.side) for p in s.pools_below] == \
        [(3690.0, float, "ssl")]
    assert s.active_fvgs == []
    assert [(o.top, o.bottom) for o in s.active_obs] == [(3705.0, 3705.0)]
    assert s.active_flips == [] and s.recent_swing_highs == []
    assert s.last_structure_event is None and s.last_sweep is None


def test_snapshot_boom_and_toctou_properties():
    class Boom:
        @property
        def mitigated_at(self):
            raise RuntimeError("boom")

    class FlipPool:
        side, strength, created_at = "ssl", 1, 0
        swept_at = cleared_at = None

        def __init__(self):
            self.n = 0

        @property
        def price(self):
            self.n += 1
            return 3690.0 if self.n == 1 else float("inf")

    class BoomCfg:
        @property
        def range_lookback(self):
            raise RuntimeError("boom")

    s = _snap(fvgs=[Boom()], obs=[Boom()], pools=[FlipPool()],
              flips=[Boom()], swing_highs=[Boom()],
              last_event=Boom(), cfg=BoomCfg())
    assert s.active_fvgs == [] and s.active_obs == []
    assert [(p.price, type(p)) for p in s.pools_below] == \
        [(3690.0, LiquidityPool)]  # validated value materialized once
    assert s.active_flips == [] and s.recent_swing_highs == []
    assert s.last_structure_event is None


# ---- config bypass --------------------------------------------------------

def test_config_init_and_property_bypass_cannot_rejunk():
    class EvilCfg(ReaderConfig):
        def __init__(self, **kw):
            super().__init__(**kw)
            self.fractal_n = 0
            self.atr_period = 0
            self.displacement_min = 0
            self.range_lookback = 0

    class PropCfg(ReaderConfig):
        @property
        def fractal_n(self):
            return 2

    prop_cfg = object.__new__(PropCfg)  # descriptor cfg, no fields
    for cfg in (EvilCfg(), prop_cfg):
        clean = ReaderConfig.sanitized(cfg)
        assert type(clean) is ReaderConfig
        assert clean.fractal_n >= 1 and clean.atr_period >= 1
        assert clean.displacement_min > 0 and clean.range_lookback >= 1
        assert len(MarketReader(cfg).read(_frame(120))) == 120
    # Evil conversion hooks in fields fall back, never crash.
    clean = ReaderConfig.sanitized(
        ReaderConfig(fractal_n=BoomFloat(), displacement_min=BoomFloat()))
    assert clean.fractal_n == ReaderConfig().fractal_n
    assert clean.displacement_min == ReaderConfig().displacement_min


# ---- pool / order-block seams ----------------------------------------------

def test_add_pool_lying_and_huge_absent():
    pools = [LiquidityPool(3690.0, "ssl", 2, 0)]
    R._add_pool(pools, HUGE, "ssl", 5, 2.0, ReaderConfig())
    R._add_pool(pools, 3710.0, EvilStr("junk"), 5, 2.0, ReaderConfig())
    R._add_pool(pools, 1e308, "bsl", 5, 2.0, ReaderConfig())
    assert [(p.price, p.side, p.strength) for p in pools] == \
        [(3690.0, "ssl", 2)]

    class BoomPool:
        swept_at = cleared_at = None
        side, strength = "ssl", 1

        @property
        def price(self):
            raise RuntimeError("boom")

    pools.append(BoomPool())
    R._add_pool(pools, 3680.0, "ssl", 5, 2.0, ReaderConfig())
    assert pools[-1].price == 3680.0  # boom entry skipped, no crash


def test_make_order_block_inf_body_and_forged_kind_absent():
    n = 10
    o, c = np.full(n, 3700.0), np.full(n, 3701.0)
    o[3], c[3] = 3702.0, 3700.0
    h, lo = np.full(n, 3703.0), np.full(n, 3699.0)
    br = np.zeros(n)
    br[5] = 2.0

    def run(kind="BOS", br_=None, high=None):
        ev = StructureEvent(index=5, kind=kind, direction=1, level=3705.0)
        return R._make_order_block(
            ev, 5, o, h if high is None else high, lo, c,
            br if br_ is None else br_, ReaderConfig())

    assert run() is not None
    assert run(kind=EvilStr("junk")) is None
    inf_br = br.copy()
    inf_br[5] = np.inf
    assert run(br_=inf_br) is None  # inf body is absent, not displacement
    huge_h = h.copy()
    huge_h[3] = 1e308
    assert run(high=huge_h) is None


def test_daily_snapshots_offscale_and_unordered_absent():
    n = 30
    idx = pd.date_range("2026-12-01", periods=n, freq="1D", tz="UTC")
    df = pd.DataFrame({"open": 3700.0, "high": 3710.0, "low": 3690.0,
                       "close": 3700.0}, index=idx)
    days = pd.date_range("2026-12-01", periods=n, freq="1D")
    bad = df.copy()
    bad.iloc[20:] = 1e6  # unit-corruption days
    snaps = R._daily_snapshots(bad, days, ReaderConfig())
    assert all(v[2] is None or v[2] < 1e5 for v in snaps.values())
    assert list(snaps.values())[-1][0] == 0
    # Unordered trading days: no fabricated day sequence.
    shuffled = days[::-1]
    assert R._daily_snapshots(df, shuffled, ReaderConfig()) == {}


# ---- indicators / state ------------------------------------------------------

def test_indicators_huge_period_and_boom_values():
    assert indicators.ema([3700.0, 3701.0], HUGE)[-1] == \
        pytest.approx(3700.0, abs=1.0)
    assert np.isnan(indicators.coerce_price_array(
        pd.Series([BoomFloat()], dtype=object))).all()
    df = _frame(30)
    df["close"] = pd.Series([BoomFloat()] * 30, index=df.index,
                            dtype=object)
    assert R.read(df) == []  # boom prices absent, never a crash
    huge = pd.DataFrame({"high": [1e308] * 20, "low": [1.0] * 20,
                         "close": [1e308] * 20})
    assert not np.isinf(indicators.true_range(huge)).any()
    assert not np.isinf(indicators.atr(huge)).any()


def test_state_midpoint_and_nearest_canonical():
    assert np.isnan(FairValueGap(HUGE, 1, 1, 0).midpoint)
    assert FairValueGap(np.int64(3710), np.int64(3700), 1, 0).midpoint == \
        3705.0
    ms = MarketState(index=0, timestamp=None, close=HUGE, atr=1.0,
                     trend="up", bias=1)
    ms.active_fvgs = [FairValueGap(3710.0, 3705.0, 1, 0)]
    assert ms.nearest_fvg(1) is None

    class Boom:
        @property
        def direction(self):
            raise RuntimeError("boom")

    ms.close = 3700.0
    ms.active_fvgs = [Boom(),
                      FairValueGap(3710.0, 3705.0, EvilInt(999), 0),
                      FairValueGap(3710.0, 3705.0, 1, 0)]
    got = ms.nearest_fvg(EvilInt(999))
    assert got is None  # lying direction is absent
    assert ms.nearest_fvg(1).top == 3710.0


# ---- session mapping forgery -------------------------------------------------

def test_session_mapping_forged_clocks_and_tags():
    m = st.SessionMapping(session="off", killzone=None, trigger_tf="M5",
                          bias_tf="M1", zone_tf="M5", tags="abc")
    assert (m.bias_tf, m.zone_tf, m.trigger_tf, m.entry_clock) == \
        ("H4", "H1", "M30", "M30")
    assert m.tags == ()
    m = st.SessionMapping(session="london", killzone="london_kz",
                          trigger_tf="M30", playbook=EvilStr("junk"),
                          amd_phase="manipulation\nkillzone:ny_kz",
                          tags=["ok", "bad\ntag", 5, "x" * 500])
    assert m.trigger_tf == "M15" and m.entry_clock == "M15"
    # Unknown label canonicalizes to plain text, never qm_m5.
    assert m.playbook == "junk" and type(m.playbook) is str
    assert m.amd_phase is None
    assert m.tags == ("ok",)
    # Tag injection / homoglyph phase via mapping_for is absent.
    ts = pd.Timestamp("2026-01-05 08:00", tz="UTC")
    m = st.mapping_for(ts, amd_phase="manipulation\nkillzone:ny_kz",
                       playbook="qm_m5\nentry_clock:M5")
    assert m.amd_phase is None and m.playbook is None
    assert not any("\n" in t for t in m.tags)
    m = st.mapping_for(ts, amd_phase=EvilStr("junk"))
    assert m.amd_phase == "junk" and type(m.amd_phase) is str
    assert "manipulation_in_killzone" not in m.tags
    assert st.mapping_for(ts, amd_phase="manipulation").amd_phase == \
        "manipulation"


def test_session_clocks_lying_datetime_and_junk_containers():
    class EvilDT(datetime):
        @property
        def hour(self):
            return 8  # would read london/killzone

    ts = EvilDT(2026, 1, 1, 23, 0, tzinfo=timezone.utc)
    assert sessions.session_of(ts) == ("off", False)
    assert st.session_of(ts) == ("off", None)
    assert st.tag_sessions({"a": 1, "b": 2}) == ([], [])
    assert sessions.tag_sessions({"a": 1}) == ([], [])

    class Sig:
        @property
        def live_context(self):
            raise RuntimeError("boom")

    sig = Sig()
    assert st.attach_session_context(
        sig, pd.Timestamp("2026-01-01", tz="UTC")) is sig


# ---- frame shape: respelled / duplicate / categorical ------------------------

def test_frame_respelled_columns_and_categorical_prices():
    df = _frame(60)
    full = df.rename(columns={"open": "ｏpen", "close": "ｃlose"})
    assert R.read(full) == []  # respelled keys are absent, not guessed
    cat = df.copy()
    cat["close"] = pd.Categorical(df["close"].round(2))
    assert len(R.read(cat)) == 60
    dup = pd.concat([df, df.iloc[[-1]]])  # valid resend: same read
    assert [_key(s) for s in R.read(dup)] == \
        [_key(s) for s in R.read(df)]
    shuffled = df.iloc[::-1]  # unsorted feed sorts to the same read
    assert [_key(s) for s in R.read(shuffled)] == \
        [_key(s) for s in R.read(df)]


# ---- composed live-shape rehearsal -------------------------------------------

def test_composed_m5_prefix_causal_corrupt_and_aliasing():
    df = _frame(1500, start="2026-11-20", freq="5min")
    states = R.read(df)
    assert len(states) == 1500
    for s in states:
        assert np.isfinite(s.close) and 3600 < s.close < 3900
        assert s.bias in (-1, 0, 1) and 0.0 <= s.eq_position <= 1.0
        assert all(p.price > s.close for p in s.pools_above)
        assert all(p.price < s.close for p in s.pools_below)
        assert all(g.top > g.bottom for g in s.active_fvgs)
        assert all(o.top >= o.bottom for o in s.active_obs)
        assert all(type(p.price) is float
                   for p in s.pools_above + s.pools_below)
    prefix = R.read(df.iloc[:900])
    assert [_key(s) for s in prefix] == [_key(s) for s in states[:900]]
    # Corrupt bar invariance: states before it identical, its close
    # carries the last honest close, no structure born at its bar.
    bad = df.copy()
    bad.iloc[700, bad.columns.get_loc("close")] = 1e9
    bad.iloc[700, bad.columns.get_loc("high")] = 1e9
    got = R.read(bad)
    assert [_key(s) for s in got[:700]] == [_key(s) for s in states[:700]]
    assert got[700].close == got[699].close
    assert all(g.created_at != 700 for g in got[700].active_fvgs)
    # Input aliasing: mutating the frame after the read, and
    # mutating an early state's structures, rewrites no history.
    before = [_key(s) for s in states]
    df.iloc[:, :] = 1.0
    if states[100].pools_above:
        states[100].pools_above[0].price = 1.0
    assert [_key(s) for s in states[200:]] == before[200:]
    assert [_key(s) for s in R.read(_frame(1500, start="2026-11-20",
                                           freq="5min"))] == before
