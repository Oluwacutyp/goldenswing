"""Modes7 slice-A audit: TOCTOU flipping properties between validate
and use, respelled/duplicate keys, aliasing of evaluated records,
masked/Decimal/Fraction/numpy scalar shapes, epsilon/denormal
boundaries, future-dated evidence, contradictory aggregates, argv
abbreviation, hardlink write-through, secret leakage in
reports/errors, and impossible arithmetic rendered.  Junk never
mints a winner/muted cell/trade/report PASS; honest paths unchanged.
"""
import json
import os
import sys
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest
from conftest import make_df

from goldenswing.backtest.harness import Outcome
from goldenswing.features.state import FeatureSet, PhaseState
from goldenswing.golden.detector import GoldenSignal
from goldenswing.modes import data as mdata
from goldenswing.modes import report as mreport
from goldenswing.modes import runner as mrunner
from goldenswing.modes.config import SCALP, SWING, ModeConfig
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
SECRET = "ZQXW12345"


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


def _outcome(r, idx=0, kind="sweep_reversal"):
    return Outcome(signal=_sig(index=idx, kind=kind), entry_index=idx + 1,
                   exit_index=idx + 5, exit_reason="stop", r_net=r,
                   hold_bars=5)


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


# ------------------------------------------------------------ config
@pytest.mark.parametrize("kw", [
    {"cost_per_oz": 5e-324}, {"cost_per_oz": 1e-12},
    {"min_displacement": 5e-324}, {"stop_buffer_atr": 1e-12},
])
def test_config_epsilon_values_refused_not_silent_off(kw):
    # A denormal cost/displacement/buffer is zero in every rendered
    # and measured sense while reading as configured.
    with pytest.raises(ValueError):
        ModeConfig(name="x", interval="5m", period="60d", **kw)
    ok = ModeConfig(name="x", interval="5m", period="60d",
                    cost_per_oz=0.0, min_displacement=0.0,
                    stop_buffer_atr=0.0)
    assert ok.cost_per_oz == 0.0


def test_config_error_never_leaks_or_floods():
    with pytest.raises(ValueError) as ei:
        ModeConfig(name="token=" + SECRET + "x" * 5000,
                   interval="5m", period="60d")
    assert SECRET not in str(ei.value)
    assert len(str(ei.value)) < 300


# ------------------------------------------------------------ routing
@pytest.mark.parametrize("cell", [
    CellStats(n=40, win_rate=10.0, avg_r=Decimal(-1),
              total_r=Decimal(-40)),
    CellStats(n=40, win_rate=10.0, avg_r=Fraction(-1, 1), total_r=-40),
    CellStats(n=np.int64(40), win_rate=10.0, avg_r=-1.0, total_r=-40.0),
    CellStats(n=40, win_rate=10.0, avg_r=np.float32(-1.0),
              total_r=-40.0),
    CellStats(n=Decimal(40), win_rate=10.0, avg_r=-1.0, total_r=-40.0),
])
def test_measured_loser_in_exact_numeric_dress_still_mutes(cell):
    # Decimal/Fraction/numpy dress must not let a measured loser
    # escape muting (the protective direction fails closed too).
    table = derive_route_table({("trend", "breakout"): cell})
    assert table.muted == frozenset({("trend", "breakout")})
    assert table.cap_for("trend_up", "breakout") == 59.0


@pytest.mark.parametrize("avg", [Decimal("NaN"), Decimal("Infinity"),
                                 np.ma.masked, Fraction(1, 1)])
def test_junk_or_winner_avg_never_mutes(avg):
    cell = CellStats(n=40, win_rate=10.0, avg_r=avg, total_r=-40.0)
    assert derive_route_table({("trend", "breakout"): cell}).muted \
        == frozenset()


@pytest.mark.parametrize("cell", [
    # total_r sign/magnitude contradicts avg_r x n
    CellStats(n=40, win_rate=10.0, avg_r=-1.0, total_r=40.0),
    CellStats(n=40, win_rate=10.0, avg_r=-1.0, total_r=-4000.0),
    # 100% wins cannot average negative R; win% out of range;
    # win% that is not a count of wins
    CellStats(n=40, win_rate=100.0, avg_r=-1.0, total_r=-40.0),
    CellStats(n=40, win_rate=150.0, avg_r=-1.0, total_r=-40.0),
    CellStats(n=40, win_rate=33.3, avg_r=-1.0, total_r=-40.0),
])
def test_contradictory_aggregates_never_mute(cell):
    assert derive_route_table({("trend", "breakout"): cell}).muted \
        == frozenset()


def test_duplicate_plain_cell_key_is_ambiguous_not_loser_wins():
    class LS(str):
        def __new__(cls, s, h):
            o = super().__new__(cls, s)
            o._h = h
            return o

        def __hash__(self):
            return self._h

    cells = {("trend", "breakout"): CellStats(
                 n=40, win_rate=90.0, avg_r=5.0, total_r=200.0),
             (LS("trend", 12345), "breakout"): CellStats(
                 n=40, win_rate=10.0, avg_r=-1.0, total_r=-40.0)}
    assert len(cells) == 2
    assert derive_route_table(cells).muted == frozenset()


def test_route_table_snapshots_cells_against_aliasing():
    cell = CellStats(n=40, win_rate=10.0, avg_r=-1.0, total_r=-40.0)
    table = derive_route_table({("trend", "breakout"): cell})
    object.__setattr__(cell, "avg_r", 99.0)
    assert table.cells[("trend", "breakout")].avg_r == -1.0
    rows = {pb: c for _ph, pb, c in matrix_rows(
        {("trend", "breakout"): cell}) if c.n}
    object.__setattr__(cell, "avg_r", 123.0)
    assert rows["breakout"].avg_r == 99.0  # snapshot at yield time


def test_denormal_threshold_cap_never_underflows_to_zero():
    loser = {("trend", "breakout"): CellStats(
        n=40, win_rate=10.0, avg_r=-1.0, total_r=-40.0)}
    table = derive_route_table(loser, golden_threshold=5e-324)
    cap = table.cap_for("trend_up", "breakout")
    assert cap is not None and 0.0 < cap < table.golden_threshold
    t2 = RouteTable(muted=frozenset({("trend", "breakout")}),
                    cap=5e-324, golden_threshold=60.0)
    assert t2.cap_for("trend_up", "breakout") == 59.0


def test_matrix_exact_numeric_r_and_flipping_phase_signal():
    cells = build_matrix([_outcome(Decimal("-1.5"))] * 40,
                         [_state(0, features=FeatureSet(
                             index=0, phase=PhaseState(
                                 phase="trend_up")))])
    cell, = cells.values()
    assert cell.n == 40 and cell.avg_r == -1.5
    assert build_matrix([_outcome(np.ma.masked)], [_state(0)]) == {}

    class FlipFeatures:
        def __init__(self):
            self.calls = 0

        @property
        def phase(self):
            self.calls += 1
            return NS(phase="trend_up" if self.calls == 1
                      else "expansion_up")

    # Constructor admits a real FeatureSet only: the duck
    # features object is cleaned to absent, never read.
    flip = FlipFeatures()
    st = _state(0, features=flip)
    assert st.features is None and flip.calls == 0
    # Assigned past the constructor, build_matrix snapshots
    # the first phase read (TOCTOU-safe).
    st.features = flip
    cells = build_matrix([_outcome(-1.0)], [st])
    assert list(cells) == [("trend", "sweep_reversal")]

    class FlipOutcome:
        def __init__(self):
            self.calls = 0
            self.r_net = -1.0

        @property
        def signal(self):
            self.calls += 1
            return _sig(index=0, kind="sweep_reversal") \
                if self.calls == 1 else _sig(index=0, kind="continuation")

    cells = build_matrix([FlipOutcome()],
                         [_state(0, features=FeatureSet(
                             index=0, phase=PhaseState(
                                 phase="trend_up")))])
    assert list(cells) == [("trend", "sweep_reversal")]


# ------------------------------------------------------------ runner
def test_simulate_snapshots_flipping_horizon_once():
    df = make_df(ROWS)

    class FlipMode:
        exit_style = "nearest_pool"
        stop_buffer_atr = 0.25

        def __init__(self):
            self.calls = 0

        @property
        def horizon(self):
            self.calls += 1
            return 2 if self.calls == 1 else 1000000

    outs = mrunner._simulate(FlipMode(), df, [_sig(), _sig()], 0.45)
    assert len(outs) == 2
    assert [o.hold_bars for o in outs] == [2, 2]


def test_signal_passes_exact_numeric_dress():
    st = _state(10, killzone=np.bool_(True),
                bull_disp_3=Decimal("1.3"))
    sig = _sig(index=10, direction=np.int64(1))
    from goldenswing.modes.config import FAST_SCALP
    assert signal_passes_mode(FAST_SCALP, st, sig)
    st2 = _state(10, killzone=np.bool_(False))
    assert not signal_passes_mode(SCALP, st2, _sig(index=10))


def test_runner_error_never_leaks_secret():
    df = make_df(ROWS)
    duck = NS(exit_style="nearest_pool", horizon=2, stop_buffer_atr=0.25)
    with pytest.raises(ValueError) as ei:
        mrunner._simulate(duck, df, [_sig()], "token=" + SECRET)
    assert SECRET not in str(ei.value)


# ------------------------------------------------------------ simulate
def test_simulate_future_frame_and_epsilon_refused():
    future = make_df(ROWS, start="2200-01-01")
    assert simulate_scalp(future, _sig(), horizon=8) is None
    df = make_df(ROWS)
    assert simulate_scalp(df, _sig(), horizon=8, cost=5e-324) is None
    assert simulate_scalp(df, _sig(), horizon=10 ** 9) is None
    # exact-numeric dress is honest geometry, not junk
    out = simulate_scalp(df, _sig(), horizon=Decimal(8),
                         cost=Decimal("0.45"),
                         stop_buffer_atr=Fraction(1, 4))
    assert out is not None and out.cost_r == pytest.approx(0.36)
    masked = df.copy()
    masked["close"] = pd.array([100.0] * len(df), dtype="Float64")
    masked.loc[masked.index[3], "close"] = pd.NA
    assert simulate_scalp(masked, _sig(), horizon=8) is None


# ------------------------------------------------------------ data
def test_data_peer_identical_object_is_unavailable(monkeypatch):
    gold = pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5,
         "volume": 10.0},
        index=pd.date_range("2026-01-01", periods=150, freq="15min",
                            tz="UTC"))
    monkeypatch.setattr(
        mdata, "load_intraday",
        lambda symbol, interval, period, tag, refresh=False: gold)
    _gold, peers = mdata.load_mode_universe("15m", "60d")
    assert all(v is None for v in peers.values())


def test_data_masked_extension_columns_refused():
    df = pd.DataFrame(
        {"open": pd.array([100.0] * 5, dtype="Float64"),
         "high": 101.0, "low": 99.0, "close": 100.5, "volume": 10.0},
        index=pd.date_range("2026-01-01", periods=5, freq="15min",
                            tz="UTC"))
    assert not mdata._numeric_ohlcv(df)


def test_hardlink_write_through_never_touches_victim(tmp_path,
                                                      monkeypatch):
    victim = tmp_path / "victim.md"
    victim.write_text("original")
    dest = tmp_path / "MODES.md"
    os.link(victim, dest)
    mreport._write_atomic(dest, "new report")
    assert victim.read_text() == "original"
    assert dest.read_text() == "new report"

    frame = pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5,
         "volume": 10.0},
        index=pd.date_range("2026-01-01", periods=150, freq="15min",
                            tz="UTC"))
    cache_victim = tmp_path / "cache_victim.csv"
    cache_victim.write_text("original")
    cache = tmp_path / "GCF_15M_60d.csv"
    os.link(cache_victim, cache)
    fake = NS(download=lambda *a, **k: frame.rename(
        columns=str.capitalize))
    monkeypatch.setitem(sys.modules, "yfinance", fake)
    assert mdata.fetch_intraday("GC=F", "15m", "60d", cache) is not None
    assert cache_victim.read_text() == "original"


# ------------------------------------------------------------ report
def test_secret_redaction_bearer_and_respelled_keys():
    for text in ("Authorization: Bearer " + SECRET,
                 "Bearer " + SECRET,
                 "password is " + SECRET,
                 "api-key: " + SECRET,
                 "sk-" + SECRET + "abcdefgh"):
        assert SECRET not in mreport._line(text), text
    out = mreport._strict({
        "api-key": SECRET, "api key": SECRET, "bearer": SECRET,
        "t\u043eken": SECRET, "pwd": SECRET,
        "note": "token=" + SECRET, "token=" + SECRET: "x",
        "surrogate": "\ud800x"})
    assert SECRET not in json.dumps(out)
    assert "\ud800" not in json.dumps(out)
    class LS(str):
        def __new__(cls, s, h):
            o = super().__new__(cls, s)
            o._h = h
            return o

        def __hash__(self):
            return self._h

    with pytest.raises(ValueError) as ei:
        mreport._strict({LS("token=" + SECRET, 111): 1,
                         LS("token=" + SECRET, 222): 2})
    assert SECRET not in str(ei.value)


def test_report_impossible_arithmetic_withheld():
    row = mreport._book_row("x", {
        "trades": 10, "win_rate": 50.0, "pf": 0.5,
        "return_pct": -50.0, "max_dd_pct": 1.0, "avg_r": -0.5,
        "avg_hold": 5})
    assert "1.00%" not in row          # DD cannot be < |return|
    row = mreport._book_row("x", {
        "trades": 100, "win_rate": 50.09, "pf": 1.1,
        "return_pct": 5.0, "max_dd_pct": 5.0, "avg_r": 0.1,
        "avg_hold": 5})
    assert "50.1" not in row           # not a count of wins
    # book trades are a subset of shadow60 at the >=60 gate
    text = "\n".join(mreport._mode_section(_run(
        book={"trades": 50, "win_rate": 60.0, "pf": 1.5,
              "return_pct": 10.0, "max_dd_pct": 5.0, "sharpe": 1.0,
              "avg_r": 0.2, "avg_hold": 500},
        shadow={"n": 3, "win_rate": 50.0, "avg_r": -1.0, "pf": 2.0},
        shadow60={"n": 10, "avg_r": 0.2})))
    assert "| 50 |" not in text
    assert "500.0" not in text         # avg hold beyond horizon
    assert "50.0%" not in text         # shadow win% not a count
    assert "PF 2.00" not in text       # PF>1 with avg R<0
    # cost stats with nothing simulated are fabricated
    text = "\n".join(mreport._mode_section(_run(
        n_scanned=0, n_filtered=0, n_simulated=0, book={},
        shadow={}, shadow60={}, cost_r_mean=0.3, cost_r_median=0.2,
        cost_r_p90=0.5, exit_mix={"target": 100.0})))
    assert "0.300R" not in text
    assert "exit mix" not in text.lower()


@pytest.mark.parametrize("kw", [
    {"start": "2200-01-01 00:00:00+00:00",
     "end": "2201-01-01 00:00:00+00:00", "years": 1.0},
    {"start": "2025-01-01 00:00:00+00:00",
     "end": "2024-01-01 00:00:00+00:00", "years": 1.0},
    {"years": 50.0},
])
def test_report_future_or_contradictory_window_withheld(kw):
    text = "\n".join(mreport._mode_section(_run(**kw)))
    assert "2200" not in text and "2201" not in text
    assert "50.000 years" not in text
    assert "2025-01-01 00:00:00+00:00 → 2024" not in text


def test_routing_report_contradictions_and_count_flip():
    study = RoutingStudy(
        bars=1000, start="2024-01-01", end="2025-01-01", years=1.0,
        cells={("trend", "breakout"): CellStats(
                   n=3, win_rate=50.0, avg_r=-1.0, total_r=99.0),
               ("expansion", "breakout"): CellStats(
                   n=40, win_rate=100.0, avg_r=-1.0, total_r=-40.0)},
        table=RouteTable(muted=frozenset({("expansion", "breakout")}),
                         min_n=30),
        n_signals_off=100, n_signals_on=5,
        off_book60={"trades": 50, "win_rate": 60.0, "pf": 1.5,
                    "return_pct": 10.0, "max_dd_pct": 5.0,
                    "sharpe": 1.0, "avg_r": 0.2, "avg_hold": 10},
        off_shadow60={"n": 10, "avg_r": 0.2},
        on_shadow60={"n": 10, "avg_r": 0.2})
    text = "\n".join(mreport._routing_section(study))
    assert "MUTED" not in text
    assert "50.0" not in text          # cell win% not a count
    assert "| 50 |" not in text        # book > shadow60
    assert "does not change the emitted set" not in text


def test_report_breadth_flood_capped():
    peers = {f"peer{i}": True for i in range(5000)}
    text = "\n".join(mreport._mode_section(_run(peers_available=peers)))
    assert len(text) < 5000
    out = mreport._strict({"x": list(range(200000))})
    assert len(json.dumps(out)) < 2000000


def test_main5_payload_cells_vocab_and_argv_abbrev(monkeypatch):
    with pytest.raises(SystemExit):
        mreport.main5(["--refresh"])
    with pytest.raises(SystemExit):
        mreport.main5(["--refresh-data=true"])
    routing = RoutingStudy(
        bars=100, start="2024-01-01", end="2025-01-01", years=1.0,
        cells={("trend|breakout", "x"): CellStats(n=1),
               ("trend", "breakout|x"): CellStats(n=2),
               "ab": CellStats(n=7),
               ("trend", "breakout"): CellStats(
                   n=40, win_rate=10.0, avg_r=-1.0, total_r=-40.0)},
        table=RouteTable(muted=frozenset({("trend", "breakout"),
                                          ("junk", "x")})),
        n_signals_off=100, n_signals_on=100)
    monkeypatch.setattr(mreport, "run_mode", lambda mode, refresh=False:
                        _run(mode=mode))
    monkeypatch.setattr(mreport, "run_swing_routing",
                        lambda refresh=False: routing)
    written = {}
    monkeypatch.setattr(mreport, "_write_atomic",
                        lambda path, text: written.__setitem__(
                            str(path), text))
    mreport.main5([])
    payload = json.loads(next(v for k, v in written.items()
                              if k.endswith(".json")))
    assert payload["routing"]["cells"] == {
        "trend|breakout": {"n": 40, "win_rate": 10.0,
                           "avg_r": -1.0, "total_r": -40.0}}
    assert payload["routing"]["muted"] == ["trend|breakout"]


# ------------------------------------------------------------ composed
def test_composed_honest_mutes_forged_twin_mints_nothing():
    df = make_df(ROWS * 6)
    states = [_state(i, features=FeatureSet(
                index=i, phase=PhaseState(phase="trend_up")))
              for i in range(len(df))]
    sigs = [_sig(index=i, timestamp=df.index[i].isoformat(),
                 kind="sweep_reversal") for i in range(10, 50)]
    outcomes = mrunner._simulate(SCALP, df, sigs, SCALP.cost_per_oz)
    assert len(outcomes) == len(sigs)
    cells = build_matrix(outcomes, states)
    table = derive_route_table(cells)
    assert table.cap_for("trend_up", "sweep_reversal") == 59.0
    routing = RoutingStudy(
        bars=len(df), start=str(df.index[0]), end=str(df.index[-1]),
        years=0.01, cells=cells, table=table,
        n_signals_off=len(outcomes), n_signals_on=len(outcomes))
    assert "MUTED" in "\n".join(mreport._routing_section(routing))
    # forged twin: contradictory cell + future frame + inflated book
    forged = {k: CellStats(n=c.n, win_rate=100.0, avg_r=c.avg_r,
                           total_r=-c.total_r)
              for k, c in cells.items()}
    assert derive_route_table(forged).muted == frozenset()
    future = make_df(ROWS * 6, start="2200-01-01")
    assert mrunner._simulate(SCALP, future, sigs,
                             SCALP.cost_per_oz) == []
    text = "\n".join(mreport._mode_section(_run(
        book={"trades": 999, "win_rate": 90.0, "pf": 9.0,
              "return_pct": 500.0, "avg_r": 2.0, "avg_hold": 5},
        shadow60={"n": 10, "avg_r": 0.2})))
    assert "999" not in text and "+500.00%" not in text
