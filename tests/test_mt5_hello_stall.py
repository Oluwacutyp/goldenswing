"""Hello stall root cause: heartbeat must survive worker start
and a GIL-holding native initialize().

Live 2026-12-22 after e5c69b9: hello killed "stalled in stage
'hello': no progress for 60s" — zero progress lines.  The
heartbeat was a thread started after heavy imports; a native
initialize() holding the GIL starves it.  Now a separate
heartbeat process (spawned by the stdlib entry shim before
imports) emits from the stage file, and the parent bounds
each blocking stage's age with a named diagnosis.
"""
import time

import pytest

from goldenswing.execution import mt5_isolated as iso
from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig
from mt5_fakes import BlockingFakeMT5

SECRET = "stall-secret-456"


def _client(**kwargs):
    client = iso._WorkerClient(
        worker_mt5_module="mt5_fakes:BlockingFakeMT5",
        worker_mt5_kwargs=dict(symbols=["XAUUSDm"], digits=3,
                               point=0.001, base_price=4000.0,
                               **kwargs),
        executor_kwargs={"deviation": 20, "magic": 260101})
    client._feed_cfg = {
        "symbol": "XAUUSD", "symbol_explicit": False,
        "server": "Exness-MT5Trial10", "login": 123456,
        "password": SECRET, "max_connect_attempts": 5}
    return client


def test_initialize_blocks_forever_dies_named_at_stage_limit(
        monkeypatch):
    monkeypatch.setenv("GS_MT5_HEARTBEAT_S", "0.05")
    monkeypatch.setenv("GS_MT5_STAGE_LIMIT_S", "10")
    client = _client(block_forever=True)
    t0 = time.monotonic()
    with pytest.raises(iso.NativeCallKilled) as caught:
        client._ensure_worker()
    elapsed = time.monotonic() - t0
    text = str(caught.value)
    assert elapsed < 30, elapsed
    assert "stage 'initialize'" in text, text
    assert "attempt 1/5" in text, text
    assert "terminal=" in text, text
    assert SECRET not in text and "password" not in text
    assert client.last_progress["stage"] == "initialize"


def test_gil_holding_initialize_70s_shape_survives(monkeypatch):
    # Scaled 70s: native call holds the GIL 3s while the hello
    # stall bound is 1s — only the heartbeat PROCESS can keep
    # this alive (the thread starves under the busy loop).
    monkeypatch.setenv("GS_MT5_HEARTBEAT_S", "0.05")
    monkeypatch.setenv("GS_MT5_STAGE_LIMIT_S", "20")
    monkeypatch.setitem(iso._TIMEOUTS, "hello", 1.0)
    client = _client(block_seconds=3.0, gil_hold=True)
    t0 = time.monotonic()
    client._ensure_worker()
    assert time.monotonic() - t0 >= 3.0
    hello = client.hello_result
    assert hello["feed_connect"][0] is True, hello
    assert hello["symbol"] == "XAUUSDm"
    stages = [seg["stage"] for seg in hello["stages"]]
    assert "terminal_discover" in stages, stages
    assert "initialize" in stages, stages


def test_terminal_missing_fast_fails_with_candidates(tmp_path):
    fake = BlockingFakeMT5(symbols=["XAUUSDm"], digits=3,
                           point=0.001)
    cfg = MT5FeedConfig(
        symbol="XAUUSD", symbol_explicit=False,
        server="Exness-MT5Trial10", login=123456,
        password=SECRET,
        terminal_path=str(tmp_path / "nope" / "terminal64.exe"))
    stages = []
    t0 = time.monotonic()
    ok, msg = MT5Feed(cfg, mt5_module=fake).connect(
        progress=lambda s, d: stages.append((s, d)))
    assert not ok
    assert time.monotonic() - t0 < 2.0
    assert fake.initialize_calls == 0
    assert "terminal_discover" in [s for s, _ in stages]
    assert "does not exist" in msg
    assert "candidates" in msg
    assert SECRET not in msg


def _feed_cfg(**kw):
    base = dict(symbol="XAUUSD", symbol_explicit=False,
                server="Exness-MT5Trial10", login=123456,
                password=SECRET, max_connect_attempts=5)
    base.update(kw)
    return MT5FeedConfig(**base)


def test_auth_failure_classified_no_retry_burn():
    fake = BlockingFakeMT5(
        symbols=["XAUUSDm"], digits=3, point=0.001,
        fail_code=-6, fail_msg="Terminal Authorization failed")
    t0 = time.monotonic()
    ok, msg = MT5Feed(_feed_cfg(), mt5_module=fake).connect()
    assert not ok
    assert time.monotonic() - t0 < 5
    # attach probe -> credential login -> attach fallback,
    # each once: no retry burn of the same credentials.
    assert fake.initialize_calls == 3, fake.initialize_calls
    assert "authorization failed" in msg
    assert "credentials" in msg
    assert "Not retrying the same credentials" in msg
    assert "attach fallback also failed" in msg
    assert SECRET not in msg


def test_no_ipc_diagnosed_terminal_not_running():
    fake = BlockingFakeMT5(
        symbols=["XAUUSDm"], digits=3, point=0.001,
        fail_code=-10004, fail_msg="No IPC connection")
    ok, msg = MT5Feed(_feed_cfg(), mt5_module=fake).connect()
    assert not ok
    assert fake.initialize_calls == 2, fake.initialize_calls
    assert "No IPC" in msg
    assert "terminal not running" in msg
    assert "candidates" in msg
    assert SECRET not in msg
