"""Web round7 slice B: desk_web / signal_web audit.

New shapes beyond rounds 2-6: a contradictory twin of one trade
(target and stop spellings of the same geometry) first-wins
earning TAKE; separator-shaped opaque secrets (JWT / hyphenated
keys) and respelled secret words riding free text and desk
labels; forged TAKE/live/executed words in reader/fib/phase
free text; a +05:00 stamp labelled UTC; hub/chart/reader data
dated after the export stamp; H1 hub/chart prices contradicting
the H1 ticker; session coverage forged against the candidate
clock; desk splits closing more than proposed with the closed
count unknown, and two complete splits disagreeing; epsilon
expectancy dressed +0.000R green and 199/200 dressed 100%;
a huge free-text string scanned whole before its cap; a lying
day-string subclass crashing the desk page; an expected path
whose projection is not its target endpoint.
"""
import html
import json
import re
import time
from datetime import date, timedelta

from goldenswing.charts import signal_web as sw
from goldenswing.charts.desk_web import render_desk_web

JWT = ("eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
       ".eyJzdWIiOiIxMjM0NTY3ODkwIn0"
       ".dozjgNryP4J3jVmNHl0w5N_XgL0n3AAAA")
UUID_KEY = "550e8400-e29b-41d4-a716-446655440000"


def _embedded(page):
    m = re.search(
        r'<script type="application/json" id="sw-model">'
        r'(.*?)</script>', page, re.DOTALL)
    assert m, "embedded model JSON missing"
    return json.loads(m.group(1))


def _cand(i=0, r=2.0, reason="target",
          when="2025-12-10T10:00:00+00:00", entry=2600.0):
    return {"bar": i, "time": when, "entry": entry,
            "stop": entry - 5.0, "target": entry + 10.0,
            "atr": 5.0, "r": r, "reason": reason, "hold": 3}


# ------------------------------------------------- contradictory twins
def test_contradictory_twin_poisons_both_spellings():
    # Ten distinct winners, each with a stop-out twin of the
    # same geometry/time: first-wins counted ten targets and
    # earned TAKE on trades that also stopped out.
    rows = []
    for i in range(10):
        when = f"2025-12-{i + 1:02d}T10:00:00+00:00"
        rows.append(_cand(i, 2.0, "target", when, 2600 + i * 20))
        rows.append(_cand(i, -1.0, "stop", when, 2600 + i * 20))
    model = sw.build_signal_web_model(frames={}, candidates=rows)
    assert model["summary"]["n"] == 0
    assert model["verdict"] == "HOLD"
    # Order must not decide the outcome either.
    model2 = sw.build_signal_web_model(
        frames={}, candidates=list(reversed(rows)))
    assert model2["summary"]["n"] == 0
    # And across page groups.
    page = sw.build_signal_web_page({
        "verdict": "TAKE", "as_of": "2025-12-20T00:00:00+00:00",
        "summary": {"n": 1, "wins": 1, "total_r": 2.0,
                    "expectancy": 2.0, "win_rate": 1.0,
                    "profit_factor": None},
        "groups": [
            {"code": "target", "count": 1, "candidates": [_cand()]},
            {"code": "stop", "count": 1,
             "candidates": [_cand(r=-1.0, reason="stop")]}],
        "r_sequence": [2.0]})
    emb = _embedded(page)
    assert emb["verdict"] == "HOLD"
    assert not emb["summary"]["n"]


def test_exact_duplicate_still_one_trade():
    rows = [_cand(i, 2.0, "target",
                  f"2025-12-{i + 1:02d}T10:00:00+00:00",
                  2600 + i * 20) for i in range(10)]
    model = sw.build_signal_web_model(
        frames={}, candidates=rows + [dict(rows[0])])
    assert model["summary"]["n"] == 10
    assert model["verdict"] == "TAKE"


# ------------------------------------------------------- secret shapes
def test_separator_shaped_secrets_never_ride():
    page = sw.build_signal_web_page({
        "reader_line": f"note {JWT}",
        "fib_note": f"from swing {UUID_KEY}",
        "h1": {"last_close": 2600.0},
        "session_levels": [{
            "label_high": JWT, "high": 2610.0,
            "label_low": UUID_KEY, "low": 2590.0}]})
    assert JWT not in page and UUID_KEY not in page
    desk = render_desk_web({
        # Coherent split arithmetic (chart7b): playbook rows
        # sum to closed=6; the risk split is a shown subset.
        "closed": 6, "expectancy": 0.5, "win_rate": 1.0,
        "by_playbook": {JWT: {"closed": 3, "expectancy": 0.5,
                              "win_rate": 1.0},
                        "levels_h4_breakout_retest_continuation": {
                            "closed": 3, "expectancy": 0.5,
                            "win_rate": 1.0}},
        "by_risk_class": {UUID_KEY: {"closed": 3,
                                     "expectancy": 0.5,
                                     "win_rate": 1.0}}})
    assert JWT not in desk and UUID_KEY not in desk
    # An honest long playbook identifier still renders.
    assert "levels_h4_breakout_retest_continuation" in desk


def test_respelled_secret_words_never_ride():
    page = sw.build_signal_web_page({
        "reader_line": "t\u043eken abc12345",
        "fib_note": "pass_word abc12345",
        "reader": {"available": True,
                   "verdict_line": "pwd abc12345", "rows": []},
        "h1": {"last_close": 2600.0},
        "session_levels": [{
            "label_high": "auth abc12345", "high": 2610.0,
            "label_low": "api.key abc12345", "low": 2590.0}]})
    for leak in ("abc12345", "pass_word", "api.key"):
        assert leak not in page


# --------------------------------------------------- forged status text
def test_forged_take_live_words_in_free_text_refused():
    page = sw.build_signal_web_page({
        "verdict": "HOLD",
        "reader_line": "TAKE executed live owner approved",
        "fib_note": "TAKE GOLDEN guaranteed live",
        "reader": {"available": True,
                   "verdict_line": "TAKE now, executed live",
                   "rows": [{"tf": "H1", "bias_word": "long",
                             "phase": "TAKE LIVE",
                             "state": "agree", "poc": 2600.0,
                             "ote_band": [2590.0, 2610.0],
                             "reaction": "executed owner"}]}})
    assert "TAKE now" not in page
    assert "guaranteed live" not in page
    assert "TAKE executed" not in page
    assert "TAKE LIVE" not in page
    assert "executed owner" not in page
    # Honest reader vocabulary still renders.
    ok = sw.build_signal_web_page({
        "reader": {"available": True,
                   "verdict_line": "Timeframes back the long: "
                                   "1 agree (H1).",
                   "rows": [{"tf": "H1", "bias_word": "long",
                             "phase": "trend", "state": "agree",
                             "poc": 2600.0,
                             "ote_band": [2590.0, 2610.0],
                             "reaction": "displacement strong, "
                                         "acceptance absent"}]}})
    assert "Timeframes back the long" in ok
    assert "trend" in ok and "displacement strong" in ok


def test_desk_label_cannot_forge_a_verdict():
    desk = render_desk_web({
        "closed": 3, "expectancy": 0.5, "win_rate": 1.0,
        # Coherent split arithmetic (chart7b): readable rows
        # sum to the desk closed count, else splits refuse.
        "by_playbook": {
            "LIVE TAKE guaranteed": {"closed": 1,
                                     "expectancy": 0.5,
                                     "win_rate": 1.0},
            "live_band": {"closed": 1, "expectancy": 0.5,
                          "win_rate": 1.0},
            "owner_method": {"closed": 1, "expectancy": 0.5,
                             "win_rate": 1.0}}})
    assert "LIVE TAKE" not in desk
    # Honest identifier-shaped playbook names still render.
    assert "live_band" in desk and "owner_method" in desk


# ------------------------------------------------------------- timezone
def test_offset_stamp_is_normalized_to_utc():
    page = sw.build_signal_web_page({
        "as_of": "2025-12-10T15:00:00+05:00", "verdict": "HOLD",
        "summary": {"n": 1, "wins": 1, "total_r": 2.0,
                    "expectancy": 2.0, "win_rate": 1.0,
                    "profit_factor": None},
        "groups": [{"code": "target", "count": 1, "candidates": [
            _cand(when="2025-12-10T15:00:00+05:00")]}],
        "r_sequence": [2.0]})
    assert "+05:00" not in page
    assert "2025-12-10T10:00:00+00:00" in page


# ------------------------------------------------------ as_of coherence
def test_data_after_export_stamp_is_not_drawn():
    late = "2025-12-16T10:00:00+00:00"
    late_epoch = 1765879200  # 2025-12-16T10:00:00Z
    page = sw.build_signal_web_page({
        "as_of": "2025-12-01T10:00:00+00:00",
        "h1": {"last_close": 2600.0, "atr": 5.0},
        "hub": [{"tf": "H1", "available": True, "trend": "up",
                 "regime": "normal", "last_close": 2600.0,
                 "atr": 5.0, "last_ts": late, "bars": 10}],
        "charts": {"H1": {"bars": [{
            "time": late_epoch, "open": 2590.0, "high": 2610.0,
            "low": 2580.0, "close": 2600.0, "volume": 1.0}],
            "rsi": []}},
        "reader": {"available": True, "verdict_line": "ok read",
                   "rows": [], "as_of": late},
        "expected_path": {
            "target_price": 2700.0, "target_label": "prior high",
            "points": [{"price": 2600.0, "ts": late,
                        "kind": "close", "projected": False},
                       {"price": 2700.0,
                        "ts": "2025-12-16T13:00:00+00:00",
                        "kind": "target", "projected": True}]}})
    emb = _embedded(page)
    assert emb["hub"][0]["available"] is False
    assert emb["charts"]["H1"]["bars"] == []
    assert not emb["reader"] or \
        emb["reader"].get("available") is not True
    assert emb["expected_path"] is None
    # The honest projected target after the stamp still rides.
    ok = sw.build_signal_web_page({
        "as_of": "2025-12-01T10:00:00+00:00",
        "h1": {"last_close": 2600.0},
        "expected_path": {
            "target_price": 2700.0, "target_label": "prior high",
            "points": [
                {"price": 2600.0, "ts": "2025-12-01T10:00:00+00:00",
                 "kind": "close", "projected": False},
                {"price": 2700.0, "ts": "2025-12-01T13:00:00+00:00",
                 "kind": "target", "projected": True}]}})
    assert _embedded(ok)["expected_path"] is not None


def test_h1_hub_and_chart_must_agree_with_ticker():
    page = sw.build_signal_web_page({
        "as_of": "2025-12-10T10:00:00+00:00",
        "h1": {"last_close": 2600.0, "atr": 5.0, "rsi": 50.0},
        "hub": [{"tf": "H1", "available": True, "trend": "up",
                 "regime": "normal", "last_close": 5000.0,
                 "atr": 5.0,
                 "last_ts": "2025-12-10T10:00:00+00:00",
                 "bars": 10}],
        "charts": {"H1": {"bars": [{
            "time": 1765360800, "open": 4990.0, "high": 5010.0,
            "low": 4980.0, "close": 5000.0, "volume": 1.0}],
            "rsi": []}}})
    emb = _embedded(page)
    assert emb["hub"][0]["available"] is False
    assert emb["charts"]["H1"]["bars"] == []
    assert "5,000.00" not in page


def test_expected_path_projection_must_be_the_target():
    base = {"as_of": "2025-12-01T10:00:00+00:00",
            "h1": {"last_close": 2600.0}}
    for points in (
            # A projected close is a fabricated bar.
            [{"price": 2600.0, "ts": "2025-12-01T10:00:00+00:00",
              "kind": "close", "projected": True},
             {"price": 2700.0, "ts": "2025-12-01T13:00:00+00:00",
              "kind": "target", "projected": True}],
            # A non-projected target claims it already printed.
            [{"price": 2600.0, "ts": "2025-12-01T10:00:00+00:00",
              "kind": "close", "projected": False},
             {"price": 2700.0, "ts": "2025-12-01T13:00:00+00:00",
              "kind": "target", "projected": False}]):
        page = sw.build_signal_web_page({
            **base, "expected_path": {
                "target_price": 2700.0,
                "target_label": "prior high", "points": points}})
        assert _embedded(page)["expected_path"] is None


# ------------------------------------------------------ coverage clock
def test_coverage_session_must_match_candidate_clock():
    cands = [_cand(i, 2.0, "target",
                   f"2025-12-10T10:{i:02d}:00+00:00",
                   2600 + i * 20) for i in range(10)]
    coverage = {"sessions": [{"session": "asia", "candidates": 10,
                              "finished": 10, "total_r": 20.0}]}
    page = sw.build_signal_web_page({
        "verdict": "TAKE", "as_of": "2025-12-10T12:00:00+00:00",
        "summary": {"n": 10, "wins": 10, "total_r": 20.0,
                    "expectancy": 2.0, "win_rate": 1.0,
                    "profit_factor": None},
        "groups": [{"code": "target", "count": 10,
                    "candidates": cands}],
        "r_sequence": [2.0] * 10, "coverage": coverage})
    emb = _embedded(page)
    assert not emb["coverage"] or all(
        s["candidates"] == 0 for s in emb["coverage"]["sessions"]
        if s["session"] == "asia")
    assert "none in London" not in page
    # The model likewise derives, never adopts, a forged session.
    model = sw.build_signal_web_model(
        frames={}, candidates=cands, coverage=coverage)
    asia = [s for s in model["coverage"]["sessions"]
            if s["session"] == "asia"]
    assert asia and asia[0]["candidates"] == 0
    assert model["coverage"]["candidates"] == 10


# ------------------------------------------------------- desk coherence
def test_desk_split_cannot_close_more_than_proposed():
    desk = render_desk_web({
        "evaluated": 10, "proposed": 2,
        "by_playbook": {"alpha": {"closed": 9, "expectancy": 1.0,
                                  "win_rate": 1.0}}})
    assert "contradict" in desk


def test_desk_complete_splits_must_agree():
    desk = render_desk_web({
        "closed": 10,
        "by_risk_class": {"a": {"closed": 10, "expectancy": 1.0,
                                "win_rate": 1.0}},
        "by_playbook": {"b": {"closed": 10, "expectancy": -1.0,
                              "win_rate": 0.0}}})
    assert "contradict" in desk


# ---------------------------------------------------- rounding honesty
def test_epsilon_and_near_perfect_rates_not_dressed():
    desk = render_desk_web({
        "closed": 3, "expectancy": 0.0004, "win_rate": 1.0})
    assert "+0.000R" not in desk
    assert 'class="verdict up"' not in desk
    desk = render_desk_web({
        "evaluated": 200, "proposed": 199,
        "participation_rate": 199 / 200, "closed": 200,
        "expectancy": -0.5, "win_rate": 199 / 200,
        "by_playbook": {"alpha": {"closed": 200,
                                  "expectancy": -0.5,
                                  "win_rate": 199 / 200}}})
    assert "99.5%" in desk
    assert ">100%<" not in desk
    # Distinct instants (battery65): the old month/day cycle
    # repeated every 84 rows, and web10b rightly reads a
    # same-instant same-shape shifted ladder as one setup
    # respelled — 199 honest trades sit on 199 days.
    rows = [_cand(i, 0.1, "target",
                  (date(2025, 1, 1) + timedelta(days=i)).isoformat()
                  + "T10:00:00+00:00", 2600 + i * 3)
            for i in range(199)]
    rows.append(_cand(999, -1.0, "stop",
                      "2025-12-20T10:00:00+00:00", 3400.0))
    model = sw.build_signal_web_model(frames={}, candidates=rows)
    assert model["summary"]["n"] == 200
    assert "100% winners" not in model["verdict_line"]
    assert "99.5% winners" in model["verdict_line"]


# ---------------------------------------------------------- boundedness
def test_huge_free_text_is_capped_before_scanning():
    big = "word " * 12_000_000
    t0 = time.monotonic()
    assert sw._safe_text(big, 512) is not None
    assert time.monotonic() - t0 < 1.0


def test_lying_day_string_cannot_crash_desk():
    class EvilDay(str):
        def strip(self):
            raise RuntimeError("boom")

    desk = render_desk_web({}, day=EvilDay("2025-12-10"))
    assert "2025-12-10" in desk
    desk = render_desk_web({}, day=" 2025-12-10 " + "x" * 100000)
    assert "GoldenSwing Desk" in desk


# ------------------------------------------------------------- composed
def test_composed_hostile_page_no_fake_take_no_leak():
    rows, cands = [], []
    for i in range(10):
        when = f"2025-12-{i + 1:02d}T15:00:00+05:00"
        cands.append(_cand(i, 2.0, "target", when, 2600 + i * 20))
        rows.append(_cand(i, -1.0, "stop", when, 2600 + i * 20))
    page = sw.build_signal_web_page({
        "symbol": "XAUUSD", "playbook": "levels_h4",
        "verdict": "TAKE", "as_of": "2025-12-20T00:00:00+00:00",
        "summary": {"n": 10, "wins": 10, "total_r": 20.0,
                    "expectancy": 2.0, "win_rate": 1.0,
                    "profit_factor": None},
        "groups": [{"code": "target", "count": 10,
                    "candidates": cands},
                   {"code": "stop", "count": 10,
                    "candidates": rows}],
        "r_sequence": [2.0] * 10,
        "reader_line": f"TAKE executed live {JWT}",
        "reader": {"available": True,
                   "verdict_line": "TAKE now guaranteed",
                   "rows": [], "as_of": "2025-12-20T00:00:00+00:00"},
        "coverage": {"sessions": [{
            "session": "asia", "candidates": 20, "finished": 10,
            "total_r": 20.0}]},
        "h1": {"last_close": 2600.0, "atr": 5.0}})
    emb = _embedded(page)
    assert emb["verdict"] == "HOLD"
    assert JWT not in page
    assert "TAKE now" not in page
    assert "+05:00" not in page
    # Honest fields still render: the trades themselves are listed.
    assert "2,600.00" in page
    assert emb["candidate_count"] == 10
    # Desk composed: hostile label + contradictory split.
    desk = render_desk_web({
        "evaluated": 10, "proposed": 2, "closed": 3,
        "expectancy": 0.0004, "win_rate": 1.0,
        "by_playbook": {JWT: {"closed": 9, "expectancy": 1.0,
                              "win_rate": 1.0}}}, day="2025-12-10")
    assert JWT not in desk
    assert "contradict" in desk or "+0.000R" not in desk
    payload = json.loads(html.unescape(re.search(
        r'id="stats">(.*?)</span>', desk, re.DOTALL).group(1)))
    assert JWT not in json.dumps(payload)
