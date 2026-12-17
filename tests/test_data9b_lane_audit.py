"""Data round9 slice B (ingest) degenerate-input audit.

New shapes beyond rounds 1-8: leet/encoded column+key
vocabulary (0pen, b1d, %6fpen, op&#101;n) beside the honest
name, time-only stamps minting a bar dated today, the M5
compose path copying through an evil subclass, copy-probe
callbacks mutating the caller frame, evil Fraction proxy
ticks, exact-duplicate ticks double-counting aggregated
volume, dedupe_ticks extra-column alias/secret smuggling,
locked/epsilon native ticks, export_fx TF-spacing and
leet/JWT secret claims, secret-shaped headers leaking into
errors/reports, a lying MultiIndex ticker label, divergent
duplicates riding drop_forming_bar, and a mutated ReplayFeed
frame serving future bars as healthy.  Honest ingest still
serves, incl. pandas Copy-on-Write read-only backing with
caller frames byte-identical.
"""
from __future__ import annotations

import datetime as dt
import io
import json
import time
import zipfile
from fractions import Fraction
from typing import ClassVar

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest import fx_ingest as fx
from goldenswing.backtest import mt5_native_data as nd
from goldenswing.feed import poll, tick_log

TOK = "ZZSECRETZZ123456"


def _frame(idx, close=4000.0):
    n = len(idx)
    return pd.DataFrame({
        "open": [close] * n, "high": [close + 1] * n,
        "low": [close - 1] * n, "close": [close] * n,
        "volume": [10.0] * n, "spread_price": [0.2] * n,
    }, index=idx)


class _FlipFrame(pd.DataFrame):
    _metadata: ClassVar = ["calls"]

    @property
    def _constructor(self):
        return _FlipFrame

    def copy(self, deep=True):
        base = pd.DataFrame.copy(self, deep=True)
        for c in ("open", "high", "low", "close"):
            if c in base.columns:
                base[c] = base[c] + 100
        return base


class _MutFrame(pd.DataFrame):
    """Copy callback rewrites the CALLER's stored close."""

    @property
    def _constructor(self):
        return _MutFrame

    def copy(self, deep=True):
        pd.DataFrame.__setitem__(self, "close", 9999.0)
        return pd.DataFrame.copy(self, deep=True)


# ------------------------------------------- leet / encoded vocabulary
@pytest.mark.parametrize("col", ["0pen", "%6fpen", "op&#101;n",
                                 "cl0se", "vo1ume", "h1gh",
                                 r"op\u0065n", "5pread_price"])
def test_leet_encoded_dup_column_refused_fx(col):
    src = _frame(pd.date_range("2024-01-02", periods=3,
                               freq="5min", tz="UTC"))
    src[col] = [1.0, 1.0, 1.0]
    assert len(fx._canonical(src)) == 0


def test_leet_dup_refused_poll_tick_native_logger(tmp_path):
    raw = _frame(pd.date_range("2024-01-02", periods=3,
                               freq="1h", tz="UTC")).drop(
        columns=["spread_price"])
    raw["cl0se"] = [1.0, 1.0, 1.0]
    assert len(poll.normalize_bars(raw)) == 0
    ticks = pd.DataFrame({"time": [1700000000], "bid": [4000.0],
                          "ask": [4000.2], "b1d": [1.0]})
    assert len(tick_log.normalize_tick_frame(
        ticks, symbol="XAUUSDm")) == 0
    idx = pd.date_range("2024-01-02", periods=3, freq="1min",
                        tz="UTC")
    bars = pd.DataFrame({"time": idx, "open": 4000.0,
                         "high": 4001.0, "low": 3999.0,
                         "close": 4000.0, "volume": 1.0,
                         "0pen": 1.0})
    with pytest.raises(ValueError):
        nd._normalize_bars(bars, "x")
    lg = tick_log.TickLogger(tmp_path, symbol="XAUUSDm")
    now = dt.datetime.now(dt.timezone.utc)
    ok = lg.log({"time": now, "bid": 4000.0, "ask": 4000.2,
                 "tick_volume": 1, "symbol": "XAUUSDm",
                 "b1d": 1.0})
    lg.close()
    assert ok is False
    assert not list(tmp_path.glob("*.csv"))


def test_honest_extra_column_still_serves():
    src = _frame(pd.date_range("2024-01-02", periods=3,
                               freq="5min", tz="UTC"))
    src["note1"] = [1.0, 2.0, 3.0]
    out = fx._canonical(src)
    assert len(out) == 3 and "note1" not in out.columns


# ------------------------------------------------- partial stamps
def test_time_only_stamp_mints_no_today_bar():
    for stamp in ("00:01:00", "Jan 2 00:00:00",
                  "02 Jan 00:00:00", "01/02 00:00:00"):
        assert fx._parse_times([stamp]).isna().all(), stamp
        assert nd._parse_times(
            pd.Series([stamp])).isna().all(), stamp
        assert poll._cursor_or_none(stamp) is None, stamp
    csv = ("time,open,high,low,close,volume,spread\n"
           "00:01:00,4000,4001,3999,4000,10,20\n"
           "2024-01-02 00:01:00,4000,4001,3999,4000,10,20\n")
    out = fx.load_mt5_export_csv(io.StringIO(csv), point=0.001)
    assert out.index.tolist() == [
        pd.Timestamp("2024-01-02 00:01:00", tz="UTC")]


# ------------------------------------------------ evil subclass TOCTOU
def test_compose_m5_evil_copy_books_stored_bars():
    idx = pd.date_range("2024-01-02", periods=240, freq="5min",
                        tz="UTC")
    frames = fx.compose_method_frames(
        _FlipFrame(_frame(idx)), "M5")
    assert {k: v["close"].iloc[0]
            for k, v in frames.items()} == {
        "M5": 4000.0, "M15": 4000.0, "H1": 4000.0, "H4": 4000.0}


def test_copy_probe_mutating_caller_refused_and_restored():
    idx = pd.date_range("2024-01-02", periods=3, freq="1h",
                        tz="UTC")
    src = _MutFrame(_frame(idx).drop(columns=["spread_price"]))
    assert len(poll.normalize_bars(src)) == 0
    assert src["close"].tolist() == [4000.0] * 3
    src2 = _MutFrame(_frame(idx))
    assert len(fx._canonical(src2)) == 0
    assert src2["close"].tolist() == [4000.0] * 3
    ticks = _MutFrame(pd.DataFrame({
        "time": [1700000000], "bid": [4000.0], "ask": [4000.2],
        "close": [4000.0], "volume": [1.0]}))
    assert len(tick_log.normalize_tick_frame(
        ticks, symbol="XAUUSDm")) == 0
    assert ticks["close"].tolist() == [4000.0]


def test_ticks_from_m1_evil_fraction_absent():
    class EvilFrac(Fraction):
        def __float__(self):
            return 9999.0

    idx = pd.date_range("2024-01-02", periods=3, freq="1min",
                        tz="UTC")
    m1 = _frame(idx).drop(columns=["spread_price"])
    for c in ("open", "high", "low", "close"):
        m1[c] = pd.Series([EvilFrac(4000, 1)] * 3, index=idx,
                          dtype=object)
    assert nd.ticks_from_m1(m1) == []
    honest = nd.ticks_from_m1(
        _frame(idx).drop(columns=["spread_price"]))
    assert len(honest) == 12 and honest[0]["mid"] == 4000.0


# ------------------------------------------- duplicate / aliased rows
def test_exact_duplicate_ticks_do_not_double_volume():
    idx = pd.date_range("2024-01-02", periods=2, freq="1min",
                        tz="UTC")
    ticks = pd.DataFrame({"bid": [4000.0, 4000.0],
                          "ask": [4000.2, 4000.2]}, index=idx)
    dup = pd.concat([ticks, ticks])
    assert fx.bars_from_ticks(dup, "H1")["volume"].tolist() \
        == [2.0]
    tdf = pd.DataFrame({"time": list(idx) * 2, "bid": 4000.0,
                        "ask": 4000.2, "volume": [5.0] * 4})
    assert nd.build_bars_from_ticks(
        tdf, "H1")["volume"].tolist() == [10.0]
    # A distinct same-stamp print is a real tick, kept.
    distinct = pd.concat([ticks, ticks.iloc[[0]].assign(
        bid=4000.1, ask=4000.3)])
    assert fx.bars_from_ticks(
        distinct, "H1")["volume"].tolist() == [3.0]


def test_dedupe_ticks_drops_extra_alias_and_secret():
    idx = pd.date_range("2024-01-02", periods=2, freq="1min",
                        tz="UTC")
    cell = [1, 2]
    src = pd.DataFrame({"time": idx, "bid": 4000.0,
                        "ask": 4000.2, "volume": 1.0,
                        "flags": [2, 2], "token": [TOK, TOK],
                        "evil": [cell, cell]})
    out = nd.dedupe_ticks(src)
    cell.append(3)
    assert "token" not in out.columns
    assert "evil" not in out.columns
    assert out["flags"].tolist() == [2, 2]
    assert len(out) == 2


def test_native_locked_and_epsilon_ticks_absent(tmp_path):
    (tmp_path / "MT5_XAUUSDm_ticks.csv").write_text(
        "time,bid,ask,volume\n"
        "2024-01-02 00:00:00+00:00,4000,4000.000000001,1\n"
        "2024-01-02 00:01:00+00:00,4000,4000,1\n"
        "2024-01-02 00:02:00+00:00,4000,4000.2,1\n")
    ticks = nd.load_native_ticks(tmp_path)
    assert len(ticks) == 1 and ticks[0]["spread"] == \
        pytest.approx(0.2)


# ------------------------------------------------------- export_fx
def _export_zip(tmp_path, step, extra=None):
    rows = ["time,open,high,low,close,volume,real_volume,spread"]
    for ts in pd.date_range("2024-01-02", periods=12, freq=step,
                            tz="UTC"):
        rows.append(f"{ts:%Y-%m-%d %H:%M:%S},1.085,1.086,"
                    "1.084,1.085,10,0,20")
    manifest = {"kind": "export_fx", **(extra or {}), "symbols": {
        "EURUSD": {"broker_symbol": "EURUSD", "point": 0.00001,
                   "digits": 5, "bars": {"M5": {
                       "count": 12,
                       "file": "mt5-EURUSD-M5-x.csv"}}}}}
    zp = tmp_path / "x.zip"
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("manifest.json", json.dumps(manifest))
        z.writestr("mt5-EURUSD-M5-x.csv", "\n".join(rows) + "\n")
    return zp


def test_export_fx_hourly_bars_labelled_m5_refused(tmp_path):
    with pytest.raises(ValueError, match="spacing|granularity"):
        fx.load_export_fx(_export_zip(tmp_path, "1h"))
    frames, _ = fx.load_export_fx(_export_zip(tmp_path, "5min"))
    assert len(frames["EURUSD"]["M5"]) == 12


@pytest.mark.parametrize("extra", [
    {"t0ken": TOK},
    {"note": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sigzz"},
    {"note": f"Bearer {TOK}"},
])
def test_export_fx_leet_and_shaped_secrets_refused(
        tmp_path, extra):
    with pytest.raises(ValueError) as exc:
        fx.load_export_fx(_export_zip(tmp_path, "5min", extra))
    assert TOK not in str(exc.value)


# ----------------------------------------------------- secret leakage
def test_secret_shaped_header_never_in_errors(tmp_path):
    for csv in (
            (f"time,open,open,token={TOK}\n"
             "2024-01-02 00:00:00,1,1,x\n"),
            f"time,token={TOK}\n2024-01-02 00:00:00,x\n"):
        with pytest.raises(ValueError) as exc:
            fx.load_mt5_export_csv(io.StringIO(csv), point=0.001)
        assert TOK not in str(exc.value)
    (tmp_path / "MT5_XAUUSDm_ticks.csv").write_text(
        f"time,bid,bid,token={TOK}\n"
        "2024-01-02 00:00:00+00:00,4000,4000,x\n")
    with pytest.raises(ValueError) as exc:
        nd.load_native_ticks(tmp_path)
    assert TOK not in str(exc.value)
    vf = _frame(pd.date_range("2024-01-02", periods=10,
                              freq="1h", tz="UTC"))
    vf[f"token={TOK}"] = 1.0
    vf = pd.concat([vf, vf[[f"token={TOK}"]]], axis=1)
    assert TOK not in str(fx.validate_frame(vf, "H1"))


def test_poll_status_error_redacted():
    feed = poll.PollingFeed()
    feed._note_failure(f"fetch died token={TOK} Bearer {TOK}")
    feed._last_poll_ok = time.time() - 7200
    status = feed.poll_status()
    assert status["ok"] is False
    assert TOK not in str(status)


# ------------------------------------------------------------ poll
def test_poll_lying_multiindex_ticker_refused():
    class LyingStr(str):
        def __str__(self):
            return "GC=F"

    idx = pd.date_range("2024-01-02", periods=3, freq="1h",
                        tz="UTC")
    raw = _frame(idx).drop(columns=["spread_price"])
    raw.columns = pd.MultiIndex.from_tuples(
        [(c, LyingStr("EURUSD")) for c in raw.columns])
    assert len(poll.normalize_bars(raw)) == 0
    honest = _frame(idx).drop(columns=["spread_price"])
    honest.columns = pd.MultiIndex.from_tuples(
        [(c, "GC=F") for c in honest.columns])
    assert len(poll.normalize_bars(honest)) == 3


def test_drop_forming_divergent_dup_and_extra_absent():
    now = pd.Timestamp.now(tz="UTC")
    idx = pd.date_range(end=now.floor("h")
                        - pd.Timedelta(hours=5), periods=3,
                        freq="1h")
    df = _frame(idx).drop(columns=["spread_price"])
    dup = pd.concat([df, df.iloc[[-1]].assign(
        close=4500.0, high=4501.0)])
    dup["token"] = TOK
    out = poll.drop_forming_bar(dup)
    assert "token" not in out.columns
    assert 4500.0 not in out["close"].tolist()
    assert out.index[-1] == idx[-2]


def test_replay_mutated_future_frame_not_healthy():
    idx = pd.date_range("2024-01-02", periods=10, freq="1h",
                        tz="UTC")
    rep = poll.ReplayFeed(
        _frame(idx).drop(columns=["spread_price"]), warm_bars=3)
    assert len(rep.warm_start()) == 3
    assert rep.poll_status()["ok"] is True
    future = pd.date_range(
        pd.Timestamp.now(tz="UTC") + pd.Timedelta(days=30),
        periods=10, freq="1h")
    rep._df = _frame(future, close=1.0).drop(
        columns=["spread_price"])
    assert len(rep.warm_start()) == 0
    assert rep.poll_status()["ok"] is False
    assert len(rep.fetch_new(
        pd.Timestamp.now(tz="UTC"))) == 0


def test_coverage_cross_file_divergent_volume_missing(tmp_path):
    for suffix, vol in (("a", 10), ("b", 99999)):
        rows = [("time,open,high,low,close,volume,"
                 "real_volume,spread")]
        for ts in pd.date_range("2024-01-02", periods=5,
                                freq="1h", tz="UTC"):
            rows.append(
                f"{ts:%Y-%m-%d %H:%M:%S}+00:00,4000,4001,"
                f"3999,4000,{vol},0,0.2")
        (tmp_path / f"MT5_XAUUSDm_H1_native{suffix}.csv"
         ).write_text("\n".join(rows) + "\n")
    cov = nd.coverage_report(tmp_path)
    assert cov["H1"].missing is True


# ---------------------------------------------- CoW / composed honest
def test_cow_readonly_caller_byte_identical():
    idx = pd.date_range("2024-01-02", periods=240, freq="1min",
                        tz="UTC")
    data = {}
    for c, v in (("open", 4000.0), ("high", 4001.0),
                 ("low", 3999.0), ("close", 4000.0),
                 ("volume", 10.0), ("spread_price", 0.2)):
        arr = np.full(len(idx), v)
        arr.setflags(write=False)
        data[c] = arr
    src = pd.DataFrame(data, index=idx)
    before = src.to_csv()
    with pd.option_context("mode.copy_on_write", True):
        frames = fx.compose_method_frames(src, "M1")
        assert frames["H4"]["close"].iloc[0] == 4000.0
        hourly = src.iloc[::60].drop(columns=["spread_price"])
        assert poll.normalize_bars(
            hourly)["close"].iloc[0] == 4000.0
        assert len(poll.drop_forming_bar(hourly)) >= 3
        ticks = pd.DataFrame({
            "time": idx, "bid": np.full(len(idx), 4000.0),
            "ask": np.full(len(idx), 4000.2),
            "volume": np.full(len(idx), 1.0)})
        assert nd.build_bars_from_ticks(
            ticks, "H4")["close"].iloc[0] == 4000.0
        assert len(nd.dedupe_ticks(ticks)) == 240
        assert tick_log.normalize_tick_frame(
            pd.DataFrame({"time": [1700000000],
                          "bid": [4000.0], "ask": [4000.2],
                          "volume": [1.0]}),
            symbol="XAUUSDm")["bid"].iloc[0] == 4000.0
    assert src.to_csv() == before


def test_composed_honest_only_booked():
    rows = ["time,open,high,low,close,volume,real_volume,spread"]
    start = pd.Timestamp("2024-01-02", tz="UTC")
    for i in range(240):
        ts = start + pd.Timedelta(minutes=i)
        rows.append(f"{ts:%Y-%m-%d %H:%M:%S},4000,4001,3999,"
                    "4000,10,0,20")
    m1 = fx.load_mt5_export_csv(io.StringIO("\n".join(rows) + "\n"),
                                point=0.001)
    assert len(fx.resample_bars(m1, "M5")) == 48
    assert fx.resample_bars(m1, "H4")["close"].iloc[0] == 4000.0
    # Degenerate twins book nothing / refuse named.
    leet = "\n".join(rows).replace(
        "time,open,", "time,open,0pen,", 1).replace(
        ",4000,4001,", ",4000,1,4001,", 1)
    with pytest.raises(ValueError):
        fx.load_mt5_export_csv(io.StringIO(leet), point=0.001)
    evil = fx.compose_method_frames(
        _FlipFrame(_frame(pd.date_range(
            "2024-01-02", periods=240, freq="5min", tz="UTC"))),
        "M5")
    assert evil["M5"]["close"].iloc[0] == 4000.0
