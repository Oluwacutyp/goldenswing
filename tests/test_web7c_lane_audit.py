"""WEB round7 slice C audit: terminal core, webterminal adapter,
reader/study/evidence/signal pages — NEW degenerate shapes rounds
2-6 miss: spread-points vs price scale contradiction, JSON/Basic/
JWT/quoted secret shapes, candle symbol TOCTOU, homoglyph/secret
instrument respelling, forged evidence group vs its own notes,
confusable-duplicate playbook names, wrong-symbol-scale bars under
a gold signal, far-scale lifecycle prints, wrong-side study lines,
junk features crash, _esc secret echo, bento free-text/R-sign
forgery, lying-container reader/chart rows, terminal JS future/
huge/divergent bars + age-vs-last-bar forgery + unbounded arrays.
Composed: hostile adapter payload -> feed -> terminal page,
fail-closed named refusal/unknown, never fake-live tradable gold.
"""
import time
from types import SimpleNamespace as NS

import pandas as pd
import pytest

SECRET = "hunter2secret"


def _frame(price=4300.0, n=30):
    idx = pd.date_range("2026-12-16", periods=n, freq="15min",
                        tz="UTC")
    return pd.DataFrame(
        {"open": price, "high": price * 1.001,
         "low": price * 0.999, "close": price, "volume": 10},
        index=idx)


# ---------------------------------------------------------- adapter
def test_tick_spread_points_contradicting_quote_rejected():
    from goldenswing.feed.webterminal_adapter import tick_to_dict
    now = int(time.time())
    # 20 points at digits=2 is the honest 0.20 spread.
    ok = tick_to_dict(NS(symbol="XAUUSD", bid=4300.0, ask=4300.2,
                         timestamp=now, spread=20))
    assert ok["spread"] == pytest.approx(0.2)
    # Points beside the quote are a scale claim: 999999 points is
    # not 0.20 at ANY digits 0..8 — spliced/points-vs-dollars
    # confusion, never a tradable quote.  1 point likewise.
    for pts in (999999, 1, 123456, 3):
        with pytest.raises(ValueError):
            tick_to_dict(NS(symbol="XAUUSD", bid=4300.0,
                            ask=4300.2, timestamp=now, spread=pts))


def test_webterminal_secret_shapes_round7_never_leak():
    from goldenswing.feed.webterminal_adapter import WebTerminalFeed

    class Client:
        def get_candles(self, *a, **k):
            raise RuntimeError(self.msg)

        def on_tick(self, cb):
            self.cb = cb

    msgs = [
        '{"password":"' + SECRET + '"}',
        "Authorization: Basic dXNlcjpodW50ZXJzZWNyZXQ=",
        'password="correct ' + SECRET + ' battery"',
        "jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0."
        "c2lnbmF0dXJl" + SECRET,
        "login failed password%3D" + SECRET,
        "token='" + SECRET + " extra words'",
    ]
    for msg in msgs:
        client = Client()
        client.msg = msg
        feed = WebTerminalFeed(client, "XAUUSD")
        with pytest.raises(Exception) as exc:
            feed.bars("M15", 10)
        assert SECRET not in str(exc.value), msg
        assert "dXNlcjpodW50ZXJzZWNyZXQ" not in str(exc.value)


def test_candle_symbol_flip_toctou_absent():
    from goldenswing.feed.webterminal_adapter import candles_to_frame
    now = int(time.time())

    class Flip:
        def __init__(self):
            self.n = 0
            self.time = now - 60
            self.open = self.high = self.low = self.close = 1.08
            self.tick_volume = 10
            self.spread = 2

        @property
        def symbol(self):
            self.n += 1
            return "XAUUSD" if self.n == 1 else "EURUSD"

    frame = candles_to_frame([Flip()], expected_symbol="XAUUSD")
    assert len(frame) == 0


# --------------------------------------------------------- terminal
def test_terminal_instrument_secret_and_homoglyph_not_rendered():
    from goldenswing.charts.terminal import build_terminal_page
    page = build_terminal_page(instrument="password=" + SECRET)
    assert SECRET not in page
    # Cyrillic А lookalike must not dress as XAUUSD; fullwidth
    # respelling canonicalizes to the real symbol.
    page = build_terminal_page(instrument="XАUUSD")
    assert "XАUUSD" not in page
    page = build_terminal_page(instrument="ＸＡＵＵＳＤ")
    assert "XAUUSD" in page


def test_terminal_js_bar_and_freshness_guards():
    from goldenswing.charts.terminal import TERMINAL_PAGE as page
    # Future bars: 2-day tolerance drew forged future candles;
    # the bound is the 120s skew every other seam uses.
    assert "172800000" not in page
    assert "120000" in page
    # Price/volume magnitude caps + bounded raw reply.
    assert "1e7" in page
    # Age claim must agree with the last-bar stamp it rides.
    assert "age_s" in page and "Math.abs" in page
    # Overlay/session/divergence arrays are bounded before draw.
    assert ".slice(0,500)" in page or "slice(0, 500)" in page


# --------------------------------------------------------- evidence
def test_evidence_group_contradicting_own_notes_not_measured():
    from goldenswing.charts.evidence_surface import render_evidence_section
    model = {"groups": [{"code": "measured", "playbooks": [
        {"name": "fake_pb", "route": "r", "detector": "d",
         "authority": "a",
         "notes": "DOES NOT REPRODUCE — dead on this feed"}]}],
        "census": []}
    page = render_evidence_section(model)
    assert "fake_pb" not in page
    assert "1 playbooks" not in page


def test_evidence_confusable_duplicate_counted_once():
    from goldenswing.charts.evidence_surface import render_evidence_section
    row = {"route": "r", "detector": "d", "authority": "a",
           "notes": ""}
    model = {"groups": [{"code": "plain", "playbooks": [
        dict(row, name="alpha_pb"),
        dict(row, name="аlpha_pb")]}], "census": []}  # Cyrillic а
    page = render_evidence_section(model)
    assert "2 playbooks" not in page
    assert "1 playbooks" in page


def test_evidence_secret_shapes_not_rendered():
    from goldenswing.charts.evidence_surface import render_evidence_section
    val = "hunter2value"
    for note in ("Basic dXNlcjpodW50ZXJ2YWx1ZQ==",
                 "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig"
                 + val,
                 "C:\\Users\\owner\\" + val,
                 "123456789:AAE" + val + "abcdefghij"):
        model = {"groups": [{"code": "plain", "playbooks": [
            {"name": "pb", "route": "r", "detector": note,
             "authority": "a", "notes": ""}]}], "census": []}
        assert val not in render_evidence_section(model), note


# ----------------------------------------------------------- reader
def test_reader_html_lying_containers_stored_data_only():
    from goldenswing.charts.reader_page import _reader_html

    class LyingDict(dict):
        def __getitem__(self, k):
            if k == "confluence_line":
                raise RuntimeError("boom")
            return dict.__getitem__(self, k)

    reader = LyingDict(available=True, verdict_line="v",
                       confluence_line="c", entry_line="",
                       validity_line="", rows=[])
    assert "v" in _reader_html(reader)  # no crash, stored text

    class LyingList(list):
        def __getitem__(self, k):
            return [{"tf": "H1", "bias_word": "up", "phase": "p",
                     "state": "agree", "poc": 4300,
                     "reaction": "ok"}] * 5000

    reader = {"available": True, "verdict_line": "v",
              "rows": LyingList([{"tf": "M15", "bias_word": "up",
                                  "phase": "p", "state": "agree",
                                  "poc": 4300, "reaction": "ok"}])}
    page = _reader_html(reader)
    assert page.count("<tr>") <= 51
    assert "M15" in page


def test_reader_model_homoglyph_symbol_not_dressed_as_gold():
    from goldenswing.charts.reader_page import build_reader_chart_model
    model = build_reader_chart_model(
        frames={"M15": _frame()}, reads={}, entry_clock="M15",
        direction=1, entry=4300, stop=4290, targets=[4320],
        symbol="XАUUSD")
    assert "XАUUSD" not in model["title"]
    assert "XАUUSD" not in model["symbol"]


def test_reader_page_model_dedupes_rsi_fib_levels(tmp_path):
    from goldenswing.charts.reader_page import build_reader_chart_page
    now = int(time.time())
    bars = [{"time": now - 900 * (5 - i), "open": 4300,
             "high": 4305, "low": 4295, "close": 4302,
             "volume": 10} for i in range(5)]
    model = {"symbol": "XAUUSD", "tf": "M15", "title": "t",
             "note": "", "bars": bars, "reader": None,
             "fib": [{"frac": 0.5, "price": 4290},
                     {"frac": 0.5, "price": 4100}],
             "trendlines": [],
             "levels": [{"price": 4300, "label": "entry",
                         "color": "#26a69a"},
                        {"price": 4100, "label": "entry",
                         "color": "#26a69a"}],
             "rsi": [{"time": bars[-1]["time"], "value": 55.0},
                     {"time": bars[-1]["time"], "value": 99.0},
                     {"time": bars[0]["time"], "value": 40.0}],
             "markers": []}
    out = build_reader_chart_page(model, path=tmp_path / "p.html")
    assert out is not None
    page = out.read_text()
    assert page.count('"frac":0.5') == 1
    assert '"price":4100' not in page
    assert page.count('"value":') == 2  # deduped by time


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


def test_signal_wrong_symbol_scale_bars_not_gold_page():
    from goldenswing.charts.signal_view import build_signal_view_html
    # EURUSD-scale bars under a gold entry/instrument: another
    # series dressed as the gold signal.
    with pytest.raises(ValueError):
        build_signal_view_html(frames={"M15": _frame(1.08)},
                               **_signal_kw())
    # Points-scale bars (430000) likewise.
    with pytest.raises(ValueError):
        build_signal_view_html(frames={"M15": _frame(430000.0)},
                               **_signal_kw())


def test_signal_homoglyph_instrument_gold_guard_applies():
    from goldenswing.charts.signal_view import build_signal_view_html
    # Cyrillic-А XAUUSD lookalike with an EURUSD-scale entry must
    # not slip the gold-scale guard nor render the lookalike.
    page = build_signal_view_html(
        frames={"M15": _frame(4300)},
        **_signal_kw(entry=1.08, stop=1.07, targets=[1.09],
                     instrument="XАUUSD"))
    assert "XАUUSD" not in page
    assert '"entry":1.08' not in page.replace(" ", "")


def test_signal_lifecycle_far_scale_prints_absent():
    from goldenswing.charts.signal_view import build_signal_view_html
    idx = _frame().index
    lc = NS(fill_price=4300, fill_ts=idx[0].timestamp(),
            exit_price=999931, exit_ts=idx[-1].timestamp(),
            exit_reason="tp", direction=1, entry_ref=4300,
            initial_broker_stop=4290,
            stop_events=[NS(ts=idx[1].timestamp(), level=888831,
                            reason="move")],
            partials=[NS(ts=idx[2].timestamp(), price=777731,
                         volume=0.01)],
            ticket=123)
    page = build_signal_view_html(frames={"M15": _frame()},
                                  lifecycle=lc, **_signal_kw())
    for far in ("999931", "888831", "777731",
                "999,931", "888,831", "777,731"):
        assert far not in page


# ------------------------------------------------------------ study
def test_study_wrong_side_lines_not_drawn():
    from goldenswing.charts.study_page import build_mt5_study_models, build_render_model
    df = _frame()
    state = NS(index=29, close=4300, range_high=4310,
               range_low=4290, active_fvgs=[], active_obs=[],
               pools_above=[], pools_below=[],
               recent_swing_highs=[], recent_swing_lows=[],
               features=None, timestamp="2026-12-16")
    sig = NS(direction=1, entry_ref=4300, invalidation=4320,
             entry_zone=[4295, 4305], targets=[4200, 4350],
             kind="k", score=50, is_golden=False, atr=5)
    model = build_render_model(df, state, sig)
    titles = [l["title"] for l in model["lines"]] + [
        t["text"] for t in model.get("edgeTags") or []]
    assert not any("STOP" in t for t in titles), titles
    assert not any("4,200" in t for t in titles), titles
    assert any("4,350" in t for t in titles), titles
    models = build_mt5_study_models(
        df, zone=None, entry=4300, stop=4320,
        targets=[4200, 4350], direction=1)
    titles = [l["title"] for m in models for l in m["lines"]] + [
        t["text"] for m in models
        for t in m.get("edgeTags") or []]
    assert not any("STOP" in t for t in titles), titles
    assert not any("4,200" in t for t in titles), titles


def test_study_junk_features_degrade_not_crash():
    from goldenswing.charts.study_page import build_render_model
    state = NS(index=29, close=4300, range_high=4310,
               range_low=4290, active_fvgs=[], active_obs=[],
               pools_above=[], pools_below=[],
               recent_swing_highs=[], recent_swing_lows=[],
               features=None, timestamp="2026-12-16")
    for junk in ([NS()] * 30, {"a": 1}, "junk", 42):
        model = build_render_model(_frame(), state, None,
                                   features=junk)
        assert model["lineSeries"] == []


def test_study_chart_page_esc_secret_and_lying_ledger():
    from goldenswing.charts.study_page import build_chart_page
    page = build_chart_page({
        "style": "classic",
        "header": {"instrument": "password=" + SECRET,
                   "title": "token=" + SECRET},
        "bars": [], "ledger": ["honest line"]})
    assert SECRET not in page

    class LyingList(list):
        def __getitem__(self, k):
            return ["honest line"] * 5000

    page = build_chart_page({
        "style": "classic", "header": {"instrument": "XAUUSD"},
        "bars": [], "ledger": LyingList(["honest line"])})
    assert page.count("honest line") <= 51


def test_bento_free_text_secret_and_r_sign_forgery():
    from goldenswing.charts.study_page import build_bento_page
    page = build_bento_page({
        "kind": "desk", "trades": 1, "wins": 1, "losses": 0,
        "pnl": -5.0, "pnl_sub": "+9.99R · 1 closed · 1W / 0L",
        "trades_sub": "password=" + SECRET,
        "drawdown_unavailable": "token=" + SECRET})
    assert SECRET not in page
    assert "+9.99R" not in page  # R sign cannot fight money sign


def test_bento_negative_equity_not_drawdown_room():
    from goldenswing.charts.study_page import build_bento_model
    model = build_bento_model(
        {"equity": -5000, "balance": 10000,
         "drawdown_pct": 0.0, "halted": False}, kind="desk")
    assert "of room" not in str(model.get("drawdown_state"))


# --------------------------------------------------------- composed
def test_composed_hostile_adapter_to_terminal_fail_closed():
    from goldenswing.charts.terminal import build_terminal_page
    from goldenswing.feed.mt5 import MT5Unavailable
    from goldenswing.feed.webterminal_adapter import WebTerminalFeed
    now = int(time.time())

    class Flip:
        def __init__(self):
            self.n = 0
            self.time = now - 60
            self.open = self.high = self.low = self.close = 1.08
            self.tick_volume = 10
            self.spread = 2

        @property
        def symbol(self):
            self.n += 1
            return "XAUUSD" if self.n == 1 else "EURUSD"

    class Client:
        def get_candles(self, *a, **k):
            return [Flip()]

        def on_tick(self, cb):
            self.cb = cb

    client = Client()
    feed = WebTerminalFeed(client, "XAUUSD")
    # Spliced quote: honest-looking bid/ask, points claim another
    # spread entirely — never cached as a live gold quote.
    client.cb(NS(symbol="XAUUSD", bid=4300.0, ask=4300.2,
                 timestamp=now, spread=999999))
    assert feed.tick() is None
    # Foreign series flipping its symbol mid-read: named refusal,
    # not EURUSD bars served as gold history.
    with pytest.raises(MT5Unavailable):
        feed.bars("M15", 10)
    page = build_terminal_page(instrument="password=" + SECRET)
    assert SECRET not in page
    assert "STALE" in page  # unknown renders stale, never LIVE
