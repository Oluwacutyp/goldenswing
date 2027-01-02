"""Data5 slice B audit: feed degenerate fail-open shapes.

Sanity-gate ratchet on rejected bars, wrong-granularity/spacing
series served under the requested name, foreign-symbol prints
relabeled as the feed's own, splice gaps and interior backfill
holes read healthy, future ticks blinding the pump/web-terminal,
single-print jumps after a short silence, locked (zero-spread)
quotes served live, evil-tzinfo crashes, and mutated health
state crashing or reading healthy forever.
"""
from __future__ import annotations

import sys
import time
import types
from datetime import datetime, timedelta, timezone, tzinfo
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from goldenswing.feed import oanda, poll
from goldenswing.feed.mt5 import (
    MT5Feed,
    MT5FeedConfig,
    MT5Unavailable,
    TickPump,
    _valid_tick,
)
from goldenswing.feed.tick_log import TickLogger, export_tick_history
from goldenswing.feed.webterminal_adapter import WebTerminalFeed

NOW = datetime.now(timezone.utc)
TS = int(time.time())


def _bars(n=10, period_s=3600, end_age_s=3600, price=4000.0):
    end = pd.Timestamp(NOW).floor("h") - pd.Timedelta(
        seconds=end_age_s)
    idx = pd.date_range(end=end, periods=n,
                        freq=pd.Timedelta(seconds=period_s))
    return pd.DataFrame(
        {"open": price, "high": price + 5, "low": price - 5,
         "close": price + 1, "volume": 10.0}, index=idx)


# ------------------------------------------------------------- OANDA
def test_sanity_gate_rejected_cluster_does_not_ratchet():
    ref = _bars(20)
    poison = _bars(3, end_age_s=0, price=9000.0)
    clean, rej, _ = oanda.sanity_gate(
        poison, ref, oanda.OandaFeedConfig())
    # The first poison bar was rejected, then the gate's
    # previous-close ratcheted onto it and waved the rest of
    # the cluster through as a "new level".
    assert len(clean) == 0 and rej == 3


def test_sanity_gate_future_ref_is_no_context():
    ref = _bars(20, end_age_s=-30 * 86400, price=9000.0)
    clean, rej, _ = oanda.sanity_gate(
        _bars(3), ref, oanda.OandaFeedConfig())
    # A future-stamped reference is lookahead/corrupt context:
    # it must not reject the legitimate series (nor anchor it).
    assert len(clean) == 3 and rej == 0
    # Non-datetime-index ref is likewise no context, not a
    # shuffled ATR.
    ref2 = _bars(20, price=9000.0)
    ref2.index = range(20)
    clean, rej, _ = oanda.sanity_gate(
        _bars(3), ref2.iloc[::-1], oanda.OandaFeedConfig())
    assert len(clean) == 3 and rej == 0


def test_oanda_granularity_and_spacing_identity(monkeypatch):
    monkeypatch.setattr(oanda, "_get",
                        lambda *a, **k: {"candles": []})
    for gran in ("XYZ", "", "h1", "H1 "):
        with pytest.raises((TypeError, ValueError, RuntimeError)):
            oanda.fetch_oanda("XAU_USD", gran)
    assert oanda.OandaFeedConfig(
        granularity="XYZ").granularity == "H1"

    def payload(period_s, n=20):
        end = pd.Timestamp(NOW).floor("h") - pd.Timedelta(hours=1)
        stamps = pd.date_range(
            end=end, periods=n,
            freq=pd.Timedelta(seconds=period_s))
        return {"candles": [{
            "complete": True, "time": t.isoformat(), "volume": 1,
            "mid": {"o": "4000", "h": "4005", "l": "3995",
                    "c": "4001"}} for t in stamps]}

    # M5-spaced candles with no granularity field were served
    # as the requested H1 series.
    monkeypatch.setattr(oanda, "_get",
                        lambda *a, **k: payload(300))
    with pytest.raises(RuntimeError):
        oanda.fetch_oanda("XAU_USD", "H1", count=20)
    monkeypatch.setattr(oanda, "_get",
                        lambda *a, **k: payload(3600))
    assert len(oanda.fetch_oanda("XAU_USD", "H1", count=20)) == 20


def test_oanda_candle_date_only_and_complete_only_junk():
    payload = {"candles": [{
        "complete": True, "time": NOW.strftime("%Y-%m-%d"),
        "volume": 1,
        "mid": {"o": "4000", "h": "4005", "l": "3995",
                "c": "4001"}}]}
    # A date is not an instant: midnight is never guessed.
    assert len(oanda.normalize_oanda_candles(payload)) == 0
    payload["candles"][0].update(
        complete=False, time=NOW.isoformat())
    # Only an explicit False admits the forming bar; junk
    # falsy values must not enable lookahead.
    assert len(oanda.normalize_oanda_candles(
        payload, complete_only=0)) == 0
    assert len(oanda.normalize_oanda_candles(
        payload, complete_only=False)) == 1


def test_oanda_rejected_stamp_and_mutated_state(monkeypatch):
    feed = oanda.OandaFeed(oanda.OandaFeedConfig(
        cross_check=False))
    feed._ref = _bars(20)
    poison = _bars(2, end_age_s=0, price=9000.0)
    monkeypatch.setattr(oanda, "fetch_oanda",
                        lambda *a, **k: poison.copy())
    out = feed.fetch_new(
        poison.index[0] - pd.Timedelta(hours=1))
    assert len(out) == 0
    # The rejected bars' stamp must not advance freshness:
    # after the cursor moves past them the feed read healthy
    # on a bar it never delivered.
    assert feed._last_bar_time is None
    assert feed.poll_status()["ok"] is False
    # Mutated failure counter must not crash the loop.
    feed._failures = "junk"
    feed._note_failure("x")
    assert feed._failures == 1


def test_oanda_cross_check_mutated_junk_still_runs(monkeypatch):
    feed = oanda.OandaFeed(oanda.OandaFeedConfig(
        cross_check=True))
    feed.cfg.cross_check = "false"  # mutated after construction
    called = []
    feed._cross_check = lambda: called.append(1)
    monkeypatch.setattr(oanda, "fetch_oanda",
                        lambda *a, **k: _bars(5))
    feed.fetch_new(_bars(5).index[0] - pd.Timedelta(hours=1))
    # Only an explicit False disables the cross-check; junk
    # must fail closed (check runs), never silently off.
    assert called == [1]


def test_oanda_cross_check_stale_pricing_stamp(monkeypatch):
    feed = oanda.OandaFeed()
    feed._account_id = "acct1"
    monkeypatch.setattr(
        oanda, "fetch_pricing_mid",
        lambda *a, **k: (4000.0, "2020-01-01T00:00:00Z"))
    monkeypatch.setattr(oanda, "fetch_oanda",
                        lambda *a, **k: _bars(2, end_age_s=0))
    feed._cross_check()
    # A years-old pricing stamp is not "right now" evidence,
    # even when its price happens to agree.
    assert feed._xcheck_note is not None


# -------------------------------------------------------------- poll
def test_poll_fetch_recent_foreign_ticker_refused(monkeypatch):
    raw = _bars(5)
    raw.columns = pd.MultiIndex.from_tuples([
        ("Open", "EURUSD"), ("High", "EURUSD"),
        ("Low", "EURUSD"), ("Close", "EURUSD"),
        ("Volume", "EURUSD")])
    monkeypatch.setitem(sys.modules, "yfinance",
                        types.SimpleNamespace(
                            download=lambda *a, **k: raw))
    with pytest.raises(ValueError):
        poll.fetch_recent("GC=F")
    raw.columns = pd.MultiIndex.from_tuples([
        ("Open", "GC=F"), ("High", "GC=F"), ("Low", "GC=F"),
        ("Close", "GC=F"), ("Volume", "GC=F")])
    assert len(poll.fetch_recent("GC=F")) == 5


def test_poll_interval_identity_and_replay_empty():
    # PollingFeed is the H1 feed: a 5m/junk interval silently
    # served a different clock under the H1 name.
    assert poll.FeedConfig(interval="5m").interval == "1h"
    assert poll.FeedConfig(interval="junk").interval == "1h"
    assert poll.FeedConfig(interval="60m").interval == "1h"
    replay = poll.ReplayFeed(pd.DataFrame())
    assert replay.poll_status()["ok"] is False
    feed = poll.PollingFeed()
    feed._last_bar_time = "junk"  # mutated health state
    feed._note_success(_bars(2))
    assert feed._last_bar_time == _bars(2).index[-1]


# --------------------------------------------------------------- MT5
class FakeMT5:
    TIMEFRAME_M1 = 1
    TIMEFRAME_M5 = 5
    TIMEFRAME_M15 = 15
    TIMEFRAME_H1 = 16385
    TIMEFRAME_H4 = 16388
    TIMEFRAME_D1 = 16408
    TIMEFRAME_W1 = 32769
    TIMEFRAME_MN1 = 49153
    COPY_TICKS_ALL = 0
    ORDER_TYPE_BUY = 0
    ORDER_TYPE_SELL = 1

    def __init__(self, symbols=("XAUUSD", "EURUSD")):
        self.symbols = list(symbols)
        base = TS // 3600 * 3600
        self.rates = [{
            "time": base - (5 - i) * 3600, "open": 4000.0,
            "high": 4005.0, "low": 3995.0, "close": 4001.0,
            "tick_volume": 10, "real_volume": 0, "spread": 24}
            for i in range(5)]
        self.range_rows = []
        self.tick = NS(bid=4000.0, ask=4000.3, time=TS,
                       volume=1, volume_real=0)
        self.info = NS(point=0.001, digits=3, trade_mode=4)
        self.positions = []
        self.margin = -1.0

    def initialize(self, **kw):
        return True

    def shutdown(self):
        pass

    def terminal_info(self):
        return NS(connected=True, server="Srv")

    def account_info(self):
        return NS(login=42, server="Srv", balance=100.0,
                  equity=100.0, margin=self.margin,
                  margin_free=100.0, currency="USD",
                  leverage=500, trade_mode=0)

    def symbol_select(self, symbol, enable):
        return symbol in self.symbols

    def symbols_get(self):
        return [NS(name=s) for s in self.symbols]

    def symbol_info(self, symbol):
        return self.info if symbol in self.symbols else None

    def symbol_info_tick(self, symbol):
        return self.tick

    def copy_rates_from_pos(self, symbol, tf, pos, count):
        return self.rates

    def copy_rates_range(self, symbol, tf, start, end):
        return [r for r in self.range_rows
                if start.timestamp() <= r["time"]
                < end.timestamp()]

    def copy_ticks_range(self, symbol, start, end, flags):
        return []

    def positions_get(self, symbol=None):
        return self.positions

    def order_calc_margin(self, order_type, symbol, vol, px):
        return 10.0

    def last_error(self):
        return (0, "ok")


def _feed(fake=None, **kw):
    kw.setdefault("granularities", ("H1",))
    kw.setdefault("macro_tfs", ())
    kw.setdefault("max_fetch_retries", 1)
    kw.setdefault("max_connect_attempts", 1)
    return MT5Feed(MT5FeedConfig(**kw),
                   mt5_module=fake or FakeMT5())


def test_mt5_foreign_symbol_identity_everywhere():
    fake = FakeMT5()
    fake.tick = NS(bid=1.1, ask=1.1002, time=TS, volume=1,
                   volume_real=0, symbol="EURUSD")
    assert _feed(fake).tick() is None
    fake = FakeMT5()
    for row in fake.rates:
        row["symbol"] = "EURUSD"
    with pytest.raises(MT5Unavailable):
        _feed(fake).bars("H1", 5)
    fake = FakeMT5()
    fake.info = NS(point=0.001, digits=3, trade_mode=4,
                   name="EURUSD")
    feed = _feed(fake)
    assert feed.market_open()[0] is False
    with pytest.raises(MT5Unavailable):
        feed.symbol_point_digits("XAUUSD")
    fake = FakeMT5()
    fake.positions = [NS(
        ticket=1, type=0, volume=0.1, price_open=1.1,
        symbol="EURUSD", sl=0, tp=0, magic=0, comment="",
        time=TS)]
    with pytest.raises(MT5Unavailable):
        _feed(fake).open_positions("XAUUSD")


def test_mt5_connect_foreign_nonexplicit_detects_gold():
    feed = _feed(FakeMT5(), symbol="EURUSD",
                 symbol_explicit=False)
    ok, _msg = feed.connect()
    # A non-explicit foreign symbol that merely exists on the
    # terminal must not become the gold feed.
    assert ok is True and feed.cfg.symbol == "XAUUSD"


def test_mt5_splice_gap_and_backfill_interior_hole():
    fake = FakeMT5()
    feed = _feed(fake)
    splice = pd.concat([_bars(10, end_age_s=40 * 86400),
                        _bars(10)])
    assert feed._frame_shape_error("H1", splice, NOW) is not None
    # Composed warmup: spliced history must not warm healthy.
    base = TS // 3600 * 3600
    rows = []
    for start in (base - 40 * 86400 - 9 * 3600, base - 9 * 3600):
        rows += [{
            "time": start + i * 3600, "open": 4000.0,
            "high": 4005.0, "low": 3995.0, "close": 4001.0,
            "tick_volume": 10, "real_volume": 0, "spread": 24}
            for i in range(10)]
    fake.rates = rows
    feed.cfg.warm_bars = {"H1": 19}
    assert len(feed.warm_one("H1")) == 0
    assert feed.poll_status()["ok"] is False
    # Interior backfill hole: first/last chunks present, a
    # month missing in the middle read healthy.
    fake = FakeMT5()
    feed = _feed(fake, granularities=("M5",))
    base5 = TS // 300 * 300

    def rows5(start, end):
        return [{
            "time": t, "open": 4000.0, "high": 4005.0,
            "low": 3995.0, "close": 4001.0, "tick_volume": 10,
            "real_volume": 0, "spread": 24}
            for t in range(start, end, 300)]

    fake.rates = rows5(base5 - 499 * 300, base5 + 300)
    fake.range_rows = (
        rows5(base5 - 80 * 86400, base5 - 78 * 86400)
        + rows5(base5 - 4 * 86400, base5 - 499 * 300))
    cursor = pd.Timestamp(base5 - 80 * 86400, unit="s", tz="UTC")
    feed.fetch_new_all({"M5": cursor}, tfs=("M5",))
    assert feed._tf_errors.get("M5")
    assert feed.poll_status()["ok"] is False


def test_mt5_poll_status_future_stamp_and_no_bar():
    feed = _feed(FakeMT5())
    feed._tf_attempted = {"H1"}
    feed._tf_last_ok = {"H1": time.monotonic() + 10 * 86400}
    feed._tf_last_bar = {"H1": pd.Timestamp(NOW)}
    assert feed.poll_status()["ok"] is False
    feed._tf_last_ok = {"H1": time.monotonic()}
    feed._tf_last_bar = {}
    # A success stamp with no bar evidence is not healthy.
    assert feed.poll_status()["ok"] is False


class _EvilTZ(tzinfo):
    def utcoffset(self, dt):
        raise RuntimeError("evil offset")

    def tzname(self, dt):
        raise RuntimeError("evil name")

    def dst(self, dt):
        raise RuntimeError("evil dst")


def test_mt5_evil_tz_and_closed_bar_close_junk():
    feed = _feed(FakeMT5())
    evil = datetime(2026, 1, 1, tzinfo=_EvilTZ())
    assert len(feed.bars_range("H1", evil, NOW)) == 0
    assert len(feed.ticks_range(evil, NOW)) == 0
    for junk in (1767225600, 1767225600.0, "2026-01-01", True):
        with pytest.raises(ValueError):
            MT5Feed.closed_bar_close("H1", junk)


def test_mt5_exact_consts_and_account_margin():
    fake = FakeMT5()
    fake.ORDER_TYPE_BUY = 999
    assert _feed(fake).order_margin(
        volume=0.1, price=4000.0, direction=1) is None
    fake = FakeMT5()  # margin = -1.0: impossible account state
    with pytest.raises(MT5Unavailable):
        _feed(fake).account_state()


def test_mt5_locked_quote_and_future_tick_blinding():
    fake = FakeMT5()
    fake.tick = NS(bid=4000.0, ask=4000.0, time=TS, volume=1,
                   volume_real=0)
    # Locked bid==ask: zero spread passes every friction gate
    # and orders on a quote that cannot fill.
    assert _feed(fake).tick() is None
    assert not _valid_tick(
        {"bid": 4000.0, "ask": 4000.0, "time": NOW})

    class PumpFeed:
        cfg = NS(symbol="XAUUSD", tick_interval=0)

        def __init__(self, ticks):
            self.ticks = list(ticks)

        def tick(self):
            return self.ticks.pop(0) if self.ticks else None

        def reconnect(self):
            return True, "ok"

    def tick_at(when, bid):
        return {"symbol": "XAUUSD", "bid": bid,
                "ask": bid + 0.3, "mid": bid + 0.15,
                "spread": 0.3, "time": when,
                "tick_volume": 1, "real_volume": 0}

    future = tick_at(NOW + timedelta(days=365), 4000.0)
    real = tick_at(NOW, 4001.0)
    got = []
    pump = TickPump(PumpFeed([future, real]), interval=0,
                    market_open=lambda: True,
                    sleep=lambda s: None)
    # A beyond-skew future print never delivers or blinds
    # the pump to the real tick behind it.
    assert pump.run(got.append, max_ticks=1) == 1
    assert got[0]["bid"] == 4001.0


# ------------------------------------------------------- web terminal
class _Client:
    def __init__(self):
        self.cb = None
        self.candles = []

    def on_tick(self, cb):
        self.cb = cb

    def get_candles(self, symbol, tf, count=None,
                    from_ts=None, to_ts=None):
        return self.candles


def _wt_tick(when_s, bid=4000.0):
    return NS(symbol="XAUUSD", bid=bid, ask=bid + 0.3,
              timestamp=when_s, spread=30)


def test_webterminal_future_jump_and_mutated_cache():
    # Battery92: TS/NOW are import-time stamps; under a
    # full battery the test runs minutes after collection
    # and TS+300 stops being a future print.  Re-stamp at
    # test time — every assertion below is unchanged.
    TS = int(time.time())
    NOW = datetime.now(timezone.utc)
    client = _Client()
    feed = WebTerminalFeed(client, "XAUUSD")
    client.cb(_wt_tick(TS + 300))
    assert feed.tick() is None  # beyond-skew future print
    client.cb(_wt_tick(TS, bid=4001.0))
    assert feed.tick()["bid"] == 4001.0
    # Single-print jump 11s after the last print: the old
    # 10s window let it straight through as a live quote.
    client = _Client()
    feed = WebTerminalFeed(client, "XAUUSD")
    client.cb(_wt_tick(TS - 20))
    client.cb(_wt_tick(TS - 9, bid=6000.0))
    assert feed.tick()["bid"] == 4000.0
    client.cb(_wt_tick(TS - 8, bid=6000.0))
    client.cb(_wt_tick(TS - 7, bid=6000.0))
    assert feed.tick()["bid"] == 6000.0  # sustained cluster
    # Mutated cache: degenerate/future quote never served.
    feed._last_tick = {"bid": 4000.0, "ask": 3000.0,
                       "mid": 3500.0, "spread": -1000.0,
                       "time": NOW, "tick_volume": 0,
                       "real_volume": 0}
    feed._last_tick_ts = NOW + timedelta(days=1)
    feed._last_tick_received = time.monotonic()
    assert feed.tick() is None


def test_webterminal_wrong_tf_series_refused():
    client = _Client()
    feed = WebTerminalFeed(client, "XAUUSD")
    base = TS // 86400 * 86400
    client.candles = [NS(
        time=base - i * 86400, open=4000.0, high=4005.0,
        low=3995.0, close=4001.0, tick_volume=10, spread=24)
        for i in range(5, 0, -1)]
    # Regular daily spacing wearing an H1 range request.
    with pytest.raises(MT5Unavailable):
        feed.bars_range(
            "H1",
            datetime.fromtimestamp(base - 6 * 86400,
                                   tz=timezone.utc),
            datetime.fromtimestamp(base + 86400,
                                   tz=timezone.utc))
    # M5 records for an H1 request: the grid filter silently
    # kept an hourly subset and served it as H1 history.
    base_h = TS // 3600 * 3600
    client.candles = [NS(
        time=base_h - i * 300, open=4000.0, high=4005.0,
        low=3995.0, close=4001.0, tick_volume=10, spread=24)
        for i in range(60, 0, -1)]
    with pytest.raises(MT5Unavailable):
        feed.bars("H1", 60)


# ------------------------------------------------------------ tick log
def test_ticklog_explicit_empty_symbol_and_seed(tmp_path):
    logger = TickLogger(tmp_path, symbol="XAUUSD")
    # An explicit empty label is a foreign/unattributable
    # print, distinct from a missing symbol field.
    assert logger.log({"time": NOW, "bid": 4000.0,
                       "ask": 4000.3, "symbol": ""}) is False
    assert logger.dropped_foreign == 1
    logger.close()
    day = NOW.strftime("%Y%m%d")
    path = tmp_path / f"mt5_ticks_{day}.csv"
    path.write_text(
        "symbol,time,bid,ask,tick_volume,real_volume,spread\n"
        f",{NOW.isoformat()},4000.00000,4000.30000,1,0,0.30000\n")
    logger = TickLogger(tmp_path, symbol="XAUUSD")
    # The unlabeled stored row must not seed the tail (order
    # cannot be judged against an unattributable series).
    assert logger.log({"time": NOW + timedelta(seconds=1),
                       "bid": 4000.0, "ask": 4000.3,
                       "symbol": "XAUUSD"}) is False
    logger.close()
    with pytest.raises(ValueError):
        export_tick_history(
            NS(ticks_range=lambda a, b: pd.DataFrame()),
            NOW - timedelta(hours=1), NOW, tmp_path)
