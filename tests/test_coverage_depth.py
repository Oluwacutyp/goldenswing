"""Coverage depth: session presence, participation, diversity.

The desk measured global counts only; every evaluation record
already carried a DST-aware session stamp that nothing
aggregated.  These tests pin the missing measurements: presence
per session (absent = named), per-playbook participation class,
diversity of takes, missed/expectancy splits — plus the real
levels route's session slice on the Dec-11 export.
"""
import os
from pathlib import Path

import pytest

from goldenswing.execution.coverage_depth import (
    SESSIONS,
    candidate_sessions,
    fold_record,
    measure,
    measure_records,
    new_state,
    render_lines,
)

REGISTERED = [("alpha", "h1_roster"), ("beta", "h1_roster"),
              ("gamma", "native"), ("delta", "native"),
              ("epsilon", "auction_value")]


def _rec(playbook, session, outcome="no_setup", decision=None,
         reason_code=None, ts="2026-12-11 10:00:00+00:00"):
    return {"type": "evaluation", "kind": "playbook_eval",
            "playbook": playbook, "outcome": outcome,
            "decision": decision, "reason_code": reason_code,
            "ts": ts,
            "session": {"evaluation": {"session": session,
                                       "killzone": None},
                        "candidate_bar": None}}


def _ordered():
    return {"result": "ordered", "order_result": "filled"}


def _refused(code="risk.geometry"):
    return {"result": "refused", "reason_code": code}


def _records():
    recs = []
    # alpha: present asia+london, fires, orders twice in asia.
    recs += [_rec("alpha", "asia")] * 3
    recs += [_rec("alpha", "asia", "candidate_emitted",
                  _ordered())] * 2
    recs += [_rec("alpha", "london", "candidate_emitted",
                  _refused())]
    # beta: evaluated in london, never fires.
    recs += [_rec("beta", "london")] * 4
    # gamma: fires in overlap, always refused.
    recs += [_rec("gamma", "overlap", "candidate_emitted",
                  _refused("floor.total"))] * 3
    # delta: orders once in newyork.  epsilon: never called.
    recs += [_rec("delta", "newyork", "candidate_emitted",
                  _ordered())]
    # one unstamped record: named unknown, never guessed.
    bare = _rec("alpha", "asia")
    bare["session"] = {"evaluation": None, "candidate_bar": None}
    recs.append(bare)
    # trigger events are not evaluation presence.
    recs.append({"type": "evaluation", "kind": "trigger_event",
                 "trigger_stage": "fired", "playbook": "epsilon"})
    return recs


def test_session_presence_and_absent_named():
    report = measure_records(_records(), registered=REGISTERED)
    by = {s["session"]: s for s in report["sessions"]}
    assert by["asia"]["evaluations"] == 5
    assert by["asia"]["playbooks_present"] == 1
    assert by["asia"]["candidates"] == 2
    assert by["asia"]["participation"] == 1.0
    assert by["london"]["candidates"] == 1
    assert by["london"]["participation"] == 0.0
    assert by["off"]["present"] is False
    assert report["absent_sessions"] == ["off"]
    assert by["unknown"]["evaluations"] == 1
    assert "NO evaluation recorded in off-hours" in \
        report["verdict_line"]
    assert "Present in 4 of 5 sessions" in report["verdict_line"]


def test_playbook_participation_classes():
    report = measure_records(_records(), registered=REGISTERED)
    by = {p["name"]: p for p in report["playbooks"]}
    assert by["alpha"]["class"] == "ordered"
    assert by["alpha"]["sessions_present"] == ["asia", "london"]
    assert by["beta"]["class"] == "evaluated_never_fired"
    assert by["beta"]["no_setup_share"] == 1.0
    assert by["gamma"]["class"] == "fired_never_ordered"
    assert by["gamma"]["top_refusal_code"] == "floor.total"
    assert by["gamma"]["top_refusal_n"] == 3
    assert by["epsilon"]["class"] == "never_called"
    assert report["playbooks_by_class"]["never_called"] == \
        ["epsilon"]


def test_diversity_of_takes():
    report = measure_records(_records(), registered=REGISTERED)
    div = report["diversity"]
    # 3 ordered: alpha x2, delta x1.
    assert div["by_playbook"]["total"] == 3
    assert div["by_playbook"]["top"] == "alpha"
    assert div["by_playbook"]["top_share"] == pytest.approx(2 / 3,
                                                            abs=1e-3)
    assert div["by_playbook"]["effective_n"] == pytest.approx(
        1.8, abs=0.01)
    assert div["by_family"]["top"] == "h1_roster"
    assert div["by_session"]["top"] == "asia"


def test_diversity_absent_when_nothing_ordered():
    recs = [_rec("alpha", "asia", "candidate_emitted", _refused())]
    report = measure_records(recs, registered=REGISTERED)
    assert report["diversity"]["by_playbook"] is None
    assert "nothing ordered yet" in report["verdict_line"]


def test_empty_report_is_named_absence():
    report = measure(new_state(), registered=REGISTERED)
    assert report["evaluations"] == 0
    assert report["absent_sessions"] == list(SESSIONS)
    lines = render_lines(report)
    assert len(lines) == 1
    assert "unproven" in lines[0]


def test_missed_and_expectancy_splits():
    missed = [
        {"playbook": "gamma", "reason_code": "floor.total",
         "avoidability": "avoidable",
         "missed_at": "2026-12-11T14:00:00+00:00",
         "counterfactual": {"realized_r": 1.5}},
        {"playbook": "gamma", "reason_code": "risk.geometry",
         "avoidability": "correct_refusal",
         "missed_at": "2026-12-11T03:00:00+00:00",
         "counterfactual": {"realized_r": 2.0}},
        {"playbook": "alpha", "reason_code": "desk.reject",
         "avoidability": "pending", "missed_at": None,
         "counterfactual": None},
    ]
    outcomes = [
        {"playbook": "alpha", "risk_class": "LOW",
         "session": "asian", "r": 2.0},
        {"playbook": "alpha", "risk_class": "HIGH",
         "session": "asian", "r": -1.0},
        {"playbook": "delta", "risk_class": "LOW",
         "session": "new_york", "r": 0.5},
    ]
    report = measure_records(_records(), registered=REGISTERED,
                             missed=missed, outcomes=outcomes)
    by_sess = {r["session"]: r
               for r in report["missed"]["by_session"]}
    # 14:00 UTC in December = overlap (NY open 12:00 UTC).
    assert by_sess["overlap"]["avoidable"] == 1
    assert by_sess["overlap"]["avoidable_cost_r"] == 1.5
    assert by_sess["asia"]["total"] == 1
    assert by_sess["unknown"]["total"] == 1
    assert report["missed"]["by_playbook"]["gamma"] == 2
    exp = report["expectancy"]
    assert exp["closed"] == 3
    low = next(r for r in exp["by_risk_class"]
               if r["name"] == "LOW")
    assert low["expectancy"] == pytest.approx(1.25)
    # Desk-clock vocabulary stays verbatim, never merged into
    # the funnel stamp's asia/newyork.
    names = {r["name"] for r in exp["by_session_desk_clock"]}
    assert names == {"asian", "new_york"}


def test_render_collapses_zero_rows():
    report = measure_records(_records(), registered=REGISTERED)
    text = "\n".join(render_lines(report))
    assert text.startswith("Verdict:")
    assert "absent (zero evaluations" in text
    assert "gamma: fired 3×, never ordered" in text
    assert "evaluated, never fired (1): beta" in text
    assert "never called (1 of 5 registered): epsilon" in text
    # The absent session gets no per-session row of its own.
    assert "off-hours:" not in text


def test_fold_ignores_non_evaluations():
    state = new_state()
    fold_record(state, {"type": "note"})
    fold_record(state, "junk")
    fold_record(state, {"type": "evaluation",
                        "kind": "trigger_event"})
    assert state["evaluations"] == 0


def test_candidate_sessions_unit():
    rows = [
        {"time": "2026-01-08 00:45:00+00:00", "r": -1.0,
         "reason": "stop"},
        {"time": "2026-04-14 09:30:00+00:00", "r": 2.0,
         "reason": "target"},
        {"time": "2026-04-14 10:30:00+00:00", "r": 0.0,
         "reason": "open"},
    ]
    cov = candidate_sessions(rows)
    by = {s["session"]: s for s in cov["sessions"]}
    assert by["asia"]["candidates"] == 1
    assert by["london"]["candidates"] == 2
    assert by["london"]["finished"] == 1  # open is not earnings
    assert by["london"]["expectancy"] == 2.0
    assert "overlap" in cov["absent_sessions"]


def test_desk_outcome_carries_session():
    from goldenswing.execution.consolidated_desk import (
        ConsolidatedDesk,
        DeskProposal,
        TradeLifecycle,
    )
    desk = ConsolidatedDesk()
    proposal = DeskProposal(
        playbook="alpha", direction=1, entry=100.0, stop=99.0,
        tp1=101.5, invalidation="close below 99",
        session="asian")
    decision = desk.evaluate(proposal)
    assert decision.decision == "PROPOSE"
    life = TradeLifecycle(decision, desk.ledger)
    for event in ("SETUP", "CONFIRMED", "ACTIVATED"):
        life.advance(event)
    life.advance("CLOSED", r=1.5)
    outcomes = desk.ledger.outcomes()
    assert len(outcomes) == 1
    assert outcomes[0].session == "asian"


def test_runner_fold_and_blocked_stats():
    from goldenswing.execution.mt5_runner import MT5Runner
    from goldenswing.execution.opportunity import MissedTracker
    runner = MT5Runner.__new__(MT5Runner)
    runner._coverage_depth_state = new_state()
    runner._missed = MissedTracker()
    runner._desk = None
    runner._blocked_leg_counts = {}
    runner._blocked_last = None
    runner._blocked_last_detail = {}
    runner._blocked_total = 0
    runner._manipulation_blocked = 0
    runner._confirmation_blocked = 0
    runner._signal_counts = {}
    for rec in _records():
        fold_record(runner._coverage_depth_state, rec)
    line = runner.coverage_depth_line()
    assert "Present in" in line
    stats = runner.blocked_stats()
    assert stats["coverage_depth"]["evaluations"] == \
        len(_records()) - 1  # trigger event excluded
    assert stats["coverage_depth"]["absent_sessions"] == ["off"]


def test_status_hub_shows_session_coverage(tmp_path, monkeypatch):
    from test_mt5_telegram_control import OWNER, _runner

    from goldenswing.execution.mt5_commands import _mt5_status
    monkeypatch.setenv("GS_TELEGRAM_CHAT_ID", OWNER)
    (tmp_path / "mt5_journal.jsonl").write_text("", encoding="utf-8")
    runner = _runner(tmp_path)
    for rec in _records():
        fold_record(runner._coverage_depth_state, rec)
    result = _mt5_status(runner._command_context(), ["details"])
    assert "Session Coverage" in result.text
    assert "Present in 4 of 5 sessions" in result.text


def test_signal_web_coverage_section():
    import pandas as pd

    from goldenswing.charts.signal_web import (
        build_signal_web_model,
        build_signal_web_page,
    )
    rows = [
        {"bar": 1, "time": "2026-01-08 00:45:00+00:00",
         "entry": 100.0, "stop": 99.0, "target": 101.5,
         "atr": 1.0, "r": -1.0, "reason": "stop", "hold": 4},
        {"bar": 2, "time": "2026-04-14 10:30:00+00:00",
         "entry": 100.0, "stop": 99.0, "target": 101.5,
         "atr": 1.0, "r": 2.0, "reason": "target", "hold": 3},
    ]
    # Export frame ends after the last candidate (2026-04-14
    # 11:00): candidates after the derived as_of are lookahead
    # and excluded (chart6b/battery44), so a Jan frame beside
    # Jan/Apr candidates was never a real export shape.
    idx = pd.date_range("2026-04-12", periods=60, freq="h",
                        tz="UTC")
    frame = pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0,
         "close": 100.5, "volume": 1.0}, index=idx)
    model = build_signal_web_model(frames={"H1": frame},
                                   candidates=rows)
    assert model["coverage"]["candidates"] == 2
    page = build_signal_web_page(model)
    assert "Always ready" in page
    assert "%%COVERAGE_SECTION%%" not in page
    assert "blind there on this replay" in page


EXPORT = Path(os.environ.get(
    "GS_EXPORT_DIR",
    "/home/hatch/workspace/gs-mt5-export-20261211"))


@pytest.mark.skipif(not EXPORT.exists(),
                    reason="real export not on this box")
def test_real_levels_route_session_coverage():
    """Real data: the levels route's own candidates on the
    Dec-11 export, split by session.  Pins the measured shape
    after QM conviction validity (waits replace bar caps,
    candidates 22 -> 55) and the geometry floor at
    construction (risk >= 0.50xATR, 55 -> 40, expectancy
    -0.41 -> +0.18): present in all five sessions."""
    from goldenswing.charts.signal_web import load_export_frames
    from goldenswing.playbooks.base import EngineContext
    from goldenswing.playbooks.levels_h4 import LevelsH4SupBuyPlaybook
    frames = load_export_frames(EXPORT)
    pb = LevelsH4SupBuyPlaybook()
    pb.set_formation(frames["H4"], "H4")
    ctx = EngineContext(df=frames["M15"], states=[], years=1.0,
                        instrument="XAUUSD")
    rows = [{"time": str(frames["M15"].index[c.outcome.entry_index]),
             "r": float(c.outcome.r_net),
             "reason": c.outcome.exit_reason}
            for c in pb.candidates(ctx)]
    cov = candidate_sessions(rows)
    by = {s["session"]: s for s in cov["sessions"]}
    assert cov["candidates"] == len(rows) == 40
    assert cov["absent_sessions"] == []
    assert by["unknown"]["candidates"] == 0
    assert by["asia"]["candidates"] == 10
    assert by["london"]["expectancy"] > 0.5
    assert abs(by["overlap"]["expectancy"]) < 0.3
    assert sum(s["candidates"] for s in cov["sessions"]) == 40
