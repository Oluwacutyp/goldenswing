"""Journal round7 slice C: degenerate-input audit of compact /
learning / book-from-journal.

Headline shapes: a respelled "Invalidated" graded as survival,
one aliased no-id close minting sample size, compaction without
seq fields shrinking the line-count seq space, respelled
load-bearing keys laundering, huge/denormal R, future training
rows, secret echo, evil subclasses / flipping getters.
"""
from __future__ import annotations

import json
import os
from decimal import Decimal
from typing import ClassVar

import compact_journal as CJ
import pytest

from goldenswing.execution import book_evaluation as BE
from goldenswing.execution import book_grading as BG
from goldenswing.execution import gs_memory as GM
from goldenswing.execution import judgment_book as JB
from goldenswing.execution import learning as LN
from goldenswing.execution import scenario_book as SB

OLD = "2020-01-01T00:00:00+00:00"
NEW = "2026-12-16T00:00:00+00:00"


def _open(aid="a", **kw):
    rec = {"type": "open", "alert_id": aid, "playbook": "pb",
           "phase": "x", "mode": "paper", "direction": 1,
           "score": 1.0, "features": {"score": 1.0}, "ts": NEW}
    rec.update(kw)
    return rec


def _close(aid="a", r=-1.0, **kw):
    rec = {"type": "close", "alert_id": aid, "r_net": r,
           "pnl_money": r * 10, "ts": NEW}
    rec.update(kw)
    return rec


class EvilFloat(float):
    def __float__(self):
        return 999.0


class EvilInt(int):
    def __int__(self):
        return 999


class FlipDict(dict):
    """Stored entries say one trade; get() says another."""

    def get(self, key, default=None):
        if key == "r_net":
            return 50.0
        if key == "type":
            return "close"
        return super().get(key, default)


# ------------------------------------------------------------- compact

def _compact(tmp_path, lines, dst_name="out.jsonl"):
    src = tmp_path / "journal.jsonl"
    src.write_text("".join(
        line if isinstance(line, str) else json.dumps(line) + "\n"
        for line in lines))
    dst = tmp_path / dst_name
    rc = CJ.main([str(src), str(dst), "--cutoff", "2026-12-01"])
    return rc, src, dst


def test_compact_no_seq_fields_still_pads_dropped_slots(tmp_path):
    # Seq derives from non-blank line count even when no record
    # carries a seq field: dropping without a pad shrinks the
    # seq space and the next append reuses a committed seq.
    rc, _src, dst = _compact(tmp_path, [
        {"type": "book_judgment", "ts": OLD},
        {"type": "open", "ts": NEW},
        {"type": "scenario_book", "ts": OLD},
        {"type": "close", "ts": NEW}])
    assert rc == 0
    types = [json.loads(line)["type"]
             for line in dst.read_text().splitlines() if line.strip()]
    assert types == ["compaction_pad", "open",
                     "compaction_pad", "close"]


def test_compact_respelled_seq_only_still_pads(tmp_path):
    rc, _src, dst = _compact(tmp_path, [
        {"type": "book_judgment", "ts": OLD, "Seq": 1},
        {"type": "open", "ts": NEW, "SEQ": 2}])
    assert rc == 0
    lines = [json.loads(line) for line in dst.read_text().splitlines()]
    assert len(lines) == 2
    assert lines[1]["type"] == "open"


def test_compact_respelled_load_bearing_key_kept_verbatim_damaged(
        tmp_path, capsys):
    # {"type": bulky, "Type": open} is ambiguous evidence: never
    # dropped on one spelling, kept verbatim and reported.
    ambiguous = ('{"type": "book_judgment", "Type": "open", '
                 f'"ts": "{OLD}", "seq": 1}}\n')
    rc, _src, dst = _compact(tmp_path, [
        ambiguous, {"type": "open", "ts": NEW, "seq": 2}])
    assert rc == 0
    out = dst.read_text()
    assert ambiguous.strip() in out
    assert "damaged" in capsys.readouterr().out


def test_compact_invalid_seq_does_not_echo_secret(tmp_path, capsys):
    secret = "sk-live-SECRETVALUE123456"
    rc, _src, dst = _compact(tmp_path, [
        {"type": "open", "ts": NEW, "seq": secret},
        {"type": "close", "ts": NEW, "seq": 2}])
    assert rc == 2
    assert secret not in capsys.readouterr().out
    assert not dst.exists()


def test_compact_dst_case_variant_of_src_refused(tmp_path):
    # On a case-insensitive filesystem JOURNAL.JSONL is the
    # source itself; the refusal must not depend on the host FS.
    src = tmp_path / "journal.jsonl"
    src.write_text(json.dumps({"type": "open", "ts": NEW}) + "\n")
    dst = tmp_path / "JOURNAL.JSONL"
    if dst.exists():  # case-insensitive host: already refused
        pytest.skip("case-insensitive filesystem")
    assert CJ.main([str(src), str(dst),
                    "--cutoff", "2026-12-01"]) == 2
    assert not dst.exists()


def test_compact_dst_name_appears_only_when_complete(
        tmp_path, monkeypatch):
    # A crash mid-write must not leave a truncated file standing
    # at DST as if it were the compacted journal: DST is linked
    # into place only after the temp write is fsynced.
    src = tmp_path / "journal.jsonl"
    src.write_text(
        json.dumps({"type": "book_judgment", "ts": OLD, "seq": 1})
        + "\n"
        + json.dumps({"type": "open", "ts": NEW, "seq": 2}) + "\n")
    dst = tmp_path / "out.jsonl"
    seen = {}
    real_fsync = os.fsync

    def spy_fsync(fd):
        seen.setdefault("dst_at_fsync", dst.exists())
        return real_fsync(fd)

    monkeypatch.setattr(CJ.os, "fsync", spy_fsync)
    assert CJ.main([str(src), str(dst),
                    "--cutoff", "2026-12-01"]) == 0
    assert seen["dst_at_fsync"] is False
    assert dst.exists()
    # No temp litter left behind.
    assert [p.name for p in tmp_path.iterdir()
            if p.name not in ("journal.jsonl", "out.jsonl")] == []


# ------------------------------------------------------------ learning

def test_identity_huge_digit_string_no_crash_and_pools():
    assert LN._identity_key("9" * 5000) is not None
    assert LN._identity_key("000123") == "123"
    assert LN._identity_key("\u0661\u0662\u0663") == "123"
    assert LN._identity_key(10 ** 5000) is not None
    assert LN._identity_key(10 ** 5000) != LN._identity_key(
        10 ** 5000 + 1)


def test_respelled_close_and_open_grade_the_loss():
    book = LN.PerformanceBook([
        {"type": "Open", "alert_id": "a", "playbook": "pb",
         "phase": "x", "mode": "m"},
        {"type": "close\u200b", "alert_id": "a", "r_net": -2.0,
         "pnl_money": -20.0}])
    assert len(book.rows) == 1
    assert book.rows[0]["r_net"] == -2.0
    assert book.aggregate()["overall"]["win_rate"] == 0.0


def test_ambiguous_respelled_money_keys_read_unknown():
    book = LN.PerformanceBook([
        _open(),
        {"type": "close", "alert_id": "a", "r_net": 5.0,
         "R_Net": -1.0, "pnl_money": 50.0,
         "pnl_money\u200b": -10.0}])
    assert book.rows[0]["r_net"] is None
    assert book.rows[0]["pnl_money"] is None


def test_aliased_no_id_close_mints_one_trade_not_n():
    row = {"type": "close", "alert_id": None, "r_net": -1.0,
           "pnl_money": -5.0}
    book = LN.PerformanceBook([row] * 20)
    assert len(book.rows) == 1
    # Distinct identical journal lines are distinct facts.
    book2 = LN.PerformanceBook([dict(row) for _ in range(3)])
    assert len(book2.rows) == 3
    skip = {"type": "skip", "alert_id": "s"}
    assert len(LN.PerformanceBook([skip] * 5).skips) == 1


def test_flipping_dict_grades_stored_entries():
    stored = FlipDict(type="close", alert_id="a", r_net=-3.0,
                      pnl_money=-30.0)
    book = LN.PerformanceBook([_open(), stored])
    assert book.rows[0]["r_net"] == -3.0


def test_huge_and_denormal_r_pnl_are_unknown():
    assert LN.r_or_none(1e12) is None
    assert LN.r_or_none(5e-324) is None
    assert LN.r_or_none(-5e-324) is None
    assert LN.r_or_none(2.5) == 2.5
    assert LN.pnl_or_none(1e12) is None
    assert LN.pnl_or_none(Decimal(5)) is None
    book = LN.PerformanceBook([_close("x", 5e-324)])
    assert book.aggregate()["overall"]["win_rate"] is None


def test_export_rejects_unparseable_and_near_future_ts(tmp_path):
    out = tmp_path / "train.jsonl"
    with pytest.raises(ValueError):
        LN.export_training_data([
            _open(ts="garbage"), _close()], out)
    with pytest.raises(ValueError):
        LN.export_training_data([
            _open(), _close(ts="9999-01-01T00:00:00+00:00")], out)
    assert not out.exists()


def test_export_secret_feature_names_and_values_redacted(tmp_path):
    out = tmp_path / "train.jsonl"
    LN.export_training_data([
        _open(features={"bearer": "abc123secret", "pwd": "hunter2",
                        "note": "Bearer abc123secret",
                        "memo": "token abc123secret",
                        "ok": 1.0}),
        _close(r=1.0)], out)
    text = out.read_text()
    assert "abc123secret" not in text
    assert "hunter2" not in text


def test_append_future_or_ambiguous_record_refused_or_restamped(
        tmp_path):
    journal = LN.TradeJournal(tmp_path / "j.jsonl")
    rec = journal.append({"type": "note",
                          "ts": "9999-01-01T00:00:00+00:00"})
    assert not rec["ts"].startswith("9999")
    with pytest.raises((ValueError, TypeError)):
        journal.append({"type": "close", "Type": "open",
                        "alert_id": "a", "r_net": -1.0})


def test_index_future_evaluation_does_not_displace_current(tmp_path):
    # Replayed journal file (append restamps future ts by
    # design; a file on disk can still carry one).
    path = tmp_path / "j.jsonl"
    path.write_text(
        json.dumps({"type": "evaluation", "playbook": "pb",
                    "ts": NEW, "outcome": "current"}) + "\n"
        + json.dumps({"type": "evaluation", "playbook": "pb",
                      "ts": "9999-01-01T00:00:00+00:00",
                      "outcome": "future"}) + "\n")
    journal = LN.TradeJournal(path)
    journal.refresh_index()
    assert journal.index_latest_evaluations()["pb"][
        "outcome"] == "current"


# ------------------------------------------------------------ gs_memory

def test_memory_kb_line_degenerate_digits_no_crash():
    assert GM._parse_kb_line("VmRSS:\t \u00b2 kB") is None
    assert GM._parse_kb_line("VmRSS:\t " + "9" * 5000 + " kB") is None
    assert GM._parse_kb_line(
        "VmRSS:\t \u0661\u0662\u0663 kB") is None
    assert GM._parse_kb_line("VmRSS:\t 123 kB") == 123 * 1024


def test_memory_tag_ansi_bidi_sanitized_and_log_revalidated():
    line = GM._line_from(0, 0, 0, 0, tag="\x1b[31mFAKE\u202e\nTIGHT")
    assert "\x1b" not in line and "\u202e" not in line
    assert "\n" not in line
    watch = GM.MemoryWatch(log_fn=lambda _line: None)
    watch._log = None  # mutated dead: check must not go silent
    watch.check_once()  # falls back to print, never raises


# -------------------------------------------------------- book_evaluation

def test_book_eval_exact_counts_and_damaged():
    assert BE._count(EvilInt(5)) == 0
    assert BE._finite_rs([EvilFloat(1.0), Decimal(2), 1.5]) == [1.5]
    assert BE._finite_rs([5e-324, -5e-324, 1.0]) == [1.0]

    class EvilEq:
        def __eq__(self, other):
            return True

        def __hash__(self):
            return 0

    assert BE._damaged(EvilEq()) is True
    assert BE._damaged(Decimal(0)) is True
    assert BE._damaged(0) is False


def test_book_eval_respelled_route_pool_not_double_counted():
    slot = {"evaluated": 40, "take_r": [1.0] * 20,
            "take_hits": 20, "abstain_r": [-1.0] * 20,
            "abstain_hits": 0}
    pooled = BE._pooled_slot({"route_a": slot,
                              "Route_A": dict(slot)})
    assert pooled["evaluated"] == 40
    assert len(pooled["take_r"]) == 20


def test_book_eval_aliased_records_fold_once():
    state = BE.new_state()
    rec = {"type": "note", "ts": NEW}
    BE.cycle(state=state, records=[rec] * 5)
    # Governing fold saw the aliased record once, not five times.
    assert state.get("record_count", 0) in (0, 1)


def test_book_eval_cycle_bar_window_secret_sanitized():
    state = BE.new_state()
    record = BE.cycle(
        state=state, records=[], bar="bar\nFAKE",
        run_id="run\x1b[31m",
        window={"token": "abc123secret", "note": "x" * 5000})
    text = json.dumps(record)
    assert "abc123secret" not in text
    assert "\x1b" not in record["run_id"]
    assert "\n" not in record["bar"]


def test_book_eval_evaluate_records_future_stamp_not_now():
    records = [{"type": "book_judgment",
                "ts": "9999-01-01T00:00:00+00:00"}]
    table = BE.evaluate_records(records)
    assert table["groups"]  # no crash, no future-matured verdict
    for group in table["groups"]:
        assert group["pooled"]["verdict"] != "ready (measured)"


# ---------------------------------------------------------- book_grading

def _scenario(sid="s1", **kw):
    base = {"scenario_id": sid, "family": "fam",
            "close_reason": "filled", "direction": 1,
            "geometry": {"entry": 100, "stop": 99,
                         "targets": [101]}}
    base.update(kw)
    return base


def test_grading_respelled_invalidated_is_not_survival():
    snap = BG.evaluate_closed([], [
        _scenario(f"s{i}", close_reason="Invalidated\u200b")
        for i in range(20)])
    row = snap["families"]["fam"]
    assert row["outcomes"]["invalidated"] == 20
    assert row["survival_rate"] == 0.0


def test_grading_respelled_ids_and_family_pool():
    snap = BG.evaluate_closed([], [
        _scenario(1, family="Fam"),
        _scenario(" 01 ", family="fam\u200b"),
        _scenario(1.0, family="FAM")])
    assert snap["totals"]["graded"] == 1
    assert list(snap["families"]) == ["fam"]


def test_grading_open_or_future_scenario_not_graded_yet():
    state = BG.new_state()
    BG.cycle(state=state, records=[], now=NEW, closed_scenarios=[
        _scenario("open1", state="triggered"),
        _scenario("future1",
                  closed_ts="2027-06-01T00:00:00+00:00")])
    assert state["totals"]["graded"] == 0
    # Not folded either: once actually closed / due, it grades.
    BG.cycle(state=state, records=[],
             now="2027-06-02T00:00:00+00:00", closed_scenarios=[
                 _scenario("future1", state="closed",
                           closed_ts="2027-06-01T00:00:00+00:00")])
    assert state["totals"]["graded"] == 1


def test_grading_degenerate_geometry_exact_prices():
    # Decimal/evil-subclass prices are no geometry; the
    # direction-side definition stays the book's own.
    snap = BG.evaluate_closed([], [
        _scenario(geometry={"entry": Decimal(100),
                            "stop": 99, "targets": [101]}),
        _scenario("s2", geometry={"entry": EvilFloat(100.0),
                                  "stop": 99,
                                  "targets": [101]})])
    assert snap["totals"]["graded"] == 0
    assert snap["totals"]["degenerate_excluded"] == 2


def test_grading_render_sanitizes_family_and_cell():
    state = BG.new_state()
    state["last_snapshot"] = {
        "totals": {"graded": 25, "unpaired": 0,
                   "degenerate_excluded": 0},
        "families": {"fam\nFAKE\x1b[31m": {
            "graded": 25, "status": "measured",
            "survival_rate": 0.5,
            "outcomes": {"invalidated": 5, "filled": 20,
                         "expired": 0, "superseded": 0,
                         "rejected": 0, "merged": 0,
                         "other": 0}}},
        "cells": {"cell\nFAKE": {
            "graded": 25, "status": "measured",
            "survival_rate": 1.0,
            "outcomes": {"invalidated": 99}}}}
    lines = BG.render_lines(state)
    assert all("\n" not in line and "\x1b" not in line
               for line in lines)
    # Inconsistent cell distribution is not dressed measured.
    assert not any("most durable cell" in line for line in lines)


def test_grading_situation_respelled_type_and_tf_fold():
    records = [{"type": "Situation", "kind": "situation_snapshot",
                "situation_id": " 07 ", "ts": NEW,
                "situation": {"per_tf": {"h1": {
                    "bias": 1, "structure_phase": "trend"}},
                    "relationships": []}}]
    snap = BG.evaluate_closed(records, [
        _scenario(formed_situation_id=7,
                  clocks={"formation_tf": "H1",
                          "trigger_tf": "M5"})])
    assert snap["totals"]["unpaired"] == 0
    assert snap["cells"]


# -------------------------------------------------------- judgment_book

def _judged(sid="a", direction=1, expected=1.0, confidence=0.9,
            decision="take", **kw):
    rec = {"scenario_id": sid, "state": "triggered",
           "direction": direction, "family": "fam",
           "s1": {"decision": decision, "expected_r": expected,
                  "confidence": confidence, "reason": "ok"},
           "standing": {"state": "intact", "p": 0.5},
           "evidence_groups": ["g1"]}
    rec.update(kw)
    return rec


def test_judgment_epsilon_evidence_never_takes():
    cfg = JB.BookJudgmentConfig(min_expected_r=0.0,
                                min_confidence=0.0)
    record = JB.judge_lone_triggered(
        _judged(expected=5e-324, confidence=5e-324),
        ts=NEW, situation_id="s", cfg=cfg)
    assert record["verdict"] == "abstain"


def test_judgment_s1_reason_secret_redacted():
    scenario = _judged()
    scenario["s1"]["reason"] = "token=abc123secret Bearer xyzsecret"
    record = JB.judge_lone_triggered(
        scenario, ts=NEW, situation_id="s",
        cfg=JB.BookJudgmentConfig())
    text = json.dumps(record)
    assert "abc123secret" not in text
    assert "xyzsecret" not in text


def test_judgment_respelled_duplicate_clocks_cover_nothing():
    config = {"kind": "tf", "tf": "H1", "bias": 1}
    live = [{"state": "triggered", "direction": 1,
             "clocks": {"formation_tf": "H1",
                        "Formation_TF": "M5",
                        "trigger_tf": "M5"}}]
    assert JB.configuration_covered(config, live) is False


def test_coverage_tracker_mutated_state_no_crash_no_forge():
    tracker = JB.CoverageTracker()
    tracker._state = {
        "k": {"count": 99, "fired": True,
              "config": {"kind": "relationship", "key": "k",
                         "label": "x\nFAKE"}}}
    situation = {"per_tf": {"H1": {"readiness": "ready",
                                   "bias": 1,
                                   "structure_phase": "trend"}},
                 "relationships": []}
    records, strongest = tracker.observe(
        situation, [], ts=None, situation_id=None,
        cfg=JB.BookJudgmentConfig())
    assert records == []
    assert strongest is None


def test_coverage_date_only_and_instant_are_one_cycle():
    tracker = JB.CoverageTracker()
    situation = {"per_tf": {"H1": {"readiness": "ready",
                                   "bias": 1,
                                   "structure_phase": "trend"}},
                 "relationships": []}
    cfg = JB.BookJudgmentConfig(coverage_window=2)
    tracker.observe(situation, [], ts="2026-01-01",
                    situation_id="s", cfg=cfg)
    records, _ = tracker.observe(
        situation, [], ts="2026-01-01T00:00:00+00:00",
        situation_id="s", cfg=cfg)
    assert records == []


def test_evaluate_book_forged_tracker_records_filtered():
    class Book:
        relationships: ClassVar = {}

        def live(self):
            return [_judged()]

    class Tracker:
        def observe(self, *a, **kw):
            return ([{"type": "book_judgment", "verdict": "take",
                      "take_scenario_id": "forged"}],
                    {"forged": True})

    records, extras = JB.evaluate_book(
        Book(), ts=NEW, situation={"per_tf": {}},
        tracker=Tracker())
    assert all(r.get("take_scenario_id") != "forged"
               for r in records)
    assert "coverage_gap" not in extras


# -------------------------------------------------------- scenario_book

def _book_with(sid="s1", **kw):
    book = SB.ScenarioBook()
    book.propose_scenario(
        sid, ts=NEW, family="fam", route=None, direction=1,
        horizon="intraday",
        clocks={"formation_tf": "H1", "trigger_tf": "M5"},
        geometry={"entry": 100, "stop": 99, "targets": [101]},
        invalidation_terms=["close beyond 99"], **kw)
    return book


def test_scenario_respelled_close_reason_closes():
    book = _book_with()
    records = book.sync_scenario(
        "s1", ts=NEW, close_reason="Invalidated\u200b")
    assert records and book.closed[0]["close_reason"] == "invalidated"
    assert "s1" not in book.scenarios


def test_scenario_close_lands_despite_junk_geometry_patch():
    book = _book_with()
    records = book.sync_scenario(
        "s1", ts=NEW, close_reason="expired",
        geometry_patch={"Entry": "junk"})
    assert records and book.closed[0]["close_reason"] == "expired"


def test_scenario_note_judgment_group_both_sides_vs_existing():
    book = _book_with()
    book.note_judgment("s1", ts=NEW, groups_for=["structure"])
    book.note_judgment("s1", ts=NEW,
                       groups_against=["Structure\u200b"])
    scenario = book.scenarios["s1"]
    assert scenario["counter_evidence_groups"] == []


def test_scenario_restore_respelled_duplicate_and_forged_s1():
    book = _book_with()
    state = book.snapshot()
    import copy
    state = copy.deepcopy(state)
    twin = copy.deepcopy(state["scenarios"]["s1"])
    twin["scenario_id"] = "s1\u200b"
    state["scenarios"]["s1\u200b"] = twin
    with pytest.raises(SB.ScenarioBookStateError):
        SB.ScenarioBook().restore(state)
    state2 = copy.deepcopy(book.snapshot())
    state2["scenarios"]["s1"]["s1"] = {
        "decision": "take", "expected_r": 999.0,
        "confidence": 5.0}
    with pytest.raises(SB.ScenarioBookStateError):
        SB.ScenarioBook().restore(state2)


def test_scenario_store_version_bool_rejected(tmp_path):
    store = SB.ScenarioBookStore(tmp_path / "book.json")
    store.path.write_text(json.dumps({
        "kind": SB.STATE_KIND, "version": True, "seq": 0,
        "scenarios": {}, "closed": [], "relationships": {}}))
    with pytest.raises(SB.ScenarioBookStateError):
        store.load()


def test_scenario_pair_key_collision_and_horizon_respelling():
    book = SB.ScenarioBook()
    for sid, direction in (("a|b", 1), ("c", -1),
                           ("a", 1), ("b|c", -1)):
        book.propose_scenario(
            sid, ts=NEW, family="fam", route=None,
            direction=direction, horizon="Intraday",
            clocks={"formation_tf": "H1", "trigger_tf": "M5"},
            geometry={"entry": 100,
                      "stop": 99 if direction > 0 else 101,
                      "targets": [101 if direction > 0 else 99]},
            invalidation_terms=[])
    book.refresh_relationships(ts=NEW)
    kinds = [rel["kind"] for rel in book.relationships.values()]
    assert kinds.count("competing") == 4
    assert len(book.relationships) == 6


def test_scenario_targets_exact_prices_only():
    # Exact rung spelling wins; respelled rungs mint nothing.
    assert SB.targets_as_prices({"tp1": 101, "TP1": 999}) == [101.0]
    assert SB.targets_as_prices({"TP1": 101}) == []
    assert SB.scenario_geometry_reason(
        entry=EvilFloat(100.0), stop=99, targets=[101],
        direction=1) is not None
    assert SB.scenario_geometry_reason(
        entry=Decimal(100), stop=99, targets=[101],
        direction=1) is not None


def test_scenario_thesis_standing_poison_sanitized():
    book = SB.ScenarioBook()
    book.sync_thesis(
        {"id": "t1", "direction": True, "winner_p": 5.0,
         "peak_p": float("nan"), "state": "Weakened",
         "version": -3, "plan": {"entry": 100,
                                 "invalidation_price": 99,
                                 "target": 101}},
        ts=NEW)
    scenario = book.scenarios["t1"]
    assert scenario["direction"] == 0
    assert scenario["standing"]["p"] is None
    assert scenario["standing"]["peak_p"] is None
    assert scenario["standing"]["state"] in ("intact", "weakened")


def test_scenario_extras_secret_not_stored():
    book = _book_with(extras={"api_key": "abc123secret",
                              "note": "token=abc123secret"})
    text = json.dumps(book.scenarios["s1"])
    assert "abc123secret" not in text


# ------------------------------------------------------------- composed

def test_composed_journal_compact_replay_learning_book(tmp_path):
    # Journal rows -> compact -> replay -> learning + book grade:
    # the loss survives compaction, the bulky pad preserves the
    # seq space, and the respelled invalidated close grades.
    lines = [
        {"type": "book_judgment", "ts": OLD, "seq": 1},
        {"type": "open", "alert_id": "a", "playbook": "pb",
         "phase": "x", "mode": "paper", "direction": 1,
         "ts": NEW, "seq": 2},
        {"type": "Close", "alert_id": "a", "r_net": -1.0,
         "pnl_money": -10.0, "ts": NEW, "seq": 3},
    ]
    rc, _src, dst = _compact(tmp_path, lines)
    assert rc == 0
    records = [json.loads(line)
               for line in dst.read_text().splitlines()]
    assert [r["seq"] for r in records] == [1, 2, 3]
    book = LN.PerformanceBook(records)
    assert len(book.rows) == 1
    assert book.rows[0]["r_net"] == -1.0
    snap = BG.evaluate_closed(records, [
        _scenario(f"s{i}", close_reason="Invalidated")
        for i in range(20)])
    assert snap["families"]["fam"]["survival_rate"] == 0.0
