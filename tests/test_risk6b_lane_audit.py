"""Risk round6 slice B audit: runner halt enforcement.

A halted / corrupt / unknown risk state must never place, layer or
re-arm; recovery/reset must be genuine.  Degenerate shapes beyond
rounds 1-5 at the RUNNER seams (risk.py is slice A): halt latching
between guard validation and broker send (incl. the ladder rung,
which never re-asks the guards), demo re-check reading a raising /
junk / respelled account as "no report", lying account dicts whose
get() mints equity, lying book containers reading an unstopped
book as free, close outcomes dropped when the account read is
junk (the 6th loss never trips the streak), startup preflight
clearing a latch on a lying equity, /health vitals reading junk
as healthy, and respelled journal closes evading the startup
gate's tail scan.
"""
import json
from types import SimpleNamespace as NS

import pytest

from goldenswing.execution.executor import OrderRequest, OrderResult, Position
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.execution.risk import RiskConfig, RiskGuards, gold_spec
from goldenswing.execution.runner import LiveRunner, _LiveManager
from goldenswing.execution.startup_gate import _scan_journal_tail, run_startup_gate

PB = NS(name="fvg_midline")
SIG = NS(direction=1, entry_ref=2000.0, invalidation=1990.0,
         atr=5.0, index=5, score=80.0, factors=[])


class EvilDict(dict):
    """Stored rows differ; get/contains/iter lie with a script."""

    def __init__(self, stored, fake):
        super().__init__(stored)
        self._fake = fake

    def get(self, key, default=None):
        return self._fake.get(key, default)

    def __contains__(self, key):
        return key in self._fake

    def __iter__(self):
        return iter(self._fake)

    def keys(self):
        return dict.keys(self._fake)

    def items(self):
        return self._fake.items()

    def values(self):
        return self._fake.values()


class EvilFloat(float):
    """Stored value differs; __float__ claims another."""

    def __new__(cls, stored, claimed):
        obj = super().__new__(cls, stored)
        obj._claimed = claimed
        return obj

    def __float__(self):
        return self._claimed


class EvilList(list):
    def __iter__(self):
        return iter(())

    def __len__(self):
        return 0


class _Exec:
    def __init__(self):
        self.orders = []
        self._positions = []
        self._ticket = 9000

    def symbol_spec(self, symbol):
        return gold_spec()

    def positions(self, symbol=None):
        return list(self._positions)

    def place_order(self, request):
        self._ticket += 1
        self.orders.append(request)
        return OrderResult(True, ticket=self._ticket,
                           price=request.entry_ref or 2000.0,
                           volume=request.volume)

    def close_position(self, ticket, volume=None):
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


def _latch_drawdown(runner):
    runner.guards.note_balance(10000.0)
    runner.guards.record_outcome(-2000.0, 8000.0, equity=8000.0)
    assert runner.guards.halted is True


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


# ------------------------------------------------- B1 send-time halt
def test_b1_halt_latched_after_validation_refuses_at_send(tmp_path):
    r = _runner(tmp_path)
    acct = {"balance": 10000.0, "equity": 10000.0,
            "free_margin": 10000.0, "trade_mode": 0}
    assert r._check_risk_guards(PB, SIG, 0.04, 1990.0, acct) is True
    _latch_drawdown(r)          # breach lands before dispatch
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []
    assert "halt" in (res.reason_code or "") \
        or "halt" in res.message.lower()


def test_b1_kill_switch_after_validation_refuses_at_send(tmp_path):
    r = _runner(tmp_path)
    (tmp_path / "KILL").write_text("stop", encoding="utf-8")
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


@pytest.mark.parametrize("halted", ["false", 0, None, "", 1])
def test_b1_junk_halted_read_refuses_at_send(tmp_path, halted):
    r = _runner(tmp_path)
    r.guards = NS(halted=halted,
                  kill_switch_active=lambda: False)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


def test_b1_raising_or_absent_guards_refuse_at_send(tmp_path):
    r = _runner(tmp_path)

    class Raising:
        @property
        def halted(self):
            raise RuntimeError("state corrupt")

        def kill_switch_active(self):
            return False
    r.guards = Raising()
    assert r._place_order_gated(r.executor, _req()).ok is False
    del r.guards
    assert r._place_order_gated(r.executor, _req()).ok is False
    assert r.executor.orders == []


def test_b1_honest_unhalted_still_sends(tmp_path):
    r = _runner(tmp_path)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is True and len(r.executor.orders) == 1


# ------------------------------------------- B2 demo re-check at send
@pytest.mark.parametrize("acct", [
    ["junk"], "junk", None, 42,
    {"Trade_Mode": 2},                       # respelled real mode
    {"trade_mode": 0, "Trade_Mode": 2},      # ambiguous rows
    {"trade_mode": 0, "trade\u200b_mode": 2},
    {"ｔｒａｄｅ＿ｍｏｄｅ": 2},            # fullwidth respelling
])
def test_b2_junk_or_respelled_demo_read_refuses(tmp_path, acct):
    r = _runner(tmp_path)
    r.feed = NS(account_state=lambda: acct)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


def test_b2_raising_demo_read_refuses(tmp_path):
    r = _runner(tmp_path)

    def boom():
        raise RuntimeError("terminal gone")
    r.feed = NS(account_state=boom)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []
    # Executor side raising is equally unknown, never a pass.
    r2 = _runner(tmp_path / "b")
    ex = _Exec()
    ex.account_state = boom
    res2 = r2._place_order_gated(ex, _req())
    assert res2.ok is False and ex.orders == []


def test_b2_absent_mode_report_refuses_unknown_account(tmp_path):
    # Exec8c supersedes the old acceptance/paper shape: a
    # mode-less account read is UNKNOWN, not "no report" —
    # startup authority does not carry to broker send.  Unknown
    # account refuses; only a proven demo read sends.
    r = _runner(tmp_path)
    r.feed = NS(account_state=lambda: {"equity": 10000.0,
                                       "balance": 10000.0})
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []
    assert res.reason_code == "path.demo_gate"


# -------------------------------------- B3 lying account dict reads
def test_b3_lying_acct_dict_cannot_mint_equity_past_halt(tmp_path):
    r = _runner(tmp_path)
    r.guards.note_balance(10000.0)       # day anchor
    acct = EvilDict(
        {"balance": 8000.0, "equity": 8000.0,
         "free_margin": 8000.0, "trade_mode": 0},
        {"balance": 10000.0, "equity": 10000.0,
         "free_margin": 10000.0, "trade_mode": 0})
    assert r._check_risk_guards(PB, SIG, 0.04, 1990.0, acct) is False
    assert r.guards.halted is True       # real breach observed


@pytest.mark.parametrize("acct", [
    {"balance": 10000.0, "equity": 10000.0, "Equity": 8000.0},
    {"balance": 10000.0, "equity": 10000.0,
     "bal\u200bance": 8000.0},
    {"balance": 10000.0, "equity": 10000.0,
     "free_margin": 10000.0, "Free_Margin": 0.0},
])
def test_b3_respelled_acct_keys_refuse(tmp_path, acct):
    r = _runner(tmp_path)
    assert r._check_risk_guards(PB, SIG, 0.04, 1990.0, acct) is False


def test_b3_decision_solvency_lying_acct_refuses(tmp_path):
    r = _runner(tmp_path)
    r.guards.note_balance(10000.0)
    acct = EvilDict(
        {"balance": 8000.0, "equity": 8000.0,
         "free_margin": 8000.0},
        {"balance": 10000.0, "equity": 10000.0,
         "free_margin": 10000.0})
    r.feed = NS(account_state=lambda: acct,
                order_margin=lambda **k: 1.0)
    ok, _reason = r._decision_solvency(PB, SIG)
    assert ok is False


def test_b3_margin_lying_free_margin_refuses(tmp_path):
    r = _runner(tmp_path)
    acct = EvilDict(
        {"balance": 10000.0, "equity": 10000.0,
         "free_margin": 0.0},
        {"balance": 10000.0, "equity": 10000.0,
         "free_margin": 10000.0})
    assert r._check_margin(PB, SIG, 0.04, True, acct) is False


def test_b3_junk_guard_decision_refuses_named(tmp_path):
    r = _runner(tmp_path)
    r.guards = NS(check_new_trade=lambda **k: NS(
        allowed="false", reason="halted"))
    acct = {"balance": 10000.0, "equity": 10000.0,
            "free_margin": 10000.0}
    assert r._check_risk_guards(PB, SIG, 0.04, 1990.0, acct) is False

    def boom(**k):
        raise RuntimeError("guards corrupt")
    r.guards = NS(check_new_trade=boom)
    assert r._check_risk_guards(PB, SIG, 0.04, 1990.0, acct) is False


# ------------------------------------------- B4 lying book containers
def test_b4_lying_tickets_read_unstopped_not_free(tmp_path):
    r = _runner(tmp_path)
    _hold(r)
    r.tick_manager.tickets = lambda: EvilList([101])
    _open_risk, unstopped = r._open_risk_state(gold_spec())
    assert unstopped >= 1


def test_b4_lying_foreign_list_read_unstopped(tmp_path):
    r = _runner(tmp_path)
    r._foreign_positions = EvilList([NS(
        sl=1990.0, entry_price=2000.0, volume=0.04,
        symbol="XAUUSD")])
    _open_risk, unstopped = r._open_risk_state(gold_spec())
    assert unstopped >= 1


def test_b4_lying_position_numbers_read_stored(tmp_path):
    r = _runner(tmp_path)
    pos = _hold(r)
    pos.risk_price = EvilFloat(10.0, 0.0001)
    pos.volume = EvilFloat(0.04, 0.0001)
    open_risk, unstopped = r._open_risk_state(gold_spec())
    # Stored-value risk, or fail-closed unstopped — never the
    # claimed ~zero exposure.
    assert unstopped >= 1 or open_risk == pytest.approx(
        gold_spec().money_for_move(10.0, 0.04))


# --------------------------------- B5 outcomes dropped on junk reads
@pytest.mark.parametrize("acct", [
    {"balance": "junk", "equity": "junk"},
    {"balance": 0.0, "equity": 0.0},
    {"balance": -5.0},
    ["junk"], None,
])
def test_b5_close_outcome_books_despite_junk_acct(tmp_path, acct):
    r = _runner(tmp_path)
    for _ in range(5):                   # streak at 5 of 6
        r.guards.record_outcome(-10.0, 10000.0, equity=10000.0)
    _hold(r)
    r.feed = NS(account_state=lambda: acct,
                order_margin=lambda **k: 1.0)
    assert r._record_close(101, 1990.0, "stop", {}) is True
    state = r.guards.state
    assert state["consecutive_losses"] >= 6
    assert r.guards.halted is True       # 6th loss trips the halt


def test_b5_close_outcome_books_despite_raising_acct(tmp_path):
    r = _runner(tmp_path)
    for _ in range(5):
        r.guards.record_outcome(-10.0, 10000.0, equity=10000.0)
    _hold(r)

    def boom():
        raise RuntimeError("terminal gone")
    r.feed = NS(account_state=boom, order_margin=lambda **k: 1.0)
    assert r._record_close(101, 1990.0, "stop", {}) is True
    assert r.guards.halted is True


def test_b5_partial_leg_books_despite_junk_acct(tmp_path):
    r = _runner(tmp_path)
    r.guards.note_balance(10000.0)
    pos = _hold(r)
    r.feed = NS(account_state=lambda: {"balance": "junk"},
                order_margin=lambda **k: 1.0)
    leg = r._book_partial_leg(101, pos, volume=0.02, price=1900.0,
                              entry=2000.0, stop=1990.0)
    assert leg is not None and leg < 0
    assert r.guards.state["day_realized"] == pytest.approx(leg)


def test_b5_paper_close_books_despite_raising_acct(tmp_path):
    runner = LiveRunner.__new__(LiveRunner)
    runner.journal = NS(log_close=lambda **k: None)
    runner.guards = RiskGuards(tmp_path / "r.json", RiskConfig())
    for _ in range(5):
        runner.guards.record_outcome(-10.0, 10000.0,
                                     equity=10000.0)

    def boom():
        raise RuntimeError("paper book corrupt")
    runner.paper = NS(account_state=boom)
    runner.live_executor = runner.paper
    record = NS(alert_id="a", ticket=1, exit_price=1990.0,
                reason="stop", pnl_money=-10.0, r_net=-1.0,
                hold_bars=1, partial_taken=False)
    runner._on_paper_close(record)
    assert runner.guards.halted is True


def test_b5_legacy_close_books_despite_raising_acct(tmp_path):
    mgr = _LiveManager.__new__(_LiveManager)
    mgr._banked = {}
    mgr._notify = lambda *a, **k: None

    def boom():
        raise RuntimeError("terminal gone")
    mgr.mt5 = NS(account_state=boom)
    guards = RiskGuards(tmp_path / "r.json", RiskConfig())
    for _ in range(5):
        guards.record_outcome(-10.0, 10000.0, equity=10000.0)
    mgr.runner = NS(spec=gold_spec(), guards=guards,
                    journal=NS(log_close=lambda **k: None,
                               log_note=lambda *a, **k: None))
    pos = NS(direction=1, entry_price=2000.0, risk_price=10.0,
             orig_volume=0.04, ticket=7, alert_id="a",
             signal_bar=1, partial_done=False, symbol="XAUUSD")
    ev = NS(volume=0.04, reason="stop")
    mgr._journal_close(pos, ev, NS(price=1990.0), {"index": 3,
                                                   "close": 1990.0})
    assert guards.halted is True


# -------------------------------- B6 preflight recovery-clear honesty
def test_b6_preflight_lying_equity_cannot_clear_latch(tmp_path):
    r = _runner(tmp_path)
    _latch_drawdown(r)
    acct = {"balance": 8000.0,
            "equity": EvilFloat(8000.0, 9900.0)}
    r._run_preflight(acct, None)
    assert r.guards.halted is True


def test_b6_preflight_lying_dict_cannot_clear_latch(tmp_path):
    r = _runner(tmp_path)
    _latch_drawdown(r)
    acct = EvilDict({"balance": 8000.0, "equity": 8000.0},
                    {"balance": 9900.0, "equity": 9900.0})
    r._run_preflight(acct, None)
    assert r.guards.halted is True


def test_b6_preflight_genuine_recovery_still_clears(tmp_path):
    r = _runner(tmp_path)
    _latch_drawdown(r)
    r._run_preflight({"balance": 8000.0, "equity": 9900.0}, None)
    assert r.guards.halted is False


# ------------------------------------------------ B7 account vitals
@pytest.mark.parametrize("acct", [
    {"balance": "10000", "equity": "10000"},
    {"balance": float("nan"), "equity": 10000.0},
    {"balance": 10000.0, "equity": float("inf")},
    EvilDict({"balance": 8000.0, "equity": 8000.0},
             {"balance": 10000.0, "equity": 10000.0}),
])
def test_b7_vitals_junk_or_lying_read_not_healthy(tmp_path, acct):
    r = _runner(tmp_path)
    r.guards.note_balance(10000.0)
    r.feed = NS(account_state=lambda: acct)
    vitals = r.account_vitals()
    assert vitals["ok"] is False or vitals["balance"] == 8000.0


def test_b7_vitals_unreadable_guards_not_unhalted(tmp_path):
    r = _runner(tmp_path)

    class Raising:
        @property
        def state(self):
            raise RuntimeError("corrupt")
    r.guards = Raising()
    vitals = r.account_vitals()
    assert vitals["ok"] is False or vitals["halted"] is True


def test_b7_vitals_honest_read_unchanged(tmp_path):
    r = _runner(tmp_path)
    r.guards.note_balance(10000.0)
    vitals = r.account_vitals()
    assert vitals["ok"] is True and vitals["balance"] == 10000.0
    assert vitals["halted"] is False


# ------------------------------------------- B8 startup gate respell
def test_b8_respelled_close_cannot_evade_journal_scan(tmp_path):
    journal = tmp_path / "j.jsonl"
    # Cyrillic о in both type value and ticket key: no ASCII
    # "close"/"ticket" substring survives the prefilter.
    row = {"type": "cl\u043ese", "tick\u0435t": 4242}
    journal.write_text(json.dumps(row, ensure_ascii=False) + "\n",
                       encoding="utf-8")
    scan = _scan_journal_tail(journal)
    assert scan.bad_lines >= 1 or 4242 in scan.closed_tickets


def test_b8_fullwidth_close_cannot_evade_journal_scan(tmp_path):
    journal = tmp_path / "j.jsonl"
    row = {"ｔｙｐｅ": "ｃｌｏｓｅ", "ｔｉｃｋｅｔ": 4242}
    journal.write_text(json.dumps(row, ensure_ascii=False) + "\n",
                       encoding="utf-8")
    scan = _scan_journal_tail(journal)
    assert scan.bad_lines >= 1 or 4242 in scan.closed_tickets


def test_b8_lying_positions_container_blocks_gate(tmp_path):
    journal = tmp_path / "j.jsonl"
    journal.write_text(
        json.dumps({"type": "close", "ticket": 4242}) + "\n",
        encoding="utf-8")
    stray = NS(ticket=4242, magic=260101, volume=0.04,
               symbol="XAUUSD")
    executor = NS(positions=lambda symbol=None: EvilList([stray]))
    verdict = run_startup_gate(
        journal_path=journal, symbol="XAUUSD", magic=260101,
        executor=executor, frames={})
    assert verdict.ready is False


# --------------------------------------- composed strict rehearsal
def test_composed_breach_halt_degenerate_recovery_place(tmp_path):
    r = _runner(tmp_path)
    acct = {"balance": 10000.0, "equity": 10000.0,
            "free_margin": 10000.0, "trade_mode": 0}
    r.guards.note_balance(10000.0)
    # Qualified candidate places on the honest book.
    assert r._check_risk_guards(PB, SIG, 0.04, 1990.0, acct) is True
    assert r._place_order_gated(r.executor, _req()).ok is True
    assert len(r.executor.orders) == 1
    # Breach: equity -16% latches the sole drawdown halt.
    r.guards.record_outcome(-1600.0, 8400.0, equity=8400.0)
    assert r.guards.halted is True
    # Degenerate attempts place nothing: lying equity at the
    # guard, respelled demo at send, junk halted read, and a
    # direct send (ladder-rung shape, no guard re-ask).
    lying = EvilDict(
        {"balance": 8400.0, "equity": 8400.0,
         "free_margin": 8400.0, "trade_mode": 0},
        {"balance": 10000.0, "equity": 10000.0,
         "free_margin": 10000.0, "trade_mode": 0})
    assert r._check_risk_guards(PB, SIG, 0.04, 1990.0, lying) is False
    assert r.guards.halted is True
    r.feed = NS(account_state=lambda: {"Trade_Mode": 2},
                order_margin=lambda **k: 1.0)
    assert r._place_order_gated(r.executor, _req()).ok is False
    r.feed = NS(account_state=lambda: acct,
                order_margin=lambda **k: 1.0)
    assert r._place_order_gated(r.executor, _req()).ok is False
    assert len(r.executor.orders) == 1
    # Epsilon edge: drawdown exactly 10.0% does NOT clear
    # (recovery is strictly below 10%); 9.9% does.
    r.guards.note_equity(9000.0, balance=8400.0)
    assert r.guards.halted is True
    r.guards.note_equity(9010.0, balance=8400.0)
    assert r.guards.halted is False
    # Genuine recovery: next qualified candidate places.
    recovered = {"balance": 8400.0, "equity": 9010.0,
                 "free_margin": 9010.0, "trade_mode": 0}
    r.feed = NS(account_state=lambda: recovered,
                order_margin=lambda **k: 1.0)
    assert r._check_risk_guards(
        PB, SIG, 0.04, 1990.0, recovered) is True
    assert r._place_order_gated(r.executor, _req()).ok is True
    assert len(r.executor.orders) == 2
