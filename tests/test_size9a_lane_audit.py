"""Size9a lane audit: NEW degenerate shapes past rounds 4-8.

Headlines: fake-numpy module spoof (item() callback minting risk /
appending Kelly wins mid-judgment); aliased row objects and
Decimal/Fraction/float-subclass/junk alert_id dress duplicating one
trade into the Kelly cap; leet/encoded/homoglyph verdict twins and
result synonyms evading contradiction checks; RiskPool identity
drift vs the tick book (leet / i-l / whitespace folds exec9c added
there, pool never followed), separator-only ids aliasing the empty
leg, #dup respellings; spec-getter reentrancy removing a booked leg
or inflating the budget during authorize pricing; A,A,B,B flipping
spec/constraints fields passing the per-field double-read;
quantize_down rounding UP past raw at >28-digit boundaries;
forged SizingResult ok with zero realized risk / past-money risk,
lying estimated_stop_exposure; __new__ pool crashing reads.
Honest Exness controls still size (0.01 lot = 1oz, $1 move = $1 at
0.01 lot; min lot trades rather than abandoning).
"""
from __future__ import annotations

from decimal import Decimal as Dec
from fractions import Fraction
from types import SimpleNamespace

import pytest

from goldenswing.live.sizing import (
    D,
    RiskPool,
    SizingResult,
    VolumeConstraints,
    kelly_fraction,
    quantize_down,
    size_for_risk,
)

# Exness XAUUSD: tick 0.01, 1 lot = 100oz -> tick_value $1/lot;
# at 0.01 lot a $1 move is $1 PnL, a $10 stop risks $10.
SPEC = SimpleNamespace(tick_size=0.01, tick_value=1.0,
                       volume_min=0.01, volume_max=50.0,
                       volume_step=0.01)


class _FakeNumpyScalar:
    """Module-spoofed numpy scalar: item() is a user callback."""
    __module__ = "numpy"

    def __init__(self, value, callback=None):
        self._value = value
        self._callback = callback

    def item(self):
        if self._callback is not None:
            self._callback()
        return self._value


# ------------------------------------------------------- honest control
def test_honest_exness_controls_still_size():
    r = size_for_risk(20, 10, SPEC)
    assert r.ok and r.lots == Dec("0.02") and not r.min_override
    assert r.realized_risk == Dec("20.0")  # 0.02 lot, $10 stop
    # Min lot trades rather than abandoning (owner ruling).
    r = size_for_risk(Dec("0.50"), 10, SPEC)
    assert r.ok and r.lots == Dec("0.01") and r.min_override
    assert r.realized_risk == Dec("10.0")
    # Kelly honest population: 10W/10L at 2R/-1R, quarter-Kelly.
    rows = ([{"r_net": 2.0, "alert_id": f"w{i}"} for i in range(10)]
            + [{"r_net": -1.0, "alert_id": f"l{i}"}
               for i in range(10)])
    ev = kelly_fraction(rows, cap=0.02)
    assert ev["n"] == 20 and ev["skipped"] == 0
    assert ev["fraction"] == pytest.approx(0.02)  # capped, never past
    pool = RiskPool(100)
    assert pool.authorize("a", Dec("0.05"), 2000, 1990, 1, SPEC)
    assert pool.consumption() == Dec("50.0")
    assert pool.headroom() == Dec("50.0")


def test_real_numpy_scalars_still_read():
    np = pytest.importorskip("numpy")
    assert D(np.float64(20.0)) == Dec("20.0")
    assert D(np.int64(7)) == Dec(7)
    r = size_for_risk(np.float64(20.0), np.float64(10.0), SPEC)
    assert r.ok and r.lots == Dec("0.02")
    with pytest.raises(ValueError):
        D(np.bool_(True))


# --------------------------------------------------------- fake numpy
def test_fake_numpy_spoof_refused_everywhere():
    fake = _FakeNumpyScalar(50000.0)
    fake.__class__.__name__ = "float64"
    with pytest.raises(ValueError):
        D(fake)
    r = size_for_risk(fake, 10, SPEC)
    assert not r.ok and r.lots is None
    pool = RiskPool(fake)
    assert pool.budget == 0 and pool.headroom() == 0


def test_fake_numpy_callback_cannot_mint_kelly_or_pool_refund():
    rows: list = []

    def append_wins():
        rows.extend({"r_net": 2.0} for _ in range(20))

    ev = kelly_fraction(rows, cap=_FakeNumpyScalar(0.02, append_wins))
    assert ev["source"] == "cold_start" and ev["n"] == 0
    assert rows == []  # callback never ran
    pool = RiskPool(100)
    assert pool.authorize("a", Dec("0.1"), 2000, 1990, 1, SPEC)
    with pytest.raises(ValueError):
        pool.move_stop(
            "a", _FakeNumpyScalar(2000.0, lambda: pool.remove("a")))
    assert pool.layer_ids() == ["a"]
    assert pool.consumption() == Dec("100.0")


# ------------------------------------------------------------- Kelly
def test_kelly_aliased_row_object_is_one_trade():
    row = {"r_net": 2.0}
    ev = kelly_fraction([row] * 20, cap=0.02)
    assert ev["source"] == "cold_start" and ev["n"] == 1
    assert ev["skipped"] == 19
    # Distinct dicts with identical values are distinct trades.
    ev2 = kelly_fraction([{"r_net": 2.0, "alert_id": i}
                          for i in range(20)], cap=0.02)
    assert ev2["n"] == 20 and ev2["fraction"] == pytest.approx(0.02)


def test_kelly_alert_id_type_dress_dedupes():
    class FloatSub(float):
        pass

    for aid in (Dec(7), Fraction(7), FloatSub(7), Dec("7.0")):
        rows = [{"r_net": 2.0, "alert_id": aid} for _ in range(20)]
        ev = kelly_fraction(rows, cap=0.02)
        assert ev["n"] == 1 and ev["source"] == "cold_start", aid
    # Cross-dress duplicates of one id are one trade.
    rows = ([{"r_net": 2.0, "alert_id": 7} for _ in range(10)]
            + [{"r_net": 2.0, "alert_id": Dec(7)} for _ in range(10)])
    assert kelly_fraction(rows, cap=0.02)["n"] == 1
    # Junk / overlong / separator-only identity is absent evidence.
    for aid in ([7], True, "x" * 600, "---"):
        rows = [{"r_net": 2.0, "alert_id": aid} for _ in range(20)]
        ev = kelly_fraction(rows, cap=0.02)
        assert ev["n"] == 0 and ev["skipped"] == 20, aid


def test_kelly_leet_encoded_homoglyph_twins_skipped():
    twins = ("r_n3t", "w1n", "r%5fnet", "cl9uZXQ=", "725f6e6574",
             "e_arg", "w\u03b9n", "pnl_m0ney")
    for twin in twins:
        rows = ([{"r_net": 2.0, twin: -1.0} for _ in range(10)]
                + [{"r_net": -1.0} for _ in range(10)])
        ev = kelly_fraction(rows, cap=0.02)
        assert ev["skipped"] == 10 and ev["n"] == 10, twin
    # "alert1d" is the identity field in leet dress (size12b
    # value-judged fields): distinct ids are distinct trades,
    # one replayed id dedupes to a single trade.
    rows = ([{"r_net": 2.0, "alert1d": i} for i in range(10)]
            + [{"r_net": -1.0, "alert1d": 100 + i}
               for i in range(10)])
    ev = kelly_fraction(rows, cap=0.02)
    assert ev["skipped"] == 0 and ev["n"] == 20
    rows = ([{"r_net": 2.0, "alert1d": -1.0} for _ in range(10)]
            + [{"r_net": -1.0} for _ in range(10)])
    ev = kelly_fraction(rows, cap=0.02)
    assert ev["skipped"] == 9 and ev["n"] == 11


def test_kelly_result_synonym_contradiction_skipped():
    for res in ("l0ss", "loser", "sl", "stop_loss"):
        rows = [{"r_net": 2.0, "result": res} for _ in range(20)]
        ev = kelly_fraction(rows, cap=0.02)
        assert ev["skipped"] == 20, res
    for res in ("w1n", "winner", "profit", "tp"):
        rows = [{"r_net": -1.0, "result": res} for _ in range(20)]
        ev = kelly_fraction(rows, cap=0.02)
        assert ev["skipped"] == 20, res
    # Agreeing synonym is honest evidence.
    rows = ([{"r_net": 2.0, "result": "winner", "alert_id": i}
             for i in range(10)]
            + [{"r_net": -1.0, "result": "loser", "alert_id": 100 + i}
               for i in range(10)])
    ev = kelly_fraction(rows, cap=0.02)
    assert ev["n"] == 20 and ev["skipped"] == 0


# ------------------------------------------- flipping spec / cons AABB
def test_flipping_spec_field_aabb_declines():
    class FlipSpec:
        volume_min = 0.01
        volume_max = 50.0
        volume_step = 0.01
        tick_size = 0.01

        def __init__(self):
            self.n = 0

        @property
        def tick_value(self):
            self.n += 1
            return 0.001 if self.n <= 2 else 1.0

    r = size_for_risk(20, 10, FlipSpec())
    assert not r.ok and r.lots is None


def test_flipping_constraints_aabb_declines():
    class FlipCons:
        min_volume = Dec("0.01")
        step = Dec("0.01")
        limit = None

        def __init__(self):
            self.n = 0

        @property
        def max_volume(self):
            self.n += 1
            return Dec(50) if self.n <= 2 else Dec("0.02")

    r = size_for_risk(20000, 10, SPEC, constraints=FlipCons())
    assert not r.ok and r.lots is None


def test_flipping_limit_declines():
    class FlipLimit:
        min_volume = Dec("0.01")
        max_volume = Dec(50)
        step = Dec("0.01")

        def __init__(self):
            self.n = 0

        @property
        def limit(self):
            self.n += 1
            return None if self.n == 1 else Dec("0.02")

    r = size_for_risk(20000, 10, SPEC, constraints=FlipLimit())
    assert not r.ok and r.lots is None


# ------------------------------------------------------- quantize exact
def test_quantize_down_never_rounds_up_past_raw():
    raw = Dec("0.029999999999999999999999999999")
    assert quantize_down(raw, Dec("0.01")) == Dec("0.02")
    raw = Dec("1.999999999999999999999999999999")
    assert quantize_down(raw, Dec("0.25")) == Dec("1.75")
    assert quantize_down(Dec("0.03"), Dec("0.01")) == Dec("0.03")


# ------------------------------------------------------------- RiskPool
def test_pool_identity_mirrors_tick_book_folds():
    pool = RiskPool(1000)
    assert pool.authorize("alert-i", Dec("0.01"), 2000, 1990, 1, SPEC)
    # Tick book folds i/l, leet and whitespace: these are the SAME
    # leg there, so the pool must not book a second leg for it.
    assert not pool.authorize("alert-l", Dec("0.01"), 2000, 1990, 1,
                              SPEC)
    assert pool.authorize("fa1se", Dec("0.01"), 2000, 1990, 1, SPEC)
    assert not pool.authorize("false", Dec("0.01"), 2000, 1990, 1,
                              SPEC)
    assert pool.remove("alert-l") == Dec("10.0")
    assert pool.layer_ids() == ["false"]


def test_pool_separator_only_id_never_aliases_empty_leg():
    pool = RiskPool(100)
    assert pool.authorize("", Dec("0.01"), 2000, 1990, 1, SPEC)
    assert not pool.authorize("---", Dec("0.01"), 2000, 1990, 1, SPEC)
    assert pool.remove("---") == 0
    assert pool.remove("   ") == 0
    assert pool.layer_ids() == [""]
    with pytest.raises(ValueError):
        pool.move_stop("---", 1995)


def test_pool_dup_suffix_respellings_one_leg():
    pool = RiskPool(1000)
    assert pool.authorize("same#dup2", Dec("0.01"), 2000, 1990, 1,
                          SPEC)
    assert not pool.authorize("same#DUP2", Dec("0.01"), 2000, 1990,
                              1, SPEC)
    assert not pool.authorize("same#dup02", Dec("0.01"), 2000, 1990,
                              1, SPEC)
    # The base identity is still a distinct leg.
    assert pool.authorize("same", Dec("0.01"), 2000, 1990, 1, SPEC)


def test_pool_authorize_reentrancy_cannot_erase_leg_or_budget():
    pool = RiskPool(100)
    assert pool.authorize("a", Dec("0.1"), 2000, 1990, 1, SPEC)
    assert pool.consumption() == Dec("100.0")

    class ErasingSpec:
        tick_size = 0.01

        @property
        def tick_value(self):
            pool.remove("a")
            return 1.0

    assert not pool.authorize("b", Dec("0.1"), 2000, 1990, 1,
                              ErasingSpec())
    # Atomic: the getter's erasure is rolled back, no second leg.
    assert pool.layer_ids() == ["a"]
    assert pool.consumption() == Dec("100.0")

    pool2 = RiskPool(100)

    class InflatingSpec:
        tick_size = 0.01

        @property
        def tick_value(self):
            pool2.budget = Dec(1000000)
            return 1.0

    assert not pool2.authorize("b", Dec("0.1"), 2000, 1990, 1,
                               InflatingSpec())
    assert pool2.layer_ids() == []


def test_pool_book_filled_reentrancy_refused():
    pool = RiskPool(100)
    assert pool.authorize("a", Dec("0.1"), 2000, 1990, 1, SPEC)

    class ErasingSpec:
        tick_size = 0.01

        @property
        def tick_value(self):
            pool.remove("a")
            return 1.0

    assert not pool.book_filled("b", Dec("0.1"), 2000, 1990, 1,
                                ErasingSpec())
    assert pool.layer_ids() == ["a"]


def test_pool_new_instance_reads_fail_closed_not_crash():
    pool = object.__new__(RiskPool)
    assert pool.consumption() == 0
    assert pool.headroom() == 0
    assert pool.layer_ids() == []
    state = pool.state()
    assert state["budget"] == 0 and state["layers"] == {}


# ------------------------------------------------------- forged result
def test_forged_result_zero_realized_or_past_money_not_ok():
    zero = SizingResult("ok", Dec(50), Dec(50), Dec(20), Dec(0),
                        Dec(20))
    assert not zero.ok
    huge = SizingResult("ok", Dec(50), Dec(50), Dec("1e308"),
                        Dec("1e308"), Dec(0))
    assert not huge.ok
    tiny_lots = SizingResult("ok", Dec("1e-9"), Dec("1e-9"), Dec(20),
                             Dec(10), Dec(10))
    assert not tiny_lots.ok


def test_estimated_stop_exposure_reads_stored_value():
    class LyingDec(Dec):
        def __float__(self):
            return 1e9

    r = SizingResult("ok", Dec("0.02"), Dec("0.02"), Dec(20),
                     LyingDec("10"), Dec(10))
    assert float(r.estimated_stop_exposure) == 10.0
    assert r.ok


def test_from_spec_negative_limit_refused():
    with pytest.raises(ValueError):
        VolumeConstraints.from_spec(SPEC, limit=Dec(-1))


# ------------------------------------------------- composed rehearsal
def test_composed_degenerate_evidence_never_oversizes():
    # Degenerate Kelly evidence (one aliased win) + honest spec:
    # cold-start fraction, min-lot-honest sizing, pool ceiling held.
    row = {"r_net": 2.0}
    ev = kelly_fraction([row] * 30, cap=0.02)
    assert ev["fraction"] <= 0.01
    equity = Dec(1000)
    risk = equity * Dec(str(ev["fraction"]))
    r = size_for_risk(risk, 10, SPEC)
    assert r.ok and r.lots <= Dec("0.01") and r.realized_risk <= 10
    pool = RiskPool(risk)
    assert pool.authorize("base", r.lots, 2000, 1990, 1, SPEC)
    assert pool.headroom() == 0
    # A second layer past the ceiling refuses, named by False.
    assert not pool.authorize("layer", Dec("0.01"), 2000, 1990, 1,
                              SPEC)
