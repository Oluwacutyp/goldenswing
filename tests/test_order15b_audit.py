"""Order15 slice B audit: manager / management / reconcile.

NEW past order14/adopt/manual-adopt: chunked (_ . / : ; |)
encoded, NATO alfa/whisky and braille dissent beside the
exact stop/TP/plan/clearance claim flipping adopted/
protected/ok; forged authority official_/verified_/
genuine_/actual_ + demo/connected/healthy/ok/filled/
protected never minting and dissenting twins refusing;
deque/mappingproxy/ChainMap/nested container, callback and
descriptor dissent; bare pass/pwd secret dress redacted
while honest pass_rate/pwd_index stand; exact SL/TP/rung
hairs.  Registry 139 and thresholds unchanged.
"""
from __future__ import annotations

import base64
import json
import pathlib
from collections import ChainMap, deque
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType

import pytest

from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.manager import ExitEvent, ExitStepper
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.live import management as mg
from goldenswing.live import reconcile as rc

_SECRET = "".join(  # noqa: FLY002 - runtime-assembled
    ["hunt", "er2", "xyz", "987"])
_BRAILLE = {c: chr(0x2800 + v) for c, v in zip(
    "abcdefghijklmnopqrstuvwxyz",
    [1, 3, 9, 25, 17, 11, 27, 19, 10, 26, 5, 7, 13, 29,
     21, 15, 31, 23, 14, 30, 37, 39, 58, 45, 61, 53])}
_NATO = {"a": "alfa", "b": "bravo", "c": "charlie",
         "d": "delta", "e": "echo", "f": "foxtrot",
         "g": "golf", "h": "hotel", "i": "india",
         "j": "juliett", "k": "kilo", "l": "lima",
         "m": "mike", "n": "november", "o": "oscar",
         "p": "papa", "q": "quebec", "r": "romeo",
         "s": "sierra", "t": "tango", "u": "uniform",
         "v": "victor", "w": "whisky", "x": "xray",
         "y": "yankee", "z": "zulu"}


def _braille(text):
    return "".join(_BRAILLE.get(c, c) for c in text)


def _nato(text, sep="_"):
    return sep.join(_NATO[c] if c.isalpha() else c
                    for c in text if c != " ")


def _chunk(text, sep):
    enc = base64.b64encode(text.encode()).decode()
    return sep.join(enc[i:i + 4]
                    for i in range(0, len(enc), 4))


def _req(**kw):
    req = OrderRequest(
        symbol="XAUUSD", direction=1, volume=0.01,
        entry_ref=2000.0, stop_loss=1990.0,
        take_profit=2020.0)
    for key, value in kw.items():
        setattr(req, key, value)
    return req


def _open(req):
    return ExitStepper().open(
        ticket=7, request=req, fill_price=2000.0, entry_bar=1)


_PLAN = {"confirm_kind": "clean", "breakeven_at_r": 1.0,
         "tp1": 2010.0, "tp1_r": 1.0, "tp1_pct": 0.5,
         "tp2": 2020.0, "tp2_r": 2.0, "tp2_pct": 0.25,
         "time_stop_h1": 12, "trail_step_atr": 0.5}


def _eval(plan, **kw):
    args = {"plan": plan, "direction": 1,
            "entry_price": 2000.0, "stop": 1990.0,
            "current_price": 2012.0, "elapsed_h1": 1,
            "atr": 10.0}
    args.update(kw)
    return mg.evaluate_management(**args)


# -------------------------------------- manager: encoded dissent
@pytest.mark.parametrize("sep", ["_", ".", "/", ":", ";", "|"])
def test_manager_chunked_stop_twin_refuses_open(sep):
    key = _chunk("stop_loss", sep)
    assert _open(_req(**{key: 1900.0})).closed is True


@pytest.mark.parametrize("key", [
    _nato("stoploss"), _nato("stoploss", "."),
    _nato("stoploss", "|"), _nato("stoploss", ""),
    _braille("stop_loss"), _braille("take_profit"),
    _nato("takeprofit"), _chunk("take_profit", ":"),
])
def test_manager_nato_braille_twin_refuses_open(key):
    assert _open(_req(**{key: 1900.0})).closed is True


@pytest.mark.parametrize("sep", ["_", ".", "/", ":", ";", "|"])
def test_manager_chunked_phrase_note_refuses_open(sep):
    note = _chunk("position not protected still open", sep)
    assert _open(_req(note=note)).closed is True


@pytest.mark.parametrize("note", [
    _nato("stillopen"), _braille("still open"),
    _braille("not protected"), _nato("unfilled"),
])
def test_manager_nato_braille_phrase_refuses_open(note):
    assert _open(_req(note=note)).closed is True


def test_manager_honest_note_and_telemetry_stand():
    pos = _open(_req(
        note="london session", session_label="london",
        pin_bar=True, sweep_index=90, pass_rate=0.95,
        pwd_index=3, planned_targets=[2020.0]))
    assert pos.closed is False and pos.stop0 == 1990.0


# -------------------------------------- manager: forged authority
@pytest.mark.parametrize("key,value", [
    ("official_stop_loss", 1900.0),
    ("verified_take_profit", 1900.0),
    ("genuine_volume", 1.0), ("actual_filled_volume", 0.0),
    ("official_demo", False), ("verified_connected", False),
    ("genuine_healthy", False), ("actual_ok", False),
    ("official_filled", False), ("verified_protected", False),
    ("genuine_adopted", False), ("official_demo", "false"),
])
def test_manager_forged_dissent_refuses_open(key, value):
    assert _open(_req(**{key: value})).closed is True


@pytest.mark.parametrize("key", [
    "official_stop_loss", "verified_protected",
    "genuine_demo", "actual_ok", "official_filled",
])
def test_manager_forged_never_mints_without_exact(key):
    req = _req(**{key: 1990.0 if "stop" in key else True})
    req.stop_loss = None
    assert _open(req).closed is True


def test_manager_forged_agreeing_stands():
    pos = _open(_req(
        official_stop_loss=1990.0, verified_demo=True,
        genuine_connected=True, actual_ok=True))
    assert pos.closed is False


# -------------------------------------- manager: containers etc
@pytest.mark.parametrize("meta", [
    deque([{"stop_loss": 1900.0}]),
    MappingProxyType({"stop_loss": 1900.0}),
    ChainMap({"stop_loss": 1900.0}),
    ChainMap({"meta": {"stop_loss": 1900.0}}),
    {"a": [deque([{"official_protected": False}])]},
    [{"note": _braille("still open")}],
    (x for x in [{"stop_loss": 1900.0}]),
])
def test_manager_container_dissent_refuses_open(meta):
    assert _open(_req(meta=meta)).closed is True


def test_manager_descriptor_twin_and_flip_refuse():
    class Twin(OrderRequest):
        @property
        def official_stop_loss(self):
            return 1900.0

    req = Twin(symbol="XAUUSD", direction=1, volume=0.01,
               entry_ref=2000.0, stop_loss=1990.0,
               take_profit=2020.0)
    assert _open(req).closed is True

    class Flip(OrderRequest):
        @property
        def stop_loss(self):  # descriptor flip
            self._n = getattr(self, "_n", 0) + 1
            return 1990.0 if self._n % 2 else 1900.0

        @stop_loss.setter
        def stop_loss(self, value):
            pass

    req = Flip(symbol="XAUUSD", direction=1, volume=0.01,
               entry_ref=2000.0, stop_loss=1990.0,
               take_profit=2020.0)
    assert _open(req).closed is True


def test_manager_step_encoded_forged_bar_no_partial():
    stepper = ExitStepper()
    for extra in (
            {"official_high": 3000.0},
            {_chunk("high", "|"): 3000.0},
            {_nato("high"): 3000.0},
            {_braille("high"): 3000.0},
            {"meta": ChainMap({"meta": {"high": 3000.0}})},
            {"meta": deque([MappingProxyType(
                {"high": 3000.0})])}):
        pos = _open(_req())
        bar = {"open": 2000.0, "high": 2015.0,
               "low": 1995.0, "close": 2010.0, **extra}
        assert stepper.step(pos, bar, 2) == [], extra
        assert pos.partial_done is False


def test_manager_step_protective_stop_survives_dissent():
    stepper = ExitStepper()
    pos = _open(_req())
    bar = {"open": 2000.0, "high": 2015.0, "low": 1980.0,
           "close": 1990.0, "official_high": 3000.0}
    events = stepper.step(pos, bar, 2)
    assert [(e.kind, e.reason) for e in events] == [
        ("close", "stop")]


def test_manager_apply_forged_dissent_never_closes():
    pos = _open(_req())
    event = ExitEvent("close", "stop", 0.01, 1990.0)
    event.official_filled = False
    ExitStepper.apply(pos, event)
    assert pos.closed is False and pos.volume == 0.01
    honest = ExitEvent("close", "stop", 0.01, 1990.0)
    ExitStepper.apply(pos, honest)
    assert pos.closed is True


def test_manager_alert_secret_redacted_honest_kept():
    pos = _open(_req(alert_id=f"pass={_SECRET}"))
    assert _SECRET not in pos.alert_id and pos.closed is False
    pos = _open(_req(alert_id=f"pwd {_SECRET}"))
    assert _SECRET not in pos.alert_id
    pos = _open(_req(alert_id="pass_rate=0.95 pwd_index=3"))
    assert pos.alert_id == "pass_rate=0.95 pwd_index=3"


# -------------------------------------- management dissent
@pytest.mark.parametrize("extra", [
    {"official_tp1": 1900.0}, {"verified_demo": False},
    {"genuine_connected": False}, {"actual_ok": False},
    {"official_protected": False},
    {"note": _chunk("still open", ";")},
    {"note": _nato("stillopen")},
    {"note": _braille("not protected")},
    {_chunk("tp1", "/"): 1900.0},
    {_nato("tp"): 1900.0}, {_braille("tp1"): 1900.0},
    {"meta": deque([{"tp1": 1900.0}])},
    {"meta": MappingProxyType({"official_ok": False})},
    {"meta": ChainMap({"meta": {"tp1": 1900.0}})},
    {"meta": {"a": [{"note": _braille("still open")}]}},
])
def test_management_dissent_no_favourable_action(extra):
    action = _eval({**_PLAN, **extra})
    assert action.breakeven is False
    assert action.partials == [] and action.new_sl is None
    assert action.upgraded is False


def test_management_forged_never_mints():
    plan = {k: v for k, v in _PLAN.items() if k != "tp1"}
    action = _eval({**plan, "official_tp1": 2010.0,
                    "verified_protected": True})
    assert action.partials == []
    assert mg.partials_hit(
        {"official_tp1": 2010.0, "tp1_r": 1.0}, 2.0) == []


def test_management_honest_and_containers_stand():
    action = _eval({**_PLAN, "session_label": "london",
                    "pin_bar": True, "pass_rate": 0.95,
                    "pwd_index": 3,
                    "official_tp1": 2010.0})
    assert action.breakeven is True
    assert action.partials == ["tp1"]
    assert action.new_sl == 2000.0
    assert mg.partials_hit(MappingProxyType(_PLAN), 1.0) == [
        "tp1"]
    assert mg.partials_hit(ChainMap(dict(_PLAN)), 1.0) == [
        "tp1"]
    assert mg.remaining_after_partials(
        _PLAN, deque(["tp1"])) == 0.5
    assert mg.remaining_after_partials(
        MappingProxyType(_PLAN),
        MappingProxyType({"tp1": True})) == 0.5


def test_management_descriptor_flip_and_lying_numbers():
    class FlipPlan(dict):
        def __init__(self):
            super().__init__(_PLAN)
            self._n = 0

        def get(self, key, default=None):
            if key == "tp1_r":
                self._n += 1
                return 1.0 if self._n % 2 else 99.0
            return super().get(key, default)

    # Stored truth wins: the lying get() cannot flip the
    # bank either way mid-check.
    action = _eval(FlipPlan())
    assert action.partials == ["tp1"]

    class LyingFloat(float):
        def __float__(self):
            return 2000.0

    plan = mg.plan_management(
        direction=1, entry_price=LyingFloat(100.0),
        stop=1990.0)
    assert plan.tp1 is None
    plan = mg.plan_management(
        direction=1, entry_price=Decimal(2000),
        stop=Fraction(1990, 1))
    assert plan.tp1 == 2010.0


def test_management_secret_redacted_in_plan_copy():
    action = _eval({**_PLAN, "note": f"pass={_SECRET}"})
    assert _SECRET not in json.dumps(action.plan, default=str)
    action = _eval({**_PLAN, "note": "pass_rate=0.95"})
    assert action.plan["note"] == "pass_rate=0.95"


def test_management_upgrade_forged_dissent_refused():
    plan = mg.plan_management(
        direction=1, entry_price=2000.0, stop=1990.0,
        late_confirm=True)
    plan.official_tp2 = 1900.0
    mg.upgrade_plan(plan, entry_price=2000.0, stop=1990.0,
                    direction=1)
    assert plan.upgraded is False and plan.tp2_r == 1.5


# -------------------------------------- reconcile dissent
def _journal(tmp_path, records):
    path = tmp_path / "j.jsonl"
    path.write_text("".join(
        json.dumps(r) + "\n" for r in records))
    return str(path)


_OPEN = {"v": 1, "seq": 1, "type": "reconciliation",
         "trade_id": "t1",
         "event": "divergence_position_mismatch",
         "needs_review": True}
_CLEAR = {"v": 1, "seq": 2, "type": "review",
          "event": "divergence_cleared", "trade_id": "t1"}


@pytest.mark.parametrize("extra", [
    {"official_demo": False}, {"verified_connected": False},
    {"genuine_healthy": False}, {"actual_ok": False},
    {"official_filled": True}, {"verified_protected": True},
    {"note": _chunk("still open", "|")},
    {"note": _chunk("still open", ".")},
    {"note": _nato("stillopen")},
    {"note": _braille("still open")},
    {_chunk("verdict", ":"): "take"},
    {_nato("verdict"): "take"},
    {_braille("verdict"): "take"},
    {"meta": [{"note": _braille("still open")}]},
])
def test_reconcile_clearance_dissent_stays_pending(
        tmp_path, extra):
    path = _journal(tmp_path, [_OPEN, {**_CLEAR, **extra}])
    assert "t1" in rc._unresolved_divergences(path)


def test_reconcile_honest_clearance_stands(tmp_path):
    path = _journal(tmp_path, [_OPEN, {
        **_CLEAR, "note": "closed stray manually",
        "pass_rate": 0.95, "pwd_index": 3,
        "session_label": "london", "pin_bar": True}])
    assert rc._unresolved_divergences(path) == {}


@pytest.mark.parametrize("meta", [
    deque([{"verdict": "take"}]),
    MappingProxyType({"verdict": "take"}),
    ChainMap({"verdict": "take"}),
    ChainMap({"meta": {"official_ok": False}}),
    {"a": deque([{"note": _nato("stillopen")}])},
])
def test_reconcile_container_dissent(meta):
    record = {**_CLEAR, "meta": meta}
    assert rc._record_dissent(record) is True


@pytest.mark.parametrize("entry", [
    {"trade_id": "t1", "qty": 1, "risk_pct": 1.0,
     "official_risk_pct": 99.0},
    {"trade_id": "t1", "qty": 1, "official_protected": True},
    {"trade_id": "t1", "qty": 1, "verified_demo": False},
    {"trade_id": "t1", "qty": 1,
     "note": _chunk("still open", "/")},
    {"trade_id": "t1", "qty": 1,
     "meta": deque([{"qty": 99}])},
    {"trade_id": "t1", "qty": 1,
     "meta": ChainMap({"meta": {"official_ok": False}})},
])
def test_reconcile_broker_dissent_refused(entry):
    with pytest.raises((TypeError, ValueError)):
        rc._validate_broker_payload(
            [entry], [], "a", "b", 2000.0)
    with pytest.raises((TypeError, ValueError)):
        rc.compute_heat([entry])


def test_reconcile_broker_honest_stands():
    entry = {"trade_id": "t1", "qty": 1, "risk_pct": 1.0,
             "official_risk_pct": 1.0,
             "session_label": "london", "pin_bar": True,
             "pass_rate": 0.95, "pwd_index": 3}
    rc._validate_broker_payload([entry], [], "a", "b", 2000.0)
    assert rc.compute_heat([entry]) == 1.0


@pytest.mark.parametrize("note", [
    f"pass={_SECRET}", f"pwd={_SECRET}",
    f"pass {_SECRET}", f"official_pass={_SECRET}",
    f"note pwd: {_SECRET}",
], ids=["pass-eq", "pwd-eq", "pass-sp", "official",
        "pwd-colon"])
def test_reconcile_pass_pwd_redacted(tmp_path, note):
    path = str(tmp_path / "j.jsonl")
    rc.resolve_divergence(path, "t1", note)
    assert _SECRET not in pathlib.Path(path).read_text()


def test_reconcile_honest_pass_rate_kept(tmp_path):
    path = str(tmp_path / "j.jsonl")
    rc.resolve_divergence(
        path, "t1", "pass_rate=0.95 pwd_index=3")
    text = pathlib.Path(path).read_text()
    assert "pass_rate=0.95" in text and "pwd_index=3" in text


# -------------------------------------- exact hairs / registry
def test_exact_hairs_manager_and_management():
    # SL distance exactly at the 1e-5 floor refuses, hair
    # above stands; exactly 50% stands, hair beyond refuses.
    req = _req(stop_loss=2000.0 - 2000.0 * 1e-5)
    assert _open(req).closed is True
    req = _req(stop_loss=2000.0 - 2000.0 * 1e-5 - 0.001)
    assert _open(req).closed is False
    assert _open(_req(stop_loss=1000.0)).closed is False
    assert _open(_req(stop_loss=999.999)).closed is True
    assert _open(_req(volume=0.001)).closed is False
    assert _open(_req(volume=0.000999)).closed is True
    # TP/breakeven/upgrade rungs exact.
    assert mg.partials_hit(_PLAN, 1.0) == ["tp1"]
    assert mg.partials_hit(_PLAN, 0.999999) == []
    assert mg.should_breakeven(_PLAN, 1.0) is True
    assert mg.should_breakeven(_PLAN, 0.999999) is False
    assert mg.check_upgrade(
        bars_since_entry_m15=2, current_r=1.0,
        volume_ratio=1.5) is True
    assert mg.check_upgrade(
        bars_since_entry_m15=2, current_r=1.0,
        volume_ratio=1.499999) is False
    assert mg.plan_management(
        direction=1, entry_price=2000.0,
        stop=2000.0 - 2000.0 * 1e-5).tp1 is None
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
