"""Live-order rehearsal lane audit (2026-12-13 failure sequence).

Rehearses the exact candidates the owner watched die live —
qm_m5 / qm_m5_hier SHORT 3733.88/3741.01/3707.33 (unknown_broker,
invalid comment), owner_ema_dir LONG 3735.81/3727.05/3748.96 and
the four desk SHORTs at 3738.28 (vague gate.solvency) — through
the shared order path (_place_live_order) against the strict fake
terminal (XAUUSDm: digits 3, point 0.001, leverage 2000), plus
pending shapes, layer, close, modify and manual-position adoption
SL/TP modify.  Every sent request must be a shape the real
terminal accepts: comment charset/length, prices rounded to the
symbol's digits, volume on the broker step, filling mode present.
"""
import re
from datetime import datetime, timezone
from types import SimpleNamespace

import pandas as pd
from mt5_fakes import FakeMT5
from test_order_refusal_codes import FakeFeed, _minimal_stack

from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.mt5 import MT5Executor
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig

_COMMENT_RE = re.compile(r"^[A-Za-z0-9_:\-]{0,31}$")
_BAR = datetime(2026, 12, 14, 0, 25, tzinfo=timezone.utc)

# (playbook, direction, entry, invalidation, first target, score)
# Geometry verbatim from the live assessments; the ladder's
# further target (entry +/- 2.2R) stands in for the live ladder
# the assessment card does not print.
_CANDIDATES = [
    ("qm_m5", -1, 3733.88, 3741.01, 3707.33, 34.3),
    ("qm_m5_hier", -1, 3733.88, 3741.01, 3707.33, 45.3641),
    ("owner_ema_dir", 1, 3735.81, 3727.05, 3748.96, 27.7004),
    ("dark_cloud_m15_hier_m1", -1, 3738.28, 3748.43, 3723.06, 38.4201),
    ("williams_hier_m1", -1, 3738.28, 3746.18, 3726.43, 38.4201),
    ("vwap_hier_m1", -1, 3738.28, 3745.53, 3727.41, 38.4201),
    ("rsi_cross_hier_m1", -1, 3738.28, 3746.18, 3726.43, 38.4201),
]


def _strict_fake(entry):
    return FakeMT5(symbols=["XAUUSDm"], digits=3, point=0.001,
                   leverage=2000, base_price=entry,
                   tick_script=[(entry - 0.12, entry + 0.12, 0)])


def _runner(tmp_path, fake, feed=None):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "mt5_journal.jsonl",
        risk_state_path=tmp_path / "mt5_risk.json",
        kill_switch_path=tmp_path / "mt5_KILL",
        news_pause_enabled=False, symbol="XAUUSDm")
    runner = MT5Runner(cfg, feed=feed or FakeFeed(),
                       executor=MT5Executor(mt5_module=fake,
                                            magic=260101),
                       senders=[])
    _minimal_stack(runner)
    return runner


def _sig(direction, entry, stop, target, score):
    return SimpleNamespace(
        direction=direction, score=score, entry_ref=entry,
        invalidation=stop,
        # Ladder advances past tp1 by one BROKER R: placement
        # spacing (geo14b) judges rung distance on the buffered
        # broker stop (structural + 0.25 ATR), so a synthetic
        # second rung one structural R past tp1 (7.13 on qm_m5
        # vs 8.38 broker risk) is refused order.invalid_stops.
        # First target stays verbatim live geometry; only this
        # synthetic stand-in rung moves, explicitly.
        targets=[target, target + direction * (
            abs(entry - stop) + 0.25 * 5.0)],
        atr=5.0, index=100, timestamp=_BAR)


def _assert_terminal_shape(request):
    assert _COMMENT_RE.match(request.get("comment", "")), request
    for field in ("price", "sl", "tp"):
        value = request.get(field, 0.0)
        if value:
            # Rounded to the symbol's 3 digits: no float-artifact
            # tails (3690.5699999999997) reach the terminal.
            assert value == round(value, 3), (field, value)
    volume = request.get("volume")
    if volume is not None:
        steps = volume / 0.01
        assert abs(steps - round(steps)) < 1e-9, volume
    assert isinstance(request.get("magic", 0), int)


def test_live_failure_sequence_now_places(tmp_path):
    for name, direction, entry, stop, target, score in _CANDIDATES:
        fake = _strict_fake(entry)
        runner = _runner(tmp_path / name, fake)
        runner._last_tick = {
            "time": datetime(2026, 12, 14, 0, 31,
                             tzinfo=timezone.utc),
            "mid": entry, "bid": entry - 0.12, "ask": entry + 0.12,
            "spread": 0.24}
        stats = {"executed": 0}
        pre = runner._order_snapshot(stats)
        runner._place_live_order(
            SimpleNamespace(name=name),
            _sig(direction, entry, stop, target, score), stats)
        outcome, code = runner._order_outcome(stats, pre,
                                              holding=False)
        assert outcome == "filled", (name, outcome, code, stats)
        assert len(fake.positions_store) == 1, name
        assert fake.sent, name
        for request in fake.sent:
            _assert_terminal_shape(request)
        position = fake.positions_store[0]
        assert position.sl and position.tp, name
        if direction == -1:
            assert position.sl > entry > position.tp, name
        else:
            assert position.sl < entry < position.tp, name


def test_pending_limit_and_stop_shapes_place_and_cancel():
    fake = _strict_fake(3733.88)
    ex = MT5Executor(mt5_module=fake, magic=260101)
    alert = "MT5-qm_m5_hier-2026-12-13 23:25:00+00:00"
    # SELL_LIMIT above the bid (pullback toward the QM level).
    # Price 3738.0, not 3740.0: a 1.01 stop under a 0.24 spread
    # is friction-refused at the send boundary (exec9a,
    # spread/stop 0.238 > 0.10) — the shape rehearsal must use
    # geometry the friction gate admits (3.01 stop, 0.080).
    limit = ex.place_order(OrderRequest(
        symbol="XAUUSDm", direction=-1, volume=0.01,
        stop_loss=3741.01, entry_ref=3738.0, targets=[3707.33],
        take_profit=3707.33, atr=5.0, alert_id=alert, magic=260101,
        order_kind="limit", order_price=3738.0))
    assert limit.ok, limit.message
    # SELL_STOP below the bid (breakdown through the neckline).
    # Trigger 3730.0, not 3720.0: at 3720 the unchanged
    # 3741.01 stop / 3707.33 target pays 12.67/21.01 = 0.60R,
    # below the 1.50R placement floor (geo14b) and rightly
    # refused.  At 3730 it pays 22.67/11.01 = 2.06R; stop and
    # target geometry are unchanged, only the shape-rehearsal
    # trigger moves to a level the floor admits.
    stop = ex.place_order(OrderRequest(
        symbol="XAUUSDm", direction=-1, volume=0.01,
        stop_loss=3741.01, entry_ref=3730.0, targets=[3707.33],
        take_profit=3707.33, atr=5.0, alert_id=alert, magic=260101,
        order_kind="stop", order_price=3730.0))
    assert stop.ok, stop.message
    # BUY_LIMIT below the ask (owner_ema_dir pullback).
    buy = ex.place_order(OrderRequest(
        symbol="XAUUSDm", direction=1, volume=0.01,
        stop_loss=3727.05, entry_ref=3730.0, targets=[3748.96],
        take_profit=3748.96, atr=5.0, alert_id=alert, magic=260101,
        order_kind="limit", order_price=3730.0))
    assert buy.ok, buy.message
    assert len(fake.orders_store) == 3
    for request in fake.sent:
        _assert_terminal_shape(request)
        assert request["type_filling"] == fake.ORDER_FILLING_RETURN
    cancelled = ex.cancel_pending(limit.ticket)
    assert cancelled.ok, cancelled.message
    assert len(fake.orders_store) == 2


def test_layer_close_modify_shapes(tmp_path):
    entry, stop, target = 3733.88, 3741.01, 3707.33
    fake = _strict_fake(entry)
    runner = _runner(tmp_path, fake)
    runner._last_tick = {
        "time": datetime(2026, 12, 14, 0, 31, tzinfo=timezone.utc),
        "mid": entry, "bid": entry - 0.12, "ask": entry + 0.12,
        "spread": 0.24}
    sig = _sig(-1, entry, stop, target, 34.3)
    stats = {"executed": 0}
    runner._place_live_order(SimpleNamespace(name="qm_m5"), sig,
                             stats)
    assert stats["executed"] == 1
    # Layer: a second market deal on the held thesis.
    runner._place_live_order(SimpleNamespace(name="qm_m5"), sig,
                             stats, is_layer=True, layer_lots=0.01)
    assert len(fake.positions_store) == 2
    ex = runner.executor
    ticket = fake.positions_store[0].ticket
    # Modify SL/TP (breakeven-style move, still terminal-shaped).
    # Price moved favourable first: short breakeven SL at entry
    # while ask is above entry is through-market (orderpath2).
    fake.tick_script.append((entry - 1.12, entry - 0.88, 60))
    fake._tick_calls = len(fake.tick_script) - 1
    modified = ex.modify_sl(ticket, 3733.88, tp=3707.33)
    assert modified.ok, modified.message
    # Partial then full close.
    held = fake.positions_store[0].volume
    partial = ex.close_position(ticket, volume=0.01)
    assert partial.ok, partial.message
    if held > 0.01:
        assert fake.positions_store[0].volume < held
        full = ex.close_position(ticket)
        assert full.ok, full.message
    for request in fake.sent:
        _assert_terminal_shape(request)


def test_manual_adoption_modify_is_terminal_shaped(tmp_path):
    fake = _strict_fake(3738.28)
    fake.positions_store.append(SimpleNamespace(
        ticket=777, symbol="XAUUSDm", type=fake.POSITION_TYPE_SELL,
        volume=0.01, price_open=3738.28, sl=0.0, tp=0.0, magic=0,
        comment="", time=0))
    runner = _runner(tmp_path, fake)
    idx = pd.date_range("2026-12-01", periods=60, freq="h",
                        tz="UTC")
    close = [3738.0 + (i % 5) for i in range(60)]
    frame = pd.DataFrame(
        {"open": close, "high": [c + 5 for c in close],
         "low": [c - 5 for c in close], "close": close,
         "volume": [100.0] * 60}, index=idx)
    runner._stack = SimpleNamespace(frames={"H1": frame})
    runner._reconcile(3738.28, {})
    position = fake.positions_store[0]
    assert position.sl > 3738.28 > position.tp > 0, position
    modifies = [r for r in fake.sent
                if r.get("action") == fake.TRADE_ACTION_SLTP]
    assert modifies, fake.sent
    for request in modifies:
        _assert_terminal_shape(request)


def test_refusal_names_exact_guard_with_numbers(tmp_path):
    class BrokeFeed(FakeFeed):
        def account_state(self):
            return {"equity": 100.0, "balance": 100.0,
                    "free_margin": 1.0, "trade_mode": 0,
                    "login": 123456, "connected": True}

        def order_margin(self, *, volume, price, direction):
            return 50.0

    entry, stop, target = 3738.28, 3746.18, 3726.43
    fake = _strict_fake(entry)
    runner = _runner(tmp_path, fake, feed=BrokeFeed())
    runner._last_tick = {
        "time": datetime(2026, 12, 14, 0, 31, tzinfo=timezone.utc),
        "mid": entry, "bid": entry - 0.12, "ask": entry + 0.12,
        "spread": 0.24}
    stats = {"executed": 0}
    pre = runner._order_snapshot(stats)
    runner._place_live_order(
        SimpleNamespace(name="williams_hier_m1"),
        _sig(-1, entry, stop, target, 38.4201), stats)
    outcome, code = runner._order_outcome(stats, pre, holding=False)
    assert outcome == "refused_in_order_path"
    assert code == "gate.solvency"
    suffix = runner._refusal_suffix(code)
    assert "margin" in suffix and "free 1.00" in suffix, suffix
    assert fake.sent == []  # refused before the broker, named
