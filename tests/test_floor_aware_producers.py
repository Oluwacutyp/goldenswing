"""Floor-aware producer selection (2026-12-12).

Geometry floor (execution/geometry_floor.py) is measured and
untouched: invalidation >= 0.50x ATR, target >= 1.00x ATR.
killzone_open's retest rule caps its invalidation within
0.5 ATR of the entry edge (18/198 passed the floor on the
real export) and inversion's invalidation is the FVG width
(median 0.33x ATR; 199/624 passed).  Both producers now
select the nearest structural level behind the entry in
[0.50, 1.50]x ATR at production, or abstain — measured in
scripts/floor_repair_replay.py (killzone +0.395R n=189 PF
1.84, inversion +0.177R n=529 PF 1.30, both above their old
floor-passing subsets, halves positive).
"""
import numpy as np

from goldenswing.execution.geometry_floor import assess_geometry
from goldenswing.playbooks.common import floor_aware_invalidation
from goldenswing.playbooks.inversion import _Engine as InversionEngine
from goldenswing.playbooks.killzone_open import _Engine as KillzoneEngine


def _arrays(n=60, high=105.0, low=96.0, close=102.0, open_=101.0):
    return (np.full(n, open_), np.full(n, high),
            np.full(n, low), np.full(n, close))


def test_helper_selects_nearest_qualifying_swing():
    _o, h, l, _c = _arrays()
    l[20] = 92.0   # swing low, 0.80x ATR behind entry 100 (atr 10)
    l[40] = 97.0   # swing low, 0.30x ATR — inside the floor
    got = floor_aware_invalidation(h, l, 100.0, 1, 10.0, 50)
    assert got == 92.0


def test_helper_cap_and_extra_levels():
    _o, h, l, _c = _arrays()
    l[20] = 92.0
    # atr 5: swing is 1.60x ATR away — beyond the 1.50 cap.
    assert floor_aware_invalidation(h, l, 100.0, 1, 5.0, 50) is None
    # A playbook-structural extra level inside the band wins.
    got = floor_aware_invalidation(
        h, l, 100.0, 1, 5.0, 50, extra_levels=(96.5,))
    assert got == 96.5


def test_helper_abstains_without_qualifying_level():
    _o, h, l, _c = _arrays()
    assert floor_aware_invalidation(h, l, 100.0, 1, 10.0, 50) is None
    assert floor_aware_invalidation(h, l, 100.0, 1, 0.0, 50) is None


def _killzone_arm(pullback=99.0, pre_low=80.0):
    return {"session": "london", "pre_low": pre_low,
            "pre_high": 100.0,
            "breakout": {"direction": 1, "edge": 100.0, "idx": 45},
            "pullback": pullback}


def test_killzone_setup_repairs_to_structural_level():
    o, h, l, c = _arrays()
    l[20] = 92.0
    setup = KillzoneEngine._setup(
        _killzone_arm(), 10.0, 50, o, h, l, c)
    assert setup is not None
    assert setup["entry"] == 100.0
    assert setup["invalidation"] == 92.0
    assert setup["floor_repair"]["invalidation_orig"] == 99.0
    geo = assess_geometry(
        entry=setup["entry"], invalidation=setup["invalidation"],
        targets=[setup["target"]], direction=1, atr=10.0)
    assert not geo.refused


def test_killzone_setup_abstains_without_structural_level():
    o, h, l, c = _arrays()
    setup = KillzoneEngine._setup(
        _killzone_arm(pre_low=98.0), 10.0, 50, o, h, l, c)
    assert setup is None


def test_killzone_setup_untouched_when_floor_already_clears():
    o, h, l, c = _arrays()
    setup = KillzoneEngine._setup(
        _killzone_arm(pullback=94.0), 10.0, 50, o, h, l, c)
    assert setup is not None
    assert setup["invalidation"] == 94.0
    assert setup["floor_repair"] is None


def _inversion_rec():
    return {"top": 101.0, "bottom": 100.0, "direction": 1,
            "formed_idx": 10, "inversion_idx": 45}


def test_inversion_setup_repairs_to_structural_swing():
    # ATR on the entry's scale (battery78): atr 10 on
    # entry 100 is 10% of price and the producer refuses
    # it as foreign geometry (pinned below); atr 4 keeps
    # the same 0.80x-ATR structural swing shape.
    _o, h, l, _c = _arrays(high=103.0, low=95.0)
    h[20] = 103.2  # swing high 0.80x ATR behind short entry 100
    setup = InversionEngine._setup(
        _inversion_rec(), 4.0, 50, -1, h, l)
    assert setup is not None
    assert setup["entry"] == 100.0
    assert setup["invalidation"] == 103.2
    assert setup["floor_repair"]["invalidation_orig"] == 101.0
    geo = assess_geometry(
        entry=setup["entry"], invalidation=setup["invalidation"],
        targets=[setup["target"]], direction=-1, atr=4.0)
    assert not geo.refused
    assert InversionEngine._setup(
        _inversion_rec(), 10.0, 50, -1, h, l) is None


def test_inversion_setup_abstains_without_structural_swing():
    _o, h, l, _c = _arrays(high=103.0, low=95.0)
    setup = InversionEngine._setup(
        _inversion_rec(), 4.0, 50, -1, h, l)
    assert setup is None
