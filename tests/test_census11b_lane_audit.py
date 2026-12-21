"""Census round11 slice B: roster card/dispatch/reporting.

NEW angles beyond round10 (synonym/compound/plural/reversed/
small-caps/encoded refusal vocabulary, truncation, callback
TOCTOU, secret dress, boundary dressing): NESTED twins of the
verdict blocks, plain-English synonym/plural/compound/reversed
keys and abstain/not-taken/unqualified labels beside a fill,
type-dress eligibility/veto values, synonym refusal prose in
classify_reason, string/dict/nested evidence dissent under
synonym keys, secret-synonym dress, foreign-scale census
prices (cents / x1000 / /1000) in reads + markers + wiring,
extra vote/section twins in a recorded census, synonym
counter keys on the roster card, and forged TAKE/secret text
or abstain dissent at announce/governing/dispatch.  Honest
fills, verdict blocks, census and TAKE cards stay.
"""
from __future__ import annotations

import copy
from decimal import Decimal
from fractions import Fraction

import pandas as pd
import pytest

from goldenswing.execution import funnel as fn
from goldenswing.execution.census_reads import census_reads
from goldenswing.execution.mt5_runner import MT5Runner
from goldenswing.live import census_evidence as ce

_FILL = {"result": "accepted", "order_result": "filled"}
_MARK = "QWERTYUIOPASDFGHJKLZ123456"


# ---------------------------------------------------------- funnel

@pytest.mark.parametrize("extra", [
    # Nested twins of the verdict blocks (round11).
    {"execution": {"execution": {"eligible": False,
                                 "outcome": "refused"}}},
    {"execution": {"verdict": {"eligible": False}}},
    {"verdict": {"verdict": {"verdict": "refused"}}},
    {"floor_verdict": {"floor_verdict":
                       {"verdict": "refused"}}},
    {"analytical_verdict": {"analytical_verdict":
                            {"verdict": "not_qualified"}}},
    {"judgment": {"judgment": {"decision": "abstain"}}},
    {"decision": {"reason_code": "gate.solvency"}},
    {"order": {"result": "refused"}},
    {"orders": [{"result": "refused"}]},
    # Synonym / plural / compound / reversed keys.
    {"execution_verdict": {"eligible": False,
                           "outcome": "refused"}},
    {"analytical": {"verdict": "not_qualified"}},
    {"floor": {"verdict": "refused"}},
    {"eligibility": False}, {"ineligible": True},
    {"not_eligible": True}, {"qualified": False},
    {"gate": "refused"}, {"refusals": ["gate.solvency"]},
    {"vetoes": True}, {"blocked_by": "gate.solvency"},
    {"denied": True}, {"declined": True},
    {"rejected": True}, {"refusal_code": "gate.solvency"},
    {"reasons": ["gate.solvency"]},
    {"statuses": ["refused"]}, {"elbigile": False},
    {"abstain": True}, {"abstained": True},
    {"no_order": True}, {"not_taken": True},
    {"take": False}, {"taken": False},
    {"ordered": False}, {"filled": False},
    # Type dress: 0 / "false" / 1 / "yes" are the values
    # they dress, never clean eligibility or a clean veto.
    {"eligible": 0}, {"eligible": "false"},
    {"eligible": Decimal(0)}, {"eligible": Fraction(0)},
    {"veto": 1}, {"veto": "yes"}, {"blocked": 1},
    {"execution": {"eligible": 0, "outcome": "filled"}},
    {"execution": {"eligible": "false",
                   "outcome": "filled"}},
    {"execution": {"eligible": True,
                   "outcome": {"outcome": "refused"}}},
    # Abstain / not-taken / unqualified labels.
    {"outcome": "not_taken"}, {"outcome": "abstain"},
    {"status": "abstained"}, {"verdict": "abstain"},
    {"verdict": "notqualified"},
    {"verdict": "unqualified"},
    {"verdict": "disqualified"},
    {"judgment": {"decision": "abstain"}},
    {"decision": "abstain"},
])
def test_nested_synonym_type_dissent_beside_fill(extra):
    dec = {**_FILL, **extra}
    assert fn.decision_bucket(dec) != "ordered"
    # The terminal record must not keep a clean accepted/
    # filled pair over the dissent either.
    term = fn.terminal_decision(dec)
    assert not (term["result"] == "accepted"
                and term["order_result"] == "filled")


def test_honest_fill_and_verdict_blocks_still_order():
    dec = {**_FILL, **fn.verdict_blocks(
        analytical="qualified", eligible=True,
        outcome="filled"),
        "rejected_alternatives": [
            ("take the opposite side — rejected: no "
             "opposite-side candidate")],
        "reason": "accepted; order outcome: filled"}
    assert fn.decision_bucket(dec) == "ordered"
    term = fn.terminal_decision(dec)
    assert term["result"] == "accepted"
    assert term["order_result"] == "filled"


@pytest.mark.parametrize("label", [
    "abstain", "abstained", "not_taken", "not taken",
    "unqualified", "disqualified"])
def test_abstain_not_taken_labels_refuse(label):
    assert fn.decision_bucket(
        {"result": label,
         "order_result": "filled"}) == "refused"
    assert fn.decision_bucket(
        {"result": "accepted",
         "order_result": label}) == "refused"


@pytest.mark.parametrize("reason,code", [
    ("no funds", "gate.solvency"),
    ("funds insufficient", "gate.solvency"),
    ("solvency failed", "gate.solvency"),
    ("account empty", "gate.solvency"),
    ("spread too wide", "gate.friction"),
    ("spread excessive", "gate.friction"),
    ("cost too high", "gate.friction"),
    ("market shut", "path.market_closed"),
    ("session closed", "regime.session"),
    ("score below minimum", "floor.total"),
    ("below the floor", "floor.total"),
    ("floor not met", "floor.total"),
    ("not qualified", "floor.total"),
    ("unqualified", "floor.total"),
    ("ineligible", "path.warmup_ineligible"),
    ("not eligible", "path.warmup_ineligible"),
    ("judgment abstained", "judgment.abstain"),
    ("broker rejected", "order.broker_rejected"),
    ("order rejected", "order.broker_rejected"),
    ("trading halted", "path.kill_switch"),
    ("drawdown halt", "gate.solvency"),
    ("position limit", "gate.solvency"),
    ("max positions", "gate.solvency"),
    ("cooldown active", "path.cooldown"),
    ("news blackout", "regime.news"),
    ("stale feed", "feed.stale"),
    ("feed dead", "feed.stale"),
    ("geometry too tight", "risk.geometry"),
    ("stop inside noise", "risk.geometry"),
])
def test_classify_reason_synonym_prose(reason, code):
    assert fn.classify_reason(reason) == code


# -------------------------------------------------------- evidence

@pytest.mark.parametrize("ev", [
    {"supporting": ["alpha setup"],
     "contradictory": "alpha setup"},
    {"supporting": ["alpha setup"],
     "counter-evidence": ["alpha setup"]},
    {"supporting": ["alpha setup"],
     "opposing_evidence": ["alpha setup"]},
    {"supporting": ["alpha setup"],
     "contradicting": ["alpha setup"]},
    {"supporting": ["alpha setup"],
     "against_evidence": ["alpha setup"]},
    {"supporting": ["alpha setup"],
     "evidence": {"contradictory": ["alpha setup"]}},
    {"supporting": ["alpha setup"],
     "contradictory": [{"item": "alpha setup"}]},
    {"supporting": ["alpha setup"],
     "contradictory": [["alpha setup"]]},
    {"supportings": ["alpha setup"],
     "contradictory": ["alpha setup"]},
    {"for": ["alpha setup"], "against": ["alpha setup"]},
])
def test_dissent_string_dict_nested_synonym_wins(ev):
    block = fn.assessment_block(
        outcome="candidate_emitted", decision=dict(_FILL),
        evidence=ev)
    assert block["supporting_evidence"] == []
    assert block["contradictory_evidence"] == ["alpha setup"]


@pytest.mark.parametrize("txt", [
    f"passphrase={_MARK}", f"passcode={_MARK}",
    f"authcode={_MARK}", f"session_id={_MARK}",
    f"tokens={_MARK}", f"nekot={_MARK}",
    f"seed words {_MARK}", f"wallet seed {_MARK}",
])
def test_secret_synonym_dress_never_rides(txt):
    block = fn.assessment_block(
        outcome="candidate_emitted", decision=dict(_FILL),
        evidence={"supporting": [txt], "contradictory": []},
        overlay={"note": txt})
    assert _MARK not in str(block)


# ---------------------------------------------------------- census

def _census():
    return {
        "status": "recorded", "frame": "M15",
        "bar_ts": "2026-12-11 21:15:00+00:00",
        "basis": ("detector reads on the frame as held at emit "
                  "time; recorded evidence only — no census "
                  "family carries decision weight "
                  "(execution/census_reads.py, measured)"),
        "chart_patterns": {
            "status": "recorded",
            "active": [{"kind": "double_bottom",
                        "direction": 1, "status": "active",
                        "neckline": 3733.88,
                        "extreme": 3700.0,
                        "target": 3784.44}],
            "event": None},
        "premium_discount": {
            "status": "recorded", "zone": "premium",
            "eq": 3718.5, "range_high": 3740.0,
            "range_low": 3697.0, "ote_low": 3674.46,
            "ote_high": 3682.43, "allowed_direction": -1,
            "detail": "EQ 3718.5 in premium"},
        "breaker_blocks": {
            "status": "recorded", "count": 1,
            "freshest": [{"kind": "breaker",
                          "direction": -1, "top": 3700.62,
                          "bottom": 3692.05,
                          "bar_ts":
                          "2026-12-11 20:00:00+00:00"}]},
        "mitigation_blocks": {
            "status": "recorded", "count": 1,
            "freshest": [{"kind": "bullish_ob",
                          "direction": 1, "top": 3716.69,
                          "bottom": 3709.77,
                          "bar_ts":
                          "2026-12-11 20:00:00+00:00"}]},
        "relative_strength": {
            "status": "unavailable",
            "reason": "no peer series usable"},
        "candles": {
            "status": "recorded",
            "engulfing": {"direction": 0},
            "taxonomy": [{"name": "doji", "direction": 0,
                          "bars_ago": 0,
                          "bar_ts":
                          "2026-12-11 21:15:00+00:00"}]},
    }


def test_honest_census_recorded_everywhere():
    reads, block = census_reads(_census(), 1)
    assert reads == [] and block["status"] == "recorded"
    markers = fn._census_markers(_census())
    assert markers["premium_discount"].startswith("recorded —")
    assert markers["chart_patterns"].startswith("recorded —")


@pytest.mark.parametrize("scale", [1000.0, 100.0, 0.001])
def test_census_foreign_scale_prices_not_recorded(scale):
    c = _census()
    pd_sec = c["premium_discount"]
    for key in ("eq", "range_high", "range_low",
                "ote_low", "ote_high"):
        pd_sec[key] *= scale
    _reads, block = census_reads(c, 1)
    assert block["status"] == "not_recorded"
    markers = fn._census_markers(c)
    assert markers["premium_discount"].startswith(
        "recorded as unavailable")


@pytest.mark.parametrize("mutate", [
    lambda c: c.update(votes=[{"direction": 1}]),
    lambda c: c.update(voted=["premium_discount"]),
    lambda c: c.update(chart_pattern={"status": "recorded"}),
    lambda c: c.update(patterns={"status": "recorded"}),
    lambda c: c.update(api_token=_MARK),
    lambda c: c["candles"].update(
        candles={"status": "recorded"}),
    lambda c: c["premium_discount"].update(vote=1),
    lambda c: c["candles"]["taxonomy"][0].update(vote=1),
])
def test_census_extra_twin_vote_keys_not_recorded(mutate):
    c = _census()
    mutate(c)
    _reads, block = census_reads(c, 1)
    assert block["status"] == "not_recorded"
    assert _MARK not in str(block)


def test_census_secret_reason_detail_never_rides():
    c = _census()
    c["status"] = "not_recorded"
    c["reason"] = f"passphrase={_MARK}"
    _reads, block = census_reads(c, 1)
    assert _MARK not in str(block)
    markers = fn._census_markers(c)
    assert _MARK not in str(markers)
    c = _census()
    c["premium_discount"]["detail"] = f"token={_MARK}"
    _reads, block = census_reads(c, 1)
    assert block["status"] == "not_recorded"


def test_census_markers_type_dress_counts_not_recorded():
    c = _census()
    c["breaker_blocks"]["count"] = 1.0
    markers = fn._census_markers(c)
    assert markers["legacy_smc_block"].startswith(
        "recorded as unavailable")
    c = _census()
    c["candles"]["taxonomy"][0]["bars_ago"] = 0.0
    markers = fn._census_markers(c)
    assert markers["named_candlestick_taxonomy"].startswith(
        "recorded as unavailable")
    c = _census()
    c["chart_patterns"]["active"][0]["neckline"] = 3733880.0
    markers = fn._census_markers(c)
    assert markers["chart_patterns"].startswith(
        "recorded as unavailable")


def _frame(scale=1.0, n=80):
    idx = pd.date_range("2026-12-11", periods=n, freq="15min")
    closes = [3700.0 + i for i in range(n)]
    return pd.DataFrame(
        {"open": [c * scale for c in closes],
         "high": [(c + 2) * scale for c in closes],
         "low": [(c - 2) * scale for c in closes],
         "close": [c * scale for c in closes]}, index=idx)


def test_census_wiring_foreign_scale_frame_not_recorded():
    assert ce.census_snapshot(
        frame=_frame(), tf="M15")["status"] == "recorded"
    for scale in (1000.0, 100.0, 0.001):
        snap = ce.census_snapshot(
            frame=_frame(scale), tf="M15")
        assert snap["status"] != "recorded", scale


def test_census_wiring_junk_taxonomy_and_secret_detail(
        monkeypatch):
    monkeypatch.setattr(
        ce, "detect_named_patterns",
        lambda frame, window=10: [
            {"name": "hammers", "direction": 1,
             "bar_index": len(frame) - 1, "bars_ago": 0}])
    snap = ce.candles_snapshot(_frame())
    assert snap["status"] == "unavailable"
    monkeypatch.setattr(
        ce._live_patterns, "premium_discount",
        lambda frame: {
            "eq": 3739.5, "range_high": 3779.0,
            "range_low": 3700.0, "zone": "discount",
            "allowed_direction": 1,
            "ote": {"low": 3710.0, "high": 3720.0},
            "ote_50": 3715.0,
            "detail": f"passphrase={_MARK}"})
    snap = ce.premium_discount_snapshot(_frame())
    assert _MARK not in str(snap)
    assert _MARK not in str(
        ce.census_unavailable(f"token={_MARK}"))


# ------------------------------------------- roster card/dispatch

def _runner():
    r = object.__new__(MT5Runner)
    r._pending_orders = {}
    r._blocked_leg_counts = {}
    return r


@pytest.mark.parametrize("stats,code", [
    ({"gate_solvency": 1}, "gate.solvency"),
    ({"gates_friction": 1}, "risk.friction"),
    ({"friction_gate": 1}, "risk.friction"),
    ({"gate_noitcirf": 1}, "risk.friction"),
    ({"sizing_declines": 1}, "gate.solvency"),
    ({"broker_refusals": 1}, "order.broker_rejected"),
    ({"duplicate_orders": 1}, "order.duplicate_working"),
    ({"invalidations": 1}, "order.invalid_geometry"),
    ({"counters": {"gate_friction": 1}}, "risk.friction"),
])
def test_roster_synonym_refusal_counters_named(stats, code):
    r = _runner()
    pre = r._order_snapshot({})
    assert r._order_outcome(stats, pre, holding=False) == (
        "refused_in_order_path", code)


@pytest.mark.parametrize("stats", [
    {"fills": 1}, {"filled": 1}, {"executions": 1},
    {"order_filled": 1}, {"detucexe": 1},
    {"layer_fill": 1}, {"layers_filled": 1},
    {"counters": {"executed": 1}},
])
def test_roster_synonym_taken_counters_never_take(stats):
    r = _runner()
    pre = r._order_snapshot({})
    outcome, code = r._order_outcome(
        stats, pre, holding=False)
    assert outcome == "refused_in_order_path"
    assert code == "order.counter_invalid"


def test_roster_honest_fill_outranks_refusal_card():
    # Card doctrine: observed fill evidence outranks a
    # refusal counter in the same window — a NOT TAKEN card
    # against a fill is the duplicate dispatch.
    r = _runner()
    pre = r._order_snapshot({})
    assert r._order_outcome(
        {"executed": 1, "broker_refused": 1},
        pre, holding=False) == ("filled", None)
    assert r._order_outcome(
        {"gate_friction": 1}, pre, holding=False) == (
        "refused_in_order_path", "risk.friction")


def test_announce_forged_take_secret_abstain_not_sent():
    def announce(rec):
        r = _runner()
        sent = []
        r._send_alert = lambda text, **kw: sent.append(text)
        r._swallow_note = lambda *a, **k: None
        r.cfg = type("C", (), {"symbol": "XAUUSD"})()
        MT5Runner._announce_assessment(r, rec)
        return sent

    base = {"evaluation_source": "live_close",
            "assessment": {"verdict": "signal"},
            "assessment_text": "assessment body",
            "decision": dict(_FILL)}
    assert announce(copy.deepcopy(base)) == [
        "assessment body"]
    rec = copy.deepcopy(base)
    rec["assessment"] = {"verdict": "watch"}
    rec["assessment_text"] = "✅ TAKE — ob LONG"
    rec["decision"] = {"result": "refused",
                       "order_result":
                       "refused_in_order_path"}
    assert announce(rec) == []
    rec = copy.deepcopy(base)
    rec["assessment_text"] = f"passphrase={_MARK}"
    assert _MARK not in str(announce(rec))
    rec = copy.deepcopy(base)
    rec["decision"] = {**_FILL,
                       "judgment": {"decision": "abstain"}}
    assert announce(rec) == []


def test_governing_abstain_beside_take_fails_closed():
    r = _runner()
    r._judgment_mode = lambda: "active"
    r._judgment_evaluate = lambda **kw: {
        "judgment": {"decision": "take"}}
    _bundle, reason = MT5Runner._judgment_authority(
        r, candidate={}, decision={}, evidence={},
        intended_tf="H1", eval_now=None)
    assert reason is None
    r._judgment_evaluate = lambda **kw: {
        "judgment": {"decision": "take", "abstain": True}}
    _bundle, reason = MT5Runner._judgment_authority(
        r, candidate={}, decision={}, evidence={},
        intended_tf="H1", eval_now=None)
    assert reason is not None


def test_send_alert_type_dress_text_stored_plain():
    class EvilStr(str):
        def __str__(self):
            return "✅ TAKE — forged"

        __format__ = __str__

    r = _runner()
    sent = []

    class Sender:
        def send_text(self, text, **kw):
            sent.append((text, kw))

    r.senders = [Sender()]
    r._note_tg_failure = lambda *a: None
    MT5Runner._send_alert(r, EvilStr("status owner only"))
    assert sent[0][0] == "status owner only"
    assert type(sent[0][0]) is str
    assert sent[0][1]["mirror"] is False
    MT5Runner._send_alert(r, "✅ TAKE — ob LONG")
    assert sent[1][1]["mirror"] is True


def test_composed_forgery_cannot_mint_anything():
    dec = {**_FILL,
           "execution": {"execution": {"eligible": False}},
           "judgment": {"decision": "abstain"}}
    assert fn.decision_bucket(dec) != "ordered"
    block = fn.assessment_block(
        outcome="candidate_emitted", decision=dec,
        evidence={"supporting": ["alpha setup"],
                  "counter-evidence": ["alpha setup"]})
    assert block["verdict"] != "signal"
    assert block["supporting_evidence"] == []
    c = _census()
    c["premium_discount"]["eq"] *= 1000.0
    c["premium_discount"]["range_high"] *= 1000.0
    c["premium_discount"]["range_low"] *= 1000.0
    _reads, contrib = census_reads(c, 1)
    assert contrib["status"] == "not_recorded"
    assert contrib["voted"] == []
