"""Wave82 slice A: placement rehearsal gate + journal-before-broker.

Fake legs only: FakeMT5 terminal, stub executors, tmp journal.
No live MT5, no orders, no credentials.

Machine: intended -> rehearsed -> placing ->
confirmed/refused/unknown; unknown resolves by adoption
matching (symbol/dir/volume/comment-hash/time) or bounded
window expiry against a fresh book.  Journal flush precedes
the broker and fails closed.
"""
import json
import time
from types import SimpleNamespace as NS

import pytest
from mt5_fakes import FakeMT5
from test_order6a_lane_audit import _gate_runner, _req

from goldenswing.execution.executor import OrderRequest, OrderResult
from goldenswing.execution.learning import TradeJournal
from goldenswing.execution.mt5 import MT5Executor, safe_order_comment
from goldenswing.execution.placement import (
    BrokerFreshnessCache, Placement, comment_hash,
    friction_verdict, idempotency_key, match_adoption,
    setup_alive)
from goldenswing.execution.risk import RiskConfig, RiskGuards


def _market(**kw):
    base = {"symbol": "XAUUSD", "direction": 1, "volume": 0.10,
            "stop_loss": 1990.0, "entry_ref": 2000.15,
            "take_profit": 2030.0, "alert_id": "T1",
            "magic": 260101}
    base.update(kw)
    return OrderRequest(**base)


def _placement(**kw):
    req = _market(**kw)
    return Placement.from_request(
        req, comment=safe_order_comment(f"GS:{req.alert_id}"),
        now=1_700_000_000.0)


# ---------------------------------------------------------- machine
def test_machine_transitions_and_terminal_lock():
    p = _placement()
    assert p.state == "intended"
    assert p.transition("rehearsed")
    assert p.transition("placing")
    assert p.transition("unknown")
    assert not p.transition("placing")      # no blind retry
    assert p.transition("confirmed", ticket=42)
    assert not p.transition("refused")      # terminal locks
    assert p.ticket == 42


def test_idempotency_key_stable_and_geometry_bound():
    a = _placement()
    b = _placement()
    assert a.key == b.key
    assert _placement(volume=0.20).key != a.key
    assert idempotency_key(
        alert_id="T1", symbol="XAUUSD", direction=1,
        order_kind="market", volume=0.10, stop_loss=1990.0,
        take_profit=2030.0, order_price=0.0, magic=260101,
        is_layer=False) == a.key


def test_adoption_matching_all_legs():
    p = _placement()
    p.transition("placing")
    p.transition("unknown")
    row = NS(ticket=7, symbol="XAUUSDm", direction=1,
             volume=0.10, comment=p.comment, magic=260101,
             open_time=p.created_ts + 30)
    assert match_adoption(p, [row]) is row
    # Each leg dissenting breaks the match.
    for bad in ({"symbol": "EURUSD"}, {"direction": -1},
                {"volume": 0.20}, {"comment": "GS_other"},
                {"magic": 999},
                {"open_time": p.created_ts + 5000},
                {"open_time": 0}):
        row2 = NS(**{**vars(row), **bad})
        assert match_adoption(p, [row2]) is None, bad
    # Partial fill at/below requested volume still adopts.
    row3 = NS(**{**vars(row), "volume": 0.04})
    assert match_adoption(p, [row3]) is row3
    assert comment_hash(p.comment) == \
        p.record()["comment_hash"]


def test_unknown_window_and_freshness_cache():
    p = _placement()
    p.transition("placing")
    p.transition("unknown")
    assert not p.unknown_expired(p.created_ts + 899)
    assert p.unknown_expired(p.created_ts + 901)

    clock = [100.0]
    cache = BrokerFreshnessCache(ttl=2.0,
                                 clock=lambda: clock[0])
    calls = []

    def loader():
        calls.append(1)
        return ["row"]

    assert cache.get(loader) == (["row"], True)
    clock[0] += 1.0
    assert cache.get(loader) == (["row"], True)
    assert len(calls) == 1                  # cached inside TTL
    clock[0] += 5.0

    def dead():
        raise RuntimeError("terminal down")

    value, fresh = cache.get(dead)
    assert value == ["row"] and fresh is False   # stale marked


def test_friction_and_setup_alive():
    assert friction_verdict(spread=1.0, stop_distance=10.0)[0]
    ok, why = friction_verdict(spread=1.01, stop_distance=10.0)
    assert not ok and "setup stays alive" in why
    assert not friction_verdict(spread=0.0, stop_distance=10.0)[0]
    assert setup_alive(expires_ts=200.0, now=100.0)
    assert not setup_alive(expires_ts=50.0, now=100.0)
    assert not setup_alive(expires_ts=None, now=100.0,
                           invalidated=True)


# ------------------------------------------------------- rehearsal
class _CheckRefusing(FakeMT5):
    def order_check(self, request):
        return NS(retcode=10019, comment="no money",
                  margin=99999.0, margin_free=1.0)


def test_rehearsal_refusal_sends_nothing_setup_alive():
    fake = _CheckRefusing()
    ex = MT5Executor(mt5_module=fake, magic=260101)
    res = ex.place_order(_market())
    assert not res.ok
    assert res.reason_code == "order.no_money"
    assert "rehearsal" in res.message
    assert "setup stays alive" in res.message
    assert fake.sent == []                  # nothing sent


class _CheckFilling(FakeMT5):
    """First filling mode invalid at check, second passes."""

    def __init__(self):
        super().__init__()
        self.checks = []

    def order_check(self, request):
        self.checks.append(request.get("type_filling"))
        if len(self.checks) == 1:
            return NS(retcode=10030, comment="invalid filling")
        return super().order_check(request)


def test_rehearsal_invalid_filling_tries_next_mode():
    fake = _CheckFilling()
    ex = MT5Executor(mt5_module=fake, magic=260101)
    res = ex.place_order(_market())
    assert res.ok, res
    assert len(fake.checks) == 2
    assert len(fake.sent) == 1              # one send only


def test_rehearsal_pending_and_hook_order():
    fake = FakeMT5()
    ex = MT5Executor(mt5_module=fake, magic=260101)
    states = []
    ex.placement_hook = lambda s: states.append(s) or True
    res = ex.place_order(_market(
        order_kind="limit", order_price=1990.0,
        stop_loss=1980.0))
    assert res.ok, res
    assert states == ["rehearsed", "placing"]


def test_rehearsal_hook_journal_failure_fail_closed():
    fake = FakeMT5()
    ex = MT5Executor(mt5_module=fake, magic=260101)
    ex.placement_hook = lambda s: False
    res = ex.place_order(_market())
    assert not res.ok
    assert res.reason_code == "path.journal"
    assert fake.sent == []


def test_close_never_rehearses():
    fake = _CheckRefusing()
    ex = MT5Executor(mt5_module=fake, magic=260101)
    fake.positions_store.append(NS(
        ticket=5001, symbol="XAUUSD", type=0, volume=0.10,
        price_open=2000.0, sl=1990.0, tp=2030.0,
        magic=260101, comment="GS_T1", time=0))
    res = ex.close_position(5001)
    assert res.ok, res                      # exit not trapped


# ------------------------------------------- journal before broker
class _StubExec:
    def __init__(self, result=None, rows=()):
        self.sent = []
        self.result = result
        self.rows = list(rows)
        self.journal_at_send = None
        self.runner = None

    def positions(self, symbol=None):
        return list(self.rows)

    def pending_orders(self, symbol=None):
        return []

    def place_order(self, request):
        self.sent.append(request)
        if self.runner is not None:
            path = self.runner.journal.path
            self.journal_at_send = [
                json.loads(line) for line in
                path.read_text().splitlines() if line.strip()]
        if self.result is not None:
            return self.result
        return OrderResult(True, ticket=7001, price=2000.0,
                           volume=request.volume)


def _placement_records(runner):
    return [json.loads(line) for line in
            runner.journal.path.read_text().splitlines()
            if line.strip()
            and json.loads(line).get("type") == "placement"]


def test_intent_journaled_before_broker_then_confirmed(tmp_path):
    r = _gate_runner(tmp_path)
    ex = _StubExec()
    ex.runner = r
    res = r._place_order_gated(ex, _req())
    assert res.ok, res
    at_send = [rec for rec in ex.journal_at_send
               if rec.get("type") == "placement"]
    assert [rec["placement_state"] for rec in at_send] == \
        ["intended"]                        # flush precedes send
    states = [rec["placement_state"]
              for rec in _placement_records(r)]
    assert states == ["intended", "confirmed"]
    # Duplicate intent after confirmation refuses, no second send.
    res2 = r._place_order_gated(ex, _req())
    assert not res2.ok
    assert res2.reason_code == "order.duplicate_candidate"
    assert len(ex.sent) == 1


def test_journal_flush_failure_refuses_pre_send(tmp_path):
    r = _gate_runner(tmp_path)
    ex = _StubExec()

    def dead_append(record):
        raise OSError("disk full")

    r.journal.append = dead_append
    res = r._place_order_gated(ex, _req())
    assert not res.ok
    assert res.reason_code == "path.journal"
    assert ex.sent == []


def test_unknown_blocks_retry_then_window_expiry_frees(tmp_path):
    r = _gate_runner(tmp_path)
    unknown = OrderResult(
        False, message="outcome unknown",
        reason_code="order.unknown_broker")
    ex = _StubExec(result=unknown)
    res = r._place_order_gated(ex, _req())
    assert not res.ok and len(ex.sent) == 1
    # Blind retry inside the window refuses (tweaked volume too).
    res2 = r._place_order_gated(ex, _req(volume=0.08))
    assert not res2.ok
    assert res2.reason_code == "order.duplicate_candidate"
    assert len(ex.sent) == 1
    # Window expires against a fresh empty book: resolved
    # refused, setup may re-fire.
    for placement in r._placements82.values():
        placement.created_ts = time.time() - 1000
    ex.result = OrderResult(True, ticket=7002, price=2000.0,
                            volume=0.04)
    # Freshness cache must not serve the pre-expiry book.
    if hasattr(r, "_broker_cache82"):
        r._broker_cache82.invalidate()
    res3 = r._place_order_gated(ex, _req())
    assert res3.ok, res3
    assert len(ex.sent) == 2
    states = [rec["placement_state"]
              for rec in _placement_records(r)]
    assert "unknown" in states and "refused" in states


def test_unknown_adopted_from_fresh_book(tmp_path):
    r = _gate_runner(tmp_path)
    unknown = OrderResult(
        False, message="outcome unknown",
        reason_code="order.unknown_broker")
    ex = _StubExec(result=unknown)
    assert not r._place_order_gated(ex, _req()).ok
    placement = next(iter(r._placements82.values()))
    ex.rows = [NS(ticket=7009, symbol="XAUUSD", direction=1,
                  volume=0.04, comment=placement.comment,
                  magic=260101, sl=1990.0, tp=2020.0,
                  entry_price=2000.0,
                  open_time=placement.created_ts + 10)]
    if hasattr(r, "_broker_cache82"):
        r._broker_cache82.invalidate()
    res = r._place_order_gated(ex, _req())
    assert not res.ok                       # adopted, no resend
    assert placement.state == "confirmed"
    assert placement.ticket == 7009
    assert len(ex.sent) == 1


def test_definitive_refusal_frees_key_for_retry(tmp_path):
    r = _gate_runner(tmp_path)
    ex = _StubExec(result=OrderResult(
        False, message="friction", reason_code="risk.friction"))
    assert not r._place_order_gated(ex, _req()).ok
    ex.result = OrderResult(True, ticket=7003, price=2000.0,
                            volume=0.04)
    assert r._place_order_gated(ex, _req()).ok
    assert len(ex.sent) == 2


def test_journal_index_seeds_placement_after_restart(tmp_path):
    journal = TradeJournal(tmp_path / "j.jsonl")
    p = _placement()
    journal.append(p.record("intended"))
    journal.append(p.record("unknown"))
    journal.refresh_index()
    assert journal.index_ready()
    seeded = Placement.from_record(
        journal.index_placements()[p.key])
    assert seeded is not None
    assert seeded.state == "unknown"
    assert seeded.key == p.key


# ------------------------------------------------------------ risk
def test_risk_halt_semantics_15_10_consec6_max3(tmp_path):
    cfg = RiskConfig()
    assert cfg.max_drawdown_pct == 0.15
    assert cfg.max_consecutive_losses == 6
    assert cfg.max_positions == 3
    guards = RiskGuards(tmp_path / "risk.json", cfg)
    dec = guards.check_new_trade(
        balance=10000.0, open_risk_money=0.0,
        new_risk_money=100.0, open_count=0, equity=10000.0)
    assert dec.allowed
    # 15% daily drawdown halts; recovery to <10% auto-clears.
    guards.note_equity(8400.0)
    dec = guards.check_new_trade(
        balance=8400.0, open_risk_money=0.0,
        new_risk_money=100.0, open_count=0, equity=8400.0)
    assert not dec.allowed and "drawdown" in dec.reason
    guards.note_equity(9200.0)              # 8% dd: below 10
    dec = guards.check_new_trade(
        balance=9200.0, open_risk_money=0.0,
        new_risk_money=100.0, open_count=0, equity=9200.0)
    assert dec.allowed
    # Max positions cap.
    dec = guards.check_new_trade(
        balance=9200.0, open_risk_money=0.0,
        new_risk_money=100.0, open_count=3, equity=9200.0)
    assert not dec.allowed and "max positions" in dec.reason


def test_consecutive_loss_halt_needs_human_reset(tmp_path):
    guards = RiskGuards(tmp_path / "risk.json", RiskConfig())
    balance = 10000.0
    dec = guards.check_new_trade(
        balance=balance, open_risk_money=0.0,
        new_risk_money=100.0, open_count=0, equity=balance)
    assert dec.allowed
    for _ in range(6):
        balance -= 10.0
        guards.record_outcome(-10.0, balance, equity=balance)
    dec = guards.check_new_trade(
        balance=balance, open_risk_money=0.0,
        new_risk_money=100.0, open_count=0, equity=balance)
    assert not dec.allowed
    # Equity recovery alone never clears a streak halt.
    guards.note_equity(10000.0)
    dec = guards.check_new_trade(
        balance=10000.0, open_risk_money=0.0,
        new_risk_money=100.0, open_count=0, equity=10000.0)
    assert not dec.allowed
    guards.reset_halt()                     # human action
    dec = guards.check_new_trade(
        balance=10000.0, open_risk_money=0.0,
        new_risk_money=100.0, open_count=0, equity=10000.0)
    assert dec.allowed
