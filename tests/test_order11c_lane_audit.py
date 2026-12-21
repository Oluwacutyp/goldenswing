"""Order round11 slice C: lifecycle/reconcile/adoption seams.

Fresh degenerate shapes: the hot-scalp SetupStore coerced
direction/identity/timestamps with str()/int() (True/1.9/"-1"/0
armed, empty/padded/homoglyph ids duplicated one setup, junk
and incoherent times, NaN/foreign-scale/wrong-side geometry and
secret dress persisted verbatim, a divergent re-arm under a used
id read as the same setup, restored synonym-status / corrupt-
payload rows hid from active(), empty claimant + junk clock
claimed, a bool fencing token resolved a claim, and a divergent
event replay read as idempotent).  The engine Reconciler treated
a restored lowercase "unknown" as resolved (LIVE fence earned
over an unknown order), encoded fill/key spellings duplicated
adoptions, secret error/frame dress echoed, a truthy-junk
revalidate verdict drained the holding book, and revalidate /
broker-query callbacks mutated the book mid-judgement (TOCTOU).
SetupLifecycle restore dropped a respelled stage key and
resurrected a filled setup as detected, encoded duplicate
setup/alert identities coexisted, and secret context persisted.
Owner shapes pinned: killzone far entry rests a named SELL
LIMIT never a market TAKE; manual SHORT ~3700 adverse 3718
adoption SL survives, TP >= 1.50R.  Registry 139.
"""
import json
import sqlite3

import pytest
from test_exec11a_audit import StrictFake, req
from test_order10b_lane_audit import _Exec, _pos, _runner

from goldenswing.engine.reconciliation import Reconciler
from goldenswing.execution.mt5 import MT5Executor
from goldenswing.execution.setup_lifecycle import (
    SetupLifecycleStore,
    TrackedSetup,
    sanitize_context,
)
from goldenswing.live.setup_store import SetupStore, SetupStoreError

SEC = "S3cr3t" + "Value99"
NOW = "2026-10-27T00:00:00+00:00"
BASE = {
    "setup_id": "hs-order11c-1", "symbol": "XAUUSD",
    "strategy": "breakout_retest", "direction": 1,
    "formation_ts": NOW, "armed_ts": NOW,
    "expires_at": "2026-10-27T01:00:00+00:00",
    "level": 4000.0, "zone_low": 3999.0, "zone_high": 4001.0,
    "stop": 3995.0,
}


def _store(tmp_path, name="s.sqlite"):
    return SetupStore(tmp_path / name)


# ------------------------------------------------ SetupStore arm
@pytest.mark.parametrize("kw", [
    {"direction": True}, {"direction": 1.9}, {"direction": "-1"},
    {"direction": 0}, {"direction": 2}, {"direction": 1.0},
    {"setup_id": 123}, {"setup_id": ""}, {"setup_id": " hs-x "},
    {"setup_id": "hs\u200bx"}, {"setup_id": "x" * 500},
    {"symbol": ""}, {"symbol": " XAUUSD"}, {"symbol": None},
    {"strategy": ""}, {"strategy": 7},
    {"formation_ts": "junk"}, {"armed_ts": "password=" + SEC},
    {"formation_ts": "2026-10-27T02:00:00+00:00"},
    {"expires_at": "2026-10-26T00:00:00+00:00"},
    {"level": float("nan")}, {"level": float("inf")},
    {"level": 1e308}, {"level": 1e-9}, {"stop": 4001.0},
    {"stop": 4000.0}, {"stop": 4.0},
    {"zone_low": 4002.0, "zone_high": 4001.0},
    {"level": "4000"}, {"atr_m5": -1.0},
])
def test_setup_store_arm_degenerate_refused(tmp_path, kw):
    store = _store(tmp_path)
    with pytest.raises((ValueError, SetupStoreError)):
        store.arm({**BASE, **kw})
    assert store.active() == []


def test_setup_store_arm_secret_never_persisted(tmp_path):
    store = _store(tmp_path)
    store.arm({**BASE, "api_key": SEC,
               "note": "pass" + "word=" + SEC,
               "nested": {"token": SEC}})
    row = store.active()[0]
    assert SEC not in json.dumps(row)
    assert SEC.encode() not in (tmp_path / "s.sqlite").read_bytes()


def test_setup_store_divergent_rearm_refused(tmp_path):
    store = _store(tmp_path)
    assert store.arm(BASE)["inserted"] is True
    # Same core, new description: the honest rescan no-op.
    assert store.arm({**BASE, "description": "rescan"})[
        "inserted"] is False
    for kw in ({"direction": -1}, {"symbol": "EURUSD"},
               {"level": 3000.0, "stop": 2995.0,
                "zone_low": 2999.0, "zone_high": 3001.0},
               {"strategy": "other"}):
        with pytest.raises((ValueError, SetupStoreError)):
            store.arm({**BASE, **kw})
    assert store.active()[0]["direction"] == 1


@pytest.mark.parametrize("alias", [
    "HS-ORDER11C-1", "hs-order11c-\u0456", "%68s-order11c-1",
    "hs-order11c-1\u200b",
])
def test_setup_store_encoded_duplicate_id_refused(tmp_path, alias):
    store = _store(tmp_path)
    store.arm(BASE)
    with pytest.raises((ValueError, SetupStoreError)):
        store.arm({**BASE, "setup_id": alias})
    assert len(store.active()) == 1


def _plant(tmp_path, rows):
    store = _store(tmp_path)
    con = sqlite3.connect(tmp_path / "s.sqlite")
    for sid, status, direction, payload in rows:
        con.execute(
            "INSERT INTO hot_scalp_setups (setup_id,symbol,"
            "strategy,direction,status,version,fencing_token,"
            "formed_at,armed_at,expires_at,updated_at,"
            "payload_json) VALUES (?,?,?,?,?,1,0,?,?,?,?,?)",
            (sid, "XAUUSD", "breakout_retest", direction, status,
             NOW, NOW, NOW, NOW, payload))
    con.commit()
    con.close()
    return store


@pytest.mark.parametrize("sid,status,direction,payload", [
    ("r1", "ARMED", 1, "{}"), ("r2", " armed", 1, "{}"),
    ("r3", "CLAIMED", 1, "{}"), ("r4", "armed", 0, "{}"),
    ("r5", "armed", -99, "{}"),
    ("r6", "armed", 1, '{"a":1,"a":2}'),
    ("r7", "armed", 1, "[1,2]"),
    ("r8", "armed", 1, '{"x":NaN}'),
    ("r9", "armed", 1, '{"setup_id":"other","direction":-1}'),
    ("r10", "vanished", 1, "{}"),
])
def test_setup_store_restored_incoherent_named(
        tmp_path, sid, status, direction, payload):
    store = _plant(tmp_path, [(sid, status, direction, payload)])
    with pytest.raises(SetupStoreError):
        store.active()
    with pytest.raises(SetupStoreError):
        store.get(sid)


def test_setup_store_claim_and_resolve_dress(tmp_path):
    store = _store(tmp_path)
    store.arm(BASE)
    assert store.mark_touched(BASE["setup_id"], NOW)
    with pytest.raises((ValueError, SetupStoreError)):
        store.claim_trigger(BASE["setup_id"], "", NOW)
    with pytest.raises((ValueError, SetupStoreError)):
        store.claim_trigger(BASE["setup_id"], "proc", "junk")
    claim = store.claim_trigger(BASE["setup_id"], "proc", NOW)
    assert claim["fencing_token"] == 1
    for token in (True, 1.0, "1", 0, -1):
        with pytest.raises((ValueError, SetupStoreError)):
            store.resolve_claim_after_broker_reconciliation(
                setup_id=BASE["setup_id"], fencing_token=token,
                broker_order_exists=False, now=NOW)
    assert store.get(BASE["setup_id"])["status"] == "claimed"
    assert store.resolve_claim_after_broker_reconciliation(
        setup_id=BASE["setup_id"], fencing_token=1,
        broker_order_exists=False, now=NOW)


def test_setup_store_event_divergent_replay_refused(tmp_path):
    store = _store(tmp_path)
    store.arm(BASE)
    args = {"event_id": "e1", "setup_id": BASE["setup_id"],
            "event_type": "setup_armed", "now": NOW,
            "payload": {"ok": True}}
    assert store.write_event_once(**args) is True
    assert store.write_event_once(**args) is False
    with pytest.raises((ValueError, SetupStoreError)):
        store.write_event_once(**{**args, "payload": {"ok": False}})
    with pytest.raises((ValueError, SetupStoreError)):
        store.write_event_once(
            **{**args, "event_id": "e2",
               "payload": {"api_key": SEC, "x": float("nan")}})
    assert SEC.encode() not in (tmp_path / "s.sqlite").read_bytes()


def test_setup_store_terminate_secret_reason_redacted(tmp_path):
    store = _store(tmp_path)
    store.arm(BASE)
    assert store.terminate(BASE["setup_id"], "invalidated",
                           "pass" + "word=" + SEC, NOW)
    assert SEC not in json.dumps(store.get(BASE["setup_id"]))
    assert SEC.encode() not in (tmp_path / "s.sqlite").read_bytes()


# --------------------------------------------------- Reconciler
@pytest.mark.parametrize("status", [
    "unknown", "UNKNOWN ", "Unconfirmed", "pending", "vanished",
    "", None, 7,
])
def test_reconciler_restored_status_never_live(status):
    r = Reconciler()
    entry = r.submit("k", {})
    entry.status = status
    assert r.unresolved()
    assert r.try_complete() is False
    assert r.phase != "LIVE"


def test_reconciler_encoded_fill_and_key_duplicates():
    r = Reconciler()
    r.submit("k1", {})
    r.mark_unconfirmed("k1")
    assert r.reconcile_one(
        "k1", "filled", {"broker_fill_id": "0123"})["action"] \
        == "adopt_fill"
    r.submit("k2", {})
    r.mark_unconfirmed("k2")
    assert r.reconcile_one(
        "k2", "filled", {"broker_fill_id": 123})["action"] \
        == "duplicate_fill"
    with pytest.raises(ValueError):
        r.submit(" K1 ", {"different": True})
    assert r.submit("k1", {}) is r.outbox["k1"]


@pytest.mark.parametrize("verdict", [
    "Filled", "filled ", "canceled", "refused", "executed",
    "absent ", "working\u200b",
])
def test_reconciler_synonym_verdict_holds(verdict):
    r = Reconciler()
    r.submit("k", {})
    r.mark_unconfirmed("k")
    out = r.reconcile_one("k", verdict,
                          {"broker_fill_id": "f1",
                           "broker_order_id": "o1"})
    assert out["action"] == "hold_unknown"
    assert r.try_complete() is False


def test_reconciler_secret_never_echoed():
    r = Reconciler()
    entry = r.submit("k", {"api_key": SEC})
    assert SEC not in json.dumps(entry.data)
    r.mark_unconfirmed("k")
    r.reconcile_one("k", "unknown",
                    {"error": "pass" + "word=" + SEC})
    assert SEC not in entry.last_error
    out = r.admin_override(
        command_id="c1", key="k", resolution="adopt",
        detail={"broker_fill_id": "f1", "api_key": SEC},
        reason="pass" + "word=" + SEC)
    assert SEC not in json.dumps(out)


def test_reconciler_holding_truthy_junk_never_drains():
    r = Reconciler()
    assert r.try_complete()
    r.enqueue_holding("h1", {}, 1)
    out = r.drain_holding(revalidate=lambda e: "false")
    assert [o["action"] for o in out] != ["drain"]
    assert [e.idempotency_key for e in r.holding] == ["h1"]
    out = r.drain_holding(revalidate=lambda e: False)
    assert out[0]["action"] == "dropped_stale"


def test_reconciler_drain_callback_toctou():
    r = Reconciler()
    assert r.try_complete()
    r.enqueue_holding("h1", {}, 1)
    r.enqueue_holding("h2", {}, 0)

    def evil(entry):
        r.enqueue_holding("h3", {}, 99)
        r.submit("new-order", {})
        return True

    out = r.drain_holding(batch_size=1, revalidate=evil)
    assert not any(o["action"] == "drain" for o in out)
    assert {e.idempotency_key for e in r.holding} >= {"h1", "h2"}
    assert r.phase != "LIVE"  # new unresolved work re-opened it


def test_reconciler_query_callback_toctou():
    r = Reconciler()
    r.submit("k", {})
    r.mark_unconfirmed("k")

    def query(key):
        r.submit("sibling", {})
        return "filled", {"broker_fill_id": "f1"}

    out = r.reconcile_all(query)
    assert not any(o["action"] == "adopt_fill" for o in out)
    assert r.outbox["k"].status == "UNKNOWN"
    assert r.try_complete() is False


# ---------------------------------------------- setup lifecycle
def _tracked(**kw):
    base = {"setup_id": "a1", "parent_setup_id": "p1",
            "playbook": "fvg_limit", "route": "scan",
            "direction": 1, "entry_ref": 4000.0,
            "invalidation": 3995.0, "targets": [4010.0]}
    base.update(kw)
    return TrackedSetup(**base)


@pytest.mark.parametrize("record", [
    {"Stage": "filled", "ticket": 7},
    {"stage": "candidate_detected", "Stage": "filled"},
    {"stage": "filled", "ticket": 7,
     "history": [{"stage": "candidate_detected", "ts": "t"}]},
    {"stage": "Filled", "ticket": 7},
    {"unknown_field": 1},
    {"setup_id": " a1 "},
    {"entry_zone": [1e-9, 2e-9]},
])
def test_tracked_setup_restore_incoherent_refused(record):
    base = _tracked().to_dict()
    base.update(record)
    with pytest.raises((ValueError, TypeError)):
        TrackedSetup.from_dict(base)


def test_tracked_setup_secret_context_never_persisted(tmp_path):
    setup = _tracked(live_context={"api_key": SEC,
                                   "note": "pass" + "word=" + SEC},
                     management={"token": SEC})
    assert SEC not in json.dumps(setup.to_dict())
    clean, dropped = sanitize_context(
        {"api_key": SEC, "note": "pass" + "word=" + SEC,
         "big": "x" * 100000, "huge": 10 ** 100})
    assert SEC not in json.dumps(clean)
    assert dropped >= 1
    assert len(json.dumps(clean)) < 20000


def test_lifecycle_store_encoded_duplicates_refused(tmp_path):
    path = tmp_path / "lc.json"
    store = SetupLifecycleStore(path)
    assert store.register(_tracked(alert_id="al1"), ts=NOW)
    assert store.register(
        _tracked(setup_id="A1", alert_id="al2"), ts=NOW) is False
    assert store.register(
        _tracked(setup_id="a2", alert_id="AL1"), ts=NOW) is False
    # A restored file with encoded-duplicate ids is corrupt.
    rows = [_tracked().to_dict(),
            _tracked(setup_id="A1").to_dict()]
    path.write_text(json.dumps({"setups": rows}))
    with pytest.raises((ValueError, TypeError)):
        SetupLifecycleStore(path)


def test_lifecycle_transition_secret_and_junk_ts(tmp_path):
    store = SetupLifecycleStore(tmp_path / "lc.json")
    store.register(_tracked(), ts=NOW)
    assert store.transition("a1", "setup_armed", ts="") is None
    event = store.transition(
        "a1", "setup_armed", ts=NOW,
        detail="pass" + "word=" + SEC)
    assert event is not None and SEC not in json.dumps(event)
    assert SEC not in (tmp_path / "lc.json").read_text()


# ------------------------------------------------ owner rehearsals
def test_owner_killzone_far_entry_rests_named_limit():
    fake = StrictFake(base_price=3668.0)
    ex = MT5Executor(fake)
    res = ex.place_order(req(
        direction=-1, stop_loss=3733.0, entry_ref=3719.9,
        take_profit=3700.0, targets=[3700.0],
        order_kind="limit", order_price=3719.9,
        alert_id="killzone11c"))
    assert res.ok is True
    assert fake.sent[-1]["action"] == 5  # pending, never market
    assert fake.sent[-1]["type"] == 3    # SELL_LIMIT
    assert fake.sent[-1]["price"] == 3719.9
    # Pandas CoW / read-only source array rehearsal.
    import numpy as np
    import pandas as pd
    with pd.option_context("mode.copy_on_write", True):
        df = ex.copy_rates_h1("XAUUSD", 10)
        assert len(df) == 10
        df.iloc[0, df.columns.get_loc("close")] = 1.0
    arr = np.array([(1700000000, 1.0, 2.0, 0.5, 1.5, 3)],
                   dtype=[("time", "i8"), ("open", "f8"),
                          ("high", "f8"), ("low", "f8"),
                          ("close", "f8"), ("tick_volume", "i8")])
    arr.setflags(write=False)
    fake.copy_rates_from_pos = lambda *a, **k: arr
    assert float(ex.copy_rates_h1("XAUUSD", 1)["close"]
                 .iloc[0]) == 1.5


def test_owner_manual_short_adoption_survives(tmp_path):
    ex = _Exec(stops_points=20)
    ex.ref = 3718.0
    r = _runner(tmp_path, ex)
    r._last_tick = {"mid": 3718.0, "bid": 3717.9, "ask": 3718.1,
                    "spread": 0.2}
    r._adoption_atr = lambda symbol: 10.0
    ex._positions = [_pos(direction=-1, entry_price=3700.0,
                          sl=None, tp=None, alert_id="A11c")]
    r._reconcile(3718.0, {})
    assert r.tick_manager.tickets() == [7]
    modifies = [m for m in ex.modifies if m[0] == 7]
    assert len(modifies) == 1
    _t, sl, tp = modifies[0]
    assert sl == pytest.approx(3733.0)
    assert sl > 3718.0
    assert 3700.0 - tp >= 1.50 * (sl - 3700.0) - 1e-9
