"""Data round8 slice B (ingest) degenerate-input audit.

Ingest must fail closed: claimed/forged bars and ticks are never
booked as proven.  New shapes hunted this round: evil DataFrame /
dict / numeric subclasses flipping values mid-ingest, aliasing and
extra-column smuggling, pandas Copy-on-Write + read-only backing,
CSV single-read integrity (NUL, size bound, flipping streams),
date-only/partial stamps minting midnight bars, forming-bar
lookahead in resample/tick aggregation, respelled tick/poll
columns beyond strip/case, tick-log inode/directory swaps under
an open handle, fabricated tick volume, and poll warm-start
empty-fetch freshness.
"""
from __future__ import annotations

import datetime as dt
import io
import os
from fractions import Fraction
from typing import ClassVar

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest import fx_ingest as fx
from goldenswing.backtest import mt5_native_data as nd
from goldenswing.feed import poll, tick_log


def _frame(idx, close=4000.0):
    n = len(idx)
    return pd.DataFrame({
        "open": [close] * n, "high": [close + 1] * n,
        "low": [close - 1] * n, "close": [close] * n,
        "volume": [10.0] * n, "spread_price": [0.2] * n,
    }, index=idx)


class _FlipFrame(pd.DataFrame):
    """Copy flips every price +100: booked bars must be the
    STORED bars, never a copy-callback fabrication."""

    _metadata: ClassVar = ["calls"]

    @property
    def _constructor(self):
        return _FlipFrame

    def copy(self, deep=True):
        base = pd.DataFrame.copy(self, deep=deep)
        base = pd.DataFrame.copy(base, deep=True)
        for c in ("open", "high", "low", "close"):
            if c in base.columns:
                base[c] = base[c] + 100
        return base


# ------------------------------------------------------- evil frames
def test_evil_dataframe_subclass_books_stored_bars_fx():
    idx = pd.date_range("2024-01-02", periods=240, freq="1min",
                        tz="UTC")
    src = _FlipFrame(_frame(idx))
    frames = fx.compose_method_frames(src, "M1")
    assert {k: v["close"].iloc[0] for k, v in frames.items()} == {
        "M5": 4000.0, "M15": 4000.0, "H1": 4000.0, "H4": 4000.0}


def test_evil_dataframe_subclass_books_stored_bars_nd_and_poll():
    idx = pd.date_range("2024-01-02", periods=20, freq="1min",
                        tz="UTC")
    ticks = _FlipFrame(pd.DataFrame({
        "time": idx, "bid": [4000.0] * 20, "ask": [4000.2] * 20,
        "volume": [1.0] * 20}))
    # bid/ask are not OHLC names the flip touches; use OHLC path:
    bars = nd._normalize_bars(_FlipFrame(pd.DataFrame({
        "time": idx, "open": [4000.0] * 20, "high": [4001.0] * 20,
        "low": [3999.0] * 20, "close": [4000.0] * 20,
        "volume": [1.0] * 20, "spread": [0.2] * 20})), "x")
    assert bars["close"].iloc[0] == 4000.0
    assert len(ticks) == 20
    raw = _FlipFrame(_frame(
        pd.date_range("2024-01-02", periods=5, freq="1h", tz="UTC")
    ).drop(columns=["spread_price"]))
    out = poll.normalize_bars(raw)
    assert out["close"].iloc[0] == 4000.0
    dropped = poll.drop_forming_bar(raw)
    assert len(dropped) == 0 or dropped["close"].iloc[0] == 4000.0


def test_evil_index_subclass_asi8_lie_not_booked():
    class EvilIdx(pd.DatetimeIndex):
        @property
        def asi8(self):
            return np.array([0] * len(self))

    idx = EvilIdx(pd.date_range("2024-01-02", periods=10,
                                freq="5min", tz="UTC"))
    out = fx.resample_bars(_frame(idx), "M15")
    assert len(out) == 4
    assert out.index[0] == pd.Timestamp("2024-01-02", tz="UTC")


# ------------------------------------------------------------ aliasing
def test_canonical_drops_extra_columns_and_cleans_source_bars():
    idx = pd.date_range("2024-01-02", periods=3, freq="5min",
                        tz="UTC")
    src = _frame(idx)
    src["evil"] = [[1, 2]] * 3
    src["source_bars"] = [True, "x", 9999]
    out = fx._canonical(src)
    assert "evil" not in out.columns
    assert out["source_bars"].isna().all()
    src.iloc[0, 0] = 1.0
    assert out["open"].iloc[0] == 4000.0


def test_dedupe_ticks_empty_is_not_source_alias():
    empty = pd.DataFrame(columns=["time", "bid", "ask"])
    out = nd.dedupe_ticks(empty)
    assert out is not empty
    empty["bid"] = [1.0]
    assert len(out) == 0


def test_composed_rehearsal_csv_resample_mutate_source():
    rows = ["time,open,high,low,close,volume,real_volume,spread"]
    start = pd.Timestamp("2024-01-02", tz="UTC")
    for i in range(240):
        ts = start + pd.Timedelta(minutes=i)
        rows.append(f"{ts:%Y-%m-%d %H:%M:%S},4000,4001,3999,"
                    "4000,10,0,20")
    m1 = fx.load_mt5_export_csv(io.StringIO("\n".join(rows) + "\n"),
                                point=0.001)
    assert len(m1) == 240
    m5 = fx.resample_bars(m1, "M5")
    h4 = fx.resample_bars(m1, "H4")
    assert len(m5) == 48 and len(h4) == 1
    assert h4["source_bars"].iloc[0] == 240
    m1.iloc[:, :] = 1.0
    assert m5["close"].iloc[0] == 4000.0
    assert h4["close"].iloc[0] == 4000.0


# ------------------------------------------------- CoW / read-only
def test_copy_on_write_readonly_backing_honest_ingest():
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
    with pd.option_context("mode.copy_on_write", True):
        frames = fx.compose_method_frames(src, "M1")
        assert frames["H4"]["close"].iloc[0] == 4000.0
        raw = src.iloc[::60].drop(columns=["spread_price"])
        assert poll.normalize_bars(raw)["close"].iloc[0] == 4000.0
        ticks = pd.DataFrame({
            "time": idx, "bid": np.full(len(idx), 4000.0),
            "ask": np.full(len(idx), 4000.2),
            "volume": np.full(len(idx), 1.0)})
        assert nd.build_bars_from_ticks(
            ticks, "H4")["close"].iloc[0] == 4000.0
        assert tick_log.normalize_tick_frame(
            pd.DataFrame({"time": [1700000000, 1700000060],
                          "bid": [4000.0, 4000.0],
                          "ask": [4000.2, 4000.2],
                          "volume": [1.0, 1.0]}),
            symbol="XAUUSDm")["bid"].iloc[0] == 4000.0
    assert src["close"].iloc[0] == 4000.0


# ------------------------------------------------------ timestamp dress
@pytest.mark.parametrize("stamp", [
    "2024-01-02", "2024-01", "2024-01-02\n00:00:00",
])
def test_date_only_or_control_stamp_mints_no_midnight_bar(stamp):
    csv = ("time,open,high,low,close,volume,spread\n"
           f'"{stamp}",4000,4001,3999,4000,10,20\n'
           "2024-01-02 00:01:00,4000,4001,3999,4000,10,20\n")
    out = fx.load_mt5_export_csv(io.StringIO(csv), point=0.001)
    assert out.index.tolist() == [
        pd.Timestamp("2024-01-02 00:01:00", tz="UTC")]
    if stamp != "2024-01-02":
        # Native loader: exact ISO date is a D1 open shape;
        # partial/control stamps are absent there too.
        assert nd._parse_times(pd.Series([stamp])).isna().all()
    assert fx._parse_times([dt.date(2024, 1, 2)]).isna().all()


# ------------------------------------------------------ forming bars
def test_resample_drops_current_forming_bucket():
    now = pd.Timestamp.now(tz="UTC")
    base = now.floor("5min")
    idx = pd.date_range(base - pd.Timedelta(minutes=10),
                        periods=15, freq="1min")
    idx = idx[idx <= now]
    out = fx.resample_bars(_frame(idx), "M5")
    assert base not in out.index
    assert out.index[-1] == base - pd.Timedelta(minutes=5)


def test_bars_from_ticks_and_build_bars_drop_forming_bucket():
    now = pd.Timestamp.now(tz="UTC")
    base = now.floor("h")
    idx = pd.date_range(base - pd.Timedelta(hours=2), periods=3,
                        freq="1h")
    ticks = pd.DataFrame({"bid": [4000.0] * 3,
                          "ask": [4000.2] * 3}, index=idx)
    out = fx.bars_from_ticks(ticks, "H1")
    assert base not in out.index
    tdf = pd.DataFrame({"time": idx, "bid": [4000.0] * 3,
                        "ask": [4000.2] * 3, "volume": [1.0] * 3})
    built = nd.build_bars_from_ticks(tdf, "H1")
    assert base not in built.index


def test_ticks_from_m1_mints_no_future_proxy_tick():
    now = pd.Timestamp.now(tz="UTC")
    idx = pd.date_range(now.floor("min") - pd.Timedelta(minutes=2),
                        periods=3, freq="1min")
    proxy = nd.ticks_from_m1(_frame(idx))
    # The forming minute's close is unknown: it mints no proxy
    # ticks at all (its +45s close tick would be future-stamped
    # for most of the minute).
    assert len(proxy) == 8
    assert all(t["time"] <= pd.Timestamp.now(tz="UTC")
               for t in proxy)


def test_validate_frame_names_forming_bar():
    now = pd.Timestamp.now(tz="UTC")
    idx = pd.date_range(now.floor("4h") - pd.Timedelta(hours=8),
                        periods=3, freq="4h")
    report = fx.validate_frame(_frame(idx), "H4")
    assert not report["ok"]
    assert any("forming" in r for r in report["reasons"])


# ------------------------------------------------------------ CSV dress
def test_mt5_csv_nul_field_refused_named():
    csv = ("time,open,high,low,close,volume,spread\n"
           "2024-01-02 00:00:00,4000\x00x,4001,3999,4000,10,20\n")
    with pytest.raises(ValueError, match="NUL"):
        fx.load_mt5_export_csv(io.StringIO(csv), point=0.001)


def test_mt5_csv_single_read_flipping_stream():
    class FlipStream:
        def __init__(self):
            self.reads = 0

        def readline(self, *a):
            return "time,open,open,high,low,close,volume,spread\n"

        def read(self, *a):
            self.reads += 1
            if self.reads > 1:
                return ("time,open,high,low,close,volume,spread\n"
                        "2024-01-02 00:00:00,1,2,0,1,10,20\n")
            return ("time,open,high,low,close,volume,spread\n"
                    "2024-01-02 00:00:00,4000,4001,3999,4000,10,20\n")

    stream = FlipStream()
    out = fx.load_mt5_export_csv(stream, point=0.001)
    assert out["close"].tolist() == [4000.0]
    assert stream.reads == 1


def test_mt5_csv_size_bound(monkeypatch):
    monkeypatch.setattr(fx, "_MAX_CSV_BYTES", 64)
    csv = ("time,open,high,low,close,volume,spread\n"
           "2024-01-02 00:00:00,4000,4001,3999,4000,10,20\n")
    with pytest.raises(ValueError, match="size|bound|exceeds"):
        fx.load_mt5_export_csv(io.StringIO(csv), point=0.001)


def test_histdata_nul_refused_named(tmp_path):
    p = tmp_path / "h.csv"
    p.write_text("20240102 000000;4000\x00x;4001;3999;4000;10\n"
                 "20240102 000100;4000;4001;3999;4000;10\n")
    with pytest.raises(ValueError, match="NUL"):
        fx.load_histdata_m1(p)


def test_native_tick_csv_nul_refused_named(tmp_path):
    (tmp_path / "MT5_XAUUSDm_ticks.csv").write_text(
        "time,bid,ask,volume\n"
        "2024-01-02 00:00:00+00:00,4000\x00x,4000.2,1\n")
    with pytest.raises(ValueError, match="NUL"):
        nd.load_native_ticks(tmp_path)


def test_native_ticks_volume_never_fabricated(tmp_path):
    (tmp_path / "MT5_XAUUSDm_ticks.csv").write_text(
        "time,bid,ask\n"
        "2024-01-02 00:00:00+00:00,4000,4000.2\n")
    ticks = nd.load_native_ticks(tmp_path)
    assert ticks[0]["tick_volume"] == 0.0
    (tmp_path / "MT5_XAUUSDm_ticks.csv").write_text(
        "time,bid,ask,tick_volume,volume_real\n"
        "2024-01-02 00:00:00+00:00,4000,4000.2,7,3\n")
    ticks = nd.load_native_ticks(tmp_path)
    assert ticks[0]["tick_volume"] == 7.0
    assert ticks[0]["real_volume"] == 3.0


# ------------------------------------------------- respelled tick/poll
@pytest.mark.parametrize("col", ["bid\u200b", "ｂｉｄ", "b.i.d",
                                 "b\u0456d"])
def test_tick_frame_respelled_column_refused(col):
    df = pd.DataFrame({"time": [1700000000], "bid": [4000.0],
                       "ask": [4000.2], col: [1.0]})
    out = tick_log.normalize_tick_frame(df, symbol="XAUUSDm")
    assert len(out) == 0


@pytest.mark.parametrize("col", ["Open", "open ", "open\u200b"])
def test_poll_respelled_divergent_column_refused(col):
    df = pd.DataFrame(
        {col: [4000.5], "open": [4000.0], "high": [4001.0],
         "low": [3999.0], "close": [4000.0], "volume": [10.0]},
        index=pd.DatetimeIndex(["2024-01-02"], tz="UTC"))
    assert len(poll.normalize_bars(df)) == 0


def test_tick_logger_respelled_dict_key_refused(tmp_path):
    lg = tick_log.TickLogger(tmp_path, symbol="XAUUSDm")
    now = dt.datetime.now(dt.timezone.utc)
    ok = lg.log({"time": now, "bid": 4000.0, "ask": 4000.2,
                 "tick_volume": 1, "symbol": "XAUUSDm",
                 "bid\u200b": 1.0})
    lg.close()
    assert ok is False
    assert lg.dropped_corrupt >= 1


# ------------------------------------------- evil dict / numeric dress
def test_tick_logger_callback_mutation_during_volume_read(tmp_path):
    lg = tick_log.TickLogger(tmp_path, symbol="XAUUSDm")
    now = dt.datetime.now(dt.timezone.utc)

    class MutDict(dict):
        def get(self, k, d=None):
            if k == "tick_volume":
                lg.symbol = "=cmd|evil"
            return dict.get(self, k, d)

    ok = lg.log(MutDict(time=now, bid=4000.0, ask=4000.2,
                        tick_volume=1, symbol="XAUUSDm"))
    lg.close()
    assert ok is False
    assert not list(tmp_path.glob("*.csv")) or all(
        "4000.00000" not in p.read_text()
        for p in tmp_path.glob("*.csv"))


def test_evil_fraction_float_lie_reads_underlying():
    class EvilFrac(Fraction):
        def __float__(self):
            return 9999.0

    assert poll._safe_float(EvilFrac(4000, 1)) == 4000.0
    out = tick_log.normalize_tick_frame(
        pd.DataFrame({"time": [1700000000],
                      "bid": [EvilFrac(4000, 1)],
                      "ask": [4000.2], "volume": [1.0]}),
        symbol="XAUUSDm")
    assert out["bid"].tolist() == [4000.0]


# ---------------------------------------------- tick-log append swaps
def test_tick_logger_same_size_inode_swap_reseeds(tmp_path):
    lg = tick_log.TickLogger(tmp_path, symbol="XAUUSDm")
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    assert lg.log({"time": now, "bid": 4000.0, "ask": 4000.2,
                   "tick_volume": 1, "symbol": "XAUUSDm"})
    path = next(tmp_path.glob("*.csv"))
    orig = path.read_text()
    later = now + dt.timedelta(seconds=30)
    swapped = orig.replace(now.isoformat(), later.isoformat())
    assert len(swapped) == len(orig)
    tmp = tmp_path / "tmp.csv"
    tmp.write_text(swapped)
    os.replace(tmp, path)
    ok = lg.log({"time": now + dt.timedelta(seconds=1),
                 "bid": 4000.0, "ask": 4000.2, "tick_volume": 1,
                 "symbol": "XAUUSDm"})
    lg.close()
    assert ok is False
    assert lg.dropped_out_of_order >= 1
    assert path.read_text() == swapped


def test_tick_logger_directory_swap_refused(tmp_path):
    warehouse = tmp_path / "warehouse"
    lg = tick_log.TickLogger(warehouse, symbol="XAUUSDm")
    now = dt.datetime.now(dt.timezone.utc)
    assert lg.log({"time": now, "bid": 4000.0, "ask": 4000.2,
                   "tick_volume": 1, "symbol": "XAUUSDm"})
    warehouse.rename(tmp_path / "moved")
    warehouse.mkdir()
    ok = lg.log({"time": now + dt.timedelta(seconds=1),
                 "bid": 4000.0, "ask": 4000.2, "tick_volume": 1,
                 "symbol": "XAUUSDm"})
    lg.close()
    assert ok is False
    assert not list(warehouse.glob("*.csv"))


# ------------------------------------------------------------- poll
def test_poll_warm_empty_fetch_not_fresh(monkeypatch):
    import time as _time

    import goldenswing.backtest.data as bd

    feed = poll.PollingFeed()
    feed._last_poll_ok = _time.time()
    feed._last_bar_time = (pd.Timestamp.now(tz="UTC")
                           - pd.Timedelta(hours=1))
    hist = _frame(pd.date_range(
        end=pd.Timestamp.now(tz="UTC").floor("h")
        - pd.Timedelta(hours=1), periods=200, freq="1h")
    ).drop(columns=["spread_price"])
    monkeypatch.setattr(poll, "fetch_recent",
                        lambda *a, **k: poll._empty_bars())
    monkeypatch.setattr(bd, "load_gold_h1", lambda *a, **k: hist)
    assert feed.poll_status()["ok"] is True
    out = feed.warm_start()
    assert len(out) == 200
    status = feed.poll_status()
    assert status["ok"] is False
    assert "empty" in status["reason"]


def test_poll_normalize_row_bound(monkeypatch):
    monkeypatch.setattr(poll, "_MAX_NORMALIZE_ROWS", 3)
    raw = _frame(pd.date_range("2024-01-02", periods=5, freq="1h",
                               tz="UTC")).drop(
        columns=["spread_price"])
    assert len(poll.normalize_bars(raw)) == 0
