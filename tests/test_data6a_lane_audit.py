"""Data round6 slice A: loaders / ingest / caches / granularity /
coverage / symbol canonicalization.

Degenerate fail-open hunt: granularity mismatch served as
requested (peer/modes/native/HistData caches, 54/90-minute bars
as H1), future bars served as history, sparse coverage lies,
symlink/hardlink/FIFO cache write-through and hangs, zip-bomb
manifests, respelled/homoglyph/lying-subclass symbols, huge-int
crashes, duplicate-header ambiguity. Corrupt = absent or loud,
never tradeable; honest shapes still pass.
"""
import json
import os
import zipfile

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest import data as bd
from goldenswing.backtest import fx_ingest as fx
from goldenswing.backtest import mt5_native_data as nd
from goldenswing.backtest import mtf12
from goldenswing.backtest import mtf_data as mtf
from goldenswing.backtest import validation as val
from goldenswing.modes import data as md


def _frame(idx, price=100.0):
    return pd.DataFrame(
        {"open": price, "high": price + 1, "low": price - 1,
         "close": price, "volume": 1.0}, index=idx)


H1 = _frame(pd.date_range("2025-01-06", periods=30, freq="1h",
                          tz="UTC"))


class _EvilStr(str):
    """Lying subclass: value is honest, methods are not."""

    def upper(self):
        return "../planted"

    def __format__(self, spec=""):
        return "../planted"


# ------------------------------------------------ granularity proof
def test_peer_and_modes_cache_granularity_proof(tmp_path,
                                                monkeypatch):
    (tmp_path / "data").mkdir()
    # D1 bars in the silver H1 cache: not H1 history, and the
    # peer degrades to None (fetch unavailable), never D1-as-H1.
    _frame(pd.date_range("2024-01-01", periods=200, freq="1D",
                         tz="UTC")).to_csv(
        tmp_path / "data" / "SILVER_H1_2y.csv")
    monkeypatch.setattr(bd, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(bd, "fetch_series_h1",
                        lambda *a, **k: None)
    assert bd.load_peer_h1("silver") is None
    # Honest H1 peer cache still serves.
    _frame(pd.date_range("2024-01-01", periods=200, freq="1h",
                         tz="UTC")).to_csv(
        tmp_path / "data" / "SILVER_H1_2y.csv")
    assert len(bd.load_peer_h1("silver")) == 200
    # Honest early-close :30 prints are absent per bar, not a
    # whole-cache refusal (DX-Y.NYB tape shape).
    honest = _frame(pd.date_range("2024-01-01", periods=200,
                                  freq="1h", tz="UTC"))
    shifted = _frame(pd.date_range("2024-01-03 00:30", periods=3,
                                   freq="1h", tz="UTC"))
    pd.concat([honest, shifted]).sort_index().to_csv(
        tmp_path / "data" / "SILVER_H1_2y.csv")
    assert len(bd.load_peer_h1("silver")) == 200
    # D1 bars in the 15m modes cache: not 15m history.
    _frame(pd.date_range("2025-01-01", periods=200, freq="1D",
                         tz="UTC")).to_csv(
        tmp_path / "data" / "GCF_15M_60d.csv")
    monkeypatch.setattr(md, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(md, "fetch_intraday",
                        lambda *a, **k: None)
    assert md.load_intraday("GC=F", "15m", "60d",
                            "GCF_15M_60d") is None
    _frame(pd.date_range("2025-01-06", periods=200, freq="15min",
                         tz="UTC")).to_csv(
        tmp_path / "data" / "GCF_15M_60d.csv")
    assert len(md.load_intraday("GC=F", "15m", "60d",
                                "GCF_15M_60d")) == 200


def test_spacing_median_and_grid_proof():
    # 54-minute and 90-minute bars are not H1, however regular.
    for freq in ("54min", "90min"):
        f = _frame(pd.date_range("2025-01-06", periods=30,
                                 freq=freq, tz="UTC"))
        assert bd._h1_spacing(f) is False
        assert mtf._spacing_proves(f, "H1") is False
        assert fx.validate_frame(
            f.assign(spread_price=0.1), "H1")["ok"] is False
    # Hourly bars stamped :30 are a shifted clock, not H1 opens.
    shifted = _frame(pd.date_range("2025-01-06 00:30", periods=30,
                                   freq="1h", tz="UTC"))
    assert bd._h1_spacing(shifted) is False
    assert fx.validate_frame(
        shifted.assign(spread_price=0.1), "H1")["ok"] is False
    # Honest H1 with a weekend gap still proves H1.
    idx = pd.DatetimeIndex(
        list(pd.date_range("2025-01-03", periods=20, freq="1h",
                           tz="UTC"))
        + list(pd.date_range("2025-01-06", periods=20, freq="1h",
                             tz="UTC")))
    assert bd._h1_spacing(_frame(idx)) is True
    assert mtf._spacing_proves(_frame(idx), "H1") is True


def test_native_and_histdata_granularity_proof(tmp_path):
    # M5 bars in the H1 native file: TF missing, never served.
    _frame(pd.date_range("2025-01-06", periods=200, freq="5min",
                         tz="UTC")).rename_axis("time").to_csv(
        tmp_path / "MT5_XAUUSDm_H1_native.csv")
    cov = nd.coverage_report(tmp_path, "XAUUSDm")
    assert cov["H1"].missing and cov["H1"].error
    # Honest H1 native file serves.
    _frame(pd.date_range("2025-01-06", periods=200, freq="1h",
                         tz="UTC")).rename_axis("time").to_csv(
        tmp_path / "MT5_XAUUSDm_H1_native.csv")
    cov = nd.coverage_report(tmp_path, "XAUUSDm")
    assert not cov["H1"].missing and cov["H1"].rows == 200
    # H1-spaced HistData file is not M1 history.
    p = tmp_path / "hist.csv"
    p.write_text("\n".join(
        ts.strftime("%Y%m%d %H%M%S") + ";100;101;99;100;1"
        for ts in pd.date_range("2025-01-06", periods=10,
                                freq="1h")))
    with pytest.raises(ValueError, match="M1|spacing|granularity"):
        fx.load_histdata_m1(p)
    p.write_text("\n".join(
        ts.strftime("%Y%m%d %H%M%S") + ";100;101;99;100;1"
        for ts in pd.date_range("2025-01-06", periods=10,
                                freq="1min")))
    assert len(fx.load_histdata_m1(p)) == 10


def test_mtf_sparse_cache_is_not_coverage(tmp_path, monkeypatch):
    # 90-minute bars spanning the whole window, endpoints and
    # count satisfied: a third of the H1 tape is absent.
    monkeypatch.setattr(mtf, "DATA_DIR", tmp_path)
    idx = pd.date_range("2025-01-01", "2025-01-30 23:00",
                        freq="90min", tz="UTC")
    _frame(idx).to_csv(mtf._cache_path("H1", "2025-01-01",
                                       "2025-01-31"))
    fresh = _frame(pd.date_range("2025-01-01", periods=200,
                                 freq="1h", tz="UTC"))
    monkeypatch.setattr(mtf, "fetch_oanda_range",
                        lambda *a, **k: fresh)
    out = mtf.load_oanda("H1", "2025-01-01", "2025-01-31")
    assert len(out) == 200  # refetched, sparse cache not served
    # Native endpoints-only frame does not cover a 9-day window.
    sparse = _frame(pd.to_datetime(
        ["2025-01-06", "2025-01-15"], utc=True))
    assert nd._bar_window_covers(
        sparse, "H1", pd.Timestamp("2025-01-06", tz="UTC"),
        pd.Timestamp("2025-01-15", tz="UTC")) is False
    dense = _frame(pd.date_range("2025-01-06", "2025-01-15",
                                 freq="1h", tz="UTC"))
    assert nd._bar_window_covers(
        dense, "H1", pd.Timestamp("2025-01-06", tz="UTC"),
        pd.Timestamp("2025-01-15", tz="UTC")) is True


# ------------------------------------------------------- future bars
def test_future_bars_absent_everywhere(tmp_path):
    now = pd.Timestamp.now(tz="UTC")
    fut_idx = pd.date_range(now + pd.Timedelta(days=2), periods=5,
                            freq="1h", tz="UTC").floor("h")
    mixed = pd.concat([H1, _frame(fut_idx)])
    assert len(bd.clean_bars(mixed)) == len(H1)
    assert len(fx._canonical(
        mixed.assign(spread_price=0.1))) == len(H1)
    rep = fx.validate_frame(mixed.assign(spread_price=0.1), "H1")
    assert rep["ok"] is False
    # Native file of future bars: no sound history.
    _frame(fut_idx).rename_axis("time").to_csv(
        tmp_path / "MT5_XAUUSDm_H1_native.csv")
    assert nd.coverage_report(tmp_path, "XAUUSDm")["H1"].missing
    # Future ticks mint no bars / proxy ticks.
    ticks = pd.DataFrame(
        {"bid": [100.0, 100.1], "ask": [100.2, 100.3]},
        index=fut_idx[:2])
    assert len(fx.bars_from_ticks(ticks, "M5")) == 0
    assert nd.ticks_from_m1(_frame(fut_idx[:3])) == []
    # BTC usability: future 54-minute bars are not H1 history.
    assert val._usable_h1(_frame(pd.date_range(
        fut_idx[0], periods=1100, freq="54min", tz="UTC"))) is False


def test_validate_frame_canonical_shape():
    # Missing volume/spread_price columns: not a canonical frame.
    rep = fx.validate_frame(H1.drop(columns=["volume"]), "H1")
    assert rep["ok"] is False
    rep = fx.validate_frame(H1, "H1")  # no spread_price column
    assert rep["ok"] is False
    # Junk source_bars is named, not waved through.
    rep = fx.validate_frame(
        H1.assign(spread_price=0.1, source_bars=-5), "H1")
    assert rep["ok"] is False
    rep = fx.validate_frame(
        H1.assign(spread_price=0.1, source_bars=12), "H1")
    assert rep["ok"] is True


# ------------------------------------------------- cache file identity
def test_cache_write_never_through_hardlink_or_parent_symlink(
        tmp_path):
    victim = tmp_path / "victim.csv"
    victim.write_text("ORIGINAL\n")
    cache = tmp_path / "cache.csv"
    os.link(victim, cache)
    bd._write_cache(H1, cache)
    assert victim.read_text() == "ORIGINAL\n"  # not truncated
    assert "open" in cache.read_text()  # cache itself written
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "linkdir"
    link.symlink_to(real, target_is_directory=True)
    bd._write_cache(H1, link / "c.csv")
    assert not (real / "c.csv").exists()


def test_fifo_cache_is_absent_not_a_hang(tmp_path, monkeypatch):
    fifo = tmp_path / "GCF.csv"
    os.mkfifo(fifo)
    # Falls through to the vendored feed instead of blocking on
    # a FIFO read forever.
    df = bd.load_gold_h1(fifo)
    assert df.attrs["feed"] == "oanda_vendored"
    # Peer FIFO cache likewise degrades, never hangs.
    (tmp_path / "data").mkdir()
    os.mkfifo(tmp_path / "data" / "SILVER_H1_2y.csv")
    monkeypatch.setattr(bd, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(bd, "fetch_series_h1", lambda *a, **k: None)
    assert bd.load_peer_h1("silver") is None
    # Native FIFO candidate is not a file: TF missing, no hang.
    os.mkfifo(tmp_path / "MT5_XAUUSDm_H1_native.csv")
    assert nd.coverage_report(tmp_path, "XAUUSDm")["H1"].missing
    # Ingest loaders refuse a FIFO path loudly.
    with pytest.raises(ValueError):
        fx.load_histdata_m1(fifo)
    with pytest.raises(ValueError):
        fx.load_mt5_export_csv(fifo)


def test_refresh_must_be_exact_bool(tmp_path):
    p = tmp_path / "GCF.csv"
    _frame(pd.date_range("2024-01-01", periods=1500, freq="1h",
                         tz="UTC")).to_csv(p)
    for junk in ("false", 1, 0, None):
        with pytest.raises(ValueError, match="refresh"):
            bd.load_gold_h1(p, refresh=junk)
    assert bd.load_gold_h1(p, refresh=False).attrs["feed"] \
        == "gcf_cache"


def test_duplicate_header_cache_and_ingest_refused(tmp_path):
    p = tmp_path / "mt5.csv"
    p.write_text(
        "time,open,open,high,low,close,volume\n"
        "2025-01-06T00:00:00Z,100,999,101,99,100,1\n")
    with pytest.raises(ValueError, match="duplicate"):
        fx.load_mt5_export_csv(p)
    # Case-variant duplicate in an OHLC CSV is ambiguous too.
    q = tmp_path / "ohlc.csv"
    q.write_text(
        "ts,open,Open,high,low,close,volume\n"
        "2025-01-06T00:00:00Z,100,999,101,99,100,1\n"
        "2025-01-06T01:00:00Z,100,999,101,99,100,1\n")
    with pytest.raises(ValueError, match="duplicate"):
        mtf12.load_ohlc_csv(q)


# ------------------------------------------------ symbol canonical form
def test_symbol_canonicalization_exact_and_plain():
    assert fx.normalize_symbol("EUR/USD") == ("EURUSD", "EUR/USD")
    assert fx.normalize_symbol("eurusdm")[0] == "EURUSD"
    for junk in ("ЕURUSD", "EURUSD\u200b", "ＥＵＲＵＳＤ",
                 "EUR USD", "EURUSD1", ""):
        with pytest.raises((TypeError, ValueError)):
            fx.normalize_symbol(junk)
    # Lying subclass: value honest, upper()/format() traverse.
    with pytest.raises((TypeError, ValueError)):
        fx.normalize_symbol(_EvilStr("EURUSD"))
    with pytest.raises(ValueError):
        nd._validate_symbol(_EvilStr("XAUUSDm"))
    with pytest.raises(ValueError):
        nd._tf_candidates(_EvilStr("XAUUSDm"))
    assert bd.load_peer_h1(_EvilStr("silver")) is None
    # Respelled instrument is refused, not passed to the API
    # under a cache name that claims XAU_USD.
    with pytest.raises(ValueError):
        mtf.fetch_oanda_range("xau_usd", "H1",
                              "2025-01-02", "2025-01-01")
    with pytest.raises(ValueError):
        mtf._strict_granularity(_EvilStr("H1"))
    with pytest.raises(ValueError):
        fx.resample_bars(H1.assign(spread_price=0.1),
                         _EvilStr("H4"))


def test_peer_traversal_planted_file_not_served(tmp_path,
                                                monkeypatch):
    (tmp_path / "data").mkdir()
    _frame(pd.date_range("2024-01-01", periods=200, freq="1h",
                         tz="UTC")).to_csv(
        tmp_path / "planted_H1_2y.csv")
    monkeypatch.setattr(bd, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(bd, "fetch_series_h1", lambda *a, **k: None)
    assert bd.load_peer_h1(_EvilStr("silver")) is None


# ------------------------------------------------------ huge / junk
def test_huge_int_inputs_refused_not_overflow(tmp_path):
    p = tmp_path / "mt5.csv"
    p.write_text("time,open,high,low,close,volume,spread\n"
                 "2025-01-06T00:00:00Z,100,101,99,100,1,10\n")
    with pytest.raises(ValueError, match="point"):
        fx.load_mt5_export_csv(p, point=10 ** 400)
    ticks = pd.DataFrame(
        {"time": pd.date_range("2025-01-06", periods=2,
                               freq="1min", tz="UTC"),
         "bid": [100.0, 100.1], "ask": [100.2, 100.3]})
    with pytest.raises(ValueError, match="offset"):
        nd.build_bars_from_ticks(ticks, "H1", 10 ** 400)
    with pytest.raises(ValueError, match="bars_before"):
        mtf.fetch_ltf_window(pd.Timestamp("2025-01-06", tz="UTC"),
                             "M5", 10 ** 400, 1)
    # Lying float subclass point: exact type only.
    class EvilFloat(float):
        def __le__(self, other):
            return True

        def __ge__(self, other):
            return True

    with pytest.raises(ValueError, match="point"):
        fx.load_mt5_export_csv(p, point=EvilFloat(1e308))


def test_digits_ascii_measured():
    assert fx.digits_from_price_strings(["+1.08505"]) == 5
    with pytest.raises(ValueError):
        fx.digits_from_price_strings(["١.٠٨٥٠٥"])  # Arabic-Indic
    with pytest.raises(ValueError):
        fx.digits_from_price_strings(["1.08505e0", "inf.5"])


def test_dedupe_ticks_unhashable_junk_column():
    ticks = pd.DataFrame(
        {"time": pd.to_datetime(
            ["2025-01-06 00:00", "2025-01-06 00:00",
             "2025-01-06 00:01"], utc=True),
         "bid": [100.0, 100.0, 100.1], "ask": [100.2] * 3,
         "junk": [[1], [1], [2]]})
    out = nd.dedupe_ticks(ticks)
    assert len(out) == 2  # exact tick dupe dropped, no crash


# ------------------------------------------------------------ export
def _export_zip(tmp_path, manifest_text, members):
    zp = tmp_path / "exp.zip"
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", manifest_text)
        for name, content in members.items():
            z.writestr(name, content)
    return zp


# Honest EURUSD scale (data14a symbol-scale gate): 100-scale
# bars in an EURUSD member are foreign-scale, refused whole.
_ROWS = ("time,open,high,low,close,volume,real_volume,spread\n"
         + "".join(f"2025-01-06 {h:02d}:00:00+00:00,"
                   "1.08,1.09,1.07,1.085,1,0,10\n"
                   for h in range(5)))
_MANIFEST = {"symbols": {"EURUSD": {
    "broker_symbol": "EURUSDm", "point": 1e-5, "digits": 5,
    "bars": {"H1": {"count": 5}}}}}


def test_export_fx_manifest_bomb_dup_keys_extra_member(tmp_path):
    # Unlisted member for another pair: archive/manifest disagree.
    zp = _export_zip(tmp_path, json.dumps(_MANIFEST), {
        "mt5-EURUSDm-H1-x.csv": _ROWS,
        "mt5-GBPUSDm-H1-x.csv": _ROWS})
    with pytest.raises(ValueError, match="unlisted|extra|member"):
        fx.load_export_fx(zp)
    # Duplicate JSON keys: first record silently overwritten.
    dup = ('{"symbols": {"EURUSD": {"broker_symbol": "GBPUSDm",'
           ' "point": 1e-5, "digits": 5, "bars": {}},'
           ' "EURUSD": {"broker_symbol": "EURUSDm",'
           ' "point": 1e-5, "digits": 5,'
           ' "bars": {"H1": {"count": 5}}}}}')
    zp = _export_zip(tmp_path, dup,
                     {"mt5-EURUSDm-H1-x.csv": _ROWS})
    with pytest.raises(ValueError, match="duplicate"):
        fx.load_export_fx(zp)
    # Manifest decompression bomb: tiny zip, huge manifest.
    big = json.dumps({"symbols": {}, "pad": "x" * 5_000_000})
    zp = _export_zip(tmp_path, big, {})
    with pytest.raises(ValueError, match="manifest"):
        fx.load_export_fx(zp)
    # Honest export still loads.
    zp = _export_zip(tmp_path, json.dumps(_MANIFEST),
                     {"mt5-EURUSDm-H1-x.csv": _ROWS})
    frames, _man = fx.load_export_fx(zp)
    assert len(frames["EURUSD"]["H1"]) == 5


# ------------------------------------------- compose / merge / ticks
def test_resample_offgrid_and_merge_mismatch_refused():
    off = _frame(pd.date_range("2025-01-06 00:02", periods=24,
                               freq="5min", tz="UTC")) \
        .assign(spread_price=0.1)
    with pytest.raises(ValueError, match="grid|align"):
        fx.resample_bars(off, "H1")
    bid = H1
    ask = _frame(pd.date_range("2025-01-06", periods=360,
                               freq="5min", tz="UTC"), 100.2)
    with pytest.raises(ValueError, match="spacing|granularity|match"):
        fx.merge_bid_ask_bars(bid, ask)
    merged = fx.merge_bid_ask_bars(bid, _frame(H1.index, 100.2))
    assert len(merged) == len(H1)
    assert np.allclose(merged["spread_price"], 0.2)


def test_ticks_naive_clock_and_m1_proxy_shape():
    naive = pd.DataFrame(
        {"bid": [100.0, 100.1], "ask": [100.2, 100.3]},
        index=pd.date_range("2025-01-06", periods=2, freq="1min"))
    with pytest.raises(ValueError, match="tz|UTC|clock"):
        fx.bars_from_ticks(naive, "M5")
    # H1 bars labelled M1 mint no proxy ticks; naive neither.
    assert nd.ticks_from_m1(_frame(pd.date_range(
        "2025-01-06", periods=3, freq="1h", tz="UTC"))) == []
    assert nd.ticks_from_m1(_frame(pd.date_range(
        "2025-01-06", periods=3, freq="1min"))) == []
    honest = nd.ticks_from_m1(_frame(pd.date_range(
        "2025-01-06", periods=3, freq="1min", tz="UTC")))
    assert len(honest) == 12


def test_mtf12_epoch_ns_and_divergent_dupes(tmp_path):
    p = tmp_path / "ohlc.csv"
    ns = [int(pd.Timestamp("2025-01-06", tz="UTC").value),
          int(pd.Timestamp("2025-01-06 01:00", tz="UTC").value)]
    pd.DataFrame({"ts": ns, "open": [100, 100], "high": [101, 101],
                  "low": [99, 99], "close": [100, 100],
                  "volume": [1, 1]}).to_csv(p, index=False)
    assert len(mtf12.load_ohlc_csv(p)) == 0  # epoch ints not times
    pd.DataFrame(
        {"ts": ["2025-01-06T00:00:00Z"] * 2
         + ["2025-01-06T01:00:00Z"],
         "open": [100, 999, 100], "high": [101, 1000, 101],
         "low": [99, 998, 99], "close": [100, 999, 100],
         "volume": [1, 1, 1]}).to_csv(p, index=False)
    assert mtf12.load_ohlc_csv(p)["close"].tolist() == [100.0]


def test_composed_live_shape_rehearsal(tmp_path, monkeypatch):
    # Honest composed path: export ZIP -> canonical frames ->
    # validate -> resample, and native files at real TF spacing.
    zp = _export_zip(tmp_path, json.dumps(_MANIFEST),
                     {"mt5-EURUSDm-H1-x.csv": _ROWS})
    frames, _man = fx.load_export_fx(zp)
    h1 = frames["EURUSD"]["H1"]
    assert fx.validate_frame(h1, "H1")["ok"] is True
    for tf, freq in (("M1", "1min"), ("M5", "5min"),
                     ("M15", "15min"), ("M30", "30min"),
                     ("H1", "1h"), ("H4", "4h"), ("D1", "1D"),
                     ("W1", "7D")):
        # Gold-scale native tape (data14b scale gate).
        _frame(pd.date_range("2025-01-06", periods=60, freq=freq,
                             tz="UTC"), 2650.0) \
            .rename_axis("time").to_csv(
            tmp_path / f"MT5_XAUUSDm_{tf}_native.csv")
    _frame(pd.date_range("2020-01-01", periods=60, freq="MS",
                         tz="UTC"), 2650.0) \
        .rename_axis("time").to_csv(
        tmp_path / "MT5_XAUUSDm_MN1_native.csv")
    cov = nd.coverage_report(tmp_path, "XAUUSDm")
    assert all(not c.missing for c in cov.values()), {
        tf: c.error for tf, c in cov.items() if c.missing}
