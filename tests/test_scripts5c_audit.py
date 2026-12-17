"""Scripts5 slice-C audit: replay/experiment/variant measurement CLIs.

Degenerate inputs must not fabricate expectancy/PASS/EARN, write
through symlinks, emit NaN/Infinity JSON, or exit 0 on zero
evidence.  Destructive probes use scratch dirs only.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO))

NAN = float("nan")
INF = float("inf")
BOOK0 = {"trades": 0, "win_rate": 0.0, "pf": 0.0, "avg_r": 0.0,
         "return_pct": 0.0, "max_dd_pct": 0.0, "sharpe": 0.0,
         "avg_hold": 0.0}
SHADOW0 = {"n": 0, "win_rate": 0.0, "pf": 0.0, "avg_r": 0.0, "win": 0.0}


def _clean(row: str) -> None:
    low = row.lower()
    assert "nan" not in low and "inf" not in low.replace(
        "inconclusive", ""), row


# ---------------------------------------------------------- row cells
@pytest.mark.parametrize("modname,bookfn,shadowfn", [
    ("experiment_body_stop", "_book_row", "_shadow_row"),
    ("experiment_bodybreak_confirm", "_book_row", "_shadow_row"),
    ("experiment_engulf_trigger", "_book_row", "_shadow_row"),
    ("experiment_marco_sweep", "_book_row", "_shadow_row"),
    ("experiment_choch_fvg", "_fmt_book", "_fmt_shadow"),
    ("experiment_ote_entry", "_fmt_book", "_fmt_shadow"),
    ("experiment_retest_entry", "_fmt_book", "_fmt_shadow"),
    ("experiment_trendline_claims", "_book_row", "_shadow_row"),
])
def test_zero_sample_rows_are_inconclusive_not_zero_expectancy(
        modname, bookfn, shadowfn):
    mod = __import__(modname)
    for row in (getattr(mod, bookfn)("x", dict(BOOK0)),
                getattr(mod, shadowfn)("x", dict(SHADOW0))):
        assert "INCONCLUSIVE" in row, row
        assert "+0.000" not in row and "0.0%" not in row, row
        _clean(row)


@pytest.mark.parametrize("modname,bookfn,shadowfn", [
    ("experiment_body_stop", "_book_row", "_shadow_row"),
    ("experiment_choch_fvg", "_fmt_book", "_fmt_shadow"),
    ("experiment_ote_entry", "_fmt_book", "_fmt_shadow"),
    ("experiment_trendline_claims", "_book_row", "_shadow_row"),
])
def test_nonfinite_and_no_loss_pf_rows(modname, bookfn, shadowfn):
    mod = __import__(modname)
    book = dict(BOOK0, trades=5, win_rate=100.0, pf=INF, avg_r=1.0,
                return_pct=5.0)
    row = getattr(mod, bookfn)("x", book)
    assert "n/a" in row, row  # no losses: PF undefined, not "inf"
    _clean(row)
    bad = dict(book, pf=1.5, avg_r=NAN)
    row = getattr(mod, bookfn)("x", bad)
    assert "invalid" in row, row
    _clean(row)
    bad_s = dict(SHADOW0, n=3, pf=-1.0, avg_r=0.5, win_rate=50.0)
    row = getattr(mod, shadowfn)("x", bad_s)
    assert "invalid" in row, row


def test_candles_divergence_opening_rows_zero_and_nonfinite():
    import experiment_candles as candles
    import experiment_divergence as div
    import experiment_opening_range as opening

    row = candles._fmt_row("x", dict(SHADOW0))
    assert "INCONCLUSIVE" in row
    row = candles._fmt_row("x", dict(SHADOW0, n=4, pf=INF, avg_r=1.0,
                                     win_rate=100.0))
    assert "n/a" in row
    _clean(row)
    res = NS(book60=dict(BOOK0), n_signals=0, shadow60=dict(SHADOW0))
    assert "INCONCLUSIVE" in div._book_row("x", res)
    assert "INCONCLUSIVE" in div._ctx_row("x", dict(SHADOW0))
    assert "INCONCLUSIVE" in opening._row("x", dict(BOOK0))
    row = opening._row("x", dict(BOOK0, trades=3, pf=NAN, avg_r=0.1))
    assert "invalid" in row
    _clean(row)


def test_trendline_quality_row_zero_touches():
    import experiment_trendline_claims as mod
    q = {"n_lines": 0, "n_touches": 0, "bounce_rate": 0.0,
         "mean_adverse_atr": 0.0, "median_adverse_atr": 0.0,
         "failed_touch_rate": 0.0}
    assert "INCONCLUSIVE" in mod._q_row("x", q)
    q = dict(q, n_lines=2, n_touches=3, bounce_rate=NAN)
    assert "invalid" in mod._q_row("x", q)


def test_opening_range_both_grids_fail_exits_nonzero(monkeypatch):
    import experiment_opening_range as mod

    def boom(grid):
        raise RuntimeError("no data")
    monkeypatch.setattr(mod, "run_experiment", boom)
    assert mod.main() == 1


def test_opening_range_one_grid_fail_is_not_clean_success(monkeypatch):
    import experiment_opening_range as mod
    good = NS(bars=10, start="a", end="b", n_sessions=1, n_setups=1,
              n_fills=1, n_cancelled=0, n_gated=0, n_bias_blocked=0,
              variants={})

    def half(grid):
        if grid == "1m":
            raise RuntimeError("no 1m")
        return good
    monkeypatch.setattr(mod, "run_experiment", half)
    assert mod.main() == 1


# ------------------------------------------------------------- EARN
def test_candle_hier_earn_requires_measured_solo():
    import candle_hier_variants as mod
    good = {"n": 40, "exp": 0.2, "h1": 0.1, "h2": 0.3}
    assert mod._earns({"n": 0, "exp": None}, good) is False
    assert mod._earns({"n": 40, "exp": 0.25}, good) is False
    assert mod._earns({"n": 40, "exp": 0.1}, good) is True
    assert mod._earns({"n": 40, "exp": NAN},
                      dict(good, exp=INF)) is False
    assert mod._earns({"n": 40, "exp": 0.1},
                      dict(good, h1=None)) is False


# ------------------------------------------- session / management
def _guarded_import(name):
    src = (REPO / "scripts" / f"{name}.py").read_text()
    if '__name__ == "__main__"' not in src:
        pytest.fail(f"{name} executes measurement at import time")
    return __import__(name)


def test_session_stat_zero_one_and_nonfinite():
    mod = _guarded_import("session_variants")
    empty = pd.DataFrame({"r": pd.Series([], dtype=float)})
    s = mod.stat(empty)
    assert s == {"n": 0, "exp": None, "h1": None, "h2": None}
    one = pd.DataFrame({"r": [0.5]})
    s = mod.stat(one)
    assert s["n"] == 1 and s["exp"] == 0.5 and s["h1"] is None
    bad = pd.DataFrame({"r": [0.5, NAN, INF]})
    s = mod.stat(bad)
    assert s["n"] == 1 and s["invalid"] == 2
    json.dumps(s, allow_nan=False)


def test_session_h4_bias_uses_only_closed_h4_bars():
    mod = _guarded_import("session_variants")
    # H4 bar opening 00:00 closes 04:00; its +1 bias must not be
    # visible to an M15 bar closing 01:15 (lookahead), only after.
    h4 = pd.DataFrame({
        "t": pd.to_datetime(["2026-01-01 00:00", "2026-01-01 04:00"],
                            utc=True),
        "bias": [1, -1]})
    m15 = pd.DataFrame({
        "t": pd.to_datetime(["2026-01-01 01:00", "2026-01-01 04:00",
                             "2026-01-01 08:00"], utc=True)})
    got = list(mod._bias_asof(m15, h4))
    assert pd.isna(got[0]), got
    assert got[1] == 1, got       # first H4 closed by M15 04:00 close
    assert got[2] == -1, got


def test_management_unknown_policy_and_empty_summary():
    mod = _guarded_import("management_variants")
    with pytest.raises(ValueError):
        mod.simulate("Z", [], [], [], [], [])
    assert mod._summarize([]) == {"n": 0, "exp": None, "total": None,
                                  "h1": None, "h2": None}
    s = mod._summarize([1.0, NAN])
    assert s["n"] == 1 and s["invalid"] == 1
    json.dumps(s, allow_nan=False)


def test_management_corrupt_rows_refused(tmp_path):
    mod = _guarded_import("management_variants")
    p = tmp_path / "m15.csv"
    p.write_text("time,open,high,low,close\n"
                 "2026-01-01,100,101,99,nan\n")
    with pytest.raises(ValueError):
        mod.load_rows(p)
    p.write_text("time,open,high,low,close\n"
                 "2026-01-01,100,98,99,100\n")  # high < low
    with pytest.raises(ValueError):
        mod.load_rows(p)


# ------------------------------------------------- remeasure/entry
def test_remeasure_summarize_nonfinite_blocks_wire():
    import remeasure_m1bos as mod
    s = mod.summarize([0.5] * 30 + [NAN])
    assert s["invalid"] == 1 and s["wire"] is False
    s = mod.summarize([0.5] * 30 + ["junk", True])
    assert s["invalid"] == 2 and s["wire"] is False
    json.dumps(s, allow_nan=False)


def test_remeasure_main_unknown_name_and_missing_argv(tmp_path):
    import remeasure_m1bos as mod
    assert mod.main(["remeasure_m1bos.py"]) == 2
    assert mod.main(["remeasure_m1bos.py", str(tmp_path),
                     "no_such_playbook_xyz"]) == 2


def test_entry_approach_main_rejects_unlisted_and_missing(tmp_path):
    import entry_approach as mod
    assert mod.main(["entry_approach.py"]) == 2
    # a registered name outside the 28 used to print nothing, exit 0
    assert mod.main(["entry_approach.py", str(tmp_path),
                     "macd_momentum_h1"]) == 2


def test_load_frames_refuses_corrupt_bars(tmp_path):
    import remeasure_m1bos as mod
    cols = "time,open,high,low,close,volume\n"
    for tf in mod.TFS:
        (tmp_path / f"mt5-{tf}-20260101-20260102.csv").write_text(
            cols + "2026-01-01 00:00,100,101,99,100,1\n"
                   "2026-01-01 00:00,100,102,99,101,1\n")  # dup time
    with pytest.raises(ValueError):
        mod.load_frames(tmp_path)
    for tf in mod.TFS:
        (tmp_path / f"mt5-{tf}-20260101-20260102.csv").write_text(
            cols + "2026-01-01 00:00,100,101,99,nan,1\n")
    with pytest.raises(ValueError):
        mod.load_frames(tmp_path)


# ---------------------------------------------- argparse / exits
@pytest.mark.parametrize("modname,extra", [
    ("funnel_seam_replay", ["--tmpdir", "X", "--out", "Y"]),
    ("store_trigger_replay", []),
    ("refusal_split_replay", []),
    ("family_binding_probe", []),
])
@pytest.mark.parametrize("bad", [
    ["--days", "100000"], ["--frame-bars", "100000000"],
])
def test_replay_cli_huge_args_exit2_before_mkdir(
        monkeypatch, tmp_path, modname, extra, bad):
    mod = __import__(modname)
    tmpdir = tmp_path / "replay_tmp"
    argv = [modname, *bad, "--tmpdir", str(tmpdir)]
    if "--out" in extra:
        argv += ["--out", str(tmp_path / "o.json")]
    monkeypatch.setattr(sys, "argv", argv)
    assert mod.main() == 2
    assert not tmpdir.exists()


def test_funnel_huge_max_steps_exit2(monkeypatch, tmp_path):
    import funnel_seam_replay as mod
    monkeypatch.setattr(sys, "argv", [
        "funnel", "--max-steps", "999999999999",
        "--tmpdir", str(tmp_path / "t"), "--out", str(tmp_path / "o")])
    assert mod.main() == 2
    assert not (tmp_path / "t").exists()


def test_funnel_out_symlink_refused(monkeypatch, tmp_path):
    import funnel_seam_replay as mod
    victim = tmp_path / "victim.json"
    victim.write_text("keep")
    link = tmp_path / "out.json"
    link.symlink_to(victim)
    monkeypatch.setattr(sys, "argv", [
        "funnel", "--tmpdir", str(tmp_path / "t"),
        "--out", str(link)])
    assert mod.main() == 2
    assert victim.read_text() == "keep"
    assert not (tmp_path / "t").exists()


def test_measure_evidence_degenerate_args_and_zero_samples(
        monkeypatch, tmp_path):
    import measure_evidence as mod
    m5 = tmp_path / "m5.csv"
    m15 = tmp_path / "m15.csv"
    m5.write_text("ts,open,high,low,close\n")
    m15.write_text("ts,open,high,low,close\n")
    base = ["--m5", str(m5), "--m15", str(m15)]
    for bad in (["--window", "100000000"], ["--step", "0"],
                ["--horizon-bars", "100000000"],
                ["--spread", "nan"], ["--spread", "inf"],
                ["--spread", "-1"], ["--spread", "100000"]):
        assert mod.main(base + bad) == 2, bad
    # Header-only frames are refused at load (8a: empty is
    # corrupt evidence, rc2 — never exit 0; zero RESOLVED
    # samples on real bars is the rc3 INCONCLUSIVE path).
    assert mod.main(base) == 2


def test_measure_evidence_out_symlink_refused_before_write(
        tmp_path):
    import measure_evidence as mod
    victim = tmp_path / "victim.json"
    victim.write_text("keep")
    link = tmp_path / "out.json"
    link.symlink_to(victim)
    m5 = tmp_path / "m5.csv"
    m5.write_text("ts,open,high,low,close\n")
    rc = mod.main(["--m5", str(m5), "--m15", str(m5),
                   "--out", str(link)])
    assert rc == 2
    assert victim.read_text() == "keep"


@pytest.mark.parametrize("modname", [
    "fib_ext_replay", "owner_method_replay", "owner_shape_replay",
    "geometry_variants", "invfloor_variants", "floor_repair_replay",
    "funnel_seam_expectancy", "strictness_replay",
])
def test_out_symlink_refused_before_compute(monkeypatch, tmp_path,
                                           modname):
    mod = __import__(modname)
    victim = tmp_path / "victim.json"
    victim.write_text("keep")
    link = tmp_path / "out.json"
    link.symlink_to(victim)
    monkeypatch.setattr(sys, "argv", [modname, "--out", str(link)])
    assert mod.main() == 2
    assert victim.read_text() == "keep"


def test_fx_pairs_out_symlink_and_empty_symbols(tmp_path, monkeypatch):
    import fx_pairs_replay as mod
    victim = tmp_path / "victim.json"
    victim.write_text("keep")
    link = tmp_path / "out.json"
    link.symlink_to(victim)
    monkeypatch.setattr(sys, "argv",
                        ["fx", str(tmp_path), "--out", str(link)])
    assert mod.main() == 2
    assert victim.read_text() == "keep"
    monkeypatch.setattr(mod, "measure_export",
                        lambda path: {"symbols": {}})
    monkeypatch.setattr(sys, "argv", ["fx", str(tmp_path)])
    assert mod.main() == 3
    monkeypatch.setattr(mod, "measure_export", lambda path: {
        "symbols": {"EURUSD": {"exp": INF}}})
    assert mod.main() == 2  # non-finite result never printed as JSON


def test_smc_crosscheck_json_symlink_refused(tmp_path, monkeypatch):
    import smc_crosscheck as mod
    victim = tmp_path / "victim.json"
    victim.write_text("keep")
    link = tmp_path / "out.json"
    link.symlink_to(victim)
    monkeypatch.setattr(sys, "argv",
                        ["smc", str(tmp_path / "x.csv"),
                         "--json", str(link)])
    assert mod.main() == 2
    assert victim.read_text() == "keep"


def test_measure_context_maps_out_symlink_refused(tmp_path):
    import measure_context_maps as mod
    victim = tmp_path / "victim.json"
    victim.write_text("keep")
    link = tmp_path / "maps.json"
    link.symlink_to(victim)
    assert mod.main(["--out", str(link)]) == 2
    assert victim.read_text() == "keep"


def test_measure_context_overall_zero_and_nonfinite():
    import measure_context_maps as mod
    assert mod._overall_avg_r([]) is None
    assert mod._overall_avg_r([NS(r_net=1.0), NS(r_net=-0.5)]) == 0.25
    assert mod._overall_avg_r([NS(r_net=NAN)]) is None


# ------------------------------------------------------ monday sim
def test_monday_sim_empty_registry_cannot_pass(monkeypatch):
    import monday_open_sim as mod
    monkeypatch.setattr(mod, "PLAYBOOK_NAMES", [])
    # Explicit argv: main() reads sys.argv (pytest's own flags
    # refuse rc2 — the argv guard working as designed).
    assert mod.main([]) == 1


# ------------------------------------------------- score / corrupt
def test_score_corrupt_jsonl_line_not_silently_dropped(
        tmp_path, monkeypatch):
    import score_hot_scalp_replay as mod
    replay = tmp_path / "r.jsonl"
    replay.write_text(
        '{"event": "candidate_shadow", "strategy": "s",'
        ' "direction": 1, "entry_reference": 100,'
        ' "structural_stop": 99, "target_reference": 102,'
        ' "trigger_ts": "2026-01-01T00:00:00"}\n'
        "{corrupt loser line\n")
    ticks = tmp_path / "t.csv"
    ticks.write_text("time,bid,ask\n2026-01-01 00:01,103,103.2\n")
    assert mod.main([str(replay), str(ticks)]) == 2


def test_score_huge_horizon_and_crossed_ticks(tmp_path):
    import score_hot_scalp_replay as mod
    replay = tmp_path / "r.jsonl"
    replay.write_text(
        '{"event": "candidate_shadow", "strategy": "s",'
        ' "direction": 1, "entry_reference": 100,'
        ' "structural_stop": 99, "target_reference": 102,'
        ' "trigger_ts": "2026-01-01T00:00:00"}\n')
    ticks = tmp_path / "t.csv"
    ticks.write_text("time,bid,ask\n2026-01-01 00:01,103,102\n")
    assert mod.main([str(replay), str(ticks),
                     "--horizon-minutes", "1e12"]) == 2
    # crossed quote (ask < bid) is corrupt, not a win mint
    cand = [{"strategy": "s", "direction": 1, "entry_reference": 100,
             "structural_stop": 99, "target_reference": 102,
             "trigger_ts": "2026-01-01T00:00:00"}]
    frame = pd.DataFrame(
        {"bid": [103.0], "ask": [102.0]},
        index=pd.DatetimeIndex(["2026-01-01 00:01"]))
    out = mod.score_candidates(cand, frame)
    assert out["totals"]["wins"] == 0
    assert out["totals"]["open"] == 1


# ------------------------------------------- hierarchical / misc
def test_hierarchical_simulate_rejects_degenerate_signal():
    import experiment_hierarchical_entry as mod
    df = pd.DataFrame(
        {"open": [100.0], "high": [101.0], "low": [99.0],
         "close": [100.0]},
        index=pd.DatetimeIndex(["2026-01-01"], tz="UTC"))
    for sig in (NS(direction=0, entry_zone=(99.0, 101.0), index=0,
                   atr=1.0),
                NS(direction=1, entry_zone=(NAN, 101.0), index=0,
                   atr=1.0),
                NS(direction=1, entry_zone=(99.0, 101.0), index=0,
                   atr=NAN),
                NS(direction=1, entry_zone=(99.0, INF), index=0,
                   atr=1.0),
                NS(direction=1, entry_zone=(99.0, 101.0), index=99,
                   atr=1.0)):
        assert mod.simulate_hierarchical(sig, df) is None


def test_qm_checklist_stats_empty_half_not_nan(capsys):
    import qm_checklist_replay as mod
    frame = pd.DataFrame({"r": [1.0],
                          "time": pd.to_datetime(["2026-01-01"])})
    mod.stats(frame, "one")
    out = capsys.readouterr().out
    assert "nan" not in out.lower(), out
    assert "n/a" in out


def test_bollinger_zero_sample_not_fabricated(monkeypatch, capsys):
    import experiment_bollinger_trends as mod
    book = dict(BOOK0)
    rep = NS(bars=0, start="a", end="b", years=0.0,
             squeeze=NS(n_episodes=0, mag_mean_atr=NAN,
                        mag_base_mean_atr=NAN, n_breakouts=0,
                        brk_drift_mean_atr=NAN, brk_win_rate=NAN,
                        ctx_hit_rate=NAN, ctx_n=0, book=book,
                        breakout_n_h1=0, book_h1=book,
                        breakout_n_h2=0, book_h2=book),
             walk=NS(n_with=0, avg_r_with=NAN, pf_with=NAN,
                     win_with=NAN, avg_r_with_h1=NAN,
                     avg_r_with_h2=NAN, n_without=0,
                     avg_r_without=NAN, pf_without=NAN,
                     win_without=NAN),
             rejection=NS(n_events=0, drift_8=NAN, drift_12=NAN,
                          drift_24=NAN, base_24=NAN, win_24=NAN,
                          drift_24_h1=NAN, drift_24_h2=NAN))
    monkeypatch.setattr(mod, "run_bollinger", lambda: rep)
    assert mod.main() == 3
    out = capsys.readouterr().out
    assert "nan" not in out.lower() and "INCONCLUSIVE" in out


def test_sensitivity_zero_bars_inconclusive(monkeypatch, capsys):
    import sensitivity_marco_touches as mod
    monkeypatch.setattr(mod, "load_gold_h1",
                        lambda: pd.DataFrame({"close": []}))
    assert mod.main() == 3
    assert "INCONCLUSIVE" in capsys.readouterr().out


def test_failure_modes_median_not_nan(capsys):
    import experiment_failure_modes as mod
    dg = NS(strategy="s", n_signals=1, n_trades=1, n_losers=1,
            n_other_exits=0,
            records=[NS(kind=NS(value="timing"), session="asia",
                        drift_24=None, max_recovery_24=None)],
            split=lambda: {"direction": 0, "timing": 1, "neither": 0,
                           "insufficient": 0},
            split_by_half=lambda: {
                h: {"direction": 0, "timing": 1, "neither": 0,
                    "insufficient": 0} for h in ("H1", "H2")})
    mod._print_diags([dg])
    out = capsys.readouterr().out
    assert "nan" not in out.lower(), out
    assert mod._pct(1, 0) == "n/a"
    assert mod._pct(NAN, 3) == "n/a"  # type: ignore[arg-type]


def test_placement_pf_inf_and_zero_not_printed_raw(monkeypatch, capsys):
    import experiment_placement as mod
    probe = NS(name="p", n_trades=0, win_rate=NAN, avg_r=NAN, pf=INF,
               h1_avg_r=NAN, h2_avg_r=NAN)
    rep = NS(bars=0, start="a", end="b", probes=[probe])
    monkeypatch.setattr(mod, "run_placement", lambda fail_bars: rep)
    monkeypatch.setattr(mod, "load_gold_h1",
                        lambda: pd.DataFrame({"close": []}))
    monkeypatch.setattr(mod, "read_and_featurize", lambda df: [])
    monkeypatch.setattr(mod, "wedge_breakout_drift", lambda df, st: {
        "n_wedges": 0,
        **{k: {"n": 0, "mean_drift": NAN, "win_rate": NAN}
           for k in ("all", "in_trend", "counter")}})
    assert mod.main() == 3
    out = capsys.readouterr().out
    assert "nan" not in out.lower() and "inf" not in out.lower()


def test_validation_window_zero_signals_inconclusive(monkeypatch, capsys):
    import experiment_validation_window as mod
    idx = pd.DatetimeIndex(["2026-01-01", "2026-01-02"], tz="UTC")
    df = pd.DataFrame({"close": [1.0, 1.0]}, index=idx)
    monkeypatch.setattr(mod, "load_oanda", lambda *a: df)
    monkeypatch.setattr(mod, "read_and_featurize", lambda df, cfg: [])
    monkeypatch.setattr(
        mod, "SweepReversalPlaybook",
        lambda: NS(detector=NS(scan=lambda states: [])))
    assert mod.main() == 3
    out = capsys.readouterr().out
    assert "INCONCLUSIVE" in out and "PF=0.00" not in out


def test_imbalance_empty_frame_inconclusive(monkeypatch, capsys):
    import experiment_imbalance as mod
    monkeypatch.setattr(mod, "load_gold_h1",
                        lambda: pd.DataFrame({"close": []}))
    assert mod.main() == 3
    assert "INCONCLUSIVE" in capsys.readouterr().out


@pytest.mark.parametrize("modname", [
    "composition_replay", "sequence_replay", "trend_replay",
    "patterns_replay", "patterns_mtf_replay", "ob_definitions_replay",
    "ob_liquidity_replay",
])
def test_print_only_replays_reject_junk_argv(modname, monkeypatch):
    """--help/junk used to start a full replay ignoring argv."""
    mod = __import__(modname)
    monkeypatch.setattr(sys, "argv", [modname, "--bogus-flag"])
    with pytest.raises(SystemExit) as exc:
        mod.main()
    assert exc.value.code == 2


def test_no_allow_nan_missing_in_scope_json_writers():
    scope = []
    for pat in ("*_replay.py", "experiment_*.py", "*_variants.py",
                "measure_*.py", "sensitivity_*.py", "score_*.py",
                "smc_crosscheck.py", "family_binding_probe.py",
                "funnel_*.py", "monday_open_sim.py", "ob_*.py",
                "remeasure_m1bos.py", "entry_approach.py"):
        scope += list((REPO / "scripts").glob(pat))
    offenders = []
    for path in sorted(set(scope)):
        for lineno, line in enumerate(
                path.read_text().splitlines(), 1):
            if "json.dumps(" in line or "json.dump(" in line:
                # allow_nan may sit on a continuation line
                window = "\n".join(path.read_text().splitlines()[
                    lineno - 1:lineno + 6])
                if "allow_nan=False" not in window:
                    offenders.append(f"{path.name}:{lineno}")
    assert offenders == [], offenders


def test_math_sanity():
    assert math.isfinite(1.0)
