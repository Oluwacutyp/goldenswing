"""Exec round13 slice C audit: paper / exness / isolated / worker /
startup_gate / manager / watchdog degenerate dress beyond exec12.

Failing-first on base 6a97e2b: confusable twins beyond the old map
(Armenian oh, small-cap w, Greek rho, dotless i) and invisible
tag/bidi/ZW dress inside secret labels leaked through every
scrubber while honest fencing_token was redacted as a secret;
password_value / currency-affix secret keys rode verbatim;
parenthetical encoding dress ("password (base32): ...") and
multi-word secret tails leaked; container dissent (list/tuple/set/
generator wrappers, deeper nesting) and affix/currency/single-
letter price twins filled paper, banked manager partials, served
isolated/startup demo and vanished from the journal scan;
descriptor dissent (account_kind/status/details as properties)
PASSed startup; respelled duplicate JSON keys last-won on the
wire; an evil tzinfo crashed paper advance; exact Decimal margin
read unaffordable while a Decimal volume hair booked off-grid;
and the isolated kill marker followed a symlink into its victim.
"""
from __future__ import annotations

import base64
import codecs
import json
from datetime import datetime, timedelta, timezone, tzinfo
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace as NS
from typing import ClassVar

import pandas as pd
import pytest

import goldenswing.execution.mt5_isolated as iso
import goldenswing.execution.mt5_worker as wk
import goldenswing.execution.paper as pp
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
from goldenswing.execution.watchdog import FeedWatchdog, WatchdogConfig

SECRET = "".join(["hunter", "2secret"])  # noqa: FLY002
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
    last_symbol = None

    def __init__(self, result=None):
        self.result = result

    def call(self, method, args=None, timeout=None, feed_cfg=None):
        return self.result


def _filled_paper(**kw):
    ex = PaperExecutor(**kw)
    assert ex.place_order(_req()).ok
    assert any(e["kind"] == "fill" for e in ex.advance(_bar(1)))
    return ex


# ------------------------------------------------------------- secrets
@pytest.mark.parametrize("shape", [
    "passw\u0585rd=" + SECRET,
    "pass\u1d21ord: " + SECRET,
    "\u03c1assword=" + SECRET,
    "\u0440assword=" + SECRET,
    "password\u200b=" + SECRET,
    "pass\u202eword=" + SECRET,
    "password\U000e0061=" + SECRET,
    "pass\u2066word: " + SECRET,
    "t\u0585ken=" + SECRET,
    "password (base32): "
    + base64.b32encode(SECRET.encode()).decode(),
    "password [rot13] = " + codecs.encode(SECRET, "rot13"),
    "password (reversed): " + SECRET[::-1],
    "password: " + SECRET[:6] + " " + SECRET[6:],
    "password: '" + SECRET + " more words'",
    "the password is " + SECRET + " and more tail",
])
def test_confusable_and_dressed_secret_text_scrubbed(shape):
    assert SECRET not in wk._scrub_error(shape, None), shape
    assert SECRET not in _redact(shape), shape
    assert SECRET not in pp._scrub_secret_text(shape), shape
    assert SECRET not in json.dumps(
        wk._json_safe({"message": shape})), shape
    assert SECRET not in json.dumps(
        iso._redact_args({"note": shape})), shape
    # Encoded dress never rides either.
    assert base64.b32encode(SECRET.encode()).decode() \
        not in wk._scrub_error(shape, None), shape


@pytest.mark.parametrize("key", [
    "passw\u0585rd", "pass\u1d21ord", "\u03c1assword",
    "t\u0585ken", "p\u0131n", "\u0585tp", "password_value",
    "api_token_value", "password_usd", "token_ngn",
    "secret_copy", "password2",
])
def test_confusable_and_affix_secret_keys_recognised(key):
    assert wk._is_secret_key(key) is True, key
    assert iso._is_secret_key(key) is True, key
    assert pp._is_secret_key(key) is True, key
    assert wk._json_safe({key: SECRET})[key] is None
    assert SECRET not in json.dumps(iso._redact_args({key: SECRET}))


@pytest.mark.parametrize("key,value", [
    ("fencing_token", 123), ("session_open", 4000.0),
    ("session_close", 4002.0), ("pin_bar", True),
    ("token_count", 7), ("sweep_index", 3),
])
def test_honest_fields_survive_secret_scrub(key, value):
    assert wk._is_secret_key(key) is False
    assert iso._is_secret_key(key) is False
    assert pp._is_secret_key(key) is False
    assert wk._json_safe({key: value})[key] == value
    assert iso._redact_args({key: value})[key] == value
    assert "<redacted>" in _redact("password=" + SECRET)


# ------------------------------------------- container/affix dissent
@pytest.mark.parametrize("extra", [
    {"meta": [{"open": 10.0}]},
    {"meta": ({"open": 10.0},)},
    {"ohlc": {10.0, 11.0}},
    {"quote": [10.0, 10.2]},
    {"details": {"nested": {"open": 10.0}}},
    {"bid": 10.0},
    {"ask": 9999.0},
    {"last": 10.0},
    {"open_usd": 10.0},
    {"close_eur": 10.0},
    {"high_copy": 9999.0},
    {"o": 10.0},
    {"h": 9999.0},
    {"l": 3900.0},
    {"c": 10.0},
])
def test_paper_container_or_affix_bar_dissent_never_fills(extra):
    ex = PaperExecutor()
    assert ex.place_order(_req()).ok
    events = ex.advance({**_bar(1), **extra})
    assert not any(e["kind"] == "fill" for e in events), extra
    assert ex.positions() == []
    events = ex.advance(_bar(2, sweep_index=1, pin_bar=True,
                             session_open=4000.0,
                             fencing_token=3))
    assert any(e["kind"] == "fill" for e in events)


def test_paper_generator_bar_dissent_never_fills():
    ex = PaperExecutor()
    assert ex.place_order(_req()).ok
    events = ex.advance(_bar(
        1, meta=(x for x in [{"open": 10.0}])))
    assert not any(e["kind"] == "fill" for e in events)
    assert ex.positions() == []


def test_paper_import_container_or_affix_tracked_refused():
    row = {"symbol": "XAUUSD", "direction": 1,
           "entry_price": 4000.0, "invalidation": 3990.0,
           "stop0": 3990.0, "risk_price": 10.0,
           "signal_bar": 0, "entry_bar": 0,
           "volume": 0.01, "orig_volume": 0.01}
    for bad in ({"details": [{"entry_price": 10.0}]},
                {"entry_price_usd": 10.0},
                {"account_kind_usd": "live"},
                {"meta": {"nested": {"entry_price": 10.0}}},
                {"ohlc": [10.0, 10.0, 10.0, 10.0]}):
        ex = PaperExecutor()
        ex.import_state({"balance": 10000.0,
                         "tracked": {"7": {**row, **bad}},
                         "meta": {}, "pending_orders": [],
                         "pending_closes": [], "last_close": {}})
        assert ex.positions() == [], bad


@pytest.mark.parametrize("extra", [
    {"meta": [{"high": 4001.0}]},
    {"high_usd": 4001.0},
    {"h": 4001.0},
    {"ohlc": {4001.0}},
    {"quote": [4001.0]},
    {"bid": 10.0},
])
def test_manager_container_or_affix_dissent_no_partial(extra):
    stepper = ExitStepper()
    pos = stepper.open(ticket=1, request=_req(
        targets=[], take_profit=4020.0),
        fill_price=4000.0, entry_bar=0)
    assert pos.partial_price == 4020.0
    events = stepper.step(
        pos, {**_bar(1, h=4025.0, c=4020.0), **extra}, 1)
    assert not any(e.kind == "partial" for e in events), extra
    # Honest bar still banks; honest close still closes.
    events = stepper.step(pos, _bar(2, h=4025.0, c=4020.0), 2)
    assert any(e.kind == "partial" for e in events)
    ExitStepper.apply(pos, ExitEvent("close", "manual", 0.01, 4020.0))
    assert pos.closed is True and pos.volume == 0.0


# -------------------------------------------------------------- exness
def test_exness_exact_decimal_margin_and_leverage():
    assert margin_required(Decimal(4000)) == pytest.approx(2.0)
    assert margin_required(
        4000.0, leverage=Decimal(2000)) == pytest.approx(2.0)
    assert margin_required(Decimal("1E+400")) == 1e18
    ex = ExnessPaperExecutor(leverage=Decimal(2000))
    assert ex.account_state().balance == 12.0
    assert ex.place_order(_req()).ok is True


def test_paper_decimal_volume_hair_off_grid_refused():
    ex = PaperExecutor()
    assert ex.place_order(
        _req(volume=Decimal("0.0100000001"))).ok is False
    assert PaperExecutor().place_order(
        _req(volume=Decimal("0.01"))).ok is True


# ------------------------------------------------- duplicate-key JSON
@pytest.mark.parametrize("line", [
    '{"trade_mode":0,"trade_mode\\u200b":2}',
    '{"trade_mode":0,"tradeMode":2}',
    '{"balance":100,"balance\\u202e":999999}',
    '{"ok":true,"\\u0585k":false}',
])
def test_isolated_respelled_duplicate_json_refused(line):
    with pytest.raises(ValueError):
        iso._strict_json_loads(line)
    assert iso._strict_json_loads(
        '{"trade_mode":0,"balance":100}')["trade_mode"] == 0


# ------------------------------------------------------------ isolated
def _acct(**kw):
    base = {"balance": 100.0, "equity": 100.0,
            "free_margin": 100.0, "currency": "USD",
            "connected": True, "login": 1, "leverage": 2000,
            "trade_mode": 0}
    base.update(kw)
    return base


@pytest.mark.parametrize("kw", [
    {"details": [{"is_demo": False}]},
    {"meta": ({"trade_mode": 2},)},
    {"is_dem\u0585": False},
    {"trade_m\u0585de": 2},
    {"balance_usd": 999999.0},
    {"currency_usd": "NGN"},
])
def test_isolated_container_homoglyph_affix_live_never_demo(kw):
    ex = iso.IsolatedMT5Executor(client=_FakeClient(_acct(**kw)))
    try:
        assert ex.account_state().trade_mode == -1, kw
    except TypeError:
        pass  # corrupt-reply refusal is the executor contract
    feed = iso.IsolatedMT5Feed(client=_FakeClient(_acct(**kw)))
    assert feed.account_state()["trade_mode"] == -1, kw


@pytest.mark.parametrize("extra", [
    {"bid_usd": 10.0}, {"ask_copy": 9999.0},
    {"last_eur": 10.0}, {"price_ngn": 10.0},
])
def test_isolated_tick_affix_dissent_refused(extra):
    assert iso._tick_from_wire(
        {"bid": 4000.0, "ask": 4000.2, **extra},
        symbol="XAUUSD") is None, extra
    assert iso._tick_from_wire(
        {"bid": 4000.0, "ask": 4000.2, "session_open": 3999.0,
         "pin_bar": True}, symbol="XAUUSD") is not None


@pytest.mark.parametrize("bad", [
    {"entry_price_usd": 10.0}, {"status_usd": "closed"},
])
def test_isolated_position_affix_dissent_corrupt(bad):
    row = {"ticket": 1, "symbol": "XAUUSD", "direction": 1,
           "volume": 0.01, "entry_price": 4000.0, "sl": 3990.0,
           "tp": 4010.0, **bad}
    ex = iso.IsolatedMT5Executor(client=_FakeClient([row]))
    with pytest.raises(RuntimeError):
        ex.positions()


def test_isolated_marker_never_follows_symlink(tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep me\n")
    marker = tmp_path / "marker.txt"
    marker.symlink_to(victim)
    client = iso._WorkerClient.__new__(iso._WorkerClient)
    client.marker_path = str(marker)
    client.on_native_kill = None
    exc = iso.NativeCallKilled("executor.place_order", {}, 1, "EOF")
    client._report_kill(exc)
    assert victim.read_text() == "keep me\n"


# -------------------------------------------------------------- worker
def test_worker_evil_tz_datetime_never_crashes_json_safe():
    class EvilTZ(tzinfo):
        def utcoffset(self, dt):
            raise RuntimeError("evil tz")

        def dst(self, dt):
            return timedelta(0)

    stamp = datetime(2026, 12, 14, 12, 0, tzinfo=EvilTZ())
    assert wk._json_safe({"time": stamp}) == {"time": None}
    honest = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
    assert wk._json_safe({"time": honest})["time"].startswith(
        "2026-12-14T12:00:00")


# ------------------------------------------------------------- startup
def _demo_acct(**kw):
    base = {"trade_mode": 0, "login": 1, "connected": True,
            "balance": 100.0, "equity": 100.0,
            "free_margin": 100.0}
    base.update(kw)
    return NS(account_state=lambda: dict(base))


@pytest.mark.parametrize("kw", [
    {"account_kind_usd": "live"},
    {"environment_copy": "production"},
    {"is_dem\u0585": False},
    {"trade_m\u0585de": 2},
    {"details": [{"is_demo": False}]},
    {"meta": ({"trade_mode": 2},)},
])
def test_startup_container_homoglyph_affix_dissent_blocks(kw):
    why, _login = _demo_proof(_demo_acct(**kw))
    assert why is not None, kw


def test_startup_descriptor_dissent_blocks():
    class Acct:
        trade_mode = 0
        login = 1
        connected = True
        balance = 100.0
        equity = 100.0
        free_margin = 100.0
        account_kind = "live"

    why, _login = _demo_proof(NS(account_state=Acct))
    assert why is not None

    class Acct2(Acct):
        account_kind = "demo"
        environment = "production"

    why, _login = _demo_proof(NS(account_state=Acct2))
    assert why is not None
    why, login = _demo_proof(_demo_acct(
        account_kind="demo", environment="demo",
        practice=True, server="Exness-MT5Trial"))
    assert why is None and login == 1


def test_startup_journal_container_homoglyph_close_bad(tmp_path):
    journal = tmp_path / "j.jsonl"
    journal.write_text("\n".join([  # noqa: FLY002
        ('{"type":"open","ticket":8,'
         '"details":[{"type":"close"}]}'),
        ('{"type":"open","ticket":8,'
         '"meta":{"nested":{"type":"close"}}}'),
        '{"type":"cl\u0585se","ticket":10}',
        '{"type":"open","ticket":13,"close_ticket":13}',
        '{"type":"note","ticket":14}',
    ]) + "\n")
    scan = _scan_journal_tail(journal)
    assert scan.bad_lines >= 4
    assert scan.open_tickets == set()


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


def _gate(tmp_path, positions):
    executor = NS(
        positions=lambda _s: positions,
        pending_orders=lambda _s: [],
        account_state=lambda: NS(
            trade_mode=0, login=123, connected=True,
            balance=100.0, equity=100.0, free_margin=100.0))
    journal = tmp_path / "j.jsonl"
    journal.write_text("")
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
    {"details": [{"entry_price": 10.0}]},
    {"status_usd": "closed"},
    {"state_copy": "liquidated"},
    {"meta": ({"entry_price": 10.0},)},
    {"ohlc": [10.0]},
])
def test_startup_position_container_affix_dissent_blocks(
        tmp_path, kw):
    assert _gate(tmp_path, [_pos(**kw)]).ready is False


def test_startup_position_descriptor_dissent_blocks(tmp_path):
    class Pos:
        ticket = 1
        magic = MAGIC
        volume = 0.01
        symbol = "XAUUSD"
        direction = 1
        entry_price = 4000.0
        sl = 3990.0
        tp = None
        status = "closed"

    assert _gate(tmp_path, [Pos()]).ready is False
    assert _gate(tmp_path, [_pos(session_open=4000.0,
                                pin_bar=True)]).ready is True


# ------------------------------------------------------------ evil tz
def test_paper_evil_tzinfo_bar_never_crashes_or_fills():
    class EvilTZ(tzinfo):
        def __init__(self, mode):
            self.mode = mode
            self.n = 0

        def utcoffset(self, dt):
            self.n += 1
            if self.mode == "raise":
                raise RuntimeError("evil tz")
            return timedelta(hours=-12 if self.n % 2 else 14)

        def dst(self, dt):
            return timedelta(0)

    for mode in ("raise", "flip"):
        ex = PaperExecutor()
        assert ex.place_order(_req()).ok
        events = ex.advance(_bar(
            1, time=datetime(2026, 12, 14, 12, 0,
                             tzinfo=EvilTZ(mode))))
        assert not any(e["kind"] == "fill" for e in events), mode
        assert ex.positions() == []
    ex = PaperExecutor()
    assert ex.place_order(_req()).ok
    events = ex.advance(_bar(1, time=NOW))
    assert any(e["kind"] == "fill" for e in events)


# ------------------------------------------------------------ watchdog
def test_watchdog_beat_honest_and_symlink_parent_refused(tmp_path):
    beat = tmp_path / "hb.txt"
    dog = FeedWatchdog(WatchdogConfig(heartbeat_path=str(beat)))
    dog.beat()
    assert beat.is_file() and not beat.is_symlink()
    assert FeedWatchdog.heartbeat_age_s(beat) is not None
    victim_dir = tmp_path / "victim"
    victim_dir.mkdir()
    link_dir = tmp_path / "linkdir"
    link_dir.symlink_to(victim_dir, target_is_directory=True)
    dog2 = FeedWatchdog(WatchdogConfig(
        heartbeat_path=str(link_dir / "hb.txt")))
    dog2.beat()
    assert not (victim_dir / "hb.txt").exists()


def test_composed_honest_paths_still_work(tmp_path):
    ex = _filled_paper()
    assert len(ex.positions()) == 1
    assert _gate(tmp_path, [_pos()]).ready is True
    tick = iso._tick_from_wire(
        {"bid": 4000.0, "ask": 4000.2}, symbol="XAUUSD")
    assert tick["mid"] == pytest.approx(4000.1)
    assert Path(__file__).name == "test_exec13c_audit.py"
