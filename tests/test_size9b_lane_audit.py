"""Sizing round9 slice B — min-lot decision + sizing display.

Open on base 7d4b229: leet/Greek/encoded respellings of
FIXED_LOTS (F1XED_LOT5, F!XED, %-encoding, HTML entity,
literal \\u, base64, hex, FIXEDLOTS) and unknown modes
accepted past the one-trade guard; denormal SL/equity
accepted with $0.00/inf% evidence; boundary dressing hid
the deciding digit ($20.00 < $20.00, 15.004% as 15%);
describe rendered forged guards, lots=None over target,
$inf skip and secret-shaped log text as fact; status
rendered 0.01 lots as 0.0, negative/1e308 lots and secret
size_reason as fact, and build_snapshot aliased nested
min-lot dicts; narrative _num dispatched to a lying
__float__, forged min_lot/lots/size_mult persisted in an
ENTRY payload, and secret exit reasons rendered.
Doctrine kept: minimum trades, never abandons, inside a
readable account; Kelly/dynamic sizing untouched.
"""
from __future__ import annotations

import base64
from decimal import Decimal
from fractions import Fraction

import pytest

from goldenswing.live.min_lot import describe_min_lot, evaluate_min_lot
from goldenswing.live.narrative import NarrativeState
from goldenswing.live.status import (
    build_snapshot,
    format_trade_desk,
    format_trade_status,
)

SECRET = "sk-liveSECRET1234567890"


def ev(**kw):
    base = {"sl_distance": 20, "target_risk": 1,
            "equity": 100, "mode": "FIXED_LOTS",
            "open_trades": 1}
    base.update(kw)
    return evaluate_min_lot(**base)


# ------------------------------------------------------------- modes
@pytest.mark.parametrize("mode", [
    "F1XED_LOTS", "FIXED_LOT5", "F!XED_LOTS", "F@ST_GROWTH",
    "FA5T_GR0W7H", "F\u0399XED_LOTS", "FIXE\u0394_LOTS",
    "\u03a6IXED_LOTS", "F\u0130XED_LOTS", "FIXED%5FLOTS",
    "%46IXED_LOTS", "FIXED&#95;LOTS", r"FIXED\u005fLOTS",
    base64.b64encode(b"FIXED_LOTS").decode(),
    "46495845445f4c4f5453", "FIXEDLOTS", "FASTGROWTH",
    "AGGRESSIVE", "FIXED_LOT", "x" * 5000,
])
def test_respelled_or_unknown_mode_never_bypasses_guard(mode):
    assert ev(mode=mode)["decision"] == "skip", mode


def test_leet_percent_canonicalises_and_honest_modes_trade():
    d = ev(mode="P3RC3NT", open_trades=5)
    assert d["decision"] == "accept" and d["mode"] == "PERCENT"
    assert ev(open_trades=0)["lots"] == 0.01
    assert ev(mode="PERCENT", open_trades=0)["decision"] == "accept"
    # Never-abandon: min risk 83% of a $12 account still trades.
    d = evaluate_min_lot(sl_distance=10, target_risk=0.12,
                         equity=12)
    assert d["decision"] == "accept" and d["lots"] == 0.01
    assert d["exceeds_halt_allowance"] is True


# ------------------------------------------------- degenerate numbers
@pytest.mark.parametrize("kw", [
    {"sl_distance": 5e-324}, {"sl_distance": 0.001},
    {"sl_distance": -20}, {"sl_distance": float("nan")},
    {"sl_distance": float("inf")}, {"equity": 5e-324},
    {"equity": 0.001}, {"equity": -100},
    {"target_risk": float("nan")}, {"open_trades": 10 ** 30},
])
def test_degenerate_inputs_skip(kw):
    assert ev(**{"mode": "PERCENT", "open_trades": 0, **kw})["decision"] \
        == "skip", kw


def test_type_dress_reads_stored_value():
    class LF(float):
        def __float__(self):
            return 1e9

    class Frac(Fraction):
        def __float__(self):
            return 1e9

        @property
        def numerator(self):
            return 10 ** 9

    # Stored equity $12 claiming $1e9: halt flag must bind.
    d = ev(equity=LF(12), open_trades=0)
    assert d["exceeds_halt_allowance"] is True
    assert d["min_risk_pct"] == pytest.approx(20 / 12)
    # Honest Fraction-subclass equity is readable, not abandoned.
    d = ev(equity=Frac(12), open_trades=0)
    assert d["decision"] == "accept"
    assert d["min_risk_pct"] == pytest.approx(20 / 12)
    d = ev(equity=Decimal(12), open_trades=0)
    assert d["decision"] == "accept"


def test_boundary_dressing_shows_deciding_digit():
    d = ev(mode="PERCENT", open_trades=0, free_margin=19.999999)
    assert d["decision"] == "skip"
    assert "19.999999" in d["log"] and "$20.00 < $20.00" not in d["log"]
    over = {"decision": "accept", "lots": 0.01, "min_risk": 15.004,
            "min_risk_pct": 0.15004, "target_risk": 1,
            "mode": "PERCENT", "exceeds_halt_allowance": True}
    line = describe_min_lot(over, equity=100)
    assert "15.004%" in line and "$15.004" in line
    under = {**over, "min_risk": 14.996, "min_risk_pct": 0.14996,
             "exceeds_halt_allowance": False}
    assert "14.996%" in describe_min_lot(under, equity=100)
    # -0.0 target never journals as $-0.00.
    d = ev(mode="PERCENT", open_trades=0, target_risk=-0.0)
    assert "$-0.00" not in d["log"]


# ---------------------------------------------------------- describe
def test_describe_incoherent_or_secret_renders_safe():
    base = {"decision": "accept", "lots": 0.01, "min_risk": 20.0,
            "min_risk_pct": 0.2, "target_risk": 1.0,
            "mode": "PERCENT", "exceeds_halt_allowance": True}
    assert "min lot 0.01" in describe_min_lot(base, equity=100)
    for forged in (
            {**base, "lots": None},  # normal sizing over target
            {**base, "min_risk_pct": 0.198},  # dressed pct
            {**base, "guards": {"max_trades": 99,
                                "no_layering": False,
                                "no_scaling_in": True,
                                "margin_shield": True}},
            {**base, "warnings": "not-a-list"},
            {"decision": "skip", "lots": 0.0,
             "min_risk": float("inf"), "log": "x"}):
        assert describe_min_lot(forged, equity=100) == \
            "Risk: min lot n/a", forged
    line = describe_min_lot(
        {"decision": "skip", "lots": 0.0, "min_risk": 5.0,
         "log": f"token={SECRET} Bearer {SECRET}"}, equity=100)
    assert SECRET not in line and "SKIP" in line


# ------------------------------------------------------------- status
def _snap(trade, margin=None, min_lot=None):
    return build_snapshot(trade=trade,
                          margin=margin or {"equity": 100},
                          min_lot=min_lot)


def test_status_sizing_display_honest_and_bounded():
    honest = ev(mode="PERCENT", open_trades=0)
    out = format_trade_status(_snap(
        {"direction": 1, "lots": 0.01, "entry_price": 2000.0,
         "stop": 1980.0, "risk_pct": 1.0, "risk_usd": 1.0},
        min_lot=honest))
    assert "LONG 0.01" in out and "lots 0.01" in out
    for trade in (
            {"direction": 1, "lots": -5.0, "entry_price": 2000.0},
            {"direction": 1, "lots": 1e308, "entry_price": 1e308},
            {"direction": 1, "lots": 0.015, "entry_price": 2000.0},
            {"direction": 1, "lots": 0.01, "entry_price": 2000.0,
             "risk_pct": 1e308, "risk_usd": -1.0}):
        out = format_trade_status(_snap(trade, min_lot=honest))
        assert "1e+308" not in out and "-5.0" not in out
        assert "1000000000000000" not in out
        desk = format_trade_desk(_snap(trade, min_lot=honest))
        assert desk is None or "1e+308" not in desk
    out = format_trade_status(_snap(
        {"direction": 1, "lots": 0.01, "entry_price": 2000.0,
         "size_reason": f"api_key={SECRET}"}, min_lot=honest))
    assert SECRET not in out


def test_build_snapshot_does_not_alias_nested_min_lot():
    honest = ev(mode="PERCENT", open_trades=0)
    trade = {"direction": 1, "lots": 0.01, "entry_price": 2000.0,
             "plan": {"min_lot": honest}}
    snap = build_snapshot(trade=trade, margin={"equity": 100})
    honest["guards"]["max_trades"] = 99
    honest["min_risk"] = 0.01
    trade["plan"]["min_lot"]["lots"] = 50.0
    out = format_trade_status(snap)
    assert "min lot 0.01 risks $20.00" in out


# ---------------------------------------------------------- narrative
def test_narrative_lying_float_and_forged_sizing():
    class LF(float):
        def __float__(self):
            return 9999.0

    st = NarrativeState(
        state=5, direction=1,
        entry={"price": LF(2000), "stop": 1980,
               "targets": [2020]})
    assert "entry 2000" in st.describe()
    assert "9999" not in st.describe()
    forged = NarrativeState(
        state=5, direction=1,
        entry={"price": 2000, "stop": 1980, "targets": [2020],
               "plan": {"valid": True, "lots": 50.0,
                        "size_mult": 100.0,
                        "min_lot": {"decision": "accept",
                                    "lots": 50.0,
                                    "min_risk": -5.0,
                                    "mode": "FIXED_LOTS",
                                    "log": SECRET}}}).payload()
    # Forged sizing payload is corrupt: fresh IDLE, no secret.
    restored = NarrativeState.from_payload(forged)
    assert restored.state == 0
    idle = NarrativeState(state=0, exit_reason=f"token {SECRET}")
    assert SECRET not in idle.describe()


# ---------------------------------------------------- composed rehearsal
def test_composed_min_lot_sequence():
    # $12 fixed-lots: first minimum trades with halt flag,
    # respelled second attempt hits the one-trade guard,
    # status renders the honest line, snapshot is alias-safe.
    d = evaluate_min_lot(sl_distance=10, target_risk=0.12,
                         equity=12, mode="F1XED_LOT5",
                         free_margin=12, open_trades=0)
    assert d["decision"] == "accept" and d["lots"] == 0.01
    assert d["mode"] == "FIXED_LOTS"
    assert d["exceeds_halt_allowance"] is True
    d2 = evaluate_min_lot(sl_distance=10, target_risk=0.12,
                          equity=12, mode="F1XED_LOT5",
                          free_margin=12, open_trades=1)
    assert d2["decision"] == "skip"
    snap = build_snapshot(
        trade={"direction": 1, "lots": 0.01,
               "entry_price": 2000.0, "stop": 1990.0,
               "risk_pct": 83.33, "risk_usd": 10.0},
        margin={"equity": 12}, min_lot=d)
    d["min_risk"] = 0.01  # caller mutation after snapshot
    out = format_trade_status(snap)
    assert "LONG 0.01" in out
    assert "min lot 0.01 risks $10.00" in out
    assert "exceeds the 15% halt allowance" in out
