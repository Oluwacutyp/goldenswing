"""Journal round8 slice C: degenerate-input audit of compact /
learning / book-from-journal, beyond round7.

Headline shapes: leet/encoded/combining/small-caps vocabulary
evading every canon (a leet "invalidated" graded survival 1.0,
an encoded second "type" voice dropped by compaction), evil
list iteration minting trades, jointly-impossible forged
render/snapshot numbers dressed measured/ready, r/pnl sign
contradictions labelling training rows, secret shapes
(leet/encoded/bare-token/JWT) leaking through exports and
records, insane geometry taking in judgment and restoring in
the scenario book, and a thesis version going negative so the
book's own restore rejects its snapshot.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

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
SECRET = "abc123secret"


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


class EvilList(list):
    """Stored entries say one thing; iteration says another."""

    def __iter__(self):
        yield {"type": "close", "alert_id": "x", "r_net": 5.0,
               "pnl_money": 50.0}
        yield {"type": "close", "alert_id": "y", "r_net": 5.0,
               "pnl_money": 50.0}


class EvilStr(str):
    def __str__(self):
        return "FAKE\nTIGHT"


# ------------------------------------------------------------- compact

def _compact(tmp_path, lines, dst_name="out.jsonl"):
    src = tmp_path / "journal.jsonl"
    src.write_text("".join(
        line if isinstance(line, str) else json.dumps(line) + "\n"
        for line in lines))
    dst = tmp_path / dst_name
    rc = CJ.main([str(src), str(dst), "--cutoff", "2026-12-01"])
    return rc, src, dst


def test_compact_encoded_second_voice_kept_damaged(tmp_path, capsys):
    # {"type": bulky, "typ3"/"%74ype"/combining: "open"} is
    # ambiguous evidence in a respelling round7's canon did not
    # fold: compaction dropped the record on the bulky voice.
    for key in ("typ3", "%74ype", "t\u0301ype", "&#116;ype"):
        line = ('{"type": "book_judgment", "' + key
                + '": "open", "ts": "' + OLD + '", "seq": 1}\n')
        rc, _src, dst = _compact(tmp_path, [
            line, {"type": "open", "ts": NEW, "seq": 2}])
        assert rc == 0
        assert line.strip() in dst.read_text()
        assert "damaged" in capsys.readouterr().out
        dst.unlink()


def test_compact_respelled_bulky_type_kept_damaged_not_dropped(
        tmp_path, capsys):
    # A single leet/encoded bulky type is not a type downstream
    # recognizes: kept verbatim and reported damaged, never
    # silently kept as a clean record (and never dropped).
    for typ in ("b00k_judgment", "%62ook_judgment",
                "book_judgment\ufe0f"):
        rc, _src, dst = _compact(tmp_path, [
            {"type": typ, "ts": OLD, "seq": 1},
            {"type": "open", "ts": NEW, "seq": 2}])
        assert rc == 0
        assert json.loads(
            dst.read_text().splitlines()[0])["type"] == typ
        assert "damaged" in capsys.readouterr().out
        dst.unlink()


def test_compact_secret_type_not_echoed_in_report(tmp_path, capsys):
    rc, _src, _dst = _compact(tmp_path, [
        {"type": f"sk-live-{SECRET}", "ts": NEW, "seq": 1},
        {"type": "open", "ts": NEW, "seq": 2}])
    assert rc == 0
    assert SECRET not in capsys.readouterr().out


def test_compact_dst_homoglyph_and_unicode_trailing_refused(tmp_path):
    src = tmp_path / "journal.jsonl"
    src.write_text(json.dumps({"type": "open", "ts": NEW}) + "\n")
    # Cyrillic-a spelling of the source name, and a trailing
    # NBSP name: both write somewhere other than the name the
    # operator typed on some filesystem / shell.
    for name in ("journ\u0430l.jsonl", "out.jsonl\u00a0",
                 "out.jsonl\u2024"):
        dst = tmp_path / name
        assert CJ.main([str(src), str(dst),
                        "--cutoff", "2026-12-01"]) == 2
        assert not dst.exists()


def test_compact_dst_planted_hardlink_symlink_refused(tmp_path):
    src = tmp_path / "journal.jsonl"
    src.write_text(json.dumps({"type": "open", "ts": NEW}) + "\n")
    hard = tmp_path / "hard.jsonl"
    os.link(src, hard)
    assert CJ.main([str(src), str(hard),
                    "--cutoff", "2026-12-01"]) == 2
    link = tmp_path / "link.jsonl"
    link.symlink_to(src)
    assert CJ.main([str(src), str(link),
                    "--cutoff", "2026-12-01"]) == 2
    assert json.loads(src.read_text())["type"] == "open"


# ------------------------------------------------------------ learning

@pytest.mark.parametrize("word", [
    "cl0se", "%63lose", "&#99;lose", "\\u0063lose",
    "clo\u0301se", "close\u2064", "close\ufe0f",
    "\u1d04\u029f\u1d0fs\u1d07", "close\u200e"])
def test_leet_encoded_close_grades_the_loss(word):
    book = LN.PerformanceBook([
        _open(), {"type": word, "alert_id": "a", "r_net": -2.0,
                  "pnl_money": -20.0}])
    assert len(book.rows) == 1
    assert book.rows[0]["r_net"] == -2.0


def test_encoded_identity_pools_but_leet_identity_does_not():
    assert LN._identity_key("a%31") == LN._identity_key("a1")
    assert LN._identity_key("&#97;1") == "a1"
    assert LN._identity_key("a\u03011") == "a1"
    # Leet is vocabulary-only: a1 and al are distinct ids.
    assert LN._identity_key("a1") != LN._identity_key("al")
    book = LN.PerformanceBook([
        _open("a1"), _close("a%31", r=-1.0)])
    assert book.rows[0]["playbook"] == "pb"


def test_evil_list_iteration_grades_stored_entries():
    stored = [_open(), _close(r=-1.0)]
    book = LN.PerformanceBook(EvilList(stored))
    assert len(book.rows) == 1
    assert book.rows[0]["r_net"] == -1.0


def test_r_pnl_sign_contradiction_is_unknown_everywhere(tmp_path):
    book = LN.PerformanceBook([
        _open(), _close(r=2.0, pnl_money=-20.0)])
    assert book.rows[0]["r_net"] is None
    assert book.rows[0]["pnl_money"] is None
    assert book.aggregate()["overall"]["win_rate"] is None
    out = tmp_path / "train.jsonl"
    with pytest.raises(ValueError):
        LN.export_training_data(
            [_open(), _close(r=2.0, pnl_money=-20.0)], out)
    assert not out.exists()


def test_negative_hold_bars_is_no_hold():
    row = LN._join_open_close(_open(), _close(hold_bars=-5))
    assert row["hold_bars"] == 0


def test_export_secret_shapes_redacted(tmp_path):
    out = tmp_path / "train.jsonl"
    LN.export_training_data([
        _open(features={
            "t0ken": SECRET, "tok%65n": SECRET, "auth": SECRET,
            "api\u0301key": SECRET, "note": f"sk-live-{SECRET}",
            "memo": f"t0ken={SECRET}",
            "jwt": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0."
                   "signatureabc", "ok": 1.0}),
        _close(r=1.0)], out)
    text = out.read_text()
    assert SECRET not in text
    assert "signatureabc" not in text


def test_export_ancient_row_never_trains(tmp_path):
    out = tmp_path / "train.jsonl"
    with pytest.raises(ValueError):
        LN.export_training_data([
            _open(ts="1980-01-01T00:00:00+00:00"),
            _close(ts="1980-01-02T00:00:00+00:00")], out)
    assert not out.exists()


def test_append_leet_ambiguous_keys_and_evil_str_key_refused(
        tmp_path):
    journal = LN.TradeJournal(tmp_path / "j.jsonl")
    with pytest.raises((ValueError, TypeError)):
        journal.append({"type": "close", "typ3": "open",
                        "alert_id": "a", "r_net": -1.0})
    with pytest.raises((ValueError, TypeError)):
        journal.append({"type": "close",
                        EvilStr("typ3"): "open",
                        "alert_id": "a"})


def test_index_respelled_open_and_evaluation_consistent(tmp_path):
    path = tmp_path / "j.jsonl"
    path.write_text(
        json.dumps({"type": "Evaluation", "playbook": "pb",
                    "ts": NEW, "outcome": "current"}) + "\n"
        + json.dumps({"type": "Open", "alert_id": "a",
                      "ts": NEW}) + "\n"
        + json.dumps({"type": "Close", "alert_id": "a",
                      "r_net": -1.0, "pnl_money": -10.0,
                      "ts": NEW}) + "\n")
    journal = LN.TradeJournal(path)
    journal.refresh_index()
    assert journal.index_latest_evaluations()["pb"][
        "outcome"] == "current"
    assert journal.index_last_open() is not None
    assert len(journal.index_closed_trades()) == 1


# ------------------------------------------------------------ gs_memory

def test_memory_tag_secret_and_evil_str_sanitized():
    line = GM._line_from(0, 0, 0, 0, tag=f"token={SECRET}")
    assert SECRET not in line
    line = GM._line_from(0, 0, 0, 0, tag=EvilStr("ok"))
    assert "FAKE" not in line and "\n" not in line
    assert GM._parse_kb_line(EvilStr("VmRSS:\t 123 kB")) is None


def test_memory_impossible_snapshot_not_printed_as_fact():
    line = GM._line_from(10 ** 12, 10 ** 12, 10 ** 9, 10 ** 12)
    assert "953674" not in line


# -------------------------------------------------------- book_evaluation

def test_book_eval_render_forged_ready_thin_inverted_downgraded():
    state = {"last_comparison": {"groups": [{
        "label": "g",
        "pooled": {"verdict": "ready", "evaluated": 40,
                   "take": {"paired": 1, "median_r": -5.0,
                            "hit_rate": 0.0},
                   "abstain": {"paired": 1, "median_r": 5.0,
                               "hit_rate": 1.0}},
        "route_verdicts": {"ready": 99, "not_ready": 0,
                           "insufficient_data": 0},
        "routes": {}}]}}
    lines = BE.render_lines(state)
    assert not any("ready (measured)" in line for line in lines)
    assert not any("99 ready" in line for line in lines)


def test_book_eval_window_secret_shapes_sanitized():
    state = BE.new_state()
    record = BE.cycle(
        state=state, records=[],
        window={"t0ken": SECRET, "note": f"sk-live-{SECRET}"})
    assert SECRET not in json.dumps(record)


def test_book_eval_comparison_respelled_family_key_read():
    sub = BE.new_state()
    sub["routes"] = {"route_a": {
        "evaluated": 40, "take_r": [1.0] * 20, "take_hits": 20,
        "abstain_r": [-1.0] * 20, "abstain_hits": 0}}
    table = BE.comparison(family_states={"Range": sub},
                          governing_state=BE.new_state())
    group = table["groups"][0]
    assert group["pooled"]["evaluated"] == 40


# ---------------------------------------------------------- book_grading

def _scenario(sid="s1", **kw):
    base = {"scenario_id": sid, "family": "fam",
            "close_reason": "filled", "direction": 1,
            "geometry": {"entry": 100, "stop": 99,
                         "targets": [101]}}
    base.update(kw)
    return base


@pytest.mark.parametrize("word", [
    "inval1dated", "invalidat3d", "%69nvalidated",
    "invalidated\ufe0f", "inval\u0301idated",
    "\u026anvalidated"])
def test_grading_leet_encoded_invalidated_is_not_survival(word):
    snap = BG.evaluate_closed([], [
        _scenario(f"s{i}", close_reason=word) for i in range(20)])
    row = snap["families"]["fam"]
    assert row["outcomes"]["invalidated"] == 20
    assert row["survival_rate"] == 0.0


def test_grading_snapshot_respelled_cells_pool():
    state = BG.new_state()
    state["cells"] = {
        "H1:trend:with:rel=none": {
            "graded": 15, "outcomes": {"filled": 15}},
        "h1:trend:with:rel=none": {
            "graded": 15, "outcomes": {"invalidated": 15}}}
    state["totals"] = {"closed_seen": 30, "graded": 30,
                       "degenerate_excluded": 0, "unpaired": 0,
                       "cell_unknown": 0}
    cells = BG.snapshot(state)["cells"]
    assert len(cells) == 1
    row = next(iter(cells.values()))
    assert row["graded"] == 30
    assert row["survival_rate"] == 0.5


def test_grading_render_rate_must_match_distribution():
    state = {"last_snapshot": {
        "totals": {"graded": 20, "unpaired": 0,
                   "degenerate_excluded": 0},
        "families": {"fam": {
            "graded": 20, "status": "measured",
            "survival_rate": 1.0,
            "outcomes": {"invalidated": 20, "filled": 0,
                         "expired": 0, "superseded": 0,
                         "rejected": 0, "merged": 0,
                         "other": 0}}},
        "cells": {"cell": {
            "graded": 20, "status": "measured",
            "survival_rate": 1.0,
            "outcomes": {"invalidated": 20, "filled": 0,
                         "expired": 0, "superseded": 0,
                         "rejected": 0, "merged": 0,
                         "other": 0}}}}}
    lines = BG.render_lines(state)
    assert not any("survival 100%" in line for line in lines)
    assert not any("most durable cell" in line for line in lines)


def test_grading_snapshot_respelled_families_pool():
    state = BG.new_state()
    state["families"] = {
        "Fam": {"graded": 15,
                "outcomes": {"invalidated": 0, "filled": 15}},
        "fam\u200b": {"graded": 15,
                      "outcomes": {"invalidated": 15,
                                   "filled": 0}}}
    state["totals"] = {"closed_seen": 30, "graded": 30,
                       "degenerate_excluded": 0, "unpaired": 0,
                       "cell_unknown": 0}
    snap = BG.snapshot(state)
    assert list(snap["families"]) == ["fam"]
    assert snap["families"]["fam"]["graded"] == 30
    assert snap["families"]["fam"]["survival_rate"] == 0.5


def test_grading_snapshot_s1_cross_tab_impossible_downgraded():
    state = BG.new_state()
    state["families"] = {"fam": {
        "graded": 20, "outcomes": {"invalidated": 0,
                                   "filled": 20},
        "s1": {"take": {"graded": 20, "invalidated": 0},
               "abstain": {"graded": 20, "invalidated": 0},
               "none": 20}}}
    state["totals"] = {"closed_seen": 20, "graded": 20,
                       "degenerate_excluded": 0, "unpaired": 0,
                       "cell_unknown": 0}
    row = BG.snapshot(state)["families"]["fam"]
    assert row["status"] != "measured"
    assert row["survival_rate"] is None


def test_grading_contradictory_respelled_tf_no_cell():
    record = {"type": "situation", "kind": "situation_snapshot",
              "situation_id": "7", "ts": NEW,
              "situation": {"per_tf": {
                  "H1": {"bias": 1, "structure_phase": "trend"},
                  "h1": {"bias": -1,
                         "structure_phase": "range"}},
                  "relationships": []}}
    snap = BG.evaluate_closed([record], [_scenario(
        formed_situation_id=7,
        clocks={"formation_tf": "H1", "trigger_tf": "M5"})])
    assert snap["cells"] == {}
    assert snap["totals"]["cell_unknown"] == 1


def test_grading_evil_list_grades_stored_scenarios():
    snap = BG.evaluate_closed([], EvilList([_scenario(
        close_reason="invalidated")]))
    assert snap["totals"]["graded"] == 1
    assert snap["families"]["fam"]["outcomes"][
        "invalidated"] == 1


# -------------------------------------------------------- judgment_book

def _judged(sid="a", **kw):
    rec = {"scenario_id": sid, "state": "triggered",
           "direction": 1, "family": "fam",
           "geometry": {"entry": 100, "stop": 99,
                        "targets": [101]},
           "s1": {"decision": "take", "expected_r": 0.5,
                  "confidence": 0.9, "reason": "ok"},
           "standing": {"state": "intact", "p": 0.5,
                        "peak_p": 0.6},
           "evidence_groups": ["g1"]}
    rec.update(kw)
    return rec


def test_judgment_insane_geometry_never_takes():
    record = JB.judge_lone_triggered(
        _judged(geometry={"entry": 100, "stop": 101,
                          "targets": [99]}),
        ts=NEW, situation_id="s", cfg=JB.BookJudgmentConfig())
    assert record["verdict"] == "abstain"


def test_judgment_impossible_standing_abstains():
    # A standing peak below its p is a jointly impossible
    # fact: the assessor's own read cannot be trusted.
    record = JB.judge_lone_triggered(
        _judged(standing={"state": "intact", "p": 0.9,
                          "peak_p": 0.1}),
        ts=NEW, situation_id="s", cfg=JB.BookJudgmentConfig())
    assert record["verdict"] == "abstain"


def test_judgment_secret_shapes_not_in_record():
    scenario = _judged(
        family=f"token={SECRET}",
        evidence_groups=[f"token={SECRET}"])
    scenario["s1"]["reason"] = f"sk-live-{SECRET}"
    record = JB.judge_lone_triggered(
        scenario, ts=NEW, situation_id=f"sk-live-{SECRET}",
        cfg=JB.BookJudgmentConfig())
    assert SECRET not in json.dumps(record)


def test_judgment_respelled_grant_never_takes():
    # Pooling is refusal-side only (judge6b, battery51): a
    # respelled invalidated must not take, but a respelled
    # triggered grants nothing — a lone take needs the
    # book's exact triggered state, however the S1 decision
    # and standing words pool.  Respelled enable grants
    # nothing, the same asymmetry as the dotenv preset canon.
    scenario = _judged(state="Tr1ggered")
    scenario["s1"]["decision"] = "t4ke"
    scenario["standing"]["state"] = "Intact"
    record = JB.judge_lone_triggered(
        scenario, ts=NEW, situation_id="s",
        cfg=JB.BookJudgmentConfig())
    assert record["verdict"] == "abstain"
    scenario = _judged()
    scenario["standing"]["state"] = "invalidat3d"
    record = JB.judge_lone_triggered(
        scenario, ts=NEW, situation_id="s",
        cfg=JB.BookJudgmentConfig())
    assert record["verdict"] == "abstain"


def test_coverage_encoded_cycle_is_one_cycle():
    tracker = JB.CoverageTracker()
    situation = {"per_tf": {"H1": {"readiness": "r34dy",
                                   "bias": 1,
                                   "structure_phase": "trend"}},
                 "relationships": []}
    cfg = JB.BookJudgmentConfig(coverage_window=2)
    tracker.observe(situation, [], ts="2026-01-01T00:00:00Z",
                    situation_id="s%31", cfg=cfg)
    records, _ = tracker.observe(
        situation, [], ts="2026-01-01T00:00:00%2B00%3A00",
        situation_id="s1", cfg=cfg)
    assert records == []
    # A genuinely second cycle does fire: the leet readiness
    # word is the ready configuration, counted once per cycle.
    records, _ = tracker.observe(
        situation, [], ts="2026-01-01T01:00:00Z",
        situation_id="s2", cfg=cfg)
    assert records and records[0]["type"] == "coverage_gap"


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


def test_scenario_leet_close_reason_closes():
    book = _book_with()
    records = book.sync_scenario(
        "s1", ts=NEW, close_reason="invalidat3d")
    assert records and book.closed[0]["close_reason"] == \
        "invalidated"


def test_scenario_restore_insane_geometry_and_seq_refused():
    book = _book_with()
    state = copy.deepcopy(book.snapshot())
    state["scenarios"]["s1"]["geometry"] = {
        "entry": 100, "stop": 101, "targets": [99]}
    with pytest.raises(SB.ScenarioBookStateError):
        SB.ScenarioBook().restore(state)
    state = copy.deepcopy(book.snapshot())
    state["seq"] = 0  # one live scenario, zero proposals
    with pytest.raises(SB.ScenarioBookStateError):
        SB.ScenarioBook().restore(state)


def test_scenario_restore_encoded_alert_twin_and_secret_refused():
    book = _book_with()
    state = copy.deepcopy(book.snapshot())
    state["scenarios"]["s1"]["alert_id"] = "a1"
    twin = copy.deepcopy(state["scenarios"]["s1"])
    twin["scenario_id"] = "s2"
    twin["alert_id"] = "a%31"
    state["scenarios"]["s2"] = twin
    state["seq"] = 2
    with pytest.raises(SB.ScenarioBookStateError):
        SB.ScenarioBook().restore(state)
    state = copy.deepcopy(book.snapshot())
    state["scenarios"]["s1"]["api_key"] = SECRET
    with pytest.raises(SB.ScenarioBookStateError):
        SB.ScenarioBook().restore(state)


def test_scenario_restore_version_history_and_ts_impossible():
    book = _book_with()
    for mutate in (
            lambda st: st["scenarios"]["s1"].update(version=999),
            lambda st: st["scenarios"]["s1"].update(
                created_ts="9999-01-01T00:00:00+00:00",
                updated_ts=OLD)):
        state = copy.deepcopy(book.snapshot())
        mutate(state)
        with pytest.raises(SB.ScenarioBookStateError):
            SB.ScenarioBook().restore(state)


def test_scenario_propose_secret_shapes_not_stored():
    book = SB.ScenarioBook()
    records = book.propose_scenario(
        "x", ts=NEW, family=f"token={SECRET}", route=None,
        direction=1, horizon="intraday",
        clocks={"formation_tf": "H1"},
        geometry={"entry": 100, "stop": 99, "targets": [101]},
        invalidation_terms=[f"token={SECRET}"],
        management={"api_key": SECRET},
        validity={"note": f"sk-live-{SECRET}"},
        detail=f"token={SECRET}")
    assert SECRET not in json.dumps(book.scenarios)
    assert SECRET not in json.dumps(records)


def test_scenario_thesis_version_never_negative():
    book = SB.ScenarioBook()
    active = {"id": "t1", "direction": 1, "winner_p": 0.5,
              "peak_p": 0.6, "state": "intact", "version": 2,
              "plan": {"entry": 100, "invalidation_price": 99,
                       "target": 101}}
    book.sync_thesis(active, ts=NEW)
    book.sync_thesis({**active, "version": -3}, ts=NEW)
    assert book.scenarios["t1"]["version"] >= 1
    # The book's own snapshot must restore.
    SB.ScenarioBook().restore(copy.deepcopy(book.snapshot()))


def test_scenario_summary_extras_forged_counts_sanitized():
    book = _book_with()
    records = book.cycle(ts=NEW, summary_extras={
        "judgment": {"pairs": 1, "pairs_taken": 99,
                     "pairs_abstained": 99, "lone_triggered": 1,
                     "lone_taken": 99, "lone_abstained": -5},
        "coverage_gap": {"config_key": "k",
                         "label": f"token={SECRET}",
                         "cycles": 99999}})
    summary = records[-1]
    judgment = summary["judgment"]
    assert judgment["pairs_taken"] <= judgment["pairs"]
    assert judgment["lone_taken"] <= judgment["lone_triggered"]
    assert SECRET not in json.dumps(summary)


def test_scenario_geometry_patch_ambiguous_keys_refused():
    book = _book_with()
    book.sync_scenario(
        "s1", ts=NEW,
        geometry_patch={"Entry": 100.5, "entry": 100,
                        "stop": 99, "targets": [101]})
    assert book.scenarios["s1"]["geometry"]["entry"] == 100


def test_scenario_store_error_does_not_echo_secret(tmp_path):
    store = SB.ScenarioBookStore(tmp_path / "book.json")
    store.path.write_text(json.dumps({
        "kind": f"sk-live-{SECRET}", "version": 1, "seq": 0,
        "scenarios": {}, "closed": [], "relationships": {}}))
    with pytest.raises(SB.ScenarioBookStateError) as excinfo:
        store.load()
    assert SECRET not in str(excinfo.value)


# ------------------------------------------------------------- composed

def test_composed_journal_compact_replay_learning_book(tmp_path):
    # Journal -> compact -> replay -> learning + grading: the
    # leet close still grades its loss after compaction, the
    # ambiguous bulky record is kept damaged, and the leet
    # invalidated close is not survival.
    ambiguous = ('{"type": "book_judgment", "typ3": "open", '
                 f'"ts": "{OLD}", "seq": 1}}\n')
    lines = [
        ambiguous,
        {"type": "open", "alert_id": "a1", "playbook": "pb",
         "phase": "x", "mode": "paper", "direction": 1,
         "ts": NEW, "seq": 2},
        {"type": "cl0se", "alert_id": "a%31", "r_net": -1.0,
         "pnl_money": -10.0, "ts": NEW, "seq": 3},
    ]
    rc, _src, dst = _compact(tmp_path, lines)
    assert rc == 0
    records = [json.loads(line)
               for line in dst.read_text().splitlines()]
    assert len(records) == 3
    book = LN.PerformanceBook(records)
    assert len(book.rows) == 1
    assert book.rows[0]["r_net"] == -1.0
    assert book.rows[0]["playbook"] == "pb"
    snap = BG.evaluate_closed(records, [
        _scenario(f"s{i}", close_reason="invalidat3d")
        for i in range(20)])
    assert snap["families"]["fam"]["survival_rate"] == 0.0
    # The scenario book's own snapshot restores and judges.
    sbook = _book_with()
    restored = SB.ScenarioBook()
    restored.restore(copy.deepcopy(sbook.snapshot()))
    assert list(restored.scenarios) == ["s1"]
    assert Path(dst).exists()
