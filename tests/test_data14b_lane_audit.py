"""Data round14 slice B: MT5 native + MTF loader audit.

Fresh shapes beyond rounds 1-13: mixed-scale OHLC (silver
open/low under a gold close), respelled/invisible/encoded
identity-claim columns, currency/units/timezone claims in
native files, symbol-twin suffix doubling, volume-alias
dissent beside the exact column, fetch payload identity
dissent + extra page columns, secret-bearing filenames in
coverage provenance, symlinked-parent CSV reads, mixed
naive/aware stamp columns — and honest capitalized frames
and symbols surviving.
"""
import datetime as dt

import pandas as pd
import pytest

from goldenswing.backtest import mt5_native_data as nd
from goldenswing.backtest import mtf_data as mtf


def _bars(price=2600.0, n=48):
    idx = pd.date_range("2026-01-05", periods=n, freq="h",
                        tz="UTC")
    return pd.DataFrame(
        {"time": idx, "open": [price] * n,
         "high": [price + 1] * n, "low": [price - 1] * n,
         "close": [price] * n, "volume": [10.0] * n})


def _ticks(n=5, bid=2600.0):
    return pd.DataFrame(
        {"time": pd.date_range("2026-01-05", periods=n,
                               freq="s", tz="UTC"),
         "bid": [bid] * n, "ask": [bid + 0.2] * n,
         "volume": [1.0] * n})


# ------------------------------------------- mixed-scale tape
def test_mixed_scale_ohlc_refused_native_and_mtf(tmp_path):
    f = _bars()
    f["open"] = 30.0   # silver open/low, gold close/high
    f["low"] = 29.0
    f.to_csv(tmp_path / "MT5_XAUUSDm_H1_native.csv",
             index=False)
    cov = nd.coverage_report(tmp_path)
    assert cov["H1"].missing and "scale" in cov["H1"].error
    idx = pd.date_range("2026-01-05", periods=12, freq="h",
                        tz="UTC")
    g = pd.DataFrame({"open": 30.0, "high": 2601.0,
                      "low": 29.0, "close": 2600.0,
                      "volume": 10.0}, index=idx)
    assert not mtf._scale_ok(g, "XAU_USD")
    g[["open", "low"]] = [2600.0, 2599.0]
    assert mtf._scale_ok(g, "XAU_USD")


def test_foreign_family_scale_gaps():
    gold = [2600.0]
    for sym in ("AUDJPY", "EURCHF", "US100", "UK100",
                "JP225", "SOLUSD", "XRPUSD"):
        assert not nd._scale_ok_symbol(gold, sym), sym
    idx = pd.date_range("2026-01-05", periods=12, freq="h",
                        tz="UTC")
    g = pd.DataFrame({"open": 2600.0, "high": 2601.0,
                      "low": 2599.0, "close": 2600.0,
                      "volume": 10.0}, index=idx)
    for inst in ("GOLD_USD", "SILVER_USD", "UK100_GBP",
                 "EU50_EUR", "AU200_AUD", "HK33_HKD"):
        # GOLD_USD is gold's own name: gold scale serves;
        # the rest are foreign identities at gold scale.
        assert mtf._scale_ok(g, inst) is (inst == "GOLD_USD"), \
            inst
    silver = g.copy()
    silver[["open", "high", "low", "close"]] = \
        [30.0, 30.1, 29.9, 30.0]
    assert not mtf._scale_ok(silver, "GOLD_USD")
    assert mtf._scale_ok(silver, "SILVER_USD")


# --------------------------------- respelled claim columns
@pytest.mark.parametrize("name", [
    "sym\u200bbol", "symb\u043el", "%73ymbol", "symbol.",
    "ticker\ufeff", "instrum\u200bent", "curr\u200bency",
    "units\u200b", "time\u200bzone",
])
def test_respelled_claim_column_judged_bars(tmp_path, name):
    f = _bars()
    value = {"curr\u200bency": "EUR", "units\u200b": "cents",
             "time\u200bzone": "EST"}.get(name, "EURUSD")
    f[name] = value
    f.to_csv(tmp_path / "MT5_XAUUSDm_H1_native.csv",
             index=False)
    cov = nd.coverage_report(tmp_path)
    assert cov["H1"].missing, name


@pytest.mark.parametrize("col,value", [
    ("currency", "EUR"), ("units", "cents"),
    ("timezone", "EST"), ("tz", "EST"),
])
def test_native_claim_columns_refused(tmp_path, col, value):
    f = _bars()
    f[col] = value
    f.to_csv(tmp_path / "MT5_XAUUSDm_H1_native.csv",
             index=False)
    assert nd.coverage_report(tmp_path)["H1"].missing
    t = _ticks()
    t[col] = value
    t.to_csv(tmp_path / "MT5_XAUUSDm_ticks.csv", index=False)
    with pytest.raises(ValueError):
        nd.load_native_ticks(tmp_path)


def test_native_honest_claim_columns_survive(tmp_path):
    f = _bars()
    f["symbol"] = "XAUUSDm"
    f["currency"] = "USD"
    f["units"] = "USD"
    f["timezone"] = "UTC"
    f["currency_pair"] = "XAUUSD"  # honest extra, not a claim
    f.to_csv(tmp_path / "MT5_XAUUSDm_H1_native.csv",
             index=False)
    assert not nd.coverage_report(tmp_path)["H1"].missing


def test_symbol_dissent_beside_exact_refused():
    f = _bars()
    f["symbol"] = "XAUUSDm"
    f["instrument"] = "EURUSD"
    with pytest.raises(ValueError):
        nd._normalize_bars(f, "x")
    f["instrument"] = "XAUUSD"
    assert len(nd._normalize_bars(f, "x")) == 48


# ------------------------------------------- symbol twins
@pytest.mark.parametrize("value", [
    "XAUUSDmm", "X\u0410UUSDm", "%58AUUSDm",
    "\uff38\uff21\uff35\uff35\uff33\uff24\uff4d",
    "XAUUSDmEURUSD",
])
def test_symbol_twin_claims_refused(value):
    df = pd.DataFrame({"symbol": [value]})
    assert not nd._symbol_claim_ok(df, "XAUUSDm"), value


@pytest.mark.parametrize("value", [
    "XAUUSDm", "XAUUSD", "xauusdm", "XAU-USD-m", "GOLD",
    "GOLDm", " XAUUSDm ",
])
def test_symbol_honest_claims_survive(value):
    df = pd.DataFrame({"symbol": [value]})
    assert nd._symbol_claim_ok(df, "XAUUSDm"), value


# ---------------------------------- honest capitalized frames
def test_capitalized_native_bars_and_ticks_survive(tmp_path):
    _bars().rename(columns=str.title).to_csv(
        tmp_path / "MT5_XAUUSDm_H1_native.csv", index=False)
    cov = nd.coverage_report(tmp_path)
    assert not cov["H1"].missing, cov["H1"].error
    _ticks().rename(columns=str.title).to_csv(
        tmp_path / "MT5_XAUUSDm_ticks.csv", index=False)
    assert len(nd.load_native_ticks(tmp_path)) == 5


def test_capitalized_inmemory_ticks_survive():
    t = pd.DataFrame(
        {"Time": pd.date_range("2026-01-05", periods=10,
                               freq="min", tz="UTC"),
         "Bid": [2600.0] * 10, "Ask": [2600.2] * 10,
         "Volume": [1.0] * 10})
    bars = nd.build_bars_from_ticks(t, "M5")
    assert len(bars) == 2 and bars["close"].iloc[0] == 2600.0
    assert len(nd.dedupe_ticks(t)) == 10
    assert "bid" in nd.dedupe_ticks(t).columns


def test_mt5_tick_volume_only_bars_carry_volume(tmp_path):
    f = _bars().drop(columns=["volume"])
    f["tick_volume"] = 7.0
    f["real_volume"] = 3.0
    out = nd._normalize_bars(f, "x")
    assert out["volume"].iloc[0] == 7.0
    assert out["real_volume"].iloc[0] == 3.0


# ------------------------------------- volume-alias dissent
def test_volume_alias_dissent_absent_not_exact_served():
    f = _bars()
    f["tick_volume"] = 99999.0
    out = nd._normalize_bars(f, "x")
    assert out["volume"].isna().all()
    t = pd.DataFrame(
        {"time": pd.date_range("2026-01-05", periods=10,
                               freq="min", tz="UTC"),
         "bid": [2600.0] * 10, "ask": [2600.2] * 10,
         "volume": [1.0] * 10, "tick_volume": [999.0] * 10})
    bars = nd.build_bars_from_ticks(t, "M5")
    assert bars["volume"].iloc[0] == 0.0
    ded = nd.dedupe_ticks(t)
    assert (ded["volume"] == 0.0).all()
    t["tick_volume"] = 1.0  # agreeing alias: honest
    assert nd.build_bars_from_ticks(
        t, "M5")["volume"].iloc[0] == 5.0


# --------------------------------- fetch payload identity
def _page(price=2600.0):
    idx = pd.date_range("2026-01-05", periods=12, freq="h",
                        tz="UTC")
    return pd.DataFrame(
        {"open": price, "high": price + 1, "low": price - 1,
         "close": price, "volume": 10.0}, index=idx)


def test_fetch_payload_identity_dissent_refused(monkeypatch):
    monkeypatch.setattr(
        mtf, "_get",
        lambda path, params: {"instrument": "EUR_USD",
                              "granularity": "H1",
                              "candles": []})
    monkeypatch.setattr(mtf, "normalize_oanda_candles",
                        lambda payload: _page())
    with pytest.raises(ValueError):
        mtf.fetch_oanda_range("XAU_USD", "H1",
                              "2026-01-05", "2026-01-06")
    monkeypatch.setattr(
        mtf, "_get",
        lambda path, params: {"instrument": "XAU_USD",
                              "granularity": "H4",
                              "candles": []})
    with pytest.raises(ValueError):
        mtf.fetch_oanda_range("XAU_USD", "H1",
                              "2026-01-05", "2026-01-06")
    monkeypatch.setattr(
        mtf, "_get",
        lambda path, params: {"instrument": "XAU_USD",
                              "granularity": "H1",
                              "candles": []})
    out = mtf.fetch_oanda_range("XAU_USD", "H1",
                                "2026-01-05", "2026-01-06")
    assert len(out) == 12


@pytest.mark.parametrize("extra,value", [
    ("sym\u200bbol", "EURUSD"), ("currency", "EUR"),
    ("api_key", "SECRETVALUE123"), ("Close", 30.0),
])
def test_fetch_page_extra_columns_refused(monkeypatch, extra,
                                          value):
    page = _page()
    page[extra] = value
    monkeypatch.setattr(mtf, "_get", lambda p, pr: {})
    monkeypatch.setattr(mtf, "normalize_oanda_candles",
                        lambda payload: page)
    with pytest.raises(ValueError):
        mtf.fetch_oanda_range("XAU_USD", "H1",
                              "2026-01-05", "2026-01-06")


def test_mtf_cache_respelled_claim_refetches(monkeypatch,
                                             tmp_path):
    # A cache whose claim column is invisible-dressed must
    # not serve; it refetches (here: fetch raises no-data).
    monkeypatch.setattr(mtf, "DATA_DIR", tmp_path)
    start, end = "2026-01-01", "2026-01-20"
    cp = mtf._cache_path("H1", start, end)
    idx = pd.date_range("2026-01-01", periods=24 * 19,
                        freq="h", tz="UTC")
    f = pd.DataFrame(
        {"open": 2600.0, "high": 2601.0, "low": 2599.0,
         "close": 2600.0, "volume": 10.0,
         "sym\u200bbol": "EURUSD"}, index=idx)
    f.to_csv(cp)
    monkeypatch.setattr(
        mtf, "fetch_oanda_range",
        lambda *a, **k: (_ for _ in ()).throw(
            RuntimeError("refetch")))
    with pytest.raises(RuntimeError, match="refetch"):
        mtf.load_oanda("H1", start, end)


# ------------------------------------------- secret leaks
def test_coverage_source_filename_secret_redacted(tmp_path):
    _bars().to_csv(
        tmp_path
        / "MT5_XAUUSDm_H1_native_api_key=SECRETVALUE123.csv",
        index=False)
    cov = nd.coverage_report(tmp_path)
    assert not cov["H1"].missing
    assert "SECRETVALUE123" not in (cov["H1"].source or "")


def test_read_csv_bytes_symlinked_parent_refused(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    (real / "f.csv").write_text("a,b\n1,2\n")
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError):
        nd._read_csv_bytes(link / "f.csv", "f.csv", 1000)
    assert nd._read_csv_bytes(real / "f.csv", "f.csv", 1000)


# ------------------------------------------- tz dress
def test_mixed_naive_aware_stamps_naive_absent():
    vals = [dt.datetime(2026, 1, 5, 2,
                        tzinfo=dt.timezone(
                            dt.timedelta(hours=2))),
            dt.datetime(2026, 1, 5, 1)]
    out = nd._parse_times(pd.Series(vals, dtype=object))
    assert out.iloc[0] == pd.Timestamp("2026-01-05", tz="UTC")
    assert pd.isna(out.iloc[1])
    strs = ["2026-01-05T02:00:00+02:00",
            "2026-01-05 01:00:00"]
    out = nd._parse_times(pd.Series(strs))
    assert pd.isna(out.iloc[1])
    # Uniform naive (broker stamps) and uniform aware survive.
    naive = ["2026-01-05 00:00:00", "2026-01-05 01:00:00"]
    assert nd._parse_times(pd.Series(naive)).notna().all()
    aware = ["2026-01-05T02:00:00+02:00",
             "2026-01-05T03:00:00+02:00"]
    assert nd._parse_times(pd.Series(aware)).notna().all()
