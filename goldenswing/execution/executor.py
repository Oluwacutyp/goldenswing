"""The executor interface — one contract, two implementations.

``PaperExecutor`` simulates fills against bar data (works anywhere).
``MT5Executor`` drives the official MetaTrader5 Python library on a
Windows host with an active, logged-in terminal (SPEC: execution is
the MT5 python library, NOT an EA).  Both answer the same calls so
the callback handler and the runner never care which is live.

Nothing in this module imports MetaTrader5.
"""
from __future__ import annotations

import math
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from .risk import SymbolSpec


@dataclass
class OrderRequest:
    """Everything needed to open one position.  Built by the risk
    pipeline (handler) from an Alert: direction/stop/targets come from
    the signal, ``volume`` from the lot sizer, ``risk_money`` is the
    sizer's actual money-at-risk at that volume.

    ``order_kind`` selects HOW the broker is asked to enter (the
    setup-dependent order selection — a real trader picks the order
    type by the setup, never always-market):

    - ``"market"`` (default): immediate DEAL at the current tick.
    - ``"limit"``: pending BUY_LIMIT / SELL_LIMIT at ``order_price``
      (price must come back to the level — the pullback entry).
    - ``"stop"``: pending BUY_STOP / SELL_STOP at ``order_price``
      (price must break through the level — the breakout entry).

    For ``"limit"`` / ``"stop"``, ``order_price`` is the pending
    price (the POI entry level from the verdict/playbook
    ``entry_ref``, NOT the current tick); ``0.0`` falls back to
    ``entry_ref``.  Paper executors ignore these fields (they
    simulate an immediate fill) — only the MT5 executor acts on them.
    """

    symbol: str
    direction: int                  # +1 buy | -1 sell
    volume: float
    stop_loss: float                # structural invalidation
    entry_ref: float = 0.0          # price the sizing was computed from
    take_profit: float | None = None
    targets: list[float] = field(default_factory=list)  # pools ahead
    atr: float = 0.0
    risk_money: float = 0.0
    alert_id: str = ""
    bar_index: int = 0              # signal bar (hold-time accounting)
    magic: int = 0
    comment: str = ""
    order_kind: str = "market"      # "market" | "limit" | "stop"
    order_price: float = 0.0        # pending price (limit/stop only)
    is_scalp: bool = False          # scalp holding cap applies


def _finite_positive(value) -> bool:
    # bool is not a price/volume: True == 1.0 passed as a 1-lot
    # volume and a stop-loss of 1.0 (orderpath lane probe).
    # A numeric string is a corrupt shape, not a producer
    # price: float("3738") passed validation and the string
    # rode into the broker dict (exec2 lane).
    if isinstance(value, (bool, str, bytes)):
        return False
    try:
        v = float(value)
    except (TypeError, ValueError, OverflowError):
        return False
    return math.isfinite(v) and v > 0


def _integral(value) -> int | None:
    """Exact int for ticket/magic/retcode shapes, else None.

    bool, NaN/inf, non-integral floats and strings are NOT
    integers here: int() coercion turned True into ticket 1,
    "10030" into a filling-retry retcode, and raised outright
    on NaN — into the order path, after the send."""
    if isinstance(value, bool):
        return None
    try:
        import operator
        return int(operator.index(value))
    except TypeError:
        pass
    try:
        v = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if isinstance(value, str) or not math.isfinite(v) \
            or v != int(v):
        return None
    return int(v)


def validate_order_request(request: OrderRequest) -> OrderResult | None:
    """Degenerate-request refusal shared by every executor.

    Non-finite values fail OPEN through ordinary comparisons
    (``nan <= 0`` is False), so a NaN volume / stop / target used
    to reach the broker verbatim, and a zero stop-loss meant a
    naked position.  Direction, volume and stop-loss must be
    real; take-profit, when present, must be a real price.
    Returns the refusal, or None when the request is sane.
    Side-of-entry checks stay with each executor (they need the
    live tick / pending price)."""
    if isinstance(request.direction, bool) \
            or request.direction not in (1, -1):
        return OrderResult(
            False, message=f"bad direction {request.direction!r}",
            reason_code="order.invalid_request")
    if not _finite_positive(request.volume):
        return OrderResult(
            False, message=f"volume {request.volume!r} is not a "
                           f"finite positive lot size",
            reason_code="order.invalid_volume")
    # Price magnitude bound (orderpath2): tp=1e308 passed
    # finite-positive and died at the terminal unknown.  No
    # traded instrument prices near 1e7; beyond is corrupt.
    for _pf in ("stop_loss", "take_profit", "entry_ref",
                "order_price"):
        _pv = getattr(request, _pf, None)
        if isinstance(_pv, (int, float)) \
                and not isinstance(_pv, bool) and _pv > 1e7:
            return OrderResult(
                False, message=f"{_pf} {_pv!r} beyond sane "
                               f"price magnitude 1e7",
                reason_code="order.invalid_price")
    _targets = getattr(request, "targets", None)
    if isinstance(_targets, (list, tuple)) and any(
            isinstance(x, (int, float))
            and not isinstance(x, bool) and x > 1e7
            for x in _targets):
        return OrderResult(
            False, message="targets beyond sane price magnitude 1e7",
            reason_code="order.invalid_price")
    if not _finite_positive(request.stop_loss):
        return OrderResult(
            False, message=f"stop_loss {request.stop_loss!r} is not "
                           f"a finite positive price — no naked "
                           f"positions",
            reason_code="order.invalid_stops")
    if request.take_profit is not None and \
            not _finite_positive(request.take_profit):
        return OrderResult(
            False, message=f"take_profit {request.take_profit!r} "
                           f"is not a finite positive price",
            reason_code="order.invalid_stops")
    if not isinstance(request.symbol, str) \
            or not request.symbol.strip():
        return OrderResult(
            False, message=f"symbol {request.symbol!r} is not a "
                           f"usable instrument name",
            reason_code="order.invalid_request")
    # A pending order's price: 0/None is the documented
    # "fall back to entry_ref" shape; a PRESENT but corrupt
    # price (NaN/inf/negative/bool/junk) must refuse, never
    # silently substitute entry_ref and rest at a level nobody
    # chose (battery2: NaN/inf order_price placed at entry).
    if getattr(request, "order_kind", "market") in ("limit", "stop"):
        order_price = getattr(request, "order_price", 0.0)
        is_fallback = order_price is None or (
            not isinstance(order_price, bool)
            and isinstance(order_price, (int, float))
            and order_price == 0)
        if not is_fallback and not (
                isinstance(order_price, (int, float))
                and _finite_positive(order_price)):
            return OrderResult(
                False, message=f"order_price {order_price!r} is "
                               f"not a finite positive pending "
                               f"price",
                reason_code="order.invalid_price")
    magic = _integral(getattr(request, "magic", 0))
    if magic is None or magic < 0 or magic >= 2 ** 63:
        return OrderResult(
            False, message=f"magic {request.magic!r} is not a "
                           f"non-negative integer in MT5 range",
            reason_code="order.invalid_request")
    # Exec2 lane: the aux fields rode unchecked into pending
    # fallback pricing (entry_ref), management (atr/risk_money)
    # and the broker comment (alert_id) — NaN/string/huge shapes
    # passed validation and died at the broker as
    # order.unknown_broker, or priced a pending at a level
    # nobody chose.  0 stays the documented "absent" shape.
    for aux in ("entry_ref", "atr", "risk_money"):
        v = getattr(request, aux, 0.0)
        if (v != 0 or isinstance(v, (bool, str, bytes))) \
                and not _finite_positive(v):
            return OrderResult(
                False, message=f"{aux} {v!r} is not a "
                               f"finite non-negative number",
                reason_code="order.invalid_request")
    if getattr(request, "order_kind", "market") not in (
            "market", "limit", "stop"):
        return OrderResult(
            False, message=f"order_kind "
                           f"{request.order_kind!r} is not "
                           f"market/limit/stop",
            reason_code="order.invalid_request")
    targets = getattr(request, "targets", [])
    if not isinstance(targets, (list, tuple)) or any(
            not _finite_positive(x) for x in targets):
        return OrderResult(
            False, message=f"targets {targets!r} is not a list "
                           f"of finite positive prices",
            reason_code="order.invalid_stops")
    for text_field in ("alert_id", "comment"):
        v = getattr(request, text_field, "")
        if not isinstance(v, str) or len(v) > 255:
            return OrderResult(
                False, message=f"{text_field} is not a short string "
                               f"({type(v).__name__})",
                reason_code="order.invalid_request")
    bar_index = _integral(getattr(request, "bar_index", 0))
    if bar_index is None or bar_index < 0 or bar_index >= 2 ** 63:
        return OrderResult(
            False, message=f"bar_index "
                           f"{request.bar_index!r} is not a "
                           f"non-negative integer",
            reason_code="order.invalid_request")
    if not isinstance(getattr(request, "is_scalp", False), bool):
        return OrderResult(
            False, message=f"is_scalp {request.is_scalp!r} is "
                           f"not a bool",
            reason_code="order.invalid_request")
    return None


@dataclass
class OrderResult:
    ok: bool
    ticket: int | None = None
    price: float = 0.0              # fill price (0 while a paper order pends)
    volume: float = 0.0
    message: str = ""
    retcode: int | None = None     # MT5 trade retcode, when applicable
    reason_code: str | None = None  # stable order-path code for a
    # refusal (lane 29: every refusal carries a code — the broker
    # layer names the cause, the runner only carries it).
    bid: float | None = None        # live bid at refusal time (P0
    ask: float | None = None        # evidence: the exact tick
    # snapshot the backstop judged the pending against — the
    # assessment needs both sides to show WHY it was refused).


@dataclass
class Position:
    ticket: int
    symbol: str
    direction: int                  # +1 long | -1 short
    volume: float
    entry_price: float
    sl: float | None = None
    tp: float | None = None
    magic: int = 0
    alert_id: str = ""
    open_time: object = None
    risk_money: float = 0.0         # money lost if the stop is hit


@dataclass
class PendingOrder:
    """A pending (not yet filled) broker order — a LIMIT or STOP
    placed by setup-dependent order selection, waiting for the
    market to come to it (limit) or break through it (stop).

    ``kind`` is ``"limit"`` | ``"stop"``; ``price`` is the pending
    price (the POI entry level).  A pending order is NOT a position:
    it has no entry price and no P&L until it fills, at which point
    the broker turns it into a position carrying the same
    ``alert_id`` (via the ``GS_<identity>`` comment)."""

    ticket: int
    symbol: str
    kind: str                       # "limit" | "stop"
    direction: int                  # +1 buy | -1 sell
    price: float                    # pending price (the POI entry level)
    volume: float
    sl: float | None = None
    tp: float | None = None
    magic: int = 0
    alert_id: str = ""


@dataclass
class AccountState:
    balance: float
    equity: float
    free_margin: float = 0.0
    currency: str = "USD"
    connected: bool = True
    login: int | None = None
    # Broker-reported leverage (MT5 account_info().leverage), e.g.
    # 2000.0 for the Exness demo.  None = unknown / not reported by
    # this executor.  The live margin path uses the broker's own
    # order_calc_margin, so this is a recorded fact, never an input
    # to margin math (owner refinement 2026-12-07: the 1:2000
    # assumption is journaled live instead of assumed).
    leverage: float | None = None


class Executor(ABC):
    """The contract.  Implementations must be honest: a method that
    cannot do what it says returns ``OrderResult(ok=False, ...)``
    with the reason — never a fabricated success."""

    @abstractmethod
    def account_state(self) -> AccountState:
        ...

    @abstractmethod
    def symbol_spec(self, symbol: str) -> SymbolSpec:
        ...

    @abstractmethod
    def positions(self, symbol: str | None = None) -> list[Position]:
        ...

    @abstractmethod
    def place_order(self, request: OrderRequest) -> OrderResult:
        ...

    @abstractmethod
    def modify_sl(self, ticket: int, sl: float,
                  tp: float | None = None) -> OrderResult:
        ...

    def sl_constraints(self, symbol: str) -> dict | None:
        """Broker SL placement constraints for ``symbol``, or None
        when the executor cannot report them.  MT5 shape:
        {"stops_level_points": int, "freeze_level_points": int,
        "point": float}.  The runner falls back to one spread of
        margin when this is None — never to a zero margin on a
        real quote, which would re-admit the wrong-side
        resubmission this fix exists to kill."""
        return None

    @abstractmethod
    def close_position(self, ticket: int,
                       volume: float | None = None) -> OrderResult:
        """Close ``volume`` (default: all) of one position."""
        ...

    @abstractmethod
    def close_all(self, symbol: str | None = None) -> list[OrderResult]:
        ...

    # --------------------------------------------------- pending orders
    # Default: unsupported (paper executors simulate immediate fills and
    # never hold pending orders).  The MT5 executor overrides both.
    # Deliberately NOT abstract: forcing every paper executor to
    # implement pending orders would touch the OANDA loops for no gain.
    def pending_orders(self, symbol: str | None = None) -> list["PendingOrder"]:
        """Pending (unfilled) broker orders with our filtering left to
        the caller.  Empty for executors that never hold pendings."""
        return []

    def cancel_pending(self, ticket: int) -> OrderResult:
        """Cancel one pending order by its broker ticket."""
        return OrderResult(False, message="pending orders unsupported")

    # ------------------------------------------------------------- shared
    def open_risk(self, spec: SymbolSpec | None = None) -> tuple[float, int]:
        """(money lost if every open stop is hit, #positions with no
        stop).  Exposure accounting the ATS way: it is the actual
        money at the stops, not margin, not notional."""
        total = 0.0
        unstopped = 0
        for p in self.positions():
            if p.sl is None:
                unstopped += 1
                continue
            sp = spec or self.symbol_spec(p.symbol)
            total += sp.money_for_move(abs(p.entry_price - p.sl), p.volume)
        return total, unstopped
