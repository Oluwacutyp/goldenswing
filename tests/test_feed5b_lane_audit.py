"""Feed round5 slice B: OANDA / poll / webterminal degenerate audit.

New shapes on base 7d20c52 (feed2/3/4 + data5 already fixed):
warm-start / no-ref sanity gate served a single-print 10x poison
bar (and a first-bar poison) whole and healthy, poisoning the ATR
reference; one wide ref bar inflated mean-ATR until a 50% gap
passed; locked/huge/wide OANDA pricing served as a live mid;
misaligned H1/M15 candles and daily candles wearing monthly were
served as the requested series; divergent duplicate stamps kept
the poison print; underscore/scientific price strings parsed;
OANDA fetch_new counted an empty / all-rejected batch as success
(backoff reset, healthy); poll_status read a +30min bar fresh;
the pricing cross-check compared against a 30-day-old forming
bar; poll normalize/fetch_recent served M5/daily spacing and 10x
jumps as H1; ReplayFeed retry with the same cursor skipped a
chunk; webterminal M30 records grid-filtered to an hourly subset
served as H1, irregular daily bars served as an H1 range, a
first-bar poison anchored the frame, and a mutated tick cache
time/volume was served verbatim.
"""
from __future__ import annotations

import sys
import time
import types
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from goldenswing.feed import oanda, poll
from goldenswing.feed.mt5 import MT5Unavailable
from goldenswing.feed.webterminal_adapter import (
    WebTerminalFeed,
    candles_to_frame,
)

NOW = pd.Timestamp.now(tz="UTC").floor("h")


def _bars(prices, start=None, step="1h"):
    start = start or (NOW - pd.Timedelta(hours=len(prices)))
    idx = pd.date_range(start, periods=len(prices), freq=step,
                        tz="UTC")
    return pd.DataFrame(
        {"open": prices, "high": [p + 1 for p in prices],
         "low": [p - 1 for p in prices], "close": prices,
         "volume": [10.0] * len(prices)}, index=idx)


# ------------------------------------------------------------ OANDA gate
def test_sanity_no_ref_single_print_and_first_bar_poison():
    cfg = oanda.OandaFeedConfig()
    df = _bars([4000.0] * 20 + [40000.0] + [4000.0] * 5)
    clean, rej, _ = oanda.sanity_gate(df, None, cfg)
    assert clean["close"].max() == 4000.0 and rej == 1
    # Gradual 40%-per-bar ramp: each step inside a naive 50%
    # continuity band, absurd against the batch's own ATR.
    ramp = _bars([4000.0] * 20
                 + [4000.0 * 1.4 ** i for i in range(1, 5)])
    clean, rej, _ = oanda.sanity_gate(ramp, None, cfg)
    assert clean["close"].max() == 4000.0 and rej == 4
    # First bar poison, sustained legit level behind it.
    df = _bars([40000.0] + [4000.0] * 10)
    clean, rej, _ = oanda.sanity_gate(df, None, cfg)
    assert clean["close"].max() == 4000.0 and rej == 1
    # Wide-range bar (high 2x low) is not a gold H1 bar.
    df = _bars([4000.0] * 5)
    df.iloc[2, df.columns.get_loc("high")] = 8000.0
    clean, rej, _ = oanda.sanity_gate(df, None, cfg)
    assert len(clean) == 4 and rej == 1
    # Sustained cluster at a new level re-anchors, kept whole.
    df = _bars([4000.0] * 5 + [8000.0, 8100.0, 8200.0])
    clean, rej, _ = oanda.sanity_gate(df, None, cfg)
    assert len(clean) == 8 and rej == 0


def test_sanity_ref_wide_bar_does_not_inflate_atr():
    ref = _bars([4000.0] * 20, NOW - pd.Timedelta(hours=60))
    ref.iloc[-1, ref.columns.get_loc("high")] = 8000.0
    ref.iloc[-1, ref.columns.get_loc("low")] = 1.0
    clean, rej, _ = oanda.sanity_gate(
        _bars([6000.0]), ref, oanda.OandaFeedConfig())
    assert len(clean) == 0 and rej == 1


def test_oanda_warm_poison_not_served_or_anchored(monkeypatch):
    feed = oanda.OandaFeed(oanda.OandaFeedConfig(cross_check=False))
    monkeypatch.setattr(
        oanda, "fetch_oanda",
        lambda *a, **k: _bars([4000.0] * 20 + [40000.0]))
    warm = feed.warm_start()
    assert warm["close"].max() == 4000.0
    assert feed._ref["close"].max() == 4000.0
    # Gate rejection is loud, not healthy.
    assert feed.poll_status()["ok"] is False


def test_oanda_divergent_duplicate_stamp_absent():
    stamp = (NOW - pd.Timedelta(hours=1)).isoformat()

    def candle(close):
        return {"time": stamp, "complete": True, "volume": 1,
                "mid": {"o": str(close), "h": str(close + 1),
                        "l": str(close - 1), "c": str(close)}}

    df = oanda.normalize_oanda_candles(
        {"candles": [candle(4000), candle(4600)]})
    assert len(df) == 0  # neither print trustworthy
    df = oanda.normalize_oanda_candles(
        {"candles": [candle(4000), candle(4001)]})
    assert df["close"].tolist() == [4001.0]  # revision keeps last
    both = pd.concat([_bars([4000.0], NOW - pd.Timedelta(hours=1)),
                      _bars([4600.0], NOW - pd.Timedelta(hours=1))])
    clean, rej, _ = oanda.sanity_gate(
        both, None, oanda.OandaFeedConfig())
    assert len(clean) == 0 and rej == 2
    # Underscore / scientific price strings are not OANDA prints.
    for bad in ("4_000", "4e3"):
        c = candle(4000)
        c["mid"]["o"] = bad
        assert len(oanda.normalize_oanda_candles(
            {"candles": [c]})) == 0


def test_oanda_pricing_locked_huge_wide_refused(monkeypatch):
    stamp = datetime.now(timezone.utc).isoformat()
    for bid, ask in [("4000", "4000"), ("1e13", "10000000000001"),
                     ("4000", "4400"), ("4_000", "4000.5")]:
        monkeypatch.setattr(
            oanda, "_get",
            lambda *a, _b=bid, _a=ask, **k: {
                "prices": [{"instrument": "XAU_USD",
                            "time": stamp,
                            "bids": [{"price": _b}],
                            "asks": [{"price": _a}]}]})
        with pytest.raises(RuntimeError):
            oanda.fetch_pricing_mid("XAU_USD", "acct1")
    monkeypatch.setattr(oanda, "_get", lambda *a, **k: {
        "prices": [{"instrument": "XAU_USD", "time": stamp,
                    "bids": [{"price": "4000"}],
                    "asks": [{"price": "4000.5"}]}]})
    mid, _ = oanda.fetch_pricing_mid("XAU_USD", "acct1")
    assert mid == 4000.25


def test_oanda_fetch_alignment_and_monthly_identity(monkeypatch):
    def payload(times):
        return {"candles": [
            {"time": t.isoformat(), "complete": True, "volume": 1,
             "mid": {"o": "4000", "h": "4001", "l": "3999",
                     "c": "4000"}} for t in times]}

    misaligned = [NOW - pd.Timedelta(hours=i)
                  + pd.Timedelta(minutes=37) for i in range(5, 0, -1)]
    monkeypatch.setattr(oanda, "_get",
                        lambda *a, **k: payload(misaligned))
    with pytest.raises(RuntimeError):
        oanda.fetch_oanda("XAU_USD", "H1", count=500)
    daily = [NOW - pd.Timedelta(days=i) for i in range(5, 0, -1)]
    monkeypatch.setattr(oanda, "_get",
                        lambda *a, **k: payload(daily))
    with pytest.raises(RuntimeError):
        oanda.fetch_oanda("XAU_USD", "M", count=500)
    # Same masking shape on a fixed clock (battery42): recent
    # hourly bars wearing D1 are all still-forming daily bars,
    # so the period-elapsed filter emptied the reply before
    # the sub-period identity refusal could fire.
    hourly = [NOW - pd.Timedelta(hours=i) for i in range(5, 0, -1)]
    monkeypatch.setattr(oanda, "_get",
                        lambda *a, **k: payload(hourly))
    with pytest.raises(RuntimeError):
        oanda.fetch_oanda("XAU_USD", "D1", count=500)
    # H4 on an offset hour grid (daily-alignment) is honest.
    # (feed6r: last bar period-elapsed; a complete=True bar
    # opened 2h ago on H4 is a lying forming bar.)
    h4 = [NOW - pd.Timedelta(hours=h) for h in (17, 13, 9, 5)]
    monkeypatch.setattr(oanda, "_get", lambda *a, **k: payload(h4))
    assert len(oanda.fetch_oanda("XAU_USD", "H4", count=500)) == 4


def test_oanda_fetch_new_empty_and_rejected_not_success(monkeypatch):
    feed = oanda.OandaFeed(oanda.OandaFeedConfig(cross_check=False))
    feed._last_poll_ok = time.time() - 100
    feed._last_bar_time = NOW - pd.Timedelta(hours=1)
    feed._failures = 5
    monkeypatch.setattr(oanda, "fetch_oanda",
                        lambda *a, **k: oanda._empty_bars())
    stamp_before = feed._last_poll_ok
    out = feed.fetch_new(NOW - pd.Timedelta(hours=2))
    assert len(out) == 0
    assert feed._failures == 6
    # Success stamp not refreshed: status turns not-ok once
    # the stale-poll window passes, backoff keeps growing.
    assert feed._last_poll_ok == stamp_before
    feed._last_poll_ok = time.time() - 31 * 60
    assert feed.poll_status()["ok"] is False
    # All candidate bars rejected: no success stamp / backoff reset.
    feed._ref = _bars([4000.0] * 20, NOW - pd.Timedelta(hours=40))
    feed._failures = 4
    monkeypatch.setattr(
        oanda, "fetch_oanda",
        lambda *a, **k: _bars([9000.0] * 2,
                              NOW - pd.Timedelta(hours=2)))
    out = feed.fetch_new(NOW - pd.Timedelta(hours=3))
    assert len(out) == 0 and feed._failures == 5
    assert feed.poll_status()["ok"] is False


def test_oanda_status_future_bar_and_stale_forming_xcheck(monkeypatch):
    feed = oanda.OandaFeed(oanda.OandaFeedConfig())
    feed._last_poll_ok = time.time()
    feed._last_bar_time = (pd.Timestamp.now(tz="UTC")
                           + pd.Timedelta(minutes=30))
    assert feed.poll_status()["ok"] is False
    # Forming bar 30 days old agreeing by coincidence proves
    # nothing about the candles endpoint right now.
    feed._account_id = "acct1"
    monkeypatch.setattr(
        oanda, "fetch_pricing_mid",
        lambda *a, **k: (4000.0,
                         datetime.now(timezone.utc).isoformat()))
    monkeypatch.setattr(
        oanda, "fetch_oanda",
        lambda *a, **k: _bars([4000.0],
                              NOW - pd.Timedelta(days=30)))
    feed._cross_check()
    assert feed._xcheck_note is not None


def test_oanda_composed_fake_transport_poison_fails_closed(monkeypatch):
    # Real-shaped payload through parse -> gate -> serve -> health:
    # one poison print + one divergent duplicate among clean bars.
    times = [NOW - pd.Timedelta(hours=i) for i in range(25, 0, -1)]

    def candle(t, close):
        return {"time": t.isoformat(), "complete": True,
                "volume": 10,
                "mid": {"o": str(close), "h": str(close + 1),
                        "l": str(close - 1), "c": str(close)}}

    candles = [candle(t, 4000) for t in times]
    candles[20] = candle(times[20], 40000)
    candles.append(candle(times[10], 4600))  # divergent duplicate
    monkeypatch.setattr(oanda, "_get", lambda *a, **k: {
        "instrument": "XAU_USD", "granularity": "H1",
        "candles": candles})
    feed = oanda.OandaFeed(oanda.OandaFeedConfig(cross_check=False))
    warm = feed.warm_start()
    assert warm["close"].max() == 4000.0
    assert times[10] not in warm.index
    assert feed.poll_status()["ok"] is False  # loud, not poisoned


# ------------------------------------------------------------------ poll
def test_poll_normalize_jump_first_bar_wide_divergent():
    df = _bars([4000.0] * 5 + [40000.0] + [4000.0] * 5)
    assert poll.normalize_bars(df)["close"].max() == 4000.0
    df = _bars([40000.0] + [4000.0] * 10)
    assert poll.normalize_bars(df)["close"].max() == 4000.0
    df = _bars([4000.0] * 5)
    df.iloc[2, df.columns.get_loc("high")] = 8000.0
    assert len(poll.normalize_bars(df)) == 4
    both = pd.concat([_bars([4000.0], NOW - pd.Timedelta(hours=1)),
                      _bars([4600.0], NOW - pd.Timedelta(hours=1))])
    assert len(poll.normalize_bars(both)) == 0
    # Sustained cluster re-anchors.
    df = _bars([4000.0] * 5 + [8000.0, 8100.0, 8200.0])
    assert len(poll.normalize_bars(df)) == 8


def test_poll_fetch_recent_wrong_spacing_refused(monkeypatch):
    for step, n, start in (
            ("5min", 20, NOW - pd.Timedelta(hours=3)),
            ("1D", 10, NOW - pd.Timedelta(days=11))):
        raw = _bars([4000.0] * n, start, step=step)
        raw.columns = ["Open", "High", "Low", "Close", "Volume"]
        monkeypatch.setitem(sys.modules, "yfinance",
                            types.SimpleNamespace(
                                download=lambda *a, _r=raw,
                                **k: _r))
        with pytest.raises(ValueError):
            poll.fetch_recent("GC=F")
    raw = _bars([4000.0] * 10)
    raw.columns = ["Open", "High", "Low", "Close", "Volume"]
    monkeypatch.setitem(sys.modules, "yfinance",
                        types.SimpleNamespace(
                            download=lambda *a, **k: raw))
    assert len(poll.fetch_recent("GC=F")) == 10


def test_poll_warm_poison_not_served(monkeypatch):
    monkeypatch.setattr(
        poll, "fetch_recent",
        lambda *a, **k: _bars([4000.0] * 10 + [40000.0]
                              + [4000.0] * 3))
    import goldenswing.backtest.data as bd
    monkeypatch.setattr(
        bd, "load_gold_h1",
        lambda: _bars([4000.0] * 10, NOW - pd.Timedelta(hours=40)))
    feed = poll.PollingFeed()
    warm = feed.warm_start()
    assert warm["close"].max() == 4000.0


def test_replay_retry_same_cursor_same_chunk():
    feed = poll.ReplayFeed(
        _bars([4000.0, 4001.0, 4002.0, 4003.0]),
        warm_bars=1, chunk_bars=1)
    warm = feed.warm_start()
    first = feed.fetch_new(warm.index[-1])
    retry = feed.fetch_new(warm.index[-1])
    assert first["close"].tolist() == [4001.0]
    assert retry["close"].tolist() == [4001.0]  # not skipped
    nxt = feed.fetch_new(first.index[-1])
    assert nxt["close"].tolist() == [4002.0]


# ----------------------------------------------------------- webterminal
class _Client:
    def __init__(self, candles=()):
        self.cb = None
        self.candles = list(candles)

    def on_tick(self, cb):
        self.cb = cb

    def get_candles(self, symbol, tf, count=None,
                    from_ts=None, to_ts=None):
        return self.candles


def _candle(t, price=4000.0):
    return NS(time=t, open=price, high=price + 1, low=price - 1,
              close=price, tick_volume=10, spread=20,
              symbol="XAUUSD")


def test_webterminal_m30_wearing_h1_refused():
    base = int(time.time()) // 3600 * 3600
    recs = [_candle(base - 3600 * 5 + i * 1800) for i in range(10)]
    assert len(candles_to_frame(
        recs, timeframe="H1", expected_symbol="XAUUSD")) == 0
    feed = WebTerminalFeed(_Client(recs), "XAUUSD")
    with pytest.raises(MT5Unavailable):
        feed.bars("H1", 5)


def test_webterminal_range_irregular_daily_wearing_h1():
    base = int(time.time()) // 86400 * 86400
    times = [base - 86400 * d
             for d in (12, 11, 8, 7, 6, 3, 2, 1)]
    feed = WebTerminalFeed(
        _Client([_candle(t) for t in times]), "XAUUSD")
    with pytest.raises(MT5Unavailable):
        feed.bars_range(
            "H1",
            datetime.fromtimestamp(base - 13 * 86400,
                                   tz=timezone.utc),
            datetime.fromtimestamp(base, tz=timezone.utc))
    # Sparse-but-honest H1 (weekend gap + hourly diffs) serves.
    hbase = int(time.time()) // 3600 * 3600
    times = [hbase - 3600 * h for h in (52, 51, 50, 3, 2, 1)]
    feed = WebTerminalFeed(
        _Client([_candle(t) for t in times]), "XAUUSD")
    out = feed.bars_range(
        "H1",
        datetime.fromtimestamp(hbase - 53 * 3600,
                               tz=timezone.utc),
        datetime.fromtimestamp(hbase, tz=timezone.utc))
    assert len(out) == 6


def test_webterminal_first_bar_poison_dropped():
    base = int(time.time()) // 3600 * 3600
    recs = [_candle(base - 3600 * 6, 40000.0)] + [
        _candle(base - 3600 * (5 - i)) for i in range(5)]
    frame = candles_to_frame(recs, timeframe="H1",
                             expected_symbol="XAUUSD")
    assert frame["close"].max() == 4000.0 and len(frame) == 5


def test_webterminal_tick_cache_time_volume_revalidated():
    client = _Client()
    feed = WebTerminalFeed(client, "XAUUSD")
    client.cb(NS(symbol="XAUUSD", bid=4000.0, ask=4000.3,
                 timestamp=int(time.time()), spread=30))
    assert feed.tick()["bid"] == 4000.0
    feed._last_tick["time"] = (datetime.now(timezone.utc)
                               - timedelta(days=30))
    feed._last_tick["tick_volume"] = "junk"
    assert feed.tick() is None
