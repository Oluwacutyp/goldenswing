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
    """Finite float or None — bool/str/None/NaN/inf are absent,
    never coerced into geometry."""
    if isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _pos_fin(value) -> float | None:
    out = _fin(value)
    return out if out is not None and out > 0 else None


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
        stop = self.stop0
        if self.trail_level is not None:
            if (self.direction == 1 and self.trail_level > stop) or \
                    (self.direction == -1 and self.trail_level < stop):
                stop = self.trail_level
        return stop

    @property
    def stop_is_trail(self) -> bool:
        return self.active_stop == self.trail_level \
            and self.trail_level is not None


class ExitStepper:
    """Owns the exit state of every tracked position."""

    def __init__(self, exits: ExitConfig | None = None):
        self.exits = exits or ExitConfig()

    def open(self, *, ticket: int, request: OrderRequest,
             fill_price: float, entry_bar: int) -> TrackedPosition:
        ex = self.exits
        d = request.direction
        atr = _pos_fin(request.atr) or 0.0
        buf_atr = _pos_fin(ex.stop_buffer_atr) or 0.0
        buffer = buf_atr * atr
        stop0 = request.stop_loss - d * buffer
        risk = (fill_price - stop0) * d
        partial_price: float | None = None
        if risk > 0 and ex.partial_frac > 0:
            ahead = sorted(
                (p for p in (_pos_fin(t) for t in (request.targets or ()))
                 if p is not None
                 and (p - fill_price) * d >= ex.partial_min_r * risk),
                key=lambda p: abs(p - fill_price))
            if ahead:
                partial_price = float(ahead[0])
        return TrackedPosition(
            ticket=ticket, symbol=request.symbol, direction=d,
            alert_id=request.alert_id,
            volume=request.volume, orig_volume=request.volume,
            entry_price=fill_price, signal_bar=request.bar_index,
            entry_bar=entry_bar, invalidation=request.stop_loss,
            stop0=stop0, risk_price=risk,
            targets=tuple(t for t in
                          (_pos_fin(x) for x in (request.targets or ()))
                          if t is not None),
            partial_price=partial_price, atr=atr)

    def step(self, pos: TrackedPosition, bar: dict,
             bar_index: int) -> list[ExitEvent]:
        """Advance one position over one bar.  ``bar`` needs
        open/high/low/close.  Mutates ``pos`` (trail, partial flag,
        remaining volume on emitted events is the caller's to apply
        via :meth:`apply`)."""
        if pos.closed or pos.direction not in (1, -1) \
                or _pos_fin(pos.risk_price) is None \
                or _pos_fin(pos.entry_price) is None \
                or _pos_fin(pos.volume) is None \
                or _fin(pos.invalidation) is None \
                or _fin(pos.stop0) is None:
            return []
        ex = self.exits
        d = pos.direction
        if not isinstance(bar, dict):
            return []
        o = _pos_fin(bar.get("open"))
        h = _pos_fin(bar.get("high"))
        l = _pos_fin(bar.get("low"))
        c = _pos_fin(bar.get("close"))
        if None in (o, h, l, c) or h < l:
            # Corrupt bar = absent: no stop/partial/trail read and
            # it does not count toward the horizon.
            return []

        if (d == 1 and l < pos.invalidation) or (d == -1 and h > pos.invalidation):
            pos.wicked_inv = True

        # 1. stops first — buffered structural stop or the trail level
        #    set from bars BEFORE this one.
        stop = pos.active_stop
        stop_hit = l <= stop if d == 1 else h >= stop
        if stop_hit:
            pos.closed = True
            return [ExitEvent(
                "close", "trail" if pos.stop_is_trail else "stop",
                pos.volume, stop, pos.wicked_inv)]

        events: list[ExitEvent] = []
        # 2. partial bank at the first liquidity pool
        if not pos.partial_done and pos.partial_price is not None:
            crossed = h >= pos.partial_price if d == 1 else l <= pos.partial_price
            if crossed:
                frac = _fin(ex.partial_frac)
                vol = (min(max(frac, 0.0), 1.0)
                       if frac is not None else 0.0) * pos.orig_volume
                vol = min(vol, pos.volume)
                if vol > 0:
                    # Zero-volume partial (frac 0/junk) banks
                    # nothing — never emit it or burn the one
                    # partial slot on it (mgmt2 lane).
                    pos.partial_done = True
                    events.append(ExitEvent(
                        "partial", "partial", vol,
                        pos.partial_price, pos.wicked_inv))
        # 3. trailing update from THIS bar's excursion (active next bar)
        fav = h if d == 1 else l
        pos.best_r = max(pos.best_r, d * (fav - pos.entry_price) / pos.risk_price)
        if pos.best_r >= ex.trail_trigger_r:
            lvl = pos.entry_price + d * (pos.best_r - ex.trail_dist_r) * pos.risk_price
            if pos.trail_level is None \
                    or (d == 1 and lvl > pos.trail_level) \
                    or (d == -1 and lvl < pos.trail_level):
                pos.trail_level = lvl
        # 4. time stop: horizon bars after the SIGNAL bar (backtest parity)
        pos.bars_held += 1
        horizon = ex.horizon if isinstance(ex.horizon, int) \
            and not isinstance(ex.horizon, bool) and ex.horizon >= 1 \
            else 72
        idx = bar_index if isinstance(bar_index, int) \
            and not isinstance(bar_index, bool) else pos.signal_bar
        if max(idx - pos.signal_bar,
               pos.bars_held) >= horizon:
            pos.closed = True
            events.append(ExitEvent("close", "timeout", pos.volume, None,
                                    pos.wicked_inv))
        return events

    @staticmethod
    def apply(pos: TrackedPosition, event: ExitEvent) -> None:
        """Reduce the tracked volume after an event was executed."""
        if event.kind == "partial":
            vol = _pos_fin(event.volume)
            if vol is None:
                return
            pos.volume = max(0.0, pos.volume - min(vol, pos.volume))
        elif event.kind == "close":
            pos.volume = 0.0
