"""Candidate provenance, validity and execution eligibility.

Phase 2 (P0-1).  Before this module, a candidate record carried
the EVALUATED bar's timestamp and nothing about the pattern
itself: no formation time, no touch time, no creation time.
The native QM routes scan the whole frame (batch
``candidates()``), so on a warm start every historical touch
newer than an in-memory cursor was routed through the live
order path wearing the LATEST bar's timestamp and freshness —
EC2 run cb9b3fb522b7 emitted 32 such candidates in eight
seconds, patterns touched over the prior nine days, entries up
to $180 from the market.  The risk and friction gates refused
every one, but gates must not be the only thing standing
between a stale setup and an order.

The contract this module owns:

- PROVENANCE: every candidate record carries five distinct
  timestamps — pattern formation, pattern touch/trigger,
  candidate creation, evaluated bar, evaluation — plus its
  source and a stable instance key.  The evaluated bar's
  freshness never makes an old setup fresh: eligibility is
  computed from the TOUCH's age, not the frame's freshness.

- VALIDITY: owner correction 2026-12-12 — a TRACKED setup
  does not expire because bars passed; its validity is
  continuous re-judgment (execution/validity.py) and it can
  rest three days and still fill.  This module's age stamp is
  a different fact: a candidate FIRST DISCOVERED aged on a
  batch scan was never tracked live, carries no conviction
  state, and is observation-only (audit 2026-12-08 burst
  protection) — provenance, not setup expiry.  The declared
  window is the discovery horizon, recorded as evidence.

- SOURCE ELIGIBILITY: candidates produced by warmup scans,
  restart catch-up, replay or backfill are STAMPED
  execution-ineligible, whatever their age.  The stamp is
  EVIDENCE at the order path (survey 4.3 + remainder), never
  a refusal: a stamped candidate proceeds to the executor and
  the real checks decide.  Only a candidate whose touch is
  discovered on a live close (``source == "live_close"``)
  inside its validity window carries no stamp.

- FAIL CLOSED (the stamp, not the route): an age or
  provenance that cannot be established is stamped
  ineligible.  "Unknown" is never a free pass — the stamp is
  the honest record of the doubt, and the order path
  journals it.

- DEFENCE IN DEPTH: eligibility is stamped on the signal
  object and journaled at the top of the shared order path
  as evidence — so no caller can route around the
  provenance record.  What stands between a stale setup
  and an order is the real checks (stop geometry, data
  freshness, hard lines, solvency, judgment, friction,
  RiskGuards, margin, close rule), not the stamp.
"""
from __future__ import annotations

#: Evaluation sources.  Only LIVE_CLOSE can produce an
#: execution-eligible candidate.
SOURCE_LIVE_CLOSE = "live_close"
SOURCE_WARMUP_SCAN = "warmup_scan"
SOURCE_TRIGGER_PATH = "trigger_path"
SOURCE_REPLAY = "replay"

#: Reason code for a candidate whose SOURCE forbids execution
#: (warmup / catch-up / replay / backfill provenance).
CODE_WARMUP_INELIGIBLE = "path.warmup_ineligible"
#: Reason code for a candidate whose age/provenance cannot be
#: established or exceeds its validity window (a data fact).
CODE_STALE_CANDIDATE = "gate.data"

#: Discovery horizon (bars after the touch) for the QM native
#: routes: a touch first discovered older than this was never
#: tracked live and is observation-only.  Tracked setups and
#: pendings are validity-re-judged, never aged out.
QM_VALIDITY_WINDOW_BARS = 1


def instance_key(playbook: str, *, pattern_ts, direction: int,
                 level) -> str:
    """A stable identity for ONE setup instance.

    Keyed on the pattern's TOUCH timestamp (an absolute time,
    invariant across frame-window slides — a bar INDEX is not:
    the frame is rebuilt every run and indices shift), the
    direction and the defended level.  The same setup instance
    produces the same key on every rescan, restart and replay,
    which is what makes idempotent routing provable.
    """
    return (f"{playbook}:{pattern_ts}:{int(direction)}:"
            f"{float(level):.2f}")


def assess_eligibility(*, source: str, touch_age_bars,
                       validity_window_bars: int
                       ) -> tuple[bool, str | None, str]:
    """Compute the candidate's execution-eligibility verdict
    (the stamp).

    Returns (eligible, reason_code, reason).  The verdict is
    EVIDENCE (survey 4.3 + remainder), never a refusal: doubt
    stamps ineligible — unknown source, unknown age, expired
    window — and the order path journals the stamp and lets
    the real checks decide.
    """
    if source != SOURCE_LIVE_CLOSE:
        return (False, CODE_WARMUP_INELIGIBLE,
                f"candidate source is {source!r}, not a live "
                "close: warmup / catch-up / replay provenance "
                "is stamped execution-ineligible (survey 4.3: "
                "the stamp is evidence, the order path decides)")
    if touch_age_bars is None:
        return (False, CODE_STALE_CANDIDATE,
                "candidate age cannot be established (no touch "
                "bar on record) — stamped ineligible: the age "
                "is unknown (survey 4.3: evidence, not a "
                "refusal)")
    if int(touch_age_bars) < 0:
        return (False, CODE_STALE_CANDIDATE,
                f"candidate touch is {-int(touch_age_bars)} bars "
                "in the FUTURE of the evaluated bar — provenance "
                "is corrupt, stamped ineligible (survey 4.3: "
                "evidence, not a refusal)")
    if int(touch_age_bars) > int(validity_window_bars):
        return (False, CODE_STALE_CANDIDATE,
                f"candidate first discovered aged: touch is "
                f"{int(touch_age_bars)} bars older than the "
                f"evaluated bar (discovery horizon "
                f"{int(validity_window_bars)} bar(s)) — it was "
                "never tracked live, so it is observation-only; "
                "a tracked setup's validity is re-judged by "
                "conviction, never aged out (owner 2026-12-12)")
    return (True, None,
            f"live-close candidate (touch age "
            f"{int(touch_age_bars)} bar(s), declared horizon "
            f"{int(validity_window_bars)} bar(s) — age is "
            "evidence, validity is re-judged, never aged out)")


def provenance_block(*, key: str, formation_ts, touch_ts,
                     created_ts, evaluated_bar_ts, evaluation_ts,
                     source: str, touch_age_bars,
                     validity_window_bars: int,
                     eligible: bool,
                     eligibility_code: str | None) -> dict:
    """The provenance block carried on every candidate record.

    Five timestamps, kept distinct on purpose — conflating them
    is the defect this module exists to close:

    - ``pattern_formation_ts``: when the pattern's first pivot
      formed (the head, for QM);
    - ``pattern_touch_ts``: when price touched/triggered the
      level (the candidate's birth event);
    - ``candidate_created_ts``: when this candidate object was
      created by the scan that emitted it;
    - ``evaluated_bar_ts``: the bar the evaluation ran on;
    - ``evaluation_ts``: when the evaluation happened.
    """
    return {
        "pattern_formation_ts": (str(formation_ts)
                                 if formation_ts is not None
                                 else None),
        "pattern_touch_ts": (str(touch_ts)
                             if touch_ts is not None else None),
        "candidate_created_ts": (str(created_ts)
                                 if created_ts is not None
                                 else None),
        "evaluated_bar_ts": (str(evaluated_bar_ts)
                             if evaluated_bar_ts is not None
                             else None),
        "evaluation_ts": (str(evaluation_ts)
                          if evaluation_ts is not None
                          else None),
        "source": source,
        "instance_key": key,
        "touch_age_bars": (int(touch_age_bars)
                           if touch_age_bars is not None else None),
        "validity_window_bars": int(validity_window_bars),
        "execution_eligible": bool(eligible),
        "eligibility_code": eligibility_code,
    }
