"""Risk round11 slice B: runner/startup/callback send-gate.

New dress beyond risk10b: plain-English synonym / plural /
compound / reversed / small-caps account-field twins beside
a proven-demo row (is_demo=False, can_trade=False,
trade_modes=2, account_trade_mode=2, edom_edart=2, bytes
keys, class-attribute twins) placed at every send boundary;
Decimal/Fraction hair trade_mode (1e-400) floated to 0 and
proved demo; foreign-currency money (JPY scale) judged as
USD; kill-file synonyms (STOP/HALT/PAUSE/KILLS/LLIK/
kill_switch/emergency_stop/small-caps) beside the guards'
KILL placed, and a plain STOP buried past the 8192-entry
scan bound evaded; account/book/open-risk flips during the
LAST callback/gated/startup reads placed/PASSed on the
stale snapshot; callback positions rode free of unstopped
and exposure accounting (naked/wrong-side/5-lot manual
position, open_risk lying flat); a layer exemption needed
only a tracked parent, not one held in the broker book;
secret synonyms/plurals/compounds/reversed/small-caps/
encoded labels leaked through callback refusal, startup
verdict and runner decision/exception text.  Honest names
(margin_level, a "Real Trader" account name, stop_loss
notes, token_count) must keep placing — scrubbers and
vocabulary gates must not eat them.
"""
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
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

SECRET = "Ab3" + "xY9" + "kQ7" + "mZ2" + "pL8" + "wR4" + "tN6" + "vC1"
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
         direction=1, entry=2000.0, volume=0.04):
    return Position(ticket=ticket, symbol=symbol,
                    direction=direction, volume=volume,
                    entry_price=entry, sl=sl, tp=None,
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


def _acct_obj(**extra):
    acct = NS(balance=10000.0, equity=10000.0,
              free_margin=10000.0, currency="USD",
              trade_mode=0, login=111)
    for key, value in extra.items():
        acct.__dict__[key] = value
    return acct


# --------------------------------------- composed rehearsal
def test_composed_gated_cap_kill_halt_layer(tmp_path):
    r = _runner(tmp_path)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is True and len(r.executor.orders) == 1
    # Manual position + pendings fill the cap: named refusal.
    r.executor._positions = [_pos(1)]
    r.executor._pendings = [_pend(2), _pend(3)]
    res = r._place_order_gated(
        r.executor, _req(alert_id="MT5-fvg_midline-2"))
    assert res.ok is False and len(r.executor.orders) == 1
    assert res.reason_code == "path.max_positions"
    # Book clears, synonym kill file stops the next send.
    r.executor._positions = []
    r.executor._pendings = []
    (tmp_path / "STOP").write_text("owner stop")
    res = r._place_order_gated(
        r.executor, _req(alert_id="MT5-fvg_midline-3"))
    assert res.ok is False and len(r.executor.orders) == 1
    assert "kill" in res.message.lower()
    (tmp_path / "STOP").unlink()
    # Latched halt refuses named; honest flow resumes after.
    r.guards.note_balance(10000.0)
    r.guards.note_equity(8000.0, balance=10000.0)
    assert r.guards.halted is True
    res = r._place_order_gated(
        r.executor, _req(alert_id="MT5-fvg_midline-4"))
    assert res.ok is False and len(r.executor.orders) == 1
    assert res.reason_code == "path.halt"


def test_composed_callback_honest_retry_narration(tmp_path):
    # Battery73: own retry narration must not flip DONE.
    ex = _Exec()
    orig_place = ex.place_order

    def place(request):
        result = orig_place(request)
        result.message = "retry 1 failed, retry 2 filled DONE"
        return result

    ex.place_order = place
    h = _handler(tmp_path, ex)
    out = h.handle(AlertAction.EXECUTE, _alert("R1"))
    assert len(ex.orders) == 1 and "EXECUTE" in out
    h.handle(AlertAction.EXECUTE, _alert("R1"))
    assert len(ex.orders) == 1


# --------------------------------- callback vocabulary proof
@pytest.mark.parametrize("extra", [
    {"is_demo": False}, {"demo": False},
    {"account_type": "real"}, {"account_mode": "live"},
    {"mode": "real"}, {"can_trade": False},
    {"trading_allowed": False}, {"trade_enabled": False},
    {"trading_disabled": True}, {"online": False},
    {"is_connected": False}, {"disconnected": True},
    {"real": True}, {"is_real": True}, {"live": True},
    {"available_margin": 0.0},
])
def test_callback_synonym_account_refuses(tmp_path, extra):
    ex = _Exec(_acct_obj(**extra))
    h = _handler(tmp_path, ex)
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert "refused" in out and ex.orders == []


@pytest.mark.parametrize("key", [
    "trade_modes", "account_trade_mode", "mt5_trade_mode",
    "edom_edart", "ᴛʀᴀᴅᴇ_ᴍᴏᴅᴇ", "balances", "equitys",
])
def test_callback_twin_dress_refuses(tmp_path, key):
    ex = _Exec(_acct_obj(**{key: 2}))
    h = _handler(tmp_path, ex)
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert "refused" in out and ex.orders == []


def test_callback_bytes_key_and_class_twin_refuse(tmp_path):
    ex = _Exec({**GOOD, b"trade_mode": 2})
    h = _handler(tmp_path, ex)
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert "refused" in out and ex.orders == []

    class Acct:
        trade_m0de = 2

    acct = Acct()
    acct.__dict__.update(balance=10000.0, equity=10000.0,
                         free_margin=10000.0, currency="USD",
                         trade_mode=0)
    ex = _Exec(acct)
    h = _handler(tmp_path, ex)
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert "refused" in out and ex.orders == []


@pytest.mark.parametrize("mode", [
    Decimal("1e-400"), Fraction(1, 10 ** 400),
    Decimal("0.00000000000000001"),
])
def test_callback_mode_hair_never_proves_demo(tmp_path, mode):
    ex = _Exec(_acct_obj(trade_mode=mode))
    h = _handler(tmp_path, ex)
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert "refused" in out and ex.orders == []


def test_callback_honest_account_dress_places(tmp_path):
    # Exact Decimal 0, lowercase usd, honest broker fields
    # and an honest "Real Trader" name keep placing.
    ex = _Exec(_acct_obj(
        trade_mode=Decimal(0), currency="usd",
        margin_level=0.0, name="Real Trader",
        server="Exness-MT5Trial9", company="Real Brokers",
        is_demo=True, can_trade=True, online=True))
    h = _handler(tmp_path, ex)
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert len(ex.orders) == 1, out


@pytest.mark.parametrize("currency", ["JPY", "EUR", "NGN", b"USD"])
def test_callback_foreign_currency_refuses(tmp_path, currency):
    ex = _Exec(_acct_obj(currency=currency))
    h = _handler(tmp_path, ex)
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert "refused" in out and ex.orders == []


# --------------------------------------- callback kill files
@pytest.mark.parametrize("name", [
    "STOP", "HALT", "PAUSE", "KILLS", "LLIK", "kill_switch",
    "killswitch", "emergency_stop", "stop_trading",
    "do_not_trade", "ᴋɪʟʟ", "STOP.txt", ".halt",
])
def test_callback_kill_synonym_file_refuses(tmp_path, name):
    ex = _Exec()
    h = _handler(tmp_path, ex)
    (tmp_path / name).write_text("stop")
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert "refused" in out and ex.orders == []


@pytest.mark.parametrize("name", [
    "stop_loss_notes.txt", "halt_history.json",
    "pause_state.json", "killzone_map.json",
])
def test_callback_honest_files_place(tmp_path, name):
    ex = _Exec()
    h = _handler(tmp_path, ex)
    (tmp_path / name).write_text("notes")
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert len(ex.orders) == 1, out


# -------------------------------------- callback TOCTOU/book
def test_callback_flip_during_fresh_book_refuses(tmp_path):
    ex = _Exec()
    h = _handler(tmp_path, ex)
    orig = ex.positions
    calls = [0]

    def positions(symbol=None):
        calls[0] += 1
        if calls[0] == 2:
            ex.acct.trade_mode = 2
        return orig(symbol)

    ex.positions = positions
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert "refused" in out and ex.orders == []


def test_callback_open_risk_flip_during_book_refuses(tmp_path):
    ex = _Exec()
    h = _handler(tmp_path, ex)
    orig = ex.positions

    def positions(symbol=None):
        ex.open_risk = lambda spec: (9000.0, 0)
        return orig(symbol)

    ex.positions = positions
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert "refused" in out and ex.orders == []


@pytest.mark.parametrize("positions", [
    [_pos(1, sl=None)],
    [_pos(1, sl=2100.0)],
    [_pos(1, direction=0)],
    [_pos(1, "EURUSD", sl=None, entry=1.10)],
    [_pos(1, sl=1900.0, volume=5.0)],
    [_pos(1, symbol="")],
])
def test_callback_position_geometry_risk_refuses(
        tmp_path, positions):
    # open_risk lies flat (0, 0) in every case.
    ex = _Exec(positions=positions)
    h = _handler(tmp_path, ex)
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert "refused" in out and ex.orders == []


def test_callback_honest_position_places(tmp_path):
    ex = _Exec(positions=[_pos(1, magic=260101)])
    h = _handler(tmp_path, ex)
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert len(ex.orders) == 1, out


# -------------------------------------- callback secret dress
@pytest.mark.parametrize("dress", [
    "passwords: {s}", "pass phrase is {s}",
    "seed phrase: {s}", "private key: {s}",
    "credentials are {s}", "secret_key_value={s}",
    "drowssap={s}", "ᴛᴏᴋᴇɴ={s}",
    "%74%6f%6b%65%6e%3d{s}", "%2574%256f%256b%2565%256e%253d{s}",
])
def test_callback_secret_dress_never_rides_refusal(
        tmp_path, dress):
    ex = _Exec()
    ex.place_order = lambda request: OrderResult(
        False, message=dress.format(s=SECRET))
    h = _handler(tmp_path, ex)
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert SECRET not in out
    assert all(SECRET not in str(n) for n in h.journal.notes)


def test_callback_honest_names_survive_refusal(tmp_path):
    ex = _Exec()
    h = _handler(tmp_path, ex)
    h.guards.check_new_trade = lambda **kw: NS(
        allowed=False,
        reason="token_count=3 playbook secret_sauce_v2 "
               "ticket 9001 price 2000.15")
    out = h.handle(AlertAction.EXECUTE, _alert())
    assert "token_count=3" in out
    assert "secret_sauce_v2" in out


# ------------------------------------- gated vocabulary proof
@pytest.mark.parametrize("extra", [
    {"is_demo": False}, {"can_trade": False},
    {"online": False}, {"disconnected": True},
    {"account_type": "real"}, {"trade_modes": 2},
    {"account_trade_mode": 2}, {"edom_edart": 2},
    {"ᴛʀᴀᴅᴇ_ᴍᴏᴅᴇ": 2}, {"available_margin": 0.0},
])
def test_gated_synonym_twin_dict_refuses(tmp_path, extra):
    r = _runner(tmp_path, acct=dict(GOOD, **extra))
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


@pytest.mark.parametrize("extra", [
    {"trade_m0de": 2}, {"is_demo": False},
    {"can_trade": False}, {"trade_modes": 2},
])
def test_gated_exec_object_twin_synonym_refuses(
        tmp_path, extra):
    r = _runner(tmp_path, exec_acct=_acct_obj(**extra))
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


def test_gated_mode_hair_and_currency_refuse(tmp_path):
    r = _runner(tmp_path, acct=dict(
        GOOD, trade_mode=Decimal("1e-400")))
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []
    r = _runner(
        tmp_path, acct=dict(GOOD, currency="JPY"),
        exec_acct=_acct_obj(currency="JPY"))
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


def test_gated_honest_account_dress_places(tmp_path):
    r = _runner(
        tmp_path,
        acct=dict(GOOD, margin_level=0.0, margin_mode=2,
                  name="Real Trader",
                  server="Exness-MT5Trial9", is_demo=True,
                  can_trade=True, online=True),
        exec_acct=_acct_obj(margin_level=0.0,
                            name="Real Trader", is_demo=True))
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is True and len(r.executor.orders) == 1


# ------------------------------------------ gated kill files
@pytest.mark.parametrize("name", [
    "STOP", "HALT", "PAUSE", "KILLS", "LLIK", "kill_switch",
    "emergency_stop", "ᴋɪʟʟ",
])
def test_gated_kill_synonym_file_refuses(tmp_path, name):
    r = _runner(tmp_path)
    (tmp_path / name).write_text("stop")
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


def test_gated_honest_files_place(tmp_path):
    r = _runner(tmp_path)
    for name in ("stop_loss_notes.txt", "halt_history.json",
                 "pause_state.json", "killzone_map.json"):
        (tmp_path / name).write_text("notes")
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is True and len(r.executor.orders) == 1


def test_gated_kill_synonym_past_scan_bound_refuses(tmp_path):
    # Risk10b residual: a sibling buried past the 8192-entry
    # scan bound evaded.  Plain dress is probed by name.
    r = _runner(tmp_path)
    for i in range(8300):
        (tmp_path / f"filler_{i:05d}.log").write_text("x")
    (tmp_path / "STOP").write_text("stop")
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


# ----------------------------------------- gated TOCTOU flips
def test_gated_flip_during_second_book_read_refuses(tmp_path):
    r = _runner(tmp_path)
    orig = r.executor.positions
    calls = [0]

    def positions(symbol=None):
        calls[0] += 1
        if calls[0] == 3:
            r.feed.account_state = lambda: dict(
                GOOD, trade_mode=2)
            r.executor.acct.trade_mode = 2
        return orig(symbol)

    r.executor.positions = positions
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


def test_gated_flip_during_second_margin_read_refuses(tmp_path):
    r = _runner(tmp_path)
    calls = [0]

    def order_margin(**kwargs):
        calls[0] += 1
        if calls[0] == 2:
            r.feed.account_state = lambda: dict(
                GOOD, free_margin=0.0, margin=10000.0)
        return 4.0

    r.feed.order_margin = order_margin
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


def test_gated_halt_check_flip_during_book_refuses(tmp_path):
    r = _runner(tmp_path)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is True
    halt_check = r.executor.halt_check
    orig = r.executor.positions

    def positions(symbol=None):
        r.feed.account_state = lambda: dict(GOOD, trade_mode=2)
        r.executor.acct.trade_mode = 2
        return orig(symbol)

    r.executor.positions = positions
    assert halt_check() is True


# ------------------------------------ gated book/layer geometry
@pytest.mark.parametrize("positions,pendings", [
    ([_pos(1, sl=None)], []),
    ([_pos(1, sl=2100.0)], []),
    ([], [_pend(1, sl=None)]),
    ([], [_pend(1, sl=2100.0)]),
])
def test_gated_naked_book_refuses(tmp_path, positions, pendings):
    r = _runner(tmp_path)
    r.executor._positions = positions
    r.executor._pendings = pendings
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


def test_gated_layer_parent_must_be_in_broker_book(tmp_path):
    r = _runner(tmp_path)
    base = OrderRequest(
        symbol="XAUUSD", direction=1, volume=0.04,
        stop_loss=1990.0, entry_ref=2000.0,
        targets=[2020.0], atr=5.0, alert_id="base-alert")
    r.tick_manager.open(ticket=101, request=base,
                        fill_price=2000.0, entry_bar=6,
                        broker_sl=1990.0)
    # Tracked parent is gone from the broker book; three
    # manual positions fill the cap.
    r.executor._positions = [_pos(2), _pos(3), _pos(4)]
    res = r._place_order_gated(
        r.executor, _req(is_layer=True), is_layer=True)
    assert res.ok is False and r.executor.orders == []
    assert res.reason_code == "path.max_positions"
    # Parent held in the broker book: layer places.
    r.executor._positions = [
        _pos(101, magic=260101), _pos(3), _pos(4)]
    res = r._place_order_gated(
        r.executor, _req(is_layer=True), is_layer=True)
    assert res.ok is True and len(r.executor.orders) == 1


# ---------------------------------------- gated secret dress
def test_gated_block_text_secret_dress_redacted(tmp_path):
    r = _runner(tmp_path)
    r._startup_gate_block = f"passwords: {SECRET}"
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and SECRET not in res.message
    r._startup_gate_block = None
    r._risk_outcome_unbooked = f"seed phrase: {SECRET}"
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and SECRET not in res.message


def test_check_risk_guards_reason_secret_redacted(tmp_path):
    r = _runner(tmp_path)
    r.guards.check_new_trade = lambda **kw: NS(
        allowed=False, reason=f"credentials are {SECRET}")
    ok = r._check_risk_guards(
        NS(name="fvg_midline"),
        NS(direction=1, entry_ref=2000.0), 0.04, 1990.0,
        dict(GOOD))
    assert ok is False
    assert all(SECRET not in str(n) for n in r.notes)


def test_decision_solvency_secret_dress_redacted(tmp_path):
    r = _runner(tmp_path)

    def boom(**kwargs):
        raise RuntimeError(f"private key: {SECRET}")

    r.guards.check_new_trade = boom
    ok, reason = r._decision_solvency(
        NS(name="fvg_midline"),
        NS(direction=1, entry_ref=2000.0,
           invalidation=1990.0, atr=5.0))
    assert ok is False and SECRET not in reason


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


@pytest.mark.parametrize("extra", [
    {"can_trade": False}, {"online": False},
    {"disconnected": True}, {"real": True},
    {"is_real": True}, {"account_mode": "real"},
    {"mode": "real"}, {"trade_modes": 2},
    {"account_trade_mode": 2}, {"edom_edart": 2},
    {"ᴛʀᴀᴅᴇ_ᴍᴏᴅᴇ": 2}, {"currency": "JPY"},
    {"available_margin": 0.0},
])
def test_startup_synonym_twin_blocks(tmp_path, extra):
    verdict = _gate(tmp_path, _Exec(dict(GOOD, **extra)))
    assert verdict.ready is False


def test_startup_bytes_twin_blocks(tmp_path):
    verdict = _gate(tmp_path, _Exec({**GOOD, b"trade_mode": 2}))
    assert verdict.ready is False


def test_startup_honest_dress_passes(tmp_path):
    verdict = _gate(tmp_path, _Exec(dict(
        GOOD, margin_level=0.0, margin_mode=2,
        name="Real Trader",
        server="Exness-MT5Trial9", company="Real Brokers",
        is_demo=True, can_trade=True, online=True)))
    assert verdict.ready is True, verdict.headline
    assert os.path.exists(tmp_path / "startup_gate")


def test_startup_book_fills_during_pending_fetch_blocks(
        tmp_path):
    ex = _Exec(dict(GOOD))
    orig = ex.pending_orders

    def pendings(symbol=None):
        ex._positions = [_pos(1), _pos(2), _pos(3), _pos(4)]
        return orig(symbol)

    ex.pending_orders = pendings
    verdict = _gate(tmp_path, ex)
    assert verdict.ready is False


def test_startup_book_fills_during_reproof_blocks(tmp_path):
    ex = _Exec(dict(GOOD))
    orig = ex.account_state
    calls = [0]

    def account_state():
        calls[0] += 1
        if calls[0] == 2:
            ex._positions = [_pos(1), _pos(2), _pos(3),
                             _pos(4)]
        return orig()

    ex.account_state = account_state
    verdict = _gate(tmp_path, ex)
    assert verdict.ready is False


def test_startup_row_twin_blocks(tmp_path):
    row = NS(ticket=1, symbol="XAUUSD", magic=260101,
             volume=0.04, direction=1, entry_price=2000.0,
             sl=1990.0, tp=None)
    row.__dict__["s1"] = None
    verdict = _gate(tmp_path, _Exec(dict(GOOD),
                                    positions=[row]))
    assert verdict.ready is False


def test_startup_secret_dress_never_rides_verdict(tmp_path):
    ex = _Exec(dict(GOOD))

    def account_state():
        raise RuntimeError(f"passwords: {SECRET}")

    ex.account_state = account_state
    verdict = _gate(tmp_path, ex)
    assert verdict.ready is False
    assert SECRET not in verdict.headline
    assert all(SECRET not in line for line in verdict.lines)
    assert SECRET not in (verdict.block_reason or "")
