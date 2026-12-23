"""P0 systemic gaps (2026-12-22 audit): connect triple-executed,
--allow-live never reaching the worker executor, custom --journal
cache-dir envelope refusal, missing isolated reconnect, and
MN1/W1 warm_one native kill taking the whole engine down.

Synthetic fakes only: FakeMT5 in the real worker subprocess, and
in-process fake feed/executor classes for the worker dispatch
seam.  No credentials, no network, no real terminal.
"""
from __future__ import annotations

import os
from types import SimpleNamespace as NS

import pytest

import goldenswing.execution.mt5_isolated as iso
import goldenswing.execution.mt5_worker as mw
from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.mt5_isolated import (
    NativeCallKilled,
    isolated_pair,
)
from goldenswing.execution.mt5_runner import (
    MT5Runner,
    MT5RunnerConfig,
)
from goldenswing.feed.mt5 import (
    MT5Feed,
    MT5FeedConfig,
    warmup_cache_dir_for_journal,
)
from mt5_fakes import FakeMT5

SECRET = "p0-secret-value"


@pytest.fixture(autouse=True)
def _clean_gs_env(monkeypatch):
    for key in list(os.environ):
        if key.startswith(("GS_", "MT5_")):
            monkeypatch.delenv(key, raising=False)


def _pair(monkeypatch, tmp_path, **kw):
    monkeypatch.setenv(
        "GS_MT5_WORKER_MT5_MODULE", "mt5_fakes:FakeMT5")
    feed_cfg = kw.pop("feed_cfg", None) or MT5FeedConfig(
        tick_interval=0.001,
        warmup_cache_dir=str(tmp_path / "cache"))
    return isolated_pair(feed_cfg, **kw)


# ------------------------------------------------- 1. single-flight
class _FakeFeed:
    instances = []

    def __init__(self, cfg, mt5_module=None):
        self.cfg = cfg
        self.connected = False
        self.connect_calls = 0
        self.reconnect_calls = 0
        _FakeFeed.instances.append(self)

    def connect(self, progress=None):
        self.connect_calls += 1
        self.connected = True
        return True, "feed attached (fallback)"

    def reconnect(self, progress=None):
        self.reconnect_calls += 1
        self.connected = True
        return True, "feed reconnected"

    def shutdown(self):
        self.connected = False


class _FakeExecutor:
    instances = []

    def __init__(self, mt5_module=None, deviation=20, magic=1,
                 allow_live=False):
        self.allow_live = allow_live
        self.connect_calls = []
        _FakeExecutor.instances.append(self)

    def connect(self, **kw):
        self.connect_calls.append(dict(kw))
        return True, "executor attached"

    def shutdown(self):
        pass


def _worker(monkeypatch, **executor_kw):
    _FakeFeed.instances = []
    _FakeExecutor.instances = []
    monkeypatch.setattr(mw, "MT5Feed", _FakeFeed)
    monkeypatch.setattr(mw, "MT5Executor", _FakeExecutor)
    worker = mw._Worker()
    hello = worker.hello({
        "feed": {"symbol": "XAUUSD", "login": 123456,
                 "password": SECRET, "server": "Broker-Demo"},
        "executor": executor_kw,
        "mt5_module": None, "mt5_kwargs": None})
    return worker, hello


def test_worker_connect_single_flight_no_credential_relogin(
        monkeypatch):
    worker, hello = _worker(monkeypatch, allow_live=True)
    feed = _FakeFeed.instances[-1]
    executor = _FakeExecutor.instances[-1]
    assert hello["feed_connect"][0] is True
    assert hello["executor_connect"][0] is True
    # Hello: feed connect once, executor attach-only, no creds.
    assert feed.connect_calls == 1
    assert len(executor.connect_calls) == 1
    assert executor.connect_calls[0].get("attach_only") is True
    assert "password" not in executor.connect_calls[0]
    assert "login" not in executor.connect_calls[0]
    # --allow-live reached the worker executor ctor.
    assert executor.allow_live is True
    # Runner-style re-dispatch (with credentials!) is a cached
    # no-op for both halves — no second initialize/login.
    ok, msg = worker.dispatch("feed.connect", {})
    assert ok is True and "single-flight" in msg
    ok, msg = worker.dispatch("executor.connect", {
        "path": None, "login": 123456, "password": SECRET,
        "server": "Broker-Demo"})
    assert ok is True and "single-flight" in msg
    assert feed.connect_calls == 1
    assert len(executor.connect_calls) == 1


def test_worker_allow_live_junk_never_arms(monkeypatch):
    for junk in ("yes", 1, [True]):
        _worker(monkeypatch, allow_live=junk)
        assert _FakeExecutor.instances[-1].allow_live is False


def test_worker_executor_attach_only_after_feed_reconnect(
        monkeypatch):
    worker, _hello = _worker(monkeypatch)
    executor = _FakeExecutor.instances[-1]
    ok, msg = worker.dispatch("feed.reconnect", {})
    assert ok is True
    assert "feed_reconnect" in msg
    assert _FakeFeed.instances[-1].reconnect_calls == 1
    # Executor re-attached attach-only, credentials stripped.
    last = executor.connect_calls[-1]
    assert last.get("attach_only") is True
    assert "password" not in last and "login" not in last


def test_isolated_connect_consumes_hello_no_redispatch(
        monkeypatch, tmp_path):
    feed, executor = _pair(monkeypatch, tmp_path)
    try:
        ok, _msg = feed.connect()
        assert ok is True
        gen = feed.client.hello_generation
        # Repeat connects consume the cached hello result.
        assert feed.connect()[0] is True
        assert executor.connect()[0] is True
        assert executor.connect()[0] is True
        assert feed.client.hello_generation == gen
        # Direct worker re-dispatch is also a cached no-op.
        result = feed.client.call(
            "executor.connect",
            {"path": None, "login": None, "password": None,
             "server": None})
        assert result[0] is True
        assert "single-flight" in result[1]
        assert feed.tick() is not None
    finally:
        feed.client.stop()


# --------------------------------------------------- 2. allow_live
def _req():
    return OrderRequest(
        symbol="XAUUSD", direction=1, volume=0.01,
        stop_loss=1990.0, entry_ref=2000.0,
        take_profit=2020.0, targets=[2020.0],
        alert_id="p0live")


def test_allow_live_reaches_worker_demo_gate(monkeypatch, tmp_path):
    # Real account in the worker: allow_live=True sends,
    # absent allow_live refuses fail-closed at the demo gate.
    feed, executor = _pair(
        monkeypatch, tmp_path, allow_live=True,
        worker_mt5_kwargs={"trade_mode": 2})
    try:
        assert executor.allow_live is True
        assert feed.connect()[0] is True
        assert executor.connect()[0] is True
        res = executor.place_order(_req())
        assert res.ok is True, res
    finally:
        feed.client.stop()
    feed, executor = _pair(
        monkeypatch, tmp_path,
        worker_mt5_kwargs={"trade_mode": 2})
    try:
        assert executor.allow_live is False
        assert feed.connect()[0] is True
        res = executor.place_order(_req())
        assert res.ok is False
        assert "demo" in res.message.lower() \
            or "allow_live" in res.message
    finally:
        feed.client.stop()


# ------------------------------------------- 3. cache single owner
def test_cache_dir_for_journal_custom_path(monkeypatch, tmp_path):
    journal = tmp_path / "elsewhere" / "my_journal.jsonl"
    assert warmup_cache_dir_for_journal(journal) == str(
        tmp_path / "elsewhere" / "warmup_cache")
    monkeypatch.setenv(
        "GS_MT5_WARMUP_CACHE_DIR", str(tmp_path / "pinned"))
    assert warmup_cache_dir_for_journal(journal) == str(
        tmp_path / "pinned")
    monkeypatch.setenv("GS_MT5_WARMUP_CACHE", "off")
    assert warmup_cache_dir_for_journal(journal) is None


def _runner(tmp_path, monkeypatch, feed, executor, **cfg_kw):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "custom" / "mt5_journal.jsonl",
        risk_state_path=tmp_path / "custom" / "mt5_risk.json",
        kill_switch_path=tmp_path / "custom" / "mt5_KILL",
        tick_interval=0.001, poll_interval_seconds=0.01,
        news_pause_enabled=False, **cfg_kw)
    runner = MT5Runner(config=cfg, feed=feed, executor=executor,
                       senders=[])
    monkeypatch.setattr(
        MT5Runner, "_tg_api", lambda self, m, p: {})
    monkeypatch.setattr(
        MT5Runner, "_get_playbooks", lambda self: [])
    return runner


def test_custom_journal_preset_cache_no_envelope_refusal(
        monkeypatch, tmp_path):
    # Isolated feed preset cache (outside the journal dir) +
    # custom journal: the runner must not overwrite the cache
    # dir after hello — that split made the worker refuse the
    # warm_one envelope with TypeError and restart-loop.
    preset = tmp_path / "preset_cache"
    feed, executor = _pair(
        monkeypatch, tmp_path,
        feed_cfg=MT5FeedConfig(
            tick_interval=0.001,
            warmup_cache_dir=str(preset)))
    runner = _runner(tmp_path, monkeypatch, feed, executor)
    try:
        runner.run(max_ticks=1)
        assert feed.cfg.warmup_cache_dir == str(preset)
        assert "H1" in runner._stack.frames
    finally:
        feed.client.stop()


# ---------------------------------------------------- 4. reconnect
def test_isolated_reconnect_via_worker_stage_named(
        monkeypatch, tmp_path):
    feed, executor = _pair(monkeypatch, tmp_path)
    try:
        assert feed.connect()[0] is True
        assert executor.connect()[0] is True
        ok, msg = feed.reconnect()
        assert ok is True, msg
        assert "feed_reconnect" in msg
        assert feed.connected is True
        # Pair still whole after reconnect: tick + book read.
        assert feed.tick() is not None
        assert executor.positions() == []
        # Connect after reconnect stays single-flight.
        assert executor.connect()[0] is True
    finally:
        feed.client.stop()


def test_isolated_reconnect_worker_death_is_named_not_raised():
    feed = iso.IsolatedMT5Feed.__new__(iso.IsolatedMT5Feed)
    feed.cfg = MT5FeedConfig()
    feed._connected = True

    def _dead(*a, **k):
        raise NativeCallKilled("feed.reconnect", {}, 4242,
                               "pipe closed (EOF)")

    feed.client = NS(call=_dead, last_symbol=None,
                     hello_generation=1)
    ok, msg = feed.reconnect()
    assert ok is False
    assert "feed_reconnect" in msg
    assert feed.connected is False


# ---------------------------------------------- 5. macro warm kill
class _FakeExecutorDirect:
    allow_live = False

    def connect(self, **kw):
        return True, "fake connected"

    def positions(self, symbol=None):
        return []

    def pending_orders(self, symbol=None):
        return []


def _direct_runner(tmp_path, monkeypatch, kill_tfs):
    feed = MT5Feed(
        MT5FeedConfig(tick_interval=0.001),
        mt5_module=FakeMT5(tick_script=[
            (2000.0, 2000.30, 0), (2000.10, 2000.40, 1)]))
    real_warm_one = feed.warm_one

    def warm_one(tf):
        if tf in kill_tfs:
            raise NativeCallKilled(
                "feed.warm_one", {"tf": tf}, 4242,
                "stalled in stage 'warmup_" + tf + "'")
        return real_warm_one(tf)

    feed.warm_one = warm_one
    runner = _runner(
        tmp_path, monkeypatch, feed, _FakeExecutorDirect())
    progress = []
    monkeypatch.setattr(
        MT5Runner, "_send_startup_progress",
        lambda self, msg: progress.append(msg))
    return runner, progress


def test_macro_warm_kill_degrades_engine_starts(
        tmp_path, monkeypatch):
    runner, progress = _direct_runner(
        tmp_path, monkeypatch, {"W1", "MN1"})
    runner.run(max_ticks=1)
    assert "H1" in runner._stack.frames
    assert any("MN1" in m and "DEGRADED" in m for m in progress)
    journal = (tmp_path / "custom" / "mt5_journal.jsonl") \
        .read_text(encoding="utf-8")
    assert "MN1 DEGRADED" in journal
    assert "W1 DEGRADED" in journal
    # Retry-later: the refresh loop recovers the missing macro
    # TFs on the first tick and clears the degraded label.
    assert runner._warm_degraded_tfs == {}
    assert "recovered from degraded" in journal


def test_core_warm_kill_still_fatal(tmp_path, monkeypatch):
    runner, _progress = _direct_runner(
        tmp_path, monkeypatch, {"H1"})
    with pytest.raises(NativeCallKilled):
        runner.run(max_ticks=1)
