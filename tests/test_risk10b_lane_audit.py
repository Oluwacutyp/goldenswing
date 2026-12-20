"""Risk round10 slice B: runner/startup send-gate, new shapes.

Beyond risk9b (mt5_runner gated send): the Telegram callback
EXECUTE path counted positions only — resting pendings rode
free of max_positions and of open-risk/unstopped accounting,
a REAL (trade_mode=2) account placed, incoherent/free-zero
margin money placed, a respelled kill sibling beside the
guards' KILL placed, account flips during the book read
(real / equity collapse / pendings landing) placed on the
stale snapshot; equity now reaches check_new_trade so the
<10% recovery clear judges live equity, not balance alone.
The gated send never compared free-margin/margin reads
feed-vs-executor and never judged the order's own margin
requirement against free margin at send (free=0 placed,
ladder rungs included); an orphan layer flag at a
manual-filled cap (no tracked parent) exempted a base
order; trade_allowed/trade_expert=False placed; kill
siblings in multi-dot/hidden/plain-KILL dress evaded; a
kill sibling created during the book read rode the single
halt_check pass.  Startup fetched only the configured
symbol's book (three foreign-symbol positions/pendings
PASSed), margin-alone-above-equity and disagreeing free
twins PASSed, wrong-side/naked stop geometry PASSed, and
an object twin buried past 512 attrs evaded demo proof.
"""
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from goldenswing.alerts.callbacks import AlertAction
from goldenswing.execution.callbacks import ExecutionCallbackHandler
from goldenswing.execution.executor import (
    OrderRequest,
    OrderResult,
    PendingOrder,
    Position,
)
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.execution.risk import RiskConfig, RiskGuards, gold_spec
from goldenswing.execution.startup_gate import run_startup_gate

SECRET = "".join(["tok", "en=", "A" * 20, "123456789"])
GOOD = {"balance": 10000.0, "equity": 10000.0,
        "free_margin": 10000.0, "trade_mode": 0,
        "login": 111, "currency": "USD"}


def _journal():
    notes = []
    return NS(notes=notes,
              log_note=lambda *a, **k: notes.append(
                  a[0] if a else k),
              log_open=lambda **k: notes.append(("open", k)),
              log_skip=lambda **k: notes.append(("skip", k)))


def _alert(aid="A1"):
    return NS(alert_id=aid, instrument="XAUUSD", mode="swing",
              direction=1, direction_label="LONG",
              entry_ref=2000.0, invalidation=1990.0,
              targets=[2030.0], atr=10.0, bar_index=5,
              kind="continuation", score=80.0, factors=[])


def _pos(ticket, symbol="XAUUSD", magic=0, sl=1990.0,
         direction=1, entry=2000.0, tp=None):
    return Position(ticket=ticket, symbol=symbol,
                    direction=direction, volume=0.04,
                    entry_price=entry, sl=sl, tp=tp,
                    magic=magic, alert_id="")


def _pend(ticket, symbol="XAUUSD", magic=0, sl=1990.0,
          direction=1, price=2000.0, volume=0.04):
    return PendingOrder(ticket=ticket, symbol=symbol,
                        kind="limit", direction=direction,
                        price=price, volume=volume, sl=sl,
                        tp=None, magic=magic, alert_id="")


class _Exec:
    def __init__(self, acct=None, positions=(), pendings=()):
        self.acct = acct if acct is not None else NS(
            balance=10000.0, equity=10000.0,
            free_margin=10000.0, currency="USD", trade_mode=0)
        self._positions = list(positions)
        self._pendings = list(pendings)
        self.orders = []
        self._ticket = 9000

    def account_state(self):
        return self.acct

    def open_risk(self, spec):
        return 0.0, 0

    def positions(self, symbol=None):
        return [p for p in self._positions
                if symbol is None or p.symbol == symbol]

    def pending_orders(self, symbol=None):
        return [p for p in self._pendings
                if symbol is None or p.symbol == symbol]

    def symbol_spec(self, symbol):
        return gold_spec()

    def place_order(self, request):
        self._ticket += 1
        self.orders.append(request)
        return OrderResult(True, ticket=self._ticket,
                           price=request.entry_ref or 2000.0,
                           volume=request.volume)


def _handler(tmp_path, ex):
    guards = RiskGuards(tmp_path / "r.json", RiskConfig(),
                        kill_switch_path=tmp_path / "KILL")
    guards.note_balance(10000.0)
    return ExecutionCallbackHandler(
        executor=ex, paper_executor=ex, guards=guards,
        spec=gold_spec(), journal=_journal(), risk_pct=0.01)


def _runner(tmp_path, acct=None, exec_acct=None,
            order_margin=lambda **k: 4.0):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "j.jsonl",
        risk_state_path=tmp_path / "r.json",
        kill_switch_path=tmp_path / "KILL",
        news_pause_enabled=False)
    ex = _Exec(exec_acct)
    feed = NS(account_state=lambda: acct if acct is not None
              else dict(GOOD), order_margin=order_margin)
    runner = MT5Runner(cfg, feed=feed, executor=ex)
    runner._last_tick = {"mid": 2000.0, "bid": 1999.85,
                         "ask": 2000.15, "spread": 0.30}
    runner.notes = []
    runner.journal.log_note = runner.notes.append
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


# ------------------------------------------ composed rehearsal
def test_composed_callback_breach_recovery_kill(tmp_path):
    ex = _Exec()
    h = _handler(tmp_path, ex)
    h.guards.note_equity(8000.0, balance=10000.0)
    assert h.guards.halted is True
    # Between limit and recovery (12% DD): still halted.
    ex.acct.equity = ex.acct.free_margin = 8800.0
    out = h.handle(AlertAction.EXECUTE, _alert("C1"))
    assert "refused" in out and ex.orders == []
    assert h.guards.halted is True
    # Genuine recovery (<10% DD) clears and places exactly once.
    ex.acct.equity = ex.acct.free_margin = 9200.0
    out = h.handle(AlertAction.EXECUTE, _alert("C2"))
    assert ex.orders and len(ex.orders) == 1, out
    assert h.guards.halted is False
    # Duplicate tap never places a second order.
    h.handle(AlertAction.EXECUTE, _alert("C2"))
    assert len(ex.orders) == 1
    # Respelled kill sibling stops the next alert.
    (tmp_path / "ki11").write_text("stop")
    out = h.handle(AlertAction.EXECUTE, _alert("C3"))
    assert "refused" in out and len(ex.orders) == 1


# --------------------------------------- callback cap / book
@pytest.mark.parametrize("positions,pendings", [
    ([_pos(1), _pos(2)], [_pend(3)]),
    ([], [_pend(1), _pend(2), _pend(3)]),
    ([_pos(1)], [_pend(2), _pend(3)]),
    ([_pos(1, "EURUSD"), _pos(2, "GBPUSD")],
     [_pend(3, "USDJPY")]),
])
def test_callback_pendings_count_toward_cap(
        tmp_path, positions, pendings):
    ex = _Exec(positions=positions, pendings=pendings)
    h = _handler(tmp_path, ex)
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert "refused" in out and ex.orders == []


def test_callback_same_ticket_pending_counts_once(tmp_path):
    ex = _Exec(positions=[_pos(1), _pos(2)],
               pendings=[_pend(2)])
    h = _handler(tmp_path, ex)
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert len(ex.orders) == 1, out


def test_callback_unstopped_pending_refuses(tmp_path):
    ex = _Exec(pendings=[_pend(1, sl=None)])
    h = _handler(tmp_path, ex)
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert "refused" in out and ex.orders == []


def test_callback_pending_risk_counts_exposure(tmp_path):
    # Resting 1.0 lot, $100 stop distance = $10,000 at risk:
    # exposure cap (3% of balance) must see it.
    ex = _Exec(pendings=[_pend(1, sl=1900.0, volume=1.0)])
    h = _handler(tmp_path, ex)
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert "refused" in out and ex.orders == []


def test_callback_junk_pending_book_refuses(tmp_path):
    ex = _Exec()
    ex.pending_orders = lambda symbol=None: "junk"
    h = _handler(tmp_path, ex)
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert "refused" in out and ex.orders == []


# --------------------------------- callback demo / money proof
@pytest.mark.parametrize("acct", [
    NS(balance=10000.0, equity=10000.0, free_margin=10000.0,
       currency="USD", trade_mode=2),
    NS(balance=10000.0, equity=10000.0, free_margin=10000.0,
       currency="USD", trade_mode=1),
    NS(balance=10000.0, equity=10000.0, free_margin=10000.0,
       currency="USD", trade_mode="0"),
    NS(balance=10000.0, equity=10000.0, free_margin=10000.0,
       currency="USD", trade_mode=0, connected=False),
    NS(balance=10000.0, equity=10000.0, free_margin=10000.0,
       currency="USD", trade_mode=0, trade_allowed=False),
    NS(balance=10000.0, equity=10000.0, free_margin=10000.0,
       currency="USD", trade_mode=0, trade_expert=False),
    NS(balance=10000.0, equity=10000.0, free_margin=20000.0,
       currency="USD", trade_mode=0),
    NS(balance=10000.0, equity=10000.0, free_margin=9000.0,
       margin=5000.0, currency="USD", trade_mode=0),
    NS(balance=10000.0, equity=10000.0, free_margin=0.0,
       margin=10000.0, currency="USD", trade_mode=0),
    NS(balance=10000.0, equity=10000.0, free_margin=10000.0,
       margin_free=0.0, currency="USD", trade_mode=0),
    NS(balance=10000.0, equity=10000.0, free_margin=10000.0,
       margin="junk", currency="USD", trade_mode=0),
])
def test_callback_demo_money_proof_refuses(tmp_path, acct):
    ex = _Exec(acct)
    h = _handler(tmp_path, ex)
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert "refused" in out and ex.orders == []


def test_callback_respelled_account_twin_refuses(tmp_path):
    acct = NS(balance=10000.0, equity=10000.0,
              free_margin=10000.0, currency="USD", trade_mode=0)
    acct.__dict__["trade_m0de"] = 2
    ex = _Exec(acct)
    h = _handler(tmp_path, ex)
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert "refused" in out and ex.orders == []


def test_callback_coherent_demo_places(tmp_path):
    ex = _Exec(NS(balance=10000.0, equity=10000.0,
                  free_margin=9000.0, margin=1000.0,
                  currency="USD", trade_mode=0, connected=True,
                  trade_allowed=True, trade_expert=True))
    h = _handler(tmp_path, ex)
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert len(ex.orders) == 1, out


def test_callback_legacy_account_seam_places(tmp_path):
    # Balance-only legacy stub: no demo/money fields reported.
    ex = _Exec(NS(balance=10000.0, currency="USD"))
    h = _handler(tmp_path, ex)
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert len(ex.orders) == 1, out


# --------------------------------------- callback TOCTOU flips
@pytest.mark.parametrize("flip", [
    "real", "equity_collapse", "kill_sibling",
    "pendings_land", "free_collapse", "halt_latch",
])
def test_callback_flip_during_book_read_refuses(
        tmp_path, flip):
    ex = _Exec()
    h = _handler(tmp_path, ex)
    orig = ex.positions

    def positions(symbol=None):
        if flip == "real":
            ex.acct.trade_mode = 2
        elif flip == "equity_collapse":
            ex.acct.equity = ex.acct.free_margin = 8000.0
        elif flip == "kill_sibling":
            (tmp_path / "ki11").write_text("stop")
        elif flip == "pendings_land":
            ex._pendings = [_pend(1), _pend(2), _pend(3)]
        elif flip == "free_collapse":
            ex.acct.free_margin = 0.0
            ex.acct.margin = 10000.0
        elif flip == "halt_latch":
            h.guards.note_equity(8000.0, balance=10000.0)
        return orig(symbol)

    ex.positions = positions
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert "refused" in out and ex.orders == [], flip


# ------------------------------------- gated margin at send
def test_gated_free_margin_disagreement_refuses(tmp_path):
    r = _runner(tmp_path, exec_acct=NS(
        trade_mode=0, login=111, currency="USD",
        balance=10000.0, equity=10000.0, free_margin=0.0,
        margin=10000.0, connected=True))
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []
    assert res.reason_code


@pytest.mark.parametrize("acct", [
    dict(GOOD, free_margin=1.0, margin=9999.0),
    dict(GOOD, free_margin=0.0, margin=10000.0),
    dict(GOOD, free_margin=3.0, margin=9997.0),
])
def test_gated_free_below_required_margin_refuses(
        tmp_path, acct):
    # Broker order_margin for this order is $4 (+buffer).
    r = _runner(tmp_path, acct=acct)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []
    assert "margin" in res.message.lower()


def test_gated_layer_free_zero_refuses(tmp_path):
    r = _runner(tmp_path, acct=dict(
        GOOD, free_margin=0.0, margin=10000.0))
    res = r._place_order_gated(
        r.executor, _req(is_layer=True), is_layer=True)
    assert res.ok is False and r.executor.orders == []


@pytest.mark.parametrize("order_margin", [
    lambda **k: 0.0,
    lambda **k: float("nan"),
    lambda **k: "junk",
    lambda **k: (_ for _ in ()).throw(RuntimeError(SECRET)),
])
def test_gated_unreadable_order_margin_refuses(
        tmp_path, order_margin):
    r = _runner(tmp_path, order_margin=order_margin)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []
    assert SECRET not in res.message


def test_gated_margin_honest_places(tmp_path):
    r = _runner(tmp_path, acct=dict(
        GOOD, free_margin=9000.0, margin=1000.0),
        exec_acct=NS(balance=10000.0, equity=10000.0,
                     free_margin=9000.0, margin=1000.0,
                     currency="USD", trade_mode=0))
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is True and len(r.executor.orders) == 1


def test_gated_no_order_margin_legacy_seam_places(tmp_path):
    r = _runner(tmp_path)
    r.feed = NS(account_state=lambda: dict(GOOD))
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is True and len(r.executor.orders) == 1


# ------------------------------------- gated layer / trade flags
def test_gated_layer_flag_mismatch_at_cap_refuses(tmp_path):
    r = _runner(tmp_path)
    r.executor._positions = [_pos(1), _pos(2), _pos(3)]
    res = r._place_order_gated(
        r.executor, _req(is_layer=False), is_layer=True)
    assert res.ok is False and r.executor.orders == []
    assert res.reason_code == "path.max_positions"


def test_gated_orphan_layer_at_cap_refuses(tmp_path):
    r = _runner(tmp_path)
    r.executor._positions = [_pos(1), _pos(2), _pos(3)]
    res = r._place_order_gated(
        r.executor, _req(is_layer=True), is_layer=True)
    assert res.ok is False and r.executor.orders == []


def test_gated_honest_layer_with_parent_places(tmp_path):
    r = _runner(tmp_path)
    req = OrderRequest(
        symbol="XAUUSD", direction=1, volume=0.04,
        stop_loss=1990.0, entry_ref=2000.0,
        targets=[2020.0], atr=5.0, alert_id="base-alert")
    r.tick_manager.open(ticket=101, request=req,
                        fill_price=2000.0, entry_bar=6,
                        broker_sl=1990.0)
    r.executor._positions = [
        _pos(101, magic=260101), _pos(2), _pos(3)]
    res = r._place_order_gated(
        r.executor, _req(is_layer=True), is_layer=True)
    assert res.ok is True and len(r.executor.orders) == 1


@pytest.mark.parametrize("acct", [
    dict(GOOD, trade_allowed=False),
    dict(GOOD, trade_expert=False),
    dict(GOOD, trade_allowed="yes"),
])
def test_gated_trade_flags_refuse(tmp_path, acct):
    r = _runner(tmp_path, acct=acct)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


# ------------------------------------- gated kill siblings
@pytest.mark.parametrize("name", [
    "KILL.txt.bak", ".KILL", "KILL..txt", "ki11.txt.bak",
])
def test_gated_kill_sibling_dress_refuses(tmp_path, name):
    r = _runner(tmp_path)
    (tmp_path / name).write_text("stop")
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


def test_gated_plain_kill_beside_mt5_kill_refuses(tmp_path):
    r = _runner(tmp_path)
    r.cfg.kill_switch_path = tmp_path / "mt5_KILL"
    r.guards.kill_switch_path = tmp_path / "mt5_KILL"
    (tmp_path / "KILL").write_text("stop")
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


def test_gated_halt_check_flip_during_book_read(tmp_path):
    # Single-pass halt_check (filling retry): a kill sibling
    # created during the broker-book read must still halt.
    r = _runner(tmp_path)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is True
    halt_check = r.executor.halt_check
    orig = r.executor.positions

    def positions(symbol=None):
        (tmp_path / "ki11").write_text("stop")
        return orig(symbol)

    r.executor.positions = positions
    assert halt_check() is True


def test_respelled_stop_attr_beyond_512_refuses(tmp_path):
    r = _runner(tmp_path)
    for i in range(600):
        r.cfg.__dict__[f"filler_{i}"] = i
    r.cfg.__dict__["pau5ed"] = True
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


def test_check_risk_guards_exc_secret_never_journalled(
        tmp_path):
    r = _runner(tmp_path)

    def boom(symbol):
        raise RuntimeError(SECRET)

    r.executor.symbol_spec = boom
    ok = r._check_risk_guards(
        NS(name="fvg_midline"),
        NS(direction=1, entry_ref=2000.0), 0.04, 1990.0,
        dict(GOOD))
    assert ok is False
    assert all(SECRET not in str(n) for n in r.notes)


# --------------------------------------------- startup gate
def _frames():
    now = datetime.now(timezone.utc)
    idx = pd.date_range(now - timedelta(hours=200),
                        periods=200, freq="h", tz="UTC")
    df = pd.DataFrame(
        {"open": 2000.0, "high": 2001.0, "low": 1999.0,
         "close": 2000.0}, index=idx)
    return {"H1": df, "H4": df, "D1": df}


def _gate(tmp_path, ex):
    return run_startup_gate(
        journal_path=tmp_path / "j.jsonl", symbol="XAUUSD",
        magic=260101, executor=ex, frames=_frames())


@pytest.mark.parametrize("positions,pendings", [
    ([_pos(1, "EURUSD"), _pos(2, "GBPUSD"),
      _pos(3, "USDJPY"), _pos(4)], []),
    ([], [_pend(1, "EURUSD"), _pend(2, "GBPUSD"),
          _pend(3, "USDJPY"), _pend(4)]),
    ([_pos(1, "EURUSD"), _pos(2, "GBPUSD")],
     [_pend(3, "USDJPY"), _pend(4)]),
])
def test_startup_foreign_book_counts_cap(
        tmp_path, positions, pendings):
    ex = _Exec(dict(GOOD), positions=positions,
               pendings=pendings)
    verdict = _gate(tmp_path, ex)
    assert verdict.ready is False
    assert "max_positions" in verdict.headline


def test_startup_foreign_book_inside_cap_passes(tmp_path):
    ex = _Exec(dict(GOOD),
               positions=[_pos(1, "EURUSD", sl=1.05,
                               entry=1.10)],
               pendings=[_pend(2, "GBPUSD", sl=1.20,
                               price=1.25)])
    verdict = _gate(tmp_path, ex)
    assert verdict.ready is True, verdict.headline


@pytest.mark.parametrize("acct", [
    {k: v for k, v in GOOD.items()
     if k != "free_margin"} | {"margin": 20000.0},
    dict(GOOD, margin_free=0.0),
    dict(GOOD, trade_allowed=False),
    dict(GOOD, trade_expert=False),
])
def test_startup_demo_money_proof_blocks(tmp_path, acct):
    verdict = _gate(tmp_path, _Exec(acct))
    assert verdict.ready is False


@pytest.mark.parametrize("positions,pendings", [
    ([_pos(1, sl=2100.0)], []),               # long SL above
    ([_pos(1, direction=-1, sl=1900.0)], []),  # short SL below
    ([_pos(1, tp=1900.0)], []),               # long TP below
    ([], [_pend(1, sl=None)]),                # naked pending
    ([], [_pend(1, sl=2100.0)]),              # pending SL wrong
    ([], [_pend(1, direction=0)]),
    ([], [_pend(1, price=-2000.0)]),
])
def test_startup_wrong_side_geometry_blocks(
        tmp_path, positions, pendings):
    ex = _Exec(dict(GOOD), positions=positions,
               pendings=pendings)
    verdict = _gate(tmp_path, ex)
    assert verdict.ready is False


def test_startup_object_twin_beyond_512_blocks(tmp_path):
    acct = NS(balance=10000.0, equity=10000.0,
              free_margin=10000.0, currency="USD",
              trade_mode=0, login=111, connected=True)
    for i in range(600):
        acct.__dict__[f"filler_{i}"] = i
    acct.__dict__["trade_m0de"] = 2
    verdict = _gate(tmp_path, _Exec(acct))
    assert verdict.ready is False


def test_startup_honest_book_passes(tmp_path):
    ex = _Exec(dict(GOOD),
               positions=[_pos(1, magic=260101, tp=2020.0)],
               pendings=[_pend(2, magic=260101)])
    verdict = _gate(tmp_path, ex)
    assert verdict.ready is True, verdict.headline
    assert os.path.exists(tmp_path / "startup_gate")
