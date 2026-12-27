"""Risk round17c: nested spec twins + sealed twin cache.

A tighter volume cap stated past the one-level meta
read (inner dict, list, nested object) sized at the
looser exact cap, and a planted plain/old-formula
_SPEC_TWIN_CACHE entry minted that cap or crashed
sizing.  Entries now carry a keyed per-process stamp;
unstamped entries recompute.  Registry/invariants and
honest nested telemetry stand.
"""
import hashlib

import pytest

from goldenswing.execution import risk as risk_mod
from goldenswing.execution.playbook_registry import _BY_NAME
from goldenswing.execution.risk import RiskConfig, size_position


class _Obj:
    pass


class _Spec:
    name = "XAUUSD"
    tick_value = 1.0
    tick_size = 0.01
    volume_min = 0.01
    volume_max = 50.0
    volume_step = 0.01


def _lots(spec):
    return size_position(
        balance=100_000, risk_pct=0.03, entry=4000,
        stop=3990, spec=spec).lots


@pytest.mark.parametrize("meta", [
    {"inner": {"sealed_volume_max": 0.01}},
    [{"sealed_volume_max": 0.01}],
    {"x": [{"volume_max": 0.01}]},
    {"inner": {"accepted_volume_max": 0.01}},
])
def test_nested_spec_twin_tighter_binds(meta):
    spec = _Spec()
    spec.meta = meta
    assert _lots(spec) == 0.01


def test_nested_object_spec_twin_binds():
    obj = _Obj()
    obj.sealed_volume_max = 0.01
    spec = _Spec()
    spec.meta = obj
    assert _lots(spec) == 0.01
    obj = _Obj()
    obj.inner = {"volume_max": 0.01}
    spec = _Spec()
    spec.meta = obj
    assert _lots(spec) == 0.01


def test_honest_nested_spec_telemetry_stands():
    spec = _Spec()
    spec.meta = {"sealed_volume": 3,
                 "registered_agent": "x",
                 "pass_rate": 0.87}
    assert _lots(spec) == 3.0


@pytest.mark.parametrize("planted", [
    (),
    ("volume_min",),
    ((), hashlib.sha256(b"").hexdigest()),
    (("volume_min",), "0" * 64),
    "volume_max",
])
def test_planted_twin_cache_recomputes(planted):
    saved = dict(risk_mod._SPEC_TWIN_CACHE)
    try:
        risk_mod._SPEC_TWIN_CACHE.clear()
        risk_mod._SPEC_TWIN_CACHE.update(saved)
        risk_mod._SPEC_TWIN_CACHE[
            "sealed_volume_max"] = planted
        spec = _Spec()
        spec.sealed_volume_max = 0.01
        assert _lots(spec) == 0.01
    finally:
        risk_mod._SPEC_TWIN_CACHE.clear()
        risk_mod._SPEC_TWIN_CACHE.update(saved)


def test_registry_and_invariants():
    assert len(_BY_NAME) == 139
    cfg = RiskConfig()
    assert cfg.max_drawdown_pct == 0.15
    assert cfg.max_positions == 3
    assert cfg.max_consecutive_losses == 6
