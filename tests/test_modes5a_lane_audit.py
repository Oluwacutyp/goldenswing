"""Modes5 slice-A audit: degenerate shapes rounds 1-4 left open —
huge-int OverflowError instead of refusal, padded config tokens
re-routing a mode, junk allowed_kinds silently dropped, cache-tag
aliasing (GCF/SILVER/15M read gold's bars), naive stamps localized
to UTC by clean_bars under _no_future, symlinked cache parent,
forming-bar lookahead, reversed/naive simulator clock, corrupt
target dropped for a farther pool, misaligned state/signal index,
negative displacement duck-mode, string R coerced into the matrix,
junk states crashing build_matrix, cap == threshold at huge gates
(muted in name only), RouteTable aliasing/mutation, report kinds
rendered "all" when they block everything, cap 59.5 rendered 60,
_strict key collision / set / huge-int / circular, and main5
writing results JSON before the report build can fail."""
import json
import math
import sys
from dataclasses import FrozenInstanceError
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
from goldenswing.modes.config import FAST_SCALP, SWING, ModeConfig
from goldenswing.modes.routing import (
    MUTE_MIN_N,
    CellStats,
    RouteTable,
    build_matrix,
    derive_route_table,
)
from goldenswing.modes.runner import _years, signal_passes_mode
from goldenswing.modes.simulate import simulate_scalp
from goldenswing.reader.state import MarketState

ROWS = [(100, 100.5, 99.5, 100)] * 3 + [(100, 100.4, 99.6, 100.2)] * 5
HUGE = 10 ** 400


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
@pytest.mark.parametrize("field", ["threshold", "min_displacement",
                                   "stop_buffer_atr", "cost_per_oz"])
def test_config_huge_int_refused_not_overflow(field):
    with pytest.raises(ValueError):
        ModeConfig(name="x", interval="5m", period="60d",
                   **{field: HUGE})


@pytest.mark.parametrize("kw", [
    {"name": " "}, {"name": " x"}, {"name": "x\n# evil"},
    {"interval": " 1h "}, {"interval": "1 h"}, {"period": " 60d"},
    {"interval": ""}, {"period": "\t60d"},
])
def test_config_padded_tokens_refused(kw):
    base = {"name": "x", "interval": "5m", "period": "60d"}
    base.update(kw)
    with pytest.raises(ValueError):
        ModeConfig(**base)


@pytest.mark.parametrize("kinds", [
    [123, "continuation"], [None], ["continuation", ""], [" cont"],
    b"continuation", {"continuation": 0}, [], frozenset(), [True],
])
def test_config_allowed_kinds_junk_not_dropped(kinds):
    with pytest.raises(ValueError):
        ModeConfig(name="x", interval="5m", period="60d",
                   allowed_kinds=kinds)


def test_config_clean_parity_and_route_table_seam():
    m = ModeConfig(name="x", interval="5m", period="60d",
                   allowed_kinds=["continuation", "sweep_reversal"])
    assert m.allowed_kinds == frozenset(
        {"continuation", "sweep_reversal"})
    with pytest.raises(ValueError):
        SWING.detector_config(route_table=NS())
    with pytest.raises(ValueError):
        SWING.detector_config(route_table="junk")
    table = RouteTable(muted=frozenset({("trend", "breakout")}))
    # feed13b: the gate decision is snapshotted into a shim, so
    # a flipping table cannot un-mute after the probe; routing
    # behaviour, not object identity, is the contract.
    routed = SWING.detector_config(route_table=table).route_table
    assert routed.cap_for("trend_up", "breakout") == 59.0
    duck = NS(cap_for=lambda phase, pb: None)
    assert SWING.detector_config(
        route_table=duck).route_table.cap_for(
            "trend_up", "breakout") is None


# ------------------------------------------------------------ simulate
def test_simulate_clock_must_be_real_and_ordered():
    df = make_df(ROWS)
    assert simulate_scalp(df, _sig(), horizon=2) is not None
    assert simulate_scalp(df.iloc[::-1], _sig(), horizon=2) is None
    assert simulate_scalp(df.tz_localize(None), _sig(), horizon=2) is None
    assert simulate_scalp(df.reset_index(drop=True), _sig(),
                          horizon=2) is None
    dup = df.set_axis([df.index[0]] * len(df))
    assert simulate_scalp(dup, _sig(), horizon=2) is None


@pytest.mark.parametrize("kw,call", [
    ({"targets": [float("nan"), 102.0]}, {}),
    ({"targets": ["102.0", 103.0]}, {}),
    ({"targets": [True, 102.0]}, {}),
    ({"targets": {102.0: 1}}, {}),
    ({"targets": "102"}, {}),
    ({"targets": [HUGE]}, {}),
    ({"invalidation": HUGE}, {}),
    ({"atr": HUGE}, {}),
    ({}, {"cost": HUGE}),
    ({}, {"stop_buffer_atr": HUGE}),
])
def test_simulate_corrupt_target_or_huge_absent(kw, call):
    call.setdefault("horizon", 2)
    assert simulate_scalp(make_df(ROWS), _sig(**kw), **call) is None


# ------------------------------------------------------------ runner
def test_signal_passes_alignment_and_duck_junk():
    assert signal_passes_mode(FAST_SCALP, _state(), _sig(index=10))
    # a state from another bar (future killzone/displacement) is
    # lookahead, not this signal's filter read
    assert not signal_passes_mode(
        FAST_SCALP, _state(index=999), _sig(index=10))
    assert not signal_passes_mode(SWING, NS(), _sig(index=10))
    assert not signal_passes_mode(
        FAST_SCALP, _state(index=-3), _sig(index=-3))
    assert not signal_passes_mode(
        FAST_SCALP, _state(), _sig(index=10, direction=1.0))
    neg_md = NS(killzone_only=False, allowed_kinds=None,
                min_displacement=-5.0)
    assert not signal_passes_mode(
        neg_md, _state(bull_disp_3=0.0), _sig(index=10))
    huge_md = NS(killzone_only=False, allowed_kinds=None,
                 min_displacement=HUGE)
    assert not signal_passes_mode(huge_md, _state(), _sig(index=10))
    assert not signal_passes_mode(
        FAST_SCALP, _state(bull_disp_3=HUGE), _sig(index=10))


def test_years_naive_or_duplicate_clock_unmeasured():
    df = make_df(ROWS)
    assert _years(df) > 0
    assert _years(df.tz_localize(None)) == 0.0
    assert _years(df.set_axis([df.index[0]] * len(df))) == 0.0


def test_runner_entry_validation():
    with pytest.raises(ValueError):
        mrunner.run_mode(SWING, refresh="false")
    with pytest.raises(ValueError):
        mrunner.run_mode(NS(interval="1h"), refresh=False)
    with pytest.raises(ValueError):
        mrunner.run_swing_routing(refresh=1)
    with pytest.raises(ValueError):
        mrunner._simulate(NS(), make_df(ROWS), [], 0.45)
    with pytest.raises(ValueError):
        mrunner._simulate(FAST_SCALP, make_df(ROWS), [], True)
    with pytest.raises(ValueError):
        mrunner._simulate(FAST_SCALP, make_df(ROWS), [], HUGE)
    assert mrunner._simulate(FAST_SCALP, make_df(ROWS), [], 0.45) == []


# ------------------------------------------------------------ routing
def _outcome(r, idx=0, kind="continuation"):
    s = GoldenSignal(index=idx, timestamp="t", direction=1, score=70.0,
                     kind=kind)
    return Outcome(signal=s, entry_index=idx + 1, exit_index=idx + 5,
                   exit_reason="stop", r_net=r, hold_bars=5)


def test_matrix_string_huge_r_and_junk_state_absent():
    st = [_state(index=0)]
    assert build_matrix([_outcome("-1.5")] * 40, st) == {}
    assert build_matrix([_outcome(HUGE)], st) == {}
    assert build_matrix([_outcome(-1.0)], [NS()]) == {}
    # Constructor admits a real FeatureSet only: junk/duck
    # features clean to absent (unknown phase, never the
    # duck's claimed trend), while a corrupt features object
    # assigned past the constructor is absent evidence in
    # the matrix, not an unknown-phase cell.
    duck = _state(index=0, features=NS(phase=NS(phase="trend_up")))
    assert duck.features is None
    assert list(build_matrix([_outcome(-1.0)], [duck])) == [
        ("unknown", "trend_continuation")]
    corrupt = _state(index=0)
    corrupt.features = NS()
    assert build_matrix([_outcome(-1.0)], [corrupt]) == {}
    honest = _state(index=0, features=FeatureSet(
        index=0, phase=PhaseState(phase="trend_up")))
    assert list(build_matrix([_outcome(-1.0)], [honest])) == [
        ("trend", "trend_continuation")]
    assert build_matrix([_outcome(-1.0, kind=["continuation"])],
                        st) == {}
    # (position in the states list is the matrix contract — the
    # routing neighbour fixture carries a state whose index field
    # lags its slot, so slot position wins there)
    assert build_matrix([_outcome(-1.0)], "abc") == {}
    assert build_matrix([_outcome(-1.0)], iter(st)) == {}
    assert build_matrix("junk", st) == {}
    cells = build_matrix([_outcome(-1.0)] * 40, st)
    assert next(iter(cells.values())).avg_r == -1.0


def test_derive_huge_and_cap_below_huge_threshold():
    loser = {("trend", "breakout"): CellStats(n=40, avg_r=-0.5)}
    assert derive_route_table(loser, golden_threshold=HUGE).cap == 59.0
    huge_avg = {("trend", "breakout"): CellStats(n=40, avg_r=-HUGE)}
    assert derive_route_table(huge_avg).muted == frozenset()
    wide = derive_route_table(loser, golden_threshold=1e308)
    assert wide.muted == frozenset(loser)
    assert math.isfinite(wide.cap) and wide.cap < 1e308
    assert wide.cap_for("trend_up", "breakout") == wide.cap
    table = RouteTable(muted=frozenset({("trend", "breakout")}),
                       cap=1e308, golden_threshold=1e308)
    assert table.cap < 1e308


def test_route_table_sanitized_copied_and_frozen():
    cells = {("trend", "breakout"): CellStats(n=40, avg_r=-0.5)}
    table = RouteTable(cells=cells,
                       muted=[["trend", "breakout"]], min_n="junk")
    assert table.min_n == MUTE_MIN_N
    assert table.cap_for("trend_up", "breakout") == 59.0
    cells.clear()
    assert table.cells != {}
    assert RouteTable(cells="junk").cells == {}
    assert RouteTable(min_n=0).min_n == MUTE_MIN_N
    with pytest.raises(FrozenInstanceError):
        table.cap = float("nan")
    object.__setattr__(table, "cap", float("nan"))
    assert table.cap_for("trend_up", "breakout") == 59.0


# ------------------------------------------------------------ data
def test_tag_identity_is_injective():
    assert mdata._tag("GC=F", "15m", "60d") == "GCF_15M_60d"
    assert mdata._tag("SI=F", "5m", "60d") == "SILVER_5M_60d"
    pairs = [
        (("GC=F", "15m", "60d"), ("GCF", "15m", "60d")),
        (("SI=F", "15m", "60d"), ("SILVER", "15m", "60d")),
        (("DX-Y.NYB", "15m", "60d"), ("DOLLAR", "15m", "60d")),
        (("GC_F", "15m", "60d"), ("GC/F", "15m", "60d")),
        (("GC=F", "15m", "60d"), ("GC=F", "15M", "60d")),
        (("A", "15/m", "60d"), ("A", "15_m", "60d")),
        (("A", "15m", "60/d"), ("A", "15m", "60_d")),
    ]
    for a, b in pairs:
        assert mdata._tag(*a) != mdata._tag(*b), (a, b)
        assert mdata._tag(*a) == mdata._safe_tag(mdata._tag(*a))
    gold_tag = mdata._tag("GC=F", "15m", "60d")
    with pytest.raises(ValueError):
        mdata.load_intraday("GCF", "15m", "60d", gold_tag)
    with pytest.raises(ValueError):
        mdata.load_intraday("GC=F", "15M", "60d", gold_tag)
    with pytest.raises(ValueError):
        mdata._tag(123, "15m", "60d")


def _frame(index):
    return pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5,
         "volume": 10.0}, index=index)


def test_data_naive_clock_not_localized_by_clean_bars(tmp_path,
                                                      monkeypatch):
    naive = _frame(pd.date_range("2026-01-01", periods=150,
                                 freq="15min"))
    p = tmp_path / "naive.csv"
    naive.to_csv(p)
    assert mdata._load_cached(p) is None
    fake = NS(download=lambda *a, **k: naive.rename(
        columns=str.capitalize))
    monkeypatch.setitem(sys.modules, "yfinance", fake)
    assert mdata.fetch_intraday(
        "GC=F", "15m", "60d", tmp_path / "f.csv") is None
    assert not (tmp_path / "f.csv").exists()


def test_data_symlinked_parent_refused(tmp_path, monkeypatch):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    frame = _frame(pd.date_range("2026-01-01", periods=150,
                                 freq="15min", tz="UTC"))
    frame.to_csv(elsewhere / "c.csv")
    linkdir = tmp_path / "linkdir"
    linkdir.symlink_to(elsewhere, target_is_directory=True)
    assert mdata._load_cached(linkdir / "c.csv") is None
    fake = NS(download=lambda *a, **k: frame.rename(
        columns=str.capitalize))
    monkeypatch.setitem(sys.modules, "yfinance", fake)
    assert mdata.fetch_intraday(
        "GC=F", "15m", "60d", linkdir / "new.csv") is None
    assert not (elsewhere / "new.csv").exists()


def test_data_forming_bar_is_lookahead(tmp_path, monkeypatch):
    now = pd.Timestamp.now(tz="UTC").floor("15min")
    idx = pd.date_range(end=now, periods=150, freq="15min", tz="UTC")
    frame = _frame(idx)  # last bar stamped now: still forming
    p = tmp_path / "c.csv"
    frame.to_csv(p)
    cached = mdata._load_cached(p, "15m")
    assert cached is not None and len(cached) == 149
    assert cached.index[-1] < now
    fake = NS(download=lambda *a, **k: frame.rename(
        columns=str.capitalize))
    monkeypatch.setitem(sys.modules, "yfinance", fake)
    fetched = mdata.fetch_intraday(
        "GC=F", "15m", "60d", tmp_path / "f.csv")
    assert fetched is not None and len(fetched) == 149
    assert fetched.index[-1] < now


# ------------------------------------------------------------ report
def _fake_run(mode=None):
    return NS(mode=mode or SWING, bars=1, start="a", end="b", years=1.0,
              peers_available={}, n_scanned=0, n_filtered=0,
              n_simulated=0, book={}, book_zero_cost={}, shadow={},
              shadow60={}, cost_r_mean=None, cost_r_median=None,
              cost_r_p90=None, exit_mix={})


def test_report_kinds_rendered_honestly():
    empty = NS(name="x", interval="5m", killzone_only=False,
               allowed_kinds=frozenset(), min_displacement=0.0,
               exit_style="nearest_pool", horizon=6, cost_per_oz=0.45)
    text = "\n".join(mreport._mode_section(_fake_run(empty)))
    assert "allowed_kinds=all" not in text
    assert "allowed_kinds=none" in text
    single = NS(name="x", interval="5m", killzone_only=False,
                allowed_kinds="continuation", min_displacement=-5.0,
                exit_style="nearest_pool", horizon=6, cost_per_oz=0.45)
    text = "\n".join(mreport._mode_section(_fake_run(single)))
    assert "allowed_kinds=continuation" in text
    assert "min_displacement=-5" not in text


def test_report_strict_no_collision_or_crash():
    with pytest.raises(ValueError):
        mreport._strict({1: "a", "1": "b"})
    with pytest.raises(ValueError):
        mreport._strict({(1, 2): "a"})
    circ = {}
    circ["self"] = circ
    with pytest.raises(ValueError):
        mreport._strict(circ)
    payload = json.dumps(
        mreport._strict({"s": {1, 2}, "h": 10 ** 5000, "ok": 3}),
        allow_nan=False)
    assert json.loads(payload) == {"s": None, "h": None, "ok": 3}


def test_report_routing_cap_and_junk_cell():
    routing = NS(
        n_signals_off=40, n_signals_on=40, start="s", end="e",
        table=NS(min_n=30, cap=59.5, muted=[["trend", "breakout"]]),
        cells={("trend", "breakout"): NS(n=40)},
        off_book60={}, on_book60={}, off_book50={}, on_book50={},
        off_shadow60={}, on_shadow60={})
    text = "\n".join(mreport._routing_section(routing))
    assert "capped at 59.5" in text
    assert "capped at 60" not in text
    assert "MUTED" in text
    assert "n/a" in text


def test_main5_build_failure_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(mreport, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(mreport, "run_mode",
                        lambda *a, **k: _fake_run())
    monkeypatch.setattr(
        mreport, "run_swing_routing",
        lambda *a, **k: NS(cells={}, table=None, off_book60={},
                           on_book60={}, off_book50={}, on_book50={},
                           off_shadow60={}, on_shadow60={}))

    def boom(*a, **k):
        raise RuntimeError("report boom")

    monkeypatch.setattr(mreport, "build_modes_report", boom)
    with pytest.raises(RuntimeError):
        mreport.main5([])
    assert not (tmp_path / "data" / "modes_results.json").exists()
    assert not (tmp_path / "MODES.md").exists()


def test_write_atomic_refuses_directory_and_bytes(tmp_path):
    with pytest.raises((ValueError, OSError, TypeError)):
        mreport._write_atomic(tmp_path, "x")
    target = tmp_path / "out.txt"
    target.write_text("keep")
    with pytest.raises(TypeError):
        mreport._write_atomic(target, b"bytes")
    assert target.read_text() == "keep"


# ------------------------------------------------------------ composed
def test_composed_matrix_to_detector_cap():
    # string-R outcomes must not mute; real losers must, end to end
    st = [_state(index=0)]
    fake = derive_route_table(build_matrix([_outcome("-1.5")] * 40, st))
    assert fake.muted == frozenset()
    real = derive_route_table(build_matrix([_outcome(-1.0)] * 40, st))
    assert real.muted != frozenset()
    cfg = SWING.detector_config(route_table=real)
    phase, playbook = next(iter(real.muted))
    assert cfg.route_table.cap_for(
        "trend_up" if phase == "trend" else phase, playbook) == 59.0
