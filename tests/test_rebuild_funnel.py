"""GoldenSwing REBUILD — funnel opening + H1 order-side conditions (2026-11-28).

Failing-first tests for the rebuild lane (owner order: open the funnel so
ONLY his risk rules gate).  Each test FAILS on the unchanged tree at
cf9669c6 and PASSES after the rebuild:

- the floor / posture / hard lines / location / journey / flip gates no
  longer veto — they ride the record as evidence and the candidate
  reaches the judgment seam;
- the structural one-position rule is gone — a second slot opens while
  holding, and max_positions=3 in RiskGuards is the cap;
- pendings live on their ENTRY (trigger) clock, not H1 — expiry and
  score decay run on the entry clock;
- lifecycle shelf: registered setups and PullbackWatch parks bucket as
  "shelf", not "ineligible";
- judgment records split governing verdicts (the seam's precomputed
  verdict) from passive scoring taps.
"""
from __future__ import annotations

from itertools import pairwise
from types import SimpleNamespace

import pandas as pd
import pytest
from test_mt5_tick_clock import _runner, _tick

from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.funnel import (
    decision_bucket,
    summarize_evaluations,
)
from goldenswing.features.engine import read_and_featurize
from goldenswing.playbooks.base import EngineContext

# ---------------------------------------------------------------- helpers

def _sig(**over):
    sig = SimpleNamespace(
        score=80.0, direction=1, index=29, entry_ref=2001.8,
        invalidation=1991.85, targets=[2021.7], atr=1.47,
        factors=[], kind="fvg_limit")
    for k, v in over.items():
        setattr(sig, k, v)
    return sig


class _StubPlaybook:
    name = "stub"
    live = True
    session_scope = "any"
    hunting_ground = SimpleNamespace(excluded=[], bonuses={})

    def __init__(self, sig=None, session_scope="any"):
        self._sig = sig if sig is not None else _sig()
        self.session_scope = session_scope

    def live_signal(self, states, t, frame):
        return [self._sig]

    def check_live_signal(self, signal, ctx):
        return True, ""


class _GonePlaybook:
    """A playbook whose setup is gone — live_signal never re-emits."""

    def __init__(self, name):
        self.name = name
        self.live = True
        self.session_scope = "any"
        self.hunting_ground = SimpleNamespace(excluded=[], bonuses={})

    def live_signal(self, states, t, frame):
        return []

    def check_live_signal(self, signal, ctx):
        return True, ""


def _fake_score(*, total, component=20.0, flipped=False,
                flip_evidence=None):
    return SimpleNamespace(
        total=float(total), flipped=bool(flipped),
        flip_evidence=flip_evidence,
        component=lambda name: float(component),
        breakdown=lambda: {"total": float(total)})


_HIGH_SCORE = None  # built per test (fresh object each time)


def _high_score():
    return _fake_score(total=80.0, component=20.0)


def _low_score():
    return _fake_score(total=10.0, component=0.0)


def _verdict(**over):
    v = {"bias_d1": 1, "bias_h4": 1, "trigger": "bos",
         "entry_clock": "H1", "regime": "trend", "amd_phase": None,
         "qm": {}, "volume": {}, "dxy_corr": None, "urgency": None,
         "size_mult": 1.0,
         "zone": {"top": 2002.0, "bottom": 1998.0}}
    v.update(over)
    return v


def _zone_d(**over):
    z = {"lifecycle": "tested", "bottom": 1995.0, "top": 2000.0,
         "tf": "H4", "level": 1997.5, "tier": "MAJOR",
         "status": "active", "score": 40.0, "touches": 2}
    z.update(over)
    return z


def _wire_feed(runner):
    runner.feed = SimpleNamespace(
        account_state=lambda: {"equity": 10000.0, "balance": 10000.0,
                               "free_margin": 10000.0,
                               "trade_mode": 0, "login": 123456,
                               "connected": True},
        order_margin=lambda *, volume, price, direction:
            float(volume) * 100.0 * float(price) / 500.0)


def _append_leg(runner):
    """The H1 frame must carry the long's own structure: the last
    closes rise through the 2001.8 entry (displacement up,
    acceptance above the entry, follow-through held) — the
    judgment reads the bars, so a flat frame abstains and no order
    places, and the entry chases a swept Asia high so the
    (out-of-scope, staying) manipulation filter blocks it.  Same
    leg test_mt5_tick_clock uses."""
    _h1 = runner._stack.frames["H1"]
    _leg = pd.DataFrame(
        {"open": [2001.5, 2002.0, 2003.0],
         "high": [2002.5, 2003.0, 2004.0],
         "low": [2001.0, 2001.5, 2002.5],
         "close": [2002.0, 2002.5, 2003.5],
         "volume": [100, 100, 100], "real_volume": [0, 0, 0],
         "spread": [30, 30, 30]},
        index=_h1.index[-3:])
    runner._stack.frames["H1"] = pd.concat([_h1.iloc[:-3], _leg])


def _funnel_runner(tmp_path):
    """A runner for the _run_one_playbook drives: the manipulation
    filter is OFF here — it is out of the rebuild's scope (it stays
    as-is) and the synthetic frame's entry trips it for reasons
    unrelated to the gates under test (entry 2001.8 chases a swept
    Asia high on the flat frame).  Its own behaviour is pinned by
    its own tests elsewhere."""
    return _runner(tmp_path, manipulation_filter=False,
                   reader_enabled=False)


def _drive_one(runner, pb, *, zone_d=None, verdict=None, score=None,
               stats=None, tick=None):
    """One playbook through _run_one_playbook on the H1 frame."""
    _append_leg(runner)
    _wire_feed(runner)  # candidates now reach the order path by
    # design — _place_live_order reads the feed's account state
    h1 = runner._stack.frames["H1"]
    t = len(h1) - 1
    states = read_and_featurize(h1, None)
    ctx = EngineContext(df=h1, states=states, years=0.01,
                        instrument="XAUUSD")
    runner._get_playbooks = lambda: [pb]
    engine = runner._get_engine()
    runner._last_tick = tick if tick is not None else _tick(
        "2026-10-14 08:05", 2000.3)
    # The path increments stats counters directly (stats["signals"]
    # += 1) — the harness seeds every key, as test_mt5_tick_clock
    # does; a bare {} KeyErrors before any decision is reached.
    _seed = {"ticks": 0, "bars": 0, "signals": 0, "executed": 0,
             "shadow": 0, "gated": 0, "hierarchy_blocked": 0,
             "tick_actions": 0, "reconciled_closed": 0, "triggers": 0,
             "invalidated": 0, "pending": 0, "gate_friction": 0,
             "sizing_declined": 0, "below_floor": 0,
             "judgment_refused": 0}
    _seed.update(stats or {})
    stats = _seed
    orig = runner._score_for
    if score is not None:
        runner._score_for = lambda **kw: score
    try:
        runner._run_one_playbook(
            pb, sig_ctx=(ctx, engine), frame=h1, t=t,
            verdict=verdict or _verdict(), stats=stats, zone_d=zone_d)
    finally:
        runner._score_for = orig
    return stats


def _candidate_records(runner, playbook="stub"):
    return [r for r in runner.journal.records()
            if r.get("outcome") == "candidate_emitted"
            and r.get("playbook") == playbook]


def _terminal(runner, playbook="stub"):
    recs = _candidate_records(runner, playbook)
    assert recs, f"no candidate record for {playbook}"
    return recs[-1]["decision"]


def _hold(runner, n=1, entry=2000.0, stop=1990.0):
    req = OrderRequest(symbol="XAUUSD", direction=1, volume=0.01,
                       stop_loss=stop, entry_ref=entry,
                       targets=[2030.0], atr=10.0, bar_index=5)
    for ticket in range(301, 301 + n):
        runner.tick_manager.open(ticket=ticket, request=req,
                                 fill_price=entry, entry_bar=6)


def _with_cancel(runner):
    """The tick-clock FakeExecutor has no cancel_pending (other
    test files define their own) — _cancel_pending calls it, and
    without it the cancel fails and the pending survives.  Give
    this runner's executor a working cancel."""
    runner.executor.cancel_pending = (
        lambda ticket: SimpleNamespace(ok=True, ticket=ticket))
    return runner


def _track(runner, playbook, ticket=9001, direction=1, level=2001.8,
           invalidation=1991.85):
    order = SimpleNamespace(
        ticket=ticket, kind="stop", direction=direction, price=level,
        volume=0.01, sl=invalidation, tp=None,
        alert_id=f"MT5-test-{ticket}")
    return runner._track_pending_order(
        order, playbook=playbook, zone=None, invalidation=invalidation,
        placed_bar=runner._current_h1_bar(),
        sig=SimpleNamespace(score=80.0), verdict=None,
        track_request=None, decision_score=80.0)


# ------------------------------------------------------- §1 funnel opening

def test_below_floor_candidate_reaches_the_seam(tmp_path):
    """Floor.total was a veto (24/72 fires in the Sep 11-21 replay):
    a below-floor candidate died with reason floor.total and never
    reached judgment.  Rebuild: the floor rides the record as
    evidence (floor_result) and the candidate proceeds."""
    runner = _funnel_runner(tmp_path)
    _drive_one(runner, _StubPlaybook(), zone_d=_zone_d(),
               score=_low_score())
    dec = _terminal(runner)
    assert dec.get("reason_code") != "floor.total"
    assert dec.get("reason_code") != "floor.component"
    # The floor was still MEASURED — it rides as evidence, not a veto.
    assert dec.get("floor_result", {}).get("total") == pytest.approx(10.0)


def test_blocking_posture_is_evidence_not_a_veto(tmp_path):
    """Posture (block_entries) refused 22/72 fires as regime.scope.
    Rebuild: the block rides the record as a contradictory note and
    the candidate proceeds."""
    runner = _funnel_runner(tmp_path)
    runner._posture = SimpleNamespace(
        name="spike", reason="spike window", block_entries=True,
        shelved_reason=lambda **kw: None, ladder=None,
        size_scalar=1.0, session=None)
    _drive_one(runner, _StubPlaybook(), zone_d=_zone_d(),
               score=_high_score())
    dec = _terminal(runner)
    assert dec.get("reason_code") != "regime.scope"
    rec = _candidate_records(runner)[-1]
    assert any("posture spike" in c
               for c in rec["evidence"]["contradictory"])


def test_session_scope_hard_line_is_evidence(tmp_path):
    """A session-scoped playbook firing outside its session was
    refused (regime.session).  Rebuild: the finding rides the
    record and the candidate proceeds (owner's v1 ruling is
    session_scope 'any')."""
    runner = _funnel_runner(tmp_path)
    pb = _StubPlaybook(session_scope="new_york")
    _drive_one(runner, pb, zone_d=_zone_d(), score=_high_score())
    dec = _terminal(runner)
    assert dec.get("reason_code") != "regime.session"
    rec = _candidate_records(runner)[-1]
    assert any("session_scope" in c
               for c in rec["evidence"]["contradictory"])


def test_cost_gate_is_evidence_not_a_veto(tmp_path):
    """The hard-lines COST gate (net TP1 R < 0.6) refused 5/72 fires
    as gate.friction — NOT the owner's spread÷stop gate (which
    journals as risk.friction and stays hard).  Rebuild: the cost
    finding rides the record and the candidate proceeds to the
    seam (where the owner's own friction gate still guards the
    order path)."""
    runner = _funnel_runner(tmp_path)
    _tick_spread = _tick("2026-10-14 08:05", 2000.3)
    _tick_spread["spread"] = 50.0  # cost dwarfs the stop
    _drive_one(runner, _StubPlaybook(), zone_d=_zone_d(),
               score=_high_score(), tick=_tick_spread)
    dec = _terminal(runner)
    assert dec.get("reason_code") != "gate.friction"
    rec = _candidate_records(runner)[-1]
    assert any("cost_gate" in c
               for c in rec["evidence"]["contradictory"])


def test_used_up_zone_is_evidence_not_a_veto(tmp_path):
    """An A2 used-up zone refused the candidate as gate.location
    (10/72 fires).  Rebuild: the zone context rides the record as
    a contradictory note and the candidate proceeds."""
    runner = _funnel_runner(tmp_path)
    _drive_one(runner, _StubPlaybook(),
               zone_d=_zone_d(lifecycle="used_up"),
               score=_high_score())
    dec = _terminal(runner)
    assert dec.get("reason_code") != "gate.location"
    rec = _candidate_records(runner)[-1]
    assert any("used_up" in c
               for c in rec["evidence"]["contradictory"])


def test_journey_geometry_is_evidence_not_a_veto(tmp_path, monkeypatch):
    """Journey geometry (no room / counter-journey) refused as
    gate.location.  Rebuild: it rides the record and the candidate
    proceeds."""
    runner = _funnel_runner(tmp_path)
    monkeypatch.setattr(
        runner, "_journey_context",
        lambda **kw: {"refusal": "no room: 0.1R to the magnet",
                      "state": "blocked", "room_r": 0.1})
    _drive_one(runner, _StubPlaybook(), zone_d=_zone_d(),
               score=_high_score())
    dec = _terminal(runner)
    assert dec.get("reason_code") != "gate.location"
    rec = _candidate_records(runner)[-1]
    assert any("journey geometry" in c
               for c in rec["evidence"]["contradictory"])


# (No test for a declared flip premise here: the branch stays —
# a declared premise is the setup's own stated invalidation, a
# fact, not a quality gate — and it is pinned by
# test_step16_direction_flip.py::test_roster_flip_refuses_only_on_declared_premise.
# The undeclared-flip-proceeds case is pinned there too.)


# ------------------------------------------- §1 single-position replacement

def test_pending_places_while_holding(tmp_path):
    """The structural one-position rule in _place_pending_order:
    never a second pending, never a base pending while holding.
    Rebuild: the rule is gone — a base pending places while a
    position is held (max_positions=3 in RiskGuards is the cap)."""
    runner = _runner(tmp_path)
    _wire_feed(runner)
    _hold(runner, n=1)
    sig = _sig()
    # Configured symbol/magic exactly (order6a send identity:
    # magic=0 is refused at the broker seam before placement),
    # with a named alert identity (order identity at broker
    # send: an unnamed alert is refused, never placed).
    req = OrderRequest(symbol=runner.cfg.symbol, direction=1,
                       volume=0.01, stop_loss=1991.85,
                       entry_ref=2001.8, take_profit=2021.7,
                       atr=1.47, targets=[2021.7],
                       magic=runner.cfg.magic,
                       alert_id="MT5-stub-pending-while-holding",
                       order_kind="stop", order_price=2001.8)
    ok = runner._place_pending_order(
        _StubPlaybook(), sig, _verdict(), "stop", 2001.8, req, req,
        {}, entry_bar=29)
    assert ok is True
    assert len(runner._pending_orders) == 1


def test_live_order_places_second_slot_while_holding(tmp_path):
    """A base order through the shared order path while one position
    is held: the old structural rule killed the pending inside
    _place_pending_order; the rebuilt path places it."""
    runner = _runner(tmp_path)
    _wire_feed(runner)
    _hold(runner, n=1)
    runner._last_tick = _tick("2026-10-14 08:05", 2000.3)
    runner._place_live_order(
        _StubPlaybook(), _sig(), {}, verdict=_verdict(), entry_bar=29,
        score=_high_score(), zone_d=_zone_d())
    assert len(runner.executor.orders) == 1
    assert len(runner._pending_orders) == 1
    state = next(iter(runner._pending_orders.values()))
    assert state.is_layer is False


def test_holding_with_room_routes_to_a_base_order(tmp_path):
    """Dispatch: holding + room under max_positions=3 routes to a
    NEW base order (through the same confirm ceremony / order path
    as a flat signal) — not to _try_layer.  The placed pending is a
    base pending (is_layer False)."""
    runner = _funnel_runner(tmp_path)
    _wire_feed(runner)
    _hold(runner, n=1)
    _drive_one(runner, _StubPlaybook(), zone_d=_zone_d(),
               score=_high_score())
    assert len(runner._pending_orders) == 1
    state = next(iter(runner._pending_orders.values()))
    assert state.is_layer is False
    dec = _terminal(runner)
    assert dec.get("order_result") in ("placed_pending", "filled")
    assert "submit to the shared order path" in (
        dec.get("selected_action") or "")


def test_three_positions_route_to_layer_not_a_fourth(tmp_path):
    """At the cap (3 positions) a confirming signal routes to
    _try_layer — which needs exactly one position, so with three
    held it skips and the record is layer_no_order.  No fourth
    position is opened."""
    runner = _funnel_runner(tmp_path)
    _wire_feed(runner)
    _hold(runner, n=3)
    _drive_one(runner, _StubPlaybook(), zone_d=_zone_d(),
               score=_high_score())
    assert len(runner.executor.orders) == 0
    assert len(runner._pending_orders) == 0
    dec = _terminal(runner)
    assert dec.get("order_result") == "layer_no_order"


def test_risk_guard_still_caps_at_three(tmp_path):
    """max_positions=3 is enforced by RiskGuards at the order path:
    a fourth base order is refused with 'max positions' even
    though the structural rule is gone."""
    runner = _runner(tmp_path)
    _wire_feed(runner)
    _hold(runner, n=3)
    runner._last_tick = _tick("2026-10-14 08:05", 2000.3)
    runner._place_live_order(
        _StubPlaybook(), _sig(), {}, verdict=_verdict(), entry_bar=29,
        score=_high_score(), zone_d=_zone_d())
    assert len(runner.executor.orders) == 0
    assert "position cap reached" in (tmp_path / "mt5_journal.jsonl").read_text()


def test_layer_skips_the_max_positions_leg_only(tmp_path):
    """check_new_trade(new_position=False) — a layer adds risk to a
    held position, it does not open a new one, so the
    max_positions leg does not apply to it (kill switch, balance,
    halt, unstopped and exposure cap still do)."""
    runner = _runner(tmp_path)
    base = {"balance": 10000.0, "open_risk_money": 0.0,
            "new_risk_money": 100.0, "open_count": 3}
    assert runner.guards.check_new_trade(**base).allowed is False
    assert runner.guards.check_new_trade(
        **base, new_position=False).allowed is True


def test_risk_guard_layer_flag_threads_through(tmp_path):
    """_check_risk_guards(is_layer=True) passes at the cap where a
    base order is refused — the layer flag reaches
    check_new_trade."""
    runner = _runner(tmp_path)
    _hold(runner, n=3)
    sig = _sig()
    acct = {"balance": 10000.0, "equity": 10000.0}
    assert runner._check_risk_guards(
        _StubPlaybook(), sig, 0.01, 1990.0, acct) is False
    assert runner._check_risk_guards(
        _StubPlaybook(), sig, 0.01, 1990.0, acct,
        is_layer=True) is True


# ------------------------------------------------------- §7 H1 conditions

def test_fire_verdict_built_from_entry_clock_frame(tmp_path):
    """H1-1: _run_live_signal built its states from the closed H1
    frame whatever the fire's entry clock.  Rebuild: the fire's
    entry-clock frame (M15 here) is featurized and handed to the
    verdict + signal path."""
    runner = _runner(tmp_path)
    captured = {}
    orig = runner._run_signal_path

    def _spy(h1, t, states, years, verdict, stats, **kw):
        captured["frame"] = h1
        captured["t"] = t
        captured["verdict"] = verdict

    runner._run_signal_path = _spy
    setup = {"bias_h4": 1, "bias_d1": 1, "regime": "trend",
             "h4_context": "aligned", "size_mult": 1.0}
    pend = {"direction": 1, "trigger": "bos",
            "zone": {"top": 2002.0, "bottom": 1998.0},
            "stop": 1991.85, "target": 2021.7,
            "h1_open": pd.Timestamp("2026-10-14 09:00", tz="UTC"),
            "entry_clock": "M15", "setup": setup}
    runner._run_live_signal(pend, _tick("2026-10-14 08:05", 2000.3),
                            {})
    assert captured["frame"] is runner._stack.frames["M15"]
    assert captured["t"] == len(runner._stack.frames["M15"]) - 1
    runner._run_signal_path = orig


def test_m15_pending_gets_m15_entry_clock(tmp_path):
    """H1-3: _track_pending_order derived entry_clock from the
    GENERATION clock (_native_tf) — an M15-trigger playbook got
    premise 'h1' and H1-bar expiry.  Rebuild: entry_clock is the
    playbook's trigger_tf, and the 4h wall duration is counted in
    entry-clock bars (16 M15 bars).  (Also pins the _minutes map:
    M15 was missing and defaulted to 60, which would give 4.)"""
    runner = _runner(tmp_path)
    state = _track(runner, "auction_value_acceptance")
    assert state.entry_clock == "M15"
    assert state.premise == "native"
    assert state.entry_expiry_bar - state.entry_placed_bar == 16


def test_h1_close_does_not_kill_an_m15_pending(tmp_path):
    """H1-3: _on_h1_close killed resting pendings at 4 H1 bars.
    Rebuild: a non-H1 pending is governed on its own clock — the
    H1 close leaves it alone even past its H1-unit expiry_bar."""
    runner = _runner(tmp_path)
    state = _track(runner, "auction_value_acceptance")
    state.expiry_bar = 0  # long past, in H1 units
    runner._on_h1_close(_tick("2026-10-14 10:00", 2000.3), {})
    assert state.ticket in runner._pending_orders


def test_m15_pending_rejudged_on_its_own_clock_never_aged_out(
        tmp_path):
    """Owner 2026-12-12: no entry-clock expiry.  An M15 pending
    past its old entry_expiry_bar is validity re-judged on M15
    closes and lives while conviction holds."""
    runner = _runner(tmp_path)
    state = _track(runner, "auction_value_acceptance")
    m15 = runner._stack.frames["M15"]
    state.entry_expiry_bar = len(m15) - 1
    _with_cancel(runner)
    runner._check_native_pendings("M15", {})
    assert state.ticket in runner._pending_orders
    assert state.last_verdict is not None


def _grow_m15(runner):
    m15 = runner._stack.frames["M15"]
    nxt = m15.index[-1] + pd.Timedelta(minutes=15)
    runner._stack.frames["M15"] = pd.concat([m15, pd.DataFrame(
        {"open": [2001.0], "high": [2002.0], "low": [2000.0],
         "close": [2001.5], "volume": [100], "real_volume": [0],
         "spread": [30]}, index=[nxt])])


def test_m15_pending_rejudged_on_m15_closes_not_h1(tmp_path):
    """Validity re-judgment runs on the pending's entry clock:
    an H1 close leaves an M15 pending untouched; an M15 close
    re-reads it (setup gone = contrary evidence, conviction
    falls)."""
    runner = _runner(tmp_path)
    runner._get_playbooks = lambda: [
        _GonePlaybook("auction_value_acceptance")]
    state = _track(runner, "auction_value_acceptance")
    runner._check_pending_score_decay({})
    assert state.validity is None or \
        state.validity.bars_judged == 0
    _grow_m15(runner)
    runner._check_pending_score_decay({}, clock="M15")
    assert state.validity.bars_judged == 1
    assert "rescore" in state.last_verdict["weakest"]


def test_m15_pending_conviction_erodes_not_wall_time(tmp_path):
    """Owner 2026-12-12: no wall-duration decay threshold.
    Sustained contrary evidence (setup gone + regime flipped)
    erodes conviction on M15 closes — it dies only if the
    evidence agrees enough to collapse it, never at a bar
    count."""
    runner = _runner(tmp_path)
    runner._get_playbooks = lambda: [
        _GonePlaybook("auction_value_acceptance")]
    runner._live_setup = {"regime": "trend", "direction": -1}
    state = _track(runner, "auction_value_acceptance")
    _with_cancel(runner)
    convictions = []
    for _ in range(30):
        if state.ticket not in runner._pending_orders:
            break
        _grow_m15(runner)
        runner._check_pending_score_decay({}, clock="M15")
        convictions.append(state.validity.conviction)
    assert convictions[-1] < convictions[0]
    # Dies by conviction collapse under sustained contrary
    # evidence, gradually over multiple closes — never at a
    # fixed bar count (owner 2026-12-12).
    assert state.validity.bars_judged > 1
    assert state.ticket not in runner._pending_orders
    assert all(b <= a for a, b in pairwise(convictions))


def test_native_route_pending_never_decays_by_re_emission(tmp_path):
    """H1-4: qm_d1's live_signal is touch-only / cursor-based — a
    missing re-emission proves nothing about a resting limit, so a
    native pending must never decay by re-emission (it is guarded
    by native expiry + invalidation instead)."""
    runner = _runner(tmp_path)
    runner._get_playbooks = list
    state = _track(runner, "qm_d1", ticket=9002)
    assert state.entry_clock == "D1"
    for _ in range(4):
        runner._check_pending_score_decay({}, clock="D1")
    assert state.decay_bars == 0
    assert state.ticket in runner._pending_orders


# ------------------------------------------------------- §2.10 shelf bucket

def test_registered_setup_buckets_as_shelf():
    """Row 10: a registered setup awaiting its trigger is the
    SHELF, not a rejection — it must not read as 'ineligible'."""
    dec = {"result": "registered",
           "reason_code": "path.setup_registered",
           "execution_eligible": False,
           "order_result": "pending_trigger"}
    assert decision_bucket(dec) == "shelf"


def test_pullback_watch_buckets_as_shelf():
    """Row 10: a PullbackWatch park is the SHELF, not a rejection."""
    dec = {"result": "watch",
           "reason_code": "path.pullback_watch",
           "execution_eligible": False}
    assert decision_bucket(dec) == "shelf"


def test_shelf_reconciles_in_summary():
    """summarize_evaluations carries the shelf bucket and the
    census still reconciles exactly."""
    records = [{
        "type": "evaluation", "kind": "playbook_eval",
        "playbook": "inversion", "evaluation_clock": "m15_trigger",
        "intended_tf": "M15", "actual_input_tf": "M15",
        "outcome": "candidate_emitted",
        "reason_code": "path.setup_registered",
        "decision": {"result": "registered",
                     "reason_code": "path.setup_registered",
                     "execution_eligible": False,
                     "order_result": "pending_trigger"},
        "candidate": {"direction": 1}}]
    summary = summarize_evaluations(records, ["inversion"])
    slot = summary["by_playbook"]["inversion"]
    assert slot["terminal"]["shelf"] == 1
    assert slot["candidates"] == sum(slot["terminal"].values()) == 1


def test_emit_eval_counts_the_shelf(tmp_path):
    """The in-memory /status counters count a registered candidate
    under 'shelf' (a slot the old dict lacked entirely)."""
    runner = _runner(tmp_path)
    runner._emit_eval(
        playbook="stub", evaluation_clock="h1_trigger",
        intended_tf="H1", outcome="candidate_emitted",
        candidate={"direction": 1, "entry": 2000.0, "stop": 1990.0,
                   "stop_dist": 10.0, "targets": [2020.0]},
        decision={"result": "registered",
                  "reason_code": "path.setup_registered",
                  "execution_eligible": False,
                  "order_result": "pending_trigger"})
    slot = runner._funnel_counts["stub"]
    assert slot["shelf"] == 1
    assert slot["ineligible"] == 0
    assert slot["candidates"] == (
        slot["ordered"] + slot["refused"] + slot["ineligible"]
        + slot["no_order"] + slot["unresolved"] + slot["shelf"]) == 1


# ------------------------------------------------------- §8.5(d) verdict kind

def test_governing_verdict_stamped_on_the_record(tmp_path):
    """A judgment record that journals the seam's PRECOMPUTED
    verdict (the one the order actually rode on) is stamped
    verdict_kind='governing'."""
    runner = _runner(tmp_path)
    bundle = {"judgment": {"decision": "take", "direction": 1,
                           "reason": "test take"},
              "forecast_evidence": None}
    runner._emit_eval(
        playbook="stub", evaluation_clock="h1_trigger",
        intended_tf="H1", outcome="candidate_emitted",
        candidate={"direction": 1, "entry": 2000.0, "stop": 1990.0,
                   "stop_dist": 10.0, "targets": [2020.0]},
        decision={"result": "accepted", "execution_eligible": True,
                  "order_result": "placed_pending"},
        evidence={"observed": {"entry": 2000.0, "stop": 1990.0,
                               "stop_dist": 10.0, "bias_d1": 1,
                               "bias_h4": 1},
                  "inferred": {"score_total": 80.0}},
        precomputed_judgment=bundle)
    recs = [r for r in runner.journal.records()
            if r.get("type") == "judgment"]
    assert recs, "no judgment record journaled"
    assert recs[-1]["verdict_kind"] == "governing"


def test_passive_tap_stamped_on_the_record(tmp_path):
    """A judgment record from the _emit_eval tap (a fresh
    evaluation at emission, not the seam's verdict) is stamped
    verdict_kind='tap' — so the 132/295 take rate can never again
    mix governing verdicts with passive taps."""
    runner = _runner(tmp_path)
    runner._emit_eval(
        playbook="stub", evaluation_clock="h1_trigger",
        intended_tf="H1", outcome="candidate_emitted",
        candidate={"direction": 1, "entry": 2001.8, "stop": 1991.85,
                   "stop_dist": 9.95, "targets": [2021.7],
                   "asymmetry_score": 80.0},
        decision={"result": "accepted", "execution_eligible": True,
                  "order_result": "placed_pending"},
        evidence={"observed": {"entry": 2001.8, "stop": 1991.85,
                               "stop_dist": 9.95, "bias_d1": 1,
                               "bias_h4": 1},
                  "inferred": {"score_total": 80.0,
                               "score_components": {},
                               "regime": "trend"}})
    recs = [r for r in runner.journal.records()
            if r.get("type") == "judgment"]
    assert recs, "no judgment record journaled"
    assert recs[-1]["verdict_kind"] == "tap"
