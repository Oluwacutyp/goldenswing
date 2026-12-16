"""Exec2 lane: degenerate execution inputs fail closed, never crash,
never fabricate an order (NaN/inf/bool/str/1e308/huge-int)."""
import math

import pytest

from goldenswing.execution.entry_gates import (
    EntryGate,
    EntryGateConfig,
    session_multiplier,
    signal_fingerprint,
)
from goldenswing.execution.executor import OrderRequest, validate_order_request
from goldenswing.execution.risk import SymbolSpec, gold_spec, size_position
from goldenswing.execution.validity import (
    Evidence,
    EvidenceWeights,
    ValidityState,
    rejudge,
)

HUGE = 10 ** 400
BASE = {"symbol": "XAUUSDm", "direction": 1, "volume": 0.01,
        "stop_loss": 3720.0, "entry_ref": 3738.0,
        "take_profit": 3760.0}


def _refused(**kw):
    r = validate_order_request(OrderRequest(**{**BASE, **kw}))
    assert r is not None and not r.ok and r.reason_code
    return r


def test_sane_request_passes():
    assert validate_order_request(OrderRequest(**BASE)) is None
    assert validate_order_request(OrderRequest(
        **BASE, order_kind="limit", order_price=3730.0,
        targets=[3760.0, 3780.0], alert_id="a1",
        comment="GS a1")) is None


@pytest.mark.parametrize("field", ["volume", "stop_loss", "take_profit"])
@pytest.mark.parametrize("junk", ["3738", HUGE, -HUGE, b"1"])
def test_string_and_huge_prices_refused(field, junk):
    _refused(**{field: junk})


@pytest.mark.parametrize("field", ["entry_ref", "atr", "risk_money"])
@pytest.mark.parametrize("junk", [float("nan"), float("inf"), True,
                                  "3738", -1, HUGE, [], None])
def test_aux_numeric_fields_refused(field, junk):
    _refused(**{field: junk})


@pytest.mark.parametrize("junk", [float("nan"), True, 123, None, [],
                                  "x" * 5000])
def test_comment_and_alert_id_shapes(junk):
    _refused(comment=junk)
    _refused(alert_id=junk)


@pytest.mark.parametrize("junk", ["MARKET", "pending", "", None, 1, True])
def test_order_kind_closed_set(junk):
    _refused(order_kind=junk)


@pytest.mark.parametrize("junk", [[float("nan")], ["3760"], [True],
                                  "3760", 3760.0, None, [HUGE]])
def test_targets_shapes_refused(junk):
    _refused(targets=junk)


@pytest.mark.parametrize("junk", [HUGE, 2 ** 64, -1, True, "7", 1.5])
def test_magic_bounded(junk):
    _refused(magic=junk)


@pytest.mark.parametrize("junk", [-1, True, "3", float("nan"), HUGE])
def test_bar_index_bounded(junk):
    _refused(bar_index=junk)


def test_size_position_overflow_refuses_not_raises():
    spec = SymbolSpec(name="X", tick_value=1.0, tick_size=0.01,
                      volume_min=0.01, volume_max=1e308,
                      volume_step=0.01)
    r = size_position(balance=1e308, risk_pct=0.25, entry=3738.0,
                      stop=3720.0, spec=spec)
    assert r.lots == 0.0 and r.reason
    r = size_position(balance=HUGE, risk_pct=0.01, entry=3738.0,
                      stop=3720.0, spec=gold_spec())
    assert r.lots == 0.0 and r.reason


def test_validity_huge_int_neutral_not_crash():
    assert Evidence("x", HUGE).value == 0.0
    assert Evidence("x", 0.5, force=-HUGE).force == 0.0
    assert EvidenceWeights(weights={"x": HUGE}).weight("x") == 1.0
    v = rejudge(ValidityState(log_odds=HUGE),
                [Evidence("x", 1.0)], EvidenceWeights())
    assert math.isfinite(v.conviction)


def test_entry_gate_degenerate_clock_and_config():
    gate = EntryGate(EntryGateConfig(max_daily_trades=True,
                                     loss_cooldown_sec=HUGE))
    for now in (True, HUGE, 1e308, float("nan"), "now", None):
        ok, reason = gate.check_new_entry(now, "fp")
        assert not ok and reason == "bad_clock"
        gate.record_open(now, "fp")  # must not raise
    assert signal_fingerprint("p", 1, HUGE, 3720).endswith(
        ":invalid:3720.000")
    assert session_multiplier(None, {"x": HUGE}) == 1.0
