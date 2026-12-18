"""Exec round9 slice B audit: isolated wire + paper executors.

Forged/aliased wire frames, secret leakage, demo authority,
and paper fills/equity minted from degenerate inputs must
fail closed named; the honest path still works.
"""
from __future__ import annotations

import json
import queue
from types import SimpleNamespace as NS

import pandas as pd
import pytest

import goldenswing.execution.mt5_isolated as iso
import goldenswing.execution.mt5_worker as wk
from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.exness_paper import ExnessPaperExecutor
from goldenswing.execution.paper import PaperExecutor

SECRET = "hunter2secret9b"


def _req(**kw):
    base = {"symbol": "XAUUSD", "direction": 1, "volume": 0.01,
            "stop_loss": 3990.0, "entry_ref": 4000.0,
            "targets": [4010.0], "alert_id": "a1",
            "bar_index": 0}
    base.update(kw)
    return OrderRequest(**base)


def _bar(idx=1, o=4000.0, h=4001.0, l=3999.0, c=4000.5):
    return {"index": idx, "open": o, "high": h, "low": l,
            "close": c}


class _FakeClient:
    def __init__(self, result):
        self.result = result
        self.last_symbol = None
        self.calls = []

    def call(self, method, args=None, timeout=None,
              feed_cfg=None):
        self.calls.append((method, args, feed_cfg))
        return self.result


def _executor(result):
    ex = iso.IsolatedMT5Executor.__new__(iso.IsolatedMT5Executor)
    ex.client = _FakeClient(result)
    ex.deviation, ex.magic = 20, 260101
    return ex


def _feed(result, symbol="XAUUSD"):
    feed = iso.IsolatedMT5Feed.__new__(iso.IsolatedMT5Feed)
    feed.client = _FakeClient(result)
    feed.cfg = NS(symbol=symbol, password=SECRET, login=111)
    feed._connected = False
    return feed


# ------------------------------------------------------- secret leakage
def test_native_kill_never_carries_password():
    exc = iso.NativeCallKilled(
        "executor.connect",
        {"login": 111, "password": SECRET,
         "feed": {"password": SECRET, "api_token": SECRET}},
        999, "EOF")
    assert SECRET not in str(exc)
    assert SECRET not in repr(exc.call_args)
    seen = []
    client = iso._WorkerClient.__new__(iso._WorkerClient)
    client.marker_path = None
    client.on_native_kill = seen.append
    client._report_kill(exc)
    assert seen and SECRET not in str(seen[0])


def test_feed_cfg_password_not_riding_every_feed_call():
    client = iso._WorkerClient.__new__(iso._WorkerClient)
    client._proc = NS(pid=1, stdin=_Capture())
    client._lines = queue.Queue()
    client._lines.put(b'{"id":1,"ok":true,"result":null}\n')
    client._next_id = 0
    client._feed_cfg = {"symbol": "XAUUSD", "password": SECRET,
                        "login": 111}
    client._request("feed.tick", {}, timeout=2,
                    feed_cfg=dict(client._feed_cfg))
    sent = client._proc.stdin.data.decode()
    assert SECRET not in sent
    # stored cfg keeps credentials for a respawn hello
    assert client._feed_cfg["password"] == SECRET


class _Capture:
    def __init__(self):
        self.data = b""

    def write(self, data):
        self.data += data

    def flush(self):
        pass


def test_worker_json_safe_redacts_secrets_and_generators():
    out = wk._json_safe({"password": SECRET, "Pass_word": SECRET,
                         "allow_live": True, "balance": 5})
    assert SECRET not in json.dumps(out)
    assert out["balance"] == 5

    def dying():
        yield 1
        raise RuntimeError("boom")

    assert wk._json_safe(dying()) is None
    assert wk._json_safe(object()) is None


def test_worker_error_reply_scrubs_password(monkeypatch):
    worker = wk._Worker()
    worker.feed = NS(cfg=NS(symbol="XAUUSD", password=SECRET))

    def boom(method, args):
        raise RuntimeError(f"connect failed password={SECRET}")

    monkeypatch.setattr(worker, "dispatch", boom)
    lines = iter(['{"id":1,"method":"feed.tick","args":{}}\n', ""])
    written = []
    monkeypatch.setattr(wk.sys, "stdin",
                        NS(readline=lambda n=-1: next(lines)))
    monkeypatch.setattr(
        wk.sys, "stdout",
        NS(write=written.append, flush=lambda: None))
    assert wk.main() == 0
    assert SECRET not in "".join(written)


# ------------------------------------------------- demo / identity authority
def test_reply_symbol_foreign_never_flips_cfg():
    feed = _feed({"bid": 4000, "ask": 4000.2})
    feed.client.last_symbol = "EURUSD"
    feed._sync_symbol()
    assert feed.cfg.symbol == "XAUUSD"
    feed.client.last_symbol = "XAUUSDJPY"
    feed._sync_symbol()
    assert feed.cfg.symbol == "XAUUSD"
    feed.client.last_symbol = "XAUUSDm"   # broker variant: honest
    feed._sync_symbol()
    assert feed.cfg.symbol == "XAUUSDm"


def test_worker_feed_cfg_cannot_flip_credentials():
    worker = wk._Worker()
    worker.feed = NS(cfg=wk._feed_cfg(
        {"symbol": "XAUUSD", "login": 111, "password": SECRET,
         "server": "Demo"}))
    with pytest.raises((TypeError, ValueError)):
        worker._apply_feed_cfg(
            {"symbol": "XAUUSD", "login": 222,
             "password": "other", "server": "Live"},
            "feed.tick")
    # redacted envelope (password None) preserves identity
    worker._apply_feed_cfg(
        {"symbol": "XAUUSDm", "login": 111, "password": None,
         "server": "Demo"}, "feed.tick")
    assert worker.feed.cfg.password == SECRET
    assert worker.feed.cfg.symbol == "XAUUSDm"


def test_worker_hello_connect_identity_mismatch_refused():
    worker = wk._Worker()
    with pytest.raises((TypeError, ValueError, RuntimeError)):
        worker.hello({
            "feed": {"symbol": "XAUUSD", "login": 111,
                     "password": SECRET, "server": "Demo"},
            "executor": {"connect": {"login": 222,
                                     "password": "x",
                                     "server": "Live"}},
            "mt5_module": None, "mt5_kwargs": None})


def test_worker_dispatch_allowlist_only():
    worker = wk._Worker()
    worker.feed = NS(cfg=NS(symbol="XAUUSD"), tick=lambda: {"bid": 1},
                     shutdown=lambda: None, secret_method=lambda: 1)
    worker.executor = NS()
    assert worker.dispatch("feed.tick", {}) == {"bid": 1}
    with pytest.raises(RuntimeError):
        worker.dispatch("feed.secret_method", {})


# ------------------------------------------------------------ wire frames
@pytest.mark.parametrize("columns,rows", [
    (["close"], [[1e12]]),
    (["close"], [[-5]]),
    (["bid"], [[1e12]]),
    (["bid", "ask"], [[0.0001, 1e7]]),          # absurd spread
    (["open", "high", "low", "close"],
     [[0.0001, 1e7, 0.0001, 0.0001]]),          # absurd range
    (["open", "high", "low", "close", "spread"],
     [[100, 101, 99, 100, 1e12]]),
    (["open", "high", "low", "close", "volume"],
     [[100, 101, 99, 100, 1e308]]),
    (["time", "close"], [[{"allow_live": True}, 100]]),
    (["flags", "close"], [[{"allow_live": True}, 100]]),
    ([], [[]]),
])
def test_frame_degenerate_columns_loud(columns, rows):
    wire = {"__dataframe__": True, "columns": columns,
            "index": ["2026-01-01T00:00:00"], "rows": rows}
    with pytest.raises(RuntimeError):
        iso._frame_from_wire(wire)


def test_frame_honest_and_cow_readonly_roundtrip():
    with pd.option_context("mode.copy_on_write", True):
        frame = pd.DataFrame(
            {"open": [4000.0], "high": [4001.0], "low": [3999.0],
             "close": [4000.5], "tick_volume": [10.0],
             "spread": [20.0]},
            index=pd.DatetimeIndex(["2026-01-01"]))
        assert not frame["close"].to_numpy().flags.writeable
        back = iso._frame_from_wire(wk._json_safe(frame))
        assert back["close"].tolist() == [4000.5]
        assert not back["close"].to_numpy().flags.writeable


def test_tick_mid_spread_derived_never_trusted():
    tick = iso._tick_from_wire(
        {"bid": 4000, "ask": 4000.2, "mid": 1, "spread": 999,
         "allow_live": True, "password": SECRET},
        symbol="XAUUSD")
    assert tick["mid"] == pytest.approx(4000.1)
    assert tick["spread"] == pytest.approx(0.2)
    assert "allow_live" not in tick and "password" not in tick


def test_duplicate_and_out_of_order_replies_skipped():
    client = iso._WorkerClient.__new__(iso._WorkerClient)
    client._proc = NS(pid=1, stdin=_Capture())
    client._lines = queue.Queue()
    client._next_id = 0
    client._feed_cfg = None
    for line in (b'{"id":99,"ok":true,"result":"future"}\n',
                 b'{"id":1,"ok":true,"result":"mine"}\n'):
        client._lines.put(line)
    assert client._request("feed.tick", {}, timeout=2) == "mine"
    # duplicate of the consumed reply never answers the next call
    client._lines.put(b'{"id":1,"ok":true,"result":"dup"}\n')
    client._lines.put(b'{"id":2,"ok":true,"result":"next"}\n')
    assert client._request("feed.tick", {}, timeout=2) == "next"


# ------------------------------------------------------- wire book / fills
@pytest.mark.parametrize("direction,sl,tp", [
    (1, 5000.0, 6000.0), (-1, 3000.0, 3500.0)])
def test_wire_position_wrong_side_sl_loud(direction, sl, tp):
    with pytest.raises(RuntimeError):
        iso.IsolatedMT5Executor._wire_position(
            {"ticket": 5, "symbol": "XAUUSD",
             "direction": direction, "volume": 0.01,
             "entry_price": 4000, "sl": sl, "tp": tp}, "XAUUSD")


def test_wire_position_epsilon_volume_loud():
    with pytest.raises(RuntimeError):
        iso.IsolatedMT5Executor._wire_position(
            {"ticket": 5, "symbol": "XAUUSD", "direction": 1,
             "volume": 1e-8, "entry_price": 4000, "sl": 3990},
            "XAUUSD")


def test_feed_open_positions_wrong_side_sl_and_junk_time_loud():
    feed = _feed([{"ticket": 5, "symbol": "XAUUSD",
                   "direction": 1, "volume": 0.01,
                   "entry_price": 4000, "sl": 5000,
                   "open_time": {"password": SECRET}}])
    # _call goes through _feed_cfg/asdict on NS cfg: bypass it
    feed._call = lambda *a, **k: feed.client.result
    with pytest.raises(RuntimeError):
        feed.open_positions()


def test_wire_fill_epsilon_volume_and_crossed_bidask():
    res = iso.IsolatedMT5Executor._wire_result(
        {"ok": True, "ticket": 5, "price": 4000,
         "volume": 1e-8, "retcode": 10009}, "place_order",
        need_fill=True, max_volume=0.01, done_retcodes=(10009,))
    assert not res.ok
    res = iso.IsolatedMT5Executor._wire_result(
        {"ok": True, "ticket": 5, "price": 4000,
         "volume": 0.01, "retcode": 10009, "bid": 5000,
         "ask": 1}, "place_order", need_fill=True,
        max_volume=0.01, done_retcodes=(10009,))
    assert res.ok and res.bid is None and res.ask is None


def test_market_fill_foreign_scale_price_unknown():
    ex = _executor({"ok": True, "ticket": 5, "price": 0.0001,
                    "volume": 0.01, "retcode": 10009})
    res = ex.place_order(_req())
    assert not res.ok
    assert res.reason_code == "order.unknown_broker"
    honest = _executor({"ok": True, "ticket": 5, "price": 4000.2,
                        "volume": 0.01, "retcode": 10009})
    assert honest.place_order(_req()).ok


def test_feed_arg_validation_warm_fetch_range():
    feed = _feed(None)
    feed._call = lambda *a, **k: None
    with pytest.raises(TypeError):
        feed.warm_one("m1")
    with pytest.raises(TypeError):
        feed.fetch_new_all({"m1": "2026-01-01"})
    with pytest.raises(TypeError):
        feed.bars_range("M1", "not-a-date", "2026-01-02")


# ------------------------------------------------------------------- paper
@pytest.mark.parametrize("kind,price", [("limit", 3995.0),
                                        ("stop", 4005.0)])
def test_paper_never_converts_pending_to_market(kind, price):
    for cls in (PaperExecutor, ExnessPaperExecutor):
        paper = cls()
        res = paper.place_order(
            _req(order_kind=kind, order_price=price))
        assert not res.ok and res.reason_code
        assert paper.advance(_bar()) == []
        assert paper.positions() == []


def test_paper_imported_pending_never_fills_as_market():
    paper = PaperExecutor()
    paper.import_state({"pending_orders": [[7, {
        "symbol": "XAUUSD", "direction": 1, "volume": 0.01,
        "stop_loss": 3990.0, "entry_ref": 4000.0,
        "order_kind": "limit", "order_price": 3995.0,
        "alert_id": "imp1"}]]})
    events = paper.advance(_bar())
    assert not any(e["kind"] == "fill" for e in events)
    assert paper.positions() == []


def test_paper_foreign_scale_bar_mints_no_fill_or_close():
    paper = PaperExecutor()
    assert paper.place_order(_req(
        direction=-1, stop_loss=4010.0,
        targets=[3990.0], alert_id="s1")).ok
    assert paper.advance(_bar(c=4000.0))[0]["kind"] == "fill"
    assert paper.close_position(1).ok
    events = paper.advance(_bar(2, o=10, h=11, l=9, c=10))
    assert not any(e["kind"] == "close" for e in events)
    assert paper.account_state().balance == pytest.approx(10000.0)
    assert len(paper.positions()) == 1
    # honest next bar still closes it
    events = paper.advance(_bar(3, o=3999, h=4000, l=3998,
                                c=3999))
    assert any(e["kind"] == "close" for e in events)


def test_paper_first_bar_foreign_scale_no_fill():
    paper = PaperExecutor()
    assert paper.place_order(_req(targets=[])).ok
    events = paper.advance(_bar(o=10, h=11, l=9, c=10))
    assert not any(e["kind"] == "fill" for e in events)
    assert paper.positions() == []


def test_paper_aliased_position_counts_once_in_equity():
    paper = PaperExecutor()
    assert paper.place_order(_req()).ok
    paper.advance(_bar(c=4000.0))
    pos = next(iter(paper._tracked.values()))
    paper._tracked[999] = pos          # same object, two tickets
    paper._last_close["XAUUSD"] = 4100.0
    equity = paper.account_state().equity
    assert equity == pytest.approx(10000.0 + 99.775, abs=0.01)


def test_paper_generator_targets_refused_not_dropped():
    paper = PaperExecutor()
    res = paper.place_order(_req(targets=(t for t in [4010.0])))
    assert not res.ok


def test_paper_positions_junk_stop_no_fabricated_risk():
    paper = PaperExecutor()
    assert paper.place_order(_req()).ok
    paper.advance(_bar(c=4000.0))
    pos = next(iter(paper._tracked.values()))
    pos.stop0 = "junk"
    pos.trail_level = None
    shown = paper.positions()
    assert shown[0].sl is None
    assert shown[0].risk_money == 0.0


def test_paper_honest_path_still_works():
    paper = PaperExecutor()
    assert paper.place_order(_req()).ok
    events = paper.advance(_bar())
    assert events[0]["kind"] == "fill"
    assert len(paper.positions()) == 1
    assert paper.account_state().equity > 0


def test_composed_forged_wire_no_live_vote():
    # Forged tick + forged account + foreign symbol sync:
    # nothing here may read as a live/demo authority grant.
    feed = _feed({"balance": 100, "equity": 100,
                  "free_margin": 100, "currency": "USD",
                  "login": 0, "trade_mode": 0,
                  "allow_live": True})
    feed._call = lambda *a, **k: feed.client.result
    acct = feed.account_state()
    assert acct["trade_mode"] == -1      # unknown, never demo
    assert "allow_live" not in acct
    assert iso._tick_from_wire(
        {"bid": 4000, "ask": 4000.2, "symbol": "EURUSD"},
        symbol="XAUUSD") is None
