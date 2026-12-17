"""Backtest round8 slice C lane audit (bt8c).

Causal degenerate fail-closed: fabricated fills (spent-before-fill /
hole walks in exness12, parity with real_trader bt6a), target-before-
stop same bar, spread/cost forgery, secret/path leaks, CoW read-only
arrays, composed rehearsal.  Scratch only for destructive shapes.
"""
import json
import time
import zipfile

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest import (
    ablation,
    aoc_ablation,
    context_ablation,
    fx_pairs,
)
from goldenswing.backtest import (
    fx_ingest as fx,
)
from goldenswing.backtest import (
    mt5_fetch as mf,
)
from goldenswing.backtest import (
    mt5_native_data as nd,
)
from goldenswing.backtest.exness12 import run_exness_backtest
from goldenswing.backtest.real_trader import format_report
from goldenswing.backtest.real_trader import main as rt_main
from goldenswing.live.multitf import TimeframeConfig

PRESET = TimeframeConfig("H1", "M15", "M5", swing_n=3)


def _frames(seed=0, n=1000):
    rng = np.random.default_rng(seed)
    closes = 2000 + np.cumsum(rng.normal(0, 2, n))
    idx = pd.date_range("2026-01-05", periods=n, freq="5min", tz="UTC")
    df = pd.DataFrame(
        {"open": closes - rng.normal(0, .5, n),
         "high": closes + np.abs(rng.normal(0, 1, n)),
         "low": closes - np.abs(rng.normal(0, 1, n)),
         "close": closes}, index=idx)
    df["high"] = df[["open", "high", "close"]].max(axis=1)
    df["low"] = df[["open", "low", "close"]].min(axis=1)

    def agg(rule):
        g = df.resample(rule)
        return pd.DataFrame(
            {"open": g.open.first(), "high": g.high.max(),
             "low": g.low.min(), "close": g.close.last()}).dropna()

    return {"H1": agg("1h"), "M15": agg("15min"), "M5": df}


def test_exness_spent_before_fill_and_hole_walks_refused():
    fr = _frames()
    base = run_exness_backtest(fr, PRESET)
    assert base["trades"], "rehearsal frame must trade"
    t = base["trades"][0]
    assert t["entry_index"] > t["signal_index"] + 1
    # Same-bar discipline on the honest book: exit strictly after
    # the fill bar, stop wins ties inside the walk.
    assert all(x["exit_index"] > x["entry_index"]
               for x in base["trades"])

    # Price crosses the target BEFORE the limit fills: the setup
    # is spent, booking it later fabricates the fill outcome.
    fr2 = {k: v.copy() for k, v in fr.items()}
    k = t["signal_index"] + 1
    col = 1 if t["direction"] == 1 else 2
    fr2["M5"].iloc[k, col] = t["target"] + 50 * t["direction"]
    r2 = run_exness_backtest(fr2, PRESET)
    assert r2["rejects"].get("spent_before_fill", 0) >= 1
    assert all(x["signal_index"] != t["signal_index"]
               for x in r2["trades"])

    # A 30-day hole between signal and fill is not adjacent bars.
    fr3 = {k: v.copy() for k, v in fr.items()}
    idx = list(fr3["M5"].index)
    for j in range(t["signal_index"] + 1, len(idx)):
        idx[j] += pd.Timedelta(days=30)
    fr3["M5"].index = pd.DatetimeIndex(idx)
    r3 = run_exness_backtest(fr3, PRESET)
    assert r3["rejects"].get("spent_before_fill", 0) >= 1
    assert all(x["signal_index"] != t["signal_index"]
               for x in r3["trades"])

    # A hole inside the exit walk: outcome unmeasured, never booked
    # as a target hit a month later.
    fr4 = {k: v.copy() for k, v in fr.items()}
    idx = list(fr4["M5"].index)
    for j in range(t["entry_index"] + 1, len(idx)):
        idx[j] += pd.Timedelta(days=30)
    fr4["M5"].index = pd.DatetimeIndex(idx)
    r4 = run_exness_backtest(fr4, PRESET)
    assert r4["rejects"].get("corrupt_walk", 0) >= 1
    assert all(x["signal_index"] != t["signal_index"]
               for x in r4["trades"])


def test_exness_costs_beyond_balance_cannot_open():
    # Commission/slippage are costs too: a $100 commission on a
    # $12 book cannot open and floor-blow as if it traded.
    r = run_exness_backtest(_frames(), PRESET,
                            commission_per_trade=100.0)
    assert r["trades"] == []
    assert r["cannot_open"] is True
    assert r["rejects"].get("insufficient_for_spread", 0) >= 1


def _slice(n, win, total):
    return {"total_trades": n, "wins": int(win * n / 100),
            "win_rate": float(win), "total_R": float(total),
            "avg_R": total / n if n else 0.0,
            "max_drawdown_R": 1.0 if n else 0.0,
            "profit_factor": 2.0 if total > 0 else 0.0,
            "dollar_pnl": total * 0.12}


def _report_base():
    z, s = _slice(0, 0, 0), _slice(20, 50, 10)
    return {
        "preset": {"bias_tf": "D1", "zone_tf": "H4",
                   "trigger_tf": "M15", "swing_n": 3},
        "engine": "real_trader_v1", "summary": s,
        "feasible_1unit": z,
        "by_direction": {"long": s, "short": z},
        "by_killzone": {"Asia": s, "London KZ": z,
                        "NY KZ": z, "Off-KZ": z},
        "by_session": {"Asia": s, "London": z,
                       "Overlap": z, "NY": z},
        "by_regime": {"trend": s, "range": z},
        "by_amd": {"manipulation_to_distribution": s},
        "rejects": {}, "n_trigger_bars": 1000,
        "evaluated_bars": 900, "start_balance": 12.0,
        "risk_pct": 0.01, "risk_money": 0.12,
        "cost_per_oz": 0.45, "slippage_per_oz": 0.0,
        "veto_enabled": True, "veto_blocked": 0,
        "veto_blocked_by_direction": {},
        "blocked_summary": z,
        "blocked_by_direction": {"long": z, "short": z}}


def test_real_report_veto_and_count_coherence():
    assert "ALL" in format_report(_report_base())
    forged = _report_base()
    forged["veto_blocked"] = 999        # rejects say no veto fired
    with pytest.raises(ValueError):
        format_report(forged)
    forged = _report_base()
    forged["evaluated_bars"] = 10       # 20 trades from 10 bars
    with pytest.raises(ValueError):
        format_report(forged)
    forged = _report_base()
    forged["blocked_summary"] = _slice(5, 60, 2)
    forged["blocked_by_direction"] = {"long": _slice(5, 60, 2),
                                      "short": _slice(0, 0, 0)}
    with pytest.raises(ValueError):     # blocked > veto_blocked=0
        format_report(forged)


def test_real_main_cli_ascii_and_no_duplicate_flags():
    with pytest.raises(SystemExit):
        rt_main(["--csv", "x.csv", "--balance", "1_2"])
    with pytest.raises(SystemExit):
        rt_main(["--csv", "x.csv", "--balance", "12",
                 "--balance", "999"])


def test_export_manifest_secret_shapes_refused(tmp_path):
    base = {"kind": "export_fx", "symbols": {"EURUSD": {
        "broker_symbol": "EURUSD", "point": 1e-5, "digits": 5,
        "bars": {"M15": {"count": 0}}}}}
    for extra in ({"auth": "x"}, {"bearer": "x"},
                  {"session_cookie": "x"}, {"private_key": "x"},
                  {"access_key": "x"}, {"note": "password=hunter2"},
                  {"source_path": "/home/owner/secret.csv"}):
        manifest = json.loads(json.dumps(base))
        manifest["symbols"]["EURUSD"].update(extra)
        path = tmp_path / "x.zip"
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("manifest.json", json.dumps(manifest))
        with pytest.raises(ValueError):
            fx.load_export_fx(path)
    # One corrupt 12-decimal print does not re-measure the point.
    assert fx.digits_from_price_strings(
        ["1.08505"] * 20 + ["1.085050000000"]) == 5


def _pair_frames(spread=0.0001):
    frames = {}
    for tf, freq, n in (("M5", "5min", 600), ("M15", "15min", 300),
                        ("H1", "1h", 200), ("H4", "4h", 100)):
        idx = pd.date_range("2026-01-01", periods=n, freq=freq,
                            tz="UTC")
        frames[tf] = pd.DataFrame(
            {"open": 1.08, "high": 1.09, "low": 1.07,
             "close": 1.085, "volume": 1.0,
             "spread_price": spread}, index=idx)
    return frames


def test_fx_pairs_snapshot_and_epsilon_spread():
    frames = _pair_frames()
    assert fx_pairs.measure_symbol(
        "EURUSD", frames)["spread_price"] == pytest.approx(0.0001)

    class Junk:
        def copy(self, deep=True):
            return frames["M5"]

    forged = dict(frames)
    forged["M5"] = Junk()               # not a frame at all
    assert "refused" in fx_pairs.measure_symbol("EURUSD", forged)

    class Evil(pd.DataFrame):
        @property
        def _constructor(self):
            return Evil

        def copy(self, deep=True):
            out = super().copy(deep=deep)
            out["spread_price"] = 0.01  # 100x the stored spread
            return out

    evil = {tf: Evil(f) for tf, f in frames.items()}
    out = fx_pairs.measure_symbol("EURUSD", evil)
    assert out.get("spread_price") == pytest.approx(0.0001)

    # Sub-point dust spread is a fake near-free cost model.
    out = fx_pairs.measure_symbol("EURUSD", _pair_frames(1e-7))
    assert "spread" in out.get("refused", "")


def test_terminal_future_rows_are_absent():
    now = int(time.time())
    dt = np.dtype([("time", "i8"), ("open", "f8"), ("high", "f8"),
                   ("low", "f8"), ("close", "f8"),
                   ("tick_volume", "i8")])
    raw = np.array([(now - 7200, 4000, 4001, 3999, 4000.5, 1),
                    (now + 86400, 4000, 4001, 3999, 4000.5, 1)],
                   dtype=dt)
    out = mf._sound_terminal_frame(raw, "rates")
    assert len(out) == 1
    assert out["time"].iloc[0] <= pd.Timestamp.now(tz="UTC")
    dt2 = np.dtype([("time", "i8"), ("bid", "f8"), ("ask", "f8")])
    raw2 = np.array([(now - 60, 4000, 4000.2),
                     (now + 86400, 4000, 4000.2)], dtype=dt2)
    assert len(mf._sound_terminal_frame(raw2, "ticks")) == 1


def test_native_volume_dedupe_and_forming_bar(tmp_path):
    ticks = pd.DataFrame({
        "time": pd.to_datetime(
            ["2026-01-05 10:00", "2026-01-05 10:01"], utc=True),
        "bid": [4000.0, 4001.0], "ask": [4000.2, 4001.2]})
    bars = nd.build_bars_from_ticks(ticks, "H1")
    assert bars["volume"].iloc[0] == 0.0   # absent, not fabricated

    crossed = ticks.assign(ask=[3999.0, 4001.2], volume=1.0)
    assert len(nd.dedupe_ticks(crossed)) == 1

    # Coverage trims the still-forming last bar: its close is not
    # history yet.
    now = pd.Timestamp.now(tz="UTC").floor("1h")
    idx = pd.date_range(now - pd.Timedelta(hours=30), periods=31,
                        freq="1h", tz="UTC")
    frame = pd.DataFrame(
        {"time": idx, "open": 4000.0, "high": 4001.0,
         "low": 3999.0, "close": 4000.5, "volume": 1.0})
    frame.to_csv(tmp_path / "MT5_XAUUSDm_H1_native.csv", index=False)
    cov = nd.coverage_report(tmp_path, "XAUUSDm")["H1"]
    assert cov.missing is False
    assert cov.rows == 30
    assert pd.Timestamp(cov.end) + pd.Timedelta(hours=1) \
        <= pd.Timestamp.now(tz="UTC")


def test_ablation_peer_and_window_identity():
    idx = pd.date_range("2030-01-01", periods=200, freq="1h")
    peer = pd.DataFrame({"close": 100.0}, index=idx)  # naive future
    assert ablation.peers_available(
        {"silver": peer, "dollar": None})["silver"] is False
    with pytest.raises(ValueError):
        ablation.check_peers({"silver": peer})

    class Flip(dict):
        def get(self, k, d=None):
            return "junk"

    line = ablation.peers_line(Flip({"silver": True}))
    assert "silver available" in line
    assert "dollar UNAVAILABLE" in line

    class EvilIdx(pd.DatetimeIndex):
        @property
        def asi8(self):
            return np.zeros(len(self), dtype="int64")

    df = pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0},
        index=pd.date_range("2026-01-01", periods=10, freq="1h",
                            tz="UTC"))
    evil = df.copy()
    evil.index = EvilIdx(df.index)
    assert ablation.window_key(evil) == ablation.window_key(df)


def test_ablation_mains_refuse_symlink_report(tmp_path, monkeypatch):
    victim = tmp_path / "victim.md"
    victim.write_text("keep me", encoding="utf-8")
    monkeypatch.setattr(ablation, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(aoc_ablation, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(context_ablation, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(ablation, "load_gold_h1",
                        lambda *a, **k: None)
    monkeypatch.setattr(ablation, "load_peers", lambda **k: None)
    monkeypatch.setattr(ablation, "run_ablation",
                        lambda *a, **k: None)
    monkeypatch.setattr(ablation, "build_features_report",
                        lambda r: "report")
    monkeypatch.setattr(aoc_ablation, "load_gold_h1",
                        lambda *a, **k: None)
    monkeypatch.setattr(aoc_ablation, "load_peers", lambda **k: None)
    monkeypatch.setattr(aoc_ablation, "run_aoc", lambda *a: None)
    monkeypatch.setattr(aoc_ablation, "build_aoc_report",
                        lambda b, df: "report")
    monkeypatch.setattr(context_ablation, "load_gold_h1",
                        lambda *a, **k: None)
    monkeypatch.setattr(context_ablation, "load_peers",
                        lambda **k: None)
    monkeypatch.setattr(context_ablation, "run_phase4",
                        lambda *a: None)
    monkeypatch.setattr(context_ablation, "peers_available",
                        lambda *a: {})
    monkeypatch.setattr(context_ablation, "build_context_report",
                        lambda *a: "report")
    for name, main in (("FEATURES.md", ablation.main3),
                       ("AOC.md", aoc_ablation.main_aoc),
                       ("CONTEXT.md", context_ablation.main4)):
        link = tmp_path / name
        link.symlink_to(victim)
        with pytest.raises(ValueError):
            main([])
        link.unlink()
    assert victim.read_text(encoding="utf-8") == "keep me"
    with pytest.raises(SystemExit):
        ablation.main3(["--cache", "a", "--cache", "b"])


def test_compose_forming_m5_trimmed_and_cow_rehearsal():
    with pd.option_context("mode.copy_on_write", True):
        now = pd.Timestamp.now(tz="UTC").floor("5min")
        idx = pd.date_range(now - pd.Timedelta(minutes=55),
                            periods=12, freq="5min", tz="UTC")
        m5 = pd.DataFrame(
            {"open": 1.08, "high": 1.09, "low": 1.07,
             "close": 1.085, "volume": 1.0,
             "spread_price": 0.0001}, index=idx)
        before = m5.copy(deep=True)
        frames = fx.compose_method_frames(m5, "M5")
        assert frames["M5"].index[-1] + pd.Timedelta(minutes=5) \
            <= pd.Timestamp.now(tz="UTC")
        assert m5.equals(before)        # caller tape untouched

        hist = pd.date_range("2026-01-05", periods=24, freq="5min",
                             tz="UTC")
        df = pd.DataFrame(
            {"open": 1.08, "high": 1.09, "low": 1.07,
             "close": 1.085, "volume": 1.0,
             "spread_price": 0.0001}, index=hist)
        assert len(fx.resample_bars(df, "H1")) == 2
        ticks = pd.DataFrame({"bid": 1.08, "ask": 1.0801},
                             index=hist)
        assert len(fx.bars_from_ticks(ticks, "M15")) == 8
        assert fx.validate_frame(df, "M5")["ok"] is True
