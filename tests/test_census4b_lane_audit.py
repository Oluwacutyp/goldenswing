"""Census4 slice B — routes/routing degenerate fail-closed.

Registry-derived routes, dispatch and timeframe routing:
junk TF/stage/clock vocabulary must never scan, register or
order; duplicate TFs scan once; unknown earner/native names
are named refusals; every tradeable route (native earners,
desks) is present in the derived route table and graded by
book evaluation under both of its judgment stamps.
"""
from __future__ import annotations

from types import SimpleNamespace

import pandas as pd

from goldenswing.backtest.harness import Outcome
from goldenswing.charts.signal_model import chart_clocks_for
from goldenswing.execution import book_evaluation as be
from goldenswing.execution import evaluation as ev
from goldenswing.execution import mt5_runner as MR
from goldenswing.golden.detector import GoldenSignal
from goldenswing.modes.routing import CellStats, RouteTable, derive_route_table
from goldenswing.playbooks.base import Candidate


def _frame(n=40):
    idx = pd.date_range("2026-01-01", periods=n, freq="15min",
                        tz="UTC")
    return pd.DataFrame(
        {"open": 1.0, "high": 2.0, "low": 0.5, "close": 1.0},
        index=idx)


# ---------------------------------------------------------- dispatch vocab

def test_junk_range_stage_scans_nothing():
    calls = []
    stub = SimpleNamespace(
        _stack=SimpleNamespace(frames={"H1": _frame()}),
        _live_setup={},
        journal=SimpleNamespace(log_note=lambda *a, **k: None),
        _sweep_eval_one=lambda *a, **k: calls.append(k.get("clock")))
    run = MR.MT5Runner._run_range_family.__get__(stub)
    for stage in ("banana", "", None, "H1", "h4", 42):
        run(stage, {}, source="live_close")
    assert calls == []
    run("h1_refinement", {}, source="live_close")
    assert calls and set(calls) == {"h1_refinement"}


def test_family_tf_list_deduped_and_junk_closed():
    calls = []
    stub = SimpleNamespace(
        _stack=SimpleNamespace(frames={"H1": _frame()}),
        _live_setup={},
        journal=SimpleNamespace(log_note=lambda *a, **k: None),
        _journal_vol_arm=lambda *a, **k: None,
        _sweep_eval_one=lambda spec, *a, **k: calls.append(spec.name))
    run = MR.MT5Runner._run_vol_expansion_family.__get__(stub)
    run(("H1", "H1", "banana", None, 42), {}, source="live_close")
    assert len(calls) == len(set(calls)) == 2
    calls.clear()
    for junk in (None, "H1", 42, {"H1": 1}):
        run(junk, {}, source="live_close")
    assert calls == []


def test_route_tf_list_exact():
    assert MR._route_tf_list(["H1", "H1", "M15"], ("H1", "M15")) \
        == ["H1", "M15"]
    assert MR._route_tf_list("H1", ("H1",)) == []
    assert MR._route_tf_list([b"H1", True], ("H1",)) == []


# ---------------------------------------------------------- native route identity

class _PB:
    def __init__(self, direction=1, index=39):
        self.direction, self.index = direction, index

    def candidates(self, ctx):
        sig = GoldenSignal(
            index=self.index, timestamp=ctx.df.index[-1],
            direction=self.direction, score=60.0, kind="x",
            entry_ref=4005.0, invalidation=4000.0,
            targets=[4015.0], atr=4.0)
        out = Outcome(signal=sig, entry_index=self.index,
                      exit_index=self.index, exit_reason="target",
                      r_net=1.0, hold_bars=0)
        return [Candidate(playbook="x", outcome=out,
                          base_score=60.0, thesis="t", context={})]


def _desk_stub(routed):
    return SimpleNamespace(
        cfg=SimpleNamespace(disabled_playbooks=(), symbol="XAUUSD"),
        _last_tick=None, _x_last=None, _x_dis=False,
        journal=SimpleNamespace(log_note=lambda *a, **k: None),
        _check_native_pendings=lambda *a, **k: None,
        _routed_instances_get=lambda: set(),
        _emit_eval=lambda **k: None,
        _execute_consolidated_candidate=lambda *a, **k: routed.append(
            k.get("name")))


def test_desk_native_unknown_name_or_clock_never_routes():
    for name, clock in [("banana_pb", "M15"), ("qm_m15", "H4"),
                        ("qm_m15", "banana"), ("sweep_reversal", "H1"),
                        (None, "M15"), ("qm_m15", None)]:
        routed = []
        out = MR.MT5Runner._run_desk_native.__get__(_desk_stub(routed))(
            name, _PB(), _frame(), clock, {},
            cursor_attr="_x_last", disabled_attr="_x_dis")
        assert out == [] and routed == [], (name, clock)


def test_desk_native_junk_candidate_never_routes():
    for pb in (_PB(direction=2), _PB(direction=0),
               _PB(direction=True), _PB(direction="1"),
               _PB(index=-1), _PB(index=40), _PB(index=39.0),
               _PB(index=True)):
        routed = []
        out = MR.MT5Runner._run_desk_native.__get__(_desk_stub(routed))(
            "qm_m15", pb, _frame(), "M15", {},
            cursor_attr="_x_last", disabled_attr="_x_dis")
        assert routed == [], (pb.direction, pb.index, out)
    routed = []
    out = MR.MT5Runner._run_desk_native.__get__(_desk_stub(routed))(
        "qm_m15", _PB(), _frame(), "M15", {},
        cursor_attr="_x_last", disabled_attr="_x_dis")
    assert routed == ["qm_m15"] and len(out) == 1


def test_levels_h4_trigger_clock_is_declared():
    # levels_h4_sup_buy: native H4, trigger M15 — the wrapper
    # scans M15 and that clock must stay routable.
    routed = []
    out = MR.MT5Runner._run_desk_native.__get__(_desk_stub(routed))(
        "levels_h4_sup_buy", _PB(), _frame(), "M15", {},
        cursor_attr="_x_last", disabled_attr="_x_dis")
    assert routed == ["levels_h4_sup_buy"] and len(out) == 1


def test_unknown_earner_and_junk_clock_named_not_crash():
    notes = []
    stub = SimpleNamespace(
        journal=SimpleNamespace(log_note=notes.append),
        _EARNERS=MR.EARNER_ROUTES,
        _stack=SimpleNamespace(frames={}))
    assert MR.MT5Runner._run_earner.__get__(stub)("banana", {}) == []
    assert MR.MT5Runner._run_earner.__get__(stub)(None, {}) == []
    MR.MT5Runner._run_earners.__get__(stub)("banana", {})
    MR.MT5Runner._run_earners.__get__(stub)(None, {})
    assert len(notes) == 4


def test_earner_clocks_cover_every_earner():
    assert MR.EARNER_CLOCKS == frozenset(
        clock for _cls, clock in MR.EARNER_ROUTES.values())
    # Every native spec is bespoke or an earner — none missing.
    from goldenswing.execution.playbook_registry import NATIVE_SPECS
    assert {s.name for s in NATIVE_SPECS} == (
        set(MR.EARNER_ROUTES) | set(MR.BESPOKE_NATIVE_NAMES))


# ---------------------------------------------------------- route table / grading

def test_live_route_table_includes_desks_and_sums_shared():
    stub = SimpleNamespace(
        cfg=SimpleNamespace(judgment_mode="active"),
        _judgment_record_counts={"sweep_reversal": 3,
                                 "fvg_midline": 4,
                                 "desk_scalp": 2})
    stub._judgment_mode = MR.MT5Runner._judgment_mode.__get__(stub)
    table = {r["route"]: r for r in
             MR.MT5Runner._judgment_route_table.__get__(stub)()}
    assert {"desk_swing", "desk_intraday", "desk_scalp"} <= set(table)
    assert table["h1_roster"]["judgment_records_this_run"] == 7
    assert table["desk_scalp"]["judgment_records_this_run"] == 2
    assert set(table) == set(MR.LIVE_ORDER_ROUTES)


def _judged(ts, playbook, route):
    return {"type": "judgment", "ts": ts, "playbook": playbook,
            "intended_tf": "H1",
            "judgment": {"decision": "take", "expected_r": 0.4,
                         "confidence": 0.5,
                         "authority_route": route,
                         "authority": "live"}}


def test_book_grades_both_family_stamps_and_missing_routes():
    records = [
        # scan tap stamp = playbook name; governing = family route
        _judged("2026-10-01 00:00:00+00:00",
                "vol_expansion_escape", "vol_expansion_escape"),
        _judged("2026-10-01 01:00:00+00:00",
                "vol_expansion_escape", "volatility_expansion"),
        _judged("2026-10-01 02:00:00+00:00",
                "owner_shape", "owner_shape_native"),
        _judged("2026-10-01 03:00:00+00:00",
                "desk_scalp", "desk_scalp"),
        _judged("2026-10-01 04:00:00+00:00",
                "range_qm", "range_qm"),
    ]
    snap = be.evaluate_records(records)
    groups = {g["key"]: g for g in snap["groups"]}
    assert groups["vol"]["routes"]["vol_expansion_escape"][
        "evaluated"] == 2
    assert groups["range"]["routes"]["range_qm"]["evaluated"] == 1
    governing = groups["governing"]["routes"]
    assert governing["owner_shape"]["evaluated"] == 1
    assert governing["desk_scalp"]["evaluated"] == 1
    # Every native spec has a governing row — no missing earner.
    from goldenswing.execution.playbook_registry import NATIVE_SPECS
    assert {s.name for s in NATIVE_SPECS} <= set(governing)


def test_evaluation_junk_routes_map_not_range_alias():
    snap = ev.snapshot(ev.new_state(), routes_map={},
                       playbooks=("x",))
    assert snap["routes"]["x"]["route"] == "unregistered"
    snap = ev.snapshot(ev.new_state(), routes_map="junk",
                       playbooks="junk")
    assert snap["routes"] == {}

    class Alias:
        def __str__(self):
            return "range_qm"

    row = {"type": "judgment", "ts": "2026-10-01 00:00:00+00:00",
           "playbook": Alias(),
           "judgment": {"decision": "take",
                        "authority_route": "range_qm"}}
    assert ev._stamped_judgment(row) is None
    row["playbook"] = "range_qm"
    row["judgment"]["authority_route"] = Alias()
    assert ev._stamped_judgment(row) is None


# ---------------------------------------------------------- timeframe routing surfaces

def test_chart_clocks_junk_tf_never_rendered():
    cc = chart_clocks_for(
        playbook="qm_m5", route="session_range",
        entry_clock="banana", native_tf="junk",
        clocks={"management_tf": "banana", "entry_tf": "H99",
                "formation_tf": "M7"})
    known = {"M1", "M3", "M5", "M15", "M30", "H1", "H2", "H4",
             "D1", "W1", "MN1"}
    assert cc.management_tf in known
    assert cc.context_tf in known
    assert cc.entry_tf in known
    assert cc.formation_tf in known | {""}
    cc = chart_clocks_for(playbook="banana", route="banana",
                          entry_clock="M15")
    assert cc.source == "standing_default"
    assert cc.entry_tf == "M15"


def test_modes_routing_junk_phase_and_cap():
    table = derive_route_table({
        ("banana", "sweep_reversal"): CellStats(n=50, avg_r=-1.0),
        ("trend", "sweep_reversal"): CellStats(n=50, avg_r=-1.0)})
    assert table.muted == frozenset({("trend", "sweep_reversal")})
    capped = RouteTable(
        muted=frozenset({("trend", "sweep_reversal")}), cap=1000.0)
    assert capped.cap_for("trend_up", "sweep_reversal") == 59.0
    wide = derive_route_table(
        {("trend", "breakout"): CellStats(n=50, avg_r=-1.0)},
        golden_threshold=100.0)
    assert wide.cap == 99.0
