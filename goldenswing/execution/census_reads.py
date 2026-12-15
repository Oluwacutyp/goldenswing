"""Census evidence -> judgment reads, by measurement.

The wired census (live/census_evidence.py) records eight families
on every evaluation.  Which of them vote is decided by
measurement, not by how loud the family looks on the card.

History: premium/discount and the named-candle taxonomy earned
one read each in the census-weight measurement (6688404) —
levels (selector) shifts +0.318R / +0.390R, inversion
confirmation-sample shifts +0.114R / +0.372R.  The 2026-12-12
re-measure (~/workspace/gs-census-pdtax-verify/) reproduced the
drift the census-breaker lane flagged and attributed it: the
ATR unification (9a224e1, mean-TR -> Wilder) moved the
populations (levels 100 -> 99, inversions kept 777 -> 752) and
the every-3rd confirmation subsample churned (only 66 of 250
setups common between eras), swinging the sample shifts to
pd +0.019R / tax -0.185R.  Fact definitions did not drift
(zero fact differences on common setups; reverting the ATR
input in the harness reproduces the original record exactly).

The decisive check: the confirmation population measured WHOLE
(all floor-passing, limit-entered inversions, not the
cost-driven 250 subsample) reverses for BOTH families in BOTH
eras — current pd -0.057R (SE 0.096, n=752), tax -0.045R
(SE 0.100); legacy pd -0.090R, tax -0.012R (n=777).  The
original confirmation was subsample-phase luck (legacy tax
phases: +0.372 / -0.354 / -0.051R).  Under the pre-declared
rule (earn on levels, no sign reversal on confirmation) neither
family earns a read on the right measurement, so both are
recorded-only again, with the measured reason on the record.
The selector evidence is not nothing (current levels pd
+0.353R SE 0.278, tax +0.441R SE 0.282, n=99) — a future
re-measure on fresh data can re-earn either family; until then
no census family votes.

What did not earn weight stays recorded-only, with the reason:
- breaker blocks: the original measurement merged breaker into
  mitigation (co-occurrence 0.74 / 0.79) and the merged read
  failed confirmation — but it ran on an inverted breaker
  definition in live/patterns.py (close beyond the band in the
  OB's own direction), so that verdict was void.  Definition
  corrected 2026-12-12 (62c4fdf) and RE-MEASURED the same day on
  both populations, breaker and mitigation separately
  (gs-census-breaker-verify): breaker-for levels shift -0.03R
  (n 67/32, wrong direction), breaker-against -0.04R (n 60/39,
  right direction but below the 0.10R bar); inversions
  breaker-against -0.21R (n 135/115, same sign — confirmation
  cannot rescue a fact the selector population did not earn).
  Co-occurrence under the corrected definition no longer merges
  them (breaker-against x mitigation-against 0.80 / 0.64 on
  levels, not > 0.7 both ways).  Zone-hold measurement
  (gs-ob-breaker-verify) still shows breaker holds beating OB
  holds at M15/H1/H4 — that is a different question from a
  census vote, and the vote is not earned.
- mitigation blocks: re-measured 2026-12-12 separately —
  mitigation-against earns on levels (-0.35R, n 75/24) but
  REVERSES on inversions (+0.11R, n 182/68); mitigation-for
  moves the wrong way on levels (-0.23R).  Failed confirmation,
  recorded-only.
Pure: same snapshot in, same (empty) reads out.  The Go rung
ports this function byte-for-byte
(goldenswing/execution/judgment_go/).
"""
from __future__ import annotations

from types import MappingProxyType

#: Census read names that vote in the judgment.  Empty since the
#: 2026-12-12 re-measure: no family currently earns a read.  The
#: constant stays as the single source of truth for both rungs
#: (judgment.py's context-read set reads it).
CENSUS_READ_NAMES: tuple = ()

#: Families that earned no weight, with the measured reason.
#: The keys are the census family names (evidence_map.py); the
#: reasons are the one-line verdicts of the measurement, not
#: guesses.  Key order is load-bearing: the Go rung reproduces
#: this dict's order byte-for-byte.
RECORDED_ONLY_REASONS = MappingProxyType({
    "chart_patterns": (
        "no weight earned — active patterns do not move expectancy "
        "(levels: active-for shift -0.34R, wrong direction)"),
    "premium_discount": (
        "no weight earned — failed confirmation on the full "
        "inversion population (levels +0.35R n=99, inversions "
        "-0.06R n=752, reversed; re-measured 2026-12-12)"),
    "named_candlestick_taxonomy": (
        "no weight earned — failed confirmation on the full "
        "inversion population (levels +0.44R n=99, inversions "
        "-0.05R n=752, reversed; re-measured 2026-12-12)"),
    "breaker_blocks": (
        "no weight earned — re-measured 2026-12-12 with the "
        "corrected definition (polarity was inverted): levels "
        "for -0.03R (wrong direction), against -0.04R (below "
        "the 0.10R bar); inversions against -0.21R"),
    "mitigation_blocks": (
        "no weight earned — failed confirmation (levels "
        "against -0.35R, inversions +0.11R, reversed; "
        "re-measured 2026-12-12)"),
    "relative_strength": (
        "not measurable — no DXY peer in the replay population"),
    "internal_external_structure": (
        "downside-filter evidence only — counter-internal "
        "pullback trap -0.104R both halves negative, fractal "
        "align 0/+4 chasing (breadth lane 2026-12-12); rides "
        "candidate context, never a vote"),
    "engulfing": (
        "no weight earned — too rare (levels: for n=3) and the "
        "against read moved the wrong way (+0.24R)"),
})

#: Sections a recorded snapshot must actually carry
#: (live/census_evidence.census_snapshot).  A bare
#: {"status": "recorded"} is a forged census: it claimed the
#: families were read when none were.
_CENSUS_SECTIONS = ("chart_patterns", "premium_discount",
                    "breaker_blocks", "mitigation_blocks",
                    "relative_strength", "candles")


def census_reads(census: dict | None, direction: int) -> tuple[list, dict]:
    """Net one census snapshot into judgment reads.

    Returns (reads, contribution).  No census family currently
    earns a read (see the module docstring), so reads is always
    empty and the contribution block names every family
    recorded-only with its measured reason.  ``direction`` is
    accepted for signature stability with the judgment call
    site.
    """
    if not isinstance(census, dict) or not census:
        return [], {
            "status": "absent",
            "voted": [],
            "recorded_only": dict(RECORDED_ONLY_REASONS),
        }
    if dict.get(census, "status") != "recorded":
        return [], {
            "status": "not_recorded",
            "reason": (dict.get(census, "reason")
                       if isinstance(dict.get(census, "reason"),
                                     str)
                       and dict.get(census, "reason")
                       else "census unavailable"),
            "voted": [],
            "recorded_only": dict(RECORDED_ONLY_REASONS),
        }
    sections = [dict.get(census, key)
                for key in _CENSUS_SECTIONS]
    if any(not isinstance(sec, dict)
           or dict.get(sec, "status")
           not in ("recorded", "unavailable")
           for sec in sections):
        return [], {
            "status": "not_recorded",
            "reason": "census snapshot incomplete — family "
                      "sections missing or unreadable",
            "voted": [],
            "recorded_only": dict(RECORDED_ONLY_REASONS),
        }
    return [], {
        "status": "recorded",
        "voted": [],
        "recorded_only": dict(RECORDED_ONLY_REASONS),
    }
