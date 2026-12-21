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
import re
from collections import deque
from datetime import date as _date
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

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
#: A broker known-closed flag is refreshed by the runner every
#: ~30s; unrefreshed past this it is a stuck flag, not a holiday
#: (feed4c audit: it never expired against an open calendar and
#: a stale tick read closed_expected forever).
MARKET_FLAG_TTL_SEC = 180.0
#: A tick arriving with a stamp this close to the wall clock is
#: a LIVE-era tick: its staleness is judged on the wall clock
#: even if the feed then freezes.  A stamp far from the wall is
#: a replay/test clock, judged on the tick clock (the
#: acceptance cycle drives historical ticks by design).
LIVE_ERA_WINDOW_SEC = 48 * 3600.0
#: A tick stamped further than this ahead of the wall is
#: clock poison, not skew (data11c: +119s read live with
#: age clamped to 0 for two minutes of silence).
FUTURE_SKEW_SEC = 30.0


def _num(value) -> float | None:
    """A numeric's STORED value: exact int/float, a subclass
    read through float.__float__/int.__int__ (never its lying
    override), or a numpy scalar.  Str/bool/other = absent."""
    if type(value) in (int, float):
        try:
            return float(value)
        except OverflowError:
            return None
    if isinstance(value, float):
        return float.__float__(value)
    if isinstance(value, int) and not isinstance(value, bool):
        try:
            return float(int.__int__(value))
        except OverflowError:
            return None
    if type(value).__module__ == "numpy":
        try:
            return float(value)
        except (TypeError, ValueError, OverflowError):
            return None
    return None


def _threshold(value, default: float, hi: float) -> float:
    """A warn threshold must be finite, non-negative and sane.
    A NaN threshold compares False against every sample — the
    breach goes silent forever (fail-open); inf / 1e12 never
    breaches; a huge int OverflowError'd float() (feed4c).
    Degenerate -> the default.  Revalidated at USE (property
    getters), so a mutated threshold cannot silence a breach."""
    v = _num(value)
    if v is None:
        return float(default)
    return v if math.isfinite(v) and 0 <= v <= hi else float(default)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(
        tzinfo=timezone.utc)


def _parse_stamp(value) -> datetime | None:
    """datetime / Timestamp / ISO string -> aware UTC, else None.
    Bool/numeric/garbage/NaT/ancient stamps are absent, never
    epoch-guessed (numeric 0 parses as 1970 in pandas)."""
    if value is None \
            or isinstance(value, (bool, int, float, complex)):
        # Numeric epoch-ns parsed as a live tick (config4b):
        # a stamp is a datetime/Timestamp/ISO string, never a
        # bare number whose unit is a guess.
        return None
    if isinstance(value, _date) and not isinstance(value, datetime):
        return None  # date-only: midnight is a guess
    if isinstance(value, str):
        # ASCII ISO only (modes7c): pandas read a fullwidth
        # stamp and an invalid +00:60 offset (shifted +1h)
        # as a live tick.  Time-only "12:00:00" parsed as
        # TODAY (modes6c) — never a bare clock guessing.
        text = str.__str__(value).strip()
        m = re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}"
            r"(:[0-9]{2}(\.[0-9]{1,9})?)?"
            r"\s*(Z|(?P<off>[+-][0-9]{2}:?[0-9]{2}))?", text)
        if not m:
            return None
        off = m.group("off")
        if off:
            digits = off[1:].replace(":", "")
            oh, om = int(digits[:2]), int(digits[2:])
            if om > 59 or oh * 60 + om > 14 * 60:
                return None
        value = text
    try:
        ts = pd.Timestamp(value)
        if pd.isna(ts):
            return None
        raw = ts.to_pydatetime()
    except Exception:  # noqa: BLE001 — degenerate stamp = absent
        return None
    # Only exact timezone/ZoneInfo is trusted (data11c,
    # mirroring data_health): a lying tzinfo subclass claims
    # a fresh instant over ancient stored fields, and its
    # offset can flip between reads.  Canonicalize to a
    # plain UTC datetime from the stored fields.
    tz = datetime.tzinfo.__get__(raw)
    if tz is not None and type(tz) not in (timezone, ZoneInfo):
        return None
    fields = {name: getattr(datetime, name).__get__(raw)
              for name in ("year", "month", "day", "hour",
                           "minute", "second", "microsecond",
                           "fold")}
    parsed = datetime(**fields, tzinfo=tz or timezone.utc) \
        .astimezone(timezone.utc)
    return parsed if parsed.year >= 2000 else None


def _now_or_wall(value) -> datetime:
    """A reading's ``now``: degenerate (garbage/NaT/numeric)
    falls back to the wall clock — health describe/state on
    the /status path must never crash on a junk clock.  A
    far-future ``now`` (year 9999) is junk too: it judged a
    live tick 251 billion seconds old (config4b)."""
    parsed = _parse_stamp(value)
    wall = datetime.now(timezone.utc)
    if parsed is None or parsed.year > 2100 \
            or (parsed - wall).total_seconds() > 14 * 86400:
        return wall
    return parsed


class HealthMonitor:
    def __init__(self, *, tick_stale_sec: float = DEFAULT_TICK_STALE_SEC,
                 latency_warn_sec: float = DEFAULT_LATENCY_WARN_SEC,
                 slippage_warn_atr: float = DEFAULT_SLIPPAGE_WARN_ATR
                 ) -> None:
        self._tick_stale_sec = tick_stale_sec
        self._latency_warn_sec = latency_warn_sec
        self._slippage_warn_atr = slippage_warn_atr
        self._last_tick: datetime | None = None
        # Arrival wall clock of the last accepted tick + whether
        # that tick was live-era (stamp near the wall at arrival).
        # A frozen live feed keeps its live-era latch, so the
        # order gate judges it on the wall clock (feed4c); a
        # replay tick far from the wall never latches.
        self._last_tick_arrival: datetime | None = None
        self._live_era = False
        # Latest future-stamped arrival (clock poison).  Kept
        # apart from _last_tick so it can neither read live
        # nor lock real ticks out via the regression guard;
        # cleared by the next accepted sane tick.
        self._future_tick: datetime | None = None
        # Broker market state as last reported by the runner:
        # True = open, False = KNOWN closed, None = unknown.
        self._market_open: bool | None = None
        self._market_open_at: datetime | None = None
        self._latencies: deque[float] = deque(maxlen=MAX_SAMPLES)
        self._slippages: deque[float] = deque(maxlen=MAX_SAMPLES)
        self.orders_placed = 0
        self.fills_recorded = 0

    # Thresholds revalidate at use: a mutated inf/1e12/huge
    # threshold silenced every breach (feed4c audit).
    @property
    def tick_stale_sec(self) -> float:
        return _threshold(getattr(self, "_tick_stale_sec", None),
                          DEFAULT_TICK_STALE_SEC, 86400.0)

    @tick_stale_sec.setter
    def tick_stale_sec(self, value) -> None:
        self._tick_stale_sec = value

    @property
    def latency_warn_sec(self) -> float:
        return _threshold(getattr(self, "_latency_warn_sec", None),
                          DEFAULT_LATENCY_WARN_SEC, 3600.0)

    @latency_warn_sec.setter
    def latency_warn_sec(self, value) -> None:
        self._latency_warn_sec = value

    @property
    def slippage_warn_atr(self) -> float:
        return _threshold(getattr(self, "_slippage_warn_atr", None),
                          DEFAULT_SLIPPAGE_WARN_ATR, 100.0)

    @slippage_warn_atr.setter
    def slippage_warn_atr(self, value) -> None:
        self._slippage_warn_atr = value

    @property
    def live_era(self) -> bool:
        """The last accepted tick arrived live-era (stamp near
        the wall): staleness is a wall-clock question even if
        the feed has since frozen."""
        return getattr(self, "_live_era", False) is True

    def _stamp(self, name: str) -> datetime | None:
        """A stored stamp revalidated at use — a mutated junk
        _last_tick crashed tick_state/describe (feed4c)."""
        return _parse_stamp(getattr(self, name, None))

    def _market_flag(self, now: datetime) -> bool | None:
        """Broker flag, expired when unrefreshed past the TTL
        against a reading at/after its note time.  A reading
        BEFORE the note (historical/replay clock) cannot expire
        a flag noted on the wall clock."""
        flag = getattr(self, "_market_open", None)
        if flag is not True and flag is not False:
            return None
        noted = _parse_stamp(getattr(self, "_market_open_at", None))
        if noted is None:
            return None  # unstampable flag: unknown, fail loud
        if now >= noted and (
                now - noted).total_seconds() > MARKET_FLAG_TTL_SEC:
            return None
        return flag

    # ------------------------------------------------------------ inputs
    def note_tick(self, tick_time) -> None:
        """Record a tick arrival.  Accepts datetime / Timestamp / ISO
        string (the pump's tick['time'] is a datetime)."""
        parsed = _parse_stamp(tick_time)
        if parsed is None:
            return
        # Degenerate stamps never overwrite a good tick:
        # far-future (clock poison — age would clamp live, then
        # the regression guard below would lock real ticks out)
        # and out-of-order arrivals (freshness never regresses).
        # A future arrival is still EVIDENCE: it is recorded as
        # poison so the state reads stale, not no_ticks/live —
        # silently dropping it hid the clock failure.
        wall = datetime.now(timezone.utc)
        if (parsed - wall).total_seconds() > FUTURE_SKEW_SEC:
            future = self._stamp("_future_tick")
            if future is None or parsed > future:
                self._future_tick = parsed
            return
        last = self._stamp("_last_tick")
        if last is not None and parsed <= last:
            return
        self._last_tick = parsed
        self._future_tick = None
        self._last_tick_arrival = wall
        # Live-era latch: a stamp near the wall at arrival is a
        # live feed (a freeze after this is wall-clock stale);
        # a stamp far from the wall is a replay clock.  Once
        # latched live, a later far-from-wall stamp does not
        # unlatch — that IS the frozen/delayed feed shape.
        if abs((wall - parsed).total_seconds()) \
                <= LIVE_ERA_WINDOW_SEC:
            self._live_era = True

    def note_market_open(self, is_open) -> None:
        """Record the broker's market state (True = open, False =
        known closed, None = unknown).  The runner refreshes this
        from the feed's own market check — the same answer the
        order path gates on, so health and execution never read
        two different markets."""
        if is_open is None:
            self._market_open = None
        elif type(is_open) is str:
            word = is_open.strip().lower()
            self._market_open = (
                True if word in ("true", "1", "yes", "open")
                else False if word in ("false", "0", "no", "closed")
                else None)
        elif isinstance(is_open, bool):
            self._market_open = is_open
        elif type(is_open) in (int, float):
            v = _num(is_open)  # huge int: unknown, never a crash
            # Exactly 0/1 only: 2/-1/0.5 read "open" (modes5c)
            # — a junk numeric is unknown, never a market state.
            self._market_open = (bool(v) if v in (0.0, 1.0)
                                 else None)
        else:
            self._market_open = None
        self._market_open_at = datetime.now(timezone.utc)

    @property
    def market_open_state(self) -> bool | None:
        flag = getattr(self, "_market_open", None)
        return flag if flag is True or flag is False else None

    def note_order(self, latency_sec: float) -> None:
        placed = getattr(self, "orders_placed", 0)
        self.orders_placed = (placed + 1 if type(placed) is int
                              and placed >= 0 else 1)
        # A NaN/inf sample poisons mean/max forever and the
        # breach comparison reads False — silence, not health.
        # Negative latency is a clock artifact, not a sample.
        v = _num(latency_sec)
        if v is None:
            return  # "999"/junk unreadable, liars read stored
        if math.isfinite(v) and v >= 0:
            # Clamp, never drop: 1e308 poisoned mean to inf and
            # describe printed a 300-digit latency (config4b);
            # the breach itself must survive the clamp.
            self._latencies.append(min(v, 3600.0))

    def note_fill(self, adverse_slip: float, atr: float) -> None:
        """Adverse slippage in price units + the ATR it is measured
        against.  ATR <= 0 -> the sample is dropped (no ratio)."""
        slip, a = _num(adverse_slip), _num(atr)
        if slip is None or a is None:
            return
        if not math.isfinite(a) or a <= 0 \
                or not math.isfinite(slip):
            return
        ratio = slip / a
        if not math.isfinite(ratio):  # overflow: inf poisons stats
            return
        ratio = max(-1000.0, min(ratio, 1000.0))  # clamp: mean
        # must stay finite while the breach survives (config4b)
        fills = getattr(self, "fills_recorded", 0)
        self.fills_recorded = (fills + 1 if type(fills) is int
                               and fills >= 0 else 1)
        self._slippages.append(ratio)

    # ----------------------------------------------------------- readings
    def tick_age_sec(self, now: datetime | None = None) -> float | None:
        last = self._stamp("_last_tick")
        if last is None:
            return None
        now = _now_or_wall(now)
        if (last - now).total_seconds() > FUTURE_SKEW_SEC:
            # A tick far ahead of the reading clock has no age:
            # clamping to 0.0 claimed a fresh tick (age 0) for
            # clock poison / a reading before the tick.
            return None
        return max(0.0, (now - last).total_seconds())

    def calendar_disagreement(self, now: datetime | None = None) -> str | None:
        """Broker flag vs the engine's weekly calendar, when they differ.

        Returns None when they agree or the broker state is unknown.
        Broker-open-while-calendar-closed means a stale broker flag
        inside the weekly close; broker-closed-while-calendar-open
        usually means a real holiday the weekly calendar does not
        know. Neither changes the state class — both are surfaced
        in :meth:`describe` so the difference is visible, not silent.
        """
        now = _now_or_wall(now)
        raw = getattr(self, "_market_open", None)
        if raw is not True and raw is not False:
            return None
        flag = self._market_flag(now)
        if flag is None:
            # Unrefreshed past the TTL: a stuck flag, named as
            # such — it no longer excuses a stale tick.
            return ("broker market flag expired unrefreshed "
                    f"(>{MARKET_FLAG_TTL_SEC:.0f}s) — treated unknown")
        if flag and not xauusd_market_open(now):
            return "broker says open, calendar says weekly close"
        if not flag and xauusd_market_open(now):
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
        now = _now_or_wall(now)
        age = self.tick_age_sec(now)
        # Future-stamped tick (accepted within skew at arrival,
        # or poison recorded apart): age clamps to 0 and would
        # read live forever.  Clock skew is a feed failure.
        for stamp in (self._stamp("_last_tick"),
                      self._stamp("_future_tick")):
            if stamp is not None and (stamp - now) \
                    .total_seconds() > FUTURE_SKEW_SEC:
                return "stale"
        # Broker known-closed only while its flag is fresh
        # (feed4c: unrefreshed vs an open calendar it expired
        # into a permanent closed_expected).  The calendar's
        # own weekly close needs no refresh.
        known_closed = (self._market_flag(now) is False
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

    def _samples(self, name: str, *, nonneg: bool) -> list:
        # Revalidated at use: a mutated inf/huge sample poisoned
        # mean/max and silenced the breach comparison.
        raw = getattr(self, name, None)
        out = []
        # A mutated string container iterated by character and
        # fabricated samples ("9999" -> four 9s, config4b).
        if not isinstance(raw, (list, tuple, set, frozenset, deque)):
            return out
        cap = 3600.0 if nonneg else 1000.0
        # Stored items only (modes7c): a list/deque subclass
        # whose __iter__ yields calm samples over stored
        # breaches silenced latency/slippage.
        if isinstance(raw, deque):
            stored = list(deque.__iter__(raw))
        elif isinstance(raw, list):
            stored = list(list.__iter__(raw))
        elif isinstance(raw, tuple):
            stored = list(tuple.__iter__(raw))
        elif isinstance(raw, frozenset):
            stored = list(frozenset.__iter__(raw))
        else:
            stored = list(set.__iter__(raw))
        for v in stored[:10000]:
            f = _num(v)
            if f is None:
                continue
            if math.isfinite(f) and (f >= 0 or not nonneg):
                out.append(max(-cap, min(f, cap)))
        return out

    def latency_stats(self) -> dict:
        vals = self._samples("_latencies", nonneg=True)
        return {"n": len(vals),
                "mean": sum(vals) / len(vals) if vals else None,
                "max": max(vals) if vals else None}

    def slippage_stats(self) -> dict:
        vals = self._samples("_slippages", nonneg=False)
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
        now = _now_or_wall(now)
        age = self.tick_age_sec(now)
        state = self.tick_state(now)
        future = self._stamp("_future_tick")
        poisoned = future is not None and (
            future - now).total_seconds() > FUTURE_SKEW_SEC
        if state == "closed_expected":
            tick = (f"tick {age:.0f}s ago — market closed, quote "
                    f"pause expected (not a feed failure)"
                    if age is not None else
                    "no ticks yet — market closed (expected)")
        elif poisoned:
            tick = ("future-stamped tick rejected (clock poison)"
                    if age is None else
                    f"tick {age:.0f}s ago, latest arrival "
                    f"future-stamped (clock poison)")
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
