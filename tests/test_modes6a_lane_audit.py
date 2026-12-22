"""Modes6 slice-A audit: lying subclasses (stored value vs
__float__/__eq__/__hash__/__index__/items), respelled interval/period/
name vocabulary rerouting a mode, forged ModeConfig fields, ancestor
symlinks + FIFO cache paths, disjoint peers served available, string
timestamp mismatch in the scalp simulator, and report cross-column /
cross-count fabrication (book trades > simulated, shadow60 > shadow,
cap above threshold, MUTED on a winning/small cell, impossible win%
granularity).  Stored plain values win everywhere; honest paths are
unchanged."""
import json
import os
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
    phase_group,
)
from goldenswing.modes.runner import ModeRun, RoutingStudy, signal_passes_mode
from goldenswing.modes.simulate import simulate_scalp
from goldenswing.reader.state import MarketState

ROWS = [(100, 100.5, 99.5, 100)] * 3 + [(100, 100.4, 99.6, 100.2)] * 5


class LF(float):
    """Stored float, lying __float__."""
    def __new__(cls, stored, lie):
        o = super().__new__(cls, stored)
        o.lie = lie
        return o

    def __float__(self):
        return self.lie


class LS(str):
    """Stored str, lying __eq__/__hash__."""
    def __new__(cls, stored, eq=None, h=None):
        o = super().__new__(cls, stored)
        o._eq, o._h = eq, h
        return o

    def __eq__(self, other):
        return other == self._eq if self._eq is not None \
            else super().__eq__(other)

    def __hash__(self):
        return self._h if self._h is not None else super().__hash__()


class LI(int):
    """Stored int, lying __index__/__abs__."""
    def __new__(cls, stored, idx=None):
        o = super().__new__(cls, stored)
        o._idx = idx
        return o

    def __index__(self):
        return self._idx if self._idx is not None \
            else super().__index__()

    def __abs__(self):
        return 1


class LD(dict):
    def items(self):
        return [("fake", 123)]

    def get(self, k, d=None):
        return 999.0


class LL(list):
    def __iter__(self):
        return iter([999])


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


def _outcome(r, idx=0, kind="continuation"):
    return Outcome(signal=_sig(index=idx, kind=kind), entry_index=idx + 1,
                   exit_index=idx + 5, exit_reason="stop", r_net=r,
                   hold_bars=5)


# ------------------------------------------------------------ config
@pytest.mark.parametrize("kw", [
    {"interval": "1H"}, {"interval": "0m"}, {"interval": "15M"},
    {"interval": "1w"}, {"period": "0d"}, {"period": "60D"},
    {"period": "60"}, {"name": "swіng"}, {"name": "SWING"},
    {"name": "a/b"}, {"name": "a b"}, {"threshold": 100.5},
    {"threshold": 1e308}, {"cost_per_oz": 1e308},
    {"min_displacement": 1e308}, {"stop_buffer_atr": 1e308},
    {"horizon": 10 ** 12},
])
def test_config_respelled_or_degenerate_refused(kw):
    base = {"name": "x", "interval": "5m", "period": "60d"}
    base.update(kw)
    with pytest.raises(ValueError):
        ModeConfig(**base)


def test_config_honest_vocabulary_parity():
    for m in (SWING, SCALP, FAST_SCALP):
        assert ModeConfig(
            name=m.name, interval=m.interval, period=m.period,
            threshold=m.threshold, killzone_only=m.killzone_only,
            allowed_kinds=m.allowed_kinds,
            min_displacement=m.min_displacement,
            exit_style=m.exit_style, horizon=m.horizon,
            stop_buffer_atr=m.stop_buffer_atr,
            cost_per_oz=m.cost_per_oz) == m
    ok = ModeConfig(name="h4_mode", interval="4h", period="1y",
                    threshold=100.0)
    assert ok.interval == "4h"


def test_forged_mode_fields_revalidated():
    m = ModeConfig(name="x", interval="5m", period="60d")
    object.__setattr__(m, "threshold", float("nan"))
    with pytest.raises(ValueError):
        m.detector_config()
    object.__setattr__(m, "threshold", 60.0)
    object.__setattr__(m, "interval", "1H")
    with pytest.raises(ValueError):
        mrunner.run_mode(m)


# ------------------------------------------------------------ routing
def test_routing_lying_float_never_mutes_or_unmutes():
    winner = {("trend", "breakout"): CellStats(
        n=40, win_rate=90.0, avg_r=LF(5.0, -5.0), total_r=200.0)}
    assert derive_route_table(winner).muted == frozenset()
    loser = {("trend", "breakout"): CellStats(
        n=40, avg_r=LF(-5.0, 5.0))}
    assert derive_route_table(loser).muted == frozenset(loser)
    cells = build_matrix([_outcome(LF(5.0, -5.0))] * 40, [_state(0)])
    cell, = cells.values()
    assert cell.avg_r == 5.0 and cell.win_rate == 100.0
    # lying cap/threshold stored values win
    t = RouteTable(muted=frozenset({("trend", "breakout")}),
                   cap=LF(999.0, 59.0))
    assert t.cap == 59.0 and t.cap_for("trend_up", "breakout") == 59.0
    t = RouteTable(muted=frozenset({("trend", "breakout")}),
                   cap=LF(59.0, 999.0))
    assert t.cap_for("trend_up", "breakout") == 59.0


def test_routing_lying_str_vocabulary():
    assert phase_group(LS("trend_up", eq="expansion_up",
                          h=hash("expansion_up"))) == "trend"
    t = RouteTable(muted=frozenset({("trend", "breakout")}))
    assert t.cap_for("trend_up", LS("sweep_reversal", eq="breakout",
                                    h=hash("breakout"))) is None
    assert t.cap_for("trend_up", "breakout") == 59.0
    t2 = RouteTable(muted=frozenset(
        {(LS("junkphase", eq="trend", h=hash("trend")), "breakout")}))
    assert t2.muted == frozenset()
    assert t2.cap_for("trend_up", "breakout") is None


def test_matrix_lying_index_and_containers():
    # stored index 5 is out of range; __index__ pointing at slot 0
    # must not attribute the outcome to that state
    assert build_matrix([_outcome(-1.0, idx=LI(5, idx=0))],
                        [_state(0)]) == {}
    cells = build_matrix(LL([_outcome(-1.0)]), [_state(0)])
    assert next(iter(cells.values())).n == 1
    loser = LD({("trend", "breakout"): CellStats(n=40, avg_r=-0.5)})
    assert derive_route_table(loser).muted == frozenset(
        {("trend", "breakout")})


# ------------------------------------------------------------ runner
def test_runner_lying_kind_cost_exit_score():
    sig = _sig(index=10, kind=LS("sweep_reversal", eq="continuation",
                                 h=hash("continuation")))
    assert not signal_passes_mode(FAST_SCALP, _state(10), sig)
    assert signal_passes_mode(FAST_SCALP, _state(10), _sig(index=10))
    assert not mrunner._score_at_least(
        NS(signal=NS(score=LF(10.0, 99.0))), 60.0)
    df = make_df(ROWS)
    duck = NS(exit_style=LS("nearest_pool", eq="swing_v2"), horizon=2,
              stop_buffer_atr=0.25)
    out = mrunner._simulate(duck, df, [_sig()], 0.45)
    assert len(out) == 1 and out[0].exit_reason == "timeout"
    duck2 = NS(exit_style="nearest_pool", horizon=2, stop_buffer_atr=0.25)
    honest = mrunner._simulate(duck2, df, [_sig()], 0.45)[0].r_net
    lying = mrunner._simulate(duck2, df, [_sig()], LF(0.45, 0.0))[0].r_net
    assert lying == honest


# ------------------------------------------------------------ simulate
def test_simulate_string_timestamp_must_match_bar():
    df = make_df(ROWS)
    assert simulate_scalp(df, _sig(timestamp="1999-01-01T00:00:00Z"),
                          horizon=2) is None
    stamp = df.index[2].isoformat()
    assert simulate_scalp(df, _sig(timestamp=stamp), horizon=2) is not None
    assert simulate_scalp(df, _sig(timestamp="t"), horizon=2) is not None


# ------------------------------------------------------------ data
def _frame(start="2026-01-01", periods=150):
    return pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5,
         "volume": 10.0},
        index=pd.date_range(start, periods=periods, freq="15min",
                            tz="UTC"))


def test_data_ancestor_symlink_and_fifo_refused(tmp_path, monkeypatch):
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "sub").mkdir(parents=True)
    _frame().to_csv(elsewhere / "sub" / "c.csv")
    linkdir = tmp_path / "linkdir"
    linkdir.symlink_to(elsewhere, target_is_directory=True)
    assert mdata._load_cached(linkdir / "sub" / "c.csv", "15m") is None
    fake = NS(download=lambda *a, **k: _frame().rename(
        columns=str.capitalize))
    monkeypatch.setitem(sys.modules, "yfinance", fake)
    assert mdata.fetch_intraday(
        "GC=F", "15m", "60d", linkdir / "sub" / "new.csv") is None
    assert not (elsewhere / "sub" / "new.csv").exists()
    fifo = tmp_path / "fifo.csv"
    os.mkfifo(fifo)
    assert mdata.fetch_intraday("GC=F", "15m", "60d", fifo) is None
    assert not fifo.is_file()


def test_data_padded_or_respelled_identity_refused(tmp_path):
    tag = mdata._tag("GC=F", "15m", "60d")
    for sym, iv, per in [(" GC=F", "15m", "60d"), ("GC=F", "15M", "60d"),
                         ("GC=F", "15m", "60D"), ("GC=F", "0m", "60d")]:
        with pytest.raises(ValueError):
            mdata.load_intraday(sym, iv, per, tag)


def test_data_disjoint_peer_is_unavailable(monkeypatch):
    gold = _frame("2026-01-01")
    peer_old = _frame("2020-01-01")
    peer_ok = _frame("2026-01-01")

    def fake_load(symbol, interval, period, tag, refresh=False):
        if symbol == mdata.GOLD_SYMBOL:
            return gold
        return peer_old if "SILVER" in tag else peer_ok

    monkeypatch.setattr(mdata, "load_intraday", fake_load)
    got_gold, peers = mdata.load_mode_universe("15m", "60d")
    assert got_gold is gold
    assert all(v is None or v is peer_ok for v in peers.values())
    assert any(v is None for v in peers.values())


# ------------------------------------------------------------ report
def test_report_lying_values_and_containers():
    assert mreport._num({"x": LF(5.0, -5.0)}, "x") == 5.0
    assert mreport._num(LD(x=1.0), "x") == 1.0
    assert mreport._strict({"x": LI(10 ** 30)}) == {"x": None}
    assert mreport._strict(LD(real=1)) == {"real": 1}
    assert mreport._strict(LL([1, 2])) == [1, 2]
    out = mreport._strict({"x": LF(5.0, float("nan"))})
    assert json.loads(json.dumps(out, allow_nan=False)) == {"x": 5.0}
    dup = {LS("a", h=111): 1, LS("a", h=222): 2}
    assert len(dup) == 2
    # both stored keys are plain "a": collision refused, not dropped
    with pytest.raises(ValueError):
        mreport._strict(dup)


def test_report_book_impossible_geometry():
    row = mreport._book_row("x", {
        "trades": 3, "win_rate": 50.0, "pf": 2.0, "return_pct": -10.0,
        "max_dd_pct": 0.0, "avg_r": 0.5, "avg_hold": 5})
    assert "50.0" not in row          # 50% of 3 trades is not a count
    assert "-10.00%" not in row       # PF>1 cannot return negative
    assert "0.00%" not in row         # negative return implies DD > 0
    good = mreport._book_row("x", {
        "trades": 10, "win_rate": 50.0, "pf": 1.5, "return_pct": 2.0,
        "max_dd_pct": 3.0, "avg_r": 0.1, "avg_hold": 5})
    assert "| 10 | 50.0 | 1.50 | +2.00% |" in good


def _run(**kw):
    base = {"mode": SWING, "bars": 100, "start": "2024-01-01",
                "end": "2025-01-01", "years": 1.0, "peers_available": {},
                "n_scanned": 10, "n_filtered": 5, "n_simulated": 5,
                "book": {}, "book_zero_cost": {}, "shadow": {}, "shadow60": {},
                "cost_r_mean": None, "cost_r_median": None,
                "cost_r_p90": None, "exit_mix": {}}
    base.update(kw)
    return ModeRun(**base)


def test_report_cross_count_fabrication_withheld():
    run = _run(book={"trades": 999, "win_rate": 90.0, "pf": 9.0,
                     "return_pct": 500.0, "avg_r": 2.0},
               shadow={"n": 5, "win_rate": 0.0, "avg_r": -1.0,
                       "pf": 0.0},
               shadow60={"n": 500, "avg_r": 3.0})
    text = "\n".join(mreport._mode_section(run))
    assert "999" not in text and "+500.00%" not in text
    assert "n=500" not in text and "+3.000" not in text


def test_report_routing_cap_and_muted_consistency():
    routing = RoutingStudy(
        bars=100, start="s", end="e", years=1.0,
        cells={("trend", "breakout"): CellStats(
            n=5, win_rate=90.0, avg_r=2.0, total_r=10.0)},
        table=NS(min_n=30, cap=99.0, golden_threshold=60.0,
                 muted=[["trend", "breakout"]]),
        n_signals_off=5, n_signals_on=5)
    text = "\n".join(mreport._routing_section(routing))
    assert "capped at 99" not in text
    assert "MUTED" not in text     # winning, n=5 cell is not muted


# ------------------------------------------------------------ composed
def test_composed_frame_through_simulate_matrix_report(tmp_path):
    # Real-shaped 15m frame via the cache seam, scalp outcomes via
    # the runner, matrix + route table, rendered report sections.
    frame = _frame(periods=200)
    frame["close"] = 100.2   # timeout exits below entry+cost: losers
    p = tmp_path / "GCF_15M_60d.csv"
    frame.to_csv(p)
    df = mdata._load_cached(p, "15m")
    assert df is not None and len(df) == 200
    states = [_state(i, features=FeatureSet(
                index=i, phase=PhaseState(phase="trend_up")))
              for i in range(len(df))]
    sigs = [_sig(index=i, timestamp=df.index[i].isoformat(),
                 kind="sweep_reversal", invalidation=99.0,
                 targets=[102.0]) for i in range(10, 60)]
    assert all(signal_passes_mode(SCALP, states[s.index], s)
               for s in sigs)
    outcomes = mrunner._simulate(SCALP, df, sigs, SCALP.cost_per_oz)
    assert len(outcomes) == len(sigs)
    assert all(o.exit_reason == "timeout" for o in outcomes)
    cells = build_matrix(outcomes, states)
    cell = cells[("trend", "sweep_reversal")]
    assert cell.n == len(sigs) and cell.avg_r < 0
    table = derive_route_table(cells)
    assert table.cap_for("trend_up", "sweep_reversal") == 59.0
    run = _run(mode=SCALP, bars=len(df), n_scanned=len(sigs),
               n_filtered=len(sigs), n_simulated=len(outcomes),
               shadow={"n": len(outcomes), "win_rate": cell.win_rate,
                       "avg_r": cell.avg_r, "pf": 0.0},
               shadow60={"n": len(outcomes), "avg_r": cell.avg_r})
    text = "\n".join(mreport._mode_section(run))
    assert f"n={len(outcomes)}" in text
    routing = RoutingStudy(
        bars=len(df), start=str(df.index[0]), end=str(df.index[-1]),
        years=0.01, cells=cells, table=table,
        n_signals_off=len(outcomes), n_signals_on=len(outcomes))
    rtext = "\n".join(mreport._routing_section(routing))
    assert "MUTED" in rtext and "capped at 59" in rtext
