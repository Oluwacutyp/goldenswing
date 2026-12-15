"""Data-health gate: fail closed on stale or incomplete feed data.

The system is closed-bar-driven — intra-bar tick delays are irrelevant; only
missing CLOSED bars matter. This module answers one question per cycle: "is
the bar data fresh enough to trade on?" If not, the live loop must SKIP the
entire cycle: no tier evaluation, no monitor logging, no new entries. Open
positions are untouched (broker-held stops).

This is NOT a monitor Status (NOMINAL/WATCH/DEGRADED/HALT) — those describe
strategy health. Data health is a pipeline precondition. Conflating them
would corrupt recovery logic (e.g., a feed outage must not start the 7-day
HALT recovery clock).

Monitor interaction: skipped cycles write no lines to checks.jsonl, so
_sustained_degraded()'s window counter pauses naturally — neither advancing
(false HALT) nor resetting (amnesty for a degrading strategy).
"""
import json
import math
import numbers
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

H4_SECONDS = 4 * 3600
H4_TOLERANCE = timedelta(minutes=30)   # normal broker feed delay after close
D1_TOLERANCE = timedelta(hours=6)      # daily bar must arrive within 6h of its 17:00 ET close


@dataclass
class DataHealth:
    healthy: bool
    reason: str
    h4_gap_bars: int = 0      # expected H4 closes missing
    d1_stale: bool = False

    def __bool__(self) -> bool:
        # Only a real True is healthy: "false"/1/junk shapes
        # are truthy and would end a gap on fabricated health.
        return self.healthy is True


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(
        tzinfo=timezone.utc)


def _close_or_none(value, now: datetime,
                   max_future: timedelta) -> datetime | None:
    """Normalize a latest-close stamp; degenerate = missing.

    Naive is UTC (the feed convention), ISO strings parse.
    NaT/None/garbage/ancient stamps are missing bars, never
    fresh ones.  A close beyond a small clock skew in the
    future is a forming/corrupt bar, not a closed one
    (feed4c: +3h H4 / +12h D1 closes read fresh and masked a
    missing bar behind a poisoned cursor)."""
    if value is None:
        return None
    try:
        if isinstance(value, str):
            if ":" not in value:
                return None  # date-only: midnight is a guess
            value = datetime.fromisoformat(
                value.replace("Z", "+00:00"))
        # pandas NaT and friends: NaT != NaT, and it carries no
        # usable tzinfo arithmetic.
        if value != value:  # noqa: PLR0124 — NaT self-inequality
            return None
        # astimezone inside the try: an evil tzinfo whose
        # utcoffset raises crashed the health check (data4b).
        ts = _aware(value).astimezone(timezone.utc)
    except Exception:  # noqa: BLE001 — degenerate stamp = missing
        return None
    if ts.year < 2000 or ts - now > max_future:
        return None
    return ts


def _parse_now(value) -> datetime | None:
    """A provided ``now`` as an aware UTC instant, or None when
    degenerate (garbage/NaT/numeric/ancient/far-future).  A
    year-9999 ``now`` with year-9999 closes read "feed fresh"
    with h4_gap_bars=0 fabricated; a live health reading's
    clock is never a year away from the wall."""
    if value is None or isinstance(value, bool):
        return None
    try:
        if isinstance(value, str):
            if ":" not in value:
                return None
            value = datetime.fromisoformat(
                value.replace("Z", "+00:00"))
        if value != value:  # noqa: PLR0124 — NaT self-inequality
            return None
        ts = _aware(value).astimezone(timezone.utc)
    except Exception:  # noqa: BLE001 — degenerate = absent
        return None
    wall = datetime.now(timezone.utc)
    # A reading's clock is never days ahead of the wall
    # (feed4c: wall+365d with matching closes read fresh).
    # Two weeks of slack keeps explicit near-future readings
    # (holiday rehearsals) honest without admitting a fake era.
    if ts.year < 2000 or ts > wall + timedelta(days=14):
        return None
    return ts


def _now_or_wall(value) -> datetime:
    """A reading's ``now``: degenerate falls back to the wall
    clock, never crashes (gap tracking must keep running)."""
    return _parse_now(value) or datetime.now(timezone.utc)


def _stamp_or_none(value) -> datetime | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        if isinstance(value, str):
            if ":" not in value:
                return None
            value = datetime.fromisoformat(
                value.replace("Z", "+00:00"))
        if value != value:  # noqa: PLR0124 — NaT self-inequality
            return None
        ts = _aware(value).astimezone(timezone.utc)
    except Exception:  # noqa: BLE001 — degenerate = absent
        return None
    return ts if 2000 <= ts.year <= 2100 else None


def _floor_4h(ts: datetime) -> datetime:
    """Latest H4 close boundary at or before ``ts``.

    Broker H4 bars open on server time (00/04/.../20), which
    is 17:00/21:00/01:00/... ET all year — closes on the same
    ET grid.  The old UTC-epoch floor (00/04/08Z) coincides
    only in summer; in winter it invented a missing H4 bar
    every day from 30 minutes past each UTC boundary
    (dayroll lane 2026-12-13)."""
    from zoneinfo import ZoneInfo
    ny = ts.astimezone(ZoneInfo("America/New_York"))
    anchor = ny.replace(hour=17, minute=0, second=0,
                        microsecond=0)
    if anchor > ny:
        anchor -= timedelta(days=1)
    steps = int((ny - anchor).total_seconds()) // H4_SECONDS
    return (anchor + timedelta(seconds=steps * H4_SECONDS)
            ).astimezone(timezone.utc)


def check_data_health(latest_h4_close: datetime | None,
                      latest_d1_close: datetime | None,
                      now: datetime | None = None) -> DataHealth:
    """Validate bar freshness. All timestamps UTC.

    latest_h4_close: close time of the newest H4 bar we hold (None = none).
    latest_d1_close: close time of the newest D1 bar we hold (None = none).
    """
    if now is None:
        now = datetime.now(timezone.utc)
    else:
        parsed_now = _parse_now(now)
        if parsed_now is None:
            # Honest unknown, never a fabricated fresh/gap read
            # off a clock that cannot be the wall clock.
            return DataHealth(
                False,
                "data health unknown: now unreadable "
                f"({type(now).__name__})",
                h4_gap_bars=0, d1_stale=True)
        now = parsed_now
    latest_h4_close = _close_or_none(
        latest_h4_close, now, timedelta(minutes=30))
    latest_d1_close = _close_or_none(
        latest_d1_close, now, timedelta(minutes=30))
    # Calendar-closed is not a feed gap (2026-12-12 feed lane):
    # over the weekend / daily break no new H4/D1 bars exist, so
    # freshness is judged as of the last market close (17:00 ET),
    # not as of wall-clock now — otherwise every Saturday reads
    # as a multi-bar outage and escalation clocks run on air.
    from .market_hours import last_market_close, xauusd_market_open
    if not xauusd_market_open(now):
        # Last REAL close (Fri 17:00 ET weekend, Thu 17:00
        # before Good Friday, Dec 24 14:00 before Christmas).
        # The old same-day-17:00 walk stopped on phantom
        # holiday closes and invented multi-bar gaps.
        close = last_market_close(now)
        if close is not None:
            now = close

    # --- H4: every completed 4h window must have its bar ---
    expected_h4 = _floor_4h(now)  # last completed window closed here
    # Judge the older expected bar ALWAYS (feed4c): inside the
    # tolerance window the newest bar may legitimately lag, but
    # the bar before it is long overdue — tolerance masked a
    # 30d gap 10 minutes past a boundary, and the weekend
    # rewind masked a missing Friday all weekend.
    overdue_h4 = (expected_h4 if now - expected_h4 >= H4_TOLERANCE
                  else expected_h4 - timedelta(hours=4))
    h4_gap = 0
    if latest_h4_close is None or latest_h4_close < overdue_h4:
        have = latest_h4_close or overdue_h4 - timedelta(hours=4)
        h4_gap = max(1, round(
            (overdue_h4 - have).total_seconds() / H4_SECONDS))

    # --- D1: the last session's bar must exist within
    # tolerance of its 17:00 ET close.  The old 00:00Z
    # expectation read stale every weekday daytime (the real
    # D1 close is 22:00Z winter / 21:00Z summer, so the newest
    # closed D1 always predates today's UTC midnight) and all
    # Monday (dayroll lane 2026-12-13).
    d1_stale = False
    expected_d1 = last_market_close(now - D1_TOLERANCE)
    if expected_d1 is not None and (
            latest_d1_close is None
            or latest_d1_close < expected_d1):
        d1_stale = True

    if h4_gap:
        return DataHealth(False, f"H4 feed gap: {h4_gap} expected bar(s) missing",
                          h4_gap_bars=h4_gap, d1_stale=d1_stale)
    if d1_stale:
        return DataHealth(False, "D1 feed stale: latest daily close overdue",
                          d1_stale=True)
    return DataHealth(True, "feed fresh")


# ---------------------------------------------------------------------------
# Staleness escalation policy.
#
# The maximum allowable stale duration is POSITION-AWARE, not a single number:
#
#   FLAT (no open positions): indefinite skipping is safe. Nothing is at
#     risk, so there is nothing to protect. Ops alert at 48h anyway — a gap
#     that long usually means feed misconfiguration (wrong symbols, changed
#     bar times, dead credentials), not a transient outage.
#
#   HOLDING POSITIONS: 24h maximum. Rationale: 24h = 6 H4 bars = 1 full D1
#     bar. Beyond 24h blind, an entire daily regime reassessment (the T1 gate
#     that authorized the position) has been missed. The broker-held stops
#     still bound the loss, but the trade thesis can no longer be monitored.
#
# The intervention is ALERTING + RECONCILIATION, never blind trading:
#   - Alert the operator (Telegram): gap duration, open heat, last bar times.
#   - Do NOT auto-flatten: liquidating without prices is panic, not
#     fail-closed. The stops already bound the risk.
#   - On recovery: backfill missing bars in order, re-run T1/T2 on fresh
#     data, reconcile journal against broker positions.
# Each threshold fires ONCE per gap (no alert spam every cycle).
# ---------------------------------------------------------------------------

MAX_STALE_WITH_POSITIONS = timedelta(hours=24)
MAX_STALE_FLAT = timedelta(hours=48)


@dataclass
class GapEvent:
    kind: str  # "started" | "escalated" | "ended"
    started_at: str
    ended_at: str | None
    duration: timedelta
    h4_gap_bars: int
    heat_at_start_pct: float
    reason: str


#: Cap for a reported missing-bar count: a forged 10**400 in
#: gap_state.json crashed GapTracker init (float overflow)
#: before quarantine could run.
MAX_GAP_BARS = 100000


def _heat_or_holding(value) -> float:
    """Heat at gap start.  Unknown/degenerate heat assumes
    HOLDING (1.0): NaN heat compared False against > 0 and
    silently stretched the escalation threshold 24h -> 48h.
    Exact numerics only — "0" string heat read flat, and
    float(10**400) raised OverflowError."""
    if isinstance(value, bool) \
            or not isinstance(value, numbers.Real):
        return 1.0
    try:
        v = float(value)
    except (OverflowError, ValueError):
        return 1.0
    return min(v, 10000.0) if math.isfinite(v) and v >= 0 else 1.0


def _gap_bars(value) -> int:
    if isinstance(value, bool) \
            or not isinstance(value, numbers.Real):
        return 0
    try:
        v = float(value)
    except (OverflowError, ValueError):
        return MAX_GAP_BARS  # absurd magnitude = a real, huge gap
    # int(inf) raises OverflowError; NaN/inf bars are absent.
    if not math.isfinite(v):
        return 0
    return max(0, min(int(v), MAX_GAP_BARS))


def _valid_gap_state(raw) -> dict | None:
    """Total validation of the persisted gap state.  A partial
    open_gap is repaired field-by-field (the gap itself is
    real); a non-dict / unparseable-start shape is corrupt."""
    if not isinstance(raw, dict):
        return None
    gap = raw.get("open_gap")
    if gap is None:
        return {"open_gap": None}
    if not isinstance(gap, dict):
        return None
    raw_started = gap.get("started_at")
    if not isinstance(raw_started, str) or ":" not in raw_started:
        return None
    try:
        started = _aware(datetime.fromisoformat(
            raw_started.replace("Z", "+00:00")))
    except Exception:  # noqa: BLE001 — unparseable start = corrupt
        return None
    if not 2000 <= started.year <= 2100:
        # Year-0001 start read as a 739963-day gap; quarantine.
        return None
    return {"open_gap": {
        "started_at": started.isoformat(),
        "h4_gap_bars": _gap_bars(gap.get("h4_gap_bars")),
        "heat_at_start_pct": _heat_or_holding(
            gap.get("heat_at_start_pct")),
        # Only a real True already alerted: "false" is
        # truthy and would silence the escalation forever.
        "alerted": gap.get("alerted") is True,
    }}


class GapTracker:
    """Tracks feed gaps across cycles; fires position-aware escalations."""

    def __init__(self, state_dir: str):
        # A state_dir that is a file (or junk) raised
        # FileExistsError/TypeError and killed the cycle.
        # Degrade to in-memory tracking, named on the tracker:
        # escalation still fires this process, persistence is
        # honestly absent rather than pretended.
        self.disabled = False
        self.state_error: str | None = None
        if not isinstance(state_dir, (str, Path)) \
                or not str(state_dir):
            self.disabled = True
            self.state_error = f"state_dir unreadable: {state_dir!r}"
            state_dir = "."
        self.state_dir = str(state_dir)
        self.gap_path = os.path.join(self.state_dir,
                                     "data_gaps.jsonl")
        self.state_path = os.path.join(self.state_dir,
                                       "gap_state.json")
        if not self.disabled:
            try:
                os.makedirs(self.state_dir, exist_ok=True)
                if not os.path.isdir(self.state_dir):
                    raise NotADirectoryError(self.state_dir)
            except OSError as exc:
                self.disabled = True
                self.state_error = f"state_dir unusable: {exc}"
        self._state = {"open_gap": None} if self.disabled \
            else self._load()
        if not self.disabled and not os.path.exists(self.state_path):
            # Persist the initial state: the sidecar's presence is
            # the record that gap tracking is armed — a healthy
            # first run must not leave "no file" ambiguous with
            # "tracking never ran".
            self._save()

    def _load(self) -> dict:
        if os.path.exists(self.state_path):
            try:
                if not os.path.isfile(self.state_path) \
                        or os.path.getsize(self.state_path) \
                        > 1_000_000:
                    raise OSError("gap state not a sane file")
                with open(self.state_path, encoding="utf-8-sig") as f:
                    raw = json.load(f)
            except (json.JSONDecodeError, ValueError, OSError):
                raw = None
            state = _valid_gap_state(raw)
            if state is not None:
                return state
            # Corrupt/type-poisoned sidecar: quarantine the
            # evidence, start clean — never crash the cycle,
            # never silently trust nonsense shapes.
            try:
                if os.path.isfile(self.state_path) and \
                        os.path.getsize(self.state_path) <= 1_000_000:
                    from ..state_io import quarantine
                    quarantine(self.state_path)
                else:
                    # Never move a directory / huge file that
                    # happens to sit at the sidecar path.
                    self.state_error = (
                        "gap state path is not a sane file — "
                        "left in place, tracking in memory")
            except Exception as exc:  # noqa: BLE001
                self.state_error = f"quarantine failed: {exc}"
        return {"open_gap": None}

    def _save(self):
        if self.disabled:
            return
        try:
            from ..state_io import atomic_write_json
            atomic_write_json(self.state_path, self._state)
        except Exception as exc:  # noqa: BLE001 — never crash cycle
            self.state_error = f"gap state save failed: {exc}"

    def _log(self, event: GapEvent):
        if self.disabled:
            return
        try:
            self._log_inner(event)
        except Exception as exc:  # noqa: BLE001 — never crash cycle
            self.state_error = f"gap log failed: {exc}"

    def _log_inner(self, event: GapEvent):
        from ..state_io import append_jsonl
        append_jsonl(self.gap_path, {
            "kind": event.kind, "started_at": event.started_at,
            "ended_at": event.ended_at,
            "duration_s": event.duration.total_seconds(),
            "h4_gap_bars": event.h4_gap_bars,
            "heat_at_start_pct": event.heat_at_start_pct,
            "reason": event.reason,
        }, fsync=True)

    def update(self, health: DataHealth, now: datetime,
               current_heat_pct: float,
               started_at: datetime | None = None) -> GapEvent | None:
        """Call once per cycle with the freshness result.

        Returns a GapEvent when something noteworthy happens (gap started,
        escalation threshold crossed, gap ended), else None. Thresholds fire
        once per gap.

        started_at: backdate a newly-opened gap (startup path only). When the
        sidecars were lost during downtime, the feed's own staleness
        (health.h4_gap_bars) is the honest start estimate — better than
        pretending the gap began at restart, which would delay escalation.
        If the backdated start already exceeds the threshold, escalation
        fires on the first update, which is the correct fail-safe.
        """
        now = _now_or_wall(now)
        heat = _heat_or_holding(current_heat_pct)
        now_iso = now.isoformat()
        # Revalidate in-memory state (data4b audit): a corrupt
        # open_gap shape crashed update() on fromisoformat.
        validated = _valid_gap_state(
            self._state if isinstance(self._state, dict) else None)
        self._state = validated or {"open_gap": None}
        open_gap = self._state["open_gap"]
        # Degenerate health (None/junk/"false", or a property
        # that raises) is unhealthy unknown, never a
        # fabricated recovery and never a crashed cycle.
        def _field(name, default=None):
            try:
                return getattr(health, name, default)
            except Exception:  # noqa: BLE001 — raising property
                return default
        healthy = _field("healthy") is True
        try:
            reason = str(_field("reason", "") or "health unknown")
        except Exception:  # noqa: BLE001 — evil __str__
            reason = "health unknown"
        # One bounded line: a huge/newline reason forged rows
        # in the operator alert and bloated the gap log.
        reason = " ".join(reason.split())[:300] \
            or "health unknown"
        gap_bars = _gap_bars(_field("h4_gap_bars", 0))

        if healthy:
            if open_gap is None:
                return None
            # Gap ended: close it out.
            started = min(_aware(datetime.fromisoformat(
                open_gap["started_at"])), now)
            duration = max(timedelta(0), now - started)
            event = GapEvent(
                kind="ended", started_at=open_gap["started_at"],
                ended_at=now_iso, duration=duration,
                h4_gap_bars=open_gap["h4_gap_bars"],
                heat_at_start_pct=open_gap["heat_at_start_pct"],
                reason=(f"feed recovered after {duration}; "
                        f"backfill + reconcile before resuming entries"),
            )
            self._state["open_gap"] = None
            self._save()
            self._log(event)
            return event

        # Unhealthy: open or extend the gap.
        if open_gap is None:
            start = _stamp_or_none(started_at) or now
            start = min(start, now)  # future start = corrupt
            start_iso = start.isoformat()
            open_gap = {
                "started_at": start_iso,
                "h4_gap_bars": gap_bars,
                "heat_at_start_pct": heat,
                "alerted": False,
            }
            self._state["open_gap"] = open_gap
            self._save()
            event = GapEvent(
                kind="started", started_at=start_iso, ended_at=None,
                duration=now - start,
                h4_gap_bars=gap_bars,
                heat_at_start_pct=heat, reason=reason,
            )
            self._log(event)
            return event

        # Gap ongoing: check escalation (once per gap).
        started = _aware(datetime.fromisoformat(
            open_gap["started_at"]))
        if started > now:
            # Persisted future start (corrupt sidecar/clock
            # jump): clamp + persist, else duration reads 0
            # and escalation never fires.
            started = now
            open_gap["started_at"] = now_iso
        duration = max(timedelta(0), now - started)
        if open_gap["alerted"] and duration \
                < MAX_STALE_WITH_POSITIONS:
            # No legitimate escalation fires before the 24h
            # holding threshold; a persisted alerted=True on a
            # young gap is forged/corrupt and would silence
            # the escalation forever (config4b).
            open_gap["alerted"] = False
        # CURRENT heat decides: a position opened during the
        # gap engages the 24h holding threshold (heat frozen
        # at gap start never did, and the +49h alert claimed
        # "while flat" with positions open).  Unknown current
        # heat reads holding via _heat_or_holding.
        holding = heat > 0
        threshold = MAX_STALE_WITH_POSITIONS if holding else MAX_STALE_FLAT
        if not open_gap["alerted"] and duration >= threshold:
            open_gap["alerted"] = True
            self._save()
            why = ("24h blind with open positions: full D1 regime cycle missed"
                   if holding else
                   "48h stale while flat: likely feed misconfiguration")
            event = GapEvent(
                kind="escalated", started_at=open_gap["started_at"],
                ended_at=None, duration=duration,
                h4_gap_bars=gap_bars,
                heat_at_start_pct=open_gap["heat_at_start_pct"],
                reason=f"OPERATOR ALERT — {why}; "
                       f"do not auto-flatten (no prices = no trading)",
            )
            self._log(event)
            return event

        # Update the running gap bar count (informational).
        open_gap["h4_gap_bars"] = max(
            _gap_bars(open_gap["h4_gap_bars"]), gap_bars)
        self._save()
        return None

# ---------------------------------------------------------------------------
# Live-loop contract (for the paper/broker loop — the loop owns this sequence):
#
#   1. Fetch latest closed H4 + D1 bars WITH their close timestamps.
#   2. health = check_data_health(h4_ts, d1_ts, now)
#      event = gap_tracker.update(health, now, current_heat_pct)
#      if not health: SKIP cycle entirely (no tiers, no monitor.check(),
#                     no entries). If event and event.kind == "escalated":
#                     page operator. If event.kind == "ended": backfill missing
#                     bars from broker history, feed them through on_bar() IN
#                     ORDER, reconcile journal vs broker positions, then resume.
#   3. Normal path: run T1->T2->T3->T4, monitor, journal.
#
# Open positions are never touched by this gate. Their stops live at the
# broker; a feed gap does not cancel risk controls already in place.
# ---------------------------------------------------------------------------
