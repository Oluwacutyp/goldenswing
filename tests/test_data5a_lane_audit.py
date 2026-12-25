"""Data round5 slice A: backtest data loaders / fx_ingest /
native+mtf loaders / cache-manifest-coverage / replay input.

Degenerate fail-open hunt: divergent duplicate prints, bytes
prices, granularity/symbol mismatch served as requested,
sparse-cache coverage lies, manifest count/symbol lies,
symlink write-through. Corrupt = absent or loud, never
tradeable.
"""
import json
import zipfile

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest import data as bd
from goldenswing.backtest import fx_ingest as fx
from goldenswing.backtest import mt5_fetch as mf
from goldenswing.backtest import mt5_native_data as nd
from goldenswing.backtest import mtf_data as mtf

IDX = pd.date_range("2026-01-05", periods=6, freq="1h", tz="UTC")
CLEAN = pd.DataFrame(
    {"open": [100.0] * 6, "high": [101.0] * 6, "low": [99.0] * 6,
     "close": [100.5] * 6, "volume": [1.0] * 6}, index=IDX)


def _frame(idx, price=100.0):
    return pd.DataFrame(
        {"open": price, "high": price + 1, "low": price - 1,
         "close": price, "volume": 1.0}, index=idx)


# ------------------------------------------------ divergent dupes
def test_divergent_duplicate_stamp_absent_everywhere():
    idx = pd.to_datetime(
        ["2026-01-05", "2026-01-05", "2026-01-06"], utc=True)
    f = _frame(idx)
    f.iloc[1] = [999.0, 1000.0, 998.0, 999.0, 1.0]
    # Neither print is trustworthy: stamp absent, sound bar kept.
    assert bd.clean_bars(f)["close"].tolist() == [100.0]
    assert fx._canonical(
        f.assign(spread_price=0.1))["close"].tolist() == [100.0]
    assert bd._clean_ohlcv(f)["close"].tolist() == [100.0]
    with pytest.raises(ValueError, match="divergent"):
        nd._normalize_bars(pd.DataFrame(
            {"time": ["2026-01-05", "2026-01-05"],
             "open": [100.0, 999.0], "high": [101.0, 1000.0],
             "low": [99.0, 998.0], "close": [100.0, 999.0]}), "x")
    # Identical duplicates still dedupe to one sound bar.
    same = pd.concat([CLEAN, CLEAN.iloc[[0]]])
    assert len(bd.clean_bars(same)) == 6
    assert len(fx._canonical(same.assign(spread_price=0.1))) == 6
    # Corrupt print beside a sound one: sound stands.
    mixed = _frame(idx)
    mixed.iloc[0] = [np.nan] * 5
    assert bd.clean_bars(mixed)["close"].tolist() == [100.0, 100.0]
    # Replay adapter inherits the gate.
    replay = fx.to_replay_frame(f.assign(spread_price=0.1))
    assert replay["close"].tolist() == [100.0]
    # Terminal rates: divergent stamp never written to cache.
    t0 = int(pd.Timestamp("2026-01-05", tz="UTC").timestamp())
    raw = pd.DataFrame({
        "time": [t0, t0, t0 + 3600],
        "open": [100.0, 999.0, 100.0],
        "high": [101.0, 1000.0, 101.0],
        "low": [99.0, 998.0, 99.0],
        "close": [100.0, 999.0, 100.0]})
    out = mf._sound_terminal_frame(raw, "rates")
    assert out["close"].tolist() == [100.0]
    # M1 proxy: divergent stamp mints no ticks; string price none.
    m1 = _frame(pd.to_datetime(
        ["2026-01-05 00:00", "2026-01-05 00:00"], utc=True))
    m1.iloc[1] = [999.0, 1000.0, 998.0, 999.0, 1.0]
    assert nd.ticks_from_m1(m1) == []
    s = _frame(IDX[:2]).astype(object)
    s[["open", "high", "low", "close"]] = "100"
    assert nd.ticks_from_m1(s) == []


def test_bytes_and_underscore_prices_absent():
    f = _frame(IDX[:2]).astype(object)
    f["open"] = [b"100", b"101"]
    f["close"] = [b"100", b"101"]
    assert len(bd.clean_bars(f)) == 0
    assert len(fx._canonical(f)) == 0
    got = nd._clean_numeric(pd.Series(
        [b"100", "1_000", "infinity", "100.5"], dtype=object))
    assert got.isna().tolist() == [True, True, True, False]


def test_one_future_bar_does_not_nuke_frame():
    f = pd.concat([CLEAN, _frame(pd.to_datetime(
        ["2200-01-01"], utc=True))])
    assert len(bd.clean_bars(f)) == 6


# ------------------------------------------- granularity mismatch
def test_h1_cache_and_fetch_spacing_proof(tmp_path, monkeypatch):
    # 1500 M1 bars in the GC=F H1 cache: not H1 history.
    p = tmp_path / "GCF.csv"
    _frame(pd.date_range("2026-01-01", periods=1500, freq="1min",
                         tz="UTC")).to_csv(p)
    df = bd.load_gold_h1(p)
    assert df.attrs["feed"] == "oanda_vendored"
    # Honest H1 cache still serves.
    _frame(pd.date_range("2024-01-01", periods=1500, freq="1h",
                         tz="UTC")).to_csv(p)
    df = bd.load_gold_h1(p)
    assert df.attrs["feed"] == "gcf_cache" and len(df) == 1500


def test_mtf_fetch_and_cache_granularity_and_hole(
        tmp_path, monkeypatch):
    monkeypatch.setattr(mtf, "_get", lambda *a, **k: {})
    monkeypatch.setattr(
        mtf, "normalize_oanda_candles",
        lambda payload: _frame(pd.date_range(
            "2026-01-01", periods=10, freq="4h", tz="UTC")))
    with pytest.raises(ValueError, match="granularity"):
        mtf.fetch_oanda_range("XAU_USD", "H1",
                              "2026-01-01", "2026-01-03")
    # Cache clustered at both ends, 2y interior hole: refetch.
    monkeypatch.setattr(mtf, "DATA_DIR", tmp_path)
    idx = pd.DatetimeIndex(
        list(pd.date_range("2024-01-01", periods=60, freq="1h",
                           tz="UTC"))
        + list(pd.date_range("2025-12-29", periods=60, freq="1h",
                             tz="UTC")))
    cp = mtf._cache_path("H1", "2024-01-01", "2026-01-01")
    _frame(idx).to_csv(cp)
    fresh = _frame(pd.date_range("2024-01-01", periods=200,
                                 freq="1h", tz="UTC"))
    monkeypatch.setattr(mtf, "fetch_oanda_range",
                        lambda *a, **k: fresh)
    out = mtf.load_oanda("H1", "2024-01-01", "2026-01-01")
    assert len(out) == 200


def test_fx_compose_resample_validate_spacing():
    m1 = _frame(pd.date_range("2026-01-05", periods=120,
                              freq="1min", tz="UTC")) \
        .assign(spread_price=0.1)
    with pytest.raises(ValueError, match="spacing"):
        fx.compose_method_frames(m1, "M5")  # M1 labelled M5
    frames = fx.compose_method_frames(m1, "M1")
    assert len(frames["M5"]) == 24
    b90 = _frame(pd.date_range("2026-01-05", periods=32,
                               freq="90min", tz="UTC")) \
        .assign(spread_price=0.1)
    with pytest.raises(ValueError, match="divide"):
        fx.resample_bars(b90, "H4")  # 90min does not compose H4
    one = _frame(IDX[:1]).assign(spread_price=0.1)
    assert fx.validate_frame(one, "D1")["ok"] is False
    h4 = _frame(pd.date_range("2026-01-05", periods=10, freq="4h",
                              tz="UTC")).assign(spread_price=0.1)
    assert fx.validate_frame(h4, "H1")["ok"] is False
    assert fx.validate_frame(h4, "H4")["ok"] is True


def test_point_magnitude_discipline(tmp_path):
    p = tmp_path / "mt5.csv"
    p.write_text(
        "time,open,high,low,close,volume,spread\n"
        "2026-01-05T00:00:00Z,100,101,99,100,1,10\n")
    with pytest.raises(ValueError, match="point"):
        fx.load_mt5_export_csv(p, point=1e-12)  # fake free spread
    out = fx.load_mt5_export_csv(p, point=0.001)
    assert out["spread_price"].iloc[0] == pytest.approx(0.01)


# ------------------------------------------------- manifest lies
def _export_zip(tmp_path, manifest, members):
    zp = tmp_path / "exp.zip"
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("manifest.json", json.dumps(manifest))
        for name, body in members.items():
            z.writestr(name, body)
    return zp


_ROWS = ("time,open,high,low,close,volume,spread\n"
         "2026-01-05T00:00:00Z,1.08,1.09,1.07,1.085,1,12\n"
         "2026-01-05T01:00:00Z,1.08,1.09,1.07,1.085,1,12\n")


def _manifest(**over):
    entry = {"broker_symbol": "EURUSDm", "point": 0.00001,
             "digits": 5,
             "bars": {"H1": {"count": 2,
                             "first": "2026-01-05T00:00:00+00:00",
                             "last": "2026-01-05T01:00:00+00:00"}}}
    entry.update(over)
    return {"symbols": {"EURUSD": entry}}


def test_export_fx_manifest_lies_refused(tmp_path):
    member = {"mt5-EURUSDm-H1-x.csv": _ROWS}
    frames, _ = fx.load_export_fx(
        _export_zip(tmp_path, _manifest(), member))
    assert len(frames["EURUSD"]["H1"]) == 2
    # Gold rides the same export: XAUUSDm is XAUUSD, not a pair
    # mismatch.
    gold = {"symbols": {"XAUUSD": {
        "broker_symbol": "XAUUSDm", "point": 0.001, "digits": 3,
        "bars": {"H1": {"count": 2}}}}}
    # Gold-scale rows (data14a): EURUSD-scale bars in the
    # XAUUSD member are foreign-scale, refused whole.
    gold_rows = ("time,open,high,low,close,volume,spread\n"
                 "2026-01-05T00:00:00Z,2650,2655,2645,2652,1,12\n"
                 "2026-01-05T01:00:00Z,2652,2657,2647,2654,1,12\n")
    frames, _ = fx.load_export_fx(_export_zip(
        tmp_path, gold, {"mt5-XAUUSDm-H1-x.csv": gold_rows}))
    assert len(frames["XAUUSD"]["H1"]) == 2
    # Another pair's bars keyed as EURUSD.
    bad = _manifest(broker_symbol="GBPUSDm")
    with pytest.raises(ValueError, match="not EURUSD"):
        fx.load_export_fx(_export_zip(
            tmp_path, bad, {"mt5-GBPUSDm-H1-x.csv": _ROWS}))
    # point/digits disagreement.
    with pytest.raises(ValueError, match="disagrees"):
        fx.load_export_fx(_export_zip(
            tmp_path, _manifest(point=0.001), member))
    # first/last lie.
    man = _manifest()
    man["symbols"]["EURUSD"]["bars"]["H1"]["last"] = \
        "2026-06-01T00:00:00+00:00"
    with pytest.raises(ValueError, match="manifest last"):
        fx.load_export_fx(_export_zip(tmp_path, man, member))
    # Mostly-corrupt member cleaning to fewer bars than count.
    corrupt = _ROWS + "junk,-1,-1,-1,-1,1,12\n"
    man = _manifest()
    man["symbols"]["EURUSD"]["bars"]["H1"]["count"] = 3
    with pytest.raises(ValueError, match="sound bars"):
        fx.load_export_fx(_export_zip(
            tmp_path, man, {"mt5-EURUSDm-H1-x.csv": corrupt}))
    # Count 0 with a member present.
    man = _manifest()
    man["symbols"]["EURUSD"]["bars"]["H1"] = {"count": 0}
    with pytest.raises(ValueError, match="count 0"):
        fx.load_export_fx(_export_zip(tmp_path, man, member))


def test_export_fx_directory_symlink_escape_refused(tmp_path):
    d = tmp_path / "expdir"
    d.mkdir()
    secret = tmp_path / "secret.csv"
    secret.write_text(_ROWS)
    (d / "manifest.json").write_text(json.dumps(_manifest()))
    (d / "mt5-EURUSDm-H1-x.csv").symlink_to(secret)
    with pytest.raises(ValueError, match="symlink"):
        fx.load_export_fx(d)


# ------------------------------------------ sparse cache coverage
def test_mt5_cache_sparse_or_unsorted_is_not_cover(tmp_path):
    start = pd.Timestamp("2024-01-01", tz="UTC")
    end = pd.Timestamp("2026-01-01", tz="UTC")
    bars = pd.DataFrame({
        "time": [start, end], "open": [100.0, 100.0],
        "high": [101.0, 101.0], "low": [99.0, 99.0],
        "close": [100.0, 100.0], "volume": [1.0, 1.0]})
    for tf in mf.REQUIRED_TFS:
        bars.to_csv(tmp_path / f"MT5_XAUUSDm_{tf}_native.csv",
                    index=False)
    pd.DataFrame({"time": [start, end], "bid": [100.0, 100.0],
                  "ask": [100.2, 100.2]}).to_csv(
        tmp_path / "MT5_XAUUSDm_ticks.csv", index=False)
    # Two bars spanning two years is not cover.
    assert mf._cache_covers(tmp_path, "XAUUSDm", start, end) is False
    assert mf._cache_covers_tick_window(tmp_path, "XAUUSDm") is None
    # Unsorted / duplicate / epoch-string stamps are not cover.
    p = tmp_path / "one.csv"
    bars.iloc[::-1].to_csv(p, index=False)
    assert mf._sound_cache_span(p, "bars", "H1") is None
    pd.concat([bars, bars.iloc[[0]]]).to_csv(p, index=False)
    assert mf._sound_cache_span(p, "bars", "H1") is None
    epoch = bars.copy()
    epoch["time"] = ["1704067200", "1735689600"]
    epoch.to_csv(p, index=False)
    assert mf._sound_cache_span(p, "bars", "H1") is None
    # Symlinked cache file is never served as cover.
    link = tmp_path / "link.csv"
    bars.to_csv(p, index=False)
    link.symlink_to(p)
    assert mf._sound_cache_span(link, "bars", "H1") is None


# ------------------------------------------------ symlink writes
def test_symlink_cache_never_written_through(tmp_path, monkeypatch):
    victim = tmp_path / "victim.txt"
    victim.write_text("VICTIM")
    # mtf load_oanda refresh: fetched bars returned, victim intact.
    monkeypatch.setattr(mtf, "DATA_DIR", tmp_path)
    cp = mtf._cache_path("H1", "2026-01-01", "2026-02-01")
    cp.symlink_to(victim)
    monkeypatch.setattr(
        mtf, "fetch_oanda_range",
        lambda *a, **k: _frame(pd.date_range(
            "2026-01-01", periods=10, freq="1h", tz="UTC")))
    out = mtf.load_oanda("H1", "2026-01-01", "2026-02-01",
                         refresh=True)
    assert len(out) == 10 and victim.read_text() == "VICTIM"
    # data cache write seam.
    link = tmp_path / "cache.csv"
    link.symlink_to(victim)
    bd._write_cache(CLEAN, link)
    assert victim.read_text() == "VICTIM"
    # Native loader: symlinked candidate file is missing data,
    # even when it aliases a sibling inside the data dir.
    real = tmp_path / "MT5_XAUUSDm_M1_native.csv"
    pd.DataFrame({"time": pd.date_range(
        "2026-01-05", periods=6, freq="1min", tz="UTC"),
        "open": 100.0, "high": 101.0,
                  "low": 99.0, "close": 100.0,
                  "volume": 1.0}).to_csv(real, index=False)
    (tmp_path / "MT5_XAUUSDm_H1_native.csv").symlink_to(real)
    cov = nd.coverage_report(tmp_path, "XAUUSDm")
    assert cov["H1"].missing is True
    assert cov["M1"].missing is False


def test_mt5_fetch_symlink_target_refused(tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("VICTIM")
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "MT5_XAUUSDm_ticks.csv").symlink_to(victim)

    class FakeMT5:
        COPY_TICKS_ALL = 3

        def initialize(self):
            return True

        def shutdown(self):
            pass

        def symbol_select(self, symbol, enable):
            return True

    with pytest.raises(mf.MT5Unavailable, match="symlink"):
        mf.fetch_mt5_native(
            "XAUUSDm", pd.Timestamp("2026-01-01", tz="UTC"),
            pd.Timestamp("2026-01-03", tz="UTC"), cache,
            mt5_module=FakeMT5())
    assert victim.read_text() == "VICTIM"
