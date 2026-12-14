"""Mgmt2 lane audit: management lifecycle defects.

- set_protection must never widen a profit-locked stop (the old
  abs-distance-from-entry check let long 105 -> 96 through).
- adopt() degenerate broker rows raise ValueError (never TypeError
  escaping reconcile, never bool geometry); junk SL/TP is absent.
- An adopted position whose broker SL sits exactly at entry
  (breakeven) still gets its stop_hit safety net; a naked adopted
  position (no broker SL) never fabricates one.
- note_external_stop with a junk level changes nothing.
- ExitStepper never emits/marks a zero-volume partial.
- Wrong-side SL candidates stay gated by sl_level_valid (step9
  stand-down contract).
"""
import math

import pytest

from goldenswing.backtest.harness import ExitConfig
from goldenswing.execution.manager import ExitStepper, TrackedPosition
from goldenswing.execution.tick_manager import TickManager


def _adopt(tm, ticket=1, direction=1, sl=95.0, entry=100.0, vol=0.1):
    return tm.adopt(ticket=ticket, symbol="XAUUSDm", direction=direction,
                    volume=vol, entry_price=entry, sl=sl)


def test_set_protection_never_widens_profit_locked_stop():
    tm = TickManager()
    _adopt(tm, sl=105.0)  # long, stop locked above entry
    assert tm.set_protection(1, sl=96.0) is False
    assert tm.effective_stop(1) == 105.0
    assert tm.set_protection(1, sl=106.0) is True
    assert tm.effective_stop(1) == 106.0
    tm2 = TickManager()
    _adopt(tm2, direction=-1, sl=95.0)  # short, locked below entry
    assert tm2.set_protection(1, sl=104.0) is False
    assert tm2.effective_stop(1) == 95.0


def test_set_protection_tightening_still_works():
    tm = TickManager()
    _adopt(tm, sl=95.0)
    assert tm.set_protection(1, sl=97.0) is True
    assert tm.set_protection(1, sl=94.0) is False


@pytest.mark.parametrize("kw", [
    {"volume": None}, {"volume": "x"}, {"volume": True},
    {"volume": float("nan")}, {"entry_price": None},
    {"entry_price": True}, {"direction": True}, {"direction": 0},
])
def test_adopt_degenerate_raises_value_error(kw):
    base = {"ticket": 1, "symbol": "X", "direction": 1, "volume": 0.1,
            "entry_price": 100.0, "sl": 95.0}
    base.update(kw)
    with pytest.raises(ValueError):
        TickManager().adopt(**base)


def test_adopt_junk_sl_tp_is_absent_not_crash():
    tm = TickManager()
    pos = tm.adopt(ticket=1, symbol="X", direction=1, volume=0.1,
                   entry_price=100.0, sl="junk", tp=float("inf"))
    assert pos.targets == ()
    assert tm.effective_stop(1) == 100.0  # naked: entry placeholder


def test_adopted_breakeven_stop_still_safety_nets():
    tm = TickManager()
    _adopt(tm, sl=100.0)  # SL exactly at entry, risk_price 0
    acts = tm.on_tick(1, 99.0)
    assert [a.kind for a in acts] == ["stop_hit"]
    assert acts[0].level == 100.0
    # favourable tick: no fabricated management from zero risk
    assert tm.on_tick(1, 110.0) == []


def test_naked_adopted_never_fabricates_stop_hit():
    tm = TickManager()
    _adopt(tm, sl=None)
    assert tm.on_tick(1, 90.0) == []
    assert tm.on_tick(1, 110.0) == []


def test_note_external_stop_junk_level_changes_nothing():
    tm = TickManager()
    _adopt(tm, sl=95.0)
    assert tm.note_external_stop(1, float("nan")) is False
    assert tm.effective_stop(1) == 95.0
    assert tm.note_external_stop(1, -5.0) is False
    assert tm.effective_stop(1) == 95.0
    # genuine removal still records
    assert tm.note_external_stop(1, None) is True


def test_stepper_zero_volume_partial_not_emitted():
    st = ExitStepper(ExitConfig(partial_frac=0.0))
    pos = TrackedPosition(
        ticket=5, symbol="X", direction=1, volume=0.1, orig_volume=0.1,
        entry_price=100.0, signal_bar=0, entry_bar=0, invalidation=95.0,
        stop0=95.0, risk_price=5.0, partial_price=105.0)
    events = st.step(pos, {"open": 100, "high": 106, "low": 99,
                           "close": 105}, 1)
    assert [e for e in events if e.kind == "partial"] == []
    assert pos.partial_done is False


def test_wrong_side_candidate_gated_by_sl_level_valid():
    # Designed contract (step9): on_tick still emits the armed
    # candidate when price retraces; the runner's sl_level_valid
    # gate stands it down (journaled once) and the failure
    # window bounds retries.  Pin the gate half here.
    from goldenswing.execution.tick_manager import sl_level_valid
    tm = TickManager()
    _adopt(tm, sl=95.0)
    tm.on_tick(1, 110.0)  # best_r 2R arms breakeven/trail
    acts = tm.on_tick(1, 99.0)  # retraced below entry, above stop
    mods = [a for a in acts if a.kind == "modify_sl"]
    assert mods and all(
        not sl_level_valid(1, a.level, bid=99.0, ask=99.2, margin=0.0)
        for a in mods)


def test_stop_never_widens_or_goes_nonfinite_over_ticks():
    tm = TickManager()
    _adopt(tm, sl=95.0)
    last = 95.0
    for price in (101.0, 105.0, 110.0, 108.0, 115.0, 112.0, 120.0):
        for act in tm.on_tick(1, price):
            if act.kind == "modify_sl":
                assert math.isfinite(act.level) and act.level > last
                tm.apply(1, act)
                last = act.level
    assert tm.effective_stop(1) == last > 95.0
