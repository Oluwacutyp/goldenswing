"""Chart round8 slice B: degenerate fail-closed audit.

New shapes after rounds 1-7: leet/encoded/dotted TAKE/LIVE/
SIGNAL and leet secret/provider/owner-id text riding the
free-text seams that only folded plain spellings, boundary
dressing at 1.00R / PF 1.00 / score 1, a ticker symbol that
IS the forged word (or its leet), a green SIGNAL over
incoherent candidate geometry, one aliased desk split row
counted as many playbooks, an unreachable win rate inside
the old tolerance, and recap clean stats retaining unknown
secret/owner keys whole. Honest shapes stay true.
"""
import json
import re

import pandas as pd

from goldenswing.charts import desk_web as dw
from goldenswing.charts import evidence_surface as es
from goldenswing.charts import recap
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


_FORGED = (
    "T4K3", "L1V3", "S1GNAL", "V3RD1CT", "T.A.K.E", "l.i.v.e",
    "VEFLRQ==", "54414b45", "%54%41%4B%45",
    "t0k3n hunter2", "p455w0rd hunter2", "s3cr3t hunter2",
    "api-k3y hunter2", "sk-live-hunter2", "xoxb-123-abc",
    "ghp_hunter2hunter2", "owner_id 8858363750",
    "mirror 8858363750", "chat_id -1001234567890")


def test_leet_encoded_forged_text_never_rides_free_text():
    for junk in _FORGED:
        assert sm._safe_text(junk) == "", junk
        assert sv._safe_text(junk) == "", junk
        assert es._text(junk) == "", junk
        assert ar._clean_text(junk) == "not recorded", junk
        assert dw._label(junk) is None, junk
        assert sw._safe_text(junk) is None, junk
    # Honest analysis words still ride every seam.
    for ok in ("neckline break displaced",
               "take the touch on retest",
               "live_band retest held", "score 70 weighed"):
        assert sm._safe_text(ok) == ok, ok
        assert sv._safe_text(ok) == ok, ok
        assert es._text(ok), ok
        assert ar._clean_text(ok) == ok, ok
    assert dw._label("live_band") == "live_band"
    assert sw._safe_text("clean break above the range")


def test_boundary_dressing_never_rounds_across_one():
    assert sw._fmt_pf(0.9999) != "1.00"
    assert sw._fmt_pf(1.4999) != "1.50"
    assert sw._fmt_pf(1.0) == "1.00"
    assert sw._fmt_r(0.9999) != "+1.00R"
    assert sw._fmt_r(-0.9999) != "-1.00R"
    assert sw._fmt_r(1.4999) != "+1.50R"
    assert sw._fmt_r(1.0) == "+1.00R"
    assert dw._fmt_exp(0.9999) != "+1.000R"
    assert dw._fmt_exp(0.4999) != "+0.500R"
    assert dw._fmt_exp(1.0) == "+1.000R"
    assert sm.score_text(0.9999) != "Score 1"
    assert sm.score_text(-0.0001) != "Score -0"
    assert sm.score_text(87.4) == "Score 87"
    assert ar._fmt_num(0.9999) != "1.0000"
    assert ar._fmt_num(70.0) == "70"


def test_ticker_symbol_is_not_the_forged_word():
    for sym in ("TAKE", "L1V3", "T4K3", "T0KEN", "P455W0RD",
                "XAUUSD-T4K3", "XAUUSD-L1VE", "SIGNAL"):
        line = ticker_line({"symbol": sym, "price": 3700.0,
                            "tick_state": "live",
                            "tick_age_s": 5})
        assert "3,700" not in line, (sym, line)
    line = ticker_line({"symbol": "XAUUSD", "price": 3700.0,
                        "tick_state": "live", "tick_age_s": 5})
    assert "XAUUSD 3,700.00" in line


def test_assessment_incoherent_geometry_is_not_signal():
    for cand in (
            {"direction": 1, "entry": 3700.0, "stop": 3710.0,
             "targets": [3750.0]},          # stop wrong side
            {"direction": 1, "entry": 3700.0, "stop": 3690.0,
             "targets": [3650.0]},          # target wrong side
            {"direction": 1, "entry": 3700.0, "stop": 3699.999,
             "targets": [3750.0]},          # epsilon risk
            {"direction": -1, "entry": 3700.0, "stop": 3690.0,
             "targets": [3650.0]},          # short stop below
            {"direction": 1, "entry": 3700.0, "stop": 3690.0,
             "targets": []},                # no target at all
    ):
        text = ar.render_assessment(_record(candidate=cand))
        assert "VERDICT: SIGNAL" not in text, cand
        assert "geometry" in text.lower(), cand
    # The honest coherent plan still renders its signal.
    text = ar.render_assessment(_record())
    assert "\U0001f7e2 VERDICT: SIGNAL" in text
    assert "3,750.00" in text


def test_desk_aliased_split_and_unreachable_win_rate():
    row = {"closed": 5, "expectancy": 0.5, "win_rate": 0.6}
    page = dw.render_desk_web({
        "evaluated": 100, "proposed": 50, "closed": 25,
        "expectancy": 0.5, "win_rate": 0.6,
        "participation_rate": 0.5,
        "by_playbook": {f"pb{i}": row for i in range(5)}})
    # One aliased row object is one playbook, never five.
    assert page.count("<td>5</td>") <= 1
    # 99.99% of 100 closes is not an integer win count.
    page = dw.render_desk_web({
        "evaluated": 200, "proposed": 150, "closed": 100,
        "expectancy": 0.5, "win_rate": 0.9999,
        "participation_rate": 0.75,
        "by_playbook": {"qm": {"closed": 100,
                               "expectancy": 0.5,
                               "win_rate": 0.9999}}})
    assert "99.99%" not in page
    assert "contradict" in page
    # Honest split still renders.
    page = dw.render_desk_web({
        "evaluated": 10, "proposed": 5, "closed": 5,
        "expectancy": 0.5, "win_rate": 0.6,
        "participation_rate": 0.5,
        "by_playbook": {"qm_m5": {"closed": 5,
                                  "expectancy": 0.5,
                                  "win_rate": 0.6}}})
    assert "<td>5</td>" in page and "60%" in page


def test_recap_clean_drops_unknown_secret_owner_keys():
    clean, model = recap._sanitize_recap_stats({
        "day": "2026-01-01", "pnl": 10.0, "trades": 2,
        "wins": 1, "losses": 1, "win_rate": 50.0,
        "owner_id": "8858363750", "mirror_chat": "-100123",
        "token": "hunter2", "t0k3n": "hunter2",
        "note": "T4K3 L1V3"})
    assert set(clean) <= set(recap._RECAP_KEYS)
    assert "hunter2" not in str(clean)
    assert "8858363750" not in str(clean)
    assert "hunter2" not in str(model)
    # A flood of junk keys is bounded work, not retained state.
    clean, _m = recap._sanitize_recap_stats(
        {f"junk{i}": i for i in range(5000)})
    assert set(clean) <= set(recap._RECAP_KEYS)


def test_composed_forged_signal_no_take_live_secret():
    rec = _record()
    rec["assessment"] = dict(
        rec["assessment"],
        reason_text="T4K3 L1V3 t0k3n hunter2")
    rec["candidate"] = {"direction": 1, "entry": 3700.0,
                        "stop": 3710.0, "targets": [3650.0]}
    text = ar.render_assessment(rec)
    assert "VERDICT: SIGNAL" not in text
    assert "hunter2" not in text and "T4K3" not in text
    model = sw.build_signal_web_model(
        frames={}, candidates=[_cand(0)] * 12)
    assert model["verdict"] != "TAKE"
    assert model["summary"]["n"] == 1
    page = dw.render_desk_web({
        "evaluated": 10, "proposed": 5, "closed": 5,
        "expectancy": 0.9999, "win_rate": 0.6,
        "participation_rate": 0.5,
        "by_playbook": {"T4K3": {"closed": 5,
                                 "expectancy": 0.9999,
                                 "win_rate": 0.6}}})
    assert "T4K3" not in page and "+1.000R" not in page
    # Honest composed shapes stay true.
    assert "VERDICT: SIGNAL" in ar.render_assessment(_record())
    model = sw.build_signal_web_model(
        frames={}, candidates=[_cand(i) for i in range(12)])
    assert model["verdict"] == "TAKE"
    idx = pd.date_range("2026-12-11", periods=5, freq="1h",
                        tz="UTC")
    frame = pd.DataFrame(
        {"open": [3700.0] * 5, "high": [3710.0] * 5,
         "low": [3690.0] * 5, "close": [3705.0] * 5}, index=idx)
    html = sv.build_signal_view_html(
        frames={"M15": frame}, entry=3700, stop=3690,
        targets=[3750], direction=1, playbook="T4K3 t0k3n hunter2",
        verdict={"entry_clock": "M15"}, zone=None,
        nearby_zones=[], fib_levels=[], fib_range=None,
        ote_band=None, fib_info=None, alert_id="a")
    assert "hunter2" not in html and "T4K3" not in html
    payload = json.loads(re.search(
        r'id="signal-data"[^>]*>(.*?)</script>', html,
        re.DOTALL).group(1))
    assert payload["meta"]["entry"] == 3700.0
