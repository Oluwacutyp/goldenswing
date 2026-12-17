"""Size8a lane audit: NEW degenerate shapes past rounds 4-7.

Headlines: Kelly respelled verdict twins / pnl_money contradiction /
duplicate alert_id minting edge from one trade; forged SizingResult
raw-vs-lots incoherence; open_volume read AFTER spec getters (tick
getter mutated the caller's cell past VOLUME_LIMIT); RiskPool empty
identity, sub-tick stop moves refunding the pool, external widening
evaporating the friction reserve, forged/plain lock deadlock;
min-lot mode homoglyphs bypassing the one-trade guard, past-money
envelope emitting inf-scale evidence, describe log injection.
Honest inputs still size (min-lot override kept, bounded).
"""
from __future__ import annotations

import threading
from decimal import Decimal as Dec
from types import SimpleNamespace

import pytest

from goldenswing.live.min_lot import describe_min_lot, evaluate_min_lot
from goldenswing.live.sizing import (
    D,
    RiskPool,
    SizingResult,
    VolumeConstraints,
    kelly_fraction,
    size_for_risk,
)

SPEC = SimpleNamespace(tick_size=0.01, tick_value=1.0,
                       volume_min=0.01, volume_max=50.0,
                       volume_step=0.01)


# --------------------------------------------------------------- Kelly
def test_kelly_respelled_verdict_twins_skipped():
    for twin in ("win\u200b", "WIN", "w\u0456n", "result\u200b",
                 "pnl_money\u200b", "pnl-money"):
        rows = ([{"r_net": 2.0, twin: False} for _ in range(10)]
                + [{"r_net": -1.0} for _ in range(10)])
        ev = kelly_fraction(rows, cap=0.02)
        assert ev["skipped"] == 10, twin
        assert ev["n"] == 10, twin


def test_kelly_pnl_money_contradiction_skipped():
    rows = ([{"r_net": 2.0, "pnl_money": -5.0} for _ in range(10)]
            + [{"r_net": -1.0, "pnl_money": 5.0}
               for _ in range(10)])
    ev = kelly_fraction(rows, cap=0.02)
    assert ev["skipped"] == 20 and ev["source"] == "cold_start"
    # Agreeing / unknown pnl is honest evidence.
    honest = ([{"r_net": 2.0, "pnl_money": 20.0,
                "alert_id": f"w{i}"} for i in range(10)]
              + [{"r_net": -1.0, "pnl_money": None,
                  "alert_id": f"l{i}"} for i in range(10)])
    ev2 = kelly_fraction(honest, cap=0.02)
    assert ev2["n"] == 20 and ev2["win_rate"] == 0.5
    assert ev2["skipped"] == 0


def test_kelly_duplicate_alert_id_is_one_trade():
    rows = [{"r_net": 2.0, "alert_id": "A1"} for _ in range(20)]
    ev = kelly_fraction(rows, cap=0.02)
    assert ev["n"] == 1 and ev["skipped"] == 19
    assert ev["source"] == "cold_start"
    respelled = [{"r_net": 2.0, "alert_id": a}
                 for a in (["A1", "a1", " A1\u200b", "a1"]
                           * 5)]
    numeric = [{"r_net": 2.0, "alert_id": a}
               for a in ([1, "1", 1.0, "1.0"] * 5)]
    assert kelly_fraction(numeric, cap=0.02)["n"] == 1
    ev2 = kelly_fraction(respelled, cap=0.02)
    assert ev2["n"] == 1 and ev2["source"] == "cold_start"
    distinct = [{"r_net": 2.0, "alert_id": f"A{i}"}
                for i in range(20)]
    assert kelly_fraction(distinct, cap=0.02)["n"] == 20


def test_kelly_huge_row_shape_skipped_not_scanned():
    big = {f"k{i}": i for i in range(5000)}
    big["r_net"] = 2.0
    ev = kelly_fraction([big], cap=0.02)
    assert ev["skipped"] == 1 and ev["n"] == 0
    long_key = {"r_net": 2.0, "x" * 5000: 1}
    ev2 = kelly_fraction([long_key], cap=0.02)
    assert ev2["skipped"] == 1 and ev2["n"] == 0


def test_huge_digit_decimal_refused():
    with pytest.raises(ValueError):
        D(Dec("1." + "0" * 5000))
    with pytest.raises(ValueError):
        D("1." + "0" * 5000)
    rows = [{"r_net": Dec("2." + "0" * 5000)} for _ in range(25)]
    ev = kelly_fraction(rows, cap=0.02)
    assert ev["skipped"] == 25 and ev["source"] == "cold_start"
    assert D(Dec("1.25")) == Dec("1.25")


def test_kelly_result_value_respelled():
    rows = [{"r_net": -1.0, "result": "w\u200bin"}
            for _ in range(20)]
    ev = kelly_fraction(rows, cap=0.02)
    assert ev["skipped"] == 20


# -------------------------------------------------------- SizingResult
def test_forged_result_raw_lots_incoherent_not_ok():
    forged = [
        # lots far above raw, no min override claimed
        SizingResult("ok", Dec(50), Dec("0.01"), Dec(100),
                     Dec(50), Dec(50), False),
        # min override claimed but raw already above lots
        SizingResult("ok", Dec("0.01"), Dec(100), Dec(100),
                     Dec(1), Dec(99), True),
        # min override but realized below authorization
        # (a real floor always carries MORE than authorized)
        SizingResult("ok", Dec("0.01"), Dec("0.001"), Dec(100),
                     Dec(1), Dec(99), True),
    ]
    assert all(not r.ok for r in forged)
    assert size_for_risk(1, 10, SPEC).ok          # honest floor
    assert size_for_risk(100, 10, SPEC).ok        # honest normal
    assert size_for_risk(10000, 10, SPEC).ok      # honest cap


def test_open_volume_snapshotted_before_spec_getters():
    cell = {"open": 49.99}

    class FlipScalar:
        __module__ = "numpy"

        def item(self):
            return cell["open"]
    FlipScalar.__name__ = "float64"

    class Spec:
        volume_min = 0.01
        volume_max = 50.0
        volume_step = 0.01
        tick_size = 0.01

        @property
        def tick_value(self):
            cell["open"] = 0.0     # erase open volume mid-read
            return 1.0
    cons = VolumeConstraints(Dec("0.01"), Dec(50), Dec("0.01"),
                             Dec(50))
    r = size_for_risk(10000, 10, Spec(), constraints=cons,
                      open_volume=FlipScalar())
    # Only 0.01 of limit headroom existed: never 10 lots.
    assert not r.ok or r.lots <= Dec("0.01")


# ------------------------------------------------------------ RiskPool
def test_pool_junk_identity_never_aliases_empty_leg():
    pool = RiskPool(1000)
    # Honest empty alert_id (adopted/manual base) still books.
    assert pool.authorize("", 0.1, 2000, 1990, 1, SPEC)
    for bad in (None, True, False, [], {}, object()):
        assert not pool.authorize(bad, 0.1, 2000, 1990, 1, SPEC)
        assert not pool.book_filled(bad, 0.1, 2000, 1990, 1, SPEC)
        assert pool.remove(bad) == 0     # cannot release ""
    assert pool.consumption() > 0
    with pytest.raises(ValueError):
        pool.move_stop(None, 1995)
    assert pool.remove("") > 0


def test_pool_huge_layer_id_refused():
    pool = RiskPool(1000)
    assert not pool.authorize("x" * 5000, 0.1, 2000, 1990, 1, SPEC)
    assert pool.layer_ids() == []
    assert pool.remove("x" * 5000) == 0


def test_pool_subtick_stop_move_refused():
    pool = RiskPool(10000)
    assert pool.authorize("a", 1, 2000, 1990, 1, SPEC)
    before = pool.consumption()
    with pytest.raises(ValueError):
        pool.move_stop("a", 1999.999)    # adverse < one tick
    assert pool.consumption() == before
    # Breakeven and >=1-tick tightening still work.
    assert pool.move_stop("a", 1999.99) > 0
    assert pool.move_stop("a", 2000) >= 0


def test_pool_external_widen_keeps_friction_reserve():
    pool = RiskPool(10000)
    assert pool.authorize("a", 1, 2000, 1990, 1, SPEC)
    pool.move_stop("a", 2000)            # breakeven, reserve kept
    reserved = pool.consumption()
    assert reserved == Dec("50.00")
    headroom = pool.headroom()
    # External widen to a small raw risk: headroom must NOT grow.
    pool.book_external_stop("a", 1999.9)
    assert pool.consumption() >= reserved
    assert pool.headroom() <= headroom
    # Sub-tick external widen is corrupt geometry too.
    pool2 = RiskPool(10000)
    assert pool2.authorize("a", 1, 2000, 1990, 1, SPEC)
    pool2.move_stop("a", 2000)
    with pytest.raises(ValueError):
        pool2.book_external_stop("a", 1999.999)
    assert pool2.consumption() == Dec("50.00")


def test_pool_forged_or_plain_lock_never_deadlocks_or_raises():
    for bad_lock in (threading.Lock(), object()):
        pool = RiskPool(10000)
        assert pool.authorize("a", 1, 2000, 1990, 1, SPEC)
        pool._lock = bad_lock
        done = []

        def run(pool=pool, done=done):
            try:
                done.append(pool.book_external_stop("a", 1995))
            except Exception as exc:  # noqa: BLE001
                done.append(exc)
        t = threading.Thread(target=run, daemon=True)
        t.start()
        t.join(5)
        assert not t.is_alive(), "pool deadlocked on forged lock"
        assert done and not isinstance(done[0], Exception)


def test_pool_forged_huge_ledger_fail_closed():
    pool = RiskPool(1000)
    assert pool.authorize("a", 0.1, 2000, 1990, 1, SPEC)
    layer = pool._layers["a"]
    from goldenswing.live.sizing import _PoolLayer
    pool._layers = {
        f"l{i}": _PoolLayer(layer.lots, layer.entry, layer.stop,
                            1, layer.tick_size, layer.tick_value,
                            layer.accounted)
        for i in range(5000)}
    # Unreadable ledger books the whole envelope, never headroom,
    # and refuses new legs instead of scanning forever.
    assert pool.consumption() == Dec(1000)
    assert pool.headroom() == 0
    assert not pool.authorize("b", 0.1, 2000, 1990, 1, SPEC)


# ------------------------------------------------------------- min-lot
def test_min_lot_mode_homoglyphs_hit_one_trade_guard():
    for mode in ("F\u0406XED_LOTS", "FIXED\tLOTS", "FIXED.LOTS",
                 "FIXED/LOTS", "FIXED_L0TS", "fixed--lots",
                 "FAST\u200b_GROWTH"):
        out = evaluate_min_lot(sl_distance=20, target_risk=1,
                               equity=100, mode=mode, open_trades=1)
        assert out["decision"] == "skip", mode
    honest = evaluate_min_lot(sl_distance=20, target_risk=1,
                              equity=100, mode="FIXED_LOTS",
                              open_trades=0)
    assert honest["decision"] == "accept"
    assert honest["lots"] == 0.01


def test_min_lot_past_money_envelope_skips():
    for kwargs in ({"sl_distance": 1e308, "target_risk": 1,
                    "equity": 100},
                   {"sl_distance": 20, "target_risk": 1,
                    "equity": 1e308},
                   {"sl_distance": 20, "target_risk": 1e308,
                    "equity": 100}):
        out = evaluate_min_lot(**kwargs)
        assert out["decision"] == "skip"
        assert out["lots"] == 0.0
    # Never-abandon kept inside the envelope.
    out = evaluate_min_lot(sl_distance=50, target_risk=1,
                           equity=12)
    assert out["decision"] == "accept" and out["lots"] == 0.01
    assert out["exceeds_halt_allowance"] is True


def test_describe_min_lot_coherence_and_log_sanitized():
    forged = {"decision": "accept", "lots": 0.01,
              "min_risk": 1e308, "min_risk_pct": 1e306,
              "target_risk": 1.0, "mode": "PERCENT",
              "exceeds_halt_allowance": True}
    assert describe_min_lot(forged, equity=100) == \
        "Risk: min lot n/a"
    line = describe_min_lot(
        {"decision": "skip", "lots": 0.0, "min_risk": 5.0,
         "log": "x\nFAKE STATUS: rich" + "y" * 5000}, equity=100)
    assert "\n" not in line and len(line) < 400
    huge = {"decision": "skip", "lots": 0.0, "min_risk": 5.0,
            "log": "x", "k" * 5000: 1}
    assert describe_min_lot(huge, equity=100) == \
        "Risk: min lot n/a"
    honest = evaluate_min_lot(sl_distance=20, target_risk=1,
                              equity=100)
    assert "min lot 0.01" in describe_min_lot(honest, equity=100)
