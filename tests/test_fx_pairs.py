"""FX pairs pipeline end-to-end on synthetic frames: export ->
ingest -> owner-method measurement charged the pair's own spread;
unknown spread / missing TF refused by name, never assumed."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

from goldenswing.backtest.fx_ingest import load_export_fx
from goldenswing.backtest.fx_pairs import measure_export, measure_symbol
from goldenswing.execution.mt5_commands import build_export_fx
from goldenswing.feed.mt5 import MT5Unavailable

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
TF_MIN = {"M5": 5, "M15": 15, "H1": 60, "H4": 240}
POINTS = {"EURUSDm": (0.00001, 5), "USDJPYm": (0.001, 3)}


class FxFeed:
    """Seeded random-walk FX with trend regimes, Exness suffixes."""

    def symbol_point_digits(self, symbol):
        if symbol not in POINTS:
            raise MT5Unavailable(f"symbol_select({symbol}) failed")
        return POINTS[symbol]

    def bars_range_for(self, symbol, tf, start, end):
        if symbol not in POINTS:
            raise MT5Unavailable(f"symbol_select({symbol}) failed")
        step = timedelta(minutes=TF_MIN[tf])
        idx = pd.date_range(start, end - step, freq=step, tz="UTC")
        rng = np.random.default_rng(hash((symbol, tf)) % 2**32)
        base = 150.0 if symbol == "USDJPYm" else 1.08
        vol = base * 0.0004 * np.sqrt(TF_MIN[tf] / 5)
        drift = np.sin(np.arange(len(idx)) / 400.0) * vol * 0.3
        close = base + np.cumsum(rng.normal(drift, vol))
        open_ = np.roll(close, 1)
        open_[0] = close[0]
        hi = np.maximum(open_, close) + np.abs(rng.normal(0, vol, len(idx)))
        lo = np.minimum(open_, close) - np.abs(rng.normal(0, vol, len(idx)))
        # Real MT5 bars sit on the symbol's point grid (data6
        # export gate: a price that is not a whole number of
        # measured points is refused) — round the synthetic
        # walk to the broker digits like a terminal print.
        # Rounding is monotone, so OHLC order survives.
        digits = POINTS[symbol][1]
        open_, hi, lo, close = (np.round(a, digits)
                                for a in (open_, hi, lo, close))
        return pd.DataFrame(
            {"open": open_, "high": hi, "low": lo, "close": close,
             "volume": 100, "real_volume": 0, "spread": 12},
            index=idx)


def test_measure_export_end_to_end(tmp_path):
    zip_path, _ = build_export_fx(
        FxFeed(), tmp_path, months=6,
        symbols=("EURUSD", "USDJPY"), now=NOW)
    result = measure_export(zip_path)
    eur = result["symbols"]["EURUSD"]
    assert "refused" not in eur
    # Charged EURUSD's own measured spread: 12 points x 0.00001.
    assert eur["spread_price"] == 12 * 0.00001
    assert eur["validation"]["M15"]["ok"]
    assert set(eur["framework"]) == {
        "none", "h1_m15", "follow_h4", "fade_h4",
        "fade_h4_key", "all_align"}
    assert eur["framework"]["none"]["n"] == eur["triggers"]
    jpy = result["symbols"]["USDJPY"]
    assert jpy["spread_price"] == 12 * 0.001


def test_unknown_spread_refused_named(tmp_path):
    zip_path, _ = build_export_fx(
        FxFeed(), tmp_path, months=2, symbols=("EURUSD",), now=NOW)
    frames, _ = load_export_fx(zip_path)
    per_tf = {tf: df.assign(spread_price=np.nan)
              for tf, df in frames["EURUSD"].items()}
    out = measure_symbol("EURUSD", per_tf)
    assert "spread unknown" in out["refused"]


def test_missing_tf_refused_named(tmp_path):
    zip_path, _ = build_export_fx(
        FxFeed(), tmp_path, months=2, symbols=("EURUSD",), now=NOW)
    frames, _ = load_export_fx(zip_path)
    per_tf = dict(frames["EURUSD"])
    del per_tf["H4"]
    out = measure_symbol("EURUSD", per_tf)
    assert "missing method TFs" in out["refused"]
    assert "H4" in out["refused"]
