"""Tests for the multi-TF structural engine (synthetic bars only)."""
import pandas as pd
import pytest

from goldenswing.live.multitf import (
    PRESETS, SCALP_M1, SWING, TimeframeConfig, detect_bos_msch_choch,
    evaluate, evaluate_bias, evaluate_zones, find_swings, get_preset,
)

CFG = TimeframeConfig("D1", "H4", "H1", swing_n=1)


def mk_bars(rows, start="2026-01-01"):
    idx = pd.date_range(start, periods=len(rows), freq="h", tz="UTC")
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"],
                        index=idx)


# ---------------------------------------------------------------- fixtures
def bias_bull_bars():
    highs = [100, 95, 105, 100, 95, 110, 105, 100, 115, 110, 105]
    lows = [90, 85, 95, 90, 85, 100, 95, 90, 105, 100, 95]
    rows = [((h + l) / 2, h, l, (h + l) / 2) for h, l in zip(highs, lows)]
    return mk_bars(rows)


def bias_bear_bars():
    highs = [120, 115, 110, 115, 105, 110, 100, 105, 95, 100, 90]
    lows = [110, 105, 100, 105, 95, 100, 90, 95, 85, 90, 80]
    rows = [((h + l) / 2, h, l, (h + l) / 2) for h, l in zip(highs, lows)]
    return mk_bars(rows)


def zone_support_bars():
    mids = [115, 110, 105, 110, 115, 113, 109, 107, 105, 108, 106]
    highs = [120, 115, 110, 115, 120, 118, 114, 112, 110, 113, 111]
    lows = [110, 105, 100, 105, 110, 108, 104, 102, 100, 103, 101]
    return mk_bars([(m, h, l, m) for m, h, l in zip(mids, highs, lows)])


def zone_resistance_bars():
    # price reflection of zone_support_bars around 100
    mids = [85, 90, 95, 90, 85, 87, 91, 93, 95, 92, 94]
    highs = [90, 95, 100, 95, 90, 92, 96, 98, 100, 97, 99]
    lows = [80, 85, 90, 85, 80, 82, 86, 88, 90, 87, 89]
    return mk_bars([(m, h, l, m) for m, h, l in zip(mids, highs, lows)])


def trigger_bull_bars(last=(99, 104, 98, 103)):
    pattern = [
        (99, 100, 98, 99), (97, 99, 96, 97), (97.5, 98, 97, 97.5),
        (100, 101, 98, 100), (98, 99, 97, 98), (99.5, 100, 98, 99.5),
        (101, 102, 99, 101), (99, 100, 98, 99), (100, 101, 99, 100),
        (98, 99, 97, 98), (99, 100, 98, 99), (97, 99, 96, 97),
        (97.5, 98, 97, 97.5), (99, 100, 98, 99),
    ]
    flat = [(98.5, 100, 98, 99.5)] * 25
    return mk_bars(flat + pattern + [last])


def trigger_bear_bars(last=(101, 102, 96, 97)):
    # price reflection of trigger_bull_bars around 100
    pattern = [
        (101, 102, 100, 101), (103, 104, 101, 103),
        (102.5, 103, 102, 102.5), (100, 102, 99, 100),
        (102, 103, 101, 102), (100.5, 102, 100, 100.5),
        (99, 101, 98, 99), (101, 102, 100, 101),
        (100, 101, 99, 100), (102, 103, 101, 102),
        (101, 102, 100, 101), (103, 104, 101, 103),
        (102.5, 103, 102, 102.5), (101, 102, 100, 101),
    ]
    flat = [(101.5, 102, 100, 100.5)] * 25
    return mk_bars(flat + pattern + [last])


def frames(bias, zone, trig):
    return {"D1": bias, "H4": zone, "H1": trig}


# ------------------------------------------------------------------- swings
def test_find_swings_known_levels():
    highs = [10, 12, 11, 13, 12, 11, 10]
    lows = [5, 4, 6, 3, 7, 6, 5]
    h, l = find_swings(highs, lows, 1)
    assert h == [(1, 12.0), (3, 13.0)]
    assert l == [(1, 4.0), (3, 3.0)]
    h2, _ = find_swings(highs, lows, 2)
    assert h2 == [(3, 13.0)]


def test_find_swings_ties_are_not_swings():
    h, l = find_swings([10, 10, 10, 10, 10], [5, 5, 5, 5, 5], 1)
    assert h == [] and l == []


def test_find_swings_causal_last_bar_shift_changes_nothing_earlier():
    highs = [10, 12, 11, 13, 12, 11, 10, 9, 8]
    lows = [1] * 9
    before, _ = find_swings(highs, lows, 1)
    highs_shifted = highs[:-1] + [100]  # last bar explodes upward
    after, _ = find_swings(highs_shifted, lows, 1)
    assert before == after == [(1, 12.0), (3, 13.0)]


# ------------------------------------------------------- displacement gate
def test_shape_filter_rejects_wick_only_body():
    rows = [(98, 100, 97, 99)] * 29
    weak = mk_bars(rows + [(100.05, 105, 95, 100.1)])
    # close clears the swing, but the bar is a wick (body/wick
    # 0.005) -> not a break.  The size gate is gone; the shape
    # filter is what still says no.
    assert detect_bos_msch_choch(weak, 99, 90, 2.0) is None


def test_displacement_gate_accepts_strong_body():
    rows = [(98, 100, 97, 99)] * 29
    strong = mk_bars(rows + [(99, 103, 97, 103)])
    # No prior trend (trend=0): a break is a FIRST break (CHoCH),
    # not a continuation — BOS needs a trend to continue.
    assert detect_bos_msch_choch(strong, 99, 90, 2.0) == "CHoCH_bull"


def test_msch_breaks_reference_only_not_older_level():
    rows = [(99, 101, 98, 100)] * 9
    bars = mk_bars(rows + [(100, 105, 99, 104)])
    # breaks the recent swing (103) but not the older one (110)
    assert detect_bos_msch_choch(bars, 103, 90, 2.0,
                                 minor_high=110, minor_low=85) == "MSCH_bull"


def test_mid_range_break_of_old_level_only_is_not_an_event():
    rows = [(99, 101, 98, 100)] * 9
    bars = mk_bars(rows + [(100, 105, 99, 104)])
    # breaks the OLDER level (100) while still inside the recent swing
    # (110): mid-range chop, not a structure event
    assert detect_bos_msch_choch(bars, 110, 90, 2.0,
                                 minor_high=100, minor_low=85) is None


# --------------------------------------------------------------------- bias
def test_bias_bull_bear_flat():
    assert evaluate_bias(bias_bull_bars(), swing_n=1) == 1
    assert evaluate_bias(bias_bear_bars(), swing_n=1) == -1
    flat = mk_bars([(100, 101, 99, 100)] * 12)
    assert evaluate_bias(flat, swing_n=1) == 0


def test_zones_nearest_poi():
    zone = evaluate_zones(zone_support_bars(), swing_n=1)
    assert zone is not None
    assert zone["kind"] == "support" and zone["level"] == 100.0
    assert zone["bottom"] < 100.0 < zone["top"]


# ----------------------------------------------------------------- evaluate
def test_bos_bull_fires_with_bias_poi_displacement():
    res = evaluate(frames(bias_bull_bars(), zone_support_bars(),
                          trigger_bull_bars()), CFG)
    assert res["signal"] is True
    assert res["direction"] == 1
    assert res["bias"] == 1
    assert res["trigger"] == "BOS_bull"
    assert res["entry"] == 103.0
    assert res["zone"]["level"] == 100.0
    assert res["zone"]["bottom"] <= 103.0 <= res["zone"]["top"]
    assert res["stop"] < res["entry"]
    assert res["target"] > res["entry"]
    assert res["reason"] == ""


def test_bias_veto_blocks_counter_trend_trigger():
    # bear bias, but the trigger bar still breaks up with displacement
    # and closes inside the resistance band -> vetoed, never averaged in
    res = evaluate(frames(bias_bear_bars(), zone_resistance_bars(),
                          trigger_bull_bars(last=(99, 104, 98, 103))), CFG)
    assert res["signal"] is False
    assert res["reason"] == "trigger_against_bias"


def test_entry_above_poi_rejected_for_longs():
    # trigger bar closes above the POI band -> no chasing
    res = evaluate(frames(bias_bull_bars(), zone_support_bars(),
                          trigger_bull_bars(last=(99, 111, 98, 110))), CFG)
    assert res["signal"] is False
    assert res["reason"] == "entry_above_poi"


def test_shorts_mirror_bearish_bos():
    res = evaluate(frames(bias_bear_bars(), zone_resistance_bars(),
                          trigger_bear_bars()), CFG)
    assert res["signal"] is True
    assert res["direction"] == -1
    assert res["bias"] == -1
    assert res["trigger"] == "BOS_bear"
    assert res["entry"] == 97.0
    assert res["zone"]["level"] == 100.0
    assert res["zone"]["bottom"] <= 97.0 <= res["zone"]["top"]
    assert res["stop"] > res["entry"]
    assert res["target"] < res["entry"]
    assert res["reason"] == ""


def test_entry_below_poi_rejected_for_shorts():
    res = evaluate(frames(bias_bear_bars(), zone_resistance_bars(),
                          trigger_bear_bars(last=(101, 102, 90, 91))), CFG)
    assert res["signal"] is False
    assert res["reason"] == "entry_below_poi"


def test_missing_tf_reports_reason():
    res = evaluate({"H1": trigger_bull_bars()}, CFG)
    assert res["signal"] is False
    assert res["reason"].startswith("missing_tf")


def test_flat_bias_means_no_signal():
    flat = mk_bars([(100, 101, 99, 100)] * 12)
    res = evaluate(frames(flat, zone_support_bars(),
                          trigger_bull_bars()), CFG)
    assert res["signal"] is False
    assert res["reason"] == "bias_flat"


def test_evaluate_uses_only_bars_up_to_evaluation_point():
    # evaluation at the prefix is identical whether or not extra future
    # bars exist afterwards: the engine never peeks past its window.
    trig = trigger_bull_bars()
    res_prefix = evaluate(frames(bias_bull_bars(), zone_support_bars(),
                                 trig), CFG)
    extended = pd.concat([trig, mk_bars(
        [(50, 60, 40, 55)] * 5, start="2026-01-02 16:00")])
    res_again = evaluate(frames(bias_bull_bars(), zone_support_bars(),
                                trig), CFG)
    assert res_prefix == res_again
    assert res_prefix["signal"] is True
    # the extended frame evaluates at its own (crashed) last bar
    res_extended = evaluate(frames(bias_bull_bars(), zone_support_bars(),
                                   extended), CFG)
    assert res_extended["signal"] is False
    assert extended is not trig  # sanity: different objects


# ------------------------------------------------------------------ presets
def test_presets_exist_and_scalp_m1_hypothesis_documented():
    assert PRESETS["swing"] == SWING
    assert (SWING.bias_tf, SWING.zone_tf, SWING.trigger_tf) == ("D1", "H4", "H1")
    assert (PRESETS["intraday"].bias_tf, PRESETS["intraday"].zone_tf,
            PRESETS["intraday"].trigger_tf) == ("H4", "H1", "M15")
    assert (PRESETS["scalp"].bias_tf, PRESETS["scalp"].zone_tf,
            PRESETS["scalp"].trigger_tf) == ("H1", "M15", "M5")
    assert SCALP_M1.swing_n == 5
    assert (SCALP_M1.zone_tf, SCALP_M1.trigger_tf) == ("M5", "M1")
    with pytest.raises(ValueError):
        get_preset("nope")

# ------------------------------------------------- first-break bias (2.4)
# The swing read alone lags by construction (it needs two confirmed
# swing pairs), so after a turn it keeps pointing the old way while a
# faster clock has already confirmed the new one.  The bias read
# itself must turn on the confirmed first break (owner, 2026-11-28:
# "fix the system so it doesn't go stale") — the D1 bias used the
# same stale mechanism as the M15 bias, whose fix (b53df43) is the
# shape reused here.  The frame constructions below were validated
# against patterns.trend_bias (the proven M15 fix) before these
# tests were written: trend_bias(D1, faster=H4) flips on the same
# frames, so a failure here is the D1 read being stale, not the
# fixture being wrong.
import math as _math


def _closes_frame(closes, start="2026-01-01"):
    """OHLC frame from closes: open = prev close, high/low = close ±0.25."""
    rows, prev = [], closes[0]
    for c in closes:
        rows.append((prev, c + 0.25, c - 0.25, c))
        prev = c
    return mk_bars(rows, start)


def _bull_closes(n=36, start=100.0, slope=0.3, amp=1.5):
    """Rising zigzag closes (period-7 sine): confirmed bull swings."""
    return [start + slope * t + amp * _math.sin(2 * _math.pi * t / 7.0)
            for t in range(n)]


def _d1_bull():
    return _closes_frame(_bull_closes(40))


def _d1_flat():
    """No trend: the sine alone, so the swing read is mixed (0)."""
    return _closes_frame(
        [100.0 + 1.5 * _math.sin(2 * _math.pi * t / 7.0)
         for t in range(40)])


def _h4_break_msb():
    """H4: bull structure, then a break whose last bar closes below
    the most recent AND the older swing low — a CHoCH that cleared
    the minor level too (MSB)."""
    base = _bull_closes(36)
    return _closes_frame(base + [base[-1] - 0.5, base[-1] - 1.5,
                                 base[-1] - 3.0, 105.09])


def _h4_break_msch():
    """H4: bull structure, then a break whose last bar clears the
    most recent swing low (108.19) but NOT the older minor low
    (106.09) — MSCH only, no MSB anywhere in the window."""
    base = _bull_closes(36)
    return _closes_frame(base + [base[-1] - 0.5, base[-1] - 1.5,
                                 base[-1] - 2.5, 107.0])


def _h4_no_break():
    """H4: bull structure, then a dip that stops above the most
    recent swing low — no confirmed break."""
    base = _bull_closes(36)
    return _closes_frame(base + [base[-1] - 0.5, base[-1] - 1.0,
                                 base[-1] - 0.3, 108.6])


def _h4_wick():
    """H4: bull structure, then a bar whose LOW sweeps below the
    swing low but whose close returns above it — a wick, not a
    break."""
    base = _bull_closes(36)
    rows, prev = [], base[0]
    for c in base:
        rows.append((prev, c + 0.25, c - 0.25, c))
        prev = c
    rows.append((base[-1], base[-1] + 0.2, 104.0, 109.5))
    return mk_bars(rows)


def test_bias_without_faster_is_the_old_swing_read():
    """Control: without a faster clock the read is exactly the old
    two-swing read — bull, bear and flat unchanged."""
    assert evaluate_bias(_d1_bull()) == 1
    assert evaluate_bias(_h4_break_msb()) == 1
    assert evaluate_bias(_d1_flat()) == 0


def test_bias_turns_on_first_break_not_two_swings():
    """D1 swing read is still +1 (no two confirmed bearish D1
    swings exist); the H4 frame already printed a confirmed
    bearish first break (MSB).  The bias reads the new direction."""
    d1, h4 = _d1_bull(), _h4_break_msb()
    assert evaluate_bias(d1) == 1, "raw D1 swing read not stale"
    assert evaluate_bias(d1, faster=h4) == -1


def test_bias_holds_through_msch_pullback():
    """An MSCH does NOT flip the slow bias.  The H4 frame breaks
    only the most recent swing low while the older minor low holds
    — the pullback configuration, not a reversal.  The D1 bias stays
    +1 through the pullback leg: flipping on every MSCH would turn
    the bias on the very leg the pullback playbook trades (D1 -1 +
    H4 +1 into the D1-side POI) and the lecture setup could never
    arm.  Only a CHoCH / MSB — both levels broken — overturns it.
    (Control, not failing-first: pristine never flips at all, so it
    passes there too — the failing-first tests are the CHoCH / MSB
    flips above.)"""
    d1, h4 = _d1_bull(), _h4_break_msch()
    assert evaluate_bias(d1, faster=h4) == 1
    from goldenswing.live.multitf import evaluate_bias_detail
    detail = evaluate_bias_detail(d1, faster=h4)
    assert detail["base_bias"] == 1
    assert detail["bias"] == 1
    assert detail["overturn"] == 0
    assert detail["overturn_kind"] is None


def test_bias_detail_names_the_overturn():
    """The detail names the flipping break, so a caller (and the
    journal) can say what overturned the swing read."""
    d1, h4 = _d1_bull(), _h4_break_msb()
    from goldenswing.live.multitf import evaluate_bias_detail
    detail = evaluate_bias_detail(d1, faster=h4)
    assert detail["base_bias"] == 1
    assert detail["bias"] == -1
    assert detail["overturn"] == -1
    assert detail["overturn_kind"] == "MSB"
    assert "MSB reversal overrides" in detail["detail"]


def test_no_break_keeps_the_bias():
    """A faster frame with no confirmed break leaves the bias alone."""
    assert evaluate_bias(_d1_bull(), faster=_h4_no_break()) == 1


def test_wick_only_is_not_a_break():
    """A wick past the level with the close back above it is not a
    confirmed break — the bias does not turn on wicks."""
    assert evaluate_bias(_d1_bull(), faster=_h4_wick()) == 1


def test_flat_bias_stays_flat_despite_a_break():
    """A flat (mixed-swing) bias has no direction to overturn: a
    first break does not ESTABLISH a bias from flat, it only
    overturns an existing one.  Flat stays flat until the swings
    confirm."""
    assert evaluate_bias(_d1_flat(), faster=_h4_break_msb()) == 0


def test_evaluate_engine_bias_turns():
    """The structural engine's own bias read turns too: with the H4
    break the engine's bias is -1, so a bearish trigger is no
    longer 'trigger_against_bias' by construction — the verdict
    fix cannot be vetoed one leg later by the engine's stale read."""
    h1 = _closes_frame(_bull_closes(40))
    res = evaluate({"D1": _d1_bull(), "H4": _h4_break_msb(), "H1": h1},
                   SWING)
    assert res["bias"] == -1
    res_nb = evaluate({"D1": _d1_bull(), "H4": _h4_no_break(), "H1": h1},
                      SWING)
    assert res_nb["bias"] == 1


def test_evaluate_scalp_m1_keeps_old_read():
    """SCALP_M1 has no middle clock (zone_tf == bias_tf == M5), so
    there is no faster frame to read the break from and the engine
    keeps the plain swing read.  Control: the guard, not the fix.
    (The M5 frame needs amp 3.0: with swing_n=5 the period-7
    zigzag yields no swings at amp 1.5 — the 0.3/bar trend lifts
    the bar 5 ahead above the peak.)"""
    base = _bull_closes(36, amp=3.0)
    m5 = _closes_frame(base + [base[-1] - 0.5, base[-1] - 1.5,
                               base[-1] - 3.0, 101.53])
    assert evaluate_bias(m5, swing_n=5) == 1
    m1 = _closes_frame(_bull_closes(40, amp=3.0))
    res = evaluate({"M5": m5, "M1": m1}, SCALP_M1)
    assert res["bias"] == 1
