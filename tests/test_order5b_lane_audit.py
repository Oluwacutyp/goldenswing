"""Order5 slice B audit: adoption degenerate fail-open.

Pending adoption tracked junk rows (ticket 0/bool/huge, foreign
symbol, kind=market, bool price/volume, NaN/wrong-side SL); one
junk position row killed adoption of every later position;
profit-locked foreign SL was widened by the entry-anchored ref;
far-corrupt SL/TP legs never triggered protection and were sent
back to the broker; epsilon/huge ATR placed epsilon/corrupt
geometry; a truthy-string modify result booked as protected.
"""
from types import SimpleNamespace as NS

import pytest

from goldenswing.execution.executor import OrderResult, PendingOrder, Position
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig

NAN = float("nan")
INF = float("inf")


class _Exec:
    def __init__(self):
        self._positions = []
        self._pendings = []
        self.modifies = []

    def positions(self, symbol=None):
        return list(self._positions)

    def pending_orders(self, symbol=None):
        return list(self._pendings)

    def modify_sl(self, ticket, sl, tp=None):
        self.modifies.append((ticket, sl, tp))
        return OrderResult(True, ticket=ticket, message="ok")


def _runner(tmp_path):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "j.jsonl",
        risk_state_path=tmp_path / "r.json",
        kill_switch_path=tmp_path / "KILL",
        news_pause_enabled=False)
    feed = NS(account_state=lambda: {"equity": 1000.0,
                                     "balance": 1000.0,
                                     "free_margin": 1000.0})
    r = MT5Runner(cfg, feed=feed, executor=_Exec())
    r._last_tick = {"mid": 100.0, "bid": 99.9, "ask": 100.1,
                    "spread": 0.2}
    r.notes, r.alerts = [], []
    r.journal.log_note = r.notes.append
    r._send_alert = lambda msg, **k: r.alerts.append(msg)
    r._adoption_atr = lambda symbol: 2.0
    return r


def _pos(**kw):
    base = {"ticket": 7, "symbol": "XAUUSD", "direction": 1,
            "entry_price": 100.0, "sl": None, "tp": None, "magic": 0,
            "volume": 0.01, "alert_id": ""}
    base.update(kw)
    return NS(**base)


def _pending(r, **kw):
    base = {"ticket": 55, "symbol": r.cfg.symbol, "kind": "limit",
            "direction": 1, "price": 100.0, "volume": 0.01,
            "sl": 95.0, "tp": 110.0, "magic": r.cfg.magic,
            "alert_id": ""}
    base.update(kw)
    return PendingOrder(**base)


# (1) pending adoption strict row validation ------------------------
@pytest.mark.parametrize("kw", [
    {"ticket": 0}, {"ticket": -5}, {"ticket": True},
    {"ticket": 2 ** 63}, {"ticket": "55"}, {"ticket": 55.5},
    {"direction": True}, {"direction": 1.0}, {"direction": 0},
    {"price": True}, {"price": "100"}, {"price": 1e308},
    {"price": 1e-9}, {"price": NAN}, {"price": INF},
    {"volume": True}, {"volume": "0.01"}, {"volume": 1e6},
    {"volume": 1e-9}, {"volume": NAN},
    {"symbol": "EURUSD"}, {"symbol": None}, {"kind": "market"},
    {"kind": None}, {"sl": NAN}, {"sl": -50.0}, {"sl": "95"},
    {"sl": 200.0}, {"sl": 99.999999}, {"sl": 10.0},
    {"tp": NAN}, {"tp": 50.0}, {"tp": 10000.0}, {"tp": "110"},
])
def test_pending_junk_row_refused(tmp_path, kw):
    r = _runner(tmp_path)
    r.executor._pendings = [_pending(r, **kw)]
    r._adopt_existing_pending(r.executor)
    assert r._pending_orders == {}
    assert any("REFUSED" in n for n in r.notes)


@pytest.mark.parametrize("magic", [True, "260101", 0, None])
def test_pending_foreign_or_junk_magic_not_adopted(tmp_path, magic):
    r = _runner(tmp_path)
    r.executor._pendings = [_pending(r, magic=magic)]
    r._adopt_existing_pending(r.executor)
    assert r._pending_orders == {}


def test_pending_good_row_adopted_and_zero_legs_normalised(tmp_path):
    r = _runner(tmp_path)
    r.executor._pendings = [_pending(r, sl=0.0, tp=0.0)]
    r._adopt_existing_pending(r.executor)
    (state,) = r._pending_orders.values()
    assert state.ticket == 55 and state.sl == 100.0  # invalidation
    assert state.tp is None


def test_pending_live_none_and_junk_row_do_not_block(tmp_path):
    r = _runner(tmp_path)
    r.executor.pending_orders = lambda symbol=None: None
    r._adopt_existing_pending(r.executor)  # no crash
    r2 = _runner(tmp_path / "b")
    r2.executor._pendings = [NS(ticket=1), _pending(r2)]
    r2._adopt_existing_pending(r2.executor)
    assert list(r2._pending_orders) == [55]


# (2) position adoption isolation / identity junk -------------------
def test_junk_position_row_does_not_block_adoption(tmp_path):
    r = _runner(tmp_path)
    good = Position(ticket=9, symbol=r.cfg.symbol, direction=1,
                    volume=0.01, entry_price=100.0, sl=95.0,
                    tp=110.0, magic=0, alert_id="")
    r.executor._positions = [NS(ticket=8), good]
    r._adopt_existing(r.executor)
    assert r.tick_manager.position(9) is not None


def test_positions_live_none_no_crash(tmp_path):
    r = _runner(tmp_path)
    r.executor.positions = lambda symbol=None: None
    r._adopt_existing(r.executor)
    assert any("failed" in n for n in r.notes)


@pytest.mark.parametrize("aid", [123, ["x"], b"GS_x", None])
def test_junk_alert_id_adopted_as_manual(tmp_path, aid):
    r = _runner(tmp_path)
    pos = Position(ticket=9, symbol=r.cfg.symbol, direction=1,
                   volume=0.01, entry_price=100.0, sl=95.0,
                   tp=110.0, magic=0, alert_id=aid)
    assert r._adopt_broker_position(pos, "test") is True
    assert r.tick_manager.position(9) is not None


def test_foreign_unhashable_ticket_no_crash(tmp_path):
    r = _runner(tmp_path)
    pos = _pos(ticket=["x"], symbol="EURUSD", sl=95.0, tp=110.0)
    assert r._adopt_broker_position(pos, "test") is False
    assert r.executor.modifies == []


# (3) protection: corrupt legs, ATR envelope, result truth ----------
def test_far_corrupt_legs_need_and_get_protection(tmp_path):
    r = _runner(tmp_path)
    pos = _pos(sl=1.0, tp=10000.0)  # >50% adverse / favourable
    assert r._position_needs_protection(pos) is True
    assert r._protect_broker_position(pos, 100.0, "test") is True
    _t, sl, tp = r.executor.modifies[0]
    assert 50.0 < sl < 100.0 < tp < 150.0


def test_wrong_side_sl_needs_protection_when_tp_valid(tmp_path):
    # SL beyond entry with a valid TP: protect() already replaces
    # a wrong-side-of-price SL, but the gate never called it.
    r = _runner(tmp_path)
    pos = _pos(sl=110.0, tp=120.0)
    assert r._position_needs_protection(pos, price=100.0) is True
    # Profit-locked (price beyond the stop): no protection needed.
    assert r._position_needs_protection(pos, price=115.0) is False


@pytest.mark.parametrize("atr", [1e-9, 0.0001, 60.0, 1e6])
def test_degenerate_atr_never_places_geometry(tmp_path, atr):
    r = _runner(tmp_path)
    r._adoption_atr = lambda symbol: atr
    assert r._protect_broker_position(_pos(), 100.0, "test") is False
    assert r.executor.modifies == []
    assert any("UNPROTECTED" in a for a in r.alerts)


@pytest.mark.parametrize("ok", ["false", 1, "true"])
def test_modify_result_ok_must_be_real_true(tmp_path, ok):
    r = _runner(tmp_path)
    r.executor.modify_sl = lambda t, sl, tp=None: NS(
        ok=ok, message="rejected")
    assert r._protect_broker_position(_pos(), 100.0, "test") is False
    assert any("UNPROTECTED" in a for a in r.alerts)


@pytest.mark.parametrize("kw", [
    {"ticket": 2 ** 63}, {"symbol": None}, {"symbol": ""},
    {"volume": 0.0}, {"volume": NAN}, {"volume": 1e6},
    {"volume": True}, {"direction": 1.0},
])
def test_protect_degenerate_row_refused(tmp_path, kw):
    r = _runner(tmp_path)
    assert r._protect_broker_position(
        _pos(**kw), 100.0, "test") is False
    assert r.executor.modifies == []


def test_foreign_profit_lock_sl_never_widened(tmp_path):
    # Foreign ref anchors on entry; a profit-locked SL beyond
    # entry read as wrong-side-of-entry and was replaced wider.
    r = _runner(tmp_path)
    pos = _pos(symbol="EURUSD", entry_price=100.0, sl=105.0, tp=None)
    assert r._protect_broker_position(pos, 2000.0, "test") is True
    _t, sl, tp = r.executor.modifies[0]
    assert sl == 105.0 and tp > 100.0


def test_foreign_structure_not_priced_off_gold(tmp_path):
    r = _runner(tmp_path)
    r._structural_zones = [NS(side="support", status="active",
                              distal=99.0)]
    dist, _src = r._adoption_stop_distance(
        100.0, 1, 2.0, symbol="EURUSD")
    assert dist == pytest.approx(3.0)  # 1.5xATR floor only
    dist_gold, _ = r._adoption_stop_distance(
        100.0, 1, 2.0, symbol=r.cfg.symbol)
    assert dist_gold == pytest.approx(3.0)  # floor still binds
