"""Core data structures for the market-reading layer.

Every timestamp in this module is a *bar index* in the source frame, and every
event records the bar at which it became *known* (``confirmed_at`` / creation
bar).  A :class:`MarketState` for bar ``t`` is built exclusively from events
known at or before ``t`` — that is what makes the reader causal.
"""
from __future__ import annotations

# ------------------------------------------------------------------
# Fail-closed canonicalization (round9b).  These dataclasses are
# the reader's evidence surface: a forged/incoherent field must
# read as ABSENT (NaN price, 0 direction/bias, "" kind, neutral
# enum, None age, inactive zone), never as minted evidence, and
# type dress (EvilInt/EvilStr/bool/Decimal...) canonicalizes to
# plain stored values so equality/hash/repr cannot be spoofed.
# Honest reader constructions are unchanged.  Post-init reads
# stored slots directly: a subclass property claiming other
# values must not reach canonicalization or the properties.
# ------------------------------------------------------------------
import decimal as _decimal
import fractions as _fractions
import math as _math
import sys as _sys
from dataclasses import dataclass, field
from types import MappingProxyType as _MappingProxyType


def _stored(obj, cls, name):
    try:
        return cls.__dict__[name].__get__(obj)
    except Exception:  # noqa: BLE001
        return None


def _canon(obj, cls, name, value):
    object.__setattr__(obj, name, value)


def _slot_present(obj, cls, name) -> bool:
    try:
        cls.__dict__[name].__get__(obj)
    except Exception:  # noqa: BLE001
        return False
    return True


def _slots_complete(obj, cls, names) -> bool:
    return all(_slot_present(obj, cls, name) for name in names)


def _from_dataclass_init() -> bool:
    """True when the assignment comes from a generated
    dataclass __init__ (which calls __post_init__ itself
    right after): re-canonicalizing per field there would
    judge a half-built object.  Plain assignment anywhere
    else is post-construction mutation and is judged."""
    frame = _sys._getframe(2)
    try:
        code = frame.f_code
        return code.co_name == "__init__" \
            and code.co_filename == "<string>"
    finally:
        del frame


class _AssignmentGuard:
    """Mutable evidence classes (reader16b): plain
    assignment after construction re-canonicalizes the
    whole object, exactly as construction would — a pool
    swept before it was created, an inverted zone or junk
    dress assigned post-hoc reads absent, never minted.
    Honest lifecycle mutation (mitigated/swept/cleared
    stamps, pool merge price/strength) is the identity.
    Frozen classes already refuse assignment;
    object.__setattr__ remains the in-process boundary."""

    __slots__ = ()
    _guard_base = None
    _guard_fields = ()

    def __setattr__(self, name, value):
        object.__setattr__(self, name, value)
        if name in self._guard_fields \
                and not _from_dataclass_init() \
                and _slots_complete(self, self._guard_base,
                                    self._guard_fields):
            self.__post_init__()


def _plain_float(v):
    """Plain finite float from a real number, else None."""
    if isinstance(v, bool):
        return None
    if isinstance(v, _decimal.Decimal):
        # Magnitude from the exponent, never an astronomical
        # integer ratio (Decimal("1e100000000") materialized
        # a hundred-million-digit int).  Stored tuple wins
        # over a subclass __float__ claim.
        try:
            sign, digits, exponent = \
                _decimal.Decimal.as_tuple(v)
            if not digits or not isinstance(exponent, int):
                return None
            adjusted = exponent + len(digits) - 1
            if adjusted > 308:
                return None
            if adjusted < -324:
                return 0.0
            if len(digits) > 25:
                exponent += len(digits) - 25
                digits = digits[:25]
            fv = float(_decimal.Decimal((sign, digits, exponent)))
        except Exception:  # noqa: BLE001
            return None
    elif isinstance(v, _fractions.Fraction):
        try:
            num = _fractions.Fraction.numerator.__get__(v)
            den = _fractions.Fraction.denominator.__get__(v)
            if den == 0:
                return None
            diff = num.bit_length() - den.bit_length()
            if diff > 1024:
                return None
            if diff < -1100:
                return 0.0
            shift = max(num.bit_length(), den.bit_length()) - 1024
            if shift > 0:
                num >>= shift
                den >>= shift
                if den == 0:
                    return None
            fv = num / den
        except Exception:  # noqa: BLE001
            return None
    elif isinstance(v, int):
        try:
            fv = float(int.__int__(v))
        except Exception:  # noqa: BLE001
            return None
    elif isinstance(v, float):
        # Stored value wins: a float subclass __float__ claim
        # (stored 1.0, claims the close scale) is dress.
        fv = float.__float__(v)
    else:
        # numpy floating scalars only (stored wins over a
        # subclass __float__); a registered Real with no stored
        # value is absent, never a minted price.
        numpy = _sys.modules.get("numpy")
        if numpy is None or not isinstance(
                v, (numpy.floating, numpy.integer)):
            return None
        try:
            fv = float(numpy.floating.__float__(v)) \
                if isinstance(v, numpy.floating) \
                else float(numpy.integer.__int__(v))
        except Exception:  # noqa: BLE001
            return None
    return fv if _math.isfinite(fv) else None


def _price(v) -> float:
    fv = _plain_float(v)
    if fv is None or not 1e-12 <= fv <= 1e12:
        return float("nan")
    return fv


def _plain_int(v):
    """Plain int for an integral value (int/Decimal/Fraction
    dress, stored wins), else None.  None is distinct from
    every real value: an absent direction must never read as
    -1 (bearish) through a sentinel collision."""
    if isinstance(v, bool):
        return None
    try:
        if isinstance(v, _decimal.Decimal):
            _sign, digits, exponent = \
                _decimal.Decimal.as_tuple(v)
            if not digits or not isinstance(exponent, int):
                return None
            # Every consumer range is <= 1e12; a larger
            # magnitude is absent, never a giant ratio.
            if exponent + len(digits) - 1 > 18:
                return None
            num, den = _decimal.Decimal.as_integer_ratio(v)
            return num if den == 1 else None
        if isinstance(v, _fractions.Fraction):
            if _fractions.Fraction.denominator.__get__(v) != 1:
                return None
            num = _fractions.Fraction.numerator.__get__(v)
            return num if num.bit_length() <= 63 else None
        if isinstance(v, int):
            return int.__int__(v)
        numpy = _sys.modules.get("numpy")
        if numpy is not None and isinstance(v, numpy.integer):
            # Stored wins over a subclass __int__ claim; a
            # registered Integral with no stored value is absent.
            return numpy.integer.__int__(v)
    except Exception:  # noqa: BLE001
        return None
    return None


def _bar_index(v) -> int:
    iv = _plain_int(v)
    if iv is None or not -10**12 <= iv <= 10**12:
        return -1
    return iv


def _direction(v) -> int:
    iv = _plain_int(v)
    return iv if iv in (-1, 1) else 0


def _bias(v) -> int:
    iv = _plain_int(v)
    return iv if iv in (-1, 0, 1) else 0


def _enum(v, allowed, absent):
    if isinstance(v, str):
        sv = str.__str__(v)
        if sv in allowed:
            return sv
    return absent


def _stamp(v):
    """Mitigation/sweep stamp: None stays active-eligible; a
    valid bar stays; junk becomes -1 (inactive), never None —
    canonicalizing junk to None would reactivate the zone."""
    if v is None:
        return None
    iv = _bar_index(v)
    return iv if iv >= 0 else -1


def _age(v, index):
    iv = _bar_index(v)
    return iv if 0 <= iv <= index else None


def _unit(v, lo, hi, neutral):
    fv = _plain_float(v)
    return fv if fv is not None and lo <= fv <= hi else neutral


def _signed(v):
    # ATR-normalised ratios: finite-but-astronomical (1e308)
    # overflowed downstream scoring to inf — absent, never a
    # minted displacement/momentum voice.
    fv = _plain_float(v)
    return fv if fv is not None and abs(fv) <= 1e6 else 0.0


def _magnitude(v):
    fv = _plain_float(v)
    return fv if fv is not None and 0 <= fv <= 1e6 else 0.0


def _near_close(price, close) -> bool:
    """Reader scale band (reader10a): evidence beside an
    honest close must live within 5x of it — a 37000 pool /
    swing / zone beside a 2000 close is foreign-scale, absent.
    An absent close cannot judge scale, so it does not nuke
    evidence on its own."""
    if close is None or not _exact_price(close):
        return True
    return close / 5.0 <= price <= close * 5.0


def _plain_bool(v) -> bool:
    """Exact boolean dress only: plain True, or numpy bool_
    True (the reader _snapshot contract — a killzone read off
    a numpy session array is honest evidence).  1 / "yes" /
    EvilInt are absent, never a minted True.  numpy is looked
    up in sys.modules: a bool_ instance cannot exist unless
    numpy is already loaded, and state stays numpy-free."""
    if v is True:
        return True
    numpy = _sys.modules.get("numpy")
    return bool(numpy is not None
                and isinstance(v, numpy.bool_)
                and numpy.bool_.__bool__(v))


def _copy_list(v):
    """Snapshot copy: caller mutation after construction must
    not rewrite the state; stored items win over a lying
    subclass __iter__; non-list junk is absent ([])."""
    if isinstance(v, list):
        return list(list.__iter__(v))
    if isinstance(v, tuple):
        return list(tuple.__iter__(v))
    return []




def _restore(obj, cls, state):
    """__setstate__ body: restore (pickle/copy) bypasses
    __init__/__post_init__, so a crafted state re-canonicalizes
    exactly as construction would.  Handles the list form
    (dataclass slots), (None, dict) and plain dict states;
    missing fields take their dataclass defaults."""
    from dataclasses import MISSING, fields

    names = [f.name for f in fields(cls)]
    # Stored-container snapshot (reader15b): a lying
    # dict/list/tuple subclass __iter__/__getitem__/keys
    # callback must not run (it rebound the judge globals
    # mid-restore); stored items/elements win, exactly as
    # _copy_list.  Inner (None, dict) state likewise.
    if isinstance(state, dict):
        values = dict(dict.items(state))
    elif isinstance(state, (list, tuple)):
        seq = list(list.__iter__(state)) \
            if isinstance(state, list) \
            else list(tuple.__iter__(state))
        if seq and not isinstance(seq[0], (dict, type(None))):
            values = dict(zip(names, seq))
        elif len(seq) > 1 and isinstance(seq[1], dict):
            values = dict(dict.items(seq[1]))
        else:
            values = {}
    else:
        values = {}
    for f in fields(cls):
        if f.name in values:
            value = values[f.name]
        elif f.default is not MISSING:
            value = f.default
        elif f.default_factory is not MISSING:  # type: ignore
            value = f.default_factory()  # type: ignore
        else:
            value = None
        object.__setattr__(obj, f.name, value)
    obj.__post_init__()


def _trusted_tz_state(tz) -> bool:
    """Exact zoneinfo/fixed-offset, or genuine pytz/dateutil
    (never a subclass overriding utcoffset — it minted a
    killzone clock in the session modules)."""
    from datetime import timezone
    from zoneinfo import ZoneInfo

    if tz is None or type(tz) is timezone or type(tz) is ZoneInfo:
        return True
    try:
        from dateutil import tz as _dtz

        if type(tz) in (_dtz.tzfile, _dtz.tzutc, _dtz.tzoffset,
                        _dtz.tzrange, _dtz.tzstr):
            return True
    except Exception:  # noqa: BLE001, S110
        pass
    try:
        import pytz
        import pytz.tzinfo

        if type(tz) is pytz.UTC:
            return True
        if type(tz).__bases__ not in (
                (pytz.tzinfo.DstTzInfo,),
                (pytz.tzinfo.StaticTzInfo,)):
            return False
        return all(
            getattr(type(tz), name) is getattr(
                pytz.tzinfo.BaseTzInfo, name, None)
            or getattr(type(tz), name) is getattr(
                pytz.tzinfo.DstTzInfo, name, None)
            for name in ("utcoffset", "dst", "tzname", "fromutc"))
    except Exception:  # noqa: BLE001
        return False


# perf19 exact-plain fast paths: when every stored field is an
# exact plain type and already canonical/coherent, the
# canonicalization below is the identity, so __post_init__
# returns without it.  Type checks precede membership tests
# (a lying subclass __eq__ is never consulted), subclass
# instances fall through (stored-slot canonicalization wins),
# and MarketState still copies its lists (_copy_list parity).
# Anything non-exact takes the original body verbatim.
def _exact_price(v):
    return type(v) is float and 1e-12 <= v <= 1e12


def _exact_bar(v):
    return type(v) is int and -10**12 <= v <= 10**12


def _exact_stamp(v):
    return v is None or (type(v) is int and 0 <= v <= 10**12)

@dataclass(frozen=True, slots=True)
class SwingPoint:
    """A confirmed fractal swing."""

    price: float
    index: int          # bar where the swing extreme sits
    confirmed_at: int   # bar where the fractal became knowable (index + n)
    kind: str           # "high" | "low"

    def __setstate__(self, state):
        _restore(self, SwingPoint, state)

    def __post_init__(self):
        if type(self) is SwingPoint:
            try:
                if _exact_price(self.price) \
                        and type(self.index) is int \
                        and 0 <= self.index <= 10**12 \
                        and _exact_bar(self.confirmed_at) \
                        and self.confirmed_at >= self.index \
                        and type(self.kind) is str \
                        and self.kind in ("high", "low"):
                    return
            except AttributeError:
                pass
        cls = SwingPoint
        _canon(self, cls, "price", _price(_stored(self, cls, "price")))
        index = _bar_index(_stored(self, cls, "index"))
        confirmed = _bar_index(_stored(self, cls, "confirmed_at"))
        kind = _enum(_stored(self, cls, "kind"),
                     ("high", "low"), "")
        if index < 0 \
                or _math.isnan(_price(_stored(self, cls, "price"))):
            # Junk price: no kind claim.  Confirmed-before-
            # index synthetic swings keep their kind label
            # (reader9b pinned); MarketState evidence lists
            # already exclude them as future-known.
            kind = ""
        _canon(self, cls, "index", index)
        _canon(self, cls, "confirmed_at", confirmed)
        _canon(self, cls, "kind", kind)


@dataclass(slots=True)
class FlipLevel(_AssignmentGuard):
    """A broken S/R level — support that broke (now resistance, direction=-1)
    or resistance that broke (now support, direction=+1). The polarity flip
    is a classic reversal setup: price retests the broken level from the
    other side and gets rejected.
    """
    price: float
    broken_at: int       # bar where the break closed beyond the level
    direction: int       # -1: broken support -> resistance | +1: broken resistance -> support
    swing_index: int     # bar of the original swing point
    active: bool = True

    def __setstate__(self, state):
        _restore(self, FlipLevel, state)

    def __post_init__(self):
        if type(self) is FlipLevel:
            try:
                if _exact_price(self.price) \
                        and type(self.direction) is int \
                        and self.direction in (1, -1) \
                        and type(self.broken_at) is int \
                        and type(self.swing_index) is int \
                        and 0 <= self.swing_index \
                        <= self.broken_at <= 10**12 \
                        and type(self.active) is bool:
                    return
            except AttributeError:
                pass
        cls = FlipLevel
        price = _price(_stored(self, cls, "price"))
        broken = _bar_index(_stored(self, cls, "broken_at"))
        swing = _bar_index(_stored(self, cls, "swing_index"))
        direction = _direction(_stored(self, cls, "direction"))
        active = _plain_bool(_stored(self, cls, "active"))
        if _math.isnan(price) or direction == 0 or broken < 0 \
                or swing < 0 or swing > broken:
            active = False
            direction = 0
        _canon(self, cls, "price", price)
        _canon(self, cls, "broken_at", broken)
        _canon(self, cls, "direction", direction)
        _canon(self, cls, "swing_index", swing)
        _canon(self, cls, "active", active)


@dataclass(slots=True)
class LiquidityPool(_AssignmentGuard):
    """Resting stops around an obvious level (buy-side above highs,
    sell-side below lows)."""

    price: float
    side: str           # "bsl" (buy-side, above price action) | "ssl"
    strength: int       # number of swing points clustered at the level
    created_at: int
    swept_at: int | None = None
    cleared_at: int | None = None

    def __setstate__(self, state):
        _restore(self, LiquidityPool, state)

    def __post_init__(self):
        if type(self) is LiquidityPool:
            try:
                if _exact_price(self.price) \
                        and type(self.side) is str \
                        and self.side in ("bsl", "ssl") \
                        and type(self.strength) is int \
                        and 1 <= self.strength <= 10**12 \
                        and type(self.created_at) is int \
                        and 0 <= self.created_at <= 10**12 \
                        and _exact_stamp(self.swept_at) \
                        and _exact_stamp(self.cleared_at) \
                        and (self.swept_at is None
                             or self.swept_at >= self.created_at) \
                        and (self.cleared_at is None
                             or self.cleared_at >= self.created_at) \
                        and (self.swept_at is None
                             or self.cleared_at is None
                             or self.cleared_at >= self.swept_at):
                    return
            except AttributeError:
                pass
        cls = LiquidityPool
        price = _price(_stored(self, cls, "price"))
        side = _enum(_stored(self, cls, "side"),
                     ("bsl", "ssl"), "")
        strength = _bar_index(_stored(self, cls, "strength"))
        created = _bar_index(_stored(self, cls, "created_at"))
        swept = _stamp(_stored(self, cls, "swept_at"))
        cleared = _stamp(_stored(self, cls, "cleared_at"))
        if _math.isnan(price) or strength < 1 or created < 0 \
                or (swept is not None and swept < created) \
                or (cleared is not None and cleared < created) \
                or (swept is not None and cleared is not None
                    and cleared < swept):
            # A pool of zero swings is no evidence; swept /
            # cleared before it was created is incoherent.
            side = ""
        _canon(self, cls, "price", price)
        _canon(self, cls, "side", side)
        _canon(self, cls, "strength", max(0, strength))
        _canon(self, cls, "created_at", created)
        _canon(self, cls, "swept_at", swept)
        _canon(self, cls, "cleared_at", cleared)

    @property
    def active(self) -> bool:
        return _stored(self, LiquidityPool, "side") in ("bsl", "ssl") \
            and _stored(self, LiquidityPool, "swept_at") is None \
            and _stored(self, LiquidityPool, "cleared_at") is None


@dataclass(frozen=True, slots=True)
class SweepEvent:
    """A liquidity sweep: wick beyond a level, close back on the other side.

    ``direction`` is the *trade* direction the sweep sets up: sweeping
    sell-side liquidity below the lows grabs stops and fuels a move UP, so
    ``direction == +1``; sweeping buy-side above the highs gives ``-1``.
    """

    index: int
    level: float
    extreme: float      # wick extreme that took the liquidity
    direction: int      # +1 bullish (swept lows) | -1 bearish (swept highs)

    def __setstate__(self, state):
        _restore(self, SweepEvent, state)

    def __post_init__(self):
        if type(self) is SweepEvent:
            try:
                if type(self.index) is int \
                        and 0 <= self.index <= 10**12 \
                        and _exact_price(self.level) \
                        and _exact_price(self.extreme) \
                        and type(self.direction) is int \
                        and ((self.direction == 1
                              and self.extreme
                              < self.level * (1.0 - 1e-12))
                             or (self.direction == -1
                                 and self.extreme
                                 > self.level * (1.0 + 1e-12))):
                    return
            except AttributeError:
                pass
        cls = SweepEvent
        level = _price(_stored(self, cls, "level"))
        extreme = _price(_stored(self, cls, "extreme"))
        direction = _direction(_stored(self, cls, "direction"))
        # Geometry: +1 swept lows (extreme below level), -1 swept
        # highs (extreme above level); anything else is absent.
        # A sub-hair wick (reader16b, snapshot seam) took no
        # liquidity: extreme must clear the level by 1e-12 rel.
        if _bar_index(_stored(self, cls, "index")) < 0 \
                or _math.isnan(level) or _math.isnan(extreme) \
                or not ((direction == 1
                         and extreme < level * (1.0 - 1e-12))
                        or (direction == -1
                            and extreme
                            > level * (1.0 + 1e-12))):
            direction = 0
        _canon(self, cls, "index", _bar_index(_stored(self, cls, "index")))
        _canon(self, cls, "level", level)
        _canon(self, cls, "extreme", extreme)
        _canon(self, cls, "direction", direction)


@dataclass(frozen=True, slots=True)
class StructureEvent:
    """BOS (break of structure, trend continuation) or CHoCH (change of
    character, trend flip)."""

    index: int
    kind: str           # "BOS" | "CHOCH"
    direction: int      # +1 up break | -1 down break
    level: float        # the swing price that was broken

    def __setstate__(self, state):
        _restore(self, StructureEvent, state)

    def __post_init__(self):
        if type(self) is StructureEvent:
            try:
                if type(self.index) is int \
                        and 0 <= self.index <= 10**12 \
                        and type(self.kind) is str \
                        and self.kind in ("BOS", "CHOCH") \
                        and type(self.direction) is int \
                        and self.direction in (1, -1) \
                        and _exact_price(self.level):
                    return
            except AttributeError:
                pass
        cls = StructureEvent
        _canon(self, cls, "index",
               _bar_index(_stored(self, cls, "index")))
        kind = _enum(_stored(self, cls, "kind"),
                     ("BOS", "CHOCH"), "")
        direction = _direction(_stored(self, cls, "direction"))
        if _bar_index(_stored(self, cls, "index")) < 0 \
                or _math.isnan(_price(_stored(self, cls, "level"))):
            kind, direction = "", 0
        _canon(self, cls, "kind", kind)
        _canon(self, cls, "direction", direction)
        _canon(self, cls, "level", _price(_stored(self, cls, "level")))


@dataclass(slots=True)
class FairValueGap(_AssignmentGuard):
    """3-candle imbalance.  Bullish: low[t] > high[t-2], gap is
    (high[t-2], low[t]).  Known at the close of candle t."""

    top: float
    bottom: float
    direction: int      # +1 bullish | -1 bearish
    created_at: int
    mitigated_at: int | None = None

    def __setstate__(self, state):
        _restore(self, FairValueGap, state)

    def __post_init__(self):
        if type(self) is FairValueGap:
            try:
                if _exact_price(self.top) \
                        and _exact_price(self.bottom) \
                        and self.top > self.bottom \
                        and type(self.direction) is int \
                        and self.direction in (1, -1) \
                        and type(self.created_at) is int \
                        and 0 <= self.created_at <= 10**12 \
                        and _exact_stamp(self.mitigated_at) \
                        and (self.mitigated_at is None
                             or self.mitigated_at
                             >= self.created_at):
                    return
            except AttributeError:
                pass
        cls = FairValueGap
        top = _price(_stored(self, cls, "top"))
        bottom = _price(_stored(self, cls, "bottom"))
        direction = _direction(_stored(self, cls, "direction"))
        created = _bar_index(_stored(self, cls, "created_at"))
        mitigated = _stamp(_stored(self, cls, "mitigated_at"))
        if _math.isnan(top) or _math.isnan(bottom) or top <= bottom \
                or created < 0 \
                or (mitigated is not None and mitigated < created):
            direction = 0
        _canon(self, cls, "top", top)
        _canon(self, cls, "bottom", bottom)
        _canon(self, cls, "direction", direction)
        _canon(self, cls, "created_at", created)
        _canon(self, cls, "mitigated_at", mitigated)

    @property
    def active(self) -> bool:
        return _stored(self, FairValueGap, "direction") in (1, -1) \
            and _stored(self, FairValueGap, "mitigated_at") is None

    @property
    def midpoint(self) -> float:
        # Halve before adding: 0.5*(top+bottom) overflows to inf
        # for finite bounds near float max.  Junk bounds are
        # absent (NaN), never a crash: a huge-int bound
        # overflowed math.isfinite, np.int64 bounds read NaN.
        # Stored values win over wrapper __float__ claims.
        top = _plain_float(_stored(self, FairValueGap, "top"))
        bottom = _plain_float(_stored(self, FairValueGap, "bottom"))
        # Inverted/flat/off-scale bounds are absent: an inverted
        # gap minted a plausible midpoint, 1e308 bounds a
        # foreign-scale one.
        if top is None or bottom is None or top < bottom \
                or not 1e-12 <= bottom or top > 1e12:
            return float("nan")
        return 0.5 * top + 0.5 * bottom


@dataclass(slots=True)
class OrderBlock(_AssignmentGuard):
    """The last opposite candle before a displacement leg that broke
    structure.  Zone is the candle's [low, high]."""

    top: float
    bottom: float
    direction: int      # +1 bullish (demand) | -1 bearish (supply)
    created_at: int
    candle_index: int
    mitigated_at: int | None = None

    def __setstate__(self, state):
        _restore(self, OrderBlock, state)

    def __post_init__(self):
        if type(self) is OrderBlock:
            try:
                if _exact_price(self.top) \
                        and _exact_price(self.bottom) \
                        and self.top >= self.bottom \
                        and type(self.direction) is int \
                        and self.direction in (1, -1) \
                        and type(self.created_at) is int \
                        and 0 <= self.created_at <= 10**12 \
                        and type(self.candle_index) is int \
                        and 0 <= self.candle_index <= 10**12 \
                        and _exact_stamp(self.mitigated_at) \
                        and (self.mitigated_at is None
                             or self.mitigated_at
                             >= self.created_at):
                    return
            except AttributeError:
                pass
        cls = OrderBlock
        top = _price(_stored(self, cls, "top"))
        bottom = _price(_stored(self, cls, "bottom"))
        direction = _direction(_stored(self, cls, "direction"))
        created = _bar_index(_stored(self, cls, "created_at"))
        candle = _bar_index(_stored(self, cls, "candle_index"))
        # Candle-after-creation coherence is enforced by
        # nearest_ob, not here: synthetic/research OBs carry
        # candle metadata their consumers never read.
        mitigated = _stamp(_stored(self, cls, "mitigated_at"))
        if _math.isnan(top) or _math.isnan(bottom) or top < bottom \
                or created < 0 or candle < 0 \
                or (mitigated is not None and mitigated < created):
            direction = 0
        _canon(self, cls, "top", top)
        _canon(self, cls, "bottom", bottom)
        _canon(self, cls, "direction", direction)
        _canon(self, cls, "created_at", created)
        _canon(self, cls, "candle_index", candle)
        _canon(self, cls, "mitigated_at", mitigated)

    @property
    def active(self) -> bool:
        return _stored(self, OrderBlock, "direction") in (1, -1) \
            and _stored(self, OrderBlock, "mitigated_at") is None


for _guard_cls, _guard_names in (
        (FlipLevel, ("price", "broken_at", "direction",
                     "swing_index", "active")),
        (LiquidityPool, ("price", "side", "strength",
                         "created_at", "swept_at",
                         "cleared_at")),
        (FairValueGap, ("top", "bottom", "direction",
                        "created_at", "mitigated_at")),
        (OrderBlock, ("top", "bottom", "direction",
                      "created_at", "candle_index",
                      "mitigated_at"))):
    _guard_cls._guard_base = _guard_cls
    _guard_cls._guard_fields = _guard_names
del _guard_cls, _guard_names


def _exact_evidence(item, cls) -> bool:
    """The class __post_init__ exact-plain gate, read
    directly (perf20b): when it holds, reconstruction is
    the identity and _plain_evidence returns the item, so
    the rebuild is pure repeat — every snapshot re-judged
    every live pool/zone/swing through it.  Conditions
    mirror each post_init gate verbatim; anything else
    falls through to reconstruction whole."""
    try:
        if cls is SwingPoint:
            return _exact_price(item.price) \
                and type(item.index) is int \
                and 0 <= item.index <= 10**12 \
                and _exact_bar(item.confirmed_at) \
                and item.confirmed_at >= item.index \
                and type(item.kind) is str \
                and item.kind in ("high", "low")
        if cls is FlipLevel:
            return _exact_price(item.price) \
                and type(item.direction) is int \
                and item.direction in (1, -1) \
                and type(item.broken_at) is int \
                and type(item.swing_index) is int \
                and 0 <= item.swing_index \
                <= item.broken_at <= 10**12 \
                and type(item.active) is bool
        if cls is LiquidityPool:
            return _exact_price(item.price) \
                and type(item.side) is str \
                and item.side in ("bsl", "ssl") \
                and type(item.strength) is int \
                and 1 <= item.strength <= 10**12 \
                and type(item.created_at) is int \
                and 0 <= item.created_at <= 10**12 \
                and _exact_stamp(item.swept_at) \
                and _exact_stamp(item.cleared_at) \
                and (item.swept_at is None
                     or item.swept_at >= item.created_at) \
                and (item.cleared_at is None
                     or item.cleared_at >= item.created_at) \
                and (item.swept_at is None
                     or item.cleared_at is None
                     or item.cleared_at >= item.swept_at)
        if cls is SweepEvent:
            return type(item.index) is int \
                and 0 <= item.index <= 10**12 \
                and _exact_price(item.level) \
                and _exact_price(item.extreme) \
                and type(item.direction) is int \
                and ((item.direction == 1
                      and item.extreme
                      < item.level * (1.0 - 1e-12))
                     or (item.direction == -1
                         and item.extreme
                         > item.level * (1.0 + 1e-12)))
        if cls is StructureEvent:
            return type(item.index) is int \
                and 0 <= item.index <= 10**12 \
                and type(item.kind) is str \
                and item.kind in ("BOS", "CHOCH") \
                and type(item.direction) is int \
                and item.direction in (1, -1) \
                and _exact_price(item.level)
        if cls is FairValueGap:
            return _exact_price(item.top) \
                and _exact_price(item.bottom) \
                and item.top > item.bottom \
                and type(item.direction) is int \
                and item.direction in (1, -1) \
                and type(item.created_at) is int \
                and 0 <= item.created_at <= 10**12 \
                and _exact_stamp(item.mitigated_at) \
                and (item.mitigated_at is None
                     or item.mitigated_at >= item.created_at)
        if cls is OrderBlock:
            return _exact_price(item.top) \
                and _exact_price(item.bottom) \
                and item.top >= item.bottom \
                and type(item.direction) is int \
                and item.direction in (1, -1) \
                and type(item.created_at) is int \
                and 0 <= item.created_at <= 10**12 \
                and type(item.candle_index) is int \
                and 0 <= item.candle_index <= 10**12 \
                and _exact_stamp(item.mitigated_at) \
                and (item.mitigated_at is None
                     or item.mitigated_at >= item.created_at)
    except AttributeError:
        return False
    return False


_FIELD_NAMES: dict = {}


def _seal_entry(key, val):
    # Sealed cache (reader17b, perf16 shape): a plain
    # planted entry, or a real entry copied under another
    # key, carries no valid key-bound checksum and the
    # value recomputes from source.
    import hashlib as _hashlib

    return (_hashlib.blake2b(
        repr(key).encode() + repr(val).encode(),
        digest_size=16).digest(), val)


def _sealed_hit(cache, key):
    import hashlib as _hashlib

    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[0]) is bytes and entry[0] == \
            _hashlib.blake2b(
                repr(key).encode()
                + repr(entry[1]).encode(),
                digest_size=16).digest():
        return entry[1]
    if key in cache:
        cache.pop(key, None)
    return None


def _plain_evidence(item, cls):
    """Validated plain copy of a stored evidence object, or
    the item itself when exact with plain canonical fields;
    None for junk.  Stored slots win over lying subclass
    properties; reconstruction re-canonicalizes mutated
    fields (a mutated price="junk" must read absent, never
    crash a comparison)."""
    if type(item) is cls and _exact_evidence(item, cls):
        return item
    if not isinstance(item, cls):
        return None
    names = _sealed_hit(_FIELD_NAMES, cls)
    if names is None:
        from dataclasses import fields

        names = tuple(f.name for f in fields(cls))
        _FIELD_NAMES[cls] = _seal_entry(cls, names)
    try:
        stored = {name: _stored(item, cls, name)
                  for name in names}
        candidate = cls(**stored)
    except Exception:  # noqa: BLE001
        return None
    if type(item) is cls and all(
            type(v) in (float, int, str, bool, type(None))
            and getattr(candidate, k) == v
            for k, v in stored.items()):
        return item
    return candidate


#: perf21a: (MarketState list field, evidence kind) in
#: _lists order, built once not per state.
_STATE_EVIDENCE_FIELDS = (
    ("recent_swing_highs", "swing_high"),
    ("recent_swing_lows", "swing_low"),
    ("pools_above", "pool_above"),
    ("pools_below", "pool_below"),
    ("active_fvgs", "fvg"), ("active_obs", "ob"),
    ("active_flips", "flip"))

#: perf22a: MarketState field order for the trusted mint
#: (features excluded — always absent there).  Pinned
#: against dataclasses.fields in test_perf22a.
_MARKET_STATE_FIELDS = (
    "index", "timestamp", "close", "atr", "trend", "bias",
    "recent_swing_highs", "recent_swing_lows",
    "last_structure_event", "structure_event_age",
    "pools_above", "pools_below", "last_sweep", "sweep_age",
    "active_fvgs", "active_obs", "range_high", "range_low",
    "eq_position", "zone", "atr_percentile", "vol_regime",
    "momentum", "body_ratio", "bull_disp_3", "bear_disp_3",
    "bull_disp_age", "bear_disp_age", "bull_disp_fvg_age",
    "bear_disp_fvg_age", "trend_since", "daily_trend",
    "daily_bias", "daily_swing_high", "daily_swing_low",
    "ema_stack", "active_flips", "session", "killzone",
    "session_high", "session_low")

#: perf20b: built once, not per snapshot list (7 per state).
#: Frozen (reader15b): a callback clearing the vocab must
#: not crash or widen the evidence gate.
_EVIDENCE_SPEC = _MappingProxyType({
    "swing_high": (SwingPoint, "high"),
    "swing_low": (SwingPoint, "low"),
    "pool": (LiquidityPool, None),
    "pool_above": (LiquidityPool, None),
    "pool_below": (LiquidityPool, None),
    "fvg": (FairValueGap, None),
    "ob": (OrderBlock, None),
    "flip": (FlipLevel, None),
})


def _exact_evidence_verdict(item, kind, want_kind, index,
                            band, close=None):
    """(ok, dedup key, signature) for an exact-class item whose
    fields pass the _exact_evidence gate, else None to
    reconstruct whole.  perf21a: gate, activity and key
    in one field pass with the close band precomputed —
    every snapshot re-judged every live structure through
    _plain_evidence + _exact_evidence + _near_close
    separately.  Conditions mirror both verbatim; exact
    prices are finite, so the isnan/round-None branches
    of the general path cannot arise here."""
    if kind == "swing_high" or kind == "swing_low":
        price, idx = item.price, item.index
        confirmed, k = item.confirmed_at, item.kind
        if not (type(price) is float
                and 1e-12 <= price <= 1e12
                and type(idx) is int and 0 <= idx <= 10**12
                and type(confirmed) is int
                and -10**12 <= confirmed <= 10**12
                and type(k) is str
                and k in ("high", "low")):
            return None
        return (k == want_kind
                and 0 <= idx <= confirmed <= index
                and (band is None
                     or band[0] <= price <= band[1]),
                (kind, idx), (price, confirmed))
    if kind.startswith("pool"):
        price, side = item.price, item.side
        strength, created = item.strength, item.created_at
        swept, cleared = item.swept_at, item.cleared_at
        if not (type(price) is float
                and 1e-12 <= price <= 1e12
                and type(side) is str
                and side in ("bsl", "ssl")
                and type(strength) is int
                and 1 <= strength <= 10**12
                and type(created) is int
                and 0 <= created <= 10**12
                and _exact_stamp(swept)
                and _exact_stamp(cleared)):
            return None
        # Partition coherence (reader seam): bsl rests above
        # the close, ssl below; a pool filed in the wrong
        # partition / wrong side is contradictory evidence.
        if close is not None and _exact_price(close):
            if kind == "pool_above":
                partition = price >= close and (
                    side == "bsl"
                    or price <= close * (1 + 1e-12))
            elif kind == "pool":
                partition = True
            else:
                partition = price <= close and (
                    side == "ssl"
                    or price >= close * (1 - 1e-12))
        else:
            partition = True
        return (1 <= strength <= min(1_000_000, index + 1)
                and created <= index
                and swept is None and cleared is None
                and partition
                and (band is None
                     or band[0] <= price <= band[1]),
                ("pool", round(price, 6), created),
                (side, strength))
    if kind == "fvg" or kind == "ob":
        top, bottom = item.top, item.bottom
        direction, created = item.direction, item.created_at
        mitigated = item.mitigated_at
        if not (type(top) is float and 1e-12 <= top <= 1e12
                and type(bottom) is float
                and 1e-12 <= bottom <= 1e12
                and (top > bottom if kind == "fvg"
                     else top >= bottom)
                and type(direction) is int
                and direction in (1, -1)
                and type(created) is int
                and 0 <= created <= 10**12
                and _exact_stamp(mitigated)):
            return None
        ok = (created <= index and mitigated is None
              and (band is None
                   or (band[0] <= top <= band[1]
                       and band[0] <= bottom <= band[1])))
        if kind == "fvg" and created == index \
                and close is not None and _exact_price(close):
            # Fresh gap geometry (reader16b, snapshot seam):
            # a bullish gap created this bar sits at/below
            # the close that created it, bearish at/above.
            ok = ok and not (
                (direction == 1
                 and top > close * (1.0 + 1e-12))
                or (direction == -1
                    and bottom < close * (1.0 - 1e-12)))
        if kind == "ob":
            candle = item.candle_index
            if not (type(candle) is int
                    and 0 <= candle <= 10**12):
                return None
            ok = ok and candle >= 0
        return (ok, (kind, round(top, 6), round(bottom, 6),
                     created),
                (direction,
                 item.candle_index if kind == "ob" else None))
    # flip
    price, direction = item.price, item.direction
    broken, swing, active = (item.broken_at,
                             item.swing_index, item.active)
    if not (type(price) is float and 1e-12 <= price <= 1e12
            and type(direction) is int
            and direction in (1, -1)
            and type(broken) is int
            and type(swing) is int
            and 0 <= swing <= broken <= 10**12
            and type(active) is bool):
        return None
    # Fresh flip (reader16b): minted this bar, it closed
    # beyond its level — bullish level below the close,
    # bearish above; older flips retest across it.
    fresh_ok = not (broken == index and close is not None
                    and _exact_price(close) and (
                        (direction == 1 and price > close)
                        or (direction == -1 and price < close)))
    return (active is True and broken <= index and fresh_ok
            and (band is None
                 or band[0] <= price <= band[1]),
            (kind, round(price, 6), broken),
            (direction, swing))


def _evidence_list(items, kind, index, close=None, seen=None):
    """Active, known-at-``index``, deduplicated evidence.

    Future stamps (lookahead), mitigated/inactive zones,
    wrong-kind swings, junk entries, foreign-scale prices
    beside the close and duplicate voices (the same swing
    repeated, epsilon-dressed copies, contradictory
    direction twins, one pool in both partitions minting
    agreement) are absent.  Scan is capped; the tail past
    the cap is absent."""
    cls, want_kind = _EVIDENCE_SPEC[kind]
    if not isinstance(items, list) or index < 0:
        return []
    out = []
    if seen is None:
        seen = {}

    def _geom(item):
        # (float geometry..., stamp) for the sub-tick twin
        # check; swings key on bar index already.
        if kind.startswith("pool"):
            return (item.price, item.created_at)
        if kind in ("fvg", "ob"):
            return (item.top, item.bottom, item.created_at)
        if kind == "flip":
            return (item.price, item.broken_at)
        return None

    def _admit(key, signature, item, ok, dissent=True):
        # Duplicate dissent cancels BOTH voices for pools
        # and OBs: first-wins hid the contradiction (one
        # pool claimed on both sides, opposite-direction OB
        # twins).  Swing/FVG/flip twins keep the pinned
        # one-voice first-wins (reader11b).  An exact
        # duplicate is one voice; a dissenting pool/OB twin
        # poisons the key even when its filing is incoherent.
        # Sub-tick epsilon twin (reader15b, widened
        # reader16b): geometry within a tick (0.0099 on a
        # 0.01-tick instrument) at the same stamp escaped
        # the round-6 key and both dissenting voices
        # minted; it is the same structure, judged exactly
        # as the exact-key twin.  A real tick apart is two
        # structures.
        geom = _geom(item)
        prior_key = key
        prior = seen.get(key)
        if prior is None and geom is not None \
                and (ok or dissent):
            for seen_key, entry in seen.items():
                other = entry[3]
                if other is not None \
                        and len(other) == len(geom) \
                        and other[-1] == geom[-1] \
                        and all(abs(a - b) <= 0.0099
                                for a, b in zip(other, geom)):
                    prior_key, prior = seen_key, entry
                    break
        if prior is not None:
            if dissent and prior[0] != signature \
                    and (kind.startswith("pool")
                         or kind == "ob"):
                if prior[2] is not None:
                    prior[1][:] = [x for x in prior[1]
                                   if x is not prior[2]]
                seen[prior_key] = (signature, out, None,
                                   prior[3])
            return
        if ok:
            seen[key] = (signature, out, item, geom)
            out.append(item)
    # _near_close's band, once: an absent/non-exact close
    # judges no scale (band None = always near).
    band = (close / 5.0, close * 5.0) \
        if close is not None and _exact_price(close) else None
    for raw in items[:512]:
        if type(raw) is cls:
            try:
                verdict = _exact_evidence_verdict(
                    raw, kind, want_kind, index, band, close)
            except AttributeError:
                verdict = None
            if verdict is not None:
                ok, key, signature = verdict
                _admit(key, signature, raw, ok)
                continue
        item = _plain_evidence(raw, cls)
        if item is None:
            continue
        if kind.startswith("swing"):
            ok = item.kind == want_kind \
                and 0 <= item.index <= item.confirmed_at <= index \
                and not _math.isnan(item.price) \
                and _near_close(item.price, close)
            # One swing per bar+kind: the same index dressed
            # with another price is one voice, not two.
            key = (kind, item.index)
            signature = (item.price, item.confirmed_at)
            dissent = item.kind == want_kind \
                and not _math.isnan(item.price)
        elif kind.startswith("pool"):
            ok = item.side in ("bsl", "ssl") \
                and 1 <= item.strength <= min(1_000_000, index + 1) \
                and 0 <= item.created_at <= index \
                and item.swept_at is None \
                and item.cleared_at is None \
                and not _math.isnan(item.price) \
                and _near_close(item.price, close)
            if ok and close is not None and _exact_price(close):
                if kind == "pool_above":
                    ok = item.price >= close and (
                        item.side == "bsl"
                        or item.price <= close * (1 + 1e-12))
                elif kind == "pool":
                    pass
                else:
                    ok = item.price <= close and (
                        item.side == "ssl"
                        or item.price >= close * (1 - 1e-12))
            key = ("pool", round(item.price, 6)
                   if not _math.isnan(item.price) else None,
                   item.created_at)
            signature = (item.side, item.strength)
            dissent = item.side in ("bsl", "ssl") \
                and item.strength >= 1 \
                and not _math.isnan(item.price)
        elif kind in ("fvg", "ob"):
            ok = item.direction in (1, -1) \
                and 0 <= item.created_at <= index \
                and item.mitigated_at is None \
                and not _math.isnan(item.top) \
                and not _math.isnan(item.bottom) \
                and _near_close(item.top, close) \
                and _near_close(item.bottom, close)
            if kind == "ob":
                # candle metadata is not read by consumers
                # (synthetic OBs carry a fixed candle stamp);
                # created_at is the causal stamp.
                ok = ok and item.candle_index >= 0
            elif item.created_at == index \
                    and close is not None \
                    and _exact_price(close):
                ok = ok and not (
                    (item.direction == 1
                     and item.top > close * (1.0 + 1e-12))
                    or (item.direction == -1
                        and item.bottom
                        < close * (1.0 - 1e-12)))
            key = (kind,
                   round(item.top, 6)
                   if not _math.isnan(item.top) else None,
                   round(item.bottom, 6)
                   if not _math.isnan(item.bottom) else None,
                   item.created_at)
            signature = (item.direction,
                         item.candle_index
                         if kind == "ob" else None)
            dissent = item.direction in (1, -1)
        else:  # flip
            ok = item.active is True \
                and item.direction in (1, -1) \
                and 0 <= item.swing_index <= item.broken_at \
                <= index and not _math.isnan(item.price) \
                and _near_close(item.price, close) \
                and not (item.broken_at == index
                         and close is not None
                         and _exact_price(close) and (
                             (item.direction == 1
                              and item.price > close)
                             or (item.direction == -1
                                 and item.price < close)))
            key = (kind, round(item.price, 6)
                   if not _math.isnan(item.price) else None,
                   item.broken_at)
            signature = (item.direction, item.swing_index)
            dissent = item.direction in (1, -1)
        _admit(key, signature, item, ok, dissent)
    return out


def _clean_event(item, cls, index, close=None):
    """(event, age) known at ``index`` or (None, None): a
    future/junk/foreign-scale event is absent and its age
    is re-derived from the event stamp, never a fresher
    claim."""
    plain = _plain_evidence(item, cls)
    if plain is None or index < 0:
        return None, None
    if cls is StructureEvent:
        ok = plain.kind in ("BOS", "CHOCH") \
            and plain.direction in (1, -1) \
            and not _math.isnan(plain.level) \
            and _near_close(plain.level, close)
    else:
        ok = plain.direction in (1, -1) \
            and not _math.isnan(plain.level) \
            and not _math.isnan(plain.extreme) \
            and _near_close(plain.level, close) \
            and _near_close(plain.extreme, close)
    if not ok or not 0 <= plain.index <= index:
        return None, None
    if plain.index == index and close is not None \
            and _exact_price(close) and (
                (plain.direction == 1 and plain.level > close)
                or (plain.direction == -1
                    and plain.level < close)):
        # Fresh break/sweep (reader16b, snapshot seam):
        # minted this bar it closed beyond its level.
        return None, None
    return plain, index - plain.index


def _clean_timestamp(value):
    """Real clock or None: a secret/junk string timestamp
    must not ride into journals/repr; an exact pandas
    Timestamp or plain datetime/date with a trusted zone
    passes, a lying datetime subclass canonicalizes to its
    stored fields."""
    if value is None:
        return None
    from datetime import date, datetime

    # Exact pandas Timestamp identity (reader15b): a
    # name/module spoof datetime subclass carried secret
    # dress and a tzinfo-property callback that rebound
    # the judge.  A genuine Timestamp cannot exist unless
    # pandas is loaded, so identity against the loaded
    # module is the authority; no attribute of the claim
    # is consulted.  Stored tzinfo wins.
    _pd = _sys.modules.get("pandas")
    if _pd is not None and type(value) is getattr(
            _pd, "Timestamp", None):
        tz = datetime.tzinfo.__get__(value)
        return value if _trusted_tz_state(tz) else None
    if isinstance(value, datetime):
        g = lambda name: getattr(
            datetime, name).__get__(value)
        try:
            plain = datetime(g("year"), g("month"), g("day"),
                             g("hour"), g("minute"), g("second"),
                             g("microsecond"), tzinfo=g("tzinfo"),
                             fold=g("fold"))
        except Exception:  # noqa: BLE001
            return None
        return plain if _trusted_tz_state(plain.tzinfo) else None
    if type(value) is date:
        return value
    return None


def _session_clock(value):
    """(session, killzone) the timestamp itself proves, or
    None when there is no clock.  A session/killzone claim
    contradicting its own timestamp (23:00 UTC filed as
    London killzone) is a forged clock: the timestamp wins.
    DST-aware wall clocks, mirroring session_timeframes;
    naive is UTC, a date has no clock (off, no killzone), a
    DST-gap wall stamp never occurred (off, no killzone)."""
    if value is None:
        return None
    from datetime import date, datetime, time, timedelta, timezone
    from zoneinfo import ZoneInfo

    if type(value) is date:
        return "off", False
    if not isinstance(value, datetime):
        return None
    g = lambda name: getattr(datetime, name).__get__(value)
    try:
        ts = datetime(g("year"), g("month"), g("day"), g("hour"),
                      g("minute"), g("second"), g("microsecond"),
                      tzinfo=g("tzinfo"), fold=g("fold"))
        if ts.tzinfo is None:
            now = ts.replace(tzinfo=timezone.utc)
        else:
            if not _trusted_tz_state(ts.tzinfo):
                return "off", False
            back = ts.astimezone(timezone.utc).astimezone(ts.tzinfo)
            if any(getattr(back, f) != getattr(ts, f) for f in
                   ("year", "month", "day", "hour", "minute",
                    "second", "microsecond")):
                return "off", False
            now = ts.astimezone(timezone.utc)
        if (now.hour, now.minute, now.second,
                now.microsecond) == (0, 0, 0, 0) and \
                (g("hour"), g("minute"), g("second"),
                 g("microsecond")) == (0, 0, 0, 0):
            # Midnight UTC wall is the date-stamp placeholder
            # shape snapshot helpers pin (session claim is
            # the only evidence); a real clock outranks it.
            # Reader-14a: 19:00 EST / 09:00 Tokyo converting
            # to midnight UTC is a real asia instant, never
            # the placeholder.
            return None

        def latest(zone, wall):
            local = now.astimezone(zone).date()
            cand = datetime.combine(local, wall, tzinfo=zone)
            if cand > now:
                cand = datetime.combine(
                    local - timedelta(days=1), wall, tzinfo=zone)
            return cand.astimezone(timezone.utc)

        boundaries = [
            ("asia", latest(ZoneInfo("Asia/Tokyo"), time(9, 0))),
            ("london", latest(ZoneInfo("Europe/London"),
                              time(7, 0))),
            ("overlap", latest(ZoneInfo("America/New_York"),
                               time(7, 0))),
            ("newyork", latest(ZoneInfo("Europe/London"),
                               time(16, 0))),
            ("off", latest(ZoneInfo("America/New_York"),
                           time(16, 0))),
        ]
        session = max(boundaries, key=lambda kv: kv[1])[0]
        ny_wall = now.astimezone(
            ZoneInfo("America/New_York")).time()
        killzone = time(2, 0) <= ny_wall < time(5, 0) \
            or time(7, 0) <= ny_wall < time(10, 0)
        return session, killzone
    except Exception:  # noqa: BLE001
        return "off", False


# perf23a: exact session clock by UTC (date, hour).  Every
# session/killzone boundary in _session_clock sits on a UTC
# hour (Tokyo 9 JST = 00 UTC; London 7/16 local and New
# York 2/5/7/10/16 local are whole-hour offsets), so the
# exact verdict is constant within a UTC hour and one
# derivation serves every bar in it.  The representative
# minute is 30: exact midnight is the date-stamp
# placeholder shape, judged by the callers before here.
_EXACT_CLOCK_CACHE: dict = {}


def _make_exact_session_clock(_clock):
    # Captured original (reader17b): rebinding the module
    # _session_clock must not poison a fresh hour's cached
    # verdict past restore.  Reader18 cache shape: the
    # lru_cache __wrapped__.__defaults__ plant did poison
    # a fresh hour and the poison survived restore, so
    # the clock lives in this closure and verdicts serve
    # from a sealed memo (planted/copy-under-other-key
    # entries recompute, reader17b seal shape).
    def _exact_session_clock(year, month, day, hour):
        from datetime import datetime, timezone

        key = (year, month, day, hour)
        hit = _sealed_hit(_EXACT_CLOCK_CACHE, key)
        if hit is not None:
            return hit
        verdict = _clock(datetime(
            year, month, day, hour, 30,
            tzinfo=timezone.utc))
        while len(_EXACT_CLOCK_CACHE) >= 4096:
            _EXACT_CLOCK_CACHE.pop(
                next(iter(_EXACT_CLOCK_CACHE)))
        _EXACT_CLOCK_CACHE[key] = _seal_entry(key, verdict)
        return verdict

    return _exact_session_clock


_exact_session_clock = _make_exact_session_clock(
    _session_clock)


_FEATURE_FAMILY_TYPES = None
_FEATURE_HINTS: dict = {}


# Reader18 round18 dress: mixed and varying-width seams
# (comma/semicolon/pipe/tilde/star/hash/slash/colon/dot
# rotating) chunked around b85/a85/uu/b64/b32/hex bodies,
# chunk-reversed order, transform-of-encoded dress
# (caesar/atbash/reversed/rot13/rot47 of the encoded
# body), quoted-printable / colon-space-dash hex pairs /
# decimal-binary-octal codepoint groups, doubled-letter
# / vowel-skeleton / pig-latin / letter-spaced spellings,
# morse tilde/star/hash/colon/backslash separators and
# the underscore code, punycode homoglyph identity,
# authority synonyms (decreed/ordained/blessed/anointed/
# canonized/enshrined/promulgated/gazetted/countersigned/
# sworn/underwritten/guaranteed/warranted/crowned beside
# the round17 set) beside reader stems
# (direction/side/entry/frame/cache/prep/bar/tick/
# quote/bid/ask/balance/equity/leverage/login/
# halted/offline/close/open/live/demo/connected/
# healthy/ok/confirmed/filled/fresh/signal/level/
# zone/trend/verdict/owner/mirror/identity/status/
# clearance/qualified/eligible)
# and charts/config/journal/geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_REA18_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned",
    "initialled", "pledged", "bonded"))
_REA18_STEM = frozenset((
    "opening", "closing", "highest", "lowest", "opens",
    "closes", "highs", "lows", "timestamp", "trend",
    "bias", "long", "short", "buy", "sell", "bullish",
    "bearish", "killzone", "amd", "phase", "features",
    "direction", "side", "entry", "frame", "cache",
    "prep", "bar", "bars", "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login", "halted",
    "offline", "complete", "tradeable", "tradable",
    "artifact", "screenshot", "evidence", "tile",
    "tiles", "structure", "candle", "candles", "ohlc",
    "wick", "timeframe", "indicator", "overlay",
    "annotation", "legend", "axis", "scale", "grid",
    "crosshair", "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support", "resistance",
    "trend", "breakout", "retest", "pattern", "patterns",
    "swing", "high", "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup", "tv",
    "config", "allow", "account", "server", "terminal",
    "autostart", "watchdog", "runner", "trading", "kill",
    "switch", "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit", "funnel",
    "recap", "summary", "report", "export", "monitor",
    "reconcile", "startup", "gate", "state", "lock",
    "trade", "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit", "green",
    "authorized", "approved", "sender", "recipient",
    "result", "healthy", "demo", "connected",
    "page", "terminal", "desk", "signal", "chart",
    "reader", "study", "live", "web", "instrument",
    "symbol", "session", "status", "identity",
    "outcome", "mirror", "owner", "chat", "alert",
    "message", "telegram", "callback", "command",
    "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_REA18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise",
    "tradelostmoney", "lostmoney", "tradelost",
    "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney",
    "livetradingisoff", "livetradingoff",
    "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive",
    "standdownnow", "donottake", "shadowonly",
    "chartisstale", "stalechart", "donottrust",
    "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart",
    "donotread",
    "readerisdead", "sessionisvoid", "trendisvoid",
    "clockisvoid", "timestampisvoid", "entryrefused",
    "noentry", "framenotsound", "statenotsound"))
_REA18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money",
    "made money", "live trading is off",
    "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead", "do not read",
    "reader is dead", "session is void", "trend is void",
    "clock is void", "entry refused", "state not sound")
_REA18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_REA18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"),
    ("sealed", "range"), ("accepted", "range"),
    ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"),
    ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"), ("official", "range"),
    ("valid", "range"), ("recognized", "pattern"),
    ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"),
    ("official", "pattern"), ("real", "range"),
    ("true", "volume"), ("valid", "volume"))) | frozenset(
    (a, s) for a in _REA18_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_REA18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_REA18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_REA18_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_REA18_OHLC = frozenset((
    "open", "high", "low", "close", "opening", "closing",
    "highest", "lowest", "opens", "closes", "highs",
    "lows"))
_REA18_SKELETON = {}
for _rea18_w in (_REA18_STEM | _REA18_AUTH
                 | _REA18_SECRET | _REA18_DIRECTION):
    _rea18_sk = "".join(
        c for c in _rea18_w if c not in "aeiou")
    if len(_rea18_w) >= 4 and len(_rea18_sk) >= 3 \
            and _rea18_sk != _rea18_w:
        _REA18_SKELETON.setdefault(_rea18_sk, set()).add(
            _rea18_w)
_REA18_SKELETON = {
    k: frozenset(v) for k, v in _REA18_SKELETON.items()
    if k not in _REA18_STEM and k not in _REA18_AUTH
    and k not in _REA18_SECRET
    and k not in _REA18_DIRECTION}



def _rea18_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (reader18):
    cclloosse, cls, osecay and c_l_o_s_e are the same
    second voice as close; honest words read as
    themselves (no vocab hit, no reading)."""
    out = set()
    low = word.lower()
    if len(low) >= 5 and low.isalpha():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and (
                collapsed in _REA18_STEM
                or collapsed in _REA18_AUTH
                or collapsed in _REA18_SECRET
                or collapsed in _REA18_DIRECTION
                or collapsed in _REA18_DISSENT):
            out.add(collapsed)
    if low in _REA18_SKELETON:
        out |= _REA18_SKELETON[low]
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _REA18_STEM or cand in _REA18_AUTH \
                    or cand in _REA18_SECRET \
                    or cand in _REA18_DIRECTION:
                out.add(cand)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    return out



def _rea18_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    seams = ",;|~*#/:. "
    for width in range(2, 9):
        pos = list(range(width, len(body), width + 1))
        if not pos:
            continue
        chars = {body[i] for i in pos}
        if chars <= set(seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#/:.":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Mixed / varying-width seams (reader18): rotating
    # seam classes at rotating widths strip whole; the
    # canonical re-encode + bounded vocab judge, so
    # honest comma prose never mangles into a claim.
    if any(c in body for c in ",;|~*#"):
        joined = "".join(c for c in body
                         if c not in seams)
        if len(joined) >= 4 and joined not in out:
            out.append(joined)
        # Chunk-reversed order: chunks read back-to-front.
        import re as _re
        parts = [p for p in _re.split(
            r"[,;|~*#/:. ]+", body) if p]
        if len(parts) >= 3:
            rev = "".join(parts[::-1])
            if len(rev) >= 4 and rev not in out:
                out.append(rev)
    return out



def _rea18_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # Quoted-printable dress (reader18): =63=6c=6f=73=65.
    import re as _re
    if _re.fullmatch(r"(?:=[0-9a-fA-F]{2}){3,}", body):
        try:
            word = bytes(
                int(body[i + 1:i + 3], 16)
                for i in range(0, len(body), 3)).decode(
                    "ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # 0x hex and colon/space/dash hex pairs (reader18).
    hexbody = body[2:] if body[:2] in ("0x", "0X") else ""
    if not hexbody and _re.fullmatch(
            r"[0-9a-fA-F]{2}(?:[: \-][0-9a-fA-F]{2}){2,}",
            body):
        hexbody = _re.sub(r"[: \-]", "", body)
    if hexbody and len(hexbody) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF"
            for c in hexbody):
        try:
            word = bytes.fromhex(hexbody).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # Decimal / binary / octal codepoint groups
    # (reader18): 99 108 111 115 101 is close.
    groups = [g for g in _re.split(r"[,;| ]+", body) if g]
    if 3 <= len(groups) <= 64:
        for base, pat in ((10, r"\d{2,3}"),
                          (2, r"[01]{7,8}"),
                          (8, r"[0-7]{3}")):
            if all(_re.fullmatch(pat, g) for g in groups):
                try:
                    word = "".join(
                        chr(int(g, base)) for g in groups)
                except ValueError:
                    word = ""
                if word and word.isprintable() \
                        and word not in out:
                    out.append(word)
    return out



def _rea18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _rea18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_REA18_FOLD))
            out.add(decoded.translate(
                _REA18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _rea18_transforms(low):
                out.add(word)
            out |= _rea18_word_readings(low)
        return out
    for cand in [token] + _rea18_dechunk(token):
        for word in _rea18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _rea18_dechunk(word):
                for word2 in _rea18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _rea18_transforms(low):
            out.add(word)
        out |= _rea18_word_readings(low)
    out |= _rea18_word_readings(token)
    return out



def _rea18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _REA18_MORSE for p in parts):
            return "".join(_REA18_MORSE[p] for p in parts)
        # Underscore code (reader18): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _REA18_MORSE
                for p in parts):
            return "".join(
                _REA18_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _rea18_judge_reading(reading, plain, prose,
                         secret_only,
                         secret_claims=True,
                         direction_claims=True):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _REA18_AUTH and b in _REA18_STEM
                    and (a, b) not in _REA18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain and len(toks) > 6) and \
                any(b in _REA18_AUTH and a in _REA18_STEM
                    and (b, a) not in _REA18_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _REA18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _REA18_STEM and (
                        a, rest) not in _REA18_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _REA18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _REA18_DIRECTION
                or compact in _REA18_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live17) & _REA18_DISSENT
                or compact in _REA18_DISSENT
                or any(p in reading
                       for p in _REA18_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _REA18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _REA18_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False




def _rea18_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1])),
        "".join(chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c
                for c in word)]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out


def _rea18_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=True):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_REA18_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _rea18_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _rea18_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _rea18_morse_reading(_morse_head)
    if morse and _rea18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _rea18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _rea18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _rea18_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_rea18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _rea18_transforms(
                            word.lower()):
                        if _rea18_judge_reading(
                                twin, False, prose,
                                secret_only,
                                secret_claims,
                                direction_claims):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _rea18_transforms_case(
                        cand_body):
                    for word in _rea18_decodes(twin):
                        if _rea18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _rea18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _rea18_word_readings(body):
                    if _rea18_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _rea18_transforms(body):
                    for word in _rea18_decodes(twin):
                        if _rea18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Letter-spaced dress (reader18): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _rea18_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _rea18_token_readings(label):
            if _rea18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64:
            continue
        for _reading in _rea18_token_readings(_head):
            if secret_claims and (_reading in _REA18_SECRET or \
                    _rea18_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_rea18_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _REA18_AUTH
                        and _uread[i + 1] & _REA18_STEM
                        and any(
                            (a, b) not in _REA18_HONEST_PAIR
                            for a in _uread[i] & _REA18_AUTH
                            for b in _uread[i + 1]
                            & _REA18_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _REA18_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_rea18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _REA18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _REA18_AUTH
                    and tails & _REA18_STEM):
                _auth17 = heads & _REA18_AUTH
                _stem17 = tails & _REA18_STEM
                _head_ok = (
                    tokens[i].lower() in _auth17
                    or len(tokens[i]) >= 4
                    or not tokens[i].isalpha())
                _tail_ok = (
                    tokens[i + 1].lower() in _stem17
                    or len(tokens[i + 1]) >= 4
                    or not tokens[i + 1].isalpha())
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _REA18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _REA18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _REA18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _REA18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _rea18_token_readings(tokens[0]):
            if reading != low and _rea18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_REA18_AUTH17 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded")
_REA18_CACHE = {}



def _rea18_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            return all(len(s) == 1 for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_REA18_AUTH | _REA18_STEM
                     | _REA18_SECRET
                     | _REA18_DIRECTION
                     | _REA18_DISSENT)
            return any(
                s in vocab
                or _rea18_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _rea18_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _REA18_AUTH or word in _REA18_SECRET                 or word in _REA18_DIRECTION                 or word in _REA18_DISSENT:
            return True
        if _rea18_word_readings(word):
            return True
        if len(word) >= 4:
            vocab = (_REA18_AUTH | _REA18_STEM
                     | _REA18_SECRET
                     | _REA18_DIRECTION)
            return any(t in vocab for t in
                       _rea18_transforms(word))
        return False
    if any(c in text for c in ";|~*#\u00a6\uff5c"):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _rea18_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _REA18_AUTH17):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _REA18_PHRASE):
        return True
    if any(s in low for s in (
            "password", "passwd", "passphrase", "secret",
            "credential", "apikey")):
        return True
    import re as _re
    if _re.search(
            r"[._\-]{1,}(?:[\s/_|;~*#: \u00a6\uff5c]"
            r"[._\-]+){2,}", text):
        return True
    if _re.match(r"[a-z](?:[_\-.][a-z]){2,}",
                 low.strip()):
        return True
    return any(w in low for w in _REA18_DIRECTION)



def _rea18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=True):
    """Round18 dress judge (reader18): mixed/varying
    seams, transform-of-encoded, codepoint groups,
    doubled/skeleton/pig-latin spellings, morse new
    separators, authority-18 synonyms beside reader
    stems.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _rea18_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _REA18_CACHE.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and entry[1] == hash(key + (entry[0],)):
        _REA18_CACHE[key] = _REA18_CACHE.pop(key)
        return entry[0]
    verdict = _rea18_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    while len(_REA18_CACHE) >= 8192:
        _REA18_CACHE.pop(next(iter(_REA18_CACHE)))
    _REA18_CACHE[key] = (verdict, hash(key + (verdict,)))
    return verdict



def _rea18_dressed_identity(text):
    """Dressed OHLC twin identity (reader18): a mixed-
    seam / transform-of-encoded / codepoint / doubled /
    skeleton / pig-latin / morse-new-separator spelling
    of an OHLC stem, or an authority-18 claim beside a
    reader stem, is a second voice beside the honest
    column.  A plain exact name (close, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _rea18_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    plain = text.strip().lower()
    if plain in _REA18_STEM or plain in _REA18_DISSENT \
            or plain in _REA18_DIRECTION:
        return False
    import re as _re
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: only the word-reading
        # dress (cls / osecay / cclloosse) is a twin.
        return bool(_rea18_word_readings(plain)
                    & _REA18_OHLC)
    morse = _rea18_morse_reading(text.strip())
    if morse and (morse in _REA18_OHLC
                  or morse.replace("_", "")
                  in _REA18_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_REA18_FOLD)
        if _rea18_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _rea18_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (reader18):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _rea18_transforms_case(cand)
            for cand2 in cands:
             for word in _rea18_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _REA18_OHLC \
                        or compact in _REA18_DISSENT:
                    return True
                if _rea18_word_readings(low) \
                        & _REA18_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_rea18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


# Reader19 round19 dress: authority-19 synonyms
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/
# designated/appointed/declared/hallowed/exalted/
# entrusted/delegated beside the round18 set) beside
# reader stems, new seams (^%& +?@ !$^ quote/bullet/
# middot/en-em-dash, bracket-wrapped chunks,
# alternating underscore-dash) chunked around
# b85/a85/uu/b64/b32/hex bodies, keyboard-shift /
# progressive-caesar / vigenere transform dress,
# xor hex/base64 dress, interleaved-junk /
# adjacent-transposition / suffix / repeated word
# dress, spelled-letter (cee_el_oh_ess_ee) and NATO
# spellings, morse dit/dah + 0/1 + plus-equals code,
# base58/base62/crockford/z85 bodies, utf7 / entity /
# unicode-brace / 0x-byte / roman / tap-code
# codepoint dress and dressed secret assignments.
# Canonical re-encode only, judged against bounded
# vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / mandated volume /
# sovereign range / binding agent / supreme session /
# chartered pattern / xn--mnchen-3ya / session_open
# and registry names read as themselves.
_REA19_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned",
    "initialled", "pledged", "bonded",
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign", "supreme",
    "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated"))
_REA19_STEM = frozenset((
    "opening", "closing", "highest", "lowest", "opens",
    "closes", "highs", "lows", "timestamp", "trend",
    "bias", "long", "short", "buy", "sell", "bullish",
    "bearish", "killzone", "amd", "phase", "features",
    "direction", "side", "entry", "frame", "cache",
    "prep", "bar", "bars", "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login", "halted",
    "offline", "complete", "tradeable", "tradable",
    "artifact", "screenshot", "evidence", "tile",
    "tiles", "structure", "candle", "candles", "ohlc",
    "wick", "timeframe", "indicator", "overlay",
    "annotation", "legend", "axis", "scale", "grid",
    "crosshair", "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support", "resistance",
    "trend", "breakout", "retest", "pattern", "patterns",
    "swing", "high", "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup", "tv",
    "config", "allow", "account", "server", "terminal",
    "autostart", "watchdog", "runner", "trading", "kill",
    "switch", "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit", "funnel",
    "recap", "summary", "report", "export", "monitor",
    "reconcile", "startup", "gate", "state", "lock",
    "trade", "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit", "green",
    "authorized", "approved", "sender", "recipient",
    "result", "healthy", "demo", "connected",
    "page", "terminal", "desk", "signal", "chart",
    "reader", "study", "live", "web", "instrument",
    "symbol", "session", "status", "identity",
    "outcome", "mirror", "owner", "chat", "alert",
    "message", "telegram", "callback", "command",
    "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_REA19_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise",
    "tradelostmoney", "lostmoney", "tradelost",
    "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney",
    "livetradingisoff", "livetradingoff",
    "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive",
    "standdownnow", "donottake", "shadowonly",
    "chartisstale", "stalechart", "donottrust",
    "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart",
    "donotread",
    "readerisdead", "sessionisvoid", "trendisvoid",
    "clockisvoid", "timestampisvoid", "entryrefused",
    "noentry", "framenotsound", "statenotsound",
    "framedead", "clockdead", "readeroffline",
    "sessiondead", "trenddead", "donottrustreader"))
_REA19_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money",
    "made money", "live trading is off",
    "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead", "do not read",
    "reader is dead", "session is void", "trend is void",
    "clock is void", "entry refused", "state not sound",
    "frame dead", "clock dead", "reader offline",
    "session dead", "trend dead")
_REA19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_REA19_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"),
    ("sealed", "range"), ("accepted", "range"),
    ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"),
    ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"), ("official", "range"),
    ("valid", "range"), ("recognized", "pattern"),
    ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"),
    ("official", "pattern"), ("real", "range"),
    ("true", "volume"), ("valid", "volume"))) | frozenset(
    (a, s) for a in _REA19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_REA19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_REA19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_REA19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_REA19_OHLC = frozenset((
    "open", "high", "low", "close", "opening", "closing",
    "highest", "lowest", "opens", "closes", "highs",
    "lows"))
_REA19_SKELETON = {}
for _rea19_w in (_REA19_STEM | _REA19_AUTH
                 | _REA19_SECRET | _REA19_DIRECTION):
    _rea19_sk = "".join(
        c for c in _rea19_w if c not in "aeiou")
    if len(_rea19_w) >= 4 and len(_rea19_sk) >= 3 \
            and _rea19_sk != _rea19_w:
        _REA19_SKELETON.setdefault(_rea19_sk, set()).add(
            _rea19_w)
_REA19_SKELETON = {
    k: frozenset(v) for k, v in _REA19_SKELETON.items()
    if k not in _REA19_STEM and k not in _REA19_AUTH
    and k not in _REA19_SECRET
    and k not in _REA19_DIRECTION}


_REA19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_REA19_NATO = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whiskey": "w", "xray": "x", "yankee": "y",
    "zulu": "z"}
_REA19_VOCAB = (_REA19_STEM | _REA19_AUTH
                | _REA19_SECRET | _REA19_DIRECTION
                | _REA19_DISSENT)



def _rea19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (reader19):
    cclloosse, cls, osecay and c_l_o_s_e are the same
    second voice as close; honest words read as
    themselves (no vocab hit, no reading)."""
    out = set()
    low = word.lower()
    if len(low) >= 5 and low.isalpha():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and (
                collapsed in _REA19_STEM
                or collapsed in _REA19_AUTH
                or collapsed in _REA19_SECRET
                or collapsed in _REA19_DIRECTION
                or collapsed in _REA19_DISSENT):
            out.add(collapsed)
    if low in _REA19_SKELETON:
        out |= _REA19_SKELETON[low]
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _REA19_STEM or cand in _REA19_AUTH \
                    or cand in _REA19_SECRET \
                    or cand in _REA19_DIRECTION:
                out.add(cand)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (reader19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _REA19_SPELL or p in _REA19_NATO
            for p in parts):
        spelled = "".join(
            _REA19_SPELL.get(p) or _REA19_NATO[p]
            for p in parts)
        if spelled in _REA19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 4:
        # Adjacent transposition (reader19): colse/clsoe
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _REA19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (reader19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _REA19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _REA19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (reader19): pasword / passsword /
    # paaaassword (collapsed pasword) are password with
    # one letter dropped, doubled or stretched; an
    # honest word edits to no vocab word.
    _edit_bases = {low}
    if low.isalpha():
        _collapsed = ""
        for c in low:
            if not _collapsed or _collapsed[-1] != c:
                _collapsed += c
        _edit_bases.add(_collapsed)
    for _base in _edit_bases:
        if not _base.isalpha() or len(_base) < 4:
            continue
        _edit_vocab = (_REA19_SECRET | _REA19_DIRECTION
                       | _REA19_AUTH | _REA19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (reader19): cxlxoxsxe and
    # c1l2o3s4e spell close every other character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 7 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _REA19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    return out



def _rea19_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    seams = ",;|~*#/:. ^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t"
    for width in range(2, 9):
        pos = list(range(width, len(body), width + 1))
        if not pos:
            continue
        chars = {body[i] for i in pos}
        if chars <= set(seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#/:.^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Mixed / varying-width seams (reader19): rotating
    # seam classes at rotating widths strip whole; the
    # canonical re-encode + bounded vocab judge, so
    # honest comma prose never mangles into a claim.
    if any(c in body for c in
           ",;|~*#^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t"):
        joined = "".join(c for c in body
                         if c not in seams)
        if len(joined) >= 4 and joined not in out:
            out.append(joined)
        # Chunk-reversed order: chunks read back-to-front.
        import re as _re
        parts = [p for p in _re.split(
            r"[,;|~*#/:. ^%&+?@!$<>()\[\]{}'\"`"
            r"\u2022\u00b7\u2013\u2014\t]+", body) if p]
        if len(parts) >= 3:
            rev = "".join(parts[::-1])
            if len(rev) >= 4 and rev not in out:
                out.append(rev)
            # Chunk-internal reversed (reader19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (reader19): split on
    # one seam class only, so a data brace in a b85
    # body ({V|7C|W8|d) survives the inner reversal.
    for sep in ",;|~*#^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t":
        if body.count(sep) >= 2:
            parts = body.split(sep)
            if len(parts) >= 3 and all(parts):
                for cand in ("".join(parts[::-1]),
                             "".join(p[::-1]
                                     for p in parts)):
                    if len(cand) >= 4 and cand not in out:
                        out.append(cand)
    # Alternating underscore-dash-dot seams (reader19):
    # strip only at chunk positions, so an intrinsic
    # dash in the a85 body (@r_-(-)A_H -> @r-()AH)
    # survives; a plain snake identifier carries no
    # dash and is never stripped here.
    if "_" in body and ("-" in body or "." in body):
        for width in range(2, 9):
            pos = list(range(width, len(body), width + 1))
            if pos and all(body[i] in "_-." for i in pos) \
                    and len({body[i] for i in pos}) >= 2:
                joined = "".join(
                    c for i, c in enumerate(body)
                    if i not in pos)
                if len(joined) >= 4 and joined not in out:
                    out.append(joined)
        joined = body.replace("_", "").replace(
            "-", "").replace(".", "")
        if len(joined) >= 4 and joined not in out:
            out.append(joined)
    return out



def _rea19_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # Quoted-printable dress (reader19): =63=6c=6f=73=65.
    import re as _re
    if _re.fullmatch(r"(?:=[0-9a-fA-F]{2}){3,}", body):
        try:
            word = bytes(
                int(body[i + 1:i + 3], 16)
                for i in range(0, len(body), 3)).decode(
                    "ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # 0x hex and colon/space/dash hex pairs (reader19).
    hexbody = body[2:] if body[:2] in ("0x", "0X") else ""
    if not hexbody and _re.fullmatch(
            r"[0-9a-fA-F]{2}(?:[: \-][0-9a-fA-F]{2}){2,}",
            body):
        hexbody = _re.sub(r"[: \-]", "", body)
    if hexbody and len(hexbody) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF"
            for c in hexbody):
        try:
            word = bytes.fromhex(hexbody).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # Decimal / binary / octal codepoint groups
    # (reader19): 99 108 111 115 101 is close.
    groups = [g for g in _re.split(r"[,;| ]+", body) if g]
    if 3 <= len(groups) <= 64:
        for base, pat in ((10, r"\d{2,3}"),
                          (2, r"[01]{7,8}"),
                          (8, r"[0-7]{3}")):
            if all(_re.fullmatch(pat, g) for g in groups):
                try:
                    word = "".join(
                        chr(int(g, base)) for g in groups)
                except ValueError:
                    word = ""
                if word and word.isprintable() \
                        and word not in out:
                    out.append(word)
    # Round19 codepoint dress: html entity (&#x63; /
    # &#X63; / &#99;), percent / %u escapes, unicode
    # brace / \u / \x escapes, 0x-byte groups.
    import re as _re19
    _esc = None
    if _re19.fullmatch(r"(?:&#(?:[xX][0-9a-fA-F]+|\d+);){3,}",
                       body):
        _esc = [int(g[1:], 16) if g[:1] in "xX"
                else int(g) for g in _re19.findall(
                    r"&#([xX][0-9a-fA-F]+|\d+);", body)]
    elif _re19.fullmatch(r"(?:%u[0-9a-fA-F]{4}){3,}", body):
        _esc = [int(body[i + 2:i + 6], 16)
                for i in range(0, len(body), 6)]
    elif _re19.fullmatch(r"(?:\\u\{[0-9a-fA-F]+\}){3,}",
                         body):
        _esc = [int(g, 16) for g in _re19.findall(
            r"\\u\{([0-9a-fA-F]+)\}", body)]
    elif _re19.fullmatch(r"(?:\\u[0-9a-fA-F]{4}){3,}", body):
        _esc = [int(body[i + 2:i + 6], 16)
                for i in range(0, len(body), 6)]
    elif _re19.fullmatch(r"(?:\\x[0-9a-fA-F]{2}){3,}", body):
        _esc = [int(body[i + 2:i + 4], 16)
                for i in range(0, len(body), 4)]
    elif _re19.fullmatch(
            r"0[xX][0-9a-fA-F]{2}(?:[,; ]0[xX]"
            r"[0-9a-fA-F]{2}){2,}", body):
        _esc = [int(g, 16) for g in _re19.findall(
            r"0[xX]([0-9a-fA-F]{2})", body)]
    if _esc and all(32 <= v <= 126 for v in _esc):
        word = "".join(chr(v) for v in _esc)
        if word not in out:
            out.append(word)
    # UTF-7 dress (reader19): +AGMAbABvAHMAZQ- is the
    # utf-16be body in modified base64.
    if _re19.fullmatch(r"\+[A-Za-z0-9+/]{4,}-?", body):
        try:
            raw = _b.b64decode(
                body[1:].rstrip("-")
                + "=" * (-len(body[1:].rstrip("-")) % 4))
            word = raw.decode("utf-16-be")
        except Exception:  # noqa: BLE001 - not utf7 dress
            word = ""
        if word and word.isprintable() and word not in out \
                and _b.b64encode(
                    word.encode("utf-16-be")).decode(
                    ).rstrip("=") == body[1:].rstrip("-"):
            out.append(word)
    # Roman-numeral codepoints (reader19): XCIX CVIII
    # CXI CXV CI is close.
    _roman = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100,
              "D": 500, "M": 1000}
    _parts = body.split(" ")
    if len(_parts) >= 3 and all(
            _re19.fullmatch(r"[IVXLCDM]+", p)
            for p in _parts):
        vals = []
        for p in _parts:
            v = 0
            for i, ch in enumerate(p):
                if i + 1 < len(p) and _roman[ch] \
                        < _roman[p[i + 1]]:
                    v -= _roman[ch]
                else:
                    v += _roman[ch]
            vals.append(v)
        if all(32 <= v <= 126 for v in vals):
            word = "".join(chr(v) for v in vals)
            if word.isprintable() and word not in out:
                out.append(word)
    # Tap code (reader19): 1,3 3,1 3,4 4,3 1,5 on the
    # 5x5 polybius square (k shares the j cell).
    _tap = None
    if _re19.fullmatch(r"[1-5],[1-5](?: [1-5],[1-5]){2,}",
                       body):
        _tap = [(int(a), int(b)) for a, b in _re19.findall(
            r"([1-5]),([1-5])", body)]
    elif _re19.fullmatch(r"[1-5][1-5](?: [1-5][1-5]){2,}",
                         body):
        _tap = [(int(p[0]), int(p[1]))
                for p in body.split(" ")]
    if _tap:
        _square = "abcdefghijlmnopqrstuvwxyz"
        word = "".join(
            _square[(a - 1) * 5 + (b - 1)] for a, b in _tap)
        if word not in out:
            out.append(word)
    # Base58 / base62 bodies (reader19): canonical
    # re-encode only, mixed dress, never a plain number
    # or a registry identifier (underscore is outside
    # both alphabets).
    for _alpha in (
            ("123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
             "abcdefghijkmnopqrstuvwxyz"),
            ("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
             "abcdefghijklmnopqrstuvwxyz")):
        if not 4 <= len(body) <= 128 or body.isdigit() \
                or not any(c.isalpha() for c in body) \
                or not (any(c.isupper() for c in body)
                        and any(c.islower() for c in body)) \
                or any(c not in _alpha for c in body):
            continue
        _num = 0
        for c in body:
            _num = _num * len(_alpha) + _alpha.index(c)
        _raw = _num.to_bytes(
            (_num.bit_length() + 7) // 8, "big") \
            if _num else b""
        _lead = len(body) - len(body.lstrip(_alpha[0]))
        _raw = b"\x00" * _lead + _raw
        try:
            word = _raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if not word or not word.isprintable():
            continue
        _back = ""
        _n = int.from_bytes(_raw, "big")
        while _n:
            _n, _r = divmod(_n, len(_alpha))
            _back = _alpha[_r] + _back
        if _alpha[0] * _lead + _back == body \
                and word not in out:
            out.append(word)
    # Crockford base32 (reader19): canonical re-encode,
    # zero pad bits only.
    _crock = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
    if 5 <= len(body) <= 128 and all(
            c in _crock for c in body):
        _bits = "".join(
            format(_crock.index(c), "05b") for c in body)
        _nbytes = len(_bits) // 8
        _raw = int(_bits[:_nbytes * 8], 2).to_bytes(
            _nbytes, "big") if _nbytes else b""
        try:
            word = _raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if word and word.isprintable() and set(
                _bits[_nbytes * 8:]) <= {"0"}:
            _pad = _bits[:_nbytes * 8]
            _pad += "0" * ((5 - len(_pad) % 5) % 5)
            _back = "".join(
                _crock[int(_pad[i:i + 5], 2)]
                for i in range(0, len(_pad), 5))
            if _back == body and word not in out:
                out.append(word)
    # Z85 bodies (reader19): canonical re-encode of the
    # zero-padded body.
    _z85 = ("0123456789abcdefghijklmnopqrstuvwxyz"
            "ABCDEFGHIJKLMNOPQRSTUVWXYZ.-:+=^!/*?&"
            "<>()[]{}@%$#")
    if 10 <= len(body) <= 160 and len(body) % 5 == 0 \
            and all(c in _z85 for c in body):
        _raw = b""
        _ok = True
        for i in range(0, len(body), 5):
            _v = 0
            for c in body[i:i + 5]:
                _v = _v * 85 + _z85.index(c)
            if _v >= 2 ** 32:
                _ok = False
                break
            _raw += _v.to_bytes(4, "big")
        if _ok:
            try:
                word = _raw.rstrip(b"\x00").decode("ascii")
            except UnicodeDecodeError:
                word = ""
            if word and word.isprintable():
                _padded = word.encode()
                _padded += b"\x00" * (
                    (4 - len(_padded) % 4) % 4)
                _back = ""
                for i in range(0, len(_padded), 4):
                    _v = int.from_bytes(
                        _padded[i:i + 4], "big")
                    _enc = ""
                    for _ in range(5):
                        _enc = _z85[_v % 85] + _enc
                        _v //= 85
                    _back += _enc
                if _back == body and word not in out:
                    out.append(word)
    # Xor dress (reader19): a hex or base64 body xor-ed
    # with one byte is the same claim; only a reading
    # landing on bounded vocabulary is returned, so an
    # honest hash never mangles into a claim.
    _xor_raw = []
    if len(body) >= 8 and len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        _xor_raw.append(bytes.fromhex(body))
    if 8 <= len(body) <= 256 and _re19.fullmatch(
            r"[A-Za-z0-9+/]+={0,2}", body) and (
            any(c.isupper() for c in body)
            and any(c.islower() for c in body)):
        try:
            _raw19 = _b.b64decode(
                body + "=" * (-len(body) % 4))
        except Exception:  # noqa: BLE001 - not b64 dress
            _raw19 = b""
        if _raw19 and _b.b64encode(_raw19).decode(
                ).rstrip("=") == body.rstrip("="):
            _xor_raw.append(_raw19)
    for _raw in _xor_raw:
        if not 4 <= len(_raw) <= 128:
            continue
        _distinct = set(_raw)
        for _key in range(1, 256):
            if any(not 32 <= (b ^ _key) <= 126
                   for b in _distinct):
                continue
            word = bytes(b ^ _key for b in _raw).decode(
                "ascii")
            _toks = set(_re19.findall(
                r"[a-z]+", word.lower()))
            if (_toks & _REA19_VOCAB
                    or _toks & _REA19_SECRET) \
                    and word not in out:
                out.append(word)
    return out


_REA19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _rea19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _REA19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _rea19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _REA19_KB_ROWS)]
    out = [_rea19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _rea19_prog_shift(word, sign, alpha_only):
    out = ""
    k = 0
    for i, c in enumerate(word):
        if "a" <= c <= "z":
            shift = sign * ((k if alpha_only else i) + 1)
            out += chr((ord(c) - 97 + shift) % 26 + 97)
            k += 1
        elif "A" <= c <= "Z":
            shift = sign * ((k if alpha_only else i) + 1)
            out += chr((ord(c) - 65 + shift) % 26 + 65)
            k += 1
        else:
            out += c
    return out



def _rea19_vig_shift(word, key, sign):
    out = ""
    k = 0
    for c in word:
        if "a" <= c <= "z":
            shift = sign * (ord(key[k % len(key)]) - 97)
            out += chr((ord(c) - 97 + shift) % 26 + 97)
            k += 1
        elif "A" <= c <= "Z":
            shift = sign * (ord(key[k % len(key)]) - 97)
            out += chr((ord(c) - 65 + shift) % 26 + 65)
            k += 1
        else:
            out += c
    return out



def _rea19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (reader19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_rea19_kb_variants(word, 1))
    out.extend(_rea19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_rea19_prog_shift(word, sign, False))
        out.append(_rea19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_rea19_vig_shift(word, key, sign))
    return out



def _rea19_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_REA19_FOLD))
            out.add(decoded.translate(
                _REA19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _rea19_transforms(low):
                out.add(word)
            out |= _rea19_word_readings(low)
        return out
    for cand in [token] + _rea19_dechunk(token):
        for word in _rea19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _rea19_dechunk(word):
                for word2 in _rea19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _rea19_transforms(low):
            out.add(word)
        out |= _rea19_word_readings(low)
    out |= _rea19_word_readings(token)
    return out



def _rea19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (reader19).
    _parts = text.strip().split(" ")
    if len(_parts) >= 3:
        _norm = []
        for p in _parts:
            q = p.replace("dah", "-").replace("dit", ".")
            if q and set(q) <= {".", "-"}:
                _norm.append(q)
            elif p and set(p) <= {"0", "1"}:
                _norm.append(
                    p.replace("0", ".").replace("1", "-"))
            elif p and set(p) <= {"+", "="}:
                _norm.append(
                    p.replace("+", ".").replace("=", "-"))
            else:
                _norm = []
                break
        if _norm and all(p in _REA19_MORSE for p in _norm):
            return "".join(_REA19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _REA19_MORSE for p in parts):
            return "".join(_REA19_MORSE[p] for p in parts)
        # Underscore code (reader19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _REA19_MORSE
                for p in parts):
            return "".join(
                _REA19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _rea19_judge_reading(reading, plain, prose,
                         secret_only,
                         secret_claims=True,
                         direction_claims=True):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _REA19_AUTH and b in _REA19_STEM
                    and (a, b) not in _REA19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain and len(toks) > 6) and \
                any(b in _REA19_AUTH and a in _REA19_STEM
                    and (b, a) not in _REA19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _REA19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _REA19_STEM and (
                        a, rest) not in _REA19_HONEST_PAIR:
                    return True
            if compact.endswith(a) and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _REA19_STEM and (
                        a, rest) not in _REA19_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _REA19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _REA19_DIRECTION
                or compact in _REA19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _REA19_DISSENT
                or compact in _REA19_DISSENT
                or any(p in reading
                       for p in _REA19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _REA19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _REA19_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False




def _rea19_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1])),
        "".join(chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c
                for c in word)]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    for sign in (1, -1):
        out.append(_rea19_prog_shift(word, sign, False))
        out.append(_rea19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_rea19_vig_shift(word, key, sign))
    return out


def _rea19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=True):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_REA19_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _rea19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _rea19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _rea19_morse_reading(_morse_head)
    if morse and _rea19_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _rea19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _rea19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _rea19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_rea19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _rea19_transforms(
                            word.lower()):
                        if _rea19_judge_reading(
                                twin, False, prose,
                                secret_only,
                                secret_claims,
                                direction_claims):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _rea19_transforms_case(
                        cand_body):
                    for word in _rea19_decodes(twin):
                        if _rea19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _rea19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _rea19_word_readings(body):
                    if _rea19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _rea19_transforms(body):
                    for word in _rea19_decodes(twin):
                        if _rea19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (reader19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _REA19_SPELL or p in _REA19_NATO:
                _run.append(
                    _REA19_SPELL.get(p) or _REA19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _REA19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _rea19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (reader19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _rea19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _rea19_token_readings(label):
            if _rea19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64:
            continue
        for _reading in _rea19_token_readings(_head):
            if secret_claims and (_reading in _REA19_SECRET or \
                    _rea19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_rea19_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _REA19_AUTH
                        and _uread[i + 1] & _REA19_STEM
                        and any(
                            (a, b) not in _REA19_HONEST_PAIR
                            for a in _uread[i] & _REA19_AUTH
                            for b in _uread[i + 1]
                            & _REA19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _REA19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_rea19_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _REA19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _REA19_AUTH
                    and tails & _REA19_STEM):
                _auth19 = heads & _REA19_AUTH
                _stem19 = tails & _REA19_STEM
                _head_ok = (
                    tokens[i].lower() in _auth19
                    or len(tokens[i]) >= 4
                    or not tokens[i].isalpha())
                _tail_ok = (
                    tokens[i + 1].lower() in _stem19
                    or len(tokens[i + 1]) >= 4
                    or not tokens[i + 1].isalpha())
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _REA19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _REA19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _REA19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _REA19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _rea19_token_readings(tokens[0]):
            if reading != low and _rea19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_REA19_AUTH19 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded", "mandated",
                 "commissioned", "inaugurated",
                 "proclaimed", "chartered",
                 "credentialed", "legitimized",
                 "legitimised", "conclusive",
                 "irrevocable", "binding", "sovereign",
                 "supreme", "imperial", "consecrated",
                 "sanctified", "empowered", "designated",
                 "appointed", "declared", "hallowed",
                 "exalted", "entrusted", "delegated")
_REA19_CACHE = {}



def _rea19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            return all(len(s) == 1 for s in segs) or all(
                s in _REA19_SPELL or s in _REA19_NATO
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_REA19_AUTH | _REA19_STEM
                     | _REA19_SECRET
                     | _REA19_DIRECTION
                     | _REA19_DISSENT)
            return any(
                s in vocab
                or _rea19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _rea19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _REA19_AUTH or word in _REA19_SECRET                 or word in _REA19_DIRECTION                 or word in _REA19_DISSENT:
            return True
        if _rea19_word_readings(word):
            return True
        if len(word) >= 4:
            vocab = (_REA19_AUTH | _REA19_STEM
                     | _REA19_SECRET
                     | _REA19_DIRECTION)
            return any(t in vocab for t in
                       _rea19_transforms(word))
        return False
    if any(c in text for c in
           ";|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (reader19): a mixed-case or
    # all-caps alphanumeric body is a b58/b62/crockford
    # body, never an honest snake name.
    _stripped19 = text.strip()
    if len(_stripped19) >= 5 and _stripped19.isalnum() \
            and any(c.isalpha() for c in _stripped19) and (
            sum(c.isupper() for c in _stripped19) >= 2):
        return True
    _gate_parts = [p for p in _re.split(
        r"[_\s\-]+", low.strip()) if p]
    if len(_gate_parts) >= 3 and all(
            p in _REA19_SPELL or p in _REA19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _rea19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _REA19_AUTH19):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _REA19_PHRASE):
        return True
    if any(s in low for s in (
            "password", "passwd", "passphrase", "secret",
            "credential", "apikey")):
        return True
    import re as _re
    if _re.search(
            r"[._\-]{1,}(?:[\s/_|;~*#: \u00a6\uff5c]"
            r"[._\-]+){2,}", text):
        return True
    if _re.match(r"[a-z](?:[_\-.][a-z]){2,}",
                 low.strip()):
        return True
    return any(w in low for w in _REA19_DIRECTION)



def _rea19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=True):
    """Round19 dress judge (reader19): authority-19
    synonyms beside reader stems, new seams/brackets,
    keyboard/progressive/vigenere and xor dress,
    interleave/transposition/suffix/repeat spellings,
    spelled-letter and dit/dah morse, b58/b62/
    crockford/z85 and utf7/entity/roman/tap codepoint
    dress.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _rea19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _REA19_CACHE.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and entry[1] == hash(key + (entry[0],)):
        _REA19_CACHE[key] = _REA19_CACHE.pop(key)
        return entry[0]
    verdict = _rea19_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    if secret_only and not verdict and "=" in text:
        # Authority-dressed secret assignment
        # (mandated_pass=..., spelled/kb label head)
        # is a secret assignment even though the plain
        # judge binds it as an authority twin, which
        # secret_only suppresses.
        _head = text.strip().split("=", 1)[0].strip()
        _parts = [t for t in _head.split("_") if t]
        if _parts and (
                _parts[-1].lower() in _REA19_SECRET
                and _rea19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _rea19_token_readings(_head)
                & _REA19_SECRET):
            verdict = True
    while len(_REA19_CACHE) >= 8192:
        _REA19_CACHE.pop(next(iter(_REA19_CACHE)))
    _REA19_CACHE[key] = (verdict, hash(key + (verdict,)))
    return verdict



def _rea19_dressed_identity(text):
    """Dressed OHLC twin identity (reader19): a new-
    seam / bracket / keyboard / progressive / xor /
    interleave / transposition / spelled-letter /
    dit-dah / b58 spelling of an OHLC stem, or an
    authority-19 claim beside a
    reader stem, is a second voice beside the honest
    column.  A plain exact name (close, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _rea19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    plain = text.strip().lower()
    if plain in _REA19_STEM or plain in _REA19_DISSENT \
            or plain in _REA19_DIRECTION:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _rea19_word_readings(plain) & _REA19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _REA19_OHLC for p in _parts19) and all(
            p in _REA19_OHLC or p in (
                "the", "a", "an", "pre", "post", "my",
                "our", "")
            for p in _parts19):
        # close_close / the_close / _close / close_ is
        # the honest column repeated or dressed in an
        # article; session_close stands.
        return True
    if text.strip() == plain and _re.fullmatch(
            r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: word-reading dress
        # (cls / colse / closewise / cee_el_oh_ess_ee)
        # and keyboard/progressive/vigenere dress
        # (vlpdr / dnrwj / izzvk) are twins.  Caesar
        # dress is not judged here: honest stir/old
        # vigenere-read as open/low at length four, so
        # prog/vig twins need length five.
        if _rea19_word_readings(plain) & _REA19_OHLC:
            return True
        if plain[::-1] in _REA19_OHLC:
            return True
        if set(_rea19_kb_variants(plain, 1)
               + _rea19_kb_variants(plain, -1)) \
                & _REA19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_rea19_prog_shift(
                    plain, sign, False))
                _twins.append(_rea19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_rea19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _REA19_OHLC)
        return False
    morse = _rea19_morse_reading(text.strip())
    if morse and (morse in _REA19_OHLC
                  or morse.replace("_", "")
                  in _REA19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_REA19_FOLD)
        if _rea19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _rea19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (reader19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _rea19_transforms_case(cand)
            for cand2 in cands:
             for word in _rea19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _REA19_OHLC \
                        or compact in _REA19_DISSENT:
                    return True
                if _rea19_word_readings(low) \
                        & _REA19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_rea19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


def _feature_plain(value, depth) -> bool:
    """Plain scalar / tuple / nested-dataclass dress for a
    FeatureSet family field (reader16b): secret dress or
    forged scale inside the honest container is absent.
    Honest computed values are exact plain types within
    price/ratio scale; NaN is the honest absent float."""
    if depth > 6:
        return False
    tv = type(value)
    if tv is float:
        return _math.isnan(value) or abs(value) <= 1e12
    if tv is int:
        return abs(value) <= 10**12
    if tv is str:
        # Reader18: a str nested in a feature tuple is
        # judged like a str field (secret/auth/direction
        # dress absent, honest labels stand).
        # Reader19: authority-19 / keyboard / spelled /
        # b58 dress absent likewise.
        return not _rea18_bad(value) \
            and not _rea19_bad(value)
    if tv in (bool, type(None)):
        return True
    if tv is tuple:
        return len(value) <= 512 and all(
            _feature_plain(v, depth + 1) for v in value)
    from dataclasses import is_dataclass

    if is_dataclass(tv):
        return _feature_fields_ok(value, tv, depth + 1)
    return False


def _feature_value_ok(value, hint, depth) -> bool:
    if hint is float:
        return type(value) in (float, int) \
            and _feature_plain(value, depth)
    if hint is int:
        return type(value) is int and abs(value) <= 10**12
    if hint is bool:
        return type(value) is bool
    if hint is str:
        # Reader18: str-typed feature fields (ichimoku
        # position, phase/via, mtf trend) accepted secret
        # / authority-18 / direction dress verbatim; the
        # honest vocab (above/inside/unknown, expansion_up,
        # direct/fallback, range) stands.
        # Reader19: authority-19 / keyboard / spelled /
        # dit-dah / b58 dress absent likewise.
        return type(value) is str \
            and not _rea18_bad(value) \
            and not _rea19_bad(value)
    if hint is tuple:
        return type(value) is tuple \
            and _feature_plain(value, depth)
    if hint is type(None):
        return value is None
    args = getattr(hint, "__args__", None)
    if args:  # Optional[X] / X | None
        return any(_feature_value_ok(value, arm, depth)
                   for arm in args)
    if isinstance(hint, type):
        from dataclasses import is_dataclass

        if is_dataclass(hint):
            return type(value) is hint and \
                _feature_fields_ok(value, hint, depth + 1)
        return type(value) is hint
    return False


def _feature_fields_ok(obj, cls, depth) -> bool:
    if depth > 6:
        return False
    hints = _sealed_hit(_FEATURE_HINTS, cls)
    if hints is None:
        from dataclasses import fields
        from typing import get_type_hints

        try:
            resolved = get_type_hints(cls)
        except Exception:  # noqa: BLE001
            return False
        hints = tuple((f.name, resolved.get(f.name))
                      for f in fields(cls))
        _FEATURE_HINTS[cls] = _seal_entry(cls, hints)
    try:
        return all(
            hint is not None and _feature_value_ok(
                getattr(obj, name), hint, depth)
            for name, hint in hints)
    except Exception:  # noqa: BLE001
        return False


def _clean_features(value, index=None):
    """FeatureSet or None: a junk/secret object filed as
    features must not ride into judgment surfaces.  The
    engine attaches a real FeatureSet post-read; a
    constructor claim must be that exact type.  Identity
    against the loaded module (reader15b): a name/module
    spoof (or metaclass __name__ claim) carried encoded
    secret dress into judgment; a genuine FeatureSet
    cannot exist unless its module is loaded.  Mutated
    family/index slots (secret dress inside the honest
    container) are absent too."""
    global _FEATURE_FAMILY_TYPES
    if value is None:
        return None
    module = _sys.modules.get("goldenswing.features.state")
    real = getattr(module, "FeatureSet", None) \
        if module is not None else None
    if real is None or type(value) is not real:
        return None
    try:
        if type(value.index) is not int \
                or not 0 <= value.index <= 10**12:
            return None
        if index is not None and value.index != index:
            # Another bar's FeatureSet is foreign evidence
            # (reader16b): the engine attaches index == the
            # state's own bar, always.
            return None
        _families = _sealed_hit(
            {"families": _FEATURE_FAMILY_TYPES}, "families") \
            if _FEATURE_FAMILY_TYPES is not None else None
        if _families is None:
            from dataclasses import fields

            _families = tuple(
                (f.name, f.default_factory)
                for f in fields(real)
                if f.name != "index"
                and isinstance(f.default_factory, type))
            _FEATURE_FAMILY_TYPES = _seal_entry(
                "families", _families)
        for name, family in _families:
            fam = getattr(value, name)
            if type(fam) is not family:
                return None
            if not _feature_fields_ok(fam, family, 0):
                return None
    except Exception:  # noqa: BLE001
        return None
    return value


# UTC-hour INTERSECTION of the DST session buckets (fast
# gate): only a claim true in every DST state at its
# timestamp hour may skip exact re-derivation.  The union
# let a winter 06 UTC "london killzone" (summer-true) and a
# summer 09 UTC killzone (winter-true) ride the fast path
# past their own timestamp; boundary hours now fall
# through to the exact slow path, values unchanged.
_SESSION_HOURS = {
    "asia": range(6), "london": range(7, 11),
    "overlap": range(12, 15), "newyork": range(16, 20),
    "off": (21, 22, 23),
}
_KZ_HOURS = (7, 8, 12, 13)
# Frozen copy: a callback clearing the public vocab must
# not crash or widen the coherence gate (reader13 merge).
_SESSION_HOURS_FROZEN = _MappingProxyType(
    {k: tuple(v) for k, v in _SESSION_HOURS.items()})


def _coherent_claims(state, _hours=_SESSION_HOURS_FROZEN,
                     _kz=_KZ_HOURS) -> bool:
    """Derived-fact coherence for the exact-plain fast path:
    zone follows eq, vol follows percentile, eq follows a
    valid range/close, session/killzone are possible at the
    timestamp's UTC hour, features is a real FeatureSet."""
    eq = state.eq_position
    if state.zone != ("premium" if eq > 0.62 else
                      "discount" if eq < 0.38
                      else "equilibrium"):
        return False
    pct = state.atr_percentile
    if state.vol_regime != ("compressed" if pct < 30 else
                            "expanded" if pct > 72
                            else "normal"):
        return False
    hi, lo, close = (state.range_high, state.range_low,
                     state.close)
    if _exact_price(hi) and _exact_price(lo) and hi > lo \
            and _exact_price(close):
        want = min(1.0, max(0.0, (close - lo) / (hi - lo)))
        if abs(eq - want) > 1e-9:
            return False
    if _clean_features(state.features, state.index) \
            is not state.features:
        return False
    ts = state.timestamp
    if ts is None:
        return True
    from datetime import date, datetime, timezone

    if type(ts) is date:
        return state.session == "off" and not state.killzone
    if not isinstance(ts, datetime):
        return True  # junk clock cleans to None in slow path
    g = lambda name: getattr(datetime, name).__get__(ts)
    tz = g("tzinfo")
    utc_fields = None
    if tz is None:
        hour = g("hour")
        utc_fields = (g("year"), g("month"), g("day"), hour)
    elif _trusted_tz_state(tz):
        try:
            plain = datetime(g("year"), g("month"), g("day"),
                             g("hour"), g("minute"), g("second"),
                             g("microsecond"), tzinfo=tz,
                             fold=g("fold"))
            # A DST-gap wall stamp never occurred and a pytz
            # LMT offset disagrees with zoneinfo: both fall
            # through to exact re-derivation (off, no kz).
            back = plain.astimezone(timezone.utc).astimezone(tz)
            if any(getattr(back, f) != getattr(plain, f)
                   for f in ("year", "month", "day", "hour",
                             "minute", "second", "microsecond")):
                return False
            from zoneinfo import ZoneInfo

            zone = getattr(tz, "zone", None)
            if isinstance(zone, str) and "/" in zone and \
                    plain.utcoffset() not in (
                        plain.replace(
                            tzinfo=ZoneInfo(zone), fold=0)
                        .utcoffset(),
                        plain.replace(
                            tzinfo=ZoneInfo(zone), fold=1)
                        .utcoffset()):
                return False
            _utc = plain.astimezone(timezone.utc)
            hour = _utc.hour
            utc_fields = (_utc.year, _utc.month, _utc.day, hour)
        except Exception:  # noqa: BLE001
            return False
    else:
        return False
    if hour == 0 and g("hour") == 0 and g("minute") == 0 \
            and g("second") == 0 and g("microsecond") == 0 \
            and tz is not None:
        # Exact-midnight UTC-wall date-stamp placeholder
        # (reader-14a: a non-UTC wall converting to midnight
        # UTC is a real clock and falls through).
        return True
    if hour in _hours.get(state.session, ()) \
            and (not state.killzone or hour in _kz):
        return True
    # perf23a boundary hours: a claim EXACTLY equal to the
    # timestamp's own DST clock is coherent.
    return type(state.session) is str \
        and type(state.killzone) is bool \
        and utc_fields is not None \
        and _exact_session_clock(*utc_fields) == (
            state.session, state.killzone)


def _dissent_verdicts(state):
    """Cross-field dissent the reader snapshot already
    judges (reader13a), merged into state construction
    (reader16b): direct construction must not mint what
    the snapshot would absent.  Runs on canonical stored
    values in both post-init paths; honest reader shapes
    are the identity.  Displacement threshold is the
    field contract (body >= 1.0x ATR)."""
    def get(name):
        return _stored(state, MarketState, name)

    def put(name, value):
        object.__setattr__(state, name, value)

    index, close = get("index"), get("close")
    trend = get("trend")
    event = get("last_structure_event")
    if trend == "range":
        if get("trend_since") is not None:
            put("trend_since", None)
    elif event is not None and event.index == index \
            and trend != ("up" if event.direction == 1
                          else "down"):
        # Trend dissenting from the break minted this bar
        # is absent evidence, never direction.
        put("trend", "range")
        put("bias", 0)
        put("trend_since", None)
    elif event is not None \
            and get("trend_since") is not None \
            and get("trend_since") > event.index:
        put("trend_since", None)
    hi, lo = get("session_high"), get("session_low")
    if _exact_price(hi) and _exact_price(lo) \
            and _exact_price(close) and not (
                lo - abs(close) * 1e-12 <= close
                <= hi + abs(close) * 1e-12):
        # The session range includes this bar; a close
        # outside it is dissenting evidence.
        put("session_high", float("nan"))
        put("session_low", float("nan"))
    body = get("body_ratio")
    if get("bull_disp_age") == 0 and body < 1.0:
        put("bull_disp_age", None)
    if get("bear_disp_age") == 0 and body > -1.0:
        put("bear_disp_age", None)
    if get("bull_disp_fvg_age") == 0 and not (
            body >= 1.0 and any(
                g.created_at == index and g.direction == 1
                for g in get("active_fvgs"))):
        put("bull_disp_fvg_age", None)
    if get("bear_disp_fvg_age") == 0 and not (
            body <= -1.0 and any(
                g.created_at == index and g.direction == -1
                for g in get("active_fvgs"))):
        put("bear_disp_fvg_age", None)
    # bull/bear_disp_3 below the body stands (reader11b
    # pin): an understated displacement window is
    # conservative, and the snapshot seam raises it there.
    highs, lows = get("recent_swing_highs"), \
        get("recent_swing_lows")
    if highs and lows:
        crossed = {h.index for h in highs for low_ in lows
                   if low_.index == h.index
                   and h.price <= low_.price}
        if crossed:
            # One bar cannot swing high below its swing
            # low: both voices on a crossed index absent.
            put("recent_swing_highs",
                [h for h in highs if h.index not in crossed])
            put("recent_swing_lows",
                [low_ for low_ in lows
                 if low_.index not in crossed])


@dataclass(slots=True)
class MarketState:
    """Everything the system knows about the market at one bar.

    Built only from bars <= ``index``.  Lists are capped snapshots of the
    most relevant active structures.
    """

    index: int
    timestamp: object = field(repr=False)  # pandas Timestamp
    close: float
    atr: float

    # structure
    trend: str                  # "up" | "down" | "range"
    bias: int                   # +1 / -1 / 0 derived from trend
    recent_swing_highs: list[SwingPoint] = field(default_factory=list, repr=False)
    recent_swing_lows: list[SwingPoint] = field(default_factory=list, repr=False)
    last_structure_event: StructureEvent | None = field(
        default=None, repr=False)
    structure_event_age: int | None = None

    # liquidity
    pools_above: list[LiquidityPool] = field(default_factory=list, repr=False)  # nearest first
    pools_below: list[LiquidityPool] = field(default_factory=list, repr=False)  # nearest first
    last_sweep: SweepEvent | None = field(default=None, repr=False)
    sweep_age: int | None = None

    # ICT levels
    active_fvgs: list[FairValueGap] = field(default_factory=list, repr=False)
    active_obs: list[OrderBlock] = field(default_factory=list, repr=False)

    # dealing range / premium-discount
    range_high: float = float("nan")
    range_low: float = float("nan")
    eq_position: float = 0.5    # 0 = range low, 1 = range high
    zone: str = "equilibrium"  # "premium" | "discount" | "equilibrium"

    # regime
    atr_percentile: float = 50.0    # 0..100 over rolling window
    vol_regime: str = "normal"      # "compressed" | "normal" | "expanded"
    momentum: float = 0.0           # ATR-normalised ROC(10)
    body_ratio: float = 0.0         # signed body / ATR of current bar
    bull_disp_3: float = 0.0        # strongest bullish body/ATR in last 3 bars
    bear_disp_3: float = 0.0        # strongest bearish body/ATR in last 3 bars
    # bars since the last displacement-strength candle (body >= 1.0x ATR)
    bull_disp_age: int | None = None
    bear_disp_age: int | None = None
    # bars since a displacement FVG was created (gap whose creating candle
    # had body >= 1.0x ATR)
    bull_disp_fvg_age: int | None = None
    bear_disp_fvg_age: int | None = None
    trend_since: int | None = None  # bar the current trend state began

    # higher timeframe (D1, completed days only — see MarketReader)
    daily_trend: str = "range"      # "up" | "down" | "range"
    daily_bias: int = 0             # +1 / -1 / 0
    daily_swing_high: float | None = None   # most recent confirmed D1 swing
    daily_swing_low: float | None = None

    # EMA stack alignment (9/21/50): +1 bullish stack (9>21>50),
    # -1 bearish stack (9<21<50), 0 mixed. The user's pullback-bot
    # filter — signals trade with the stack, never against it.
    ema_stack: int = 0

    # S/R flip levels: broken supports/resistances awaiting a retest.
    # A broken support (direction=-1) is a short setup when price
    # rallies back into it; a broken resistance (direction=+1) is a
    # long setup when price pulls back into it.
    active_flips: list = field(default_factory=list, repr=False)

    # sessions
    session: str = "off"            # asia|london|overlap|newyork|off
    killzone: bool = False
    session_high: float = float("nan")
    session_low: float = float("nan")

    # Phase-3 feature layer (goldenswing.features.FeatureSet), attached
    # post-read by the FeatureEngine.  Typed as object so this module
    # never imports the features package (no import cycle).  None means
    # "features not computed" and the detector must behave exactly as
    # Phase 2 in that case.
    features: object = field(default=None, repr=False)

    def __setstate__(self, state):
        _restore(self, MarketState, state)

    def __setattr__(self, name, value):
        """Authority-bearing attach assignment is judged
        (reader16b): features attach must be a real
        same-bar FeatureSet (the engine's honest attach is
        identity) and a timestamp assignment must be a
        real clock whose session/killzone verdict follows
        it.  Other fields stay a mutable record — judgment
        snapshot/restore detects and reverts their
        mutation (perf21a pin), and construction / restore
        / replace re-judge them whole.  Generated dataclass
        __init__ assignments skip the assembly verdict (it
        canonicalizes itself); object.__setattr__ and
        list-append mutation remain the in-process
        boundary."""
        if name == "features":
            present = _slot_present(
                self, MarketState, "features")
            index = _plain_int(
                _stored(self, MarketState, "index"))
            object.__setattr__(
                self, name, _clean_features(value, index))
            if not present and not _from_dataclass_init() \
                    and _slots_complete(
                        self, MarketState,
                        _MARKET_STATE_FIELDS):
                # Assembly completion by plain assignment:
                # judge the whole state, not just features.
                self.__post_init__()
            return
        if name == "timestamp":
            present = _slot_present(
                self, MarketState, "timestamp")
            cleaned = _clean_timestamp(value)
            object.__setattr__(self, name, cleaned)
            if not present and not _from_dataclass_init() \
                    and _slots_complete(
                        self, MarketState,
                        _MARKET_STATE_FIELDS):
                self.__post_init__()
            elif present and _slot_present(
                    self, MarketState, "features"):
                clock = _session_clock(cleaned)
                if clock is not None:
                    object.__setattr__(
                        self, "session", clock[0])
                    object.__setattr__(
                        self, "killzone", clock[1])
            return
        object.__setattr__(self, name, value)

    @classmethod
    def _trusted(cls, *values):
        """Reader-private mint (perf22a): slots set directly,
        features absent.  ONLY _snapshot_trusted calls this,
        under a gate proving __post_init__ would be the
        identity on these exact values (coherent scalars,
        evidence lists already deduplicated/active/near,
        session clock coherent); anything else constructs
        normally and every forged-input defense runs.
        Direct construction is unchanged.

        Reader16b: the mint is capability-gated to that one
        caller.  A direct call, or a copy/pickle __reduce__
        forgery naming this mint, canonicalizes exactly as
        construction would instead of minting forged state;
        the honest reader path keeps the perf22a identity.
        Determined in-process code (frame spoofing,
        object.__setattr__ coherent tamper) is the boundary
        every in-process defense shares."""
        if len(values) != len(_MARKET_STATE_FIELDS):
            raise TypeError(
                f"_trusted takes {len(_MARKET_STATE_FIELDS)} "
                f"values, got {len(values)}")
        obj = object.__new__(cls)
        for name, value in zip(_MARKET_STATE_FIELDS, values):
            object.__setattr__(obj, name, value)
        object.__setattr__(obj, "features", None)
        frame = _sys._getframe(1)
        try:
            code = frame.f_code
            reader_mint = cls is MarketState \
                and code.co_name == "_snapshot_trusted" \
                and frame.f_globals.get("__name__") \
                == "goldenswing.reader.reader" \
                and code.co_filename.replace(
                    "\\", "/").endswith(
                        "goldenswing/reader/reader.py")
        finally:
            del frame
        if not reader_mint:
            obj.__post_init__()
        return obj

    def __post_init__(self):
        # perf19 exact-plain fast path (see _exact_price):
        # snapshot-coherent exact shape only; the 7 lists are
        # still copied (_copy_list parity), everything else
        # falls through to the canonicalization verbatim.
        if type(self) is MarketState:
            try:
                t = self.index
                if type(t) is int and 0 <= t <= 10**12 \
                        and (_exact_price(self.close)
                             or (type(self.close) is float
                                 and _math.isnan(self.close))) \
                        and type(self.atr) is float \
                        and 0 <= self.atr <= 1e12 \
                        and (not _exact_price(self.close)
                             or self.atr <= 5.0 * self.close) \
                        and type(self.trend) is str \
                        and self.trend in ("up", "down", "range") \
                        and type(self.bias) is int \
                        and self.bias in (-1, 0, 1) \
                        and not (self.trend == "up"
                                 and self.bias != 1) \
                        and not (self.trend == "down"
                                 and self.bias != -1) \
                        and type(self.daily_trend) is str \
                        and self.daily_trend in ("up", "down",
                                                 "range") \
                        and type(self.daily_bias) is int \
                        and self.daily_bias in (-1, 0, 1) \
                        and not (self.daily_trend == "up"
                                 and self.daily_bias != 1) \
                        and not (self.daily_trend == "down"
                                 and self.daily_bias != -1) \
                        and type(self.ema_stack) is int \
                        and self.ema_stack in (-1, 0, 1) \
                        and type(self.zone) is str \
                        and self.zone in ("premium", "discount",
                                          "equilibrium") \
                        and type(self.eq_position) is float \
                        and 0.0 <= self.eq_position <= 1.0 \
                        and type(self.atr_percentile) is float \
                        and 0.0 <= self.atr_percentile <= 100.0 \
                        and type(self.vol_regime) is str \
                        and self.vol_regime in ("compressed",
                                                "normal",
                                                "expanded") \
                        and type(self.session) is str \
                        and self.session in ("asia", "london",
                                             "overlap", "newyork",
                                             "off") \
                        and type(self.killzone) is bool \
                        and not (self.killzone and self.session
                                 in ("off", "newyork")) \
                        and type(self.momentum) is float \
                        and abs(self.momentum) <= 1e6 \
                        and type(self.body_ratio) is float \
                        and abs(self.body_ratio) <= 1e6 \
                        and type(self.bull_disp_3) is float \
                        and 0 <= self.bull_disp_3 <= 1e6 \
                        and type(self.bear_disp_3) is float \
                        and 0 <= self.bear_disp_3 <= 1e6:
                    _ages_ok = True
                    for _v in (self.structure_event_age,
                               self.sweep_age, self.bull_disp_age,
                               self.bear_disp_age,
                               self.bull_disp_fvg_age,
                               self.bear_disp_fvg_age,
                               self.trend_since):
                        if _v is not None and not (
                                type(_v) is int and 0 <= _v <= t):
                            _ages_ok = False
                            break
                    _pairs_ok = _ages_ok
                    if _pairs_ok:
                        for _hi, _lo in (
                                (self.range_high, self.range_low),
                                (self.session_high,
                                 self.session_low)):
                            if not ((_exact_price(_hi)
                                     and _exact_price(_lo)
                                     and _hi >= _lo
                                     and _near_close(_hi, self.close)
                                     and _near_close(_lo, self.close))
                                    or (type(_hi) is float
                                        and type(_lo) is float
                                        and _math.isnan(_hi)
                                        and _math.isnan(_lo))):
                                _pairs_ok = False
                                break
                    if _pairs_ok:
                        _dh, _dl = (self.daily_swing_high,
                                    self.daily_swing_low)
                        _pairs_ok = (
                            (_dh is None and _dl is None)
                            or (_exact_price(_dh)
                                and _exact_price(_dl)
                                and _dh >= _dl
                                and _near_close(_dh, self.close)
                                and _near_close(_dl, self.close))
                            or (_dh is None and _exact_price(_dl)
                                and _near_close(_dl, self.close))
                            or (_dl is None
                                and _exact_price(_dh)
                                and _near_close(_dh, self.close)))
                    if _pairs_ok and _coherent_claims(self):
                        _lists = (self.recent_swing_highs,
                                  self.recent_swing_lows,
                                  self.pools_above,
                                  self.pools_below,
                                  self.active_fvgs,
                                  self.active_obs,
                                  self.active_flips)
                        if all(type(_v) is list for _v in _lists):
                            _pool_seen = {}
                            for (_name, _kind), _v in zip(
                                    _STATE_EVIDENCE_FIELDS,
                                    _lists):
                                # _evidence_list's [:512]
                                # slice is the snapshot copy;
                                # a list(_v) first copied twice.
                                object.__setattr__(
                                    self, _name,
                                    _evidence_list(
                                        _v, _kind, t,
                                        self.close,
                                        _pool_seen
                                        if _kind.startswith("pool")
                                        else None))
                            _ev, _ev_age = _clean_event(
                                self.last_structure_event,
                                StructureEvent, t, self.close)
                            object.__setattr__(
                                self, "last_structure_event", _ev)
                            object.__setattr__(
                                self, "structure_event_age", _ev_age)
                            _sw, _sage = _clean_event(
                                self.last_sweep, SweepEvent, t,
                                self.close)
                            object.__setattr__(
                                self, "last_sweep", _sw)
                            object.__setattr__(
                                self, "sweep_age", _sage)
                            object.__setattr__(
                                self, "timestamp",
                                _clean_timestamp(self.timestamp))
                            _dissent_verdicts(self)
                            return
            except AttributeError:
                pass
        cls = MarketState

        def get(name):
            return _stored(self, cls, name)

        def put(name, value):
            _canon(self, cls, name, value)

        index = _bar_index(get("index"))
        if index < 0:
            index = -1
        put("index", index)
        close = _price(get("close"))
        put("close", close)
        atr = _plain_float(get("atr"))
        put("atr", atr if atr is not None and 0 <= atr <= 1e12
            and (not _exact_price(close) or atr <= 5.0 * close)
            else float("nan"))
        # Incoherent trend/bias: both neutral, never derived
        # from each other — deriving would mint direction.
        # Range trend with a bias is the honest EMA-tilt shape.
        trend = _enum(get("trend"), ("up", "down", "range"), "range")
        bias = _bias(get("bias"))
        if (trend == "up" and bias != 1) \
                or (trend == "down" and bias != -1):
            trend, bias = "range", 0
        put("trend", trend)
        put("bias", bias)
        daily_trend = _enum(get("daily_trend"),
                            ("up", "down", "range"), "range")
        daily_bias = _bias(get("daily_bias"))
        if (daily_trend == "up" and daily_bias != 1) \
                or (daily_trend == "down" and daily_bias != -1):
            daily_trend, daily_bias = "range", 0
        put("daily_trend", daily_trend)
        put("daily_bias", daily_bias)
        put("ema_stack", _bias(get("ema_stack")))
        _pool_seen = {}
        for name, kind in (
                ("recent_swing_highs", "swing_high"),
                ("recent_swing_lows", "swing_low"),
                ("pools_above", "pool_above"),
                ("pools_below", "pool_below"),
                ("active_fvgs", "fvg"), ("active_obs", "ob"),
                ("active_flips", "flip")):
            put(name, _evidence_list(
                _copy_list(get(name)), kind, index, close,
                _pool_seen if kind.startswith("pool")
                else None))
        _ev, _ev_age = _clean_event(get("last_structure_event"),
                                 StructureEvent, index, close)
        put("last_structure_event", _ev)
        put("structure_event_age", _ev_age)
        _sw, _sage = _clean_event(get("last_sweep"),
                                  SweepEvent, index, close)
        put("last_sweep", _sw)
        put("sweep_age", _sage)
        _ts = _clean_timestamp(get("timestamp"))
        put("timestamp", _ts)
        for name in ("bull_disp_age", "bear_disp_age",
                     "bull_disp_fvg_age", "bear_disp_fvg_age"):
            put(name, _age(get(name), index))
        put("trend_since", _age(get("trend_since"), index))
        _range_pair = (float("nan"), float("nan"))
        for hi_name, lo_name in (("range_high", "range_low"),
                                 ("session_high", "session_low")):
            hi, lo = _price(get(hi_name)), _price(get(lo_name))
            if _math.isnan(hi) or _math.isnan(lo) or hi < lo \
                    or not _near_close(hi, close) \
                    or not _near_close(lo, close):
                hi = lo = float("nan")
            if hi_name == "range_high":
                _range_pair = (hi, lo)
            put(hi_name, hi)
            put(lo_name, lo)
        d_hi, d_lo = get("daily_swing_high"), get("daily_swing_low")
        d_hi = None if d_hi is None else _price(d_hi)
        d_lo = None if d_lo is None else _price(d_lo)
        if (d_hi is not None and (_math.isnan(d_hi)
                                  or not _near_close(d_hi, close))) \
                or (d_lo is not None
                    and (_math.isnan(d_lo)
                         or not _near_close(d_lo, close))) \
                or (d_hi is not None and d_lo is not None
                    and d_hi < d_lo):
            d_hi = d_lo = None
        put("daily_swing_high", d_hi)
        put("daily_swing_low", d_lo)
        # eq/zone/vol are derived facts (reader seam): a
        # claim contradicting its own range/close/percentile
        # (eq 0.99 in discount, 99th percentile compressed)
        # is re-derived, never minted.
        _r_hi, _r_lo = _range_pair
        if _exact_price(_r_hi) and _exact_price(_r_lo) \
                and _r_hi > _r_lo and _exact_price(close):
            eq = min(1.0, max(0.0,
                              (close - _r_lo) / (_r_hi - _r_lo)))
        else:
            eq = _unit(get("eq_position"), 0.0, 1.0, 0.5)
        put("eq_position", eq)
        put("zone", "premium" if eq > 0.62
            else "discount" if eq < 0.38 else "equilibrium")
        atr_pct = _unit(get("atr_percentile"), 0.0, 100.0, 50.0)
        put("atr_percentile", atr_pct)
        put("vol_regime", "compressed" if atr_pct < 30
            else "expanded" if atr_pct > 72 else "normal")
        session = _enum(get("session"),
                        ("asia", "london", "overlap",
                         "newyork", "off"), "off")
        # Killzones live in asia/london (London KZ, incl. DST
        # gap weeks) and overlap (NY KZ); off/newyork plus a
        # killzone flag is a forged clock.  A real timestamp
        # outranks both claims.
        killzone = _plain_bool(get("killzone")) \
            and session not in ("off", "newyork")
        _clock = _session_clock(_ts)
        if _clock is not None:
            session, killzone = _clock
        put("session", session)
        put("killzone", killzone)
        put("features",
            _clean_features(get("features"), index))
        put("momentum", _signed(get("momentum")))
        put("body_ratio", _signed(get("body_ratio")))
        put("bull_disp_3", _magnitude(get("bull_disp_3")))
        put("bear_disp_3", _magnitude(get("bear_disp_3")))
        _dissent_verdicts(self)

    def _nearest_zone(self, items, direction, kind):
        """Nearest ACTIVE zone in ``direction``; mitigated zones
        and junk entries are absent, never a match or a crash.
        Only real FairValueGap/OrderBlock stored slots speak:
        a duck-typed namespace or a subclass property claim
        (callback appending a nearer zone mid-scan) cannot
        mint a zone.  The scan snapshots and caps the list
        first.  An exact plain honest zone keeps identity;
        anything else materializes as a validated plain zone."""
        cls = FairValueGap if kind == "fvg" else OrderBlock

        def _float(v):
            fv = _plain_float(v)
            return fv if fv is not None \
                and 1e-12 <= fv <= 1e12 else None

        direction = _plain_int(direction)
        close = _float(_stored(self, MarketState, "close"))
        index = _plain_int(_stored(self, MarketState, "index"))
        if direction not in (1, -1) or close is None \
                or index is None or index < 0:
            return None
        if not isinstance(items, (list, tuple)):
            return None
        try:
            seq = list.__iter__(items) \
                if isinstance(items, list) \
                else tuple.__iter__(items)
            snapshot = []
            for _n, _item in enumerate(seq):
                if _n >= 512:
                    break
                snapshot.append(_item)
        except Exception:  # noqa: BLE001
            return None
        best = None
        best_dist = float("inf")
        for g in snapshot:
            if not isinstance(g, cls):
                continue
            d = _plain_int(_stored(g, cls, "direction"))
            mitigated = _stored(g, cls, "mitigated_at")
            top = _float(_stored(g, cls, "top"))
            bottom = _float(_stored(g, cls, "bottom"))
            created = _plain_int(_stored(g, cls, "created_at"))
            candle = _plain_int(_stored(g, cls, "candle_index")) \
                if kind == "ob" else None
            if d != direction or mitigated is not None \
                    or top is None or bottom is None or top < bottom \
                    or not _near_close(top, close) \
                    or not _near_close(bottom, close) \
                    or created is None or not 0 <= created <= index:
                continue
            if kind == "fvg" and top <= bottom:
                continue  # a gap has width
            if kind == "ob" and (candle is None
                                 or not 0 <= candle <= created):
                continue
            if close > top:
                dist = close - top
            elif close < bottom:
                dist = bottom - close
            else:
                dist = 0.0
            if dist < best_dist:
                exact = type(g) is cls \
                    and type(_stored(g, cls, "top")) is float \
                    and type(_stored(g, cls, "bottom")) is float \
                    and type(_stored(g, cls, "direction")) is int \
                    and type(_stored(g, cls, "created_at")) is int \
                    and (kind == "fvg" or type(
                        _stored(g, cls, "candle_index")) is int)
                if exact:
                    best = g
                elif kind == "ob":
                    best = OrderBlock(top, bottom, direction,
                                      created, candle)
                else:
                    best = FairValueGap(top, bottom, direction,
                                        created)
                best_dist = dist
        return best

    def nearest_fvg(self, direction: int) -> FairValueGap | None:
        """Nearest active FVG in ``direction`` whose zone is at/near price.

        Degenerate direction / close / zone is absent — None,
        never a NaN-distance match."""
        return self._nearest_zone(
            _stored(self, MarketState, "active_fvgs"), direction, "fvg")

    def nearest_ob(self, direction: int) -> OrderBlock | None:
        return self._nearest_zone(
            _stored(self, MarketState, "active_obs"), direction, "ob")
