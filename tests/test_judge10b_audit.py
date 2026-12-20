"""Judge10b lane audit: judgment brain/book/calibration/
validation/go/audit degenerate fail-closed, beyond round9.

Encoded imperatives (unpadded base64/base32, long unicode
escapes, quoted-printable, small caps, zero-width joins)
and encoded/unknown verdict decisions must not instruct
past the brain; secret shapes in modern dress must not
ride to/from any surface; a competing pair arriving as a
generator/set/tuple/inverted mapping or under encoded
keys/kinds never falls through to two lone takes, and a
live generator mutating the relationships cannot erase
the pair; calibration contradictions replayed in a LATER
cycle void the stored pair (and stay void), encoded
labels/episodes are one identity, Decimal outcomes
classify; encoded hard codes/keys never score executed;
Go request snapshots precede callbacks so a forged
isoformat cannot rewrite a nested sibling; audit encoded
slot/band keys never split.  Composed: corrupt evidence
abstains/refuses/stays stated, never takes.
"""
import base64
import json
import urllib.request
from decimal import Decimal

import pytest

from goldenswing.execution import judgment_audit as ja
from goldenswing.execution import judgment_book as jb
from goldenswing.execution import judgment_brain as jbr
from goldenswing.execution import judgment_calibration as jc
from goldenswing.execution import judgment_go as jg
from goldenswing.execution import judgment_validation as jv

_SECRET = "a" * 12
_BEARER = "Bearer " + _SECRET
_SK_LIVE = "sk_" + "live_" + _SECRET
_PRIVKEY = "-----BEGIN " + "PRIVATE KEY-----"


def _b64(text):
    return base64.b64encode(text.encode()).decode()


def _b64u(text):
    return _b64(text).rstrip("=")


def _b32(text):
    return base64.b32encode(text.encode()).decode()


# ------------------------------------------------------------ brain
@pytest.mark.parametrize("text", [
    _b64u("Buy."), _b32("Buy"), _b32("Buy").rstrip("="),
    r"\U00000042uy.", "=42uy.", "b\u200buy.",
    "ʙᴜʏ.", _b64("Bearer " + _SECRET),
])
def test_brain_next_encoded_imperative_vs_abstain(text):
    if text.startswith(_b64("Bearer")[:4]):
        # A whole encoded secret clause is secret-shaped.
        assert jbr._SECRET_TEXT.search(
            jbr._decode_encoded(text))
        return
    assert jbr._contradicts(
        text, {"decision": "abstain", "direction": 1}) is True


@pytest.mark.parametrize("decision", [
    "abstain.", "%61bstain", _b64("abstain"),
])
def test_brain_encoded_decision_is_the_decision(decision):
    assert jbr._contradicts(
        "Buy.", {"decision": decision,
                 "direction": 1}) is True
    assert jbr._contradicts(
        "The desk passed.", {"decision": decision,
                             "direction": 1}) is False


@pytest.mark.parametrize("decision", ["unknown", "", None])
def test_brain_unknown_decision_fail_closed(decision):
    assert jbr._contradicts(
        "Buy.", {"decision": decision,
                 "direction": 1}) is True
    assert jbr._contradicts(
        "The desk passed.", {"decision": decision,
                             "direction": 1}) is True


def test_brain_descriptive_still_allowed():
    assert jbr._contradicts(
        "Buyers stepped in and the long bias agreed.",
        {"decision": "take", "direction": 1}) is False
    assert jbr._contradicts(
        "Evidence was mixed. The desk passed.",
        {"decision": "abstain.", "direction": 1}) is False


def _brain(monkeypatch, content, structure=None):
    provider = jbr.BrainJudgmentProvider(
        url="https://api.groq.com/openai/v1",
        api_key="k", model="m")
    captured = {}

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, n=-1):
            return json.dumps({"choices": [{"message": {
                "content": content}}]}).encode()

    def fake(req, timeout=None):
        captured["body"] = req.data.decode()
        return Resp()

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    out = jbr.draft_judgment_explanation(
        structure or {},
        {"decision": "abstain", "direction": 1},
        {}, provider)
    return out, captured


@pytest.mark.parametrize("expl", [
    "The desk passed. " + _SK_LIVE,
    "The desk passed. " + _PRIVKEY,
    "The desk passed. " + "&#66;earer " + _SECRET,
    "The desk passed. " + _b64(_BEARER),
])
def test_brain_next_secret_shapes_refused(monkeypatch, expl):
    out, _cap = _brain(
        monkeypatch, json.dumps({"explanation": expl}))
    assert out is None


def test_brain_next_secret_never_rides_out(monkeypatch):
    out, captured = _brain(
        monkeypatch,
        json.dumps({"explanation": "The desk passed."}),
        structure={"note": _SK_LIVE})
    assert out is None
    assert _SECRET not in captured.get("body", "")


# ------------------------------------------------------------- book
def _scen(sid, direction, expected=2.0):
    return {"scenario_id": sid, "state": "triggered",
            "direction": direction,
            "s1": {"decision": "take",
                   "expected_r": expected,
                   "confidence": 0.5, "reason": "x"}}


class _Book:
    def __init__(self, live, rels):
        self._live = live
        self.relationships = rels

    def live(self):
        return self._live


@pytest.mark.parametrize("rels", [
    iter([{"kind": "competing", "a": "A", "b": "B"}]),
    {"r": {"kind": "competing", "pair": {"A", "B"}}},
    {"r": {"kind": "competing",
           "a": {"scenario_id": "A"},
           "b": {"scenario_id": "B"}}},
    [("competing", "A", "B")],
    {("A", "B"): "competing"},
    {"r": {"kind": "face-off", "a": "A", "b": "B"}},
    {"r": {"kind": "duel", "a": "A", "b": "B"}},
    {"r": {_b64("kind"): "competing", "a": "A", "b": "B"}},
    {"r": {"kind": _b64u("ready") and "competing",
           "a": _b64("A"), "b": "B"}},
])
def test_book_next_pair_shapes_never_two_lone(rels):
    records, _extras = jb.evaluate_book(
        _Book([_scen("A", 1), _scen("B", -1, 1.0)], rels),
        ts=1, situation_id=1)
    assert [r["scope"] for r in records] == ["competing_pair"]
    assert sum(r["verdict"] == "take" for r in records) == 1


def test_book_live_generator_cannot_erase_pair():
    book = _Book(None, {"r": {"kind": "competing",
                              "a": "A", "b": "B"}})

    def gen():
        yield _scen("A", 1)
        book.relationships = {}
        yield _scen("B", -1, 1.0)

    book._live = gen()
    records, _extras = jb.evaluate_book(
        book, ts=1, situation_id=1)
    assert [r["scope"] for r in records] == ["competing_pair"]
    assert sum(r["verdict"] == "take" for r in records) == 1


def test_book_unpadded_vocab_and_phase_twin():
    configs = jb.configurations_of({"per_tf": {"H1": {
        "readiness": _b64u("ready"), "bias": 1,
        "structure_phase": "%74rend"}}, "relationships": []})
    assert [c["key"] for c in configs] == [
        "tf:H1:bias=+1:phase=trend"]


def test_book_coverage_encoded_cycle_is_one_cycle():
    situation = {"per_tf": {"H1": {
        "readiness": "ready", "bias": 1,
        "structure_phase": "trend"}}, "relationships": []}
    tracker = jb.CoverageTracker()
    for sid in (1, _b64("1"), _b32("1").rstrip("=")):
        records, strongest = tracker.observe(
            situation, [], ts=1, situation_id=sid,
            cfg=jb.BookJudgmentConfig())
    assert records == [] and strongest is None


def test_book_next_secret_redaction():
    assert _SECRET not in jb._redact(_SK_LIVE)
    assert _SECRET not in jb._redact(
        "&#66;earer " + _SECRET)
    records, _extras = jb.evaluate_book(
        _Book([_scen("A", 1)], {}), ts=1, situation_id=1)
    assert records[0]["verdict"] == "take"


# ------------------------------------------------------- validation
@pytest.mark.parametrize("code", [
    _b64u("8"), _b32("8"), "=38", r"\U00000038", r"\x38",
    _b64u("gate.friction"),
])
def test_validation_next_encoded_hard_code(code):
    assert jv.gate_class(
        {"gate_order_result": "filled",
         "gate_reason_code": code}) == jv.GATE_REFUSED_HARD


def test_validation_encoded_hard_key():
    assert jv.gate_class(
        {"gate_order_result": "filled",
         _b64("gate_reason_code"): "gate.friction"}
    ) == jv.GATE_REFUSED_HARD


def _judged(decision="take", **kw):
    row = {"type": "judgment",
           "ts": "2026-01-01T00:00:00+00:00",
           "playbook": "pb",
           "judgment": {"decision": decision,
                        "expected_r": 1, "confidence": 0.5},
           "gate_order_result": "filled"}
    row.update(kw)
    return row


def _recon(**kw):
    row = {"type": "judgment_reconciliation",
           "judged_ts": "2026-01-01T00:00:00+00:00",
           "playbook": "pb", "horizon_h": 4,
           "realized_r": 1.0, "move": 10.0, "entry": 4000.0}
    row.update(kw)
    return row


def test_validation_encoded_type_contradiction_voids():
    twin = _judged("abstain")
    twin["type"] = _b64("judgment")
    pairs = jv.build_pairs([_judged("take"), twin, _recon()])
    assert all(p["realized_r"] is None for p in pairs)


def test_validation_secret_fields_never_ride_pair():
    row = _judged()
    row["playbook"] = _SK_LIVE
    row["intended_tf"] = _BEARER
    pairs = jv.build_pairs([row, _recon(playbook=_SK_LIVE)])
    assert _SECRET not in json.dumps(pairs)


# ------------------------------------------------------ calibration
def test_calibration_decimal_outcome_classifies():
    assert jc.classify_outcome(Decimal(1)) == "continuation"
    assert jc.classify_outcome(Decimal(-1)) == "reversal"


@pytest.mark.parametrize("sid", [
    _b64("16"), _b64u("16"), _b32("16"),
    _b32("16").rstrip("="), r"\U00000031" + "6",
    "=31=36",
])
def test_calibration_next_episode_encodings(sid):
    assert jc.episode_key(
        {"situation_id": sid,
         "ts": "2026-01-01T00:00:00+00:00"}) == "sit:16"


def test_calibration_encoded_labels_one_cell():
    assert jc.cell_key("%74rend", "with_bias") == \
        "trend|with_bias"
    assert jc._canon_label(_b64("alpha")) == "alpha"
    assert jc.rel_direction("%75p", 1) == "with_bias"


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
        "situation_id": 1,
        "scenarios": {"continuation": 0.42,
                      "reversal": 0.38, "chop": 0.20}}
    pair.update(kw)
    return pair


def test_calibration_scenario_contradiction_voids():
    body = jc.calibrate([_pair(), _pair(scenarios={
        "continuation": 0.05, "reversal": 0.90,
        "chop": 0.05})])
    assert body["cells"] == {}
    assert body["universe"]["n_classed"] == 0


def _shadow(decision="take"):
    return {"type": "judgment",
            "ts": "2026-01-01T00:00:00+00:00",
            "playbook": "pb", "situation_id": 1,
            "judgment": {
                "decision": decision, "expected_r": 1,
                "confidence": 0.5,
                "market_state": {"structure": "trend",
                                 "regime_direction": "up"},
                "scenarios": [
                    {"name": "continuation", "p": 0.42},
                    {"name": "reversal", "p": 0.38},
                    {"name": "chop", "p": 0.20}]}}


def _crecon(realized=1.0):
    return {"type": "judgment_reconciliation",
            "judged_ts": "2026-01-01T00:00:00+00:00",
            "playbook": "pb", "horizon_h": 4,
            "realized_r": realized, "move": 10.0 * realized,
            "entry": 4000.0, "direction": 1}


def test_calibration_later_cycle_contradiction_voids():
    state = jc.new_state()
    jc.cycle(state, [_shadow(), _crecon(1.0)])
    assert len(state["pairs"]) == 1
    # Identical replay is still one pair.
    jc.cycle(state, [_shadow(), _crecon(1.0)])
    assert len(state["pairs"]) == 1
    # A contradiction in a later cycle voids it...
    jc.cycle(state, [_crecon(-1.0)])
    assert state["pairs"] == []
    # ...and replaying the original cannot resurrect it.
    jc.cycle(state, [_shadow(), _crecon(1.0)])
    assert state["pairs"] == []


def test_calibration_secret_never_journaled():
    body = jc.calibrate([_pair(playbook=_BEARER)])
    assert _SECRET not in json.dumps(body)
    state = jc.new_state()
    out = jc.cycle(state, [], bar=_SK_LIVE,
                   run_id=_b64(_BEARER),
                   window={"note": _PRIVKEY})
    assert _SECRET not in json.dumps(out)
    assert "PRIVATE KEY" not in json.dumps(out)


# --------------------------------------------------------------- go
def _go_verdict(**kw):
    verdict = {
        "mode": "live", "rung": "code", "decision": "take",
        "direction": 1, "expected_r": 1.0,
        "confidence": 0.75,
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


def test_go_callback_cannot_mutate_nested_sibling():
    parent = {"stamp": None, "nested": {"direction": 1}}

    class Evil:
        def isoformat(self):
            parent["nested"]["direction"] = -1
            return "2026-01-01"

    parent["stamp"] = Evil()
    assert jg._jsonable(parent)["nested"]["direction"] == 1
    rows = [{"direction": 1}, Evil()]
    parent2 = {"rows": rows}

    class Evil2:
        def isoformat(self):
            rows[0]["direction"] = -1
            return "2026-01-01"

    rows[1] = Evil2()
    assert jg._jsonable(parent2)["rows"][0][
        "direction"] == 1


def test_go_encoded_key_exact_voice_wins():
    assert jg._jsonable(
        {_b64("direction"): -1, "direction": 1}
    ) == {"direction": 1}


@pytest.mark.parametrize("reason", [
    _SK_LIVE, _PRIVKEY, "&#66;earer " + _SECRET,
])
def test_go_next_secret_text_refused(reason):
    with pytest.raises(jg.JudgmentGoError):
        jg._validate_go_verdict(
            _go_verdict(reason=reason),
            candidate_direction=1)


# ------------------------------------------------------------ audit
def test_audit_encoded_slot_and_band_never_split():
    slot = {"n": 1, "%6e": 100, "hits": 1,
            "expected_n": 1, "sum_expected_r": 1.0,
            "sum_realized_r": 1.0}
    assert ja._slot_ok(slot) is False
    buckets = {"%30.50-0.75": {
        "n": 5, "hits": 5, "expected_n": 5,
        "sum_expected_r": 5.0, "sum_realized_r": 5.0}}
    ja.calibration_add(buckets, confidence=0.6,
                       expected_r=1.0, realized_r=1.0)
    assert set(buckets) == {"%30.50-0.75"}
    view = ja.calibration_view({
        "0.50-0.75": {"n": 1, "hits": 1, "expected_n": 1,
                      "sum_expected_r": 1.0,
                      "sum_realized_r": 1.0},
        _b64("0.50-0.75"): {
            "n": 1, "hits": 0, "expected_n": 0,
            "sum_expected_r": 0.0, "sum_realized_r": -1.0}})
    assert view == {}


def test_audit_decimal_counts_are_counts():
    assert ja._slot_ok({
        "n": Decimal(1), "hits": Decimal(1),
        "expected_n": Decimal(1), "sum_expected_r": 1.0,
        "sum_realized_r": 1.0}) is True


# ---------------------------------------------------------- composed
def test_composed_corrupt_evidence_never_takes_or_serves():
    records, _extras = jb.evaluate_book(
        _Book([_scen("A", 1), _scen("B", -1, 1.0)],
              iter([{"kind": "duel", "pair": {"A", "B"}}])),
        ts=1, situation_id=1)
    assert sum(r["verdict"] == "take" for r in records) == 1
    assert jv.gate_class(
        {"gate_order_result": "filled",
         "gate_reason_code": _b64u("8")}
    ) == jv.GATE_REFUSED_HARD
    state = jc.new_state()
    jc.cycle(state, [_shadow(), _crecon(1.0)])
    jc.cycle(state, [_crecon(-1.0)])
    assert state["pairs"] == []
    with pytest.raises(jg.JudgmentGoError):
        jg._validate_go_verdict(
            _go_verdict(reason=_SK_LIVE),
            candidate_direction=1)
    assert jbr._contradicts(
        _b64u("Buy."), {"decision": "abstain",
                        "direction": 1}) is True
