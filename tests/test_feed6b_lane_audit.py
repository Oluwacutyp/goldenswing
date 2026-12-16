"""Feed round6 slice B audit: feed adapters/pollers/tick/warmup.

New shapes on base 099ac81 (feed2/3/4/5 + data5 already fixed):
MT5 clean floor kept a provisional first-bar poison and a
divergent duplicate print, off-grid (:37) bars warmed healthy,
bars_range served all-corrupt replies as empty success and
H4-spaced bars as an H1 range, ticks_range exported jump and
divergent same-stamp prints; warmup-cache/offset predictable
tmp names were symlink write-throughs and a FIFO cache hung
the load; a lying float subclass (__float__ override) was
served at its lied value; OANDA/poll gold feeds accepted a
foreign instrument/symbol in config (and by mutation) and
relabeled it gold; spliced ancient+recent series warmed
healthy and a fetch_new backfill hole counted success; a
thin OANDA warm read healthy; a mutated sanity multiple
disabled the gate and fractional volume passed it; halted
(tradeable=false) / future-stamped OANDA pricing served as a
live mid; poll normalize kept off-grid/microsecond stamps
and a foreign MultiIndex ticker; ReplayFeed with zero warm
bars read healthy; webterminal divergent duplicates kept
whichever print came first; the tick warehouse stored
locked bid==ask rows, seeded from a non-monotonic file and
appended an inversion, and wrote through a symlinked
directory.
"""
from __future__ import annotations

import json
import os
import signal
import sys
import time
import types
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from goldenswing.feed import oanda, poll
from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig, MT5Unavailable
from goldenswing.feed.tick_log import TickLogger, normalize_tick_frame
from goldenswing.feed.webterminal_adapter import candles_to_frame

NOW = pd.Timestamp.now(tz="UTC").floor("h")
TS = int(time.time())


def _bars(prices, start=None, step="1h"):
    start = start or (NOW - pd.Timedelta(hours=len(prices)))
    idx = pd.date_range(start, periods=len(prices), freq=step,
                        tz="UTC")
    return pd.DataFrame(
        {"open": prices, "high": [p + 1 for p in prices],
         "low": [p - 1 for p in prices], "close": prices,
         "volume": [10.0] * len(prices),
         "real_volume": [0] * len(prices),
         "spread": [24] * len(prices)}, index=idx)


class FakeMT5:
    TIMEFRAME_M1 = 1
    TIMEFRAME_M5 = 5
    TIMEFRAME_M15 = 15
    TIMEFRAME_M30 = 30
    TIMEFRAME_H1 = 16385
    TIMEFRAME_H4 = 16388
    TIMEFRAME_D1 = 16408
    TIMEFRAME_W1 = 32769
    TIMEFRAME_MN1 = 49153
    COPY_TICKS_ALL = 0

    def __init__(self):
        self.rates = []
        self.range_rates = []
        self.ticks = []
        self.tick = NS(bid=4000.0, ask=4000.3, time=TS,
                       time_msc=TS * 1000, volume=1, volume_real=0)
        self.selected = []

    def initialize(self, **kw):
        return True

    def shutdown(self):
        pass

    def terminal_info(self):
        return NS(connected=True, server="S")

    def account_info(self):
        return NS(login=123, server="S", balance=1.0, equity=1.0,
                  margin=0.0, margin_free=1.0, currency="USD",
                  leverage=100, trade_mode=0)

    def symbol_select(self, symbol, flag):
        self.selected.append(symbol)
        return True

    def symbols_get(self):
        return [NS(name="XAUUSD")]

    def symbol_info(self, symbol):
        return NS(point=0.01, digits=2, trade_mode=4,
                  visible=True, select=True, name=symbol)

    def symbol_info_tick(self, symbol):
        return self.tick

    def copy_rates_from_pos(self, symbol, tf, pos, count):
        return list(self.rates)

    def copy_rates_range(self, symbol, tf, start, end):
        return list(self.range_rates)

    def copy_ticks_range(self, symbol, start, end, flags):
        return list(self.ticks)

    def last_error(self):
        return (0, "ok")


def _rates(n=10, *, start=None, period=3600, price=4000.0):
    last = start or (TS // period * period - period)
    return [{"time": last - (n - 1 - i) * period,
             "open": price, "high": price + 5, "low": price - 5,
             "close": price + 1, "tick_volume": 10,
             "real_volume": 0, "spread": 24} for i in range(n)]


# --------------------------------------------------------------- MT5 bars
def test_mt5_clean_provisional_head_and_divergent_duplicate():
    clean = MT5Feed._clean_bars(_bars([40000.0] + [4000.0] * 10))
    assert clean["close"].max() == 4000.0 and len(clean) == 10
    # Two-bar provisional head divergent from the sustained level.
    clean = MT5Feed._clean_bars(
        _bars([40000.0, 40100.0] + [4000.0] * 10))
    assert clean["close"].max() == 4000.0 and len(clean) == 10
    # Divergent duplicate open: neither print is trustworthy,
    # whichever order they arrive in.
    df = _bars([4000.0] * 6)
    dup = df.iloc[[2]].copy()
    dup[["open", "high", "low", "close"]] = [4600, 4601, 4599, 4600]
    for frame in (pd.concat([df, dup]), pd.concat([dup, df])):
        clean = MT5Feed._clean_bars(
            frame.sort_index(kind="mergesort"))
        assert 4600.0 not in clean["close"].tolist()
        assert df.index[2] not in clean.index
        assert len(clean) == 5
    # A small revision still wins (terminal re-send); a sustained
    # cluster at a new level still re-anchors whole.
    dup[["open", "high", "low", "close"]] = [4001, 4002, 4000, 4001]
    clean = MT5Feed._clean_bars(
        pd.concat([df, dup]).sort_index(kind="mergesort"))
    assert clean.loc[df.index[2], "close"] == 4001.0
    clean = MT5Feed._clean_bars(_bars([4000.0] * 5 + [8000.0] * 3))
    assert len(clean) == 8


def test_mt5_off_grid_shape_and_range_refusals():
    feed = MT5Feed(mt5_module=FakeMT5())
    off = _bars([4000.0] * 10,
                NOW - pd.Timedelta(hours=10)
                + pd.Timedelta(minutes=37))
    assert feed._frame_shape_error(
        "H1", off, datetime.now(timezone.utc)) is not None
    # Half-hour broker offset stamps (:30) are honest H1 opens.
    half = _bars([4000.0] * 10,
                 NOW - pd.Timedelta(hours=10)
                 + pd.Timedelta(minutes=30))
    assert feed._frame_shape_error(
        "H1", half, datetime.now(timezone.utc)) is None

    fake = FakeMT5()
    feed = MT5Feed(mt5_module=fake)
    end = datetime.now(timezone.utc)
    # All-corrupt range reply is loud, never empty success.
    fake.range_rates = [
        {**row, "open": -1, "high": -1, "low": -1, "close": -1}
        for row in _rates(5)]
    with pytest.raises(MT5Unavailable):
        feed.bars_range("H1", end - timedelta(hours=10), end)
    # H4-spaced bars wearing an H1 range request.
    fake.range_rates = _rates(3, period=4 * 3600)
    with pytest.raises(MT5Unavailable):
        feed.bars_range("H1", end - timedelta(hours=20), end)
    # Off-grid range bars.
    fake.range_rates = [
        {**row, "time": row["time"] + 37 * 60}
        for row in _rates(5)]
    with pytest.raises(MT5Unavailable):
        feed.bars_range("H1", end - timedelta(hours=10), end)
    # Honest sparse range (weekend gap beside hourly diffs) and
    # a genuinely empty reply still serve.
    rows = _rates(10)
    fake.range_rates = rows[:5] + rows[7:]
    assert len(feed.bars_range(
        "H1", end - timedelta(hours=20), end)) == 8
    fake.range_rates = []
    assert len(feed.bars_range(
        "H1", end - timedelta(hours=10), end)) == 0


def test_mt5_ticks_range_jump_and_divergent_absent():
    fake = FakeMT5()
    feed = MT5Feed(mt5_module=fake)
    end = datetime.now(timezone.utc)
    ts = TS - 100
    fake.ticks = [
        {"time": ts + i, "bid": b, "ask": b + 0.3, "volume": 1}
        for i, b in enumerate([4000.0, 4000.0, 4600.0, 4000.0])]
    # Divergent print inside an existing stamp.
    fake.ticks.append(
        {"time": ts + 1, "bid": 4600.0, "ask": 4600.3, "volume": 1})
    out = feed.ticks_range(end - timedelta(hours=1), end)
    assert out["bid"].tolist() == [4000.0, 4000.0, 4000.0]
    # Sustained cluster at a new level re-anchors, kept whole;
    # same-second small prints are distinct ticks.
    fake.ticks = [
        {"time": ts + i, "bid": b, "ask": b + 0.3, "volume": 1}
        for i, b in enumerate(
            [4000.0, 4000.1, 4400.0, 4410.0, 4420.0])]
    fake.ticks[1]["time"] = ts
    out = feed.ticks_range(end - timedelta(hours=1), end)
    assert out["bid"].tolist() == [4000.0, 4000.1, 4400.0,
                                   4410.0, 4420.0]


def test_mt5_cache_tmp_symlink_and_fifo_refused(tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    victim = tmp_path / "victim.txt"
    victim.write_text("ORIGINAL")
    tmp = cache / f"XAUUSD_H1.csv.{os.getpid()}.tmp"
    tmp.symlink_to(victim)
    feed = MT5Feed(MT5FeedConfig(warmup_cache_dir=str(cache)),
                   mt5_module=FakeMT5())
    feed._save_warmup_cache("H1", _bars([4000.0] * 5))
    assert victim.read_text() == "ORIGINAL"
    victim2 = tmp_path / "victim2.txt"
    victim2.write_text("ORIGINAL2")
    (cache / f"mt5_utc_offset.json.{os.getpid()}.tmp") \
        .symlink_to(victim2)
    feed._offset_source = "tick"
    feed._offset_proven = True
    feed._utc_offset_seconds = 10800.0
    feed._persist_offset()
    assert victim2.read_text() == "ORIGINAL2"

    # FIFO cache/offset files are refused unread, never a hang.
    cache2 = tmp_path / "cache2"
    cache2.mkdir()
    os.mkfifo(cache2 / "XAUUSD_H1.csv")
    (cache2 / "XAUUSD_H1.json").write_text(json.dumps(
        {"symbol": "XAUUSD", "tf": "H1", "warm_bars": 2000,
         "content_key": "x", "rows": 1,
         "last_bar": str(NOW)}))
    os.mkfifo(cache2 / "mt5_utc_offset.json")
    feed2 = MT5Feed(MT5FeedConfig(warmup_cache_dir=str(cache2)),
                    mt5_module=FakeMT5())

    def _alarm(sig, frm):
        raise TimeoutError("fifo hang")

    old = signal.signal(signal.SIGALRM, _alarm)
    try:
        signal.alarm(5)
        t0 = time.monotonic()
        assert feed2._load_warmup_cache("H1") is None
        assert feed2._load_persisted_offset() is False
        assert time.monotonic() - t0 < 2.0
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)


class _EvilFloat(float):
    def __float__(self):
        return 999999.0


def test_lying_float_subclass_not_served(tmp_path):
    assert oanda._safe_float(_EvilFloat(4000.0)) == 4000.0
    assert poll._safe_float(_EvilFloat(4000.0)) == 4000.0
    fake = FakeMT5()
    fake.tick = NS(bid=_EvilFloat(4000.0), ask=4000.3, time=TS,
                   time_msc=TS * 1000, volume=1, volume_real=0)
    tick = MT5Feed(mt5_module=fake).tick()
    assert tick is not None and tick["bid"] == 4000.0
    logger = TickLogger(tmp_path, symbol="XAUUSD")
    assert logger.log(
        {"time": datetime.now(timezone.utc),
         "bid": _EvilFloat(4000.0), "ask": 4000.3,
         "symbol": "XAUUSD"}) is True
    logger.close()
    day = datetime.now(timezone.utc).strftime("%Y%m%d")
    text = (tmp_path / f"mt5_ticks_{day}.csv").read_text()
    assert "4000.00000" in text and "999999" not in text


# ---------------------------------------------------------- OANDA / poll
def test_oanda_poll_foreign_identity_refused(monkeypatch):
    assert oanda.OandaFeedConfig(
        instrument="EUR_USD").instrument == "XAU_USD"
    assert oanda.MultiOandaFeedConfig(
        instrument="EUR_USD").instrument == "XAU_USD"
    assert poll.FeedConfig(symbol="EURUSD=X").symbol == "GC=F"
    seen = []
    monkeypatch.setattr(
        oanda, "fetch_oanda",
        lambda inst, gran, **k: seen.append(inst)
        or _bars([4000.0] * 30))
    feed = oanda.OandaFeed(oanda.OandaFeedConfig(cross_check=False))
    feed.cfg.instrument = "EUR_USD"  # mutated after construction
    feed.warm_start()
    assert seen == ["XAU_USD"]
    seen.clear()
    monkeypatch.setattr(
        poll, "fetch_recent",
        lambda sym, *a, **k: seen.append(sym)
        or _bars([4000.0] * 30))
    pfeed = poll.PollingFeed()
    pfeed.cfg.symbol = "EURUSD=X"
    pfeed.fetch_new(NOW - pd.Timedelta(hours=2))
    assert seen == ["GC=F"]


def _candle(ts, close=4000.0):
    return {"time": ts.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "complete": True, "volume": 10,
            "mid": {"o": str(close), "h": str(close + 1),
                    "l": str(close - 1), "c": str(close)}}


def test_oanda_poll_splice_gap_refused(monkeypatch):
    stamps = list(pd.date_range(
        NOW - pd.Timedelta(days=60), periods=50, freq="1h",
        tz="UTC")) + list(pd.date_range(
            NOW - pd.Timedelta(hours=50), periods=50, freq="1h",
            tz="UTC"))
    monkeypatch.setattr(oanda, "_get", lambda *a, **k: {
        "instrument": "XAU_USD", "granularity": "H1",
        "candles": [_candle(t) for t in stamps]})
    with pytest.raises(RuntimeError):
        oanda.fetch_oanda("XAU_USD", "H1", count=500)
    # Weekend-sized gap beside hourly diffs still serves.
    stamps = list(pd.date_range(
        NOW - pd.Timedelta(days=4), periods=20, freq="1h",
        tz="UTC")) + list(pd.date_range(
            NOW - pd.Timedelta(hours=20), periods=20, freq="1h",
            tz="UTC"))
    monkeypatch.setattr(oanda, "_get", lambda *a, **k: {
        "instrument": "XAU_USD", "granularity": "H1",
        "candles": [_candle(t) for t in stamps]})
    assert len(oanda.fetch_oanda("XAU_USD", "H1", count=500)) == 40

    raw = pd.concat([
        _bars([4000.0] * 50, NOW - pd.Timedelta(days=60)),
        _bars([4000.0] * 50, NOW - pd.Timedelta(hours=50))])
    raw.columns = ["Open", "High", "Low", "Close", "Volume",
                   "Real", "Spread"]
    monkeypatch.setitem(sys.modules, "yfinance",
                        types.SimpleNamespace(
                            download=lambda *a, **k: raw))
    with pytest.raises(ValueError):
        poll.fetch_recent("GC=F")


def test_fetch_new_backfill_hole_not_healthy(monkeypatch):
    monkeypatch.setattr(
        oanda, "fetch_oanda",
        lambda *a, **k: _bars([4000.0] * 50,
                              NOW - pd.Timedelta(hours=50)))
    feed = oanda.OandaFeed(oanda.OandaFeedConfig(cross_check=False))
    out = feed.fetch_new(NOW - pd.Timedelta(days=30))
    assert len(out) == 0
    assert feed.poll_status()["ok"] is False
    # Cursor inside the fetched window: normal delivery.
    out = feed.fetch_new(NOW - pd.Timedelta(hours=3))
    assert len(out) == 2

    monkeypatch.setattr(
        poll, "fetch_recent",
        lambda *a, **k: _bars([4000.0] * 50,
                              NOW - pd.Timedelta(hours=50)))
    pfeed = poll.PollingFeed()
    out = pfeed.fetch_new(NOW - pd.Timedelta(days=30))
    assert len(out) == 0
    assert pfeed.poll_status()["ok"] is False
    out = pfeed.fetch_new(NOW - pd.Timedelta(hours=3))
    assert len(out) == 1  # drop-forming-bar contract


def test_oanda_thin_warm_not_healthy(monkeypatch):
    monkeypatch.setattr(
        oanda, "fetch_oanda",
        lambda *a, **k: _bars([4000.0] * 3))
    feed = oanda.OandaFeed(oanda.OandaFeedConfig(cross_check=False))
    warm = feed.warm_start()
    assert len(warm) == 3  # served degraded, named
    assert feed.poll_status()["ok"] is False
    # A warm that meets its configured depth reads healthy.
    feed2 = oanda.OandaFeed(oanda.OandaFeedConfig(
        cross_check=False, warm_bars=3))
    assert len(feed2.warm_start()) == 3
    assert feed2.poll_status()["ok"] is True


def test_sanity_mutated_mult_capped_fractional_volume():
    cfg = oanda.OandaFeedConfig()
    cfg.max_range_atr_mult = 1e12
    cfg.max_gap_atr_mult = 1e12
    ref = _bars([4000.0] * 20, NOW - pd.Timedelta(hours=60))
    cand = _bars([4000.0, 4400.0], NOW - pd.Timedelta(hours=2))
    cand.iloc[1, cand.columns.get_loc("high")] = 5000.0
    cand.iloc[1, cand.columns.get_loc("low")] = 3900.0
    clean, rej, _ = oanda.sanity_gate(cand, ref, cfg)
    assert clean["close"].tolist() == [4000.0] and rej == 1
    cand = _bars([4000.0] * 3)
    cand["volume"] = [1.9, 2.5, 3.0]
    clean, rej, _ = oanda.sanity_gate(
        cand, None, oanda.OandaFeedConfig())
    assert clean["volume"].tolist() == [3.0] and rej == 2


def test_oanda_pricing_halted_future_refused(monkeypatch):
    def payload(**over):
        price = {"instrument": "XAU_USD", "tradeable": True,
                 "time": datetime.now(timezone.utc).isoformat(),
                 "bids": [{"price": "4000.0"}],
                 "asks": [{"price": "4000.3"}]}
        price.update(over)
        return {"prices": [price]}

    monkeypatch.setattr(oanda, "_get",
                        lambda *a, **k: payload(tradeable=False))
    with pytest.raises(RuntimeError):
        oanda.fetch_pricing_mid("XAU_USD", "acct1")
    future = (datetime.now(timezone.utc)
              + timedelta(days=1)).isoformat()
    monkeypatch.setattr(oanda, "_get",
                        lambda *a, **k: payload(time=future))
    with pytest.raises(RuntimeError):
        oanda.fetch_pricing_mid("XAU_USD", "acct1")
    monkeypatch.setattr(oanda, "_get",
                        lambda *a, **k: payload(time="junk"))
    with pytest.raises(RuntimeError):
        oanda.fetch_pricing_mid("XAU_USD", "acct1")
    monkeypatch.setattr(oanda, "_get", lambda *a, **k: payload())
    mid, _ = oanda.fetch_pricing_mid("XAU_USD", "acct1")
    assert mid == pytest.approx(4000.15)


def test_poll_normalize_offgrid_micro_foreign_ticker(monkeypatch):
    # Off-grid/microsecond opens refused at the live fetch seam.
    for shift in (pd.Timedelta(minutes=37),
                  pd.Timedelta(microseconds=500000)):
        raw = _bars([4000.0] * 5,
                    NOW - pd.Timedelta(hours=5) + shift)
        raw.columns = ["Open", "High", "Low", "Close", "Volume",
                       "Real", "Spread"]
        monkeypatch.setitem(sys.modules, "yfinance",
                            types.SimpleNamespace(
                                download=lambda *a, _r=raw,
                                **k: _r))
        with pytest.raises(ValueError):
            poll.fetch_recent("GC=F")
    raw = _bars([4000.0] * 5).drop(
        columns=["real_volume", "spread"])
    raw.columns = pd.MultiIndex.from_product(
        [raw.columns, ["EURUSD=X"]])
    assert len(poll.normalize_bars(raw)) == 0
    raw.columns = pd.MultiIndex.from_product(
        [["open", "high", "low", "close", "volume"], ["GC=F"]])
    assert len(poll.normalize_bars(raw)) == 5
    assert len(poll.normalize_bars(_bars([4000.0] * 5))) == 5


def test_replay_zero_warm_not_healthy():
    feed = poll.ReplayFeed(_bars([4000.0] * 10), warm_bars=0)
    assert len(feed.warm_start()) == 0
    assert feed.poll_status()["ok"] is False
    feed2 = poll.ReplayFeed(_bars([4000.0] * 10), warm_bars=5)
    assert len(feed2.warm_start()) == 5
    assert feed2.poll_status()["ok"] is True


# ------------------------------------------------------------- webterminal
def test_webterminal_divergent_duplicate_absent():
    def candle(t, c):
        return NS(time=int(t), open=c, high=c + 1, low=c - 1,
                  close=c, tick_volume=10, spread=24,
                  symbol="XAUUSD")

    base = TS // 3600 * 3600 - 10 * 3600
    good = [candle(base + i * 3600, 4000.0) for i in range(6)]
    for pos in (2, 3):  # poison first / poison last at the stamp
        recs = list(good)
        recs.insert(pos, candle(base + 2 * 3600, 4600.0))
        frame = candles_to_frame(
            recs, 0, timeframe="H1", expected_symbol="XAUUSD")
        assert 4600.0 not in frame["close"].tolist()
        assert len(frame) == 5
    # Small revision at the stamp still supersedes.
    recs = list(good)
    recs.insert(3, candle(base + 2 * 3600, 4001.0))
    frame = candles_to_frame(
        recs, 0, timeframe="H1", expected_symbol="XAUUSD")
    assert frame["close"].tolist()[2] == 4001.0


# ---------------------------------------------------------------- tick log
def test_ticklog_locked_refused_everywhere(tmp_path):
    now = datetime.now(timezone.utc)
    logger = TickLogger(tmp_path, symbol="XAUUSD")
    assert logger.log({"time": now, "bid": 4000.0, "ask": 4000.0,
                       "symbol": "XAUUSD"}) is False
    assert logger.log({"time": now, "bid": 4000.0, "ask": 4000.3,
                       "symbol": "XAUUSD"}) is True
    logger.close()
    frame = pd.DataFrame(
        {"time": [int(now.timestamp())], "bid": [4000.0],
         "ask": [4000.0], "volume": [1]})
    assert len(normalize_tick_frame(frame, symbol="XAUUSD")) == 0
    # A locked seed row does not anchor the tail: the day file
    # holding only a locked row is blocked, never appended past.
    day = now.strftime("%Y%m%d")
    path = tmp_path / f"mt5_ticks_{day}.csv"
    path.write_text(
        "symbol,time,bid,ask,tick_volume,real_volume,spread\n"
        f"XAUUSD,{now.isoformat()},4000.00000,4000.00000,1,0,"
        "0.00000\n")
    logger2 = TickLogger(tmp_path, symbol="XAUUSD")
    assert logger2.log(
        {"time": now + timedelta(seconds=30), "bid": 4000.0,
         "ask": 4000.3, "symbol": "XAUUSD"}) is False
    logger2.close()


def test_ticklog_seed_nonmonotonic_and_dir_symlink(tmp_path):
    now = datetime.now(timezone.utc)
    day = now.strftime("%Y%m%d")
    path = tmp_path / f"mt5_ticks_{day}.csv"
    rows = []
    for minutes in (10, 5, 7):  # inversion already in the file
        stamp = (now - timedelta(minutes=minutes)).isoformat()
        rows.append(
            f"XAUUSD,{stamp},4000.00000,4000.30000,1,0,0.30000")
    path.write_text(
        "symbol,time,bid,ask,tick_volume,real_volume,spread\n"
        + "\n".join(rows) + "\n")
    logger = TickLogger(tmp_path, symbol="XAUUSD")
    # Earlier than the file's newest valid stamp: an inversion,
    # even though it is later than the last row.
    assert logger.log(
        {"time": now - timedelta(minutes=6), "bid": 4000.0,
         "ask": 4000.3, "symbol": "XAUUSD"}) is False
    logger.close()

    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "linkdir"
    link.symlink_to(target, target_is_directory=True)
    logger2 = TickLogger(link, symbol="XAUUSD")
    assert logger2.log({"time": now, "bid": 4000.0, "ask": 4000.3,
                        "symbol": "XAUUSD"}) is False
    assert list(target.iterdir()) == []
    # Mutated label injection never stamps a row.
    logger3 = TickLogger(tmp_path / "plain", symbol="XAUUSD")
    logger3.symbol = "=cmd|evil\nXAUUSD"
    assert logger3.log({"time": now, "bid": 4000.0, "ask": 4000.3,
                        "symbol": "=cmd|evil\nXAUUSD"}) is False
    logger3.close()


# --------------------------------------------------------------- composed
def test_composed_mt5_warm_poison_fails_closed_honest_ok():
    fake = FakeMT5()
    rows = _rates(100)
    # First-bar poison + divergent duplicate of a later open.
    rows[0] = {**rows[0], "open": 40000.0, "high": 40005.0,
               "low": 39995.0, "close": 40001.0}
    rows.append({**rows[50], "open": 4600.0, "high": 4601.0,
                 "low": 4599.0, "close": 4600.0})
    fake.rates = rows
    feed = MT5Feed(MT5FeedConfig(warm_bars={"H1": 100}),
                   mt5_module=fake)
    frame = feed.warm_one("H1")
    assert frame["close"].max() < 5000.0
    assert 4600.0 not in frame["close"].tolist()
    # Honest warm of the same depth reads healthy.
    fake.rates = _rates(100)
    feed2 = MT5Feed(MT5FeedConfig(warm_bars={"H1": 100}),
                    mt5_module=fake)
    frame2 = feed2.warm_one("H1")
    assert len(frame2) >= 99
    assert feed2.poll_status()["ok"] is True
