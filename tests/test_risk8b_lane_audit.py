"""Risk round8 slice B: runner enforcement, deeper shapes.

Beyond risk7b (halt/demo/pause rechecked after snapshot, startup
block at send, max_positions re-asked, ladder junk, signed spec,
unbooked outcome): the send gate judged the latched halt FLAG
only — a fresh equity collapse through 15% DD that nobody had
noted yet placed (latch-only at send: a recovery read alone
never clears, genuine recovery via tick/check then places);
account identity (login /
currency / server) could switch between the two refusal passes
or disagree feed-vs-executor, both demo, and place on an
unjudged account; max_positions counted only the internal book
— manual broker positions/pendings opened between reconciles
rode free, while duplicate foreign/pending rows double-counted
tracked tickets; a raising cfg property crashed the send gate
unnamed; the consecutive-loss streak judged the REMAINDER leg
only (banked loss + breakeven remainder reset the streak,
banked win + small-loss remainder counted a loss); the startup
gate never fetched broker pendings, so a journal-closed ticket
resting as a pending PASSed.  Protection modifies still run
while halted/paused; a failed limit is never converted to
market; halt latching between sequential legs refuses leg two.
"""
from types import SimpleNamespace as NS

import pytest

from goldenswing.execution.executor import OrderRequest, OrderResult, Position
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.execution.risk import gold_spec
from goldenswing.execution.startup_gate import run_startup_gate

PB = NS(name="fvg_midline")
SIG = NS(direction=1, entry_ref=2000.0, invalidation=1990.0,
         atr=5.0, index=5, score=80.0, factors=[])


class _Exec:
    def __init__(self):
        self.orders = []
        self._positions = []
        self._pendings = []
        self._ticket = 9000
        self.modifies = []

    def symbol_spec(self, symbol):
        return gold_spec()

    def positions(self, symbol=None):
        return list(self._positions)

    def pending_orders(self, symbol=None):
        return list(self._pendings)

    def place_order(self, request):
        self._ticket += 1
        self.orders.append(request)
        return OrderResult(True, ticket=self._ticket,
                           price=request.entry_ref or 2000.0,
                           volume=request.volume)

    def close_position(self, ticket, volume=None):
        return OrderResult(True, ticket=ticket)

    def modify_sl(self, ticket, sl, tp=None):
        self.modifies.append((ticket, sl, tp))
        return OrderResult(True, ticket=ticket)


def _runner(tmp_path, acct=None):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "j.jsonl",
        risk_state_path=tmp_path / "r.json",
        kill_switch_path=tmp_path / "KILL",
        news_pause_enabled=False)
    state = acct if acct is not None else {
        "equity": 10000.0, "balance": 10000.0,
        "free_margin": 10000.0, "trade_mode": 0}
    feed = NS(account_state=lambda: state,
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


def _req(**kw):
    base = {"symbol": "XAUUSD", "direction": 1, "volume": 0.04,
            "stop_loss": 1990.0, "entry_ref": 2000.0,
            "take_profit": 2020.0, "targets": [2030.0],
            "atr": 5.0, "alert_id": "MT5-fvg_midline-1",
            "magic": 260101}
    base.update(kw)
    return OrderRequest(**base)


def _hold(runner, ticket=101, entry=2000.0, vol=0.04):
    req = OrderRequest(symbol=runner.cfg.symbol, direction=1,
                       volume=vol, stop_loss=entry - 10.0,
                       entry_ref=entry, targets=[entry + 20.0],
                       atr=5.0, bar_index=5, alert_id="base-alert")
    runner.tick_manager.open(ticket=ticket, request=req,
                             fill_price=entry, entry_bar=6,
                             broker_sl=entry - 10.0)
    runner.executor._positions.append(Position(
        ticket=ticket, symbol=runner.cfg.symbol, direction=1,
        volume=vol, entry_price=entry, sl=entry - 10.0, tp=None,
        magic=runner.cfg.magic, alert_id="base-alert"))
    return runner.tick_manager.position(ticket)


def _broker_pos(ticket, symbol="XAUUSD", magic=0):
    return Position(ticket=ticket, symbol=symbol, direction=1,
                    volume=0.04, entry_price=2000.0, sl=1990.0,
                    tp=None, magic=magic, alert_id="")


# --------------------------------- fresh equity judged at the send
def test_composed_fresh_dd_breach_at_send_refuses_then_recovers(
        tmp_path):
    r = _runner(tmp_path)
    r.guards.note_balance(10000.0)
    acct = {"balance": 10000.0, "equity": 10000.0,
            "free_margin": 10000.0, "trade_mode": 0}
    assert r._check_risk_guards(PB, SIG, 0.04, 1990.0, acct) is True
    # Equity collapses through 15% after validation; nobody has
    # noted it, so the latched flag is still False.
    assert r.guards.halted is False
    r.feed = NS(account_state=lambda: {
        "balance": 10000.0, "equity": 8000.0,
        "free_margin": 8000.0, "trade_mode": 0},
        order_margin=lambda **k: 1.0)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []
    assert res.reason_code == "path.halt"
    assert "8000" in res.message and "10000" in res.message
    assert r.guards.halted is True       # breach latched at send
    # A recovery READ alone never clears the latch at send
    # (stale-but-plausible read); genuine recovery noted by
    # the tick/check path clears, then the gate places.
    r.feed = NS(account_state=lambda: {
        "balance": 9200.0, "equity": 9200.0,
        "free_margin": 9200.0, "trade_mode": 0},
        order_margin=lambda **k: 1.0)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []
    r.guards.note_equity(9200.0, balance=9200.0)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is True and len(r.executor.orders) == 1
    assert r.guards.halted is False


def test_send_equity_between_limit_and_recovery_stays_halted(
        tmp_path):
    r = _runner(tmp_path)
    r.guards.note_balance(10000.0)
    r.guards.record_outcome(-2000.0, 8000.0, equity=8000.0)
    assert r.guards.halted is True
    # 12% DD: inside the 15% limit, above the <10% clear line.
    r.feed = NS(account_state=lambda: {
        "balance": 8800.0, "equity": 8800.0,
        "free_margin": 8800.0, "trade_mode": 0},
        order_margin=lambda **k: 1.0)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


@pytest.mark.parametrize("acct", [
    {"balance": 10000.0, "equity": 0.0, "trade_mode": 0},
    {"balance": 10000.0, "equity": -50.0, "trade_mode": 0},
    {"balance": "10000", "equity": 10000.0, "trade_mode": 0},
    {"balance": 10000.0, "equity": float("nan"),
     "trade_mode": 0},
])
def test_send_present_junk_money_refuses(tmp_path, acct):
    r = _runner(tmp_path)
    r.feed = NS(account_state=lambda: acct,
                order_margin=lambda **k: 1.0)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


def test_send_absent_money_legacy_seam_still_places(tmp_path):
    r = _runner(tmp_path)
    r.feed = NS(account_state=lambda: {"trade_mode": 0},
                order_margin=lambda **k: 1.0)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is True and len(r.executor.orders) == 1


# --------------------------------------- account identity switch
def test_login_switch_between_refusal_passes_refuses(tmp_path):
    r = _runner(tmp_path)
    reads = iter([
        {"balance": 10000.0, "equity": 10000.0, "trade_mode": 0,
         "login": 111, "currency": "USD"},
        {"balance": 10000.0, "equity": 10000.0, "trade_mode": 0,
         "login": 222, "currency": "USD"},
        {"balance": 10000.0, "equity": 10000.0, "trade_mode": 0,
         "login": 222, "currency": "USD"},
    ])
    r.feed = NS(account_state=lambda: next(reads),
                order_margin=lambda **k: 1.0)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []
    assert "identity" in res.message.lower() \
        or "login" in res.message.lower()


def test_currency_switch_between_passes_refuses(tmp_path):
    r = _runner(tmp_path)
    calls = {"n": 0}

    def acct():
        calls["n"] += 1
        return {"balance": 10000.0, "equity": 10000.0,
                "trade_mode": 0, "login": 111,
                "currency": "USD" if calls["n"] == 1 else "EUR"}

    r.feed = NS(account_state=acct, order_margin=lambda **k: 1.0)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


def test_feed_executor_login_mismatch_refuses(tmp_path):
    r = _runner(tmp_path)
    r.feed = NS(account_state=lambda: {
        "balance": 10000.0, "equity": 10000.0, "trade_mode": 0,
        "login": 111, "currency": "USD"},
        order_margin=lambda **k: 1.0)
    r.executor.account_state = lambda: NS(
        trade_mode=0, login=222, currency="USD",
        balance=10000.0, equity=10000.0, connected=True)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


def test_same_identity_both_legs_places(tmp_path):
    r = _runner(tmp_path)
    r.feed = NS(account_state=lambda: {
        "balance": 10000.0, "equity": 10000.0, "trade_mode": 0,
        "login": 111, "currency": "USD"},
        order_margin=lambda **k: 1.0)
    r.executor.account_state = lambda: NS(
        trade_mode=0, login=111, currency="USD",
        balance=10000.0, equity=10000.0, connected=True)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is True and len(r.executor.orders) == 1


# ----------------------------------- broker book counts at send
def test_manual_broker_positions_count_toward_cap(tmp_path):
    r = _runner(tmp_path)
    # Three manual positions the internal book has never seen
    # (opened between reconciles, respelled symbol included).
    r.executor._positions = [
        _broker_pos(501), _broker_pos(502, symbol="XAUUSDm"),
        _broker_pos(503, symbol="EURUSD")]
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []
    assert "max_position" in (res.reason_code or "") \
        or "max_position" in res.message


def test_manual_broker_pendings_count_toward_cap(tmp_path):
    r = _runner(tmp_path)
    _hold(r, ticket=101)
    _hold(r, ticket=102)
    r.executor._pendings = [NS(ticket=601, symbol="XAUUSD",
                               magic=0)]
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


def test_broker_read_failure_at_send_refuses_named(tmp_path):
    r = _runner(tmp_path)

    def boom(symbol=None):
        raise RuntimeError("terminal disconnected")

    r.executor.positions = boom
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []
    assert "max_position" in (res.reason_code or "")


def test_broker_junk_rows_at_send_refuse(tmp_path):
    r = _runner(tmp_path)
    r.executor._positions = [NS(ticket="501"), _broker_pos(502)]
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


def test_duplicate_foreign_and_pending_rows_count_once(tmp_path):
    r = _runner(tmp_path)
    _hold(r, ticket=101)
    # Same ticket foreign-duplicated + pending-duplicated: the
    # book holds ONE slot, room remains under the cap of 3.
    r._foreign_positions = [_broker_pos(101), _broker_pos(101)]
    r._pending_orders = {101: NS(is_layer=False, alert_id="x")}
    assert r._open_slot_count() == 1
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is True and len(r.executor.orders) == 1


# -------------------------------------- exception in the check
def test_raising_cfg_property_refuses_named_never_crashes(tmp_path):
    r = _runner(tmp_path)

    class BoomCfg:
        paused = False
        allow_live = False
        symbol = "XAUUSD"
        magic = 260101

        @property
        def startup_gate_enabled(self):
            return True

    cfg = BoomCfg()

    class RaisingPaused:
        def __get__(self, obj, objtype=None):
            raise RuntimeError("config corrupt")

    BoomCfg.paused = RaisingPaused()
    r.cfg = cfg
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []
    assert res.reason_code


def test_check_risk_guards_raising_pb_name_refuses(tmp_path):
    r = _runner(tmp_path)

    class BoomPB:
        @property
        def name(self):
            raise RuntimeError("playbook corrupt")

    def boom_spec(symbol):
        raise RuntimeError("no spec")

    r.executor.symbol_spec = boom_spec
    acct = {"balance": 10000.0, "equity": 10000.0,
            "free_margin": 10000.0, "trade_mode": 0}
    assert r._check_risk_guards(BoomPB(), SIG, 0.04, 1990.0,
                                acct) is False


# --------------------------------- streak judges the trade total
def _streak_runner(tmp_path, losses=5):
    r = _runner(tmp_path)
    r.guards.note_balance(10000.0)
    for _ in range(losses):
        r.guards.record_outcome(-10.0, 10000.0, equity=10000.0)
    return r


def test_banked_loss_breakeven_remainder_counts_loss(tmp_path):
    r = _streak_runner(tmp_path)
    pos = _hold(r)
    pos.banked_pnl = -100.0     # partial leg already booked
    r.guards.record_partial(-100.0, 10000.0, equity=10000.0)
    day_before = r.guards.state["day_realized"]
    # Remainder closes at entry: trade total -100, a loss.
    assert r._record_close(101, 2000.0, "breakeven", {}) is True
    assert r.guards.state["consecutive_losses"] >= 6
    assert r.guards.halted is True
    # Day money moved by the remainder only (0), never double.
    assert r.guards.state["day_realized"] == pytest.approx(
        day_before)


def test_banked_win_small_loss_remainder_is_a_win(tmp_path):
    r = _streak_runner(tmp_path)
    pos = _hold(r)
    pos.banked_pnl = 100.0
    r.guards.record_partial(100.0, 10000.0, equity=10000.0)
    day_before = r.guards.state["day_realized"]
    # Remainder -40 (exit 1990 on 0.04): total +60, a win.
    assert r._record_close(101, 1990.0, "stop", {}) is True
    assert r.guards.state["consecutive_losses"] == 0
    assert r.guards.halted is False
    assert r.guards.state["day_realized"] == pytest.approx(
        day_before - 40.0)


def test_banked_unknown_remainder_loss_moves_no_streak(tmp_path):
    r = _streak_runner(tmp_path)
    pos = _hold(r)
    pos.banked_pnl = None       # banked money unknown
    assert r._record_close(101, 1990.0, "stop", {}) is True
    # Total sign unknowable: streak untouched, day books the
    # known remainder leg.
    assert r.guards.state["consecutive_losses"] == 5
    assert r.guards.halted is False


def test_breakeven_close_moves_no_streak(tmp_path):
    r = _streak_runner(tmp_path)
    _hold(r)
    assert r._record_close(101, 2000.0, "breakeven", {}) is True
    assert r.guards.state["consecutive_losses"] == 5
    assert r.guards.halted is False


# --------------------------------------- startup gate pendings
def _gate(tmp_path, positions, pendings):
    journal = tmp_path / "j.jsonl"
    journal.write_text(
        '{"type": "open", "ticket": 777}\n'
        '{"type": "close", "ticket": 777}\n')
    executor = NS(
        positions=lambda symbol=None: positions,
        pending_orders=lambda symbol=None: pendings)
    return run_startup_gate(
        journal_path=journal, symbol="XAUUSD", magic=260101,
        executor=executor, frames={})


def test_startup_journal_closed_ticket_resting_pending_blocks(
        tmp_path):
    verdict = _gate(tmp_path, [], [NS(
        ticket=777, symbol="XAUUSD", magic=260101, volume=0.04)])
    assert verdict.ready is False
    assert verdict.block_reason


def test_startup_manual_pending_is_not_a_divergence(tmp_path):
    verdict = _gate(tmp_path, [], [NS(
        ticket=777, symbol="XAUUSD", magic=0, volume=0.04)])
    assert verdict.ready is True


def test_startup_junk_pending_row_blocks(tmp_path):
    verdict = _gate(tmp_path, [], [NS(
        ticket="777", symbol="XAUUSD", magic=260101,
        volume=0.04)])
    assert verdict.ready is False


def test_startup_pending_fetch_raising_blocks(tmp_path):
    journal = tmp_path / "j.jsonl"
    journal.write_text('{"type": "close", "ticket": 777}\n')

    def boom(symbol=None):
        raise RuntimeError("orders_get failed")

    executor = NS(positions=lambda symbol=None: [],
                  pending_orders=boom)
    verdict = run_startup_gate(
        journal_path=journal, symbol="XAUUSD", magic=260101,
        executor=executor, frames={})
    assert verdict.ready is False


# --------------------------------------------------------- pins
def test_halt_latching_between_sequential_legs_refuses_second(
        tmp_path):
    r = _runner(tmp_path)
    r.guards.note_balance(10000.0)
    first = r._place_order_gated(r.executor, _req())
    assert first.ok is True
    # The first fill's sibling close latches the halt; leg two
    # of the multi-leg send refuses, named.
    r.guards.record_outcome(-2000.0, 8000.0, equity=8000.0)
    second = r._place_order_gated(
        r.executor, _req(alert_id="MT5-fvg_midline-2"))
    assert second.ok is False
    assert len(r.executor.orders) == 1
    assert second.reason_code == "path.halt"


def test_protection_modify_still_runs_while_halted_paused(
        tmp_path):
    r = _runner(tmp_path)
    r.guards.note_balance(10000.0)
    r.guards.record_outcome(-2000.0, 8000.0, equity=8000.0)
    r.cfg.paused = True
    assert r.guards.halted is True
    r._adoption_atr = lambda symbol: 5.0
    naked = Position(ticket=701, symbol="XAUUSD", direction=1,
                     volume=0.04, entry_price=2000.0, sl=None,
                     tp=None, magic=0, alert_id="")
    assert r._protect_broker_position(
        naked, 2000.0, "reconcile") is True
    assert r.executor.modifies
    ticket, sl, tp = r.executor.modifies[-1]
    assert ticket == 701 and sl < 2000.0 < tp


def test_failed_limit_never_converted_to_market(tmp_path):
    r = _runner(tmp_path)

    def refuse(request):
        r.executor.orders.append(request)
        return OrderResult(
            False, message="wrong sided",
            reason_code="order.wrong_sided_price")

    r.executor.place_order = refuse
    sig = NS(direction=1, entry_ref=1990.0, invalidation=1980.0,
             atr=5.0, index=5, score=80.0, factors=[])
    ok = r._place_pending_order(
        PB, sig, {}, "limit", 1990.0,
        _req(order_kind="limit", order_price=1990.0,
             stop_loss=1980.0),
        _req(order_kind="limit", order_price=1990.0,
             stop_loss=1980.0), {}, 5)
    assert ok is False
    assert len(r.executor.orders) == 1
    assert r.executor.orders[0].order_kind == "limit"
