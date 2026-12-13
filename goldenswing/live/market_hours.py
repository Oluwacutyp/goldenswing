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
"""
from __future__ import annotations

from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

_NY = ZoneInfo("America/New_York")
_CLOSE = time(17, 0)   # ET daily + Friday close
_OPEN = time(18, 0)    # ET daily + Sunday open


def xauusd_market_open(now: datetime | None = None) -> bool:
    """True when XAUUSD trades at ``now`` (naive read as UTC)."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    ny = now.astimezone(_NY)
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
