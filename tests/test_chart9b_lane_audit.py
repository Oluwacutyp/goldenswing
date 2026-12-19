"""Chart round9 slice B: degenerate fail-closed audit.

New shapes after rounds 1-8 (and the web9b/jrnl9b seams that
landed beside them): rot13/reversed/atbash, unpadded base64/
base32, separator-hex, escape/entity/morse, fullwidth/circled/
Greek/Cyrillic/combining and symbol-leet spellings of TAKE/
LIVE/SIGNAL/secret riding the signal/evidence free-text seams
that only folded digit-leet; owner/chat/telegram ids without
the literal ``id``, provider/bot/JWT/session shapes; boundary
dressing at Score 100, effective-R 1.50, verdict PF 2.50 and
drawdown 15.0%; a LONG plan over incoherent geometry; a TAKE
minted by a claimed unlisted remainder / truncated intake;
truncation silently hiding desk/evidence dissent; MEASURED
over a halt or impossible stats; dressed secrets retained in
recap clean stats / desk halt badge; a formatter callback
injecting a partial and a flipping swing price. Honest shapes
stay true.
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
from goldenswing.charts.desk import _age_words, ticker_line


def _cand(i, **kw):
    row = {"bar": i, "time": f"2024-01-{i + 1:02d}T00:00:00",
           "entry": 3700 + i, "stop": 3690 + i,
           "target": 3750 + i, "atr": 5, "r": 1.0,
           "reason": "target", "hold": 1}
    row.update(kw)
    return row


_DRESSED = (
    "GNXR", "EKAT", "GZPV", "FVTANY", "LANGIS", "IREQVPG",
    "VEFLRQ", "KRAUWRI", "54:41:4b:45", "54-41-4b-45",
    r"\x54\x41\x4b\x45", r"\u0054\u0041\u004b\u0045",
    "&#84;&#65;&#75;&#69;", "&#x54;&#x41;&#x4b;&#x45;",
    "ＴＡＫＥ", "ⓉⒶⓀⒺ", "ΤΑΚΕ", "ТАКЕ",
    "T́ÁḰÉ", "T@KE", "$IGNAL", "S!GNA|",
    "T|O|K|E|N hunter2", "- .- -.- .",
    "owner 8858363750", "chat -1001234567890",
    "telegram 8858363750",
    "123456789:AAEabcdefghijklmnopqrstuvwxyz0123",
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.signaturepart",
    "hf_abcdefghijklmnopqrstuvwxyz012345",
    "pwd hunter2", "passphrase hunter2",
    "sessionid=abcdef0123456789abcdef0123456789",
    "user@example.com",
    "123e4567-e89b-12d3-a456-426614174000",
)


def test_dressed_forged_never_rides_free_text():
    for junk in _DRESSED:
        assert sm._safe_text(junk) == "", junk
        assert sv._safe_text(junk) == "", junk
        assert es._text(junk) == "", junk
        assert dw._label(junk) is None, junk
        assert sw._safe_text(junk) is None, junk
    for ok in ("neckline break displaced",
               "take the touch on retest",
               "live_band retest held", "score 70 weighed"):
        assert sm._safe_text(ok) == ok, ok
        assert sv._safe_text(ok) == ok, ok
        assert es._text(ok), ok
    assert dw._label("live_band") == "live_band"
    assert sw._safe_text("clean break above the range")


def test_boundary_dressing_score_r_pf_drawdown_age():
    assert sm.score_text(99.999) != "Score 100"
    assert sm.score_text(100.0) == "Score 100"
    assert sm.score_text(87.4) == "Score 87"
    lines = sv._analysis_for_tf(
        "M15", verdict={}, entry_clock="M15", zone=None,
        fib_info=None, fib_range=None, entry=3700, stop=3690,
        targets=[3714.999], direction=1, broker_stop=3690,
        eff_r=1.4999)
    assert not any("effective R 1.50" in line for line in lines)
    # PF 2.4999 in the TAKE verdict line is not 2.50.
    rows = [_cand(i, entry=3700 + i, stop=3690 + i,
                  target=3900 + i, r=12.4995) for i in range(5)]
    rows += [_cand(i + 5, entry=3700 + i, stop=3690 + i,
                   target=3900 + i, r=-5.0, reason="stop")
             for i in range(5)]
    model = sw.build_signal_web_model(frames={}, candidates=rows)
    assert model["verdict"] == "TAKE"
    assert "2.50R banked" not in model["verdict_line"]
    # Drawdown a hair under the halt is not the halt, and the
    # room left is not zero.
    _clean, rmodel = recap._sanitize_recap_stats({
        "drawdown_pct": 0.149999, "drawdown_limit": 0.15,
        "halted": False, "equity": 1000, "balance": 1000})
    assert rmodel["drawdown_text"] != "15.0%"
    assert not rmodel["drawdown_state"].startswith("0.0%")
    assert _age_words(89.9) != "90s ago"


def test_ticker_symbol_dressed_forged_no_price():
    for sym in ("GNXR", "EKAT", "GZPV", "VEFLRQ", "KRAUWRI",
                "XAUUSD-GNXR", "XAUUSD-EKAT"):
        line = ticker_line({"symbol": sym, "price": 3700.0,
                            "tick_state": "live",
                            "tick_age_s": 5})
        assert "3,700" not in line, (sym, line)
    line = ticker_line({"symbol": "XAUUSD", "price": 3700.0,
                        "tick_state": "live", "tick_age_s": 5})
    assert "XAUUSD 3,700.00" in line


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
    payload = json.loads(re.search(
        r'id="signal-data"[^>]*>(.*?)</script>', html,
        re.DOTALL).group(1))
    return html, payload


def test_signal_view_incoherent_geometry_no_long_plan():
    for kw in ({"entry": None},         # no entry anchor
               {"targets": [100000]},   # far-scale target
               {"targets": []}):        # no target at all
        _html, payload = _view(**kw)
        assert payload["meta"]["direction"] == 0, kw
        assert payload["meta"]["targets"] == [], kw
        assert payload["meta"]["geometry_unproven"], kw
    # Stop incoherent/missing: the valid target stays (the
    # pinned chart4b contract) but the plan is named
    # geometry-unproven, never a proven signal.
    for kw in ({"stop": 3710}, {"stop": 100},
               {"stop": None}):
        html, payload = _view(**kw)
        assert payload["meta"]["geometry_unproven"], kw
        assert "Geometry unproven" in html, kw
    _html, payload = _view()
    assert payload["meta"]["direction"] == 1
    assert payload["meta"]["targets"] == [3750.0]


def test_truncated_book_never_mints_take(monkeypatch):
    # A claimed unlisted remainder assumed all-winners.
    listed = []
    for i in range(2000):
        day = 1 + i // 24
        listed.append({
            "bar": i,
            "time": f"2020-01-{day:02d}T{i % 24:02d}:00:00"
            if day <= 31 else
            f"2020-02-{day - 31:02d}T{i % 24:02d}:00:00",
            "entry": 3700.0, "stop": 3690.0, "target": 3750.0,
            "atr": 5, "r": 1.0, "reason": "target", "hold": 1})
    page = sw.build_signal_web_page({
        "verdict": "TAKE", "symbol": "XAUUSD",
        "playbook": "qm_m5",
        "summary": {"n": 10000, "wins": 10000,
                    "total_r": 10000.0, "expectancy": 1.0,
                    "win_rate": 1.0, "profit_factor": None},
        "groups": [{"code": "target", "count": 10000,
                    "total_r": 10000.0, "candidates": listed}],
        "hub": [], "charts": {}, "r_sequence": [1.0] * 5000})
    assert ">TAKE<" not in page
    # Intake truncation: dissent past the cap is named, and the
    # truncated book earns nothing.
    monkeypatch.setattr(sw, "MAX_CANDIDATES", 12)
    rows = [_cand(i) for i in range(12)]
    rows.append(_cand(20, r=-1.0, reason="stop"))
    model = sw.build_signal_web_model(frames={}, candidates=rows)
    assert model["verdict"] != "TAKE"
    assert "truncat" in model["verdict_line"].lower()


def test_truncation_names_hidden_dissent():
    split = {f"pb{i:03d}": {"closed": 1, "expectancy": 0.5,
                            "win_rate": 1.0}
             for i in range(600)}
    split["zzz_bad"] = {"closed": 1, "expectancy": -2.0,
                        "win_rate": 0.0}
    page = dw.render_desk_web({
        "evaluated": 1000, "proposed": 601, "closed": 601,
        "expectancy": 0.49, "win_rate": 600 / 601,
        "participation_rate": 0.601, "by_playbook": split})
    assert "truncat" in page.lower() or "zzz_bad" in page
    model = {"groups": [
        {"code": "measured", "playbooks": [
            {"name": f"pb{i}", "route": "r", "detector": "d",
             "authority": "a", "notes": "MEASURED x"}
            for i in range(1000)]},
        {"code": "does_not_reproduce", "playbooks": [
            {"name": "bad_pb", "route": "r", "detector": "d",
             "authority": "a",
             "notes": "DOES NOT REPRODUCE"}]}],
        "census": [], "shared_decision_inputs": [],
        "shared_management_only": []}
    html = es.render_evidence_section(model)
    assert "bad_pb" in html
    assert "truncat" in html.lower()


def test_evidence_measured_over_halt_or_impossible():
    for notes in ("MEASURED but halted, drawdown breached",
                  "MEASURED win 100% exp -2",
                  "MEASURED win 99% n=2",
                  "MEASURED PF 99 n=3"):
        assert es._state_of({"notes": notes}) != "measured", notes
    assert es._state_of(
        {"notes": "MEASURED exp +0.5 PF 1.8 n=88"}) == "measured"


def test_recap_clean_and_desk_badge_drop_dressed_secrets():
    for reason in ("GNXR hunter2", "owner 8858363750",
                   "123456789:AAEabcdefghijklmnopqrstuvwxyz0123"):
        clean, model = recap._sanitize_recap_stats({
            "halted": True, "halt_reason": reason})
        assert "hunter2" not in str(clean), reason
        assert "8858363750" not in str(clean), reason
        assert "AAEabc" not in str(clean), reason
        assert "hunter2" not in str(model.get("halt_badge"))
    clean, _model = recap._sanitize_recap_stats({
        "month_label": "GNXR hunter2", "monthly_target": 100,
        "month_pnl": 10, "month_pct": 10})
    assert "hunter2" not in str(clean)
    assert "GNXR" not in str(clean)
    clean, _model = recap._sanitize_recap_stats({
        "halted": True, "halt_reason": "drawdown breached"})
    assert clean["halt_reason"] == "drawdown breached"


def test_callback_mutation_and_flipping_price():
    class Leg:
        price = 3750.0
        volume = 0.01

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

    def fmt(v):
        lc.partials = (Leg(),)  # inject a partial mid-format
        return f"{v:,.1f}"

    specs = sm.trade_label_specs(lc, fmt=fmt)
    assert not any("PARTIAL" in s["text"] for s in specs)

    class Point:
        def __init__(self, i):
            self.index = i
            self._n = 0

        @property
        def price(self):
            self._n += 1
            return 3700.0 if self._n < 3 else 9999.0

    class State:
        pass

    st = State()
    st.index = 10
    st.recent_swing_highs = [Point(1), Point(2)]
    st.recent_swing_lows = []
    st.last_structure_event = None
    st.active_fvgs = []
    st.active_obs = []
    swings = sm.context_study_from_state(st, entry=3700).swings
    # The label must agree with the stored prices.
    if len(swings) == 2:
        (_b1, p1, _l1), (_b2, p2, lab2) = swings
        expect = "HH" if p2 > p1 else "EH" if p2 == p1 else "LH"
        assert lab2 == expect


def test_desk_impossible_expectancy_magnitude():
    page = dw.render_desk_web({
        "evaluated": 10, "proposed": 5, "closed": 2,
        "expectancy": 1000000, "win_rate": 0.5,
        "participation_rate": 0.5,
        "by_playbook": {"qm": {"closed": 2,
                               "expectancy": 1000000,
                               "win_rate": 0.5}}})
    assert "+1000000" not in page
    assert "contradict" in page


def test_composed_forged_signal_no_take_secret():
    html, payload = _view(playbook="GNXR hunter2", stop=3710)
    assert "GNXR" not in html and "hunter2" not in html
    assert payload["meta"]["geometry_unproven"]
    model = sw.build_signal_web_model(
        frames={}, candidates=[_cand(i) for i in range(12)])
    assert model["verdict"] == "TAKE"
    page = dw.render_desk_web({
        "evaluated": 10, "proposed": 5, "closed": 5,
        "expectancy": 0.5, "win_rate": 0.6,
        "participation_rate": 0.5,
        "by_playbook": {"qm_m5": {"closed": 5,
                                  "expectancy": 0.5,
                                  "win_rate": 0.6}}})
    assert "<td>5</td>" in page and "60%" in page
