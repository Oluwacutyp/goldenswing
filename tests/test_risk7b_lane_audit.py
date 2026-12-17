"""Risk round7 slice B: runner halt enforcement, deeper shapes.

Beyond risk6b (halt/demo re-check at send): the checks ran BEFORE
the request snapshot, so a flipping request / slow account read
could latch the halt between check and send (TOCTOU); the startup
gate block only guarded the market path (pending/ladder rungs
bypassed it, junk falsy block read as pass); demo respellings with
separators/bytes keys and object trade_mode=None read as "no
report"; max_positions was never re-asked at send; ladder rungs
coerced junk direction/lots; close money sign flipped on a signed
spec reply and Decimal money dropped the streak; an unbooked
outcome left entries open.  Genuine recovery (<10% DD) still
places; management closes still settle while halted.
"""
from decimal import Decimal as Dec
from types import SimpleNamespace as NS

import numpy as np
import pytest

import goldenswing.execution.mt5_runner as mt5_mod
from goldenswing.execution.executor import OrderRequest, OrderResult, Position
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.execution.risk import RiskConfig, RiskGuards, gold_spec
from goldenswing.execution.runner import LiveRunner, RunnerConfig, _LiveManager

PB = NS(name="fvg_midline")
SIG = NS(direction=1, entry_ref=2000.0, invalidation=1990.0,
         atr=5.0, index=5, score=80.0, factors=[])


class EvilFloat(float):
    def __new__(cls, stored, claimed):
        obj = super().__new__(cls, stored)
        obj._claimed = claimed
        return obj

    def __float__(self):
        return self._claimed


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


# ------------------------------------------ composed strict-fake proof
def test_composed_validated_pre_halt_refused_post_halt_then_recovers(
        tmp_path):
    r = _runner(tmp_path)
    acct = {"balance": 10000.0, "equity": 10000.0,
            "free_margin": 10000.0, "trade_mode": 0}
    assert r._check_risk_guards(PB, SIG, 0.04, 1990.0, acct) is True
    _latch_drawdown(r)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []
    assert res.reason_code == "path.halt"
    # Management still settles while halted (close is not an entry).
    _hold(r)
    assert r._record_close(101, 1990.0, "stop", {}) is True
    # Genuine recovery: DD back under 10% clears the latch, places.
    r.guards.note_equity(9200.0, balance=9200.0)
    assert r.guards.halted is False
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is True and len(r.executor.orders) == 1


def test_consec_loss_halt_not_cleared_by_equity_only_human(tmp_path):
    r = _runner(tmp_path)
    r.guards.note_balance(10000.0)
    for _ in range(6):
        r.guards.record_outcome(-10.0, 10000.0, equity=10000.0)
    assert r.guards.halted is True
    r.guards.note_equity(10000.0, balance=10000.0)
    assert r.guards.halted is True      # streak waits for a human
    assert r._place_order_gated(r.executor, _req()).ok is False
    r.guards.reset_halt()
    assert r._place_order_gated(r.executor, _req()).ok is True


# ------------------------------------------------- TOCTOU at the send
def test_halt_latching_during_snapshot_refuses(tmp_path):
    r = _runner(tmp_path)

    class FlipReq:
        symbol = "XAUUSD"
        volume = 0.04
        stop_loss = 1990.0
        entry_ref = 2000.0
        take_profit = 2020.0
        targets = (2030.0,)
        atr = 5.0
        risk_money = 0.0
        alert_id = "MT5-fvg_midline-1"
        bar_index = 5
        magic = 260101
        comment = ""
        order_kind = "market"
        order_price = 0.0
        is_scalp = False

        @property
        def direction(self):
            _latch_drawdown(r)     # breach lands mid-snapshot
            return 1

    res = r._place_order_gated(r.executor, FlipReq())
    assert res.ok is False and r.executor.orders == []
    assert res.reason_code == "path.halt"


def test_pause_landing_during_snapshot_refuses(tmp_path):
    r = _runner(tmp_path)
    req = _req()
    orig = mt5_mod.snapshot_order_request

    def snap(request):
        r.cfg.paused = True
        return orig(request)

    mt5_mod.snapshot_order_request = snap
    try:
        res = r._place_order_gated(r.executor, req)
    finally:
        mt5_mod.snapshot_order_request = orig
    assert res.ok is False and r.executor.orders == []


def test_halt_latching_during_demo_read_refuses(tmp_path):
    r = _runner(tmp_path)

    def acct():
        _latch_drawdown(r)
        return {"trade_mode": 0, "balance": 8000.0,
                "equity": 8000.0, "free_margin": 8000.0}

    r.feed = NS(account_state=acct, order_margin=lambda **k: 1.0)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


# ------------------------------------------- startup gate at the send
@pytest.mark.parametrize("block", [
    "unresolved divergence", "", 0, False, [], Dec(0), "false"])
def test_startup_block_refuses_at_send_any_shape(tmp_path, block):
    r = _runner(tmp_path)
    r._startup_gate_block = block
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []
    assert "startup" in (res.reason_code or "") \
        or "startup" in res.message.lower()


def test_startup_block_refuses_pending_and_ladder(tmp_path):
    r = _runner(tmp_path)
    r._startup_gate_block = "journal/broker divergence"
    ok = r._place_pending_order(
        PB, SIG, {}, "limit", 1990.0,
        _req(order_kind="limit", order_price=1990.0),
        _req(order_kind="limit", order_price=1990.0), {}, 5)
    assert ok is False and r.executor.orders == []


def test_startup_gate_junk_verdict_or_raise_blocks(tmp_path,
                                                    monkeypatch):
    r = _runner(tmp_path)
    monkeypatch.setattr(mt5_mod, "run_startup_gate",
                        lambda **k: NS(ready=True, block_reason="",
                                       headline="ok", lines=[]))
    r._apply_startup_gate(r.executor)
    assert r._startup_gate_block        # junk pass is not a pass
    assert r._place_order_gated(r.executor, _req()).ok is False

    def boom(**k):
        raise RuntimeError("journal unreadable")
    monkeypatch.setattr(mt5_mod, "run_startup_gate", boom)
    r._apply_startup_gate(r.executor)   # blocks, never crashes start
    assert r._startup_gate_block
    assert r.executor.orders == []


def test_startup_gate_junk_enabled_still_runs(tmp_path, monkeypatch):
    r = _runner(tmp_path)
    calls = []
    monkeypatch.setattr(
        mt5_mod, "run_startup_gate",
        lambda **k: calls.append(1) or NS(
            ready=True, block_reason=None, headline="ok", lines=[]))
    r.cfg.startup_gate_enabled = "false"   # junk never disables
    r._apply_startup_gate(r.executor)
    assert calls and r._startup_gate_block is None
    r.cfg.startup_gate_enabled = False     # exact False: config off
    r._apply_startup_gate(r.executor)
    assert len(calls) == 1 and r._startup_gate_block is None


# ------------------------------------------------ demo respellings
@pytest.mark.parametrize("acct", [
    {"trade-mode": 2}, {"trade mode": 2}, {"trademode": 2},
    {"trade.mode": 2}, {b"trade_mode": 2},
    {"trade_mode": 0, "trade-mode": 2},
    {"trade\u00ad_mode": 2},
])
def test_demo_separator_bytes_respelling_refuses(tmp_path, acct):
    r = _runner(tmp_path)
    r.feed = NS(account_state=lambda: acct,
                order_margin=lambda **k: 1.0)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


@pytest.mark.parametrize("mode", [None, "0", Dec(2),
                                  np.int64(2), True])
def test_demo_object_mode_junk_refuses(tmp_path, mode):
    r = _runner(tmp_path)
    ex = _Exec()
    ex.account_state = lambda: NS(trade_mode=mode)
    res = r._place_order_gated(ex, _req())
    assert res.ok is False and ex.orders == []


@pytest.mark.parametrize("mode", [Dec(0), np.int64(0), 0])
def test_demo_honest_dress_zero_still_sends(tmp_path, mode):
    r = _runner(tmp_path)
    r.feed = NS(account_state=lambda: {"trade_mode": mode},
                order_margin=lambda **k: 1.0)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is True and len(r.executor.orders) == 1


# --------------------------------------------- max_positions at send
def test_max_positions_rechecked_at_send(tmp_path):
    r = _runner(tmp_path)
    for t in (101, 102, 103):
        _hold(r, ticket=t)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []
    assert "max_position" in (res.reason_code or "") \
        or "max_position" in res.message
    # A layer rides its parent at the cap — still places.
    res = r._place_order_gated(r.executor, _req(), is_layer=True)
    assert res.ok is True and len(r.executor.orders) == 1


def test_max_positions_junk_layer_flag_counts_slot(tmp_path):
    r = _runner(tmp_path)
    for t in (101, 102, 103):
        _hold(r, ticket=t)
    res = r._place_order_gated(r.executor, _req(), is_layer="yes")
    assert res.ok is False and r.executor.orders == []


# ------------------------------------------------------- ladder rungs
def _ladder_state(r, **kw):
    base = {"sig": NS(direction=1, entry_ref=2000.0,
                      invalidation=1980.0, atr=5.0, index=5,
                      score=80.0, factors=[]),
            "playbook": "fvg_midline", "direction": 1,
            "sl": 1980.0, "tp": 2020.0, "alert_id": "ladder-1",
            "verdict": {}, "is_layer": False,
            "ladder_levels": [], "ladder_lots": []}
    base.update(kw)
    return NS(**base)


@pytest.mark.parametrize("kw,level,lots", [
    ({"direction": True}, 1990.0, 0.04),
    ({"direction": 1.9}, 1990.0, 0.04),
    ({"direction": "1"}, 1990.0, 0.04),
    ({}, "1990", 0.04),
    ({}, 1990.0, True),
    ({}, 1990.0, "0.04"),
    ({"sl": float("nan")}, 1990.0, 0.04),
    ({"ladder_levels": "1990"}, 1990.0, 0.04),
])
def test_ladder_rung_junk_shapes_refuse(tmp_path, kw, level, lots):
    r = _runner(tmp_path)
    r._get_playbooks = lambda: [PB]
    ok = r._place_ladder_rung(_ladder_state(r, **kw), level, lots,
                              5, {})
    assert ok is False and r.executor.orders == []


def test_ladder_rung_decimal_dress_places(tmp_path):
    r = _runner(tmp_path)
    r._get_playbooks = lambda: [PB]
    ok = r._place_ladder_rung(
        _ladder_state(r), Dec(1990), Dec("0.04"), 5, {})
    assert ok is True and len(r.executor.orders) == 1


def test_ladder_rung_halted_refuses_named(tmp_path):
    r = _runner(tmp_path)
    r._get_playbooks = lambda: [PB]
    _latch_drawdown(r)
    ok = r._place_ladder_rung(_ladder_state(r), 1990.0, 0.04, 5, {})
    assert ok is False and r.executor.orders == []


# ------------------------------------------------------ close outcomes
def test_close_signed_spec_reply_cannot_flip_loss(tmp_path):
    r = _runner(tmp_path)
    for _ in range(5):
        r.guards.record_outcome(-10.0, 10000.0, equity=10000.0)
    _hold(r)
    spec = gold_spec()
    signed = NS(money_for_move=lambda dist, vol: -40.0,
                tick_value=spec.tick_value, tick_size=spec.tick_size)
    r.executor.symbol_spec = lambda symbol: signed
    assert r._record_close(101, 1990.0, "stop", {}) is True
    assert r.guards.state["consecutive_losses"] >= 6
    assert r.guards.halted is True


def test_close_decimal_money_and_account_book_streak(tmp_path):
    r = _runner(tmp_path)
    for _ in range(5):
        r.guards.record_outcome(-10.0, 10000.0, equity=10000.0)
    pos = _hold(r)
    pos.banked_pnl = Dec(-5)
    spec = gold_spec()
    dec = NS(money_for_move=lambda dist, vol: Dec(-40),
             tick_value=spec.tick_value, tick_size=spec.tick_size)
    r.executor.symbol_spec = lambda symbol: dec
    r.feed = NS(account_state=lambda: {
        "balance": Dec(9955), "equity": Dec(9955),
        "trade_mode": 0}, order_margin=lambda **k: 1.0)
    assert r._record_close(101, Dec(1990), "stop", {}) is True
    assert r.guards.halted is True
    assert r.closed_records[-1]["pnl_money"] == pytest.approx(-45.0)


def test_close_evilfloat_price_reads_stored(tmp_path):
    r = _runner(tmp_path)
    for _ in range(5):
        r.guards.record_outcome(-10.0, 10000.0, equity=10000.0)
    _hold(r)
    # Stored exit is a loss (1990); __float__ claims a win (2100).
    assert r._record_close(
        101, EvilFloat(1990.0, 2100.0), "stop", {}) is True
    assert r.guards.halted is True
    assert r.closed_records[-1]["exit_price"] == 1990.0


def test_unbooked_outcome_blocks_new_entries(tmp_path):
    r = _runner(tmp_path)
    _hold(r)
    real = r.guards

    class Boom:
        halted = False

        def kill_switch_active(self):
            return False

        def record_outcome(self, *a, **k):
            raise RuntimeError("state corrupt")

    r.guards = Boom()
    assert r._record_close(101, 1990.0, "stop", {}) is True
    r.guards = real                     # guards read fine again…
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []   # …still blocked
    assert "outcome" in res.message.lower() \
        or "halt" in (res.reason_code or "")


def test_partial_decimal_leg_books(tmp_path):
    r = _runner(tmp_path)
    r.guards.note_balance(10000.0)
    pos = _hold(r)
    spec = gold_spec()
    dec = NS(money_for_move=lambda dist, vol: Dec(-40),
             tick_value=spec.tick_value, tick_size=spec.tick_size)
    r.executor.symbol_spec = lambda symbol: dec
    leg = r._book_partial_leg(101, pos, volume=Dec("0.02"),
                              price=Dec(1900),
                              entry=Dec(2000),
                              stop=Dec(1990))
    assert leg == pytest.approx(-40.0)
    assert r.guards.state["day_realized"] == pytest.approx(-40.0)


# --------------------------------------------------------- runner.py
def test_runner_decimal_tighter_caps_stand(tmp_path):
    cfg = RunnerConfig(
        journal_path=tmp_path / "j.jsonl",
        risk_state_path=tmp_path / "r.json",
        kill_switch_path=tmp_path / "KILL",
        risk=RiskConfig())
    # Mutated post-construction (RiskConfig's own sanitize is
    # slice A): the runner validate seam must read Decimal
    # dress stored, never loosen tighter caps to defaults.
    cfg.risk.max_positions = Dec(1)
    cfg.risk.max_drawdown_pct = Dec("0.05")
    cfg.risk.max_consecutive_losses = Dec(2)
    cfg.validate()
    assert cfg.risk.max_positions == 1
    assert cfg.risk.max_drawdown_pct == pytest.approx(0.05)
    assert cfg.risk.max_consecutive_losses == 2


def test_runner_paper_close_decimal_dict_account(tmp_path):
    runner = LiveRunner.__new__(LiveRunner)
    runner.journal = NS(log_close=lambda **k: None,
                        log_note=lambda *a, **k: None)
    runner.guards = RiskGuards(tmp_path / "r.json", RiskConfig())
    runner.guards.note_balance(10000.0)
    for _ in range(5):
        runner.guards.record_outcome(-10.0, 10000.0,
                                     equity=10000.0)
    runner.paper = NS(account_state=lambda: {
        "balance": Dec(9990), "equity": Dec(9990)})
    runner.live_executor = runner.paper
    record = NS(alert_id="a", ticket=1, exit_price=1990.0,
                reason="stop", pnl_money=Dec(-10),
                r_net=-1.0, hold_bars=1, partial_taken=False)
    runner._on_paper_close(record)
    assert runner.guards.halted is True


def test_runner_legacy_close_duplicate_and_decimal(tmp_path):
    mgr = _LiveManager.__new__(_LiveManager)
    mgr._banked = {}
    mgr._notify = lambda *a, **k: None
    mgr.mt5 = NS(account_state=lambda: {
        "balance": Dec(9990), "equity": Dec(9990)})
    guards = RiskGuards(tmp_path / "r.json", RiskConfig())
    guards.note_balance(10000.0)
    for _ in range(5):
        guards.record_outcome(-10.0, 10000.0, equity=10000.0)
    closes = []
    mgr.runner = NS(spec=gold_spec(), guards=guards,
                    journal=NS(log_close=lambda **k: closes.append(k),
                               log_note=lambda *a, **k: None))
    pos = NS(direction=1, entry_price=Dec(2000),
             risk_price=10.0, orig_volume=Dec("0.04"),
             ticket=7, alert_id="a", signal_bar=1,
             partial_done=False, symbol="XAUUSD")
    ev = NS(volume=Dec("0.04"), reason="stop")
    bar = {"index": 3, "close": Dec(1990)}
    mgr._journal_close(pos, ev, NS(price=Dec(1990)), bar)
    assert guards.halted is True
    mgr._journal_close(pos, ev, NS(price=Dec(1990)), bar)
    assert len(closes) == 1            # replay never double-books
    assert guards.state["trades_today"] == 6
