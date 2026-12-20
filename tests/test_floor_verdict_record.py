"""Below-floor / hard-line verdict ON the record (round 5).

Round-4 find: below-floor and hard-line evidence rode the
journal note and the judgment evidence, but the signal record
itself carried ``reason: ""``; a geometry-floor refusal on the
trigger path wrote no signal record at all, and on the order
path it classified as ``gate.solvency`` with a generic reason.
The journal must explain itself: reason code + plain-words
line + the numbers that refused it (invalidation/ATR,
target/ATR vs their floors), on every record kind that can
carry a floor refusal — signal, evaluation, candidate — and
in the assessment render.  Clean passes and other refusals
are unchanged.
"""
from types import SimpleNamespace

import pytest
from test_signal_log import _drive, _FakeScore, _runner, _StubEngine, _StubPlaybook

from goldenswing.execution.clarity import leg_plain, plain_reason
from goldenswing.execution.geometry_floor import (
    assess_geometry,
    floor_verdict_block,
    floor_verdict_line,
)
from goldenswing.execution.learning import TradeJournal
from goldenswing.execution.signal_log import log_signal, summarize_signals

LIVE = {"entry": 3683.44, "invalidation": 3682.53,
        "targets": [3689.64], "direction": 1, "atr": 12.89}


def test_verdict_block_carries_code_line_and_both_numbers():
    geo = assess_geometry(**LIVE)
    block = floor_verdict_block(geo)
    assert block["reason_code"] == "risk.geometry"
    assert block["verdict"] == "refused"
    # Both legs measured even though invalidation tripped first.
    assert block["invalidation_atr"] == pytest.approx(0.91 / 12.89)
    assert block["target_atr"] == pytest.approx(6.20 / 12.89)
    assert block["floors"] == {"invalidation_atr": 0.30,
                                "target_atr": 1.00}
    line = block["line"]
    assert line.startswith("Refused — geometry floor:")
    assert "invalidation 0.07x ATR (floor 0.30x ATR)" in line
    assert "target 0.48x ATR (floor 1.00x ATR)" in line
    assert "(risk.geometry)" in line
    assert floor_verdict_line(geo) == line


def test_log_signal_floor_refusal_never_empty_reason(tmp_path):
    journal = TradeJournal(tmp_path / "j.jsonl")
    block = floor_verdict_block(assess_geometry(**LIVE))
    rec = log_signal(journal, signal_id="s1", playbook="inversion",
                     direction=1, score=80.0, decision="gated",
                     floor_verdict=block)
    assert rec["reason"] == block["line"] != ""
    assert rec["reason_code"] == "risk.geometry"
    assert rec["floor_verdict"]["target_atr"] == pytest.approx(
        6.20 / 12.89)
    summary = summarize_signals(journal.records())
    assert summary["by_reason_code"] == {"risk.geometry": 1}


def test_log_signal_other_refusal_unchanged(tmp_path):
    journal = TradeJournal(tmp_path / "j.jsonl")
    rec = log_signal(journal, signal_id="s2", playbook="pb",
                     direction=1, score=80.0, decision="gated",
                     reason="hierarchy: h4_zone")
    assert rec["reason"] == "hierarchy: h4_zone"
    assert "reason_code" not in rec
    assert "floor_verdict" not in rec


def test_plain_words_for_geometry_code_and_leg():
    assert "inside one normal bar" in plain_reason("risk.geometry")
    assert "geometry floor" in leg_plain("geometry_floor")


class _ThinPlaybook:
    """Noise geometry: invalidation 0.01x ATR, target 0.10x."""

    name = "fvg_midline"

    def live_signal(self, states, t, df=None):
        return [SimpleNamespace(
            direction=1, score=80.0, entry_ref=2000.0,
            invalidation=1999.9, targets=[2001.0], atr=10.0,
            index=t, factors=["stub"])]


def test_trigger_geometry_refusal_writes_signal_and_eval(tmp_path):
    runner, h1 = _runner(tmp_path)
    recs = _drive(runner, h1, _ThinPlaybook(), _StubEngine())
    assert len(recs) == 1
    rec = recs[0]
    assert rec["decision"] == "gated"
    assert rec["reason_code"] == "risk.geometry"
    assert rec["reason"].startswith("Refused — geometry floor:")
    fv = rec["floor_verdict"]
    assert fv["invalidation_atr"] == pytest.approx(0.01)
    assert fv["target_atr"] == pytest.approx(0.10)
    assert fv["floors"]["invalidation_atr"] == 0.30
    assert runner.executor.orders == []
    # Evaluation + candidate records carry the same verdict,
    # and the rendered assessment shows it with its numbers.
    evals = [r for r in runner.journal.records()
             if r.get("type") == "evaluation"
             and r.get("reason_code") == "risk.geometry"]
    assert len(evals) == 1
    ev = evals[0]
    assert ev["floor_verdict"]["invalidation_atr"] == \
        pytest.approx(0.01)
    assert ev["decision"]["floor_verdict"]["target_atr"] == \
        pytest.approx(0.10)
    assert ev["candidate"]["floor_verdict"]["reason_code"] == \
        "risk.geometry"
    assert "Refused — geometry floor" in ev["reason"]
    assert "Floor verdict:" in ev["assessment_text"]
    assert "0.01x ATR (floor 0.30x)" in ev["assessment_text"]
    assert "0.10x ATR (floor 1.00x)" in ev["assessment_text"]
    # /status leg: its own name, not "other".
    assert runner._blocked_leg_counts.get("geometry_floor") == 1


def test_below_floor_accepted_record_carries_verdict(tmp_path):
    runner, h1 = _runner(tmp_path)
    zone_d = {"bottom": 1995.0, "top": 2005.0, "tier": "MINOR",
              "lifecycle": "tested", "touches": 1,
              "status": "active", "score": 40.0,
              "armed_band": True}
    recs = _drive(runner, h1, _StubPlaybook("fvg_midline", 40.0),
                  _StubEngine(), zone_d=zone_d)
    assert len(recs) == 1
    rec = recs[0]
    assert rec["decision"] == "accepted"  # evidence, not a veto
    assert rec["reason"] != ""
    assert "Below the asymmetry floor" in rec["reason"]
    assert "weighed as evidence, not a veto" in rec["reason"]
    fv = rec["floor_verdict"]
    assert fv["verdict"] == "below_floor_evidence"
    assert rec["reason_code"] in ("floor.total", "floor.component")
    assert fv["asymmetry_floor"]["total"] < \
        fv["asymmetry_floor"]["floor"] or \
        fv["asymmetry_floor"]["location"] < \
        fv["asymmetry_floor"]["min_location"]
    # Geometry numbers ride along (stub: 1.00x / 3.00x, passed).
    assert fv["geometry"]["verdict"] == "passed"
    assert fv["geometry"]["invalidation_atr"] == pytest.approx(1.0)
    assert fv["geometry"]["target_atr"] == pytest.approx(3.0)


def test_hard_line_evidence_on_accepted_record(tmp_path):
    runner, h1 = _runner(tmp_path)
    runner._score_for = lambda **kw: _FakeScore()
    recs = _drive(
        runner, h1, _StubPlaybook("fvg_midline", 80.0),
        _StubEngine(gate=(False, "hierarchy: h4_zone")))
    assert len(recs) == 1
    rec = recs[0]
    assert rec["decision"] == "accepted"
    assert "Hard line hard_line: hierarchy: h4_zone" in rec["reason"]
    assert "weighed as evidence, not a veto" in rec["reason"]
    fv = rec["floor_verdict"]
    assert fv["hard_lines"][0]["check"] == "hard_line"
    assert fv["hard_lines"][0]["ok"] is False


def test_clean_pass_record_unchanged(tmp_path):
    runner, h1 = _runner(tmp_path)
    runner._score_for = lambda **kw: _FakeScore()
    recs = _drive(runner, h1, _StubPlaybook("fvg_midline", 80.0),
                  _StubEngine())
    assert len(recs) == 1
    rec = recs[0]
    assert rec["decision"] == "accepted"
    assert rec["reason"] == ""
    assert "floor_verdict" not in rec
    assert "reason_code" not in rec
    assert len(runner.executor.orders) == 1


def test_order_outcome_geometry_is_not_solvency(tmp_path):
    runner, _h1 = _runner(tmp_path)
    pre = runner._order_snapshot({})
    outcome, code = runner._order_outcome(
        {"gate_geometry": 1}, pre, holding=False)
    assert outcome == "refused_in_order_path"
    assert code == "risk.geometry"


def test_emit_eval_stamps_stashed_verdict_on_every_kind(tmp_path):
    runner, _h1 = _runner(tmp_path)
    block = floor_verdict_block(assess_geometry(**LIVE))
    runner._last_geometry_refusal = {
        "playbook": "inversion", "block": block}
    rec = runner._emit_eval(
        playbook="inversion", evaluation_clock="m15_close",
        intended_tf="M15", actual_input_tf="M15",
        outcome="candidate_emitted", reason_code="risk.geometry",
        reason="desk LOW RISK candidate proposed; order "
               "outcome: refused_in_order_path",
        candidate={"direction": 1, "entry": 3683.44,
                   "stop": 3682.53, "targets": [3689.64]},
        decision={"result": "refused",
                  "reason_code": "risk.geometry",
                  "reason": "order outcome: refused_in_order_path",
                  "order_result": "refused_in_order_path"},
        evidence={"route": "inversion_native"},
        source="test")
    assert rec["floor_verdict"] == block
    assert rec["decision"]["floor_verdict"] == block
    assert rec["candidate"]["floor_verdict"] == block
    assert rec["assessment"]["floor_verdict"] == block
    assert "Refused — geometry floor" in rec["reason"]
    assert "invalidation 0.07x ATR" in rec["assessment_text"]
    assert "Floor verdict:" in rec["assessment_text"]


def test_emit_eval_other_refusal_unchanged(tmp_path):
    runner, _h1 = _runner(tmp_path)
    rec = runner._emit_eval(
        playbook="inversion", evaluation_clock="m15_close",
        intended_tf="M15", actual_input_tf="M15",
        outcome="candidate_emitted", reason_code="gate.solvency",
        reason="decision-stage solvency: margin",
        candidate={"direction": 1, "entry": 3683.44,
                   "stop": 3682.53, "targets": [3689.64]},
        decision={"result": "refused",
                  "reason_code": "gate.solvency",
                  "reason": "decision-stage solvency: margin",
                  "order_result": "not_attempted"},
        evidence={"route": "inversion_native"},
        source="test")
    assert "floor_verdict" not in rec
    assert "floor_verdict" not in rec["decision"]
    assert "floor_verdict" not in rec["candidate"]
    assert rec["reason"] == "decision-stage solvency: margin"


def test_honest_sk_codes_render_provider_dress_still_scrubbed():
    # Battery63b: the census10c dotted provider shape read
    # "sk.geometry" inside risk.geometry (and desk.* codes)
    # as a token, scrubbing the floor-verdict line, the
    # reason and the reason code from the assessment.
    from goldenswing.execution.assessment_render import _clean_text
    for code in ("risk.geometry", "risk.friction",
                 "desk.conflict_lost", "desk.hold"):
        assert _clean_text(code, "FB", 256) == code
    mark = "ZQXMARKER0123456789"
    for shape in (f"sk-proj-{mark}", f"xsk-proj-{mark}",
                  f"sk_proj_{mark}", f"sk.proj.{mark}",
                  f"xsk.proj.{mark}", f"sk.{mark}",
                  f"xsk.live.{mark}", f"sk_live_{mark}"):
        assert _clean_text(shape, "FB", 256) == "FB", shape
