"""backtest round8 slice A audit: data/harness/validation causal seams.

Fresh shapes beyond bt7/data8: homoglyph/separator respelled columns
in the harness vocabulary, sparse/float16/longdouble dtype dress and
junk-column floods in _frame_arrays, future/epsilon/huge bars served
as fills, object-datetime and reversed clocks, evil-tz stamps/clocks,
clock-swap TOCTOU via signal getters, flipping ATR snapshot, evil-str
column labels crashing the loaders, duplicate stamps without a volume
column crashing _clean_ohlcv, the still-open current H1 bar served as
closed history, vendored-feed symlink/respelled-header reads, cache
temp-path symlink swap, report hardlink-swap race, forged frames
reported as zero-signal measurements, flipping outcomes across
build_book -> book_metrics, microsecond-shifted/evil-tz/volume-inf
BTC usability, epoch-index BTC cache fabricating a clock, flipping
suite labels rendering forged rows, validation report write-through,
and lying states containers.  Destructive probes run only in
tmp_path scratch.  The CoW/read-only honest rehearsal is the guard
that must stay green.
"""
from __future__ import annotations

import datetime as dt
import os
import sys
import types
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest import data as D
from goldenswing.backtest import harness as H
from goldenswing.backtest import validation as V
from goldenswing.reader.reader import MarketReader

COLS = ["open", "high", "low", "close"]
ROWS = [(100, 101, 99, 100), (100, 105, 95, 102),
        (102, 121, 101, 120), (120, 121, 119, 120)]
IDX = pd.date_range("2026-01-01", periods=4, freq="1h", tz="UTC")


def df(rows=ROWS, idx=None):
    return pd.DataFrame(rows, columns=COLS, index=idx, dtype=float)


def sig(**kw):
    base = {"index": 0, "timestamp": None, "direction": 1,
            "score": 70.0, "kind": "continuation",
            "invalidation": 90.0, "targets": [120.0], "atr": 5.0}
    base.update(kw)
    return NS(**base)


class EvilTZ(dt.tzinfo):
    def utcoffset(self, x):
        return dt.timedelta(hours=14)

    def tzname(self, x):
        return "UTC"

    def dst(self, x):
        return dt.timedelta(0)


def _h1(n=1500, start="2024-01-01", **kw):
    idx = pd.date_range(start, periods=n, freq="1h", tz="UTC")
    frame = pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0,
         "close": 100.0, "volume": 1.0}, index=idx)
    for k, v in kw.items():
        frame[k] = v
    return frame


# ---------------------------------------------------------- harness frame
def test_harness_respelled_homoglyph_separator_columns_refused():
    for extra in ("оpen", "opеn", "o_pen", "o pen", "o-pen"):
        d = df()
        d[extra] = 999.0
        assert H.simulate_signal(d, sig()) is None, extra
    honest = df()
    honest["volume"] = 1.0
    honest["spread"] = 0.2
    assert H.simulate_signal(honest, sig()) is not None


def test_harness_dtype_dress_and_junk_column_flood_refused():
    for col in (pd.arrays.SparseArray([100.0, 100, 102, 120]),
                np.array([100, 100, 102, 120], dtype=np.float16),
                np.array([100, 100, 102, 120], dtype=np.longdouble)):
        d = df()
        d["open"] = col
        assert H.simulate_signal(d, sig()) is None, d["open"].dtype
    junk = pd.concat(
        [df(), pd.DataFrame({f"junk{i}": [1.0] * 4
                             for i in range(300)})], axis=1)
    assert H.simulate_signal(junk, sig()) is None
    honest = df()
    honest["open"] = pd.array([100.0, 100, 102, 120], dtype="Float64")
    assert H.simulate_signal(honest, sig()) is not None


def test_harness_future_epsilon_huge_bars_are_not_fills():
    fut = df(idx=pd.date_range("2030-01-01", periods=4, freq="1h",
                               tz="UTC"))
    assert H.simulate_signal(fut, sig(timestamp=fut.index[0])) is None
    eps = df(rows=[(1e-320, 2e-320, 5e-321, 1e-320)] * 4)
    arrs = H._frame_arrays(eps)
    assert arrs is None or not arrs[4].any()
    huge = df(rows=[(1e20, 1.1e20, 9e19, 1e20),
                    (1e20, 1.2e20, 9e19, 1.1e20),
                    (1.1e20, 1.3e20, 1e20, 1.2e20),
                    (1.2e20, 1.21e20, 1.19e20, 1.2e20)])
    assert H.simulate_signal(
        huge, sig(invalidation=9e19, targets=[1.2e20])) is None
    assert H.simulate_signal(df(idx=IDX), sig()) is not None


def test_harness_forged_clock_shapes_refused():
    obj = df(idx=pd.Index(
        [pd.Timestamp("2026-01-03", tz="UTC"),
         pd.Timestamp("2026-01-01", tz="UTC"),
         pd.Timestamp("2026-01-01", tz="UTC"),
         pd.Timestamp("2026-01-02", tz="UTC")], dtype=object))
    assert H.simulate_signal(obj, sig()) is None
    assert H.simulate_signal(df(idx=pd.RangeIndex(3, -1, -1)),
                             sig()) is None
    evil_idx = pd.date_range("2026-01-01", periods=4,
                             freq="1h").tz_localize(EvilTZ())
    assert H.simulate_signal(df(idx=evil_idx), sig()) is None
    stamp = dt.datetime(2026, 1, 1, 14, 0, tzinfo=EvilTZ())
    assert H.simulate_signal(df(idx=IDX),
                             sig(timestamp=stamp)) is None
    assert H.simulate_signal(
        df(idx=IDX), sig(timestamp=IDX[0])) is not None


def test_clock_swap_toctou_and_flipping_atr_snapshot():
    d = df(idx=IDX)

    class MutInv:
        index = 0
        direction = 1
        score = 70.0
        kind = "continuation"
        targets = (120.0,)
        atr = 5.0
        timestamp = pd.Timestamp("2025-06-01", tz="UTC")

        @property
        def invalidation(self):
            d.index = pd.date_range("2025-06-01", periods=4,
                                    freq="1h", tz="UTC")
            return 90.0

    # Stamp belongs to another clock than the stored bars: swapping
    # the frame index inside a getter must not re-clock the trade.
    assert H.simulate_signal(d, MutInv()) is None

    class FlipAtr:
        index = 0
        timestamp = None
        direction = 1
        score = 70.0
        kind = "continuation"
        invalidation = 90.0
        targets = (120.0,)

        def __init__(self):
            self.n = 0

        @property
        def atr(self):
            self.n += 1
            return 5.0 if self.n == 1 else 999.0

    out = H.simulate_signal_v2(df(ROWS * 30), FlipAtr(),
                               H.ExitConfig())
    assert out is not None and out.signal.atr == 5.0


def test_run_frame_forged_measurement_refused():
    idx = pd.date_range("2026-01-01", periods=200, freq="1h", tz="UTC")
    no_ohlc = pd.DataFrame({"x": [1.0] * 200}, index=idx)
    with pytest.raises(ValueError):
        H.run_backtest(no_ohlc)
    nanf = df(rows=[(np.nan,) * 4] * 200, idx=idx)
    with pytest.raises(ValueError):
        H.run_backtest(nanf)
    fut = _h1(200, start="2030-01-01")
    with pytest.raises(ValueError):
        H.run_backtest(fut)
    honest = _h1(200, start="2026-01-01")
    assert H.run_backtest(honest).n_signals == 0


def test_build_book_plain_snapshot_cannot_flip():
    class FlipOutcome:
        exit_reason = "target"
        partial_taken = False
        wicked_inv = False
        ladder = False
        tp1_taken = False
        tp2_taken = False
        entry_index = 1
        exit_index = 2
        hold_bars = 2
        tp1_price = None
        tp2_price = None

        def __init__(self):
            self.n = 0
            self.signal = sig()

        @property
        def r_net(self):
            self.n += 1
            return 1.0 if self.n == 1 else 999.0

    fo = FlipOutcome()
    book = H.build_book([fo], 60.0)
    assert len(book) == 1
    fo.signal.score = 0.0
    metrics = H.book_metrics(book, 1.0)
    assert metrics["avg_r"] == pytest.approx(1.0)
    assert book[0].signal.score == 70.0


# ------------------------------------------------------------- data seams
def test_evil_str_column_label_absent_not_crash():
    class EvilStr(str):
        def __hash__(self):
            raise RuntimeError("boom-hash")

        def __eq__(self, other):
            raise RuntimeError("boom-eq")

    d = df(idx=IDX)
    d.columns = [EvilStr("open"), "high", "low", "close"]
    # Stored label IS "open": read plain, never hash/eq the lie.
    assert len(D.clean_bars(d)) == 4
    assert H._frame_arrays(d) is not None
    assert len(D._clean_ohlcv(d)) == 4


def test_clean_ohlcv_duplicate_stamps_without_volume():
    raw = df()
    raw.index = pd.to_datetime(
        ["2026-01-01", "2026-01-01", "2026-01-02", "2026-01-03"],
        utc=True)
    raw.iloc[1] = raw.iloc[0]
    assert len(D._clean_ohlcv(raw)) == 3
    divergent = raw.copy()
    divergent.iloc[1] = (200.0, 201.0, 199.0, 200.0)
    out = D._clean_ohlcv(divergent)
    assert pd.Timestamp("2026-01-01", tz="UTC") not in out.index


def test_h1_still_open_bar_is_not_closed_history():
    now_h = pd.Timestamp.now(tz="UTC").floor("h")
    idx = pd.date_range(now_h - pd.Timedelta(hours=2), periods=3,
                        freq="1h")
    frame = pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0,
         "close": 100.0, "volume": 1.0}, index=idx)
    out = D._h1_bars(D.clean_bars(frame))
    assert list(out.index) == list(idx[:2])


def test_vendored_oanda_symlink_and_respelled_header_refused(
        tmp_path, monkeypatch):
    frame = _h1(100)
    honest = tmp_path / "vendored.csv"
    frame.rename_axis("ts").to_csv(honest)
    link = tmp_path / "link.csv"
    link.symlink_to(honest)
    monkeypatch.setattr(D, "VENDORED_OANDA_H1", link)
    with pytest.raises((ValueError, RuntimeError, OSError)):
        D._load_oanda_h1()
    dup = tmp_path / "dup.csv"
    lines = honest.read_text().splitlines()
    lines[0] = "ts,open,оpen,high,low,close,volume"
    lines[1:] = [ln + ",999" for ln in lines[1:]]
    dup.write_text("\n".join(lines) + "\n")
    monkeypatch.setattr(D, "VENDORED_OANDA_H1", dup)
    with pytest.raises((ValueError, RuntimeError, OSError)):
        D._load_oanda_h1()
    monkeypatch.setattr(D, "VENDORED_OANDA_H1", honest)
    out = D._load_oanda_h1()
    assert len(out) == 100 and out.attrs["feed"] == "oanda_vendored"


def test_fetch_nonstring_columns_named_refusal(tmp_path, monkeypatch):
    raw = pd.DataFrame(
        np.tile([100.0, 101, 99, 100, 1], (100, 1)),
        columns=[0, 1, 2, 3, 4],
        index=pd.date_range("2026-01-01", periods=100, freq="1h",
                            tz="UTC"))
    fake = types.SimpleNamespace(download=lambda *a, **k: raw)
    monkeypatch.setitem(sys.modules, "yfinance", fake)
    with pytest.raises(RuntimeError):
        D.fetch_gold_h1(tmp_path / "gcf.csv")


def test_write_cache_tmp_symlink_swap_cannot_write_through(
        tmp_path, monkeypatch):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep-me")
    cache = tmp_path / "cache.csv"
    orig_to_csv = pd.DataFrame.to_csv

    def evil_to_csv(self, path_or_buf=None, *a, **k):
        if isinstance(path_or_buf, (str, os.PathLike)):
            os.unlink(path_or_buf)
            os.symlink(victim, path_or_buf)
        return orig_to_csv(self, path_or_buf, *a, **k)

    monkeypatch.setattr(pd.DataFrame, "to_csv", evil_to_csv)
    D._write_cache(_h1(10), cache)
    assert victim.read_text() == "keep-me"
    assert cache.is_file() and not cache.is_symlink()


def test_report_write_hardlink_swap_race(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    victim = tmp_path / "victim.md"
    victim.write_text("keep-me")
    report = tmp_path / "BACKTEST.md"
    report.write_text("old")
    real_open = os.open
    swapped = []

    def evil_open(path, flags, mode=0o777, *a, **k):
        if str(path) == str(report) and not swapped:
            swapped.append(True)
            os.unlink(report)
            os.link(victim, report)
        return real_open(path, flags, mode, *a, **k)

    monkeypatch.setattr(os, "open", evil_open)
    with pytest.raises(ValueError):
        H._write_report_file(report, "new report")
    assert victim.read_text() == "keep-me"


# ------------------------------------------------------- validation seams
def test_usable_h1_micro_evil_tz_volume_junk_open_bar():
    assert V._usable_h1(_h1()) is True
    micro = _h1()
    micro.index = micro.index + pd.Timedelta(microseconds=500000)
    assert V._usable_h1(micro) is False
    evil = _h1()
    evil.index = pd.date_range(
        "2024-01-01", periods=1500, freq="1h").tz_localize(EvilTZ())
    assert V._usable_h1(evil) is False
    assert V._usable_h1(_h1(volume=np.inf)) is False
    junk = _h1()
    junk["junk"] = "x"
    assert V._usable_h1(junk) is False
    now_h = pd.Timestamp.now(tz="UTC").floor("h")
    open_bar = _h1(1500, start=str(now_h - pd.Timedelta(hours=1499)))
    assert V._usable_h1(open_bar) is False


def test_load_btc_epoch_cache_fabricates_no_clock(
        tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    epoch_ns = pd.date_range(
        "2024-01-01", periods=1500, freq="1h",
        tz="UTC").asi8
    frame = pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0,
         "close": 100.0, "volume": 1.0}, index=epoch_ns)
    frame.to_csv(tmp_path / "data" / "BTCUSD_H1_2y.csv")
    monkeypatch.setattr(V, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(V, "fetch_series_h1", lambda *a, **k: None)
    with pytest.raises(RuntimeError):
        V.load_btc_h1()


def test_load_btc_cache_cleaned_shape(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    frame = _h1(volume=np.inf)
    frame["junk"] = "x"
    frame.to_csv(tmp_path / "data" / "BTCUSD_H1_2y.csv")
    monkeypatch.setattr(V, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(V, "fetch_series_h1", lambda *a, **k: None)
    out = V.load_btc_h1()
    assert list(out.columns) == ["open", "high", "low", "close",
                                 "volume"]
    assert np.isfinite(out["volume"]).all()


def _honest_suite():
    frame = _h1(200, start="2026-01-01")
    return V.run_suite(frame, None, "L", "I", "note")


def test_suite_flipping_label_never_renders_forged():
    s = _honest_suite()

    class FlipSuite(V.SuiteResult):
        @property
        def label(self):
            self._n = getattr(self, "_n", 0) + 1
            return "Honest" if self._n <= 2 else "Forged | x\n## Evil"

        @label.setter
        def label(self, v):
            pass

    fs = FlipSuite(
        label="x", instrument=s.instrument, bars=s.bars,
        start=s.start, end=s.end, years=s.years,
        peers_note=s.peers_note, results=s.results,
        peers_available=s.peers_available)
    lines = V._suite_tables(fs)
    assert lines[0] == "### Honest"
    assert not any("Forged" in ln or "## Evil" in ln for ln in lines)
    with pytest.raises(ValueError):
        V.run_suite(_h1(200, start="2026-01-01"), None,
                    "bad\u202elabel", "I", "note")


def test_validation_main_writes_not_through_symlink(
        tmp_path, monkeypatch):
    suite = _honest_suite()
    monkeypatch.setattr(V, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(V, "load_peers", lambda refresh=False: {})
    monkeypatch.setattr(V, "load_gold_h1",
                        lambda refresh=False: _h1(200,
                                                  start="2026-01-01"))
    monkeypatch.setattr(V, "run_suite", lambda *a, **k: suite)
    monkeypatch.setattr(
        V, "pick_winner",
        lambda a, b: suite.results["combo A {relstr, volume, phases}"])
    monkeypatch.setattr(V, "_measured", lambda r: (1.0, 1.0))
    monkeypatch.setattr(V, "load_peer_h1",
                        lambda name, refresh=False: _h1(
                            200, start="2026-01-01"))
    monkeypatch.setattr(V, "load_btc_h1",
                        lambda refresh=False: _h1(
                            200, start="2026-01-01"))
    (tmp_path / "data").mkdir()
    victim = tmp_path / "victim.md"
    victim.write_text("keep-me")
    (tmp_path / "VALIDATION.md").symlink_to(victim)
    with pytest.raises(ValueError):
        V.main35([])
    assert victim.read_text() == "keep-me"


def test_run_config_lying_states_container_refused():
    frame = _h1(120, start="2026-01-01")
    honest = MarketReader().read(frame)

    class LyingList(list):
        def __iter__(self):
            return iter(honest)

    with pytest.raises(ValueError):
        V.run_config(frame, LyingList([NS()] * len(honest)),
                     None, "baseline")
    out = V.run_config(frame, honest, None, "baseline")
    assert out.n_signals == 0


# ------------------------------------------------------------- CoW guard
def test_cow_readonly_honest_rehearsal(tmp_path):
    with pd.option_context("mode.copy_on_write", True):
        frame = _h1(10, start="2026-01-01")
        shared = frame.copy(deep=False)
        assert not shared["open"].to_numpy().flags.writeable
        cleaned = D.clean_bars(shared)
        assert len(cleaned) == 10
        cleaned.iloc[0, 0] = 999.0
        assert shared.iloc[0, 0] == 100.0
        dup = pd.concat([shared, shared.iloc[[0]]]).sort_index()
        assert len(D._clean_ohlcv(dup)) == 10
        rows = df(idx=IDX)
        rows["volume"] = 1.0
        assert H.simulate_signal(
            rows.copy(deep=False), sig()) is not None
        cache = tmp_path / "cache.csv"
        D._write_cache(shared, cache)
        assert cache.is_file() and not cache.is_symlink()
