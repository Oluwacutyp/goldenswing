"""Sunday-open lane audit (2026-12-13): defects found simulating the
18:00 ET Sunday open end-to-end on main db817ea.

1. Offset recalibration blindness: an uncalibrated start (fresh box /
   lost cache, no persisted offset) whose first live tick lags the
   wall clock by more than the 180s snap tolerance NEVER calibrates —
   every tick is then rejected as hours-future and the engine sits
   LIVE but blind at the open.  A live tick stream proves itself by
   advancing with the wall clock; a frozen stale tick never does.

2. Live QM native routes re-scanned the FULL frame on every close
   (M5 9,987 bars ~5-8s/scan here, worse on the owner's t3.small),
   blocking the tick pump at the open.  The QM pattern lookback is
   bounded (~250 bars); the warmup scan already windows to 1,000.
   Live closes window the same way, with exact recent-touch parity.
"""
import time
from types import SimpleNamespace

import numpy as np
import pandas as pd
from mt5_fakes import FakeMT5

from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.qm_m5 import QMM5Playbook


def _uncalibrated_feed(fake):
    feed = MT5Feed(MT5FeedConfig(), mt5_module=fake)
    feed._offset_source = None
    feed._utc_offset_seconds = 0.0
    feed._offset_calibrated = False
    return feed


def test_lagging_live_tick_stream_recalibrates_offset():
    # Broker clock/tick lag 240s at the Sunday open, server UTC+3.
    # The tick stream is live: its stamp advances with wall time.
    fake = FakeMT5(symbols=["XAUUSDm"], server_offset_seconds=3 * 3600)
    state = {"calls": 0}

    def tick(_sym):
        state["calls"] += 1
        # First read lag 240s; second read 5s later in tick time.
        stamp = int(time.time()) - 240 + 3 * 3600 \
            + (5 if state["calls"] > 1 else 0)
        return SimpleNamespace(bid=4300.0, ask=4300.24, time=stamp)

    fake.symbol_info_tick = tick
    feed = _uncalibrated_feed(fake)
    # Simulate wall time advancing between polls by backdating the
    # stored candidate: the second poll must see a live stream.
    first = feed.tick()
    assert first is None  # not yet proven live, future-gated
    cand = getattr(feed, "_offset_candidate", None)
    assert cand is not None, "lagging tick left no recalibration candidate"
    feed._offset_candidate = (cand[0], cand[1] - 5.0, cand[2])
    second = feed.tick()
    assert second is not None, "live lagging stream never calibrated"
    assert feed._utc_offset_seconds == 3 * 3600
    assert feed._offset_source == "tick"


def test_frozen_stale_tick_never_recalibrates():
    # Friday's last tick repeated all weekend: raw offset residual
    # inside the wide band, but the stamp never advances — it must
    # never calibrate (that is the stale-shift death).
    fake = FakeMT5(symbols=["XAUUSDm"], server_offset_seconds=3 * 3600)
    frozen = int(time.time()) - 240 + 3 * 3600
    fake.symbol_info_tick = lambda _s: SimpleNamespace(
        bid=4300.0, ask=4300.24, time=frozen)
    feed = _uncalibrated_feed(fake)
    assert feed.tick() is None
    cand = getattr(feed, "_offset_candidate", None)
    if cand is not None:
        feed._offset_candidate = (cand[0], cand[1] - 30.0, cand[2])
    assert feed.tick() is None
    assert feed._offset_source is None
    assert feed._utc_offset_seconds == 0.0


def _qm_frame(n, seed):
    rng = np.random.default_rng(seed)
    closes = 4300 + np.cumsum(rng.normal(0, 1.2, n))
    opens = np.concatenate([[closes[0]], closes[:-1]])
    hi = np.maximum(opens, closes) + np.abs(rng.normal(0, 0.5, n))
    lo = np.minimum(opens, closes) - np.abs(rng.normal(0, 0.5, n))
    idx = pd.date_range("2026-11-01", periods=n, freq="5min", tz="UTC")
    return pd.DataFrame(
        {"open": opens, "high": hi, "low": lo, "close": closes,
         "volume": 100.0}, index=idx)


def test_qm_window_recent_touch_parity():
    # The 1,000-bar live window must find exactly the touches the
    # full frame finds in the recent 500 bars (same ts/direction/
    # levels) — windowing changes cost, never the candidate set.
    for seed in (1, 2, 3):
        df = _qm_frame(4000, seed)
        sub = df.iloc[-1000:]
        full = QMM5Playbook().candidates(EngineContext(
            df=df, states=[], years=0.0, instrument="XAUUSDm"))
        win = QMM5Playbook().candidates(EngineContext(
            df=sub, states=[], years=0.0, instrument="XAUUSDm"))

        def key(c, frame):
            lc = c.outcome.signal.live_context
            return (str(frame.index[c.signal_index]), c.direction,
                    round(float(lc["qm_level"]), 3),
                    round(float(lc["head"]), 3),
                    round(float(lc["neckline"]), 3))

        cutoff = df.index[-500]
        assert [key(c, df) for c in full
                if df.index[c.signal_index] >= cutoff] == \
               [key(c, sub) for c in win
                if sub.index[c.signal_index] >= cutoff], seed


def test_live_qm_routes_scan_window_not_full_frame(monkeypatch):
    # The live M5 close must hand candidates() the bounded window,
    # not the full 9,987-bar frame (tick-pump block at the open).
    import goldenswing.execution.mt5_runner as runner_mod

    seen = {}

    class StubQM:
        def candidates(self, ctx):
            seen["n"] = len(ctx.df)
            return []

    monkeypatch.setattr(runner_mod, "QMM5Playbook", StubQM)
    runner = object.__new__(runner_mod.MT5Runner)
    runner.cfg = SimpleNamespace(disabled_playbooks=(), symbol="XAUUSDm")
    runner._qm_m5_disabled_noted = False
    runner._last_tick = None
    runner._qm_m5_last_logged = None
    runner._qm_m5_last_touch = None
    runner._qm_touch = None
    runner._check_native_pendings = lambda *a, **k: None
    runner._emit_eval = lambda **k: None
    frame = _qm_frame(9999, 7)
    runner._run_qm_m5(frame, {}, source="live_close")
    assert seen["n"] <= 1000, seen
