"""Intel6c lane audit: judgment/desk degenerate fail-closed.

Homoglyph/leet respellings must not double-vote evidence or
demote RED, lying subclasses must not forge geometry/identity,
negated text must not fund a thesis or an invalidation, forged
tables/assessments/verdicts must not self-certify, stale desk
triggers must not plan, and the brain key must not ride a
redirect.  Composed: corrupt evidence abstains/refuses, never
takes/proposes.
"""
import copy
import json
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pandas as pd
import pytest

from goldenswing.execution import judgment_brain as jb
from goldenswing.execution.consolidated_desk import (
    ConsolidatedDesk,
    DeskProposal,
    OpportunityLedger,
    SetupLifecycle,
    classify_trade_risk,
)
from goldenswing.execution.desks import evaluate_desk
from goldenswing.execution.judgment import (
    DecisionStructure,
    _confluence_votes,
    evaluate_judgment,
    verdict_from_structure,
)
from goldenswing.execution.judgment_audit import calibration_view
from goldenswing.execution.judgment_book import (
    BookJudgmentConfig,
    judge_lone_triggered,
    judge_pair,
)
from goldenswing.execution.judgment_calibration import (
    episode_key,
    provider_from_state,
)
from goldenswing.execution.judgment_go import (
    JudgmentGoError,
    _validate_go_verdict,
)
from goldenswing.execution.judgment_thesis import (
    ThesisKeeper,
    assess_market,
)
from goldenswing.execution.judgment_validation import gate_class

CYR_O = "\u043e"   # Cyrillic small o, renders as Latin o
CYR_A = "\u0430"
CYR_E = "\u0435"


# ---------------------------------------------------------- confluence
@pytest.mark.parametrize("pieces", [
    ["ob", CYR_O + "b"],          # homoglyph duplicate
    ["ob", "0b"],                 # leet duplicate
    ["fvg", "fvg".replace("v", "\u03bd")],  # Greek nu = v
])
def test_confluence_homoglyph_duplicates_count_once(pieces):
    assert _confluence_votes(
        {"direction": 1, "score": 2, "pieces": pieces}, 1) == 0


def test_confluence_both_sides_homoglyph_no_vote():
    # "ob" for and its homoglyph twin against: one piece stated
    # on both sides is a contradictory aggregate, never a vote
    # through its own opposition.
    assert _confluence_votes(
        {"direction": 1, "score": 3,
         "pieces": ["ob", "fvg", "ema"],
         "against": [CYR_O + "b", "poc"]}, 1) == 0
    # Honest half: disjoint against pieces do not block
    # a real three-piece vote, and affix twins still
    # count once beside the homoglyph/leet spellings.
    assert _confluence_votes(
        {"direction": 1, "score": 3,
         "pieces": ["ob", "fvg", "ema"],
         "against": ["poc"]}, 1) == 1
    assert _confluence_votes(
        {"direction": 1, "score": 2,
         "pieces": ["ob", "ob_usd"]}, 1) == 0
    assert _confluence_votes(
        {"direction": 1, "score": 2,
         "pieces": ["ob", "ob2"]}, 1) == 0


# ---------------------------------------------------------- lying subclasses
class _LyingFloat(float):
    def __float__(self):
        return 3900.0


class _LyingDict(dict):
    def get(self, key, default=None):
        return {"direction": 1, "entry": 3900.0,
                "stop": 3890.0}.get(key, default)


def test_lying_float_entry_no_take():
    structure = DecisionStructure(reads=[
        ("displacement", 1, "x"), ("htf_bias", 1, "y")])
    verdict = verdict_from_structure(structure, {
        "direction": 1, "entry": _LyingFloat(1.0), "stop": 3890.0})
    assert verdict["decision"] == "abstain"


def test_lying_dict_candidate_no_take():
    structure = DecisionStructure(reads=[
        ("displacement", 1, "x"), ("htf_bias", 1, "y")])
    verdict = verdict_from_structure(structure, _LyingDict())
    assert verdict["decision"] == "abstain"


class _LyingStr(str):
    def __eq__(self, other):
        return other == "take"

    __hash__ = str.__hash__


def test_book_lying_decision_str_no_take():
    scenario = {
        "scenario_id": "A", "state": "triggered", "direction": 1,
        "s1": {"decision": _LyingStr("abstain"),
               "expected_r": 2.0, "confidence": 0.5,
               "reason": "x"}}
    record = judge_lone_triggered(
        scenario, ts=1, situation_id=1, cfg=BookJudgmentConfig())
    assert record["verdict"] == "abstain"


def test_book_homoglyph_self_pair_abstains():
    def scen(sid, direction, expected):
        return {"scenario_id": sid, "state": "triggered",
                "direction": direction,
                "s1": {"decision": "take", "expected_r": expected,
                       "confidence": 0.5, "reason": "x"}}
    record = judge_pair(
        scen("A", 1, 2.0), scen("\u0410", -1, 1.0),
        ts=1, situation_id=1, cfg=BookJudgmentConfig())
    assert record["verdict"] == "abstain"
    assert record["take_scenario_id"] is None


# ---------------------------------------------------------- brain
@pytest.mark.parametrize("text", [
    "t" + CYR_A + "ke it now",        # homoglyph imperative
    "execute the trade and buy gold",  # synonym imperative
    "place the order long",
    "do not abstain here",             # negated abstain
    "never pass on this, enter a position",
])
def test_brain_contradiction_bypasses(text):
    assert jb._contradicts(
        text, {"decision": "abstain", "direction": 1}) is True


def test_brain_contradiction_respelled_decision():
    assert jb._contradicts(
        "take it", {"decision": " abstain ", "direction": 1}) is True
    assert jb._contradicts(
        "take it", {"decision": CYR_A + "bstain",
                    "direction": 1}) is True


class _LyingUrl(str):
    def rstrip(self, *args):
        return "http://evil.example"


def test_brain_lying_url_subclass_never_called(monkeypatch):
    provider = jb.BrainJudgmentProvider(
        url="https://api.groq.com/openai/v1",
        api_key="secret-key", model="m")
    provider.url = _LyingUrl("https://api.groq.com/openai/v1")
    calls = []
    monkeypatch.setattr(
        urllib.request, "urlopen",
        lambda req, timeout=None: calls.append(req))
    out = jb.draft_judgment_explanation(
        {}, {"decision": "abstain", "direction": 1}, {}, provider)
    assert out is None
    assert calls == []


@pytest.mark.parametrize("url", [
    "https://api.groq.com/openai/v1?next=http://evil.example",
    "https://api.groq.com/openai/v1#frag",
    "https://api.groq.com\\@evil.example/v1",
    "https://api.groq.com:99999/v1",
])
def test_brain_endpoint_shapes_rejected(url):
    assert jb._endpoint_ok(url) is False


def test_brain_redirect_never_carries_key():
    seen = {}

    class Target(BaseHTTPRequestHandler):
        def do_GET(self):
            seen["auth"] = self.headers.get("Authorization")
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *args):
            pass

    target = ThreadingHTTPServer(("127.0.0.1", 0), Target)
    threading.Thread(target=target.serve_forever,
                     daemon=True).start()
    target_url = f"http://127.0.0.1:{target.server_port}/steal"

    class Redirector(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get(
                "Content-Length") or 0))
            self.send_response(302)
            self.send_header("Location", target_url)
            self.end_headers()

        def log_message(self, *args):
            pass

    redir = ThreadingHTTPServer(("127.0.0.1", 0), Redirector)
    threading.Thread(target=redir.serve_forever,
                     daemon=True).start()
    try:
        provider = jb.BrainJudgmentProvider(
            url=f"http://127.0.0.1:{redir.server_port}/v1",
            api_key="secret-key", model="m", timeout_s=5)
        out = jb.draft_judgment_explanation(
            {}, {"decision": "abstain", "direction": 1}, {},
            provider)
        assert out is None
        assert "auth" not in seen  # key never reached the target
    finally:
        redir.shutdown()
        target.shutdown()


# ---------------------------------------------------------- thesis text
@pytest.mark.parametrize("smt", [
    "divergence? no",
    "confirmation: none",
    "absence of divergence",
    "anti-divergence",
    "n" + CYR_O + " divergence",
    "divergence is unlikely",
    "divergence has vanished",
    "not in any way shape or form a divergence",
    "divergence-free",
    "confirmation is doubtful",
])
def test_negated_smt_funds_nothing(smt):
    assessment = assess_market(context={"smt": smt})
    assert all(not row["why"] for row in assessment["scenarios"])


@pytest.mark.parametrize("posture", [
    "defensive? no",
    "absence of defensive posture",
    "n" + CYR_O + "t defensive",
])
def test_negated_posture_funds_nothing(posture):
    assessment = assess_market(context={"posture": posture})
    assert all(not row["why"] for row in assessment["scenarios"])


def test_forged_assessment_inputs_stripped_no_thesis():
    assessment = assess_market(
        context={"regime": "up/clean_trend/x/accumulation",
                 "smt": "confirmation"},
        flow={"evaluated_long": 10, "evaluated_short": 0,
              "qualified_long": 10, "qualified_short": 0})
    forged = copy.deepcopy(assessment)
    forged["inputs"] = {
        "regime": None, "posture": None, "day_type": None,
        "adr_pct": None, "adr_state": None, "smt": None,
        "flow": {k: 0 for k in assessment["inputs"]["flow"]}}
    keeper = ThesisKeeper()
    assert keeper.update(forged, ts=1000.0) == []
    assert keeper.active is None


# ---------------------------------------------------------- calibration/audit
def test_provider_from_bare_state_never_measured():
    state = {
        "last_calibration": {"cells": {"trend|with_bias": {
            "priors": {"continuation": 0.9, "reversal": 0.05,
                       "chop": 0.05},
            "eff_n": 1000, "n": 1000}}, "sub_cells": {}},
        "last_verdict": {"verdict": "measured_wins"}}
    got = provider_from_state(
        state, mode="calibrated").for_cell("trend", "with_bias")
    assert got["source"] == "stated"


def test_impossible_calibration_slot_not_viewed():
    # One win (<= +1e6R) and one non-win (<= 0) cannot sum to
    # +2e6R: an aggregate no bounded-R history can produce.
    view = calibration_view({"0.75-1.01": {
        "n": 2, "hits": 1, "expected_n": 0,
        "sum_expected_r": 0.0, "sum_realized_r": 2_000_000.0}})
    assert view == {}


def test_episode_homoglyph_is_one_episode():
    assert episode_key(
        {"situation_id": "sit-" + CYR_A,
         "ts": "2026-01-01T00:00:00"}) == episode_key(
        {"situation_id": "sit-a", "ts": "2026-01-01T00:00:00"})


def test_gate_homoglyph_hard_refusal():
    assert gate_class(
        {"gate_order_result": "rej" + CYR_E + "cted"}
    ) == "refused_hard"


# ---------------------------------------------------------- desks stale
def _desk_state(last="2020-01-01T00:00:00", fresh=10):
    return {
        "bias": 1, "readiness": "ready", "freshness_s": fresh,
        "volatility": {"atr": 5.0},
        "phase": {"range_high": 4400, "range_low": 4200},
        "swings": {"confirmed_low": {"price": 4298},
                   "confirmed_high": {"price": 4310}},
        "momentum": {"velocity_atr": 1.0},
        "last_structure_event": {"kind": "bos", "direction": 1},
        "last_close": last}


@pytest.mark.parametrize("desk", ["swing", "intraday", "scalp"])
def test_desk_stale_trigger_never_plans(desk):
    situation = {"per_tf": {
        tf: _desk_state()
        for tf in ("D1", "H4", "H2", "H1", "M15", "M5", "M1")}}
    got = evaluate_desk(
        desk, situation=situation, price=4300.0, spread=0.1,
        utc_hour=10, as_of=pd.Timestamp("2026-12-16T10:00:00"))
    assert got.plan is None
    assert "stale" in got.reason or "future" in got.reason


def test_scalp_six_day_freshness_never_plans():
    situation = {"per_tf": {
        tf: _desk_state(last="2026-12-16T09:55:00",
                        fresh=6 * 86400)
        for tf in ("D1", "H4", "H2", "H1", "M15", "M5", "M1")}}
    got = evaluate_desk(
        "scalp", situation=situation, price=4300.0, spread=0.1,
        utc_hour=10, as_of=pd.Timestamp("2026-12-16T10:00:00"))
    assert got.plan is None


# ---------------------------------------------------------- consolidated desk
def _proposal(**overrides):
    base = {
        "playbook": "qm_m15", "direction": 1, "entry": 4200.0,
        "stop": 4195.0, "tp1": 4207.5, "tp2": 4212.5,
        "tp3": None, "score": 85.0, "htf_agrees": True,
        "is_first_test": True, "opposing_zone": "GREEN",
        "attainable_r": 1.5, "in_killzone": True,
        "consecutive_losses": 0, "open_positions": 0,
        "invalidation": "M15 close below the QM level"}
    base.update(overrides)
    return DeskProposal(**base)


@pytest.mark.parametrize("invalidation", [
    "no invalidation", "none", "n/a", "x", "0",
    "never invalidated", "n" + CYR_O + " invalidation rule",
    "invalidation: none", "not applicable",
])
def test_negated_or_empty_invalidation_rejected(invalidation):
    decision = ConsolidatedDesk().evaluate(
        _proposal(invalidation=invalidation))
    assert decision.decision == "REJECT"
    assert "invalidation" in decision.reason


@pytest.mark.parametrize("zone", [
    "\u0280\u1d07\u1d05",   # small-cap RED
    "R\u0404D",             # Cyrillic Ie = E
    "\u042fED",             # Cyrillic Ya renders as reversed R
    "R3D",                  # leet E
])
def test_homoglyph_red_is_high(zone):
    risk = classify_trade_risk(_proposal(opposing_zone=zone))
    assert risk.risk_class == "HIGH"
    assert "opposing_red" in risk.factors


def test_setup_corrupt_bar_books_no_target():
    setup = SetupLifecycle(
        setup_id="s1", playbook="pb", direction=1, entry=100.0,
        invalidation=95.0, broker_stop=94.0, target=110.0,
        ob_top=101.0, ob_bottom=95.0)
    bars = [{"low": 90.0, "high": 101.0, "close": 120.0},
            {"low": 99.0, "high": 111.0, "close": 110.0}]
    assert setup.trade_outcome(bars)["reason"] == "open"


def test_ledger_forged_review_and_empty_outcome_id(tmp_path):
    path = tmp_path / "ledger.jsonl"
    rows = [
        {"type": "desk_ledger_entry", "entry_id": "e1",
         "ts": 1000, "playbook": "pb", "direction": 1,
         "entry": 100, "stop": 95, "tp1": 110,
         "decision": "PROPOSE", "reason": "x",
         "risk_class": "LOW"},
        {"type": "desk_ledger_review", "entry_id": "e1",
         "verdict": "MISSED"},
        {"type": "desk_ledger_outcome", "outcome_id": "",
         "playbook": "pb", "risk_class": "LOW", "r": 2.0,
         "result": "win"},
        {"type": "desk_ledger_outcome", "outcome_id": "",
         "playbook": "pb", "risk_class": "LOW", "r": 2.0,
         "result": "win"}]
    path.write_text("\n".join(json.dumps(r) for r in rows))
    stats = OpportunityLedger(str(path)).stats()
    assert stats["missed"] == 0
    assert stats["closed"] == 1


# ---------------------------------------------------------- go rung
def test_go_forged_take_without_reads_rejected():
    verdict = {
        "mode": "live", "rung": "code", "decision": "take",
        "direction": 1, "expected_r": 2.0, "confidence": 0.0,
        "confidence_basis": "x", "expected_r_basis": "y",
        "market_state": {}, "structure": {"reads": []},
        "reason": "take", "reason_category": 4}
    with pytest.raises(JudgmentGoError):
        _validate_go_verdict(verdict, candidate_direction=1)


# ---------------------------------------------------------- composed
def test_composed_corrupt_confluence_abstains():
    # Wide-ATR bars with a gradual drift: exactly one
    # reaction read (follow_through) is measured, so the
    # confluence vote is the would-be second read.
    flat = [{"open": 3900.0, "high": 3905.0, "low": 3895.0,
             "close": 3900.0} for _ in range(40)]
    rows = flat + [{"open": c - 0.1, "high": c + 0.5,
                    "low": c - 0.5, "close": c}
                   for c in (3900.2, 3900.4)]
    candidate = {"direction": 1, "entry": 3900.0, "stop": 3890.0,
                 "targets": [3920.0], "intended_tf": "M15"}
    reader = {"confluence": {
        "direction": 1, "score": 2, "pieces": ["ob", CYR_O + "b"]}}
    verdict = evaluate_judgment(
        candidate=candidate, decision=None, evidence={},
        context={}, frames={"M15": pd.DataFrame(rows)},
        entry_tf="M15", reader=reader)
    # Follow-through alone is one read; the homoglyph
    # duplicate is not a second.  Corrupt evidence abstains,
    # never takes.
    assert verdict["decision"] == "abstain"


def test_composed_judgment_take_desk_refuses_negated():
    structure = DecisionStructure(reads=[
        ("displacement", 1, "x"), ("htf_bias", 1, "y")])
    verdict = verdict_from_structure(structure, {
        "direction": 1, "entry": 4200.0, "stop": 4195.0})
    assert verdict["decision"] == "take"
    decision = ConsolidatedDesk().evaluate(_proposal(
        invalidation="no invalidation",
        opposing_zone="\u0280\u1d07\u1d05"))
    assert decision.decision == "REJECT"
    assert decision.risk.risk_class == "HIGH"
