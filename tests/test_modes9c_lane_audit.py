"""Modes9c audit: modes package degenerate inputs, fail closed.

Fresh shapes beyond rounds 1-8: report rounding dressing (99.99%
rendering 100.0, PF 0.9996 rendering 1.00, epsilon R rendering
+0.000, cap 59.99999 rendering 60, hardcoded >=60/$0.45 labels over
a 35-threshold $2.50 mode), leet/encoded/bare secret respellings,
foreign-scale (EURUSD/silver) bars served as gold in data, runner
and simulate, forged RouteTable.muted crashing cap_for, ambiguous
duplicate plain cell keys, one peer frame aliased across peer slots,
authority mode names (live/demo/paper respellings), epsilon
cost/buffer/displacement seams, clock-swap TOCTOU in simulate,
aliased runs dressing as three independent modes, impossible
bars/window/interval arithmetic, and forged outcome geometry
minting a muted cell.  Honest controls still pass; caller frames
byte-identical under CoW.
"""
import sys
from types import SimpleNamespace as NS

import pandas as pd
import pytest
from conftest import make_df

from goldenswing.backtest.harness import Outcome
from goldenswing.features.state import FeatureSet, PhaseState
from goldenswing.golden.detector import GoldenSignal
from goldenswing.modes import data as mdata
from goldenswing.modes import report as mreport
from goldenswing.modes import runner as mrunner
from goldenswing.modes.config import FAST_SCALP, SCALP, SWING, ModeConfig
from goldenswing.modes.routing import (
    CellStats,
    RouteTable,
    build_matrix,
    derive_route_table,
    matrix_rows,
)
from goldenswing.modes.runner import ModeRun, RoutingStudy, signal_passes_mode
from goldenswing.modes.simulate import simulate_scalp
from goldenswing.reader.state import MarketState

ROWS = [(100, 100.5, 99.5, 100)] * 3 + [(100, 100.4, 99.6, 100.2)] * 10
SECRET = "HUNTER2SECRETVALUE"


def _sig(**kw):
    base = {"index": 2, "timestamp": "t", "direction": 1, "score": 70.0,
            "kind": "continuation", "invalidation": 99.0, "atr": 1.0,
            "targets": [102.0]}
    base.update(kw)
    return GoldenSignal(**base)


def _state(i=10, **kw):
    base = {"index": i, "timestamp": "t", "close": 100.0, "atr": 1.0,
            "trend": "up", "bias": 1, "killzone": True,
            "session": "london",
            "bull_disp_3": 1.3, "bear_disp_3": 0.0}
    base.update(kw)
    return MarketState(**base)


def _run(**kw):
    base = {"mode": SWING, "bars": 1000,
            "start": "2024-01-01 00:00:00+00:00",
            "end": "2025-01-01 00:00:00+00:00", "years": 1.0,
            "peers_available": {}, "n_scanned": 100, "n_filtered": 100,
            "n_simulated": 100,
            "book": {"trades": 10, "win_rate": 60.0, "pf": 1.5,
                     "return_pct": 10.0, "max_dd_pct": 5.0,
                     "sharpe": 1.0, "avg_r": 0.2, "avg_hold": 10},
            "book_zero_cost": {}, "shadow": {"n": 100, "win_rate": 50.0,
                                             "avg_r": 0.1, "pf": 1.2},
            "shadow60": {"n": 50, "avg_r": 0.2}}
    base.update(kw)
    return ModeRun(**base)


class EvilStr(str):
    def __hash__(self):
        return hash("trend")

    def __eq__(self, other):
        return True


# ------------------------------------------------------------ config
@pytest.mark.parametrize("name", [
    "live", "demo", "paper", "l1ve", "d3mo", "p4p3r", "live_mode",
    "paper_trading", "demo1", "production", "prod", "real_money",
])
def test_authority_mode_names_refused(name):
    # A backtest mode named/respelled as an authority mode dresses
    # paper evidence as live/demo evidence in every report.
    with pytest.raises(ValueError):
        ModeConfig(name=name, interval="5m", period="60d")
    ok = ModeConfig(name="lively_scalp", interval="5m", period="60d")
    assert ok.name == "lively_scalp"


def test_detector_config_snapshots_route_cap_once():
    calls = []

    class FlipTable:
        @property
        def cap_for(self):
            calls.append(1)
            if len(calls) == 1:
                return lambda phase, pb: 59.0
            return lambda phase, pb: None  # un-mutes on second read

    cfg = SWING.detector_config(route_table=FlipTable())
    assert cfg.route_table.cap_for("trend_up", "breakout") == 59.0
    assert cfg.route_table.cap_for("trend_up", "breakout") == 59.0


# ------------------------------------------------------------ routing
def test_forged_muted_never_crashes_or_unmutes():
    table = RouteTable(muted=frozenset({("trend", "breakout")}))
    assert table.cap_for("trend_up", "breakout") == 59.0
    assert table.cap_for("expansion_up", "sweep_reversal") is None
    for forged in ("trend", 123, None,
                   frozenset({(EvilStr("zzz"), EvilStr("yyy"))}),
                   frozenset({("trend",)})):
        object.__setattr__(table, "muted", forged)
        # Corrupt muting state fails closed (cap), never crashes
        # and never silently un-mutes the measured loser.
        assert table.cap_for("trend_up", "breakout") == 59.0
        assert table.cap_for("expansion_up", "sweep_reversal") == 59.0


def test_matrix_rows_ambiguous_duplicate_plain_key_withheld():
    cells = {(EvilStr("zzz"), "breakout"): CellStats(
                 n=40, win_rate=0.0, avg_r=-1.0, total_r=-40.0),
             ("trend", "breakout"): CellStats(
                 n=40, win_rate=100.0, avg_r=1.0, total_r=40.0)}
    rows = {(ph, pb): c for ph, pb, c in matrix_rows(cells)}
    assert rows[("trend", "breakout")].n == 0  # ambiguous, not winner


def test_route_table_cells_snapshot_and_ambiguous_dropped():
    junk = NS(n=40, win_rate=0.0, avg_r=-1.0, total_r=-40.0)
    table = RouteTable(cells={("trend", "breakout"): junk})
    junk.n = 99999  # aliased caller object must not rewrite table
    cell = table.cells[("trend", "breakout")]
    assert getattr(cell, "n", None) != 99999
    dup = {(EvilStr("zzz"), "breakout"): CellStats(n=40, avg_r=-1.0),
           ("trend", "breakout"): CellStats(n=40, avg_r=1.0)}
    assert RouteTable(cells=dup).cells == {}


def test_matrix_forged_outcome_geometry_mints_no_cell():
    st = _state(0, features=FeatureSet(
        index=0, phase=PhaseState(phase="trend_up")))

    def outcome(**kw):
        base = {"signal": _sig(index=0, kind="sweep_reversal"),
                "entry_index": 1, "exit_index": 5,
                "exit_reason": "stop", "r_net": -1.0, "hold_bars": 5}
        base.update(kw)
        return Outcome(**base)

    assert build_matrix([outcome()] * 40, [st])
    for forged in (outcome(entry_index=0), outcome(entry_index=9),
                   outcome(exit_index=0), outcome(hold_bars=999),
                   outcome(exit_reason="moon"),
                   outcome(exit_reason="live_fill")):
        assert build_matrix([forged] * 40, [st]) == {}, forged


# ------------------------------------------------------------ simulate
def test_simulate_foreign_scale_and_epsilon_refused():
    eur = make_df([(1.08, 1.081, 1.079, 1.08)] * 3
                  + [(1.08, 1.095, 1.079, 1.09)] * 10)
    sig = _sig(timestamp=eur.index[2], invalidation=1.07, atr=0.001,
               targets=[1.09])
    assert simulate_scalp(eur, sig, horizon=8, cost=0.0) is None
    silver = make_df([(30.0, 30.1, 29.9, 30.0)] * 3
                     + [(30.0, 30.4, 29.9, 30.2)] * 10)
    sig2 = _sig(timestamp=silver.index[2], invalidation=29.0,
                targets=[31.0])
    assert simulate_scalp(silver, sig2, horizon=8, cost=0.0) is None
    df = make_df(ROWS)
    assert simulate_scalp(df, _sig(), horizon=8, cost=5e-10) is None
    assert simulate_scalp(df, _sig(), horizon=8, cost=0.45,
                          stop_buffer_atr=5e-10) is None
    assert simulate_scalp(df, _sig(), horizon=8, cost=0.0) is not None


def test_simulate_clock_snapshot_against_getter_swap():
    df = make_df(ROWS)
    before = df.copy(deep=True)
    honest_index = df.index

    class SwapSig:
        index = 2
        direction = 1
        score = 70.0
        kind = "continuation"
        atr = 1.0
        targets = (102.0,)
        timestamp = honest_index[2]

        @property
        def invalidation(self):
            # Swap the frame clock to a gapped future clock after
            # the arrays were captured: the judged clock must be
            # the snapshot, and the caller frame ends restored.
            df.index = pd.date_range("2200-01-01", periods=len(df),
                                     freq="1h", tz="UTC")
            return 99.0

    try:
        out = simulate_scalp(df, SwapSig(), horizon=8)
    finally:
        df.index = honest_index
    assert out is not None and out.exit_reason == "timeout"
    pd.testing.assert_frame_equal(df, before)


# ------------------------------------------------------------ runner
def test_runner_foreign_scale_and_epsilon_cost_refused():
    eur = make_df([(1.08, 1.081, 1.079, 1.08)] * 3
                  + [(1.08, 1.095, 1.079, 1.09)] * 10)
    sig = _sig(timestamp=eur.index[2], invalidation=1.07, atr=0.001,
               targets=[1.09])
    with pytest.raises(ValueError):
        mrunner._simulate(SCALP, eur, [sig], 0.0)
    with pytest.raises(ValueError):
        mrunner._simulate(SWING, eur, [sig], 0.0)
    with pytest.raises(ValueError):
        mrunner._simulate(SCALP, make_df(ROWS), [_sig()], 5e-10)
    assert mrunner._simulate(SCALP, make_df(ROWS), [_sig()], 0.0)


def test_runner_signals_snapshot_and_epsilon_displacement():
    df = make_df(ROWS)
    sigs = [_sig()]

    class MutatingSig:
        index = 2
        direction = 1
        score = 70.0
        kind = "continuation"
        atr = 1.0
        targets = (102.0,)
        timestamp = "t"

        @property
        def invalidation(self):
            sigs.append(_sig())  # grow the caller's list mid-run
            return 99.0

    sigs[0] = MutatingSig()
    outs = mrunner._simulate(SCALP, df, sigs, 0.45)
    assert len(outs) == 1
    duck = NS(killzone_only=False, allowed_kinds=None,
              min_displacement=1e-12)
    st = _state(10, bull_disp_3=1e-11)
    assert not signal_passes_mode(duck, st, _sig(index=10))
    duck2 = NS(killzone_only=False, allowed_kinds=None,
               min_displacement=1e9)
    assert not signal_passes_mode(duck2, _state(10), _sig(index=10))
    assert signal_passes_mode(FAST_SCALP, _state(10), _sig(index=10))


def test_runner_peers_alias_and_frame_independence(monkeypatch):
    gold = make_df([(2600, 2601, 2599, 2600)] * 150)
    peer = make_df([(30, 31, 29, 30)] * 150)
    seen = []

    def fake_featurize(df, peers):
        seen.append((df.copy(deep=True),
                     {k: (v.copy(deep=True) if v is not None else None)
                      for k, v in peers.items()}))
        df.iloc[0, df.columns.get_loc("close")] = 1.0  # mutate input
        return []

    monkeypatch.setattr(mrunner, "load_mode_universe",
                        lambda *a, **k: (gold, {"silver": peer,
                                                "dollar": peer}))
    monkeypatch.setattr(mrunner, "read_and_featurize", fake_featurize)
    monkeypatch.setattr(
        mrunner, "GoldenSwingDetector",
        lambda cfg: NS(scan=lambda states: []))
    run = mrunner.run_mode(SCALP)
    # One frame aliased across both peer slots is fabricated RS
    # agreement: neither slot reads available.
    assert run.peers_available == {"silver": False, "dollar": False}
    # Loader frames byte-identical after the run (CoW/aliasing).
    assert float(gold["close"].iloc[0]) == 2600.0
    assert float(seen[0][0]["close"].iloc[0]) == 2600.0


# ------------------------------------------------------------ data
def _frame(price, periods=150):
    return pd.DataFrame(
        {"open": price, "high": price * 1.001, "low": price * 0.999,
         "close": price, "volume": 10.0},
        index=pd.date_range("2026-01-01", periods=periods,
                            freq="15min", tz="UTC"))


def test_data_foreign_scale_never_served_as_gold(tmp_path, monkeypatch):
    for price in (1.08, 30.0):  # EURUSD, silver scale
        p = tmp_path / f"c{price}.csv"
        _frame(price).to_csv(p)
        assert mdata._load_cached(p, "15m", symbol="GC=F") is None
        fake = NS(download=lambda *a, _p=price, **k: _frame(_p).rename(
            columns=str.capitalize))
        monkeypatch.setitem(sys.modules, "yfinance", fake)
        cache = tmp_path / f"f{price}.csv"
        assert mdata.fetch_intraday("GC=F", "15m", "60d", cache) is None
        assert not cache.exists()
    # Honest gold scale and honest silver scale still serve.
    p = tmp_path / "gold.csv"
    _frame(2600.0).to_csv(p)
    assert mdata._load_cached(p, "15m", symbol="GC=F") is not None
    p2 = tmp_path / "silver.csv"
    _frame(30.0).to_csv(p2)
    assert mdata._load_cached(p2, "15m", symbol="SI=F") is not None
    assert mdata._load_cached(p2, "15m", symbol="GC=F") is None


def test_data_peer_aliased_across_slots_unavailable(monkeypatch):
    # The loader may hand one frame to both peer slots; the
    # runner seam (where availability is claimed) refuses the
    # fabricated RS agreement.
    gold = _frame(2600.0)
    peer = _frame(30.0)
    own, available = mrunner._own_peers(
        {"silver": peer, "dollar": peer}, gold)
    assert available == {"silver": False, "dollar": False}
    assert all(v is None for v in own.values())


# ------------------------------------------------------------ report
def test_report_rounding_never_dresses_boundary():
    row = mreport._book_row("x", {
        "trades": 10000, "win_rate": 99.99, "pf": 999.0,
        "return_pct": 50.0, "max_dd_pct": 1.0, "sharpe": 0.0004,
        "avg_r": 0.0004, "avg_hold": 1})
    assert "100.0" not in row and "99.99" in row
    assert "+0.000 |" not in row and "+0.0004" in row
    row2 = mreport._book_row("x", {
        "trades": 100, "win_rate": 50.0, "pf": 0.9996,
        "return_pct": -0.004, "max_dd_pct": 0.004,
        "sharpe": -0.0004, "avg_r": -0.0004, "avg_hold": 1})
    assert "| 1.00 |" not in row2 and "0.999" in row2
    assert "-0.00% |" not in row2 and "-0.000 |" not in row2
    # Cap just below the gate must not render as the gate.
    table = RouteTable(muted=frozenset({("trend", "breakout")}),
                       cap=59.99999, golden_threshold=60.0)
    study = RoutingStudy(bars=100, start="2024-01-01 00:00:00+00:00",
                         end="2025-01-01 00:00:00+00:00", years=1.0,
                         table=table, n_signals_off=0, n_signals_on=0)
    text = "\n".join(mreport._routing_section(study))
    assert "capped at 60" not in text and "59.999" in text


def test_report_labels_carry_actual_threshold_and_cost():
    mode = ModeConfig(name="x", interval="5m", period="60d",
                      threshold=35.0, cost_per_oz=2.5,
                      exit_style="nearest_pool", horizon=6)
    run = _run(mode=mode, bars=5000,
               start="2024-01-01 00:00:00+00:00",
               end="2024-02-01 00:00:00+00:00", years=0.085,
               cost_r_mean=0.0004, cost_r_median=0.0004,
               cost_r_p90=0.0004,
               exit_mix={"target": 99.96, "stop": 0.04})
    text = "\n".join(mreport._mode_section(run))
    assert "Book @ ≥60" not in text and "≥35" in text
    assert "real cost ($0.45/oz)" not in text and "$2.50/oz" in text
    assert "mean 0.000R" not in text
    assert "target 100.0%" not in text and "stop 0.0%" not in text


def test_report_impossible_bars_window_interval_withheld():
    # 1,000,000 5m bars cannot fit in a one-day window.
    run = _run(mode=FAST_SCALP, bars=1_000_000,
               start="2024-01-01 00:00:00+00:00",
               end="2024-01-02 00:00:00+00:00", years=0.0027)
    text = "\n".join(mreport._mode_section(run))
    assert "1,000,000 bars" not in text


def test_report_secret_respellings_never_leak():
    for key in ("t0ken", "tok3n", "passw0rd", "%74oken",
                "&#116;oken", "s3cret", "api_k3y", "tоken"):
        out = mreport._strict({key: SECRET})
        assert list(out.values()) == [None], (key, out)
    for text in ("t0ken=" + SECRET, "tоken=" + SECRET,
                 "token " + SECRET, "ghp_" + SECRET + "abcdefghij",
                 "xoxb-" + SECRET,
                 "https://user:" + SECRET + "@example.com",
                 "123456789:AA" + SECRET + "abcdefghijklmnopqrstu",
                 "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0." + SECRET):
        assert SECRET not in mreport._line(text), text
        assert SECRET not in mreport._strict({"note": text})["note"]


def test_report_duplicate_canon_keys_withheld():
    dup = {EvilStr("zzz"): 1, "trend": 2}
    # Lying-hash duplicate plain keys: which value is measured is
    # ambiguous, the whole dict reads unknown.
    book = {"trades": 10, "win_rate": 60.0}
    lying = {}
    lying[EvilStr("zzz")] = 0.0
    lying["win_rate"] = 100.0
    # EvilStr hashes as "trend", so use it against a trend key:
    # Respelled duplicate keys are distinct dict keys with one
    # canonical identity: ambiguous, withheld whole.
    assert mreport._plain_dict({"silver": True,
                                "s1lver": True}) == {}
    assert mreport._plain_dict({"win_rate": 0.0,
                                "win-rate": 100.0}) == {}
    assert mreport._plain_dict(book) == book
    assert dup  # fixture sanity


def test_report_aliased_runs_are_not_three_modes():
    run = _run()
    routing = RoutingStudy(bars=100, start="2024-01-01 00:00:00+00:00",
                           end="2025-01-01 00:00:00+00:00", years=1.0)
    with pytest.raises(ValueError):
        mreport.build_modes_report(run, run, run, routing)
    scalp = _run(mode=SCALP)
    fast = _run(mode=FAST_SCALP)
    text = mreport.build_modes_report(run, scalp, fast, routing)
    assert "Mode: swing" in text and "Mode: fast_scalp" in text


# ------------------------------------------------------------ composed
def test_composed_degenerate_mints_nothing_honest_mutes(tmp_path):
    # Foreign-scale frame through runner simulate: refused whole.
    eur = make_df([(1.08, 1.081, 1.079, 1.08)] * 13)
    with pytest.raises(ValueError):
        mrunner._simulate(SCALP, eur, [_sig()], 0.45)
    # Honest composed path: scalp outcomes -> matrix -> mute -> cap
    # -> report, caller frame byte-identical under CoW.
    with pd.option_context("mode.copy_on_write", True):
        df = make_df(ROWS * 5)
        before = df.copy(deep=True)
        sigs = [_sig(index=i, timestamp=df.index[i].isoformat(),
                     kind="sweep_reversal")
                for i in range(2, 42)]
        outcomes = mrunner._simulate(SCALP, df, sigs, SCALP.cost_per_oz)
        pd.testing.assert_frame_equal(df, before)
    states = [_state(i, features=FeatureSet(
                index=i, phase=PhaseState(phase="trend_up")))
              for i in range(len(df))]
    cells = build_matrix(outcomes, states)
    table = derive_route_table(cells)
    assert table.cap_for("trend_up", "sweep_reversal") == 59.0
    study = RoutingStudy(bars=len(df), start=str(df.index[0]),
                         end=str(df.index[-1]), years=0.01, cells=cells,
                         table=table, n_signals_off=len(outcomes),
                         n_signals_on=len(outcomes))
    assert "MUTED" in "\n".join(mreport._routing_section(study))
