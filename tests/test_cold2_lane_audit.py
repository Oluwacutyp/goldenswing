"""Cold2 lane audit: validity fast paths preserve sound
shapes and junk still takes the validating path.  (Risk5:
the verdict snapshot is a copy, never an alias of the
caller's Evidence — forging it after judgment must not
rewrite the journaled reading.)"""
import math

from goldenswing.execution.validity import (
    Evidence,
    EvidenceWeights,
    ValidityState,
    Verdict,
    rejudge,
)


def test_evidence_fast_path_identity_and_junk():
    e = Evidence("structure", 0.5, "d", -1.5)
    assert (e.name, e.value, e.detail, e.force) == (
        "structure", 0.5, "d", -1.5)
    # junk still neutralized, never support/kill
    assert Evidence("n", True).value == 0.0
    assert Evidence("n", float("nan")).value == 0.0
    assert Evidence("n", "x", None, float("inf")).force == 0.0
    assert Evidence("", 2.5).name == "unknown"
    assert Evidence("n", 2.5).value == 1.0
    assert Evidence("n", 0, "", 99.0).force == 10.0
    # int value (not float) still converted/clamped
    assert Evidence("n", 1).value == 1.0
    assert isinstance(Evidence("n", 1).value, float)


def test_rejudge_singleton_reuse_and_duplicate_merge():
    st, w = ValidityState(), EvidenceWeights()
    solo = Evidence("structure", 0.8, "s")
    v = rejudge(st, [solo], w)
    # Singleton reuse of the reading itself (no merge mint),
    # snapshotted as a copy: identical fields, never the
    # caller's object (risk5 anti-alias).
    assert v.evidence[0] is not solo
    assert v.evidence[0] == solo
    dup_a = Evidence("structure", 0.8, "first")
    dup_b = Evidence("structure", -0.2, "second", -4.0)
    v2 = rejudge(ValidityState(), [dup_a, dup_b], w)
    merged = v2.evidence[0]
    assert merged is not dup_a and merged is not dup_b
    assert merged.value == (0.8 + -0.2) / 2
    assert merged.detail == "first"
    assert merged.force == -4.0  # strongest, not averaged


def test_sound_movers_fast_and_junk():
    sound = {"name": "a", "value": -0.5, "weight": 1.2,
             "contribution": -0.6, "detail": "x"}
    v = Verdict(0.31, False, [sound], [], "")
    assert "a -0.50 (w1.20) — x" in v.kill_detail()
    junk = {"name": 5, "value": "x", "weight": None,
            "contribution": float("nan")}
    v2 = Verdict(0.31, False, [junk], [], "")
    assert "no single mover" in v2.kill_detail()
    # zero weight mover: original _fin-or-0.0 shape preserved
    zero_w = {"name": "b", "value": -1.0, "weight": 0.0,
              "contribution": -0.5, "detail": ""}
    v3 = Verdict(0.31, False, [zero_w], [], "")
    assert "b -1.00 (w0.00)" in v3.kill_detail()


def test_weight_fast_and_corrupt():
    w = EvidenceWeights()
    w.weights["structure"] = 9.9
    assert w.weight("structure") == 4.0
    w.weights["structure"] = float("nan")
    assert w.weight("structure") == 1.0
    w.weights["structure"] = True
    assert w.weight("structure") == 1.0
    assert w.weight("age") == 0.0
    assert math.isfinite(w.weight("unknown_producer"))
