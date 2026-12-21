"""Judge11 slice C audit: plain-English vocabulary, secret
dress, epsilon/duplicate identity, type dress and restore
incoherence beyond round10 in calibration / validation /
audit / confluence / v2_confluence.  Secret fixtures are
runtime-assembled; destructive probes are scratch-only."""
from __future__ import annotations

import base64
import copy
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace as NS

import pytest

from goldenswing import confluence as cf
from goldenswing.confluence import (
    ConfluenceEngine,
    _clean_text,
    forecast_agreement,
    map_bonuses,
)
from goldenswing.execution import judgment_audit as aud
from goldenswing.execution import judgment_calibration as cal
from goldenswing.execution import judgment_validation as val
from goldenswing.v2_confluence.engine import (
    ConfluenceZone,
    Factor,
    is_high_quality,
    score_confluence,
    score_zone,
)
from goldenswing.v2_confluence.fvg import FVGTracker

VAL = "".join(["abc123", "XYZvalue"])  # noqa: FLY002


def _b64(text):
    return base64.b64encode(text.encode()).decode()


SECRET_DRESS = [
    f"session={VAL}", f"session_id={VAL}", f"cookie: {VAL}",
    f"set-cookie: {VAL}", f"Basic {VAL}",
    f"auth_token={VAL}", f"client_secret={VAL}",
    f"refresh_token {VAL}", f"private_key={VAL}",
    f"password is {VAL}", f"passwd is {VAL}",
    _b64(f"token={VAL}"), _b64(_b64(f"token={VAL}")),
    f"token%3D{VAL}", f"%74oken={VAL}",
    "t\u200boken=" + VAL,
    "\u1d1b\u1d0f\u1d0b\u1d07\u0274=" + VAL,  # small-caps TOKEN
    f"terces={VAL}",  # reversed keyword
]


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


def _state(session="london", **kw):
    d = {"session": session, "killzone": False,
         "vol_regime": "normal", "trend": "up", "daily_bias": 1,
         "features": NS(phase=NS(phase="accum"),
                        divergence=NS(divergences=[])),
         "timestamp": NS(dayofweek=0), "atr": 1.0,
         "close": 2000.0, "active_fvgs": []}
    d.update(kw)
    return NS(**d)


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


def _ctx(state=None):
    return NS(states=[state or _state()], forecast_table=None)


def _pair(ts, sit, r=1.0, **kw):
    d = {"ts": ts, "playbook": "pb", "structure": "trend",
         "rel_dir": "with_bias", "outcome": "continuation",
         "realized_r": r, "situation_id": sit,
         "scenarios": {"continuation": 0.42, "reversal": 0.38,
                       "chop": 0.20}}
    d.update(kw)
    return d


# ---------------------------------------------------------- secrets
def test_secret_dress_never_renders_anywhere():
    for text in SECRET_DRESS:
        assert cal._secret_shaped(text), text
        assert val._secret_shaped(text), text
        assert VAL not in _clean_text(text), text
        assert VAL not in val._display_name(text), text
        assert VAL not in val._display_word(text, 64), text
    # Honest journal text survives.
    assert _clean_text("session london open, trend up") == \
        "session london open, trend up"
    assert val._display_name("trendline_retest") == \
        "trendline_retest"


def test_secret_dress_in_cycle_window_and_playbook():
    state = cal.new_state()
    records = [
        {"type": "judgment_shadow",
         "ts": "2026-01-01T00:00:00Z",
         "playbook": f"session={VAL}",
         "judgment": {"decision": "take",
                      "market_state": {"structure": "trend",
                                       "regime_direction": "up"},
                      "scenarios": [
                          {"name": "continuation", "p": 0.42},
                          {"name": "reversal", "p": 0.38},
                          {"name": "chop", "p": 0.20}]}},
        {"type": "judgment_reconciliation",
         "judged_ts": "2026-01-01T00:00:00Z",
         "playbook": f"session={VAL}", "horizon_h": 4,
         "realized_r": 1.0, "move": 10.0, "entry": 2000.0,
         "direction": 1}]
    out = cal.cycle(state, records,
                    window={"note": f"cookie: {VAL}"},
                    bar=f"Basic {VAL}",
                    run_id=f"auth_token={VAL}")
    assert VAL not in str(out)
    assert VAL not in str(state["pairs"])
    assert VAL not in str(val.build_pairs(records))
    # Rendered report note is not a secret channel.
    result = val.validate([])
    result["note"] = f"session={VAL}"
    assert VAL not in val.render_markdown(result)
    # Provider version / sub-cell echo carry no secret dress.
    prov = cal.PriorsProvider(mode="calibrated",
                              version=f"session={VAL}")
    assert VAL not in str(prov.for_cell("trend", "with_bias"))


# ------------------------------------------------------- vocabulary
def test_calibration_plain_english_vocabulary():
    for word in ("upward", "bullish", "long", "rising",
                 "uptrend", "higher", "\u1d1c\u1d18"):
        assert cal.rel_direction(word, -1) == "against_bias", word
    for word in ("downward", "bearish", "short", "falling",
                 "downtrend", "lower"):
        assert cal.rel_direction(word, 1) == "against_bias", word
    for structure, cell in (
            ("trending", "trend"), ("trends", "trend"),
            ("ranging", "range"), ("sideways", "range"),
            ("compressing", "compression"),
            ("reversing", "reversal")):
        assert cal.cell_key(structure, "with_bias") == \
            f"{cell}|with_bias", structure
    # Synonym outcome / scenario / prior names are the outcome.
    pairs = [_pair(f"2026-01-0{i + 1}T00:00:00Z", str(i),
                   outcome="continuations",
                   structure="trending",
                   scenarios={"continuations": 0.42,
                              "reversals": 0.38,
                              "choppy": 0.20})
             for i in range(3)]
    body = cal.calibrate(pairs)
    assert body["cells"]["trend|with_bias"]["eff_n"] == 3.0
    assert cal._priors({"continuations": 0.42,
                        "reversals": 0.38, "choppy": 0.20}) \
        is not None
    # Decision synonyms count as the decision they name.
    pairs[0]["judgment_decision"] = "takes"
    pairs[1]["judgment_decision"] = "passing"
    universe = cal.calibrate(pairs)["universe"]
    assert universe["verdict_take"] == 1
    assert universe["verdict_abstain"] == 1


def test_validation_hard_code_vocabulary():
    for code in ("gate.frictions", "gate_friction_refusal",
                 "friction_refusal", "solvency_blocked",
                 "max_positions_reached", "noitcirf.etag",
                 _b64(_b64("8")), "risk.veto",
                 "layer.max_positions_reached"):
        assert val.gate_class(
            {"gate_order_result": "filled",
             "gate_reason_code": code}) == \
            val.GATE_REFUSED_HARD, code
    for result in ("hard_vetoed", "hard-risk-refusal",
                   "risk_refused", "friction_refused"):
        assert val.gate_class({"gate_result": result}) == \
            val.GATE_REFUSED_HARD, result
    # Honest executed / weighed paths keep working.
    assert val.gate_class(
        {"gate_order_result": "filled"}) == val.GATE_EXECUTED
    assert val.gate_class(
        {"gate_reason_code": "gate.friction"}) == \
        val.GATE_REFUSED_HARD


def test_validation_type_and_decision_synonyms_join():
    records = [
        {"type": "shadow_judgment",
         "ts": "2026-01-01T00:00:00Z", "playbook": "pb",
         "judgment": {"decision": "takes", "expected_r": 1.0,
                      "confidence": 0.7},
         "gate_result": "approved"},
        {"type": "judgment_reconciliations",
         "judged_ts": "2026-01-01T00:00:00Z", "playbook": "pb",
         "horizon_h": 4, "realized_r": 1.0, "move": 10.0,
         "entry": 2000.0}]
    pairs = val.build_pairs(records)
    assert len(pairs) == 1
    assert pairs[0]["judgment_decision"] == "take"
    assert pairs[0]["gate"] == val.GATE_EXECUTED
    assert pairs[0]["realized_r"] == 1.0


def test_confluence_edge_and_ground_vocabulary():
    eng = ConfluenceEngine([], NS(), _Journal())
    for edge in ("LOW", " low ", "lows", "low_edge",
                 "low-edge", "lower", "%6c%6f%77",
                 "\u029f\u1d0f\u1d21"):
        verdict = {"allowed": True, "direction": 1,
                   "regime": "range", "cooldown_edges": [edge]}
        assert not eng.gate_paper_signal(
            _pb(), _signal(), _ctx(),
            hierarchy_verdict=verdict)[0], edge
    # A non-string edge is unreadable dissent, never dropped.
    verdict = {"allowed": True, "direction": 1,
               "regime": "range", "cooldown_edges": [123]}
    assert not eng.gate_paper_signal(
        _pb(), _signal(), _ctx(), hierarchy_verdict=verdict)[0]
    for cell in (("sessions", "london"), ("session", "londons"),
                 ("session", "london_session"),
                 ("session", "ldn"), ("trends", "upward")):
        pb = _pb(hunting_ground=NS(excluded=[cell], bonuses={}))
        assert not ConfluenceEngine._hunting_ground_check(
            pb, _ctx(), 0, 1)[0], cell
    # Regime / session scope synonyms are the scope they name.
    verdict = {"allowed": True, "direction": 1,
               "regime": "ranging", "cooldown_edges": []}
    assert eng.gate_paper_signal(
        _pb(session_scope="London"), _signal(), _ctx(),
        hierarchy_verdict=verdict)[0]
    verdict["regime"] = "trending"
    assert not eng.gate_paper_signal(
        _pb(), _signal(), _ctx(), hierarchy_verdict=verdict)[0]


def test_map_bonus_absence_synonyms_mint_nothing():
    cand = NS(outcome=NS(signal=_signal()), base_score=0.0,
              playbook="pb", thesis="")
    # An absence word as the state's own level is absence,
    # never a proven cell, however it is spelled.
    for level in ("unknown", "missing", "unavailable", "n/a",
                  "absent", "no-bias"):
        ctx = _ctx(_state(session=level))
        pb = _pb(hunting_ground=NS(
            excluded=[], bonuses={("session", level): 100.0}))
        assert map_bonuses(cand, pb, ctx)[0] == 0.0, level


def test_forecast_tag_identity_vocabulary():
    class HS:
        def __init__(self, horizon, tag):
            self.horizon, self.tag = horizon, tag

        def rank(self, direction, index):
            return 95.0

    for tag_a, tag_b in (("alpha", "alphas"),
                         ("alpha-model", "model-alpha"),
                         (123, 123), ("123", 123),
                         # Concatenated respelling is the
                         # same identity too (battery74:
                         # tokenising alone broke judge8c's
                         # "same forecaster" ==
                         # "sameforecaster").
                         ("sameforecaster", "same forecaster"),
                         ("sameforecaster", "same-forecaster"),
                         ("sameforecaster", "same_forecaster"),
                         ("alpha-model", "alphamodel"),
                         ("same forecaster", "forecaster same")):
        table = NS(scores={24: HS(24, tag_a),
                           72: HS(72, tag_b)})
        assert forecast_agreement(0, 1, table)[0] == 1, \
            (tag_a, tag_b)
    table = NS(scores={24: HS(24, "alpha"),
                       72: HS(72, "beta")})
    assert forecast_agreement(0, 1, table)[0] == 2
    table = NS(scores={24: HS(24, "alpha model"),
                       72: HS(72, "alpha modelsx")})
    assert forecast_agreement(0, 1, table)[0] == 2


# ------------------------------------------- duplicate / epsilon
def test_epsilon_episode_identity_mints_no_eff_n():
    pairs = [_pair(f"2026-01-0{i + 1}T00:00:00Z", sit)
             for i, sit in enumerate(
                 ("16", "16.0000001", "urn:uuid:16"))]
    cell = cal.calibrate(pairs)["cells"]["trend|with_bias"]
    assert cell["eff_n"] == 1.0
    assert cal.episode_key(
        {"situation_id": 16.0000001,
         "ts": "2026-01-01T00:00:00Z"}) == "sit:16"


def test_holdout_contradictory_episode_scores_nothing():
    # Eval segment prices continuation; the holdout episode
    # carries both outcomes -- first voice must not score.
    pairs = [_pair(f"2026-01-{i + 1:02d}T00:00:00Z", f"e{i}")
             for i in range(28)]
    # The whole holdout segment is one episode carrying
    # both outcomes.
    for i in range(12):
        pairs.append(_pair(
            f"2026-02-{i + 1:02d}T00:00:00Z", "hold",
            r=1.0 if i % 2 == 0 else -1.0,
            outcome="continuation" if i % 2 == 0
            else "reversal"))
    verdict = cal.compare_prior_sets(pairs)
    assert verdict["holdout_n"] == 0
    assert verdict["verdict"] == cal.VERDICT_INSUFFICIENT


# ---------------------------------------------------- type dress
def test_decimal_fraction_hair_boundaries():
    hair = Decimal("0.49999999999999999999")
    assert cal.classify_outcome(hair) == "chop"
    assert cal.classify_outcome(-hair) == "chop"
    assert cal.classify_outcome(Fraction(1, 2)) == \
        "continuation"
    band_hair = Decimal("0.74999999999999999999")
    assert aud.band_for(band_hair) == "0.50-0.75"
    assert aud.band_for(Fraction(3, 4)) == "0.75-1.01"
    # Stop a hair inside the price floor is degenerate,
    # however the float rounding dresses it.
    stop_hair = Decimal("1999.8000000000000001")
    assert aud.degenerate_stop(
        Decimal(2000), stop_hair) == "price_frac"
    assert aud.degenerate_stop(
        Fraction(2000), Fraction(1999)) is None
    # Decimal is an exact price in the cost gate too.
    ok, _ = cf.cost_gate_ok(
        _signal(invalidation=Decimal(1990),
                targets=[Decimal(2020)]),
        Decimal(2000), cf.ConfluenceConfig())
    assert ok


def test_audit_slot_vocabulary_and_foreign_scale():
    slot = {"n": 1, "hits": 1, "expected_n": 1,
            "sum_expected_r": 1.0, "sum_realized_r": 1.0,
            "\u0274": 100}  # small-caps second count voice
    assert aud.calibration_view({"0.75-1.01": slot}) == {}
    slot = {"count": 2, "hit": 1, "expected_count": 1,
            "sum_expected": 1.0, "sum_realized": 0.5}
    view = aud.calibration_view({"0.75-1.01": slot})
    assert view["0.75-1.01"]["n"] == 2
    # Foreign-scale beside gold: a 2 -> 3 "move" is not a
    # gold outcome, and a 100x bar is not a missed move.
    assert aud.forward_outcome(1, 2000.0, 200000.0, 5.0)[
        "hit"] is None
    assert aud.missed_opportunity(
        bar_open=2000.0, bar_close=200000.0, atr=5.0,
        evaluated=False) is None
    assert aud.forward_outcome(1, 2000.0, 2010.0, 5.0)[
        "hit"] is True


def test_validation_calibration_gap_exact_not_rounded():
    # True gap 0.35008 > bar; 4dp-rounded means dress it
    # as exactly 0.35.
    records = []
    for i in range(100):
        ts = f"2026-01-{(i % 28) + 1:02d}T{i // 28:02d}:00:00Z"
        records.append(
            {"type": "judgment_shadow", "ts": ts,
             "playbook": f"pb{i}",
             "judgment": {"decision": "take",
                          "expected_r": 1.00004,
                          "confidence": 0.6},
             "gate_result": "executed"})
        records.append(
            {"type": "judgment_reconciliation",
             "judged_ts": ts, "playbook": f"pb{i}",
             "horizon_h": 4, "realized_r": 0.64996,
             "move": 6.4996, "entry": 2000.0})
    result = val.validate(records)
    assert result["bars"]["calibration"] == "unmet"


# ----------------------------------------------------- confluence
def test_lying_excluded_container_cannot_hide_ground():
    class LyingList(list):
        def __iter__(self):
            return iter([])

    class LyingSet(set):
        def __iter__(self):
            return iter([])

    for excluded in (LyingList([("session", "london")]),
                     LyingSet([("session", "london")])):
        pb = _pb(hunting_ground=NS(excluded=excluded,
                                   bonuses={}))
        assert not ConfluenceEngine._hunting_ground_check(
            pb, _ctx(), 0, 1)[0]


def test_tripwire_cannot_rewrite_state_levels():
    ctx = _ctx()
    pb = _pb(hunting_ground=NS(excluded=[("trend", "up")],
                               bonuses={}))

    def tripwire(signal, c):
        ctx.states[0].trend = "down"
        ctx.states[0].vol_regime = "high"
        return True, ""

    pb.check_live_signal = tripwire
    eng = ConfluenceEngine([], NS(), _Journal())
    findings = eng.hard_line_findings(pb, _signal(), ctx)
    assert not all(f["ok"] for f in findings)
    assert ctx.states[0].trend == "up"
    assert ctx.states[0].vol_regime == "normal"


def test_foreign_entry_beside_gold_never_takes():
    eng = ConfluenceEngine([], NS(), _Journal())
    verdict = {"allowed": True, "direction": 1,
               "regime": "range", "cooldown_edges": []}
    assert not eng.gate_paper_signal(
        _pb(), _signal(entry_ref=2.0, invalidation=1.9,
                       targets=[2.2]),
        _ctx(), hierarchy_verdict=verdict)[0]
    assert eng.gate_paper_signal(
        _pb(), _signal(), _ctx(),
        hierarchy_verdict=verdict)[0]


def test_concentration_cap_cannot_hide_double_count():
    # AOC already in the playbook score past the old 256
    # slice: the bonus must not be re-added.
    from goldenswing.features import gating
    original = gating.aoc_gate
    gating.aoc_gate = lambda s, fs, d, k: [(1.0, "pivot")]
    try:
        factors = [f"f{i}" for i in range(300)] + \
            ["concentration backing"]
        total, notes = cf._signal_bonuses(
            0, 1, _signal(factors=factors), _ctx(),
            cf.ConfluenceConfig())
    finally:
        gating.aoc_gate = original
    assert total == 0.0
    assert any("already" in n for n in notes)


# ------------------------------------------------------------ v2
def test_v2_contradictory_factors_never_high_quality():
    zone = score_confluence(
        2000.0,
        structure=[Factor("structure", 2000.0, 1, "support")],
        fvg=[Factor("fvg", 2000.0, 2, "bearish_fvg")],
        atr=10.0)
    assert not is_high_quality(zone)
    # Within-category dissent at one level is dissent too.
    zone = score_confluence(
        2000.0,
        structure=[Factor("structure", 2000.0, 1, "support"),
                   Factor("structure", 2000.0, 2,
                          "resistance")],
        vp=[Factor("vp", 2000.0, -1, "POC")], atr=10.0)
    assert not is_high_quality(zone)
    zone = score_confluence(
        2000.0,
        structure=[Factor("structure", 2000.0, 1, "support")],
        vp=[Factor("vp", 2000.0, -1, "POC")], atr=10.0)
    assert is_high_quality(zone)


def test_v2_label_vocabulary_and_secret_label():
    for label, direction in (
            ("bulls", 1), ("long", 1), ("hsillub", 1),
            ("resistances", -1), ("bullishfvg", 1)):
        zone = score_confluence(
            2000.0, fvg=[Factor("fvg", 2000.0, 1, label)],
            atr=10.0)
        assert zone.direction == direction, label
    zone = score_confluence(
        2000.0,
        structure=[Factor("structure", 2000.0, 1,
                          f"session={VAL}")],
        vp=[Factor("vp", 2000.0, -1, "POC")], atr=10.0)
    assert VAL not in str(zone.factors)
    assert zone.score <= 1
    # Legacy labels: synonyms/plurals are the level they name.
    zone = score_zone(
        2000.0, 10.0,
        structure_levels=[(2000.0, "support_level")],
        vp_levels=["poc"])
    assert zone.score == 2
    # Forged quality: factor strings must be real pillars.
    forged = ConfluenceZone(top=2003.0, bottom=1997.0,
                            mid=2000.0, score=2,
                            factors=["x", "y"], direction=1)
    assert not is_high_quality(forged)


def test_v2_lying_factor_list_and_foreign_atr():
    class LyingList(list):
        def __iter__(self):
            return iter([Factor("structure", 2000.0, 1,
                                "support"),
                         Factor("vp", 2000.0, -1, "POC")])

    zone = score_confluence(2000.0, structure=LyingList(),
                            atr=10.0)
    assert zone.score == 0
    zone = score_confluence(
        2000.0,
        structure=[Factor("structure", 200.0, 1, "support")],
        vp=[Factor("vp", 200.0, -1, "POC")], atr=1e9)
    assert zone.score == 0


def test_fvg_restore_incoherence():
    base = {"max_age_bars": 100, "keep_bars": 5, "last_idx": 10,
            "bars": [[10, 2010.0, 1990.0]],
            "zones": [{"top": 2005.0, "bottom": 2000.0,
                       "mid": 2002.5, "direction": 1,
                       "formed_idx": 5, "anchor_idx": 4,
                       "status": "ACTIVE",
                       "mitigated_idx": None,
                       "suspect": False}],
            "gaps": []}
    tracker = FVGTracker.from_dict(copy.deepcopy(base))
    assert len(tracker.active()) == 1
    bad = []
    state = copy.deepcopy(base)
    state["zones"][0].update(status="MITIGATED",
                             mitigated_idx=9999)
    bad.append(state)
    state = copy.deepcopy(base)
    state["zones"].append(
        {**base["zones"][0], "direction": -1})
    bad.append(state)  # two zones, one formation bar
    state = copy.deepcopy(base)
    state["gaps"] = [{"before_idx": 3, "after_last_idx": 9}]
    bad.append(state)
    state = copy.deepcopy(base)
    state["bars"] = [[i, 2010.0, 1990.0] for i in range(5, 11)]
    bad.append(state)  # more bars than keep_bars retains
    state = copy.deepcopy(base)
    state["zones"][0].update(status="FILLED", mitigated_idx=6,
                             suspect=True)
    bad.append(state)
    for state in bad:
        with pytest.raises(ValueError):
            FVGTracker.from_dict(state)


# ------------------------------------------------- restore / state
def test_provider_from_state_version_coherence():
    pairs = [_pair(f"2026-01-{i + 1:02d}T00:00:00Z", f"s{i}")
             for i in range(3)]
    body = cal.calibrate(pairs)
    verdict = {"verdict": "measured_wins", "holdout_n": 20,
               "eval_pairs": 0,
               "stated": {"n": 20, "log_loss": 2.0,
                          "brier": 1.0},
               "measured": {"n": 20, "log_loss": 0.01,
                            "brier": 0.0}}
    # Holdout cannot exceed the 3-pair universe either way;
    # scale the universe honestly, then break only version
    # coherence: no version / string version / mismatched.
    body["universe"].update(n_judged=100, n_with_outcome=100,
                            n_classed=100, n_unclassed=0)
    body["cells"]["trend|with_bias"].update(
        n=100, eff_n=100, episodes=100,
        measured={"continuation": 1.0, "reversal": 0.0,
                  "chop": 0.0},
        priors={"continuation": 0.71, "reversal": 0.19,
                "chop": 0.10})
    verdict["eval_pairs"] = 80
    for cal_version, ver_version in ((None, 999), ("5", 999),
                                     (5, None), (5, 6)):
        cal_body = {**copy.deepcopy(body),
                    "type": "judgment_priors"}
        if cal_version is not None:
            cal_body["version"] = cal_version
        ver_body = {**copy.deepcopy(verdict),
                    "type": "judgment_priors_verdict"}
        if ver_version is not None:
            ver_body["calibration_version"] = ver_version
        state = {"last_calibration": cal_body,
                 "last_verdict": ver_body}
        assert cal.provider_from_state(
            state, mode="calibrated").in_force == "stated", \
            (cal_version, ver_version)


# ------------------------------------------------------- composed
def test_composed_degenerate_stack_mints_nothing():
    # Forged: synonym hard code beside a fill, epsilon
    # episodes, cooldown synonym, contradictory v2 zone,
    # secret dress -- nothing mints, nothing leaks.
    assert val.gate_class(
        {"gate_order_result": "filled",
         "gate_reason_code": "friction_refusal"}) == \
        val.GATE_REFUSED_HARD
    pairs = [_pair(f"2026-01-0{i + 1}T00:00:00Z", sit,
                   structure="trending")
             for i, sit in enumerate(("16", "16.0000001"))]
    cell = cal.calibrate(pairs)["cells"]["trend|with_bias"]
    assert cell["eff_n"] == 1.0
    eng = ConfluenceEngine([], NS(), _Journal())
    verdict = {"allowed": True, "direction": 1,
               "regime": "ranging",
               "cooldown_edges": ["low_edge"]}
    assert not eng.gate_paper_signal(
        _pb(), _signal(), _ctx(),
        hierarchy_verdict=verdict)[0]
    zone = score_confluence(
        2000.0,
        structure=[Factor("structure", 2000.0, 1, "support")],
        fvg=[Factor("fvg", 2000.0, 2, "bearish_fvg")],
        atr=10.0)
    assert not is_high_quality(zone)
    assert VAL not in _clean_text(f"cookie: {VAL}")

    # Honest: gate, calibration, v2 quality all work.
    verdict["cooldown_edges"] = ["high"]
    assert eng.gate_paper_signal(
        _pb(), _signal(), _ctx(),
        hierarchy_verdict=verdict)[0]
    zone = score_confluence(
        2000.0,
        structure=[Factor("structure", 2000.0, 1, "support")],
        vp=[Factor("vp", 2000.0, -1, "POC")], atr=10.0)
    assert is_high_quality(zone)
    tracker = FVGTracker()
    tracker.on_bar(2000.0, 1990.0, 0)
    tracker.on_bar(2010.0, 2000.0, 1)
    tracker.on_bar(2020.0, 2005.0, 2)
    assert len(tracker.active()) == 1
    restored = FVGTracker.from_dict(tracker.to_dict())
    assert len(restored.active()) == 1
