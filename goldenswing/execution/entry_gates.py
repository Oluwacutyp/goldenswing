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

import hashlib
import math
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone

from ..live.market_hours import _holiday_closed, _session_close, trading_day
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
    except Exception:  # noqa: BLE001 - hostile __float__
        return default
    return v if math.isfinite(v) and v >= 0 else default


_MISSING = object()


def _cfg_field(cfg, name):
    """Config field or _MISSING; a raising property is present-
    but-unreadable (None), never an AttributeError (size4c)."""
    try:
        return getattr(cfg, name, _MISSING)
    except Exception:  # noqa: BLE001 - unreadable config field
        return None


def _cap_value(value) -> int:
    """Trade-count cap: 0 = unlimited is the owner's explicit
    setting, so a fractional cap must never TRUNCATE to it —
    max_daily_trades=0.5/0.9 int()-truncated to 0 and silently
    disabled the cap (exec3).  A positive fractional cap rounds
    UP to the next whole trade (the nearest enforceable cap).
    A PRESENT but unreadable cap (NaN/inf/negative/bool/str)
    is not the owner's explicit 0: it fell back to unlimited
    and the cap silently vanished (size4c) — it now reads as
    the tightest enforceable cap, 1.  Only a missing field
    (object() config) keeps the unlimited default."""
    if value is _MISSING:
        return 0
    if isinstance(value, (bool, str, bytes)):
        return 1
    try:
        v = float(value)
    except Exception:  # noqa: BLE001 - unreadable cap
        return 1
    if not math.isfinite(v) or v < 0:
        return 1
    return math.ceil(v) if v > 0 else 0


def _cooldown_value(value, default: float,
                    unreadable: float) -> float:
    if value is _MISSING:
        return default
    v = _finite_nonneg(value, -1.0)
    return v if v >= 0 else unreadable


def _sanitize_config(cfg) -> EntryGateConfig:
    """Degenerate config falls back to defaults, never fail-open:
    a NaN cooldown/TTL/cap compared False everywhere and silently
    disabled the gate it was meant to enforce.  A non-config cfg
    (EntryGate(object())) reads as all-defaults via getattr,
    never an AttributeError in the order path (exec3)."""
    d = EntryGateConfig()
    _ttl_raw = _cfg_field(cfg, "fingerprint_ttl_sec")
    ttl = _finite_nonneg(
        None if _ttl_raw is _MISSING else _ttl_raw,
        d.fingerprint_ttl_sec)
    return EntryGateConfig(
        max_daily_trades=_cap_value(
            _cfg_field(cfg, "max_daily_trades")),
        max_hourly_trades=_cap_value(
            _cfg_field(cfg, "max_hourly_trades")),
        loss_cooldown_sec=_cooldown_value(
            _cfg_field(cfg, "loss_cooldown_sec"),
            d.loss_cooldown_sec, d.loss_cooldown_sec),
        # Present-but-unreadable win cooldown read as the 0s
        # default — immediate re-entry after a win (size4c);
        # unreadable takes the loss cooldown, the safe side.
        win_cooldown_sec=_cooldown_value(
            _cfg_field(cfg, "win_cooldown_sec"),
            d.win_cooldown_sec, d.loss_cooldown_sec),
        # TTL is retention hygiene: cap it so a huge finite TTL
        # cannot retain fingerprints (memory) forever.
        fingerprint_ttl_sec=min(ttl, 7 * 86400.0)
        if ttl > 0 else d.fingerprint_ttl_sec)


def _bounded_identity(text: str) -> str:
    if len(text) <= 1024:
        return text
    digest = hashlib.sha256(text.encode("utf-8", "replace"))
    return f"{text[:1000]}#{digest.hexdigest()[:16]}"


def _identity_key(value) -> str:
    """Setup/trigger identity as one canonical string on BOTH the
    record and check sides: record str()-coerced trigger_key=456
    to "456" while check looked up the raw int, so a type-mismatched
    re-fire bypassed dedup; an unhashable fingerprint/trigger
    raised TypeError (exec3).  Empty/None is identity-less ("").
    No truthiness test on the raw value (size4c: a hostile
    __bool__ raised into the order path), and stored identities
    are length-bounded with a digest suffix so distinct huge
    identities stay distinct without unbounded memory."""
    if value is None or (isinstance(value, str) and not value):
        return ""
    # Exec6c respelling: whitespace / zero-width / fullwidth
    # variants of one identity bypassed dedup, and 1.0 vs 1
    # vs "1" were three identities for one trigger.
    if isinstance(value, float) and math.isfinite(value) \
            and value == int(value) and abs(value) < 1e15:
        value = int(value)
    try:
        text = unicodedata.normalize("NFKC", str(value))
        text = "".join(c for c in text
                       if c not in "\u200b\u200c\u200d\ufeff")
        return _bounded_identity(text.strip())
    except Exception:  # noqa: BLE001 - unreadable identity
        return f"<unreadable:{type(value).__name__}>"


def _fingerprint_key(value) -> str:
    return _identity_key(value)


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
        self.cfg = _sanitize_config(
            cfg if cfg is not None else EntryGateConfig())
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
        # Monotonic guard (exec3): the latest clock read ever
        # seen.  A backward clock jump must never prune the
        # day/hour counts or fingerprints it already recorded —
        # jump forward past midnight, jump back, and the daily
        # cap was refunded.  Effective time never goes backward.
        self._max_seen: float | None = None

    def _effective_now(self, now: float) -> float:
        if self._max_seen is None or now > self._max_seen:
            self._max_seen = now
        return self._max_seen

    def _future_poison(self, now: float) -> bool:
        # Exec5: one far-future check (future tick / miscalibrated
        # server offset) advanced _max_seen forever, refunding
        # cap/cooldown/dedup for all real-time entries.  A clock
        # read beyond the injected wall clock + skew (broker
        # server offsets are hours, never days) is bad_clock and
        # must not advance monotonic state.
        try:
            wall = self._clock()
        except Exception:  # noqa: BLE001 - junk injected clock
            return False
        return _valid_now(wall) and now > wall + 48 * 3600

    def _record_now(self, now) -> float:
        # Exec5: record_open/close with a NaN clock silently
        # dropped the placement/loss — same trigger re-fired.
        # Fall back to last seen / wall clock so the record lands.
        if _valid_now(now) and not self._future_poison(now):
            return self._effective_now(now)
        if self._max_seen is not None:
            return self._max_seen
        try:
            wall = self._clock()
        except Exception:  # noqa: BLE001
            wall = None
        return self._effective_now(wall) if _valid_now(wall) else 0.0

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
        if not _valid_now(now) or self._future_poison(now):
            return False, "bad_clock"
        now = self._effective_now(now)
        # Re-sanitize at use: config mutated after construction
        # (frozen dataclass or not) must not re-open a gate.
        self.cfg = cfg = _sanitize_config(self.cfg)
        fingerprint = _fingerprint_key(fingerprint)
        setup_key = _identity_key(setup_key)
        trigger_key = _identity_key(trigger_key)
        day = _trading_day_key(now)
        hour = datetime.fromtimestamp(
            now, tz=timezone.utc).strftime("%Y-%m-%dT%H")
        self._sanitize_state()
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
                        and self._last_close_trigger_key \
                        and trigger_key != self._last_close_trigger_key:
                    revalidated = True
                else:
                    return False, "cooldown"
        # Identity-less legs (order4a, per the dedup contract):
        # an empty-trigger record guards the fingerprint alone
        # against an empty-trigger check, and vice versa an
        # empty-trigger check cannot prove a new event against
        # a recorded trigger — exact-pair lookup let that
        # re-fire.  Symmetrically for an empty fingerprint.
        # A NAMED check leg after an identity-less record is
        # identifiable as a new event and passes (the pinned
        # contract); two named legs must both match — a new
        # trigger at the same levels is a re-form.
        for (rec_fp, rec_trigger), seen in \
                self._fingerprints.items():
            if now - seen >= cfg.fingerprint_ttl_sec:
                continue
            fp_match = rec_fp == fingerprint or not fingerprint
            trigger_match = rec_trigger == trigger_key \
                or not trigger_key
            if fp_match and trigger_match:
                return False, "duplicate"
        return True, "revalidated" if revalidated else ""

    # ----------------------------------------------------------- record
    def record_open(self, now: float, fingerprint: str, *,
                    trigger_key: str = "") -> None:
        now = self._record_now(now)
        self.cfg = _sanitize_config(self.cfg)
        day = _trading_day_key(now)
        hour = datetime.fromtimestamp(
            now, tz=timezone.utc).strftime("%Y-%m-%dT%H")
        self._sanitize_state()
        self._prune(now, day, hour)
        self._day_counts[day] = self._day_counts.get(day, 0) + 1
        self._hour_counts[hour] = self._hour_counts.get(hour, 0) + 1
        self._fingerprints[(_fingerprint_key(fingerprint),
                            _identity_key(trigger_key))] = now

    def record_close(self, now: float, won: bool, *,
                     setup_key: str = "",
                     trigger_key: str = "") -> None:
        now = self._record_now(now)
        self._last_close_at = now
        # won is True ONLY: won="false"/NaN/1 read truthy and
        # took the win cooldown (0s) after a loss — immediate
        # re-entry (exec3).  Anything not exactly True is a loss
        # for cooldown purposes, the conservative side.
        self._last_close_won = won is True
        # Step 17: remember the closed trade's parent setup +
        # trigger identity — the next same-thesis claim is
        # validated against them.  (The parent's risk history
        # itself lives in RiskGuards/RiskPool and is never reset
        # by anything here.)
        self._last_close_setup_key = _identity_key(setup_key)
        self._last_close_trigger_key = _identity_key(trigger_key)

    # ------------------------------------------------------------ prune
    def _sanitize_state(self) -> None:
        """Mutated gate state reads fail-closed (exec6c): a
        negative/junk day count refunded the cap, a junk
        fingerprint stamp crashed or never expired, a junk
        last-close stamp crashed the cooldown read."""
        for name in ("_day_counts", "_hour_counts"):
            counts = getattr(self, name, None)
            if not isinstance(counts, dict):
                setattr(self, name, {})
                continue
            for key in list(counts):
                v = counts[key]
                if isinstance(v, bool) or not isinstance(v, int) \
                        or v < 0:
                    counts[key] = 10 ** 9  # cap reached, never refunded
        fps = getattr(self, "_fingerprints", None)
        if not isinstance(fps, dict):
            self._fingerprints = {}
        else:
            for key in list(fps):
                if not _valid_now(fps[key]):
                    # Unreadable stamp: keep the dedup record
                    # (never expires into a re-fire).
                    fps[key] = float("inf")
        if self._last_close_at is not None \
                and not _valid_now(self._last_close_at):
            self._last_close_at = self._max_seen
        self._last_close_won = self._last_close_won is True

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
        # Degenerate identity stays distinct (geo4b): every
        # junk shape collapsed to "invalid", so a NaN-geometry
        # setup and a string-geometry setup shared one
        # fingerprint and deduped against each other.  Numeric
        # junk keeps the pinned "invalid"; non-numeric shapes
        # carry their class (+ a digest for str/bytes values).
        if isinstance(v, bool):
            return "invalid:bool"
        if isinstance(v, (str, bytes)):
            raw = v.encode("utf-8", "replace") \
                if isinstance(v, str) else v
            digest = hashlib.sha256(raw).hexdigest()[:8]
            return f"invalid:{type(v).__name__}:{digest}"
        if v is None:
            return "invalid:none"
        try:
            f = float(v)
        except OverflowError:
            return "invalid"  # numeric magnitude: pinned shape
        except Exception:  # noqa: BLE001 - hostile __float__
            return f"invalid:{type(v).__name__}"
        return f"{f:.3f}" if math.isfinite(f) \
            and 1e-4 <= f <= 1e7 else "invalid"

    def _pair(entry_v, inv_v) -> tuple[str, str]:
        # Epsilon geometry distinct (geo4b): entry 3700.004 /
        # stop 3699.996 (0.008 stop) and entry == stop both
        # rounded to 3700.00:3700.00 — one fingerprint for a
        # sub-cent stop and a zero stop.  When cent rounding
        # would erase a real difference, keep full precision.
        e_lvl, i_lvl = _lvl(entry_v), _lvl(inv_v)
        try:
            e_f, i_f = float(entry_v), float(inv_v)
        except Exception:  # noqa: BLE001 - hostile __float__
            return e_lvl, i_lvl
        if e_lvl != "invalid" and i_lvl != "invalid" \
                and e_f != i_f and f"{e_f:.3f}" == f"{i_f:.3f}":
            return repr(e_f), repr(i_f)
        return e_lvl, i_lvl
    # Exact int direction (size4c: a hostile __eq__ raised on
    # `direction in (1, -1)`; 1.0 read as BUY via ==).
    d = 0
    if not isinstance(direction, bool) \
            and not isinstance(direction, float):
        try:
            import operator
            iv = int(operator.index(direction))
            d = iv if iv in (1, -1) else 0
        except Exception:  # noqa: BLE001 - not an exact int
            d = 0
    # Exec6c: respelled playbook (case/whitespace/zero-width/
    # fullwidth) was a second fingerprint for one setup.
    _name = ""
    if isinstance(playbook, str):
        _name = unicodedata.normalize("NFKC", playbook)
        _name = "".join(c for c in _name
                        if c not in "\u200b\u200c\u200d\ufeff")
        _name = _name.strip().lower()
    name = _name if 0 < len(_name) <= 128 else "invalid"
    e_lvl, i_lvl = _pair(entry_ref, invalidation)
    return f"{name}:{d:+d}:{e_lvl}:{i_lvl}"


# ------------------------------------------------------------ session / friday
def session_multiplier(
        now: datetime,
        multipliers: dict[str, float] | None = None) -> float:
    """Size multiplier for the session ``now`` falls in (DST-aware
    session names from ``reader.session_timeframes``).  Unknown
    sessions default to 1.0 (no-op); a missing map entry never
    sizes above 1.0 or above the session default (size4c); a
    SUPPLIED-but-unreadable multiplier for a known session falls
    back to that session's default — junk for "off" previously
    read 1.0, oversizing against the 0.7 off-hours default
    (exec3)."""
    table = multipliers if isinstance(multipliers, dict) \
        else DEFAULT_SESSION_MULTIPLIERS
    if not isinstance(now, datetime):
        return 1.0  # unreadable clock: pinned no-op (exec2)
    try:
        session, _kz = session_of(now)
    except Exception:
        return 1.0
    fallback = DEFAULT_SESSION_MULTIPLIERS.get(session, 1.0)
    try:
        present = session in table
        raw_mult = table[session] if present else None
    except Exception:  # noqa: BLE001 - hostile mapping
        return min(fallback, 1.0)
    if not present:
        # Missing entry in a supplied map (size4c): read as the
        # 1.0 no-op even off-hours, oversizing against the 0.7
        # default.  Never above 1.0 on a missing entry, never
        # above the session default when that is tighter.
        return min(fallback, 1.0)
    if isinstance(raw_mult, (bool, str, bytes)):
        return fallback
    try:
        mult = float(raw_mult)
    except Exception:  # noqa: BLE001 - hostile __float__
        return fallback
    return min(mult, 2.0) if math.isfinite(mult) and mult >= 0 \
        else fallback


def is_friday_close(now: datetime,
                    close_hour: int = DEFAULT_FRIDAY_CLOSE_HOUR) -> bool:
    """Late-session cutoff — no new base entries into a close
    the position would have to hold over.  Naive datetimes are
    UTC (repo convention).

    The ordinary case is Friday at/after ``close_hour``
    America/New_York (15:00 ET, two hours before the 17:00 ET
    weekly close).  Holiday early closes consult the market
    calendar's session close (``live.market_hours`` — feed4
    lane): on an early-close day (Dec 24 14:00, July observed
    13:00, Thanksgiving 15:00) the two-hour buffer runs from
    that close, whatever the weekday; a no-session Friday
    (Good Friday, Christmas) is closed all day; and the eve of
    a no-session Friday (Good Friday eve, Dec 31 into a Friday
    New Year) takes the Friday cutoff.  But the 18:00 ET reopen
    on a Mon-Thu holiday (New Year / Christmas) or Thanksgiving
    starts the NEXT session — entries then are not holding over
    that close, so the calendar-date cutoff must not refuse the
    whole reopened evening (battery30: Jan 1 21:42 ET refused).
    A degenerate clock fails CLOSED (True) — base read it False
    and let entries flow on garbage time."""
    try:
        from zoneinfo import ZoneInfo
        if not isinstance(now, datetime):
            return True
        ts = now if now.tzinfo is not None \
            else now.replace(tzinfo=timezone.utc)
        ts = ts.astimezone(ZoneInfo("America/New_York"))
    except Exception:  # noqa: BLE001 — degenerate clock, closed
        return True
    try:
        hour = close_hour if isinstance(close_hour, int) \
            and not isinstance(close_hour, bool) \
            and 0 <= close_hour <= 23 \
            else DEFAULT_FRIDAY_CLOSE_HOUR
    except Exception:  # noqa: BLE001 - hostile int subclass
        hour = DEFAULT_FRIDAY_CLOSE_HOUR
    from datetime import time as _time, timedelta as _td
    day = ts.date()
    try:
        session_close = _session_close(day)
        tomorrow_close = _session_close(day + _td(days=1))
    except Exception:  # noqa: BLE001 — calendar unreadable, closed
        return True
    if ts.weekday() < 4 and ts.time() >= _time(18, 0) \
            and not _holiday_closed(ts) \
            and (session_close is None
                 or session_close < _time(17, 0)):
        # 18:00 ET reopen after a Mon-Thu no-session / early-
        # close holiday (Jan 1, Dec 25, Thanksgiving): this is
        # the NEXT session's open, not a hold over today's
        # close.  No-reopen eves (Dec 24, July observed, Good
        # Friday eve, Dec 31) stay _holiday_closed and refuse;
        # Friday evening is the weekend, never a reopen.
        return False
    if session_close is None:
        # No session today: a weekday holiday (Good Friday /
        # Christmas / New Year) is closed all day; a weekend
        # is the market-open gate's business, not this one's.
        return day.weekday() < 5
    cutoff = None
    if day.weekday() == 4:
        cutoff = hour
    if session_close < _time(17, 0):
        # Early close: buffer two hours before THAT close
        # (Dec 24: 12:00 ET; July observed: 11:00 ET), and
        # never later than the configured Friday cutoff.
        early = session_close.hour - 2
        cutoff = min(hour, early) if cutoff is None \
            else min(cutoff, early)
    if tomorrow_close is None and (day + _td(days=1)).weekday() == 4:
        # Eve of a no-session Friday: tonight's close is the
        # weekly close in effect.
        cutoff = hour if cutoff is None else min(cutoff, hour)
    if cutoff is None:
        return False
    return ts.hour >= cutoff
