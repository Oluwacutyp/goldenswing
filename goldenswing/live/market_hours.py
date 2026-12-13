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
    if d == _thanksgiving(d.year):
        return time(15, 0) <= t < _OPEN  # early close, reopen 18:00
    if d == _july_observed(d.year):
        return t >= time(13, 0)          # early close, no reopen
    return False


def xauusd_market_open(now: datetime | None = None) -> bool:
    """True when XAUUSD trades at ``now`` (naive read as UTC)."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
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


def seconds_since_market_open(now: datetime | None = None) -> float | None:
    """Seconds since the most recent open transition, or None when
    the market is closed.  Sunday/daily open is 18:00 ET."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    if not xauusd_market_open(now):
        return None
    ny = now.astimezone(_NY)
    opened = ny.replace(hour=18, minute=0, second=0, microsecond=0)
    if ny.time() < _OPEN:  # after midnight ET, opened yesterday 18:00
        from datetime import timedelta
        opened -= timedelta(days=1)
    return (ny - opened).total_seconds()
