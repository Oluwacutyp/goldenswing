"""PaperExecutor — a simulated broker driven by bars.

Orders placed now fill at the NEXT bar's open, adjusted by half the
round-trip spread cost (the other half is charged on exit) — the same
$0.45/oz cost model as the backtest harness.  Open positions are
managed by the shared Phase-2 :class:`ExitStepper` (buffered
structural stop, partial bank at the first pool, trail after +1.5R,
72-bar time stop), so a paper trade lives and dies by exactly the
rules the backtest validated.

Every close is reported through the ``on_close`` callback as a
:class:`CloseRecord` (and returned from :meth:`advance` as events) —
that is the feed the trade journal and the risk guards consume.
Nothing here pretends to be a real fill: it is a simulation, labelled
as one everywhere it surfaces.
"""
from __future__ import annotations

import math
import unicodedata
from dataclasses import dataclass
from dataclasses import fields as _dc_fields

from ..backtest.harness import COST_PER_OZ, ExitConfig
from .executor import (
    AccountState,
    Executor,
    OrderRequest,
    OrderResult,
    Position,
    _finite_positive,
    validate_order_request,
)
from .manager import (
    ExitEvent,
    ExitStepper,
    TrackedPosition,
    _clean_targets,
    _direction,
    _fin,
    _integral,
    _pos_fin,
)
from .risk import SymbolSpec, gold_spec


@dataclass
class CloseRecord:
    ticket: int
    alert_id: str
    symbol: str
    direction: int
    entry_price: float
    exit_price: float           # final tranche's exit price
    reason: str                 # stop | trail | timeout | manual
    pnl_money: float            # total, incl. banked partials
    r_net: float                # pnl / initial money at risk
    hold_bars: int              # exit bar - signal bar (backtest parity)
    partial_taken: bool = False
    wicked_inv: bool = False


@dataclass
class _Meta:
    alert_id: str = ""
    magic: int = 0
    open_time: object = None
    banked_pnl: float = 0.0
    initial_risk_money: float = 0.0
    final_reason: str = ""


def _ticket(value) -> int | None:
    """Integral positive ticket or None (True used to hit ticket 1)."""
    out = _integral(value)
    return out if out is not None and out > 0 else None


_CONFUSABLES = {
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u03bf": "o", "\u03b1": "a", "\u043d": "h",
    "\u043a": "k", "\u043c": "m", "\u0442": "t",
    "\u0432": "b", "\u0454": "e", "\u0455": "s",
}


def _alert_identity(value) -> str:
    """Candidate identity canonicalized (exec7c): case /
    fullwidth / homoglyph / zero-width / word-joiner /
    combining respellings of one alert_id queued a second
    exposure past the duplicate guard."""
    if not isinstance(value, str):
        return ""
    decomposed = unicodedata.normalize(
        "NFKD", str.__str__(value))
    kept = []
    for c in decomposed:
        if unicodedata.category(c) in ("Cf", "Mn", "Me"):
            continue
        c = _CONFUSABLES.get(c, c)
        # Size7c: separator respellings ("a_1" / "a 1" for
        # "a-1") are one candidate, never a second exposure.
        kept.append("-" if c.isspace() or c == "_" else c)
    parts = []
    for part in "".join(kept).casefold().split("-"):
        if not part:
            continue
        # "a1.0" is the integral-float respelling of "a1".
        if part.endswith(".0") and part[:-2].isalnum():
            part = part[:-2]
        parts.append(part)
    return "-".join(parts)


def _on_spec_grid(spec, volume) -> bool:
    """Volume on the spec's broker grid inside its envelope
    (size7c): an off-grid / below-minimum / above-maximum paper
    volume booked a position no broker could hold, and its
    partial legs banked dust off every grid.  A junk spec grid
    refuses — no assumed grid mints lots."""
    vol = _pos_fin(volume)
    vmin = _pos_fin(getattr(spec, "volume_min", None))
    vmax = _pos_fin(getattr(spec, "volume_max", None))
    step = _pos_fin(getattr(spec, "volume_step", None))
    if vol is None or vmin is None or vmax is None \
            or step is None or not 0.001 <= vmin <= vmax <= 100.0 \
            or not 0.001 <= step <= 1.0 \
            or not vmin - 1e-12 <= vol <= vmax + 1e-12:
        return False
    q = round(vol / step)
    return q >= 1 and abs(q * step - vol) <= 1e-9


def _snapshot_request(request) -> OrderRequest | None:
    """The validated shape, captured once (exec7c TOCTOU):
    a request subclass whose volume property claimed 0.01
    while __dict__ stored 100 validated at 0.01 and booked
    100 lots through the __dict__ copy.  Every field is read
    exactly once into a plain OrderRequest; that snapshot is
    what gets validated, margined and booked."""
    try:
        def _field(name, default=None):
            return getattr(request, name, default)

        def _num_or_raw(name):
            raw = _field(name)
            num = _pos_fin(raw)
            return num if num is not None else raw

        targets_raw = _field("targets")
        if isinstance(targets_raw, list):
            targets = list(list.__iter__(targets_raw))[:64]
        elif isinstance(targets_raw, tuple):
            targets = list(tuple.__iter__(targets_raw))[:64]
        else:
            targets = []
        symbol = _field("symbol")
        alert = _field("alert_id", "")
        comment = _field("comment", "")
        kind = _field("order_kind", "market")
        direction_raw = _field("direction")
        return OrderRequest(
            symbol=str.__str__(symbol)
            if isinstance(symbol, str) else symbol,
            direction=_direction(direction_raw)
            if _direction(direction_raw) is not None
            else direction_raw,
            volume=_num_or_raw("volume"),
            stop_loss=_num_or_raw("stop_loss"),
            entry_ref=_fin(_field("entry_ref", 0.0)) or 0.0,
            take_profit=_pos_fin(_field("take_profit")),
            targets=[_pos_fin(t) if _pos_fin(t) is not None else t
                     for t in targets],
            atr=_fin(_field("atr", 0.0)) or 0.0,
            risk_money=_fin(_field("risk_money", 0.0)) or 0.0,
            alert_id=str.__str__(alert)
            if isinstance(alert, str) else "",
            bar_index=_integral(_field("bar_index", 0)) or 0,
            magic=_integral(_field("magic", 0)) or 0,
            comment=str.__str__(comment)
            if isinstance(comment, str) else "",
            order_kind=str.__str__(kind)
            if isinstance(kind, str) else "market",
            order_price=_fin(_field("order_price", 0.0)) or 0.0,
            is_scalp=_field("is_scalp", False) is True)
    except Exception:  # noqa: BLE001 - unreadable request shape
        return None


def _valid_bar(bar) -> tuple[int, float, float, float, float] | None:
    """(index, open, high, low, close) for a sane bar, else None.

    A corrupt bar is ABSENT (exec3 audit): a NaN bar used to fill
    at NaN and poison the balance forever, a crossed/negative/inf
    bar filled at fabricated prices, a missing key / string open /
    NaN index raised mid-pump after earlier fills had booked.
    """
    if not isinstance(bar, dict):
        return None
    idx = _integral(dict.get(bar, "index"))
    o, h, l, c = (_pos_fin(dict.get(bar, k))
                  for k in ("open", "high", "low", "close"))
    # Exec6c coherence: open/close outside [low, high] or
    # outside the price envelope filled/closed at fabricated
    # prices (open=200 on a 90-110 bar filled at 200) while
    # the stepper refused the same bar — the pump and the
    # manager must read one bar truth.  A negative index is
    # not a bar either.
    if idx is None or idx < 0 or None in (o, h, l, c) or h < l \
            or not l <= o <= h or not l <= c <= h \
            or max(o, h, l, c) > 1e7 or min(o, h, l, c) < 1e-4:
        return None
    return idx, o, h, l, c


class PaperExecutor(Executor):
    #: Standing book a junk constructor balance reads as.  The
    #: Exness subclass overrides it with its own $12 book — a
    #: junk balance there must never resurrect as $10,000.
    _standing_balance = 10_000.0

    def __init__(self, spec: SymbolSpec | None = None, *,
                 balance: float = 10_000.0,
                 spread_cost: float = COST_PER_OZ,
                 exits: ExitConfig | None = None,
                 on_close=None, on_fill=None):
        self._spec = spec if isinstance(spec, SymbolSpec) else gold_spec()
        # Junk constructor money/spread reads as the standing
        # default, never NaN equity or a fabricated edge (a
        # negative spread paid the trader to enter).
        bal = _fin(balance)
        # A finite zero/negative balance is a REAL blown book
        # (stop-out floored it, import_state preserves it) —
        # never resurrect it as a funded default: place_order
        # refuses it as blown.  Only junk/nonfinite or a
        # magnitude-corrupt positive balance (nobody funded
        # 1e15) reads as the standing default.
        standing = _fin(getattr(type(self), "_standing_balance",
                                None))
        if standing is None or not 0.0 < standing <= 1e12:
            standing = 10_000.0
        self._balance = bal if bal is not None \
            and bal <= 1e12 else standing
        spread = _fin(spread_cost)
        if spread is None or spread > 100.0:
            # A $1e9/oz spread filled longs at 1e9 and shorts
            # below zero; corrupt cost reads as the standing one.
            spread = COST_PER_OZ
        self._half_spread = max(spread, 0.0) / 2.0
        self._stepper = ExitStepper(exits)
        self.on_close = on_close      # callable(CloseRecord) | None
        self.on_fill = on_fill        # callable(Position) | None
        self._next_ticket = 1
        self._pending_orders: list[tuple[int, OrderRequest]] = []
        self._pending_closes: list[tuple[int, float | None]] = []
        self._tracked: dict[int, TrackedPosition] = {}
        self._meta: dict[int, _Meta] = {}
        self._last_close: dict[str, float] = {}
        self.closed: list[CloseRecord] = []
        self._callback_errors: list[Exception] = []

    # ------------------------------------------------------------ helpers
    def _money(self, distance: float, volume: float) -> float:
        dist, vol = _fin(distance), _pos_fin(volume)
        if dist is None or vol is None:
            return 0.0
        out = _fin(self._spec.money_for_move(abs(dist), vol))
        return out if out is not None else 0.0

    def _pnl(self, direction: int, entry: float, price: float,
             volume: float) -> float | None:
        dist = _fin((price - entry) * direction)
        if dist is None:
            return None
        money = self._money(dist, volume)
        return money if dist >= 0 else -money

    def _exit_price(self, raw: float, direction: int) -> float:
        return raw - direction * self._half_spread

    def _fire(self, callback, arg) -> None:
        """Invoke a user callback without letting its failure
        corrupt the pump: pending work is already consumed, the
        rest of the bar still processes, and the first error
        re-raises from advance() once state is consistent (an
        on_fill raise used to double-fill on the next bar)."""
        if callback is None:
            return
        try:
            callback(arg)
        except Exception as exc:  # noqa: BLE001 - re-raised by advance()
            self._callback_errors.append(exc)

    def _meta_for(self, ticket: int) -> _Meta:
        meta = self._meta.get(ticket)
        if meta is None:
            meta = self._meta[ticket] = _Meta()
        return meta

    # -------------------------------------------------------- Executor API
    def account_state(self) -> AccountState:
        balance = _fin(self._balance)
        balance = balance if balance is not None else 0.0
        floating = 0.0
        try:
            tracked = list(dict.values(self._tracked)) \
                if isinstance(self._tracked, dict) else []
        except Exception:  # noqa: BLE001 - unreadable book
            tracked = []
        for pos in tracked:
            d = _direction(getattr(pos, "direction", None))
            entry = _pos_fin(getattr(pos, "entry_price", None))
            volume = _pos_fin(getattr(pos, "volume", None))
            if d is None or entry is None or volume is None:
                continue
            # Exec7c: a mutated 1000-lot volume minted floating
            # equity; the book caps at orig / envelope.
            _orig = _pos_fin(getattr(pos, "orig_volume", None))
            volume = min(volume, _orig if _orig is not None
                         else 100.0, 100.0)
            _sym = getattr(pos, "symbol", "")
            last = _pos_fin(dict.get(self._last_close, _sym, entry)
                            if isinstance(self._last_close, dict)
                            else entry) or entry
            # Exec6c: a mutated/imported last_close at 1e12
            # minted floating equity from nothing.
            if last > 1e7 or abs(last - entry) > entry * 0.5:
                last = entry
            pnl = self._pnl(d, entry, last, volume)
            if pnl is not None:
                floating += pnl
        equity = balance + floating
        if not math.isfinite(equity):
            equity = balance
        return AccountState(balance=balance, equity=equity,
                            free_margin=equity)

    def symbol_spec(self, symbol: str) -> SymbolSpec:
        if symbol != self._spec.name:
            raise KeyError(f"paper executor trades {self._spec.name}, "
                           f"not {symbol}")
        return self._spec

    def positions(self, symbol: str | None = None) -> list[Position]:
        out = []
        _seen_pos: set[int] = set()
        _items = list(dict.items(self._tracked)) \
            if isinstance(self._tracked, dict) else []
        for ticket, pos in _items:
            # Exec7c: junk ticket keys / the same position
            # object aliased under two tickets double-counted
            # the book.
            if type(ticket) is not int or ticket <= 0 \
                    or id(pos) in _seen_pos:
                continue
            _seen_pos.add(id(pos))
            _pos_sym = getattr(pos, "symbol", None)
            if isinstance(_pos_sym, str):
                _pos_sym = str.__str__(_pos_sym)
            if symbol is not None and _pos_sym != symbol:
                continue
            meta = dict.get(self._meta, ticket) \
                if isinstance(self._meta, dict) else None
            meta = meta or _Meta()
            entry = _pos_fin(getattr(pos, "entry_price", None)) or 0.0
            volume = min(_pos_fin(getattr(pos, "volume", None))
                         or 0.0, 100.0)
            stop = pos.active_stop
            out.append(Position(
                ticket=ticket, symbol=_pos_sym,
                direction=_direction(pos.direction) or 0,
                volume=volume, entry_price=entry,
                sl=stop, magic=meta.magic,
                alert_id=meta.alert_id, open_time=meta.open_time,
                risk_money=self._money(abs(entry - stop), volume)))
        return out

    def place_order(self, request: OrderRequest) -> OrderResult:
        if not isinstance(request, OrderRequest):
            return OrderResult(False, message="not an OrderRequest",
                               reason_code="order.invalid_request")
        # Snapshot once (exec7c): validate/margin/book all
        # judge the same captured shape.
        request = _snapshot_request(request)
        if request is None:
            return OrderResult(False, message="not an OrderRequest",
                               reason_code="order.invalid_request")
        refusal = validate_order_request(request)
        if refusal is not None:
            return refusal
        # Blown book: a finite balance <= 0 (or an unmeasurable
        # one) takes no new risk — the Exness subclass refuses
        # the same state with its margin checks; the base paper
        # book must not be softer (import_state can restore a
        # blown balance into either).
        _bal = _fin(self._balance)
        if _bal is None or _bal <= 0:
            return OrderResult(
                False, message="account blown (balance <= 0) — "
                               "no new risk on a blown book")
        # Size6c: the same candidate twice is ONE exposure — a
        # duplicate alert_id already pending or open refuses
        # named instead of doubling the position (the live path
        # dedups by fingerprint; paper must not be softer).
        if not _on_spec_grid(self._spec, request.volume):
            return OrderResult(
                False, message=f"volume {request.volume!r} is "
                "off the broker volume grid / outside the spec "
                "envelope — no paper lots minted off-grid",
                reason_code="order.invalid_volume")
        alert = _alert_identity(request.alert_id)
        # Size7c: the duplicate scan judges STORED containers —
        # a lying/hostile pending book that dies mid-iteration
        # refuses named instead of crashing or waving a second
        # exposure through.
        try:
            _pending = list(list.__iter__(self._pending_orders)) \
                if isinstance(self._pending_orders, list) else None
            _tracked_keys = list(dict.keys(self._tracked)) \
                if isinstance(self._tracked, dict) else None
            _meta_ok = isinstance(self._meta, dict)
        except Exception:  # noqa: BLE001 - hostile book
            _pending = _tracked_keys = None
            _meta_ok = False
        if _pending is None or _tracked_keys is None or not _meta_ok:
            return OrderResult(
                False, message="pending/open book unreadable — "
                "duplicate exposure cannot be ruled out",
                reason_code="order.duplicate_candidate")
        def _same_shape(r) -> bool:
            # Empty-alert identity: the candidate SHAPE is the
            # identity — the identical order twice is one
            # exposure, alert id or not (size7c).
            return (
                _alert_identity(getattr(r, "symbol", ""))
                == _alert_identity(request.symbol)
                and getattr(r, "direction", None)
                == request.direction
                and _pos_fin(getattr(r, "volume", None))
                == _pos_fin(request.volume)
                and _pos_fin(getattr(r, "stop_loss", None))
                == _pos_fin(request.stop_loss)
                and _pos_fin(getattr(r, "entry_ref", None))
                == _pos_fin(request.entry_ref)
                and _integral(getattr(r, "bar_index", None))
                == _integral(request.bar_index))
        _dup = any(
            _alert_identity(getattr(r, "alert_id", "")) == alert
            if alert else _same_shape(r)
            for _t, r in _pending if isinstance(r, OrderRequest))
        if not _dup:
            for t in _tracked_keys:
                _m = dict.get(self._meta, t) or _Meta()
                if alert:
                    _dup = _alert_identity(
                        getattr(_m, "alert_id", "")) == alert
                else:
                    _pos = dict.get(self._tracked, t)
                    _dup = _pos is not None and (
                        not _alert_identity(
                            getattr(_m, "alert_id", ""))
                        and _alert_identity(
                            getattr(_pos, "symbol", ""))
                        == _alert_identity(request.symbol)
                        and getattr(_pos, "direction", None)
                        == request.direction
                        and _pos_fin(getattr(
                            _pos, "orig_volume", None))
                        == _pos_fin(request.volume)
                        and _integral(getattr(
                            _pos, "signal_bar", None))
                        == _integral(request.bar_index))
                if _dup:
                    break
        if _dup:
            return OrderResult(
                False, message=f"duplicate candidate {alert!r} "
                "already pending/open — one exposure per alert",
                reason_code="order.duplicate_candidate")
        entry_ref = _pos_fin(request.entry_ref)
        if entry_ref is not None and \
                (entry_ref - request.stop_loss) * request.direction <= 0:
            return OrderResult(
                False, message="stop is on the wrong side of the entry "
                               "reference — no honest size exists")
        ticket = _ticket(self._next_ticket) or 1
        taken = set(self._tracked) | {t for t, _ in self._pending_orders}
        while ticket in taken:
            ticket += 1
        self._next_ticket = ticket + 1
        # The snapshot is already a plain copy; a later caller
        # mutation cannot rewrite the pending order.
        self._pending_orders.append((ticket, request))
        return OrderResult(True, ticket=ticket, volume=request.volume,
                           message="queued — fills at next bar open (paper)")

    def modify_sl(self, ticket: int, sl: float,
                  tp: float | None = None) -> OrderResult:
        tkt = _ticket(ticket)
        if tkt is None or not _finite_positive(sl):
            return OrderResult(
                False, ticket=tkt,
                message=f"modify_sl refused: sl {sl!r} is not a "
                        f"finite positive price",
                reason_code="order.invalid_stops")
        if tp is not None and not _finite_positive(tp):
            return OrderResult(
                False, ticket=tkt,
                message=f"modify_sl refused: tp {tp!r} is not a "
                        f"finite positive price",
                reason_code="order.invalid_stops")
        pos = self._tracked.get(tkt)
        if pos is None:
            return OrderResult(False, message=f"no open position {tkt}")
        d = _direction(pos.direction)
        entry = _pos_fin(pos.entry_price)
        if d is None or entry is None \
                or getattr(pos, "closed", False) is True:
            return OrderResult(False, ticket=tkt,
                               message="position geometry is degenerate")
        new_sl = _pos_fin(sl)
        # Never widen against the ACTIVE stop (trail included):
        # 89.5 -> 50 rewrote risk 107 -> 502, and 95 under a 105
        # trail returned ok while the stop never moved (a lie).
        active = pos.active_stop
        if active > 0 and ((d == 1 and new_sl < active)
                           or (d == -1 and new_sl > active)):
            return OrderResult(
                False, ticket=tkt,
                message=f"modify_sl refused: {new_sl} widens the "
                        f"active stop {active}",
                reason_code="order.invalid_stops")
        # Wrong side of the market: a long stop at/above the last
        # close (entry when no close is known) is not protection.
        ref = _pos_fin(dict.get(self._last_close, pos.symbol)
                       if isinstance(self._last_close, dict)
                       else None) or entry
        if (d == 1 and new_sl >= ref) or (d == -1 and new_sl <= ref):
            return OrderResult(
                False, ticket=tkt,
                message=f"modify_sl refused: {new_sl} is on the "
                        f"wrong side of {ref}",
                reason_code="order.invalid_stops")
        if tp is not None and (_pos_fin(tp) - ref) * d <= 0:
            return OrderResult(
                False, ticket=tkt,
                message=f"modify_sl refused: tp {tp} is on the "
                        f"wrong side of {ref}",
                reason_code="order.invalid_stops")
        pos.stop0 = new_sl   # manual stop replaces the structural one
        if tp is not None:
            # Exec6c: the TP leg was validated then silently
            # dropped — ok=True with no target booked.  It
            # rides as the position's target book.
            pos.targets = (_pos_fin(tp),)
        return OrderResult(True, ticket=tkt,
                           message="stop updated (paper)")

    def close_position(self, ticket: int,
                       volume: float | None = None) -> OrderResult:
        tkt = _ticket(ticket)
        if volume is not None and not _finite_positive(volume):
            return OrderResult(
                False, ticket=tkt,
                message=f"close volume {volume!r} is not a finite "
                        f"positive lot size",
                reason_code="order.invalid_close_volume")
        if tkt is None or tkt not in self._tracked:
            return OrderResult(False, message=f"no open position {ticket}")
        # Exec6c: an oversize / duplicate close queue (100 lots
        # + a full close on a 0.10 position) booked whatever
        # the pump capped it to.  Pending closes may not claim
        # more than the position holds.
        current = _pos_fin(self._tracked[tkt].volume)
        if current is None:
            return OrderResult(False, ticket=tkt,
                               message="position volume degenerate")
        claimed = 0.0
        for _t, _v in list(self._pending_closes):
            if _t == tkt:
                _cv = _pos_fin(_v) if _v is not None else current
                # Exec7c: a mutated negative claim refunded the
                # close budget and queued an oversize close.
                claimed += _cv if _cv is not None else current
        want = _pos_fin(volume) if volume is not None else current
        # Size7c: a partial close leg sits on the broker grid
        # (or is the whole remainder) — off-grid dust closes
        # booked a remainder no grid holds.
        if volume is not None and want != current \
                and not _on_spec_grid(self._spec, want):
            return OrderResult(
                False, ticket=tkt,
                message=f"close volume {want} is off the broker "
                "volume grid",
                reason_code="order.invalid_close_volume")
        if claimed + want > current + 1e-9:
            return OrderResult(
                False, ticket=tkt,
                message=f"close volume {want} exceeds remaining "
                        f"{max(0.0, current - claimed)} lots",
                reason_code="order.invalid_close_volume")
        self._pending_closes.append(
            (tkt, want if volume is not None else None))
        return OrderResult(True, ticket=tkt,
                           message="queued — closes at next bar open (paper)")

    def close_all(self, symbol: str | None = None) -> list[OrderResult]:
        return [self.close_position(p.ticket)
                for p in self.positions(symbol)]

    # ------------------------------------------------------------ bar pump
    def advance(self, bar: dict) -> list[dict]:
        """Feed one bar: fill pending orders at its open, execute
        pending closes at its open, then manage every open position
        through the bar.  Returns event dicts (fills/partials/closes).
        A corrupt bar is absent: no fills, closes, or last_close.
        """
        valid = _valid_bar(bar)
        if valid is None:
            # Exec6c: a corrupt bar is absent for fills/closes,
            # but its adverse extreme never vetoes protection —
            # a fabricated favourable leg rode a position
            # through its stop.  Stop-only pass, priced at the
            # stop level (the open is unreadable).
            return self._protective_advance(bar)
        idx, o, _h, _l, c = valid
        self._last_close[self._spec.name] = c
        events: list[dict] = []

        # Consume pending work BEFORE any callback can raise, so
        # a callback failure never replays a fill/close next bar.
        pending_closes, self._pending_closes = self._pending_closes, []
        pending_orders, self._pending_orders = self._pending_orders, []

        # 1. manual closes at the open
        for ticket, volume in pending_closes:
            pos = self._tracked.get(ticket)
            if pos is None:
                continue
            self._close_volume(
                pos, volume,
                self._exit_price(o, _direction(pos.direction) or 1),
                "manual", idx, events)

        # 2. pending orders fill at the open
        for ticket, req in pending_orders:
            self._fill(ticket, req, bar, idx, o, events)

        # 3. manage open positions through this bar
        for ticket in list(dict.keys(self._tracked)) \
                if isinstance(self._tracked, dict) else []:
            pos = self._tracked.get(ticket)
            if pos is None:
                continue
            for ev in self._stepper.step(pos, bar, idx):
                if ticket not in self._tracked:
                    break
                self._price_event(pos, ev, bar, events)
        if self._callback_errors:
            errors, self._callback_errors = self._callback_errors, []
            raise errors[0]
        return events

    def _protective_advance(self, bar) -> list[dict]:
        """Stop-only pass over a corrupt bar (exec6c): the
        stepper reads the adverse extreme alone; a stop close
        prices at its level.  No fills, no manual closes, no
        last_close, no horizon count — pending work survives."""
        events: list[dict] = []
        if not isinstance(bar, dict):
            return events
        idx = _integral(dict.get(bar, "index"))
        for ticket in list(dict.keys(self._tracked)) \
                if isinstance(self._tracked, dict) else []:
            pos = self._tracked.get(ticket)
            if pos is None:
                continue
            for ev in self._stepper.step(
                    pos, bar, idx if idx is not None and idx >= 0
                    else 0):
                if ev.kind != "close" or ticket not in self._tracked:
                    continue
                d = _direction(pos.direction) or 1
                level = _pos_fin(ev.level)
                if level is None:
                    continue
                self._close_volume(
                    pos, None, self._exit_price(level, d),
                    ev.reason if isinstance(ev.reason, str)
                    else "stop",
                    idx if idx is not None and idx >= 0
                    else (_integral(pos.signal_bar) or 0),
                    events, wicked=ev.wicked_inv is True)
        if self._callback_errors:
            errors, self._callback_errors = self._callback_errors, []
            raise errors[0]
        return events

    def _fill(self, ticket: int, req: OrderRequest, bar: dict,
              idx: int, o: float, events: list[dict]) -> None:
        # Re-validate at fill: a pending request mutated (or
        # imported) into junk never books.  Snapshot first
        # (exec7c): the stepper re-read flipping fields after
        # validation judged them.
        if not isinstance(req, OrderRequest):
            return
        req = _snapshot_request(req)
        if req is None \
                or validate_order_request(req) is not None \
                or not _on_spec_grid(self._spec, req.volume) \
                or ticket in self._tracked:
            return
        # Exec7c: a pending fill on a blown/NaN book booked
        # new risk the place-order gate would have refused
        # (imported queue, balance since blown).
        _bal = _fin(self._balance)
        if _bal is None or _bal <= 0:
            events.append({"kind": "fill_refused",
                           "ticket": ticket, "price": o,
                           "reason": "account blown at fill"})
            return
        d = req.direction
        fill = _pos_fin(o + d * self._half_spread)
        if fill is None:
            return
        # Exec6c gap-through-target: an open beyond the first
        # target is no longer the setup that was sized — the
        # fill booked entry past TP with the target book
        # filtered wrong-side and risk multiples of planned.
        _targets = [t for t in _clean_targets(
            getattr(req, "targets", None))]
        _entry_ref = _pos_fin(getattr(req, "entry_ref", None))
        if _targets and _entry_ref is not None:
            _ahead = [t for t in _targets
                      if (t - _entry_ref) * d > 0]
            if _ahead and (fill - min(
                    _ahead, key=lambda t: abs(t - _entry_ref))) * d > 0:
                events.append({"kind": "fill_refused",
                               "ticket": ticket, "price": fill,
                               "reason": "gapped through target"})
                return
        pos = self._stepper.open(ticket=ticket, request=req,
                                 fill_price=fill, entry_bar=idx)
        events.append({"kind": "fill", "ticket": ticket,
                       "price": fill,
                       "volume": _pos_fin(req.volume) or 0.0})
        if pos.closed:
            # Fill through the stop (or degenerate geometry): the
            # position is unmanageable — close it immediately at
            # the fill instead of booking it naked forever.
            exit_price = self._exit_price(fill, d)
            pnl = self._pnl(d, fill, exit_price, _pos_fin(req.volume))
            pnl = pnl if pnl is not None else 0.0
            self._balance = (_fin(self._balance) or 0.0) + pnl
            risk_money = self._money(abs(fill - req.stop_loss),
                                     _pos_fin(req.volume))
            record = CloseRecord(
                ticket=ticket, alert_id=req.alert_id,
                symbol=req.symbol, direction=d, entry_price=fill,
                exit_price=exit_price, reason="stop", pnl_money=pnl,
                r_net=(pnl / risk_money if risk_money > 0 else 0.0),
                hold_bars=idx - req.bar_index, partial_taken=False,
                wicked_inv=True)
            self.closed.append(record)
            events.append({"kind": "close", "ticket": ticket,
                           "price": exit_price,
                           "volume": _pos_fin(req.volume) or 0.0,
                           "pnl": pnl,
                           "reason": "stop"})
            self._fire(self.on_close, record)
            return
        self._tracked[ticket] = pos
        self._meta[ticket] = _Meta(
            alert_id=req.alert_id, magic=req.magic,
            open_time=dict.get(bar, "time")
            if isinstance(bar, dict) else None,
            initial_risk_money=self._money(pos.risk_price, pos.volume))
        filled = [p for p in self.positions() if p.ticket == ticket]
        if filled:
            self._fire(self.on_fill, filled[0])

    # ------------------------------------------------------------- pricing
    def _price_event(self, pos: TrackedPosition, ev: ExitEvent,
                     bar: dict, events: list[dict]) -> None:
        valid = _valid_bar(bar)
        if valid is None:
            return
        idx, o, _h, _l, c = valid
        d = _direction(pos.direction)
        entry = _pos_fin(pos.entry_price)
        volume = _pos_fin(ev.volume)
        if d is None or entry is None or volume is None:
            return
        _kind = getattr(ev, "kind", None)
        if not isinstance(_kind, str):
            return  # lying-__eq__ kind (exec6c)
        _kind = str.__str__(_kind)
        _reason = getattr(ev, "reason", None)
        if isinstance(_reason, str):
            _reason = str.__str__(_reason)
        if _kind == "partial":
            level = _pos_fin(ev.level)
            # Exec6c: partial volume capped at what the
            # position holds (a 100-lot partial on 0.10 lots
            # credited ~$95k) and the level must sit in favour.
            current = _pos_fin(pos.volume)
            if level is None or current is None \
                    or (level - entry) * d <= 0:
                return
            # Exec7c conservation: a replayed/distinct second
            # partial credited the bank again while apply()
            # refused the volume drain — money minted per
            # replay.  One partial banks once.
            if getattr(pos, "_partial_applied", False) is True \
                    or getattr(pos, "_paper_partial_banked",
                               False) is True:
                return
            # Exec7c bar coherence: a partial level beyond the
            # bar's favourable extreme (149 on a 111-high bar)
            # banked at a price that never printed.
            if (d == 1 and level > _h) or (d == -1 and level < _l):
                return
            volume = min(volume, current)
            raw = level
            if (d == 1 and o > level) or (d == -1 and o < level):
                raw = o                      # gapped through: take the open
            price = self._exit_price(raw, d)
            pnl = self._pnl(d, entry, price, volume)
            if pnl is None:
                return
            pos._paper_partial_banked = True
            meta = self._meta_for(pos.ticket)
            meta.banked_pnl = (_fin(meta.banked_pnl) or 0.0) + pnl
            self._balance = (_fin(self._balance) or 0.0) + pnl
            self._stepper.apply(pos, ev)
            events.append({"kind": "partial", "ticket": pos.ticket,
                           "price": price, "volume": volume, "pnl": pnl})
            return
        if _kind != "close":
            return
        # Unknown/respelled close reasons never dispatch
        # (exec7c); the stepper's reasons are a closed set.
        if _reason not in ("stop", "trail", "timeout", "partial",
                           "manual", "stop_out_blowup"):
            return
        # close
        if ev.level is None:
            raw = c                          # timeout: the bar's close
        else:
            level = _pos_fin(ev.level)
            if level is None:
                return
            # Bar coherence (exec7c): a close level the bar
            # never reached (and the open did not gap through)
            # priced the exit at a fabricated level.
            if (d == 1 and level < _l and o >= level) \
                    or (d == -1 and level > _h and o <= level):
                return
            raw = level
            if (d == 1 and o < level) or (d == -1 and o > level):
                raw = o                      # gapped through the stop
        price = self._exit_price(raw, d)
        self._close_volume(pos, None, price, _reason, idx,
                           events, wicked=ev.wicked_inv is True)

    def _close_volume(self, pos: TrackedPosition, volume: float | None,
                      price: float, reason: str, bar_index: int,
                      events: list[dict], wicked: bool = False) -> None:
        d = _direction(pos.direction)
        entry = _pos_fin(pos.entry_price)
        current = _pos_fin(pos.volume)
        px = _fin(price)
        if d is None or entry is None or current is None or px is None:
            return
        if volume is None:
            vol = current
        else:
            want = _pos_fin(volume)
            if want is None:
                return
            vol = min(want, current)
        pnl = self._pnl(d, entry, px, vol)
        if pnl is None:
            return
        meta = self._meta_for(pos.ticket)
        self._balance = (_fin(self._balance) or 0.0) + pnl
        pos.volume = max(0.0, current - vol)
        events.append({"kind": "close", "ticket": pos.ticket, "price": px,
                       "volume": vol, "pnl": pnl, "reason": reason})
        if pos.volume > 1e-9:
            return                          # partial manual close: still open
        banked = _fin(meta.banked_pnl) or 0.0
        total_pnl = banked + pnl
        initial = _fin(meta.initial_risk_money) or 0.0
        signal_bar = _integral(pos.signal_bar)
        record = CloseRecord(
            ticket=pos.ticket, alert_id=meta.alert_id, symbol=pos.symbol,
            direction=d, entry_price=entry,
            exit_price=px, reason=reason, pnl_money=total_pnl,
            r_net=(total_pnl / initial if initial > 0 else 0.0),
            hold_bars=(bar_index - signal_bar
                       if signal_bar is not None else 0),
            partial_taken=bool(pos.partial_done),
            wicked_inv=bool(pos.wicked_inv or wicked))
        self.closed.append(record)
        self._tracked.pop(pos.ticket, None)
        self._meta.pop(pos.ticket, None)
        self._fire(self.on_close, record)

    # ------------------------------------------------------- persistence
    def export_state(self) -> dict:
        """JSON-serializable snapshot for cron --once ticks.

        Carries everything ``advance`` needs to keep managing open
        positions across processes: the exit-stepper state per tracked
        position, pending orders/closes, balance and the ticket counter.
        The journal stays the record of closed trades — ``closed`` is
        deliberately NOT persisted (it is rebuilt from the journal).
        """
        from dataclasses import asdict

        def _clean(value):
            # Timestamps -> ISO strings; everything else must already
            # be JSON-safe (floats/ints/strs/bools/None/lists/dicts).
            if hasattr(value, "isoformat"):
                try:
                    return value.isoformat()
                except Exception:
                    return str(value)
            return value

        return {
            "balance": self._balance,
            "next_ticket": self._next_ticket,
            "tracked": {str(t): {k: _clean(v)
                                 for k, v in asdict(pos).items()}
                        for t, pos in self._tracked.items()},
            "meta": {str(t): {k: _clean(v)
                              for k, v in asdict(m).items()}
                     for t, m in self._meta.items()},
            "pending_orders": [
                (t, asdict(req)) for t, req in self._pending_orders],
            "pending_closes": [[t, v] for t, v in self._pending_closes],
            "last_close": dict(self._last_close),
        }

    def import_state(self, state: dict | None) -> None:
        """Restore a snapshot from :meth:`export_state` (cron resume).

        Every field is validated/sanitized (exec3 audit): corrupt
        entries are skipped with the rest intact, extra fields are
        ignored, missing meta is rebuilt, and the ticket counter
        can never collide with a live/pending ticket.  A non-dict
        state changes nothing.
        """
        if not isinstance(state, dict) or not dict.__len__(state):
            return
        # Stored snapshot (exec7c): a dict subclass whose
        # get()/items() flip or raise mid-import.
        state = dict(dict.items(state))
        tracked: dict[int, TrackedPosition] = {}
        raw_tracked = state.get("tracked")
        if isinstance(raw_tracked, dict):
            for key, raw in list(dict.items(raw_tracked)):
                tkt = _ticket(_integral(key) if not isinstance(key, str)
                              else _parse_ticket_key(key))
                if tkt is not None and tkt in tracked:
                    continue  # duplicate/respelled key: first wins
                pos = self._sanitize_tracked(tkt, raw) \
                    if tkt is not None else None
                if pos is not None:
                    tracked[tkt] = pos
        meta: dict[int, _Meta] = {}
        raw_meta = state.get("meta")
        if isinstance(raw_meta, dict):
            for key, raw in list(dict.items(raw_meta)):
                tkt = _parse_ticket_key(key) if isinstance(key, str) \
                    else _ticket(key)
                if tkt is not None and tkt in tracked \
                        and tkt not in meta \
                        and isinstance(raw, dict):
                    meta[tkt] = _sanitize_meta(raw)
        for tkt, _pos in tracked.items():
            meta.setdefault(tkt, _Meta())
            # Exec6c forged-money coherence: initial risk is
            # geometry (risk x orig), never an imported claim
            # (0.01 minted r_net ~1e11); banked P&L beyond a
            # 50%-of-entry move on the whole position is not
            # money this trade could have banked.
            _m = meta[tkt]
            _m.initial_risk_money = self._money(
                _pos.risk_price, _pos.orig_volume)
            _bank_cap = self._money(_pos.entry_price * 0.5,
                                    _pos.orig_volume)
            if abs(_m.banked_pnl) > _bank_cap:
                _m.banked_pnl = 0.0

        pending_orders: list[tuple[int, OrderRequest]] = []
        raw_orders = state.get("pending_orders")
        if isinstance(raw_orders, (list, tuple)):
            _items = list(list.__iter__(raw_orders)) \
                if isinstance(raw_orders, list) \
                else list(tuple.__iter__(raw_orders))
            _seen_alerts = {
                _alert_identity(m.alert_id)
                for m in meta.values() if _alert_identity(m.alert_id)}
            for item in _items[:256]:
                parsed = _sanitize_pending_order(item)
                if parsed is None:
                    continue
                tkt, request = parsed
                if tkt in tracked or any(t == tkt
                                         for t, _ in pending_orders):
                    continue
                # Exec7c: imported duplicate/respelled alert
                # ids filled twice past the place-order guard.
                _aid = _alert_identity(request.alert_id)
                if _aid and _aid in _seen_alerts:
                    continue
                if _aid:
                    _seen_alerts.add(_aid)
                pending_orders.append((tkt, request))

        pending_closes: list[tuple[int, float | None]] = []
        raw_closes = state.get("pending_closes")
        if isinstance(raw_closes, (list, tuple)):
            _close_items = list(list.__iter__(raw_closes)) \
                if isinstance(raw_closes, list) \
                else list(tuple.__iter__(raw_closes))
            _claimed: dict[int, float] = {}
            for item in _close_items[:256]:
                if not isinstance(item, (list, tuple)) or len(item) != 2:
                    continue
                tkt = _ticket(item[0])
                volume = item[1]
                if tkt is None or tkt not in tracked:
                    continue
                if volume is not None:
                    volume = _pos_fin(volume)
                    if volume is None:
                        # Negative/NaN/str close volume grew the
                        # position and credited the balance.
                        continue
                # Exec7c: duplicate pending closes may not
                # claim more than the position holds.
                _held = _pos_fin(tracked[tkt].volume) or 0.0
                _want = volume if volume is not None else _held
                if _claimed.get(tkt, 0.0) + _want > _held + 1e-9:
                    continue
                _claimed[tkt] = _claimed.get(tkt, 0.0) + _want
                pending_closes.append((tkt, volume))

        balance = _fin(state.get("balance"))
        if balance is not None and abs(balance) <= 1e9:
            self._balance = balance
        # Exec5: torn snapshot {"balance":500} (no tracked key)
        # wiped live positions.  Absent keys keep current book;
        # only present keys replace.
        if "tracked" in state:
            self._tracked = tracked
            self._meta = meta
        if "pending_orders" in state:
            self._pending_orders = pending_orders
        if "pending_closes" in state:
            self._pending_closes = pending_closes
        last_close: dict[str, float] = {}
        raw_last = state.get("last_close")
        if isinstance(raw_last, dict):
            for symbol, value in list(dict.items(raw_last)):
                px = _pos_fin(value)
                # Respelled symbol keys canonicalize to the
                # traded instrument only (exec7c).
                if isinstance(symbol, str) and px is not None \
                        and px <= 1e7 and _alert_identity(symbol) \
                        == _alert_identity(self._spec.name):
                    last_close[self._spec.name] = px
        if "last_close" in state:
            self._last_close = last_close
        existing = list(self._tracked) + [t for t, _ in self._pending_orders]
        next_ticket = _ticket(state.get("next_ticket")) or 1
        if existing:
            next_ticket = max(next_ticket, max(existing) + 1)
        self._next_ticket = next_ticket

    def _sanitize_tracked(self, tkt: int, raw) -> TrackedPosition | None:
        if not isinstance(raw, dict):
            return None
        raw = dict(dict.items(raw))
        d = _direction(raw.get("direction"))
        volume = _pos_fin(raw.get("volume"))
        orig = _pos_fin(raw.get("orig_volume")) or volume
        entry = _pos_fin(raw.get("entry_price"))
        invalidation = _pos_fin(raw.get("invalidation"))
        stop0 = _pos_fin(raw.get("stop0"))
        if d is None or None in (volume, orig, entry, invalidation,
                                 stop0):
            return None
        # Exec5 forged restore envelope + wrong-side stop.
        if volume > 100.0 or orig > 100.0 or entry > 1e7 \
                or invalidation > 1e7 or stop0 > 1e7 \
                or (entry - stop0) * d <= 0 \
                or (entry - invalidation) * d < 0:
            return None
        risk = _pos_fin(raw.get("risk_price"))
        # Exec7c coherence: an imported risk below the true
        # stop distance denominated R on fiction.
        risk = max(risk or 0.0, abs(entry - stop0))
        if _pos_fin(risk) is None:
            return None
        symbol = raw.get("symbol")
        if not isinstance(symbol, str) \
                or _alert_identity(symbol) \
                != _alert_identity(self._spec.name):
            symbol = self._spec.name
        # Exec6c: wrong-side targets are not targets; a
        # partial price that is not one of the declared pools
        # (101 against a 110 target) banked early on import;
        # a trail beyond the best excursion (+1R allowance)
        # stop-closed at a fabricated level; best_r beyond a
        # 50% excursion is corrupt.
        targets = tuple(
            t for t in _clean_targets(raw.get("targets"))
            if (t - entry) * d > 0)
        partial_price = _pos_fin(raw.get("partial_price"))
        if partial_price is not None and partial_price not in targets:
            partial_price = None
        _best = _fin(raw.get("best_r"))
        _max_r = entry * 0.5 / risk if risk > 0 else 0.0
        best_r_clean = _best if _best is not None \
            and 0 < _best <= _max_r else 0.0
        trail_level = _pos_fin(raw.get("trail_level"))
        if trail_level is not None and (
                (trail_level - entry) * d
                > max(best_r_clean, 1.0) * risk
                or not entry * 1e-5 < risk <= entry * 0.5
                and (trail_level - entry) * d > 0):
            trail_level = None
        signal_bar = _integral(raw.get("signal_bar"))
        entry_bar = _integral(raw.get("entry_bar"))
        bars_held = _integral(raw.get("bars_held"))
        tiers_done = _integral(raw.get("tiers_done"))
        worst_r = _fin(raw.get("worst_r"))
        atr = _fin(raw.get("atr"))
        banked = raw.get("banked_pnl", 0.0)
        legs = raw.get("banked_legs")
        alert_id = raw.get("alert_id")
        opened_at = _pos_fin(raw.get("opened_at"))
        return TrackedPosition(
            ticket=tkt, symbol=symbol, direction=d,
            volume=volume, orig_volume=max(orig, volume),
            entry_price=entry,
            signal_bar=signal_bar if signal_bar is not None else 0,
            entry_bar=entry_bar if entry_bar is not None
            else (signal_bar or 0),
            invalidation=invalidation, stop0=stop0, risk_price=risk,
            alert_id=alert_id if isinstance(alert_id, str) else "",
            targets=targets,
            partial_price=partial_price,
            partial_done=raw.get("partial_done") is True,
            best_r=best_r_clean,
            trail_level=trail_level,
            wicked_inv=raw.get("wicked_inv") is True,
            closed=False,
            atr=atr if atr is not None and atr > 0 else 0.0,
            no_partial=raw.get("no_partial") is True,
            tiers_done=tiers_done if tiers_done is not None
            and tiers_done >= 0 else 0,
            bars_held=bars_held if bars_held is not None
            and bars_held >= 0 else 0,
            worst_r=worst_r if worst_r is not None and worst_r > 0
            else 0.0,
            is_scalp=raw.get("is_scalp") is True,
            opened_at=opened_at,
            profit_lock_done=raw.get("profit_lock_done") is True,
            banked_pnl=(_fin(banked) if _fin(banked) is not None
                        and abs(_fin(banked)) <= self._money(
                            entry * 0.5, max(orig, volume))
                        else None),
            # Copied legs (exec7c): imported dicts aliased the
            # caller's objects — later mutation rewrote the
            # audit trail.
            banked_legs=[dict(dict.items(leg))
                         for leg in list(list.__iter__(legs))[:64]
                         if isinstance(leg, dict)]
            if isinstance(legs, list) else [],
            management_horizon=raw.get("management_horizon")
            if isinstance(raw.get("management_horizon"), str) else "",
            management_policy_id=raw.get("management_policy_id")
            if isinstance(raw.get("management_policy_id"), str) else "")

    def shift_bar_indices(self, delta: int) -> None:
        """Shift positional bar indices by ``delta`` (buffer rebase).

        The exit stepper's time-stop counts bars positionally; when the
        bar buffer is rebased (old bars dropped), every stored index
        moves by the same delta so hold-time arithmetic is preserved.
        A junk delta (str/NaN/bool/non-integral) is a no-op — NaN
        used to kill the time stop silently.
        """
        shift = _integral(delta)
        if not shift or abs(shift) > 10_000_000:
            return
        for pos in self._tracked.values():
            for name in ("signal_bar", "entry_bar"):
                current = _integral(getattr(pos, name, None))
                if current is not None:
                    setattr(pos, name, current + shift)
        for _t, req in self._pending_orders:
            current = _integral(getattr(req, "bar_index", None))
            if current is not None:
                req.bar_index = current + shift


def _parse_ticket_key(key) -> int | None:
    """JSON object keys arrive as digit strings; anything else is
    not a ticket (\"1.5\"/\"x\"/\"-3\" never parse into one)."""
    if isinstance(key, str):
        # ASCII digits only (exec7c): superscript "²" crashed
        # int(), fullwidth/Arabic digits aliased ticket 1.
        text = str.__str__(key)
        if text and all(c in "0123456789" for c in text) \
                and len(text) <= 18:
            return _ticket(int(text))
        return None
    return _ticket(key)


def _sanitize_meta(raw: dict) -> _Meta:
    raw = dict(dict.items(raw))
    alert_id = raw.get("alert_id")
    magic = _integral(raw.get("magic"))
    banked = _fin(raw.get("banked_pnl"))
    initial = _fin(raw.get("initial_risk_money"))
    final_reason = raw.get("final_reason")
    open_time = raw.get("open_time")
    return _Meta(
        alert_id=alert_id if isinstance(alert_id, str) else "",
        magic=magic if magic is not None and magic >= 0 else 0,
        open_time=open_time if isinstance(open_time, (str, int, float))
        and not isinstance(open_time, bool) else None,
        banked_pnl=banked if banked is not None else 0.0,
        initial_risk_money=initial if initial is not None
        and initial > 0 else 0.0,
        final_reason=final_reason if isinstance(final_reason, str)
        else "")


def _sanitize_pending_order(item) -> tuple[int, OrderRequest] | None:
    if not isinstance(item, (list, tuple)) or len(item) != 2:
        return None
    tkt = _ticket(item[0])
    raw = item[1]
    if tkt is None or not isinstance(raw, dict):
        return None
    known = {f.name for f in _dc_fields(OrderRequest)}
    kwargs = {k: v for k, v in list(dict.items(raw))
              if k in known}
    if not {"symbol", "direction", "volume", "stop_loss"} <= set(kwargs):
        return None
    try:
        request = OrderRequest(**kwargs)
    except TypeError:
        return None
    if validate_order_request(request) is not None:
        return None
    entry_ref = _pos_fin(request.entry_ref)
    if entry_ref is not None and \
            (entry_ref - request.stop_loss) * request.direction <= 0:
        return None
    return tkt, request
