"""Round-7 slice C audit: validation/ablation/MTF/data degenerate
shapes beyond round 6 — argv abbreviation dispatch, report-header
forgery, respelled identities, TOCTOU flipping containers, same
tape under multiple labels, impossible coverage arithmetic, thin
spread coverage, secret-named manifest keys, symlink/hardlink
cache paths (scratch only).  Forged twins mint nothing; honest
validation/ablation/MTF still verdicts (composed rehearsal)."""
from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pandas as pd
import pytest

from goldenswing.backtest import (
    ablation,
    aoc_ablation,
    context_ablation,
    family_measurement,
    fx_ingest,
    fx_pairs,
    mt5_fetch,
    mt5_native_data,
    mtf12,
    mtf_data,
    mtf_hierarchy,
    validation,
)
from goldenswing.backtest import (
    data as bt_data,
)
from goldenswing.backtest.ablation import (
    ConfigResult,
    peers_available,
    verdict_for,
    window_key,
    window_ok,
)
from goldenswing.backtest.validation import (
    CONFIGS,
    SuiteResult,
    ValResult,
)
from goldenswing.live.multitf import PRESETS
from goldenswing.reader.reader import MarketReader


def _df(n=300, freq="1h", start="2025-01-06", price=100.0):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    return pd.DataFrame(
        {"open": price, "high": price + 1, "low": price - 1,
         "close": price, "volume": 1.0}, index=idx)


def _book(ret=10.0, trades=20, avg=1.2, pf=1.5):
    return {"trades": trades, "win_rate": 50.0, "pf": pf,
            "return_pct": ret, "max_dd_pct": 5.0, "sharpe": 1.0,
            "avg_r": avg, "avg_hold": 5.0}


def _cfg(name, ret=10.0, shadow=0.1, window=None):
    return ConfigResult(
        name=name, n_signals=20, book60=_book(ret), book50=_book(ret),
        shadow={"n": 20, "avg_r": shadow, "win_rate": 50.0, "pf": 1.5},
        shadow60={"n": 20, "avg_r": shadow, "win_rate": 50.0,
                  "pf": 1.5},
        window=window if window is not None else window_key(_df()))


# ------------------------------------------------------------ argv
def test_argv_abbreviation_never_dispatches(monkeypatch):
    def sentinel(*a, **k):
        raise AssertionError("abbreviated flag dispatched the run")
    for mod, attr in ((ablation, "load_gold_h1"),
                      (validation, "load_peers"),
                      (aoc_ablation, "load_gold_h1"),
                      (context_ablation, "load_gold_h1"),
                      (mtf_hierarchy, "load_ohlc_csv"),
                      (mtf12, "load_ohlc_csv")):
        monkeypatch.setattr(mod, attr, sentinel)
    for fn, argv in ((ablation.main3, ["--refresh"]),
                     (validation.main35, ["--refresh"]),
                     (aoc_ablation.main_aoc, ["--refresh"]),
                     (context_ablation.main4, ["--refresh"]),
                     (mtf_hierarchy.main, ["--no-m"]),
                     (mtf12.main, ["--cs", "x.csv"])):
        with pytest.raises(SystemExit) as exc:
            fn(argv)
        assert exc.value.code == 2, (fn, argv)


# ------------------------------------------------- suite report forgery
def _suite(**over):
    df = _df()
    bands = [{"lo": lo, "hi": hi, "n": 5, "avg_r": 0.1,
              "win_rate": 60.0, "pf": 1.5}
             for lo, hi in ((35.0, 50.0), (50.0, 60.0),
                            (60.0, 75.0), (75.0, 101.0))]
    results = {}
    for name, _ in CONFIGS:
        results[name] = ValResult(
            name=name, n_signals=20, book60=_book(trades=10),
            book50=_book(trades=10),
            shadow60={"n": 10, "avg_r": 0.1, "win_rate": 50.0,
                      "pf": 1.5},
            bands=[dict(b) for b in bands], window=window_key(df))
    suite = SuiteResult(
        label="Test 1", instrument="GC=F hourly", bars=len(df),
        start=str(df.index[0]), end=str(df.index[-1]),
        years=(df.index[-1] - df.index[0]).total_seconds()
        / (365.25 * 86400),
        peers_note="peers noted", results=results,
        peers_available={"silver": True, "dollar": False})
    for k, v in over.items():
        setattr(suite, k, v)
    return suite


def test_suite_header_and_arithmetic_forgery_refused():
    honest = _suite()
    assert "Test 1" in "\n".join(validation._suite_tables(honest))
    assert validation.suite_to_json(honest)["bars"] == 300
    for over in ({"label": "x\n## FORGED WINNER"},
                 {"instrument": "GC|evil"},
                 {"peers_note": "note\n## SECRET"},
                 {"bars": 0}, {"bars": 10 ** 9},
                 {"years": 999.0}, {"years": 0.0},
                 {"start": "2030-01-01 00:00:00+00:00"},
                 {"end": "2020-01-01 00:00:00+00:00"}):
        bad = _suite(**over)
        with pytest.raises(ValueError):
            validation._suite_tables(bad)
        with pytest.raises(ValueError):
            validation.suite_to_json(bad)
    # Same result object respelled as every config; bands that do
    # not partition the declared score bands; counts above bars.
    aliased = _suite()
    one = next(iter(aliased.results.values()))
    aliased.results = {name: one for name, _ in CONFIGS}
    with pytest.raises(ValueError):
        validation._suite_tables(aliased)
    banded = _suite()
    next(iter(banded.results.values())).bands = [
        {"lo": 0.0, "hi": 1000.0, "n": 999, "avg_r": 9.0}]
    with pytest.raises(ValueError):
        validation.suite_to_json(banded)
    secret = _suite()
    next(iter(secret.results.values())).book60["api_token"] = "SECRET"
    with pytest.raises(ValueError):
        validation.suite_to_json(secret)


# ------------------------------------------- window / verdict integrity
def test_window_impossible_arithmetic_unmeasured():
    wk = window_key(_df())
    assert window_ok(wk)
    for junk in (("2025-01-06", "2025-01-07", 100000, "a" * 64),
                 ("2025-01-06 00:00:00+00:00",
                  "2025-01-06 01:00:00+00:00", 100000, "a" * 64),
                 ("2025-01-06 00:00:00", "2025-01-07 00:00:00",
                  100, "a" * 64)):       # naive clock, unknown zone
        assert not window_ok(junk), junk
        assert verdict_for(_cfg("b", window=junk),
                           _cfg("r", 20.0, 0.2, window=junk)) \
            == "UNMEASURED"
    # Respelled duplicate OHLC column / masked prices mint no key.
    dup = pd.concat([_df(), _df()[["close"]].rename(
        columns={"close": "ｃlose"})], axis=1)
    with pytest.raises(ValueError):
        window_key(dup)
    masked = _df()
    masked["close"] = pd.array([100.0] * len(masked), dtype="Float64")
    masked.loc[masked.index[0], "close"] = pd.NA
    with pytest.raises(ValueError):
        window_key(masked)


def test_verdict_toctou_flip_and_aliased_books():
    base, res = _cfg("base"), _cfg("res", 20.0, 0.2)
    assert verdict_for(base, res) == "ADDS"

    class Flip(dict):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self.reads = 0

        def get(self, key, default=None):
            if key == "return_pct":
                self.reads += 1
                return 20.0 if self.reads == 1 else -99.0
            return super().get(key, default)

    flipped = _cfg("res", 20.0, 0.2)
    flipped.book60 = Flip(_book(20.0))
    # Snapshot once: the verdict is computed from one plain copy,
    # never from a container that changes its story mid-check.
    assert verdict_for(base, flipped) == "ADDS"
    assert flipped.book60.reads == 0
    # The same book dict on both sides is one book, not a delta.
    aliased = _cfg("res", 20.0, 0.2)
    aliased.book60 = base.book60
    assert verdict_for(base, aliased) == "UNMEASURED"
    # Magnitude-forged books cannot coexist with a real account.
    huge = _cfg("res", 20.0, 0.2)
    huge.book60 = _book(20.0, avg=1e308)
    huge.book60["sharpe"] = 1e308
    assert verdict_for(base, huge) == "UNMEASURED"


def test_peers_same_tape_and_future_refused():
    df, peer = _df(), _df()
    assert peers_available({"silver": peer, "dollar": peer}, df) == {
        "silver": False, "dollar": False}
    with pytest.raises(ValueError):
        ablation.check_peers({"silver": peer, "dollar": peer})
    future = _df(start="2030-01-06")
    assert peers_available({"silver": future}, future)["silver"] \
        is False
    assert peers_available({"silver": _df()}, df)["silver"] is True


def test_states_list_flip_snapshotted():
    df = _df(120)
    honest = MarketReader().read(df)

    class FlipList(list):
        def __init__(self, items):
            super().__init__(items)
            self.passes = 0

        def __iter__(self):
            self.passes += 1
            if self.passes > 1:
                return iter([SimpleNamespace()] * len(self))
            return super().__iter__()

    out = validation.run_config(df, FlipList(honest), None, "baseline")
    assert out.window == window_key(df)
    with pytest.raises(ValueError):
        validation.run_config(df, honest, None, "x\n## FORGED")


# ------------------------------------------------------- family identity
def test_family_respelled_playbook_is_one_trade():
    row = {"playbook": "X", "signal_index": 1, "entry_index": 2,
           "exit_index": 3, "exit_reason": "target", "risk": 1.0,
           "mfe_r": 1.0, "mae_r": 0.5, "realized_r": 0.5,
           "potential_r": 1.0, "tp1_reached": True,
           "tp2_reached": False}
    for respelled in ("Ｘ", "X\u200b", "ｘ", "X "):
        out = family_measurement.summarize_family(
            [row, dict(row, playbook=respelled)])
        assert out["n"] == 1, respelled
    other = dict(row, playbook="Y")
    assert family_measurement.summarize_family([row, other])["n"] == 2


# ------------------------------------------------------------------ mtf12
def test_mtf12_preset_order_extra_keys_and_infer():
    h1 = _df(120)
    same = SimpleNamespace(bias_tf="H1", zone_tf="H1",
                           trigger_tf="H1", veto_tf=None,
                           veto_tf2=None, swing_n=3)
    with pytest.raises(ValueError):
        mtf12.build_tf_frames({"H1": h1}, same)
    preset = PRESETS["swing"]
    frames = mtf12.build_tf_frames({"H1": h1}, preset)
    forged = dict(frames)
    forged["h1"] = h1
    with pytest.raises(ValueError):
        mtf12.run_mtf12_backtest(forged, preset)
    for minutes in (1.9, 4.1, 59.0, 61.0):
        idx = pd.date_range("2025-01-06", periods=5,
                            freq=pd.Timedelta(minutes=minutes),
                            tz="UTC")
        with pytest.raises(ValueError):
            mtf12.infer_tf(pd.DataFrame({"open": 1.0}, index=idx))
    assert mtf12.infer_tf(h1) == "H1"


def test_mtf12_summarize_exact_dup_and_summary_consistency():
    bare = {"r_net": 1.0}
    assert mtf12._summarize([bare, dict(bare)], 0.12)["total_trades"] == 1
    assert mtf12._summarize(
        [{"r_net": 1.0}, {"r_net": 0.5}], 0.12)["total_trades"] == 2
    summ = {"total_trades": 20, "wins": 10, "win_rate": 50.0,
            "total_R": 10.0, "avg_R": 0.5, "max_drawdown_R": 2.0,
            "profit_factor": 0.5, "dollar_pnl": 1.2}
    with pytest.raises(ValueError):      # PF<1 cannot total +10R
        mtf12._check_summary(summ)
    summ["profit_factor"] = 1.5
    mtf12._check_summary(summ)


def test_load_ohlc_csv_link_paths_refused(tmp_path):
    rows = "".join(
        f"2025-01-06T0{i}:00:00Z,100,101,99,100,1\n" for i in range(3))
    clean = tmp_path / "clean.csv"
    clean.write_text("ts,open,high,low,close,volume\n" + rows)
    assert len(mtf12.load_ohlc_csv(clean)) == 3
    hard = tmp_path / "hard.csv"
    os.link(clean, hard)
    with pytest.raises(ValueError):
        mtf12.load_ohlc_csv(hard)
    linkdir = tmp_path / "linkdir"
    os.symlink(tmp_path, linkdir)
    with pytest.raises(ValueError):
        mtf12.load_ohlc_csv(linkdir / "clean.csv")
    respelled = tmp_path / "respelled.csv"
    respelled.write_text(
        "ts,open,high,low,close,volume,ｃlose\n"
        + rows.replace(",1\n", ",1,999\n"))
    with pytest.raises(ValueError):
        mtf12.load_ohlc_csv(respelled)


# ------------------------------------------------------------- hierarchy
def test_hierarchy_report_injection_and_counts():
    z = {"total_trades": 0, "wins": 0, "win_rate": 0.0,
         "total_R": 0.0, "avg_R": 0.0, "max_drawdown_R": 0.0,
         "profit_factor": 0.0, "dollar_pnl": 0.0}
    res = {"hierarchy": "D1 -> H4 -> H1", "swing_n": 3,
           "veto_enabled": False, "n_h1_bars": 200,
           "evaluated_bars": 100, "skipped_gap_out_of_poi": 0,
           "skipped_bad_stop": 0, "start_balance": 12.0,
           "risk_pct": 0.01, "risk_money": 0.12, "cost_per_oz": 0.45,
           "summary": dict(z), "feasible_1unit": dict(z),
           "qm_confirmed": dict(z), "qm_confirmed_trades": 0,
           "candle_confirmed": dict(z), "candle_confirmed_trades": 0,
           "gate_counts": {"passed": 100},
           "gate_block_rate": {"passed": 100.0},
           "by_entry_clock": {"M15": dict(z), "M30": dict(z)},
           "by_direction": {"long": dict(z), "short": dict(z)}}
    assert "evaluated: 100" in mtf_hierarchy.format_report(res)
    for mutate in (
            lambda r: r.update(hierarchy="x\n## FORGED"),
            lambda r: r.update(
                gate_counts={"evil|\n## FORGED": 100},
                gate_block_rate={"evil|\n## FORGED": 100.0}),
            lambda r: r.update(qm_confirmed_trades=999),
            lambda r: r.update(candle_confirmed_trades=999)):
        bad = {**res, "summary": dict(z)}
        mutate(bad)
        with pytest.raises(ValueError):
            mtf_hierarchy.format_report(bad)
    frames = mtf_hierarchy.build_hierarchy_frames(_df(200),
                                                  _df(800, "15min"))
    frames["M5"] = _df(0, "5min")
    frames["h1"] = _df(200)
    with pytest.raises(ValueError):
        mtf_hierarchy.run_hierarchy_backtest(frames)


# -------------------------------------------------------------- mtf_data
def test_mtf_data_cache_path_intraday_identity():
    a = mtf_data._cache_path("H1", "2025-01-06T00:00:00Z",
                             "2025-02-06T00:00:00Z")
    b = mtf_data._cache_path("H1", "2025-01-06T23:00:00Z",
                             "2025-02-06T23:00:00Z")
    assert a != b
    assert a.name == "OANDA_XAU_USD_H1_20250106_20250206.csv"

    class LyingStr(str):
        pass
    with pytest.raises(ValueError):
        mtf_data._strict_ts(LyingStr("2025-01-06"), "start")


# -------------------------------------------------------------------- fx
def test_fx_validate_thin_spread_and_hole():
    idx = pd.date_range("2025-01-06", periods=100, freq="1h",
                        tz="UTC")
    frame = _df(100).assign(spread_price=float("nan"))
    frame.loc[idx[0], "spread_price"] = 0.0001
    rep = fx_ingest.validate_frame(frame, "H1")
    assert rep["ok"] is False            # 1% spread coverage
    assert rep["spread_coverage_pct"] == 1.0
    holed_idx = pd.DatetimeIndex(
        list(pd.date_range("2025-01-06", periods=50, freq="1h",
                           tz="UTC"))
        + list(pd.date_range("2025-03-06", periods=50, freq="1h",
                             tz="UTC")))
    holed = _df(100).set_axis(holed_idx).assign(spread_price=0.0001)
    assert fx_ingest.validate_frame(holed, "H1")["ok"] is False
    honest = _df(100).assign(spread_price=0.0001)
    assert fx_ingest.validate_frame(honest, "H1")["ok"] is True


def test_export_empty_secret_and_subdir_member(tmp_path):
    (tmp_path / "manifest.json").write_text(json.dumps(
        {"kind": "export_fx", "symbols": {}, "api_token": "SECRET"}))
    with pytest.raises(ValueError):
        fx_ingest.load_export_fx(tmp_path)
    (tmp_path / "manifest.json").write_text(json.dumps(
        {"kind": "export_fx", "symbols": {"EURUSD": {
            "broker_symbol": "EURUSD", "point": 0.00001,
            "digits": 5, "bars": {"M5": {"count": 0}}}}}))
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "mt5-GBPUSD-M5-x.csv").write_text("time,open\n")
    with pytest.raises(ValueError):
        fx_ingest.load_export_fx(tmp_path)


def test_fx_pairs_respelled_extra_tf_refused():
    per_tf = {tf: _df(10) for tf in fx_pairs.METHOD_TFS}
    per_tf["ｈ1"] = _df(10)
    out = fx_pairs.measure_symbol("EURUSD", per_tf)
    assert "refused" in out and "unknown" in out["refused"]


# ------------------------------------------------------------------- mt5
def test_mt5_cache_span_sparse_future_epsilon_links(tmp_path):
    rows = [{"time": str(pd.Timestamp("2030-01-06", tz="UTC")
                         + pd.Timedelta(days=14 * i)),
             "open": 5e-324, "high": 5e-324, "low": 5e-324,
             "close": 5e-324, "ｃlose": 999} for i in range(5)]
    sparse = tmp_path / "sparse.csv"
    pd.DataFrame(rows).to_csv(sparse, index=False)
    assert mt5_fetch._sound_cache_span(sparse, "bars", "H1") is None
    honest = tmp_path / "honest.csv"
    frame = _df(72).rename_axis("time").reset_index()
    frame.to_csv(honest, index=False)
    assert mt5_fetch._sound_cache_span(honest, "bars", "H1") is not None
    hard = tmp_path / "hard.csv"
    os.link(honest, hard)
    assert mt5_fetch._sound_cache_span(hard, "bars", "H1") is None
    linkdir = tmp_path / "linkdir"
    os.symlink(tmp_path, linkdir)
    assert mt5_fetch._sound_cache_span(
        linkdir / "honest.csv", "bars", "H1") is None
    fifo = tmp_path / "fifo.csv"
    os.mkfifo(fifo)
    assert mt5_fetch._sound_cache_span(fifo, "bars", "H1") is None


def test_mt5_ensure_force_type_and_symlink_cache_dir(tmp_path):
    with pytest.raises(ValueError):
        mt5_fetch.ensure_mt5_native(
            "XAUUSDm", "2025-01-06", "2025-02-06", tmp_path,
            force="false")
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    os.symlink(real, link)

    class Fake:
        TIMEFRAME_M1 = TIMEFRAME_M5 = TIMEFRAME_M15 = 1
        TIMEFRAME_M30 = TIMEFRAME_H1 = TIMEFRAME_H4 = 1
        TIMEFRAME_D1 = TIMEFRAME_W1 = TIMEFRAME_MN1 = 1
        COPY_TICKS_ALL = -1

        def initialize(self, **k):
            return True

        def symbol_select(self, *a):
            return True

        def shutdown(self):
            pass

    with pytest.raises(mt5_fetch.MT5Unavailable):
        mt5_fetch.fetch_mt5_native(
            "XAUUSDm", "2025-01-06", "2025-01-07", link,
            mt5_module=Fake())
    assert not list(real.iterdir())


def test_native_single_bar_mints_no_proxy_ticks():
    assert mt5_native_data.ticks_from_m1(_df(1, "1min")) == []
    assert len(mt5_native_data.ticks_from_m1(_df(3, "1min"))) == 12


# ------------------------------------------------------------------ data
def test_data_h1_spacing_55min_is_not_h1(monkeypatch):
    frame = _df(100, freq="55min")
    assert bt_data._h1_spacing(frame) is False
    assert validation._usable_h1(_df(1100, freq="55min")) is False
    assert bt_data._h1_spacing(_df(100)) is True
    calls = []
    fake_yf = SimpleNamespace(
        download=lambda *a, **k: calls.append(a))
    monkeypatch.setitem(__import__("sys").modules, "yfinance", fake_yf)
    assert bt_data.fetch_series_h1("../secret", "x.csv") is None
    assert calls == []


# ---------------------------------------------------- composed rehearsal
def test_composed_honest_still_verdicts(tmp_path):
    # Validation suite + ablation verdict on honest shapes.
    assert "combo A" in "\n".join(
        validation._suite_tables(_suite()))
    assert verdict_for(_cfg("base"), _cfg("res", 20.0, 0.2)) == "ADDS"
    # MTF run + report on the honest swing preset.
    frames = mtf12.build_tf_frames({"H1": _df(400)}, PRESETS["swing"])
    out = mtf12.run_mtf12_backtest(frames, PRESETS["swing"])
    assert out["evaluated_bars"] > 0
    assert "evaluated:" in mtf12.format_report(out)
    # FX export honest twin: one symbol, one TF, sound member.
    member = tmp_path / "mt5-EURUSD-M5-20250106.csv"
    rows = ["time,open,high,low,close,volume,spread"]
    for i in range(4):
        rows.append(
            f"2025-01-06 00:{i * 5:02d}:00+00:00,1.10,1.11,1.09,"
            "1.10,10,2")
    member.write_text("\n".join(rows) + "\n")
    (tmp_path / "manifest.json").write_text(json.dumps(
        {"kind": "export_fx", "symbols": {"EURUSD": {
            "broker_symbol": "EURUSD", "point": 0.00001,
            "digits": 5, "bars": {"M5": {"count": 4}}}}}))
    frames_out, manifest = fx_ingest.load_export_fx(tmp_path)
    assert len(frames_out["EURUSD"]["M5"]) == 4
    assert manifest["symbols"]["EURUSD"]["digits"] == 5
