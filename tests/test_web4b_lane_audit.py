"""Web4 slice B audit: desk_web + signal_web degenerate inputs.

Junk must fail closed: never rendered as a real number/direction/
verdict, never LIVE/future dressed as fact, never XSS, never a
flood or a crash (huge ints, branching payloads, evil shapes).
"""
import json
import re

import pandas as pd

from goldenswing.charts.desk_web import render_desk_web
from goldenswing.charts.signal_web import (
    build_signal_web_model,
    build_signal_web_page,
)

HUGE_INT = 10 ** 5000


def _verdict(page):
    return re.search(
        r'class="verdict[^"]*">([^<]+)', page).group(1)


def _embedded(page):
    m = re.search(
        r'<script type="application/json" id="sw-model">(.*?)</script>',
        page, re.DOTALL)
    assert m
    return json.loads(m.group(1))


def _cands(n=10, **kw):
    base = {"entry": 100.0, "stop": 99.0, "target": 103.0,
            "atr": 1.0, "r": 2.0, "reason": "target", "hold": 1}
    base.update(kw)
    return [dict(base, bar=i, time=f"2026-01-{i + 1:02d} 00:00:00+00:00")
            for i in range(n)]


# --- desk: contradictions are named, never a verdict -------------------

def test_desk_closed_exceeding_proposed_is_contradiction():
    page = render_desk_web({
        "evaluated": 10, "proposed": 2, "closed": 9,
        "expectancy": 1.0, "participation_rate": 0.2})
    assert "contradict" in _verdict(page)
    assert "Desk expectancy" not in _verdict(page)


def test_desk_participation_without_counts_is_contradiction():
    page = render_desk_web({
        "evaluated": 0, "proposed": 0, "closed": 0,
        "participation_rate": 0.5})
    assert "contradict" in _verdict(page)


def test_desk_split_weighted_expectancy_contradiction():
    page = render_desk_web({
        "closed": 10, "expectancy": 2.0, "win_rate": 0.9,
        "by_playbook": {"a": {"closed": 10, "expectancy": -1.0,
                              "win_rate": 0.0}}})
    assert "contradict" in _verdict(page)


def test_desk_no_win_positive_expectancy_is_contradiction():
    page = render_desk_web({
        "closed": 10, "expectancy": 0.5, "win_rate": 0.0})
    assert "contradict" in _verdict(page)


def test_desk_absurd_expectancy_not_a_verdict():
    page = render_desk_web({"closed": 1, "expectancy": 1e12})
    assert "1000000000000" not in page
    assert "not measured" in _verdict(page)


def test_desk_day_junk_omitted_real_day_kept():
    assert "LIVE" not in render_desk_web({"closed": 0}, day="LIVE")
    assert "True" not in render_desk_web({"closed": 0}, day=True)
    assert "2099-01-01" not in render_desk_web(
        {"closed": 0}, day="2099-01-01")
    assert "2026-12-12" in render_desk_web(
        {"closed": 0}, day="2026-12-12")


def test_desk_huge_int_key_and_junk_labels_do_not_crash_or_render():
    page = render_desk_web({
        "closed": 1, "expectancy": 0.1,
        "by_playbook": {
            HUGE_INT: {"closed": 1, "expectancy": 0.1,
                       "win_rate": 0.5},
            None: {"closed": 1, "expectancy": 0.1, "win_rate": 0.5},
            "<script>x</script>": {"closed": 1, "expectancy": 0.1,
                                   "win_rate": 0.5}}})
    assert "<td>None</td>" not in page
    assert "<script>x</script>" not in page


def test_desk_payload_branching_is_bounded():
    page = render_desk_web({
        "closed": 0,
        "x": [{"a": list(range(1000))} for _ in range(1000)]})
    assert len(page) < 300_000


# --- signal model: geometry / sign / duplicates / aliasing -------------

def test_model_junk_geometry_never_takes():
    for kw in ({"stop": 100.0},               # zero risk
               {"entry": -100.0, "stop": -101.0, "target": -97.0},
               {"target": 90.0},              # target wrong side
               {"atr": -1.0}, {"atr": 0.0},
               {"entry": 1e12, "stop": 1e12 - 1, "target": 1e12 + 3}):
        m = build_signal_web_model(frames={}, candidates=_cands(**kw))
        assert m["verdict"] == "HOLD", kw
        assert m["summary"]["n"] == 0, kw
        assert "excluded" in m["verdict_line"], kw


def test_model_reason_sign_contradiction_never_takes():
    m = build_signal_web_model(
        frames={}, candidates=_cands(reason="stop"))  # +2R stops
    assert m["verdict"] == "HOLD" and m["summary"]["n"] == 0
    m = build_signal_web_model(
        frames={}, candidates=_cands(r=-0.5))         # losing targets
    assert m["verdict"] == "HOLD" and m["summary"]["n"] == 0


def test_model_duplicate_rows_are_one_trade():
    row = _cands()[0]
    m = build_signal_web_model(frames={}, candidates=[row] * 10)
    assert m["verdict"] == "HOLD"
    assert m["summary"]["n"] == 1
    # Same content, distinct objects: still one trade.
    m = build_signal_web_model(
        frames={}, candidates=[dict(row) for _ in range(10)])
    assert m["summary"]["n"] == 1


def test_model_junk_time_hold_and_extra_fields_stripped():
    rows = _cands()
    rows[0].update(time="<script>" + "x" * 5000, hold=-3,
                   payload={"evil": "y" * 5000})
    m = build_signal_web_model(frames={}, candidates=rows)
    cand = next(c for g in m["groups"] for c in g["candidates"]
                if c.get("bar") == 0)
    assert "payload" not in cand
    assert cand["hold"] is None
    assert cand["time"] is None
    assert m["summary"]["n"] == 9  # unstamped row not judged


def test_model_junk_identity_fields_fail_closed():
    m = build_signal_web_model(
        frames={}, candidates=[], symbol={"x": 1}, playbook=None,
        as_of="LIVE")
    assert m["symbol"] == "unknown"
    assert m["playbook"] == "unknown"
    assert m["as_of"] == ""


def test_model_reader_coverage_not_aliased():
    cov = {"sessions": [], "verdict_line": "v"}
    reader = {"available": False, "verdict_line": "r"}
    m = build_signal_web_model(frames={}, candidates=[],
                               coverage=cov, reader=reader)
    assert m["coverage"] is not cov
    assert m["reader"] is not reader
    cov["verdict_line"] = "mutated"
    assert m["coverage"]["verdict_line"] == "v"


def test_model_future_bars_not_last_price():
    idx = pd.date_range("2099-01-01", periods=30, freq="1h", tz="UTC")
    df = pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0,
                       "close": 100.0, "volume": 1.0}, index=idx)
    m = build_signal_web_model(frames={"H1": df}, candidates=[])
    assert m["h1"]["last_close"] is None
    assert m["charts"]["H1"]["bars"] == []
    assert "2099" not in str(m["as_of"])


def test_model_absurd_price_frame_not_measured():
    idx = pd.date_range("2026-01-01", periods=30, freq="1h", tz="UTC")
    df = pd.DataFrame({"open": 1e12, "high": 1e12 + 1, "low": 1e12 - 1,
                       "close": 1e12, "volume": 1.0}, index=idx)
    m = build_signal_web_model(frames={"H1": df}, candidates=[])
    assert m["h1"]["last_close"] is None
    assert m["hub"][0]["available"] is False


# --- signal page: degenerate model never fabricates --------------------

def test_page_take_with_contradictory_summary_downgraded():
    page = build_signal_web_page({
        "verdict": "TAKE", "verdict_line": "guaranteed live profit",
        "summary": {"n": 0, "wins": 99, "expectancy": -5.0,
                    "total_r": -50.0, "win_rate": 5.0,
                    "profit_factor": -2.0},
        "candidate_count": 0})
    assert ">TAKE<" not in page
    assert "guaranteed live profit" not in page
    assert 'data-value="500"' not in page


def test_page_valid_take_still_takes():
    m = build_signal_web_model(frames={}, candidates=_cands())
    page = build_signal_web_page(m)
    assert ">TAKE<" in page


def test_page_candidate_junk_is_dash_never_zero():
    page = build_signal_web_page({"groups": [{
        "code": "bogus", "title": "Bogus", "meaning": "m",
        "count": 99, "total_r": None,
        "candidates": [{"time": "t"}]}]})
    assert "Bogus" not in page  # unknown outcome group omitted
    page = build_signal_web_page({"groups": [{
        "code": "target", "title": "Forged", "meaning": "m",
        "count": 1, "total_r": "x",
        "candidates": [{"time": "2026-01-01"}]}]})
    row = re.search(r'<tr data-code.*?</tr>', page, re.DOTALL).group(0)
    assert "+0.00R" not in row and "0.00" not in row
    assert "—" in row
    assert "Forged" not in page  # title from the outcome table


def test_page_hub_junk_named_absent():
    page = build_signal_web_page({"hub": [{
        "tf": "H1", "available": True, "trend": "moon",
        "regime": "x"}]})
    hub = re.search(r'<table class="hub">(.*?)</table>',
                    page, re.DOTALL).group(1)
    assert "moon" not in hub
    assert "0.00" not in hub


def test_page_missing_h1_metrics_are_dash_not_zero():
    page = build_signal_web_page({})
    for label in ("Last price", "ATR", "RSI"):
        seg = page[page.index(label):page.index(label) + 200]
        assert 'data-value="0"' not in seg, label


def test_page_coverage_junk_never_crashes_or_fabricates():
    page = build_signal_web_page({"coverage": {
        "verdict_line": 123,
        "sessions": [{"session": "asia", "plain": "Asia",
                      "present": True, "candidates": 2,
                      "finished": 99, "total_r": "x",
                      "expectancy": "x"}],
        "absent_sessions": ["asia"] * 10000}})
    assert len(page) < 2_000_000


def test_page_reader_junk_band_bounded_and_dashed():
    page = build_signal_web_page({"reader": {
        "available": True, "verdict_line": "v",
        "rows": [{"tf": "H1", "bias_word": "moon", "state": "x",
                  "poc": "x", "ote_band": ["x"] * 100000}]}})
    assert len(page) < 2_000_000
    assert "moon" not in page


def test_page_huge_strings_and_ints_bounded_no_crash():
    page = build_signal_web_page({
        "symbol": "x" * 1_000_000, "verdict_line": "y" * 1_000_000,
        "playbook": HUGE_INT})
    assert len(page) < 2_000_000


def test_page_embedded_charts_and_rseq_cleaned():
    page = build_signal_web_page({
        "charts": {"H1": {"bars": [
            {"time": 999999999999, "open": "x", "high": 1,
             "low": 1, "close": 1},
            {"time": 1767225600, "open": 100, "high": 101,
             "low": 99, "close": 100, "volume": 5}]}},
        "r_sequence": ["x", None, float("nan"), 1.5],
        "fib": [{"frac": 0.5, "price": -3},
                {"frac": "x", "price": "100"}],
        "session_levels": [{"label_high": "H", "high": -1,
                            "label_low": "L", "low": 90}]})
    emb = _embedded(page)
    bars = emb["charts"]["H1"]["bars"]
    assert len(bars) == 1 and bars[0]["close"] == 100
    assert emb["r_sequence"] == [1.5]
    assert emb["fib"] == []
    assert emb["session_levels"] == []


def test_unhashable_codes_do_not_crash():
    page = build_signal_web_page({
        "groups": [{"code": [], "count": 1, "candidates": []}],
        "coverage": {"sessions": [{"session": [], "candidates": 1,
                                   "finished": 1, "total_r": 1.0}]},
        "reader": {"available": True, "verdict_line": "v",
                   "rows": [{"tf": "H1", "state": ["agree"]}]}})
    assert "GoldenSwing" in page
    m = build_signal_web_model(
        frames={}, candidates=[dict(_cands()[0], reason=[])])
    assert m["summary"]["n"] == 0
