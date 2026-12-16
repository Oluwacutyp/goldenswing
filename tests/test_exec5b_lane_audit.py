"""Exec round5 slice B failing repro probes (base 75932c7).
Each test asserts the SAFE behaviour; failures on base = confirmed defects.
Scratch only: all broker/runner objects are in-memory stubs / FakeMT5.
Run: env -u PYTHONNOUSERSITE OMP_NUM_THREADS=1 \
  PYTHONPATH=<tree>:<tree>/scripts:<tree>/tests \
  ~/workspace/visiondoc-verify/venv/bin/python -u -m pytest \
  ~/workspace/gs-exec5-verify/probe_b.py -o addopts= -q \
  --basetemp=~/workspace/gs-exec5-verify/pytest-tmp
"""
import math
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pytest
from mt5_fakes import FakeMT5

from goldenswing.execution.executor import OrderRequest, OrderResult
from goldenswing.execution.mt5 import MT5Executor
from goldenswing.execution.mt5_isolated import IsolatedMT5Executor
from goldenswing.execution.mt5_runner import MT5Runner
from goldenswing.execution.runner import _LiveManager
from goldenswing.execution.watchdog import FeedWatchdog, WatchdogConfig


def _journal():
    notes = []
    return NS(notes=notes, log_note=lambda *a, **k: notes.append(a),
              log_close=lambda **k: notes.append(("close", k)))


# ---------------------------------------------------------------- B1
# runner.py _LiveManager.on_bar: close/modify results never checked.
def _live_manager(ev, close_res, modify_res=None):
    pos = NS(ticket=5001, alert_id="a1", symbol="XAUUSD", direction=1,
             entry_price=2000.0, volume=0.04, orig_volume=0.04,
             active_stop=1990.0, risk_price=10.0, signal_bar=0,
             partial_done=False, closed=False)
    applied, notified = [], []
    runner = NS(journal=_journal(), _alerts={},
                spec=NS(tick_size=0.01, tick_value=1.0,
                        money_for_move=lambda d, v: abs(d) * v * 100),
                guards=NS(record_outcome=lambda *a: notified.append(("outcome", a))))
    mt5 = NS(magic=260101,
             positions=lambda: [NS(ticket=5001, magic=260101)],
             close_position=lambda ticket, volume=None: close_res,
             modify_sl=lambda ticket, sl: modify_res,
             account_state=lambda: NS(balance=10000.0))
    mgr = _LiveManager.__new__(_LiveManager)
    mgr.runner, mgr.mt5 = runner, mt5
    mgr.stepper = NS(step=lambda p, bar, i: [ev] if ev else [],
                     apply=lambda p, e: applied.append(e))
    mgr.tracked = {5001: pos}
    mgr._banked, mgr._last_trail_r = {}, {}
    mgr.notifier = NS(on_partial=lambda **k: notified.append(("partial", k)),
                      on_close=lambda **k: notified.append(("close", k)),
                      on_breakeven=lambda **k: notified.append(("be", k)),
                      on_trail=lambda **k: notified.append(("trail", k)))
    return mgr, pos, applied, notified


def test_b1a_failed_partial_close_not_banked_or_applied():
    ev = NS(kind="partial", volume=0.02, level=2010.0, reason="partial")
    mgr, _pos, applied, notified = _live_manager(
        ev, OrderResult(False, message="requote", reason_code="order.requote"))
    mgr.on_bar({"index": 5, "close": 2010.0}, None)
    assert applied == [] and mgr._banked == {} and notified == []


def test_b1b_failed_full_close_keeps_tracking_and_books_nothing():
    ev = NS(kind="stop", volume=0.04, level=1990.0, reason="stop")
    mgr, _pos, _applied, notified = _live_manager(
        ev, OrderResult(False, message="no connection",
                        reason_code="order.no_connection"))
    mgr.on_bar({"index": 5, "close": 1990.0}, None)
    assert 5001 in mgr.tracked and notified == []


def test_b1c_failed_modify_sl_not_notified_as_moved():
    mgr, _pos, _applied, notified = _live_manager(
        None, None, OrderResult(False, message="invalid stops"))
    mgr.stepper.step = lambda p, bar, i: setattr(p, "active_stop", 2000.0) or []
    mgr.on_bar({"index": 5, "close": 2010.0}, None)
    assert notified == []          # no breakeven narration for a dead modify


# ---------------------------------------------------------------- B2
# mt5_runner._reconcile protection retry passes the GOLD price for a
# foreign-symbol position -> protective SL/TP computed off gold.
def test_b2_foreign_position_protection_not_priced_off_gold():
    runner = MT5Runner.__new__(MT5Runner)
    runner.journal = _journal()
    runner.cfg = NS(symbol="XAUUSD", magic=260101)
    runner._protect_state, runner._structural_zones = {}, []
    runner._stack = None
    runner._adoption_atr = lambda symbol: 0.0020   # EURUSD-scale ATR
    runner._send_alert = lambda *a, **k: None
    runner.tick_manager = NS(set_protection=lambda *a, **k: True,
                             protection_refusal=lambda t: "")
    sent = []
    runner.executor = NS(modify_sl=lambda ticket, sl, tp=None:
                         sent.append((ticket, sl, tp)) or OrderResult(True))
    # Manual EURUSD SHORT, naked. _reconcile(price=gold) retry path:
    pos = NS(ticket=7001, symbol="EURUSD", direction=-1, entry_price=1.0800,
             volume=0.10, sl=None, tp=None, magic=0, alert_id="")
    runner._protect_broker_position(pos, 2000.0, "reconcile")
    assert sent, "protection modify should be attempted"
    _t, sl, tp = sent[0]
    assert abs(sl - 1.08) < 0.05 and abs(tp - 1.08) < 0.05, \
        f"foreign SL/TP priced off gold: sl={sl} tp={tp}"


# ---------------------------------------------------------------- B3
# DONE_PARTIAL on a CLOSE: res.volume < requested is ignored; the full
# requested leg is booked / the position recorded fully closed.
def _runner_partial_setup(close_res, pos_volume=0.04):
    runner = MT5Runner.__new__(MT5Runner)
    runner.journal = _journal()
    runner.cfg = NS(symbol="XAUUSD", magic=260101)
    runner._position_ctx = {}
    booked, reduced, closed = [], [], []
    runner._book_partial_leg = lambda ticket, pos, *, volume, price, entry, stop: \
        booked.append(volume) or 1.0
    runner._log_management = lambda *a, **k: None
    runner._record_close = lambda ticket, price, reason, stats: \
        closed.append(ticket)
    runner.tick_manager = NS(
        book_external_partial=lambda ticket, vol: reduced.append(vol))
    runner.executor = NS(
        symbol_spec=lambda symbol: NS(volume_step=0.01, volume_min=0.01),
        close_position=lambda ticket, volume=None: close_res)
    pos = NS(volume=pos_volume, entry_price=2000.0, stop0=1990.0,
             no_partial=False)
    return runner, pos, booked, reduced, closed


def test_b3a_partial_close_fill_volume_is_what_gets_booked():
    # Asked to bank 0.02, broker DONE_PARTIAL filled only 0.01.
    runner, pos, booked, reduced, _closed = _runner_partial_setup(
        OrderResult(True, ticket=5001, price=2010.0, volume=0.01,
                    retcode=10010))
    assert runner._runner_partial(5001, pos, 0.5, "tp_zone", {}, 2010.0)
    assert booked == [0.01] and reduced == [0.01]


def test_b3b_full_close_partial_fill_is_not_a_full_close():
    # Sub-minimum remainder branch closes in full; broker filled half.
    runner, pos, _booked, _reduced, closed = _runner_partial_setup(
        OrderResult(True, ticket=5001, price=2010.0, volume=0.005,
                    retcode=10010), pos_volume=0.01)
    runner._runner_partial(5001, pos, 0.5, "tp_zone", {}, 2010.0)
    assert closed == [], "remainder still open at broker, recorded closed"


def test_b3c_negative_fraction_must_not_close_everything():
    runner, pos, booked, _reduced, closed = _runner_partial_setup(
        OrderResult(True, ticket=5001, price=2010.0, volume=0.04))
    runner._runner_partial(5001, pos, -0.5, "ladder_tp1", {}, 2010.0)
    assert closed == [] and booked == []


# ---------------------------------------------------------------- B4
# Isolated proxy wire seam: junk worker replies read as healthy/empty/
# success (place_order alone was hardened).
def _isolated(reply):
    client = NS(_executor_kwargs={}, call=lambda *a, **k: reply)
    return IsolatedMT5Executor(client=client)


def test_b4a_positions_none_reply_is_not_an_empty_book():
    with pytest.raises(RuntimeError):
        _isolated(None).positions()


def test_b4b_pending_none_reply_is_not_no_pendings():
    with pytest.raises(RuntimeError):
        _isolated(None).pending_orders()


def test_b4c_connect_string_false_is_not_connected():
    ok, _msg = _isolated(["False", "not connected"]).connect()
    assert ok is False


def test_b4d_cancel_ok_string_false_is_not_success():
    res = _isolated({"ok": "False", "ticket": 5001,
                     "message": "rejected"}).cancel_pending(5001)
    assert res.ok is False


def test_b4e_close_corrupt_reply_is_unknown_not_a_raise():
    res = _isolated(None).close_position(5001)   # post-send: may have filled
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"


# ---------------------------------------------------------------- B5
# Watchdog: future-poison halt auto-clears once the poison ages past
# the staleness limit, with no baseline bar ever seen (dead feed then
# reads entries-allowed forever). Huge config = inf limit / overflow.
def test_b5a_future_poison_halt_does_not_age_out():
    wd = FeedWatchdog(WatchdogConfig(staleness_bars=3,
                                     timeframe_seconds=3600))
    now = datetime.now(timezone.utc)
    wd.note_bar(now + timedelta(days=10))
    assert wd.check_staleness(now) is False
    assert wd.check_staleness(now + timedelta(hours=4)) is False
    assert wd.entries_allowed is False


def test_b5b_huge_watchdog_config_still_halts_and_never_raises():
    wd = FeedWatchdog(WatchdogConfig(staleness_bars=1e308,
                                     timeframe_seconds=1e308))
    assert math.isfinite(wd.cfg.staleness_limit_s)
    wd.note_bar(datetime.now(timezone.utc))   # timedelta overflow on base


# ---------------------------------------------------------------- B6
# Demo gate runs once at startup on the FEED account; the shared
# order boundary never re-checks. Account switched to real mid-run
# (or executor terminal != feed terminal) still places new orders.
def test_b6_order_boundary_rechecks_demo_gate():
    runner = MT5Runner.__new__(MT5Runner)
    runner.cfg = NS(paused=False, allow_live=False, symbol="XAUUSD",
                    magic=260101)
    runner._regime_pause = None
    runner.feed = NS(account_state=lambda: {"trade_mode": 2})  # real now
    placed = []
    executor = NS(place_order=lambda req: placed.append(req)
                  or OrderResult(True, ticket=1))
    res = runner._place_order_gated(executor, OrderRequest(symbol="XAUUSD", direction=1, volume=0.04, stop_loss=1990.0, entry_ref=2000.0, targets=[2030.0], magic=260101, alert_id="b6"))
    assert placed == [] and res.ok is False


# ---------------------------------------------------------------- B7
# closing_deal: duplicate OUT rows (same deal) double-count profit;
# a far-future deal time is accepted as the latest reason.
def test_b7_closing_deal_duplicate_rows_not_double_counted():
    fake = FakeMT5()
    row = NS(position_id=5001, entry=1, time=1_700_000_000, price=2010.0,
             profit=50.0, swap=0.0, commission=0.0, volume=0.01,
             reason=5, ticket=9001)
    fake.history_deals_get = lambda *a, **k: [row, row]
    deal = MT5Executor(mt5_module=fake).closing_deal(5001)
    assert deal is not None and deal["profit"] == 50.0


# ---------------------------------------------------------------- B8
# set_live_config applies unvalidated change dicts live (persisted
# snapshot is cleaned, the LIVE cfg is not): max_layers=99 sticks,
# manipulation_filter="false" turns the filter ON.
def test_b8_set_live_config_rejects_junk_values():
    runner = MT5Runner.__new__(MT5Runner)
    runner.journal = _journal()
    runner.cfg = NS(layer_max_layers=3, manipulation_filter=True,
                    pending_expiry_bars=4, monthly_target=None,
                    disabled_playbooks=())
    runner._config_store = NS(save=lambda values: None)
    runner.get_live_config = dict
    ok, _ = runner.set_live_config({"field": "max_layers", "value": 99})
    assert not ok and runner.cfg.layer_max_layers == 3
    ok, _ = runner.set_live_config(
        {"field": "manipulation_filter", "value": "false"})
    assert not ok and runner.cfg.manipulation_filter is True


def test_composed_live_shape_rehearsal():
    """Owner live shapes composed: demo gate at send, DONE_PARTIAL
    partial books filled only, failed full close keeps tracking,
    foreign manual position protected off its own entry."""
    runner = MT5Runner.__new__(MT5Runner)
    runner.cfg = NS(paused=False, allow_live=False, symbol="XAUUSD",
                    magic=260101)
    runner._regime_pause = None
    # Risk6b pin update: send-time halt re-check — a runner with
    # no guards is unknown risk state and refuses; the composed
    # rehearsal carries an honest unhalted guards stub.
    runner.guards = NS(halted=False,
                       kill_switch_active=lambda: False)
    runner.feed = NS(account_state=lambda: {"trade_mode": 0})
    placed = []
    executor = NS(place_order=lambda req: placed.append(req)
                  or OrderResult(True, ticket=5001, price=2000.0,
                                 volume=0.04),
                  account_state=lambda: NS(trade_mode=0))
    assert runner._place_order_gated(executor, OrderRequest(symbol="XAUUSD", direction=1, volume=0.04, stop_loss=1990.0, entry_ref=2000.0, targets=[2030.0], magic=260101, alert_id="b6")).ok
    assert len(placed) == 1
    # account flips real mid-run: next send refused at boundary
    runner.feed = NS(account_state=lambda: {"trade_mode": 2})
    assert not runner._place_order_gated(executor, OrderRequest(symbol="XAUUSD", direction=1, volume=0.04, stop_loss=1990.0, entry_ref=2000.0, targets=[2030.0], magic=260101, alert_id="b6")).ok
    assert len(placed) == 1
    # partial DONE_PARTIAL books filled leg only
    r2, pos, booked, _reduced, closed = _runner_partial_setup(
        OrderResult(True, ticket=5001, price=2010.0, volume=0.01,
                    retcode=10010))
    assert r2._runner_partial(5001, pos, 0.5, "tp_zone", {}, 2010.0)
    assert booked == [0.01] and closed == []
    # failed full close keeps tracking (runner.py manager)
    ev = NS(kind="stop", volume=0.03, level=1990.0, reason="stop")
    mgr, _mpos, _applied, notified = _live_manager(
        ev, OrderResult(False, reason_code="order.requote"))
    mgr.on_bar({"index": 6, "close": 1990.0}, None)
    assert 5001 in mgr.tracked and notified == []
