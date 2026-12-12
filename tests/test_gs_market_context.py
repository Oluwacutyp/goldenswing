"""Audit P1 — connect market context to live judgment.

The harvest audit's central finding: the live QM M5 judgment does
not visibly use the market context.  At 23:26 UTC the situation
engine said H1/M5 were ``conflicting``, but the contemporaneous
QM M5 judgment recorded ``bias_d1: null``, ``bias_h4: null``,
``tf_agreement: {}``, ``confluence: {}`` and confidence ``1.0``.

These tests pin the repair (audit §3 + §10 P1):

- a versioned, timestamp-aligned MarketContextSnapshot built from
  the engine's own situation keeper, passed to every playbook via
  its own declared role map;
- bias_d1/bias_h4 from the snapshot's D1/H4 states when available;
- tf_agreement/confluence populated from the snapshot when the
  Paul reader did not run (exactly one source feeds the verdict —
  never double-counted);
- every judgment record stating, per playbook, which relationships
  were used, ignored or irrelevant, with the reason;
- an H1/M5 conflict visible to the QM M5 judgment, while the
  strategy can still take without forced alignment;
- confidence calibrated — no silent 1.0.
"""
from __future__ import annotations

import pytest
import test_judgment_core as core

from goldenswing.execution.judgment import (
    CONFIDENCE_UNCALIBRATED_CAP,
    measure_decision_structure,
    verdict_from_structure,
)
from goldenswing.execution.market_context import (
    MARKET_CONTEXT_VERSION,
    build_market_context_snapshot,
    classify_context_use,
    role_map_for_playbook,
)


# ------------------------------------------------------------ fixtures
def _tf_state(*, bias, direction_word=None, last_close,
              structure_phase="clean_trend", regime_confidence=0.8,
              readiness="ready", bars=100):
    return {
        "tf": None, "readiness": readiness, "bars": bars,
        "last_close": last_close, "bias": bias,
        "direction_word": direction_word or (
            "up" if bias == 1 else "down" if bias == -1 else "flat"),
        "structure_phase": structure_phase,
        "regime_label": (f"{'up' if bias == 1 else 'down' if bias == -1 else 'flat'}"
                         f"/{structure_phase}/normal/accumulation/overlap"),
        "regime_confidence": regime_confidence,
        "last_structure_event": None,
        "swings": {"confirmed_high": None, "confirmed_low": None,
                   "pending_high": None, "pending_low": None},
        "volatility": {"atr": 2.0, "atr_ratio": 1.0,
                       "atr_state": "normal"},
        "momentum": {"velocity_atr": 0.5, "band": "normal",
                     "displacement": None, "candle_character": None,
                     "divergence": None, "reason": ""},
        "phase": {"label": None, "direction": None,
                  "range_high": None, "range_low": None,
                  "reason": ""},
        "freshness_s": 60.0,
    }


def _rel(htf, ltf, kind, *, bias_h, bias_l, broken=False,
         phase_h="clean_trend", phase_l="clean_trend"):
    return {
        "htf": htf, "ltf": ltf, "source": "engine", "version": 1,
        "kind": kind,
        "reason": f"{htf}->{ltf} {kind}",
        "evidence": {
            "bias_h": bias_h, "bias_l": bias_l,
            "phase_h": phase_h, "phase_l": phase_l,
            "defended_swing": None, "broken": broken,
            "l_event_kind": None, "l_event_direction": None,
            "price": None, "nested": False,
        },
    }


def _situation(*, per_tf, relationships, situation_id="sit-test-1",
               created_at="2026-09-16T08:15:00+00:00"):
    """A hand-built MarketSituation snapshot dict (the live
    build_situation schema, per_tf + relationships)."""
    return {
        "version": 1, "situation_id": situation_id,
        "prev_situation_id": None, "symbol": "XAUUSD",
        "created_at": created_at,
        "clocks": {tf: (s or {}).get("last_close")
                   for tf, s in per_tf.items()},
        "per_tf": per_tf,
        "relationships": relationships,
        "forecasts": {"outlook": None}, "live": None,
    }


def _conflict_situation():
    """The audit's 23:26 shape, rebuilt from the live schema:
    D1/H4/H1 up, M15/M5 down, H1->M5 conflicting (opposing
    trend phases, the faster move broke the slower defended
    swing).  As-of 2026-09-16 08:15 UTC (the slice's decision
    instant)."""
    per_tf = {
        "D1": _tf_state(bias=1, last_close="2026-09-15T00:00:00+00:00"),
        "H4": _tf_state(bias=1, last_close="2026-09-16T08:00:00+00:00"),
        "H1": _tf_state(bias=1, last_close="2026-09-16T08:00:00+00:00"),
        "M30": _tf_state(bias=0, last_close="2026-09-16T08:00:00+00:00",
                         structure_phase="range"),
        "M15": _tf_state(bias=-1, last_close="2026-09-16T08:15:00+00:00"),
        "M5": _tf_state(bias=-1, last_close="2026-09-16T08:15:00+00:00"),
    }
    relationships = [
        _rel("D1", "H4", "aligned", bias_h=1, bias_l=1),
        _rel("D1", "H1", "aligned", bias_h=1, bias_l=1),
        _rel("H4", "H1", "aligned", bias_h=1, bias_l=1),
        _rel("H4", "M15", "correcting", bias_h=1, bias_l=-1,
             phase_l="range"),
        _rel("H1", "M15", "correcting", bias_h=1, bias_l=-1,
             phase_l="range"),
        _rel("H1", "M5", "conflicting", bias_h=1, bias_l=-1,
             broken=True),
        _rel("M15", "M5", "aligned", bias_h=-1, bias_l=-1),
    ]
    return _situation(per_tf=per_tf, relationships=relationships)


def _snapshot(**kw):
    kw.setdefault("as_of", "2026-09-16T08:15:00+00:00")
    kw.setdefault("direction", -1)
    kw.setdefault("playbook", "qm_m5")
    kw.setdefault("role_map", role_map_for_playbook("qm_m5"))
    return build_market_context_snapshot(_conflict_situation(), **kw)


def _short_candidate(**kw):
    base = {"direction": -1, "entry": 3900.0, "stop": 3910.0,
            "targets": [3880.0], "score": 72.0,
            "asymmetry_score": 72.0, "sleeve_base_score": 60.0,
            "score_components": None, "factors": [], "index": 5}
    base.update(kw)
    return base


def _down_frame():
    """An M5 frame whose reaction answers SHORT: a 5-point leg
    down (2.5 ATR) with closes accepted below the entry."""
    return core._frame([3900.0] * 17 + [3899.0, 3897.0, 3895.0])


# ------------------------------------------------------------ role maps
def test_role_map_matches_slice_for_all_playbooks():
    """The live engine's role map IS the slice's role map: the
    same derivation from the same registry spec, for every
    registered playbook.  A drift between the two is a bug in
    one of them — this test names it."""
    from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
    from goldenswing.intelligence.playbooks import (
        role_map_for as slice_role_map_for,
    )
    for name in PLAYBOOK_NAMES:
        live = role_map_for_playbook(name)
        sliced = slice_role_map_for(name).as_dict()
        assert live == sliced, f"role map drift for {name}: {live} != {sliced}"


def test_role_map_unknown_playbook_raises():
    with pytest.raises(ValueError):
        role_map_for_playbook("no_such_playbook")


# ------------------------------------------------------------ snapshot
def test_snapshot_versioned_and_timestamp_aligned():
    snap = _snapshot()
    assert snap["version"] == MARKET_CONTEXT_VERSION
    assert snap["situation_id"] == "sit-test-1"
    assert snap["as_of"] == "2026-09-16T08:15:00+00:00"
    # Every included bar timestamp is at or before as_of.
    assert snap["max_bar_ts"] <= snap["as_of"]
    assert snap["excluded_tfs"] == []
    for tf, digest in snap["per_tf"].items():
        assert digest["bar_timestamp"] <= snap["as_of"], tf


def test_snapshot_excludes_bars_after_as_of():
    sit = _conflict_situation()
    sit["per_tf"]["M5"] = _tf_state(
        bias=-1, last_close="2026-09-16T08:20:00+00:00")
    snap = build_market_context_snapshot(
        sit, as_of="2026-09-16T08:15:00+00:00", direction=-1,
        playbook="qm_m5",
        role_map=role_map_for_playbook("qm_m5"))
    assert "M5" in snap["excluded_tfs"]
    assert snap["per_tf"]["M5"] is None
    assert snap["max_bar_ts"] <= snap["as_of"]


def test_snapshot_bias_and_agreement_from_states():
    snap = _snapshot()
    assert snap["bias_d1"] == 1
    assert snap["bias_h4"] == 1
    # Per-TF biases: D1/H4/H1 up, M15/M5 down, M30 flat.
    assert snap["tf_agreement"]["majority"] == 1
    assert snap["tf_agreement"]["agree"] == ["M15", "M5"]
    assert snap["tf_agreement"]["conflict"] == ["D1", "H4", "H1"]
    assert snap["tf_agreement"]["absent"] == ["M30"]
    # Confluence from the directional relationships: the only
    # pair bearing WITH the SHORT candidate is M15->M5 aligned,
    # and >= 2 pairs bear against it — symmetric confluence
    # (2026-12-12) votes LONG against the candidate.
    assert snap["confluence"]["score"] == 1
    assert snap["confluence"]["direction"] == 1
    assert snap["confluence"]["pieces"] == ["rel:M15->M5:aligned"]


def test_snapshot_without_situation_is_none():
    assert build_market_context_snapshot(
        None, as_of="2026-09-16T08:15:00+00:00") is None


# ------------------------------------------------------------ usage record
def test_usage_classifies_every_relationship():
    snap = _snapshot()
    use = classify_context_use(
        snap, role_map=snap["role_map"], direction=-1,
        aggregates_source="snapshot")
    by_pair = {(u["htf"], u["ltf"]): u for u in use}
    assert len(use) == 7
    # H1->M5 conflicting is USED: M5 is qm_m5's formation /
    # trigger / entry / management / invalidation clock.
    h1_m5 = by_pair[("H1", "M5")]
    assert h1_m5["status"] == "used"
    assert h1_m5["kind"] == "conflicting"
    assert h1_m5["bearing"] == 0  # contested — named, not a vote
    assert "conflicting" in h1_m5["reason"]
    # D1->H1 touches no qm_m5 role clock: irrelevant.
    assert by_pair[("D1", "H1")]["status"] == "irrelevant"
    # M15->M5 aligned bears WITH the SHORT candidate.
    assert by_pair[("M15", "M5")]["status"] == "used"
    assert by_pair[("M15", "M5")]["bearing"] == -1


def test_usage_ignored_when_reader_supplies_aggregates():
    snap = _snapshot()
    use = classify_context_use(
        snap, role_map=snap["role_map"], direction=-1,
        aggregates_source="reader")
    assert all(u["status"] == "ignored" for u in use)
    assert all("reader" in u["reason"] for u in use)


def test_usage_ignored_without_role_map():
    snap = _snapshot()
    use = classify_context_use(
        snap, role_map=None, direction=-1,
        aggregates_source="snapshot")
    assert all(u["status"] == "ignored" for u in use)
    assert all("role map" in u["reason"] for u in use)


def test_usage_ignores_non_directional_kinds():
    snap = _snapshot()
    snap["relationships"] = [
        _rel("H1", "M5", "independent", bias_h=1, bias_l=-1),
        _rel("M15", "M5", "transitioning", bias_h=-1, bias_l=-1),
        dict(_rel("H4", "M15", "aligned", bias_h=1, bias_l=1),
             kind=None, reason="insufficient_state"),
    ]
    use = classify_context_use(
        snap, role_map=snap["role_map"], direction=-1,
        aggregates_source="snapshot")
    by_pair = {(u["htf"], u["ltf"]): u for u in use}
    assert by_pair[("H1", "M5")]["status"] == "ignored"
    assert by_pair[("M15", "M5")]["status"] == "ignored"
    assert by_pair[("H4", "M15")]["status"] == "ignored"
    assert "insufficient" in by_pair[("H4", "M15")]["reason"]


# ------------------------------------------------------------ judgment
def _judge_with_snapshot(*, candidate=None, evidence=None,
                         frames=None, entry_tf="M5", reader=None,
                         snapshot=None):
    ev = evidence or core._evidence(
        observed={"entry": 3900.0, "stop": 3910.0, "stop_dist": 10.0,
                  "bias_d1": -1, "bias_h4": -1,
                  "session_bucket": "overlap"},
        inferred={"score_total": 72.0, "score_flipped": False,
                  "regime": "clean_trend", "posture": "TREND_PULLBACK",
                  "journey_state": "with_journey", "room_r": 2.0})
    if snapshot is not None:
        ev = dict(ev)
        ev["market_context"] = snapshot
    structure = measure_decision_structure(
        candidate=candidate or _short_candidate(), evidence=ev,
        context=core._TREND_CTX, frames=frames, entry_tf=entry_tf,
        decision=core._decision(), reader=reader)
    return structure, verdict_from_structure(
        structure, candidate or _short_candidate())


def test_bias_from_snapshot_overrides_observed():
    snap = _snapshot()
    structure, _ = _judge_with_snapshot(snapshot=snap)
    # Observed said -1/-1; the snapshot's D1/H4 (+1/+1) win.
    assert structure.bias_d1 == 1
    assert structure.bias_h4 == 1
    assert structure.market_context["bias_d1_source"] == "snapshot"
    assert structure.market_context["bias_h4_source"] == "snapshot"


def test_bias_falls_back_to_observed_without_snapshot():
    structure, _ = _judge_with_snapshot(snapshot=None)
    assert structure.bias_d1 == -1
    assert structure.bias_h4 == -1
    assert structure.market_context is None


def test_aggregates_from_snapshot_when_reader_absent():
    snap = _snapshot()
    structure, _ = _judge_with_snapshot(
        snapshot=snap, frames={"M5": _down_frame()})
    assert structure.tf_agreement["majority"] == 1
    assert structure.tf_agreement["agree"] == ["M15", "M5"]
    assert structure.confluence["score"] == 1
    assert structure.market_context["tf_agreement_source"] == "snapshot"
    assert structure.market_context["confluence_source"] == "snapshot"
    # The snapshot's majority joins the reads as a measured read.
    assert ("tf_agreement", 1) in [
        (r[0], r[1]) for r in structure.reads]


def test_reader_wins_over_snapshot():
    snap = _snapshot()
    reader = {
        "chart_reads": {},
        "tf_agreement": {"agree": ["M5"], "conflict": [],
                         "absent": [], "majority": -1,
                         "note": "reader majority SHORT"},
        "confluence": {"direction": -1, "score": 2,
                       "pieces": ["trendline:M5", "fresh_zone"],
                       "note": "reader confluence SHORT"},
    }
    structure, _ = _judge_with_snapshot(
        snapshot=snap, frames={"M5": _down_frame()}, reader=reader)
    assert structure.tf_agreement["majority"] == -1
    assert structure.tf_agreement["note"] == "reader majority SHORT"
    assert structure.confluence["direction"] == -1
    assert structure.market_context["tf_agreement_source"] == "reader"
    assert structure.market_context["confluence_source"] == "reader"
    # Exactly one source fed the verdict — the snapshot's
    # relationships are recorded as ignored, not double-counted.
    assert all(u["status"] == "ignored"
               for u in structure.market_context["use"])


def test_h1_m5_conflict_visible_to_qm_m5():
    """The audit's case, rebuilt: H1/M5 conflicting, and the QM
    M5 judgment record carries the conflict, names it, and says
    what it did with it.  Symmetric confluence (2026-12-12)
    now votes LONG against the SHORT candidate, so the reads
    split and the verdict abstains through the support rules —
    disagreement is evidence with weight, not a veto switch."""
    snap = _snapshot()
    structure, verdict = _judge_with_snapshot(
        snapshot=snap, frames={"M5": _down_frame()})
    assert verdict["decision"] == "abstain"
    mc = structure.market_context
    assert mc is not None
    assert mc["version"] == MARKET_CONTEXT_VERSION
    assert mc["situation_id"] == "sit-test-1"
    use = {(u["htf"], u["ltf"]): u for u in mc["use"]}
    h1_m5 = use[("H1", "M5")]
    assert h1_m5["status"] == "used"
    assert h1_m5["kind"] == "conflicting"
    assert "H1" in h1_m5["reason"] and "M5" in h1_m5["reason"]
    # The record's own top level carries the context too.
    assert verdict["market_state"]["bias_d1"] == 1
    assert verdict["market_state"]["bias_h4"] == 1
    assert verdict["market_state"]["market_context"][
        "tf_agreement_source"] == "snapshot"
    assert "H1->M5" in verdict["market_state"]["market_context"][
        "used"]
    # tf_agreement / confluence are populated, never empty.
    assert structure.tf_agreement != {}
    assert structure.confluence != {}
    assert structure.to_dict()["tf_agreement"] != {}
    assert structure.to_dict()["confluence"] != {}


def test_conflict_can_abstain_through_evidence_not_veto():
    """The same conflict, but the evidence supports the other
    side: the verdict abstains through the normal support rules
    (the candidate fights the measured direction) — the context
    is real evidence, and it abstains as evidence, never as a
    veto switch."""
    snap = _snapshot()
    # A LONG candidate whose M5 reaction answers SHORT.
    structure, verdict = _judge_with_snapshot(
        candidate=_short_candidate(direction=1, entry=3900.0,
                                   stop=3890.0, targets=[3920.0]),
        snapshot=snap, frames={"M5": _down_frame()})
    assert verdict["decision"] == "abstain"
    assert ("fights the measured direction" in verdict["reason"]
            or "split evenly" in verdict["reason"])
    mc = structure.market_context
    use = {(u["htf"], u["ltf"]): u for u in mc["use"]}
    assert use[("H1", "M5")]["status"] == "used"


# ------------------------------------------------------------ calibration
def test_confidence_never_silent_one():
    """The audit's 1.0: a take whose measured reads all agree
    must not read as certainty.  The read-share is capped at
    the named, conservative cap, and the record says so."""
    assert CONFIDENCE_UNCALIBRATED_CAP == 0.75
    snap = _snapshot()
    _, verdict = _judge_with_snapshot(
        snapshot=snap, frames={"M5": _down_frame()})
    # Symmetric confluence votes against, reads split 3-3:
    # abstain; no supported scenario, confidence 0.0, never 1.0.
    assert verdict["decision"] == "abstain"
    assert verdict["confidence"] == 0.0
    assert "uncalibrated" in verdict["confidence_basis"]
    assert "0.75" in verdict["confidence_basis"]


def test_confidence_cap_binds_at_full_agreement():
    """All measured reads agree: the share is 1.0, the reported
    confidence is the cap — never a silent 1.0."""
    up = core._frame([3900.0] * 17 + [3901.0, 3903.0, 3905.0])
    verdict = core._judge(frames={"H1": up}, entry_tf="H1")
    assert verdict["decision"] == "take"
    structure = measure_decision_structure(
        candidate=core._candidate(), evidence=core._evidence(),
        context=core._TREND_CTX, frames={"H1": up}, entry_tf="H1",
        decision=core._decision())
    agreeing = len(structure.reads_for(verdict["direction"]))
    present = len(structure.reads)
    assert present > 0 and agreeing == present  # full agreement
    assert verdict["confidence"] == pytest.approx(
        CONFIDENCE_UNCALIBRATED_CAP)
    assert verdict["confidence"] < 1.0
    assert "capped" in verdict["confidence_basis"]


def test_expected_r_basis_named():
    _, verdict = _judge_with_snapshot(
        snapshot=_snapshot(), frames={"M5": _down_frame()})
    assert verdict["expected_r"] == pytest.approx(2.0)
    assert "geometric" in verdict["expected_r_basis"]
    assert "not a calibrated expectation" in verdict["expected_r_basis"]


def test_no_snapshot_judgment_keeps_decision_and_reads():
    """Without a snapshot the verdict's decision and reads are
    exactly as before — only the confidence cap and the basis
    fields are new (the cap is the mandated change)."""
    up = core._frame([3900.0] * 17 + [3901.0, 3903.0, 3905.0])
    verdict = core._judge(frames={"H1": up}, entry_tf="H1")
    assert verdict["decision"] == "take"
    assert "market_context" not in verdict["structure"]
    assert "market_context" not in verdict["market_state"]
    assert verdict["confidence_basis"]
    assert verdict["expected_r_basis"]


def test_timestamp_as_of_is_string_and_alignment_runs():
    """The live path passes _evaluation_now(), a pandas
    Timestamp, as as_of.  The snapshot must store it as an ISO
    string (JSON-native — the Go rung reads the JSON request,
    so a raw Timestamp on the Python side is a strict-mode
    mismatch), AND the timestamp-alignment exclusion must run
    on it: a TF state whose bar closed after as_of is excluded
    and named.  Before this fix a Timestamp read as unparseable
    (as_of_dt None), so no TF was ever excluded on the live
    path."""
    import pandas as pd

    as_of = pd.Timestamp("2026-09-16T08:15:00Z", tz="UTC")
    snap = build_market_context_snapshot(
        _conflict_situation(), as_of=as_of, direction=-1,
        playbook="qm_m5", role_map=role_map_for_playbook("qm_m5"))
    assert isinstance(snap["as_of"], str)
    assert snap["as_of"] == as_of.isoformat()
    # The conflict situation's M15/M5 bars close AT as_of (kept);
    # move as_of 5 minutes earlier and they fall after it.
    early = pd.Timestamp("2026-09-16T08:10:00Z", tz="UTC")
    snap_early = build_market_context_snapshot(
        _conflict_situation(), as_of=early, direction=-1,
        playbook="qm_m5", role_map=role_map_for_playbook("qm_m5"))
    assert snap_early["as_of"] == early.isoformat()
    assert "M15" in snap_early["excluded_tfs"]
    assert "M5" in snap_early["excluded_tfs"]
    assert snap_early["per_tf"]["M15"] is None
    assert snap_early["per_tf"]["M5"] is None
    # ... while the earlier bars stay in.
    assert snap_early["per_tf"]["H1"] is not None
