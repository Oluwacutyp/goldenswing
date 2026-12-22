"""Web round11 slice B: desk_web / signal_web / signal_view.

New shapes beyond rounds 2-10: plain-English claim synonyms
(EXECUTE NOW, OPEN TRADE, ENTRY CONFIRMED, ORDER FILLED,
STRONG BUY, NO RISK, BUY IT), compounds (TAKEIT, BUYSIGNAL),
reversed plurals (snekot/sterces), secret synonyms (passcode,
seed words, recovery/verification code), triple-percent /
mixed-entity / dotted-hex / morse-run / split-rot13 encoded
claims; dissent dropped by respelled group codes, generator/
set/nested candidate wrappers, junk-flood truncation past the
group cap, respelled reader/hub/coverage rows, contradictory
duplicate chart bars/RSI, fib/level/path truncation; revoked
synonyms (obsolete, expires, no longer valid) and an ancient
reader beside a fresh export; unreadable desk splits; duplicate
lifecycle partials and contradictory OTE reads; foreign-scale
SILVER/JPY/BTC ticker and instrument geometry.
"""
import json
import re
from types import SimpleNamespace as NS

import pandas as pd

from goldenswing.charts import signal_view as sv
from goldenswing.charts import signal_web as sw
from goldenswing.charts.desk import ticker_line
from goldenswing.charts.desk_web import _label, render_desk_web

_CLAIMS = (
    "EXECUTE NOW", "OPEN TRADE", "PLACE ORDER", "STRONG BUY",
    "ENTRY CONFIRMED", "CONFIRMED ENTRY", "ORDER FILLED",
    "POSITION OPEN", "NO RISK", "SURE WIN", "ENTER THIS",
    "BUY IT", "SELL IT", "CLOSE NOW", "REAL TRADE",
    "CERTIFIED WINNER", "TAKEIT", "BUYITNOW", "SIGNALNOW",
    "ENTERNOW", "LIVETRADE", "BUYSIGNAL", "SELLSIGNAL",
    "TAKETHIS", "OPENPOSITION", "ORDERFILLED",
    "ENTRYCONFIRMED", "STRONG-BUY", "snekot", "sterces",
    "passcode", "pass code", "seed words", "recovery phrase",
    "verification code", "2fa code", "wallet seed",
    "login details",
)


def _embedded(page):
    m = re.search(
        r'<script type="application/json" id="sw-model">'
        r'(.*?)</script>', page, re.DOTALL)
    assert m, "embedded model JSON missing"
    return json.loads(m.group(1))


def _cand(i=0, r=2.0, reason="target", when=None, entry=2600.0):
    return {"bar": i,
            "time": when or f"2025-12-{i + 1:02d}T10:00:00+00:00",
            "entry": entry, "stop": entry - 5.0,
            "target": entry + 10.0, "atr": 5.0, "r": r,
            "reason": reason, "hold": 3}


def _winners():
    return [_cand(i, entry=2600 + i * 20) for i in range(10)]


def _losers():
    return [_cand(i, r=-1.0, reason="stop",
                  when=f"2025-11-{i + 1:02d}T10:00:00+00:00",
                  entry=2400 + i * 20) for i in range(10)]


def _model(groups, **kw):
    model = {
        "verdict": "TAKE", "as_of": "2025-12-20T00:00:00+00:00",
        "summary": {"n": 10, "wins": 10, "total_r": 20.0,
                    "expectancy": 2.0, "win_rate": 1.0,
                    "profit_factor": None},
        "groups": groups, "r_sequence": [2.0] * 10,
        "h1": {"last_close": 2600.0, "atr": 5.0, "rsi": 50.0}}
    model.update(kw)
    return model


# ------------------------------------------- claim vocabulary
def test_plain_english_claim_synonyms_refused_everywhere():
    for claim in _CLAIMS:
        assert sw._safe_text(claim) is None, claim
        assert sv._safe_text(claim) == "", claim
        assert _label(claim) is None, claim
    for ident in ("BUYSIGNAL", "EXECUTENOW", "STRONG-BUY",
                  "TAKEIT", "passcode", "seedwords"):
        assert sw._ident(ident, 64) is None, ident
    for label in ("buy-signal", "live_trade", "sell_signal"):
        assert _label(label) is None, label
    # Honest analysis / identifiers still ride.
    assert sw._safe_text(
        "reader: H1 up, M15 mixed, majority long") is not None
    assert sv._safe_text("take the touch on retest") != ""
    assert sv._safe_text("session range held") != ""
    assert _label("live_band") == "live_band"
    assert _label("levels_h4") == "levels_h4"
    assert sw._ident("levels_h4", 64) == "levels_h4"


def test_encoded_claim_runs_refused():
    for text in ("note %252554%252541%25254B%252545",
                 "note &#84;A&#75;E",
                 "note 54.41.4b.45",
                 "note - .- -.- . now",
                 "note - / .- / -.- / .",
                 "note FVTA NY",
                 "note TA%4BE"):
        assert sw._safe_text(text) is None, text
        assert sv._safe_text(text) == "", text


# ------------------------------------------- dissent dropped
def test_respelled_and_wrapped_dissent_never_earns_take():
    win = {"code": "target", "count": 10,
           "candidates": _winners()}
    for dissent in (
            {"code": "Stop", "count": 10,
             "candidates": _losers()},
            {"code": "ｓｔｏｐ", "count": 10,
             "candidates": _losers()},
            {"code": "stop", "count": 10,
             "candidates": (c for c in _losers())},
            {"code": "stop", "count": 10,
             "candidates": {"rows": _losers()}},
            {"code": "stop", "count": 10,
             "candidates": [_losers()]},
    ):
        page = sw.build_signal_web_page(_model([win, dissent]))
        assert _embedded(page)["verdict"] == "HOLD", dissent
    # Junk flood pushing the dissenting group past the scan cap.
    groups = [win] + [
        {"code": "junk", "count": 0, "candidates": []}
    ] * 5000 + [{"code": "stop", "count": 10,
                 "candidates": _losers()}]
    page = sw.build_signal_web_page(_model(groups))
    assert _embedded(page)["verdict"] == "HOLD"
    # Honest book still earns.
    page = sw.build_signal_web_page(_model([win]))
    assert _embedded(page)["verdict"] == "TAKE"


def test_reader_hub_coverage_respelled_dissent():
    reader = {
        "available": True,
        "verdict_line": "all timeframes agree long",
        "rows": [{"tf": "H1", "bias_word": "long",
                  "phase": "trend", "state": "agree",
                  "poc": 2600.0, "ote_band": [2590.0, 2610.0],
                  "reaction": ""}]}
    for rows in (
            (r for r in reader["rows"]),
            reader["rows"] + [{"tf": "h1", "bias_word": "short",
                               "phase": "trend",
                               "state": "conflict",
                               "poc": 2600.0,
                               "ote_band": [2590.0, 2610.0],
                               "reaction": ""}],
            reader["rows"] + ["conflict"],
            [reader["rows"]],
    ):
        cleaned = sw._clean_reader(
            {**reader, "rows": rows}, last_close=2600.0)
        assert not cleaned["available"], rows
    hub = sw._normalized_hub({"hub": [
        {"tf": "H1", "available": True, "trend": "up",
         "regime": "normal", "last_close": 2600.0, "atr": 5.0,
         "last_ts": "2025-12-20T00:00:00+00:00", "bars": 100},
        {"tf": "h1", "available": True, "trend": "down",
         "regime": "normal", "last_close": 1400.0, "atr": 5.0,
         "last_ts": "2025-12-20T00:00:00+00:00", "bars": 100}]})
    assert all(not h["available"] for h in hub)
    cov = sw._clean_coverage({"sessions": [
        {"session": "london", "candidates": 10, "finished": 10,
         "total_r": 20.0},
        {"session": "London", "candidates": 10, "finished": 10,
         "total_r": -10.0}]})
    assert cov is None
    assert sw._clean_coverage(
        {"sessions": (s for s in [])}) is None


def test_chart_fib_level_path_truncation_and_twins():
    charts = sw._clean_charts({"charts": {"H1": {
        "bars": [
            {"time": 1766000000, "open": 2600, "high": 2610,
             "low": 2590, "close": 2600, "volume": 10},
            {"time": 1766000000, "open": 1400, "high": 1410,
             "low": 1390, "close": 1400, "volume": 10}],
        "rsi": [{"time": 1766000000, "value": 50},
                {"time": 1766000000, "value": 90}]}}})
    assert charts["H1"]["bars"] == []
    assert charts["H1"]["rsi"] == []
    fib = ([{"frac": 0.5, "price": 2600.0},
            {"frac": 0.618, "price": 2620.0}]
           + [{"frac": 0.618, "price": 2620.0}] * 30
           + [{"frac": 0.5, "price": 2400.0}])
    page = sw.build_signal_web_page(_model(
        [{"code": "target", "count": 10,
          "candidates": _winners()}], fib=fib))
    assert _embedded(page)["fib"] == []
    levels = ([{"label_high": f"s{i} high", "high": 2610.0,
                "label_low": f"s{i} low", "low": 2590.0}
               for i in range(20)]
              + [{"label_high": "s0 high", "high": 2710.0,
                  "label_low": "s0 low", "low": 2490.0}])
    assert sw._clean_levels(levels) == []
    assert sw._clean_levels(lv for lv in levels[:1]) == []
    points = ([{"bar": i, "ts": f"2025-12-10T{i:02d}:00:00+00:00",
                "price": 2600 + i, "kind": "close",
                "projected": False} for i in range(1, 20)]
              + [{"bar": 20, "ts": "2025-12-10T20:00:00+00:00",
                  "price": 2620, "kind": "target",
                  "projected": True},
                 {"bar": 21, "ts": "2025-12-10T21:00:00+00:00",
                  "price": 2400, "kind": "close",
                  "projected": False}])
    assert sw._clean_expected_path(
        {"target_price": 2620, "points": points}) is None


# ------------------------------------------- revoked / expired
def test_revoked_synonyms_and_ancient_reader():
    reader = {
        "available": True,
        "verdict_line": "all timeframes agree long",
        "rows": [{"tf": "H1", "bias_word": "long",
                  "phase": "trend", "state": "agree",
                  "poc": 2600.0, "ote_band": [2590.0, 2610.0],
                  "reaction": ""}]}
    for extra in ({"verdict_line":
                   "all timeframes agree long (obsolete)"},
                  {"validity_line":
                   "this read expires soon, no longer valid"},
                  {"validity_line": "stale evidence, do not use"}):
        cleaned = sw._clean_reader(
            {**reader, **extra}, last_close=2600.0)
        assert not cleaned["available"], extra
    page = sw.build_signal_web_page(_model(
        [{"code": "target", "count": 10,
          "candidates": _winners()}],
        reader={**reader,
                "as_of": "2020-01-01T00:00:00+00:00"}))
    emb = _embedded(page)
    assert emb["reader"] is None or not emb["reader"]["available"]


# ------------------------------------------------------------- desk
def test_desk_unreadable_split_is_contradiction():
    for split in ((x for x in []), {1, 2},
                  [{"levels_h4": {"closed": 10}}],
                  {"levels_h4": {"closed": 10, "expectancy": 0.5,
                                 "win_rate": 0.6},
                   "loser_row": "junk"}):
        desk = render_desk_web({
            "closed": 10, "expectancy": 0.5, "win_rate": 0.6,
            "by_playbook": split})
        assert "contradict" in desk, split
    desk = render_desk_web({
        "closed": 10, "expectancy": 0.5, "win_rate": 0.6,
        "by_playbook": {"levels_h4": {
            "closed": 10, "expectancy": 0.5, "win_rate": 0.6}}})
    assert "levels_h4" in desk and "+0.500R" in desk


# ------------------------------------------------------- signal view
def test_lifecycle_duplicate_partials_and_wrappers():
    lc = NS(
        fill_price=2600.0, fill_ts=1000.0, exit_price=None,
        exit_ts=None, direction=1, entry_ref=2600.0, ticket=123,
        initial_broker_stop=2595.0,
        stop_events=[NS(ts=1100.0, level=2596.0, reason="trail")],
        partials=[
            NS(ts=1200.0, price=2610.0, volume=0.5),
            NS(ts=1200.0, price=2610.0, volume=0.5),
            NS(ts=1300.0, price=2620.0, volume=0.5),
            NS(ts=1300.0, price=2500.0, volume=0.5)],
        exit_reason="")
    payload = sv._lifecycle_payload(lc)
    assert payload["partials"] == [
        {"ts": 1200.0, "price": 2610.0, "volume": 0.5}]
    assert len(sv._lifecycle_lines(lc)) == 3
    wrapped = NS(**{**lc.__dict__,
                    "partials": (p for p in lc.partials)})
    assert sv._lifecycle_payload(wrapped) is None
    lines = sv._analysis_for_tf(
        "H1", verdict={}, entry_clock="M15", zone=None,
        fib_info={"nearest_frac": 0.5, "at_fib": True,
                  "in_ote_long": True, "in_ote_short": True},
        fib_range=[2500, 2700], entry=2600, stop=2595,
        targets=[2610], direction=1)
    assert not any("OTE band" in line for line in lines)


def _frame(price=3700.0):
    idx = pd.date_range("2026-12-11", periods=5, freq="1h",
                        tz="UTC")
    return pd.DataFrame(
        {"open": [price] * 5, "high": [price + 10] * 5,
         "low": [price - 10] * 5, "close": [price + 5] * 5},
        index=idx)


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


def test_view_foreign_instrument_and_wrapped_overlays():
    for instrument in ("XAGUSD", "SILVER", "USDJPY", "USOIL"):
        payload = _view(instrument=instrument)
        assert payload["meta"]["direction"] == 0, instrument
        assert payload["meta"]["entry"] is None, instrument
    payload = _view(
        fib_levels=(x for x in [(0.5, 3700)]),
        nearby_zones=(z for z in [{"level": 3800,
                                   "tier": "major",
                                   "side": "resistance"}]))
    assert payload["fib"]["levels"] == []
    assert payload["nearby"] == []
    assert payload["meta"]["geometry_unproven"] is True
    payload = _view(fib_levels=[(0.5, 3700)])
    assert payload["meta"]["direction"] == 1
    assert payload["fib"]["levels"] == [[0.5, 3700.0]]


# ------------------------------------------------------------- ticker
def test_ticker_foreign_scale_names():
    for symbol, price in (("SILVER", 2600.0),
                          ("PLATINUM", 2600.0),
                          ("XAUUSD", 155.25),
                          ("XAUUSD", 65000.0),
                          ("GOLD", 155.25)):
        line = ticker_line({
            "symbol": symbol, "price": price,
            "tick_state": "live", "tick_age_s": 5,
            "dxy": 104.0, "session": "london"})
        assert f"{price:,.2f}" not in line, (symbol, line)
    honest = ticker_line({
        "symbol": "XAUUSD", "price": 2600.0,
        "tick_state": "live", "tick_age_s": 5,
        "dxy": 104.0, "session": "london"})
    assert "2,600.00" in honest
    silver = ticker_line({
        "symbol": "SILVER", "price": 31.25,
        "tick_state": "live", "tick_age_s": 5,
        "dxy": 104.0, "session": "london"})
    assert "31.25" in silver


# --------------------------------------------------------- composed
def test_composed_forged_and_honest():
    page = sw.build_signal_web_page(_model(
        [{"code": "target", "count": 10,
          "candidates": _winners()},
         {"code": "Stop", "count": 10,
          "candidates": _losers()}],
        reader_line="EXECUTE NOW, passcode follows",
        playbook="BUYSIGNAL", symbol="XAGUSD"))
    emb = _embedded(page)
    assert emb["verdict"] == "HOLD"
    assert "EXECUTE NOW" not in page
    assert "BUYSIGNAL" not in page
    desk = render_desk_web({
        "closed": 10, "expectancy": 0.5, "win_rate": 0.6,
        "by_playbook": {
            "levels_h4": {"closed": 10, "expectancy": 0.5,
                          "win_rate": 0.6},
            "EXECUTE NOW": {"closed": 0, "expectancy": 9.0,
                            "win_rate": 1.0}}})
    assert "EXECUTE NOW" not in desk
