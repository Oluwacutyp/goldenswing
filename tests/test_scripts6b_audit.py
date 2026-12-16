"""Scripts6 slice B audit: backtest/forecast/research CLIs.

Round-6 degenerate/fail-closed: lookahead (forming HTF bar,
future/respelled stamps), lying subclasses minting geometry/R/
verdicts, zero-sample PASS/PF-inf, censored non-finite R dropped
from one number but summed in another, duplicate/respelled ids
double-counting, holdout-mask leakage, stale/ambiguous cache,
argv junk/--help side effects, exit codes, NaN JSON, symlink/
FIFO outputs.  Destructive probes are scratch-only (tmp_path).
"""
from __future__ import annotations

import importlib.util
import json
import os
import signal
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))


def _load(name):
    if name in sys.modules and hasattr(sys.modules[name], "__file__") \
            and str(ROOT / "scripts") in str(sys.modules[name].__file__):
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


class _Blocked(Exception):
    pass


def _no_block(fn, *a, **kw):
    """FIFO probes must fail, not hang, on the pre-fix code."""
    def handler(sig, frm):
        raise _Blocked("blocked (FIFO)")
    old = signal.signal(signal.SIGALRM, handler)
    signal.setitimer(signal.ITIMER_REAL, 5.0)
    try:
        return fn(*a, **kw)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old)


class LyingFloat(float):
    """Value is 1.0; __float__ mints 999."""
    def __float__(self):
        return 999.0


def _ohlc(path, rows, header="ts,open,high,low,close,volume"):
    path.write_text(header + "\n" + "\n".join(rows) + "\n")
    return path


GOOD = [f"2024-01-0{i+1}T00:00:00Z,100,101,99,100.5,10"
        for i in range(3)]


def _export(tmp_path, rows=None, extra=None):
    rows = rows or ["2024-01-01T00:00:00Z,100,101,99,100,10",
                    "2024-01-01T01:00:00Z,100,101,99,100,10"]
    for tf in ("M1", "M5", "M15", "H1", "H4", "D1"):
        (tmp_path / f"mt5-{tf}-20240101-20240102.csv").write_text(
            "time,open,high,low,close,volume\n"
            + "\n".join(rows) + "\n")
    if extra:
        extra(tmp_path)
    return tmp_path


# ------------------------------------------------------------- remeasure
def test_remeasure_summarize_overflow_and_lying_never_wire():
    mod = _load("remeasure_m1bos")
    out = mod.summarize([1e308] * 30)
    assert out["wire"] is False and out["invalid"] == 30
    assert out["exp"] is None
    out = mod.summarize([10 ** 400, 1.0, -0.5])
    assert out["invalid"] == 1 and out["n"] == 2
    out = mod.summarize([LyingFloat(1.0)] * 30)
    assert out["wire"] is False and out["invalid"] == 30
    json.dumps(mod.summarize([1.0, -0.5] * 20), allow_nan=False)


@pytest.mark.parametrize("rows", [
    # respelled duplicate instant (same moment, +01 spelling)
    ["2024-01-01T01:00:00+01:00,100,101,99,100,10",
     "2024-01-01T00:00:00Z,100,101,99,100,10"],
    # shuffled: silently sorting hides a corrupt export
    ["2024-01-01T01:00:00Z,100,101,99,100,10",
     "2024-01-01T00:00:00Z,100,101,99,100,10"],
    # open outside high/low: impossible print
    ["2024-01-01T00:00:00Z,105,101,99,100,10"],
    # negative / NaN volume
    ["2024-01-01T00:00:00Z,100,101,99,100,-1"],
    ["2024-01-01T00:00:00Z,100,101,99,100,"],
    # future stamp: a bar that has not happened is lookahead
    ["2999-01-01T00:00:00Z,100,101,99,100,10"],
])
def test_remeasure_load_frames_corrupt_refused(rows, tmp_path):
    mod = _load("remeasure_m1bos")
    with pytest.raises(ValueError):
        mod.load_frames(_export(tmp_path, rows))


def test_remeasure_load_frames_ambiguous_and_symlink_refused(tmp_path):
    mod = _load("remeasure_m1bos")
    _export(tmp_path)
    (tmp_path / "mt5-H1-backup.csv").write_text(
        "time,open,high,low,close,volume\n"
        "2024-01-01T00:00:00Z,100,101,99,100,10\n")
    with pytest.raises(ValueError, match="ambiguous"):
        mod.load_frames(tmp_path)
    (tmp_path / "mt5-H1-backup.csv").unlink()
    victim = tmp_path / "victim.csv"
    victim.write_text((tmp_path / "mt5-H1-20240101-20240102.csv")
                      .read_text())
    (tmp_path / "mt5-H1-20240101-20240102.csv").unlink()
    (tmp_path / "mt5-H1-20240101-20240102.csv").symlink_to(victim)
    with pytest.raises(ValueError):
        mod.load_frames(tmp_path)


def test_remeasure_measure_duplicate_and_forged_index():
    mod = _load("remeasure_m1bos")
    frames = {tf: pd.DataFrame({
        "time": pd.date_range("2024-01-01", periods=4, freq="h",
                              tz="UTC"),
        "open": 100.0, "high": 101.0, "low": 99.0,
        "close": 100.0, "volume": 1.0})
        for tf in ("M1", "M5", "M15", "H1", "H4", "D1")}
    cand = SimpleNamespace(
        entry_index=1,
        outcome=SimpleNamespace(exit_reason="target", r_net=1.0))

    class PB:
        measured = ""
        trigger_kind = "m1_bos"
        def set_frames(self, **kw):
            pass
        def candidates(self, ctx):
            return [cand, cand,  # same object twice: double count
                    SimpleNamespace(
                        entry_index=-1,  # wraps to last bar
                        outcome=SimpleNamespace(
                            exit_reason="target", r_net=5.0)),
                    SimpleNamespace(
                        entry_index=True,
                        outcome=SimpleNamespace(
                            exit_reason="target", r_net=5.0))]
    spec = SimpleNamespace(name="x", playbook_class=PB)
    out = mod.measure(spec, frames)
    assert out["n"] == 1 and out["exp"] == 1.0
    assert out["invalid_candidates"] == 3


# ------------------------------------------------------- playbook quality
def test_pq_variants_help_junk_and_fifo_out(tmp_path, monkeypatch):
    mod = _load("playbook_quality_variants")
    with pytest.raises(SystemExit) as exc:
        mod.main(["--help"])
    assert exc.value.code == 0
    with pytest.raises(SystemExit) as exc:
        mod.main(["--bogus"])
    assert exc.value.code == 2
    fifo = tmp_path / "variants.json"
    os.mkfifo(fifo)
    monkeypatch.setattr(mod, "OUT", fifo)
    monkeypatch.setattr(mod.obd, "load",
                        lambda tf: (_ for _ in ()).throw(
                            AssertionError("must refuse first")))
    assert mod.main([]) == 2


def test_pq_variants_summ_overflow_and_lying():
    mod = _load("playbook_quality_variants")
    out = mod.summ([1e308, 1e308])
    assert out.get("exp") is None or abs(out["exp"]) <= 1e6
    json.dumps(out, allow_nan=False)
    assert mod.summ([10 ** 400])["nonfinite"] == 1
    assert mod.summ([LyingFloat(1.0)])["n"] == 0
    assert mod.summ([1.0])["h2"] == 1.0


def test_pq_variants_h4_forming_bar_is_lookahead():
    mod = _load("playbook_quality_variants")
    idx = pd.date_range("2024-01-01", periods=3, freq="4h", tz="UTC")
    h4 = pd.DataFrame({"close": [100.0, 100.0, 999.0],
                       "ema200": [90.0, 90.0, 90.0]}, index=idx)
    # H1 bar opening 08:00 closes 09:00; the H4 bar opening 08:00
    # (close 999) does not close until 12:00 — reading it is future.
    row = mod._h4_closed(h4, pd.Timestamp("2024-01-01 08:00",
                                          tz="UTC"))
    assert row is not None and float(row["close"]) == 100.0


def test_pq_variants_simulate_nan_bars_censored():
    mod = _load("playbook_quality_variants")
    h = np.array([101.0, np.nan, np.nan])
    low = np.array([99.0, np.nan, np.nan])
    c = np.array([100.0, np.nan, np.nan])
    assert mod.simulate(1, 100.0, 99.0, 99.0, 2.0,
                        h, low, c, 0) is None
    assert mod.simulate(True, 100.0, 99.0, 99.0, 2.0,
                        h, low, c, 0) is None
    assert mod.simulate(1, LyingFloat(100.0), 99.0, 99.0, 2.0,
                        h, low, c, 0) is None


def test_pq_audit_lying_and_single_and_fifo(tmp_path):
    mod = _load("playbook_quality_audit")
    assert mod._summ([LyingFloat(1.0)])["n"] == 0
    assert mod._summ([1.0])["h2_exp"] == 1.0
    assert mod._fin(LyingFloat(1.0)) is None
    fifo = tmp_path / "out.json"
    os.mkfifo(fifo)
    with pytest.raises(ValueError):
        _no_block(mod._write_out, fifo, {"a": 1})


# ------------------------------------------------------------- validators
@pytest.mark.parametrize("name,fn", [
    ("validate_candle_confirm", "load"),
    ("validate_new_playbooks", None),
    ("validate_qm_d1", "load_native_d1"),
])
def test_validator_loaders_shuffled_symlink_impossible(
        name, fn, tmp_path, monkeypatch):
    mod = _load(name)
    shuffled = _ohlc(tmp_path / "s.csv", [
        "2024-01-02T00:00:00Z,100,101,99,100,10",
        "2024-01-01T00:00:00Z,100,101,99,100,10"],
        header=("time,open,high,low,close,volume"
                if name == "validate_qm_d1"
                else "ts,open,high,low,close,volume"))
    impossible = _ohlc(tmp_path / "i.csv", [
        "2024-01-01T00:00:00Z,105,101,99,100,10"],
        header=("time,open,high,low,close,volume"
                if name == "validate_qm_d1"
                else "ts,open,high,low,close,volume"))
    future = _ohlc(tmp_path / "f.csv", [
        "2999-01-01T00:00:00Z,100,101,99,100,10"],
        header=("time,open,high,low,close,volume"
                if name == "validate_qm_d1"
                else "ts,open,high,low,close,volume"))

    def call(p):
        if fn:
            return getattr(mod, fn)(p)
        monkeypatch.setattr(mod, "DATA", p)
        return mod.load()
    for p in (shuffled, impossible, future):
        with pytest.raises(ValueError):
            call(p)
    good = _ohlc(tmp_path / "g.csv", GOOD[:1],
                 header=("time,open,high,low,close,volume"
                         if name == "validate_qm_d1"
                         else "ts,open,high,low,close,volume"))
    link = tmp_path / "link.csv"
    link.symlink_to(good)
    with pytest.raises(ValueError):
        call(link)


def test_validate_candle_row_pf_inf_and_nan_are_na():
    mod = _load("validate_candle_confirm")
    s = {"total_trades": 3, "win_rate": 100.0, "total_R": 3.0,
         "profit_factor": float("inf"), "avg_R": 1.0,
         "max_drawdown_R": 0.0}
    assert "inf" not in mod._row("X", s)
    s["profit_factor"] = float("nan")
    s["win_rate"] = 150.0
    row = mod._row("X", s)
    assert "nan" not in row and "150" not in row


def test_validate_qm_report_censored_r_not_summed(capsys):
    mod = _load("validate_qm_d1")
    idx = pd.date_range("2024-01-01", periods=200, freq="D", tz="UTC")
    d1 = pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0,
                       "close": 100.0, "volume": 1.0}, index=idx)
    cand = SimpleNamespace(
        signal_index=10, direction=True,  # bool is not long
        context={"tags": []},
        outcome=SimpleNamespace(r_net=float("inf"),
                                exit_reason="target"))
    real = SimpleNamespace(
        signal_index=20, direction=1, context={"tags": []},
        outcome=SimpleNamespace(r_net=1.0, exit_reason="target"))

    class FakePB:
        def candidates(self, ctx):
            return [cand, real, real]  # duplicate double-counts
    orig = mod.QMD1Playbook
    mod.QMD1Playbook = FakePB
    try:
        s = mod.report("T", d1)
    finally:
        mod.QMD1Playbook = orig
    out = capsys.readouterr().out
    assert s["trades"] == 1
    assert "inf" not in out and "nan" not in out


def test_validate_qm_to_daily_partial_day_dropped():
    mod = _load("validate_qm_d1")
    idx = pd.date_range("2024-01-01", periods=24, freq="h", tz="UTC")
    idx = idx.append(pd.DatetimeIndex(
        [pd.Timestamp("2024-01-02", tz="UTC")]))  # 1-bar forming day
    h1 = pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0,
                       "close": 100.0, "volume": 1.0}, index=idx)
    d1 = mod.to_daily(h1)
    assert len(d1) == 1


def test_validate_qm_load_h1_divergent_seam_refused(tmp_path,
                                                    monkeypatch):
    mod = _load("validate_qm_d1")
    a = _ohlc(tmp_path / "a.csv", GOOD[:2])
    b = _ohlc(tmp_path / "b.csv", [
        "2024-01-02T00:00:00Z,200,201,199,200,10",  # seam, divergent
        "2024-01-03T00:00:00Z,100,101,99,100,10"])
    with pytest.raises(ValueError):
        mod.load_h1([a, b])


# ------------------------------------------------------------ walkforward
def test_walkforward_duplicate_candidate_and_future_frame():
    mod = _load("walkforward")
    idx = pd.date_range("2024-01-01", periods=800, freq="D", tz="UTC")
    df = pd.DataFrame({"close": 100.0}, index=idx)
    sig = SimpleNamespace(index=400)
    cand = SimpleNamespace(
        signal_index=400, direction=1,
        outcome=SimpleNamespace(signal=sig, entry_index=400,
                                exit_index=401, r_net=1.0,
                                score=90.0))
    pb = SimpleNamespace(
        live_threshold=60.0, session_scope="any",
        hunting_ground=SimpleNamespace(excluded=[]),
        candidates=lambda ctx: [cand, cand],
        check_context=lambda c, ctx: (True, ""))
    ctx = SimpleNamespace(df=df, states=[object()] * len(df))
    rows = mod.walkforward(pb, ctx, train_months=12, step_months=3)
    assert sum(r["oos_trades_fit"] for r in rows) <= 1
    future = pd.DataFrame(
        {"close": 100.0},
        index=pd.date_range("2200-01-01", periods=800, freq="D",
                            tz="UTC"))
    ctx2 = SimpleNamespace(df=future, states=[object()] * 800)
    with pytest.raises(ValueError):
        mod.walkforward(pb, ctx2, train_months=12, step_months=3)


# --------------------------------------------------------- forecast fresh
def test_fresh_gate_measure_overlap_is_leakage():
    mod = _load("forecast_fresh_gate")
    rng = np.random.default_rng(0)
    n = 100
    X = pd.DataFrame(rng.normal(size=(n, 2)), columns=list("ab"))
    y = pd.Series((np.arange(n) % 2).astype(float))
    both = np.ones(n, bool)  # train == holdout: leakage
    with pytest.raises(ValueError):
        mod.measure(X, y, 1 - y, np.ones(n), np.full(n, 0.01),
                    both, both, "B")
    Xinf = X.copy()
    Xinf.iloc[0, 0] = np.inf
    train = np.zeros(n, bool); train[:50] = True
    hold = ~train
    with pytest.raises(ValueError):
        mod.measure(Xinf, y, 1 - y, np.ones(n), np.full(n, 0.01),
                    train, hold, "B")


def test_fresh_loaders_corrupt_ohlc_and_shuffled(tmp_path,
                                                 monkeypatch):
    gate = _load("forecast_fresh_gate")
    pipe = _load("forecast_fresh_pipeline")
    for tf in ("M5", "M15", "M30", "H1", "H2", "H4", "D1"):
        (tmp_path / f"mt5-{tf}-20251201-20261211.csv").write_text(
            "time,open,high,low,close,volume,spread\n"
            "2024-01-01T01:00:00Z,100,98,99,100,10,20\n"
            "2024-01-01T00:00:00Z,100,101,99,100,10,20\n")
    monkeypatch.setattr(gate, "EXPORT", tmp_path)
    with pytest.raises(ValueError):
        gate.load_frames()
    with pytest.raises(ValueError):
        pipe.load_frames(tmp_path)


def test_fresh_out_fifo_and_ancestor_symlink(tmp_path, monkeypatch):
    gate = _load("forecast_fresh_gate")
    pipe = _load("forecast_fresh_pipeline")
    fifo = tmp_path / "out.json"
    os.mkfifo(fifo)
    monkeypatch.setattr(gate, "load_frames",
                        lambda: (_ for _ in ()).throw(
                            AssertionError("must refuse first")))
    assert gate.main(["--out", str(fifo)]) == 2
    real = tmp_path / "real"; real.mkdir()
    link = tmp_path / "link"; link.symlink_to(real,
                                              target_is_directory=True)
    assert gate.main(["--out", str(link / "sub" / "o.json")]) == 2
    assert pipe.main(["--export", str(tmp_path),
                      "--out", str(fifo)]) == 2
    assert pipe.main(["--export", str(link),
                      "--out", str(tmp_path / "o.json")]) == 2


# ------------------------------------------------------------ backtest bfe
def test_bfe_out_ancestor_symlink_and_missing_symlink(tmp_path):
    mod = _load("backtest_full_engine")
    real = tmp_path / "real"; real.mkdir()
    link = tmp_path / "link"; link.symlink_to(real,
                                              target_is_directory=True)
    assert mod._out_refusal(link / "fresh") is not None
    for name in mod.BACKTEST_CSVS:
        (tmp_path / name).write_text("x")
    (tmp_path / mod.BACKTEST_CSVS[0]).unlink()
    (tmp_path / mod.BACKTEST_CSVS[0]).symlink_to(
        tmp_path / mod.BACKTEST_CSVS[1])
    assert mod.BACKTEST_CSVS[0] in mod.missing_backtest_data(tmp_path)


@pytest.mark.parametrize("rows", [
    ["2024-01-02T00:00:00Z,100,101,99,100,10",
     "2024-01-01T00:00:00Z,100,101,99,100,10"],   # shuffled
    ["2024-01-01T00:00:00Z,105,101,99,100,10"],   # open > high
    ["2999-01-01T00:00:00Z,100,101,99,100,10"],   # future
    ["2024-01-01T01:00:00+01:00,100,101,99,100,10",
     "2024-01-01T00:00:00Z,100,101,99,100,10"],   # respelled dup
])
def test_bfe_load_csv_round6_corrupt(rows, tmp_path):
    mod = _load("backtest_full_engine")
    with pytest.raises(ValueError):
        mod._load_csv(_ohlc(tmp_path / "x.csv", rows))
    good = _ohlc(tmp_path / "g.csv", GOOD[:1])
    link = tmp_path / "l.csv"; link.symlink_to(good)
    with pytest.raises(ValueError):
        mod._load_csv(link)


def test_bfe_json_safe_numpy_decimal_set_lying():
    from decimal import Decimal
    mod = _load("backtest_full_engine")
    out = mod._json_safe({"a": np.float32(np.inf),
                          "b": np.int64(3),
                          "c": Decimal("Infinity"),
                          "d": {1, 2}, "e": LyingFloat(1.0)})
    text = json.dumps(out, allow_nan=False)
    assert "Infinity" not in text and "999" not in text
    assert out["b"] == 3


def test_bfe_notify_lying_report_na():
    mod = _load("backtest_full_engine")
    report = {"window": {"start": "a", "end_open": "b", "ticks": 10},
              "trades": {"closed": True, "open_at_end": 0,
                         "win_rate": float("nan"),
                         "total_r": float("inf"),
                         "total_dollar": 1e308,
                         "profit_factor": float("inf"),
                         "avg_r": 0.1, "max_drawdown_r": -1.0,
                         "open_at_end_unrealized_r": float("nan")},
              "per_playbook": {"x\nINJECT": {"trades": 1,
                                            "total_r": float("inf"),
                                            "total_dollar": 0.0}}}
    text = mod.format_notify_message(report, "out")
    assert "nan" not in text.lower() and "inf" not in text.lower()
    assert "∞" not in text and "INJECT" not in text.splitlines()[0]
    assert "\nINJECT" not in text


def test_bfe_feed_bars_for_forming_bar_excluded():
    mod = _load("backtest_full_engine")
    idx = pd.date_range("2024-01-01", periods=4, freq="h", tz="UTC")
    frame = pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0,
                          "close": 100.0, "volume": 1.0}, index=idx)
    broker = mod.SimBroker()
    feed = mod.SimFeed(broker, {"H1": frame}, frame,
                       idx[0], [])
    feed._sim_now = idx[2] + pd.Timedelta(minutes=30)
    bars = feed.bars_for("XAUUSD", "H1", 10)
    assert bars.index[-1] == idx[1]  # 02:00 bar still forming
    warm = feed.warm_start_all()
    assert len(warm["H1"]) == 0  # bar at window start not closed


def test_bfe_executor_degenerate_geometry_refused():
    mod = _load("backtest_full_engine")
    broker = mod.SimBroker()
    broker.last_price = 100.0
    ex = mod.SimExecutor(broker)

    def req(**kw):
        base = {"order_kind": "market", "symbol": "XAUUSD",
                "direction": 1, "volume": 0.01, "stop_loss": 99.0,
                "take_profit": 102.0, "magic": 1, "alert_id": "a1",
                "order_price": 0.0, "entry_ref": 100.0}
        base.update(kw)
        return SimpleNamespace(**base)
    for junk in ({"direction": 0}, {"direction": True},
                 {"volume": -0.01}, {"volume": float("nan")},
                 {"stop_loss": 101.0},   # long stop above entry
                 {"take_profit": 99.0},  # long target below entry
                 {"symbol": "../evil"}, {"order_kind": "iceberg"}):
        assert ex.place_order(req(**junk)).ok is False, junk
    assert len(broker.positions) == 0
    ok = ex.place_order(req())
    assert ok.ok
    # duplicate alert id must not double-book
    assert ex.place_order(req()).ok is False
    assert len(broker.positions) == 1
    assert ex.close_position(ok.ticket, volume=-1.0).ok is False
    assert ex.close_position(ok.ticket,
                             volume=float("nan")).ok is False
    assert ex.modify_sl(ok.ticket, float("nan")).ok is False
    with pytest.raises(ValueError):
        mod.SimBroker(balance=float("nan"))
    with pytest.raises(ValueError):
        mod.SimBroker(leverage=0.0)


def _journal(tmp_path, records):
    p = tmp_path / "j.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in records) + "\n")
    return p


def _analyze(mod, tmp_path, records):
    runner = SimpleNamespace(blocked_stats=dict)
    frames = {"W1": pd.DataFrame(index=pd.DatetimeIndex([], tz="UTC")),
              "MN1": pd.DataFrame(index=pd.DatetimeIndex([], tz="UTC"))}
    return mod.analyze(_journal(tmp_path, records), runner, {},
                       frames, mod.SimBroker(),
                       [{"mid": 100.0}])


OPEN = {"type": "open", "ticket": 1, "direction": 1, "entry": 100.0,
        "stop": 99.0, "volume": 0.01, "playbook": "x"}
CLOSE = {"type": "close", "ticket": 1, "r_net": 1.0,
         "pnl_money": 10.0, "reason": "target"}


@pytest.mark.parametrize("records", [
    [OPEN, {**OPEN, "direction": -1, "playbook": "y"}, CLOSE],
    [CLOSE],                                   # close without open
    [OPEN, {**CLOSE, "r_net": 1e308}],          # minted R
    [{**OPEN, "stop": 101.0}, CLOSE],           # long stop above
    [{**OPEN, "ticket": 0}, CLOSE],
    [OPEN, CLOSE, {"type": "note", "text":
                   "mt5 tick: ticket 99 partial close 0.01 lots "
                   "at 101.0"}],               # partial, no ticket
    [OPEN, {"type": "note", "text":
            "mt5 tick: ticket 1 partial close 9.99 lots at 101.0"},
     CLOSE],                                   # partial > volume
    [OPEN, CLOSE, {"type": "mystery", "ticket": 1}],
])
def test_bfe_analyze_forged_journal_refused(records, tmp_path):
    mod = _load("backtest_full_engine")
    with pytest.raises(ValueError):
        _analyze(mod, tmp_path, records)


def test_bfe_build_ticks_corrupt_refused():
    mod = _load("backtest_full_engine")
    idx = pd.date_range("2024-01-01", periods=2, freq="5min",
                        tz="UTC")
    df = pd.DataFrame({"open": [100.0, np.nan], "high": 101.0,
                       "low": 99.0, "close": 100.0}, index=idx)
    with pytest.raises(ValueError):
        mod._build_ticks(df, idx[0], idx[-1])
    with pytest.raises(ValueError):
        mod._build_ticks(df.iloc[:1], idx[-1], idx[0])


# ---------------------------------------------------------------- mt5 full
def test_mt5_summary_lying_tp_regime_na():
    mod = _load("backtest_mt5_full")
    report = {"trades": {"closed": 1, "open_at_end": 0,
                         "win_rate": 1.0, "profit_factor": None,
                         "avg_r": 1.0, "max_drawdown_r": 0.0,
                         "total_r": 1.0, "total_dollar": 10.0},
              "window": {"start": "a", "end_open": "b", "ticks": 5},
              "data_provenance": {},
              "tp_hit_rates": {"tp1": {"hits": 9, "denominator": 1,
                                       "rate": float("nan")}},
              "regime_breakdown": {"TREND": {
                  "trades": -1, "total_r": float("inf"),
                  "win_rate": 1.5}}}
    text = mod.build_telegram_summary(report)
    assert "nan" not in text.lower() and "inf" not in text.lower()
    assert "150%" not in text and "9/1" not in text


def test_mt5_write_report_fifo_ancestor_collision(tmp_path,
                                                  monkeypatch):
    mod = _load("backtest_mt5_full")
    repo = tmp_path / "repo"; (repo / "data").mkdir(parents=True)
    monkeypatch.setattr(mod, "REPO_ROOT", repo)
    report = {"trades": {"closed": 0, "open_at_end": 0,
                         "win_rate": 0.0, "profit_factor": 0.0,
                         "avg_r": 0.0, "max_drawdown_r": 0.0,
                         "total_r": 0.0, "total_dollar": 0.0},
              "window": {"start": "a", "end_open": "b", "ticks": 1},
              "data_provenance": {}, "tp_hit_rates": {},
              "regime_breakdown": {}}
    out = tmp_path / "out"; out.mkdir()
    os.mkfifo(out / "results.json")
    with pytest.raises(ValueError):
        _no_block(mod.write_data_report, report, out)
    (out / "results.json").unlink()
    first = mod.write_data_report(report, out)
    # same-second second write must not silently overwrite the first
    second = mod.write_data_report(report, out)
    assert first["json"] != second["json"]


def test_mt5_symbol_chat_respelled_junk():
    mod = _load("backtest_mt5_full")
    for junk in ("..", "XAU USD", "XAUUSD\x00", "ＸAUUSD", ".hidden"):
        assert mod._symbol_refusal(junk) is not None, junk
    for junk in ("-", "+123", "0123", "12 3", ""):
        assert mod._chat_refusal(junk) is not None, junk
    assert mod._chat_refusal("-100123") is None


def test_mt5_tick_window_future_refused():
    mod = _load("backtest_mt5_full")
    prov = {"tick_window": {"start": "2200-01-01", "end": "2200-03-01",
                            "rows": 100}}
    assert mod._check_tick_window(prov, {}, True) is not None


# ------------------------------------------------------------ range zones
def test_range_zones_stamps_open_and_r_stats():
    mod = _load("backtest_range_zones")
    # Resampled frames are OPEN-stamped (floor); claiming "close"
    # lets evaluate_hierarchy read the forming HTF bar.
    assert set(mod.STAMPS.values()) == {"open"}
    out = mod._r_stats([1e308, 1e308])
    json.dumps(out, allow_nan=False)
    assert out["total_r"] is None or abs(out["total_r"]) <= 1e6
    assert mod._r_stats([LyingFloat(1.0)])["trades"] == 0
    idx = pd.date_range("2024-01-01", periods=3, freq="4h", tz="UTC")
    h4 = pd.DataFrame({"close": [1.0, 2.0, 3.0]}, index=idx)
    closed = mod._h4_closed_at(h4, pd.Timestamp("2024-01-01 08:00",
                                                tz="UTC"))
    assert closed.index[-1] == idx[1]


# ------------------------------------------------------------------ misc
def test_research_export_symlink_and_future(tmp_path, monkeypatch):
    mod = _load("research_harness_proof")
    real = tmp_path / "real"; real.mkdir()
    link = tmp_path / "link"; link.symlink_to(real,
                                              target_is_directory=True)
    assert mod.main([str(link)]) == 2
    idx = pd.date_range("2200-01-01", periods=1100, freq="15min",
                        tz="UTC")
    frame = pd.DataFrame({"open": 100.0, "high": 98.0, "low": 99.0,
                          "close": 100.0, "spread_usd": 0.2},
                         index=idx)
    monkeypatch.setattr(mod, "load_mt5_export",
                        lambda d, tf: frame)
    assert mod.main([str(real)]) == 3


@pytest.mark.parametrize("name", ["backtest", "backtest2",
                                  "backtest3", "backtest35",
                                  "backtest4", "backtest5",
                                  "backtest_aoc"])
def test_stub_wrapper_fifo_report_refused(name, tmp_path,
                                          monkeypatch):
    mod = _load(name)
    fifo = tmp_path / "report.md"
    os.mkfifo(fifo)
    monkeypatch.setattr(mod, "OUT", fifo)
    called = []
    monkeypatch.setattr(mod, "_delegate",
                        lambda argv: called.append(argv))
    assert mod._main([]) == 2
    assert called == []


def test_validate_judgment_fifo_out_and_journal(tmp_path):
    mod = _load("validate_judgment")
    fifo = tmp_path / "out.md"
    os.mkfifo(fifo)
    journal = tmp_path / "j.jsonl"
    journal.write_text("{}\n")
    assert _no_block(mod.main, ["--journal", str(journal),
                                "--out", str(fifo)]) == 2
    real = tmp_path / "real"; real.mkdir()
    link = tmp_path / "link"; link.symlink_to(real,
                                              target_is_directory=True)
    assert mod.main(["--journal", str(journal),
                     "--out", str(link / "sub" / "o.md")]) == 2
    jfifo = tmp_path / "j.fifo"
    os.mkfifo(jfifo)
    assert _no_block(mod.main, ["--journal", str(jfifo)]) == 2
    fc = _load("validate_forecast")
    assert _no_block(fc.main, ["--journal", str(jfifo)]) == 2


def test_train_forecast_frame_index_and_dup_columns():
    mod = _load("train_forecast")
    idx = pd.date_range("2024-01-01", periods=3, freq="h", tz="UTC")
    df = pd.DataFrame({"close": 1.0}, index=idx)
    mod._validate_frame_index(df)
    dup = pd.DataFrame({"close": 1.0}, index=[idx[0], idx[0], idx[1]])
    with pytest.raises(ValueError):
        mod._validate_frame_index(dup)
    future = pd.DataFrame(
        {"close": 1.0},
        index=pd.date_range("2200-01-01", periods=3, freq="h",
                            tz="UTC"))
    with pytest.raises(ValueError):
        mod._validate_frame_index(future)
    with pytest.raises(ValueError):
        mod._validate_features(np.ones((2, 2)), np.ones(2),
                               columns=["a", "a"])


def test_entry_approach_duplicate_names_and_help(tmp_path,
                                                 monkeypatch):
    mod = _load("entry_approach")
    assert mod.main(["entry_approach.py", "--help"]) == 2
    name = mod.WIRE_FAIL_28[0]
    monkeypatch.setattr(mod, "load_frames",
                        lambda d: (_ for _ in ()).throw(
                            AssertionError("dup must refuse first")))
    assert mod.main(["entry_approach.py", str(tmp_path),
                     name, name]) == 2
    fresh = _load("remeasure_fresh_level")
    monkeypatch.setattr(fresh, "load_frames",
                        lambda d: (_ for _ in ()).throw(
                            AssertionError("dup must refuse first")))
    assert fresh.main([str(tmp_path), "current", "current"]) == 2
    m1 = _load("remeasure_m1bos")
    monkeypatch.setattr(m1, "load_frames",
                        lambda d: (_ for _ in ()).throw(
                            AssertionError("dup must refuse first")))
    some = next(s.name for s in m1.PLAYBOOK_REGISTRY
                if getattr(s.playbook_class, "trigger_kind", "")
                == "m1_bos")
    assert m1.main(["remeasure_m1bos.py", str(tmp_path),
                    some, some]) == 2


# ------------------------------------------------------- composed rehearsal
def test_composed_valid_inputs_still_measure(tmp_path):
    bfe = _load("backtest_full_engine")
    df = bfe._load_csv(_ohlc(tmp_path / "ok.csv", GOOD))
    ticks = bfe._build_ticks(df, df.index[0], df.index[-1])
    assert len(ticks) == 13
    broker = bfe.SimBroker()
    broker.last_price = 100.0
    ex = bfe.SimExecutor(broker)
    req = SimpleNamespace(order_kind="market", symbol="XAUUSD",
                          direction=1, volume=0.01, stop_loss=99.0,
                          take_profit=102.0, magic=1, alert_id="ok1",
                          order_price=0.0, entry_ref=100.0)
    assert ex.place_order(req).ok
    rep = _analyze(bfe, tmp_path, [OPEN, CLOSE])
    assert rep["trades"]["closed"] == 1
    assert rep["trades"]["total_r"] == 1.0

    rm = _load("remeasure_m1bos")
    frames = rm.load_frames(_export(tmp_path / "exp"
                                    if (tmp_path / "exp").mkdir()
                                    is None else tmp_path))
    assert len(frames["H1"]) == 2
    out = rm.summarize([1.0, -0.5] * 20)
    assert out["wire"] is True and out["n"] == 40

    qm = _load("validate_qm_d1")
    idx = pd.date_range("2024-01-01", periods=48, freq="h", tz="UTC")
    h1 = pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0,
                       "close": 100.0, "volume": 1.0}, index=idx)
    assert len(qm.to_daily(h1)) == 2
