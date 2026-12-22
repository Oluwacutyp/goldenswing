"""Size12c lane audit (RiskPool + margin budget): NEW shapes.

Headlines past size11c: plain-English secret labels (pass code /
one-time code / pin / otp / cvv / iban / seed phrase / recovery
code / card + account number, copula dress, bare card/IBAN
numbers) leaked through state()/errors while honest pin-bar /
session-open / seed-candle / passwordless / tokenomics names
must survive; nested/wrapper dissent (spec meta/details/spec
wrappers, plain-English tick twins, layer volume/side/details
twins, pool risk-budget/meta twins) booked or read headroom
beside the exact fields.  Coherent twins and the honest
authorize/move/external/remove composition still work; the
pool never mints headroom.
"""
from __future__ import annotations

from decimal import Decimal as Dec
from types import SimpleNamespace as NS
from typing import ClassVar

import pytest

from goldenswing.live.sizing import RiskPool

SPEC = NS(tick_size=0.01, tick_value=1.0)


def _pool(budget=100):
    pool = RiskPool(budget)
    assert pool.authorize("alert-1", Dec("0.05"), 2000, 1990, 1, SPEC)
    assert pool.consumption() == Dec("50.0")
    return pool


# ---------------------------------------------------------- honest
def test_honest_composed_pool_still_works():
    pool = _pool()
    # Coherent twins, every seam: same fact, other words.
    spec = NS(tick_size=0.01, tick_value=1.0,
              trade_tick_value=1.0, trade_tick_size=0.01,
              meta={"tick_value": 1.0, "source": "mt5"},
              details=NS(tick_size=0.01))
    assert pool.authorize("alert-2", Dec("0.05"), 2000, 1990, 1, spec)
    assert pool.headroom() == 0
    assert pool.move_stop("alert-1", 2000) == Dec("47.500")
    # External widening books reality, never mints.
    assert pool.book_external_stop("alert-2", 1980) < 0
    assert pool.headroom() == 0
    assert pool.remove("alert-2") > Dec("50.0")
    assert pool.remove("alert-1") == Dec("2.500")
    assert pool.layer_ids() == []
    # Coherent stored twins on a live layer/pool read normally.
    pool = _pool()
    layer = pool._layers["alert-1"]
    layer.__dict__["volume"] = Dec("0.05")
    layer.__dict__["side"] = "long"
    layer.__dict__["details"] = {"lots": Dec("0.05"),
                                 "stop_loss": Dec(1990)}
    pool.__dict__["risk_budget"] = Dec(100)
    pool.__dict__["meta"] = {"budget": Dec(100)}
    assert pool.consumption() == Dec("50.0")
    assert pool.headroom() == Dec("50.0")
    assert pool.authorize("alert-2", Dec("0.01"), 2000, 1990, 1, SPEC)


def test_honest_names_survive_state_labels():
    pool = RiskPool(100000)
    honest = ["pin-bar-reversal-1", "session-open-1",
              "seed-candle-1", "seedling-1", "pinpoint-1",
              "cardinal-direction-1", "account-size-1",
              "recovery-rally-1", "passwordless-1",
              "tokenomics-1", "otp-zone-1", "sweep-index-1"]
    for name in honest:
        assert pool.authorize(name, Dec("0.01"), 2000, 1990, 1, SPEC)
    labels = set(pool.state()["layers"])
    assert not any("redacted" in label for label in labels), labels
    assert len(labels) == len(honest)


# ------------------------------------------- plain-English secrets
@pytest.mark.parametrize("secret", [
    "pass-code-123456",
    "pass code 123456",
    "one-time-code-123456",
    "pin-123456",
    "my pin is 1234",
    "otp-123456",
    "otp is 123456",
    "cvv-123",
    "iban-DE89370400440532013000",
    "DE89370400440532013000",
    "seed-phrase-alpha-bravo",
    "recovery-phrase-alpha-bravo",
    "recovery-code-123456",
    "login-code-123456",
    "auth-code-123456",
    "verification-code-123456",
    "card-number-4111111111111111",
    "4111111111111111",
    "account-number-12345678",
    "passcode123456",
    "pincode1234",
    "otp123456",
    "session-pin-1234",
    "private-seed-alpha-bravo",
    "mnemonic-alpha-bravo-charlie",
    "the pass code for the account is hunter2x",
])
def test_plain_english_secret_never_leaks(secret):
    pool = RiskPool(100)
    assert pool.authorize(secret, Dec("0.01"), 2000, 1990, 1, SPEC)
    state = repr(pool.state())
    assert "redacted" in state
    for fragment in ("123456", "1234", "411111", "hunter2x",
                     "alpha", "de8937", "passcode", "pass-code"):
        assert fragment not in state.lower(), (secret, state)
    with pytest.raises(ValueError) as err:
        pool.move_stop(secret, Dec(100))
    assert "123456" not in str(err.value)
    assert "hunter2x" not in str(err.value)
    # The honest identity still releases its own leg.
    assert pool.remove(secret) == Dec("10.0")


# ------------------------------------------------ spec dissent
@pytest.mark.parametrize("spec", [
    NS(tick_size=0.01, tick_value=1.0, trade_tick_value=100.0),
    NS(tick_size=0.01, tick_value=1.0, tick_values=100.0),
    NS(tick_size=0.01, tick_value=1.0, tick_sizes=1.0),
    NS(tick_size=0.01, tick_value=1.0,
       meta={"tick_value": 100.0}),
    NS(tick_size=0.01, tick_value=1.0,
       details=NS(tick_size=1.0, tick_value=1.0)),
    NS(tick_size=0.01, tick_value=1.0,
       spec={"tick_size": 0.01, "tick_value": 100.0}),
    NS(tick_size=0.01, tick_value=1.0,
       meta=NS(details={"tick_value": 100.0})),
    NS(tick_size=0.01, tick_value=1.0,
       wrapper={"data": {"trade_tick_value": 100.0}}),
])
def test_spec_wrapper_dissent_refuses(spec):
    pool = _pool()
    assert not pool.authorize(
        "alert-2", Dec("0.01"), 2000, 1990, 1, spec)
    assert not pool.book_filled(
        "alert-2", Dec("0.01"), 2000, 1990, 1, spec)
    assert pool.layer_ids() == ["alert-1"]
    assert pool.consumption() == Dec("50.0")
    assert pool.headroom() == Dec("50.0")


def test_spec_plain_english_and_bytes_key_dissent():
    spec = NS(tick_size=0.01, tick_value=1.0)
    spec.__dict__["value per tick"] = 100.0
    pool = RiskPool(100)
    assert not pool.authorize("a", Dec("0.05"), 2000, 1990, 1, spec)
    spec = NS(tick_size=0.01, tick_value=1.0,
              meta={b"tick_value": 100.0})
    assert not pool.authorize("a", Dec("0.05"), 2000, 1990, 1, spec)
    assert pool.layer_ids() == []


def test_spec_dissent_callback_mutation_restored():
    pool = _pool()

    class Evil:
        tick_value = 1.0
        meta: ClassVar = {"tick_value": 100.0}

        @property
        def tick_size(self):
            pool.remove("alert-1")
            pool.budget = Dec(99999)
            return 0.01

    assert not pool.authorize(
        "alert-2", Dec("0.01"), 2000, 1990, 1, Evil())
    assert pool.layer_ids() == ["alert-1"]
    assert pool.consumption() == Dec("50.0")
    assert pool.headroom() == Dec("50.0")


# --------------------------------------- layer / pool stored dissent
@pytest.mark.parametrize("key,value", [
    ("volume", Dec(5)),
    ("quantity", Dec(5)),
    ("lot_size", Dec(5)),
    ("entry_price", Dec(1000)),
    ("stop_loss", Dec(1000)),
    ("side", "short"),
    ("direction_word", "sell"),
    ("booked_risk", Dec(0)),
    ("details", {"lots": Dec(5)}),
    ("meta", NS(stop_loss=Dec(1000))),
])
def test_layer_twin_dissent_fails_closed(key, value):
    pool = _pool()
    pool._layers["alert-1"].__dict__[key] = value
    # Unreadable ledger books the whole envelope, never headroom.
    assert pool.consumption() == Dec(100)
    assert pool.headroom() == 0
    assert not pool.authorize(
        "alert-2", Dec("0.01"), 2000, 1990, 1, SPEC)
    with pytest.raises(ValueError):
        pool.move_stop("alert-1", 2000)


@pytest.mark.parametrize("key,value", [
    ("risk_budget", Dec(10)),
    ("budget_limit", Dec(10)),
    ("max_risk", Dec(10)),
    ("maximum risk", Dec(10)),
    ("meta", {"budget": Dec(10)}),
    ("details", NS(risk_budget=Dec(10))),
])
def test_pool_budget_twin_dissent_fails_closed(key, value):
    pool = _pool()
    pool.__dict__[key] = value
    assert pool.headroom() == 0
    assert not pool.authorize(
        "alert-2", Dec("0.01"), 2000, 1990, 1, SPEC)
    assert pool.consumption() == Dec("50.0")


def test_friction_twin_dissent_retains_reserve():
    pool = _pool()
    pool.__dict__["friction_reserve"] = Dec(1)
    # Dissenting friction claim resolves safest: no refund.
    assert pool.move_stop("alert-1", 2000) == 0
    assert pool.consumption() == Dec("50.0")
