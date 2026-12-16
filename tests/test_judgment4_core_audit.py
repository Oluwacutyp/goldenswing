"""Judgment4 slice A audit: core / book / audit / brain fail
closed on degenerate inputs — a fabricated, non-finite, or
wrong-typed read never votes, takes, or poisons a statistic."""
from __future__ import annotations

import json
import math

import pytest

from goldenswing.execution import judgment_audit as ja
from goldenswing.execution import judgment_book as jb
from goldenswing.execution.judgment import (
    DecisionStructure,
    measure_decision_structure,
    verdict_from_structure,
)
from goldenswing.execution.judgment_brain import (
    BrainJudgmentProvider,
    draft_judgment_explanation,
)

NAN = float("nan")
INF = float("inf")


def _measure(reader=None, candidate=None, inferred=None):
    return measure_decision_structure(
        candidate=candidate or {
            "direction": 1, "entry": 3900.0, "stop": 3890.0,
            "targets": [3920.0]},
        evidence={"observed": {}, "inferred": inferred or {}},
        context={}, reader=reader)


def _read_names(structure):
    return [r[0] for r in structure.reads]


# ------------------------------------------------------------ confluence

@pytest.mark.parametrize("score", [0, 1, 1.99, NAN, INF, -INF,
                                   True, "3", None])
def test_confluence_below_two_or_nonfinite_never_votes(score):
    st = _measure(reader={"confluence": {
        "direction": 1, "score": score, "note": "c"}})
    assert "confluence" not in _read_names(st)


def test_confluence_score_two_votes():
    st = _measure(reader={"confluence": {
        "direction": 1, "score": 2, "note": "c"}})
    assert ("confluence", 1) in [(r[0], r[1]) for r in st.reads]


def test_confluence_against_vote_needs_two_against():
    # Snapshot shape: score counts pieces FOR the candidate;
    # an against vote is funded by the against list.
    thin = _measure(reader={"confluence": {
        "direction": -1, "score": 0, "against": ["rel:a"],
        "note": "c"}})
    assert "confluence" not in _read_names(thin)
    real = _measure(reader={"confluence": {
        "direction": -1, "score": 1,
        "against": ["rel:a", "rel:b"], "note": "c"}})
    assert ("confluence", -1) in [(r[0], r[1]) for r in real.reads]


# ------------------------------------------------------------ tf agreement

def test_tf_majority_not_on_majority_side_never_votes():
    # Majority LONG claimed, but the structure TFs sit in
    # conflict (against the long candidate): conflict with
    # the majority never funds its vote.
    st = _measure(reader={"tf_agreement": {
        "majority": 1, "agree": ["M15", "M5"],
        "conflict": ["D1", "H4", "H1"], "note": "t"}})
    assert "tf_agreement" not in _read_names(st)


def test_tf_majority_with_structure_on_its_side_votes():
    st = _measure(reader={"tf_agreement": {
        "majority": 1, "agree": ["D1", "M5"],
        "conflict": ["M15"], "note": "t"}})
    assert ("tf_agreement", 1) in [(r[0], r[1]) for r in st.reads]
    # Majority against the candidate: the structure TFs are
    # in conflict with the candidate — that IS the majority
    # side, and the against vote stands (snapshot shape).
    st = _measure(reader={"tf_agreement": {
        "majority": -1, "agree": ["M15", "M5"],
        "conflict": ["D1", "H4", "H1"], "note": "t"}})
    assert ("tf_agreement", -1) in [(r[0], r[1]) for r in st.reads]


def test_tf_majority_lower_tf_only_never_votes():
    st = _measure(reader={"tf_agreement": {
        "majority": 1, "agree": ["M15", "M5", "M30"],
        "conflict": [], "note": "t"}})
    assert "tf_agreement" not in _read_names(st)
    # A structure TF listed on BOTH sides is no measurement.
    st = _measure(reader={"tf_agreement": {
        "majority": 1, "agree": ["D1"], "conflict": ["D1"],
        "note": "t"}})
    assert "tf_agreement" not in _read_names(st)
    # Wrong-typed lists are absent, never a crash or a vote.
    st = _measure(reader={"tf_agreement": {
        "majority": 1, "agree": "D1", "conflict": None,
        "note": "t"}})
    assert "tf_agreement" not in _read_names(st)


# ------------------------------------------------------------ room / expected_r

def test_room_r_is_not_a_price_level():
    # Short candidate, no targets, room 2.0R: expected_r is
    # the room (2.0), never |2.0 - 3900| / stop.
    cand = {"direction": -1, "entry": 3900.0, "stop": 3910.0,
            "targets": []}
    st = _measure(candidate=cand, inferred={"room_r": 2.0})
    assert st.target_level is None
    verdict = verdict_from_structure(st, cand)
    assert verdict["expected_r"] == 2.0


@pytest.mark.parametrize("room", [NAN, INF, True, "2.0", -1.0, 0.0])
def test_room_r_degenerate_is_absent(room):
    cand = {"direction": -1, "entry": 3900.0, "stop": 3910.0,
            "targets": []}
    st = _measure(candidate=cand, inferred={"room_r": room})
    assert verdict_from_structure(st, cand)["expected_r"] is None


def test_expected_r_finite_and_capped():
    cand = {"direction": 1, "entry": 3900.0, "stop": 3899.999,
            "targets": [1e308]}
    st = _measure(candidate=cand)
    verdict = verdict_from_structure(st, cand)
    # intel5: target beyond the 1e7 geometry envelope is absent, not capped
    assert verdict["expected_r"] is None
    # A huge room caps the same way.
    cand2 = {"direction": -1, "entry": 3900.0, "stop": 3910.0,
             "targets": []}
    st2 = DecisionStructure(room_r=1e308)
    verdict2 = verdict_from_structure(st2, cand2)
    assert verdict2["expected_r"] == 20.0


# ------------------------------------------------------------ book

def _scenario(sid, *, decision="take", expected_r=0.30,
              confidence=0.60, direction=1):
    return {"scenario_id": sid, "family": "qm_m5", "version": 1,
            "state": "triggered", "direction": direction,
            "evidence_groups": [],
            "s1": {"decision": decision,
                   "expected_r": expected_r,
                   "confidence": confidence,
                   "reason": "s1 reason"}}


# Competing pairs stand opposite (scenario_book
# pair_relationship); same-side pairs abstain by
# design (judge5b), so B fixtures carry direction=-1
# or these pins pass vacuously on the same-side gate.
def _pair(a, b, cfg=None):
    return jb.judge_pair(a, b, ts="T", situation_id="s",
                         cfg=cfg or jb.BookJudgmentConfig())


@pytest.mark.parametrize("bad", [NAN, INF, -INF, True, "0.30",
                                 None])
def test_book_pair_degenerate_expected_r_abstains(bad):
    rec = _pair(_scenario("A", expected_r=bad),
                _scenario("B", expected_r=0.10, confidence=0.4, direction=-1))
    assert rec["verdict"] == "abstain"
    assert rec["take_scenario_id"] is None


@pytest.mark.parametrize("bad", [NAN, INF, True, "0.60", None,
                                 1.5, -0.1])
def test_book_pair_degenerate_confidence_abstains(bad):
    rec = _pair(_scenario("A", confidence=bad),
                _scenario("B", expected_r=0.10, confidence=0.4, direction=-1))
    assert rec["verdict"] == "abstain"
    assert rec["take_scenario_id"] is None


def test_book_pair_winner_s1_abstain_is_respected():
    rec = _pair(_scenario("A", decision="abstain"),
                _scenario("B", expected_r=0.10, confidence=0.4, direction=-1))
    assert rec["verdict"] == "abstain"
    assert rec["take_scenario_id"] is None
    assert rec["closest_scenario_id"] == "A"


def test_book_pair_clean_winner_still_takes():
    rec = _pair(_scenario("A"),
                _scenario("B", expected_r=0.10, confidence=0.4, direction=-1))
    assert rec["verdict"] == "take"
    assert rec["take_scenario_id"] == "A"


@pytest.mark.parametrize("kw", [
    {"expected_r": NAN}, {"expected_r": INF},
    {"expected_r": True}, {"expected_r": "0.30"},
    {"expected_r": 0.01},          # below the stated bar
    {"confidence": NAN}, {"confidence": True},
    {"confidence": "0.60"}, {"confidence": 0.01},
    {"confidence": None}, {"expected_r": None},
])
def test_book_lone_take_must_clear_bars_on_real_numbers(kw):
    rec = jb.judge_lone_triggered(
        _scenario("L", **kw), ts="T", situation_id="s",
        cfg=jb.BookJudgmentConfig())
    assert rec["verdict"] == "abstain"
    assert rec["take_scenario_id"] is None


def test_book_lone_clean_take_still_takes():
    rec = jb.judge_lone_triggered(
        _scenario("L"), ts="T", situation_id="s",
        cfg=jb.BookJudgmentConfig())
    assert rec["verdict"] == "take"


@pytest.mark.parametrize("kw", [
    {"min_expected_r": NAN}, {"min_expected_r": INF},
    {"min_expected_r": True}, {"min_expected_r": "0.05"},
    {"min_confidence": NAN}, {"min_confidence": -0.5},
    {"min_confidence": 1.5}, {"min_confidence": "0.15"},
    {"pair_epsilon": NAN}, {"pair_epsilon": -1.0},
    {"pair_epsilon": True},
    {"coverage_window": 0}, {"coverage_window": -2},
    {"coverage_window": True}, {"coverage_window": 2.5},
    {"coverage_window": "3"},
])
def test_book_config_validated_to_defaults(kw):
    cfg = jb.BookJudgmentConfig(**kw)
    default = jb.BookJudgmentConfig()
    for field in kw:
        assert getattr(cfg, field) == getattr(default, field)


def test_book_config_nan_bar_cannot_take():
    # Even a config smuggled past construction (duck type)
    # is re-validated at judgment time.
    class _Cfg:
        min_expected_r = NAN
        min_confidence = NAN
        pair_epsilon = NAN
        coverage_window = 3
    rec = _pair(_scenario("A", expected_r=0.01, confidence=0.01),
                _scenario("B", expected_r=-0.5, confidence=0.01, direction=-1),
                cfg=_Cfg())
    assert rec["verdict"] == "abstain"


# ------------------------------------------------------------ audit

@pytest.mark.parametrize("conf", [NAN, INF, -INF, True, "0.6",
                                  None, -0.1, 1.5])
def test_band_for_degenerate_confidence(conf):
    assert ja.band_for(conf) == "invalid"


def test_band_for_real_confidence():
    assert ja.band_for(0.0) == "0.00-0.25"
    assert ja.band_for(0.6) == "0.50-0.75"
    assert ja.band_for(1.0) == "0.75-1.01"


@pytest.mark.parametrize("entry,stop,atr", [
    (NAN, 3890.0, None), (3900.0, NAN, None),
    (INF, 3890.0, None), (3900.0, -INF, None),
    (True, 0.5, None), ("3900", 3890.0, None),
    (3900.0, "3890", None), (0.0, -10.0, None),
    (-3900.0, -3910.0, None), (3900.0, 0.0, None),
    (3900.0, 3890.0, NAN), (3900.0, 3890.0, "5"),
    (3900.0, 3890.0, True), (3900.0, 3890.0, -5.0),
    (None, 3890.0, None), (3900.0, None, None),
])
def test_degenerate_stop_invalid_geometry_fails_closed(
        entry, stop, atr):
    assert ja.degenerate_stop(entry, stop, atr) is not None


def test_degenerate_stop_real_geometry():
    assert ja.degenerate_stop(3900.0, 3890.0, 5.0) is None
    assert ja.degenerate_stop(3900.0, 3899.9) == "price_frac"
    assert ja.degenerate_stop(3900.0, 3899.0, 100.0) == "atr_frac"
    # atr 0 = absent (the runner's shape): price floor alone.
    assert ja.degenerate_stop(3900.0, 3890.0, 0.0) is None


@pytest.mark.parametrize("direction,entry,exit_",
                         [(0, 3900.0, 3910.0), (2, 3900.0, 3910.0),
                          (True, 3900.0, 3910.0),
                          ("1", 3900.0, 3910.0),
                          (1, NAN, 3910.0), (1, 3900.0, INF),
                          (1, "3900", 3910.0), (1, 0.0, 3910.0),
                          (1, 3900.0, -1.0), (1, None, 3910.0)])
def test_forward_outcome_degenerate_is_no_outcome(
        direction, entry, exit_):
    out = ja.forward_outcome(direction, entry, exit_, 5.0)
    assert out["hit"] is None
    assert out["move"] is None
    assert out["move_atr"] is None


def test_forward_outcome_real_and_atr_degenerate():
    assert ja.forward_outcome(1, 3900.0, 3910.0, 5.0) == {
        "move": 10.0, "move_atr": 2.0, "hit": True}
    for atr in (NAN, INF, True, "5", -5.0, 0.0, None):
        out = ja.forward_outcome(1, 3900.0, 3910.0, atr)
        assert out["move"] == 10.0
        assert out["move_atr"] is None
        assert out["hit"] is True


@pytest.mark.parametrize("kw", [
    {"confidence": NAN}, {"confidence": True},
    {"confidence": "0.6"}, {"confidence": 1.5},
    {"confidence": -0.1}, {"realized_r": NAN},
    {"realized_r": INF}, {"realized_r": True},
    {"realized_r": "1.0"},
])
def test_calibration_add_degenerate_never_poisons(kw):
    buckets: dict = {}
    args = {"confidence": 0.6, "expected_r": 0.4,
            "realized_r": 1.0}
    args.update(kw)
    ja.calibration_add(buckets, **args)
    assert buckets == {}


def test_calibration_add_invalid_expected_is_absent_not_poison():
    buckets: dict = {}
    for bad in (NAN, INF, True, "0.4"):
        ja.calibration_add(buckets, confidence=0.6,
                           expected_r=bad, realized_r=1.0)
    view = ja.calibration_view(buckets)
    assert view["0.50-0.75"]["n"] == 4
    assert view["0.50-0.75"]["mean_expected_r"] is None
    assert view["0.50-0.75"]["mean_realized_r"] == 1.0


def test_calibration_add_overflow_never_poisons():
    buckets: dict = {}
    ja.calibration_add(buckets, confidence=0.6,
                       expected_r=1e308, realized_r=1e308)
    ja.calibration_add(buckets, confidence=0.6,
                       expected_r=1e308, realized_r=1e308)
    view = ja.calibration_view(buckets)
    for slot in view.values():
        for value in slot.values():
            if isinstance(value, float):
                assert math.isfinite(value)


def test_calibration_view_corrupt_slots_skipped():
    buckets = {
        "0.50-0.75": {"n": 2, "hits": 1, "sum_expected_r": 0.8,
                      "sum_realized_r": 0.2, "expected_n": 2},
        "0.00-0.25": {"n": "3", "hits": 1, "sum_expected_r": 0.0,
                      "sum_realized_r": 0.0, "expected_n": 0},
        "0.25-0.50": {"n": 2, "hits": 5, "sum_expected_r": NAN,
                      "sum_realized_r": INF, "expected_n": 9},
        "junk-band": {"n": 1, "hits": 1, "sum_expected_r": 0.0,
                      "sum_realized_r": 1.0, "expected_n": 1},
        "0.75-1.01": "not-a-slot",
    }
    view = ja.calibration_view(buckets)
    assert list(view) == ["0.50-0.75"]
    assert ja.calibration_view(None) == {}
    assert ja.calibration_view("junk") == {}


@pytest.mark.parametrize("kw", [
    {"bar_open": NAN}, {"bar_close": INF}, {"bar_open": True},
    {"bar_open": "3920"}, {"atr": NAN}, {"atr": "8"},
    {"atr": True}, {"evaluated": "yes"}, {"evaluated": 1},
    {"evaluated": None},
])
def test_missed_opportunity_degenerate_is_none(kw):
    args = {"bar_open": 3920.0, "bar_close": 3906.0, "atr": 8.0,
            "evaluated": False}
    args.update(kw)
    assert ja.missed_opportunity(**args) is None


# ------------------------------------------------------------ brain

def _provider(**kw):
    base = {"url": "http://localhost:9/v1", "api_key": "k",
            "model": "m"}
    base.update(kw)
    return BrainJudgmentProvider(**base)


def _fake_urlopen(payload, captured=None):
    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, amt=-1):
            raw = payload if isinstance(payload, bytes) \
                else json.dumps(payload).encode("utf-8")
            return raw if amt is None or amt < 0 else raw[:amt]

    def _open(request, timeout=None):
        if captured is not None:
            captured["timeout"] = timeout
        return _Resp()

    return _open


_DEFAULT = object()


def _draft(monkeypatch, payload, provider=None,
           structure=_DEFAULT, verdict=_DEFAULT,
           candidate=_DEFAULT, captured=None):
    monkeypatch.setattr(
        "goldenswing.execution.judgment_brain."
        "urllib.request.urlopen",
        _fake_urlopen(payload, captured))
    return draft_judgment_explanation(
        {"phase": "trend"} if structure is _DEFAULT else structure,
        {"decision": "take"} if verdict is _DEFAULT else verdict,
        {"direction": 1} if candidate is _DEFAULT else candidate,
        provider or _provider())


def _payload(content):
    return {"choices": [{"message": {"content": content}}]}


@pytest.mark.parametrize("content", [
    json.dumps(["not", "a", "dict"]),
    json.dumps("just a string"),
    json.dumps(42),
    json.dumps(None),
    {"explanation": "already a dict"},
    42, None, ["x"],
])
def test_brain_non_dict_reply_no_crash(monkeypatch, content):
    assert _draft(monkeypatch, _payload(content)) is None


@pytest.mark.parametrize("payload", [
    ["not-a-dict"], "junk", 42, None,
    {"choices": "junk"}, {"choices": []},
    {"choices": ["junk"]},
    {"choices": [{"message": "junk"}]},
    {"choices": [{"message": {}}]},
])
def test_brain_non_dict_payload_no_crash(monkeypatch, payload):
    assert _draft(monkeypatch, payload) is None


def test_brain_circular_inputs_no_crash(monkeypatch):
    structure: dict = {"phase": "trend"}
    structure["self"] = structure
    payload = _payload(json.dumps({"explanation": "ok"}))
    assert _draft(monkeypatch, payload,
                  structure=structure) is None
    candidate: dict = {"direction": 1}
    candidate["targets"] = [candidate]
    assert _draft(monkeypatch, payload,
                  candidate=candidate) is None


@pytest.mark.parametrize("bad", ["junk", 42, None, [1, 2]])
def test_brain_non_dict_inputs_no_crash(monkeypatch, bad):
    payload = _payload(json.dumps({"explanation": "ok"}))
    assert _draft(monkeypatch, payload, structure=bad) is None
    assert _draft(monkeypatch, payload, verdict=bad) is None
    assert _draft(monkeypatch, payload, candidate=bad) is None


def test_brain_huge_timeout_sanitized(monkeypatch):
    captured: dict = {}
    provider = _provider()
    provider.timeout_s = 1e308  # mutated past construction
    out = _draft(monkeypatch,
                 _payload(json.dumps({"explanation": "ok"})),
                 provider=provider, captured=captured)
    assert out == "ok"
    assert captured["timeout"] <= 600
    for bad in (INF, NAN, "15", True, -1, 0):
        provider.timeout_s = bad
        captured.clear()
        _draft(monkeypatch,
               _payload(json.dumps({"explanation": "ok"})),
               provider=provider, captured=captured)
        assert captured["timeout"] == 15.0


def test_brain_huge_reply_and_explanation_rejected(monkeypatch):
    huge = _payload(json.dumps({"explanation": "x" * 100000}))
    assert _draft(monkeypatch, huge) is None


def test_brain_clean_reply_still_drafts(monkeypatch):
    out = _draft(monkeypatch, _payload(json.dumps(
        {"explanation": "the pullback held"})))
    assert out == "the pullback held"
