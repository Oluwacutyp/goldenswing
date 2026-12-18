"""Risk round9 slice B: runner/startup enforcement, new shapes.

Beyond risk8b (fresh DD at send, identity switch, broker-book
union, streak total, startup pendings): leet/encoded/homoglyph
account keys beside the exact rows; free-margin/margin money
never read at send (incoherent money placed); feed-vs-executor
money disagreement placed on the worse-but-unhalted read; a
flipping is_layer getter read twice counted a committed
pending as zero slots; a dangling-symlink / respelled-sibling
kill switch and respelled pause/halt attributes rode past
dispatch; halt refusal reprs leaked arbitrary secret text;
startup demo proof scanned only 64 dict rows, never object
twins or present-junk money, and never re-proved after the
broker fetch (demo->live flip PASSed); future H1 frames and
separator-respelled clock keys PASSed as feed gaps; broker
row reprs leaked into gate verdicts; no halt re-judge between
filling-mode retries.  BaseException mid-risk-check must
propagate (never a retryable refusal); callback reentrancy
refuses; protection modifies still run halted; a failed
limit never converts to market.
"""
import os
import re
from decimal import Decimal
from types import SimpleNamespace as NS

import pandas as pd
import pytest
from mt5_fakes import FakeMT5

from goldenswing.execution.executor import OrderRequest, OrderResult, Position
from goldenswing.execution.mt5 import MT5Executor
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.execution.risk import gold_spec
from goldenswing.execution.startup_gate import run_startup_gate

PB = NS(name="fvg_midline")
SIG = NS(direction=1, entry_ref=2000.0, invalidation=1990.0,
         atr=5.0, index=5, score=80.0, factors=[])
SECRET = "sk-live-9f8e7d6c5b4a-secret-value"


class _Exec:
    """Strict fake broker: comment alnum+underscore, <=24."""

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
        comment = "GS_" + re.sub(
            r"[^A-Za-z0-9_]", "_", request.alert_id or "")
        assert re.fullmatch(r"[A-Za-z0-9_]{1,24}", comment[:24])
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


def _feed(runner, acct):
    runner.feed = NS(account_state=lambda: acct,
                     order_margin=lambda **k: 1.0)


_GOOD = {"balance": 10000.0, "equity": 10000.0,
         "free_margin": 10000.0, "trade_mode": 0,
         "login": 111, "currency": "USD"}


# -------------------------------------- composed rehearsal
def test_composed_breach_degenerate_recovery_places(tmp_path):
    r = _runner(tmp_path)
    r.guards.note_balance(10000.0)
    _feed(r, dict(_GOOD, equity=8000.0, balance=10000.0,
                  free_margin=8000.0))
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []
    assert res.reason_code == "path.halt"
    assert r.guards.halted is True
    # Genuine recovery noted by tick/check clears (<10% DD).
    r.guards.note_equity(9200.0, balance=9200.0)
    assert r.guards.halted is False
    # Degenerate reads never place on the recovered book:
    # leet twin + incoherent free margin.
    _feed(r, dict(_GOOD, equity=9200.0, balance=9200.0,
                  free_margin=99999.0, equ1ty=100.0))
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []
    # Qualified candidate places exactly once.
    _feed(r, dict(_GOOD, equity=9200.0, balance=9200.0,
                  free_margin=9200.0))
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is True and len(r.executor.orders) == 1


def test_owner_killzone_far_entry_never_clean_take():
    # Killzone SHORT 3719.9/3730.6/3696.2 priced far from the
    # live tick: never a clean TAKE, never sent blind.
    fake = FakeMT5(base_price=3600.0,
                   tick_script=[(3600.0, 3600.24, 0)] * 8)
    res = MT5Executor(fake).place_order(OrderRequest(
        symbol="XAUUSD", direction=-1, volume=0.01,
        stop_loss=3730.6, entry_ref=3719.9,
        take_profit=3696.2, targets=[3696.2], atr=5.0,
        alert_id="killzone"))
    assert res.ok is False
    assert fake.sent == []


def test_owner_manual_short_adoption_sl_survives(tmp_path):
    # Manual SHORT 3700 adverse 3718: adoption SL above the
    # adverse price survives protection, TP below entry.
    r = _runner(tmp_path)
    r._adoption_atr = lambda symbol: 10.0
    manual = Position(ticket=701, symbol="XAUUSD", direction=-1,
                      volume=0.04, entry_price=3700.0, sl=None,
                      tp=None, magic=0, alert_id="")
    assert r._protect_broker_position(manual, 3718.0,
                                      "reconcile") is True
    ticket, sl, tp = r.executor.modifies[-1]
    assert ticket == 701 and sl > 3718.0 and tp < 3700.0


# --------------------------- encoded/leet/homoglyph account rows
@pytest.mark.parametrize("twin", [
    "equ1ty", "ba1ance", "trade_m0de", "l0gin", "c0nnected",
    "fr33_margin", "%65quity", "equity%00",
    "equ\\u0069ty", "εquity", "equitу", "bаlance",
])
def test_respelled_account_twin_at_send_refuses(tmp_path, twin):
    r = _runner(tmp_path)
    acct = dict(_GOOD)
    acct[twin] = 2 if "mode" in twin or "m0de" in twin else 1.0
    _feed(r, acct)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []
    assert res.reason_code


def test_check_risk_guards_leet_twin_refuses(tmp_path):
    r = _runner(tmp_path)
    acct = dict(_GOOD, equ1ty=8000.0)
    assert r._check_risk_guards(PB, SIG, 0.04, 1990.0,
                                acct) is False


# --------------------------------- money coherence at send
@pytest.mark.parametrize("acct", [
    dict(_GOOD, free_margin=-100.0),
    dict(_GOOD, free_margin=20000.0),
    dict(_GOOD, free_margin="10000"),
    dict(_GOOD, free_margin=float("nan")),
    dict(_GOOD, free_margin=Decimal("NaN")),
    dict(_GOOD, margin=5000.0),          # margin+free != equity
    dict(_GOOD, margin=-1.0, free_margin=10001.0),
    dict(_GOOD, margin="junk"),
    dict(_GOOD, equity=10 ** 400),
    dict(_GOOD, equity=Decimal("Infinity")),
])
def test_incoherent_money_at_send_refuses(tmp_path, acct):
    r = _runner(tmp_path)
    _feed(r, acct)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []
    assert res.reason_code


def test_coherent_margin_money_places(tmp_path):
    r = _runner(tmp_path)
    _feed(r, dict(_GOOD, free_margin=9000.0, margin=1000.0))
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is True and len(r.executor.orders) == 1


def test_decimal_dress_breach_latches(tmp_path):
    r = _runner(tmp_path)
    r.guards.note_balance(10000.0)
    _feed(r, dict(_GOOD, equity=Decimal(8000),
                  balance=Decimal(10000),
                  free_margin=Decimal(8000)))
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.guards.halted is True


def test_feed_executor_money_disagreement_refuses(tmp_path):
    r = _runner(tmp_path)
    r.guards.note_balance(10000.0)
    _feed(r, dict(_GOOD))
    r.executor.account_state = lambda: NS(
        trade_mode=0, login=111, currency="USD",
        balance=9200.0, equity=9200.0, free_margin=9200.0,
        connected=True)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []
    assert res.reason_code


def test_money_flip_between_passes_refuses(tmp_path):
    r = _runner(tmp_path)
    r.guards.note_balance(10000.0)
    calls = {"n": 0}

    def acct():
        calls["n"] += 1
        eq = 10000.0 if calls["n"] == 1 else 9200.0
        return dict(_GOOD, equity=eq, balance=eq,
                    free_margin=eq)

    r.feed = NS(account_state=acct, order_margin=lambda **k: 1.0)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


# -------------------------------- flipping getters / aliased book
def test_flipping_is_layer_pending_counts_slot(tmp_path):
    r = _runner(tmp_path)
    _hold(r, ticket=101)
    _hold(r, ticket=102)

    class Flip:
        def __init__(self):
            self.n = 0

        @property
        def is_layer(self):
            self.n += 1
            return self.n % 2 == 0   # False, True, False, ...

    r._pending_orders = {601: Flip()}
    assert r._open_slot_count() == 3
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


def test_generator_book_refuses(tmp_path):
    r = _runner(tmp_path)
    r.executor.positions = lambda symbol=None: (
        p for p in [NS(ticket=501)])
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


def test_aliased_rows_same_ticket_count_once(tmp_path):
    r = _runner(tmp_path)
    row = NS(ticket=501, symbol="XAUUSD", magic=0)
    r.executor._positions = [row, row, row]
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is True and len(r.executor.orders) == 1


@pytest.mark.parametrize("ticket", ["501", 501.0, True,
                                    Decimal(501)])
def test_respelled_ticket_identity_refuses(tmp_path, ticket):
    r = _runner(tmp_path)
    r.executor._positions = [NS(ticket=ticket, symbol="XAUUSD",
                                magic=0)]
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


def test_book_flip_between_passes_refuses(tmp_path):
    r = _runner(tmp_path)
    calls = {"n": 0}

    def positions(symbol=None):
        calls["n"] += 1
        if calls["n"] == 1:
            return []
        return [NS(ticket=500 + i, symbol="XAUUSD", magic=0)
                for i in range(3)]

    r.executor.positions = positions
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


# ------------------------------ pause/kill respellings at dispatch
def test_dangling_kill_symlink_refuses(tmp_path):
    r = _runner(tmp_path)
    os.symlink(tmp_path / "nowhere", tmp_path / "KILL")
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []
    assert res.reason_code == "path.halt"


@pytest.mark.parametrize("name", ["ki11", "KILL ", "kill.txt",
                                  "K1LL"])
def test_respelled_kill_sibling_refuses(tmp_path, name):
    r = _runner(tmp_path)
    (tmp_path / name).write_text("stop")
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


@pytest.mark.parametrize("where,key", [
    ("cfg", "pau5ed"), ("cfg", "Paused"),
    ("runner", "_regime_pau5e"), ("guards", "ha1ted"),
])
def test_respelled_pause_halt_attr_refuses(tmp_path, where, key):
    r = _runner(tmp_path)
    target = {"cfg": r.cfg, "runner": r,
              "guards": r.guards}[where]
    target.__dict__[key] = True if key != "_regime_pau5e" \
        else "paused_new"
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


# --------------------------------------- secret leakage
def test_halt_repr_secret_never_rides_refusal(tmp_path):
    r = _runner(tmp_path)
    r.guards = NS(halted=SECRET, state={},
                  kill_switch_active=lambda: False,
                  note_equity=lambda *a, **k: None,
                  kill_switch_path=tmp_path / "KILL")
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and SECRET not in res.message


def test_junk_money_secret_never_journalled(tmp_path):
    r = _runner(tmp_path)
    acct = dict(_GOOD, equity=SECRET)
    assert r._check_risk_guards(PB, SIG, 0.04, 1990.0,
                                acct) is False
    assert all(SECRET not in note for note in r.notes)


# --------------------------- BaseException / reentrancy
@pytest.mark.parametrize("exc", [KeyboardInterrupt, SystemExit])
def test_baseexception_mid_risk_check_propagates(tmp_path, exc):
    r = _runner(tmp_path)

    def boom():
        raise exc("operator stop")

    r.feed = NS(account_state=boom, order_margin=lambda **k: 1.0)
    with pytest.raises(exc):
        r._place_order_gated(r.executor, _req())
    assert r.executor.orders == []


def test_baseexception_in_note_equity_propagates(tmp_path):
    r = _runner(tmp_path)
    r.guards.note_balance(10000.0)

    def boom(*a, **k):
        raise KeyboardInterrupt

    r.guards.note_equity = boom
    with pytest.raises(KeyboardInterrupt):
        r._place_order_gated(r.executor, _req())
    assert r.executor.orders == []


def test_baseexception_in_check_risk_guards_propagates(tmp_path):
    r = _runner(tmp_path)

    def boom(symbol):
        raise KeyboardInterrupt

    r.executor.symbol_spec = boom
    with pytest.raises(KeyboardInterrupt):
        r._check_risk_guards(PB, SIG, 0.04, 1990.0, dict(_GOOD))


def test_callback_reentrancy_refuses_inner(tmp_path):
    r = _runner(tmp_path)
    inner = []

    def acct():
        if not inner:
            inner.append(r._place_order_gated(r.executor, _req(
                alert_id="inner")))
        return dict(_GOOD)

    r.feed = NS(account_state=acct, order_margin=lambda **k: 1.0)
    res = r._place_order_gated(r.executor, _req())
    assert inner and inner[0].ok is False
    assert inner[0].reason_code == "order.duplicate_inflight"
    assert res.ok is True and len(r.executor.orders) == 1


def test_mirror_magic_has_no_authority(tmp_path):
    r = _runner(tmp_path)
    res = r._place_order_gated(
        r.executor, _req(magic=8858363750))
    assert res.ok is False and r.executor.orders == []


# ------------------------------------------- startup gate
def _gate(tmp_path, positions=(), pendings=(), frames=None,
          executor=None, journal_text=None):
    journal = tmp_path / "j.jsonl"
    journal.write_text(journal_text if journal_text is not None
                       else '{"type": "close", "ticket": 777}\n')
    if executor is None:
        executor = NS(
            positions=lambda symbol=None: list(positions),
            pending_orders=lambda symbol=None: list(pendings))
    return run_startup_gate(
        journal_path=journal, symbol="XAUUSD", magic=260101,
        executor=executor, frames={} if frames is None else frames)


def _frame(last, close=2000.0):
    idx = pd.DatetimeIndex([last], tz="UTC")
    return pd.DataFrame({"close": [close]}, index=idx)


def test_startup_demo_twin_beyond_64_rows_blocks(tmp_path):
    acct = {f"field_{i}": i for i in range(70)}
    acct.update({"trade_mode": 0, "trade_m0de": 2})
    # exact row first, twin buried past the old 64-row scan
    acct = {"trade_mode": 0, **acct}
    executor = NS(positions=lambda symbol=None: [],
                  pending_orders=lambda symbol=None: [],
                  account_state=lambda: acct)
    assert _gate(tmp_path, executor=executor).ready is False


def test_startup_demo_object_twin_blocks(tmp_path):
    acct = NS(trade_mode=0, login=111, connected=True)
    acct.__dict__["trade_m0de"] = 2
    executor = NS(positions=lambda symbol=None: [],
                  pending_orders=lambda symbol=None: [],
                  account_state=lambda: acct)
    assert _gate(tmp_path, executor=executor).ready is False


@pytest.mark.parametrize("acct", [
    {"trade_mode": 0, "login": 111, "equity": "junk"},
    {"trade_mode": 0, "login": 111, "equity": -5.0,
     "balance": 10000.0},
    {"trade_mode": 0, "login": 111, "equity": 10000.0,
     "balance": 10000.0, "free_margin": 20000.0},
    {"trade_mode": 0, "login": 111, "equity": 10 ** 400},
    {"trade_mode": 0, "login": 111, "equ1ty": 8000.0},
])
def test_startup_present_junk_money_blocks(tmp_path, acct):
    executor = NS(positions=lambda symbol=None: [],
                  pending_orders=lambda symbol=None: [],
                  account_state=lambda: acct)
    assert _gate(tmp_path, executor=executor).ready is False


def test_startup_demo_flip_after_fetch_blocks(tmp_path):
    calls = {"n": 0}

    def acct():
        calls["n"] += 1
        if calls["n"] == 1:
            return NS(trade_mode=0, login=111, connected=True)
        return NS(trade_mode=2, login=222, connected=True)

    executor = NS(positions=lambda symbol=None: [],
                  pending_orders=lambda symbol=None: [],
                  account_state=acct)
    assert _gate(tmp_path, executor=executor).ready is False


def test_startup_login_flip_after_fetch_blocks(tmp_path):
    calls = {"n": 0}

    def acct():
        calls["n"] += 1
        return NS(trade_mode=0, connected=True,
                  login=111 if calls["n"] == 1 else 222)

    executor = NS(positions=lambda symbol=None: [],
                  pending_orders=lambda symbol=None: [],
                  account_state=acct)
    assert _gate(tmp_path, executor=executor).ready is False


def test_startup_future_h1_frame_blocks(tmp_path):
    future = pd.Timestamp.now(tz="UTC") + pd.Timedelta(days=2)
    frame = _frame(future)
    before = frame.copy(deep=True)
    verdict = _gate(tmp_path, frames={"H1": frame})
    assert verdict.ready is False
    pd.testing.assert_frame_equal(frame, before)


@pytest.mark.parametrize("key", ["h_1", "H-1", "d.1", "h 4"])
def test_startup_respelled_clock_key_blocks(tmp_path, key):
    past = pd.Timestamp.now(tz="UTC") - pd.Timedelta(hours=2)
    verdict = _gate(tmp_path, frames={key: _frame(past)})
    assert verdict.ready is False


def test_startup_broker_row_secret_never_in_verdict(tmp_path):
    verdict = _gate(tmp_path, positions=[NS(
        ticket=777, symbol="XAUUSD", magic=SECRET, volume=0.04)])
    assert verdict.ready is False
    assert SECRET not in verdict.headline
    assert SECRET not in (verdict.block_reason or "")
    assert all(SECRET not in line for line in verdict.lines)


def test_startup_generator_book_blocks(tmp_path):
    executor = NS(
        positions=lambda symbol=None: (p for p in []),
        pending_orders=lambda symbol=None: [])
    assert _gate(tmp_path, executor=executor).ready is False


def test_startup_baseexception_propagates(tmp_path):
    def boom():
        raise KeyboardInterrupt

    executor = NS(positions=lambda symbol=None: [],
                  pending_orders=lambda symbol=None: [],
                  account_state=boom)
    with pytest.raises(KeyboardInterrupt):
        _gate(tmp_path, executor=executor)


# ------------------------------ halt between filling retries
def test_halt_latching_between_filling_retries_refuses():
    fake = FakeMT5()
    state = {"halted": False, "sends": 0}
    orig_send = fake.order_send

    def order_send(request):
        state["sends"] += 1
        fake.sent.append(dict(request))
        state["halted"] = True     # sibling close latches halt
        return NS(retcode=10030, order=0, deal=0, price=0.0,
                  volume=0.0, comment="invalid fill")

    fake.order_send = order_send
    executor = MT5Executor(fake)
    executor.halt_check = lambda: state["halted"]
    res = executor.place_order(OrderRequest(
        symbol="XAUUSD", direction=1, volume=0.01,
        stop_loss=1990.0, entry_ref=2000.0,
        take_profit=2020.0, targets=[2020.0], atr=5.0,
        alert_id="retry"))
    assert res.ok is False
    assert state["sends"] == 1
    assert res.reason_code == "order.halt"
    assert orig_send is not None


def test_runner_wires_halt_check_into_executor(tmp_path):
    r = _runner(tmp_path)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is True
    hook = getattr(r.executor, "halt_check", None)
    assert callable(hook) and hook() is False
    r.guards.note_balance(10000.0)
    r.guards.record_outcome(-2000.0, 8000.0, equity=8000.0)
    assert r.guards.halted is True
    assert hook() is True


# --------------------------------------------------------- pins
def test_protection_modify_still_runs_while_halted(tmp_path):
    r = _runner(tmp_path)
    r.guards.note_balance(10000.0)
    r.guards.record_outcome(-2000.0, 8000.0, equity=8000.0)
    r.cfg.paused = True
    r._adoption_atr = lambda symbol: 5.0
    naked = Position(ticket=701, symbol="XAUUSD", direction=1,
                     volume=0.04, entry_price=2000.0, sl=None,
                     tp=None, magic=0, alert_id="")
    assert r._protect_broker_position(naked, 2000.0,
                                      "reconcile") is True
    assert r.executor.modifies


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
