"""Survey 4.3-remainder: the QM native routes' upstream refusal.

Lane 23 removed the fail-closed refusals at the shared order
boundary (_place_live_order): a candidate stamped
execution-ineligible now proceeds, the stamp journaled as
evidence only.  But the QM native routes still refused
ineligible candidates UPSTREAM — a warmup / expired /
unageable QM touch never reached the executor at all, so the
boundary fix never bit for QM-routed candidates.  This lane
lets them flow:

- the route's record becomes a routing annotation (outcome
  "stamp_proceeding", decision result "proceeding",
  order_result "attempted") — NOT a candidate record, so the
  census counts the candidate once, on the executor's
  terminal record;
- the executor stamps the verdict honestly onto the signal
  (execution_eligible + ineligible_reason_code from the
  provenance), so the boundary's evidence note fires with
  the real code;
- a stamped candidate is consumed on a friction refusal
  instead of held for re-evaluation (RULING 6's setup-alive
  rule is for LIVE setups; a stamped candidate's window has
  closed — it gets one executor pass).

The downstream path handles every stamp class without a
crash and without guessing an age: entry/stop are pattern
levels, data freshness is frame freshness, and the hard
checks (geometry, hard lines, solvency, judgment, friction,
RiskGuards, margin, close rule) still decide.  No class
stays stopped.
"""
from __future__ import annotations

import json

from test_funnel_m5 import _evals, _fresh_tick, _m5_fixture, _qm_runner
from test_phase2_fixes import _candidate_records, _history_frame, _wire
from test_qm_d1 import BEARISH
from test_qm_d1 import _df as _qm_df

from goldenswing.execution.assessment_render import render_assessment
from goldenswing.execution.funnel import summarize_evaluations


def _stamp_records(runner, playbook="qm_m5"):
    return [r for r in _evals(runner, playbook)
            if r.get("outcome") == "stamp_proceeding"]


def _journal_text(tmp_path):
    return (tmp_path / "mt5_journal.jsonl").read_text()


def test_warmup_scan_fresh_touch_proceeds_to_order(tmp_path):
    """A warmup-discovered touch on the frame's last bar — the
    shape test_warmup_scan_fresh_touch_proceeds_to_order
    covers in test_phase2_fixes.py — now proceeds: the order
    places, the route record is a stamp annotation, and the
    boundary's evidence note names the stamp."""
    runner = _wire(_qm_runner(tmp_path), _m5_fixture())
    runner._run_qm_m5(_m5_fixture(), {}, source="warmup_scan")
    assert len(runner.executor.orders) == 1
    stamps = _stamp_records(runner)
    assert len(stamps) == 1
    rec = stamps[0]
    assert rec["decision"]["result"] == "proceeding"
    assert rec["decision"]["reason_code"] == "path.warmup_ineligible"
    assert rec["decision"]["execution_eligible"] is False
    assert rec["decision"]["order_result"] == "attempted"
    assert rec["evaluation_source"] == "warmup_scan"
    # The census counts the candidate ONCE, on the executor's
    # terminal record — never on the stamp annotation.
    cand = _candidate_records(runner)
    assert len(cand) == 1
    assert cand[0]["decision"]["result"] == "accepted"
    assert cand[0]["decision"]["order_result"] in (
        "filled", "placed_pending")
    text = _journal_text(tmp_path)
    assert "order proceeding qm_m5 despite execution-ineligible " \
        "stamp (path.warmup_ineligible)" in text


def test_expired_history_touches_proceed_to_order(tmp_path):
    """The burst shape: two historical touches through a
    live-close run — expired by the 1-bar window — now proceed
    to the executor, where the real checks decide.  They do not
    decide alike: the 110-bar-old touch is refused by judgment
    (the structure on the current frame reads LONG and the
    candidate is SHORT — it fights the measured direction),
    while the 19-bar-old touch passes and places.  Both reach
    the executor; neither is stopped at the route."""
    runner = _wire(_qm_runner(tmp_path), _history_frame())
    out = runner._run_qm_m5(_history_frame(), {})
    assert len(out) == 2
    assert len(runner.executor.orders) == 1
    stamps = _stamp_records(runner)
    assert len(stamps) == 2
    for rec in stamps:
        assert rec["decision"]["result"] == "proceeding"
        assert rec["decision"]["reason_code"] == "gate.data"
        assert rec["decision"]["execution_eligible"] is False
        assert rec["decision"]["order_result"] == "attempted"
    cand = _candidate_records(runner)
    assert len(cand) == 2
    by_result = {r["decision"]["result"]: r for r in cand}
    assert by_result["refused"]["decision"]["reason_code"] == \
        "judgment.abstain"
    assert by_result["accepted"]["decision"]["order_result"] in (
        "filled", "placed_pending")
    text = _journal_text(tmp_path)
    assert text.count(
        "order proceeding qm_m5 despite execution-ineligible "
        "stamp (gate.data)") == 1


def test_stamped_candidate_consumed_on_friction(tmp_path):
    """RULING 6's setup-alive rule is for LIVE setups.  A
    stamped candidate that hits the order path's friction gate
    is consumed (seen-marked, cursor advanced) — it does NOT
    re-evaluate on the next close forever: its window has
    closed, so it gets one executor pass.  The live-close
    control proves the contrast: the same touch, eligible,
    IS held alive and re-evaluated."""
    m5 = _m5_fixture()
    # Wide spread: the order path's friction gate refuses
    # (spread / stop_dist >> 0.10 for this pattern).
    wide = _fresh_tick(m5, spread=2.0)
    # NOTE: the two runners need separate journal dirs — the
    # seen-instance sidecar and the journal file live beside
    # each other, and the control must not inherit the
    # stamped half's consumed instance.
    runner = _wire(_qm_runner(tmp_path / "stamped"), m5)
    runner._last_tick = wide
    runner._run_qm_m5(m5, {}, source="warmup_scan")
    assert runner.executor.orders == []
    assert len(_stamp_records(runner)) == 1
    # Consumed: a second scan finds nothing new to evaluate.
    runner._run_qm_m5(m5, {}, source="warmup_scan")
    assert len(_stamp_records(runner)) == 1
    assert len(_candidate_records(runner)) == 1
    # Control: the same touch, discovered on a live close, is
    # held alive by RULING 6 and re-evaluated on the next scan.
    runner2 = _wire(_qm_runner(tmp_path / "control"), m5)
    runner2._last_tick = wide
    runner2._run_qm_m5(m5, {})
    assert runner2.executor.orders == []
    assert len(_candidate_records(runner2)) == 1
    runner2._run_qm_m5(m5, {})
    assert len(_candidate_records(runner2)) == 2


def test_census_counts_stamped_candidate_once_as_ordered(tmp_path):
    """The stamp annotation is not a candidate record: the
    census reconciles candidates == ordered + refused +
    ineligible + no_order + unresolved + shelf with the
    stamped candidate in 'ordered', not 'ineligible'."""
    runner = _wire(_qm_runner(tmp_path), _m5_fixture())
    runner._run_qm_m5(_m5_fixture(), {}, source="warmup_scan")
    records = [json.loads(line) for line in
               _journal_text(tmp_path).splitlines() if line.strip()]
    summ = summarize_evaluations(records)
    slot = summ["by_playbook"]["qm_m5"]
    assert slot["candidates"] == 1
    assert slot["terminal"]["ordered"] == 1
    assert slot["terminal"]["ineligible"] == 0
    assert slot["terminal"]["unresolved"] == 0


def test_d1_warmup_touch_reaches_executor(tmp_path):
    """The D1 route's upstream refusal, same shape: a
    warmup-discovered D1 touch reaches the executor — the
    route record is a stamp annotation and the executor's
    terminal record is the candidate's one census record."""
    runner = _wire(_qm_runner(tmp_path), _m5_fixture())
    df = _qm_df(BEARISH).iloc[:32]
    runner._last_tick = _fresh_tick(_m5_fixture())
    runner._run_qm_d1(df, {}, source="warmup_scan")
    stamps = _stamp_records(runner, playbook="qm_d1")
    assert len(stamps) == 1
    assert stamps[0]["decision"]["result"] == "proceeding"
    assert stamps[0]["decision"]["reason_code"] == \
        "path.warmup_ineligible"
    assert stamps[0]["decision"]["order_result"] == "attempted"
    cand = _candidate_records(runner, playbook="qm_d1")
    assert len(cand) == 1
    assert "NOT routed" not in _journal_text(tmp_path)


def test_stamp_record_render_does_not_claim_never_routed(tmp_path):
    """Survey 4.3-remainder companion: _emit_eval renders the
    assessment_text onto the journal line itself, so the stamp
    record's own render must not print the blanket "never
    routed to orders" banner — its candidate proceeded.  The
    record is still not a live decision (the live decision is
    the executor's terminal record), so the banner stays, with
    the routing clause corrected."""
    runner = _wire(_qm_runner(tmp_path), _m5_fixture())
    runner._run_qm_m5(_m5_fixture(), {}, source="warmup_scan")
    stamps = _stamp_records(runner)
    assert len(stamps) == 1
    text = stamps[0].get("assessment_text") or \
        render_assessment(stamps[0])
    assert "NOT A LIVE DECISION" in text
    assert "never routed to orders" not in text
    assert "proceeded to the order path" in text
