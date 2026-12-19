"""Modes4 slice-A audit: degenerate inputs are refused/absent/blocked,
never silently re-shaped into a filter-off, a fabricated outcome, a
write-through, or a success exit code."""
import json
import math
import os
from types import SimpleNamespace as NS

import backtest_full_engine as bfe
import backtest_mt5_full as mt5full
import compact_journal
import pandas as pd
import paper_mtf12_shadow as paper
import pytest
import range_promotion_report as rpr
import replay_hot_scalp as replay_mod
import risk_reset
import score_hot_scalp_replay as score_mod
import validate_forecast
import validate_judgment
from conftest import make_df

from goldenswing.backtest.harness import Outcome
from goldenswing.golden.detector import GoldenSignal
from goldenswing.modes import data as mdata
from goldenswing.modes import report as mreport
from goldenswing.modes.config import FAST_SCALP, SWING, ModeConfig
from goldenswing.modes.routing import (
    CellStats,
    RouteTable,
    build_matrix,
    derive_route_table,
)
from goldenswing.modes.runner import signal_passes_mode
from goldenswing.modes.simulate import simulate_scalp
from goldenswing.reader.state import MarketState

ROWS = [(100, 100.5, 99.5, 100)] * 3 + [(100, 100.4, 99.6, 100.2)] * 5


def _sig(**kw):
    base = {"index": 2, "timestamp": "t", "direction": 1, "score": 70.0,
            "kind": "continuation", "invalidation": 99.0, "atr": 1.0,
            "targets": [102.0]}
    base.update(kw)
    return GoldenSignal(**base)


def _state(**kw):
    base = {"index": 10, "timestamp": "t", "close": 100.0, "atr": 1.0,
            "trend": "up", "bias": 1, "killzone": True,
            "session": "london",
            "bull_disp_3": 1.3, "bear_disp_3": 0.0}
    base.update(kw)
    return MarketState(**base)


# ------------------------------------------------------------ config
@pytest.mark.parametrize("kz", [1, 0, "true", "false", None, 1.0])
def test_config_killzone_only_non_bool_refused(kz):
    with pytest.raises(ValueError):
        ModeConfig(name="x", interval="5m", period="60d",
                   killzone_only=kz)


@pytest.mark.parametrize("thr", [0, 0.0, -1, -60.0])
def test_config_threshold_non_positive_refused(thr):
    with pytest.raises(ValueError):
        ModeConfig(name="x", interval="5m", period="60d", threshold=thr)


def test_config_clean_parity():
    m = ModeConfig(name="x", interval="5m", period="60d",
                   killzone_only=True, threshold=60.0)
    assert m.killzone_only is True and m.threshold == 60.0


# ------------------------------------------------------------ simulate
@pytest.mark.parametrize("kw,call", [
    ({"atr": float("nan")}, {"stop_buffer_atr": 0.25}),
    ({"atr": float("inf")}, {"stop_buffer_atr": 0.25}),
    ({"atr": "1.0"}, {"stop_buffer_atr": 0.25}),
    ({"atr": None}, {"stop_buffer_atr": 0.25}),
    ({"atr": True}, {"stop_buffer_atr": 0.25}),
    ({"targets": ["102.0"]}, {}),
    ({"targets": [True]}, {}),
    # tiny risk: stop 1e-7 below entry, no buffer
    ({"invalidation": 99.9999999}, {"stop_buffer_atr": 0.0}),
    # non-finite outcome: cost / risk overflows
    ({}, {"cost": 1e308}),
    ({"targets": [1e308]}, {}),
])
def test_simulate_corrupt_absent(kw, call):
    call.setdefault("horizon", 2)
    assert simulate_scalp(make_df(ROWS), _sig(**kw), **call) is None


def test_simulate_bool_string_ohlc_absent():
    df = make_df(ROWS)
    assert simulate_scalp(df, _sig(), horizon=2) is not None
    for col, vals in (("open", [True] * len(ROWS)),
                      ("close", ["100.0"] * len(ROWS)),
                      ("high", [None] * len(ROWS))):
        bad = df.copy()
        bad[col] = vals
        assert simulate_scalp(bad, _sig(), horizon=2) is None, col
    # corrupt ATR is irrelevant when no buffer is applied
    o = simulate_scalp(df, _sig(atr=float("nan")), horizon=2,
                       stop_buffer_atr=0.0)
    assert o is not None and math.isfinite(o.r_net)


# ------------------------------------------------------------ routing
def _outcome(r):
    s = GoldenSignal(index=0, timestamp="t", direction=1, score=70.0,
                     kind="continuation")
    return Outcome(signal=s, entry_index=1, exit_index=5,
                   exit_reason="stop", r_net=r, hold_bars=5)


def test_routing_overflow_mean_finite_loser_muted():
    cells = build_matrix([_outcome(-1e308)] * 40, [_state(index=0)])
    assert len(cells) == 1
    cell = next(iter(cells.values()))
    assert math.isfinite(cell.avg_r) and cell.avg_r == pytest.approx(-1e308)
    assert math.isfinite(cell.total_r)
    assert derive_route_table(cells).muted == frozenset(cells)


@pytest.mark.parametrize("cap", [0, 0.0, -5.0, "59", None, float("nan"),
                                 float("inf"), True])
def test_route_table_cap_validated(cap):
    table = RouteTable(muted=frozenset({("trend", "breakout")}), cap=cap)
    assert table.cap == 59.0


def test_derive_cap_in_range_threshold_junk_default():
    loser = {("trend", "breakout"): CellStats(n=40, avg_r=-0.5)}
    for junk in (0, -10.0, "60", None, float("nan"), float("inf"), True):
        assert derive_route_table(loser, golden_threshold=junk).cap == 59.0
    for thr in (0.5, 1.0, 2.0, 60.0):
        cap = derive_route_table(loser, golden_threshold=thr).cap
        assert 0 < cap < thr
    assert derive_route_table(loser, golden_threshold=60.0).cap == 59.0


# ------------------------------------------------------------ report
def _fake_run():
    return NS(mode=SWING, bars=1, start="a", end="b", years=1.0,
              peers_available={}, n_scanned=0, n_filtered=0,
              n_simulated=0, book={}, book_zero_cost={}, shadow={},
              shadow60={}, cost_r_mean=None, cost_r_median=None,
              cost_r_p90=None, exit_mix={})


def _fake_routing():
    return NS(cells={}, table=None, off_book60={}, on_book60={},
              off_book50={}, on_book50={}, off_shadow60={},
              on_shadow60={})


def _patch_report(monkeypatch, root):
    monkeypatch.setattr(mreport, "REPO_ROOT", root)
    monkeypatch.setattr(mreport, "run_mode", lambda *a, **k: _fake_run())
    monkeypatch.setattr(mreport, "run_swing_routing",
                        lambda *a, **k: _fake_routing())
    monkeypatch.setattr(mreport, "build_modes_report",
                        lambda *a, **k: "REPORT")


def test_report_tmp_symlink_not_written_through(tmp_path, monkeypatch):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep")
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "modes_results.json.tmp").symlink_to(victim)
    (tmp_path / "MODES.md.tmp").symlink_to(victim)
    _patch_report(monkeypatch, tmp_path)
    mreport.main5([])
    assert victim.read_text() == "keep"
    assert json.loads(
        (tmp_path / "data" / "modes_results.json").read_text())
    assert (tmp_path / "MODES.md").read_text() == "REPORT"


def test_report_symlink_result_refused(tmp_path, monkeypatch):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep")
    (tmp_path / "MODES.md").symlink_to(victim)
    _patch_report(monkeypatch, tmp_path)
    with pytest.raises((ValueError, OSError)):
        mreport.main5([])
    assert victim.read_text() == "keep"


def test_report_symlink_parent_refused(tmp_path, monkeypatch):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    root = tmp_path / "root"
    root.mkdir()
    (root / "data").symlink_to(elsewhere, target_is_directory=True)
    _patch_report(monkeypatch, root)
    with pytest.raises((ValueError, OSError)):
        mreport.main5([])
    assert not (elsewhere / "modes_results.json").exists()


# ------------------------------------------------------------ data
def test_data_cache_identity_and_refresh_type(tmp_path, monkeypatch):
    monkeypatch.setattr(mdata, "REPO_ROOT", tmp_path)
    gold_tag = mdata._tag("GC=F", "15m", "60d")
    # another symbol must not read gold's cache under gold's tag
    with pytest.raises(ValueError):
        mdata.load_intraday("SI=F", "15m", "60d", gold_tag)
    with pytest.raises(ValueError):
        mdata.load_intraday("GC=F", "5m", "60d", gold_tag)
    with pytest.raises(ValueError):
        mdata.load_intraday(123, "15m", "60d", gold_tag)
    for junk in ("true", "false", 1, 0, None):
        with pytest.raises(ValueError):
            mdata.load_intraday("GC=F", "15m", "60d", gold_tag,
                                refresh=junk)
        with pytest.raises(ValueError):
            mdata.load_mode_universe("15m", "60d", refresh=junk)


def test_data_cache_identity_clean_hit(tmp_path, monkeypatch):
    monkeypatch.setattr(mdata, "REPO_ROOT", tmp_path)
    (tmp_path / "data").mkdir()
    idx = pd.date_range("2026-01-01", periods=150, freq="15min", tz="UTC")
    frame = pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5,
         "volume": 10.0}, index=idx)
    tag = mdata._tag("GC=F", "15m", "60d")
    frame.to_csv(tmp_path / "data" / f"{tag}.csv")
    out = mdata.load_intraday("GC=F", "15m", "60d", tag)
    assert out is not None and len(out) == 150


# ------------------------------------------------------------ runner
def test_runner_junk_kind_state_false():
    assert signal_passes_mode(FAST_SCALP, _state(), _sig(index=10))
    for st in (None, "state", 123, NS(), NS(killzone=True)):
        assert signal_passes_mode(FAST_SCALP, st, _sig(index=10)) is False
    for kind in (["continuation"], 123, None, "", {"continuation"}):
        assert signal_passes_mode(
            FAST_SCALP, _state(), _sig(index=10, kind=kind)) is False
    # duck-typed junk mode: filter must not silently switch off
    junk_mode = NS(killzone_only=1, allowed_kinds=None,
                   min_displacement=0.0)
    assert signal_passes_mode(junk_mode, _state(killzone=False),
                              _sig(index=10)) is False
    junk_kinds = NS(killzone_only=False, allowed_kinds=123,
                    min_displacement=0.0)
    assert signal_passes_mode(junk_kinds, _state(),
                              _sig(index=10)) is False


# ------------------------------------------------------------ score
def _ticks():
    idx = pd.date_range("2026-01-01T00:01", periods=5, freq="1min",
                        tz="UTC")
    return pd.DataFrame({"bid": [100.5, 101.0, 102.5, 102.5, 102.5],
                         "ask": [100.7, 101.2, 102.7, 102.7, 102.7]},
                        index=idx)


def _cand(**kw):
    base = {"strategy": "hot", "trigger_ts": "2026-01-01T00:00:00Z",
            "direction": 1, "entry_reference": 100.0,
            "structural_stop": 99.0, "target_reference": 102.0,
            "spread": 0.2}
    base.update(kw)
    return base


def test_score_clean_win_parity():
    out = score_mod.score_candidates([_cand()], _ticks())
    assert out["totals"]["wins"] == 1
    assert out["scored"][0]["outcome"] == "win"
    assert math.isfinite(out["scored"][0]["r"])


@pytest.mark.parametrize("kw", [
    {"target_reference": 99.5},          # wrong side, long
    {"target_reference": 100.1},         # behind spread-adjusted entry
    {"direction": -1, "structural_stop": 101.0,
     "target_reference": 100.5},         # wrong side, short
    {"entry_reference": float("nan")},
    {"target_reference": float("inf")},
    {"structural_stop": float("-inf")},
    {"spread": float("nan")}, {"spread": -0.2}, {"spread": "0.2"},
    {"direction": 0}, {"direction": 2}, {"direction": True},
    {"direction": "1"}, {"direction": 1.5},
    {"expiry_ts": "not-a-date"}, {"expiry_ts": 12345},
    {"trigger_ts": "junk"}, {"entry_reference": "100"},
])
def test_score_invalid_candidates(kw):
    out = score_mod.score_candidates([_cand(**kw)], _ticks())
    assert out["totals"]["invalid_entry"] == 1
    assert out["totals"]["resolved"] == 0
    assert out["scored"][0]["outcome"] == "invalid_entry"


def test_score_main_empty_and_bad_horizon_nonzero(tmp_path):
    ticks_csv = tmp_path / "ticks.csv"
    ticks_csv.write_text(
        "time,bid,ask\n2026-01-01T00:01:00Z,100.5,100.7\n")
    empty = tmp_path / "empty.jsonl"
    empty.write_text("")
    assert score_mod.main([str(empty), str(ticks_csv)]) != 0
    good = tmp_path / "good.jsonl"
    good.write_text(json.dumps(
        {"event": {**_cand(), "event": "candidate_shadow"}}) + "\n")
    for horizon in ("0", "-5", "nan", "inf"):
        assert score_mod.main(
            [str(good), str(ticks_csv),
             "--horizon-minutes", horizon]) != 0
    # Scripts5 zero-evidence semantics: the one candidate is
    # open (tick 100.5/100.7 touches neither 99 stop nor 102
    # target), so nothing resolved — INCONCLUSIVE rc 3, never
    # a green 0 over zero evidence.
    assert score_mod.main([str(good), str(ticks_csv)]) == 3
    # A resolved candidate (bid reaches the 102 target) is the
    # honest rc 0.
    ticks_csv.write_text(
        "time,bid,ask\n2026-01-01T00:01:00Z,102.0,102.2\n")
    assert score_mod.main([str(good), str(ticks_csv)]) == 0


# ------------------------------------------------------------ compact
def test_compact_dangling_symlink_dst_refused(tmp_path):
    src = tmp_path / "j.jsonl"
    src.write_text('{"type": "trade", "ts": "2026-01-01"}\n')
    target = tmp_path / "target.jsonl"
    dst = tmp_path / "out.jsonl"
    dst.symlink_to(target)
    assert compact_journal.main([str(src), str(dst)]) == 2
    assert not target.exists()


def test_compact_invalid_date_kept_valid_old_dropped(tmp_path):
    src = tmp_path / "j.jsonl"
    src.write_text(
        '{"type": "book_judgment", "ts": "2020-99-99T00:00:00"}\n'
        '{"type": "book_judgment", "ts": "2020-02-30T00:00:00"}\n'
        '{"type": "book_judgment", "ts": "2020-01-01T00:00:00"}\n'
        '{"type": "trade", "ts": "2020-01-01"}\n')
    dst = tmp_path / "out.jsonl"
    assert compact_journal.main(
        [str(src), str(dst), "--cutoff", "2026-01-01"]) == 0
    kept = dst.read_text()
    assert "2020-99-99" in kept and "2020-02-30" in kept
    assert "2020-01-01T" not in kept and '"trade"' in kept


def test_compact_huge_keep_days_and_empty_source(tmp_path):
    src = tmp_path / "j.jsonl"
    src.write_text('{"type": "trade", "ts": "2026-01-01"}\n')
    dst = tmp_path / "out.jsonl"
    assert compact_journal.main(
        [str(src), str(dst), "--keep-days", str(10 ** 18)]) == 2
    assert not os.path.lexists(dst)
    empty = tmp_path / "empty.jsonl"
    empty.write_text("")
    assert compact_journal.main([str(empty), str(dst)]) != 0
    assert not os.path.lexists(dst)


# ------------------------------------------------------------ risk_reset
def test_risk_reset_missing_state_rc2(tmp_path):
    rc = risk_reset.main(
        ["--reason", "x", "--state", str(tmp_path / "nope.json"),
         "--journal", str(tmp_path / "j.jsonl")])
    assert rc == 2


def test_risk_reset_kill_path_without_switch_rc2(tmp_path):
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"halted": False}))
    kill = tmp_path / "KILL"
    kill.write_text("stop")
    rc = risk_reset.main(
        ["--reason", "x", "--state", str(state),
         "--journal", str(tmp_path / "j.jsonl"),
         "--kill-path", str(kill)])
    assert rc == 2
    assert kill.exists()


@pytest.mark.parametrize("flag", ["--state", "--journal", "--kill-path"])
def test_risk_reset_empty_path_rc2(tmp_path, flag):
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"halted": False}))
    argv = ["--reason", "x", "--state", str(state),
            "--journal", str(tmp_path / "j.jsonl")]
    if flag == "--kill-path":
        argv += ["--kill-switch", "--kill-path", ""]
    else:
        argv[argv.index(flag) + 1] = ""
    assert risk_reset.main(argv) == 2


# ------------------------------------------------------------ backtests
@pytest.mark.parametrize("prov", [
    {}, {"window": {}},
    {"tick_window": "junk"},
    {"tick_window": {"start": "junk", "end": "2026-02-01", "rows": 5}},
    {"tick_window": {"start": "2026-02-01", "end": "2026-01-01",
                     "rows": 5}},
    {"tick_window": {"start": None, "end": "2026-02-01", "rows": 5}},
    {"tick_window": {"start": "2026-01-01", "end": "2026-03-01",
                     "rows": 0}},
    {"tick_window": {"start": "2026-01-01", "end": "2026-03-01",
                     "rows": "many"}},
])
def test_mt5_full_corrupt_missing_tick_window_blocks(prov):
    assert mt5full._check_tick_window(prov, {}, False) is not None
    assert mt5full._check_tick_window(prov, {}, True) is not None


def test_mt5_full_valid_tick_window_parity():
    long_prov = {"tick_window": {"start": "2026-01-01",
                                 "end": "2026-03-15", "rows": 1000}}
    assert mt5full._check_tick_window(long_prov, {}, False) is None
    short_prov = {"tick_window": {"start": "2026-01-01",
                                  "end": "2026-01-02", "rows": 1000}}
    assert mt5full._check_tick_window(short_prov, {}, False) is not None
    assert mt5full._check_tick_window(short_prov, {}, True) is None


def test_mt5_full_coverage_missing_ticks_nonzero(tmp_path, monkeypatch):
    monkeypatch.setattr(mt5full, "_ensure_data",
                        lambda args: (None, None, {}))
    monkeypatch.setattr(mt5full, "coverage_report", lambda *a: {})
    monkeypatch.setattr(
        mt5full, "load_native_frames",
        lambda *a: ({}, {"window": {"start": "2026-01-01",
                                    "end": "2026-02-01"}}))

    def _missing(*a):
        raise mt5full.MissingNativeData(["ticks"])

    monkeypatch.setattr(mt5full, "load_native_ticks", _missing)
    args = NS(cache_dir=str(tmp_path), symbol="XAUUSDm")
    assert mt5full._print_coverage(args) != 0


@pytest.mark.parametrize("bad", ["0", "-3"])
def test_max_ticks_non_positive_refused_both(bad, tmp_path):
    assert bfe.main(["--max-ticks", bad]) == 2
    rc = replay_mod.main(
        ["--m1", str(tmp_path / "a.csv"), "--m5", str(tmp_path / "b.csv"),
         "--m15", str(tmp_path / "c.csv"),
         "--ticks", str(tmp_path / "t.csv"),
         "--store", str(tmp_path / "s.db"),
         "--out", str(tmp_path / "o.jsonl"), "--max-ticks", bad])
    assert rc == 2
    with pytest.raises(ValueError):
        replay_mod.replay(symbol="XAUUSD", ticks=pd.DataFrame(),
                          frames={}, store_path=tmp_path / "s.db",
                          output_path=tmp_path / "o.jsonl",
                          max_ticks=int(bad))


# ------------------------------------------------------------ paper
@pytest.mark.parametrize("balance", [float("nan"), float("inf"), 0, -12,
                                     True, "12", None])
def test_paper_balance_finite_positive(balance, tmp_path):
    with pytest.raises(ValueError):
        paper.run_shadow(csv_path=tmp_path / "nope.csv", balance=balance,
                         journal_path=tmp_path / "j.jsonl")


def test_paper_main_bad_balance_nonzero(tmp_path):
    # Argparse refusal raises SystemExit(2) (scripts7b neighbour
    # contract), never a returned code a library caller could
    # mistake for a handled refusal.
    with pytest.raises(SystemExit) as exc:
        paper.main(["--csv", str(tmp_path / "nope.csv"),
                    "--balance", "nan",
                    "--journal", str(tmp_path / "j.jsonl")])
    assert exc.value.code == 2


# ------------------------------------------------------------ range report
def test_range_promotion_report_real_module(tmp_path, capsys):
    journal = tmp_path / "j.jsonl"
    journal.write_text("")
    out_json = tmp_path / "out.json"
    rc = rpr.main([str(journal), "--json", str(out_json)])
    # Zero candidates evaluated is INCONCLUSIVE (rc3), not a
    # successful evaluation (scripts5a); the JSON still lands.
    assert rc == 3
    assert "insufficient_data" in capsys.readouterr().out
    snapshot = json.loads(out_json.read_text())
    assert snapshot["routes"]


# ------------------------------------------------------------ validate
@pytest.mark.parametrize("mod", [validate_forecast, validate_judgment])
def test_validate_out_json_conflict_and_empty_journal(mod, tmp_path):
    empty = tmp_path / "empty.jsonl"
    empty.write_text("")
    assert mod.main(["--journal", str(empty)]) != 0
    journal = tmp_path / "j.jsonl"
    journal.write_text("{}\n")
    out = tmp_path / "report.md"
    assert mod.main(["--journal", str(journal), "--json",
                     "--out", str(out)]) != 0
    assert not out.exists()
    assert mod.main(["--journal", str(journal)]) == 0
