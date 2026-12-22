"""Data round12 slice A audit: loaders fail closed on NEW shapes —
plain-English/wrapper/nested/encoded column twins (first_price,
bar_open, data.open, tuple-nested, reversed/rot13/base64/hex),
filename granularity in yfinance/plain-English spellings and
foreign-instrument filename claims, foreign-instrument scale
bands on intel/MTF/fetch surfaces, and wrapper-dressed secret
keys.  Honest extras (open_interest, vwap, mid_price, bid_price,
tick_volume), honest gold filenames and honest prose still serve.
Secret fixtures are assembled at runtime."""
from __future__ import annotations

import base64
import codecs
import sys
import types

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


def _csv(path, frame):
    rows = ["ts,open,high,low,close,volume"]
    rows += [
        f"{t.isoformat()},{r.open},{r.high},{r.low},{r.close},"
        f"{r.volume}" for t, r in frame.iterrows()]
    path.write_text("\n".join(rows))


# ------------------------------------------- plain-English twins
TWINS = [
    "first_price", "first_print", "last_print", "bar_open",
    "candle_open", "bar_close", "open_value", "close_value",
    "high_value", "low_value", "max_price", "min_price",
    "qty", "quantity", "volume_traded", "traded_volume",
    "trade_volume",
    # Wrapper/nested vocabulary: the bar name wearing a
    # container/instrument/currency wrapper is one identity.
    "data.open", "bar[open]", "ohlcv_open", "quote_close",
    "payload.high", "xauusd_open", "gold_close", "open_usd",
    "usd_close", "price_open", "open (usd)",
    # Encoded twins modes already refused (feed11b) while the
    # backtest/intel loaders served them beside the plain print.
    "nepo", "esolc", "hgih", "emulov",
    codecs.encode("open", "rot13"),
    codecs.encode("close", "rot13"),
    base64.b64encode(b"open").decode(),
    base64.b64encode(b"close").decode(),
    base64.b64encode(b"volume").decode(),
    "6f70656e",  # hex "open"
    "\\U0000006fpen", "%u006fpen",
]


def test_plain_english_wrapper_encoded_twins_refused(tmp_path):
    for col in TWINS:
        df = _frame()
        df[col] = 9999.0
        assert len(D.clean_bars(df)) == 0, col
        assert len(I.sound_bars(df)) == 0, col
        assert not MD._numeric_ohlcv(df), col
        with pytest.raises(ValueError):
            D._clean_ohlcv(df)
    # Tuple-nested labels: ("open", "x") / ("data", "open")
    # beside the plain columns is the same ambiguous tape.
    for col in [("open", "x"), ("data", "open"),
                ("ohlc", "close")]:
        df = _frame()
        df[col] = 9999.0
        assert len(D.clean_bars(df)) == 0, col
        assert len(I.sound_bars(df)) == 0, col
        assert not MD._numeric_ohlcv(df), col
    # Duplicate twins of a kept extra: spread beside spreads /
    # spread_price, bid beside bid_price — which print is the
    # measurement is ambiguous, never first-wins.
    for pair in [("spread", "spreads"),
                 ("spread", "spread_price"),
                 ("bid", "bid_price"), ("ask", "ask_price")]:
        df = _frame()
        df[pair[0]] = 0.24
        df[pair[1]] = 9999.0
        assert len(D.clean_bars(df)) == 0, pair
        assert len(I.sound_bars(df)) == 0, pair
    # CSV header dress of the same shapes (intel + cache).
    for twin in ["first_price", "data.open", "nepo", "qty"]:
        p = tmp_path / "oanda.csv"
        rows = [f"ts,open,{twin},high,low,close,volume"]
        rows += [f"{t.isoformat()},2000,9999,2001,1999,2000.5,10"
                 for t in IDX[:5]]
        p.write_text("\n".join(rows))
        with pytest.raises(ValueError):
            I._load_oanda(p)
        p2 = tmp_path / "cache.csv"
        rows = [f",open,high,{twin},low,close,volume"]
        rows += [f"{t.isoformat()},2000,2001,9999,1999,2000.5,10"
                 for t in IDX[:5]]
        p2.write_text("\n".join(rows))
        with pytest.raises(ValueError, match="duplicate"):
            D._read_cache_csv(p2)
    # Distinct measurements still serve.
    df = _frame()
    for col in ("open_interest", "vwap", "mid_price",
                "typical_price", "bid_price", "ask_price",
                "tick_volume", "real_volume", "spread",
                "atr14", "ema200", "high_low_range",
                "close_to_close", "volume_profile"):
        df[col] = 1.0
    assert len(D.clean_bars(df)) == 60
    assert len(I.sound_bars(df)) == 60
    assert MD._numeric_ohlcv(df)


# --------------------------------- filename identity claims
def test_filename_granularity_and_instrument_claims(tmp_path):
    # yfinance/plain-English granularity spellings: H1 bars are
    # not 15m/daily/hourly-claimed tape however spelled.
    for name in ["x_15m.csv", "x_5m.csv", "x_30m.csv",
                 "x_1m.csv", "x_240m.csv",
                 "x_1440m.csv", "x_1d.csv", "x_daily.csv",
                 "x_weekly.csv", "x_15minute.csv",
                 "x_240minute.csv", "x_4hr.csv"]:
        q = tmp_path / name
        _csv(q, _frame())
        with pytest.raises(ValueError):
            I._load_oanda(q)
    # 60m/1hr/hourly claims ARE H1: honest H1 bars serve.
    for name in ["x_60min.csv", "x_60m.csv", "x_1hr.csv",
                 "x_1h.csv", "x_hourly.csv",
                 "x_H1.csv"]:
        q = tmp_path / name
        _csv(q, _frame())
        assert len(I._load_oanda(q)) == 60, name
    idx15 = pd.date_range("2026-01-05", periods=60, freq="15min",
                          tz="UTC")
    q = tmp_path / "x_15m.csv"
    _csv(q, _frame(2000.0, idx15))
    assert len(I._load_oanda(q)) == 60
    # Foreign-instrument filename claim: gold-scale bars in an
    # EURUSD/silver/BTC-named file are not the gold tape this
    # loader serves, and gold names still serve.
    for name in ["EURUSD_H1.csv", "EUR_USD_H1.csv",
                 "XAG_USD_H1.csv", "silver_H1.csv",
                 "BTC_USD_H1.csv", "GBPJPY_H1.csv",
                 "eurusd.csv"]:
        q = tmp_path / name
        _csv(q, _frame())
        with pytest.raises(ValueError):
            I._load_oanda(q)
    for name in ["OANDA_XAU_USD_H1_20241001_20261012.csv",
                 "xauusd_H1.csv", "gold_H1.csv", "oanda.csv"]:
        q = tmp_path / name
        _csv(q, _frame())
        assert len(I._load_oanda(q)) == 60, name


# --------------------------------------- foreign instruments
def test_foreign_instrument_scale_bands(tmp_path, monkeypatch):
    # Intel scale judge: gold-scale prices under crosses,
    # platinum/palladium, indices and single stocks are
    # another series dressed as that instrument.
    for sym in ["EURGBP", "XPTUSD", "XPDUSD", "GER40", "DAX",
                "JP225", "FTSE", "AAPL",
                "MSFT", "NVDA", "TSLA", "USDTRY", "USDZAR",
                "COPPER", "NATGAS"]:
        assert not I.symbol_scale_ok(sym, 3900.0), sym
    assert I.symbol_scale_ok("EURGBP", 0.85)
    assert I.symbol_scale_ok("XPTUSD", 1050.0)
    assert I.symbol_scale_ok("GER40", 24000.0)
    assert I.symbol_scale_ok("US500", 6000.0)
    assert not I.symbol_scale_ok("US500", 390.0)
    assert I.symbol_scale_ok("AAPL", 250.0)
    assert I.symbol_scale_ok("XAUUSD", 3900.0)
    # A mid-tape splice inside a judged foreign tape is not
    # coherent tape either.
    fx = pd.DataFrame(
        {"open": 0.85, "high": 0.86, "low": 0.84,
         "close": 0.855, "volume": 10.0}, index=IDX[:30])
    splice = pd.concat([fx, _frame(3900.0, IDX[30:])])
    assert not I.tape_coherent(splice, "EURGBP")
    # MTF fetch: gold bars under EUR_GBP / GBP_JPY / XPT_USD /
    # BTC_USD / oil / index identities are refused.
    monkeypatch.setattr(M, "_get", lambda *a, **k: {})
    monkeypatch.setattr(M, "normalize_oanda_candles",
                        lambda payload: _frame(3900.0))
    for inst in ["EUR_GBP", "GBP_JPY", "XPT_USD", "BTC_USD",
                 "BCO_USD", "WTICO_USD", "DE30_EUR",
                 "SPX500_USD", "JP225_USD", "USD_TRY"]:
        with pytest.raises(ValueError):
            M.fetch_oanda_range(inst, "H1")
    fx = pd.DataFrame(
        {"open": 0.85, "high": 0.86, "low": 0.84,
         "close": 0.855, "volume": 10.0}, index=IDX)
    monkeypatch.setattr(M, "normalize_oanda_candles",
                        lambda payload: fx)
    assert len(M.fetch_oanda_range("EUR_GBP", "H1")) == 60
    # All-corrupt page is absent tape, never a crash.
    monkeypatch.setattr(M, "normalize_oanda_candles",
                        lambda payload: _frame(-5.0))
    assert len(M.fetch_oanda_range("XAU_USD", "H1")) == 0
    # Peer/series fetch: gold bars under an FX/oil/index/stock
    # yfinance symbol are absent and never cached.
    idx = pd.date_range("2024-01-01", periods=200, freq="1h",
                        tz="UTC")
    fake = types.ModuleType("yfinance")
    fake.download = lambda *a, **k: _frame(
        3900.0, idx).rename(columns=str.title)
    monkeypatch.setitem(sys.modules, "yfinance", fake)
    for sym in ["EURUSD=X", "CL=F", "PL=F", "ES=F", "^GSPC",
                "BTC-USD", "AAPL", "JPY=X", "HG=F"]:
        cache = tmp_path / "peer.csv"
        assert D.fetch_series_h1(sym, cache) is None, sym
        assert not cache.exists(), sym
        assert not MD._scale_ok(_frame(3900.0), sym), sym
    fake.download = lambda *a, **k: _frame(
        1.08, idx).rename(columns=str.title)
    assert len(D.fetch_series_h1(
        "EURUSD=X", tmp_path / "eur.csv")) == 200


# --------------------------------------------- secret dress
def test_wrapper_dressed_secret_keys_redacted():
    secret = "super" + "secret" + "value123"
    leaks = [
        f"**token** {secret}",
        f"`token`: {secret}",
        f"[token] {secret}",
        f"(token) {secret}",
        f"token equals {secret}",
        f"token => {secret}",
        f"token:: {secret}",
        f"the password is set to {secret}",
        f"password set to {secret}",
        f"access-key-id: {secret}",
        f"secret-key-id={secret}",
        f"token (secret): {secret}",
        f"__password__ {secret}",
    ]
    for text in leaks:
        assert secret not in I.redact_secrets(text), text
    # Honest prose untouched.
    assert I.redact_secrets("token count rose") == \
        "token count rose"
    assert I.redact_secrets("access key id count rose") == \
        "access key id count rose"
    assert I.safe_text("daily token volume rose", 4000) \
        is not None


# --------------------------------------------- composed honest
def test_composed_honest_loader_path(tmp_path, monkeypatch):
    df = _frame()
    df["open_interest"] = 12345.0
    df["vwap"] = 2000.25
    assert len(D.clean_bars(df)) == 60
    assert len(I.sound_bars(df)) == 60
    cp = tmp_path / "h.csv"
    D._write_cache(_frame(), cp)
    back = D.clean_bars(D._read_cache_csv(cp))
    assert back["close"].eq(2000.5).all()
    ip = tmp_path / "OANDA_XAU_USD_H1_20241001_20261012.csv"
    _csv(ip, _frame())
    assert len(I._load_oanda(ip)) == 60
    monkeypatch.setattr(M, "_get", lambda *a, **k: {})
    monkeypatch.setattr(M, "normalize_oanda_candles",
                        lambda payload: _frame())
    assert len(M.fetch_oanda_range("XAU_USD", "H1")) == 60
