"""Staged hello: slow login, Exness suffix, heartbeat, redaction.

Live failure 2026-12-22: hello (symbol XAUUSD non-explicit,
server Exness-MT5Trial10) gave no reply in 180s and the parent
killed the worker, dumping the full config.  Root causes: five
native login attempts with sleeps, a second executor login, no
progress, and plain-symbol probing on a suffix broker.
"""
import os
import time

import pytest

from goldenswing.execution import mt5_isolated as iso
from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig
from mt5_fakes import SlowLoginFakeMT5

SECRET = "synthetic-secret-value-123"


def _cfg(**kw):
    base = dict(symbol="XAUUSD", symbol_explicit=False,
                server="Exness-MT5Trial10", login=123456,
                password=SECRET)
    base.update(kw)
    return MT5FeedConfig(**base)


def test_exness_suffix_resolved_fast_and_learned(tmp_path):
    fake = SlowLoginFakeMT5(symbols=["XAUUSDm"], digits=3,
                            point=0.001, base_price=4000.0)
    cfg = _cfg(warmup_cache_dir=str(tmp_path))
    feed = MT5Feed(cfg, mt5_module=fake)
    stages = []
    t0 = time.monotonic()
    ok, msg = feed.connect(progress=lambda s, d: stages.append(s))
    assert ok, msg
    assert time.monotonic() - t0 < 5
    assert cfg.symbol == "XAUUSDm"
    assert "XAUUSD -> XAUUSDm" in msg
    assert fake.initialize_calls == 1
    assert "symbol_resolve" in stages and stages[-1] == "done"
    assert (tmp_path / "mt5_symbol_map.json").exists()
    # Learned: second feed resolves via the persisted mapping.
    fake2 = SlowLoginFakeMT5(symbols=["XAUUSDm"], digits=3,
                             point=0.001, base_price=4000.0)
    cfg2 = _cfg(warmup_cache_dir=str(tmp_path))
    ok, msg = MT5Feed(cfg2, mt5_module=fake2).connect()
    assert ok and cfg2.symbol == "XAUUSDm" and "learned" in msg


def test_explicit_symbol_never_second_guessed():
    fake = SlowLoginFakeMT5(symbols=["XAUUSDm"], digits=3,
                            point=0.001)
    cfg = _cfg(symbol_explicit=True)
    ok, msg = MT5Feed(cfg, mt5_module=fake).connect()
    assert not ok and cfg.symbol == "XAUUSD"
    assert "explicit" in msg


def test_connect_budget_bounds_retry_multiplication():
    fake = SlowLoginFakeMT5(login_delay=0.4, fail_times=99,
                            symbols=["XAUUSDm"])
    stages = []
    t0 = time.monotonic()
    ok, msg = MT5Feed(_cfg(), mt5_module=fake).connect(
        progress=lambda s, d: stages.append(s), budget_seconds=1.0)
    elapsed = time.monotonic() - t0
    assert not ok
    assert elapsed < 3.0, elapsed          # not 5 attempts + sleeps
    assert fake.initialize_calls <= 3
    assert "budget" in msg and SECRET not in msg
    assert "initialize" in stages


def test_slow_login_hello_progresses_not_killed(monkeypatch):
    monkeypatch.setenv("GS_MT5_HEARTBEAT_S", "0.05")
    client = iso._WorkerClient(
        worker_mt5_module="mt5_fakes:SlowLoginFakeMT5",
        worker_mt5_kwargs=dict(login_delay=1.2,
                               symbols=["XAUUSDm"], digits=3,
                               point=0.001, base_price=4000.0),
        executor_kwargs={"deviation": 20, "magic": 260101})
    client._feed_cfg = {
        "symbol": "XAUUSD", "symbol_explicit": False,
        "server": "Exness-MT5Trial10", "login": 123456,
        "password": SECRET, "max_connect_attempts": 5}
    t0 = time.monotonic()
    client._ensure_worker()               # hello: 1.2s native login
    elapsed = time.monotonic() - t0
    hello = client.hello_result
    assert hello["feed_connect"][0] is True, hello
    assert hello["symbol"] == "XAUUSDm"
    assert "attach_only" in hello["executor_connect"][1]
    assert hello["stages"], hello
    assert client.last_progress is not None
    assert elapsed < 30
    # Warmup streams per-TF progress, huge roster included.
    frames = client.call("feed.warm_start_all", {}, timeout=60)
    assert frames and all(
        len(f.get("rows", [])) > 0 for f in frames.values()), frames


def test_kill_report_never_dumps_config_or_password():
    args = {"feed": {"symbol": "XAUUSD",
                     "server": "Exness-MT5Trial10",
                     "login": 123456, "password": SECRET,
                     "max_connect_attempts": 5,
                     "warm_bars": {"M5": 10000}},
            "executor": {"deviation": 20, "magic": 260101},
            "mt5_module": None, "mt5_kwargs": None}
    exc = iso.NativeCallKilled("hello", args, 2072,
                               "stalled in stage 'initialize'")
    text = str(exc)
    assert SECRET not in text
    assert "password" not in text
    assert "123456" not in text
    assert "warm_bars" not in text
    assert "XAUUSD" in text and "Exness-MT5Trial10" in text
