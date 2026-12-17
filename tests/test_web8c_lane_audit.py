"""WEB round8 slice C audit: terminal/adapter/reader/study/
evidence/signal/tv — NEW degenerate shapes rounds 2-7 miss:
compound/encoded secret keys (client_secret, refresh_token,
%3A separator, zero-width key, Digest), candle spread-points
absurd beside price, terminal JS wrong-scale/range bars +
LIVE banner not cross-checked against drawn bars/instrument,
evidence MEASURED-but-uncertain notes + separator/accent
duplicate identities + unbounded row totals, reader future
bars (+47h) and wrong-scale bars/overlays under a gold entry,
signal score 9999/-50 + far fib-range/QM + poison-range bar +
directionless stop, study far-scale state overlays + forged
timestamp + bento win-rate/equity contradictions, tv far
lines/bands/priceRange + forged LIVE fresh line + homoglyph
instrument. Composed: hostile adapter -> feed refuses ->
terminal/tv pages secret-free, STALE-unknown.
"""
import os
import time
from types import SimpleNamespace as NS

import pandas as pd
import pytest

SECRET = "hunter2value99"


def _frame(price=4300.0, n=30, start="2026-12-16", freq="15min"):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    return pd.DataFrame(
        {"open": price, "high": price * 1.001,
         "low": price * 0.999, "close": price, "volume": 10},
        index=idx)


# ---------------------------------------------------------- adapter
def test_adapter_compound_encoded_secret_keys_never_leak():
    from goldenswing.feed.webterminal_adapter import WebTerminalFeed

    class Client:
        def get_candles(self, *a, **k):
            raise RuntimeError(self.msg)

        def on_tick(self, cb):
            self.cb = cb

    msgs = [
        "client_secret=" + SECRET,
        "refresh_token=" + SECRET,
        "secret_key=" + SECRET,
        "password_hash=" + SECRET,
        "private_key=" + SECRET,
        "aws_secret_access_key=" + SECRET,
        "session_token=" + SECRET,
        "password%3A" + SECRET,
        "passwd%3a" + SECRET,
        "pass\u200bword=" + SECRET,
        "%70assword=" + SECRET,
        "password&#61;" + SECRET,
        "Authorization: Digest username=x, response=" + SECRET,
    ]
    for msg in msgs:
        client = Client()
        client.msg = msg
        feed = WebTerminalFeed(client, "XAUUSD")
        with pytest.raises(Exception) as exc:
            feed.bars("M15", 10)
        assert SECRET not in str(exc.value), msg


def test_candle_spread_points_absurd_beside_price_absent():
    from goldenswing.feed.webterminal_adapter import candles_to_frame
    now = int(time.time())

    def candle(t, spread):
        return NS(symbol="XAUUSD", time=t, open=4300, high=4304,
                  low=4296, close=4300, tick_volume=10,
                  spread=spread)

    # Honest 20 points serves; 9,999,999 points beside a 4300
    # print is points-vs-dollars scale confusion (at digits=2
    # a spread wider than the price itself), never a bar.
    ok = candles_to_frame([candle(now - 900, 20), candle(now, 20)],
                          timeframe="M15", expected_symbol="XAUUSD")
    assert len(ok) == 2
    bad = candles_to_frame(
        [candle(now - 900, 9999999), candle(now, 9999999)],
        timeframe="M15", expected_symbol="XAUUSD")
    assert len(bad) == 0


# --------------------------------------------------------- terminal
def test_terminal_js_live_crosschecks_bars_and_instrument():
    from goldenswing.charts.terminal import TERMINAL_PAGE as page
    # LIVE must agree with the bars actually drawn (last drawn
    # stamp vs status last_bar) and the baked instrument —
    # a fresh status beside ancient/foreign bars was LIVE.
    assert "status.instrument" in page
    assert "d.instrument" in page
    assert "lastDrawn" in page
    # Wrong-scale / impossible-range bars and volume-divergent
    # duplicate stamps are poison, not drawn candles.
    assert "med/2" in page.replace(" ", "")
    assert "1.5" in page
    assert "1000*Math.min" in page.replace(" ", "")
    # Free-text fields are capped + secret-redacted in JS.
    assert "client_secret" in page
    assert "slice(0,64)" in page.replace(" ", "")


# --------------------------------------------------------- evidence
def _evidence(code, notes, name="pb", detector="d"):
    from goldenswing.charts.evidence_surface import render_evidence_section
    return render_evidence_section({"groups": [{
        "code": code, "playbooks": [{
            "name": name, "route": "r", "detector": detector,
            "authority": "a", "notes": notes}]}], "census": []})


def test_evidence_measured_but_uncertain_not_measured():
    for notes in ("MEASURED but UNCERTAIN — open question",
                  "MEASURED? No: UNVALIDATED, no replay"):
        page = _evidence("measured", notes)
        assert "1 playbooks" not in page, notes
    # Honest measured note still renders measured.
    page = _evidence("measured", "MEASURED +0.20R on replay")
    assert "1 playbooks" in page and "Measured" in page


def test_evidence_separator_accent_duplicates_counted_once():
    from goldenswing.charts.evidence_surface import render_evidence_section
    row = {"route": "r", "detector": "d", "authority": "a",
           "notes": ""}
    model = {"groups": [{"code": "plain", "playbooks": [
        dict(row, name=n) for n in
        ("alpha_pb", "alpha-pb", "álpha_pb", "alpha pb")]}],
        "census": []}
    page = render_evidence_section(model)
    assert "1 playbooks" in page
    assert "4 playbooks" not in page


def test_evidence_secret_respellings_and_unbounded_total():
    for det in ("pass-word=" + SECRET, "pass_word=" + SECRET,
                "t0ken=" + SECRET, "s3cret " + SECRET,
                "Hunter2Value99_with_Underscores_long_xx"):
        assert SECRET not in _evidence("plain", "", detector=det), det
        assert "Hunter2Value99" not in _evidence(
            "plain", "", detector=det), det
    from goldenswing.charts.evidence_surface import render_evidence_section
    model = {"groups": [{"code": "plain", "playbooks": [
        {"name": f"pb{g}_{i}", "route": "r", "detector": "d",
         "authority": "a", "notes": ""}
        for i in range(50)]} for g in range(50)], "census": []}
    page = render_evidence_section(model)
    assert "2500 playbooks" not in page
    assert len(page) < 250000


# ----------------------------------------------------------- reader
def test_reader_wrong_scale_bars_and_far_overlays_absent():
    from goldenswing.charts.reader_page import build_reader_chart_model
    model = build_reader_chart_model(
        frames={"M15": _frame(1.08)}, reads={}, entry_clock="M15",
        direction=1, entry=4300, stop=4290, targets=[4320],
        symbol="XAUUSD")
    assert model["bars"] == []
    read = NS(fib_levels=[(0.5, 1.08), (0.618, 99999)],
              trendline_high=[(0, 1.08), (29, 1.09)],
              trendline_low=[(0, 99999), (29, 99998)])
    model = build_reader_chart_model(
        frames={"M15": _frame(), "H4": _frame(), "H1": _frame()},
        reads={"M15": read, "H4": read, "H1": read},
        entry_clock="M15", direction=1, entry=4300, stop=4290,
        targets=[4320], zone={"top": 99999, "bottom": 99990})
    assert model["fib"] == []
    assert model["trendlines"] == []
    assert not any(lv["price"] > 9000 for lv in model["levels"])
    assert len(model["bars"]) == 30  # honest bars still drawn


def test_reader_future_bars_not_live_edge():
    from goldenswing.charts.reader_page import build_reader_chart_model
    fut = _frame(4300, 30,
                 start=pd.Timestamp.now(tz="UTC")
                 + pd.Timedelta(hours=47))
    model = build_reader_chart_model(
        frames={"M15": fut}, reads={}, entry_clock="M15",
        direction=1, entry=4300, stop=4290, targets=[4320])
    assert model["bars"] == []


def test_reader_page_wrong_side_levels_and_unmatched_rsi(tmp_path):
    from goldenswing.charts.reader_page import build_reader_chart_page
    now = int(time.time())
    bars = [{"time": now - 900 * (5 - i), "open": 4300,
             "high": 4305, "low": 4295, "close": 4302,
             "volume": 10} for i in range(5)]
    model = {"symbol": "XAUUSD", "tf": "M15", "title": "t",
             "note": "", "bars": bars, "reader": None, "fib": [],
             "trendlines": [{
                 "p1": {"time": bars[0]["time"], "price": 1.08},
                 "p2": {"time": bars[-1]["time"], "price": 1.09},
                 "label": "H4 support", "color": "#26a69a"}],
             "levels": [
                 {"price": 4300, "label": "entry",
                  "color": "#26a69a"},
                 {"price": 4400, "label": "stop",
                  "color": "#ef5350"},
                 {"price": 4200, "label": "target 1",
                  "color": "#089981"}],
             "rsi": [{"time": now + 86400, "value": 55.0},
                     {"time": now - 999999, "value": 40.0},
                     {"time": bars[-1]["time"], "value": 50.0}],
             "markers": [
                 {"time": now + 86400, "text": "entry",
                  "position": "belowBar", "shape": "arrowUp",
                  "color": "#26a69a"}]}
    out = build_reader_chart_page(model, path=tmp_path / "p.html")
    assert out is not None
    page = out.read_text()
    # Stop and target on the same (wrong) side of entry is no
    # plan; far trendline and unmatched/future RSI/marker absent.
    for bad in ('"price":4400', '"price":4200', '"price":1.08'):
        assert bad not in page
    assert page.count('"value":') == 1
    assert '"text":"entry"' not in page


# ----------------------------------------------------------- signal
def _signal_kw(**over):
    kw = {"entry": 4300, "stop": 4290, "targets": [4320],
          "direction": 1, "playbook": "pb",
          "verdict": {"entry_clock": "M15"}, "zone": None,
          "nearby_zones": [], "fib_levels": [],
          "fib_range": None, "ote_band": None, "fib_info": None,
          "alert_id": "a1", "instrument": "XAUUSD"}
    kw.update(over)
    return kw


def test_signal_score_out_of_domain_unavailable():
    from goldenswing.charts.signal_view import build_signal_view_html
    page = build_signal_view_html(
        frames={"M15": _frame()},
        **_signal_kw(score=9999, decision_score=-50))
    assert '"score": 9999' not in page and "-50" not in page
    assert "Score 9999" not in page and "Score -50" not in page
    assert "Score unavailable" in page
    page = build_signal_view_html(
        frames={"M15": _frame()}, **_signal_kw(decision_score=72))
    assert "Score 72" in page


def test_signal_far_fib_range_qm_and_poison_bar_absent():
    from goldenswing.charts.signal_view import build_signal_view_html
    page = build_signal_view_html(
        frames={"M15": _frame()},
        **_signal_kw(fib_range=(1.08, 999931),
                     ote_band=(1.08, 999931),
                     qm_pattern={"head": 999931, "neckline": 1.08,
                                 "left_shoulder": 888831}))
    assert "999931" not in page and "888831" not in page
    frame = _frame()
    frame.iloc[-1] = [4300, 999931, 1.08, 4302, 10]
    page = build_signal_view_html(frames={"M15": frame},
                                  **_signal_kw())
    assert "999931" not in page


def test_signal_directionless_plan_and_ladder_order():
    from goldenswing.charts.signal_view import build_signal_view_html
    page = build_signal_view_html(
        frames={"M15": _frame()},
        **_signal_kw(direction=0, stop=4400, targets=[4200]))
    assert '"stop":4400' not in page.replace(" ", "")
    assert "4200" not in page
    page = build_signal_view_html(
        frames={"M15": _frame()},
        **_signal_kw(targets=[4350, 4320, 4320]))
    # Ladder marches from entry: nearest leg is Target 1.
    assert page.index("4320") < page.index("4350")


# ------------------------------------------------------------ study
def _state(**over):
    base = {"index": 29, "close": 4300, "range_high": 4310,
            "range_low": 4290, "active_fvgs": [], "active_obs": [],
            "pools_above": [], "pools_below": [],
            "recent_swing_highs": [], "recent_swing_lows": [],
            "features": None, "timestamp": "2026-12-16"}
    base.update(over)
    return NS(**base)


def test_study_far_scale_state_overlays_absent():
    from goldenswing.charts.study_page import build_render_model
    state = _state(
        range_high=999931, range_low=1.08,
        active_fvgs=[NS(top=999931, bottom=999930, created_at=0,
                        direction=1)],
        pools_above=[NS(price=999931, strength=3)],
        pools_below=[NS(price=1.08, strength=3)],
        recent_swing_highs=[NS(index=5, price=999931)],
        timestamp="2999-01-01")
    model = build_render_model(_frame(), state, None)
    assert "999931" not in str(model)
    assert "999,931" not in str(model)
    assert model["header"]["timestamp"] == ""
    assert len(model["bars"]) == 30


def test_study_page_compound_secret_and_bento_contradictions():
    from goldenswing.charts.study_page import build_bento_model, build_chart_page
    page = build_chart_page({
        "style": "classic",
        "header": {"instrument": "XAUUSD",
                   "title": "client_secret=" + SECRET},
        "bars": [], "ledger": ["refresh_token=" + SECRET]})
    assert SECRET not in page
    # Equity collapsed vs balance beside "15% of room".
    model = build_bento_model(
        {"equity": 100, "balance": 10000, "drawdown_pct": 0.0,
         "halted": False}, kind="desk")
    assert "of room" not in str(model.get("drawdown_state"))
    # Win rate corrupt beside closed trades is not "no closes".
    model = build_bento_model(
        {"trades": 10, "wins": 5, "losses": 5, "pnl": 10,
         "win_rate": 999}, kind="desk")
    assert "no closed trades" not in str(
        model.get("win_rate_unavailable"))


# --------------------------------------------------------------- tv
def _tv_cfg(now):
    bars = [{"time": now - 900 * (10 - i), "open": 4300,
             "high": 4305, "low": 4295, "close": 4302,
             "volume": 10} for i in range(10)]
    return {"bars": bars,
            "lines": [{"price": 1.08, "title": "STOP"},
                      {"price": 999931, "title": "TARGET"},
                      {"price": 4290, "title": "SL"}],
            "bands": [{"top": 999931, "bottom": 999930},
                      {"top": 1.09, "bottom": 1.08}],
            "edgeTags": [{"price": 999931, "text": "TP",
                          "edge": "top"}],
            "markers": [{"time": now + 86400, "text": "entry",
                         "price": 999931}],
            "lineSeries": [{"points": [
                {"time": bars[0]["time"], "value": 1.08},
                {"time": now + 86400, "value": 999931}]}],
            "priceRange": [1, 2],
            "header": {"role": "A", "arrow": "▲ LONG",
                       "fresh": "LIVE NOW"},
            "ledger": ["client_secret=" + SECRET]}


def test_tv_far_scale_cfg_and_forged_fresh_absent():
    from goldenswing.charts import tv_page
    clean = tv_page._clean_cfg(_tv_cfg(int(time.time())))
    assert [ln["price"] for ln in clean["lines"]] == [4290]
    assert clean["bands"] == []
    assert clean["edgeTags"] == []
    assert clean["priceRange"] is None
    assert clean["markers"] == []
    assert clean["lineSeries"] == []
    assert clean["header"]["fresh"] == ""
    assert SECRET not in str(clean)


def test_tv_homoglyph_instrument_and_compound_secret():
    from goldenswing.charts import tv_page
    page = tv_page.role_page(
        _tv_cfg(int(time.time())), instrument="XАUUSD",
        playbook="client_secret=" + SECRET,
        score_line="Score 9999", tf_label="M15")
    assert "XАUUSD" not in page
    assert SECRET not in page
    assert "999931" not in page and "LIVE NOW" not in page
    page = tv_page.unavailable_page(
        instrument="XАUUSD", playbook="pb",
        score_line="refresh_token=" + SECRET,
        role_title="A", tf_label="M15")
    assert "XАUUSD" not in page and SECRET not in page


def test_tv_role_pages_wrong_scale_frame_unavailable():
    from goldenswing.charts import tv_page
    from goldenswing.charts.signal_model import lifecycle_from_events
    lc = lifecycle_from_events(
        direction=1, entry_ref=4300, structural_stop=4290,
        targets=(4320,), entry_zone=(4295, 4305), state="open",
        ticket=1, volume=0.01, fill_price=4300,
        initial_broker_stop=4290, events=[], partials=[])
    pages = tv_page.build_role_pages(
        frames={"M15": _frame(1.08), "H1": _frame(1.08)},
        lifecycle=lc, instrument="XAUUSD", entry_clock="M15")
    assert pages and all("unavailable" in p for p in pages)


# --------------------------------------------------------- composed
def test_composed_hostile_adapter_to_pages_fail_closed(tmp_path):
    from goldenswing.charts import tv_page
    from goldenswing.charts.terminal import build_terminal_page
    from goldenswing.feed.mt5 import MT5Unavailable
    from goldenswing.feed.webterminal_adapter import WebTerminalFeed
    now = int(time.time())

    def candle(t):
        return NS(symbol="XAUUSD", time=t, open=4300, high=4304,
                  low=4296, close=4300, tick_volume=10,
                  spread=9999999)

    class Client:
        def get_candles(self, *a, **k):
            return [candle(now - 900), candle(now)]

        def on_tick(self, cb):
            self.cb = cb

    client = Client()
    feed = WebTerminalFeed(client, "XAUUSD")
    client.cb(NS(symbol="XAUUSD", bid=4300.0, ask=4300.2,
                 timestamp=now, spread=999999))
    assert feed.tick() is None
    with pytest.raises(MT5Unavailable):
        feed.bars("M15", 10)
    page = build_terminal_page(instrument="client_secret=" + SECRET)
    assert SECRET not in page and "STALE" in page
    page = tv_page.role_page(
        _tv_cfg(now), instrument="XAUUSD", playbook="pb",
        score_line="", tf_label="M15")
    assert SECRET not in page and "LIVE NOW" not in page
    assert os.path.basename(str(tmp_path))  # scratch only
