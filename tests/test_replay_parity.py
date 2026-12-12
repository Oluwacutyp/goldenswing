"""Replay/live parity for the shared exit simulator.

Live truth: bars are bid; a long pays spread on entry (ask) and
exits at bid, so every outcome carries spread/risk.  A gap
through the stop fills at the open, not the stop.  Intrabar
stop/target happen during the bar; an invalidation CLOSE is
only known at bar end, so it cannot pre-empt an intrabar exit
on the same bar.  Stop still wins same-bar stop+target.
"""
import numpy as np
import pytest

from goldenswing.playbooks.common import simulate_exit
from goldenswing.playbooks.killzone_open import simulate_ladder_exit


# long: entry 100, stop 99, invalidation 99.25, target 101.5, risk 1
def _bars(rows):
    a = np.array(rows, dtype=float)
    return a[:, 0], a[:, 1], a[:, 2], a[:, 3]


def test_spread_cost_charged():
    o, h, l, c = _bars([(100, 100.5, 99.8, 100.2),
                        (100.2, 101.6, 100.0, 101.4)])
    r, _idx, reason = simulate_exit(1, 100, 99, 99.25, 101.5,
                                   o, h, l, c, 0)
    assert reason == "target"
    assert r == pytest.approx(1.5 - 0.24)


def test_gap_through_stop_fills_at_open():
    o, h, l, c = _bars([(100, 100.5, 99.8, 100.2),
                        (98.0, 98.5, 97.5, 98.2)])
    r, _idx, reason = simulate_exit(1, 100, 99, 99.25, 101.5,
                                   o, h, l, c, 0)
    assert reason == "stop"
    assert r == pytest.approx(-2.0 - 0.24)


def test_intrabar_target_beats_invalidation_close():
    # bar hits target intrabar, then closes through invalidation:
    # live TP fills during the bar; close is known only after.
    o, h, l, c = _bars([(100, 100.5, 99.8, 100.2),
                        (100.2, 101.6, 99.1, 99.1)])
    _r, _idx, reason = simulate_exit(1, 100, 99, 99.25, 101.5,
                                   o, h, l, c, 0)
    assert reason == "target"


def test_stop_wins_same_bar():
    o, h, l, c = _bars([(100, 100.5, 99.8, 100.2),
                        (100.2, 101.6, 98.9, 100.5)])
    r, _idx, reason = simulate_exit(1, 100, 99, 99.25, 101.5,
                                   o, h, l, c, 0)
    assert reason == "stop"
    assert r == pytest.approx(-1.0 - 0.24)


def test_short_gap_through_stop():
    o, h, l, c = _bars([(100, 100.2, 99.5, 99.8),
                        (102.0, 102.5, 101.5, 102.2)])
    r, _idx, reason = simulate_exit(-1, 100, 101, 100.75, 98.5,
                                   o, h, l, c, 0)
    assert reason == "stop"
    assert r == pytest.approx(-2.0 - 0.24)


def test_ladder_gap_and_spread():
    ladder = type("L", (), {"legs": [
        {"role": "tp1", "price": 101.0, "fraction": 0.5,
         "r_multiple": 1.0},
        {"role": "tp2", "price": 102.0, "fraction": 0.25,
         "r_multiple": 2.0}]})()
    o, h, l, c = _bars([(100, 100.5, 99.8, 100.2),
                        (98.0, 98.5, 97.5, 98.2)])
    r, _idx, reason = simulate_ladder_exit(
        1, 100, 99, 99.25, ladder, o, h, l, c, 0)
    assert reason == "stop"
    assert r == pytest.approx(-2.0 - 0.24)
