"""Entry gates for the live order path (base orders only).

- Trade-count caps (per NY trading day / hour — the daily cap
  rolls at the 18:00 ET open, never at UTC midnight mid-session),
- cooldowns after a close (per outcome),
- fingerprint dedup (the same trigger event cannot place twice).

State is in-memory per process run: a restart resets the counts,
the cooldown, and the fingerprint set.  That is the documented
trade-off for a gate that must never block startup on a corrupt
state file — the journal remains the durable record; these gates
pace entries, they do not reconstruct history.

Also in this module (same order path, same pure-function shape):
:func:`session_multiplier` (Feature 5) and :func:`is_friday_close`
(Feature 5) — pure time helpers, wired in their own commit.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

from ..live.market_hours import trading_day
from ..reader.session_timeframes import session_of

#: Session size multipliers (owner's session_multipliers mapped onto
#: the engine's DST-aware session names — ASIAN_LONDON has no engine
#: equivalent, it is a boundary point, not a bucket, so it is dropped).
DEFAULT_SESSION_MULTIPLIERS: dict[str, float] = {
    "asia": 0.8,
    "london": 1.0,
    "overlap": 1.2,   # LONDON_NY
    "newyork": 1.1,   # NY
    "off": 0.7,       # NY_CLOSE
    "unknown": 1.0,
}
#: Friday late-close hour, America/New_York wall clock — no new
#: base entries at/after this.  15:00 ET is 20:00Z in winter (the
#: owner's original fixed-UTC cutoff, two hours before the 17:00 ET
#: weekly close) and 19:00Z in summer, so the two-hour buffer holds
#: year-round instead of shrinking to one hour under EDT.
DEFAULT_FRIDAY_CLOSE_HOUR = 15


@dataclass(frozen=True)
class EntryGateConfig:
    max_daily_trades: int = 0   # 0 = unlimited (owner's default)
    max_hourly_trades: int = 0  # 0 = unlimited (owner's default)
    loss_cooldown_sec: float = 300.0  # owner's 300s
    win_cooldown_sec: float = 0.0
    # Retention window for placed-order (setup, trigger) records —
    # memory hygiene only.  It is NOT a refusal window: a setup
    # that re-forms under a NEW trigger trades again inside it
    # (survey finding 1.9 — the old fingerprint TTL refused that
    # re-form as a "duplicate").
    fingerprint_ttl_sec: float = 3600.0


def _finite_nonneg(value, default: float) -> float:
    if isinstance(value, (bool, str, bytes)):
        return default
    try:
        v = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return v if math.isfinite(v) and v >= 0 else default


def _sanitize_config(cfg: EntryGateConfig) -> EntryGateConfig:
    """Degenerate config falls back to defaults, never fail-open:
    a NaN cooldown/TTL/cap compared False everywhere and silently
    disabled the gate it was meant to enforce."""
    d = EntryGateConfig()
    ttl = _finite_nonneg(cfg.fingerprint_ttl_sec,
                         d.fingerprint_ttl_sec)
    return EntryGateConfig(
        max_daily_trades=int(_finite_nonneg(
            cfg.max_daily_trades, d.max_daily_trades)),
        max_hourly_trades=int(_finite_nonneg(
            cfg.max_hourly_trades, d.max_hourly_trades)),
        loss_cooldown_sec=_finite_nonneg(
            cfg.loss_cooldown_sec, d.loss_cooldown_sec),
        win_cooldown_sec=_finite_nonneg(
            cfg.win_cooldown_sec, d.win_cooldown_sec),
        fingerprint_ttl_sec=ttl if ttl > 0 else d.fingerprint_ttl_sec)


def _trading_day_key(now: float) -> str:
    """Daily-cap bucket: the NY trading day ``now`` belongs to.

    UTC midnight falls mid-session (one hour after the Sunday
    open in winter), so a UTC-date bucket refunded the daily
    cap mid-trading-day and split Sunday evening across two
    buckets (dayroll lane 2026-12-13 — the risk guard's halt
    had the same shape, monday2 lane).  A degenerate epoch
    (out of datetime range) reads as its own bucket, never a
    guessed day shared with real trades."""
    try:
        day = trading_day(
            datetime.fromtimestamp(now, tz=timezone.utc))
    except (OverflowError, OSError, ValueError):
        day = None
    return day.isoformat() if day is not None else f"bad:{now!r}"


def _valid_now(now) -> bool:
    # bool is not a clock; a finite-but-absurd epoch (1e308)
    # crashed datetime.fromtimestamp in check/record — the
    # gate's clock must be a real, representable instant.
    if isinstance(now, bool) or not isinstance(now, (int, float)):
        return False
    try:
        if not math.isfinite(now):
            return False
        datetime.fromtimestamp(now, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return False
    return True


class EntryGate:
    """Pacing gate for new base entries.  Clock-injectable."""

    def __init__(self, cfg: EntryGateConfig | None = None, *,
                 clock=None):
        self.cfg = _sanitize_config(cfg or EntryGateConfig())
        self._clock = clock or time.time
        self._day_counts: dict[str, int] = {}
        self._hour_counts: dict[str, int] = {}
        self._last_close_at: float | None = None
        self._last_close_won: bool = False
        # Step 17 (rulings 2026-10-30 §5): WHICH setup closed and
        # on which trigger — the identity the flat cooldown used
        # to throw away.  A same-thesis revalidation claim is
        # checked against these.
        self._last_close_setup_key: str = ""
        self._last_close_trigger_key: str = ""
        # Placed orders, keyed by (setup fingerprint, trigger
        # event): the dedup guards the EVENT, not the levels.  A
        # record with an empty trigger is an identity-less
        # placement — it guards the fingerprint alone.
        self._fingerprints: dict[tuple[str, str], float] = {}

    # ------------------------------------------------------------ check
    def check_new_entry(self, now: float, fingerprint: str, *,
                        setup_key: str = "",
                        trigger_key: str = "",
                        ) -> tuple[bool, str]:
        """(ok, reason) — reason is "" when ok, else the gate name.

        Step 17: when the flat cooldown would refuse, a
        same-thesis REVALIDATION claim lifts it — the caller
        presents the candidate's parent setup identity
        (``setup_key``) and its own trigger-event identity
        (``trigger_key``); the lift requires the setup to be the
        one whose trade just closed and the trigger to be a NEW
        event (a re-fire of the same trigger keeps the closed
        trade's trigger_key and stays refused).  A lifted check
        returns (True, "revalidated") so the caller can journal
        the lift; caps are never lifted.  The fingerprint dedup
        is per trigger event: it refuses only the same event
        re-firing — a NEW trigger at the same levels is a re-form
        (a second trade), never a duplicate, so the dedup never
        vetoes a revalidation claim (survey finding 1.9)."""
        if not _valid_now(now):
            return False, "bad_clock"
        cfg = self.cfg
        day = _trading_day_key(now)
        hour = datetime.fromtimestamp(
            now, tz=timezone.utc).strftime("%Y-%m-%dT%H")
        self._prune(now, day, hour)
        if cfg.max_daily_trades > 0 and \
                self._day_counts.get(day, 0) >= cfg.max_daily_trades:
            return False, "cap_daily"
        if cfg.max_hourly_trades > 0 and \
                self._hour_counts.get(hour, 0) >= cfg.max_hourly_trades:
            return False, "cap_hourly"
        revalidated = False
        if self._last_close_at is not None:
            cd = cfg.win_cooldown_sec if self._last_close_won \
                else cfg.loss_cooldown_sec
            if cd > 0 and now - self._last_close_at < cd:
                if setup_key and trigger_key \
                        and setup_key == self._last_close_setup_key \
                        and trigger_key != self._last_close_trigger_key:
                    revalidated = True
                else:
                    return False, "cooldown"
        seen = self._fingerprints.get((fingerprint, trigger_key))
        if seen is not None and now - seen < cfg.fingerprint_ttl_sec:
            return False, "duplicate"
        return True, "revalidated" if revalidated else ""

    # ----------------------------------------------------------- record
    def record_open(self, now: float, fingerprint: str, *,
                    trigger_key: str = "") -> None:
        if not _valid_now(now):
            return
        day = _trading_day_key(now)
        hour = datetime.fromtimestamp(
            now, tz=timezone.utc).strftime("%Y-%m-%dT%H")
        self._prune(now, day, hour)
        self._day_counts[day] = self._day_counts.get(day, 0) + 1
        self._hour_counts[hour] = self._hour_counts.get(hour, 0) + 1
        self._fingerprints[(fingerprint,
                            str(trigger_key or ""))] = now

    def record_close(self, now: float, won: bool, *,
                     setup_key: str = "",
                     trigger_key: str = "") -> None:
        if not _valid_now(now):
            return
        self._last_close_at = now
        self._last_close_won = bool(won)
        # Step 17: remember the closed trade's parent setup +
        # trigger identity — the next same-thesis claim is
        # validated against them.  (The parent's risk history
        # itself lives in RiskGuards/RiskPool and is never reset
        # by anything here.)
        self._last_close_setup_key = str(setup_key or "")
        self._last_close_trigger_key = str(trigger_key or "")

    # ------------------------------------------------------------ prune
    def _prune(self, now: float, day: str, hour: str) -> None:
        for key in list(self._day_counts):
            if key != day:
                del self._day_counts[key]
        for key in list(self._hour_counts):
            if key != hour:
                del self._hour_counts[key]
        ttl = self.cfg.fingerprint_ttl_sec
        for key, seen in list(self._fingerprints.items()):
            if now - seen >= ttl:
                del self._fingerprints[key]


# ------------------------------------------------------------- fingerprint
def signal_fingerprint(playbook: str, direction: int, entry_ref: float,
                       invalidation: float) -> str:
    """Stable identity of a setup: same playbook + direction + levels
    (cent precision for XAUUSD).  The fingerprint names the SETUP,
    not the event — the trigger event is the caller's trigger_key,
    and the dedup keys on the pair: the same levels under a new
    trigger are a re-form, a second trade (survey finding 1.9)."""
    def _lvl(v) -> str:
        if isinstance(v, (bool, str, bytes)):
            return "invalid"
        try:
            f = float(v)
        except (TypeError, ValueError, OverflowError):
            return "invalid"
        return f"{f:.2f}" if math.isfinite(f) and f > 0 else "invalid"
    d = direction if direction in (1, -1) \
        and not isinstance(direction, bool) else 0
    return f"{playbook}:{d:+d}:{_lvl(entry_ref)}:{_lvl(invalidation)}"


# ------------------------------------------------------------ session / friday
def session_multiplier(
        now: datetime,
        multipliers: dict[str, float] | None = None) -> float:
    """Size multiplier for the session ``now`` falls in (DST-aware
    session names from ``reader.session_timeframes``).  Unknown
    sessions and missing map entries default to 1.0 (no-op)."""
    table = multipliers if isinstance(multipliers, dict) \
        else DEFAULT_SESSION_MULTIPLIERS
    try:
        session, _kz = session_of(now)
    except Exception:
        return 1.0
    raw_mult = table.get(session, 1.0)
    if isinstance(raw_mult, (bool, str, bytes)):
        return 1.0
    try:
        mult = float(raw_mult)
    except (TypeError, ValueError, OverflowError):
        return 1.0
    return min(mult, 2.0) if math.isfinite(mult) and mult >= 0 else 1.0


def is_friday_close(now: datetime,
                    close_hour: int = DEFAULT_FRIDAY_CLOSE_HOUR) -> bool:
    """Friday at/after ``close_hour`` America/New_York — no new
    base entries.  Naive datetimes are UTC (repo convention)."""
    try:
        from zoneinfo import ZoneInfo
        ts = now if now.tzinfo is not None \
            else now.replace(tzinfo=timezone.utc)
        ts = ts.astimezone(ZoneInfo("America/New_York"))
    except Exception:
        return False
    hour = close_hour if isinstance(close_hour, int) \
        and not isinstance(close_hour, bool) \
        and 0 <= close_hour <= 23 else DEFAULT_FRIDAY_CLOSE_HOUR
    return ts.weekday() == 4 and ts.hour >= hour
