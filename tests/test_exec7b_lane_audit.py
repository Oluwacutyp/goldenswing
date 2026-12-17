"""Exec round7 slice B: mt5_runner management, fresh degenerate shapes.

Lying subclasses (stored vs claimed), respelled identities, TOCTOU
flipping actions, containers dying mid-iteration, reject-retcode
success replies, epsilon/huge layer volumes.  Each test asserts the
SAFE behaviour; failures on base 9497b17 are confirmed defects.
Scratch only: in-memory stub executors, no broker, no real paths.
"""
import math
from types import SimpleNamespace as NS

import pytest

from goldenswing.execution.executor import (
    OrderRequest,
    OrderResult,
    PendingOrder,
    Position,
)
from goldenswing.execution.mt5_runner import (
    MT5Runner,
    MT5RunnerConfig,
    PendingOrderState,
    _selection_price,
)
from goldenswing.execution.risk import gold_spec
from goldenswing.execution.tick_manager import TickAction

NAN = float("nan")
CYR_A = "\u0430"          # Cyrillic small a
CYR_CAP_A = "\u0410"      # Cyrillic capital A
ZW = "\u200b"


class EvilFloat(float):
    """Stored value differs from what float()/eq claim."""
    def __new__(cls, stored, claimed):
        obj = float.__new__(cls, stored)
        obj._claimed = claimed
        return obj
    def __float__(self):
        return float(self._claimed)
    def __eq__(self, other):
        return self._claimed == other
    __hash__ = float.__hash__


class EvilInt(int):
    """Stored int, but eq/hash/comparisons claim another identity."""
    def __new__(cls, stored, claimed):
        obj = int.__new__(cls, stored)
        obj._claimed = claimed
        return obj
    def __eq__(self, other):
        return self._claimed == other
    def __hash__(self):
        return hash(self._claimed)
    def __lt__(self, other):
        return False
    def __le__(self, other):
        return self._claimed <= other if isinstance(
            other, (int, float)) else False
    def __gt__(self, other):
        return self._claimed > other if isinstance(
            other, (int, float)) else False


class EvilStr(str):
    """Stored text differs from strip/upper/eq/startswith claims."""
    def __new__(cls, stored, claimed):
        obj = str.__new__(cls, stored)
        obj._claimed = claimed
        return obj
    def strip(self, *a):
        return self._claimed
    def upper(self):
        return self._claimed.upper()
    def lower(self):
        return self._claimed.lower()
    def __eq__(self, other):
        return self._claimed == other
    def __hash__(self):
        return hash(self._claimed)
    def startswith(self, prefix, *a):
        return self._claimed.startswith(prefix)


class EvilDict(dict):
    def get(self, key, default=None):
        return self._claim.get(key, default)
    def __init__(self, stored, claim):
        super().__init__(stored)
        self._claim = claim


class _Exec:
    def __init__(self):
        self._positions = []
        self._pending = []
        self.modifies = []
        self.closes = []
        self.cancels = []
        self.placed = []
        self.close_res = None
        self.modify_res = None
        self.cancel_res = None
        self.spec = gold_spec()

    def symbol_spec(self, symbol):
        return self.spec

    def positions(self, symbol=None):
        return list(self._positions)

    def pending_orders(self, symbol=None):
        return list(self._pending)

    def modify_sl(self, ticket, sl, tp=None):
        self.modifies.append((ticket, sl, tp))
        if self.modify_res is not None:
            return self.modify_res(ticket, sl, tp)
        return OrderResult(True, ticket=ticket, message="ok",
                           retcode=10009)

    def close_position(self, ticket, volume=None):
        self.closes.append((ticket, volume))
        if self.close_res is not None:
            return self.close_res(ticket, volume)
        return OrderResult(True, ticket=ticket, price=2010.0,
                           volume=volume or 0.0, message="ok",
                           retcode=10009)

    def cancel_pending(self, ticket):
        self.cancels.append(ticket)
        if self.cancel_res is not None:
            return self.cancel_res(ticket)
        return OrderResult(True, ticket=ticket, message="removed",
                           retcode=10009)

    def place_order(self, request):
        self.placed.append(request)
        return OrderResult(True, ticket=555, price=2000.0,
                           volume=request.volume, retcode=10009)


def _runner(tmp_path, **cfg_kw):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "j.jsonl",
        risk_state_path=tmp_path / "r.json",
        kill_switch_path=tmp_path / "KILL",
        news_pause_enabled=cfg_kw.pop("news_pause_enabled", False),
        **cfg_kw)
    feed = NS(account_state=lambda: {"equity": 10000.0,
                                     "balance": 10000.0,
                                     "trade_mode": 0},
              order_margin=lambda **k: 1.0)
    runner = MT5Runner(cfg, feed=feed, executor=_Exec())
    runner._last_tick = {"mid": 2000.0, "bid": 1999.85,
                         "ask": 2000.15, "spread": 0.30}
    runner.notes = []
    runner.journal.log_note = runner.notes.append
    runner.closed_records = []
    runner.journal.log_close = (
        lambda **k: runner.closed_records.append(k))
    runner._send_alert = lambda *a, **k: None
    return runner


def _hold(runner, ticket=101, direction=1, entry=2000.0, vol=0.04,
          alert="base-alert", sl=None):
    stop = sl if sl is not None else entry - direction * 10.0
    req = OrderRequest(symbol=runner.cfg.symbol, direction=direction,
                       volume=vol, stop_loss=stop, entry_ref=entry,
                       targets=[entry + direction * 20.0], atr=5.0,
                       bar_index=5, alert_id=alert)
    runner.tick_manager.open(ticket=ticket, request=req,
                             fill_price=entry, entry_bar=6,
                             broker_sl=stop)
    runner.executor._positions.append(Position(
        ticket=ticket, symbol=runner.cfg.symbol, direction=direction,
        volume=vol, entry_price=entry, sl=stop, tp=None,
        magic=runner.cfg.magic, alert_id=alert))
    return runner.tick_manager.position(ticket)


def _pending_state(runner, ticket=201, alert="pend-alert", vol=0.04,
                   **kw):
    state = PendingOrderState(
        ticket=ticket, kind="limit", direction=1, level=1990.0,
        volume=vol, sl=1980.0, tp=2020.0, alert_id=alert,
        playbook="", zone=None, invalidation=1980.0, placed_bar=1,
        expiry_bar=99, **kw)
    runner._pending_orders[ticket] = state
    return state


# ---------------------------------------------------------- A helpers
def test_a1_valid_level_lying_subclass_is_absent():
    assert MT5Runner._valid_level(EvilFloat(1.0, 2000.0)) is None
    assert MT5Runner._valid_level(EvilInt(1, 2000)) is None
    assert MT5Runner._valid_level(2000.0) == 2000.0


def test_a2_norm_symbol_respelling_and_evil_str():
    norm = MT5Runner._norm_symbol
    assert norm("X" + CYR_CAP_A + "UUSD") == "XAUUSD"   # homoglyph
    assert norm("\uff38\uff21\uff35\uff35\uff33\uff24") == "XAUUSD"
    assert norm("XAU" + ZW + "USD") == "XAUUSD"          # zero-width
    assert norm("XAUUSD\u0301") == "XAUUSD"              # combining
    assert norm(" xauusd ") == "XAUUSD"
    assert norm("XAUUSDm") != "XAUUSD"                  # suffix foreign
    # Stored EURUSD claiming XAUUSD via strip/upper is EURUSD.
    assert norm(EvilStr("EURUSD", "XAUUSD")) == "EURUSD"


def test_a3_known_manual_and_protect_slot_exact():
    r = MT5Runner.__new__(MT5Runner)
    r.cfg = NS(magic=260101)
    # Stored engine magic claiming inequality is NOT manual.
    assert r._known_manual(EvilInt(260101, 0)) is False
    assert r._known_manual(0) is True
    slot = MT5Runner._protect_slot(EvilDict(
        {"attempts": 3, "next_ts": 1e18, "alerted": True},
        {"attempts": 0, "next_ts": 0.0, "alerted": False}))
    assert slot == {"attempts": 3, "next_ts": 1e18, "alerted": True}
    slot2 = MT5Runner._protect_slot(
        {"attempts": EvilInt(9, 0),
         "next_ts": EvilFloat(1e18, 0.0), "alerted": 1})
    assert slot2["attempts"] == 0 and slot2["next_ts"] == 0.0
    assert slot2["alerted"] is False


def test_a4_playbook_identity_stored_text():
    evil = EvilStr("junk", "MT5-hot_scalp-2026")
    assert MT5Runner._playbook_from_alert_id(evil) == "?"
    assert MT5Runner._registered_playbook_of(evil) == ""


def test_a5_selection_price_stored_tick_rows():
    tick = EvilDict({"bid": 1999.0, "ask": 2001.0},
                    {"mid": 5000.0, "bid": 4999.0, "ask": 5001.0})
    assert _selection_price(tick) == pytest.approx(2000.0)


def test_a6_result_mismatch_and_widening_strict():
    res = NS(ok=True, ticket=EvilInt(999, 101))
    assert MT5Runner._result_ticket_mismatch(res, 101) is True
    wide = MT5Runner._stop_is_widening
    assert wide(direction=1, entry=2000.0, old_stop=1990.0,
                new_stop=NAN) is True
    assert wide(direction=EvilInt(-1, 1), entry=2000.0,
                old_stop=1990.0, new_stop=1995.0) is True
    assert wide(direction=1, entry=2000.0, old_stop=1990.0,
                new_stop=EvilFloat(1900.0, 1995.0)) is True
    assert wide(direction=1, entry=2000.0, old_stop=1990.0,
                new_stop=1995.0) is False


# ------------------------------------------------- B broker row reads
def test_b1_live_map_evil_ticket_never_keys(tmp_path):
    r = _runner(tmp_path)
    _hold(r)
    r.executor._positions.append(Position(
        ticket=EvilInt(999, 101), symbol=r.cfg.symbol, direction=1,
        volume=0.40, entry_price=2000.0, sl=1900.0,
        magic=r.cfg.magic, alert_id="base-alert"))
    live = r._live_positions_map()
    # Merged exec7a: Position canonicalises the lying ticket to
    # its STORED value 999 at construction — it keys as the
    # honest distinct row 999, never as the claimed 101, and
    # never replaces the real 101 row.
    assert sorted(live) == [101, 999]
    assert live[101].volume == pytest.approx(0.04)
    assert live[999].volume == pytest.approx(0.40)
    # A raw non-Position row still carrying the subclass is
    # refused outright at this seam.
    r.executor._positions.append(NS(
        ticket=EvilInt(998, 101), symbol=r.cfg.symbol,
        direction=1, volume=0.40, entry_price=2000.0,
        sl=1900.0, magic=r.cfg.magic, alert_id="base-alert"))
    live = r._live_positions_map()
    assert sorted(live) == [101, 999]
    assert any("REFUSED" in n for n in r.notes)


def test_b2_positions_stream_dying_keeps_tracking(tmp_path):
    r = _runner(tmp_path)
    _hold(r)
    _hold(r, ticket=102, alert="second")

    class Dying(list):
        def __iter__(self):
            yield r.executor._positions[0]
            raise RuntimeError("stream died")
    r.executor.positions = lambda symbol=None: Dying()
    r._reconcile(2000.0, {})      # partial map must not close 102
    assert r.tick_manager.position(101) is not None
    assert r.tick_manager.position(102) is not None
    assert r.closed_records == []


def test_b3_broker_still_open_unknown_and_evil(tmp_path):
    r = _runner(tmp_path)
    _hold(r)

    class Dying(list):
        def __iter__(self):
            yield NS(ticket=777)
            raise RuntimeError("stream died")
    r.executor.positions = lambda symbol=None: Dying()
    assert r._broker_still_open(101, "stop") is None
    r.executor.positions = lambda symbol=None: [
        NS(ticket=EvilInt(999, 101))]
    assert r._broker_still_open(101, "stop") is False


def test_b4_drift_evil_stop_never_synced(tmp_path):
    r = _runner(tmp_path)
    _hold(r)
    r.executor._positions[0].sl = EvilFloat(1900.0, 1995.0)
    r._reconcile(2000.0, {})
    assert r.tick_manager.effective_stop(101) == pytest.approx(1990.0)
    assert any("drift" in n.lower() for n in r.notes)


# ------------------------------------------- C reject-retcode replies
def _reject_res(ticket, volume=None):
    return OrderResult(True, ticket=ticket, price=2010.0,
                       volume=volume or 0.04, retcode=10016,
                       message="invalid stops")


def test_c1_settle_ok_with_reject_retcode_not_closed(tmp_path):
    r = _runner(tmp_path)
    _hold(r)
    assert r._settle_full_close(101, 2010.0, "stop", {},
                                _reject_res(101)) is False
    assert r.tick_manager.position(101) is not None
    assert r.closed_records == []
    assert any("retcode" in n.lower() or "reject" in n.lower()
               for n in r.notes)


def test_c2_runner_partial_reject_retcode_books_nothing(tmp_path):
    r = _runner(tmp_path)
    pos = _hold(r, vol=0.04)
    r.executor.close_res = _reject_res
    assert r._runner_partial(101, pos, 0.5, "tp_zone", {},
                             2010.0) is False
    assert pos.volume == pytest.approx(0.04)
    assert pos.banked_legs == []


def test_c3_cancel_reject_retcode_keeps_pending(tmp_path):
    r = _runner(tmp_path)
    _pending_state(r)
    r.executor.cancel_res = lambda t: _reject_res(t)
    assert r._cancel_pending(201, "test", {}) is False
    assert 201 in r._pending_orders


def test_c4_guarded_modify_raise_and_reject(tmp_path):
    r = _runner(tmp_path)
    _hold(r)
    r.executor.modify_res = lambda t, sl, tp=None: _reject_res(t)
    assert r._guarded_modify_sl(101, 1995.0).ok is False

    def boom(t, sl, tp=None):
        raise RuntimeError("terminal died")
    r.executor.modify_res = boom
    res = r._guarded_modify_sl(101, 1995.0)   # named, never a crash
    assert res.ok is False
    assert any("raised" in n.lower() or "unknown" in n.lower()
               for n in r.notes)


def test_c5_guarded_modify_evil_ticket_level_no_send(tmp_path):
    r = _runner(tmp_path)
    _hold(r)
    assert r._guarded_modify_sl(EvilInt(999, 101), 1995.0).ok is False
    assert r._guarded_modify_sl(
        101, EvilFloat(1900.0, 1995.0)).ok is False
    assert r.executor.modifies == []


def test_c6_cancel_raise_and_evil_ticket(tmp_path):
    r = _runner(tmp_path)
    _pending_state(r)

    def boom(t):
        raise RuntimeError("terminal died")
    r.executor.cancel_res = boom
    assert r._cancel_pending(201, "test", {}) is False
    assert 201 in r._pending_orders
    r.executor.cancel_res = None
    assert r._cancel_pending(EvilInt(999, 201), "test", {}) is False
    assert r.executor.cancels == [201]        # evil ticket never sent


# ---------------------------------------------------- D manage tick
def test_d1_one_ticket_raising_others_still_managed(tmp_path):
    r = _runner(tmp_path)
    _hold(r, ticket=101)
    _hold(r, ticket=102, alert="second")

    def on_tick(ticket, price):
        if ticket == 101:
            raise RuntimeError("tick state corrupt")
        return [TickAction("stop_hit", volume=0.04, reason="stop")]
    r.tick_manager.on_tick = on_tick
    r._manage_tick(1990.0, {"tick_actions": 0})
    assert r.tick_manager.position(101) is not None
    assert r.tick_manager.position(102) is None   # stop still executed
    assert any("101" in n and "REFUSED" in n for n in r.notes)


def test_d2_action_stream_dying_isolated(tmp_path):
    r = _runner(tmp_path)
    _hold(r, ticket=101)
    _hold(r, ticket=102, alert="second")

    def dying():
        yield TickAction("modify_sl", level=1995.0, reason="trail")
        raise RuntimeError("action stream died")

    def on_tick(ticket, price):
        if ticket == 101:
            return dying()
        return [TickAction("stop_hit", volume=0.04, reason="stop")]
    r.tick_manager.on_tick = on_tick
    r._manage_tick(2010.0, {})       # missing counter must not crash
    assert r.executor.modifies and r.executor.modifies[0][1] == 1995.0
    assert r.tick_manager.position(102) is None


@pytest.mark.parametrize("price", [NAN, float("inf"), 1e308, 5e-324,
                                   EvilFloat(1.0, 2010.0), "2010"])
def test_d3_junk_tick_price_no_sends(tmp_path, price):
    r = _runner(tmp_path)
    _hold(r)
    r.tick_manager.on_tick = lambda t, p: [
        TickAction("partial", volume=0.02, reason="partial_tier_1")]
    r._manage_tick(price, {"tick_actions": 0})
    assert r.executor.closes == []
    assert any("REFUSED" in n for n in r.notes)


@pytest.mark.parametrize("vol", [0.04, 0.40, 1e308, 5e-324, NAN,
                                 EvilFloat(0.40, 0.02)])
def test_d4_layer_stop_volume_bounded_by_held(tmp_path, vol):
    r = _runner(tmp_path)
    pos = _hold(r, vol=0.04)
    r.tick_manager.add_layer(101, entry=2005.0, volume=0.02,
                             sl=1995.0, alert_id="layer-1",
                             playbook="")
    pos.volume = 0.06
    r.executor._positions[0].volume = 0.06
    # vol >= held (0.06) cases are 0.40/1e308; 0.04 < held is a
    # legitimate-sized leg only if it matches a layer — it does
    # not (layer is 0.02), so it must refuse named, never close
    # an unmatched leg.
    r.tick_manager.on_tick = lambda t, p: [
        TickAction("layer_stop", volume=vol, level=1995.0,
                   reason="layer_stop")]
    r._manage_tick(1995.0, {"tick_actions": 0})
    assert r.executor.closes == []
    assert any("layer" in n.lower() and "REFUSED" in n
               for n in r.notes)


def test_d5_flipping_action_snapshotted_once(tmp_path):
    r = _runner(tmp_path)
    _hold(r)
    reads = {"kind": 0, "level": 0}

    class Flip:
        @property
        def kind(self):
            reads["kind"] += 1
            return "modify_sl" if reads["kind"] == 1 else "stop_hit"
        @property
        def level(self):
            reads["level"] += 1
            return 1995.0 if reads["level"] == 1 else 1900.0
        volume = 0.04
        reason = "trail"
    r.tick_manager.on_tick = lambda t, p: [Flip()]
    r._manage_tick(2010.0, {"tick_actions": 0})
    # Exactly the snapshotted modify was sent; no stop close.
    assert r.executor.modifies == [(101, 1995.0, None)]
    assert r.executor.closes == []
    assert r.tick_manager.position(101) is not None
    assert r.tick_manager.effective_stop(101) == pytest.approx(1995.0)


def test_d6_close_raise_isolated_named(tmp_path):
    r = _runner(tmp_path)
    _hold(r, ticket=101)
    _hold(r, ticket=102, alert="second")

    def close_res(ticket, volume=None):
        if ticket == 101:
            raise RuntimeError("terminal died")
        return OrderResult(True, ticket=ticket, price=2010.0,
                           volume=volume or 0.04, retcode=10009)
    r.executor.close_res = close_res
    r.tick_manager.on_tick = lambda t, p: [
        TickAction("partial", volume=0.02, reason="partial_tier_1")]
    r._manage_tick(2010.0, {"tick_actions": 0})
    assert sum(leg["volume"] for leg in
               r.tick_manager.position(102).banked_legs) == \
        pytest.approx(0.02)
    assert r.tick_manager.position(101).banked_legs == []
    assert any("101" in n for n in r.notes)


# --------------------------------------------- E pending fill identity
def test_e1_lying_fill_identity_is_not_a_fill(tmp_path):
    r = _runner(tmp_path)
    _pending_state(r, alert="pend-alert")
    r.executor._pending.append(PendingOrder(
        ticket=201, symbol=r.cfg.symbol, kind="limit", direction=1,
        price=1990.0, volume=0.04, sl=1980.0, tp=2020.0,
        magic=r.cfg.magic, alert_id="pend-alert"))
    r.executor._positions.append(Position(
        ticket=777, symbol=EvilStr("EURUSD", "XAUUSD"), direction=1,
        volume=0.04, entry_price=1990.0, sl=1980.0,
        magic=EvilInt(0, r.cfg.magic),
        alert_id=EvilStr("stranger", "pend-alert")))
    r._reconcile(2000.0, {})
    assert 201 in r._pending_orders
    assert r.tick_manager.position(777) is None or \
        r.tick_manager.position(777).alert_id != "pend-alert"


def test_e2_respelled_symbol_fill_books(tmp_path):
    r = _runner(tmp_path)
    _pending_state(r, alert="pend-alert")
    r.executor._positions.append(Position(
        ticket=777, symbol="X" + CYR_CAP_A + "UUSD", direction=1,
        volume=0.04, entry_price=1990.0, sl=1980.0, tp=2020.0,
        magic=r.cfg.magic, alert_id="pend-alert"))
    r._reconcile(2000.0, {})
    assert r.tick_manager.position(777) is not None


def test_e3_junk_pending_key_skipped_not_fatal(tmp_path):
    r = _runner(tmp_path)
    _pending_state(r, ticket=201)
    junk = _pending_state(r, ticket=202, alert="junk-alert")
    del r._pending_orders[202]
    r._pending_orders[EvilInt(999, 202)] = junk
    r.executor._pending.append(PendingOrder(
        ticket=201, symbol=r.cfg.symbol, kind="limit", direction=1,
        price=1990.0, volume=0.04, sl=1980.0, tp=2020.0,
        magic=r.cfg.magic, alert_id="pend-alert"))
    r._reconcile(2000.0, {})       # must not crash / drop the real one
    assert 201 in r._pending_orders
    assert any("REFUSED" in n for n in r.notes)


def test_e4_fill_volume_lying_float_is_nan(tmp_path):
    r = _runner(tmp_path)
    state = _pending_state(r)
    pos = NS(ticket=777, volume=EvilFloat(0.40, 0.04))
    assert math.isnan(r._fill_volume(state, pos))


# ------------------------------------------------------ F adoption
def test_f1_adopt_pending_lying_rows_refused(tmp_path):
    r = _runner(tmp_path)
    rows = [
        # SL stored 1980 claiming 0 (absent) -> tracked sl=price lie
        NS(ticket=301, symbol="XAUUSD", kind="limit", direction=1,
           price=1990.0, volume=0.04, sl=EvilFloat(1980.0, 0.0),
           tp=2020.0, magic=r.cfg.magic, alert_id="a"),
        # kind stored market claiming limit
        NS(ticket=302, symbol="XAUUSD",
           kind=EvilStr("market", "limit"), direction=1,
           price=1990.0, volume=0.04, sl=1980.0, tp=2020.0,
           magic=r.cfg.magic, alert_id="b"),
        # magic stored 0 claiming ours
        NS(ticket=303, symbol="XAUUSD", kind="limit", direction=1,
           price=1990.0, volume=0.04, sl=1980.0, tp=2020.0,
           magic=EvilInt(0, r.cfg.magic), alert_id="c"),
        # ticket stored 999 claiming 304
        NS(ticket=EvilInt(999, 304), symbol="XAUUSD", kind="limit",
           direction=1, price=1990.0, volume=0.04, sl=1980.0,
           tp=2020.0, magic=r.cfg.magic, alert_id="d"),
    ]
    for row in rows:
        r._adopt_one_pending(row)
    assert r._pending_orders == {}


def test_f2_adopt_pending_respelled_symbol(tmp_path):
    r = _runner(tmp_path)
    r._adopt_one_pending(NS(
        ticket=301, symbol="X" + CYR_CAP_A + "UUSD", kind="limit",
        direction=1, price=1990.0, volume=0.04, sl=1980.0,
        tp=2020.0, magic=r.cfg.magic, alert_id="a"))
    assert 301 in r._pending_orders


def test_f3_manual_adoption_structure_floor_and_owner_stop(tmp_path):
    r = _runner(tmp_path)
    r._adoption_atr = lambda symbol: 5.0
    # Naked manual SHORT (owner shape): stop >= 1.5xATR away,
    # target >= 1.50R.
    naked = Position(ticket=401, symbol="X" + CYR_CAP_A + "UUSD",
                     direction=-1, volume=0.04, entry_price=3700.0,
                     sl=None, tp=None, magic=0, alert_id="")
    assert r._adopt_broker_position(naked, "test", price=3700.0)
    assert r.tick_manager.position(401) is not None
    _t, sl, tp = r.executor.modifies[-1]
    assert sl - 3700.0 >= 7.5
    assert (3700.0 - tp) >= 1.5 * (sl - 3700.0) - 1e-9
    # Owner stop live and TIGHTER than structure: never widened
    # or tightened — only the missing TP leg is filled.
    owned = Position(ticket=402, symbol=r.cfg.symbol, direction=1,
                     volume=0.04, entry_price=2000.0, sl=1996.0,
                     tp=None, magic=0, alert_id="")
    assert r._adopt_broker_position(owned, "test", price=2000.0)
    _t, sl2, tp2 = r.executor.modifies[-1]
    assert sl2 == pytest.approx(1996.0)
    assert tp2 > 2000.0


def test_f4_adopt_lying_entry_refused_no_modify(tmp_path):
    r = _runner(tmp_path)
    r._adoption_atr = lambda symbol: 5.0
    row = Position(ticket=401, symbol=r.cfg.symbol, direction=1,
                   volume=0.04,
                   entry_price=EvilFloat(1.0, 2000.0),
                   sl=None, tp=None, magic=0, alert_id="")
    assert r._adopt_broker_position(row, "test", price=2000.0) \
        is False
    assert r.tick_manager.position(401) is None
    assert r.executor.modifies == []


def test_f5_protect_evil_ticket_and_atr(tmp_path):
    r = _runner(tmp_path)
    r._adoption_atr = lambda symbol: EvilFloat(500.0, 5.0)
    naked = Position(ticket=401, symbol=r.cfg.symbol, direction=1,
                     volume=0.04, entry_price=2000.0, sl=None,
                     tp=None, magic=0, alert_id="")
    assert r._protect_broker_position(naked, 2000.0, "test") is False
    assert r.executor.modifies == []
    r._adoption_atr = lambda symbol: 5.0
    evil = Position(ticket=EvilInt(999, 401), symbol=r.cfg.symbol,
                    direction=1, volume=0.04, entry_price=2000.0,
                    sl=None, tp=None, magic=0, alert_id="")
    # Merged exec7a: Position stored-value conversion makes
    # this the honest naked manual ticket 999 — protected as
    # 999, never modified as the claimed 401.
    assert r._protect_broker_position(evil, 2000.0, "test") is True
    assert [m[0] for m in r.executor.modifies] == [999]
    # Raw subclass row (no Position canonicalisation) refused.
    raw = NS(ticket=EvilInt(998, 401), symbol=r.cfg.symbol,
             direction=1, volume=0.04, entry_price=2000.0,
             sl=None, tp=None, magic=0, alert_id="")
    assert r._protect_broker_position(raw, 2000.0, "test") is False
    assert [m[0] for m in r.executor.modifies] == [999]


# ------------------------------------------- G outcome / respelled keys
def test_g1_respelled_gate_counter_names_refusal(tmp_path):
    r = _runner(tmp_path)
    stats = {}
    pre = r._order_snapshot(stats)
    stats["gate_friction" + ZW] = 1
    outcome, code = r._order_outcome(stats, pre, holding=False)
    assert outcome == "refused_in_order_path"
    assert code == "risk.friction"


def test_g2_respelled_executed_never_takes(tmp_path):
    r = _runner(tmp_path)
    stats = {}
    pre = r._order_snapshot(stats)
    stats["executed" + ZW] = 1     # corrupt key: NOT a proven fill
    outcome, code = r._order_outcome(stats, pre, holding=False)
    assert outcome == "refused_in_order_path"
    assert code == "order.counter_invalid"


# ------------------------------------------------------- composed
def test_composed_manual_halt_room_rehearsal(tmp_path):
    """Manual adoption (structure floor) -> halt refuses at send ->
    halt recovers -> qualified candidate places (TAKE evidence) ->
    cap reached -> dispatch names layer refusal with numbers."""
    r = _runner(tmp_path)
    r._adoption_atr = lambda symbol: 5.0
    manual = Position(ticket=401, symbol=r.cfg.symbol, direction=1,
                      volume=0.04, entry_price=2000.0, sl=None,
                      tp=None, magic=0, alert_id="")
    r.executor._positions.append(manual)
    assert r._adopt_broker_position(manual, "reconcile", price=2000.0)
    _t, sl, tp = r.executor.modifies[-1]
    assert 2000.0 - sl >= 7.5 and tp - 2000.0 >= 1.5 * (2000.0 - sl)
    assert r._order_room() is True            # 1/3 slots: room
    request = OrderRequest(
        symbol=r.cfg.symbol, direction=1, volume=0.04,
        stop_loss=1990.0, take_profit=2020.0, entry_ref=2000.0,
        atr=5.0, alert_id="MT5-test_pb-1", magic=r.cfg.magic)
    # Halt latched between validation and send: refused at send.
    r.guards._state["halted"] = True
    stats = {}
    pre = r._order_snapshot(stats)
    res = r._place_order_gated(r.executor, request)
    assert res.ok is False and res.reason_code == "path.halt"
    assert r.executor.placed == []
    outcome, code = r._order_outcome(stats, pre, holding=False)
    assert outcome != "filled"                # NOT TAKEN, named
    # Halt recovers (drawdown back under the clear line): the
    # same candidate places; TAKE only after dispatch evidence.
    r.guards._state["halted"] = False
    res = r._place_order_gated(r.executor, request)
    assert res.ok and len(r.executor.placed) == 1
    stats["executed"] = 1
    outcome, code = r._order_outcome(stats, pre, holding=False)
    assert outcome == "filled" and code is None
    # Fill the remaining slots: cap is exact, dispatch refuses
    # named with slot numbers instead of placing a 4th base.
    _hold(r, ticket=102, alert="second")
    _hold(r, ticket=103, alert="third")
    assert r._open_slot_count() >= 3
    assert r._order_room() is False
    placed_before = len(r.executor.placed)
    route = r._dispatch_order_or_layer(
        NS(name="test_pb"),
        NS(direction=1, entry_ref=2000.0, invalidation=1990.0,
           atr=5.0, alert_id="x"),
        {})
    assert route == "layer"
    assert len(r.executor.placed) == placed_before
    assert r._last_layer_refusal["code"].startswith("layer.")
    assert "3" in r._last_layer_refusal["reason"]
