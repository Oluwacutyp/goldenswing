"""Sizing round5 slice B: tradebook/reporting/book grading/ledger.

Duplicate or forged trades must never double-count, junk
geometry/R/PnL must never grade or render as measured, a
ticket belongs to one scenario, and an entered scenario's
stop/entry cannot be rewritten or regressed by a later sync.
"""
import copy

import pytest

from goldenswing.execution import book_evaluation as be
from goldenswing.execution import book_grading as bg
from goldenswing.execution import judgment_book as jb
from goldenswing.execution import lifecycle_ledger as ll
from goldenswing.execution import reporting as rp
from goldenswing.execution import signal_log as sl
from goldenswing.execution.scenario_book import ScenarioBook, ScenarioBookStateError

NAN, INF, HUGE = float("nan"), float("inf"), 10 ** 400


class _Journal:
    def __init__(self):
        self.rows = []

    def append(self, record):
        self.rows.append(record)
        return record


# ---------------------------------------------------------- signal_log
def test_log_signal_junk_numbers_never_enter_journal():
    j = _Journal()
    rec = sl.log_signal(
        j, signal_id=None, playbook=None, direction=True,
        score=True, decision="accepted", entry=NAN, stop="4290",
        confluence=INF, dxy_corr="x", urgency=HUGE,
        targets=[HUGE, True, "4315", 4315.0], reason=123)
    assert rec["signal_id"] == "?" and rec["playbook"] == "?"
    assert rec["score"] is None and rec["entry"] is None
    assert rec["stop"] is None and rec["confluence"] is None
    assert rec["dxy_corr"] is None and rec["urgency"] is None
    assert rec["targets"] == [4315.0] and rec["reason"] == ""
    for bad in (HUGE, "80", False, NAN, INF):
        out = sl.log_signal(_Journal(), signal_id="a",
                            playbook="pb", direction=1, score=bad,
                            decision="gated")
        assert out["score"] is None
    ok = sl.log_signal(_Journal(), signal_id="a", playbook="pb",
                       direction=1, score=80, decision="accepted",
                       entry=4300, stop=4290.5)
    assert ok["score"] == 80.0 and ok["entry"] == 4300.0


def test_log_signal_caller_mutation_cannot_rewrite_record():
    j = _Journal()
    hierarchy = {"bias": 1}
    factors = [{"name": "x"}]
    sl.log_signal(j, signal_id="a", playbook="pb", direction=1,
                  score=1, decision="gated", hierarchy=hierarchy,
                  factors=factors)
    hierarchy["bias"] = -1
    factors[0]["name"] = "evil"
    assert j.rows[-1]["hierarchy"] == {"bias": 1}
    assert j.rows[-1]["factors"] == [{"name": "x"}]


def test_summarize_signals_total_collision_dup_and_forged():
    rows = [
        {"type": "signal", "signal_id": "1", "playbook": "pb",
         "decision": "total", "bar_ts": "t"},
        {"type": "signal", "signal_id": "2", "playbook": "pb",
         "decision": "accepted", "bar_ts": "t"},
        {"type": "signal", "signal_id": "2", "playbook": "pb",
         "decision": "accepted", "bar_ts": "t"},  # exact re-emit
        {"type": "signal", "signal_id": "3",
         "playbook": "pb\nFORGED", "decision": "accepted_forged"},
    ]
    out = sl.summarize_signals(rows)
    assert out["by_playbook"]["pb"] == {
        "?": 1, "accepted": 1, "total": 2}
    assert "pb\nFORGED" not in out["by_playbook"]
    forged = [v for k, v in out["by_playbook"].items()
              if k != "pb"]
    assert forged == [{"?": 1, "total": 1}]
    assert sl.summarize_signals(123) == {
        "by_playbook": {}, "by_reason": {}, "by_reason_code": {}}
    # Same id, different decision is a real second record.
    out2 = sl.summarize_signals(rows[1:2] + [
        {"type": "signal", "signal_id": "2", "playbook": "pb",
         "decision": "gated", "reason": "x", "bar_ts": "t"}])
    assert out2["by_playbook"]["pb"]["total"] == 2


# ---------------------------------------------------------- lifecycle
def test_ledger_identityless_exact_replay_counts_once():
    opened = {"type": "open", "playbook": "pb", "entry": 4300}
    closed = {"type": "close", "r_net": 2.0, "reason": "tp"}
    led = ll.build_ledger(
        [dict(opened), dict(opened), dict(closed), dict(closed)],
        registered_names=["pb"])
    assert led["totals"]["filled"] == 1
    assert led["unattributed_closes"]["count"] == 1
    # Distinct identityless opens are still distinct fills.
    led2 = ll.build_ledger(
        [dict(opened), {**opened, "entry": 4301}],
        registered_names=["pb"])
    assert led2["totals"]["filled"] == 2


def test_ledger_huge_and_unicode_trade_id_no_crash_no_alias():
    led = ll.build_ledger([
        {"type": "open", "playbook": "pb", "alert_id": "a",
         "ticket": 123},
        {"type": "trade", "trade_id": "9" * 5000,
         "r_multiple": 5.0},
        {"type": "trade", "trade_id": "١٢٣", "r_multiple": 5.0},
    ], registered_names=["pb"])
    # Neither junk id closes pb's ticket-123 trade.
    assert led["totals"]["closed"] == 0
    assert led["unattributed_closes"]["count"] == 2


def test_ledger_management_attributed_to_open_not_forged_name():
    verdict = {"type": "management_verdict", "playbook": "evil",
               "ticket": 7, "stall": True}
    led = ll.build_ledger([
        {"type": "open", "playbook": "pb", "alert_id": "a",
         "ticket": 7},
        dict(verdict), dict(verdict),  # exact replay
    ], registered_names=["pb"])
    assert "evil" not in led["by_route"]
    assert led["by_route"]["pb"]["managed"] == 1
    assert led["by_route"]["pb"]["management_verdicts"] == 1


def test_ledger_render_impossible_and_junk_never_crashes():
    lines = ll.render_lines({
        "totals": {"evaluated": 1, "evaluated_live": 5,
                   "evaluated_analytical": 5, "closed": 2,
                   "fully_graded": 9, "total_r": 5},
        "by_route": {"pb\nFORGED": {"evaluated": HUGE,
                                    "total_r": HUGE}},
        "isolation_violations": [{}],
        "unattributed_closes": {"count": 1,
                                "tickets": ["x\nFORGED"] * 50},
    })
    text = "\n".join(lines)
    assert "-9 unknown" not in text
    assert "9 graded" not in text
    assert "inconsistent" in text
    assert "\nFORGED" not in text
    assert len(text) < 3000


# ---------------------------------------------------------- reporting
def test_reporting_stats_aliased_and_exact_dup_count_once():
    # Real ISO stamps: a present-but-junk closed_ts is a
    # fabrication artifact excluded from stats (jrnl7b).
    row = {"alert_id": "a", "ticket": 1,
           "closed_ts": "2026-12-12T02:00:00+00:00",
           "opened_ts": "2026-12-12T01:00:00+00:00",
           "r_net": 2.0, "pnl_money": 20.0}
    stats = rp._stats([row, row, dict(row)])
    assert stats["trades"] == 1
    assert stats["total_r"] == 2.0 and stats["total_pnl"] == 20.0
    other = {**row, "alert_id": "b", "ticket": 2}
    assert rp._stats([row, other])["trades"] == 2


def test_reporting_render_impossible_summary_named_not_printed():
    text = rp.render_report_markdown({
        "per_playbook": {"pb": {
            "trades": 2, "win_rate": 50, "total_r": 10.0,
            "avg_r": 999.0, "pf": 2.0, "total_pnl": 5.0}},
        "book": {"trades": 1, "win_rate": 100, "total_r": -5.0,
                 "avg_r": -5.0, "pf": 0.0, "total_pnl": -5.0},
        "open_count": 0}, [])
    assert "+999.00" not in text       # avg != total / trades
    assert "inconsistent" in text      # book != sum of playbooks
    assert "**-5.00**" not in text     # forged book row withheld


def test_reporting_render_pf_winrate_contradiction_is_na():
    text = rp.render_report_markdown({
        "per_playbook": {"pb": {
            "trades": 4, "win_rate": 100, "total_r": 4.0,
            "avg_r": 1.0, "pf": 0.5, "total_pnl": 4.0}},
        "book": {"trades": 4, "win_rate": 100, "total_r": 4.0,
                 "avg_r": 1.0, "pf": float("inf"),
                 "total_pnl": 4.0},
        "open_count": 0}, [])
    pb_line = next(ln for ln in text.splitlines()
                   if ln.startswith("| pb"))
    assert "0.50" not in pb_line and "n/a" in pb_line


# ---------------------------------------------------------- grading
def _scen(**kw):
    base = {"scenario_id": "s1", "family": "f", "direction": 1,
            "close_reason": "filled",
            "geometry": {"entry": 4300.0, "stop": 4290.0,
                         "targets": [4315.0]},
            "clocks": {"formation_tf": "H1", "trigger_tf": "M5"},
            "formed_situation_id": "sit1",
            "closed_ts": "2026-01-02T01:00:00Z"}
    base.update(kw)
    return base


def _snap(ts):
    return {"type": "situation", "kind": "situation_snapshot",
            "situation_id": "sit1", "ts": ts,
            "situation": {"per_tf": {"H1": {
                "bias": 1, "structure_phase": "up"}},
                "relationships": []}}


def test_grading_subtick_geometry_excluded():
    for geometry in (
            {"entry": 4300.0, "stop": 4300.0 - 1e-9,
             "targets": [4315.0]},
            {"entry": 4300.0, "stop": 4290.0,
             "targets": [4300.0 + 1e-9]}):
        state = bg.new_state()
        bg.cycle(state=state, records=[],
                 closed_scenarios=[_scen(geometry=geometry)])
        totals = bg.snapshot(state)["totals"]
        assert totals["graded"] == 0
        assert totals["degenerate_excluded"] == 1
    # Legit tight geometry still grades.
    state = bg.new_state()
    bg.cycle(state=state, records=[], closed_scenarios=[_scen(
        geometry={"entry": 4300.0, "stop": 4299.5,
                  "targets": [4300.75]})])
    assert bg.snapshot(state)["totals"]["graded"] == 1


def test_grading_lookahead_join_uses_instants_not_strings():
    # 05:00+05:00 == 00:00Z, before the 01:00Z close: paired.
    state = bg.new_state()
    bg.cycle(state=state,
             records=[_snap("2026-01-02T05:00:00+05:00")],
             closed_scenarios=[_scen()])
    snap = bg.snapshot(state)
    assert snap["totals"]["unpaired"] == 0 and snap["cells"]
    # 23:00-05:00 == 04:00Z next day, AFTER the close: lookahead,
    # although the string sorts before it.
    state = bg.new_state()
    bg.cycle(state=state,
             records=[_snap("2026-01-01T23:00:00-05:00")],
             closed_scenarios=[_scen()])
    snap = bg.snapshot(state)
    assert snap["totals"]["unpaired"] == 1 and not snap["cells"]


def test_grading_snapshot_forged_totals_withheld():
    snap = bg.snapshot({
        "totals": {"closed_seen": 1, "graded": 999,
                   "degenerate_excluded": 0, "unpaired": 0,
                   "cell_unknown": 0},
        "families": {}, "cells": {}})
    assert snap["totals"]["graded"] is None
    ok = bg.snapshot({
        "totals": {"closed_seen": 3, "graded": 2,
                   "degenerate_excluded": 1, "unpaired": 1,
                   "cell_unknown": 0},
        "families": {}, "cells": {}})
    assert ok["totals"]["graded"] == 2


# ---------------------------------------------------------- evaluation
def test_pooled_impossible_counts_never_ready():
    read = be._pooled_read({
        "evaluated": 1, "take_r": [1.0] * 25, "take_hits": 999,
        "abstain_r": [-1.0] * 25, "abstain_hits": 0}, family="x")
    assert read["verdict"] != be._eval.VERDICT_READY
    assert "inconsistent" in read["verdict_reason"]
    ok = be._pooled_read({
        "evaluated": 50, "take_r": [1.0] * 25, "take_hits": 25,
        "abstain_r": [-1.0] * 25, "abstain_hits": 0}, family="x")
    assert ok["verdict"] == be._eval.VERDICT_READY


def test_pooled_aliased_r_list_counted_once():
    shared = [1.0] * 25
    slot = be._pooled_slot({
        "a": {"evaluated": 25, "take_r": shared, "take_hits": 25},
        "b": {"evaluated": 25, "take_r": shared, "take_hits": 25}})
    assert len(slot["take_r"]) == 25
    assert slot["take_hits"] == 25


def test_evaluation_render_bounds_and_label():
    lines = be.render_lines({"last_comparison": {"groups": [{
        "label": "g\nFORGED",
        "pooled": {"verdict": "ready", "evaluated": 1,
                   "take": {"paired": 999, "median_r": 1e308,
                            "hit_rate": 5},
                   "abstain": {"paired": 0, "median_r": None,
                               "hit_rate": None}},
        "route_verdicts": {}, "routes": {}}]}})
    text = "\n".join(lines)
    assert "\nFORGED" not in text
    assert "500%" not in text and len(text) < 2000
    assert "ready (measured)" not in text


# ---------------------------------------------------------- scenario book
def _propose(book, sid, direction=1):
    return book.propose_scenario(
        sid, ts="T0", family="f", route="r", direction=direction,
        horizon="h", clocks={},
        geometry={"entry": 4300.0,
                  "stop": 4290.0 if direction > 0 else 4310.0,
                  "targets": [4315.0 if direction > 0 else 4285.0]},
        invalidation_terms=["x"])


def test_scenario_ticket_alias_refused():
    book = ScenarioBook()
    _propose(book, "S1")
    _propose(book, "S2", direction=-1)
    assert book.note_position("S1", 7, ts="T1")
    assert book.note_position("S2", 7, ts="T2") == []
    assert book.get("S2")["state"] != "entered"
    assert book.scenario_for_ticket(7)["scenario_id"] == "S1"
    # A different ticket on the entered scenario is a swap: refused.
    assert book.note_position("S1", 99, ts="T3") == []
    assert book.get("S1")["ticket"] == 7


def test_scenario_entered_stop_entry_and_state_cannot_regress():
    book = ScenarioBook()
    _propose(book, "S1")
    book.note_position("S1", 7, ts="T1")
    book.sync_scenario("S1", ts="T2", geometry_patch={
        "stop": 4000.0, "entry": 4200.0})
    geo = book.get("S1")["geometry"]
    assert geo["stop"] == 4290.0 and geo["entry"] == 4300.0
    assert book.sync_scenario(
        "S1", ts="T3", to_state="triggered") == []
    assert book.get("S1")["state"] == "entered"
    # Pre-entry refinement still works.
    book2 = ScenarioBook()
    _propose(book2, "S1")
    book2.sync_scenario("S1", ts="T1",
                        geometry_patch={"stop": 4280.0})
    assert book2.get("S1")["geometry"]["stop"] == 4280.0


def test_scenario_restore_duplicate_ticket_rejected():
    book = ScenarioBook()
    _propose(book, "S1")
    _propose(book, "S2", direction=-1)
    book.note_position("S1", 7, ts="T1")
    state = book.snapshot()
    forged = copy.deepcopy(state)
    forged["scenarios"]["S2"]["ticket"] = 7
    forged["scenarios"]["S2"]["state"] = "entered"
    with pytest.raises(ScenarioBookStateError):
        ScenarioBook().restore(forged)
    ScenarioBook().restore(copy.deepcopy(state))  # legit restores


def test_scenario_assessment_impossible_numbers_sanitized():
    book = ScenarioBook()
    _propose(book, "S1")
    records = book.cycle(ts="T1", assessment={
        "scenarios": [{"name": "bullish", "p": HUGE},
                      {"name": "bearish", "p": 0.2}],
        "winner": "bullish", "winner_p": 5, "margin": 99,
        "direction": "1"})
    scores = next(r for r in records
                  if r["type"] == "scenario_scores")
    assert scores["assessment"]["winner_p"] is None
    assert scores["assessment"]["margin"] is None
    assert scores["assessment"]["direction"] is None
    assert scores["assessment"]["probabilities"] == {
        "bearish": 0.2}


# ---------------------------------------------------------- judgment
def test_coverage_same_cycle_refeed_does_not_fire_gap():
    tracker = jb.CoverageTracker()
    situation = {"per_tf": {"H1": {
        "readiness": "ready", "bias": 1,
        "structure_phase": "up\nFORGED"}}, "relationships": []}
    cfg = jb.BookJudgmentConfig()
    for _ in range(5):
        records, strongest = tracker.observe(
            situation, [], ts="T1", situation_id="sit1", cfg=cfg)
    assert records == [] and strongest is None
    # Distinct cycles still fire once at the window, label clean.
    fired = []
    for i in range(2, 6):
        records, strongest = tracker.observe(
            {"per_tf": {"H1": {"readiness": "ready", "bias": 1,
                               "structure_phase": "up"}},
             "relationships": []},
            [], ts=f"T{i}", situation_id=f"sit{i}", cfg=cfg)
        fired += records
    assert len(fired) == 1
    assert "\n" not in fired[0]["label"]


# ---------------------------------------------------------- composed
def test_composed_journal_book_report_totals_honest(tmp_path):
    from goldenswing.execution.learning import TradeJournal
    journal = TradeJournal(tmp_path / "j.jsonl")
    journal.append({"type": "open", "alert_id": "a1",
                    "playbook": "pb", "direction": 1,
                    "entry": 4300.0, "stop": 4290.0, "ticket": 7,
                    "ts": "2026-01-02T00:00:00Z"})
    close = {"type": "close", "alert_id": "a1", "ticket": 7,
             "exit": 4320.0, "r_net": 2.0, "pnl_money": 20.0,
             "reason": "tp", "ts": "2026-01-02T01:00:00Z"}
    journal.append(dict(close))
    journal.append(dict(close))  # duplicate close re-emit
    journal.append({"type": "close", "alert_id": "forged",
                    "r_net": NAN, "pnl_money": "999",
                    "reason": "tp",
                    "ts": "2026-01-02T02:00:00Z"})
    trades = rp.iter_paper_trades(journal)
    stats = rp.paper_book_stats(journal)
    # The forged close grades as its own unknown-R trade (its
    # record exists) but mints no R/PnL; the duplicate is once.
    assert stats["book"]["trades"] == len(trades) == 2
    assert stats["book"]["total_r"] == 2.0
    assert stats["book"]["total_pnl"] == 20.0
    assert stats["book"]["r_unknown"] == 1
    text = rp.render_report_markdown(stats, [], trades)
    assert "inconsistent" not in text
    assert "+2.00" in text and "999" not in text
    # Book side: one ticket, one entered scenario, one close.
    book = ScenarioBook()
    _propose(book, "S1")
    _propose(book, "S2", direction=-1)
    book.note_position("S1", 7, ts="T1")
    book.note_position("S2", 7, ts="T1")
    records = book.cycle(ts="T2", open_tickets=[])
    closes = [r for r in records
              if r.get("to_state") == "closed"]
    assert len(closes) == 1
    ledger = ll.build_ledger(journal.records(),
                             registered_names=["pb"])
    assert ledger["totals"]["filled"] == 1
    assert ledger["totals"]["closed"] == 1
    assert ledger["totals"]["total_r"] == 2.0
