""" /export_fx: majors+crosses+gold off the owner's terminal,
manifest with measured point/digits, ingest round-trip into the
canonical store shape, owner-method framework running on FX frames.
"""
from __future__ import annotations

import json
import zipfile
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest.fx_ingest import (
    load_export_fx,
    to_replay_frame,
    validate_frame,
)
from goldenswing.execution.mt5_commands import (
    EXPORT_FX_SYMBOLS,
    ExportAllError,
    _export_fx_estimate_bytes,
    _export_fx_parse_args,
    build_export_fx,
)
from goldenswing.feed.mt5 import MT5Unavailable
from goldenswing.playbooks.owner_method import Trigger, direction_series, simulate

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
TF_MIN = {"M5": 5, "M15": 15, "H1": 60, "H4": 240}
POINTS = {"EURUSDm": (0.00001, 5), "USDJPYm": (0.001, 3),
          "XAUUSDm": (0.001, 3)}


class FakeFeed:
    """Exness-shaped: only m-suffixed symbols exist."""

    def symbol_point_digits(self, symbol):
        if symbol not in POINTS:
            raise MT5Unavailable(f"symbol_select({symbol}) failed")
        return POINTS[symbol]

    def bars_range_for(self, symbol, tf, start, end):
        if symbol not in POINTS:
            raise MT5Unavailable(f"symbol_select({symbol}) failed")
        step = timedelta(minutes=TF_MIN[tf])
        idx = pd.date_range(start, end - step, freq=step, tz="UTC")
        base = 150.0 if symbol == "USDJPYm" else 1.08
        n = len(idx)
        point = POINTS[symbol][0]
        # Real MT5 prices are whole measured points.
        close = np.round(
            (base + np.linspace(0, 0.01, n)) / point) * point
        return pd.DataFrame(
            {"open": close, "high": close + 0.001,
             "low": close - 0.001, "close": close,
             "volume": 100, "real_volume": 0, "spread": 12},
            index=idx)


def test_parse_args_defaults_and_pairs():
    months, symbols = _export_fx_parse_args([])
    assert months == 24 and len(symbols) == 8
    assert "XAUUSD" in symbols and "EURGBP" not in symbols
    _, crosses = _export_fx_parse_args(["24", "crosses"])
    assert len(crosses) == 8 and "EURGBP" in crosses
    _, allsyms = _export_fx_parse_args(["12", "all"])
    assert allsyms == EXPORT_FX_SYMBOLS
    months, symbols = _export_fx_parse_args(["12", "EUR/USD", "usdjpy"])
    assert months == 12 and symbols == ("EURUSD", "USDJPY")
    with pytest.raises(ValueError):
        _export_fx_parse_args(["61"])
    with pytest.raises(ValueError):
        _export_fx_parse_args(["EURO"])


def test_estimate_24mo_groups_fit_target_full_universe_refuses():
    # 24mo x 8 symbols ~26MB fits; x16 ~52MB does not — that is
    # why majors+gold and crosses are two runs.
    assert _export_fx_estimate_bytes(24, 8) < 45_000_000
    assert _export_fx_estimate_bytes(24, 16) > 45_000_000


def test_build_export_fx_manifest_and_suffix(tmp_path):
    zip_path, manifest = build_export_fx(
        FakeFeed(), tmp_path, months=1,
        symbols=("EURUSD", "USDJPY"), now=NOW)
    assert zip_path.exists()
    eur = manifest["symbols"]["EURUSD"]
    assert eur["broker_symbol"] == "EURUSDm"
    assert eur["point"] == 0.00001 and eur["digits"] == 5
    assert manifest["symbols"]["USDJPY"]["point"] == 0.001
    for tf in ("M5", "M15", "H1", "H4"):
        info = eur["bars"][tf]
        assert info["count"] > 0 and info["first"] < info["last"]
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        assert "manifest.json" in names
        assert any(n.startswith("mt5-EURUSDm-M5-") for n in names)
        inner = json.loads(zf.read("manifest.json"))
    assert inner["kind"] == "export_fx"


def test_build_export_fx_unknown_pair_refuses_named(tmp_path):
    with pytest.raises(ExportAllError, match="ZZZZZZ"):
        build_export_fx(FakeFeed(), tmp_path, months=1,
                        symbols=("ZZZZZZ",), now=NOW)
    assert not list(tmp_path.glob("*.zip"))


def test_ingest_round_trip_spread_converts_with_measured_point(tmp_path):
    zip_path, _ = build_export_fx(
        FakeFeed(), tmp_path, months=1,
        symbols=("EURUSD", "USDJPY"), now=NOW)
    frames, _manifest = load_export_fx(zip_path)
    assert set(frames) == {"EURUSD", "USDJPY"}
    eur_m5 = frames["EURUSD"]["M5"]
    # 12 points x 0.00001 measured point, never an assumed pip.
    assert eur_m5["spread_price"].iloc[0] == pytest.approx(0.00012)
    jpy_m5 = frames["USDJPY"]["M5"]
    assert jpy_m5["spread_price"].iloc[0] == pytest.approx(0.012)
    report = validate_frame(eur_m5, "M5")
    assert report["ok"] and report["spread_coverage_pct"] == 100.0


def test_owner_method_runs_on_fx_frames(tmp_path):
    zip_path, _ = build_export_fx(
        FakeFeed(), tmp_path, months=2, symbols=("EURUSD",), now=NOW)
    frames, _ = load_export_fx(zip_path)
    m15 = to_replay_frame(frames["EURUSD"]["M15"])
    assert list(m15.columns[:6]) == ["time", "open", "high", "low",
                                     "close", "volume"]
    dirs = direction_series(m15)
    assert len(dirs) == len(m15)
    # simulate() charges the pair's own measured spread, in price.
    spread = float(frames["EURUSD"]["M15"]["spread_price"].median())
    trig = Trigger(kind="breaker", index=len(m15) - 50, direction=1,
                   entry=float(m15["close"].iloc[-50]),
                   stop=float(m15["close"].iloc[-50]) - 0.002,
                   target=float(m15["close"].iloc[-50]) + 0.003)
    out = simulate(m15, trig, spread=spread)
    assert out is None or "r" in out or isinstance(out, dict)
