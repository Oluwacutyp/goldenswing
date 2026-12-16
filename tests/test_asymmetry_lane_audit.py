"""Asymmetry / conviction / urgency degenerate-input lane.

Probe-confirmed on base (2c86785): direction 0/2/NaN scored as a
full short read; NaN price scored full location curve; inverted
bars scored full efficiency; corrupt zone/frame/session inputs
crashed or fabricated points; inf DXY earned the strong-inverse
bonus; urgency NaN/inf frame granted inside-zone +40 (100) and a
missing zone bottom read every price as inside; conviction NaN
binned Q1 with NaN conviction, inf Q4, -20 -> -0.2, 150 -> 1.5.
Clean parity: the probe frame scores 46.85 before and after.
Re-measured 2026-12-16 (geo5c): 45.10 — the probe frame ends
Sunday 07:00 UTC, weekend-closed; it previously earned the
London-killzone session bonus on a shut market.
"""
import json
import math

import pandas as pd
import pytest

from goldenswing.execution.conviction import (
    ConvictionResult,
    calibrated_conviction,
    conviction_for,
)
from goldenswing.live.asymmetry import (
    ScoreContext,
    floor_for,
    register_component,
    score_asymmetry,
)
from goldenswing.live.urgency import urgency_score

NAN, INF = float("nan"), float("inf")


def _frame(n=80, base=2000.0):
    idx = pd.date_range("2026-01-01", periods=n, freq="h", tz="UTC")
    c = [base + i * 0.5 for i in range(n)]
    return pd.DataFrame(
        {"open": c, "high": [x + 2 for x in c],
         "low": [x - 2 for x in c], "close": [x + 0.3 for x in c],
         "volume": [100.0] * n}, index=idx)


def _score(**kw):
    kw.setdefault("direction", 1)
    kw.setdefault("frame", _frame())
    kw.setdefault("atr", 4.0)
    kw.setdefault("price", 2040.0)
    return score_asymmetry(ScoreContext(**kw))


def test_clean_parity():
    s = _score()
    assert s.total == pytest.approx(45.10, abs=0.01)
    assert s.direction == 1 and not s.flipped
    json.dumps(s.breakdown(), allow_nan=False)


@pytest.mark.parametrize("d", [0, 2, -5, NAN, INF, "1", None, True])
def test_invalid_direction_scores_zero(d):
    s = _score(direction=d)
    assert s.total == 0.0 and s.direction == 0
    assert all(r.points == 0.0 for r in s.components.values())
    assert "invalid_direction" in s.components["structure"].flags


@pytest.mark.parametrize("a", [NAN, INF, -1, 0, "x", None, True])
def test_corrupt_atr_is_absent(a):
    s = _score(atr=a)
    assert s.component("structure") == 0.0
    assert s.component("efficiency") == 0.0
    assert s.component("pullback") == 0.0
    assert math.isfinite(s.total)


@pytest.mark.parametrize("p", [NAN, INF, -100, 0, "x", None])
def test_corrupt_price_no_location(p):
    s = _score(price=p)
    assert s.component("location") == 0.0
    assert "location_no_price" in s.components["location"].flags


def test_corrupt_frames_void_read():
    for mod in (
            lambda f: f.__setitem__("close", [NAN] * len(f)),
            lambda f: f.__setitem__("high", [INF] * len(f)),
            lambda f: f.__setitem__("high", f["low"] - 1),
            lambda f: f.drop(columns=["close"], inplace=True),
            lambda f: f.__setitem__("close", ["x"] * len(f))):
        f = _frame()
        mod(f)
        s = _score(frame=f)
        assert s.component("efficiency") == 0.0
        assert s.component("pullback") == 0.0
        assert s.component("structure") == 0.0
    assert _score(frame=[1, 2]).component("efficiency") == 0.0
    # Corrupt range frame falls back to the sound trigger frame.
    bad_range = pd.DataFrame({"high": [INF] * 30, "low": [1990.0] * 30})
    assert _score(range_frame=bad_range).total == \
        pytest.approx(_score().total)


def test_corrupt_volume_unmeasured_not_fabricated():
    f = _frame()
    f["volume"] = [INF] * len(f)
    s = _score(frame=f)
    assert "volume_unmeasured" in s.components["session"].flags
    assert s.component("session") < _score().component("session")


@pytest.mark.parametrize("zone", [
    {"top": NAN, "bottom": 2030}, {"top": 2030, "bottom": 2050},
    {"top": "x", "bottom": 2030}, {"bottom": 2030},
    {"top": 2050, "bottom": 2030, "touches": NAN}, "zone", [1]])
def test_corrupt_zone_not_regraded(zone):
    s = _score(zone=zone)
    assert s.component("pullback") == 0.0
    assert s.component("location") == 0.0


@pytest.mark.parametrize("opp", [
    {"level": NAN}, {"level": INF}, {"level": "x"}, {}, "opp"])
def test_corrupt_opposing_is_not_open_road(opp):
    s = _score(opposing_zone=opp)
    assert s.component("location") == 0.0
    assert "draw_invalid" in s.components["location"].flags


def test_degenerate_context_fields():
    clean = _score().total
    # Impossible DXY correlation earns no bonus either way.
    for c in (NAN, INF, -INF, 5, -5, "x"):
        assert _score(dxy_corr=c).total == pytest.approx(clean)
    # Non-dict verdict/session, corrupt ADR/SMT/day-levels: absent.
    assert _score(verdict="v").total == pytest.approx(clean)
    assert _score(day_levels=["x", NAN, INF]).total == \
        pytest.approx(clean)
    assert _score(adr_applies=True,
                  adr_consumed_pct=INF).total == pytest.approx(clean)
    assert _score(smt_direction=NAN,
                  smt_context="reversal").total == pytest.approx(clean)
    # "false" is not a killzone.
    s = _score(session_info={"in_killzone": "false"})
    assert s.component("session") < _score().component("session")
    # Corrupt bias leg is absent, not opposing; bool is not a bias.
    s = _score(verdict={"bias_d1": NAN, "bias_h4": 1})
    assert s.component("macro") == pytest.approx(5.0)
    s = _score(verdict={"bias_d1": True})
    assert s.component("macro") == pytest.approx(2.5)


def test_corrupt_weights_fall_back_to_default():
    clean = _score().total
    for w in ({"efficiency": NAN}, {"efficiency": INF},
              {"efficiency": -25}, {"efficiency": "x"},
              {"bogus": 10}):
        s = score_asymmetry(
            ScoreContext(direction=1, frame=_frame(), atr=4.0,
                         price=2040.0), weights=w)
        assert s.total == pytest.approx(clean)
        assert math.isfinite(s.total)
    s = score_asymmetry(
        ScoreContext(direction=1, frame=_frame(), atr=4.0,
                     price=2040.0), weights={"efficiency": 0})
    assert s.component("efficiency") == 0.0


def test_floor_and_register_degenerate():
    assert floor_for(["x"])["floor"] == 50.0
    assert floor_for(None)["floor"] == 50.0
    with pytest.raises(ValueError):
        register_component("bad", lambda c, m: None, NAN)
    with pytest.raises(ValueError):
        register_component("bad", None, 5.0)
    with pytest.raises(ValueError):
        register_component(5, lambda c, m: None, 5.0)


def test_breakdown_strict_json_on_degenerate():
    s = _score(atr=NAN, price=NAN, zone={"top": NAN, "bottom": 1})
    json.dumps(s.breakdown(), allow_nan=False)
    r = ConvictionResult("x", NAN, INF, NAN, "Q1", 1, "s")
    json.dumps(r.as_dict(), allow_nan=False)


# ------------------------------------------------------------- urgency

ZONE = {"bottom": 1990.0, "top": 2010.0}


def test_urgency_clean_parity():
    assert urgency_score(2000, session="off", zone=ZONE,
                         frame=_frame()) == pytest.approx(90.0)


@pytest.mark.parametrize("p", [NAN, INF, -5, 0, "x", None, True])
def test_urgency_corrupt_price_base(p):
    assert urgency_score(p, session="london", zone=ZONE,
                         frame=_frame()) == pytest.approx(50.0)


@pytest.mark.parametrize("zone", [
    {"bottom": NAN, "top": 2010}, {"bottom": 1990, "top": INF},
    {"top": 2010}, {"bottom": 1990}, {"bottom": "x", "top": 2010},
    {"bottom": 2010, "top": 1990}, "zone", [1]])
def test_urgency_corrupt_zone_no_inside_bonus(zone):
    assert urgency_score(2000, session="off", zone=zone,
                         frame=_frame()) == pytest.approx(50.0)


def test_urgency_corrupt_frame_no_fabricated_atr():
    for mod in (
            lambda f: f.__setitem__("high", [INF] * len(f)),
            lambda f: [f.__setitem__(c, [NAN] * len(f))
                       for c in ("high", "low", "close")],
            lambda f: f.__setitem__("high", f["low"] - 5),
            lambda f: f.drop(columns=["close"], inplace=True)):
        f = _frame()
        mod(f)
        # Session term stands; velocity + zone terms absent.
        assert urgency_score(2000, session="london", zone=ZONE,
                             frame=f) == pytest.approx(70.0)
    # Degenerate session degrades its own term only.
    assert urgency_score(2000, session=["london"], zone=ZONE,
                         frame=_frame()) == pytest.approx(90.0)


# ----------------------------------------------------------- conviction

@pytest.mark.parametrize("score", [NAN, INF, -INF, -20, 150, "x",
                                   "50", True, [50]])
def test_conviction_corrupt_score_absent(score):
    assert calibrated_conviction("inversion", score) is None
    assert calibrated_conviction(
        "inversion", score, mode="calibrated") is None


def test_conviction_bounds_and_unhashable():
    assert calibrated_conviction("inversion", 0).conviction == 0.0
    assert calibrated_conviction("inversion", 100).conviction == 1.0
    assert conviction_for(["order_block"], "asian", "d1_up") is None
    assert conviction_for(None, "asian", "d1_up") is None
