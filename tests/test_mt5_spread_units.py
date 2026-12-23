"""MT5 bar spread is POINTS, never price (root-cause fix).

Live failure: "MT5 engine FAILED to start: worker dataframe
spread absurd vs price".  The wire validator compared spread
points directly to close price: on a digits-3 XAUUSDm symbol
(point 0.001, median spread 240 points = $0.24) at close
~4000 the ceiling was 4000 * 0.02 = 80 points, so honest
bars were refused and the engine could never start.  The
envelope now carries the symbol's measured point and the
check converts points -> price first; without a point the
feed contract applies (integer points, 0..1e6), never a
cross-unit comparison.
"""
from __future__ import annotations

from types import SimpleNamespace as NS

import pandas as pd
import pytest

import goldenswing.execution.mt5_isolated as iso
import goldenswing.execution.mt5_worker as wk


def _frame(spread, close=4000.5):
    return pd.DataFrame(
        {"open": [4000.0], "high": [4001.0], "low": [3999.0],
         "close": [close], "volume": [10.0],
         "real_volume": [0.0], "spread": [float(spread)]},
        index=pd.DatetimeIndex(["2026-01-01"], tz="UTC"))


def test_digits3_gold_honest_spread_accepted():
    # Median XAUUSDm spread: 240 points * 0.001 = $0.24.
    wire = wk._json_safe(_frame(240), _point=0.001)
    assert wire["point"] == 0.001
    back = iso._frame_from_wire(wire)
    assert back["spread"].tolist() == [240.0]
    assert back["close"].tolist() == [4000.5]


def test_digits2_gold_honest_spread_accepted():
    # Digits-2 gold: point 0.01, 24 points = $0.24.
    wire = wk._json_safe(_frame(24), _point=0.01)
    back = iso._frame_from_wire(wire)
    assert back["spread"].tolist() == [24.0]


def test_truly_absurd_spread_refused_named():
    # 100_000 points * 0.001 = $100 > 2% of 4000.5 ($80.01).
    wire = wk._json_safe(_frame(100_000), _point=0.001)
    with pytest.raises(RuntimeError, match="spread absurd"):
        iso._frame_from_wire(wire)


def test_missing_point_falls_back_to_feed_contract():
    # No point on the envelope: integer points <= 1e6 stand,
    # with NO cross-unit price comparison (240 > 80 ceiling
    # under the old bug).
    wire = wk._json_safe(_frame(240))
    assert "point" not in wire
    back = iso._frame_from_wire(wire)
    assert back["spread"].tolist() == [240.0]
    # Beyond the feed contract still refuses named.
    wire = wk._json_safe(_frame(2_000_000))
    with pytest.raises(RuntimeError, match="spread absurd"):
        iso._frame_from_wire(wire)
    # Non-integer points are not MT5 bar spread.
    wire = wk._json_safe(_frame(240))
    wire["rows"][0][-1] = 240.5
    with pytest.raises(RuntimeError, match="spread absurd"):
        iso._frame_from_wire(wire)


def test_forged_point_refused_named():
    # An invented non-MT5 point (not 10^-digits) refuses.
    wire = wk._json_safe(_frame(100_000), _point=0.001)
    wire["point"] = 0.0007
    with pytest.raises(RuntimeError, match="point corrupt"):
        iso._frame_from_wire(wire)
    wire["point"] = "0.001"
    with pytest.raises(RuntimeError, match="point corrupt"):
        iso._frame_from_wire(wire)


def test_worker_resolves_and_caches_point():
    calls = []

    def symbol_point_digits(symbol):
        calls.append(symbol)
        return 0.001, 3

    worker = wk._Worker.__new__(wk._Worker)
    worker.feed = NS(cfg=NS(symbol="XAUUSDm"),
                     symbol_point_digits=symbol_point_digits)
    worker._point_cache = {}
    frames = {"H1": _frame(240), "M15": _frame(260)}
    point = worker._frame_point(frames)
    assert point == 0.001
    assert worker._frame_point(frames) == 0.001
    assert calls == ["XAUUSDm"]  # cached, one terminal read
    # Warmup-shaped reply: dict of frames, point on each
    # envelope, parent accepts every TF (engine start path).
    wire = wk._json_safe(frames, _point=point)
    back = iso._frames_from_wire(wire)
    assert sorted(back) == ["H1", "M15"]
    assert back["M15"]["spread"].tolist() == [260.0]


def test_worker_point_unresolvable_falls_back():
    def boom(symbol):
        raise RuntimeError("terminal down")

    worker = wk._Worker.__new__(wk._Worker)
    worker.feed = NS(cfg=NS(symbol="XAUUSDm"),
                     symbol_point_digits=boom)
    worker._point_cache = {}
    assert worker._frame_point(_frame(240)) is None
    # Parent still accepts honest bars under the feed
    # contract — no cross-unit refusal, engine starts.
    wire = wk._json_safe(_frame(240),
                         _point=worker._frame_point(_frame(240)))
    assert iso._frame_from_wire(wire)["spread"].tolist() == [240.0]
