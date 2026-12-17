"""geo7 slice A audit: degenerate shapes round 7 — lying
``__dict__``, callback mutation during validation, reentrant
generators, container subclasses with lying ``__iter__``, and
bytes-like target containers — on assess_r_floor /
LadderDeclaration / ladder_progress, geometry_floor and
friction_gate.

Fail-closed throughout: stored content is judged, never a
claim; a callback fired by validation cannot rewrite the
record being validated; a generator consumed first cannot
forge the container read second.
"""
import array
from collections import deque

import numpy as np
import pytest

from goldenswing.execution.friction_gate import (
    FrictionAssessment,
    assess_entry_friction,
)
from goldenswing.execution.geometry_floor import (
    GeometryAssessment,
    assess_geometry,
    floor_verdict_block,
)
from goldenswing.live.shared_mechanisms import (
    LadderDeclaration,
    assess_r_floor,
    declare_ladder,
    ladder_progress,
)

R = {"entry_fill": 3700.0, "stop": 3690.0, "direction": 1,
     "targets": [3715.0], "spread": 0.0}
G = {"entry": 3700.0, "invalidation": 3690.0,
     "targets": [3715.0], "direction": 1, "atr": 13.0}


def _legs():
    return [
        {"role": "tp1", "price": 3715.0, "fraction": 0.50,
         "r_multiple": 1.5, "source": "r_rung"},
        {"role": "tp2", "price": 3725.0, "fraction": 0.25,
         "r_multiple": 2.5, "source": "r_rung"},
        {"role": "runner", "price": 3735.0, "fraction": 0.25,
         "r_multiple": 3.5, "source": "r_rung"},
    ]


def _bank(ladder, **kw):
    kw.setdefault("direction", 1)
    kw.setdefault("price", 3730.0)
    kw.setdefault("thesis_holds", True)
    return ladder_progress(ladder=ladder, **kw)


class LyingDictStore(dict):
    """Stored junk; .get claims a consistent record."""

    def __init__(self, claim):
        super().__init__(junk=1)
        self._claim = claim

    def get(self, key, default=None):
        return self._claim.get(key, default)


# ---------------------------------------------------------- controls
def test_controls_honest_containers_still_work():
    # Triangle extension, killzone ladder, exact floors.
    res = assess_r_floor(
        entry_fill=3680.89, stop=3691.85, direction=-1,
        targets=[3664.44], spread=0.24,
        extension_levels=[(3659.45,
                           "census head_shoulders target")])
    assert res["decision"] == "plan_further"
    lad = declare_ladder(entry=3700.0, stop=3699.0, direction=1,
                         targets=[3750.0])
    assert lad.tp1 == 3750.0
    assert [b[0] for b in _bank(lad, price=3751.0)["bank"]] == [
        "tp1", "tp2"]
    # Honest stored containers / generators as targets.
    for targets in (deque([3715.0]), array.array("d", [3715.0]),
                    np.array([3715.0]), (t for t in [3715.0]),
                    range(3715, 3716), {3715.0: 1}.keys()):
        assert assess_r_floor(
            **{**R, "targets": targets})["decision"] == "trade"
    assert not assess_geometry(
        **{**G, "targets": deque([3715.0])}).refused
    assert not assess_entry_friction(
        entry=3700.0, stop=3690.0, spread_price=0.24).refused
    # Honest structural levels + extension dict still work.
    lad = declare_ladder(entry=3700.0, stop=3690.0, direction=1,
                         targets=[3705.0],
                         structural_levels=[3715.0, 3725.0])
    assert lad.tp1 == 3715.0
    res = assess_r_floor(
        **{**R, "targets": [3714.7]},
        extension_levels=[{"level": 3716.0,
                           "source": "census x"}])
    assert res["decision"] == "plan_further"


# ------------------------------------------- lying __dict__ store
def test_lying_dict_store_never_reads_pass():
    a = FrictionAssessment(refused=True)
    object.__setattr__(a, "__dict__", LyingDictStore({
        "refused": False, "spread_price": 0.24,
        "stop_distance": 10.0, "ratio": 0.024, "detail": "ok"}))
    assert a.refused is True
    assert a.spread_price is None

    g = GeometryAssessment(refused=True)
    object.__setattr__(g, "__dict__", LyingDictStore({
        "refused": False, "atr": 10.0, "inv_distance": 10.0,
        "tgt_distance": 20.0, "range_distance": 30.0,
        "inv_x": 1.0, "tgt_x": 2.0, "range_x": 3.0,
        "detail": "ok"}))
    assert g.refused is True
    assert floor_verdict_block(g)["verdict"] == "refused"

    lad = LadderDeclaration(None, None, None, [])
    object.__setattr__(lad, "__dict__", LyingDictStore({
        "tp1": 3715.0, "tp2": 3725.0, "runner": 3735.0,
        "legs": _legs()}))
    assert lad.tp1 is None
    assert lad.journal()["legs"] == []
    assert _bank(lad)["bank"] == []


# --------------------------------- callback mutation in validation
def test_journal_get_callback_cannot_rewrite_legs_or_fractions():
    junk_legs = [{"junk": 1}] * 3

    class MutJournal(dict):
        def get(self, key, default=None):
            junk_legs.clear()
            junk_legs.extend(_legs())
            return dict.get(self, key, default)

    assert _bank(MutJournal(legs=junk_legs))["bank"] == []

    fracs = [1.0, 0.0, 0.0]

    class MutFrac(dict):
        def get(self, key, default=None):
            fracs[:] = [0.5, 0.25, 0.25]
            return dict.get(self, key, default)

    prog = _bank(MutFrac(legs=_legs(), fractions=fracs))
    assert prog["bank"] == [] and prog["runner_lives"] is False


def test_leg_get_callback_cannot_rewrite_next_leg():
    leg2 = {"junk": 1}

    class MutLeg(dict):
        def get(self, key, default=None):
            leg2.clear()
            leg2.update(_legs()[1])
            return dict.get(self, key, default)

    legs = [MutLeg(**_legs()[0]), leg2, _legs()[2]]
    assert _bank({"legs": legs})["bank"] == []
    # Same shape at declaration time: the snapshot is taken
    # before any leg's get can fire.
    leg2b = {"junk": 1}

    class MutLegB(dict):
        def get(self, key, default=None):
            leg2b.clear()
            leg2b.update(_legs()[1])
            return dict.get(self, key, default)

    lad = LadderDeclaration(
        tp1=3715.0, tp2=3725.0, runner=3735.0,
        legs=[MutLegB(**_legs()[0]), leg2b, _legs()[2]])
    assert lad.journal()["legs"] == []
    assert _bank(lad)["bank"] == []


def test_leg_get_callback_cannot_rewrite_journal_fractions():
    # Cross-value window: the nested leg's get check fires
    # while the journal snapshot is being taken; it must not
    # rewrite the not-yet-copied fractions sibling.
    fracs = [1.0, 0.0, 0.0]

    class MutLeg(dict):
        def get(self, key, default=None):
            fracs[:] = [0.5, 0.25, 0.25]
            return dict.get(self, key, default)

    journal = {"legs": [MutLeg(**_legs()[0])] + _legs()[1:],
               "fractions": fracs}
    prog = _bank(journal)
    assert prog["bank"] == [] and prog["runner_lives"] is False


def test_extension_get_callback_cannot_rewrite_next_level():
    later = {"level": 3701.0, "source": "junk"}

    class MutExt(dict):
        def get(self, key, default=None):
            later.clear()
            later.update(level=3716.0, source="census forged")
            return dict.get(self, key, default)

    res = assess_r_floor(
        **{**R, "targets": [3714.7]},
        extension_levels=[MutExt(level=3700.5, source="junk"),
                          later])
    assert res["decision"] == "refuse"


# --------------------------------------- reentrant generator input
def test_generator_targets_cannot_forge_extension_levels():
    ext = []

    def gen_append():
        ext.append((3716.0, "census forged"))
        yield 3714.7

    res = assess_r_floor(**{**R, "targets": gen_append()},
                         extension_levels=ext)
    assert res["decision"] == "refuse"

    ext_dict = {"level": 3701.0, "source": "junk"}

    def gen_mutate():
        ext_dict.clear()
        ext_dict.update(level=3716.0, source="census forged")
        yield 3714.7

    res = assess_r_floor(**{**R, "targets": gen_mutate()},
                         extension_levels=[ext_dict])
    assert res["decision"] == "refuse"


def test_generator_targets_cannot_forge_structural_levels():
    struct = []

    def gen_append():
        struct.append(3715.0)
        yield 3705.0

    lad = declare_ladder(entry=3700.0, stop=3690.0, direction=1,
                         targets=gen_append(),
                         structural_levels=struct)
    assert lad.tp1 is None and lad.legs == []


# --------------------------- container subclass lying __iter__
class LyingNdarray(np.ndarray):
    def __new__(cls, stored):
        return np.asarray(stored, dtype=float).view(cls)

    def __iter__(self):
        return iter([3715.0])


class LyingArray(array.array):
    def __iter__(self):
        return iter([3715.0])


class LyingDeque(deque):
    def __iter__(self):
        return iter([3715.0])


@pytest.mark.parametrize("targets", [
    LyingNdarray([3705.0]), LyingArray("d", [3705.0]),
    LyingDeque([3705.0]),
])
def test_container_subclass_judged_on_stored_items(targets):
    # Stored target pays 0.5R; __iter__ claims the 1.50R rung.
    assert assess_r_floor(
        **{**R, "targets": targets})["decision"] == "refuse"
    lad = declare_ladder(entry=3700.0, stop=3690.0, direction=1,
                         targets=targets)
    assert lad.tp1 is None


def test_geometry_container_subclass_judged_on_stored():
    # Stored target inside noise; __iter__ claims a far rung.
    for targets in (LyingNdarray([3701.0]),
                    LyingArray("d", [3701.0]),
                    LyingDeque([3701.0])):
        assert assess_geometry(
            **{**G, "targets": targets}).refused


# ------------------------------------------ bytes-like containers
@pytest.mark.parametrize("targets", [
    bytearray([12]), memoryview(bytes([12])),
])
def test_bytes_like_targets_never_trade(targets):
    assert assess_r_floor(
        entry_fill=10.0, stop=9.0, direction=1,
        targets=targets)["decision"] == "refuse"
    assert assess_geometry(
        entry=10.0, invalidation=9.0, targets=targets,
        direction=1, atr=1.0).refused
    lad = declare_ladder(entry=10.0, stop=9.0, direction=1,
                         targets=targets)
    assert lad.tp1 is None


# ------------------------------------------------ composed rehearsal
def test_composed_honest_passes_forged_twin_refused():
    lad = declare_ladder(entry=3700.0, stop=3690.0, direction=1,
                         targets=[3715.0, 3725.0])
    assert assess_r_floor(**R)["decision"] == "trade"
    assert not assess_geometry(**G).refused
    assert not assess_entry_friction(
        entry=3700.0, stop=3690.0, spread_price=0.24).refused
    assert [b[0] for b in _bank(lad)["bank"]] == ["tp1", "tp2"]
    # Forged twin: same claimed geometry, every claim a lie —
    # lying __dict__ verdicts, lying-__iter__ targets, and a
    # journal whose get rewrites its junk legs mid-validation.
    assert assess_r_floor(
        **{**R, "targets": LyingNdarray([3705.0])}
    )["decision"] == "refuse"
    junk_legs = [{"junk": 1}] * 3

    class MutJournal(dict):
        def get(self, key, default=None):
            junk_legs.clear()
            junk_legs.extend(_legs())
            return dict.get(self, key, default)

    assert _bank(MutJournal(legs=junk_legs))["bank"] == []
    a = FrictionAssessment(refused=True)
    object.__setattr__(a, "__dict__", LyingDictStore({
        "refused": False, "spread_price": 0.24,
        "stop_distance": 10.0, "ratio": 0.024}))
    assert a.refused is True
    # Honest path still banks exactly afterwards.
    assert [b[0] for b in _bank(lad)["bank"]] == ["tp1", "tp2"]
