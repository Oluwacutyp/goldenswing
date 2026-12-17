"""Journal auditability helpers (owner, 2026-10-26).

The 2026-10-26 assessment read exposed three ways a MARKET
ASSESSMENT could mislead without lying: a record with no
evaluation timestamp ("evaluated not recorded"), a record with
no freshness measurement, and an observed candidate whose only
refusal explanation was the outcome code
``path.trigger_not_fired`` — an outcome, not the trigger
decision itself.  This module is the pure, testable core of
the fix.  It decides nothing and changes no order path; it
only computes the audit facts every evaluation record must
carry so the renderer can print them truthfully:

- FRESHNESS: seconds from the last CLOSED bar's close to the
  evaluation clock, per timeframe period — the same basis the
  QM routes already use (last bar + one period, tick clock
  preferred, wall clock fallback).  A market-closed feed is
  not "stale" by this measure alone; the number is reported
  and the calendar verdict lives in freshness_line / the
  market-hours gate.  ``None`` means unmeasurable (no bar, no
  clock, unknown timeframe) — never 0.0 by default, because
  0.0 reads as "just now".
- SOURCE: only ``live_close`` and ``trigger_path`` evaluations
  are live decisions.  ``warmup_scan``, ``replay`` and
  ``backfill`` are analytical records: they describe what a
  scan saw on historical bars and can never be mistaken for a
  live decision, whatever verdict they carry.
- TRIGGER DECISION: for a scheduled-scan candidate, the
  complete, checkable account of why no order followed: the
  scan route holds no order authority by design, the scan
  does NOT run the h1_trigger streaming evaluation (so it
  cannot claim that evaluation fired or failed — only that
  this scan is not it), the source eligibility, and the
  detector's own facts (the signal's live_context, with bar
  indices mapped to timestamps when a frame is given).
  For roster playbooks the detector facts ARE the trigger
  predicates in substance: e.g. inversion fires exactly when
  a gap formed, closed through, and was retested without a
  reclaim — those indices, on the record, are the predicate
  outcomes.  What the scan cannot supply is the streaming
  trigger-path verdict for the same instance; the block says
  so instead of inventing it.
"""
from __future__ import annotations

import datetime
import heapq
import math
import re
import unicodedata

#: Bar period in seconds per timeframe (MT5 clock: a bar's
#: close is its open timestamp + one period).
TF_PERIOD_SECONDS = {
    "M1": 60,
    "M5": 300,
    "M15": 900,
    "M30": 1800,
    "H1": 3600,
    "H4": 14400,
    "D1": 86400,
    "W1": 604800,
    "MN1": 2592000,
}

#: Sources whose evaluations are live decisions.
LIVE_DECISION_SOURCES = ("live_close", "trigger_path")

#: Sources that are analytical records only, with the note the
#: renderer prints for each.
NON_LIVE_SOURCE_NOTES = {
    "warmup_scan": "startup scan over historical bars — "
                   "analytical only, never routed to orders",
    "replay": "replay evaluation — analytical only, never "
              "routed to orders",
    "backfill": "backfill evaluation — analytical only, "
                "never routed to orders",
}


def _clean_text(value, cap: int) -> str:
    """Plain text snapshot: no subclass lie, no lone surrogate,
    no control / bidi / zero-width formatting characters."""
    plain = str.encode(
        value, "utf-8", "replace").decode("utf-8", "replace")
    return "".join(
        c if ord(c) >= 32 and ord(c) != 127
        and unicodedata.category(c) not in ("Cf", "Zl", "Zp")
        else " " for c in plain[:cap])


def _fact_key_ok(key) -> bool:
    # Exact str, bounded, no control/formatting respelling, and
    # never the reserved generated "<name>_idx_ts" twin namespace:
    # a supplied twin overwrote the frame-mapped timestamp.
    return (type(key) is str and len(key) <= 128
            and not key.endswith("_idx_ts")
            and not any(ord(c) < 32 or ord(c) == 127
                        or 0xD800 <= ord(c) <= 0xDFFF
                        or unicodedata.category(c)
                        in ("Cf", "Zl", "Zp") for c in key))


def _measurable_ts(value) -> bool:
    """A timestamp shape carrying a time of day.  Epoch numbers
    read as nanoseconds and date-only stamps as midnight — both
    rendered an unmeasured feed 0.0s fresh (journal6b)."""
    if isinstance(value, (bool, int, float)):
        return False
    if isinstance(value, datetime.date) and not isinstance(
            value, datetime.datetime):
        return False
    if isinstance(value, str):
        text = _clean_text(value, 128)
        # Date AND time (journal7a): a time-only stamp ("12:00")
        # parsed as today and read 0.0s fresh; a date-only stamp
        # parsed as midnight (journal6b).  Neither measures age.
        has_date = re.search(
            r"\d{4}-\d{1,2}-\d{1,2}|\d{1,2}/\d{1,2}/\d{2,4}",
            text) is not None
        has_time = re.search(
            r"\d{1,2}:\d{2}|T\d{2}(?::|Z|[+-]|$)",
            text) is not None
        return has_date and has_time
    return True


def freshness_seconds(now, last_bar_ts, timeframe) -> float | None:
    """Seconds from the last closed bar's close to ``now``.

    ``last_bar_ts`` is the bar's OPEN timestamp; its close is
    open + one period of ``timeframe``.  Returns ``None`` when
    the measurement cannot be made (missing clock, missing
    bar, unknown timeframe) — an unmeasured feed must not
    render as fresh.
    """
    if type(timeframe) is not str:
        return None
    period = TF_PERIOD_SECONDS.get(timeframe.upper())
    if period is None or now is None or last_bar_ts is None \
            or not _measurable_ts(now) \
            or not _measurable_ts(last_bar_ts):
        return None
    try:
        import pandas as pd

        now_ts = pd.Timestamp(
            _clean_text(now, 128) if isinstance(now, str) else now)
        bar_ts = pd.Timestamp(
            _clean_text(last_bar_ts, 128)
            if isinstance(last_bar_ts, str) else last_bar_ts)
        # NaT arithmetic yields NaN and max(0.0, nan) read as
        # 0.0 — an unmeasured feed rendered "just now".
        if pd.isna(now_ts) or pd.isna(bar_ts):
            return None
        if now_ts.tzinfo is None:
            now_ts = now_ts.tz_localize("UTC")
        if bar_ts.tzinfo is None:
            bar_ts = bar_ts.tz_localize("UTC")
        close_ts = bar_ts + pd.Timedelta(seconds=period)
        seconds = (now_ts - close_ts).total_seconds()
        if not math.isfinite(seconds):
            return None
        if seconds < -period:
            # Close more than a full period in the future is
            # a forged/skewed bar, not "just now": clamping
            # rendered a year-future bar fresh (journal5a).
            return None
        return max(0.0, seconds)
    except Exception:
        return None


def is_live_decision_source(source) -> bool:
    """True only for evaluations that are live decisions."""
    # Exact str: a subclass with lying __eq__ read as live.
    return type(source) is str \
        and source in LIVE_DECISION_SOURCES


def source_note(source) -> str | None:
    """The analytical-only note for a non-live source, else None."""
    return (NON_LIVE_SOURCE_NOTES.get(source)
            if type(source) is str else None)


def _clean_facts(ctx, frame=None) -> dict:
    """Scalar journal facts from a mapping, injection-safe."""
    if not isinstance(ctx, dict):
        return {}
    # dict.items reads real storage: a lying subclass __iter__ /
    # __getitem__ / items() fabricated facts (journal6b).
    # Non-scalar values are filtered BEFORE the cap: 64 nested
    # junk keys alphabetically first hid every real fact.
    candidates = {
        key: value for key, value in dict.items(ctx)
        if _fact_key_ok(key) and (
            value is None
            or isinstance(value, (bool, int, float, str)))}
    facts: dict = {}
    for key in heapq.nsmallest(64, candidates):
        value = candidates[key]
        if isinstance(value, bool):
            facts[key] = value
        elif isinstance(value, int):
            # Plain snapshot bypassing subclass lies; numpy
            # ints are not int subclasses and stay dropped.
            plain = int.__int__(value)
            facts[key] = plain if abs(plain) <= 10 ** 15 else None
        elif isinstance(value, float):
            plain = float.__float__(value)
            facts[key] = plain if math.isfinite(plain) else None
        elif isinstance(value, str):
            facts[key] = _clean_text(value, 512)
        elif value is None:
            facts[key] = None
        if isinstance(value, int) and not isinstance(value, bool) \
                and key.endswith("_idx") and frame is not None \
                and len(facts) < 32:
            try:
                if 0 <= int.__int__(value) < len(frame):
                    # Index labels are data too: a forged frame
                    # label carried newlines/huge text raw.
                    facts[key + "_ts"] = _clean_text(
                        str(frame.index[int.__int__(value)]), 512)
            except Exception:
                pass
        if len(facts) >= 32:
            break
    return facts


def detector_facts(signal, frame=None) -> dict:
    """The detector's own facts for one signal, as plain scalars.

    From the signal's ``live_context``: numbers, strings and
    booleans pass through; bar-index keys (``*_idx``) gain a
    timestamp twin (``*_ts``) mapped through ``frame`` when the
    index is in range.  Nested structures are dropped — a
    journal fact must be readable, not a dump.  Returns {} when
    the signal carries no live_context.
    """
    try:
        # No `or {}`: a lying __bool__ hid real facts, and a
        # raising property crashed the scan (journal6b).
        ctx = getattr(signal, "live_context", None)
    except Exception:  # noqa: BLE001 — degenerate property
        return {}
    if not isinstance(ctx, dict):
        return {}
    return _clean_facts(ctx, frame)


def trigger_decision_block(*, route: str, source: str,
                           reason_code: str | None,
                           detector_facts: dict | None) -> dict:
    """The complete trigger account for a scheduled-scan candidate.

    The scan route never orders: that is the first fact, not a
    footnote.  The second fact is the scan's own limit — it did
    not run the trigger-path streaming evaluation on the
    playbook's own trigger clock, so it records no verdict for
    it.  A reader who wants the streaming verdict finds it on
    the trigger record for the same playbook + instance, never
    inferred from this scan.  The candidate IS registered as a
    live setup instance by the scan (owner order 2026-11-25/27:
    nothing shadowed) — the trigger path routes it, the scan
    itself never orders.
    """
    def _text(value):
        if not isinstance(value, str):
            return None
        return _clean_text(value, 256)

    authority = ("none — scheduled scan: the scan observes, "
                 "journals and registers the candidate as a live "
                 "setup; only the trigger-path streaming "
                 "evaluation on the playbook's own trigger clock "
                 "can route it to orders")
    if type(source) is str and source == "live_close":
        eligibility = ("live-close scan — the candidate is "
                       "registered live; order authority belongs "
                       "to the trigger path (see above)")
    else:
        eligibility = (source_note(source) or
                       f"source {_text(source)!r} — analytical record")
    return {
        "route": _text(route),
        "order_authority": authority,
        "source": _text(source),
        "source_is_live_decision": is_live_decision_source(source),
        "source_eligibility": eligibility,
        "trigger_path_evaluated_by_this_scan": False,
        "trigger_path_note": (
            "this scan does not run the trigger-path streaming "
            "evaluation and records no verdict for it — it "
            "neither fired nor failed here.  Execution requires "
            "the streaming instance to emit the same instance "
            "on a live close; that verdict, if any, lives on "
            "the trigger record for the same playbook and "
            "instance key"),
        "reason_code": _text(reason_code),
        # Sanitized, never a shallow copy: caller-supplied
        # NaN / nested / huge-key facts rode the block raw.
        "detector_facts": (_clean_facts(detector_facts)
                           if isinstance(detector_facts, dict)
                           else {}),
    }
