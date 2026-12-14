"""News calendar + news-adaptive execution for the live engine.

The live engine previously had NO news awareness at all (the only
news-adjacent code was a spike detector in ``live/regime.py`` and
NFP-day flags in the GOD-CE backtest indicators — neither pauses
entries).  This module is the engine's single news source:

- :class:`NewsCalendar` fetches the ForexFactory this-week calendar
  (high-impact events only), caches it for 24h, and falls back to a
  synthetic NFP schedule (first Friday of the month, 13:30 UTC) when
  the fetch fails.  Only successful FETCHES are cached — a fallback
  result is never cached for a day (the owner's bot cached the
  fallback, which hides real events); retries are bounded to one
  attempt per NEWS_RETRY_SEC so a network outage cannot turn every
  tick/order-path read into a 10s blocking fetch.  A calendar whose
  every event is fully past is last week's calendar — stale, never
  served as current.
- :meth:`NewsCalendar.execution_state` is what the order path uses:
  inside a high-impact window ``[event-15m, event+45m]`` new entries
  are PAUSED (the owner's window); in the 90 minutes after a window
  ends, size blends back from the news multiplier to 1.0 (the
  owner's cooldown blend).  Management of already-open positions is
  never paused — the runner only consults this on the entry path.

Deliberate non-applications (structural, not oversight):

- The owner's bot also scales SL/TP by ATR multiples in news
  regimes.  This engine's SL/TP are STRUCTURAL (POI invalidation /
  liquidity pools) and R is measured on them — rescaling them by a
  news multiple would corrupt the measured R.  Only the size
  multiplier is applied.
- The owner's bot also has an ``order_mode`` per news regime
  (market / limit_snipe / smart).  This engine already picks the
  order type by setup (``select_order_type``) — a second
  order-mode system is not bolted on.
"""
from __future__ import annotations

import json
import math
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..finite import finite_or
from ..state_io import atomic_write_json

FF_CALENDAR_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"

#: Pause window around each high-impact event (owner's window).
NEWS_BEFORE_MIN = 15
NEWS_AFTER_MIN = 45
#: Cache TTL for a successful calendar fetch.
NEWS_CACHE_TTL_SEC = 86400
#: Minimum seconds between fetch attempts after a failed / empty /
#: stale fetch (bounded retry — never per-tick, never a day).
NEWS_RETRY_SEC = 900.0
#: Titles that make an event EXTREME.  ForexFactory's REAL
#: vocabulary (feed2 lane): the old list ("NFP", "Rate Decision")
#: never matched FF's "Non-Farm Employment Change" / "Federal
#: Funds Rate", so real NFP and every rate decision were never
#: extreme — pre-print securing and reaction never fired.
EXTREME_TITLES = ("NFP", "Non-Farm Employment Change", "CPI",
                  "FOMC", "Federal Funds Rate", "Rate Decision",
                  "Core CPI")
#: Currencies whose high-impact prints pause gold entries.
#: FF rows carry ``country`` (the currency); it was dropped, so
#: every currency's prints paused gold (~15-25/wk) and a GBP CPI
#: read EXTREME and shadowed the USD print.  Foreign prints are
#: context, never a pause.
PAUSE_COUNTRIES = frozenset({"USD"})


@dataclass(frozen=True)
class NewsEvent:
    title: str
    time: datetime  # aware, UTC
    impact: str = "high"
    country: str = "USD"


@dataclass(frozen=True)
class NewsExecution:
    paused: bool
    regime: str  # NORMAL | HIGH_VOL_NEWS | EXTREME_NEWS
    event_title: str | None = None


#: Word-boundary extreme matching: bare substring fired EXTREME
#: on "CPIndex", "Scpi" and "Rate Decisionx" (feed3 lane).
#: Boundaries are alphanumeric edges, so "CPI m/m", "Core CPI",
#: "FOMC Statement" and "Interest Rate Decision" still match,
#: while "Core PCE ..." / "Non-Farm Payroll" stay HIGH.
_EXTREME_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:"
    + "|".join(re.escape(key) for key in EXTREME_TITLES)
    + r")(?![A-Za-z0-9])",
    re.IGNORECASE)


def _is_extreme(title) -> bool:
    return isinstance(title, str) and bool(_EXTREME_RE.search(title))


def preprint_action(*, style_family: str, stop_distance: float,
                    event_range: float) -> str:
    """S5 pre-print position rule, pure form.  Into an EXTREME
    print: intraday exposure gets secured ("secure" — stop to
    breakeven or a trim, runner's config chooses); a SWING
    position whose structural stop already sits beyond 2x the
    event's typical range is EXEMPT (the print's range is inside
    its stop's noise budget — securing it would be theatre).
    Every outcome is journaled by the runner, exempt included.
    """
    # Degenerate geometry secures: inf stop vs inf range compared
    # exempt on base, and a corrupt read must never waive the rule.
    stop = finite_or(stop_distance, -1.0)
    rng = finite_or(event_range, -1.0)
    if style_family == "swing" and rng > 0 and stop >= 2.0 * rng:
        return "exempt"
    return "secure"


#: Sane epoch-seconds band (2000-01-01 .. 2100-01-01 UTC).  A
#: millisecond epoch lands far outside it and is absent, never
#: guessed at by dividing.
_EPOCH_LO = 946684800.0
_EPOCH_HI = 4102444800.0


def _parse_time(raw) -> datetime | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        # Epoch seconds from a non-FF fetcher: accepted only
        # inside the sane band (feed3 lane — dropped on base).
        # Range comparison first: math.isfinite(10**400) itself
        # raises OverflowError; nan/inf fail the band anyway.
        if not _EPOCH_LO <= raw <= _EPOCH_HI:
            return None
        return datetime.fromtimestamp(raw, tz=timezone.utc)
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not re.search(r"\d{2}:\d{2}", text):
        # A date-only string ("2026-12-15") fabricated a
        # midnight print; no time of day is absent data.
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        dt = dt.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError):
        return None
    # A calendar event outside a sane year band is corrupt data;
    # year-9999 arithmetic raised OverflowError in the window math.
    if not 2000 <= dt.year <= 2100:
        return None
    return dt


def _coerce_now(raw) -> datetime:
    """Any clock reading -> aware UTC datetime, never raises.
    Naive reads as UTC (the tick-clock convention); garbage reads
    as the wall clock (news is a real-time gate)."""
    if isinstance(raw, datetime) and 2000 <= raw.year <= 2100:
        try:
            if raw.tzinfo is None:
                return raw.replace(tzinfo=timezone.utc)
            return raw.astimezone(timezone.utc)
        except (ValueError, OverflowError):
            pass
    return datetime.now(timezone.utc)


def _clean_events(rows, now: datetime) -> list[NewsEvent]:
    """Validate raw calendar rows (fetch or disk cache) into
    high-impact events.  One bad row never poisons the rest
    (base: a single non-dict row discarded the whole fetch);
    low-impact rows never pause; duplicates collapse; events
    outside a sane horizon around ``now`` are corrupt/stale."""
    events: list[NewsEvent] = []
    seen: set = set()
    # Any iterable of rows (a generator fetcher silently yielded
    # an empty calendar on base), bounded so an endless stream
    # cannot hang the order path; a stream that dies mid-way
    # keeps the rows already read.  str/bytes/dict are wrong
    # shapes, never iterated as rows.
    if rows is None or isinstance(rows, (str, bytes, dict)):
        return events
    try:
        iterator = iter(rows)
    except TypeError:
        return events
    lo = now - timedelta(days=14)
    hi = now + timedelta(days=21)
    for _ in range(5000):
        try:
            item = next(iterator)
        except StopIteration:
            break
        except Exception:  # noqa: BLE001 — dead stream, keep rows
            break
        if not isinstance(item, dict):
            continue
        if str(item.get("impact", "")).strip().lower() != "high":
            continue
        when = _parse_time(item.get("date"))
        if when is None:
            when = _parse_time(item.get("time"))
        if when is None or not lo <= when <= hi:
            continue
        # Missing/garbage country is ABSENT, never defaulted to
        # USD: a foreign print with a dropped country paused
        # gold as if it were the USD print (feed3 lane).  Real
        # FF rows always carry country.
        country = item.get("country")
        if not isinstance(country, str) or not country.strip():
            continue
        country = country.strip().upper()
        if country not in PAUSE_COUNTRIES:
            continue
        title = item.get("title", "")
        title = title.strip() if isinstance(title, str) else ""
        key = (title.lower(), when)
        if key in seen:
            continue
        seen.add(key)
        events.append(NewsEvent(title=title, time=when,
                                impact="high", country=country))
    events.sort(key=lambda e: e.time)
    # Density sanity: a corrupt-but-fresh cache with hourly
    # high events paused entries ~always for 24h.  Real USD
    # high-impact density is a handful per day; cap per UTC day.
    # The cap NEVER evicts an extreme: 12 junk high rows earlier
    # in the day evicted the real CPI behind them and the print
    # read NORMAL (feed3 lane).  Extremes are retained first
    # (all of them — pausing is the fail-safe direction), then
    # non-extremes fill the day up to the cap.
    by_day: dict = {}
    for ev in events:
        by_day.setdefault(ev.time.date(), []).append(ev)
    capped: list[NewsEvent] = []
    for day_events in by_day.values():
        extreme = [e for e in day_events if _is_extreme(e.title)]
        rest = [e for e in day_events if not _is_extreme(e.title)]
        capped.extend(extreme)
        capped.extend(rest[:max(0, 12 - len(extreme))])
    capped.sort(key=lambda e: e.time)
    return capped


def _is_stale(events: list[NewsEvent], now: datetime) -> bool:
    """Every event fully past (pause window + reaction over):
    last week's calendar, however fresh its cache timestamp."""
    if not events:
        return True
    last_end = max(e.time for e in events) + timedelta(
        minutes=NEWS_AFTER_MIN + NewsCalendar.REACTION_MIN)
    return last_end < now


class NewsCalendar:
    """High-impact economic calendar with a news-regime view.

    ``fetcher`` is ``(url, timeout) -> parsed JSON`` (default: urllib)
    and ``clock`` is ``() -> aware datetime`` — both injectable so
    tests never touch the network or the wall clock.  Nothing here
    ever raises: a failed fetch / corrupt cache / bad row degrades
    to the NFP fallback.
    """

    def __init__(self, cache_path: str | Path | None = None, *,
                 cache_ttl_sec: float = NEWS_CACHE_TTL_SEC,
                 retry_sec: float = NEWS_RETRY_SEC,
                 fetcher=None, clock=None):
        self.cache_path = Path(cache_path) if cache_path else None
        # Degenerate TTL (nan/inf/negative/garbage) reads as the
        # default: nan made every age comparison False, so a stale
        # disk cache was served forever.
        ttl = finite_or(cache_ttl_sec, -1.0)
        self.cache_ttl_sec = ttl if ttl > 0 else NEWS_CACHE_TTL_SEC
        retry = finite_or(retry_sec, -1.0)
        self.retry_sec = retry if retry >= 0 else NEWS_RETRY_SEC
        self._fetcher = fetcher or self._default_fetch
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._cached: list[NewsEvent] | None = None
        self._cached_mono: float = 0.0
        self._last_attempt_mono: float = -math.inf
        self._lock = threading.RLock()

    def _now(self, now=None) -> datetime:
        if now is not None:
            return _coerce_now(now)
        try:
            return _coerce_now(self._clock())
        except Exception:  # noqa: BLE001 — a broken clock must
            # never raise into the order path; wall clock stands
            return datetime.now(timezone.utc)

    # ------------------------------------------------------------ events
    def events(self, now: datetime | None = None) -> list[NewsEvent]:
        """High-impact events (cached 24h; NFP fallback on failure)."""
        now = self._now(now)
        with self._lock:
            mono = time.monotonic()
            if self._cached is not None \
                    and mono - self._cached_mono < self.cache_ttl_sec \
                    and not _is_stale(self._cached, now):
                return list(self._cached)
            if mono - self._last_attempt_mono < self.retry_sec:
                # Bounded retry: serve what we have (possibly the
                # fallback) instead of hammering the network from
                # the tick/order path during an outage.
                if self._cached is not None \
                        and not _is_stale(self._cached, now):
                    return list(self._cached)
                return self._fallback_events(now)
            self._last_attempt_mono = mono
            loaded = self._load_cache(now)
            events, disk_age = loaded if loaded else (None, 0.0)
            if events is None:
                events = self._fetch(now)
                if events and not _is_stale(events, now):
                    self._save_cache(events)
            if events and not _is_stale(events, now):
                # Only real, current calendar data is cached — a
                # fallback / stale result is recomputed after the
                # bounded retry, never cached for a day.  A disk
                # cache's age carries into the in-memory TTL: a
                # 23h-old cache was served another 24h (47h).
                self._cached = list(events)
                self._cached_mono = mono - disk_age
                return list(events)
            # Fetch failed / calendar empty: serve the last known
            # calendar while it still holds future events — an
            # outage on CPI morning discarded the known CPI
            # pause (feed2 lane).  Fallback only when nothing
            # is known.
            if self._cached is not None \
                    and not _is_stale(self._cached, now):
                return list(self._cached)
            stale_disk = self._load_cache(now, allow_expired=True)
            if stale_disk and stale_disk[1] <= 3 * self.cache_ttl_sec \
                    and not _is_stale(stale_disk[0], now):
                self._cached = list(stale_disk[0])
                self._cached_mono = mono - self.cache_ttl_sec
                return list(self._cached)
            self._cached = None
            return self._fallback_events(now)

    def execution_state(
            self, now: datetime | None = None) -> NewsExecution:
        """Pause state for a new entry at ``now``.

        The pause is a GATE — news never sizes an order (the
        news size_mult and its cooldown blend are gone, survey
        finding 1.7).  Inside a high-impact window the answer is
        paused; outside it, open.
        """
        now = self._now(now)
        in_window: NewsEvent | None = None
        for ev in self.events(now):
            start = ev.time - timedelta(minutes=NEWS_BEFORE_MIN)
            end = ev.time + timedelta(minutes=NEWS_AFTER_MIN)
            # An extreme print inside the window outranks a minor
            # event whose window opened first.
            if start <= now <= end and (in_window is None or (
                    _is_extreme(ev.title)
                    and not _is_extreme(in_window.title))):
                in_window = ev
        if in_window is not None:
            regime = ("EXTREME_NEWS" if _is_extreme(in_window.title)
                      else "HIGH_VOL_NEWS")
            return NewsExecution(paused=True, regime=regime,
                                 event_title=in_window.title)
        return NewsExecution(paused=False, regime="NORMAL")

    # ------------------------------------------------- P3 doctrine (S5)
    #: Minutes after a red print's window closes during which the
    #: market is in the REACTION state (the desk trades the
    #: reaction — first displacement + held retracement — not the
    #: clock).
    REACTION_MIN = 30.0
    #: Pre-print doctrine lead: an event whose window opens
    #: within this many minutes triggers the pre-print position
    #: rule on open intraday exposure.
    PREPRINT_LEAD_MIN = 30.0

    def next_event(self, now: datetime | None = None
                   ) -> tuple[NewsEvent, float] | None:
        """The next event whose PAUSE WINDOW has not yet opened,
        with minutes until that window opens (negative once it
        has).  None when the calendar holds nothing ahead."""
        now = self._now(now)
        best: tuple[NewsEvent, float] | None = None
        for ev in self.events(now):
            start = ev.time - timedelta(minutes=NEWS_BEFORE_MIN)
            mins = (start - now).total_seconds() / 60.0
            if ev.time + timedelta(minutes=NEWS_AFTER_MIN) < now:
                continue  # fully past
            if best is None or mins < best[1]:
                best = (ev, mins)
        return best

    def next_extreme_event(self, now: datetime | None = None
                           ) -> tuple[NewsEvent, float] | None:
        """Like next_event, extreme titles only — a minor event
        whose window opens first must not mask the CPI/FOMC print
        behind it from the pre-print rule."""
        now = self._now(now)
        best: tuple[NewsEvent, float] | None = None
        for ev in self.events(now):
            if not _is_extreme(ev.title):
                continue
            start = ev.time - timedelta(minutes=NEWS_BEFORE_MIN)
            mins = (start - now).total_seconds() / 60.0
            if ev.time + timedelta(minutes=NEWS_AFTER_MIN) < now:
                continue
            # An extreme whose window opened >45m ago must not
            # mask the next print's pre-print lead (CPI 13:30 +
            # FOMC 14:20: FOMC surfaced 4m before its print).
            if mins < -45.0:
                continue
            if best is None or mins < best[1]:
                best = (ev, mins)
        return best

    def reaction_state(self, now: datetime | None = None
                       ) -> NewsEvent | None:
        """The event whose post-print REACTION window contains
        ``now`` (window closed within the last REACTION_MIN
        minutes), else None.  Only EXTREME titles open a reaction
        state — a minor print's aftermath is ordinary tape."""
        now = self._now(now)
        found: NewsEvent | None = None
        found_end: datetime | None = None
        for ev in self.events(now):
            if not _is_extreme(ev.title):
                continue
            end = ev.time + timedelta(minutes=NEWS_AFTER_MIN)
            if end <= now <= end + timedelta(
                    minutes=self.REACTION_MIN) and (
                    found_end is None or end > found_end):
                found, found_end = ev, end
        return found

    # ------------------------------------------------------------- fetch
    @staticmethod
    def _default_fetch(url: str, timeout: float):
        req = urllib.request.Request(url, headers={
            "User-Agent": "goldenswing-news/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _fetch(self, now: datetime) -> list[NewsEvent]:
        try:
            data = self._fetcher(FF_CALENDAR_URL, 10)
        except Exception:
            return []
        return _clean_events(data, now)

    def _fallback_events(self, now: datetime) -> list[NewsEvent]:
        """Synthetic NFP: first Friday, 08:30 ET (13:30 UTC winter,
        12:30 summer — fixed UTC paused an hour late all summer), next
        7 days (the owner's _generate_major fallback — CPI dates are
        not computable, so only NFP is synthesized)."""
        events: list[NewsEvent] = []
        from datetime import time as _time
        from zoneinfo import ZoneInfo
        et_zone = ZoneInfo("America/New_York")
        # Iterate ET dates, not UTC instants: adding days to a
        # UTC ``now`` and reading the weekday there minted NFP
        # on THURSDAY whenever now was Thu 00:00-05:00Z (the
        # ET date of that instant is still Wednesday, and
        # replace() landed on Thu 08:30 ET).
        first_et = now.astimezone(et_zone).date()
        for i in range(9):
            day = first_et + timedelta(days=i)
            if day.weekday() == 4 and day.day <= 7:
                when = datetime.combine(day, _time(8, 30),
                                        tzinfo=et_zone)
                events.append(NewsEvent(
                    title="NFP",
                    time=when.astimezone(timezone.utc),
                    impact="high"))
        return events

    # ------------------------------------------------------------- cache
    def _load_cache(self, now: datetime, *,
                    allow_expired: bool = False
                    ) -> tuple[list[NewsEvent], float] | None:
        if self.cache_path is None or not self.cache_path.exists():
            return None
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return None
            ts = data.get("ts")
            # bool is an int subclass; nan/inf/future timestamps
            # made the age comparison False forever on base, so a
            # poisoned cache was served as eternally fresh.
            if isinstance(ts, bool) or not isinstance(ts, (int, float)) \
                    or not math.isfinite(ts):
                return None
            age = time.time() - float(ts)
            if age < -300.0 or (age >= self.cache_ttl_sec
                                and not allow_expired):
                return None
            events = _clean_events(data.get("events"), now)
            return (events, max(age, 0.0)) if events else None
        except Exception:
            return None

    def _save_cache(self, events: list[NewsEvent]) -> None:
        if self.cache_path is None:
            return
        try:
            atomic_write_json(self.cache_path, {
                "ts": time.time(),
                "events": [{"title": e.title,
                            "time": e.time.isoformat(),
                            "impact": e.impact,
                            "country": e.country} for e in events],
            })
        except Exception:
            pass
