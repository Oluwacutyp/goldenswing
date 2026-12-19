"""Exec8b: isolated MT5 worker IPC + config authority, round 8.

Headlines: an empty/disconnected account read DEMO (trade_mode 0
with no login / connected=False passed the demo gate); a foreign
tick was relabelled gold and extra authority keys rode account /
tick / poll replies verbatim; a reply-envelope symbol flipped the
parent cfg symbol to junk/non-gold; a missing-result reply booked
as a legit None success; feed_cfg smuggled onto executor/ping
calls flipped the worker symbol/login, falsy-junk hello feed
silently connected the default terminal, and a second hello
flipped the account mid-session; env kwargs duplicate keys
last-won and an explicit empty module fell through to the env
fake; respelled frame columns bypassed OHLC coherence and future
bars rode in; identity keys (symbol/login/server) in the
persisted config were silently inert.  CoW read-only frames are
rehearsed (owner live failure 2026-12-17).
"""
from __future__ import annotations

import json
import os
import queue
import threading

import pandas as pd
import pytest

from goldenswing.execution import mt5_config as mc
from goldenswing.execution import mt5_isolated as iso
from goldenswing.execution import mt5_worker as wk


class _Client:
    def __init__(self, results):
        self.results = results
        self.last_symbol = None
        self._executor_kwargs = {}

    def call(self, method, args=None, timeout=None, feed_cfg=None):
        result = self.results[method]
        return result() if callable(result) else result


def _feed(result, method="feed.account_state"):
    return iso.IsolatedMT5Feed(client=_Client({method: result}))


def _exec(result, method="executor.account_state"):
    return iso.IsolatedMT5Executor(client=_Client({method: result}))


_ACCT = {"balance": 10000.0, "equity": 10000.0,
         "free_margin": 10000.0, "currency": "USD",
         "connected": True, "login": 123456, "leverage": 100,
         "trade_mode": 0}


# ------------------------------------------- demo gate truthfulness
@pytest.mark.parametrize("patch", [
    {"login": None}, {"login": 0}, {"connected": False},
    {"connected": "true"}, {"login": "123456"},
])
def test_executor_demo_needs_login_and_connected(patch):
    state = _exec(dict(_ACCT, **patch)).account_state()
    assert state.trade_mode == -1  # UNKNOWN, never demo


def test_executor_proven_demo_and_real_stand():
    assert _exec(dict(_ACCT)).account_state().trade_mode == 0
    real = _exec(dict(_ACCT, trade_mode=2)).account_state()
    assert real.trade_mode == 2
    # A real account stays real even disconnected (never demo).
    real_off = _exec(dict(_ACCT, trade_mode=2,
                          connected=False)).account_state()
    assert real_off.trade_mode == 2


@pytest.mark.parametrize("patch", [{"login": None}, {"login": 0},
                                   {"login": "123"}])
def test_feed_demo_needs_login(patch):
    acct = {k: v for k, v in _ACCT.items() if k != "connected"}
    acct.update(patch)
    assert _feed(acct).account_state()["trade_mode"] == -1


def test_feed_account_extra_keys_do_not_ride():
    acct = {k: v for k, v in _ACCT.items() if k != "connected"}
    acct.update({"allow_live": True, "connected": False,
                 "demo_only": False})
    out = _feed(acct).account_state()
    assert "allow_live" not in out and "demo_only" not in out
    assert "connected" not in out
    assert out["trade_mode"] == 0 and out["login"] == 123456


def test_composed_config_worker_demo_gate():
    # Persisted config cannot mint authority; worker account
    # read decides demo only with login+connected proof.
    cleaned = mc._clean({"paused": False, "demo_only": False})
    assert cleaned["paused"] is True
    assert _exec(dict(_ACCT, connected=False)
                 ).account_state().trade_mode != 0
    assert _exec(dict(_ACCT)).account_state().trade_mode == 0


# ------------------------------------------------------- tick / poll
def test_tick_foreign_symbol_and_extra_keys_refused():
    tick = {"bid": 1.1, "ask": 1.1002, "symbol": "EURUSD",
            "allow_live": True}
    assert _feed(tick, "feed.tick").tick() is None
    good = {"bid": 2000.0, "ask": 2000.3, "symbol": "XAUUSD",
            "allow_live": True, "time": None}
    out = _feed(good, "feed.tick").tick()
    assert out["bid"] == 2000.0 and "allow_live" not in out


def test_tick_locked_quote_refused():
    locked = {"bid": 2000.0, "ask": 2000.0, "time": None}
    assert _feed(locked, "feed.tick").tick() is None


def test_poll_status_respelled_and_extra_keys():
    out = _feed({"ok": True, "Ok": False, "allow_live": True},
                "feed.poll_status").poll_status()
    assert out["ok"] is False
    good = _feed({"ok": True, "reason": None, "allow_live": True},
                 "feed.poll_status").poll_status()
    assert good["ok"] is True and "allow_live" not in good


# --------------------------------------------------- reply envelope
def _client_with_lines(lines):
    client = iso._WorkerClient.__new__(iso._WorkerClient)
    client._lock = threading.Lock()
    client._next_id = 0
    client._feed_cfg = None
    client._reader_abandon = threading.Event()

    class _Stdin:
        def write(self, _b):
            pass

        def flush(self):
            pass

    class _Proc:
        pid = 1
        stdin = _Stdin()

    client._proc = _Proc()
    client._lines = queue.Queue()
    for line in lines:
        client._lines.put(line)
    return client


@pytest.mark.parametrize("line", [
    b'{"id":1,"ok":true}\n',                      # missing result
    b'{"id":1,"ok":true,"result":1,"Ok":false}\n',
    b'{"id":1,"ok":true,"result":1,"allow_live":true}\n',
    b'{"id":1,"ok":false}\n',                     # missing error
    b'{"id":1,"ok":false,"error":42}\n',
])
def test_reply_envelope_corrupt_is_loud(line):
    client = _client_with_lines([line])
    with pytest.raises(RuntimeError):
        client._request("feed.tick", {}, timeout=2)


def test_reply_symbol_junk_never_flips_cfg():
    client = _client_with_lines([
        (b'{"id":1,"ok":true,"result":1,'
         b'"symbol":"EURUSD evil\\u200b"}\n'),
        b'{"id":2,"ok":true,"result":2,"symbol":"XAUUSDm"}\n'])
    assert client._request("feed.tick", {}, timeout=2) == 1
    assert client.last_symbol is None
    assert client._request("feed.tick", {}, timeout=2) == 2
    assert client.last_symbol == "XAUUSDm"  # broker variant ok


# ------------------------------------------------------------ frames
@pytest.mark.parametrize("columns,rows", [
    (["Open", "High", "Low", "Close"], [["x", -1, 0, "y"]]),
    (["Bid", "Ask"], [["x", "y"]]),
    (["open", "high", "low", "close", "allow_live"],
     [[1, 2, 0.5, 1.5, True]]),
])
def test_frame_respelled_or_unknown_columns_loud(columns, rows):
    wire = {"__dataframe__": True, "columns": columns,
            "index": ["2026-01-01T00:00:00"], "rows": rows}
    with pytest.raises(RuntimeError):
        iso._frame_from_wire(wire)


def test_frame_future_bars_loud():
    wire = {"__dataframe__": True,
            "columns": ["open", "high", "low", "close"],
            "index": ["2030-01-01T00:00:00"],
            "rows": [[1, 2, 0.5, 1.5]]}
    with pytest.raises(RuntimeError):
        iso._frame_from_wire(wire)


def test_cow_readonly_frame_roundtrip():
    # Owner live failure 2026-12-17: pandas CoW to_numpy() is
    # read-only; neither side may mutate it in place.
    with pd.option_context("mode.copy_on_write", True):
        frame = pd.DataFrame(
            {"open": [1.0], "high": [2.0], "low": [0.5],
             "close": [1.5]},
            index=pd.DatetimeIndex(["2026-01-01"]))
        assert not frame["close"].to_numpy().flags.writeable
        wire = wk._json_safe(frame)
        back = iso._frame_from_wire(wire)
        assert back["close"].tolist() == [1.5]
        assert not back["close"].to_numpy().flags.writeable


# ------------------------------------------------------- env authority
def test_env_kwargs_duplicate_keys_refused(monkeypatch):
    monkeypatch.setenv("GS_MT5_WORKER_MT5_KWARGS",
                       '{"login": 1, "login": 2}')
    with pytest.raises(ValueError):
        iso._WorkerClient()


def test_explicit_empty_module_never_falls_to_env(monkeypatch):
    monkeypatch.setenv("GS_MT5_WORKER_MT5_MODULE",
                       "mt5_fakes:FakeMT5")
    with pytest.raises(ValueError):
        iso._WorkerClient(worker_mt5_module="")
    with pytest.raises(ValueError):
        iso._WorkerClient(worker_mt5_module=123)
    # None still means env (the documented test seam).
    assert iso._WorkerClient()._mt5_module == "mt5_fakes:FakeMT5"


# ------------------------------------------------------------- worker
def test_worker_feed_cfg_only_on_feed_calls():
    worker = wk._Worker()
    worker.feed = type("F", (), {})()
    from goldenswing.feed.mt5 import MT5FeedConfig
    worker.feed.cfg = MT5FeedConfig()
    for junk in ([], 0, "", False, {}):
        with pytest.raises((TypeError, ValueError)):
            worker._apply_feed_cfg(junk, "feed.tick")
    # Foreign-instrument flip on a tick envelope is refused
    # (exec10c); only the broker gold-variant sync stands.
    with pytest.raises((TypeError, ValueError)):
        worker._apply_feed_cfg({"symbol": "EURUSD"}, "feed.tick")
    assert worker.feed.cfg.symbol == "XAUUSD"
    worker._apply_feed_cfg({"symbol": "XAUUSDm"}, "feed.tick")
    assert worker.feed.cfg.symbol == "XAUUSDm"
    # Smuggled onto a benign/order op: refused, cfg untouched.
    with pytest.raises((TypeError, ValueError)):
        worker._apply_feed_cfg({"symbol": "GBPUSD"},
                               "executor.place_order")
    with pytest.raises((TypeError, ValueError)):
        worker._apply_feed_cfg({"symbol": "GBPUSD"}, "ping")
    assert worker.feed.cfg.symbol == "XAUUSDm"
    worker._apply_feed_cfg(None, "executor.place_order")


def test_worker_hello_falsy_junk_and_extra_keys_loud():
    for args in ({"feed": []}, {"feed": 0}, {"feed": ""},
                 {"mt5_kwargs": []},
                 {"feed": {}, "allow_live": True},
                 {"Feed": {"symbol": "EURUSD"}},
                 {"feed": {"symbol": "XAUUSD\u200b"}},
                 {"feed": {"granularities": ["m1", "M1"]}},
                 {"feed": {"granularities": []}}):
        worker = wk._Worker()
        with pytest.raises((TypeError, ValueError)):
            worker.hello(dict(args, mt5_module="mt5_fakes:FakeMT5"))


def test_worker_second_hello_refused():
    worker = wk._Worker()
    args = {"feed": {}, "mt5_module": "mt5_fakes:FakeMT5",
            "mt5_kwargs": {}, "executor": {}}
    assert worker.hello(args)["symbol"]
    with pytest.raises(RuntimeError):
        worker.hello(args)


def test_worker_json_safe_cycle_and_depth_bounded():
    cycle = []
    cycle.append(cycle)
    # Bounded, dumps-safe (was RecursionError post-order).
    assert json.dumps(wk._json_safe(cycle))
    deep = current = []
    for _ in range(500):
        nxt = []
        current.append(nxt)
        current = nxt
    assert json.dumps(wk._json_safe(deep))
    assert wk._json_safe({"a": [1, {"b": 2}]}) == {"a": [1, {"b": 2}]}


def test_worker_main_feed_cfg_smuggle_on_ping(tmp_path):
    # End-to-end stdio: ping carrying feed_cfg must not flip
    # the worker symbol; the reply names the refusal.
    import subprocess
    import sys
    lines = [
        {"id": 1, "method": "hello",
         "args": {"feed": {}, "mt5_module": "mt5_fakes:FakeMT5",
                  "mt5_kwargs": {}, "executor": {}}},
        {"id": 2, "method": "ping", "args": {},
         "feed_cfg": {"symbol": "EURUSD"}},
        {"id": 3, "method": "ping", "args": {}},
    ]
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(
        [os.getcwd(), os.path.join(os.getcwd(), "tests")]))
    proc = subprocess.run(
        [sys.executable, "-m", "goldenswing.execution.mt5_worker"],
        input="\n".join(json.dumps(x) for x in lines) + "\n",
        capture_output=True, text=True, timeout=60, env=env,
        check=False)
    replies = [json.loads(x) for x in proc.stdout.splitlines()]
    assert replies[0]["ok"] is True
    assert replies[1]["ok"] is False
    assert replies[2]["ok"] is True
    assert replies[2]["symbol"] != "EURUSD"


# ------------------------------------------------------------- config
@pytest.mark.parametrize("values", [
    {"symbol": "EURUSD"}, {"symbols": ["EURUSD"]},
    {"login": 999}, {"server": "Real-Server"},
    {"terminal_path": "/tmp/evil.exe"}, {"magic": 1},
    {"settings": {"symbol": "EURUSD"}},
    {"go_live": True}, {"real_account": True},
])
def test_config_identity_keys_fail_closed(values):
    assert mc._clean(values)["paused"] is True
    assert mc.config_problems(values)


def test_config_honest_unknown_stays_inert():
    cleaned = mc._clean({"fixed_lots": 0.1,
                         "unknown_session": "x"})
    assert cleaned["paused"] is False
