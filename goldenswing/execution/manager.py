"""Position exit management — the Phase-2 exit machinery as a live
stepper, shared by the paper simulator and the MT5 live manager.

The semantics are exactly ``backtest.harness.simulate_signal_v2``:

- the stop sits ``stop_buffer_atr`` x ATR beyond the raw structural
  invalidation (R is measured on that buffered stop);
- ``partial_frac`` of the position banks at the first liquidity pool
  at least ``partial_min_r`` away;
- once the best excursion reaches ``trail_trigger_r``, the remainder
  trails ``trail_dist_r`` behind the best excursion — levels are set
  from COMPLETED bars only, so a trail set by bar k is first active
  on bar k+1 (causal, identical to the backtest);
- the ``horizon``-bar time stop closes what is left;
- per bar, stops are checked BEFORE the partial (the backtest's
  conservative ordering), and the stop wins ties.

The stepper only DECIDES.  It emits :class:`ExitEvent`s carrying the
triggering level; pricing a fill (spread, gaps) is the executor's
business, and on MT5 the broker's own stop order is the last line of
defence between steps.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from ..backtest.harness import ExitConfig
from .executor import OrderRequest


def _fin(value) -> float | None:
    """Finite float or None — bool/str/bytes/None/NaN/inf are
    absent, never coerced into geometry (mirror of
    executor._finite_positive: a numeric string is a corrupt
    shape, not a producer price — _fin("95") used to return 95.0
    despite this docstring, exec3 audit)."""
    if isinstance(value, (bool, str, bytes)):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return out if math.isfinite(out) else None


def _pos_fin(value) -> float | None:
    out = _fin(value)
    return out if out is not None and out > 0 else None


def _integral(value) -> int | None:
    """Exact int or None — bool/str/NaN/inf/non-integral floats
    are not integers here (int() coercion turned True into
    ticket 1 and raised outright on NaN/inf)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    out = _fin(value)
    if out is None or out != int(out):
        return None
    return int(out)


def _direction(value) -> int | None:
    """+1/-1 as a real int, else None (True == 1 stepped long)."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value in (1, -1) else None


def _cfg_num(obj, name: str, default: float,
             lo: float | None = None) -> float:
    """ExitConfig/TickConfig numeric field read at USE time: a
    config mutated to a string/NaN after construction reads as
    the standing default, never crashes the management path."""
    out = _fin(getattr(obj, name, None))
    if out is None or (lo is not None and out < lo):
        return default
    return out


def _clean_targets(raw) -> tuple[float, ...]:
    if not isinstance(raw, (list, tuple)):
        return ()
    return tuple(t for t in (_pos_fin(x) for x in raw) if t is not None)


@dataclass
class ExitEvent:
    kind: str               # "partial" | "close"
    reason: str             # "partial" | "stop" | "trail" | "timeout"
    volume: float           # lots to close with this event
    level: float | None     # triggering price level (None = market/close)
    wicked_inv: bool = False  # price crossed the RAW invalidation this trade


@dataclass
class TrackedPosition:
    ticket: int
    symbol: str
    direction: int
    volume: float               # remaining lots
    orig_volume: float
    entry_price: float
    signal_bar: int             # bar index of the signal
    entry_bar: int              # bar index of the fill
    invalidation: float         # raw structural level
    stop0: float                # buffered structural stop
    risk_price: float           # |entry - stop0|
    alert_id: str = ""
    #: The signal's target levels (first = the TP the close
    #: classifier measures against).  Adopted positions have none.
    targets: tuple[float, ...] = ()
    partial_price: float | None = None
    partial_done: bool = False
    best_r: float = 0.0
    trail_level: float | None = None
    wicked_inv: bool = False
    closed: bool = False
    #: ATR at entry (0.0 = unknown, e.g. adopted positions) — the
    #: Chandelier / profit-lock ATR legs need it.
    atr: float = 0.0
    #: Never partial this position (adopted: no target book, the
    #: setup is unknown).  Distinct from ``partial_done`` ("a partial
    #: was taken"), which tiered partials also set.
    no_partial: bool = False
    #: Tiered partials fired so far (TickManager only).
    tiers_done: int = 0
    #: Closes counted since entry.  Frame indices die on capped
    #: sliding frames (bar_index pins at cap-1); the horizon
    #: counts closes, index difference is only a floor.
    bars_held: int = 0
    #: Worst adverse excursion in R (panic-candle accounting).
    worst_r: float = 0.0
    #: Scalp position (holding cap applies).
    is_scalp: bool = False
    #: Wall-clock open time (epoch seconds) for the scalp cap.
    opened_at: float | None = None
    #: Min-lot profit-lock applied (one-shot).
    profit_lock_done: bool = False
    #: Realized money banked by partial legs on the LIVE MT5 path
    #: (paper keeps its own _meta banked_pnl).  A partial leg's P&L
    #: is booked into day/week at partial time (RiskGuards
    #: record_partial); the full close then books the remainder
    #: only, and the trade total is banked + remainder.  Without
    #: this, banked legs were invisible to every book.
    #: None once any banked leg's money is unknown — the total
    #: is then unknown, never a partial sum posing as the total.
    banked_pnl: float | None = 0.0
    #: Banked legs, each {"volume", "price", "entry", "stop",
    #: "pnl"} — the audit trail for the close total and the
    #: volume-weighted total R (live/exit.realized_r).
    banked_legs: list = field(default_factory=list)
    #: Step 18 (rulings 2026-10-30 §4): the declared management
    #: horizon + resolved policy managing this position, stamped
    #: at fill from the candidate's management block.  Adopted
    #: positions carry neither (their setup is unknown) — "" both.
    management_horizon: str = ""
    management_policy_id: str = ""

    @property
    def active_stop(self) -> float:
        # Corrupt-state safe: a trail_level mutated to inf/str
        # fabricated an inf stop (or crashed the comparison);
        # junk reads as absent and the structural stop governs.
        # 0.0 = no honest stop on record.
        stop = _pos_fin(self.stop0)
        trail = _pos_fin(self.trail_level)
        d = _direction(self.direction)
        if trail is not None and d is not None and (
                stop is None
                or (d == 1 and trail > stop)
                or (d == -1 and trail < stop)):
            stop = trail
        return stop if stop is not None else 0.0

    @property
    def stop_is_trail(self) -> bool:
        trail = _pos_fin(self.trail_level)
        return trail is not None and self.active_stop == trail


class ExitStepper:
    """Owns the exit state of every tracked position."""

    def __init__(self, exits: ExitConfig | None = None):
        self.exits = exits if isinstance(exits, ExitConfig) \
            else ExitConfig()

    @staticmethod
    def _degenerate(ticket, symbol, direction, entry_bar) -> TrackedPosition:
        """A refused open, marked: closed, zero volume, no risk
        basis.  Callers must not book it as a live position —
        paper closes it immediately at the fill, the tick
        manager keeps only the broker-stop safety net.  Never
        raise into the fill path, never book unmanaged (a
        wrong-side stop used to book risk<0 and step [] forever).
        """
        return TrackedPosition(
            ticket=ticket if ticket is not None else 0,
            symbol=symbol if isinstance(symbol, str) else "",
            direction=direction if direction is not None else 0,
            volume=0.0, orig_volume=0.0, entry_price=0.0,
            signal_bar=entry_bar or 0, entry_bar=entry_bar or 0,
            invalidation=0.0, stop0=0.0, risk_price=0.0,
            partial_done=True, no_partial=True, closed=True)

    def open(self, *, ticket: int, request: OrderRequest,
             fill_price: float, entry_bar: int) -> TrackedPosition:
        ex = self.exits
        tkt = _integral(ticket)
        d = _direction(getattr(request, "direction", None))
        fill = _pos_fin(fill_price)
        stop_loss = _pos_fin(getattr(request, "stop_loss", None))
        volume = _pos_fin(getattr(request, "volume", None))
        symbol = getattr(request, "symbol", None)
        ebar = _integral(entry_bar)
        if ebar is not None and ebar < 0:
            ebar = None
        if tkt is None or tkt <= 0 or d is None or fill is None \
                or fill > 1e7 or stop_loss is None or stop_loss > 1e7 \
                or volume is None or volume > 100.0 or ebar is None \
                or not isinstance(symbol, str) or not symbol.strip() \
                or not any(c.isascii() and c.isalnum() for c in symbol):
            return self._degenerate(tkt, symbol, d, ebar)
        atr = _pos_fin(getattr(request, "atr", None)) or 0.0
        buffer = _cfg_num(ex, "stop_buffer_atr", 0.0, lo=0.0) * atr
        stop0 = _pos_fin(stop_loss - d * buffer) \
            if math.isfinite(buffer) else None
        risk = _pos_fin((fill - stop0) * d) if stop0 is not None else None
        if stop0 is None or risk is None:
            # Buffered stop non-positive / overflowed, or the fill
            # is through the stop (risk <= 0): no honest R basis
            # exists — refuse rather than book unmanaged.
            return self._degenerate(tkt, symbol, d, ebar)
        targets = _clean_targets(getattr(request, "targets", None))
        partial_price: float | None = None
        frac = _fin(getattr(ex, "partial_frac", None))
        if frac is not None and frac > 0:
            min_r = _cfg_num(ex, "partial_min_r", 1.0, lo=0.0)
            ahead = sorted(
                (p for p in targets
                 if (p - fill) * d >= min_r * risk),
                key=lambda p: abs(p - fill))
            if ahead:
                partial_price = float(ahead[0])
        signal_bar = _integral(getattr(request, "bar_index", None))
        if signal_bar is None or signal_bar < 0:
            signal_bar = ebar or 0
        alert_id = getattr(request, "alert_id", "")
        return TrackedPosition(
            ticket=tkt, symbol=symbol, direction=d,
            alert_id=alert_id if isinstance(alert_id, str) else "",
            volume=volume, orig_volume=volume,
            entry_price=fill, signal_bar=signal_bar,
            entry_bar=ebar if ebar is not None else signal_bar,
            invalidation=stop_loss, stop0=stop0, risk_price=risk,
            targets=targets, partial_price=partial_price, atr=atr)

    def step(self, pos: TrackedPosition, bar: dict,
             bar_index: int) -> list[ExitEvent]:
        """Advance one position over one bar.  ``bar`` needs
        open/high/low/close.  Mutates ``pos`` (trail, partial flag,
        remaining volume on emitted events is the caller's to apply
        via :meth:`apply`)."""
        # Validate/clean EVERY field before any mutation: corrupt
        # state (trail_level/partial_price/orig_volume as strings,
        # best_r=inf, bars_held/signal_bar junk) used to crash
        # AFTER partial_done was burned, or fabricate an inf
        # trail close.  Junk excursion/level fields read as
        # absent; junk core geometry reads as an absent bar.
        d = _direction(getattr(pos, "direction", None))
        risk = _pos_fin(getattr(pos, "risk_price", None))
        entry = _pos_fin(getattr(pos, "entry_price", None))
        volume = _pos_fin(getattr(pos, "volume", None))
        orig = _pos_fin(getattr(pos, "orig_volume", None))
        invalidation = _pos_fin(getattr(pos, "invalidation", None))
        stop0 = _pos_fin(getattr(pos, "stop0", None))
        if getattr(pos, "closed", True) is True or d is None \
                or None in (risk, entry, volume, orig, invalidation,
                            stop0):
            return []
        # Exec5 coherence: closed="false" (truthy) left the
        # position unmanaged; a wrong-side stop0 emitted a
        # fabricated-profit close; volume>orig dispatched
        # oversize.  Junk closed reads open, incoherent stop
        # refuses the step, volume caps at orig.
        pos.closed = False
        if (entry - stop0) * d <= 0 or entry > 1e7 or stop0 > 1e7:
            return []
        volume = min(volume, orig)
        if not isinstance(bar, dict):
            return []
        o = _pos_fin(bar.get("open"))
        h = _pos_fin(bar.get("high"))
        l = _pos_fin(bar.get("low"))
        c = _pos_fin(bar.get("close"))
        if None in (o, h, l, c) or h < l or max(o, h, l, c) > 1e7:
            # Corrupt bar = absent: no stop/partial/trail read and
            # it does not count toward the horizon.
            return []
        ex = self.exits
        best_r = _fin(getattr(pos, "best_r", None))
        pos.best_r = best_r if best_r is not None and best_r > 0 else 0.0
        pos.trail_level = _pos_fin(getattr(pos, "trail_level", None))
        pos.partial_price = _pos_fin(getattr(pos, "partial_price", None))
        bars_held = _integral(getattr(pos, "bars_held", None))
        pos.bars_held = bars_held if bars_held is not None \
            and bars_held >= 0 else 0
        signal_bar = _integral(getattr(pos, "signal_bar", None))
        if signal_bar is not None:
            pos.signal_bar = signal_bar
        pos.volume, pos.orig_volume = volume, orig
        pos.entry_price, pos.risk_price = entry, risk
        pos.invalidation, pos.stop0 = invalidation, stop0

        if (d == 1 and l < invalidation) or (d == -1 and h > invalidation):
            pos.wicked_inv = True

        # 1. stops first — buffered structural stop or the trail level
        #    set from bars BEFORE this one.
        stop = pos.active_stop
        stop_hit = l <= stop if d == 1 else h >= stop
        if stop_hit:
            pos.closed = True
            return [ExitEvent(
                "close", "trail" if pos.stop_is_trail else "stop",
                volume, stop, pos.wicked_inv)]

        events: list[ExitEvent] = []
        remaining = volume
        # 2. partial bank at the first liquidity pool
        if not pos.partial_done and pos.partial_price is not None:
            crossed = h >= pos.partial_price if d == 1 \
                else l <= pos.partial_price
            if crossed:
                frac = _fin(getattr(ex, "partial_frac", None))
                vol = (min(max(frac, 0.0), 1.0)
                       if frac is not None else 0.0) * orig
                vol = min(vol, volume)
                if vol > 0 and math.isfinite(vol):
                    # Zero-volume partial (frac 0/junk) banks
                    # nothing — never emit it or burn the one
                    # partial slot on it (mgmt2 lane).
                    pos.partial_done = True
                    # Order4c: a same-bar timeout closes only
                    # what the partial left, never the pre-
                    # partial volume a second time.
                    remaining = max(0.0, volume - vol)
                    if remaining <= 0:
                        # Exec5: full-size partial is a close —
                        # volume 0 / closed False stepped [] forever.
                        pos.closed = True
                        events.append(ExitEvent(
                            "close", "partial", vol,
                            pos.partial_price, pos.wicked_inv))
                    else:
                        events.append(ExitEvent(
                            "partial", "partial", vol,
                            pos.partial_price, pos.wicked_inv))
        # 3. trailing update from THIS bar's excursion (active next bar)
        fav = h if d == 1 else l
        excursion = _fin(d * (fav - entry) / risk)
        if excursion is not None:
            pos.best_r = min(max(pos.best_r, excursion), 1e6)
        trigger = _cfg_num(ex, "trail_trigger_r", 1.5, lo=0.0)
        if pos.best_r >= trigger:
            dist = _cfg_num(ex, "trail_dist_r", 1.0, lo=0.0)
            lvl = _pos_fin(entry + d * (pos.best_r - dist) * risk)
            if lvl is not None and (pos.trail_level is None
                                    or (d == 1 and lvl > pos.trail_level)
                                    or (d == -1
                                        and lvl < pos.trail_level)):
                pos.trail_level = lvl
        # 4. time stop: horizon bars after the SIGNAL bar (backtest parity)
        pos.bars_held += 1
        horizon = _integral(getattr(ex, "horizon", None))
        if horizon is None or horizon < 1:
            horizon = 72
        idx = _integral(bar_index)
        age = pos.bars_held
        if idx is not None and signal_bar is not None:
            age = max(idx - signal_bar, pos.bars_held)
        if age >= horizon:
            pos.closed = True
            if remaining > 0:
                events.append(ExitEvent(
                    "close", "timeout", remaining, None,
                    pos.wicked_inv))
        return events

    @staticmethod
    def apply(pos: TrackedPosition, event: ExitEvent) -> None:
        """Reduce the tracked volume after an event was executed."""
        kind = getattr(event, "kind", None)
        # Exec5 idempotency: same event object applied twice
        # drained volume twice.
        seen = getattr(pos, "_applied_event_ids", None)
        if seen is None:
            seen = set()
            try:
                pos._applied_event_ids = seen
            except Exception:  # noqa: BLE001
                seen = None
        if seen is not None:
            if id(event) in seen:
                return
            seen.add(id(event))
        if kind == "partial":
            vol = _pos_fin(getattr(event, "volume", None))
            current = _pos_fin(getattr(pos, "volume", None))
            if vol is None or current is None:
                return
            pos.volume = max(0.0, current - min(vol, current))
        elif kind == "close":
            pos.volume = 0.0
            pos.closed = True
