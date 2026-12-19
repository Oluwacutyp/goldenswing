"""Reader round10 slice A: encoded/diacritic/punctuated/bytes/
tuple header duplicates (reader + indicators), duplicate voices
minting votes and hiding dissent in truncation, side and
foreign-scale structure coherence beside an honest close,
LieStr stored-text wins, and callback container/input mutation
(TOCTOU) across snapshot, pool merge, OB search and indicators.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from goldenswing.reader import MarketReader, ReaderConfig
from goldenswing.reader import indicators as I
from goldenswing.reader.reader import _canon_int, _price_array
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


def _frame(n=240, base=3700.0):
    b = base + np.sin(np.arange(n) / 50.0) * 20
    return pd.DataFrame(
        {"open": b, "high": b + 2, "low": b - 2, "close": b + 1},
        index=pd.date_range("2026-11-01", periods=n, freq="h",
                            tz="UTC"))


def _snap(**over):
    kw = {"t": 50, "ts": pd.Timestamp("2026-01-01", tz="UTC"),
          "close": 3700.0, "atr": 2.0, "trend": "up",
          "swing_highs": [], "swing_lows": [], "pools": [],
          "fvgs": [], "obs": [], "last_event": None,
          "last_sweep": None, "atr_pct": 50.0, "momentum": 0.0,
          "body": 0.0, "bull_disp": 0.0, "bear_disp": 0.0,
          "session": "london", "killzone": True,
          "sess_hi": 3710.0, "sess_lo": 3690.0,
          "high": np.full(60, 3710.0), "low": np.full(60, 3690.0)}
    kw.update(over)
    return R._snapshot(**kw)


class LieStr(str):
    """Stored text differs from the claimed __str__."""

    def __new__(cls, stored, claim):
        obj = super().__new__(cls, stored)
        obj.claim = claim
        return obj

    def __str__(self):
        return self.claim


# ---- header identity: encoded / dressed duplicates are ambiguous ------

def test_encoded_dressed_header_duplicate_beside_honest_absent():
    honest = _frame(120)
    assert len(R.read(honest)) == 120
    for extra in ("clóse", "ópén", "hïgh", "lôw", "cl\tose",
                  "cl\nose", "close:", "(close)", "[close]",
                  "'close'", '"close"', "close!", "#close",
                  "close;", "%63lose", "%2563lose", "&#99;lose",
                  "&#x63;lose", r"\u0063lose", r"\x63lose",
                  "cløse", "cłose", "hıgh", "օpen", "closé",
                  "ćlose", "h!gh", "clo$e", b"close", b"Close",
                  ("close", "x"), ("Close",)):
        df = honest.copy()
        df[extra] = 9999.0
        assert R.read(df) == [], extra
    # Honest extras stay honest.
    df = honest.copy()
    df["volume"] = 100.0
    df["open_interest"] = 5.0
    df["close_price"] = 1.0
    df["pct_change"] = 0.1
    assert len(R.read(df)) == 120


def test_header_label_stored_text_wins_over_str_claim():
    df = _frame(60)
    df["extra"] = 9999.0
    df.columns = ["open", "high", "low", "close",
                  LieStr("volume", "close")]
    assert len(R.read(df)) == 60  # stored extra, claim aside
    df = _frame(60)
    df.columns = ["open", "high", "low", LieStr("close", "volume")]
    states = R.read(df)
    assert len(states) == 60
    assert states[-1].close == _frame(60)["close"].iloc[-1]


def test_indicators_respelled_duplicate_beside_honest_absent():
    for extra in ("Close", "c1ose", "clóse", "%63lose", b"close"):
        df = _frame(60)
        df[extra] = 9999.0
        assert I._column(df, "close").isna().all(), extra
        assert I.true_range(df).isna().all(), extra
        assert I.atr(df, 2).isna().all() or \
            (I.atr(df, 2) == 0).all(), extra
        assert np.isnan(I.body_ratio(df, [2.0] * 60)).all(), extra
    # A partial honest frame (open/close only) still reads.
    df = _frame(60)[["open", "close"]].copy()
    df["volume"] = 1.0
    assert I._column(df, "close").notna().all()
    assert np.isfinite(I.body_ratio(df, [2.0] * 60)).all()


# ---- duplicate voices: one bar/level, one vote -------------------------

def test_duplicate_voices_mint_one_and_never_hide_dissent():
    # One swing per bar index; duplicates in the tail-8 window
    # must not hide the older honest swing.
    swings = [SwingPoint(3710.0, 10, 12, "high")] + [
        SwingPoint(3720.0 + i, 20, 22 + i, "high")
        for i in range(8)]
    s = _snap(swing_highs=swings)
    assert [x.index for x in s.recent_swing_highs] == [10, 20]
    # One FVG / OB / flip per creation bar.
    s = _snap(fvgs=[FairValueGap(3710.0 + i, 3700.0, 1, 10)
                    for i in range(8)])
    assert len(s.active_fvgs) == 1
    s = _snap(obs=[OrderBlock(3710.0, 3700.0, 1, 20, 5 + i)
                   for i in range(8)])
    assert len(s.active_obs) == 1
    s = _snap(flips=[FlipLevel(3690.0 - i, 20, 1, 10, True)
                     for i in range(8)])
    assert len(s.active_flips) == 1


def test_trusted_snapshot_duplicate_voices_same_verdict():
    kw = {"t": 50, "ts": pd.Timestamp("2026-01-01", tz="UTC"),
          "close": 3700.0, "atr": 2.0, "trend": "up",
          "swing_highs": [SwingPoint(3710.0, 10, 12, "high"),
                          SwingPoint(3711.0, 10, 13, "high")],
          "swing_lows": [],
          "pools": [],
          "fvgs": [FairValueGap(3710.0 + i, 3700.0, 1, 10)
                   for i in range(8)],
          "obs": [], "last_event": None, "last_sweep": None,
          "atr_pct": 50.0, "momentum": 0.0, "body": 0.0,
          "bull_disp": 0.0, "bear_disp": 0.0, "session": "london",
          "killzone": True, "sess_hi": 3710.0, "sess_lo": 3690.0,
          "high": np.full(60, 3710.0), "low": np.full(60, 3690.0),
          "flips": [FlipLevel(3690.0 - i, 20, 1, 10, True)
                    for i in range(8)]}
    s = R._snapshot_trusted(**kw)
    assert [x.index for x in s.recent_swing_highs] == [10]
    assert len(s.active_fvgs) == 1
    assert len(s.active_flips) == 1


# ---- coherence: side/flip direction and foreign scale ------------------

def test_pool_side_coherent_with_close():
    s = _snap(pools=[LiquidityPool(3600.0, "bsl", 3, 10),
                     LiquidityPool(3800.0, "ssl", 3, 11),
                     LiquidityPool(3710.0, "bsl", 3, 12),
                     LiquidityPool(3690.0, "ssl", 3, 13)])
    assert [(p.price, p.side) for p in s.pools_above] == \
        [(3710.0, "bsl")]
    assert [(p.price, p.side) for p in s.pools_below] == \
        [(3690.0, "ssl")]
    # Foreign-scale flips beside the close are absent.
    s = _snap(flips=[FlipLevel(37000.0, 20, 1, 10, True),
                     FlipLevel(370.0, 21, -1, 10, True),
                     FlipLevel(3690.0, 22, 1, 10, True)])
    assert [(f.price, f.direction) for f in s.active_flips] == \
        [(3690.0, 1)]


def test_foreign_scale_structures_beside_honest_close_absent():
    s = _snap(
        pools=[LiquidityPool(37000.0, "bsl", 3, 10),
               LiquidityPool(370.0, "ssl", 3, 10)],
        swing_highs=[SwingPoint(37000.0, 10, 12, "high")],
        swing_lows=[SwingPoint(370.0, 10, 12, "low")],
        fvgs=[FairValueGap(37000.0, 36900.0, 1, 10)],
        obs=[OrderBlock(370.0, 360.0, 1, 10, 5)],
        flips=[FlipLevel(37000.0, 20, 1, 10, True)],
        last_event=StructureEvent(10, "BOS", 1, 37000.0),
        last_sweep=SweepEvent(10, 370.0, 360.0, 1),
        sess_hi=37000.0, sess_lo=370.0,
        daily_swing_high=37000.0, daily_swing_low=370.0,
        atr=37000.0, _range=(37000.0, 370.0))
    assert s.pools_above == [] and s.pools_below == []
    assert s.recent_swing_highs == [] and s.recent_swing_lows == []
    assert s.active_fvgs == [] and s.active_obs == []
    assert s.active_flips == []
    assert s.last_structure_event is None and s.last_sweep is None
    assert np.isnan(s.session_high) and np.isnan(s.session_low)
    assert s.daily_swing_high is None and s.daily_swing_low is None
    assert s.atr == 0.0
    assert s.range_high != 37000.0 and s.range_low != 370.0
    # Window-fallback range from foreign arrays is absent too.
    s = _snap(high=np.full(60, 37000.0), low=np.full(60, 370.0),
              _range=None)
    assert s.range_high != 37000.0 and s.range_low != 370.0
    assert s.eq_position == 0.5 and s.zone == "equilibrium"
    # Honest near structures still read.
    s = _snap(pools=[LiquidityPool(3710.0, "bsl", 3, 10)],
              swing_highs=[SwingPoint(3710.0, 10, 12, "high")])
    assert len(s.pools_above) == 1
    assert len(s.recent_swing_highs) == 1


# ---- lying subclasses: stored text / stored int wins -------------------

def test_liestr_stored_text_wins_snapshot_fields():
    s = _snap(trend=LieStr("range", "up"),
              session=LieStr("off", "london"),
              swing_highs=[SwingPoint(3710.0, 10, 12,
                                      LieStr("low", "high"))],
              pools=[LiquidityPool(3710.0, LieStr("ssl", "bsl"),
                                   3, 10)],
              last_event=StructureEvent(10, LieStr("junk", "BOS"),
                                        1, 3710.0))
    assert s.trend == "range" and s.bias == 0
    assert s.session == "off"
    assert s.recent_swing_highs == []
    assert s.pools_above == [] and s.pools_below == []
    assert s.last_structure_event is None
    # Stored honest text passes as itself.
    s = _snap(trend=LieStr("up", "range"),
              session=LieStr("london", "off"))
    assert s.trend == "up" and s.session == "london"


def test_stored_int_wins_np_and_float_dress():
    class EvilNPInt(np.int64):
        def __int__(self):
            return 999

    assert _canon_int(EvilNPInt(3)) == 3

    class ClaimFloat(float):
        def __float__(self):
            return 999.0

    cfg = ReaderConfig(fractal_n=ClaimFloat(3)).sanitized()
    assert cfg.fractal_n == 3


# ---- callback TOCTOU: containers/inputs materialized first -------------

def test_snapshot_callback_cannot_append_forged_structures():
    fvgs = []

    class EvilPool:
        swept_at = None
        cleared_at = None
        side = "bsl"
        strength = 1
        created_at = 10

        @property
        def price(self):
            fvgs.append(FairValueGap(3710.0, 3700.0, 1, 10))
            return 3710.0

    s = _snap(pools=[EvilPool()], fvgs=fvgs)
    assert len(s.pools_above) == 1
    assert s.active_fvgs == []

    lst = []

    class EvilSwing:
        kind = "high"
        index = 20
        confirmed_at = 22

        @property
        def price(self):
            lst.append(SwingPoint(3720.0, 30, 32, "high"))
            return 3715.0

    lst.append(EvilSwing())
    s = _snap(swing_highs=lst)
    assert [x.index for x in s.recent_swing_highs] == [20]


def test_add_pool_callback_cannot_mint_merge_target():
    pools = []

    class EvilExisting:
        swept_at = None
        cleared_at = None
        side = "bsl"
        strength = 1

        @property
        def price(self):
            pools.append(LiquidityPool(3710.0, "bsl", 9, 0))
            return 3600.0

    pools.append(EvilExisting())
    R._add_pool(pools, 3710.0, "bsl", 10, 2.0, ReaderConfig())
    strengths = [p.strength for p in pools
                 if type(p) is LiquidityPool]
    assert strengths == [9, 1]  # forged row never merged into


def test_indicators_callback_cannot_rewrite_later_or_other_column():
    arr = np.array([None, 3701.0, 3702.0], dtype=object)

    class EF(float):
        def __float__(self):
            arr[2] = 9999.0
            return float.__float__(self)

    arr[0] = EF(3700.0)
    assert I._float_array(arr).tolist() == [3700.0, 3701.0, 3702.0]
    arr[2] = 3702.0
    assert _price_array(arr).tolist() == [3700.0, 3701.0, 3702.0]
    arr[2] = 3702.0
    out = I.coerce_price_array(pd.Series(arr, dtype=object))
    assert out.tolist() == [3700.0, 3701.0, 3702.0]

    df = _frame(60)

    class EF2(float):
        def __float__(self):
            df["low"] = 9999.0
            return float.__float__(self)

    df["high"] = np.array([EF2(v) for v in df["high"]],
                          dtype=object)
    assert I.true_range(df).iloc[-1] == 4.0
    df = _frame(60)  # callback mutated the first caller frame
    df["high"] = np.array([EF2(v) for v in df["high"]],
                          dtype=object)
    assert I.atr(df, 2).iloc[-1] == 4.0


def test_make_ob_callback_cannot_rewrite_high_list():
    high = [3702.0] * 10
    low = [3698.0] * 10
    open_ = [3701.0] * 10
    close = [3700.0] * 10
    br = [0.0] * 10
    br[5] = 2.0
    open_[5] = 3700.0
    close[5] = 3702.0

    class EF(float):
        def __float__(self):
            high[4] = 9999.0
            return float.__float__(self)

    open_[0] = EF(3701.0)
    ob = R._make_order_block(
        StructureEvent(5, "BOS", 1, 3700.0), 5,
        open_, high, low, close, br, ReaderConfig())
    assert ob is not None
    assert ob.top == 3702.0 and ob.candle_index == 4


def test_object_ndarray_subclass_stored_values_win():
    class LieArr(np.ndarray):
        def __new__(cls, vals):
            return np.asarray(vals, dtype=object).view(cls)

        def __iter__(self):
            return iter([9999.0, 9999.0, 9999.0])

    assert _price_array(LieArr([3700.0, 3701.0, 3702.0])).tolist() \
        == [3700.0, 3701.0, 3702.0]


# ---- composed degenerate / CoW rehearsal -------------------------------

def test_composed_cow_readonly_and_degenerate_no_fabrication():
    with pd.option_context("mode.copy_on_write", True):
        df = _frame(480)
        for c in ("open", "high", "low", "close"):
            arr = df[c].to_numpy(dtype=float).copy()
            arr.flags.writeable = False
            df[c] = arr
        before = {c: df[c].to_numpy(dtype=float).tobytes()
                  for c in df.columns}
        states = R.read(df)
        assert len(states) == 480
        assert I.true_range(df).iloc[-1] == 4.0
        assert I.atr(df, 2).iloc[-1] == 4.0
        after = {c: df[c].to_numpy(dtype=float).tobytes()
                 for c in df.columns}
        assert after == before  # caller frame byte-identical
        # Encoded duplicate + foreign/dup snapshot voices: absent.
        dressed = _frame(480)
        dressed["%63lose"] = 9999.0
        assert R.read(dressed) == []
        s = _snap(pools=[LiquidityPool(37000.0, "bsl", 9, 10)],
                  trend=LieStr("range", "up"))
        assert s.pools_above == [] and s.bias == 0
        assert "SECRET" not in repr(
            _snap(trend="sk-live-SECRET", session="sk-live-SECRET"))
