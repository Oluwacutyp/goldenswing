"""Census evidence -> judgment, by measurement.

Premium/discount and the named-candle taxonomy earned one read
each in 6688404, but the 2026-12-12 re-measure
(gs-census-pdtax-verify) showed the confirmation was
subsample-phase luck: on the FULL inversion population both
families reverse (pd -0.06R, tax -0.05R, n=752) against their
levels shifts (+0.35R/+0.44R, n=99).  Both are recorded-only
again; no census family votes.  Pinned here:

- the Dec-11 21:15 card's census casts NO read, and the
  contribution block names every family recorded-only with its
  measured reason;
- the judgment verdict is identical with and without census
  (census cannot tip a fights-direction abstain into a take);
- absent / not-recorded census still casts no read, with the
  reason on the block.
"""
import json

from test_judgment_core import (
    _TREND_CTX,
    _candidate,
    _decision,
    _evidence,
    _frame,
)

from goldenswing.execution.census_reads import (
    CENSUS_READ_NAMES,
    census_reads,
)
from goldenswing.execution.judgment import (
    evaluate_judgment,
    measure_decision_structure,
)


# ------------------------------------------------------------ fixtures
def _census_2115():
    """The owner's Dec-11 21:15 UTC levels_h4_sup_buy card census,
    verbatim from his paste: inv H&S LONG active (neckline
    3733.88) vs premium "shorts only" (EQ 3718.5) vs two H&S
    SHORT broken (necklines 3769.70 / 3707.33)."""
    return {
        "status": "recorded",
        "frame": "M15",
        "bar_ts": "2026-12-11 21:15:00+00:00",
        "chart_patterns": {
            "status": "recorded",
            "active": [
                {"kind": "head_shoulders", "direction": -1,
                 "status": "broken", "neckline": 3769.70,
                 "extreme": 3775.0, "target": 3736.30},
                {"kind": "double_bottom", "direction": 1,
                 "status": "broken", "neckline": 3658.57,
                 "extreme": 3640.0, "target": 3675.87},
                {"kind": "head_shoulders", "direction": -1,
                 "status": "broken", "neckline": 3707.33,
                 "extreme": 3715.0, "target": 3674.51},
                {"kind": "inv_head_shoulders", "direction": 1,
                 "status": "active", "neckline": 3733.88,
                 "extreme": 3700.0, "target": 3784.44},
            ],
            "event": None},
        "premium_discount": {
            "status": "recorded", "zone": "premium",
            "eq": 3718.5, "range_high": 3740.0, "range_low": 3697.0,
            "ote_low": 3674.46, "ote_high": 3682.43,
            "allowed_direction": -1,
            "detail": "EQ 3718.5, price 3726.1 in premium "
                      "(shorts only)"},
        "breaker_blocks": {
            "status": "recorded", "count": 4,
            "freshest": [{"kind": "breaker", "direction": -1,
                          "top": 3700.62, "bottom": 3692.05,
                          "bar_ts": "2026-12-03 19:00:00+00:00"}]},
        "mitigation_blocks": {
            "status": "recorded", "count": 2,
            "freshest": [{"kind": "bullish_ob", "direction": 1,
                          "top": 3716.69, "bottom": 3709.77,
                          "bar_ts": "2026-12-03 19:45:00+00:00"}]},
        "relative_strength": {
            "status": "unavailable",
            "reason": "no peer series usable at the last H1 bar"},
        "candles": {
            "status": "recorded",
            "engulfing": {"direction": 0},
            "taxonomy": [
                {"name": "evening_star", "direction": -1,
                 "bars_ago": 9},
                {"name": "dragonfly_doji", "direction": 1,
                 "bars_ago": 8},
                {"name": "piercing_line", "direction": 1,
                 "bars_ago": 6},
                {"name": "gravestone_doji", "direction": -1,
                 "bars_ago": 3},
                {"name": "doji", "direction": 0, "bars_ago": 0},
            ]},
    }


def _census(*, zone="discount", eq=4137.0, allowed=1, tax=None,
            patterns=(), engulfing=0):
    return {
        "status": "recorded",
        "frame": "M15",
        "bar_ts": "2026-12-11 21:15:00+00:00",
        "chart_patterns": {"status": "recorded",
                           "active": list(patterns), "event": None},
        "premium_discount": {
            "status": "recorded", "zone": zone, "eq": eq,
            "range_high": 4170.0, "range_low": 4103.0,
            "ote_low": 4151.0, "ote_high": 4155.0,
            "allowed_direction": allowed,
            "detail": f"EQ {eq}, price in {zone}"},
        "breaker_blocks": {"status": "recorded", "count": 0,
                           "freshest": []},
        "mitigation_blocks": {"status": "recorded", "count": 0,
                              "freshest": []},
        "relative_strength": {"status": "unavailable",
                              "reason": "no peer"},
        "candles": {
            "status": "recorded",
            "engulfing": {"direction": engulfing},
            "taxonomy": list(tax or [])},
    }


# ------------------------------------------------------------ netting
def test_2115_card_casts_no_read():
    """The owner's card: inv H&S long + premium short + two
    broken H&S shorts + gravestone_doji.  Since the 2026-12-12
    demotion NONE of it votes — every family is recorded-only
    with its measured reason."""
    reads, block = census_reads(_census_2115(), 1)
    assert reads == []
    assert block["status"] == "recorded"
    assert block["voted"] == []
    for fam in ("chart_patterns", "premium_discount",
                "named_candlestick_taxonomy", "breaker_blocks",
                "mitigation_blocks", "relative_strength",
                "engulfing"):
        assert fam in block["recorded_only"], fam
    assert "failed confirmation" in \
        block["recorded_only"]["premium_discount"]
    assert "failed confirmation" in \
        block["recorded_only"]["named_candlestick_taxonomy"]
    json.dumps(block)  # plain data for the record


def test_premium_discount_never_votes():
    """Discount or premium, premium/discount casts no read
    since the demotion."""
    for zone, allowed in (("discount", 1), ("premium", -1)):
        reads, block = census_reads(
            _census(zone=zone, allowed=allowed), 1)
        assert reads == []
        assert block["voted"] == []


def test_taxonomy_never_votes():
    """A directional named pattern casts no read since the
    demotion, however recent."""
    tax = [{"name": "piercing_line", "direction": 1, "bars_ago": 6},
           {"name": "gravestone_doji", "direction": -1, "bars_ago": 3},
           {"name": "doji", "direction": 0, "bars_ago": 0}]
    reads, block = census_reads(_census(tax=tax, allowed=1), 1)
    assert reads == []
    assert "named_candlestick_taxonomy" in block["recorded_only"]


def test_absent_and_not_recorded_census_casts_no_read():
    reads, block = census_reads(None, 1)
    assert reads == []
    assert block["status"] == "absent"
    reads, block = census_reads(
        {"status": "not_recorded", "reason": "warmup"}, 1)
    assert reads == []
    assert block["status"] == "not_recorded"
    assert block["reason"] == "warmup"


def test_broken_and_active_patterns_never_vote():
    """Chart patterns earned no weight on either population —
    active or broken, for or against, they cast no read."""
    patterns = [
        {"kind": "inv_head_shoulders", "direction": 1,
         "status": "active"},
        {"kind": "head_shoulders", "direction": -1,
         "status": "active"},
        {"kind": "double_bottom", "direction": 1,
         "status": "broken"},
        {"kind": "double_top", "direction": -1, "status": "broken"},
    ]
    reads, block = census_reads(
        _census(patterns=patterns, allowed=1, tax=[]), 1)
    assert reads == []
    assert "chart_patterns" in block["recorded_only"]


def test_breaker_and_mitigation_never_vote_corrected_definition():
    """Re-measured 2026-12-12 with the corrected breaker
    definition (62c4fdf; the original merged verdict ran on an
    inverted polarity and is void): breaker-for levels -0.03R
    (wrong direction), breaker-against -0.04R (below the 0.10R
    bar), mitigation-against -0.35R on levels but +0.11R on
    inversions (reversed).  Neither family earns a read; the
    recorded-only reasons carry the corrected numbers, never
    the void "merged / not yet re-measured" verdict."""
    reads, block = census_reads(_census_2115(), 1)
    names = [r[0] for r in reads]
    assert not any("breaker" in n or "mitigation" in n
                   for n in names)
    brk = block["recorded_only"]["breaker_blocks"]
    mit = block["recorded_only"]["mitigation_blocks"]
    assert "re-measured 2026-12-12" in brk
    assert "-0.03R" in brk and "-0.04R" in brk
    assert "not yet" not in brk
    assert "-0.35R" in mit and "+0.11R" in mit
    assert "merged" not in brk and "merged" not in mit


def test_no_census_read_names_vote():
    """CENSUS_READ_NAMES is empty since the demotion — the
    constant stays the single source of truth for both rungs."""
    assert CENSUS_READ_NAMES == ()


# ------------------------------------------------------------ judgment
def test_judgment_records_census_without_votes():
    """The census block rides the structure recorded-only; no
    census read joins the verdict's reads or its reason."""
    ev = _evidence()
    ev["census"] = _census(
        tax=[{"name": "bullish_engulfing", "direction": 1,
              "bars_ago": 1}])
    frame = _frame([3900.0] * 17 + [3901.0, 3903.0, 3905.0])
    structure = measure_decision_structure(
        candidate=_candidate(), evidence=ev, context=_TREND_CTX,
        frames={"H1": frame}, entry_tf="H1", decision=_decision())
    names = [r[0] for r in structure.reads]
    assert not [n for n in names if n.startswith("census_")]
    assert structure.census["status"] == "recorded"
    assert structure.census["voted"] == []
    out = evaluate_judgment(
        candidate=_candidate(), decision=_decision(), evidence=ev,
        context=_TREND_CTX, frames={"H1": frame}, entry_tf="H1")
    assert out["decision"] == "take"
    assert "census_premium_discount" not in out["reason"]
    assert "census_taxonomy" not in out["reason"]
    assert out["structure"]["census"]["status"] == "recorded"


def test_census_cannot_tip_a_fights_direction_abstain():
    """Displacement LONG vs acceptance + follow-through SHORT
    (1-2): the candidate fights the measured direction and
    abstains.  Census FOR the candidate changes nothing since
    the demotion — recorded evidence, never a vote."""
    frame = _frame([3900.0] * 17 + [3905.0, 3899.0, 3898.0])
    ev = _evidence(
        observed={"entry": 3900.0, "stop": 3890.0,
                  "stop_dist": 10.0, "bias_d1": 1,
                  "bias_h4": -1, "session_bucket": "overlap"},
        inferred={"score_total": 55.0, "score_flipped": False,
                  "regime": "clean_trend", "posture": None,
                  "journey_state": None, "room_r": 2.0})
    dec = _decision(floor_result={"floor": 55.0, "total": 55.0,
                                  "path": "INTRADAY_CONTINUATION"})
    plain = evaluate_judgment(
        candidate=_candidate(), decision=dec, evidence=ev,
        context=_TREND_CTX, frames={"H1": frame}, entry_tf="H1")
    assert plain["decision"] == "abstain"
    assert "fights the measured direction" in plain["reason"]
    ev["census"] = _census(
        tax=[{"name": "bullish_engulfing", "direction": 1,
              "bars_ago": 1}])
    with_census = evaluate_judgment(
        candidate=_candidate(), decision=dec, evidence=ev,
        context=_TREND_CTX, frames={"H1": frame}, entry_tf="H1")
    assert with_census["decision"] == "abstain"
    assert "fights the measured direction" in with_census["reason"]
