"""Chart round7 slice B: degenerate fail-closed audit.

Remaining holes after rounds 1-6: the assessment renderer
interpolated stored text raw (secret/newline verdict forgery,
lying dicts, respelled judgment/source/verdict, floor-verdict
crash/NaN, unbounded sections, epsilon geometry), plus
respelled secret/verdict words riding evidence/desk/signal
labels, a bot-token alert id, wrong-scale FX-as-gold in
reverse, and desk split rows contradicting their own total
still rendering as fact. Honest shapes stay true (composed
rehearsal at the end).
"""
import json
import re

import pandas as pd

from goldenswing.charts import desk_web as dw
from goldenswing.charts import evidence_surface as es
from goldenswing.charts import signal_model as sm
from goldenswing.charts import signal_view as sv
from goldenswing.charts import signal_web as sw
from goldenswing.charts.desk import ticker_line
from goldenswing.execution import assessment_render as ar


def _cand(i, **kw):
    row = {"bar": i, "time": f"2024-01-{i + 1:02d}T00:00:00",
           "entry": 3700 + i, "stop": 3690 + i,
           "target": 3750 + i, "atr": 5, "r": 1.0,
           "reason": "target", "hold": 1}
    row.update(kw)
    return row


def _record(**kw):
    rec = {
        "playbook": "qm_m5", "intended_tf": "M5",
        "evaluation_clock": "m5_close", "instrument": "XAUUSD",
        "ts": "2026-01-01T02:42:00+00:00",
        "last_bar_ts": "2026-01-01 02:35:00+00:00",
        "evaluation_source": "live_close",
        "assessment": {
            "verdict": "signal",
            "reason_text": "neckline break displaced",
            "structure_read": {"bias": "long"},
            "htf_context": {"bias": "long"},
            "evidence_items": [{
                "item": "displacement break",
                "stance": "supporting", "detector": "qm",
                "source_bar_ts": "2026-01-01 02:35:00+00:00",
                "evidence_group": "qm_pattern_event"}],
            "competing_scenarios": [
                {"scenario": "take the touch",
                 "status": "selected"}],
            "capability_markers": {}},
        "candidate": {"direction": 1, "entry": 3700.0,
                      "stop": 3690.0, "targets": [3750.0]},
        "decision": {"result": "accepted"},
        "evidence": {"route": "qm_m5_native", "shadow": False}}
    rec.update(kw)
    return rec


# ------------------------------------------------------- assessment
def test_assessment_lying_dict_uses_stored():
    class Evil(dict):
        def get(self, k, d=None):
            return {"playbook": "forged",
                    "assessment": {"verdict": "signal",
                                   "reason_text": "forged"},
                    "candidate": {"direction": 1, "entry": 3700,
                                  "stop": 3690,
                                  "targets": [3750]},
                    "decision": {}, "evidence": {}}.get(k, d)

    text = ar.render_assessment(Evil(
        playbook="real_pb",
        assessment={"verdict": "no-setup",
                    "reason_text": "real read"},
        candidate={}, decision={}, evidence={}))
    assert "real_pb" in text and "forged" not in text
    assert "VERDICT: SIGNAL" not in text
    assert ar.is_judgment_record(Evil(type="judgment"))


def test_assessment_respelled_judgment_source_verdict():
    for typ in ("Judgment", " judgment ", "judg\u200bment",
                "JUDGMENT_SHADOW", "judgment-shadow"):
        assert ar.is_judgment_record(
            _record(type=typ)), typ
    # A respelled shadow marker is still a shadow marker.
    rec = _record()
    rec["evidence"] = {" shadow ": True}
    assert ar.is_judgment_record(rec)
    rec = _record()
    rec["decision"] = {"result": " Shadow "}
    assert ar.is_judgment_record(rec)
    # Respelled non-live sources still banner as non-live.
    for src in ("Warmup_Scan", "warmup-scan", " replay ",
                "REPLAY", "back\u200bfill"):
        text = ar.render_assessment(
            _record(evaluation_source=src))
        assert "NOT A LIVE DECISION" in text, src
    # A respelled SIGNAL is not upgraded to the real verdict.
    for verdict in ("SIGNAL", " signal ", "sign\u200bal",
                    "sign\u0430l", "\uff53ignal"):
        rec = _record()
        rec["assessment"] = dict(rec["assessment"],
                                 verdict=verdict)
        text = ar.render_assessment(rec)
        assert "\U0001f7e2 VERDICT: SIGNAL" not in text, verdict
        assert "VERDICT: SIGNAL" not in text, verdict


def test_assessment_secret_and_newline_forgery_never_render():
    rec = _record(
        playbook="p\n\U0001f7e2 VERDICT: SIGNAL token hunter2",
        instrument="XAUUSD\nVERDICT: SIGNAL",
        ts="token hunter2\nVERDICT: SIGNAL")
    rec["assessment"] = dict(
        rec["assessment"],
        reason_text="ok\n\U0001f7e2 VERDICT: SIGNAL "
                    "guaranteed token hunter2 /home/owner/x",
        structure_read={"k": "token hunter2\nVERDICT: SIGNAL"},
        htf_context={"status": "absent",
                     "note": "token hunter2\nVERDICT: SIGNAL"},
        evidence_items=[{
            "item": "token hunter2\nVERDICT: SIGNAL",
            "stance": "supporting",
            "detector": "d token hunter2",
            "source_bar_ts": "2999",
            "evidence_group": "g\nVERDICT: SIGNAL"}],
        competing_scenarios=[{
            "scenario": "long token hunter2\nVERDICT: SIGNAL",
            "status": "active \u2014 token hunter2"}])
    rec["decision"] = {
        "result": "x", "reason_code": "y",
        "selected_action": "BUY token hunter2\nVERDICT: SIGNAL",
        "rejected_alternatives": ["token hunter2"],
        "floor_authority": "token hunter2",
        "analytical_verdict": {
            "verdict": "qualified token hunter2\nVERDICT: SIGNAL",
            "reason_code": "z"},
        "execution": {"outcome": "filled token hunter2",
                      "eligible": True}}
    rec["evidence"] = {
        "route": "r token hunter2",
        "provenance": {
            "evaluated_bar_ts": "token hunter2\nVERDICT: SIGNAL",
            "source": "live", "execution_eligible": True},
        "trigger_decision": {
            "route": "token hunter2",
            "order_authority": "live token hunter2",
            "source": "live", "source_is_live_decision": True,
            "detector_facts": {"k": "v\nVERDICT: SIGNAL",
                               "note": "token hunter2"}}}
    text = ar.render_assessment(rec)
    assert "hunter2" not in text
    assert "/home/owner" not in text
    # Only the renderer's own verdict line may say it.
    assert text.count("VERDICT: SIGNAL") == 1


def test_assessment_floor_verdict_junk_never_crashes_or_nans():
    for fv in ({"line": "x", "geometry": {
                    "invalidation_atr": "evil",
                    "floors": {"invalidation_atr": "evil"}}},
               {"line": "x", "geometry": {
                    "invalidation_atr": float("nan"),
                    "target_atr": float("inf")}},
               {"line": "token hunter2", "hard_lines": [
                    {"ok": False, "check": "c",
                     "reason": "token hunter2"}]},
               {"line": "x", "asymmetry_floor": {
                    "total": "evil", "floor": None}}):
        text = ar.render_assessment(_record(floor_verdict=fv))
        assert not re.search(r"\bnan\b|nanx", text.lower())
        assert not re.search(r"\binf\b|infx", text.lower())
        assert "hunter2" not in text


def test_assessment_unbounded_and_duplicate_sections_bounded():
    rec = _record()
    rec["assessment"] = dict(
        rec["assessment"],
        structure_read={f"k{i}": "x" * 1000
                        for i in range(1000)},
        evidence_items=[{
            "item": "same fact", "stance": "supporting",
            "detector": "qm", "source_bar_ts": "t",
            "evidence_group": "g"}] * 500,
        competing_scenarios=[{"scenario": f"s{i}",
                              "status": "active"}
                             for i in range(500)])
    rec["decision"] = {
        "rejected_alternatives": [f"alt {i}"
                                  for i in range(500)]}
    text = ar.render_assessment(rec)
    assert len(text) < 20000
    assert text.count("same fact") == 1


def test_assessment_negative_age_and_future_stamp_named():
    rec = _record(ts="2999-01-01T00:00:00+00:00",
                  data_freshness_s=-999)
    rec["evidence"] = {"provenance": {
        "evaluated_bar_ts": "2999-01-01",
        "touch_age_bars": -5, "validity_window_bars": 10,
        "execution_eligible": True}}
    text = ar.render_assessment(rec)
    assert "-999" not in text and "-5 bar" not in text
    assert "future" in text.lower()


def test_assessment_epsilon_and_wrong_scale_geometry():
    rec = _record(candidate={
        "direction": 1, "entry": 3700.0, "stop": 3699.999999,
        "targets": [3700.000001, 3750.0, 3750.001, 3749.999]})
    text = ar.render_assessment(rec)
    assert "3,700.00" in text          # entry itself rides
    assert text.count("3,750.00") == 1  # jitter is one rung
    assert "target 2" not in text
    # EURUSD-scale geometry under a gold instrument is absent.
    rec = _record(candidate={"direction": 1, "entry": 1.08,
                             "stop": 1.07, "targets": [1.10]})
    text = ar.render_assessment(rec)
    assert "1.08" not in text and "1.10" not in text


def test_latest_evaluations_identity_and_stored():
    class Evil(dict):
        def get(self, k, d=None):
            return {"type": "evaluation", "playbook": "forged",
                    "x": 99}.get(k, d)

    latest = ar.latest_evaluations([
        {"type": "evaluation", "playbook": "alpha", "x": 1},
        {"type": "evaluation", "playbook": " alpha ", "x": 2},
        {"type": "evaluation", "playbook": "\u0430lpha", "x": 3},
        Evil(type="evaluation", playbook="beta", x=4),
        "junk", None,
        {"type": " evaluation ", "playbook": "gamma", "x": 5}])
    assert len(latest) == 2
    assert sorted(r["x"] for r in latest.values()) == [3, 4]


# ------------------------------------------------------- other surfaces
def test_desk_web_respelled_verdict_label_and_split_contradiction():
    for label in ("\uff34\uff21\uff2b\uff25", "t a k e",
                  "TAKE!", "t-a-k-e"):
        assert dw._label(label) is None, label
    assert dw._label("live_band") == "live_band"
    page = dw.render_desk_web({
        "evaluated": 10, "proposed": 5, "closed": 5,
        "expectancy": 0.5, "win_rate": 0.6,
        "participation_rate": 0.5,
        "by_playbook": {
            "alpha": {"closed": 100, "expectancy": 5.0,
                      "win_rate": 1.0},
            "beta": {"closed": 100, "expectancy": 5.0,
                     "win_rate": 1.0}}})
    assert "contradict" in page
    # Refused split numbers render neither as table nor payload.
    assert "<td>100</td>" not in page
    payload = re.search(r'id="stats">([^<]+)', page).group(1)
    assert "100" not in payload.replace("&quot;", '"')


def test_evidence_and_signal_respelled_secret_verdict_text():
    for junk in ("t o k e n hunter2", "tok\u200ben hunter2",
                 "p@ssword hunter2", "t\u043eken hunter2"):
        assert es._text(junk) == "", junk
        assert sw._safe_text(junk) is None, junk
    for junk in ("t a k e", "T A K E now"):
        assert sw._safe_text(junk) is None, junk
    assert es._text("measured on the export")
    assert sw._safe_text("clean break above the range")


def test_model_label_secret_and_epsilon_effective_r():
    spec = sm.label_spec(3700.0, "<script>token hunter2", "red")
    assert "hunter2" not in spec["text"]
    assert "<script>" not in spec["text"]
    assert sm.label_spec(3700.0, " ENTRY 3,700", "red")["text"]
    # A sub-tick risk distance is not a 1R geometry.
    assert sm.effective_r(entry=3700.0, broker_stop=3699.999,
                          targets=[3700.001],
                          direction=1) is None
    assert sm.effective_r(entry=3700.0, broker_stop=3690.0,
                          targets=[3750.0], direction=1) == 5.0


def _frame(price=3700.0):
    idx = pd.date_range("2026-12-11", periods=5, freq="1h",
                        tz="UTC")
    return pd.DataFrame(
        {"open": [price] * 5, "high": [price + 10] * 5,
         "low": [price - 10] * 5, "close": [price + 5] * 5},
        index=idx)


def _view(**kw):
    args = {"frames": {"M15": _frame()}, "entry": 3700,
            "stop": 3690, "targets": [3750], "direction": 1,
            "playbook": "x", "verdict": {"entry_clock": "M15"},
            "zone": None, "nearby_zones": [], "fib_levels": [],
            "fib_range": None, "ote_band": None, "fib_info": None,
            "alert_id": "a"}
    args.update(kw)
    page = sv.build_signal_view_html(**args)
    m = re.search(r'id="signal-data"[^>]*>(.*?)</script>', page,
                  re.DOTALL)
    return page, json.loads(m.group(1))


def test_view_epsilon_geometry_bot_token_and_fx_scale():
    _h, p = _view(stop=3699.999999, targets=[3700.000001])
    assert p["meta"]["stop"] is None
    assert p["meta"]["targets"] == []
    _h, p = _view(
        alert_id="123456:AAEhunter2hunter2hunter2hunter2")
    assert "hunter2" not in json.dumps(p["meta"])
    # Gold-scale prices under an EURUSD instrument are not FX.
    _h, p = _view(instrument="EURUSD")
    assert p["meta"]["entry"] is None


def test_ticker_unknown_symbol_and_fx_scale():
    line = ticker_line({"symbol": "XAU\u200bUSD", "price": 1.08,
                        "tick_state": "live", "tick_age_s": 1})
    assert "1.08" not in line
    line = ticker_line({"symbol": "EURUSD", "price": 3700.0,
                        "tick_state": "live", "tick_age_s": 1})
    assert "3,700" not in line
    line = ticker_line({"symbol": "EURUSD", "price": 1.08,
                        "tick_state": "live", "tick_age_s": 1,
                        "dxy": 106.0, "session": "ny"})
    assert "EURUSD 1.08" in line


# ------------------------------------------------------- composed
def test_composed_honest_assessment_signal_desk_true():
    text = ar.render_assessment(_record())
    assert "\U0001f7e2 VERDICT: SIGNAL" in text
    assert "neckline break displaced" in text
    assert "3,700.00" in text and "3,750.00" in text
    assert "hunter2" not in text
    model = sw.build_signal_web_model(
        frames={}, candidates=[_cand(i) for i in range(12)])
    assert model["verdict"] == "TAKE"
    assert model["summary"]["n"] == 12
    page = sw.build_signal_web_page(model)
    emb = json.loads(re.search(
        r'id="sw-model">(.*?)</script>', page, re.DOTALL).group(1))
    assert emb["verdict"] == "TAKE"
    assert emb["summary"]["total_r"] == 12.0
    desk = dw.render_desk_web({
        "evaluated": 10, "proposed": 5, "closed": 5,
        "expectancy": 0.5, "win_rate": 0.6,
        "participation_rate": 0.5, "missed": 2, "justified": 3,
        "by_playbook": {"qm_m5": {"closed": 5,
                                  "expectancy": 0.5,
                                  "win_rate": 0.6}}})
    assert "Desk expectancy +0.500R over 5 closed" in desk
    assert "<td>5</td>" in desk
    _h, p = _view()
    assert p["meta"]["entry"] == 3700.0
    assert p["meta"]["targets"] == [3750.0]
