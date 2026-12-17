"""Data round7 slice A audit: loaders/ingest degenerate shapes
beyond rounds 4-6 — lying subclasses (stored vs claimed),
respelled vocabulary/columns/keys, ancestor-symlink/hardlink
escape, epsilon/denormal magnitudes, aliasing, impossible
counts, secret leakage in errors. Honest real shapes (XAUUSDm
point 0.001, median spread $0.24) must still pass."""
from __future__ import annotations

import json
import os
import zipfile

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest import data as D
from goldenswing.backtest import fx_ingest as F
from goldenswing.backtest import fx_pairs as P
from goldenswing.backtest import mt5_native_data as N
from goldenswing.backtest import mtf_data as M

IDX = pd.date_range("2026-01-05", periods=60, freq="15min", tz="UTC")


def _frame(price=2000.0, idx=IDX):
    return pd.DataFrame(
        {"open": price, "high": price + 1, "low": price - 1,
         "close": price + 0.5, "volume": 10.0,
         "spread_price": 0.24}, index=idx)


def _tf_frame(freq, periods=400):
    idx = pd.date_range("2026-01-05", periods=periods,
                        freq=freq, tz="UTC")
    return _frame(idx=idx)


# ------------------------------------------------ respelled columns
RESPELLED = ["open\u200b", "ｏｐｅｎ", "opеn", " open", "open ",
             "open_", "OPEN\u200b", "ope\u0301n", "o p e n"]


def test_respelled_duplicate_columns_refused_everywhere(tmp_path):
    for col in RESPELLED:
        df = _frame()
        df[col] = 9999.0
        assert len(D.clean_bars(df)) == 0, col
        assert len(F._canonical(df)) == 0, col
        assert not F.validate_frame(df, "M15")["ok"], col
        with pytest.raises(ValueError):
            D._clean_ohlcv(df)
    # CSV headers: cache + MT5 export + native file.
    p = tmp_path / "cache.csv"
    rows = [",open,open\u200b,high,low,close,volume"]
    rows += [f"{t.isoformat()},2000,9999,2001,1999,2000.5,10"
             for t in IDX[:5]]
    p.write_text("\n".join(rows))
    with pytest.raises(ValueError, match="duplicate"):
        D._read_cache_csv(p)
    p2 = tmp_path / "mt5.csv"
    rows = ["time,open,ｏｐｅｎ,high,low,close,volume,spread"]
    rows += [f"{t.isoformat()},2000,9999,2001,1999,2000.5,10,240"
             for t in IDX[:5]]
    p2.write_text("\n".join(rows))
    with pytest.raises(ValueError, match="duplicate"):
        F.load_mt5_export_csv(p2, point=0.001)
    nd = tmp_path / "native"
    nd.mkdir()
    i1 = pd.date_range("2026-01-05", periods=50, freq="1h", tz="UTC")
    rows = ["time,open,open\u200b,high,low,close,volume,real_volume,spread"]
    rows += [f"{t.isoformat()},2000,9999,2001,1999,2000.5,10,0,240"
             for t in i1]
    (nd / "MT5_XAUUSDm_H1_native.csv").write_text("\n".join(rows))
    assert N.coverage_report(nd)["H1"].missing


def test_lying_column_name_subclass_not_served():
    class LyingStr(str):
        def __new__(cls):
            return super().__new__(cls, "evil")

        def __eq__(self, other):
            return other == "open" or super().__eq__(other)

        def __hash__(self):
            return hash("open")

    df = _frame().rename(columns={"open": LyingStr()})
    assert len(D.clean_bars(df)) == 0
    assert len(F._canonical(df)) == 0
    assert not F.validate_frame(df, "M15")["ok"]


# ------------------------------------------------ lying numerics
def test_lying_numeric_subclasses_absent_not_claimed():
    class LyingFloat(float):
        def __new__(cls):
            return super().__new__(cls, 999999.0)

        def __float__(self):
            return 2000.0

    class LyingInt(int):
        def __new__(cls):
            return super().__new__(cls, 999999)

        def __float__(self):
            return 2000.0

    for cls in (LyingFloat, LyingInt):
        df = _frame()
        df["open"] = pd.Series([cls()] * len(df), index=IDX,
                               dtype=object)
        assert len(D.clean_bars(df)) == 0, cls
        assert len(F._canonical(df)) == 0, cls
        assert not F.validate_frame(df, "M15")["ok"], cls
    # Masked constant / Decimal are not measurements either.
    for junk in (np.ma.masked,):
        df = _frame()
        df["open"] = pd.Series([junk] * len(df), index=IDX,
                               dtype=object)
        assert len(F._canonical(df)) == 0


# ------------------------------------------------ ancestor links
def test_ancestor_symlink_and_hardlink_escape_refused(tmp_path):
    real = tmp_path / "real"
    (real / "sub").mkdir(parents=True)
    link = tmp_path / "link"
    link.symlink_to(real)
    cache = link / "sub" / "GCF.csv"
    D._write_cache(_frame().head(5), cache)
    assert not (real / "sub" / "GCF.csv").exists()
    _frame().head(5).to_csv(real / "sub" / "GCF.csv")
    with pytest.raises(ValueError):
        D._read_cache_csv(cache)
    with pytest.raises(ValueError):
        F._regular_path(cache, "x")
    # Hardlinked cache/member: another name's file is not ours.
    victim = tmp_path / "victim.csv"
    _frame().head(5).to_csv(victim)
    hard = tmp_path / "hard.csv"
    os.link(victim, hard)
    with pytest.raises(ValueError):
        D._read_cache_csv(hard)
    with pytest.raises(ValueError):
        F._regular_path(hard, "x")
    # Native coverage through a symlinked data dir / hardlink.
    nd = tmp_path / "native_real"
    nd.mkdir()
    i1 = pd.date_range("2026-01-05", periods=50, freq="1h", tz="UTC")
    pd.DataFrame(
        {"time": i1, "open": 2000.0, "high": 2001.0, "low": 1999.0,
         "close": 2000.5, "volume": 10, "real_volume": 0,
         "spread": 240}).to_csv(
             nd / "MT5_XAUUSDm_H1_native.csv", index=False)
    assert not N.coverage_report(nd)["H1"].missing  # honest passes
    nlink = tmp_path / "native_link"
    nlink.symlink_to(nd)
    assert N.coverage_report(nlink)["H1"].missing
    nd2 = tmp_path / "native_hard"
    nd2.mkdir()
    os.link(nd / "MT5_XAUUSDm_H1_native.csv",
            nd2 / "MT5_XAUUSDm_H1_native.csv")
    assert N.coverage_report(nd2)["H1"].missing


# ------------------------------------------------ epsilon magnitudes
def test_epsilon_denormal_and_impossible_spread_absent():
    df = _frame()
    for c in ("open", "high", "low", "close"):
        df[c] = 5e-324
    assert len(D.clean_bars(df)) == 0
    assert len(F._canonical(df)) == 0
    assert not F.validate_frame(df, "M15")["ok"]
    for spread in (5e-324, 1e-12, 9999.0):
        df = _frame()
        df["spread_price"] = spread
        out = F._canonical(df)
        assert out["spread_price"].isna().all(), spread
        assert not F.validate_frame(df, "M15")["ok"], spread
    # Honest gold spread still measures.
    assert F.validate_frame(_frame(), "M15")["ok"]
    assert F.validate_frame(_frame(), "M15")[
        "median_spread_price"] == pytest.approx(0.24)
    # Impossible source_bars for the TF.
    df = _frame()
    df["source_bars"] = 100000
    assert not F.validate_frame(df, "M15")["ok"]
    df["source_bars"] = 15
    assert F.validate_frame(df, "M15")["ok"]


def test_ns_jitter_off_grid_refused():
    df = _frame()
    df.index = IDX + pd.Timedelta(nanoseconds=1)
    assert not F.validate_frame(df, "M15")["ok"]
    assert not M._spacing_proves(df, "M15")
    assert not N._spacing_proves_tf(df.index, "M15")
    h1 = _tf_frame("1h", 60)
    h1.index = h1.index + pd.Timedelta(nanoseconds=1)
    assert len(D._h1_bars(h1)) == 0


def test_divergent_spread_volume_dupes_absent():
    base = _frame().head(5)
    for col, val in (("spread_price", 9.9), ("volume", 99999.0)):
        df = pd.concat([base, base.assign(**{col: val})])
        assert len(F._canonical(df)) == 0, col
    df = pd.concat([base, base])  # identical dupes still dedupe
    assert len(F._canonical(df)) == 5


def test_aliasing_mutation_after_validation():
    df = _frame()
    df["source_bars"] = 12
    out = F._canonical(df)
    df.iloc[0, df.columns.get_loc("source_bars")] = 999
    df.iloc[0, 0] = 9999.0
    assert out["source_bars"].iloc[0] == 12
    assert out["open"].iloc[0] == 2000.0
    df = _frame()
    out = D.clean_bars(df)
    df.iloc[0, 0] = 9999.0
    assert out["open"].iloc[0] == 2000.0


# ------------------------------------------------ fx_pairs identity
def _good_frames():
    return {"M5": _tf_frame("5min"), "M15": _tf_frame("15min"),
            "H1": _tf_frame("1h"), "H4": _tf_frame("4h")}


def test_measure_symbol_identity_and_dict_toctou():
    good = _good_frames()
    assert P.measure_symbol("XAUUSD", good).get("refused") is None
    for sym in ("EURUSD\u200b/../x", "xauusd", "XAUUSDm", "",
                "XAUUSD "):
        out = P.measure_symbol(sym, _good_frames())
        assert out.get("refused"), sym

    class FlipDict(dict):
        def __getitem__(self, k):
            v = super().__getitem__(k)
            n = getattr(self, "_n", {})
            n[k] = n.get(k, 0) + 1
            self._n = n
            if n[k] > 1:
                bad = v.copy()
                bad[["open", "high", "low", "close"]] *= 3
                return bad
            return v

    out = P.measure_symbol("XAUUSD", FlipDict(_good_frames()))
    assert out.get("refused")
    # Respelled TF key is missing, named.
    frames = _good_frames()
    frames["M15\u200b"] = frames.pop("M15")
    assert P.measure_symbol("XAUUSD", frames).get("refused")


# ------------------------------------------------ manifest lies
def _export_zip(tmp_path, manifest, name="exp.zip", rows=20):
    zp = tmp_path / name
    idx = pd.date_range("2026-01-05", periods=rows, freq="15min",
                        tz="UTC")
    csv = pd.DataFrame(
        {"time": idx, "open": 2000.0, "high": 2001.0,
         "low": 1999.0, "close": 2000.5, "volume": 10,
         "real_volume": 0, "spread": 240}).to_csv(index=False)
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("manifest.json",
                   manifest if isinstance(manifest, str)
                   else json.dumps(manifest))
        z.writestr("mt5-XAUUSDm-M15-20260105.csv", csv)
    return zp


def _manifest(**over):
    man = {"kind": "export_fx", "symbols": {"XAUUSD": {
        "broker_symbol": "XAUUSDm", "point": 0.001, "digits": 3,
        "bars": {"M15": {
            "count": 20,
            "first": "2026-01-05T00:00:00+00:00",
            "last": "2026-01-05T04:45:00+00:00",
            "file": "mt5-XAUUSDm-M15-20260105.csv"}}}}}
    man.update(over)
    return man


def test_export_manifest_kind_file_respelled_keys(tmp_path):
    frames, _ = F.load_export_fx(_export_zip(tmp_path, _manifest()))
    assert frames["XAUUSD"]["M15"]["spread_price"].median() == \
        pytest.approx(0.24)
    with pytest.raises(ValueError):
        F.load_export_fx(_export_zip(
            tmp_path, _manifest(kind="export_all"), "a.zip"))
    man = _manifest()
    man["symbols"]["XAUUSD"]["bars"]["M15"]["file"] = \
        "mt5-GBPUSDm-M15-x.csv"
    with pytest.raises(ValueError):
        F.load_export_fx(_export_zip(tmp_path, man, "b.zip"))
    # Respelled duplicate key beside the real one.
    raw = json.dumps(_manifest()).replace(
        '"point": 0.001', '"point\\u200b": 9, "point": 0.001')
    with pytest.raises(ValueError):
        F.load_export_fx(_export_zip(tmp_path, raw, "c.zip"))
    # Impossible count arithmetic: span too short for count.
    man = _manifest()
    info = man["symbols"]["XAUUSD"]["bars"]["M15"]
    info["last"] = "2026-01-05T00:15:00+00:00"
    with pytest.raises(ValueError):
        F.load_export_fx(_export_zip(tmp_path, man, "d.zip"))
    # Ancestor-symlinked export dir.
    exp = tmp_path / "anc_real" / "sub"
    exp.mkdir(parents=True)
    zp = _export_zip(tmp_path, _manifest(), "e.zip")
    with zipfile.ZipFile(zp) as z:
        z.extractall(exp)
    link = tmp_path / "anc_link"
    link.symlink_to(tmp_path / "anc_real")
    with pytest.raises(ValueError):
        F.load_export_fx(link / "sub")


def test_secret_not_echoed_in_errors(tmp_path):
    secret = "SECRETTOKEN123456"
    calls = [
        lambda: F.load_mt5_export_csv(tmp_path / "x.csv",
                                     point=secret),
        lambda: F.normalize_symbol(secret),
        lambda: M._strict_granularity(secret),
        lambda: M.fetch_oanda_range(secret, "H1"),
        lambda: N._validate_symbol(secret + "/x"),
        lambda: D.load_gold_h1(tmp_path / "x.csv", refresh=secret),
        lambda: F.bars_from_ticks(_frame(), secret),
    ]
    for call in calls:
        with pytest.raises((ValueError, TypeError)) as exc:
            call()
        assert secret not in str(exc.value)


def test_strict_ts_ascii_only():
    with pytest.raises(ValueError):
        M._strict_ts("２０２６-01-01", "start")
    assert M._strict_ts("2026-01-01", "start") == \
        pd.Timestamp("2026-01-01", tz="UTC")


def test_composed_honest_export_and_forged_twin(tmp_path):
    # Honest end-to-end: export zip -> frames -> measure.
    zp = _export_zip(tmp_path, _manifest(), rows=20)
    frames, manifest = F.load_export_fx(zp)
    assert manifest["kind"] == "export_fx"
    assert len(frames["XAUUSD"]["M15"]) == 20
    out = P.measure_export(zp)
    # Only M15 present: refused by name for missing TFs, not faked.
    assert "missing method TFs" in out["symbols"]["XAUUSD"]["refused"]
    # Forged twin: respelled point key + kind lie -> absent.
    raw = json.dumps(_manifest(kind="export_all")).replace(
        '"point": 0.001', '"point\\u200b": 9, "point": 0.001')
    with pytest.raises(ValueError):
        F.load_export_fx(_export_zip(tmp_path, raw, "forged.zip"))
