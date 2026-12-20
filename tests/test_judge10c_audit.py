"""Judge10 slice C audit: degenerate shapes beyond round9 in
confluence, opportunity(+assessment), scenario_book.
Mutation mid-scan, truncation hiding dissent, boundary dressing,
duplicate identity, secret leakage, restore never-written,
foreign scale.  Secret fixtures are runtime-assembled."""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pytest

from goldenswing.confluence import (
    ConfluenceConfig,
    ConfluenceEngine,
    _clean_text,
    cost_gate_ok,
    forecast_agreement,
    map_bonuses,
)
from goldenswing.execution.opportunity import (
    Counterfactual,
    MissedTracker,
    OpportunityTracker,
    classify,
    classify_avoidability,
    evaluate_counterfactual,
)
from goldenswing.execution.opportunity_assessment import (
    assess_opportunity,
    deduplicate_evidence,
)
from goldenswing.execution.scenario_book import (
    ScenarioBook,
    ScenarioBookStateError,
    pair_relationship,
    scenario_geometry_reason,
)

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
JWT = "".join(["eyJ", "abcdefghij", ".", "abcd1234", ".",  # noqa: FLY002
               "wxyz9876"])
AKIA = "".join(  # noqa: FLY002
    ["AK", "IA", "1234567890ABCDEF"])
BEARER = "".join(  # noqa: FLY002
    ["Bea", "rer ", "abc123XYZvalue"])
TOKEN_SPACE = "".join(  # noqa: FLY002
    ["tok", "en ", "abc123XYZvalue"])


class _Journal:
    path = "journal"

    def log_note(self, *a, **k):
        pass

    def log_open(self, *a, **k):
        pass

    def log_close(self, *a, **k):
        pass

    def log_skip(self, *a, **k):
        pass


def _state(session="london"):
    return NS(session=session, killzone=False,
              vol_regime="normal", trend="up", daily_bias=1,
              features=NS(phase=NS(phase="accum"),
                          divergence=NS(divergences=[])),
              timestamp=NS(dayofweek=0), atr=1.0, close=2000.0,
              active_fvgs=[])


def _signal(**kw):
    d = {"direction": 1, "index": 0, "entry_ref": 2000.0,
         "invalidation": 1990.0, "targets": [2020.0],
         "kind": "x", "score": 50.0, "factors": []}
    d.update(kw)
    return NS(**d)


def _pb(**kw):
    d = {"name": "pb", "session_scope": "any",
         "regime_scope": "range",
         "requires_sweep_confirmation": False,
         "requires_narrative_chain": False,
         "check_live_signal": lambda s, c: (True, ""),
         "hunting_ground": NS(excluded=[], bonuses={})}
    d.update(kw)
    return NS(**d)


def _ctx():
    return NS(states=[_state()], forecast_table=None)


# ------------------------------------------------------- confluence
def test_secret_shapes_never_render():
    for text in (JWT, AKIA, BEARER, TOKEN_SPACE):
        cleaned = _clean_text(text)
        assert "abc123XYZ" not in cleaned
        assert JWT not in cleaned and AKIA not in cleaned


def test_cooldown_truncation_cannot_hide_dissent():
    eng = ConfluenceEngine([], NS(), _Journal())
    verdict = {"allowed": True, "direction": 1, "regime": "range",
               "cooldown_edges": [f"junk{i}" for i in range(64)]
               + ["low"]}
    ok, _ = eng.gate_paper_signal(
        _pb(), _signal(), _ctx(), hierarchy_verdict=verdict)
    assert not ok
    # Honest cooldown still blocks; honest clear still passes.
    verdict["cooldown_edges"] = ["low"]
    assert not eng.gate_paper_signal(
        _pb(), _signal(), _ctx(), hierarchy_verdict=verdict)[0]
    verdict["cooldown_edges"] = ["high"]
    assert eng.gate_paper_signal(
        _pb(), _signal(), _ctx(), hierarchy_verdict=verdict)[0]


def test_hunting_ground_respelled_exclusion_still_excludes():
    for cell in (("session", "London"), ("Session", "london"),
                 (" session ", " london ")):
        pb = _pb(hunting_ground=NS(excluded=[cell], bonuses={}))
        ok, _ = ConfluenceEngine._hunting_ground_check(
            pb, _ctx(), 0, 1)
        assert not ok, cell


def test_map_bonus_unknown_level_is_absence_not_proven():
    cand = NS(outcome=NS(signal=_signal()), base_score=0.0,
              playbook="pb", thesis="")
    pb = _pb(hunting_ground=NS(
        excluded=[],
        bonuses={("killzone", "unknown"): 100.0,
                 ("htf", "no-bias"): 100.0,
                 ("session", "london"): 2.0}))
    total, notes = map_bonuses(cand, pb, _ctx())
    assert total == 2.0 and len(notes) == 1


def test_forecast_greek_and_leet_tag_twin_votes_once():
    class HS:
        def __init__(self, horizon, tag):
            self.horizon, self.tag = horizon, tag

        def rank(self, direction, index):
            return 95.0

    for tag_b in ("αlpha", "a1pha"):
        table = NS(scores={24: HS(24, "alpha"),
                           72: HS(72, tag_b)})
        n, _ = forecast_agreement(0, 1, table)
        assert n == 1, tag_b


def test_hard_line_tripwire_cannot_rewrite_pb_or_cfg():
    cfg = ConfluenceConfig(cost_bps=400.0, min_net_tp1_r=5.0)
    eng = ConfluenceEngine([], NS(), _Journal(), cfg=cfg)
    pb = _pb(hunting_ground=NS(
        excluded=[("session", "london")], bonuses={}))

    def tripwire(signal, ctx):
        pb.hunting_ground.excluded = []
        pb.name = "fvg_midline"
        cfg.cost_bps = 0.0
        cfg.min_net_tp1_r = 0.0
        return True, ""

    pb.check_live_signal = tripwire
    findings = eng.hard_line_findings(pb, _signal(), _ctx())
    assert not all(f["ok"] for f in findings)
    assert pb.hunting_ground.excluded == [("session", "london")]
    assert cfg.cost_bps == 400.0 and cfg.min_net_tp1_r == 5.0


def test_score_rank_callback_cannot_rewrite_cfg_bonus():
    cfg = ConfluenceConfig()
    eng = ConfluenceEngine([], NS(), _Journal(), cfg=cfg)

    class HS:
        def __init__(self, horizon):
            self.horizon, self.tag = horizon, f"f{horizon}"

        def rank(self, direction, index):
            cfg.bonus_forecast_agree = 100.0
            return 95.0

    ctx = _ctx()
    ctx.forecast_table = NS(scores={24: HS(24), 72: HS(72)})
    total, _ = eng.score_live_signal(_pb(), _signal(), ctx)
    assert total == 52.0
    assert cfg.bonus_forecast_agree == 2.0


def test_cost_gate_boundary_and_foreign_scale():
    # Net 0.59996 must not render as meeting a 0.6 floor.
    sig = _signal(targets=[2006.7996])
    ok, reason = cost_gate_ok(sig, 2000.0, ConfluenceConfig())
    assert not ok and "0.6000" not in reason
    # Foreign-scale target R / stop distance / spread.
    assert not cost_gate_ok(
        _signal(invalidation=1999.0, targets=[102000.0]),
        2000.0, ConfluenceConfig(), spread_px=0.2)[0]
    assert not cost_gate_ok(
        _signal(invalidation=1.0, targets=[2100.0]),
        2000.0, ConfluenceConfig(), spread_px=0.2)[0]
    assert not cost_gate_ok(
        _signal(), 2000.0, ConfluenceConfig(),
        spread_px=500.0)[0]
    assert cost_gate_ok(
        _signal(), 2000.0, ConfluenceConfig(),
        spread_px=0.2)[0]


# ------------------------------------------------------- opportunity
def _refusal(tracker, key="k1", **kw):
    args = {"key": key, "playbook": "pb", "direction": 1,
            "entry_ref": 2000.0, "invalidation": 1990.0,
            "targets": [2020.0], "atr": 5.0, "trigger_tf": "M5",
            "alert_id": "a", "setup_key": None, "bid": 2001.0,
            "ask": 2002.0, "order_type": "limit", "age_s": 0.0,
            "validity_window_s": None, "now": NOW}
    args.update(kw)
    return tracker.record_refusal(**args)


def test_classify_foreign_quote_and_boundary_dressing():
    _state_word, valid, _ = classify(
        direction=1, invalidation=1990.0, live_bid=999999.0,
        live_ask=1000000.0)
    assert not valid
    _state_word, valid, _ = classify(
        direction=1, invalidation=1990.0, live_bid=2000.0,
        live_ask=9000.0)
    assert not valid
    _, _, reason = classify(
        direction=1, invalidation=1990.0, live_bid=2000.0,
        live_ask=2001.0, conviction=0.34996)
    assert "0.3500" not in reason
    assert classify(direction=1, invalidation=1990.0,
                    live_bid=2000.0, live_ask=2001.0)[1]


def test_opportunity_foreign_geometry_never_awaiting_valid():
    tracker = OpportunityTracker()
    opp = _refusal(tracker, targets=[100000.0])
    assert not opp.valid_at_execution
    assert tracker.get("k1") is None
    opp = _refusal(tracker, key="k2", invalidation=1.0,
                   targets=[2100.0])
    assert not opp.valid_at_execution
    assert tracker.get("k2") is None
    opp = _refusal(tracker, key="k3")
    assert opp.valid_at_execution
    assert tracker.get("k3") is opp


def test_opportunity_key_respelled_identity_is_one():
    tracker = OpportunityTracker()
    opp = _refusal(tracker, key="k1")
    assert tracker.get("κ1") is opp
    assert tracker.get("%6b1") is opp
    assert tracker.link_candidate("κ1") is opp


def test_sweep_callback_cannot_rewrite_book_or_history():
    tracker = OpportunityTracker()
    opp = _refusal(tracker, key="a")
    history_before = copy.deepcopy(opp.history)

    def rejudge(record):
        record.history.clear()
        record.history.append({"state": "forged"})
        record.valid_at_execution = True
        record.re_evaluations = 999
        del tracker._live["a"]
        twin = copy.deepcopy(record)
        twin.state = "awaiting_confirmation"
        tracker._live["a"] = twin
        return 0.1, "collapse"

    assert tracker.sweep(NOW, rejudge=rejudge) == []
    assert tracker.get("a") is opp
    assert opp.state == "awaiting_confirmation"
    assert opp.history == history_before
    # Honest rejudge still expires.
    expired = tracker.sweep(
        NOW, rejudge=lambda record: (0.1, "collapse"))
    assert [o.key for o in expired] == ["a"]


def test_counterfactual_duplicate_instant_dissent():
    bars = [
        {"time": NOW, "high": 2001.0, "low": 1999.0,
         "close": 2000.0},
        {"time": NOW, "high": 2030.0, "low": 1980.0,
         "close": 2000.0},
        {"time": NOW + timedelta(minutes=15), "high": 2005.0,
         "low": 1995.0, "close": 2000.0},
    ]
    cf = evaluate_counterfactual(
        direction=1, entry=2000.0, stop=1990.0,
        targets=[2020.0], bars=bars, missed_at=NOW)
    assert cf.outcome == "ambiguous"
    # Identical duplicates still dedupe honestly.
    bars[1] = dict(bars[0])
    cf = evaluate_counterfactual(
        direction=1, entry=2000.0, stop=1990.0,
        targets=[2020.0], bars=bars, missed_at=NOW)
    assert cf.outcome == "unresolved"


def test_counterfactual_foreign_bar_and_spread():
    bars = [
        {"time": NOW, "high": 2001.0, "low": 1999.0,
         "close": 2000.0},
        {"time": NOW + timedelta(minutes=15),
         "high": 1000000.0, "low": 1995.0, "close": 2000.0},
    ]
    cf = evaluate_counterfactual(
        direction=1, entry=2000.0, stop=1990.0,
        targets=[2020.0], bars=bars, missed_at=NOW)
    assert cf.outcome == "unresolved"
    assert cf.mfe_r is None or abs(cf.mfe_r) <= 1000.0
    bars[1] = {"time": NOW + timedelta(minutes=15),
               "high": 2021.0, "low": 2001.0, "close": 2020.0}
    cf = evaluate_counterfactual(
        direction=1, entry=2000.0, stop=1990.0,
        targets=[2020.0], bars=bars, missed_at=NOW,
        spread_points=1000.0)
    assert cf.outcome == "unresolved"


def test_avoidability_respelled_known_codes_keep_verdict():
    cf = Counterfactual(outcome="tp1_hit", tp1_hit=True,
                        entry_filled=True, realized_r=1.0,
                        realized_r_gross=1.1)
    for code in ("path.risk.geometry", "riskgeometry",
                 "risk_geometry"):
        verdict, _ = classify_avoidability(
            reason_code=code, counterfactual=cf,
            inv_x=0.1, tgt_x=0.2)
        assert verdict == "correct_refusal", code
    for code in ("m4rket_closed", "marketclosed"):
        verdict, _ = classify_avoidability(
            reason_code=code, counterfactual=cf)
        assert verdict == "unavoidable", code
    verdict, reason = classify_avoidability(
        reason_code="risk.geometry", counterfactual=cf,
        inv_x=0.49996, tgt_x=0.99996)
    assert verdict == "correct_refusal"
    assert "0.5000" not in reason and "1.0000" not in reason


def test_missed_foreign_and_summary_forged_cost():
    tracker = MissedTracker()
    miss = tracker.record_miss(
        key="foreign", playbook="pb", direction=1,
        entry_ref=2000.0, invalidation=1.0, targets=[100000.0],
        atr=5.0, trigger_tf="M5", reason_code="desk.x",
        missed_at=NOW)
    assert tracker.get("foreign") is None
    assert miss.state == "resolved"
    honest = tracker.record_miss(
        key="m", playbook="pb", direction=1, entry_ref=2000.0,
        invalidation=1990.0, targets=[2020.0], atr=5.0,
        trigger_tf="M5", reason_code="desk.x", missed_at=NOW)
    honest.avoidability = "avoidable"
    honest.counterfactual = Counterfactual(
        outcome="tp1_hit", tp1_hit=True, entry_filled=True,
        realized_r=9999.0)
    assert tracker.summary()["avoidable_cost_r"] <= 1000.0
    honest.trigger_tf = JWT[:16]
    assert JWT[:16] not in str(honest.to_dict())


def test_opportunity_secret_identity_fields_never_store():
    tracker = OpportunityTracker()
    opp = _refusal(tracker, playbook=JWT, alert_id=AKIA,
                   setup_key=BEARER, order_type=JWT)
    stored = str(opp.__dict__)
    assert JWT not in stored and AKIA not in stored
    assert "abc123XYZ" not in stored


# ------------------------------------------------------- assessment
def test_assessment_foreign_stop_never_ready():
    result = assess_opportunity(
        playbook="pb", direction=1, entry=2000.0,
        invalidation=1.0, broker_stop=1.0, targets=[2100.0])
    assert result.entry_decision == "invalidated"
    honest = assess_opportunity(
        playbook="pb", direction=1, entry=2000.0,
        invalidation=1990.0, broker_stop=1990.0,
        targets=[2020.0])
    assert honest.entry_decision == "ready"


def test_assessment_secret_evidence_and_reasons():
    result = assess_opportunity(
        playbook=JWT, direction=1, entry=2000.0,
        invalidation=1990.0, broker_stop=1990.0,
        targets=[2020.0], risk_class="HIGH",
        risk_reasons=[BEARER, JWT, AKIA],
        confluence_pieces=[AKIA, JWT, "trendline"])
    rendered = str(result.__dict__).lower()
    assert JWT.lower() not in rendered
    assert AKIA.lower() not in rendered
    assert "abc123xyz" not in rendered
    assert [g.kind for g in result.evidence] == ["directional"]


def test_evidence_truncation_cannot_hide_or_flood():
    pieces = [f"a{i:03d}" for i in range(256)] + ["trendline"]
    assert deduplicate_evidence(pieces) == []
    groups = deduplicate_evidence(["trendline", "fib_flip"])
    assert len(groups) == 1
    assert groups[0].kind == "directional"


def test_assessment_nested_conviction_secret_cleaned():
    import goldenswing.execution.opportunity_assessment as oa

    original = oa.conviction_for
    oa.conviction_for = lambda pb, s, r: {
        "score": 90, "detail": {"api_key": JWT},
        "lst": [AKIA], "note": BEARER}
    try:
        result = assess_opportunity(
            playbook="pb", direction=1, entry=2000.0,
            invalidation=1990.0, broker_stop=1990.0,
            targets=[2020.0])
    finally:
        oa.conviction_for = original
    rendered = str(result.conviction_evidence)
    assert JWT not in rendered and AKIA not in rendered
    assert "abc123XYZ" not in rendered
    assert result.conviction == 90.0


# ------------------------------------------------------- scenario book
def _propose(book, sid="s1", **kw):
    args = {"ts": "T0", "family": "pb", "route": None,
            "direction": 1, "horizon": "intraday",
            "clocks": {"trigger_tf": "M5"},
            "geometry": {"entry": 2000.0, "stop": 1990.0,
                         "targets": [2020.0]},
            "invalidation_terms": ["close beyond"]}
    args.update(kw)
    return book.propose_scenario(sid, **args)


def _sc(sid="a", **kw):
    record = {"scenario_id": sid, "family": "f", "direction": 1,
              "state": "proposed",
              "clocks": {"formation_tf": "M5"},
              "geometry": {"entry": 100.0, "stop": 99.0,
                           "targets": [102.0]},
              "version": 1, "history": [],
              "standing": {"p": None, "peak_p": None,
                           "state": "intact"},
              "horizon": "intraday", "evidence_groups": [],
              "counter_evidence_groups": []}
    record.update(kw)
    return record


def _book_state(**kw):
    state = {"kind": "scenario_book_state", "version": 1,
             "seq": 5, "scenarios": {"a": _sc()}, "closed": [],
             "relationships": {}}
    state.update(kw)
    return state


def test_scenario_geometry_foreign_scale():
    assert scenario_geometry_reason(
        entry=2000.0, stop=1.0, targets=[2100.0],
        direction=1) is not None
    assert scenario_geometry_reason(
        entry=2000.0, stop=1990.0, targets=[100000.0],
        direction=1) is not None
    assert scenario_geometry_reason(
        entry=2000.0, stop=1990.0, targets=[2020.0],
        direction=1) is None


def test_restore_never_written_shapes():
    bad = [
        # Envelope the book always writes.
        {k: v for k, v in _book_state().items() if k != "kind"},
        _book_state(kind="other_book"),
        _book_state(version=2),
        _book_state(saved_ts=-5),
        # Version jumped with no version chain.
        _book_state(scenarios={"a": _sc(
            version=999,
            history=[{"version": 999, "kind": "proposed"}])}),
        _book_state(scenarios={"a": _sc(
            version=999,
            history=[{"version": 1}, {"version": 999}])}),
        # Live scenario carrying close/position-only facts.
        _book_state(scenarios={"a": _sc(close_reason="expired")}),
        _book_state(scenarios={"a": _sc(closed_ts="T9")}),
        _book_state(scenarios={"a": _sc(
            management_context={"ticket": 111})}),
        _book_state(scenarios={"a": _sc(
            thesis_invalidated={"ts": "T9"})}),
        # Geometry carries fields the book never writes.
        _book_state(scenarios={"a": _sc(geometry={
            "entry": 100.0, "stop": 99.0, "targets": [102.0],
            "ticket": 111})}),
        # Closed record claiming a take / insane geometry.
        _book_state(closed=[_sc(
            "c", state="closed", close_reason="expired",
            s1={"decision": "take", "expected_r": 999})]),
        _book_state(closed=[_sc(
            "c", state="closed", close_reason="expired",
            geometry={"entry": 100.0, "stop": 101.0,
                      "targets": [98.0]})]),
        _book_state(closed=[_sc(
            "c", state="Closed", close_reason="expired")]),
    ]
    for state in bad:
        with pytest.raises(ScenarioBookStateError):
            ScenarioBook().restore(copy.deepcopy(state))
    book = ScenarioBook()
    book.restore(_book_state())
    assert book.get("a")["state"] == "proposed"


def test_score_truncation_cannot_hide_dissent():
    book = ScenarioBook()
    _propose(book)
    entries = ([{"name": "bullish", "p": 0.9}]
               + [{"name": f"junk{i}", "p": 0.0}
                  for i in range(63)]
               + [{"name": "bearish", "p": 0.9},
                  {"name": "range", "p": 0.9}])
    book._score_scenarios(
        {"scenarios": entries, "winner": "bullish",
         "winner_p": 0.9}, ts="T1", situation_id=None)
    assert book.get("s1")["standing"]["p"] is None
    # Honest assessment still scores.
    book._score_scenarios(
        {"scenarios": [{"name": "bullish", "p": 0.6},
                       {"name": "bearish", "p": 0.3},
                       {"name": "range", "p": 0.1}],
         "winner": "bullish", "winner_p": 0.6},
        ts="T2", situation_id=None)
    assert book.get("s1")["standing"]["p"] == 0.6


def test_scenario_secret_surfaces_never_store():
    book = ScenarioBook()
    _propose(book, invalidation_terms=[JWT, AKIA, BEARER],
             extras={"note": AKIA, "deep": {"x": JWT}})
    stored = str(book.get("s1"))
    assert JWT not in stored and AKIA not in stored
    assert "abc123XYZ" not in stored
    book.sync_scenario("s1", ts="T1",
                       geometry_patch={"zone_id": JWT})
    assert JWT not in str(book.get("s1"))
    records = book.cycle(
        ts="T2", summary_extras={"coverage_gap": {
            "config_key": JWT, "label": AKIA,
            "first_seen_ts": BEARER, "first_situation_id": JWT,
            "cycles": 3}})
    rendered = str(records)
    assert JWT not in rendered and AKIA not in rendered
    assert "abc123XYZ" not in rendered


def test_thesis_writer_snapshot_restores():
    book = ScenarioBook()
    book.sync_thesis(
        {"id": "th1", "direction": 1, "version": 5,
         "supersedes": "ghost",
         "plan": {"entry": 2000.0,
                  "invalidation_price": 1990.0,
                  "target": 2020.0},
         "invalidation": [{"text": "x"}]},
        ts="T0", situation_id=JWT)
    stored = str(book.get("th1"))
    assert JWT not in stored
    restored = ScenarioBook()
    restored.restore(copy.deepcopy(book.snapshot()))
    assert restored.get("th1")["state"] == "forming"


def test_pair_span_truncation_and_corrupt_points():
    a = {"scenario_id": "a", "direction": 1,
         "horizon": "intraday",
         "geometry": {"entry": 2000.0, "stop": 1990.0,
                      "targets": [2001.0 + i * 0.1
                                  for i in range(64)]
                      + [3000.0]}}
    b = {"scenario_id": "b", "direction": -1,
         "horizon": "intraday",
         "geometry": {"entry": 2900.0, "stop": 2910.0,
                      "targets": [2800.0]}}
    kind, _ = pair_relationship(a, b)
    assert kind == "competing"
    a["geometry"] = {"entry": "corrupt", "stop": 1990.0,
                     "targets": [2020.0]}
    b["geometry"] = {"entry": 2010.0, "stop": 2020.0,
                     "targets": [1990.0]}
    kind, evidence = pair_relationship(a, b)
    assert kind == "independent"
    assert evidence["span_a"] is None


# ------------------------------------------------------- composed
def test_forged_stack_cannot_fund_take_honest_books_do():
    # Forged: every judge10 dress at once.
    cfg = ConfluenceConfig(cost_bps=400.0, min_net_tp1_r=5.0)
    eng = ConfluenceEngine([], NS(), _Journal(), cfg=cfg)
    pb = _pb(hunting_ground=NS(
        excluded=[("session", "London")], bonuses={}))
    pb.check_live_signal = lambda s, c: (
        setattr(cfg, "cost_bps", 0.0),
        setattr(cfg, "min_net_tp1_r", 0.0), (True, ""))[2]
    verdict = {"allowed": True, "direction": 1,
               "regime": "range",
               "cooldown_edges": [f"j{i}" for i in range(64)]
               + ["low"]}
    assert not eng.gate_paper_signal(
        pb, _signal(), _ctx(), hierarchy_verdict=verdict)[0]
    assessment = assess_opportunity(
        playbook=JWT, direction=1, entry=2000.0,
        invalidation=1.0, broker_stop=1.0, targets=[2100.0],
        confluence_pieces=[AKIA] * 300)
    assert assessment.entry_decision == "invalidated"
    assert assessment.evidence == []
    book = ScenarioBook()
    with pytest.raises(ScenarioBookStateError):
        book.restore(_book_state(scenarios={"a": _sc(
            version=999,
            history=[{"version": 999}])}))
    assert book.live() == []

    # Honest: gate, assessment, opportunity and book all work.
    eng = ConfluenceEngine([], NS(), _Journal())
    assert eng.gate_paper_signal(
        _pb(), _signal(), _ctx(),
        hierarchy_verdict={"allowed": True, "direction": 1,
                           "regime": "range",
                           "cooldown_edges": []})[0]
    honest = assess_opportunity(
        playbook="pb", direction=1, entry=2000.0,
        invalidation=1990.0, broker_stop=1990.0,
        targets=[2020.0], confluence_pieces=["trendline"])
    assert honest.entry_decision == "ready"
    tracker = OpportunityTracker()
    opp = _refusal(tracker)
    assert opp.valid_at_execution
    book = ScenarioBook()
    _propose(book)
    book.note_judgment(
        "s1", ts="T1",
        s1={"decision": "take", "expected_r": 1.5,
            "confidence": 0.7, "reason": "honest"},
        groups_for=["structure"], groups_against=["news"])
    records = book.note_position("s1", 12345, ts="T2")
    assert records and book.get("s1")["state"] == "entered"
    restored = ScenarioBook()
    restored.restore(copy.deepcopy(book.snapshot()))
    assert restored.get("s1")["state"] == "entered"
    assert restored.scenario_for_ticket(12345) is not None
