"""Data round10 slice A audit: loaders fail closed on NEW shapes —
dotless-i/slashed-o/stroked-l/Armenian-o and separator/quoted/
bracket/combining/escape-encoded column twins, foreign-scale
bars under gold/peer/MTF/intel identities, an MTF cache serving
its still-forming bar, interior-hole caches, filename-claimed
granularity lies in intel csvs, page-callback mutation of an
already-validated MTF page, and secret leakage through
double-encoded/fullwidth/XML keys, private-key bodies, paths,
aggregate echoes and vendor-exception logs.  Honest gold/silver/
dollar, weekend gaps, exactly-14d holes, closed-bar boundaries
and CoW read-only frames still serve."""
from __future__ import annotations

import logging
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


def _fake_yf(monkeypatch, frame):
    fake = types.ModuleType("yfinance")
    fake.download = lambda *a, **k: frame.copy()
    monkeypatch.setitem(sys.modules, "yfinance", fake)


# ------------------------------------------------ respelled twins
TWINS = ["hıgh", "vølume", "cłose", "vołume", "օpen", "clօse",
         "\\u006fpen", "\\x6fpen", "=6Fpen", "%2525256fpen",
         "o.p.e.n", "o_p_e_n", "'open'", "[open]", "(open)",
         "open:", "open;", "open|", "open=", "loẃ", "/open"]


def test_new_respelled_twins_refused_everywhere(tmp_path):
    for col in TWINS:
        df = _frame()
        df[col] = 9999.0
        assert len(D.clean_bars(df)) == 0, col
        assert len(I.sound_bars(df)) == 0, col
        assert not MD._numeric_ohlcv(df), col
        with pytest.raises(ValueError):
            D._clean_ohlcv(df)
    # Intel CSV: separator/quoted twin beside the real column is
    # ambiguous tape, never dropped-then-served.
    for twin in ["o.p.e.n", "'open'", "[open]", "hıgh", "օpen"]:
        p = tmp_path / "oanda.csv"
        rows = [f"ts,open,{twin},high,low,close,volume"]
        rows += [f"{t.isoformat()},2000,9999,2001,1999,2000.5,10"
                 for t in IDX[:5]]
        p.write_text("\n".join(rows))
        with pytest.raises(ValueError):
            I._load_oanda(p)
    # Backtest cache CSV header twin, same shapes.
    for twin in ["hıgh", "օpen", "\\u006fpen"]:
        p = tmp_path / "cache.csv"
        rows = [f",open,high,{twin},low,close,volume"]
        rows += [f"{t.isoformat()},2000,2001,9999,1999,2000.5,10"
                 for t in IDX[:5]]
        p.write_text("\n".join(rows))
        with pytest.raises(ValueError, match="duplicate"):
            D._read_cache_csv(p)
    # Honest extras still serve.
    df = _frame()
    df["spread"] = 0.24
    df["atr14"] = 5.0
    assert len(D.clean_bars(df)) == 60
    assert len(I.sound_bars(df)) == 60
    assert MD._numeric_ohlcv(df)


# ------------------------------------------------ foreign scale
def test_foreign_scale_gold_cache_and_fetch_refused(
        tmp_path, monkeypatch):
    idx = pd.date_range("2024-01-01", periods=1500, freq="1h",
                        tz="UTC")
    for price in (1.08, 30.0):  # EURUSD-scale, silver-scale
        p = tmp_path / "gcf.csv"
        _frame(price, idx).to_csv(p)
        out = D.load_gold_h1(p)
        assert out.attrs["feed"] == "oanda_vendored", price
    # Honest gold cache (and the 50.0 band edge) still serves.
    for price in (2000.0, 50.0):
        p = tmp_path / "gcf.csv"
        _frame(price, idx).to_csv(p)
        out = D.load_gold_h1(p)
        assert out.attrs["feed"] == "gcf_cache", price
        assert len(out) == 1500
    # Fetch path: EUR-scale GC=F is no gold fetch.
    _fake_yf(monkeypatch, _frame(1.08, idx[:200]).rename(
        columns=str.title))
    with pytest.raises(RuntimeError):
        D.fetch_gold_h1(tmp_path / "fetch.csv")
    assert not (tmp_path / "fetch.csv").exists()


def test_foreign_scale_peer_fetch_and_cache_refused(
        tmp_path, monkeypatch):
    idx = pd.date_range("2024-01-01", periods=200, freq="1h",
                        tz="UTC")
    # Gold-scale bars fetched as silver: absent, never cached.
    _fake_yf(monkeypatch, _frame(2000.0, idx).rename(
        columns=str.title))
    assert D.fetch_series_h1("SI=F", tmp_path / "si.csv") is None
    assert not (tmp_path / "si.csv").exists()
    # Honest silver/dollar fetches still serve.
    _fake_yf(monkeypatch, _frame(30.0, idx).rename(
        columns=str.title))
    assert len(D.fetch_series_h1("SI=F", tmp_path / "si.csv")) == 200
    _fake_yf(monkeypatch, _frame(100.0, idx).rename(
        columns=str.title))
    assert len(D.fetch_series_h1("DX-Y.NYB",
                                 tmp_path / "dx.csv")) == 200
    # Gold-scale bars in the silver cache file: peer absent.
    (tmp_path / "data").mkdir()
    _frame(2000.0, idx).to_csv(
        tmp_path / "data" / "SILVER_H1_2y.csv")
    monkeypatch.setattr(D, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(D, "fetch_series_h1", lambda *a, **k: None)
    assert D.load_peer_h1("silver") is None
    _frame(30.0, idx).to_csv(tmp_path / "data" / "SILVER_H1_2y.csv")
    assert len(D.load_peer_h1("silver")) == 200


def test_foreign_scale_intel_and_mtf_refused(tmp_path, monkeypatch):
    p = tmp_path / "oanda.csv"
    rows = ["ts,open,high,low,close,volume"]
    rows += [f"{t.isoformat()},1.08,1.09,1.07,1.08,10"
             for t in IDX[:10]]
    p.write_text("\n".join(rows))
    with pytest.raises(ValueError):
        I._load_oanda(p)
    rows = ["ts,open,high,low,close,volume"]
    rows += [f"{t.isoformat()},2000,2001,1999,2000.5,10"
             for t in IDX[:10]]
    p.write_text("\n".join(rows))
    assert len(I._load_oanda(p)) == 10
    # MTF fetch: EUR-scale XAU_USD and gold-scale EUR_USD refuse;
    # honest scales serve.
    monkeypatch.setattr(M, "_get", lambda *a, **k: {})
    for inst, price in [("XAU_USD", 1.08), ("EUR_USD", 2000.0)]:
        monkeypatch.setattr(
            M, "normalize_oanda_candles",
            lambda payload, price=price: _frame(price))
        with pytest.raises(ValueError):
            M.fetch_oanda_range(inst, "H1")
    for inst, price in [("XAU_USD", 2000.0), ("EUR_USD", 1.08)]:
        monkeypatch.setattr(
            M, "normalize_oanda_candles",
            lambda payload, price=price: _frame(price))
        assert len(M.fetch_oanda_range(inst, "H1")) == 60


# ------------------------------------------------ forming / hole
def test_mtf_cache_never_serves_forming_bar(tmp_path, monkeypatch):
    monkeypatch.setattr(M, "DATA_DIR", tmp_path)
    now = pd.Timestamp.now(tz="UTC")
    start = (now - pd.Timedelta(days=10)).floor("D")
    end = (now + pd.Timedelta(days=1)).floor("D")
    last_open = now.floor("h")
    idx = pd.date_range(start, last_open, freq="1h")
    _frame(2000.0, idx).to_csv(M._cache_path(
        "H1", start.date().isoformat(), end.date().isoformat()))
    out = M.load_oanda("H1", start.date().isoformat(),
                       end.date().isoformat())
    assert len(out)
    assert out.index[-1] + pd.Timedelta(hours=1) <= \
        pd.Timestamp.now(tz="UTC")


def test_interior_hole_cache_not_served_as_history(
        tmp_path, monkeypatch):
    # 1500 H1 gold bars split by a 90-day hole: median spacing
    # still proves H1, the tape is not the claimed history.
    a = pd.date_range("2024-01-01", periods=750, freq="1h",
                      tz="UTC")
    b = pd.date_range(a[-1] + pd.Timedelta(days=90), periods=750,
                      freq="1h", tz="UTC")
    p = tmp_path / "gcf.csv"
    _frame(2000.0, a.append(b)).to_csv(p)
    assert D.load_gold_h1(p).attrs["feed"] == "oanda_vendored"
    # Exactly-14d hole (the MTF doctrine bound) and a weekend
    # gap still serve.
    for gap in (pd.Timedelta(days=3), pd.Timedelta(days=14)):
        b = pd.date_range(a[-1] + gap, periods=750, freq="1h",
                          tz="UTC")
        _frame(2000.0, a.append(b)).to_csv(p)
        out = D.load_gold_h1(p)
        assert out.attrs["feed"] == "gcf_cache", gap
        assert len(out) == 1500
    # Modes cache with a 30-day hole inside 15m tape: absent.
    m15a = pd.date_range("2026-01-05", periods=150, freq="15min",
                         tz="UTC")
    m15b = pd.date_range(m15a[-1] + pd.Timedelta(days=30),
                         periods=150, freq="15min", tz="UTC")
    mp = tmp_path / "modes.csv"
    _frame(2000.0, m15a.append(m15b)).to_csv(mp)
    assert MD._load_cached(mp, "15m", symbol="GC=F") is None
    _frame(2000.0, pd.date_range(
        "2026-01-05", periods=300, freq="15min",
        tz="UTC")).to_csv(mp)
    assert MD._load_cached(mp, "15m", symbol="GC=F") is not None


# ------------------------------------------------ granularity lie
def test_intel_filename_granularity_proven(tmp_path):
    # H1 bars in the M5-named file are not M5 tape.
    p = tmp_path / "OANDA_XAU_USD_M5_20260401_20261012.csv"
    rows = ["ts,open,high,low,close,volume"]
    rows += [f"{t.isoformat()},2000,2001,1999,2000.5,10"
             for t in IDX]
    p.write_text("\n".join(rows))
    with pytest.raises(ValueError):
        I._load_oanda(p)
    # Honest M5 tape in the M5 file serves.
    idx5 = pd.date_range("2026-01-05", periods=60, freq="5min",
                         tz="UTC")
    rows = ["ts,open,high,low,close,volume"]
    rows += [f"{t.isoformat()},2000,2001,1999,2000.5,10"
             for t in idx5]
    p.write_text("\n".join(rows))
    assert len(I._load_oanda(p)) == 60
    # Hourly epoch-ms rows in an M1 month file are not M1 tape.
    m1 = tmp_path / "m1"
    m1.mkdir()
    rows = ["timestamp,open,high,low,close"]
    rows += [f"{int(t.timestamp() * 1000)},2000,2001,1999,2000.5"
             for t in IDX]
    (m1 / "xauusd_bid_m1_2026_01.csv").write_text("\n".join(rows))
    with pytest.raises(ValueError):
        I._load_m1(m1, pd.Timestamp("2026-01-05", tz="UTC"),
                   pd.Timestamp("2026-01-08", tz="UTC"))
    idx1 = pd.date_range("2026-01-05", periods=60, freq="1min",
                         tz="UTC")
    rows = ["timestamp,open,high,low,close"]
    rows += [f"{int(t.timestamp() * 1000)},2000,2001,1999,2000.5"
             for t in idx1]
    (m1 / "xauusd_bid_m1_2026_01.csv").write_text("\n".join(rows))
    out = I._load_m1(m1, pd.Timestamp("2026-01-05", tz="UTC"),
                     pd.Timestamp("2026-01-08", tz="UTC"))
    assert len(out) == 60


# ------------------------------------------------ callback TOCTOU
def test_mtf_page_callback_cannot_rewrite_validated_page(
        monkeypatch):
    monkeypatch.setattr(M, "MAX_PER_REQUEST", 3)
    idx = pd.date_range("2026-01-05", periods=5, freq="1h",
                        tz="UTC")
    page1 = _frame(2000.0, idx[:3])
    calls = {"n": 0}

    def normalize(payload):
        calls["n"] += 1
        if calls["n"] == 1:
            return page1
        # The callback rewrites the already-validated first
        # page through its retained reference, then serves
        # the short second page.
        page1.iloc[:, :] = 9999.0
        return _frame(2000.0, idx[3:])

    monkeypatch.setattr(M, "_get", lambda *a, **k: {})
    monkeypatch.setattr(M, "normalize_oanda_candles", normalize)
    out = M.fetch_oanda_range("XAU_USD", "H1")
    assert len(out) == 5
    assert (out["close"] == 2000.5).all()


# ------------------------------------------------ secret leakage
def test_new_secret_shapes_redacted():
    leaks = [
        "t%256fken=supersecretvalue",
        "ｔｏｋｅｎ=supersecretvalue",
        "𝐭𝐨𝐤𝐞𝐧=supersecretvalue",
        "<token>supersecretvalue</token>",
        "token;supersecretvalue",
        "token|supersecretvalue",
        "api_key：supersecretvalue",
        "tօken=supersecretvalue",
        "t\\u006fken=supersecretvalue",
        # Provider-shaped fixtures are runtime-assembled so no literal
        # token shape sits in the repo for secret scanners to flag.
        "note " + "ya" + "29.AHES6ZRsecretvalue123456 end",
        ("note " + "S" + "G.abcdefghijklmnopqrstuv."
         "abcdefghijklmnopqrstuvwxyz0123456789ABC end"),
        "note " + "sh" + "pat_0123456789abcdef0123456789abcdef end",
        "note " + "py" + "pi-AgEIcHlwaS5vcmcsecretvalue end",
        "note " + "da" + "pi0123456789abcdef0123456789abcdef end",
    ]
    for text in leaks:
        assert "supersecretvalue" not in I.redact_secrets(text), text
        assert "secretvalue" not in I.redact_secrets(text), text
    pem = ("-----BEGIN OPENSSH PRIVATE KEY-----\n"
           "AAAAB3NzaC1secretline1\nsecretline2more\n"
           "-----END OPENSSH PRIVATE KEY-----")
    out = I.redact_secrets(pem)
    assert "secretline1" not in out and "secretline2" not in out
    # Honest text untouched, fullwidth honest text included.
    assert I.redact_secrets("open=2000 close=2000.5") == \
        "open=2000 close=2000.5"
    assert I.redact_secrets("ｇｏｌｄ held support") == \
        "ｇｏｌｄ held support"
    assert I.safe_text("token count rose", 4000) is not None


def test_secret_path_and_echoes_not_leaked(tmp_path, caplog):
    secret = "supersecretvalue"
    p = tmp_path / f"token={secret}.csv"
    p.write_text(",open,open,high,low,close,volume\n")
    with pytest.raises(ValueError) as exc:
        D._read_cache_csv(p)
    assert secret not in str(exc.value)
    with pytest.raises(ValueError) as exc:
        I._load_oanda(p)
    assert secret not in str(exc.value)
    with pytest.raises(ValueError) as exc:
        I._aggregate(_frame(), f"token={secret}", 60)
    assert secret not in str(exc.value)
    # Vendor exception carrying a credential must not ride the
    # loader's warning log into the record.
    fake = types.ModuleType("yfinance")

    def boom(*a, **k):
        raise RuntimeError(f"GET failed token={secret}")

    fake.download = boom
    with caplog.at_level(logging.WARNING):
        from unittest import mock
        with mock.patch.dict(sys.modules, {"yfinance": fake}):
            out = D.load_gold_h1(tmp_path / "absent.csv")
    assert out.attrs["feed"] == "oanda_vendored"
    assert secret not in caplog.text


# ------------------------------------------------ composed / CoW
def test_composed_honest_cow_scale_and_hole_controls(tmp_path):
    arr = np.tile([2000.0, 2001.0, 1999.0, 2000.5, 10.0], (60, 1))
    arr.flags.writeable = False
    with pd.option_context("mode.copy_on_write", True):
        honest = pd.DataFrame(
            arr, columns=["open", "high", "low", "close", "volume"],
            index=IDX)
        before = honest.to_numpy().tobytes()
        out = D.clean_bars(honest)
        assert len(out) == 60
        assert len(I.sound_bars(honest)) == 60
        out.iloc[0, 0] = -1.0
        assert honest.to_numpy().tobytes() == before
        twin = honest.copy()
        twin["hıgh"] = 9999.0
        assert len(D.clean_bars(twin)) == 0
        assert honest.to_numpy().tobytes() == before
    # Honest cache round-trip at gold scale serves byte-true.
    cp = tmp_path / "h.csv"
    D._write_cache(_frame(), cp)
    back = D.clean_bars(D._read_cache_csv(cp))
    assert back["close"].eq(2000.5).all()
