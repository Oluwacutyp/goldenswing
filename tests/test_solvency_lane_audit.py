"""Solvency lane audit — live evidence 2026-12-13/14.

Five qualified candidates (both directions) were REJECTED
gate.solvency with the vague plain text "not enough margin, or a
risk guard (daily cap or drawdown limit) said no" — daily cap is
dead doctrine, and the exact guard + numbers never reached the
assessment.  Pins: exact classification, exact reason plumbing,
foreign (manual) position exposure visibility, score semantics.
"""
from types import SimpleNamespace

from test_order_refusal_codes import FakeFeed, RefusingExecutor, _runner, _sig

from goldenswing.execution.clarity import plain_reason
from goldenswing.execution.executor import Position


def test_solvency_plain_text_has_no_daily_cap_or_vague_or():
    text = plain_reason("gate.solvency")
    assert "daily cap" not in text
    assert " or " not in text


def test_entry_gate_refusals_are_not_solvency(tmp_path):
    runner = _runner(tmp_path, feed=FakeFeed(),
                     executor=RefusingExecutor())
    for counter, code in (
            ("gate_cooldown", "path.cooldown"),
            ("gate_cap_daily", "path.trade_cap"),
            ("gate_cap_hourly", "path.trade_cap"),
            ("gate_duplicate", "order.duplicate_trigger"),
            ("gate_bad_clock", "gate.data"),
            ("gate_r_floor", "risk.r_floor")):
        stats = {"executed": 0}
        pre = runner._order_snapshot(stats)
        stats[counter] = 1
        _ores, got = runner._order_outcome(stats, pre, holding=False)
        assert _ores == "refused_in_order_path", counter
        assert got == code, counter
        assert "no plain explanation" not in plain_reason(code)


def test_risk_guard_refusal_reason_carries_exact_numbers(tmp_path):
    runner = _runner(tmp_path, feed=FakeFeed(),
                     executor=RefusingExecutor())
    # Latched halt: the exact guard that fires.
    runner.guards._state["halted"] = True
    runner.guards._state["halt_reason"] = "daily drawdown hit (16.0%)"
    stats = {"executed": 0}
    pre = runner._order_snapshot(stats)
    ok = runner._check_risk_guards(
        SimpleNamespace(name="dark_cloud_m15_hier_m1"), _sig(), 0.01,
        1987.5, {"balance": 100.0, "equity": 84.0,
                 "free_margin": 82.13})
    assert ok is False
    _ores, code = runner._order_outcome(stats, pre, holding=False)
    assert code == "gate.solvency"
    suffix = runner._refusal_suffix(code)
    assert "risk halt latched" in suffix
    assert "balance 100.00" in suffix
    assert "equity 84.00" in suffix
    assert "free margin 82.13" in suffix
    assert "lots 0.01" in suffix
    assert "open positions 0" in suffix


def test_margin_refusal_reason_carries_exact_numbers(tmp_path):
    class MarginFeed(FakeFeed):
        def order_margin(self, *, volume, price, direction):
            return 50.0

    runner = _runner(tmp_path, feed=MarginFeed(),
                     executor=RefusingExecutor())
    stats = {"executed": 0}
    pre = runner._order_snapshot(stats)
    ok = runner._check_margin(
        SimpleNamespace(name="williams_hier_m1"), _sig(), 0.01, False,
        {"balance": 100.0, "equity": 90.0, "free_margin": 10.0})
    assert ok is False
    _ores, code = runner._order_outcome(stats, pre, holding=False)
    assert code == "gate.solvency"
    suffix = runner._refusal_suffix(code)
    assert "margin" in suffix
    assert "free 10.00" in suffix
    assert "equity 90.00" in suffix
    assert "lots 0.01" in suffix


def test_foreign_manual_position_counts_in_guards(tmp_path):
    # Owner's manual demo position: foreign magic, no SL.  It must
    # be visible to unstopped / slot accounting — invisible
    # exposure is how new risk stacks on a naked book.
    manual = Position(ticket=777, symbol="XAUUSD", direction=-1,
                      volume=0.01, entry_price=3738.28, sl=0.0,
                      tp=0.0, magic=0, alert_id="")
    executor = RefusingExecutor()
    executor._positions = [manual]
    runner = _runner(tmp_path, feed=FakeFeed(), executor=executor)
    runner._reconcile(3738.28, {})
    spec = executor.symbol_spec("XAUUSD")
    _open_risk, unstopped = runner._open_risk_state(spec)
    assert unstopped == 1
    assert runner._open_slot_count() >= 1
    # And the guard refusal names it.
    ok = runner._check_risk_guards(
        SimpleNamespace(name="owner_ema_dir"), _sig(), 0.01, 1987.5,
        {"balance": 10000.0, "equity": 10000.0,
         "free_margin": 10000.0})
    assert ok is False
    assert "NO stop" in runner._blocked_last_detail["reason"]


def test_desk_score_is_market_context_not_candidate_geometry():
    # Identical 38.4201 across four SHORT playbooks same bar: the
    # score inputs are direction/price/frame context (playbook only
    # via SMT/ADR family) — stop/target are NOT inputs.  Pin the
    # semantics so the identical stamp is explained, not stale:
    # same context -> same score regardless of candidate geometry.
    import inspect

    from goldenswing.execution.mt5_runner import MT5Runner
    params = inspect.signature(MT5Runner._score_for).parameters
    assert "invalidation" not in params
    assert "targets" not in params
    assert "stop" not in params


def test_broker_retcode_surfaces_exact_never_solvency(tmp_path):
    from goldenswing.execution.executor import OrderResult
    runner = _runner(tmp_path, feed=FakeFeed(),
                     executor=RefusingExecutor())
    for retcode, code in ((10026, "order.autotrading_disabled"),
                          (10017, "order.trade_disabled"),
                          (10019, "order.no_money"),
                          (10016, "order.invalid_stops"),
                          (10014, "order.invalid_volume"),
                          (10018, "path.market_closed"),
                          (10030, "order.invalid_fill")):
        stats = {"executed": 0}
        pre = runner._order_snapshot(stats)
        runner._record_broker_refusal(stats, OrderResult(
            False, retcode=retcode,
            message=f"retcode {retcode}: broker comment",
            reason_code=code))
        _ores, got = runner._order_outcome(stats, pre, holding=False)
        assert got == code, retcode
        suffix = runner._refusal_suffix(got)
        assert str(retcode) in suffix
        assert "broker comment" in suffix


def test_order_comment_sanitized_at_send_boundary():
    # Live root cause 2026-12-13: qm_m5_hier order_send returned
    # None, last_error (-2, 'Invalid "comment" argument') — the
    # alert_id carries a timestamp with spaces/colons/plus.
    # Fake MT5 enforcing MT5 comment rules (<=24, strict
    # charset) on market, pending and close sends.
    import re
    from types import SimpleNamespace as NS

    from mt5_fakes import FakeMT5

    from goldenswing.execution.executor import OrderRequest
    from goldenswing.execution.mt5 import MT5Executor

    class CommentStrictMT5(FakeMT5):
        def order_send(self, request):
            comment = request.get("comment", "")
            if not re.fullmatch(r"[A-Za-z0-9_]{0,24}", comment):
                self._last_error = (-2, 'Invalid "comment" argument')
                return None
            # Pending rests (10008 PLACED); market fills (10009).
            placed = request.get("action") == \
                FakeMT5.TRADE_ACTION_PENDING
            # A resting pending (10008) has performed no
            # deal: deal=0 (exec10a — a PLACED answer
            # carrying a deal ticket is outcome-unknown,
            # never a clean rest).  Market fill deals.
            return NS(retcode=10008 if placed else 10009,
                      comment="done", order=4242,
                      deal=0 if placed else 4242,
                      price=request.get("price", 3733.88),
                      volume=request.get("volume", 0.01))

        def last_error(self):
            return getattr(self, "_last_error", (0, "ok"))

    alert = "MT5-qm_m5_hier-2026-12-13 23:25:00+00:00"
    ex = MT5Executor(mt5_module=CommentStrictMT5(
        base_price=3733.88), magic=260101)
    market = ex.place_order(OrderRequest(
        symbol="XAUUSD", direction=-1, volume=0.01,
        stop_loss=3741.01, entry_ref=3733.88, targets=[3707.33],
        atr=5.0, alert_id=alert, magic=260101))
    assert market.ok, market.message
    pending = ex.place_order(OrderRequest(
        symbol="XAUUSD", direction=-1, volume=0.01,
        # Stop clears the friction bound at the pending
        # price (spread 0.30 needs >= 3.00 distance).
        stop_loss=3744.0, entry_ref=3740.0, targets=[3707.33],
        atr=5.0, alert_id=alert, magic=260101,
        order_kind="limit", order_price=3740.0))
    assert pending.ok, pending.message
