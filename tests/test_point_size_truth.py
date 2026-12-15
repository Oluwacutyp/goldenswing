"""Point-size truth (2026-12-12 lane): XAUUSDm is quoted to 3
decimals — point = 0.001, digits = 3 (Dec-11 MT5 export: tick
ask-bid median $0.20, bar spread column median 240 points =
$0.24, closes like 3721.496).

The live demo path reads point/digits from the broker's
symbol_info (MT5Executor.symbol_spec), so the wrong 0.01/2
defaults never reached a live friction/sizing decision.  But
every non-broker consumer of the fallback spec (paper, backtest
SimExecutor, acceptance, episode replay, script fakes) carried
the 10x error into the friction gate's points path: a median
240-point spread normalized to $2.40 instead of $0.24 and
refused any stop under $24.  These pins keep the fallback true
and prove the broker override is what runs live.
"""
from types import SimpleNamespace

import pytest

from goldenswing.execution.friction_gate import assess_entry_friction
from goldenswing.execution.mt5 import MT5Executor
from goldenswing.execution.risk import SymbolSpec, gold_spec, size_position


def test_gold_spec_carries_real_xauusdm_point_and_digits():
    spec = gold_spec()
    assert spec.point == 0.001
    assert spec.digits == 3


def test_symbol_spec_defaults_are_the_real_gold_quote():
    spec = SymbolSpec(name="XAUUSDm", tick_value=1.0, tick_size=0.01)
    assert spec.point == 0.001
    assert spec.digits == 3


def test_median_240_point_spread_normalizes_to_24_cents():
    # The Dec-11 export median, through the fallback spec's point:
    # 240 x 0.001 = $0.24.  Against a $5 stop that is ratio 0.048
    # (passes); the old 0.01 point read $2.40 / $5 = 0.48 and
    # refused a healthy entry.
    v = assess_entry_friction(entry=3720.0, stop=3715.0,
                              spread_points=240,
                              point=gold_spec().point)
    assert v.spread_price == pytest.approx(0.24)
    assert v.ratio == pytest.approx(0.048)
    assert not v.refused


def test_genuinely_wide_points_spread_still_refuses():
    # 3000 points = $3.00 against a $10 stop: ratio 0.30 > 0.10.
    # The threshold did not move — only the unit truth did.
    v = assess_entry_friction(entry=3720.0, stop=3710.0,
                              spread_points=3000,
                              point=gold_spec().point)
    assert v.spread_price == pytest.approx(3.00)
    assert v.refused and v.reason_code == "risk.friction"


def test_sizing_money_math_unchanged_by_point_truth():
    # Sizing reads tick_size/tick_value ($100 per $1 move per lot),
    # never point — the point fix must not move a single lot.
    spec = gold_spec()
    assert spec.risk_per_lot(10.0) == pytest.approx(1000.0)
    r = size_position(balance=10_000.0, risk_pct=0.01,
                      entry=3720.0, stop=3710.0, spec=spec)
    assert r.lots == pytest.approx(0.10)
    assert r.risk_money == pytest.approx(100.0)


class _BrokerInfo:
    """symbol_info stand-in.  The point/digits pair is injectable
    so the override pin can use values that differ from the
    fallback default — a passing read can then only have come
    from the broker."""

    def __init__(self, point=0.001, digits=3, tick_size=0.001,
                 tick_value=0.1):
        self._point = point
        self._digits = digits
        self._tick_size = tick_size
        self._tick_value = tick_value

    def symbol_info(self, symbol):
        return SimpleNamespace(
            trade_tick_value=self._tick_value,
            trade_tick_size=self._tick_size,
            volume_min=0.01, volume_max=50.0, volume_step=0.01,
            digits=self._digits, point=self._point, filling_mode=3,
            trade_stops_level=240, trade_freeze_level=0)


def test_live_spec_point_and_digits_come_from_broker_symbol_info():
    spec = MT5Executor(mt5_module=_BrokerInfo()).symbol_spec("XAUUSDm")
    assert spec.point == 0.001
    assert spec.digits == 3
    assert spec.tick_size == 0.001
    assert spec.tick_value == 0.1
    # Broker tick pair keeps the same $100-per-$1-per-lot ratio.
    assert spec.risk_per_lot(10.0) == pytest.approx(1000.0)
    # And the broker wins over the fallback default in BOTH
    # directions: a (hypothetical) 2-digit broker quote is honored
    # as-is — symbol_info is the source of truth, the corrected
    # gold_spec default is only the no-broker fallback.
    # A coherent 2-digit broker: tick_size scales with point
    # (tick below point is impossible and rightly corrupt).
    other = MT5Executor(
        mt5_module=_BrokerInfo(point=0.01, digits=2,
                               tick_size=0.01, tick_value=1.0)
    ).symbol_spec("XAUUSD")
    assert other.point == 0.01 and other.digits == 2


def test_sl_constraints_point_comes_from_broker_symbol_info():
    cons = MT5Executor(mt5_module=_BrokerInfo()).sl_constraints("XAUUSDm")
    assert cons == {"stops_level_points": 240,
                    "freeze_level_points": 0, "point": 0.001}
    # 240 stops-level points at the broker point = $0.24 of margin,
    # not $2.40.
    assert cons["stops_level_points"] * cons["point"] == \
        pytest.approx(0.24)
