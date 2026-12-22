"""Exec round12 slice C audit: paper / exness / isolated / worker /
manager / tick_manager / startup_gate degenerate dress beyond exec11.

Failing-first on base 9cc9988: plain-English secret labels (pass
code / one-time code / pin / otp / cvv / iban / seed / recovery
phrase, "the password for the account is ...") leaked through every
scrubber while honest session_*/pin_bar/sweep_index fields were
redacted as secrets; nested wrapper dissent (bar meta/quote, tick
quote, account details, journal nested, imported tracked details)
filled/served/PASSed beside the exact fields; plain-English live
identity (account_kind/environment/practice) and journal vocab
(event_type, forced liquidation) vanished; manager plain close
synonyms left the book open; huge ints crashed margin/feed_cfg/
frame conversion; a foreign-scale gold tick/position/import/adopt
(10 beside a 4000 book) booked; and an on_fill callback rewriting
the bar dict mid-advance forced a same-bar stop close.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as NS
from typing import ClassVar

import pandas as pd
import pytest

import goldenswing.execution.mt5_isolated as iso
import goldenswing.execution.mt5_worker as wk
from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.exness_paper import (
    ExnessPaperExecutor,
    margin_required,
)
from goldenswing.execution.manager import ExitEvent, ExitStepper
from goldenswing.execution.paper import PaperExecutor
from goldenswing.execution.startup_gate import (
    _demo_proof,
    _redact,
    _scan_journal_tail,
    run_startup_gate,
)
from goldenswing.execution.tick_manager import TickManager

SECRET = "".join(["hunter", "2secret"])  # noqa: FLY002
NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
MAGIC = 260101
HUGE = 10 ** 400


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
    last_symbol = None

    def __init__(self, result=None):
        self.calls = []
        self.result = result

    def call(self, method, args=None, timeout=None, feed_cfg=None):
        self.calls.append((method, args))
        if self.result is not None:
            return self.result
        return {"ok": True, "ticket": (args or {}).get("ticket", 1),
                "price": 4000.0,
                "volume": (args or {}).get("volume") or 0.01,
                "message": "ok", "retcode": 10009,
                "reason_code": ""}


def _filled_paper(**kw):
    ex = PaperExecutor(**kw)
    assert ex.place_order(_req()).ok
    assert any(e["kind"] == "fill" for e in ex.advance(_bar(1)))
    return ex


# ------------------------------------------------------------- secrets
@pytest.mark.parametrize("shape", [
    "the password for the account is " + SECRET,
    "my pass code is " + SECRET,
    "passcode=" + SECRET,
    "one-time code: " + SECRET,
    "verification code is " + SECRET,
    "security code: " + SECRET,
    "card number " + SECRET,
    "bank account number is " + SECRET,
    "routing number: " + SECRET,
    "sort code " + SECRET,
    "cvv=" + SECRET,
    "otp is " + SECRET,
    "pin is " + SECRET,
    "iban " + SECRET,
    "seed: " + SECRET,
    "recovery phrase is " + SECRET,
    "recovery code=" + SECRET,
    "login code is " + SECRET,
    "access code: " + SECRET,
    "auth code is " + SECRET,
    "two factor code " + SECRET,
    "secret phrase is " + SECRET,
    "wallet seed " + SECRET,
    "token for login is " + SECRET,
    "password was " + SECRET,
    "credentials are " + SECRET,
    "login details: " + SECRET,
    "cookie value " + SECRET,
])
def test_plain_english_secret_shapes_scrubbed_everywhere(shape):
    assert SECRET not in wk._scrub_error(shape, None), shape
    assert SECRET not in _redact(shape), shape
    assert SECRET not in json.dumps(
        wk._json_safe({"message": shape})), shape
    assert SECRET not in json.dumps(
        iso._redact_args({"note": shape})), shape
    ex = _filled_paper()
    state = ex.export_state()
    state["meta"]["1"]["final_reason"] = shape
    state["tracked"]["1"]["banked_legs"] = [{"note": shape}]
    ex2 = PaperExecutor()
    ex2.import_state(state)
    assert SECRET not in json.dumps(ex2.export_state()), shape


@pytest.mark.parametrize("key", [
    "pin", "pin_code", "otp", "cvv", "cvc", "iban", "seed",
    "recovery_code", "recovery_phrase", "passcode", "pass_code",
    "access_code", "auth_code", "verification_code",
    "security_code", "card_number", "account_number",
    "routing_number", "sort_code", "login_code", "wallet_seed",
])
def test_plain_secret_keys_recognised(key):
    assert wk._is_secret_key(key) is True
    assert iso._is_secret_key(key) is True
    assert wk._json_safe({key: SECRET})[key] is None
    assert SECRET not in json.dumps(iso._redact_args({key: SECRET}))


@pytest.mark.parametrize("key,value", [
    ("sweep_index", 3), ("session_open", 4000.0),
    ("session_high", 4005.0), ("session_low", 3995.0),
    ("session_close", 4002.0), ("session_name", "london"),
    ("pin_bar", True), ("pinbar", True), ("token_count", 7),
    ("secretary", "desk"), ("author", "desk"),
])
def test_honest_fields_never_redacted_as_secrets(key, value):
    assert wk._is_secret_key(key) is False
    assert iso._is_secret_key(key) is False
    assert wk._json_safe({key: value})[key] == value
    assert iso._redact_args({key: value})[key] == value


# ------------------------------------------------- nested dissent: paper
@pytest.mark.parametrize("extra", [
    {"meta": {"open": 10.0}},
    {"details": {"close": 10.0}},
    {"quote": {"bid": 10.0, "ask": 10.2}},
    {"data": {"low": 3900.0}},
    {"bar": {"high": 9999.0}},
    {"prices": {"open": 10.0}},
    {"ohlc": [10.0, 10.0, 10.0, 10.0]},
])
def test_paper_nested_bar_dissent_never_fills(extra):
    ex = PaperExecutor()
    assert ex.place_order(_req()).ok
    events = ex.advance(_bar(1, **extra))
    assert not any(e["kind"] == "fill" for e in events)
    assert ex.positions() == []
    # Honest next bar still fills; honest pattern facts ride.
    events = ex.advance(_bar(2, sweep_index=1, pin_bar=True,
                             session_open=4000.0))
    assert any(e["kind"] == "fill" for e in events)


def test_paper_callback_rewriting_bar_never_forces_stop():
    bar = _bar(1)
    ex = PaperExecutor(
        on_fill=lambda _pos: bar.update(low=3900.0, close=3901.0))
    assert ex.place_order(_req()).ok
    events = ex.advance(bar)
    assert any(e["kind"] == "fill" for e in events)
    assert not any(e["kind"] == "close" for e in events)
    assert len(ex.positions()) == 1


def test_paper_import_nested_or_foreign_tracked_refused():
    row = {"symbol": "XAUUSD", "direction": 1,
           "entry_price": 4000.0, "invalidation": 3990.0,
           "stop0": 3990.0, "risk_price": 10.0,
           "signal_bar": 0, "entry_bar": 0,
           "volume": 0.01, "orig_volume": 0.01}
    for bad in ({"details": {"entry_price": 10.0}},
                {"account_kind": "live"}):
        ex = PaperExecutor()
        ex.import_state({"balance": 10000.0,
                         "tracked": {"7": {**row, **bad}},
                         "meta": {}, "pending_orders": [],
                         "pending_closes": [], "last_close": {}})
        assert ex.positions() == [], bad
    foreign = {**row, "entry_price": 10.0, "invalidation": 9.0,
               "stop0": 9.0, "risk_price": 1.0}
    ex = PaperExecutor()
    ex.import_state({"balance": 10000.0, "tracked": {"7": foreign},
                     "meta": {}, "pending_orders": [],
                     "pending_closes": [], "last_close": {}})
    assert ex.positions() == []


# ------------------------------------------------------------ manager
@pytest.mark.parametrize("reason", [
    "forced liquidation", "margin liquidation",
    "forced close", "emergency close", "broker close",
    "position closed", "manual close", "closed manually",
    "equity stop out", "account blowup",
])
def test_manager_plain_close_synonyms_close_the_book(reason):
    stepper = ExitStepper()
    pos = stepper.open(ticket=1, request=_req(),
                       fill_price=4000.0, entry_bar=0)
    ExitStepper.apply(pos, ExitEvent("close", reason, 0.01, 3990.0))
    assert pos.closed is True
    assert pos.volume == 0.0


def test_manager_huge_ticket_never_books():
    pos = ExitStepper().open(ticket=HUGE, request=_req(),
                             fill_price=4000.0, entry_bar=0)
    assert pos.closed is True
    assert pos.volume == 0.0


def test_manager_nested_bar_dissent_no_partial():
    stepper = ExitStepper()
    pos = stepper.open(ticket=1, request=_req(),
                       fill_price=4000.0, entry_bar=0)
    events = stepper.step(
        pos, _bar(1, h=4020.0, meta={"high": 4001.0}), 1)
    assert not any(e.kind == "partial" for e in events)


# -------------------------------------------------------------- exness
def test_exness_huge_int_never_crashes():
    assert margin_required(HUGE) == 1e18
    assert margin_required(4000.0, leverage=HUGE) == 1e18
    ex = ExnessPaperExecutor(leverage=HUGE)
    assert ex.account_state().balance == 12.0
    assert ex.place_order(_req()).ok is False


# -------------------------------------------------------------- worker
@pytest.mark.parametrize("cfg", [
    {"utc_offset_hours": HUGE}, {"tick_interval": HUGE},
])
def test_worker_feed_cfg_huge_float_named_refusal(cfg):
    with pytest.raises((TypeError, ValueError)):
        wk._feed_cfg({"symbol": "XAUUSD", **cfg})


def test_worker_redact_huge_int_bounded():
    out = iso._redact_args({"x": HUGE})
    assert str(HUGE) not in json.dumps(out, default=str)


# ------------------------------------------------------------ isolated
@pytest.mark.parametrize("extra", [
    {"quote": {"bid": 10.0, "ask": 10.2}},
    {"data": {"bid": 10.0}},
    {"details": {"ask": 10.2}},
    {"last": 10.0},
    {"price": 10.0},
    {"volume": -5},
])
def test_isolated_tick_nested_or_synonym_dissent_refused(extra):
    tick = iso._tick_from_wire(
        {"bid": 4000.0, "ask": 4000.2, **extra}, symbol="XAUUSD")
    assert tick is None, extra
    honest = iso._tick_from_wire(
        {"bid": 4000.0, "ask": 4000.2, "last": 4000.1,
         "session_open": 3999.0, "sweep_index": 2,
         "pin_bar": True}, symbol="XAUUSD")
    assert honest is not None


def test_isolated_tick_foreign_scale_gold_refused():
    assert iso._tick_from_wire(
        {"bid": 10.0, "ask": 10.2}, symbol="XAUUSD") is None
    assert iso._tick_from_wire(
        {"bid": 4000.0, "ask": 4000.2}, symbol="XAUUSD") is not None


def test_isolated_frame_huge_int_named_refusal():
    with pytest.raises(RuntimeError):
        iso._frame_from_wire({
            "__dataframe__": True, "columns": ["close"],
            "index": ["2026-12-14T10:00:00"], "rows": [[HUGE]]})


def _acct(**kw):
    base = {"balance": 100.0, "equity": 100.0,
            "free_margin": 100.0, "currency": "USD",
            "connected": True, "login": 1, "leverage": 2000,
            "trade_mode": 0}
    base.update(kw)
    return base


@pytest.mark.parametrize("kw", [
    {"account": {"is_demo": False}},
    {"details": {"server": "Exness-MT5Real"}},
    {"account_kind": "live"},
    {"environment": "production"},
    {"practice": False},
    {"paper": False},
    {"sandbox": False},
])
def test_isolated_account_plain_or_nested_live_never_demo(kw):
    ex = iso.IsolatedMT5Executor(client=_FakeClient(_acct(**kw)))
    assert ex.account_state().trade_mode == -1
    feed = iso.IsolatedMT5Feed(client=_FakeClient(_acct(**kw)))
    assert feed.account_state()["trade_mode"] == -1


def test_isolated_feed_huge_money_never_proven_demo():
    feed = iso.IsolatedMT5Feed(client=_FakeClient(
        _acct(balance=HUGE, equity=HUGE, free_margin=HUGE)))
    acct = feed.account_state()
    assert acct["trade_mode"] == -1
    assert acct["balance"] is None


@pytest.mark.parametrize("row", [
    {"ticket": 1, "symbol": "XAUUSD", "direction": 1,
     "volume": 0.01, "entry_price": 10.0, "sl": 9.0, "tp": 11.0},
    {"ticket": 1, "symbol": "XAUUSD", "direction": 1,
     "volume": 0.01, "entry_price": 4000.0, "sl": 3990.0,
     "details": {"entry_price": 10.0}},
    {"ticket": 1, "symbol": "XAUUSD", "direction": 1,
     "volume": 0.01, "entry_price": 4000.0, "sl": 3990.0,
     "status": "closed"},
])
def test_isolated_position_dissent_corrupt(row):
    ex = iso.IsolatedMT5Executor(client=_FakeClient([row]))
    with pytest.raises(RuntimeError):
        ex.positions()


def test_isolated_killzone_limit_still_rests_exact():
    ex = iso.IsolatedMT5Executor(client=_FakeClient({
        "ok": True, "ticket": 9, "price": 3668.0, "volume": 0.01,
        "message": "placed", "retcode": 10008,
        "reason_code": ""}))
    res = ex.place_order(_req(
        direction=1, stop_loss=3650.0, entry_ref=3719.9,
        targets=[3750.0], order_kind="limit",
        order_price=3668.0))
    assert res.ok is True
    assert res.price == 3668.0


# ------------------------------------------------------------- startup
def _demo_acct(**kw):
    base = {"trade_mode": 0, "login": 1, "connected": True,
            "balance": 100.0, "equity": 100.0,
            "free_margin": 100.0}
    base.update(kw)
    return NS(account_state=lambda: dict(base))


@pytest.mark.parametrize("kw", [
    {"account_kind": "live"},
    {"kind": "real money"},
    {"environment": "production"},
    {"env": "prod"},
    {"practice": False},
    {"paper": False},
    {"sandbox": False},
    {"nested": {"is_demo": False}},
    {"account": {"trade_mode": 2}},
    {"details": {"server": "Exness-MT5Real"}},
    {"server": "RealServer"},
])
def test_startup_demo_plain_or_nested_dissent_blocks(kw):
    why, _login = _demo_proof(_demo_acct(**kw))
    assert why is not None, kw


def test_startup_demo_honest_plain_identity_passes():
    why, login = _demo_proof(_demo_acct(
        account_kind="demo", environment="demo",
        practice=True, server="Exness-MT5Trial"))
    assert why is None
    assert login == 1


def test_startup_journal_plain_and_nested_vocab_bad(tmp_path):
    journal = tmp_path / "j.jsonl"
    journal.write_text("\n".join(json.dumps(r) for r in [
        {"type": "forced liquidation", "ticket": 5},
        {"event_type": "close", "ticket": 6},
        {"nested": {"type": "close", "ticket": 7}},
        {"type": "open", "ticket": 8,
         "details": {"type": "close"}},
        {"type": "position closed", "ticket": 9},
        {"type": "note", "ticket": 10},
    ]) + "\n")
    scan = _scan_journal_tail(journal)
    assert scan.bad_lines >= 5
    assert scan.closed_tickets == set()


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


def _gate(tmp_path, positions, pendings=None, journal_text=""):
    executor = NS(
        positions=lambda _s: positions,
        pending_orders=lambda _s: pendings or [],
        account_state=lambda: NS(
            trade_mode=0, login=123, connected=True,
            balance=100.0, equity=100.0, free_margin=100.0))
    journal = tmp_path / "j.jsonl"
    journal.write_text(journal_text)
    return run_startup_gate(
        journal_path=str(journal), symbol="XAUUSD", magic=MAGIC,
        executor=executor, frames=_frames(), now=NOW)


def _pos(ticket=1, magic=MAGIC, **kw):
    base = {"ticket": ticket, "magic": magic, "volume": 0.01,
            "symbol": "XAUUSD", "direction": 1,
            "entry_price": 4000.0, "sl": 3990.0, "tp": None}
    base.update(kw)
    return NS(**base)


@pytest.mark.parametrize("kw", [
    {"details": {"entry_price": 10.0}},
    {"status": "closed"},
    {"state": "liquidated"},
])
def test_startup_position_nested_or_status_dissent_blocks(
        tmp_path, kw):
    assert _gate(tmp_path, [_pos(**kw)]).ready is False


# --------------------------------------------------------- tick manager
def test_tick_adopt_foreign_scale_refused_manual_sl_survives():
    tm = TickManager()
    with pytest.raises(ValueError):
        tm.adopt(ticket=2, symbol="XAUUSD", direction=1,
                 entry_price=10.0, volume=0.01, sl=9.0)
    pos = tm.adopt(ticket=3, symbol="XAUUSD", direction=1,
                   entry_price=4000.0, volume=0.01, sl=3990.0)
    assert pos.stop0 == 3990.0
    assert tm.effective_stop(3) == 3990.0


def test_tick_adopt_huge_ticket_message_bounded():
    tm = TickManager()
    with pytest.raises(ValueError) as caught:
        tm.adopt(ticket=HUGE, symbol="XAUUSD", direction=1,
                 entry_price=4000.0, volume=0.01, sl=3990.0)
    assert len(str(caught.value)) < 300


def test_composed_honest_paths_still_work(tmp_path):
    ex = _filled_paper()
    assert len(ex.positions()) == 1
    assert _gate(tmp_path, [_pos(session_open=4000.0,
                                pin_bar=True)]).ready is True
    with pd.option_context("mode.copy_on_write", True):
        frames = _frames()
        frames["H1"]["close"] = [4001.0]
        assert frames["H1"]["close"].iloc[0] == 4001.0
    tick = iso._tick_from_wire(
        {"bid": 4000.0, "ask": 4000.2}, symbol="XAUUSD")
    assert tick["mid"] == pytest.approx(4000.1)
    assert Path(__file__).name == "test_exec12c_audit.py"
