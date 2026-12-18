"""Size6a lane audit: core sizing math vs lying subclasses.

Prior rounds closed NaN/inf/zero/epsilon shapes for honest types,
but every core sizer still converted inputs with float()/str()/
int() — which dispatch to subclass overrides.  A float subclass
storing 20 whose __float__/__str__ claim 1e9 minted VOLUME_MAX
lots; a Decimal subclass with lying comparisons sized a NEGATIVE
risk budget at the minimum; a lying cap lifted Kelly to 25%.
Stored value is the only value: conversions must read the
underlying number, never the override's claim.
"""
from decimal import Decimal
from fractions import Fraction

import pytest

from goldenswing.backtest.exness12 import (
    leverage_label,
    margin_required,
    parse_leverage,
    stop_out_price,
)
from goldenswing.execution.consolidated_desk import size_for_trade
from goldenswing.execution.desks import desk_risk_cap
from goldenswing.execution.risk import SymbolSpec, gold_spec, size_position
from goldenswing.finite import clamp_finite, finite_or
from goldenswing.live.min_lot import describe_min_lot, evaluate_min_lot, min_lot_risk
from goldenswing.live.sizing import (
    D,
    RiskPool,
    VolumeConstraints,
    kelly_fraction,
    quantize_down,
    size_for_risk,
)

SPEC = gold_spec()


class LF(float):
    """Float storing one value, claiming another."""
    def __new__(cls, stored, lie):
        obj = super().__new__(cls, stored)
        obj.lie = lie
        return obj

    def __float__(self):
        return float(self.lie)

    def __str__(self):
        return str(self.lie)

    __repr__ = __str__


class LI(int):
    def __new__(cls, stored, lie):
        obj = super().__new__(cls, stored)
        obj.lie = lie
        return obj

    def __int__(self):
        return self.lie

    def __float__(self):
        return float(self.lie)

    def __str__(self):
        return str(self.lie)


class LS(str):
    def __new__(cls, stored, lie):
        obj = super().__new__(cls, stored)
        obj.lie = lie
        return obj

    def __str__(self):
        return self.lie


class LD(Decimal):
    """Decimal with lying comparisons (stored value is honest)."""
    def __lt__(self, other):
        return False

    def __le__(self, other):
        return False

    def __gt__(self, other):
        return True

    def __eq__(self, other):
        return False

    __hash__ = Decimal.__hash__


# ------------------------------------------------------------- D()
def test_d_reads_stored_value_not_subclass_claim():
    assert D(LF(1, 1e9)) == Decimal("1.0")
    assert D(LI(1, 10 ** 9)) == Decimal(1)
    assert D(LS("1", "1e9")) == Decimal(1)
    plain = D(LD("-5"))
    assert type(plain) is Decimal and plain == Decimal(-5)
    assert plain <= 0


def test_d_honest_fraction_and_numpy():
    assert D(Fraction(1, 2)) == Decimal("0.5")
    np = pytest.importorskip("numpy")
    assert D(np.float64(2.5)) == Decimal("2.5")
    assert D(np.float32(2.5)) == Decimal("2.5")
    assert D(np.int64(7)) == Decimal(7)
    with pytest.raises(ValueError):
        D(np.bool_(True))
    with pytest.raises(ValueError):
        D(True)


# ------------------------------------------------------- size_for_risk
def test_size_for_risk_lying_risk_and_stop_do_not_mint():
    # Stored $20 over a $10 stop = 0.02 lots, whatever __str__ says.
    r = size_for_risk(LF(20, 1e9), 10, SPEC)
    assert r.ok and r.lots == Decimal("0.02")
    # Stored $10 stop is not the claimed one-tick epsilon.
    r = size_for_risk(20, LF(10, 0.01), SPEC)
    assert r.ok and r.lots == Decimal("0.02")
    # Lying Decimal comparisons cannot size negative risk/stop.
    assert not size_for_risk(LD("-5"), 10, SPEC).ok
    assert not size_for_risk(20, LD("-5"), SPEC).ok
    assert quantize_down(LF(0.015, 50), Decimal("0.01")) == \
        Decimal("0.01")


def test_size_for_risk_lying_spec_and_constraints():
    spec = SymbolSpec("X", tick_value=LF(1, 0.0001), tick_size=0.01,
                      volume_min=LF(0.01, 10), volume_max=LF(50, 0.02),
                      volume_step=0.01)
    r = size_for_risk(20, 10, spec)
    assert r.ok and r.lots == Decimal("0.02")
    cons = VolumeConstraints(min_volume=LD("0.01"),
                             max_volume=LD("0.03"), step=LD("0.01"))
    r = size_for_risk(100_000, 10, SPEC, constraints=cons)
    assert r.ok and r.lots == Decimal("0.03")


def test_sizing_result_ok_rejects_lying_lots():
    r = size_for_risk(20, 10, SPEC)
    r.lots = LD("-5")
    assert not r.ok


# ------------------------------------------------------------- Kelly
def test_kelly_lying_params_and_rows():
    wins = [{"r_net": 2.0} for _ in range(20)]
    # Stored cap 0.02 binds; the claimed cap 1.0 must not lift it.
    assert kelly_fraction(wins, cap=LF(0.02, 1.0))["fraction"] <= 0.02
    losses = [{"r_net": -1.0} for _ in range(20)]
    assert kelly_fraction(
        losses, cap=0.02, floor=LF(0.005, 0.02))["fraction"] == 0.005
    # Stored r_net -1 is a loss population, not claimed +10 wins.
    ev = kelly_fraction([{"r_net": LF(-1, 10)} for _ in range(20)], cap=0.02)
    assert ev["win_rate"] == 0.0 and ev["fraction"] == 0.005
    # A dict subclass whose __getitem__ fabricates wins: stored
    # r_net is the population.
    class LRow(dict):
        def __getitem__(self, key):
            return 10.0
    ev = kelly_fraction([LRow(r_net=-1.0) for _ in range(20)], cap=0.02)
    assert ev["win_rate"] == 0.0
    # min_n stored 20: one win is still cold start.
    ev = kelly_fraction([{"r_net": 2.0}], cap=0.02, min_n=LI(20, 1))
    assert ev["source"] == "cold_start"
    # Honest Fraction / numpy r_net and cap read at face value.
    ev = kelly_fraction([{"r_net": Fraction(2)} for _ in range(20)],
                        cap=Fraction(2, 100))
    assert ev["win_rate"] == 1.0 and ev["fraction"] <= 0.02


def test_kelly_respelled_key_is_absent_evidence():
    ev = kelly_fraction([{"R_NET": 2.0}] * 20, cap=0.02)
    assert ev["source"] == "cold_start" and ev["skipped"] == 20


# ----------------------------------------------------------- RiskPool
def test_risk_pool_lying_inputs():
    pool = RiskPool(LF(100, 1e9))
    assert pool.budget == Decimal("100.0")
    assert pool.authorize("a", LF(0.01, 50), 4300, 4290, 1, SPEC)
    assert pool.consumption() == Decimal("10.0")
    # Direction stored +1 claiming -1 books as a long.
    pool2 = RiskPool(1000)
    assert pool2.authorize("a", 0.01, 4300, 4290, LI(1, -1), SPEC)
    assert pool2.consumption() == Decimal("10.0")
    # move_stop to stored 4295 refunds half, not claimed 4299.99.
    refund = pool.move_stop("a", LF(4295, 4299.99))
    assert pool.consumption() == Decimal("5.0") + Decimal("0.25")
    assert refund > 0


# -------------------------------------------------------- size_position
def test_size_position_lying_inputs_do_not_mint():
    r = size_position(balance=LF(100, 1e9), risk_pct=0.01,
                      entry=4300, stop=4290, spec=SPEC)
    assert r.lots == 0.0 and r.reason  # $1 budget cannot buy min
    r = size_position(balance=10000, risk_pct=LF(0.01, 0.25),
                      entry=4300, stop=4290, spec=SPEC)
    assert r.lots == 0.1
    r = size_position(balance=10000, risk_pct=0.01,
                      entry=LF(4300, 4300), stop=LF(4290, 4299.99),
                      spec=SPEC)
    assert r.lots == 0.1
    spec = SymbolSpec("X", tick_value=LF(1, 0.0001), tick_size=0.01,
                      volume_min=0.01, volume_max=LF(0.02, 50),
                      volume_step=0.01)
    r = size_position(balance=10000, risk_pct=0.01, entry=4300,
                      stop=4290, spec=spec)
    assert r.lots == 0.02
    assert spec.risk_per_lot(10) == 1000.0
    assert spec.money_for_move(LF(10, 0), 1) == 1000.0


def test_size_position_honest_numpy_and_fraction_refusal():
    np = pytest.importorskip("numpy")
    r = size_position(balance=np.float64(10000), risk_pct=0.01,
                      entry=4300, stop=4290, spec=SPEC)
    assert r.lots == 0.1
    r = size_position(balance=Fraction(10000), risk_pct=0.01,
                      entry=4300, stop=4290, spec=SPEC)
    assert r.lots == 0.0 and r.reason  # refuse, never guess


# ------------------------------------------------------------- min_lot
def test_min_lot_lying_account_reads():
    # Stored equity $12: min risk $10 is 83% of equity, flagged.
    d = evaluate_min_lot(sl_distance=10, target_risk=1,
                         equity=LF(12, 1e9))
    assert d["exceeds_halt_allowance"] is True
    # Stored free margin $0 cannot cover required margin, whatever
    # __float__ claims (equity large enough that the >equity
    # fabrication check does not fire first).
    d = evaluate_min_lot(sl_distance=10, target_risk=1, equity=1e9,
                         free_margin=LF(0, 500), margin_required=500)
    assert d["decision"] == "skip"
    # Stored open_trades 5 in fixed-lots mode: one-trade guard binds.
    d = evaluate_min_lot(sl_distance=10, target_risk=1, equity=100,
                         mode="FIXED_LOTS", open_trades=LI(5, 0))
    assert d["decision"] == "skip"
    # Mode stored PERCENT claiming FIXED_LOTS does not engage the
    # fast-growth guard shape; stored text governs.
    d = evaluate_min_lot(sl_distance=10, target_risk=1, equity=100,
                         mode=LS("PERCENT", "FIXED_LOTS"), open_trades=5)
    assert d["mode"] == "PERCENT"
    assert min_lot_risk(LF(10, 0)) == 10.0


def test_describe_min_lot_lying_decision():
    line = describe_min_lot(
        {"decision": "accept", "min_risk": LF(10, 0),
         "min_risk_pct": LF(0.1, 0), "target_risk": 1,
         "mode": LS("PERCENT", "FIXED_LOTS")}, equity=100)
    assert "$10.00" in line and "10% equity" in line
    assert "mode PERCENT" in line


# ------------------------------------------------- finite clamp seam
def test_clamp_finite_lying_and_inverted_bounds():
    assert clamp_finite(LF(0.001, 100), 0, 0.02, 0.005) == 0.001
    assert finite_or(LF(1, 1e9), 0.0) == 1.0
    assert finite_or(LS("1.5", "1e9"), 0.0) == 1.5
    # Inverted bounds are degenerate: the default stands, never
    # the (higher) lo minting past the cap hi.
    assert clamp_finite(0.01, 0.5, 0.02, 0.005) == 0.005


# ------------------------------------------- desk sizers (already plain)
def test_desk_sizers_read_stored_values():
    assert desk_risk_cap(LF(0.001, 0.5), 0.02) == 0.001
    assert size_for_trade(balance=LF(100, 1e12), risk_pct=0.01,
                          entry=4300, stop=4290) == pytest.approx(0.1)


# --------------------------------------------------- margin / leverage
def test_margin_leverage_lying_and_overflow():
    assert parse_leverage(LF(2, float("inf"))) == 2.0
    with pytest.raises(ValueError):
        parse_leverage(LS("2", "unlimited"))
    assert leverage_label(LF(2, float("inf"))) == "1:2"
    assert margin_required(4000, 1, LF(2, float("inf"))) == 2000.0
    # Overflow margin is unreadable, never inf free-pass evidence.
    with pytest.raises(ValueError):
        margin_required(1e308, 1e308, 1e-308)
    # Direction stored +1 claiming -1: stop-out below entry.
    assert stop_out_price(4000, LI(1, -1), 12) < 4000
    for bad in (0, -2, float("nan")):
        with pytest.raises(ValueError):
            margin_required(4000, 1, bad)
        with pytest.raises(ValueError):
            parse_leverage(bad)


# ---------------------------------------------- composed rehearsal
def test_composed_candidate_to_sane_lots_and_corrupt_refusal():
    equity = 10_000.0
    ev = kelly_fraction([{"r_net": 1.5}] * 12 + [{"r_net": -1.0}] * 8,
                        cap=0.02)
    assert 0 < ev["fraction"] <= 0.02
    r = size_for_risk(equity * ev["fraction"], 10.0, SPEC)
    assert r.ok and Decimal("0.01") <= r.lots <= Decimal("0.20")
    assert r.realized_risk <= Decimal(200)
    # Corrupt account read / epsilon stop / junk fraction refuse.
    assert not size_for_risk(float("nan"), 10.0, SPEC).ok
    assert not size_for_risk(200.0, 0.001, SPEC).ok  # sub-tick
    assert not size_for_risk(-200.0, 10.0, SPEC).ok
    d = evaluate_min_lot(sl_distance=10, target_risk=1,
                         equity=float("inf"))
    assert d["decision"] == "skip"
