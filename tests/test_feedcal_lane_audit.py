"""Feed/calendar audit lane: defects probe-confirmed on 4319829.

News extreme titles never matched FF vocabulary; country ignored
(foreign prints paused gold); stale calendar discarded on fetch
failure; disk age reset TTL; offset stale-multiple snap poison;
connect identity unverified/false provenance; warmup cache
identity (login/offset/content/spacing/depth/future); warm merge
hole/stale; all-corrupt TF silently dead; backfill 499 miss;
poll empty crash/fresh-forever/future bars; frame_identity
resolution collision; tick-log torn tail; pump future/out-of-order
blindness + same-stamp watchdog reset; absurd quotes/mid inf.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pandas as pd
import pytest

from goldenswing.feed.mt5 import (
    MT5Feed,
    MT5FeedConfig,
    MT5Unavailable,
    TickPump,
    _valid_tick,
)
from goldenswing.feed.poll import PollingFeed, normalize_bars
from goldenswing.feed.tick_log import TickLogger
from goldenswing.frame_identity import frame_content_key
from goldenswing.live.news import NewsCalendar, _clean_events, _is_extreme

NOW = datetime.now(timezone.utc)
TS = int(time.time())


def _row(title, country, when):
    return {"title": title, "country": country, "impact": "High",
            "date": when.isoformat()}


def test_news_extreme_real_ff_titles_and_country():
    assert _is_extreme("Non-Farm Employment Change")
    assert _is_extreme("Federal Funds Rate")
    rows = [_row("CPI y/y", "GBP", NOW),
            _row("CPI m/m", "USD", NOW),
            _row("Employment Change", "NZD", NOW)]
    events = _clean_events(rows, NOW)
    assert [e.title for e in events] == ["CPI m/m"]
    assert events[0].country == "USD"


def test_news_stale_calendar_served_on_fetch_failure(tmp_path):
    cache = tmp_path / "news.json"
    cpi = NOW + timedelta(hours=2)
    cache.write_text(json.dumps({
        "ts": time.time() - 90000,  # expired disk cache
        "events": [{"title": "CPI m/m", "country": "USD",
                    "time": cpi.isoformat(), "impact": "high"}]}))
    cal = NewsCalendar(cache_path=cache,
                       fetcher=lambda u, t: (_ for _ in ()).throw(
                           RuntimeError("down")))
    state = cal.execution_state(cpi)
    assert state.paused and state.regime == "EXTREME_NEWS"


def test_news_next_extreme_not_masked_by_old_window():
    cal = NewsCalendar(fetcher=lambda u, t: [])
    base = NOW.replace(minute=0, second=0, microsecond=0)
    from goldenswing.live.news import NewsEvent
    cal._cached = [NewsEvent("CPI m/m", base),
                   NewsEvent("FOMC Statement",
                             base + timedelta(minutes=50))]
    cal._cached_mono = time.monotonic()
    nxt = cal.next_extreme_event(base + timedelta(minutes=31))
    assert nxt[0].title == "FOMC Statement"


def _feed(tick=None, **cfgkw):
    mt5 = SimpleNamespace(
        symbol_info_tick=lambda s: tick,
        account_info=lambda: SimpleNamespace(
            login=111, server="BrokerA", balance=1, equity=1,
            margin=0, margin_free=1, currency="USD",
            leverage=2000, trade_mode=0),
        terminal_info=lambda: SimpleNamespace(
            connected=True, server="BrokerA", path="/x"),
        initialize=lambda **kw: True,
        symbol_select=lambda s, b: True,
        shutdown=lambda: None,
        last_error=lambda: (0, ""))
    return MT5Feed(MT5FeedConfig(**cfgkw), mt5_module=mt5)


def test_connect_server_identity_verified():
    feed = _feed(SimpleNamespace(bid=1, ask=2, time=TS),
                 server="BrokerB-Live")
    ok, msg = feed.connect()
    assert not ok and "identity mismatch" in msg


def test_offset_stale_multiple_not_persisted(tmp_path):
    # Tick 1h stale on +3h broker snaps to +2h; unproven, and
    # tick() requires advancement proof before persisting.
    stale = SimpleNamespace(bid=3738.0, ask=3738.3,
                            time=TS - 3600 + 3 * 3600)
    feed = _feed(stale, warmup_cache_dir=str(tmp_path))
    feed._calibrate_utc_offset()
    assert feed._offset_proven is False
    feed._persist_offset()
    assert not (tmp_path / "mt5_utc_offset.json").exists()
    # Junk quote never calibrates.
    feed2 = _feed(SimpleNamespace(bid=0, ask=0, time=TS + 10800))
    feed2._calibrate_utc_offset()
    assert feed2._offset_source != "tick"


def test_tick_absurd_quote_and_mid():
    assert _feed(SimpleNamespace(
        bid=1.0, ask=1e9, time=TS)).tick() is None
    tick = _feed(SimpleNamespace(
        bid=1e308, ask=1e308, time=TS)).tick()
    assert tick is None or tick["mid"] == 1e308
    assert not _valid_tick({"time": 1e308, "bid": 1, "ask": 2})
    assert not _valid_tick({"time": TS, "bid": 1, "ask": 1e9})


def test_bars_all_corrupt_is_failure():
    rates = [{"time": TS, "open": float("nan"), "high": 1,
              "low": 1, "close": 1, "tick_volume": 1}]
    feed = _feed()
    feed._injected.copy_rates_from_pos = lambda *a: rates
    feed._injected.TIMEFRAME_H1 = 16385
    feed.cfg.max_fetch_retries = 1
    with pytest.raises(MT5Unavailable):
        feed.bars("H1", 10)
    assert feed.poll_status()["ok"] is True  # not attempted via fetch_new_all


def test_poll_empty_not_fresh_and_no_crash(monkeypatch):
    feed = PollingFeed()
    monkeypatch.setattr(
        "goldenswing.feed.poll.fetch_recent",
        lambda *a: normalize_bars(pd.DataFrame()))
    out = feed.fetch_new(pd.Timestamp(NOW))
    assert len(out) == 0
    assert isinstance(out.index, pd.DatetimeIndex)
    assert feed.poll_status()["ok"] is False


def test_frame_identity_resolution():
    cols = {"open": [1.0], "high": [1.0], "low": [1.0],
            "close": [1.0]}
    a = pd.DataFrame(cols, index=pd.DatetimeIndex(
        ["2023-11-14 22:13:20"], tz="UTC").as_unit("s"))
    b = pd.DataFrame(cols, index=pd.DatetimeIndex(
        ["1970-01-01 00:00:01.700"], tz="UTC"))
    assert frame_content_key(a) != frame_content_key(b)


def test_ticklog_torn_tail_truncated(tmp_path):
    logger = TickLogger(tmp_path, symbol="XAUUSD")
    assert logger.log({"time": NOW, "bid": 100., "ask": 101.,
                       "symbol": "XAUUSD"})
    logger.close()
    path = next(tmp_path.glob("*.csv"))
    with path.open("a") as fh:
        fh.write("XAUUSD,partial-torn-row")
    logger2 = TickLogger(tmp_path, symbol="XAUUSD")
    assert logger2.log({"time": NOW + timedelta(seconds=5),
                        "bid": 100., "ask": 101.,
                        "symbol": "XAUUSD"})
    logger2.close()
    text = path.read_text()
    assert "partial-torn-row" not in text
    assert text.count("100.00000") == 2


def test_pump_out_of_order_watchdog_and_same_stamp():
    stamps = [TS + 299] + [TS] * 30
    class Feed:
        cfg = SimpleNamespace(tick_interval=0)
        def __init__(self):
            self.i = 0
            self.reconnects = 0
        def tick(self):
            s = stamps[min(self.i, len(stamps) - 1)]
            self.i += 1
            return {"time": datetime.fromtimestamp(
                        s, tz=timezone.utc),
                    "bid": 100.0 + (self.i % 2), "ask": 102.0}
        def reconnect(self):
            self.reconnects += 1
            return True, "ok"
    feed = Feed()
    clock = {"t": 0.0}
    holder = {}
    def sleep(_s):
        clock["t"] += 10.0
        if clock["t"] > 300:
            holder["p"].stop()
    holder["p"] = TickPump(
        feed, interval=0, sleep=sleep,
        clock=lambda: clock["t"], market_open=lambda: True,
        reconnect_after_sec=120.0)
    holder["p"].run(lambda t: None)
    assert feed.reconnects >= 1
