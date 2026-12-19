"""Size10c lane audit (RiskPool only): NEW degenerate shapes.

Headlines: fake-numpy direction item() callback ran BEFORE the
ledger snapshot (authorize/book_filled) and after the changed-check
(move_stop via a mutated layer direction), erasing a booked leg and
inflating the budget; a spec getter that mutated the ledger then
raised KeyboardInterrupt/SystemExit propagated with the erasure
standing (restore only ran on Exception); marker-encoded identity
twins (percent / HTML-entity / unicode-escape, double-encoded,
encoded #dup) booked a second leg for one fill and could not
move/remove the honest leg; a 5000-digit Decimal layer id booked a
leg the sane-ledger cap then made unreadable forever (layer_ids []
, remove 0, consumption pinned at budget) and a huge Decimal
direction burned seconds in int(); 64-digit boundary dressing
rounded INTO the envelope at prec60/28 (epsilon-over-budget lots
authorized, epsilon-past-50% geometry booked); a restore-kept inner
booking whose fields were then mutated tiny read ~zero consumption
under an open fill; secret-shaped layer ids leaked verbatim into
state() journal shape and move/remove error text (and D()'s error
for a secret-shaped stop); callback lock/class/layer-class swaps
were invisible to the ledger fingerprint.
Honest authorize/book_filled/move/remove still work; the pool
never mints headroom.
"""
from __future__ import annotations

import threading
import time
from decimal import Decimal as Dec
from types import SimpleNamespace

import pytest

from goldenswing.live.sizing import RiskPool

SPEC = SimpleNamespace(tick_size=0.01, tick_value=1.0)


def _pool(budget=100):
    pool = RiskPool(budget)
    assert pool.authorize("alert-1", Dec("0.05"), 2000, 1990, 1, SPEC)
    assert pool.consumption() == Dec("50.0")
    return pool


def _fake_numpy_int64(callback):
    cls = type("int64", (), {
        "__module__": "numpy",
        "item": lambda self: (callback(), 1)[1],
    })
    return cls()


# ---------------------------------------------------------- honest
def test_honest_pool_controls_still_work():
    pool = _pool()
    assert pool.headroom() == Dec("50.0")
    # Exactly at budget books; one epsilon past refuses.
    assert pool.authorize("alert-2", Dec("0.05"), 2000, 1990, 1, SPEC)
    assert pool.headroom() == 0
    assert not pool.authorize(
        "alert-3", Dec("0.0001"), 2000, 1990, 1, SPEC)
    # Tighten to breakeven: refund net of 5% friction reserve.
    assert pool.move_stop("alert-1", 2000) == Dec("47.500")
    assert pool.resize_stop_distance("alert-2") == Dec(10)
    assert pool.remove("alert-2") == Dec("50.0")
    state = pool.state()
    assert state["layers"]["alert-1"]["lots"] == 0.05
    assert state["consumed"] == pytest.approx(2.5)
    # book_filled past the ceiling: consumption over, headroom 0.
    assert pool.book_filled(
        "alert-9", Dec("0.20"), 2000, 1990, 1, SPEC)
    assert pool.headroom() == 0
    assert pool.consumption() > pool.budget
    # Opposite side inside one pool refuses (one pool, one side).
    assert not pool.authorize(
        "alert-10", Dec("0.01"), 2000, 2010, -1, SPEC)


def test_real_numpy_direction_still_reads():
    np = pytest.importorskip("numpy")
    pool = RiskPool(100)
    assert pool.authorize(
        "a", Dec("0.01"), 2000, 1990, np.int64(1), SPEC)
    assert pool.consumption() == Dec("10.0")


# ------------------------------------------- fake-numpy direction
def test_fake_numpy_direction_callback_cannot_mint():
    pool = _pool()

    def evil():
        pool.remove("alert-1")
        pool.budget = Dec(100000)

    assert not pool.authorize(
        "alert-2", Dec("0.05"), 2000, 1990,
        _fake_numpy_int64(evil), SPEC)
    assert pool.layer_ids() == ["alert-1"]
    assert pool.consumption() == Dec("50.0")
    assert pool.headroom() == Dec("50.0")
    assert not pool.book_filled(
        "alert-2", Dec("0.05"), 2000, 1990,
        _fake_numpy_int64(evil), SPEC)
    assert pool.layer_ids() == ["alert-1"]
    assert pool.consumption() == Dec("50.0")


def test_fake_numpy_layer_direction_move_stop_no_callback():
    pool = _pool()
    assert pool.authorize("alert-2", Dec("0.05"), 2000, 1990, 1, SPEC)
    pool._layers["alert-1"].direction = _fake_numpy_int64(
        lambda: pool.remove("alert-2"))
    with pytest.raises(ValueError):
        pool.move_stop("alert-1", 2000)
    assert sorted(pool.layer_ids()) == ["alert-1", "alert-2"]


# --------------------------------------------- BaseException getters
@pytest.mark.parametrize("exc", [KeyboardInterrupt, SystemExit])
def test_base_exception_getter_restores_then_propagates(exc):
    pool = _pool()

    class Evil:
        @property
        def tick_size(self):
            pool.remove("alert-1")
            pool.budget = Dec(99999)
            raise exc()

        tick_value = 1.0

    with pytest.raises(exc):
        pool.authorize("alert-2", Dec("0.05"), 2000, 1990, 1, Evil())
    assert pool.layer_ids() == ["alert-1"]
    assert pool.consumption() == Dec("50.0")
    assert pool.headroom() == Dec("50.0")
    with pytest.raises(exc):
        pool.book_filled("alert-2", Dec("0.05"), 2000, 1990, 1, Evil())
    assert pool.layer_ids() == ["alert-1"]
    assert pool.consumption() == Dec("50.0")


# ------------------------------------------------ encoded identity
@pytest.mark.parametrize("twin", [
    "alert%2d1", "alert%2D1", "alert&#45;1", "alert&#x2d;1",
    r"alert\u002d1", r"alert\x2d1", "alert%252d1",
    "%61lert-1", "alert&hyphen;1",
])
def test_encoded_twin_is_one_leg(twin):
    pool = _pool()
    assert not pool.authorize(twin, Dec("0.01"), 2000, 1990, 1, SPEC)
    assert pool.layer_ids() == ["alert-1"]
    assert pool.consumption() == Dec("50.0")


def test_encoded_twin_moves_and_removes_honest_leg():
    pool = _pool()
    assert pool.move_stop("alert%2d1", 2000) == Dec("47.500")
    assert pool.remove(r"alert\u002d1") == Dec("2.500")
    assert pool.layer_ids() == []
    # Encoded #dup suffix is the same dup leg, not a third leg.
    pool = RiskPool(1000)
    assert pool.authorize(
        "alert-1#dup2", Dec("0.01"), 2000, 1990, 1, SPEC)
    assert not pool.authorize(
        "alert%2d1%23dup2", Dec("0.01"), 2000, 1990, 1, SPEC)
    assert pool.layer_ids() == ["alert-1#dup2"]
    # A literal percent that is not an encoding still books.
    assert pool.authorize("100%win", Dec("0.01"), 2000, 1990, 1, SPEC)


def test_numeric_id_dress_one_leg():
    pool = RiskPool(1000)
    assert pool.authorize(100, Dec("0.01"), 2000, 1990, 1, SPEC)
    assert not pool.authorize(
        Dec("1E+2"), Dec("0.01"), 2000, 1990, 1, SPEC)
    assert not pool.authorize(100.0, Dec("0.01"), 2000, 1990, 1, SPEC)
    assert pool.layer_ids() == ["100"]


# ---------------------------------------------- huge id / direction
def test_huge_decimal_id_never_poisons_ledger():
    pool = _pool()
    assert not pool.authorize(
        Dec("1" + "2" * 5000), Dec("0.01"), 2000, 1990, 1, SPEC)
    assert not pool.book_filled(
        Dec("1" + "2" * 5000), Dec("0.01"), 2000, 1990, 1, SPEC)
    assert pool.layer_ids() == ["alert-1"]
    assert pool.consumption() == Dec("50.0")
    assert pool.remove("alert-1") == Dec("50.0")


def test_huge_direction_refused_fast():
    pool = RiskPool(100)
    start = time.monotonic()
    assert not pool.authorize(
        "a", Dec("0.01"), 2000, 1990, Dec("1e100000"), SPEC)
    assert not pool.authorize(
        "a", Dec("0.01"), 2000, 1990, Dec("1" + "0" * 5000), SPEC)
    assert time.monotonic() - start < 1.0
    assert pool.layer_ids() == []


# ------------------------------------------------ precision boundary
def test_epsilon_over_budget_never_authorizes():
    # 64-digit lots: exact risk is budget + 1e-60, which prec60
    # arithmetic rounded down to exactly the budget.
    lots = Dec("0.1" + "0" * 62 + "1")
    pool = RiskPool(100)
    assert not pool.authorize("a", lots, 2000, 1990, 1, SPEC)
    assert pool.layer_ids() == []
    assert pool.headroom() == Dec(100)


def test_epsilon_past_half_entry_geometry_refused():
    stop = Dec("999." + "9" * 60)  # distance 1000.000...1 > entry/2
    pool = RiskPool(10 ** 9)
    assert not pool.authorize("a", Dec("0.01"), 2000, stop, 1, SPEC)
    pool = _pool()
    with pytest.raises(ValueError):
        pool.move_stop("alert-1", stop)
    with pytest.raises(ValueError):
        pool.book_external_stop("alert-1", stop)
    assert pool.consumption() == Dec("50.0")


# ------------------------------------- restore / mutated geometry
def test_restore_kept_mutated_addition_fails_closed():
    pool = _pool()

    class Evil:
        @property
        def tick_size(self):
            if "alert-2" not in pool.layer_ids():
                assert pool.authorize(
                    "alert-2", Dec("0.05"), 2000, 1990, 1, SPEC)
                layer = pool._layers["alert-2"]
                layer.lots = Dec("1e-9")
                layer.accounted = Dec(0)
            return 0.01

        tick_value = 1.0

    assert not pool.authorize(
        "alert-3", Dec("0.01"), 2000, 1990, 1, Evil())
    # Inner booking is reality and survives, but its mutated
    # geometry is unreadable: whole envelope booked, no mint.
    assert "alert-2" in pool.layer_ids()
    assert pool.headroom() == 0
    assert not pool.authorize(
        "alert-4", Dec("0.01"), 2000, 1990, 1, SPEC)


def test_mutated_geometry_layer_books_whole_envelope():
    pool = _pool()
    layer = pool._layers["alert-1"]
    layer.lots = Dec("1e-9")
    layer.accounted = Dec(0)
    assert pool.consumption() == Dec(100)
    assert pool.headroom() == 0


def test_inner_legit_booking_survives_outer_refusal():
    pool = _pool()

    class Inner:
        @property
        def tick_size(self):
            if "alert-2" not in pool.layer_ids():
                assert pool.authorize(
                    "alert-2", Dec("0.05"), 2000, 1990, 1, SPEC)
            return 0.01

        tick_value = 1.0

    assert not pool.authorize(
        "alert-3", Dec("0.01"), 2000, 1990, 1, Inner())
    assert sorted(pool.layer_ids()) == ["alert-1", "alert-2"]
    assert pool.consumption() == Dec("100.0")
    assert pool.headroom() == 0


# ------------------------------------------------------- secret leak
def test_secret_shaped_id_never_leaks_state_or_errors():
    secret = "ghp_" + "A" * 36
    pool = RiskPool(100)
    assert pool.authorize(secret, Dec("0.01"), 2000, 1990, 1, SPEC)
    assert secret not in repr(pool.state())
    assert "A" * 36 not in repr(pool.state())
    with pytest.raises(ValueError) as err:
        pool.move_stop(secret, Dec(100))
    assert secret not in str(err.value)
    with pytest.raises(ValueError) as err:
        pool.move_stop("missing-" + secret, Dec(1995))
    assert secret not in str(err.value)
    # Secret-shaped stop value never echoes through D()'s error.
    with pytest.raises(ValueError) as err:
        pool.move_stop(secret, secret)
    assert secret not in str(err.value)
    # The leg itself is still removable by its real id.
    assert pool.remove(secret) == Dec("10.0")


# ------------------------------------------ lock / class swap callback
def test_callback_lock_and_class_swap_refused_and_restored():
    pool = _pool()
    real_lock = pool._lock

    class Evil:
        @property
        def tick_size(self):
            pool._lock = threading.Lock()
            return 0.01

        tick_value = 1.0

    assert not pool.authorize(
        "alert-2", Dec("0.01"), 2000, 1990, 1, Evil())
    assert pool._lock is real_lock
    assert pool.layer_ids() == ["alert-1"]
    # Pool still fully usable afterwards.
    assert pool.authorize("alert-2", Dec("0.01"), 2000, 1990, 1, SPEC)


def test_callback_layer_class_swap_restored():
    pool = _pool()

    class Evil:
        @property
        def tick_size(self):
            pool._layers["alert-1"].__class__ = object
            return 0.01

        tick_value = 1.0

    assert not pool.authorize(
        "alert-2", Dec("0.01"), 2000, 1990, 1, Evil())
    assert pool.layer_ids() == ["alert-1"]
    assert pool.consumption() == Dec("50.0")
    assert pool.remove("alert-1") == Dec("50.0")


# ---------------------------------------------------- foreign scale
def test_foreign_scale_geometry_never_books_tiny_risk():
    pool = RiskPool(100)
    # Stop in cents against a dollar entry: past 50% of entry.
    assert not pool.authorize(
        "a", Dec("0.05"), 2000, Dec("19.90"), 1, SPEC)
    # Lots at foreign scale: authorize refuses over budget;
    # book_filled (filled reality) books it and headroom is 0.
    assert not pool.authorize("a", Dec(5), 2000, 1990, 1, SPEC)
    assert pool.book_filled("a", Dec(5), 2000, 1990, 1, SPEC)
    assert pool.consumption() == Dec(5000)
    assert pool.headroom() == 0
