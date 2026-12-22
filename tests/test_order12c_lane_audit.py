"""Order round12 slice C: lifecycle/reconcile/adoption.

Next degenerate dress beyond order11c/exec11b/risk11b:
plain-English number identities ("hs-one" vs "hs-1",
"fill one" vs "fill 1") armed/adopted twice; a divergent
re-arm that OMITS the geometry/parent/structure it first
armed read as the honest rescan no-op; a nested/synonym
terminal status in the payload (status/stage/state=filled,
zone.state=filled) resurrected as armed in active();
secret-key synonyms (pass_phrase/pwd/auth/bearer) persisted
verbatim while honest token_count/fencing_token/session_*
were redacted/dropped (overreach); holding-revalidate and
broker-query callbacks mutated the book DIRECTLY (append /
sibling rewrite / data rewrite, no generation bump) and
drained/adopted on the stale verdict; pending-kind filler
(ioc/fok/at/open/active/limit-price/lmt) orphaned resting
orders; owner SL/TP synonym fields (stop_price,
protective_stop, profit_target, ...) were replaced by
computed geometry instead of ambiguous-row refusal; a
broker row with direction+entry but no sl attribute (or a
wrong-side synonym stop) rode free of the naked-book gate;
a layer parent present only as a broker PENDING (not a
held position) earned the max_positions exemption.
Honest shapes pinned: sweep_index, planned_targets,
session_* names, pin_bar, token_count, fencing_token,
honest <redacted> placeholder purge-save, all 139 registry
names, owner manual SHORT ~3700 adverse 3718 (SL 3733
survives, TP >= 1.50R).  Demo-only, registry 139.
"""
import json
import sqlite3
from types import SimpleNamespace as NS

import pytest
from test_order10b_lane_audit import _Exec, _pos, _runner
from test_risk11b_lane_audit import _req
from test_risk11b_lane_audit import _runner as _risk_runner

from goldenswing.engine.reconciliation import HoldingEntry, Reconciler
from goldenswing.execution.executor import OrderRequest, PendingOrder, Position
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
    "hs-1", "hs_one", "HS-ONE", "hs-01", "hs-one-0",
])
def test_setup_store_plain_english_duplicate_refused(
        tmp_path, alias):
    # hs-one-0 is a different identity only if trailing zero
    # counts; it must NOT alias.  Handled below.
    store = _store(tmp_path)
    store.arm(BASE)
    if alias == "hs-one-0":
        assert store.arm({**BASE, "setup_id": alias})["inserted"]
        return
    with pytest.raises((ValueError, SetupStoreError)):
        store.arm({**BASE, "setup_id": alias})
    assert len(store.active()) == 1


@pytest.mark.parametrize("drop", [
    ("level", "stop", "zone_low", "zone_high"),
    ("parent_setup_id",), ("structure_ts",),
    ("context_direction",), ("level",), ("stop",),
])
def test_setup_store_divergent_rearm_omission_refused(
        tmp_path, drop):
    store = _store(tmp_path)
    store.arm(BASE)
    again = {k: v for k, v in BASE.items() if k not in drop}
    with pytest.raises((ValueError, SetupStoreError)):
        store.arm(again)
    # Honest rescan: same identity geometry, fresher clock /
    # atr / description / cost estimate still no-ops.
    assert store.arm({**BASE, "armed_ts":
                      "2026-10-27T00:30:00+00:00",
                      "atr_m5": 9.0, "description": "rescan",
                      "cost_viability": {"viable": True}}
                     )["inserted"] is False


@pytest.mark.parametrize("extra", [
    {"status": "filled"}, {"stage": "filled"},
    {"state": "invalidated"}, {"status": "order_reconciled"},
    {"zone": {"low": 3999.0, "high": 4001.0,
              "level": 4000.0, "state": "filled"}},
    {"setup": {"status": "filled"}},
])
def test_setup_store_nested_terminal_status_refused(
        tmp_path, extra):
    store = _store(tmp_path)
    with pytest.raises((ValueError, SetupStoreError)):
        store.arm({**BASE, **extra})
    assert store.active() == []


def test_setup_store_restored_nested_terminal_named(tmp_path):
    store = _store(tmp_path)
    con = sqlite3.connect(tmp_path / "s.sqlite")
    payload = json.dumps({**BASE, "status": "filled"})
    con.execute(
        "INSERT INTO hot_scalp_setups (setup_id,symbol,"
        "strategy,direction,status,version,fencing_token,"
        "formed_at,armed_at,expires_at,updated_at,"
        "payload_json) VALUES (?,?,?,?,?,1,0,?,?,?,?,?)",
        ("hs-one", "XAUUSD", "breakout_retest", 1, "armed",
         NOW, NOW, NOW, NOW, payload))
    con.commit()
    con.close()
    with pytest.raises(SetupStoreError):
        store.active()


def test_setup_store_secret_synonyms_and_honest_shapes(tmp_path):
    store = _store(tmp_path)
    store.arm({**BASE, **HONEST, "pass_phrase": SEC,
               "pwd": SEC, "auth": SEC, "bearer": SEC,
               "note": "token count 5 session london pin bar",
               "placeholder": "password=<redacted>"})
    payload = store.active()[0]["payload"]
    assert SEC not in json.dumps(payload)
    assert SEC.encode() not in (tmp_path / "s.sqlite").read_bytes()
    for key, value in HONEST.items():
        assert payload[key] == value, key
    assert payload["note"] == "token count 5 session london pin bar"
    assert payload["placeholder"] == "password=<redacted>"


# --------------------------------------------------- Reconciler
def test_reconciler_plain_english_identities_dedup():
    r = Reconciler()
    r.submit("k-one", {})
    with pytest.raises(ValueError):
        r.submit("k-1", {"different": True})
    assert r.submit("k-1", {}) is r.outbox["k-one"]
    r.mark_unconfirmed("k-one")
    assert r.reconcile_one(
        "k-one", "filled",
        {"broker_fill_id": "fill one"})["action"] == "adopt_fill"
    r.submit("k2", {})
    r.mark_unconfirmed("k2")
    assert r.reconcile_one(
        "k2", "filled",
        {"broker_fill_id": "fill 1"})["action"] == "duplicate_fill"


def test_reconciler_secret_synonyms_and_honest_shapes():
    r = Reconciler()
    entry = r.submit("k", {**HONEST, "pass_phrase": SEC,
                           "pwd": SEC, "auth": SEC,
                           "note": "token count 5"})
    assert SEC not in json.dumps(entry.data)
    for key, value in HONEST.items():
        assert entry.data[key] == value, key
    assert entry.data["note"] == "token count 5"


def test_reconciler_drain_direct_mutation_toctou():
    r = Reconciler()
    assert r.try_complete()
    r.enqueue_holding("h1", {}, 1)

    def evil(entry):
        r.holding.append(HoldingEntry(
            idempotency_key="h2", data={}))
        return True

    out = r.drain_holding(revalidate=evil)
    assert not any(o["action"] == "drain" for o in out)
    assert {e.idempotency_key for e in r.holding} == {"h1", "h2"}


def test_reconciler_drain_sibling_mutation_toctou():
    r = Reconciler()
    assert r.try_complete()
    r.enqueue_holding("h1", {"x": 1}, 1)
    r.enqueue_holding("h2", {"x": 2}, 0)

    def evil(entry):
        if entry.idempotency_key == "h1":
            r.holding[1].data = {"x": 999}
        return True

    out = r.drain_holding(batch_size=2, revalidate=evil)
    assert not any(o["action"] == "drain" for o in out)
    assert {e.idempotency_key for e in r.holding} == {"h1", "h2"}


def test_reconciler_query_direct_mutation_toctou():
    r = Reconciler()
    r.submit("k", {"x": 1})
    r.mark_unconfirmed("k")

    def query(key):
        r.outbox["k"].data = {"x": 999}
        return "filled", {"broker_fill_id": "f1"}

    out = r.reconcile_all(query)
    assert not any(o["action"] == "adopt_fill" for o in out)
    assert r.outbox["k"].status == "UNKNOWN"
    assert r.try_complete() is False


# ---------------------------------------------- setup lifecycle
def _tracked(**kw):
    base = {"setup_id": "a-one", "parent_setup_id": "p1",
            "playbook": "fvg_limit", "route": "scan",
            "direction": 1, "entry_ref": 4000.0,
            "invalidation": 3995.0, "targets": [4010.0]}
    base.update(kw)
    return TrackedSetup(**base)


def test_lifecycle_plain_english_duplicate_refused(tmp_path):
    store = SetupLifecycleStore(tmp_path / "lc.json")
    assert store.register(_tracked(), ts=NOW)
    assert store.register(_tracked(setup_id="a-1"), ts=NOW) is False
    assert [s.setup_id for s in store.active()] == ["a-one"]


def test_lifecycle_secret_synonyms_and_honest_shapes(tmp_path):
    setup = _tracked(live_context={
        **HONEST, "pass_phrase": SEC, "pwd": SEC, "auth": SEC,
        "note": "token count 5 session london"})
    assert SEC not in json.dumps(setup.to_dict())
    for key, value in HONEST.items():
        assert setup.live_context[key] == value, key
    clean, _dropped = sanitize_context(
        {**HONEST, "pass_phrase": SEC, "pwd": SEC})
    assert SEC not in json.dumps(clean)
    for key, value in HONEST.items():
        assert clean[key] == value, key


def test_lifecycle_purge_save_placeholder_not_refused(tmp_path):
    path = tmp_path / "lc.json"
    row = _tracked().to_dict()
    row["live_context"] = {"note": "password=<redacted>",
                           "api_key": SEC}
    path.write_text(json.dumps({"setups": [row]}))
    store = SetupLifecycleStore(path)
    store.save()  # purge must land, not refuse its placeholder
    assert SEC not in path.read_text()


def test_registry_139_names_survive_lifecycle():
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    for name in PLAYBOOK_NAMES:
        setup = _tracked(playbook=name,
                         live_context={name: 1, **HONEST})
        assert setup.playbook == name
        assert setup.live_context[name] == 1


# ----------------------------------------------------- adoption
@pytest.mark.parametrize("kind,direction,want", [
    ("ioc limit", 1, "limit"), ("fok limit", -1, "limit"),
    ("at limit", 1, "limit"), ("limit price order", -1, "limit"),
    ("open limit", 1, "limit"), ("active limit", -1, "limit"),
    ("lmt", 1, "limit"), ("buy lmt order", 1, "limit"),
    ("stop price order", 1, "stop"), ("ioc stop", -1, "stop"),
])
def test_pending_filler_kind_adopted(tmp_path, kind, direction,
                                     want):
    r = _runner(tmp_path)
    r.executor._pendings = [PendingOrder(
        ticket=55, symbol=r.cfg.symbol, kind=kind,
        direction=direction, price=100.0, volume=0.01,
        sl=95.0 if direction > 0 else 105.0,
        tp=110.0 if direction > 0 else 90.0,
        magic=r.cfg.magic, alert_id="A1")]
    r._adopt_existing_pending(r.executor)
    assert 55 in r._pending_orders
    assert r._pending_orders[55].kind == want


@pytest.mark.parametrize("field", [
    "stop_price", "protective_stop", "profit_target",
    "target_level", "sl_value", "tp_value", "stop_value",
    "target_value", "stopLossPrice", "takeProfitPrice",
])
def test_owner_leg_synonym_field_never_replaced(tmp_path, field):
    r = _runner(tmp_path)
    pos = _pos(sl=None, tp=None)
    setattr(pos, field, 99.0)
    r.executor._positions = [pos]
    r._reconcile(100.0, {})
    assert r.executor.modifies == []
    assert r.alerts


def test_owner_manual_short_adoption_survives(tmp_path):
    ex = _Exec(stops_points=20)
    ex.ref = 3718.0
    r = _runner(tmp_path, ex)
    r._last_tick = {"mid": 3718.0, "bid": 3717.9,
                    "ask": 3718.1, "spread": 0.2}
    r._adoption_atr = lambda symbol: 10.0
    ex._positions = [_pos(direction=-1, entry_price=3700.0,
                          sl=None, tp=None, alert_id="A12c")]
    r._reconcile(3718.0, {})
    assert r.tick_manager.tickets() == [7]
    modifies = [m for m in ex.modifies if m[0] == 7]
    assert len(modifies) == 1
    _t, sl, tp = modifies[0]
    assert sl == pytest.approx(3733.0)
    assert sl > 3718.0
    assert 3700.0 - tp >= 1.50 * (sl - 3700.0) - 1e-9


# ------------------------------------------- naked / layer gate
@pytest.mark.parametrize("row", [
    NS(ticket=1, symbol="XAUUSD", direction=1,
       entry_price=2000.0, volume=0.04, magic=0, alert_id=""),
    NS(ticket=1, symbol="XAUUSD", direction=1,
       entry_price=2000.0, stop_loss=2100.0,
       volume=0.04, magic=0, alert_id=""),
    NS(ticket=1, symbol="XAUUSD", direction=1,
       entry_price=2000.0, stop_price=2100.0,
       volume=0.04, magic=0, alert_id=""),
])
def test_gated_naked_synonym_book_refuses(tmp_path, row):
    r = _risk_runner(tmp_path)
    r.executor._positions = [row]
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []
    assert res.reason_code == "path.unstopped_book"


def test_gated_layer_parent_pending_only_refuses(tmp_path):
    r = _risk_runner(tmp_path)
    base = OrderRequest(
        symbol="XAUUSD", direction=1, volume=0.04,
        stop_loss=1990.0, entry_ref=2000.0,
        targets=[2020.0], atr=5.0, alert_id="base-alert")
    r.tick_manager.open(ticket=101, request=base,
                        fill_price=2000.0, entry_bar=6,
                        broker_sl=1990.0)

    def pos(ticket):
        return Position(ticket=ticket, symbol="XAUUSD",
                        direction=1, volume=0.04,
                        entry_price=2000.0, sl=1990.0, tp=None,
                        magic=0, alert_id="")

    # Parent ticket exists at the broker only as a PENDING;
    # three manual positions fill the cap.  No exemption.
    r.executor._positions = [pos(2), pos(3), pos(4)]
    r.executor._pendings = [PendingOrder(
        ticket=101, symbol="XAUUSD", kind="limit", direction=1,
        price=2000.0, volume=0.04, sl=1990.0, tp=None,
        magic=0, alert_id="")]
    res = r._place_order_gated(
        r.executor, _req(is_layer=True), is_layer=True)
    assert res.ok is False and r.executor.orders == []
    assert res.reason_code == "path.max_positions"
