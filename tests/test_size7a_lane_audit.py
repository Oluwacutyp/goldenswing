"""Size7a degenerate-input audit: core sizing / Kelly / min-lot.

New angles vs round6 (stored-vs-claimed subclasses, margin gate):
TOCTOU flipping spec/cons getters and external-stop re-reads,
respelled twin keys in Kelly rows and min-lot decisions/modes,
aliasing (rows list mutated mid-iteration, unbounded generator),
Decimal/Fraction dress refused by satellite sizers, spec/volume
plausibility envelope, forged decision/result coherence.
"""
import math
from decimal import Decimal as Dec
from fractions import Fraction
from types import SimpleNamespace as NS

import pytest

from goldenswing.execution.consolidated_desk import size_for_trade
from goldenswing.execution.desks import desk_risk_cap
from goldenswing.execution.risk import SymbolSpec
from goldenswing.live.min_lot import describe_min_lot, evaluate_min_lot, min_lot_risk
from goldenswing.live.sizing import (
    RiskPool,
    VolumeConstraints,
    kelly_fraction,
    quantize_down,
    size_for_risk,
)

SPEC = SymbolSpec("XAUUSD", tick_value=1.0, tick_size=0.01,
                  volume_min=0.01, volume_max=50.0, volume_step=0.01)


def _spec(**kw):
    base = {"tick_size": 0.01, "tick_value": 1.0,
            "volume_min": 0.01, "volume_max": 50.0,
            "volume_step": 0.01}
    base.update(kw)
    return NS(**base)


# ------------------------------------------------------------- spec envelope
@pytest.mark.parametrize("kw", [
    {"tick_value": 1e-9},          # ratio 1e-7: $20 minted 50 lots
    {"tick_value": 1e9},
    {"tick_size": 1e-12, "tick_value": 1e-12},
    {"volume_max": 1e308},
    {"volume_min": 5e-324, "volume_step": 5e-324},
    {"volume_step": 1e-300},
    {"volume_max": 1e9},
])
def test_size_for_risk_degenerate_spec_envelope_declines(kw):
    r = size_for_risk(20, 5, _spec(**kw))
    assert not r.ok and r.lots is None


def test_size_for_risk_absurd_money_and_open_volume_decline():
    assert not size_for_risk(1e308, 5, SPEC).ok
    assert not size_for_risk(20, 1e308, SPEC).ok
    assert not size_for_risk(20, 5, SPEC, open_volume=1e308).ok
    cons = VolumeConstraints(Dec("0.01"), Dec(50),
                             Dec("0.01"), Dec("1e20"))
    assert not size_for_risk(20, 5, SPEC, constraints=cons).ok


def test_quantize_down_degenerate_step_refused():
    with pytest.raises(ValueError):
        quantize_down(Dec("0.04"), Dec("5e-324"))
    with pytest.raises(ValueError):
        quantize_down(Dec("1e308"), Dec("0.01"))


def test_flipping_spec_getter_declines():
    class Flip:
        def __init__(self):
            self.n = 0
        @property
        def tick_size(self):
            return 0.01
        @property
        def tick_value(self):
            self.n += 1
            return 1.0 if self.n == 1 else 0.0001
        volume_min = 0.01
        volume_max = 50.0
        volume_step = 0.01
    assert not size_for_risk(20, 5, Flip()).ok


def test_flipping_constraints_getter_declines():
    class Cons:
        def __init__(self):
            self.n = 0
        @property
        def min_volume(self):
            return Dec("0.01")
        @property
        def max_volume(self):
            self.n += 1
            return Dec("0.02") if self.n == 1 else Dec(50)
        @property
        def step(self):
            return Dec("0.01")
        limit = None
    r = size_for_risk(10000, 5, SPEC, constraints=Cons())
    assert not r.ok


def test_sizing_result_ok_requires_coherent_fields():
    good = size_for_risk(20, 5, SPEC)
    assert good.ok and good.lots == Dec("0.04")
    for mutate in (
            lambda r: setattr(r, "realized_risk", Dec(-5)),
            lambda r: setattr(r, "drag", Dec(999)),
            lambda r: setattr(r, "risk_money", Dec(0)),
            lambda r: setattr(r, "min_override", "yes"),
            lambda r: setattr(r, "raw_lots", Dec("NaN"))):
        r = size_for_risk(20, 5, SPEC)
        mutate(r)
        assert not r.ok


# ------------------------------------------------------------- Kelly
def test_kelly_respelled_twin_key_row_skipped():
    rows = ([{"r_net": 2.0, "r_net\u200b": -1.0} for _ in range(10)]
            + [{"r_net": -1.0} for _ in range(10)])
    ev = kelly_fraction(rows, cap=0.02)
    # Twin rows are contradictory evidence: only 10 decided remain,
    # below min_n, so cold start — never the cap on forged wins.
    assert ev["source"] == "cold_start" and ev["skipped"] == 10
    rows2 = ([{"r_net": 2.0, "R-NET": -1.0} for _ in range(10)]
             + [{"r_net": -1.0} for _ in range(10)])
    assert kelly_fraction(rows2, cap=0.02)["skipped"] == 10


def test_kelly_contradictory_win_field_row_skipped():
    rows = ([{"r_net": 2.0, "win": False} for _ in range(10)]
            + [{"r_net": -1.0, "win": True} for _ in range(10)])
    ev = kelly_fraction(rows, cap=0.02)
    assert ev["source"] == "cold_start" and ev["skipped"] == 20
    rows2 = ([{"r_net": 2.0, "result": "loss"} for _ in range(10)]
             + [{"r_net": -1.0, "result": "win"} for _ in range(10)])
    assert kelly_fraction(rows2, cap=0.02)["skipped"] == 20
    honest = ([{"r_net": 2.0, "win": True} for _ in range(10)]
              + [{"r_net": -1.0, "win": False} for _ in range(10)])
    assert kelly_fraction(honest, cap=0.02)["win_rate"] == 0.5


def test_kelly_rows_list_mutated_mid_iteration_not_counted():
    rows = [{"r_net": -1.0} for _ in range(20)]

    class Mutating:
        __module__ = "numpy"
        def item(self):
            rows.extend({"r_net": 2.0} for _ in range(40))
            return -1.0
    Mutating.__name__ = "float64"
    rows[0] = {"r_net": Mutating()}
    ev = kelly_fraction(rows, cap=0.02)
    # size9a: fake-numpy dress refused, item() never called, row absent
    assert ev["n"] == 19 and ev["win_rate"] is None and len(rows) == 20
    assert ev["source"] == "cold_start"
    assert ev["fraction"] == pytest.approx(0.01)


def test_kelly_unbounded_generator_cold_starts():
    def gen():
        while True:
            yield {"r_net": 2.0}
    ev = kelly_fraction(gen(), cap=0.02)
    assert ev["source"] == "cold_start"
    assert ev["fraction"] <= 0.01


def test_kelly_mutated_rows_after_compute_do_not_rewrite_evidence():
    rows = [{"r_net": 2.0} for _ in range(10)] + \
           [{"r_net": -1.0} for _ in range(10)]
    ev = kelly_fraction(rows, cap=0.02)
    for r in rows:
        r["r_net"] = -99.0
    assert ev["win_rate"] == 0.5 and ev["payoff"] == pytest.approx(2.0)


# ------------------------------------------------------------- RiskPool
def test_pool_external_stop_snapshot_not_reread():
    # Short: external stop first reads a sane tightening, second
    # read (move_stop delegation) claims far profit-side geometry
    # the 50% envelope would refuse — full refund must not mint.
    pool = RiskPool(1000)
    assert pool.authorize("a", 0.1, 4300, 4305, -1, SPEC)
    assert pool.consumption() == Dec("50.0")

    class Flip:
        __module__ = "numpy"
        def __init__(self):
            self.n = 0
        def item(self):
            self.n += 1
            return 4304.0 if self.n == 1 else 6000.0
    Flip.__name__ = "float64"
    # size9a: fake-numpy dress refused outright (named); nothing books.
    with pytest.raises(ValueError):
        pool.book_external_stop("a", Flip())
    assert pool.consumption() == Dec("50.0")


def test_pool_degenerate_tick_and_budget_envelope():
    pool = RiskPool(1e308)
    assert pool.headroom() <= Dec("1e15")
    assert not pool.authorize("a", 1, 4300, 4295, 1,
                              _spec(tick_value=1e-9))
    assert not pool.book_filled("b", 1, 4300, 4295, 1,
                                _spec(tick_value=1e-9))
    pool2 = RiskPool(1000)
    assert not pool2.authorize("a", 1e20, 4300, 4295, 1, SPEC)


# ------------------------------------------------------------- min-lot
@pytest.mark.parametrize("mode", [
    "FIXED\u200b_LOTS", "fixed-lots", "FIXED LOTS",
    "ＦＩＸＥＤ＿ＬＯＴＳ", " fixed\ufeff_lots ",
])
def test_min_lot_respelled_fixed_mode_keeps_one_trade_guard(mode):
    d = evaluate_min_lot(sl_distance=5, target_risk=1, equity=100,
                         mode=mode, open_trades=1)
    assert d["decision"] == "skip"


def test_min_lot_decimal_fraction_dress_honest():
    d = evaluate_min_lot(sl_distance=Dec(5),
                         target_risk=Fraction(1), equity=Dec(100))
    assert d["decision"] == "accept" and d["lots"] == 0.01
    assert min_lot_risk(Dec(5)) == pytest.approx(5.0)
    # Lying Decimal subclass reads stored, not claimed.
    class LD(Dec):
        def __str__(self):
            return "1000000"
    d2 = evaluate_min_lot(sl_distance=5, target_risk=1,
                          equity=LD("12"))
    assert d2["exceeds_halt_allowance"] is True  # 5/12 > 15%
    assert d2["min_risk_pct"] == pytest.approx(5 / 12)


def test_min_lot_skip_target_risk_is_plain():
    class LF(float):
        def __float__(self):
            return 1e9
    d = evaluate_min_lot(sl_distance=5, target_risk=LF(1),
                         equity=-100)
    assert d["decision"] == "skip"
    assert type(d["target_risk"]) is float
    assert d["target_risk"] == 1.0


def test_describe_min_lot_forged_coherence_renders_na():
    base = {"decision": "accept", "min_risk": 5.0,
            "min_risk_pct": 0.05, "target_risk": 10.0,
            "mode": "PERCENT", "lots": 0.01,
            "exceeds_halt_allowance": False}
    assert "min lot 0.01" in describe_min_lot({**base}, equity=100)
    for forged in (
            {**base, "lots": 50.0},
            {**base, "min_risk": 0.0, "min_risk_pct": 0.0},
            {**base, "min_risk_pct": 0.0},
            {**base, "exceeds_halt_allowance": "false"},
            {**base, "decision\u200b": "skip"},
            {**base, "target_risk": -10.0},
            {**base, "mode": "PERCENT\u200b"}):
        assert describe_min_lot(forged, equity=100) == \
            "Risk: min lot n/a", forged


# ------------------------------------------------------------- satellites
def test_desk_cap_and_size_for_trade_decimal_fraction_dress():
    assert desk_risk_cap(Dec("0.003"), Fraction(2, 100)) == \
        pytest.approx(0.003)
    assert desk_risk_cap(Dec(5), Dec("0.02")) == 0.0
    assert size_for_trade(balance=Dec(10000),
                          risk_pct=Fraction(1, 100),
                          entry=Dec(4300),
                          stop=Dec(4295)) == pytest.approx(20.0)
    assert size_for_trade(balance=Dec(10000),
                          risk_pct=Dec(2),
                          entry=4300, stop=4295) == 0.0


def test_cap_floor_nextafter_boundaries():
    assert desk_risk_cap(math.nextafter(0.005, 1), 0.02) == 0.005
    assert desk_risk_cap(0.005, 0.02) == 0.005
    d = evaluate_min_lot(sl_distance=5, target_risk=1, equity=100,
                         free_margin=math.nextafter(5.0, 0))
    assert d["decision"] == "skip"
    d2 = evaluate_min_lot(sl_distance=5, target_risk=1, equity=100,
                          free_margin=5.0)
    assert d2["decision"] == "accept"


# ------------------------------------------------------------- composed
def test_composed_honest_path_and_forged_twin():
    rows = ([{"r_net": 2.0} for _ in range(15)]
            + [{"r_net": -1.0} for _ in range(10)])
    ev = kelly_fraction(rows, cap=0.02)
    equity = 5000.0
    result = size_for_risk(equity * ev["fraction"], 8.0, SPEC)
    assert result.ok and not result.min_override
    assert float(result.realized_risk) <= equity * ev["fraction"] + 1e-9
    pool = RiskPool(equity * ev["fraction"])
    assert pool.authorize("base", result.lots, 4300, 4292, 1, SPEC)
    assert pool.headroom() >= 0
    # Forged twin: respelled Kelly rows + degenerate tick spec +
    # respelled fixed-lots mode never reach an order shape.
    forged_rows = [{"r_net": 2.0, "r_net\u200b": -1.0}
                   for _ in range(25)]
    ev2 = kelly_fraction(forged_rows, cap=0.02)
    assert ev2["source"] == "cold_start"
    bad = size_for_risk(equity * ev2["fraction"], 8.0,
                        _spec(tick_value=1e-9))
    assert not bad.ok and bad.lots is None
    d = evaluate_min_lot(sl_distance=8, target_risk=1, equity=equity,
                         mode="FIXED\u200b_LOTS", open_trades=1)
    assert d["decision"] == "skip"
