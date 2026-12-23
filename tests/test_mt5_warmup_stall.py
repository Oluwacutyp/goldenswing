"""Warmup stall/cache root fixes (live 2026-12-22 MN1).

History fetched D1..W1, then MN1 copy_rates stalled and the
parent killed stage 'hello' at 60s: warmup progress notices
(Telegram) never reset the parent stall detector, warm_one
had no stall entry, warmup stages were not blocking stages,
short MN1/W1 frames were never cached, and hello cfg carried
warmup_cache_dir=None.  Now: per-TF warmup_<TF> stage publish
before every copy_rates chunk/delta via the heartbeat
process, chunked fetches, cache default ON on the production
path, cache-hit resume with no native call when no newer
closed bar can exist, degraded frames banked.
"""
import time

import pytest

from goldenswing.execution import mt5_isolated as iso
from goldenswing.feed.mt5 import (
    MT5Feed, MT5FeedConfig, default_warmup_cache_dir)
from mt5_fakes import BlockingFakeMT5, FakeMT5


def _feed(fake, cache, **kw):
    return MT5Feed(
        MT5FeedConfig(symbol="XAUUSDm", tick_interval=0.001,
                      warmup_cache_dir=str(cache), **kw),
        mt5_module=fake)


def test_warmup_stages_publish_before_copy_rates(tmp_path):
    fake = BlockingFakeMT5(symbols=["XAUUSDm"], digits=3,
                           point=0.001, base_price=4000.0)
    stages = []
    frame = _feed(fake, tmp_path / "c").warm_one(
        "MN1", progress=lambda s, d: stages.append((s, d)))
    assert len(frame) > 0
    assert stages[0][0] == "warmup_MN1"
    details = [d for _s, d in stages]
    assert any("cache_load" in d for d in details), details
    assert any("copy_rates" in d and "chunk" in d
               or "full_fetch" in d for d in details), details
    assert any(d.startswith("done") for d in details), details


def test_chunked_fetch_positions_and_progress(tmp_path):
    fake = BlockingFakeMT5(symbols=["XAUUSDm"], digits=3,
                           point=0.001, base_price=4000.0)
    feed = _feed(fake, tmp_path / "c",
                 warm_bars={"M5": 2500})
    stages = []
    frame = feed.warm_one(
        "M5", progress=lambda s, d: stages.append((s, d)))
    assert len(frame) >= 2499
    positions = [(pos, n) for _s, _tf, pos, n in fake.copy_calls]
    assert positions == [(1500, 1000), (500, 1000), (0, 500)], \
        positions
    assert sum("chunk" in d and "attempt" in d
               for _s, d in stages) == 3, stages


def test_cache_hit_restart_fast_no_native_call(tmp_path):
    cache = tmp_path / "c"
    fake = BlockingFakeMT5(symbols=["XAUUSDm"], digits=3,
                           point=0.001, base_price=4000.0)
    first = _feed(fake, cache).warm_one("MN1")
    assert len(first) > 0
    # Restart: terminal copy_rates now blocks forever — the
    # cache must serve with no native call (no newer closed
    # MN1 bar can exist yet).
    fake2 = BlockingFakeMT5(
        symbols=["XAUUSDm"], digits=3, point=0.001,
        base_price=4000.0, block_copy_tf="MN1",
        block_copy_forever=True)
    stages = []
    t0 = time.monotonic()
    second = _feed(fake2, cache).warm_one(
        "MN1", progress=lambda s, d: stages.append((s, d)))
    assert time.monotonic() - t0 < 5
    assert len(second) == len(first)
    assert fake2.copy_calls == []
    assert any("cache_hit" in d for _s, d in stages), stages


def test_short_frame_banked_and_resumed(tmp_path):
    cache = tmp_path / "c"

    class ShortFake(BlockingFakeMT5):
        def copy_rates_from_pos(self, symbol, timeframe,
                                start_pos, count):
            arr = super().copy_rates_from_pos(
                symbol, timeframe, start_pos, count)
            return arr[-200:]  # MN1 want=300, terminal has 200

    fake = ShortFake(symbols=["XAUUSDm"], digits=3,
                     point=0.001, base_price=4000.0)
    first = _feed(fake, cache).warm_one("MN1")
    assert 0 < len(first) <= 200
    fake2 = BlockingFakeMT5(
        symbols=["XAUUSDm"], digits=3, point=0.001,
        base_price=4000.0, block_copy_tf="MN1",
        block_copy_forever=True)
    second = _feed(fake2, cache).warm_one("MN1")
    assert len(second) == len(first)
    assert fake2.copy_calls == []


def test_cache_default_on_and_opt_out(monkeypatch, tmp_path):
    monkeypatch.delenv("GS_MT5_WARMUP_CACHE", raising=False)
    monkeypatch.setenv("GS_MT5_WARMUP_CACHE_DIR",
                       str(tmp_path / "pinned"))
    assert default_warmup_cache_dir() == str(tmp_path / "pinned")
    feed = iso.IsolatedMT5Feed(MT5FeedConfig(symbol="XAUUSD"))
    try:
        assert feed.cfg.warmup_cache_dir == str(tmp_path / "pinned")
    finally:
        feed.client.stop()
    monkeypatch.setenv("GS_MT5_WARMUP_CACHE", "off")
    assert default_warmup_cache_dir() is None


def test_parent_blocking_stage_and_timeout():
    assert iso._is_blocking_stage("warmup_MN1")
    assert iso._is_blocking_stage("warmup:M30")
    assert iso._is_blocking_stage("initialize")
    assert not iso._is_blocking_stage("hello")
    assert iso._TIMEOUTS["feed.warm_one"] >= 120.0
    # Import stages are not native calls: a scaled native
    # limit (3s) must not kill a healthy worker mid-import,
    # while native stages keep the configured limit exactly.
    assert iso._stage_limit_for("worker_start", 3.0) >= 60.0
    assert iso._stage_limit_for("mt5_import", 3.0) >= 60.0
    assert iso._stage_limit_for("warmup_MN1", 3.0) == 3.0
    assert iso._stage_limit_for("initialize", 10.0) == 10.0


def _client(tmp_path, **kwargs):
    client = iso._WorkerClient(
        worker_mt5_module="mt5_fakes:BlockingFakeMT5",
        worker_mt5_kwargs=dict(symbols=["XAUUSDm"], digits=3,
                               point=0.001, base_price=4000.0,
                               **kwargs),
        executor_kwargs={"deviation": 20, "magic": 260101})
    client._feed_cfg = {
        "symbol": "XAUUSD", "symbol_explicit": False,
        "server": "Exness-MT5Trial10", "login": 123456,
        "password": "x", "max_connect_attempts": 5,
        "warmup_cache_dir": str(tmp_path / "cache")}
    return client


def test_mn1_copy_rates_blocks_forever_dies_named(
        monkeypatch, tmp_path):
    monkeypatch.setenv("GS_MT5_HEARTBEAT_S", "0.05")
    monkeypatch.setenv("GS_MT5_STAGE_LIMIT_S", "3")
    client = _client(tmp_path, block_copy_tf="MN1",
                     block_copy_forever=True)
    try:
        client._ensure_worker()
        t0 = time.monotonic()
        with pytest.raises(iso.NativeCallKilled) as caught:
            client.call("feed.warm_one", {"tf": "MN1"},
                        feed_cfg=client._feed_cfg)
        assert time.monotonic() - t0 < 30
        text = str(caught.value)
        assert "warmup_MN1" in text, text
        assert "copy_rates" in text, text
        assert client.last_progress["stage"] == "warmup_MN1"
    finally:
        client.stop()


def test_slow_gil_copy_rates_survives_via_heartbeat(
        monkeypatch, tmp_path):
    # Scaled M30-77s: copy_rates holds the GIL 3s while the
    # warm_one stall bound is 1s — heartbeat process progress
    # (warmup_M30) must keep it alive.
    monkeypatch.setenv("GS_MT5_HEARTBEAT_S", "0.05")
    monkeypatch.setenv("GS_MT5_STAGE_LIMIT_S", "20")
    monkeypatch.setitem(iso._TIMEOUTS, "feed.warm_one", 1.0)
    client = _client(tmp_path, block_copy_tf="M30",
                     block_copy_seconds=3.0, gil_hold=True)
    try:
        client._ensure_worker()
        t0 = time.monotonic()
        result = client.call("feed.warm_one", {"tf": "M30"},
                             feed_cfg=client._feed_cfg)
        assert time.monotonic() - t0 >= 3.0
        assert result["__dataframe__"] is True
        assert client.last_progress["stage"] == "warmup_M30"
    finally:
        client.stop()
