"""Risk/sizing audit lane pins (2026-12-13).

Defects proven on main 8287c75 before the fix:
- friction gate accepted bool/string/negative prices and a zero
  spread as a measured pass;
- RiskPool.move_stop accepted a zero stop (short) and refunded
  consumption, and accepted widening back within the friction
  reserve despite the tightening-only contract;
- _open_risk_state read NaN risk_price/entry/volume as zero
  exposure (not unstopped), raised on a junk foreign SL, and
  ignored stopped foreign positions on other symbols entirely
  (no risk money, no slot);
- _dynamic_risk_fraction let a signal-carried risk_cap exceed
  the account cap cfg.risk_pct.
"""
from types import SimpleNamespace as NS

import pytest

from goldenswing.execution.friction_gate import assess_entry_friction
from goldenswing.execution.risk import gold_spec
from goldenswing.live.sizing import RiskPool

NAN = float("nan")
INF = float("inf")


# ------------------------------------------------------------ friction
@pytest.mark.parametrize("kw", [
    {"entry": True, "stop": 0.5, "spread_price": 0.01},
    {"entry": 3738.0, "stop": 3730.0, "spread_price": "0.24"},
    {"entry": "3738", "stop": 3730.0, "spread_price": 0.24},
    {"entry": -3738.0, "stop": -3746.0, "spread_price": 0.24},
    {"entry": 3738.0, "stop": 3730.0, "spread_price": 0.0},
    {"entry": 3738.0, "stop": 3730.0, "spread_price": True},
    {"entry": 3738.0, "stop": 3730.0, "spread_points": 0, "point": 0.001},
    {"entry": 3738.0, "stop": 3730.0, "spread_points": "240", "point": 0.001},
])
def test_friction_degenerate_inputs_refuse(kw):
    assert assess_entry_friction(**kw).refused


def test_friction_honest_pass_still_passes():
    v = assess_entry_friction(entry=3738.0, stop=3730.0,
                              spread_price=0.24)
    assert not v.refused and abs(v.ratio - 0.03) < 1e-9
    v = assess_entry_friction(entry=3738.0, stop=3730.0,
                              spread_points=240, point=0.001)
    assert not v.refused


# ------------------------------------------------------------ RiskPool
def test_move_stop_zero_stop_refused_no_refund():
    pool = RiskPool(1000)
    assert pool.authorize("a", 0.1, 3738, 3746, -1, gold_spec())
    before = pool.consumption()
    with pytest.raises(ValueError):
        pool.move_stop("a", 0)
    assert pool.consumption() == before
    assert pool.state()["layers"]["a"]["stop"] == 3746.0


def test_move_stop_widening_within_reserve_refused():
    pool = RiskPool(1000)
    assert pool.authorize("b", 0.1, 3738, 3730, 1, gold_spec())
    pool.move_stop("b", 3738)          # breakeven: accounted = reserve
    with pytest.raises(ValueError):
        pool.move_stop("b", 3737.9)    # widening, however small
    assert pool.state()["layers"]["b"]["stop"] == 3738.0


def test_move_stop_tightening_still_works():
    pool = RiskPool(1000)
    assert pool.authorize("c", 0.1, 3738, 3730, 1, gold_spec())
    refund = pool.move_stop("c", 3734)
    assert refund > 0
    assert pool.state()["layers"]["c"]["stop"] == 3734.0


# ------------------------------------------------- open risk accounting
def _runner(tickets, foreign, executor=None):
    from goldenswing.execution.mt5_runner import MT5Runner
    tm = NS(tickets=lambda: list(tickets),
            position=lambda t: tickets[t])
    fake = NS(tick_manager=tm, _foreign_positions=foreign,
              _pending_orders={}, cfg=NS(symbol="XAUUSDm"),
              executor=executor)
    return MT5Runner, fake


@pytest.mark.parametrize("pos", [
    NS(risk_price=NAN, entry_price=3738.0, volume=0.1),
    NS(risk_price=INF, entry_price=3738.0, volume=0.1),
    NS(risk_price=3730.0, entry_price=NAN, volume=0.1),
    NS(risk_price=3730.0, entry_price=3738.0, volume=NAN),
    NS(risk_price=3730.0, entry_price=3738.0, volume=0.0),
    NS(risk_price="3730", entry_price=3738.0, volume=0.1),
])
def test_held_unreadable_position_counts_unstopped(pos):
    cls, fake = _runner({1: pos}, [])
    open_risk, unstopped = cls._open_risk_state(fake, gold_spec())
    assert unstopped == 1 and open_risk == 0.0


def test_held_honest_position_counts_risk():
    cls, fake = _runner(
        {1: NS(risk_price=3730.0, entry_price=3738.0, volume=0.1)}, [])
    open_risk, unstopped = cls._open_risk_state(fake, gold_spec())
    assert unstopped == 0 and open_risk == pytest.approx(80.0)


@pytest.mark.parametrize("sl", ["junk", NAN, INF, -5.0, True])
def test_foreign_junk_sl_unstopped_never_raises(sl):
    cls, fake = _runner({}, [NS(sl=sl, symbol="XAUUSDm",
                                entry_price=3738.0, volume=0.1)])
    open_risk, unstopped = cls._open_risk_state(fake, gold_spec())
    assert unstopped == 1 and open_risk == 0.0


def test_foreign_other_symbol_stopped_counts():
    from goldenswing.execution.risk import SymbolSpec
    eur = SymbolSpec(name="EURUSD", tick_value=1.0, tick_size=0.0001)
    executor = NS(symbol_spec=lambda s: eur)
    foreign = [NS(sl=1.05, symbol="EURUSD", entry_price=1.08,
                  volume=1.0)]
    cls, fake = _runner({}, foreign, executor=executor)
    open_risk, unstopped = cls._open_risk_state(fake, gold_spec())
    assert unstopped == 0 and open_risk == pytest.approx(300.0)
    assert cls._open_slot_count(fake) == 1


def test_foreign_other_symbol_unreadable_spec_unstopped():
    def boom(symbol):
        raise RuntimeError("no spec")
    foreign = [NS(sl=1.05, symbol="EURUSD", entry_price=1.08,
                  volume=1.0)]
    cls, fake = _runner({}, foreign,
                        executor=NS(symbol_spec=boom))
    open_risk, unstopped = cls._open_risk_state(fake, gold_spec())
    assert unstopped == 1 and open_risk == 0.0
    assert cls._open_slot_count(fake) == 1


# ------------------------------------------------------- kelly cap clamp
def test_signal_risk_cap_cannot_exceed_account_cap():
    from goldenswing.execution.mt5_runner import MT5Runner
    fake = NS(cfg=NS(risk_pct=0.02),
              journal=NS(performance=lambda: NS(rows=[
                  {"playbook": "desk_x", "r_net": 2.0}] * 30)),
              guards=NS(state={"consecutive_losses": 0}))
    fraction, _ev = MT5Runner._dynamic_risk_fraction(
        fake, playbook="desk_x", cap=0.50)
    assert 0 < fraction <= 0.02


@pytest.mark.parametrize("cap", [NAN, INF, -0.5, 0, "junk", True])
def test_signal_risk_cap_junk_falls_back_to_account_cap(cap):
    from goldenswing.execution.mt5_runner import MT5Runner
    fake = NS(cfg=NS(risk_pct=0.02),
              journal=NS(performance=lambda: NS(rows=[])),
              guards=NS(state={"consecutive_losses": 0}))
    fraction, _ev = MT5Runner._dynamic_risk_fraction(
        fake, playbook="desk_x", cap=cap)
    assert 0 < fraction <= 0.02
