"""Lane 28 — the reaction tie-break (judgment abstain bottleneck).

The 30-day replay (governing verdicts) abstains 489 times.  The
precise prefix census (gs-funnel-28-verify/recount/census.py) splits
them as: tie_conflict 235, fights 119, no_reaction 106,
too_little_min_reads 22, no_reads_at_all 7.  Of the 235 ties, 194
are exactly (follow_through, htf_bias) 1-1, and of those 38 are
the shape where the REACTION read agrees with the candidate and
only the HTF context dissents.  A context read is evidence, never
a hard block (owner ruling 2026-10-23: counter-bias is
penalty/evidence, never a hard block) — so the reaction breaks
that tie and the verdict takes.  Every other tie shape stays a
conflict.

Fixtures are real governing judgment records from the chunk-1
replay journal (gs-rebuild-verify/tmp/run10d_rebuild/
mt5_journal.jsonl), reads + structure fields copied verbatim;
the candidate direction comes from the scenario_id
(family:ts:direction:level) on the scenario_transition at the
same ts + playbook.  Failing-first: only the tie-break test
fails on the base — the rest pin behaviour the lane keeps.
"""
import unittest

from goldenswing.execution.judgment import (
    DecisionStructure,
    verdict_from_structure,
)


def _structure(reads, *, displacement="none", displacement_direction=0,
               acceptance="absent", follow_through="returned",
               follow_through_direction=0, retracement_frac=None,
               bias_d1=None, bias_h4=None, phase="range"):
    return DecisionStructure(
        displacement=displacement,
        displacement_direction=displacement_direction,
        acceptance=acceptance,
        follow_through=follow_through,
        follow_through_direction=follow_through_direction,
        retracement_frac=retracement_frac,
        bias_d1=bias_d1, bias_h4=bias_h4, phase=phase,
        reads=list(reads))


def _candidate(direction):
    # Geometry only needs a nonzero stop distance; the verdict
    # reads direction, not the levels.
    if direction == 1:
        return {"direction": 1, "entry": 4300.0, "stop": 4290.0}
    return {"direction": -1, "entry": 4300.0, "stop": 4310.0}


class TieBreakTests(unittest.TestCase):
    def test_reaction_for_and_context_against_takes(self):
        # inversion, 2026-09-11 02:00, cand LONG: the short leg
        # failed (retraced 0.966), so follow-through votes LONG;
        # htf_bias SHORT dissents.  Base: tie abstain.  Lane 28:
        # the reaction breaks the tie — take.
        st = _structure(
            [("follow_through", 1, "leg retraced 0.966"),
             ("htf_bias", -1, "D1+H4 against")],
            follow_through="failed", follow_through_direction=-1,
            retracement_frac=0.966, bias_d1=-1, bias_h4=None)
        v = verdict_from_structure(st, _candidate(1))
        self.assertEqual(v["decision"], "take")
        self.assertEqual(v["direction"], 1)
        self.assertIn("tie broken by the reaction read",
                      v["reason"])

    def test_reaction_against_and_context_for_stays_a_tie(self):
        # fvg_limit, 2026-09-11 02:00, cand SHORT: follow-through
        # votes LONG (failed short leg), htf_bias SHORT agrees
        # with the candidate.  The reaction answered against —
        # the tie stands, abstain on base and lane.
        st = _structure(
            [("follow_through", 1, "leg retraced 0.799"),
             ("htf_bias", -1, "D1+H4 against")],
            follow_through="failed", follow_through_direction=-1,
            retracement_frac=0.799, bias_d1=-1, bias_h4=None)
        v = verdict_from_structure(st, _candidate(-1))
        self.assertEqual(v["decision"], "abstain")
        self.assertIn("split evenly", v["reason"])

    def test_four_read_mixed_tie_stays_a_conflict(self):
        # qm_m5, 2026-09-11 00:30, cand SHORT: displacement +
        # htf_bias SHORT vs acceptance + follow-through LONG.
        # The against-set carries reaction reads, so the
        # tie-break does not fire — abstain on base and lane.
        st = _structure(
            [("displacement", -1, "weak 1.229 ATR"),
             ("acceptance", 1,
              "closes rejected back inside the level"),
             ("follow_through", 1, "leg retraced 1.006"),
             ("htf_bias", -1, "D1+H4 against")],
            displacement="weak", displacement_direction=-1,
            acceptance="rejected", follow_through="failed",
            follow_through_direction=-1, retracement_frac=1.006,
            bias_d1=-1, bias_h4=None)
        v = verdict_from_structure(st, _candidate(-1))
        self.assertEqual(v["decision"], "abstain")
        self.assertIn("split evenly", v["reason"])

    def test_min_two_reads_floor_is_kept(self):
        # qm_m5, 2026-09-16 08:15, cand LONG: a lone
        # follow-through read (leg held, retraced 0.0).  The
        # floor is a deliberate rebuild-survey decision
        # (§8.5 2(a)) and the journal proves its cost is
        # exactly the thin cases it was built to block — all
        # 22 blocked governing abstains are lone
        # sub-threshold follow-through votes.  Kept: abstain.
        st = _structure(
            [("follow_through", 1, "leg held (retraced 0.0)")],
            follow_through="held", follow_through_direction=1,
            retracement_frac=0.0, bias_d1=None, bias_h4=None,
            phase="trend")
        v = verdict_from_structure(st, _candidate(1))
        self.assertEqual(v["decision"], "abstain")
        self.assertIn("too little evidence", v["reason"])

    def test_two_read_take_is_unchanged(self):
        # fvg_limit, 2026-09-11 03:00, cand SHORT:
        # follow-through + htf_bias both SHORT — take on base
        # and lane (control).
        st = _structure(
            [("follow_through", -1, "leg held (retraced 0.0)"),
             ("htf_bias", -1, "D1+H4 against")],
            follow_through="held", follow_through_direction=-1,
            retracement_frac=0.0, bias_d1=-1, bias_h4=None)
        v = verdict_from_structure(st, _candidate(-1))
        self.assertEqual(v["decision"], "take")

    def test_lone_bias_fight_stays_an_abstain(self):
        # v_reversal, 2026-09-14 14:00, cand LONG: the only
        # read is htf_bias SHORT.  No evidence for the
        # candidate at all — the fights abstain stands on
        # base and lane (control).
        st = _structure(
            [("htf_bias", -1, "D1+H4 against")],
            bias_d1=-1, bias_h4=-1, phase="trend")
        v = verdict_from_structure(st, _candidate(1))
        self.assertEqual(v["decision"], "abstain")
        self.assertIn("fights the measured direction",
                      v["reason"])

    def test_lone_bias_for_candidate_stays_no_reaction(self):
        # sweep_reversal, 2026-09-11 08:00, cand LONG: the
        # only read is htf_bias LONG.  Context alone never
        # takes a trade — abstain on base and lane (control).
        st = _structure(
            [("htf_bias", 1, "D1+H4 with")],
            bias_d1=1, bias_h4=1, phase="trend")
        v = verdict_from_structure(st, _candidate(1))
        self.assertEqual(v["decision"], "abstain")
        self.assertIn("no reaction read confirms it",
                      v["reason"])


if __name__ == "__main__":
    unittest.main()
