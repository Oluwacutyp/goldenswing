"""Runner main-loop degenerate audit (runner lane 2026-12-13).

Probe-confirmed on base 46e9431: NaN pump interval raised inside
time.sleep, NaN reconnect window reconnected on every idle spin,
junk tick shapes raised KeyError/TypeError outside the pump guards
and killed the engine, a NaN bid redelivered the same stale tick
forever, a raising market-open read killed the pump, a NaN/string
max_ticks cap never ended / raised, a reused pump's cap broke
instantly, a failing tick handler spun a capped run forever, and
the restart loop's junk bound/sleep killed the loop itself.
"""
import importlib.util
import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from goldenswing.feed.mt5 import TickPump

ROOT = Path(__file__).resolve().parents[1]


def _tick(i=0, bid=4300.0):
    return {"bid": bid, "ask": bid + 0.24, "mid": bid + 0.12,
            "spread": 0.24,
            "time": datetime(2026, 12, 14, tzinfo=timezone.utc)
            + timedelta(seconds=i)}


class _Feed:
    cfg = type("C", (), {"tick_interval": 0.25})()

    def __init__(self, seq):
        self.seq = list(seq)
        self.i = 0
        self.reconnects = 0

    def tick(self):
        v = self.seq[min(self.i, len(self.seq) - 1)]
        self.i += 1
        if isinstance(v, Exception):
            raise v
        return v

    def reconnect(self):
        self.reconnects += 1
        return True, "ok"


def _pump(seq, **kw):
    kw.setdefault("interval", 0)
    kw.setdefault("sleep", lambda s: None)
    return TickPump(_Feed(seq), **kw)


def test_degenerate_interval_and_reconnect_window_sanitized():
    for iv in (float("nan"), float("inf"), -1.0, "0.25", True, 999):
        p = _pump([_tick(0), _tick(1)], interval=iv)
        assert p.interval == 0.25
        assert p.run(lambda t: None, max_ticks=1) == 1
    assert _pump([_tick()], interval=0).interval == 0  # test hook
    for ra in (float("nan"), float("inf"), -5.0, "x", True, 0):
        p = _pump([_tick()], reconnect_after_sec=ra)
        assert p.reconnect_after_sec == 120.0


def test_nan_reconnect_window_no_storm():
    clk = [0.0]

    def clock():
        clk[0] += 1
        return clk[0]

    feed = _Feed([_tick(0)])
    p = TickPump(feed, interval=0, reconnect_after_sec=float("nan"),
                 clock=clock, sleep=lambda s: None,
                 market_open=lambda: True)
    spins = [0]

    def idle():
        spins[0] += 1
        if spins[0] >= 10:
            p.stop()

    p.run(lambda t: None, on_idle=idle)
    assert feed.reconnects == 0  # 10s silence < 120s window


def test_junk_ticks_absent_never_fatal():
    bads = [{"bid": 1.0}, [1, 2], "tick",
            {**_tick(1), "time": None},
            {**_tick(1), "bid": float("nan")},
            {**_tick(1), "time": "2026-12-14"},
            {**_tick(1), "ask": 1.0},  # inverted
            {**_tick(1), "bid": True}]
    for bad in bads:
        errs = []
        p = _pump([_tick(0), bad, _tick(2)])
        got = []
        assert p.run(got.append, max_ticks=2,
                     on_error=errs.append) == 2
        assert len(got) == 2 and len(errs) == 1


def test_nan_bid_same_tick_not_redelivered():
    p = _pump([{**_tick(0), "bid": float("nan")}])
    got, errs = [], []

    def idle():
        if len(errs) >= 3:
            p.stop()

    p.run(got.append, on_idle=idle, on_error=errs.append)
    assert got == [] and len(errs) >= 3


def test_raising_market_open_and_clock_abstain():
    p = _pump([_tick(0), _tick(1)],
              market_open=lambda: (_ for _ in ()).throw(
                  RuntimeError("cal")))
    assert p.run(lambda t: None, max_ticks=2) == 2
    p = _pump([_tick(0), _tick(1)], clock=lambda: float("nan"),
              market_open=lambda: True)
    assert p.run(lambda t: None, max_ticks=2) == 2
    p = _pump([_tick(0), _tick(1)],
              clock=lambda: (_ for _ in ()).throw(RuntimeError("c")),
              market_open=lambda: True)
    assert p.run(lambda t: None, max_ticks=2) == 2


def test_max_ticks_exact_and_per_run():
    for mt, want in [(2, 2), (0, 0), (-1, 0)]:
        p = _pump([_tick(i) for i in range(5)])
        assert p.run(lambda t: None, max_ticks=mt) == want
    # Junk cap REFUSES loudly (feed-union accounting: this pin
    # originally read junk as no-cap; the feed lane's refusal
    # wins the union because a capped run silently becoming
    # uncapped is the dangerous direction — either way a NaN
    # cap never runs unbounded, which was the defect).
    for mt in (float("nan"), "2", True, 2.5):
        p = _pump([_tick(i) for i in range(5)])
        with pytest.raises(ValueError):
            p.run(lambda t: None, max_ticks=mt)
    # reused pump: cap is per run
    p = _pump([_tick(i) for i in range(10)])
    assert p.run(lambda t: None, max_ticks=2) == 2
    assert p.run(lambda t: None, max_ticks=2) == 2


def test_failing_handler_bounded_by_cap():
    p = _pump([_tick(i) for i in range(100)])
    errs = []

    def boom(t):
        raise RuntimeError("x")

    assert p.run(boom, max_ticks=2, on_error=errs.append) == 0
    assert len(errs) == 2


def test_sleep_failure_never_kills_or_spins():
    calls = [0]

    def bad_sleep(s):
        calls[0] += 1
        raise OSError("sleep")

    p = _pump([_tick(0), _tick(1)], interval=0.01, sleep=bad_sleep)
    assert p.run(lambda t: None, max_ticks=2) == 2
    assert calls[0] == 2


def _restart_mod():
    spec = importlib.util.spec_from_file_location(
        "run_mt5_runner2", ROOT / "scripts" / "run_mt5.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["run_mt5_runner2"] = mod
    spec.loader.exec_module(mod)
    return mod


class _Runner:
    journal = type("J", (), {"log_note": lambda s, m: None})()

    def __init__(self, fails):
        self.fails = fails
        self.calls = 0

    def run(self, max_ticks=None):
        self.calls += 1
        if self.calls <= self.fails:
            raise RuntimeError("die")
        return {"ticks": 0}


def test_restart_loop_junk_bound_and_sleep():
    mod = _restart_mod()
    for mr in (float("nan"), "2", True, -1, 1.5):
        r = _Runner(2)
        out = mod._run_with_restart(
            r, None, sleep_fn=lambda s: None, max_restarts=mr)
        assert out == {"ticks": 0} and r.calls == 3
    # exact bound still bounds
    r = _Runner(5)
    with pytest.raises(RuntimeError):
        mod._run_with_restart(r, None, sleep_fn=lambda s: None,
                              max_restarts=2)
    assert r.calls == 3
    # broken sleep does not kill the loop; KI still stops it
    r = _Runner(1)
    out = mod._run_with_restart(
        r, None,
        sleep_fn=lambda s: (_ for _ in ()).throw(OSError("s")),
        max_restarts=5)
    assert out == {"ticks": 0}
    r = _Runner(1)
    with pytest.raises(KeyboardInterrupt):
        mod._run_with_restart(
            r, None,
            sleep_fn=lambda s: (_ for _ in ()).throw(
                KeyboardInterrupt()),
            max_restarts=5)


def test_fail_dedupe_bounded():
    from goldenswing.execution.mt5_runner import MT5Runner
    r = object.__new__(MT5Runner)
    r._tg_fail_last = {}
    for i in range(2000):
        assert r._fail_dedupe(f"err {i} price {4300 + i}") is True
    assert len(r._tg_fail_last) <= 512
    # same key inside window dedupes
    assert r._fail_dedupe("err 1999 price 6299") is False


def test_handle_junk_mid_counted_error_not_live():
    from goldenswing.execution.mt5_runner import MT5Runner
    r = object.__new__(MT5Runner)
    r._stopped = False
    r.cfg = type("C", (), {
        "kill_switch_path": "/nonexistent-kill-switch-xyz"})()
    r._tick_count = 0
    r._tick_error_streak = 0
    r._tick_error_alerted = False
    errs = []
    r._note_tick_error = errs.append
    stats = {"ticks": 0}
    handle = r._on_tick(stats)
    for bad in ({"mid": float("nan")}, {"mid": "x"}, {}, None,
                {"mid": -5.0}, {"mid": True}):
        handle(bad)
    assert stats["ticks"] == 0 and r._tick_count == 0
    assert len(errs) == 6
    assert math.isfinite(1.0)
