"""Journal/learning integrity: simulated outcome streams must
never double-count, drop, or guess.

- DeterministicJournal batch: a replayed item must not drop
  the rest of the batch; duplicate keys inside one batch
  conflict/replay like committed ones.
- PerformanceBook: a duplicate close is one outcome, not
  two; a duplicate open does not rewrite the first; a close
  missing r_net grades as unknown R, never crashes the book.
- EvidenceWeights.learn: one producer, one voice per
  outcome — duplicate evidence names learn once and the
  journaled delta is the delta actually applied.
- Counterfactual: a TP1 bar that also touched breakeven
  has unknown intra-bar order — ambiguous, never guessed
  as a breakeven close.
"""
from datetime import datetime, timedelta, timezone

import pytest

from goldenswing.engine.journal import (
    DeterministicJournal,
    FencedAuthority,
    IdempotencyConflict,
)
from goldenswing.execution.learning import PerformanceBook
from goldenswing.execution.opportunity import evaluate_counterfactual
from goldenswing.execution.validity import Evidence, EvidenceWeights


def _journal(tmp_path):
    auth = FencedAuthority(1, 1, "L", 1, b"s")
    return DeterministicJournal(str(tmp_path / "j.bin"), auth), auth


def _item(auth, data, key=None):
    return {"epoch": 1, "term": 1, "leader_id": "L",
            "token_version": 1, "token": auth.token(),
            "data": data, "idempotency_key": key}


def test_batch_replay_does_not_drop_rest_of_batch(tmp_path):
    j, auth = _journal(tmp_path)
    j.append_batch([_item(auth, {"a": 1}, "k1")])
    out = j.append_batch([_item(auth, {"a": 1}, "k1"),
                          _item(auth, {"b": 2}, "k2"),
                          _item(auth, {"c": 3})])
    assert len(out) == 3
    assert out[0].get("replayed") is True
    assert [o["seq"] for o in out] == [1, 2, 3]
    assert j.head == 3
    assert j.verify()


def test_batch_duplicate_key_conflict_and_replay(tmp_path):
    j, auth = _journal(tmp_path)
    with pytest.raises(IdempotencyConflict):
        j.append_batch([_item(auth, {"x": 1}, "dup"),
                        _item(auth, {"x": 2}, "dup")])
    assert j.head == 0  # nothing durable from a conflicted batch
    out = j.append_batch([_item(auth, {"x": 1}, "dup"),
                          _item(auth, {"x": 1}, "dup")])
    assert [o["seq"] for o in out] == [1, 1]
    assert out[1].get("replayed") is True
    assert j.head == 1


def test_performance_book_duplicate_close_counts_once():
    recs = [
        {"type": "open", "alert_id": "1", "phase": "p",
         "playbook": "pb", "mode": "m"},
        {"type": "close", "alert_id": "1", "r_net": 2.0,
         "pnl_money": 10.0},
        {"type": "close", "alert_id": "1", "r_net": 2.0,
         "pnl_money": 10.0},
    ]
    book = PerformanceBook(iter(recs))
    agg = book.aggregate()
    assert agg["overall"]["trades"] == 1
    assert agg["overall"]["total_r"] == pytest.approx(2.0)
    assert agg["overall"]["total_pnl"] == pytest.approx(10.0)
    assert book.duplicate_closes == 1


def test_performance_book_first_open_wins_and_missing_r():
    recs = [
        {"type": "open", "alert_id": "1", "phase": "p",
         "playbook": "first", "mode": "m", "score": 50.0},
        {"type": "open", "alert_id": "1", "phase": "p",
         "playbook": "second", "mode": "m", "score": 99.0},
        {"type": "close", "alert_id": "1", "pnl_money": None},
    ]
    book = PerformanceBook(iter(recs))
    assert len(book.rows) == 1
    assert book.rows[0]["playbook"] == "first"
    assert book.rows[0]["r_net"] is None  # unknown R, never fabricated 0R
    assert book.duplicate_opens == 1


def test_learn_duplicate_evidence_one_voice_true_delta():
    w = EvidenceWeights()
    deltas = w.learn(
        [Evidence("structure", 1.0), Evidence("structure", 1.0)],
        conviction=0.5, outcome_valid=True)
    assert w.weight("structure") == pytest.approx(1.015)
    assert deltas == {"structure": pytest.approx(0.015)}


def test_learn_nonfinite_conviction_never_poisons_weights():
    w = EvidenceWeights()
    w.learn([Evidence("structure", 1.0)],
            conviction=float("nan"), outcome_valid=True)
    assert w.weight("structure") == pytest.approx(1.0)


def test_counterfactual_tp1_bar_breakeven_touch_ambiguous():
    t = datetime(2026, 12, 12, tzinfo=timezone.utc)
    bars = [
        {"time": t, "high": 100.5, "low": 99.5, "close": 100.2},
        # TP1 (102) and breakeven (100) in one bar: the dip
        # may precede TP1 (stop not yet at BE, trade lives)
        # or follow it (remainder closes at BE). Unknown.
        {"time": t + timedelta(minutes=15), "high": 102.5,
         "low": 99.8, "close": 102.0},
        {"time": t + timedelta(minutes=30), "high": 104.5,
         "low": 101.0, "close": 104.0},
    ]
    cf = evaluate_counterfactual(
        direction=1, entry=100.0, stop=99.0,
        targets=[102.0, 104.0], bars=bars, missed_at=t)
    assert cf.outcome == "ambiguous"
    assert cf.tp1_hit is True
    assert cf.realized_r is None
