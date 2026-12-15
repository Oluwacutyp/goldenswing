"""Book4 slice C degenerate audit: lifecycle / scenario book /
reconciliation must fail closed on corrupt, duplicate, stale or
junk state — never fabricate, adopt or drop wrongly."""
import json
import math
import pathlib

import pytest

from goldenswing.alerts.positions import PositionNotifier
from goldenswing.engine.reconciliation import Reconciler
from goldenswing.execution import candidate_lifecycle as cl
from goldenswing.execution.scenario_book import (
    STATE_KIND,
    ScenarioBook,
    ScenarioBookStateError,
    pair_relationship,
    targets_as_prices,
)
from goldenswing.execution.setup_lifecycle import (
    SetupLifecycleStore,
    TrackedSetup,
    sanitize_context,
    trigger_kind_for,
)
from goldenswing.live import reconcile as lr

NAN = float("nan")
INF = float("inf")


# ------------------------------------------------ candidate lifecycle
@pytest.mark.parametrize("direction", [True, 0, 2, 1.9, "1", None])
def test_instance_key_junk_direction(direction):
    with pytest.raises((TypeError, ValueError)):
        cl.instance_key("p", pattern_ts="t", direction=direction,
                        level=100.0)


@pytest.mark.parametrize("level", [NAN, INF, -5.0, 0.0, True, "100"])
def test_instance_key_junk_level(level):
    with pytest.raises((TypeError, ValueError)):
        cl.instance_key("p", pattern_ts="t", direction=1, level=level)


@pytest.mark.parametrize("playbook,ts", [("", "t"), (None, "t"),
                                         ("p", None), ("p", "")])
def test_instance_key_junk_identity(playbook, ts):
    with pytest.raises((TypeError, ValueError)):
        cl.instance_key(playbook, pattern_ts=ts, direction=1,
                        level=100.0)


@pytest.mark.parametrize("age,window", [(1.9, 1), (True, 1), (NAN, 1),
                                        (INF, 1), ("0", 1), (0, NAN),
                                        (0, -1), (0, "1"), (0, True)])
def test_assess_junk_age_or_window_stamps_ineligible(age, window):
    ok, code, _ = cl.assess_eligibility(
        source="live_close", touch_age_bars=age,
        validity_window_bars=window)
    assert ok is False and code is not None


def test_provenance_never_upgrades_junk():
    prov = cl.provenance_block(
        key="k", formation_ts=1, touch_ts=2, created_ts=3,
        evaluated_bar_ts=4, evaluation_ts=5, source="live_close",
        touch_age_bars=0.9, validity_window_bars=NAN,
        eligible="false", eligibility_code="made.up")
    assert prov["execution_eligible"] is False
    assert prov["touch_age_bars"] is None
    assert prov["validity_window_bars"] is None
    assert prov["eligibility_code"] == "gate.data"


# ------------------------------------------------ setup lifecycle
def _setup(sid="s1", **kw):
    base = {"setup_id": sid, "parent_setup_id": sid,
            "playbook": "p", "route": "r", "direction": 1,
            "entry_ref": 100.0, "invalidation": 99.0,
            "targets": [102.0]}
    base.update(kw)
    return TrackedSetup(**base)


def test_sanitize_context_degenerate():
    clean, dropped = sanitize_context(
        {"x": NAN, "y": INF, 1: "a", "1": "b", "ok": 1.5})
    assert clean == {"1": "a", "ok": 1.5} and dropped == 3
    cyc = {}
    cyc["self"] = cyc
    clean, dropped = sanitize_context(cyc)
    assert clean == {} and dropped == 1
    assert sanitize_context([1]) == ({}, 1)
    assert sanitize_context(None) == ({}, 0)


def test_trigger_kind_junk():
    assert trigger_kind_for("M5") == "m5_trigger_fire"
    for junk in (None, "", "H1\nFAKE", "h 1", 5):
        with pytest.raises((TypeError, ValueError)):
            trigger_kind_for(junk)


@pytest.mark.parametrize("payload", [
    {"foo": 1},
    {"setups": [_setup().to_dict(),
                {**_setup().to_dict(), "direction": -1}]},
    {"setups": [{**_setup().to_dict(), "stage": "banana"}]},
    {"setups": [{**_setup().to_dict(), "direction": "x"}]},
    {"setups": [{**_setup().to_dict(), "setup_id": ""}]},
    {"setups": [{**_setup().to_dict(), "history": "abc"}]},
    {"setups": [{**_setup().to_dict(), "ticket": True}]},
])
def test_setup_store_corrupt_state_raises(tmp_path, payload):
    path = tmp_path / "s.json"
    path.write_text(json.dumps(payload))
    with pytest.raises((TypeError, ValueError)):
        SetupLifecycleStore(path)


def test_setup_transition_junk_and_ticket(tmp_path):
    store = SetupLifecycleStore(tmp_path / "s.json")
    assert store.register(_setup(), ts="t0")
    assert store.transition("s1", "banana", ts="t1") is None
    assert store.get("s1").stage == "candidate_detected"
    assert store.transition("s1", "order_submitted", ts="t1",
                            ticket=True) is None
    assert store.get("s1").stage == "candidate_detected"
    for stage in ("setup_armed", "trigger_fired", "execution_evaluated"):
        assert store.transition("s1", stage, ts="t1") is not None
    ev = store.transition("s1", "order_submitted", ts="t1",
                          ticket=7)
    assert ev is not None and store.by_ticket(7).setup_id == "s1"
    assert store.by_ticket(7.9) is None
    assert store.by_ticket(True) is None
    assert store.active(direction=True) == []


def test_setup_from_dict_no_aliasing():
    d = _setup().to_dict()
    obj = TrackedSetup.from_dict(d)
    d["targets"].append(999.0)
    d["live_context"]["x"] = 1
    assert obj.targets == [102.0]
    assert "x" not in obj.live_context


def test_setup_save_failure_rolls_back(tmp_path, monkeypatch):
    store = SetupLifecycleStore(tmp_path / "s.json")

    def boom():
        raise OSError("disk")

    monkeypatch.setattr(store, "save", boom)
    with pytest.raises(OSError):
        store.register(_setup(), ts="t0")
    assert store.get("s1") is None


# ------------------------------------------------ scenario book
def _propose(book, sid="s1", **kw):
    args = {"ts": "t", "family": "f", "route": "r",
            "direction": 1, "horizon": "intraday", "clocks": {},
            "geometry": {"entry": 100.0, "stop": 99.0,
                         "targets": [102.0]},
            "invalidation_terms": []}
    args.update(kw)
    return book.propose_scenario(sid, **args)


def test_scenario_junk_state_and_extras():
    book = ScenarioBook()
    with pytest.raises((TypeError, ValueError)):
        _propose(book, initial_state="banana")
    with pytest.raises((TypeError, ValueError)):
        _propose(book, sid="")
    _propose(book, extras={"state": "entered", "ticket": 777,
                           "scenario_id": "other",
                           "provenance": {"k": 1}})
    sc = book.scenarios["s1"]
    assert sc["state"] == "proposed" and sc["ticket"] is None
    assert sc["scenario_id"] == "s1"
    assert sc["provenance"] == {"k": 1}
    assert book.sync_scenario("s1", ts="t",
                              to_state="closed-ish") == []
    assert book.scenarios["s1"]["state"] == "proposed"
    assert book.sync_scenario("s1", ts="t",
                              close_reason="banana") == []
    assert "s1" in book.scenarios


def test_scenario_geometry_patch_cannot_corrupt():
    book = ScenarioBook()
    _propose(book)
    book.sync_scenario("s1", ts="t", geometry_patch={
        "entry": 50.0, "stop": 200.0, "targets": [1.0]})
    assert book.scenarios["s1"]["geometry"]["entry"] == 100.0
    book.sync_scenario("s1", ts="t",
                       geometry_patch={"targets": [103.0]})
    assert book.scenarios["s1"]["geometry"]["targets"] == [103.0]


def test_scenario_note_position_junk_ticket():
    book = ScenarioBook()
    _propose(book)
    for junk in (True, 1.9, "7", -1, 0, NAN):
        assert book.note_position("s1", junk, ts="t") == []
        assert book.scenarios["s1"]["state"] == "proposed"
    assert book.scenario_for_ticket(True) is None


def test_scenario_restore_junk_fields():
    base = {"scenario_id": "s1", "family": "f", "direction": "x",
            "state": "proposed", "clocks": "junk",
            "geometry": "junk", "version": "x", "history": "junk",
            "standing": "junk"}
    state = {"kind": STATE_KIND, "version": 1, "seq": 1,
             "scenarios": {"s1": base}, "closed": [],
             "relationships": {}}
    with pytest.raises(ScenarioBookStateError):
        ScenarioBook().restore(state)
    good = {**base, "direction": 1, "clocks": {}, "geometry": {},
            "version": 1, "history": [], "standing": {}}
    state["scenarios"]["s1"] = good
    state["closed"] = [{"scenario_id": "s1"}]
    with pytest.raises(ScenarioBookStateError):
        ScenarioBook().restore(state)


def test_scenario_cycle_junk_inputs_do_not_close_or_poison():
    book = ScenarioBook()
    _propose(book)
    book.note_position("s1", 7, ts="t")
    assert book.scenarios["s1"]["state"] == "entered"
    book.cycle(ts="t", open_tickets=["x"])  # junk: no close
    assert "s1" in book.scenarios
    book.cycle(ts="t", assessment={"scenarios": [
        {"name": "bullish", "p": NAN}, {"name": "bearish", "p": 5},
        "junk"]})
    standing = book.scenarios["s1"]["standing"]
    assert standing["p"] is None or math.isfinite(standing["p"])


def test_pair_relationship_and_targets_junk():
    kind, _ = pair_relationship(
        {"direction": "x", "geometry": {"entry": NAN}},
        {"direction": 1, "geometry": {}})
    assert kind == "independent"
    with pytest.raises((TypeError, ValueError)):
        targets_as_prices("102")


# ------------------------------------------------ engine reconciliation
def test_reconciler_resolved_never_reopens():
    r = Reconciler()
    r.submit("k", {})
    r.mark_unconfirmed("k")
    assert r.reconcile_one("k", "filled",
                           {"broker_fill_id": "f1"})["action"] \
        == "adopt_fill"
    out = r.reconcile_one("k", "absent", {})
    assert out["action"] != "resubmit_same_key"
    r.mark_unconfirmed("k")
    assert r.outbox["k"].status == "RESOLVED"


def test_reconciler_no_fabricated_adoption():
    r = Reconciler()
    r.submit("k", {})
    r.mark_unconfirmed("k")
    assert r.reconcile_one("k", "filled", {})["action"] \
        == "hold_unknown"
    assert r.reconcile_one("k", "working", {})["action"] \
        == "hold_unknown"
    assert r.reconcile_one("k", "filled", "junk")["action"] \
        == "hold_unknown"


def test_reconciler_duplicate_submit_and_live_fence():
    r = Reconciler()
    r.submit("k", {"a": 1})
    r.mark_unconfirmed("k")
    r.reconcile_one("k", "unknown", {})
    with pytest.raises((TypeError, ValueError)):
        r.submit("k", {"a": 2})
    assert r.outbox["k"].status == "UNKNOWN"
    r2 = Reconciler()
    assert r2.try_complete()
    r2.submit("k2", {})
    assert r2.phase != "LIVE"
    r2.enqueue_holding("h", {})
    assert r2.drain_holding() == []


def test_reconciler_holding_degenerate():
    r = Reconciler()
    r.try_complete()
    r.enqueue_holding("h", {})
    r.enqueue_holding("h", {})
    assert len(r.holding) == 1
    assert r.drain_holding(batch_size=-1) == []
    assert len(r.holding) == 1

    def boom(_entry):
        raise RuntimeError("boom")

    out = r.drain_holding(revalidate=boom)
    assert len(r.holding) == 1  # not silently dropped
    assert out and out[0]["action"] != "drain"


def test_reconciler_admin_override_atomic():
    r = Reconciler()
    r.submit("k", {})
    r.mark_unconfirmed("k")
    r.reconcile_one("k", "filled", {"broker_fill_id": "f1"})
    r.submit("k2", {})
    r.mark_unconfirmed("k2")
    r.reconcile_one("k2", "unknown", {})
    out = r.admin_override(command_id="c1", key="k2",
                           resolution="adopt",
                           detail={"broker_fill_id": "f1"})
    assert out["action"] == "rejected"  # duplicate fill
    out = r.admin_override(command_id="c2", key="k2",
                           resolution="adopt",
                           detail={"broker_fill_id": "f2",
                                   "x": object()})
    assert out["action"] == "rejected"
    assert r.outbox["k2"].status == "UNKNOWN"
    assert "c2" not in r.processed_override_ids


# ------------------------------------------------ live reconciliation
class _Tracker:
    def __init__(self):
        self.zones = []


def _journal(tmp_path, rows, name="j.jsonl"):
    path = tmp_path / name
    path.write_text("\n".join(json.dumps(x) for x in rows) + "\n")
    return str(path)


_FILL = {"v": 2, "type": "fill", "trade_id": "t1", "seq": 1,
         "side": "buy", "qty": 1.0}


def test_live_duplicate_broker_close_no_duplicate_summary(tmp_path):
    jp = _journal(tmp_path, [_FILL])
    close = {"trade_id": "t1", "close_price": 101.0,
             "close_qty": 1.0, "reason": "stop", "r_multiple": 1.0}
    with pytest.raises((TypeError, ValueError)):
        lr.reconcile_positions(jp, [], [close, dict(close)],
                               _Tracker(), "g0", "g1", 100.0)
    assert '"type": "trade"' not in pathlib.Path(jp).read_text()


def test_live_vanished_and_untracked_need_review(tmp_path):
    jp = _journal(tmp_path, [_FILL])
    rep = lr.reconcile_positions(jp, [], [], _Tracker(),
                                 "g0", "g1", 100.0)
    assert rep.needs_review == ["t1"] and rep.trades_closed == []
    jp2 = _journal(tmp_path, [], name="j2.jsonl")
    rep = lr.reconcile_positions(
        jp2, [{"trade_id": "tx", "qty": 1.0}], [], _Tracker(),
        "g0", "g1", 100.0)
    assert rep.needs_review == ["tx"]


@pytest.mark.parametrize("close", [
    {"trade_id": "t1", "close_price": NAN, "reason": "stop",
     "r_multiple": INF},
    {"trade_id": "t1", "close_price": -1.0, "reason": "stop"},
    {"trade_id": "", "close_price": 101.0, "reason": "stop"},
    {"trade_id": "t1", "close_price": 101.0, "close_qty": -1},
    "junk",
])
def test_live_junk_broker_close_writes_nothing(tmp_path, close):
    jp = _journal(tmp_path, [_FILL])
    before = pathlib.Path(jp).read_text()
    with pytest.raises((TypeError, ValueError)):
        lr.reconcile_positions(jp, [], [close], _Tracker(),
                               "g0", "g1", 100.0)
    assert pathlib.Path(jp).read_text() == before


def test_live_junk_fill_and_heat(tmp_path):
    jp = _journal(tmp_path, [{**_FILL, "side": "banana",
                              "qty": "x"}])
    assert lr._open_trade_ids(jp) == {}
    with pytest.raises((TypeError, ValueError)):
        lr.compute_heat([{"risk_pct": NAN}])
    with pytest.raises((TypeError, ValueError)):
        lr.compute_heat([{"risk_pct": -5.0}])
    assert lr.compute_heat([{"risk_pct": 1.5}, {}]) == 1.5


def test_live_divergence_rerun_still_needs_review(tmp_path):
    jp = _journal(tmp_path, [_FILL, {"v": 2, "type": "trade",
                                     "trade_id": "t1", "seq": 2}])
    first = lr.reconcile_positions(
        jp, [{"trade_id": "t1", "qty": 1.0}], [], _Tracker(),
        "g0", "g1", 100.0)
    second = lr.reconcile_positions(
        jp, [{"trade_id": "t1", "qty": 1.0}], [], _Tracker(),
        "g0", "g1", 100.0)
    assert first.needs_review == ["t1"]
    assert second.needs_review == ["t1"]
    assert pathlib.Path(jp).read_text().count("divergence") == 1


def test_live_unresolved_junk_record(tmp_path):
    jp = _journal(tmp_path, [{"v": 2, "type": "reconciliation",
                              "needs_review": True,
                              "event": "x"}])
    assert lr._unresolved_divergences(jp) == {}


# ------------------------------------------------ position alerts
def test_position_alert_small_values_not_zeroed():
    n = PositionNotifier()
    text = n.on_fill(ticket=0, alert_id="a", direction=1,
                     fill_price=0.04, volume=0.001, stop=0.03)
    assert "ticket unknown" in text
    assert "0.00 lots" not in text
    assert "entry 0.04" in text
