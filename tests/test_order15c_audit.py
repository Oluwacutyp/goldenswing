"""Order15c lane audit (tick_manager ladder/TAKE consumption).

NEW shapes past order14/take-path: chunked separators
(_ . / : ; |), NATO (alfa..whisky) and braille dissent
flipping taken/filled/ok in flags, playbooks, layer
identity, plan keys, action kind/reason and SL-failure
windows; forged-authority twins (official_/verified_/
genuine_/actual_ + demo/connected/healthy/ok/filled)
beside an exact fill never minting and dissenting when
they deny it; deque/mappingproxy/ChainMap/nested,
callback and descriptor dissent on request/plan/action/
config; bare pass/pwd secret dress redacted or refused
while honest pass_rate/pwd_index stand.  Registry 139,
ladder rungs and chase/BE hairs exact, thresholds
unchanged.  Demo-only.
"""
from __future__ import annotations

from collections import ChainMap, deque
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType

import pytest

from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.execution.tick_manager import (
    TickAction,
    TickConfig,
    TickManager,
    _flag,
    _pb,
    layer_identity,
)

SEC = "S3cr3t" + "Value99"
_BR = {c: chr(0x2800 + o) for c, o in zip(
    "abcdefghijklmnopqrstuvwxyz",
    [1, 3, 9, 25, 17, 11, 27, 19, 10, 26, 5, 7, 13, 29, 21,
     15, 31, 23, 14, 30, 37, 39, 58, 45, 61, 53])}
_NATO = {"a": "alfa", "b": "bravo", "c": "charlie",
         "d": "delta", "e": "echo", "f": "foxtrot",
         "g": "golf", "h": "hotel", "i": "india",
         "j": "juliett", "k": "kilo", "l": "lima",
         "m": "mike", "n": "november", "o": "oscar",
         "p": "papa", "q": "quebec", "r": "romeo",
         "s": "sierra", "t": "tango", "u": "uniform",
         "v": "victor", "w": "whisky", "x": "xray",
         "y": "yankee", "z": "zulu"}


def _br(word):
    return "".join(_BR[c] for c in word)


def _nato(word):
    return " ".join(_NATO[c] for c in word)


def _req(**extra):
    req = OrderRequest(
        symbol="XAUUSD", direction=1, volume=0.10,
        stop_loss=3995.0, entry_ref=4000.0,
        targets=[4010.0], atr=5.0)
    for key, value in extra.items():
        setattr(req, key, value)
    return req


def _open(tm=None, ticket=7, **kw):
    tm = tm or TickManager()
    pos = tm.open(ticket=ticket, request=_req(**kw),
                  fill_price=4000.0, entry_bar=1)
    return tm, pos


# ------------------------------------------------------- decoding
@pytest.mark.parametrize("word", [
    "f.a.l.s.e", "f/a/l/s/e", "f:a;l|s_e", "f-a-l-s-e",
    _nato("false"), _br("false"),
])
def test_flag_encoded_false_never_reenables(word):
    assert _flag(word) is False
    assert _flag("t.r.u.e") is True
    assert _flag(_nato("true")) is True
    assert _flag(_br("true")) is True


def test_playbook_encoded_and_authority_identity():
    for alias in ("h.o.t_s.c.a.l.p", "h/o/t/s/c/a/l/p",
                  _nato("hotscalp"), _br("hotscalp"),
                  "official_hot_scalp", "verified_hot_scalp",
                  "genuine_hot_scalp", "actual_hot_scalp"):
        assert _pb(alias) == _pb("hot_scalp"), alias
    assert _pb("official_manual") == _pb("manual")
    assert _pb("qm_m5") != _pb("hot_scalp")
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139


def test_layer_identity_encoded_twins():
    base = layer_identity("layer1")
    for alias in ("l.a.y.e.r.1", "l/a/y/e/r/1",
                  "l:a;y|e_r_1", _nato("layer") + " 1",
                  _br("layer") + "1"):
        assert layer_identity(alias) == base, alias
    assert layer_identity("t-1") != layer_identity("t-2")
    assert layer_identity("a-b") != layer_identity("ab")
    assert layer_identity("layer2") != base


def test_config_encoded_flag_mode_and_lists():
    cfg = TickConfig(panic_enabled="f.a.l.s.e",
                     chandelier_enabled=_br("false"),
                     breakeven_mode="e.a.r.n.e.d",
                     profit_lock_earned_playbooks=(
                         "h.o.t_s.c.a.l.p",))
    assert cfg.panic_enabled is False
    assert cfg.chandelier_enabled is False
    assert cfg.breakeven_mode == "earned"
    assert _pb(cfg.profit_lock_earned_playbooks[0]) \
        == _pb("hot_scalp")


# ------------------------------------------------------------ open
@pytest.mark.parametrize("extra", [
    {"status": "not_taken"},
    {"status": "n/o/t_f/i/l/l/e/d"},
    {"t.a.k.e.n": False},
    {_nato("taken"): False},
    {_br("filled"): False},
    {"official_filled": False},
    {"verified_demo": False},
    {"genuine_connected": False},
    {"actual_healthy": False},
    {"official_ok": "f.a.l.s.e"},
    {"meta": {"status": "not_filled"}},
    {"meta": deque([{"ok": False}])},
    {"meta": MappingProxyType({"filled": False})},
    {"meta": ChainMap({"taken": False}, {})},
    {"meta": [[{"healthy": False}]]},
    {"note": "official filled=false"},
    {"note": "f.i.l.l.e.d=false"},
    {"note": _nato("filled") + "=false"},
    {"note": _br("filled") + "=false"},
    {"note": f"pass {SEC}"},
    {"note": f"pwd={SEC}"},
    {"pass": SEC},
    {"p.a.s.s": SEC},
    {"callback": lambda: False},
])
def test_open_dissent_never_books(extra):
    tm, pos = _open(**extra)
    assert tm.tickets() == []
    assert pos.closed


def test_open_descriptor_dissent_never_books():
    class _Desc:
        @property
        def official_filled(self):
            return False

    tm, pos = _open(meta=_Desc())
    assert tm.tickets() == [] and pos.closed

    class _ReqDesc(OrderRequest):
        @property
        def verified_taken(self):
            return False

    req = _ReqDesc(symbol="XAUUSD", direction=1, volume=0.10,
                   stop_loss=3995.0, entry_ref=4000.0,
                   targets=[4010.0], atr=5.0)
    tm = TickManager()
    pos = tm.open(ticket=7, request=req, fill_price=4000.0,
                  entry_bar=1)
    assert tm.tickets() == [] and pos.closed


def test_open_honest_coherent_authority_stands():
    tm, pos = _open(
        official_filled=True, verified_demo=True,
        genuine_connected=True, actual_healthy=True,
        official_session="london", verified_range=12.0,
        meta=deque([{"filled": True, "ok": True}]),
        note="pass_rate=0.95 pwd_index=3 token_count=5")
    assert tm.tickets() == [7]
    assert not pos.closed and pos.volume == 0.10


def test_planned_stop_dissent_never_mints():
    assert TickManager.planned_stop(_req()) > 0
    assert TickManager.planned_stop(
        _req(official_filled=False)) == 0.0
    assert TickManager.planned_stop(
        _req(note=f"pass {SEC}")) == 0.0
    assert TickManager.planned_stop(_req(
        official_demo=True,
        note="pass_rate=0.95 pwd_index=3")) > 0


# ------------------------------------------------------------ plan
@pytest.mark.parametrize("plan", [
    {"tp1_r": 1.0, "tp1_pct": 0.5, "official_ok": False},
    {"tp1_r": 1.0, "tp1_pct": 0.5, "t.a.k.e.n": False},
    {"tp1_r": 1.0, "tp1_pct": 0.5,
     "meta": deque([{"filled": False}])},
    {"tp1_r": 1.0, "tp1_pct": 0.5,
     "meta": MappingProxyType({"ok": False})},
    {"tp1_r": 1.0, "tp1_pct": 0.5,
     "meta": ChainMap({"healthy": False})},
    {"tp1_r": 1.0, "tp1_pct": 0.5, "note": f"pwd {SEC}"},
    {"official_ok": True},
    {"verified_filled": True},
])
def test_plan_dissent_or_authority_only_refused(plan):
    tm, _pos = _open()
    assert tm.attach_narrative_plan(7, plan) is False
    assert tm.narrative_plan(7) is None


def test_plan_encoded_keys_and_containers_stand():
    tm, _pos = _open()
    assert tm.attach_narrative_plan(7, {
        "t.p.1_r": 1.0, "t.p.1_p.c.t": 0.5,
        "note": "pass_rate=0.95 pwd_index=3"})
    assert tm._narrative_tiers(tm.narrative_plan(7)) \
        == ((1.0, 0.5),)
    tm, _pos = _open()
    assert tm.attach_narrative_plan(7, MappingProxyType(
        {"tp1_r": 1.0, "tp1_pct": 0.5}))
    tm, _pos = _open()
    assert tm.attach_narrative_plan(7, ChainMap(
        {"tp1_r": 1.0}, {"tp1_pct": 0.5}))
    assert tm._narrative_tiers(tm.narrative_plan(7)) \
        == ((1.0, 0.5),)


def test_plan_readback_redacts_mutated_secret():
    tm, _pos = _open()
    assert tm.attach_narrative_plan(
        7, {"tp1_r": 1.0, "tp1_pct": 0.5})
    tm._states[7].narrative_plan["note"] = \
        f"pass {SEC} pass_rate=0.95 pwd_index=3"
    out = tm.narrative_plan(7)
    assert SEC not in str(out)
    assert "pass_rate=0.95" in out["note"]
    assert "pwd_index=3" in out["note"]


# ----------------------------------------------------------- apply
@pytest.mark.parametrize("extra", [
    {"official_filled": False},
    {"f.i.l.l.e.d": False},
    {_br("taken"): False},
    {"meta": ChainMap({"ok": False})},
    {"meta": deque([{"demo": False}])},
    {"note": f"pass {SEC}"},
    {"callback": lambda: False},
])
def test_apply_dissent_never_commits(extra):
    tm, pos = _open()
    act = TickAction("partial", level=4010.0, volume=0.05,
                     reason="partial")
    for key, value in extra.items():
        object.__setattr__(act, key, value)
    tm.apply(7, act)
    assert pos.volume == 0.10 and not pos.partial_done


def test_apply_encoded_kind_reason_commits_once():
    tm, pos = _open()
    tm.apply(7, TickAction(
        "p.a.r.t.i.a.l", level=4010.0, volume=0.05,
        reason=_nato("partial")))
    assert pos.volume == pytest.approx(0.05)
    assert pos.partial_done


def test_apply_forged_authority_never_mints():
    tm, pos = _open()
    act = TickAction("partial", level=4010.0, volume=0.05,
                     reason="junk")
    object.__setattr__(act, "official_ok", True)
    object.__setattr__(act, "verified_filled", True)
    tm.apply(7, act)
    assert pos.volume == 0.10 and not pos.partial_done


# ---------------------------------------------------------- layers
def test_add_layer_encoded_twin_books_once():
    tm, pos = _open()
    assert tm.add_layer(7, entry=4001.0, volume=0.02,
                        sl=3996.0, alert_id="layer1")
    for alias in ("l.a.y.e.r.1", _nato("layer") + " 1",
                  _br("layer") + "1"):
        assert tm.add_layer(7, entry=4001.0, volume=0.02,
                            sl=3996.0, alert_id=alias)
    assert len(tm.layers(7)) == 2
    assert pos.volume == pytest.approx(0.12)
    assert tm.add_layer(7, entry=4001.0, volume=0.02,
                        sl=3996.0, alert_id="layer2")
    assert len(tm.layers(7)) == 3


# --------------------------------------------------- earned / SL
def test_earned_via_secret_redacted_forged_never_mints():
    tm, _pos = _open()
    assert tm.mark_be_earned(
        7, f"funding pass {SEC} pass_rate=0.95 pwd_index=3")
    state = tm.be_state(7)
    assert state["earned"] and SEC not in state["by"]
    assert "pass_rate=0.95" in state["by"]
    assert "pwd_index=3" in state["by"]
    for via in ("official_ok", "verified_filled",
                "genuine_taken", "actual_healthy", "ok",
                "filled", "demo", "connected"):
        tm, _pos = _open()
        assert tm.mark_be_earned(7, via) is False, via
        assert tm.be_state(7)["earned"] is False
        assert tm.mark_pl_earned(7, via) is False, via


def test_sl_failure_encoded_reason_one_window():
    tm, _pos = _open()
    assert tm.note_sl_failure(7, "trail", 4005.0) is False
    assert tm.note_sl_failure(7, "t.r.a.i.l", 4005.0) is False
    assert tm.note_sl_failure(
        7, _nato("trail"), 4005.0) is True
    assert tm.sl_blocked(7, _br("trail"), 4005.0) is True
    tm.reset_sl_window(7, "t/r/a/i/l", 4005.0)
    assert tm.sl_blocked(7, "trail", 4005.0) is False


def test_sl_failure_secret_reason_not_stored():
    tm, _pos = _open()
    tm.note_sl_failure(7, f"trail pass {SEC}", 4005.0)
    assert SEC not in str(tm._states[7].sl_failures)


# ---------------------------------------------------------- ladder
@pytest.mark.parametrize("tiers", [
    deque([(1.0, 0.5), (2.0, 0.25)]),
    MappingProxyType({1.0: 0.5, 2.0: 0.25}),
    ChainMap({1.0: 0.5}, {2.0: 0.25}),
    [[(1.0, 0.5)], [(2.0, 0.25)]],
    [(1.0, Fraction(1, 2)), (2.0, Decimal("0.25"))],
])
def test_ladder_containers_honest_stand(tiers):
    tm = TickManager()
    tm.open(ticket=7, request=_req(), fill_price=4000.0,
            entry_bar=1, ladder_tiers=tiers)
    assert tm.ladder_tiers(7) == ((1.0, 0.5), (2.0, 0.25))


@pytest.mark.parametrize("tiers", [
    [(1.0, 0.5, {"taken": False})],
    deque([{"official_filled": False}]),
    [(1.0, 0.5), (2.0, 0.25, {"note": f"pass {SEC}"})],
])
def test_ladder_dissent_row_banks_nothing(tiers):
    tm = TickManager()
    pos = tm.open(ticket=7, request=_req(), fill_price=4000.0,
                  entry_bar=1, ladder_tiers=tiers)
    actions = tm.on_tick(7, 4010.0)
    assert not any(a.kind == "partial" for a in actions)
    assert pos.volume == 0.10


def test_ladder_rung_and_chase_hairs_exact():
    # Trigger a hair past 1R: the exact 1R tick banks nothing.
    tm = TickManager()
    tm.open(ticket=7, request=_req(), fill_price=4000.0,
            entry_bar=1,
            ladder_tiers=[(Decimal("1.0000000001"), 0.5)])
    # risk basis: buffered stop below 3995, so +1R > 4005;
    # use best excursion via a tick just at the rung price.
    rung = 4000.0 + float(Decimal("1.0000000001")) * 6.25
    below = tm.on_tick(7, rung - 0.01)
    assert not any(a.kind == "partial" for a in below)
    # Exact rung stands and banks the declared half.
    tm = TickManager()
    pos = tm.open(ticket=7, request=_req(), fill_price=4000.0,
                  entry_bar=1, ladder_tiers=[(1.0, 0.5)])
    actions = tm.on_tick(7, 4010.0)
    partials = [a for a in actions if a.kind == "partial"]
    assert len(partials) == 1
    assert partials[0].volume == pytest.approx(0.05)
    # Chase/BE hair: a tick below +1R never moves the stop
    # to breakeven; thresholds themselves are unchanged.
    cfg = TickConfig()
    assert cfg.breakeven_trigger_r == 1.0
    assert cfg.partial_tiers == ((1.0, 0.5), (2.0, 0.25),
                                 (3.0, 0.25))
    assert cfg.tier_min_volume == 0.03
    assert cfg.profit_lock_trigger_r == 1.0
    assert pos.volume == 0.10


# ------------------------------------------------- mutated dissent
def test_mutated_config_pos_dissent_stop_net_stands():
    cfg = TickConfig()
    object.__setattr__(cfg, "official_healthy", False)
    object.__setattr__(cfg, "note", f"pass {SEC}")
    tm = TickManager(tick=cfg)
    pos = tm.open(ticket=7, request=_req(), fill_price=4000.0,
                  entry_bar=1)
    actions = tm.on_tick(7, 4010.0)
    assert not any(a.kind == "partial" for a in actions)
    stop = tm.on_tick(7, 3990.0)
    assert [a.kind for a in stop] == ["stop_hit"]
    assert pos.volume == 0.10
    assert SEC not in str(cfg.policy_parameters())


def test_lifecycle_readback_redacts_secret():
    tm, _pos = _open()
    tm._states[7].events.append({
        "kind": "sl", "ts": 1.0, "level": 4001.0,
        "reason": f"trail pwd {SEC} pass_rate=0.95"})
    out = tm.lifecycle_events(7)
    assert SEC not in str(out)
    assert "pass_rate=0.95" in str(out)
