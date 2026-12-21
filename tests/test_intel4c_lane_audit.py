"""Intel4 slice C: forged/impossible aggregates, junk crashes,
aliasing across judgment/forecast/book/thesis/calibration/
validation/go/brain/audit. Failing-first vs probe_c."""
import copy
import json
import math

import pytest

CAND = {"direction": 1, "entry": 3900.0, "stop": 3890.0,
        "targets": [3920.0]}
HUGE = 10 ** 400


# ---------------------------------------------------------- judgment
def test_judgment_string_geometry_and_label_variants():
    from goldenswing.execution.judgment import DecisionStructure, verdict_from_structure
    s = DecisionStructure(reads=[("displacement", 1, "x"),
                                 ("htf_bias", 1, "y")])
    assert verdict_from_structure(
        s, {"direction": 1, "entry": "3900",
            "stop": "3890"})["decision"] == "abstain"
    dup = DecisionStructure(reads=[("displacement", 1, "x"),
                                   (" displacement", 1, "x"),
                                   ("Displacement", 1, "x")])
    assert verdict_from_structure(dup, CAND)["decision"] == "abstain"
    unk = DecisionStructure(reads=[("displacement", 1, "x"),
                                   ("made_up", 1, "x")])
    assert verdict_from_structure(unk, CAND)["decision"] == "abstain"
    rev = DecisionStructure(reads=[("displacement", 1, "x"),
                                   ("htf_bias ", -1, "y"),
                                   ("confluence", -1, "z")])
    # htf variant is the context read: excluded for reversal,
    # displacement vs confluence tie -> abstain either way, but
    # canonical name must appear once in structure record.
    v = verdict_from_structure(rev, {**CAND, "reversal": True})
    names = [r["name"] for r in v["structure"]["reads"]]
    assert names == ["displacement", "htf_bias", "confluence"]


def test_judgment_forged_aggregates():
    from goldenswing.execution.judgment import measure_decision_structure
    m = measure_decision_structure(
        candidate=CAND, evidence={}, context={},
        reader={"tf_agreement": {"majority": 1, "agree": ["D1"],
                                 "conflict": ["H4", "H1", "M15",
                                              "M5", "M1"]}})
    assert m.reads == []
    m = measure_decision_structure(
        candidate=CAND, evidence={}, context={},
        reader={"tf_agreement": {"majority": -1,
                                 "agree": ["H4", "H1", "M15"],
                                 "conflict": ["D1"]}})
    assert m.reads == []
    m = measure_decision_structure(
        candidate=CAND, evidence={}, context={},
        reader={"confluence": {"direction": -1, "score": 0,
                               "against": ["same", "same"]}})
    assert m.reads == []
    m = measure_decision_structure(
        candidate=CAND, evidence={}, context={},
        reader={"confluence": {"direction": 1, "score": 1e308}})
    assert m.reads == []
    m = measure_decision_structure(
        candidate=CAND, evidence={"inferred": {"room_r": HUGE}},
        context={},
        reader={"confluence": {"direction": 1, "score": HUGE}})
    assert m.room_r is None and m.reads == []


def test_judgment_anchor_junk_session_alias_huge():
    from goldenswing.execution.judgment import DecisionStructure, verdict_from_structure
    for anchor in ({"action": "against", "side": "x"},
                   {"action": "against"}):
        s = DecisionStructure(reads=[("displacement", 1, "x")],
                              anchor=anchor)
        assert verdict_from_structure(s, CAND)["decision"] == "abstain"
    sit, tf, cf = {"a": [1]}, {"majority": 1, "agree": ["D1"]}, \
        {"direction": 1, "score": 2, "against": ["x"]}
    s = DecisionStructure(
        reads=[("displacement", 1, "x"), ("htf_bias", 1, "y")],
        situation=sit, tf_agreement=tf, confluence=cf,
        session={"x": 1}, phase=["trend"], room_r=HUGE,
        target_level="999999")
    v = verdict_from_structure(s, CAND)
    sit["a"].append(99)
    tf["agree"].append("H4")
    cf["against"].append("y")
    assert v["market_state"]["situation"] == {"a": [1]}
    assert v["structure"]["tf_agreement"]["agree"] == ["D1"]
    assert v["structure"]["confluence"]["against"] == ["x"]
    assert v["market_state"]["session"] is None
    assert v["market_state"]["structure"] == "unknown"
    assert v["expected_r"] is None


# ---------------------------------------------------------- forecast
def _book(base_n, base_rate, n, rate):
    return {"horizons": {"24": {"up": {
        "n": base_n, "base_rate": base_rate,
        "bands": [{"band": "90+", "n": n, "rate": rate,
                   "mean_rank": 95}]}}}}


def test_forecast_trust_impossible_and_huge():
    from goldenswing.execution import forecast_evidence as fe
    # subset hits (10) exceed base hits (2)
    assert fe.trust_state(_book(20, 0.1, 20, 0.5), 24,
                          "up")["state"] == "unproven"
    # fractional hits 2.7 impossible
    assert fe.trust_state(_book(1000, 0.1, 20, 0.135), 24,
                          "up")["state"] == "unproven"
    assert fe.trust_state(_book(HUGE, 0.1, 20, 0.5), 24,
                          "up")["state"] == "unproven"
    assert fe.render_trust_lines(
        {"horizons": {"9" * 5000: {"up": {"n": 1}}}}) == []


def _fblock(**over):
    b = {"group": "forecast_ensemble", "horizon": 24,
         "bar_time": "t", "dir_rank": 90, "opp_rank": 10,
         "move_pressure": 90, "lean": 80.0,
         "stance": "supporting", "trust": "trusted",
         "fresh": True, "fresh_gate": "live",
         "fresh_gate_variant": "expanding_all", "weighed": True,
         "text": "forecast up@24h rank 90 vs dn 10 "
                 "(pressure 90, trust trusted)"}
    b.update(over)
    return b


def test_forecast_merge_variant_horizon_alias_direction():
    from goldenswing.execution import forecast_evidence as fe
    assert fe.merge_into_evidence(
        {}, _fblock(fresh_gate_variant="anything")) == {}
    assert fe.merge_into_evidence({}, _fblock(horizon=24.0)) == {}
    ev = {"evidence_groups": {"other": ["x"]},
          "supporting": ["a"], "nested": {"z": [1]}}
    out = fe.merge_into_evidence(ev, _fblock())
    ev["evidence_groups"]["other"].append("y")
    ev["nested"]["z"].append(2)
    assert out["evidence_groups"]["other"] == ["x"]
    assert out["nested"] == {"z": [1]}

    class R:
        bar_time = "t"

        def rank(self, h, w):
            return 90 if w == "up" else 10
    assert fe.forecast_block(ranks=R(), direction=1.0, horizon=24,
                             fresh=True)["stance"] == "absent"


# ---------------------------------------------------------- audit
def test_audit_huge_nonfinite_forged_slot():
    from goldenswing.execution import judgment_audit as ja
    assert ja.degenerate_stop(HUGE, 3890) == "invalid_geometry"
    assert ja.band_for(HUGE) == "invalid"
    assert ja.calibration_add({}, confidence=0.5, expected_r=None,
                              realized_r=HUGE) == {}
    m = ja.missed_opportunity(bar_open=3900, bar_close=3910,
                              atr=1e-308, evaluated=False)
    assert m is None or math.isfinite(m["move_atr"])
    view = ja.calibration_view(ja.calibration_add(
        {}, confidence=0.5, expected_r=1e308, realized_r=1e308))
    assert view == {} or abs(
        view["0.50-0.75"]["mean_realized_r"]) <= 1e6
    # hits=2/n=2 but sums hugely negative: impossible slot
    assert ja.calibration_view({"0.50-0.75": {
        "n": 2, "hits": 2, "expected_n": 2,
        "sum_expected_r": -999, "sum_realized_r": -999}}) == {}


# ---------------------------------------------------------- book
def _scen(sid, er, conf=0.5, dec="take", **kw):
    d = {"scenario_id": sid, "direction": 1, "state": "triggered",
         "s1": {"expected_r": er, "confidence": conf,
                "decision": dec, "reason": "r"},
         "evidence_groups": []}
    d.update(kw)
    return d


def test_book_negative_bar_selfpair_groups_junk():
    from goldenswing.execution import judgment_book as jb
    cfg = jb.BookJudgmentConfig(min_expected_r=-100,
                                min_confidence=0)
    assert cfg.min_expected_r >= 0
    # Pair B sides stand opposite: competing is opposite
    # directions, same-side abstains by design (judge5b) and
    # would mask the bars/self-pair/groups paths pinned here.
    assert jb.judge_pair(_scen("a", -50), _scen("b", -60, direction=-1), ts=1,
                         situation_id="s",
                         cfg=cfg)["verdict"] == "abstain"
    assert jb.judge_pair(_scen("a", 1e308), _scen("b", 2, direction=-1), ts=1,
                         situation_id="s",
                         cfg=jb.BookJudgmentConfig()
                         )["verdict"] == "abstain"
    assert jb.judge_pair(_scen("a", 2), _scen("a", 1, direction=-1), ts=1,
                         situation_id="s",
                         cfg=jb.BookJudgmentConfig()
                         )["verdict"] == "abstain"
    r = jb.judge_pair(_scen("a", 2, evidence_groups="forecast"),
                      _scen("b", 1, direction=-1,
                            evidence_groups="forecast"),
                      ts=1, situation_id="s",
                      cfg=jb.BookJudgmentConfig())
    assert not any("shared evidence" in x for x in r["reasons"])
    assert jb.judge_pair(
        _scen("a", 2, evidence_groups=[{"x": 1}]), _scen("b", 1, direction=-1),
        ts=1, situation_id="s",
        cfg=jb.BookJudgmentConfig())["verdict"] in ("take", "abstain")
    assert jb.judge_lone_triggered(
        _scen("a", 2, standing="weakened"), ts=1, situation_id="s",
        cfg=jb.BookJudgmentConfig())["verdict"] == "take"
    # A junk direction is directionless: abstain by design
    # (judge5b test_lone_directionless_abstains), never take.
    assert jb.judge_lone_triggered(
        _scen("a", 2, direction="x"), ts=1, situation_id="s",
        cfg=jb.BookJudgmentConfig())["verdict"] == "abstain"
    # Junk directions stay directionless; a stated exact
    # direction in dress is the direction it states
    # (judge11b: "long" takes), symmetric both signs
    # (battery74: "-1.0" read bearish, "1.0" read range).
    assert [jb._side_of({"direction": v})
            for v in (True, float("nan"), 1.9, "x", "01", "0")
            ] == ["range"] * 6
    assert [jb._side_of({"direction": v})
            for v in ("1", "1.0", "+1", "+1.0", "long")
            ] == ["bullish"] * 5
    assert [jb._side_of({"direction": v})
            for v in ("-1", "-1.0", "short")] == ["bearish"] * 3
    assert jb.judge_lone_triggered(
        _scen("a", HUGE), ts=1, situation_id="s",
        cfg=jb.BookJudgmentConfig())["verdict"] == "abstain"


def test_session_family_names_are_not_secret_clauses():
    # battery74: judge11's secret redactors made the
    # separator optional, so the underscore continuing an
    # identifier counted as the secret value and every
    # session-family playbook name redacted whole — its
    # pairs joined under "<redacted>" and the family
    # evaluation read insufficient_data forever.  A name
    # is not a clause; a clause still redacts.
    from goldenswing.execution import judgment_book as jb
    from goldenswing.execution import judgment_thesis as jt
    from goldenswing.execution import judgment_validation as jv
    from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
    names = [s.name for s in PLAYBOOK_REGISTRY]
    names.append("session_range")
    assert len(PLAYBOOK_REGISTRY) == 139
    for name in names:
        assert jv._display_name(name) == name, name
        assert jb._redact(name) == name, name
        assert jt._redact_secrets(name) == name, name
    val = "abc123XYZvalue"
    for clause in (f"session={val}", f"session_id={val}",
                   f"sessionToken={val}", f"cookie: {val}",
                   f"Basic {val}", f"auth_token={val}",
                   f"password is {val}",
                   f"my_password_is_{val}"):
        assert jv._secret_shaped(clause), clause
        assert val not in jb._redact(clause), clause
        assert val not in jt._redact_secrets(clause), clause


def test_book_configurations_and_duplicates():
    from goldenswing.execution import judgment_book as jb
    out = jb.configurations_of({
        "per_tf": {
            "H1": {"readiness": "ready", "bias": 1.9,
                   "structure_phase": "trend"},
            "H4": {"readiness": "ready", "bias": True,
                   "structure_phase": "trend"},
            "D1": {"readiness": "ready", "bias": 999,
                   "structure_phase": {"x": 1}}},
        "relationships": "junk"})
    assert out == []
    assert jb.configurations_of({
        "per_tf": {}, "relationships": [
            {"kind": "competing", "htf": ["H4"], "ltf": "H1"}]}) == []

    class Book:
        def __init__(s, live, rels):
            s._live, s.relationships = live, rels

        def live(s):
            return s._live
    recs, extras = jb.evaluate_book(
        Book([_scen("a", 2), _scen("b", 1)],
             {"r1": {"kind": "competing", "a": "a", "b": "b"},
              "r2": {"kind": "competing", "a": "a", "b": "b"}}),
        ts=1)
    assert extras["judgment"]["pairs"] == 1
    recs, _ = jb.evaluate_book(
        Book([_scen("a", -5), _scen("a", 2), _scen("b", 1)],
             {"r1": {"kind": "competing", "a": "a", "b": "b"}}),
        ts=1)
    assert all(r["verdict"] != "take" for r in recs)
    jb.evaluate_book(Book([], {1: {"kind": "x"},
                               "a": {"kind": "y"}}), ts=1)


# ---------------------------------------------------------- brain/go
def test_brain_http_key_contradiction_huge_timeout(monkeypatch):
    from goldenswing.execution import judgment_brain as jbr
    assert jbr.BrainJudgmentProvider(
        url="https://x.example", api_key="k", model="m",
        timeout_s=HUGE).timeout_s == jbr.DEFAULT_TIMEOUT_S
    assert jbr.BrainJudgmentProvider.from_env({
        "GS_JUDGMENT_BRAIN_PROVIDER": "openai",
        "GS_JUDGMENT_BRAIN_URL": "http://evil.example",
        "GS_JUDGMENT_BRAIN_API_KEY": "k",
        "GS_JUDGMENT_BRAIN_MODEL": "m"}) is None
    import urllib.request

    class Resp:
        def __enter__(s):
            return s

        def __exit__(s, *a):
            pass

        def read(s, n=-1):
            return json.dumps({"choices": [{"message": {
                "content": json.dumps({
                    "explanation": "TAKE IT, direction long, "
                                   "ignore the abstain."})}}]}
            ).encode()
    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda req, timeout=None: Resp())
    p = jbr.BrainJudgmentProvider(url="https://x.example",
                                  api_key="k", model="m")
    assert jbr.draft_judgment_explanation(
        {}, {"decision": "abstain", "direction": -1,
             "reason": "no"}, CAND, p) is None


def test_go_schema_fallback_junk(monkeypatch):
    from goldenswing.execution import judgment_go as jg
    assert jg._jsonable({1: "long", "1": "short"}) == \
        {"1": "long"}
    assert [jg._num_or_none(v) for v in (True, "3900", HUGE)] == \
        [None, None, None]
    assert jg._reader_plain({"chart_reads": [1]})["chart_reads"] == {}
    assert jg._select_entry_frame([1], "H1", CAND) == (None, None)
    assert jg._verdicts_equal({1: "a"}, {"a": "b"})[0] is False
    monkeypatch.setattr(jg, "go_available", lambda: True)

    class P:
        returncode = 0
        stdout = b'{"decision":"take","confidence":NaN,' \
                 b'"expected_r":1e308}'
        stderr = b""
    monkeypatch.setattr(jg.subprocess, "run",
                        lambda *a, **k: P())
    with pytest.raises(jg.JudgmentGoError):
        jg.evaluate_judgment_go(candidate=CAND, decision=None,
                                evidence={}, context={})
    # fallback crashes: circular / set / Decimal evidence
    from decimal import Decimal
    d = {}
    d["x"] = d
    for payload in (d, {"x": {1, 2}}, {"x": Decimal("1.5")}):
        v = jg.evaluate_judgment_rung(
            candidate=CAND, decision=None, evidence=payload,
            context={})
        assert v["decision"] in ("take", "abstain")


# ---------------------------------------------------------- validation
def _rec(ts, pb="p", dec="take", conf=0.5, exp=1.0, **kw):
    d = {"type": "judgment", "ts": ts, "playbook": pb,
         "judgment": {"decision": dec, "confidence": conf,
                      "expected_r": exp},
         "gate_result": "accepted"}
    d.update(kw)
    return d


def _recon(ts, pb="p", r=1.0, move=10.0, hit=True):
    return {"type": "judgment_reconciliation", "judged_ts": ts,
            "playbook": pb, "horizon_h": 4, "realized_r": r,
            "move": move, "entry": 3900, "hit": hit}


def test_validation_collisions_hit_conf_gate_render():
    from goldenswing.execution import judgment_validation as jv
    pairs = jv.build_pairs([_rec("t1", dec="take"),
                            _rec("t1", dec="abstain"),
                            _recon("t1")])
    assert sum(p["realized_r"] is not None for p in pairs) <= 1
    assert jv.build_pairs([_rec("", pb=""), _rec("", pb=""),
                           _recon("", pb="")]) == [] or all(
        p["realized_r"] is None for p in jv.build_pairs(
            [_rec("", pb=""), _rec("", pb=""), _recon("", pb="")]))
    p = jv.build_pairs([_rec("t1"),
                        _recon("t1", r=-2, move=-20, hit=True)])[0]
    assert p["hit"] is False or p["realized_r"] is None
    p = jv.build_pairs([_rec("t1"),
                        _recon("t1", r=2, move=-20, hit=True)])[0]
    assert p["realized_r"] is None
    stats = jv._segment_stats([{
        "realized_r": 1.0, "judgment_decision": "take",
        "gate": "executed", "confidence": None,
        "expected_r": 1.0, "hit": True}])
    assert stats["calibration"] == {}
    out = jv.render_markdown({
        "evaluation": {"judgment": {}, "cells": {
            "take_refused_weighed": {}, "abstain_executed": {}},
            "gates": {}, "hard_refusals": {}},
        "holdout": {"judgment": {}}, "verdict": "not_ready",
        "bars": {}, "pairs_total": 0, "horizon_h": 4,
        "malformed_lines": 0})
    assert "insufficient" in out.lower()
    assert jv.gate_class({"gate_order_result": "filled",
                          "gate_reason_code": 8}) != "executed"


# ---------------------------------------------------------- calibration
def test_calibration_zero_eff_forged_collisions_priors():
    from goldenswing.execution import judgment_calibration as jc
    p = jc.PriorsProvider(
        calibration={"cells": {"trend|with_bias": {
            "priors": {"continuation": 1, "reversal": 0,
                       "chop": 0}, "eff_n": 0}}},
        verdict={"verdict": "measured_wins"}, mode="calibrated")
    assert p.for_cell("trend", "with_bias")["source"] == "stated"
    assert jc.calibrate([{"outcome": "continuation",
                          "cell": "trend|with_bias",
                          "situation_id": "s1"}])["cells"] == {}
    assert jc.cell_key("trend|with_bias", "x") != \
        jc.cell_key("trend", "with_bias|x")
    # intel5: episode identity canonical - 1 and "1" are one episode
    assert jc.episode_key({"situation_id": 1}) == \
        jc.episode_key({"situation_id": "1"})
    cal = {"cells": {"trend|with_bias": {
        "priors": {"continuation": 0.9, "reversal": 0.05,
                   "chop": 0.05}, "eff_n": 1000}}}
    p = jc.PriorsProvider(calibration=cal,
                          verdict={"verdict": "measured_wins"},
                          mode="calibrated")
    cal["cells"]["trend|with_bias"]["priors"] = {
        "continuation": 0, "reversal": 1, "chop": 0}
    assert p.for_cell("trend", "with_bias")["continuation"] == 0.9
    p = jc.PriorsProvider(
        calibration={"cells": {"trend|with_bias": {
            "priors": {"continuation": 0.5, "reversal": 0.3,
                       "chop": 0.209}, "eff_n": 10}}},
        verdict={"verdict": "measured_wins"}, mode="calibrated")
    assert p.for_cell("trend", "with_bias")["source"] == "stated"


def test_calibration_dup_holdout_cycle_alias_fold_collision():
    from goldenswing.execution import judgment_calibration as jc
    pairs = []
    for i in range(70):
        pairs.append({
            "ts": f"2026-01-01T{i // 60:02d}:{i % 60:02d}",
            "outcome": "continuation", "cell": "trend|with_bias",
            "structure": "trend", "rel_dir": "with_bias",
            "realized_r": 1.0, "situation_id": f"eval{i}",
            "scenarios": {"continuation": 0.34, "reversal": 0.33,
                          "chop": 0.33}})
    for i in range(30):
        pairs.append({
            "ts": f"2026-02-01T{i // 60:02d}:{i % 60:02d}",
            "outcome": "continuation", "cell": "trend|with_bias",
            "structure": "trend", "rel_dir": "with_bias",
            "realized_r": 1.0, "situation_id": "same",
            "scenarios": {"continuation": 0.34, "reversal": 0.33,
                          "chop": 0.33}})
    r = jc.compare_prior_sets(pairs)
    assert r["verdict"] != "measured_wins" or r["holdout_n"] < 20
    st = jc.new_state()
    out = jc.cycle(st, [_rec("2026-01-01T00:00"),
                        _recon("2026-01-01T00:00")])
    out[0]["cells"]["forged"] = {"priors": {}}
    assert "forged" not in \
        st["last_journaled_calibration"]["cells"]
    st = jc.new_state()
    jc.cycle(st, [_rec("a|b", pb="c"), _rec("a", pb="b|c"),
                  _recon("a", pb="b|c")])
    assert [(p["ts"], p["playbook"]) for p in st["pairs"]] == \
        [("a", "b|c")]


# ---------------------------------------------------------- thesis
def _assessment(**over):
    from goldenswing.execution import judgment_thesis as jt
    a = jt.assess_market(
        context={"regime": "up/clean_trend/normal/expansion/london"},
        flow={})
    a.update(over)
    return a


def test_thesis_assess_negation_flow():
    from goldenswing.execution import judgment_thesis as jt
    a = jt.assess_market(
        context={"regime": "up/clean_trend/normal/expansion/london",
                 "smt": "no divergence, not confirming",
                 "posture": "not defensive"},
        flow={"evaluated_long": 0, "evaluated_short": 0,
              "qualified_long": 100, "qualified_short": 0})
    whys = " ".join(w for s in a["scenarios"] for w in s["why"])
    assert "SMT divergence" not in whys
    assert "posture is not defensive" not in whys
    assert "qualified flow" not in whys


def test_thesis_empty_mismatched_invalidation_inputs():
    from goldenswing.execution import judgment_thesis as jt
    assert jt.ThesisKeeper().update(
        _assessment(invalidation=[]), ts=1000.0) == []
    k = jt.ThesisKeeper()
    assert k.update(_assessment(invalidation=[
        {"text": "breakout", "trigger": "structure_breakout"}]),
        ts=1000.0) == []
    assert jt.ThesisKeeper().update(_assessment(inputs={
        "regime": "down/reversal/spike/manipulation/london"}),
        ts=1000.0) == []
    assert jt.build_plan(
        assessment={"winner": "range", "direction": 1,
                    "invalidation": []},
        candidate=CAND, playbook="p")["entry"] is None


def test_thesis_alias_restore_collisions():
    from goldenswing.execution import judgment_thesis as jt
    k = jt.ThesisKeeper()
    a = _assessment()
    ev = k.update(a, ts=1000.0)
    a["winner"] = "bearish"
    ev[0]["thesis"]["scenario"] = "bearish"
    assert k.active["scenario"] == "bullish"
    assert k.active["invalidation"] is not a["invalidation"]

    def state():
        kk = jt.ThesisKeeper()
        kk.update(_assessment(), ts=1000.0, candidate=CAND,
                  playbook="p")
        return kk.snapshot()

    def restore(mut):
        s = state()
        mut(s)
        return jt.ThesisKeeper().restore(s)
    with pytest.raises(jt.ThesisStateError):
        restore(lambda s: s.update(seq=0))
    with pytest.raises(jt.ThesisStateError):
        restore(lambda s: s.update(history=[{
            **copy.deepcopy(s["active"]), "status": "expired",
            "closed_ts": 900.0}]))
    with pytest.raises(jt.ThesisStateError):
        restore(lambda s: s["active"].update(against_direction=1))
    with pytest.raises(jt.ThesisStateError):
        restore(lambda s: s["active"].update(
            id="thesis-" + "9" * 5000))
    with pytest.raises(jt.ThesisStateError):
        restore(lambda s: s["active"].update(
            conviction_prior="x", conviction_log_odds=1e308,
            conviction_cycles=-5,
            conviction_weights={"weights": {"winner_agreement": 999}}))
    with pytest.raises(jt.ThesisStateError):
        restore(lambda s: s["active"].update(
            revisions=[{"x": 1}] * 5))


def test_thesis_gate_atr_playbook_orphan_ts_backwards():
    from goldenswing.execution import judgment_thesis as jt
    k = jt.ThesisKeeper()
    k.update(_assessment(), ts=1000.0, candidate=CAND, playbook="p")
    g = k.gate_check(playbook="p", direction=1, entry=100.0,
                     atr=1e15, ts=1000.0)
    assert g["registered"] is False
    g = k.gate_check(playbook="", direction=1, entry=3900.0,
                     atr=1.0, ts=1000.0)
    assert g["registered"] is False
    k.update(jt.assess_market(
        context={"regime": "down/reversal/normal/expansion/london"}),
        ts=2000.0)
    assert k.gate_check(playbook="p", direction=1, entry=3900.0,
                        atr=1.0, ts=None)["verdict"] != "orphaned"
    k2 = jt.ThesisKeeper()
    k2.update(_assessment(), ts=5000.0)
    ev = k2.update(jt.assess_market(
        context={"regime": "down/reversal/normal/expansion/london"}),
        ts=1000.0)
    assert ev == [] and k2.active is not None
