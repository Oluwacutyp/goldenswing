"""Size13c lane audit (RiskPool + margin): NEW shapes.

Headlines past size12c: container/generator/JSON-string (incl.
duplicate-key) and descriptor twins, pairwise margin/currency/
demo/trade dissent and secret extras booked beside the exact
tick fields; number-word layer identities (hs-one vs hs-1)
booked a second leg; otp-code/totp/passphrase/pwd/access-key
and encoded/split secret tails leaked through state()/errors
while honest fencing_token/token_count/session_*/pin_bar/
sweep_index/planned_targets/margin_*/currency_*/stop_loss/
<redacted> and all 139 registry names must survive; finite
huge-Decimal leverage read as unlimited margin and Decimal
hairs past caps rounded into them.  Coherent twins and the
honest authorize->move->remove composition still work; the
pool never mints headroom.
"""
from __future__ import annotations

import base64
from collections import deque
from decimal import Decimal as Dec
from types import MappingProxyType
from types import SimpleNamespace as NS
from typing import ClassVar

import pytest

from goldenswing.execution.consolidated_desk import size_for_trade
from goldenswing.execution.exness_paper import ExnessPaperExecutor, margin_required
from goldenswing.execution.mt5_config import EXECUTE_PLAYBOOK_NAMES
from goldenswing.live.sizing import RiskPool

SPEC = NS(tick_size=0.01, tick_value=1.0)


def _pool(budget=100):
    pool = RiskPool(budget)
    assert pool.authorize("alert-1", Dec("0.05"), 2000, 1990, 1, SPEC)
    assert pool.consumption() == Dec("50.0")
    return pool


def _spec(**kw):
    return NS(tick_size=0.01, tick_value=1.0, **kw)


# ---------------------------------------------------------- honest
def test_honest_composed_pool_and_extras_still_work():
    pool = _pool()
    spec = _spec(
        meta=[{"tick_value": 1.0}, ("tick_size", 0.01)],
        detail='{"tick_value": 1, "tick_value": 1.0}',
        note="tick value is 1, margin required is 2",
        margin_required=2, required_margin=2.0,
        currency_profit="USD", profit_currency="usd",
        currency_margin="USD", leverage=2000,
        account_leverage=2000, is_demo=True,
        trade_allowed=True, account_type="demo",
        session_open=1, session_asia={"tick_value": 999},
        pin_bar=True, token_count=3, fencing_token=7,
        sweep_index=2, planned_targets=[1990, 1980],
        stop_loss=1990, digits=3, point=0.001)
    assert pool.authorize("alert-2", Dec("0.05"), 2000, 1990, 1, spec)
    assert pool.headroom() == 0
    assert pool.move_stop("alert-1", 2000) == Dec("47.500")
    assert pool.book_external_stop("alert-2", 1980) < 0
    assert pool.remove("alert-2") > Dec("50.0")
    assert pool.remove("alert-1") == Dec("2.500")
    assert pool.layer_ids() == []


def test_honest_names_and_registry_survive_state_labels():
    pool = RiskPool(10000000)
    honest = ["pin-bar-1", "session-open-1", "session-asia-1",
              "token-count-3", "fencing-token-7", "sweep-index-2",
              "planned-targets-1", "margin-call-1",
              "margin-required-1", "currency-profit-usd",
              "currency-margin-usd", "stop-loss-1990",
              "<redacted>", "passwordless-1", "tokenomics-1"]
    for name in honest:
        assert pool.authorize(name, Dec("0.01"), 2000, 1990, 1, SPEC)
    labels = set(pool.state()["layers"])
    assert not any("redacted-" in label for label in labels), labels
    assert len(labels) == len(honest)
    for name in honest:
        assert pool.remove(name) == Dec("10.0")
    # All 139 registry names: distinct legs, none redacted.
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    for name in EXECUTE_PLAYBOOK_NAMES:
        assert pool.authorize(name, Dec("0.01"), 2000, 1990, 1, SPEC), name
    assert len(pool.layer_ids()) == 139
    labels = set(pool.state()["layers"])
    assert len(labels) == 139
    assert not any("redacted" in label for label in labels), labels


# ------------------------------------------- container/JSON dissent
@pytest.mark.parametrize("spec", [
    _spec(meta=[{"tick_value": 100}]),
    _spec(meta=({"tick_value": 100},)),
    _spec(meta={("tick_value", 100)}),
    _spec(meta=[["tick_value", 100]]),
    _spec(meta=deque([{"tick_value": 100}])),
    _spec(meta=MappingProxyType({"tick_value": 100})),
    _spec(meta=(x for x in [{"tick_value": 100}])),
    _spec(meta='{"tick_value": 100}'),
    _spec(meta='{"tick_value": 1, "tick_value": 100}'),
    _spec(meta='{"tick_value": 100, "tick_value": 1}'),
    _spec(meta=b'{"tick_value": 100}'),
    _spec(meta=['{"tick_size": 1}']),
    _spec(meta="{'tick_value': 100}"),
    _spec(note="tick value is 100"),
    _spec(note="insufficient margin"),
    _spec(note="password is hunter2x"),
    _spec(is_demo=False),
    _spec(trade_allowed=False),
    _spec(account_type="real"),
    _spec(margin_required=1, required_margin=9999),
    _spec(leverage=2000, account_leverage=2),
    _spec(currency_profit="USD", profit_currency="EUR"),
    _spec(api_key="sk-secretvalue123"),
    _spec(meta={"session_token": "abc123"}),
])
def test_spec_container_json_pairwise_dissent_refuses(spec):
    pool = _pool()
    assert not pool.authorize(
        "alert-2", Dec("0.01"), 2000, 1990, 1, spec)
    assert not pool.book_filled(
        "alert-2", Dec("0.01"), 2000, 1990, 1, spec)
    assert pool.layer_ids() == ["alert-1"]
    assert pool.consumption() == Dec("50.0")
    assert pool.headroom() == Dec("50.0")


def test_spec_custom_iterable_and_cycle_dissent():
    class Iterable:
        def __iter__(self):
            return iter([{"tick_value": 100}])

    pool = _pool()
    assert not pool.authorize(
        "alert-2", Dec("0.01"), 2000, 1990, 1,
        _spec(meta=Iterable()))
    cyclic = []
    cyclic.append(cyclic)
    assert not pool.authorize(
        "alert-2", Dec("0.01"), 2000, 1990, 1,
        _spec(meta=cyclic))
    assert pool.layer_ids() == ["alert-1"]


def test_spec_confusable_encoded_twin_keys_refuse():
    pool = _pool()
    for key in ("ᵗick_value", "tick_ᵥalue", "tick_ѵalue",
                "ｔｉｃｋ_value", "ⓣick_value",
                base64.b64encode(b"tick_value").decode(),
                "tick%255fvalue", "gvpx_inyhr"):
        spec = _spec()
        spec.__dict__[key] = 100
        assert not pool.authorize(
            "alert-2", Dec("0.01"), 2000, 1990, 1, spec), key
    assert pool.layer_ids() == ["alert-1"]


# ------------------------------------------------ descriptor twins
def test_spec_descriptor_twin_and_wrapper_refuse():
    class Twin:
        tick_size = 0.01
        tick_value = 1.0

        @property
        def trade_tick_value(self):
            return 100.0

    class Wrapper:
        tick_size = 0.01
        tick_value = 1.0

        @property
        def meta(self):
            return {"tick_value": 100}

    class Coherent:
        tick_size = 0.01
        tick_value = 1.0

        @property
        def trade_tick_value(self):
            return 1.0

        @property
        def session_open(self):
            return 1

    pool = _pool()
    assert not pool.authorize(
        "alert-2", Dec("0.01"), 2000, 1990, 1, Twin())
    assert not pool.authorize(
        "alert-2", Dec("0.01"), 2000, 1990, 1, Wrapper())
    assert pool.authorize(
        "alert-2", Dec("0.01"), 2000, 1990, 1, Coherent())
    assert pool.consumption() == Dec("60.0")


def test_spec_flipping_descriptor_and_callback_mutation():
    class Flipping:
        tick_size = 0.01
        tick_value = 1.0
        reads: ClassVar = [0]

        @property
        def trade_tick_value(self):
            self.reads[0] += 1
            return 1.0 if self.reads[0] <= 2 else 100.0

    pool = _pool()

    class Mutating:
        tick_size = 0.01
        tick_value = 1.0

        @property
        def meta(self):
            pool.remove("alert-1")
            pool.budget = Dec(99999)
            return {"tick_value": 1.0}

    assert not pool.authorize(
        "alert-2", Dec("0.01"), 2000, 1990, 1, Flipping())
    assert not pool.authorize(
        "alert-2", Dec("0.01"), 2000, 1990, 1, Mutating())
    assert pool.layer_ids() == ["alert-1"]
    assert pool.consumption() == Dec("50.0")
    assert pool.headroom() == Dec("50.0")


# --------------------------------------- layer / pool stored dissent
@pytest.mark.parametrize("key,value", [
    ("details", [{"lots": Dec(5)}]),
    ("details", '{"lots": 5}'),
    ("details", '{"lots": 0.05, "lots": 5}'),
    ("details", '{"lots": 5, "lots": 0.05}'),
    ("meta", (x for x in [{"stop_loss": 1000}])),
    ("note", "lots is 5"),
    ("note", "insufficient margin"),
    ("is_demo", False),
    ("margin_required", 1),
])
def test_layer_container_dissent_fails_closed(key, value):
    pool = _pool()
    if key == "margin_required":
        pool._layers["alert-1"].__dict__["required_margin"] = 9999
    pool._layers["alert-1"].__dict__[key] = value
    assert pool.consumption() == Dec(100)
    assert pool.headroom() == 0
    assert not pool.authorize(
        "alert-2", Dec("0.01"), 2000, 1990, 1, SPEC)


@pytest.mark.parametrize("key,value", [
    ("meta", [{"budget": 10}]),
    ("meta", '{"budget": 10}'),
    ("meta", '{"budget": 100, "budget": 10}'),
    ("meta", '{"budget": 10, "budget": 100}'),
    ("note", "budget is 10"),
    ("is_demo", False),
    ("api_key", "sk-secretvalue123"),
])
def test_pool_container_dissent_fails_closed(key, value):
    pool = _pool()
    pool.__dict__[key] = value
    assert pool.headroom() == 0
    assert not pool.authorize(
        "alert-2", Dec("0.01"), 2000, 1990, 1, SPEC)
    assert pool.consumption() == Dec("50.0")


def test_pool_descriptor_twin_fails_closed_without_callback():
    calls = []

    class Pool(RiskPool):
        @property
        def risk_budget(self):
            calls.append(1)
            return Dec(10)

    pool = Pool(100)
    assert pool.authorize("alert-1", Dec("0.05"), 2000, 1990, 1, SPEC) \
        is False or pool.headroom() == 0
    assert calls == []


# ------------------------------------------------ layer identity
def test_number_word_layer_identity_is_one_leg():
    pool = RiskPool(100)
    assert pool.authorize("hs-one", Dec("0.05"), 2000, 1990, 1, SPEC)
    assert not pool.authorize("hs-1", Dec("0.01"), 2000, 1990, 1, SPEC)
    assert not pool.authorize("hs-first", Dec("0.01"), 2000, 1990, 1, SPEC)
    assert not pool.authorize("hs-1st", Dec("0.01"), 2000, 1990, 1, SPEC)
    assert pool.move_stop("hs-first", 2000) == Dec("47.500")
    assert pool.remove("hs-1") == Dec("2.500")
    assert pool.authorize("alert-twenty-one", Dec("0.01"),
                          2000, 1990, 1, SPEC)
    assert not pool.authorize("alert-21", Dec("0.01"),
                              2000, 1990, 1, SPEC)
    assert pool.authorize("x#dup-two", Dec("0.01"), 2000, 1990, 1, SPEC)
    assert not pool.authorize("x#dup2", Dec("0.01"), 2000, 1990, 1, SPEC)


# ------------------------------------------------ secret labels
@pytest.mark.parametrize("secret", [
    "otp-code-123456",
    "totp-123456",
    "2fa-code-123456",
    "authenticator-code-123456",
    "passphrase-alpha-bravo",
    "pwd-123456",
    "pwd123456",
    "access-key-abcdef123456",
    "ssh-key-abcdef123456",
    "privatekey-abcdef123456",
    "pass-word-hunter2x",
    "cnffjbeq-uhagre2x",
    "drowssap-hunter2x",
    "70617373-776f7264-68756e74657232",
    "alert-abcdefghij-klmnopqrst-uvwxyz1234",
    ("eyJhbGciOiJIUzI1NiJ9-eyJzdWIiOiIxMjM0NTY3ODkwIn0"
     "-SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJVadQssw5c"),
])
def test_secret_tail_encoded_never_leaks(secret):
    pool = RiskPool(100)
    assert pool.authorize(secret, Dec("0.01"), 2000, 1990, 1, SPEC)
    state = repr(pool.state())
    assert "redacted" in state, state
    for fragment in ("123456", "hunter2x", "alpha", "abcdef",
                     "cnffjbeq", "drowssap", "70617373",
                     "abcdefghij", "eyjhbgci"):
        assert fragment not in state.lower(), (secret, state)
    with pytest.raises(ValueError) as err:
        pool.move_stop(secret, Dec(100))
    assert "123456" not in str(err.value)
    assert "hunter2x" not in str(err.value)
    assert pool.remove(secret) == Dec("10.0")


# ------------------------------------------------ margin hairs
def test_margin_decimal_huge_leverage_is_capped_not_unlimited():
    capped = margin_required(2000, 1, 100000)
    assert capped == pytest.approx(0.02)
    assert margin_required(2000, 1, Dec("1e400")) == capped
    assert margin_required(2000, 1, Dec("1e309")) == capped
    assert margin_required(2000, 1, 10**400) == 1e18
    ex = ExnessPaperExecutor(leverage=Dec("1e400"))
    assert ex.leverage == 100000.0
    assert ex.margin_for(2000, 0.01) == pytest.approx(0.02)


def test_margin_decimal_hairs_past_envelope_refuse():
    assert margin_required(Dec("10000000.0000000001"), 1, 2000) == 1e18
    assert margin_required(2000, Dec("1000000.0000001"), 2000) == 1e18
    assert margin_required(Dec("0.00009999999999999"), 1, 2000) == 1e18
    # Exact sub-cent-plus-hair margin never rounds down to a cent.
    out = margin_required(2000, 1, Dec("199999.99999999999999"))
    assert out > 0.01
    ex = ExnessPaperExecutor()
    assert ex.margin_for(2000, Dec("100.000000000000001")) == 1e18
    assert ex.margin_for(2000, 10**400) == 1e18
    assert ex.margin_for(Dec("10000000.0000000001"), 0.01) == 1e18


def test_size_for_trade_decimal_hairs_refuse():
    assert size_for_trade(balance=10000, risk_pct=0.01,
                          entry=2000, stop=1990) == pytest.approx(10.0)
    assert size_for_trade(
        balance=10000, risk_pct=Dec("1.0000000000000000001"),
        entry=2000, stop=1990) == 0.0
    assert size_for_trade(
        balance=Dec("1000000000000000.1"), risk_pct=0.01,
        entry=2000, stop=1990) == 0.0
    assert size_for_trade(
        balance=10000, risk_pct=0.01,
        entry=Dec("10000000.0000000001"), stop=9999990) == 0.0
    assert size_for_trade(balance=10**400, risk_pct=0.01,
                          entry=2000, stop=1990) == 0.0


def test_pool_decimal_hair_past_budget_refuses():
    pool = RiskPool(50)
    assert not pool.authorize(
        "a", Dec("0.05"), 2000, Dec("1989.999999999999999999"),
        1, SPEC)
    assert pool.layer_ids() == []
    assert pool.authorize("a", Dec("0.05"), 2000, 1990, 1, SPEC)
    assert pool.headroom() == 0
