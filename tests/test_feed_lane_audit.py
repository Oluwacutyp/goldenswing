"""Feed lane audit (2026-12-12): simulated MT5 failures.

Every test here failed on main 5a582c3: infinite/epoch/future
ticks traded as real, corrupt bars entered frames, bars_range
leaked out-of-window bars, one TF's fetch failure killed the
whole refresh, the pump ping-ponged out-of-order ticks, health
samples poisoned on NaN, a future tick read live forever, and
nothing reconnected a mid-run terminal disconnect.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import numpy as np
import pytest

from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig, TickPump
from goldenswing.live.health import HealthMonitor

BASE = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)  # Monday


class FakeMT5:
    TIMEFRAME_M5 = 5
    TIMEFRAME_M15 = 15
    TIMEFRAME_H1 = 16385  # canonical MT5 const (feed4)
    COPY_TICKS_ALL = 0

    def __init__(self):
        self.tick = None
        self.rates = None
        self.range_rates = None
        self.fail_tf = None

    def symbol_select(self, s, e):
        return True

    def symbol_info_tick(self, s):
        return self.tick

    def copy_rates_from_pos(self, s, tf, pos, n):
        if tf == self.fail_tf:
            return None
        return self.rates

    def copy_rates_range(self, s, tf, a, b):
        if getattr(a, "tzinfo", None):
            return None  # tz-aware empty -> naive retry path
        return self.range_rates

    def last_error(self):
        return (0, "ok")


def _rates(rows):
    return np.array(rows, dtype=[
        ("time", "i8"), ("open", "f8"), ("high", "f8"), ("low", "f8"),
        ("close", "f8"), ("tick_volume", "i8"), ("real_volume", "i8"),
        ("spread", "i8")])


def _feed(fake, **kw):
    return MT5Feed(MT5FeedConfig(symbol="XAUUSDm", **kw), mt5_module=fake)


@pytest.mark.parametrize("bid,ask,t", [
    (float("inf"), float("inf"), None),
    (3700.0, float("inf"), None),
    (3700.0, 3700.2, 0),
    (3700.0, 3700.2, -5),
    (3700.0, 3700.2, 86400),  # +1 day future
])
def test_degenerate_tick_is_not_a_tick(bid, ask, t):
    fake = FakeMT5()
    stamp = time.time() if t is None else (
        time.time() + t if t > 0 else t)
    fake.tick = NS(bid=bid, ask=ask, time=stamp,
                   volume=1, volume_real=0)
    assert _feed(fake).tick() is None


def test_weekend_stale_tick_still_returns():
    fake = FakeMT5()
    fake.tick = NS(bid=3700.0, ask=3700.2,
                   time=time.time() - 2 * 86400, volume=1, volume_real=0)
    tick = _feed(fake).tick()
    assert tick is not None and tick["bid"] == 3700.0


def test_corrupt_bars_never_enter_frame():
    fake = FakeMT5()
    now = int(time.time())
    fake.rates = _rates([
        (now - 900, 3700, 3710, 3690, 3705, 10, 0, 24),          # good
        (now - 600, 3700, float("inf"), 3690, 3705, 10, 0, 24),  # inf high
        (now - 300, -5, 10, -10, 5, 10, 0, 24),                  # negative
        (now, 3700, 3701, 3699, 3705, 10, 0, 24),                # close>high
        (now + 300, 3700, 3710, 3702, 3705, 10, 0, 24),          # open<low
    ])
    frame = _feed(fake).bars("M5", 5)
    assert len(frame) == 1
    assert frame.iloc[0]["close"] == 3705


def test_bars_range_never_leaks_outside_window():
    fake = FakeMT5()
    now = int(time.time())
    fake.range_rates = _rates([
        (now - 300, 3700, 3710, 3690, 3705, 10, 0, 24)])
    out = _feed(fake).bars_range(
        "M5", datetime(2020, 1, 1, tzinfo=timezone.utc),
        datetime(2020, 1, 2, tzinfo=timezone.utc))
    assert len(out) == 0


def test_fetch_new_all_one_tf_failure_isolates():
    fake = FakeMT5()
    fake.fail_tf = 15
    now = int(time.time())
    fake.rates = _rates([
        (now - 3600, 3700, 3710, 3690, 3705, 10, 0, 24)])
    feed = _feed(fake, granularities=("M5", "M15", "H1"), macro_tfs=())
    out = feed.fetch_new_all()
    assert len(out["M5"]) == 1
    assert len(out["M15"]) == 0  # failed TF empty, cursor retries
    assert len(out["H1"]) == 1


def test_pump_drops_out_of_order_ticks():
    def tk(sec, bid):
        return {"bid": bid, "ask": bid + 0.2, "mid": bid + 0.1,
                "spread": 0.2, "time": BASE + timedelta(seconds=sec)}

    class SeqFeed:
        cfg = MT5FeedConfig()

        def __init__(self, seq):
            self.seq = list(seq)

        def tick(self):
            return self.seq.pop(0) if self.seq else None

    seq = [tk(10, 3700), tk(5, 3699), tk(10, 3700), tk(5, 3699),
           tk(10, 3701), tk(11, 3702)]
    got = []
    TickPump(SeqFeed(seq), interval=0).run(
        lambda t: got.append((t["time"].second, t["bid"])),
        max_ticks=3)
    # same-second repricing still delivers; older never does
    assert got == [(10, 3700), (10, 3701), (11, 3702)]


def test_health_nan_samples_do_not_poison():
    h = HealthMonitor()
    h.note_order(float("nan"))
    h.note_order(float("inf"))
    h.note_fill(10.0, float("nan"))
    h.note_fill(float("nan"), 10.0)
    assert h.latency_stats()["n"] == 0
    assert h.slippage_stats()["n"] == 0
    h.note_order(3.0)
    assert "latency" in h.breaches(BASE)


def test_health_future_tick_is_not_live():
    h = HealthMonitor()
    h.note_tick(BASE + timedelta(days=1))
    assert h.tick_state(BASE) == "stale"
    assert "tick_stale" in h.breaches(BASE)


def test_pump_reconnects_after_silence_in_market_hours():
    calls = {"reconnect": 0}

    class DeadFeed:
        cfg = MT5FeedConfig()

        def tick(self):
            return None

        def reconnect(self):
            calls["reconnect"] += 1
            return True, "reconnected"

    clock = {"t": 1000.0}

    def fake_sleep(_):
        clock["t"] += 30.0

    pump = TickPump(DeadFeed(), interval=0,
                    reconnect_after_sec=60.0,
                    clock=lambda: clock["t"], sleep=fake_sleep,
                    market_open=lambda: True)
    spins = {"n": 0}

    def idle():
        spins["n"] += 1
        if spins["n"] >= 12:
            pump.stop()

    pump.run(lambda t: None, on_idle=idle)
    assert calls["reconnect"] >= 1


def test_pump_never_reconnects_while_market_closed():
    calls = {"reconnect": 0}

    class DeadFeed:
        cfg = MT5FeedConfig()

        def tick(self):
            return None

        def reconnect(self):
            calls["reconnect"] += 1
            return True, "reconnected"

    clock = {"t": 1000.0}
    pump = TickPump(DeadFeed(), interval=0,
                    reconnect_after_sec=60.0,
                    clock=lambda: clock["t"],
                    sleep=lambda _: clock.__setitem__(
                        "t", clock["t"] + 30.0),
                    market_open=lambda: False)
    spins = {"n": 0}

    def idle():
        spins["n"] += 1
        if spins["n"] >= 12:
            pump.stop()

    pump.run(lambda t: None, on_idle=idle)
    assert calls["reconnect"] == 0
