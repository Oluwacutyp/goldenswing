"""Feed degenerate round 3, slice C: mt5/oanda/poll seams.

Probe-proven defects: huge-int OverflowError family, bool/complex/
str/bytes bars kept as prices, duplicate columns crashing raw,
fabricated 1970 + future bars served, empty-frame/status lies,
future/int cursors, corrupt ticks_range rows, broker junk return
types, warmup-cache path traversal, weekend_grace falsey reads.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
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
from goldenswing.feed.oanda import (
    MultiOandaFeed,
    MultiOandaFeedConfig,
    OandaFeed,
    OandaFeedConfig,
    fetch_oanda,
    fetch_pricing_mid,
    normalize_oanda_candles,
    sanity_gate,
)
from goldenswing.feed.poll import (
    FeedConfig,
    PollingFeed,
    ReplayFeed,
    drop_forming_bar,
    normalize_bars,
)

HUGE = 10 ** 400
# feed5: real MT5 bar opens are whole-second; fixture clock floored
NOW = datetime.now(timezone.utc).replace(microsecond=0)
TS = int(time.time())


def _bar_frame(stamps, **over):
    n = len(stamps)
    cols = {"open": [100.0] * n, "high": [101.0] * n,
            "low": [99.0] * n, "close": [100.5] * n,
            "volume": [10.0] * n}
    cols.update(over)
    return pd.DataFrame(cols, index=pd.DatetimeIndex(stamps, tz="UTC"))


def _past(hours=3):
    return [NOW - timedelta(hours=hours - i) for i in range(hours)]


class FakeMT5:
    TIMEFRAME_H1 = 16385
    TIMEFRAME_M5 = 5
    COPY_TICKS_ALL = 0
    ORDER_TYPE_BUY = 0
    ORDER_TYPE_SELL = 1

    def __init__(self):
        self.rates = []
        self.range_rates = []
        self.ticks = []
        self.positions = ()
        self.tick = NS(bid=3700.0, ask=3700.2, time=TS,
                       volume=1, volume_real=0)
        self.account = NS(balance=1000.0, equity=1000.0, margin=0.0,
                          margin_free=1000.0, currency="USD", login=42,
                          leverage=500, trade_mode=0, server="Srv")
        self.range_calls = 0

    def symbol_select(self, s, e):
        return True

    def symbol_info_tick(self, s):
        return self.tick

    def copy_rates_from_pos(self, s, tf, pos, n):
        return self.rates

    def copy_rates_range(self, s, tf, a, b):
        self.range_calls += 1
        return self.range_rates

    def copy_ticks_range(self, s, a, b, flags):
        return self.ticks

    def positions_get(self, symbol=None):
        return self.positions

    def account_info(self):
        return self.account

    def terminal_info(self):
        return NS(connected=True, server="Srv")

    def initialize(self, **kw):
        return True

    def shutdown(self):
        pass

    def last_error(self):
        return (0, "ok")


def _feed(fake=None, **kw):
    kw.setdefault("max_fetch_retries", 1)
    return MT5Feed(MT5FeedConfig(**kw), mt5_module=fake or FakeMT5())


def _rates(rows):
    return [{"time": t, "open": o, "high": h, "low": lo, "close": c,
             "tick_volume": v, "real_volume": 0, "spread": sp}
            for t, o, h, lo, c, v, sp in rows]


GOOD_RATE = (TS - 7200, 3700.0, 3710.0, 3690.0, 3705.0, 10, 24)


# ---------------------------------------------------------- 1 huge ints
def test_huge_int_config_seams_never_raise():
    assert FeedConfig(poll_seconds=HUGE).poll_seconds == 300.0
    assert FeedConfig(stale_bar_hours=HUGE).stale_bar_hours == 8.0
    assert OandaFeedConfig(poll_seconds=HUGE).poll_seconds == 300.0
    assert OandaFeedConfig(
        max_range_atr_mult=HUGE).max_range_atr_mult == 8.0
    cfg = MT5FeedConfig(tick_interval=HUGE, utc_offset_hours=HUGE,
                        login=HUGE)
    assert cfg.tick_interval == 0.25
    assert cfg.utc_offset_hours is None
    assert cfg.login is None
    pf = PollingFeed()
    pf.cfg.poll_seconds = HUGE
    assert pf.poll_interval == 300.0
    of = OandaFeed()
    of.cfg.poll_seconds = HUGE
    assert of.poll_interval == 300.0
    pump = TickPump(NS(cfg=NS(tick_interval=HUGE)), interval=HUGE,
                    reconnect_after_sec=HUGE, clock=lambda: HUGE,
                    sleep=lambda s: None)
    assert pump.interval == 0.25
    assert pump.reconnect_after_sec == 120.0
    assert pump._now() is None


def test_huge_int_broker_values_absent_not_crash():
    fake = FakeMT5()
    fake.tick = NS(bid=HUGE, ask=3700.2, time=TS, volume=HUGE,
                   volume_real=0)
    assert _feed(fake).tick() is None
    fake.tick = NS(bid=3700.0, ask=3700.2, time=HUGE, volume=1,
                   volume_real=0)
    assert _feed(fake).tick() is None
    fake.account.balance = HUGE
    with pytest.raises(MT5Unavailable):
        _feed(fake).account_state()
    fake.account.balance = 1000.0
    fake.account.login = HUGE
    assert _feed(fake).account_state()["login"] == 0
    fake.positions = (NS(ticket=HUGE, type=0, volume=0.1,
                         price_open=3700.0, symbol="XAUUSD", sl=0,
                         tp=0, magic=HUGE, comment="", time=TS),)
    with pytest.raises(MT5Unavailable):
        _feed(fake).open_positions()
    assert _feed(fake).order_margin(volume=HUGE, price=3700.0,
                                    direction=1) is None
    fake.symbol_info = lambda s: NS(point=HUGE, digits=3)
    with pytest.raises(MT5Unavailable):
        _feed(fake).symbol_point_digits("XAUUSD")
    assert not _valid_tick({"time": TS, "bid": HUGE, "ask": HUGE})


@pytest.mark.parametrize("const", [True, 1.5, HUGE, "16385", None])
def test_tf_const_junk_is_unavailable_not_wrong_tf(const):
    fake = FakeMT5()
    fake.TIMEFRAME_H1 = const
    fake.rates = _rates([GOOD_RATE])
    with pytest.raises(MT5Unavailable):
        _feed(fake).bars("H1", 5)


# ------------------------------------------------- 2 corrupt bar values
@pytest.mark.parametrize("junk", [True, 100 + 1j, "100", b"100", HUGE])
def test_poll_normalize_junk_price_bar_absent(junk):
    df = _bar_frame(_past(2))
    df["open"] = pd.Series([100.0, junk], index=df.index, dtype=object)
    out = normalize_bars(df)
    assert len(out) == 1


def test_poll_normalize_magnitude_bounds():
    df = _bar_frame(_past(2), volume=[1e308, 10.0])
    out = normalize_bars(df)
    assert len(out) == 2 and out["volume"].iloc[0] == 0
    df2 = _bar_frame(_past(1), open=[1e308], high=[1e308],
                     low=[1e308], close=[1e308])
    assert len(normalize_bars(df2)) == 0


@pytest.mark.parametrize("junk", [True, 3700 + 1j, "3700", b"3700"])
def test_mt5_clean_bars_junk_price_absent(junk):
    df = _bar_frame(_past(2))
    df["open"] = pd.Series([100.0, junk], index=df.index, dtype=object)
    df["spread"] = [24.0, 24.0]
    df["real_volume"] = [0.0, 0.0]
    assert len(MT5Feed._clean_bars(df)) == 1


def test_mt5_clean_bars_spread_volume_magnitude():
    df = _bar_frame(_past(3), volume=[1e308, 10.0, 10.0])
    df["spread"] = [24.0, 1e308, 24.0]
    df["real_volume"] = [0.0, 0.0, 0.0]
    out = MT5Feed._clean_bars(df)
    assert len(out) == 2  # absurd-spread bar absent
    assert out["volume"].iloc[0] == 0  # absurd volume clamped absent


def _candle(ts, o="3700", vol=10, complete=True):
    return {"time": ts, "complete": complete, "volume": vol,
            "mid": {"o": o, "h": "3710", "l": "3690", "c": "3705"}}


def test_oanda_candle_string_prices_kept_junk_absent():
    past = (NOW - timedelta(hours=2)).isoformat()
    payload = {"candles": [
        _candle(past),                                  # string prices: real
        _candle(past, vol=1e308),                       # giant volume
        _candle(past, vol=1.9),                         # truncation
        _candle(past, o=True),
        _candle(past, o=HUGE),
        _candle(past, o=3700 + 1j),
    ]}
    out = normalize_oanda_candles(payload)
    assert len(out) == 1
    assert out["close"].iloc[0] == 3705.0
    assert isinstance(out.index, pd.DatetimeIndex)


@pytest.mark.parametrize("junk", [True, 100 + 1j, HUGE])
def test_sanity_gate_junk_price_rejected(junk):
    df = _bar_frame(_past(2))
    df["open"] = pd.Series([100.0, junk], index=df.index, dtype=object)
    clean, rej, _ = sanity_gate(df, None, OandaFeedConfig())
    assert len(clean) == 1 and rej == 1


def test_sanity_gate_duplicate_cols_and_ref():
    df = _bar_frame(_past(2))
    dup = pd.concat([df, df[["open"]]], axis=1)
    clean, _rej, _ = sanity_gate(dup, None, OandaFeedConfig())
    assert len(clean) == 2
    assert list(clean.columns).count("open") == 1
    ref = _bar_frame([NOW - timedelta(days=20 - i) for i in range(20)])
    ref_dup = pd.concat([ref, ref[["close"]]], axis=1)
    ref_dup["high"] = pd.Series([True] * 20, index=ref.index,
                                 dtype=object)
    clean, _rej, _ = sanity_gate(df, ref_dup, OandaFeedConfig())
    assert len(clean) == 2  # junk ref = no context, never a crash


# ------------------------------------------- 3 duplicate cols / indexes
def test_mt5_duplicate_columns_no_raw_crash():
    fake = FakeMT5()
    df = pd.DataFrame({
        "time": [TS - 7200], "open": [3700.0], "high": [3710.0],
        "low": [3690.0], "close": [3705.0], "volume": [7],
        "tick_volume": [10], "real_volume": [0], "spread": [24]})
    fake.rates = df
    out = _feed(fake).bars("H1", 5)
    assert len(out) == 1
    dup = pd.concat([_bar_frame(_past(1))] * 1, axis=1)
    dup = pd.concat([dup, dup[["open"]]], axis=1)
    dup["spread"] = 24.0
    dup["real_volume"] = 0.0
    assert len(MT5Feed._clean_bars(dup)) == 1
    # Identical duplicate column dedupes (feed3 honest
    # shape); a DIVERGENT duplicate is ambiguous ticks and
    # refuses named, never first-wins (feed8b/9a).
    fake.ticks = pd.DataFrame({
        "time": [TS - 60], "bid": [3700.0], "bid2": [3700.0],
        "ask": [3700.2], "volume": [1], "flags": [0]})
    fake.ticks.columns = ["time", "bid", "bid", "ask", "volume",
                          "flags"]
    out = _feed(fake).ticks_range(NOW - timedelta(hours=1), NOW)
    assert len(out) == 1 and out["bid"].iloc[0] == 3700.0
    fake.ticks.iloc[0, 2] = 1.0
    with pytest.raises(MT5Unavailable):
        _feed(fake).ticks_range(NOW - timedelta(hours=1), NOW)


def test_drop_forming_bar_junk_index_empty():
    for idx in [pd.RangeIndex(3), ["a", "b", "c"], [0, 1, 2]]:
        df = pd.DataFrame({"open": [1.0] * 3}, index=idx)
        out = drop_forming_bar(df)
        assert len(out) == 0
        assert isinstance(out.index, pd.DatetimeIndex)


# ---------------------------------------------- 4 fabricated / future
def test_rangeindex_never_fabricates_1970():
    df = pd.DataFrame({"open": [100.0], "high": [101.0],
                       "low": [99.0], "close": [100.5],
                       "volume": [1.0]})
    assert len(normalize_bars(df)) == 0
    df["spread"] = 24.0
    df["real_volume"] = 0.0
    assert len(MT5Feed._clean_bars(df)) == 0
    clean, rej, _ = sanity_gate(df, None, OandaFeedConfig())
    assert len(clean) == 0 and rej == 1
    str_idx = _bar_frame(_past(1))
    str_idx.index = ["2026-01-01"]
    clean, rej, _ = sanity_gate(str_idx, None, OandaFeedConfig())
    assert len(clean) == 0 and rej == 1


def test_future_bars_dropped_everywhere():
    df = _bar_frame([NOW - timedelta(hours=2), NOW + timedelta(days=1)])
    assert len(normalize_bars(df)) == 1
    df["spread"] = 24.0
    df["real_volume"] = 0.0
    assert len(MT5Feed._clean_bars(df)) == 1
    clean, rej, _ = sanity_gate(df, None, OandaFeedConfig())
    assert len(clean) == 1 and rej == 1
    fake = FakeMT5()
    fake.rates = _rates([GOOD_RATE,
                         (TS + 86400, 3700.0, 3710.0, 3690.0,
                          3705.0, 10, 24)])
    assert len(_feed(fake).bars("H1", 5)) == 1
    # Fresh clock (battery85): module NOW ages past the
    # 299s horizon during a long battery batch, and the
    # candle stops being future-dated before it is judged.
    payload = {"candles": [_candle(
        (datetime.now(timezone.utc)
         + timedelta(seconds=299)).isoformat())]}
    assert len(normalize_oanda_candles(payload)) == 0


def test_poll_warm_start_future_history_not_delivered(monkeypatch):
    future = _bar_frame([NOW + timedelta(days=30)])
    monkeypatch.setattr("goldenswing.backtest.data.load_gold_h1",
                        lambda: future)
    monkeypatch.setattr(poll, "fetch_recent",
                        lambda *a: normalize_bars(pd.DataFrame()))
    out = PollingFeed().warm_start()
    assert len(out) == 0


# ------------------------------------------------------- 5 empty shapes
def test_oanda_empty_frames_and_status(monkeypatch):
    empty = normalize_oanda_candles({"candles": []})
    assert isinstance(empty.index, pd.DatetimeIndex)
    assert empty.index.tz is not None
    feed = OandaFeed()
    monkeypatch.setattr(oanda, "fetch_oanda",
                        lambda *a, **k: normalize_oanda_candles({}))
    out = feed.warm_start()
    assert len(out) == 0
    assert isinstance(out.index, pd.DatetimeIndex)
    assert feed.poll_status()["ok"] is False  # zero bars is not ok
    feed2 = OandaFeed()
    out = feed2.fetch_new(pd.Timestamp(NOW))
    assert len(out) == 0
    assert isinstance(out.index, pd.DatetimeIndex)
    # feed5: empty fetch is a named failure, never healthy success
    assert feed2._failures >= 1
    assert feed2._last_error


def test_pricing_mid_overflow_safe(monkeypatch):
    monkeypatch.setattr(oanda, "_get", lambda path, params,
                        timeout=15.0: {"prices": [{
                            "bids": [{"price": "1e308"}],
                            "asks": [{"price": "1e308"}],
                            "time": "t"}]})
    # feed5: locked scientific-string pricing is corrupt, refused
    with pytest.raises((RuntimeError, TypeError, ValueError)):
        fetch_pricing_mid("XAU_USD", "1")


# ------------------------------------------------------------ 6 cursors
@pytest.mark.parametrize("cursor", [0, HUGE, NOW + timedelta(days=365),
                                    "junk", None, True])
def test_poll_junk_future_cursor_named_failure(cursor):
    feed = PollingFeed()
    out = feed.fetch_new(cursor)
    assert len(out) == 0
    status = feed.poll_status()
    assert status["ok"] is False
    assert "cursor" in (status["reason"] or "")


@pytest.mark.parametrize("cursor", [0, NOW + timedelta(days=365)])
def test_oanda_junk_future_cursor_named_failure(cursor, monkeypatch):
    called = []
    monkeypatch.setattr(oanda, "fetch_oanda",
                        lambda *a, **k: called.append(1))
    feed = OandaFeed()
    assert len(feed.fetch_new(cursor)) == 0
    assert not called
    assert feed.poll_status()["ok"] is False
    assert "cursor" in (feed.poll_status()["reason"] or "")


def test_mt5_junk_future_cursor_no_backfill_status_not_ok():
    fake = FakeMT5()
    fake.rates = _rates([GOOD_RATE])
    feed = _feed(fake, granularities=("H1",), auxiliary_tfs=(),
                 macro_tfs=())
    out = feed.fetch_new_all({"H1": 0})
    assert len(out["H1"]) == 0
    assert fake.range_calls == 0  # no 1970->now backfill
    assert feed.poll_status()["ok"] is False
    assert "cursor" in (feed.poll_status()["reason"] or "")
    out = feed.fetch_new_all({"H1": NOW + timedelta(days=365)})
    assert len(out["H1"]) == 0
    assert feed.poll_status()["ok"] is False


def test_replay_junk_future_cursor_status_not_ok():
    df = _bar_frame(_past(3))
    feed = ReplayFeed(df, warm_bars=1)
    assert len(feed.fetch_new(0)) == 0
    assert feed.poll_status()["ok"] is False
    feed2 = ReplayFeed(df, warm_bars=1)
    assert len(feed2.fetch_new(NOW + timedelta(days=365))) == 0
    assert feed2.poll_status()["ok"] is False


# --------------------------------------------------------- 7 ticks_range
def test_ticks_range_corrupt_rows_absent():
    fake = FakeMT5()
    good = {"time": TS - 60, "bid": 3700.0, "ask": 3700.2,
            "volume": 1, "flags": 0}
    rows = [good,
            {**good, "time": TS - 50, "ask": 1e9},
            {**good, "time": TS + 86400},
            {**good, "time": 0},
            {**good, "time": TS - 40, "bid": True},
            {**good, "time": TS - 30, "bid": "3700"},
            {**good, "time": TS - 20, "volume": -5},
            {**good, "time": TS - 10, "volume": float("inf")},
            {**good, "time": TS - 5, "volume": "x"}]
    fake.ticks = pd.DataFrame(rows, dtype=object)
    out = _feed(fake).ticks_range(NOW - timedelta(hours=1), NOW)
    assert len(out) == 1
    assert out["bid"].iloc[0] == 3700.0


# ---------------------------------------------------- 8 broker junk types
@pytest.mark.parametrize("junk", [123, True, 1 + 2j,
                                  (x for x in [1])])
def test_broker_junk_return_types_named(junk):
    fake = FakeMT5()
    fake.rates = junk
    with pytest.raises(MT5Unavailable):
        _feed(fake).bars("H1", 5)
    fake.range_rates = junk
    with pytest.raises(MT5Unavailable):
        _feed(fake).bars_range("H1", NOW - timedelta(days=1), NOW)
    fake.ticks = junk
    with pytest.raises(MT5Unavailable):
        _feed(fake).ticks_range(NOW - timedelta(hours=1), NOW)
    fake.positions = junk
    with pytest.raises(MT5Unavailable):
        _feed(fake).open_positions()


def test_fetch_new_all_junk_tfs_and_mutated_granularities():
    fake = FakeMT5()
    fake.rates = _rates([GOOD_RATE])
    feed = _feed(fake, granularities=("H1",), auxiliary_tfs=(),
                 macro_tfs=())
    assert feed.fetch_new_all(tfs=123) == {}
    out = feed.fetch_new_all(tfs=[["H1"], "H1", 5])
    assert list(out) == ["H1"]
    feed.cfg.granularities = "H1"
    assert feed.warm_tfs()[0] == "H1"
    assert "H" not in feed.warm_tfs()
    multi = MultiOandaFeed(MultiOandaFeedConfig(granularities=("M5",)))
    cfg = MultiOandaFeedConfig()
    cfg.granularities = "H1"
    assert list(MultiOandaFeed(cfg).feeds) == ["H1"]
    assert multi is not None


def test_mixed_tz_windows_and_raising_tick_property():
    fake = FakeMT5()
    fake.range_rates = _rates([GOOD_RATE])
    feed = _feed(fake)
    out = feed.bars_range("H1", NOW - timedelta(days=1),
                          datetime(2030, 1, 1))  # naive end
    assert isinstance(out, pd.DataFrame)
    # feed4: unbounded tick windows are refused named, not served.
    with pytest.raises(MT5Unavailable):
        feed.ticks_range(datetime(2020, 1, 1), NOW)

    class Evil:
        @property
        def bid(self):
            raise RuntimeError("boom")
        ask = 3700.2
        time = TS
        volume = 1
        volume_real = 0
    fake.tick = Evil()
    assert _feed(fake).tick() is None


def test_mutated_login_never_raw_value_error():
    fake = FakeMT5()
    feed = _feed(fake)
    feed.cfg.login = "abc"
    ok, _msg = feed.connect()
    assert isinstance(ok, bool)


def test_over_return_capped_to_count(monkeypatch):
    fake = FakeMT5()
    fake.rates = _rates([(TS - 7200 + i * 60, 3700.0, 3710.0, 3690.0,
                          3705.0, 10, 24) for i in range(1000)])
    assert len(_feed(fake).bars("H1", 5)) == 5
    past = (NOW - timedelta(days=2)).replace(minute=0, second=0,
                                             microsecond=0)
    candles = [_candle((past + timedelta(hours=i)).isoformat())
               for i in range(1000)]
    monkeypatch.setattr(oanda, "_get",
                        lambda path, params, timeout=15.0:
                        {"candles": candles})
    assert len(fetch_oanda(count=5)) == 5


# ------------------------------------------------------ 9 path traversal
def test_warmup_cache_paths_confined(tmp_path):
    cache = tmp_path / "cache"
    feed = _feed(warmup_cache_dir=str(cache))
    feed.cfg.symbol = "../escape"
    csv_path, sidecar = feed._warmup_cache_paths("../../escape2")
    for p in (csv_path, sidecar):
        assert p is not None
        from pathlib import Path
        assert Path(p).resolve().is_relative_to(cache.resolve())
    frame = _bar_frame(_past(2))
    frame["spread"] = 24.0
    frame["real_volume"] = 0.0
    feed._save_warmup_cache("../../escape2", frame)
    assert not (tmp_path / "escape.csv").exists()
    assert not (tmp_path / "escape2.csv").exists()
    assert list(cache.iterdir())


# ------------------------------------------------------------- 10 misc
@pytest.mark.parametrize("val", [0, None, [], b"false", "0", False])
def test_weekend_grace_explicit_falsey_is_false(val):
    assert FeedConfig(weekend_grace=val).weekend_grace is False
    assert OandaFeedConfig(weekend_grace=val).weekend_grace is False


@pytest.mark.parametrize("val", ["junk", b"junk", 7])
def test_weekend_grace_junk_is_default(val):
    assert FeedConfig(weekend_grace=val).weekend_grace is True
    assert OandaFeedConfig(weekend_grace=val).weekend_grace is True


def test_oanda_cross_check_junk_account_named(monkeypatch):
    feed = OandaFeed()
    feed._account_id = "../junk"
    monkeypatch.setattr(oanda, "fetch_oanda",
                        lambda *a, **k: normalize_oanda_candles({}))
    feed._cross_check()
    assert feed._xcheck_note is not None
    assert "account" in feed._xcheck_note
    feed._last_poll_ok = time.time()
    feed._last_bar_time = pd.Timestamp(NOW)
    assert feed.poll_status()["ok"] is False


def test_oanda_note_success_monotonic():
    feed = OandaFeed()
    newer = _bar_frame([NOW - timedelta(hours=1)])
    older = _bar_frame([NOW - timedelta(hours=5)])
    feed._note_success(newer)
    stamp = feed._last_bar_time
    feed._note_success(older)
    assert feed._last_bar_time == stamp


def test_order_margin_direction_exact_and_clean_fields():
    fake = FakeMT5()
    # Size8b: a flat calc (12.5 at any volume) is refused at
    # the decision stage; an honest scaling calc stands.
    fake.order_calc_margin = lambda *a: 12.5
    feed = _feed(fake)
    assert feed.order_margin(volume=0.1, price=3700.0,
                             direction=1.0) is None
    assert feed.order_margin(volume=0.1, price=3700.0,
                             direction=1) is None
    fake.order_calc_margin = lambda *a: 1250.0 * a[2]
    assert feed.order_margin(volume=0.1, price=3700.0,
                             direction=1) == 125.0
    fake.account.currency = b"USD"
    assert feed.account_state()["currency"] == "USD"
    fake.account.currency = 123
    assert feed.account_state()["currency"] == ""
    fake.positions = (NS(ticket=7, type=0, volume=0.1,
                         price_open=3700.0, symbol="XAUUSD", sl=0,
                         tp=0, magic=HUGE, comment=b"hi",
                         time="junk"),)
    pos = feed.open_positions()[0]
    assert pos["comment"] == "hi"
    assert pos["open_time"] is None
    assert pos["magic"] == 0  # unbounded magic absent, not poison


def test_tickpump_handler_mutating_tick_no_crash():
    tick = {"bid": 3700.0, "ask": 3700.2, "time": NOW}
    seq = [dict(tick), dict(tick), dict(tick)]

    class SeqFeed:
        cfg = MT5FeedConfig()

        def tick(self):
            return seq.pop(0) if seq else None

    def handler(t):
        t["bid"] = "junk"

    got = TickPump(SeqFeed(), interval=0,
                   sleep=lambda s: None).run(handler, max_ticks=1)
    assert got == 1
