"""Audit P2 — lifecycle ledger: counts proven against a driven
lifecycle, not asserted from the ledger's existence.

Every test pins the ledger to the engine's own journal records:
the evaluation half must match funnel.summarize_evaluations on
the same records (no second counting system), and the later
stages must match the open / management_verdict / close records
the runner itself wrote while a playbook was driven through
evaluate -> candidate -> accept/reject -> submit -> fill ->
manage -> close -> grade.
"""
from __future__ import annotations

from types import SimpleNamespace

import pandas as pd
import pytest
from test_p3_trader import (
    _drive_one,
    _FakeScore,
    _flat_h1,
    _runner,
    _sig,
    _StubPB,
)

from goldenswing.execution.funnel import summarize_evaluations
from goldenswing.execution.lifecycle_ledger import (
    ALL_ROUTES,
    STAGES,
    build_ledger,
    lifecycle_report,
    render_lines,
)
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES

# ------------------------------------------------------------ helpers

def _journal(runner):
    return runner.journal.records()


def _evals(records, playbook):
    return [r for r in records
            if r.get("type") == "evaluation"
            and r.get("playbook") == playbook]


def _drive_accepted(runner, h1, pb_name="fvg_midline"):
    """One stub signal through the live path; returns the ticket."""
    runner._stack = SimpleNamespace(frames={"H1": h1})
    runner._score_for = lambda **kw: _FakeScore(70.0, 25.0, 15.0)
    _drive_one(runner, _StubPB(pb_name, _sig()), h1)
    assert len(runner.executor.orders) == 1, (
        "expected the drive to place exactly one order")
    return runner.executor.orders[0]["ticket"]


def _close_one_more_h1_bar(runner, h1):
    """Append one closed H1 bar to the runner's stack, so the
    position's management clock has a new close and the manage
    pass is due (XD-4: due iff a new bar on the position's own
    clock closed since its last pass)."""
    nxt = h1.index[-1] + pd.Timedelta(hours=1)
    row = pd.DataFrame(
        {"open": [2000.5], "high": [2001.0], "low": [1999.5],
         "close": [2000.5], "volume": [100.0], "real_volume": [0.0],
         "spread": [30]},
        index=pd.DatetimeIndex([nxt], tz="UTC"))
    extended = pd.concat([h1, row])
    runner._stack.frames["H1"] = extended
    return extended


def _eval_record(*, playbook, outcome="no_setup", source=None,
                 decision=None, clock="h1_close"):
    rec = {"type": "evaluation", "playbook": playbook,
           "outcome": outcome, "evaluation_clock": clock,
           "evaluation_source": source, "decision": decision}
    return rec


# ------------------------------------------------------------ coverage

def test_ledger_covers_all_35_routes_even_with_no_records():
    ledger = build_ledger([], registered_names=ALL_ROUTES)
    assert sorted(ledger["by_route"]) == sorted(ALL_ROUTES)
    assert len(ALL_ROUTES) == 116  # 112 registry playbooks (qmlevels lane +3) + 4 extra routes (hot_scalp + 3 v0.3 desks); pin was stale at 109 since registry passed 105
    assert set(PLAYBOOK_NAMES) <= set(ALL_ROUTES)
    for extra in ("hot_scalp", "desk_swing", "desk_intraday",
                  "desk_scalp"):
        assert extra in ledger["by_route"]
    assert sorted(ledger["not_called"]) == sorted(ALL_ROUTES)
    for row in ledger["by_route"].values():
        for stage in STAGES:
            assert row[stage] == 0
    assert ledger["reconciles"] is True
    assert ledger["isolation_violations"] == []
    assert ledger["unattributed_closes"]["count"] == 0


def test_ledger_evaluation_half_matches_the_funnel():
    """No second counting system: the ledger's evaluation counts
    ARE the funnel's counts on the same records."""
    records = [
        _eval_record(playbook="fvg_limit", outcome="no_setup",
                     source="live_close"),
        _eval_record(playbook="fvg_limit",
                     outcome="candidate_emitted",
                     source="live_close",
                     decision={"result": "refused",
                               "reason_code": "gate.friction",
                               "order_result": "not_attempted"}),
        _eval_record(playbook="qm_m5", outcome="candidate_emitted",
                     source="warmup_scan",
                     decision={"result": "accepted",
                               "reason_code": None,
                               "order_result": "not_attempted",
                               "execution_eligible": False}),
        _eval_record(playbook="qm_m5", outcome="no_setup",
                     source="warmup_scan"),
    ]
    ledger = build_ledger(records, registered_names=ALL_ROUTES)
    funnel = summarize_evaluations(records,
                                   registered_names=ALL_ROUTES)
    for name in ("fvg_limit", "qm_m5"):
        row = ledger["by_route"][name]
        frow = funnel["by_playbook"][name]
        assert row["evaluated"] == frow["evaluations"]
        assert row["outcomes"] == frow["outcomes"]
        assert row["candidate"] == frow["candidates"]
        assert row["terminal"] == frow["terminal"]
        assert row["terminal_by_code"] == frow["terminal_by_code"]


# ------------------------------------------------------------ full drive

def test_full_lifecycle_counts_each_transition_exactly_once(tmp_path):
    runner = _runner(tmp_path, execute_playbooks=("fvg_midline",))
    h1 = _flat_h1()
    ticket = _drive_accepted(runner, h1)
    records = _journal(runner)
    ledger = build_ledger(records, registered_names=ALL_ROUTES)
    row = ledger["by_route"]["fvg_midline"]
    # The drive wrote exactly one evaluation, one candidate, one
    # acceptance, one submission, one fill (open record).
    assert row["evaluated"] == 1
    assert row["candidate"] == 1
    assert row["accepted"] == 1
    assert row["rejected"] == 0
    assert row["submitted"] == 1
    assert row["filled"] == 1
    # The open record names the ticket the executor filled.
    opens = [r for r in records if r.get("type") == "open"]
    assert len(opens) == 1
    assert opens[0]["ticket"] == ticket
    assert opens[0]["playbook"] == "fvg_midline"

    # Manage on the bar close: exactly one position managed —
    # after one more H1 bar closes, so the manage pass is due.
    h1 = _close_one_more_h1_bar(runner, h1)
    runner._manage_positions_bar_close({})
    ledger = build_ledger(_journal(runner),
                          registered_names=ALL_ROUTES)
    row = ledger["by_route"]["fvg_midline"]
    assert row["managed"] == 1
    verdicts = [r for r in _journal(runner)
                if r.get("type") == "management_verdict"]
    assert len(verdicts) == 1
    assert verdicts[0]["playbook"] == "fvg_midline"
    assert verdicts[0]["ticket"] == ticket

    # Close on a target: closed once, graded once, R measured.
    # _record_close books into stats["reconciled_closed"] — the
    # caller owns the counter, so it arrives initialized.
    runner._record_close(ticket, 2030.0, "target",
                         {"reconciled_closed": 0})
    ledger = build_ledger(_journal(runner),
                          registered_names=ALL_ROUTES)
    row = ledger["by_route"]["fvg_midline"]
    assert row["closed"] == 1
    assert row["fully_graded"] == 1
    # The graded R is the journal's own recorded R: the manage
    # pass banked a partial before this close, so the close books
    # the volume-weighted realized R (2.4), not the naive 3.0 —
    # the ledger reports the record, never re-derives it.
    close_rec = next(r for r in _journal(runner)
                     if r.get("type") == "close")
    assert row["total_r"] == pytest.approx(close_rec["r_net"])
    assert row["wins"] == 1 and row["losses"] == 0
    assert row["closed_by_reason"] == {"target": 1}
    # Nothing double-counted anywhere upstream.
    assert row["evaluated"] == 1
    assert row["candidate"] == 1
    assert row["submitted"] == 1
    assert row["filled"] == 1
    assert ledger["reconciles"] is True
    assert ledger["unattributed_closes"]["count"] == 0


def test_rejected_candidate_counts_once_with_exact_code(tmp_path):
    """Friction refusal: the decision accepts analytically, the
    order path refuses — the ledger's rejected count and code
    must equal the journal record's own terminal decision."""
    runner = _runner(tmp_path, execute_playbooks=("fvg_midline",))
    # Spread 2.0 over a 10.0 stop = 0.20 > the 0.10 friction gate.
    runner._last_tick = {"mid": 2000.0, "bid": 1999.0,
                         "ask": 2001.0, "spread": 2.0,
                         "time": "2026-10-14 12:00:00"}
    h1 = _flat_h1()
    runner._stack = SimpleNamespace(frames={"H1": h1})
    runner._score_for = lambda **kw: _FakeScore(70.0, 25.0, 15.0)
    _drive_one(runner, _StubPB("fvg_midline", _sig()), h1)
    assert len(runner.executor.orders) == 0
    records = _journal(runner)
    ledger = build_ledger(records, registered_names=ALL_ROUTES)
    row = ledger["by_route"]["fvg_midline"]
    assert row["evaluated"] == 1
    assert row["candidate"] == 1
    assert row["accepted"] == 0
    assert row["rejected"] == 1
    assert row["submitted"] == 0
    assert row["filled"] == 0
    # The exact code is the record's own terminal code — the
    # ledger never invents one.
    rec = _evals(records, "fvg_midline")[0]
    code = rec["decision"]["reason_code"]
    assert code == "risk.friction"
    assert row["refusals_by_code"] == {"risk.friction": 1}
    assert ledger["reconciles"] is True


# ------------------------------------------------------------ source split

def test_source_split_live_vs_analytical_is_exact():
    records = [
        _eval_record(playbook="qm_m5", outcome="no_setup",
                     source="live_close"),
        _eval_record(playbook="qm_m5", outcome="no_setup",
                     source="trigger_path"),
        _eval_record(playbook="qm_m5", outcome="no_setup",
                     source="warmup_scan"),
        _eval_record(playbook="qm_m5", outcome="no_setup",
                     source="replay"),
        _eval_record(playbook="qm_m5", outcome="no_setup",
                     source="backfill"),
        _eval_record(playbook="qm_m5", outcome="no_setup",
                     source=None),
    ]
    row = build_ledger(records,
                       registered_names=ALL_ROUTES)["by_route"]["qm_m5"]
    assert row["evaluated"] == 6
    assert row["evaluated_live"] == 2
    assert row["evaluated_analytical"] == 3
    assert row["evaluated_unknown"] == 1
    assert (row["evaluated_live"] + row["evaluated_analytical"]
            + row["evaluated_unknown"]) == row["evaluated"]


def test_warmup_candidate_is_labelled_never_live():
    """A warmup_scan candidate is historical: counted as a
    candidate, never as submitted, never as a live trade — and
    the report says so in words."""
    records = [_eval_record(
        playbook="qm_m5", outcome="candidate_emitted",
        source="warmup_scan",
        decision={"result": "accepted", "reason_code": None,
                  "order_result": "not_attempted",
                  "execution_eligible": False})]
    ledger = build_ledger(records, registered_names=ALL_ROUTES)
    row = ledger["by_route"]["qm_m5"]
    assert row["candidate"] == 1
    assert row["candidates_analytical"] == 1
    assert row["candidates_live"] == 0
    assert row["submitted"] == 0
    assert row["filled"] == 0
    assert ledger["isolation_violations"] == []
    lines = render_lines(ledger)
    text = "\n".join(lines)
    assert "qm_m5" in text
    assert "analytical" in text
    assert "never routed to orders" in text


def test_analytical_candidate_with_order_is_an_isolation_violation():
    """An analytical candidate that reached the broker is an
    execution-isolation breach: counted as submitted (the
    journal says an order exists) AND flagged as a violation —
    the ledger counts what happened and names that it must
    never happen."""
    records = [_eval_record(
        playbook="qm_m5", outcome="candidate_emitted",
        source="warmup_scan",
        decision={"result": "accepted", "reason_code": None,
                  "order_result": "filled",
                  "execution_eligible": False})]
    ledger = build_ledger(records, registered_names=ALL_ROUTES)
    row = ledger["by_route"]["qm_m5"]
    assert row["submitted"] == 1
    assert len(ledger["isolation_violations"]) == 1
    assert ledger["isolation_violations"][0]["playbook"] == "qm_m5"
    assert ledger["reconciles"] is False
    text = "\n".join(render_lines(ledger))
    assert "ISOLATION VIOLATION" in text


# ------------------------------------------------------------ closes

def test_unattributed_close_is_visible_never_counted():
    records = [
        {"type": "open", "alert_id": "MT5-fvg_midline-1",
         "playbook": "fvg_midline", "ticket": 9001,
         "direction": 1, "entry": 2000.0, "stop": 1990.0},
        {"type": "close", "alert_id": "MT5-fvg_midline-1",
         "ticket": 9001, "reason": "target", "r_net": 2.0,
         "pnl_money": 200.0},
        {"type": "close", "alert_id": "MT5-unknown-9",
         "ticket": 9009, "reason": "stop", "r_net": -1.0,
         "pnl_money": -100.0},
    ]
    ledger = build_ledger(records, registered_names=ALL_ROUTES)
    row = ledger["by_route"]["fvg_midline"]
    assert row["closed"] == 1
    assert row["fully_graded"] == 1
    assert row["total_r"] == pytest.approx(2.0)
    assert ledger["unattributed_closes"]["count"] == 1
    assert ledger["unattributed_closes"]["tickets"] == [9009]
    assert ledger["reconciles"] is True


def test_reconcile_trade_record_closes_without_a_close_record():
    """A blind-window broker close writes a `trade` record, not
    a `close` record — it still closes the position, joined by
    ticket to the open record."""
    records = [
        {"type": "open", "alert_id": "MT5-qm_d1-4",
         "playbook": "qm_d1", "ticket": 9010,
         "direction": -1, "entry": 4300.0, "stop": 4310.0},
        {"type": "trade", "trade_id": "9010", "r_multiple": -1.0,
         "direction": -1, "entry": 4300.0, "exit": 4310.0},
    ]
    ledger = build_ledger(records, registered_names=ALL_ROUTES)
    row = ledger["by_route"]["qm_d1"]
    assert row["closed"] == 1
    assert row["fully_graded"] == 1
    assert row["total_r"] == pytest.approx(-1.0)
    assert row["losses"] == 1
    assert ledger["unattributed_closes"]["count"] == 0


def test_close_and_trade_for_the_same_ticket_count_once():
    records = [
        {"type": "open", "alert_id": "MT5-qm_d1-4",
         "playbook": "qm_d1", "ticket": 9010,
         "direction": -1, "entry": 4300.0, "stop": 4310.0},
        {"type": "close", "alert_id": "MT5-qm_d1-4",
         "ticket": 9010, "reason": "stop", "r_net": -1.0,
         "pnl_money": -100.0},
        {"type": "trade", "trade_id": "9010", "r_multiple": -1.0,
         "direction": -1, "entry": 4300.0, "exit": 4310.0},
    ]
    ledger = build_ledger(records, registered_names=ALL_ROUTES)
    row = ledger["by_route"]["qm_d1"]
    assert row["closed"] == 1
    assert row["fully_graded"] == 1
    assert ledger["close_duplicates_suppressed"] == 1


# ------------------------------------------------------------ report

def test_report_renders_the_playbook_row_with_counts(tmp_path):
    runner = _runner(tmp_path, execute_playbooks=("fvg_midline",))
    h1 = _flat_h1()
    ticket = _drive_accepted(runner, h1)
    _close_one_more_h1_bar(runner, h1)
    runner._manage_positions_bar_close({})
    runner._record_close(ticket, 2030.0, "target",
                         {"reconciled_closed": 0})
    report = lifecycle_report(_journal(runner),
                              registered_names=ALL_ROUTES)
    text = "\n".join(report["lines"])
    assert "fvg_midline" in text
    assert "evaluated 1" in text
    assert "candidate 1" in text
    assert "submitted 1" in text
    assert "filled 1" in text
    assert "managed 1" in text
    assert "closed 1" in text
    assert "graded 1" in text
    assert report["ledger"]["reconciles"] is True
    # Routes that never ran are named as never called, not absent.
    assert "never called" in text
    assert "qm_d1" in text


def test_runner_lifecycle_report_line_renders_from_its_journal(tmp_path):
    """The runner method folds its own journal and renders — the
    same block /status shows (mt5_commands wires it under
    Lifecycle, guarded)."""
    runner = _runner(tmp_path, execute_playbooks=("fvg_midline",))
    h1 = _flat_h1()
    _drive_accepted(runner, h1)
    line = runner.lifecycle_report_line()
    assert "fvg_midline" in line
    assert "evaluated 1" in line
    assert "submitted 1" in line
    assert "filled 1" in line
    assert "reconciles: yes" in line
