"""Size4 slice D audit: Kelly fraction + dynamic sizing degenerate
fail-closed (failing-first probe gs-size4-verify/probe_d.py).

Defects confirmed pre-fix:
- 1 win padded with 19 breakevens read p=1.0 and minted the cap
  (min_n counted closed trades, not DECIDED evidence).
- A rows iterator raising mid-stream, a row whose __getitem__
  raised, or a hostile __iter__ crashed the order path; a
  truncated all-wins prefix would have minted from partial history.
- floor=0 sized to exactly zero (negative edge and cold start).
- Past-float arithmetic (risk-per-lot / raw lots) crashed
  quantize_down uncaught; subnormal-tiny risk_money crashed it too
  instead of flooring to the broker minimum.
- Supplied-but-falsy constraints (0/""/[]/False) were silently
  ignored and sized at VOLUME_MAX; from_spec limit="" silently
  dropped the broker ceiling.
- RiskPool budget mutated to NaN/inf/str/None crashed or minted
  infinite headroom; accounted mutated negative/NaN zeroed the
  ledger under a still-open layer, minting a second full budget.
- D() parsed any object whose __str__ returned a number.
"""
import math
from decimal import Decimal

import pytest

from goldenswing.execution.risk import SymbolSpec, gold_spec
from goldenswing.live.sizing import (
    D,
    RiskPool,
    VolumeConstraints,
    kelly_fraction,
    quantize_down,
    size_for_risk,
)

SPEC = gold_spec()
NAN, INF = float("nan"), float("inf")


def _rows(wins, losses, zeros=0, win_r=1.5, loss_r=1.0):
    return ([{"r_net": win_r} for _ in range(wins)]
            + [{"r_net": -loss_r} for _ in range(losses)]
            + [{"r_net": 0.0} for _ in range(zeros)])


# ------------------------------------------------- thin decided evidence
@pytest.mark.parametrize("wins,zeros", [(1, 19), (2, 18), (19, 1),
                                        (0, 19)])
def test_breakeven_padding_never_mints_kelly(wins, zeros):
    # 0 wins + 19 zeros + ... decided < min_n: cold start, never cap.
    rows = _rows(wins, 0, zeros)
    if wins == 0:
        rows = _rows(0, 1, zeros)
    ev = kelly_fraction(rows, cap=0.02)
    assert ev["fraction"] == pytest.approx(0.01)  # cold start
    assert ev["source"] == "cold_start"
    assert ev["decided"] < 20


def test_decided_at_min_n_still_earns_journal_fraction():
    ev = kelly_fraction(_rows(15, 5, zeros=30), cap=0.02)
    assert ev["source"] == "journal" and ev["decided"] == 20
    assert ev["fraction"] == pytest.approx(0.02)  # strong edge, capped
    # All-breakeven pin preserved: floor, not cold start.
    ev0 = kelly_fraction(_rows(0, 0, zeros=25), cap=0.02)
    assert ev0["fraction"] == pytest.approx(0.005)
    assert ev0["decided"] == 0


# ------------------------------------------------------- hostile history
def test_kelly_iterator_dying_mid_stream_cold_starts():
    def gen():
        for _ in range(25):  # all wins, then the losses never arrive
            yield {"r_net": 2.0}
        raise RuntimeError("journal read died")

    ev = kelly_fraction(gen(), cap=0.02)
    assert ev["fraction"] == pytest.approx(0.01)
    assert ev["source"] == "cold_start" and ev["n"] == 25


def test_kelly_hostile_row_and_iter_never_crash():
    class EvilRow(dict):
        def __getitem__(self, key):
            raise RuntimeError("boom")

    ev = kelly_fraction([EvilRow() for _ in range(25)], cap=0.02)
    assert ev["skipped"] == 25
    assert ev["fraction"] == pytest.approx(0.01)

    class EvilIter:
        def __iter__(self):
            raise RuntimeError("boom")

    ev2 = kelly_fraction(EvilIter(), cap=0.02)
    assert ev2["fraction"] == pytest.approx(0.01)
    assert ev2["source"] == "cold_start"


def test_kelly_floor_zero_never_sizes_to_zero():
    ev = kelly_fraction(_rows(4, 16, win_r=1.0), cap=0.02, floor=0.0)
    assert ev["fraction"] == pytest.approx(0.005)
    ev2 = kelly_fraction([], cap=0.02, floor=0.0, cold_start=0.0)
    assert ev2["fraction"] > 0


def test_kelly_fraction_always_within_legit_bounds():
    for cap in (0.02, 1.0, 5, -1, NAN, INF, None, True, 10 ** 400):
        for floor in (0.005, 0.0, -1, 0.5, NAN, INF):
            for rows in (_rows(15, 5), _rows(0, 20), []):
                f = kelly_fraction(rows, cap=cap, floor=floor)["fraction"]
                assert math.isfinite(f) and 0 < f <= 1.0


# ---------------------------------------------------------- size_for_risk
def test_size_past_float_arithmetic_declines_not_crashes():
    huge_tv = SymbolSpec("X", tick_value=1e308, tick_size=5e-324,
                         volume_min=0.01, volume_max=50,
                         volume_step=0.01)
    assert not size_for_risk(100, 1e308, huge_tv).ok
    tiny_tv = SymbolSpec("X", tick_value=5e-324, tick_size=1e308,
                         volume_min=0.01, volume_max=50,
                         volume_step=0.01)
    assert not size_for_risk(1e308, 5e-324, tiny_tv).ok


def test_tiny_balance_still_floors_to_broker_minimum():
    for risk in (5e-324, Decimal("1e-320"), Decimal("0.001")):
        r = size_for_risk(risk, 10, SPEC)
        assert r.ok and r.lots == Decimal("0.01") and r.min_override
        assert math.isfinite(float(r.realized_risk))
    assert quantize_down(Decimal("5e-327"), Decimal("0.01")) == 0


@pytest.mark.parametrize("bad", [0, "", [], False])
def test_supplied_falsy_constraints_decline_not_bypass(bad):
    r = size_for_risk(100_000, 10, SPEC, constraints=bad)
    assert not r.ok and r.lots is None


def test_from_spec_unreadable_limit_raises_zero_means_none():
    assert VolumeConstraints.from_spec(SPEC, limit=0).limit is None
    assert VolumeConstraints.from_spec(SPEC, limit=None).limit is None
    for bad in ("", False, "junk", NAN):
        with pytest.raises(ValueError):
            VolumeConstraints.from_spec(SPEC, limit=bad)
    # Through size_for_risk it declines (never unlimited).
    cons = VolumeConstraints(Decimal("0.01"), Decimal(50),
                             Decimal("0.01"), Decimal("0.05"))
    r = size_for_risk(100_000, 10, SPEC, constraints=cons,
                      open_volume=Decimal("0.05"))
    assert not r.ok


def test_d_rejects_str_forgery_objects():
    class Evil:
        def __str__(self):
            return "100000"

    with pytest.raises(ValueError):
        D(Evil())
    assert not size_for_risk(Evil(), 10, SPEC).ok
    assert D("0.05") == Decimal("0.05")  # established shape stands


def test_dynamic_sizing_scales_and_stays_bounded():
    f = kelly_fraction(_rows(15, 5), cap=0.02)["fraction"]
    assert 0 < f <= 0.02
    lots = []
    for equity in (50, 500, 5_000, 1_000_000):
        r = size_for_risk(equity * f, 10, SPEC)
        assert r.ok and Decimal("0.01") <= r.lots <= Decimal("50.0")
        lots.append(r.lots)
    assert lots == sorted(lots)  # grows with balance, never past max


# --------------------------------------------------------------- RiskPool
@pytest.mark.parametrize("bad", [Decimal("NaN"), Decimal("Infinity"),
                                 None, -5, object()])
def test_pool_mutated_budget_never_mints_or_crashes(bad):
    pool = RiskPool(1000)
    pool.budget = bad
    assert not pool.authorize("a", 1, 3700, 3690, 1, SPEC)
    assert pool.headroom() == 0
    assert math.isfinite(pool.state()["budget"])


@pytest.mark.parametrize("bad", [Decimal(-100_000), Decimal("NaN"),
                                 Decimal("Infinity"), None, "junk"])
def test_pool_mutated_accounted_never_mints_headroom(bad):
    pool = RiskPool(1000)
    assert pool.authorize("a", 1, 3700, 3690, 1, SPEC)  # 1000 risk
    pool._layers["a"].accounted = bad
    assert pool.consumption() >= 1000  # raw risk floors the ledger
    assert pool.headroom() == 0
    assert not pool.authorize("b", 0.01, 3700, 3690, 1, SPEC)


def test_pool_mutated_layer_fields_fail_closed():
    pool = RiskPool(1000)
    assert pool.authorize("a", 1, 3700, 3690, 1, SPEC)
    pool._layers["a"].direction = 100
    assert pool.consumption() == 1000  # whole envelope, no headroom
    assert pool.headroom() == 0
    with pytest.raises(ValueError):
        pool.move_stop("a", 3699)


def test_pool_move_and_remove_with_mutated_accounted():
    pool = RiskPool(1000)
    assert pool.authorize("a", 1, 3700, 3690, 1, SPEC)
    pool._layers["a"].accounted = Decimal("NaN")
    refund = pool.move_stop("a", 3699)  # raw 1000 -> 100, reserve kept
    assert Decimal(0) <= refund <= 1000
    assert pool.consumption() >= 100
    pool._layers["a"].accounted = Decimal(-5)
    released = pool.remove("a")
    assert released >= 100  # raw-risk floor, never negative release
    assert pool.consumption() == 0
