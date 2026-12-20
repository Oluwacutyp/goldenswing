"""WEB round10 slice C audit: adapter/reader/study/tv/tiles/
evidence/signal/safe_json — NEW degenerate shapes rounds 2-9
miss: synonym/plural/reversed/double-encoded secret keys
(passkey, access_code, recovery_key, connection_string,
drowssap, p%2540ssword, password :=), adapter scale band
lagging tv (silver/JPY/BTC candles served as gold, gold bars
under BTCUSD), generator callback flipping feed identity
mid-materialization, custom BaseException from client/candle
leaking/crashing, MEASURED-but-revoked/void/not-yet-measured
and jointly impossible PF/exp/wins notes, dissent rows
silently dropped beside a measured verdict, fresh stamp
12h off the drawn last bar beside healthy, claim synonyms
(BUY NOW/CONFIRMED/RISK-FREE/100% WIN/EKAT) in tv/study
labels, bento R-vs-money zero divergence and equity!=balance
with zero open positions. Composed: hostile adapter -> feed
refuses -> pages secret-free STALE-unknown; honest gold
page/feed renders. Caller frames (CoW read-only)
byte-identical.
"""
import time
from types import SimpleNamespace as NS

import pandas as pd
import pytest

SECRET = "Zqx" + "Wobble" + "98765"


def _frame(price=4300.0, n=30):
    idx = pd.date_range("2026-12-16", periods=n, freq="15min",
                        tz="UTC")
    return pd.DataFrame(
        {"open": price, "high": price * 1.001,
         "low": price * 0.999, "close": price, "volume": 10},
        index=idx)


_SECRET_MSGS = [
    "passkey=" + SECRET, "passkeys=" + SECRET,
    "access_code=" + SECRET, "security_code=" + SECRET,
    "recovery_key=" + SECRET, "backup_code=" + SECRET,
    "one_time_code=" + SECRET, "login_key=" + SECRET,
    "webhook_key=" + SECRET, "signing_keys=" + SECRET,
    "connection_string=" + SECRET, "drowssap=" + SECRET,
    "nekot=" + SECRET, "terces=" + SECRET,
    "password := " + SECRET, "password => " + SECRET,
]


# ---------------------------------------------------------- adapter
def test_adapter_synonym_reversed_secret_keys_never_leak():
    from goldenswing.feed.webterminal_adapter import WebTerminalFeed

    class Client:
        def get_candles(self, *a, **k):
            raise RuntimeError(self.msg)

        def on_tick(self, cb):
            self.cb = cb

    for msg in _SECRET_MSGS:
        client = Client()
        client.msg = msg
        feed = WebTerminalFeed(client, "XAUUSD")
        with pytest.raises(Exception) as exc:
            feed.bars("M15", 10)
        assert SECRET not in str(exc.value), msg


def test_safe_json_synonym_reversed_double_encoded_keys():
    from goldenswing.charts.safe_json import (
        dumps_strict,
        is_secret_key,
        redact_secret_text,
    )
    for msg in _SECRET_MSGS + [
            "p%2540ssword=" + SECRET, "api%255Fkey=" + SECRET,
            "password&#38;#61;" + SECRET]:
        assert SECRET not in redact_secret_text(msg), msg
    for key in ("passkey", "access_code", "recovery_key",
                "connection_string", "drowssap", "signing_keys",
                "webhook_key", "backup_code"):
        assert is_secret_key(key), key
        assert SECRET not in dumps_strict({key: SECRET}), key
    # Honest measurements / labels stay.
    assert redact_secret_text("token_count=42") == "token_count=42"
    assert not is_secret_key("token_count")


def test_adapter_scale_band_matches_tv_foreign_series():
    from goldenswing.feed.webterminal_adapter import candles_to_frame, tick_to_dict
    now = int(time.time()) // 900 * 900

    def candle(t, price):
        return NS(symbol="XAUUSD", time=t, open=price,
                  high=price * 1.001, low=price * 0.999,
                  close=price, tick_volume=10, spread=20)

    # Silver / JPY / BTC-scale prints under XAUUSD sat inside
    # the adapter's old 50-100000 band while tv refused them.
    for price in (60, 155, 67000):
        assert len(candles_to_frame(
            [candle(now - 900, price), candle(now, price)],
            timeframe="M15", expected_symbol="XAUUSD")) == 0
        with pytest.raises(ValueError):
            tick_to_dict(
                NS(symbol="XAUUSD", bid=price, ask=price + 0.2,
                   timestamp=now, spread=20),
                expected_symbol="XAUUSD")
    # Gold bars under BTCUSD are a foreign series too.
    gold = [NS(symbol="BTCUSD", time=now - 900, open=4300,
               high=4305, low=4295, close=4300, tick_volume=10,
               spread=20),
            NS(symbol="BTCUSD", time=now, open=4300, high=4305,
               low=4295, close=4300, tick_volume=10, spread=20)]
    assert len(candles_to_frame(
        gold, timeframe="M15", expected_symbol="BTCUSD")) == 0
    assert len(candles_to_frame(
        [candle(now - 900, 4300), candle(now, 4300)],
        timeframe="M15", expected_symbol="XAUUSD")) == 2


def test_adapter_generator_mutation_and_baseexception():
    from goldenswing.feed.mt5 import MT5Unavailable
    from goldenswing.feed.webterminal_adapter import WebTerminalFeed
    now = int(time.time()) // 900 * 900

    def candle(t):
        return NS(symbol="XAUUSD", time=t, open=4300, high=4305,
                  low=4295, close=4300, tick_volume=10, spread=20)

    class Boom(BaseException):
        pass

    class Client:
        def __init__(self, mode):
            self.mode = mode

        def get_candles(self, *a, **k):
            if self.mode == "base":
                raise Boom("passkey=" + SECRET)
            if self.mode == "genbase":
                yield candle(now - 900)
                raise Boom("passkey=" + SECRET)
            if self.mode == "genmut":
                self.feed._symbol = "EURUSD"
                self.feed.symbol = "EURUSD"
                yield candle(now - 900)
                yield candle(now)
                return
            return [candle(now - 900), candle(now)]

        def on_tick(self, cb):
            self.cb = cb

    for mode in ("base", "genbase"):
        client = Client(mode)
        feed = WebTerminalFeed(client, "XAUUSD")
        with pytest.raises(MT5Unavailable) as exc:
            feed.bars("M15", 2)
        assert SECRET not in str(exc.value), mode
    # Generator flipping identity while materializing: the
    # reply is refused and a foreign tick never caches after.
    client = Client("genmut")
    feed = WebTerminalFeed(client, "XAUUSD")
    client.feed = feed
    with pytest.raises(MT5Unavailable):
        feed.bars("M15", 2)
    client.cb(NS(symbol="EURUSD", bid=1.08, ask=1.0802,
                 timestamp=now, spread=2))
    assert feed.tick() is None
    # A candle property raising a custom BaseException is a
    # corrupt record, absent — never a crash carrying it.
    from goldenswing.feed.webterminal_adapter import candles_to_frame

    class Evil:
        symbol = "XAUUSD"
        time = now
        tick_volume = 10
        spread = 20
        high = low = close = 4300

        @property
        def open(self):
            raise Boom(SECRET)

    assert len(candles_to_frame(
        [Evil()], expected_symbol="XAUUSD")) == 0


# --------------------------------------------------------- evidence
def _evidence(code, notes, name="pb", detector="d"):
    from goldenswing.charts.evidence_surface import render_evidence_section
    return render_evidence_section({"groups": [{
        "code": code, "playbooks": [{
            "name": name, "route": "r", "detector": detector,
            "authority": "a", "notes": notes}]}], "census": []})


def test_evidence_measured_synonym_dissent_and_impossible():
    for notes in (
            "MEASURED (revoked)", "MEASURED (void)",
            "MEASURED (obsolete)", "MEASURED (expired)",
            "MEASURED (deprecated)", "MEASURED (cancelled)",
            "MEASURED but invalid",
            "MEASURED but stale, do not use",
            "MEASURED (not yet measured)",
            "MEASURED (pending measurement)",
            "MEASURED (awaiting replay)",
            "MEASURED PF 0.5 exp +1.0",
            "MEASURED PF 2.0 exp -0.5",
            "MEASURED n=10 wins=11",
            "MEASURED trades=10 wins=8 losses=5",
            "MEASURED win 100% losses=3",
            "MEASURED on -5 trades",
            "MEASURED ᴡɪᴛʜᴅʀᴀᴡɴ",
            "MEASURED w i t h d r a w n"):
        page = _evidence("measured", notes)
        assert "1 playbooks" not in page, notes
    page = _evidence(
        "measured",
        "MEASURED on export: 22 finished trades, +34.07R, "
        "exp +1.549, PF 4.47. Headline superseded by re-measure.")
    assert "1 playbooks" in page and "Measured" in page


def test_evidence_dissent_not_silently_dropped():
    from goldenswing.charts.evidence_surface import render_evidence_section
    # A dissenting row inside a measured group, and a
    # dissenting duplicate of a measured name, were dropped
    # with the verdict still claiming a clean measured count.
    for rows in (
            [{"name": "alpha", "route": "r", "detector": "d",
              "authority": "a",
              "notes": "MEASURED n=20 exp +0.5"},
             {"name": "beta", "route": "r", "detector": "d",
              "authority": "a", "notes": "DOES NOT REPRODUCE"}],
            [{"name": "alpha", "route": "r", "detector": "d",
              "authority": "a",
              "notes": "MEASURED n=20 exp +0.5"},
             {"name": "alpha", "route": "r", "detector": "d",
              "authority": "a", "notes": "DOES NOT REPRODUCE"}]):
        page = render_evidence_section({"groups": [{
            "code": "measured", "playbooks": rows}],
            "census": []})
        assert "dissent" in page.lower() or "not shown" in page


def test_evidence_tiles_secret_synonyms_absent():
    from goldenswing.charts.tiles import _text
    for text in ("passkey=" + SECRET, "drowssap=" + SECRET,
                 "access_code=" + SECRET,
                 "connection_string=" + SECRET):
        assert SECRET not in _text(text), text
        assert SECRET not in _evidence("plain", "", detector=text)
    assert _text("WIN RATE") == "WIN RATE"


# --------------------------------------------------------------- tv
def _tv_bars(now, n=10, price=4300):
    return [{"time": now - 900 * (n - i), "open": price,
             "high": price + 5, "low": price - 5,
             "close": price + 2, "volume": 10}
            for i in range(n)]


def test_tv_fresh_stamp_mismatched_last_bar_not_healthy():
    import datetime

    from goldenswing.charts import tv_page
    now = int(time.time()) // 900 * 900
    bars = _tv_bars(now)
    # Stamp naming a bar 12h before the drawn last bar beside
    # "healthy" is a forged freshness claim, not the runner's.
    stamp = datetime.datetime.fromtimestamp(
        bars[-1]["time"] - 43200, datetime.timezone.utc)
    clean = tv_page._clean_cfg(
        {"bars": bars,
         "header": {"role": "A", "arrow": "",
                    "fresh": f"last bar {stamp.isoformat()} "
                             "· data healthy"}})
    assert "healthy" not in clean["header"]["fresh"]
    # Honest stamp naming the drawn last bar stays.
    stamp = datetime.datetime.fromtimestamp(
        bars[-1]["time"], datetime.timezone.utc)
    clean = tv_page._clean_cfg(
        {"bars": bars,
         "header": {"role": "A", "arrow": "",
                    "fresh": f"last bar {stamp.isoformat()} "
                             "· data healthy"}})
    assert "healthy" in clean["header"]["fresh"]


def test_tv_study_claim_synonyms_and_secret_labels_absent():
    from goldenswing.charts import tv_page
    from goldenswing.charts.study_page import build_chart_page
    now = int(time.time()) // 900 * 900
    bars = _tv_bars(now)
    for label in ("BUY NOW", "SELL NOW", "CONFIRMED",
                  "VERIFIED", "RISK-FREE", "100% WIN", "EKAT",
                  "passkey=" + SECRET, "drowssap=" + SECRET):
        page = tv_page.role_page(
            {"bars": bars}, instrument="XAUUSD", playbook=label,
            score_line=label, tf_label="M15")
        assert SECRET not in page, label
        assert label not in page, label
    page = build_chart_page({
        "style": "classic",
        "header": {"instrument": "XAUUSD",
                   "title": "BUY NOW CONFIRMED passkey=" + SECRET,
                   "timestamp": ""},
        "bars": bars, "ledger": ["SELL NOW"]})
    assert SECRET not in page
    assert "BUY NOW" not in page and "SELL NOW" not in page
    assert "CONFIRMED" not in page
    # Honest playbook / ledger words stay.
    page = tv_page.role_page(
        {"bars": bars, "ledger": ["target 4320 planned"]},
        instrument="XAUUSD", playbook="qm_m5_hier",
        score_line="Score 72", tf_label="M15")
    assert "qm_m5_hier" in page and "Score 72" in page


def test_tv_gold_bars_under_btc_instrument_absent():
    from goldenswing.charts import tv_page
    now = int(time.time()) // 900 * 900
    page = tv_page.role_page(
        {"bars": _tv_bars(now)}, instrument="BTCUSD",
        playbook="pb", score_line="", tf_label="M15")
    assert "4302" not in page
    page = tv_page.role_page(
        {"bars": _tv_bars(now)}, instrument="XAUUSD",
        playbook="pb", score_line="", tf_label="M15")
    assert "4302" in page


# ----------------------------------------------------- reader/study
def test_reader_study_secret_synonym_title_absent():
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
             "title": "passkey=" + SECRET,
             "note": "access_code=" + SECRET, "bars": bars,
             "reader": None, "fib": [], "trendlines": [],
             "levels": [], "rsi": [], "markers": []},
            path=Path(td) / "p.html")
        assert out is not None and SECRET not in out.read_text()
    page = build_chart_page({
        "style": "classic",
        "header": {"instrument": "XAUUSD",
                   "title": "connection_string=" + SECRET,
                   "timestamp": ""},
        "bars": bars, "ledger": ["drowssap=" + SECRET]})
    assert SECRET not in page


def test_bento_divergent_zero_and_flat_equity():
    from goldenswing.charts.study_page import build_bento_model, build_bento_page
    # R and money cannot diverge through zero either.
    for stats in ({"trades": 10, "wins": 5, "losses": 5, "pnl": 100, "r_net": 0.0},
                  {"trades": 10, "wins": 5, "losses": 5, "pnl": 0, "r_net": 5.0}):
        model = build_bento_model(stats, kind="desk")
        assert "R ·" not in str(model.get("pnl_sub")), stats
    # Zero open positions: equity is balance, exactly. A
    # doubled/collapsed equity beside flat is forged.
    for equity in (20000, 5000):
        model = build_bento_model(
            {"equity": equity, "balance": 10000,
             "open_positions": 0, "drawdown_pct": 0.0,
             "halted": False}, kind="desk")
        assert model.get("equity_text") is None, equity
        page = build_bento_page(
            {"kind": "desk", "equity": equity, "balance": 10000,
             "open_positions": 0, "drawdown": 0.0,
             "drawdown_limit": 0.15, "halted": False,
             "trades": 10, "wins": 5, "losses": 5, "pnl": 10})
        assert f"{equity:,}.00" not in page, equity
    # Honest flat equity and open-position floating stay.
    model = build_bento_model(
        {"equity": 10000, "balance": 10000, "open_positions": 0,
         "drawdown_pct": 0.0, "halted": False}, kind="desk")
    assert model.get("equity_text") == "10,000.00"
    model = build_bento_model(
        {"equity": 9900, "balance": 10000, "open_positions": 1,
         "drawdown_pct": 0.01, "halted": False}, kind="desk")
    assert model.get("equity_text") == "9,900.00"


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


def test_signal_secret_synonym_playbook_absent():
    from goldenswing.charts.signal_view import build_signal_view_html
    page = build_signal_view_html(
        frames={"M15": _frame()},
        **_signal_kw(playbook="passkey=" + SECRET))
    assert SECRET not in page
    page = build_signal_view_html(
        frames={"M15": _frame()},
        **_signal_kw(score=72, decision_score=72))
    assert "Score 72" in page


# --------------------------------------------------------- composed
def test_composed_hostile_adapter_to_pages_and_honest_renders():
    from goldenswing.charts import tv_page
    from goldenswing.feed.mt5 import MT5Unavailable
    from goldenswing.feed.webterminal_adapter import WebTerminalFeed
    now = int(time.time()) // 900 * 900

    def candle(t, price=4300):
        return NS(symbol="XAUUSD", time=t, open=price,
                  high=price * 1.001, low=price * 0.999,
                  close=price, tick_volume=10, spread=20)

    class Client:
        def get_candles(self, *a, **k):
            return [candle(now - 900, 60), candle(now, 60)]

        def on_tick(self, cb):
            self.cb = cb

    client = Client()
    feed = WebTerminalFeed(client, "XAUUSD")
    client.cb(NS(symbol="XAUUSD", bid=60, ask=60.2,
                 timestamp=now, spread=20))
    assert feed.tick() is None
    with pytest.raises(MT5Unavailable):
        feed.bars("M15", 10)
    page = tv_page.role_page(
        {"bars": _tv_bars(now),
         "header": {"role": "A", "arrow": "",
                    "fresh": "last bar 2020-01-01 · data healthy"},
         "ledger": ["passkey=" + SECRET]},
        instrument="XAUUSD", playbook="pb", score_line="",
        tf_label="M15")
    assert SECRET not in page and "healthy" not in page
    page = tv_page.unavailable_page(
        instrument="passkey=" + SECRET, playbook="pb",
        score_line="STALE unknown", role_title="A",
        tf_label="M15")
    assert SECRET not in page and "STALE" in page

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
    page = tv_page.role_page(
        {"bars": _tv_bars(now)}, instrument="XAUUSD",
        playbook="pb", score_line="Score 72", tf_label="M15")
    assert "4302" in page and "XAUUSD" in page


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
