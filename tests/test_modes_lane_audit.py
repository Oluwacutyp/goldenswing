"""Modes lane audit: degenerate inputs are absent/refused, never
fabricated — negative index wrap, horizon<=0 past-bar R, direction
0/2, corrupt bars minting fills, NaN R un-muting losing cells, NaN
displacement clearing the fast-scalp gate, config string traps,
cache-tag path traversal, strict JSON."""
import json
import math

import pytest
from conftest import make_df

from goldenswing.backtest.harness import Outcome
from goldenswing.golden.detector import GoldenSignal
from goldenswing.modes.config import FAST_SCALP, ModeConfig
from goldenswing.modes.data import _safe_tag, _tag
from goldenswing.modes.report import _book_row, _strict
from goldenswing.modes.routing import (
    CellStats,
    RouteTable,
    build_matrix,
    derive_route_table,
    phase_group,
)
from goldenswing.modes.runner import _years, signal_passes_mode
from goldenswing.modes.simulate import simulate_scalp
from goldenswing.reader.state import MarketState

ROWS = [(100, 100.5, 99.5, 100)] * 3 + [(100, 100.4, 99.6, 100.2)] * 5


def _sig(**kw):
    base = {"index": 2, "timestamp": "t", "direction": 1, "score": 70.0,
                "kind": "continuation", "invalidation": 99.0, "atr": 1.0,
                "targets": [102.0]}
    base.update(kw)
    return GoldenSignal(**base)


def test_scalp_clean_parity():
    o = simulate_scalp(make_df(ROWS), _sig(), horizon=2)
    assert o is not None and o.exit_reason == "timeout"
    assert o.r_net == pytest.approx(-0.2)


@pytest.mark.parametrize("kw,call", [
    ({"index": -3}, {}), ({"direction": 2}, {}),
    ({"direction": 0}, {}), ({"direction": True}, {}),
    ({"invalidation": float("nan")}, {}),
    ({"targets": [float("inf")]}, {}), ({"targets": None}, {}),
    ({}, {"horizon": 0}), ({}, {"horizon": -2}),
    ({}, {"horizon": float("nan")}), ({}, {"cost": -0.45}),
    ({}, {"cost": float("nan")}),
    ({}, {"stop_buffer_atr": -1.0}),
    ({}, {"stop_buffer_atr": float("nan")}),
])
def test_scalp_degenerate_absent(kw, call):
    call.setdefault("horizon", 2)
    assert simulate_scalp(make_df(ROWS), _sig(**kw), **call) is None


def test_scalp_corrupt_bar_voids_but_earlier_exit_books():
    inf_rows = ROWS[:3] + [(100, float("inf"), 99.6, 100.2)] + ROWS[4:]
    assert simulate_scalp(make_df(inf_rows), _sig(), horizon=8) is None
    nan_rows = ROWS[:5] + [(float("nan"),) * 4] + ROWS[6:]
    assert simulate_scalp(make_df(nan_rows), _sig(), horizon=3) is None
    # target hit on a sound bar before the corrupt one still books
    hit = ROWS[:3] + [(100, 103.0, 99.6, 102.5),
                      (float("nan"),) * 4] + ROWS[5:]
    o = simulate_scalp(make_df(hit), _sig(), horizon=8)
    assert o is not None and o.exit_reason == "target"
    assert simulate_scalp(None, _sig()) is None


def _state(**kw):
    base = {"index": 10, "timestamp": "t", "close": 100.0, "atr": 1.0,
                "trend": "up", "bias": 1, "killzone": True,
            "session": "london",
                "bull_disp_3": 1.3, "bear_disp_3": 0.0}
    base.update(kw)
    return MarketState(**base)


def test_filters_fail_closed():
    assert signal_passes_mode(FAST_SCALP, _state(), _sig(index=10))
    assert not signal_passes_mode(
        FAST_SCALP, _state(bull_disp_3=float("nan")), _sig(index=10))
    assert not signal_passes_mode(
        FAST_SCALP, _state(bull_disp_3=0.0, bear_disp_3=1.4),
        _sig(index=10, direction=2))
    assert not signal_passes_mode(
        FAST_SCALP, _state(killzone="false"), _sig(index=10))


def test_config_refuses_degenerate():
    with pytest.raises(ValueError):
        ModeConfig(name="x", interval="5m", period="60d",
                   min_displacement=float("nan"))
    with pytest.raises(ValueError):
        ModeConfig(name="x", interval="5m", period="60d", cost_per_oz=-1)
    with pytest.raises(ValueError):
        ModeConfig(name="x", interval="5m", period="60d",
                   exit_style="junk")
    with pytest.raises(ValueError):
        ModeConfig(name="x", interval="5m", period="60d", horizon=0)
    # Non-bool killzone_only is refused, never silently OFF
    # (modes4: 1/"true" used to disable the filter).
    with pytest.raises(ValueError):
        ModeConfig(name="x", interval="5m", period="60d",
                   killzone_only="false")
    m = ModeConfig(name="x", interval="5m", period="60d",
                   allowed_kinds="continuation", killzone_only=False)
    assert m.allowed_kinds == frozenset({"continuation"})
    assert m.killzone_only is False
    assert not signal_passes_mode(m, _state(), _sig(index=10, kind="cont"))


def _outcome(idx, r):
    s = GoldenSignal(index=idx, timestamp="t", direction=1, score=70.0,
                     kind="continuation")
    return Outcome(signal=s, entry_index=idx + 1, exit_index=idx + 5,
                   exit_reason="target", r_net=r, hold_bars=5)


def test_matrix_degenerate_absent():
    states = [None] * 101
    states[100] = _state(index=100)
    assert build_matrix([_outcome(-1, -1.0)], states) == {}
    assert build_matrix([_outcome(500, -1.0)], states) == {}
    assert build_matrix([_outcome(100, float("nan"))] * 40, states) == {}
    cells = build_matrix([_outcome(100, -1.0)] * 40, states)
    assert next(iter(cells.values())).avg_r == -1.0
    assert phase_group(["trend_up"]) == "unknown"


def test_derive_and_cap_degenerate():
    loser = {("trend", "breakout"): CellStats(n=40, avg_r=-0.5)}
    assert derive_route_table(loser).muted == frozenset(loser)
    nan_cell = {("trend", "breakout"): CellStats(n=40, avg_r=float("nan"))}
    assert derive_route_table(nan_cell).muted == frozenset()
    empty = {("trend", "breakout"): CellStats(n=0, avg_r=-1.0)}
    assert derive_route_table(empty, min_n=0).muted == frozenset()
    assert derive_route_table(loser, golden_threshold=float("inf")).cap == 59.0
    table = RouteTable(muted=frozenset({("trend", "breakout")}),
                       cap=float("nan"))
    assert table.cap == 59.0
    assert table.cap_for("trend_up", ["breakout"]) is None


def test_years_tag_and_strict_json():
    df = make_df(ROWS)
    assert _years(df) > 0
    assert _years(df.iloc[::-1]) == 0.0
    assert _years(make_df([])) == 0.0
    assert "/" not in _tag("../../evil", "5m", "60d")
    assert _safe_tag("../../evil") == "evil"
    payload = json.dumps(_strict({"x": float("nan"),
                                  "y": [float("inf"), 1.0]}),
                         allow_nan=False)
    assert json.loads(payload) == {"x": None, "y": [None, 1.0]}
    assert "nan" not in _book_row("x", {"pf": float("nan")})
    assert math.isfinite(FAST_SCALP.min_displacement)
