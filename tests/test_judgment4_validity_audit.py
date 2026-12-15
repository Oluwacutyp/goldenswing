"""Judgment4 slice B: corrupt scale never suppresses a
close-through fact, forged evidence/state/results revalidate,
iterables are consumed bounded, impossible bars abstain."""
import json
import math

from goldenswing.execution import conviction as C
from goldenswing.execution import validity as V

NAN, INF, HUGE = float("nan"), float("inf"), 10 ** 400


def _names(ctx):
    return {e.name: e for e in V.gather_evidence(ctx)}


def _frame(n=60, close=100.0):
    return {"open": [close] * n, "high": [close + 1.0] * n,
            "low": [close - 1.0] * n, "close": [close] * n}


# ---------------------------------------------------------- ATR / breach

def test_corrupt_or_absent_atr_never_suppresses_breach():
    base = {"direction": 1, "level": 100.0, "invalidation": 95.0,
            "price": 90.0, "zone": (98.0, 102.0), "target": 110.0}
    for atr in (None, 0, 0.0, -2.0, NAN, INF, HUGE, "2", True):
        ctx = dict(base)
        if atr is not None:
            ctx["atr"] = atr
        ev = _names(ctx)
        # The close-through fact stands with force; every
        # ATR-scaled read abstains (no fabricated 1.0 unit).
        assert set(ev) == {"invalidation_breach"}, atr
        assert ev["invalidation_breach"].value == -1.0
        assert ev["invalidation_breach"].force == -4.0
        verdict = V.rejudge(V.ValidityState(prior=0.95),
                            list(ev.values()),
                            V.EvidenceWeights())
        assert not verdict.alive
    # Short side likewise.
    ev = _names({"direction": -1, "level": 100.0,
                 "invalidation": 105.0, "price": 110.0,
                 "atr": NAN})
    assert ev["invalidation_breach"].force == -4.0


def test_absent_atr_scale_reads_abstain():
    ctx = {"direction": 1, "level": 100.0, "price": 100.0,
           "invalidation": 95.0, "zone": (98.0, 102.0),
           "frames": {"D1": _frame(), "H4": _frame(),
                      "H1": _frame()},
           "entry_tf": "H1"}
    ev = _names(ctx)
    for name in ("bias_alignment", "structure",
                 "opposing_displacement", "level_integrity",
                 "distance_approach", "invalidation_breach",
                 "candle_patterns"):
        assert name not in ev, name


def test_tiny_atr_scale_reads_bounded_finite():
    frame = {"open": [100.0] * 10, "high": [101.0] * 10,
             "low": [97.0] * 10, "close": [98.0] * 10}
    ev = _names({"direction": 1, "level": 97.0,
                 "invalidation": 94.0, "price": 98.0,
                 "atr": 5e-324, "zone": (96.0, 99.0),
                 "frames": {"H1": frame}, "entry_tf": "H1"})
    assert ev
    for e in ev.values():
        assert math.isfinite(e.value) and math.isfinite(e.force)
        assert "inf" not in e.detail and "nan" not in e.detail


# ---------------------------------------------------------- rescore/score

def test_rescore_range_and_floor():
    for cur, floor in ((150.0, 50.0), (1e308, 50.0), (HUGE, 50.0),
                       (-1.0, 50.0), (50.0, 1000.0),
                       (50.0, 1e308), (50.0, -1.0),
                       (50.0, NAN), (True, 50.0), ("80", 50.0)):
        ev = _names({"direction": 1, "current_score": cur,
                     "score_floor": floor})
        assert "rescore" not in ev, (cur, floor)
    # Gone is a fact: a corrupt floor cannot suppress it.
    ev = _names({"direction": 1, "current_score": None,
                 "score_floor": NAN})
    assert ev["rescore"].value == -0.7
    ev = _names({"direction": 1, "current_score": 80.0,
                 "score_floor": 50.0})
    assert ev["rescore"].value > 0


def test_from_score_huge_or_out_of_range_is_unmeasured():
    for score in (150.0, 1e308, HUGE, -5.0, 0, NAN, INF, True):
        assert V.ValidityState.from_score(score).prior == 0.6
    assert V.ValidityState.from_score(100.0).prior == 0.9
    assert V.ValidityState.from_score(90.0).prior == 0.9


def test_log_odds_cap_lets_breach_collapse():
    for lo in (20.0, 1e308, HUGE):
        state = V.ValidityState(log_odds=lo)
        assert state.log_odds <= V.LOG_ODDS_MAX
        verdict = V.rejudge(
            state,
            [V.Evidence("invalidation_breach", -1.0, force=-4.0)],
            V.EvidenceWeights())
        assert not verdict.alive
    # Forged after construction is capped at rejudge too.
    state = V.ValidityState(prior=0.6)
    state.log_odds = 20.0
    verdict = V.rejudge(
        state,
        [V.Evidence("invalidation_breach", -1.0, force=-4.0)],
        V.EvidenceWeights())
    assert not verdict.alive
    assert state.log_odds <= V.LOG_ODDS_MAX


# ---------------------------------------------------------- evidence forge

def test_rejudge_revalidates_forged_evidence():
    ev = V.Evidence("structure", 0.5)
    object.__setattr__(ev, "value", NAN)
    object.__setattr__(ev, "force", INF)
    object.__setattr__(ev, "detail", 123)
    verdict = V.rejudge(V.ValidityState(prior=0.6), [ev],
                        V.EvidenceWeights())
    assert math.isfinite(verdict.conviction)
    assert verdict.conviction <= 0.6
    assert verdict.evidence[0].value == 0.0
    assert verdict.evidence[0].force == 0.0
    assert verdict.evidence[0].detail == ""
    ev2 = V.Evidence("structure", 0.5)
    object.__setattr__(ev2, "name", ["structure"])
    object.__setattr__(ev2, "value", HUGE)
    verdict = V.rejudge(V.ValidityState(prior=0.6), [ev2],
                        V.EvidenceWeights())
    assert verdict.evidence[0].name == "unknown"
    assert verdict.evidence[0].value == 0.0


def test_evidence_name_canonical_age_and_one_voice():
    for name in ("Age", " age ", "AGE"):
        e = V.Evidence(name, -1.0, force=-10.0)
        assert e.name == "age" and e.value == 0.0
        assert e.force == 0.0
        assert V.rejudge(V.ValidityState(prior=0.6), [e],
                         V.EvidenceWeights()).alive
    assert V.EvidenceWeights().weight(" Age ") == 0.0
    one = V.rejudge(V.ValidityState(prior=0.6),
                    [V.Evidence("structure", -1.0)],
                    V.EvidenceWeights())
    many = V.rejudge(
        V.ValidityState(prior=0.6),
        [V.Evidence("Structure", -1.0),
         V.Evidence(" structure ", -1.0)],
        V.EvidenceWeights())
    assert many.conviction == one.conviction
    assert len(many.movers) == 1
    assert many.movers[0]["name"] == "structure"


def test_iterable_bounded_consumption_no_crash():
    def boom():
        yield V.Evidence("invalidation_breach", -1.0, force=-4.0)
        raise RuntimeError("stream died")

    verdict = V.rejudge(V.ValidityState(prior=0.95), boom(),
                        V.EvidenceWeights())
    assert not verdict.alive  # yielded fact is not dropped

    consumed = [0]

    def endless():
        while True:
            consumed[0] += 1
            yield V.Evidence("x", 0.0)

    V.rejudge(V.ValidityState(), endless(), V.EvidenceWeights())
    assert consumed[0] <= 10000

    def boom_extra():
        yield V.Evidence("x", 1.0)
        raise RuntimeError("stream died")

    ev = V.gather_evidence({"direction": 1, "extra": boom_extra()})
    assert [e.name for e in ev] == ["x"]

    def boom_bars():
        yield 100.0
        raise RuntimeError("stream died")

    frame = _frame(10)
    frame["close"] = boom_bars()
    ev = _names({"direction": 1, "atr": 2.0,
                 "frames": {"H1": frame}, "entry_tf": "H1"})
    assert "opposing_displacement" not in ev

    consumed_bars = [0]

    def endless_bars():
        while True:
            consumed_bars[0] += 1
            yield 100.0

    frame = _frame(10)
    frame["close"] = endless_bars()
    ev = _names({"direction": 1, "atr": 2.0,
                 "frames": {"H1": frame}, "entry_tf": "H1"})
    assert "opposing_displacement" not in ev
    # Bounded per producer read (several producers read the
    # entry frame), never an endless drain.
    assert consumed_bars[0] <= 4 * 10001


# ---------------------------------------------------------- kind / bars

def test_kind_canonical_and_unknown_abstains():
    frame = {"open": [100.0] * 10, "high": [101.0] * 10,
             "low": [97.0] * 10, "close": [98.0] * 10}
    base = {"direction": 1, "atr": 2.0,
            "frames": {"H1": frame}, "entry_tf": "H1"}
    for kind in ("stop", " STOP ", "Stop"):
        ev = _names({**base, "kind": kind})
        assert ev["opposing_displacement"].value < 0, kind
    for kind in ("limit", " Limit ", None, ""):
        ev = _names({**base, "kind": kind})
        assert ev["opposing_displacement"].value > 0, kind
    for kind in ("junk", "market", 123, True, ["stop"]):
        ev = _names({**base, "kind": kind})
        assert "opposing_displacement" not in ev, kind


def test_impossible_bars_abstain():
    # close/open above the high: no such bar exists.
    frame = {"open": [100.0] * 60, "high": [97.5] * 60,
             "low": [97.0] * 60, "close": [98.0] * 60}
    ev = _names({"direction": 1, "atr": 2.0, "level": 97.0,
                 "price": 98.0,
                 "frames": {"H4": frame, "H1": frame},
                 "entry_tf": "H1"})
    for name in ("bias_alignment", "structure",
                 "opposing_displacement", "distance_approach",
                 "candle_patterns"):
        assert name not in ev, name
    # high below low.
    frame = {"open": [95.0] * 60, "high": [90.0] * 60,
             "low": [99.0] * 60, "close": [95.0] * 60}
    ev = _names({"direction": 1, "atr": 2.0,
                 "frames": {"H4": frame}, "entry_tf": "H4"})
    assert "structure" not in ev and "bias_alignment" not in ev
    # Mismatched field lengths are not one bar series.
    frame = _frame(60)
    frame["close"] = [100.0] * 59
    ev = _names({"direction": 1, "atr": 2.0,
                 "frames": {"H4": frame}, "entry_tf": "H4"})
    assert "bias_alignment" not in ev
    assert "structure" not in ev


# ---------------------------------------------------------- conviction

def test_conviction_huge_int_and_exact_types():
    assert C.calibrated_conviction("inversion", HUGE) is None
    assert C.calibrated_conviction("inversion", -HUGE) is None
    for playbook in (123, None, ["inversion"], b"inversion"):
        assert C.calibrated_conviction(playbook, 50.0) is None
    for args in (("order_block", 123, "d1_up"),
                 ("order_block", "asian", None),
                 ("order_block", "asian", object()),
                 (123, "asian", "d1_up")):
        assert C.conviction_for(*args) is None
        assert C.first_touch_validated(*args) is False
    assert C.conviction_for(
        "order_block", "asian", "d1_up")["source"] == "measured"


def test_conviction_gate_must_be_exactly_true():
    table = C.MEASURED_TABLES["qm_m15"]
    old = table["gate_passed"]
    try:
        for forged in (1, "true", [True]):
            table["gate_passed"] = forged
            r = C.calibrated_conviction(
                "qm_m15", 32.65, mode="calibrated")
            assert r.conviction == 32.65 / 100.0
            assert r.multiplier == 1.0
    finally:
        table["gate_passed"] = old


def test_conviction_result_validates():
    r = C.ConvictionResult(123, HUGE, NAN, INF, None, True, None)
    assert r.playbook == "unknown"
    assert r.score == 0.0 and r.conviction == 0.0
    assert r.multiplier == 1.0 and r.bin_label == "unmeasured"
    assert r.n == 0 and isinstance(r.status, str) and r.status
    json.dumps(r.as_dict(), allow_nan=False)
    r = C.ConvictionResult("x", 150.0, 1.5, -2.0, "Q9", -3, "s")
    assert r.score == 100.0 and r.conviction == 1.0
    assert r.multiplier == 0.0 and r.bin_label == "unmeasured"
    assert r.n == 0
    # Forged after construction: as_dict still strict-JSON safe.
    r = C.ConvictionResult("x", 50.0, 0.5, 1.0, "Q1", 1, "s")
    object.__setattr__(r, "score", HUGE)
    object.__setattr__(r, "conviction", NAN)
    d = r.as_dict()
    json.dumps(d, allow_nan=False)
    assert d["score"] == 0.0 and d["conviction"] == 0.0
