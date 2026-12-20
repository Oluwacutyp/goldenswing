"""Feed2 lane audit: feed/pump/reconnect degenerate paths.

Every defect probe-confirmed on base 46e9431, absent/refused
after: NaN reconnect storm, raising calendar killing the pump,
NaT tick redelivery, bool/junk MT5 tick, connect raising with
no retry, connected="false", NaT bars served, NaT cursor silent
stall, poll inf bars / backoff overflow / negative replay warm,
OANDA token-cache poison + NaN pricing cross-check pass +
duplicate-index gate crash + no-H1 multi crash, tick-log future
poison / NaN warehouse rows / junk day files / retain-0 wipe,
web-terminal corrupt records + out-of-order overwrite.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pandas as pd
import pytest

from goldenswing.feed import oanda
from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig, MT5Unavailable, TickPump
from goldenswing.feed.poll import FeedConfig, PollingFeed, ReplayFeed, normalize_bars
from goldenswing.feed.tick_log import TickLogger, normalize_tick_frame
from goldenswing.feed.webterminal_adapter import (
    WebTerminalFeed,
    candles_to_frame,
    tick_to_dict,
)

NOW = datetime.now(timezone.utc)
TS = int(time.time())


class _Dead:
    cfg = SimpleNamespace(tick_interval=0)

    def __init__(self):
        self.reconnects = 0

    def tick(self):
        return None

    def reconnect(self):
        self.reconnects += 1
        return True, "ok"


def _pump(feed, spins=5, **kw):
    holder = {}
    count = {"n": 0}

    def sleep(_s):
        count["n"] += 1
        if count["n"] >= spins:
            holder["p"].stop()

    holder["p"] = TickPump(feed, interval=0, sleep=sleep, **kw)
    return holder["p"]


def test_pump_nan_reconnect_after_no_storm():
    dead = _Dead()
    pump = _pump(dead, reconnect_after_sec=float("nan"),
                 market_open=lambda: True)
    assert pump.reconnect_after_sec == 120.0
    pump.run(lambda t: None)
    assert dead.reconnects == 0


def test_pump_interval_and_cap_sanitized():
    dead = _Dead()
    pump = TickPump(dead, interval=float("nan"),
                    sleep=lambda s: pump.stop(),
                    market_open=lambda: False)
    assert pump.interval == 0.25
    assert pump.run(lambda t: None) == 0
    with pytest.raises(ValueError):
        TickPump(dead, interval=0).run(
            lambda t: None, max_ticks=float("nan"))


def test_pump_raising_calendar_and_junk_tick_survive():
    pump = _pump(_Dead(), spins=3,
                 market_open=lambda: (_ for _ in ()).throw(
                     RuntimeError("cal boom")))
    assert pump.run(lambda t: None) == 0

    class NaTFeed:
        cfg = SimpleNamespace(tick_interval=0)

        def tick(self):
            return {"time": pd.NaT, "bid": 1.0, "ask": 2.0}

    got, errors = [], []
    pump = _pump(NaTFeed(), spins=3)
    assert pump.run(got.append, on_error=errors.append) == 0
    assert got == [] and len(errors) == 3


def _feed(tick):
    mt5 = SimpleNamespace(symbol_info_tick=lambda s: tick)
    return MT5Feed(MT5FeedConfig(), mt5_module=mt5)


def test_mt5_tick_degenerate_absent():
    assert _feed(SimpleNamespace(
        bid=True, ask=True, time=TS)).tick() is None
    assert _feed(SimpleNamespace(
        bid="abc", ask=2, time=TS)).tick() is None
    assert _feed(SimpleNamespace(
        bid=1, ask=2, time=1e308)).tick() is None
    tick = _feed(SimpleNamespace(
        bid=1, ask=2, time=TS, volume=float("inf"))).tick()
    assert tick["tick_volume"] == 0.0


def test_connect_raising_retries_and_false_string(monkeypatch):
    monkeypatch.setattr("goldenswing.feed.mt5.time.sleep",
                        lambda s: None)
    calls = {"n": 0}

    def init_raise(**kw):
        calls["n"] += 1
        raise RuntimeError("ipc boom")

    mt5 = SimpleNamespace(
        initialize=init_raise, shutdown=lambda: None,
        last_error=lambda: (1, "x"),
        terminal_info=lambda: SimpleNamespace(connected="false"))
    feed = MT5Feed(MT5FeedConfig(max_connect_attempts=3),
                   mt5_module=mt5)
    ok, msg = feed.connect()
    assert not ok and calls["n"] == 3 and "ipc boom" in msg

    mt5b = SimpleNamespace(
        initialize=lambda **kw: True, shutdown=lambda: None,
        last_error=lambda: (0, ""),
        terminal_info=lambda: SimpleNamespace(connected="false"),
        symbol_select=lambda s, e: True)
    feed2 = MT5Feed(MT5FeedConfig(utc_offset_hours=0),
                    mt5_module=mt5b)
    assert feed2.connect()[0] is False
    assert feed2.poll_status()["ok"] is False
    assert feed2.available() is False


def _rates_feed():
    def rec(**kw):
        base = {"time": TS - 7200, "open": 100., "high": 101.,
                "low": 99., "close": 100., "tick_volume": 5,
                "real_volume": 0, "spread": 10}
        return {**base, **kw}
    rates = [rec(), rec(time=float("nan")),
             rec(time=TS - 3600, tick_volume=float("inf"),
                 spread=float("inf"))]
    mt5 = SimpleNamespace(
        symbol_select=lambda s, e: True,
        copy_rates_from_pos=lambda *a: rates,
        TIMEFRAME_H1=16385, last_error=lambda: (0, ""))
    return MT5Feed(MT5FeedConfig(utc_offset_hours=0),
                   mt5_module=mt5)


def test_bars_corrupt_absent_and_count_refused():
    feed = _rates_feed()
    assert len(feed.bars("H1", 3)) == 1
    with pytest.raises(MT5Unavailable):
        feed.bars("H1", float("nan"))
    # NaT cursor: full window, not silent empty forever
    out = feed.fetch_new_all({"H1": pd.NaT}, tfs="H1")
    assert list(out) == ["H1"] and len(out["H1"]) == 1


def test_symbol_point_corrupt_refused():
    mt5 = SimpleNamespace(
        symbol_select=lambda s, e: True,
        symbol_info=lambda s: SimpleNamespace(
            point=float("inf"), digits="x"),
        last_error=lambda: (0, ""))
    with pytest.raises(MT5Unavailable):
        MT5Feed(MT5FeedConfig(),
                mt5_module=mt5).symbol_point_digits("XAUUSD")


def test_poll_normalize_replay_backoff():
    raw = pd.DataFrame(
        {"Open": [100., float("inf")], "High": [101, 102],
         "Low": [99, 100], "Close": [100, 101],
         "Volume": [1, float("nan")]},
        index=pd.to_datetime(["2026-01-01", "2026-01-02"],
                             utc=True))
    assert len(normalize_bars(raw)) == 1
    assert len(normalize_bars(None)) == 0
    df = pd.DataFrame(
        {"open": [1.] * 5, "high": [1.] * 5, "low": [1.] * 5,
         "close": [1.] * 5, "volume": [1.] * 5},
        index=pd.date_range("2026-01-01", periods=5, freq="h",
                            tz="UTC"))
    assert len(ReplayFeed(df, warm_bars=-2).warm_start()) == 0
    feed = PollingFeed(FeedConfig())
    feed._failures = 2000
    assert feed.poll_interval == 900.0
    assert len(feed.fetch_new("junk")) == 0
    assert feed.poll_status()["ok"] is False


def test_oanda_token_pricing_gate_multi(monkeypatch):
    monkeypatch.setattr(oanda, "_TOKEN_CACHE", "")
    monkeypatch.setattr(oanda, "_token_path",
                        lambda: __import__("pathlib").Path(
                            "/nonexistent/.oanda_token"))
    with pytest.raises(RuntimeError):
        oanda._token()
    assert not oanda._TOKEN_CACHE  # empty never cached

    monkeypatch.setattr(
        oanda, "_get",
        lambda path, params, timeout=15.0: {
            "prices": [{"bids": [{"price": "nan"}],
                        "asks": [{"price": "inf"}], "time": "t"}]})
    with pytest.raises(RuntimeError):
        oanda.fetch_pricing_mid("XAU_USD", "1")

    dup = pd.DataFrame(
        {"open": [100., 100.], "high": [101., 101.],
         "low": [99., 99.], "close": [100., 100.]},
        index=pd.to_datetime(["2026-01-01", "2026-01-01"],
                             utc=True))
    ref = pd.DataFrame(
        {"open": [100.] * 20, "high": [101.] * 20,
         "low": [99.] * 20, "close": [100.] * 20},
        index=pd.date_range("2025-12-01", periods=20, freq="D",
                            tz="UTC"))
    clean, rej, _ = oanda.sanity_gate(
        dup, ref, oanda.OandaFeedConfig())
    assert len(clean) == 1 and rej == 0

    multi = oanda.MultiOandaFeed(
        oanda.MultiOandaFeedConfig(granularities=("M5",)))
    assert len(multi.warm_start()) == 0
    assert len(multi.fetch_new(NOW)) == 0


def test_ticklog_corrupt_future_retain(tmp_path):
    logger = TickLogger(tmp_path, symbol="XAUUSDm")
    assert logger.log({"time": NOW, "bid": float("nan"),
                       "ask": 1.0}) is False
    assert logger.log({"time": NOW + timedelta(days=365),
                       "bid": 100., "ask": 101.}) is False
    assert logger.dropped_future == 1
    assert logger.log({"time": NOW, "bid": 100.,
                       "ask": 101.}) is True
    assert logger.log({"time": "2026-13-40T00:00:00+00:00",
                       "bid": 1., "ask": 2.}) is False
    logger.close()
    names = [p.name for p in tmp_path.iterdir()]
    assert names == [f"mt5_ticks_{NOW:%Y%m%d}.csv"]

    for day in ("20260101", "20260102"):
        (tmp_path / f"mt5_ticks_{day}.csv").write_text("x")
    keeper = TickLogger(tmp_path, retain_days=-5)
    assert keeper.retain_days == 30
    assert keeper.prune(today="20260102") == []
    assert len(normalize_tick_frame(pd.DataFrame(
        {"time": [NOW, NOW], "bid": [float("inf"), -1.],
         "ask": [1., 0.5], "volume": [1, 2]}), symbol="X")) == 0


def test_webterminal_corrupt_and_order():
    def candle(**kw):
        base = {"time": TS, "open": 100., "high": 101.,
                "low": 99., "close": 100., "tick_volume": 1,
                "spread": 10}
        return SimpleNamespace(**{**base, **kw})

    assert len(candles_to_frame(
        [candle(high=float("inf")),
         candle(time=TS + 3600, close=-5.)])) == 0
    with pytest.raises(ValueError):
        tick_to_dict(SimpleNamespace(
            bid=float("inf"), ask=1., timestamp=TS))

    class Client:
        def __init__(self):
            self.cb = None

        def on_tick(self, cb):
            self.cb = cb

        def get_candles(self, *a, **kw):
            return [candle()]

    client = Client()
    feed = WebTerminalFeed(client, "XAUUSDm")
    client.cb(SimpleNamespace())  # junk: never raises
    # Gold-scale prints (web10c adapter band 200-30000: a
    # 100/50 print under XAUUSDm is a foreign series now).
    client.cb(SimpleNamespace(symbol="XAUUSDm", bid=2600.,
                              ask=2601., timestamp=TS + 100))
    client.cb(SimpleNamespace(symbol="XAUUSDm", bid=2500.,
                              ask=2501., timestamp=TS))
    assert feed.tick()["bid"] == 2600.0
