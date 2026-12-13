"""Monday-open lane 2026-12-13: tick flood / weekend gap /
spread widening simulation.

Server stamps are server-midnight aligned (UTC+3): W1 opens
Sunday 21:00Z, MN1 on the previous month's last day 21:00Z,
D1/H4 at 21/01/05Z.  The old UTC calendar floors released the
forming W1/MN1 as closed hours after the open (frozen snapshot
all week/month), D1/H4 read due-but-nothing-appended for hours
(per-tick fetch flood), the pump reconnected into the open,
the poll calendar was an hour wrong all winter, and the spread
book's "session norm" was the last ~150s of ticks.
"""
from datetime import datetime, timezone

import pandas as pd
import test_mt5_tick_clock as tc

from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig, TickPump
from goldenswing.feed.oanda import market_closed_now as oanda_closed
from goldenswing.feed.poll import market_closed_now as poll_closed
from goldenswing.live.hierarchy import TimeframeStack, _causal_window


def _frame(stamps, close=4305.0):
    idx = pd.DatetimeIndex([pd.Timestamp(s, tz="UTC") for s in stamps])
    return pd.DataFrame(
        {"open": 4300.0, "high": 4310.0, "low": 4290.0,
         "close": close, "volume": 100.0, "real_volume": 0.0,
         "spread": 240.0}, index=idx)


def test_w1_mn1_forming_not_released_at_utc_midnight():
    w1 = _frame(["2026-12-06 21:00", "2026-12-13 21:00"])
    for now in ("2026-12-13 23:30", "2026-12-14 00:00",
                "2026-12-18 12:00"):
        closed = MT5Feed._closed_only(
            w1, "W1", pd.Timestamp(now, tz="UTC").to_pydatetime())
        assert list(closed.index) == [w1.index[0]], now
    # Next Sunday 21:00Z the bar really closes.
    closed = MT5Feed._closed_only(
        w1, "W1", pd.Timestamp("2026-12-20 21:00", tz="UTC")
        .to_pydatetime())
    assert list(closed.index) == list(w1.index)
    mn1 = _frame(["2026-10-31 21:00", "2026-11-30 21:00"])
    for now in ("2026-12-01 00:00", "2026-12-15 12:00"):
        closed = MT5Feed._closed_only(
            mn1, "MN1", pd.Timestamp(now, tz="UTC").to_pydatetime())
        assert list(closed.index) == [mn1.index[0]], now
    closed = MT5Feed._closed_only(
        mn1, "MN1", pd.Timestamp("2026-12-31 21:00", tz="UTC")
        .to_pydatetime())
    assert list(closed.index) == list(mn1.index)
    # UTC-aligned stamps keep the old exact behaviour.
    utc_w1 = _frame(["2026-12-07 00:00", "2026-12-14 00:00"])
    closed = MT5Feed._closed_only(
        utc_w1, "W1", pd.Timestamp("2026-12-14 00:00", tz="UTC")
        .to_pydatetime())
    assert list(closed.index) == [utc_w1.index[0]]


def test_causal_mn1_server_stamp_not_visible_at_month_start():
    mn1 = _frame(["2026-10-31 21:00", "2026-11-30 21:00"])
    out = _causal_window(mn1, "MN1",
                         pd.Timestamp("2026-12-01", tz="UTC"), 10)
    assert list(out.index) == [mn1.index[0]]
    out = _causal_window(mn1, "MN1",
                         pd.Timestamp("2026-12-31 21:00", tz="UTC"), 10)
    assert list(out.index) == list(mn1.index)


def test_poll_calendars_winter_open():
    def dt(s):
        return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)
    # Winter Sunday: opens 23:00Z, not 22:00Z.
    assert poll_closed(dt("2026-12-13T22:30")) is True
    assert oanda_closed(dt("2026-12-13T22:30")) is True
    assert poll_closed(dt("2026-12-13T23:30")) is False
    # Winter Friday: still trading 21:30Z, closed 22:30Z.
    assert poll_closed(dt("2026-12-11T21:30")) is False
    assert poll_closed(dt("2026-12-11T22:30")) is True


class _CountingFeed:
    def __init__(self, frames):
        self.frames = frames
        self.calls = []

    def fetch_new_all(self, cursors, tfs=None):
        self.calls.append(tuple(tfs or ()))
        return {tf: self.frames.get(tf, _frame([]).iloc[0:0])
                for tf in (tfs or ())}


def test_monday_tick_flood_no_per_tick_fetch(tmp_path):
    runner = tc._runner(tmp_path, m15_n=20, shift_hours=-2)
    # D1 cursor Thu 21:00Z (Friday's bar, closed Fri 21:00Z);
    # next D1 opens Sun 21:00Z, closes Mon 21:00Z.
    runner._stack = TimeframeStack.from_frames(
        {"D1": _frame(["2026-12-09 21:00", "2026-12-10 21:00"])})
    runner._last_processed = {
        "D1": pd.Timestamp("2026-12-11 21:00", tz="UTC")}
    runner._expected_tfs = ("D1",)
    empty = _frame(["2026-12-10 21:00"]).iloc[0:0]
    runner.feed = _CountingFeed({"D1": empty})
    # Tick flood: every second for 5 minutes after Monday 00:00Z,
    # then hourly to Monday noon.  One fetch, then the retry
    # boundary is the Monday 21:00Z close — never per tick.
    base = pd.Timestamp("2026-12-14 00:00", tz="UTC")
    for i in range(300):
        runner._refresh_bars(
            {"time": (base + pd.Timedelta(seconds=i)).to_pydatetime()},
            {})
    for h in range(1, 13):
        runner._refresh_bars(
            {"time": (base + pd.Timedelta(hours=h)).to_pydatetime()},
            {})
    d1_calls = [c for c in runner.feed.calls if "D1" in c]
    assert len(d1_calls) == 1
    # At the Monday close the bar appends.
    runner.feed = _CountingFeed(
        {"D1": _frame(["2026-12-13 21:00"], close=4350.0)})
    runner._refresh_bars(
        {"time": pd.Timestamp("2026-12-14 21:00", tz="UTC")
         .to_pydatetime()}, {})
    assert runner._stack.cursors["D1"] == pd.Timestamp(
        "2026-12-13 21:00", tz="UTC")


def test_pump_no_reconnect_into_open_after_weekend():
    calls = {"reconnect": 0}

    class DeadFeed:
        cfg = MT5FeedConfig()

        def tick(self):
            return None

        def reconnect(self):
            calls["reconnect"] += 1
            return True, "ok"

    clock = {"t": 0.0}
    market = {"open": False}
    pump = TickPump(
        DeadFeed(), interval=0, reconnect_after_sec=120.0,
        clock=lambda: clock["t"],
        sleep=lambda _: clock.__setitem__("t", clock["t"] + 30.0),
        market_open=lambda: market["open"])
    spins = {"n": 0}

    def idle():
        spins["n"] += 1
        if spins["n"] == 20:
            market["open"] = True     # Monday open after silence
        if spins["n"] >= 40:
            pump.stop()

    pump.run(lambda t: None, on_idle=idle)
    # Silence resets while closed: reconnect only after 120s of
    # OPEN silence (spins 20->40 is 600s, so exactly the throttled
    # attempts after the open window, none at the open itself).
    assert calls["reconnect"] >= 1
    clock2 = {"t": 0.0}
    calls["reconnect"] = 0
    pump2 = TickPump(
        DeadFeed(), interval=0, reconnect_after_sec=120.0,
        clock=lambda: clock2["t"],
        sleep=lambda _: clock2.__setitem__("t", clock2["t"] + 30.0),
        market_open=lambda: market["open"])
    spins2 = {"n": 0}

    def idle2():
        spins2["n"] += 1
        if spins2["n"] >= 3:
            pump2.stop()

    market["open"] = False
    pump2.run(lambda t: None, on_idle=idle2)
    assert calls["reconnect"] == 0


def test_spread_widening_ratio_needs_aged_baseline(tmp_path):
    runner = tc._runner(tmp_path, m15_n=20, shift_hours=-2)
    handler = runner._on_tick({"ticks": 0})
    # The handler does full tick work; drive only the spread book
    # through it with a stopped setup surface is heavy — instead
    # exercise the book logic via the handler on a minimal tick
    # and accept the rest of the cycle as-is.
    base = pd.Timestamp("2026-12-13 23:00", tz="UTC")

    def wide_tick(when):
        return {"time": when.to_pydatetime(), "mid": 4300.0,
                "bid": 4297.5, "ask": 4302.5, "spread": 5.0,
                "tick_volume": 5, "real_volume": 0}

    for i in range(30):
        handler(wide_tick(base + pd.Timedelta(seconds=i * 10)))
    # 30 wide samples, none aged 5min: ratio unmeasured, never a
    # fabricated normal 1.0 against its own wide median.
    assert runner._spread_ratio is None
    # With an aged normal baseline the widening measures true.
    runner._spread_samples = [0.24] * 30
    runner._spread_sample_times = [
        base - pd.Timedelta(minutes=10) + pd.Timedelta(seconds=i)
        for i in range(30)]
    handler(wide_tick(base + pd.Timedelta(minutes=1)))
    assert runner._spread_ratio is not None
    assert runner._spread_ratio > 2.0
