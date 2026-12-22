"""Risk round5 slice B: geometry floor + entry validator.

Probe-confirmed on base (69d8403): validator string/Decimal/huge-int
candles RAISED (float() checked, originals used in arithmetic), bool
candle validated, epsilon ATR (1e-12) validated strength 1.0, ATR
1e308 validated close_back, huge/epsilon POI frames confirmed,
np.bool_ direction confirmed, incomparable frame/context labels
raised, forged CandleValidation/POIConfirmation kept truthy junk
("false", strength 9, junk shapes) and aliased caller containers,
choose_entry_type rested a limit on invalid/bool/over-range strength
and raised on foreign validation / unhashable setup_kind.
Geometry floor + composed r_floor/ladder/friction/chase boundaries
were already fail-closed; pinned here as the composed rehearsal.
"""
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from goldenswing.entry.validator import (
    CandleValidation,
    EntryType,
    POIConfirmation,
    choose_entry_type,
    confirm_at_poi,
    validate_bearish_rejection,
    validate_bullish_rejection,
)
from goldenswing.execution.friction_gate import assess_entry_friction
from goldenswing.execution.geometry_floor import (
    GeometryAssessment,
    assess_geometry,
    floor_verdict_block,
)
from goldenswing.execution.mt5 import select_order_type
from goldenswing.live.shared_mechanisms import assess_r_floor, declare_ladder

NAN, INF = float("nan"), float("inf")
BEAR = (3700.0, 3703.0, 3699.0, 3699.5, 3702.0, 2.0)  # sound rejection


def test_candle_coercion_never_validates_or_raises():
    assert validate_bearish_rejection(*BEAR).valid
    for bad in ("3700", True, Decimal(3700), 10**400, NAN, INF, None):
        assert not validate_bearish_rejection(
            bad, *BEAR[1:]).valid
        assert not validate_bearish_rejection(
            *BEAR[:5], bad).valid  # atr slot
    assert not validate_bullish_rejection(
        True, 2, 0.5, 1.5, 0.75, 0.5).valid  # bool open == 1.0
    assert not validate_bearish_rejection(
        "3700", "3703", "3699", "3699.5", "3702", "2").valid


def test_candle_atr_envelope():
    # Epsilon ATR: any wiggle is 1e10 ATR — unmeasurable, refuse.
    assert not validate_bearish_rejection(
        3700, 3700.01, 3699.99, 3699.995, 3700.01, 1e-12).valid
    # ATR beyond the price itself is corrupt (chase-gate rule);
    # close_back's fixed 0.3 strength must not validate on it.
    assert not validate_bearish_rejection(
        3700, 3701, 3699, 3699.5, 3700, 1e308).valid
    assert not validate_bearish_rejection(
        1e308, 1.7e308, 9e307, 9.5e307, 1.6e308, 1e308).valid
    assert not validate_bullish_rejection(
        3700, 3701, 3699, 3700.5, 3700, 0).valid


def test_forged_candle_validation_sanitized():
    for forged in (CandleValidation("false", "junk", 9),
                   CandleValidation(True, "rejection_wick", INF),
                   CandleValidation(True, "rejection_wick", True),
                   CandleValidation(1, "rejection_wick", 0.9),
                   CandleValidation(True, None, 0.9)):
        assert forged.valid is False
        assert forged.strength == 0.0
    sound = CandleValidation(True, "rejection_wick", 0.9)
    assert sound.valid is True and sound.strength == 0.9


def test_choose_entry_type_fail_closed():
    strong = CandleValidation(True, "rejection_wick", 0.9)
    assert choose_entry_type("x", strong) is EntryType.LIMIT_AT_ZONE
    assert choose_entry_type("sr_flip", strong) \
        is EntryType.LIMIT_AT_ZONE
    assert choose_entry_type("breakout", strong) \
        is EntryType.MARKET_ON_CONFIRM
    # Invalid / forged / foreign validation never rests a limit.
    for val in (CandleValidation(False, "none", 0.9),
                CandleValidation(True, "rejection_wick", 9),
                CandleValidation(True, "rejection_wick", True),
                None, object()):
        assert choose_entry_type("x", val) \
            is EntryType.MARKET_ON_CONFIRM
    # Unhashable / non-str setup kind: default route, no raise.
    assert choose_entry_type(["sr_flip"], strong) \
        is EntryType.LIMIT_AT_ZONE
    assert choose_entry_type(None, strong) is EntryType.LIMIT_AT_ZONE
    # Wrapper halves (battery79): a wrapped aggressive kind
    # and multi-value/junk containers never rest a limit.
    assert choose_entry_type(["breakout"], strong) \
        is EntryType.MARKET_ON_CONFIRM
    assert choose_entry_type(["sr_flip", "breakout"], strong) \
        is EntryType.MARKET_ON_CONFIRM
    assert choose_entry_type([], strong) \
        is EntryType.MARKET_ON_CONFIRM
    assert choose_entry_type([10 ** 400], strong) \
        is EntryType.MARKET_ON_CONFIRM


def _frame(rows, index=None):
    return pd.DataFrame(rows, index=index)


def test_confirm_degenerate_shapes_never_confirm():
    huge = _frame({"open": [1e308], "high": [1.7e308],
                   "low": [9e307], "close": [9.5e307]})
    assert not confirm_at_poi(huge, -1, 9e307, 1.7e308).confirmed
    eps = _frame({"open": [1e-9], "high": [2e-9],
                  "low": [5e-10], "close": [1.5e-9]})
    assert not confirm_at_poi(eps, 1, 5e-10, 2e-9).confirmed
    sound = _frame({"open": [100.0], "high": [103.0],
                    "low": [99.0], "close": [99.5]})
    assert confirm_at_poi(sound, -1, 99, 102).confirmed
    # Bool direction is the pinned bad-contract raise (np.bool_
    # used to slip past isinstance(bool) and confirm); bool or
    # huge POI band: no confirmation.
    with pytest.raises(ValueError):
        confirm_at_poi(sound, np.bool_(True), 99, 102)
    assert not confirm_at_poi(sound, -1, True, 102).confirmed
    assert not confirm_at_poi(sound, -1, 99, 1e308).confirmed
    # Numeric-string columns are a corrupt shape, not producer bars.
    strs = _frame({"open": ["100"], "high": ["103"],
                   "low": ["99"], "close": ["99.5"]})
    assert not confirm_at_poi(strs, -1, 99, 102).confirmed
    bools = _frame({"open": [True], "high": [True],
                    "low": [True], "close": [True]})
    assert not confirm_at_poi(bools, 1, 0.5, 1.5).confirmed


def test_confirm_label_shapes_never_raise():
    frame = _frame({"open": [100.0], "high": [101.0],
                    "low": [99.5], "close": [100.5]}, index=["a"])
    ctx = _frame({"open": [100.0], "high": [101.0],
                  "low": [99.5], "close": [100.5]}, index=[1])
    assert not confirm_at_poi(
        frame, 1, 99, 101, context=ctx).confirmed


def test_forged_poi_confirmation_sanitized_and_copied():
    shapes, idx = ["rejection"], {"rejection": 1}
    ann = POIConfirmation("false", "junk", "idx", "d",
                          shapes=shapes, bar_indices=idx)
    shapes.append("bos")
    idx["bos"] = 2
    assert ann.confirmed is False and ann.shape == "none"
    assert ann.shapes == [] and ann.bar_indices == {}
    shapes2 = ["rejection", "rejection", "junk", 123]
    ann2 = POIConfirmation(True, "rejection", 1, "d",
                           shapes=shapes2,
                           bar_indices={"rejection": 1, "junk": 2})
    shapes2.append("bos")
    assert ann2.confirmed is True
    assert ann2.shapes == ["rejection"]  # deduped, junk dropped, copy
    assert ann2.bar_indices == {"rejection": 1}


def test_geometry_floor_boundaries_and_forgery():
    ok = assess_geometry(entry=3700, invalidation=3697,
                         targets=[3710], direction=1, atr=10)
    assert ok.refused is False  # exactly 0.30 / 1.00 ATR passes
    assert assess_geometry(entry=3700, invalidation=3697.01,
                           targets=[3710], direction=1,
                           atr=10).refused is True
    assert assess_geometry(entry=3700, invalidation=3690,
                           targets=[3709.99], direction=1,
                           atr=10).refused is True
    for kw in ({"entry": "3700"}, {"entry": True},
               {"invalidation": 3701},  # wrong-side stop (long)
               {"targets": [3699]},     # wrong-side target
               {"targets": [3710, NAN]}, {"atr": 1e-12},
               {"atr": INF}, {"direction": "1"},
               {"direction": True}, {"entry": 1e308}):
        base = {"entry": 3700, "invalidation": 3690,
                "targets": [3710], "direction": 1, "atr": 10}
        assert assess_geometry(**{**base, **kw}).refused is True
    forged = GeometryAssessment(refused=False)
    assert forged.refused is True
    assert floor_verdict_block(forged)["verdict"] == "refused"
    assert floor_verdict_block(object())["verdict"] == "refused"


def test_composed_live_shape_rehearsal():
    """Triangle 1.47R extension + killzone resting limit, composed
    with geometry/friction/ladder on the same executed geometry."""
    # Short triangle: first target 3664.44 pays 1.47R net (spread
    # 0.24); census extension 3659.45 is the real further level.
    r = assess_r_floor(entry_fill=3669.09, stop=3671.97, direction=-1,
                       targets=[3664.44], spread=0.24,
                       extension_levels=[(
                           3659.45, "census head_shoulders target")])
    assert r["decision"] == "plan_further"
    assert r["first_net_r"] == pytest.approx(1.47, abs=0.01)
    assert r["planned_target"] == 3659.45
    assert r["planned_net_r"] >= 1.50
    # Without the real extension the 1.47R target refuses — the
    # floor never moves to meet it.
    r2 = assess_r_floor(entry_fill=3669.09, stop=3671.97,
                        direction=-1, targets=[3664.44], spread=0.24)
    assert r2["decision"] == "refuse"
    # Geometry + friction on that geometry: inv 2.88 = 0.36 ATR(8)
    # >= 0.30, target 9.64 = 1.21 ATR >= 1.00; spread/stop 0.083.
    geo = assess_geometry(entry=3669.09, invalidation=3671.97,
                          targets=[3659.45], direction=-1, atr=8)
    assert geo.refused is False
    assert assess_entry_friction(
        entry=3669.09, stop=3671.97,
        spread_price=0.24).refused is False
    assert assess_entry_friction(  # spread/stop 0.104 > 0.10
        entry=3669.09, stop=3671.97,
        spread_price=0.30).refused is True
    # Ladder rungs >= 1.0R apart (risk 2.88): 3720/3730/3745 shape
    # on a long; a 0.5R-spaced rung is skipped, never planned.
    lad = declare_ladder(entry=3700, stop=3690, direction=1,
                         targets=[3716, 3721, 3730], spread=0.24)
    prices = [leg["price"] for leg in lad.legs]
    assert prices == [3716.0, 3730.0, 3740.0]
    assert prices[1] - prices[0] >= 10.0
    assert prices[2] - prices[1] >= 10.0
    # Killzone short: entry far above price rests a limit at the
    # level — never chases down to market, market intent included
    # (chase >> 0.5 ATR cap).
    for intent in ("limit", "market"):
        kind, level, _ = select_order_type(
            direction=-1, price=3650, entry_ref=3700, atr=10,
            intent_family=intent)
        assert (kind, level) == ("limit", 3700.0)
    # Chase cap boundary: exactly 0.5 ATR markets, beyond rests.
    assert select_order_type(direction=1, price=3705,
                             entry_ref=3700, atr=10,
                             intent_family="market")[0] == "market"
    assert select_order_type(direction=1, price=3705.01,
                             entry_ref=3700, atr=10,
                             intent_family="market")[0] == "limit"
