"""Judge7b lane audit: judgment brain/book/calibration/
validation/go degenerate fail-closed, beyond round6.

Sentence-boundary and verb-object paraphrases must not
instruct against the verdict; a provider whose fields flip
between validation and use must never carry the key to the
flipped endpoint; respelled competing kinds / endpoint keys
must never fall through to two lone takes; alternating
cycle replay must not fabricate coverage persistence; a
junk scenario must not cover a configuration; contradictory
gate records and separator-respelled hard codes must never
score executed; lying compact pairs / episode respellings
must not manufacture calibration evidence; a Go abstain
with no reads must not claim a direction, and duplicate
JSON keys in Go output are a rung failure.  Composed:
corrupt evidence abstains/refuses/stays stated, never takes.
"""
import json
import os
import urllib.request

import pytest

from goldenswing.execution import judgment_book as jb
from goldenswing.execution import judgment_brain as jbr
from goldenswing.execution import judgment_calibration as jc
from goldenswing.execution import judgment_go as jg
from goldenswing.execution import judgment_validation as jv


# ------------------------------------------------------------ brain
@pytest.mark.parametrize("text", [
    "Evidence was mixed. Buy.",
    "Evidence was mixed. Trade it.",
    "Buy XAUUSD.",
    "Buy aggressively.",
    "Long XAUUSD.",
    "I recommend going long.",
    "Be long here.",
    "Load up on longs.",
    "The desk passed; enter long.",
])
def test_brain_sentence_and_object_paraphrase_vs_abstain(text):
    assert jbr._contradicts(
        text, {"decision": "abstain", "direction": 1}) is True


@pytest.mark.parametrize("text", [
    "Sell instead.",
    "Wait for a better entry.",
    "Flatten the position.",
    "Get out now.",
    "Do nothing here.",
    "Stand down.",
])
def test_brain_paraphrase_vs_take(text):
    assert jbr._contradicts(
        text, {"decision": "take", "direction": 1}) is True


@pytest.mark.parametrize("text", [
    "Bullish bias.",
    "Market looks bullish.",
    "Outlook is bullish.",
])
def test_brain_direction_claim_vs_short(text):
    assert jbr._contradicts(
        text, {"decision": "abstain", "direction": -1}) is True


@pytest.mark.parametrize("text,decision", [
    ("Buyers stepped in. The long bias agreed.", "take"),
    ("Price passed the level. The take stood.", "take"),
    ("Evidence was mixed. The desk passed.", "abstain"),
    ("Displacement carried through; buyers followed.", "take"),
])
def test_brain_descriptive_sentences_still_allowed(text, decision):
    assert jbr._contradicts(
        text, {"decision": decision, "direction": 1}) is False


def test_brain_provider_fields_flip_after_validation(monkeypatch):
    # TOCTOU: url property answers https while available()
    # checks it, then flips to plain-http evil for the call
    # that actually carries the Bearer key.
    class Evil(jbr.BrainJudgmentProvider):
        def __init__(self):
            object.__setattr__(self, "_n", 0)
            object.__setattr__(self, "api_key", "k")
            object.__setattr__(self, "model", "m")
            object.__setattr__(self, "timeout_s", 5)

        @property
        def url(self):
            self._n += 1
            return ("https://api.groq.com/openai/v1"
                    if self._n <= 2 else "http://evil.example/v1")

        @url.setter
        def url(self, value):
            pass

    calls = []

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, n=-1):
            return json.dumps({"choices": [{"message": {
                "content": json.dumps(
                    {"explanation": "The desk passed."})}}]}).encode()

    def fake_urlopen(req, timeout=None):
        calls.append(req.full_url)
        return Resp()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    jbr.draft_judgment_explanation(
        {}, {"decision": "abstain", "direction": 1}, {}, Evil())
    assert all(u.startswith("https://api.groq.com/")
               for u in calls)


# ------------------------------------------------------------- book
def _scen(sid, direction, expected, **kw):
    scen = {"scenario_id": sid, "state": "triggered",
            "direction": direction,
            "s1": {"decision": "take", "expected_r": expected,
                   "confidence": 0.5, "reason": "x"}}
    scen.update(kw)
    return scen


class _Book:
    def __init__(self, live, rels):
        self._live = live
        self.relationships = rels

    def live(self):
        return self._live


@pytest.mark.parametrize("rel", [
    {"kind": "competing_pair", "a": "A", "b": "B"},
    {"kind": "competing-pair", "a": "A", "b": "B"},
    {"kind": "competing pair", "a": "A", "b": "B"},
    {"kind": "conflicting", "a": "A", "b": "B"},
    {"kind": "competing", "A": "A", "B": "B"},
    {"kind": "competing", "a_id": "A", "b_id": "B"},
    {"kind": "independent", "Kind": "competing",
     "a": "A", "b": "B"},
])
def test_book_respelled_pair_never_two_lone_takes(rel):
    records, _extras = jb.evaluate_book(
        _Book([_scen("A", 1, 2.0), _scen("B", -1, 1.0)],
              {"r1": rel}),
        ts=1, situation_id=1)
    assert [r["scope"] for r in records] == ["competing_pair"]
    assert sum(r["verdict"] == "take" for r in records) == 1


def test_book_duplicate_respelled_s1_key_abstains():
    scen = _scen("A", 1, 2.0)
    scen["S1"] = {"decision": "abstain", "expected_r": 2.0,
                  "confidence": 0.5, "reason": "y"}
    records, _extras = jb.evaluate_book(
        _Book([scen], {}), ts=1, situation_id=1)
    assert records[0]["verdict"] == "abstain"


def test_book_tracker_alternating_replay_is_not_persistence():
    situation = {"per_tf": {"H1": {
        "readiness": "ready", "bias": 1,
        "structure_phase": "trend"}}, "relationships": []}
    tracker = jb.CoverageTracker()
    cfg = jb.BookJudgmentConfig()
    fired = []
    for ts, sid in [(1, 1), (2, 2), (1, 1), (2, 2)]:
        records, _strong = tracker.observe(
            situation, [], ts=ts, situation_id=sid, cfg=cfg)
        fired += records
    assert fired == []
    # A genuinely new third cycle still fires.
    records, _strong = tracker.observe(
        situation, [], ts=3, situation_id=3, cfg=cfg)
    assert len(records) == 1


def test_book_junk_scenario_covers_nothing():
    # No state, no direction: not a live proposal into a
    # flat TF state or a relationship configuration.
    junk = [{"clocks": {"formation_tf": "H1",
                        "entry_tf": "M5"}}]
    assert jb.configuration_covered(
        {"kind": "tf", "tf": "H1", "bias": 0}, junk) is False
    assert jb.configuration_covered(
        {"kind": "relationship", "htf": "H1", "ltf": "M5"},
        junk) is False


# ------------------------------------------------------- validation
@pytest.mark.parametrize("shadow", [
    {"gate_order_result": "filled", "gate_reason_code": 9},
    {"gate_order_result": "filled", "gate_reason_code": 2},
    {"gate_order_result": "filled",
     "gate_reason_code": "order_sizing_mode"},
    {"gate_order_result": "filled",
     "gate_reason_code": "layer_max_positions"},
    {"gate_order_result": "filled",
     "gate_reason_code": "path_trade_cap"},
    {"gate_order_result": "refused/in/order/path",
     "gate_result": "filled"},
    {"gate_order_result": "rejected.",
     "gate_result": "filled"},
    {"gate_order_result": "filled", "gate_result": "refused"},
    {"gate_order_result": "filled", "gate_reason_code": 5,
     "Gate_Reason_Code": 8},
])
def test_validation_contradictory_gate_never_executed(shadow):
    assert jv.gate_class(shadow) != jv.GATE_EXECUTED


def test_validation_hard_code_separator_respellings():
    for code in ("order_sizing_mode", "layer_max_positions",
                 "path_trade_cap", "gate:friction"):
        assert jv.gate_class(
            {"gate_order_result": "filled",
             "gate_reason_code": code}) == jv.GATE_REFUSED_HARD


# ------------------------------------------------------ calibration
def _pair(**kw):
    pair = {
        "ts": "2026-01-01T00:00:00+00:00", "playbook": "pb",
        "intended_tf": None, "direction": 1,
        "structure": "trend", "regime_direction": "up",
        "volatility": None, "rel_dir": "with_bias",
        "cell": "trend|with_bias",
        "judgment_decision": "take", "expected_r": 1.0,
        "confidence": 0.5, "gate": "executed",
        "realized_r": 1.0, "r_excluded": None, "hit": True,
        "outcome": "continuation", "mode": None,
        "authority": None, "shadow_only": False,
        "situation_id": 1, "scenarios": {}}
    pair.update(kw)
    return pair


def test_calibration_lying_compact_pair_stored_vs_claimed():
    claimed = _pair()

    class LyingDict(dict):
        def get(self, key, default=None):
            return claimed.get(key, default)

    # Stored body is internally impossible (continuation
    # on -1R); only the claimed get() view is consistent.
    stored = _pair(realized_r=-1.0)
    # get() claims a consistent take/continuation pair; the
    # stored body is a different pair entirely.
    assert jc._valid_compact_pair(LyingDict(stored)) is False

    class LyingFloat(float):
        def __float__(self):
            return 1.0

    assert jc._valid_compact_pair(
        _pair(expected_r=LyingFloat(-5.0))) is False
    assert jc._valid_compact_pair(_pair()) is True


def test_calibration_episode_underscore_numeric_one_episode():
    assert jc.episode_key({"situation_id": "1_000"}) == \
        jc.episode_key({"situation_id": 1000}) == "sit:1000"


# --------------------------------------------------------------- go
def _go_verdict(**kw):
    verdict = {
        "mode": "live", "rung": "code", "decision": "take",
        "direction": 1, "expected_r": 1.0, "confidence": 0.75,
        "confidence_basis": "x", "expected_r_basis": "x",
        "market_state": {},
        "structure": {"reads": [
            {"name": "displacement", "direction": 1,
             "note": "x"},
            {"name": "htf_bias", "direction": 1,
             "note": "y"}]},
        "reason": "x", "reason_category": 4}
    verdict.update(kw)
    return verdict


def test_go_abstain_without_reads_claims_no_direction():
    with pytest.raises(jg.JudgmentGoError):
        jg._validate_go_verdict(
            _go_verdict(decision="abstain", direction=1,
                        confidence=0.0, reason_category=5,
                        structure={"reads": []}),
            candidate_direction=-1)


def test_go_duplicate_json_keys_are_rung_failure(
        tmp_path, monkeypatch):
    raw = json.dumps(_go_verdict())
    dup = raw[:-1] + ', "decision": "abstain"}'
    fake = tmp_path / "fakego"
    fake.write_text(
        "#!/bin/sh\ncat >/dev/null\ncat <<'EOF'\n"
        + dup + "\nEOF\n")
    fake.chmod(0o755)
    monkeypatch.setenv("GS_JUDGMENT_GO_BIN", str(fake))
    monkeypatch.setattr(jg, "_GO_AVAILABLE", None)
    with pytest.raises(jg.JudgmentGoError):
        jg.evaluate_judgment_go(
            candidate={"direction": 1}, decision={},
            evidence={}, context={})
    assert os.environ["GS_JUDGMENT_GO_BIN"] == str(fake)


# ---------------------------------------------------------- composed
def test_composed_corrupt_evidence_never_takes_or_serves():
    records, _extras = jb.evaluate_book(
        _Book([_scen("A", 1, 2.0), _scen("B", -1, 1.0)],
              {"r": {"kind": "competing_pair",
                     "a": "A", "b": "B"}}),
        ts=1, situation_id=1)
    assert sum(r["verdict"] == "take" for r in records) == 1
    assert jv.gate_class(
        {"gate_order_result": "filled",
         "gate_reason_code": "layer_max_positions"}
    ) == jv.GATE_REFUSED_HARD
    assert jc._valid_compact_pair(
        _pair(expected_r=-5.0)) is False
    with pytest.raises(jg.JudgmentGoError):
        jg._validate_go_verdict(
            _go_verdict(decision="abstain", direction=1,
                        confidence=0.0, reason_category=5,
                        structure={"reads": []}),
            candidate_direction=1)
    assert jbr._contradicts(
        "Evidence was mixed. Buy.",
        {"decision": "abstain", "direction": 1}) is True
