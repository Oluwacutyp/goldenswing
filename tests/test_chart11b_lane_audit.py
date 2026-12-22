"""Chart round11 slice B: signal/desk degenerate audit.

Plain-English synonym/compound/reversed/small-caps claim and
lifecycle vocabulary, seed/pin/otp/recovery secret synonyms
with triple-encoded/entity dress, nested wrapper dissent
beside a SIGNAL, a formatter flipping label prices,
generator/set dissent, foreign/claim instruments, evidence
revocation morphology, and claim/secret ticker symbols.
Honest analysis, pin bars and honest plans still render.
"""
import base64
import json
import re
from decimal import Decimal
from fractions import Fraction

import pandas as pd

from goldenswing.charts import desk, recap
from goldenswing.charts import evidence_surface as es
from goldenswing.charts import signal_model as sm
from goldenswing.charts import signal_view as sv
from goldenswing.execution import assessment_render as ar
from goldenswing.execution import consolidated_desk as cd
from goldenswing.execution import desks

_H = "hunt" + "er2"


def _enc(text):
    return base64.b64encode(text.encode()).decode()


_CLAIMS = (
    "execute-now", "open-trade", "open trade", "open position",
    "entry-confirmed", "entry confirmed", "confirmed entry",
    "strong-buy", "strong buy", "strong sell", "take-it",
    "take it", "take this", "buy signal", "sell signal",
    "long now", "short now", "enter trade", "enter position",
    "place order", "send order", "act now", "jump in",
    "signal confirmed", "trade confirmed", "approved entry",
    "entry approved", "execution confirmed", "live trade",
    "trade live", "position live", "active trade",
    "active position", "running trade",
    # lifecycle status claims (short/status-shaped)
    "TP hit", "tp-hit", "target hit", "target reached",
    "bought", "sold", "in-position", "in position",
    "order-working", "order working", "order filled",
    "position open", "trade open",
    # compounds / reversed / small-caps
    "executenow", "opentrade", "strongbuy", "tphit",
    "inposition", "orderworking", "won etucexe",
    "edart nepo", "ꜱᴛʀᴏɴɢ ʙᴜʏ", "ᴏᴘᴇɴ ᴛʀᴀᴅᴇ",
    "ᴇɴᴛʀʏ ᴄᴏɴꜰɪʀᴍᴇᴅ",
)

_SECRETS = (
    "seed " + _H, "pin " + _H, "pin: 1234", "otp " + _H,
    "recovery " + _H, "recovery code " + _H,
    "passphrase " + _H, "mnemonic " + _H,
    "private seed " + _H, "wallet seed " + _H,
    "backup phrase " + _H, "pass phrase " + _H,
    "passcode " + _H, "one-time passcode " + _H,
    "verification code " + _H, "auth code " + _H,
    "login code " + _H, "dees " + _H, "nip " + _H,
    "esarhpssap " + _H,
    _enc(_enc(_enc("TAKE"))),
    _enc(_enc(_enc("token " + _H))),
    "%25252554%25252541%2525254b%25252545",
    "&#116;&#111;&#107;&#101;&#110; " + _H,
    "&amp;#84;&amp;#65;&amp;#75;&amp;#69;",
)


def test_round11_claim_and_secret_vocab_never_rides():
    for junk in _CLAIMS + _SECRETS:
        assert sm._safe_text(junk) == "", junk
        assert sv._safe_text(junk) == "", junk
        assert es._text(junk) == "", junk
        assert ar._clean_text(junk) == "not recorded", junk
    for ok in ("neckline break displaced",
               "take the touch on retest",
               "take-profit hit on retest",
               "pin bar at support",
               "seed of the move",
               "recovery rally into resistance weighed",
               "strong buying pressure into the level",
               "session range held into London",
               "score 70 weighed"):
        assert sm._safe_text(ok) == ok, ok
        assert sv._safe_text(ok) == ok, ok
        assert es._text(ok), ok
        assert ar._clean_text(ok) == ok, ok


def test_recap_and_desk_badge_round11():
    for reason in ("seed " + _H, "strong buy", "TP hit",
                   "pin " + _H):
        clean, model = recap._sanitize_recap_stats({
            "halted": True, "halt_reason": reason})
        assert _H not in str(clean), reason
        assert reason not in str(clean), reason
        assert reason not in str(model.get("halt_badge"))
        badge = desk._sanitize_bento_model(
            {"halt_badge": "RISK HALT ACTIVE — " + reason}, {})
        assert badge["halt_badge"] == "RISK HALT ACTIVE", reason
    clean, _m = recap._sanitize_recap_stats({
        "month_label": "STRONG-BUY", "monthly_target": 100,
        "month_pnl": 10, "month_pct": 10})
    assert clean["month_label"] == ""


def test_ticker_claim_secret_symbols_render_no_price():
    for sym in ("SEED", "PIN", "OTP", "RECOVERY",
                "PASSPHRASE", "MNEMONIC", "STRONG-BUY",
                "TPHIT", "BOUGHT", "INPOSITION",
                "ORDERWORKING", "EXECUTENOW",
                "ENTRYCONFIRMED", "XAUUSD-SEED"):
        line = desk.ticker_line({
            "symbol": sym, "price": 3700.0,
            "tick_state": "live", "tick_age_s": 5})
        assert "3,700" not in line, (sym, line)
    line = desk.ticker_line({
        "symbol": "XAUUSD", "price": 3700.0,
        "tick_state": "live", "tick_age_s": 5})
    assert "XAUUSD 3,700.00" in line
    line = desk.ticker_line({
        "symbol": "EURUSD", "price": 1.08,
        "tick_state": "live", "tick_age_s": 5})
    assert "EURUSD 1.08" in line


def test_evidence_revocation_morphology():
    for notes in ("MEASURED revocation pending",
                  "MEASURED expiry passed",
                  "MEASURED staleness flagged",
                  "MEASURED demotion to watch",
                  "MEASURED downgraded",
                  "MEASURED lapsed",
                  "MEASURED voided",
                  "MEASURED outdated",
                  "MEASURED retirement announced",
                  "MEASURED disqualified",
                  "MEASURED annulled",
                  "MEASURED rescinded"):
        assert es._state_of({"notes": notes}) != "measured", notes
    assert es._state_of(
        {"notes": "MEASURED exp +0.5 PF 1.8 n=88"}) == "measured"


def _record(**over):
    rec = {
        "type": "evaluation", "playbook": "qm_m5",
        "intended_tf": "M5", "evaluation_clock": "m5_close",
        "instrument": "XAUUSD",
        "candidate": {"direction": 1, "entry": 3700,
                      "stop": 3690, "targets": [3750]},
        "decision": {
            "result": "accepted",
            "analytical_verdict": {"verdict": "qualified"},
            "execution": {"eligible": True,
                          "outcome": "placed_pending"}},
        "evidence": {"route": "qm"},
        "assessment": {
            "verdict": "signal",
            "reason_text": "neckline displaced",
            "supporting_evidence": ["displacement"],
            "contradictory_evidence": [],
            "competing_scenarios": [],
            "capability_markers": {}}}
    rec.update(over)
    return rec


def test_assessment_nested_dissent_never_signal():
    assert "VERDICT: SIGNAL" in ar.render_assessment(_record())
    muts = [
        lambda r: r.update(meta={"verdict": "refused"}),
        lambda r: r.update(
            meta={"decision": {"verdict": "refused"}}),
        lambda r: r.update(execution={
            "verdict": "refused", "eligible": False}),
        lambda r: r["decision"].update(
            meta={"verdict": "refused"}),
        lambda r: r["assessment"].update(
            meta={"verdict": "refused"}),
        lambda r: r.update(geometry={"verdict": "refused"}),
        lambda r: r["candidate"].update(
            geometry={"ok": False}),
        lambda r: r["decision"]["execution"].update(
            meta={"outcome": "refused"}),
        lambda r: r["decision"].update(result="refused"),
        lambda r: r.update(outcome="refused"),
    ]
    for mut in muts:
        rec = _record()
        mut(rec)
        assert "VERDICT: SIGNAL" not in \
            ar.render_assessment(rec), mut
    for word in ("declined", "vetoed", "blocked",
                 "not qualified", "unqualified", "denied"):
        rec = _record()
        rec["decision"]["analytical_verdict"]["verdict"] = word
        assert "VERDICT: SIGNAL" not in \
            ar.render_assessment(rec), word
    # Ineligible / refused execution never renders placed.
    rec = _record()
    rec["decision"]["execution"]["eligible"] = False
    text = ar.render_assessment(rec)
    assert "order: placed" not in text
    assert "VERDICT: SIGNAL" not in text
    rec = _record()
    rec["decision"]["execution"]["outcome"] = \
        "declined_by_broker"
    text = ar.render_assessment(rec)
    assert "order: placed" not in text
    assert "VERDICT: SIGNAL" not in text


def test_assessment_foreign_and_generator_dissent():
    for inst in ("EURUSD", "USDJPY", "XAGUSD", "SEED",
                 "STRONG-BUY"):
        text = ar.render_assessment(_record(instrument=inst))
        assert "VERDICT: SIGNAL" not in text, inst
    rec = _record()
    rec["assessment"]["contradictory_evidence"] = (
        x for x in ["counter bias against the long"])
    assert "counter bias" in ar.render_assessment(rec)
    rec = _record()
    rec["assessment"]["contradictory_evidence"] = {
        "counter bias against the long"}
    assert "counter bias" in ar.render_assessment(rec)
    for entry in (Decimal(3700), 10 ** 400):
        rec = _record()
        rec["candidate"]["entry"] = entry
        assert "VERDICT: SIGNAL" not in \
            ar.render_assessment(rec)


def _frame():
    idx = pd.date_range("2026-12-11", periods=5, freq="1h",
                        tz="UTC")
    return pd.DataFrame(
        {"open": [3700.0] * 5, "high": [3710.0] * 5,
         "low": [3690.0] * 5, "close": [3705.0] * 5}, index=idx)


def _view(**kw):
    base = {"frames": {"M15": _frame()}, "entry": 3700,
            "stop": 3690, "targets": [3750], "direction": 1,
            "playbook": "qm_m5",
            "verdict": {"entry_clock": "M15"}, "zone": None,
            "nearby_zones": [], "fib_levels": [],
            "fib_range": None, "ote_band": None,
            "fib_info": None, "alert_id": "a"}
    base.update(kw)
    html = sv.build_signal_view_html(**base)
    return json.loads(re.search(
        r'id="signal-data"[^>]*>(.*?)</script>', html,
        re.DOTALL).group(1))


def test_signal_view_nested_dissent_and_foreign():
    payload = _view()
    assert payload["meta"]["direction"] == 1
    for verdict in (
            {"entry_clock": "M15", "verdict": "refused"},
            {"entry_clock": "M15",
             "meta": {"verdict": "refused"}},
            {"entry_clock": "M15", "execution": {
                "eligible": False, "outcome": "refused"}},
            {"entry_clock": "M15",
             "geometry": {"ok": False}}):
        payload = _view(verdict=verdict)
        assert payload["meta"]["direction"] == 0, verdict
        assert payload["meta"]["geometry_unproven"], verdict
    for inst in ("BTCUSD", "SEED", "STRONG-BUY"):
        payload = _view(instrument=inst)
        assert payload["meta"]["direction"] == 0, inst
        assert payload["meta"]["instrument"] != "SEED"


def test_formatter_flipping_price_never_labels():
    class LC:
        pass

    lc = LC()
    lc.direction = 1
    lc.fill_price = 3700.0
    lc.entry_ref = 3700.0
    lc.initial_broker_stop = 3690.0
    lc.structural_stop = 3690.0
    lc.exit_price = None
    lc.targets = (3750.0,)
    lc.stop_events = ()
    lc.partials = ()
    calls = [0]

    def fmt(v):
        calls[0] += 1
        return f"{v:,.1f}" if calls[0] < 3 else "9,999.9"

    specs = sm.trade_label_specs(lc, fmt=fmt)
    assert specs and all("9,999" not in s["text"]
                         for s in specs)
    assert any("STOP 3,690.0" in s["text"] for s in specs)
    specs = sm.trade_label_specs(lc, fmt=lambda v: "3,700.0")
    assert any("T1 3,750.0" in s["text"] for s in specs)
    specs = sm.trade_label_specs(
        lc, fmt=lambda v: f"{v:,.2f}")
    assert any("ENTRY 3,700.00" in s["text"] for s in specs)


def test_consolidated_claim_identity_and_redact():
    base = {"playbook": "qm_m5", "direction": 1,
            "entry": 3700, "stop": 3690, "tp1": 3750,
            "score": 70}
    assert cd.DeskProposal(**base).degenerate_reason() == ""
    for name in ("strong-buy", "seed", "take-it",
                 "seed " + _H):
        prop = cd.DeskProposal(**{**base, "playbook": name})
        assert prop.degenerate_reason(), name
    for text in ("seed=" + _H, "pin=" + _H, "otp=" + _H,
                 "recovery=" + _H, "passphrase=" + _H,
                 "mnemonic=" + _H):
        assert _H not in cd._label(text), text
    # Fraction hair under the floor stays under it.
    prop = cd.DeskProposal(
        **{**base, "tp1": Fraction(37149999, 10000)})
    assert prop.tp1_r() < 1.5


def _state(bias=1, atr=5.0, event=None, low=None):
    return {
        "readiness": "ready", "bias": bias,
        "regime_confidence": 0.8,
        "last_structure_event": event,
        "swings": {"confirmed_high": None,
                   "confirmed_low": (
                       {"price": low} if low else None)},
        "volatility": {"atr": atr},
        "momentum": {"velocity_atr": 0.3},
        "phase": {"range_high": 4100.0, "range_low": 3900.0},
        "freshness_s": 60.0}


def _sit():
    return {"per_tf": {
        "D1": _state(atr=20.0), "H4": _state(atr=20.0),
        "H1": _state(atr=10.0),
        "M15": _state(
            event={"kind": "bos", "direction": 1},
            low=3990.0)}}


def test_desks_nested_dissent_never_plans():
    ev = desks.evaluate_desk(
        "intraday", situation=_sit(), frames={},
        price=4000.0, spread=0.2, utc_hour=10)
    assert ev.plan is not None, ev.reason
    sit = _sit()
    sit["meta"] = {"verdict": "refused"}
    ev = desks.evaluate_desk(
        "intraday", situation=sit, frames={},
        price=4000.0, spread=0.2, utc_hour=10)
    assert ev.plan is None
    sit = _sit()
    sit["per_tf"]["M15"]["meta"] = {"readiness": "not_ready"}
    ev = desks.evaluate_desk(
        "intraday", situation=sit, frames={},
        price=4000.0, spread=0.2, utc_hour=10)
    assert ev.plan is None
    sit = _sit()
    sit["per_tf"]["D1"]["execution"] = {"eligible": False}
    ev = desks.evaluate_desk(
        "intraday", situation=sit, frames={},
        price=4000.0, spread=0.2, utc_hour=10)
    assert ev.plan is None
