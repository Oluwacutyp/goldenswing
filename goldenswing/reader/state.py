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
import numbers as _numbers
import sys as _sys
from dataclasses import dataclass, field


def _stored(obj, cls, name):
    try:
        return cls.__dict__[name].__get__(obj)
    except Exception:  # noqa: BLE001
        return None


def _canon(obj, cls, name, value):
    object.__setattr__(obj, name, value)


def _plain_float(v):
    """Plain finite float from a real number, else None."""
    if isinstance(v, bool):
        return None
    if isinstance(v, _decimal.Decimal):
        try:
            num, den = _decimal.Decimal.as_integer_ratio(v)
            fv = num / den
        except Exception:  # noqa: BLE001
            return None
    elif isinstance(v, _fractions.Fraction):
        try:
            fv = (_fractions.Fraction.numerator.__get__(v)
                  / _fractions.Fraction.denominator.__get__(v))
        except Exception:  # noqa: BLE001
            return None
    elif isinstance(v, int):
        try:
            fv = float(int.__int__(v))
        except Exception:  # noqa: BLE001
            return None
    elif isinstance(v, _numbers.Real):
        try:
            fv = float(v)
        except Exception:  # noqa: BLE001
            return None
    else:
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
            num, den = _decimal.Decimal.as_integer_ratio(v)
            return num if den == 1 else None
        if isinstance(v, _fractions.Fraction):
            if _fractions.Fraction.denominator.__get__(v) != 1:
                return None
            return _fractions.Fraction.numerator.__get__(v)
        if isinstance(v, int):
            return int.__int__(v)
        if isinstance(v, _numbers.Integral):
            return int(v)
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
    if isinstance(state, (list, tuple)) and state and \
            not isinstance(state[0], (dict, type(None))):
        values = dict(zip(names, state))
    elif isinstance(state, tuple):
        values = dict(state[1] or {})
    elif isinstance(state, dict):
        values = dict(state)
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
        if index < 0:
            kind = ""
        _canon(self, cls, "index", index)
        _canon(self, cls, "confirmed_at", confirmed)
        _canon(self, cls, "kind", kind)


@dataclass(slots=True)
class FlipLevel:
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
        _canon(self, cls, "price", price)
        _canon(self, cls, "broken_at", broken)
        _canon(self, cls, "direction", direction)
        _canon(self, cls, "swing_index", swing)
        _canon(self, cls, "active", active)


@dataclass(slots=True)
class LiquidityPool:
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
                        and _exact_stamp(self.cleared_at):
                    return
            except AttributeError:
                pass
        cls = LiquidityPool
        price = _price(_stored(self, cls, "price"))
        side = _enum(_stored(self, cls, "side"),
                     ("bsl", "ssl"), "")
        strength = _bar_index(_stored(self, cls, "strength"))
        created = _bar_index(_stored(self, cls, "created_at"))
        if _math.isnan(price) or strength < 1 or created < 0:
            side = ""  # a pool of zero swings is no evidence
        _canon(self, cls, "price", price)
        _canon(self, cls, "side", side)
        _canon(self, cls, "strength", max(0, strength))
        _canon(self, cls, "created_at", created)
        _canon(self, cls, "swept_at",
               _stamp(_stored(self, cls, "swept_at")))
        _canon(self, cls, "cleared_at",
               _stamp(_stored(self, cls, "cleared_at")))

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
                              and self.extreme < self.level)
                             or (self.direction == -1
                                 and self.extreme > self.level)):
                    return
            except AttributeError:
                pass
        cls = SweepEvent
        level = _price(_stored(self, cls, "level"))
        extreme = _price(_stored(self, cls, "extreme"))
        direction = _direction(_stored(self, cls, "direction"))
        # Geometry: +1 swept lows (extreme below level), -1 swept
        # highs (extreme above level); anything else is absent.
        if _bar_index(_stored(self, cls, "index")) < 0 \
                or _math.isnan(level) or _math.isnan(extreme) \
                or not ((direction == 1 and extreme < level)
                        or (direction == -1 and extreme > level)):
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
        if _bar_index(_stored(self, cls, "index")) < 0:
            kind, direction = "", 0
        _canon(self, cls, "kind", kind)
        _canon(self, cls, "direction", direction)
        _canon(self, cls, "level", _price(_stored(self, cls, "level")))


@dataclass(slots=True)
class FairValueGap:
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
                        and _exact_stamp(self.mitigated_at):
                    return
            except AttributeError:
                pass
        cls = FairValueGap
        top = _price(_stored(self, cls, "top"))
        bottom = _price(_stored(self, cls, "bottom"))
        direction = _direction(_stored(self, cls, "direction"))
        if _math.isnan(top) or _math.isnan(bottom) or top <= bottom \
                or _bar_index(_stored(self, cls, "created_at")) < 0:
            direction = 0
        _canon(self, cls, "top", top)
        _canon(self, cls, "bottom", bottom)
        _canon(self, cls, "direction", direction)
        _canon(self, cls, "created_at",
               _bar_index(_stored(self, cls, "created_at")))
        _canon(self, cls, "mitigated_at",
               _stamp(_stored(self, cls, "mitigated_at")))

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
        import math
        import numbers

        def _f(v):
            if isinstance(v, bool) or not isinstance(v, numbers.Real):
                return None
            try:
                # Int stored wins; float claim canonicalizes.
                fv = float(int.__int__(v)) if isinstance(v, int) \
                    else float(v)
            except Exception:  # noqa: BLE001
                return None
            return fv if math.isfinite(fv) else None

        top = _f(_stored(self, FairValueGap, "top"))
        bottom = _f(_stored(self, FairValueGap, "bottom"))
        # Inverted/flat/off-scale bounds are absent: an inverted
        # gap minted a plausible midpoint, 1e308 bounds a
        # foreign-scale one.
        if top is None or bottom is None or top < bottom \
                or not 1e-12 <= bottom or top > 1e12:
            return float("nan")
        return 0.5 * top + 0.5 * bottom


@dataclass(slots=True)
class OrderBlock:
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
                        and _exact_stamp(self.mitigated_at):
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
        if _math.isnan(top) or _math.isnan(bottom) or top < bottom \
                or created < 0 or candle < 0:
            direction = 0
        _canon(self, cls, "top", top)
        _canon(self, cls, "bottom", bottom)
        _canon(self, cls, "direction", direction)
        _canon(self, cls, "created_at", created)
        _canon(self, cls, "candle_index", candle)
        _canon(self, cls, "mitigated_at",
               _stamp(_stored(self, cls, "mitigated_at")))

    @property
    def active(self) -> bool:
        return _stored(self, OrderBlock, "direction") in (1, -1) \
            and _stored(self, OrderBlock, "mitigated_at") is None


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
                and _exact_stamp(item.cleared_at)
        if cls is SweepEvent:
            return type(item.index) is int \
                and 0 <= item.index <= 10**12 \
                and _exact_price(item.level) \
                and _exact_price(item.extreme) \
                and type(item.direction) is int \
                and ((item.direction == 1
                      and item.extreme < item.level)
                     or (item.direction == -1
                         and item.extreme > item.level))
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
                and _exact_stamp(item.mitigated_at)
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
                and _exact_stamp(item.mitigated_at)
    except AttributeError:
        return False
    return False


_FIELD_NAMES: dict = {}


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
    names = _FIELD_NAMES.get(cls)
    if names is None:
        from dataclasses import fields

        names = tuple(f.name for f in fields(cls))
        _FIELD_NAMES[cls] = names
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
    ("pools_above", "pool"), ("pools_below", "pool"),
    ("active_fvgs", "fvg"), ("active_obs", "ob"),
    ("active_flips", "flip"))

#: perf20b: built once, not per snapshot list (7 per state).
_EVIDENCE_SPEC = {
    "swing_high": (SwingPoint, "high"),
    "swing_low": (SwingPoint, "low"),
    "pool": (LiquidityPool, None),
    "fvg": (FairValueGap, None),
    "ob": (OrderBlock, None),
    "flip": (FlipLevel, None),
}


def _exact_evidence_verdict(item, kind, want_kind, index,
                            band):
    """(ok, dedup key) for an exact-class item whose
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
                (kind, idx))
    if kind == "pool":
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
        return (1 <= strength <= min(1_000_000, index + 1)
                and created <= index
                and swept is None and cleared is None
                and (band is None
                     or band[0] <= price <= band[1]),
                (kind, round(price, 6), side, created))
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
        if kind == "ob":
            candle = item.candle_index
            if not (type(candle) is int
                    and 0 <= candle <= 10**12):
                return None
            ok = ok and candle >= 0
        return (ok, (kind, round(top, 6), round(bottom, 6),
                     created))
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
    return (active is True and broken <= index
            and (band is None
                 or band[0] <= price <= band[1]),
            (kind, round(price, 6), broken))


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
        seen = set()
    # _near_close's band, once: an absent/non-exact close
    # judges no scale (band None = always near).
    band = (close / 5.0, close * 5.0) \
        if close is not None and _exact_price(close) else None
    for raw in items[:512]:
        if type(raw) is cls:
            try:
                verdict = _exact_evidence_verdict(
                    raw, kind, want_kind, index, band)
            except AttributeError:
                verdict = None
            if verdict is not None:
                ok, key = verdict
                if not ok or key in seen:
                    continue
                seen.add(key)
                out.append(raw)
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
        elif kind == "pool":
            ok = item.side in ("bsl", "ssl") \
                and 1 <= item.strength <= min(1_000_000, index + 1) \
                and 0 <= item.created_at <= index \
                and item.swept_at is None \
                and item.cleared_at is None \
                and not _math.isnan(item.price) \
                and _near_close(item.price, close)
            key = (kind, round(item.price, 6)
                   if not _math.isnan(item.price) else None,
                   item.side, item.created_at)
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
            key = (kind,
                   round(item.top, 6)
                   if not _math.isnan(item.top) else None,
                   round(item.bottom, 6)
                   if not _math.isnan(item.bottom) else None,
                   item.created_at)
        else:  # flip
            ok = item.active is True \
                and item.direction in (1, -1) \
                and 0 <= item.swing_index <= item.broken_at \
                <= index and not _math.isnan(item.price) \
                and _near_close(item.price, close)
            key = (kind, round(item.price, 6)
                   if not _math.isnan(item.price) else None,
                   item.broken_at)
        if not ok or key in seen:
            continue
        seen.add(key)
        out.append(item)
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

    if type(value).__name__ == "Timestamp" and \
            type(value).__module__.startswith("pandas"):
        tz = getattr(value, "tzinfo", None)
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
                    if _pairs_ok:
                        _lists = (self.recent_swing_highs,
                                  self.recent_swing_lows,
                                  self.pools_above,
                                  self.pools_below,
                                  self.active_fvgs,
                                  self.active_obs,
                                  self.active_flips)
                        if all(type(_v) is list for _v in _lists):
                            _pool_seen = set()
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
                                        if _kind == "pool"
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
        _pool_seen = set()
        for name, kind in (
                ("recent_swing_highs", "swing_high"),
                ("recent_swing_lows", "swing_low"),
                ("pools_above", "pool"), ("pools_below", "pool"),
                ("active_fvgs", "fvg"), ("active_obs", "ob"),
                ("active_flips", "flip")):
            put(name, _evidence_list(
                _copy_list(get(name)), kind, index, close,
                _pool_seen if kind == "pool" else None))
        _ev, _ev_age = _clean_event(get("last_structure_event"),
                                 StructureEvent, index, close)
        put("last_structure_event", _ev)
        put("structure_event_age", _ev_age)
        _sw, _sage = _clean_event(get("last_sweep"),
                                  SweepEvent, index, close)
        put("last_sweep", _sw)
        put("sweep_age", _sage)
        put("timestamp", _clean_timestamp(get("timestamp")))
        for name in ("bull_disp_age", "bear_disp_age",
                     "bull_disp_fvg_age", "bear_disp_fvg_age"):
            put(name, _age(get(name), index))
        put("trend_since", _age(get("trend_since"), index))
        for hi_name, lo_name in (("range_high", "range_low"),
                                 ("session_high", "session_low")):
            hi, lo = _price(get(hi_name)), _price(get(lo_name))
            if _math.isnan(hi) or _math.isnan(lo) or hi < lo \
                    or not _near_close(hi, close) \
                    or not _near_close(lo, close):
                hi = lo = float("nan")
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
        put("zone", _enum(get("zone"),
                          ("premium", "discount", "equilibrium"),
                          "equilibrium"))
        put("eq_position", _unit(get("eq_position"), 0.0, 1.0, 0.5))
        put("atr_percentile",
            _unit(get("atr_percentile"), 0.0, 100.0, 50.0))
        put("vol_regime", _enum(get("vol_regime"),
                                ("compressed", "normal", "expanded"),
                                "normal"))
        session = _enum(get("session"),
                        ("asia", "london", "overlap",
                         "newyork", "off"), "off")
        put("session", session)
        # Killzones live in asia/london (London KZ, incl. DST
        # gap weeks) and overlap (NY KZ); off/newyork plus a
        # killzone flag is a forged clock.
        put("killzone", _plain_bool(get("killzone"))
            and session not in ("off", "newyork"))
        put("momentum", _signed(get("momentum")))
        put("body_ratio", _signed(get("body_ratio")))
        put("bull_disp_3", _magnitude(get("bull_disp_3")))
        put("bear_disp_3", _magnitude(get("bear_disp_3")))

    def _nearest_zone(self, items, direction, kind):
        """Nearest ACTIVE zone in ``direction``; mitigated zones
        and junk entries (missing/boom/bool/non-finite bounds,
        missing mitigation state) are absent, never a match or
        a crash.  Direction/close/bounds are canonicalized
        once: a lying EvilInt(999) == 1 or a huge-int close
        must not fabricate a match or overflow.  A zone created
        after this state (future lookahead), with off-scale
        bounds, or an OB candle after its creation is absent.
        Non-plain zones materialize as validated plain objects:
        a TOCTOU property cannot rewrite the returned zone.
        An exact plain honest zone keeps identity."""
        import math
        import numbers

        def _int(v):
            if isinstance(v, bool) \
                    or not isinstance(v, numbers.Integral):
                return None
            try:
                return int.__int__(v) if isinstance(v, int) \
                    else int(v)
            except Exception:  # noqa: BLE001
                return None

        def _float(v):
            if isinstance(v, bool):
                return None
            if not isinstance(v, numbers.Real):
                fv = _plain_float(v)  # Decimal dress, stored ratio
                return fv if fv is not None \
                    and 1e-12 <= fv <= 1e12 else None
            try:
                fv = float(int.__int__(v)) if isinstance(v, int) \
                    else float(v)
            except Exception:  # noqa: BLE001
                return None
            return fv if math.isfinite(fv) \
                and 1e-12 <= fv <= 1e12 else None

        direction = _int(direction)
        # Stored slots win over subclass property claims.
        close = _float(_stored(self, MarketState, "close"))
        index = _int(_stored(self, MarketState, "index"))
        if direction not in (1, -1) or close is None \
                or index is None or index < 0:
            return None
        if type(items) not in (list, tuple):
            if not isinstance(items, (list, tuple)):
                return None
            try:
                # Stored zones win: a subclass __iter__ claiming
                # other zones (or never ending) is ignored.
                seq = list.__iter__(items) \
                    if isinstance(items, list) \
                    else tuple.__iter__(items)
                items = list(seq)
            except Exception:  # noqa: BLE001
                return None
        best = None
        best_dist = float("inf")
        for g in items:
            try:
                d = _int(getattr(g, "direction", None))
                mitigated = getattr(g, "mitigated_at", "junk")
                top = _float(getattr(g, "top", None))
                bottom = _float(getattr(g, "bottom", None))
                created = _int(getattr(g, "created_at", None))
                candle = _int(getattr(g, "candle_index", None)) \
                    if kind == "ob" else None
            except Exception:  # noqa: BLE001, S112
                continue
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
                # Exact plain honest zone: identity.  Anything
                # else: validated plain materialization.
                exact = (type(g) is FairValueGap and kind == "fvg") \
                    or (type(g) is OrderBlock and kind == "ob")
                if exact and type(g.top) is float \
                        and type(g.bottom) is float \
                        and type(g.direction) is int \
                        and type(g.created_at) is int \
                        and (kind == "fvg"
                             or type(g.candle_index) is int):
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
