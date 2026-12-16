"""Size4 slice C: degenerate fail-closed audit of sizing-adjacent
execution guards (executor volume/geometry, friction gate, entry
gates).  Probe-confirmed pre-fix on a5d10c3 (probe_c.py): volume
1e308/epsilon, wrong-side + epsilon stop/TP, forged friction pass,
NaN caps reading unlimited, and open_risk understating unreadable
books all passed; hostile shapes raised into the order path."""
from datetime import datetime, timezone
from types import SimpleNamespace as NS

import pytest

from goldenswing.execution.entry_gates import (
    EntryGate,
    EntryGateConfig,
    session_multiplier,
    signal_fingerprint,
)
from goldenswing.execution.executor import (
    Executor,
    OrderRequest,
    Position,
    validate_order_request,
)
from goldenswing.execution.friction_gate import (
    FrictionAssessment,
    assess_entry_friction,
)
from goldenswing.execution.risk import gold_spec

NAN, INF = float("nan"), float("inf")
BASE = {"symbol": "XAUUSDm", "direction": 1, "volume": 0.01,
        "stop_loss": 3720.0, "entry_ref": 3738.0,
        "take_profit": 3760.0}
T0 = 1_699_950_000.0


def _req(**kw):
    return OrderRequest(**{**BASE, **kw})


def _refused(**kw):
    r = validate_order_request(_req(**kw))
    assert r is not None and not r.ok and r.reason_code
    return r


class _EvilFloat:
    def __float__(self):
        raise RuntimeError("boom")


class _EvilEq:
    def __eq__(self, other):
        raise RuntimeError("boom")
    __hash__ = object.__hash__


class _EvilBool:
    def __bool__(self):
        raise RuntimeError("boom")


# ------------------------------------------------------------ executor
def test_sane_request_and_pending_breakout_still_pass():
    assert validate_order_request(_req()) is None
    # Breakout stop legitimately sits beyond entry_ref; geometry
    # is judged against the resting pending price.
    assert validate_order_request(_req(
        order_kind="stop", order_price=3750.0, stop_loss=3740.0,
        take_profit=3780.0)) is None
    assert validate_order_request(_req(volume=100.0)) is None
    assert validate_order_request(_req(volume=0.005)) is None


@pytest.mark.parametrize("volume", [100.01, 10_000.0, 1e308,
                                    1e-12, 0.0, -1.0, NAN, INF,
                                    True, "0.01", None])
def test_volume_envelope(volume):
    assert _refused(volume=volume).reason_code == \
        "order.invalid_volume"


@pytest.mark.parametrize("kw", [
    {"atr": 1e308}, {"risk_money": 1e308}, {"atr": _EvilFloat()},
    {"direction": 1.0}, {"direction": _EvilEq()},
    {"symbol": "XAU USDm\n;DROP"}, {"symbol": "X" * 5000},
    {"symbol": " XAUUSDm"}, {"targets": [3760.0] * 100},
    {"stop_loss": 1e-9, "entry_ref": 0.0},
])
def test_degenerate_fields_refused(kw):
    _refused(**kw)


@pytest.mark.parametrize("kw", [
    {"stop_loss": 3750.0},                       # buy stop wrong side
    {"take_profit": 3700.0},                     # buy TP wrong side
    {"direction": -1, "stop_loss": 3720.0,
     "take_profit": 3700.0},                     # sell stop wrong side
    {"direction": -1, "stop_loss": 3750.0,
     "take_profit": 3760.0},                     # sell TP wrong side
    {"stop_loss": 3738.0 - 1e-7},                # epsilon stop
    {"take_profit": 3738.0 + 1e-7},              # epsilon TP
    {"stop_loss": 3738.0},                       # zero distance
])
def test_entry_geometry_wrong_side_and_epsilon(kw):
    assert _refused(**kw).reason_code == "order.invalid_stops"


def test_forged_request_shapes_refuse_never_raise():
    for junk in (None, NS(direction=1), "req", 42, []):
        r = validate_order_request(junk)
        assert r is not None and not r.ok and r.reason_code


class _Ex(Executor):
    def __init__(self, poss):
        self._p = poss

    def account_state(self):
        pass

    def symbol_spec(self, s):
        return gold_spec()

    def positions(self, symbol=None):
        return self._p

    def place_order(self, r):
        pass

    def modify_sl(self, t, sl, tp=None):
        pass

    def close_position(self, t, volume=None):
        pass

    def close_all(self, symbol=None):
        return []


def _pos(**kw):
    d = {"ticket": 1, "symbol": "XAUUSDm", "direction": 1,
         "volume": 0.1, "entry_price": 3738.0, "sl": 3720.0}
    return Position(**{**d, **kw})


def test_open_risk_sane_and_genuinely_unstopped():
    assert _Ex([_pos()]).open_risk(gold_spec()) == (180.0, 0)
    total, unstopped = _Ex([_pos(sl=None)]).open_risk(gold_spec())
    assert total == 0.0 and unstopped == 1


@pytest.mark.parametrize("p", [
    _pos(volume=NAN), _pos(volume=-5.0), _pos(volume=True),
    _pos(volume=1e308), _pos(entry_price=NAN), _pos(sl=NAN),
    _pos(sl=0.0), _pos(sl=-100.0), _pos(sl="3720"),
    _pos(direction=0), None, NS(),
])
def test_open_risk_unreadable_book_poisons(p):
    total, unstopped = _Ex([p]).open_risk(gold_spec())
    assert total == INF and unstopped == 1


def test_open_risk_unreadable_positions_and_spec():
    assert _Ex(None).open_risk(gold_spec()) == (INF, 1)
    junk = NS(money_for_move=lambda d, v: NAN)
    assert _Ex([_pos()]).open_risk(junk) == (INF, 1)


# ------------------------------------------------------------ friction
def test_friction_sane_still_passes():
    v = assess_entry_friction(entry=3738.0, stop=3730.0,
                              spread_price=0.24)
    assert not v.refused and v.ratio == pytest.approx(0.03)
    v = assess_entry_friction(entry=100.0, stop=90.0,
                              spread_price=1.0)
    assert not v.refused  # ratio exactly 0.10 passes


@pytest.mark.parametrize("kw", [
    {"entry": 3738.0, "stop": 3738.0 - 1e-7,
     "spread_price": 1e-10},                     # epsilon/epsilon
    {"entry": 3738.0, "stop": 3737.98,
     "spread_price": 0.001},                     # forged tiny spread
    {"entry": 1e308, "stop": 9e307, "spread_price": 1.0},
    {"entry": 3738.0, "stop": 3730.0,
     "spread_points": 240, "point": 1e-12},      # junk point unit
    {"entry": 3738.0, "stop": 3730.0,
     "spread_points": 1e-308, "point": 1e308},   # corrupt units
    {"entry": _EvilFloat(), "stop": 3730.0, "spread_price": 0.24},
])
def test_friction_degenerate_refuses(kw):
    assert assess_entry_friction(**kw).refused


@pytest.mark.parametrize("a", [
    FrictionAssessment(refused=False),
    FrictionAssessment(refused=0),
    FrictionAssessment(refused="false"),
    FrictionAssessment(refused=False, spread_price=10.0,
                       stop_distance=1.0, ratio=10.0),
    FrictionAssessment(refused=False, spread_price=0.24,
                       stop_distance=8.0, ratio=0.001),  # inconsistent
    FrictionAssessment(refused=False, spread_price=NAN,
                       stop_distance=8.0, ratio=0.03),
])
def test_forged_friction_pass_is_refusal(a):
    assert a.refused is True
    assert a.reason_code == "risk.friction"


def test_honest_friction_assessment_unchanged():
    a = FrictionAssessment(refused=False, spread_price=0.24,
                           stop_distance=8.0, ratio=0.03)
    assert a.refused is False and a.reason_code is None
    b = FrictionAssessment(refused=True)
    assert b.refused is True


# ------------------------------------------------------------ entry gates
@pytest.mark.parametrize("cap", [NAN, INF, -5, True, "3", [3]])
def test_unreadable_cap_never_unlimited(cap):
    gate = EntryGate(EntryGateConfig(max_daily_trades=cap))
    gate.record_open(T0, "a")
    assert gate.check_new_entry(T0, "b") == (False, "cap_daily")


def test_explicit_zero_cap_still_unlimited_and_object_defaults():
    gate = EntryGate(EntryGateConfig(max_daily_trades=0))
    for i in range(5):
        gate.record_open(T0, f"fp{i}")
    assert gate.check_new_entry(T0, "fp9")[0] is True
    assert EntryGate(object()).check_new_entry(T0, "a")[0] is True


def test_unreadable_win_cooldown_fails_closed():
    gate = EntryGate(EntryGateConfig(win_cooldown_sec=NAN,
                                     loss_cooldown_sec=300))
    gate.record_close(T0, True)
    assert gate.check_new_entry(T0 + 10, "a") == (False, "cooldown")


def test_hostile_identity_and_config_never_raise():
    gate = EntryGate()
    ok, _ = gate.check_new_entry(T0, "fp", setup_key=_EvilBool(),
                                 trigger_key="t")
    assert ok is True

    class EvilCfg:
        @property
        def max_daily_trades(self):
            raise RuntimeError("boom")

    gate = EntryGate(EvilCfg())
    gate.record_open(T0, "a")
    assert gate.check_new_entry(T0, "b") == (False, "cap_daily")


def test_huge_identity_bounded_but_distinct():
    gate = EntryGate()
    gate.record_open(T0, "x" * 100_000, trigger_key="t")
    assert max(len(k[0]) for k in gate._fingerprints) <= 1024
    assert gate.check_new_entry(
        T0, "x" * 100_000, trigger_key="t") == (False, "duplicate")
    assert gate.check_new_entry(
        T0, "x" * 99_999 + "y", trigger_key="t")[0] is True


def test_session_multiplier_missing_entry_never_oversizes():
    off = datetime(2026, 1, 15, 22, 0, tzinfo=timezone.utc)
    asia = datetime(2026, 1, 15, 3, 0, tzinfo=timezone.utc)
    overlap = datetime(2026, 1, 15, 14, 0, tzinfo=timezone.utc)
    assert session_multiplier(off, {"asia": 2.0}) == 0.7
    assert session_multiplier(asia, {"off": 0.5}) == 0.8
    assert session_multiplier(overlap, {"off": 0.5}) == 1.0
    assert session_multiplier(off, {"off": 0.5}) == 0.5

    class EvilDict(dict):
        def __contains__(self, k):
            raise RuntimeError("boom")

    assert session_multiplier(off, EvilDict(off=0.5)) == 0.7


def test_signal_fingerprint_hostile_shapes():
    assert signal_fingerprint("p", _EvilEq(), 2005, 1990) == \
        "p:+0:2005.000:1990.000"
    assert signal_fingerprint("p", 1.0, 2005, 1990).startswith("p:+0:")
    assert len(signal_fingerprint("x" * 100_000, 1, 2005, 1990)) < 64
    assert signal_fingerprint("p", 1, 1e308, 1990).endswith(
        ":invalid:1990.000")
