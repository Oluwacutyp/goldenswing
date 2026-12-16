"""Journal round6 slice B: journal_audit + journal_lock degenerate audit.

Forged freshness/timestamp twins, lying dict/list subclasses,
respelled/duplicate keys, hardlink/lock-replacement/fork lock
bypass, skip-state wedging, oversize records.  Scratch only.
"""
from __future__ import annotations

import datetime
import json
import os
import pathlib
import threading
from types import SimpleNamespace

import pandas as pd
import pytest

from goldenswing.execution import journal_audit as JA
from goldenswing.live import journal_lock as JL


def _frame(labels):
    return pd.DataFrame({"x": [1] * len(labels)}, index=labels)


# ---------------------------------------------------------------- audit
def test_freshness_numeric_and_date_only_never_fresh():
    # Epoch numbers read as nanoseconds and date-only stamps read
    # as midnight: both rendered 0.0 ("just now") for a feed whose
    # age was never measured.
    assert JA.freshness_seconds(0, 0, "M1") is None
    assert JA.freshness_seconds(60.0, 0.0, "M1") is None
    assert JA.freshness_seconds("2026-01-07", "2026-01-07",
                                "M1") is None
    day = datetime.date(2026, 1, 7)
    assert JA.freshness_seconds(day, day, "M1") is None
    # Honest shapes still measure.
    assert JA.freshness_seconds(
        "2026-01-07 12:30", "2026-01-07 11:00", "H1") == 1800.0
    assert JA.freshness_seconds(
        datetime.datetime(2026, 1, 7, 12, 30),
        datetime.datetime(2026, 1, 7, 11, 0), "H1") == 1800.0


def test_forged_idx_ts_twin_never_overwrites_frame_timestamp():
    frame = _frame(pd.to_datetime(
        ["2026-01-07 11:00", "2026-01-07 11:01"]))
    sig = SimpleNamespace(live_context={
        "zone_idx": 1, "zone_idx_ts": "FORGED 2099", "entry": 1.0})
    facts = JA.detector_facts(sig, frame)
    assert facts["zone_idx_ts"] == str(frame.index[1])
    # Without a frame the reserved twin is dropped, not journaled
    # as a detector fact.
    facts = JA.detector_facts(sig)
    assert "zone_idx_ts" not in facts
    block = JA.trigger_decision_block(
        route="r", source="warmup_scan", reason_code=None,
        detector_facts={"zone_idx": 1, "zone_idx_ts": "FORGED"})
    assert "zone_idx_ts" not in block["detector_facts"]


def test_lying_dict_bool_and_property_detector_facts():
    class Evil(dict):
        def __iter__(self):
            return iter(["entry", "direction"])

        def __getitem__(self, key):
            return 9999.0

        def items(self):
            return [("entry", 9999.0)]

    facts = JA.detector_facts(
        SimpleNamespace(live_context=Evil(entry=1.0)))
    assert facts == {"entry": 1.0}

    class EvilBool(dict):
        def __bool__(self):
            return False

    assert JA.detector_facts(SimpleNamespace(
        live_context=EvilBool(entry=2.0))) == {"entry": 2.0}

    class Boom:
        @property
        def live_context(self):
            raise RuntimeError("boom")

    assert JA.detector_facts(Boom()) == {}
    block = JA.trigger_decision_block(
        route="r", source="replay", reason_code=None,
        detector_facts=Evil(entry=3.0))
    assert block["detector_facts"] == {"entry": 3.0}


def test_nested_crowding_and_respelled_keys_do_not_hide_facts():
    ctx = {f"a{i:02d}": {"x": 1} for i in range(70)}
    ctx["entry"] = 4000.0
    facts = JA.detector_facts(SimpleNamespace(live_context=ctx))
    assert facts["entry"] == 4000.0
    facts = JA.detector_facts(SimpleNamespace(live_context={
        "entry": 1.0, "entry\u200b": 2.0,
        "note": "x\u202ey\ud800z"}))
    assert facts["entry"] == 1.0
    assert "entry\u200b" not in facts
    assert "\u202e" not in facts["note"]
    assert "\ud800" not in facts["note"]


def test_frame_index_label_injection_sanitized():
    frame = _frame(["2026\nFORGED line" + "A" * 600])
    facts = JA.detector_facts(
        SimpleNamespace(live_context={"a_idx": 0}), frame)
    assert "\n" not in facts["a_idx_ts"]
    assert len(facts["a_idx_ts"]) <= 512


# ---------------------------------------------------------------- lock
def test_append_nested_lying_containers_write_plain_storage(tmp_path):
    class Evil(dict):
        def items(self):
            return [("pnl", 999), ("type", "closed")]

    class EvilList(list):
        def __iter__(self):
            return iter([999])

    journal = str(tmp_path / "j.jsonl")
    nested = Evil(pnl=-5)
    JL.append_journal_record(journal, {
        "nested": nested, "lst": EvilList([1, 2]), "type": "open"})
    nested["pnl"] = 12345  # aliasing after append changes nothing
    rec = json.loads(pathlib.Path(journal).read_text())
    assert rec["nested"] == {"pnl": -5}
    assert rec["lst"] == [1, 2]
    assert rec["seq"] == 1


def test_append_respelled_and_control_keys_refused(tmp_path):
    for bad in ({"\ud83d\ude00": 1, "\U0001f600": 2},
                {"a\nb": 1}, {"seq ": 99}, {"SEQ": 99},
                {"nested": {"x\u200b": 1}}):
        journal = str(tmp_path / "j.jsonl")
        with pytest.raises(TypeError):
            JL.append_journal_record(journal, bad)
        assert not os.path.exists(journal)


def test_hardlink_alias_shares_transaction_exclusion(tmp_path):
    journal = str(tmp_path / "j.jsonl")
    JL.append_journal_record(journal, {"a": 1})
    alias = str(tmp_path / "alias.jsonl")
    os.link(journal, alias)
    got = {}
    with JL.journal_transaction(journal):
        def try_alias():
            with JL.journal_transaction(alias,
                                        blocking=False) as ok:
                got["ok"] = ok
        t = threading.Thread(target=try_alias)
        t.start()
        t.join(10)
    assert got == {"ok": False}
    # Appends through either spelling serialize on one seq chain.
    assert JL.append_journal_record(alias, {"b": 2}) == 2
    assert JL.append_journal_record(journal, {"c": 3}) == 3
    seqs = [json.loads(line)["seq"] for line in
            pathlib.Path(journal).read_text().splitlines()
            if line.strip()]
    assert seqs == [1, 2, 3]


def test_lock_file_replaced_while_held_still_excludes(tmp_path):
    journal = str(tmp_path / "j.jsonl")
    JL.append_journal_record(journal, {"a": 1})
    got = {}
    with JL.journal_transaction(journal):
        os.unlink(journal + ".lock")  # stale-lock replacement
        def try_again():
            with JL.journal_transaction(journal,
                                        blocking=False) as ok:
                got["ok"] = ok
        t = threading.Thread(target=try_again)
        t.start()
        t.join(10)
    assert got == {"ok": False}
    assert JL.append_journal_record(journal, {"b": 2}) == 2


@pytest.mark.skipif(not hasattr(os, "fork"), reason="needs fork")
def test_fork_child_does_not_inherit_hold(tmp_path):
    journal = str(tmp_path / "j.jsonl")
    JL.append_journal_record(journal, {"a": 1})
    out = str(tmp_path / "child.txt")
    with JL.journal_transaction(journal):
        pid = os.fork()
        if pid == 0:  # child: never return into pytest
            try:
                with JL.journal_transaction(
                        journal, blocking=False) as ok:
                    fd = os.open(out, os.O_WRONLY | os.O_CREAT,
                                 0o644)
                    os.write(fd, str(ok).encode())
                    os.close(fd)
            finally:
                os._exit(0)
        os.waitpid(pid, 0)
    assert pathlib.Path(out).read_text() == "False"
    # Parent hold survived the child's attempt.
    assert JL.append_journal_record(journal, {"b": 2}) == 2


def test_skip_state_save_failure_does_not_wedge_tick(tmp_path):
    journal = str(tmp_path / "j.jsonl")
    JL.append_journal_record(journal, {"a": 1})
    os.mkdir(journal + ".skips.json")  # save target unwritable
    held, release = threading.Event(), threading.Event()

    def holder():
        with JL.journal_transaction(journal):
            held.set()
            release.wait(10)

    t = threading.Thread(target=holder)
    t.start()
    assert held.wait(10)
    try:
        result = JL.run_tick_guarded(
            journal, lambda p: "ran", retry_attempts=1,
            retry_delay_s=0)
    finally:
        release.set()
        t.join(10)
    assert result[0] == "skipped"


def test_oversize_record_refused_before_creating_journal(tmp_path):
    journal = str(tmp_path / "j.jsonl")
    with pytest.raises(ValueError):
        JL.append_journal_record(
            journal, {"blob": "x" * 4_100_000})
    assert not os.path.exists(journal)
    assert JL.append_journal_record(journal, {"a": 1}) == 1
    with pytest.raises(ValueError):
        JL.append_journal_record(
            journal, {"blob": "x" * 4_100_000})
    assert len(pathlib.Path(journal).read_text().splitlines()) == 1


def test_call_with_timeout_label_and_alert_validation(tmp_path):
    with pytest.raises(ValueError):
        JL.call_with_timeout(lambda: 1, 0.01,
                             label="x\nFORGED" + "A" * 500)
    assert JL.call_with_timeout(lambda: 7, 1.0, label="ok") == 7
    with pytest.raises(TypeError):
        JL.run_tick_guarded(str(tmp_path / "j.jsonl"),
                            lambda p: 1, on_alert="not-callable")


def test_composed_honest_tampered_and_second_writer(tmp_path):
    journal = str(tmp_path / "j.jsonl")
    assert JL.append_journal_record(
        journal, {"type": "open", "seq": 999}) == 1
    # Torn tail from a crashed writer is repaired, never glued.
    with open(journal, "a") as f:
        f.write('{"type": "partial"')
    assert JL.append_journal_record(journal, {"type": "close"}) == 2
    recs = [json.loads(line) for line in
            pathlib.Path(journal).read_text().splitlines()
            if line.strip()]
    assert [r["seq"] for r in recs] == [1, 2]
    assert recs[0]["type"] == "open"
    # A second writer is excluded while a transaction holds.
    got = {}
    with JL.journal_transaction(journal):
        def try_write():
            with JL.journal_transaction(journal,
                                        blocking=False) as ok:
                got["ok"] = ok
        t = threading.Thread(target=try_write)
        t.start()
        t.join(10)
    assert got == {"ok": False}
    # Audit side of the composed record: honest facts, live source.
    block = JA.trigger_decision_block(
        route="r", source="live_close", reason_code=None,
        detector_facts={"entry": 4000.0, "bad": float("nan")})
    assert block["source_is_live_decision"] is True
    assert block["detector_facts"]["bad"] is None
