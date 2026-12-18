"""WEB round9 slice C audit: terminal/adapter/reader/study/
evidence/signal/tv/tiles — NEW degenerate shapes rounds 2-8
miss: percent/entity/escape-encoded and separator-split secret
keys (p%40ssword, api%5Fkey, pass-word, signing_key, otp,
homoglyph/fullwidth/combining keys), symbol-less wrong-scale XAUUSD candles/ticks, terminal LIVE with missing
instrument + MARKET CLOSED forged stamp + majority-wrong-scale
bars + far overlays, evidence MEASURED-but-not-measured /
withdrawn / zero-trade / impossible-rate notes, divergent
score vs decision_score, bento equity-half/collapsed beside
room (model AND forged page), tv fresh stamp not cross-checked
vs drawn bars + healthy-over-ancient + mixed-scale bars,
lifecycle fill/entry/zone scale splices, tiles secret shapes.
Composed: hostile adapter -> feed refuses -> pages secret-free
STALE-unknown; honest gold page/feed renders. Caller frames
(CoW read-only) byte-identical.
"""
import time
from types import SimpleNamespace as NS

import pandas as pd
import pytest

SECRET = "Hunter2Value99XYZ"


def _frame(price=4300.0, n=30):
    idx = pd.date_range("2026-12-16", periods=n, freq="15min",
                        tz="UTC")
    return pd.DataFrame(
        {"open": price, "high": price * 1.001,
         "low": price * 0.999, "close": price, "volume": 10},
        index=idx)


# ---------------------------------------------------------- adapter
def test_adapter_encoded_separator_secret_keys_never_leak():
    from goldenswing.feed.webterminal_adapter import WebTerminalFeed

    class Client:
        def get_candles(self, *a, **k):
            raise RuntimeError(self.msg)

        def on_tick(self, cb):
            self.cb = cb

    msgs = [
        "p%40ssword=" + SECRET, "api%5Fkey=" + SECRET,
        "client%2Dsecret=" + SECRET,
        "refresh%5Ftoken=" + SECRET,
        "pass-word=" + SECRET, "pass.word=" + SECRET,
        "pass/word=" + SECRET, "pass|word=" + SECRET,
        "credential=" + SECRET, "credentials=" + SECRET,
        "passphrase=" + SECRET, "passcode=" + SECRET,
        "otp=" + SECRET, "totp=" + SECRET,
        "mnemonic=" + SECRET, "seed_phrase=" + SECRET,
        "signing_key=" + SECRET, "auth_key=" + SECRET,
        "access_key=" + SECRET, "x-api-key: " + SECRET,
        "Bearer%20" + SECRET, "private=" + SECRET,
        "privkey=" + SECRET, "bearer=" + SECRET,
        "password&equals;" + SECRET,
        "password&colon;" + SECRET,
        "password\\u003d" + SECRET,
        "password\\x3d" + SECRET,
        "p\u0430ssword=" + SECRET,
        "passw\u043erd=" + SECRET,
        "\uff50assword=" + SECRET,
        "pass\u0301word=" + SECRET,
        "p a s s w o r d = " + SECRET,
    ]
    for msg in msgs:
        client = Client()
        client.msg = msg
        feed = WebTerminalFeed(client, "XAUUSD")
        with pytest.raises(Exception) as exc:
            feed.bars("M15", 10)
        assert SECRET not in str(exc.value), msg


def test_adapter_missing_symbol_and_wrong_scale_gold_refused():
    from goldenswing.feed.webterminal_adapter import candles_to_frame, tick_to_dict
    now = int(time.time()) // 900 * 900

    def candle(t, price=4300, sym="XAUUSD"):
        d = {"time": t, "open": price,
             "high": price * 1.001, "low": price * 0.999,
             "close": price, "tick_volume": 10,
             "spread": 20}
        if sym is not None:
            d["symbol"] = sym
        return NS(**d)

    # The wire candle carries no symbol field, so a missing
    # symbol at gold scale is the honest record; EURUSD-scale
    # bars under XAUUSD are a foreign series, never gold
    # history, symbol or not.
    assert len(candles_to_frame(
        [candle(now - 900, sym=None), candle(now, sym=None)],
        timeframe="M15", expected_symbol="XAUUSD")) == 2
    assert len(candles_to_frame(
        [candle(now - 900, 1.08, None), candle(now, 1.08, None)],
        timeframe="M15", expected_symbol="XAUUSD")) == 0
    assert len(candles_to_frame(
        [candle(now - 900, 1.08), candle(now, 1.08)],
        timeframe="M15", expected_symbol="XAUUSD")) == 0
    with pytest.raises(ValueError):
        tick_to_dict(NS(symbol="XAUUSD", bid=1.08, ask=1.0802,
                        timestamp=now, spread=2),
                     expected_symbol="XAUUSD")
    # Honest gold, and honest EURUSD under its own name, serve.
    assert len(candles_to_frame(
        [candle(now - 900), candle(now)], timeframe="M15",
        expected_symbol="XAUUSD")) == 2
    assert len(candles_to_frame(
        [candle(now - 900, 1.08, "EURUSD"),
         candle(now, 1.08, "EURUSD")], timeframe="M15",
        expected_symbol="EURUSD")) == 2
    ok = tick_to_dict(NS(symbol="XAUUSD", bid=4300, ask=4300.2,
                         timestamp=now, spread=20),
                      expected_symbol="XAUUSD")
    assert ok["bid"] == 4300


# --------------------------------------------------------- terminal
def test_terminal_js_missing_instrument_and_closed_forgery():
    from goldenswing.charts.terminal import TERMINAL_PAGE as page
    flat = page.replace(" ", "")
    # Missing instrument is unknown, not agreement: LIVE and
    # frame acceptance require the baked instrument present.
    assert "status.instrument!==INST" in flat
    assert "d.instrument!==INST" in flat
    assert "(status.instrument&&" not in flat
    assert "(d.instrument&&" not in flat
    # MARKET CLOSED is cross-checked too (instrument + a real,
    # capped, secret-redacted stamp), never a forged stamp.
    assert "MARKETCLOSED" in flat
    closed = page[page.index("market_open===false"):]
    closed = closed[:closed.index("else if", 10)]
    assert "status.instrument" in closed
    assert "sec(" in closed and "slice(0,64)" in closed.replace(
        " ", "")
    # Majority-wrong-scale bars: anchor is the last drawn close,
    # not a median the foreign head can capture; spacing is
    # the labelled clock, not 1s bars wearing M15.
    assert "lastClose" in page
    assert "spacing" in page
    # Far overlays are judged against the drawn bar range.
    assert "nearBars" in page
    # JS secret vocab covers the round9 compound/encoded keys.
    for word in ("signing", "credential", "passphrase", "otp"):
        assert word in page


# --------------------------------------------------------- evidence
def _evidence(code, notes, name="pb", detector="d"):
    from goldenswing.charts.evidence_surface import render_evidence_section
    return render_evidence_section({"groups": [{
        "code": code, "playbooks": [{
            "name": name, "route": "r", "detector": detector,
            "authority": "a", "notes": notes}]}], "census": []})


def test_evidence_measured_contradictions_not_measured():
    for notes in (
            "MEASURED +0.20R but NOT MEASURED",
            "MEASURED (withdrawn)",
            "MEASURED (retracted — do not cite)",
            "MEASURED on 0 trades",
            "MEASURED n=0",
            "MEASURED win-rate 150%",
            "MEASURED +999R exp +999",
            "MEASURED, no measurement taken"):
        page = _evidence("measured", notes)
        assert "1 playbooks" not in page, notes
    page = _evidence(
        "measured",
        "MEASURED on export: 22 finished trades, +34.07R, "
        "exp +1.549, PF 4.47. Headline superseded by re-measure.")
    assert "1 playbooks" in page and "Measured" in page


def test_evidence_encoded_secret_keys_absent():
    for det in ("signing_key=" + SECRET,
                "p%40ssword=" + SECRET,
                "pass-word=" + SECRET):
        assert SECRET not in _evidence("plain", "", detector=det)


# ----------------------------------------------------- reader/study
def test_reader_study_secret_title_and_forged_stamp():
    from goldenswing.charts.reader_page import build_reader_chart_page
    from goldenswing.charts.study_page import build_chart_page
    now = int(time.time())
    bars = [{"time": now - 900 * (5 - i), "open": 4300,
             "high": 4305, "low": 4295, "close": 4302,
             "volume": 10} for i in range(5)]
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory() as td:
        out = build_reader_chart_page(
            {"symbol": "XAUUSD", "tf": "M15",
             "title": "signing_key=" + SECRET,
             "note": "pass-word=" + SECRET, "bars": bars,
             "reader": None, "fib": [], "trendlines": [],
             "levels": [], "rsi": [], "markers": []},
            path=Path(td) / "p.html")
        assert out is not None and SECRET not in out.read_text()
    page = build_chart_page({
        "style": "classic",
        "header": {"instrument": "XAUUSD",
                   "title": "signing_key=" + SECRET,
                   "timestamp": "2999-01-01"},
        "bars": bars, "ledger": ["pass-word=" + SECRET]})
    assert SECRET not in page
    assert "2999-01-01" not in page


def test_bento_equity_collapsed_beside_room_model_and_page():
    from goldenswing.charts.study_page import build_bento_model, build_bento_page
    for equity in (5000, 100):
        model = build_bento_model(
            {"equity": equity, "balance": 10000,
             "drawdown_pct": 0.0, "halted": False}, kind="desk")
        assert "of room" not in str(model.get("drawdown_state"))
        page = build_bento_page(
            {"kind": "desk", "equity": equity, "balance": 10000,
             "drawdown": 0.0, "drawdown_limit": 0.15,
             "halted": False, "trades": 10, "wins": 5,
             "losses": 5, "pnl": 10})
        assert "of room" not in page
    # Honest near-balance equity keeps its room.
    model = build_bento_model(
        {"equity": 9900, "balance": 10000,
         "drawdown_pct": 0.01, "halted": False}, kind="desk")
    assert "of room" in str(model.get("drawdown_state"))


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


def test_signal_divergent_score_pair_unavailable():
    from goldenswing.charts.signal_view import build_signal_view_html
    # Legacy score and decision score spliced from two signals
    # (10 vs 99) is neither signal's score.
    page = build_signal_view_html(
        frames={"M15": _frame()},
        **_signal_kw(score=10, decision_score=99))
    assert "Score unavailable" in page
    assert "Score 99" not in page and "Score 10" not in page
    page = build_signal_view_html(
        frames={"M15": _frame()},
        **_signal_kw(score=72, decision_score=72))
    assert "Score 72" in page


def test_lifecycle_scale_splice_absent():
    from goldenswing.charts.signal_model import lifecycle_from_events
    lc = lifecycle_from_events(
        direction=1, entry_ref=1.08, structural_stop=1.07,
        targets=(1.09,), entry_zone=(1.07, 1.09), state="open",
        ticket=1, volume=0.01, fill_price=4300,
        initial_broker_stop=4290, events=[], partials=[])
    # EURUSD-scale plan beside a gold fill: the plan levels are
    # a foreign series, absent — the fill itself stays.
    assert lc.entry_ref is None
    assert lc.structural_stop is None
    assert lc.targets == ()
    assert lc.entry_zone is None
    assert lc.fill_price == 4300


# --------------------------------------------------------------- tv
def _tv_bars(now, n=10, price=4300):
    return [{"time": now - 900 * (n - i), "open": price,
             "high": price + 5, "low": price - 5,
             "close": price + 2, "volume": 10}
            for i in range(n)]


def test_tv_fresh_stamp_crosschecked_vs_drawn_bars():
    from goldenswing.charts import tv_page
    now = int(time.time())
    old = [{"time": now - 86400 * 30 + i * 900, "open": 4300,
            "high": 4305, "low": 4295, "close": 4302,
            "volume": 10} for i in range(10)]
    for fresh in ("last bar 2999-01-01T00:00:00Z · data healthy",
                  "last bar 2020-01-01 · data healthy"):
        clean = tv_page._clean_cfg(
            {"bars": old,
             "header": {"role": "A", "arrow": "",
                        "fresh": fresh}})
        assert "healthy" not in clean["header"]["fresh"], fresh
        assert "2999" not in clean["header"]["fresh"]
    # Ancient last bar is never "healthy" from the runner seam.
    line = tv_page._fresh_line(
        "M15", {"M15": {
            "last_bar": "2020-01-01T00:00:00+00:00",
            "quality": "healthy"}})
    assert "healthy" not in line
    # Honest fresh stamp beside fresh bars stays.
    bars = _tv_bars(now)
    stamp = pd.Timestamp(bars[-1]["time"], unit="s", tz="UTC")
    clean = tv_page._clean_cfg(
        {"bars": bars,
         "header": {"role": "A", "arrow": "",
                    "fresh": f"last bar {stamp.isoformat()} "
                             "· data healthy"}})
    assert "healthy" in clean["header"]["fresh"]


def test_tv_mixed_scale_bars_foreign_head_absent():
    from goldenswing.charts import tv_page
    now = int(time.time())
    bars = _tv_bars(now)
    foreign = [dict(b, open=1.08, high=1.09, low=1.07,
                    close=1.08) for b in bars[:6]]
    clean = tv_page._clean_cfg({"bars": foreign + bars[6:]})
    closes = [b["close"] for b in clean["bars"]]
    assert closes and all(c > 100 for c in closes)
    assert len(clean["bars"]) == 4
    # Secret-shaped tf/score labels never ride the page.
    page = tv_page.role_page(
        {"bars": bars}, instrument="XAUUSD", playbook="pb",
        score_line="signing_key=" + SECRET,
        tf_label="pass-word=" + SECRET)
    assert SECRET not in page


def test_tiles_secret_shapes_absent():
    from goldenswing.charts.tiles import _text
    for text in ("signing_key=" + SECRET,
                 "pass-word=" + SECRET,
                 "p%40ssword=" + SECRET):
        assert SECRET not in _text(text), text
    assert _text("WIN RATE") == "WIN RATE"


# --------------------------------------------------------- composed
def test_composed_hostile_adapter_to_pages_and_honest_renders():
    from goldenswing.charts import tv_page
    from goldenswing.charts.terminal import build_terminal_page
    from goldenswing.feed.mt5 import MT5Unavailable
    from goldenswing.feed.webterminal_adapter import WebTerminalFeed
    now = int(time.time()) // 900 * 900

    def candle(t, price=4300):
        return NS(symbol="XAUUSD", time=t, open=price,
                  high=price * 1.001, low=price * 0.999,
                  close=price, tick_volume=10, spread=20)

    class Client:
        def get_candles(self, *a, **k):
            return [candle(now - 900, 1.08), candle(now, 1.08)]

        def on_tick(self, cb):
            self.cb = cb

    client = Client()
    feed = WebTerminalFeed(client, "XAUUSD")
    client.cb(NS(symbol="XAUUSD", bid=1.08, ask=1.0802,
                 timestamp=now, spread=2))
    assert feed.tick() is None
    with pytest.raises(MT5Unavailable):
        feed.bars("M15", 10)
    page = build_terminal_page(
        instrument="signing_key=" + SECRET)
    assert SECRET not in page and "STALE" in page
    page = tv_page.role_page(
        {"bars": _tv_bars(now),
         "header": {"role": "A", "arrow": "",
                    "fresh": "last bar 2999-01-01 · data healthy"},
         "ledger": ["signing_key=" + SECRET]},
        instrument="XAUUSD", playbook="pb", score_line="",
        tf_label="M15")
    assert SECRET not in page and "healthy" not in page

    class Honest:
        def get_candles(self, *a, **k):
            return [candle(now - 900), candle(now)]

        def on_tick(self, cb):
            self.cb = cb

    honest = Honest()
    feed = WebTerminalFeed(honest, "XAUUSD")
    honest.cb(NS(symbol="XAUUSD", bid=4300.0, ask=4300.2,
                 timestamp=now, spread=20))
    assert feed.tick()["bid"] == 4300.0
    assert len(feed.bars("M15", 2)) == 2
    page = build_terminal_page(instrument="XAUUSD")
    assert "XAUUSD" in page and "STALE" in page


def test_caller_frame_cow_readonly_byte_identical():
    from goldenswing.charts.reader_page import build_reader_chart_model
    from goldenswing.charts.signal_view import build_signal_view_html
    from goldenswing.charts.study_page import build_render_model
    frame = _frame()
    before = frame.to_csv(index=True).encode()
    for col in frame.columns:
        frame[col].values.flags.writeable = False
    model = build_reader_chart_model(
        frames={"M15": frame}, reads={}, entry_clock="M15",
        direction=1, entry=4300, stop=4290, targets=[4320],
        symbol="XAUUSD")
    assert len(model["bars"]) == 30
    page = build_signal_view_html(
        frames={"M15": frame}, **_signal_kw())
    assert "4300" in page
    state = NS(index=29, close=4300, range_high=4310,
               range_low=4290, active_fvgs=[], active_obs=[],
               pools_above=[], pools_below=[],
               recent_swing_highs=[], recent_swing_lows=[],
               features=None, timestamp="2026-12-16")
    model = build_render_model(frame, state, None)
    assert len(model["bars"]) == 30
    assert frame.to_csv(index=True).encode() == before
