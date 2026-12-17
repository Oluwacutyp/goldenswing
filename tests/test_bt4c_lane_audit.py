"""bt4 slice C audit: validation / family measurement / ablation /
context+aoc ablation / mtf hierarchy / walkforward degenerate and
lookahead seams.  Failing-first: every assert names a hole where an
empty/tiny/forged input produced a verdict, a winner, a booked trade,
or a crash instead of failing closed."""
import json
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest import aoc_ablation, context_ablation, validation
from goldenswing.backtest import mtf_hierarchy as mh
from goldenswing.backtest.ablation import (
    AblationResult,
    ConfigResult,
    build_features_report,
    run_ablation,
    verdict_for,
)
from goldenswing.backtest.family_measurement import measure_outcome, summarize_family
from goldenswing.backtest.validation import (
    SuiteResult,
    ValResult,
    pick_winner,
    run_config,
    run_suite,
    suite_to_json,
)

NAN = float("nan")
INF = float("inf")


def _df(n=300, start="2026-01-01", freq="1h"):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    return pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0,
                         "close": 100.0, "volume": 1.0}, index=idx)


_WIN = ("2026-01-01 00:00:00+00:00", "2026-01-13 11:00:00+00:00",
        300, "a" * 64)


def _cr(ret, avg, trades=199, n=199, window=_WIN):
    return ConfigResult(
        name="x", n_signals=n,
        book60={"return_pct": ret, "trades": trades},
        book50={}, shadow={}, shadow60={"avg_r": avg, "n": n},
        window=window)


def _vr(ret, dd, trades=199, window=_WIN):
    return ValResult(
        name="x", n_signals=trades,
        book60={"return_pct": ret, "max_dd_pct": dd, "trades": trades},
        book50={}, shadow60={}, window=window)


# ---------------------------------------------------------- verdicts
def test_verdict_tiny_or_forged_counts_unmeasured():
    # Empty baseline vs a 1-trade family used to read ADDS.
    assert verdict_for(_cr(0, 0, 0, 0), _cr(5, 2.0, 1, 1)) == "UNMEASURED"
    assert verdict_for(_cr(0, 0), _cr(5, 0.1, 14, 199)) == "UNMEASURED"
    assert verdict_for(_cr(0, 0), _cr(5, 0.1, 199, 14)) == "UNMEASURED"
    # Forged counts: bool / string / negative / float are not counts.
    for bad in (True, "199", -5, 199.5, NAN):
        assert verdict_for(_cr(0, 0), _cr(5, 0.1, bad, 199)) == "UNMEASURED"
        assert verdict_for(_cr(0, 0), _cr(5, 0.1, 199, bad)) == "UNMEASURED"
    # Impossible return (equity floored at -100%) is forged, not a delta.
    assert verdict_for(_cr(-150, 0), _cr(5, 0.1)) == "UNMEASURED"
    # Different windows/data must never be compared.
    w1 = _WIN
    w2 = ("2026-02-01 00:00:00+00:00", "2026-02-13 11:00:00+00:00",
          300, "b" * 64)
    assert verdict_for(_cr(0, 0, window=w1),
                       _cr(5, 0.1, window=w2)) == "UNMEASURED"
    # Clean measured comparison still verdicts.
    assert verdict_for(_cr(0, 0, window=w1),
                       _cr(5, 0.1, window=w1)) == "ADDS"
    assert verdict_for(_cr(0, 0), _cr(-5, -0.1)) == "DILUTES"


def test_pick_winner_tiny_forged_or_cross_window():
    # 1-trade +50% must not beat a measured 199-trade +25%.
    assert pick_winner(_vr(50, 1, trades=1),
                       _vr(25, 5)).book60["return_pct"] == 25
    # Forged drawdown / return makes that side unmeasured.
    assert pick_winner(_vr(20, -5), _vr(20.5, 3)).book60[
        "max_dd_pct"] == 3
    assert pick_winner(_vr(20, 150), _vr(20.5, 3)).book60[
        "max_dd_pct"] == 3
    assert pick_winner(_vr(-150, 100), _vr(-160, 100)) is not None
    assert pick_winner(_vr(-150, 100),
                       _vr(0, 5)).book60["return_pct"] == 0
    # Cross-window: no winner invented (keeps a, like both-unmeasured).
    a = _vr(50, 1)
    b = _vr(25, 5, window=("2026-02-01 00:00:00+00:00",
                            "2026-02-13 11:00:00+00:00", 300,
                            "b" * 64))
    assert pick_winner(a, b) is a
    # Non-dict book60 is unmeasured, never a crash.
    bad = ValResult(name="x", n_signals=1, book60=None, book50={},
                    shadow60={}, window=_WIN)
    assert pick_winner(bad, _vr(10, 5)).book60["return_pct"] == 10
    # Clean rule unchanged.
    assert pick_winner(_vr(20, 12), _vr(25, 15)).book60[
        "return_pct"] == 25


# ------------------------------------------------------------- runners
def test_runners_refuse_degenerate_frames():
    df = _df()
    bad_frames = [df.iloc[0:0], df.iloc[:1], df.iloc[::-1],
                  pd.concat([df, df.iloc[:1]]),
                  df.set_axis([pd.NaT] + list(df.index[1:])),
                  df.reset_index(drop=True), None, "junk"]
    for frame in bad_frames:
        with pytest.raises(ValueError):
            run_config(frame, [], None, "x")
        with pytest.raises(ValueError):
            run_suite(frame, None, "l", "i", "n")
        with pytest.raises(ValueError):
            run_ablation(frame, None)
        with pytest.raises(ValueError):
            context_ablation.run_phase4(frame, None)
        with pytest.raises(ValueError):
            aoc_ablation.run_aoc(frame, None)


def test_runners_refuse_mismatched_states_and_families():
    df = _df()
    # States from a different window than the frame: signals would be
    # simulated on bars they never saw.
    with pytest.raises(ValueError):
        run_config(df, [NS()] * 10, None, "x")
    with pytest.raises(ValueError):
        run_config(df, None, None, "x")
    # Unknown / forged family sets must not silently score as baseline.
    states = [NS()] * len(df)
    for fams in ({"nope"}, "relstr", {1}, frozenset()):
        with pytest.raises(ValueError):
            run_config(df, states, fams, "x")
    for fams in ("relstr", ("nope",), ("relstr", "relstr"), (), None):
        with pytest.raises(ValueError):
            run_ablation(df, None, families=fams)
    with pytest.raises(ValueError):
        run_suite(df, peers="junk", label="l", instrument="i",
                  peers_note="n")


def test_suite_json_is_strict_json_and_tables_named_refusal():
    # Honest suite (bt7c: forged suites are named refusals in tables
    # and JSON alike); pf=inf on an all-win book must still export
    # as strict JSON with no Infinity/NaN tokens.
    df = _df()

    def book():
        return {"trades": 3, "win_rate": 100.0, "pf": INF,
                "return_pct": 5.0, "max_dd_pct": 0.0, "sharpe": 1.0,
                "avg_r": 1.0, "avg_hold": 5.0}

    def vr(name):
        return ValResult(
            name=name, n_signals=20, book60=book(), book50=book(),
            shadow60={"n": 20, "avg_r": 0.1, "win_rate": 50.0,
                      "pf": 1.5},
            bands=[{"lo": lo, "hi": hi, "n": 5, "avg_r": 0.1,
                    "win_rate": 60.0, "pf": 1.5}
                   for lo, hi in ((35.0, 50.0), (50.0, 60.0),
                                  (60.0, 75.0), (75.0, 101.0))],
            window=_WIN)

    suite = SuiteResult(
        label="l", instrument="i", bars=len(df),
        start=str(df.index[0]), end=str(df.index[-1]),
        years=(df.index[-1] - df.index[0]).total_seconds()
        / (365.25 * 86400),
        peers_note="", results={n: vr(n) for n, _ in validation.CONFIGS})
    payload = json.dumps(suite_to_json(suite), allow_nan=False)
    assert "Infinity" not in payload and "NaN" not in payload
    lines = validation._suite_tables(suite)
    assert not any("nan" in line.lower() for line in lines)
    empty = SuiteResult(label="l", instrument="i", bars=0, start="a",
                        end="b", years=0.0, peers_note="", results={})
    with pytest.raises(ValueError):
        validation._suite_tables(empty)


def test_load_btc_refuses_corrupt_cache_and_fetch(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    df = _df(1500)
    dup = pd.concat([df, df.iloc[:1]])
    dup.to_csv(data / "BTCUSD_H1_2y.csv")
    monkeypatch.setattr(validation, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(validation, "fetch_series_h1",
                        lambda *a, **k: None)
    with pytest.raises(RuntimeError):
        validation.load_btc_h1()
    # A fetched frame with a broken clock is refused, not returned.
    monkeypatch.setattr(validation, "fetch_series_h1",
                        lambda *a, **k: df.iloc[::-1])
    with pytest.raises(RuntimeError):
        validation.load_btc_h1(refresh=True)


def test_reports_refuse_missing_pieces():
    with pytest.raises(ValueError):
        build_features_report(AblationResult(
            bars=1, start="a", end="b", years=1.0, base=None,
            families={}, all_features=None))
    with pytest.raises(ValueError):
        context_ablation.build_context_report({}, _df(), {})
    with pytest.raises(ValueError):
        aoc_ablation.build_aoc_report({"results": {}, "diag": {}}, _df())
    # Forged gate diagnostics: hits cannot exceed signals.
    base = _vr(0, 0)
    bundle = {"results": {"phase2": base, "combo_a": base, "aoc": base,
                          "patterns_ctx": base,
                          "patterns_ctx+aoc": base},
              "diag": {"aoc_gate_hits": 99, "n_signals": 3,
                       "patterns_gate_hits": 0}}
    with pytest.raises(ValueError):
        aoc_ablation.build_aoc_report(bundle, _df())


def test_gate_hits_forged_factors(monkeypatch):
    sig = NS(factors=["concentration here", 42, None])
    monkeypatch.setattr(
        aoc_ablation, "GoldenSwingDetector",
        lambda cfg: NS(scan=lambda states: [sig, NS(factors=None),
                                            NS()]))
    from goldenswing.reader.reader import MarketReader
    df = _df()
    states = MarketReader().read(df)
    assert aoc_ablation._gate_hits(df, states, None,
                                "concentration") \
        == (1, 3)
    with pytest.raises(ValueError):
        aoc_ablation._gate_hits(df, states, None, "")
    with pytest.raises(ValueError):
        aoc_ablation._gate_hits(df, states, None, 42)


# --------------------------------------------------- family measurement
def _measure(sig_idx=0, entry=1, exit_=2, targets=(105.0, 108.0),
             inv=99.0, direction=1):
    df = _df(5)
    df["high"] = [101.0, 110.0, 110.0, 110.0, 110.0]
    sig = NS(index=sig_idx, direction=direction, invalidation=inv,
             atr=1.0, targets=list(targets), score=70.0)
    oc = NS(signal=sig, entry_index=entry, exit_index=exit_,
            exit_reason="target", r_net=1.0,
            tp1_taken=False, tp2_taken=False)
    return measure_outcome(df, NS(outcome=oc, playbook="p"))


def test_measure_outcome_causality_and_target_side():
    assert _measure() is not None
    # Fill on/before the signal bar is lookahead (signal known at close).
    assert _measure(sig_idx=1, entry=1) is None
    assert _measure(sig_idx=4, entry=1) is None
    # Invalidation already through the fill: trade was invalid at entry.
    assert _measure(inv=100.1) is None
    # Wrong-side target is never "reached" by construction.
    m = _measure(targets=(90.0, 108.0))
    assert m is None or m["tp1_reached"] is False
    # Unordered targets (tp2 nearer than tp1) are corrupt.
    assert _measure(targets=(108.0, 105.0)) is None


def test_summarize_family_forged_rows():
    good = {"playbook": "p", "signal_index": 1, "entry_index": 2,
            "exit_index": 3, "exit_reason": "target", "risk": 1.25,
            "mfe_r": 2.0, "mae_r": 0.5, "realized_r": 1.0,
            "potential_r": 2.0, "tp1_reached": True,
            "tp2_reached": False}
    forged = [
        {**good, "mfe_r": -5.0, "potential_r": -5.0},   # negative MFE
        {**good, "mae_r": -1.0},                        # negative MAE
        {**good, "potential_r": 99.0},                  # potential != MFE
        {**good, "tp1_reached": False, "tp2_reached": True},
    ]
    s = summarize_family([good] + forged)
    assert s["n"] == 1 and s["mean_mfe_r"] == 2.0
    for rows in (123, "junk", {"mfe_r": 1}, None):
        assert summarize_family(rows)["n"] == 0


# ------------------------------------------------------- mtf hierarchy
def _hier_frames(n_h1=200):
    h1 = _df(n_h1)
    m15 = _df(n_h1 * 4, freq="15min")
    frames = mh.build_hierarchy_frames(h1, m15)
    frames["M5"] = m15.iloc[0:0].copy()
    return frames


def test_build_hierarchy_frames_degenerates():
    h1, m15 = _df(200), _df(800, freq="15min")
    far = m15.copy()
    far.index = far.index + pd.Timedelta(days=365)
    with pytest.raises(ValueError):      # disjoint: empty intersection
        mh.build_hierarchy_frames(h1, far)
    nat = h1.set_axis([pd.NaT] + list(h1.index[1:]))
    with pytest.raises(ValueError):
        mh.build_hierarchy_frames(nat, m15)
    with pytest.raises(ValueError):      # tz mismatch, named
        mh.build_hierarchy_frames(h1, m15.tz_localize(None))
    bad = h1.copy()
    bad.iloc[3, bad.columns.get_loc("high")] = np.inf
    with pytest.raises(ValueError):      # corrupt bar never resampled in
        mh.build_hierarchy_frames(bad, m15)
    bad2 = m15.copy()
    bad2.iloc[3, bad2.columns.get_loc("close")] = -1.0
    with pytest.raises(ValueError):
        mh.build_hierarchy_frames(h1, bad2)


def test_run_hierarchy_params_and_frames_fail_closed():
    frames = _hier_frames()
    for kw in ({"start_balance": NAN}, {"start_balance": -12},
               {"start_balance": True}, {"start_balance": "12"},
               {"risk_pct": INF}, {"risk_pct": -0.01},
               {"risk_pct": 0}, {"risk_pct": 1.5},
               {"cost_per_oz": -5}, {"cost_per_oz": NAN},
               {"time_stop_bars": 0}, {"time_stop_bars": -72},
               {"time_stop_bars": 1.5}, {"window": 0},
               {"window": -5}, {"max_bars": -1}, {"max_bars": 0},
               {"swing_n": 0}, {"swing_n": True},
               {"stamps": {"H4": "sideways"}}, {"stamps": "close"},
               {"stamps": {"XX": "close"}}):
        with pytest.raises(ValueError):
            mh.run_hierarchy_backtest(frames, **kw)
    with pytest.raises(ValueError):
        mh.run_hierarchy_backtest(None)
    nocols = {k: (v.drop(columns=["high"]) if "high" in v else v)
              for k, v in frames.items()}
    with pytest.raises(ValueError):
        mh.run_hierarchy_backtest(nocols)
    dup = dict(frames)
    dup["H1"] = pd.concat([frames["H1"], frames["H1"].iloc[:5]])
    with pytest.raises(ValueError):
        mh.run_hierarchy_backtest(dup)
    corrupt = dict(frames)
    h1 = frames["H1"].copy()
    h1.iloc[100, h1.columns.get_loc("high")] = np.inf
    corrupt["H1"] = h1
    with pytest.raises(ValueError):
        mh.run_hierarchy_backtest(corrupt)
    # Clean run still works.
    out = mh.run_hierarchy_backtest(frames)
    assert out["evaluated_bars"] > 0 and out["trades"] == []


def test_run_hierarchy_degenerate_verdict_books_nothing(monkeypatch):
    frames = _hier_frames()
    verdict = {"allowed": True, "blocked_leg": None, "direction": 1,
               "entry_clock": "M15", "session": {}, "amd_phase": "x",
               "qm": {}, "trigger": "t",
               "zone": {"bottom": 99.0, "top": 101.0, "level": 100.0},
               "stop": NAN, "target": 110.0}
    monkeypatch.setattr(mh, "evaluate_hierarchy",
                        lambda *a, **k: dict(verdict))
    out = mh.run_hierarchy_backtest(frames)
    assert out["trades"] == []           # NaN stop booked NaN R before
    assert out["skipped_bad_stop"] > 0
    verdict["stop"], verdict["direction"] = 99.0, 2
    out = mh.run_hierarchy_backtest(frames)
    assert out["trades"] == []


def test_hierarchy_report_never_prints_nan():
    s = {"total_trades": 1, "win_rate": 100.0, "total_R": 2.0,
         "avg_R": 2.0, "max_drawdown_R": 0.0, "profit_factor": NAN,
         "dollar_pnl": 1.0}
    z = {**s, "total_trades": 0, "profit_factor": 0.0}
    result = {"hierarchy": "h", "swing_n": 3, "veto_enabled": False,
              "n_h1_bars": 10, "evaluated_bars": 5,
              "skipped_gap_out_of_poi": 0, "skipped_bad_stop": 0,
              "start_balance": NAN, "risk_pct": 0.01,
              "risk_money": 0.12, "cost_per_oz": 0.45, "summary": s,
              "feasible_1unit": z, "qm_confirmed": z,
              "gate_counts": {"passed": 1}, "gate_block_rate": {},
              "by_entry_clock": {"M15": z, "M30": z},
              "by_direction": {"long": z, "short": z}}
    # bt6: a forged/NaN report is a named refusal, never printed.
    with pytest.raises(ValueError):
        mh.format_report(result)


# ---------------------------------------------------------- walkforward
def _wf_setup(n_months=20):
    import walkforward as wf
    n = int(n_months * 30.44 * 24)
    df = _df(n, start="2024-01-01")
    ctx = NS(states=[NS(session="x")] * n, df=df)
    return wf, df, ctx


def _cand(si, score=90.0, r=2.0, exit_i=None):
    sig = NS(index=si, score=score, direction=1)
    oc = NS(signal=sig, r_net=r,
            entry_index=si + 1 if isinstance(si, int) else 1,
            exit_index=(si + 10 if exit_i is None
                        and isinstance(si, int) else exit_i),
            hold_bars=10, exit_reason="target")
    return NS(signal_index=si, direction=1, outcome=oc)


class _PB:
    session_scope = "any"
    hunting_ground = NS(excluded=[])
    live_threshold = 60.0

    def __init__(self, cands):
        self._c = cands

    def candidates(self, ctx):
        return self._c

    def check_context(self, c, ctx):
        return True, ""


def test_walkforward_params_and_frame():
    wf, df, ctx = _wf_setup()
    for tm, sm in [(True, 3), (12, True), (NAN, 3), (12, INF),
                   (12.5, 3), ("12", 3), (0, 3), (12, -1)]:
        with pytest.raises(ValueError):
            wf.walkforward(_PB([]), ctx, tm, sm)
    for frame in (df.iloc[0:0], df.iloc[::-1],
                  pd.concat([df, df.iloc[:1]]),
                  df.reset_index(drop=True),
                  df.set_axis([pd.NaT] + list(df.index[1:]))):
        with pytest.raises(ValueError):
            wf.walkforward(_PB([]), NS(states=[], df=frame), 12, 3)
    with pytest.raises(ValueError):      # states from another window
        wf.walkforward(_PB([]), NS(states=[NS(session="x")], df=df),
                       12, 3)
    for lt in (NAN, INF, True, "60", -5):
        pb = _PB([])
        pb.live_threshold = lt
        with pytest.raises(ValueError):
            wf.walkforward(pb, ctx, 12, 3)


def test_walkforward_forged_candidates_never_book():
    wf, df, ctx = _wf_setup()
    boundary = int(12 * 30.44 * 24)
    forged = [_cand(-100), _cand(True), _cand("5"), _cand(len(df) + 5),
              _cand(5.5), None,
              NS(signal_index=boundary + 100, direction=1, outcome=None)]
    mismatch = _cand(100)                # outcome in IS, index in OOS
    mismatch.signal_index = boundary + 100
    far_exit = _cand(boundary + 100, exit_i=len(df) + 1000)
    rows = wf.walkforward(_PB(forged + [mismatch, far_exit]), ctx, 12, 3)
    assert all(r["is_trades"] == 0 and r["oos_trades_fit"] == 0
               for r in rows)
    # A clean OOS candidate still books exactly once.
    rows = wf.walkforward(_PB([_cand(boundary + 100)]), ctx, 12, 3)
    assert [r["oos_trades_fit"] for r in rows] == [1, 0, 0]


def test_walkforward_is_fit_excludes_boundary_crossing_outcomes():
    wf, _df2, ctx = _wf_setup()
    boundary = int(12 * 30.44 * 24)
    # Signal in-sample, outcome exits after the OOS window opens: its
    # r_net is future information at fit time (lookahead).
    cross = _cand(boundary - 50, score=65.0, r=10.0,
                  exit_i=boundary + 200)
    rows = wf.walkforward(_PB([cross]), ctx, 12, 3)
    assert rows[0]["is_trades"] == 0
    inside = _cand(boundary - 500, score=65.0, r=10.0,
                   exit_i=boundary - 100)
    rows = wf.walkforward(_PB([inside]), ctx, 12, 3)
    assert rows[0]["is_trades"] == 1


def test_walkforward_window_book_degenerates():
    wf, _df2, _ctx = _wf_setup()
    with pytest.raises(ValueError):
        wf._window_book([], NAN, 1.0)
    with pytest.raises(ValueError):
        wf._window_book([], 60.0, 0.0)
    with pytest.raises(ValueError):
        wf._window_book(None, 60.0, 1.0)
    assert wf._window_book([], 60.0, 1.0)["trades"] == 0
