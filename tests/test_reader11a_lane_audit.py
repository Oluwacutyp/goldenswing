"""Reader round11 slice A: entity/escape/confusable header
duplicates, fabricated string-clock components, honest
string/categorical clocks, FVG/OB across corrupt bars,
indicator full-bar geometry + EMA scale, fresh (age-0)
event/sweep/flip/FVG coherence vs the close, short-array
snapshot range, future pool merge target, CoW read-only
composed rehearsal."""
from __future__ import annotations

import numpy as np
import pandas as pd

from goldenswing.reader import MarketReader, ReaderConfig
from goldenswing.reader import indicators as I
from goldenswing.reader.state import (
    FairValueGap,
    FlipLevel,
    LiquidityPool,
    StructureEvent,
    SweepEvent,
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


# ---- header identity ---------------------------------------------------

def test_header_entity_escape_duplicates_absent():
    for extra in (r"&#X63;lose", r"&#99lose", r"&#x63lose",
                  r"\U00000063lose", r"\u{63}lose", r"\x{63}lose",
                  r"%u0063lose", r"\143lose", "&ccedil;lose",
                  "&Tab;close", r"clos%C3%A9", r"h&#105;gh",
                  r"&#111;pen"):
        df = _frame(60)
        df[extra] = 9999.0
        assert R.read(df) == [], extra
        assert np.isnan(I.true_range(df)).all(), extra
    # Honest extra columns still read.
    df = _frame(60)
    df["volume"] = 10.0
    df["vwap"] = 3700.0
    assert len(R.read(df)) == 60


def test_header_confusable_symbol_leet_duplicates_absent():
    for extra in ("¢lose", "clos€", "hi6h", "hi9h", "c|ose",
                  "cl()se", "ᴄʟᴏꜱᴇ", "ʜɪɢʜ", "꜀lose", "ƈlose",
                  "hiɡh", "ʰigh", "ˡow", "ᴏᴘᴇɴ", "c10se"):
        df = _frame(60)
        df[extra] = 9999.0
        assert R.read(df) == [], extra
        assert not (I.atr(df) > 0).any(), extra  # absent ATR is 0


# ---- string clocks ------------------------------------------------------

def _clock_frame(idx):
    n = len(idx)
    c = np.full(n, 3700.0)
    return pd.DataFrame({"open": c, "high": c + 1, "low": c - 1,
                         "close": c}, index=pd.Index(idx))


def test_string_clock_fabricated_components_absent():
    # Time-only strings mint today's date; month-year / year+time
    # mint the 1st / Jan 1 — a guessed clock is absent, exactly
    # like the bare-date and slash-clock seams before it.
    for idx in ([f"{h:02d}:{m:02d}" for h in range(12)
                 for m in (0, 30)],
                [f"2026-{m:02d}" for m in range(1, 13)] * 5,
                [f"2026-01 {h:02d}:00" for h in range(24)],
                [f"2026 {h:02d}:00" for h in range(24)],
                [f"05.01.2026 {h:02d}:00" for h in range(12)],
                [f"01.05.2026 {h:02d}:00" for h in range(12)]):
        assert R.read(_clock_frame(idx)) == [], idx[0]


def test_string_clock_honest_formats_read():
    for idx in ([f"2026-01-05 {h:02d}:00:00" for h in range(12)],
                [f"2026-01-05T{h:02d}:00:00+00:00"
                 for h in range(12)],
                [f"5 Jan 2026 {h:02d}:00" for h in range(12)],
                [f"Jan 5, 2026 {h:02d}:00" for h in range(12)],
                [f"Mon, 05 Jan 2026 {h:02d}:00:00 GMT"
                 for h in range(12)],
                [f"2026.01.05 {h:02d}:00" for h in range(12)],
                [f"20260105T{h:02d}0000" for h in range(12)]):
        states = R.read(_clock_frame(idx))
        assert len(states) == 12, idx[0]
        assert states[0].timestamp == pd.Timestamp(
            "2026-01-05", tz="UTC")


def test_string_and_categorical_clock_index_reads():
    df = _frame(60)
    iso = df.index.strftime("%Y-%m-%d %H:%M:%S")
    for idx in (pd.Index(iso, dtype="string"),
                pd.CategoricalIndex(df.index),
                pd.CategoricalIndex(iso)):
        d = df.copy()
        d.index = idx
        states = R.read(d)
        assert len(states) == 60, idx.dtype
        assert states[-1].close == df["close"].iloc[-1]
    d = df.copy()
    d.index = pd.MultiIndex.from_arrays([iso, range(60)])
    assert R.read(d) == []


# ---- corrupt-bar composition -------------------------------------------

def test_fvg_across_corrupt_middle_bar_absent():
    df = _frame(60)
    df.iloc[30] = [3700.0, 3701.0, 3699.0, 3700.0]
    df.iloc[31] = np.nan
    df.iloc[32] = [3706.0, 3707.0, 3705.0, 3706.0]
    states = R.read(df)
    assert len(states) == 60
    assert all(g.created_at != 32 for g in states[32].active_fvgs)
    assert states[32].bull_disp_fvg_age != 0
    # Honest three-bar gap still mints.
    df.iloc[31] = [3702.0, 3704.0, 3701.5, 3703.5]
    states = R.read(df)
    assert any(g.created_at == 32 for g in states[32].active_fvgs)


def test_ob_corrupt_displacement_candle_absent():
    ev = StructureEvent(10, "BOS", 1, 3700.0)
    o = np.full(11, 3700.0)
    h = np.full(11, 3701.0)
    lo = np.full(11, 3699.0)
    c = np.full(11, 3700.0)
    br = np.zeros(11)
    o[9], c[9] = 3701.0, 3699.5  # opposite candle
    br[10] = 5.0
    assert R._make_order_block(
        ev, 10, o, h, lo, c, br, ReaderConfig()) is not None
    for arr in (o, h, lo, c):
        bad = arr.copy()
        bad[10] = np.nan
        args = [bad if a is arr else a for a in (o, h, lo, c)]
        assert R._make_order_block(
            ev, 10, *args, br, ReaderConfig()) is None
    h2 = h.copy()
    h2[10] = 3690.0  # inverted displacement bar
    assert R._make_order_block(
        ev, 10, o, h2, lo, c, br, ReaderConfig()) is None


# ---- indicators ----------------------------------------------------------

def test_indicator_full_bar_geometry():
    df = _frame(60)
    assert np.isfinite(I.true_range(df).iloc[40])
    bad = df.copy()
    bad.iloc[40, 0] = bad.iloc[40, 1] + 50.0  # open above high
    assert np.isnan(I.true_range(bad).iloc[40])
    assert np.isnan(I.body_ratio(bad, [2.0] * 60)[40])
    # The corrupt bar also poisons the next bar's prev-close leg.
    assert np.isnan(I.true_range(bad).iloc[41])
    atr = I.atr(bad)
    assert np.isnan(atr.iloc[40]) or atr.iloc[40] == atr.iloc[39]
    # Partial frames keep the reader-10a contract (range/body
    # math needs no open / no high-low); present-but-corrupt
    # geometry above is the absent case.
    no_open = df.drop(columns=["open"])
    assert np.isfinite(I.true_range(no_open).iloc[40])
    no_hl = df.drop(columns=["high", "low"])
    assert np.isfinite(I.body_ratio(no_hl, [2.0] * 60)).all()


def test_ema_foreign_scale_absent():
    out = I.ema(np.array([3700.0, 3701.0, 1e308, -5.0, 3702.0]), 2)
    assert np.isfinite(out).all()
    assert out[2] == out[1]  # absent carries, never drags
    assert out[3] == out[1]
    assert 3700.0 < out[4] < 3702.0
    assert np.isnan(I.ema(np.array([1e308, -1.0]), 2)).all()


# ---- fresh-structure coherence ------------------------------------------

def test_snapshot_fresh_event_sweep_coherence():
    s = _snap(last_event=StructureEvent(50, "BOS", 1, 3800.0),
              last_sweep=SweepEvent(50, 3800.0, 3790.0, 1))
    assert s.last_structure_event is None
    assert s.last_sweep is None
    s = _snap(last_event=StructureEvent(50, "BOS", -1, 3600.0),
              last_sweep=SweepEvent(50, 3600.0, 3610.0, -1))
    assert s.last_structure_event is None
    assert s.last_sweep is None
    # Old events legitimately sit across the close (price came
    # back); fresh coherent ones keep.
    s = _snap(last_event=StructureEvent(10, "BOS", 1, 3800.0),
              last_sweep=SweepEvent(10, 3800.0, 3790.0, 1))
    assert s.last_structure_event is not None
    assert s.last_sweep is not None
    s = _snap(last_event=StructureEvent(50, "BOS", 1, 3690.0),
              last_sweep=SweepEvent(50, 3690.0, 3680.0, 1))
    assert s.last_structure_event is not None
    assert s.last_sweep is not None


def test_snapshot_fresh_flip_fvg_coherence():
    s = _snap(flips=[FlipLevel(3800.0, 50, 1, 10, True)],
              fvgs=[FairValueGap(3810.0, 3800.0, 1, 50)])
    assert s.active_flips == []
    assert s.active_fvgs == []
    s = _snap(flips=[FlipLevel(3600.0, 50, -1, 10, True)],
              fvgs=[FairValueGap(3600.0, 3590.0, -1, 50)])
    assert s.active_flips == []
    assert s.active_fvgs == []
    # Older flips/gaps across the close are retest territory.
    s = _snap(flips=[FlipLevel(3800.0, 20, 1, 10, True)],
              fvgs=[FairValueGap(3810.0, 3800.0, 1, 20)])
    assert len(s.active_flips) == 1
    assert len(s.active_fvgs) == 1
    s = _snap(flips=[FlipLevel(3690.0, 50, 1, 10, True)],
              fvgs=[FairValueGap(3695.0, 3690.0, 1, 50)])
    assert len(s.active_flips) == 1
    assert len(s.active_fvgs) == 1


def test_trusted_snapshot_fresh_coherence():
    kw = {"t": 50, "ts": pd.Timestamp("2026-01-01", tz="UTC"),
          "close": 3700.0, "atr": 2.0, "trend": "up",
          "swing_highs": [], "swing_lows": [], "pools": [],
          "fvgs": [FairValueGap(3810.0, 3800.0, 1, 50)],
          "obs": [],
          "last_event": StructureEvent(50, "BOS", 1, 3800.0),
          "last_sweep": SweepEvent(50, 3800.0, 3790.0, 1),
          "atr_pct": 50.0, "momentum": 0.0, "body": 0.0,
          "bull_disp": 0.0, "bear_disp": 0.0,
          "session": "london", "killzone": True,
          "sess_hi": 3710.0, "sess_lo": 3690.0,
          "high": np.full(60, 3710.0), "low": np.full(60, 3690.0),
          "flips": [FlipLevel(3800.0, 50, 1, 10, True)],
          "_range": (3710.0, 3690.0)}
    s = R._snapshot_trusted(**kw)
    assert s.last_structure_event is None
    assert s.last_sweep is None
    assert s.active_fvgs == []
    assert s.active_flips == []


def test_snapshot_short_array_range_absent():
    s = _snap(high=np.array([9999.0]), low=np.array([9998.0]))
    assert np.isnan(s.range_high) and np.isnan(s.range_low)
    assert s.eq_position == 0.5
    s = _snap(high=np.full(60, 3710.0), low=np.array([3690.0]))
    assert np.isnan(s.range_high) and np.isnan(s.range_low)


def test_add_pool_future_merge_target_absent():
    pools = [LiquidityPool(3700.0, "bsl", 3, 999)]
    R._add_pool(pools, 3700.0, "bsl", 5, 2.0, ReaderConfig())
    # The future pool cannot absorb the honest mint.
    assert len(pools) == 2
    assert pools[1].created_at == 5 and pools[1].strength == 1
    assert pools[0].strength == 3


# ---- composed rehearsal ---------------------------------------------------

def test_composed_cow_readonly_rehearsal():
    df = _frame(240)
    before = df.copy(deep=True)
    with pd.option_context("mode.copy_on_write", True):
        states = R.read(df)
        tr = I.true_range(df)
        atr = I.atr(df)
        body = I.body_ratio(df, atr)
        ema = I.ema(df["close"].to_numpy(dtype=float), 50)
    assert len(states) == 240
    assert states[-1].close == df["close"].iloc[-1]
    assert np.isfinite(tr.iloc[50:]).all()
    assert np.isfinite(atr.iloc[50:]).all()
    assert np.isfinite(body[50:]).all()
    assert np.isfinite(ema[50:]).all()
    pd.testing.assert_frame_equal(df, before)
    # String-clock twin reads the identical closes.
    twin = df.copy()
    twin.index = pd.Index(
        df.index.strftime("%Y-%m-%d %H:%M:%S"), dtype="string")
    twin_states = R.read(twin)
    assert [s.close for s in twin_states] == \
        [s.close for s in states]
