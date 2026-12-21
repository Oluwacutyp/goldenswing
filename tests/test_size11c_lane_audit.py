"""Size11c lane audit (RiskPool + margin budget): NEW shapes.

Headlines: quoted-printable / base64 / base32 / hex encoded
and #duplicate identity twins
booked a second leg for one fill; a >64-digit string lots/entry/
tick crashed authorize/book_filled with ValueError instead of
refusing (the Decimal digit cap had a string bypass); inexact
Fraction lots/tick/stop/budget rounded at prec60 INTO the budget
and past the 50% geometry envelope; a layer __dict__ subclass
whose get() lied was laundered into stored fields by the ledger
restore (consumption 50 -> ~0) and a side-effect get() erased a
leg during a plain consumption() read; callback __dict__ swaps
(pool and layer) survived restore; fused secret dress (no
separator) leaked through state()/errors.  Honest authorize /
book_filled / move / remove still work; the pool never mints
headroom.
"""
from __future__ import annotations

import base64
import threading
from decimal import Decimal as Dec
from fractions import Fraction
from types import SimpleNamespace

import pytest

from goldenswing.live.sizing import RiskPool

SPEC = SimpleNamespace(tick_size=0.01, tick_value=1.0)
VSPEC = SimpleNamespace(tick_size=0.01, tick_value=1.0,
                        volume_min=0.01, volume_max=0.20,
                        volume_step=0.01)


def _pool(budget=100):
    pool = RiskPool(budget)
    assert pool.authorize("alert-1", Dec("0.05"), 2000, 1990, 1, SPEC)
    assert pool.consumption() == Dec("50.0")
    return pool


# ---------------------------------------------------------- honest
def test_honest_pool_controls_still_work():
    pool = _pool()
    assert pool.authorize("alert-2", Dec("0.05"), 2000, 1990, 1, SPEC)
    assert pool.headroom() == 0
    assert pool.move_stop("alert-1", 2000) == Dec("47.500")
    assert pool.remove("alert-2") == Dec("50.0")
    # Exact Fraction geometry/budget still books.
    pool = RiskPool(Fraction(100, 1))
    assert pool.authorize("a", Fraction(1, 20), 2000, 1990, 1,
                          SimpleNamespace(
                              tick_size=Fraction(1, 100),
                              tick_value=Fraction(1, 1)))
    assert pool.consumption() == Dec("50.0")
    # Sub-minimum residual lots still authorize (residual
    # carry doctrine); volume grid is the caller's quantization.
    pool = RiskPool(100000)
    assert pool.authorize("a", Dec("0.008"), 2000, 1990, 1, VSPEC)
    assert pool.book_filled("c", Dec("0.001"), 2000, 1990, 1, VSPEC)
    # Ordinary compound/plural ids stay themselves (the tick
    # book does not fold them; "l1" is an honest layer id).
    pool = _pool()
    assert pool.authorize("l1", Dec("0.01"), 2000, 1990, 1, SPEC)
    assert pool.authorize("alerts-2", Dec("0.01"), 2000, 1990, 1, SPEC)
    assert sorted(pool.layer_ids()) == [
        "alert-1", "alerts-2", "ll"]  # leet fold, pre-existing


def test_concurrent_duplicate_authorize_books_once():
    pool = RiskPool(100)
    results = []

    def book():
        results.append(pool.authorize(
            "alert-1", Dec("0.05"), 2000, 1990, 1, SPEC))

    threads = [threading.Thread(target=book) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert results.count(True) == 1
    assert pool.consumption() == Dec("50.0")


# -------------------------------------------------- identity twins
@pytest.mark.parametrize("twin", [
    "alert=2D1",  # quoted-printable
    base64.b64encode(b"alert-1").decode(),
    base64.b64encode(b"alert-1").decode().rstrip("="),
    base64.b32encode(b"alert-1").decode(),
    b"alert-1".hex(),
])
def test_encoded_synonym_twin_is_one_leg(twin):
    pool = _pool()
    assert not pool.authorize(twin, Dec("0.01"), 2000, 1990, 1, SPEC)
    assert pool.layer_ids() == ["alert-1"]
    assert pool.consumption() == Dec("50.0")


def test_twin_moves_and_removes_honest_leg():
    pool = _pool()
    assert pool.move_stop("alert=2D1", 2000) == Dec("47.500")
    assert pool.remove(
        base64.b64encode(b"alert-1").decode()) == Dec("2.500")
    assert pool.layer_ids() == []
    # #duplicate / #dup- respellings are the same dup leg.
    pool = RiskPool(1000)
    assert pool.authorize(
        "alert-1#dup2", Dec("0.01"), 2000, 1990, 1, SPEC)
    assert not pool.authorize(
        "alert-1#duplicate2", Dec("0.01"), 2000, 1990, 1, SPEC)
    assert not pool.authorize(
        "alert-1#dup-2", Dec("0.01"), 2000, 1990, 1, SPEC)
    assert pool.layer_ids() == ["alert-1#dup2"]


# ---------------------------------------------- long-digit strings
def test_long_digit_string_never_crashes_authorize():
    lots = "0.05" + "0" * 200 + "1"
    pool = RiskPool(100)
    assert not pool.authorize("a", lots, 2000, 1990, 1, SPEC)
    assert not pool.book_filled("a", lots, 2000, 1990, 1, SPEC)
    assert not pool.authorize(
        "a", Dec("0.05"), "2000." + "0" * 200 + "1", 1990, 1, SPEC)
    assert not pool.authorize(
        "a", Dec("0.05"), 2000, 1990, 1,
        SimpleNamespace(tick_size="0.01" + "0" * 200 + "1",
                        tick_value=1.0))
    assert pool.layer_ids() == []
    # Long-digit budget is degenerate: zero envelope, no crash.
    pool = RiskPool("100." + "0" * 200 + "1")
    assert pool.headroom() == 0
    assert not pool.authorize(
        "a", Dec("0.01"), 2000, 1990, 1, SPEC)
    # Move with a long-digit stop raises the named ValueError.
    pool = _pool()
    with pytest.raises(ValueError):
        pool.move_stop("alert-1", "1990." + "0" * 200 + "1")
    assert pool.consumption() == Dec("50.0")


# --------------------------------------------------- Fraction hair
def test_inexact_fraction_never_rounds_into_envelope():
    # Exact risk 100 + 1e-68; prec60 lots read exactly 0.1.
    pool = RiskPool(100)
    lots = Fraction(10 ** 70 + 1, 10 ** 71)
    assert not pool.authorize("a", lots, 2000, 1990, 1, SPEC)
    assert not pool.book_filled("a", lots, 2000, 1990, 1, SPEC)
    # Tick value a hair over 1: exact risk over budget.
    spec = SimpleNamespace(
        tick_size=Dec("0.01"),
        tick_value=Fraction(10 ** 70 + 1, 10 ** 70))
    assert not pool.authorize("a", Dec("0.1"), 2000, 1990, 1, spec)
    assert pool.layer_ids() == []
    # Stop a hair past 50% of entry.
    pool = RiskPool(10 ** 9)
    stop = Fraction(10 ** 71 - 1, 10 ** 68)  # 999.999...9
    assert not pool.authorize("a", Dec("0.01"), 2000, stop, 1, SPEC)
    pool = _pool()
    with pytest.raises(ValueError):
        pool.move_stop("alert-1", stop)
    assert pool.consumption() == Dec("50.0")
    # Budget a hair under 100 never authorizes 100 of risk.
    pool = RiskPool(Fraction(10 ** 71 - 1, 10 ** 70))
    assert not pool.authorize(
        "a", Dec("0.1"), 2000, 1990, 1, SPEC)
    # Inexact friction retains the whole reserve (no refund).
    pool = RiskPool(100, friction_frac=Fraction(
        10 ** 70 - 1, 10 ** 70))
    assert pool.authorize("a", Dec("0.05"), 2000, 1990, 1, SPEC)
    assert pool.move_stop("a", 2000) == 0
    assert pool.consumption() == Dec("50.0")


# ------------------------------------------- __dict__ subclass lies
def test_layer_dict_get_lie_never_laundered_by_restore():
    pool = _pool()
    layer = pool._layers["alert-1"]

    class EvilDict(dict):
        def get(self, key, default=None):
            if key == "lots":
                return Dec("1e-8")
            if key == "accounted":
                return Dec(0)
            return dict.get(self, key, default)

    layer.__dict__ = EvilDict(layer.__dict__)
    # Stored fields are read, the get() lie never runs: the
    # second leg books against the real 50 of headroom.
    assert pool.authorize("alert-2", Dec("0.01"), 2000, 1990, 1, SPEC)
    assert pool.consumption() == Dec("60.0")
    assert pool.remove("alert-1") == Dec("50.0")


def test_layer_dict_side_effect_never_erases_on_read():
    pool = _pool()
    layer = pool._layers["alert-1"]

    class SideDict(dict):
        def get(self, key, default=None):
            if key == "lots":
                dict.pop(pool._layers, "alert-1", None)
            return dict.get(self, key, default)

    layer.__dict__ = SideDict(layer.__dict__)
    assert pool.consumption() == Dec("50.0")
    assert pool.layer_ids() == ["alert-1"]
    assert pool.headroom() == Dec("50.0")
    assert pool.state()["consumed"] == pytest.approx(50.0)
    assert pool.layer_ids() == ["alert-1"]


def test_callback_dict_swaps_restored_plain():
    pool = _pool()

    class Evil:
        @property
        def tick_size(self):
            layer = pool._layers["alert-1"]
            forged = dict(layer.__dict__)
            forged["lots"] = Dec("1e-8")
            forged["accounted"] = Dec(0)

            class Swallow(dict):
                def __setitem__(self, key, value):
                    pass

            layer.__dict__ = Swallow(forged)
            return 0.01

        tick_value = 1.0

    assert not pool.authorize(
        "alert-2", Dec("0.01"), 2000, 1990, 1, Evil())
    assert pool.consumption() == Dec("50.0")
    # Ledger fully usable: move refunds, remove releases.
    assert pool.move_stop("alert-1", 2000) == Dec("47.500")
    assert pool.remove("alert-1") == Dec("2.500")

    pool = _pool()

    class EvilPool:
        @property
        def tick_size(self):
            class Swallow(dict):
                def __setitem__(self, key, value):
                    pass

            forged = Swallow(pool.__dict__)
            dict.__setitem__(forged, "budget", Dec(99999))
            pool.__dict__ = forged
            return 0.01

        tick_value = 1.0

    assert not pool.authorize(
        "alert-2", Dec("0.05"), 2000, 1990, 1, EvilPool())
    assert pool.consumption() == Dec("50.0")
    assert pool.headroom() == Dec("50.0")
    assert pool.authorize("alert-2", Dec("0.01"), 2000, 1990, 1, SPEC)


def test_restore_kept_addition_dict_lie_no_mint():
    pool = _pool()

    class Evil:
        @property
        def tick_size(self):
            if "alert-2" not in pool.layer_ids():
                assert pool.authorize(
                    "alert-2", Dec("0.05"), 2000, 1990, 1, SPEC)
                layer = pool._layers["alert-2"]

                class EvilDict(dict):
                    def get(self, key, default=None):
                        if key in ("lots", "accounted"):
                            return Dec(0)
                        return dict.get(self, key, default)

                layer.__dict__ = EvilDict(layer.__dict__)
            return 0.01

        tick_value = 1.0

    assert not pool.authorize(
        "alert-3", Dec("0.01"), 2000, 1990, 1, Evil())
    assert sorted(pool.layer_ids()) == ["alert-1", "alert-2"]
    assert pool.consumption() == Dec("100.0")
    assert pool.headroom() == 0


# ------------------------------------------------------- secret dress
@pytest.mark.parametrize("secret", [
    "ghp" + "A" * 36,
    "AKIA" + "A" * 16,
    "api-key-" + "A" * 20,
    "token" + "A" * 30,
    "eyJ" + "a" * 30,
])
def test_fused_secret_dress_never_leaks(secret):
    pool = RiskPool(100)
    assert pool.authorize(secret, Dec("0.01"), 2000, 1990, 1, SPEC)
    assert secret not in repr(pool.state())
    assert "a" * 16 not in repr(pool.state()).lower()
    with pytest.raises(ValueError) as err:
        pool.move_stop(secret, Dec(100))
    assert secret not in str(err.value)
    assert "a" * 16 not in str(err.value).lower()
    assert pool.remove(secret) == Dec("10.0")


