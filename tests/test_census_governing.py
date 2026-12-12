"""Census votes in the GOVERNING verdict, not only the tap.

The census-weight ship (6688404) wired premium/discount + the
named-candle taxonomy into the judgment reads, but the snapshot
was attached only inside ``_emit_eval`` — after the seam had
already computed the governing verdict from census-less
evidence.  Census therefore voted only in passive tap verdicts;
the verdict an order actually rode on never saw it (round-3
reader-journal find).  Pinned here, through the real seam
(``_judgment_authority`` -> ``_judgment_evaluate``) with seam
evidence carrying NO census, exactly as every live route hands
it over:

- the Dec-11 21:15 card census nets -2 against the LONG and
  the governing verdict abstains, census reads on the record;
- census flips a governing verdict (fights-direction abstain
  -> take) and its absence leaves the abstain;
- for a reversal candidate census against is evidence on the
  record, never a vote, through the governing path;
- census for the candidate with no reaction read still cannot
  create a governing take;
- the journaled governing record names the census in the
  verdict (``census_record.in_verdict``) and carries the exact
  snapshot the verdict read.
"""
import copy
from datetime import datetime, timezone

from test_census_reads import _census, _census_2115
from test_judgment_core import (
    _candidate,
    _decision,
    _evidence,
    _frame,
    _runner,
)

_NOW = datetime(2026, 12, 11, 21, 15, tzinfo=timezone.utc)


def _split_bias_evidence():
    """Split D1/H4 bias: no htf_bias read, so the tally is the
    reaction reads + census alone."""
    return _evidence(
        observed={"entry": 3900.0, "stop": 3890.0,
                  "stop_dist": 10.0, "bias_d1": 1,
                  "bias_h4": -1, "session_bucket": "overlap"},
        inferred={"score_total": 55.0, "score_flipped": False,
                  "regime": "clean_trend", "posture": None,
                  "journey_state": None, "room_r": 2.0})


def _decision55():
    return _decision(floor_result={"floor": 55.0, "total": 55.0,
                                   "path": "INTRADAY_CONTINUATION"})


def _governing(tmp_path, *, frame, census, evidence=None,
               playbook="fvg_midline"):
    """One governing verdict through the seam.  ``census`` is
    what the runner's snapshot source returns; the seam
    evidence itself carries no census (the live shape)."""
    from goldenswing.live.hierarchy import TimeframeStack

    runner = _runner(tmp_path)
    runner._stack = TimeframeStack.from_frames({"H1": frame})
    runner._census_for_record = (
        lambda **kw: copy.deepcopy(census))
    bundle, refusal = runner._judgment_authority(
        candidate=_candidate(), decision=_decision55(),
        evidence=evidence or _split_bias_evidence(),
        intended_tf="H1", eval_now=_NOW, route="h1_trigger",
        playbook=playbook)
    return runner, bundle, refusal


def _reads(bundle):
    return [(r["name"], r["direction"])
            for r in bundle["judgment"]["structure"]["reads"]]


# Displacement LONG vs acceptance + follow-through SHORT (1-2):
# the candidate fights the measured direction without census.
_FIGHTS = [3900.0] * 17 + [3905.0, 3899.0, 3898.0]
# Displacement + acceptance + follow-through LONG (3-0).
_UP = [3900.0] * 17 + [3901.0, 3903.0, 3905.0]


def test_2115_census_nets_minus_two_in_governing_verdict(
        monkeypatch, tmp_path):
    """The 21:15 card through the governing path: premium
    shorts-only + gravestone_doji = two SHORT census reads
    against the LONG, net census -2, governing abstain, and
    the seam refuses the order attempt.  Strict mode runs
    both rungs: the Go rung must agree byte-for-byte."""
    from goldenswing.execution.judgment_go import go_available
    if go_available():
        monkeypatch.setenv("GS_JUDGMENT_STRICT", "1")
    runner, bundle, refusal = _governing(
        tmp_path, frame=_frame(_FIGHTS), census=_census_2115())
    judgment = bundle["judgment"]
    assert judgment["decision"] == "abstain"
    assert refusal is not None
    assert "judgment core abstained" in refusal
    census_reads = [r for r in _reads(bundle)
                    if r[0].startswith("census_")]
    assert census_reads == [("census_premium_discount", -1),
                            ("census_taxonomy", -1)]
    assert sum(d for _n, d in census_reads) == -2
    assert "premium (EQ 3718.5) — shorts only" in judgment["reason"]
    assert "gravestone_doji 3 bar(s) ago" in judgment["reason"]
    block = judgment["structure"]["census"]
    assert block["status"] == "recorded"
    assert block["voted"] == ["premium_discount", "taxonomy"]
    # The journaled governing record: census named in the
    # verdict, and the evaluation evidence carries the exact
    # snapshot the governing verdict read.
    runner._emit_eval(
        playbook="fvg_midline", evaluation_clock="h1_trigger",
        intended_tf="H1", actual_input_tf="H1",
        outcome="candidate_emitted",
        reason_code="judgment.abstain", reason=refusal,
        candidate=_candidate(), decision=_decision55(),
        evidence=_split_bias_evidence(), source="trigger_path",
        precomputed_judgment=bundle)
    records = runner.journal.records()
    judged = [r for r in records if r.get("type") == "judgment"]
    assert judged[-1]["verdict_kind"] == "governing"
    assert judged[-1]["census_record"] == {
        "snapshot_status": "recorded", "in_verdict": True}
    evals = [r for r in records if r.get("type") == "evaluation"]
    assert evals[-1]["evidence"]["census"] == _census_2115()


def test_census_flips_governing_verdict(tmp_path):
    """Same candidate, same bars: no census -> governing
    abstain (1-2, fights the measured direction); census FOR
    the candidate (+2) -> governing take (3-2), no refusal.
    Census is the difference, through the seam."""
    _r, plain, plain_refusal = _governing(
        tmp_path / "plain", frame=_frame(_FIGHTS), census=None)
    assert plain["judgment"]["decision"] == "abstain"
    assert plain_refusal is not None
    assert not [r for r in _reads(plain)
                if r[0].startswith("census_")]
    census_for = _census(
        tax=[{"name": "bullish_engulfing", "direction": 1,
              "bars_ago": 1}])
    _r, flipped, refusal = _governing(
        tmp_path / "flipped", frame=_frame(_FIGHTS),
        census=census_for)
    assert flipped["judgment"]["decision"] == "take"
    assert flipped["judgment"]["direction"] == 1
    assert refusal is None
    assert [r for r in _reads(flipped)
            if r[0].startswith("census_")] == [
        ("census_premium_discount", 1), ("census_taxonomy", 1)]


def test_census_against_is_evidence_not_vote_for_reversal(
        tmp_path):
    """Reversal LONG (sweep_reversal): reaction 3 LONG vs
    htf_bias SHORT + the 21:15 census -2.  A non-reversal
    candidate ties 3-3 and abstains; the reversal takes —
    context reads against it (census included) stay on the
    record as evidence, never votes."""
    evidence = _evidence(
        observed={"entry": 3900.0, "stop": 3890.0,
                  "stop_dist": 10.0, "bias_d1": -1,
                  "bias_h4": -1, "session_bucket": "overlap"},
        inferred={"score_total": 55.0, "score_flipped": False,
                  "regime": "clean_trend", "posture": None,
                  "journey_state": None, "room_r": 2.0})
    _r, plain, plain_refusal = _governing(
        tmp_path / "plain", frame=_frame(_UP),
        census=_census_2115(), evidence=copy.deepcopy(evidence),
        playbook="fvg_midline")
    assert plain["judgment"]["decision"] == "abstain"
    assert plain_refusal is not None
    _r, reversal, refusal = _governing(
        tmp_path / "reversal", frame=_frame(_UP),
        census=_census_2115(), evidence=copy.deepcopy(evidence),
        playbook="sweep_reversal")
    assert reversal["judgment"]["decision"] == "take"
    assert refusal is None
    # Evidence, not silence: both census reads ride the
    # governing record and its reason.
    assert [r for r in _reads(reversal)
            if r[0].startswith("census_")] == [
        ("census_premium_discount", -1), ("census_taxonomy", -1)]
    assert "census_premium_discount" in reversal["judgment"]["reason"]


def test_census_cannot_create_governing_take_without_reaction(
        tmp_path):
    """Flat bars (no reaction read) + census FOR the candidate
    + HTF with: the governing verdict still abstains — census
    never substitutes for the candle sequence answering."""
    census_for = _census(
        tax=[{"name": "bullish_engulfing", "direction": 1,
              "bars_ago": 1}])
    _r, bundle, refusal = _governing(
        tmp_path, frame=_frame([3900.0] * 20), census=census_for,
        evidence=_evidence())
    assert bundle["judgment"]["decision"] == "abstain"
    assert refusal is not None
    assert "no reaction" in bundle["judgment"]["reason"]
    assert [r for r in _reads(bundle)
            if r[0].startswith("census_")] == [
        ("census_premium_discount", 1), ("census_taxonomy", 1)]
