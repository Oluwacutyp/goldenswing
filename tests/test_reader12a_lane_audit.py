"""Reader round12 slice A: plain-English/wrapper header twins,
quadruple-encoded headers, fabricated UTC offsets, body vs
displacement-window dissent, OB event dissent, daily open/clock dissent, partial
body-ratio geometry, huge-Decimal dress, CoW composed pin."""
from __future__ import annotations

from decimal import Decimal

import numpy as np
import pandas as pd

from goldenswing.reader import MarketReader, ReaderConfig
from goldenswing.reader import indicators as I
from goldenswing.reader.reader import _canon_int
from goldenswing.reader.state import StructureEvent

R = MarketReader()


def _frame(n=60, base=3700.0):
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
    return kw


# ---- header identity: synonyms / wrappers / encoding -----------

def test_header_synonym_wrapper_duplicates_absent():
    for extra in ("closing", "opening", "highest", "lowest",
                  "hi", "lo", "last", "close/USD",
                  "close (USD)", "USD close", "close.1",
                  "close_1", "close (1)", "close2", "cIose",
                  "CIose", "lovv", "%25252563lose",
                  "&amp;amp;amp;#99;lose"):
        df = _frame()
        df[extra] = 9999.0
        assert R.read(df) == [], extra
        assert np.isnan(I.true_range(df)).all(), extra
    df = _frame()
    df[frozenset({"close"})] = 9999.0
    assert R.read(df) == []
    # Honest extras (incl. derived/secret-dress columns) still
    # read, and secret values never reach the state surface.
    df = _frame()
    df["volume"] = 10.0
    df["vwap"] = 3700.0
    df["seed_phrase"] = "hunter2-secret"
    df["otp_code"] = "123456"
    states = R.read(df)
    assert len(states) == 60
    assert "hunter2" not in repr(states)


# ---- string clocks: fabricated offsets --------------------------

def test_string_clock_fabricated_offset_absent():
    for off in ("+15:00", "+13:60", "+00:99", "-13:00", "+1460"):
        df = _frame(5)
        df.index = [f"2026-01-0{i + 1} 00:00{off}"
                    for i in range(5)]
        assert R.read(df) == [], off
    for off in ("+14:00", "-12:00", "+05:45", "Z"):
        df = _frame(5)
        df.index = [f"2026-01-0{i + 1} 00:00{off}"
                    for i in range(5)]
        assert len(R.read(df)) == 5, off


# ---- body vs displacement window dissent ------------------------

def test_body_displacement_window_coherence():
    s = R._snapshot(**_snap(body=2.5, bull_disp=0.0,
                            bear_disp=0.0))
    assert s.bull_disp_3 == 2.5 and s.bear_disp_3 == 0.0
    s = R._snapshot(**_snap(body=-3.0, bull_disp=0.5,
                            bear_disp=1.0))
    assert s.bear_disp_3 == 3.0 and s.bull_disp_3 == 0.5
    kw = _snap(body=2.5, bull_disp=0.0)
    assert R._snapshot_trusted(**kw).bull_disp_3 == 2.5





# ---- order-block event dissent -----------------------------------

def test_make_order_block_event_dissent_absent():
    n = 20
    o, c = np.full(n, 3700.0), np.full(n, 3700.5)
    h, lo = np.full(n, 3702.0), np.full(n, 3698.0)
    o[8], c[8] = 3701.0, 3699.0
    br = np.zeros(n)
    br[9] = 5.0
    cfg = ReaderConfig()
    honest = StructureEvent(9, "BOS", 1, 3701.0)
    assert R._make_order_block(
        honest, 9, o, h, lo, c, br, cfg) is not None
    # Event from another bar / a foreign-scale or junk level is
    # not this break: no OB minted from its leg.
    for ev in (StructureEvent(0, "BOS", 1, 3701.0),
               StructureEvent(9, "BOS", 1, 99999.0),
               StructureEvent(9, "BOS", 1, float("nan")),
               StructureEvent(9, "BOS", 1, True)):
        assert R._make_order_block(
            ev, 9, o, h, lo, c, br, cfg) is None, ev


# ---- daily snapshots: open geometry + clock dissent --------------

def test_daily_open_geometry_and_clock_dissent():
    df = _frame(24 * 30)
    days = pd.DatetimeIndex(df.index.date).tz_localize("UTC")
    cfg = ReaderConfig()
    assert R._daily_snapshots(df, days, cfg)
    # Open outside every bar's [low, high]: corrupt days mint
    # no daily bias/swings.
    bad = df.copy()
    bad["open"] = bad["high"] + 100.0
    snaps = R._daily_snapshots(bad, days, cfg)
    assert all(v[0] == 0 and v[2] is None and v[3] is None
               for v in snaps.values())
    # Day keys from a foreign clock (2030) over 2026 bars.
    foreign = pd.date_range("2030-01-01", periods=len(df),
                            freq="h", tz="UTC").normalize()
    assert R._daily_snapshots(df, foreign, cfg) == {}


# ---- indicators: partial geometry + huge Decimal -----------------

def test_body_ratio_partial_geometry_absent():
    atr = pd.Series([1.0])
    for cols in ({"open": [3700.0], "close": [3710.0],
                  "high": [3701.0]},
                 {"open": [3700.0], "close": [3690.0],
                  "low": [3699.0]},
                 {"open": [3710.0], "close": [3700.0],
                  "high": [3701.0]}):
        out = I.body_ratio(pd.DataFrame(cols), atr)
        assert np.isnan(out).all(), cols
    ok = pd.DataFrame({"open": [3700.0], "close": [3701.0],
                       "high": [3702.0]})
    assert I.body_ratio(ok, atr)[0] == 1.0


def test_huge_decimal_dress_absent():
    assert _canon_int(Decimal("1e100000")) is None
    assert _canon_int(Decimal(14)) == 14
    assert I._period(Decimal("1e100000"), 14) == 14
    assert I._period(Decimal(14), 7) == 14
    assert np.isnan(I._price_value(Decimal("1e100000")))
    assert I._price_value(Decimal(37005) / 10) == 3700.5
    cfg = ReaderConfig(fractal_n=Decimal("1e100000")).sanitized()
    assert cfg.fractal_n == ReaderConfig().fractal_n


# ---- composed honest + CoW read-only pin --------------------------

def test_cow_readonly_composed_honest():
    with pd.option_context("mode.copy_on_write", True):
        df = _frame(240)
        arr = df["close"].to_numpy()
        arr.setflags(write=False)
        states = R.read(df)
        assert len(states) == 240
        assert np.isfinite(I.atr(df).iloc[-1])
        assert np.isfinite(I.true_range(df).iloc[-1])
        assert states[-1].close == df["close"].iloc[-1]
