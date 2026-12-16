"""News calendar + news-adaptive execution for the live engine.

The live engine previously had NO news awareness at all (the only
news-adjacent code was a spike detector in ``live/regime.py`` and
NFP-day flags in the GOD-CE backtest indicators — neither pauses
entries).  This module is the engine's single news source:

- :class:`NewsCalendar` fetches the ForexFactory this-week calendar
  (high-impact events only), caches it for 24h, and falls back to a
  synthetic NFP schedule (first Friday of the month, 08:30 ET) when
  the fetch fails.  Only successful, COVERING fetches are cached —
  a fallback result is never cached for a day (the owner's bot
  cached the fallback, which hides real events); retries are
  bounded (floored, never per-tick) so a network outage cannot
  turn every tick/order-path read into a blocking fetch.  A
  calendar whose every event is fully past is last week's
  calendar — stale, never served as current.
- Coverage (feed4 lane): a partial / future-only /
  stale+future-junk payload is a FAILED fetch, not a calendar.
  Covering means the USD high-impact events sit inside the
  current week (no event older than ~8d or beyond ~8d, the last
  event no older than a day, the first no more than ~2d out) —
  or, for a full FF-shaped payload, the raw rows themselves span
  the week to its Friday end, which proves coverage even when
  the week's first USD print is days out.  Non-covering payloads
  are never cached in memory or on disk, and a poisoned disk
  cache is not served.
- Unknown is distinct from quiet (feed4 lane): when no covering
  calendar is known, ``execution_state`` reads regime
  ``UNKNOWN`` with ``degraded=True`` (``paused`` stays False —
  unknown is not a news window, and the compat fields keep their
  shape), the synthetic-NFP fallback included.  A last-known
  calendar served past its TTL / during revalidation reads
  NORMAL-or-window with ``degraded=True`` and status ``STALE``.
  ``calendar_status()`` exposes the same distinction for
  ``next_extreme_event`` readers: None + UNKNOWN is blindness,
  None + OK is a known-quiet week.
- The fetch never holds the lock (feed4 lane): one fetch in
  flight, concurrent reads serve last-known / fallback at once,
  and an expired-but-usable calendar revalidates in the
  background (stale-while-revalidate).  The default fetch caps
  the response size.
- :meth:`NewsCalendar.execution_state` is what the order path uses:
  inside a high-impact window ``[event-15m, event+45m]`` new entries
  are PAUSED (the owner's window).  Management of already-open
  positions is never paused — the runner only consults this on
  the entry path.

Deliberate non-applications (structural, not oversight):

- The owner's bot also scales SL/TP by ATR multiples in news
  regimes.  This engine's SL/TP are STRUCTURAL (POI invalidation /
  liquidity pools) and R is measured on them — rescaling them by a
  news multiple would corrupt the measured R.  Only the pause is
  applied.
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
from zoneinfo import ZoneInfo

from ..finite import finite_or
from ..state_io import atomic_write_json

FF_CALENDAR_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"

#: Pause window around each high-impact event (owner's window).
NEWS_BEFORE_MIN = 15
NEWS_AFTER_MIN = 45
#: Cache TTL for a successful calendar fetch.
NEWS_CACHE_TTL_SEC = 86400
#: Minimum seconds between fetch attempts after a failed / empty /
#: stale / non-covering fetch (bounded retry — never per-tick,
#: never a day).
NEWS_RETRY_SEC = 900.0
#: Floors (feed4 lane): retry_sec=0 / a tiny TTL turned every
#: order-path read into a network fetch.  Config below the floor
#: is clamped up, never honoured as a hammer.
NEWS_MIN_RETRY_SEC = 60.0
NEWS_MIN_CACHE_TTL_SEC = 3600.0
NEWS_MAX_CACHE_TTL_SEC = 7 * 86400.0
NEWS_MAX_RETRY_SEC = 3600.0
#: Response-size cap for the default fetch: the FF this-week JSON
#: is tens of KB; an unbounded resp.read() let a hostile / broken
#: endpoint stream the order path out of memory.
NEWS_MAX_RESPONSE_BYTES = 1_000_000
#: Coverage bounds (feed4 lane): a covering calendar's events sit
#: inside the current week.
NEWS_COVER_PAST_DAYS = 8.0
NEWS_COVER_FUTURE_DAYS = 8.0
NEWS_COVER_LAST_EVENT_MAX_AGE_DAYS = 1.0
NEWS_COVER_FIRST_EVENT_MAX_LEAD_DAYS = 2.0
#: A raw payload with at least this many rows is FF-shaped; its
#: raw span (all impacts/countries) is coverage evidence.
NEWS_FULL_PAYLOAD_ROWS = 20
#: Corrupt-payload ceilings (feed4 lane): real USD high-impact
#: density is a handful a day, extremes at most a few.  Beyond
#: these the payload is corrupt — fallback, never cap-and-serve
#: (the 12/day density cap still applies inside _clean_events
#: for payloads under the ceiling).
NEWS_MAX_HIGH_PER_DAY = 20
NEWS_MAX_EXTREME_PER_DAY = 6
NEWS_MAX_RAW_ROWS = 1000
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
#: Country vocabulary drift (feed4 lane): the same USD print
#: labelled US / USA / U.S. was dropped as foreign.
_COUNTRY_ALIASES = {
    "US": "USD", "USA": "USD", "USD": "USD",
    "UNITEDSTATES": "USD", "UNITEDSTATESOFAMERICA": "USD",
    "USDOLLAR": "USD", "AMERICA": "USD",
}
#: Zero-width / BOM / soft-hyphen characters that vocabulary
#: drift hides inside "High" / "CPI" / "USD" (feed4 lane).
_ZW_TABLE = dict.fromkeys(
    map(ord, "\u200b\u200c\u200d\ufeff\u00ad"), None)
_ET = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class NewsEvent:
    title: str
    time: datetime  # aware, UTC
    impact: str = "high"
    country: str = "USD"


@dataclass(frozen=True)
class NewsExecution:
    paused: bool
    # NORMAL | HIGH_VOL_NEWS | EXTREME_NEWS | UNKNOWN
    regime: str
    event_title: str | None = None
    #: True when the calendar behind this read is not a fresh
    #: covering fetch (UNKNOWN fallback or STALE last-known).
    degraded: bool = False
    #: OK | STALE | UNKNOWN — the calendar's own state.
    calendar_status: str = "OK"
    #: Why degraded (fetch_failed / zero_high_impact_rows /
    #: non_covering_* / corrupt_payload_flood / ...), "" when OK.
    detail: str = ""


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


def _norm_text(value) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.translate(_ZW_TABLE).split())


def _is_extreme(title) -> bool:
    return isinstance(title, str) and bool(
        _EXTREME_RE.search(title.translate(_ZW_TABLE)))


def _is_high_impact(value) -> bool:
    """Impact vocabulary: "High", "High Impact", "high-impact",
    zero-width drift — all the same red folder.  "Holiday" /
    "Medium" / "Low" never pause."""
    if not isinstance(value, str):
        return False
    text = value.translate(_ZW_TABLE).strip().lower()
    text = " ".join(re.split(r"[\s\-_]+", text))
    return text in ("high", "high impact")


def _norm_country(value) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.translate(_ZW_TABLE).strip().upper()
    text = re.sub(r"[.\s\-]+", "", text)
    if not text:
        return None
    return _COUNTRY_ALIASES.get(text, text)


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
_TZ_ABBREV = {"EST": -5, "EDT": -4, "UTC": 0, "GMT": 0}


def _parse_time(raw) -> datetime | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, datetime):
        dt = raw
        if dt.tzinfo is None:
            # Naive event stamps are FF wall clock — Eastern,
            # never UTC (feed4 lane: assuming UTC paused four
            # to five hours early).
            dt = dt.replace(tzinfo=_ET)
        try:
            dt = dt.astimezone(timezone.utc)
        except (ValueError, OverflowError):
            return None
        return dt if 2000 <= dt.year <= 2100 else None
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
    text = raw.translate(_ZW_TABLE).strip()
    if not re.search(r"\d{1,2}:\d{2}", text):
        # A date-only string ("2026-12-15") fabricated a
        # midnight print; no time of day is absent data.
        return None
    dt = None
    abbrev = re.search(r"\s(EST|EDT|UTC|GMT)$", text, re.IGNORECASE)
    if abbrev:
        offset = _TZ_ABBREV[abbrev.group(1).upper()]
        body = text[:abbrev.start()].strip()
        try:
            naive = datetime.fromisoformat(body)
        except ValueError:
            return None
        if naive.tzinfo is not None:
            return None
        dt = naive.replace(
            tzinfo=timezone(timedelta(hours=offset)))
    else:
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            body = re.sub(r"(?i)\b(am|pm)\b",
                          lambda m: m.group(1).upper(), text)
            for fmt in ("%m/%d/%Y %I:%M %p", "%m/%d/%Y %H:%M",
                        "%m-%d-%Y %I:%M %p"):
                try:
                    dt = datetime.strptime(body, fmt)
                    break
                except ValueError:
                    continue
            if dt is None:
                return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_ET)  # FF wall clock, never UTC
    try:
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


def _clean_events_diag(rows, now: datetime):
    """Validate raw calendar rows into high-impact events plus
    payload diagnostics (raw span / row counts / per-day density)
    — the coverage and corrupt-payload evidence ``_clean_events``
    alone throws away.  One bad row never poisons the rest;
    low-impact rows never pause; duplicates collapse; events
    outside a sane horizon around ``now`` are corrupt/stale."""
    diag = {"raw_rows": 0, "parseable_rows": 0,
            "usd_high_rows": 0, "raw_min": None, "raw_max": None,
            "max_high_per_day": 0, "max_extreme_per_day": 0}
    events: list[NewsEvent] = []
    seen: set = set()
    # Any iterable of rows (a generator fetcher silently yielded
    # an empty calendar on base), bounded so an endless stream
    # cannot hang the order path; a stream that dies mid-way
    # keeps the rows already read.  str/bytes/dict are wrong
    # shapes, never iterated as rows.
    if rows is None or isinstance(rows, (str, bytes, dict)):
        return events, diag
    try:
        iterator = iter(rows)
    except TypeError:
        return events, diag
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
        diag["raw_rows"] += 1
        when = _parse_time(item.get("date"))
        if when is None:
            when = _parse_time(item.get("time"))
        if when is None or not lo <= when <= hi:
            continue
        diag["parseable_rows"] += 1
        if diag["raw_min"] is None or when < diag["raw_min"]:
            diag["raw_min"] = when
        if diag["raw_max"] is None or when > diag["raw_max"]:
            diag["raw_max"] = when
        if not _is_high_impact(item.get("impact", "")):
            continue
        # Missing/garbage country is ABSENT, never defaulted to
        # USD: a foreign print with a dropped country paused
        # gold as if it were the USD print (feed3 lane).  Real
        # FF rows always carry country.  US/USA/U.S. aliases are
        # the same print (feed4 lane).
        country = _norm_country(item.get("country"))
        if country is None or country not in PAUSE_COUNTRIES:
            continue
        title = _norm_text(item.get("title", ""))
        key = (title.lower(), when)
        if key in seen:
            continue
        seen.add(key)
        events.append(NewsEvent(title=title, time=when,
                                impact="high", country=country))
    events.sort(key=lambda e: e.time)
    diag["usd_high_rows"] = len(events)
    per_day: dict = {}
    extreme_per_day: dict = {}
    for ev in events:
        per_day[ev.time.date()] = per_day.get(ev.time.date(), 0) + 1
        if _is_extreme(ev.title):
            extreme_per_day[ev.time.date()] = \
                extreme_per_day.get(ev.time.date(), 0) + 1
    diag["max_high_per_day"] = max(per_day.values(), default=0)
    diag["max_extreme_per_day"] = max(
        extreme_per_day.values(), default=0)
    # Density sanity: a corrupt-but-fresh cache with hourly
    # high events paused entries ~always for 24h.  Real USD
    # high-impact density is a handful per day; cap per UTC day.
    # The cap NEVER evicts an extreme: 12 junk high rows earlier
    # in the day evicted the real CPI behind them and the print
    # read NORMAL (feed3 lane).  Extremes are retained first
    # (all of them — pausing is the fail-safe direction), then
    # non-extremes fill the day up to the cap.  Floods beyond
    # the corrupt ceilings are rejected whole at the calendar
    # level (feed4 lane) — the cap is for sane payloads.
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
    return capped, diag


def _clean_events(rows, now: datetime) -> list[NewsEvent]:
    return _clean_events_diag(rows, now)[0]


def _is_stale(events: list[NewsEvent], now: datetime) -> bool:
    """Every event fully past (pause window + reaction over):
    last week's calendar, however fresh its cache timestamp."""
    if not events:
        return True
    last_end = max(e.time for e in events) + timedelta(
        minutes=NEWS_AFTER_MIN + NewsCalendar.REACTION_MIN)
    return last_end < now


def _is_corrupt(diag: dict) -> bool:
    return (diag.get("raw_rows", 0) > NEWS_MAX_RAW_ROWS
            or diag.get("max_high_per_day", 0) > NEWS_MAX_HIGH_PER_DAY
            or diag.get("max_extreme_per_day", 0)
            > NEWS_MAX_EXTREME_PER_DAY)


def _week_friday(now: datetime) -> datetime:
    """Friday 00:00 UTC of the FF week ``now`` belongs to (the
    coming week on a weekend, when FF rolls to next week)."""
    day = now.date()
    if day.weekday() >= 5:
        monday = day + timedelta(days=7 - day.weekday())
    else:
        monday = day - timedelta(days=day.weekday())
    friday = monday + timedelta(days=4)
    return datetime(friday.year, friday.month, friday.day,
                    tzinfo=timezone.utc)


def _covering(events: list[NewsEvent], diag: dict,
              now: datetime) -> tuple[bool, str]:
    """Does this payload cover the current week?  (feed4 lane)

    A partial slice, a future-only next-week slice, and a
    stale-events-plus-future-junk mix were all accepted, cached
    24h and disk-persisted on base — each hides this week's real
    prints behind a calendar that reads known.  Non-covering is
    a failed fetch: fallback + bounded retry, never cached."""
    if _is_corrupt(diag):
        return False, "corrupt_payload_flood"
    if not events:
        if diag.get("raw_rows", 0) > 0:
            # Non-empty payload, zero USD high rows: vocabulary
            # drift or a truncated slice — degrade loudly, never
            # read as a quiet week.
            return False, "zero_high_impact_rows"
        return False, "empty_calendar"
    first = min(e.time for e in events)
    last = max(e.time for e in events)
    if first < now - timedelta(days=NEWS_COVER_PAST_DAYS) \
            or last > now + timedelta(days=NEWS_COVER_FUTURE_DAYS):
        return False, "non_covering_mixed_stale_future"
    if last < now - timedelta(
            days=NEWS_COVER_LAST_EVENT_MAX_AGE_DAYS):
        return False, "non_covering_stale_slice"
    if first <= now + timedelta(
            days=NEWS_COVER_FIRST_EVENT_MAX_LEAD_DAYS):
        # Full-shaped payloads must also span to the week's
        # Friday end: a Mon-Wed slice served Thursday is
        # partial however fresh its last row is.
        if diag.get("raw_rows", 0) >= NEWS_FULL_PAYLOAD_ROWS:
            raw_max = diag.get("raw_max")
            if raw_max is None or raw_max < _week_friday(now):
                return False, "partial_week_slice"
        return True, "ok"
    # First USD print is days out: covering only when a
    # full-shaped raw payload spans the week (a genuinely quiet
    # Mon/Tue), never on a bare future-only slice.
    raw_min, raw_max = diag.get("raw_min"), diag.get("raw_max")
    if diag.get("raw_rows", 0) >= NEWS_FULL_PAYLOAD_ROWS \
            and raw_min is not None and raw_max is not None \
            and now - timedelta(days=NEWS_COVER_PAST_DAYS) \
            <= raw_min <= now + timedelta(
                days=NEWS_COVER_FIRST_EVENT_MAX_LEAD_DAYS) \
            and _week_friday(now) <= raw_max \
            <= now + timedelta(days=NEWS_COVER_FUTURE_DAYS):
        return True, "ok"
    return False, "non_covering_future_only"


def _serveable(events: list[NewsEvent] | None, now: datetime,
               *, max_lead_days: float | None = None) -> bool:
    """A last-known calendar still inside the current-week
    bounds — servable degraded while revalidation runs / after
    a failed fetch.  Outside the bounds it is poison, not
    knowledge."""
    if not events:
        return False
    first = min(e.time for e in events)
    last = max(e.time for e in events)
    if first < now - timedelta(days=NEWS_COVER_PAST_DAYS):
        return False
    if last > now + timedelta(days=NEWS_COVER_FUTURE_DAYS):
        return False
    if last < now - timedelta(days=NEWS_COVER_PAST_DAYS):
        return False
    return max_lead_days is None or first <= now + timedelta(
        days=max_lead_days)


class NewsCalendar:
    """High-impact economic calendar with a news-regime view.

    ``fetcher`` is ``(url, timeout) -> parsed JSON`` (default: urllib)
    and ``clock`` is ``() -> aware datetime`` — both injectable so
    tests never touch the network or the wall clock.  Nothing here
    ever raises: a failed fetch / corrupt cache / bad row degrades
    to the NFP fallback, read as UNKNOWN (never NORMAL quiet).
    """

    def __init__(self, cache_path: str | Path | None = None, *,
                 cache_ttl_sec: float = NEWS_CACHE_TTL_SEC,
                 retry_sec: float = NEWS_RETRY_SEC,
                 fetcher=None, clock=None):
        self.cache_path = Path(cache_path) if cache_path else None
        # Degenerate TTL (nan/inf/negative/garbage) reads as the
        # default: nan made every age comparison False, so a stale
        # disk cache was served forever.  Tiny values floor up
        # (feed4 lane) and absurd values cap, so config can
        # neither hammer the network nor pin a calendar forever.
        ttl = finite_or(cache_ttl_sec, -1.0)
        if ttl <= 0:
            ttl = NEWS_CACHE_TTL_SEC
        self.cache_ttl_sec = min(
            max(ttl, NEWS_MIN_CACHE_TTL_SEC), NEWS_MAX_CACHE_TTL_SEC)
        retry = finite_or(retry_sec, -1.0)
        if retry < 0:
            retry = NEWS_RETRY_SEC
        self.retry_sec = min(
            max(retry, NEWS_MIN_RETRY_SEC), NEWS_MAX_RETRY_SEC)
        self._fetcher = fetcher or self._default_fetch
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._cached: list[NewsEvent] | None = None
        self._cached_mono: float = 0.0
        self._last_attempt_mono: float = -math.inf
        self._fetching = False
        self._fetch_thread: threading.Thread | None = None
        self._status = "UNKNOWN"
        self._detail = "not_fetched"
        self._lock = threading.RLock()

    def _now(self, now=None) -> datetime:
        if now is not None:
            return _coerce_now(now)
        try:
            return _coerce_now(self._clock())
        except Exception:  # noqa: BLE001 — a broken clock must
            # never raise into the order path; wall clock stands
            return datetime.now(timezone.utc)

    # ------------------------------------------------------------ serve
    def _serve(self, now: datetime):
        """(events, status, detail) for ``now``.

        The network/disk work happens OUTSIDE the lock (feed4
        lane): the lock only guards state, one fetch is ever in
        flight, concurrent reads serve last-known or fallback
        immediately, and an expired-but-usable calendar
        revalidates in the background."""
        with self._lock:
            mono = time.monotonic()
            usable = _serveable(self._cached, now)
            if usable and mono - self._cached_mono \
                    < self.cache_ttl_sec \
                    and not _is_stale(self._cached, now):
                self._status, self._detail = "OK", ""
                return list(self._cached), "OK", ""
            retry_due = mono - self._last_attempt_mono \
                >= self.retry_sec
            if usable:
                if not self._fetching and retry_due:
                    # Stale-while-revalidate: serve last-known
                    # now, refresh behind it.
                    self._fetching = True
                    self._last_attempt_mono = mono
                    self._fetch_thread = threading.Thread(
                        target=self._revalidate, args=(now,),
                        name="news-calendar-revalidate",
                        daemon=True)
                    try:
                        self._fetch_thread.start()
                    except BaseException:  # noqa: BLE001 — spawn
                        # Thread spawn refused: serve last-known,
                        # never raise into the order path.
                        self._fetching = False
                self._status = "STALE"
                self._detail = "revalidating" if self._fetching \
                    else "last_known"
                return list(self._cached), "STALE", self._detail
            if self._fetching or not retry_due:
                detail = "fetch_in_progress" if self._fetching \
                    else self._detail or "no_covering_calendar"
                self._status, self._detail = "UNKNOWN", detail
                return self._fallback_events(now), "UNKNOWN", detail
            self._fetching = True
            self._last_attempt_mono = mono
        # Synchronous fetch for this caller — outside the lock,
        # so concurrent reads are not blocked behind it.
        # win5b: a load/fetch raising (cache read, save, clean)
        # left _fetching=True for the process life — every later
        # read served fetch_in_progress blindness and no retry
        # ever ran.  Degrade to UNKNOWN, flag always cleared.
        try:
            events, status, detail, age = self._load_or_fetch(now)
        except Exception:  # noqa: BLE001 — outage is a state
            events, status, detail, age = [], "UNKNOWN", \
                "fetch_failed", 0.0
        except BaseException:
            with self._lock:
                self._fetching = False
            raise
        with self._lock:
            self._fetching = False
            if status in ("OK", "STALE") and events:
                self._cached = list(events)
                self._cached_mono = time.monotonic() - age
                self._status, self._detail = status, detail
                return list(events), status, detail
            if _serveable(self._cached, now):
                self._status, self._detail = "STALE", detail
                return list(self._cached), "STALE", detail
            self._cached = None
            self._status, self._detail = "UNKNOWN", detail
            return self._fallback_events(now), "UNKNOWN", detail

    def _revalidate(self, now: datetime) -> None:
        try:
            events, status, detail, age = self._load_or_fetch(now)
        except BaseException:  # noqa: BLE001 — background refresh
            # must never take the calendar (or a thread) down;
            # win5b: SystemExit in the fetcher wedged _fetching
            # True forever (only Exception was caught).
            events, status, detail, age = [], "UNKNOWN", \
                "fetch_failed", 0.0
        with self._lock:
            self._fetching = False
            if status in ("OK", "STALE") and events:
                self._cached = list(events)
                self._cached_mono = time.monotonic() - age
                self._status, self._detail = status, detail
            elif self._cached:
                # Keep last-known; the failure is the detail.
                self._status, self._detail = "STALE", detail

    def _load_or_fetch(self, now: datetime):
        """Disk-or-network load, run outside the lock.
        Returns (events, status, detail, cache_age_sec)."""
        loaded = self._load_cache(now)
        if loaded is not None:
            events, age, diag = loaded
            covering, _detail = _covering(events, diag, now)
            if covering:
                return events, "OK", "", age
        detail = "fetch_failed"
        try:
            data = self._fetcher(FF_CALENDAR_URL, 10)
        except Exception:  # noqa: BLE001 — outage is a state
            data = None
        if data is not None:
            events, diag = _clean_events_diag(data, now)
            covering, detail = _covering(events, diag, now)
            if covering:
                # Only a covering calendar is ever disk-cached.
                self._save_cache(events, diag)
                return events, "OK", "", 0.0
        # Fetch failed / non-covering / corrupt: an expired disk
        # calendar inside the week bounds still beats blindness
        # (an outage on CPI morning discarded the known CPI
        # pause — feed2 lane) — but a poisoned cache (future-only
        # / stale-mixed / flood) is never served (feed4 lane).
        expired = self._load_cache(now, allow_expired=True)
        if expired is not None:
            events, age, diag = expired
            if age <= 3 * self.cache_ttl_sec \
                    and not _is_corrupt(diag) and _serveable(
                        events, now,
                        max_lead_days=(
                            NEWS_COVER_FIRST_EVENT_MAX_LEAD_DAYS)):
                return events, "STALE", detail, \
                    self.cache_ttl_sec
        return [], "UNKNOWN", detail, 0.0

    def events(self, now: datetime | None = None) -> list[NewsEvent]:
        """High-impact events (cached 24h; NFP fallback on failure)."""
        return self._serve(self._now(now))[0]

    def calendar_status(self, now: datetime | None = None) -> dict:
        """The calendar's own state, distinct from the pause
        verdict: OK (fresh covering fetch) / STALE (last-known
        served degraded) / UNKNOWN (fallback — blindness, not a
        quiet week).  This is what makes a ``next_extreme_event``
        None honest."""
        events, status, detail = self._serve(self._now(now))
        return {"status": status, "degraded": status != "OK",
                "detail": detail, "event_count": len(events)}

    def execution_state(
            self, now: datetime | None = None) -> NewsExecution:
        """Pause state for a new entry at ``now``.

        The pause is a GATE — news never sizes an order (the
        news size_mult and its cooldown blend are gone, survey
        finding 1.7).  Inside a high-impact window the answer is
        paused; outside a KNOWN calendar it is NORMAL; with no
        covering calendar known it is UNKNOWN/degraded — never
        NORMAL quiet (feed4 lane).  ``paused`` stays False for
        UNKNOWN: blindness is exposed, the caller decides."""
        now = self._now(now)
        events, status, detail = self._serve(now)
        in_window: NewsEvent | None = None
        for ev in events:
            start = ev.time - timedelta(minutes=NEWS_BEFORE_MIN)
            end = ev.time + timedelta(minutes=NEWS_AFTER_MIN)
            # An extreme print inside the window outranks a minor
            # event whose window opened first.
            if start <= now <= end and (in_window is None or (
                    _is_extreme(ev.title)
                    and not _is_extreme(in_window.title))):
                in_window = ev
        degraded = status != "OK"
        if in_window is not None:
            regime = ("EXTREME_NEWS" if _is_extreme(in_window.title)
                      else "HIGH_VOL_NEWS")
            return NewsExecution(
                paused=True, regime=regime,
                event_title=in_window.title, degraded=degraded,
                calendar_status=status, detail=detail)
        if status == "UNKNOWN":
            return NewsExecution(
                paused=False, regime="UNKNOWN", degraded=True,
                calendar_status=status, detail=detail)
        return NewsExecution(
            paused=False, regime="NORMAL", degraded=degraded,
            calendar_status=status, detail=detail)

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
        has).  None when the calendar holds nothing ahead —
        check ``calendar_status`` for known-quiet vs UNKNOWN."""
        now = self._now(now)
        best: tuple[NewsEvent, float] | None = None
        for ev in self._serve(now)[0]:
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
        behind it from the pre-print rule.  On a degraded
        calendar this may be the synthetic NFP or None; either
        way ``calendar_status`` says degraded — None is never
        silently "no extreme coming" (feed4 lane)."""
        now = self._now(now)
        best: tuple[NewsEvent, float] | None = None
        for ev in self._serve(now)[0]:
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
        for ev in self._serve(now)[0]:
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
            # Capped read (feed4 lane): one byte past the cap
            # proves oversize without streaming it all.
            body = resp.read(NEWS_MAX_RESPONSE_BYTES + 1)
            if len(body) > NEWS_MAX_RESPONSE_BYTES:
                raise ValueError(
                    f"news calendar response exceeds "
                    f"{NEWS_MAX_RESPONSE_BYTES} bytes")
            return json.loads(body.decode("utf-8"))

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
        # Iterate ET dates, not UTC instants: adding days to a
        # UTC ``now`` and reading the weekday there minted NFP
        # on THURSDAY whenever now was Thu 00:00-05:00Z (the
        # ET date of that instant is still Wednesday, and
        # replace() landed on Thu 08:30 ET).
        first_et = now.astimezone(_ET).date()
        for i in range(9):
            day = first_et + timedelta(days=i)
            if day.weekday() == 4 and day.day <= 7:
                when = datetime.combine(day, _time(8, 30),
                                        tzinfo=_ET)
                events.append(NewsEvent(
                    title="NFP",
                    time=when.astimezone(timezone.utc),
                    impact="high"))
        return events

    # ------------------------------------------------------------- cache
    def _load_cache(self, now: datetime, *,
                    allow_expired: bool = False):
        """(events, age_sec, diag) from disk, or None.  Coverage
        is the caller's check — a fresh timestamp never makes a
        poisoned payload covering."""
        if self.cache_path is None or not self.cache_path.exists():
            return None
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8-sig"))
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
            events, diag = _clean_events_diag(data.get("events"), now)
            if not events:
                return None
            # Raw-span evidence saved with the cache keeps a
            # full-week payload's coverage proof across restarts.
            raw_rows = data.get("raw_rows")
            if isinstance(raw_rows, int) \
                    and not isinstance(raw_rows, bool) \
                    and raw_rows > diag["raw_rows"]:
                diag["raw_rows"] = raw_rows
                for key in ("raw_min", "raw_max"):
                    parsed = _parse_time(data.get(key))
                    if parsed is not None:
                        diag[key] = parsed
            return events, max(age, 0.0), diag
        except Exception:
            return None

    def _save_cache(self, events: list[NewsEvent],
                    diag: dict | None = None) -> None:
        if self.cache_path is None:
            return
        try:
            payload = {
                "ts": time.time(),
                "events": [{"title": e.title,
                            "time": e.time.isoformat(),
                            "impact": e.impact,
                            "country": e.country} for e in events],
            }
            if diag:
                payload["raw_rows"] = diag.get("raw_rows", 0)
                for key in ("raw_min", "raw_max"):
                    value = diag.get(key)
                    payload[key] = value.isoformat() \
                        if isinstance(value, datetime) else None
            atomic_write_json(self.cache_path, payload)
        except Exception:
            pass
