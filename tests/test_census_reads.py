"""Census evidence -> judgment, by measurement (owner order, P1).

The live card said "recorded, no decision weight" on every census
fact because nothing consumed it.  The measurement
(measure_census.py + measure_inversion_corrected.py, record §1-2)
earns two families a read — premium/discount and the named-candle
taxonomy — and drops the rest.  Pinned here:

- netting: the Dec-11 21:15 card's census nets to TWO SHORT reads
  (premium "shorts only" + gravestone_doji 3 bars ago) against a
  LONG candidate — the active inv H&S long does NOT vote (active
  patterns do not move expectancy), and neither do the two broken
  H&S shorts;
- complements are one read: premium/discount and the taxonomy are
  each one binary variable, never two votes;
- the judgment consumes the reads (they can tip a fights-direction
  abstain into a take, and they count in confidence), but they
  cannot create a take without a reaction read, and for a reversal
  candidate a census read against stays on the record as evidence
  but does not vote.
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
    DecisionStructure,
    evaluate_judgment,
    measure_decision_structure,
    verdict_from_structure,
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


def _structure(reads, **kw):
    base = {"displacement": "none", "displacement_direction": 0,
            "acceptance": "absent", "follow_through": "returned",
            "follow_through_direction": 0, "retracement_frac": None,
            "bias_d1": None, "bias_h4": None, "phase": "range"}
    base.update(kw)
    return DecisionStructure(reads=list(reads), **base)


# ------------------------------------------------------------ netting
def test_2115_card_nets_two_short_reads():
    """The owner's card: inv H&S long + premium short + two
    broken H&S shorts.  The design nets it to TWO SHORT reads
    (premium/discount + taxonomy) against the LONG candidate —
    the loudest fact (active inv H&S) does not vote."""
    reads, block = census_reads(_census_2115(), 1)
    assert [(r[0], r[1]) for r in reads] == [
        ("census_premium_discount", -1),
        ("census_taxonomy", -1)]
    assert "premium (EQ 3718.5) — shorts only" in reads[0][2]
    assert "gravestone_doji 3 bar(s) ago" in reads[1][2]
    assert block["status"] == "recorded"
    assert block["voted"] == ["premium_discount", "taxonomy"]
    assert "chart_patterns" in block["recorded_only"]
    assert "breaker_blocks" in block["recorded_only"]
    assert "mitigation_blocks" in block["recorded_only"]
    assert "relative_strength" in block["recorded_only"]
    assert "engulfing" in block["recorded_only"]
    json.dumps(block)  # plain data for the record


def test_complements_are_one_read():
    """Premium/discount is one binary variable: a discount
    census gives exactly one LONG read, a premium census
    exactly one SHORT read — never two votes from one family."""
    reads, _ = census_reads(_census(zone="discount", allowed=1), 1)
    assert [(r[0], r[1]) for r in reads] == [
        ("census_premium_discount", 1)]
    reads, _ = census_reads(_census(zone="premium", allowed=-1), 1)
    assert [(r[0], r[1]) for r in reads] == [
        ("census_premium_discount", -1)]


def test_taxonomy_most_recent_nonzero_wins():
    """The taxonomy read is the MOST RECENT non-zero-direction
    named pattern — the doji completing on the last bar (direction
    0) does not mask the gravestone 3 bars ago."""
    tax = [{"name": "piercing_line", "direction": 1, "bars_ago": 6},
           {"name": "gravestone_doji", "direction": -1, "bars_ago": 3},
           {"name": "doji", "direction": 0, "bars_ago": 0}]
    reads, _ = census_reads(_census(tax=tax, allowed=1), 1)
    assert ("census_taxonomy", -1) in [(r[0], r[1]) for r in reads]
    assert "gravestone_doji 3 bar(s) ago" in next(
        r[2] for r in reads if r[0] == "census_taxonomy")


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
    assert [r[0] for r in reads] == ["census_premium_discount"]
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


def test_census_read_names_are_context_reads():
    """The two census reads are context reads (reversal rule) —
    the constant is the single source of truth for both rungs."""
    assert set(CENSUS_READ_NAMES) == {
        "census_premium_discount", "census_taxonomy"}


# ------------------------------------------------------------ judgment
def test_judgment_consumes_census_reads():
    """The census reads ride the structure, join the verdict's
    reads, and show in the reason — the card no longer says
    'no decision weight' on the families that earned it."""
    ev = _evidence()
    ev["census"] = _census(
        tax=[{"name": "bullish_engulfing", "direction": 1,
              "bars_ago": 1}])
    frame = _frame([3900.0] * 17 + [3901.0, 3903.0, 3905.0])
    structure = measure_decision_structure(
        candidate=_candidate(), evidence=ev, context=_TREND_CTX,
        frames={"H1": frame}, entry_tf="H1", decision=_decision())
    names = [r[0] for r in structure.reads]
    assert "census_premium_discount" in names
    assert "census_taxonomy" in names
    assert structure.census["status"] == "recorded"
    assert structure.census["voted"] == [
        "premium_discount", "taxonomy"]
    out = evaluate_judgment(
        candidate=_candidate(), decision=_decision(), evidence=ev,
        context=_TREND_CTX, frames={"H1": frame}, entry_tf="H1")
    assert out["decision"] == "take"
    assert "census_premium_discount" in out["reason"]
    assert "census_taxonomy" in out["reason"]
    assert out["structure"]["census"]["status"] == "recorded"


def test_census_tips_a_fights_direction_abstain_into_a_take():
    """Without census the reads are displacement LONG vs
    acceptance + follow-through SHORT (1-2) — the candidate
    fights the measured direction.  Two census reads FOR the
    candidate make it 3-2 and the verdict takes (the reaction
    still gates: displacement answered)."""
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
    assert with_census["decision"] == "take"
    assert with_census["direction"] == 1


def test_census_cannot_create_a_take_without_a_reaction():
    """Census FOR the candidate, no reaction read at all — the
    verdict abstains: census is evidence, never a substitute
    for the candle sequence answering at the level."""
    st = _structure(
        [("census_premium_discount", 1, "discount (EQ 1.0) — longs only"),
         ("census_taxonomy", 1, "bullish_engulfing 1 bar(s) ago")],
        displacement="absent", acceptance="absent",
        follow_through="absent")
    out = verdict_from_structure(st, _candidate(direction=1))
    assert out["decision"] == "abstain"
    assert "no reaction" in out["reason"]


def test_census_against_does_not_vote_for_a_reversal():
    """Reversal LONG: the census reads against it stay on the
    record as evidence but do not vote — the reversal's premise
    IS disagreement with recent structure."""
    st = _structure(
        [("displacement", 1, "strong 1.5 ATR"),
         ("census_premium_discount", -1,
          "premium (EQ 1.0) — shorts only"),
         ("census_taxonomy", -1, "gravestone_doji 3 bar(s) ago")],
        displacement="strong", displacement_direction=1,
        acceptance="accepted", acceptance_direction=1,
        acceptance_closes=2, follow_through="held",
        follow_through_direction=1, retracement_frac=0.2)
    cand = _candidate(direction=1, reversal=True)
    out = verdict_from_structure(st, cand)
    assert out["decision"] == "take"
    assert out["direction"] == 1
    assert "census_premium_discount" in out["reason"]
    # The same reads on a NON-reversal candidate fight it.
    plain = verdict_from_structure(st, _candidate(direction=1))
    assert plain["decision"] == "abstain"
    assert "fights the measured direction" in plain["reason"]


def test_census_counts_in_confidence():
    """Confidence is the share of measured reads behind the
    supported scenario — census reads count in it like any
    measured read."""
    st = _structure(
        [("displacement", 1, "strong 1.5 ATR"),
         ("acceptance", 1, "2/2 closes beyond the level"),
         ("census_premium_discount", 1,
          "discount (EQ 1.0) — longs only"),
         ("census_taxonomy", 1, "bullish_engulfing 1 bar(s) ago")],
        displacement="strong", displacement_direction=1,
        acceptance="accepted", acceptance_direction=1,
        acceptance_closes=2, follow_through="held",
        follow_through_direction=1, retracement_frac=0.2)
    out = verdict_from_structure(st, _candidate(direction=1))
    assert out["decision"] == "take"
    assert out["confidence"] == 0.75  # 4/4 reads, capped at 0.75
