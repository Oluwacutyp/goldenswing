"""Order round14 slice C: adoption/lifecycle/partial states.

Beyond order13c: rot13/reversed/atbash/base32/base85/
ascii85/double-base64/hex-spaced/quoted-printable identity
twins armed/adopted twice (the named rot13/reversed
residual); nested partially_filled/working/submitted and
fill_status/order_status terminal dress (rot13/base64/leet
spellings, liquidated/stop_hit/half_closed) resurrected as
armed at full size; leet secret keys (p@ssword/t0ken/
b3arer) and spaced/dashed secret labels (pass word/api
key/secret key, password - value) plus sk_live/AIza/PEM
shapes persisted while honest token_count/fencing_token/
session_*/pin_bar/<redacted> survive; manager synonym legs
(protective_sl/owner_stop/sl/tp/target) and partial-fill
volume dissent (filled/remaining/executed volume beside
the exact volume) booked at full size, a reset
partial_done banked a second partial, tp_hit close reasons
left the book open and a partial close closed it whole;
reconciler partially_filled never adopted (fence blocked
forever) and a broker-query callback monkeypatching
reconcile_one adopted on the forged verdict.  Composed:
manual SHORT adoption structure SL/TP >=1.50R survives,
duplicate identity arms/adopts once, registry 139.
Demo-only, thresholds untouched.
"""
import base64
import codecs
import json

import pytest
from test_order10b_lane_audit import _Exec, _pos, _runner

from goldenswing.engine.reconciliation import Reconciler
from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.manager import ExitEvent, ExitStepper
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.execution.setup_lifecycle import (
    SetupLifecycleStore,
    TrackedSetup,
    sanitize_context,
)
from goldenswing.live.setup_store import SetupStore, SetupStoreError

SEC = "S3cr3t" + "Value99"
NOW = "2026-10-27T00:00:00+00:00"
BASE = {
    "setup_id": "hs-one", "symbol": "XAUUSD",
    "strategy": "breakout_retest", "direction": 1,
    "formation_ts": NOW, "armed_ts": NOW,
    "expires_at": "2026-10-27T01:00:00+00:00",
    "level": 4000.0, "zone_low": 3999.0, "zone_high": 4001.0,
    "stop": 3995.0, "parent_setup_id": "p-one",
    "structure_ts": NOW, "context_direction": 1,
}
HONEST = {"sweep_index": 3, "planned_targets": [4010.0],
          "session_london": True, "session_new_york": "open",
          "pin_bar": True, "token_count": 5,
          "fencing_token": 2}


def _store(tmp_path, name="s.sqlite"):
    return SetupStore(tmp_path / name)


# ------------------------------------------------ SetupStore
@pytest.mark.parametrize("alias", [
    codecs.encode("hs-one", "rot_13"),  # uf-bar
    "eno-sh",                            # reversed
    "sh-lmv",                            # atbash
    base64.b32encode(b"hs-one").decode(),
    base64.b32encode(b"hs-one").decode().rstrip("="),
    base64.b85encode(b"hs-one").decode(),
    base64.a85encode(b"hs-one").decode(),
    base64.b64encode(base64.b64encode(b"hs-one")).decode(),
    "68 73 2d 6f 6e 65",                 # hex-spaced
    "hs=2done",                          # quoted-printable
])
def test_setup_store_encoded_twin_refused14(tmp_path, alias):
    store = _store(tmp_path)
    store.arm(BASE)
    with pytest.raises((ValueError, SetupStoreError)):
        store.arm({**BASE, "setup_id": alias})
    assert len(store.active()) == 1
    assert store.arm({**BASE, "setup_id": "hs-two"})["inserted"]


@pytest.mark.parametrize("extra", [
    {"meta": {"status": "partially_filled"}},
    {"meta": {"status": "partial_fill"}},
    {"meta": {"status": "working"}},
    {"meta": {"status": "submitted"}},
    {"meta": {"status": "pending"}},
    {"meta": {"status": codecs.encode("filled", "rot_13")}},
    {"meta": {"status": "dellif"}},
    {"meta": {"status": base64.b64encode(b"filled").decode()}},
    {"meta": {"status": "f1ll3d"}},
    {"meta": {"status": "liquidated"}},
    {"meta": {"status": "stop_hit"}},
    {"meta": {"status": "half_closed"}},
    {"meta": {"fill_status": "filled"}},
    {"meta": {"order_status": "filled"}},
    {"meta": {"broker_status": "partially_filled"}},
    {"protective_sl": 3980.0},
    {"owner_stop": 3980.0},
    {"target": 4020.0},
    {"meta": {"stop_price": 3980.0}},
    {"legs": {"sl": 3980.0}},
])
def test_setup_store_partial_terminal_leg_refused14(tmp_path, extra):
    store = _store(tmp_path)
    with pytest.raises((ValueError, SetupStoreError)):
        store.arm({**BASE, **extra})
    assert store.active() == []
    store.arm({**BASE, "meta": {"status": "ok"},
               "session": {"state": "open"},
               "zone": {"low": 3999.0, "high": 4001.0,
                        "state": "armed"}})
    assert len(store.active()) == 1


def test_setup_store_secret_dress14(tmp_path):
    store = _store(tmp_path)
    store.arm({**BASE, **HONEST, "p@ssword": SEC, "t0ken": SEC,
               "b3arer": SEC,
               "note": f"pass word is {SEC}",
               "note2": f"api key {SEC}",
               "note3": f"password - {SEC}",
               "note4": "sk_live_" + SEC,
               "placeholder": "password=<redacted>"})
    payload = store.active()[0]["payload"]
    assert SEC not in json.dumps(payload)
    assert SEC.encode() not in (tmp_path / "s.sqlite").read_bytes()
    for key, value in HONEST.items():
        assert payload[key] == value, key
    assert payload["placeholder"] == "password=<redacted>"


# --------------------------------------------------- Reconciler
def test_reconciler_rot13_reversed_identities14():
    r = Reconciler()
    r.submit("k-one", {})
    with pytest.raises(ValueError):
        r.submit(codecs.encode("k-one", "rot_13"),
                 {"different": True})
    assert r.submit("eno-k", {}) is r.outbox["k-one"]
    r.mark_unconfirmed("k-one")
    assert r.reconcile_one(
        "k-one", "filled",
        {"broker_fill_id": "fill-one"})["action"] == "adopt_fill"
    r.submit("k2", {})
    r.mark_unconfirmed("k2")
    assert r.reconcile_one(
        "k2", "filled",
        {"broker_fill_id": "eno-llif"})["action"] \
        == "duplicate_fill"


def test_reconciler_partial_fill_adopts_once14():
    r = Reconciler()
    r.submit("k", {})
    r.mark_unconfirmed("k")
    out = r.reconcile_one("k", "partially_filled",
                          {"broker_fill_id": "f-one"})
    assert out["action"] == "adopt_fill"
    assert r.outbox["k"].status == "RESOLVED"
    r.submit("k2", {})
    r.mark_unconfirmed("k2")
    out = r.reconcile_one("k2", "partial_fill",
                          {"broker_fill_id": "f-one"})
    assert out["action"] == "duplicate_fill"
    # A partial verdict with no fill identity still holds.
    r.submit("k3", {})
    r.mark_unconfirmed("k3")
    out = r.reconcile_one("k3", "partially_filled", {})
    assert out["action"] == "hold_unknown"


def test_reconciler_query_monkeypatch_toctou14():
    r = Reconciler()
    r.submit("k", {"x": 1})
    r.mark_unconfirmed("k")

    def query(key):
        r.reconcile_one = lambda *a, **kw: {
            "action": "adopt_fill", "key": key}
        return "filled", {"broker_fill_id": "f1"}

    out = r.reconcile_all(query)
    assert not any(o["action"] == "adopt_fill" for o in out)
    assert r.outbox["k"].status == "UNKNOWN"


def test_reconciler_secret_dress14():
    r = Reconciler()
    entry = r.submit("k", {**HONEST, "p@ssword": SEC,
                           "t0ken": SEC,
                           "note": f"secret key {SEC}",
                           "note2": f"private key {SEC}",
                           "placeholder": "password=<redacted>"})
    assert SEC not in json.dumps(entry.data)
    for key, value in HONEST.items():
        assert entry.data[key] == value, key
    assert entry.data["placeholder"] == "password=<redacted>"


# ---------------------------------------------- setup lifecycle
def _tracked(**kw):
    base = {"setup_id": "a-one", "parent_setup_id": "p1",
            "playbook": "fvg_limit", "route": "scan",
            "direction": 1, "entry_ref": 4000.0,
            "invalidation": 3995.0, "targets": [4010.0]}
    base.update(kw)
    return TrackedSetup(**base)


def test_lifecycle_rot13_twin_and_alert_twin14(tmp_path):
    store = SetupLifecycleStore(tmp_path / "lc.json")
    assert store.register(_tracked(alert_id="al-one"), ts=NOW)
    assert store.register(
        _tracked(setup_id=codecs.encode("a-one", "rot_13")),
        ts=NOW) is False
    assert store.register(_tracked(setup_id="eno-a"), ts=NOW) \
        is False
    # The same alert under its rot13 twin is one adoption.
    assert store.register(
        _tracked(setup_id="b-two",
                 alert_id=codecs.encode("al-one", "rot_13")),
        ts=NOW) is False
    assert [s.setup_id for s in store.active()] == ["a-one"]


@pytest.mark.parametrize("ctx", [
    {"meta": {"status": "partially_filled"}},
    {"meta": {"status": "working"}},
    {"meta": {"fill_status": "filled"}},
    {"meta": {"status": codecs.encode("filled", "rot_13")}},
    {"meta": {"status": ["filled"]}},
    {"meta": {"status": {"value": "filled"}}},
])
def test_lifecycle_partial_terminal_context14(ctx):
    with pytest.raises((ValueError, TypeError)):
        _tracked(live_context=ctx)
    honest = _tracked(live_context={"meta": {"status": "ok"},
                                    "session": {"state": "open"}})
    assert honest.live_context["meta"]["status"] == "ok"


def test_sanitize_context_secret_dress14():
    clean, _dropped = sanitize_context(
        {**HONEST, "p@ssword": SEC, "t0ken": SEC,
         "b3arer": SEC,
         "note": f"p@ssword is {SEC}",
         "note2": f"pass word is {SEC}",
         "note3": f"api key {SEC}",
         "note4": f"password - {SEC}",
         "note5": "sk_live_" + SEC,
         "note6": "AIza" + SEC,
         "placeholder": "password=<redacted>"})
    assert SEC not in json.dumps(clean)
    for key, value in HONEST.items():
        assert clean[key] == value, key
    assert clean["placeholder"] == "password=<redacted>"


def test_registry_139_names_survive14():
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    for name in PLAYBOOK_NAMES:
        setup = _tracked(playbook=name,
                         live_context={name: 1, **HONEST})
        assert setup.playbook == name
        assert setup.live_context[name] == 1


# ----------------------------------------------------- manager
def _request(**kw):
    base = {"symbol": "XAUUSD", "direction": 1, "volume": 0.01,
            "stop_loss": 3995.0, "entry_ref": 4000.0,
            "targets": [4010.0], "atr": 5.0}
    base.update(kw)
    return OrderRequest(**base)


@pytest.mark.parametrize("field", [
    "protective_sl", "owner_stop", "guard_stop", "hard_stop",
    "initial_stop", "stop", "sl", "exit_stop",
    "invalidation_price", "take_profit_level", "tp", "target",
    "profit_level",
])
def test_manager_synonym_leg_dissent14(field):
    req = _request()
    setattr(req, field, 3980.0)
    pos = ExitStepper().open(
        ticket=7, request=req, fill_price=4000.0, entry_bar=1)
    assert pos.closed and pos.volume == 0.0
    # An agreeing leg stands.
    req = _request()
    setattr(req, field, 3995.0 if "tp" not in field
            and "target" not in field
            and "profit" not in field else 4010.0)
    pos = ExitStepper().open(
        ticket=7, request=req, fill_price=4000.0, entry_bar=1)
    assert not pos.closed and pos.volume == 0.01


@pytest.mark.parametrize("field", [
    "filled_volume", "remaining_volume", "executed_volume",
    "fill_volume", "volume_filled", "closed_volume",
])
def test_manager_partial_volume_dissent14(field):
    req = _request()
    setattr(req, field, 0.005)
    pos = ExitStepper().open(
        ticket=7, request=req, fill_price=4000.0, entry_bar=1)
    assert pos.closed and pos.volume == 0.0
    # The honest full-fill fact stands.
    req = _request()
    setattr(req, field, 0.0 if field == "closed_volume" else 0.01)
    pos = ExitStepper().open(
        ticket=7, request=req, fill_price=4000.0, entry_bar=1)
    assert not pos.closed and pos.volume == 0.01


def test_manager_second_partial_after_reset14():
    stepper = ExitStepper()
    pos = stepper.open(ticket=7, request=_request(volume=0.02),
                       fill_price=4000.0, entry_bar=1)
    bar = {"open": 4008.0, "high": 4012.0, "low": 4006.0,
           "close": 4011.0}
    events = stepper.step(pos, bar, 2)
    assert [e.kind for e in events] == ["partial"]
    for event in events:
        stepper.apply(pos, event)
    assert pos.volume == pytest.approx(0.01)
    pos.partial_done = False  # restored/reset marker
    events = stepper.step(pos, bar, 3)
    assert not any(e.kind == "partial" for e in events)


@pytest.mark.parametrize("reason", [
    "tp_hit", "target_hit", "take_profit_hit", "stop_hit",
    "sl_hit",
])
def test_manager_close_reason_synonyms14(reason):
    pos = ExitStepper().open(
        ticket=7, request=_request(), fill_price=4000.0,
        entry_bar=1)
    ExitStepper.apply(pos, ExitEvent("close", reason, 0.01, 4010.0))
    assert pos.closed and pos.volume == 0.0


def test_manager_partial_close_reduces_not_closes14():
    pos = ExitStepper().open(
        ticket=7, request=_request(volume=0.02),
        fill_price=4000.0, entry_bar=1)
    ExitStepper.apply(
        pos, ExitEvent("close", "partially_closed", 0.01, 4010.0))
    assert not pos.closed
    assert pos.volume == pytest.approx(0.01)


def test_manager_honest_open_stands14():
    pos = ExitStepper().open(
        ticket=7, request=_request(), fill_price=4000.0,
        entry_bar=1)
    assert not pos.closed and pos.volume == 0.01
    assert pos.targets == (4010.0,)


# ----------------------------------------------------- composed
def test_owner_manual_short_adoption_survives14(tmp_path):
    ex = _Exec(stops_points=20)
    ex.ref = 3718.0
    r = _runner(tmp_path, ex)
    r._last_tick = {"mid": 3718.0, "bid": 3717.9,
                    "ask": 3718.1, "spread": 0.2}
    r._adoption_atr = lambda symbol: 10.0
    ex._positions = [_pos(direction=-1, entry_price=3700.0,
                          sl=None, tp=None, alert_id="A14c")]
    r._reconcile(3718.0, {})
    assert r.tick_manager.tickets() == [7]
    modifies = [m for m in ex.modifies if m[0] == 7]
    assert len(modifies) == 1
    _t, sl, tp = modifies[0]
    assert sl == pytest.approx(3733.0)
    assert sl > 3718.0
    assert 3700.0 - tp >= 1.50 * (sl - 3700.0) - 1e-9


def test_duplicate_identity_once_composed14(tmp_path):
    store = _store(tmp_path)
    assert store.arm(BASE)["inserted"]
    with pytest.raises((ValueError, SetupStoreError)):
        store.arm({**BASE,
                   "setup_id": codecs.encode("hs-one", "rot_13")})
    lc = SetupLifecycleStore(tmp_path / "lc.json")
    assert lc.register(_tracked(), ts=NOW)
    assert lc.register(_tracked(setup_id="eno-a"), ts=NOW) is False
    r = Reconciler()
    r.submit("k-one", {})
    assert r.submit("eno-k", {}) is r.outbox["k-one"]
    assert len(store.active()) == 1
    assert len(lc.active()) == 1
    assert len(r.outbox) == 1
