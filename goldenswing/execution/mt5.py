"""MT5Executor — execution via the official MetaTrader5 Python
library (SPEC, owner correction 2026-10-10: NOT an EA).

Requirements of the live path, all of them on the HOST machine:

- Windows (the ``MetaTrader5`` package is Windows-only),
- an MT5 terminal installed, logged in (demo or real — whichever
  account the terminal is logged into is the account that trades),
  and ACTIVE.

The library is imported LAZILY: this module loads fine anywhere, and
every live call raises a precise error when the library or terminal
is unavailable instead of failing at import time.  Tests inject a
fake ``MetaTrader5`` module and exercise request-building, filling
-mode selection and sizing against it.  The live order path runs
against a real terminal on the EC2 demo deployment (since
2026-10-21); it is unverified only inside the build environment,
which has no terminal.  See EXECUTION.md.

Filling mode: read from the symbol's ``filling_mode`` bitmask
(SYMBOL_FILLING_FOK=1, SYMBOL_FILLING_IOC=2) and tried in the order
IOC -> FOK -> RETURN, moving to the next mode when the broker
rejects the request — the standard deviation/filling handling.
"""
from __future__ import annotations

from .executor import (
    AccountState,
    Executor,
    OrderRequest,
    OrderResult,
    PendingOrder,
    Position,
    _finite_positive,
    _integral,
    validate_order_request,
)
from .risk import SymbolSpec

#: retcodes that mean "the order went through"
#: 10009 DONE, 10008 PLACED (pending held), 10010 DONE_PARTIAL —
#: a partial fill IS a fill: treating it as failure and retrying
#: places a second order beside the filled part (2026-12-12 audit).
_DONE = (10009, 10008, 10010)
#: The ONLY retcode a filling-mode retry can fix.  Every other
#: failure (timeout, no connection, requote, rejection, None)
#: either definitively did not execute or its outcome is UNKNOWN —
#: retrying an unknown outcome can duplicate the order.
_RETRY_FILLING = (10030,)       # TRADE_RETCODE_INVALID_FILL
_FILLING_FOK_BIT = 1            # SYMBOL_FILLING_FOK
_FILLING_IOC_BIT = 2            # SYMBOL_FILLING_IOC

#: MT5 trade-server retcode -> stable order-path reason code
#: (lane 29: every refusal carries a code).  Values are the
#: MQL5 ENUM_TRADE_RETCODE table verbatim
#: (mql5.com/en/docs/constants/errorswarnings/enum_trade_return_codes);
#: success codes (10008/10009/10010) never reach here — _DONE
#: handles them.  An unmapped retcode is the generic broker
#: rejection; no retcode at all — the broker returned nothing —
#: is order.unknown_broker (the raw last_error rides the
#: message, so the cause is never silently dropped).
_RETCODE_TO_REASON = {
    10004: "order.requote",
    10006: "order.broker_rejected",
    10007: "order.request_cancelled",
    10011: "order.broker_error",
    10012: "order.timeout",
    10013: "order.invalid_request",
    10014: "order.invalid_volume",
    10015: "order.invalid_price",
    10016: "order.invalid_stops",
    10017: "order.trade_disabled",
    10018: "path.market_closed",
    10019: "order.no_money",
    10020: "order.price_changed",
    10021: "order.price_off",
    10022: "order.invalid_expiration",
    10023: "order.order_changed",
    10024: "order.too_many_requests",
    10025: "order.no_changes",
    10026: "order.autotrading_disabled",
    10027: "order.client_disabled",
    10028: "order.locked",
    10029: "order.frozen",
    10030: "order.invalid_fill",
    10031: "order.no_connection",
    10032: "order.only_real",
    10033: "order.limit_orders",
    10034: "order.limit_volume",
    10035: "order.invalid_order",
    10036: "order.position_closed",
    10038: "order.invalid_close_volume",
    10039: "order.close_order_exist",
    10040: "order.limit_positions",
    10041: "order.reject_cancel",
    10042: "order.long_only",
    10043: "order.short_only",
    10044: "order.close_only",
    10045: "order.fifo_close",
    10046: "order.hedge_prohibited",
}


def safe_order_comment(raw) -> str:
    """MT5 comment, guaranteed valid: <=31 chars, restricted
    charset [A-Za-z0-9_:-].

    Live root cause 2026-12-13: alert_ids carry bar timestamps
    ("MT5-qm_m5_hier-2026-12-13 23:25:00+00:00"); the comment
    built from one contains spaces/colons/plus and order_send
    returns None with last_error (-2, 'Invalid "comment"
    argument') — every such order died as order.unknown_broker
    before reaching the broker.  Sanitizing is deterministic
    (invalid char -> '-'), so playbook identity stays
    recoverable from the comment prefix and the journal holds
    the full alert_id mapping."""
    text = str(raw or "GS")
    cleaned = "".join(
        ch if ch.isascii() and (ch.isalnum() or ch in "_:-")
        else "-" for ch in text)
    return cleaned[:31] or "GS"


def broker_reason_code(retcode) -> str:
    """Stable reason code for a failed broker send.  Total: a
    corrupt retcode (NaN/str/bool) is unknown, never a raise
    into the caller after the send."""
    code = _integral(retcode)
    if code is None:
        return "order.unknown_broker"
    return _RETCODE_TO_REASON.get(code, "order.broker_rejected")


def _retcode_of(res) -> int | None:
    """The send result's retcode as an exact int, else None
    (outcome unknown — never retry, never raise)."""
    if res is None:
        return None
    return _integral(getattr(res, "retcode", None))


def _ticket_of(value) -> int | None:
    ticket = _integral(value)
    return ticket if ticket is not None and ticket > 0 else None


def _finite_number(value) -> bool:
    if isinstance(value, bool):
        return False
    try:
        import math
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _num_or_zero(value) -> float:
    if isinstance(value, bool):
        return 0.0
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0.0
    import math
    return v if math.isfinite(v) else 0.0

#: "At the level" tolerance for order selection, as a fraction of ATR:
#: price within this of the entry level counts as AT the level.
_AT_LEVEL_ATR = 0.25


def select_order_type(*, direction: int, price: float,
                      entry_ref: float,
                      zone: dict | None = None,
                      atr: float = 0.0,
                      urgency: float | None = None,
                      profile: dict | None = None,
                      intent_family: str | None = None
                      ) -> tuple[str, float, str]:
    """Setup-dependent order selection — the real-trader entry rule.

    A real trader picks the order type by where price is vs the
    level when the signal fires, never always-market:

    - price AT the entry level (within ``_AT_LEVEL_ATR`` x ATR) with
      the trigger confirmed AND the fill at-or-better than the POI
      (long: price <= entry; short: price >= entry) -> ``"market"``
      at the current price (a better fill than POI is not chasing);
    - price past the entry level on the WRONG side (the move already
      ran past the POI — a market fill would pay WORSE than the
      marked level) -> ``"limit"`` at ``entry_ref`` (resting limit
      at the POI, never chase a move that already left the zone);
    - entry level BEHIND price (long: below; short: above) ->
      ``"limit"`` at ``entry_ref`` (pullback setup: price must come
      back to the POI — the market comes to the order);
    - entry level AHEAD of price (long: above; short: below) ->
      ``"stop"`` at ``entry_ref`` (breakout setup: price must break
      through the level to enter);
    - price beyond the POI band on the ADVERSE side (long: below the
      zone bottom; short: above the zone top) -> ``"invalid"`` (the
      zone failed — the setup's premise is gone, no order).

    Urgency / volume-profile dispatch (the old bot's dispatcher,
    adapted): when ``urgency`` and ``profile`` are supplied and the
    price-vs-level logic says MARKET, a thick level (price near the
    POC or a high-volume node) with urgency < 70 downgrades to
    LIMIT at ``entry_ref`` — pay the level, not the market, where
    liquidity is thick.  Deliberate non-application: urgency NEVER
    converts a limit into a market at a worse-than-POI price — the
    old bot's urgency>80 -> MARKET exists because the old bot had
    no no-chase rule; this engine does, and urgency does not
    override it.  ``urgency``/``profile`` default to None (no
    dispatch change — every existing caller behaves exactly as
    before).

    ``entry_ref`` is the playbook's POI entry level (FVG edge, QM
    level, trendline), NOT the current tick.  Returns
    ``(kind, level, reason)``; ``level`` is the pending price for
    limit/stop, the current price for market, ``0.0`` for invalid.
    A missing/zero ``entry_ref`` falls back to market (legacy).

    Step 15 (owner rulings 2026-10-30 §2): ``intent_family`` carries
    the setup's DECLARED entry thesis.  ``"market"`` (confirmed
    breakout / displacement continuation / immediate reaction) never
    rests a limit: geometry that would park the entry as a pullback
    or no-chase limit returns MARKET instead, the urgency downgrade
    is skipped, and an entry still ahead of price stays a STOP
    (stop-entry on the unbroken level).  ``"limit"`` (pullback /
    mitigation / return-to-zone) and ``None`` keep the geometric
    behaviour above verbatim — ``None`` is every legacy caller.
    The zone-failed INVALID verdict binds both families: when the
    premise is gone, no thesis resurrects it.
    """
    if isinstance(direction, bool) or direction not in (1, -1) \
            or not _finite_positive(price):
        return ("invalid", 0.0,
                (f"degenerate selection inputs: direction "
                 f"{direction!r}, price {price!r}"))
    if isinstance(entry_ref, bool) or entry_ref is None \
            or not _finite_positive(entry_ref) and entry_ref != 0:
        return ("invalid", 0.0,
                "entry_ref is not finite — no level to select "
                "against")
    if entry_ref <= 0:
        return "market", float(price), "no entry_ref: market at price"
    tol = (_AT_LEVEL_ATR * float(atr)
           if _finite_positive(atr) else 0.0)
    if zone is not None:
        if not isinstance(zone, dict) \
                or not _finite_positive(zone.get("bottom")) \
                or not _finite_positive(zone.get("top")) \
                or float(zone["top"]) <= float(zone["bottom"]):
            return ("invalid", 0.0,
                    "corrupt zone — the zone-failed check cannot "
                    "run, no order selected blind")
        bottom = float(zone["bottom"])
        top = float(zone["top"])
        if direction > 0 and price < bottom - tol:
            return ("invalid", 0.0,
                    f"zone failed: price {price:.2f} below POI "
                    f"bottom {bottom:.2f} (long)")
        if direction < 0 and price > top + tol:
            return ("invalid", 0.0,
                    f"zone failed: price {price:.2f} above POI "
                    f"top {top:.2f} (short)")
    if abs(float(price) - float(entry_ref)) <= tol:
        # At-or-better: market (a better fill than POI is not
        # chasing).  Past POI on the wrong side: the move already
        # left the zone — rest a LIMIT at the POI and wait for the
        # pullback; never pay worse than the marked level.
        at_or_better = (direction > 0 and price <= entry_ref) or \
            (direction < 0 and price >= entry_ref)
        if at_or_better:
            # Urgency / volume-profile dispatch: a thick level
            # (near POC / high-volume node) with moderate urgency
            # downgrades MARKET to LIMIT at the POI — pay the level,
            # not the market, where liquidity is thick.  Urgency
            # never upgrades a limit to a market (no-chase).
            # Step 15: a MARKET-thesis setup (intent_family="market")
            # is exempt from the downgrade — its premise is the
            # trigger firing, not resting at the level.
            if intent_family != "market" \
                    and _finite_positive(urgency) \
                    and float(urgency) < 70.0 \
                    and isinstance(profile, dict) \
                    and _finite_positive(profile.get("poc")):
                tol_px = tol
                from ..live.volume_profile import near_level

                nodes = [n for n in
                         (profile.get("high_vol_nodes") or [])
                         if _finite_positive(n)] \
                    if isinstance(profile.get("high_vol_nodes"),
                                  (list, tuple)) else []
                if near_level(price, [profile["poc"]] + nodes,
                              tolerance=tol_px):
                    return ("limit", float(entry_ref),
                            f"thick level: price {price:.2f} near POC / "
                            f"high-volume node, urgency {urgency:.0f} "
                            f"< 70 — resting limit at POI, not market")
            return ("market", float(price),
                    f"at level: price {price:.2f} within {tol:.2f} of "
                    f"entry {entry_ref:.2f}, trigger confirmed")
        if intent_family == "market":
            # Step 15 (rulings 2026-10-30 §2): the setup's thesis IS
            # the displacement that already ran past the level — a
            # resting limit contradicts the premise (the Oct 30
            # cascade failure shape, where a continuation candidate
            # was parked as a limit and never filled).  The thesis,
            # declared per playbook, sanctions the market entry; the
            # no-chase rule protects LIMIT-thesis setups, whose
            # premise is the return to the level.
            return ("market", float(price),
                    f"past POI: price {price:.2f} already past entry "
                    f"{entry_ref:.2f} — execution intent MARKET "
                    f"(displacement continuation): entry at market, "
                    f"no resting limit")
        return ("limit", float(entry_ref),
                f"past POI: price {price:.2f} already past entry "
                f"{entry_ref:.2f} — resting limit at POI, never chase")
    if direction > 0:
        if entry_ref < price - tol:
            if intent_family == "market":
                return ("market", float(price),
                        f"continuation: entry {entry_ref:.2f} behind "
                        f"price {price:.2f} — the break already ran; "
                        f"execution intent MARKET, no resting limit")
            return ("limit", float(entry_ref),
                    f"pullback: entry {entry_ref:.2f} below price "
                    f"{price:.2f} — limit at POI")
        return ("stop", float(entry_ref),
                f"breakout: entry {entry_ref:.2f} above price "
                f"{price:.2f} — stop beyond level")
    if entry_ref > price + tol:
        if intent_family == "market":
            return ("market", float(price),
                    f"continuation: entry {entry_ref:.2f} behind "
                    f"price {price:.2f} — the break already ran; "
                    f"execution intent MARKET, no resting limit")
        return ("limit", float(entry_ref),
                f"pullback: entry {entry_ref:.2f} above price "
                f"{price:.2f} — limit at POI")
    return ("stop", float(entry_ref),
            f"breakout: entry {entry_ref:.2f} below price "
            f"{price:.2f} — stop beyond level")


def build_ladder(*, direction: int, entry_ref: float,
                 zone: dict | None, lots: float, rungs: int = 3,
                 split: tuple[float, ...] = (0.5, 0.3, 0.2)
                 ) -> list[tuple[float, float]]:
    """Multi-zone limit ladder: stagger a LIMIT order's size across
    rungs from the playbook level down to the adverse zone edge.

    For a long pullback limit the market comes DOWN into the zone:
    rung 0 is the marked level (best fill odds), deeper rungs are
    better prices if the pullback runs further.  Shorts mirror.
    Rungs interpolate linearly from ``entry_ref`` to the adverse
    edge (zone bottom for longs, zone top for shorts), clamped
    inside the zone — a rung past the edge would sit past the
    invalidation and be cancelled on sight.  Duplicate levels
    collapse: fewer than 2 distinct rungs -> no ladder (single
    pending, as today).  ``split`` weights are normalised; when it
    has fewer entries than rungs, the tail splits evenly.

    Returns ``[(level, lots), ...]`` (levels distinct, lots sum to
    the input ``lots``), or ``[]`` when no ladder applies (no zone,
    degenerate zone, or a single rung).  The ladder is SEQUENTIAL:
    only rung 0 is placed; on expiry the next rung is placed (see
    the runner); on fill the remaining rungs are discarded (further
    entries go through the layer mechanism, not the ladder).
    """
    rungs_i = _integral(rungs)
    if isinstance(direction, bool) or direction not in (1, -1) \
            or zone is None or rungs_i is None or rungs_i < 2 \
            or not _finite_positive(lots) \
            or not _finite_positive(entry_ref):
        return []
    rungs = min(rungs_i, 20)
    try:
        bottom = float(zone.get("bottom", 0.0))
        top = float(zone.get("top", 0.0))
    except (TypeError, ValueError):
        return []
    if not (_finite_positive(bottom) and _finite_positive(top)) \
            or top <= bottom:
        return []
    edge = bottom if direction > 0 else top
    lo, hi = min(entry_ref, edge), max(entry_ref, edge)
    # Clamp the interpolation inside the zone band.
    lo = max(lo, bottom)
    hi = min(hi, top)
    if hi - lo <= 1e-9:
        return []
    levels: list[float] = []
    for i in range(rungs):
        lvl = entry_ref + (edge - entry_ref) * (i / (rungs - 1))
        lvl = min(max(lvl, bottom), top)
        if not levels or abs(lvl - levels[-1]) > 1e-9:
            levels.append(float(lvl))
    if len(levels) < 2:
        return []
    try:
        weights = [float(w) for w in list(split)[:len(levels)]]
    except (TypeError, ValueError):
        return []
    # A NaN/negative weight minted NaN/negative-lot rungs.
    if any(not _finite_positive(w) for w in weights):
        return []
    while len(weights) < len(levels):
        weights.append(1.0)
    total = sum(weights)
    if not _finite_positive(total):
        return []
    return [(lvl, lots * w / total)
            for lvl, w in zip(levels, weights)]


class MT5Unavailable(RuntimeError):
    """The MetaTrader5 library or terminal cannot be reached."""


class MT5Executor(Executor):
    def __init__(self, mt5_module=None, *, deviation: int = 20,
                 magic: int = 260101):
        self._injected = mt5_module
        self._mt5 = None
        dev = _integral(deviation)
        self.deviation = dev if dev is not None and dev >= 0 else 20
        mg = _integral(magic)
        self.magic = mg if mg is not None and mg >= 0 else 260101

    # ------------------------------------------------------------- library
    def _lib(self):
        if self._mt5 is not None:
            return self._mt5
        if self._injected is not None:
            self._mt5 = self._injected
            return self._mt5
        try:
            import MetaTrader5 as mt5
        except ImportError as exc:
            raise MT5Unavailable(
                "the MetaTrader5 Python package is not importable here — "
                "live execution requires a Windows host with the package "
                "installed and an MT5 terminal logged in and active "
                f"(import error: {exc})") from exc
        self._mt5 = mt5
        return mt5

    def connect(self, *, path: str | None = None, login: int | None = None,
                password: str | None = None,
                server: str | None = None) -> tuple[bool, str]:
        """Initialise the library against the running terminal.  With
        no credentials it attaches to the terminal as-is (the normal
        case: the owner logs the terminal in by hand).

        ``path`` pins ``initialize(path=...)`` to the running
        terminal's exe.  None = ``MT5_TERMINAL_PATH`` env, else bare
        ``initialize()`` — which can attach to a DIFFERENT MT5
        install/broker than the one on screen (the 2026-10-16
        backtest failure)."""
        mt5 = self._lib()
        if path is None:
            import os
            path = os.environ.get("MT5_TERMINAL_PATH") or None
        kwargs = {}
        if path:
            kwargs["path"] = path
        if login is not None:
            login_i = _integral(login)
            if login_i is None:
                return False, f"login {login!r} is not an integer"
            kwargs.update(login=login_i, password=password,
                          server=server)
        try:
            started = mt5.initialize(**kwargs)
        except Exception as exc:  # noqa: BLE001 — connect is total
            return False, f"mt5.initialize raised {type(exc).__name__}: {exc}"
        if not started:
            return False, f"mt5.initialize failed: {mt5.last_error()}"
        info = mt5.terminal_info()
        if info is None or not getattr(info, "connected", False):
            return False, "terminal is not connected to a broker server"
        return True, f"connected (terminal build {getattr(info, 'build', '?')})"

    def shutdown(self) -> None:
        if self._mt5 is not None and self._injected is None:
            self._mt5.shutdown()

    def ping(self) -> tuple[bool, str]:
        """Lightweight terminal connectivity check for the watchdog.
        Returns (ok, message); never raises."""
        try:
            mt5 = self._lib()
            info = mt5.terminal_info()
            if info is None:
                return False, "terminal_info returned None"
            if not getattr(info, "connected", False):
                return False, "terminal not connected to broker server"
            return True, "terminal connected"
        except Exception as exc:
            return False, f"ping failed: {exc}"

    def copy_rates_h1(self, symbol: str, count: int = 1500):
        """The most recent ``count`` H1 bars as a DataFrame (UTC
        index, open/high/low/close/volume).  The LAST row is the
        still-forming bar — callers trade on closed bars only."""
        import pandas as pd

        mt5 = self._lib()
        rates = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_H1, 0, count)
        if rates is None or len(rates) == 0:
            raise MT5Unavailable(
                f"copy_rates_from_pos({symbol}) failed: {mt5.last_error()}")
        df = pd.DataFrame(rates)
        df["time"] = pd.to_datetime(df["time"], unit="s", utc=True)
        df = df.set_index("time").rename(
            columns={"tick_volume": "volume"})
        return df[["open", "high", "low", "close", "volume"]]

    # -------------------------------------------------------- symbol facts
    def symbol_spec(self, symbol: str) -> SymbolSpec:
        mt5 = self._lib()
        info = mt5.symbol_info(symbol)
        if info is None:
            raise MT5Unavailable(f"symbol_info({symbol}) returned nothing — "
                                 "symbol unknown to the terminal")
        spec = SymbolSpec(
            name=symbol,
            tick_value=_num_or_zero(getattr(info, "trade_tick_value", None)),
            tick_size=_num_or_zero(getattr(info, "trade_tick_size", None)),
            volume_min=_num_or_zero(getattr(info, "volume_min", None)),
            volume_max=_num_or_zero(getattr(info, "volume_max", None)),
            volume_step=_num_or_zero(getattr(info, "volume_step", None)),
            digits=_integral(getattr(info, "digits", None)) or 0,
            point=_num_or_zero(getattr(info, "point", None)))
        if not (_finite_positive(spec.tick_value)
                and _finite_positive(spec.tick_size)
                and _finite_positive(spec.volume_min)
                and _finite_positive(spec.volume_max)
                and _finite_positive(spec.volume_step)
                and _finite_positive(spec.point)):
            raise MT5Unavailable(
                f"symbol_info({symbol}) is corrupt (tick_value "
                f"{spec.tick_value}, tick_size {spec.tick_size}, "
                f"point {spec.point}) — sizing on it would be "
                f"fabricated")
        return spec

    def _filling_modes(self, symbol: str) -> list[int]:
        mt5 = self._lib()
        try:
            info = mt5.symbol_info(symbol)
        except Exception:  # noqa: BLE001 — mask unreadable:
            info = None     # RETURN only, never a raise pre-send
        mask = _integral(getattr(info, "filling_mode", None)) \
            if info else None
        mask = mask if mask is not None and mask >= 0 else 0
        modes: list[int] = []
        if mask & _FILLING_IOC_BIT:
            modes.append(mt5.ORDER_FILLING_IOC)
        if mask & _FILLING_FOK_BIT:
            modes.append(mt5.ORDER_FILLING_FOK)
        modes.append(mt5.ORDER_FILLING_RETURN)
        seen: list[int] = []
        for m in modes:
            if m not in seen:
                seen.append(m)
        return seen

    # --------------------------------------------------------- Executor API
    def account_state(self) -> AccountState:
        mt5 = self._lib()
        info = mt5.account_info()
        if info is None:
            raise MT5Unavailable(f"account_info failed: {mt5.last_error()}")
        term = mt5.terminal_info()
        balance = _num_or_zero(getattr(info, "balance", None))
        equity = _num_or_zero(getattr(info, "equity", None))
        if not (_finite_number(getattr(info, "balance", None))
                and _finite_number(getattr(info, "equity", None))):
            # NaN balance/equity read as a real account downstream
            # (sizing/guards compare against NaN fail-open).
            raise MT5Unavailable(
                f"account_info corrupt: balance "
                f"{getattr(info, 'balance', None)!r}, equity "
                f"{getattr(info, 'equity', None)!r}")
        return AccountState(
            balance=balance, equity=equity,
            free_margin=_num_or_zero(getattr(info, "margin_free", None)),
            currency=str(getattr(info, "currency", "") or "USD"),
            connected=bool(getattr(term, "connected", False)) if term else False,
            login=_integral(getattr(info, "login", None)),
            leverage=_num_or_zero(getattr(info, "leverage", None)) or None)

    def positions(self, symbol: str | None = None) -> list[Position]:
        mt5 = self._lib()
        raw = mt5.positions_get(symbol=symbol) if symbol \
            else mt5.positions_get()
        if raw is None:
            raise MT5Unavailable(f"positions_get failed: {mt5.last_error()}")
        out = []
        for p in raw:
            # ALL account positions are returned: exposure accounting in
            # the guards must see foreign risk too.  close_all() is the
            # operation that filters to our own magic.
            ptype = _integral(getattr(p, "type", None))
            ticket = _ticket_of(getattr(p, "ticket", None))
            if ptype not in (_integral(mt5.POSITION_TYPE_BUY),
                             _integral(mt5.POSITION_TYPE_SELL)) \
                    or ticket is None \
                    or not _finite_positive(getattr(p, "volume", None)) \
                    or not _finite_positive(getattr(p, "price_open", None)):
                # A junk type read as SHORT and NaN volume entered
                # exposure accounting: corrupt row is loud, never
                # fabricated, never silently skipped (foreign risk).
                raise MT5Unavailable(
                    f"positions_get corrupt row: ticket "
                    f"{getattr(p, 'ticket', None)!r}, type "
                    f"{getattr(p, 'type', None)!r}, volume "
                    f"{getattr(p, 'volume', None)!r}")
            direction = 1 if ptype == _integral(mt5.POSITION_TYPE_BUY) else -1
            comment = str(getattr(p, "comment", "") or "")
            alert_id = comment[3:] if comment.startswith("GS:") else ""
            sl = _num_or_zero(getattr(p, "sl", None))
            tp = _num_or_zero(getattr(p, "tp", None))
            risk = 0.0
            if _finite_positive(sl):
                spec = self.symbol_spec(p.symbol)
                risk = spec.money_for_move(
                    abs(float(p.price_open) - sl), float(p.volume))
            out.append(Position(
                ticket=ticket, symbol=str(p.symbol),
                direction=direction, volume=float(p.volume),
                entry_price=float(p.price_open),
                sl=sl if _finite_positive(sl) else None,
                tp=tp if _finite_positive(tp) else None,
                magic=_integral(getattr(p, "magic", None)) or 0,
                alert_id=alert_id,
                open_time=getattr(p, "time", None), risk_money=risk))
        return out

    def _round_prices(self, request: dict) -> dict:
        """Round price/sl/tp to the symbol's digits at the send
        boundary.  Computed geometry carries float-artifact tails
        (tp 3690.5699999999997, tick bid 3738.1600000000003 on
        XAUUSDm digits=3); the terminal's price grid is the
        symbol's digits, and an off-grid price is an invalid
        argument / invalid price waiting for a stricter broker.
        Total: an unreadable spec leaves the request untouched —
        rounding must never break the order path."""
        try:
            info = self._lib().symbol_info(request.get("symbol"))
            digits = _integral(getattr(info, "digits", None))
        except Exception:  # noqa: BLE001 — spec unreadable
            digits = None
        if digits is None or not 0 <= digits <= 8:
            return request
        out = dict(request)
        for field in ("price", "sl", "tp", "stoplimit"):
            value = out.get(field)
            if _finite_positive(value):
                out[field] = round(float(value), digits)
        return out

    def _send_with_fillings(self, base: dict) -> OrderResult:
        base = self._round_prices(dict(
            base, comment=safe_order_comment(base.get("comment"))))
        mt5 = self._lib()
        last: OrderResult | None = None
        for filling in self._filling_modes(base["symbol"]):
            request = dict(base, type_filling=filling)
            try:
                res = mt5.order_send(request)
            except Exception as exc:  # noqa: BLE001 — outcome
                # UNKNOWN: the send may have executed before the
                # failure.  Never raise into a caller retry and
                # never resend; reconcile against positions.
                return OrderResult(
                    False, message=f"order_send raised "
                                  f"{type(exc).__name__}: {exc} — "
                                  f"outcome unknown, reconcile "
                                  f"against positions",
                    reason_code="order.unknown_broker")
            retcode = _retcode_of(res)
            if retcode is None:
                # Outcome UNKNOWN — the order may have executed.
                # Never retry: reconcile against positions instead.
                # A corrupt retcode (NaN/str/bool) is the same
                # unknown, never an int() raise after the send.
                return OrderResult(
                    False, message=f"order_send returned no sane "
                                  f"retcode ({getattr(res, 'retcode', None)!r}): "
                                  f"last_error={mt5.last_error()} "
                                  f"request={request} result={res!r}",
                    reason_code="order.unknown_broker")
            if retcode in _DONE:
                ticket = _ticket_of(getattr(res, "order", None)) \
                    or _ticket_of(getattr(res, "deal", None)) or 0
                if ticket <= 0:
                    # Executed (or held) with no ticket to track:
                    # tracking ticket 0 is a phantom position.
                    # Unknown outcome — reconcile adopts the real
                    # position from positions_get.
                    return OrderResult(
                        False, message=f"retcode {res.retcode} "
                                       f"with no order/deal ticket "
                                       f"— outcome unknown, "
                                       f"reconcile against positions",
                        retcode=retcode,
                        reason_code="order.unknown_broker")
                price = _num_or_zero(getattr(res, "price", None))
                volume = _num_or_zero(getattr(res, "volume", None))
                requested = _num_or_zero(base.get("volume"))
                if retcode == 10010 and not _finite_positive(volume):
                    # DONE_PARTIAL with no filled volume: something
                    # filled, size unknown — falling back to the
                    # requested lots tracks phantom size.
                    return OrderResult(
                        False, ticket=ticket,
                        message="retcode 10010 (partial) with no "
                                "filled volume — outcome unknown, "
                                "reconcile against positions",
                        retcode=retcode,
                        reason_code="order.unknown_broker")
                if _finite_positive(volume) and requested > 0:
                    volume = min(volume, requested)
                return OrderResult(
                    True, ticket=ticket,
                    price=price if _finite_positive(price) else 0.0,
                    volume=volume if _finite_positive(volume)
                    else requested,
                    message=str(getattr(res, "comment", "") or "done"),
                    retcode=retcode)
            last = OrderResult(
                False, price=_num_or_zero(getattr(res, "price", None)),
                message=f"retcode {retcode}: "
                        f"{getattr(res, 'comment', '')}",
                retcode=retcode,
                reason_code=broker_reason_code(retcode))
            if retcode not in _RETRY_FILLING:
                return last
        return last or OrderResult(
            False, message="no filling mode attempted",
            reason_code="order.no_filling_mode")

    def _deviation_points(self, symbol: str, tick) -> int:
        """Slippage tolerance in POINTS, covering at least the live
        spread.  A fixed 20 points on XAUUSDm (point 0.001) is
        $0.02 against a $0.24 median spread — a requote factory.
        Floor is the configured deviation; cap $2.00 of tolerance
        so a blown-out spread never licenses a chase."""
        dev = int(self.deviation)
        try:
            info = self._lib().symbol_info(symbol)
            point = float(getattr(info, "point", 0.0) or 0.0)
            spread = float(tick.ask) - float(tick.bid)
            if point > 0 and spread > 0:
                dev = max(dev, int(spread / point) + 1)
                dev = min(dev, max(int(self.deviation),
                                   int(2.0 / point)))
        except Exception:  # noqa: BLE001, S110 — deviation sizing
            pass            # must never break the order path
        return dev

    @staticmethod
    def _stops_refusal(direction: int, ref_price: float,
                       sl: float, tp: float) -> OrderResult | None:
        """SL/TP on the wrong side of the entry reference is
        refused pre-send (order.invalid_stops), never sent for
        the broker to reject — or worse, accept inverted."""
        if sl:
            if direction == 1 and sl >= ref_price:
                return OrderResult(
                    False, message=f"long SL {sl:.2f} not below "
                                   f"entry {ref_price:.2f}",
                    reason_code="order.invalid_stops")
            if direction == -1 and sl <= ref_price:
                return OrderResult(
                    False, message=f"short SL {sl:.2f} not above "
                                   f"entry {ref_price:.2f}",
                    reason_code="order.invalid_stops")
        if tp:
            if direction == 1 and tp <= ref_price:
                return OrderResult(
                    False, message=f"long TP {tp:.2f} not above "
                                   f"entry {ref_price:.2f}",
                    reason_code="order.invalid_stops")
            if direction == -1 and tp >= ref_price:
                return OrderResult(
                    False, message=f"short TP {tp:.2f} not below "
                                   f"entry {ref_price:.2f}",
                    reason_code="order.invalid_stops")
        return None

    def _select_and_tick(self, symbol: str, *, select: bool = True):
        """(tick, refusal): symbol_select/tick reads are total —
        a raising terminal read is a named refusal, never a
        raise into the caller (which could retry blind)."""
        mt5 = self._lib()
        if not select:
            selected = True
        else:
            try:
                    selected = mt5.symbol_select(symbol, True)
            except Exception as exc:  # noqa: BLE001
                return None, OrderResult(
                    False, message=f"symbol_select({symbol}) raised "
                                   f"{type(exc).__name__}: {exc}",
                    reason_code="order.symbol_unavailable")
        if not selected:
            return None, OrderResult(
                False, message=f"symbol_select({symbol}) failed",
                reason_code="order.symbol_unavailable")
        try:
            tick = mt5.symbol_info_tick(symbol)
        except Exception as exc:  # noqa: BLE001
            return None, OrderResult(
                False, message=f"symbol_info_tick({symbol}) raised "
                               f"{type(exc).__name__}: {exc}",
                reason_code="order.no_tick")
        if tick is None or not _finite_positive(
                getattr(tick, "bid", None)) or not _finite_positive(
                getattr(tick, "ask", None)) \
                or float(tick.ask) < float(tick.bid):
            return None, OrderResult(
                False, message=f"no sane tick for {symbol} "
                               f"(bid {getattr(tick, 'bid', None)!r}, "
                               f"ask {getattr(tick, 'ask', None)!r})",
                reason_code="order.no_tick")
        return tick, None

    def place_order(self, request: OrderRequest) -> OrderResult:
        """Open one position — dispatching on ``request.order_kind``.

        ``"market"``: immediate DEAL at the current tick (the legacy
        path).  ``"limit"`` / ``"stop"``: pending BUY_LIMIT /
        SELL_LIMIT / BUY_STOP / SELL_STOP at ``order_price``
        (``entry_ref`` when ``order_price`` is 0), GTC, SL/TP
        attached.  A wrong-sided pending price (a BUY_LIMIT above the
        ask, a BUY_STOP below it, ...) is refused before it reaches
        the broker — the broker would reject it anyway, and a
        refusal here is a clean error, not a broker rejection.
        """
        refusal = validate_order_request(request)
        if refusal is not None:
            return refusal
        kind = getattr(request, "order_kind", "market") or "market"
        if kind in ("limit", "stop"):
            return self._place_pending(request, kind)
        if kind != "market":
            return OrderResult(
                False, message=f"unknown order_kind {kind!r}",
                reason_code="order.invalid_request")
        mt5 = self._lib()
        symbol = request.symbol
        tick, refusal = self._select_and_tick(symbol)
        if refusal is not None:
            return refusal
        price = float(tick.ask) if request.direction == 1 else float(tick.bid)
        refusal = self._stops_refusal(
            1 if request.direction == 1 else -1, price,
            float(request.stop_loss or 0.0),
            float(request.take_profit or 0.0))
        if refusal is not None:
            return refusal
        comment = (f"GS:{request.alert_id}" if request.alert_id
                   else "GS")[:31]
        base = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": symbol,
            "volume": float(request.volume),
            "type": mt5.ORDER_TYPE_BUY if request.direction == 1
                    else mt5.ORDER_TYPE_SELL,
            "price": price,
            "sl": float(request.stop_loss),
            "tp": float(request.take_profit) if request.take_profit else 0.0,
            "deviation": self._deviation_points(symbol, tick),
            "magic": int(request.magic or self.magic),
            "comment": comment,
            "type_time": mt5.ORDER_TIME_GTC,
        }
        return self._send_with_fillings(base)

    def _place_pending(self, request: OrderRequest,
                       kind: str) -> OrderResult:
        """Pending LIMIT / STOP at the POI entry level.

        Single ``order_send`` (no filling-mode retries — filling modes
        do not apply to pending orders).  Success is retcode PLACED
        (10008): the broker holds the order; the position appears
        only when the market reaches the level.
        """
        mt5 = self._lib()
        symbol = request.symbol
        price = _num_or_zero(request.order_price) \
            if _finite_positive(request.order_price) \
            else _num_or_zero(request.entry_ref)
        if not _finite_positive(price):
            return OrderResult(False, message="pending order needs a price",
                               reason_code="order.invalid_price")
        # Wrong-sided pending prices are refused, not sent: a BUY_LIMIT
        # must sit BELOW the ask, a BUY_STOP ABOVE it (mirrored for
        # sells).  The selection logic guarantees the side; this is
        # the backstop against a broker rejection.  P0 evidence
        # (owner correction 2026-12-11): the refusal carries the
        # exact Bid/Ask snapshot — both sides — and the order type,
        # so the assessment can show WHY it was refused.
        tick, refusal = self._select_and_tick(symbol)
        if refusal is not None:
            # No sane tick = the wrong-sided backstop cannot run;
            # placing blind can rest a BUY_LIMIT above the ask
            # (immediate fill at a worse price than the POI).
            if refusal.reason_code == "order.no_tick":
                refusal.message = (
                    f"no sane tick for {symbol} — pending side "
                    f"unverifiable, refused rather than placed blind")
            return refusal
        if True:
            ask, bid = float(tick.ask), float(tick.bid)
            snap = f"(bid {bid:.2f}, ask {ask:.2f})"
            if request.direction == 1 and kind == "limit" \
                    and price >= ask:
                return OrderResult(
                    False, message=f"BUY_LIMIT price {price:.2f} not below "
                                   f"ask {ask:.2f} {snap}",
                    reason_code="order.wrong_sided_price",
                    bid=bid, ask=ask)
            if request.direction == 1 and kind == "stop" \
                    and price <= ask:
                return OrderResult(
                    False, message=f"BUY_STOP price {price:.2f} not above "
                                   f"ask {ask:.2f} {snap}",
                    reason_code="order.wrong_sided_price",
                    bid=bid, ask=ask)
            if request.direction == -1 and kind == "limit" \
                    and price <= bid:
                return OrderResult(
                    False, message=f"SELL_LIMIT price {price:.2f} not above "
                                   f"bid {bid:.2f} {snap}",
                    reason_code="order.wrong_sided_price",
                    bid=bid, ask=ask)
            if request.direction == -1 and kind == "stop" \
                    and price >= bid:
                return OrderResult(
                    False, message=f"SELL_STOP price {price:.2f} not below "
                                   f"bid {bid:.2f} {snap}",
                    reason_code="order.wrong_sided_price",
                    bid=bid, ask=ask)
        refusal = self._stops_refusal(
            1 if request.direction > 0 else -1, price,
            float(request.stop_loss or 0.0),
            float(request.take_profit or 0.0))
        if refusal is not None:
            return refusal
        order_type = {
            (1, "limit"): mt5.ORDER_TYPE_BUY_LIMIT,
            (-1, "limit"): mt5.ORDER_TYPE_SELL_LIMIT,
            (1, "stop"): mt5.ORDER_TYPE_BUY_STOP,
            (-1, "stop"): mt5.ORDER_TYPE_SELL_STOP,
        }[(1 if request.direction > 0 else -1, kind)]
        comment = (f"GS:{request.alert_id}" if request.alert_id
                   else "GS")[:31]
        base = {
            "action": mt5.TRADE_ACTION_PENDING,
            "symbol": symbol,
            "volume": float(request.volume),
            "type": order_type,
            "price": price,
            "sl": float(request.stop_loss),
            "tp": float(request.take_profit) if request.take_profit else 0.0,
            "magic": int(request.magic or self.magic),
            "comment": comment,
            "type_time": mt5.ORDER_TIME_GTC,
            # Pending orders accept ONLY ORDER_FILLING_RETURN;
            # omitting type_filling defaults to FOK in the MT5
            # package and brokers that do not offer FOK on the
            # symbol (Exness XAUUSDm) reject the send locally —
            # order_send returns None, surfacing as
            # order.unknown_broker (qm_m5 live case 2026-12-13).
            "type_filling": mt5.ORDER_FILLING_RETURN,
        }
        base["comment"] = safe_order_comment(base.get("comment"))
        base = self._round_prices(base)
        try:
            res = mt5.order_send(base)
        except Exception as exc:  # noqa: BLE001 — unknown outcome
            return OrderResult(
                False, message=f"order_send raised "
                               f"{type(exc).__name__}: {exc} — "
                               f"outcome unknown, reconcile "
                               f"against orders_get",
                reason_code="order.unknown_broker")
        retcode = _retcode_of(res)
        if retcode is None:
            return OrderResult(
                False, message=f"order_send returned no sane "
                               f"retcode ({getattr(res, 'retcode', None)!r}): "
                               f"last_error={mt5.last_error()} "
                               f"request={base} result={res!r}",
                reason_code="order.unknown_broker")
        if retcode in _DONE:
            ticket = _ticket_of(getattr(res, "order", None))
            if ticket is None:
                return OrderResult(
                    False, message=f"retcode {retcode} with no "
                                   f"order ticket — outcome "
                                   f"unknown, reconcile against "
                                   f"orders_get",
                    retcode=retcode,
                    reason_code="order.unknown_broker")
            return OrderResult(
                True, ticket=ticket,
                price=price, volume=float(request.volume),
                message=str(getattr(res, "comment", "") or "placed"),
                retcode=retcode)
        return OrderResult(
            False, price=price,
            message=f"retcode {retcode}: "
                    f"{getattr(res, 'comment', '')}",
            retcode=retcode,
            reason_code=broker_reason_code(retcode))

    def pending_orders(self, symbol: str | None = None) -> list[PendingOrder]:
        """Pending (unfilled) broker orders — ``orders_get`` mapped to
        :class:`PendingOrder`.  Market DEALs never appear here (they
        become positions on fill)."""
        mt5 = self._lib()
        raw = mt5.orders_get(symbol=symbol) if symbol \
            else mt5.orders_get()
        if raw is None:
            raise MT5Unavailable(f"orders_get failed: {mt5.last_error()}")
        out: list[PendingOrder] = []
        for o in raw:
            t = _integral(getattr(o, "type", None))
            if t is None:
                raise MT5Unavailable(
                    f"orders_get corrupt row: ticket "
                    f"{getattr(o, 'ticket', None)!r}, type "
                    f"{getattr(o, 'type', None)!r}")
            if t == int(mt5.ORDER_TYPE_BUY_LIMIT):
                kind, direction = "limit", 1
            elif t == int(mt5.ORDER_TYPE_SELL_LIMIT):
                kind, direction = "limit", -1
            elif t == int(mt5.ORDER_TYPE_BUY_STOP):
                kind, direction = "stop", 1
            elif t == int(mt5.ORDER_TYPE_SELL_STOP):
                kind, direction = "stop", -1
            elif t == int(mt5.ORDER_TYPE_BUY):
                kind, direction = "market", 1
            elif t == int(mt5.ORDER_TYPE_SELL):
                kind, direction = "market", -1
            else:
                continue  # unknown order type: never invent a kind
            ticket = _ticket_of(getattr(o, "ticket", None))
            if ticket is None \
                    or not _finite_positive(getattr(o, "price_open", None)) \
                    or not _finite_positive(getattr(o, "volume_current", None)):
                raise MT5Unavailable(
                    f"orders_get corrupt row: ticket "
                    f"{getattr(o, 'ticket', None)!r}, price "
                    f"{getattr(o, 'price_open', None)!r}, volume "
                    f"{getattr(o, 'volume_current', None)!r}")
            comment = str(getattr(o, "comment", "") or "")
            alert_id = comment[3:] if comment.startswith("GS:") else ""
            sl = _num_or_zero(getattr(o, "sl", None))
            tp = _num_or_zero(getattr(o, "tp", None))
            out.append(PendingOrder(
                ticket=ticket, symbol=str(o.symbol), kind=kind,
                direction=direction, price=float(o.price_open),
                volume=float(o.volume_current),
                sl=sl if _finite_positive(sl) else None,
                tp=tp if _finite_positive(tp) else None,
                magic=_integral(getattr(o, "magic", None)) or 0,
                alert_id=alert_id))
        return out

    def cancel_pending(self, ticket: int) -> OrderResult:
        """Cancel one pending order (TRADE_ACTION_REMOVE).  A ticket
        that is already gone (filled / cancelled) reports failure —
        the caller reconciles against ``orders_get`` + positions to
        tell a fill from an external cancel."""
        ticket_i = _ticket_of(ticket)
        if ticket_i is None:
            return OrderResult(
                False, message=f"cancel refused: ticket "
                               f"{ticket!r} is not a positive integer",
                reason_code="order.invalid_request")
        mt5 = self._lib()
        try:
            res = mt5.order_send({"action": mt5.TRADE_ACTION_REMOVE,
                                  "order": ticket_i})
        except Exception as exc:  # noqa: BLE001 — unknown outcome;
            # the caller reconciles fill-vs-cancel either way.
            return OrderResult(
                False, ticket=ticket_i,
                message=f"cancel send raised "
                        f"{type(exc).__name__}: {exc}",
                reason_code="order.unknown_broker")
        retcode = _retcode_of(res)
        if retcode is None:
            return OrderResult(
                False, ticket=ticket_i,
                message=f"order_send returned no sane retcode "
                        f"({getattr(res, 'retcode', None)!r}): "
                        f"{mt5.last_error()}",
                reason_code="order.unknown_broker")
        if retcode in _DONE:
            return OrderResult(True, ticket=ticket_i,
                               message=str(getattr(res, "comment", "")
                                           or "removed"),
                               retcode=retcode)
        return OrderResult(
            False, ticket=ticket_i,
            message=f"remove failed: retcode {retcode}: "
                    f"{getattr(res, 'comment', '')}",
            retcode=retcode,
            reason_code=broker_reason_code(retcode))

    def modify_sl(self, ticket: int, sl: float,
                  tp: float | None = None) -> OrderResult:
        # A degenerate SL must never reach the broker: NaN fails
        # open through comparisons and 0.0 REMOVES the stop.
        # (SL on the profit side of entry is legitimate — trailing
        # / breakeven — so no side check on sl itself; TP must sit
        # on the profit side of the entry.)
        ticket_i = _ticket_of(ticket)
        if ticket_i is None:
            return OrderResult(
                False, message=f"modify_sl refused: ticket "
                               f"{ticket!r} is not a positive integer",
                reason_code="order.invalid_request")
        if not _finite_positive(sl):
            return OrderResult(
                False, ticket=ticket_i,
                message=f"modify_sl refused: sl {sl!r} is not a "
                        f"finite positive price (0 would remove "
                        f"the stop)",
                reason_code="order.invalid_stops")
        if tp is not None and not _finite_positive(tp):
            return OrderResult(
                False, ticket=ticket_i,
                message=f"modify_sl refused: tp {tp!r} is not a "
                        f"finite positive price",
                reason_code="order.invalid_stops")
        mt5 = self._lib()
        try:
            raw = mt5.positions_get(ticket=ticket_i)
        except Exception as exc:  # noqa: BLE001
            return OrderResult(
                False, ticket=ticket_i,
                message=f"positions_get raised "
                        f"{type(exc).__name__}: {exc}",
                reason_code="order.unknown_broker")
        if not raw:
            return OrderResult(False, ticket=ticket_i,
                               message=f"no position {ticket_i}",
                               reason_code="order.position_closed")
        p = raw[0]
        ptype = _integral(getattr(p, "type", None))
        if ptype not in (_integral(mt5.POSITION_TYPE_BUY),
                         _integral(mt5.POSITION_TYPE_SELL)):
            return OrderResult(
                False, ticket=ticket_i,
                message=f"modify_sl refused: position type "
                        f"{getattr(p, 'type', None)!r} is not "
                        f"BUY/SELL — side unknown",
                reason_code="order.invalid_request")
        if tp is not None:
            is_long = ptype == _integral(mt5.POSITION_TYPE_BUY)
            entry = _num_or_zero(getattr(p, "price_open", None))
            if not _finite_positive(entry) or (
                    (is_long and float(tp) <= entry)
                    or (not is_long and float(tp) >= entry)):
                return OrderResult(
                    False, ticket=ticket_i,
                    message=f"modify_sl refused: tp {float(tp):.2f} "
                            f"not on the profit side of entry "
                            f"{entry:.2f}",
                    reason_code="order.invalid_stops")
        existing_tp = _num_or_zero(getattr(p, "tp", None))
        request = {
            "action": mt5.TRADE_ACTION_SLTP,
            "position": ticket_i,
            "symbol": p.symbol,
            "sl": float(sl),
            "tp": float(tp) if tp is not None
                  else (existing_tp
                        if _finite_positive(existing_tp) else 0.0),
        }
        request = self._round_prices(request)
        try:
            res = mt5.order_send(request)
        except Exception as exc:  # noqa: BLE001 — unknown outcome
            return OrderResult(
                False, ticket=ticket_i,
                message=f"modify send raised "
                        f"{type(exc).__name__}: {exc}",
                reason_code="order.unknown_broker")
        retcode = _retcode_of(res)
        if retcode in _DONE:
            return OrderResult(
                True, ticket=ticket_i,
                message=str(getattr(res, "comment", "") or "done"),
                retcode=retcode)
        return OrderResult(
            False, ticket=ticket_i,
            message=f"modify failed: "
                    f"{mt5.last_error() if retcode is None else getattr(res, 'comment', '')}",
            retcode=retcode,
            reason_code=broker_reason_code(retcode))

    #: MT5 DEAL_REASON_* -> journal words.
    _DEAL_REASONS = {0: "client", 1: "mobile", 2: "web", 3: "expert",
                     4: "sl", 5: "tp", 6: "rollover", 7: "vmargin",
                     8: "split"}

    def closing_deal(self, ticket: int) -> dict | None:
        """The broker's closing deal for a position, from history.

        Step 12d (2026-10-29): reconcile used to price a vanished
        position's exit from the current tick snapshot — the
        2026-10-28 TP fill at 4046.19 was journalled as 4042.89
        (+0.50R instead of +1.14R).  The OUT deal carries the true
        fill price and the broker's own reason (SL/TP/...).
        Returns {"price", "profit", "reason", "time"} or None when
        history has no closing deal (yet) — callers fall back to
        the snapshot and say so."""
        mt5 = self._lib()
        if mt5 is None:
            return None
        deals = None
        try:
            deals = mt5.history_deals_get(position=int(ticket))
        except Exception:
            deals = None
        if not deals:
            try:
                import datetime as _dt
                _to = _dt.datetime.now() + _dt.timedelta(days=1)
                _from = _to - _dt.timedelta(days=30)
                window = mt5.history_deals_get(_from, _to)
                deals = [d for d in (window or [])
                         if int(getattr(d, "position_id", 0) or 0)
                         == int(ticket)]
            except Exception:
                return None
        if not deals:
            return None
        outs = [d for d in deals
                if int(getattr(d, "entry", 0) or 0) in (1, 2, 3)]
        if not outs:
            return None
        d = max(outs, key=lambda x: float(getattr(x, "time", 0) or 0))
        # Partial closes leave several OUT deals: the exit is
        # their volume-weighted price and the money is the SUM
        # (profit + swap + commission), not the last leg alone.
        def _num(x, name):
            v = float(getattr(x, name, 0.0) or 0.0)
            import math as _math
            return v if _math.isfinite(v) else 0.0
        priced = [x for x in outs
                  if _finite_positive(getattr(x, "price", None))
                  and _finite_positive(getattr(x, "volume", None))]
        total_vol = sum(_num(x, "volume") for x in priced)
        if total_vol > 0:
            price = sum(_num(x, "price") * _num(x, "volume")
                        for x in priced) / total_vol
        elif _finite_positive(getattr(d, "price", None)):
            price = _num(d, "price")
        else:
            return None
        profit = sum(_num(x, "profit") + _num(x, "swap")
                     + _num(x, "commission") for x in outs)
        return {
            "price": price,
            "profit": profit,
            "reason": self._DEAL_REASONS.get(
                int(getattr(d, "reason", -1) or -1), "other"),
            "time": int(getattr(d, "time", 0) or 0),
        }

    def sl_constraints(self, symbol: str) -> dict | None:
        """MT5 symbol_info stops/freeze levels (points) + point size."""
        mt5 = self._lib()
        try:
            info = mt5.symbol_info(symbol)
        except Exception:
            return None
        if info is None:
            return None
        point = _num_or_zero(getattr(info, "point", None))
        if not _finite_positive(point):
            return None
        stops = _integral(getattr(info, "trade_stops_level", None))
        freeze = _integral(getattr(info, "trade_freeze_level", None))
        return {
            "stops_level_points": max(stops, 0) if stops is not None else 0,
            "freeze_level_points": max(freeze, 0) if freeze is not None else 0,
            "point": point,
        }

    def close_position(self, ticket: int,
                       volume: float | None = None) -> OrderResult:
        ticket_i = _ticket_of(ticket)
        if ticket_i is None:
            return OrderResult(
                False, message=f"close refused: ticket {ticket!r} "
                               f"is not a positive integer",
                reason_code="order.invalid_request")
        mt5 = self._lib()
        try:
            raw = mt5.positions_get(ticket=ticket_i)
        except Exception as exc:  # noqa: BLE001
            return OrderResult(
                False, ticket=ticket_i,
                message=f"positions_get raised "
                        f"{type(exc).__name__}: {exc}",
                reason_code="order.unknown_broker")
        if not raw:
            return OrderResult(False, ticket=ticket_i,
                               message=f"no position {ticket_i}",
                               reason_code="order.position_closed")
        p = raw[0]
        ptype = _integral(getattr(p, "type", None))
        if ptype not in (_integral(mt5.POSITION_TYPE_BUY),
                         _integral(mt5.POSITION_TYPE_SELL)):
            # Junk type read as SHORT: the close went out as a
            # BUY against a position of unknown side.
            return OrderResult(
                False, ticket=ticket_i,
                message=f"close refused: position type "
                        f"{getattr(p, 'type', None)!r} is not "
                        f"BUY/SELL — side unknown",
                reason_code="order.invalid_request")
        held = _num_or_zero(getattr(p, "volume", None))
        if not _finite_positive(held):
            return OrderResult(
                False, ticket=ticket_i,
                message=f"close refused: held volume "
                        f"{getattr(p, 'volume', None)!r} is not a "
                        f"finite positive lot size",
                reason_code="order.invalid_close_volume")
        if volume is not None and not _finite_positive(volume):
            return OrderResult(
                False, ticket=ticket_i,
                message=f"close volume {volume!r} is not a finite "
                        f"positive lot size",
                reason_code="order.invalid_close_volume")
        vol = float(volume) if volume is not None else held
        vol = min(vol, held)
        if volume is not None and vol < held:
            # Partial close: round DOWN to the broker volume step;
            # a sub-minimum remainder is refused, never sent raw.
            try:
                info = mt5.symbol_info(p.symbol)
                step = _num_or_zero(getattr(info, "volume_step", None))
                vmin = _num_or_zero(getattr(info, "volume_min", None))
            except Exception:  # noqa: BLE001 — spec read must not
                step = vmin = 0.0  # break the close path
            if step > 0:
                vol = round(int(vol / step) * step, 8)
            if vol <= 0 or (vmin > 0 and vol < vmin):
                return OrderResult(
                    False, ticket=ticket_i,
                    message=f"partial close volume {volume} below "
                            f"broker minimum after step rounding",
                    reason_code="order.invalid_close_volume")
        tick, refusal = self._select_and_tick(p.symbol, select=False)
        if refusal is not None:
            refusal.ticket = ticket_i
            if refusal.reason_code == "order.no_tick":
                refusal.message = (
                    f"no sane tick for {p.symbol} — close refused "
                    f"rather than priced blind")
            return refusal
        is_long = ptype == _integral(mt5.POSITION_TYPE_BUY)
        base = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": p.symbol,
            "volume": vol,
            "type": mt5.ORDER_TYPE_SELL if is_long else mt5.ORDER_TYPE_BUY,
            "position": ticket_i,
            "price": float(tick.bid) if is_long else float(tick.ask),
            "deviation": self._deviation_points(p.symbol, tick),
            "magic": _integral(getattr(p, "magic", None)) or self.magic,
            "comment": "GS-close",
            "type_time": mt5.ORDER_TIME_GTC,
        }
        return self._send_with_fillings(base)

    def close_all(self, symbol: str | None = None) -> list[OrderResult]:
        return [self.close_position(p.ticket) for p in self.positions(symbol)
                if p.magic == self.magic]
