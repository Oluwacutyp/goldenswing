import numpy as np

from goldenswing.playbooks.fib_extension import (
    excursions,
    extension_target,
    impulse_leg,
    simulate_ladder,
    structural_target,
    variant_stats,
)
from goldenswing.playbooks.owner_method import Trigger


def long_trigger():
    # A=100 -> B=110 leg 10; lvl618=103.82, lvl236=107.64
    return Trigger("fib", 0, 1, 108.0, 103.0, 110.0, (103.82, 107.64))


def test_impulse_leg_and_extensions_long_short():
    t = long_trigger()
    assert abs(impulse_leg(t) - 10.0) < 1e-9
    assert abs(extension_target(t, 1.272) - 112.72) < 1e-9
    assert abs(extension_target(t, 1.618) - 116.18) < 1e-9
    s = Trigger("fib", 0, -1, 92.0, 97.0, 90.0, (96.18, 92.36))
    assert abs(impulse_leg(s) - 10.0) < 1e-9
    assert abs(extension_target(s, 1.618) - 83.82) < 1e-9


def test_structural_nearest_beyond_confirmed_only():
    t = Trigger("fib", 300, 1, 108.0, 103.0, 110.0, (103.82, 107.64))
    sw = [(50, 130.0, 1),          # outside 200-bar lookback
          (150, 115.0, 1),         # candidate
          (200, 112.0, 1),         # nearest beyond B
          (299, 111.0, 1),         # unconfirmed (299+2 > 300)
          (200, 90.0, -1)]         # wrong kind
    assert structural_target(t, sw) == 112.0
    assert structural_target(t, [(200, 109.0, 1)]) is None


def test_ladder_partial_then_stop_and_both_targets():
    t = long_trigger()  # entry 108 stop 103 risk 5, t1 110 (0.4R)
    h = np.array([108.0, 111.0, 109.0])
    lo = np.array([108.0, 107.0, 102.0])
    c = np.array([108.0, 110.5, 103.0])
    out = simulate_ladder(h, lo, c, t, 116.18, spread=0.0)
    assert out["why"] == "partial_stop"
    assert abs(out["r"] - (0.5 * 0.4 - 0.5)) < 1e-9
    h2 = np.array([108.0, 117.0])
    lo2 = np.array([108.0, 107.0])
    c2 = np.array([108.0, 116.5])
    out2 = simulate_ladder(h2, lo2, c2, t, 116.18, spread=0.0)
    assert out2["why"] == "both_targets"
    assert abs(out2["r"] - (0.5 * 0.4 + 0.5 * 1.636)) < 1e-9


def test_ladder_stop_first_same_bar_as_target():
    t = long_trigger()
    h = np.array([108.0, 120.0])
    lo = np.array([108.0, 100.0])
    c = np.array([108.0, 115.0])
    out = simulate_ladder(h, lo, c, t, 116.18, spread=0.24)
    assert out["why"] == "stop"
    assert abs(out["r"] - (-1.0 - 0.24 / 5)) < 1e-9


def test_excursions_and_stats():
    t = long_trigger()
    mae, mfe = excursions(np.array([108.0, 112.0, 109.0]),
                          np.array([108.0, 106.0, 107.0]), t, 2)
    assert abs(mfe - 0.8) < 1e-9 and abs(mae - 0.4) < 1e-9
    rows = [{"r": r, "tgt_r": 0.4, "mae_r": 0.3, "mfe_r": 0.5,
             "session": "asia", "why": "target"}
            for r in (0.4, -1.0, 0.4, -1.0)]
    st = variant_stats(rows)
    assert st["n"] == 4 and st["win"] == 0.5 and st["pf"] == 0.4
    assert st["h1"]["exp"] == -0.3 and st["sessions"]["asia"]["n"] == 4
