"""Chart round10 slice B: degenerate fail-closed audit.

New shapes after rounds 1-9: synonym/plural/compound/
reversed-token/small-caps/double-encoded TAKE/LIVE/SIGNAL/
secret vocabulary, compound/session/cookie/Basic/
password-is/base64 and split secret dress, a formatter
callback injecting claim words, flipping pool/zone/event
reads, Decimal/Fraction hair-boundaries, generator/set
truncation hiding dissent, duplicate rows first-wins hiding
a contradictory twin, and restore shapes the writer cannot
produce (junk study kind, secret-named params, incoherent
swing labels). Honest TAKE/analysis shapes stay true.
"""
import base64
import itertools
import json
import re
from decimal import Decimal
from fractions import Fraction

import pandas as pd
import pytest

from goldenswing.charts import desk, recap
from goldenswing.charts import evidence_surface as es
from goldenswing.charts import signal_model as sm
from goldenswing.charts import signal_view as sv
from goldenswing.charts.desk import _age_words, ticker_line

_H = "hunt" + "er2"


def _enc(text):
    return base64.b64encode(text.encode()).decode()


_DRESSED = (
    # plural / compound / synonym claim dress
    "TAKES", "takes now", "SIGNALS", "live-signal",
    "livesignal", "signal-live", "take-it", "taketrade",
    "take-trade", "guaranteed-profit", "executed-trade",
    "ENTER NOW", "BUY NOW", "SELL NOW", "GO LONG",
    "GO SHORT", "EXECUTE NOW", "entry signal",
    "confirmed signal", "verified signal", "live signal",
    # reversed-token secret dress
    "noisses " + _H, "eikooc " + _H,
    "slaitnederc " + _H, "yekipa " + _H,
    # small-caps dress
    "ᴛᴀᴋᴇ", "ʟɪᴠᴇ", "ꜱɪɢɴᴀʟ", "ᴛᴏᴋᴇɴ " + _H,
    "ꜱᴇᴄʀᴇᴛ " + _H,
    # double-encoded dress
    _enc(_enc("TAKE")), _enc(_enc("token " + _H)),
    "%2554%2541%254b%2545", _enc("%54%41%4B%45"),
    # secret dress: session/cookie/Basic/password-is/split
    "session " + _H, "session cookie " + _H,
    "cookies " + _H, "Basic " + _enc("user:pass"),
    "password is " + _H, "sessi on " + _H,
    "cook ie " + _H, "auth-token " + _H,
    "client-secret " + _H,
)


def test_round10_dressed_never_rides_free_text():
    for junk in _DRESSED:
        assert sm._safe_text(junk) == "", junk
        assert sv._safe_text(junk) == "", junk
        assert es._text(junk) == "", junk
    for ok in ("neckline break displaced",
               "take the touch on retest",
               "live_band retest held",
               "take-profit hit on retest",
               "session range held into London",
               "signals conflict across timeframes weighed",
               "score 70 weighed"):
        assert sm._safe_text(ok) == ok, ok
        assert sv._safe_text(ok) == ok, ok
        assert es._text(ok), ok


def test_ticker_symbol_round10_and_age_hair():
    for sym in ("EVIL", "XAUUSD-EVIL", "SESSION", "COOKIE",
                "BASIC", "TAKETRADE", "BUYNOW", "GO-LONG",
                "LIVESIGNAL"):
        line = ticker_line({"symbol": sym, "price": 3700.0,
                            "tick_state": "live",
                            "tick_age_s": 5})
        assert "3,700" not in line, (sym, line)
    line = ticker_line({"symbol": "XAUUSD", "price": 3700.0,
                        "tick_state": "live", "tick_age_s": 5})
    assert "XAUUSD 3,700.00" in line
    # 35999.9s is not 10.0h; Decimal/Fraction ages/prices are
    # absent data, never rounded into a live quote.
    assert _age_words(35999.9) != "10.0000h ago"
    assert not _age_words(35999.9).startswith("10")
    assert _age_words(36000) == "10.0h ago"
    assert _age_words(Decimal("89.9")) == "age unknown"
    assert _age_words(Fraction(899, 10)) == "age unknown"
    for price in (Decimal(3700), Fraction(3700)):
        line = ticker_line({"symbol": "XAUUSD", "price": price,
                            "tick_state": "live",
                            "tick_age_s": 5})
        assert "3,700" not in line


def test_decimal_fraction_hair_boundaries():
    assert sm.score_text(Fraction(999999, 10000)) != "Score 100"
    assert sm.score_text(Fraction(1000000, 10000)) == "Score 100"
    assert sm.score_text(Decimal("99.9999")) == \
        "Score unavailable"
    r = sm.effective_r(entry=3700, broker_stop=3690,
                       targets=[Fraction(37149999, 10000)],
                       direction=1)
    assert r is not None and r < 1.5
    assert sm.effective_r(entry=Decimal(3700), broker_stop=3690,
                          targets=[3715], direction=1) is None
    for eff in (Fraction(14999, 10000), Decimal("1.4999")):
        lines = sv._analysis_for_tf(
            "M15", verdict={}, entry_clock="M15", zone=None,
            fib_info=None, fib_range=None, entry=3700,
            stop=3690, targets=[3715], direction=1,
            broker_stop=3690, eff_r=eff)
        assert not any("effective R 1.50" in line
                       for line in lines)
    # Recap: a Decimal/Fraction drawdown a hair under the
    # halt is corrupt-present, never a healthy 15.0% card.
    for dd in (Decimal("0.149999"),
               Fraction(149999, 1000000)):
        clean, _model = recap._sanitize_recap_stats({
            "drawdown_pct": dd, "drawdown_limit": 0.15,
            "halted": False, "equity": 1000, "balance": 1000})
        assert clean["halted"] is True
    assert desk._pct_boundary(0.149999) != "15.0%"


def test_evidence_dissent_synonyms_and_hair_stats():
    for notes in ("MEASURED but invalidated",
                  "MEASURED no longer holds",
                  "MEASURED failed to reproduce",
                  "MEASURED not reproduced",
                  "MEASURED doesnt reproduce",
                  "MEASURED unproven",
                  "MEASURED hypothetical only",
                  "MEASURED simulated only",
                  "MEASURED but halt",
                  "MEASURED PF 1.0001 exp -0.1",
                  "MEASURED PF 0.9999 exp +0.1",
                  "MEASURED win 99.999% n=1000"):
        assert es._state_of({"notes": notes}) != "measured", notes
    assert es._state_of(
        {"notes": "MEASURED exp +0.5 PF 1.8 n=88"}) == "measured"
    assert es._state_of(
        {"notes": "MEASURED superseded by newer replay "
                  "exp +0.5"}) == "measured"


def test_recap_and_desk_badge_round10_secrets():
    for reason in ("session " + _H,
                   "Basic " + _enc("user:pass"),
                   "noisses " + _H, "slaitnederc " + _H,
                   _enc(_enc("token " + _H))):
        clean, model = recap._sanitize_recap_stats({
            "halted": True, "halt_reason": reason})
        assert _H not in str(clean), reason
        assert _enc("user:pass") not in str(clean), reason
        assert reason not in str(clean), reason
        assert _H not in str(model.get("halt_badge"))
    for label in ("TAKES", "live-signal", _enc(_enc("TAKE"))):
        clean, _model = recap._sanitize_recap_stats({
            "month_label": label, "monthly_target": 100,
            "month_pnl": 10, "month_pct": 10})
        assert clean["month_label"] == "", label
    for badge in ("session " + _H,
                  "Basic " + _enc("user:pass"), "ᴛᴀᴋᴇ"):
        model = desk._sanitize_bento_model(
            {"halt_badge": "RISK HALT ACTIVE — " + badge}, {})
        assert model["halt_badge"] == "RISK HALT ACTIVE", badge
    clean, _model = recap._sanitize_recap_stats({
        "halted": True, "halt_reason": "drawdown breached"})
    assert clean["halt_reason"] == "drawdown breached"


def test_callback_claim_and_flipping_reads():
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
    # A formatter returning claim words is not a price format:
    # labels fall back to the numeric truth.
    specs = sm.trade_label_specs(lc, fmt=lambda v: "TAKE LIVE")
    assert specs and all("TAKE" not in s["text"]
                         for s in specs)
    assert any("ENTRY 3,700.0" in s["text"] for s in specs)
    specs = sm.trade_label_specs(
        lc, fmt=lambda v: "token " + _H)
    assert all(_H not in s["text"] for s in specs)

    class Pool:
        strength = 2

        def __init__(self):
            self._n = 0

        @property
        def price(self):
            self._n += 1
            return 3800.0 if self._n < 4 else 3600.0

    class Zone:
        top, bottom, created_at = 3710.0, 3700.0, 1

        def __init__(self):
            self._n = 0

        @property
        def direction(self):
            self._n += 1
            return 1 if self._n == 1 else -1

    class Event:
        index, kind, level = 1, "bos", 3700.0

        def __init__(self):
            self._n = 0

        @property
        def direction(self):
            self._n += 1
            return 1 if self._n == 1 else -1

    class State:
        pass

    st = State()
    st.index = 10
    st.recent_swing_highs = []
    st.recent_swing_lows = []
    st.last_structure_event = Event()
    st.active_fvgs = [Zone()]
    st.active_obs = []
    st.pools_above = [Pool()]
    st.pools_below = []
    ctx = sm.context_study_from_state(st, entry=3700)
    # Stored pool sits on the side it claims; zone/event
    # direction is the single snapshot read.
    assert all(price > 3700 for price, side, _s in ctx.pools
               if side == "above")
    assert ctx.zones and ctx.zones[0].direction == 1
    assert ctx.structure_event["direction"] == 1


def test_duplicate_rows_never_hide_dissent():
    ctx = sm.ContextStudy(
        swings=((1, 3700, "HH"), (2, 3600, "HH"),
                (3, 3800, "LH")),
        zones=(sm.ZoneBand("FVG", 3710, 3700, 1, 1, 1),
               sm.ZoneBand("FVG", 3710, 3700, -1, 1, 1)),
        htf_levels=((3800, "H4", "major"),
                    (3800, "H4", "minor")))
    highs = [(p, lab) for _b, p, lab in ctx.swings
             if lab in ("H", "HH", "LH", "EH")]
    for (p1, _l1), (p2, lab2) in itertools.pairwise(highs):
        if lab2 == "HH":
            assert p2 > p1
        elif lab2 == "LH":
            assert p2 < p1
    assert ctx.zones == ()
    assert ctx.htf_levels == ()
    honest = sm.ContextStudy(
        swings=((1, 3700, "H"), (2, 3800, "HH")),
        htf_levels=((3800, "H4", "major"),
                    (3800, "H4", "major")))
    assert len(honest.swings) == 2
    assert honest.htf_levels == ((3800.0, "H4", "major"),)
    # Contradictory stop moves at one stamp: neither is the
    # current stop, on either renderer seam.
    lc = sm.LifecycleStudy(
        direction=1, entry_ref=3700, structural_stop=3690,
        targets=(3750,), fill_price=3700,
        stop_events=(sm.StopEvent(1000, 3690, "a"),
                     sm.StopEvent(1000, 3800, "b")))
    assert lc.current_broker_stop != 3800.0
    payload = sv._lifecycle_payload(lc)
    assert payload["current_broker_stop"] != 3800.0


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


def test_view_duplicate_fib_and_nearby_dissent():
    payload = _view(fib_levels=[(0.5, 3700), (0.5, 3800)])
    assert [0.5, 3700.0] not in payload["fib"]["levels"]
    assert [0.5, 3800.0] not in payload["fib"]["levels"]
    payload = _view(nearby_zones=[
        {"level": 3800, "tier": "major", "side": "resistance"},
        {"level": 3800, "tier": "minor", "side": "support"}])
    assert payload["nearby"] == []
    payload = _view(fib_levels=[(0.5, 3700)],
                    nearby_zones=[{"level": 3800,
                                   "tier": "major",
                                   "side": "resistance"}])
    assert payload["fib"]["levels"] == [[0.5, 3700.0]]
    assert payload["nearby"]


def test_generator_set_truncation_never_hides_dissent():
    clocks = sm.ChartClocks("H1", "H4", "M15")
    gen = sm.resolve_study_specs(
        (name for name in ["ema_pair"]), clocks)
    assert [s.kind for s in gen] == ["ema_pair"]
    as_set = sm.resolve_study_specs({"ema_pair", "qm"}, clocks)
    assert [s.kind for s in as_set] == ["ema_pair", "qm"]
    with pytest.raises(ValueError):
        sm.resolve_study_specs(
            ["ema_pair"] * 64 + ["undeclared_study"], clocks)
    # W1 availability is not lost in a junk-flooded set, and a
    # generator of clocks is read (bounded), not dropped.
    avail = {"W1"} | {f"JUNK{i}" for i in range(200)}
    resolved = sm.chart_clocks_for(playbook="qm_d1",
                                   available=avail)
    assert resolved.context_tf == "W1"
    assert not resolved.context_hold
    resolved = sm.chart_clocks_for(
        playbook="qm_d1", available=(tf for tf in ["W1"]))
    assert resolved.context_tf == "W1"
    # Evidence: generator groups and set shared inputs render;
    # truncation past the cap is named, never silent.
    html = es.render_evidence_section({
        "groups": (g for g in [{
            "code": "measured",
            "playbooks": [{"name": "alpha_pb", "route": "r",
                           "detector": "d", "authority": "a",
                           "notes": "MEASURED exp +0.5"}]}]),
        "shared_decision_inputs": {"alpha_input"}})
    assert "alpha_pb" in html and "alpha_input" in html
    groups = [{"code": "measured",
               "playbooks": [{"name": f"pb{i}", "route": "r",
                              "detector": "d",
                              "authority": "a",
                              "notes": "MEASURED x"}]}
              for i in range(1001)]
    groups.append({"code": "does_not_reproduce",
                   "playbooks": [{"name": "bad_pb",
                                  "route": "r",
                                  "detector": "d",
                                  "authority": "a",
                                  "notes": "DOES NOT "
                                           "REPRODUCE"}]})
    html = es.render_evidence_section({"groups": groups})
    assert "bad_pb" in html or "truncat" in html.lower()
    html = es.render_evidence_section({
        "shared_decision_inputs": [f"input{i}"
                                   for i in range(201)]})
    assert "truncat" in html.lower()


def test_restore_shapes_writer_cannot_produce():
    spec = sm.StudySpec(
        kind="live-signal token " + _H, pane="price",
        params={"period": 20, "session": _H, "cookie": _H,
                "tokens": _H, "auth-token": _H,
                "nested": {"session": _H, "period": 5}})
    assert spec.kind == ""
    assert _H not in json.dumps(spec.params)
    assert spec.params["period"] == 20
    honest = sm.study_spec("ema_pair", params={"period": 20})
    assert honest.kind == "ema_pair"
    assert honest.params == {"period": 20}
