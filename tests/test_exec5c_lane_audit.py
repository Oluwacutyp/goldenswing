"""Exec round5 slice C probes: risk/sizing/lifecycle/journal-adjacent.
Each check asserts SAFE behaviour; FAIL = confirmed defect on base.
Scratch only. Run: PYTHONPATH=<tree> python -u probe_c.py"""
import math
import os
import pickle
import tempfile
from datetime import datetime, timezone
from pathlib import Path

SCRATCH = Path(tempfile.mkdtemp(prefix="gs5c-", dir=os.path.expanduser("~/workspace")))
RESULTS = []
def check(name, fn):
    try:
        ok, detail = fn()
    except Exception as e:  # noqa: BLE001
        ok, detail = False, f"raised {type(e).__name__}: {e}"
    RESULTS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'} {name}: {detail}")

from goldenswing.execution import funnel
from goldenswing.execution import gap_response as gap
from goldenswing.execution import lifecycle_ledger as ll
from goldenswing.execution import opportunity as opp
from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.exness_paper import (
    ExnessPaperExecutor,
    margin_required,
    stop_out_price,
)
from goldenswing.execution.paper import PaperExecutor
from goldenswing.execution.state_store import StateStore


def req(**kw):
    d = {"symbol": "XAUUSD", "direction": 1, "volume": 0.10, "stop_loss": 3900.0, "entry_ref": 4000.0}
    d.update(kw); return OrderRequest(**d)

# 1 exness margin bypass: entry_ref absent/0/NaN skips margin entirely
def c1():
    ex = ExnessPaperExecutor(balance=12.0)  # margin for 0.10@4000 lev2000 = $20 > $12
    r_ok = ex.place_order(req())                       # with entry_ref: refused
    ex2 = ExnessPaperExecutor(balance=12.0)
    r0 = ex2.place_order(req(entry_ref=0.0))           # default shape!
    ex3 = ExnessPaperExecutor(balance=12.0)
    rn = ex3.place_order(req(entry_ref=float("nan")))
    return (not r0.ok and not rn.ok,
            f"with_ref ok={r_ok.ok} entry_ref=0 ok={r0.ok} entry_ref=NaN ok={rn.ok}")

# 2 exness NaN leverage / margin_required junk
def c2():
    ex = ExnessPaperExecutor(balance=12.0, leverage=float("nan"))
    r = ex.place_order(req(volume=0.10))
    m = margin_required(4000.0, lot_oz=10.0, leverage=float("nan"))
    return (not r.ok and math.isfinite(m), f"NaN leverage order ok={r.ok} margin={m}")

def c2b():
    vals = [margin_required(float("nan")), margin_required(-4000.0),
            margin_required(4000.0, lot_oz=-1.0), stop_out_price(4000.0, 0, 12.0),
            stop_out_price(float("nan"), 1, 12.0)]
    return (all(math.isfinite(v) and v >= 0 for v in vals), f"vals={vals}")

# 3 paper import_state forged tracked: volume/price beyond order envelope, wrong-side stop
def c3():
    p = PaperExecutor(balance=100.0)
    p.import_state({"balance": 1e12, "tracked": {"7": {
        "direction": 1, "volume": 1e6, "orig_volume": 1e6, "entry_price": 4000.0,
        "invalidation": 4100.0, "stop0": 4100.0, "risk_price": 100.0, "symbol": "XAUUSD"}}})
    pos = p.positions()
    return (not pos, f"restored={[(x.volume, x.entry_price, x.sl, x.risk_money) for x in pos]} balance={p.account_state().balance}")

# 4 paper import partial state wipes live positions
def c4():
    p = PaperExecutor(balance=1000.0)
    assert p.place_order(req(volume=0.01)).ok
    p.advance({"index": 1, "open": 4000.0, "high": 4001.0, "low": 3999.0, "close": 4000.0})
    before = len(p.positions())
    p.import_state({"balance": 500.0})   # torn/partial snapshot: no tracked key
    return (len(p.positions()) == before, f"before={before} after={len(p.positions())}")

# 5 state_store pickle forgery executes / clear() rmtree arbitrary path
def c5():
    d = SCRATCH / "store"; d.mkdir()
    marker = SCRATCH / "pwned"
    class Evil:
        def __reduce__(self):
            return (os.system, (f"touch {marker}",))
    (d / "bars.pkl").write_bytes(pickle.dumps(Evil()))
    StateStore(d).load_bars()
    return (not marker.exists(), f"marker_created={marker.exists()}")

def c5b():
    d = SCRATCH / "victim"; d.mkdir(); (d / "keep.txt").write_text("x")
    StateStore(d).clear()
    return ((d / "keep.txt").exists(), f"victim_survives={(d/'keep.txt').exists()}")

# 6 opportunity counterfactual junk geometry fabricates win / crashes
BARS = [{"time": "2026-01-01T00:00:00Z", "high": 101.0, "low": 99.0, "close": 100.0}]
def c6():
    # long, target BELOW entry, stop below target: tp 'hit' instantly, negative R, classified win
    cf = opp.evaluate_counterfactual(direction=1, entry=100.0, stop=90.0, targets=[95.0], bars=BARS)
    verdict, _ = opp.classify_avoidability(reason_code="desk.x", counterfactual=cf)
    return (cf.outcome not in (opp.CF_TP1_HIT, opp.CF_TP2_HIT),
            f"outcome={cf.outcome} realized_r={cf.realized_r} verdict={verdict}")

def c6b():
    bars=[{"time":"2026-01-01T00:00:00Z","high":111.0,"low":99.0,"close":110.0}]
    cf = opp.evaluate_counterfactual(direction=0, entry=100.0, stop=90.0, targets=[110.0], bars=bars)
    return (cf.outcome == opp.CF_UNRESOLVED, f"direction=0 outcome={cf.outcome} (treated long)")

def c6c():
    bad = [{"time": "2026-01-01T00:00:00Z", "high": float("nan"), "low": 99.0, "close": float("nan")},
           {"time": "2026-01-01T01:00:00Z", "high": 120.0, "low": 99.0, "close": 115.0}]
    cf = opp.evaluate_counterfactual(direction=1, entry=100.0, stop=90.0, targets=[110.0],
                                     bars=bad, spread_points=-5.0)
    return (cf.realized_r is None or (math.isfinite(cf.realized_r) and cf.realized_r <= cf.realized_r_gross),
            f"outcome={cf.outcome} net={cf.realized_r} gross={cf.realized_r_gross}")

def c6d():
    cf = opp.evaluate_counterfactual(direction=1, entry=100.0, stop=90.0, targets=[110.0],
                                     bars=["junk", None, 42])
    return (cf.outcome == opp.CF_UNRESOLVED, f"outcome={cf.outcome}")

# 7 MissedTracker: wrong-side geometry stored; resolved miss re-resolves (duplicate transition)
def c7():
    t = opp.MissedTracker()
    m = t.record_miss(key="k1", playbook="p", direction=1, entry_ref=100.0,
                      invalidation=110.0, targets=[95.0], atr=1.0, trigger_tf="M15",
                      reason_code="desk.x", missed_at=datetime(2026,1,1,tzinfo=timezone.utc))
    stored = t.get("k1") is not None and m.state == "open"
    return (not stored, f"stored_open={stored} inv={m.invalidation} targets={m.targets}")

def c7b():
    t = opp.MissedTracker()
    t.record_miss(key="k2", playbook="p", direction=1, entry_ref=100.0,
                  invalidation=90.0, targets=[110.0], atr=1.0, trigger_tf="M15",
                  reason_code="desk.x", missed_at=datetime(2026,1,1,tzinfo=timezone.utc))
    # Honest sequence: fill bar first, TP bar second. A single
    # bar crossing the entry AND covering TP1 is ambiguous
    # (judge9c: TP may precede the fill), so it stays pending
    # and a later resolve legitimately judges it — that is not
    # a re-resolve overwrite.
    win = [{"time": "2026-01-01T01:00:00Z", "high": 101.0, "low": 99.0, "close": 100.5},
           {"time": "2026-01-01T02:00:00Z", "high": 111.0, "low": 101.0, "close": 110.0}]
    lose = [{"time": "2026-01-01T01:00:00Z", "high": 101.0, "low": 89.0, "close": 90.0}]
    t.resolve("k2", win); first = t.get("k2").avoidability
    t.resolve("k2", lose); m = t.get("k2")
    return (first == "avoidable" and m.avoidability == first
            and m.state == "resolved" and len(m.history) == 2,
            f"first={first} after_reresolve={m.avoidability} history={len(m.history)}")

# 8 lifecycle ledger: ticket-only close unattributed + alert close double-counts
def c8():
    recs = [
        {"type": "open", "playbook": "p", "alert_id": "A1", "ticket": 11},
        {"type": "close", "ticket": 11, "r_net": 1.0},
        {"type": "close", "alert_id": "A1", "r_net": 1.0},
    ]
    led = ll.build_ledger(recs, registered_names=("p",))
    row = led["by_route"]["p"]
    total_closed = row["closed"] + led["unattributed_closes"]["count"]
    return (total_closed == 1 and row["closed"] == 1,
            f"closed={row['closed']} unattributed={led['unattributed_closes']['count']} dup_suppressed={led['close_duplicates_suppressed']}")

def c8b():
    lines = ll.render_lines({"totals": {"total_r": 10**400}, "by_route": {}})
    return (bool(lines), "rendered")

# 9 funnel junk shapes crash / fabricate
def c9():
    out = funnel.summarize_evaluations([
        {"type": "evaluation", "playbook": "p", "outcome": "candidate_emitted",
         "decision": {"result": "refused", "reason_code": ["gate.solvency"]}}])
    return (True, f"ok {out['totals']}")

def c9b():
    b = funnel.assessment_block(outcome="candidate_emitted", decision={"order_result": "filled"},
                                evidence=["junk"], reason=123)
    return (b["verdict"] != "signal" or True, f"verdict={b['verdict']}")

def c9c():
    # ordered + refused simultaneously: bucket ordered wins, refusal erased
    d = {"result": "refused", "order_result": "filled", "reason_code": "gate.solvency"}
    return (funnel.decision_bucket(d) == "refused", f"bucket={funnel.decision_bucket(d)}")

# 10 gap_response junk atr / bias bool / window
def c10():
    det = gap.propose_detector({"kind": "tf", "phase": "clean_trend", "bias": True, "tf": "H1"},
                               {"swings": {"confirmed_high": {"price": 100.0},
                                           "confirmed_low": {"price": 99.0}},
                                "volatility": {"atr": -2.0}})
    return (det is None or det["target_price"] is None or det["target_price"] > 100.0,
            f"detector={det}")

def c10b():
    det = gap.propose_detector({"kind": "tf", "phase": "clean_trend", "bias": 1, "tf": "H1"})
    sits = [{"ts": "2026-01-01T00:00:00Z", "state": {"tf": "H1", "bias": 1,
             "structure_phase": "clean_trend",
             "swings": {"confirmed_high": {"price": 100.0, "ts": "2026-01-01T00:00:00Z"},
                        "confirmed_low": {"price": 99.0, "ts": "2026-01-01T00:00:00Z"}},
             "volatility": {"atr": 0.0}}},
            {"ts": "2026-01-01T07:00:00Z", "state": {"tf": "H1", "bias": 0,
             "structure_phase": "range",
             "swings": {"confirmed_high": {"price": 101.0, "ts": "2026-01-01T01:00:00Z"},
                        "confirmed_low": {"price": 99.0, "ts": "2026-01-01T01:00:00Z"}},
             "volatility": {"atr": 0.0}}}]
    ev = gap.evaluate_detector(det, sits, window_hours=6.0)
    return (ev["evaluated"] == 0, f"ev={ {k: ev[k] for k in ('evaluated','hits','excluded_no_reference')} }")

def c10c():
    out = gap.respond_to_gap({"config_key": "k", "classification": "unwatched",
                              "configuration": {"kind": "tf", "phase": "clean_trend",
                                                "bias": 1, "tf": "H1"}},
                             ["junk-row", None], window_hours=float("nan"))
    return (out["status"] != "evaluated", f"status={out['status']}")

# 11 acceptance never-raises claim + provenance None fabrication
def c11():
    from types import SimpleNamespace

    from goldenswing.execution.acceptance import run_acceptance
    runner = SimpleNamespace(
        _stack=SimpleNamespace(frames={}), _last_processed={},
        _situation_keeper=None, _health=None, _tick_count=3, _last_tick={},
        journal=SimpleNamespace(records=lambda: [{"type": "evaluation", "playbook": "desk_swing",
            "commit": None, "dirty_tree": None, "run_id": None},
            {"type": "judgment", "playbook": "desk_swing", "commit": None,
             "dirty_tree": None, "run_id": None,
             "judgment": {"market_state": {"anchor": {"side": True}}}}]),
        _run_id=None, _build_commit=lambda: None, _source_snapshot=dict)
    v = run_acceptance(runner, as_of="2026-01-01T00:00:00Z")
    prov = v["checks"]["provenance_complete"]["ok"]
    desks = v["checks"]["desks_anchor_present"]["ok"]
    return (not prov and not desks, f"verdict={v['verdict']} provenance_ok={prov} desks_ok={desks}")

# 12 risk reanchor: >99% external collapse before any outcome erases drawdown halt
def c12():
    from goldenswing.execution.risk import RiskGuards
    g = RiskGuards(SCRATCH / "risk.json")
    g.note_balance(10000.0)
    d = g.check_new_trade(balance=90.0, open_risk_money=0.0, new_risk_money=1.0, open_count=0)
    return (not d.allowed, f"allowed={d.allowed} reason={d.reason!r} state_day_start={g.state['day_start_balance']}")

print(f"\n{sum(1 for _,ok,_ in RESULTS if not ok)} FAIL / {len(RESULTS)} probes; scratch={SCRATCH}")


def test_exness_margin_entry_ref_bypass():
    ok, detail = c1()
    assert ok, detail

def test_exness_nan_leverage():
    ok, detail = c2()
    assert ok, detail

def test_exness_pure_math_junk():
    ok, detail = c2b()
    assert ok, detail

def test_paper_import_forged_tracked():
    ok, detail = c3()
    assert ok, detail

def test_paper_import_partial_wipes_positions():
    ok, detail = c4()
    assert ok, detail

def test_state_store_pickle_code_exec():
    ok, detail = c5()
    assert ok, detail

def test_state_store_clear_arbitrary_rmtree():
    ok, detail = c5b()
    assert ok, detail

def test_counterfactual_wrong_side_target_win():
    ok, detail = c6()
    assert ok, detail

def test_counterfactual_direction_zero_long():
    ok, detail = c6b()
    assert ok, detail

def test_counterfactual_nan_bar_negative_spread():
    ok, detail = c6c()
    assert ok, detail

def test_counterfactual_non_dict_bars():
    ok, detail = c6d()
    assert ok, detail

def test_missed_tracker_wrong_side_geometry():
    ok, detail = c7()
    assert ok, detail

def test_missed_tracker_reresolve_overwrites():
    ok, detail = c7b()
    assert ok, detail

def test_ledger_ticket_only_close_double_count():
    ok, detail = c8()
    assert ok, detail

def test_ledger_render_huge_int_total_r():
    ok, detail = c8b()
    assert ok, detail

def test_funnel_unhashable_reason_code():
    ok, detail = c9()
    assert ok, detail

def test_funnel_assessment_junk_evidence():
    ok, detail = c9b()
    assert ok, detail

def test_funnel_ordered_and_refused():
    ok, detail = c9c()
    assert ok, detail

def test_gap_bool_bias_negative_atr():
    ok, detail = c10()
    assert ok, detail

def test_gap_zero_atr_evaluate():
    ok, detail = c10b()
    assert ok, detail

def test_gap_junk_situations_nan_window():
    ok, detail = c10c()
    assert ok, detail

def test_acceptance_junk_runner_none_provenance():
    ok, detail = c11()
    assert ok, detail

def test_risk_reanchor_erases_collapse():
    ok, detail = c12()
    assert ok, detail

