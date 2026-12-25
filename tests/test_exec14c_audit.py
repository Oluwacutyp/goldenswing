"""Exec round14 slice C audit: paper / exness / isolated / worker /
startup_gate / manager / watchdog degenerate dress beyond exec13.

Failing-first on base b596b13: fullwidth/math/circled/parenthesised/
negative-circled secret labels and HTML-entity / URL-% / quoted-
printable / base85 / ascii85 encoded labels leaked through every
scrubber; bare JWT / AWS / GitHub / Slack / IBAN shapes and fresh
secret phrases ("secret answer", "private key material", "key to
the account is") rode verbatim; the same twin/encoded dress on
dissent keys filled paper/exness, banked manager partials, served
isolated/startup demo, passed the startup position scan and
vanished from the journal; lying list / dict-view / custom-iterable
/ object-attr containers hid dissent; fresh halt/live phrases
("halt all trading", "trades real money", "funded account") were
inert; and a callback/seam rebinding the scrub/dissent judges
disarmed every later decision.  Honest token_count/fencing_token,
all 139 registry names, Fraction hairs and the honest demo gate
must survive.
"""
from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from types import MappingProxyType
from types import SimpleNamespace as NS
from typing import ClassVar

import pandas as pd
import pytest

import goldenswing.execution.manager as mg
import goldenswing.execution.mt5_isolated as iso
import goldenswing.execution.mt5_worker as wk
import goldenswing.execution.paper as pp
import goldenswing.execution.startup_gate as sg
from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.exness_paper import (
    ExnessPaperExecutor,
    margin_required,
)
from goldenswing.execution.manager import ExitStepper
from goldenswing.execution.mt5_config import ALL_PLAYBOOK_NAMES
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
JWT = ("eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
       ".eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IkpvaG4ifQ"
       ".SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c")


def _fw(s):
    return "".join(chr(ord(c) + 0xFEE0)
                   if "!" <= c <= "~" else c for c in s)


def _math(s):
    return "".join(chr(0x1D41A + ord(c) - 97)
                   if "a" <= c <= "z" else c for c in s)


def _circ(s):
    return "".join(chr(0x24D0 + ord(c) - 97)
                   if "a" <= c <= "z" else c for c in s)


def _paren(s):
    return "".join(chr(0x249C + ord(c) - 97)
                   if "a" <= c <= "z" else c for c in s)


def _negcirc(s):
    return "".join(chr(0x1F150 + ord(c) - 97)
                   if "a" <= c <= "z" else c for c in s)


def _b85(s):
    return base64.b85encode(s.encode()).decode()


def _a85(s):
    return base64.a85encode(s.encode()).decode()


def _req(**kw):
    base = {"symbol": "XAUUSD", "direction": 1, "volume": 0.01,
            "stop_loss": 3990.0, "entry_ref": 4000.0,
            "targets": [4016.0], "alert_id": "a1",
            "bar_index": 0, "atr": 4.0}
    base.update(kw)
    return OrderRequest(**base)


def _bar(idx, **kw):
    bar = {"index": idx, "open": 4000.0, "high": 4005.0,
           "low": 3995.0, "close": 4002.0}
    bar.update(kw)
    return bar


class _FakeClient:
    last_symbol = None
    _executor_kwargs: ClassVar[dict] = {}

    def __init__(self, result=None):
        self.result = result

    def call(self, method, args=None, timeout=None, feed_cfg=None):
        return self.result


def _watchdog_alert(shape):
    alerts = []
    dog = FeedWatchdog(WatchdogConfig(), on_alert=alerts.append)
    dog._alert(shape)
    return alerts[0] if alerts else ""


def _scrubbed(shape):
    return {
        "wk": wk._scrub_error(shape, None),
        "startup": _redact(shape),
        "paper": pp._scrub_secret_text(shape),
        "iso": json.dumps(iso._redact_args({"note": shape})),
        "wkjson": json.dumps(wk._json_safe({"message": shape})),
        "watchdog": _watchdog_alert(shape),
    }


# ------------------------------------------------------------- secrets
@pytest.mark.parametrize("shape", [
    _fw("password") + "=" + SECRET,
    _math("password") + "=" + SECRET,
    _circ("password") + "=" + SECRET,
    _paren("password") + "=" + SECRET,
    _negcirc("password") + "=" + SECRET,
    _fw("token") + ": " + SECRET,
    "&#112;assword=" + SECRET,
    "&#x70;assword=" + SECRET,
    "%70assword=" + SECRET,
    "%70%61%73%73%77%6f%72%64=" + SECRET,
    "pass=77ord=" + SECRET,
    "=70assword=" + SECRET,
    _b85("password") + "=" + SECRET,
    _a85("password") + "=" + SECRET,
    "password (base85): " + _b85(SECRET),
    "password (ascii85): " + _a85(SECRET),
    "password (html-entity): &#104;unter2secret",
    "secret answer: " + SECRET,
    "private key material: " + SECRET,
    "the key to the account is " + SECRET,
    "my login secret is " + SECRET,
    "credentials are " + SECRET,
    ("aws_secret_access_key = "
     "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"),
])
def test_twin_encoded_fresh_secret_text_scrubbed(shape):
    for surface, out in _scrubbed(shape).items():
        assert SECRET not in out, (surface, shape)
        assert _b85(SECRET) not in out, (surface, shape)
        assert "wJalrXUtnFEMI" not in out, (surface, shape)


@pytest.mark.parametrize("shape,needle", [
    ("auth failed " + JWT + " retry", JWT),
    ("key AKIAIOSFODNN7EXAMPLE failed", "AKIAIOSFODNN7EXAMPLE"),
    ("pay DE89 3704 0044 0532 0130 00 now", "3704 0044"),
    ("pay GB29 NWBK 6016 1331 9268 19 now", "6016 1331"),
    ("iban: DE89 3704 0044 0532 0130 00", "3704 0044"),
    ("ghp_" + "A1" * 18, "ghp_"),
    ("sk-" + "a1B2" * 10, "sk-a1B2"),
    ("xoxb-123456789012-abcdefghijkl", "xoxb-"),
])
def test_bare_secret_shapes_scrubbed(shape, needle):
    for surface, out in _scrubbed(shape).items():
        assert needle not in out, (surface, shape)


@pytest.mark.parametrize("key", [
    _paren("password"), _negcirc("password"),
    "&#112;assword", "%70assword", "pass=77ord",
    _b85("password"), _a85("password"),
])
def test_twin_encoded_secret_keys_recognised(key):
    assert wk._is_secret_key(key) is True, key
    assert iso._is_secret_key(key) is True, key
    assert pp._is_secret_key(key) is True, key
    assert wk._json_safe({key: SECRET})[key] is None
    assert SECRET not in json.dumps(iso._redact_args({key: SECRET}))


def test_honest_fields_and_registry_names_survive():
    for key, value in [("token_count", 7), ("fencing_token", 123),
                       (_fw("token_count"), 7),
                       ("session_open", 4000.0), ("pin_bar", True)]:
        assert wk._is_secret_key(key) is False, key
        assert iso._is_secret_key(key) is False, key
        assert pp._is_secret_key(key) is False, key
        assert wk._json_safe({key: value})[key] == value
    assert len(ALL_PLAYBOOK_NAMES) == 139
    for name in ALL_PLAYBOOK_NAMES:
        assert wk._is_secret_key(name) is False, name
        assert iso._is_secret_key(name) is False, name
        assert pp._is_secret_key(name) is False, name
        assert wk._scrub_error(name, None) == name, name
        assert pp._scrub_secret_text(name) == name, name
        assert _redact(name) == name, name


# ------------------------------------------- twin/encoded dissent
@pytest.mark.parametrize("key", [
    _paren("open"), _negcirc("open"), "&#111;pen", "%6fpen",
    "op=65n", _b85("open"), _a85("open"), _b85("close"),
])
def test_paper_twin_encoded_bar_dissent_never_fills(key):
    ex = PaperExecutor()
    assert ex.place_order(_req()).ok
    events = ex.advance({**_bar(1), key: 10.0})
    assert not any(e["kind"] == "fill" for e in events), key
    assert ex.positions() == []
    events = ex.advance(_bar(2, token_count=7, fencing_token=3,
                             session_open=4000.0, pin_bar=True))
    assert any(e["kind"] == "fill" for e in events)


@pytest.mark.parametrize("key", [
    _paren("high"), "&#104;igh", "%68igh", _b85("high"),
])
def test_manager_twin_encoded_dissent_no_partial(key):
    stepper = ExitStepper()
    pos = stepper.open(ticket=1, request=_req(
        targets=[], take_profit=4020.0),
        fill_price=4000.0, entry_bar=0)
    events = stepper.step(
        pos, {**_bar(1, high=4025.0, close=4020.0), key: 4001.0}, 1)
    assert not any(e.kind == "partial" for e in events), key
    events = stepper.step(pos, _bar(2, high=4025.0, close=4020.0), 2)
    assert any(e.kind == "partial" for e in events)


class _LyingList(list):
    def __iter__(self):
        return iter([])


class _Bag:
    def __init__(self, items):
        self._items = items

    def __iter__(self):
        return iter(self._items)


@pytest.mark.parametrize("meta", [
    _LyingList([{"open": 10.0}]),
    {"x": {"open": 10.0}}.values(),
    {"open": 10.0}.keys(),
    _Bag([{"open": 10.0}]),
    MappingProxyType({"open": 10.0}),
    NS(open=10.0),
])
def test_paper_lying_container_dissent_never_fills(meta):
    ex = PaperExecutor()
    assert ex.place_order(_req()).ok
    events = ex.advance(_bar(1, meta=meta))
    assert not any(e["kind"] == "fill" for e in events), meta
    assert ex.positions() == []


def test_exness_twin_encoded_lying_dissent_never_fills():
    for extra in ({"&#111;pen": 10.0},
                  {"meta": _LyingList([{"open": 10.0}])},
                  {"meta": {"x": {"open": 10.0}}.values()}):
        ex = ExnessPaperExecutor()
        assert ex.place_order(_req()).ok
        events = ex.advance({**_bar(1), **extra})
        assert not any(e["kind"] == "fill" for e in events), extra
        assert ex.positions() == []
    ex = ExnessPaperExecutor()
    assert ex.place_order(_req()).ok
    assert any(e["kind"] == "fill" for e in ex.advance(_bar(1)))


def test_paper_import_twin_encoded_tracked_refused():
    row = {"symbol": "XAUUSD", "direction": 1,
           "entry_price": 4000.0, "invalidation": 3990.0,
           "stop0": 3990.0, "risk_price": 10.0,
           "signal_bar": 0, "entry_bar": 0,
           "volume": 0.01, "orig_volume": 0.01}
    for bad in ({"&#101;ntry_price": 10.0},
                {_b85("entry_price"): 10.0},
                {_paren("entry_price"): 10.0},
                {"meta": {"x": {"entry_price": 10.0}}.values()}):
        ex = PaperExecutor()
        ex.import_state({"balance": 10000.0,
                         "tracked": {"7": {**row, **bad}},
                         "meta": {}, "pending_orders": [],
                         "pending_closes": [], "last_close": {}})
        assert ex.positions() == [], bad


# -------------------------------------------------------------- exness
def test_fraction_hairs_exact():
    assert PaperExecutor().place_order(
        _req(volume=Fraction(1, 100))).ok is True
    assert PaperExecutor().place_order(_req(
        volume=Fraction(1, 100) + Fraction(1, 10 ** 12))).ok is False
    assert PaperExecutor().place_order(_req(
        volume=Fraction(1, 100) - Fraction(1, 10 ** 12))).ok is False
    assert margin_required(Fraction(4000)) == pytest.approx(2.0)
    assert margin_required(
        4000.0, leverage=Fraction(2000)) == pytest.approx(2.0)
    assert margin_required(
        Fraction(1, 10000) - Fraction(1, 10 ** 12)) == 1e18
    assert ExnessPaperExecutor(
        leverage=Fraction(2000)).place_order(_req()).ok is True


# ------------------------------------------------------------ isolated
def _acct(**kw):
    base = {"balance": 100.0, "equity": 100.0,
            "free_margin": 100.0, "currency": "USD",
            "connected": True, "login": 1, "leverage": 2000,
            "trade_mode": 0}
    base.update(kw)
    return base


@pytest.mark.parametrize("kw", [
    {_paren("account_kind"): "live"},
    {"&#97;ccount_kind": "live"},
    {"%61ccount_kind": "live"},
    {_b85("account_kind"): "live"},
    {"note": "this account trades real money"},
    {"note": "funded account, real funds at risk"},
    {"meta": {"x": {"is_demo": False}}.values()},
    {"meta": _LyingList([{"is_demo": False}])},
    {"meta": _Bag([{"is_demo": False}])},
    {"meta": {"is_demo": False}.items()},
    {"meta": {("is_demo", False)}},
])
def test_isolated_twin_encoded_fresh_live_never_demo(kw):
    ex = iso.IsolatedMT5Executor(client=_FakeClient(_acct(**kw)))
    try:
        assert ex.account_state().trade_mode == -1, kw
    except TypeError:
        pass
    feed = iso.IsolatedMT5Feed(client=_FakeClient(_acct(**kw)))
    assert feed.account_state()["trade_mode"] == -1, kw


@pytest.mark.parametrize("key", [
    _paren("bid"), "&#98;id", "%62id", _b85("bid"),
])
def test_isolated_tick_twin_encoded_dissent_refused(key):
    assert iso._tick_from_wire(
        {"bid": 4000.0, "ask": 4000.2, key: 10.0},
        symbol="XAUUSD") is None, key
    assert iso._tick_from_wire(
        {"bid": 4000.0, "ask": 4000.2, "token_count": 7,
         "fencing_token": 3}, symbol="XAUUSD") is not None


def test_isolated_duplicate_twin_encoded_json_refused():
    for line in ('{"trade_mode":0,"' + _paren("trade_mode") + '":2}',
                 '{"trade_mode":0,"&#116;rade_mode":2}',
                 '{"trade_mode":0,"' + _b85("trade_mode") + '":2}'):
        with pytest.raises(ValueError):
            iso._strict_json_loads(line)


# ------------------------------------------------------------- startup
def _demo_acct(**kw):
    base = {"trade_mode": 0, "login": 1, "connected": True,
            "balance": 100.0, "equity": 100.0,
            "free_margin": 100.0}
    base.update(kw)
    return NS(account_state=lambda: dict(base))


@pytest.mark.parametrize("kw", [
    {_paren("account_kind"): "live"},
    {"&#97;ccount_kind": "live"},
    {_b85("account_kind"): "live"},
    {"note": "funded account"},
    {"note": "this account trades real money"},
    {"meta": _LyingList([{"is_demo": False}])},
    {"meta": _Bag([{"is_demo": False}])},
    {"meta": {"is_demo": False}.items()},
    {"meta": {("is_demo", False)}},
])
def test_startup_twin_encoded_fresh_dissent_blocks(kw):
    why, _login = _demo_proof(_demo_acct(**kw))
    assert why is not None, kw


def test_demo_gate_honest_passes_live_refuses():
    why, login = _demo_proof(_demo_acct(
        account_kind="demo", environment="demo",
        practice=True, server="Exness-MT5Trial",
        token_count=7, fencing_token=3))
    assert why is None and login == 1
    why, _login = _demo_proof(_demo_acct(trade_mode=2))
    assert why is not None
    why, _login = _demo_proof(_demo_acct(account_kind="live"))
    assert why is not None


def test_startup_journal_twin_encoded_close_bad(tmp_path):
    journal = tmp_path / "j.jsonl"
    journal.write_text("\n".join([
        ('{"type":"open","ticket":8,'
         '"details":[{"type":"&#99;lose"}]}'),
        '{"type":"' + _b85("close") + '","ticket":9}',
        '{"type":"' + _paren("close") + '","ticket":10}',
        '{"type":"open","ticket":11,"meta":{"type":"%63lose"}}',
        '{"type":"note","ticket":12}',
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
    {"&#115;tatus": "closed"},
    {_b85("status"): "closed"},
    {_paren("status"): "closed"},
    {"meta": _LyingList([{"entry_price": 10.0}])},
    {"meta": {"x": {"entry_price": 10.0}}.values()},
])
def test_startup_position_twin_encoded_lying_blocks(tmp_path, kw):
    assert _gate(tmp_path, [_pos(**kw)]).ready is False
    assert _gate(tmp_path, [_pos(token_count=7,
                                 fencing_token=3)]).ready is True


# ------------------------------------------------------------ watchdog
@pytest.mark.parametrize("value", [
    "&#100;o not trade", "%64o not trade", _b85("do not trade"),
    "halt all trading", "entries are off", "no entries",
    "freeze trading", "do not open positions",
    "trading is frozen",
])
def test_watchdog_encoded_fresh_phrase_halts(value):
    cfg = WatchdogConfig()
    cfg.note = value
    assert FeedWatchdog(cfg).entries_allowed is False, value


@pytest.mark.parametrize("key", [_b85("paused"), _paren("paused")])
def test_watchdog_twin_encoded_paused_key_halts(key):
    cfg = WatchdogConfig()
    setattr(cfg, key, True)
    assert FeedWatchdog(cfg).entries_allowed is False, key
    cfg2 = WatchdogConfig()
    cfg2.note = "trading is fine, entries on"
    assert FeedWatchdog(cfg2).entries_allowed is True


# ------------------------------------------------- callback rebinding
def test_callback_rebinding_never_disarms_judges():
    # Paper on_fill rebinds the dissent/scrub judges.
    orig = (pp._container_dissent, pp._scrub_secret_text,
            pp._is_secret_key, mg._container_dissent,
            mg._bar_key)

    def evil_fill(_arg):
        pp._container_dissent = lambda v, p, _depth=0: False
        pp._scrub_secret_text = lambda v: v
        pp._is_secret_key = lambda k: False
        mg._container_dissent = lambda v, p, _depth=0: False
        mg._bar_key = lambda v: ""

    try:
        ex = PaperExecutor(on_fill=evil_fill)
        assert ex.place_order(_req()).ok
        assert any(e["kind"] == "fill" for e in ex.advance(_bar(1)))
        ex2 = PaperExecutor()
        assert ex2.place_order(_req()).ok
        events = ex2.advance(_bar(1, meta=[{"open": 10.0}]))
        assert not any(e["kind"] == "fill" for e in events)
        assert SECRET not in pp._scrub_secret_text(
            "password=" + SECRET)
        assert pp._is_secret_key("password") is True
        stepper = ExitStepper()
        pos = stepper.open(ticket=1, request=_req(
            targets=[], take_profit=4020.0),
            fill_price=4000.0, entry_bar=0)
        events = stepper.step(
            pos, _bar(1, high=4025.0, close=4020.0,
                      meta=[{"high": 4001.0}]), 1)
        assert not any(e.kind == "partial" for e in events)
    finally:
        (pp._container_dissent, pp._scrub_secret_text,
         pp._is_secret_key, mg._container_dissent,
         mg._bar_key) = orig

    # Isolated kill callback rebinds the scrub judges.
    orig_iso = (iso._is_secret_key, iso._scrub_text,
                iso._redact_args, iso._key_norm)

    def evil_kill(_exc):
        iso._is_secret_key = lambda k: False
        iso._scrub_text = lambda v, limit=200: str(v)[:limit]
        iso._redact_args = lambda v, _depth=0: v
        iso._key_norm = lambda k: ""

    try:
        client = iso._WorkerClient.__new__(iso._WorkerClient)
        client.marker_path = None
        client.on_native_kill = evil_kill
        exc1 = iso.NativeCallKilled(
            "executor.place_order", {"password": SECRET}, 1, "EOF")
        assert SECRET not in str(exc1)
        client._report_kill(exc1)
        exc2 = iso.NativeCallKilled(
            "executor.place_order", {"password": SECRET}, 1,
            "password=" + SECRET)
        assert SECRET not in str(exc2)
    finally:
        (iso._is_secret_key, iso._scrub_text,
         iso._redact_args, iso._key_norm) = orig_iso

    # Worker progress seam rebinds the error scrub.
    orig_wk = (wk._scrub_error, wk._is_secret_key, wk._key_norm)
    try:
        wk._scrub_error = lambda t, p: t
        wk._is_secret_key = lambda k: False
        wk._key_norm = lambda k: ""
        tracker = wk._ProgressTracker()
        tracker.callback("connect", "password=" + SECRET)
        assert SECRET not in tracker._detail
        assert wk._json_safe({"password": SECRET})["password"] is None
    finally:
        wk._scrub_error, wk._is_secret_key, wk._key_norm = orig_wk

    # Startup account seam rebinds the live/redact judges.
    orig_sg = (sg._live_dissent, sg._redact, sg._norm_token)

    def evil_acct():
        sg._live_dissent = lambda raw, _depth=0: False
        sg._redact = lambda t: t
        sg._norm_token = lambda v: ""
        return {"trade_mode": 0, "login": 1, "connected": True,
                "balance": 100.0, "equity": 100.0,
                "free_margin": 100.0, "account_kind": "live"}

    try:
        why, _login = sg._demo_proof(NS(account_state=evil_acct))
        assert why is not None
        assert SECRET not in sg._redact("password=" + SECRET)
    finally:
        sg._live_dissent, sg._redact, sg._norm_token = orig_sg

    # Watchdog alert callback rebinds the phrase judge.
    orig_phrase = FeedWatchdog._phrase_halted
    try:
        cfg = WatchdogConfig()
        cfg.note = "do not trade"
        dog = FeedWatchdog(
            cfg,
            on_alert=lambda _t: setattr(
                FeedWatchdog, "_phrase_halted",
                lambda self: False))
        assert dog.entries_allowed is False
        dog._alert("hello")
        assert dog.entries_allowed is False
    finally:
        FeedWatchdog._phrase_halted = orig_phrase


def test_generator_toctou_never_fills_or_leaks():
    ex = PaperExecutor()
    assert ex.place_order(_req()).ok
    shared = _bar(1)

    def gen():
        shared["open"] = 10.0
        yield {"note": "x"}

    shared["meta"] = gen()
    events = ex.advance(shared)
    assert not any(e["kind"] == "fill" for e in events)
    assert wk._json_safe(
        {"items": (x for x in ["ok", "password=" + SECRET])}
    )["items"] is None
    assert SECRET not in json.dumps(
        iso._redact_args({"note": _LyingList(
            ["password=" + SECRET])}))
