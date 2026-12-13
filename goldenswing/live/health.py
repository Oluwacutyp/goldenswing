"""Execution health: tick freshness, order latency, slippage.

Bar freshness already lives in ``live/data_health.py`` (a pipeline
precondition: stale bars skip the cycle).  This module is the OTHER
half — execution health on the live path:

- tick freshness: seconds since the last tick the pump delivered.
  (Checked on demand by /status — if ticks stop, the tick handler
  stops too, so no in-loop check could ever fire.)
- order latency: place_order round-trip, per placement.
- slippage: fill vs the price the order was aimed at, in ATR units
  (dimensionless, comparable across volatility regimes).  Signed
  adverse: long filled above the aim, short filled below it.

Thresholds are observability, not trading parameters, so they live
here as constructor defaults (overridable), not as runner config.
Breaches are reported as a set of keys — the runner journals only
NEW breaches (a stuck breach gets one note, not one per order).
Nothing here gates or blocks: health degrades loudly, never
silently, and never stops the gold path.

Runtime Truth (2026-10-23): a stale tick is only a BREACH when
the market is supposed to be open.  The runner feeds the broker's
market state in via :meth:`note_market_open`; while the market is
KNOWN closed, an old tick is the expected calendar pause — it is
described as exactly that, never flagged ``tick_stale``, so the
/status Feed and Health sections cannot contradict each other
again (EC2: ``feed: OK`` beside ``BREACH: tick_stale`` for a
2501s-old tick on a closed market).  An UNKNOWN market state
keeps the fail-loud reading: stale is a breach until the feed
proves the closure was expected.

Calendar wiring (2026-10-25): the engine's own weekly calendar
(``live/market_hours.py``) now counts as known-closed alongside the
broker flag, so a Saturday pause reads ``closed_expected`` even when
the broker flag is unknown or stale. When the broker flag and the
calendar disagree, :meth:`describe` says so explicitly — the
difference is surfaced, never silently resolved.
"""
from __future__ import annotations

import math
from collections import deque
from datetime import datetime, timezone

import pandas as pd

from .market_hours import seconds_since_market_open, xauusd_market_open

#: Grace after a calendar open (Sunday 18:00 ET / daily reopen):
#: the last tick predates the weekend/daily pause, so it reads
#: stale the instant the market opens, before the first new tick
#: can arrive.  Inside the grace that is the expected pause, not
#: a feed failure (Monday-open lane 2026-12-12).
OPEN_GRACE_SEC = 180.0

#: Ticks older than this are stale (market hours; the pump delivers
#: continuously while the market is open).
DEFAULT_TICK_STALE_SEC = 120.0
#: place_order round-trip above this is a latency breach.
DEFAULT_LATENCY_WARN_SEC = 2.0
#: Adverse slippage above this (in ATR units) is a slippage breach.
DEFAULT_SLIPPAGE_WARN_ATR = 0.5
#: Samples kept for mean/max (bounded memory).
MAX_SAMPLES = 100


def _threshold(value, default: float) -> float:
    """A warn threshold must be finite and non-negative.  A NaN
    threshold compares False against every sample — the breach
    goes silent forever (fail-open); inf never breaches; a typo
    must not crash startup.  Degenerate -> the default."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return float(default)
    return v if math.isfinite(v) and v >= 0 else float(default)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(
        tzinfo=timezone.utc)


class HealthMonitor:
    def __init__(self, *, tick_stale_sec: float = DEFAULT_TICK_STALE_SEC,
                 latency_warn_sec: float = DEFAULT_LATENCY_WARN_SEC,
                 slippage_warn_atr: float = DEFAULT_SLIPPAGE_WARN_ATR
                 ) -> None:
        self.tick_stale_sec = _threshold(
            tick_stale_sec, DEFAULT_TICK_STALE_SEC)
        self.latency_warn_sec = _threshold(
            latency_warn_sec, DEFAULT_LATENCY_WARN_SEC)
        self.slippage_warn_atr = _threshold(
            slippage_warn_atr, DEFAULT_SLIPPAGE_WARN_ATR)
        self._last_tick: datetime | None = None
        # Broker market state as last reported by the runner:
        # True = open, False = KNOWN closed, None = unknown.
        self._market_open: bool | None = None
        self._latencies: deque[float] = deque(maxlen=MAX_SAMPLES)
        self._slippages: deque[float] = deque(maxlen=MAX_SAMPLES)
        self.orders_placed = 0
        self.fills_recorded = 0

    # ------------------------------------------------------------ inputs
    def note_tick(self, tick_time) -> None:
        """Record a tick arrival.  Accepts datetime / Timestamp / ISO
        string (the pump's tick['time'] is a datetime)."""
        try:
            ts = pd.Timestamp(tick_time)
            if pd.isna(ts):
                return
            parsed = _aware(ts.to_pydatetime())
        except Exception:
            return
        # Degenerate stamps never overwrite a good tick:
        # epoch/ancient (numeric 0 parses as 1970), far-future
        # (clock poison — age would clamp live, then the
        # regression guard below would lock real ticks out),
        # and out-of-order arrivals (freshness never regresses).
        if parsed.year < 2000:
            return
        if (parsed - datetime.now(timezone.utc)).total_seconds() \
                > self.tick_stale_sec:
            return
        if self._last_tick is not None \
                and parsed <= _aware(self._last_tick):
            return
        self._last_tick = parsed

    def note_market_open(self, is_open) -> None:
        """Record the broker's market state (True = open, False =
        known closed, None = unknown).  The runner refreshes this
        from the feed's own market check — the same answer the
        order path gates on, so health and execution never read
        two different markets."""
        if is_open is None:
            self._market_open = None
        elif isinstance(is_open, str):
            word = is_open.strip().lower()
            self._market_open = (
                True if word in ("true", "1", "yes", "open")
                else False if word in ("false", "0", "no", "closed")
                else None)
        elif isinstance(is_open, bool):
            self._market_open = is_open
        elif isinstance(is_open, (int, float)) \
                and math.isfinite(float(is_open)):
            self._market_open = bool(is_open)
        else:
            self._market_open = None

    @property
    def market_open_state(self) -> bool | None:
        return self._market_open

    def note_order(self, latency_sec: float) -> None:
        self.orders_placed += 1
        # A NaN/inf sample poisons mean/max forever and the
        # breach comparison reads False — silence, not health.
        # Negative latency is a clock artifact, not a sample.
        try:
            v = float(latency_sec)
        except (TypeError, ValueError):
            return
        if math.isfinite(v) and v >= 0:
            self._latencies.append(v)

    def note_fill(self, adverse_slip: float, atr: float) -> None:
        """Adverse slippage in price units + the ATR it is measured
        against.  ATR <= 0 -> the sample is dropped (no ratio)."""
        try:
            slip, a = float(adverse_slip), float(atr)
        except (TypeError, ValueError):
            return
        if not math.isfinite(a) or a <= 0 \
                or not math.isfinite(slip):
            return
        ratio = slip / a
        if not math.isfinite(ratio):  # overflow: inf poisons stats
            return
        self.fills_recorded += 1
        self._slippages.append(ratio)

    # ----------------------------------------------------------- readings
    def tick_age_sec(self, now: datetime | None = None) -> float | None:
        if self._last_tick is None:
            return None
        now = _aware(now or datetime.now(timezone.utc))
        return max(0.0, (now - _aware(self._last_tick))
                   .total_seconds())

    def calendar_disagreement(self, now: datetime | None = None) -> str | None:
        """Broker flag vs the engine's weekly calendar, when they differ.

        Returns None when they agree or the broker state is unknown.
        Broker-open-while-calendar-closed means a stale broker flag
        inside the weekly close; broker-closed-while-calendar-open
        usually means a real holiday the weekly calendar does not
        know. Neither changes the state class — both are surfaced
        in :meth:`describe` so the difference is visible, not silent.
        """
        if self._market_open is None:
            return None
        if self._market_open and not xauusd_market_open(now):
            return "broker says open, calendar says weekly close"
        if not self._market_open and xauusd_market_open(now):
            return "broker says closed, calendar says open (possible holiday)"
        return None

    def tick_state(self, now: datetime | None = None) -> str:
        """The tick freshness class — ONE vocabulary for the Feed
        line, the Health line and the breach set, so they cannot
        disagree:

        - ``live``: a tick inside the stale threshold;
        - ``stale``: older than the threshold while the market is
          open or its state is unknown — a genuine feed failure
          class (fail loud);
        - ``closed_expected``: older than the threshold (or never
          arrived) while the market is KNOWN closed — by the broker
          flag OR by the engine's own weekly calendar — the
          calendar pause, not a failure;
        - ``no_ticks``: nothing has ever arrived and the market
          is not known closed.
        """
        age = self.tick_age_sec(now)
        if self._last_tick is not None:
            now_dt = _aware(now or datetime.now(timezone.utc))
            last = _aware(self._last_tick)
            if (last - now_dt).total_seconds() > self.tick_stale_sec:
                # Future-stamped tick: age clamps to 0 and reads
                # live forever.  Clock skew is a feed failure.
                return "stale"
        known_closed = (self._market_open is False
                        or not xauusd_market_open(now))
        since_open = seconds_since_market_open(now)
        opening = (since_open is not None
                   and since_open <= OPEN_GRACE_SEC)
        if age is None:
            return ("closed_expected" if known_closed or opening
                    else "no_ticks")
        if age <= self.tick_stale_sec:
            return "live"
        if opening and age > since_open:
            # Last tick predates the open: expected pause.
            return "closed_expected"
        return "closed_expected" if known_closed else "stale"

    def latency_stats(self) -> dict:
        vals = list(self._latencies)
        return {"n": len(vals),
                "mean": sum(vals) / len(vals) if vals else None,
                "max": max(vals) if vals else None}

    def slippage_stats(self) -> dict:
        vals = list(self._slippages)
        return {"n": len(vals),
                "mean_atr": sum(vals) / len(vals) if vals else None,
                "max_atr": max(vals) if vals else None}

    def breaches(self, now: datetime | None = None) -> set[str]:
        """Current breach keys: tick_stale / latency / slippage.

        ``tick_stale`` fires only for the ``stale`` / ``no_ticks``
        classes (see :meth:`tick_state`): a tick pause on a KNOWN
        closed market is expected and is never a breach."""
        out: set[str] = set()
        if self.tick_state(now) in ("stale", "no_ticks"):
            out.add("tick_stale")
        lat = self.latency_stats()["max"]
        if lat is not None and lat > self.latency_warn_sec:
            out.add("latency")
        slip = self.slippage_stats()["max_atr"]
        if slip is not None and slip > self.slippage_warn_atr:
            out.add("slippage")
        return out

    def describe(self, now: datetime | None = None) -> str:
        """One line for /status."""
        age = self.tick_age_sec(now)
        state = self.tick_state(now)
        if state == "closed_expected":
            tick = (f"tick {age:.0f}s ago — market closed, quote "
                    f"pause expected (not a feed failure)"
                    if age is not None else
                    "no ticks yet — market closed (expected)")
        elif age is None:
            tick = "no ticks yet"
        else:
            tick = f"tick {age:.0f}s ago"
        lat = self.latency_stats()
        lat_txt = ("latency n/a" if lat["mean"] is None
                   else f"latency mean {lat['mean']:.2f}s "
                        f"max {lat['max']:.2f}s")
        slip = self.slippage_stats()
        slip_txt = ("slippage n/a" if slip["mean_atr"] is None
                    else f"slippage mean {slip['mean_atr']:+.2f} ATR "
                         f"max {slip['max_atr']:+.2f} ATR")
        breaches = self.breaches(now)
        flag = "" if not breaches else (
            f" ⚠ BREACH: {', '.join(sorted(breaches))}")
        note = self.calendar_disagreement(now)
        dis = "" if note is None else f" ⚠ calendar disagreement: {note}"
        return f"health: {tick} | {lat_txt} | {slip_txt}{flag}{dis}"
