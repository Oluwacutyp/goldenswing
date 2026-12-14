"""XAUUSD market calendar — the engine's OWN calendar.

Anchored to New York time, proven against the real MT5 export
(2026-12-12 session lane): Sunday first bar 18:00 ET, Friday
close 17:00 ET, daily break 17:00-18:00 ET, all year — in UTC
that is 23:00/22:00 winter and 22:00/21:00 summer. The previous
fixed-UTC calendar (Fri 21:00 / Sun 22:00 UTC) was an hour wrong
all winter: it refused live Friday-evening trading as "weekly
close" and called Sunday open an hour before the first bar.
Feed-freshness uses it; health.tick_state treats calendar-closed
as known-closed, broker-vs-calendar disagreement surfaced.

Holidays are the EXPORT-PROVEN broker schedule (H1 gaps in the
2025-12-01..2026-12-11 export), computed per year, ET wall
clock: Dec 24 early close 14:00, Christmas closed until the
18:00 reopen; New Year's Day closed until 18:00; Good Friday
closed (Thu 17:00 close to the Sunday reopen); Thanksgiving
early close 15:00, reopen 18:00; Independence Day observed
(Fri when Jul 4 is Sat, Mon when Sun; Jul 4 itself on a
weekday) early close 13:00 with no same-day reopen.  Before
this, Christmas/New Year/Good Friday read OPEN all day, so
freshness surfaces called the holiday pause STALE and the
reconnect watchdog chased a closed market.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

_NY = ZoneInfo("America/New_York")
_CLOSE = time(17, 0)   # ET daily + Friday close
_OPEN = time(18, 0)    # ET daily + Sunday open


def _good_friday(year: int) -> date:
    """Gregorian computus: Easter Sunday minus two days."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    ell = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * ell) // 451
    month = (h + ell - 7 * m + 114) // 31
    day = (h + ell - 7 * m + 114) % 31 + 1
    return date(year, month, day) - timedelta(days=2)


def _thanksgiving(year: int) -> date:
    """Fourth Thursday of November."""
    first = date(year, 11, 1)
    offset = (3 - first.weekday()) % 7  # first Thursday
    return first + timedelta(days=offset + 21)


def _july_observed(year: int) -> date:
    """Independence Day as observed on a weekday."""
    jul4 = date(year, 7, 4)
    if jul4.weekday() == 5:
        return jul4 - timedelta(days=1)
    if jul4.weekday() == 6:
        return jul4 + timedelta(days=1)
    return jul4


def _holiday_closed(ny: datetime) -> bool:
    """Export-proven holiday closures (ET wall clock)."""
    d, t = ny.date(), ny.time()
    if d.month == 12 and d.day == 24:
        return t >= time(14, 0)          # early close, no reopen
    if d.month == 12 and d.day == 25:
        return t < _OPEN                 # reopen 18:00
    if d.month == 1 and d.day == 1:
        return t < _OPEN                 # reopen 18:00
    if d == _good_friday(d.year):
        return True
    if d == _good_friday(d.year) - timedelta(days=1):
        # Good-Friday eve: Thu 17:00 close, NO 18:00 reopen —
        # the session into Good Friday does not exist (OANDA
        # 2026-04-02 last bar 20:00Z, next 2026-04-05 22:00Z).
        return t >= _CLOSE
    if d.month == 12 and d.day == 31:
        # New-Year eve: 17:00 close, NO 18:00 reopen into
        # Jan 1 (OANDA 2025-12-31 last bar 21:00Z, next
        # 2026-01-01 23:00Z).  Also kills a Dec-31 Sunday
        # 18:00 open into the holiday.
        return t >= _CLOSE
    if d == _thanksgiving(d.year):
        return time(15, 0) <= t < _OPEN  # early close, reopen 18:00
    if d == _july_observed(d.year):
        return t >= time(13, 0)          # early close, no reopen
    return False


def _coerce(now) -> datetime | None:
    """Aware UTC datetime, or None for a degenerate clock.

    None means wall clock (the default); naive reads as UTC.
    Garbage (str/int/date/NaT) and instants whose ET conversion
    overflows are ABSENT — never a crash into the tick/order
    path, never a guessed open."""
    if now is None:
        return datetime.now(timezone.utc)
    try:
        if hasattr(now, "to_pydatetime"):
            now = now.to_pydatetime()
        if not isinstance(now, datetime):
            return None
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        now.astimezone(_NY)  # overflow check (year 1 / 9999 edges)
        return now
    except Exception:  # noqa: BLE001 — degenerate clock is absent
        return None


def trading_day(now: datetime | None = None) -> date | None:
    """The NY trading-day date ``now`` belongs to.

    The trading day opens at the 18:00 ET reopen: Sunday 18:00
    ET opens Monday's day, Monday 18:00 ET opens Tuesday's, and
    so on (``day_context.trading_day_key``'s convention, the
    same day the style ceiling resets on).  A degenerate clock
    is absent (None), never a guessed day.  Daily anchors that
    must not reset mid-session — the risk guard's drawdown day
    above all — key on this, not the UTC calendar date: UTC
    midnight falls one hour after the Sunday open in winter
    (two in summer) and mid-session every other day."""
    now = _coerce(now)
    if now is None:
        return None
    try:
        return (now.astimezone(_NY) + timedelta(hours=6)).date()
    except (OverflowError, ValueError):
        # Year-9999 edge: _coerce's ET check passes but the
        # +6h shift overflows — absent, per _coerce's contract.
        return None


def _coerce_day(day) -> date | None:
    """A trading-day date, or None for a degenerate argument.

    A datetime coerces to its calendar date (the reporting
    callers' convention); str/None/int/bool are absent, never a
    guessed day — the window functions raised AttributeError /
    OverflowError on them (feed3 lane).  Callers pass real
    coerced dates and unpack the tuple; a degenerate argument
    now reads absent (None), like trading_day, instead of
    raising into a recap/status surface."""
    if isinstance(day, datetime):
        return day.date()
    if isinstance(day, date):
        return day
    return None


def trading_day_window(day: date) -> tuple[datetime, datetime] | None:
    """UTC [start, end) instants of trading day ``day``.

    The day opens 18:00 ET the evening before and the next day
    opens 18:00 ET on ``day`` itself, so the window is
    [18:00 ET day-1, 18:00 ET day) — the 17:00-18:00 ET break
    carries no trades and falls at the window's tail.  This is
    the ONE window every day-keyed surface (recaps, desk,
    status, summary) reads, so none of them can split the
    evening session at UTC midnight again (dayroll lane
    2026-12-13).  A degenerate ``day`` is absent (None)."""
    day = _coerce_day(day)
    if day is None:
        return None
    try:
        start = datetime.combine(day - timedelta(days=1), _OPEN,
                                 tzinfo=_NY)
        end = datetime.combine(day, _OPEN, tzinfo=_NY)
        return (start.astimezone(timezone.utc),
                end.astimezone(timezone.utc))
    except (OverflowError, ValueError):
        return None


def trading_week_window(monday: date
                        ) -> tuple[datetime, datetime] | None:
    """UTC [start, end) of the trading week opening ``monday``:
    Sunday 18:00 ET before it to Friday 18:00 ET (the Friday
    17:00 close sits inside; the weekend carries no trades).
    A degenerate ``monday`` is absent (None)."""
    monday = _coerce_day(monday)
    if monday is None:
        return None
    try:
        start = datetime.combine(monday - timedelta(days=1), _OPEN,
                                 tzinfo=_NY)
        end = datetime.combine(monday + timedelta(days=4), _OPEN,
                               tzinfo=_NY)
        return (start.astimezone(timezone.utc),
                end.astimezone(timezone.utc))
    except (OverflowError, ValueError):
        return None


def trading_month_window(day: date
                         ) -> tuple[datetime, datetime] | None:
    """UTC [start, end) of ``day``'s trading month to date: the
    first trading day of the month opens 18:00 ET on the last
    calendar day of the previous month, through the end of
    trading day ``day``.  A degenerate ``day`` is absent
    (None)."""
    day = _coerce_day(day)
    if day is None:
        return None
    try:
        first = date(day.year, day.month, 1)
        start = datetime.combine(first - timedelta(days=1), _OPEN,
                                 tzinfo=_NY)
        window = trading_day_window(day)
        if window is None:
            return None
        return (start.astimezone(timezone.utc), window[1])
    except (OverflowError, ValueError):
        return None


def xauusd_market_open(now: datetime | None = None) -> bool:
    """True when XAUUSD trades at ``now`` (naive read as UTC).

    A degenerate clock reads CLOSED — fail-closed, never open
    on garbage."""
    now = _coerce(now)
    if now is None:
        return False
    ny = now.astimezone(_NY)
    if _holiday_closed(ny):
        return False
    weekday, t = ny.weekday(), ny.time()
    if weekday == 5:  # Saturday ET
        return False
    if weekday == 6:  # Sunday ET: opens 18:00
        return t >= _OPEN
    if weekday == 4:  # Friday ET: closes 17:00, no reopen
        return t < _CLOSE
    return not (_CLOSE <= t < _OPEN)  # daily break


def _session_close(d: date) -> time | None:
    """ET close time of date ``d``'s session, None if no session.

    A session exists Mon-Fri except full holidays (Good Friday,
    Christmas, New Year — those reopen 18:00 into the NEXT
    date's session, whose close is that next date's).  Early
    closes: Dec 24 14:00, Thanksgiving 15:00, July observed
    13:00; otherwise 17:00."""
    if d.weekday() >= 5:
        return None
    if d == _good_friday(d.year):
        return None
    if (d.month, d.day) in ((12, 25), (1, 1)):
        return None
    if (d.month, d.day) == (12, 24):
        return time(14, 0)
    if d == _thanksgiving(d.year):
        return time(15, 0)
    if d == _july_observed(d.year):
        return time(13, 0)
    return _CLOSE


def last_market_close(now: datetime | None = None) -> datetime | None:
    """Most recent close transition at or before ``now`` (UTC).

    The freshness authority for calendar-closed judging: the
    last REAL close (Friday 17:00 ET over a weekend, Thu 17:00
    before Good Friday, Dec 24 14:00 before Christmas) — never
    a phantom same-day 17:00 on a holiday, which invented
    multi-bar feed gaps every Good Friday / Christmas."""
    now = _coerce(now)
    if now is None:
        return None
    ny = now.astimezone(_NY)
    for back in range(15):
        d = ny.date() - timedelta(days=back)
        close_t = _session_close(d)
        if close_t is None:
            continue
        cand = datetime.combine(d, close_t, tzinfo=_NY)
        if cand <= now:
            return cand.astimezone(timezone.utc)
    return None


def seconds_since_market_open(now: datetime | None = None) -> float | None:
    """Seconds since the most recent open transition, or None when
    the market is closed.  Sunday/daily open is 18:00 ET."""
    now = _coerce(now)
    if now is None or not xauusd_market_open(now):
        return None
    ny = now.astimezone(_NY)
    opened = ny.replace(hour=18, minute=0, second=0, microsecond=0)
    if ny.time() < _OPEN:  # after midnight ET, opened yesterday 18:00
        opened -= timedelta(days=1)
    return (ny - opened).total_seconds()
