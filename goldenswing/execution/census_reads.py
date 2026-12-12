"""Census evidence -> judgment reads, by measurement.

The wired census (live/census_evidence.py) records seven families
on every evaluation, but until now none of them voted — the record
said "no decision weight" on every line.  The measurement
(~/workspace/gs-census-weight-verify/, prove/measure_census.py +
measure_inversion_corrected.py) decides which families earn a
read, on two real populations:

- Levels (selector): 100 bullish M15 QM setups, headline cell
  (first-touch, stop head - 0.25x ATR, neckline target, hold 16),
  net of the corrected $0.24/trade spread, fresh export through
  Dec-11 20:45 UTC.  R std 1.4.
- Inversions (confirmation): 777 floor-passing, limit-entered
  inversion setups from the same export, corrected limit-entry
  simulation (a trade only exists if price comes back to the
  entry inside the hold; phantom entries excluded).

Pre-declared rule (LANE_RECORD.md section 1): a fact earns weight
only if |E[R | present] - E[R | absent]| >= 0.10R with n_present
>= 20 and n_absent >= 20, the shift in the fact's own direction,
and no sign reversal on the confirmation sample.  Correlated facts
(co-occurrence > 0.7 both ways) collapse to the larger |shift|.

What earned weight (two families — each is ONE binary read, the
two sides of the family being the same variable, not two votes):
- premium/discount: levels shift +0.318R (n 46/54), inversions
  +0.114R (n 130/120).  One read, direction = allowed_direction.
- named-candle taxonomy: levels shift +0.390R (n 39/61),
  inversions +0.372R (n 84/166).  One read, direction = the most
  recent non-zero-direction named pattern in the 10-bar window.

What did not (stays recorded-only, with the reason):
- chart patterns: active patterns FOR the trade HURT on levels
  (shift -0.34R, n=32, wrong direction); broken-against earned
  on levels (-0.17R) but REVERSED on confirmation (+0.25R).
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
- engulfing: too rare (for n=3) and the against read moved the
  wrong way (+0.24R).
- premium/discount OTE: n=1 — unmeasurable.
- relative strength: not measurable — no DXY peer in replay.

The reads join the judgment's `reads` like the reader's
aggregates do: evidence, never a veto, never an override.  The
verdict mechanics are unchanged — a census read can supply the
second read or tip a tie, but it cannot substitute for the
reaction gate and cannot rescue a floor-refused candidate.
Census reads are CONTEXT reads (see _CONTEXT_READ_NAMES in
judgment.py): for a reversal candidate, a census read against
the candidate stays on the record as evidence but does not vote.

Pure: same snapshot in, same reads out.  The Go rung ports this
function byte-for-byte (goldenswing/execution/judgment_go/).
"""
from __future__ import annotations

CENSUS_READ_PREMIUM_DISCOUNT = "census_premium_discount"
CENSUS_READ_TAXONOMY = "census_taxonomy"
#: The census read names — context reads for the reversal rule.
CENSUS_READ_NAMES = (CENSUS_READ_PREMIUM_DISCOUNT, CENSUS_READ_TAXONOMY)

#: Families that earned no weight, with the measured reason.
#: The keys are the census snapshot's section names; the reasons
#: are the one-line verdicts of the measurement, not guesses.
RECORDED_ONLY_REASONS = {
    "chart_patterns": (
        "no weight earned — active patterns do not move expectancy "
        "(levels: active-for shift -0.34R, wrong direction)"),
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
    "engulfing": (
        "no weight earned — too rare (levels: for n=3) and the "
        "against read moved the wrong way (+0.24R)"),
}


def _tax_direction(census: dict) -> tuple[int | None, str | None, int | None]:
    """The most recent non-zero-direction named pattern in the
    10-bar taxonomy window: (direction, name, bars_ago), or
    (None, None, None) when no named pattern has a direction."""
    candles = census.get("candles") or {}
    tax = candles.get("taxonomy") or []
    best = None
    for p in tax:
        if not isinstance(p, dict):
            continue
        d = p.get("direction")
        if d not in (1, -1):
            continue
        ago = p.get("bars_ago")
        if not isinstance(ago, int):
            continue
        if best is None or ago < best[2]:
            best = (int(d), str(p.get("name") or "pattern"), int(ago))
    if best is None:
        return None, None, None
    return best


def census_reads(census: dict | None, direction: int) -> tuple[list, dict]:
    """Net one census snapshot into judgment reads.

    Returns (reads, contribution): reads is a list of
    (name, direction, note) in the order they join the verdict's
    reads (premium/discount first, taxonomy second); contribution
    is the JSON-safe block that rides the structure, naming which
    families voted and which stayed recorded-only and why.
    ``direction`` is the candidate's direction (only used to
    label the reads' relation to the candidate in the note — the
    reads vote their own direction, never the candidate's).
    """
    if not isinstance(census, dict) or not census:
        return [], {
            "status": "absent",
            "voted": [],
            "recorded_only": dict(RECORDED_ONLY_REASONS),
        }
    if census.get("status") != "recorded":
        return [], {
            "status": "not_recorded",
            "reason": str(census.get("reason") or "census unavailable"),
            "voted": [],
            "recorded_only": dict(RECORDED_ONLY_REASONS),
        }
    reads = []
    voted = []
    # Premium/discount: one read, direction = allowed_direction
    # (discount = longs only, premium = shorts only).  The two
    # sides are one binary variable — never two votes.
    pd_read = census.get("premium_discount") or {}
    allowed = pd_read.get("allowed_direction")
    if allowed in (1, -1):
        zone = str(pd_read.get("zone") or "?")
        eq = pd_read.get("eq")
        eq_txt = f"{float(eq):.1f}" if isinstance(eq, (int, float)) else "?"
        side = "longs" if allowed == 1 else "shorts"
        reads.append((CENSUS_READ_PREMIUM_DISCOUNT, int(allowed),
                      f"{zone} (EQ {eq_txt}) — {side} only"))
        voted.append("premium_discount")
    # Named-candle taxonomy: one read, direction = the most
    # recent non-zero-direction named pattern in the window.
    tax_d, tax_name, tax_ago = _tax_direction(census)
    if tax_d is not None:
        reads.append((CENSUS_READ_TAXONOMY, int(tax_d),
                      f"{tax_name} {tax_ago} bar(s) ago"))
        voted.append("taxonomy")
    return reads, {
        "status": "recorded",
        "voted": voted,
        "recorded_only": dict(RECORDED_ONLY_REASONS),
    }
