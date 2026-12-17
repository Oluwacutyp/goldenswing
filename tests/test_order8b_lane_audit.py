"""Order8 slice B audit: adoption/protection composed defects
beyond order7b — canonical identity in reconcile (a dressed /
respelled row false-closed and re-adopted every pass), ticket
reuse widening the tracked stop through the protect seam,
junk-first duplicates and aliased/dying broker lists in the
live map, conflicting duplicates modifying on a guessed row,
hedged/pending alert identity blocking adoption forever,
protect-slot clock/staleness silencing a re-entry, stops-level
and price-grid geometry the broker rejects forever, and an
owner stop already breached by price being widened silently.
Owner shape pinned: manual SHORT ~3700, adverse 3718 first,
then 3687.48; SL survives 3718 (1.5xATR), TP >= 1.50R."""
import math
import time
from decimal import Decimal
from types import SimpleNamespace as NS

import numpy as np
import pytest

from goldenswing.execution.executor import OrderResult, PendingOrder
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig


class _Exec:
    """Strict fake: stops level + price grid enforced broker-real."""

    def __init__(self, stops_points=0, point=0.01):
        self._positions = []
        self._pendings = []
        self.modifies = []
        self.stops_points = stops_points
        self.point = point
        self.ref = 100.0

    def positions(self, symbol=None):
        return list(self._positions)

    def pending_orders(self, symbol=None):
        return list(self._pendings)

    def sl_constraints(self, symbol):
        return {"stops_level_points": self.stops_points,
                "freeze_level_points": 0, "point": self.point}

    def modify_sl(self, ticket, sl, tp=None):
        self.modifies.append((ticket, sl, tp))
        margin = self.stops_points * self.point
        for leg in (sl, tp):
            if leg is None:
                continue
            if abs(leg / self.point - round(leg / self.point)) > 1e-6:
                return OrderResult(False, ticket=ticket,
                                   message="invalid price grid",
                                   retcode=10016)
            if margin and abs(leg - self.ref) < margin - 1e-9:
                return OrderResult(False, ticket=ticket,
                                   message="invalid stops",
                                   retcode=10016)
        for pos in self._positions:
            if getattr(pos, "ticket", None) == ticket:
                pos.sl, pos.tp = sl, tp
        return OrderResult(True, ticket=ticket, message="ok",
                           retcode=10009)


def _runner(tmp_path, executor=None):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "j.jsonl",
        risk_state_path=tmp_path / "r.json",
        kill_switch_path=tmp_path / "KILL",
        news_pause_enabled=False)
    feed = NS(account_state=lambda: {"equity": 1000.0,
                                     "balance": 1000.0,
                                     "free_margin": 1000.0})
    r = MT5Runner(cfg, feed=feed, executor=executor or _Exec())
    r._last_tick = {"mid": 100.0, "bid": 99.9, "ask": 100.1,
                    "spread": 0.2}
    r.notes, r.alerts = [], []
    r.journal.log_note = r.notes.append
    r._send_alert = lambda msg, **k: r.alerts.append(msg)
    r._adoption_atr = lambda symbol: 2.0
    return r


def _pos(**kw):
    base = {"ticket": 7, "symbol": "XAUUSD", "direction": 1,
            "entry_price": 100.0, "sl": 95.0, "tp": 110.0,
            "magic": 0, "volume": 0.01, "alert_id": ""}
    base.update(kw)
    return NS(**base)


# (1) canonical reconcile identity ---------------------------------
@pytest.mark.parametrize("kw", [
    {"direction": np.int64(1)},
    {"direction": Decimal(1)},
    {"symbol": "xauusd"},
    {"symbol": " XauUsd "},
])
def test_dressed_respelled_row_no_false_close_churn(tmp_path, kw):
    r = _runner(tmp_path)
    r.executor._positions = [_pos(**kw)]
    r._reconcile(100.0, {})
    assert r.tick_manager.position(7) is not None
    r.notes.clear()
    r._reconcile(100.0, {})
    r._reconcile(100.0, {})
    assert r.tick_manager.position(7) is not None
    assert not any("identity mismatch" in n for n in r.notes)
    assert not any("broker_closed" in n for n in r.notes)


def test_ticket_reuse_entry_never_widens_tracked_stop(tmp_path):
    r = _runner(tmp_path)
    r.executor._positions = [_pos()]
    r._reconcile(100.0, {})
    assert r.tick_manager.effective_stop(7) == 95.0
    # Same ticket/symbol/direction, different entry, naked:
    # computed SL off the new entry (87) widens tracked 95.
    r.executor._positions = [_pos(entry_price=90.0, sl=None,
                                  tp=None, volume=0.05,
                                  alert_id="other")]
    r.notes.clear()
    r._reconcile(100.0, {})
    assert r.executor.modifies == []
    assert any("widen" in n or "identity" in n for n in r.notes)
    assert r.alerts


# (2) live-map snapshot: junk-first, aliasing, dying stream ------
def test_junk_first_duplicate_reconcile_adopts_valid(tmp_path):
    r = _runner(tmp_path)
    r.executor._positions = [_pos(direction=2), _pos(sl=None,
                                                     tp=None)]
    r._reconcile(100.0, {})
    assert r.tick_manager.position(7) is not None
    assert len(r.executor.modifies) == 1


def test_aliased_live_list_mutation_skips_nothing(tmp_path):
    r = _runner(tmp_path)
    rows = [_pos(), _pos(direction=-1, entry_price=200.0,
                         sl=None, tp=None), _pos(ticket=8)]
    r.executor.positions = lambda symbol=None: rows
    r._send_alert = lambda msg, **k: (rows.clear(),
                                      r.alerts.append(msg))
    live = r._live_positions_map()
    assert sorted(live) == [7, 8]


def test_dying_position_stream_no_false_close(tmp_path):
    r = _runner(tmp_path)
    r.executor._positions = [_pos()]
    r._reconcile(100.0, {})

    def gen():
        yield _pos(ticket=8)
        raise RuntimeError("stream died")

    r.executor.positions = lambda symbol=None: gen()
    r._reconcile(100.0, {})
    assert r.tick_manager.position(7) is not None
    assert any("positions failed" in n for n in r.notes)


def test_conflicting_duplicate_never_modifies_guessed_row(tmp_path):
    r = _runner(tmp_path)
    # First row naked, second carries owner SL 99: modifying on
    # the first row's word widens the owner stop to 97.
    r.executor._positions = [_pos(sl=None, tp=None),
                             _pos(sl=99.0, tp=110.0)]
    r._reconcile(100.0, {})
    assert r.executor.modifies == []
    assert any("conflict" in a.lower() for a in r.alerts)
    # Startup path: pre-scan stops the first row modifying
    # before the conflict row behind it is seen.
    r2 = _runner(tmp_path / "b")
    r2.executor._positions = [_pos(sl=None, tp=None),
                              _pos(sl=99.0, tp=110.0)]
    r2._adopt_existing(r2.executor)
    assert r2.executor.modifies == []


# (3) hedged / pending alert identity ------------------------------
def test_hedged_opposite_same_alert_adopted(tmp_path):
    r = _runner(tmp_path)
    r.executor._positions = [_pos(alert_id="A1")]
    r._reconcile(100.0, {})
    r.executor._positions = [
        _pos(alert_id="A1"),
        _pos(ticket=8, direction=-1, sl=None, tp=None,
             alert_id="A1")]
    r._reconcile(100.0, {})
    assert sorted(r.tick_manager.tickets()) == [7, 8]
    assert any(t == 8 for t, _s, _p in r.executor.modifies)


def test_same_direction_remainder_still_not_adopted(tmp_path):
    r = _runner(tmp_path)
    r.executor._positions = [_pos(alert_id="A1")]
    r._reconcile(100.0, {})
    r.executor._positions = [_pos(alert_id="A1"),
                             _pos(ticket=8, alert_id="A1")]
    r._reconcile(100.0, {})
    assert r.tick_manager.tickets() == [7]


@pytest.mark.parametrize("kw", [
    {"direction": -1, "sl": None, "tp": None},   # opposite hedge
    {"magic": 0},                                 # manual, not fill
])
def test_pending_alert_never_blocks_non_fill(tmp_path, kw):
    r = _runner(tmp_path)
    r._pending_orders = {55: NS(alert_id="A1", kind="limit",
                                level=100.0, sl=95.0, tp=110.0,
                                direction=1, volume=0.01)}
    r.executor._pendings = [PendingOrder(
        ticket=55, symbol=r.cfg.symbol, kind="limit", direction=1,
        price=100.0, volume=0.01, sl=95.0, tp=110.0,
        magic=r.cfg.magic, alert_id="A1")]
    r.executor._positions = [_pos(alert_id="A1", **kw)]
    r._reconcile(100.0, {})
    assert r.tick_manager.position(7) is not None
    assert 55 in r._pending_orders  # resting pending kept


# (4) protect-slot clock + staleness -------------------------------
def test_huge_next_ts_slot_never_silences_forever(tmp_path):
    r = _runner(tmp_path)
    r._protect_state = {(7, "XAUUSD", 1, 100.0): {
        "attempts": 1, "next_ts": 1e15, "alerted": True}}
    # Capped to the max backoff horizon, not eternity: after
    # that horizon the naked position is attempted + alerted.
    assert r._protect_broker_position(
        _pos(sl=None, tp=None), 100.0, "t") is False
    slot = next(iter(r._protect_state.values()))
    assert slot["next_ts"] <= time.monotonic() + 900.0 + 1.0


def test_stale_slot_pruned_on_vanish_reentry_protected(tmp_path):
    r = _runner(tmp_path)
    r.executor.modify_sl = lambda t, sl, tp=None: OrderResult(
        False, ticket=t, message="rej", retcode=10016)
    r.executor._positions = [_pos(sl=None, tp=None)]
    r._reconcile(100.0, {})
    assert r._protect_state
    r.executor._positions = []
    r._reconcile(100.0, {})
    assert not r._protect_state
    # Identical re-entry on the recycled ticket: fresh attempt.
    sent = []

    def ok(t, sl, tp=None):
        sent.append((t, sl, tp))
        return OrderResult(True, ticket=t, message="ok",
                           retcode=10009)

    r.executor.modify_sl = ok
    r.executor._positions = [_pos(sl=None, tp=None)]
    r._reconcile(100.0, {})
    assert sent and sent[0][1] == 97.0


# (5) stops-level + grid geometry ----------------------------------
def test_stops_level_geometry_placeable_tp_1p5r(tmp_path):
    ex = _Exec(stops_points=100)  # 1.00 margin
    r = _runner(tmp_path, ex)
    r._adoption_atr = lambda symbol: 0.02
    assert r._protect_broker_position(
        _pos(sl=None, tp=None), 100.0, "t") is True
    _t, sl, tp = ex.modifies[0]
    assert 100.0 - sl >= 1.0 and tp - 100.0 >= 1.0
    assert tp - 100.0 >= 1.5 * (100.0 - sl) - 1e-9


def test_dressed_constraints_read(tmp_path):
    ex = _Exec(stops_points=100)
    ex.sl_constraints = lambda s: {
        "stops_level_points": np.int64(100),
        "freeze_level_points": Decimal(0),
        "point": Decimal("0.01")}
    r = _runner(tmp_path, ex)
    assert r._sl_margin(99.9, 100.1) == pytest.approx(1.0)
    r._adoption_atr = lambda symbol: 0.02
    assert r._protect_broker_position(
        _pos(sl=None, tp=None), 100.0, "t") is True
    assert 100.0 - ex.modifies[0][1] >= 1.0


@pytest.mark.parametrize("direction", [1, -1])
def test_grid_rounded_away_owner_leg_exact(tmp_path, direction):
    r = _runner(tmp_path)
    r._adoption_atr = lambda symbol: 2.003
    assert r._protect_broker_position(
        _pos(direction=direction, sl=None, tp=None),
        100.0, "t") is True
    _t, sl, tp = r.executor.modifies[0]
    for leg in (sl, tp):
        assert abs(leg / 0.01 - round(leg / 0.01)) < 1e-6
    assert abs(tp - 100.0) >= 1.5 * abs(100.0 - sl) - 1e-9
    # Owner leg is never rounded/moved, only the missing TP fills.
    r2 = _runner(tmp_path / "b")
    r2._adoption_atr = lambda symbol: 2.003
    owner_sl = 99.0 if direction > 0 else 101.0
    assert r2._protect_broker_position(
        _pos(direction=direction, sl=owner_sl, tp=None),
        100.0, "t") is True
    assert r2.executor.modifies[0][1] == owner_sl


# (6) owner stop breached by price ---------------------------------
def test_owner_sl_breached_never_widened_silently(tmp_path):
    r = _runner(tmp_path)
    # Long entry 100, owner SL 95, price already 90: placing a
    # computed 87 stop resurrects/widens the owner's risk.
    assert r._protect_broker_position(
        _pos(sl=95.0, tp=None), 90.0, "t") is False
    assert r.executor.modifies == []
    assert any("UNPROTECTED" in a or "breach" in a.lower()
               for a in r.alerts)


def test_atr_retry_after_alert_still_journaled(tmp_path):
    r = _runner(tmp_path)
    r._adoption_atr = lambda symbol: 0.0
    assert r._protect_broker_position(
        _pos(sl=None, tp=None), 100.0, "t") is False
    key = next(iter(r._protect_state))
    r._protect_state[key]["next_ts"] = 0.0
    r.notes.clear()
    assert r._protect_broker_position(
        _pos(sl=None, tp=None), 100.0, "t") is False
    assert r.notes  # retry abstention is never silent


# (7) composed owner rehearsal, strict fake ------------------------
def test_composed_order8b_owner_short_rehearsal(tmp_path):
    ex = _Exec(stops_points=20)  # 0.20 stops level, 0.01 grid
    ex.ref = 3718.0
    r = _runner(tmp_path, ex)
    r._last_tick = {"mid": 3718.0, "bid": 3717.9, "ask": 3718.1,
                    "spread": 0.2}
    r._adoption_atr = lambda symbol: 10.0
    manual = _pos(direction=-1, entry_price=3700.0, sl=None,
                  tp=None, alert_id="A1")
    hedge = _pos(ticket=8, direction=1, entry_price=3718.0,
                 sl=None, tp=None, alert_id="A1")
    ex._positions = [manual, hedge]
    r._reconcile(3718.0, {})
    assert sorted(r.tick_manager.tickets()) == [7, 8]
    short = [m for m in ex.modifies if m[0] == 7]
    assert len(short) == 1
    _t, sl, tp = short[0]
    assert sl > 3718.0  # survives the adverse excursion
    assert sl == pytest.approx(3733.0)
    assert 3700.0 - tp >= 1.5 * (sl - 3700.0) - 1e-9
    assert math.isfinite(sl) and math.isfinite(tp)
    # Price falls to 3687.48: no churn, no re-modify, no close.
    ex.ref = 3687.48
    r._last_tick = {"mid": 3687.48, "bid": 3687.38,
                    "ask": 3687.58, "spread": 0.2}
    n = len(ex.modifies)
    r._reconcile(3687.48, {})
    assert len(ex.modifies) == n
    assert sorted(r.tick_manager.tickets()) == [7, 8]
