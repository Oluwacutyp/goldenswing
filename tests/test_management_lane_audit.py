"""Management lane audit: degenerate config/tick/layer/apply paths
never fabricate management actions or poison tracked state."""
import math

from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.manager import ExitStepper
from goldenswing.execution.tick_manager import (
    TickAction,
    TickConfig,
    TickManager,
    sl_level_valid,
)

NAN, INF = float("nan"), float("inf")


def _req(**kw):
    d = {"symbol": "XAUUSDm", "direction": 1, "volume": 0.10,
             "stop_loss": 4290.0, "targets": [4320.0], "atr": 5.0,
             "alert_id": "a1", "bar_index": 100}
    d.update(kw)
    return OrderRequest(**d)


def _mgr(cfg=None, **rkw):
    m = TickManager(tick=cfg) if cfg else TickManager()
    m.open(ticket=1, request=_req(**rkw), fill_price=4300.0,
           entry_bar=100, now=1000.0)
    return m


def test_degenerate_config_reads_as_default():
    assert TickConfig(breakeven_trigger_r=-1).breakeven_trigger_r == 1.0
    assert TickConfig(breakeven_offset_r=INF).breakeven_offset_r == 0.0
    assert TickConfig(panic_severity=-1).panic_severity == 1.5
    assert TickConfig(panic_mult=0).panic_mult == 3.0
    assert TickConfig(scalp_cap_minutes=NAN).scalp_cap_minutes == 15.0
    assert TickConfig(profit_lock_enabled="false").profit_lock_enabled
    assert TickConfig(partial_tiers=((1.0, 2.0), (-1.0, 0.5),
                                     (2.0, NAN))).partial_tiers == ()
    assert TickConfig(time_exit_bars={"range": 0}).time_exit_bars is None
    assert TickConfig(
        profit_lock_earned_playbooks="hot_scalp"
    ).profit_lock_earned_playbooks == ("hot_scalp",)
    # No immediate breakeven/panic/scalp-cap on an adverse tick.
    m = _mgr(TickConfig(breakeven_trigger_r=-1, panic_severity=-1,
                        scalp_cap_minutes=-1))
    m.position(1).is_scalp = True
    assert m.on_tick(1, 4295.0, now=1001.0) == []
    assert m.on_bar_close(1, 101, "range") == []


def test_corrupt_tick_and_geometry_absent():
    for price in (NAN, INF, -INF, -5.0, 0.0, "x", None, True):
        m = _mgr()
        assert m.on_tick(1, price, now=1001.0) == []
        assert m.position(1).best_r == 0.0
    for kw in ({"volume": NAN}, {"volume": -0.1}, {"direction": 2},
               {"stop_loss": NAN}):
        m = _mgr(**kw)
        assert m.on_tick(1, 4315.0, now=1001.0) == []
    # inf ATR = unknown ATR, buffered stop = raw invalidation.
    m = _mgr(atr=INF)
    assert m.position(1).stop0 == 4290.0
    assert all(math.isfinite(a.level or 0)
               for a in m.on_tick(1, 4315.0, now=1001.0))
    # Degenerate broker SL falls back to stop0, never inf/NaN.
    for bs in (NAN, INF, -1.0):
        m = TickManager()
        m.open(ticket=1, request=_req(), fill_price=4300.0,
               entry_bar=100, broker_sl=bs, now=1000.0)
        assert m.effective_stop(1) == m.position(1).stop0


def test_layer_validation():
    m = _mgr()
    for kw in ({"entry": 4310, "volume": -0.05, "sl": 4300},
               {"entry": 4310, "volume": NAN, "sl": 4300},
               {"entry": 4310, "volume": 0.05, "sl": 4320},
               {"entry": INF, "volume": 0.05, "sl": 4300}):
        assert m.add_layer(1, **kw) is None
    assert m.position(1).volume == 0.10
    assert m.add_layer(1, entry=4310, volume=0.05, sl=4300) is not None
    assert abs(m.position(1).volume - 0.15) < 1e-9


def test_apply_never_loosens_or_poisons():
    m = _mgr()
    m.apply(1, TickAction("modify_sl", level=4200.0, reason="trail"))
    assert m.effective_stop(1) == m.position(1).stop0
    m.apply(1, TickAction("modify_sl", level=NAN, reason="breakeven"))
    assert m.be_state(1)["done"] is False
    m.apply(1, TickAction("partial", volume=-0.05, reason="partial"))
    m.apply(1, TickAction("partial", volume=INF,
                          reason="partial_tier_1"))
    assert m.position(1).volume == 0.10
    assert m.position(1).tiers_done == 0
    m.add_layer(1, entry=4310, volume=0.05, sl=4300)
    m.apply(1, TickAction("layer_stop", level=9999.0, volume=0.01,
                          reason="layer_stop"))
    assert abs(m.position(1).volume - 0.15) < 1e-9 and len(m.layers(1)) == 2
    assert m.book_external_partial(1, -0.05) is False
    assert m.bank_leg(1, volume=0.05, price=4310, entry=4300,
                      stop=4290, pnl_money=INF)
    assert m.position(1).banked_pnl is None


def test_narrative_and_ladder_junk_total():
    for plan in ({"breakeven_at_r": NAN}, {"trail_step_atr": -1},
                 {"tp1_r": "x", "tp1_pct": 0.5},
                 {"time_stop_h1": "x"}, {"time_stop_h1": 0},
                 {"trail_cap_price": NAN}):
        m = _mgr()
        m.attach_narrative_plan(1, plan, atr=5.0)
        acts = m.on_tick(1, 4320.0, now=1001.0)
        assert all(math.isfinite(a.level or 0) for a in acts)
        assert m.on_bar_close(1, 101) == []
    m = TickManager()
    m.open(ticket=1, request=_req(), fill_price=4300.0, entry_bar=100,
           now=1000.0, ladder_tiers=(("x", 0.5),))
    acts = m.on_tick(1, 4320.0, now=1001.0)
    assert not [a for a in acts if a.kind == "partial"]


def test_stepper_corrupt_bar_absent():
    s = ExitStepper()
    pos = s.open(ticket=1, request=_req(), fill_price=4300.0,
                 entry_bar=100)
    assert s.step(pos, {"open": 4300, "high": INF, "low": 4299,
                        "close": 4310}, 101) == []
    assert pos.best_r == 0.0 and pos.bars_held == 0
    assert s.step(pos, {"open": 4300}, 102) == []
    assert sl_level_valid(1, 4290, 4300, 4301, -1) is False
    assert sl_level_valid(1, NAN, 4300, 4301, 0.1) is False
