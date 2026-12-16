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

import math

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


def _exact_int(value) -> int | None:
    """An int-valued count or None: bools, strings, non-finite
    and fractional values are corrupt provenance, never coerced
    (int(1.9) truncating into the validity window is exactly
    how a stale touch would wear a fresh stamp)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and math.isfinite(value) \
            and value.is_integer():
        return int(value)
    return None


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
    if not isinstance(playbook, str) or not playbook.strip():
        raise ValueError("instance_key playbook is not a name")
    playbook = playbook.strip()
    # Deterministic identity only: an arbitrary object's
    # str() embeds a memory address, minting a fresh setup
    # instance on every rescan (duplicate routing).
    # datetime covers pandas Timestamp; str() preserves the
    # persisted key format exactly (isoformat would mint new
    # keys for already-routed instances after an upgrade).
    from datetime import date as _date
    if isinstance(pattern_ts, bool) or not isinstance(
            pattern_ts, (str, int, float, _date)):
        raise TypeError("instance_key pattern_ts is missing")
    if isinstance(pattern_ts, float) \
            and not math.isfinite(pattern_ts):
        raise ValueError("instance_key pattern_ts is missing")
    # Exec5: same instant int 123 / float 123.0 minted two keys.
    if isinstance(pattern_ts, (int, float)):
        ts_text = (str(int(pattern_ts))
                   if float(pattern_ts).is_integer()
                   else repr(float(pattern_ts)))
    else:
        ts_text = str(pattern_ts)
    if not ts_text.strip() or len(ts_text) > 128:
        raise ValueError("instance_key pattern_ts is missing")
    d = direction if type(direction) is int else None
    if d not in (1, -1):
        raise ValueError("instance_key direction is not +1/-1")
    if isinstance(level, (bool, str, bytes)):
        raise TypeError("instance_key level is not a price")
    try:
        level_f = float(level)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(
            "instance_key level is not a price") from exc
    if not math.isfinite(level_f) or not 1e-4 <= level_f <= 1e7:
        raise ValueError("instance_key level is not a price")
    # Order4c: length-prefixed components (a colon inside the
    # playbook/timestamp cannot alias a different split) and the
    # level at full float precision via hex (2000.001 and
    # 2000.004 are different defended levels — the old %.2f
    # rounding merged them into one instance).
    ts = ts_text
    return (f"{len(playbook)}:{playbook}|{len(ts)}:{ts}|{d}|"
            f"{level_f.hex()}")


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
    age = _exact_int(touch_age_bars)
    window = _exact_int(validity_window_bars)
    # A forged horizon (10**9 bars) stamped an ancient touch
    # fresh: declared discovery windows are bars, not eons.
    if age is None or window is None or not 0 <= window <= 10000:
        return (False, CODE_STALE_CANDIDATE,
                "candidate age/window cannot be established "
                f"(age {touch_age_bars!r}, horizon "
                f"{validity_window_bars!r}) — stamped "
                "ineligible: corrupt provenance is never "
                "coerced into a fresh stamp")
    if age < 0:
        return (False, CODE_STALE_CANDIDATE,
                f"candidate touch is {-age} bars "
                "in the FUTURE of the evaluated bar — provenance "
                "is corrupt, stamped ineligible (survey 4.3: "
                "evidence, not a refusal)")
    if age > window:
        return (False, CODE_STALE_CANDIDATE,
                f"candidate first discovered aged: touch is "
                f"{age} bars older than the "
                f"evaluated bar (discovery horizon "
                f"{window} bar(s)) — it was "
                "never tracked live, so it is observation-only; "
                "a tracked setup's validity is re-judged by "
                "conviction, never aged out (owner 2026-12-12)")
    return (True, None,
            f"live-close candidate (touch age "
            f"{age} bar(s), declared horizon "
            f"{window} bar(s) — age is "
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
    window = _exact_int(validity_window_bars)
    if window is not None and not 0 <= window <= 10000:
        window = None
    # Only a real True is eligible: a junk truthy stamp
    # ("false") must never upgrade a candidate, and an
    # eligible stamp carries no refusal code.
    # Order4c consistency: the stamp must agree with its own
    # provenance facts — a warmup source, a stale/future/
    # unestablishable age can never stamp eligible however the
    # caller labelled it, and an ineligible stamp always
    # carries its code (never a bare False).
    # trigger_path is the routing of a live-close-detected
    # tracked setup: its eligibility origin IS the live close
    # (runner._setup_provenance), so it assesses as one.
    assessed_ok, assessed_code, _ = assess_eligibility(
        source=(SOURCE_LIVE_CLOSE
                if source in (SOURCE_LIVE_CLOSE, SOURCE_TRIGGER_PATH)
                else source),
        touch_age_bars=touch_age_bars,
        validity_window_bars=validity_window_bars)
    def _safe_ts(v):
        if v is None:
            return None
        try:
            return str(v)
        except Exception:  # noqa: BLE001 - hostile __str__
            return None
    _touch, _evaluated = _safe_ts(touch_ts), _safe_ts(evaluated_bar_ts)
    # Exec5: eligible stamp with empty key / no timestamps is
    # provenance that cannot be established — ineligible.
    is_eligible = eligible is True and assessed_ok \
        and isinstance(key, str) and bool(key.strip()) \
        and bool(_touch and _touch.strip()) \
        and bool(_evaluated and _evaluated.strip())
    if is_eligible:
        code = None
    elif not assessed_ok:
        code = assessed_code
    elif eligibility_code in (CODE_WARMUP_INELIGIBLE,
                               CODE_STALE_CANDIDATE):
        code = eligibility_code
    else:
        code = CODE_STALE_CANDIDATE
    return {
        "pattern_formation_ts": _safe_ts(formation_ts),
        "pattern_touch_ts": _safe_ts(touch_ts),
        "candidate_created_ts": _safe_ts(created_ts),
        "evaluated_bar_ts": _safe_ts(evaluated_bar_ts),
        "evaluation_ts": _safe_ts(evaluation_ts),
        "source": (source if isinstance(source, str) and source
                   else "unknown"),
        "instance_key": key if isinstance(key, str) else "",
        "touch_age_bars": _exact_int(touch_age_bars),
        "validity_window_bars": window,
        "execution_eligible": is_eligible,
        "eligibility_code": code,
    }
