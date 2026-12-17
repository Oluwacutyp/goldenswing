"""Web round8 slice B: desk_web / signal_web audit.

New shapes beyond rounds 2-7: leet / split-word / invisible /
encoded (base64, hex) forged TAKE/live/owner and secret words;
base64, short-segment, colon and space-threaded opaque secrets;
an exact-instant entry twin respelled with no target or a far
stop double-counting one trade to TAKE; rounding that still
dresses 99.99% as 100.0%, an epsilon as +0.0000R, and a
+0.4999R / PF 1.4999 book as meeting the TAKE thresholds;
a complete desk split whose win rate contradicts the desk;
same-stamp hub/chart prices on other timeframes contradicting
the ticker; an expected path with two targets / target not
last / bar order against its clock; a candidate book an order
of magnitude off the ticker's scale; and a same-bucket dedup
flood whose quadratic scan hangs the render.
"""
import json
import re
import time

from goldenswing.charts import signal_web as sw
from goldenswing.charts.desk_web import render_desk_web

B64_SECRET = "Ab3+Cd4/Ef5+Gh6/Jk7+Lm8+Np9/Qr2+St3+Uv4="
SHORT_SEG = "x9k-2m7-q4z-8p1-w3n-6r5-t7y-9u2-a3b-c4d-e5f-g6h"
COLON_SECRET = "ab12:cd34:ef56:gh78:ij90:kl12:mn34:op56"
THREADED = "ab12 cd34 ef56 gh78 ij90 kl12 mn34 op56 qr78"


def _embedded(page):
    m = re.search(
        r'<script type="application/json" id="sw-model">'
        r'(.*?)</script>', page, re.DOTALL)
    assert m, "embedded model JSON missing"
    return json.loads(m.group(1))


def _cand(i=0, r=2.0, reason="target",
          when="2025-12-10T10:00:00+00:00", entry=2600.0,
          target="auto"):
    return {"bar": i, "time": when, "entry": entry,
            "stop": entry - 5.0,
            "target": entry + 10.0 if target == "auto" else target,
            "atr": 5.0, "r": r, "reason": reason, "hold": 3}


# ------------------------------------------- forged status, new dress
def test_leet_split_invisible_status_and_secret_refused():
    page = sw.build_signal_web_page({
        "reader_line": "T4KE now, L1VE feed, 0WNER approved",
        "fib_note": "TA-KE LI-VE EXECUT3D GUARANT33D",
        "reader": {"available": True,
                   "verdict_line": "tok-en abc12345 sec-ret",
                   "rows": [],
                   "confluence_line": "t0ken p4ssw0rd s3cret",
                   "entry_line": "TA\ufe0fKE and TA\u2063KE",
                   "validity_line": "VEFLRSBub3c= 54414b45"},
        "playbook": "T4KE",
        "symbol": "L1VE"})
    for leak in ("T4KE", "L1VE", "0WNER", "TA-KE", "EXECUT3D",
                 "tok-en", "t0ken", "p4ssw0rd", "VEFLRSBub3c",
                 "54414b45"):
        assert leak not in page, leak
    # Honest text and identifiers still render.
    ok = sw.build_signal_web_page({
        "reader_line": "reader: H1 up, M15 mixed, majority long",
        "fib_note": "from the swing high to the swing low",
        "playbook": "levels_h4", "symbol": "XAUUSD"})
    assert "majority long" in ok and "levels_h4" in ok


def test_encoded_threaded_secrets_never_ride():
    page = sw.build_signal_web_page({
        "reader_line": f"note {B64_SECRET}",
        "fib_note": f"swing {SHORT_SEG}",
        "reader": {"available": True,
                   "verdict_line": f"read {COLON_SECRET}",
                   "rows": [],
                   "confluence_line": f"note {THREADED}"},
        "h1": {"last_close": 2600.0},
        "session_levels": [{
            "label_high": B64_SECRET, "high": 2610.0,
            "label_low": SHORT_SEG, "low": 2590.0}]})
    for leak in (B64_SECRET, SHORT_SEG, COLON_SECRET, THREADED):
        assert leak not in page, leak
    desk = render_desk_web({
        "closed": 6, "expectancy": 0.5, "win_rate": 1.0,
        "by_playbook": {
            B64_SECRET.replace("=", ""): {
                "closed": 2, "expectancy": 0.5, "win_rate": 1.0},
            SHORT_SEG: {"closed": 2, "expectancy": 0.5,
                        "win_rate": 1.0},
            THREADED: {"closed": 2, "expectancy": 0.5,
                       "win_rate": 1.0}}})
    for leak in (B64_SECRET.replace("=", ""), SHORT_SEG, THREADED):
        assert leak not in desk, leak


def test_desk_label_leet_split_encoded_refused():
    desk = render_desk_web({
        "closed": 5, "expectancy": 0.5, "win_rate": 1.0,
        "by_playbook": {
            "L1VE T4KE": {"closed": 1, "expectancy": 0.5,
                          "win_rate": 1.0},
            "TA-KE now": {"closed": 1, "expectancy": 0.5,
                          "win_rate": 1.0},
            "t0ken abc": {"closed": 1, "expectancy": 0.5,
                          "win_rate": 1.0},
            "54414b45": {"closed": 1, "expectancy": 0.5,
                         "win_rate": 1.0},
            "live_band": {"closed": 1, "expectancy": 0.5,
                          "win_rate": 1.0}}})
    for leak in ("L1VE", "TA-KE", "t0ken", "54414b45"):
        assert leak not in desk, leak
    assert "live_band" in desk


# ------------------------------------------------- exact-instant twins
def test_exact_instant_entry_twin_is_one_trade():
    # Same instant + entry, respelled with no target (timeout
    # +2R) beside the target spelling: one trade counted twice
    # earned TAKE from ten trades.
    rows = []
    for i in range(10):
        when = f"2025-12-{i + 1:02d}T10:00:00+00:00"
        rows.append(_cand(i, 2.0, "target", when, 2600 + i * 20))
        rows.append(_cand(i, 2.0, "timeout", when, 2600 + i * 20,
                          target=None))
    model = sw.build_signal_web_model(frames={}, candidates=rows)
    assert model["summary"]["n"] == 10
    # Same instant + entry with a far stop/target spelling is
    # the same contradiction, not a second trade.
    rows = []
    for i in range(10):
        when = f"2025-12-{i + 1:02d}T10:00:00+00:00"
        entry = 2600 + i * 20
        rows.append(_cand(i, 2.0, "target", when, entry))
        twin = _cand(i, 2.0, "target", when, entry)
        twin.update(stop=entry - 50.0, target=entry + 100.0,
                    atr=20.0)
        rows.append(twin)
    model = sw.build_signal_web_model(frames={}, candidates=rows)
    assert model["summary"]["n"] == 10
    # Distinct instants at the same entry still count.
    rows = [_cand(i, 2.0, "target",
                  f"2025-12-{i + 1:02d}T10:00:00+00:00", 2600.0)
            for i in range(10)]
    model = sw.build_signal_web_model(frames={}, candidates=rows)
    assert model["summary"]["n"] == 10
    assert model["verdict"] == "TAKE"


# ---------------------------------------------------- rounding honesty
def test_rounding_never_dresses_zero_or_perfect():
    assert sw._pct_text(1999 / 2000) != "100.0%"
    assert "99.9" in sw._pct_text(1999 / 2000)
    assert sw._pct_text(1 / 10000) != "0.0%"
    assert sw._share_text(99.99) != "100.0%"
    assert sw._share_text(0.001) != "0.0%"
    assert sw._fmt_r(1e-6) not in ("+0.0000R",)
    assert sw._fmt_r(-1e-6) not in ("-0.0000R",)
    desk = render_desk_web({
        "evaluated": 10000, "proposed": 9999,
        "participation_rate": 9999 / 10000, "closed": 10000,
        "expectancy": 1e-9, "win_rate": 9999 / 10000})
    assert "100.0%" not in desk
    assert "+0.000000R" not in desk


def test_threshold_rounding_not_dressed_as_earning():
    # +0.4999R average is HOLD (rule needs +0.50R); the page
    # and verdict line dressed it "+0.50R per trade".
    rows = []
    for i in range(50):
        rows.append(_cand(i, 1.9998, "target",
                          f"2025-11-{(i % 28) + 1:02d}"
                          f"T{10 + i // 28:02d}:00:00+00:00",
                          2600 + i * 20))
        rows.append(_cand(100 + i, -1.0, "stop",
                          f"2025-10-{(i % 28) + 1:02d}"
                          f"T{10 + i // 28:02d}:00:00+00:00",
                          2600 + i * 20))
    model = sw.build_signal_web_model(frames={}, candidates=rows)
    assert model["verdict"] == "HOLD"
    assert "+0.50R per trade" not in model["verdict_line"]
    page = sw.build_signal_web_page(model)
    assert "0.4999" in page
    # PF 1.4999 dressed as the 1.50 the rule needs.
    rows = []
    for i in range(50):
        rows.append(_cand(i, 1.4999, "target",
                          f"2025-11-{(i % 28) + 1:02d}"
                          f"T{10 + i // 28:02d}:00:00+00:00",
                          2600 + i * 20))
        rows.append(_cand(100 + i, -1.0, "stop",
                          f"2025-10-{(i % 28) + 1:02d}"
                          f"T{10 + i // 28:02d}:00:00+00:00",
                          2600 + i * 20))
    page = sw.build_signal_web_page(
        sw.build_signal_web_model(frames={}, candidates=rows))
    assert "profit factor 1.50" not in page
    assert "1.4999" in page


# ------------------------------------------------------- desk coherence
def test_desk_complete_split_win_rate_must_agree():
    desk = render_desk_web({
        "closed": 10, "expectancy": 0.5, "win_rate": 0.5,
        "evaluated": 10, "proposed": 10,
        "by_playbook": {"alpha": {"closed": 10,
                                  "expectancy": 0.5,
                                  "win_rate": 1.0}}})
    assert "contradict" in desk
    # Two complete splits, same expectancy, win rates apart.
    desk = render_desk_web({
        "closed": 10,
        "by_risk_class": {"a": {"closed": 10, "expectancy": 0.5,
                                "win_rate": 1.0}},
        "by_playbook": {"b": {"closed": 10, "expectancy": 0.5,
                              "win_rate": 0.5}}})
    assert "contradict" in desk
    # Honest complete split still renders its verdict.
    desk = render_desk_web({
        "closed": 10, "expectancy": 0.5, "win_rate": 0.5,
        "evaluated": 10, "proposed": 10,
        "by_playbook": {"alpha": {"closed": 10,
                                  "expectancy": 0.5,
                                  "win_rate": 0.5}}})
    assert "contradict" not in desk
    assert "alpha" in desk


# -------------------------------------------------- stamp/price coherence
def test_same_stamp_hub_and_chart_must_agree_with_ticker():
    stamp = "2025-12-10T10:00:00+00:00"
    epoch = 1765360800  # 2025-12-10T10:00:00Z
    page = sw.build_signal_web_page({
        "as_of": stamp,
        "h1": {"last_close": 2600.0, "atr": 5.0},
        "hub": [
            {"tf": "M15", "available": True, "trend": "up",
             "regime": "normal", "last_close": 1400.0,
             "atr": 5.0, "last_ts": stamp, "bars": 100},
            {"tf": "M30", "available": True, "trend": "up",
             "regime": "normal", "last_close": 2599.0,
             "atr": 5.0, "last_ts": "2025-12-01T10:00:00+00:00",
             "bars": 100}],
        "charts": {"M15": {"bars": [{
            "time": epoch, "open": 1390.0, "high": 1410.0,
            "low": 1380.0, "close": 1400.0, "volume": 1.0}],
            "rsi": []}}})
    emb = _embedded(page)
    hub = {h["tf"]: h for h in emb["hub"]}
    assert hub["M15"]["available"] is False
    assert emb["charts"]["M15"]["bars"] == []
    # An older M30 close legitimately differs and still rides.
    assert hub["M30"]["available"] is True


def test_expected_path_one_target_last_bar_order():
    base = {"as_of": "2025-12-01T10:00:00+00:00",
            "h1": {"last_close": 2600.0}}
    bad = (
        # Two projected targets.
        [{"price": 2600.0, "ts": "2025-12-01T10:00:00+00:00",
          "kind": "close", "projected": False, "bar": 1},
         {"price": 2650.0, "ts": "2025-12-01T12:00:00+00:00",
          "kind": "target", "projected": True, "bar": 2},
         {"price": 2700.0, "ts": "2025-12-01T14:00:00+00:00",
          "kind": "target", "projected": True, "bar": 3}],
        # Target not last.
        [{"price": 2700.0, "ts": "2025-12-01T10:00:00+00:00",
          "kind": "target", "projected": True, "bar": 1},
         {"price": 2600.0, "ts": "2025-12-01T12:00:00+00:00",
          "kind": "close", "projected": False, "bar": 2}],
        # Bar order against the clock.
        [{"price": 2600.0, "ts": "2025-12-01T10:00:00+00:00",
          "kind": "close", "projected": False, "bar": 10},
         {"price": 2700.0, "ts": "2025-12-01T13:00:00+00:00",
          "kind": "target", "projected": True, "bar": 5}])
    for points in bad:
        page = sw.build_signal_web_page({
            **base, "expected_path": {
                "target_price": 2700.0,
                "target_label": "prior high", "points": points}})
        assert _embedded(page)["expected_path"] is None
    ok = sw.build_signal_web_page({
        **base, "expected_path": {
            "target_price": 2700.0, "target_label": "prior high",
            "points": [
                {"price": 2600.0,
                 "ts": "2025-12-01T10:00:00+00:00",
                 "kind": "close", "projected": False, "bar": 1},
                {"price": 2700.0,
                 "ts": "2025-12-01T13:00:00+00:00",
                 "kind": "target", "projected": True, "bar": 4}]}})
    assert _embedded(ok)["expected_path"] is not None


def test_candidate_book_off_ticker_scale_not_take():
    # A 60k-scale book beside a 2.6k gold ticker is another
    # instrument's trades earning this page's TAKE.
    rows = []
    for i in range(10):
        entry = 60000.0 + i * 100
        row = _cand(i, 2.0, "target",
                    f"2025-12-{i + 1:02d}T10:00:00+00:00", entry)
        row.update(stop=entry - 100.0, target=entry + 200.0,
                   atr=50.0)
        rows.append(row)
    model = sw.build_signal_web_model(frames={}, candidates=rows)
    model["h1"] = {"last_close": 2600.0, "atr": 5.0, "rsi": 50.0}
    model["as_of"] = "2025-12-20T00:00:00+00:00"
    page = sw.build_signal_web_page(model)
    assert _embedded(page)["verdict"] == "HOLD"


# ---------------------------------------------------------- boundedness
def test_dedup_flood_is_bounded_not_quadratic():
    rows = []
    for i in range(6000):
        row = _cand(i, 2.0, "target",
                    "2025-12-10T10:00:00+00:00", 2600.0)
        row.update(stop=2600.0 - 5.0 - (i % 433) * 3.0,
                   target=2600.0 + 10.0 + (i // 433 % 433) * 6.0,
                   atr=50.0)
        rows.append(row)
    t0 = time.monotonic()
    model = sw.build_signal_web_model(frames={}, candidates=rows)
    elapsed = time.monotonic() - t0
    assert elapsed < 3.0, f"flood intake took {elapsed:.1f}s"
    # Fail-closed: the flood tail is excluded, never minted.
    assert model["summary"]["n"] < 6000


def test_lying_containers_and_mutation_cannot_flip_page():
    class FlipDict(dict):
        def get(self, key, default=None):
            return "TAKE" if key == "verdict" else default

    model = FlipDict(verdict="HOLD", summary={}, groups=[])
    page = sw.build_signal_web_page(model)
    assert _embedded(page)["verdict"] == "HOLD"
    rows = [_cand(i, 2.0, "target",
                  f"2025-12-{i + 1:02d}T10:00:00+00:00",
                  2600 + i * 20) for i in range(10)]
    built = sw.build_signal_web_model(frames={}, candidates=rows)
    rows[0]["r"] = -1.0
    rows.clear()
    assert built["summary"]["n"] == 10
    assert built["verdict"] == "TAKE"


# ------------------------------------------------------------- composed
def test_composed_hostile_page_and_desk():
    rows = []
    for i in range(10):
        when = f"2025-12-{i + 1:02d}T10:00:00+00:00"
        rows.append(_cand(i, 2.0, "target", when, 2600 + i * 20))
        rows.append(_cand(i, 2.0, "timeout", when, 2600 + i * 20,
                          target=None))
    model = sw.build_signal_web_model(frames={}, candidates=rows)
    model["reader_line"] = f"T4KE L1VE {B64_SECRET}"
    model["fib_note"] = f"TA-KE {THREADED}"
    model["h1"] = {"last_close": 2600.0, "atr": 5.0, "rsi": 50.0}
    model["as_of"] = "2025-12-20T00:00:00+00:00"
    page = sw.build_signal_web_page(model)
    emb = _embedded(page)
    # One trade once: ten winners, honestly TAKE on the book,
    # but no forged status or secret rides beside it.
    assert emb["summary"]["n"] == 10
    for leak in ("T4KE", "TA-KE", B64_SECRET, THREADED):
        assert leak not in page, leak
    assert "2,600.00" in page
    desk = render_desk_web({
        "closed": 10, "expectancy": 0.5, "win_rate": 0.5,
        "evaluated": 10, "proposed": 10,
        "by_playbook": {
            "L1VE T4KE": {"closed": 10, "expectancy": 0.5,
                          "win_rate": 1.0}}},
        day="2025-12-10")
    assert "L1VE" not in desk
    assert "contradict" in desk
