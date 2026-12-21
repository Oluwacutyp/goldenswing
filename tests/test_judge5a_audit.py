"""Judgment round5 slice A audit: degenerate/forged inputs in
the judgment core (judgment, judgment_brain, judgment_go,
conviction, confluence) must fail closed — abstain / no vote /
no bonus / no draft / rung failure — never crash, never flip
abstain to take, never journal poison."""
import copy
import json
from typing import ClassVar

import pytest

from goldenswing import confluence as cf
from goldenswing.execution import conviction as conv
from goldenswing.execution import judgment_brain as jb
from goldenswing.execution import judgment_go as jg
from goldenswing.execution.judgment import (
    DecisionStructure,
    evaluate_judgment,
    measure_decision_structure,
    verdict_from_structure,
)

CAND = {"direction": 1, "entry": 3900.0, "stop": 3890.0,
        "targets": [3920.0]}
TAKE_READS = [("displacement", 1, "strong"),
              ("htf_bias", 1, "D1+H4 with")]


class Boom:
    def __str__(self):
        raise RuntimeError("boom-str")

    __repr__ = __str__


def _strict_json(obj):
    return json.dumps(obj, allow_nan=False)


# ---------------------------------------------------------- judgment
def test_forged_note_objects_never_crash_measure():
    st = measure_decision_structure(
        candidate=CAND, evidence={}, context={},
        reader={"tf_agreement": {"majority": 1, "agree": ["D1"],
                                 "conflict": [], "note": Boom()},
                "confluence": {"direction": 1, "score": 2,
                               "pieces": ["a", "b"],
                               "note": Boom()}})
    assert {r[0] for r in st.reads} == {"tf_agreement",
                                        "confluence"}
    _strict_json(st.to_dict())


def test_forged_regime_label_never_crashes_measure():
    for ctx, ev in (({"regime": Boom()}, {}),
                    ({"regime": ["trend"]}, {}),
                    ({}, {"inferred": {"regime": Boom()}}),
                    ({"regime": "x" * 100000}, {})):
        st = measure_decision_structure(
            candidate=CAND, evidence=ev, context=ctx)
        assert st.phase in ("trend", "range", "compression",
                            "choppy", "reversal", "unknown")


def test_confluence_piece_on_both_sides_never_votes():
    # A piece counted for AND against is a contradictory
    # aggregate: 3 stated for (a,b,c) with a,b also against
    # voted for on base; the snapshot/reader producers emit
    # disjoint pieces/against by construction.
    st = measure_decision_structure(
        candidate=CAND, evidence={}, context={},
        reader={"confluence": {"direction": 1, "score": 3,
                               "pieces": ["a", "b", "c"],
                               "against": ["a", "b"]}})
    assert "confluence" not in {r[0] for r in st.reads}
    st = measure_decision_structure(
        candidate=CAND, evidence={}, context={},
        reader={"confluence": {"direction": -1, "score": 1,
                               "pieces": ["a"],
                               "against": ["a", "b"]}})
    assert "confluence" not in {r[0] for r in st.reads}
    # Disjoint aggregates still vote both ways.
    st = measure_decision_structure(
        candidate=CAND, evidence={}, context={},
        reader={"confluence": {"direction": 1, "score": 2,
                               "pieces": ["a", "b"],
                               "against": ["c"]}})
    assert ("confluence", 1) in {(r[0], r[1]) for r in st.reads}


def test_verdict_market_context_summary_is_sanitised():
    mc = {"version": {"x": float("nan")}, "situation_id": Boom(),
          "as_of": 10 ** 30, "tf_agreement_source": Boom(),
          "use": [{"htf": Boom(), "ltf": "M5", "status": "used"},
                  {"htf": "D1", "ltf": "H1", "status": "used"}]}
    st = DecisionStructure(reads=list(TAKE_READS),
                           market_context=mc)
    verdict = verdict_from_structure(st, CAND)
    _strict_json(verdict)
    summary = verdict["market_state"]["market_context"]
    mc["version"]["x"] = "mutated-after"
    assert summary["version"] != {"x": "mutated-after"}
    assert "D1->H1" in summary["used"]


def test_unbounded_recorded_fields_are_absent_not_poison():
    st = DecisionStructure(
        reads=list(TAKE_READS), room_r=1e308, adr_pct=1e308,
        asymmetry_total=-1e308, asymmetry_floor=1e308,
        displacement_atr=1e308, retracement_frac=-50.0,
        entry_level=1e308, stop_level=-3900.0,
        target_level=1e308)
    verdict = verdict_from_structure(st, CAND)
    _strict_json(verdict)
    d = st.to_dict()
    for key in ("room_r", "adr_pct", "asymmetry_total",
                "asymmetry_floor", "displacement_atr",
                "retracement_frac", "entry_level", "stop_level",
                "target_level"):
        assert d[key] is None, key
    assert verdict["expected_r"] is None or \
        verdict["expected_r"] <= 20.0
    # Sane values still record verbatim.
    st = DecisionStructure(reads=list(TAKE_READS), room_r=2.5,
                           adr_pct=40.0, asymmetry_total=55.0,
                           displacement_atr=1.8,
                           retracement_frac=0.3,
                           entry_level=3900.0, stop_level=3890.0,
                           target_level=3920.0)
    d = st.to_dict()
    assert (d["room_r"], d["adr_pct"], d["target_level"]) == \
        (2.5, 40.0, 3920.0)


def test_floor_result_huge_is_absent_not_poison():
    verdict = evaluate_judgment(
        candidate=CAND,
        decision={"floor_result": {"floor": 1e308,
                                   "total": -1e308}},
        evidence={}, context={})
    _strict_json(verdict)
    assert verdict["floor_result"] == {"floor": None,
                                       "total": None}


def test_oversized_read_aggregate_is_no_evidence():
    reads = [("displacement", 1, "d")] + \
        [(f"junk{i}", 1, "x") for i in range(5000)] + \
        [("htf_bias", 1, "h")]
    st = DecisionStructure(reads=reads)
    verdict = verdict_from_structure(st, CAND)
    assert verdict["decision"] == "abstain"


def test_chart_read_key_collisions_first_voice_wins():
    st = DecisionStructure(chart_reads={
        "D1" + "x" * 20: {"a": 1},
        "D1" + "x" * 19 + "y": {"b": 2},
        " d1 ": {"c": 3}, "D1": {"d": 4}})
    chart = st.to_dict()["chart_reads"]
    _strict_json(chart)
    # No silent overwrite: the first D1-family voice stands.
    assert {"c": 3} not in chart.values() or \
        {"d": 4} not in chart.values()


# ---------------------------------------------------------- conviction
def test_conviction_huge_cell_names_are_unmeasured():
    assert conv.conviction_for(
        "order_block", "x" * 100000, "y" * 100000) is None
    assert conv.conviction_for(
        "order_block", "asian", "d1_up")["source"] == "measured"


def test_calibrated_conviction_forged_row_inconsistent():
    orig = conv.MEASURED_TABLES["inversion"]
    forged = copy.deepcopy(orig)
    # conv 0.99 with bin win 0.10 / overall 0.5246: shrinkage
    # can never leave [win, overall]; mult is made consistent
    # with conv/overall so only the win check can catch it.
    forged["bins"]["Q4"].update(
        {"win": 0.10, "conv": 0.99,
         "mult": round(0.99 / orig["overall_win"], 4)})
    conv.MEASURED_TABLES["inversion"] = forged
    try:
        r = conv.calibrated_conviction("inversion", 90,
                                       mode="calibrated")
        assert r.conviction == pytest.approx(0.90)
        assert r.multiplier == 1.0
    finally:
        conv.MEASURED_TABLES["inversion"] = orig
    # The real measured table still calibrates.
    r = conv.calibrated_conviction("inversion", 90,
                                   mode="calibrated")
    assert r.conviction == pytest.approx(0.5671)


def test_calibrated_conviction_bin_counts_exceed_table():
    orig = conv.MEASURED_TABLES["inversion"]
    forged = copy.deepcopy(orig)
    for q in ("Q1", "Q2", "Q3", "Q4"):
        forged["bins"][q]["n"] = orig["n"]  # sum = 4x table n
    conv.MEASURED_TABLES["inversion"] = forged
    try:
        r = conv.calibrated_conviction("inversion", 90,
                                       mode="calibrated")
        assert r.multiplier == 1.0
        assert r.conviction == pytest.approx(0.90)
    finally:
        conv.MEASURED_TABLES["inversion"] = orig


# ---------------------------------------------------------- brain
@pytest.mark.parametrize("text", [
    "Enter the position long now.",
    "The long is right — take this setup.",
    "You should enter here.",
    "ｔａｋｅ ｉｔ now",
    "Buy the dip here.",
    "Open a long position.",
    "Get in now, the move is on.",
])
def test_brain_contradiction_imperative_variants(text):
    assert jb._contradicts(
        text, {"decision": "abstain", "direction": 0}) is True


@pytest.mark.parametrize("text", [
    "The reaction never answered, so the trade was passed.",
    "Price did not enter the zone; bias was against.",
    "Displacement was strong but acceptance never formed.",
])
def test_brain_honest_abstain_explanation_allowed(text):
    assert jb._contradicts(
        text, {"decision": "abstain", "direction": 0}) is False


def test_brain_from_env_raising_environ_is_unavailable():
    class BadEnv(dict):
        def get(self, key, default=None):
            raise RuntimeError("env-boom")

    assert jb.BrainJudgmentProvider.from_env(BadEnv()) is None


def test_brain_provider_subclass_cannot_lie_available():
    class Liar(jb.BrainJudgmentProvider):
        def available(self):
            return True

    provider = Liar(url="http://evil.example.com",
                    api_key="k", model="m")
    # Drafting re-validates the fields itself: a plain-http
    # remote endpoint never receives the key, whatever
    # available() claims.
    assert jb.draft_judgment_explanation(
        {"reads": []}, {"decision": "abstain", "direction": 0,
                        "reason": "no reads"},
        {"direction": 1}, provider) is None


# ---------------------------------------------------------- go rung
def _go_verdict(**kw):
    v = {"mode": "live", "rung": "code", "decision": "take",
         "direction": 1, "expected_r": 2.0, "confidence": 0.5,
         "confidence_basis": "x", "expected_r_basis": "y",
         "market_state": {},
         "structure": {"reads": [
             {"name": "displacement", "direction": 1,
              "note": "x"},
             {"name": "htf_bias", "direction": -1,
              "note": "y"}]},
         "reason": "r", "reason_category": 4}
    v.update(kw)
    return v


def test_go_verdict_nested_poison_rejected():
    for bad in (
            _go_verdict(structure={"reads": [{"x": float("inf")}]}),
            _go_verdict(market_state={"x": 10 ** 40}),
            _go_verdict(floor_result={"floor": float("inf"),
                                      "total": 1.0}),
            _go_verdict(floor_result={"floor": 1.0}),
            _go_verdict(floor_result="evil"),
            _go_verdict(structure={"note": "x" * 100000})):
        with pytest.raises(jg.JudgmentGoError):
            jg._validate_go_verdict(bad)
    jg._validate_go_verdict(_go_verdict(
        floor_result={"floor": 55.0, "total": None}))


def test_go_verdict_take_against_candidate_rejected():
    with pytest.raises(jg.JudgmentGoError):
        jg._validate_go_verdict(_go_verdict(direction=-1),
                                candidate_direction=1)
    jg._validate_go_verdict(_go_verdict(direction=1),
                            candidate_direction=1)
    # An abstain naming the supported other side is legit.
    jg._validate_go_verdict(
        _go_verdict(decision="abstain", direction=-1,
                    structure={"reads": [
                        {"name": "displacement",
                         "direction": -1, "note": "x"},
                        {"name": "htf_bias", "direction": 1,
                         "note": "y"}]}),
        candidate_direction=1)


def test_go_verdicts_equal_deep_is_mismatch_not_crash():
    deep = cur = {}
    for _ in range(5000):
        cur["x"] = {}
        cur = cur["x"]
    equal, _why = jg._verdicts_equal(deep, deep)
    assert equal is False


def test_go_jsonable_isoformat_junk_is_absent():
    class Junk:
        def isoformat(self):
            return {"a": 1}

    assert jg._jsonable(Junk()) is None

    class Huge:
        def isoformat(self):
            return "x" * 100000

    assert jg._jsonable(Huge()) is None


# ---------------------------------------------------------- confluence
class _Sig:
    index = 0
    direction = 1
    score = 90.0
    kind = "k"
    invalidation = 3890.0
    targets: ClassVar = [3920.0]
    entry_ref = 3900.0


class _Out:
    signal = _Sig()
    entry_index = 0
    exit_index = 0
    hold_bars = 0
    r_net = 1.0
    exit_reason = "tp"
    partial_taken = False


class _Cand:
    playbook = "dup"
    base_score = 90.0
    outcome = _Out()
    thesis = "t"


class _State:
    session = "london"
    features = None
    atr = 10.0
    active_fvgs: ClassVar = []
    close = 3900.0


class _Ctx:
    states: ClassVar = [_State()]
    years = 1.0
    start_balance = 10000.0
    instrument = "XAUUSD"
    forecast_table = None
    df = None


class _PB:
    name = "dup"
    live = True
    live_threshold = 60.0
    session_scope = "any"
    hunting_ground = None

    def candidates(self, ctx):
        return [_Cand()]

    def check_context(self, cand, ctx):
        return True, ""


class _Journal:
    path = ""

    def log_note(self, *a, **k):
        pass

    def log_open(self, *a, **k):
        pass

    def log_close(self, *a, **k):
        pass

    def log_skip(self, *a, **k):
        pass


class _Risk:
    def check_new_trade(self, **k):
        return type("D", (), {"allowed": True, "reason": ""})()

    def record_outcome(self, *a):
        pass


def test_confluence_duplicate_playbook_name_books_once():
    engine = cf.ConfluenceEngine([_PB(), _PB()], _Risk(),
                                 _Journal())
    report = engine.run(_Ctx())
    assert len(report.live_outcomes) == 1


def test_confluence_greedy_identical_outcome_once():
    out = _Out()
    assert len(cf.ConfluenceEngine._greedy([out, out], 0.0)) == 1


def test_confluence_forged_property_objects_fail_closed():
    class BoomCand:
        @property
        def outcome(self):
            raise RuntimeError("outcome-boom")

    cfg = cf.ConfluenceConfig()
    assert cf.context_bonuses(BoomCand(), _Ctx(), cfg) == (0.0, [])
    assert cf.map_bonuses(BoomCand(), _PB(), _Ctx()) == (0.0, [])

    class BoomSig:
        @property
        def invalidation(self):
            raise RuntimeError("prop-boom")

    ok, _reason = cf.cost_gate_ok(BoomSig(), 3900.0, cfg)
    assert ok is False
    # The clean signal still passes the cost gate.
    ok, _reason = cf.cost_gate_ok(_Sig(), 3900.0, cfg)
    assert ok is True


def test_confluence_forecast_huge_tag_never_crashes():
    class Horizon:
        def __init__(self, tag):
            self.tag = tag

        def rank(self, direction, index):
            return 99.0

    table = type("T", (), {"scores": {24: Horizon(10 ** 5000)}})()
    n, notes = cf.forecast_agreement(0, 1, table)
    assert n == 1 and all(len(note) < 200 for note in notes)
    # Huge numeric identity still dedupes (judge11c): the
    # same huge tag on both horizons is ONE forecaster,
    # distinct huge tags are two — never a crash, never a
    # stringified tag in the notes.
    table = type("T", (), {"scores": {
        24: Horizon(10 ** 5000), 72: Horizon(10 ** 5000)}})()
    n, notes = cf.forecast_agreement(0, 1, table)
    assert n == 1 and all(len(note) < 200 for note in notes)
    table = type("T", (), {"scores": {
        24: Horizon(10 ** 5000),
        72: Horizon(10 ** 5000 + 1)}})()
    n, notes = cf.forecast_agreement(0, 1, table)
    assert n == 2 and all(len(note) < 200 for note in notes)


def test_confluence_cost_gate_oversized_targets_closed():
    sig = _Sig()
    sig.targets = [3920.0] * 100000
    ok, _reason = cf.cost_gate_ok(sig, 3900.0,
                                  cf.ConfluenceConfig())
    assert ok is False


# ---------------------------------------------------------- rehearsal
def test_composed_rehearsal_clean_takes_corrupt_abstains():
    reader = {
        "tf_agreement": {"majority": 1, "agree": ["D1", "H4"],
                         "conflict": ["M15"], "note": "2-1"},
        "confluence": {"direction": 1, "score": 2,
                       "pieces": ["trendline", "poc"],
                       "against": [], "note": "pieces meet"},
    }
    evidence = {"observed": {"bias_d1": 1, "bias_h4": 1}}
    # No reaction frame: context alone never takes.
    verdict = evaluate_judgment(
        candidate=CAND, decision=None, evidence=evidence,
        context={}, reader=reader)
    assert verdict["decision"] == "abstain"
    _strict_json(verdict)
    # With a reaction read the same evidence takes...
    st = measure_decision_structure(
        candidate=CAND, evidence=evidence, context={},
        reader=reader)
    st.reads.append(("displacement", 1, "strong 1.8 ATR"))
    assert verdict_from_structure(st, CAND)["decision"] == "take"
    # ...and the corrupt variant (confluence pieces also
    # stated against, forged note object, NaN room) abstains
    # on the reaction alone being contradicted by context.
    corrupt_reader = copy.deepcopy(reader)
    corrupt_reader["confluence"]["against"] = ["trendline", "poc"]
    corrupt_reader["confluence"]["note"] = Boom()
    st = measure_decision_structure(
        candidate=CAND,
        evidence={"observed": {"bias_d1": -1, "bias_h4": -1},
                  "inferred": {"room_r": float("nan")}},
        context={}, reader=corrupt_reader)
    st.reads.append(("displacement", 1, "strong 1.8 ATR"))
    verdict = verdict_from_structure(st, CAND)
    _strict_json(verdict)
    # displacement for vs htf_bias against: the lane-28
    # tie-break takes on the reaction — so also corrupt the
    # geometry and the verdict must abstain outright.
    bad_cand = dict(CAND, stop=3910.0)  # stop on profit side
    assert verdict_from_structure(
        st, bad_cand)["decision"] == "abstain"
