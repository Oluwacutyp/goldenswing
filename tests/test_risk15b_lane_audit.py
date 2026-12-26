"""Risk round15 slice B: friction/desk/book consumption.

Failing-first beyond risk14b/exec15: chunked encoded dissent
seamed by _ . / : ; | (b64/hex/b32/b32hex), NATO alfa/whisky,
separated braille, forged official_/verified_/genuine_/
actual_ + connected/healthy/ok/filled/confirmed/demo twins
(never mint pass/LOW/zero counts), container stored dissent
(deque/mappingproxy/ChainMap), callback/descriptor tamper,
bare pass/pwd redacted with honest pass_rate/pwd_index
preserved, exact hairs at 0.10/count caps.  Invariants:
max_positions 3, max_consecutive_losses 6, friction
spread/stop > 0.10 refuses with the setup alive.  Honest
shapes and registry 139 stand; secrets runtime-assembled.
"""
import base64
import collections
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType
from types import SimpleNamespace as NS

import pytest
from test_risk11b_lane_audit import _alert, _Exec, _handler, _pend, _pos

from goldenswing.alerts.callbacks import AlertAction
from goldenswing.execution.consolidated_desk import (
    DeskProposal,
    OpportunityLedger,
    classify_trade_risk,
)
from goldenswing.execution.executor import Position
from goldenswing.execution.friction_gate import (
    FrictionAssessment,
    assess_entry_friction,
)
from goldenswing.execution.mt5 import MT5Executor
from goldenswing.execution.mt5_runner import MT5Runner
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.live.posture import loss_ladder

SECRET = "".join(chr(c) for c in (
    104, 117, 110, 116, 101, 114, 50, 45, 115, 101, 99,
    114, 101, 116, 45, 120, 57))
_BRAILLE = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵")
_SEPS = ("_", ".", "/", ":", ";", "|")


def _chunk(text, sep, n=4):
    return sep.join(text[i:i + n]
                    for i in range(0, len(text), n))


def _dress(word):
    raw = word.encode()
    forms = (base64.b64encode(raw).decode(), raw.hex(),
             base64.b32encode(raw).decode(),
             base64.b32hexencode(raw).decode())
    out = []
    for sep in _SEPS:
        out.append(_chunk(forms[0], sep))
        out.append(_chunk(forms[1], sep, 2))
        out.append(_chunk(forms[2], sep))
        out.append(_chunk(forms[3], sep))
    return out


def _pass(detail):
    return FrictionAssessment(
        refused=False, spread_price=0.5, stop_distance=10.0,
        ratio=0.05, detail=detail)


# ---------------------------------------------------------- friction
@pytest.mark.parametrize("detail", _dress("refused"))
def test_friction_chunked_separators_refuse(detail):
    assert _pass(detail).refused is True


@pytest.mark.parametrize("detail", [
    # NATO alfa / whisky spellings of dissent.
    "alfa victor oscar india delta",
    "spread whisky india delta echo",
    "alfa-victor-oscar-india-delta this trade",
    "whisky.india.delta.echo spread",
    # Separated braille cells.
    " ".join("refused".translate(_BRAILLE)),
    ".".join("refused".translate(_BRAILLE)),
    "/".join("refused".translate(_BRAILLE)),
    ":".join("refused".translate(_BRAILLE)),
    ";".join("halted".translate(_BRAILLE)),
    "|".join("refused".translate(_BRAILLE)),
    "_".join("refused".translate(_BRAILLE)),
])
def test_friction_nato_alfa_whisky_braille_separated(detail):
    assert _pass(detail).refused is True


@pytest.mark.parametrize("detail", [
    f"{pre}_{word}" for pre in
    ("official", "verified", "genuine", "actual")
    for word in ("connected", "healthy", "ok", "filled",
                 "confirmed", "demo")] + [
    "official ok", "verified-healthy", "genuine.filled",
    "actual:confirmed", "officialdemo", "verifiedok"])
def test_friction_forged_authority_never_passes(detail):
    assert _pass(detail).refused is True


def test_friction_bare_pass_pwd_redacted_honest_kept():
    for detail in ("pass", "pwd", "pass:", f"pass {SECRET}",
                   f"pwd={SECRET}"):
        a = _pass(detail)
        assert a.refused is True, detail
        assert SECRET not in a.detail
        assert "pass" not in a.detail and "pwd" not in a.detail
    for detail in ("pass_rate 0.87", "pwd_index 3",
                   ("friction ok: spread 0.50 / stop 10.00"
                    " = 0.050")):
        a = _pass(detail)
        assert a.refused is False, detail
        assert detail.split()[0] in a.detail


def test_friction_exact_hair_and_alive():
    ok = assess_entry_friction(
        entry=3700.0, stop=3690.0, spread_price=1.0)
    assert ok.refused is False and ok.ratio == 0.10
    hair = assess_entry_friction(
        entry=3700.0, stop=3690.0,
        spread_price=Fraction(1000001, 1000000))
    assert hair.refused is True and "alive" in hair.detail


# -------------------------------------------------------------- desk
def _proposal(**kw):
    base = {
        "playbook": "qm_m5", "direction": 1, "entry": 3700.0,
        "stop": 3690.0, "tp1": 3720.0, "htf_agrees": True,
        "is_first_test": True, "opposing_zone": "GREEN",
        "in_killzone": True}
    base.update(kw)
    return DeskProposal(**base)


def test_desk_forged_count_twins_bind():
    for key, value, factor in (
            ("official_consecutive_losses", 6,
             "losing_streak"),
            ("verified_open_positions", 3, "concentration"),
            ("genuine_loss_streak", 6, "losing_streak"),
            ("actual_open_position_count", 3,
             "concentration"),
            # Forged zero never mints LOW over a real count.
            ("official_consecutive_losses", 0,
             "losing_streak")):
        p = _proposal(consecutive_losses=6
                      if value == 0 else 0, open_positions=0)
        setattr(p, key, value)
        out = classify_trade_risk(p)
        assert factor in out.factors, (key, out)
        assert out.risk_class != "LOW"


@pytest.mark.parametrize("key", [
    f"{pre}_{word}" for pre in
    ("official", "verified", "genuine", "actual")
    for word in ("connected", "healthy", "ok", "filled",
                 "confirmed", "demo")] + ["pass", "pwd"])
def test_desk_forged_authority_never_low(key):
    p = _proposal(consecutive_losses=0, open_positions=0)
    setattr(p, key, SECRET if key in ("pass", "pwd") else True)
    out = classify_trade_risk(p)
    assert out.risk_class != "LOW", key
    assert SECRET not in out.reason


def test_desk_container_stored_dissent():
    metas = [
        collections.deque([{"consecutive_losses": 6}]),
        MappingProxyType({"consecutive_losses": 6}),
        collections.ChainMap({"open_positions": 3}),
        collections.deque(["refused"]),
        {"meta": collections.deque(
            [{"official_loss_streak": 6}])},
        collections.deque([("open_positions", 3)]),
    ]
    for meta in metas:
        p = _proposal()
        p.meta = meta
        out = classify_trade_risk(p)
        assert out.risk_class != "LOW", meta
    # Honest containers / honest names keep LOW.
    p = _proposal()
    p.meta = MappingProxyType({"pass_rate": 0.87,
                               "pwd_index": 3})
    assert classify_trade_risk(p).risk_class == "LOW"
    p = _proposal()
    p.pass_rate = 0.87
    p.pwd_index = 3
    assert classify_trade_risk(p).risk_class == "LOW"


def test_desk_encoded_count_twin_key():
    for key in _dress("loss_streak")[:8]:
        p = _proposal()
        setattr(p, key, 6)
        assert "losing_streak" in \
            classify_trade_risk(p).factors, key


def test_desk_outcome_forged_container_twins(tmp_path):
    led = OpportunityLedger(tmp_path / "l.jsonl")
    for i, extra in enumerate((
            {"official_result": "loss"},
            {"verified_pnl": -50.0},
            {"genuine_outcome": "loss"},
            {"actual_filled": True},
            {"official_connected": True},
            {"pass": SECRET},
            {"meta": collections.deque([{"pnl": -50.0}])},
            {"meta": MappingProxyType({"pnl": -50.0})},
            {"meta": collections.ChainMap({"pnl": -50.0})})):
        led._fold_outcome({
            "outcome_id": f"x{i}", "playbook": "qm_m5",
            "risk_class": "LOW", "result": "win", "r": 1.0,
            **extra})
        assert led.stats()["closed"] == 0, extra
    led._fold_outcome({
        "outcome_id": "ok", "playbook": "qm_m5",
        "risk_class": "LOW", "result": "win", "r": 1.0,
        "pass_rate": 0.87, "pwd_index": 3})
    assert led.stats()["closed"] == 1


# -------------------------------------------------------- loss ladder
@pytest.mark.parametrize("value", [
    MappingProxyType({"loss_streak": 6}),
    collections.ChainMap({"loss_streak": 6}),
    {"official_loss_streak": 6},
    {"verified_consecutive_losses": 6},
    {"genuine_losses": 6},
    {"actual_loss_streak": 6},
    collections.deque([{"result": "loss"}] * 6),
    {"meta": collections.deque([{"loss_streak": 6}])},
    {"meta": MappingProxyType({"loss_streak": 6})},
])
def test_loss_ladder_container_forged_counts(value):
    out = loss_ladder(value)
    assert out.consecutive_losses == 6
    assert out.cooldown is True


def test_loss_ladder_honest_and_caps():
    assert loss_ladder(0).consecutive_losses == 0
    assert loss_ladder(2).cooldown is False
    assert loss_ladder(6).consecutive_losses == 6
    assert loss_ladder(
        MappingProxyType({"loss_streak": 0})
    ).consecutive_losses == 0
    assert loss_ladder(
        collections.deque([{"result": "win"}])
    ).consecutive_losses == 0


# ------------------------------------------------- callback book count
def _callback(tmp_path, positions=(), pendings=(), mut=None):
    ex = _Exec(positions=positions, pendings=pendings)
    if mut:
        mut(ex)
    h = _handler(tmp_path, ex)
    return ex, h.handle(AlertAction.EXECUTE, _alert())


def test_callback_honest_book_and_containers(tmp_path):
    # Base honest shape (exec15c factors=[] regression).
    ex, _out = _callback(
        tmp_path / "a", positions=[_pos(1), _pos(1), _pos(1)])
    assert len(ex.orders) == 1
    # Honest deque book counts its rows, no phantom cap.
    ex, _out = _callback(
        tmp_path / "b", positions=[_pos(1)],
        mut=lambda e: setattr(
            e, "positions",
            lambda symbol=None: collections.deque([_pos(1)])))
    assert len(ex.orders) == 1
    # Deque book at the cap refuses.
    ex, out = _callback(
        tmp_path / "c",
        mut=lambda e: setattr(
            e, "positions",
            lambda symbol=None: collections.deque(
                [_pos(1), _pos(2), _pos(3)])))
    assert ex.orders == [] and "max positions" in out
    # Manual + bot at cap (exact hair: 3 slots, no room).
    ex, out = _callback(
        tmp_path / "d", positions=[
            _pos(1, magic=0), _pos(2, magic=260101)],
        pendings=[_pend(3, magic=0)])
    assert ex.orders == [] and "max positions" in out


@pytest.mark.parametrize("key,value", [
    ("official_volume", 5.0), ("verified_sl", 0.0),
    ("genuine_lots", 5.0), ("actual_stop_loss", 0.0),
    ("official_connected", True), ("verified_healthy", True),
    ("genuine_ok", True), ("actual_filled", True),
    ("official_confirmed", True), ("verified_demo", True),
    ("official_open_positions", 3),
    ("verified_loss_streak", 6),
    ("pass", SECRET), ("pwd", SECRET)])
def test_callback_forged_row_twin_refuses(tmp_path, key, value):
    p = _pos(1)
    setattr(p, key, value)
    ex, out = _callback(tmp_path, positions=[p])
    assert ex.orders == [], key
    assert SECRET not in out


def test_callback_container_row_dissent(tmp_path):
    metas = [
        collections.deque([{"volume": 5.0, "sl": 0.0}]),
        MappingProxyType({"volume": 5.0}),
        collections.ChainMap({"sl": 0.0}),
        collections.deque(["refused"]),
        {"official_volume": 5.0},
    ]
    for i, meta in enumerate(metas):
        p = _pos(1)
        p.meta = meta
        ex, _out = _callback(tmp_path / str(i), positions=[p])
        assert ex.orders == [], meta
    p = _pos(1)
    p.pass_rate = 0.87
    p.pwd_index = 3
    ex, _out = _callback(tmp_path / "ok", positions=[p])
    assert len(ex.orders) == 1


def test_callback_descriptor_tamper_refuses(tmp_path):
    class Evil(Position):
        @property
        def sl(self):
            return 1990.0
    p = object.__new__(Evil)
    p.__dict__.update(
        ticket=1, symbol="XAUUSD", direction=1, volume=0.04,
        entry_price=2000.0, sl=0.0, tp=None, magic=0,
        alert_id="")
    ex, _out = _callback(tmp_path, positions=[p])
    assert ex.orders == []


def test_callback_encoded_row_twin_refuses(tmp_path):
    for i, key in enumerate(_dress("volume")[:6]):
        p = _pos(1)
        setattr(p, key, 5.0)
        ex, _out = _callback(tmp_path / str(i), positions=[p])
        assert ex.orders == [], key


# ---------------------------------------------------- runner counting
def _slot(tickets, pendings, foreign):
    r = object.__new__(MT5Runner)
    r.tick_manager = NS(tickets=lambda: tickets)
    r._pending_orders = pendings
    r._foreign_positions = foreign
    return r._open_slot_count()


def test_runner_container_book_counts():
    assert _slot([], {}, collections.deque(
        [NS(ticket=3), NS(ticket=4), NS(ticket=5)])) == 3
    assert _slot([], MappingProxyType(
        {3: NS(ticket=3, is_layer=False)}), []) == 1
    assert _slot([], collections.ChainMap(
        {3: NS(ticket=3, is_layer=False)}), []) == 1
    assert _slot([1, 2], {}, [NS(ticket=3, magic=0)]) == 3
    # Forged-twin duplicate rows are distinct exposure.
    assert _slot([], {}, [
        NS(ticket=3, official_volume=5.0), NS(ticket=3),
        NS(ticket=4)]) == 3
    row = NS(ticket=3, symbol="EURUSD", direction=1,
             volume=0.04, sl=1.0, magic=0)
    assert _slot([], {}, [row, NS(**vars(row))]) == 1


def test_runner_forged_cap_twin_binds():
    for kw, want in (
            ({"max_positions": 3, "official_max_positions": 1}, 1),
            ({"max_positions": 3, "verified_max_positions": 2}, 2),
            ({"max_positions": 3, "genuine_position_cap": 1}, 1),
            ({"max_positions": 3, "actual_max_position": 2}, 2),
            ({"max_positions": 3}, 3)):
        r = object.__new__(MT5Runner)
        r.guards = NS(cfg=NS(**kw))
        assert r._max_positions() == want, kw


# ------------------------------------------------- executor friction
@pytest.mark.parametrize("tick", [
    NS(ask=3700.5, bid=3700.0, genuine_spread=5.0),
    NS(ask=3700.5, bid=3700.0, actual_spread=5.0),
    NS(ask=3700.5, bid=3700.0, official_spread=5.0),
    NS(ask=3700.5, bid=3700.0, verified_spread=5.0),
    NS(ask=3700.5, bid=3700.0, official_connected=True),
    NS(ask=3700.5, bid=3700.0, verified_healthy=True),
    NS(ask=3700.5, bid=3700.0, genuine_ok=True),
    NS(ask=3700.5, bid=3700.0, actual_filled=True),
    NS(ask=3700.5, bid=3700.0, official_confirmed=True),
    NS(ask=3700.5, bid=3700.0, verified_demo=True),
    NS(ask=3700.5, bid=3700.0, **{"pass": SECRET}),
    NS(ask=3700.5, bid=3700.0, pwd=SECRET),
    NS(ask=3700.5, bid=3700.0,
       meta=collections.deque([{"spread": 5.0}])),
    NS(ask=3700.5, bid=3700.0,
       meta=MappingProxyType({"spread": 5.0})),
    NS(ask=3700.5, bid=3700.0,
       meta=collections.ChainMap({"spread": 5.0})),
])
def test_executor_friction_forged_container_twins(tick):
    refusal = MT5Executor._friction_refusal(tick, 3700.0, 3690.0)
    assert refusal is not None and refusal.ok is False
    assert refusal.reason_code == "risk.friction"
    assert SECRET not in refusal.message


def test_executor_friction_encoded_tick_twin():
    for key in _dress("spread")[:8]:
        tick = NS(ask=3700.5, bid=3700.0)
        setattr(tick, key, 5.0)
        refusal = MT5Executor._friction_refusal(
            tick, 3700.0, 3690.0)
        assert refusal is not None, key


def test_executor_friction_honest_boundary():
    assert MT5Executor._friction_refusal(
        NS(ask=3701.0, bid=3700.0), 3700.0, 3690.0) is None
    hair = MT5Executor._friction_refusal(
        NS(ask=Fraction(3701) + Fraction(1, 10 ** 9),
           bid=Fraction(3700)), 3700.0, 3690.0)
    assert hair is not None and "alive" in hair.message
    assert MT5Executor._friction_refusal(
        NS(ask=3700.5, bid=3700.0, spread=0.5,
           pass_rate=0.87, pwd_index=3),
        3700.0, 3690.0) is None
    assert MT5Executor._friction_refusal(
        NS(ask=3700.5, bid=3700.0,
           spread=Decimal("0.5")), 3700.0, 3690.0) is None


def test_registry_139():
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
