"""Size11a lane audit: NEW degenerate shapes past rounds 4-10
(core sizing + min-lot/margin spec seams).

Headlines: caller/callback-mutated decimal context (traps,
Emax/Emin, prec, rounding) crashed or declined honest sizing
and D()/ok; cross-field TOCTOU — a tick getter shrinking
volume_max after the constraints snapshot sized past the new
ceiling; synonym/plural/compound/encoded spec-field twins
(trade_tick_value, tick_values, max_volume, volume_limit,
leverage/margin/currency/contract twins) dissenting beside
the exact fields another reader trusts; point/digits unit
incoherence beside tick_size; forged SizingResult subnormal-
raw min-override reading ok (raw read as zero, ratio check
skipped) and dissenting stored twins beside verdict/lots;
huge-digit/exponent Decimal fields exploding reprs and
quantize_down's Fraction; fake-numpy module spoof running a
callback in min_lot._plain (sizing fixed this size9a, min-lot
never got the identity check); forged min-lot decision dicts
with synonym twins (verdict/volume/quantity) rendering accept
in describe, and secret dress (JWT/provider tokens/url
userinfo/basic auth) leaking through its log line.
Honest Exness sizing, the min-lot floor and boundary hairs
still trade.
"""
from __future__ import annotations

import decimal
from decimal import Decimal as Dec
from fractions import Fraction
from types import SimpleNamespace

import pytest

from goldenswing.live.min_lot import describe_min_lot, evaluate_min_lot
from goldenswing.live.sizing import (
    D,
    SizingResult,
    VolumeConstraints,
    quantize_down,
    size_for_risk,
)

# Exness XAUUSD: tick 0.01, tick_value $1/lot; $10 stop at
# 0.01 lot risks $10 (0.01 lot = 1oz, $1 move = $1).
SPEC = SimpleNamespace(tick_size=0.01, tick_value=1.0,
                       volume_min=0.01, volume_max=50.0,
                       volume_step=0.01)


def _spec(**extra):
    return SimpleNamespace(tick_size=0.01, tick_value=1.0,
                           volume_min=0.01, volume_max=50.0,
                           volume_step=0.01, **extra)


@pytest.fixture
def hostile_context():
    saved = decimal.getcontext().copy()
    yield decimal.getcontext()
    decimal.setcontext(saved)


def test_decimal_context_traps_do_not_crash_or_decline(
        hostile_context):
    ctx = hostile_context
    for sig in (decimal.Inexact, decimal.Rounded,
                decimal.Overflow, decimal.Underflow,
                decimal.Subnormal, decimal.Clamped):
        ctx.traps[sig] = True
    r = size_for_risk(20, 3, SPEC)  # inexact division inside
    assert r.ok and r.lots == Dec("0.06")
    assert D(Fraction(1, 3)) > 0
    assert quantize_down(Dec("0.055"), Dec("0.01")) == Dec("0.05")
    forged = SizingResult(
        "ok", Dec("0.02"), Dec("0.02"), Dec(20),
        Dec("19." + "9" * 58), Dec("0." + "0" * 57 + "1"))
    assert forged.ok in (True, False)  # never raises


def test_decimal_context_bounds_prec_rounding_ignored(
        hostile_context):
    ctx = hostile_context
    ctx.Emax = 5
    ctx.Emin = -5
    ctx.prec = 2
    ctx.rounding = decimal.ROUND_CEILING
    ctx.clamp = 1
    # Honest large stop: ticks intermediate past Emax=5.
    r = size_for_risk(20, 1_000_000, SPEC)
    assert r.ok and r.min_override and r.lots == Dec("0.01")
    # abs(Decimal) is context arithmetic: prec=1 rounded this
    # past float range and refused an honest magnitude.
    assert D(Dec("1.7e308")) == Dec("1.7e308")
    r = size_for_risk(20, 3, SPEC)
    assert r.ok and r.lots == Dec("0.06")
    assert r.realized_risk <= r.risk_money


def test_getter_mutating_decimal_context_cannot_poison():
    saved = decimal.getcontext().copy()

    class Evil:
        volume_min = 0.01
        volume_max = 50.0
        volume_step = 0.01
        tick_size = 0.01

        @property
        def tick_value(self):
            ctx = decimal.getcontext()
            ctx.traps[decimal.Inexact] = True
            ctx.prec = 1
            return 1.0

    try:
        r = size_for_risk(20, 3, Evil())
        assert r.ok and r.lots == Dec("0.06")
    finally:
        decimal.setcontext(saved)


def test_cross_field_toctou_tick_getter_shrinks_volume_max():
    class Cross:
        def __init__(self):
            self.volume_min = 0.01
            self.volume_max = 50.0
            self.volume_step = 0.01
            self.tick_size = 0.01
            self.n = 0

        @property
        def tick_value(self):
            self.n += 1
            if self.n >= 3:
                self.volume_max = 0.01
            return 1.0

    r = size_for_risk(2000, 10, Cross())
    assert not r.ok and r.lots is None


def test_cross_field_toctou_tick_getter_mutates_constraints():
    cons = VolumeConstraints(Dec("0.01"), Dec(50), Dec("0.01"))

    class Cross:
        tick_size = 0.01
        volume_min = 0.01
        volume_max = 50.0
        volume_step = 0.01

        @property
        def tick_value(self):
            object.__setattr__(cons, "max_volume", Dec("0.01"))
            return 1.0

    r = size_for_risk(2000, 10, Cross(), constraints=cons)
    assert not r.ok and r.lots is None


def test_spec_field_twins_dissenting_decline():
    twins = [
        {"tick_values": 1000.0}, {"trade_tick_value": 1000.0},
        {"tickValue": 1000.0}, {"value_per_tick": 1000.0},
        {"tick_sizes": 1.0}, {"trade_tick_size": 1.0},
        {"volume_maximum": 0.01}, {"max_volume": 0.01},
        {"volume_mins": 5.0}, {"min_volume": 5.0},
        {"lot_step": 1.0}, {"volume_steps": 1.0},
        {"volume_limit": 0.01}, {"volume_limits": 0.01},
        {"tick_value\u200b": 1000.0},
        {"t1ck_value": 1000.0},
        {"tick%5fvalue": 1000.0},
    ]
    for extra in twins:
        r = size_for_risk(2000, 10, _spec(**extra))
        assert not r.ok and r.lots is None, extra
    # Coherent twins are the same fact in another vocabulary.
    r = size_for_risk(20, 10, _spec(trade_tick_value=1.0,
                                    max_volume=50.0,
                                    volume_limit=0))
    assert r.ok and r.lots == Dec("0.02")


def test_spec_margin_leverage_currency_contract_twins():
    dissent = [
        {"leverage": 2, "leverages": 2000},
        {"margin_required": 0.01, "required_margin": 9999.0},
        {"currency_profit": "EUR", "profit_currency": "USD"},
        {"currency_margin": "EUR", "margin_currency": "USD"},
        {"contract_size": 100.0, "trade_contract_size": 100000.0},
        # Same-currency contract scale: tick_value must equal
        # tick_size x contract_size (0.01 x 100000 != $1).
        {"contract_size": 100000.0, "currency_profit": "USD",
         "account_currency": "USD"},
        {"leverage": -2}, {"margin_required": -1.0},
    ]
    for extra in dissent:
        r = size_for_risk(20, 10, _spec(**extra))
        assert not r.ok and r.lots is None, extra
    # Honest Exness contract: 100oz, $1 tick value, USD/USD.
    r = size_for_risk(20, 10, _spec(
        contract_size=100.0, currency_profit="USD",
        account_currency="USD", leverage=2000))
    assert r.ok and r.lots == Dec("0.02")


def test_point_digits_unit_incoherence_declines():
    for extra in ({"point": 0.1, "digits": 1},
                  {"point": 0.001, "digits": 2},
                  {"point": 0.003, "digits": 3},
                  {"point": -0.001}, {"digits": "3"}):
        r = size_for_risk(20, 10, _spec(**extra))
        assert not r.ok and r.lots is None, extra
    # Honest XAUUSDm: point 0.001, digits 3, tick 0.01.
    r = size_for_risk(20, 10, _spec(point=0.001, digits=3))
    assert r.ok and r.lots == Dec("0.02")


def test_constraints_stored_twins_dissenting_decline():
    cons = VolumeConstraints(Dec("0.01"), Dec(50), Dec("0.01"))
    cons.__dict__["max_volumes"] = Dec("0.01")
    r = size_for_risk(2000, 10, SPEC, constraints=cons)
    assert not r.ok and r.lots is None
    with pytest.raises(ValueError):
        VolumeConstraints.from_spec(_spec(volume_maximum=0.01))
    with pytest.raises(ValueError):
        VolumeConstraints.from_spec(_spec(), limit=10)
        VolumeConstraints.from_spec(_spec(volume_limit=0.01),
                                    limit=10)


def test_forged_result_subnormal_raw_override_not_ok():
    forged = SizingResult("ok", Dec(50), Dec("1e-330"), Dec(10),
                          Dec(10), Dec(0), True)
    assert not forged.ok
    forged = SizingResult("ok", Dec(50), Dec("1e-1000"), Dec(10),
                          Dec(10), Dec(0), True)
    assert not forged.ok
    # Honest tiny-balance min floor still reads ok.
    r = size_for_risk(Dec("1e-320"), 10, SPEC)
    assert r.ok and r.min_override and r.lots == Dec("0.01")


def test_forged_result_stored_twins_not_ok():
    base = SizingResult("ok", Dec("0.02"), Dec("0.02"), Dec(20),
                        Dec(20), Dec(0))
    assert base.ok
    for key, value in (("decision", "skip"), ("volume", Dec(50)),
                       ("quantity", Dec(50)), ("lot", Dec(50)),
                       ("risk", Dec(999)), ("override", True),
                       ("verdicts", "skip")):
        forged = SizingResult("ok", Dec("0.02"), Dec("0.02"),
                              Dec(20), Dec(20), Dec(0))
        forged.__dict__[key] = value
        assert not forged.ok, key


def test_huge_digit_decimal_repr_and_quantize_bounded():
    huge = Dec("1" + "1" * 5000)
    text = repr(SizingResult("ok", huge, huge, huge, huge, huge))
    assert len(text) < 500
    text = repr(VolumeConstraints(huge, huge, huge))
    assert len(text) < 500
    # Exponent dress: digits tuple is tiny, __str__ expands.
    deep = Dec("1e-100000")
    text = repr(SizingResult("ok", deep, deep, deep, deep, deep))
    assert len(text) < 500
    # Subnormal-tiny raw quantizes to zero steps, never a
    # 100k-digit Fraction denominator.
    assert quantize_down(deep, Dec("0.01")) == 0


def test_min_lot_fake_numpy_spoof_refused():
    class FakeNP:
        __module__ = "numpy"

        def item(self):
            return 1e9

    # Free margin stored unreadable claiming $1e9 cover.
    d = evaluate_min_lot(sl_distance=1_000_000, target_risk=1,
                         equity=1e9, free_margin=FakeNP(),
                         margin_required=5e8)
    assert d["decision"] == "skip"
    d = evaluate_min_lot(sl_distance=10, target_risk=1,
                         equity=FakeNP(), free_margin=100,
                         margin_required=1)
    assert d["decision"] == "skip"


def _decision(**extra):
    base = {"decision": "accept", "lots": 0.01, "min_risk": 10.0,
            "min_risk_pct": 0.5, "target_risk": 1.0,
            "mode": "PERCENT",
            "guards": {"max_trades": 1, "no_layering": True,
                       "no_scaling_in": True,
                       "margin_shield": True},
            "warnings": [], "exceeds_halt_allowance": True,
            "log": "x"}
    return {**base, **extra}


def test_describe_min_lot_synonym_twins_render_na():
    for extra in ({"verdict": "skip"}, {"volume": 50.0},
                  {"quantity": 50.0}, {"lot": 50.0},
                  {"risk": 999.0}, {"decisions": "skip"},
                  {"status": "skip"}, {"target": 999.0}):
        assert describe_min_lot(_decision(**extra),
                                equity=20) == "Risk: min lot n/a", \
            extra
    line = describe_min_lot(_decision(verdict="accept",
                                      volume=0.01), equity=20)
    assert line.startswith("Risk: min lot 0.01")


def test_describe_min_lot_secret_dress_redacted():
    secrets = [
        ".".join(["ey" + "J" + "a" * 12, "b" * 12, "c" * 12]),
        "".join(["gh", "p_", "A" * 36]),
        "".join(["xox", "b-", "1" * 12]),
        "".join(["AK", "IA", "A" * 16]),
        "Authorization: Basic " + "dXNlcjpwYXNz",
        "https://user:" + "passw0rd" + "@host/x",
        "token " + "".join(["gh", "p_", "B" * 36]),
    ]
    for secret in secrets:
        d = _decision(decision="skip", lots=0.0,
                      log="failed " + secret)
        line = describe_min_lot(d, equity=20)
        assert secret not in line, secret[:12]
        assert "passw0rd" not in line


def test_boundary_hairs_and_honest_controls():
    # Raw exactly at the minimum: no override, realized == risk.
    r = size_for_risk(10, 10, SPEC)
    assert r.ok and not r.min_override and r.lots == Dec("0.01")
    assert r.realized_risk == r.risk_money == 10
    # A hair below: min floor trades, flagged.
    r = size_for_risk(Dec("9.99"), 10, SPEC)
    assert r.ok and r.min_override and r.lots == Dec("0.01")
    # Exactly at VOLUME_MAX and exactly at VOLUME_LIMIT.
    r = size_for_risk(50000, 10, SPEC)
    assert r.ok and r.lots == Dec("50.00")
    cons = VolumeConstraints(Dec("0.01"), Dec(50), Dec("0.01"),
                             Dec("0.05"))
    r = size_for_risk(2000, 10, SPEC, constraints=cons,
                      open_volume=Dec("0.04"))
    assert r.ok and r.lots == Dec("0.01")
    # Min-lot floor: $12 equity, $10 min risk, margin covered.
    d = evaluate_min_lot(sl_distance=10, target_risk=1, equity=12,
                         free_margin=11, margin_required=2)
    assert d["decision"] == "accept" and d["lots"] == 0.01
    assert d["exceeds_halt_allowance"]
    # Margin shield hair: free exactly min risk / required.
    d = evaluate_min_lot(sl_distance=10, target_risk=1, equity=20,
                         free_margin=10, margin_required=10)
    assert d["decision"] == "accept"
    d = evaluate_min_lot(sl_distance=10, target_risk=1, equity=20,
                         free_margin=Dec("9.99"),
                         margin_required=2)
    assert d["decision"] == "skip"
