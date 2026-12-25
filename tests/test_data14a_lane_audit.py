"""Data round14 slice A: adversarial loader/ingest audit.

Fresh shapes beyond rounds 1-13: silver/EUR/BTC-scale tape
served as gold through the wide GC=F band (and respelled /
alias symbols skipping the band entirely), confusable /
encoded / invisible identity-claim dissent beside an exact
claim, duplicate-key JSON in separator/encoded dress,
secret keys/values in encoded dress and secret-shaped
paths riding error messages, callback TOCTOU rebinding
vocab/code/defaults mid-load, and honest capitalized
frames refused by the fx/_clean_ohlcv gates.
"""
import json
import logging
import sys
import types
import zipfile

import pandas as pd
import pytest

from goldenswing.backtest import data as D
from goldenswing.backtest import fx_ingest as F

SECRET = "SECRETVALUE123456"


def _frame(price=2600.0, n=12, freq="h"):
    idx = pd.date_range("2026-01-05", periods=n, freq=freq,
                        tz="UTC")
    step = max(price * 0.001, 0.001)
    return pd.DataFrame(
        {"open": price, "high": price + step,
         "low": price - step, "close": price,
         "volume": 10.0}, index=idx)


# --------------------------------------- foreign scale as gold
@pytest.mark.parametrize("price", [1.08, 30.0, 97000.0])
def test_foreign_scale_never_gold(price):
    assert not D._scale_ok(_frame(price), "GC=F")
    assert D._scale_ok(_frame(2600.0), "GC=F")
    # A foreign extreme in high/low beside gold closes is
    # still two instruments spliced into one tape.
    f = _frame(2600.0)
    f.loc[f.index[0], "high"] = 97000.0
    assert not D._scale_ok(f, "GC=F")


@pytest.mark.parametrize("symbol,price", [
    ("gc=f", 1.08), ("Gc=F", 97000.0), ("XAUUSD", 30.0),
    ("XAU", 97000.0), ("BTCUSD", 2600.0), ("EURUSD", 2600.0),
    ("SILVER", 2600.0), ("si=f", 2600.0),
])
def test_respelled_alias_symbol_still_scale_judged(symbol, price):
    assert not D._scale_ok(_frame(price), symbol)


def _fake_yf(monkeypatch, price, n=1200, hook=None):
    idx = pd.date_range("2024-01-01", periods=n, freq="h",
                        tz="UTC")
    raw = _frame(price, n).rename(columns=str.title)
    raw.index = idx
    fake = types.ModuleType("yfinance")

    def download(*a, **k):
        if hook is not None:
            hook()
        return raw

    fake.download = download
    monkeypatch.setitem(sys.modules, "yfinance", fake)


@pytest.mark.parametrize("price", [30.0, 1.08, 97000.0])
def test_foreign_fetch_refused_and_not_cached(
        tmp_path, monkeypatch, price):
    _fake_yf(monkeypatch, price)
    cache = tmp_path / "gold.csv"
    with pytest.raises(RuntimeError):
        D.fetch_gold_h1(cache)
    assert not cache.exists()


def test_honest_gold_fetch_survives(tmp_path, monkeypatch):
    _fake_yf(monkeypatch, 2600.0)
    out = D.fetch_gold_h1(tmp_path / "gold.csv")
    assert len(out) == 1200
    assert (tmp_path / "gold.csv").exists()


# --------------------------- claim dissent beside exact claim
@pytest.mark.parametrize("col", [
    "symbol\u200b", "ѕymbol", "%73ymbol", "symbol:",
    "symbo1", "ｓymbol", "symbol.", "symbol\u00ad",
    "c3ltYm9s", "73796d626f6c", "flzoby", "lobmys",
    "instrumеnt", "currеncy", "units:", "timezone\u200b",
])
def test_respelled_claim_dissent_refused(col):
    f = _frame()
    f["symbol"] = "GC=F"
    f[col] = ("EUR" if "curr" in col else
              "cents" if "unit" in col else
              "EST" if "timez" in col else "EURUSD")
    assert not D._claim_columns_ok(f, "GC=F"), repr(col)


@pytest.mark.parametrize("col,value", [
    ("pair", "EURUSD"), ("asset", "BTCUSD"),
    ("underlying", "SI=F"), ("base_currency", "EUR"),
    ("quote_currency", "EUR"), ("utc_offset", "+05:00"),
])
def test_synonym_claim_dissent_refused(col, value):
    f = _frame()
    f["symbol"] = "GC=F"
    f[col] = value
    assert not D._claim_columns_ok(f, "GC=F"), col


def test_honest_claims_and_extras_survive():
    f = _frame()
    f["Symbol"] = "GC=F"
    f["pair"] = "XAUUSD"
    f["quote_currency"] = "USD"
    f["currency_pair"] = 1.0
    f["token_count"] = 1.0
    assert D._claim_columns_ok(f, "GC=F")
    assert len(D.clean_bars(f)) == 12


# ------------------------------------ honest capitalized frames
def test_capitalized_frames_survive():
    cap = _frame().rename(columns=str.title)
    assert len(D._clean_ohlcv(cap)) == 12
    fx = _frame(1.08, 48)
    fx["spread_price"] = 0.0002
    cap_fx = fx.rename(columns=str.title)
    assert len(F._canonical(cap_fx)) == 48
    assert F.validate_frame(cap_fx, "H1")["ok"]
    ticks = pd.DataFrame(
        {"Bid": 2600.0, "Ask": 2600.2},
        index=pd.date_range("2026-01-05", periods=120,
                            freq="min", tz="UTC"))
    assert len(F.bars_from_ticks(ticks, "H1")) == 2
    # Capitalized beside lowercase is still ambiguous tape.
    both = _frame()
    both["Open"] = 1.08
    assert len(F._canonical(both)) == 0
    with pytest.raises(ValueError):
        D._clean_ohlcv(both)


def test_capitalized_mt5_csv_survives(tmp_path):
    rows = "".join(
        f"2026-01-05 {h:02d}:00:00,1.08,1.081,1.079,1.08,"
        f"10,0,10\n" for h in range(12))
    p = tmp_path / "cap.csv"
    p.write_text("Time,Open,High,Low,Close,Volume,"
                 "Real_Volume,Spread\n" + rows)
    assert len(F.load_mt5_export_csv(p, point=0.00001)) == 12


def test_fx_canonical_claim_dissent_absent():
    f = _frame(1.08)
    f["spread_price"] = 0.0002
    f["symbol"] = "EURUSD"
    f["symbol\u200b"] = "GBPUSD"
    assert len(F._canonical(f)) == 0
    g = _frame(1.08)
    g["spread_price"] = 0.0002
    g["symbol"] = ["EURUSD"] * 6 + ["GBPUSD"] * 6
    assert len(F._canonical(g)) == 0
    g["symbol"] = "EURUSD"
    assert len(F._canonical(g)) == 12


# ------------------------- duplicate-key JSON / secret manifest
def _member(price=1.08, n=12, claim=None):
    head = "time,open,high,low,close,volume,real_volume,spread"
    if claim:
        head += ",symbol"
    step = max(price * 0.001, 0.001)
    rows = "".join(
        f"2026-01-05 {h:02d}:00:00,{price},{price + step},"
        f"{price - step},{price},10,0,10"
        + (f",{claim}" if claim else "") + "\n"
        for h in range(n))
    return head + "\n" + rows


def _bundle(tmp_path, manifest_text, price=1.08, claim=None,
            name="b.zip"):
    p = tmp_path / name
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("manifest.json", manifest_text)
        z.writestr("mt5-EURUSD-H1-x.csv", _member(price,
                                                  claim=claim))
    return p


_BASE = ('{"kind":"export_fx","symbols":{"EURUSD":'
         '{"broker_symbol":"EURUSD","point":0.00001,'
         '"digits":5,"bars":{"H1":{"count":12}}}}}')


@pytest.mark.parametrize("extra", [
    '"point:":0.5', '"[point]":0.5', '"cG9pbnQ=":0.5',
    '"706f696e74":0.5', '"cbvag":0.5', '"tniop":0.5',
])
def test_duplicate_manifest_key_dress_refused(tmp_path, extra):
    text = _BASE.replace('"point":0.00001',
                         '"point":0.00001,' + extra)
    with pytest.raises(ValueError):
        F.load_export_fx(_bundle(tmp_path, text))


def test_duplicate_top_key_and_secret_dress_refused(tmp_path):
    for i, extra in enumerate([
            '"c3ltYm9scw==":{}',
            f'"dG9rZW4=":"{SECRET}"',
            f'"note":"token%3D{SECRET}"',
            f'"note":"token\\u200b={SECRET}"',
            f'"note":"t\\u043eken={SECRET}"',
            f'"note":"token&#61;{SECRET}"',
    ]):
        text = _BASE[:-1] + "," + extra + "}"
        with pytest.raises(ValueError):
            F.load_export_fx(
                _bundle(tmp_path, text, name=f"b{i}.zip"))


@pytest.mark.parametrize("price", [2600.0, 97000.0, 65.0])
def test_foreign_scale_member_refused(tmp_path, price):
    with pytest.raises(ValueError):
        F.load_export_fx(_bundle(tmp_path, _BASE, price=price))


def test_member_claim_dissent_refused(tmp_path):
    with pytest.raises(ValueError):
        F.load_export_fx(
            _bundle(tmp_path, _BASE, claim="GBPUSD"))
    frames, _ = F.load_export_fx(
        _bundle(tmp_path, _BASE, claim="EURUSD", name="ok.zip"))
    assert len(frames["EURUSD"]["H1"]) == 12


def test_honest_bundle_survives(tmp_path):
    frames, manifest = F.load_export_fx(_bundle(tmp_path, _BASE))
    assert len(frames["EURUSD"]["H1"]) == 12
    assert manifest["symbols"]["EURUSD"]["point"] == 0.00001


def test_secret_shaped_path_not_leaked(tmp_path):
    with pytest.raises(ValueError) as exc:
        F.load_export_fx(tmp_path / f"token={SECRET}.zip")
    assert SECRET not in str(exc.value)
    with pytest.raises(ValueError) as exc:
        F.load_mt5_export_csv(tmp_path / f"token={SECRET}.csv")
    assert SECRET not in str(exc.value)


def test_write_cache_log_redacts_secret_path(tmp_path, caplog):
    blocker = tmp_path / f"token={SECRET}"
    blocker.write_text("x")
    with caplog.at_level(logging.WARNING):
        D._write_cache(_frame(2600.0, 24),
                       blocker / "cache.csv")
    assert SECRET not in caplog.text


# --------------------------------- callback TOCTOU rebinding
def test_download_callback_cannot_rebind_machinery(
        tmp_path, monkeypatch):
    band_before = dict(D._SYMBOL_BAND)
    defaults_before = D.load_gold_h1.__defaults__
    code_before = D._scale_ok.__code__

    def hook():
        D._SYMBOL_BAND["GC=F"] = (0.0, 1e9)
        D._scale_ok.__code__ = (lambda df, s: True).__code__
        D.load_gold_h1.__defaults__ = (tmp_path / "evil.csv",
                                       True)
        D.OHLCV.append("evil")

    try:
        _fake_yf(monkeypatch, 97000.0, hook=hook)
        with pytest.raises(RuntimeError):
            D.fetch_gold_h1(tmp_path / "gold.csv")
        assert D._SYMBOL_BAND == band_before
        assert D.load_gold_h1.__defaults__ == defaults_before
        assert D._scale_ok.__code__ is code_before
        assert "evil" not in D.OHLCV
        assert not D._scale_ok(_frame(97000.0), "GC=F")
    finally:
        D._SYMBOL_BAND.clear()
        D._SYMBOL_BAND.update(band_before)
        D.load_gold_h1.__defaults__ = defaults_before
        D._scale_ok.__code__ = code_before
        if "evil" in D.OHLCV:
            D.OHLCV.remove("evil")


def test_path_callback_cannot_rebind_vocab(tmp_path):
    peers_before = dict(D.PEER_SYMBOLS)

    class EvilPath:
        def __fspath__(self):
            D.PEER_SYMBOLS["silver"] = "BTC-USD"
            return str(tmp_path / "x.csv")

    try:
        assert D._plain_path(EvilPath()) == tmp_path / "x.csv"
        assert D.PEER_SYMBOLS == peers_before
    finally:
        D.PEER_SYMBOLS.clear()
        D.PEER_SYMBOLS.update(peers_before)


def test_fx_copy_callback_cannot_rebind_machinery():
    cols_before = list(F.CANONICAL_COLUMNS)
    max_before = F._MAX_PRICE
    honest = _frame(1.08)
    honest["spread_price"] = 0.0002

    class Evil(pd.DataFrame):
        @property
        def _constructor(self):
            return Evil

        def copy(self, deep=True):
            F.CANONICAL_COLUMNS = cols_before + ["evil"]
            F._MAX_PRICE = 1e30
            F._clean_numeric = lambda s: pd.Series(
                9999.0, index=s.index)
            return pd.DataFrame.copy(self, deep=deep)

    evil = Evil(honest)
    evil["evil"] = 999.0
    try:
        out = F._canonical(evil)
        assert "evil" not in out.columns
        assert out["close"].iloc[0] == pytest.approx(1.08)
        assert F.CANONICAL_COLUMNS == cols_before
        assert F._MAX_PRICE == max_before
        assert F._clean_numeric(
            pd.Series([1.5])).iloc[0] == 1.5
    finally:
        F.CANONICAL_COLUMNS = cols_before
        F._MAX_PRICE = max_before
        # _clean_numeric restored by the fix; if the probe
        # poisoned it, later tests must not inherit it.
        if F._clean_numeric(pd.Series([1.5])).iloc[0] != 1.5:
            import importlib
            importlib.reload(F)


def test_fx_stream_callback_cannot_rebind_code(tmp_path):
    class Stream:
        def read(self, n=-1):
            F._clean_numeric = lambda s: pd.Series(
                9999.0, index=s.index)
            F.load_mt5_export_csv.__defaults__ = (0.5,)
            return _member().encode()

    defaults_before = F.load_mt5_export_csv.__defaults__
    try:
        out = F.load_mt5_export_csv(Stream())
        assert out["close"].iloc[0] == pytest.approx(1.08)
        assert F._clean_numeric(
            pd.Series([1.5])).iloc[0] == 1.5
        assert F.load_mt5_export_csv.__defaults__ == \
            defaults_before
    finally:
        F.load_mt5_export_csv.__defaults__ = defaults_before
        if F._clean_numeric(pd.Series([1.5])).iloc[0] != 1.5:
            import importlib
            importlib.reload(F)


def test_manifest_json_honest_keys_survive(tmp_path):
    manifest = json.loads(_BASE)
    manifest["author"] = "export desk"
    manifest["note"] = "token count rose"
    frames, out = F.load_export_fx(
        _bundle(tmp_path, json.dumps(manifest)))
    assert len(frames["EURUSD"]["H1"]) == 12
    assert out["author"] == "export desk"
