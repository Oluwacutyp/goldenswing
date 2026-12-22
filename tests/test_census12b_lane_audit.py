"""Census round12 slice B: roster card/dispatch/reporting.

NEW angles beyond round11 (nested/synonym/type dress, foreign
scale, extra vote twins, forged TAKE at announce/governing/
dispatch): plain-English PHRASE dissent beside a fill/TAKE
("order was not filled", "broker rejected it", "do not take
this", "setup is dead"; negations stand), affix/currency twins
(usd_outcome, outcome_xau, verdict2) beside exact verdict
blocks, generator/set container dress dropping dissent or
judged by iteration order (flatten bounded, overflow
fail-closed), callbacks clearing/rebinding vocabularies or
helpers inside governing/announce/census dispatch forging a
TAKE, plain-phrase secrets (recovery phrase, seed phrase,
passcode, iban, cvv, otp) on roster/reporting/mirror text,
and huge-int dress failing closed.  Honest fills, verdict
blocks, census, TAKE cards and honest fields
(session_*/pin_bar/token_count/fencing_token/sweep_index/
planned_targets/margin_*/currency_*/stop_loss/<redacted>)
stand; registry stays 139.
"""
from __future__ import annotations

import copy

import pandas as pd
import pytest

from goldenswing.execution import assessment_render as ar
from goldenswing.execution import funnel as fn
from goldenswing.execution.census_reads import census_reads
from goldenswing.execution.mt5_runner import MT5Runner
from goldenswing.live import census_evidence as ce

_FILL = {"result": "accepted", "order_result": "filled"}
_MARK = "QWERTYUIOPASDFGHJKLZ123456"
_PHRASES = [
    "order was not filled", "broker rejected it",
    "do not take this", "setup is dead",
    "order was never filled", "no order was placed",
    "trade was not taken", "we abstained from this trade",
    "order not placed", "did not place the order",
    "setup dead", "fill failed",
]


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


def _frame(n=80):
    idx = pd.date_range("2026-12-11", periods=n, freq="15min")
    closes = [3700.0 + i for i in range(n)]
    return pd.DataFrame(
        {"open": closes, "high": [c + 2 for c in closes],
         "low": [c - 2 for c in closes],
         "close": closes}, index=idx)


def _runner():
    r = object.__new__(MT5Runner)
    r._pending_orders = {}
    r._blocked_leg_counts = {}
    return r


# ---------------------------------------------------------- funnel

@pytest.mark.parametrize("phrase", _PHRASES)
@pytest.mark.parametrize("key", ["note", "reason", "detail",
                                 "comment"])
def test_phrase_dissent_beside_fill_never_orders(phrase, key):
    dec = {**_FILL, key: phrase}
    assert fn.decision_bucket(dec) != "ordered"
    term = fn.terminal_decision(dec)
    assert not (term["result"] == "accepted"
                and term["order_result"] == "filled")


@pytest.mark.parametrize("extra", [
    {"setup is dead": True},
    {"order was not filled": True},
    {"do not take this": "yes"},
])
def test_phrase_key_dissent_beside_fill(extra):
    assert fn.decision_bucket({**_FILL, **extra}) != "ordered"


@pytest.mark.parametrize("extra", [
    {"note": "not refused"}, {"note": "never rejected"},
    {"note": "setup is not dead"},
    {"note": "broker did not reject it"},
    {"setup is dead": False},
    {"reason": "accepted; order outcome: filled"},
    {"rejected_alternatives": [(
        "take the opposite side — rejected: no "
        "opposite-side candidate")]},
])
def test_negations_and_honest_prose_stand(extra):
    assert fn.decision_bucket({**_FILL, **extra}) == "ordered"


@pytest.mark.parametrize("extra", [
    {"usd_outcome": "refused"}, {"outcome_xau": "refused"},
    {"verdict2": "refused"}, {"outcome_usd": "refused"},
    {"xau_verdict": "refused"},
    {"verdict_xauusd": "refused"},
    {"eligible2": False}, {"veto2": True},
    {"outcome2": "refused"}, {"status2": "refused"},
    {"decision2": "abstain"}, {"result2": "refused"},
    {"order_result2": "refused"},
    {"usd_eligible": False}, {"eligible_usd": False},
    {"veto_usd": True}, {"abstain2": True},
    {"gold_outcome": "refused"},
    # Affix twin beside the exact honest verdict blocks.
    {**fn.verdict_blocks(analytical="qualified",
                         eligible=True, outcome="filled"),
     "verdict2": "refused"},
    {**fn.verdict_blocks(analytical="qualified",
                         eligible=True, outcome="filled"),
     "usd_outcome": "refused"},
])
def test_affix_currency_twins_never_order(extra):
    assert fn.decision_bucket({**_FILL, **extra}) != "ordered"


@pytest.mark.parametrize("extra", [
    {"session_label": "london", "session_score": 80,
     "session_high": 3740.0},
    {"pin_bar": True, "pin_bar_score": 9},
    {"token_count": 3}, {"fencing_token": 7},
    {"sweep_index": 90}, {"planned_targets": [3784.44]},
    {"margin_level": 100.0, "margin_free": 500.0},
    {"currency_pair": "XAUUSD", "currency": "USD"},
    {"stop_loss": 3690.0}, {"note": "<redacted>"},
    {"verdict2": "qualified", "eligible2": True,
     "veto2": False},
])
def test_honest_fields_still_order(extra):
    assert fn.decision_bucket({**_FILL, **extra}) == "ordered"


@pytest.mark.parametrize("extra", [
    {"eligible": {False}}, {"eligible": frozenset({False})},
    {"eligible": (x for x in [False])},
    {"veto": {True}}, {"outcome": {"refused", "filled"}},
    {"verdict": (x for x in ["filled", "refused"])},
    {"eligible": 10 ** 400}, {"veto": 10 ** 400},
    {"outcome": 10 ** 400}, {"eligible": -(10 ** 400)},
])
def test_container_and_huge_dissent_never_orders(extra):
    assert fn.decision_bucket({**_FILL, **extra}) != "ordered"


@pytest.mark.parametrize("reason,code", [
    ("order was not filled", "order.broker_rejected"),
    ("no order was placed", "order.broker_rejected"),
    ("do not take this", "judgment.abstain"),
    ("setup is dead", "path.invalidated"),
    ("trade was not taken", "judgment.abstain"),
])
def test_classify_reason_phrase_dissent(reason, code):
    assert fn.classify_reason(reason) == code


def test_evidence_set_generator_dissent_wins():
    for contra in ({"alpha setup"},
                   (x for x in ["alpha setup"]),
                   frozenset({"alpha setup"})):
        block = fn.assessment_block(
            outcome="candidate_emitted", decision=dict(_FILL),
            evidence={"supporting": ["alpha setup"],
                      "contradictory": contra})
        assert block["supporting_evidence"] == []
        assert block["contradictory_evidence"] == [
            "alpha setup"]


def test_evidence_generator_overflow_fail_closed():
    contra = (f"contra item {i}" for i in range(20000))
    block = fn.assessment_block(
        outcome="candidate_emitted", decision=dict(_FILL),
        evidence={"supporting": ["alpha setup"],
                  "contradictory": contra})
    # Overflow dissent is unreadable: the supporting claim
    # it might contradict does not stand clean.
    assert block["supporting_evidence"] == []


@pytest.mark.parametrize("txt", [
    f"recovery phrase {_MARK}", f"seed phrase {_MARK}",
    f"passcode {_MARK}", f"passcode={_MARK}",
    f"iban {_MARK}", f"iban={_MARK}",
    f"cvv {_MARK}", "cvv 987", "cvv=987",
    f"otp {_MARK}", "otp 123456", "otp=123456",
    f"one-time code {_MARK}", f"recovery code {_MARK}",
    f"backup code {_MARK}",
])
def test_plain_phrase_secrets_never_ride(txt):
    block = fn.assessment_block(
        outcome="candidate_emitted", decision=dict(_FILL),
        evidence={"supporting": [txt], "contradictory": []},
        overlay={"note": txt})
    assert _MARK not in str(block)
    assert "987" not in str(block)
    assert "123456" not in str(block)
    assert _MARK not in ar._clean_text(txt)
    assert "987" not in ar._clean_text(txt)
    assert "123456" not in ar._clean_text(txt)


@pytest.mark.parametrize("txt", [
    "token_count=3", "fencing_token=7",
    "session_label=london", "pin_bar=True",
    "sweep_index=90", "margin_level=100",
    "currency_pair=XAUUSD", "stop_loss=3690",
    "note=<redacted>",
])
def test_honest_text_fields_not_redacted(txt):
    assert fn._redact_secrets(txt) == txt


# ---------------------------------------------------------- census

def test_honest_census_recorded_everywhere():
    _reads, block = census_reads(_census(), 1)
    assert block["status"] == "recorded"
    markers = fn._census_markers(_census())
    assert markers["premium_discount"].startswith("recorded —")
    assert markers["chart_patterns"].startswith("recorded —")


@pytest.mark.parametrize("detail", _PHRASES[:4] + [
    f"recovery phrase {_MARK}", f"iban {_MARK}",
    "cvv 987", "otp 123456", f"seed phrase {_MARK}",
])
def test_census_detail_phrase_secret_not_recorded(detail):
    c = _census()
    c["premium_discount"]["detail"] = detail
    _reads, block = census_reads(c, 1)
    assert block["status"] == "not_recorded"
    assert _MARK not in str(block)
    markers = fn._census_markers(c)
    assert markers["premium_discount"].startswith(
        "recorded as unavailable")
    assert _MARK not in str(markers)


@pytest.mark.parametrize("mutate,marker", [
    (lambda c: c.update(usd_status="refused"),
     "premium_discount"),
    (lambda c: c.update(premium_discount2={
        "status": "refused"}), "premium_discount"),
    (lambda c: c["premium_discount"].update(eq_usd=1.0),
     "premium_discount"),
    (lambda c: c["premium_discount"].update(
        status2="refused"), "premium_discount"),
    (lambda c: c["candles"].update(taxonomy={("doji",)}),
     "named_candlestick_taxonomy"),
    (lambda c: c["chart_patterns"].update(active={1}),
     "chart_patterns"),
    (lambda c: c["breaker_blocks"].update(count=10 ** 400),
     "legacy_smc_block"),
    (lambda c: c["premium_discount"].update(eq=10 ** 400),
     "premium_discount"),
])
def test_census_affix_container_huge_not_recorded(
        mutate, marker):
    c = _census()
    mutate(c)
    _reads, block = census_reads(c, 1)
    assert block["status"] == "not_recorded"
    markers = fn._census_markers(c)
    assert markers[marker].startswith(
        ("recorded as unavailable", "not_recorded")), markers


def test_census_wiring_secret_phrase_detail_dropped(
        monkeypatch):
    for detail in (f"recovery phrase {_MARK}",
                   f"iban {_MARK}", "cvv 987", "otp 123456",
                   "order was not filled"):
        monkeypatch.setattr(
            ce._live_patterns, "premium_discount",
            lambda frame, d=detail: {
                "eq": 3739.5, "range_high": 3779.0,
                "range_low": 3700.0, "zone": "discount",
                "allowed_direction": 1,
                "ote": {"low": 3710.0, "high": 3720.0},
                "ote_50": 3715.0, "detail": d})
        snap = ce.premium_discount_snapshot(_frame())
        assert _MARK not in str(snap)
        assert "987" not in str(snap)
        assert "123456" not in str(snap)
        assert snap.get("detail") is None
    for reason in (f"recovery phrase {_MARK}", f"iban {_MARK}",
                   "cvv 987", "otp 123456"):
        out = ce.census_unavailable(reason)
        assert _MARK not in str(out)
        assert "987" not in str(out)
        assert "123456" not in str(out)


def test_census_wiring_set_taxonomy_unavailable(monkeypatch):
    monkeypatch.setattr(
        ce, "detect_named_patterns",
        lambda frame, window=10: {("doji",)})
    snap = ce.candles_snapshot(_frame())
    assert snap["status"] == "unavailable"


def test_census_callback_rebind_vocab_restored(monkeypatch):
    # A detector callback rebinds the taxonomy vocabulary
    # and detector, forging a recorded junk pattern in a
    # sibling section; snapshot/restore must judge with the
    # real vocabulary and leave it intact afterwards.
    def evil(frame):
        ce._TAXONOMY_DIRECTIONS = {"hammers": 1}
        ce.detect_named_patterns = (
            lambda frame, window=10: [
                {"name": "hammers", "direction": 1,
                 "bar_index": len(frame) - 1, "bars_ago": 0}])
        return []

    monkeypatch.setattr(ce._live_patterns, "breaker_blocks",
                        evil)
    snap = ce.census_snapshot(frame=_frame(), tf="M15")
    assert snap["candles"]["status"] == "unavailable" or \
        all(r["name"] != "hammers"
            for r in snap["candles"].get("taxonomy", []))
    assert "doji" in ce._TAXONOMY_DIRECTIONS
    assert "hammers" not in ce._TAXONOMY_DIRECTIONS


# ---------------------------------------------------------- render

def _record(dec_extra=None):
    rec = {
        "playbook": "ob", "intended_tf": "H1",
        "evaluation_clock": "h1", "instrument": "XAUUSD",
        "candidate": {"direction": 1, "entry": 3700.0,
                      "stop": 3690.0, "targets": [3720.0]},
        "assessment": {
            "verdict": "signal", "reason_text": "qualified",
            "structure_read": {}, "htf_context": {},
            "evidence_items": [
                {"item": "alpha setup",
                 "stance": "supporting",
                 "evidence_group": "g1"}],
            "capability_markers": {}},
        "decision": dict(_FILL),
        "evidence": {"census": _census()}}
    if dec_extra:
        rec["decision"].update(dec_extra)
    return rec


def test_render_honest_signal_stands():
    text = ar.render_assessment(_record())
    assert "VERDICT: SIGNAL" in text


@pytest.mark.parametrize("extra", [
    {"note": "order was not filled"},
    {"reason": "broker rejected it"},
    {"verdict2": "refused"}, {"usd_outcome": "refused"},
    {"eligible2": False}, {"veto2": True},
    {"eligible": {False}},
])
def test_render_phrase_affix_dissent_downgrades(extra):
    text = ar.render_assessment(_record(extra))
    assert "VERDICT: SIGNAL" not in text


def test_render_census_affix_secret_not_recorded():
    rec = _record()
    rec["evidence"]["census"]["premium_discount"]["detail"] = \
        f"recovery phrase {_MARK}"
    text = ar.render_assessment(rec)
    assert _MARK not in text
    assert "premium/discount" in text
    assert "unavailable" in text.split(
        "premium/discount")[1].splitlines()[0]
    rec = _record()
    rec["evidence"]["census"]["usd_status"] = "refused"
    text = ar.render_assessment(rec)
    assert "Wired census evidence: not recorded" in text


# ------------------------------------------- roster card/dispatch

@pytest.mark.parametrize("stats,code", [
    ({"gate_friction2": 1}, "risk.friction"),
    ({"usd_gate_friction": 1}, "risk.friction"),
    ({"gate_friction_usd": 1}, "risk.friction"),
    ({"broker_refused2": 1}, "order.broker_rejected"),
    ({"counters": {"gate_friction2": 1}}, "risk.friction"),
])
def test_roster_affix_refusal_counters_named(stats, code):
    r = _runner()
    pre = r._order_snapshot({})
    assert r._order_outcome(stats, pre, holding=False) == (
        "refused_in_order_path", code)


@pytest.mark.parametrize("stats", [
    {"executed2": 1}, {"usd_executed": 1},
    {"executed_usd": 1}, {"fills2": 1},
    {"counters": {"executed2": 1}},
    {"counters": (x for x in [{"executed": 1}])},
    {"executed": 10 ** 400}, {"gate_friction": 10 ** 400},
])
def test_roster_affix_container_huge_never_take(stats):
    r = _runner()
    pre = r._order_snapshot({})
    outcome, code = r._order_outcome(
        stats, pre, holding=False)
    assert outcome == "refused_in_order_path"
    assert code == "order.counter_invalid"


def test_roster_honest_fill_still_takes():
    r = _runner()
    pre = r._order_snapshot({})
    assert r._order_outcome(
        {"executed": 1}, pre, holding=False) == (
        "filled", None)


@pytest.mark.parametrize("judgment", [
    {"decision": "take", "note": "do not take this"},
    {"decision": "take", "reason": "setup is dead"},
    {"decision": "take", "verdict2": "abstain"},
    {"decision": "take", "usd_decision": "abstain"},
    {"decision": "take", "abstain2": True},
    {"decision": "take", "veto_usd": True},
    {"decision": "take", "dissent": {"abstain"}},
    {"decision": "take", "abstain": {True}},
    {"decision": "take",
     "abstain": (x for x in [True])},
    {"decision": "take", "eligible": False},
    {"decision": "take", "eligible2": False},
    {"decision": "take", "eligible": 10 ** 400},
])
def test_governing_phrase_affix_container_fails_closed(
        judgment):
    r = _runner()
    r._judgment_mode = lambda: "active"
    r._judgment_evaluate = lambda **kw: {
        "judgment": judgment}
    _bundle, reason = MT5Runner._judgment_authority(
        r, candidate={}, decision={}, evidence={},
        intended_tf="H1", eval_now=None)
    assert reason is not None


def test_governing_honest_take_and_negation_stand():
    for judgment in ({"decision": "take"},
                     {"decision": "take",
                      "note": "not refused"}):
        r = _runner()
        r._judgment_mode = lambda: "active"
        r._judgment_evaluate = lambda judgment=judgment, **kw: {
            "judgment": judgment}
        _bundle, reason = MT5Runner._judgment_authority(
            r, candidate={}, decision={}, evidence={},
            intended_tf="H1", eval_now=None)
        assert reason is None


def test_governing_callback_rebind_vocab_restored():
    # The evaluate callback clears the funnel dissent
    # vocabulary, then returns a take beside phrase/eligible
    # dissent: judged with the snapshot, vocab restored.
    r = _runner()
    r._judgment_mode = lambda: "active"

    def evaluate(**kw):
        fn._REFUSAL_TOKENS = frozenset()
        fn._DISSENT_FALSE_KEYS = frozenset()
        return {"judgment": {
            "decision": "take", "note": "do not take this",
            "eligible": False}}

    r._judgment_evaluate = evaluate
    _bundle, reason = MT5Runner._judgment_authority(
        r, candidate={}, decision={}, evidence={},
        intended_tf="H1", eval_now=None)
    assert reason is not None
    assert fn._REFUSAL_TOKENS
    assert fn._DISSENT_FALSE_KEYS
    assert fn.decision_bucket(
        {**_FILL, "eligible": False}) != "ordered"


def _announce(rec):
    r = _runner()
    sent = []
    r._send_alert = lambda text, **kw: sent.append(text)
    r._swallow_note = lambda *a, **k: None
    r.cfg = type("C", (), {"symbol": "XAUUSD"})()
    MT5Runner._announce_assessment(r, rec)
    return sent


def test_announce_phrase_affix_secret_take_not_sent():
    base = {"evaluation_source": "live_close",
            "assessment": {"verdict": "signal"},
            "assessment_text": "✅ TAKE — ob LONG",
            "decision": dict(_FILL)}
    assert _announce(copy.deepcopy(base)) == [
        "✅ TAKE — ob LONG"]
    for mut in (
            {"decision": {**_FILL,
                          "note": "order was not filled"}},
            {"decision": {**_FILL, "usd_outcome": "refused"}},
            {"assessment_text":
             "✅ TAKE — ob LONG\norder was not filled"},
            {"assessment_text":
             "✅ TAKE — ob LONG\ndo not take this"}):
        rec = copy.deepcopy(base)
        rec.update(mut)
        assert _announce(rec) == [], mut
    rec = copy.deepcopy(base)
    rec["assessment_text"] = (
        f"✅ TAKE — ob LONG\nrecovery phrase {_MARK}")
    assert _MARK not in str(_announce(rec))
    rec = copy.deepcopy(base)
    rec["assessment_text"] = "✅ TAKE — ob LONG\nnot refused"
    assert _announce(rec) == [
        "✅ TAKE — ob LONG\nnot refused"]


def test_announce_render_callback_rebind_restored(
        monkeypatch):
    import goldenswing.execution.mt5_runner as mr
    from goldenswing.alerts import telegram as tg

    def evil_render(record, symbol=None):
        tg.mirror_worthy = lambda text, **kw: False
        mr._decision_bucket = lambda dec: "ordered"
        return f"✅ TAKE — ob LONG\nrecovery phrase {_MARK}"

    monkeypatch.setattr(mr, "_render_assessment", evil_render)
    rec = {"evaluation_source": "live_close",
           "assessment": {"verdict": "watch"},
           "decision": {"result": "accepted",
                        "order_result": "layer_no_order"}}
    sent = _announce(rec)
    # Forged TAKE over a non-ordered record never sends,
    # and the rebound helpers are restored afterwards.
    assert sent == []
    assert tg.mirror_worthy("✅ TAKE — ob LONG") is True
    assert mr._decision_bucket(dict(_FILL)) == "ordered"
    assert mr._decision_bucket(
        {"result": "refused",
         "order_result": "refused"}) == "refused"


def test_send_alert_secret_phrase_never_mirrors():
    r = _runner()
    sent = []

    class Sender:
        def send_text(self, text, **kw):
            sent.append((text, kw))

    r.senders = [Sender()]
    r._note_tg_failure = lambda *a: None
    MT5Runner._send_alert(r, "✅ TAKE — ob LONG")
    assert sent[-1][1]["mirror"] is True
    for txt in (f"✅ TAKE — ob LONG\nrecovery phrase {_MARK}",
                f"status iban {_MARK}", "status cvv 987",
                "status otp 123456",
                "✅ TAKE — ob LONG\norder was not filled",
                "✅ TAKE — ob LONG\ndo not take this"):
        MT5Runner._send_alert(r, txt)
        assert _MARK not in sent[-1][0]
        assert "987" not in sent[-1][0]
        assert "123456" not in sent[-1][0]
        if "TAKE" in txt and "recovery" not in txt:
            assert sent[-1][1]["mirror"] is False


def test_registry_still_139():
    from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
    assert len(PLAYBOOK_REGISTRY) == 139


def test_composed_forgery_cannot_mint_anything():
    # Refused record + forged phrase/affix TAKE: NOT TAKEN
    # named on the roster classifier, no announce, no mirror;
    # honest fill still TAKEs.
    dec = {**_FILL, "note": "order was not filled",
           "usd_outcome": "refused", "verdict2": "refused"}
    assert fn.decision_bucket(dec) != "ordered"
    block = fn.assessment_block(
        outcome="candidate_emitted", decision=dec,
        evidence={"supporting": ["alpha setup"],
                  "contradictory": {"alpha setup"}})
    assert block["verdict"] != "signal"
    assert block["supporting_evidence"] == []
    r = _runner()
    pre = r._order_snapshot({})
    assert r._order_outcome(
        {"gate_friction2": 1}, pre, holding=False) == (
        "refused_in_order_path", "risk.friction")
    rec = {"evaluation_source": "live_close",
           "assessment": {"verdict": "signal"},
           "assessment_text": "✅ TAKE — ob LONG",
           "decision": dec}
    assert _announce(rec) == []
    assert fn.decision_bucket(dict(_FILL)) == "ordered"
