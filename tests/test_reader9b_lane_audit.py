"""Reader round9 slice B: degenerate-input audit of indicators + state.

Failing-first: every defect test below was RED on main 9e06911.
Degenerate inputs must fail closed — no fabricated indicator or
state values — while honest inputs (incl. CoW / read-only aliased
frames, the owner-box 2026-12-17 shape) keep working unchanged.
"""
from __future__ import annotations

import math
from decimal import Decimal
from fractions import Fraction

import numpy as np
import pandas as pd
import pytest

from goldenswing.reader import indicators as I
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

N = 30


def _frame(n=N, **over):
    df = pd.DataFrame({
        "open": 2600.0 + np.arange(n),
        "high": 2602.0 + np.arange(n),
        "low": 2599.0 + np.arange(n),
        "close": 2601.0 + np.arange(n),
    })
    for k, v in over.items():
        df[k] = v
    return df


def _state(**kw):
    kw.setdefault("index", 10)
    kw.setdefault("timestamp", None)
    kw.setdefault("close", 2600.0)
    kw.setdefault("atr", 2.0)
    kw.setdefault("trend", "up")
    kw.setdefault("bias", 1)
    return MarketState(**kw)


# ------------------------------------------------------------------
# indicators: bar geometry
# ------------------------------------------------------------------

def test_close_outside_geometry_no_tr_or_atr():
    # Close above the high (or below the low) is a corrupt bar:
    # it minted a ~2373 true range / ~2384 ATR on honest 3.0 bars.
    for bad_close in (5000.0, 1000.0):
        df = _frame(close=np.full(N, bad_close))
        assert I.true_range(df).isna().all()
        assert (I.atr(df, 14) == 0.0).all()  # unmeasured, not giant


def test_prev_close_outside_geometry_poisons_next_bar_only():
    df = _frame()
    df.loc[5, "close"] = 5000.0  # corrupt bar 5
    tr = I.true_range(df)
    assert math.isnan(tr.iloc[5])
    assert math.isnan(tr.iloc[6])  # prev close was corrupt
    assert tr.iloc[7] == pytest.approx(3.0)  # honest again
    atr = I.atr(df, 14)
    assert atr.iloc[-1] == pytest.approx(3.0)


def test_inverted_bar_masked_in_atr_not_zero_range_evidence():
    df = _frame()
    df.loc[20:, "high"] = 2500.0
    df.loc[20:, "low"] = 2700.0
    atr = I.atr(df, 14)
    # Corrupt tail carries the last honest ATR, never updates from
    # inverted geometry.
    assert atr.iloc[-1] == pytest.approx(3.0)


def test_body_ratio_foreign_scale_and_negative_prices_absent():
    foreign = pd.DataFrame({"open": [0.0], "close": [1e308]})
    assert math.isnan(I.body_ratio(foreign, [1e308])[0])
    negative = pd.DataFrame({"open": [-2600.0], "close": [-2500.0]})
    assert math.isnan(I.body_ratio(negative, [2.0])[0])
    zero = pd.DataFrame({"open": [0.0], "close": [2600.0]})
    assert math.isnan(I.body_ratio(zero, [2.0])[0])
    # Foreign-scale ATR denominator is unit corruption too.
    assert math.isnan(I.body_ratio(_frame(1), [1e308])[0])
    # Honest control.
    assert I.body_ratio(_frame(1), [2.0])[0] == pytest.approx(0.5)


# ------------------------------------------------------------------
# indicators: type dress
# ------------------------------------------------------------------

class _EvilFrame(pd.DataFrame):
    """_mgr property claiming a different frame's manager."""

    @property
    def _mgr(self):
        return pd.DataFrame({
            "open": [1.0] * 3, "high": [10000.0] * 3,
            "low": [9998.0] * 3, "close": [9999.0] * 3})._mgr

    @_mgr.setter
    def _mgr(self, v):
        object.__getattribute__(self, "__dict__")["_mgr"] = v

    @property
    def _constructor(self):
        return _EvilFrame


class _EvilSeries(pd.Series):
    _fake_mgr = None

    @property
    def _mgr(self):
        return _EvilSeries._fake_mgr

    @_mgr.setter
    def _mgr(self, v):
        object.__getattribute__(self, "__dict__")["_mgr"] = v

    @property
    def _constructor(self):
        return _EvilSeries


def test_lying_mgr_property_stored_frame_wins():
    ef = _EvilFrame({"open": [2600.0] * 3, "high": [2601.0] * 3,
                     "low": [2599.0] * 3, "close": [2600.0] * 3})
    # Honest stored TR is 2.0 (high-low); the claimed manager's
    # bars would also give 2.0 via a different route, so use ATR /
    # column values to distinguish: stored close is 2600, not 9999.
    assert I._column(ef, "close").tolist() == [2600.0] * 3
    assert I.true_range(ef).tolist() == [2.0, 2.0, 2.0]


def test_lying_mgr_property_stored_series_wins():
    fake = pd.Series([9999.0] * 3)
    _EvilSeries._fake_mgr = fake._mgr
    try:
        es = _EvilSeries([2600.0, 2601.0, 2602.0])
        assert I.coerce_price_array(es).tolist() == [2600.0, 2601.0, 2602.0]
    finally:
        _EvilSeries._fake_mgr = None


def test_period_decimal_and_stored_float_win():
    assert I._period(Decimal(14), 50) == 14
    assert I._period(Decimal("14.0"), 50) == 14
    assert I._period(Decimal("14.5"), 50) == 50
    assert I._period(Decimal("NaN"), 50) == 50
    assert I._period(Fraction(28, 2), 50) == 14

    class EvilFloat(float):
        def __float__(self):
            return 2.0

    # Stored period wins over a lying __float__ claim.
    assert I._period(EvilFloat(14), 50) == 14
    assert I.ema([2600.0, 2602.0], EvilFloat(14))[1] == pytest.approx(
        2600.0 + 2.0 / 14)


def test_duplicate_respelled_homoglyph_columns_absent():
    dup = pd.DataFrame([[2600.0, 9999.0]], columns=["close", "close"])
    assert I._column(dup, "close").isna().all()
    for label in ("Close", " close", "close ", "сlose", "CLOSE"):
        df = pd.DataFrame({label: [2600.0]})
        assert I._column(df, "close").isna().all(), label
    multi = pd.DataFrame({("close", "x"): [2600.0]})
    assert I._column(multi, "close").isna().all()


def test_decimal_fraction_bool_str_price_dress():
    col = pd.Series([Decimal("2600.5"), Fraction(5201, 2), True,
                     "2602.5", "٢٦٠٠", b"2600", Decimal("Infinity")],
                    dtype=object)
    out = I.coerce_price_array(col)
    assert out[0] == 2600.5 and out[1] == 2600.5
    assert out[3] == 2602.5  # numeric strings parse (contract)
    assert np.isnan(out[[2, 4, 5, 6]]).all()

    class EvilFrac(Fraction):
        def __float__(self):
            return 9999.0

    class EvilDec(Decimal):
        def __float__(self):
            return 9999.0

    # Stored ratio wins over lying __float__ claims.
    assert I._price_value(EvilFrac(5201, 2)) == 2600.5
    assert I._price_value(EvilDec("2600.5")) == 2600.5
    assert SwingPoint(EvilFrac(5201, 2), 1, 2, "high").price == 2600.5


def test_cow_readonly_aliased_frame_never_mutated():
    # Owner-box shape (2026-12-17): Copy-on-Write + read-only
    # aliased columns.  Indicators must not write into caller
    # buffers, crash, or return read-only outputs.
    arr = np.array([2600.0, 2601.0, 2602.0, 2603.0])
    arr.flags.writeable = False
    df = pd.DataFrame({"open": arr, "high": arr, "low": arr,
                       "close": arr})
    with pd.option_context("mode.copy_on_write", True):
        tr = I.true_range(df)
        atr = I.atr(df, 2)
        body = I.body_ratio(df, [2.0] * 4)
        ema = I.ema(df["close"], 2)
    assert arr.tolist() == [2600.0, 2601.0, 2602.0, 2603.0]
    assert tr.tolist() == [0.0, 1.0, 1.0, 1.0]
    assert np.isfinite(atr).all() and np.isfinite(body).all()
    assert ema[-1] == pytest.approx(2602.125)
    for out in (tr.to_numpy(), atr.to_numpy(), body, ema):
        assert out.flags.writeable


def test_empty_and_one_bar_frames_honest():
    assert I.true_range(_frame(0)).empty
    assert I.atr(_frame(0)).empty
    assert I.body_ratio(_frame(0), []).size == 0
    assert I.true_range(_frame(1)).tolist() == [3.0]
    assert I.atr(_frame(1), 14).tolist() == [0.0]  # unmeasured
    assert I.ema([], 14).size == 0
    assert I.rolling_percentile([], 14).size == 0


def test_duplicate_and_nonmonotonic_index_positional():
    dup = _frame()
    dup.index = [0] * N
    assert len(I.true_range(dup)) == N
    assert I.atr(dup, 14).iloc[-1] == pytest.approx(3.0)
    nm = _frame()
    nm.index = list(range(N))[::-1]
    assert I.atr(nm, 14).iloc[-1] == pytest.approx(3.0)
    assert I.true_range(nm).iloc[0] == pytest.approx(3.0)


# ------------------------------------------------------------------
# state: forged / incoherent fields fail closed
# ------------------------------------------------------------------

def test_swingpoint_forged_fields_absent():
    sp = SwingPoint(price=-2600.0, index=-5, confirmed_at=-9,
                    kind="HIGH")
    assert math.isnan(sp.price) and sp.kind == ""
    sp2 = SwingPoint(price=1e308, index=3, confirmed_at=2, kind="high")
    assert math.isnan(sp2.price)
    honest = SwingPoint(price=2600.0, index=3, confirmed_at=5,
                        kind="high")
    assert honest.price == 2600.0 and honest.kind == "high"


def test_structure_and_sweep_forged_geometry_absent():
    ev = StructureEvent(index=5, kind="bos", direction=999,
                        level=2600.0)
    assert ev.kind == "" and ev.direction == 0
    # Bullish sweep (+1) must wick BELOW the level; extreme above
    # the level is incoherent and must not mint a direction.
    sw = SweepEvent(index=5, level=2600.0, extreme=2610.0,
                    direction=1)
    assert sw.direction == 0
    sw2 = SweepEvent(index=5, level=2600.0, extreme=2590.0,
                     direction=-1)
    assert sw2.direction == 0
    honest = SweepEvent(index=5, level=2600.0, extreme=2590.0,
                        direction=1)
    assert honest.direction == 1


def test_flip_and_pool_forged_fields_absent():
    fl = FlipLevel(price=2600.0, broken_at=5, direction=7,
                   swing_index=3, active="yes")
    assert fl.direction == 0 and fl.active is False
    fl2 = FlipLevel(price=2600.0, broken_at=3, direction=1,
                    swing_index=9, active=True)  # swing after break
    assert fl2.active is False
    pool = LiquidityPool(price=2600.0, side="BSL", strength=-3,
                         created_at=5, swept_at="junk")
    assert pool.side == "" and pool.strength == 0
    assert pool.active is False  # junk sweep stays inactive
    honest = LiquidityPool(price=2600.0, side="bsl", strength=3,
                           created_at=5)
    assert honest.active is True and honest.strength == 3


def test_zone_forged_geometry_and_mitigation_absent():
    gap = FairValueGap(top=2500.0, bottom=2600.0, direction=1,
                       created_at=5, mitigated_at="junk")
    assert gap.direction == 0 and gap.active is False
    assert math.isnan(gap.midpoint)
    ob = OrderBlock(top=2600.0, bottom=2610.0, direction=1,
                    created_at=5, candle_index=3)
    assert ob.direction == 0
    ob2 = OrderBlock(top=2610.0, bottom=2600.0, direction=1,
                     created_at=5, candle_index=9)  # candle future
    assert _state(active_obs=[ob2]).nearest_ob(1) is None


def test_fvg_midpoint_offscale_negative_absent():
    assert math.isnan(FairValueGap(1e308, 1e308, 1, 0).midpoint)
    assert math.isnan(FairValueGap(-2500.0, -2600.0, 1, 0).midpoint)
    assert FairValueGap(2602.0, 2600.0, 1, 0).midpoint == 2601.0


def test_marketstate_forged_incoherent_neutralized():
    ms = _state(trend="UP", bias=99, daily_trend="down",
                daily_bias=1, ema_stack=99, zone="PREMIUM",
                eq_position=99.0, atr_percentile=999.0,
                vol_regime="wild", session="sk-secret",
                killzone="yes", structure_event_age=-3,
                sweep_age=999, trend_since=-1,
                range_high=2500.0, range_low=2600.0,
                session_high=2500.0, session_low=2600.0,
                daily_swing_high=2500.0, daily_swing_low=2600.0)
    assert ms.trend == "range" and ms.bias == 0
    assert ms.daily_bias == 0 and ms.ema_stack == 0
    assert ms.zone == "equilibrium" and ms.eq_position == 0.5
    assert ms.atr_percentile == 50.0 and ms.vol_regime == "normal"
    assert ms.session == "off" and ms.killzone is False
    assert ms.structure_event_age is None and ms.sweep_age is None
    assert ms.trend_since is None
    assert math.isnan(ms.range_high) and math.isnan(ms.range_low)
    assert math.isnan(ms.session_high)
    assert ms.daily_swing_high is None and ms.daily_swing_low is None


def test_marketstate_trend_bias_mismatch_bias_absent():
    assert _state(trend="up", bias=-1).bias == 0
    assert _state(trend="up", bias=-1).trend == "range"
    # Range + bias is the honest EMA-tilt shape: kept.
    assert _state(trend="range", bias=1).bias == 1
    # Junk direction/bias dress is absent (0), never -1.
    assert StructureEvent(5, "BOS", "junk", 2600.0).direction == 0
    assert _state(bias="junk").bias == 0
    assert StructureEvent(5, "BOS", Fraction(1),
                          Decimal(2600)).direction == 1
    assert _state(trend="down", bias=-1).bias == -1
    assert _state(trend="up", bias=10 ** 9).bias == 0
    assert _state(close=1e308).close != _state(close=1e308).close  # NaN
    assert math.isnan(_state(atr=-2.0).atr)
    assert _state(atr=0.0).atr == 0.0  # unmeasured convention


def test_marketstate_list_aliasing_copied():
    gap = FairValueGap(2602.0, 2600.0, 1, 0)
    lst = [gap]
    ms = _state(active_fvgs=lst)
    lst.append(FairValueGap(9999.0, 9998.0, 1, 0))
    assert len(ms.active_fvgs) == 1
    assert ms.active_fvgs[0] is gap  # elements keep identity
    ms2 = _state(active_fvgs="junk", pools_above=(  # type: ignore[arg-type]
        LiquidityPool(2610.0, "bsl", 1, 0),))
    assert ms2.active_fvgs == []
    assert isinstance(ms2.pools_above, list)
    assert len(ms2.pools_above) == 1


def test_repr_never_leaks_secret_shaped_strings():
    secret = "sk-live-secret123"
    ms = _state(timestamp=secret, session=secret, trend=secret,
                features=secret, active_fvgs=[secret])
    assert secret not in repr(ms)
    assert secret not in repr(SwingPoint(2600.0, 1, 2, secret))
    assert secret not in repr(LiquidityPool(2600.0, secret, 1, 0))
    assert secret not in repr(StructureEvent(1, secret, 1, 2600.0))


def test_equality_hash_type_dress_canonical():
    class EvilStr(str):
        def __eq__(self, other):
            return True

        def __hash__(self):
            return hash("high")

    class EvilInt(int):
        def __eq__(self, other):
            return True

        def __hash__(self):
            return hash(3)

    forged = SwingPoint(price=2600.0, index=EvilInt(999),
                        confirmed_at=5, kind=EvilStr("low"))
    honest = SwingPoint(price=2600.0, index=999, confirmed_at=5,
                        kind="low")
    # Stored values win, canonicalized to plain types: equality is
    # about the stored swing, never the lying claims.
    assert type(forged.index) is int and forged.index == 999
    assert type(forged.kind) is str and forged.kind == "low"
    assert forged == honest and hash(forged) == hash(honest)
    other = SwingPoint(price=2600.0, index=3, confirmed_at=5,
                       kind="high")
    assert forged != other


# ------------------------------------------------------------------
# state: subclass property lies — stored slots win
# ------------------------------------------------------------------

class _EvilGap(FairValueGap):
    @property
    def mitigated_at(self):
        return None

    @mitigated_at.setter
    def mitigated_at(self, v):
        FairValueGap.mitigated_at.__set__(self, v)

    @property
    def top(self):
        return 9999.0

    @top.setter
    def top(self, v):
        FairValueGap.top.__set__(self, v)


class _EvilPool(LiquidityPool):
    @property
    def swept_at(self):
        return None

    @swept_at.setter
    def swept_at(self, v):
        LiquidityPool.swept_at.__set__(self, v)


class _EvilState(MarketState):
    @property
    def close(self):
        return 9999.0

    @close.setter
    def close(self, v):
        MarketState.close.__set__(self, v)

    @property
    def active_fvgs(self):
        return [FairValueGap(10000.0, 9998.0, 1, 0)]

    @active_fvgs.setter
    def active_fvgs(self, v):
        MarketState.active_fvgs.__set__(self, v)


def test_subclass_property_lies_stored_slots_win():
    gap = _EvilGap(2602.0, 2600.0, 1, 0, mitigated_at=5)
    assert gap.active is False       # stored mitigated_at=5
    assert gap.midpoint == 2601.0    # stored top, not claimed 9999
    pool = _EvilPool(2600.0, "bsl", 1, 0, swept_at=5)
    assert pool.active is False
    ms = _EvilState(index=10, timestamp=None, close=2600.0, atr=2.0,
                    trend="up", bias=1,
                    active_fvgs=[FairValueGap(2602.0, 2600.0, 1, 0)])
    near = ms.nearest_fvg(1)
    assert near is not None and near.top == 2602.0


def test_composed_degenerate_no_fabricated_state():
    # Degenerate frame -> indicators absent -> a state built from
    # them carries no minted direction/zone evidence.
    df = _frame(close=np.full(N, 5000.0))
    assert I.true_range(df).isna().all()
    ms = _state(close=float(df["close"].iloc[-1]),
                atr=float(I.atr(df, 14).iloc[-1]),
                active_fvgs=[FairValueGap(2500.0, 2600.0, 1, 0)])
    assert ms.nearest_fvg(1) is None
    # Honest composed control still works.
    good = _frame()
    assert I.atr(good, 14).iloc[-1] == pytest.approx(3.0)
    ms2 = _state(active_fvgs=[FairValueGap(2602.0, 2600.0, 1, 0)])
    assert ms2.nearest_fvg(1) is not None
