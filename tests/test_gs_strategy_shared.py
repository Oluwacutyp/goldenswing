"""Slice S1 — shared mechanisms (R floor + ladder/runner + hold policy
+ re-entry unlock + single geometry).

Failing-first: every test here FAILS on base c4e1d892 (the module does
not exist, the gate is not on the order path, qm_m5 is still on the
fixed bracket) and passes after the slice lands.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from test_judgment_thesis_revision import (
    _set_tick,
    _thesis_runner,
)
from test_paul_reader import (
    _stack_all_frames,
    _test_runner,
    zigzag_frame,
)

from goldenswing.execution.playbook_registry import management_policy_for
from goldenswing.live.reentry import anchor_intact
from goldenswing.live.shared_mechanisms import (
    R_FLOOR,
    assess_r_floor,
    declare_ladder,
    hold_policy_decision,
    ladder_progress,
    resolve_decision_geometry,
    resolve_reentry_anchor,
)

# Ticket 646323819 geometry (brief §1 proof case): a short whose first
# leg pays ~0.94R — the shared gate must refuse it, not only
# hot_scalp's planner.
TICKET_ENTRY = 3783.4
TICKET_STOP = 3786.0
TICKET_FIRST_LEG = 3780.9


# ---------------------------------------------------------- 1. R floor
def test_r_floor_refuses_ticket_646323819_geometry():
    res = assess_r_floor(entry_fill=TICKET_ENTRY, stop=TICKET_STOP,
                         direction=-1, targets=[TICKET_FIRST_LEG])
    assert res["decision"] == "refuse"
    assert res["first_net_r"] == pytest.approx(0.94, abs=0.03)
    assert "1.50" in res["reason"]


def test_r_floor_is_the_conservative_fallback_not_pauls_number():
    assert R_FLOOR == 1.50
    res = assess_r_floor(entry_fill=TICKET_ENTRY, stop=TICKET_STOP,
                         direction=-1, targets=[TICKET_FIRST_LEG])
    assert "conservative" in res["reason"].lower()


def test_r_floor_plans_further_when_later_target_clears():
    res = assess_r_floor(entry_fill=TICKET_ENTRY, stop=TICKET_STOP,
                         direction=-1,
                         targets=[TICKET_FIRST_LEG, 3775.0])
    assert res["decision"] == "plan_further"
    assert res["planned_target"] == 3775.0
    assert res["planned_net_r"] >= R_FLOOR


def test_r_floor_trades_when_first_target_clears():
    res = assess_r_floor(entry_fill=TICKET_ENTRY, stop=TICKET_STOP,
                         direction=-1, targets=[3778.0])
    assert res["decision"] == "trade"
    assert res["first_net_r"] >= R_FLOOR


def test_r_floor_unassessed_without_targets_ahead():
    res = assess_r_floor(entry_fill=TICKET_ENTRY, stop=TICKET_STOP,
                         direction=-1, targets=[])
    assert res["decision"] == "unassessed"


def test_shared_r_floor_gate_refuses_at_order_path(tmp_path):
    """The shared order-path gate refuses the ticket geometry —
    the refusal is the gate's, not hot_scalp's planner."""
    runner = _thesis_runner(tmp_path)
    _set_tick(runner, TICKET_ENTRY)
    # Tight spread so the friction gate (0.10) does not fire
    # first: the R floor must be the refusing gate.
    runner._last_tick = dict(runner._last_tick, bid=TICKET_ENTRY,
                             ask=TICKET_ENTRY + 0.05)
    from goldenswing.golden.detector import GoldenSignal
    sig = GoldenSignal(
        index=29, timestamp=None, direction=-1, score=70.0,
        kind="session_opening_failure", factors=[],
        entry_zone=(3783.0, 3784.0), entry_ref=TICKET_ENTRY,
        invalidation=TICKET_STOP, targets=[TICKET_FIRST_LEG],
        atr=2.0)
    stats: dict = {}
    runner._place_live_order(
        SimpleNamespace(name="session_opening_failure"), sig, stats,
        verdict={"entry": TICKET_ENTRY, "zone": None,
                 "regime": "trend", "direction": -1})
    assert runner.executor.sent_kinds == []
    assert stats.get("gate_r_floor", 0) == 1
    text = (tmp_path / "mt5_journal.jsonl").read_text()
    assert "r_floor" in text
    # The gate's own math (hot_scalp planner's): attainable
    # entry = fill + direction·spread/2, net = gross −
    # spread/2, risk vs the structural stop — 0.93R here,
    # not the naive 2.5/2.6 = 0.96.
    assert "0.93" in text


def test_shared_r_floor_gate_plans_further_at_order_path(tmp_path):
    """A further target that clears the floor re-plans TP1 onto
    it instead of refusing — the trade still happens, to the
    target that pays."""
    runner = _thesis_runner(tmp_path)
    _set_tick(runner, TICKET_ENTRY)
    runner._last_tick = dict(runner._last_tick, bid=TICKET_ENTRY,
                             ask=TICKET_ENTRY + 0.05)
    from goldenswing.golden.detector import GoldenSignal
    sig = GoldenSignal(
        index=29, timestamp=None, direction=-1, score=70.0,
        kind="session_opening_failure", factors=[],
        entry_zone=(3783.0, 3784.0), entry_ref=TICKET_ENTRY,
        invalidation=TICKET_STOP, targets=[TICKET_FIRST_LEG, 3775.0],
        atr=2.0)
    stats: dict = {}
    runner._place_live_order(
        SimpleNamespace(name="session_opening_failure"), sig, stats,
        verdict={"entry": TICKET_ENTRY, "zone": None,
                 "regime": "trend", "direction": -1})
    assert runner.executor.sent_kinds == ["market"]
    assert stats.get("gate_r_floor", 0) == 0
    # Slice S1 ladder execution: the broker TP sits at the
    # RUNNER leg (3768.8), NOT at the re-planned TP1 (3775.0) —
    # a broker TP at TP1 would close the whole remainder the
    # moment price touches it, so no runner could ever live
    # past its first target.  TP1/TP2 bank engine-side (the
    # tick tiers execute the ladder); the parked ladder still
    # names TP1 3775.0 as the first leg.
    # risk = stop0 3786.5 − fill 3783.4 = 3.1; TP1 3775.0 at
    # 2.71R; TP2 3771.9; runner 3768.8.  (This runner's fake
    # executor carries the broker TP on the filled Position,
    # not on an order dict.)
    assert runner.executor._positions[0].tp == pytest.approx(3768.8)
    # The fill is synchronous: _place_live_order parks the
    # executed ladder in _signal_ctx and the fill handler
    # moves it onto the position context (ticket 9001 is this
    # fake executor's first ticket).
    ctx = runner._position_ctx[9001]
    assert ctx["ladder"]["tp1"] == pytest.approx(3775.0)
    assert ctx["ladder"]["runner"] == pytest.approx(3768.8)


def test_shared_broker_tp_stays_at_tp1_for_r_rung_ladder(tmp_path):
    """A pure R-rung ladder (no structural TP1 — no targets
    ahead, so the gate is unassessed) keeps today's broker TP:
    no target level is invented for the broker, so the TP
    stays None rather than pointing at a rung the desk never
    declared."""
    runner = _thesis_runner(tmp_path)
    _set_tick(runner, TICKET_ENTRY)
    runner._last_tick = dict(runner._last_tick, bid=TICKET_ENTRY,
                             ask=TICKET_ENTRY + 0.05)
    from goldenswing.golden.detector import GoldenSignal
    sig = GoldenSignal(
        index=29, timestamp=None, direction=-1, score=70.0,
        kind="session_opening_failure", factors=[],
        entry_zone=(3783.0, 3784.0), entry_ref=TICKET_ENTRY,
        invalidation=TICKET_STOP, targets=[], atr=2.0)
    stats: dict = {}
    runner._place_live_order(
        SimpleNamespace(name="session_opening_failure"), sig, stats,
        verdict={"entry": TICKET_ENTRY, "zone": None,
                 "regime": "trend", "direction": -1})
    assert runner.executor.sent_kinds == ["market"]
    assert runner.executor._positions[0].tp is None
    ctx = runner._position_ctx[9001]
    assert ctx["ladder"]["legs"][0]["source"] == "r_rung"


# ------------------------------------------------------- 2. TP ladder
def test_declare_ladder_narrative_shape_no_targets():
    """No structural targets: the plain R-rung ladder — the
    narrative shape (TP1 +1.5R, TP2 +2.5R, runner +3.5R)."""
    lad = declare_ladder(entry=4260.0, stop=4245.0, direction=1)
    assert lad.tp1 == pytest.approx(4282.5)
    assert lad.tp2 == pytest.approx(4297.5)
    assert lad.runner == pytest.approx(4312.5)
    assert [leg["fraction"] for leg in lad.legs] == [0.50, 0.25, 0.25]
    assert [leg["role"] for leg in lad.legs] == ["tp1", "tp2", "runner"]


def test_declare_ladder_qm_neckline_is_tp1():
    """qm_m5: the single neckline target becomes TP1 of the
    declared ladder — its level does not move, the ladder
    continues past it by the 1.0R step."""
    lad = declare_ladder(entry=4260.0, stop=4245.0, direction=1,
                         targets=[4300.0])
    assert lad.tp1 == pytest.approx(4300.0)
    assert lad.tp2 == pytest.approx(4315.0)
    assert lad.runner == pytest.approx(4330.0)
    assert lad.legs[0]["source"] == "structural_target"


def test_declare_ladder_structural_tp2():
    lad = declare_ladder(entry=4260.0, stop=4245.0, direction=1,
                         targets=[4300.0, 4320.0])
    assert lad.tp1 == pytest.approx(4300.0)
    assert lad.tp2 == pytest.approx(4320.0)
    assert lad.runner == pytest.approx(4335.0)


def test_ladder_progress_banks_fractions_runner_lives():
    lad = declare_ladder(entry=4260.0, stop=4245.0, direction=1,
                         targets=[4300.0])
    prog = ladder_progress(ladder=lad, direction=1, price=4299.0,
                           thesis_holds=True)
    assert prog["bank"] == []
    assert prog["runner_lives"] is True
    prog = ladder_progress(ladder=lad, direction=1, price=4300.0,
                           thesis_holds=True)
    assert prog["bank"] == [("tp1", 4300.0, 0.50)]
    assert prog["runner_lives"] is True
    prog = ladder_progress(ladder=lad, direction=1, price=4315.0,
                           banked=("tp1",), thesis_holds=True)
    assert prog["bank"] == [("tp2", 4315.0, 0.25)]
    assert prog["runner_lives"] is True


def test_ladder_progress_runner_dies_when_thesis_dead():
    lad = declare_ladder(entry=4260.0, stop=4245.0, direction=1,
                         targets=[4300.0])
    prog = ladder_progress(ladder=lad, direction=1, price=4330.0,
                           banked=("tp1", "tp2"),
                           thesis_holds=False)
    assert prog["runner_lives"] is False


def test_qm_m5_off_fixed_bracket():
    """qm_m5 no longer resolves to fixed_bracket_v1: it rides
    the declared-ladder policy, TP1 = its neckline target."""
    assert management_policy_for("qm_m5")[0] == "ladder_v1"
    from goldenswing.execution.mt5_runner import management_block_for
    from goldenswing.golden.detector import GoldenSignal
    sig = GoldenSignal(
        index=7, timestamp=None, direction=1, score=62.0,
        kind="qm_m5", factors=[], entry_zone=(4260.0, 4260.0),
        entry_ref=4260.0, invalidation=4245.0, targets=[4300.0],
        atr=10.0)
    block = management_block_for("qm_m5", sig)
    plan = block["management_plan"]
    assert plan["policy_id"] == "ladder_v1"
    assert plan["partial_schedule"]["source"] == "declared_ladder"
    assert plan["partial_schedule"]["targets"][0] == pytest.approx(
        4300.0)
    assert block["ladder"]["tp1"] == pytest.approx(4300.0)


def test_ladder_tiers_bank_tp1_tp2_and_the_runner_lives():
    """Slice S1 single execution: the tick manager executes
    the declared ladder — its TP1/TP2 legs ARE the partial
    tiers (not the generic 1R/2R/3R schedule), and the runner
    leg is never a tier, so no partial fires at the runner
    price and the remainder rides on."""
    from goldenswing.execution.executor import OrderRequest
    from goldenswing.execution.tick_manager import TickManager
    # The executed ladder for the ticket-646323819 geometry
    # re-planned to 3775.0: fill 3783.4, stop0 3786.5 (risk
    # 3.1), TP1 3775.0, TP2 3771.9, runner 3768.8.
    lad = declare_ladder(entry=TICKET_ENTRY, stop=3786.5,
                         direction=-1, targets=[3775.0])
    assert lad.tp1 == pytest.approx(3775.0)
    assert lad.runner == pytest.approx(3768.8)
    tiers = tuple((float(leg["r_multiple"]), float(leg["fraction"]))
                  for leg in lad.legs if leg["role"] in ("tp1", "tp2"))
    assert [t[0] for t in tiers] == pytest.approx(
        [8.4 / 3.1, 11.5 / 3.1])
    tm = TickManager()
    req = OrderRequest(symbol="XAUUSD", direction=-1, volume=0.10,
                       stop_loss=TICKET_STOP, entry_ref=TICKET_ENTRY,
                       targets=[3775.0], atr=2.0,
                       alert_id="MT5-x", bar_index=10, magic=1)
    tm.open(ticket=7, request=req, fill_price=TICKET_ENTRY,
            entry_bar=10, broker_sl=3786.5, ladder_tiers=tiers)
    assert tm.ladder_tiers(7) == tiers
    # Short of TP1: nothing banks.
    partials = [a for a in tm.on_tick(7, 3776.0)
                if a.kind == "partial"]
    assert partials == []
    # TP1 reached: half the position banks at 3775.0.
    partials = [a for a in tm.on_tick(7, 3775.0)
                if a.kind == "partial"]
    assert len(partials) == 1
    assert partials[0].reason == "partial_tier_1"
    assert partials[0].volume == pytest.approx(0.05)
    assert partials[0].level == pytest.approx(3775.0)
    tm.apply(7, partials[0])
    pos = tm.position(7)
    assert pos.volume == pytest.approx(0.05)
    assert pos.tiers_done == 1
    # TP2 reached: a quarter of the ORIGINAL volume banks,
    # quantized cumulatively onto the 0.01 broker grid (size6c:
    # 0.025 dust filled short and re-banked) — 0.02 here, the
    # 0.03 remainder rides as the runner.
    partials = [a for a in tm.on_tick(7, 3771.9)
                if a.kind == "partial"]
    assert len(partials) == 1
    assert partials[0].reason == "partial_tier_2"
    assert partials[0].volume == pytest.approx(0.02)
    tm.apply(7, partials[0])
    pos = tm.position(7)
    assert pos.volume == pytest.approx(0.03)
    assert pos.tiers_done == 2
    # The runner price: NO partial — the runner is the broker
    # TP, never a tier.  The 0.03 remainder lives past it.
    partials = [a for a in tm.on_tick(7, 3768.8)
                if a.kind == "partial"]
    assert partials == []
    pos = tm.position(7)
    assert pos.volume == pytest.approx(0.03)
    assert not pos.closed


# -------------------------------------------------- 3. hold policy
def test_hold_policy_holds_when_thesis_and_zone_intact():
    res = hold_policy_decision(thesis_intact=True,
                               structure_intact=True,
                               closed_through_invalidation=False)
    assert res["hold"] is True
    assert "thesis" in res["reason"] and "zone" in res["reason"]


def test_hold_policy_yields_on_invalidation_close():
    res = hold_policy_decision(thesis_intact=True,
                               structure_intact=True,
                               closed_through_invalidation=True)
    assert res["hold"] is False


def test_hold_policy_yields_on_structure_break():
    res = hold_policy_decision(thesis_intact=True,
                               structure_intact=False,
                               closed_through_invalidation=False)
    assert res["hold"] is False


def test_hold_policy_yields_past_validity():
    res = hold_policy_decision(thesis_intact=True,
                               structure_intact=True,
                               closed_through_invalidation=False,
                               within_validity=False)
    assert res["hold"] is False


def _stalled_ctx(runner, *, anchor):
    """A stalled trend_impulse_pullback position: 8 H1 bars in,
    best 0.0R — S10 progress is due and would trim it."""
    from goldenswing.live.management_profiles import profile_for
    profile = profile_for(style="trend", clock_tf="H1")
    return {
        "playbook": "trend_impulse_pullback",
        "style_key": "trend", "style_bucket": "intraday",
        "family": "trend", "floor": 60.0, "entry_total": 70.0,
        "entry_bar": 51, "clock_tf": "H1",
        "management_clock": "H1", "entry_mgmt_bar": 51,
        "last_mgmt_bar": 58, "profile": profile,
        "defended_stop": None, "invalidation": 4245.0,
        "direction": 1, "zone_d": None,
        "reentry_anchor": anchor,
        "opposing_prox": None, "progress_trimmed": False,
        "progress_trim_bar": None, "drift_trimmed": False,
        "preprint_key": None, "zone_banked": False,
        "adr_banked": False,
        "management_plan": {
            "policy_id": "standard_v1", "horizon": "intraday",
            "management_tf": "H1"},
    }


def _open_stalled_position(runner, *, anchor):
    from goldenswing.execution.executor import OrderRequest
    runner._stack = _stack_all_frames()
    runner._last_tick = {"mid": 4290.0}
    req = OrderRequest(symbol="XAUUSD", direction=1, volume=0.10,
                       stop_loss=4245.0, entry_ref=4260.0,
                       targets=[4300.0], atr=10.0,
                       alert_id="MT5-trend_impulse_pullback-1",
                       bar_index=5)
    runner.tick_manager.open(ticket=101, request=req,
                             fill_price=4260.0, entry_bar=6)
    runner._position_ctx[101] = _stalled_ctx(runner, anchor=anchor)
    return runner.tick_manager.position(101)


def test_shared_hold_keeps_stalled_position(tmp_path):
    """Stalled but intact (anchor holds, no close through
    invalidation, structure intact): the S10 progress trim
    YIELDS — the position is held, not trimmed, and the
    journal names why."""
    runner = _test_runner(tmp_path)
    anchor = {"top": 4300.0, "bottom": 4250.0, "tf": "H1",
              "kind": "session_range"}
    _open_stalled_position(runner, anchor=anchor)
    runner._manage_positions_bar_close(stats={})
    assert runner.executor.closes == []
    assert runner._position_ctx[101]["progress_trimmed"] is False
    text = (tmp_path / "mt5_journal.jsonl").read_text()
    assert "shared hold" in text


def test_shared_hold_releases_when_anchor_dead(tmp_path):
    """Control: the same stalled position with a dead anchor
    (last close through the anchor's far edge) is trimmed —
    the hold is what saved it above, not the test setup."""
    runner = _test_runner(tmp_path)
    anchor = {"top": 4320.0, "bottom": 4310.0, "tf": "H1",
              "kind": "session_range"}
    _open_stalled_position(runner, anchor=anchor)
    runner._manage_positions_bar_close(stats={})
    assert runner.executor.closes != []
    assert runner._position_ctx[101]["progress_trimmed"] is True


# ------------------------------------------- 4. re-entry unlock
def test_anchor_intact_long():
    frame = zigzag_frame()
    assert anchor_intact(frame, direction=1, anchor_top=4270.0,
                         anchor_bottom=4250.0) is True
    frame = zigzag_frame()
    frame.iloc[-1, frame.columns.get_loc("close")] = 4200.0
    assert anchor_intact(frame, direction=1, anchor_top=4270.0,
                         anchor_bottom=4250.0) is False


def test_resolve_reentry_anchor_qm_level():
    sig = SimpleNamespace(
        live_context={"qm_level": 4260.0, "neckline": 4300.0,
                      "head": 4230.0})
    anchor = resolve_reentry_anchor(playbook="qm_m5", signal=sig,
                                    direction=1)
    assert anchor is not None
    assert anchor["kind"] == "qm_level"
    assert anchor["bottom"] == 4260.0
    assert anchor["top"] == 4300.0


def test_resolve_reentry_anchor_session_range():
    sig = SimpleNamespace(live_context={
        "day": {"range": {"high": 4300.0, "low": 4250.0,
                          "mid": 4275.0}}})
    anchor = resolve_reentry_anchor(
        playbook="session_opening_breakout", signal=sig, direction=1)
    assert anchor is not None
    assert anchor["kind"] == "session_range"
    assert anchor["bottom"] == 4250.0
    assert anchor["top"] == 4300.0


def test_resolve_reentry_anchor_invalidation_zone_fallback():
    sig = SimpleNamespace(live_context={}, entry_ref=4260.0,
                          invalidation=4245.0)
    anchor = resolve_reentry_anchor(
        playbook="trend_momentum_acceleration", signal=sig,
        direction=1)
    assert anchor is not None
    assert anchor["kind"] == "invalidation_zone"
    assert anchor["bottom"] == 4245.0
    assert anchor["top"] == 4260.0


def test_reentry_hookup_with_session_anchor(tmp_path):
    """A hunted stop-out on a NON-zone setup (no zone_d, session
    range anchor instead) parks for re-entry — the old early
    return is gone — and re-arms on arrival."""
    runner = _test_runner(tmp_path)
    runner._stack = _stack_all_frames()
    h1 = zigzag_frame()
    h1.iloc[-1, h1.columns.get_loc("low")] = 4235.0
    h1.iloc[-1, h1.columns.get_loc("close")] = 4258.0
    h1.iloc[-2, h1.columns.get_loc("low")] = 4240.0
    h1.iloc[-2, h1.columns.get_loc("close")] = 4262.0
    runner._stack.frames["H1"] = h1
    from goldenswing.execution.executor import OrderRequest
    req = OrderRequest(symbol="XAUUSD", direction=1, volume=0.01,
                       stop_loss=4245.0, entry_ref=4260.0,
                       targets=[4300.0], atr=10.0,
                       alert_id="MT5-session_opening_breakout-1",
                       bar_index=5)
    runner.tick_manager.open(ticket=101, request=req,
                             fill_price=4260.0, entry_bar=6)
    runner._position_ctx[101] = {
        "playbook": "session_opening_breakout", "zone_d": None,
        "reentry_anchor": {"top": 4270.0, "bottom": 4250.0,
                           "tf": "H1", "kind": "session_range"},
        "invalidation": 4245.0, "clock_tf": "H1",
        "entry_total": 70.0}
    stats: dict = {"reconciled_closed": 0}
    runner._record_close(101, 4246.0, "stop", stats)
    book = runner._reentry_book
    assert book is not None and len(book.slots) == 1
    slot = book.slots[0]
    assert slot.parent_alert_id == "MT5-session_opening_breakout-1"
    assert slot.anchor_kind == "session_range"
    assert slot.hunt_wick == 4235.0
    runner._maintain_reentry_book(mid=4260.0)
    assert book.slots == []
    assert runner._reentry_attempts[
        "MT5-session_opening_breakout-1"] == 1
    rearmed = runner._setup_store.get(
        "MT5-session_opening_breakout-1-reentry-1")
    assert rearmed is not None
    assert rearmed.kind == "reentry"
    assert rearmed.entry_zone == [4250.0, 4270.0]


def test_reentry_cap_still_two_with_anchor(tmp_path):
    """The 2-attempt cap is unchanged by the unlock."""
    runner = _test_runner(tmp_path)
    runner._stack = _stack_all_frames()
    h1 = zigzag_frame()
    h1.iloc[-1, h1.columns.get_loc("low")] = 4235.0
    h1.iloc[-1, h1.columns.get_loc("close")] = 4258.0
    runner._stack.frames["H1"] = h1
    from goldenswing.execution.executor import OrderRequest
    req = OrderRequest(symbol="XAUUSD", direction=1, volume=0.01,
                       stop_loss=4245.0, entry_ref=4260.0,
                       targets=[4300.0], atr=10.0,
                       alert_id="MT5-session_opening_breakout-1",
                       bar_index=5)
    runner.tick_manager.open(ticket=101, request=req,
                             fill_price=4260.0, entry_bar=6)
    runner._position_ctx[101] = {
        "playbook": "session_opening_breakout", "zone_d": None,
        "reentry_anchor": {"top": 4270.0, "bottom": 4250.0,
                           "tf": "H1", "kind": "session_range"},
        "invalidation": 4245.0, "clock_tf": "H1",
        "entry_total": 70.0}
    runner._reentry_attempts["MT5-session_opening_breakout-1"] = 2
    stats: dict = {"reconciled_closed": 0}
    runner._record_close(101, 4246.0, "stop", stats)
    book = runner._reentry_book
    assert book is None or len(book.slots) == 0


# ------------------------------------------ 5. single geometry
def test_single_geometry_decision_is_executed():
    rec = resolve_decision_geometry(
        trigger_geometry={"entry": 4260.0, "stop": 4245.0,
                          "target": 4290.0},
        executed_geometry={"entry": 4260.0, "stop": 4245.0,
                           "targets": [4300.0]})
    assert rec["decision_geometry"] == "executed"
    assert rec["decision"] == {"entry": 4260.0, "stop": 4245.0,
                               "targets": [4300.0]}
    assert rec["evidence"] == {"entry": 4260.0, "stop": 4245.0,
                               "target": 4290.0}


def test_order_path_journals_both_geometries(tmp_path):
    """Verdict (trigger geometry) and order (executed geometry)
    are carried together on the parked decision context, the
    executed one marked as the decision geometry."""
    runner = _thesis_runner(tmp_path)
    _set_tick(runner, 3930.786)
    from goldenswing.golden.detector import GoldenSignal
    # The standing fixture target 3910.33 nets ~1.49R under the
    # gate's exact planner math, so the shared floor would
    # refuse it — re-based to 3909.0 (~1.56R net) so the order
    # places and the geometry is what this test proves.  The
    # verdict's trigger target 3900.0 stays as evidence.
    sig = GoldenSignal(
        index=29, timestamp=None, direction=-1, score=80.0,
        kind="fvg_limit", factors=[],
        entry_zone=(3925.0, 3936.0), entry_ref=3930.786,
        invalidation=3944.42, targets=[3909.0], atr=14.0)
    stats: dict = {}
    runner._place_live_order(
        SimpleNamespace(name="fvg_limit"), sig, stats,
        verdict={"entry": 3929.0, "stop": 3944.0, "target": 3900.0,
                 "zone": {"bottom": 3925.0, "top": 3936.0},
                 "regime": "trend", "direction": -1})
    assert runner.executor.sent_kinds == ["market"]
    # The fill is synchronous, so the parked geometry has
    # moved onto the position context by the time placement
    # returns (ticket 9001 is this fake executor's first).
    geo = runner._position_ctx[9001]["geometry"]
    assert geo["decision_geometry"] == "executed"
    assert geo["decision"]["entry"] == pytest.approx(3930.786)
    assert geo["evidence"]["entry"] == pytest.approx(3929.0)
    assert geo["evidence"]["target"] == pytest.approx(3900.0)
    text = (tmp_path / "mt5_journal.jsonl").read_text()
    assert "decision geometry" in text


def test_position_ctx_carries_ladder_anchor_geometry(tmp_path):
    """The fill registers the shared mechanisms on the position
    context: declared ladder, re-entry anchor, decision
    geometry."""
    runner = _test_runner(tmp_path)
    runner._stack = _stack_all_frames()
    from goldenswing.execution.executor import OrderRequest
    req = OrderRequest(symbol="XAUUSD", direction=1, volume=0.01,
                       stop_loss=4245.0, entry_ref=4260.0,
                       targets=[4300.0], atr=10.0,
                       alert_id="MT5-order_block-1", bar_index=5)
    runner.tick_manager.open(ticket=101, request=req,
                             fill_price=4260.0, entry_bar=6)
    runner._signal_ctx["MT5-order_block-1"] = {
        "playbook": "order_block", "style_key": "intraday",
        "style_bucket": "intraday", "family": "zone",
        "floor": 60.0, "entry_total": 70.0,
        "zone_d": {"top": 4270.0, "bottom": 4250.0, "tf": "H1"},
        "clock_tf": "H1", "defended_stop": None,
        "ladder": {"tp1": 4300.0, "tp2": 4315.0,
                   "runner": 4330.0,
                   "legs": [{"role": "tp1", "price": 4300.0,
                             "fraction": 0.50}]},
        "reentry_anchor": {"top": 4270.0, "bottom": 4250.0,
                           "tf": "H1", "kind": "zone"},
        "geometry": {"decision_geometry": "executed",
                     "decision": {"entry": 4260.0, "stop": 4245.0,
                                  "targets": [4300.0]},
                     "evidence": {"entry": 4260.0, "stop": 4245.0,
                                  "target": 4290.0}},
    }
    ctx = runner._register_position_ctx(
        101, alert_id="MT5-order_block-1", entry=4260.0,
        stop=4245.0, direction=1)
    assert ctx["ladder"]["tp1"] == pytest.approx(4300.0)
    assert ctx["reentry_anchor"]["kind"] == "zone"
    assert ctx["geometry"]["decision_geometry"] == "executed"
