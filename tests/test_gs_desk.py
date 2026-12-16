"""Consolidated desk — failing-first tests (owner order 2026-12-10/11).

The desk is the reference bot's shape: many strategies consolidated
into ONE trading operation — no emotion, every trade carrying a LOW /
MEDIUM / HIGH risk class, and a lifecycle that follows each trade
from setup to close.  These tests must FAIL on base 63626225 (no desk
module, no new strategies) and PASS after the lane.

Grounding (no invented thresholds):
- 1.50R first-target floor: the program's own floor (hot-scalp fix,
  owner-ordered) AND the modal first target across real projects
  (RLC T1 1.5R, FvgGold 1.5 — REAL_TRADER_EVIDENCE.md Part D #2).
- Multi-timeframe confirmation is standard (FvgGold H1 EMA filters
  M15; Gold Trend Breakout Lite D1 EMA(100) filters H1; RLC 1H/4H
  filters 5m — Part D #7).
- First test of a level is the best test; retests degrade (POC
  bounce first-test-only; FvgGold freshness — Part D #12).
- Session/killzone windows are standard (FvgGold London 07:00-10:00,
  overlap 12:00-16:00 GMT — Part D #6).
- Consecutive-loss halt after 2 losses is standard (order-flow —
  Part D #8).  GoldenSwing's hard halt stays 6; the desk only
  raises the risk class at 2, it never halts.
- Opposing-zone GREEN/YELLOW/RED is GoldenSwing's own measured
  grading (live/opposing.py).
- Max positions 3 is the hard invariant; open positions >= 2 is
  concentration against that cap.
- Confidence is NOT risk: the playbook score is never a risk input.
"""
from __future__ import annotations

import pytest


def _proposal(**overrides):
    """One desk proposal with clean (LOW-risk) defaults."""
    from goldenswing.execution.consolidated_desk import DeskProposal
    base = {
        "playbook": "qm_m15",
        "direction": 1,
        "entry": 4200.0,
        "stop": 4195.0,
        "tp1": 4207.5,   # 1.5R on a 5.0 stop
        "tp2": 4212.5,   # 2.5R, >=1R above TP1
        "tp3": None,
        "score": 85.0,
        "htf_agrees": True,
        "is_first_test": True,
        "opposing_zone": "GREEN",
        "attainable_r": 1.5,
        "in_killzone": True,
        "consecutive_losses": 0,
        "open_positions": 0,
        "invalidation": "M15 close below the QM level",
    }
    base.update(overrides)
    return DeskProposal(**base)


# ---------------------------------------------------------------- risk class

def test_clean_proposal_is_low_risk():
    from goldenswing.execution.consolidated_desk import classify_trade_risk
    risk = classify_trade_risk(_proposal())
    assert risk.risk_class == "LOW"
    assert risk.factors == []


def test_htf_disagreement_is_high_risk():
    from goldenswing.execution.consolidated_desk import classify_trade_risk
    risk = classify_trade_risk(_proposal(htf_agrees=False))
    assert risk.risk_class == "HIGH"
    assert any("htf" in f for f in risk.factors)


def test_retest_is_high_risk():
    from goldenswing.execution.consolidated_desk import classify_trade_risk
    risk = classify_trade_risk(_proposal(is_first_test=False))
    assert risk.risk_class == "HIGH"
    assert any("retest" in f for f in risk.factors)


def test_red_opposing_zone_is_high_risk():
    from goldenswing.execution.consolidated_desk import classify_trade_risk
    risk = classify_trade_risk(_proposal(opposing_zone="RED"))
    assert risk.risk_class == "HIGH"


def test_fill_below_floor_is_high_risk():
    from goldenswing.execution.consolidated_desk import classify_trade_risk
    risk = classify_trade_risk(_proposal(attainable_r=1.2))
    assert risk.risk_class == "HIGH"


def test_tp1_below_floor_is_high_risk():
    from goldenswing.execution.consolidated_desk import classify_trade_risk
    # TP1 4206.0 on a 5.0 stop = 1.2R and no further rung
    # clears (tp2 removed): the planned geometry is below
    # floor.  With a clearing TP2 the order path plans
    # further and the desk shares that verdict (rfloor lane
    # 2026-12-14).
    risk = classify_trade_risk(_proposal(tp1=4206.0, tp2=None))
    assert risk.risk_class == "HIGH"


def test_outside_killzone_is_medium_risk():
    from goldenswing.execution.consolidated_desk import classify_trade_risk
    risk = classify_trade_risk(_proposal(in_killzone=False))
    assert risk.risk_class == "MEDIUM"


def test_two_consecutive_losses_is_medium_risk():
    from goldenswing.execution.consolidated_desk import classify_trade_risk
    risk = classify_trade_risk(_proposal(consecutive_losses=2))
    assert risk.risk_class == "MEDIUM"


def test_two_open_positions_is_medium_risk():
    from goldenswing.execution.consolidated_desk import classify_trade_risk
    risk = classify_trade_risk(_proposal(open_positions=2))
    assert risk.risk_class == "MEDIUM"


def test_yellow_opposing_zone_is_medium_risk():
    from goldenswing.execution.consolidated_desk import classify_trade_risk
    risk = classify_trade_risk(_proposal(opposing_zone="YELLOW"))
    assert risk.risk_class == "MEDIUM"


def test_high_beats_medium_when_both_present():
    from goldenswing.execution.consolidated_desk import classify_trade_risk
    risk = classify_trade_risk(
        _proposal(in_killzone=False, htf_agrees=False))
    assert risk.risk_class == "HIGH"


def test_confidence_is_not_risk():
    """A high-score signal can still be HIGH risk; a low-score
    signal can still be LOW risk.  The score is never a risk input."""
    from goldenswing.execution.consolidated_desk import classify_trade_risk
    high_score_high_risk = classify_trade_risk(
        _proposal(score=99.0, htf_agrees=False))
    assert high_score_high_risk.risk_class == "HIGH"
    low_score_low_risk = classify_trade_risk(_proposal(score=61.0))
    assert low_score_low_risk.risk_class == "LOW"


# ------------------------------------------------------- desk evaluation

def test_desk_proposes_a_clean_trade():
    from goldenswing.execution.consolidated_desk import ConsolidatedDesk
    desk = ConsolidatedDesk()
    decision = desk.evaluate(_proposal())
    assert decision.decision == "PROPOSE"
    assert decision.risk.risk_class == "LOW"


def test_desk_rejects_without_invalidation_regardless_of_score():
    """An unacceptable trade is rejected regardless of its score:
    no defined invalidation means no trade, even at score 99."""
    from goldenswing.execution.consolidated_desk import ConsolidatedDesk
    desk = ConsolidatedDesk()
    decision = desk.evaluate(_proposal(score=99.0, invalidation=""))
    assert decision.decision == "REJECT"
    assert "invalidation" in decision.reason.lower()


def test_desk_rejects_at_position_cap_regardless_of_score():
    from goldenswing.execution.consolidated_desk import ConsolidatedDesk
    desk = ConsolidatedDesk()
    decision = desk.evaluate(_proposal(score=99.0, open_positions=3))
    assert decision.decision == "REJECT"


def test_desk_does_not_reject_high_risk():
    """Risk classification is NOT a restriction: a HIGH-risk trade
    is proposed (with its class and handling), never deleted."""
    from goldenswing.execution.consolidated_desk import ConsolidatedDesk
    desk = ConsolidatedDesk()
    decision = desk.evaluate(_proposal(htf_agrees=False))
    assert decision.decision == "PROPOSE"
    assert decision.risk.risk_class == "HIGH"


def test_same_direction_overlap_keeps_the_better_risk():
    """Two long proposals at the same level: the LOW-risk one is
    proposed, the HIGH-risk one is recorded as absorbed — not
    deleted, not traded."""
    from goldenswing.execution.consolidated_desk import ConsolidatedDesk
    desk = ConsolidatedDesk()
    low = desk.evaluate(_proposal(playbook="qm_m15"))
    high = desk.evaluate(
        _proposal(playbook="qm_m5", htf_agrees=False))
    assert low.decision == "PROPOSE"
    assert high.decision == "ABSORBED"
    absorbed = desk.ledger.absorbed()
    assert len(absorbed) == 1
    assert absorbed[0].proposal.playbook == "qm_m5"


def test_opposite_direction_conflict_better_risk_wins():
    """A long LOW and a short HIGH at the same level: the long is
    proposed, the short is recorded as conflict-lost."""
    from goldenswing.execution.consolidated_desk import ConsolidatedDesk
    desk = ConsolidatedDesk()
    long_dec = desk.evaluate(_proposal(playbook="qm_m15", direction=1))
    short_dec = desk.evaluate(
        _proposal(playbook="qm_d1", direction=-1, htf_agrees=False,
                  entry=4200.0, stop=4205.0, tp1=4192.5, tp2=4190.0))
    assert long_dec.decision == "PROPOSE"
    assert short_dec.decision == "CONFLICT_LOST"


def test_opposite_direction_equal_risk_holds_both():
    """Equal risk on both sides is genuine conflict: neither is
    proposed, both are recorded as conflict-held for review."""
    from goldenswing.execution.consolidated_desk import ConsolidatedDesk
    desk = ConsolidatedDesk()
    long_dec = desk.evaluate(_proposal(playbook="qm_m15", direction=1))
    short_dec = desk.evaluate(
        _proposal(playbook="qm_d1", direction=-1,
                  entry=4200.0, stop=4205.0, tp1=4192.5, tp2=4187.5))
    # Mirror geometry: tp2 2.5R with rungs 1.0R apart, exactly the
    # long's shape — genuinely equal risk (the old tp2=4190.0 was
    # 0.5R rung spacing, HIGH under the ladder-spacing rule).
    assert long_dec.risk.risk_class == "LOW"
    assert short_dec.risk.risk_class == "LOW"
    # The first proposal stands (it was already proposed); the
    # second is held — the desk does not flip a coin.
    assert long_dec.decision == "PROPOSE"
    assert short_dec.decision == "HOLD"
    held = desk.ledger.held()
    assert len(held) == 1


# ------------------------------------------------------------- lifecycle

def test_lifecycle_fires_in_order():
    """setup -> confirmed -> activated -> TP1 -> breakeven -> TP2
    -> closed, with the outcome recorded per strategy + risk class."""
    from goldenswing.execution.consolidated_desk import ConsolidatedDesk, TradeLifecycle
    desk = ConsolidatedDesk()
    decision = desk.evaluate(_proposal())
    assert decision.decision == "PROPOSE"
    lc = TradeLifecycle(decision)
    events = []
    events.append(lc.advance("setup"))
    events.append(lc.advance("confirmed"))
    events.append(lc.advance("activated"))
    events.append(lc.advance("tp1"))
    events.append(lc.advance("breakeven"))
    events.append(lc.advance("tp2"))
    events.append(lc.advance("closed", r=2.0))
    assert [e.state for e in events] == [
        "SETUP", "CONFIRMED", "ACTIVATED", "TP1", "BREAKEVEN",
        "TP2", "CLOSED"]
    outcome = desk.ledger.outcomes()
    assert len(outcome) == 1
    assert outcome[0].playbook == "qm_m15"
    assert outcome[0].risk_class == "LOW"
    assert outcome[0].r == 2.0


def test_lifecycle_rejects_out_of_order_events():
    from goldenswing.execution.consolidated_desk import ConsolidatedDesk, TradeLifecycle
    desk = ConsolidatedDesk()
    lc = TradeLifecycle(desk.evaluate(_proposal()))
    with pytest.raises(ValueError):
        lc.advance("tp1")  # cannot hit TP1 before activation


def test_lifecycle_earned_breakeven_before_tp1():
    """An earned breakeven (funding/structure event) can precede
    TP1 — the lifecycle orders steps as they happen, it never
    invents a TP1 that did not bank."""
    from goldenswing.execution.consolidated_desk import ConsolidatedDesk, TradeLifecycle
    desk = ConsolidatedDesk()
    lc = TradeLifecycle(desk.evaluate(_proposal()))
    for ev in ("setup", "confirmed", "activated"):
        lc.advance(ev)
    lc.advance("breakeven")  # earned before TP1 — allowed
    lc.advance("tp1")  # TP1 banks after breakeven — allowed
    lc.advance("tp2")
    lc.advance("closed", r=2.0)
    assert [n.state for n in lc.notifications] == [
        "SETUP", "CONFIRMED", "ACTIVATED", "BREAKEVEN", "TP1",
        "TP2", "CLOSED"]


def test_lifecycle_records_a_loss_against_its_risk_class():
    from goldenswing.execution.consolidated_desk import ConsolidatedDesk, TradeLifecycle
    desk = ConsolidatedDesk()
    decision = desk.evaluate(_proposal(htf_agrees=False))
    lc = TradeLifecycle(decision)
    for ev in ("setup", "confirmed", "activated"):
        lc.advance(ev)
    lc.advance("closed", r=-1.0)
    outcome = desk.ledger.outcomes()
    assert outcome[0].risk_class == "HIGH"
    assert outcome[0].r == -1.0


# ------------------------------------------------------- opportunity ledger

def test_ledger_measures_coverage_participation_expectancy():
    """Coverage, participation rate and expectancy are measured
    from recorded opportunities — not just win rate."""
    from goldenswing.execution.consolidated_desk import ConsolidatedDesk
    desk = ConsolidatedDesk()
    desk.evaluate(_proposal(playbook="qm_m15"))
    # A different level (4300, far from 4200) so this HIGH-risk
    # proposal does not overlap the first — it is proposed on its
    # own, with its class, not absorbed.
    desk.evaluate(_proposal(playbook="qm_d1", htf_agrees=False,
                            entry=4300.0, stop=4295.0, tp1=4307.5,
                            tp2=4310.0))
    desk.evaluate(_proposal(playbook="hot_scalp", score=99.0,
                            invalidation=""))
    stats = desk.ledger.stats()
    assert stats["evaluated"] == 3
    assert stats["proposed"] == 2
    assert stats["rejected"] == 1
    assert stats["participation_rate"] == pytest.approx(2 / 3)


def test_ledger_records_every_rejection_for_review():
    from goldenswing.execution.consolidated_desk import ConsolidatedDesk
    desk = ConsolidatedDesk()
    desk.evaluate(_proposal(playbook="hot_scalp", score=99.0,
                            invalidation=""))
    rejected = desk.ledger.rejected()
    assert len(rejected) == 1
    assert rejected[0].proposal.playbook == "hot_scalp"
    assert rejected[0].reason != ""


def test_missed_review_judges_rejections_retrospectively():
    """A rejected opportunity is reviewed against what price did
    afterwards: if it would have hit TP1 without hitting the stop,
    the rejection was a MISS; if it hit the stop first, justified."""
    from goldenswing.execution.consolidated_desk import ConsolidatedDesk
    desk = ConsolidatedDesk()
    # Rejected for no invalidation — but price ran to TP1.
    desk.evaluate(_proposal(playbook="qm_m15", score=99.0,
                            invalidation="", entry=4200.0, stop=4195.0,
                            tp1=4207.5))
    # Price path after the opportunity: never touched 4195, ran
    # through 4207.5.
    review = desk.ledger.review_missed(
        highs=[4201.0, 4205.0, 4208.0, 4210.0],
        lows=[4199.0, 4198.0, 4197.0, 4196.0])
    assert len(review) == 1
    assert review[0].verdict == "MISSED"
    # A second rejection where price hit the stop first: justified.
    desk.evaluate(_proposal(playbook="qm_d1", score=99.0,
                            invalidation="", entry=4200.0, stop=4195.0,
                            tp1=4207.5))
    review2 = desk.ledger.review_missed(
        highs=[4201.0, 4202.0, 4203.0],
        lows=[4199.0, 4194.0, 4193.0])
    assert len(review2) == 1
    assert review2[0].verdict == "JUSTIFIED"


# ------------------------------------------------------- new strategies

def test_qm_m15_is_registered_and_live():
    from goldenswing.execution.playbook_registry import spec_for
    spec = spec_for("qm_m15")
    assert spec is not None
    assert spec.playbook_class.live is True
    assert spec.native_tf == "M15"
    assert spec.route == "native"


def test_qm_m15_daily_is_registered_and_live():
    from goldenswing.execution.playbook_registry import spec_for
    spec = spec_for("qm_m15_daily")
    assert spec is not None
    assert spec.playbook_class.live is True
    assert spec.native_tf == "M15"
    assert spec.route == "native"


def test_levels_h4_sup_buy_is_registered_and_live():
    from goldenswing.execution.playbook_registry import spec_for
    spec = spec_for("levels_h4_sup_buy")
    assert spec is not None
    assert spec.playbook_class.live is True
    assert spec.native_tf == "H4"
    assert spec.trigger_tf == "M15"


def test_qm_m15_finds_a_touch_on_real_data():
    """QM M15 uses the shared QM engine on real M15 bars — a real
    Quasimodo touch must be found, not a fixture."""
    import pandas as pd

    from goldenswing.playbooks.base import EngineContext
    from goldenswing.playbooks.qm_m15 import QMM15Playbook
    path = ("/home/hatch/workspace/gs-mt5-export-20261210/"
            "mt5-M15-20251201-20261210.csv")
    m15 = pd.read_csv(path, parse_dates=["time"])
    m15 = m15.set_index("time")
    pb = QMM15Playbook()
    ctx = EngineContext(df=m15, states=[], years=1.0,
                        instrument="XAUUSD")
    cands = pb.candidates(ctx)
    assert isinstance(cands, list)
    # The QM engine must find at least one touch on a year of M15.
    assert len(cands) >= 1


def test_levels_h4_detects_support_and_buys_the_hold():
    """H4 support levels are real swing lows; an M15 close holding
    above a level after touching it is a buy."""
    import pandas as pd

    from goldenswing.live.levels import detect_h4_supports
    from goldenswing.playbooks.base import EngineContext
    from goldenswing.playbooks.levels_h4 import LevelsH4SupBuyPlaybook
    base = "/home/hatch/workspace/gs-mt5-export-20261210/"
    h4 = pd.read_csv(base + "mt5-H4-20251201-20261210.csv",
                     parse_dates=["time"]).set_index("time")
    m15 = pd.read_csv(base + "mt5-M15-20251201-20261210.csv",
                      parse_dates=["time"]).set_index("time")
    levels = detect_h4_supports(h4)
    assert isinstance(levels, list)
    assert len(levels) >= 1
    assert all(hasattr(lv, "price") and hasattr(lv, "first_seen")
               for lv in levels)
    # The full path: H4 levels threaded in, M15 frame scanned --
    # at least one buy (a hold above a real H4 support) must fire
    # on a year of real bars.
    pb = LevelsH4SupBuyPlaybook()
    pb.set_formation(h4, "H4")
    ctx = EngineContext(df=m15, states=[], years=1.0,
                        instrument="XAUUSD")
    cands = pb.candidates(ctx)
    assert isinstance(cands, list)
    assert len(cands) >= 1
    assert all(c.direction == +1 for c in cands)


# ------------------------------------------------------- reference mapping

def test_reference_mapping_covers_six_names_b2_donde_open():
    """The six reference strategies are mapped by exact name; B2
    and Donde are OPEN (their rules are unknown — never guessed)."""
    from goldenswing.execution.consolidated_desk import REFERENCE_STRATEGIES
    assert set(REFERENCE_STRATEGIES) == {
        "LS Retest H1", "QM M15/D1", "Levels H4 SUP Buy M15",
        "M15 QM Daily", "B2 M15 LS", "Donde H1"}
    assert REFERENCE_STRATEGIES["B2 M15 LS"]["status"] == "OPEN"
    assert REFERENCE_STRATEGIES["Donde H1"]["status"] == "OPEN"
    assert "unknown" in REFERENCE_STRATEGIES["B2 M15 LS"]["note"].lower() \
        or "not known" in REFERENCE_STRATEGIES["B2 M15 LS"]["note"].lower()
    covered = [k for k, v in REFERENCE_STRATEGIES.items()
               if v["status"] in ("COVERED", "BUILT")]
    assert len(covered) >= 4


def test_no_shadow_no_demotions_in_desk():
    """The desk never turns a playbook off: no live=False, no
    shadow tier, no demotion anywhere in the desk module."""
    import inspect

    import goldenswing.execution.consolidated_desk as desk_mod
    src = inspect.getsource(desk_mod)
    assert "live = False" not in src
    assert "SHADOW" not in src.upper().replace("NO SHADOW", "")


# ------------------------------------------------------- runner routes
# (the acceptance bar: the strategies are actually USED — the routes
# run on real frames and reach the desk, not just implemented).

import pandas as pd


def _load_frame(name):
    import pandas as pd
    base = "/home/hatch/workspace/gs-mt5-export-20261210/"
    return pd.read_csv(base + name,
                       parse_dates=["time"]).set_index("time")


def _first_touch(pb, ctx):
    """First candidate of a playbook on a frame (scan order)."""
    cands = pb.candidates(ctx)
    assert cands, "no candidate on the frame"
    return cands[0]


def _tick_at(runner, frame, bar_idx):
    """A fresh live tick at one bar's close (tight spread so the
    friction gate passes)."""
    last_close = frame.index[bar_idx] + pd.Timedelta(minutes=15)
    mid = float(frame["close"].iloc[bar_idx])
    runner._last_tick = {
        "mid": mid, "bid": mid - 0.025, "ask": mid + 0.025,
        "spread": 0.05,
        "time": last_close + pd.Timedelta(minutes=2)}


def _stack_h1(runner):
    """The fill path reads the H1 frame from the runner's stack —
    a market fill needs it (a pending limit never reaches it)."""
    from types import SimpleNamespace
    h1 = _load_frame("mt5-H1-20251201-20261210.csv")
    runner._stack = SimpleNamespace(frames={"H1": h1})


def test_desk_route_qm_m15_runs_on_real_data(tmp_path):
    """_run_qm_m15 evaluates a real M15 touch on a live close and
    reaches the desk (the ledger is the proof the desk saw it)."""
    from test_p3_trader import _FakeScore, _runner

    from goldenswing.playbooks.base import EngineContext
    from goldenswing.playbooks.qm_m15 import QMM15Playbook
    m15 = _load_frame("mt5-M15-20251201-20261210.csv")
    pb = QMM15Playbook()
    ctx = EngineContext(df=m15, states=[], years=1.0,
                        instrument="XAUUSD")
    first = _first_touch(pb, ctx)
    # Truncate AT the touch bar: a live-close evaluation presents
    # the frame as of the touch's own close (the streaming machine
    # emits the signal ON the touch bar).
    frame = m15.iloc[:first.signal_index + 1]
    runner = _runner(tmp_path)
    runner._score_for = lambda **kw: _FakeScore(70.0, 25.0, 15.0)
    _stack_h1(runner)
    _tick_at(runner, frame, len(frame) - 1)
    out = runner._run_qm_m15(frame, {})
    assert isinstance(out, list)
    assert len(out) == 1
    assert out[0]["direction"] == int(first.direction)
    # The desk evaluated the opportunity (ledger) and the funnel
    # record carries the risk class.
    assert runner._desk.ledger.stats()["evaluated"] >= 1
    recs = [r for r in runner.journal.records()
            if r.get("type") == "evaluation"
            and r.get("playbook") == "qm_m15"
            and r.get("outcome") == "candidate_emitted"]
    assert recs, "no qm_m15 candidate funnel record"
    assert "desk" in str(recs[-1].get("reason", "")).lower()
    assert (recs[-1].get("candidate") or {}).get(
        "desk_risk_class") in ("LOW", "MEDIUM", "HIGH")


def test_desk_route_qm_m15_daily_runs_on_real_data(tmp_path):
    """_run_qm_m15_daily: the D1 bias is read from the real D1
    frame and the M15 touch is evaluated only when it agrees."""
    from test_p3_trader import _FakeScore, _runner

    from goldenswing.playbooks.base import EngineContext
    from goldenswing.playbooks.qm_m15_daily import (
        d1_bias_from_frame,
    )
    m15 = _load_frame("mt5-M15-20251201-20261210.csv")
    d1 = _load_frame("mt5-D1-20251201-20261210.csv")
    ctx = EngineContext(df=m15, states=[], years=1.0,
                        instrument="XAUUSD")
    # Find the first touch whose direction agrees with the D1
    # bias at its own date (the route reads the bias from the
    # real D1 frame, truncated to that date).  The raw M15 QM
    # candidates are the search space (the daily playbook's
    # candidates() with bias 0 returns [] by design).
    from goldenswing.playbooks.qm_m15 import QMM15Playbook
    raw = QMM15Playbook().candidates(ctx)
    chosen = None
    for cand in raw:
        ts = m15.index[cand.signal_index]
        d1_cut = d1.loc[:ts]
        bias = d1_bias_from_frame(d1_cut)
        if bias != 0 and (bias > 0) == (cand.direction > 0):
            chosen = (cand, ts)
            break
    assert chosen is not None, "no bias-agreeing touch found"
    cand, ts = chosen
    frame = m15.iloc[:cand.signal_index + 1]
    d1_frame = d1.loc[:ts]
    runner = _runner(tmp_path)
    runner._score_for = lambda **kw: _FakeScore(70.0, 25.0, 15.0)
    _stack_h1(runner)
    _tick_at(runner, frame, len(frame) - 1)
    out = runner._run_qm_m15_daily(frame, d1_frame, {})
    assert isinstance(out, list)
    # The truncated frame holds every touch up to the chosen one
    # (the route returns all of them); the chosen touch — the
    # first whose direction agrees with the D1 bias — must be
    # among them, and it is the one the desk evaluated.
    assert any(o["touch_index"] == cand.signal_index for o in out)
    assert runner._desk.ledger.stats()["evaluated"] >= 1
    recs = [r for r in runner.journal.records()
            if r.get("type") == "evaluation"
            and r.get("playbook") == "qm_m15_daily"
            and r.get("outcome") == "candidate_emitted"]
    assert recs, "no qm_m15_daily candidate funnel record"


def test_desk_route_levels_h4_runs_on_real_data(tmp_path):
    """_run_levels_h4: the real H4 frame is threaded in and the
    M15 hold above a real H4 support reaches the desk."""
    from test_p3_trader import _FakeScore, _runner

    from goldenswing.playbooks.base import EngineContext
    from goldenswing.playbooks.levels_h4 import LevelsH4SupBuyPlaybook
    m15 = _load_frame("mt5-M15-20251201-20261210.csv")
    h4 = _load_frame("mt5-H4-20251201-20261210.csv")
    pb = LevelsH4SupBuyPlaybook()
    pb.set_formation(h4, "H4")
    ctx = EngineContext(df=m15, states=[], years=1.0,
                        instrument="XAUUSD")
    first = _first_touch(pb, ctx)
    frame = m15.iloc[:first.signal_index + 1]
    runner = _runner(tmp_path)
    runner._score_for = lambda **kw: _FakeScore(70.0, 25.0, 15.0)
    _stack_h1(runner)
    _tick_at(runner, frame, len(frame) - 1)
    out = runner._run_levels_h4(frame, h4, {})
    assert isinstance(out, list)
    assert len(out) == 1
    assert out[0]["direction"] == +1
    assert runner._desk.ledger.stats()["evaluated"] >= 1
    recs = [r for r in runner.journal.records()
            if r.get("type") == "evaluation"
            and r.get("playbook") == "levels_h4_sup_buy"
            and r.get("outcome") == "candidate_emitted"]
    assert recs, "no levels_h4_sup_buy candidate funnel record"
    assert (recs[-1].get("candidate") or {}).get(
        "desk_risk_class") in ("LOW", "MEDIUM", "HIGH")


# ------------------------------------------------------- unified assessment


def test_desk_holds_when_lower_tf_measured_but_not_confirming():
    """A proposal whose lower TFs were measured and none confirmed
    is HELD (waits for confirmation), not proposed and not deleted.
    (Owner case 2026-12-11: "no lower TF confirms" means WAIT.)"""
    from goldenswing.execution.consolidated_desk import ConsolidatedDesk
    desk = ConsolidatedDesk()
    proposal = _proposal(lower_tf_measured=True,
                         lower_tf_confirmed=False)
    decision = desk.evaluate(proposal)
    assert decision.decision == "HOLD"
    assert "confirmation" in decision.reason
    assert decision.assessment is not None
    assert (decision.assessment.entry_decision
            == "wait_for_confirmation")
    # The hold is recorded in the ledger — never deleted.
    assert desk.ledger.stats()["evaluated"] == 1
    assert desk.ledger.stats()["held"] == 1
    assert desk.ledger.stats()["participation_rate"] == 0


def test_desk_holds_when_first_touch_declared_but_not_validated():
    """order_block declares first-touch, but the measurement does
    NOT validate it for asian/d1_down (expectancy -0.056) — so an
    unconfirmed OB setup still waits."""
    from goldenswing.execution.consolidated_desk import ConsolidatedDesk
    desk = ConsolidatedDesk()
    proposal = _proposal(playbook="order_block",
                         session="asian", regime="d1_down",
                         lower_tf_measured=True,
                         lower_tf_confirmed=False,
                         first_touch_declared=True)
    decision = desk.evaluate(proposal)
    assert decision.decision == "HOLD"


def test_desk_proposes_when_lower_tf_confirms():
    """A confirming lower TF means the proposal proceeds (PROPOSE)
    with the unified assessment attached."""
    from goldenswing.execution.consolidated_desk import ConsolidatedDesk
    desk = ConsolidatedDesk()
    proposal = _proposal(lower_tf_measured=True,
                         lower_tf_confirmed=True)
    decision = desk.evaluate(proposal)
    assert decision.decision == "PROPOSE"
    assert decision.assessment is not None
    assert decision.assessment.entry_decision == "ready"
    # qm_m15 is unmeasured (no recorded outcomes) — conviction is
    # honestly None, never the placeholder 60.
    assert decision.assessment.conviction is None


def test_desk_proposes_when_lower_tf_unmeasured():
    """Unmeasured lower TFs (absent frames) are a degraded-data
    fallback — the proposal proceeds, never blocked on missing data."""
    from goldenswing.execution.consolidated_desk import ConsolidatedDesk
    desk = ConsolidatedDesk()
    proposal = _proposal(lower_tf_measured=False,
                         lower_tf_confirmed=False)
    decision = desk.evaluate(proposal)
    assert decision.decision == "PROPOSE"
    assert decision.assessment is not None
    assert decision.assessment.entry_decision == "ready"


def test_desk_decision_carries_calibrated_conviction():
    """The decision's assessment carries the CALIBRATED conviction
    for the playbook/session/regime cell — never the placeholder 60."""
    from goldenswing.execution.consolidated_desk import ConsolidatedDesk
    desk = ConsolidatedDesk()
    proposal = _proposal(playbook="order_block",
                         session="asian", regime="d1_up",
                         lower_tf_measured=True,
                         lower_tf_confirmed=True)
    decision = desk.evaluate(proposal)
    assert decision.assessment is not None
    # asian/d1_up: expectancy +0.226 -> score 50 + 30*0.226 = 56.78
    assert decision.assessment.conviction is not None
    assert abs(decision.assessment.conviction - 56.78) < 0.1
    assert decision.assessment.conviction_evidence["n"] == 18


# ------------------------------------------- stale active (funnel seam lane)

def test_playbook_never_absorbed_by_its_own_stale_proposal():
    """Seam replay 2026-10-05..09: owner_shape was absorbed by
    owner_shape (x3) and sweep_reversal conflict-lost to itself —
    a PROPOSE whose order then died downstream (r_floor / pending
    cancel) stayed in _active forever, since only a position close
    cleared it.  A playbook's newest proposal supersedes its own
    stale active entry; it can never absorb/conflict itself."""
    from goldenswing.execution.consolidated_desk import ConsolidatedDesk
    desk = ConsolidatedDesk()
    first = desk.evaluate(_proposal(playbook="owner_shape"))
    assert first.decision == "PROPOSE"
    # Same playbook, same level, now HIGH risk (the replay shape:
    # MEDIUM stale beats HIGH fresh).
    second = desk.evaluate(
        _proposal(playbook="owner_shape", htf_agrees=False))
    assert second.decision == "PROPOSE"
    # Opposite direction from the same playbook also supersedes.
    third = desk.evaluate(
        _proposal(playbook="owner_shape", direction=-1,
                  htf_agrees=False, entry=4200.0, stop=4205.0,
                  tp1=4192.5, tp2=4190.0))
    assert third.decision == "PROPOSE"


def test_other_playbook_still_absorbed_by_active():
    """Supersede is self-only: a different playbook at the same
    level is still absorbed by the active better-risk proposal."""
    from goldenswing.execution.consolidated_desk import ConsolidatedDesk
    desk = ConsolidatedDesk()
    assert desk.evaluate(
        _proposal(playbook="owner_shape")).decision == "PROPOSE"
    other = desk.evaluate(
        _proposal(playbook="qm_m5", htf_agrees=False))
    assert other.decision == "ABSORBED"
