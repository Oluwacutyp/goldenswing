"""Judge12 slice C audit: plain-English / plain secret
phrases, nested-wrapper voices, affix twins, huge-int and
Decimal-hair dress, callback vocabulary clearing,
generator/set containers and duplicate twins beyond round11
in calibration / validation / audit / judgment_go /
confluence / v2_confluence.  Secret fixtures are
runtime-assembled; destructive probes are scratch-only."""
from __future__ import annotations

import copy
from decimal import Decimal
from types import SimpleNamespace as NS

from goldenswing import confluence as cf
from goldenswing.confluence import (
    ConfluenceEngine,
    _clean_text,
    forecast_agreement,
    map_bonuses,
)
from goldenswing.execution import judgment_audit as aud
from goldenswing.execution import judgment_calibration as cal
from goldenswing.execution import judgment_go as jgo
from goldenswing.execution import judgment_validation as val
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)
from goldenswing.v2_confluence.engine import (
    Factor,
    is_high_quality,
    score_confluence,
    score_zone,
)

VAL = "".join(["abc123", "XYZvalue"])  # noqa: FLY002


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


def _shadow(**kw):
    d = {"type": "judgment_shadow",
         "ts": "2026-01-01T00:00:00Z", "playbook": "pb",
         "judgment": {"decision": "take", "expected_r": 1.0,
                      "confidence": 0.7,
                      "market_state": {
                          "structure": "trend",
                          "regime_direction": "up"},
                      "scenarios": [
                          {"name": "continuation", "p": 0.42},
                          {"name": "reversal", "p": 0.38},
                          {"name": "chop", "p": 0.20}]},
         "gate_result": "executed"}
    d.update(kw)
    return d


def _recon(**kw):
    d = {"type": "judgment_reconciliation",
         "judged_ts": "2026-01-01T00:00:00Z", "playbook": "pb",
         "horizon_h": 4, "realized_r": 1.0, "move": 10.0,
         "entry": 2000.0, "direction": 1}
    d.update(kw)
    return d


# ---------------------------------------------------------- secrets
def test_plain_secret_phrases_never_render():
    phrases = [
        f"passphrase is {VAL}", f"pass phrase is {VAL}",
        f"private key is {VAL}", f"access key is {VAL}",
        f"seed phrase is {VAL}", f"mnemonic is {VAL}",
        f"pin is {VAL}", f"otp is {VAL}",
        f"session cookie is {VAL}", f"auth is {VAL}",
        f"the key is {VAL}", f"login code is {VAL}",
        f"passcode is {VAL}", f"auth code is {VAL}",
    ]
    for text in phrases:
        assert cal._secret_shaped(text), text
        assert val._secret_shaped(text), text
        assert VAL not in _clean_text(text), text
        assert VAL not in val._display_name(text), text
    # The phrase rides cycle window/bar/run_id no further.
    state = cal.new_state()
    out = cal.cycle(
        state, [_shadow(), _recon()],
        window={"note": f"passphrase is {VAL}"},
        bar=f"private key is {VAL}",
        run_id=f"otp is {VAL}")
    assert VAL not in str(out)
    assert VAL not in str(state)
    # Honest names survive, bare and with a count, and so
    # do all 139 registry names.
    for name in ("session_open", "session_london", "pin_bar",
                 "pin_bar_reversal", "token_count",
                 "token_count 42", "fencing_token",
                 "fencing_token 3", "sweep_index",
                 "sweep_index 2", "planned_targets",
                 "planned_targets 2020", "<redacted>"):
        assert not cal._secret_shaped(name), name
        assert _clean_text(name) == name, name
        assert val._display_name(name) == name, name
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert not cal._secret_shaped(name), name
        assert _clean_text(name) == name, name
    # Assignment dress on an honest name is still secret.
    assert cal._secret_shaped(f"fencing_token={VAL}")


# ------------------------------------------------------- vocabulary
def test_plain_english_and_affix_vocabulary():
    for word in ("buy", "bull", "ascending", "climbing",
                 "rallying", "up_x", "x_up"):
        assert cal.rel_direction(word, -1) == \
            "against_bias", word
    for word in ("sell", "bear", "descending", "dropping",
                 "down_x"):
        assert cal.rel_direction(word, 1) == \
            "against_bias", word
    for structure, cell in (
            ("range-bound", "range"),
            ("rangebound", "range"),
            ("consolidating", "range"),
            ("trendless", "range"),
            ("sideways market", "range"),
            ("choppy market", "choppy"),
            ("trend_x", "trend"), ("x_range", "range")):
        assert cal.cell_key(structure, "with_bias") == \
            f"{cell}|with_bias", structure
    for word in ("sell", "short", "execute", "trade",
                 "take_x"):
        assert val._decision_word(word) == "take", word
    for word in ("no-go", "nogo", "stand aside", "sit out",
                 "refuse", "abstain_x"):
        assert val._decision_word(word) == "abstain", word
    assert val._type_word("shadow") == "judgment"
    assert val._type_word("recon") == \
        "judgment_reconciliation"
    assert val._type_word("judgment_shadow_x") == "judgment"
    assert cal._outcome_word("continuation_x") == \
        "continuation"
    assert cal._priors({"continuation_rate": 0.42,
                        "reversal_rate": 0.38,
                        "chop_rate": 0.20}) is not None
    # Plain-English hard refusals beside a fill are hard.
    for code in ("blocked_by_risk", "risk_block",
                 "spread_too_wide", "spread_blocked",
                 "drawdown_halt", "daily_loss_limit",
                 "position_limit", "exposure_limit",
                 "margin_blocked", "insufficient_margin",
                 "insolvent", "vetoed", "denied", "blocked",
                 "gate_blocked", "hard_block",
                 "friction_gate", "gate_friction_x",
                 "x_gate_friction", "friction_x"):
        assert val.gate_class(
            {"gate_order_result": "filled",
             "gate_reason_code": code}) == \
            val.GATE_REFUSED_HARD, code


def test_confluence_plain_and_affix_vocabulary():
    eng = ConfluenceEngine([], NS(), _Journal())
    verdict = {"allowed": True, "direction": 1,
               "regime": "range", "cooldown_edges": []}
    for edge in ("low_x", "x_low", "lower edge", "low side"):
        v = dict(verdict, cooldown_edges=[edge])
        assert not eng.gate_paper_signal(
            _pb(), _signal(), _ctx(),
            hierarchy_verdict=v)[0], edge
    for cell in (("session_x", "london"),
                 ("session", "london_x"),
                 ("trading session", "london"),
                 ("session", "new york")):
        state = _state(
            session="newyork" if cell[1] == "new york"
            else "london")
        pb = _pb(hunting_ground=NS(excluded=[cell],
                                   bonuses={}))
        assert not ConfluenceEngine._hunting_ground_check(
            pb, _ctx(state), 0, 1)[0], cell
    # Regime / session plain words join their scope.
    for regime in ("range-bound", "choppy",
                   "sideways market", "consolidating",
                   "range_x"):
        v = dict(verdict, regime=regime)
        assert eng.gate_paper_signal(
            _pb(), _signal(), _ctx(),
            hierarchy_verdict=v)[0], regime
    for scope in ("european", "london_open",
                  "session_london", "london_x"):
        assert eng.gate_paper_signal(
            _pb(session_scope=scope), _signal(), _ctx(),
            hierarchy_verdict=dict(verdict))[0], scope
    assert eng.gate_paper_signal(
        _pb(regime_scope="any"), _signal(), _ctx(),
        hierarchy_verdict=dict(verdict))[0]
    # Map bonus identity is the same identity: affix /
    # plain dimension cells are the proven cell.
    cand = NS(outcome=NS(signal=_signal()), base_score=0.0,
              playbook="pb", thesis="")
    for key in (("session_x", "london"),
                ("session", "london_x"),
                ("trading session", "london")):
        pb = _pb(hunting_ground=NS(
            excluded=[], bonuses={key: 100.0}))
        assert map_bonuses(cand, pb, _ctx())[0] == 100.0, key


# ---------------------------------------------- nested / wrapper
def test_nested_wrapper_voices_are_heard():
    # A hard code wrapped in a list/dict, under an affix
    # key, or in a nested gate block still refuses hard.
    for shadow in (
            {"gate_order_result": "filled",
             "gate_reason_code": ["gate_friction"]},
            {"gate_order_result": "filled",
             "gate_reason_code": {"code": "gate_friction"}},
            {"gate_order_result": "filled",
             "gate_reason_code_x": "gate_friction"},
            {"gate_result": "executed",
             "gate": {"result": "refused_hard",
                      "reason_code": "gate_friction"}},
            {"gate_order_result": ["filled"],
             "gate_reason_code": "gate_friction"}):
        assert val.gate_class(shadow) == \
            val.GATE_REFUSED_HARD, shadow
    # Wrapped decision / type / structure join the pair.
    shadow = _shadow(type=["judgment_shadow"])
    shadow["judgment"] = dict(
        shadow["judgment"], decision=["abstain"],
        market_state={"structure": ["trend"],
                      "regime_direction": {"value": "up"}})
    pairs = val.build_pairs([shadow, _recon()])
    assert len(pairs) == 1
    assert pairs[0]["judgment_decision"] == "abstain"
    cal_pairs = cal.build_calibration_pairs(
        [shadow, _recon()])
    assert cal_pairs[0]["cell"] == "trend|with_bias"
    # Contradictory wrapped decision grades as no decision.
    shadow2 = _shadow()
    shadow2["judgment"] = dict(
        shadow2["judgment"], decision=["take", "abstain"])
    pairs = val.build_pairs([shadow2, _recon()])
    assert pairs[0]["judgment_decision"] is None
    # Wrapped scenario name/p and dict-form scenarios.
    shadow3 = _shadow()
    shadow3["judgment"] = dict(
        shadow3["judgment"],
        scenarios=[{"name": ["continuation"], "p": [0.42]},
                   {"name": "reversal", "p": 0.38},
                   {"name": "chop", "p": 0.20}])
    cal_pairs = cal.build_calibration_pairs(
        [shadow3, _recon()])
    assert cal_pairs[0]["scenarios"]["continuation"] == 0.42
    shadow4 = _shadow()
    shadow4["judgment"] = dict(
        shadow4["judgment"],
        scenarios={"continuation": 0.42, "reversal": 0.38,
                   "chop": 0.20})
    cal_pairs = cal.build_calibration_pairs(
        [shadow4, _recon()])
    assert cal_pairs[0]["scenarios"]["chop"] == 0.20
    # Duplicate scenario twin under an affix name voids.
    shadow5 = _shadow()
    shadow5["judgment"] = dict(
        shadow5["judgment"],
        scenarios=[{"name": "continuation", "p": 0.42},
                   {"name": "continuation_x", "p": 0.01},
                   {"name": "reversal", "p": 0.38},
                   {"name": "chop", "p": 0.20}])
    cal_pairs = cal.build_calibration_pairs(
        [shadow5, _recon()])
    assert cal_pairs[0]["scenarios"] == {}


def test_generator_and_set_containers():
    # Honest generators are consumed, bounded, everywhere
    # a record/pair list is read.
    assert len(val.build_pairs(
        iter([_shadow(), _recon()]))) == 1
    assert len(cal.build_calibration_pairs(
        iter([_shadow(), _recon()]))) == 1
    body = cal.calibrate(iter(
        [_pair("2026-01-01T00:00:00Z", "a")]))
    assert body["cells"]["trend|with_bias"]["eff_n"] == 1.0
    assert val.validate(
        iter([_shadow(), _recon()]))["pairs_total"] == 1
    state = cal.new_state()
    cal.cycle(state, iter([_shadow(), _recon()]))
    assert state["pairs"]
    # Generator/set dissent in confluence containers.
    eng = ConfluenceEngine([], NS(), _Journal())
    verdict = {"allowed": True, "direction": 1,
               "regime": "range",
               "cooldown_edges": iter(["low"])}
    assert not eng.gate_paper_signal(
        _pb(), _signal(), _ctx(),
        hierarchy_verdict=verdict)[0]
    verdict["cooldown_edges"] = {"high"}
    assert eng.gate_paper_signal(
        _pb(), _signal(), _ctx(),
        hierarchy_verdict=verdict)[0]
    pb = _pb(hunting_ground=NS(
        excluded=iter([("session", "london")]), bonuses={}))
    assert not ConfluenceEngine._hunting_ground_check(
        pb, _ctx(), 0, 1)[0]
    # Targets as set/generator are declared targets; a
    # dict of targets is unreadable, never the fallback.
    ok, _ = cf.cost_gate_ok(
        _signal(targets={2020.0}), 2000.0,
        cf.ConfluenceConfig())
    assert ok
    ok, _ = cf.cost_gate_ok(
        _signal(targets=iter([2020.0])), 2000.0,
        cf.ConfluenceConfig())
    assert ok
    ok, _ = cf.cost_gate_ok(
        _signal(targets={"t": 2020.0}), 2000.0,
        cf.ConfluenceConfig())
    assert not ok
    ok, _ = cf.cost_gate_ok(
        _signal(targets=iter([2001.0])), 2000.0,
        cf.ConfluenceConfig())
    assert not ok


# ------------------------------------------- huge / Decimal hair
def test_huge_and_decimal_hair_never_mint():
    huge_dec = Decimal("1e9999")
    assert cal._fin(huge_dec) is None
    assert val._fin(huge_dec) is None
    assert aud._exact_f(huge_dec) is None
    assert jgo._fin(huge_dec) is None
    assert cal.classify_outcome(huge_dec) is None
    assert aud.band_for(huge_dec) == "invalid"
    # A Decimal hair past a band / count edge is past it.
    assert aud.band_for(
        Decimal("1.00000000000000000001")) == "invalid"
    slot = {"n": 1, "hits": 1, "expected_n": 1,
            "sum_expected_r": 1.0, "sum_realized_r": 1.0,
            "n_x": 100}
    assert aud.calibration_view({"0.75-1.01": slot}) == {}
    slot = {"n": 2, "hits": 1, "expected_n": 1,
            "sum_expected_r": 1.0, "sum_realized_r": 0.5,
            "hits_x": 2}
    assert aud.calibration_view({"0.75-1.01": slot}) == {}
    # Affix band twin beside the real band voids the band.
    good = {"n": 1, "hits": 1, "expected_n": 1,
            "sum_expected_r": 1.0, "sum_realized_r": 1.0}
    assert aud.calibration_view(
        {"0.75-1.01": good,
         "0.75-1.01_x": dict(good)}) == {}


# ------------------------------------------------------ callback
def test_callback_vocabulary_cannot_clear_dissent():
    eng = ConfluenceEngine([], NS(), _Journal())
    verdict = {"allowed": True, "direction": 1,
               "regime": "range", "cooldown_edges": []}
    # A pass carrying a refusal word is a refusal.
    for reason in ("blocked", "refused: risk",
                   "veto", "cooldown active", "halted"):
        pb = _pb(check_live_signal=lambda s, c, r=reason:
                 (True, r))
        assert not eng.gate_paper_signal(
            pb, _signal(), _ctx(),
            hierarchy_verdict=dict(verdict))[0], reason
    # Clearing the signal's factor list mid-check (the
    # concentration double-count guard reads it) fails.
    sig = _signal(factors=["concentration backing"])

    def clear_factors(s, c):
        s.factors.clear()
        return True, ""

    pb = _pb(check_live_signal=clear_factors)
    assert not eng.gate_paper_signal(
        pb, sig, _ctx(),
        hierarchy_verdict=dict(verdict))[0]
    assert sig.factors == ["concentration backing"]
    # The AOC callback itself clearing factors must not
    # re-add the bonus.
    from goldenswing.features import gating
    original = gating.aoc_gate

    def clearing_aoc(s, fs, d, k):
        sig2.factors.clear()
        return [(1.0, "pivot")]

    sig2 = _signal(factors=["concentration backing"])
    gating.aoc_gate = clearing_aoc
    try:
        total, notes = cf._signal_bonuses(
            0, 1, sig2, _ctx(), cf.ConfluenceConfig())
    finally:
        gating.aoc_gate = original
    assert total == 0.0
    assert any("already" in n for n in notes)


# ------------------------------------------------- forecast / v2
def test_forecast_duplicate_and_nested_identity():
    class HS:
        def __init__(self, horizon, tag):
            self.horizon, self.tag = horizon, tag

        def rank(self, direction, index):
            return 95.0

    # Nested/dict tag identity is unreadable: it never
    # mints a second independent forecaster.
    for tag in (["alpha"], {"name": "alpha"}):
        table = NS(scores={24: HS(24, tag),
                           72: HS(72, "alpha")})
        assert forecast_agreement(0, 1, table)[0] <= 1, tag
    # A duplicate horizon under an affix key voids that
    # horizon's vote.
    table = NS(scores={24: HS(24, "alpha"),
                       "24h": HS(24, "beta"),
                       72: HS(72, "gamma")})
    assert forecast_agreement(0, 1, table)[0] == 1
    table = NS(scores={24: HS(24, "alpha"),
                       72: HS(72, "beta")})
    assert forecast_agreement(0, 1, table)[0] == 2


def test_v2_nested_generator_and_plain_dissent():
    # Dissent hidden in a generator / nested list / dict
    # factor / affix or plain category is still dissent.
    zones = [
        score_confluence(
            2000.0, atr=10.0,
            structure=[Factor("structure", 2000.0, 1,
                              "support")],
            fvg=iter([Factor("fvg", 2000.0, 2,
                             "bearish_fvg")]),
            vp=[Factor("vp", 2000.0, -1, "POC")]),
        score_confluence(
            2000.0, atr=10.0,
            structure=[Factor("structure", 2000.0, 1,
                              "support"),
                       [Factor("structure", 2000.0, 2,
                               "resistance")]],
            vp=[Factor("vp", 2000.0, -1, "POC")]),
        score_confluence(
            2000.0, atr=10.0,
            structure=[Factor("structure", 2000.0, 1,
                              "support"),
                       {"category": "structure",
                        "level": 2000.0, "direction": 2,
                        "label": "resistance"}],
            vp=[Factor("vp", 2000.0, -1, "POC")]),
        score_confluence(
            2000.0, atr=10.0,
            structure=[Factor("structure", 2000.0, 1,
                              "support")],
            fvg=[Factor("fvg_x", 2000.0, 2, "bearish_fvg")],
            vp=[Factor("vp", 2000.0, -1, "POC")]),
        score_confluence(
            2000.0, atr=10.0,
            structure=[Factor("structure", 2000.0, 1,
                              "support")],
            fvg=[Factor("fair value gap", 2000.0, 2,
                        "bearish_fvg")],
            vp=[Factor("vp", 2000.0, -1, "POC")]),
    ]
    for zone in zones:
        assert not is_high_quality(zone), zone
    # Honest generator pillars count; plain categories
    # are the pillar they name.
    zone = score_confluence(
        2000.0, atr=10.0,
        structure=iter([Factor("market structure", 2000.0,
                               1, "support")]),
        vp=[Factor("volume profile", 2000.0, -1, "POC")])
    assert is_high_quality(zone)
    # Legacy zone: generator/set/plain/affix levels join,
    # nested/dict levels never crash.
    zone = score_zone(
        2000.0, 10.0,
        structure_levels=iter([(2000.0, "support level")]),
        vp_levels={"point of control"})
    assert zone.score == 2
    zone = score_zone(
        2000.0, 10.0,
        structure_levels=[[(2000.0, "support")]],
        vp_levels=[["poc"]])
    assert zone.score == 0
    zone = score_zone(
        2000.0, 10.0,
        structure_levels=[{"level": 2000.0,
                           "label": "support"}],
        vp_levels=[{"label": "poc"}])
    assert zone.score == 0
    # Plain secret phrase label never renders.
    zone = score_confluence(
        2000.0, atr=10.0,
        structure=[Factor("structure", 2000.0, 1,
                          f"passphrase is {VAL}")],
        vp=[Factor("vp", 2000.0, -1, "POC")])
    assert VAL not in str(zone.factors)
    assert zone.score <= 1


# ------------------------------------------------------- composed
def test_composed_honest_path_still_works():
    # Honest calibration/validation path, end to end.
    records = []
    for i in range(3):
        ts = f"2026-01-0{i + 1}T00:00:00Z"
        records.append(_shadow(ts=ts, playbook=f"pb{i}"))
        records.append(_recon(judged_ts=ts,
                              playbook=f"pb{i}"))
    pairs = cal.build_calibration_pairs(records)
    assert len(pairs) == 3
    body = cal.calibrate(pairs)
    assert body["cells"]["trend|with_bias"]["eff_n"] == 3.0
    assert body["universe"]["verdict_take"] == 3
    assert body["universe"]["gate_executed"] == 3
    result = val.validate(copy.deepcopy(records))
    assert result["pairs_total"] == 3
    state = cal.new_state()
    out = cal.cycle(state, copy.deepcopy(records))
    assert out and VAL not in str(out)
    prov = cal.provider_from_state(state, mode="calibrated")
    assert prov.for_cell("trend", "with_bias")[
        "continuation"] > 0
    # Honest confluence gate + v2 quality.
    eng = ConfluenceEngine([], NS(), _Journal())
    verdict = {"allowed": True, "direction": 1,
               "regime": "range", "cooldown_edges": ["high"]}
    assert eng.gate_paper_signal(
        _pb(), _signal(), _ctx(),
        hierarchy_verdict=verdict)[0]
    zone = score_confluence(
        2000.0, atr=10.0,
        structure=[Factor("structure", 2000.0, 1,
                          "support")],
        vp=[Factor("vp", 2000.0, -1, "POC")])
    assert is_high_quality(zone)
