"""Order round13 slice C: lifecycle/reconcile/adoption.

Next degenerate dress beyond order12c: roman/ordinal/
hundred/dozen and encoded (base64/hex) identities and
uppercase-homoglyph twins armed/adopted twice; terminal
status nested under meta/events/history/phase (and in
lifecycle history/context) resurrected as armed; divergent
re-arm omitting/changing the zone object or target
hierarchy read as the honest rescan; synonym SL/TP legs in
the arm payload / manager request ignored beside the exact
leg; secret synonyms (passcode/pin/otp/seed phrase/jwt/
signing key), homoglyph/fullwidth secret keys and token
shapes (sk-/ghp_/Bearer-glued) persisted while honest
token_count/fencing_token/session_*/pin_bar/<redacted>
must survive; lifecycle secret dress in conviction_detail/
factors/kind and non-plain context containers (bytes/set/
generator) persisted; respelled duplicate context keys;
holding-drain TOCTOU DUPLICATED the held book (extras read
against the snapshot tuple) so the next drain drained h1
twice, and broker-query callbacks mutating last_error /
holding_capacity / swapping the entry object adopted on
the stale verdict.  Composed: manual SHORT adoption
structure SL/TP survives, duplicate identity arms once,
terminal stays terminal.  Demo-only, registry 139.
"""
import json

import pytest
from test_order10b_lane_audit import _Exec, _pos, _runner

from goldenswing.engine.reconciliation import HoldingEntry, OutboxEntry, Reconciler
from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.manager import ExitStepper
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
    "hs-i", "hs-first", "h\u0405-one", "\u041ds-one",
    "aHMtb25l",  # base64 hs-one
    "68732d6f6e65",  # hex hs-one
    "hs-\u2160",  # roman numeral one
])
def test_setup_store_roman_encoded_twin_refused(tmp_path, alias):
    store = _store(tmp_path)
    store.arm(BASE)
    with pytest.raises((ValueError, SetupStoreError)):
        store.arm({**BASE, "setup_id": alias})
    assert len(store.active()) == 1
    # A genuinely different identity still arms.
    assert store.arm({**BASE, "setup_id": "hs-two"})["inserted"]


@pytest.mark.parametrize("first,alias", [
    ("hs-100", "hs-one-hundred"), ("hs-12", "hs-dozen"),
    ("hs-21", "hs-twentyfirst"), ("hs-4", "hs-iv"),
])
def test_setup_store_number_composition_twin(tmp_path, first, alias):
    store = _store(tmp_path)
    store.arm({**BASE, "setup_id": first})
    with pytest.raises((ValueError, SetupStoreError)):
        store.arm({**BASE, "setup_id": alias})
    assert len(store.active()) == 1


@pytest.mark.parametrize("extra", [
    {"meta": {"status": "filled"}},
    {"events": [{"status": "filled"}]},
    {"phase": "filled"},
    {"disposition": "terminated"},
    {"history": [{"stage": "filled"}]},
    {"zone": {"low": 3999.0, "high": 4001.0,
              "meta": {"state": "filled"}}},
    {"outcome": {"status": "closed"}},
])
def test_setup_store_deep_nested_terminal_refused(tmp_path, extra):
    store = _store(tmp_path)
    with pytest.raises((ValueError, SetupStoreError)):
        store.arm({**BASE, **extra})
    assert store.active() == []
    # Honest nested status/state shapes still arm.
    store.arm({**BASE, "meta": {"status": "ok"},
               "session": {"state": "open"},
               "zone": {"low": 3999.0, "high": 4001.0,
                        "state": "armed"}})
    assert len(store.active()) == 1


@pytest.mark.parametrize("mutate", ["omit_zone", "change_zone",
                                    "omit_hierarchy",
                                    "change_hierarchy"])
def test_setup_store_rearm_zone_hierarchy_divergence(
        tmp_path, mutate):
    store = _store(tmp_path)
    first = {**BASE,
             "zone": {"low": 3999.0, "high": 4001.0,
                      "level": 4000.0, "state": "armed"},
             "target_hierarchy": [{"price": 4010.0}]}
    store.arm(first)
    again = dict(first)
    if mutate == "omit_zone":
        again.pop("zone")
    elif mutate == "change_zone":
        again["zone"] = {**first["zone"], "low": 3990.0}
    elif mutate == "omit_hierarchy":
        again.pop("target_hierarchy")
    else:
        again["target_hierarchy"] = [{"price": 4020.0}]
    with pytest.raises((ValueError, SetupStoreError)):
        store.arm(again)
    # Honest rescan still no-ops.
    assert store.arm({**first, "atr_m5": 9.0,
                      "description": "rescan"})["inserted"] is False


@pytest.mark.parametrize("field", [
    "stop_price", "protective_stop", "sl_price",
    "take_profit", "target_price", "tp_price",
])
def test_setup_store_synonym_leg_dissent_refused(tmp_path, field):
    store = _store(tmp_path)
    with pytest.raises((ValueError, SetupStoreError)):
        store.arm({**BASE, field: 3980.0})
    assert store.active() == []


def test_setup_store_secret_dress_and_honest_shapes(tmp_path):
    store = _store(tmp_path)
    store.arm({**BASE, **HONEST, "passcode": SEC, "pin": SEC,
               "otp": SEC, "seed_phrase": SEC, "jwt": SEC,
               "signing_key": SEC, "p\u0430ssword": SEC,
               "\uff4daster_key": SEC,
               "note": f"pin is {SEC}",
               "note2": "sk-" + SEC,
               "note3": "Bearer" + SEC,
               "placeholder": "password=<redacted>"})
    payload = store.active()[0]["payload"]
    assert SEC not in json.dumps(payload)
    assert SEC.encode() not in (tmp_path / "s.sqlite").read_bytes()
    for key, value in HONEST.items():
        assert payload[key] == value, key
    assert payload["placeholder"] == "password=<redacted>"


def test_setup_store_event_roman_twin(tmp_path):
    store = _store(tmp_path)
    store.arm(BASE)
    args = {"event_id": "ev-one", "setup_id": "hs-one",
            "event_type": "trigger", "now": NOW,
            "payload": {"x": 1}}
    assert store.write_event_once(**args) is True
    # Same event under the roman twin: idempotent duplicate.
    assert store.write_event_once(
        **{**args, "event_id": "ev-i"}) is False
    # Different event under the twin: corruption, never a
    # second recorded event.
    with pytest.raises((ValueError, SetupStoreError)):
        store.write_event_once(
            **{**args, "event_id": "ev-i", "payload": {"x": 2}})


def test_setup_store_terminal_stays_terminal(tmp_path):
    store = _store(tmp_path)
    store.arm(BASE)
    assert store.terminate("hs-one", "invalidated", "dead", NOW)
    assert store.active() == []
    # Re-arm of the same identity never resurrects it.
    out = store.arm(BASE)
    assert out["inserted"] is False
    assert out["status"] == "invalidated"
    assert store.active() == []
    assert store.claim_trigger("hs-one", "runner", NOW) is None


# --------------------------------------------------- Reconciler
def test_reconciler_roman_ordinal_identities_dedup():
    r = Reconciler()
    r.submit("k-one", {})
    with pytest.raises(ValueError):
        r.submit("k-i", {"different": True})
    assert r.submit("k-first", {}) is r.outbox["k-one"]
    r.mark_unconfirmed("k-one")
    assert r.reconcile_one(
        "k-one", "filled",
        {"broker_fill_id": "fill iv"})["action"] == "adopt_fill"
    r.submit("k2", {})
    r.mark_unconfirmed("k2")
    assert r.reconcile_one(
        "k2", "filled",
        {"broker_fill_id": "fill 4"})["action"] == "duplicate_fill"


def test_reconciler_secret_dress_and_dup_keys():
    r = Reconciler()
    entry = r.submit("k", {**HONEST, "passcode": SEC,
                           "p\u0430ssword": SEC,
                           "note": f"passcode {SEC}",
                           "note2": "sk-" + SEC,
                           "placeholder": "password=<redacted>"})
    assert SEC not in json.dumps(entry.data)
    for key, value in HONEST.items():
        assert entry.data[key] == value, key
    assert entry.data["placeholder"] == "password=<redacted>"
    with pytest.raises(ValueError):
        r.submit("k2", {"level": 4000.0, "lev\u0435l": 3990.0})


def test_reconciler_drain_toctou_never_duplicates():
    r = Reconciler()
    assert r.try_complete()
    r.enqueue_holding("h1", {}, 1)

    def evil(entry):
        r.holding.append(HoldingEntry(
            idempotency_key="h2", data={}))
        return True

    out = r.drain_holding(revalidate=evil)
    assert not any(o["action"] == "drain" for o in out)
    # The held book itself must not duplicate h1.
    assert sorted(e.idempotency_key for e in r.holding) == [
        "h1", "h2"]
    out = r.drain_holding(revalidate=lambda e: True)
    assert sorted(o["key"] for o in out
                  if o["action"] == "drain") == ["h1", "h2"]


@pytest.mark.parametrize("mutate", ["last_error", "capacity",
                                    "swap_entry", "complete"])
def test_reconciler_query_direct_mutation_gaps(mutate):
    r = Reconciler()
    r.submit("k", {"x": 1})
    r.mark_unconfirmed("k")

    def query(key):
        if mutate == "last_error":
            r.outbox["k"].last_error = "forged"
        elif mutate == "capacity":
            r.holding_capacity = 0
        elif mutate == "complete":
            r.reconciliation_complete = True
        else:
            r.outbox["k"] = OutboxEntry(
                idempotency_key="k", data={"x": 1},
                status="UNCONFIRMED")
        return "filled", {"broker_fill_id": "f1"}

    out = r.reconcile_all(query)
    assert not any(o["action"] == "adopt_fill" for o in out)
    assert r.outbox["k"].status == "UNKNOWN"


# ---------------------------------------------- setup lifecycle
def _tracked(**kw):
    base = {"setup_id": "a-one", "parent_setup_id": "p1",
            "playbook": "fvg_limit", "route": "scan",
            "direction": 1, "entry_ref": 4000.0,
            "invalidation": 3995.0, "targets": [4010.0]}
    base.update(kw)
    return TrackedSetup(**base)


def test_lifecycle_roman_twin_and_terminal_history(tmp_path):
    store = SetupLifecycleStore(tmp_path / "lc.json")
    assert store.register(_tracked(), ts=NOW)
    assert store.register(_tracked(setup_id="a-i"), ts=NOW) is False
    assert store.register(
        _tracked(setup_id="a-first"), ts=NOW) is False
    assert [s.setup_id for s in store.active()] == ["a-one"]
    # A terminal history under a detected stage resurrects.
    with pytest.raises((ValueError, TypeError)):
        _tracked(history=[{"stage": "filled", "ts": NOW}])
    with pytest.raises((ValueError, TypeError)):
        _tracked(live_context={"meta": {"status": "filled"}})
    with pytest.raises((ValueError, TypeError)):
        _tracked(management={"phase": "terminated"})


def test_lifecycle_secret_dress_other_fields():
    setup = _tracked(
        conviction_detail=f"password={SEC}",
        factors=[f"passcode {SEC}"],
        kind=f"sk-{SEC}",
        live_context={**HONEST, "passcode": SEC,
                      "note": "password=<redacted>"})
    assert SEC not in json.dumps(setup.to_dict())
    for key, value in HONEST.items():
        assert setup.live_context[key] == value, key
    assert setup.live_context["note"] == "password=<redacted>"
    with pytest.raises((ValueError, TypeError)):
        _tracked(alert_id=f"password={SEC}")
    with pytest.raises((ValueError, TypeError)):
        _tracked(thesis_id=f"password={SEC}")


@pytest.mark.parametrize("bad", [
    {"x": b"bytes"}, {"x": {1, 2}},
    {"x": (i for i in [1])}, {"x": float("nan")},
    {"level": 1, "lev\u0435l": 2},
])
def test_lifecycle_context_container_dissent(bad):
    with pytest.raises((ValueError, TypeError)):
        _tracked(live_context=bad)


def test_sanitize_context_secret_and_dup_dress():
    clean, dropped = sanitize_context(
        {**HONEST, "passcode": SEC, "p\u0430ssword": SEC,
         "note": f"pin is {SEC}",
         "placeholder": "password=<redacted>"})
    assert SEC not in json.dumps(clean)
    assert dropped >= 2
    for key, value in HONEST.items():
        assert clean[key] == value, key
    assert clean["placeholder"] == "password=<redacted>"
    clean, dropped = sanitize_context(
        {"level": 4000.0, "lev\u0435l": 3990.0})
    assert clean == {} or dropped >= 1
    assert len(clean) <= 1


def test_lifecycle_terminal_stays_terminal(tmp_path):
    store = SetupLifecycleStore(tmp_path / "lc.json")
    assert store.register(_tracked(), ts=NOW)
    for stage in ("setup_armed", "trigger_fired",
                  "execution_evaluated"):
        assert store.transition("a-one", stage, ts=NOW)
    assert store.transition(
        "a-one", "filled", ts=NOW, ticket=7)
    assert store.active() == []
    assert store.transition("a-one", "setup_armed", ts=NOW) is None
    assert store.register(_tracked(), ts=NOW) is False
    assert store.active() == []


def test_registry_139_names_survive_lifecycle():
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


@pytest.mark.parametrize("field,value", [
    ("stop_price", 3980.0), ("protective_stop", 3980.0),
    ("sl_price", 3980.0), ("target_price", 4020.0),
    ("tp_price", 4020.0),
])
def test_manager_synonym_leg_dissent_refused(field, value):
    req = _request()
    setattr(req, field, value)
    pos = ExitStepper().open(
        ticket=7, request=req, fill_price=4000.0, entry_bar=1)
    assert pos.closed and pos.volume == 0.0


@pytest.mark.parametrize("targets", [
    {"tp1": 4010.0}, {4010.0}, (t for t in [4010.0]), "4010",
])
def test_manager_targets_container_dissent(targets):
    req = _request(targets=targets)
    pos = ExitStepper().open(
        ticket=7, request=req, fill_price=4000.0, entry_bar=1)
    assert pos.closed and pos.volume == 0.0


def test_manager_honest_open_stands():
    pos = ExitStepper().open(
        ticket=7, request=_request(), fill_price=4000.0,
        entry_bar=1)
    assert not pos.closed and pos.volume == 0.01
    assert pos.targets == (4010.0,)


# ----------------------------------------------------- composed
def test_owner_manual_short_adoption_survives(tmp_path):
    ex = _Exec(stops_points=20)
    ex.ref = 3718.0
    r = _runner(tmp_path, ex)
    r._last_tick = {"mid": 3718.0, "bid": 3717.9,
                    "ask": 3718.1, "spread": 0.2}
    r._adoption_atr = lambda symbol: 10.0
    ex._positions = [_pos(direction=-1, entry_price=3700.0,
                          sl=None, tp=None, alert_id="A13c")]
    r._reconcile(3718.0, {})
    assert r.tick_manager.tickets() == [7]
    modifies = [m for m in ex.modifies if m[0] == 7]
    assert len(modifies) == 1
    _t, sl, tp = modifies[0]
    assert sl == pytest.approx(3733.0)
    assert sl > 3718.0
    assert 3700.0 - tp >= 1.50 * (sl - 3700.0) - 1e-9


def test_duplicate_identity_arms_once_composed(tmp_path):
    store = _store(tmp_path)
    assert store.arm(BASE)["inserted"]
    with pytest.raises((ValueError, SetupStoreError)):
        store.arm({**BASE, "setup_id": "hs-i"})
    lc = SetupLifecycleStore(tmp_path / "lc.json")
    assert lc.register(_tracked(), ts=NOW)
    assert lc.register(_tracked(setup_id="a-i"), ts=NOW) is False
    r = Reconciler()
    r.submit("k-one", {})
    assert r.submit("k-i", {}) is r.outbox["k-one"]
    assert len(store.active()) == 1
    assert len(lc.active()) == 1
    assert len(r.outbox) == 1
