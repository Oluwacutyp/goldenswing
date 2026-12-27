"""ExnessPaperExecutor — the $12 Exness-model paper broker.

Paper only: same signal pipeline as the live loop, but every fill is
priced and margined like an Exness Standard MT5 $12 account, NOT like
the $10,000 OANDA-model :class:`PaperExecutor` it extends:

- Starting balance $12.00, fixed 0.01 lot = 1 oz (sizing is fixed in
  the callback handler via ``RunnerConfig.fixed_lots`` — never the
  1%-risk sizer; see :mod:`goldenswing.execution.callbacks`).
- Spread $0.20/oz round-trip, commission $0.00 (vs $0.45/oz OANDA).
- Margin = notional / leverage, leverage 1:2000 (configurable).
  A trade that cannot meet margin is REFUSED (``insufficient margin``),
  never opened on credit.
- Stop-out at equity <= 0 (Exness Standard stop-out 0%): the position
  is closed at the stop-out price and the balance floors at $0.00
  (negative balance protection). Margin call at 60% is a WARNING
  only — it never closes a position, so this executor does not
  enforce it.

The margin / stop-out formulas are the same pure math as
:mod:`goldenswing.backtest.exness12` (``margin_required`` /
``stop_out_price`` there); they are repeated here rather than imported
because importing that module would drag the whole backtest +
``live.revival`` chain into the live loop. A parity test in
``tests/test_exness_paper.py`` proves the two implementations agree.

HONESTY LIMITS (read before trusting a CPI result from this loop):

- Constant leverage per run. Exness can restrict / reduce leverage
  around news / weekends / high-margin-requirement periods. A live
  $12 trade on the CPI spike could face higher margin + stop-out
  beyond what this executor models. The runner script records the
  assumed leverage in the Exness journal on every start so the
  result is read with its assumption attached.
- The feed is OANDA spot XAU as a proxy for Exness spot (same proxy
  the ``exness12`` backtest uses); basis is immaterial for timing
  logic, but fills are still simulated, never real.
- Stop-out is checked on H1 bar extremes (the loop's bar pump). A
  real account stops out tick-by-tick; intra-bar paths the H1 bar
  cannot see may stop a real trade out earlier or later.
"""
from __future__ import annotations

import math
import re
from decimal import Decimal
from fractions import Fraction


def _headroom(values) -> Decimal:
    """Decimal(str) headroom (size7b): float order
    cancellation swallowed shortfalls at large scale, while
    exact-binary fsum refused decimal equality
    ($1.20 = $1.00 margin + $0.20 spread)."""
    return sum((Decimal(str(v)) for v in values), Decimal(0))

from ..backtest.harness import ExitConfig
from .executor import (
    AccountState,
    OrderRequest,
    OrderResult,
    validate_order_request,
)
from .manager import _bar_key, _direction, _fin, _integral, _pos_fin
from .paper import PaperExecutor, _Meta, _snapshot_request, _valid_bar
from .risk import (
    SymbolSpec,
    _exec16_authority_claim,
    _exec16_variants,
    _norm_vocab,
    _phrase_dissent,
    gold_spec,
)

# Exness Standard MT5 specs (owner screenshot + verified stop-out).
START_BALANCE_12 = 12.00
LOT_OZ = 1.0  # 0.01 lot XAUUSD = 1 oz (1 lot = 100 oz)
LEVERAGE = 2000.0
SPREAD_PER_OZ = 0.20  # 0.2 interpreted as $0.20/oz round-trip
COMMISSION_PER_TRADE = 0.00
MARGIN_CALL_LEVEL = 60.0  # % margin level, warning only, never closes
STOP_OUT_LEVEL = 0.0  # % margin level, equity <= 0 closes
OZ_PER_LOT = 100.0


def _snapshot16():
    """Module judges/vocab/class snapshot (sizing16b):
    an on_fill/on_close callback or descriptor getter
    rebinding margin_required or the authority judge
    minted the next fill/order and governed every later
    verdict.  Mutations never outlive their segment."""
    globals_copy = dict(globals())
    classes = [
        (value, dict(vars(value)))
        for value in globals_copy.values()
        if type(value) is type
        and value.__module__ == __name__]
    return globals_copy, classes


def _restore16(snapshot):
    globals_copy, classes = snapshot
    current = globals()
    for key in list(current):
        if key not in globals_copy:
            del current[key]
    for key, value in globals_copy.items():
        if current.get(key) is not value:
            current[key] = value
    for cls, snap in classes:
        try:
            for name in list(vars(cls)):
                if name not in snap:
                    delattr(cls, name)
            for name, value in snap.items():
                if vars(cls).get(name) is not value:
                    setattr(cls, name, value)
        except Exception:  # noqa: BLE001,S110 - best effort
            pass


def margin_required(entry: float, lot_oz: float = LOT_OZ,
                    leverage: float = LEVERAGE) -> float:
    """Margin = notional / leverage. Notional = entry * oz.

    Unlimited leverage (inf) -> margin ~$0. 1:2 -> ~$2000 at $4000
    gold, so a $12 account CANNOT open even 0.01 lot at 1:2.
    """
    # Exec5: NaN leverage / negative entry / negative oz
    # minted NaN/negative margin that compared as affordable.
    # Exact Decimal/Fraction arithmetic (size13c): a finite
    # Decimal leverage past float range (1e400) converted to
    # inf and read as UNLIMITED, and Decimal hairs past the
    # price/oz envelopes rounded into them in float.
    def _pos(v):
        if type(v) is Decimal:
            if not v.is_finite() or v <= 0:
                return None
            # Exponent guard: Fraction(Decimal('1e100000'))
            # builds a 332k-bit int; past every envelope/cap
            # a sentinel past them all judges the same.
            if v.adjusted() > 400:
                return Fraction(10) ** 401
            if v.adjusted() < -400:
                return Fraction(1, 10 ** 401)
            return Fraction(v)
        if type(v) is Fraction:
            if v.numerator.bit_length() > 8192 \
                    or v.denominator.bit_length() > 8192:
                return None
            return v if v > 0 else None
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return None
        # Underlying stored value (size6b): a lying __float__
        # leverage minted near-zero margin.
        try:
            f = float.__float__(v) if isinstance(v, float) \
                else float(int.__int__(v))
        except OverflowError:
            return None     # huge int (exec12c) crashed margin
        return Fraction(Decimal(repr(f))) \
            if math.isfinite(f) and f > 0 else None
    # Stored leverage only (size7b): a float subclass stored
    # 2000 claiming inf minted $0 margin, and stored -inf
    # read as unlimited.  Only stored float +inf (or None,
    # the documented unlimited shape) is unlimited; a finite
    # Decimal/Fraction leverage is capped below, never inf.
    if leverage is None or (isinstance(leverage, float)
                            and float.__float__(leverage)
                            == float("inf")):
        lev = None
    else:
        lev = _pos(leverage)
        if lev is None:
            return 1e18  # junk leverage: unaffordable, finite
    e, oz = _pos(entry), _pos(lot_oz)
    # Price/oz envelopes (size7b), judged exact (size13c):
    # epsilon entry/oz minted epsilon margin; a hair past
    # the ceiling is past it, however float rounds it.
    if e is None or oz is None \
            or not Fraction(1, 10000) <= e <= 10000000 \
            or not Fraction(1, 1000000) <= oz <= 1000000:
        return 1e18  # unmeasurable margin = unaffordable, finite
    if lev is None:
        return 0.0
    # Finite leverage past the feed's account cap (100000) is
    # not unlimited leverage (size5a): 1e308 read as margin ~$0
    # and skipped the shield.  Explicit inf above stays $0.
    lev = min(lev, Fraction(100000))
    exact = e * oz / lev
    out = float(exact)
    if not math.isfinite(out):
        return 1e18
    # Sub-cent finite-leverage margin rounds UP to the cent
    # — never epsilon-skipped; a hair past the cent never
    # rounds DOWN to it in float (size13c).
    out = max(out, 0.01)
    if Fraction(out) < Fraction(exact):
        out = math.nextafter(out, math.inf)
    return out


def stop_out_price(entry: float, direction: int, balance_before: float,
                   spread: float = SPREAD_PER_OZ,
                   lot_oz: float = LOT_OZ) -> float:
    """Price at which equity hits $0 (stop-out 0%).

    Equity(t) = balance_before + direction*(price-entry)*oz - spread_total,
    where spread_total = spread_per_oz * oz. Set = 0 and solve.
    For 1 oz: long stop-out = entry - (balance - spread).
    """
    # Exec5 junk: direction=0 read short, NaN in -> NaN out.
    # Exec7c stored values: a balance storing 0 while
    # claiming 1e6 via __float__ minted a stop-out price
    # beyond entry (fabricated profit level).
    if type(direction) is not int or direction not in (1, -1):
        return 0.0
    entry_f = _pos_fin(entry)
    balance_f = _fin(balance_before)
    spread_f = _fin(spread)
    oz_f = _pos_fin(lot_oz)
    if entry_f is None or entry_f > 1e7 or balance_f is None \
            or balance_f < 0 or balance_f > 1e12 \
            or spread_f is None or spread_f < 0 \
            or spread_f > 1e4 or oz_f is None or oz_f > 1e4:
        # Exec6c: a negative balance minted a stop-out price
        # BEYOND entry (long 105.2 on entry 100) — a fabricated
        # profit level.  Unmeasurable reads 0.0, as junk does.
        return 0.0
    spread_total = spread_f * oz_f
    room = balance_f - spread_total
    out = entry_f - room / oz_f if direction == 1 \
        else entry_f + room / oz_f
    # Balance at/below the spread: already stopped out at
    # entry, never a level beyond it.
    out = min(out, entry_f) if direction == 1 \
        else max(out, entry_f)
    return out if 0.0 < out <= 1e7 else 0.0


class ExnessPaperExecutor(PaperExecutor):
    """PaperExecutor priced/margined as an Exness $12 account.

    Inherits the fill-at-next-bar-open + ExitStepper management from
    :class:`PaperExecutor`, with three Exness differences:

    1. ``spread_cost`` defaults to $0.20/oz (not $0.45/oz OANDA).
    2. :meth:`place_order` refuses trades the account cannot margin
       (``insufficient margin``) or cannot cover the spread for.
    3. :meth:`advance` checks equity stop-out BEFORE the exit stepper
       on every bar (stop-out wins over the structural stop, matching
       the ``exness12`` backtest's conservative ordering), and floors
       the balance at $0.00 on a blow-up.
    """

    # Junk constructor balance reads as the $12 book, never
    # the base class's $10,000 (see PaperExecutor).
    _standing_balance = START_BALANCE_12
    _standing_spread_cost = SPREAD_PER_OZ

    def __init__(self, spec: SymbolSpec | None = None, *,
                 balance: float = START_BALANCE_12,
                 spread_cost: float = SPREAD_PER_OZ,
                 leverage: float = LEVERAGE,
                 exits: ExitConfig | None = None,
                 on_close=None, on_fill=None):
        # Underlying stored value (size6b): a lying __float__
        # leverage was stored at its hook's number.
        # Finite Decimal/Fraction leverage past float range
        # is capped, never unlimited (size13c): float() of
        # Decimal('1e400') is inf and minted $0 margin.
        if (type(leverage) is Decimal and leverage.is_finite()
                or type(leverage) is Fraction) and leverage > 0:
            _lev = 100000.0 if leverage > 100000 \
                else float(leverage)
            # Exact hair (sizing15b): leverage a hair under
            # 2000 float-rounded onto it and minted the
            # exactly-on margin; bind the next float inside
            # the stated leverage.
            if leverage <= 100000 and Fraction(leverage) \
                    < Fraction(Decimal(repr(_lev))):
                _lev = math.nextafter(_lev, 0.0)
        else:
            try:
                _lev = float.__float__(leverage) \
                    if isinstance(leverage, float) \
                    else float(int.__int__(leverage)) \
                    if isinstance(leverage, int) \
                    and not isinstance(leverage, bool) \
                    else leverage
            except OverflowError:
                _lev = float("nan")  # huge int: unmeasurable
        if _lev is None or (isinstance(_lev, float)
                            and math.isinf(_lev)
                            and isinstance(leverage, float)):
            self._leverage = float("inf")
        elif isinstance(_lev, bool) \
                or not isinstance(_lev, (int, float)) \
                or not math.isfinite(float(_lev)) \
                or _lev <= 0:
            # Exec5: NaN leverage passed <=0 and orders queued
            # on NaN margin.  Junk leverage = margin
            # unmeasurable (1e18), every order refused named.
            self._leverage = float("nan")
        else:
            # Finite leverage past the account cap is not
            # unlimited leverage (margin_required caps too).
            self._leverage = min(float(_lev), 100000.0)
        super().__init__(spec or gold_spec(), balance=balance,
                         spread_cost=spread_cost, exits=exits,
                         on_close=on_close, on_fill=on_fill)
        # Exact hairs (sizing15b): a Fraction balance a
        # hair under $2.20 float-rounded onto the
        # margin+spread boundary and filled; a spread a
        # hair over $0.20 rounded onto it the same way.
        # Shave the stored float inside the stated exact
        # value — exactly-on still passes, a hair past
        # the boundary refuses.
        if type(balance) in (Decimal, Fraction) \
                and isinstance(self._balance, float) \
                and math.isfinite(self._balance):
            try:
                if Fraction(balance) < Fraction(
                        Decimal(repr(self._balance))):
                    self._balance = math.nextafter(
                        self._balance, -math.inf)
            except (ValueError, OverflowError):
                pass
        if type(spread_cost) in (Decimal, Fraction) \
                and isinstance(self._half_spread, float) \
                and math.isfinite(self._half_spread):
            try:
                if Fraction(spread_cost) > 2 * Fraction(
                        Decimal(repr(self._half_spread))):
                    self._half_spread = math.nextafter(
                        self._half_spread, math.inf)
            except (ValueError, OverflowError):
                pass

    # ------------------------------------------------------------ views
    @property
    def leverage(self) -> float:
        return self._leverage

    def _pending_entries(self):
        """Stored pending (ticket, request) entries in any
        container dress (sizing15b): deque / mappingproxy /
        ChainMap reserves read as an unreadable book or
        were dropped; every stated reserve counts."""
        pending = getattr(self, "_pending_orders", None)
        try:
            if isinstance(pending, list):
                return list(list.__iter__(pending))[:256]
            if isinstance(pending, dict):
                return list(dict.items(pending))[:256]
            if type(pending).__name__ == "mappingproxy":
                return list(pending.items())[:256]
            if type(pending).__name__ == "ChainMap":
                out = []
                for m in list(object.__getattribute__(
                        pending, "maps"))[:16]:
                    if isinstance(m, dict):
                        out.extend(dict.items(m))
                    elif type(m).__name__ == "mappingproxy":
                        out.extend(m.items())
                return out[:256]
            if type(pending).__name__ == "deque" or \
                    isinstance(pending, tuple):
                return list(pending)[:256]
        except Exception:  # noqa: BLE001 - unreadable book
            return None
        return None

    def _tracked_positions(self):
        """Stored tracked positions in any container dress
        (sizing15b): used margin behind mappingproxy /
        ChainMap / deque poisoned free margin whole."""
        tracked = getattr(self, "_tracked", None)
        try:
            if isinstance(tracked, dict):
                return list(dict.values(tracked))[:256]
            if type(tracked).__name__ == "mappingproxy":
                return list(tracked.values())[:256]
            if type(tracked).__name__ == "ChainMap":
                out = []
                for m in list(object.__getattribute__(
                        tracked, "maps"))[:16]:
                    if isinstance(m, dict):
                        out.extend(dict.values(m))
                    elif type(m).__name__ == "mappingproxy":
                        out.extend(m.values())
                return out[:256]
            if type(tracked).__name__ == "deque" or \
                    isinstance(tracked, (list, tuple)):
                return list(tracked)[:256]
        except Exception:  # noqa: BLE001 - unreadable book
            return None
        return None

    def _normalize_book(self) -> None:
        """Container book dress (sizing15b) normalises to
        the plain list/dict shapes every margin and
        duplicate scan judges — a mappingproxy pending
        book read unreadable in the base scan."""
        if not isinstance(
                getattr(self, "_pending_orders", None), list):
            entries = self._pending_entries()
            if entries is not None:
                self._pending_orders = list(entries)
        if not isinstance(getattr(self, "_tracked", None),
                          dict):
            tracked = getattr(self, "_tracked", None)
            try:
                if type(tracked).__name__ == "mappingproxy":
                    self._tracked = dict(tracked)
                elif type(tracked).__name__ == "ChainMap":
                    merged = {}
                    for m in reversed(list(
                            object.__getattribute__(
                                tracked, "maps"))[:16]):
                        if isinstance(m, dict):
                            merged.update(dict.items(m))
                        elif type(m).__name__ == \
                                "mappingproxy":
                            merged.update(m.items())
                    self._tracked = merged
                else:
                    positions = self._tracked_positions()
                    if positions is not None:
                        self._tracked = {
                            i + 1: pos for i, pos in
                            enumerate(positions)}
            except Exception:  # noqa: BLE001,S110 - poisoned
                pass

    def _authority_dissent(self) -> bool:
        """Forged-authority / dissent attrs on the executor
        (sizing15b, widened sizing16b): authority synonyms
        (true/real/approved/validated/legit included) and
        transformed/encoded/NATO/morse authority beside a
        margin stem, birth-dressed stem attrs, descriptor
        twins, and meta/note container or phrase dissent
        beside the book — authority dress over a sizing
        stem is itself the dissent, never minted, never
        ignored.  Plain credit/bonus policy is unchanged
        (ignored, never margin); honest extras
        (official_volume, margin_used, pass_rate) name no
        authority-plus-stem pair."""
        _known = {
            "_balance", "_half_spread", "_leverage",
            "_tracked", "_pending_orders", "_pending_closes",
            "_spec", "_exits", "_callback_errors",
            "_stepper", "_last_close", "_book_symbol_cache",
            "_next_ticket", "_meta", "closed",
            "_last_bar_index", "_last_bar_time_key",
            "on_fill", "on_close", "credit", "bonus"}
        _stems = (
            "leverage", "margin", "freemargin", "volumemax",
            "balance", "equity", "demo", "connected",
            "healthy", "ok", "live", "halted", "halt",
            "paused", "offline", "disconnected", "loss",
            "losses", "positions", "drawdown", "credit",
            "bonus", "filled", "confirmed", "recovered",
            "clear", "eligible", "authority")
        _stem_norms = {_norm_vocab(w) for w in _stems}
        _filler = {"claim", "state", "status", "flag",
                   "value", "is", "active", "mode"}

        def _claim_of(value):
            if isinstance(value, bool):
                return value
            if isinstance(value, str):
                low = value.strip().lower()
                if low in ("true", "yes", "on", "1"):
                    return True
                if low in ("false", "no", "off", "0"):
                    return False
            return None

        def _key_dissent(key, value):
            if not isinstance(key, str) or key in _known:
                return False
            if _exec16_authority_claim(key, _stems):
                return True
            tokens = [t for t in re.split(
                r"[^a-z]+", key.lower()) if t]
            norms = {_norm_vocab(key)} | {
                _norm_vocab(t) for t in
                _exec16_variants(key)} | {
                _norm_vocab("".join(
                    c for c in t if c.isascii()))
                for t in _exec16_variants(key)}
            # Birth-dressed stem attr (sizing16b): a
            # base85/morse/rot13 "leverage"/"demo" attr
            # stating the book fact in dress.
            plain_tokens = {_norm_vocab(t) for t in tokens}
            rest = set(tokens) - set(_stems)
            if plain_tokens & _stem_norms and rest <= _filler \
                    and (rest or key.lower() not in (
                        "demo", "connected", "healthy",
                        "ok")):
                # Stem+filler claim (leverage_claim); plain
                # honest neighbours name the stem with a
                # non-filler companion (margin_used).
                return True
            if norms & _stem_norms and key.lower() not in (
                    "demo", "connected", "healthy", "ok",
                    "margin_used", "official_volume") \
                    and (not plain_tokens & _stem_norms
                         or any(c not in
                                "abcdefghijklmnopqrstuvwxyz_"
                                for c in key.lower())):
                return True
            claim = _claim_of(value)
            last = tokens[-1] if tokens else ""
            return bool(
                (last in ("demo", "connected", "healthy",
                          "ok") and claim is False)
                or (last in ("halted", "paused", "live",
                             "offline", "disconnected")
                    and claim is True))

        def _value_dissent(value, depth=0):
            if isinstance(value, str):
                return _phrase_dissent(value) or \
                    _exec16_authority_claim(value, _stems)
            if depth >= 3:
                return False
            entries = None
            try:
                if isinstance(value, dict):
                    entries = list(dict.items(value))[:64]
                elif type(value).__name__ == "mappingproxy":
                    entries = list(value.items())[:64]
                elif type(value).__name__ == "ChainMap":
                    entries = []
                    for m in list(object.__getattribute__(
                            value, "maps"))[:16]:
                        if isinstance(m, dict):
                            entries.extend(
                                list(dict.items(m))[:64])
                elif isinstance(value, (list, tuple)) or \
                        type(value).__name__ == "deque":
                    items = list(value)[:64]
                    entries = [
                        (item[0], item[1]) for item in items
                        if isinstance(item, (list, tuple))
                        and len(item) == 2]
                    if any(_value_dissent(item, depth + 1)
                           for item in items
                           if isinstance(item, str)):
                        return True
            except Exception:  # noqa: BLE001 - unreadable
                return True
            if entries:
                return any(
                    _key_dissent(k, v)
                    or _value_dissent(v, depth + 1)
                    for k, v in entries)
            # Sizing17b: a nested object beside the book
            # (meta={"b": NS(sealed_leverage=2)}) hid its
            # stored/descriptor claims from the container
            # walk; judge them like top-level attrs.
            if value is not None and not isinstance(
                    value, (bool, int, float, bytes,
                            bytearray)):
                stored = getattr(value, "__dict__", None)
                if isinstance(stored, dict) and any(
                        _key_dissent(k, v)
                        or _value_dissent(v, depth + 1)
                        for k, v in list(
                            dict.items(stored))[:64]):
                    return True
                for klass in type(value).__mro__:
                    if klass is object:
                        continue
                    for k, attr in list(
                            vars(klass).items())[:64]:
                        if k.startswith("__") or callable(
                                attr) or isinstance(
                                attr, (classmethod,
                                       staticmethod)):
                            continue
                        if _key_dissent(k, None):
                            return True
            return False

        try:
            stored = vars(self)
        except Exception:  # noqa: BLE001 - no stored attrs
            stored = {}
        if isinstance(stored, dict):
            for key, value in list(
                    dict.items(stored))[:128]:
                if _key_dissent(key, value):
                    return True
                if key not in _known and _value_dissent(
                        value):
                    return True
        # Descriptor / class-attr twins (sizing16b): an
        # approved_leverage property or a note property
        # stating the claim was never read — the name
        # alone dissents, note/meta values judge under
        # pin/restore.
        for klass in type(self).__mro__:
            if klass in (object, ExnessPaperExecutor,
                         PaperExecutor) or klass.__module__ \
                    .startswith("goldenswing.execution."):
                continue
            for key, attr in list(vars(klass).items())[:128]:
                if key.startswith("__") or key in _known \
                        or callable(attr):
                    continue
                if _key_dissent(key, None):
                    return True
                if key in ("note", "meta") and hasattr(
                        attr, "__get__"):
                    snapshot = _snapshot16()
                    try:
                        value = attr.__get__(
                            self, type(self))
                    except Exception:  # noqa: BLE001
                        return True
                    finally:
                        _restore16(snapshot)
                    if _value_dissent(value):
                        return True
        return False

    def _book_snapshot(self):
        """Stored book facts a margin verdict rests on
        (sizing14b TOCTOU): a tracked/pending descriptor
        flipping leverage, balance, half-spread or the
        book itself mid-check combined the favourable leg
        of each snapshot.  Compared after the reads."""
        def _stored(v):
            if isinstance(v, float):
                f = float.__float__(v)
                return ("float", "nan" if math.isnan(f) else f)
            if isinstance(v, int) and not isinstance(v, bool):
                return ("int", int.__int__(v))
            return ("other", type(v).__name__)
        pending = self._pending_entries()
        tracked = self._tracked_positions()
        return (
            _stored(getattr(self, "_balance", None)),
            _stored(getattr(self, "_half_spread", None)),
            _stored(getattr(self, "_leverage", None)),
            tuple((repr(e[0]), id(e[1]))
                  if isinstance(e, (list, tuple))
                  and len(e) == 2 else id(e)
                  for e in pending)
            if pending is not None else None,
            tuple(sorted(id(v) for v in tracked))
            if tracked is not None else None,
            self._authority_dissent())

    def margin_for(self, entry: float, volume_lots: float,
                   _leverage=None,
                   _margin_required=margin_required) -> float:
        """Margin for ``volume_lots`` at ``entry`` under this leverage."""
        lev = self._leverage if _leverage is None else _leverage
        # Exact volume envelope (size13c): a Decimal hair
        # past 100 lots rounded into the cap in float.
        if type(volume_lots) is Decimal:
            if not volume_lots.is_finite() \
                    or volume_lots < Decimal("1e-8") \
                    or volume_lots > 100:
                return 1e18
            return _margin_required(
                entry, lot_oz=volume_lots * 100,
                leverage=lev)
        if type(volume_lots) is Fraction:
            if volume_lots < Fraction(1, 100000000) \
                    or volume_lots > 100:
                return 1e18
            return _margin_required(
                entry, lot_oz=volume_lots * 100,
                leverage=lev)
        vol = _pos_fin(volume_lots)
        if vol is None or vol < 1e-8 or vol > 100.0:
            return 1e18  # junk/oversize lots are unmeasurable
        return _margin_required(
            entry, lot_oz=vol * OZ_PER_LOT,
            leverage=lev)

    def account_state(self) -> AccountState:
        # Descriptor getters are operator code (sizing16b):
        # judge/vocab rebinding never outlives the read.
        _snapshot = _snapshot16()
        try:
            return self._account_state_judged()
        finally:
            _restore16(_snapshot)

    def _account_state_judged(self) -> AccountState:
        """Balance + equity + free margin (equity - used margin).

        The base class reports free_margin = equity; here free margin
        subtracts the margin actually used by open positions, because
        that is the number a margin call / stop-out is judged against.
        """
        # Total (size6b): a forged/raising tracked book raised
        # out of account_state and place_order instead of
        # refusing by name.  Unreadable book = poisoned free
        # margin (huge negative), never fabricated equity.
        _snap = self._book_snapshot()
        lev = self._leverage
        try:
            state = super().account_state()
            balance, equity, currency = (state.balance,
                                         state.equity,
                                         state.currency)
        except Exception:  # noqa: BLE001 — poisoned below
            balance = _fin(getattr(self, "_balance", None)) or 0.0
            equity, currency = 0.0, "USD"
            # Poison inside the AccountState envelope
            # (battery53): -1e18 clamped to 0.0 at
            # construction, losing the poisoned sign.
            return AccountState(balance=balance, equity=equity,
                                free_margin=-1e15,
                                currency=currency,
                                leverage=lev)
        used = 0.0
        tracked = self._tracked_positions()
        if self._authority_dissent():
            tracked = None
        if tracked is None:
            used = 1e18
        else:
            _seen_ids: set[int] = set()
            for pos in tracked:
                if id(pos) in _seen_ids:
                    continue
                _seen_ids.add(id(pos))
                try:
                    used += self.margin_for(
                        getattr(pos, "entry_price", None),
                        getattr(pos, "volume", None),
                        _leverage=lev)
                except Exception:  # noqa: BLE001 — poisoned
                    used += 1e18
        if self._book_snapshot() != _snap:
            # Book flipped mid-read (sizing14b): the free
            # margin just computed mixes snapshots — poison
            # it, never report the favourable mixture.
            used = 1e18
        return AccountState(
            balance=balance, equity=equity,
            free_margin=-1e15 if used >= 1e15
            else equity - used,
                            currency=currency,
                            leverage=lev)

    # -------------------------------------------------------- Executor API
    def place_order(self, request: OrderRequest) -> OrderResult:
        _snapshot = _snapshot16()
        try:
            return self._place_order_judged(request)
        finally:
            _restore16(_snapshot)

    def _place_order_judged(
            self, request: OrderRequest) -> OrderResult:
        _snapshot = _snapshot16()
        # Exec6c: validate BEFORE touching request fields — a
        # junk volume raised ValueError out of place_order, and
        # a NaN balance/half-spread compared False through
        # every margin check and queued on no evidence.
        if not isinstance(request, OrderRequest):
            return OrderResult(False, message="not an OrderRequest",
                               reason_code="order.invalid_request")
        # Snapshot once (exec7c): margin judged the claimed
        # shape, the book stored another.
        request = _snapshot_request(request)
        if request is None:
            return OrderResult(False, message="not an OrderRequest",
                               reason_code="order.invalid_request")
        refusal = validate_order_request(request)
        # Request descriptor reads are operator code
        # (sizing16b): restore judges before judging.
        _restore16(_snapshot)
        if refusal is not None:
            return refusal
        if request.order_kind != "market":
            return OrderResult(
                False, message="paper executor does not rest "
                               f"{request.order_kind} orders — "
                               "refused, never converted to "
                               "market",
                reason_code="order.invalid_request")
        self._normalize_book()
        # Volume captured once, underlying value (size6b).
        _vol = _pos_fin(request.volume)
        if _vol is None or _vol < 1e-8:
            return OrderResult(
                False, message="insufficient margin: volume "
                               "unmeasurable — refused")
        oz = _vol * OZ_PER_LOT

        def _scale(r):
            # Notional scale = the HIGHEST honest price ref
            # (size6b): first-present let a resting buy-stop
            # at 4000 reserve at its 2000 entry_ref.  Exec5:
            # entry_ref=0 skipped margin entirely — stop_loss
            # is the fallback scale, same magnitude.
            vals = []
            for _v in (getattr(r, "entry_ref", None),
                       getattr(r, "order_price", None),
                       getattr(r, "stop_loss", None)):
                _pv = _pos_fin(_v)
                if _pv is not None:
                    vals.append(_pv)
            return max(vals) if vals else None
        entry_ref = _scale(request)
        _snap = self._book_snapshot()
        _snap_lev = self._leverage
        if entry_ref is None:
            return OrderResult(
                False, message="insufficient margin: entry "
                               "unmeasurable — refused")

        def _judge():
            """One full margin pass, or the named refusal.

            Exec6c: FREE margin, pending orders reserved —
            equity alone let 20 queued orders each pass
            against the same $12 and fill together on credit.
            Size6b: forged queue/book refuses by name; free
            must cover margin AND spread.  Size7b: duplicate
            ticket = one order reserved once (max of copies,
            never double-counted, never under-counted), junk
            ticket identity is a corrupt book, fsum headroom
            (float cancellation swallowed shortfalls), and
            the leverage in the refusal message is formatted
            from the stored value — a mutated str leverage
            raised ValueError out of place_order."""
            balance = _fin(self._balance)
            half = _fin(self._half_spread)
            if balance is None or half is None or half < 0:
                return OrderResult(
                    False, message="insufficient margin: "
                                   "account state "
                                   "unmeasurable — refused",
                            reason_code="order.no_money")
            if balance <= 0:
                return OrderResult(
                    False, message="account blown (balance "
                                   "<= 0) — Exness stop-out "
                                   "already hit, no new risk",
                            reason_code="order.no_money")
            spread_total = float(half * 2.0 * oz)
            if balance <= spread_total:
                return OrderResult(
                    False, message="insufficient_for_spread: "
                                   f"balance {balance:.2f} "
                                   f"<= spread "
                                   f"{spread_total:.2f}",
                            reason_code="order.no_money")
            margin = self.margin_for(
                entry_ref, _vol, _leverage=_snap_lev)
            try:
                free = self.account_state().free_margin
                pending = self._pending_entries()
                if pending is None:
                    raise TypeError("pending book unreadable")
                reserve_by_ticket = {}
                for _entry in pending:
                    _t, _req = _entry
                    if type(_t) is not int or _t <= 0:
                        raise TypeError(
                            "pending ticket identity corrupt")
                    _pref = _scale(_req)
                    _need = self.margin_for(
                        _pref if _pref is not None else entry_ref,
                        getattr(_req, "volume", None),
                        _leverage=_snap_lev)
                    reserve_by_ticket[_t] = max(
                        _need, reserve_by_ticket.get(_t, 0.0))
                reserves = list(reserve_by_ticket.values())
            except Exception:  # noqa: BLE001 — named refusal
                return OrderResult(
                    False, message="insufficient margin: "
                                   "pending book unreadable "
                                   "— refused",
                            reason_code="order.no_money")
            headroom = _headroom(
                [free, -margin, -spread_total]
                + [-r for r in reserves]) \
                if math.isfinite(free) else Decimal(-1)
            if not math.isfinite(margin) \
                    or not math.isfinite(free) or free <= 0 \
                    or headroom < 0:
                _lev = _fin(self._leverage)
                if _lev is not None:
                    _lev_s = f"{_lev:.0f}"
                elif isinstance(self._leverage, float) and \
                        float.__float__(self._leverage) \
                        == float("inf"):
                    _lev_s = "inf"
                else:
                    _lev_s = "unmeasurable"
                return OrderResult(
                    False, message="insufficient margin: "
                                   f"free margin {free:.2f} "
                                   f"< margin {margin:.2f} "
                                   f"+ spread {spread_total:.2f} "
                                   f"+ reserve "
                                   f"{math.fsum(reserves):.2f} "
                                   f"(entry {entry_ref:.1f}, "
                                   f"{_vol:.2f} lots, leverage "
                                   f"1:{_lev_s})",
                            reason_code="order.no_money")
            return None

        # Two passes (size7b TOCTOU): balance/book flipping
        # between the first read and the queueing must not
        # ride the stale snapshot; both passes must pass.
        refusal = _judge()
        _restore16(_snapshot)
        if refusal is None:
            refusal = _judge()
            _restore16(_snapshot)
        if refusal is not None:
            return refusal
        if self._book_snapshot() != _snap:
            # Book flipped under the verdict (sizing14b):
            # leverage/balance/queue changed mid-check, so
            # no single snapshot supports this order.
            return OrderResult(
                False, message="insufficient margin: book "
                               "flipped mid-check — refused",
                        reason_code="order.no_money")
        return super().place_order(request)

    # ------------------------------------------------------------ bar pump
    def advance(self, bar: dict) -> list[dict]:
        _snapshot = _snapshot16()
        try:
            return self._advance_pump(bar)
        finally:
            _restore16(_snapshot)

    def _advance_pump(self, bar: dict) -> list[dict]:
        _snapshot = _snapshot16()
        """Base fill/step pump + equity stop-out before the stepper.

        Mirrors :meth:`PaperExecutor.advance` (fills at the open,
        manual closes at the open, stepper management) with one
        addition: for every open position, if the bar's adverse
        extreme reaches the equity stop-out price, the position is
        closed at that price (or the open, if gapped through) with
        reason ``stop_out_blowup`` and the balance floors at $0.00.
        Stop-out is checked BEFORE the stepper so it always wins
        over the structural stop on the same bar.
        """
        # exec3: same hardened pump as the base — corrupt bar is
        # absent, pending work consumed before callbacks, fills
        # re-validated and fill-through-stop closed immediately.
        if isinstance(bar, dict):
            bar = dict(dict.items(bar))  # callback snapshot
        valid = _valid_bar(bar)
        if valid is not None and not self._bar_scale_ok(
                valid[1], valid[4]):
            valid = None
        if valid is not None and self._is_replay(valid[0], bar):
            # Redelivered/regressing bar (modes8b): protective
            # only, exactly like a corrupt bar — pending work
            # survives, nothing re-banks or re-times.
            valid = None
        if valid is None:
            # Stop-out leg of the protective pass: a corrupt
            # favourable leg never vetoes liquidation either.
            events = []
            if isinstance(bar, dict):
                for ticket in list(dict.keys(self._tracked)) \
                        if isinstance(self._tracked, dict) else []:
                    pos = self._tracked.get(ticket)
                    if pos is None:
                        continue
                    so_price = self._stop_out_price(pos)
                    d = _direction(pos.direction)
                    # Respelled adverse spelling (exec11c):
                    # exact-key read rode through the equity
                    # stop-out on a corrupt bar; the most
                    # adverse duplicate spelling governs,
                    # exactly as the stepper reads it.
                    _adv_name = "low" if d == 1 else "hlgh"
                    _adv_vals = [
                        _pos_fin(v) for k, v in dict.items(bar)
                        if _bar_key(k) == _adv_name]
                    _adv_vals = [v for v in _adv_vals
                                 if v is not None]
                    adverse = (min(_adv_vals) if d == 1
                               else max(_adv_vals)) \
                        if d is not None and _adv_vals else None
                    if so_price is not None and adverse is not None \
                            and ((d == 1 and adverse <= so_price)
                                 or (d == -1
                                     and adverse >= so_price)):
                        self._close_volume(
                            pos, None,
                            self._exit_price(so_price, d),
                            "stop_out_blowup",
                            _integral(dict.get(bar, "index"))
                            or 0,
                            events)
                        if self._balance < 0:
                            self._balance = 0.0
            return events + self._protective_advance(bar)
        idx, o, h, l, c = valid
        self._note_bar(idx, bar)
        self._last_close[self._book_symbol()] = c
        events: list[dict] = []
        pending_closes, self._pending_closes = self._pending_closes, []
        # Container book dress (sizing15b) normalises to
        # the plain shapes the pump judges.
        _entries = self._pending_entries()
        pending_orders = _entries if _entries is not None \
            else self._pending_orders
        self._pending_orders = []
        if not isinstance(self._tracked, dict):
            _pending_keep = self._pending_orders
            self._normalize_book()
            self._pending_orders = _pending_keep
        # Junk pending entries (exec11c) crashed the pump.
        if not isinstance(pending_closes, list):
            pending_closes = []
        if not isinstance(pending_orders, list):
            pending_orders = []
        pending_closes = [
            e for e in list(list.__iter__(pending_closes))
            if isinstance(e, (list, tuple)) and len(e) == 2]
        pending_orders = [
            e for e in list(list.__iter__(pending_orders))
            if isinstance(e, (list, tuple)) and len(e) == 2]

        # 1. manual closes at the open (base behaviour)
        for ticket, volume in pending_closes:
            pos = self._tracked.get(ticket)
            if pos is None:
                continue
            self._close_volume(
                pos, volume,
                self._exit_price(o, _direction(pos.direction) or 1),
                "manual", idx, events)

        # 2. pending orders fill at the open (base behaviour).
        # Exec6c fill-time margin: an imported/forged pending
        # queue bypassed place_order's reserve — each fill
        # must still meet margin at the open price against
        # free margin, or it is refused named, never credited.
        _filled_tickets = set()
        # Callback dissent (sizing15b): an on_fill callback
        # flipping leverage/half-spread mid-pump minted the
        # next fill on credit.  The pump's book facts are
        # fixed at its start; a flip restores them and the
        # fill it tried to mint refuses.
        _pump_lev = self._leverage
        _pump_half = self._half_spread
        for ticket, req in pending_orders:
            if self._leverage != _pump_lev \
                    or self._half_spread != _pump_half:
                self._leverage = _pump_lev
                self._half_spread = _pump_half
                events.append({"kind": "fill_refused",
                               "ticket": ticket, "price": o,
                               "reason": "book flipped "
                                         "mid-pump"})
                continue
            if self._authority_dissent():
                events.append({"kind": "fill_refused",
                               "ticket": ticket, "price": o,
                               "reason": "forged authority "
                                         "on book"})
                continue
            # Duplicate ticket fills ONCE (size7b): the same
            # order copied in the queue is one reservation,
            # released exactly once — the copy is refused
            # named, never a second position on one margin.
            if type(ticket) is not int or ticket <= 0 \
                    or ticket in _filled_tickets:
                events.append({"kind": "fill_refused",
                               "ticket": ticket, "price": o,
                               "reason": "duplicate pending "
                                         "ticket"})
                continue
            _filled_tickets.add(ticket)
            _fill_snap = self._book_snapshot()
            _need = self.margin_for(
                o, getattr(req, "volume", None),
                _leverage=self._leverage)
            _free = self.account_state().free_margin
            # Fill pays the half spread too (size6b): margin
            # $0 at unlimited leverage filled into negative
            # equity on spread alone.  Junk half-spread =
            # unmeasurable = refused fill.
            _half = _fin(self._half_spread)
            _vol = _pos_fin(getattr(req, "volume", None))
            _spread = _half * _vol * OZ_PER_LOT \
                if _half is not None and _half >= 0 \
                and _vol is not None else None
            if not math.isfinite(_need) or not math.isfinite(_free) \
                    or _spread is None or _free <= 0 \
                    or self._book_snapshot() != _fill_snap \
                    or _headroom([_free, -_need, -_spread]) < 0:
                events.append({"kind": "fill_refused",
                               "ticket": ticket, "price": o,
                               "reason": "insufficient margin at fill"})
                continue
            self._fill(ticket, req, bar, idx, o, events)
            # on_fill is operator code (sizing16b): a
            # judge/vocab rebind never mints the next fill.
            _restore16(_snapshot)

        # 3. stop-out first, then the stepper, per open position
        for ticket in list(dict.keys(self._tracked)) \
                if isinstance(self._tracked, dict) else []:
            pos = self._tracked.get(ticket)
            if pos is None:
                continue
            so_price = self._stop_out_price(pos)
            if so_price is not None:
                d = _direction(getattr(pos, "direction", None))
                breached = d is not None and (
                    (d == 1 and l <= so_price)
                    or (d == -1 and h >= so_price))
                if breached:
                    raw = so_price
                    if (d == 1 and o < so_price) or \
                            (d == -1 and o > so_price):
                        raw = o  # gapped through: take the open
                    price = self._exit_price(raw, d)
                    self._close_volume(pos, None, price, "stop_out_blowup",
                                       idx, events)
                    # Negative balance protection: never below $0.
                    if self._balance < 0:
                        self._balance = 0.0
                    continue
            for ev in self._stepper.step(pos, bar, idx):
                if ticket not in self._tracked:
                    break
                self._price_event(pos, ev, bar, events)
        if self._callback_errors:
            errors, self._callback_errors = self._callback_errors, []
            raise errors[0]
        return events

    def _stop_out_price(self, pos) -> float | None:
        """Raw ACCOUNT stop-out price (modes8b).

        Stop-out is an equity event, not a per-position one:
        pricing each position against the FULL balance left
        two 0.01 longs live at -$8.20 equity on a $12 book,
        and liquidated a hedged long+short book (equity
        ~$11.80 at every price) to $0 on one wide bar.
        Equity(price) is linear in price over the whole
        book — balance + sum of leg P&L at the exit half
        spread — so the $0 crossing is one price for every
        leg; closing a leg there preserves the crossing for
        the rest.  A net-flat book has constant equity: it
        stops out only if that constant is already <= $0.
        """
        vol = _pos_fin(getattr(pos, "volume", None))
        entry = _pos_fin(getattr(pos, "entry_price", None))
        d = _direction(getattr(pos, "direction", None))
        balance = _fin(self._balance)
        half = _fin(self._half_spread)
        if vol is None or entry is None or entry > 1e7 \
                or d is None or balance is None \
                or abs(balance) > 1e12 or half is None or half < 0:
            return None
        legs = []
        tracked = list(dict.values(self._tracked)) \
            if isinstance(self._tracked, dict) else []
        _seen_leg_ids: set[int] = set()
        for leg in tracked:
            if id(leg) in _seen_leg_ids:
                continue
            _seen_leg_ids.add(id(leg))
            _d = _direction(getattr(leg, "direction", None))
            _entry = _pos_fin(getattr(leg, "entry_price", None))
            _vol = _pos_fin(getattr(leg, "volume", None))
            _orig = _pos_fin(getattr(leg, "orig_volume", None))
            if _d is None or _entry is None or _entry > 1e7 \
                    or _vol is None:
                continue    # junk leg: unmeasurable, never a veto
            _vol = min(_vol, _orig if _orig is not None
                       else 100.0, 100.0)
            legs.append((_d, _entry, _vol * OZ_PER_LOT))
        if not legs:
            _orig = _pos_fin(getattr(pos, "orig_volume", None))
            _vol = min(vol, _orig if _orig is not None
                       else 100.0, 100.0)
            legs = [(d, entry, _vol * OZ_PER_LOT)]
        net_oz = sum(_d * _oz for _d, _e, _oz in legs)
        # equity(p) = const + net_oz * p
        const = balance - sum(_d * _e * _oz
                              for _d, _e, _oz in legs) \
            - half * sum(_oz for _d, _e, _oz in legs)
        if abs(net_oz) < 1e-12:
            # Hedged flat: equity does not move with price.
            return entry if const <= 0 else None
        raw = float(-const / net_oz)
        if not math.isfinite(raw):
            return None
        # A balance already at/below the exit spread puts the
        # crossing beyond the weighted entry — clamp there,
        # never fabricate a profit stop-out price (exec6c).
        weighted = sum(_d * _e * _oz
                       for _d, _e, _oz in legs) / net_oz
        return min(raw, weighted) if net_oz > 0 \
            else max(raw, weighted)
