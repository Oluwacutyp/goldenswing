"""Data round11 slice A audit: loaders fail closed on NEW shapes —
synonym/small-caps/plural/mangled column twins, bimodal foreign
splices hiding behind a gold median, intel interior holes, M1
month-file identity lies, filename granularity claims in new
positions/spellings, forming/future bars in intel files, MTF
fetch holes, truncated gold/peer fetches, mixed-encoding and
synonym-key secret leakage, and frame-identity subclass/lying
label/array dress.  Honest gold/silver, weekend gaps, closed
bars, distinct extras (spread/tick_volume/bid/ask) and CoW
frames still serve."""
from __future__ import annotations

import sys
import types

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest import data as D
from goldenswing.backtest import mtf_data as M
from goldenswing.frame_identity import (
    arrays_content_key,
    frame_content_key,
    frames_content_key,
)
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


def _csv(path, frame, ts_name="ts"):
    rows = [f"{ts_name},open,high,low,close,volume"]
    rows += [
        f"{t.isoformat()},{r.open},{r.high},{r.low},{r.close},"
        f"{r.volume}" for t, r in frame.iterrows()]
    path.write_text("\n".join(rows))


# ------------------------------------------------ synonym twins
TWINS = ["o", "h", "l", "c", "v", "vol", "open_price", "opening",
         "close_price", "closing", "adj_close", "adjclose",
         "last_price", "price", "bid_open", "ask_close",
         "highest", "lowest", "opens", "closes", "volumes",
         "open.1", "close.2", "ᴏᴘᴇɴ", "ᴄʟᴏꜱᴇ", "ʜɪɢʜ"]


def test_synonym_twins_refused_everywhere(tmp_path):
    for col in TWINS:
        df = _frame()
        df[col] = 9999.0
        assert len(D.clean_bars(df)) == 0, col
        assert len(I.sound_bars(df)) == 0, col
        assert not MD._numeric_ohlcv(df), col
        with pytest.raises(ValueError):
            D._clean_ohlcv(df)
    for twin in ["o", "open_price", "adj_close", "ᴏᴘᴇɴ"]:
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
    # Distinct measurements are not twins: they still serve.
    df = _frame()
    df["spread"] = 0.24
    df["tick_volume"] = 42.0
    df["real_volume"] = 7.0
    df["bid"] = 1999.9
    df["ask"] = 2000.1
    df["atr14"] = 5.0
    assert len(D.clean_bars(df)) == 60
    assert len(I.sound_bars(df)) == 60
    assert MD._numeric_ohlcv(df)


# ------------------------------------------------ foreign splice
def test_bimodal_foreign_splice_not_masked_by_median(
        tmp_path, monkeypatch):
    idx = pd.date_range("2024-01-01", periods=1500, freq="1h",
                        tz="UTC")
    # 700 EUR-scale bars spliced into 800 gold bars: the median
    # close is gold, the tape is not gold history.
    mix = pd.concat([_frame(1.08, idx[:700]),
                     _frame(2000.0, idx[700:])])
    p = tmp_path / "gcf.csv"
    mix.to_csv(p)
    assert D.load_gold_h1(p).attrs["feed"] == "oanda_vendored"
    _frame(2000.0, idx).to_csv(p)
    assert D.load_gold_h1(p).attrs["feed"] == "gcf_cache"
    # Intel gold file, same splice.
    ip = tmp_path / "oanda.csv"
    _csv(ip, pd.concat([_frame(1.08, IDX[:25]),
                        _frame(2000.0, IDX[25:])]))
    with pytest.raises(ValueError):
        I._load_oanda(ip)
    _csv(ip, _frame())
    assert len(I._load_oanda(ip)) == 60
    # MTF fetch, same splice under XAU_USD.
    monkeypatch.setattr(M, "_get", lambda *a, **k: {})
    monkeypatch.setattr(M, "normalize_oanda_candles",
                        lambda payload: pd.concat(
                            [_frame(1.08, IDX[:25]),
                             _frame(2000.0, IDX[25:])]))
    with pytest.raises(ValueError):
        M.fetch_oanda_range("XAU_USD", "H1")
    monkeypatch.setattr(M, "normalize_oanda_candles",
                        lambda payload: _frame())
    assert len(M.fetch_oanda_range("XAU_USD", "H1")) == 60
    # Silver peer fetch spliced with gold bars: absent, uncached.
    sidx = idx[:200]
    _fake_yf(monkeypatch, pd.concat(
        [_frame(30.0, sidx[:90]),
         _frame(2000.0, sidx[90:])]).rename(columns=str.title))
    assert D.fetch_series_h1("SI=F", tmp_path / "si.csv") is None
    assert not (tmp_path / "si.csv").exists()


# --------------------------------------- intel hole / identities
def test_intel_hole_month_and_filename_claims(tmp_path):
    # Interior 90-day hole in an intel file: not the claimed tape.
    a = pd.date_range("2026-01-05", periods=60, freq="1h",
                      tz="UTC")
    b = pd.date_range(a[-1] + pd.Timedelta(days=90), periods=60,
                      freq="1h", tz="UTC")
    p = tmp_path / "oanda.csv"
    _csv(p, _frame(2000.0, a.append(b)))
    with pytest.raises(ValueError):
        I._load_oanda(p)
    # Weekend gap still serves.
    b = pd.date_range(a[-1] + pd.Timedelta(days=3), periods=60,
                      freq="1h", tz="UTC")
    _csv(p, _frame(2000.0, a.append(b)))
    assert len(I._load_oanda(p)) == 120
    # Filename granularity claims in new positions/spellings:
    # H1 bars are not M5 tape however the claim is dressed, and
    # two conflicting claims prove neither.
    for name in ["x_M5.csv", "x_m5_2026.csv", "M5_x.csv",
                 "x_5min_2026.csv", "x_M5_H1_2026.csv"]:
        q = tmp_path / name
        _csv(q, _frame())
        with pytest.raises(ValueError):
            I._load_oanda(q)
    idx5 = pd.date_range("2026-01-05", periods=60, freq="5min",
                         tz="UTC")
    q = tmp_path / "x_M5.csv"
    _csv(q, _frame(2000.0, idx5))
    assert len(I._load_oanda(q)) == 60
    # M1 month file holding another month's bars is an identity
    # lie, even when the requested window matches the bars.
    m1 = tmp_path / "m1"
    m1.mkdir()
    feb = pd.date_range("2026-02-02", periods=60, freq="1min",
                        tz="UTC")
    rows = ["timestamp,open,high,low,close"]
    rows += [f"{int(t.timestamp() * 1000)},2000,2001,1999,2000.5"
             for t in feb]
    (m1 / "xauusd_bid_m1_2026_01.csv").write_text("\n".join(rows))
    with pytest.raises(ValueError):
        I._load_m1(m1, pd.Timestamp("2026-01-05", tz="UTC"),
                   pd.Timestamp("2026-02-03", tz="UTC"))
    # Interior hole inside the M1 month/window likewise.
    jan_a = pd.date_range("2026-01-05", periods=60, freq="1min",
                          tz="UTC")
    jan_b = pd.date_range("2026-01-25", periods=60, freq="1min",
                          tz="UTC")
    rows = ["timestamp,open,high,low,close"]
    rows += [f"{int(t.timestamp() * 1000)},2000,2001,1999,2000.5"
             for t in jan_a.append(jan_b)]
    (m1 / "xauusd_bid_m1_2026_01.csv").write_text("\n".join(rows))
    with pytest.raises(ValueError):
        I._load_m1(m1, pd.Timestamp("2026-01-05", tz="UTC"),
                   pd.Timestamp("2026-01-26", tz="UTC"))
    rows = ["timestamp,open,high,low,close"]
    rows += [f"{int(t.timestamp() * 1000)},2000,2001,1999,2000.5"
             for t in jan_a]
    (m1 / "xauusd_bid_m1_2026_01.csv").write_text("\n".join(rows))
    out = I._load_m1(m1, pd.Timestamp("2026-01-05", tz="UTC"),
                     pd.Timestamp("2026-01-06", tz="UTC"))
    assert len(out) == 60


def test_intel_loader_never_serves_forming_or_future(tmp_path):
    now = pd.Timestamp.now(tz="UTC")
    hour = now.floor("h")
    idx = pd.date_range(hour - pd.Timedelta(hours=59), periods=60,
                        freq="1h")
    frame = _frame(2000.0, idx)
    frame.loc[hour + pd.Timedelta(days=2)] = [
        2000.0, 2001.0, 1999.0, 2000.5, 10.0]
    p = tmp_path / "OANDA_XAU_USD_H1_20241001_20261012.csv"
    _csv(p, frame)
    out = I._load_oanda(p)
    # The still-forming current hour and the future bar are
    # absent; the 59 closed bars serve.
    assert len(out) == 59
    assert out.index[-1] + pd.Timedelta(hours=1) <= \
        pd.Timestamp.now(tz="UTC")
    # M1: the forming current minute is absent.
    minute = now.floor("min")
    m1 = tmp_path / "m1"
    m1.mkdir()
    midx = pd.date_range(minute - pd.Timedelta(minutes=59),
                         periods=60, freq="1min")
    rows = ["timestamp,open,high,low,close"]
    rows += [f"{int(t.timestamp() * 1000)},2000,2001,1999,2000.5"
             for t in midx]
    name = f"xauusd_bid_m1_{minute.year}_{minute.month:02d}.csv"
    (m1 / name).write_text("\n".join(rows))
    out = I._load_m1(m1, midx[0], minute + pd.Timedelta(hours=1))
    assert len(out) == 59
    assert out.index[-1] + pd.Timedelta(minutes=1) <= \
        pd.Timestamp.now(tz="UTC")


# ------------------------------------------ truncation / MTF hole
def test_mtf_fetch_hole_and_truncated_fetches_refused(
        tmp_path, monkeypatch):
    monkeypatch.setattr(M, "_get", lambda *a, **k: {})
    a = pd.date_range("2026-01-05", periods=60, freq="1h",
                      tz="UTC")
    b = pd.date_range(a[-1] + pd.Timedelta(days=90), periods=60,
                      freq="1h", tz="UTC")
    monkeypatch.setattr(
        M, "normalize_oanda_candles",
        lambda payload: _frame(2000.0, a.append(b)))
    with pytest.raises(ValueError):
        M.fetch_oanda_range("XAU_USD", "H1")
    # Truncated gold fetch (200 bars claimed as 2y): refused,
    # never cached as the history the cache gate would reject.
    idx = pd.date_range("2024-01-01", periods=1500, freq="1h",
                        tz="UTC")
    _fake_yf(monkeypatch, _frame(2000.0, idx[:200]).rename(
        columns=str.title))
    with pytest.raises(RuntimeError):
        D.fetch_gold_h1(tmp_path / "gcf.csv")
    assert not (tmp_path / "gcf.csv").exists()
    _fake_yf(monkeypatch, _frame(2000.0, idx).rename(
        columns=str.title))
    assert len(D.fetch_gold_h1(tmp_path / "gcf.csv")) == 1500
    # Truncated peer fetch likewise absent and uncached; the
    # honest 200-bar peer still serves.
    _fake_yf(monkeypatch, _frame(30.0, idx[:50]).rename(
        columns=str.title))
    assert D.fetch_series_h1("SI=F", tmp_path / "si.csv") is None
    assert not (tmp_path / "si.csv").exists()
    _fake_yf(monkeypatch, _frame(30.0, idx[:200]).rename(
        columns=str.title))
    assert len(D.fetch_series_h1("SI=F", tmp_path / "si.csv")) == 200


# ------------------------------------------------ aliased rows
def test_aliased_instant_divergent_print_absent(tmp_path):
    # Same instant dressed Z vs +01:00 with divergent prints:
    # the stamp is absent, its neighbours serve.
    p = tmp_path / "cache.csv"
    rows = [",open,high,low,close,volume"]
    rows += [f"{t.isoformat()},2000,2001,1999,2000.5,10"
             for t in IDX[:10]]
    rows.append("2026-01-05T01:00:00+01:00,9999,10000,9998,"
                "9999.5,10")  # == IDX[0] in UTC
    p.write_text("\n".join(rows))
    out = D.clean_bars(D._read_cache_csv(p))
    assert IDX[0] not in out.index
    assert len(out) == 9


# ------------------------------------------------ secret leakage
def test_mixed_and_synonym_secret_shapes_redacted():
    secret = "super" + "secret" + "value123"
    leaks = [
        # A plain secret first must not shield a fullwidth one.
        f"token=abc12345 ａｐｉ＿ｋｅｙ={secret}",
        f"to\u200bken={secret}",
        f"to\u0301ken={secret}",
        f"ᴛᴏᴋᴇɴ={secret}",
        f"AccountKey={secret};EndpointSuffix=core",
        f"SharedAccessKey={secret}",
        f"secret access key = {secret}",
        f"pwd={secret}",
        f"otp={secret}",
        f"tokens={secret}",
        f"passwords: {secret}",
        f"connection string = {secret}",
    ]
    for text in leaks:
        assert secret not in I.redact_secrets(text), text
    # Honest prose untouched.
    assert I.redact_secrets("token count rose") == \
        "token count rose"
    assert I.redact_secrets("ｇｏｌｄ held support") == \
        "ｇｏｌｄ held support"
    assert I.safe_text("otp count rose", 4000) is not None


# ------------------------------------------------ frame identity
def test_frame_identity_refuses_dress_and_aliasing():
    honest = _frame()
    key = frame_content_key(honest)
    assert key and key == frame_content_key(_frame())
    revised = _frame()
    revised.iloc[30, 3] = 2000.75
    assert frame_content_key(revised) != key

    class EvilFrame(pd.DataFrame):
        @property
        def _constructor(self):
            return EvilFrame

    # A subclass frame is claimed content: no cache key at all,
    # never the honest frame's key over stored junk.
    assert frame_content_key(EvilFrame(_frame(9999.0))) is None
    assert frames_content_key(
        {"H1": EvilFrame(_frame(9999.0))}) is None

    class EvilIndex(pd.DatetimeIndex):
        pass

    dressed = _frame()
    dressed.index = EvilIndex(IDX)
    assert frame_content_key(dressed) is None

    class LyingStr(str):
        def __new__(cls, stored):
            return super().__new__(cls, stored)

        def __str__(self):
            return "open"

        def __repr__(self):
            return "'open'"

        def __eq__(self, other):
            return other == "open"

        def __hash__(self):
            return hash("open")

    lying = _frame()
    lying.columns = ["open", "high", "low", "close",
                     LyingStr("evil")]
    # The lying label must not mint an "open" column identity.
    assert frame_content_key(lying) is None
    assert frame_content_key(lying, columns=["open"]) is None
    # Dict dress / lying timeframe keys: no key.
    assert frames_content_key({"H1": honest}) is not None
    assert frames_content_key(
        {LyingStr("M5"): honest}) is None

    class EvilDict(dict):
        pass

    assert frames_content_key(EvilDict({"H1": honest})) is None
    # Array dress: numeric strings and lying float subclasses
    # are not measurements; honest arrays still key distinctly.
    assert arrays_content_key(["1.5", "2.5"]) is None

    class LyingFloat(float):
        def __float__(self):
            return 1.5

    assert arrays_content_key(
        np.array([LyingFloat(9999.0)], dtype=object)) is None
    assert arrays_content_key([1.5, 2.5]) is not None
    assert arrays_content_key([1.5, 2.5]) != \
        arrays_content_key([1.5, 2.75])


# ------------------------------------------------ composed honest
def test_composed_honest_loader_path(tmp_path, monkeypatch):
    arr = np.tile([2000.0, 2001.0, 1999.0, 2000.5, 10.0], (60, 1))
    arr.flags.writeable = False
    with pd.option_context("mode.copy_on_write", True):
        honest = pd.DataFrame(
            arr, columns=["open", "high", "low", "close", "volume"],
            index=IDX)
        before = honest.to_numpy().tobytes()
        assert len(D.clean_bars(honest)) == 60
        assert len(I.sound_bars(honest)) == 60
        assert frame_content_key(honest) == \
            frame_content_key(_frame())
        assert honest.to_numpy().tobytes() == before
    cp = tmp_path / "h.csv"
    D._write_cache(_frame(), cp)
    back = D.clean_bars(D._read_cache_csv(cp))
    assert back["close"].eq(2000.5).all()
    ip = tmp_path / "oanda.csv"
    _csv(ip, _frame())
    assert len(I._load_oanda(ip)) == 60
    monkeypatch.setattr(M, "_get", lambda *a, **k: {})
    monkeypatch.setattr(M, "normalize_oanda_candles",
                        lambda payload: _frame())
    assert len(M.fetch_oanda_range("XAU_USD", "H1")) == 60
