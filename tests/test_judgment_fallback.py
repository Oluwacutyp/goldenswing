"""The judgment rung's Python fallback (no Go binary — the
owner's box): the reader must reach the verdict through it.

Regression for the bug the veto lane found and recorded but
never fixed: evaluate_judgment_rung's non-strict fallback
called evaluate_judgment WITHOUT the reader, silently
dropping it, so the snapshot fed the aggregates even when
the Paul reader had run and was passed to the rung.  On the
owner's box the Go binary is absent, so the fallback IS the
live judgment path — a dropped reader there is a live
verdict read off the wrong evidence.

This file has NO Go-binary skip: the fallback is the
behaviour under test, and it runs with the binary absent
on purpose.
"""
import test_judgment_core as core

import goldenswing.execution.judgment_go as rung
from goldenswing.execution.judgment_go import (
    evaluate_judgment_rung,
)


def _evidence_no_bias():
    """No HTF biases, no market-context snapshot: the reader
    is the only aggregate source, so the verdict with the
    reader and without it must differ — nothing else can
    supply the missing reads."""
    return core._evidence(observed={
        "entry": 3900.0, "stop": 3890.0, "stop_dist": 10.0,
        "session_bucket": "overlap"})


def _frame():
    # Last 3 closes [3904, 3899, 3900]: displacement up
    # strong (4 pts over ~2 ATR), acceptance rejected (both
    # recent closes back inside the level), follow-through
    # returned (last close exactly at the entry — casts no
    # vote).  Reaction reads alone split 1-1: without the
    # reader the verdict is ABSTAIN (conflict).
    return core._frame([3900.0] * 17 + [3904.0, 3899.0, 3900.0])


def _reader():
    return {
        "chart_reads": {},
        "tf_agreement": {"majority": 1, "agree": ["H1"],
                         "conflict": [],
                         "note": "H1 agrees LONG"},
        "confluence": {"direction": 1, "score": 3},
    }


def _judge(*, reader, monkeypatch):
    """The rung with the Go binary forced absent (the
    owner's box): the non-strict fallback decides."""
    monkeypatch.setenv("GS_JUDGMENT_GO_BIN", "/nonexistent/gsjudgment")
    monkeypatch.delenv("GS_JUDGMENT_STRICT", raising=False)
    saved = rung._GO_AVAILABLE
    monkeypatch.setattr(rung, "_GO_AVAILABLE", None)
    try:
        assert not rung.go_available()
        return evaluate_judgment_rung(
            candidate=core._candidate(),
            decision=core._decision(),
            evidence=_evidence_no_bias(),
            context=core._TREND_CTX,
            frames={"H1": _frame()}, entry_tf="H1",
            reader=reader)
    finally:
        rung._GO_AVAILABLE = saved


def _read_names(verdict):
    return [r["name"] for r in verdict["structure"]["reads"]]


def test_fallback_passes_reader_through(monkeypatch):
    """The reader changes the fallback verdict: without it
    the reaction reads split 1-1 (abstain, conflict); with
    it the reader's tf_agreement + confluence reads join
    (take, 3-1).  FAILS on the unfixed code — the fallback
    returned the reader-less abstain even with the reader
    passed — PASSES on the fix."""
    without = _judge(reader=None, monkeypatch=monkeypatch)
    assert without["decision"] == "abstain"
    assert _read_names(without) == ["displacement", "acceptance"]

    with_reader = _judge(reader=_reader(), monkeypatch=monkeypatch)
    assert with_reader["decision"] == "take"
    assert _read_names(with_reader) == [
        "displacement", "acceptance", "tf_agreement",
        "confluence"]
    assert with_reader["structure"]["tf_agreement"]["majority"] == 1
    assert with_reader["structure"]["confluence"]["direction"] == 1


def test_fallback_without_reader_reads_snapshot(monkeypatch):
    """No reader is a legitimate state (native routes never
    get one; the reader can be off): the fallback degrades
    by design to the snapshot's aggregates, and the verdict
    RECORDS that source — it never claims a reader read it.
    This pins the no-reader shape: degrade + record, never
    raise, never fake a reader read."""
    import test_gs_anchor as anchor

    snap = anchor._snapshot(d1=1, h4=1)
    ev = _evidence_no_bias()
    ev["market_context"] = snap
    monkeypatch.setenv("GS_JUDGMENT_GO_BIN", "/nonexistent/gsjudgment")
    monkeypatch.delenv("GS_JUDGMENT_STRICT", raising=False)
    saved = rung._GO_AVAILABLE
    monkeypatch.setattr(rung, "_GO_AVAILABLE", None)
    try:
        assert not rung.go_available()
        verdict = evaluate_judgment_rung(
            candidate=core._candidate(),
            decision=core._decision(),
            evidence=ev, context=core._TREND_CTX,
            frames={"H1": _frame()}, entry_tf="H1",
            reader=None)
    finally:
        rung._GO_AVAILABLE = saved
    # The snapshot's tf_agreement votes (+1, D1/H4 measured)
    # and its biases read htf_bias (+1): the conflict breaks
    # toward the candidate.
    assert verdict["decision"] == "take"
    assert "tf_agreement" in _read_names(verdict)
    mc = verdict["market_state"]["market_context"]
    assert mc["tf_agreement_source"] == "snapshot"
    assert mc["confluence_source"] == "snapshot"
