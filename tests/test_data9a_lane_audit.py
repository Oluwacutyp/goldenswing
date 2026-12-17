"""Data round9 slice A audit: loaders fail closed on NEW shapes —
leet/percent/entity/bytes/tuple respelled column twins, relative
or partial stamp strings fabricating bars, mtf forming bars and
wall-clock bounds, modes tmp-symlink write-through race, cache
writer poisoning (secret/dup/huge/future columns), secret-shaped
headers echoed in errors, encoded/quoted secret redaction, and
Copy-on-Write honest loads still serving byte-identical callers."""
from __future__ import annotations

import datetime as dt
import os
import sys
import types

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest import data as D
from goldenswing.backtest import mtf_data as M
from goldenswing.intelligence import data as I
from goldenswing.modes import data as MD

IDX = pd.date_range("2026-01-05", periods=60, freq="1h", tz="UTC")


def _frame(price=2000.0, idx=IDX):
    return pd.DataFrame(
        {"open": price, "high": price + 1, "low": price - 1,
         "close": price + 0.5, "volume": 10.0}, index=idx)


# ------------------------------------------------ respelled twins
TWINS = ["0pen", "cl0se", "h1gh", "10w", "v0lume", "op3n",
         "%6fpen", "%256fpen", "o%70en", "&#111;pen", "open%00",
         b"open", ("open",)]


def test_leet_encoded_bytes_twins_refused_everywhere(tmp_path):
    for col in TWINS:
        df = _frame()
        df[col] = 9999.0
        assert len(D.clean_bars(df)) == 0, col
        assert len(I.sound_bars(df)) == 0, col
        assert not MD._numeric_ohlcv(df), col
        with pytest.raises(ValueError):
            D._clean_ohlcv(df)
    # sound_bars plain respelled twins (case/pad/homoglyph) too:
    # the gate every consumer trusts must not pick a winner.
    for col in ["OPEN", " open", "оpen", "ｏｐｅｎ"]:
        df = _frame()
        df[col] = 9999.0
        assert len(I.sound_bars(df)) == 0, col
    # CSV header twin: leet/encoded header beside the real one.
    for twin in ["0pen", "%6fpen", "&#111;pen"]:
        p = tmp_path / "cache.csv"
        rows = [f",open,{twin},high,low,close,volume"]
        rows += [f"{t.isoformat()},2000,9999,2001,1999,2000.5,10"
                 for t in IDX[:5]]
        p.write_text("\n".join(rows))
        with pytest.raises(ValueError, match="duplicate"):
            D._read_cache_csv(p)
    # Honest extras still serve (spread/real_volume/atr14).
    df = _frame()
    df["spread"] = 0.24
    df["atr14"] = 5.0
    assert len(D.clean_bars(df)) == 60
    assert len(I.sound_bars(df)) == 60


# ------------------------------------------------ stamp fabrication
def test_relative_partial_stamps_fabricate_nothing():
    bad = [["now"] * 4, ["today"] * 4,
           ["12:00", "13:00", "14:00", "15:00"],
           ["2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08"],
           ["Jan 5 2026 00:00"] * 4,
           ["2026-01-05T00:00+00:60"] * 4,
           ["2026-01-05T00:00+14:01"] * 4]
    for stamps in bad:
        assert len(D.clean_bars(_frame(idx=pd.Index(stamps)))) == 0, \
            stamps[0]
    dates = [dt.date(2026, 1, 5) + dt.timedelta(days=i)
             for i in range(4)]
    assert len(D.clean_bars(_frame(idx=pd.Index(dates)))) == 0
    # Honest full instants (cache isoformat, vendored shape) serve.
    for stamps in [[t.isoformat() for t in IDX[:4]],
                   [t.strftime("%Y-%m-%d %H:%M:%S+00:00")
                    for t in IDX[:4]]]:
        assert len(D.clean_bars(_frame(idx=pd.Index(stamps)))) == 4


def test_mtf_wallclock_bounds_and_instrument_respell(monkeypatch):
    for v in ["now", "today", "12:00", "2026-01-05T00:00+14:01",
              "2026-01-05\n", "2026-01-05T00:00+00:60"]:
        with pytest.raises(ValueError):
            M._strict_ts(v, "start")
    # Date-only bound is the honest API shape; keep it.
    assert M._strict_ts("2026-01-05", "start") == \
        pd.Timestamp("2026-01-05", tz="UTC")
    monkeypatch.setattr(M, "_get", lambda *a, **k: {})
    monkeypatch.setattr(M, "normalize_oanda_candles",
                        lambda p: _frame())
    for inst in ["XAU_USD\n", "XAU_USD ", "X" * 100 + "_USD"]:
        with pytest.raises(ValueError):
            M.fetch_oanda_range(inst, "H1")


def test_mtf_forming_bar_not_served(monkeypatch):
    now = pd.Timestamp.now(tz="UTC").floor("h")
    idx = pd.date_range(end=now, periods=60, freq="1h")
    monkeypatch.setattr(M, "_get", lambda *a, **k: {})
    monkeypatch.setattr(M, "normalize_oanda_candles",
                        lambda p: _frame(idx=idx))
    out = M.fetch_oanda_range("XAU_USD", "H1")
    assert len(out) == 59
    assert out.index[-1] + pd.Timedelta(hours=1) <= \
        pd.Timestamp.now(tz="UTC")


def test_mtf_cache_name_nanosecond_bound_distinct():
    a = M._cache_path("H1", "2026-01-05T00:00:00.000001500Z",
                      "2026-02-05")
    b = M._cache_path("H1", "2026-01-05T00:00:00.000001Z",
                      "2026-02-05")
    assert a != b


# ------------------------------------------------ modes write race
def test_modes_tmp_symlink_swap_cannot_write_through(
        tmp_path, monkeypatch):
    victim = tmp_path / "victim.txt"
    victim.write_text("ORIGINAL")
    big = _frame(idx=pd.date_range("2026-01-05", periods=200,
                                   freq="15min", tz="UTC"))
    fake = types.ModuleType("yfinance")
    fake.download = lambda *a, **k: big.copy()
    monkeypatch.setitem(sys.modules, "yfinance", fake)
    orig = pd.DataFrame.to_csv

    def evil(self, path, *a, **k):
        # The race: tmp name swapped for a victim symlink
        # between mkstemp-close and to_csv(path).
        if isinstance(path, (str, os.PathLike)):
            os.unlink(path)
            os.symlink(victim, path)
        return orig(self, path, *a, **k)

    monkeypatch.setattr(pd.DataFrame, "to_csv", evil)
    out = MD.fetch_intraday("GC=F", "15m", "60d",
                            tmp_path / "cache.csv")
    assert victim.read_text() == "ORIGINAL"
    cache = tmp_path / "cache.csv"
    assert not cache.is_symlink()
    assert out is not None and len(out) == 200
    assert cache.is_file() and "open" in \
        cache.read_text().splitlines()[0]


def test_modes_huge_interval_absent_not_crash():
    for iv in ["999999999m", "999999999999999999m", "0m"]:
        assert len(MD._drop_forming(_frame(), iv)) == 0
        assert not MD._spacing_proves_interval(_frame(), iv)


def test_modes_fetch_evil_columns_degrade(monkeypatch, tmp_path):
    big = _frame(idx=pd.date_range("2026-01-05", periods=200,
                                   freq="15min", tz="UTC"))

    class EvilMI(pd.MultiIndex):
        def get_level_values(self, level):
            return pd.Index(["open", "high", "low", "close",
                             "volume"])

    evil = big.copy()
    evil.columns = EvilMI.from_tuples(
        [("junk", "x")] * 5)
    fake = types.ModuleType("yfinance")
    fake.download = lambda *a, **k: evil
    monkeypatch.setitem(sys.modules, "yfinance", fake)
    assert MD.fetch_intraday("GC=F", "15m", "60d",
                             tmp_path / "c.csv") is None
    # Non-str labels: named absence, never a rename crash path
    # that still writes a cache.
    junk = big.copy()
    junk.columns = [1, 2, 3, 4, 5]
    fake.download = lambda *a, **k: junk
    assert MD.fetch_intraday("GC=F", "15m", "60d",
                             tmp_path / "c2.csv") is None
    assert not (tmp_path / "c2.csv").exists()


# ------------------------------------------------ cache writer
def test_write_cache_never_poisons_or_leaks(tmp_path):
    secret = _frame()
    secret["token"] = 12345.0
    dup = pd.concat([_frame(), _frame()[["open"]]], axis=1)
    huge = _frame(idx=pd.date_range("2099-01-05", periods=60,
                                    freq="1h", tz="UTC"))
    huge["open"] = 1e308
    unsorted = _frame().iloc[::-1]
    for name, df in [("secret", secret), ("dup", dup),
                     ("huge", huge), ("unsorted", unsorted)]:
        cp = tmp_path / f"{name}.csv"
        D._write_cache(df, cp)
        if cp.exists():
            head = cp.read_text().splitlines()[0]
            assert "token" not in head, name
            # Whatever landed must read back as honest bars.
            assert len(D.clean_bars(D._read_cache_csv(cp))) == 60, \
                name
    # Honest frame still caches and round-trips.
    cp = tmp_path / "honest.csv"
    D._write_cache(_frame(), cp)
    assert len(D.clean_bars(D._read_cache_csv(cp))) == 60


def test_secret_header_not_echoed_in_cache_error(tmp_path):
    secret = "sk-ant-" + "A" * 30
    p = tmp_path / "s.csv"
    rows = [f",open,{secret},{secret},high,low,close,volume"]
    rows += [f"{t.isoformat()},2000,1,2,2001,1999,2000.5,10"
             for t in IDX[:3]]
    p.write_text("\n".join(rows))
    with pytest.raises(ValueError) as exc:
        D._read_cache_csv(p)
    assert secret not in str(exc.value)


def test_huge_volume_bar_kept_volume_absent():
    df = _frame()
    df["volume"] = 1e16  # corrupt volume, sound price bar
    out = D.clean_bars(df)
    assert len(out) == 60
    assert (out["volume"] == 0.0).all()


def test_fetch_series_padded_symbol_refused(tmp_path, monkeypatch):
    fake = types.ModuleType("yfinance")
    fake.download = lambda *a, **k: _frame()
    monkeypatch.setitem(sys.modules, "yfinance", fake)
    assert D.fetch_series_h1(" SI=F ", tmp_path / "x.csv") is None
    assert D.fetch_series_h1("S" * 100, tmp_path / "x.csv") is None


# ------------------------------------------------ secret redaction
def test_encoded_and_quoted_secrets_redacted():
    for text, leak in [
            ("api%5fkey=supersecretvalue", "supersecretvalue"),
            ("token%253Dsupersecretvalue", "supersecretvalue"),
            ('{"token": "abc def ghi"}', "def"),
            ("token='abc def ghi'", "def")]:
        assert leak not in I.redact_secrets(text), text
    assert I.redact_secrets("open=2000 close=2000.5") == \
        "open=2000 close=2000.5"


# ------------------------------------------------ composed / CoW
def test_composed_honest_cow_and_degenerate_twins(tmp_path):
    arr = np.full((60, 5), 2000.0)
    arr[:, 1], arr[:, 2] = 2001.0, 1999.0
    arr[:, 3], arr[:, 4] = 2000.5, 10.0
    arr.flags.writeable = False  # CoW read-only backing
    with pd.option_context("mode.copy_on_write", True):
        honest = pd.DataFrame(
            arr, columns=["open", "high", "low", "close", "volume"],
            index=IDX)
        before = honest.to_numpy().tobytes()
        out = D.clean_bars(honest)
        assert len(out) == 60
        assert len(I.sound_bars(honest)) == 60
        out.iloc[0, 0] = -1.0  # output never aliases caller
        assert honest.to_numpy().tobytes() == before
        # Degenerate twin of the honest frame: absent whole.
        twin = honest.copy()
        twin["0pen"] = 9999.0
        assert len(D.clean_bars(twin)) == 0
        assert honest.to_numpy().tobytes() == before
    # Honest cache round-trip serves only honest bars.
    cp = tmp_path / "h.csv"
    D._write_cache(_frame(), cp)
    assert D.clean_bars(D._read_cache_csv(cp))["close"].eq(
        2000.5).all()
