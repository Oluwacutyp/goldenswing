"""Deterministic engine startup: validate journal vs sidecars, recover, gate.

The boundary between the journal and the sidecars:
- JOURNAL: source of truth for trades/decisions AND for whether recovery
  committed (the reconnection_complete marker). Append-only; survives crashes.
- gap_state.json: authority for CURRENT gap status (open or closed). Atomic
  replace on every write; save-then-log ordering means it is always at
  least as fresh as the log tail.
- data_gaps.jsonl: advisory audit history. May be missing tail events from
  crash windows (GapTracker saves state BEFORE logging). Never used alone
  to decide recovery.
- Fresh health observation at startup: ground truth about NOW. Overrides
  stale sidecars (e.g., a gap that ended during downtime but was never
  observed as ended).

The open-gap/no-marker rule (the question this module answers):
  An open gap with NO reconnection_complete marker is NORMAL — the marker
  is the recovery's commit point, written only after a gap ENDS and the
  batch commits. Expecting a marker for an open gap is a category error.
  The interrupted-recovery signal is an ENDED gap (per gap_state.json, or an
  "ended" event in data_gaps.jsonl) with no marker. Init must NEVER run
  reconciliation for an open gap — the broker state would be a moving target
  and the blind window has no end yet.

Startup phases:
  0. Journal integrity: existing startup_check, fail-closed. HALT -> return.
  1. Sidecar alignment: gap_state.json wins for current status.
  2. Fresh ground truth: observe health NOW.
       healthy + open gap -> the gap ended (possibly during downtime):
           close it via GapTracker, then recover.
       healthy + no open gap -> nothing to do.
       stale + open gap -> gap continues; tick loop will health-skip.
       stale + no open gap -> gap started during downtime (sidecars lost):
           open it backdated from the feed's own staleness (h4_gap_bars).
  3. Historical catch-up: recover_if_needed for any other ended gap
     without a marker (covers crashes between "ended" and the sequence).
  4. Divergence gate: unresolved DIVERGENCE (journal-closed/broker-open)
     blocks engine start — sizing entries against a wrong heat model is
     overleverage. Other needs_review items alert but don't block. A later
     divergence_cleared (see resolve_divergence) releases the block.

On any recovery exception: recorded in the report, ready=False. The next
scheduled run retries from the journal — nothing is half-committed thanks
to the marker-as-commit-point design.

Locking and time budgets:
  The whole sequence runs inside one journal_transaction (the init lock),
  making boot a true transactional boundary across the journal and sidecars.
  Every blocking call inside it is bounded: per-call watchdog timeouts plus
  a global INIT_BUDGET_S deadline (monotonic clock). A per-call TimeoutError
  in Phase 2 falls back to the existing stale path; InitBudgetExhausted
  anywhere aborts init outright — never degraded, never partial. Lock
  acquisition itself is bounded too: concurrent boots serialize, and a
  wedged holder can't block boot past the deadline.
"""
from __future__ import annotations

import functools
import logging
import os
import re
import time
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from goldenswing.live.data_health import GapTracker, DataHealth, H4_SECONDS
from goldenswing.live.journal_lock import journal_transaction, call_with_timeout
from goldenswing.live.reconcile import (
    DIVERGENCE,
    _open_trade_ids,
    _unresolved_divergences,
    recover_if_needed,
)

log = logging.getLogger(__name__)

# Init time budgets (seconds). The whole initialize_engine body runs inside
# one journal_transaction, so every blocking call inside it must be bounded —
# otherwise a hung network call holds the exclusive lock forever and every
# tick skips until the operator intervenes.
INIT_BUDGET_S = 300.0
HEALTH_TIMEOUT_S = 30.0
BROKER_TIMEOUT_S = 90.0
BACKFILL_TIMEOUT_S = 120.0
PRICE_TIMEOUT_S = 30.0


class InitBudgetExhausted(Exception):
    """Global init deadline breached: abort init immediately.

    Deliberately NOT a TimeoutError subclass. Per-call TimeoutError means
    "this probe failed" (Phase 2 handles it via the stale path); this means
    "we are out of time entirely" (abort, never degrade). The two signals
    stay orthogonal so handler ordering stays meaningful.
    """


@dataclass
class InitReport:
    startup_status: str = "UNKNOWN"
    startup_reason: str = ""
    gaps_recovered: list = field(default_factory=list)  # [(gap_start, status|None)]
    gaps_open: list = field(default_factory=list)       # [started_at_iso]
    needs_review: dict = field(default_factory=dict)    # {trade_id: event}
    blocking_divergences: list = field(default_factory=list)
    ready: bool = False
    ready_reason: str = ""
    error: str | None = None


_SECRET_RE = re.compile(
    r"(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|"
    r"bot[_-]?token|token|password|passwd|secret|authorization|"
    r"private[_-]?key|credential\w*)\b\s*[:=]\s*\S+"
    r"|\bbearer\s+\S+"
    r"|\b[0-9]{8,12}:[A-Za-z0-9_-]{30,}\b")


def _redact(text) -> str:
    """Secrets never ride a startup report/alert (modes7c):
    a halt reason or exception carrying token=... reached
    the gate headline verbatim."""
    try:
        plain = str.__str__(text) if isinstance(text, str) \
            else str(text)
    except Exception:  # noqa: BLE001 — evil __str__
        return "?"
    return _SECRET_RE.sub("<redacted>", plain)


_HOMOGLYPHS = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "х": "x",
    "у": "y", "і": "i", "ј": "j", "ѕ": "s", "һ": "h",
    "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M", "Н": "H",
    "О": "O", "Р": "P", "С": "C", "Т": "T", "Х": "X",
    "α": "a", "ε": "e", "ι": "i", "κ": "k", "ν": "v", "ο": "o",
    "ρ": "p", "τ": "t", "χ": "x",
})


def _canon_token(text: str) -> str:
    folded = unicodedata.normalize("NFKD", str.__str__(text))
    folded = "".join(
        ch for ch in folded
        if not unicodedata.category(ch).startswith("M")
        and unicodedata.category(ch) != "Cf")
    return re.sub(r"[\s\-.]+", "_",
                  folded.translate(_HOMOGLYPHS).casefold())


def _safe_str(value) -> str:
    try:
        return str(value)
    except Exception:  # noqa: BLE001 — evil __str__
        return ""


def _plain_now(value) -> datetime:
    """A plain datetime at the STORED value (win8c): a datetime
    subclass lying in __gt__/year walked a forged year-2100
    clock past the startup gate and poisoned every gap
    sidecar comparison.  Non-datetime is wall-clock now;
    naive is UTC, as before."""
    if not isinstance(value, datetime):
        return datetime.now(timezone.utc)
    if type(value) is not datetime:
        value = datetime(
            datetime.year.__get__(value),
            datetime.month.__get__(value),
            datetime.day.__get__(value),
            datetime.hour.__get__(value),
            datetime.minute.__get__(value),
            datetime.second.__get__(value),
            datetime.microsecond.__get__(value),
            tzinfo=datetime.tzinfo.__get__(value))
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value


def _raw_open_gap(gap_tracker):
    state = getattr(gap_tracker, "_state", None)
    # Exact dict only: a dict subclass can answer .get with a
    # forged open gap over its stored None (modes6c).
    if type(state) is not dict:
        return None
    return state.get("open_gap")


def align_gap_sidecars(gap_tracker: GapTracker,
                       now: datetime | None = None) -> dict | None:
    """Authoritative current gap (dict) or None.

    gap_state.json wins for current status: GapTracker persists state BEFORE
    appending the log event, so in every crash window the state file is at
    least as fresh as the log tail. The log is advisory history — it may be
    missing the final event of a gap, which is why recovery decisions also
    consult the journal marker (see initialize_engine).

    A started_at that does not parse, or sits in the future, is
    a torn/forged sidecar, not a gap: trusting it backdated
    escalation math and recovery windows to nonsense.
    """
    open_gap = _raw_open_gap(gap_tracker)
    if type(open_gap) is not dict:
        return None
    raw = open_gap.get("started_at")
    if type(raw) is not str or not raw.strip():
        return None
    try:
        started = datetime.fromisoformat(
            raw.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    now = _plain_now(now)
    if started > now + timedelta(seconds=300):
        return None
    if started.astimezone(timezone.utc) < datetime(
            2025, 1, 1, tzinfo=timezone.utc):
        # Ancient stamp (2020) is a torn/forged sidecar, not
        # a gap: trusting it backdated escalation/recovery
        # windows years into nonsense (modes6c).  Judged in
        # UTC (win8c): 2025-01-01+14:00 is 2024 UTC and the
        # local-year check waved it through.
        return None
    return open_gap


def _backdated_gap_start(health, now: datetime) -> datetime:
    """Estimate when the current stale period began, from the feed itself.

    h4_gap_bars = expected H4 closes missing — a direct measurement of
    staleness. Conservative (may overstate by part of a bar), which is the
    safe direction for the 24h/48h escalation thresholds.
    """
    raw = getattr(health, "h4_gap_bars", 0)
    bars = _bar_count(raw)
    return now - timedelta(seconds=H4_SECONDS * bars)


def _bar_count(raw) -> int:
    """Missing-bar count at its stored value, dress included
    (win8c): Decimal/numpy counts read as 1 bar, backdating
    the gap ~4h instead of days and delaying every escalation
    threshold.  Fractional counts round UP (conservative
    overstatement, as the docstring promises); junk is 1."""
    import decimal
    import math

    value = None
    if isinstance(raw, bool):
        value = None
    elif isinstance(raw, int):
        # Stored value only: an int subclass lying in its
        # comparisons read 100000 missing bars as 1 (modes6c).
        value = int.__int__(raw)
    elif isinstance(raw, float):
        stored = float.__float__(raw)
        if math.isfinite(stored):
            value = math.ceil(stored)
    elif isinstance(raw, decimal.Decimal):
        try:
            stored = float(decimal.Decimal.__str__(raw))
        except (ValueError, OverflowError):
            stored = math.nan
        if math.isfinite(stored):
            value = math.ceil(stored)
    elif type(raw).__module__ == "numpy":
        try:
            item = raw.item()
        except Exception:  # noqa: BLE001 — degenerate scalar
            item = None
        if type(item) in (int, float) \
                and not isinstance(item, bool):
            return _bar_count(item)
    if value is None:
        return 1
    # Clamp to a year of H4 bars: a corrupt count must not
    # overflow the date arithmetic or backdate the gap
    # into a previous era.
    return max(1, min(value, 366 * 6))


@contextmanager
def _bounded_init_lock(journal_path: str, deadline: float):
    """Acquire the journal lock, polling against the init deadline.

    Serializes concurrent boots: the loser waits out the winner's init, then
    re-runs against committed markers (usually a no-op). A genuinely wedged
    holder can't block boot forever — the deadline still applies.
    """
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise InitBudgetExhausted("init lock acquisition timed out")
        with journal_transaction(journal_path, blocking=False) as acquired:
            if acquired:
                yield
                return
        time.sleep(min(1.0, remaining))


def initialize_engine(*, journal_path: str,
                      recovery,
                      gap_tracker: GapTracker,
                      tracker,
                      tracker_state_path: str | None,
                      check_data_health_fn,
                      fetch_broker_state,
                      fetch_missing_bars,
                      last_observed_price_fn,
                      tier1_fn=None, tier2_fn=None,
                      on_alert=None, recover_fn=None, holding_fn=None,
                      now: datetime | None = None) -> InitReport:
    """Run the deterministic startup sequence. See module docstring.

    recovery: RecoveryController (owns startup_check and the monitor).

    recover_fn: optional Phase-3 replacement for hosts that already own
    a live reconciliation mechanism (the MT5 runner adopts broker
    positions and reconciles every tick cycle — running
    recover_if_needed's sequence beside it would be a duplicate
    parallel system writing a second close accounting). When given,
    it is called as recover_fn(fetch_broker_state=...,
    fetch_missing_bars=..., last_observed_price_fn=...) with the same
    budget-bounded fetchers and must return the same shape
    recover_if_needed returns: [(gap_start, status|None, report)]
    with report.trades_closed. It runs inside the init lock, must
    write its own reconnection markers, and must raise on failure —
    a raise aborts init fail-closed (ready=False), never a silent
    pass. Divergence records it writes are still judged by Phase 4.
    """
    now = _plain_now(now)
    report = InitReport()
    # Junk collaborators/clock report not-ready, never raise
    # raw and never ready (modes5c: recovery=None raised
    # AttributeError before the try; gap_tracker=None read
    # ready with no sidecar ever written; a forged future
    # now poisoned gap sidecars a year ahead).  Historical
    # now stays legal — replay/tests drive it by design.
    _wall = datetime.now(timezone.utc)
    if now.year > 2100 or now > _wall + timedelta(days=14):
        report.error = f"now unreadable/forged future: {now!r}"
        report.ready_reason = ("startup clock forged/unreadable "
                               "— not ready; next run retries")
        return report
    if recovery is None \
            or not callable(getattr(recovery, "startup_check", None)) \
            or gap_tracker is None \
            or not callable(getattr(gap_tracker, "update", None)):
        report.error = "recovery/gap_tracker unreadable"
        report.ready_reason = ("startup collaborators unreadable "
                               "— not ready; next run retries")
        return report
    monitor = getattr(recovery, "monitor", None)
    # The whole sequence runs inside one journal_transaction: init is a
    # read-modify-write transaction across the journal and the sidecars, and
    # the lock is what makes it atomic w.r.t. concurrent boots and ticks.
    # Every blocking call inside it is therefore bounded by the deadline —
    # a hung network call must never hold the exclusive lock forever.
    deadline = time.monotonic() + INIT_BUDGET_S

    def _budget_for(phase_cap_s: float, phase: str) -> float:
        """Effective timeout for one call: its own cap clamped to the time
        left in the global budget. Raises InitBudgetExhausted instead of
        returning a non-positive timeout — never start a call with no time."""
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise InitBudgetExhausted(f"budget exhausted before {phase}")
        return min(phase_cap_s, remaining)

    def _check_deadline(phase: str) -> None:
        """Deadline check for non-network stretches (sidecar alignment,
        journal scans) that never pass through the watchdog."""
        if time.monotonic() >= deadline:
            raise InitBudgetExhausted(f"budget exhausted during {phase}")

    def _timed(fn, phase_cap_s: float, label: str):
        """Wrap an injected blocking call with per-call + global budgets.

        The clamp is evaluated at call time, so later phases in a long
        sequence automatically get smaller timeouts as the budget drains.
        """
        @functools.wraps(fn)
        def _wrapper(*args, **kwargs):
            return call_with_timeout(
                lambda: fn(*args, **kwargs),
                _budget_for(phase_cap_s, label),
                label=f"init-{label}")
        return _wrapper

    def _alert(msg: str) -> None:
        msg = _redact(msg)
        log.warning(msg)
        if on_alert is not None:
            try:
                on_alert(msg)
            except Exception:
                log.exception("on_alert failed during initialize_engine")

    def _abort_budget(exc: InitBudgetExhausted) -> InitReport:
        # Pathological, not routine: the network is effectively down. Page
        # the operator; the next scheduled run retries from the journal.
        _alert(f"startup: init budget exhausted: {exc}")
        report.error = _redact(exc)
        report.ready = False
        report.ready_reason = _redact(
            f"init budget exhausted: {exc}; next run retries")
        return report

    try:
        with _bounded_init_lock(journal_path, deadline):
            # Phase 0 — journal integrity, fail-closed. Lock acquisition
            # already repaired any torn tail from a crashed writer.
            try:
                status, reason = recovery.startup_check(journal_path)
            except InitBudgetExhausted:
                raise
            except Exception as e:  # fail-closed on unexpected failure
                log.exception("startup_check raised")
                report.startup_status = "HALT"
                report.startup_reason = _redact(f"startup_check raised: {e}")
                report.ready = False
                report.ready_reason = ("startup_check raised; "
                                       "manual review required")
                report.error = _redact(e)
                return report
            _check_deadline("startup-check")
            # Case/whitespace-insensitive: a "halt" name read
            # past the gate and the engine started on a HALT.
            # A str status is read by its STORED text, never a
            # lying .name attribute: LyingStr("HALT") with
            # name="NOMINAL" started the engine (modes6c).
            if isinstance(status, str):
                raw_name = str.__str__(status)
                _claims = {
                    w for w in re.split(
                        r"[^a-z]+", _canon_token(raw_name))
                    if w in ("nominal", "watch", "degraded",
                             "ok", "halt")}
            else:
                raw_name = getattr(status, "name", status)
                if isinstance(raw_name, str):
                    raw_name = str.__str__(raw_name)
                # Stored-vs-claimed (modes7c): an object with
                # name="NOMINAL" whose str()/value says HALT
                # started the engine.  Every claim the object
                # makes must agree; any HALT claim halts.
                _claims = set()
                for _claim in (raw_name,
                               getattr(status, "value", None),
                               _safe_str(status)):
                    if isinstance(_claim, str):
                        _claims.update(
                            w for w in re.split(
                                r"[^a-z]+",
                                _canon_token(_claim))
                            if w in ("nominal", "watch",
                                     "degraded", "ok", "halt"))
            if "halt" in _claims:
                raw_name = "HALT"
            elif len(_claims) > 1:
                raw_name = "UNKNOWN"
            elif _claims:
                raw_name = next(iter(_claims)).upper()
            status_name = (str(raw_name).strip().upper()
                           if raw_name is not None else "UNKNOWN")
            report.startup_status = status_name or "UNKNOWN"
            report.startup_reason = _redact(
                reason if isinstance(reason, str)
                else _safe_str(reason))
            if status_name == "HALT":
                report.ready = False
                report.ready_reason = (
                    f"startup_check HALT: {report.startup_reason}")
                return report
            if status_name not in ("NOMINAL", "WATCH", "DEGRADED", "OK"):
                # Unknown status read ready (modes5c: None /
                # "GARBAGE" / 123 all started the engine).
                # Only the monitor's known non-HALT states may
                # proceed; anything else is unproven.
                report.ready = False
                report.ready_reason = (
                    f"startup_check status unreadable: "
                    f"{status_name!r} — manual review required")
                report.error = report.ready_reason
                return report

            # Phase 1 — sidecar alignment.
            open_gap = align_gap_sidecars(gap_tracker, now)
            _check_deadline("sidecar-alignment")

            # Phase 2 — fresh ground truth.
            # Handler order is load-bearing: InitBudgetExhausted must precede
            # the broad except Exception. Python matches handlers top-down,
            # and the broad clause would swallow the budget signal —
            # misclassifying "out of time, stop everything" as "probe
            # failed, take the stale path".
            try:
                health = _timed(check_data_health_fn, HEALTH_TIMEOUT_S,
                                "health-check")()
            except InitBudgetExhausted:
                raise  # global abort — never the stale path
            except Exception as e:
                log.exception("health check failed at startup; assuming stale")
                health = None
                health_error = str(e)
            else:
                health_error = None

            if health is not None \
                    and getattr(health, "healthy", None) is True:
                if open_gap is not None:
                    # The gap ended — possibly during downtime, unobserved.
                    # Close it officially, then let Phase 3 recover it.
                    # VERIFY against the sidecar: an update() that
                    # no-opped left the gap open while startup
                    # reported ready and recovered a live gap.
                    started = open_gap.get("started_at")
                    gap_tracker.update(health, now, current_heat_pct=0.0)
                    if _raw_open_gap(gap_tracker) is not None:
                        report.gaps_open.append(started)
                        report.ready = False
                        report.error = (
                            "gap close unverified: sidecar still "
                            f"shows open gap started={started}")
                        report.ready_reason = (
                            "gap close did not take in sidecar "
                            "state — gap still open, not ready; "
                            "next run retries")
                        _alert(f"startup: {report.error}")
                        return report
                    log.info("startup: closed unobserved-ended gap started=%s",
                             started)
                    open_gap = None
            else:
                # Stale (or health check failed): ensure a gap is open.
                if open_gap is None:
                    if health is None:
                        # Health unknowable: assume stale, fail-closed. No
                        # backdate — the start is genuinely unknown.
                        health = DataHealth(
                            healthy=False,
                            reason=f"health check failed at startup: {health_error}",
                            h4_gap_bars=0)
                        started_at = now
                    else:
                        started_at = _backdated_gap_start(health, now)
                    # Boolean-proxy heat: at startup only presence/absence of
                    # open positions is knowable from the journal. The threshold
                    # only tests > 0, so this is honest for its purpose.
                    if holding_fn is not None:
                        holding = 1.0 if holding_fn() else 0.0
                    else:
                        holding = 1.0 if _open_trade_ids(
                            journal_path) else 0.0
                    gap_tracker.update(health, now, holding,
                                       started_at=started_at)
                    # VERIFY against the sidecar: an update()
                    # that no-opped left no gap recorded while
                    # startup reported ready — the stale period
                    # then had no gap, no escalation, no recovery.
                    open_gap = align_gap_sidecars(gap_tracker, now)
                    if open_gap is None:
                        report.gaps_open.append(
                            started_at.isoformat())
                        report.ready = False
                        report.error = (
                            "gap open unverified: sidecar shows "
                            "no open gap after update")
                        report.ready_reason = (
                            "gap open did not take in sidecar "
                            "state — stale period unrecorded, "
                            "not ready; next run retries")
                        _alert(f"startup: {report.error}")
                        return report
                    log.info("startup: opened gap backdated to %s (reason=%s)",
                             started_at.isoformat(),
                             getattr(health, "reason", "unreadable"))
                # else: gap continues; the tick loop will health-skip.
            _check_deadline("phase-2")

            # Phase 3 — historical catch-up (idempotent; marker-guarded).
            # Any per-call timeout or budget exhaustion aborts init: pressing
            # on with half-observed broker state is worse than retrying.
            if recover_fn is not None:
                recovered = recover_fn(
                    fetch_broker_state=_timed(
                        fetch_broker_state, BROKER_TIMEOUT_S,
                        "broker-state"),
                    fetch_missing_bars=_timed(
                        fetch_missing_bars, BACKFILL_TIMEOUT_S, "backfill"),
                    last_observed_price_fn=_timed(
                        last_observed_price_fn, PRICE_TIMEOUT_S,
                        "last-price"))
            else:
                recovered = recover_if_needed(
                    journal_path, tracker, monitor, gap_tracker.state_dir,
                    tracker_state_path,
                    _timed(fetch_broker_state, BROKER_TIMEOUT_S,
                           "broker-state"),
                    _timed(fetch_missing_bars, BACKFILL_TIMEOUT_S,
                           "backfill"),
                    _timed(last_observed_price_fn, PRICE_TIMEOUT_S,
                           "last-price"),
                    tier1_fn=tier1_fn, tier2_fn=tier2_fn,
                    now=now)
            for gs, _status, rep in recovered:
                _closed = getattr(rep, "trades_closed", None)
                if type(_closed) not in (list, tuple):
                    # A string trades_closed list()ed into
                    # characters and read recovered (modes5c).
                    raise TypeError(
                        f"recovered trades_closed unreadable: "
                        f"{_closed!r}")
                report.gaps_recovered.append(
                    (gs, _status.name if _status is not None else None,
                     list(_closed)))
            _check_deadline("phase-3")

            if open_gap is not None:
                report.gaps_open.append(open_gap.get("started_at"))

            # Phase 4 — divergence gate.
            report.needs_review = _unresolved_divergences(journal_path)
            report.blocking_divergences = [
                tid for tid, ev in report.needs_review.items()
                if isinstance(ev, str)
                # Stored text, canonically (modes7c): a
                # homoglyph/separator respelling of the
                # divergence event read ready with the
                # divergence merely alerted.
                and _canon_token(ev) == DIVERGENCE
            ]
            if report.needs_review:
                _alert(f"startup: {len(report.needs_review)} unresolved "
                       f"reconciliation item(s): {report.needs_review}")
            if report.blocking_divergences:
                report.ready = False
                report.ready_reason = (
                    f"unresolved position divergence(s): "
                    f"{report.blocking_divergences} — human must resolve via "
                    f"resolve_divergence() before entries resume")
                return report

            report.ready = True
            report.ready_reason = "startup validation complete"
            return report
    except InitBudgetExhausted as e:
        return _abort_budget(e)
    except Exception as e:
        log.exception("initialize_engine failed")
        report.error = _redact(e)
        report.ready = False
        report.ready_reason = _redact(
            f"initialization raised: {e}; next run retries")
        return report
