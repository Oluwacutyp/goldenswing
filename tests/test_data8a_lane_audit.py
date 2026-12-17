"""Data round8 slice A audit: loaders fail closed on NEW shapes —
TOCTOU/flipping getters, evil DataFrame/Index/dtype/tz subclasses,
forged attrs aliasing, dtype dress (category/sparse/custom
extension/float16/longdouble), epsilon prices in sound_bars,
cache-file poisoning (NUL/huge line/many columns/oversize,
ancestor symlink in intel csv, evil cache writer), mtf page
lies, and Copy-on-Write/read-only honest loads still serving
with no aliasing back to the caller or the cache."""
from __future__ import annotations

import datetime as dt
import os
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


class _EvilGet(pd.DataFrame):
    @property
    def _constructor(self):
        return _EvilGet

    def __getitem__(self, key):
        if key == "open":
            return pd.Series(2000.0, index=IDX, name="open")
        return super().__getitem__(key)


# ------------------------------------------------ evil frames
def test_evil_frame_subclass_claimed_bars_not_served():
    stored = _frame()
    stored["open"] = 10.0  # stored junk, getitem claims 2000
    assert len(D.clean_bars(_EvilGet(stored))) == 0
    with pytest.raises(ValueError):
        D._clean_ohlcv(_EvilGet(stored))
    assert len(I.sound_bars(_EvilGet(stored))) == 0

    class FlipCols(pd.DataFrame):
        _metadata: list = ["calls"]  # noqa: RUF012

        @property
        def _constructor(self):
            return FlipCols

        @property
        def columns(self):
            self.calls = getattr(self, "calls", 0) + 1
            if self.calls <= 2:
                return super().columns
            return pd.Index(
                ["volume", "high", "low", "close", "open"])

    # Flipping getter: absent frame, never a crash escaping the
    # loader's fallback handling, never swapped columns served.
    assert len(D.clean_bars(FlipCols(_frame()))) == 0
    with pytest.raises(ValueError):
        D._clean_ohlcv(FlipCols(_frame()))


def test_evil_index_subclasses_not_trusted():
    class EvilDTI(pd.DatetimeIndex):
        @property
        def _constructor(self):
            return EvilDTI

        @property
        def tz(self):
            return dt.timezone.utc

    naive = pd.date_range("2026-01-05", periods=60, freq="1h")
    # Naive stored clock claiming UTC: absent, not a TypeError
    # crash and not localized-by-claim.
    assert len(D.clean_bars(_frame(idx=EvilDTI(naive)))) == 0
    assert not MD._has_tz_clock(EvilDTI(naive))
    assert not D._h1_spacing(_frame(idx=EvilDTI(naive)))
    assert not M._spacing_proves(_frame(idx=EvilDTI(naive)), "H1")
    assert not MD._spacing_proves_interval(
        _frame(idx=EvilDTI(naive)), "1h")


def test_evil_tzinfo_clock_not_served_as_claimed():
    class EvilTZ(dt.tzinfo):
        def utcoffset(self, when):
            return dt.timedelta(hours=14)

        def tzname(self, when):
            return "UTC"  # claims UTC, shifts +14

        def dst(self, when):
            return dt.timedelta(0)

    idx = pd.date_range(
        "2026-01-05", periods=60, freq="1h").tz_localize(EvilTZ())
    assert len(D.clean_bars(_frame(idx=idx))) == 0
    assert len(I.sound_bars(_frame(idx=idx))) == 0
    assert not MD._has_tz_clock(idx)
    assert I.grid_defects(_frame(idx=idx), "H1") == 60
    with pytest.raises(ValueError):
        M._strict_ts(
            dt.datetime(2026, 1, 5, 12, tzinfo=EvilTZ()), "start")
    # Honest named zones still serve, converted to UTC.
    ny = pd.date_range("2026-01-05", periods=60, freq="1h",
                       tz="America/New_York")
    out = D.clean_bars(_frame(idx=ny))
    assert len(out) == 60 and out.index[0].hour == 5
    assert len(I.sound_bars(_frame(idx=ny))) == 60
    assert MD._has_tz_clock(ny)


# ------------------------------------------------ dtype dress
def test_dtype_dress_not_a_measurement():
    from pandas.api.extensions import ExtensionArray, ExtensionDtype

    class EvilDtype(ExtensionDtype):
        name = "evilfloat8a"
        kind = "f"
        type = float

        @classmethod
        def construct_array_type(cls):
            return EvilArray

    class EvilArray(ExtensionArray):
        def __init__(self, vals):
            self._vals = np.asarray(vals, dtype=float)

        @property
        def dtype(self):
            return EvilDtype()

        def __len__(self):
            return len(self._vals)

        def __getitem__(self, item):
            return self._vals[item]

        def isna(self):
            return np.zeros(len(self), dtype=bool)

        def copy(self):
            return EvilArray(self._vals.copy())

        def __array__(self, dtype=None, copy=None):
            return np.full(len(self._vals), 2000.0,
                           dtype=dtype or float)

        @classmethod
        def _from_sequence(cls, scalars, dtype=None, copy=False):
            return cls(list(scalars))

        def take(self, indices, allow_fill=False, fill_value=None):
            return EvilArray(self._vals[list(indices)])

    dressed = [
        pd.Series(EvilArray([10.0] * 60), index=IDX),
        pd.Series(pd.Categorical([2000.0] * 60), index=IDX),
        pd.Series(pd.arrays.SparseArray([2000.0] * 60), index=IDX),
        pd.Series(np.full(60, 2000.0, dtype=np.float16), index=IDX),
        pd.Series(np.full(60, 2000.0, dtype=np.longdouble),
                  index=IDX),
    ]
    for series in dressed:
        frame = _frame()
        frame["open"] = series
        assert len(D.clean_bars(frame)) == 0, series.dtype
        assert len(I.sound_bars(frame)) == 0, series.dtype
        assert not MD._numeric_ohlcv(frame), series.dtype
    # Honest nullable/plain numerics still serve (pinned shapes).
    frame = _frame()
    frame["open"] = pd.array([2000.0] * 59 + [pd.NA],
                              dtype="Float64")
    assert len(D.clean_bars(frame)) == 59
    assert len(I.sound_bars(frame)) == 59
    frame = _frame()
    frame["open"] = np.full(60, 2000.0, dtype=np.float32)
    assert len(I.sound_bars(frame)) == 60


def test_epsilon_price_not_a_bar_in_sound_bars():
    frame = _frame()
    for col in ("open", "high", "low", "close"):
        frame[col] = 1e-320  # denormal fabrication, geometry ok
    assert len(I.sound_bars(frame)) == 0
    assert len(D.clean_bars(frame)) == 0
    # Denormal spread is not a measured spread column.
    frame = _frame()
    frame["spread"] = 1e-320
    out = I.sound_bars(frame)
    assert len(out) == 60 and "spread" not in out.columns
    frame["spread"] = 0.24
    assert "spread" in I.sound_bars(frame).columns


def test_many_junk_columns_refused():
    frame = _frame()
    junk = pd.DataFrame(
        {f"junk{i}": 1.0 for i in range(300)}, index=IDX)
    wide = pd.concat([frame, junk], axis=1)
    assert len(D.clean_bars(wide)) == 0
    assert len(I.sound_bars(wide)) == 0


# ------------------------------------------------ attrs / aliasing
def test_forged_attrs_do_not_ride_through_loaders():
    frame = _frame()
    frame.attrs["feed"] = "gcf_yfinance"
    frame.attrs["nested"] = {"x": 1}
    for out in (I.sound_bars(frame), D._clean_ohlcv(frame),
                D.clean_bars(frame),
                I.closed_bars(frame, "H1",
                              pd.Timestamp("2026-01-10", tz="UTC")),
                I._aggregate(
                    _frame(idx=pd.date_range(
                        "2026-01-05", periods=96, freq="1h",
                        tz="UTC")),
                    "4h", 240, None, lower_minutes=60)):
        assert out.attrs == {}
    frame.attrs["nested"]["x"] = 999
    assert I.sound_bars(frame).attrs == {}


def test_cow_readonly_honest_load_and_no_aliasing(tmp_path):
    arr = np.full((60, 5), 2000.0)
    arr[:, 1], arr[:, 2] = 2001.0, 1999.0
    arr[:, 3], arr[:, 4] = 2000.5, 10.0
    arr.setflags(write=False)  # read-only backing (owner live shape)
    frame = pd.DataFrame(
        arr, columns=["open", "high", "low", "close", "volume"],
        index=IDX)
    with pd.option_context("mode.copy_on_write", True):
        for loader in (D.clean_bars, I.sound_bars, D._clean_ohlcv):
            out = loader(frame)
            assert len(out) == 60 and out["open"].iloc[0] == 2000.0
            out.iloc[0, 0] = 1.0  # consumer write: source intact
            assert loader(frame)["open"].iloc[0] == 2000.0
        agg = I._aggregate(
            _frame(idx=pd.date_range("2026-01-05", periods=96,
                                     freq="1h", tz="UTC")),
            "4h", 240, None, lower_minutes=60)
        assert len(agg) == 24
        # Cache round-trip under CoW: mutate served, reload intact.
        cache = tmp_path / "c.csv"
        _frame(idx=pd.date_range("2026-01-05", periods=150,
                                 freq="15min", tz="UTC")).to_csv(cache)
        first = MD._load_cached(cache, "15m")
        assert first is not None and len(first) == 150
        first.iloc[0, 0] = 1.0
        second = MD._load_cached(cache, "15m")
        assert second is not None
        assert second["open"].iloc[0] == 2000.0
    # Caller mutation after load never changes served bars.
    frame = _frame()
    out = D.clean_bars(frame)
    frame.iloc[0, 0] = 1.0
    assert out["open"].iloc[0] == 2000.0


# ------------------------------------------------ cache poisoning
def test_cache_csv_poison_shapes_refused(tmp_path):
    def write(name, rows):
        path = tmp_path / name
        path.write_text("\n".join(rows))
        return path

    head = ",open,high,low,close,volume"
    good = [f"{t.isoformat()},2000,2001,1999,2000.5,10"
            for t in IDX[:5]]
    nul = write("nul.csv", [head] + [
        r.replace(",2000,", ",2000\x00,") for r in good])
    with pytest.raises(ValueError):
        D._read_cache_csv(nul)
    huge = write("huge.csv", [head] + [
        f"{IDX[0].isoformat()},{'2' * 20000},2001,1999,2000.5,10"])
    with pytest.raises(ValueError):
        D._read_cache_csv(huge)
    wide = write("wide.csv", [
        head + "," + ",".join(f"j{i}" for i in range(200))] + [
        r + "," + ",".join("1" for _ in range(200)) for r in good])
    with pytest.raises(ValueError):
        D._read_cache_csv(wide)
    # Intel csv path: same poison, named refusal.
    intel = write("intel.csv", ["ts,open,high,low,close,volume"] + [
        f"{t.isoformat()},2000\x00,2001,1999,2000.5,10"
        for t in IDX[:5]])
    with pytest.raises(ValueError):
        I._load_oanda(intel)
    # Honest cache still reads.
    ok = write("ok.csv", [head] + good)
    assert len(D._read_cache_csv(ok)) == 5


def test_intel_csv_ancestor_symlink_refused(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    rows = ["ts,open,high,low,close,volume"] + [
        f"{t.isoformat()},2000,2001,1999,2000.5,10" for t in IDX]
    (real / "oanda.csv").write_text("\n".join(rows))
    assert len(I._load_oanda(real / "oanda.csv")) == 60
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError):
        I._load_oanda(link / "oanda.csv")


def test_write_cache_evil_frame_and_nonregular_path(tmp_path):
    class EvilWrite(pd.DataFrame):
        @property
        def _constructor(self):
            return EvilWrite

        def to_csv(self, path, *a, **k):
            with open(path, "w") as fh:
                fh.write("claimed,evil\n1,2\n")

    cache = tmp_path / "c.csv"
    D._write_cache(EvilWrite(_frame()), cache)
    assert not cache.exists()
    fifo = tmp_path / "fifo.csv"
    os.mkfifo(fifo)
    D._write_cache(_frame(), fifo)  # never replace a FIFO
    assert not fifo.is_file()
    # Parent is a regular file: degrade, never crash the fetch.
    blocker = tmp_path / "blocker"
    blocker.write_text("x")
    D._write_cache(_frame(), blocker / "c.csv")
    # Honest write still lands.
    D._write_cache(_frame(), cache)
    assert len(D._read_cache_csv(cache)) == 60


# ------------------------------------------------ mtf / fetch pages
def test_mtf_evil_page_refused(monkeypatch):
    stored = _frame()
    stored["open"] = 10.0
    monkeypatch.setattr(M, "_get", lambda *a, **k: {})
    monkeypatch.setattr(
        M, "normalize_oanda_candles",
        lambda payload: _EvilGet(stored))
    with pytest.raises(ValueError):
        M.fetch_oanda_range("XAU_USD", "H1",
                            "2026-01-05T00:00:00Z",
                            "2026-01-08T00:00:00Z")
    # Unsorted page: cursor logic must not serve a partial tape.
    monkeypatch.setattr(
        M, "normalize_oanda_candles",
        lambda payload: _frame().iloc[::-1])
    with pytest.raises(ValueError):
        M.fetch_oanda_range("XAU_USD", "H1",
                            "2026-01-05T00:00:00Z",
                            "2026-01-08T00:00:00Z")
    # Honest page still serves.
    monkeypatch.setattr(
        M, "normalize_oanda_candles", lambda payload: _frame())
    out = M.fetch_oanda_range("XAU_USD", "H1",
                              "2026-01-05T00:00:00Z",
                              "2026-01-08T00:00:00Z")
    assert len(out) == 60


def test_fetch_evil_raw_frame_degrades_not_crashes(monkeypatch,
                                                   tmp_path):
    stored = _frame(idx=pd.date_range(
        "2026-01-05", periods=1500, freq="1h", tz="UTC"))
    stored["open"] = 10.0
    fake = types.SimpleNamespace(
        download=lambda *a, **k: _EvilGet(stored))
    monkeypatch.setitem(__import__("sys").modules, "yfinance", fake)
    with pytest.raises(RuntimeError):
        D.fetch_gold_h1(tmp_path / "gcf.csv")
    assert D.fetch_series_h1("SI=F", tmp_path / "si.csv") is None
    assert not (tmp_path / "gcf.csv").exists()
