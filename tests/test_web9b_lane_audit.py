"""Web round9 slice B: desk_web / signal_web audit.

New shapes beyond rounds 2-8: rot13 / reversed / atbash /
base32 / ASCII-code / morse and confusable (stroked, Cherokee,
Lisu, regional-indicator) forged TAKE/live/secret vocabulary;
pipe/comma/tilde-threaded, single-char-threaded, 8-char-chunk,
two-half split and one-separator base64url secrets, and a
29-char mixed opaque token under the old 32 floor; a same-
instant entry ladder double-counting
one trade; rounding dressing 49.99% as the 50% threshold and
+2.4999R as +2.50R; a claimed expectancy/win-rate ticker
dressing the derived book; a profit factor incoherent with
its own total; an expected path whose target price is not
its endpoint (or has no target); case-duplicate desk split
labels and an ancient desk day; a foreign book at exactly
10x the ticker; and an untimed distinct-geometry flood whose
exact-bucket scan is quadratic.
"""
import json
import re
import time

from goldenswing.charts import signal_web as sw
from goldenswing.charts.desk_web import render_desk_web

PIPE_SECRET = "ab12|cd34|ef56|gh78|ij90|kl12|mn34|op56"
COMMA_SECRET = "ab12,cd34,ef56,gh78,ij90,kl12,mn34,op56"
TILDE_SECRET = "ab12~cd34~ef56~gh78~ij90~kl12~mn34~op56"
CHUNK8 = ("a1b2c3d4 e5f6g7h8 i9j0k1l2 m3n4o5p6 "
          "q7r8s9t0 u1v2w3x4")
SPLIT_B64 = "Ab3+Cd4/Ef5+Gh6/Jk7+ Lm8+Np9/Qr2+St3+Uv4="
B64URL = "Ab3Cd4Ef5Gh6Jk7Lm8Np9Qr2-St3Uv4Wx5Yz6Ab7"
SINGLE_CHAR = "a-b-1-2-c-d-3-4-e-f-5-6-g-h-7-8-i-j-9-0-k-l-1-2"
OPAQUE29 = "Ab3Cd4Ef5Gh6Jk7Lm8Np9Qr2St3Uv"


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


# ------------------------------------------- forged status, new dress
def test_rot13_reversed_encoded_confusable_status_refused():
    page = sw.build_signal_web_page({
        "reader_line": "GNXR now, YVIR feed, FRPERG stuff",
        "fib_note": "EKAT and GBXRA and GZPV",
        "reader": {"available": True,
                   "verdict_line": "KRAUWRJAJZHVOII here",
                   "rows": [],
                   "confluence_line": "84 65 75 69",
                   "entry_line": "ŦAKE ŁIVE TOKEИ",
                   "validity_line": "ᎢᎪᏦᎬ ꓄ꓮꓗꓰ"},
        "playbook": "GNXR", "symbol": "EKAT"})
    for leak in ("GNXR", "YVIR", "FRPERG", "EKAT", "GBXRA",
                 "GZPV", "KRAUWRJAJZHVOII", "84 65 75 69",
                 "ŦAKE", "ŁIVE", "TOKEИ", "ᎢᎪᏦᎬ", "꓄ꓮꓗꓰ"):
        assert leak not in page, leak
    regional = "\U0001f1f9\U0001f1e6\U0001f1f0\U0001f1ea"
    page = sw.build_signal_web_page(
        {"reader_line": f"note {regional} now"})
    assert regional not in page
    # Honest text and identifiers still render.
    ok = sw.build_signal_web_page({
        "reader_line": "reader: H1 up, M15 mixed, majority long",
        "fib_note": "from the swing high to the swing low",
        "playbook": "levels_h4", "symbol": "XAUUSD"})
    assert "majority long" in ok and "levels_h4" in ok


def test_desk_label_rot13_confusable_refused():
    desk = render_desk_web({
        "closed": 4, "expectancy": 0.5, "win_rate": 1.0,
        "by_playbook": {
            "GNXR": {"closed": 1, "expectancy": 0.5,
                     "win_rate": 1.0},
            "ŦAKE": {"closed": 1, "expectancy": 0.5,
                     "win_rate": 1.0},
            "EKAT": {"closed": 1, "expectancy": 0.5,
                     "win_rate": 1.0},
            "live_band": {"closed": 1, "expectancy": 0.5,
                          "win_rate": 1.0}}})
    for leak in ("GNXR", "ŦAKE", "EKAT"):
        assert leak not in desk, leak
    assert "live_band" in desk


# ------------------------------------------------------- secret dress
def test_threaded_split_b64url_secrets_never_ride():
    page = sw.build_signal_web_page({
        "reader_line": f"note {PIPE_SECRET}",
        "fib_note": f"swing {COMMA_SECRET}",
        "reader": {"available": True,
                   "verdict_line": f"read {TILDE_SECRET}",
                   "rows": [],
                   "confluence_line": f"note {CHUNK8}",
                   "entry_line": f"note {SPLIT_B64}",
                   "validity_line": f"note {B64URL}"},
        "h1": {"last_close": 2600.0},
        "session_levels": [{
            "label_high": SINGLE_CHAR, "high": 2610.0,
            "label_low": OPAQUE29, "low": 2590.0}]})
    for leak in (PIPE_SECRET, COMMA_SECRET, TILDE_SECRET,
                 CHUNK8, SPLIT_B64, B64URL, SINGLE_CHAR,
                 OPAQUE29):
        assert leak not in page, leak
    desk = render_desk_web({
        "closed": 4, "expectancy": 0.5, "win_rate": 1.0,
        "by_playbook": {
            PIPE_SECRET: {"closed": 1, "expectancy": 0.5,
                          "win_rate": 1.0},
            CHUNK8: {"closed": 1, "expectancy": 0.5,
                     "win_rate": 1.0},
            B64URL: {"closed": 1, "expectancy": 0.5,
                     "win_rate": 1.0},
            OPAQUE29: {"closed": 1, "expectancy": 0.5,
                       "win_rate": 1.0}}})
    for leak in (PIPE_SECRET, CHUNK8, B64URL, OPAQUE29):
        assert leak not in desk, leak


# ------------------------------------------------------------- twins
def test_same_instant_ladder_is_one_trade():
    # Ten entries laddered 3.0 apart inside one ATR at the
    # same instant is one setup counted ten times.
    rows = [_cand(i, 2.0, "target",
                  "2025-12-10T10:00:00+00:00", 2600 + i * 3)
            for i in range(10)]
    model = sw.build_signal_web_model(frames={}, candidates=rows)
    assert model["summary"]["n"] < 10
    assert model["verdict"] == "HOLD"
    # Honest distinct bars/instants still earn.
    rows = [_cand(i, 2.0, "target",
                  f"2025-12-{i + 1:02d}T10:00:00+00:00",
                  2600 + i * 20) for i in range(10)]
    model = sw.build_signal_web_model(frames={}, candidates=rows)
    assert model["summary"]["n"] == 10
    assert model["verdict"] == "TAKE"


# ---------------------------------------------------- rounding honesty
def test_rounding_never_dresses_threshold_50_or_half_r():
    assert sw._pct_text(0.4999) != "50%"
    assert "49.9" in sw._pct_text(0.4999)
    assert sw._share_text(49.99) != "50%"
    assert sw._fmt_r(2.4999) != "+2.50R"
    assert sw._fmt_r(-2.4999) != "-2.50R"
    assert sw._fmt_pf(2.4999) != "2.50"
    desk = render_desk_web({
        "closed": 10000, "expectancy": 0.5, "win_rate": 0.4999,
        "evaluated": 10000, "proposed": 10000,
        "by_playbook": {"alpha": {
            "closed": 10000, "expectancy": 0.5,
            "win_rate": 0.4999}}})
    assert "<td>50%</td>" not in desk
    # A candidate banking 1.9999R is not a +2.00R row.
    rows = [_cand(i, 1.9999, "target",
                  f"2025-12-{i + 1:02d}T10:00:00+00:00",
                  2600 + i * 20) for i in range(10)]
    page = sw.build_signal_web_page(
        sw.build_signal_web_model(frames={}, candidates=rows))
    # Only the legend's explanatory +2.00R may print.
    assert page.count("+2.00R") == 1
    assert "1.9999" in page


def test_claimed_ticker_numbers_are_derived_not_dressed():
    rows = []
    for i in range(49):
        rows.append(_cand(
            i, 2.0, "target",
            f"2025-11-{(i % 28) + 1:02d}T{10 + i // 28:02d}"
            f":00:00+00:00", 2600 + i * 20))
    for i in range(51):
        rows.append(_cand(
            100 + i, -1.0, "stop",
            f"2025-10-{(i % 28) + 1:02d}T{10 + i // 28:02d}"
            f":00:00+00:00", 2600 + i * 20))
    model = sw.build_signal_web_model(frames={}, candidates=rows)
    assert model["summary"]["win_rate"] == 0.49
    # Claimed inside the consistency tolerance, dressed as
    # the 50% / +0.50R thresholds in the ticker and payload.
    model["summary"].update(expectancy=0.475, win_rate=0.499)
    page = sw.build_signal_web_page(model)
    emb = _embedded(page)
    assert emb["verdict"] == "HOLD"
    assert emb["summary"]["win_rate"] == 0.49
    assert emb["summary"]["expectancy"] == 0.47
    assert 'data-value="49.9"' not in page


def test_profit_factor_must_agree_with_its_total():
    # PF 99 beside a -5R total cannot both be true.
    summary, ok = sw._normalized_summary({"summary": {
        "n": 10, "wins": 5, "expectancy": -0.5,
        "total_r": -5.0, "win_rate": 0.5,
        "profit_factor": 99.0}})
    assert not ok or summary["profit_factor"] is None
    # PF below 1 beside a positive total likewise.
    summary, ok = sw._normalized_summary({"summary": {
        "n": 10, "wins": 5, "expectancy": 0.5,
        "total_r": 5.0, "win_rate": 0.5,
        "profit_factor": 0.5}})
    assert not ok or summary["profit_factor"] is None


# ------------------------------------------------------- contradictions
def test_expected_path_target_price_is_its_endpoint():
    base = {"as_of": "2025-12-01T10:00:00+00:00",
            "h1": {"last_close": 2600.0}}
    bad = (
        # Target price 2700, endpoint prints 2610.
        {"target_price": 2700.0, "target_label": "prior high",
         "points": [
             {"price": 2600.0, "ts": "2025-12-01T10:00:00+00:00",
              "kind": "close", "projected": False, "bar": 1},
             {"price": 2610.0, "ts": "2025-12-01T13:00:00+00:00",
              "kind": "target", "projected": True, "bar": 4}]},
        # No target point at all: a destination with no path.
        {"target_price": 2700.0, "target_label": "prior high",
         "points": [
             {"price": 2600.0, "ts": "2025-12-01T10:00:00+00:00",
              "kind": "close", "projected": False, "bar": 1},
             {"price": 2610.0, "ts": "2025-12-01T13:00:00+00:00",
              "kind": "swing", "projected": False, "bar": 4}]})
    page = sw.build_signal_web_page(
        {**base, "expected_path": bad[0]})
    # The dressed 2700 is never named; the endpoint is.
    assert _embedded(page)["expected_path"][
        "target_price"] == 2610.0
    page = sw.build_signal_web_page(
        {**base, "expected_path": bad[1]})
    assert _embedded(page)["expected_path"] is None
    ok = sw.build_signal_web_page({**base, "expected_path": {
        "target_price": 2700.0, "target_label": "prior high",
        "points": [
            {"price": 2600.0, "ts": "2025-12-01T10:00:00+00:00",
             "kind": "close", "projected": False, "bar": 1},
            {"price": 2700.0, "ts": "2025-12-01T13:00:00+00:00",
             "kind": "target", "projected": True, "bar": 4}]}})
    assert _embedded(ok)["expected_path"] is not None


def test_desk_case_duplicate_labels_and_ancient_day():
    desk = render_desk_web({
        "closed": 2, "expectancy": 0.0, "win_rate": 0.5,
        "by_playbook": {
            "Alpha": {"closed": 1, "expectancy": 1.0,
                      "win_rate": 1.0},
            "alpha": {"closed": 1, "expectancy": -1.0,
                      "win_rate": 0.0}}},
        day="0001-01-01")
    # One name spelled two cases is ambiguous: neither row
    # renders under it, and year 1 is not the ledger's day.
    assert ">Alpha<" not in desk
    assert ">alpha<" not in desk
    assert "0001-01-01" not in desk


def test_foreign_book_at_exactly_10x_not_take():
    rows = []
    for i in range(10):
        row = _cand(i, 2.0, "target",
                    f"2025-12-{i + 1:02d}T10:00:00+00:00",
                    26000.0)
        row.update(stop=25950.0, target=26100.0, atr=50.0)
        rows.append(row)
    model = sw.build_signal_web_model(frames={}, candidates=rows)
    model["h1"] = {"last_close": 2600.0, "atr": 5.0, "rsi": 50.0}
    model["as_of"] = "2025-12-20T00:00:00+00:00"
    page = sw.build_signal_web_page(model)
    assert _embedded(page)["verdict"] == "HOLD"


# ---------------------------------------------------------- boundedness
def test_untimed_distinct_flood_is_not_quadratic():
    rows = [{"bar": i, "reason": "target", "r": 2.0,
             "entry": 2600.0 + i, "stop": 2595.0 + i,
             "target": 2610.0 + i} for i in range(12000)]
    t0 = time.monotonic()
    model = sw.build_signal_web_model(frames={}, candidates=rows)
    elapsed = time.monotonic() - t0
    assert elapsed < 3.0, f"untimed flood took {elapsed:.1f}s"
    assert model["summary"]["n"] == 0


def test_lying_reader_and_generator_fail_closed():
    class FlipReader(dict):
        def __init__(self):
            super().__init__(
                available=True, verdict_line="ok", rows=[],
                confluence_line="ok", entry_line="ok",
                validity_line="ok")
            self.calls = 0

        def get(self, key, default=None):
            if key == "confluence_line":
                self.calls += 1
                return ("ok" if self.calls % 2
                        else "TAKE token abc12345")
            return super().get(key, default)

    page = sw.build_signal_web_page({"reader": FlipReader()})
    assert "TAKE token" not in page
    rows = [_cand(i, 2.0, "target",
                  f"2025-12-{i + 1:02d}T10:00:00+00:00",
                  2600 + i * 20) for i in range(10)]
    model = sw.build_signal_web_model(
        frames={}, candidates=(r for r in rows))
    assert model["summary"]["n"] == 0
    assert model["verdict"] == "HOLD"


def test_html_js_injection_never_rides_raw():
    payload = "</script><script>alert(1)</script>"
    page = sw.build_signal_web_page({
        "reader_line": payload, "fib_note": payload,
        "session_levels": [{
            "label_high": payload, "high": 2610.0,
            "label_low": '"><svg onload=alert(1)>',
            "low": 2590.0}]})
    assert payload not in page
    assert "<svg onload" not in page
    desk = render_desk_web({
        "closed": 1, "expectancy": 0.5, "win_rate": 1.0,
        "by_playbook": {payload: {
            "closed": 1, "expectancy": 0.5, "win_rate": 1.0}}})
    assert payload not in desk


# ------------------------------------------------------------- composed
def test_composed_hostile_page_and_desk():
    rows = [_cand(i, 2.0, "target",
                  "2025-12-10T10:00:00+00:00", 2600 + i * 3)
            for i in range(10)]
    model = sw.build_signal_web_model(frames={}, candidates=rows)
    model["reader_line"] = f"GNXR {PIPE_SECRET}"
    model["fib_note"] = f"EKAT {SPLIT_B64}"
    model["h1"] = {"last_close": 2600.0, "atr": 5.0, "rsi": 50.0}
    model["as_of"] = "2025-12-20T00:00:00+00:00"
    page = sw.build_signal_web_page(model)
    emb = _embedded(page)
    assert emb["verdict"] == "HOLD"
    for leak in ("GNXR", "EKAT", PIPE_SECRET, SPLIT_B64):
        assert leak not in page, leak
    assert "2,600.00" in page or "2600" in page
    # An honest book beside honest text still earns TAKE.
    rows = [_cand(i, 2.0, "target",
                  f"2025-12-{i + 1:02d}T10:00:00+00:00",
                  2600 + i * 20) for i in range(10)]
    model = sw.build_signal_web_model(frames={}, candidates=rows)
    model["reader_line"] = "reader: H1 up, majority long"
    model["h1"] = {"last_close": 2600.0, "atr": 5.0, "rsi": 50.0}
    model["as_of"] = "2025-12-20T00:00:00+00:00"
    page = sw.build_signal_web_page(model)
    assert _embedded(page)["verdict"] == "TAKE"
    assert "majority long" in page
    desk = render_desk_web({
        "closed": 2, "expectancy": 0.0, "win_rate": 0.5,
        "by_playbook": {
            "GNXR": {"closed": 1, "expectancy": 1.0,
                     "win_rate": 1.0},
            PIPE_SECRET: {"closed": 1, "expectancy": -1.0,
                          "win_rate": 0.0}}},
        day="0001-01-01")
    assert "GNXR" not in desk
    assert PIPE_SECRET not in desk
    assert "0001-01-01" not in desk
