"""Risk-based sizing + the RiskPool ledger (spec §4, amendment A13).

Owner-designed (session 2026-10-21): sizes are computed from risk,
never hardcoded lots.  Owner ruling 2026-10-23: dynamic risk
sizing is the SOLE sizing path on the MT5 engine — the fixed-lots
config mode that A13 kept as an override is revoked and removed;
this module's ``size_for_risk`` is the production sizing core.
Owner ruling 2026-10-24 (trader sizing doctrine): a setup is
account-agnostic — size scales with equity, and when the stop
risk exceeds the balance the engine trades the broker MINIMUM
size, never abandons the trade.  The only hard number is the
broker minimum (0.01 lot on XAUUSDm); ``decline_below_min`` and
``risk_pct`` as a refusal gate are DEAD.  The coefficient
``cfg.risk_pct`` (default 0.02) is the Kelly CAP — the ceiling on
the dynamic fraction, never the flat rate (owner refinement
2026-12-07; see ``kelly_fraction`` below).

Confidence multiplier C is HELD at x1.0 (owner 2026-10-24):
no honest confidence field exists at order time.  Proposed
bands, NOT live — <60 -> x1.0, 60-79 -> x1.5, >=80 -> x2.0 —
recorded here so they are activated by the owner's number
only, never silently.

Owner refinement 2026-12-07 (ticket 646323819): the flat 1%
rule is REPLACED, not defended.  Lot size scales DYNAMICALLY
with balance through the Kelly fraction (``kelly_fraction``
below): risk_money = f x equity, where f is quarter-Kelly from
the journal's own closed-trade population — so the size grows
as the balance grows AND as proven edge grows, and shrinks
when either falls.  ``cfg.risk_pct`` (default 0.02) is now the
Kelly CAP, never the flat rate.  "ECF band" is the owner's term
for this dynamic band; no definition for it exists in the
records, so none is invented here.

Hard rules implemented here:
- **Decimal everywhere.**  Every Decimal is constructed via
  ``Decimal(str(x))`` — ``Decimal(0.1)`` imports the float's binary
  error exactly and would silently corrupt step arithmetic.
- **Step quantization by integer step-count**: steps = (raw / step)
  floored ROUND_FLOOR; lots = steps * step.  Correct for steps of
  0.05 / 0.25, not only 0.01 (quantize-to-exponent is not).
- Clamp to VOLUME_MAX; respect VOLUME_LIMIT against already-open
  volume on the symbol.
- Quantized result below VOLUME_MIN = **sized at the minimum**
  (owner ruling 2026-10-24): lots = VOLUME_MIN, verdict "ok",
  ``min_override=True`` — journaled by the caller, never silent.
  The old "never round up" rationale now governs step
  quantization for raw >= minimum (still floors DOWN) and the
  VOLUME_MAX clamp; the below-minimum floor UP to the broker
  minimum is an owner-authorized floor, not a silent round-up,
  because it is flagged on every record that carries it.
  VOLUME_LIMIT and nonpositive-input declines are unchanged:
  a limit that cannot fit the minimum is a broker constraint,
  not a sizing choice.
- Margin is checked by the caller before submit (it needs the live
  account); this module reports the requirement inputs.

RiskPool — the per-position risk ledger:
- Budget in Decimal risk-money (the position's authorized risk).
- Live consumption = sum over open layers of the layer's ACCOUNTED
  risk.  A layer's raw risk = lots * (entry - stop distance in
  ticks) * tick_value, floored at 0 per layer: a layer whose stop
  has trailed into profit contributes 0 — locked profit never
  mints budget for other layers.
- Stop -> breakeven refunds the layer's consumption MINUS a
  friction reserve: accounted = new_risk + FRICTION_FRAC *
  (accounted - new_risk).  FRICTION_FRAC = 5%: a gold stop-out
  through a moved stop pays the spread (~$0.20-0.35 on Exness
  Standard) plus gap slippage; against typical stop distances of
  $5-25 that is 1-5% of the amount at risk, so 5% is the
  conservative top of the band — the pool never overstates
  headroom by more than a twentieth of one layer's risk.
- Consumption is computed from REALIZED lots (post-quantization),
  so the sub-step remainder of every layer's authorization stays
  in the pool as headroom for the next layer: total quantization
  drag is < 1 step per POSITION, not per layer (residual carry).
- The position cap is a hard ceiling: ``authorize`` refuses any
  layer that would push consumption over budget.

This module is pure: no broker calls, no journal writes.  The
runner owns submission and journaling.
"""

from __future__ import annotations

import base64
import codecs
import functools
import html
import math
import re
import sys
import threading
import time
import unicodedata
import urllib.parse
from contextlib import contextmanager
from dataclasses import dataclass, field
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from fractions import Fraction

#: Friction reserve fraction kept from every stop-tightening refund.
FRICTION_FRAC = Decimal("0.05")

# Plausibility envelope (size7a): broker facts orders of magnitude
# outside every real contract are forged/corrupt evidence, never a
# sizing input — tick_value=1e-9 minted VOLUME_MAX on a $20 budget
# (realized risk read $0.000025), volume_max=1e308 emitted millions
# of lots, a denormal step quantized through Decimal context
# rounding.  Bounds are generous (FX tick ratio ~1e4-1e5, share
# lots to 1e6, money to the desks' 1e15 price ceiling); subtle
# lying specs inside the envelope remain the broker/margin gate's
# truth to catch, not arithmetic's.
_MONEY_MAX = Decimal("1e15")
_VOL_MIN_FLOOR = Decimal("1e-8")
_VOL_CEIL = Decimal("1e7")
_TICK_SIZE_MIN = Decimal("1e-8")
_TICK_SIZE_MAX = Decimal("1e3")
_TICK_VALUE_MIN = Decimal("1e-6")
_TICK_VALUE_MAX = Decimal("1e6")
_TICK_RATIO_MIN = Decimal("1e-4")
_TICK_RATIO_MAX = Decimal("1e10")
_KELLY_ROW_CAP = 200_000
# Total row keys scanned per kelly_fraction call (size11b):
# 2,000 rows x 512 junk keys cost ~6.7s of twin scanning on the
# order path.  Honest rows carry ~11 keys and the live caller
# caps at 50k rows (~550k keys); past the budget the evidence
# is truncated and cannot prove edge — cold start.
_KELLY_KEY_BUDGET = 1_200_000


@contextmanager
def _arith_context(prec: int = 60):
    """Sizing arithmetic context, immune to the caller's
    (size11a): localcontext() inherits traps/Emax/Emin/prec/
    rounding/clamp, so a caller (or a spec getter callback)
    that armed Inexact traps or Emax=5 crashed honest sizing
    with decimal signals, or declined it at D()'s abs().
    Every core arithmetic site runs here instead."""
    with localcontext() as ctx:
        ctx.prec = prec
        ctx.rounding = ROUND_HALF_EVEN
        ctx.Emin = -999999
        ctx.Emax = 999999
        ctx.clamp = 0
        for _sig in list(ctx.traps):
            ctx.traps[_sig] = False
        yield ctx


# Synonym/plural/compound twins of the spec/constraints/result
# fields (size11a): trade_tick_value / tick_values / max_volume
# / volume_limit beside the exact fields are the same fact in
# another reader's vocabulary — dissenting, they are two
# contradictory reads of one broker fact, never the exact
# claim sizing happened to pick.  Pairwise groups (leverage /
# margin / contract / currency roles) have no exact sizing
# field; their synonyms must at least agree with each other.
_TWIN_SYNONYMS = {
    "tick_size": ("trade_tick_size", "tick_sizes", "ticksize",
                  "tick_step", "price_tick", "tick_increment"),
    "tick_value": ("trade_tick_value", "tick_values", "tickvalue",
                   "value_per_tick", "tick_worth", "tick_amount"),
    "volume_min": ("min_volume", "volume_minimum",
                   "minimum_volume", "volume_mins", "min_lot",
                   "minimum_lot", "lot_min"),
    "volume_max": ("max_volume", "volume_maximum",
                   "maximum_volume", "max_lot", "maximum_lot",
                   "lot_max"),
    "volume_step": ("step_volume", "volume_steps", "lot_step",
                    "step_size", "volume_increment",
                    "lot_increment"),
    "min_volume": ("volume_min", "volume_minimum",
                   "minimum_volume", "min_lot", "minimum_lot"),
    "max_volume": ("volume_max", "volume_maximum",
                   "maximum_volume", "max_lot", "maximum_lot"),
    "step": ("volume_step", "step_volume", "lot_step",
             "step_size", "volume_increment"),
    "limit": ("volume_limit", "volume_limits", "limit_volume",
              "max_open_volume"),
    "leverage": ("leverages", "account_leverage",
                 "margin_leverage"),
    "margin": ("margins", "margin_required", "required_margin",
               "initial_margin", "margin_initial"),
    "contract_size": ("trade_contract_size", "contract_sizes",
                      "contract_value"),
    "currency_profit": ("profit_currency",),
    "currency_margin": ("margin_currency",),
    "currency_base": ("base_currency",),
    "account_currency": ("currency_account",),
    "verdict": ("decision", "status", "outcome", "verdicts"),
    "lots": ("volume", "quantity", "lot"),
    "raw_lots": ("raw_volume", "raw_quantity"),
    "risk_money": ("risk", "authorized_risk", "risk_amount"),
    "realized_risk": ("exposure", "estimated_stop_exposure",
                      "realized"),
    "drag": ("drag_amount",),
    "min_override": ("override", "floored", "min_floored"),
}
_PAIRWISE_TWINS = frozenset(
    {"leverage", "margin", "contract_size", "currency_profit",
     "currency_margin", "currency_base", "account_currency"})
_TWIN_CANON_CACHE: dict = {}


def _twin_canon_map(fields) -> dict:
    key = tuple(sorted(fields))
    if key not in _TWIN_CANON_CACHE:
        mapping = {}
        for field_name in fields:
            for name in (field_name,
                         *_TWIN_SYNONYMS.get(field_name, ())):
                mapping[_canon_row_key(name)] = field_name
                # Plural dress is the same twin (size11a).
                mapping[_canon_row_key(name + "s")] = field_name
        _TWIN_CANON_CACHE[key] = mapping
    return _TWIN_CANON_CACHE[key]


def _stored_items(obj):
    """Stored instance items + plain class-attr twins, read
    without invoking descriptors (size11a).  None = foreign
    shape (huge/non-str keys) the caller declines on."""
    items = {}
    stored = getattr(obj, "__dict__", None)
    if isinstance(stored, dict):
        if dict.__len__(stored) > 512:
            return None
        for k in dict.keys(stored):
            if not isinstance(k, str) or len(str.__str__(k)) > 128:
                return None
            items[str.__str__(k)] = dict.__getitem__(stored, k)
    for cls in type(obj).__mro__:
        for k, v in vars(cls).items():
            if k in items or k.startswith("_") or callable(v) \
                    or hasattr(v, "__get__"):
                continue
            if isinstance(k, str) and len(k) <= 128:
                items.setdefault(k, v)
    return items


def _twin_scan(obj, values: dict, exact_names) -> dict | None:
    """Dissenting stored twins beside ``values`` (size11a).

    Returns the pairwise-group values found, or None on any
    dissent: a synonym/plural/compound/encoded twin (or a
    stored exact field shadowed by a property) whose stored
    value disagrees with the snapshot sizing is about to use,
    an unreadable twin, or pairwise synonyms disagreeing with
    each other.  Coherent twins pass — same fact, other words.
    """
    items = _stored_items(obj)
    if items is None:
        return None
    canon_map = _twin_canon_map(values.keys())
    pairwise: dict = {}
    for key, raw in items.items():
        field_name = None
        for variant in _canon_variants(key):
            if variant in canon_map:
                field_name = canon_map[variant]
                break
        if field_name is None:
            continue
        is_exact = key == field_name and key in exact_names
        if field_name in _PAIRWISE_TWINS:
            if field_name.startswith(("currency", "account")):
                if not isinstance(raw, str) \
                        or not str.__str__(raw).strip():
                    return None
                value = str.__str__(raw).strip().upper()
            else:
                try:
                    value = D(raw)
                except ValueError:
                    return None
                if value < 0 or (field_name != "margin"
                                 and value == 0):
                    return None
            if field_name in pairwise \
                    and pairwise[field_name] != value:
                return None
            pairwise[field_name] = value
            continue
        expected = values[field_name]
        if isinstance(expected, bool):
            if type(raw) is not bool or raw != expected:
                return None
        elif isinstance(expected, str):
            if not isinstance(raw, str) or _canon_row_key(raw) \
                    != _canon_row_key(expected):
                return None
        elif expected is None:
            # No limit: a twin claiming a positive ceiling
            # sizing ignores is dissent; 0/None is "none".
            if raw is not None:
                try:
                    if D(raw) != 0:
                        return None
                except ValueError:
                    return None
        else:
            if raw is None:
                return None
            try:
                if D(raw) != expected:
                    return None
            except ValueError:
                # Stored exact subnormal-tiny field (honest
                # min-floor raw) reads at its stored value.
                if not (is_exact and isinstance(raw, Decimal)
                        and raw.is_finite()
                        and raw.copy_abs() < Decimal("5e-324")
                        and expected.copy_abs()
                        < Decimal("5e-324")):
                    return None
    return pairwise


def _tick_ok(tick_size: Decimal, tick_value: Decimal) -> bool:
    # Ratio exact (size10a): 60-digit division still rounded a
    # 62-64 digit tick_value a hair past the ratio ceiling INTO
    # the envelope; Fraction comparison cannot round.
    if not tick_size:
        return False
    ratio = Fraction(tick_value) / Fraction(tick_size)
    return (_TICK_SIZE_MIN <= tick_size <= _TICK_SIZE_MAX
            and _TICK_VALUE_MIN <= tick_value <= _TICK_VALUE_MAX
            and Fraction(_TICK_RATIO_MIN) <= ratio
            <= Fraction(_TICK_RATIO_MAX))


def _read_twice(getter, conv=None) -> Decimal:
    """Snapshot a spec/constraints field with a consistency
    re-read (size7a TOCTOU): a flipping property validated at one
    tick value and sized at another; two reads that disagree are
    unreadable evidence and raise into the caller's decline."""
    conv = conv or D
    first = conv(getter())
    second = conv(getter())
    if first != second:
        raise ValueError("flipping spec field")
    return first


def _read_twice_opt(getter, conv=None):
    """_read_twice for an optional field (VOLUME_LIMIT): None and
    a value are different reads; a flipping limit that showed
    None first silently dropped the broker ceiling (size9a)."""
    first = getter()
    second = getter()
    conv = conv or D
    first_d = None if first is None else conv(first)
    second_d = None if second is None else conv(second)
    if first_d != second_d:
        raise ValueError("flipping spec field")
    return first_d


def _snapshot_twice(read):
    """Two full passes over a spec/constraints snapshot (size9a):
    per-field double-reads pass an A,A,B,B flipping getter — the
    pair sized at A while every later reader (margin gate,
    journal) sees B.  The whole tuple must repeat."""
    first = read()
    second = read()
    if first != second:
        raise ValueError("flipping spec snapshot")
    return first


def _numpy_plain(x):
    """Plain float/int for a numpy scalar, else None.  Identity
    check against the loaded numpy module, never an import: live
    sizing must not drag numpy in.  A module-NAME check alone
    (size9a) let any class spoof ``__module__ = "numpy"`` and run
    a user callback from item() mid-judgment — minting risk_money
    and appending forged Kelly wins while the cap was read.
    numpy bool_ is not a number (size6a)."""
    # Numeric scalar types only (size10a): datetime64/timedelta64
    # item() returns a plain int, so a timestamp minted as risk
    # money; str_/bytes_/object_ are not numbers either.
    if type(x).__module__ != "numpy" \
            or type(x).__name__ not in (
                "float16", "float32", "float64",
                "int8", "int16", "int32", "int64",
                "uint8", "uint16", "uint32", "uint64"):
        return None
    module = sys.modules.get("numpy")
    if module is None \
            or getattr(module, type(x).__name__, None) is not type(x):
        return None
    try:
        v = x.item()
    except Exception:  # noqa: BLE001 - unreadable scalar
        return None
    return v if type(v) in (int, float) else None


def _plain_float(x) -> float | None:
    """Stored numeric value as a plain float, or None.

    float()/str()/int() dispatch to subclass overrides: a float
    subclass storing 20 whose __float__ claims 1e9 minted
    VOLUME_MAX lots through every sizer (size6a).  int/float/str/
    Decimal subclasses read at their UNDERLYING value; exact
    Fraction and numpy scalars read honestly; bool, strings-as-
    numbers (callers that accept them parse explicitly) and
    arbitrary __float__ objects are absent evidence."""
    if isinstance(x, bool) or x is None:
        return None
    try:
        if isinstance(x, float):
            v = float.__float__(x)
        elif isinstance(x, int):
            if int.__int__(x).bit_length() > 4096:
                return None
            v = float(int.__int__(x))
        elif isinstance(x, Decimal):
            # A 200k-digit Decimal is a scan, not a number
            # (size8a): honest money/R carries <64 digits.
            if len(Decimal.as_tuple(x).digits) > 64:
                return None
            v = float(Decimal.__str__(x))
        elif type(x) is Fraction:
            if x.numerator.bit_length() > 8192 \
                    or x.denominator.bit_length() > 8192:
                return None
            v = x.numerator / x.denominator
        else:
            v = _numpy_plain(x)
            if v is None:
                return None
            v = float(v)
    except (OverflowError, ValueError, ZeroDivisionError):
        return None
    return v if math.isfinite(v) else None


def D(x) -> Decimal:
    """The ONLY Decimal constructor in the sizing path: via str(),
    so a float input contributes its decimal repr, not its binary
    expansion.  Bool/None/non-finite/unparseable raise ValueError:
    Decimal('nan') comparisons are all False, so a NaN that slips
    through reads as neither <= 0 nor > 0 and poisons every
    downstream comparison (sizing lane 2026-12-13).

    Subclasses read at their STORED value (size6a): Decimal(str(x))
    dispatched to lying __str__/__float__ overrides, and a Decimal
    subclass passed through untouched carried lying comparisons
    that sized a negative risk budget at the minimum."""
    # Error messages never echo the rejected input (size10a):
    # junk reaching D() can be secret-shaped text, and the
    # exception lands in logs/journals verbatim.
    if isinstance(x, bool) or x is None:
        raise ValueError("not a sizing number")
    try:
        if isinstance(x, Decimal):
            if len(Decimal.as_tuple(x).digits) > 64:
                raise ValueError("sizing number too many digits")
            out = Decimal(Decimal.__str__(x))
        elif isinstance(x, float):
            out = Decimal(repr(float.__float__(x)))
        elif isinstance(x, int):
            if int.__int__(x).bit_length() > 4096:
                raise ValueError("sizing number too many bits")
            out = Decimal(int.__int__(x))
        elif isinstance(x, str):
            text = str.__str__(x)
            if len(text) > 256:
                raise ValueError("sizing number text too long")
            # Plain ASCII decimal only (size10a): Decimal()
            # also parses underscores, surrounding whitespace
            # and unicode digits — respelled money is not the
            # number the journal/config wrote.
            if not re.fullmatch(
                    r"[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)"
                    r"([eE][+-]?[0-9]+)?", text):
                raise ValueError("not a sizing number")
            # Mantissa digit cap mirrors the Decimal branch
            # (size11c): a 250-digit string lots parsed, booked
            # a layer whose raw_risk re-read then raised past
            # authorize instead of refusing.
            mantissa = re.split(r"[eE]", text, maxsplit=1)[0]
            if sum(c.isdigit() for c in mantissa) > 64:
                raise ValueError("sizing number too many digits")
            out = Decimal(text)
        elif type(x) is Fraction:
            if x.numerator.bit_length() > 8192 \
                    or x.denominator.bit_length() > 8192:
                raise ValueError("sizing fraction too many bits")
            with _arith_context():
                out = Decimal(x.numerator) / Decimal(x.denominator)
        else:
            v = _numpy_plain(x)
            if v is None:
                raise ValueError("not a sizing number")
            out = Decimal(repr(v)) if isinstance(v, float) \
                else Decimal(v)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("not a sizing number") from exc
    if not out.is_finite():
        raise ValueError("non-finite sizing number")
    # Past float range is not account money (risk4): Decimal
    # 1e400 sized at the cap and emitted inf at every float
    # boundary (pool state, journal); 1e-400 stop distance did
    # the same through ticks.  The float boundary is this
    # module's contract, so out-of-range magnitudes refuse.
    if out != 0 and not (Decimal("5e-324") <= out.copy_abs()
                         <= Decimal("1.7976931348623157e308")):
        raise ValueError("sizing number past float range")
    return out


def _pool_D(x) -> Decimal:
    """D() exact for pool seams (size11c): an inexact Fraction
    rounded at prec60 INTO the budget / past the 50% geometry
    envelope (lots a hair over budget booked at exactly budget,
    a stop a hair past half entry booked inside it).  A Fraction
    the Decimal ledger cannot represent exactly is unreadable
    pool evidence; exact Fractions still book."""
    out = D(x)
    if type(x) is Fraction and Fraction(out) != x:
        raise ValueError("inexact fraction for pool ledger")
    return out


def _dec_repr(value) -> str:
    """Repr of a stored numeric field without dispatching to a
    lying subclass __repr__ (size10a): forged text in a field
    must not leak into logs through the dataclass repr."""
    if value is None:
        return "None"
    if isinstance(value, Decimal) and value.is_finite():
        # Bounded (size11a): a 5000-digit / 1e-100000 field
        # expanded verbatim into every log line carrying it.
        _t = Decimal.as_tuple(value)
        if len(_t.digits) <= 128 and _t.exponent >= -128:
            return f"Decimal({Decimal.__str__(value)!r})"
    return "<unrecognized>"


@dataclass(frozen=True)
class VolumeConstraints:
    """Broker volume rules for one symbol (MT5 SYMBOL_VOLUME_*)."""

    min_volume: Decimal
    max_volume: Decimal
    step: Decimal
    limit: Decimal | None = None     # VOLUME_LIMIT (0/None = none)

    def __repr__(self) -> str:
        return (f"VolumeConstraints(min_volume="
                f"{_dec_repr(self.min_volume)}, max_volume="
                f"{_dec_repr(self.max_volume)}, step="
                f"{_dec_repr(self.step)}, limit="
                f"{_dec_repr(self.limit)})")

    @classmethod
    def from_spec(cls, spec, *, limit=None) -> "VolumeConstraints":
        # limit=0/None = no limit (documented); a supplied-but-
        # unreadable limit ("", False, "junk") raises via D()
        # instead of silently dropping the broker ceiling (size4d:
        # limit="" previously became None = unlimited).
        lim = None
        if limit is not None:
            lim = D(limit)
            if lim < 0:
                # A negative ceiling is corrupt evidence, never
                # a constraints object a caller might trust
                # outside size_for_risk's envelope (size9a).
                raise ValueError("negative volume limit")
            if lim == 0:
                lim = None
        min_v, max_v, step_v = _snapshot_twice(lambda: (
            _read_twice(lambda: spec.volume_min),
            _read_twice(lambda: spec.volume_max),
            _read_twice(lambda: spec.volume_step)))
        # Corrupt broker volume rules refuse here (size10a),
        # same envelope size_for_risk enforces: from_spec minted
        # negative-min / min>max / zero-step constraints a caller
        # trusting the object outside size_for_risk would use.
        if min_v < _VOL_MIN_FLOOR or max_v < min_v \
                or max_v > _VOL_CEIL \
                or not _VOL_MIN_FLOOR <= step_v <= _VOL_CEIL \
                or (lim is not None and lim > _VOL_CEIL):
            raise ValueError("corrupt volume constraints from spec")
        # Dissenting volume twins beside the exact fields
        # (size11a): volume_maximum=0.01 beside volume_max=50
        # is a second ceiling another reader trusts.
        if _twin_scan(spec, {"volume_min": min_v,
                             "volume_max": max_v,
                             "volume_step": step_v,
                             "limit": lim},
                      {"volume_min", "volume_max",
                       "volume_step"}) is None:
            raise ValueError("dissenting volume twin in spec")
        return cls(min_volume=min_v, max_volume=max_v,
                   step=step_v, limit=lim)


def quantize_down(raw: Decimal, step: Decimal) -> Decimal:
    """Floor ``raw`` to a whole number of steps (integer step-count
    arithmetic — exact in Decimal for any step)."""
    try:
        raw = D(raw)
    except ValueError:
        # Subnormal-tiny Decimal raw (tiny risk_money / sane
        # risk-per-lot) floats to 0.0, not inf: it quantizes to
        # zero steps and the caller's min floor trades (size4d).
        # Past-float-max / non-finite still raise via D().
        if not (isinstance(raw, Decimal) and raw.is_finite()
                and raw != 0
                and raw.copy_abs() < Decimal("5e-324")):
            raise
    step = D(step)
    if raw < 0:
        # Negative lots are degenerate evidence (size10a):
        # flooring -0.005 by 0.01 emitted -0.01, a step multiple
        # further from zero than the input.
        raise ValueError("degenerate quantize inputs: negative raw")
    if step <= 0 or step < Decimal("1e-12") \
            or step > Decimal("1e12") \
            or raw.copy_abs() > _MONEY_MAX:
        # Denormal step quantized through context rounding to a
        # non-step lot count; past-money raw is not lots (size7a).
        raise ValueError(f"degenerate quantize inputs: {raw}/{step}")
    # Exact step-count (size9a): Decimal division at the default
    # 28-digit context rounded a raw a hair below a step multiple
    # UP to that multiple — quantize_down emitted lots ABOVE raw.
    # Fraction arithmetic on Decimals is exact at any digit count.
    if raw and raw.copy_abs() < Decimal("5e-324"):
        # Zero steps (size11a): Fraction(1e-100000) built a
        # 100k-digit denominator for a size that floors to 0.
        with _arith_context():
            return Decimal(0) * step
    steps = Fraction(raw) // Fraction(step)
    with _arith_context(len(str(abs(steps)))
                        + len(Decimal.as_tuple(step).digits)
                        + 10):
        return Decimal(steps) * step


@dataclass
class SizingResult:
    verdict: str            # "ok" | "decline_volume_limit" |
    # "decline_nonpositive" (decline_below_min retired 2026-10-24:
    # below-minimum now sizes at the minimum, see min_override)
    lots: Decimal | None    # quantized lots when verdict == "ok"
    raw_lots: Decimal       # pre-quantization size
    risk_money: Decimal     # authorized risk for this layer
    realized_risk: Decimal  # risk the quantized lots actually carry
    # — ESTIMATED stop exposure at order time (lots * stop ticks *
    # tick value), NOT the trade's final realized P&L, which is
    # known only at close.  Callers journal it under that name.
    drag: Decimal           # authorized - realized (>= 0, except
    # exactly on a min_override, where it goes NEGATIVE: the floor
    # carries more exposure than the authorization — the honest
    # arithmetic, flagged by min_override, never hidden)
    min_override: bool = False  # True exactly when raw < minimum
    # and the result was floored UP to the broker minimum per the
    # 2026-10-24 owner ruling.  Layers (optional additions) must
    # still DECLINE on this flag: headroom that cannot fit the
    # minimum is a ceiling refusal, not a base-order floor.

    def __repr__(self) -> str:
        # Forged verdict/field text never leaks through repr
        # (size10a): only the known verdicts print verbatim.
        verdict = self.verdict if type(self.verdict) is str \
            and self.verdict in ("ok", "decline_volume_limit",
                                 "decline_nonpositive") \
            else "<unrecognized verdict>"
        override = self.min_override \
            if type(self.min_override) is bool else "<unrecognized>"
        return (f"SizingResult(verdict={verdict!r}, "
                f"lots={_dec_repr(self.lots)}, "
                f"raw_lots={_dec_repr(self.raw_lots)}, "
                f"risk_money={_dec_repr(self.risk_money)}, "
                f"realized_risk={_dec_repr(self.realized_risk)}, "
                f"drag={_dec_repr(self.drag)}, "
                f"min_override={override!r})")

    @property
    def ok(self) -> bool:
        # Forged/mutated lots (inf/NaN/string/bool/float) read
        # not-ok (size5a): verdict "ok" alone previously licensed
        # float(inf) lots downstream.  Coherence too (size7a): a
        # result claiming ok with negative realized risk, drag
        # that is not risk-realized, or a non-bool min_override
        # is forged evidence, never an order shape.
        if not isinstance(self.verdict, str) \
                or str.__str__(self.verdict) != "ok" \
                or type(self.min_override) is not bool:
            return False
        # Dissenting stored twins (size11a): decision="skip" /
        # volume=50 beside verdict/lots is a second verdict
        # another reader trusts.
        if _twin_scan(self, {
                "verdict": self.verdict, "lots": self.lots,
                "raw_lots": self.raw_lots,
                "risk_money": self.risk_money,
                "realized_risk": self.realized_risk,
                "drag": self.drag,
                "min_override": self.min_override},
                {"verdict", "lots", "raw_lots", "risk_money",
                 "realized_risk", "drag",
                 "min_override"}) is None:
            return False
        def _f(v):
            # Exact stored value as Fraction (size11a):
            # Decimal/int fields only (size10a — float/string
            # fields are forged/mutated evidence), subclasses
            # at their stored value, and subnormal-tiny fields
            # at their EXACT value: reading raw=1e-330 as zero
            # skipped the ratio check and a forged 50-lot
            # min-override read ok.  Adjusted past +-400 is a
            # shape size_for_risk cannot emit (and a Fraction
            # denominator bomb), never honest evidence.
            if isinstance(v, bool) \
                    or not isinstance(v, (Decimal, int)):
                raise ValueError("forged sizing field")  # noqa: TRY004
            if isinstance(v, int):
                if int.__int__(v).bit_length() > 4096:
                    raise ValueError("forged sizing field")
                return Fraction(int.__int__(v))
            if not v.is_finite() \
                    or len(Decimal.as_tuple(v).digits) > 64 \
                    or (v != 0 and not -400 <= v.adjusted()
                        <= 308):
                raise ValueError("forged sizing field")
            return Fraction(Decimal(Decimal.__str__(v)))
        try:
            lots = _f(self.lots)
            raw = _f(self.raw_lots)
            risk = _f(self.risk_money)
            realized = _f(self.realized_risk)
            drag = _f(self.drag)
        except ValueError:
            return False
        # Raw/lots coherence (size8a): quantization floors DOWN,
        # so lots > raw is possible ONLY on the min floor, and
        # that floor's realized risk always exceeds the
        # authorization.  A forged ok with lots=50 over raw=0.01
        # (or an override claim over raw=100) read ok before.
        # Realized/risk carries prec-60 arithmetic rounding
        # (~1e-58 honest), never a material excess.
        _tol = Fraction(1, 10 ** 50)
        if self.min_override:
            coherent = raw < lots \
                and realized >= risk * (1 - _tol)
        else:
            coherent = lots <= raw \
                and realized <= risk * (1 + _tol)
        # Drag coherence exact to the same rounding (size11a):
        # prec-60 recomputation under a caller-armed trap
        # context raised instead of reading not-ok.
        drag_ok = abs(drag - (risk - realized)) \
            <= max(risk, realized) * _tol \
            + Fraction(1, 10 ** 320)
        # Ratio coherence on the min floor (size10a):
        # realized/risk and lots/raw are the same risk-per-lot
        # ratio, so the cross products agree to arithmetic
        # rounding (~1e-58 honest).  A forged min-override
        # claiming 50 lots over raw 0.01 at only 500x realized
        # risk contradicts its own geometry.  Scoped to the
        # floor: non-override stored-value results (size9a)
        # may carry realized below risk at lots == raw.
        ratio_ok = True
        if self.min_override:
            if raw <= 0:
                ratio_ok = False
            else:
                lhs = realized * raw
                rhs = risk * lots
                ratio_ok = abs(lhs - rhs) \
                    <= max(lhs, rhs) / 10 ** 40
        return (Fraction(_VOL_MIN_FLOOR) <= lots
                <= Fraction(_VOL_CEIL) and raw >= 0
                and 0 < risk <= Fraction(_MONEY_MAX)
                and realized > 0
                and drag_ok and coherent and ratio_ok)

    @property
    def estimated_stop_exposure(self) -> Decimal:
        """Alias for realized_risk under its honest name: the
        exposure at the stop if the trade is placed at these lots.
        Final loss can exceed it (gaps/slippage).  Stored value
        only (size9a): a Decimal subclass lying in __float__
        journaled a fabricated exposure through float() here."""
        value = self.realized_risk
        if isinstance(value, Decimal) and value.is_finite() \
                and len(Decimal.as_tuple(value).digits) <= 128:
            return Decimal(Decimal.__str__(value))
        # Forged field types refuse (size10a), never parse:
        # a string/float exposure is not stored evidence.
        raise ValueError("forged sizing field")


def _size_arith(risk_money, stop_distance, tick_size,
                tick_value, cons, open_vol) -> SizingResult:
    # Arithmetic at 60-digit precision (size9a): the default
    # 28-digit context rounded realized risk / drag at the
    # boundary, so an honest result could read realized >
    # risk (or drag != risk - realized) and fail its own ok.
    zero = Decimal(0)
    ticks = stop_distance / tick_size
    risk_per_lot = ticks * tick_value
    # Arithmetic past float range declines, never crashes/emits
    # (size4d): each input is float-bounded, but their products/
    # ratios are not — risk_per_lot=1e939 made quantize_down's
    # D(raw) raise uncaught, and a min-floor realized risk past
    # float range would journal as inf.  Degenerate broker spec,
    # not a sizing choice; min-lot doctrine governs sane specs.
    # Only the top end refuses: a subnormal-tiny raw/risk_per_lot
    # floats to 0.0 (finite evidence) and the min floor still
    # trades — tiny balance doctrine is not degenerate-spec.
    _float_max = Decimal("1.7976931348623157e308")
    raw = risk_money / risk_per_lot
    if risk_per_lot.copy_abs() > _float_max \
            or raw.copy_abs() > _float_max:
        return SizingResult("decline_nonpositive", None, zero,
                            risk_money, zero, risk_money)
    lots = quantize_down(min(raw, cons.max_volume), cons.step)
    if cons.limit is not None and cons.limit > 0:
        allowed = cons.limit - open_vol
        if lots > allowed:
            lots = quantize_down(allowed, cons.step) \
                if allowed > 0 else zero
            if lots < cons.min_volume:
                realized = lots * risk_per_lot
                if realized.copy_abs() > _float_max:
                    realized = zero
                return SizingResult("decline_volume_limit", None, raw,
                                    risk_money, realized,
                                    risk_money - realized)
    # The tradable minimum is the smallest STEP MULTIPLE at or
    # above volume_min: when step > min (min 0.01, step 0.05) the
    # raw minimum itself is not a size the broker accepts, and a
    # raw size between min and step quantizes to zero — the floor
    # must land on the step, never emit a non-step lot count.
    eff_min = quantize_down(cons.min_volume, cons.step)
    if eff_min < cons.min_volume:
        eff_min += cons.step
    # The floor itself must fit the broker ceilings: min 0.01 /
    # max 0.03 / step 0.05 floored UP to 0.05 past VOLUME_MAX, and
    # min 0.015 / step 0.01 / limit 0.019 floored to 0.02 past
    # VOLUME_LIMIT (exec3 lane).  A minimum the broker ceilings
    # cannot fit is a broker constraint — decline, never emit.
    if eff_min > cons.max_volume:
        return SizingResult("decline_nonpositive", None, raw,
                            risk_money, zero, risk_money)
    if cons.limit is not None and cons.limit > 0 \
            and eff_min > cons.limit - open_vol:
        return SizingResult("decline_volume_limit", None, raw,
                            risk_money, zero, risk_money)
    if lots < eff_min:
        # Min floor (2026-10-24 ruling): trade the minimum, flag it.
        realized = eff_min * risk_per_lot
        if realized.copy_abs() > _float_max:
            # Minimum's own exposure unrepresentable (degenerate
            # spec): decline, never emit inf evidence (size4d).
            return SizingResult("decline_nonpositive", None, raw,
                                risk_money, zero, risk_money)
        return SizingResult("ok", eff_min, raw, risk_money,
                            realized, risk_money - realized, True)
    realized = lots * risk_per_lot
    return SizingResult("ok", lots, raw, risk_money, realized,
                        risk_money - realized)



def size_for_risk(risk_money, stop_distance, spec, *,
                  constraints: VolumeConstraints | None = None,
                  open_volume=Decimal(0)) -> SizingResult:
    """Lots for one layer: risk_money / (stop ticks * tick value),
    step-quantized down, limit- and min-checked.

    ``spec`` is live/risk.py's SymbolSpec (floats) — converted via
    D() at the boundary; all arithmetic after that is Decimal.

    Below-minimum rule (owner ruling 2026-10-24): when the
    step-quantized size falls below the broker minimum, the result
    is sized AT the minimum with ``min_override=True`` — the
    engine trades, never abandons.  The caller journals the flag
    and the estimated stop exposure on every such record.
    """
    zero = Decimal(0)
    try:
        # Caller scalars snapshotted BEFORE any spec/constraints
        # getter runs (size8a): open_volume was read after the
        # tick getters, and a tick_value property that erased
        # the caller's open-volume cell sized 10 lots into
        # 0.01 of VOLUME_LIMIT headroom.
        risk_money = D(risk_money)
        stop_distance = D(stop_distance)
        open_vol = D(open_volume)
        # Supplied-but-falsy constraints (0/""/[]/False) are junk,
        # not "use the spec": the old `or` silently dropped a
        # supplied ceiling and sized at VOLUME_MAX (size4d).
        # ONE combined two-pass snapshot (size11a): constraints
        # and tick fields were snapshotted in separate groups,
        # so a tick getter shrinking volume_max (or mutating
        # the supplied constraints) after the constraints pass
        # sized past the ceiling every later reader sees.  The
        # whole (constraints, tick) tuple must repeat.
        def _read_all():
            if constraints is None:
                cons_t = (
                    _read_twice(lambda: spec.volume_min),
                    _read_twice(lambda: spec.volume_max),
                    _read_twice(lambda: spec.volume_step),
                    None)
            else:
                cons_t = (
                    _read_twice(lambda: constraints.min_volume),
                    _read_twice(lambda: constraints.max_volume),
                    _read_twice(lambda: constraints.step),
                    _read_twice_opt(lambda: constraints.limit))
            tick_t = (_read_twice(lambda: spec.tick_size),
                      _read_twice(lambda: spec.tick_value))
            return cons_t, tick_t
        (_min, _max, _step, _lim), (tick_size, tick_value) = \
            _snapshot_twice(_read_all)
        cons = VolumeConstraints(_min, _max, _step, _lim)
        # Dissenting stored twins (size11a): synonym/plural/
        # compound/encoded spec fields, leverage/margin/
        # currency/contract twins, and stored exact fields a
        # getter mutated after the snapshot.
        _stored = _stored_items(spec)
        if _stored is None:
            raise ValueError("foreign spec shape")
        # Supplied constraints legitimately override the spec's
        # volume fields: spec twins dissent against the spec's
        # OWN exact fields, not the caller's override.
        def _spec_vol(name, fallback):
            if constraints is not None and name in _stored:
                return D(_stored[name])
            return fallback
        _pairwise = _twin_scan(spec, {
            "tick_size": tick_size, "tick_value": tick_value,
            "volume_min": _spec_vol("volume_min", _min),
            "volume_max": _spec_vol("volume_max", _max),
            "volume_step": _spec_vol("volume_step", _step),
            "limit": _lim,
            "leverage": None, "margin": None,
            "contract_size": None, "currency_profit": None,
            "currency_margin": None, "currency_base": None,
            "account_currency": None},
            {"tick_size", "tick_value", "volume_min",
             "volume_max", "volume_step"})
        if _pairwise is None:
            raise ValueError("dissenting spec twin")
        if constraints is not None and _twin_scan(constraints, {
                "min_volume": _min, "max_volume": _max,
                "step": _step, "limit": _lim},
                {"min_volume", "max_volume", "step",
                 "limit"}) is None:
            raise ValueError("dissenting constraints twin")
        # Point/digits unit coherence (size11a): tick_size
        # below the broker point, not a point multiple, or a
        # point that is not 10^-digits is a corrupt spec every
        # spread/points reader misprices.
        _point = None
        if "point" in _stored:
            _point = D(_stored["point"])
            if _point <= 0 or _point > tick_size or (
                    Fraction(tick_size) / Fraction(_point)
                    ).denominator != 1:
                raise ValueError("point/tick incoherence")
        if "digits" in _stored:
            _digits = _stored["digits"]
            if isinstance(_digits, bool) \
                    or not isinstance(_digits, int) \
                    or not 0 <= int.__int__(_digits) <= 8:
                raise ValueError("digits incoherence")
            _expected = Decimal(
                (0, (1,), -int.__int__(_digits)))
            if _point is not None:
                if _point != _expected:
                    raise ValueError("point/digits incoherence")
            elif (Fraction(tick_size)
                  / Fraction(_expected)).denominator != 1:
                raise ValueError("digits/tick incoherence")
        # Contract scale (size11a): same-currency contract
        # size fixes tick_value = tick_size x contract_size
        # (XAUUSD 0.01 x 100oz = $1); a dissenting scale is a
        # unit error another reader sizes 1000x from.
        _contract = _pairwise.get("contract_size")
        if _contract is not None and _pairwise.get(
                "currency_profit") is not None and _pairwise.get(
                "currency_profit") == _pairwise.get(
                "account_currency"):
            _scale = Fraction(tick_size) * Fraction(_contract)
            if abs(Fraction(tick_value) - _scale) \
                    > Fraction(tick_value) / 10 ** 9:
                raise ValueError("contract scale incoherence")
    except Exception:  # noqa: BLE001 - unreadable input declines
        return SizingResult("decline_nonpositive", None, zero,
                            zero, zero, zero)
    # Degenerate broker constraints decline, never emit: min > max
    # previously floored UP past VOLUME_MAX (60 lots on a 50 cap),
    # inf risk sized at the cap, inf stop floored to the minimum
    # with infinite realized risk (sizing lane 2026-12-13).
    # Sub-tick stop (size5a): a stop distance below one price
    # tick is unrepresentable geometry — $20 over a 0.001 stop
    # (tick 0.01) sized VOLUME_MAX while spread alone exceeds
    # the stop many times over.  Decline, never mint max lots
    # from an epsilon denominator.  Exactly one tick still sizes.
    if risk_money <= 0 or risk_money > _MONEY_MAX \
            or stop_distance < tick_size \
            or stop_distance > _MONEY_MAX \
            or not _tick_ok(tick_size, tick_value) \
            or cons.min_volume < _VOL_MIN_FLOOR \
            or cons.max_volume < cons.min_volume \
            or cons.max_volume > _VOL_CEIL \
            or cons.step < _VOL_MIN_FLOOR \
            or cons.step > _VOL_CEIL \
            or (cons.limit is not None
                and not 0 <= cons.limit <= _VOL_CEIL) \
            or not 0 <= open_vol <= _VOL_CEIL:
        return SizingResult("decline_nonpositive", None, zero,
                            risk_money, zero, zero)
    with _arith_context():
        return _size_arith(risk_money, stop_distance, tick_size,
                           tick_value, cons, open_vol)


# Leet fold, mirroring the tick book's _canon (exec9c/size9a):
# "r_n3t" / "w1n" / "alert1d" respelled verdict fields past the
# twin check while the tick book already folded them.
_LEET = {"0": "o", "1": "i", "3": "e", "4": "a", "5": "s",
         "7": "t", "8": "b", "@": "a", "$": "s"}

# Extra homoglyphs for verdict words only (size9a): Greek iota /
# omega / epsilon / tau / upsilon and Armenian lookalikes in a
# field name are a respelling, never a distinct field.  The pool
# identity table stays the tick book's exact mirror.
_ROW_CONFUSABLES = {
    "\u03b9": "i", "\u03c9": "w", "\u03b5": "e", "\u03c4": "t",
    "\u03c5": "u", "\u03bd": "n", "\u0578": "n", "\u0585": "o",
    "\u0565": "e", "\u0561": "a", "\u056b": "i", "\u056c": "l",
    "\u0574": "m", "\u0575": "y", "\u057c": "r", "\u057d": "u",
    "\u057f": "t",
    # Size10b: Cyrillic/Greek lookalikes for the remaining
    # verdict letters ("resul\u0442", "\u0448in") canon'd past
    # the twin check.
    "\u0442": "t", "\u0448": "w", "\u0449": "w", "\u043f": "n",
    "\u0433": "r", "\u044d": "e", "\u043b": "l", "\u03c1": "p",
    "\u03bc": "u", "\u03ba": "k", "\u03b2": "b", "\u03bb": "l",
    # Size11b: small-capital letters carry no NFKD
    # decomposition, so a small-caps respelling of a verdict
    # field/word/identity canon'd past every check.
    "\u1d00": "a", "\u0299": "b", "\u1d04": "c", "\u1d05": "d",
    "\u1d07": "e", "\ua730": "f", "\u0262": "g", "\u029c": "h",
    "\u026a": "i", "\u1d0a": "j", "\u1d0b": "k", "\u029f": "l",
    "\u1d0d": "m", "\u0274": "n", "\u1d0f": "o", "\u1d18": "p",
    "\ua7af": "q", "\u0280": "r", "\ua731": "s", "\u1d1b": "t",
    "\u1d1c": "u", "\u1d20": "v", "\u1d21": "w", "\u028f": "y",
    "\u1d22": "z",
}


def _fold_letter_dress(text: str) -> str:
    """Small-caps / squared / regional-indicator letters to
    plain ASCII (size11b): none of these decompose under
    NFKD, so they respelled verdicts and identities past the
    canon while reading as the same word."""
    out = []
    for ch in text:
        code = ord(ch)
        if 0x1F130 <= code <= 0x1F149:      # squared capitals
            out.append(chr(ord("a") + code - 0x1F130))
        elif 0x1F170 <= code <= 0x1F189:    # negative squared
            out.append(chr(ord("a") + code - 0x1F170))
        elif 0x1F1E6 <= code <= 0x1F1FF:    # regional indicators
            out.append(chr(ord("a") + code - 0x1F1E6))
        else:
            out.append(_ROW_CONFUSABLES.get(ch, ch))
    return "".join(out)


def _leet_fold(text: str) -> str:
    # Word-position leet only, fixpoint (tick _canon shape), so
    # numeric identities keep their digits and the fold is
    # idempotent.
    for _pass in range(4):
        folded = []
        for i, c in enumerate(text):
            if c in _LEET:
                prev = text[i - 1] if i else ""
                nxt = text[i + 1] if i + 1 < len(text) else ""
                if (prev.isalpha() and not nxt.isdigit()) or \
                        (nxt.isalpha() and not (
                            prev.isalpha() or prev.isdigit())):
                    c = _LEET[c]
            folded.append(c)
        if "".join(folded) == text:
            break
        text = "".join(folded)
    return text


def _canon_row_key(key) -> str:
    if not isinstance(key, str):
        return ""
    # NFKD, not NFKC (size10b): precomposed/combining accents
    # ("r\u0301_net", "\u0155_net") composed under NFKC into a
    # letter the fold never stripped; decomposition exposes
    # the Mn mark to the filter below.
    text = _fold_letter_dress(
        unicodedata.normalize("NFKD", str.__str__(key)))
    # Homoglyph fold (size8a): Cyrillic/Greek lookalikes in a
    # verdict key ("w\u0456n") canon'd to a non-ASCII string
    # that matched nothing.  _KEY_CONFUSABLES is the pool's
    # fold table, resolved at call time.  Leet + i/l fold
    # (size9a) mirror the tick book: "w1n" and "win" are one
    # verdict word ("wln"), never two.
    text = _leet_fold(text)
    return "".join(
        _ROW_CONFUSABLES.get(
            ch, _KEY_CONFUSABLES.get(ch, ch))
        for ch in text.casefold()
        if ch.isalnum()
        and unicodedata.category(ch) not in ("Cf", "Mn", "Me")
    ).replace("i", "l")


_SECRET_KEY_PREFIXES = (
    "sk_live_", "sk_test_", "pk_live_", "pk_test_", "rk_live_",
    "ghp_", "gho_", "ghu_", "ghs_", "ghr_", "github_pat_",
    "xoxb_", "xoxa_", "xoxp_", "xoxr_", "xoxs_", "glpat_",
    "hf_", "npm_", "aiza")
_SECRET_KEY_WORDS = ("token", "secret", "password", "passwd",
                     "apikey", "api_key", "privatekey",
                     "credential", "authorization", "bearer")


def _cacheable_key(text: str) -> bool:
    """Identifier-shaped AND not secret-shaped (size11b): an
    identifier-dress credential (sk_live_..., ghp_..., an
    AKIA... access key, api_token_...) matched the honest
    field-name shape and was retained in the canon cache as a
    process-lifetime copy.  Honest field/result words are
    short and carry none of these shapes."""
    if len(text) > 32 or not re.fullmatch(
            r"[A-Za-z][A-Za-z0-9_]{0,63}", text):
        return False
    low = text.casefold()
    if low.startswith(_SECRET_KEY_PREFIXES):
        return False
    if re.match(r"(?:AKIA|ASIA)[0-9A-Z]{16}$", text):
        return False
    return not any(word in low for word in _SECRET_KEY_WORDS)


def _canon_variants(key) -> set:
    """Canon of a key/result plus its encoded respellings
    (size9a): percent-, HTML-entity-, unicode-escape-, base64-,
    hex- and ROT13-encoded verdict words ("r%5fnet",
    "cl9uZXQ=", "725f6e6574", "e_arg") evaded the twin check
    while naming the same field.  Bounded: keys are already
    length-capped by the caller.

    perf19c: rows repeat the same ~11 field names forever, and
    the decode/fold scan was ~90% of kelly_fraction.  The scan
    is a pure function of the stored string, so exact-str keys
    ride a bounded cache and return a fresh copy of the cached
    frozenset (callers may mutate their set; the cached one
    never escapes).  Str subclasses bypass the cache entirely
    — their stored value is read exactly as before, never
    keyed or retained.  Size10b: only identifier-shaped keys
    (the honest field-name shape) are retained; a secret-
    shaped key ("token=...", "sk-...") computed uncached
    instead of sitting in the process cache as a retained
    copy of a credential-shaped string."""
    if type(key) is str and _cacheable_key(key):
        return set(_canon_variants_exact(key))
    if not isinstance(key, str):
        return set()
    return _canon_variants_uncached(str.__str__(key))


@functools.lru_cache(maxsize=8192)
def _canon_variants_exact(text: str) -> frozenset:
    return frozenset(_canon_variants_uncached(text))


def _decode_once(text: str, *, rot13: bool) -> list:
    decoded = [urllib.parse.unquote(text), html.unescape(text)]
    if rot13:
        decoded.append(codecs.decode(text, "rot_13"))
    if "\\u" in text or "\\x" in text:
        try:
            decoded.append(
                text.encode("ascii", "ignore")
                .decode("unicode_escape"))
        except (UnicodeDecodeError, ValueError):
            pass
    if re.search(r"=[0-9A-Fa-f]{2}", text):
        # Quoted-printable respelling ("r=5Fnet", size10b).
        decoded.append(re.sub(
            r"=([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1), 16)), text))
    stripped = text.strip()
    hexed = re.sub(r"[:\- ]", "", stripped)
    if hexed[:2].lower() == "0x":
        hexed = hexed[2:]
    if re.fullmatch(r"[0-9a-fA-F]{4,}", hexed) \
            and len(hexed) % 2 == 0:
        try:
            decoded.append(bytes.fromhex(hexed).decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            pass
    if re.fullmatch(r"[A-Za-z0-9+/=_-]{4,}", stripped):
        padded = stripped + "=" * (-len(stripped) % 4)
        for alt in (None, b"-_"):
            try:
                decoded.append(
                    base64.b64decode(padded, altchars=alt,
                                     validate=False)
                    .decode("ascii"))
            except (ValueError, UnicodeDecodeError):
                pass
    if re.fullmatch(r"[A-Za-z2-7]{8,}={0,6}", stripped):
        # Lowercase / unpadded base32 too (size11b): the same
        # alert identity in lowercase base32 minted a second
        # trade past the uppercase-only decode.
        body = stripped.rstrip("=").upper()
        if len(body) % 8 in (0, 2, 4, 5, 7):
            try:
                decoded.append(base64.b32decode(
                    body + "=" * (-len(body) % 8)).decode("ascii"))
            except (ValueError, UnicodeDecodeError):
                pass
    return decoded


def _decoded_variants(text: str, *, rot13: bool = True) -> set:
    """Text plus its encoded respellings, decoded iteratively
    (size10b): a double-encoded verdict ("r%255fnet", base64
    of base64) named the same field past the single-pass
    decode.  Bounded BFS: 5 rounds, 64 candidates, each
    within the caller's 128-char cap."""
    seen = {text}
    frontier = [text]
    for _round in range(5):
        nxt = []
        for cand in frontier:
            for dec in _decode_once(cand, rot13=rot13):
                if dec and dec not in seen and len(dec) <= 128:
                    seen.add(dec)
                    nxt.append(dec)
                    if len(seen) >= 64:
                        return seen
        if not nxt:
            break
        frontier = nxt
    return seen


def _canon_variants_uncached(text: str) -> set:
    return {_canon_row_key(cand)
            for cand in _decoded_variants(text)}


# Verdict field canons under _canon_row_key (win -> "wln",
# alert_id -> "alertld" after the i/l fold).  Size10b: synonym
# verdict fields beside the honest ones are the same second
# verdict in another reader's vocabulary — pnl / r_multiple /
# outcome / is_win contradicted r_net unchecked while the
# exact-field twins were skipped.  Honest PerformanceBook rows
# carry none of these names.
_VERDICT_KEYS = frozenset(
    {"rnet", "wln", "result", "pnlmoney", "alertld",
     "pnl", "netpnl", "pnlusd", "reallzedpnl", "rmultlple",
     "outcome", "verdlct", "lswln", "wlnloss", "proflt",
     # Size11b synonyms: net_r / profit_loss / is_winner /
     # realised_pnl / return_r beside r_net contradicted it
     # unchecked while the size10b synonym set was skipped.
     "netr", "grossr", "r", "returnr", "return", "profltlloss", "pl", "netproflt", "reallsedpnl", "pnlnet",
     "closedpnl", "tradepnl", "exltpnl", "rvalue", "multlple",
     "lswlnner", "wlnner", "profltable", "success", "galn",
     "dlrectlon", "reason", "closereason", "exlt", "loss",
     "exltverdlct"})
# Compound verdict parts (size11b): trade_result / result_code
# / win_rate / net_gain name the same second verdict as a
# component; honest keys (hold_bars, direction, score) carry
# none of these parts.
_VERDICT_PARTS = frozenset(
    {"rnet", "wln", "result", "pnl", "pnlmoney", "alertld",
     "outcome", "verdlct", "proflt", "loss", "galn", "success",
     "reason", "wlnner", "return", "multlple"})
# Identity fields besides alert_id (size11b): one ticket /
# order / trade / position replayed under fresh alert_ids is
# one closed trade, however the field name is dressed.
_IDENTITY_KEYS = {
    "tlcket": "ticket", "orderld": "order_id",
    "tradeld": "trade_id", "posltlonld": "position_id",
    "dealld": "deal_id", "executlonld": "execution_id",
    "flllld": "fill_id", "closeld": "close_id"}
# Population labels (size11b): rows disagreeing on any of
# these are two populations pooled into one Kelly — the live
# caller filters playbook only, so paper/demo/backtest or
# another currency/symbol pooled unchecked.
_LABEL_KEYS = {
    "playbook": "playbook", "phase": "phase", "mode": "mode",
    "source": "source", "currency": "currency", "ccy": "currency",
    "symbol": "symbol", "palr": "symbol"}
# Timestamp fields (size11b): a future-dated close is forged
# evidence, never a trade that already happened.
_TS_KEYS = frozenset(
    {"ts", "tlmestamp", "closedat", "closeltme", "exlttlme",
     "opentlme", "closedts", "exltts", "date", "closeddate"})
_RESULT_WIN = frozenset(
    {"wln", "wlnner", "proflt", "tp", "takeproflt",
     "won", "wlns", "w", "posltlve", "tphlt", "targethlt",
     # Size11b verdict words.
     "profltable", "success", "successful", "green", "galn",
     "galned", "banked", "earned", "vlctory", "target"})
_RESULT_LOSS = frozenset(
    {"loss", "loser", "sl", "stoploss", "lost", "lose",
     "losses", "losers", "l", "negatlve", "slhlt",
     "stoppedout", "lossmaklng",
     "unprofltable", "fallure", "falled", "red", "stopped",
     "llquldated"})
_RESULT_FLAT = frozenset(
    {"breakeven", "be", "flat", "scratch",
     "push", "draw", "tle", "even", "neutral", "zero"})


def _plural_variants(canon: str) -> set:
    # results/outcomes/losses (size11b): the plural of a
    # verdict field is the same field, whether the stem
    # ends in e (outcome+s) or not (loss+es).
    out = {canon, canon.rstrip("0123456789")}
    if canon.endswith("es") and len(canon) > 3:
        out.add(canon[:-2])
    if canon.endswith("s") and len(canon) > 2:
        out.add(canon[:-1])
    return out


def _compound_parts(text: str) -> set:
    """Canon of each separator/camelCase component of a
    field name or verdict word (size11b): closed_win,
    in profit, hit_tp, tradeResult all carry their verdict
    as a part the whole-string canon never matched."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    parts = set()
    for raw in re.split(r"[^A-Za-z0-9]+", spaced):
        # Single letters are whole-word verdicts only: a
        # base64-decode junk part "l" read as a loss class
        # inside "profitable" (size11b).
        if len(raw) >= 2:
            parts.add(_canon_row_key(raw.rstrip("0123456789")))
    return parts


def _key_class_uncached(text: str) -> tuple:
    """(verdict_twin, identity_field, label_field, is_ts) for
    one stored row key.  Exact honest spellings are judged by
    the caller; this classifies every other dress."""
    variants = _canon_variants(text)
    identity = label = None
    is_ts = False
    twin = False
    for canon in variants:
        forms = _plural_variants(canon)
        if forms & _VERDICT_KEYS:
            twin = True
        if identity is None:
            for form in forms:
                identity = _IDENTITY_KEYS.get(form)
                if identity is not None:
                    break
        if label is None:
            for form in forms:
                label = _LABEL_KEYS.get(form)
                if label is not None:
                    break
        if forms & _TS_KEYS:
            is_ts = True
    if not twin:
        for cand in _decoded_variants(text):
            if _compound_parts(cand) & _VERDICT_PARTS:
                twin = True
                break
    return (twin, identity, label, is_ts)


_KEY_CLASS_CACHE: dict = {}


def _key_class(text: str) -> tuple:
    # Cache lookup first (size11b perf): the secret-shaped
    # admission scan per key cost more than the classification
    # it guarded.  A lookup retains nothing; only cacheable
    # (non-secret-shaped) keys are ever stored, same admission
    # as the canon cache.
    hit = _KEY_CLASS_CACHE.get(text)
    if hit is not None:
        return hit
    out = _key_class_uncached(text)
    if _cacheable_key(text):
        if len(_KEY_CLASS_CACHE) >= 8192:
            _KEY_CLASS_CACHE.clear()
        _KEY_CLASS_CACHE[text] = out
    return out


_WORD_CLASS_CACHE: dict = {}


def _word_classes(text: str) -> set:
    """Verdict classes (win/loss/flat) a result/reason word
    claims, whole-string and per compound part (size11b).
    Honest words repeat every row, so cacheable words ride a
    lookup-first cache; secret-shaped words never retain."""
    hit = _WORD_CLASS_CACHE.get(text)
    if hit is not None:
        return hit
    classes = set()
    canons = set(_canon_variants(text))
    for cand in _decoded_variants(text):
        canons |= _compound_parts(cand)
    if canons & _RESULT_WIN:
        classes.add("win")
    if canons & _RESULT_LOSS:
        classes.add("loss")
    if canons & _RESULT_FLAT:
        classes.add("flat")
    frozen = frozenset(classes)
    if _cacheable_key(text):
        if len(_WORD_CLASS_CACHE) >= 8192:
            _WORD_CLASS_CACHE.clear()
        _WORD_CLASS_CACHE[text] = frozen
    return frozen


def _stored_nonzero(v) -> bool:
    """Exact stored value is nonzero (size11b): distinguishes
    honest breakeven zero from a Decimal/Fraction magnitude
    whose sign underflowed to float 0.0."""
    if isinstance(v, Decimal):
        return any(Decimal.as_tuple(v).digits)
    if type(v) is Fraction:
        return v.numerator != 0
    if isinstance(v, int) and not isinstance(v, bool):
        return int.__int__(v) != 0
    if isinstance(v, float):
        return float.__float__(v) != 0
    return False


def _identity_keys(val) -> set:
    """Dedupe keys for one trade-identity value in any dress
    (size8a/9a/10b/11b): encoded, small-caps and numeric
    respellings of one identity are one trade.  Unknown/empty
    identity claims nothing; junk raises into the row skip."""
    keys = set()
    if val is None or (isinstance(val, str)
                       and str.__str__(val) == ""):
        return keys
    if isinstance(val, str):
        text = str.__str__(val)
        if len(text) > 512:
            raise TypeError("identity too long")
        # Separator-only identity folds empty and raises in
        # _layer_key (size9a): junk, never a dedupe-free pass.
        keys.add(_layer_key(text))
        keys.add(_layer_key(_fold_letter_dress(text)))
        # Encoded identity (size10b/11b): one alert in rotating
        # percent/base64/base32/entity dress minted n distinct
        # trades.  ROT13 excluded — a ciphered id is a
        # plausible distinct identity, an encoded one is the
        # same identity transported.
        if len(text) <= 128:
            for cand in _decoded_variants(text, rot13=False):
                for form in (cand, _fold_letter_dress(cand)):
                    try:
                        key = _layer_key(form)
                    except ValueError:
                        key = ""
                    if key:
                        keys.add(key)
        return keys
    if isinstance(val, bool):
        raise TypeError("identity unreadable")
    # Numeric dress (size9a): Decimal/Fraction/float-subclass/
    # numpy ids evaded the dedupe entirely.  D() reads the
    # stored value; junk types raise there.
    dec = D(val)
    with localcontext() as ctx:
        ctx.prec = 60
        norm = dec.normalize()
    keys.add(_layer_key(format(norm, "f")))
    return keys


def _ts_future(val) -> bool:
    """A timestamp field claims a close in the future
    (size11b).  Epoch seconds/ms/us/ns by magnitude, ISO
    year, or an exact date/datetime; unreadable claims raise
    into the row skip.  One day of clock skew is honest."""
    if isinstance(val, bool) or val is None:
        raise TypeError("timestamp unreadable")
    if isinstance(val, str):
        text = str.__str__(val).strip()
        match = re.match(r"(\d{4})-\d{2}-\d{2}", text)
        if match:
            return int(match.group(1)) \
                > time.gmtime().tm_year + 1
        if re.fullmatch(r"[+-]?[0-9]+(\.[0-9]+)?", text):
            val = float(text)
        else:
            raise TypeError("timestamp unreadable")
    if type(val).__module__ == "datetime" \
            and type(val).__name__ in ("date", "datetime"):
        return val.year > time.gmtime().tm_year + 1
    epoch = _plain_float(val)
    if epoch is None:
        raise TypeError("timestamp unreadable")
    while abs(epoch) > 1e11:  # ms/us/ns dress
        epoch /= 1000.0
    return epoch > time.time() + 86400


def kelly_fraction(rows, *, min_n: int = 20, floor: float = 0.005,
                   cap: float, cold_start: float = 0.01,
                   kelly_mult: float = 0.25) -> dict:
    """Quarter-Kelly risk fraction from the journal's closed trades.

    Owner refinement 2026-12-07: the flat 1% rule is replaced by a
    DYNAMIC fraction — Kelly-style, scaling with balance through
    risk_money = f x equity.  ``rows`` is the sleeve's OWN closed-
    trade population (PerformanceBook rows: dicts with ``r_net``,
    the trade's net R multiple) — never the raw book, never another
    population's numbers (state_machine.py's Kelly warning).  p is
    the win rate, b the payoff ratio (avg win R / avg loss R);
    f* = p - q/b is the full Kelly fraction, and the live fraction
    is quarter-Kelly (0.25 x f*, the repo's standing precedent:
    full Kelly is "mathematically optimal, practically insane").

    - Fewer than ``min_n`` closed trades: ``cold_start`` — one win
      proves nothing, so a fresh account trades at the conservative
      cold-start fraction and earns its growth.
    - Clamped to [``floor``, ``cap``]: on negative edge the fraction
      falls to the floor, never to zero — the halt invariants (15%
      drawdown, 6 consecutive losses), not the sizer, decide when
      to stop.
    - Pure function: no journal, no runner, no config — the caller
      supplies the rows and the cap (``cfg.risk_pct``).
    """
    # Unusable rows (missing/None/non-numeric/non-finite r_net)
    # are skipped and counted, never raised on: a journal row the
    # sizer cannot read must not crash the order path, and must
    # not silently dilute the population either.
    # Degenerate parameters sanitize to the documented defaults,
    # never propagate: cold_start=inf/NaN previously returned an
    # infinite/NaN fraction straight into risk_money, floor=NaN
    # poisoned the clamp, kelly_mult=inf floored a positive edge
    # (sizing lane 2026-12-13).  The cap always binds, cold start
    # included; floor above cap yields to the cap.
    def _param(v, default, *, ceil=False, floor_=False):
        # Stored value only (size6a): float(v) dispatched to a
        # lying __float__ — cap stored 0.02 claiming 1.0 lifted
        # Kelly to 25%.  Strings/arbitrary objects are degenerate
        # parameters and sanitize to the documented default.
        out = _plain_float(v)
        if out is None:
            return default
        # Exact hair (size11b): a Decimal/Fraction cap a hair
        # BELOW its float rounding sized past the exact ceiling
        # the caller granted (and a floor a hair above rounded
        # under its minimum).  Ceilings round down to the exact
        # value, floors round up — one ulp always suffices, as
        # out is the nearest float to the stored value.
        exact = None
        if isinstance(v, Decimal):
            exact = Fraction(Decimal(Decimal.__str__(v)))
        elif type(v) is Fraction:
            exact = v
        elif isinstance(v, int):
            exact = Fraction(int.__int__(v))
        if exact is not None:
            if ceil and Fraction(out) > exact:
                out = math.nextafter(out, -math.inf)
            elif floor_ and Fraction(out) < exact:
                out = math.nextafter(out, math.inf)
        return out
    floor = _param(floor, 0.005, floor_=True)
    if floor <= 0:
        # floor=0 sized to exactly zero on negative edge / cold
        # start, contradicting "never to zero" (size4d).
        floor = 0.005
    # Junk/nonpositive cap fails TIGHT to the documented
    # 0.005 floor default (size10b), never to a supplied high
    # floor: cap="junk" with floor=0.019 sized at 0.019, a
    # ceiling no caller ever granted.
    cap = _param(cap, 0.005, ceil=True)
    if cap <= 0:
        cap = 0.005
    cap = min(cap, 1.0)
    floor = min(floor, cap)
    cold_start = min(
        max(_param(cold_start, 0.01, ceil=True), floor), cap)
    kelly_mult = _param(kelly_mult, 0.25, ceil=True)
    if kelly_mult <= 0:
        kelly_mult = 0.25
    kelly_mult = min(kelly_mult, 1.0)
    if isinstance(min_n, bool) or not isinstance(min_n, int):
        min_n = 20
    else:
        min_n = int.__int__(min_n)  # stored, not __int__ claim
        if min_n < 1:
            min_n = 20
    usable = []
    skipped = 0
    broken = False
    # Snapshot a list/tuple population before reading any row
    # (size7a aliasing): a row value whose read appended forged
    # wins to the caller's list had them counted as journal
    # evidence.  Stored-storage iteration, never a subclass
    # __iter__/__len__ claim.
    if isinstance(rows, (list, tuple)):
        _len = list.__len__(rows) if isinstance(rows, list) \
            else tuple.__len__(rows)
        if _len > _KELLY_ROW_CAP:
            return {"fraction": float(cold_start), "n": 0,
                    "win_rate": None, "payoff": None,
                    "full_kelly": None, "source": "cold_start",
                    "skipped": _len}
        _iter = list.__iter__(rows) if isinstance(rows, list) \
            else tuple.__iter__(rows)
        rows = list(_iter)
    try:
        iterator = iter(rows) if rows is not None else iter(())
    except Exception:  # noqa: BLE001 - hostile __iter__: cold start
        iterator = iter(())  # non-iterable rows: cold start (risk4)
        skipped += 1
        broken = rows is not None
    _seen = 0
    _seen_identities = set()
    _population = {}
    _keys_scanned = 0

    class _StopScan(Exception):
        pass
    _seen_rows = set()
    _seen_row_refs = []
    while True:
        try:
            r = next(iterator)
        except StopIteration:
            break
        except Exception:  # noqa: BLE001 - iterator died mid-stream
            # A truncated population cannot prove edge: the losses
            # may be exactly what never arrived.  Cold start,
            # never mint from the surviving prefix (size4d).
            # BaseException (KeyboardInterrupt/SystemExit) is
            # not caught: it propagates, never a cold start.
            skipped += 1
            broken = True
            break
        _seen += 1
        if _seen > _KELLY_ROW_CAP:
            # Unbounded/huge stream (size7a): an infinite
            # generator hung the order path forever.  A truncated
            # population cannot prove edge — cold start.  Counted
            # AFTER the read (size10b): exactly-cap streams are
            # complete evidence, as the list path already held;
            # only a row PAST the cap proves truncation.
            skipped += 1
            broken = True
            break
        try:
            # Stored dict value only (size6a): a dict subclass
            # __getitem__ fabricated +10 wins over stored -1
            # losses, and float(r_net) dispatched to lying
            # __float__.  Non-dict rows are unreadable evidence.
            if not isinstance(r, dict):
                raise TypeError("row not a dict")
            # Aliased row object (size9a): [row] * 20 minted the
            # Kelly cap from ONE trade — the same dict object
            # cannot be twenty journal rows.  Distinct dicts with
            # identical values stay distinct trades.
            if id(r) in _seen_rows:
                raise TypeError("aliased row object")
            _seen_rows.add(id(r))
            # Retain the reference: a streamed row freed after
            # reading lets the next dict reuse its id, which
            # would false-positive as aliasing (size9a).
            _seen_row_refs.append(r)
            # Row shape cap (size8a): a 200k-key row cost >1s of
            # twin scanning per row on the order path; honest
            # PerformanceBook rows carry ~11 short keys.
            if dict.__len__(r) > 512:
                raise TypeError("row too many keys")
            _keys_scanned += dict.__len__(r)
            if _keys_scanned > _KELLY_KEY_BUDGET:
                # Wide-row scan budget (size11b): truncated
                # evidence cannot prove edge — cold start,
                # never mint from the scanned prefix.
                broken = True
                skipped += 1
                raise _StopScan
            # Snapshot the stored items (size11b): dict lookup
            # dispatched to a stored key's __eq__ callback,
            # which flipped every future loss to a win
            # mid-judgment, and hash-dress duplicate stored-
            # text keys (two "r_net" entries) hid a second
            # verdict behind the exact-key read.  Items
            # iteration dispatches to nothing; the snapshot
            # is plain-text keyed and duplicates refuse.
            _snap = {}
            _identity_fields = []
            _label_fields = []
            _ts_fields = []
            _reason_fields = []
            for _k, _v in list(dict.items(r)):
                # Non-str keys (size10b): {b"r_net": -1} beside
                # honest r_net is a second verdict in bytes
                # dress, and tuple/int/custom keys are foreign
                # row shape — honest rows carry str keys only.
                if not isinstance(_k, str):
                    raise TypeError("row key not a string")
                _text = str.__str__(_k)
                if len(_text) > 128:
                    raise TypeError("row key too long")
                if _text in _snap:
                    raise TypeError("duplicate stored-text key")
                _snap[_text] = _v
                if _text in ("r_net", "win", "result",
                             "pnl_money", "alert_id",
                             "direction"):
                    continue
                if _text in ("reason", "close_reason",
                             "exit_reason"):
                    _reason_fields.append(_v)
                    continue
                # Respelled/synonym/plural/compound twins of
                # any verdict field (size8a/10b/11b), plus
                # identity/label/timestamp field recognition
                # in any dress.  Stored text only (size10b).
                _twin, _ident, _label, _is_ts = _key_class(_text)
                if _twin:
                    raise TypeError("respelled verdict twin")
                if _ident is not None:
                    _identity_fields.append((_ident, _v))
                elif _label is not None:
                    _label_fields.append((_label, _v))
                elif _is_ts:
                    _ts_fields.append(_v)
            if "direction" in _snap:
                # Honest direction is 1/-1, or 0 honestly
                # unknown (PerformanceBook); anything else is
                # forged row shape (size11b).
                _dir = _snap["direction"]
                if type(_dir) is not int or _dir not in (1, -1, 0):
                    raise TypeError("direction unreadable")
            raw_r = _snap["r_net"]
            value = _plain_float(raw_r)
            if value is None:
                raise TypeError("r_net not numeric")
            if value == 0 and _stored_nonzero(raw_r):
                # Sign underflow (size11b): Decimal/Fraction
                # r_net of -1e-400 floated to breakeven 0.0 —
                # a decided loss read as no evidence at all.
                raise TypeError("r_net sign underflow")
            # Forged win/result fields contradicting r_net's sign
            # (size7a): one row, two verdicts — absent evidence.
            if "win" in _snap:
                _win = _snap["win"]
                if type(_win) is not bool or _win != (value > 0):
                    raise TypeError("win field contradicts r_net")
            if "result" in _snap:
                _res = _snap["result"]
                if not isinstance(_res, str) \
                        or len(str.__str__(_res)) > 128:
                    raise TypeError("result field unreadable")
                # Synonym/leet/encoded/compound verdicts
                # (size9a/10b/11b): "profitable"/"closed_win"/
                # "in profit" over a negative r_net evaded the
                # whole-word contradiction check.
                _classes = _word_classes(str.__str__(_res))
                if ("win" in _classes and value <= 0) \
                        or ("loss" in _classes and value >= 0) \
                        or ("flat" in _classes and value != 0):
                    raise TypeError(
                        "result field contradicts r_net")
            for _reason in _reason_fields:
                # The honest reason field is a second verdict
                # (size11b): reason="sl" over a +2R win (or
                # "tp" over a loss) contradicted r_net
                # unchecked.  Neutral mechanisms (trend_trail,
                # expired, breakeven) claim no win/loss class.
                if not isinstance(_reason, str) \
                        or len(str.__str__(_reason)) > 128:
                    raise TypeError("reason field unreadable")
                _classes = _word_classes(str.__str__(_reason))
                if ("win" in _classes and value <= 0) \
                        or ("loss" in _classes and value >= 0):
                    raise TypeError(
                        "reason field contradicts r_net")
            if "pnl_money" in _snap:
                _pnl_raw = _snap["pnl_money"]
                if _pnl_raw is not None:
                    _pnl = _plain_float(_pnl_raw)
                    # Money sign is the same verdict as R sign
                    # (size8a); opposite strict signs = forged
                    # row.  Zero R with nonzero pnl (fees /
                    # rounding) stays honest.  Sign underflow
                    # (size11b) is unreadable, never agreement.
                    if _pnl is None or (value > 0 and _pnl < 0) \
                            or (value < 0 and _pnl > 0) \
                            or (_pnl == 0
                                and _stored_nonzero(_pnl_raw)):
                        raise TypeError(
                            "pnl_money contradicts r_net")
            # Identity: one alert/ticket/order/trade/position,
            # one closed trade (size8a/11b), in any encoding
            # dress.  Unknown/empty identity claims nothing.
            _id_keys = set()
            if "alert_id" in _snap:
                for _key in _identity_keys(_snap["alert_id"]):
                    _id_keys.add(("alert_id", _key))
            for _field, _val in _identity_fields:
                for _key in _identity_keys(_val):
                    _id_keys.add((_field, _key))
            if _id_keys & _seen_identities:
                raise TypeError("duplicate trade identity")
            # Population labels (size11b): a row from another
            # playbook/phase/mode/source/currency/symbol is a
            # second population pooled into this Kelly.
            # Honestly-unknown labels claim no population.
            _labels = {}
            for _field, _val in _label_fields:
                if not isinstance(_val, str) \
                        or len(str.__str__(_val)) > 128:
                    raise TypeError("population label unreadable")
                _norm = re.sub(
                    r"[- ]+", "_",
                    _fold_letter_dress(
                        str.__str__(_val)).casefold().strip())
                if _norm in ("", "unknown", "none", "?"):
                    continue
                if _field in _labels and _labels[_field] != _norm:
                    raise TypeError("mixed population labels")
                _labels[_field] = _norm
            for _field, _norm in _labels.items():
                if _field in _population \
                        and _population[_field] != _norm:
                    raise TypeError("mixed population")
            # Future-dated closes (size11b) are forged
            # evidence: the trade has not happened yet.
            for _ts in _ts_fields:
                if _ts_future(_ts):
                    raise TypeError("future-dated row")
            # Commit identity + population only for a row that
            # passed every check: a skipped row consumes
            # neither an identity nor the population claim.
            _seen_identities |= _id_keys
            _population.update(_labels)
        except _StopScan:
            break
        except Exception:  # noqa: BLE001 - unreadable row skipped
            # r_net=10**400: float() overflows — skipped like any
            # other unreadable row, never raised (exec3).  A row
            # whose __getitem__ raises anything else is the same
            # unreadable shape, not an order-path crash (size4d).
            skipped += 1
            continue
        usable.append(value)
    rows = usable
    n = len(rows)
    if broken:
        return {"fraction": float(cold_start), "n": n,
                "win_rate": None, "payoff": None,
                "full_kelly": None, "source": "cold_start",
                "skipped": skipped}
    if n < min_n:
        return {"fraction": float(cold_start), "n": n, "win_rate": None,
                "payoff": None, "full_kelly": None,
                "source": "cold_start", "skipped": skipped}
    # Breakeven (r_net == 0) trades are neither wins nor losses:
    # counting them as zero-size losses dilutes the average loss,
    # inflates the payoff ratio b, and overstates Kelly (risk
    # lane 2026-12-12).  p is over DECIDED trades only.
    wins = [v for v in rows if v > 0]
    losses = [abs(v) for v in rows if v < 0]
    decided = len(wins) + len(losses)
    if decided == 0:
        return {"fraction": float(floor), "n": n, "win_rate": None,
                "payoff": None, "full_kelly": None,
                "source": "journal", "decided": 0, "skipped": skipped}
    if decided < min_n:
        # Breakevens carry no win/payoff evidence: 1 win padded
        # with 19 zeros previously read p=1.0 and minted the cap
        # on one decided trade (size4d).  The min_n evidence bar
        # is on DECIDED trades; below it, cold start — never
        # above what a fresh account trades.
        return {"fraction": float(cold_start), "n": n,
                "win_rate": None, "payoff": None,
                "full_kelly": None, "source": "cold_start",
                "decided": decided, "skipped": skipped}
    p = len(wins) / decided
    q = 1.0 - p
    if not losses:
        # No losing trade yet: b is unbounded, f* -> p; the payoff
        # ratio is undefined (None), never an infinity — the
        # evidence dict is journaled as JSON.
        full = p
        b = None
    elif not wins:
        # No winning trade: Kelly is negative (f* -> -inf as
        # b -> 0); the fraction falls to the floor and full_kelly
        # is reported as None (undefined), never -inf.
        full = None
        b = 0.0
    else:
        # Log-means: sum() of 1e308-magnitude R values overflows
        # to inf (inf/inf made payoff/full_kelly NaN evidence),
        # and plain means underflow to 0 on denormal populations
        # (exec3).  The payoff ratio is exp(log-mean difference),
        # computed without ever materialising an overflowing mean.
        def _log_mean(vals):
            peak = max(vals)
            return math.log(peak) + math.log(
                sum((v / peak) / len(vals) for v in vals))
        log_b = _log_mean(wins) - _log_mean(losses)
        b = math.exp(log_b) if log_b < 709.0 else math.inf
        if not math.isfinite(b):
            # Payoff overflowed (huge wins, denormal losses):
            # b is unbounded, f* -> p, payoff undefined (None) —
            # never an inf in journaled evidence.
            b = None
            full = p
        elif b <= 0:
            # Payoff underflowed to 0 (tiny wins, 1e308 losses):
            # q/b divided by zero.  Kelly is deeply negative;
            # fraction floors, full_kelly undefined (None).
            full = None
        else:
            full = p - q / b
    if full is not None and not math.isfinite(full):
        full = None
    if b is not None and not math.isfinite(b):
        b = None
    from ..finite import clamp_finite
    fraction = clamp_finite(kelly_mult * full, floor, cap, floor) \
        if full is not None else float(floor)
    return {"fraction": fraction, "n": n, "win_rate": p, "payoff": b,
            "full_kelly": full, "source": "journal",
            "decided": decided, "skipped": skipped}


# ------------------------------------------------------------- RiskPool

@dataclass
class _PoolLayer:
    lots: Decimal
    entry: Decimal
    stop: Decimal
    direction: int
    tick_size: Decimal
    tick_value: Decimal
    accounted: Decimal      # consumption this layer currently books

    def raw_risk(self) -> Decimal:
        # Re-validated at use (size4d): mutated layer fields
        # (direction=100, lots=NaN, tick_size=0) previously
        # scaled/crashed the ledger instead of reading unreadable.
        direction = dict.get(self.__dict__, "direction")
        if isinstance(direction, bool) \
                or not isinstance(direction, int) \
                or int.__int__(direction) not in (1, -1):
            # No value echo (size10c): a mutated direction may
            # be secret-shaped text; errors never carry it.
            raise ValueError("bad layer direction")
        lots = _pool_D(dict.get(self.__dict__, "lots"))
        entry = _pool_D(dict.get(self.__dict__, "entry"))
        stop = _pool_D(dict.get(self.__dict__, "stop"))
        tick_size = _pool_D(dict.get(self.__dict__, "tick_size"))
        tick_value = _pool_D(dict.get(self.__dict__, "tick_value"))
        # Geometry envelope at use too (size10c): authorize
        # refused tiny lots / sub-tick / far-profit geometry,
        # but a layer mutated into that shape after booking
        # (or a restore-kept inner booking mutated before the
        # outer call returned) read ~zero raw risk under an
        # open fill.  Unreadable geometry books the envelope.
        if not _tick_ok(tick_size, tick_value) \
                or not _pool_geometry_ok(
                    lots, entry, stop,
                    int.__int__(direction), tick_size):
            raise ValueError("unreadable layer fields")
        with localcontext() as ctx:
            # Exact at the D() digit cap (size10c): 64-digit
            # operands rounded INTO the budget at prec60.
            ctx.prec = 300
            dist = (entry - stop) \
                * D(int.__int__(direction))
            if dist <= 0:
                return Decimal(0)
            return lots * (dist / tick_size) * tick_value


_KEY_CONFUSABLES = {
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u03bf": "o", "\u03b1": "a", "\u043d": "h",
    "\u043a": "k", "\u043c": "m", "\u0442": "t",
    "\u0432": "b", "\u0454": "e", "\u0455": "s",
    "\u0251": "a", "\u2113": "l", "\u0131": "i",
    "\u017f": "s", "\u04bb": "h", "\u0501": "d",
}


def _whole_id_decode(text: str):
    """Whole-id encoded respelling (size11c): base64 / base32 /
    hex of the honest id booked a second leg (the Kelly canon
    already treats these as encoded twins, size10b).  Only a
    canonical re-encoding of printable id-shaped text decodes,
    so an honest opaque id that merely parses as base64 into
    gibberish stays itself."""
    stripped = text.strip()
    decoded = None
    if re.fullmatch(r"[0-9a-fA-F]{8,}", stripped) \
            and len(stripped) % 2 == 0:
        try:
            decoded = bytes.fromhex(stripped).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            decoded = None
    if decoded is None and re.fullmatch(
            r"[A-Z2-7]{8,}={0,6}", stripped):
        padded = stripped + "=" * (-len(stripped) % 8)
        try:
            raw = base64.b32decode(padded)
            if base64.b32encode(raw).decode() == padded:
                decoded = raw.decode("ascii")
        except (ValueError, UnicodeDecodeError):
            decoded = None
    if decoded is None and len(stripped) >= 8 \
            and re.fullmatch(r"[A-Za-z0-9+/=_-]+", stripped) \
            and len(stripped.rstrip("=")) % 4 != 1:
        padded = stripped + "=" * (-len(stripped) % 4)
        for alt in (None, b"-_"):
            try:
                raw = base64.b64decode(
                    padded, altchars=alt, validate=False)
                enc = base64.b64encode(raw, altchars=alt).decode()
            except (ValueError, UnicodeDecodeError):
                continue
            if enc.rstrip("=") == stripped.rstrip("="):
                try:
                    decoded = raw.decode("ascii")
                except UnicodeDecodeError:
                    decoded = None
                break
    if decoded and decoded != text and re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9 _\-#./:]*", decoded) \
            and any(c.isalpha() for c in decoded):
        return decoded
    return None


def _layer_key(layer_id) -> str:
    # Fixed point (size11c): a folded key that itself respells
    # (decoded text folding into another encoded shape) would
    # fail the sane-ledger key check and poison the ledger;
    # iterate the transform until the stored key is stable.
    key = _layer_key_once(layer_id)
    for _pass in range(6):
        nxt = _layer_key_once(key)
        if nxt == key:
            return key
        key = nxt
    raise ValueError("layer id does not canonicalize")


def _layer_key_once(layer_id) -> str:
    """Canonical pool identity (size6a, order6c/7c).

    Stored text only — a str subclass whose __str__ claims
    another id booked under a key the honest id could never
    move/remove.  Non-str ids keep str() coercion (alert ids
    arrive as ints from some callers).

    Order7c: the pool folds EVERY respelling the tick book /
    trigger ledger fold (layer_identity) — case, homoglyph,
    fullwidth, separator, word-joiner/soft-hyphen and integral
    ".0" spellings booked a SECOND pool leg for one fill while
    the tick book deduped it, and the honest key could never
    release the respelled leg."""
    if isinstance(layer_id, str):
        text = str.__str__(layer_id)
        if len(text) > 512:
            # A megabyte identity cost ~0.65s of normalization
            # on EVERY pool read (size8a); alert ids are short.
            raise ValueError("layer id too long")
    elif isinstance(layer_id, bool) or layer_id is None:
        # Junk identity is not the empty identity (size8a):
        # None/True canonicalized to "" and could book/release
        # the honest empty-alert_id leg (adopted/manual base
        # positions carry alert_id="").  Empty STRING stays a
        # bookable identity; junk types raise.
        raise ValueError("layer id unreadable")
    elif isinstance(layer_id, int):
        if int.__int__(layer_id).bit_length() > 1700:
            raise ValueError("layer id too long")
        text = str(int.__int__(layer_id))
    elif isinstance(layer_id, float) \
            and math.isfinite(float.__float__(layer_id)):
        text = repr(float.__float__(layer_id))
    elif isinstance(layer_id, Decimal) \
            and Decimal.is_finite(layer_id):
        # Digit/exponent caps (size10c): a 5000-digit Decimal
        # id booked a leg past the sane-ledger key cap, making
        # the whole ledger unreadable forever (layer_ids [],
        # remove 0, consumption pinned at budget).  Plain
        # format too: Decimal("1E+2") keyed "1-e2", a second
        # leg for numeric identity 100.
        if len(Decimal.as_tuple(layer_id).digits) > 64 \
                or abs(Decimal.adjusted(layer_id)) > 512:
            raise ValueError("layer id too long")
        with localcontext() as ctx:
            ctx.prec = 300
            text = format(
                Decimal(Decimal.__str__(layer_id)).normalize(), "f")
    else:
        raise ValueError("layer id unreadable")
    # Marker-encoded respellings (size10c): percent-, HTML-
    # entity- and unicode-escape-encoded twins ("alert%2d1",
    # "alert&#45;1", r"alert\u002d1", double-encoded
    # "%252d") booked a SECOND leg for one fill and could not
    # move/remove the honest leg.  Only unambiguous markers
    # decode (a literal "%" that is not %XX stays literal);
    # bounded fixpoint for double encoding.  Canonical keys
    # carry no markers, so the fold stays idempotent.
    for _pass in range(4):
        decoded = text
        if "%" in decoded:
            decoded = re.sub(
                r"%([0-9a-fA-F]{2})",
                lambda m: chr(int(m.group(1), 16)), decoded)
        if "&" in decoded and ";" in decoded:
            decoded = html.unescape(decoded)
        if re.search(r"=[0-9a-fA-F]{2}", decoded):
            # Quoted-printable twin ("alert=2D1", size11c).
            decoded = re.sub(
                r"=([0-9a-fA-F]{2})",
                lambda m: chr(int(m.group(1), 16)), decoded)
        whole = _whole_id_decode(decoded)
        if whole is not None:
            decoded = whole
        if "\\u" in decoded or "\\x" in decoded:
            decoded = re.sub(
                r"\\u([0-9a-fA-F]{4})",
                lambda m: chr(int(m.group(1), 16)), decoded)
            decoded = re.sub(
                r"\\x([0-9a-fA-F]{2})",
                lambda m: chr(int(m.group(1), 16)), decoded)
        if decoded == text:
            break
        text = decoded
        if len(text) > 512:
            raise ValueError("layer id too long")
    # Order8c: mirror tick layer_identity exactly (size8c
    # widened it to ANY separator run, leading zeros, unicode
    # digits and integral ".00" dress; the pool never followed,
    # so "t/1" / "t-01" / "t.01" booked a second leg for the
    # trigger the tick book deduped as "t-1").  The one pool
    # addition is the duplicate-booking suffix: "same#dup2"
    # is a distinct leg of identity "same", never identity
    # "same-dup2", so the suffix is preserved verbatim.
    # Size9a: exec9c widened the tick canon again (leet fold,
    # i/l fold, whitespace strip) and the pool never followed —
    # "alert-i"/"alert-l" and "fa1se"/"false" are ONE trigger
    # there and were two pool legs here.  Mirror it exactly.
    # The #dup suffix itself respells ("#DUP2", "#dup02",
    # trailing separator): one leg, never three.
    suffix = ""
    dup_match = re.search(
        r"#(?:dup|duplicate)[-_ ]?(\d+)[^A-Za-z0-9]*$",
        text, re.IGNORECASE)
    if dup_match:
        if len(dup_match.group(1)) > 18:
            raise ValueError("layer id too long")
        suffix = "#dup" + str(int(dup_match.group(1)))
        text = text[:dup_match.start()]
    decomposed = _leet_fold(unicodedata.normalize("NFKD", text))
    kept = []
    for c in decomposed:
        if unicodedata.category(c) in ("Cf", "Mn", "Me"):
            continue
        c = _KEY_CONFUSABLES.get(c, c)
        if c.isspace():
            continue
        kept.append(c)
    folded = "".join(kept).casefold().replace("i", "l")
    out = []
    i = 0
    while i < len(folded):
        c = folded[i]
        if c == "." and out and out[-1].isdigit():
            j = i + 1
            while j < len(folded) and folded[j] == "0":
                j += 1
            if j > i + 1 and (j == len(folded)
                              or not folded[j].isalnum()):
                i = j
                continue
        if unicodedata.category(c) == "Nd":
            out.append(str(unicodedata.digit(c)))
        elif c.isalnum():
            out.append(c)
        else:
            out.append("-")
        i += 1
    parts = []
    for part in "".join(out).split("-"):
        if not part:
            continue
        if part.isdigit():
            part = part.lstrip("0") or "0"
        parts.append(part)
    key = "-".join(parts) + suffix
    if not parts and text:
        # Separator/whitespace-only identity (size9a): "---"
        # folded to "" and could book/release the honest
        # empty-alert_id leg.  The empty STRING stays a bookable
        # identity; junk that folds empty raises.
        raise ValueError("layer id folds empty")
    return key


def _pool_direction(value) -> int | None:
    """Exact +/-1 direction, dress read at its stored value
    (order7c): Decimal/Fraction/numpy-integer directions
    refused while the same values in lots/entry booked, and a
    float direction stays refused (1.0/1.9 are not a side)."""
    if isinstance(value, bool):
        return None
    try:
        if isinstance(value, int):
            out = int.__int__(value)
        elif isinstance(value, Decimal):
            # Digit cap before any conversion (size10c):
            # int(Decimal("1e100000")) burned ~2s building a
            # hundred-thousand-digit int on the order path.
            if len(Decimal.as_tuple(value).digits) > 64:
                return None
            dec = Decimal(Decimal.__str__(value))
            out = int(dec) if dec in (Decimal(1), Decimal(-1)) \
                else None
        elif type(value) is Fraction:
            out = value.numerator if value.denominator == 1 \
                and value.numerator in (1, -1) else None
        elif type(value).__module__ == "numpy":
            # Verified numpy only (size10c): a module-spoofed
            # int64 whose item() is a user callback ran BEFORE
            # the ledger snapshot in authorize/book_filled
            # (and after the changed-check in move_stop via a
            # mutated layer direction), erasing a booked leg
            # and inflating the budget.  _numpy_plain checks
            # identity against the loaded module; a float
            # scalar stays refused as a side.
            plain = _numpy_plain(value)
            out = plain if type(plain) is int else None
        else:
            return None
    except (ValueError, OverflowError, ZeroDivisionError):
        return None
    return out if out in (1, -1) else None


_SECRET_ID_PARTS = frozenset({
    "sk", "ghp", "gho", "ghu", "ghs", "ghr", "akia", "bearer",
    "token", "secret", "password", "passwd", "credential",
    "credentials", "session", "cookie", "xoxb", "xoxp",
})


def _pool_label(layer_id) -> str:
    """Journal/error label for a layer id (size10c): the
    canonical key, or "<redacted>" when secret-shaped — a
    secret-shaped alert id leaked verbatim into state() and
    every move/remove error.  layer_ids() stays programmatic
    (the runner removes legs by it); state/errors do not."""
    try:
        key = _layer_key(layer_id)
    except Exception:  # noqa: BLE001 - junk id, no echo
        return "<redacted>"
    parts = key.split("#")[0].split("-")
    joined = "-".join(parts)
    # Fused secret dress (size11c): no separator between the
    # prefix and the credential ("ghp" + 36, "AKIA" + 16,
    # "token" + 30, a JWT head) leaked verbatim; the i/l fold
    # also turned "api-key" into "apl-key" past the pair check.
    if any(part in _SECRET_ID_PARTS or len(part) >= 32
           or any(part.startswith(word)
                  and len(part) > len(word) + 3
                  for word in _SECRET_ID_PARTS)
           for part in parts) \
            or any(parts[i] in ("api", "apl", "private",
                                "prlvate")
                   and parts[i + 1] == "key"
                   for i in range(len(parts) - 1)) \
            or (parts and len(joined) >= 16 and parts[0]
                .startswith(("akla", "ghp", "gho", "ghu",
                             "ghs", "ghr"))):
        return "<redacted>"
    return key


def _pool_geometry_ok(lots_d, entry_d, stop_d, direction,
                      tick_size) -> bool:
    """Layer geometry envelope (order7c): a sub-tick epsilon
    stop booked a leg at ~zero risk, a far profit-side stop
    booked zero consumption at full headroom, and denormal
    lots/prices occupied a leg identity nobody could trim.
    The runner seams already refuse these shapes; the ledger
    itself now does too.  A profit-locked stop inside 50% of
    entry still books at zero raw risk, by design."""
    if lots_d < _VOL_MIN_FLOOR or lots_d > _VOL_CEIL \
            or entry_d < Decimal("1e-4") \
            or entry_d > _MONEY_MAX \
            or stop_d < Decimal("1e-4") \
            or stop_d > _MONEY_MAX:
        return False
    # Exact at the D() digit cap (size10c): prec28 subtraction
    # rounded an epsilon-past-50% stop INTO the envelope.
    with localcontext() as ctx:
        ctx.prec = 300
        if abs(entry_d - stop_d) > entry_d / 2:
            return False
        adverse = (entry_d - stop_d) * direction
    return adverse <= 0 or adverse >= tick_size


_POOL_LOCK_GUARD = threading.Lock()


def _dict_copy(d) -> dict:
    """Plain copy of a dict's STORAGE (size11c): dict(d) /
    d.get() dispatch to subclass overrides whose lies were
    laundered into stored fields by the ledger restore and
    whose side effects erased a leg during a plain read."""
    if not isinstance(d, dict):
        return {}
    return {k: dict.get(d, k) for k in dict.keys(d)}


class RiskPool:
    """Per-position risk ledger (see module docstring)."""

    def __init__(self, budget, *,
                 friction_frac: Decimal = FRICTION_FRAC) -> None:
        # Degenerate budget = zero envelope (every authorize
        # refuses, fail-closed); degenerate friction = the
        # documented default, clamped to [0, 1] — friction=inf
        # previously drove consumption to -inf, minting infinite
        # headroom (sizing lane 2026-12-13).
        try:
            self.budget = min(_MONEY_MAX,
                              max(Decimal(0), _pool_D(budget)))
        except ValueError:
            self.budget = Decimal(0)
        try:
            self.friction_frac = min(
                Decimal(1),
                max(Decimal(0), _pool_D(friction_frac)))
        except ValueError:
            # Inexact Fraction friction (size11c) retains the
            # whole reserve; junk keeps the documented default.
            self.friction_frac = Decimal(1) \
                if type(friction_frac) is Fraction \
                else FRICTION_FRAC
        self._layers: dict[str, _PoolLayer] = {}
        self._lock = threading.RLock()

    # ------------------------------------------------ reads
    def _sane_budget(self) -> Decimal:
        # Budget re-sanitized at use (size4d, same class as the
        # risk4 mutated-friction fix): budget mutated to NaN
        # crashed authorize, to inf minted infinite headroom,
        # to a string/None crashed the comparison.
        try:
            # Capped at the money ceiling (size7a): a 1e308
            # budget minted infinite headroom in Decimal form.
            # getattr (size9a): an unpickled/__new__ pool has no
            # budget attribute and crashed every read instead of
            # failing closed at zero.
            return min(_MONEY_MAX, max(
                Decimal(0),
                _pool_D(getattr(self, "budget", None))))
        except ValueError:
            return Decimal(0)

    @contextmanager
    def _locked(self):
        # Order6c: authorize is check-then-book and move_stop is
        # read-then-refund; trim (command thread) removes legs
        # while the tick/signal threads book/sync them.  One
        # RLock per pool serialises the ledger; lazy creation
        # under a guard for unpickled/__new__ pools.
        lock = dict.get(self.__dict__, "_lock")
        if type(lock) is not type(threading.RLock()):
            # Forged/plain lock (size8a): a plain Lock deadlocks
            # book_external_stop's move_stop delegation, a junk
            # lock raised unnamed on the order path.  Only the
            # pool's own RLock shape is trusted; anything else
            # is replaced under the guard.
            with _POOL_LOCK_GUARD:
                lock = dict.get(self.__dict__, "_lock")
                if type(lock) is not type(threading.RLock()):
                    lock = self._lock = threading.RLock()
        with lock:
            yield

    def _sane_layers(self):
        """The ledger dict, or None when it is not one (order6c).

        A dict subclass whose __contains__ lies False let a
        duplicate authorize OVERWRITE the base leg (consumption
        1250 -> 12.5 under a still-open base); the same layer
        object aliased under two keys counted twice and one
        move_stop refunded both.  Exact dict, exact _PoolLayer
        values, no aliased objects, keys already normalized —
        anything else is an unreadable ledger, fail-closed."""
        layers = getattr(self, "_layers", None)
        if type(layers) is not dict:
            return None
        if dict.__len__(layers) > 4096:
            # Forged mega-ledger (size8a): every read rescanned
            # and re-normalized every key.  A position's layers
            # are a handful; past the cap the ledger is
            # unreadable and books the whole envelope.
            return None
        seen = set()
        for key, layer in dict.items(layers):
            if type(key) is not str or len(key) > 512 \
                    or key != _layer_key(key) \
                    or type(layer) is not _PoolLayer \
                    or id(layer) in seen:
                return None
            seen.add(id(layer))
        return layers

    def _ledger_snapshot(self, sane):
        """Atomicity snapshot before any external read (size9a):
        a spec getter reentering the pool removed a booked leg
        (or inflated the budget) while authorize priced the new
        layer, and the ceiling check then ran against the erased
        ledger.  Fingerprint + restore make authorize /
        book_filled / stop moves atomic against callbacks.
        Restore rolls back erasures/mutations/budget only: a
        leg the callback itself BOOKED (inner authorize /
        book_filled completed and returned True) is reality
        under a still-open fill — erasing it minted the whole
        headroom back (order7c reentry, battery54)."""
        layers = {}
        for key, layer in dict.items(sane):
            layers[key] = (
                layer, layer.__dict__, _dict_copy(layer.__dict__),
                tuple(dict.get(layer.__dict__, name) for name in
                      ("lots", "entry", "stop", "direction",
                       "tick_size", "tick_value", "accounted")))
        # Lock/class identity too (size10c): a callback that
        # swapped in a plain Lock (or another class, or a
        # layer's __class__) was invisible to the fingerprint
        # and the outer call booked under foreign machinery.
        # __dict__ identity too (size11c): a callback swapping
        # in a dict subclass (swallowing writes / lying on
        # get) survived restore under foreign machinery.
        return (sane, layers,
                getattr(self, "budget", None),
                getattr(self, "friction_frac", None),
                dict.__contains__(self.__dict__, "budget"),
                dict.__contains__(self.__dict__, "friction_frac"),
                dict.get(self.__dict__, "_lock"), type(self),
                self.__dict__, _dict_copy(self.__dict__))

    def _ledger_changed(self, snap) -> bool:
        sane, layers, budget, friction, _hb, _hf, lock, cls, \
            pool_dict, _pool_copy = snap
        if type(self) is not cls \
                or self.__dict__ is not pool_dict \
                or dict.get(self.__dict__, "_lock") is not lock:
            return True
        if getattr(self, "_layers", None) is not sane:
            return True
        if getattr(self, "budget", None) is not budget \
                or getattr(self, "friction_frac", None) \
                is not friction:
            return True
        if dict.__len__(sane) != len(layers):
            return True
        for key, saved in layers.items():
            layer = dict.get(sane, key)
            if layer is not saved[0] \
                    or type(layer) is not _PoolLayer \
                    or layer.__dict__ is not saved[1]:
                return True
            current = tuple(
                dict.get(layer.__dict__, name) for name in
                ("lots", "entry", "stop", "direction",
                 "tick_size", "tick_value", "accounted"))
            if any(a is not b
                   for a, b in zip(current, saved[3])):
                return True
        return False

    def _ledger_restore(self, snap) -> None:
        sane, layers, budget, friction, had_budget, had_friction, \
            lock, cls, _pool_dict, pool_copy = snap
        self.__class__ = cls
        # Plain __dict__ rebuilt from the snapshot copy
        # (size11c): writes into a swapped-in dict subclass
        # could be swallowed or lied about on the next read.
        self.__dict__ = dict(pool_copy)
        if lock is not None:
            self.__dict__["_lock"] = lock
        # Legs added while the callback ran survive the restore
        # (order7c/battery54): the inner booking completed, so
        # its fill is open reality; rolling it back zeroed
        # consumption under that fill.  Only additions that keep
        # the ledger sane are kept — exact _PoolLayer, already-
        # canonical key, no aliasing a saved/kept leg (an aliased
        # addition would poison _sane_layers into booking the
        # whole budget forever), inside the ledger cap.  A kept
        # leg with mutated fields still fails closed in
        # consumption (raw-risk floor / unreadable = budget).
        current = getattr(self, "_layers", None)
        additions = {}
        if type(current) is dict:
            seen = {id(saved[0]) for saved in layers.values()}
            for key, layer in dict.items(current):
                if key in layers or key in additions:
                    continue
                if type(key) is not str or len(key) > 512 \
                        or type(layer) is not _PoolLayer \
                        or id(layer) in seen:
                    continue
                try:
                    if key != _layer_key(key):
                        continue
                except Exception:  # noqa: BLE001,S112 - junk key
                    continue
                if len(layers) + len(additions) >= 4096:
                    break
                additions[key] = layer
                seen.add(id(layer))
        for saved in layers.values():
            layer = saved[0]
            layer.__class__ = _PoolLayer
            layer.__dict__ = dict(saved[2])
            (layer.lots, layer.entry, layer.stop, layer.direction,
             layer.tick_size, layer.tick_value,
             layer.accounted) = saved[3]
        for layer in additions.values():
            # A kept inner booking's __dict__ is normalized
            # plain (size11c): its stored fields are reality,
            # a get() lie over them is not.
            layer.__dict__ = _dict_copy(layer.__dict__)
        dict.clear(sane)
        for key, saved in layers.items():
            dict.__setitem__(sane, key, saved[0])
        for key, layer in additions.items():
            dict.__setitem__(sane, key, layer)
        self._layers = sane
        if had_budget:
            self.budget = budget
        else:
            dict.pop(self.__dict__, "budget", None)
        if had_friction:
            self.friction_frac = friction
        else:
            dict.pop(self.__dict__, "friction_frac", None)

    def consumption(self) -> Decimal:
        with self._locked():
            return self._consumption_locked()

    def _consumption_locked(self) -> Decimal:
        # Per-layer floor is the layer's own raw risk (invariant:
        # accounted >= raw, friction reserve included): an
        # accounted mutated negative/NaN previously zeroed the
        # ledger under a still-open layer and minted a second
        # full budget (size4d).  An unreadable layer books the
        # whole envelope — fail-closed, never headroom.
        budget = self._sane_budget()
        sane = self._sane_layers()
        if sane is None:
            return budget
        layers = list(dict.values(sane))
        total = Decimal(0)
        for layer in layers:
            try:
                raw = layer.raw_risk()
            except Exception:  # noqa: BLE001 - unreadable layer
                return budget
            try:
                accounted = D(layer.accounted)
            except Exception:  # noqa: BLE001 - raw risk stands
                accounted = raw
            with localcontext() as ctx:
                ctx.prec = 300
                total += max(Decimal(0), accounted, raw)
        return min(Decimal("1.7976931348623157e308"),
                   max(Decimal(0), total))

    def headroom(self) -> Decimal:
        with self._locked(), localcontext() as ctx:
            ctx.prec = 300
            return max(Decimal(0), self._sane_budget()
                       - self._consumption_locked())

    def layer_ids(self) -> list[str]:
        with self._locked():
            sane = self._sane_layers()
            return list(dict.keys(sane)) if sane is not None \
                else []

    def state(self) -> dict:
        """Status/journal shape (floats at the boundary only)."""
        def _f(v) -> float:
            # Mutated/huge Decimal state clamps finite, never inf
            # into journal JSON (risk4).
            # Stored value only (size6a): a mutated Decimal
            # subclass __float__ journaled a fabricated size.
            out = _plain_float(v)
            if out is None:
                # Past-float Decimal clamps to the float ceiling
                # (risk4 shape), junk reads 0.
                try:
                    d = D(v)
                except ValueError:
                    return 0.0
                return math.copysign(
                    1.7976931348623157e308, float(d)) if d else 0.0
            if math.isinf(out):
                return math.copysign(1.7976931348623157e308, out)
            return out if math.isfinite(out) else 0.0
        # One consumption snapshot (size9a): state() recomputed
        # consumption per field, so consumed/headroom could
        # journal two different ledgers if a layer field mutated
        # between the reads.
        with self._locked():
            sane = self._sane_layers()
            # Secret-shaped ids redacted in the journal shape
            # (size10c), indexed so legs never collide.
            layers = {}
            if sane is not None:
                for idx, (k, v) in enumerate(dict.items(sane)):
                    label = _pool_label(k)
                    if label == "<redacted>":
                        label = f"<redacted-{idx}>"
                    layers[label] = {
                        "lots": _f(dict.get(v.__dict__, "lots")),
                        "entry": _f(dict.get(v.__dict__, "entry")),
                        "stop": _f(dict.get(v.__dict__, "stop")),
                        "accounted": _f(
                            dict.get(v.__dict__, "accounted"))}
            budget = self._sane_budget()
            consumed = self._consumption_locked()
            with localcontext() as ctx:
                ctx.prec = 300
                headroom = max(Decimal(0), budget - consumed)
            return {"budget": _f(budget),
                    "consumed": _f(consumed),
                    "headroom": _f(headroom),
                    "layers": layers}

    # ------------------------------------------------ writes
    def authorize(self, layer_id: str, lots, entry, stop, direction,
                  spec) -> bool:
        with self._locked():
            return self._authorize_locked(
                layer_id, lots, entry, stop, direction, spec)

    def _authorize_locked(self, layer_id: str, lots, entry, stop,
                          direction, spec) -> bool:
        """Book a layer if its realized risk fits the ceiling.
        Returns False (books nothing) when the position cap would
        be exceeded — the cap is a hard line (spec §4.4)."""
        # A duplicate layer_id previously OVERWROTE the booked
        # layer: consumption dropped the first layer's risk while
        # both layers were really open — the ceiling undercounted.
        # Invalid layers (nonpositive/NaN lots, direction not
        # +/-1) book nothing.
        sane = self._sane_layers()
        if sane is None:
            return False
        try:
            key = _layer_key(layer_id)
            if dict.__contains__(sane, key):
                return False
        except Exception:  # noqa: BLE001 - unreadable id/container
            return False
        # Direction exactly +/-1: int(1.5) truncated to a long and
        # int(True) booked as one.  Entry/stop must be positive
        # prices; a stop already in profit (trailed/adopted) still
        # books at zero raw risk — that is the ledger's design.
        direction_v = _pool_direction(direction)
        if direction_v is None:
            return False
        # Order8c: one pool, one side.  An opposite-direction
        # leg inside a position's ledger is a netting trap —
        # it consumed headroom against a position it reduces.
        if any(_pool_direction(dict.get(layer.__dict__, "direction"))
               != direction_v
               for layer in dict.values(sane)):
            return False
        # Atomic against callbacks (size9a, extending order7c):
        # snapshot BEFORE every external read — a spec getter
        # that removed a booked leg or inflated the budget while
        # pricing passed the old after-reads check, because the
        # erasure was already in the "before" picture.
        snap = self._ledger_snapshot(sane)
        try:
            lots_d, entry_d, stop_d = (
                _pool_D(lots), _pool_D(entry), _pool_D(stop))
            tick_size, tick_value = _snapshot_twice(lambda: (
                _read_twice(lambda: spec.tick_size, conv=_pool_D),
                _read_twice(lambda: spec.tick_value,
                            conv=_pool_D)))
        except BaseException as exc:
            # Restore even on KeyboardInterrupt/SystemExit
            # (size10c): a getter that erased a leg then raised
            # BaseException propagated with the erasure standing.
            # Ordinary errors book nothing; BaseException
            # re-raises after the ledger is made whole.
            if self._ledger_changed(snap):
                self._ledger_restore(snap)
            if isinstance(exc, Exception):
                return False
            raise
        if self._ledger_changed(snap):
            self._ledger_restore(snap)
            return False
        if not _tick_ok(tick_size, tick_value) \
                or not _pool_geometry_ok(
                    lots_d, entry_d, stop_d, direction_v,
                    tick_size):
            return False
        layer = _PoolLayer(lots=lots_d, entry=entry_d, stop=stop_d,
                           direction=direction_v,
                           tick_size=tick_size,
                           tick_value=tick_value,
                           accounted=Decimal(0))
        layer.accounted = layer.raw_risk()
        consumption = self._consumption_locked()
        if self._ledger_changed(snap) \
                or dict.__contains__(sane, key):
            self._ledger_restore(snap)
            return False
        with localcontext() as ctx:
            ctx.prec = 300
            over = consumption + layer.accounted \
                > self._sane_budget()
        if over:
            return False
        dict.__setitem__(sane, key, layer)
        return True

    def book_filled(self, layer_id: str, lots, entry, stop,
                    direction, spec) -> bool:
        with self._locked():
            return self._book_filled_locked(
                layer_id, lots, entry, stop, direction, spec)

    def _book_filled_locked(self, layer_id: str, lots, entry,
                            stop, direction, spec) -> bool:
        """Book an already-FILLED layer regardless of ceiling
        (order5c).  Same validation as ``authorize``; the budget
        does NOT widen — consumption may exceed it (headroom 0)
        until stops roll, so a breakeven refund cannot re-spend
        a permanently raised envelope.  Duplicate keys refuse:
        the caller books duplicates under a unique key."""
        sane = self._sane_layers()
        if sane is None:
            return False
        try:
            key = _layer_key(layer_id)
            if dict.__contains__(sane, key):
                return False
        except Exception:  # noqa: BLE001 - unreadable id/container
            return False
        direction_v = _pool_direction(direction)
        if direction_v is None:
            return False
        # Order8c: one pool, one side.  An opposite-direction
        # leg inside a position's ledger is a netting trap —
        # it consumed headroom against a position it reduces.
        if any(_pool_direction(dict.get(layer.__dict__, "direction"))
               != direction_v
               for layer in dict.values(sane)):
            return False
        # Atomic against callbacks (size9a, authorize shape):
        # a spec getter erasing a leg mid-pricing is rolled
        # back and the fill books nothing.
        snap = self._ledger_snapshot(sane)
        try:
            lots_d, entry_d, stop_d = (
                _pool_D(lots), _pool_D(entry), _pool_D(stop))
            tick_size, tick_value = _snapshot_twice(lambda: (
                _read_twice(lambda: spec.tick_size, conv=_pool_D),
                _read_twice(lambda: spec.tick_value,
                            conv=_pool_D)))
        except BaseException as exc:
            # Restore even on KeyboardInterrupt/SystemExit
            # (size10c): a getter that erased a leg then raised
            # BaseException propagated with the erasure standing.
            # Ordinary errors book nothing; BaseException
            # re-raises after the ledger is made whole.
            if self._ledger_changed(snap):
                self._ledger_restore(snap)
            if isinstance(exc, Exception):
                return False
            raise
        if self._ledger_changed(snap):
            self._ledger_restore(snap)
            return False
        if not _tick_ok(tick_size, tick_value) \
                or not _pool_geometry_ok(
                    lots_d, entry_d, stop_d, direction_v,
                    tick_size):
            return False
        layer = _PoolLayer(lots=lots_d, entry=entry_d, stop=stop_d,
                           direction=direction_v,
                           tick_size=tick_size,
                           tick_value=tick_value,
                           accounted=Decimal(0))
        layer.accounted = layer.raw_risk()
        if self._ledger_changed(snap) \
                or dict.__contains__(sane, key):
            self._ledger_restore(snap)
            return False
        dict.__setitem__(sane, key, layer)
        return True

    @staticmethod
    def _get_layer(sane, layer_id):
        # Order8c: a missing/respelled-away key raised bare
        # KeyError past every ValueError contract caller
        # (stop sync distinguishes widening by ValueError).
        try:
            return dict.__getitem__(sane, _layer_key(layer_id))
        except KeyError:
            raise ValueError(
                f"no pool layer {_pool_label(layer_id)}") from None

    def move_stop(self, layer_id: str, new_stop) -> Decimal:
        with self._locked():
            return self._move_stop_locked(layer_id, new_stop)

    def _move_stop_locked(self, layer_id: str,
                          new_stop) -> Decimal:
        """Roll a layer's stop; returns the consumption refunded
        (net of the friction reserve).  Tightening only — a stop
        that would WIDEN the layer's risk raises."""
        sane = self._sane_layers()
        if sane is None:
            raise ValueError(
                f"unreadable pool ledger for layer {_pool_label(layer_id)}")
        layer = self._get_layer(sane, layer_id)
        # Atomic against callbacks (size9a): a stop object whose
        # read reentered the pool and removed a leg refunded
        # against an erased ledger.
        snap = self._ledger_snapshot(sane)
        try:
            new_stop_d = _pool_D(new_stop)  # junk: ValueError, by contract
        except BaseException as exc:
            if self._ledger_changed(snap):
                self._ledger_restore(snap)
            if not isinstance(exc, ValueError):
                raise
            # Sanitized (size10c): D()'s error echoes the
            # raw stop, which may be secret-shaped text.
            raise ValueError(
                "unreadable stop for layer "
                f"{_pool_label(layer_id)}") from None
        if self._ledger_changed(snap):
            self._ledger_restore(snap)
            raise ValueError(
                f"pool ledger changed mid-move for {_pool_label(layer_id)}")
        if new_stop_d < Decimal("1e-4"):
            # A zero/negative stop is not a price: for a short it
            # read as risk fully released and refunded the pool
            # (risk/sizing lane 2026-12-13).  authorize() already
            # required stop > 0; the move must too.
            raise ValueError(
                f"non-positive stop for layer {_pool_label(layer_id)}")
        # Order7c: a far profit-side stop (long entry 2000,
        # stop 10000) refunded the whole leg on corrupt
        # geometry; book_external_stop already envelopes at
        # 50% of entry, the engine move now does too.
        _entry_d = _pool_D(dict.get(layer.__dict__, "entry"))
        with localcontext() as ctx:
            ctx.prec = 300
            _implausible = abs(_entry_d - new_stop_d) \
                > _entry_d / 2
        if _implausible:
            raise ValueError(
                f"implausible stop for layer "
                f"{_pool_label(layer_id)}")
        # Sub-tick adverse stop (size8a): authorize refuses this
        # geometry, but move_stop refunded ~the whole leg to a
        # stop 0.001 from entry (tick 0.01) — unrepresentable
        # geometry minting headroom under an open layer.
        _dir_v = _pool_direction(dict.get(layer.__dict__, "direction"))
        with localcontext() as ctx:
            ctx.prec = 300
            _adverse = (_entry_d - new_stop_d) * _dir_v \
                if _dir_v is not None else None
        if _adverse is not None and Decimal(0) < _adverse \
                < _pool_D(dict.get(layer.__dict__, "tick_size")):
            raise ValueError(
                f"sub-tick stop for layer {_pool_label(layer_id)}")
        old_stop = dict.get(layer.__dict__, "stop")
        # Unreadable/mutated layer fields raise ValueError (the
        # move_stop contract), never crash arithmetic or refund
        # from a mutated negative/NaN accounted (size4d).
        old_raw = layer.raw_risk()
        try:
            old = max(Decimal(0), D(dict.get(layer.__dict__, "accounted")),
                      old_raw)
        except ValueError:
            old = old_raw
        if old > Decimal("1.7976931348623157e308"):
            raise ValueError(
                f"unreadable layer {_pool_label(layer_id)}")
        layer.stop = new_stop_d
        try:
            new_risk = layer.raw_risk()
        except ValueError:
            layer.stop = old_stop
            raise
        if new_risk > old_raw:
            # Tightening only, measured on RAW risk: comparing
            # against accounted (which carries the friction
            # reserve) let a breakeven stop widen back inside
            # the reserve (risk/sizing lane 2026-12-13).
            layer.stop = old_stop
            raise ValueError(
                f"stop move widens risk for layer "
                f"{_pool_label(layer_id)}: "
                f"{old_raw} -> {new_risk}")
        # Friction re-clamped at use (risk4): a mutated
        # friction_frac=-100 refunded 100x the tightening and
        # minted full headroom under a still-open layer.
        _friction_raw = getattr(self, "friction_frac", None)
        try:
            friction = min(Decimal(1), max(
                Decimal(0), _pool_D(_friction_raw)))
        except ValueError:
            friction = Decimal(1) \
                if type(_friction_raw) is Fraction \
                else FRICTION_FRAC
        # Order6c: a refund is earned ONLY by a raw-risk
        # tightening, and only on the raw drop.  The old form
        # (new + friction*(accounted-new)) refunded on EVERY
        # sync of the same stop: the breakeven reserve
        # evaporated geometrically (62.5 -> 3.125 -> 0.156)
        # each time reconcile re-synced the unchanged broker
        # stop, minting the reserve as headroom.  A profit-side
        # epsilon tighten (raw already 0) refunded it too.
        with localcontext() as ctx:
            ctx.prec = 300
            if new_risk < old_raw:
                layer.accounted = max(
                    new_risk,
                    old - (Decimal(1) - friction)
                    * (old_raw - new_risk))
            else:
                layer.accounted = old
            return old - layer.accounted

    def book_external_stop(self, layer_id: str, new_stop) -> Decimal:
        with self._locked():
            return self._book_external_stop_locked(
                layer_id, new_stop)

    def _book_external_stop_locked(self, layer_id: str,
                                   new_stop) -> Decimal:
        """Book a broker stop the ENGINE did not move (order5c).

        ``move_stop`` is tightening-only for engine moves, but an
        owner/broker-side widening is reality: ignoring it kept
        the old tight consumption and minted layer headroom
        against a wider real stop.  This books the widened raw
        risk (budget unchanged, headroom falls); a tightening
        external move delegates to ``move_stop`` so the friction
        reserve still applies.  Geometry is enveloped: a stop
        more than 50% of entry away on either side is corrupt,
        never a full refund (short stop=1 / long stop=1e308
        released the whole pool)."""
        sane = self._sane_layers()
        if sane is None:
            raise ValueError(
                f"unreadable pool ledger for layer {_pool_label(layer_id)}")
        layer = self._get_layer(sane, layer_id)
        snap = self._ledger_snapshot(sane)
        try:
            new_stop_d = _pool_D(new_stop)  # junk: ValueError, by contract
        except BaseException as exc:
            if self._ledger_changed(snap):
                self._ledger_restore(snap)
            if not isinstance(exc, ValueError):
                raise
            # Sanitized (size10c): D()'s error echoes the
            # raw stop, which may be secret-shaped text.
            raise ValueError(
                "unreadable stop for layer "
                f"{_pool_label(layer_id)}") from None
        if self._ledger_changed(snap):
            self._ledger_restore(snap)
            raise ValueError(
                f"pool ledger changed mid-move for {_pool_label(layer_id)}")
        entry = _pool_D(dict.get(layer.__dict__, "entry"))
        with localcontext() as ctx:
            ctx.prec = 300
            _implausible = abs(entry - new_stop_d) > entry / 2
        if new_stop_d <= 0 or entry <= 0 or _implausible:
            raise ValueError(
                f"implausible external stop for layer "
                f"{_pool_label(layer_id)}")
        _dir = _pool_direction(dict.get(layer.__dict__, "direction"))
        with localcontext() as ctx:
            ctx.prec = 300
            _adverse = (entry - new_stop_d) * _dir \
                if _dir is not None else None
        if _adverse is not None and Decimal(0) < _adverse \
                < _pool_D(dict.get(layer.__dict__, "tick_size")):
            raise ValueError(
                f"sub-tick external stop for layer "
                f"{_pool_label(layer_id)}")
        old_raw = layer.raw_risk()
        try:
            old_accounted = max(Decimal(0),
                                D(dict.get(layer.__dict__, "accounted")),
                                old_raw)
        except ValueError:
            old_accounted = old_raw
        old_stop = dict.get(layer.__dict__, "stop")
        layer.stop = new_stop_d
        try:
            new_risk = layer.raw_risk()
        except ValueError:
            layer.stop = old_stop
            raise
        if new_risk <= old_raw:
            layer.stop = old_stop
            # Pass the validated Decimal snapshot, never the raw
            # object (size7a TOCTOU): move_stop re-reading a
            # flipping stop claimed profit-side geometry the
            # envelope above had refused, refunding the pool.
            return self.move_stop(layer_id, new_stop_d)
        # Widening never mints headroom (size8a): accounted was
        # reset to the new raw risk, so widening from breakeven
        # (reserve 50 booked) to raw 10 dropped consumption
        # 50 -> 10 while risk ROSE.  The friction reserve is
        # released only by raw tightening, never by widening.
        layer.accounted = max(new_risk, old_accounted)
        with localcontext() as ctx:
            ctx.prec = 300
            return old_raw - new_risk

    def remove(self, layer_id: str) -> Decimal:
        with self._locked():
            return self._remove_locked(layer_id)

    def _remove_locked(self, layer_id: str) -> Decimal:
        """Close out a layer; returns the consumption released."""
        sane = self._sane_layers()
        if sane is None:
            return Decimal(0)
        try:
            layer = dict.pop(sane, _layer_key(layer_id), None)
        except Exception:  # noqa: BLE001 - unreadable id/container
            return Decimal(0)
        if layer is None:
            return Decimal(0)
        # Released amount re-sanitized (size4d): a mutated
        # accounted (NaN/negative/past-float) must not journal
        # as inf or negative released risk.
        released = Decimal(0)
        for candidate in (lambda: D(dict.get(layer.__dict__, "accounted")),
                          lambda: layer.raw_risk()):
            try:
                value = candidate()
            except Exception:  # noqa: BLE001 - unreadable part
                value = Decimal(0)
            released = max(released, value)
        return min(Decimal("1.7976931348623157e308"), released)

    def resize_stop_distance(self, layer_id: str) -> Decimal:
        with self._locked():
            return self._resize_stop_distance_locked(layer_id)

    def _resize_stop_distance_locked(self, layer_id: str) -> Decimal:
        sane = self._sane_layers()
        if sane is None:
            raise ValueError(
                f"unreadable pool ledger for layer {_pool_label(layer_id)}")
        layer = self._get_layer(sane, layer_id)
        with localcontext() as ctx:
            ctx.prec = 300
            dist = abs(D(dict.get(layer.__dict__, "entry"))
                       - D(dict.get(layer.__dict__, "stop")))
        if dist > Decimal("1.7976931348623157e308"):
            raise ValueError(
                f"unreadable layer {_pool_label(layer_id)}")
        return dist
