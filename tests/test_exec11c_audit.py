"""Exec round11 slice C audit: paper / exness / isolated / worker /
manager / startup_gate degenerate dress beyond exec10.

Failing-first on base 2fdbad4: a respelled bar twin buried past
512 keys filled; a foreign-scale last_close let modify_sl book a
stop above entry and strand the position unmanaged; a mutated
negative half-spread filled 100 points favourable; imported
banked legs / policy ids / final reasons carried secrets into
export; dust off-grid imports booked; a future-dated bar filled
and poisoned the replay cursor; junk pending-close entries
crashed the pump; the Exness protective pass read only the exact
adverse spelling; manager close synonyms (stop_out/liquidation)
left the book open; secret synonyms (pwd/passphrase/session/
authorization/secret_key) leaked through worker/isolated/startup
redaction and worker result strings; feed_cfg could flip the UTC
offset; junk hello identity types floored silently to attach;
replayed worker request ids re-dispatched; the isolated feed
account served negative money and is_demo/server
dissent as proven demo; wire frames carried extra keys, a
foreign-scale close jump, absurd spread and a time column at
odds with the index; tick synonym prices dissented unjudged;
poll_status reasons leaked secrets; ok+error reply envelopes
booked success; a market fill beyond target / through stop
booked ok; startup demo proof ignored is_demo/account_type/
server/leverage/credit/profit/margin_level dissent; journal
synonym records (event/kind/action, exit/liquidation) vanished
from the divergence scan; frame OHLC incoherence, duplicate
clocks and a foreign H1 close PASSed; gold-variant rows escaped
the divergence scan and pending TP geometry was unjudged.
"""
from __future__ import annotations

import json
import queue
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as NS
from typing import ClassVar

import pandas as pd
import pytest

import goldenswing.execution.mt5_isolated as iso
import goldenswing.execution.mt5_worker as wk
from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.exness_paper import ExnessPaperExecutor
from goldenswing.execution.manager import ExitEvent, ExitStepper
from goldenswing.execution.paper import PaperExecutor
from goldenswing.execution.startup_gate import (
    _demo_proof,
    _frame_corruption,
    _redact,
    _scan_journal_tail,
    run_startup_gate,
)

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


def _filled_paper(**kw):
    ex = PaperExecutor(**kw)
    assert ex.place_order(_req()).ok
    assert any(e["kind"] == "fill" for e in ex.advance(_bar(1)))
    return ex


# ------------------------------------------------------------- paper
def test_paper_bar_twin_buried_past_512_keys_never_fills():
    ex = PaperExecutor()
    assert ex.place_order(_req()).ok
    bar = _bar(1)
    for i in range(600):
        bar[f"junk{i}"] = i
    bar["0pen"] = 10.0
    events = ex.advance(bar)
    assert not any(e["kind"] == "fill" for e in events)
    assert ex.positions() == []
    assert any(e["kind"] == "fill" for e in ex.advance(_bar(2)))


def test_paper_modify_sl_foreign_last_close_never_strands():
    ex = _filled_paper()
    ex._last_close["XAUUSD"] = 1e12
    res = ex.modify_sl(1, 5000.0)
    assert res.ok is False
    # Honest tightening still works against the entry truth.
    assert ex.modify_sl(1, 3995.0).ok is True


def test_paper_mutated_negative_half_spread_never_mints():
    ex = PaperExecutor()
    ex._half_spread = -100.0
    assert ex.place_order(_req()).ok
    events = ex.advance(_bar(1))
    fill = [e for e in events if e["kind"] == "fill"]
    assert fill and 4000.0 <= fill[0]["price"] <= 4001.0


def test_paper_import_secret_dress_never_exports():
    ex = _filled_paper()
    state = ex.export_state()
    state["tracked"]["1"]["banked_legs"] = [
        {"volume": 0.01, "pass" + "word": SECRET,
         "note": "pwd=" + SECRET}]
    state["tracked"]["1"]["management_policy_id"] = \
        "pass" + "word=" + SECRET
    state["meta"]["1"]["final_reason"] = "pass" + "word=" + SECRET
    ex2 = PaperExecutor()
    ex2.import_state(state)
    assert SECRET not in json.dumps(ex2.export_state())
    assert len(ex2.positions()) == 1


@pytest.mark.parametrize("tracked", [
    {"volume": 0.0001, "orig_volume": 0.0001},
    {"volume": 0.01, "orig_volume": 0.01, "stop0": 3999.99999,
     "invalidation": 3999.99999, "risk_price": 0.00001},
    {"volume": 0.01, "orig_volume": 0.01, "bars_held": 10 ** 12},
    {"volume": 0.01, "orig_volume": 0.01, "atr": 1e12},
])
def test_paper_import_dust_or_incoherent_tracked_refused(tracked):
    row = {"symbol": "XAUUSD", "direction": 1,
           "entry_price": 4000.0, "invalidation": 3990.0,
           "stop0": 3990.0, "risk_price": 10.0,
           "signal_bar": 0, "entry_bar": 0}
    row.update(tracked)
    ex = PaperExecutor()
    ex.import_state({"balance": 10000.0, "tracked": {"7": row},
                     "meta": {}, "pending_orders": [],
                     "pending_closes": [], "last_close": {}})
    if "bars_held" in tracked or "atr" in tracked:
        # Sanitized to sane bounds, never the forged magnitude.
        pos = list(ex._tracked.values())
        assert not pos or (pos[0].bars_held <= 10000
                           and pos[0].atr <= 4000.0)
    else:
        assert ex.positions() == []


def test_paper_future_bar_never_fills_or_poisons_cursor():
    ex = PaperExecutor()
    assert ex.place_order(_req()).ok
    events = ex.advance(_bar(1, time=time.time() + 86400.0))
    assert not any(e["kind"] == "fill" for e in events)
    events = ex.advance(_bar(2, time=time.time()))
    assert any(e["kind"] == "fill" for e in events)


def test_paper_junk_pending_close_entry_never_crashes_pump():
    ex = _filled_paper()
    ex._pending_closes = [("junk",), "junk", (1, 0.01, 0.01)]
    events = ex.advance(_bar(2))
    assert isinstance(events, list)
    assert len(ex.positions()) == 1


def test_exness_protective_respelled_adverse_stops_out():
    ex = ExnessPaperExecutor(balance=6.0)
    assert ex.place_order(_req()).ok
    assert any(e["kind"] == "fill" for e in ex.advance(_bar(1)))
    # Corrupt bar: respelled low through the equity stop-out
    # price (~3994) but above the structural stop (3989).
    events = ex.advance({"index": 2, "open": 4000.0,
                         "high": 4005.0, "l0w": 3993.5,
                         "close": "junk"})
    assert any(e.get("reason") == "stop_out_blowup"
               for e in events)
    assert ex.positions() == []
    assert ex._balance == 0.0


# ----------------------------------------------------------- manager
@pytest.mark.parametrize("reason", [
    "stop_out", "liquidation", "margin_call", "blowup",
    "stopout", "STOP-OUT-BLOWUP", "Stop Out Blowup",
])
def test_manager_close_synonyms_close_the_book(reason):
    stepper = ExitStepper()
    pos = stepper.open(ticket=1, request=_req(),
                       fill_price=4000.0, entry_bar=0)
    ExitStepper.apply(pos, ExitEvent("close", reason, 0.01, 3990.0))
    assert pos.closed is True
    assert pos.volume == 0.0


@pytest.mark.parametrize("reason", [
    "st\u043ep", "st0p", "stop\u200b", "\uff53top", "s t o p",
    "liquid\u0430tion", "margin-c\u0430ll",
])
def test_manager_respelled_close_reason_never_dispatches(reason):
    # Battery70: synonym folding rode _bar_key's homoglyph/leet
    # canonicalisation, so a respelled reason forged the close
    # exec7c refuses.  ASCII synonyms above still close; any
    # non-ASCII/leet dress is unknown and never dispatches.
    stepper = ExitStepper()
    pos = stepper.open(ticket=1, request=_req(),
                       fill_price=4000.0, entry_bar=0)
    ExitStepper.apply(pos, ExitEvent("close", reason, 0.01, 3990.0))
    assert pos.closed is False
    assert pos.volume == 0.01


def test_manager_tp_only_request_banks_and_scalp_synonym():
    stepper = ExitStepper()
    pos = stepper.open(
        ticket=1,
        request=_req(targets=[], take_profit=4020.0,
                     is_scalp="true"),
        fill_price=4000.0, entry_bar=0)
    assert pos.closed is False
    assert pos.partial_price == 4020.0
    assert pos.is_scalp is True


def test_manager_target_flood_never_banks():
    stepper = ExitStepper()
    pos = stepper.open(
        ticket=1,
        request=_req(targets=[4010.0 + i for i in range(200)]),
        fill_price=4000.0, entry_bar=0)
    assert pos.partial_price is None


# ----------------------------------------------------- worker secret
@pytest.mark.parametrize("key", [
    "pwd", "passphrase", "session_id", "authorization",
    "secret_key", "passwords", "private", "seed_phrase",
    "mnemonic", "api_secret_key",
])
def test_secret_key_synonyms_recognised(key):
    assert wk._is_secret_key(key) is True
    assert iso._is_secret_key(key) is True


def test_secret_string_shapes_scrubbed_everywhere():
    shapes = [
        "pwd=" + SECRET, "passphrase: " + SECRET,
        "session=" + SECRET,
        "Authorization: Basic " + SECRET,
        "https://user:" + SECRET + "@host/x",
        "secret key: " + SECRET,
        "pass" + "word is " + SECRET,
    ]
    for shape in shapes:
        assert SECRET not in wk._scrub_error(shape, None), shape
        assert SECRET not in _redact(shape), shape
        assert SECRET not in json.dumps(
            wk._json_safe({"message": shape})), shape
        assert SECRET not in json.dumps(
            iso._redact_args({"note": shape})), shape


def test_redact_args_containers_never_verbatim():
    out = iso._redact_args({"x": {SECRET}, "y": b"bytes",
                            "z": ({"pwd": SECRET},)})
    assert SECRET not in repr(out)


def _worker_with_cfg(**cfg_kw):
    worker = wk._Worker()
    worker.feed = NS(cfg=wk._feed_cfg(
        {"symbol": "XAUUSD", **cfg_kw}))
    return worker


def test_feed_cfg_utc_offset_flip_refused():
    worker = _worker_with_cfg(utc_offset_hours=2.0)
    with pytest.raises(TypeError):
        worker._apply_feed_cfg(
            {"symbol": "XAUUSD", "utc_offset_hours": 12.0},
            "feed.tick")
    assert worker.feed.cfg.utc_offset_hours == 2.0


@pytest.mark.parametrize("cfg", [
    {"login": "123"}, {"login": True}, {"login": 1.5},
    {"password": 123}, {"server": 123},
    {"terminal_path": 123}, {"warmup_cache_dir": ["x"]},
    {"utc_offset_hours": "2"}, {"max_connect_attempts": "5"},
    {"tick_interval": "0.25"}, {"symbol_explicit": "yes"},
])
def test_worker_feed_cfg_junk_identity_never_floors(cfg):
    with pytest.raises((TypeError, ValueError)):
        wk._feed_cfg({"symbol": "XAUUSD", **cfg})


def test_worker_replayed_request_id_never_redispatches():
    root = Path(__file__).resolve().parent.parent
    lines = [
        {"id": 1, "method": "die_next", "args": {}},
        # Replay of id 1 with a different method: must not
        # dispatch (the armed die_next would kill on ping? no —
        # ping is not feed/executor; use feed.tick to prove the
        # second dispatch never runs: it would die the worker).
        {"id": 1, "method": "feed.tick", "args": {}},
        {"id": 2, "method": "ping", "args": {}},
    ]
    proc = subprocess.run(
        [sys.executable, "-m", "goldenswing.execution.mt5_worker"],
        input="\n".join(json.dumps(x) for x in lines) + "\n",
        capture_output=True, text=True, timeout=60,
        cwd=str(root), check=False)
    replies = [json.loads(x) for x in proc.stdout.splitlines()
               if x.strip()]
    assert proc.returncode == 0, proc.stderr
    assert replies[0]["ok"] is True
    assert replies[1]["ok"] is False
    assert replies[2]["ok"] is True


# ---------------------------------------------------------- isolated
def test_isolated_feed_account_dissent_never_proven_demo():
    feed = iso.IsolatedMT5Feed(client=_FakeClient({
        "balance": -100.0, "equity": -50.0, "margin": 0.0,
        "free_margin": -50.0, "currency": "USD", "login": 1,
        "leverage": 2000, "trade_mode": 0,
        "is_demo": False, "server": "Exness-MT5Real"}))
    acct = feed.account_state()
    assert acct["trade_mode"] == -1
    assert acct["balance"] is None
    assert acct["equity"] is None


def test_isolated_executor_account_server_real_never_demo():
    ex = iso.IsolatedMT5Executor(client=_FakeClient({
        "balance": 100.0, "equity": 100.0, "free_margin": 100.0,
        "currency": "USD", "connected": True, "login": 1,
        "leverage": 2000, "trade_mode": 0,
        "server": "Exness-MT5Real", "company": "Exness"}))
    state = ex.account_state()
    assert state.trade_mode == -1
    assert state.server == "Exness-MT5Real"


@pytest.mark.parametrize("data", [
    {"__dataframe__": True, "allow_live": True,
     "columns": ["close"], "index": ["2026-12-14T10:00:00"],
     "rows": [[4002.0]]},
    {"__dataframe__": True,
     "columns": ["open", "high", "low", "close"],
     "index": ["2026-12-14T10:00:00", "2026-12-14T11:00:00"],
     "rows": [[4000.0, 4005.0, 3995.0, 4000.0],
              [2000.0, 2005.0, 1995.0, 2000.0]]},
    # Spread is POINTS: 9999 points at point 0.01 is $99.99,
    # beyond 2% of close — absurd in price units.  (Without
    # a point, points are never compared to price: that
    # cross-unit check refused honest digits-3 gold bars.)
    {"__dataframe__": True, "point": 0.01,
     "columns": ["open", "high", "low", "close", "spread"],
     "index": ["2026-12-14T10:00:00"],
     "rows": [[4000.0, 4005.0, 3995.0, 4002.0, 9999.0]]},
    {"__dataframe__": True, "columns": ["time", "close"],
     "index": ["2026-12-14T10:00:00"],
     "rows": [["2020-01-01T00:00:00", 4002.0]]},
    {"__dataframe__": True, "columns": ["close", "flags"],
     "index": ["2026-12-14T10:00:00"],
     "rows": [[4002.0, -5]]},
])
def test_isolated_frame_dress_refused(data):
    with pytest.raises(RuntimeError):
        iso._frame_from_wire(data)
    # Honest producer shape: epoch-seconds server time column
    # offset from the UTC index by the broker offset (+3h).
    _epoch = int(datetime(2026, 12, 14, 13, 0,
                          tzinfo=timezone.utc).timestamp())
    honest = iso._frame_from_wire({
        "__dataframe__": True, "columns": ["time", "close"],
        "index": ["2026-12-14T10:00:00+00:00"],
        "rows": [[_epoch, 4002.0]]})
    assert len(honest) == 1
    # Mixed naive index / aware time cell naming the same
    # instant is coherent (battery70: it crashed raw with a
    # tz-naive/aware TypeError); a divergent aware cell
    # refuses named, never crashes.
    mixed = iso._frame_from_wire({
        "__dataframe__": True, "columns": ["time", "close"],
        "index": ["2026-12-14T10:00:00"],
        "rows": [["2026-12-14T10:00:00+00:00", 4002.0]]})
    assert len(mixed) == 1
    with pytest.raises(RuntimeError):
        iso._frame_from_wire({
            "__dataframe__": True,
            "columns": ["time", "close"],
            "index": ["2026-12-14T10:00:00"],
            "rows": [["2026-12-14T13:00:00+00:00", 4002.0]]})


def test_isolated_tick_frame_time_column_validated():
    # Battery70: the honest ticks_range wire shape — aware
    # stamps in the time column over a positional index —
    # crashed _frame_from_wire (tz-naive index minus aware
    # cell), killing /export_all ticks through the isolated
    # feed.  It validates on its own clock now; junk tick
    # stamps refuse named.
    honest = iso._frame_from_wire({
        "__dataframe__": True,
        "columns": ["time", "bid", "ask", "volume", "flags"],
        "index": [0, 1],
        "rows": [["2026-12-14T10:00:00+00:00", 4000.0, 4000.3,
                  1, 0],
                 ["2026-12-14T10:00:01+00:00", 4000.1, 4000.4,
                  1, 0]]})
    assert len(honest) == 2
    for rows in (
            # out of order
            [["2026-12-14T10:00:01+00:00", 4000.0, 4000.3, 1, 0],
             ["2026-12-14T10:00:00+00:00", 4000.1, 4000.4, 1, 0]],
            # date-only is not an instant
            [["2026-12-14", 4000.0, 4000.3, 1, 0]],
            # missing stamp
            [[None, 4000.0, 4000.3, 1, 0]],
            # millisecond epoch is out of band, never guessed
            [[1765706400000, 4000.0, 4000.3, 1, 0]],
            # far future
            [["2099-12-14T10:00:00+00:00", 4000.0, 4000.3,
              1, 0]]):
        with pytest.raises(RuntimeError):
            iso._frame_from_wire({
                "__dataframe__": True,
                "columns": ["time", "bid", "ask", "volume",
                            "flags"],
                "index": list(range(len(rows))),
                "rows": rows})


def test_isolated_tick_synonym_dissent_refused():
    tick = iso._tick_from_wire(
        {"bid": 4000.0, "ask": 4000.2, "bid_price": 10.0,
         "ask_price": 10.2}, symbol="XAUUSD")
    assert tick is None
    honest = iso._tick_from_wire(
        {"bid": 4000.0, "ask": 4000.2}, symbol="XAUUSD")
    assert honest is not None


def test_isolated_poll_status_reason_scrubbed():
    feed = iso.IsolatedMT5Feed(client=_FakeClient(
        {"ok": True, "reason": "pass" + "word=" + SECRET}))
    status = feed.poll_status()
    assert SECRET not in json.dumps(status)


@pytest.mark.parametrize("reply", [
    {"id": 1, "ok": True, "result": {"pong": True},
     "error": "boom", "symbol": None},
    {"id": 1, "ok": False, "error": "boom",
     "result": {"pong": True}, "symbol": None},
])
def test_isolated_reply_both_outcomes_corrupt(reply):
    client = object.__new__(iso._WorkerClient)
    client._next_id = 0
    client._feed_cfg = None
    client._last_symbol = None
    client._lines = queue.Queue()
    client._lines.put(json.dumps(reply))
    client._proc = NS(pid=42, stdin=NS(
        write=lambda _b: None, flush=lambda: None))
    with pytest.raises(RuntimeError):
        client._request("ping", {}, timeout=5)


@pytest.mark.parametrize("price", [4050.0, 3980.0])
def test_isolated_market_fill_beyond_geometry_unknown(price):
    ex = iso.IsolatedMT5Executor(client=_FakeClient({
        "ok": True, "ticket": 9, "price": price, "volume": 0.01,
        "message": "ok", "retcode": 10009, "reason_code": ""}))
    res = ex.place_order(_req(take_profit=4010.0))
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"


def test_isolated_killzone_limit_still_rests_exact():
    # Owner payload: 3719.9 market vs 3668 limit rests, never
    # converts; the placed reply must name the limit price.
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


# ----------------------------------------------------------- startup
def _demo_acct(**kw):
    base = {"trade_mode": 0, "login": 1, "connected": True,
            "balance": 100.0, "equity": 100.0,
            "free_margin": 100.0}
    base.update(kw)
    return NS(account_state=lambda: dict(base))


@pytest.mark.parametrize("kw", [
    {"server": "Exness-MT5Real"},
    {"is_demo": False},
    {"account_type": "real"},
    {"live": True},
    {"leverage": 0},
    {"leverage": "2000"},
    {"credit": -1000.0},
    {"profit": -1000.0},
    {"margin": 50.0, "free_margin": 50.0, "margin_level": 0.0},
    {"currency": "usd"},
    {"company": "x" * 500},
])
def test_startup_demo_synonym_dissent_blocks(kw):
    why, _login = _demo_proof(_demo_acct(**kw))
    assert why is not None


def test_startup_demo_honest_identity_passes():
    why, login = _demo_proof(_demo_acct(
        server="Exness-MT5Trial", company="Exness",
        name="Demo User", leverage=2000, credit=0.0,
        profit=0.0, margin_level=0.0, currency="USD"))
    assert why is None
    assert login == 1


def test_startup_journal_synonym_records_bad(tmp_path):
    journal = tmp_path / "j.jsonl"
    journal.write_text("\n".join(json.dumps(r) for r in [
        {"event": "close", "ticket": 5},
        {"type": "exit", "ticket": 6},
        {"kind": "close", "ticket": 7},
        {"action": "open", "ticket": 8},
        {"type": "liquidation", "ticket": 9},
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


@pytest.mark.parametrize("mutate", ["ohlc", "dup", "foreign_h1"])
def test_startup_frame_dress_corrupt(mutate):
    frames = _frames()
    if mutate == "ohlc":
        frames["H4"] = pd.DataFrame(
            {"open": [4000.0], "high": [3990.0],
             "low": [4010.0], "close": [4002.0]},
            index=pd.DatetimeIndex([NOW - timedelta(hours=8)]))
    elif mutate == "dup":
        frames["H4"] = pd.DataFrame(
            {"close": [4000.0, 4001.0]},
            index=pd.DatetimeIndex(
                [NOW - timedelta(hours=8)] * 2))
    else:
        frames["H1"] = pd.DataFrame(
            {"close": [10.0]},
            index=pd.DatetimeIndex([NOW - timedelta(hours=2)]))
    assert _frame_corruption(frames, NOW) is not None


def _pos(ticket=1, magic=MAGIC, **kw):
    base = {"ticket": ticket, "magic": magic, "volume": 0.01,
            "symbol": "XAUUSD", "direction": 1,
            "entry_price": 4000.0, "sl": 3990.0, "tp": None}
    base.update(kw)
    return NS(**base)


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


def test_startup_gold_variant_divergence_blocks(tmp_path):
    verdict = _gate(
        tmp_path, [_pos(5, symbol="XAUUSDm")],
        journal_text=json.dumps(
            {"type": "close", "ticket": 5}) + "\n")
    assert verdict.ready is False


def test_startup_pending_wrong_side_tp_blocks(tmp_path):
    pending = NS(ticket=7, magic=MAGIC, volume=0.01,
                 symbol="XAUUSD", direction=1, price=3990.0,
                 sl=3980.0, tp=3985.0)
    verdict = _gate(tmp_path, [], pendings=[pending])
    assert verdict.ready is False


def test_composed_honest_paths_still_work(tmp_path):
    ex = _filled_paper()
    assert len(ex.positions()) == 1
    assert _gate(tmp_path, [_pos()]).ready is True
    worker = _worker_with_cfg(login=1, server="S",
                              utc_offset_hours=2.0)
    worker._apply_feed_cfg(
        {"symbol": "XAUUSD.r", "login": 1, "server": "S",
         "utc_offset_hours": 2.0}, "feed.tick")
    assert worker.feed.cfg.symbol == "XAUUSD.r"
    tick = iso._tick_from_wire(
        {"bid": 4000.0, "ask": 4000.2}, symbol="XAUUSD")
    assert tick["mid"] == pytest.approx(4000.1)
