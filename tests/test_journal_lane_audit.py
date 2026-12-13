"""Journal/ledger persistence lane audit (2026-12-13).

Degenerate inputs and torn/corrupt persistence must never fork
the deterministic journal, silently truncate committed frames,
poison ledger aggregates, or crash the folds that read the
journal back.
"""
from __future__ import annotations

import json
import math
import struct

import pandas as pd
import pytest

from goldenswing.engine.journal import (
    CorruptionError,
    DeterministicJournal,
    FencedAuthority,
    fencing_token,
)
from goldenswing.execution.consolidated_desk import (
    DeskProposal,
    OpportunityLedger,
)
from goldenswing.execution.learning import (
    PerformanceBook,
    TradeJournal,
    export_training_data,
)
from goldenswing.execution.lifecycle_ledger import build_ledger
from goldenswing.execution.signal_log import log_signal, summarize_signals
from goldenswing.execution.state_store import StateStore
from goldenswing.state_io import _lock_for, append_jsonl


def _auth():
    return FencedAuthority(1, 1, "L", 1, b"s")


def _append(j, data, key=None):
    auth = j.authority
    return j.append(epoch=1, term=1, leader_id="L", token_version=1,
                    token=auth.token(), data=data,
                    idempotency_key=key)


# ---------------------------------------------------------- state_io seam
def test_append_jsonl_refuses_non_dict_and_lock_is_canonical(
        tmp_path, monkeypatch):
    with pytest.raises(TypeError):
        append_jsonl(tmp_path / "a.jsonl", [1, 2])
    assert not (tmp_path / "a.jsonl").exists()
    monkeypatch.chdir(tmp_path)
    rel = _lock_for(type(tmp_path)("newdir/j.jsonl"))
    (tmp_path / "newdir").mkdir()
    assert rel is _lock_for(tmp_path / "newdir" / "j.jsonl")


# ------------------------------------------------- deterministic journal
def test_stale_journal_instance_never_forks_chain(tmp_path):
    path = str(tmp_path / "j.bin")
    a = DeterministicJournal(path, _auth())
    b = DeterministicJournal(path, _auth())
    _append(a, {"n": 1})
    # b's cached head is stale: its append must adopt the
    # committed frame, not reuse seq 1 and corrupt the chain.
    assert _append(b, {"n": 2})["seq"] == 2
    assert DeterministicJournal(path, _auth()).head == 2
    assert b.verify()


def test_plen_corruption_is_not_silent_truncation(tmp_path):
    path = tmp_path / "j.bin"
    j = DeterministicJournal(str(path), _auth())
    for i in range(3):
        _append(j, {"n": i})
    buf = bytearray(path.read_bytes())
    # Corrupt ONLY the payload_len field of frame 1: the twin
    # length field still says the true length, so this is
    # corruption, never a torn tail to truncate away.
    buf[36:40] = struct.pack(">I", 10 ** 9)
    path.write_bytes(buf)
    with pytest.raises(CorruptionError):
        DeterministicJournal(str(path), _auth())
    assert path.stat().st_size == len(buf)  # nothing truncated


def test_long_garbage_tail_is_corruption_not_torn(tmp_path):
    # A short arbitrary tail is a torn write (pinned); a
    # full-frame-sized tail with bad magic is corruption.
    path = tmp_path / "j.bin"
    j = DeterministicJournal(str(path), _auth())
    _append(j, {"n": 1})
    with path.open("ab") as fh:
        fh.write(b"GARBAGE!" * 20)
    with pytest.raises(CorruptionError):
        DeterministicJournal(str(path), _auth())


def test_fencing_degenerate_inputs_refused(tmp_path):
    with pytest.raises((TypeError, ValueError)):
        FencedAuthority(1.9, 1, "L", 1, b"s")
    with pytest.raises((TypeError, ValueError)):
        FencedAuthority(1, 1, "", 1, b"s")
    with pytest.raises((TypeError, ValueError)):
        FencedAuthority(1, 1, "L", 1, b"")
    j = DeterministicJournal(str(tmp_path / "j.bin"), _auth())
    with pytest.raises((TypeError, ValueError)):
        j.append(epoch=1.9, term=1, leader_id="L", token_version=1,
                 token=fencing_token(b"s", 1, 1, "L", 1), data={})
    with pytest.raises((TypeError, ValueError)):
        _append(j, None)
    assert j.head == 0


# --------------------------------------------------------- trade journal
def test_journal_index_and_book_agree_on_degenerate_stream(tmp_path):
    tj = TradeJournal(tmp_path / "tj.jsonl")
    for rec in (
            {"type": "close", "alert_id": "a", "r_net": 1.0},
            {"type": "open", "alert_id": "a", "playbook": "p"},
            {"type": "open", "alert_id": "a", "playbook": "q"},
            {"type": "close", "alert_id": "a", "r_net": 2.0},
            {"type": "close", "alert_id": "a", "r_net": 3.0},
            {"type": "open", "alert_id": ["x"], "playbook": "p"},
            {"type": "close", "alert_id": ["x"], "r_net": 1.0},
            {"type": "open", "alert_id": None, "playbook": "p"},
            {"type": "close", "alert_id": None, "r_net": 1.0},
    ):
        tj.append(rec)
    assert tj.refresh_index()
    book = PerformanceBook(tj.records())
    assert len(tj.index_closed_trades()) == len(book.rows)
    assert [r["r_net"] for r in tj.index_closed_trades()] == \
        [r["r_net"] for r in book.rows]
    # First open wins in both folds.
    assert tj.index_closed_trades()[1]["playbook"] == "p"


def test_tail_records_degenerate_n_and_append_sanitizes(tmp_path):
    tj = TradeJournal(tmp_path / "tj.jsonl")
    rec = tj.append({"type": "note", "x": float("nan")})
    assert rec["x"] is None  # in-memory record == persisted record
    assert tj.tail_records(float("nan")) == []
    assert tj.tail_records("5") == []
    assert tj.tail_records(True) == []
    assert len(tj.tail_records(5)) == 1


def test_export_training_data_generator_atomic_strict(tmp_path):
    out = tmp_path / "exp.jsonl"
    out.write_text("previous\n")
    records = iter([
        {"type": "open", "alert_id": "a",
         "features": {"x": float("nan"), "score": 3}},
        {"type": "close", "alert_id": "a", "r_net": 1.5},
    ])
    assert export_training_data(records, out) == 1
    row = json.loads(out.read_text(), parse_constant=_reject)
    assert row["features"]["score"] == 3  # features survive a generator
    assert row["features"]["x"] is None


def _reject(value):
    raise AssertionError(f"bare {value} token in strict JSON")


# ------------------------------------------------------ lifecycle ledger
def test_lifecycle_ledger_degenerate_records_never_poison_or_crash():
    ledger = build_ledger([
        {"type": "open", "alert_id": "a", "playbook": "p"},
        {"type": "open", "alert_id": "a", "playbook": "q"},
        {"type": "close", "alert_id": "a", "r_net": float("nan")},
        {"type": "open", "alert_id": "a", "playbook": "p"},
        {"type": "close", "alert_id": "a", "r_net": 2.0},
        {"type": "close", "alert_id": "b", "ticket": [1],
         "r_net": float("inf")},
        {"type": "management_verdict", "playbook": "p",
         "ticket": [1], "stall": "false"},
    ])
    totals = ledger["totals"]
    assert totals["filled"] == 2  # duplicate open is not a second fill
    assert totals["closed"] == 2  # id reuse after close grades again
    assert totals["fully_graded"] == 1  # NaN/inf R never graded
    assert totals["total_r"] == 2.0
    assert math.isfinite(totals["total_r"])


# ------------------------------------------------------------ signal log
def test_log_signal_never_raises_and_names_unknown_decision():
    seen = []

    class _J:
        def append(self, rec):
            seen.append(rec)
            return rec

    rec = log_signal(_J(), signal_id="s", playbook="p", direction=5,
                     score=float("nan"), decision="bogus",
                     reason="orig", targets="12", factors="ab",
                     floor_verdict="oops")
    assert rec["decision"] == "gated"
    assert "bogus" in rec["reason"]
    assert rec["direction"] == 0
    assert rec["score"] is None
    assert rec["targets"] == [] and rec["factors"] == []
    summary = summarize_signals(
        [None, "x", {"type": "signal", "playbook": ["p"],
                     "decision": "gated", "reason": ["r"],
                     "floor_verdict": "oops"}])
    assert summary["by_playbook"]


# ------------------------------------------------------------ desk ledger
def test_desk_ledger_degenerate_outcome_never_crashes_or_wins(tmp_path):
    ledger = OpportunityLedger(tmp_path / "desk.jsonl")
    out = ledger.record_outcome(["p"], "low", "junk")
    assert out.result == "unknown"
    assert ledger.record_outcome("p", "low", True).result == "unknown"
    stats = ledger.stats()
    assert stats["closed"] == 0 and stats["unknown_outcomes"] == 2
    proposal = DeskProposal(playbook="p", direction=1, entry=100.0,
                            stop=99.0, tp1=102.0)
    entry = ledger.record(proposal, ["REJECT"], "r", "low")
    assert entry.decision == "['REJECT']" or isinstance(
        entry.decision, str)
    restored = OpportunityLedger(tmp_path / "desk.jsonl")
    assert restored.stats()["unknown_outcomes"] == 2


# ------------------------------------------------------------ state store
def test_state_store_degenerate_config_and_name_collision(tmp_path):
    store = StateStore(tmp_path / "store", buffer_bars=-2)
    store.save_bars(pd.DataFrame({"close": [1, 2, 3, 4, 5]}))
    assert len(store.load_bars()) == 5  # negative never means tail(-2)
    store.save_playbook("a/b", {"v": 1})
    store.save_playbook("a_b", {"v": 2})
    assert store.load_playbook("a/b") == {"v": 1}
    assert store.load_playbook("a_b") == {"v": 2}
    with pytest.raises(TypeError):
        store.save_meta([1])
    # No fixed-name tmp left behind for a second writer to collide on.
    assert not list((tmp_path / "store").glob("*.tmp"))
