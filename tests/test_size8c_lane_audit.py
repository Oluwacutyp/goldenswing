"""Sizing round8 slice C: runner/stacking/tick/dynamic-risk.

Fail-closed contract: duplicate/stale Kelly rows and Decimal-dress
caps never inflate the fraction, respelled stacking identities are
one trigger, guard/margin money is cross-checked against tick
geometry, external partials count toward tier cumulative splits,
and concurrent/reentrant layer triggers book exactly once.
"""
from __future__ import annotations

import threading
import time
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace as NS

import pytest

from goldenswing.backtest.harness import ExitConfig
from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.mt5_runner import MT5Runner
from goldenswing.execution.tick_manager import TickConfig, TickManager, layer_identity

PB = NS(name="pb")
SIG = NS(entry_ref=100.0, direction=1)
ACCT = {"balance": 10000.0, "equity": 10000.0,
        "free_margin": 9000.0}
SPEC = NS(volume_step=0.01, volume_min=0.01, volume_max=50.0,
          tick_size=0.01, tick_value=1.0,
          money_for_move=lambda dist, lots: dist * lots * 100.0)


def guard_runner(spec=SPEC):
    r = object.__new__(MT5Runner)
    r.cfg = NS(symbol="XAUUSD", risk_pct=0.02,
               margin_buffer_pct=5.0, margin_shield_pct=40.0)
    r.notes = []
    r.journal = NS(log_note=r.notes.append)
    r.executor = NS(symbol_spec=lambda s: spec)
    r.guards = NS(check_new_trade=lambda **kw: NS(
        allowed=True, reason=""), state={"consecutive_losses": 0},
        _state={}, halted=False)
    r._open_risk_state = lambda spec: (0.0, 0)
    r._open_slot_count = lambda: 0
    r._record_blocked = lambda *a: r.notes.append(a[0])
    r._alignment = NS(golden_swing=False)
    r.feed = NS(order_margin=lambda **kw: 10.0)
    return r


def dyn_runner(rows, *, risk_pct=0.02, streak=0):
    r = object.__new__(MT5Runner)
    r.cfg = NS(risk_pct=risk_pct)
    r.journal = NS(performance=lambda: NS(rows=rows))
    r.guards = NS(state={"consecutive_losses": streak})
    return r


def win_rows(n, pb="hot_scalp"):
    return [{"playbook": pb, "r_net": 2.0, "alert_id": f"a{i}",
             "pnl_money": 10.0, "direction": 1} for i in range(n)]


# ------------------------------------------------------- dynamic risk
def test_dynamic_duplicate_alert_rows_never_mint_kelly():
    # One winning trade replayed 30x under one alert_id is ONE
    # sample: below min_n, cold start — never the cap.
    row = {"playbook": "hot_scalp", "r_net": 2.0,
           "alert_id": "a1", "pnl_money": 10.0, "direction": 1}
    frac, ev = dyn_runner([dict(row) for _ in range(30)]) \
        ._dynamic_risk_fraction()
    assert frac == pytest.approx(0.01)
    assert ev.get("deduped_rows", 0) >= 29
    # Respelled alert_id is the same trade.
    rows = [dict(row, alert_id=f"A{sep}1")
            for sep in ("-", "_", " ", ".", "/")] * 6
    frac, _ = dyn_runner(rows)._dynamic_risk_fraction()
    assert frac == pytest.approx(0.01)
    # Honest distinct wins still earn the cap.  A reused
    # alert_id with a DIFFERENT outcome is ambiguous journal
    # corruption: slice A dedupes by alert_id regardless of
    # outcome (stricter, fail-closed), so it counts once.
    frac, _ = dyn_runner(win_rows(30))._dynamic_risk_fraction()
    assert frac == pytest.approx(0.02)
    rows = win_rows(19) + [dict(win_rows(1)[0], r_net=3.0,
                                pnl_money=15.0)]
    frac, ev = dyn_runner(rows)._dynamic_risk_fraction()
    assert ev["n"] == 19


def test_dynamic_lying_row_and_population_never_counted():
    class LyingDict(dict):
        def get(self, k, d=None):
            return "hot_scalp" if k == "playbook" else d

    rows = [LyingDict(playbook="other", r_net=2.0,
                      alert_id=f"x{i}") for i in range(30)]
    frac, _ = dyn_runner(rows)._dynamic_risk_fraction()
    assert frac == pytest.approx(0.01)
    # Explicit junk/empty population is not the hot_scalp default.
    r = dyn_runner(win_rows(30))
    for pb in ("", "  ", 123, b"hot_scalp", ["hot_scalp"]):
        frac, _ = r._dynamic_risk_fraction(playbook=pb)
        assert frac <= 0.01, pb


@pytest.mark.parametrize("cap", [Decimal("0.005"),
                                 Fraction(1, 200)])
def test_dynamic_decimal_dress_cap_binds(cap):
    # A desk cap in Decimal/Fraction dress read as junk and the
    # account cap sized 4x the desk ceiling.
    r = dyn_runner(win_rows(30, pb="desk_x"))
    frac, _ = r._dynamic_risk_fraction(playbook="desk_x", cap=cap)
    assert frac == pytest.approx(0.005)


def test_dynamic_junk_explicit_cap_fails_tight():
    r = dyn_runner(win_rows(30, pb="desk_x"))
    for cap in ("0.005", True, float("nan"), 0, -0.5):
        frac, _ = r._dynamic_risk_fraction(
            playbook="desk_x", cap=cap)
        assert frac <= 0.005, cap
    # Decimal account cap honoured, not loosened to the default.
    r = dyn_runner(win_rows(30), risk_pct=Decimal("0.005"))
    assert r._dynamic_risk_fraction()[0] == pytest.approx(0.005)


def test_dynamic_streak_dress_and_unreadable_throttles():
    rows = win_rows(30)
    # Stored streak in honest dress still throttles.
    for streak in (3, Decimal(3), Fraction(3, 1)):
        frac, _ = dyn_runner(rows, streak=streak) \
            ._dynamic_risk_fraction()
        assert frac == pytest.approx(0.01), streak
    # Junk/negative/float streak: unreadable state sizes
    # SMALLER (throttle), never silently unthrottled at cap.
    for streak in ("3", 2.9, -5, True, float("nan"), None):
        frac, _ev = dyn_runner(rows, streak=streak) \
            ._dynamic_risk_fraction()
        assert frac <= 0.01, streak
    # Honest zero streak: full fraction stands.
    assert dyn_runner(rows, streak=0) \
        ._dynamic_risk_fraction()[0] == pytest.approx(0.02)
    # Lying state dict hiding a real streak.
    class LyingDict(dict):
        def get(self, k, d=None):
            return 0

    r = dyn_runner(rows)
    r.guards = NS(state=LyingDict(consecutive_losses=5))
    assert r._dynamic_risk_fraction()[0] == pytest.approx(0.01)


def test_manifest_decimal_cap_binds(tmp_path):
    r = guard_runner()
    r.cfg = NS(journal_path=str(tmp_path / "j.jsonl"),
               risk_pct=Decimal("0.005"))
    r._dynamic_risk_fraction = lambda: (0.02, {"fraction": 0.02})
    frac, _ev = r._manifest_kelly_fraction()
    assert frac <= 0.005


# ------------------------------------------------------------ identity
@pytest.mark.parametrize("a,b", [
    ("t.1", "t-1"), ("t/1", "t-1"), ("t:1", "t-1"),
    ("t+1", "t-1"), ("t=1", "t-1"), ("t|1", "t-1"),
    ("t--1", "t-1"), ("-t-1-", "t-1"), ("t-01", "t-1"),
    ("t-001.00", "t-1"), ("t-\u0661", "t-1"),
    ("t-\u0967", "t-1"), ("mt5-pb-100.0", "mt5-pb-100"),
    ("t-\u0251", "t-a"), ("t-\u2113", "t-l"),
])
def test_layer_identity_respellings_one_trigger(a, b):
    assert layer_identity(a) == layer_identity(b)
    assert layer_identity(a)


def test_layer_identity_distinct_stays_distinct():
    assert layer_identity("t-1") != layer_identity("t-2")
    assert layer_identity("t-10") != layer_identity("t-1")


# ------------------------------------------------------- guard / margin
def test_guard_lying_spec_money_cross_checked():
    # money_for_move claims $0.01 for a $25 risk while its own
    # tick geometry prices $25 — the guard must not judge $0.01.
    spec = NS(volume_step=0.01, volume_min=0.01, volume_max=50.0,
              tick_size=0.01, tick_value=1.0,
              money_for_move=lambda dist, lots: 0.01)
    r = guard_runner(spec)
    seen = {}
    r.guards = NS(check_new_trade=lambda **kw: (
        seen.update(kw), NS(allowed=True, reason=""))[1],
        state={"consecutive_losses": 0}, halted=False)
    ok = r._check_risk_guards(PB, SIG, 0.05, 95.0, dict(ACCT))
    assert ok is False or seen.get("new_risk_money", 0) >= 25.0
    # Honest spec still passes.
    assert guard_runner()._check_risk_guards(
        PB, SIG, 0.05, 95.0, dict(ACCT)) is True


def test_open_risk_lying_spec_money_cross_checked():
    spec = NS(tick_size=0.01, tick_value=1.0,
              money_for_move=lambda dist, lots: 0.01)
    r = guard_runner(spec)
    del r._open_risk_state
    pos = NS(risk_price=5.0, volume=0.10)
    r.tick_manager = NS(tickets=lambda: [1],
                        position=lambda t: pos)
    r._foreign_positions = []
    open_risk, unstopped = r._open_risk_state(spec)
    assert open_risk >= 50.0 or unstopped >= 1


def test_margin_decimal_dress_and_direction():
    r = guard_runner()
    r.cfg.margin_shield_pct = Decimal(90)
    r.cfg.margin_buffer_pct = Decimal(5)
    acct = {"balance": Decimal(10000), "equity": Decimal(10000),
            "free_margin": Decimal(9000)}
    r.feed = NS(order_margin=lambda **kw: 10.0)
    # Shield 90%: post-free 8990/10000 < 90% — layer refused.
    # (Decimal shield read as junk -> 40% default passed it.)
    assert r._check_margin(PB, SIG, Decimal("0.05"), True,
                           acct) is False
    # Honest float path still passes at the 40% shield.
    r2 = guard_runner()
    assert r2._check_margin(PB, SIG, 0.05, True,
                            dict(ACCT)) is True
    # Float direction is junk shape, never a long.
    r3 = guard_runner()
    assert r3._check_margin(
        PB, NS(entry_ref=100.0, direction=1.0), 0.05, False,
        dict(ACCT)) is False


def test_open_slot_orphan_and_double_layer_pending():
    r = guard_runner()
    del r._open_slot_count
    r.tick_manager = NS(tickets=list)
    r._foreign_positions = []
    r._pending_orders = {7: NS(is_layer=True)}
    # A layer pending with no parent held is a committed slot.
    assert r._open_slot_count() == 1
    r.tick_manager = NS(tickets=lambda: [1])
    r._pending_orders = {7: NS(is_layer=True),
                         8: NS(is_layer=True)}
    # One layer rides the parent; the second is a slot.
    assert r._open_slot_count() == 2
    r._pending_orders = {7: NS(is_layer=True)}
    assert r._open_slot_count() == 1


# ---------------------------------------------------------------- tick
def tick_pos(volume=0.10):
    tm = TickManager(ExitConfig(partial_frac=0.5), TickConfig())
    req = OrderRequest(symbol="XAUUSD", direction=1,
                       volume=volume, stop_loss=95.0,
                       entry_ref=100.0, targets=[110.0], atr=2.0,
                       alert_id="a1", bar_index=0)
    pos = tm.open(ticket=1, request=req, fill_price=100.0,
                  entry_bar=0)
    return tm, pos


def test_tick_external_partial_counts_toward_tier_split():
    tm, pos = tick_pos(0.10)
    assert tm.book_external_partial(1, 0.04) is True
    acts = [a for a in tm.on_tick(1, 106.0) if a.kind == "partial"]
    # Tier 1 declares 50% of orig cumulative: 0.04 already
    # banked externally, so the tier leg is 0.01 — not 0.05.
    assert acts and acts[0].volume == pytest.approx(0.01)
    tm.apply(1, acts[0])
    assert pos.volume == pytest.approx(0.05)


def test_tick_external_partial_off_grid_refuses():
    tm, pos = tick_pos(0.10)
    for vol in (0.015, 0.001, 5e-324, Decimal("0.05")):
        # Decimal is honest dress and banks; dust/off-grid don't.
        ok = tm.book_external_partial(1, vol)
        if isinstance(vol, Decimal):
            assert ok is True
        else:
            assert ok is False, vol
    assert pos.volume == pytest.approx(0.05)


def test_runner_partial_off_grid_filled_refuses():
    r = guard_runner()
    r.cfg.symbol = "XAUUSD"
    r.executor = NS(
        symbol_spec=lambda s: SPEC,
        close_position=lambda t, volume=None: NS(
            ok=True, volume=0.015, price=105.0, ticket=t,
            retcode=10009))
    r._position_ctx = {}
    r._book_partial_leg = lambda *a, **k: 0.0
    r._log_management = lambda *a, **k: None
    r._fmt_leg_money = lambda leg: ""
    booked = []
    r.tick_manager = NS(
        book_external_partial=lambda t, v: booked.append(v))
    pos = NS(volume=0.10, entry_price=100.0, stop0=95.0,
             no_partial=False)
    assert r._runner_partial(1, pos, 0.5, "trim", {}, 105.0) \
        is False
    assert booked == []


# ---------------------------------------------------- stacking booking
def test_try_layer_concurrent_and_reentrant_exactly_once():
    r = guard_runner()
    r.journal = NS(log_note=lambda *a: None)
    state = {"bookings": 0, "inside": 0, "max_inside": 0,
             "consumed": False}
    lock = threading.Lock()

    def inner(pb, sig, stats, **kw):
        with lock:
            state["inside"] += 1
            state["max_inside"] = max(state["max_inside"],
                                      state["inside"])
        try:
            time.sleep(0.05)
            with lock:
                if not state["consumed"]:
                    state["consumed"] = True
                    state["bookings"] += 1
        finally:
            with lock:
                state["inside"] -= 1

    r._try_layer_locked = inner
    threads = [threading.Thread(
        target=r._try_layer, args=(PB, SIG, {}))
        for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert state["max_inside"] == 1
    assert state["bookings"] == 1

    # Reentrant callback on the same thread refuses, no nesting.
    calls = {"n": 0}

    def reentrant(pb, sig, stats, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            r._try_layer(pb, sig, {})
    r._try_layer_locked = reentrant
    r._try_layer(PB, SIG, {})
    assert calls["n"] == 1


def test_record_layer_fill_preserves_consumed_ledgers():
    r = guard_runner()
    r.journal = NS(log_note=lambda *a: None)
    pos = NS(direction=1, alert_id="parent-1",
             entry_price=100.0)
    base = NS(alert_id="parent-1")
    layer = NS(alert_id="MT5-pb-7-layer", entry=105.0,
               volume=0.02, sl=100.0)
    r.tick_manager = NS(
        tickets=lambda: [1], position=lambda t: pos,
        layers=lambda t: [base, layer]
        if getattr(r, "_added", False) else [base],
        add_layer=lambda *a, **k: (
            setattr(r, "_added", True), layer)[1],
        effective_stop=lambda t: None,
        is_fixed_bracket=lambda t: False)
    r._pool_book_layer = lambda *a, **k: True
    r._send_alert = lambda *a, **k: None
    r._last_tick = {"mid": 106.0}
    r._layer_trigger_ids = {1: frozenset({"old-trigger"})}
    r._funded_events = {1: frozenset({"old-event"})}
    sig = NS(direction=1, index=7, timestamp=None)
    r._record_layer_fill(
        "pb", sig, fill=105.0, lots=0.02, stop0=100.0,
        stats={}, funding_events=[
            NS(key="new-event", invalidation=None,
               kind="funding")])
    triggers = r._layer_trigger_ids[1]
    funded = r._funded_events[1]
    assert "old-trigger" in triggers
    assert any("7" in str(t) for t in triggers)
    assert "old-event" in funded and "new-event" in funded


def test_pool_book_layer_exception_drains_not_propagates():
    r = guard_runner()
    pool = NS(budget=100.0,
              consumption=lambda: 40.0,
              authorize=lambda *a: (_ for _ in ()).throw(
                  RuntimeError("ledger died")))
    r._pools = {1: pool}
    ok = r._pool_book_layer(1, lots=0.02, entry=105.0,
                            stop=100.0, direction=1,
                            alert_id="layer-1")
    assert ok is False
    assert pool.budget == pytest.approx(40.0)


def test_forged_runner_lock_replaced():
    from goldenswing.execution.mt5_runner import _runner_lock

    class FakeCM:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    r = guard_runner()
    r._mutation_lock = FakeCM()
    lock = _runner_lock(r, "_mutation_lock")
    assert type(lock) is type(threading.RLock())
    # Reentrant: the real lock nests on one thread.
    with lock, lock:
        pass
