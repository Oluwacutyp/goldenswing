"""Risk round14 slice B: consecutive losses / positions / friction.

Failing-first degenerate beyond risk13: a wide points-spread twin
beside a narrow price spread passed the friction gate (and junk
points beside a price spread were ignored); ascii85/Caesar/morse
dissent and plain synonym dissent ("do not enter", "friction is
too high", "spread blowout") rode a forged friction pass, and
ascii85/Caesar/morse secret dress leaked through its detail;
desk proposals carried synonym/nested loss-streak and
open-position twins beside proven zero counts and classified
LOW, a Decimal count classified degenerate, and a desk outcome
record with a negative pnl twin booked as a win while a Decimal
loss booked unknown; the loss ladder read dressed loss records
(container/generator/dict/word) as zero losses; callback book
counting deduped duplicate tickets whose rows disagreed
(symbol/volume/unstopped twin) and ignored synonym/nested row
twins, placing over the cap; the runner slot count deduped
differing foreign duplicate tickets and a tighter synonym
max_positions twin was ignored; the executor friction refusal
passed zero/crossed spreads and ignored a wide spread-field
twin.  Honest shapes (exact 0.10, agreeing spread sources,
identical duplicate ticket, manual+bot at cap, Decimal/Fraction
counts, win-then-loss record order) must keep their verdicts.
Invariants: max_positions 3, max_consecutive_losses 6 (human
reset lives in risk.py, slice A), friction spread/stop > 0.10
refuses with the setup alive.
"""
import base64
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace as NS

import pytest
from test_risk11b_lane_audit import _alert, _Exec, _handler, _pend, _pos

from goldenswing.alerts.callbacks import AlertAction
from goldenswing.execution.consolidated_desk import (
    DeskProposal,
    OpportunityLedger,
    classify_trade_risk,
)
from goldenswing.execution.friction_gate import (
    FrictionAssessment,
    assess_entry_friction,
)
from goldenswing.execution.mt5 import MT5Executor
from goldenswing.execution.mt5_runner import MT5Runner
from goldenswing.live.posture import loss_ladder

WORDS = " ".join(("blue", "river", "stone", "falcon"))  # noqa: FLY002


def _caesar(text, shift=1):
    out = []
    for c in text:
        if "a" <= c <= "z":
            out.append(chr((ord(c) - 97 + shift) % 26 + 97))
        elif "A" <= c <= "Z":
            out.append(chr((ord(c) - 65 + shift) % 26 + 65))
        else:
            out.append(c)
    return "".join(out)


_MORSE = {
    "a": ".-", "b": "-...", "c": "-.-.", "d": "-..", "e": ".",
    "f": "..-.", "g": "--.", "h": "....", "i": "..", "j": ".---",
    "k": "-.-", "l": ".-..", "m": "--", "n": "-.", "o": "---",
    "p": ".--.", "q": "--.-", "r": ".-.", "s": "...", "t": "-",
    "u": "..-", "v": "...-", "w": ".--", "x": "-..-", "y": "-.--",
    "z": "--..", " ": "/",
}


def _morse(text):
    return " ".join(_MORSE[c] for c in text.lower())


# ---------------------------------------------------------- friction
def test_friction_both_sources_wide_twin_refuses():
    wide_points = assess_entry_friction(
        entry=3700.0, stop=3690.0, spread_price=0.5,
        spread_points=2000.0, point=0.001)
    assert wide_points.refused is True
    assert "alive" in wide_points.detail
    junk_points = assess_entry_friction(
        entry=3700.0, stop=3690.0, spread_price=0.5,
        spread_points=float("nan"), point=0.001)
    assert junk_points.refused is True
    missing_point = assess_entry_friction(
        entry=3700.0, stop=3690.0, spread_price=0.5,
        spread_points=2000.0)
    assert missing_point.refused is True
    # Exact hair on the points leg beside a narrow price leg.
    hair = assess_entry_friction(
        entry=3700.0, stop=3690.0, spread_price=0.5,
        spread_points=Fraction(1000001, 1000),
        point=Fraction(1, 1000))
    assert hair.refused is True
    # Honest agreeing sources pass; exact 0.10 passes.
    ok = assess_entry_friction(
        entry=3700.0, stop=3690.0, spread_price=1.0,
        spread_points=1000.0, point=0.001)
    assert ok.refused is False and ok.ratio == 0.10
    ok2 = assess_entry_friction(
        entry=3700.0, stop=3690.0, spread_price=0.5,
        spread_points=500.0, point=0.001)
    assert ok2.refused is False


@pytest.mark.parametrize("detail", [
    base64.a85encode(b"verdict: refused").decode(),
    base64.b85encode(b"verdict: refused").decode(),
    _caesar("verdict: refused"),
    _caesar("do not trade", 7),
    _morse("refused"),
    "do not enter this trade",
    "friction is too high",
    "spread blowout",
    "cost exceeds the limit",
    "no entry here",
    "avoid this trade",
    "transaction cost too high",
    "spread is excessive",
])
def test_friction_pass_detail_dissent_dress(detail):
    a = FrictionAssessment(
        refused=False, spread_price=0.5, stop_distance=10.0,
        ratio=0.05, detail=detail)
    assert a.refused is True


def test_friction_honest_detail_still_passes():
    a = FrictionAssessment(
        refused=False, spread_price=0.5, stop_distance=10.0,
        ratio=0.05,
        detail="friction ok: spread 0.50 / stop 10.00 = 0.050")
    assert a.refused is False


@pytest.mark.parametrize("detail", [
    base64.a85encode(("password " + WORDS).encode()).decode(),
    _caesar("password " + WORDS),
    _morse("password") + " " + WORDS,
])
def test_friction_detail_secret_dress_never_leaks(detail):
    a = FrictionAssessment(refused=True, detail=detail)
    assert WORDS not in a.detail
    assert detail not in a.detail


# -------------------------------------------------------------- desk
def _proposal(**kw):
    base = {
        "playbook": "qm_m5", "direction": 1, "entry": 3700.0, "stop": 3690.0,
        "tp1": 3720.0, "htf_agrees": True, "is_first_test": True,
        "opposing_zone": "GREEN", "in_killzone": True}
    base.update(kw)
    return DeskProposal(**base)


def test_desk_count_twins_bind():
    p = _proposal()
    p.loss_streak = 6
    p.open_position_count = 3
    out = classify_trade_risk(p)
    assert "losing_streak" in out.factors
    assert "concentration" in out.factors
    p = _proposal()
    p.meta = {"consecutive_losses": 6, "open_positions": 3}
    out = classify_trade_risk(p)
    assert "losing_streak" in out.factors
    assert "concentration" in out.factors
    p = _proposal(consecutive_losses=0, open_positions=0)
    p.consecutive_loss = "6"
    p.positions_open = Decimal(3)
    out = classify_trade_risk(p)
    assert "losing_streak" in out.factors
    assert "concentration" in out.factors
    # Encoded/respelled twin key.
    p = _proposal()
    p.l0ss_streak = 6
    assert "losing_streak" in classify_trade_risk(p).factors


def test_desk_decimal_counts_are_honest_dress():
    out = classify_trade_risk(_proposal(
        consecutive_losses=Decimal(2), open_positions=Decimal(2)))
    assert "losing_streak" in out.factors
    assert "concentration" in out.factors
    assert "degenerate_geometry" not in out.factors
    out = classify_trade_risk(_proposal(
        consecutive_losses=Decimal(0), open_positions=Decimal(0)))
    assert out.risk_class == "LOW"


def test_desk_outcome_decimal_and_twin(tmp_path):
    led = OpportunityLedger(tmp_path / "l.jsonl")
    out = led.record_outcome("qm_m5", "LOW", Decimal("-1.5"))
    assert out.result == "loss"
    led._fold_outcome({
        "outcome_id": "x1", "playbook": "qm_m5",
        "risk_class": "LOW", "result": "win", "r": 1.0,
        "pnl": -50.0, "outcome": "loss"})
    stats = led.stats()
    assert stats.get("wins", True)
    assert stats["closed"] == 1  # twin-dissent win never booked
    led._fold_outcome({
        "outcome_id": "x2", "playbook": "qm_m5",
        "risk_class": "LOW", "result": "loss",
        "r": Decimal(-1)})
    assert led.stats()["closed"] == 2
    led._fold_outcome({
        "outcome_id": "x3", "playbook": "qm_m5",
        "risk_class": "LOW", "result": "WIN", "r": 1.0})
    assert led.stats()["closed"] == 3


# -------------------------------------------------------- loss ladder
@pytest.mark.parametrize("value,want", [
    ([{"result": "loss"}] * 6, 6),
    ([{"pnl": -1.0}] * 6, 6),
    ([-1.0, -2.0, 1.0, -1.0, -1.0], 2),
    ({"loss_streak": 6}, 6),
    ({"meta": {"consecutive_losses": 6}}, 6),
    ("six", 6),
    ("6", 6),
    (Decimal(6), 6),
    (Fraction(6), 6),
])
def test_loss_ladder_dressed_records(value, want):
    out = loss_ladder(value)
    assert out.consecutive_losses == want
    assert out.cooldown is (want >= 3)


def test_loss_ladder_generator_records():
    out = loss_ladder({"result": "loss"} for _ in range(6))
    assert out.consecutive_losses == 6 and out.cooldown is True
    # A win record ends the streak: trailing losses only.
    records = ([{"result": "loss"}] * 5 + [{"result": "win"}]
               + [{"result": "loss"}] * 2)
    assert loss_ladder(records).consecutive_losses == 2
    assert loss_ladder(0).consecutive_losses == 0
    assert loss_ladder(2).cooldown is False


def test_loss_ladder_style_counts_dress():
    out = loss_ladder(
        0, style_counts=(("scalp", 3),), style_ceiling=3)
    assert "scalp" in out.style_blocked
    out = loss_ladder(
        0, style_counts={"scalps": 3}, style_ceiling=Decimal(3))
    assert "scalp" in out.style_blocked


# ------------------------------------------------- callback book count
def _callback(tmp_path, positions=(), pendings=()):
    ex = _Exec(positions=positions, pendings=pendings)
    h = _handler(tmp_path, ex)
    return ex, h.handle(AlertAction.EXECUTE, _alert())


def test_callback_duplicate_ticket_differing_rows_count(tmp_path):
    ex, _out = _callback(tmp_path, positions=[
        _pos(1), _pos(1, symbol="EURUSD", volume=5.0),
        _pos(1, symbol="GBPUSD", volume=5.0)])
    assert ex.orders == []


def test_callback_duplicate_ticket_unstopped_twin(tmp_path):
    ex, _out = _callback(
        tmp_path, positions=[_pos(1), _pos(1, sl=0.0)])
    assert ex.orders == []


def test_callback_row_synonym_and_nested_twins(tmp_path):
    p = _pos(1)
    p.lots = 5.0
    p.stop_loss = 0.0
    ex, _out = _callback(tmp_path, positions=[p])
    assert ex.orders == []
    p = _pos(1)
    p.meta = {"volume": 5.0, "sl": 0.0}
    ex, _out = _callback(tmp_path, positions=[p])
    assert ex.orders == []


def test_callback_honest_book_shapes(tmp_path):
    # Identical duplicate ticket is one position (fill transition).
    ex, _out = _callback(
        tmp_path, positions=[_pos(1), _pos(1), _pos(1)])
    assert len(ex.orders) == 1
    # Manual + bot at the cap refuses.
    ex, out = _callback(tmp_path, positions=[
        _pos(1, magic=0), _pos(2, magic=260101)],
        pendings=[_pend(3, magic=0)])
    assert ex.orders == [] and "max positions" in out


# ---------------------------------------------------- runner counting
def _slot(tickets, pendings, foreign):
    r = object.__new__(MT5Runner)
    r.tick_manager = NS(tickets=lambda: tickets)
    r._pending_orders = pendings
    r._foreign_positions = foreign
    return r._open_slot_count()


def test_runner_slot_foreign_duplicate_differing():
    assert _slot([], {}, [
        NS(ticket=3, symbol="EURUSD"),
        NS(ticket=3, symbol="GBPUSD"),
        NS(ticket=3, symbol="XAUUSD")]) == 3
    # Identical foreign duplicate is one slot.
    row = NS(ticket=3, symbol="EURUSD", direction=1,
             volume=0.04, sl=1.0, magic=0)
    assert _slot([], {}, [row, NS(**vars(row))]) == 1
    # Manual foreign + bot held counts toward the cap.
    assert _slot([1, 2], {}, [NS(ticket=3, magic=0)]) == 3


def test_runner_max_positions_synonym_twin_binds():
    r = object.__new__(MT5Runner)
    r.guards = NS(cfg=NS(max_positions=3, max_position=1))
    assert r._max_positions() == 1
    r = object.__new__(MT5Runner)
    r.guards = NS(cfg=NS(max_positions=3, position_cap=2))
    assert r._max_positions() == 2
    r = object.__new__(MT5Runner)
    r.guards = NS(cfg=NS(max_positions=3))
    assert r._max_positions() == 3


# ------------------------------------------------- executor friction
@pytest.mark.parametrize("tick", [
    NS(ask=3700.0, bid=3700.0),          # zero spread
    NS(ask=3699.0, bid=3700.0),          # crossed
    NS(ask=3700.5, bid=3700.0, spread=5.0),   # wide twin
    NS(ask=3700.5, bid=3700.0, spread=float("nan")),
])
def test_executor_friction_unmeasurable_or_twin(tick):
    refusal = MT5Executor._friction_refusal(tick, 3700.0, 3690.0)
    assert refusal is not None and refusal.ok is False
    assert refusal.reason_code == "risk.friction"


def test_executor_friction_honest_boundary():
    # Exactly 0.10 passes; a Fraction hair over refuses.
    assert MT5Executor._friction_refusal(
        NS(ask=3701.0, bid=3700.0), 3700.0, 3690.0) is None
    hair = MT5Executor._friction_refusal(
        NS(ask=Fraction(3701) + Fraction(1, 10 ** 9),
           bid=Fraction(3700)), 3700.0, 3690.0)
    assert hair is not None and "alive" in hair.message
    assert MT5Executor._friction_refusal(
        NS(ask=3700.5, bid=3700.0, spread=0.5),
        3700.0, 3690.0) is None
