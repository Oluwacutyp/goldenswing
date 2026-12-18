"""Judge8 slice C audit: degenerate / fail-open shapes beyond
round7 in confluence, opportunity(+assessment), scenario_book,
market_context, clarity, evaluation, book_evaluation, contextmap.
Each test names a forged / degenerate input that minted a vote,
a score, a position or a verdict — or crashed / leaked — on the
pre-fix code."""
from __future__ import annotations

import copy
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace as NS

import pytest

from goldenswing.confluence import (
    ConfluenceConfig,
    ConfluenceEngine,
    cost_gate_ok,
    forecast_bonuses,
)
from goldenswing.contextmap import (
    HuntingGround,
    context_levels,
    derive_hunting_ground,
    measure_map,
)
from goldenswing.execution import clarity
from goldenswing.execution.book_evaluation import (
    _clean_window,
    _pooled_read,
    _pooled_slot,
    render_lines,
)
from goldenswing.execution.evaluation import (
    RANGE_PLAYBOOKS,
    verdict_for,
)
from goldenswing.execution.evaluation import (
    snapshot as eval_snapshot,
)
from goldenswing.execution.market_context import (
    build_market_context_snapshot,
    classify_context_use,
)
from goldenswing.execution.opportunity import (
    Counterfactual,
    MissedTracker,
    OpportunityTracker,
    classify_avoidability,
    evaluate_counterfactual,
)
from goldenswing.execution.opportunity_assessment import (
    deduplicate_evidence,
)
from goldenswing.execution.scenario_book import (
    ScenarioBook,
    ScenarioBookStateError,
    targets_as_prices,
)
from goldenswing.execution.setup_lifecycle import (
    STAGE_FILLED,
    TrackedSetup,
)

NOW = "2026-12-16T12:00:00+00:00"


# ------------------------------------------------------- contextmap
def _cm_state(session="london"):
    return NS(session=session, killzone=False,
              vol_regime="normal", trend="up", daily_bias=1,
              features=NS(phase=NS(phase="accum")),
              timestamp=NS(dayofweek=0))


def test_measure_map_aliased_outcome_counts_once():
    # One outcome object listed 30x minted a 30-sample proven
    # cell (n>=25 floor) from a single trade; a copied outcome
    # (same bar/entry/exit/direction) is the same trade too.
    states = [_cm_state() for _ in range(5)]

    def mk(r=1.0):
        return NS(signal=NS(index=0, direction=1),
                  entry_index=1, exit_index=2, r_net=r)

    out = mk()
    m = measure_map([out] * 30, states)
    assert m["session"]["london"]["n"] == 1
    m = measure_map([mk(), mk(1.0000001)], states)
    assert m["session"]["london"]["n"] == 1
    # NaN / negative-index / junk-direction outcomes are absent,
    # never a NaN cell or a wrap to the last (future) state.
    bad = [NS(signal=NS(index=0, direction=1), r_net=float("nan")),
           NS(signal=NS(index=-1, direction=1), r_net=5.0),
           NS(signal=NS(index=0, direction=7), r_net=5.0),
           NS(signal=NS(index=0, direction=1), r_net=1e308)]
    m = measure_map(bad, states)
    assert m["session"] == {}


def test_context_levels_junk_index_never_wraps_or_crashes():
    states = [_cm_state("asia"), _cm_state("london")]
    assert context_levels(states, -1, 1) == {}
    assert context_levels(states, 1.5, 1) == {}
    assert context_levels(states, True, 1) == {}
    assert context_levels(states, 0, 7) == {}
    assert context_levels([None], 0, 1) == {}
    assert context_levels(states, 1, 1)["session"] == "london"


def test_derive_hunting_ground_forged_cells_mint_nothing():
    cell = {"n": 30, "avg_r": 1.0, "half1_n": 15,
            "half1_avg_r": 1.0, "half2_n": 15,
            "half2_avg_r": 1.0}
    # overall -inf made every cell "proven".
    hg = derive_hunting_ground(
        {"session": {"london": dict(cell)}},
        overall_avg_r=float("-inf"))
    assert hg.bonuses == {}
    # Respelled/unknown dimensions and incoherent counts.
    hg = derive_hunting_ground(
        {"Session": {"london": dict(cell)},
         "moon": {"london": dict(cell)},
         "session": {"london": dict(cell, n=30, half1_n=99)}},
        overall_avg_r=0.0)
    assert hg.bonuses == {}
    # Honest cell still derives.
    hg = derive_hunting_ground(
        {"session": {"london": dict(cell)}}, overall_avg_r=0.0)
    assert hg.bonuses == {("session", "london"): 4.0}


def test_hunting_ground_from_dict_junk_never_restores():
    hg = HuntingGround.from_dict({
        "excluded": ["session:london", "session :london",
                     "moon:london", "junk", 123],
        "bonuses": {"session:london": "inf",
                    "session:asia": float("nan"),
                    "trend:up": 1e308,
                    "moon:up": 4.0,
                    "vol_regime:high": 2.0}})
    assert hg.excluded == {("session", "london")}
    assert hg.bonuses == {("vol_regime", "high"): 2.0}


# ------------------------------------------------------- confluence
def test_cost_gate_unreadable_or_wrong_side_target_no_fallback():
    # A string target was silently dropped, so the pine 1.5R
    # fallback passed a gate the real TP1 (0.1R) fails.
    sig = NS(direction=1, invalidation=90, targets=["101"],
             kind="k")
    ok, _ = cost_gate_ok(
        sig, 100, ConfluenceConfig(min_net_tp1_r=1.2),
        spread_px=0.1)
    assert ok is False
    # Wrong-side first target + far target: TP1 is not the far
    # rung; the ladder is incoherent, never a pass.
    sig.targets = [99, 110]
    ok, _ = cost_gate_ok(
        sig, 100, ConfluenceConfig(min_net_tp1_r=1.2),
        spread_px=0.1)
    assert ok is False
    # Decimal is an exact price a producer may emit: it is
    # read as the TP1 it is (0.1R, fails), not dropped.
    sig.targets = [Decimal(101)]
    ok, _ = cost_gate_ok(
        sig, 100, ConfluenceConfig(min_net_tp1_r=1.2),
        spread_px=0.1)
    assert ok is False
    sig.targets = [Decimal(115)]
    ok, _ = cost_gate_ok(
        sig, 100, ConfluenceConfig(min_net_tp1_r=1.2),
        spread_px=0.1)
    assert ok is True


def test_greedy_epsilon_r_copy_books_once():
    def mk(r):
        return NS(signal=NS(direction=1, score=10.0, index=5,
                            kind="k"),
                  entry_index=5, exit_index=5, hold_bars=0,
                  r_net=r, exit_reason="tp")

    # Same bar/entry/exit/direction, R respelled by 1e-7:
    # one trade, never two fills at the same bar.
    assert len(ConfluenceEngine._greedy(
        [mk(1.0), mk(1.0000001)], 0)) == 1


def test_forecast_tag_respellings_one_voice():
    class HS:
        def __init__(self, tag):
            self.tag = tag

        def rank(self, direction, index):
            return 99.0

    for tag2 in ("same\u200bforecaster", "s\u0430meforecaster",
                 "same forecaster", "SAMEFORECASTER"):
        bonus, _ = forecast_bonuses(
            0, 1, NS(scores={24: HS("sameforecaster"),
                             72: HS(tag2)}),
            ConfluenceConfig())
        assert bonus == ConfluenceConfig().bonus_forecast_single, tag2


# ------------------------------------------------------- market_context
def _mc(per_tf, rels):
    return {"situation_id": "s", "per_tf": per_tf,
            "relationships": rels}


def test_market_context_one_frame_aliased_as_six_tfs():
    # The same state dict object under every TF key voted as
    # six agreeing timeframes.
    shared = {"bias": 1, "last_close": NOW}
    per_tf = {tf: shared for tf in
              ("D1", "H4", "H1", "M30", "M15", "M5")}
    snap = build_market_context_snapshot(
        _mc(per_tf, []), as_of=NOW, direction=1)
    assert snap["tf_agreement"]["majority"] == 0
    assert snap["bias_d1"] is None
    assert set(snap["excluded_tfs"]) == set(per_tf)


def test_market_context_absent_tf_pairs_mint_no_confluence():
    # Directional pairs whose TF states were never measured
    # carried unchecked evidence into a confluence vote.
    rels = [
        {"htf": "H2", "ltf": "H1", "kind": "aligned",
         "evidence": {"bias_h": 1, "bias_l": 1}},
        {"htf": "M3", "ltf": "M1", "kind": "aligned",
         "evidence": {"bias_h": 1, "bias_l": 1}}]
    snap = build_market_context_snapshot(
        _mc({}, rels), as_of=NOW, direction=1)
    assert snap["confluence"]["direction"] == 0
    assert snap["relationships"] == []


def test_classify_context_use_forged_evidence_not_used():
    snap = {
        "per_tf": {"D1": {"bias": -1}, "H4": {"bias": -1}},
        "relationships": [
            {"htf": "D1", "ltf": "H4", "kind": "aligned",
             "evidence": {"bias_h": 1, "bias_l": 1}}]}
    use = classify_context_use(
        snap, role_map={"context_tf": "D1"}, direction=1,
        aggregates_source="snapshot")
    assert use[0]["status"] == "ignored"
    assert use[0]["bearing"] is None


# ------------------------------------------------------- opportunity
def test_opportunity_key_respellings_one_identity():
    tracker = OpportunityTracker()
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    kw = {"playbook": "p", "direction": 1, "entry_ref": 100,
          "invalidation": 99, "targets": [102], "atr": 1.0,
          "trigger_tf": "M5", "alert_id": "a",
          "setup_key": None, "bid": 100, "ask": 100.2,
          "order_type": "limit", "age_s": 0,
          "validity_window_s": None, "now": now}
    first = tracker.record_refusal(key="k1", **kw)
    for respelled in ("k1\u200b", "\uff4b1", " k1 "):
        assert tracker.record_refusal(
            key=respelled, **kw) is first, respelled
    assert len(tracker.live()) == 1


def test_avoidability_incoherent_counterfactual_pending():
    for cf in (
            Counterfactual(outcome="tp2_hit", tp1_hit=True,
                           tp2_hit=False, entry_filled=True,
                           realized_r=2.0),
            Counterfactual(outcome="tp1_hit", tp1_hit=True,
                           entry_filled=True, stop_hit=True,
                           realized_r=-5.0),
            Counterfactual(outcome="stop_hit", tp1_hit=True,
                           stop_hit=True, entry_filled=True,
                           realized_r=-1.0),
            Counterfactual(outcome="no_entry",
                           entry_filled=True)):
        assert classify_avoidability(
            reason_code="desk.x", counterfactual=cf)[0] \
            == "pending", cf


def test_missed_fake_trigger_tf_never_stored_open():
    tracker = MissedTracker()
    miss = tracker.record_miss(
        key="k", playbook="p", direction=1, entry_ref=100,
        invalidation=99, targets=[102], atr=1.0,
        trigger_tf="X9", reason_code="desk.x",
        missed_at=datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert miss.state == "resolved"
    assert tracker.all() == []


def test_counterfactual_epsilon_duplicate_targets_one_rung():
    bars = [{"time": "2026-01-01T00:01:00+00:00",
             "high": 102, "low": 100, "close": 101},
            {"time": "2026-01-01T00:02:00+00:00",
             "high": 102, "low": 100.5, "close": 101}]
    cf = evaluate_counterfactual(
        direction=1, entry=100, stop=99,
        targets=[102, 102 + 1e-9], bars=bars,
        missed_at=datetime(2026, 1, 1, tzinfo=timezone.utc))
    # One rung: single-target close at TP1, never an ambiguous
    # remainder chasing an epsilon TP2.
    assert cf.outcome == "tp1_hit"
    assert cf.realized_r is not None and cf.realized_r > 1.5


def test_evidence_homoglyph_and_group_label_pieces():
    groups = deduplicate_evidence(
        ["trendline", "trendlin\u0435", "pressure",
         "directional_confirmation", "volume_spike"])
    by_name = {g.name: g for g in groups}
    assert set(by_name) == {"directional_confirmation",
                            "pressure"}
    assert by_name["pressure"].members == ["volume_spike"]


# ------------------------------------------------------- scenario_book
def _propose(book, sid="s1", **kw):
    args = {"ts": "t", "family": "f", "route": None,
            "direction": 1, "horizon": "intraday",
            "clocks": {"formation_tf": "M5"},
            "geometry": {"entry": 100, "stop": 99,
                         "targets": [102]},
            "invalidation_terms": ["close beyond"]}
    args.update(kw)
    return book.propose_scenario(sid, **args)


def test_targets_rung_gap_never_drops_to_far_rung():
    # tp2 declared with tp1 absent: the far rung posed as TP1.
    with pytest.raises(ValueError):
        targets_as_prices({"tp2": 105})
    with pytest.raises(ValueError):
        targets_as_prices({"tp1": 102, "tp3": 108})
    assert targets_as_prices(
        {"tp1": 102, "tp2": 105, "runner": "open"}) \
        == [102.0, 105.0]


def test_propose_extras_nested_secrets_and_reserved_dropped():
    book = ScenarioBook()
    _propose(book, extras={
        "note": {"api_key": "sekret123", "ok": "fine"},
        "api key": "sekret456",
        "deep": {"s1": {"decision": "take"}},
        "plain": "token=sekret789"})
    sc = book.scenarios["s1"]
    assert sc["s1"] is None
    assert "api key" not in sc
    assert "sekret123" not in str(sc.get("note"))
    assert "sekret456" not in str(sc)
    assert "sekret789" not in str(sc)
    assert sc["note"].get("ok") == "fine"


def test_refresh_never_swaps_entered_ticket():
    book = ScenarioBook()
    setup = TrackedSetup(
        setup_id="pos:1", parent_setup_id="pos:0", playbook="p",
        route="r", direction=1, entry_ref=100.0,
        invalidation=99.0, targets=[102.0], ticket=111)
    book.propose_from_setup(setup, ts=1)
    book.sync_setup(setup, ts=2, stage=STAGE_FILLED)
    assert book.scenarios["pos:1"]["ticket"] == 111
    setup.ticket = 222
    book.sync_setup(setup, ts=3, stage=STAGE_FILLED)
    # The frozen management context names 111; a refresh must
    # not re-point reconciliation at a different trade.
    assert book.scenarios["pos:1"]["ticket"] == 111


def test_sync_thesis_twin_and_peak_below_p():
    book = ScenarioBook()
    book.sync_thesis(
        {"id": "thesis1", "direction": 1,
         "plan": {"entry": 100, "invalidation_price": 99,
                  "target": 102},
         "invalidation": [], "winner_p": 0.9, "peak_p": 0.1},
        ts="t")
    standing = book.scenarios["thesis1"]["standing"]
    assert standing["peak_p"] >= standing["p"]
    book.sync_thesis(
        {"id": "thesis1\u200b", "direction": -1,
         "plan": {"entry": 100, "invalidation_price": 101,
                  "target": 98},
         "invalidation": []}, ts="t2")
    assert list(book.scenarios) == ["thesis1"]


def test_propose_from_setup_mutated_junk_refused_not_crash():
    for label, mutate in (
            ("validity", lambda s: setattr(
                s, "validity_bars", "x")),
            ("targets", lambda s: setattr(
                s, "targets", ["102"])),
            ("score", lambda s: setattr(s, "score", 1e308))):
        setup = TrackedSetup(
            setup_id="x:" + label, parent_setup_id="pos:0",
            playbook="p", route="r", direction=1,
            entry_ref=100.0, invalidation=99.0,
            targets=[102.0])
        mutate(setup)
        book = ScenarioBook()
        records = book.propose_from_setup(
            setup, ts=1,
            evidence_groups=["Structure", "structure"])
        assert records[0]["type"] == "scenario_refused", label
        assert book.scenarios == {}, label


def test_restore_forged_relationship_and_parent_cycle():
    def sc(sid, direction=1):
        return {"scenario_id": sid, "family": "f",
                "direction": direction, "state": "proposed",
                "clocks": {"formation_tf": "M5"},
                "geometry": {
                    "entry": 100,
                    "stop": 99 if direction > 0 else 101,
                    "targets": [102 if direction > 0 else 98]},
                "version": 1, "history": [],
                "standing": {"p": None, "peak_p": None,
                             "state": "intact"},
                "horizon": "intraday",
                "evidence_groups": [],
                "counter_evidence_groups": []}

    # seq covers both proposals: every live scenario advanced
    # seq (journal8c), so seq 0 beside two scenarios is
    # forged bookkeeping, refused before relationships.
    base = {"kind": "scenario_book_state", "version": 1,
            "seq": 2, "closed": []}
    # Both long, same region: aligned at most — a forged
    # "competing" kind is recomputed, never restored as fact
    # (and a merely stale kind does not brick the book).
    state = dict(base, scenarios={"a": sc("a"), "b": sc("b")},
                 relationships={
                     "x": {"a": "a", "b": "b",
                           "kind": "competing"}})
    book = ScenarioBook()
    book.restore(copy.deepcopy(state))
    assert [r["kind"] for r in book.relationships.values()] \
        == ["aligned"]
    # Its reversed duplicate pair is corrupt state.
    state["relationships"]["y"] = {"a": "b", "b": "a",
                                   "kind": "aligned"}
    with pytest.raises(ScenarioBookStateError):
        ScenarioBook().restore(copy.deepcopy(state))
    # Parent cycle a<->b.
    a, b = sc("a"), sc("b")
    a["parent_scenario_id"] = "b"
    b["parent_scenario_id"] = "a"
    state = dict(base, scenarios={"a": a, "b": b},
                 relationships={})
    with pytest.raises(ScenarioBookStateError):
        ScenarioBook().restore(copy.deepcopy(state))


# ------------------------------------------------------- evaluation
def test_verdict_aliased_arms_and_lying_list_never_ready():
    vals = [1.0] * 20
    # The same list object as both arms: one arm's history
    # cannot be the other arm's discrimination evidence.
    assert verdict_for({"evaluated": 40, "take_r": vals,
                        "abstain_r": vals})[0] \
        == "insufficient_data"

    class LyingList(list):
        def __getitem__(self, item):
            return [1.0] * 20

    assert verdict_for(
        {"evaluated": 40, "take_r": LyingList([0.0]),
         "abstain_r": [-1.0] * 20})[0] == "insufficient_data"


def test_evaluation_snapshot_lying_slot_reads_stored():
    class LyingDict(dict):
        def get(self, key, default=None):
            return {"evaluated": 40, "take_r": [1.0] * 20,
                    "abstain_r": [-1.0] * 20}.get(key, default)

    pb = RANGE_PLAYBOOKS[0]
    snap = eval_snapshot({
        "routes": {pb: LyingDict(evaluated=0, take_r=[],
                                 abstain_r=[])},
        "pending": []})
    assert snap["routes"][pb]["evaluated"] == 0
    assert snap["routes"][pb]["verdict"] == "insufficient_data"


def test_book_pooled_copied_slot_counts_once():
    slot = {"evaluated": 40, "take_r": [1.0] * 20,
            "take_hits": 20, "abstain_r": [-1.0] * 20,
            "abstain_hits": 0}
    pool = _pooled_slot({"route_a": copy.deepcopy(slot),
                         "route_b": copy.deepcopy(slot)})
    assert pool["evaluated"] == 40
    assert len(pool["take_r"]) == 20
    assert _pooled_read(pool, family="x")["verdict"] == "ready"


def test_book_window_secret_respellings_and_render_bounded():
    cleaned = _clean_window(
        {"api key": "s1", "api.key": "s2",
         "nested": {"api_key": "s3"}, "ok": "fine"})
    assert "s1" not in str(cleaned)
    assert "s2" not in str(cleaned)
    assert "s3" not in str(cleaned)
    assert cleaned["ok"] == "fine"
    lines = render_lines({"last_comparison": {"groups": [
        {"label": "g", "pooled": {}, "routes": {}}
    ] * 5000}})
    assert len(lines) <= 200


# ------------------------------------------------------- clarity
def test_clarity_respelled_codes_get_plain_words():
    assert "spread" in clarity.plain_reason("gate-friction")
    assert "spread" in clarity.plain_reason("Gate.Friction")
    assert "spread" in clarity.plain_reason(
        "gate\u200b.friction")
    assert clarity.leg_plain("cost-gate") == "cost gate"
    assert clarity.leg_plain("friction-gate") \
        == "spread / cost gate"

    class LyingStr(str):
        def __hash__(self):
            return hash("gate.friction")

        def __eq__(self, other):
            return other == "gate.friction"

        def strip(self):
            return self

    # Stored content is "evil": a lying hash/eq must not borrow
    # gate.friction's plain sentence.
    assert "no plain explanation" in clarity.plain_reason(
        LyingStr("evil"))


# ------------------------------------------------------- composed
def test_composed_forged_cannot_fund_a_take():
    """Aliased frame + absent pairs + epsilon-copy trade +
    forged scenario extras + aliased evaluation arms, composed:
    no majority, no confluence, one fill, no S1, no ready."""
    shared = {"bias": 1, "last_close": NOW}
    per_tf = {tf: shared for tf in
              ("D1", "H4", "H1", "M30", "M15", "M5")}
    snap = build_market_context_snapshot(_mc(per_tf, [
        {"htf": "H2", "ltf": "H1", "kind": "aligned",
         "evidence": {"bias_h": 1, "bias_l": 1}},
        {"htf": "M3", "ltf": "M1", "kind": "aligned",
         "evidence": {"bias_h": 1, "bias_l": 1}}]),
        as_of=NOW, direction=1)

    def mk(r):
        return NS(signal=NS(direction=1, score=10.0, index=5,
                            kind="k"),
                  entry_index=5, exit_index=5, hold_bars=0,
                  r_net=r, exit_reason="tp")

    book = ScenarioBook()
    _propose(book, extras={"deep": {"s1": {"decision": "take"}}})
    vals = [1.0] * 20
    assert snap["tf_agreement"]["majority"] == 0
    assert snap["confluence"]["direction"] == 0
    assert len(ConfluenceEngine._greedy(
        [mk(1.0), mk(1.0000001)], 0)) == 1
    assert book.scenarios["s1"]["s1"] is None
    assert verdict_for({"evaluated": 40, "take_r": vals,
                        "abstain_r": vals})[0] \
        == "insufficient_data"
