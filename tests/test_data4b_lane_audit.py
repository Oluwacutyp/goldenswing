"""Data round4 slice B: feed/bars degenerate fail-closed audit.

Probed holes (all reproduced before fixing):
- MT5 poll_status stayed ok after a refresh started failing (and
  after a gap backfill failed) because only "attempted but never
  succeeded" read dead.
- MT5 ticks_range leaked ticks outside [start, end).
- A future-stamped tick passed _valid_tick and blinded TickPump
  (every real tick after it read out-of-order).
- Degenerate spread: ask = 2x bid served as a live quote on the
  MT5 / tick-log / web-terminal paths (spread <= bid was the bound).
- OANDA payloads for a different instrument/granularity were
  served as the requested series; pricing likewise.
- OANDA warm_start aliased the ATR reference frame to the caller.
- sanity_gate returned unsorted bars and an inverted-geometry
  reference inflated ATR until the gate passed anything.
- Weekend grace made an ancient (2020) bar read fresh forever on
  both polling feeds.
- drop_forming_bar on unsorted input dropped an arbitrary row.
- TickLogger wrote a sub-1e-5 price as 0.00000 (zero warehouse row).
- Web-terminal candles carrying a foreign symbol were served.
- data_health crashed on an evil tzinfo; GapTracker crashed on a
  corrupt in-memory open_gap.
"""
import time
from datetime import datetime, timedelta, timezone, tzinfo
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from goldenswing.feed import oanda, poll
from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig, MT5Unavailable, _valid_tick
from goldenswing.feed.tick_log import TickLogger, normalize_tick_frame
from goldenswing.feed.webterminal_adapter import WebTerminalFeed, tick_to_dict
from goldenswing.live.data_health import DataHealth, GapTracker, check_data_health

NOW = datetime.now(timezone.utc)


def _bar_frame(stamps, close=2600.0):
    return pd.DataFrame(
        {"open": close, "high": close + 1, "low": close - 1,
         "close": close, "volume": 1.0},
        index=pd.DatetimeIndex(stamps))


# --------------------------------------------------------------- MT5
class _FakeMT5:
    TIMEFRAME_H1 = 16385
    COPY_TICKS_ALL = 0

    def __init__(self):
        self.fail = False
        self.range_fail = False

    def terminal_info(self):
        return NS(connected=True)

    def symbol_select(self, symbol, enable):
        return True

    def copy_rates_from_pos(self, symbol, tf, pos, count):
        if self.fail:
            return None
        base = int(time.time()) // 3600 * 3600
        return [{"time": base - 3600 * i, "open": 2600.0,
                 "high": 2601.0, "low": 2599.0, "close": 2600.0,
                 "tick_volume": 1, "spread": 10}
                for i in range(5, 0, -1)]

    def copy_rates_range(self, symbol, tf, start, end):
        if self.range_fail:
            raise RuntimeError("range boom")
        return self.copy_rates_from_pos(symbol, tf, 0, 5)

    def copy_ticks_range(self, symbol, start, end, flags):
        now = int(time.time())
        return [{"time": now - 86400, "bid": 2600.0, "ask": 2600.3,
                 "volume": 1},
                {"time": now - 60, "bid": 2600.0, "ask": 2600.3,
                 "volume": 1}]

    def last_error(self):
        return "boom"


def _mt5_feed(fake=None):
    feed = MT5Feed(MT5FeedConfig(max_fetch_retries=1),
                   mt5_module=fake or _FakeMT5())
    feed._offset_calibrated = True
    feed._offset_source = "config"
    feed._offset_proven = True
    return feed


def test_mt5_poll_status_fails_after_refresh_starts_failing():
    fake = _FakeMT5()
    feed = _mt5_feed(fake)
    out = feed.fetch_new_all(tfs=("H1",))
    assert len(out["H1"]) > 0
    assert feed.poll_status()["ok"] is True
    fake.fail = True
    out = feed.fetch_new_all(tfs=("H1",))
    assert len(out["H1"]) == 0
    assert feed.poll_status()["ok"] is False


def test_mt5_poll_status_fails_after_gap_backfill_fails():
    fake = _FakeMT5()
    fake.range_fail = True
    feed = _mt5_feed(fake)
    cursor = NOW - timedelta(days=30)  # gap beyond the 500-bar cap
    feed.fetch_new_all({"H1": cursor}, tfs=("H1",))
    assert feed.poll_status()["ok"] is False


def test_mt5_ticks_range_window_is_exact():
    feed = _mt5_feed()
    # Fresh now, not module-level NOW: the fake's recent tick
    # is stamped at CALL time (now-60s), so a window ending
    # at import time excludes it once the batch has run
    # >60s past collection (battery34 batch16).
    now = datetime.now(timezone.utc)
    out = feed.ticks_range(now - timedelta(hours=1), now)
    assert len(out) == 1  # the day-old tick is outside [start, end)


def test_valid_tick_future_stamp_refused():
    future = NOW + timedelta(days=365)
    assert not _valid_tick(
        {"bid": 2600.0, "ask": 2600.3, "time": future})
    assert not _valid_tick(
        {"bid": 2600.0, "ask": 2600.3,
         "time": future.timestamp()})
    assert _valid_tick({"bid": 2600.0, "ask": 2600.3, "time": NOW})


def test_mt5_tick_degenerate_spread_refused():
    class TickMT5(_FakeMT5):
        def symbol_info_tick(self, symbol):
            return NS(bid=2600.0, ask=5200.0,
                      time=int(time.time()), volume=1,
                      volume_real=0)
    assert _mt5_feed(TickMT5()).tick() is None
    assert not _valid_tick(
        {"bid": 2600.0, "ask": 5200.0, "time": NOW})


# ------------------------------------------------------------- OANDA
def test_oanda_fetch_foreign_instrument_refused(monkeypatch):
    payload = {"instrument": "EUR_USD", "granularity": "H1",
               "candles": [{
                   "complete": True,
                   "time": (NOW - timedelta(hours=1)).isoformat(),
                   "volume": 1,
                   "mid": {"o": "1.08", "h": "1.09",
                           "l": "1.07", "c": "1.08"}}]}
    monkeypatch.setattr(oanda, "_get",
                        lambda *a, **k: payload)
    with pytest.raises(RuntimeError):
        oanda.fetch_oanda("XAU_USD", "H1", count=5)
    payload["instrument"] = "XAU_USD"
    payload["granularity"] = "M5"
    with pytest.raises(RuntimeError):
        oanda.fetch_oanda("XAU_USD", "H1", count=5)


def test_oanda_pricing_foreign_instrument_refused(monkeypatch):
    monkeypatch.setattr(oanda, "_get", lambda *a, **k: {"prices": [{
        "instrument": "EUR_USD", "time": NOW.isoformat(),
        "bids": [{"price": "1.08"}], "asks": [{"price": "1.09"}]}]})
    with pytest.raises(RuntimeError):
        oanda.fetch_pricing_mid("XAU_USD", "acct1")


def test_oanda_warm_ref_not_aliased_to_caller(monkeypatch):
    df = _bar_frame([NOW - timedelta(hours=1)])
    monkeypatch.setattr(oanda, "fetch_oanda",
                        lambda *a, **k: df.copy())
    feed = oanda.OandaFeed()
    out = feed.warm_start()
    out.iloc[0, out.columns.get_loc("close")] = 1.0
    assert feed._ref["close"].iloc[0] == 2600.0


def test_sanity_gate_sorted_and_inverted_ref_no_context():
    stamps = [NOW - timedelta(hours=1), NOW - timedelta(hours=3),
              NOW - timedelta(hours=2)]
    clean, rej, _ = oanda.sanity_gate(
        _bar_frame(stamps), None, oanda.OandaFeedConfig())
    assert list(clean.index) == sorted(clean.index)
    assert rej == 0
    ref_idx = pd.date_range(end=NOW - timedelta(hours=2),
                            periods=28, freq="h")
    ref = _bar_frame(list(ref_idx))
    # Last 14 ref rows inverted-geometry: their 1200-point
    # "range" inflated ATR until the gate waved anything past.
    ref.iloc[14:, ref.columns.get_loc("high")] = 2000.0
    ref.iloc[14:, ref.columns.get_loc("low")] = 3200.0
    cand = pd.DataFrame(
        {"open": [2600.0], "high": [2900.0], "low": [2600.0],
         "close": [2850.0], "volume": [1.0]},
        index=pd.DatetimeIndex([NOW - timedelta(hours=1)]))
    # Inverted ref rows are absent context: ATR comes from the
    # 14 sound rows and the 250-point jump is rejected, exactly
    # as against a fully sound reference.
    sound_ref = _bar_frame(list(ref_idx))
    _, rej_sound, _ = oanda.sanity_gate(
        cand, sound_ref, oanda.OandaFeedConfig())
    assert rej_sound == 1
    clean2, rej2, _ = oanda.sanity_gate(
        cand, ref, oanda.OandaFeedConfig())
    assert rej2 == 1 and len(clean2) == 0


# ------------------------------------------------- weekend grace cap
def test_poll_weekend_grace_ancient_bar_not_fresh(monkeypatch):
    feed = poll.PollingFeed()
    feed._last_poll_ok = time.time()
    feed._last_bar_time = pd.Timestamp("2020-01-01", tz="UTC")
    monkeypatch.setattr(poll, "market_closed_now",
                        lambda now=None: True)
    assert feed.poll_status()["ok"] is False


def test_oanda_weekend_grace_ancient_bar_not_fresh(monkeypatch):
    feed = oanda.OandaFeed()
    feed._last_poll_ok = time.time()
    feed._last_bar_time = pd.Timestamp("2020-01-01", tz="UTC")
    monkeypatch.setattr(oanda, "market_closed_now",
                        lambda now=None: True)
    assert feed.poll_status()["ok"] is False


def test_drop_forming_bar_unsorted_input():
    stamps = [NOW - timedelta(hours=1), NOW - timedelta(hours=5),
              NOW - timedelta(hours=3)]
    df = _bar_frame(stamps)
    df["close"] = [1.0, 2.0, 3.0]
    df["open"] = df["high"] = df["low"] = df["close"]
    out = poll.drop_forming_bar(df)
    # Sorted, newest (forming-candidate) row dropped, rest in order.
    assert out["close"].tolist() == [2.0, 3.0]
    assert list(out.index) == sorted(out.index)


# ----------------------------------------------------------- tick log
def test_ticklog_degenerate_spread_and_tiny_price(tmp_path):
    logger = TickLogger(tmp_path, symbol="XAUUSD")
    assert logger.log({"time": NOW, "bid": 2600.0, "ask": 5200.0,
                       "symbol": "XAUUSD"}) is False
    assert logger.log({"time": NOW, "bid": 1e-6, "ask": 2e-6,
                       "symbol": "XAUUSD"}) is False
    assert logger.log({"time": NOW, "bid": 2600.0, "ask": 2600.3,
                       "symbol": "XAUUSD"}) is True
    logger.close()
    df = pd.DataFrame([
        {"time": int(NOW.timestamp()) - 60, "bid": 2600.0,
         "ask": 5200.0, "volume": 1},
        {"time": int(NOW.timestamp()) - 30, "bid": 2600.0,
         "ask": 2600.3, "volume": 1}])
    out = normalize_tick_frame(df, symbol="XAUUSD")
    assert len(out) == 1
    assert out["ask"].iloc[0] == pytest.approx(2600.3)


# ------------------------------------------------------ web terminal
def test_webterminal_foreign_candle_and_degenerate_spread():
    candle = NS(time=int((NOW - timedelta(hours=2)).timestamp()),
                open=1.08, high=1.09, low=1.07, close=1.08,
                tick_volume=1, spread=1, symbol="EURUSD")

    class Client:
        def get_candles(self, *a, **k):
            return [candle]

        def on_tick(self, cb):
            self.cb = cb

    feed = WebTerminalFeed(Client(), "XAUUSD")
    with pytest.raises(MT5Unavailable):
        feed.bars("H1", 1, warn_short=False)
    with pytest.raises(ValueError):
        tick_to_dict(NS(symbol="XAUUSD", bid=2600.0, ask=5200.0,
                        timestamp=int(NOW.timestamp()), spread=1))


# -------------------------------------------------------- data health
class _EvilTz(tzinfo):
    def utcoffset(self, dt):
        raise RuntimeError("boom")

    def dst(self, dt):
        return None

    def tzname(self, dt):
        return "E"


def test_data_health_evil_tzinfo_no_crash():
    evil = datetime(2026, 12, 15, tzinfo=_EvilTz())
    assert not check_data_health(evil, NOW, NOW).healthy
    assert not check_data_health(NOW, NOW, evil).healthy


def test_gap_tracker_corrupt_inmemory_state_no_crash(tmp_path):
    tracker = GapTracker(str(tmp_path))
    tracker._state = {"open_gap": {
        "started_at": "junk", "h4_gap_bars": 1,
        "heat_at_start_pct": 1.0, "alerted": False}}
    event = tracker.update(DataHealth(True, "ok"), NOW, 0.0)
    assert event is None  # corrupt gap is absent, not a crash
    tracker._state = {"open_gap": "junk"}
    event = tracker.update(DataHealth(False, "gap", 1), NOW, 1.0)
    assert event is not None and event.kind == "started"
