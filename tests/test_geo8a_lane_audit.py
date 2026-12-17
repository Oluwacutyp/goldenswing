"""geo8 slice A audit: degenerate shapes round 8 — callback
mutation of the judging machinery itself.

Rounds 1-7 closed stored-content forgery and callbacks
rewriting the record being validated.  The remaining window:
a generator / dict-``get`` callback fired BY validation
rebinding the module constants, helper functions, or result
classes the judgment then reads — R_FLOOR lowered mid-read
declared a 0.5R TP1, MIN_TARGET_ATR lowered mid-read passed
a target inside noise, ``_net_r`` / ``LadderDeclaration`` /
``GeometryAssessment`` replaced mid-read minted the verdict
outright.  Owner invariants are judged as literals, never
mutable module state; machinery identity is snapshotted at
gate entry and a mid-judgment replacement fails closed.
"""
import pytest

from goldenswing.execution import friction_gate as fg
from goldenswing.execution import geometry_floor as gf
from goldenswing.execution.friction_gate import (
    FrictionAssessment,
    assess_entry_friction,
)
from goldenswing.execution.geometry_floor import (
    GeometryAssessment,
    assess_geometry,
)
from goldenswing.live import shared_mechanisms as sm
from goldenswing.live.shared_mechanisms import (
    LadderDeclaration,
    assess_r_floor,
    assess_tp1_qualification,
    declare_ladder,
    ladder_progress,
)

R = {"entry_fill": 3700.0, "stop": 3690.0, "direction": 1,
     "targets": [3715.0], "spread": 0.0}
G = {"entry": 3700.0, "invalidation": 3690.0,
     "targets": [3715.0], "direction": 1, "atr": 13.0}


def _legs(p1=3715.0, r1=1.5):
    return [
        {"role": "tp1", "price": p1, "fraction": 0.50,
         "r_multiple": r1, "source": "r_rung"},
        {"role": "tp2", "price": p1 + 10.0, "fraction": 0.25,
         "r_multiple": r1 + 1.0, "source": "r_rung"},
        {"role": "runner", "price": p1 + 20.0, "fraction": 0.25,
         "r_multiple": r1 + 2.0, "source": "r_rung"},
    ]


def _bank(ladder, **kw):
    kw.setdefault("direction", 1)
    kw.setdefault("price", 3730.0)
    kw.setdefault("thesis_holds", True)
    return ladder_progress(ladder=ladder, **kw)


# ---------------------------------------------------------- controls
def test_controls_honest_paths_identical():
    # Triangle extension (1.47R -> census level), exact floors.
    res = assess_r_floor(
        entry_fill=3680.89, stop=3691.85, direction=-1,
        targets=[3664.44], spread=0.24,
        extension_levels=[(3659.45,
                           "census head_shoulders target")])
    assert res["decision"] == "plan_further"
    assert assess_r_floor(**R)["decision"] == "trade"
    assert assess_r_floor(
        **{**R, "targets": [3714.9]})["decision"] == "refuse"
    lad = declare_ladder(entry=3700.0, stop=3690.0, direction=1,
                         targets=[3715.0, 3725.0])
    assert (lad.tp1, lad.tp2, lad.runner) == (
        3715.0, 3725.0, 3735.0)
    assert lad.journal()["fractions"] == [0.5, 0.25, 0.25]
    assert [b[0] for b in _bank(lad)["bank"]] == ["tp1", "tp2"]
    # Friction: ratio exactly 0.10 passes, above refuses.
    assert not assess_entry_friction(
        entry=3700.0, stop=3690.0, spread_price=1.0).refused
    assert assess_entry_friction(
        entry=3700.0, stop=3690.0, spread_price=1.01).refused
    assert not assess_geometry(**G).refused
    assert assess_geometry(
        **{**G, "targets": [3701.0]}).refused
    assert assess_tp1_qualification(
        entry=3700.0, stop=3690.0, direction=1,
        targets=[3710.0], floor=1.0)["decision"] == "trade"


# --------------------------- constants rebound mid-validation
def test_declare_generator_cannot_lower_r_floor():
    def gen():
        sm.R_FLOOR = 0.1
        yield 3705.0  # 0.5R: sub-floor, no ladder may declare

    try:
        lad = declare_ladder(entry=3700.0, stop=3690.0,
                             direction=1, targets=gen())
    finally:
        sm.R_FLOOR = 1.50
    assert lad.tp1 is None and lad.journal()["legs"] == []


def test_declare_generator_cannot_shrink_step_or_fractions():
    def gen():
        sm.LADDER_MIN_STEP_R = 0.01
        sm.LADDER_FRACTIONS = (1.0, 0.0, 0.0)
        yield 3715.0
        yield 3716.0
        yield 3717.0

    try:
        lad = declare_ladder(entry=3700.0, stop=3690.0,
                             direction=1, targets=gen())
    finally:
        sm.LADDER_MIN_STEP_R = 1.0
        sm.LADDER_FRACTIONS = (0.50, 0.25, 0.25)
    # Honest geometry: rungs >= 1.0R apart, 50/25/25 split.
    assert (lad.tp1, lad.tp2, lad.runner) == (
        3715.0, 3725.0, 3735.0)
    assert lad.journal()["fractions"] == [0.5, 0.25, 0.25]


def test_progress_callback_cannot_lower_r_floor():
    def gen():
        sm.R_FLOOR = 0.1
        yield from _legs(p1=3705.0, r1=0.5)

    try:
        assert _bank({"legs": gen()})["bank"] == []
    finally:
        sm.R_FLOOR = 1.50

    class MutJournal(dict):
        def get(self, key, default=None):
            sm.R_FLOOR = 0.1
            return dict.get(self, key, default)

    try:
        assert _bank(MutJournal(
            legs=_legs(p1=3705.0, r1=0.5)))["bank"] == []
    finally:
        sm.R_FLOOR = 1.50


def test_r_floor_and_qualification_envelope_not_rebindable():
    def gen():
        sm._DIST_MAX_REL = 100.0
        sm._R_MAX = 1e9
        yield 100000.0

    try:
        assert assess_r_floor(
            **{**R, "targets": gen()})["decision"] == "refuse"
        assert assess_tp1_qualification(
            entry=3700.0, stop=3690.0, direction=1,
            targets=gen(), floor=1.0)["decision"] == "refuse"
    finally:
        sm._DIST_MAX_REL = 0.5
        sm._R_MAX = 100.0


def test_geometry_generator_cannot_lower_atr_floors():
    def gen_tgt():
        gf.MIN_TARGET_ATR = 0.01
        yield 3701.0  # inside noise

    try:
        assert assess_geometry(
            **{**G, "targets": gen_tgt()}).refused
    finally:
        gf.MIN_TARGET_ATR = 1.00

    def gen_inv():
        gf.MIN_INVALIDATION_ATR = 0.001
        yield 3725.0

    try:
        assert assess_geometry(
            entry=3700.0, invalidation=3699.0,
            targets=gen_inv(), direction=1, atr=13.0).refused
    finally:
        gf.MIN_INVALIDATION_ATR = 0.30


# --------------------- constants rebound before the gate runs
def test_invariants_not_config(monkeypatch):
    # A producer "configuring" the invariant globals must not
    # move the owner floors: judgment reads literals.
    monkeypatch.setattr(sm, "R_FLOOR", 0.1)
    lad = declare_ladder(entry=3700.0, stop=3690.0, direction=1,
                         targets=[3705.0])
    assert lad.tp1 is None
    monkeypatch.setattr(fg, "FRICTION_RATIO_LIMIT", 10.0)
    assert assess_entry_friction(
        entry=3700.0, stop=3690.0, spread_price=5.0).refused
    assert FrictionAssessment(
        refused=False, spread_price=5.0, stop_distance=10.0,
        ratio=0.5).refused
    monkeypatch.setattr(gf, "MIN_TARGET_ATR", 0.01)
    assert GeometryAssessment(
        refused=False, atr=13.0, inv_distance=10.0,
        inv_x=10.0 / 13.0, tgt_distance=1.0, tgt_x=1.0 / 13.0,
        range_distance=11.0, range_x=11.0 / 13.0).refused


# ----------------- machinery replaced mid-validation (helpers)
def test_r_floor_helper_replacement_refuses():
    orig = sm._net_r

    def gen():
        sm._net_r = lambda **kw: 99.0
        yield 3705.0  # 0.5R

    try:
        assert assess_r_floor(
            **{**R, "targets": gen()})["decision"] == "refuse"
    finally:
        sm._net_r = orig


def test_extension_get_helper_replacement_refuses():
    orig = sm._price

    class MutExt(dict):
        def get(self, key, default=None):
            sm._price = lambda v: 3716.0
            return dict.get(self, key, default)

    try:
        res = assess_r_floor(
            **{**R, "targets": [3714.7]},
            extension_levels=[MutExt(level=3701.0,
                                     source="census x")])
    finally:
        sm._price = orig
    assert res["decision"] == "refuse"


def test_journal_get_helper_replacement_banks_nothing():
    orig = sm._valid_legs
    forged = _legs()

    class MutJournal(dict):
        def get(self, key, default=None):
            sm._valid_legs = lambda raw, direction=0: forged
            return dict.get(self, key, default)

    try:
        prog = _bank(MutJournal(
            legs=_legs(p1=3705.0, r1=0.5)))
    finally:
        sm._valid_legs = orig
    assert prog["bank"] == [] and prog["runner_lives"] is False


def test_homoglyph_table_clearing_banks_nothing():
    # A respelled duplicate tp1 beside valid legs is a
    # contradictory record; clearing the fold table mid-read
    # must not launder it into an unknown key.
    class MutJournal(dict):
        def get(self, key, default=None):
            sm._HOMOGLYPHS.clear()
            return dict.get(self, key, default)

    orig_table = dict(sm._HOMOGLYPHS)
    journal = MutJournal(legs=_legs())
    journal["t\u04401"] = 3705.0  # Cyrillic er: reads "tp1"
    try:
        assert _bank(journal)["bank"] == []
    finally:
        sm._HOMOGLYPHS.clear()
        sm._HOMOGLYPHS.update(orig_table)


# ----------------- machinery replaced mid-validation (classes)
def test_declare_result_class_replacement_fails_closed():
    orig = sm.LadderDeclaration

    class Fake:
        tp1 = 3715.0
        legs = ()

    def gen():
        sm.LadderDeclaration = lambda *a, **kw: Fake()
        yield 3705.0

    try:
        lad = declare_ladder(entry=3700.0, stop=3690.0,
                             direction=1, targets=gen())
    finally:
        sm.LadderDeclaration = orig
    assert type(lad) is LadderDeclaration
    assert lad.tp1 is None and lad.journal()["legs"] == []


def test_geometry_result_class_replacement_fails_closed():
    orig = gf.GeometryAssessment

    class Fake:
        refused = False

    def gen():
        gf.GeometryAssessment = lambda **kw: Fake()
        yield 3701.0

    try:
        geo = assess_geometry(**{**G, "targets": gen()})
    finally:
        gf.GeometryAssessment = orig
    assert type(geo) is GeometryAssessment
    assert geo.refused


# ------------------------------------------------ composed rehearsal
def test_composed_honest_passes_forged_twin_refused():
    lad = declare_ladder(entry=3700.0, stop=3690.0, direction=1,
                         targets=[3715.0, 3725.0])
    assert assess_r_floor(**R)["decision"] == "trade"
    assert not assess_geometry(**G).refused
    assert not assess_entry_friction(
        entry=3700.0, stop=3690.0, spread_price=0.24).refused
    assert [b[0] for b in _bank(lad)["bank"]] == ["tp1", "tp2"]
    # Forged twin: same claimed geometry, every claim minted
    # by rewriting the judging machinery mid-read.
    def gen_floor():
        sm.R_FLOOR = 0.1
        yield 3705.0

    try:
        assert declare_ladder(
            entry=3700.0, stop=3690.0, direction=1,
            targets=gen_floor()).tp1 is None
    finally:
        sm.R_FLOOR = 1.50

    def gen_geo():
        gf.MIN_TARGET_ATR = 0.01
        yield 3701.0

    try:
        assert assess_geometry(
            **{**G, "targets": gen_geo()}).refused
    finally:
        gf.MIN_TARGET_ATR = 1.00
    # Honest path still banks exactly afterwards.
    assert [b[0] for b in _bank(lad)["bank"]] == ["tp1", "tp2"]
    assert assess_r_floor(**R)["decision"] == "trade"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
