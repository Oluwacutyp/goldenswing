"""Exec round10 slice C audit: paper / isolated / worker /
manager / startup_gate degenerate twins beyond exec9.

Failing-first on base d74f3b7: exactly-half/1.5x foreign-scale
fills booked in paper and on the isolated wire; respelled
duplicate bar keys and a foreign-symbol bar filled the gold
book; a callback BaseException ate the rest of the pump;
manager dropped is_scalp; compound/leet secret keys leaked
through worker/isolated/startup redaction and the worker
error scrub missed JSON-quoted passwords; feed_cfg could
mint credentials from absent, flip the symbol foreign and
repoint the warmup cache, and executor.connect could flip
the terminal pin; isolated modify sl==tp and epsilon closes
rode to the worker and a post-send BaseException escaped as
a retry invitation; the startup gate PASSed over-cap
foreign-magic books, naked/junk rows and negative-balance
demo proof; respelled import twins shadowed paper state.
"""
from __future__ import annotations

import json
import queue
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS
from typing import ClassVar

import pandas as pd
import pytest

import goldenswing.execution.mt5_isolated as iso
import goldenswing.execution.mt5_worker as wk
from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.manager import ExitEvent, ExitStepper
from goldenswing.execution.paper import PaperExecutor
from goldenswing.execution.startup_gate import _demo_proof, _redact, run_startup_gate

SECRET = "hunter" + "2-" + "x" * 8
NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
MAGIC = 260101


def _req(**kw):
    base = {"symbol": "XAUUSD", "direction": 1, "volume": 0.01,
            "stop_loss": 3990.0, "entry_ref": 4000.0,
            "targets": [4010.0], "alert_id": "a1",
            "bar_index": 0, "atr": 4.0}
    base.update(kw)
    return OrderRequest(**base)


def _bar(idx, o=4000.0, h=4005.0, low=3995.0, c=4002.0, **kw):
    bar = {"index": idx, "open": o, "high": h, "low": low,
           "close": c}
    bar.update(kw)
    return bar


class _FakeClient:
    _executor_kwargs: ClassVar[dict] = {}

    def __init__(self, result=None, exc=None):
        self.calls = []
        self.result = result
        self.exc = exc

    def call(self, method, args=None, timeout=None,
             feed_cfg=None):
        self.calls.append((method, args))
        if self.exc is not None:
            raise self.exc
        if self.result is not None:
            return self.result
        return {"ok": True, "ticket": (args or {}).get("ticket", 1),
                "price": 4000.0,
                "volume": (args or {}).get("volume") or 0.01,
                "message": "ok", "retcode": 10009,
                "reason_code": ""}


# ------------------------------------------------------------- paper
@pytest.mark.parametrize("o,c", [(2000.0, 2002.0),
                                 (5998.0, 6000.0)])
def test_paper_exactly_half_or_1p5_bar_never_fills(o, c):
    ex = PaperExecutor()
    assert ex.place_order(_req()).ok
    events = ex.advance(_bar(1, o, o + 5, o - 5, c))
    assert not any(e["kind"] == "fill" for e in events)
    assert ex.positions() == []
    # Pending survives the foreign print; honest bar fills.
    events = ex.advance(_bar(2))
    assert any(e["kind"] == "fill" for e in events)
    assert len(ex.positions()) == 1


@pytest.mark.parametrize("extra", [
    {"0pen": 10.0}, {"v0lume": -5}, {"1ndex": 999},
    {"t1me": "2026-12-14T12:00:00+00:00"}, {"symbo1": "EURUSD"},
    {"symbol": "EURUSD"}, {"symbol": "xauusd"},
])
def test_paper_respelled_or_foreign_bar_never_fills(extra):
    ex = PaperExecutor()
    assert ex.place_order(_req()).ok
    events = ex.advance(_bar(1, **extra))
    assert not any(e["kind"] == "fill" for e in events)
    assert ex.positions() == []


def test_paper_honest_gold_symbol_bar_fills():
    ex = PaperExecutor()
    assert ex.place_order(_req()).ok
    events = ex.advance(_bar(1, symbol="XAUUSDm", volume=10))
    assert any(e["kind"] == "fill" for e in events)


def test_paper_callback_baseexception_defers_not_eats_pump():
    class Boom(BaseException):
        pass

    ex = PaperExecutor(
        on_fill=lambda _p: (_ for _ in ()).throw(Boom()))
    assert ex.place_order(_req(alert_id="b1")).ok
    assert ex.place_order(
        _req(alert_id="b2", entry_ref=4001.0)).ok
    with pytest.raises(Boom):
        ex.advance(_bar(1))
    # Both fills booked before the interrupt re-raised; the
    # second pending order was not silently consumed.
    assert len(ex.positions()) == 2
    assert ex._pending_orders == []


def test_paper_import_respelled_twins_never_shadow_state():
    ex = PaperExecutor()
    ex.import_state({"balance": 10000.0, "balanc3": 5.0,
                     "tracked": {}})
    assert ex._balance == 10000.0  # unchanged standing book
    ex2 = PaperExecutor()
    ex2.import_state({
        "balance": 9000.0,
        "pending_orders": [[5, {**_req().__dict__,
                                 "v0lume": 100.0}]]})
    assert ex2._pending_orders == []


def test_paper_leet_alert_identity_is_one_exposure():
    ex = PaperExecutor()
    assert ex.place_order(_req(alert_id="alert-1")).ok
    dup = ex.place_order(_req(alert_id="a1ert-1",
                              entry_ref=4001.0))
    assert dup.ok is False
    assert dup.reason_code == "order.duplicate_candidate"


# ----------------------------------------------------------- manager
def test_manager_open_carries_is_scalp():
    pos = ExitStepper().open(
        ticket=1, request=_req(is_scalp=True),
        fill_price=4000.0, entry_bar=1)
    assert pos.closed is False
    assert pos.is_scalp is True


def test_manager_apply_stop_out_blowup_closes():
    pos = ExitStepper().open(
        ticket=1, request=_req(), fill_price=4000.0,
        entry_bar=1)
    ExitStepper.apply(pos, ExitEvent(
        "close", "stop_out_blowup", pos.volume, 3990.0))
    assert pos.closed is True
    assert pos.volume == 0.0


# ------------------------------------------------- secrets / worker
@pytest.mark.parametrize("key", [
    "access_token", "refresh_token", "client_secret",
    "private_key", "api_secret", "session_cookie",
    "bearer_token", "p4ssword", "passw0rd", "p\u0430ssword",
])
def test_compound_leet_secret_keys_never_leak(key):
    assert wk._json_safe({key: SECRET})[key] is None
    assert iso._redact_args({key: SECRET})[key] == "<redacted>"


def test_worker_error_scrub_json_and_compound_shapes():
    for text in (f'{{"password": "{SECRET}"}}',
                 f"client_secret='{SECRET}'",
                 f"p4ssword={SECRET}",
                 f"access_token: {SECRET}"):
        assert SECRET not in wk._scrub_error(text, None)
    assert SECRET not in _redact(f'{{"password": "{SECRET}"}}')
    assert SECRET not in _redact(f"client_secret={SECRET}")


def _worker_with_cfg(**cfg):
    worker = wk._Worker()
    worker.feed = NS(cfg=wk._feed_cfg(
        {"symbol": "XAUUSD", **cfg}))
    return worker


def test_feed_cfg_cannot_mint_credentials_from_absent():
    worker = _worker_with_cfg()
    with pytest.raises(TypeError):
        worker._apply_feed_cfg(
            {"symbol": "XAUUSD", "login": 999,
             "password": SECRET, "server": "Evil"},
            "feed.tick")
    assert worker.feed.cfg.login is None


def test_feed_cfg_symbol_and_cache_flip_refused():
    worker = _worker_with_cfg(warmup_cache_dir="/good")
    with pytest.raises(TypeError):
        worker._apply_feed_cfg(
            {"symbol": "EURUSD", "warmup_cache_dir": "/good"},
            "feed.tick")
    with pytest.raises(TypeError):
        worker._apply_feed_cfg(
            {"symbol": "XAUUSDm", "warmup_cache_dir": "/evil"},
            "feed.tick")
    # Honest gold-variant sync + same cache stands.
    worker._apply_feed_cfg(
        {"symbol": "XAUUSDm", "warmup_cache_dir": "/good"},
        "feed.tick")
    assert worker.feed.cfg.symbol == "XAUUSDm"


def test_executor_connect_terminal_pin_flip_refused():
    worker = _worker_with_cfg(login=1, password=SECRET,
                              server="S", terminal_path="/good")
    worker.executor = NS(connect=lambda **kw: (True, "ok"))
    with pytest.raises(TypeError):
        worker.dispatch("executor.connect",
                        {"path": "/evil", "login": None,
                         "password": None, "server": None})
    with pytest.raises(TypeError):
        worker.dispatch("executor.connect",
                        {"path": "/good", "login": 2,
                         "password": None, "server": None})


def test_hello_one_sided_identity_refused():
    worker = wk._Worker()
    with pytest.raises(TypeError):
        worker.hello({
            "feed": {"symbol": "XAUUSD"},
            "executor": {"connect": {"login": 999,
                                     "password": SECRET,
                                     "server": "Evil"}},
            "mt5_module": None, "mt5_kwargs": None})
    assert worker.feed is None


# ---------------------------------------------------------- isolated
@pytest.mark.parametrize("price", [2000.0, 6000.0])
def test_isolated_exactly_half_or_1p5_fill_unknown(price):
    client = _FakeClient({
        "ok": True, "ticket": 7, "price": price,
        "volume": 0.01, "message": "ok", "retcode": 10009,
        "reason_code": ""})
    res = iso.IsolatedMT5Executor(client=client).place_order(
        _req())
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"


def test_isolated_modify_sl_eq_tp_and_epsilon_close_refuse():
    client = _FakeClient()
    ex = iso.IsolatedMT5Executor(client=client)
    assert ex.modify_sl(1, 3990.0, 3990.0).ok is False
    assert ex.close_position(1, 0.0005).ok is False
    assert client.calls == []       # never rode to the worker


def test_isolated_post_send_baseexception_is_unknown():
    client = _FakeClient(exc=KeyboardInterrupt())
    res = iso.IsolatedMT5Executor(client=client).close_position(1)
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"


def test_kill_callback_baseexception_still_names_kill():
    client = object.__new__(iso._WorkerClient)
    client._proc = None
    client._reader_abandon = None
    client.marker_path = None
    client.on_native_kill = lambda _e: (_ for _ in ()).throw(
        KeyboardInterrupt())
    with pytest.raises(iso.NativeCallKilled):
        client._handle_death("executor.place_order", {}, 42,
                             "EOF")


def test_error_reply_symbol_never_syncs():
    client = object.__new__(iso._WorkerClient)
    client._next_id = 0
    client._feed_cfg = None
    client._last_symbol = "XAUUSD"
    client._lines = queue.Queue()
    client._lines.put(json.dumps({
        "id": 1, "ok": False, "error": "boom",
        "symbol": "XAUUSDm"}))
    client._proc = NS(pid=42, stdin=NS(
        write=lambda _b: None, flush=lambda: None))
    with pytest.raises(RuntimeError):
        client._request("feed.tick", {}, timeout=5)
    assert client.last_symbol == "XAUUSD"


# ------------------------------------------------------- startup gate
def _frames():
    return {
        "H4": pd.DataFrame(
            {"close": [4000.0]},
            index=pd.DatetimeIndex([NOW - timedelta(hours=8)])),
        "D1": pd.DataFrame(
            {"close": [4000.0]},
            index=pd.DatetimeIndex([NOW - timedelta(days=2)])),
        "H1": pd.DataFrame(
            {"close": [4000.0]},
            index=pd.DatetimeIndex([NOW - timedelta(hours=2)]))}


def _pos(ticket=1, magic=MAGIC, **kw):
    base = {"ticket": ticket, "magic": magic, "volume": 0.01,
            "symbol": "XAUUSD", "direction": 1,
            "entry_price": 4000.0, "sl": 3990.0, "tp": None}
    base.update(kw)
    return NS(**base)


def _gate(tmp_path, positions, pendings=None, acct=None):
    executor = NS(
        positions=lambda _s: positions,
        pending_orders=lambda _s: pendings or [],
        account_state=lambda: acct or NS(
            trade_mode=0, login=123, connected=True,
            balance=100.0, equity=100.0, free_margin=100.0))
    journal = tmp_path / "j.jsonl"
    journal.write_text("")
    return run_startup_gate(
        journal_path=str(journal), symbol="XAUUSD", magic=MAGIC,
        executor=executor, frames=_frames(), now=NOW)


def test_startup_honest_book_passes(tmp_path):
    assert _gate(tmp_path, [_pos()]).ready is True


def test_startup_foreign_magic_over_cap_blocks(tmp_path):
    verdict = _gate(
        tmp_path, [_pos(i, magic=0) for i in range(1, 5)])
    assert verdict.ready is False
    verdict = _gate(
        tmp_path, [_pos(1), _pos(2)],
        pendings=[_pos(i, magic=0) for i in range(3, 6)])
    assert verdict.ready is False


@pytest.mark.parametrize("row", [
    _pos(direction=0), _pos(entry_price=10.0),
    _pos(sl=None), _pos(volume=1e-9), _pos(sl=0.0),
])
def test_startup_junk_or_naked_row_blocks(tmp_path, row):
    assert _gate(tmp_path, [row]).ready is False


def test_startup_duplicate_ticket_across_magic_blocks(tmp_path):
    verdict = _gate(tmp_path, [_pos(1), _pos(1, magic=0)])
    assert verdict.ready is False


def test_demo_negative_balance_and_junk_currency_block():
    why, _login = _demo_proof(NS(account_state=lambda: NS(
        trade_mode=0, login=1, connected=True, balance=-1e6,
        equity=100.0, free_margin=100.0)))
    assert why is not None
    why, _login = _demo_proof(NS(account_state=lambda: NS(
        trade_mode=0, login=1, connected=True, balance=100.0,
        equity=100.0, free_margin=100.0, currency="US D")))
    assert why is not None


def test_composed_honest_paths_still_work(tmp_path):
    # Paper fill -> partial geometry intact; gate passes the
    # same honest book; worker cfg syncs the gold variant.
    ex = PaperExecutor()
    assert ex.place_order(_req()).ok
    assert any(e["kind"] == "fill"
               for e in ex.advance(_bar(1, symbol="XAUUSD")))
    assert _gate(tmp_path, [_pos()]).ready is True
    worker = _worker_with_cfg(login=1, server="S")
    worker._apply_feed_cfg(
        {"symbol": "XAUUSD.r", "login": 1, "server": "S"},
        "feed.tick")
    assert worker.feed.cfg.symbol == "XAUUSD.r"
