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
import binascii
import calendar
import codecs
import functools
import html
import json
import math
import re
import sys
import threading
import time
import types
import unicodedata
import urllib.parse
from collections import ChainMap, deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, timedelta
from datetime import time as _time_type
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from fractions import Fraction

from ..finite import clamp_finite as _clamp_finite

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
# Import-time capture for the core seams (size12a): a spec
# getter callback rebinding _VOL_CEIL/_MONEY_MAX mid-snapshot
# sized 1e9 lots past the ceiling every later reader sees.
# Core functions take this tuple as a default argument; the
# module globals remain for the Kelly/pool seams.
_CORE_BOUNDS = (_MONEY_MAX, _VOL_MIN_FLOOR, _VOL_CEIL,
                _TICK_SIZE_MIN, _TICK_SIZE_MAX,
                _TICK_VALUE_MIN, _TICK_VALUE_MAX,
                _TICK_RATIO_MIN, _TICK_RATIO_MAX)
_KELLY_ROW_CAP = 200_000
# Total row keys scanned per kelly_fraction call (size11b):
# 2,000 rows x 512 junk keys cost ~6.7s of twin scanning on the
# order path.  Honest rows carry ~11 keys and the live caller
# caps at 50k rows (~550k keys); past the budget the evidence
# is truncated and cannot prove edge — cold start.
_KELLY_KEY_BUDGET = 1_200_000

# Callback pin/restore (size16a audit): a property /
# descriptor getter rebinding the judge/vocab globals
# mid-judgment minted the size and persisted for every
# later judge.  Originals are captured once at module
# load (end of file) and restored on judge entry and
# after every getter.
_JUDGES16 = None


def _restore_judges16():
    if _JUDGES16:
        _g = globals()
        for _name, _value in _JUDGES16:
            if _g.get(_name) is not _value:
                _g[_name] = _value


import hashlib as _hashlib17
import secrets as _secrets17

_CACHE_SEAL17 = _secrets17.token_bytes(32)


def _cache_check(key, value, _seal=_CACHE_SEAL17,
                 _blake=_hashlib17.blake2b):
    # Sealed per-process checksum (sizing17a): the old
    # public hash((key, repr(value))) formula let a
    # planted cache entry sealed with it widen every
    # later judge; a keyed digest captured by value
    # recomputes instead.  Plain entries never serve.
    return _blake(
        repr(key).encode() + repr(value).encode(),
        digest_size=16, key=_seal).digest()


def _cache_get16(cache, key):
    hit = cache.get(key)
    if type(hit) is tuple and len(hit) == 2 \
            and hit[1] == _cache_check(key, hit[0]):
        return hit[0]
    return None


def _cache_put16(cache, key, value):
    if len(cache) >= 8192:
        cache.clear()
    cache[key] = (value, _cache_check(key, value))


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
                   "value_per_tick", "tick_worth", "tick_amount",
                   "tick_val"),
    "volume_min": ("min_volume", "volume_minimum",
                   "minimum_volume", "volume_mins", "min_lot",
                   "minimum_lot", "lot_min", "vol_min",
                   "min_vol"),
    "volume_max": ("max_volume", "volume_maximum",
                   "maximum_volume", "max_lot", "maximum_lot",
                   "lot_max", "vol_max", "max_vol"),
    "volume_step": ("step_volume", "volume_steps", "lot_step",
                    "step_size", "volume_increment",
                    "lot_increment", "vol_step"),
    "min_volume": ("volume_min", "volume_minimum",
                   "minimum_volume", "min_lot", "minimum_lot"),
    "max_volume": ("volume_max", "volume_maximum",
                   "maximum_volume", "max_lot", "maximum_lot"),
    "step": ("volume_step", "step_volume", "lot_step",
             "step_size", "volume_increment"),
    "limit": ("volume_limit", "volume_limits", "limit_volume",
              "max_open_volume"),
    "leverage": ("leverages", "account_leverage",
                 "margin_leverage", "lev"),
    "margin": ("margins", "margin_required", "required_margin",
               "initial_margin", "margin_initial", "margin_req",
               "margin_needed", "margin_requirement"),
    "contract_size": ("trade_contract_size", "contract_sizes",
                      "contract_value"),
    "currency_profit": ("profit_currency",),
    "currency_margin": ("margin_currency",),
    "currency_base": ("base_currency",),
    "account_currency": ("currency_account",),
    # Plain demo/trade + canonical symbol extras (size12a):
    # is_demo=False / account_type="real" / trade_allowed=
    # False / junk spread beside an ok size is a second,
    # contradictory broker read another reader refuses on.
    "point": ("price_point",),
    "digits": ("price_digits", "decimal_digits", "decimals"),
    "spread": ("spread_points",),
    "swap_long": ("long_swap",),
    "swap_short": ("short_swap",),
    "spread_float": ("floating_spread",),
    "trade_allowed": ("trading_allowed", "trade_enabled",
                      "trading_enabled", "is_tradable",
                      "tradable"),
    "trade_mode": ("trading_mode", "symbol_trade_mode",
                   "trade_status", "symbol_status",
                   "market_status"),
    "is_demo": ("demo", "demo_account"),
    # Demo/connected/healthy/ok synonyms (size15a): a
    # connected=False / healthy=False / ok=False extra beside
    # an ok size is the disconnected broker read in other
    # words; forged authority (official_connected) strips to
    # the same claim in _canon_variants.
    "connected": ("is_connected", "connection_ok"),
    "healthy": ("is_healthy", "health_ok"),
    "ok": ("is_ok", "status_ok"),
    "account_type": ("trade_type", "account_mode",
                     "account_kind"),
    "verdict": ("decision", "status", "outcome", "verdicts",
                "state"),
    "lots": ("volume", "quantity", "lot", "vol", "qty"),
    "raw_lots": ("raw_volume", "raw_quantity"),
    "risk_money": ("risk", "authorized_risk", "risk_amount"),
    "realized_risk": ("exposure", "estimated_stop_exposure",
                      "realized"),
    "drag": ("drag_amount",),
    "min_override": ("override", "floored", "min_floored"),
}
_PAIRWISE_TWINS = frozenset(
    {"leverage", "margin", "contract_size", "currency_profit",
     "currency_margin", "currency_base", "account_currency",
     "point", "digits", "spread", "swap_long", "swap_short",
     "spread_float", "trade_allowed", "trade_mode", "is_demo",
     "account_type", "connected", "healthy", "ok"})
_TWIN_CANON_CACHE: dict = {}
# Frozen copy captured in default arguments (size12a): a spec
# getter clearing _TWIN_SYNONYMS / the canon cache / rebinding
# _PAIRWISE_TWINS mid-snapshot re-judged its own dissent clean.
_TWIN_SYNONYMS_FROZEN = {k: tuple(v)
                         for k, v in _TWIN_SYNONYMS.items()}


def _twin_canon_map(fields, _syn=_TWIN_SYNONYMS_FROZEN,
                    _cache={}) -> dict:  # noqa: B006 - import capture
    key = tuple(sorted(fields))
    hit = _cache.get(key)
    if type(hit) is tuple and len(hit) == 2 \
            and hit[1] == _cache_check(key, hit[0]):
        return hit[0]
    if True:
        mapping = {}
        for field_name in fields:
            for name in (field_name,
                         *_syn.get(field_name, ())):
                # Plural + currency/symbol affix dress is the
                # same twin (size11a/12a): volume_max_usd,
                # usd_tick_value, xauusd_volume_min beside the
                # exact field is a second ceiling/value.
                for dressed in (
                        name, name + "s",
                        "usd_" + name, "xauusd_" + name,
                        "gold_" + name, name + "_usd",
                        name + "_xauusd", name + "_usds"):
                    mapping[_canon_row_key(dressed)] = field_name
        _cache[key] = (mapping, _cache_check(key, mapping))
    return mapping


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
            # datetime/date/timedelta class constants (size13a):
            # min/max/resolution walked as nested dissent and
            # declined every honest timestamp extra (min is
            # self-referential through the class).
            if cls.__module__ == "datetime" and k in (
                    "min", "max", "resolution"):
                continue
            if isinstance(k, str) and len(k) <= 128:
                items.setdefault(k, v)
        # Slot storage (size12a): a nested __slots__ object
        # carried volume_max=0.01 with no __dict__ to scan.
        slots = vars(cls).get("__slots__")
        if isinstance(slots, str):
            slots = (slots,)
        if isinstance(slots, (list, tuple)):
            for k in slots:
                if not isinstance(k, str) or k in items \
                        or k.startswith("_"):
                    continue
                try:
                    items[k] = object.__getattribute__(obj, k)
                except Exception:  # noqa: BLE001,S112 - unset slot
                    continue
                finally:
                    _restore_judges16()
    return items


# Honest telemetry extras (size12a brief): session_* stats,
# pin_bar, token_count, sweep_index and planned_targets ride
# sizing records and carry no sizing claim — their subtrees
# abstain whole.  Secret-named extras beside them refuse.
_HONEST_EXTRA_NAMES = ("pin_bar", "token_count", "sweep_index",
                       "planned_targets", "fencing_token")
_SECRET_EXTRA_NAMES = (
    "token", "session_id", "password", "passwd", "pass",
    "pwd", "api_key",
    "apikey", "secret", "pin", "otp", "cookie",
    "authorization", "credential", "credentials",
    "private_key", "seed_phrase", "recovery_phrase",
    "passcode", "cvv", "iban", "auth_code", "mnemonic")
# Honest pass/pwd telemetry (size15a): pass_rate / pwd_index /
# pass_count carry a rate/index/count, never a credential —
# unless the value itself is secret-shaped, when the label
# is credential dress.
_TELEMETRY_NAMES = ("pass_rate", "pwd_index", "pass_count",
                    "pwd_count", "pwd_changed_at")


def _secret_shaped_value(val) -> bool:
    return isinstance(val, str) and bool(re.fullmatch(
        r"[A-Za-z0-9_-]{8,128}", str.__str__(val))) and any(
        c.isdigit() for c in str.__str__(val)) and any(
        c.isalpha() for c in str.__str__(val))
# Plain-English sizing dissent (size12a): a note/message/
# detail claim beside an ok size another reader refuses on.
_PHRASE_NEGATIVE = re.compile(
    r"\b(insufficient margin|margin insufficient|"
    r"margin\s*[:=]?\s*insufficient|insufficient funds|"
    r"not enough margin|no money|no margin|margin call|"
    r"trading (?:is )?disabled|trade (?:is )?disabled|"
    r"market (?:is )?closed|"
    r"symbol (?:is )?disabled|not tradable|do not trade|"
    r"don'?t trade|skip(?:ped)? (?:this|the) trade|"
    r"declin\w+|reject\w+|real account|live account|"
    r"not (?:a )?demo|volume limit exceeded|"
    r"disconnected|not connected|not ok|unhealthy|"
    r"not healthy|offline|connection lost|"
    r"(?:decision|verdict|status|outcome|state)\s*"
    r"(?:is|=|:)?\s*(?:skip|declin\w+|reject\w+|disabled|"
    r"closed))\b|^\s*(?:skip|declined|rejected|disabled)"
    r"\s*$")
_PHRASE_NEGATIVE_SQUASHED = re.compile(
    r"insufficientmargin|margininsufficient|"
    r"insufficientfunds|notconnected|notok|disconnected|"
    r"unhealthy|nothealthy|notdemo|realaccount|"
    r"liveaccount|marketclosed|tradingdisabled|"
    r"tradedisabled|donottrade|nottradable|marginall|"
    r"margincall|decision(skip|declin|reject)|"
    r"verdict(skip|declin|reject)|"
    r"status(skip|declin|reject|disabled|closed)")
# Plain numeric claims: phrase -> candidate value fields.
_PHRASE_NUMERIC = (
    (("volume_max", "max_volume"),
     (r"(?:volume max(?:imum)?|max(?:imum)? volume|"
      r"max(?:imum)? lot|volume capped|volume cap)")),
    (("volume_min", "min_volume"),
     (r"(?:volume min(?:imum)?|min(?:imum)? volume|"
      r"min(?:imum)? lot)")),
    (("volume_step", "step"),
     r"(?:volume step|lot step|step size)"),
    (("tick_value",), r"(?:tick value|value per tick)"),
    (("tick_size",), r"tick size"),
    (("margin",), r"(?:margin required|required margin)"),
    (("leverage",), r"leverage"),
    (("lots",), r"lots?"),
    (("risk_money",), r"(?:risk money|authorized risk)"),
    (("realized_risk",), r"(?:realized risk|stop exposure)"),
)


_WORD_NUMBERS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4,
    "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15,
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
    "hundred": 100, "thousand": 1000}
# Secret text inside a string extra (size13a): a note carrying
# "password=..." beside an ok size is credential evidence
# riding the record, same as a secret-named key.  Honest
# token_count / fencing_token / <redacted> dress survives.
_SECRET_PHRASE = re.compile(
    r"\b(bearer\s+\S{8,}|sk[-_](?:live|test)[-_]"
    r"[A-Za-z0-9]{8,}|gh[pousr]_[A-Za-z0-9]{8,}"
    r"|github_pat_[A-Za-z0-9_]{8,}"
    r"|(?:AKIA|ASIA)[A-Z0-9]{16}"
    r"|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}"
    r"\.[A-Za-z0-9_-]{4,})\b"
    r"|\b(password|passwd|passcode|api[ _-]?key|secret|"
    r"cookie|credentials?|private[ _-]?key|seed phrase|"
    r"recovery phrase|mnemonic|"
    r"(?<!fencing[ _])token(?![ _]count))\b\s*"
    r"(?:is|=|:)?\s*"
    r"(?!<redacted>|\[redacted\]|redacted\b)\S{4,}"
    # Bare pass/pwd dress (size15a): pass=<secret> rode
    # beside an ok size; honest pass rate / pwd index
    # telemetry (numeric value) survives, a secret-shaped
    # value under the telemetry label does not.
    r"|\b(?:pass|pwd)\s*(?:is|=|:)\s*"
    r"(?!<redacted>|\[redacted\]|redacted\b)\S{4,}"
    r"|\b(?:pass|pwd)\s+"
    r"(?=[A-Za-z0-9_-]{8,}\b)(?=\S*\d)\S+"
    r"|\b(?:pass|pwd) (?:rate|index|count)\s+"
    r"(?=[A-Za-z0-9_-]{8,}\b)(?=\S*\d)\S+")


def _phrase_flat(text: str) -> str:
    """Phrase text folded for claim matching (size13a):
    zero-width/format marks, homoglyphs and JSON quoting
    ('{"volume_max":0.01}') respelled plain dissent past the
    flat regexes."""
    folded = "".join(
        _ROW_CONFUSABLES.get(
            ch, _KEY_CONFUSABLES.get(ch, ch))
        for ch in _fold_letter_dress(
            unicodedata.normalize("NFKD", text))
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me"))
    # Chunk separators (size15a): volume.max / decision;skip
    # / insufficient|margin respelled the phrase past the
    # flat regexes.  Only between letters — the dot in a
    # numeric claim (0.01) is not a separator.
    flat = re.sub(r"(?<=[a-z])[_\-./:;|]+(?=[a-z])", " ",
                  folded.lower())
    flat = re.sub(r"[_\-]+", " ", flat)
    return re.sub(r"[\"\'`]", " ", flat)


# __getitem__/get value fabrication is NOT here: stored-
# value doctrine (size6a) counts the stored r_net under a
# lying __getitem__; iteration/key protocols yielding
# claims that are not stored at all are the lie (size14a).
_LIE_PROTOCOLS = ("__iter__", "__len__",
                  "__contains__", "__reversed__", "keys",
                  "items", "values")


def _container_lies(val, base) -> bool:
    """Container subclass whose iteration/access protocol
    disagrees with its stored content (size14a): stored
    agreement with __iter__/items() yielding dissent sized
    clean here while every iterating reader saw the second
    claim.  Stdlib container types keep their protocols."""
    if type(val) is base:
        return False
    import collections
    if type(val) in (collections.OrderedDict,
                     collections.defaultdict,
                     collections.Counter):
        return False
    for cls in type(val).__mro__:
        if cls is base or cls is object:
            break
        if any(name in vars(cls) for name in _LIE_PROTOCOLS):
            return True
    return False


def _subclass_attrs(val):
    """Stored instance attrs of a scalar/container subclass
    (size14a): an AttrList/AttrFloat carrying result="loss"
    in __dict__ hid the second claim from every stored-
    content walk.  Plain types and empty attrs claim none."""
    if type(val) in (str, bytes, bytearray, bool, int, float,
                     Decimal, Fraction, list, tuple, set,
                     frozenset, dict, date, _time_type,
                     timedelta) or val is None:
        return {}
    stored = getattr(val, "__dict__", None)
    if not isinstance(stored, dict) or not dict.__len__(stored):
        return {}
    items = {}
    for k in dict.keys(stored):
        if isinstance(k, str) and len(str.__str__(k)) <= 128:
            items[str.__str__(k)] = dict.__getitem__(stored, k)
    return items


def _descriptor_items(obj, exclude=()):
    """Descriptor claims on an object (size15a): a property
    official_volume_max=0.01 / connected=False / note=
    "insufficient margin" beside the exact fields was dropped
    whole by the stored-items read while every getattr reader
    saw the second claim.  Read twice; a flip or a raise is
    unreadable evidence (None).  Plain methods are not
    claims; the exact fields the caller snapshots itself
    are excluded by name."""
    items = {}
    seen = set()
    for cls in type(obj).__mro__:
        if cls in (object, dict, list, tuple, set, frozenset,
                   str, bytes, bytearray, bool, int, float,
                   Decimal, Fraction, deque, ChainMap):
            continue
        for name, attr in vars(cls).items():
            if name in seen or name in exclude \
                    or name.startswith("_") \
                    or not isinstance(name, str) \
                    or len(name) > 128:
                continue
            seen.add(name)
            if isinstance(attr, (classmethod, staticmethod)) \
                    or type(attr).__name__ == "function" \
                    or not hasattr(attr, "__get__") or (
                    callable(attr)
                    and not isinstance(attr, property)
                    and "__get__" not in vars(type(attr))):
                continue
            try:
                first = getattr(obj, name)
                # Sizing17a: a descriptor getter that
                # rebinds a judge mid-read is unreadable
                # evidence, never a clean claim (restore
                # in finally still pins later verdicts).
                if _JUDGES16 and any(
                        globals().get(_n17) is not _v17
                        for _n17, _v17 in _JUDGES16):
                    return None
                _restore_judges16()
                second = getattr(obj, name)
                if _JUDGES16 and any(
                        globals().get(_n17) is not _v17
                        for _n17, _v17 in _JUDGES16):
                    return None
            except Exception:  # noqa: BLE001 - unreadable
                return None
            finally:
                _restore_judges16()
            if type(first) is not type(second) or (
                    isinstance(first, (str, bytes, bool, int,
                                       float, Decimal,
                                       Fraction, type(None)))
                    and first != second):
                return None
            items[name] = first
            if len(items) > 128:
                return None
    return items


def _twin_scan(obj, values: dict, exact_names,
               _pairwise_names=_PAIRWISE_TWINS,
               _honest_names=_HONEST_EXTRA_NAMES,
               _secret_names=_SECRET_EXTRA_NAMES,
               _phrase_globals=(_PHRASE_NEGATIVE,
                                _SECRET_PHRASE,
                                _PHRASE_NUMERIC,
                                _WORD_NUMBERS)) -> dict | None:
    """Dissenting stored twins beside ``values`` (size11a).

    Returns the pairwise-group values found, or None on any
    dissent: a synonym/plural/affix/abbreviation/encoded twin
    (or a stored exact field shadowed by a property) whose
    stored value disagrees with the snapshot sizing is about
    to use, an unreadable twin, or pairwise synonyms
    disagreeing with each other.  Coherent twins pass — same
    fact, other words.

    Size12a: the same dissent nested/wrapped under an innocent
    extra field (detail={"volume_max": 0.01}, NS/list/tuple/
    set wrappers, a generator, cyclic/deep containers), in
    plain English ("volume max is 0.01", "insufficient
    margin"), as plain demo/trade dissent (is_demo=False,
    account_type="real", trade_allowed=False) or secret-named
    extras sized clean beside the exact fields.  A bounded
    walker judges nested containers/objects; honest extras
    (session_*, pin_bar, token_count, sweep_index,
    planned_targets) abstain whole.
    """
    items = _stored_items(obj)
    if items is None:
        return None
    # Descriptor extras beside the exact fields (size15a);
    # SizingResult.ok is the gate itself, never a claim.
    _exclude = set(exact_names)
    if type(obj).__name__ == "SizingResult":
        _exclude.add("ok")
    _desc = _descriptor_items(obj, _exclude)
    if _desc is None:
        return None
    for _name, _val in _desc.items():
        items.setdefault(_name, _val)
    canon_map = _twin_canon_map(values.keys())
    pairwise: dict = {}
    # Frozen at import (size14a): a spec getter flipping
    # the honest/secret/phrase globals mid-snapshot
    # re-judged its own dissent clean, same shape size12a
    # froze the twin synonyms against.
    honest_canons = {_canon_row_key(n)
                     for n in _honest_names}
    secret_canons = {_canon_row_key(n)
                     for n in _secret_names}
    (_phrase_negative, _secret_phrase, _phrase_numeric,
     _word_numbers) = _phrase_globals
    session_canon = _canon_row_key("session")

    def judge(field_name, raw, is_exact):
        """True = coherent claim, False = dissent."""
        if field_name in _pairwise_names:
            value = _pairwise_value(field_name, raw)
            if value is _PAIRWISE_JUNK:
                return False
            if field_name in pairwise \
                    and pairwise[field_name] != value:
                return False
            pairwise[field_name] = value
            return True
        expected = values[field_name]
        if isinstance(expected, bool):
            return type(raw) is bool and raw == expected
        if isinstance(expected, str):
            return isinstance(raw, str) and _canon_row_key(raw) \
                == _canon_row_key(expected)
        if expected is None:
            # No limit: a twin claiming a positive ceiling
            # sizing ignores is dissent; 0/None is "none".
            if raw is None:
                return True
            try:
                return _exact_D(raw) == 0
            except ValueError:
                return False
        if raw is None:
            return False
        try:
            return _exact_D(raw) == expected
        except ValueError:
            # Stored exact subnormal-tiny field (honest
            # min-floor raw) reads at its stored value.
            return bool(is_exact and isinstance(raw, Decimal)
                        and raw.is_finite()
                        and raw.copy_abs() < Decimal("5e-324")
                        and expected.copy_abs()
                        < Decimal("5e-324"))

    def phrase_dissent(text):
        """Plain-English claim in a string extra, in any dress
        (size13a): JSON/quoted keys, duplicate-key JSON (every
        claim judged), .01/+0.01/word-number claims, and
        encoded (rot13/base64/base32/hex) phrase respellings
        sized clean beside the exact fields."""

        # Sizing17a: a bare authority-stem compound
        # string (sealed_volume_max / sealed_lots in a
        # flag list) is the claim it spells, no value
        # needed; sealed_volume / registered_agent name
        # no stem and stay telemetry.
        # Sizing18 round18 note dress beside the spec:
        # authority-18 beside a sizing stem, bare
        # authority-18, dressed disconnected/halted
        # and secret dress dissent whole; honest
        # decreed volume / sworn session prose stands.
        _raw18 = text.strip()
        if _raw18.casefold() in _SIZ18_AUTH18 or (
                2 <= len(_raw18) <= 512 and (
                    _siz18_bad(_raw18, prose=True)
                    or (_siz18_identity(_raw18)
                    if " " not in _raw18 or not any(
                        len(_w18) > 1 and _w18.isalpha()
                        for _w18 in _raw18.split())
                    else None)
                    is not None
                    or _siz18_identity(
                        _raw18.split("=", 1)[0].strip())
                    in _SIZ18_SECRET)):
            return True
        for _tok17 in re.split(r"[^A-Za-z0-9_]+", text):
            _parts17 = [p for p in
                        _tok17.casefold().split("_") if p]
            if len(_parts17) >= 2 and _parts17[0] in \
                    _AUTHORITY15 and "".join(
                        _parts17[1:]) in _STEMS16:
                return True
        if len(text) > 2000:
            text = text[:2000]
        num = (r"([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)"
               r"(?:e[+-]?[0-9]+)?|"
               + "|".join(_word_numbers) + r")\b")
        flats = []
        for cand in _decoded_variants(text):
            flats.append(_phrase_flat(cand))
            # Zero-width as separator dress (size13a):
            # volume\u200bmax is volume max, pass\u200bword
            # is password — judge both readings.
            spaced = "".join(
                " " if unicodedata.category(ch) == "Cf" else ch
                for ch in cand)
            if spaced != cand:
                flats.append(_phrase_flat(spaced))
            # Chunked inside the word (size15a):
            # dis_con_nected spaced is "dis con nected";
            # the squashed reading is the dissent word.
            squashed = _phrase_flat(re.sub(
                r"(?<=[a-zA-Z])[_\-./:;|]+(?=[a-zA-Z])", "",
                cand))
            if squashed not in flats:
                flats.append(squashed)
            # NATO-glued phrase (size15a): the phonetic
            # reading of "insufficient margin" carries no
            # word boundary; judge the space-squashed flat
            # against the squashed dissent vocabulary.
            flats.append(re.sub(r"\s+", "", squashed))
        for flat in flats:
            if _phrase_negative.search(flat) \
                    or _secret_phrase.search(flat) \
                    or _PHRASE_NEGATIVE_SQUASHED.search(flat):
                return True
            for fields, pattern in _phrase_numeric:
                for match in re.finditer(
                        pattern + r"\s*(?:is|are|equals?|=|:|of|at)?"
                        r"\s*\$?\s*" + num, flat):
                    word = match.group(1)
                    try:
                        claim = D(_word_numbers[word]) \
                            if word in _word_numbers else D(word)
                    except ValueError:
                        return True
                    for field_name in fields:
                        if field_name in _pairwise_names \
                                and field_name in values:
                            if not judge(field_name, claim, False):
                                return True
                            break
                        if field_name in values:
                            expected = values[field_name]
                            if isinstance(expected, Decimal) \
                                    and claim != expected:
                                return True
                            break
            if "lots" in values and isinstance(
                    values["lots"], Decimal):
                for match in re.finditer(
                        num + r"\s*lots?\b", flat):
                    word = match.group(1)
                    claim = D(_word_numbers[word]) \
                        if word in _word_numbers else D(word)
                    if claim != values["lots"]:
                        return True
        return False

    budget = [512]
    stack: set = set()
    done: set = set()

    def walk_items(pairs, depth, top):
        for key, raw in pairs:
            budget[0] -= 1
            if budget[0] <= 0:
                return False
            if isinstance(key, bytes):
                key = key.decode("utf-8", "ignore")
            if not isinstance(key, str) \
                    or len(str.__str__(key)) > 128:
                # Unreadable key: its value may still carry a
                # nested claim; a scalar under it is junk.
                if not walk_value(raw, depth + 1):
                    return False
                continue
            key = str.__str__(key)
            if key.startswith("__") and key.endswith("__"):
                continue
            if _secret_identifier(key):
                return False
            variants = _canon_variants(key)
            # Sizing18 dressed stem / bare authority-18
            # extra beside the spec (dressed loss/lots/
            # token/demo, bare decreed) is a second
            # voice, never an ignored extra; a dressed
            # twin field itself judges by value below.
            _hit18 = _siz18_identity(key)
            if key.strip().casefold() in _SIZ18_AUTH18 \
                    or (_hit18 is not None and not (
                        variants & honest_canons) and not any(
                        v in canon_map for v in variants)):
                return False
            if variants & secret_canons or any(
                    v.endswith(suffix) for v in variants
                    for suffix in ("token", "password",
                                   "secret", "apikey",
                                   "sessionid", "cookie",
                                   "credential")) \
                    and not variants & honest_canons:
                return False
            if variants & honest_canons or any(
                    v.startswith(session_canon)
                    for v in variants):
                continue
            if _canon_row_key(key) in {
                    _canon_row_key(n)
                    for n in _TELEMETRY_NAMES} \
                    and _secret_shaped_value(raw):
                return False
            field_name = None
            for variant in variants:
                if variant in canon_map:
                    field_name = canon_map[variant]
                    break
            if field_name is not None:
                is_exact = top and key == field_name \
                    and key in exact_names
                if not judge(field_name, raw, is_exact):
                    return False
                continue
            if callable(raw):
                # Callback extra (size15a): a stored lambda
                # claiming dissent when called was dropped
                # whole; unreadable without running it, it
                # refuses like a generator wrapper.
                return False
            if not walk_value(raw, depth + 1):
                return False
        return True

    def walk_value(raw, depth):
        if depth > 5:
            return False
        attrs = _subclass_attrs(raw)
        if attrs and not walk_items(
                list(attrs.items()), depth + 1, False):
            return False
        if isinstance(raw, str):
            return not phrase_dissent(str.__str__(raw))
        if isinstance(raw, bytes):
            return not phrase_dissent(
                raw.decode("utf-8", "ignore"))
        if raw is None or isinstance(
                raw, (bool, int, float, Decimal, Fraction)):
            return True
        if type(raw) in (date, _time_type, timedelta) or (
                isinstance(raw, date)
                and type(raw).__module__ == "datetime"):
            # Honest timestamp extra (size13a): exact datetime
            # dress is a scalar; its tzinfo is never consulted,
            # so an evil tzinfo cannot run or dissent here.  A
            # tzinfo OBJECT stored as a field is scanned as an
            # object below and its stored dissent declines.
            return True
        if isinstance(raw, deque):
            # Stored deque contents (size15a): honest deque
            # extras declined unreadable, dissenting ones
            # only by accident of the same refusal.
            if _container_lies(raw, deque):
                return False
            elements = list(deque.__iter__(raw))
            if len(elements) > 512:
                return False
            return walk_container(
                raw, depth,
                lambda: [(None, v) for v in elements])
        if type(raw).__name__ == "mappingproxy":
            pairs = list(raw.items())
            if len(pairs) > 512:
                return False
            return walk_container(raw, depth, lambda: pairs)
        if isinstance(raw, ChainMap):
            maps = vars(raw).get("maps") or []
            if len(maps) > 50:
                return False
            return walk_container(
                raw, depth,
                lambda: [(None, m) for m in maps])
        if isinstance(raw, dict):
            if dict.__len__(raw) > 512 or _container_lies(
                    raw, dict):
                return False
            return walk_container(
                raw, depth,
                lambda: [(k, dict.__getitem__(raw, k))
                         for k in dict.keys(raw)])
        if isinstance(raw, tuple) and isinstance(
                getattr(type(raw), "_fields", None), tuple):
            # Namedtuple field names are twin names (size13a):
            # NT(volume_max=0.01) walked as a bare 0.01 value.
            if tuple.__len__(raw) > 512 or _container_lies(
                    raw, tuple):
                return False
            fields = type(raw)._fields
            return walk_container(
                raw, depth,
                lambda: list(zip(fields, tuple.__iter__(raw))))
        if isinstance(raw, (list, tuple, set, frozenset)):
            base = (list if isinstance(raw, list) else
                    tuple if isinstance(raw, tuple) else
                    set if isinstance(raw, set) else frozenset)
            if base.__len__(raw) > 512 or _container_lies(
                    raw, base):
                return False
            elements = list(
                list.__iter__(raw)
                if isinstance(raw, list) else
                tuple.__iter__(raw)
                if isinstance(raw, tuple) else
                set.__iter__(raw)
                if isinstance(raw, set) else
                frozenset.__iter__(raw))
            return walk_container(
                raw, depth,
                lambda: [(None, v) for v in elements])
        if hasattr(type(raw), "__next__") \
                or hasattr(type(raw), "__iter__"):
            # Generator/iterator/custom iterable wrapper:
            # unreadable without running a callback.
            return False
        nested = _stored_items(raw)
        if nested is None:
            return False
        _desc = _descriptor_items(raw)
        if _desc is None:
            return False
        for _name, _val in _desc.items():
            nested.setdefault(_name, _val)
        if not nested:
            return True
        return walk_container(
            raw, depth, lambda: list(nested.items()))

    def walk_container(raw, depth, pairs_fn):
        ident = id(raw)
        if ident in stack:
            return False
        if ident in done:
            return True
        stack.add(ident)
        try:
            pairs = pairs_fn()
            try:
                snap = repr(pairs)[:16384]
            except Exception:  # noqa: BLE001 - unreadable
                return False
            ok = walk_items(pairs, depth, False)
            if ok:
                # Sizing17a rescan-after-mutation: a
                # descriptor read during the walk that
                # appended dissent to an already-walked
                # sibling container minted the verdict;
                # judge the final state, and a container
                # still mutating on rescan refuses.
                try:
                    pairs2 = pairs_fn()
                    snap2 = repr(pairs2)[:16384]
                except Exception:  # noqa: BLE001
                    return False
                if snap2 != snap:
                    done.clear()
                    ok = walk_items(pairs2, depth, False)
                    if ok and repr(pairs_fn())[:16384] \
                            != snap2:
                        ok = False
        finally:
            stack.discard(ident)
        if ok:
            done.add(ident)
        return ok

    if not walk_items(list(items.items()), 0, True):
        return None
    return pairwise


_PAIRWISE_JUNK = object()


def _pairwise_value(field_name, raw):
    """Normalized pairwise claim, or _PAIRWISE_JUNK (size12a).

    Currency roles read as codes; demo/trade claims must be
    the demo/tradable fact; spread/swap/point/digits are
    present-but-junk canonical extras when unreadable."""
    if field_name in ("trade_allowed", "is_demo",
                      "connected", "healthy", "ok"):
        if raw is True:
            return True
        if isinstance(raw, str) and _canon_row_key(raw) in (
                "demo", "connected", "healthy", "ok",
                "onllne", "yes", "true", "actlve"):
            return True
        return _PAIRWISE_JUNK
    if field_name == "spread_float":
        return raw if type(raw) is bool else _PAIRWISE_JUNK
    if field_name == "account_type":
        if not isinstance(raw, str):
            return _PAIRWISE_JUNK
        word = _canon_row_key(raw)
        return "demo" if word == _canon_row_key("demo") \
            else _PAIRWISE_JUNK
    if field_name == "trade_mode":
        if type(raw) is int:
            return {1: "longonly", 2: "shortonly",
                    4: "full"}.get(int.__int__(raw),
                                     _PAIRWISE_JUNK)
        if isinstance(raw, str):
            word = _canon_row_key(raw)
            return {_canon_row_key(k): v for k, v in (
                    ("full", "full"), ("open", "full"),
                    ("enabled", "full"), ("active", "full"),
                    ("longonly", "longonly"),
                    ("shortonly", "shortonly"))}.get(
                        word, _PAIRWISE_JUNK)
        return _PAIRWISE_JUNK
    if field_name == "digits":
        if isinstance(raw, bool) or not isinstance(raw, int) \
                or not 0 <= int.__int__(raw) <= 8:
            return _PAIRWISE_JUNK
        return int.__int__(raw)
    if field_name.startswith(("currency", "account")):
        if not isinstance(raw, str) \
                or not str.__str__(raw).strip():
            return _PAIRWISE_JUNK
        return str.__str__(raw).strip().upper()
    try:
        value = _exact_D(raw)
    except ValueError:
        return _PAIRWISE_JUNK
    if field_name in ("swap_long", "swap_short"):
        return value
    if value < 0 or (field_name not in ("margin", "spread")
                     and value == 0):
        return _PAIRWISE_JUNK
    return value

_SCAN_PAIRWISE_KEYS = (
    "leverage", "margin", "contract_size", "currency_profit",
    "currency_margin", "currency_base", "account_currency",
    "point", "digits", "spread", "swap_long", "swap_short",
    "spread_float", "trade_allowed", "trade_mode", "is_demo",
    "account_type", "connected", "healthy", "ok")


def _scan_values(base: dict) -> dict:
    """Exact values plus every pairwise claim field (size12a):
    nested/plain leverage/margin/currency/contract/demo/trade
    dissent judges at every core seam, not only the spec."""
    return {**base, **{k: None for k in _SCAN_PAIRWISE_KEYS
                       if k not in base}}


def _tick_ok(tick_size: Decimal, tick_value: Decimal,
             _bounds=_CORE_BOUNDS) -> bool:
    # Ratio exact (size10a): 60-digit division still rounded a
    # 62-64 digit tick_value a hair past the ratio ceiling INTO
    # the envelope; Fraction comparison cannot round.
    if not tick_size:
        return False
    ratio = Fraction(tick_value) / Fraction(tick_size)
    (_money, _vol_floor, _vol_ceil, _ts_min, _ts_max,
     _tv_min, _tv_max, _ratio_min, _ratio_max) = _bounds
    return (_ts_min <= tick_size <= _ts_max
            and _tv_min <= tick_value <= _tv_max
            and Fraction(_ratio_min) <= ratio
            <= Fraction(_ratio_max))


def _read_twice(getter, conv=None) -> Decimal:
    """Snapshot a spec/constraints field with a consistency
    re-read (size7a TOCTOU): a flipping property validated at one
    tick value and sized at another; two reads that disagree are
    unreadable evidence and raise into the caller's decline."""
    conv = conv or _exact_D
    try:
        first = conv(getter())
    finally:
        _restore_judges16()
    try:
        second = conv(getter())
    finally:
        _restore_judges16()
    if first != second:
        raise ValueError("flipping spec field")
    return first


def _read_twice_opt(getter, conv=None):
    """_read_twice for an optional field (VOLUME_LIMIT): None and
    a value are different reads; a flipping limit that showed
    None first silently dropped the broker ceiling (size9a)."""
    try:
        first = getter()
    finally:
        _restore_judges16()
    try:
        second = getter()
    finally:
        _restore_judges16()
    conv = conv or _exact_D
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


def _exact_D(x) -> Decimal:
    """D() exact for core seams (size13a): an inexact Fraction
    rounded at prec60 INTO the envelope — risk a hair past
    1e15, a stop a hair below one tick, volume_max a hair
    past 1e7 all sized clean.  Exact Fraction dress (1/2,
    2/100) still sizes; inexact is unreadable core evidence."""
    out = D(x)
    if type(x) is Fraction and Fraction(out) != x:
        raise ValueError("inexact fraction for sizing core")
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
    def from_spec(cls, spec, *, limit=None,
                  _bounds=_CORE_BOUNDS) -> "VolumeConstraints":
        # limit=0/None = no limit (documented); a supplied-but-
        # unreadable limit ("", False, "junk") raises via D()
        # instead of silently dropping the broker ceiling (size4d:
        # limit="" previously became None = unlimited).
        _restore_judges16()
        lim = None
        if limit is not None:
            lim = _exact_D(limit)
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
        _vol_floor, _vol_ceil = _bounds[1], _bounds[2]
        if min_v < _vol_floor or max_v < min_v \
                or max_v > _vol_ceil \
                or not _vol_floor <= step_v <= _vol_ceil \
                or (lim is not None and lim > _vol_ceil):
            raise ValueError("corrupt volume constraints from spec")
        # Dissenting volume twins beside the exact fields
        # (size11a): volume_maximum=0.01 beside volume_max=50
        # is a second ceiling another reader trusts.
        if _twin_scan(spec, _scan_values(
                {"volume_min": min_v, "volume_max": max_v,
                 "volume_step": step_v, "limit": lim}),
                      {"volume_min", "volume_max",
                       "volume_step"}) is None:
            raise ValueError("dissenting volume twin in spec")
        # Final re-read (size13a): a descriptor flipping right
        # AFTER the snapshot gate minted constraints at the
        # pre-flip ceiling every later reader contradicts.
        if _snapshot_twice(lambda: (
                _read_twice(lambda: spec.volume_min),
                _read_twice(lambda: spec.volume_max),
                _read_twice(lambda: spec.volume_step))) \
                != (min_v, max_v, step_v):
            raise ValueError("flipping spec after gate")
        return cls(min_volume=min_v, max_volume=max_v,
                   step=step_v, limit=lim)


def quantize_down(raw: Decimal, step: Decimal,
                  _bounds=_CORE_BOUNDS) -> Decimal:
    """Floor ``raw`` to a whole number of steps (integer step-count
    arithmetic — exact in Decimal for any step)."""
    try:
        raw = _exact_D(raw)
    except ValueError:
        # Subnormal-tiny Decimal raw (tiny risk_money / sane
        # risk-per-lot) floats to 0.0, not inf: it quantizes to
        # zero steps and the caller's min floor trades (size4d).
        # Past-float-max / non-finite still raise via D().
        if not (isinstance(raw, Decimal) and raw.is_finite()
                and raw != 0
                and raw.copy_abs() < Decimal("5e-324")):
            raise
    step = _exact_D(step)
    if raw < 0:
        # Negative lots are degenerate evidence (size10a):
        # flooring -0.005 by 0.01 emitted -0.01, a step multiple
        # further from zero than the input.
        raise ValueError("degenerate quantize inputs: negative raw")
    if step <= 0 or step < Decimal("1e-12") \
            or step > Decimal("1e12") \
            or raw.copy_abs() > _bounds[0]:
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


def _core_bounds(_bounds=_CORE_BOUNDS):
    """Import-time core bounds (size12a): SizingResult.ok is a
    property with no default-arg seam of its own."""
    return _bounds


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
        # Snapshot once (size13a): a lots descriptor flipping
        # after the twin gate read ok at the pre-flip value
        # while downstream read the flipped lots.
        _verdict = self.verdict
        _lots = self.lots
        _raw = self.raw_lots
        _risk = self.risk_money
        _realized = self.realized_risk
        _drag = self.drag
        _override = self.min_override
        if not isinstance(_verdict, str) \
                or str.__str__(_verdict) != "ok" \
                or type(_override) is not bool:
            return False
        # Dissenting stored twins (size11a): decision="skip" /
        # volume=50 beside verdict/lots is a second verdict
        # another reader trusts.
        if _twin_scan(self, _scan_values({
                "verdict": _verdict, "lots": _lots,
                "raw_lots": _raw,
                "risk_money": _risk,
                "realized_risk": _realized,
                "drag": _drag,
                "min_override": _override}),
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
            lots = _f(_lots)
            raw = _f(_raw)
            risk = _f(_risk)
            realized = _f(_realized)
            drag = _f(_drag)
            # Re-read after the gate (size13a): fields must
            # still read at the snapshot values.
            if _f(self.lots) != lots or _f(self.raw_lots) != raw \
                    or _f(self.risk_money) != risk \
                    or _f(self.realized_risk) != realized \
                    or _f(self.drag) != drag \
                    or self.min_override is not _override \
                    or not isinstance(self.verdict, str) \
                    or str.__str__(self.verdict) != "ok":
                return False
        except ValueError:
            return False
        # Raw/lots coherence (size8a): quantization floors DOWN,
        # so lots > raw is possible ONLY on the min floor, and
        # that floor's realized risk always exceeds the
        # authorization.  A forged ok with lots=50 over raw=0.01
        # (or an override claim over raw=100) read ok before.
        # Realized/risk carries prec-60 arithmetic rounding
        # (~1e-58 honest), never a material excess.
        # Hair tolerance (size13a): prec60 honest rounding is
        # ~1e-58 relative; 1e-50 let a forged realized a
        # hair past the authorization read ok.
        _tol = Fraction(1, 10 ** 55)
        if _override:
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
        if _override:
            if raw <= 0:
                ratio_ok = False
            else:
                lhs = realized * raw
                rhs = risk * lots
                ratio_ok = abs(lhs - rhs) \
                    <= max(lhs, rhs) / 10 ** 50
        _money, _vol_floor, _vol_ceil = _core_bounds()[:3]
        return (Fraction(_vol_floor) <= lots
                <= Fraction(_vol_ceil) and raw >= 0
                and 0 < risk <= Fraction(_money)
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


def _dec_exact(fr: Fraction) -> Decimal:
    """Exact Decimal for a Fraction with 2/5-only denominator
    (every Decimal-derived step multiple); else prec-80."""
    den = fr.denominator
    twos = fives = 0
    while den % 2 == 0:
        den //= 2
        twos += 1
    while den % 5 == 0:
        den //= 5
        fives += 1
    if den != 1:
        with _arith_context(80):
            return Decimal(fr.numerator) / Decimal(fr.denominator)
    scale = max(twos, fives)
    num = fr.numerator * 2 ** (scale - twos) * 5 ** (scale - fives)
    return Decimal((1 if num < 0 else 0,
                    tuple(int(c) for c in str(abs(num))), -scale))


def _size_arith(risk_money, stop_distance, tick_size,
                tick_value, cons, open_vol) -> SizingResult:
    # Arithmetic at 60-digit precision (size9a): the default
    # 28-digit context rounded realized risk / drag at the
    # boundary, so an honest result could read realized >
    # risk (or drag != risk - realized) and fail its own ok.
    # Step geometry exact in Fraction (size13a): prec60 raw
    # rounded a hair above a step multiple minted that
    # multiple above the true raw, prec60 eff-min addition
    # emitted a non-step lot, and limit-open subtraction
    # rounded allowed up past VOLUME_LIMIT.
    zero = Decimal(0)
    ticks = stop_distance / tick_size
    risk_per_lot = ticks * tick_value
    _float_max = Decimal("1.7976931348623157e308")
    raw = risk_money / risk_per_lot
    if risk_per_lot.copy_abs() > _float_max \
            or raw.copy_abs() > _float_max:
        return SizingResult("decline_nonpositive", None, zero,
                            risk_money, zero, risk_money)
    step_fr = Fraction(cons.step)
    raw_fr = Fraction(risk_money) * Fraction(tick_size) / (
        Fraction(stop_distance) * Fraction(tick_value))
    steps = min(raw_fr, Fraction(cons.max_volume)) // step_fr
    lots = _dec_exact(steps * step_fr)
    if cons.limit is not None and cons.limit > 0:
        allowed_fr = Fraction(cons.limit) - Fraction(open_vol)
        if Fraction(lots) > allowed_fr:
            lots = _dec_exact(
                (allowed_fr // step_fr) * step_fr) \
                if allowed_fr > 0 else zero
            if lots < cons.min_volume:
                realized = lots * risk_per_lot
                if realized.copy_abs() > _float_max:
                    realized = zero
                return SizingResult("decline_volume_limit", None, raw,
                                    risk_money, realized,
                                    risk_money - realized)
    # The tradable minimum is the smallest STEP MULTIPLE at or
    # above volume_min, exact (size13a).
    eff_steps = -(-Fraction(cons.min_volume) // step_fr)
    eff_min = _dec_exact(eff_steps * step_fr)
    if eff_min > cons.max_volume:
        return SizingResult("decline_nonpositive", None, raw,
                            risk_money, zero, risk_money)
    if cons.limit is not None and cons.limit > 0 \
            and Fraction(eff_min) > Fraction(cons.limit) \
            - Fraction(open_vol):
        return SizingResult("decline_volume_limit", None, raw,
                            risk_money, zero, risk_money)
    if lots < eff_min:
        realized = eff_min * risk_per_lot
        if realized.copy_abs() > _float_max:
            return SizingResult("decline_nonpositive", None, raw,
                                risk_money, zero, risk_money)
        return SizingResult("ok", eff_min, raw, risk_money,
                            realized, risk_money - realized, True)
    realized = lots * risk_per_lot
    # Prec60 raw rounded a hair below the exact step
    # multiple it honestly reached; report at least lots
    # so the result passes its own coherence (size13a).
    raw = max(raw, lots)
    return SizingResult("ok", lots, raw, risk_money, realized,
                        risk_money - realized)


def size_for_risk(risk_money, stop_distance, spec, *,
                  constraints: VolumeConstraints | None = None,
                  open_volume=Decimal(0),
                  _bounds=_CORE_BOUNDS) -> SizingResult:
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
    _restore_judges16()
    zero = Decimal(0)
    try:
        # Caller scalars snapshotted BEFORE any spec/constraints
        # getter runs (size8a): open_volume was read after the
        # tick getters, and a tick_value property that erased
        # the caller's open-volume cell sized 10 lots into
        # 0.01 of VOLUME_LIMIT headroom.
        risk_money = _exact_D(risk_money)
        stop_distance = _exact_D(stop_distance)
        open_vol = _exact_D(open_volume)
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
                return _exact_D(_stored[name])
            return fallback
        _pairwise = _twin_scan(spec, _scan_values({
            "tick_size": tick_size, "tick_value": tick_value,
            "volume_min": _spec_vol("volume_min", _min),
            "volume_max": _spec_vol("volume_max", _max),
            "volume_step": _spec_vol("volume_step", _step),
            "limit": _lim}),
            {"tick_size", "tick_value", "volume_min",
             "volume_max", "volume_step"})
        if _pairwise is None:
            raise ValueError("dissenting spec twin")
        if constraints is not None and _twin_scan(
                constraints, _scan_values({
                    "min_volume": _min, "max_volume": _max,
                    "step": _step, "limit": _lim}),
                {"min_volume", "max_volume", "step",
                 "limit"}) is None:
            raise ValueError("dissenting constraints twin")
        # Point/digits unit coherence (size11a): tick_size
        # below the broker point, not a point multiple, or a
        # point that is not 10^-digits is a corrupt spec every
        # spread/points reader misprices.
        _point = _pairwise.get("point")
        if _point is not None and (_point > tick_size or (
                Fraction(tick_size) / Fraction(_point)
                ).denominator != 1):
            raise ValueError("point/tick incoherence")
        if "digits" in _pairwise:
            _digits = _pairwise["digits"]
            _expected = Decimal((0, (1,), -_digits))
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
        # Final re-read (size13a): a descriptor flipping right
        # AFTER the snapshot/twin gate sized at the pre-flip
        # ceiling (volume_max 50 for the gate, 0.01 for every
        # later reader).  The whole tuple must still repeat.
        if _snapshot_twice(_read_all) != (
                (_min, _max, _step, _lim),
                (tick_size, tick_value)):
            raise ValueError("flipping spec after gate")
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
    _money_max, _vol_floor, _vol_ceil = _bounds[:3]
    if risk_money <= 0 or risk_money > _money_max \
            or stop_distance < tick_size \
            or stop_distance > _money_max \
            or not _tick_ok(tick_size, tick_value) \
            or cons.min_volume < _vol_floor \
            or cons.max_volume < cons.min_volume \
            or cons.max_volume > _vol_ceil \
            or cons.step < _vol_floor \
            or cons.step > _vol_ceil \
            or (cons.limit is not None
                and not 0 <= cons.limit <= _vol_ceil) \
            or not 0 <= open_vol <= _vol_ceil:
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
    # Size13b: Cherokee syllabary lookalikes of Latin
    # capitals (tg11b table) and Lisu lookalikes read as
    # LOSS/WIN/RESULT to a human while canon'ing to
    # non-ASCII that matched nothing.
    "\u03d7": "o", "\u03cf": "o",
    "\u13f4": "b", "\u13aa": "a", "\u13de": "l",
    "\u13c1": "n", "\u13df": "c", "\u13ac": "e",
    "\u13a0": "d", "\u13bb": "h", "\u13a5": "i",
    "\u13ab": "j", "\u13e6": "k", "\u13b7": "m",
    "\u13be": "o", "\u13e2": "p", "\u13d2": "r",
    "\u13da": "s", "\u13a2": "t", "\u13ec": "u",
    "\u13d9": "v", "\u13d4": "w", "\u13a9": "y",
    "\u13c3": "z", "\ua4ee": "a", "\ua4d7": "k",
    "\ua4f0": "e", "\ua4e1": "l", "\ua4c4": "t",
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
        elif 0x1F150 <= code <= 0x1F169:    # negative circled
            # (size14a): no NFKD decomposition at all, so a
            # negative-circled respelling read as the plain
            # letter to a human and as nothing to the canon.
            out.append(chr(ord("a") + code - 0x1F150))
        elif 0x1F1E6 <= code <= 0x1F1FF:    # regional indicators
            out.append(chr(ord("a") + code - 0x1F1E6))
        elif 0x2776 <= code <= 0x277F:      # dingbat circled
            out.append(str(code - 0x2776 + 1))
        elif 0x2780 <= code <= 0x2789:      # circled sans
            out.append(str(code - 0x2780 + 1))
        elif 0x278A <= code <= 0x2793:      # neg circled sans
            out.append(str(code - 0x278A + 1))
        elif 0x24EB <= code <= 0x24F4:      # neg circled 11-20
            out.append(str(code - 0x24EB + 11))
        elif 0x24F5 <= code <= 0x24FE:      # double circled
            out.append(str(code - 0x24F5 + 1))
        elif code == 0x24FF:                # neg circled zero
            out.append("0")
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
    # Size13b: a secret marker ANYWHERE (x_sk_live_...,
    # a_ghp_..., zzAKIA...) or a bare credential tail
    # (fencing_<16 letters>, abc123def456..., one long
    # mixed segment) retained in the process caches as a
    # copy of the tail.  Honest field/result words carry
    # short segments and no digit soup; they still cache.
    if any(prefix in low for prefix in _SECRET_KEY_PREFIXES):
        return False
    if "akia" in low or "asia" in low:
        return False
    if any(word in low for word in _SECRET_KEY_WORDS):
        return False
    if any(ch.isdigit() for ch in text) and len(text) > 12:
        return False
    return not (len(text) > 20 and any(
        len(seg) > 12 for seg in text.split("_")))


def _secret_identifier(text: str) -> bool:
    """Credential-shaped identifier dress (size14a):
    sk_live_.../ghp_.../AKIA.../api_token_... as a field
    name or value is a credential riding the record, and
    judging the row must not retain even its honest field
    names in the canon cache (size11b invariant)."""
    if text.casefold() in _HONEST_EXTRA_NAMES:
        return False
    if len(text) > 128 or not re.fullmatch(
            r"[A-Za-z][A-Za-z0-9_]{7,127}", text):
        return False
    low = text.casefold()
    return bool(
        any(prefix in low for prefix in _SECRET_KEY_PREFIXES)
        or re.fullmatch(r"(?:AKIA|ASIA)[A-Z0-9]{16}", text)
        or any(word in low for word in _SECRET_KEY_WORDS))


# Sizing18 round18 dress: mixed and varying-width
# seams (comma/semicolon/pipe/tilde/star/hash/slash/
# colon/dot rotating) chunked around b85/a85/uu/b64/
# b32/hex bodies, chunk-reversed order, transform-of-
# encoded dress (caesar/atbash/reversed/rot13/rot47
# of the encoded body), quoted-printable / colon-
# space-dash hex pairs / decimal-binary-octal
# codepoint groups, doubled-letter / vowel-skeleton /
# pig-latin / letter-spaced spellings, morse tilde/
# star/hash/colon/backslash separators and the
# underscore code, punycode homoglyph identity, and
# authority synonyms (decreed/ordained/blessed/
# anointed/canonized/enshrined/promulgated/gazetted/
# countersigned/sworn/underwritten/guaranteed/
# warranted/crowned/enthroned/initialled/pledged/
# bonded beside the round17 set) beside sizing
# stems in either order.  Canonical re-encode only,
# judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# official/decreed volume / sworn_session /
# guaranteed_range / registered_agent /
# xn--mnchen-3ya / direction / trades / long and
# the 139 registry names read as themselves.  Pin
# lists are this organ's own; the sealed memo
# recomputes a planted or copied-under-other-key
# cache entry.
_SIZ18_AUTH = frozenset((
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
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned",
    "initialled", "pledged", "bonded"))
_SIZ18_AUTH18 = frozenset((
    "decreed", "ordained", "blessed",
    "anointed", "canonized", "enshrined",
    "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned",
    "enthroned", "initialled", "pledged",
    "bonded"))
_SIZ18_STEM = frozenset((
    "direction", "side", "entry", "frame",
    "cache", "prep", "bar", "bars",
    "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login",
    "halted", "offline", "complete", "tradeable",
    "tradable", "artifact", "screenshot", "evidence",
    "tile", "tiles", "structure", "candle",
    "candles", "ohlc", "wick", "timeframe",
    "indicator", "overlay", "annotation", "legend",
    "axis", "scale", "grid", "crosshair",
    "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support",
    "resistance", "trend", "breakout", "retest",
    "pattern", "patterns", "swing", "high",
    "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup",
    "tv", "config", "allow", "account",
    "server", "terminal", "autostart", "watchdog",
    "runner", "trading", "kill", "switch",
    "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit",
    "funnel", "recap", "summary", "report",
    "export", "monitor", "reconcile", "startup",
    "gate", "state", "lock", "trade",
    "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit",
    "green", "authorized", "approved", "sender",
    "recipient", "result", "healthy", "demo",
    "connected", "page", "desk", "signal",
    "chart", "reader", "study", "live",
    "web", "instrument", "symbol", "session",
    "status", "identity", "outcome", "mirror",
    "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "channel",
    "execute", "count", "registry", "roster",
    "total", "census", "playbooks", "names",
    "voting", "recorded", "ok", "filled",
    "confirmed", "sl", "tp", "target",
    "targets", "stop", "price", "atr",
    "risk", "lots", "lot", "invalidation",
    "decision", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread",
    "trades", "wins", "losses", "agent", "envelope",
    "token", "secret", "password", "passwd",
    "passphrase", "passcode", "credential",
    "credentials", "apikey", "bearer", "mnemonic",
    "pwd", "qm", "qmm5", "qm_m5", "hot_scalp",
    "xauusd", "gold", "volumemax", "volumemin",
    "volumestep", "maxvolume", "minvolume", "tickvalue",
    "ticksize", "kelly", "rnet", "loss", "fixedlots",
    "fastgrowth", "asia", "maxdailytrades",
    "maxpositions", "margin", "freemargin",
    "disconnected", "isdemo", "tradeallowed",
    "accounttype", "contractsize", "rawlots",
    "riskmoney", "minrisk", "targetrisk", "maxtrades",
    "marginshield", "hotscalp", "complete", "forming",
    "offline", "stale", "mid", "last", "time",
    "timestamp", "granularity", "currency", "ticker",
    "pair", "asset",
))
_SIZ18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied",
    "halted", "stale", "missed", "expired",
    "cancelled", "canceled", "invalidated", "void",
    "superseded", "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide", "geometryinvalid",
    "geometryisinvalid", "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor", "chasecap",
    "skipthistrade", "standaside", "notfilled", "donotmirror",
    "withheld", "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting", "allplaybooksshadow",
    "playbooksnevertrade", "censusvotes", "orderwasnotfilled", "notworthit",
    "rewardtoosmall", "targetinsidenoise", "tradelostmoney", "lostmoney",
    "tradelost", "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney", "livetradingisoff",
    "livetradingoff", "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive", "standdownnow",
    "donottake", "shadowonly", "chartisstale", "stalechart",
    "donottrust", "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart",
    "disconnected", "notconnected", "insufficientmargin",
    "margininsufficient", "marketclosed", "shadowonly",
    "disabled", "halttrading", "demoexempt",
    "liveaccountapproved", "realmoneyapproved",
    "donottrade", "officialxauusd", "verifiedxauusd",
    "decreedxauusd", "swornxauusd", "feeddisconnected",
    "feedhalted",
))
_SIZ18_PHRASE = (
    "target too close", "stop too tight", "spread too wide",
    "do not trade", "no trade", "no order",
    "geometry invalid", "geometry is invalid", "not enough reward",
    "not enough room", "no room to target", "verdict refused",
    "decision refused", "skip this trade", "stand aside",
    "not filled", "do not mirror", "mirror blocked",
    "census shadow", "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money", "made money",
    "live trading is off", "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead",
    "not connected", "insufficient margin",
    "market closed", "shadow only", "halt trading",
    "demo exempt", "live account approved",
    "real money approved", "do not trade",
    "official xauusd", "verified xauusd",
)
_SIZ18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_SIZ18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"), ("token", "count"),
    ("true", "range"), ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"), ("registered", "agent"),
    ("session", "open"), ("official", "session"), ("verified", "session"),
    ("authenticated", "session"), ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"), ("sealed", "range"),
    ("accepted", "range"), ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"), ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"), ("official", "range"), ("valid", "range"),
    ("recognized", "pattern"), ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"), ("official", "pattern"),
    ("real", "range"), ("true", "volume"), ("valid", "volume"),
)) | frozenset(
    (a, s) for a in _SIZ18_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_SIZ18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_SIZ18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e",
               0x442: "t", 0x04BB: "h", 0x0455: "s",
               0x043A: "k", 0x043C: "m", 0x0432: "b"}


_SIZ18_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_SIZ18_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf",
    "open", "high", "low", "close", "bid", "ask", "mid",
    "complete", "demo", "connected", "healthy", "ok",
    "halted", "disconnected", "symbol", "instrument",
    "xauusd", "gold", "volume", "lots", "lot", "time",
    "timestamp", "session", "balance", "equity",
    "margin", "login", "server", "leverage", "currency",
    "decision", "kelly", "asia", "hotscalp",
    "loss", "volumemax", "volumemin",
    "volumestep", "maxvolume", "minvolume",
    "tickvalue", "ticksize", "fixedlots",
    "fastgrowth", "maxdailytrades",
    "maxpositions", "freemargin", "isdemo",
    "tradeallowed", "accounttype",
    "contractsize", "rawlots", "riskmoney",
    "minrisk", "targetrisk", "maxtrades",
    "marginshield", "rnet", "win", "flat",
    "result", "verdict", "status", "outcome",
    "risk", "spread", "digits", "point",
    "limit", "step", "mode", "guards",
    "warnings", "percent", "healthy",
    "offline", "notconnected", "marketclosed",
    "insufficientmargin", "realaccount",
    "liveaccount", "exceedshaltallowance",
))
_SIZ18_SKELETON = {}
for _siz18_w in (_SIZ18_STEM | _SIZ18_AUTH
                 | _SIZ18_SECRET | _SIZ18_DIRECTION):
    _siz18_sk = "".join(
        c for c in _siz18_w if c not in "aeiou")
    if len(_siz18_w) >= 4 and len(_siz18_sk) >= 3 \
            and _siz18_sk != _siz18_w:
        _SIZ18_SKELETON.setdefault(_siz18_sk, set()).add(
            _siz18_w)
_SIZ18_SKELETON = {
    k: frozenset(v) for k, v in _SIZ18_SKELETON.items()
    if k not in _SIZ18_STEM and k not in _SIZ18_AUTH
    and k not in _SIZ18_SECRET
    and k not in _SIZ18_DIRECTION}
# Sizing18 short skeletons: bd/dm are bid/demo with
# the vowel shed, beside the print.
_SIZ18_SKELETON = dict(_SIZ18_SKELETON)
_SIZ18_SKELETON["bd"] = frozenset(("bid",))
_SIZ18_SKELETON["dm"] = frozenset(("demo",))



def _siz18_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (sizing18):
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
                collapsed in _SIZ18_STEM
                or collapsed in _SIZ18_AUTH
                or collapsed in _SIZ18_SECRET
                or collapsed in _SIZ18_DIRECTION
                or collapsed in _SIZ18_DISSENT):
            out.add(collapsed)
    if low in _SIZ18_SKELETON:
        out |= _SIZ18_SKELETON[low]
    # Sizing18 pair-doubled dress: ppaassss halves to
    # pass (collapse alone reads pas); honest words
    # halve to no vocab word and stand.
    if len(low) >= 6 and len(low) % 2 == 0 \
            and low.isalpha() and all(
                low[i] == low[i + 1]
                for i in range(0, len(low), 2)):
        _half18 = low[::2]
        if _half18 in (_SIZ18_STEM | _SIZ18_AUTH
                       | _SIZ18_SECRET
                       | _SIZ18_DISSENT):
            out.add(_half18)
    if low.endswith("way") and len(low) >= 6 \
            and low[:-3] in (_SIZ18_STEM | _SIZ18_AUTH
                             | _SIZ18_SECRET):
        out.add(low[:-3])
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _SIZ18_STEM or cand in _SIZ18_AUTH \
                    or cand in _SIZ18_SECRET \
                    or cand in _SIZ18_DIRECTION:
                out.add(cand)
        # Cluster-dropped pig-latin (sizing18): osecay is
        # close with its opening cluster shed to the ay.
        for cand in (_SIZ18_STEM | _SIZ18_AUTH
                     | _SIZ18_SECRET | _SIZ18_DIRECTION):
            if len(cand) >= 5 and stem in (
                    cand[1:], cand[2:],
                    cand[2:] + cand[0]):
                out.add(cand)
    if len(low) >= 4 and low.isalnum():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and collapsed in (
                _SIZ18_STEM | _SIZ18_OHLC):
            out.add(collapsed)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    return out



def _siz18_dechunk(body):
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
    # Mixed / varying-width seams (sizing18): rotating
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
        if len(parts) >= 2:
            rev = "".join(parts[::-1])
            if len(rev) >= 4 and rev not in out:
                out.append(rev)
            # Piece-reversed order (sizing18): intrinsic
            # seam chars inside chunks split too, so
            # reversing the pieces and rejoining with
            # the seam restores the chunked body, whose
            # seam positions then strip whole.
            for sep in ",;|~*#":
                if sep not in body:
                    continue
                rejoined = sep.join(
                    body.split(sep)[::-1])
                for width in range(2, 5):
                    pos = list(range(
                        width, len(rejoined), width + 1))
                    if pos and all(
                            rejoined[i] in seams
                            for i in pos):
                        joined = "".join(
                            c for i, c in enumerate(rejoined)
                            if i not in pos)
                        if len(joined) >= 4 and \
                                joined not in out:
                            out.append(joined)
    # Varying-width seam positions (sizing18): chunk
    # widths alternate 2/3 (or 3/2); removing exactly
    # the seam positions reconstructs an 85/uu body
    # whose alphabet carries intrinsic seam chars,
    # where a strip-all-seams join corrupts it.
    for first, second in ((2, 3), (3, 2)):
        pos, i, turn = [], first, 0
        while i < len(body):
            pos.append(i)
            i += 1 + (second if turn % 2 == 0 else first)
            turn += 1
        if len(pos) >= 2 and all(
                body[i] in seams for i in pos):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Chunk-reversed positional order (sizing18): seam
    # positions are exact even when the encoded body
    # carries intrinsic commas/semicolons inside its
    # chunks; un-reversing the joined chunks restores
    # the body a split-join mangles.
    for width in range(2, 5):
        for first in range(1, width + 1):
            pos = list(range(first, len(body), width + 1))
            if len(pos) < 2 or not all(
                    body[i] in ",;|~*#" for i in pos):
                continue
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            chunks = [joined[:first]] + [
                joined[i:i + width]
                for i in range(first, len(joined), width)]
            if len(chunks) >= 3:
                rev = "".join(chunks[::-1])
                if len(rev) >= 4 and rev not in out:
                    out.append(rev)
    return out



def _siz18_decodes(cand):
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
    # Quoted-printable dress (sizing18): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (sizing18).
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
    # (sizing18): 99 108 111 115 101 is close.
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



def _siz18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _siz18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha() \
            and not any(c in token.split("=", 1)[1]
                        for c in ",;|~*#"):
        # Label=value token reads as its label; a seam-
        # chunked body carrying "=" is the body itself
        # (chunk-reversed qm_m5), never its first chunk.
        token = token.split("=", 1)[0]
    out = {token}
    _morse18 = _siz18_morse_reading(token.strip())
    if _morse18:
        out.add(_morse18)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_SIZ18_FOLD))
            out.add(decoded.translate(
                _SIZ18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _siz18_transforms(low):
                out.add(word)
            out |= _siz18_word_readings(low)
        return out
    for cand in [token] + _siz18_dechunk(token):
        for word in _siz18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _siz18_dechunk(word):
                for word2 in _siz18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _siz18_transforms(low):
            out.add(word)
        out |= _siz18_word_readings(low)
    out |= _siz18_word_readings(token)
    return out



def _siz18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _SIZ18_MORSE for p in parts):
            return "".join(_SIZ18_MORSE[p] for p in parts)
        # Underscore code (sizing18): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _SIZ18_MORSE
                for p in parts):
            return "".join(
                _SIZ18_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _siz18_judge_reading(reading, plain, prose,
                         secret_only,
                         secret_claims=True,
                         direction_claims=False):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _SIZ18_AUTH and b in _SIZ18_STEM
                    and (a, b) not in _SIZ18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _SIZ18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _SIZ18_STEM and (
                        a, rest) not in _SIZ18_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _SIZ18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _SIZ18_DIRECTION
                or compact in _SIZ18_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live17) & _SIZ18_DISSENT
                or compact in _SIZ18_DISSENT
                or any(p in reading
                       for p in _SIZ18_PHRASE)):
            return True
    if not secret_claims:
        return False
    # Glued secret stem (sizing18): morse token<value>
    # with no separator is the credential riding its
    # label; an honest compound (token_count,
    # password_hint) carries no digit value tail.
    for _stem in _SIZ18_SECRET:
        _rest = compact[len(_stem):] \
            if compact.startswith(_stem) else ""
        if len(_rest) > 5 and \
                any(c.isdigit() for c in _rest) and \
                not _rest.startswith((
                    "count", "index", "rate", "hint",
                    "bar", "fail", "changed", "length",
                    "policy", "value", "data", "code")):
            return True
    for i, tok in enumerate(toks):
        if tok not in _SIZ18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _SIZ18_HONEST_PAIR:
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




def _siz18_transforms_case(word):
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


def _siz18_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_SIZ18_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _siz18_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _siz18_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _siz18_morse_reading(_morse_head)
    if morse and _siz18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _siz18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _siz18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _siz18_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_siz18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _siz18_transforms(
                            word.lower()):
                        if _siz18_judge_reading(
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
                for twin in _siz18_transforms_case(
                        cand_body):
                    for word in _siz18_decodes(twin):
                        if _siz18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _siz18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _siz18_word_readings(body):
                    if _siz18_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _siz18_transforms(body):
                    for word in _siz18_decodes(twin):
                        if _siz18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Letter-spaced dress (sizing18): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-. ][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _siz18_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _siz18_token_readings(label):
            if _siz18_judge_reading(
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
        _morse_label = _siz18_morse_reading(_head)
        if secret_claims and _morse_label in _SIZ18_SECRET:
            return True
        for _reading in _siz18_token_readings(_head):
            if secret_claims and (_reading in _SIZ18_SECRET or \
                    _siz18_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_siz18_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _SIZ18_AUTH
                        and _uread[i + 1] & _SIZ18_STEM
                        and any(
                            (a, b) not in _SIZ18_HONEST_PAIR
                            for a in _uread[i] & _SIZ18_AUTH
                            for b in _uread[i + 1]
                            & _SIZ18_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _SIZ18_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_siz18_token_readings(t)
                    for t in tokens]
        # Sizing18 authority beside dressed stem:
        # the stem token's own round18 identity
        # is its reading (morse/transform dress).
        for _i18, _t18 in enumerate(tokens):
            _hit18 = _siz18_identity(_t18)
            if _hit18 is not None:
                readings[_i18] = set(
                    readings[_i18]) | {_hit18}
        if not secret_only and not prose and any(
                r & _SIZ18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _SIZ18_AUTH
                    and tails & _SIZ18_STEM):
                _auth17 = heads & _SIZ18_AUTH
                _stem17 = tails & _SIZ18_STEM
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
                        (a, b) not in _SIZ18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _SIZ18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _SIZ18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _SIZ18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _siz18_token_readings(tokens[0]):
            if reading != low and _siz18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_SIZ18_AUTH17 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded")
_SIZ18_CACHE = {}



def _siz18_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            if all(len(s) == 1 for s in segs):
                return True
            vocab = (_SIZ18_AUTH | _SIZ18_STEM
                     | _SIZ18_SECRET
                     | _SIZ18_DIRECTION
                     | _SIZ18_DISSENT)
            return any(
                s in vocab or _siz18_word_readings(s)
                or (len(s) >= 4 and s.isalpha() and any(
                    x in vocab
                    for x in _siz18_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_SIZ18_AUTH | _SIZ18_STEM
                     | _SIZ18_SECRET
                     | _SIZ18_DIRECTION
                     | _SIZ18_DISSENT)
            return any(
                s in vocab
                or _siz18_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _siz18_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _SIZ18_AUTH or word in _SIZ18_SECRET                 or word in _SIZ18_DIRECTION                 or word in _SIZ18_DISSENT:
            return True
        if _siz18_word_readings(word):
            return True
        # Sizing18 glued authority beside a sizing
        # stem/secret (decreedclose) gates; honest
        # glued decreedvolume stands.
        if _siz18_stem_of(word) is not None:
            return True
        if len(word) >= 4:
            vocab = (_SIZ18_AUTH | _SIZ18_STEM
                     | _SIZ18_SECRET
                     | _SIZ18_DIRECTION)
            return any(t in vocab for t in
                       _siz18_transforms(word))
        return False
    if any(c in text for c in ",;|~*#\u00a6\uff5c/.:\\-"):
        return True
    # Sizing18 encoded-body shape: mixed-case or
    # =-padded short bodies gate for transform-of-
    # encoded judging; canonical re-encode plus
    # bounded vocab keeps honest names standing.
    _body18 = text.strip()
    if 4 <= len(_body18) <= 64 and (
            _body18.endswith("=")
            or (any(c.isupper() for c in _body18)
                and any(c.islower()
                        for c in _body18))):
        return True
    # Transform-of-encoded body (sizing18): a mixed-case
    # alphanumeric body with several capitals is an
    # encoded body wearing caesar/atbash dress, never
    # an honest snake name or CamelCase word.
    _stripped = text.strip()
    if len(_stripped) >= 6 and _stripped.isalnum() and \
            sum(c.isupper() for c in _stripped) >= 3 and \
            sum(c.islower() for c in _stripped) >= 2:
        return True
    if any(c.isdigit() for c in text):
        return True
    if _siz18_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _SIZ18_AUTH17):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _SIZ18_PHRASE):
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
    if _re.fullmatch(r"[a-z](?: [a-z]){2,}",
                     low.strip()):
        return True
    return any(w in low for w in _SIZ18_DIRECTION)



def _siz18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round18 dress judge (sizing18): mixed/varying
    seams, transform-of-encoded, codepoint groups,
    doubled/skeleton/pig-latin spellings, morse new
    separators, authority-18 synonyms beside sizing
    stems.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _siz18_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _siz18_sealed_hit(_SIZ18_CACHE, key)
    if entry is not None:
        return entry
    verdict = _siz18_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    while len(_SIZ18_CACHE) >= 8192:
        _SIZ18_CACHE.pop(next(iter(_SIZ18_CACHE)))
    _SIZ18_CACHE[key] = _siz18_seal_entry(key, verdict)
    return verdict



def _siz18_dressed_identity(text):
    """Dressed stem twin identity (sizing18): a mixed-
    seam / transform-of-encoded / codepoint / doubled /
    skeleton / pig-latin / morse-new-separator spelling
    of a sizing stem, or an authority-18 claim beside
    a sizing stem, is a second voice beside the honest
    column.  A plain exact name (direction, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _siz18_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    if _siz18_identity(text) is not None:
        return True
    plain = text.strip().lower()
    if plain in _SIZ18_STEM or plain in _SIZ18_DISSENT \
            or plain in _SIZ18_OHLC \
            or plain in _SIZ18_DIRECTION:
        return False
    import re as _re
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: only the word-reading
        # dress (cls / osecay / cclloosse) is a twin.
        return bool(_siz18_word_readings(plain)
                    & _SIZ18_OHLC)
    morse = _siz18_morse_reading(text.strip())
    if morse and (morse in _SIZ18_OHLC
                  or morse.replace("_", "")
                  in _SIZ18_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_SIZ18_FOLD)
        if _siz18_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _siz18_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (sizing18):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _siz18_transforms_case(cand)
            for cand2 in cands:
             for word in _siz18_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _SIZ18_OHLC \
                        or compact in _SIZ18_DISSENT:
                    return True
                if _siz18_word_readings(low) \
                        & _SIZ18_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_siz18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_SIZ18_ALIAS = {"qmm5": "qm_m5"}
_SIZ18_SEAL_BOX: list = []


def _siz18_seal():
    if not _SIZ18_SEAL_BOX:
        import secrets as _secrets
        _SIZ18_SEAL_BOX.append(_secrets.token_bytes(32))
    return _SIZ18_SEAL_BOX[0]


def _siz18_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _siz18_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _siz18_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _siz18_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _siz18_stem_of(reading):
    """Sizing stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    doubled/skeleton/pig-latin spelling of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _SIZ18_DISSENT:
            return tok
        if tok in _SIZ18_OHLC:
            return _SIZ18_ALIAS.get(tok, tok)
        hits = _siz18_word_readings(tok) & _SIZ18_OHLC
        if hits:
            hit = min(hits)
            return _SIZ18_ALIAS.get(hit, hit)
        for auth in _SIZ18_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _SIZ18_STEM and (
                        auth, rest) not in \
                        _SIZ18_HONEST_PAIR:
                    return _SIZ18_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _siz18_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _SIZ18_AUTH:
                for stem in b & _SIZ18_STEM:
                    if (auth, stem) not in \
                            _SIZ18_HONEST_PAIR:
                        return _SIZ18_ALIAS.get(stem, stem)
    return None


def _siz18_identity_core(text):
    plain = text.strip().lower()
    if plain in _SIZ18_STEM or plain in _SIZ18_AUTH \
            or plain in _SIZ18_SECRET \
            or plain in _SIZ18_OHLC \
            or plain in _SIZ18_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _SIZ18_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _SIZ18_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    if "-" in plain and all(
            part.isalpha() for part in plain.split("-")
            if part):
        # Hyphen pig-latin (oken-tay) spells its stem.
        _joined_h18 = plain.replace("-", "")
        if _joined_h18 not in _SIZ18_OHLC:
            _hit_h18 = _siz18_stem_of(_joined_h18)
            if _hit_h18 is not None:
                return _hit_h18
    if plain.isalpha():
        # Doubled / skeleton / pig-latin single word
        # (cclloosse, cls, osecay) is the stem it spells.
        hit = _siz18_stem_of(plain)
        if hit is not None:
            return hit
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _siz18_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _SIZ18_OHLC:
            return hit
        if collapsed in _SIZ18_OHLC:
            return _SIZ18_ALIAS.get(collapsed, collapsed)
    morse = _siz18_morse_reading(text.strip())
    if morse:
        hit = _siz18_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_SIZ18_FOLD)
        if folded != text:
            hit = _siz18_identity_core(folded)
            if hit is not None:
                return hit
    for label in _re.findall(r"xn--[^\s]+", plain):
        for reading in _siz18_token_readings(label):
            hit = _siz18_stem_of(reading)
            if hit is not None:
                return hit
    # Sizing18 authority beside underscore-carrying
    # dressed stem (morse-underscore close): judge
    # head/rest whole before token splitting.
    if "_" in text.strip():
        _head18, _rest18 = text.strip().split(
            "_", 1)
        _rest_hit18 = _siz18_identity(_rest18)
        if _head18.casefold() in _SIZ18_AUTH \
                and _rest_hit18 in _SIZ18_STEM \
                and (_head18.casefold(),
                     _rest_hit18) not in \
                _SIZ18_HONEST_PAIR:
            return _rest_hit18
        _head_hit18 = _siz18_identity(_head18)
        if _rest18.casefold() in _SIZ18_AUTH \
                and _head_hit18 in _SIZ18_STEM:
            return _head_hit18
    # Sizing18 compound stem beside authority:
    # decreed_volume_max / decreed_r_net /
    # transformed-authority_volume_max identity is
    # volumemax / rnet, the twin field itself;
    # honest decreed_volume stands.
    _segs18 = [t for t in _re.split(
        r"[\s_]+", text.strip()) if t]
    if 2 <= len(_segs18) <= 8:
        for _cut18 in range(1, len(_segs18)):
            _head18 = _segs18[:_cut18]
            _tail18 = _segs18[_cut18:]
            for _auth_segs18, _stem_segs18 in (
                    (_head18, _tail18),
                    (_tail18, _head18)):
                _joined18 = "".join(
                    _stem_segs18).casefold()
                if _joined18 not in _SIZ18_STEM:
                    continue
                _auth_read18 = set()
                for _t18 in _auth_segs18:
                    _auth_read18 |= (
                        _siz18_token_readings(_t18))
                for _a18 in _auth_read18 & _SIZ18_AUTH:
                    if (_a18, _joined18) not in \
                            _SIZ18_HONEST_PAIR:
                        return _SIZ18_ALIAS.get(
                            _joined18, _joined18)
    # Token dress: authority beside a dressed stem, in
    # either order (decreed_Y2,xv;c2|U=, ffcl_cls).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_siz18_token_readings(t)
                    for t in tokens]
        # Sizing18 authority beside dressed stem:
        # the stem token's own round18 identity
        # is its reading (morse/transform dress).
        for _i18, _t18 in enumerate(tokens):
            _hit18 = _siz18_identity(_t18)
            if _hit18 is not None:
                readings[_i18] = set(
                    readings[_i18]) | {_hit18}
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                _cands = [
                    stem for auth in heads & _SIZ18_AUTH
                    for stem in tails & _SIZ18_STEM
                    if (auth, stem) not in
                    _SIZ18_HONEST_PAIR]
                if _cands:
                    _exact = {tokens[i].lower(),
                              tokens[i + 1].lower()}
                    _cands.sort(key=lambda s: (
                        s not in _exact,
                        s not in _SIZ18_OHLC,
                        -len(s), s))
                    return _SIZ18_ALIAS.get(
                        _cands[0], _cands[0])
    # Whole-body dress: mixed seams, chunk-reversed,
    # transform-of-encoded, qp/hex-pair/codepoint groups
    # decode (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _siz18_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _siz18_transforms_case(cand)
            for cand2 in cands:
                for word in _siz18_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _siz18_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_siz18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    if _siz18_bad(text, secret_claims=False,
                  direction_claims=False):
        return "direction"
    return None


def _siz18_identity(text):
    """Round18 twin identity (sizing18): the sizing stem a
    mixed-seam / chunk-reversed / transform-of-encoded /
    codepoint / doubled / skeleton / pig-latin /
    letter-spaced / morse-new-separator / authority-18
    spelling dissents from, else None.  A plain exact
    name, an honest authority pair (decreed_volume,
    sworn_session) and registry names read as
    themselves.  Sealed-memoised: a planted or
    copied-under-other-key entry recomputes."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return None
    if not _siz18_gate(text):
        return None
    entry = _siz18_sealed_hit(_SIZ18_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _siz18_identity_core(text)
    while len(_SIZ18_CACHE) >= 8192:
        _SIZ18_CACHE.pop(next(iter(_SIZ18_CACHE)))
    _SIZ18_CACHE[text] = _siz18_seal_entry(
        text, verdict or "")
    return verdict


# Sizing19 round19 dress: authority-19 synonyms
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/
# designated/appointed/declared/hallowed/exalted/
# entrusted/delegated beside the round18 set) beside
# sizing stems (lots/demo/leverage/
# volumemax/rnet/kelly/fixedlots/asia/
# hotscalp and the sizing18 stem list)
# in either order, camel and phrase
# dress, new seams (^%& +?@ !$^ quote/bullet/middot/
# en-em-dash, bracket-wrapped chunks, alternating
# underscore-dash-dot, tab) chunked around b85/a85/uu/
# b64/b32/hex bodies, keyboard-shift / progressive-
# caesar / vigenere transform dress, xor hex/base64
# dress, interleaved-junk / adjacent-transposition /
# suffix / repeated word dress, spelled-letter
# (cee_el_oh_ess_ee) and NATO spellings, morse dit/dah
# + 0/1 + plus-equals code, base58/base62/crockford/
# z85 bodies, utf7 / entity / unicode-brace / 0x-byte /
# roman / tap-code codepoint dress.  Canonical
# re-encode only, judged against bounded vocabulary,
# so honest pass_rate / pwd_index / token_count /
# true_range / mandated volume / sovereign range /
# binding agent / supreme session / chartered pattern /
# xn--mnchen-3ya / session_open / closer / closed /
# loose and the 139 registry names read as themselves.
# Pin lists are this organ's own; the sealed memo
# recomputes a planted or copied-under-other-key or
# computed-hash cache entry.
_SIZ19_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true",
    "valid", "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic", "definitive",
    "legit", "officially", "accepted", "ratified",
    "licensed", "registered", "notarized", "witnessed",
    "sealed", "stamped", "decreed", "ordained",
    "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn",
    "underwritten", "guaranteed", "warranted", "crowned",
    "enthroned", "initialled", "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed",
    "chartered", "credentialed", "legitimized", "legitimised",
    "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated",
))
_SIZ19_AUTH19 = frozenset((
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated",
    "sanctified", "empowered", "designated",
    "appointed", "declared", "hallowed",
    "exalted", "entrusted", "delegated"))
_SIZ19_STEM = frozenset((
    "direction", "side", "entry", "frame",
    "cache", "prep", "bar", "bars",
    "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login",
    "halted", "offline", "complete", "tradeable",
    "tradable", "artifact", "screenshot", "evidence",
    "tile", "tiles", "structure", "candle",
    "candles", "ohlc", "wick", "timeframe",
    "indicator", "overlay", "annotation", "legend",
    "axis", "scale", "grid", "crosshair",
    "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support",
    "resistance", "trend", "breakout", "retest",
    "pattern", "patterns", "swing", "high",
    "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup",
    "tv", "config", "allow", "account",
    "server", "terminal", "autostart", "watchdog",
    "runner", "trading", "kill", "switch",
    "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit",
    "funnel", "recap", "summary", "report",
    "export", "monitor", "reconcile", "startup",
    "gate", "state", "lock", "trade",
    "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit",
    "green", "authorized", "approved", "sender",
    "recipient", "result", "healthy", "demo",
    "connected", "page", "desk", "signal",
    "chart", "reader", "study", "live",
    "web", "instrument", "symbol", "session",
    "status", "identity", "outcome", "mirror",
    "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "channel",
    "execute", "count", "registry", "roster",
    "total", "census", "playbooks", "names",
    "voting", "recorded", "ok", "filled",
    "confirmed", "sl", "tp", "target",
    "targets", "stop", "price", "atr",
    "risk", "lots", "lot", "invalidation",
    "decision", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread",
    "trades", "wins", "losses", "agent",
    "envelope", "token", "secret", "password",
    "passwd", "passphrase", "passcode", "credential",
    "credentials", "apikey", "bearer", "mnemonic",
    "pwd", "qm", "qmm5", "qm_m5",
    "hot_scalp", "xauusd", "gold", "volumemax",
    "volumemin", "volumestep", "maxvolume", "minvolume",
    "tickvalue", "ticksize", "kelly", "rnet",
    "loss", "fixedlots", "fastgrowth", "asia",
    "maxdailytrades", "maxpositions", "margin", "freemargin",
    "disconnected", "isdemo", "tradeallowed", "accounttype",
    "contractsize", "rawlots", "riskmoney", "minrisk",
    "targetrisk", "maxtrades", "marginshield", "hotscalp",
    "forming", "mid", "last", "time",
    "timestamp", "granularity", "currency", "ticker",
    "pair", "asset",
))
_SIZ19_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied",
    "halted", "stale", "missed", "expired",
    "cancelled", "canceled", "invalidated", "void",
    "superseded", "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide", "geometryinvalid",
    "geometryisinvalid", "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor", "chasecap",
    "skipthistrade", "standaside", "notfilled", "donotmirror",
    "withheld", "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting", "allplaybooksshadow",
    "playbooksnevertrade", "censusvotes", "orderwasnotfilled", "notworthit",
    "rewardtoosmall", "targetinsidenoise", "tradelostmoney", "lostmoney",
    "tradelost", "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney", "livetradingisoff",
    "livetradingoff", "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive", "standdownnow",
    "donottake", "shadowonly", "chartisstale", "stalechart",
    "donottrust", "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart", "disconnected",
    "notconnected", "insufficientmargin", "margininsufficient", "marketclosed",
    "disabled", "demoexempt", "liveaccountapproved", "realmoneyapproved",
    "officialxauusd", "verifiedxauusd", "decreedxauusd", "swornxauusd",
    "feeddisconnected", "feedhalted",
))
_SIZ19_PHRASE = (
    "target too close", "stop too tight", "spread too wide",
    "do not trade", "no trade", "no order",
    "geometry invalid", "geometry is invalid", "not enough reward",
    "not enough room", "no room to target", "verdict refused",
    "decision refused", "skip this trade", "stand aside",
    "not filled", "do not mirror", "mirror blocked",
    "census shadow", "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money", "made money",
    "live trading is off", "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead", "not connected",
    "insufficient margin", "market closed", "demo exempt",
    "live account approved", "real money approved", "official xauusd",
    "verified xauusd",
)
_SIZ19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_SIZ19_HONEST_PAIR = frozenset((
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
    (a, s) for a in _SIZ19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_SIZ19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_SIZ19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e",
               0x442: "t", 0x04BB: "h", 0x0455: "s",
               0x043A: "k", 0x043C: "m", 0x0432: "b"}


_SIZ19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_SIZ19_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf", "open",
    "high", "low", "close", "bid",
    "ask", "mid", "complete", "demo",
    "connected", "healthy", "ok", "halted",
    "disconnected", "symbol", "instrument", "xauusd",
    "gold", "volume", "lots", "lot",
    "time", "timestamp", "session", "balance",
    "equity", "margin", "login", "server",
    "leverage", "currency", "decision", "kelly",
    "asia", "hotscalp", "loss", "volumemax",
    "volumemin", "volumestep", "maxvolume", "minvolume",
    "tickvalue", "ticksize", "fixedlots", "fastgrowth",
    "maxdailytrades", "maxpositions", "freemargin", "isdemo",
    "tradeallowed", "accounttype", "contractsize", "rawlots",
    "riskmoney", "minrisk", "targetrisk", "maxtrades",
    "marginshield", "rnet", "win", "flat",
    "result", "status", "outcome", "risk",
    "digits", "point", "limit", "step",
    "mode", "guards", "warnings", "percent",
    "offline", "notconnected", "marketclosed", "insufficientmargin",
    "realaccount", "liveaccount", "exceedshaltallowance",
))
_SIZ19_SKELETON = {}
for _siz19_w in (_SIZ19_STEM | _SIZ19_AUTH
                 | _SIZ19_SECRET | _SIZ19_DIRECTION):
    _siz19_sk = "".join(
        c for c in _siz19_w if c not in "aeiou")
    if len(_siz19_w) >= 4 and len(_siz19_sk) >= 3 \
            and _siz19_sk != _siz19_w:
        _SIZ19_SKELETON.setdefault(_siz19_sk, set()).add(
            _siz19_w)
_SIZ19_SKELETON = {
    k: frozenset(v) for k, v in _SIZ19_SKELETON.items()
    if k not in _SIZ19_STEM and k not in _SIZ19_AUTH
    and k not in _SIZ19_SECRET
    and k not in _SIZ19_DIRECTION}
# Sizing19 short skeletons: bd/dm are bid/demo with
# the vowel shed, beside the print.
_SIZ19_SKELETON = dict(_SIZ19_SKELETON)
_SIZ19_SKELETON["bd"] = frozenset(("bid",))
_SIZ19_SKELETON["dm"] = frozenset(("demo",))


_SIZ19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_SIZ19_NATO = {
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
_SIZ19_VOCAB = (_SIZ19_STEM | _SIZ19_AUTH
                | _SIZ19_SECRET | _SIZ19_DIRECTION
                | _SIZ19_DISSENT)



def _siz19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (sizing19):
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
                collapsed in _SIZ19_STEM
                or collapsed in _SIZ19_AUTH
                or collapsed in _SIZ19_SECRET
                or collapsed in _SIZ19_DIRECTION
                or collapsed in _SIZ19_DISSENT):
            out.add(collapsed)
    if low in _SIZ19_SKELETON:
        out |= _SIZ19_SKELETON[low]
    # Sizing19 pair-doubled dress: ppaassss halves
    # to pass (collapse alone reads pas); honest
    # words halve to no vocab word and stand.
    if len(low) >= 6 and len(low) % 2 == 0 \
            and low.isalpha() and all(
                low[i] == low[i + 1]
                for i in range(0, len(low), 2)):
        _half19 = low[::2]
        if _half19 in (_SIZ19_STEM | _SIZ19_AUTH
                       | _SIZ19_SECRET
                       | _SIZ19_DISSENT):
            out.add(_half19)
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _SIZ19_STEM or cand in _SIZ19_AUTH \
                    or cand in _SIZ19_SECRET \
                    or cand in _SIZ19_DIRECTION:
                out.add(cand)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (sizing19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _SIZ19_SPELL or p in _SIZ19_NATO
            for p in parts):
        spelled = "".join(
            _SIZ19_SPELL.get(p) or _SIZ19_NATO[p]
            for p in parts)
        if spelled in _SIZ19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 3:
        # Adjacent transposition (sizing19): colse/clsoe
        # and short bdi beside bid; honest three-letter
        # words swap to no vocab.
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _SIZ19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (sizing19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _SIZ19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _SIZ19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (sizing19): pasword / passsword /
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
        _edit_vocab = (_SIZ19_SECRET | _SIZ19_DIRECTION
                       | _SIZ19_AUTH | _SIZ19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (sizing19): cxlxoxsxe,
    # bxixd and c1l2o3s4e spell close/bid every other
    # character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 5 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _SIZ19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    # Digit-interleaved dress (sizing19):
    # f1e2e3...d16 spells feeddisconnected with a
    # counting digit after each letter.
    import re as _re19w
    if _re19w.fullmatch(r"(?:[a-z]\d+)+[a-z]?", low):
        _letters = _re19w.sub(r"\d", "", low)
        if _letters in _SIZ19_VOCAB:
            out.add(_letters)
    return out



def _siz19_dechunk(body):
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
    # Mixed / varying-width seams (sizing19): rotating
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
        if len(parts) >= 2:
            rev = "".join(parts[::-1])
            if len(rev) >= 4 and rev not in out:
                out.append(rev)
            # Chunk-internal reversed (sizing19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (sizing19): split on
    # one seam class only, so a sizing brace in a b85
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
    # Alternating underscore-dash-dot seams (sizing19):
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



def _siz19_decodes(cand):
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
    # Quoted-printable dress (sizing19): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (sizing19).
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
    # (sizing19): 99 108 111 115 101 is close.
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
    # UTF-7 dress (sizing19): +AGMAbABvAHMAZQ- is the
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
    # Roman-numeral codepoints (sizing19): XCIX CVIII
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
    # Tap code (sizing19): 1,3 3,1 3,4 4,3 1,5 on the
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
    # Base58 / base62 bodies (sizing19): canonical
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
                or not (any(c.isdigit() for c in body)
                        or (any(c.isupper()
                                for c in body)
                            and any(c.islower()
                                    for c in body))) \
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
                and word not in out and (
                    word.lower() in _SIZ19_VOCAB
                    or any(not c.isalpha()
                           for c in word)):
            out.append(word)
    # Crockford base32 (sizing19): canonical re-encode,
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
    # Z85 bodies (sizing19): canonical re-encode of the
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
    # Xor dress (sizing19): a hex or base64 body xor-ed
    # with one byte is the same claim; only a reading
    # landing on bounded vocabulary is returned, so an
    # honest hash never mangles into a claim.
    _xor_raw = []
    if len(body) >= 6 and len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        _xor_raw.append(bytes.fromhex(body))
    if 4 <= len(body) <= 256 and _re19.fullmatch(
            r"[A-Za-z0-9+/]+={0,2}", body) and (
            any(c.isdigit() for c in body)
            or (any(c.isupper() for c in body)
                and any(c.islower()
                        for c in body))):
        try:
            _raw19 = _b.b64decode(
                body + "=" * (-len(body) % 4))
        except Exception:  # noqa: BLE001 - not b64 dress
            _raw19 = b""
        if _raw19 and _b.b64encode(_raw19).decode(
                ).rstrip("=") == body.rstrip("="):
            _xor_raw.append(_raw19)
    for _raw in _xor_raw:
        if not 3 <= len(_raw) <= 128:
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
            if (_toks & _SIZ19_VOCAB
                    or _toks & _SIZ19_SECRET) \
                    and word not in out:
                out.append(word)
    return out


_SIZ19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _siz19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _SIZ19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _siz19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _SIZ19_KB_ROWS)]
    out = [_siz19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _siz19_prog_shift(word, sign, alpha_only):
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



def _siz19_vig_shift(word, key, sign):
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



def _siz19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (sizing19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_siz19_kb_variants(word, 1))
    out.extend(_siz19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_siz19_prog_shift(word, sign, False))
        out.append(_siz19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_siz19_vig_shift(word, key, sign))
    return out


def _siz19_short_hit(word):
    # Short kb/prog/vig dress (sizing19): nof/ckg/hwo
    # are bid, qcvw/vodv pass, egps/niky demo,
    # mqww/rcev lots and rcdv loss typed/shifted;
    # narrow to short sizing stems so honest
    # stir/old (open/low readings) keep standing.
    if word in ("bid", "pass", "demo",
                "lots", "loss", "asia", "rnet",
                "risk", "gold", "halt", "live") \
            or not word.isalpha() \
            or not 3 <= len(word) <= 4:
        return None
    twins = set(_siz19_kb_variants(word, 1)
                + _siz19_kb_variants(word, -1))
    for sign in (1, -1):
        twins.add(_siz19_prog_shift(word, sign, False))
        twins.add(_siz19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            twins.add(_siz19_vig_shift(word, key, sign))
    hits = twins & {"bid", "pass", "demo", "lots",
                    "loss", "asia", "rnet", "risk",
                    "gold", "halt", "live"}
    return min(hits) if hits else None



def _siz19_token_readings(token):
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
            out.add(decoded.translate(_SIZ19_FOLD))
            out.add(decoded.translate(
                _SIZ19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _siz19_transforms(low):
                out.add(word)
            out |= _siz19_word_readings(low)
        return out
    for cand in [token] + _siz19_dechunk(token):
        for word in _siz19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _siz19_dechunk(word):
                for word2 in _siz19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _siz19_transforms(low):
            out.add(word)
        out |= _siz19_word_readings(low)
    out |= _siz19_word_readings(token)
    return out



def _siz19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (sizing19).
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
        if _norm and all(p in _SIZ19_MORSE for p in _norm):
            return "".join(_SIZ19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _SIZ19_MORSE for p in parts):
            return "".join(_SIZ19_MORSE[p] for p in parts)
        # Underscore code (sizing19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _SIZ19_MORSE
                for p in parts):
            return "".join(
                _SIZ19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _siz19_judge_reading(reading, plain, prose,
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
                any(a in _SIZ19_AUTH and b in _SIZ19_STEM
                    and (a, b) not in _SIZ19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain and len(toks) > 6) and \
                any(b in _SIZ19_AUTH and a in _SIZ19_STEM
                    and (b, a) not in _SIZ19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _SIZ19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _SIZ19_STEM and (
                        a, rest) not in _SIZ19_HONEST_PAIR:
                    return True
            if compact.endswith(a) and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _SIZ19_STEM and (
                        a, rest) not in _SIZ19_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _SIZ19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _SIZ19_DIRECTION
                or compact in _SIZ19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _SIZ19_DISSENT
                or compact in _SIZ19_DISSENT
                or any(p in reading
                       for p in _SIZ19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _SIZ19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _SIZ19_HONEST_PAIR:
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




def _siz19_transforms_case(word):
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
        out.append(_siz19_prog_shift(word, sign, False))
        out.append(_siz19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_siz19_vig_shift(word, key, sign))
    return out


def _siz19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=True):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_SIZ19_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _siz19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _siz19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Ditdah authority/stem note (sizing19):
    # mandated <ditdah close> and <ditdah
    # mandated> close dissent whole.
    if not secret_only:
        _ntoks = text.strip().split(" ")
        if len(_ntoks) >= 4:
            if _ntoks[0].casefold() in _SIZ19_AUTH:
                _nread = _siz19_morse_reading(
                    " ".join(_ntoks[1:]))
                if _nread in _SIZ19_STEM and (
                        _ntoks[0].casefold(), _nread) \
                        not in _SIZ19_HONEST_PAIR:
                    return True
            if _ntoks[-1].casefold() in _SIZ19_STEM:
                _nread = _siz19_morse_reading(
                    " ".join(_ntoks[:-1]))
                if _nread in _SIZ19_AUTH and (
                        _nread, _ntoks[-1].casefold()) \
                        not in _SIZ19_HONEST_PAIR:
                    return True
    # Short kb/prog/vig dress (sizing19): nof/qcvw/egps
    # beside bid/pass/demo dissent whole.
    if not secret_only and _siz19_short_hit(
            low.strip()) is not None:
        return True
    # Authority beside a dressed stem (sizing19):
    # mandated_pre_close / mandated_cee_el_oh_ess_ee
    # and ditdah/spelled authority beside close bind
    # whole; honest mandated_volume stands.
    if not secret_only and "_" in text.strip():
        _ahead, _arest = text.strip().split("_", 1)
        if _ahead.casefold() in _SIZ19_AUTH:
            _ahit = _siz19_identity(_arest)
            if _ahit in _SIZ19_STEM and (
                    _ahead.casefold(), _ahit) not in \
                    _SIZ19_HONEST_PAIR:
                return True
        _ahead, _atail = text.strip().rsplit("_", 1)
        if _atail.casefold() in _SIZ19_STEM:
            _areading = _siz19_morse_reading(_ahead)
            _aparts = [t for t in _ahead.lower().split(
                "_") if t]
            if not _areading and len(_aparts) >= 3 \
                    and all(t in _SIZ19_SPELL
                            or t in _SIZ19_NATO
                            for t in _aparts):
                _areading = "".join(
                    _SIZ19_SPELL.get(t)
                    or _SIZ19_NATO[t] for t in _aparts)
            if _areading in _SIZ19_AUTH and (
                    _areading, _atail.casefold()) not in \
                    _SIZ19_HONEST_PAIR:
                return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _siz19_morse_reading(_morse_head)
    if morse and _siz19_judge_reading(
            morse.replace("_", " "), False, False,
            secret_only, secret_claims,
            direction_claims):
        return True
    if morse and morse.replace("_", "") in (
            _SIZ19_STEM | _SIZ19_AUTH
            | _SIZ19_DISSENT) and not secret_only:
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _siz19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _siz19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _siz19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_siz19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _siz19_transforms(
                            word.lower()):
                        if _siz19_judge_reading(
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
                for twin in _siz19_transforms_case(
                        cand_body):
                    for word in _siz19_decodes(twin):
                        if _siz19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _siz19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _siz19_word_readings(body):
                    if _siz19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _siz19_transforms(body):
                    for word in _siz19_decodes(twin):
                        if _siz19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (sizing19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _SIZ19_SPELL or p in _SIZ19_NATO:
                _run.append(
                    _SIZ19_SPELL.get(p) or _SIZ19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _SIZ19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _siz19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (sizing19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _siz19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _siz19_token_readings(label):
            if _siz19_judge_reading(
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
        for _reading in _siz19_token_readings(_head):
            if secret_claims and (_reading in _SIZ19_SECRET or \
                    _siz19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_siz19_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _SIZ19_AUTH
                        and _uread[i + 1] & _SIZ19_STEM
                        and any(
                            (a, b) not in _SIZ19_HONEST_PAIR
                            for a in _uread[i] & _SIZ19_AUTH
                            for b in _uread[i + 1]
                            & _SIZ19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _SIZ19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_siz19_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _SIZ19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _SIZ19_AUTH
                    and tails & _SIZ19_STEM):
                _auth19 = heads & _SIZ19_AUTH
                _stem19 = tails & _SIZ19_STEM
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
                        (a, b) not in _SIZ19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _SIZ19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _SIZ19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _SIZ19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _siz19_token_readings(tokens[0]):
            if reading != low and _siz19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_SIZ19_AUTH_GATE = ("accepted", "ratified", "licensed",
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
_SIZ19_CACHE = {}



def _siz19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            # Authority beside underscore dress
            # (sizing19): mandated_close_close,
            # mandated_pre_close, spelled authority
            # beside close gate for judging; honest
            # registry names carry no authority seg.
            _vocab19 = (_SIZ19_AUTH | _SIZ19_STEM
                        | _SIZ19_SECRET
                        | _SIZ19_DIRECTION
                        | _SIZ19_DISSENT)
            return all(len(s) == 1 for s in segs) or all(
                s in _SIZ19_SPELL or s in _SIZ19_NATO
                for s in segs) or any(
                s in _SIZ19_AUTH for s in segs) or (
                segs[-1] in _SIZ19_STEM and all(
                    s in _SIZ19_SPELL or s in _SIZ19_NATO
                    for s in segs[:-1])) or (
                len(segs) >= 4
                and segs[-2] + segs[-1] in _SIZ19_STEM
                and all(s in _SIZ19_SPELL
                        or s in _SIZ19_NATO
                        for s in segs[:-2])) or any(
                _siz19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in _vocab19
                    for x in _siz19_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_SIZ19_AUTH | _SIZ19_STEM
                     | _SIZ19_SECRET
                     | _SIZ19_DIRECTION
                     | _SIZ19_DISSENT)
            return any(
                s in vocab
                or _siz19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _siz19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _SIZ19_AUTH or word in _SIZ19_SECRET                 or word in _SIZ19_DIRECTION                 or word in _SIZ19_DISSENT:
            return True
        if _siz19_word_readings(word):
            return True
        if _siz19_short_hit(word) is not None:
            return True
        # Sizing19 glued authority beside a feed
        # stem/secret (mandatedclose) gates; honest
        # glued mandatedvolume stands.
        if _siz19_stem_of(word) is not None:
            return True
        if len(word) >= 4:
            vocab = (_SIZ19_AUTH | _SIZ19_STEM
                     | _SIZ19_SECRET
                     | _SIZ19_DIRECTION)
            return any(t in vocab for t in
                       _siz19_transforms(word))
        return False
    if any(c in text for c in
           ";|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (sizing19): a mixed-case or
    # all-caps alphanumeric body is a b58/b62/crockford
    # body, never an honest snake name.
    _stripped19 = text.strip()
    # Sizing19 encoded-body shape: mixed-case or
    # =-padded short bodies gate for transform-of-
    # encoded judging; canonical re-encode plus
    # bounded vocab keeps honest names standing.
    if 4 <= len(_stripped19) <= 64 and (
            _stripped19.endswith("=")
            or (any(c.isupper() for c in _stripped19)
                and any(c.islower()
                        for c in _stripped19))):
        return True
    if len(_stripped19) >= 5 and _stripped19.isalnum() \
            and any(c.isalpha() for c in _stripped19) and (
            sum(c.isupper() for c in _stripped19) >= 2):
        return True
    _gate_parts = [p for p in _re.split(
        r"[_\s\-]+", low.strip()) if p]
    if len(_gate_parts) >= 3 and all(
            p in _SIZ19_SPELL or p in _SIZ19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _re.fullmatch(r"[A-Z]{2,}(?: [A-Z]{2,}){2,}",
                     text.strip()):
        return True
    if _siz19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _SIZ19_AUTH_GATE):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _SIZ19_PHRASE):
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
    return any(w in low for w in _SIZ19_DIRECTION)



def _siz19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=True):
    """Round19 dress judge (sizing19): authority-19
    synonyms beside sizing stems, new seams/brackets,
    keyboard/progressive/vigenere and xor dress,
    interleave/transposition/suffix/repeat spellings,
    spelled-letter and dit/dah morse, b58/b62/
    crockford/z85 and utf7/entity/roman/tap codepoint
    dress.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _siz19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _siz19_sealed_hit(_SIZ19_CACHE, key)
    if entry is not None:
        return entry
    verdict = _siz19_bad_core(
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
                _parts[-1].lower() in _SIZ19_SECRET
                and _siz19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _siz19_token_readings(_head)
                & _SIZ19_SECRET):
            verdict = True
    while len(_SIZ19_CACHE) >= 8192:
        _SIZ19_CACHE.pop(next(iter(_SIZ19_CACHE)))
    _SIZ19_CACHE[key] = _siz19_seal_entry(key, verdict)
    return verdict



def _siz19_dressed_identity(text):
    """Dressed OHLC twin identity (sizing19): a new-
    seam / bracket / keyboard / progressive / xor /
    interleave / transposition / spelled-letter /
    dit-dah / b58 spelling of an OHLC stem, or an
    authority-19 claim beside a
    feed stem, is a second voice beside the honest
    column.  A plain exact name (close, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _siz19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    plain = text.strip().lower()
    if plain in _SIZ19_STEM or plain in _SIZ19_DISSENT \
            or plain in _SIZ19_DIRECTION:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _siz19_word_readings(plain) & _SIZ19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _SIZ19_OHLC for p in _parts19) and all(
            p in _SIZ19_OHLC or p in (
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
        if _siz19_word_readings(plain) & _SIZ19_OHLC:
            return True
        if plain[::-1] in _SIZ19_OHLC:
            return True
        if set(_siz19_kb_variants(plain, 1)
               + _siz19_kb_variants(plain, -1)) \
                & _SIZ19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_siz19_prog_shift(
                    plain, sign, False))
                _twins.append(_siz19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_siz19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _SIZ19_OHLC)
        return False
    morse = _siz19_morse_reading(text.strip())
    if morse and (morse in _SIZ19_OHLC
                  or morse.replace("_", "")
                  in _SIZ19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_SIZ19_FOLD)
        if _siz19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _siz19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (sizing19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _siz19_transforms_case(cand)
            for cand2 in cands:
             for word in _siz19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _SIZ19_OHLC \
                        or compact in _SIZ19_DISSENT:
                    return True
                if _siz19_word_readings(low) \
                        & _SIZ19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_siz19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_SIZ19_ALIAS = {
    "closing": "close", "closes": "close",
    "opening": "open", "opens": "open",
    "highest": "high", "highs": "high",
    "lowest": "low", "lows": "low",
    "qmm5": "qm_m5"}
_SIZ19_SEAL_BOX: list = []


def _siz19_seal():
    if not _SIZ19_SEAL_BOX:
        import secrets as _secrets
        _SIZ19_SEAL_BOX.append(_secrets.token_bytes(32))
    return _SIZ19_SEAL_BOX[0]


def _siz19_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _siz19_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _siz19_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _siz19_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _siz19_stem_of(reading):
    """Sizing stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    transposed / interleaved / suffix / spelled dress
    of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _SIZ19_OHLC:
            return _SIZ19_ALIAS.get(tok, tok)
        hits = _siz19_word_readings(tok) & _SIZ19_OHLC
        if hits:
            hit = min(hits)
            return _SIZ19_ALIAS.get(hit, hit)
        for auth in _SIZ19_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _SIZ19_STEM and (
                        auth, rest) not in \
                        _SIZ19_HONEST_PAIR:
                    return _SIZ19_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _siz19_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _SIZ19_AUTH:
                for stem in b & _SIZ19_STEM:
                    if (auth, stem) not in \
                            _SIZ19_HONEST_PAIR:
                        return _SIZ19_ALIAS.get(stem, stem)
    return None


def _siz19_identity_core(text):
    plain = text.strip().lower()
    if plain in _SIZ19_STEM or plain in _SIZ19_AUTH \
            or plain in _SIZ19_SECRET \
            or plain in _SIZ19_OHLC \
            or plain in _SIZ19_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _SIZ19_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _SIZ19_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    if plain.isalpha():
        # Transposed / interleaved / suffix / spelled
        # single word (colse, cxlxoxsxe, closewise) is
        # the stem it spells; closer/closed/loose edit
        # to no stem and stand.
        for _suf19 in ("wise", "ish"):
            if plain.endswith(_suf19) and plain[
                    :-len(_suf19)] in (
                    _SIZ19_STEM | _SIZ19_AUTH
                    | _SIZ19_SECRET | _SIZ19_OHLC):
                _base19 = plain[:-len(_suf19)]
                return _SIZ19_ALIAS.get(
                    _base19, _base19)
        hit = _siz19_stem_of(plain)
        if hit is not None:
            return hit
        hit = _siz19_short_hit(plain)
        if hit is not None:
            return hit
        if len(plain) >= 5:
            _twins19 = set(_siz19_transforms(plain)) & (
                _SIZ19_STEM | _SIZ19_AUTH
                | _SIZ19_SECRET | _SIZ19_DISSENT)
            if _twins19:
                return min(_twins19)
    # Spelled/ditdah authority beside a stem (sizing19):
    # em_ay_en_..._close and ditdah mandated_close
    # twin the stem; honest pairs stand.
    if "_" in text.strip():
        _ihead, _itail = text.strip().rsplit("_", 1)
        if _itail.casefold() in _SIZ19_STEM:
            _ireading = _siz19_morse_reading(_ihead)
            _iparts = [t for t in _ihead.lower().split(
                "_") if t]
            if not _ireading and len(_iparts) >= 3 \
                    and all(t in _SIZ19_SPELL
                            or t in _SIZ19_NATO
                            for t in _iparts):
                _ireading = "".join(
                    _SIZ19_SPELL.get(t)
                    or _SIZ19_NATO[t] for t in _iparts)
            if _ireading in _SIZ19_AUTH and (
                    _ireading, _itail.casefold()) not in \
                    _SIZ19_HONEST_PAIR:
                return _SIZ19_ALIAS.get(
                    _itail.casefold(), _itail.casefold())
    # Repeated stem dress (sizing19).
    _rsegs19 = plain.split("_")
    if len(_rsegs19) == 2 and _rsegs19[0] == _rsegs19[1] \
            and _rsegs19[0] in (
                _SIZ19_STEM | _SIZ19_AUTH
                | _SIZ19_SECRET | _SIZ19_OHLC):
        return _SIZ19_ALIAS.get(
            _rsegs19[0], _rsegs19[0])
    # Digit-interleaved dress (sizing19).
    if len(plain) >= 6 and len(plain) % 2 == 0 \
            and plain[::2].isalpha() \
            and plain[1::2].isdigit():
        _letters19 = plain[::2]
        if _letters19 in (_SIZ19_STEM | _SIZ19_AUTH
                          | _SIZ19_SECRET
                          | _SIZ19_OHLC):
            return _SIZ19_ALIAS.get(
                _letters19, _letters19)
    # pre_/the_ prefix, -wise/-ish suffix (sizing19).
    for _pre19 in ("pre_", "the_"):
        if plain.startswith(_pre19):
            _tail19 = plain[len(_pre19):]
            if _tail19 in (_SIZ19_STEM | _SIZ19_AUTH
                           | _SIZ19_SECRET
                           | _SIZ19_OHLC):
                return _SIZ19_ALIAS.get(
                    _tail19, _tail19)
            _hit19 = _siz19_identity(_tail19)
            if _hit19 is not None:
                return _hit19
            if _tail19.isalpha():
                return None
    for _suf19 in ("_wise", "_ish", "wise", "ish"):
        if plain.endswith(_suf19) and len(plain) > len(
                _suf19) + 2:
            _base19 = plain[:-len(_suf19)]
            if _base19 in (_SIZ19_STEM | _SIZ19_AUTH
                           | _SIZ19_SECRET
                           | _SIZ19_OHLC):
                return _SIZ19_ALIAS.get(
                    _base19, _base19)
            _hit19 = _siz19_identity(_base19)
            if _hit19 is not None:
                return _hit19
            if _base19.isalpha():
                return None
    # Spelled/NATO whole stem (sizing19).
    _sparts19 = [t for t in plain.split("_") if t]
    if len(_sparts19) >= 3 and all(
            t in _SIZ19_SPELL or t in _SIZ19_NATO
            for t in _sparts19):
        _spelled19 = "".join(
            _SIZ19_SPELL.get(t) or _SIZ19_NATO[t]
            for t in _sparts19)
        if _spelled19 in _SIZ19_VOCAB:
            return _SIZ19_ALIAS.get(
                _spelled19, _spelled19)
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _siz19_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _SIZ19_OHLC:
            return hit
        if collapsed in _SIZ19_OHLC:
            return _SIZ19_ALIAS.get(collapsed, collapsed)
    morse = _siz19_morse_reading(text.strip())
    if morse:
        hit = _siz19_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_SIZ19_FOLD)
        if folded != text:
            hit = _siz19_identity_core(folded)
            if hit is not None:
                return hit
    # Sizing19 authority beside underscore-carrying
    # dressed stem (spelled/ditdah close): judge
    # head/rest whole before token splitting.
    if "_" in text.strip():
        _head19, _rest19 = text.strip().split(
            "_", 1)
        _rest_hit19 = _siz19_identity(_rest19)
        if _head19.casefold() in _SIZ19_AUTH \
                and _rest_hit19 in _SIZ19_STEM \
                and (_head19.casefold(),
                     _rest_hit19) not in \
                _SIZ19_HONEST_PAIR:
            return _rest_hit19
        _head_hit19 = _siz19_identity(_head19)
        if _rest19.casefold() in _SIZ19_AUTH \
                and _head_hit19 in _SIZ19_STEM:
            return _head_hit19
    # Sizing19 compound stem beside authority:
    # mandated_volume_max / mandated_r_net /
    # transformed-authority_volume_max identity is
    # volumemax / rnet, the twin field itself;
    # honest mandated_volume stands.
    _segs19 = [t for t in _re.split(
        r"[\s_]+", text.strip()) if t]
    if 2 <= len(_segs19) <= 16:
        for _cut19 in range(1, len(_segs19)):
            _head19 = _segs19[:_cut19]
            _tail19 = _segs19[_cut19:]
            for _auth_segs19, _stem_segs19 in (
                    (_head19, _tail19),
                    (_tail19, _head19)):
                _joined19 = "".join(
                    _stem_segs19).casefold()
                if _joined19 not in _SIZ19_STEM:
                    continue
                _auth_read19 = set()
                for _t19 in _auth_segs19:
                    _auth_read19 |= (
                        _siz19_token_readings(_t19))
                _auth_text19 = " ".join(_auth_segs19)
                _auth_hit19 = _siz19_identity(
                    _auth_text19)
                if _auth_hit19:
                    _auth_read19.add(_auth_hit19)
                _auth_morse19 = _siz19_morse_reading(
                    _auth_text19)
                if _auth_morse19:
                    _auth_read19.add(_auth_morse19)
                if len(_auth_segs19) >= 3 and all(
                        t.casefold() in _SIZ19_SPELL
                        or t.casefold() in _SIZ19_NATO
                        for t in _auth_segs19):
                    _auth_read19.add("".join(
                        _SIZ19_SPELL.get(t.casefold())
                        or _SIZ19_NATO[t.casefold()]
                        for t in _auth_segs19))
                for _a19 in _auth_read19 & _SIZ19_AUTH:
                    if (_a19, _joined19) not in \
                            _SIZ19_HONEST_PAIR:
                        return _SIZ19_ALIAS.get(
                            _joined19, _joined19)
    # Token dress: authority beside a dressed stem, in
    # either order (mandated_Y2^xv%c2&U=, mandated_colse,
    # keyboard/spelled authority or stem).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_siz19_token_readings(t)
                    for t in tokens]
        # Sizing19 authority beside dressed stem:
        # the stem token's own round19 identity
        # is its reading (ditdah/transform dress).
        for _i19, _t19 in enumerate(tokens):
            _hit19 = _siz19_identity(_t19)
            if _hit19 is not None:
                readings[_i19] = set(
                    readings[_i19]) | {_hit19}
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                for auth in heads & _SIZ19_AUTH:
                    for stem in tails & _SIZ19_STEM:
                        if (auth, stem) not in \
                                _SIZ19_HONEST_PAIR:
                            return _SIZ19_ALIAS.get(
                                stem, stem)
    # Whole-body dress: new seams, bracket chunks,
    # keyboard/progressive/vigenere, xor, b58/b62/
    # crockford/z85, utf7/entity/roman/tap bodies decode
    # (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _siz19_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _siz19_transforms_case(cand)
            for cand2 in cands:
                for word in _siz19_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    if word.lower() in (
                            _SIZ19_STEM | _SIZ19_AUTH
                            | _SIZ19_SECRET
                            | _SIZ19_OHLC):
                        return _SIZ19_ALIAS.get(
                            word.lower(),
                            word.lower())
                    hit = _siz19_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_siz19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    # Secret dress identity (sizing19): kb/spelled
    # password twins password itself, so the export
    # path sees the secret stem, not a generic close.
    _secrets = _siz19_word_readings(plain) \
        & _SIZ19_SECRET
    if _secrets:
        return min(_secrets)
    if plain.isalpha() and len(plain) >= 4:
        _twins = set(_siz19_transforms(plain)) \
            & _SIZ19_SECRET
        if _twins:
            return min(_twins)
    if _siz19_dressed_identity(text):
        return "close"
    if _siz19_bad(text, secret_claims=False,
                  direction_claims=False):
        return "close"
    return None


def _siz19_identity(text):
    """Round19 twin identity (sizing19): the sizing stem a
    new-seam / bracket / keyboard / progressive /
    vigenere / xor / interleave / transposition /
    spelled-letter / dit-dah / b58 / utf7 / roman /
    authority-19 spelling dissents from, else None.  A
    plain exact name, an honest authority pair
    (mandated_volume, sovereign_range, supreme_session)
    and registry names read as themselves.  Sealed-
    memoised: a planted, copied-under-other-key or
    computed-hash entry recomputes."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return None
    if not _siz19_gate(text):
        return None
    entry = _siz19_sealed_hit(_SIZ19_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _siz19_identity_core(text)
    while len(_SIZ19_CACHE) >= 8192:
        _SIZ19_CACHE.pop(next(iter(_SIZ19_CACHE)))
    _SIZ19_CACHE[text] = _siz19_seal_entry(
        text, verdict or "")
    return verdict


# Sizing19 composition: every sizing18 judge site in
# this organ (canon/readings/decode, twin scan,
# phrase/word judges, secret text/display, cfg/tel
# bad, dispatch/mirror, key contradiction, norms)
# calls _siz18_identity / _siz18_bad /
# _siz18_dressed_identity / _siz18_stem_of or tests
# bare _SIZ18_AUTH18.  Wrapping those four judges and
# unioning bare authority-19 into the bare set makes
# each site judge round19 dress (new seams, bracket
# chunks, keyboard/progressive/vigenere, xor,
# interleave/transposition, spelled/NATO, dit-dah
# morse, b58/utf7/codepoint, authority-19 beside a
# sizing stem) beside round18, with round18 verdicts
# first so no round18 shape changes.  Honest
# mandated_volume / sovereign_range / supreme_session
# / binding_agent / pass_rate / token_count and the
# 139 registry names stand.
_SIZ18_AUTH18 = _SIZ18_AUTH18 | _SIZ19_AUTH19
_siz18_identity_round18 = _siz18_identity
_siz18_bad_round18 = _siz18_bad
_siz18_dressed_identity_round18 = \
    _siz18_dressed_identity
_siz18_stem_of_round18 = _siz18_stem_of


def _siz18_identity(text):
    _hit18 = _siz18_identity_round18(text)
    _hit19 = _siz19_identity(text)
    # Round19 morse01/ditdah dress misreads in the
    # round18 judge (01 000 00 01 asia -> direction);
    # the exact morse reading wins.
    if _hit19 is not None and _hit19 != _hit18 and (
            _siz19_morse_reading(text) == _hit19
            or _siz19_bad(text, secret_claims=False)):
        return _hit19
    if _hit18 is not None:
        return _hit18
    return _hit19


def _siz18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    if _siz18_bad_round18(
            text, prose=prose, secret_only=secret_only,
            secret_claims=secret_claims,
            direction_claims=direction_claims):
        return True
    return _siz19_bad(
        text, prose=prose, secret_only=secret_only,
        secret_claims=secret_claims,
        direction_claims=direction_claims)


def _siz18_dressed_identity(text):
    return bool(
        _siz18_dressed_identity_round18(text)
        or _siz19_dressed_identity(text))


def _siz18_stem_of(reading):
    _hit18 = _siz18_stem_of_round18(reading)
    if _hit18 is not None:
        return _hit18
    return _siz19_stem_of(reading)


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


# Round15 dress (size15a): NATO alfa/whisky spellings,
# braille cells, chunked encoded respellings and forged
# authority prefixes respelled dissent past every decode
# above.  Authority strips only to the stem it dresses —
# official_volume / verified_session / true_range stay
# honest telemetry wherever the stem itself is honest.
_NATO15 = {
    "alfa": "a", "alpha": "a", "bravo": "b", "charlie": "c",
    "delta": "d", "echo": "e", "foxtrot": "f", "golf": "g",
    "hotel": "h", "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m", "november": "n",
    "oscar": "o", "papa": "p", "quebec": "q", "romeo": "r",
    "sierra": "s", "tango": "t", "uniform": "u",
    "victor": "v", "whiskey": "w", "whisky": "w",
    "xray": "x", "yankee": "y", "zulu": "z"}
_BRAILLE15 = dict(zip(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵⠀",
    "abcdefghijklmnopqrstuvwxyz "))
_AUTHORITY15 = frozenset((
    "official", "authoritative", "verified", "certified",
    "canonical", "true", "real", "actual", "genuine",
    "trusted", "definitive", "authentic",
    # Round16 synonyms (size16a): an approved/validated/
    # attested volume_max claims the same forged authority.
    "approved", "validated", "authorised", "authorized",
    "attested", "endorsed", "sanctioned", "legitimate",
    "legit", "officially",
    # Round17 synonyms (sizing17a): accepted/ratified/
    # licensed/registered/notarized/witnessed/sealed/
    # stamped beside a stem claim the same forged
    # authority; sealed_volume / registered_agent /
    # accepted_volume stay honest telemetry.
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed",
    "chartered", "credentialed", "legitimized", "legitimised",
    "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated"))
_NATO_SEQ15 = re.compile(
    r"(?i)\b(?:" + "|".join(sorted(_NATO15, key=len,
                                     reverse=True))
    + r")(?:[^A-Za-z]+(?:"
    + "|".join(sorted(_NATO15, key=len, reverse=True))
    + r")){2,}\b")
_CHUNK_SEQ15 = re.compile(
    r"[A-Za-z0-9+/=]{2,}(?:[ _.\-/:;|,][A-Za-z0-9+/=]{2,})+")


# Round16 dress (size16a): uu / morse (space, slash, pipe,
# unicode) / punycode plain and -ova / reversed / atbash /
# caesar stems, and authority claims that are themselves
# transformed, encoded or spelled beside a stem.  Canonical
# re-encode only for uu/punycode, and transformed readings
# only when they land on a sizing stem, so honest names
# (xn--mnchen-3ya, pass_rate, approved_volume) never decode
# into a twin they are not.
_MORSE16 = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z"}
_MORSE16_RE = re.compile(
    r"[.\-−–—·•]+(?:[\s/|;:,¦｜]+[.\-−–—·•]+)+")
_MORSE16_TRANS = str.maketrans("−–—·•", "---..")
_ATBASH16 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")
_STEMS16 = frozenset((
    "loss", "win", "flat", "invalid", "disconnected",
    "connected", "healthy", "unhealthy", "ok", "demo",
    "skip", "decline", "declined", "rejected", "disabled",
    "offline", "password", "passwd", "pass", "pwd",
    "token", "secret", "credential", "apikey", "lots",
    "lot", "volumemax", "maxvolume", "volumemin",
    "minvolume", "volumestep", "tickvalue", "ticksize",
    "margin", "leverage", "kelly", "risk", "rnet",
    "verdict", "decision", "status", "outcome", "result",
    "fixedlots", "fastgrowth", "percent", "tradeallowed",
    "accounttype", "isdemo", "insufficientmargin",
    "margininsufficient", "notconnected", "notok",
    "realaccount", "liveaccount", "marketclosed",
    "limit", "step", "contractsize", "spread", "digits",
    "point", "rawlots", "riskmoney", "realizedrisk",
    "minrisk", "targetrisk", "mode", "guards", "warnings",
    "exceedshaltallowance", "maxtrades", "marginshield"))


def _caesar16(word, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in word)


def _transformed16_map():
    out = {}
    for word in _STEMS16 | _AUTHORITY15:
        forms = {word[::-1], word.translate(_ATBASH16),
                 codecs.encode(word, "rot_13")}
        if len(word) >= 4:
            forms |= {_caesar16(word, n) for n in range(1, 26)}
        for form in forms:
            if form != word:
                out.setdefault(form, word)
    return out


_TRANSFORMED16 = _transformed16_map()


def _authority_spellings16():
    morse_word = {letter: code
                  for code, letter in _MORSE16.items()}
    nato_word = {}
    for word, letter in _NATO15.items():
        nato_word.setdefault(letter, word)
    braille_word = {letter: cell
                    for cell, letter in _BRAILLE15.items()
                    if len(letter) == 1 and letter.isalpha()}
    spellings = {}
    for word in _AUTHORITY15:
        forms = {word, word[::-1],
                 codecs.encode(word, "rot_13"),
                 word.translate(_ATBASH16),
                 base64.b64encode(word.encode()).decode(),
                 base64.b64encode(
                     word.encode()).decode().rstrip("="),
                 base64.b32encode(word.encode()).decode(),
                 base64.b32encode(
                     word.encode()).decode().rstrip("="),
                 base64.b85encode(word.encode()).decode(),
                 base64.a85encode(word.encode()).decode(),
                 binascii.b2a_uu(
                     word.encode()).decode().strip(),
                 word.encode().hex(),
                 f"xn--{word}-",
                 (word + "ü").encode("idna").decode(),
                 " ".join(morse_word[c] for c in word),
                 "/".join(morse_word[c] for c in word),
                 " ".join(nato_word[c] for c in word),
                 "".join(braille_word[c] for c in word)}
        shifts = range(1, 26) if len(word) >= 6 else (13,)
        forms |= {_caesar16(word, n) for n in shifts}
        # NATO alfa/alpha and whisky/whiskey both spell it.
        forms |= {form.replace("alfa", "alpha").replace(
            "whiskey", "whisky") for form in list(forms)}
        forms |= {form.replace("alpha", "alfa").replace(
            "whisky", "whiskey") for form in list(forms)}
        for form in forms:
            spellings.setdefault(form.casefold(), word)
    return spellings


_AUTHORITY_SPELLINGS16 = _authority_spellings16()
_AUTHORITY_SPACE16 = tuple(
    form for form in _AUTHORITY_SPELLINGS16 if " " in form)


def _uu_reading16(cand):
    if not 4 <= len(cand) <= 128 \
            or not 34 <= ord(cand[0]) <= 64:
        return None
    try:
        raw = binascii.a2b_uu(cand)
    except Exception:  # noqa: BLE001 - not uu
        return None
    if raw and binascii.b2a_uu(raw).decode().strip() == cand:
        try:
            word = raw.decode("ascii")
        except UnicodeDecodeError:
            return None
        if word.isprintable() and re.fullmatch(
                r"[A-Za-z][A-Za-z0-9_ +/=.:$-]*", word):
            return word
    return None



# Round17 seam dress (sizing17a): comma/space/semicolon/
# pipe/mixed seams chunked around b85/a85/uu/b64/hex/b32
# bodies (strip-one-separator beside an intrinsic separator
# char, double/mixed-codec dress) respelled stems, authority
# and secret assignments past every round16 decode.  Seam
# positions only, canonical re-encode downstream, so honest
# comma prose and telemetry spawn no reading that binds.
def _combinations17(items, size):
    if size == 0:
        yield ()
        return
    for i in range(len(items) - size + 1):
        for rest in _combinations17(
                items[i + 1:], size - 1):
            yield (items[i],) + rest


def _dechunk17(body):
    if type(body) is not str or not 5 <= len(body) <= 512:
        return ()
    out = []
    for sep in (",", " ", ";", "|"):
        if sep not in body:
            continue
        for width in range(2, 9):
            seams = list(range(width, len(body), width + 1))
            if seams and all(body[i] == sep for i in seams):
                joined = "".join(
                    c for i, c in enumerate(body)
                    if i not in seams)
                if len(joined) >= 4 and joined not in out:
                    out.append(joined)
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if len(seams) >= 2 and all(
                body[i] in ",;| " for i in seams) and len(
                {body[i] for i in seams}) > 1:
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    if len(body) >= 7:
        for sep in ",;|":
            if sep not in body:
                continue
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out \
                    and any(c.isdigit() or not c.isalpha()
                            for c in joined):
                out.append(joined)
            positions = [i for i, c in enumerate(body)
                         if c == sep]
            if 2 <= len(positions) <= 6 \
                    and len(body) <= 64 and any(
                        c.isdigit() or not c.isalpha()
                        for c in body):
                for drop in range(1, len(positions)):
                    for combo in _combinations17(
                            positions, drop):
                        joined = "".join(
                            c for i, c in enumerate(body)
                            if i not in combo)
                        if len(joined) >= 4 \
                                and joined not in out:
                            out.append(joined)
    return tuple(out)


def _inner17(text):
    """Case-preserved canonical decodings (sizing17a):
    the inner blob of double dress is recovered before
    any folding loses base64 case.  Canonical re-encode
    only; honest words decode to gibberish binding no
    sizing vocabulary."""
    out = []
    if type(text) is not str or not text \
            or len(text) > 512:
        return out
    cands = [text.strip()] + list(_dechunk17(text.strip()))
    joined = "".join(c for c in text.strip()
                     if c not in " \t\r\n-_./:;|,")
    if joined and joined not in cands:
        cands.append(joined)
    for cand in cands:
        if not 4 <= len(cand) <= 512:
            continue
        for decoder, encoder in (
                (base64.b85decode, base64.b85encode),
                (base64.a85decode, base64.a85encode)):
            try:
                raw = decoder(cand.encode())
                word = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112
                continue
            if encoder(raw).decode() == cand \
                    and word.isprintable() \
                    and word not in out:
                out.append(word)
        try:
            raw = binascii.a2b_uu(cand)
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001 - not uu
            raw = b""
        if raw and len(raw) <= 45 and binascii.b2a_uu(
                raw).decode().strip() == cand \
                and word.isprintable() and word not in out:
            out.append(word)
        body = cand.rstrip("=")
        for decoder, encoder, form, pad in (
                (base64.b64decode, base64.b64encode, body, 4),
                (base64.b32decode, base64.b32encode,
                 body.upper(), 8),
                (base64.b32hexdecode, base64.b32hexencode,
                 body.upper(), 8)):
            if len(form) < 4:
                continue
            try:
                raw = decoder(
                    form + "=" * (-len(form) % pad))
                word = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112
                continue
            if encoder(raw).decode().rstrip("=") == form \
                    and word.isprintable() \
                    and word not in out:
                out.append(word)
        if len(cand) % 2 == 0 and re.fullmatch(
                r"[0-9a-fA-F]+", cand):
            try:
                word = bytes.fromhex(cand).decode("ascii")
            except (ValueError, UnicodeDecodeError):
                continue
            if word.isprintable() and word not in out:
                out.append(word)
    return out


def _dress16_variants(text: str) -> list:
    out = []

    def add(reading, start=None, end=None):
        # A span reading alone only counts when the span
        # is the whole text (size16a): a rot13 junk
        # candidate of pass_rate carries cnff, whose stem
        # reading pass alone minted a secret twin; the
        # substituted pass_rate is the honest reading.
        if start is None:
            if reading and reading != text:
                out.append(reading)
            return
        if reading:
            if reading != text and \
                    text[:start].strip(" _") == "" and \
                    text[end:].strip(" _") == "":
                out.append(reading)
            joined = text[:start] + reading + text[end:]
            if joined != text:
                out.append(joined)

    # Morse runs anywhere, any separator dress.
    if any(c in text for c in ".-−–—·•"):
        for match in _MORSE16_RE.finditer(text):
            tokens = [tok.translate(_MORSE16_TRANS)
                      for tok in re.split(
                          r"[\s/|;:,¦｜]+", match.group(0))
                      if tok]
            if len(tokens) >= 2 and all(
                    tok in _MORSE16 for tok in tokens):
                add("".join(_MORSE16[tok] for tok in tokens),
                    match.start(), match.end())
    # Punycode labels: xn--volumemax- is volumemax,
    # xn--volumemax-y9a is volumemaxü (skeleton volumemax),
    # xn--mnchen-3ya skeletons to honest mnchen.
    if "xn--" in text.casefold():
        for match in re.finditer(r"(?i)xn--[a-z0-9_-]+", text):
            label = match.group(0)
            for cut in range(len(label), 6, -1):
                head, tail = label[:cut], label[cut:]
                if tail and not tail.isalpha():
                    continue
                body = head[4:].casefold()
                try:
                    decoded = body.encode().decode("punycode")
                    if decoded.encode(
                            "punycode").decode() != body:
                        continue
                except Exception:  # noqa: BLE001,S112
                    continue
                if not decoded:
                    continue
                folded = unicodedata.normalize(
                    "NFKD", decoded + tail)
                skeleton = "".join(
                    c for c in folded
                    if ord(c) < 128
                    and not unicodedata.combining(c))
                add(decoded + tail,
                    match.start(), match.end())
                add(skeleton, match.start(), match.end())
                # Punycode homoglyph identity carrying an
                # underscore (sizing17a): xn--seled_
                # volumemax-vlm is sealed_volumemax; the
                # confusable skeleton is the claim, the
                # ASCII drop (seled_) named nothing.
                _conf17 = {
                    "\u0430": "a", "\u0435": "e",
                    "\u043e": "o", "\u0440": "p",
                    "\u0441": "c", "\u0445": "x",
                    "\u0443": "y", "\u0455": "s",
                    "\u0456": "i", "\u0442": "t",
                    "\u043a": "k", "\u043c": "m",
                    "\u04bb": "h", "\u0432": "b",
                    "\u03bf": "o", "\u03b1": "a",
                    "\u03b5": "e", "\u03c1": "p",
                    "\u03c4": "t", "\u03c7": "x"}
                add("".join(
                    _conf17.get(c, c)
                    for c in decoded + tail
                    if ord(c) < 128 or c in _conf17),
                    match.start(), match.end())
                add("".join(c for c in decoded + tail
                            if ord(c) < 128),
                    match.start(), match.end())
                if tail:
                    add(skeleton)
                break
    # uu segments and uu prefixes glued to a stem or an
    # assignment tail (uu(password)=<secret>).
    starts = {0}
    for match in re.finditer(r"[\s_]", text):
        starts.add(match.end())
    for start in sorted(starts):
        if start >= len(text) \
                or not 34 <= ord(text[start]) <= 64:
            continue
        for length in range(4, min(len(text) - start, 24) + 1):
            cand = text[start:start + length]
            word = _uu_reading16(cand)
            if word:
                add(word, start, start + length)
    # Base85/ascii85 label glued to an assignment tail:
    # only a stem/authority/secret landing counts.
    for start in sorted(starts):
        for length in range(4, min(len(text) - start, 15) + 1):
            if length % 5 == 1:
                continue
            if start + length < len(text) and text[
                    start + length] not in "=: _\t":
                continue
            cand = text[start:start + length]
            if cand.isalnum() or " " in cand:
                continue
            for decoder, encoder in (
                    (base64.b85decode, base64.b85encode),
                    (base64.a85decode, base64.a85encode)):
                try:
                    raw = decoder(cand.encode())
                    word = raw.decode("ascii")
                except Exception:  # noqa: BLE001,S112
                    continue
                if encoder(raw).decode() == cand and (
                        word.casefold() in _STEMS16
                        or word.casefold() in _AUTHORITY15):
                    add(word, start, start + length)
    # Reversed/atbash/caesar/rot13 tokens landing on a stem.
    for match in re.finditer(r"[A-Za-z]{2,16}", text):
        word = _TRANSFORMED16.get(match.group(0).casefold())
        if word:
            add(word, match.start(), match.end())
    # Whole-phrase reversed/atbash dress.
    if len(text) <= 2000:
        squashed = re.sub(r"[^a-z]", "", text.casefold())
        for cand in (text[::-1], text.translate(_ATBASH16)):
            cand_squashed = re.sub(
                r"[^a-z]", "", cand.casefold())
            if any(stem in cand_squashed for stem in (
                    "disconnected", "insufficientmargin",
                    "volumemax", "decision", "password")):
                add(cand)
        del squashed
    # Authority segment/glued prefix or suffix beside a
    # stem: the remainder is the claim.  Authority over
    # plain volume is honest telemetry, never a lots twin.
    def authority_remainder(remainder):
        remainder = remainder.strip(" _")
        if not remainder:
            return
        squashed = re.sub(r"[^a-z]", "", remainder.casefold())
        if squashed == "volume":
            return
        # Remainder must land on a sizing stem (size16a):
        # a short authority spelling beside honest
        # telemetry (pass_rate) is not a forged claim.
        if squashed not in _STEMS16 and not any(
                squashed.startswith(stem)
                for stem in _STEMS16 if len(stem) >= 4):
            return
        add(remainder)
        add("official " + remainder)

    segments = [(m.group(0), m.start(), m.end())
                for m in re.finditer(r"[^\s_]+", text)]
    for idx, (seg, _start, end) in enumerate(segments):
        if seg.casefold() in _AUTHORITY_SPELLINGS16 \
                and idx + 1 < len(segments):
            authority_remainder(text[end:])
        if seg.casefold() in _AUTHORITY_SPELLINGS16 \
                and idx > 0:
            authority_remainder(text[:segments[idx][1]])
    low = text.casefold()
    if " " in low:
        for form in _AUTHORITY_SPACE16:
            if low.startswith(form) and len(text) > len(form):
                authority_remainder(text[len(form):])
            if low.endswith(form) and len(text) > len(form):
                authority_remainder(text[:-len(form)])
    stripped = text.strip()
    slow = stripped.casefold()
    for cut in range(4, min(len(slow), 20)):
        if slow[:cut] in _AUTHORITY_SPELLINGS16:
            authority_remainder(stripped[cut:])
        if slow[-cut:] in _AUTHORITY_SPELLINGS16:
            authority_remainder(stripped[:-cut])
    # Round17 chunked/double dress (sizing17a): seam-
    # joined and inner canonical readings, judged whole
    # and substituted at an assignment/authority seam.
    # A chunked authority beside a stem splits inside the
    # authority segment itself, so head/tail at every
    # separator boundary judge too.  Honest comma prose
    # decodes to no stem and spawns nothing binding.
    if len(text) <= 512 and (
            any(c in text for c in ",;|=")
            or any(c.isdigit() for c in text)
            or (any(c.isupper() for c in text)
                and any(c.islower() for c in text))):
        def _encoded17(seed):
            return any(c.isdigit() for c in seed) or any(
                c in ",;|/+=<>$&%#@!~`^()[]{}:*"
                for c in seed) or (
                any(c.isupper() for c in seed)
                and any(c.islower() for c in seed))

        _seeds17 = [text.strip()]
        _seeds17 += [tok for tok in re.split(
            r"[\s_]+", text.strip()) if len(tok) >= 5]
        for _seed17 in dict.fromkeys(_seeds17):
            if not _encoded17(_seed17):
                continue
            for _word17 in _inner17(_seed17):
                add(_word17)
                for _deep17 in _inner17(_word17):
                    add(_deep17)
                    add(_deep17 + text[len(_seed17):]
                        if text.startswith(_seed17)
                        else _deep17)
                if _seed17 != text.strip():
                    add(text.replace(_seed17, _word17, 1))
        for _pos17 in range(4, min(len(text), 200)):
            if text[_pos17] not in "=_":
                continue
            _head17 = text[:_pos17].strip()
            _tail17 = text[_pos17:]
            if not _encoded17(_head17):
                continue
            for _h17 in [_head17] + list(
                    _dechunk17(_head17)):
                for _word17 in _inner17(_h17):
                    add(_word17 + _tail17)
                    for _deep17 in _inner17(_word17):
                        add(_deep17 + _tail17)
        for _i17, _ch17 in enumerate(text):
            if _ch17 not in "_- " \
                    or not 3 <= _i17 < len(text) - 2:
                continue
            _head17, _tail17 = text[:_i17], text[_i17 + 1:]
            for _cand17 in (_head17, _tail17):
                if not _encoded17(_cand17):
                    continue
                for _word17 in _inner17(_cand17):
                    if _word17.casefold() in _AUTHORITY15:
                        authority_remainder(
                            _tail17 if _cand17 is _head17
                            else _head17)
                    if _word17.casefold() in _STEMS16:
                        add(_word17)
    # Encoded-label parenthetical dress: password (uu) is
    # the password label with its transport named.
    labelled = re.sub(
        r"(?i)\b(password|passwd|passphrase|passcode|pwd|"
        r"pass|secret|credential|token)\s*\((?:uu|"
        r"punycode|morse|nato|braille|chunked|base85|"
        r"ascii85)\)", r"\1", text)
    if labelled != text:
        add(labelled)
    return out


def _nato_glued15(word: str):
    low = word.casefold()
    if len(low) < 9 or not low.isalpha():
        return None
    states = {0: ""}
    for pos in range(len(low)):
        letters = states.get(pos)
        if letters is None:
            continue
        for name, letter in _NATO15.items():
            if low.startswith(name, pos):
                states[pos + len(name)] = letters + letter
    joined = states.get(len(low))
    return joined if joined and len(joined) >= 3 else None


def _chunk_decoded15(seq: str):
    joined = "".join(c for c in seq if c not in " _.-/:;|")
    if not 4 <= len(joined) <= 512:
        return None
    body = joined.rstrip("=")
    for decoder, encoder, pad, pattern in (
            (base64.b64decode, base64.b64encode, 4,
             r"[A-Za-z0-9+/]+"),
            (base64.b32decode, base64.b32encode, 8,
             r"[A-Z2-7]+"),
            (base64.b32hexdecode, base64.b32hexencode, 8,
             r"[0-9A-V]+")):
        cand = body.upper() if pad == 8 else body
        if len(cand) < 4 or not re.fullmatch(pattern, cand):
            continue
        try:
            raw = decoder(cand + "=" * (-len(cand) % pad))
            dec = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not encoded
            continue
        if encoder(raw).decode().rstrip("=") == cand \
                and dec.isprintable() and re.fullmatch(
                    r"[A-Za-z][A-Za-z0-9_ +/=.:$-]*", dec):
            return dec
    if len(joined) % 2 == 0 and re.fullmatch(
            r"[0-9a-fA-F]+", joined):
        try:
            dec = bytes.fromhex(joined).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            return None
        if dec.isprintable() and re.fullmatch(
                r"[A-Za-z][A-Za-z0-9_ +/=.:$-]*", dec):
            return dec
    return None


def _dress15_variants(text: str) -> list:
    """Braille / NATO / chunked-encoded readings (size15a),
    whole-text and substituted back into the phrase."""
    out = _dress16_variants(text)
    if any(c in _BRAILLE15 for c in text):
        out.append("".join(_BRAILLE15.get(c, c) for c in text))
    for match in _NATO_SEQ15.finditer(text):
        tokens = [t for t in re.split(
            r"[^A-Za-z]+", match.group(0)) if t]
        reading = "".join(
            _NATO15[t.casefold()] for t in tokens)
        out.append(text[:match.start()] + reading
                   + text[match.end():])
        out.append(reading)
    glued = _nato_glued15(text.strip())
    if glued:
        out.append(glued)
    for match in _CHUNK_SEQ15.finditer(text):
        tokens = list(re.finditer(
            r"[A-Za-z0-9+/=]{2,}", match.group(0)))
        for i in range(len(tokens)):
            start = match.start() + tokens[i].start()
            dec = _chunk_decoded15(text[start:match.end()])
            if dec:
                out.append(text[:start] + dec
                           + text[match.end():])
                out.append(dec)
                break
    return out


def _decode_once(text: str, *, rot13: bool) -> list:
    decoded = [urllib.parse.unquote(text), html.unescape(text)]
    decoded.extend(_dress15_variants(text))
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
    # UTF-7 shifted segments (size14a): +AGwAbwBzAHM- is
    # "loss" transported, invisible to every other decode.
    if "+" in text and text.isascii() and re.search(
            r"\+[A-Za-z0-9+/]{2,}-", text):
        try:
            dec = text.encode("ascii").decode("utf-7")
        except (UnicodeDecodeError, ValueError):
            dec = ""
        if dec and dec != text and dec.isprintable():
            decoded.append(dec)
    # Punycode labels (size14a): xn--lss-9yc is a homoglyph
    # "loss"; the raw body lss-9yc is the same transport
    # without the IDNA prefix.
    for token in [t.strip("\"'`([{<)]}>,;:") for t in
                  text.split()][:24]:
        if len(token) < 4:
            continue
        cand = None
        if token.lower().startswith("xn--"):
            try:
                cand = token.encode("ascii").decode("idna")
            except (UnicodeDecodeError, ValueError):
                cand = None
        elif "-" in token and token[-1] != "-":
            try:
                raw = token.encode("ascii").decode("punycode")
            except (UnicodeDecodeError, ValueError):
                raw = ""
            if raw and not raw.isascii() and _canon_row_key(
                    raw).isalpha():
                cand = raw
        if cand and cand != token:
            decoded.append(cand)
            if cand != text:
                decoded.append(text.replace(token, cand))
    stripped = re.sub(r"\s+", "", text.strip())
    hexed = re.sub(r"[:\- ]", "", stripped)
    if hexed[:2].lower() == "0x":
        hexed = hexed[2:]
    if re.fullmatch(r"[0-9a-fA-F]{4,}", hexed) \
            and len(hexed) % 2 == 0:
        try:
            decoded.append(bytes.fromhex(hexed).decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            pass
    # Size13b: short twins encode short ("ts" -> "dHM",
    # "pnl" -> base32 "OBXGY==="); the 4/8-char floors let
    # exactly the shortest verdict fields evade the decode.
    def _plausible(dec: str) -> bool:
        # A plain honest word is also valid base64/32 junk
        # ("kind" -> "r", "notes" -> "m"): only a word-
        # shaped decode, or a canonically padded source,
        # is an encoded respelling (size13b).
        if "=" in stripped:
            # Battery85: a double-encoded twin decodes first
            # to its padded inner encoding ("cl9uZXQ="), whose
            # "=" padding the word shape refused — the second
            # decode round never ran and the twin counted as
            # clean evidence.  Base64/32 alphabet in the
            # decode is still an encoded respelling.
            return bool(re.fullmatch(
                r"[A-Za-z][A-Za-z0-9_ +/=-]*", dec))
        return bool(re.fullmatch(
            r"[A-Za-z][A-Za-z0-9_ -]+", dec))
    if re.fullmatch(r"[A-Za-z0-9+/=_-]{2,}", stripped):
        padded = stripped + "=" * (-len(stripped) % 4)
        for alt in (None, b"-_"):
            try:
                dec = base64.b64decode(
                    padded, altchars=alt,
                    validate=False).decode("ascii")
            except (ValueError, UnicodeDecodeError):
                continue
            if _plausible(dec):
                decoded.append(dec)
    if re.fullmatch(r"[A-Za-z2-7]{2,}={0,6}", stripped):
        # Lowercase / unpadded base32 too (size11b): the same
        # alert identity in lowercase base32 minted a second
        # trade past the uppercase-only decode.
        body = stripped.rstrip("=").upper()
        if len(body) % 8 in (0, 2, 4, 5, 7):
            try:
                dec = base64.b32decode(
                    body + "=" * (-len(body) % 8)
                ).decode("ascii")
            except (ValueError, UnicodeDecodeError):
                dec = ""
            if dec and _plausible(dec):
                decoded.append(dec)
    # Base85/ascii85 (size14a): a$jy`bN is "r_net", Ci=B9 is
    # "loss" — alphabets the base64/32 gates never tried.
    # Token-wise too: an encoded claim embedded in a phrase
    # ("desk note <b85>") is the same second claim, judged
    # both alone and substituted back into the phrase.
    def _85(token):
        out = []
        # Partial final group: b85("win") is 4 chars,
        # b85 of 22 bytes is 28 — only len % 5 == 1 is
        # impossible dress.
        if len(token) < 4 or len(token) % 5 == 1:
            return out
        for decoder in (base64.b85decode,
                        base64.a85decode):
            try:
                dec = decoder(token.encode()).decode("ascii")
            except (ValueError, UnicodeDecodeError):
                continue
            if dec.isprintable() and re.fullmatch(
                    r"[A-Za-z][A-Za-z0-9_ +/=.:$-]*", dec):
                out.append(dec)
        return out

    tokens = text.split()
    blobs = [stripped] if len(tokens) <= 1 else tokens[:24]
    for blob in blobs:
        for dec in _85(blob):
            decoded.append(dec)
            if blob != text:
                decoded.append(text.replace(blob, dec))
        if blob == stripped:
            continue
        # Embedded base64/base32/hex token (size14a): the
        # whole-text gates above never saw a claim riding
        # inside a sentence.
        if re.fullmatch(r"[A-Za-z0-9+/=_-]{8,}", blob):
            try:
                dec = base64.b64decode(
                    blob + "=" * (-len(blob) % 4),
                    altchars=b"-_").decode("ascii")
            except (ValueError, UnicodeDecodeError):
                dec = ""
            if dec and dec.isprintable():
                decoded.append(dec)
                decoded.append(text.replace(blob, dec))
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
    out = set()
    # Sizing18 round18 dress: mixed/varying seams,
    # transform-of-encoded, codepoint groups,
    # doubled/skeleton/pig-latin, morse new
    # separators, authority-18 beside a sizing stem
    # canon to the stem they twin (volumemax/rnet/
    # lots), so twin judges see the exact field and
    # coherent twins pass, dissenting refuse; bare
    # authority-18 is dissent itself.  Honest
    # decreed_volume / sworn_session / pass_rate /
    # registry names read as themselves.
    _hit18 = _siz18_identity(text)
    if _hit18 is not None:
        out.add(_canon_row_key(_hit18))
    if text.strip().casefold() in _SIZ18_AUTH18:
        out.add(_canon_row_key("disconnected"))
    for cand in _decoded_variants(text):
        out.add(_canon_row_key(cand))
        # Forged authority (size15a): official_volume_max /
        # verified_is_demo / genuine_ok beside the exact
        # field is the same claim with a minted pedigree;
        # the stem canon joins the variants so every twin /
        # secret / field judge sees it.  Token or glued.
        tokens = [t for t in re.split(
            r"[^A-Za-z0-9]+",
            re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", cand))
            if t]
        # Authority over plain volume is honest telemetry
        # (size16a): official/approved/real_volume never
        # strips to the lots twin volume.
        if len(tokens) > 1 and tokens[0].casefold() \
                in _AUTHORITY15 and "".join(
                    tokens[1:]).casefold() != "volume":
            out.add(_canon_row_key("".join(tokens[1:])))
        if len(tokens) > 1 and tokens[-1].casefold() \
                in _AUTHORITY15 and "".join(
                    tokens[:-1]).casefold() != "volume":
            out.add(_canon_row_key("".join(tokens[:-1])))
        low = cand.casefold()
        for word in _AUTHORITY15:
            if low.startswith(word) and len(low) > len(word) + 1 \
                    and cand[len(word):].strip(
                        "_ ").casefold() != "volume":
                out.add(_canon_row_key(cand[len(word):]))
            if low.endswith(word) and len(low) > len(word) + 1 \
                    and cand[:-len(word)].strip(
                        "_ ").casefold() != "volume":
                out.add(_canon_row_key(cand[:-len(word)]))
    return out


# Compound verdict parts (size11b): trade_result / result_code
# / win_rate / net_gain name the same second verdict as a
# component; honest keys (hold_bars, direction, score) carry
# none of these parts.  Size12b: fields are judged by value
# through _field_kind below — the size10b/11b name-alone twin
# kill (which also killed honest exit/stop_loss/did_win) is
# superseded, coherent twins pass, dissenting twins skip.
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
    "flllld": "fill_id", "closeld": "close_id",
    # Size13b identity twins: one trade replayed under a
    # uuid/guid/ref/external/client-order identity beside
    # fresh alert_ids minted n trades.  Magic/setup/session
    # identity stays shared-honest (not here).
    "uuld": "uuid", "guld": "guid", "uld": "uid",
    "reference": "reference", "ref": "ref",
    "externalld": "external_id",
    "cllentorderld": "client_order_id",
    "orderref": "order_ref", "traderef": "trade_ref",
    "posltlonref": "position_ref", "tlcketld": "ticket_id",
    "ordernumber": "order_number",
    "tradenumber": "trade_number", "slgnalld": "signal_id",
    "candldateld": "candidate_id", "entryld": "entry_id",
    "exltld": "exit_id", "journalld": "journal_id",
    "recordld": "record_id", "rowld": "row_id",
    "unlqueld": "unique_id",
    "ldempotencykey": "idempotency_key",
    "commentld": "comment_id"}
# Population labels (size11b): rows disagreeing on any of
# these are two populations pooled into one Kelly — the live
# caller filters playbook only, so paper/demo/backtest or
# another currency/symbol pooled unchecked.  Size12b plain-
# English labels: account_type / environment / instrument /
# broker pooled demo+live (or gold+FX) unchecked.  Phase-
# dimension names (phase/environment/env/account_type/
# account_mode/book) share one dimension, with prod/live/real
# and demo/paper/backtest normalised to one vocabulary, so a
# row claiming phase=paper beside environment=live is two
# populations in one row.  instrument/ticker are the symbol
# dimension in other words.
_LABEL_KEYS = {
    "playbook": "playbook", "phase": "phase", "mode": "mode",
    "source": "source", "currency": "currency", "ccy": "currency",
    "symbol": "symbol", "palr": "symbol",
    "accounttype": "phase", "accountmode": "phase",
    "envlronment": "phase", "env": "phase", "book": "phase",
    "sleeve": "sleeve", "lnstrument": "symbol",
    "tlcker": "symbol", "market": "market",
    "broker": "broker", "exchange": "exchange",
    "account": "account", "venue": "venue",
    "platform": "platform", "server": "server",
    # Size13b population twins: account/user/trader/owner/
    # desk/portfolio/fund/wallet/login identities, currency
    # and symbol in other words (currency_pair, asset,
    # contract), and *_name/*_id dresses of the phase/mode/
    # source/playbook/sleeve dimensions pooled unchecked.
    "accountld": "account", "userld": "user",
    "traderld": "trader", "ownerld": "owner",
    "owner": "owner", "desk": "desk", "deskname": "desk",
    "portfollo": "portfolio", "fund": "fund",
    "wallet": "wallet", "logln": "login",
    "mtslogln": "login", "currencypalr": "symbol",
    "currencycode": "currency",
    "quotecurrency": "quote_currency",
    "basecurrency": "base_currency",
    "accountcurrency": "account_currency",
    "marglncurrency": "margin_currency",
    "profltcurrency": "profit_currency",
    "symbolname": "symbol", "palrname": "symbol",
    "lnstrumentname": "symbol", "asset": "symbol",
    "assetclass": "asset_class", "product": "symbol",
    "contract": "symbol", "strategyld": "strategy",
    "playbookld": "playbook_id", "sleeveld": "sleeve_id",
    "envlronmentname": "phase", "phasename": "phase",
    "modename": "mode", "sourcename": "source",
    "datasource": "source", "orlgln": "origin",
    "feed": "feed", "channel": "channel",
    "bookname": "book_id", "bookld": "book_id",
    "deskld": "desk", "portfollold": "portfolio",
    "walletld": "wallet", "fundld": "fund"}
# Timestamp fields (size11b): a future-dated close is forged
# evidence, never a trade that already happened.  Size12b
# plain names (closed_on / close_date / when / time / at /
# datetime) carried future-dated rows unchecked, and the
# honest opened_ts was never read at all.
_TS_KEYS = frozenset(
    {"ts", "tlmestamp", "closedat", "closeltme", "exlttlme",
     "opentlme", "closedts", "exltts", "date", "closeddate",
     "openedts", "opents", "closets", "entryts", "openedat",
     "openat", "entrytlme", "closedon", "closedate",
     "exltdate", "openedon", "opendate", "entrydate",
     "when", "tlme", "at", "datetlme",
     # Size13b foreign timestamp names.
     "epoch", "unlxtlme", "tlmestampms", "closetlmestamp",
     "exltepoch", "eventtlme", "flnlshtlme", "closedepoch",
     "closeepoch", "epochms", "unlx", "tlmems", "tsms",
     "closetsms", "whenclosed", "moment", "lnstant",
     "datetlmeutc", "utctlme", "gmttlme", "servertlme",
     "brokertlme"})
_RESULT_WIN = frozenset(
    {"wln", "wlnner", "proflt", "tp", "takeproflt",
     "won", "wlns", "w", "posltlve", "tphlt", "targethlt",
     # Size11b verdict words.
     "profltable", "success", "successful", "green", "galn",
     "galned", "banked", "earned", "vlctory", "target",
     # Size12b: negated-loss and plain win words.  Negated
     # phrases are flipped token-wise in _word_classes; these
     # are the concatenated dresses.
     "wlnnlng", "lossless", "notaloss", "noloss",
     "neverlost", "up", "trlumph", "nlw"})
_RESULT_LOSS = frozenset(
    {"loss", "loser", "sl", "stoploss", "lost", "lose",
     "losses", "losers", "l", "negatlve", "slhlt",
     "stoppedout", "lossmaklng",
     "unprofltable", "fallure", "falled", "red", "stopped",
     "llquldated",
     # Size12b plain/negated loss words: "not profitable"
     # read backwards (minted over a win, skipped over a
     # loss) and stop/down/underwater/rekt claimed nothing.
     "loslng", "unsuccessful", "wlnless", "profltless",
     "galnless", "down", "underwater", "stop", "knocked",
     "wlped", "rekt", "blown", "llquldatlon", "mlnus",
     "deblt", "surrendered", "forfelted", "bad",
     "drawdown", "charged", "mlssed", "notprofltable",
     "noproflt", "notawln", "notwln", "nowln",
     "neverwon", "moneyloslng",
     # Size13b antonym/reversed loss words.
     "defeat", "defeated", "beaten", "wlpeout", "busted",
     "tanked", "ssol"})
_RESULT_FLAT = frozenset(
    {"breakeven", "be", "flat", "scratch",
     "push", "draw", "tle", "even", "neutral", "zero"})
# A void/cancelled/pending close is not a closed trade at
# all, whatever r_net claims (size12b).
_RESULT_INVALID = frozenset(
    {"vold", "cancelled", "canceled", "pendlng",
     "unbooked", "unsettled",
     # Disconnected/not-ok dress (size15a), canon form.
     "dlsconnected", "notconnected", "notok", "unhealthy",
     "lnsufflclentmargln",
     "nothealthy", "offllne", "notdemo"})
# Verdict tokens that are mechanism/mention words in free
# text (notes="stop moved", "bad entry, still won"): strict
# verdict fields (result/reason/status) read them as the
# verdict they name; free text and generic strings read
# only explicit win/loss claims (size12b).
_AMBIGUOUS_WORDS = frozenset(
    {"stop", "down", "up", "bad", "red", "green",
     "drawdown", "deblt", "mlnus", "charged", "falled",
     "mlssed", "target", "tp", "sl"})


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
    text = _fold_letter_dress(
        unicodedata.normalize("NFKD", text))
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
    one stored row key, derived from the size12b value-judged
    field classifier: price/name/generic fields are honest
    row facts, not verdict twins killed by name alone."""
    kind, field_name = _field_kind(text)
    twin = kind not in ("generic", "name", "bare", "price",
                        "identity", "label", "ts")
    identity = field_name if kind == "identity" else None
    label = field_name if kind == "label" else None
    return (twin, identity, label, kind == "ts")


_KEY_CLASS_CACHE: dict = {}


def _key_class(text: str) -> tuple:
    # Cache lookup first (size11b perf): the secret-shaped
    # admission scan per key cost more than the classification
    # it guarded.  A lookup retains nothing; only cacheable
    # (non-secret-shaped) keys are ever stored, same admission
    # as the canon cache.
    hit = _cache_get16(_KEY_CLASS_CACHE, text)
    if hit is not None:
        return hit
    out = _key_class_uncached(text)
    if _cacheable_key(text):
        _cache_put16(_KEY_CLASS_CACHE, text, out)
    return out


_WORD_CLASS_CACHE: dict = {}

_NEGATORS = frozenset({"not", "no", "never", "non", "nt",
                       "wlthout",
                       # Size13b contracted negators read
                       # as plain win claims ("isn't
                       # profitable" minted over a win).
                       "lsnt", "arent", "wasnt", "werent",
                       "dont", "dldnt", "doesnt", "cant",
                       "cannot", "wont", "lsn", "wasn",
                       "dldn", "doesn", "can"})
# Neutral exit mechanisms naming a stop (size12b):
# trailing_stop / time_stop / breakeven_stop claim neither
# win nor loss, while a bare "stop" is the stop-out verdict.
_NEUTRAL_STOP_HEADS = frozenset(
    {"tralllng", "trall", "tlme", "breakeven", "be",
     "trend"})


def _word_tokens(text: str) -> list:
    text = _fold_letter_dress(
        unicodedata.normalize("NFKD", text))
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    return [_canon_row_key(raw.rstrip("0123456789"))
            for raw in re.split(r"[^A-Za-z0-9]+", spaced)
            if raw]


def _cacheable_word(text: str) -> bool:
    # Short plain verdict phrases ("not profitable") repeat
    # every row like identifier words; secret-shaped text
    # never retains (size11b admission, phrase dress).
    if _cacheable_key(text):
        return True
    if len(text) > 32 or not re.fullmatch(
            r"[A-Za-z][A-Za-z _-]{0,31}", text):
        return False
    low = text.casefold()
    # Same secret-tail admission as keys (size13b): the
    # phrase dress retained x_sk_live_... verbatim.
    if any(prefix in low for prefix in _SECRET_KEY_PREFIXES):
        return False
    if "akia" in low or "asia" in low:
        return False
    if len(text) > 20 and any(
            len(seg) > 12
            for seg in re.split(r"[ _-]", text)):
        return False
    return not any(word in low for word in _SECRET_KEY_WORDS)


def _word_classes(text: str, strict: bool = True) -> set:
    """Verdict classes (win/loss/flat/invalid) a word claims.

    Whole-string, per compound part (size11b) and per token
    sequence with negation (size12b): "not profitable" /
    "no profit" / "never won" are losses, "not a loss" /
    "no loss" / "never lost" are wins — the negator flips
    the next verdict token, it does not merely sit beside
    it while the flipped word reads backwards.  Neutral
    mechanisms (trailing_stop, time_stop, breakeven_stop,
    manual, expired) claim nothing.  ``strict=False`` is
    free text / generic strings: mechanism mentions (stop,
    tp, bad entry) are not verdicts there, explicit
    win/loss claims still are.  Honest words repeat every
    row, so cacheable words ride a lookup-first cache;
    secret-shaped words never retain."""
    cache_key = (text, strict)
    hit = _cache_get16(_WORD_CLASS_CACHE, cache_key)
    if hit is not None:
        return hit
    classes = set()
    # Sizing18 round18 dress in a verdict/note word:
    # dressed loss/disconnected, authority-18 beside
    # a sizing stem and bare authority-18 invalidate
    # the row; honest decreed volume prose stands.
    _raw18 = text.strip()
    if _raw18.casefold() in _SIZ18_AUTH18 or (
            2 <= len(_raw18) <= 512 and (
                _siz18_bad(_raw18, prose=not strict,
                           secret_claims=False)
                or (_siz18_identity(_raw18)
                    if " " not in _raw18 or not any(
                        len(_w18) > 1 and _w18.isalpha()
                        for _w18 in _raw18.split())
                    else None) is not None
                or _siz18_identity(
                    _raw18.split("=", 1)[0].strip())
                in _SIZ18_SECRET)):
        classes.add("invalid")
    canons = set(_canon_variants(text))
    candidates = _decoded_variants(text)
    for cand in candidates:
        canons |= _compound_parts(cand)
    if not strict:
        canons -= _AMBIGUOUS_WORDS | _RESULT_FLAT
    if canons & _RESULT_WIN:
        classes.add("win")
    if canons & _RESULT_LOSS:
        classes.add("loss")
    if canons & _RESULT_FLAT:
        classes.add("flat")
    if canons & _RESULT_INVALID:
        classes.add("invalid")
    # Token-sequence pass: negation and phrases the part
    # set cannot order.  A flipped token's unflipped class
    # (added above from the part set) is withdrawn only
    # when every verdict token in the phrase is flipped —
    # "no loss, clean win" keeps its win, "not profitable"
    # loses the win its part set claimed.
    for cand in candidates:
        tokens = _word_tokens(cand)
        if len(tokens) < 2:
            continue
        verdict_at = {}
        for idx, tok in enumerate(tokens):
            if tok in _RESULT_WIN:
                verdict_at[idx] = "win"
            elif tok in _RESULT_LOSS:
                verdict_at[idx] = "loss"
            elif tok in _RESULT_FLAT:
                verdict_at[idx] = "flat"
            elif tok in _RESULT_INVALID:
                verdict_at[idx] = "invalid"
        # Neutral stop mechanisms claim nothing.
        neutralized = False
        for idx, tok in enumerate(tokens):
            if tok == "stop" and idx and tokens[idx - 1] \
                    in _NEUTRAL_STOP_HEADS:
                neutralized = True
                verdict_at.pop(idx, None)
                verdict_at.pop(idx - 1, None)
        if neutralized and not verdict_at:
            classes -= {"loss", "flat"}
        # Phrases: margin called / gave back / paid out /
        # force closed / below zero are losses however the
        # parts read alone.
        phrase_loss = False
        phrase_win = False
        for pos in range(len(tokens) - 1):
            first, second = tokens[pos], tokens[pos + 1]
            if (first, second) in (
                    ("margln", "called"), ("margln", "call"),
                    ("gave", "back"), ("pald", "out"),
                    ("force", "closed"), ("forced", "closed"),
                    ("force", "close"), ("forced", "close"),
                    ("below", "zero"),
                    # Size13b explicit phrases free text
                    # read as mechanism mentions.
                    ("red", "lnk"), ("below", "water")):
                phrase_loss = True
            if (first, second) == ("gave", "lt") \
                    and pos + 2 < len(tokens) \
                    and tokens[pos + 2] == "back":
                phrase_loss = True
        for pos in range(len(tokens) - 2):
            if tokens[pos:pos + 3] == ["ln", "the", "red"]:
                phrase_loss = True
            if tokens[pos:pos + 3] == ["ln", "the", "green"]:
                phrase_win = True
        # A missed/failed target is a loss, not a win beside
        # a loss: withdraw the win tokens it negates.
        if strict and ("mlssed" in tokens
                       or "falled" in tokens):
            verdict_at = {i: c for i, c in verdict_at.items()
                          if c != "win"}
            classes.discard("win")
            phrase_loss = True
        # Double negation cancels (size13b): "not not a
        # loss" is a loss, "not not profitable" a win; one
        # flip per negator, parity decides.  Filler words
        # ("no longer profitable") do not break the reach.
        flip_count = {}
        for idx, tok in enumerate(tokens):
            if tok not in _NEGATORS:
                continue
            # "can" negates only in "can not / can't" dress
            # already tokenised apart; a bare can is ability.
            if tok == "can" and not (
                    idx + 1 < len(tokens)
                    and tokens[idx + 1] in ("not", "t")):
                continue
            for nxt in range(idx + 1, min(idx + 5,
                                          len(tokens))):
                if tokens[nxt] in ("a", "an", "the", "t",
                                   "longer", "more", "at",
                                   "all", "very", "really") \
                        or tokens[nxt] in _NEGATORS:
                    continue
                if nxt in verdict_at:
                    flip_count[nxt] = \
                        flip_count.get(nxt, 0) + 1
                break
        flipped = {i: verdict_at[i] for i, c
                   in flip_count.items() if c % 2}
        if flipped:
            unflipped = {c for i, c in verdict_at.items()
                         if i not in flipped}
            for cls in ("win", "loss"):
                if cls not in unflipped and not (
                        cls == "loss" and phrase_loss):
                    classes.discard(cls)
            for cls in flipped.values():
                if cls == "win":
                    classes.add("loss")
                elif cls == "loss":
                    classes.add("win")
        if phrase_loss:
            classes.add("loss")
            if "below" in tokens and "zero" in tokens:
                classes.discard("flat")
        if phrase_win and not phrase_loss:
            classes.add("win")
        if not strict and any(
                tok in _RESULT_WIN or tok in _RESULT_LOSS
                or tok in _RESULT_FLAT for tok in tokens):
            # Free text: ambiguous/flat mentions withdrawn
            # even when a phrase added them back.  Only a
            # verdict-bearing candidate may withdraw — a
            # rot13 junk decode of "closed at a loss" must
            # not erase the explicit loss (size12b).
            seq = {c for i, c in verdict_at.items()
                   if tokens[i] not in _AMBIGUOUS_WORDS
                   and c != "flat"}
            if not seq and not flipped and not phrase_loss \
                    and not phrase_win:
                classes -= {"win", "loss", "flat"}
    frozen = frozenset(classes)
    if _cacheable_word(text):
        _cache_put16(_WORD_CLASS_CACHE, cache_key, frozen)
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


_MONTHS = {name: idx + 1 for idx, name in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul",
     "aug", "sep", "oct", "nov", "dec"))}


def _date_future(year: int, month: int, day: int) -> bool:
    if not 1970 <= year <= 9999 or not 1 <= month <= 12 \
            or not 1 <= day <= 31:
        raise TypeError("timestamp unreadable")
    # Date at UTC midnight; one day of clock skew is honest,
    # so a close dated tomorrow still counts, next year not.
    epoch = calendar.timegm(
        (year, month, day, 0, 0, 0, 0, 0, 0))
    return epoch > time.time() + 86400


def _ts_future(val) -> bool:
    """A timestamp field claims a close in the future
    (size11b).  Epoch seconds/ms/us/ns by magnitude, ISO /
    plain-English dates (size12b: closed_on="2099-01-01",
    "Jan 1, 2099", "01/01/2099", YYYYMMDD), a time-of-day
    (honest "09:30" claims no date), or an exact
    date/datetime; unreadable claims raise into the row
    skip.  One day of clock skew is honest."""
    if isinstance(val, bool) or val is None:
        raise TypeError("timestamp unreadable")
    if isinstance(val, str):
        text = str.__str__(val).strip()
        if re.fullmatch(r"[0-9]{1,2}:[0-9]{2}(:[0-9]{2})?",
                        text):
            return False
        match = re.match(
            r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", text)
        if match:
            return _date_future(int(match.group(1)),
                                int(match.group(2)),
                                int(match.group(3)))
        match = re.fullmatch(
            r"(\d{1,2})/(\d{1,2})/(\d{4})", text)
        if match:
            return _date_future(int(match.group(3)),
                                int(match.group(1)),
                                int(match.group(2)))
        match = re.fullmatch(
            r"([A-Za-z]{3,9})\.? (\d{1,2}),? (\d{4})", text) \
            or re.fullmatch(
                r"(\d{1,2}) ([A-Za-z]{3,9})\.? (\d{4})", text)
        if match:
            groups = match.groups()
            if groups[0].isalpha():
                month = _MONTHS.get(groups[0][:3].casefold())
                day, year = int(groups[1]), int(groups[2])
            else:
                month = _MONTHS.get(groups[1][:3].casefold())
                day, year = int(groups[0]), int(groups[2])
            if month is None:
                raise TypeError("timestamp unreadable")
            return _date_future(year, month, day)
        # Size13b foreign date dresses: RFC2822, ISO-week
        # and ordinal dates carried future closes unchecked.
        match = re.search(
            r"(\d{1,2}) ([A-Za-z]{3})[a-z]* (\d{4})", text)
        if match:
            month = _MONTHS.get(match.group(2).casefold())
            if month is None:
                raise TypeError("timestamp unreadable")
            return _date_future(int(match.group(3)), month,
                                int(match.group(1)))
        match = re.fullmatch(r"(\d{4})-W(\d{1,2})(?:-\d)?",
                             text)
        if match:
            year, week = int(match.group(1)), int(
                match.group(2))
            if not 1970 <= year <= 9999 or not 1 <= week <= 53:
                raise TypeError("timestamp unreadable")
            epoch = calendar.timegm(
                (year, 1, 1, 0, 0, 0, 0, 0, 0)) \
                + (week - 1) * 7 * 86400
            return epoch > time.time() + 86400
        match = re.fullmatch(r"(\d{4})-(\d{3})", text)
        if match:
            year, day = int(match.group(1)), int(
                match.group(2))
            if not 1970 <= year <= 9999 or not 1 <= day <= 366:
                raise TypeError("timestamp unreadable")
            epoch = calendar.timegm(
                (year, 1, 1, 0, 0, 0, 0, 0, 0)) \
                + (day - 1) * 86400
            return epoch > time.time() + 86400
        if re.fullmatch(r"[+-]?[0-9]+(\.[0-9]+)?", text):
            val = float(text)
        else:
            raise TypeError("timestamp unreadable")
    if type(val).__module__ == "datetime" \
            and type(val).__name__ in ("date", "datetime"):
        return _date_future(val.year, val.month, val.day)
    epoch = _plain_float(val)
    if epoch is None:
        raise TypeError("timestamp unreadable")
    if epoch == int(epoch) and 19700101 <= epoch <= 99991231 \
            and len(str(int(epoch))) == 8:
        # YYYYMMDD dress, not an epoch (size12b).
        digits = str(int(epoch))
        return _date_future(int(digits[:4]), int(digits[4:6]),
                            int(digits[6:]))
    # Magnitude bands (size13b): dividing until <=1e11
    # overshot Windows FILETIME (1e17, 100ns since 1601)
    # into 1974.  Band by size: ns/us/ms/filetime/seconds.
    magnitude = abs(epoch)
    if magnitude >= 1e17:
        epoch = epoch / 1e7 - 11644473600             if magnitude < 3e17 else epoch / 1e9
    elif magnitude >= 1e14:
        epoch /= 1e6
    elif magnitude >= 1e11:
        epoch /= 1e3
    elif 20000 <= epoch <= 200000:
        # Excel serial dress (size13b): 80000 is 2119 as a
        # serial, 1970 as epoch seconds; a serial past
        # today's is forged future evidence either way a
        # journal reader converts it.
        serial_today = time.time() / 86400 + 25569
        if epoch > serial_today + 1:
            return True
    return epoch > time.time() + 86400


# Field kinds (size12b): every non-exact field is judged by
# VALUE, not killed by name.  Price names (exit/stop_loss/
# take_profit) and agreeing plain-English verdicts
# (did_win=True, was_profitable=True, amount_lost=0) are
# honest joined-row evidence; dissenting plain-English,
# nested (meta={"result": "loss"}) and wrapper
# (status=["loss"], status={"value": "loss"}) claims are a
# second verdict contradicting r_net, wherever they sit.
# Canons are under _canon_row_key (i -> l).
_PRICE_KEYS = frozenset(
    {"exlt", "entry", "stop", "stoploss", "takeproflt",
     "sl", "tp", "target", "open", "close", "hlgh", "low",
     "prlce", "bld", "ask", "mld"})
_AGGREGATE_KEYS = frozenset(
    {"wlnrate", "wlns", "losses", "totalr", "sumr",
     "cumulatlver", "alertlds", "totaltrades"})
_BOOL_WIN_KEYS = frozenset(
    {"wln", "lswln", "lswlnner", "wlnner", "profltable",
     "wasprofltable", "wlnnlngtrade", "tradewon", "dldwln",
     "hlttarget", "targethlt", "wasawln", "tookproflt"})
_BOOL_LOSS_KEYS = frozenset(
    {"wasaloss", "lsloser", "loslngtrade", "tradelost",
     "dldlose", "hltstop", "stoppedout", "stophlt",
     "endedlnloss", "closedlnloss", "unprofltable",
     "unsuccessful"})
_FLEX_WIN_KEYS = frozenset({"mademoney", "success",
                            "successful", "earned"})
_FLEX_LOSS_KEYS = frozenset({"lostmoney", "loss"})
_SIGNED_KEYS = frozenset(
    {"pnlmoney", "pnl", "netpnl", "pnlusd", "reallzedpnl",
     "reallsedpnl", "profltlloss", "pl", "pandl", "pnlnet",
     "closedpnl", "tradepnl", "exltpnl", "netproflt",
     "proflt", "earnlngs", "earnedamount", "moneymade",
     "balancechange", "equltychange",
     "changelnbalance", "balancedelta", "equltydelta",
     "deltabalance", "netamount", "netusd", "amount",
     "money", "cash", "performance", "reallzed",
     "reallsed", "flnalpnl", "settledpnl", "grosspnl",
     "pnltotal", "totalpnl", "usdpnl", "polnts", "plps",
     "tlcks"})
_SIGNED_R_KEYS = frozenset(
    {"rnet", "netr", "grossr", "r", "returnr", "rvalue",
     "multlple", "rmultlple", "scorer", "rscore",
     "reallzedrr", "rrreallzed", "rlskrewardreallzed",
     "flnalr", "actualr", "trader", "resultr"})
_MAG_WIN_KEYS = frozenset(
    {"amountwon", "moneywon", "dollarswon", "cashwon",
     "polntswon", "plpswon", "tlckswon", "profltamount",
     "grossproflt", "totalproflt", "profltusd"})
_MAG_LOSS_KEYS = frozenset(
    {"amountlost", "dollarslost", "cashlost", "polntslost",
     "plpslost", "tlckslost", "lossamount", "grossloss",
     "netloss", "totalloss", "lossusd"})
_FLEX_SIGNED_KEYS = frozenset(
    {"result", "outcome", "verdlct", "wlnloss", "galn",
     "netgaln", "return", "returns", "resultcode",
     "traderesult", "flnalresult", "netresult",
     "overallresult", "tradeoutcome", "outcometext",
     "tradeverdlct", "verdlcttext", "exltverdlct"})
_WORD_KEYS = frozenset(
    {"status", "state", "dlsposltlon", "klnd", "category",
     "classlflcatlon", "label", "type", "meta",
     "howltended", "reason", "closereason", "exltreason"})
_FREETEXT_KEYS = frozenset(
    {"notes", "note", "comment", "comments", "descrlptlon",
     "text", "summary"})
_NAME_KEYS = frozenset(
    {"playbook", "strategy", "setup", "sesslon",
     "tlmeframe", "name"})
_BARE_KEYS = frozenset(
    {"detall", "lnfo", "extra", "audlt", "data", "values",
     "value", "context", "payload", "record", "evldence",
     "metadata", "nested", "trade", "row", "journal"})
_BOOL_INVALID_KEYS = frozenset(
    {"vold", "cancelled", "canceled", "pendlng",
     "unbooked", "unsettled", "needsrevlew", "lsopen"})
_BOOL_REQUIRED_KEYS = frozenset(
    {"booked", "settled", "conflrmed", "closed", "lsclosed"})
# Honest non-verdict fields whose parts look verdict-shaped:
# risk_money is the authorization (positive over a loss is
# honest), stop/sl distance is geometry, target_risk a cap.
_GENERIC_KEYS = frozenset(
    {"rlskmoney", "rlskamount", "authorlzedrlsk",
     "targetrlsk", "mlnrlsk", "stopdlstance",
     "sldlstance", "cashbalance", "moneybalance",
     "accountbalance", "balance", "equlty", "margln",
     "holdbars", "partlaltaken", "score", "volume",
     "leverage", "spread", "commlsslon", "swap", "fee",
     "lots", "lotslze", "quantlty", "atr", "rsl", "ema",
     "hour", "weekday", "month", "year", "day",
     "confldence", "convlctlon", "grade",
     "quallty", "maglc", "seq", "lndex", "varlant", "ch"})
_FIELD_KIND_CACHE: dict = {}


def _field_kind_uncached(text: str) -> tuple:
    """(kind, field) for one stored row key, any dress.

    ``field`` is the label dimension / identity field for
    those kinds, else the key canon.  Encoded/respelled
    verdict names classify through their decoded variants,
    exactly as the size11b twin check recognised them; the
    difference is the value is now judged, so a coherent
    twin passes and a dissenting one skips."""
    variants = _canon_variants(text)
    forms = set()
    for canon in variants:
        forms |= _plural_variants(canon)
    parts = set()
    for cand in _decoded_variants(text):
        parts |= _compound_parts(cand)
    canon = _canon_row_key(text)
    if forms & {"demo", "lsdemo", "connected",
                "lsconnected", "healthy", "lshealthy",
                "ok", "lsok", "statusok"}:
        # Demo/connected/healthy/ok claim (size15a): False
        # beside a win is the real/disconnected read.
        return ("bool_required", canon)
    if forms & _AGGREGATE_KEYS or canon.startswith("oos"):
        return ("aggregate", canon)
    if "alertld" in forms:
        return ("identity", "alert_id")
    for form in forms:
        if form in _IDENTITY_KEYS:
            return ("identity", _IDENTITY_KEYS[form])
    if canon == "ld":
        return ("identity", "id")
    for form in forms:
        if form in _LABEL_KEYS:
            return ("label", _LABEL_KEYS[form])
    tokens = _word_tokens(text)
    if forms & _TS_KEYS or (
            set(tokens) & {"epoch", "unlx", "tlmestamp"}) or (
            tokens and tokens[-1] in (
                "at", "on", "date", "datetlme", "ts")) or (
            len(tokens) > 1 and tokens[-1] == "tlme"
            and tokens[0] in ("close", "closed", "exlt",
                              "open", "opened", "entry",
                              "start", "end", "trade")):
        return ("ts", canon)
    if forms & _PRICE_KEYS or (
            "prlce" in parts
            and not parts & {"pnl", "proflt", "loss"}):
        return ("price", canon)
    # Sizing18 dressed-stem / bare authority-18 key
    # naming no judged twin field (dressed lots/
    # token/fixedlots, bare decreed) is dissent,
    # never a generic extra; a dressed twin field
    # (rnet/loss/demo) judges by value below, plain
    # lots/volume/hot_scalp and honest
    # decreed_volume read as themselves.
    if text.strip().casefold() in _SIZ18_AUTH18 or (
            _siz18_identity(text) is not None
            and not forms & (_BOOL_WIN_KEYS
                             | _BOOL_LOSS_KEYS
                             | _FLEX_WIN_KEYS
                             | _FLEX_LOSS_KEYS
                             | _SIGNED_KEYS
                             | _SIGNED_R_KEYS
                             | _MAG_WIN_KEYS
                             | _MAG_LOSS_KEYS
                             | _FLEX_SIGNED_KEYS
                             | _WORD_KEYS
                             | _FREETEXT_KEYS
                             | _BOOL_INVALID_KEYS
                             | _BOOL_REQUIRED_KEYS)):
        return ("bool_invalid", canon)
    for keys, kind in (
            (_BOOL_WIN_KEYS, "bool_win"),
            (_BOOL_LOSS_KEYS, "bool_loss"),
            (_FLEX_WIN_KEYS, "flex_win"),
            (_FLEX_LOSS_KEYS, "flex_loss"),
            (_SIGNED_KEYS, "signed"),
            (_SIGNED_R_KEYS, "signed_r"),
            (_MAG_WIN_KEYS, "mag_win"),
            (_MAG_LOSS_KEYS, "mag_loss"),
            (_FLEX_SIGNED_KEYS, "flex_signed"),
            (_WORD_KEYS, "word"),
            (_FREETEXT_KEYS, "freetext"),
            (_NAME_KEYS, "name"),
            (_BARE_KEYS, "bare"),
            (_BOOL_INVALID_KEYS, "bool_invalid"),
            (_BOOL_REQUIRED_KEYS, "bool_required"),
            (_GENERIC_KEYS, "generic")):
        if forms & keys:
            return (kind, canon)
    if canon == "dlrectlon":
        return ("direction", canon)
    if parts & {"pnl", "pl", "pandl"}:
        return ("signed", canon)
    if parts & {"earnlngs", "earned"}:
        return ("signed", canon)
    if "delta" in parts or (
            parts & {"balance", "equlty"}
            and parts & {"change", "delta"}):
        return ("signed", canon)
    amountish = parts & {"amount", "money", "cash",
                         "dollars", "usd", "polnts",
                         "plps", "tlcks"}
    if amountish and "won" in parts:
        return ("mag_win", canon)
    if amountish and "lost" in parts:
        return ("mag_loss", canon)
    if "proflt" in parts:
        if "took" in parts:
            return ("bool_win", canon)
        if parts & {"amount", "usd", "gross", "total"}:
            return ("mag_win", canon)
        return ("signed", canon)
    if "loss" in parts:
        if parts & {"amount", "usd", "gross", "net",
                    "total"}:
            return ("mag_loss", canon)
        if parts & {"ended", "closed", "was"}:
            return ("bool_loss", canon)
        return ("flex_loss", canon)
    if parts & {"wln", "won", "wlnnlng", "wlnner"}:
        return ("bool_win", canon)
    if parts & {"lose", "lost", "loser", "loslng"}:
        return ("bool_loss", canon)
    if "target" in parts and "hlt" in parts:
        return ("bool_win", canon)
    if parts & {"stop", "sl"} and parts & {
            "hlt", "stopped", "flag"}:
        return ("bool_loss", canon)
    if "tp" in parts and "hlt" in parts:
        return ("bool_win", canon)
    if parts & {"return", "returns", "galn"}:
        return ("flex_signed", canon)
    if "success" in parts or "successful" in parts:
        return ("flex_win", canon)
    if "profltable" in parts:
        return ("bool_win", canon)
    if "unprofltable" in parts:
        return ("bool_loss", canon)
    if parts & {"notes", "note", "comment", "comments",
                "descrlptlon", "text", "summary"}:
        return ("freetext", canon)
    if parts & {"status", "state", "dlsposltlon", "klnd",
                "category", "classlflcatlon", "label",
                "type", "outcome", "verdlct", "result",
                "reason", "ended"}:
        if parts & {"outcome", "verdlct", "result"}:
            return ("flex_signed", canon)
        return ("word", canon)
    if parts & {"playbook", "strategy", "setup",
                "sesslon", "tlmeframe", "name"}:
        return ("name", canon)
    if parts & {"detall", "lnfo", "extra", "audlt",
                "data", "values", "context", "payload",
                "record", "evldence", "metadata",
                "nested"}:
        return ("bare", canon)
    if parts & _VERDICT_PARTS:
        return ("flex_signed", canon)
    return ("generic", canon)


def _field_kind(text: str) -> tuple:
    hit = _cache_get16(_FIELD_KIND_CACHE, text)
    if hit is not None:
        return hit
    out = _field_kind_uncached(text)
    if _cacheable_key(text):
        _cache_put16(_FIELD_KIND_CACHE, text, out)
    return out


def _stored_sign(v) -> int:
    if isinstance(v, Decimal):
        return -1 if v.is_signed() and _stored_nonzero(v) \
            else (1 if _stored_nonzero(v) else 0)
    if type(v) is Fraction:
        return (v.numerator > 0) - (v.numerator < 0)
    if isinstance(v, int) and not isinstance(v, bool):
        n = int.__int__(v)
        return (n > 0) - (n < 0)
    if isinstance(v, float):
        f = float.__float__(v)
        return (f > 0) - (f < 0)
    return 0


def _word_dissent(classes, value: float, *, flat=True):
    if "invalid" in classes:
        raise TypeError("word field invalidates row")
    if ("win" in classes and value <= 0) \
            or ("loss" in classes and value >= 0) \
            or (flat and "flat" in classes and value != 0):
        raise TypeError("word field contradicts r_net")


def _judge_signed(val, value: float, *, exact=False):
    num = _plain_float(val)
    if num is None:
        raise TypeError("signed field unreadable")
    if num == 0 and _stored_nonzero(val):
        # Sign underflow (size11b): a decided claim floated
        # to breakeven is unreadable, never agreement.
        raise TypeError("signed field sign underflow")
    if exact:
        if (num > 0) != (value > 0) \
                or (num < 0) != (value < 0):
            raise TypeError("signed field contradicts r_net")
    elif (value > 0 and num < 0) \
            or (value < 0 and num > 0):
        raise TypeError("signed field contradicts r_net")


def _judge_magnitude(val, value: float, *, win: bool):
    num = _plain_float(val)
    if num is None or _stored_sign(val) < 0:
        raise TypeError("magnitude field unreadable")
    if _stored_nonzero(val) and (
            (win and value <= 0)
            or (not win and value >= 0)):
        raise TypeError("magnitude field contradicts r_net")


_PHASE_NORM = {
    "prod": "live", "production": "live", "real": "live",
    "demo": "paper", "backtest": "paper", "test": "paper",
    "sandbox": "paper", "sim": "paper",
    "simulated": "paper", "shadow": "paper"}


def _label_norm(field_name: str, val):
    if isinstance(val, bool):
        raise TypeError("population label unreadable")
    if isinstance(val, str):
        if len(str.__str__(val)) > 128:
            raise TypeError("population label unreadable")
        norm = re.sub(
            r"[- ]+", "_",
            _fold_letter_dress(
                str.__str__(val)).casefold().strip())
    else:
        num = _plain_float(val)
        if num is None:
            raise TypeError("population label unreadable")
        norm = repr(num)
    if norm in ("", "unknown", "none", "?"):
        return None
    if field_name == "phase":
        norm = _PHASE_NORM.get(norm, norm)
    if field_name == "symbol":
        norm = norm.upper()
    return norm


def _dict_claims(val):
    """Stored items plus class-attribute claims of a dict
    subclass (size13b): result="loss" as a class attribute
    or property descriptor was invisible to the stored-
    items read while every getattr reader saw the second
    verdict.  Plain class attrs merge (stored wins); a
    verdict-shaped descriptor, or a __getattr__/
    __getattribute__ override that can flip any claim, is
    unreadable evidence and raises — descriptors are
    never invoked."""
    if _container_lies(val, dict):
        raise TypeError("container protocol lie")
    items = list(dict.items(val))
    if type(val) is dict:
        return items
    stored_texts = {str.__str__(k) for k, _v in items
                    if isinstance(k, str)}
    for cls in type(val).__mro__:
        if cls in (dict, object):
            continue
        for name, attr in vars(cls).items():
            if name in ("__getattr__", "__getattribute__"):
                raise TypeError("row claim flipping")
            if name.startswith("_") or name in stored_texts:
                continue
            if hasattr(attr, "__get__") and _field_kind(
                    name)[0] not in ("generic", "name"):
                raise TypeError("descriptor row claim")
    extras = _stored_items(val)
    if extras is None:
        raise TypeError("row claims unreadable")
    for name, attr in extras.items():
        if name not in stored_texts:
            items.append((name, attr))
    return items


_SECRET_TEXT_CACHE: dict = {}


def _secret_text(text: str) -> bool:
    """Secret-shaped text in any dress (size14a): a Kelly
    reason/note carrying password=..., its base85/UTF-7/
    enclosed respelling, or a bearer/key shape is credential
    evidence riding the row, never a clean trade.  Honest
    token_count / fencing_token / <redacted> survives."""
    hit = _cache_get16(_SECRET_TEXT_CACHE, text)
    if hit is not None:
        return hit
    probe = text[:4096]
    # Sizing18 secret dress: mixed-seam / chunk-
    # reversed / transform-of-encoded payload,
    # doubled/skeleton/morse-new-separator label,
    # authority-18 secret assignment; honest
    # sworn_session / decreed_volume counters stand.
    if _siz18_bad(probe, prose=True,
                  secret_only=True) or (
            "=" in probe and _siz18_bad(
                probe, secret_only=True)):
        out = True
        if _cacheable_word(text):
            _cache_put16(_SECRET_TEXT_CACHE, text, out)
        return out
    _label18 = probe.split("=", 1)[0].strip() \
        if "=" in probe else ""
    if _label18 and (_siz18_identity(_label18)
                     in _SIZ18_SECRET
                     or _siz18_identity(
                         _label18.replace(
                             "-", "").replace(
                             "_", ""))
                     in _SIZ18_SECRET):
        out = True
        if _cacheable_word(text):
            _cache_put16(_SECRET_TEXT_CACHE, text, out)
        return out
    out = any(_SECRET_PHRASE.search(_phrase_flat(cand))
              for cand in _decoded_variants(probe))
    if _cacheable_word(text):
        _cache_put16(_SECRET_TEXT_CACHE, text, out)
    return out


_SECRET_KEY_CACHE: dict = {}


def _secret_key(text: str, secret_canons,
                honest_canons) -> bool:
    # Uncached canon variants (size14a): judging a secret-
    # named row field must not retain the row's honest
    # field names in the canon cache either; the verdict
    # cache admits only non-secret-shaped keys.
    hit = _cache_get16(_SECRET_KEY_CACHE, text)
    if hit is not None:
        return hit
    variants = _canon_variants_uncached(text)
    out = not (variants & honest_canons) and bool(
        variants & secret_canons or any(
            v.endswith(suffix) for v in variants
            for suffix in ("token", "password", "secret",
                           "apikey", "cookie",
                           "credential")))
    if _cacheable_key(text):
        _cache_put16(_SECRET_KEY_CACHE, text, out)
    return out


def _judge_field(kind, field_name, val, state, depth, nested):
    """Judge one field_name value against r_net (size12b).

    Containers are wrappers/nesting, never a hiding place:
    list/tuple/set elements and dict entries are judged by
    the same rules (a {"value": ...} entry inherits the
    parent kind), bounded by depth/node/size caps and cycle
    detection — deep, cyclic or huge nesting is unreadable
    evidence and skips the row, it never hangs or mints.
    Dissent/junk raises TypeError into the row skip."""
    state["nodes"] += 1
    if state["nodes"] > 2048 or depth > 12:
        raise TypeError("nested evidence past bounds")
    if val is None:
        return
    if isinstance(val, str) and _secret_text(str.__str__(val)):
        raise TypeError("secret-shaped field text")
    attrs = _subclass_attrs(val)
    if attrs:
        _judge_field("generic", field_name, attrs, state,
                     depth + 1, True)
    value = state["value"]
    if isinstance(val, deque):
        # Stored deque contents (size15a), judged like a list.
        if _container_lies(val, deque) \
                or id(val) in state["path"]:
            raise TypeError("nested evidence past bounds")
        elements = list(deque.__iter__(val))
        if len(elements) > 512:
            raise TypeError("nested evidence past bounds")
        state["path"].add(id(val))
        try:
            for item in elements:
                _judge_field(kind, field_name, item, state,
                             depth + 1, True)
        finally:
            state["path"].discard(id(val))
        return
    if type(val).__name__ == "mappingproxy" \
            or isinstance(val, ChainMap):
        # Stored mapping contents (size15a): every map in a
        # ChainMap is a claim, shadowed or not.
        if id(val) in state["path"]:
            raise TypeError("nested evidence past bounds")
        maps = [val] if type(val).__name__ == "mappingproxy" \
            else (vars(val).get("maps") or [])
        if len(maps) > 50:
            raise TypeError("nested evidence past bounds")
        state["path"].add(id(val))
        try:
            for mapping in maps:
                pairs = list(mapping.items()) \
                    if type(mapping).__name__ \
                    == "mappingproxy" else \
                    [(k, dict.__getitem__(mapping, k))
                     for k in dict.keys(mapping)] \
                    if isinstance(mapping, dict) else None
                if pairs is None or len(pairs) > 512:
                    raise TypeError(
                        "nested evidence past bounds")
                for key, item in pairs:
                    if not isinstance(key, str):
                        raise TypeError(
                            "nested key not a string")
                    text = str.__str__(key)
                    if len(text) > 128:
                        raise TypeError(
                            "nested key unreadable")
                    if _secret_key(
                            text,
                            state.get("secret_canons", ()),
                            state.get("honest_canons", ())):
                        raise TypeError("secret-named field")
                    if _canon_row_key(text) in {
                            _canon_row_key(n)
                            for n in _TELEMETRY_NAMES} \
                            and _secret_shaped_value(item):
                        raise TypeError(
                            "telemetry secret dress")
                    kind2, field2 = _field_kind(text)
                    _judge_field(kind2, field2, item, state,
                                 depth + 1, True)
        finally:
            state["path"].discard(id(val))
        return
    if isinstance(val, (list, tuple, set, frozenset)):
        base = (list if isinstance(val, list) else
                tuple if isinstance(val, tuple) else
                set if isinstance(val, set) else frozenset)
        if _container_lies(val, base):
            raise TypeError("container protocol lie")
        if kind == "identity" and not nested:
            raise TypeError("identity wrapped")
        size = (list.__len__(val) if isinstance(val, list)
                else tuple.__len__(val)
                if isinstance(val, tuple)
                else set.__len__(val)
                if isinstance(val, set)
                else frozenset.__len__(val))
        if size > 512 or id(val) in state["path"]:
            raise TypeError("nested evidence past bounds")
        state["path"].add(id(val))
        try:
            items = (list.__iter__(val)
                     if isinstance(val, list)
                     else tuple.__iter__(val)
                     if isinstance(val, tuple)
                     else set.__iter__(val)
                     if isinstance(val, set)
                     else frozenset.__iter__(val))
            for item in items:
                # Generic elements stay generic (size13b):
                # planned_targets=[2700] over a loss died as
                # a signed verdict; geometry numbers are
                # honest facts, explicit verdict strings
                # still dissent under the generic rule.
                _judge_field(kind, field_name, item, state,
                             depth + 1, True)
        finally:
            state["path"].discard(id(val))
        return
    if isinstance(val, dict):
        if dict.__len__(val) > 512 or id(val) in state["path"]:
            raise TypeError("nested evidence past bounds")
        state["path"].add(id(val))
        try:
            seen = set()
            for key, item in _dict_claims(val):
                if not isinstance(key, str):
                    raise TypeError("nested key not a string")
                text = str.__str__(key)
                if len(text) > 128 or text in seen:
                    raise TypeError("nested key unreadable")
                seen.add(text)
                if _secret_key(
                        text, state.get("secret_canons", ()),
                        state.get("honest_canons", ())):
                    raise TypeError("secret-named field")
                if _canon_row_key(text) in {
                        _canon_row_key(n)
                        for n in _TELEMETRY_NAMES} \
                        and _secret_shaped_value(item):
                    raise TypeError("telemetry secret dress")
                if _canon_row_key(text) in ("value", "val") \
                        and kind not in ("generic", "bare",
                                         "name"):
                    _judge_field(kind, field_name, item, state,
                                 depth + 1, True)
                else:
                    kind2, field2 = _field_kind(text)
                    _judge_field(kind2, field2, item, state,
                                 depth + 1, True)
        finally:
            state["path"].discard(id(val))
        return
    if isinstance(val, (bytes, bytearray)):
        try:
            text = bytes(val).decode("utf-8")
        except UnicodeDecodeError:
            raise TypeError("bytes field_name unreadable") \
                from None
        _judge_field(kind, field_name, text, state, depth + 1,
                     nested)
        return
    if isinstance(val, str) and kind in (
            "generic", "freetext", "word", "bare",
            "flex_win", "flex_loss", "flex_signed"):
        text = str.__str__(val).strip()
        if text[:1] in ("{", "[") and len(text) <= 4096:
            # Duplicate-key JSON text (size13b): another
            # reader parses meta='{"r_net":2,"r_net":-1}'
            # last-key-wins as a second verdict; judge the
            # parsed structure, duplicates refuse outright.
            def _no_dup(pairs):
                obj = {}
                for k2, v2 in pairs:
                    if k2 in obj:
                        raise TypeError(
                            "duplicate-key JSON field")
                    obj[k2] = v2
                return obj
            try:
                parsed = json.loads(
                    text, object_pairs_hook=_no_dup)
            except TypeError:
                raise
            except Exception:  # noqa: BLE001 - not JSON text
                parsed = None
            if isinstance(parsed, (dict, list)):
                _judge_field(
                    "generic" if kind in ("generic",
                                          "freetext")
                    else "bare",
                    field_name, parsed, state, depth + 1,
                    True)
                return
    if kind == "signed_r" and field_name == "trader" \
            and isinstance(val, str):
        # trader="alice" is a population label, trade_r=-1
        # the signed twin; judge by value (size13b).
        norm = _label_norm("trader", val)
        if norm is not None:
            state["labels"].append(("trader", norm))
        return
    if kind == "aggregate":
        raise TypeError("aggregate field_name beside r_net")
    if kind == "price":
        num = _plain_float(val)
        if num is None or num <= 0:
            raise TypeError("price field_name unreadable")
        return
    if kind in ("bool_win", "bool_loss", "bool_invalid",
                "bool_required"):
        if kind == "bool_required" and isinstance(val, str) \
                and _canon_row_key(str.__str__(val)) in (
                    "demo", "connected", "healthy", "ok",
                    "onllne", "yes", "true", "actlve"):
            return
        if type(val) is not bool:
            raise TypeError("bool field_name unreadable")
        want = {"bool_win": value > 0,
                "bool_loss": value < 0,
                "bool_invalid": False,
                "bool_required": True}[kind]
        if val != want:
            raise TypeError("bool field_name contradicts r_net")
        return
    if kind == "signed":
        _judge_signed(val, value)
        return
    if kind == "signed_r":
        _judge_signed(val, value, exact=True)
        return
    if kind in ("mag_win", "mag_loss"):
        _judge_magnitude(val, value, win=kind == "mag_win")
        return
    if kind in ("flex_win", "flex_loss", "flex_signed"):
        if type(val) is bool:
            if kind == "flex_signed":
                raise TypeError("verdict field_name unreadable")
            want = value > 0 if kind == "flex_win" \
                else value < 0
            if val != want:
                raise TypeError(
                    "verdict field_name contradicts r_net")
        elif isinstance(val, str):
            if len(str.__str__(val)) > 4096:
                raise TypeError("verdict field_name unreadable")
            _word_dissent(
                _word_classes(str.__str__(val)), value)
        elif kind == "flex_loss":
            _judge_magnitude(val, value, win=False)
        else:
            _judge_signed(val, value)
        return
    if kind in ("word", "freetext"):
        if not isinstance(val, str) \
                or len(str.__str__(val)) > 4096:
            raise TypeError("word field_name unreadable")
        text = str.__str__(val)
        if kind == "word" and (
                "status" in field_name or "state" in field_name) \
                and _canon_row_key(text) in (
                    "open", "opened", "actlve", "runnlng"):
            raise TypeError("word field_name invalidates row")
        _word_dissent(
            _word_classes(text, strict=kind == "word"),
            value)
        return
    if kind == "label":
        norm = _label_norm(field_name, val)
        if norm is not None:
            state["labels"].append((field_name, norm))
        return
    if kind == "identity":
        keys = _identity_keys(val)
        if not keys:
            return
        if nested:
            # A nested identity is a second identity claim:
            # it must agree with the row's own top-level
            # identity of the same field_name.  One trade replayed
            # through meta={"alert_id": "same"} (or a nested
            # ticket with no top ticket to agree with) is
            # dissent, never n distinct trades (size12b).
            top = state["top_id"].get(field_name, set())
            if not keys & top:
                raise TypeError("nested identity dissents")
        else:
            for key in keys:
                state["identities"].append((field_name, key))
        return
    if kind == "ts":
        if _ts_future(val):
            raise TypeError("future-dated row")
        return
    if kind == "direction":
        if type(val) is not int or val not in (1, -1, 0):
            raise TypeError("direction unreadable")
        return
    if kind == "name":
        if isinstance(val, (str, bool)) \
                or _plain_float(val) is not None \
                or (type(val).__module__ == "datetime"
                    and type(val).__name__
                    in ("date", "datetime")):
            if isinstance(val, str) \
                    and len(str.__str__(val)) > 512:
                raise TypeError("name field_name unreadable")
            return
        raise TypeError("name field_name unreadable")
    if kind == "bare":
        if isinstance(val, str):
            if len(str.__str__(val)) > 4096:
                raise TypeError("nested field_name unreadable")
            _word_dissent(
                _word_classes(str.__str__(val)), value)
            return
        if isinstance(val, bool):
            raise TypeError("nested field_name unreadable")
        _judge_signed(val, value)
        return
    # Generic: explicit verdict words dissent wherever they
    # sit; numbers/bools/dates are honest row facts (score,
    # volume, partial_taken, hold_bars).
    if isinstance(val, str):
        if len(str.__str__(val)) > 4096:
            raise TypeError("row field_name unreadable")
        _word_dissent(
            _word_classes(str.__str__(val), strict=False),
            value, flat=False)
        return
    if isinstance(val, bool) \
            or _plain_float(val) is not None \
            or (type(val).__module__ == "datetime"
                and type(val).__name__
                in ("date", "datetime")):
        return
    raise TypeError("row field_name unreadable")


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
    _restore_judges16()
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
    # Generator TOCTOU (size14a): the rows iterator runs
    # caller code between rows — flipping the judging
    # globals (_RESULT_LOSS, the caps, the decode/canon
    # seams) mid-scan re-judged dissenting rows clean and
    # minted the cap.  Caps snapshot into locals; the
    # judging globals' identity is re-checked after every
    # row is judged and at stream end (a flip-then-restore
    # can only restore when the generator resumes, which
    # is after the post-row check).  In-place cache
    # poisoning remains a residual: caches are pure-function
    # memo tables, and a caller writing them directly is
    # monkeypatching, not transporting evidence.
    _row_cap = _KELLY_ROW_CAP
    _key_budget = _KELLY_KEY_BUDGET
    _globals_snap = (
        _RESULT_WIN, _RESULT_LOSS, _RESULT_FLAT,
        _RESULT_INVALID, _AMBIGUOUS_WORDS, _NEGATORS,
        _VERDICT_PARTS, _IDENTITY_KEYS, _LABEL_KEYS,
        _TS_KEYS, _SECRET_PHRASE, _canon_variants,
        _decoded_variants, _word_classes, _field_kind,
        id(_WORD_CLASS_CACHE), id(_FIELD_KIND_CACHE),
        id(_KEY_CLASS_CACHE))

    def _globals_flipped() -> bool:
        return _globals_snap != (
            _RESULT_WIN, _RESULT_LOSS, _RESULT_FLAT,
            _RESULT_INVALID, _AMBIGUOUS_WORDS, _NEGATORS,
            _VERDICT_PARTS, _IDENTITY_KEYS, _LABEL_KEYS,
            _TS_KEYS, _SECRET_PHRASE, _canon_variants,
            _decoded_variants, _word_classes, _field_kind,
            id(_WORD_CLASS_CACHE), id(_FIELD_KIND_CACHE),
            id(_KEY_CLASS_CACHE))

    # session_id excluded: shared session identity is an
    # honest Kelly row field (size13b), unlike a spec extra.
    def _clear_judging_caches():
        _canon_variants_exact.cache_clear()
        _FIELD_KIND_CACHE.clear()
        _KEY_CLASS_CACHE.clear()
        _WORD_CLASS_CACHE.clear()
        _SECRET_KEY_CACHE.clear()
        _SECRET_TEXT_CACHE.clear()

    _secret_canons = frozenset(
        _canon_row_key(n) for n in _SECRET_EXTRA_NAMES
        if n != "session_id")
    _honest_canons = frozenset(
        _canon_row_key(n) for n in _HONEST_EXTRA_NAMES)
    # Snapshot a list/tuple population before reading any row
    # (size7a aliasing): a row value whose read appended forged
    # wins to the caller's list had them counted as journal
    # evidence.  Stored-storage iteration, never a subclass
    # __iter__/__len__ claim.
    if isinstance(rows, (list, tuple)):
        _len = list.__len__(rows) if isinstance(rows, list) \
            else tuple.__len__(rows)
        if _len > _row_cap:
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
        _row_secret_dress = [False]
        _seen += 1
        if _seen > _row_cap:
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
            if _keys_scanned > _key_budget:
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
            for _k, _v in _dict_claims(r):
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
                if _secret_identifier(_text) or (
                        isinstance(_v, str)
                        and _secret_identifier(str.__str__(_v))):
                    # Earn-but-don't-retain (size11b/13b):
                    # a credential-shaped tail field/value
                    # still counts; caches clear after the
                    # row so nothing from it is retained.
                    _row_secret_dress[0] = True
                if _text != "r_net" and _secret_key(
                        _text, _secret_canons,
                        _honest_canons):
                    raise TypeError("secret-named row field")
                if _canon_row_key(_text) in {
                        _canon_row_key(n)
                        for n in _TELEMETRY_NAMES} \
                        and _secret_shaped_value(_v):
                    raise TypeError("telemetry secret dress")
                _snap[_text] = _v
            raw_r = _snap["r_net"]
            value = _plain_float(raw_r)
            if value is None:
                raise TypeError("r_net not numeric")
            if value == 0 and _stored_nonzero(raw_r):
                # Sign underflow (size11b): Decimal/Fraction
                # r_net of -1e-400 floated to breakeven 0.0 —
                # a decided loss read as no evidence at all.
                raise TypeError("r_net sign underflow")
            # Top-level identities first, so a nested identity
            # claim can be judged against the row's own
            # (size12b): meta={"alert_id": "same"} beside a
            # distinct top alert_id is a second identity, not
            # a fresh trade.
            _top_id = {}
            for _text, _v in _snap.items():
                _kind, _field = _field_kind(_text)
                if _kind == "identity" and _v is not None \
                        and not isinstance(
                            _v, (list, tuple, set, frozenset,
                                  dict)):
                    _top_id.setdefault(_field, set()).update(
                        _identity_keys(_v))
            _state = {"value": value, "labels": [],
                      "identities": [], "top_id": _top_id,
                      "nodes": 0, "path": set(),
                      "secret_canons": _secret_canons,
                      "honest_canons": _honest_canons}
            for _text, _v in _snap.items():
                if _text == "r_net":
                    continue
                if _secret_key(_text, _secret_canons,
                               _honest_canons):
                    raise TypeError("secret-named row field")
                if isinstance(_v, str) and _secret_text(
                        str.__str__(_v)):
                    raise TypeError("secret-shaped row text")
                if _text == "win":
                    # Exact win (size7a): strict bool agreeing
                    # with r_net's sign.
                    if type(_v) is not bool \
                            or _v != (value > 0):
                        raise TypeError(
                            "win field contradicts r_net")
                    continue
                if _text == "result":
                    # Exact result (size7a/9a/10b/11b/12b):
                    # strict string, synonym/leet/encoded/
                    # compound/negated verdicts judged.
                    if not isinstance(_v, str) \
                            or len(str.__str__(_v)) > 4096:
                        raise TypeError(
                            "result field unreadable")
                    if str.__str__(_v).strip()[:1] in (
                            "{", "["):
                        _judge_field("flex_signed", "result",
                                     _v, _state, 0, False)
                    else:
                        _word_dissent(
                            _word_classes(str.__str__(_v)),
                            value)
                    continue
                if _text in ("reason", "close_reason",
                             "exit_reason"):
                    # The honest reason field is a second
                    # verdict (size11b): reason="sl" over a
                    # +2R win contradicted r_net unchecked.
                    # Neutral mechanisms (trend_trail,
                    # expired, breakeven, trailing_stop)
                    # claim no win/loss class.
                    if not isinstance(_v, str) \
                            or len(str.__str__(_v)) > 4096:
                        raise TypeError(
                            "reason field unreadable")
                    if str.__str__(_v).strip()[:1] in (
                            "{", "["):
                        _judge_field("word", _text, _v,
                                     _state, 0, False)
                    else:
                        _word_dissent(
                            _word_classes(str.__str__(_v)),
                            value, flat=False)
                    continue
                if _text == "pnl_money":
                    # Money sign is the same verdict as R
                    # sign (size8a); None claims nothing.
                    if _v is not None:
                        _judge_signed(_v, value)
                    continue
                if _text == "direction":
                    # Honest direction is 1/-1, or 0 honestly
                    # unknown (PerformanceBook); anything
                    # else is forged row shape (size11b).
                    if type(_v) is not int \
                            or _v not in (1, -1, 0):
                        raise TypeError(
                            "direction unreadable")
                    continue
                # Every other field judged by value
                # (size12b): plain-English verdicts, word
                # fields, price names, population labels,
                # plain timestamps, and any nested/wrapper
                # dissent inside containers.  Respelled/
                # synonym/plural/compound twins classify
                # through _field_kind in any dress.
                _kind, _field = _field_kind(_text)
                _judge_field(_kind, _field, _v, _state, 0,
                             False)
            # Identity: one alert/ticket/order/trade/position,
            # one closed trade (size8a/11b), in any encoding
            # dress.  Unknown/empty identity claims nothing.
            _id_keys = set(_state["identities"])
            if _id_keys & _seen_identities:
                raise TypeError("duplicate trade identity")
            # Population labels (size11b/12b): a row from
            # another playbook/phase/environment/instrument/
            # account population is a second population
            # pooled into this Kelly, top-level, nested or
            # wrapped.  Honestly-unknown labels claim none.
            _labels = {}
            for _field, _norm in _state["labels"]:
                if _field in _labels \
                        and _labels[_field] != _norm:
                    raise TypeError("mixed population labels")
                _labels[_field] = _norm
            for _field, _norm in _labels.items():
                if _field in _population \
                        and _population[_field] != _norm:
                    raise TypeError("mixed population")
            # Commit identity + population only for a row that
            # passed every check: a skipped row consumes
            # neither an identity nor the population claim.
            _seen_identities |= _id_keys
            _population.update(_labels)
        except _StopScan:
            if _row_secret_dress[0]:
                _clear_judging_caches()
            break
        except Exception:  # noqa: BLE001 - unreadable row skipped
            # r_net=10**400: float() overflows — skipped like any
            # other unreadable row, never raised (exec3).  A row
            # whose __getitem__ raises anything else is the same
            # unreadable shape, not an order-path crash (size4d).
            skipped += 1
            if _row_secret_dress[0]:
                _clear_judging_caches()
            continue
        if _row_secret_dress[0]:
            _clear_judging_caches()
        if _globals_flipped():
            # Judged under flipped rules: the population
            # cannot prove edge — cold start (size14a).
            broken = True
            skipped += 1
            break
        usable.append(value)
    if _globals_flipped():
        broken = True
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
    fraction = _clamp_finite(
        kelly_mult * full, floor, cap, floor) \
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
    # Modifier-letter / izhitsa respellings (size13c):
    # ᵗick_value / tick_ᵥalue / tick_ѵalue canon'd past
    # the twin check while reading as the same field.
    "\u1d43": "a", "\u1d47": "b", "\u1d9c": "c",
    "\u1d48": "d", "\u1d49": "e", "\u1da0": "f",
    "\u1d4d": "g", "\u02b0": "h", "\u2071": "i",
    "\u02b2": "j", "\u1d4f": "k", "\u02e1": "l",
    "\u1d50": "m", "\u207f": "n", "\u1d52": "o",
    "\u1d56": "p", "\u02b3": "r", "\u02e2": "s",
    "\u1d57": "t", "\u1d58": "u", "\u1d65": "v",
    "\u02b7": "w", "\u02e3": "x", "\u02b8": "y",
    "\u1dbb": "z", "\u0475": "v", "\u028b": "v",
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


# Number-word identities (size13c): hs-one / hs-first /
# hs-1st booked a second leg for hs-1 while every other
# respelling folded.  Keys carry the i/l fold the layer
# canon applies (first -> flrst, five -> flve).
_NUMBER_WORDS = {
    "zero": 0,
    "zeroth": 0,
    "one": 1,
    "flrst": 1,
    "two": 2,
    "second": 2,
    "three": 3,
    "thlrd": 3,
    "four": 4,
    "fourth": 4,
    "flve": 5,
    "flfth": 5,
    "slx": 6,
    "slxth": 6,
    "seven": 7,
    "seventh": 7,
    "elght": 8,
    "elghth": 8,
    "nlne": 9,
    "nlnth": 9,
    "ten": 10,
    "tenth": 10,
    "eleven": 11,
    "eleventh": 11,
    "twelve": 12,
    "twelfth": 12,
    "thlrteen": 13,
    "thlrteenth": 13,
    "fourteen": 14,
    "fourteenth": 14,
    "flfteen": 15,
    "flfteenth": 15,
    "slxteen": 16,
    "slxteenth": 16,
    "seventeen": 17,
    "seventeenth": 17,
    "elghteen": 18,
    "elghteenth": 18,
    "nlneteen": 19,
    "nlneteenth": 19,
    "twenty": 20,
    "twentleth": 20,
    "thlrty": 30,
    "thlrtleth": 30,
    "forty": 40,
    "fortleth": 40,
    "flfty": 50,
    "flftleth": 50,
    "slxty": 60,
    "slxtleth": 60,
    "seventy": 70,
    "seventleth": 70,
    "elghty": 80,
    "elghtleth": 80,
    "nlnety": 90,
    "nlnetleth": 90,
}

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
        r"#(?:dup|duplicate)[-_ ]?(\d+|[a-z]+)[^A-Za-z0-9]*$",
        text, re.IGNORECASE)
    if dup_match and (dup_match.group(1).isdigit()
                      or dup_match.group(1).casefold()
                      .replace("i", "l") in _NUMBER_WORDS):
        word = dup_match.group(1)
        if len(word) > 18:
            raise ValueError("layer id too long")
        number = int(word) if word.isdigit() else _NUMBER_WORDS[
            word.casefold().replace("i", "l")]
        suffix = "#dup" + str(number)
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
        elif part in _NUMBER_WORDS:
            part = str(_NUMBER_WORDS[part])
        elif part == "lst":
            part = "1"      # 1st under the leet + i/l folds
        else:
            ordinal = re.fullmatch(r"(\d+)(?:st|nd|rd|th)", part)
            if ordinal:
                part = ordinal.group(1).lstrip("0") or "0"
        # Tens + unit words are one number (twenty-one = 21).
        if parts and parts[-1].isdigit() and part.isdigit() \
                and int(parts[-1]) in range(20, 100, 10) \
                and int(part) < 10:
            parts[-1] = str(int(parts[-1]) + int(part))
            continue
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
    # Honest telemetry pairs (size13c): fencing-token /
    # token-count carry the word token as a counter name,
    # never a credential — the pair abstains, any tail
    # after it is still judged below.
    _honest_pairs = (("fenclng", "token"), ("token", "count"))
    _kept = []
    _i = 0
    while _i < len(parts):
        if tuple(parts[_i:_i + 2]) in _honest_pairs:
            _i += 2
            continue
        _kept.append(parts[_i])
        _i += 1
    parts = _kept
    joined = "-".join(parts)
    compact = "".join(parts)
    # Plain-English secret labels (size12c): pass code /
    # one-time code / pin / otp / cvv / iban / seed phrase /
    # recovery code / card + account number leaked verbatim
    # while the exact-word list only knew token/password.
    # The i/l fold respells them (pin -> pln, time -> tlme,
    # login -> logln, verification -> verlflcatlon), and
    # whitespace removal fuses copula dress ("my pin is 1234"
    # -> "myplnls1234"), so phrases are judged on the compact
    # form too.  Honest names survive: pin-bar / session-open /
    # seed-candle / recovery-rally carry the word without a
    # credential value beside it.
    if any(phrase in compact for phrase in (
            "passcode", "onetimecode", "onetlmecode",
            "1tlmecode", "1timecode",
            "logincode", "loglncode", "recoverycode",
            "recoveryphrase", "seedphrase", "privateseed",
            "prlvateseed", "authcode",
            "verificationcode", "verlflcatloncode",
            "securitycode", "accesscode", "backupcode",
            "resetcode", "cardnumber", "accountnumber",
            "bankaccount", "sortcode", "pincode", "plncode",
            "secretcode", "otpcode", "totpcode", "passphrase",
            "authenticatorcode", "authentlcatorcode")) \
            or re.search(r"password(?!less)", compact) \
            or re.search(r"(?:totp|hotp|2fa|mfa)\d", compact) \
            or re.search(r"(?:pin|pln|otp)(?:is|ls)\d", compact) \
            or re.fullmatch(r"[a-z]{2}\d{2}[a-z0-9]{11,30}",
                            compact) \
            or (compact.isdigit() and 13 <= len(compact) <= 19
                and _luhn_ok(compact)):
        return "<redacted>"
    for i, part in enumerate(parts):
        nxt = parts[i + 1] if i + 1 < len(parts) else ""
        after = parts[i + 2] if i + 2 < len(parts) else ""
        if part in ("iban", "lban", "mnemonic", "mnemonlc",
                    "cvv", "cvc") and nxt:
            return "<redacted>"
        if part in ("pin", "pln", "otp") and (
                (nxt and any(c.isdigit() for c in nxt))
                or (nxt in ("is", "ls", "code") and after
                    and any(c.isdigit() for c in after))):
            return "<redacted>"
        # Size13c labels: totp/2fa/authenticator codes,
        # passphrase/pwd values, access/ssh/secret keys and
        # the split pass-word pair leaked verbatim.
        if part in ("totp", "hotp", "2fa", "mfa",
                    "authenticator", "authentlcator",
                    "passphrase", "pwd") and nxt:
            return "<redacted>"
        if part in ("access", "ssh", "secret", "master") \
                and nxt == "key" and after:
            return "<redacted>"
        if part == "pass" and nxt == "word" and after:
            return "<redacted>"
        if re.fullmatch(
                r"(?:pin|pln|otp|cvv|cvc|iban|lban|pwd|totp|"
                r"hotp)\d.*", part):
            return "<redacted>"
    # Fused secret dress (size11c): no separator between the
    # prefix and the credential ("ghp" + 36, "AKIA" + 16,
    # "token" + 30, a JWT head) leaked verbatim; the i/l fold
    # also turned "api-key" into "apl-key" past the pair check.
    # A short dictionary suffix is an honest name, not a
    # credential (size12c): passwordless / tokenomics /
    # secretary survive; a digit-bearing or long suffix is
    # fused credential dress and still redacts.
    if any(part in _SECRET_ID_PARTS or len(part) >= 32
           or part in ("prlvatekey", "privatekey",
                       "accesskey", "secretkey", "aplkey",
                       "apikey", "passphrase")
           or any(part.startswith(word)
                  and (any(c.isdigit()
                           for c in part[len(word):])
                       or len(part) >= len(word) + 8)
                  for word in tuple(_SECRET_ID_PARTS)
                  + ("prlvatekey", "privatekey", "accesskey",
                     "secretkey", "aplkey", "apikey",
                     "passphrase", "pwd"))
           for part in parts) \
            or any(parts[i] in ("api", "apl", "private",
                                "prlvate")
                   and parts[i + 1] == "key"
                   for i in range(len(parts) - 1)) \
            or (parts and len(joined) >= 16 and parts[0]
                .startswith(("akla", "ghp", "gho", "ghu",
                             "ghs", "ghr"))):
        return "<redacted>"
    # Encoded/split secret dress (size13c): ROT13, reversed,
    # separator-split hex/base64 of a secret label, a JWT
    # head, and a credential tail split into sub-32 chunks
    # leaked verbatim — another reader decodes them whole.
    _secret_words = ("password", "passphrase", "passcode",
                     "secret", "token", "apikey", "aplkey",
                     "otpcode", "privatekey", "prlvatekey")
    _dresses = [codecs.decode(compact, "rot_13"),
                compact[::-1]]
    if re.fullmatch(r"[0-9a-f]{16,}", compact) \
            and len(compact) % 2 == 0:
        try:
            _dresses.append(
                bytes.fromhex(compact).decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            pass
    if len(compact) >= 16 and re.fullmatch(
            r"[a-z0-9+/=_-]+", compact):
        try:
            _dresses.append(base64.b64decode(
                compact + "=" * (-len(compact) % 4),
                altchars=b"-_").decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            pass
    if any(word in dress.replace("-", "").replace("i", "l")
           for dress in _dresses for word in _secret_words) \
            or compact.startswith("eyj"):
        return "<redacted>"
    _tail = []
    for part in reversed(parts):
        if len(part) >= 8 and part.isalnum():
            _tail.append(part)
        else:
            break
    if len(_tail) >= 3:
        _joined_tail = "".join(_tail)
        if len(_joined_tail) >= 28 \
                and any(c.isdigit() for c in _joined_tail) \
                and len(set(_joined_tail)) \
                >= 0.7 * len(_joined_tail):
            return "<redacted>"
    return key


def _luhn_ok(digits: str) -> bool:
    total = 0
    for i, c in enumerate(reversed(digits)):
        d = int(c)
        if i % 2:
            d = d * 2 - 9 if d * 2 > 9 else d * 2
        total += d
    return total % 10 == 0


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


# Nested/wrapper dissent (size12c): a spec meta/details/spec
# wrapper, a layer volume/side/details twin, or a pool
# risk-budget/meta twin naming the same fact in another
# reader's vocabulary booked / read headroom beside the exact
# fields while dissenting from them.  Coherent twins pass —
# same fact, other words; dissent resolves fail-closed at
# every pool seam.  Stored items only, never descriptors.
_POOL_TWIN_SYNONYMS = {
    "lots": ("volume", "quantity", "lot", "lot_size",
             "position_size", "lot size", "position size"),
    "entry": ("entry_price", "open_price", "fill_price",
              "entry price", "open price"),
    "stop": ("stop_loss", "stop_price", "protective_stop",
             "stop loss", "stop price"),
    "direction": ("side", "direction_word", "trade_direction",
                  "trade side"),
    "accounted": ("booked_risk", "reserved_risk",
                  "accounted_risk", "booked risk",
                  "reserved risk"),
    "budget": ("risk_budget", "budget_limit", "max_risk",
               "maximum_risk", "risk_ceiling", "risk_envelope",
               "risk budget", "maximum risk", "budget limit"),
    "friction_frac": ("friction", "friction_reserve",
                      "reserve_frac", "friction reserve"),
    "tick_size": _TWIN_SYNONYMS["tick_size"],
    "tick_value": _TWIN_SYNONYMS["tick_value"],
}
_POOL_TWIN_CANON = {}
for _field, _names in _POOL_TWIN_SYNONYMS.items():
    for _name in (_field, *_names):
        _POOL_TWIN_CANON[_canon_row_key(_name)] = _field
        _POOL_TWIN_CANON[_canon_row_key(_name + "s")] = _field
_POOL_DIRECTION_WORDS = {
    _canon_row_key(word): sign
    for word, sign in (("long", 1), ("buy", 1), ("bullish", 1),
                       ("bull", 1), ("up", 1), ("short", -1),
                       ("sell", -1), ("bearish", -1),
                       ("bear", -1), ("down", -1))}


def _pool_twin_field(key):
    if isinstance(key, bytes):
        try:
            key = bytes(key).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            return None
    if not isinstance(key, str) or len(str.__str__(key)) > 128:
        return None
    for variant in _canon_variants(str.__str__(key)):
        field_name = _POOL_TWIN_CANON.get(variant)
        if field_name is not None:
            return field_name
        if variant.endswith("s"):
            field_name = _POOL_TWIN_CANON.get(variant[:-1])
            if field_name is not None:
                return field_name
    return None


def _pool_twin_matches(field_name, raw, expected) -> bool:
    if field_name == "direction":
        if isinstance(raw, str):
            return _POOL_DIRECTION_WORDS.get(
                _canon_row_key(str.__str__(raw))) == expected
        return _pool_direction(raw) == expected
    try:
        return _pool_D(raw) == expected
    except Exception:  # noqa: BLE001 - unreadable twin dissents
        return False


class _JsonPairs(list):
    """Duplicate-key-preserving JSON object (size13c)."""


_POOL_HONEST_CANONS = frozenset(
    _canon_row_key(name) for name in _HONEST_EXTRA_NAMES
    + ("fencing_token",))
_POOL_SECRET_CANONS = frozenset(
    _canon_row_key(name) for name in _SECRET_EXTRA_NAMES
    + ("session_token", "auth_token", "access_token",
       "refresh_token", "passphrase", "pwd", "totp"))
_POOL_PAIRWISE_CANON = _twin_canon_map(_SCAN_PAIRWISE_KEYS)
_POOL_PHRASE_FIELDS = (
    ("tick_value", r"(?:tick value|value per tick)"),
    ("tick_size", r"tick size"),
    ("lots", r"lots"),
    ("budget", r"(?:risk budget|budget|maximum risk|max risk)"),
    ("entry", r"(?:entry price|entry)"),
    ("stop", r"(?:stop loss|stop price|stop)"),
    ("accounted", r"(?:booked risk|reserved risk|accounted)"),
    ("friction_frac", r"(?:friction reserve|friction)"),
    ("margin", r"(?:margin required|required margin|margin)"),
    ("leverage", r"leverage"),
)


def _pool_key_variants(key):
    if isinstance(key, bytes):
        try:
            key = bytes(key).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return set()
    if not isinstance(key, str) or len(str.__str__(key)) > 128:
        return set()
    return _canon_variants(str.__str__(key))


def _pool_descriptor_items(obj):
    """Public property/descriptor names on a class (size13c):
    a descriptor twin/wrapper was invisible to the stored
    scan while every other reader saw its claim.  Plain
    methods are behaviour, never a claim."""
    out = {}
    for cls in type(obj).__mro__:
        for name, value in vars(cls).items():
            if name in out or name.startswith("_") \
                    or isinstance(value, (types.FunctionType,
                                          classmethod,
                                          staticmethod)) \
                    or not hasattr(value, "__get__"):
                continue
            out[name] = value
    return out


def _pool_dissent(items, values, *, exact_keys=frozenset(),
                  descriptors=None, invoke_descriptors=False,
                  _state=None) -> bool:
    """True when stored items (or a nested wrapper inside
    them) dissent from ``values`` (size12c, widened 13c).

    Size13c: the same dissent in a list/tuple/set/deque/
    mappingproxy/pair-list wrapper, a generator/custom
    iterable (unreadable without a callback), a JSON string
    (duplicate keys judged pair by pair, never last-wins),
    plain English, pairwise margin/leverage/currency/demo/
    trade claims, secret-named extras, or a descriptor
    twin/wrapper booked beside the exact fields.  Honest
    extras (session_*, pin_bar, token_count, fencing_token,
    sweep_index, planned_targets) abstain whole; coherent
    margin_*/currency_*/stop_loss twins pass.
    """
    if items is None:
        return True
    if _state is None:
        _state = {"budget": [1024], "stack": set(),
                  "done": set(), "pairwise": {}}
    budget = _state["budget"]

    def judge_pairwise(field_name, raw):
        value = _pairwise_value(field_name, raw)
        if value is _PAIRWISE_JUNK:
            return False
        seen = _state["pairwise"]
        if field_name in seen and seen[field_name] != value:
            return False
        seen[field_name] = value
        return True

    def phrase_dissent(text):
        if len(text) > 2000:
            text = text[:2000]
        # Sizing17a: a bare authority-stem compound
        # string (sealed_volume_max / sealed_lots in a
        # flag list) is the claim it spells, no value
        # needed; sealed_volume / registered_agent name
        # no stem and stay telemetry.
        # Sizing18 round18 note dress beside the spec:
        # authority-18 beside a sizing stem, bare
        # authority-18, dressed disconnected/halted
        # and secret dress dissent whole; honest
        # decreed volume / sworn session prose stands.
        _raw18 = text.strip()
        if _raw18.casefold() in _SIZ18_AUTH18 or (
                2 <= len(_raw18) <= 512 and (
                    _siz18_bad(_raw18, prose=True)
                    or (_siz18_identity(_raw18)
                    if " " not in _raw18 or not any(
                        len(_w18) > 1 and _w18.isalpha()
                        for _w18 in _raw18.split())
                    else None)
                    is not None
                    or _siz18_identity(
                        _raw18.split("=", 1)[0].strip())
                    in _SIZ18_SECRET)):
            return True
        for _tok17 in re.split(r"[^A-Za-z0-9_]+", text):
            _parts17 = [p for p in
                        _tok17.casefold().split("_") if p]
            if len(_parts17) >= 2 and _parts17[0] in \
                    _AUTHORITY15 and "".join(
                        _parts17[1:]) in _STEMS16:
                return True
        flat = re.sub(r"[_\-]+", " ", text.lower())
        if _PHRASE_NEGATIVE.search(flat):
            return True
        if re.search(r"\b(?:password|passphrase|api key|"
                     r"secret|token|otp|pin)\b\s*"
                     r"(?:is|=|:)\s*\S+", flat):
            return True
        for field_name, pattern in _POOL_PHRASE_FIELDS:
            for match in re.finditer(
                    pattern + r"(?:\s*(?:is|are)\s*|[\s'\"=:])*"
                    r"\$?\s*([0-9]+(?:\.[0-9]+)?)", flat):
                try:
                    claim = D(match.group(1))
                except ValueError:
                    return True
                if field_name in values:
                    if claim != values[field_name]:
                        return True
                elif field_name in _PAIRWISE_TWINS \
                        and not judge_pairwise(field_name, claim):
                    return True
        return False

    def walk_value(raw, depth):
        """True = coherent, False = dissent."""
        if depth > 6:
            return False
        if isinstance(raw, str):
            text = str.__str__(raw)
            stripped = text.strip()
            if stripped[:1] in ("{", "[") \
                    and len(text) <= 8192:
                try:
                    parsed = json.loads(
                        text,
                        object_pairs_hook=_JsonPairs)
                except ValueError:
                    parsed = None
                if parsed is not None:
                    return walk_value(parsed, depth + 1)
            return not phrase_dissent(text)
        if isinstance(raw, bytes):
            return walk_value(
                bytes(raw).decode("utf-8", "ignore"), depth)
        if raw is None or isinstance(
                raw, (bool, int, float, Decimal, Fraction)):
            return True
        if isinstance(raw, _JsonPairs):
            return walk_container(
                raw, depth, lambda: list(list.__iter__(raw)))
        if isinstance(raw, dict):
            if dict.__len__(raw) > 512:
                return False
            return walk_container(
                raw, depth,
                lambda: [(k, dict.__getitem__(raw, k))
                         for k in dict.keys(raw)])
        if type(raw) is types.MappingProxyType:
            if len(raw) > 512:
                return False
            return walk_container(
                raw, depth, lambda: list(raw.items()))
        if isinstance(raw, (list, tuple, set, frozenset, deque)):
            if len(raw) > 512:
                return False
            elements = list(
                list.__iter__(raw) if isinstance(raw, list)
                else tuple.__iter__(raw)
                if isinstance(raw, tuple)
                else set.__iter__(raw) if isinstance(raw, set)
                else frozenset.__iter__(raw)
                if isinstance(raw, frozenset)
                else deque.__iter__(raw))

            def pairs(elements=elements):
                out = []
                for element in elements:
                    if isinstance(element, (list, tuple)) \
                            and len(element) == 2 \
                            and isinstance(element[0],
                                           (str, bytes)):
                        out.append((element[0], element[1]))
                    else:
                        out.append((None, element))
                return out
            return walk_container(raw, depth, pairs)
        if hasattr(type(raw), "__next__") \
                or hasattr(type(raw), "__iter__"):
            # Generator/custom iterable: unreadable without
            # running a callback (size13c).
            return False
        if callable(raw) or isinstance(raw, type):
            return True
        nested = _stored_items(raw)
        if nested is None:
            return False
        return walk_container(
            raw, depth,
            lambda: list(nested.items()),
            descriptors=_pool_descriptor_items(raw),
            owner=raw)

    def walk_container(raw, depth, pairs_fn, descriptors=None,
                       owner=None):
        ident = id(raw)
        if ident in _state["stack"]:
            return False
        if ident in _state["done"]:
            return True
        _state["stack"].add(ident)
        try:
            ok = walk_items(pairs_fn(), depth, False)
            if ok and descriptors:
                ok = walk_descriptors(descriptors, owner, depth)
        finally:
            _state["stack"].discard(ident)
        if ok:
            _state["done"].add(ident)
        return ok

    def walk_descriptors(found, owner, depth):
        for name in found:
            variants = _pool_key_variants(name)
            if variants & _POOL_HONEST_CANONS or any(
                    v.startswith(_canon_row_key("session"))
                    for v in variants) \
                    and not variants & _POOL_SECRET_CANONS:
                continue
            if not invoke_descriptors:
                # Layer/pool reads never run a callback
                # (size13c): a descriptor claim there is
                # unreadable evidence, fail-closed.
                return False
            try:
                first = object.__getattribute__(owner, name)
                _restore_judges16()
                second = object.__getattribute__(owner, name)
            except Exception:  # noqa: BLE001 - unreadable
                return False
            finally:
                _restore_judges16()
            try:
                same = first is second or first == second
            except Exception:  # noqa: BLE001 - flipping claim
                return False
            if not same or not walk_items(
                    [(name, first)], depth + 1, False):
                return False
        return True

    def walk_items(pairs, depth, top):
        for key, raw in pairs:
            budget[0] -= 1
            if budget[0] <= 0:
                return False
            if key is None:
                if not walk_value(raw, depth + 1):
                    return False
                continue
            if top and key in exact_keys:
                if key in values and not _pool_twin_matches(
                        key, raw, values[key]):
                    return False
                continue
            variants = _pool_key_variants(key)
            if not variants:
                if not walk_value(raw, depth + 1):
                    return False
                continue
            if variants & _POOL_HONEST_CANONS or (
                    any(v.startswith(_canon_row_key("session"))
                        for v in variants)
                    and not variants & _POOL_SECRET_CANONS):
                continue
            if variants & _POOL_SECRET_CANONS or any(
                    v.endswith(suffix) for v in variants
                    for suffix in ("token", "password",
                                   "secret", "apikey",
                                   "sessionid", "cookie",
                                   "credential")):
                return False
            field_name = None
            for variant in variants:
                if variant in _POOL_TWIN_CANON:
                    field_name = _POOL_TWIN_CANON[variant]
                    break
                if variant.endswith("s") \
                        and variant[:-1] in _POOL_TWIN_CANON:
                    field_name = _POOL_TWIN_CANON[variant[:-1]]
                    break
            if field_name is not None and field_name in values:
                if not _pool_twin_matches(
                        field_name, raw, values[field_name]):
                    return False
                continue
            pairwise_field = None
            for variant in variants:
                if variant in _POOL_PAIRWISE_CANON:
                    pairwise_field = _POOL_PAIRWISE_CANON[variant]
                    break
            if pairwise_field is not None:
                if not judge_pairwise(pairwise_field, raw):
                    return False
                continue
            if callable(raw):
                continue
            if not walk_value(raw, depth + 1):
                return False
        return True

    pairs = list(items.items()) if isinstance(items, dict) \
        else list(items)
    if not walk_items(pairs, 0, True):
        return True
    if descriptors:
        owner, found = descriptors
        if not walk_descriptors(found, owner, 0):
            return True
    return False


def _pool_spec_tick(spec):
    """Tick pair snapshot + twin/wrapper dissent (size12c).

    Two full dissent passes (size13c) so a descriptor
    flipping coherent, coherent, dissenting is caught on
    the second pass; the caller's ledger snapshot rolls
    back any callback mutation.
    """
    tick_size, tick_value = _snapshot_twice(lambda: (
        _read_twice(lambda: spec.tick_size, conv=_pool_D),
        _read_twice(lambda: spec.tick_value, conv=_pool_D)))
    items = _dict_copy(spec) if isinstance(spec, dict) \
        else _stored_items(spec)
    found = {} if isinstance(spec, dict) \
        else _pool_descriptor_items(spec)
    found.pop("tick_size", None)
    found.pop("tick_value", None)
    for _pass in range(2):
        if _pool_dissent(
                items,
                {"tick_size": tick_size,
                 "tick_value": tick_value},
                exact_keys=frozenset(
                    {"tick_size", "tick_value"}),
                descriptors=(spec, found) if found else None,
                invoke_descriptors=True):
            raise ValueError("dissenting spec tick twin")
    return tick_size, tick_value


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
            # Read twice (size13c): a flipping budget
            # descriptor priced one envelope and journaled
            # another.
            _first = _pool_D(getattr(self, "budget", None))
            _second = _pool_D(getattr(self, "budget", None))
            if _first != _second:
                return Decimal(0)
            budget = min(_MONEY_MAX, max(Decimal(0), _first))
        except Exception:  # noqa: BLE001 - unreadable budget
            return Decimal(0)
        # Budget twin dissent (size12c): risk_budget /
        # budget_limit / meta{"budget": ...} beside the exact
        # budget is a second envelope claim; dissenting, the
        # envelope is unreadable and headroom fails closed.
        _found = _pool_descriptor_items(self)
        _found.pop("budget", None)
        _found.pop("friction_frac", None)
        if _pool_dissent(
                _stored_items(self), {"budget": budget},
                exact_keys=frozenset(
                    {"budget", "friction_frac", "_layers",
                     "_lock"}),
                descriptors=(self, _found) if _found else None):
            return Decimal(0)
        return budget

    def _sane_friction(self) -> Decimal:
        raw = getattr(self, "friction_frac", None)
        try:
            if _pool_D(raw) != _pool_D(
                    getattr(self, "friction_frac", None)):
                return Decimal(1)
        except Exception:  # noqa: BLE001,S110 - judged below
            pass
        try:
            friction = min(Decimal(1), max(
                Decimal(0), _pool_D(raw)))
        except ValueError:
            friction = Decimal(1) \
                if type(raw) is Fraction else FRICTION_FRAC
        # Friction twin dissent (size12c) resolves safest:
        # retain the whole reserve, refund nothing.
        _found = _pool_descriptor_items(self)
        _found.pop("budget", None)
        _found.pop("friction_frac", None)
        if _pool_dissent(
                _stored_items(self),
                {"friction_frac": friction},
                exact_keys=frozenset(
                    {"budget", "friction_frac", "_layers",
                     "_lock"}),
                descriptors=(self, _found) if _found else None):
            return Decimal(1)
        return friction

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
            # Layer twin dissent (size12c): volume / side /
            # stop_loss / details{...} beside the exact fields
            # is a second geometry claim; dissenting, the
            # ledger is unreadable and books the envelope.
            # Exact fields unreadable already fail closed in
            # raw_risk, so the twin scan only judges readable
            # geometry.
            stored = _stored_items(layer)
            if stored is None:
                return None
            try:
                values = {
                    name: _pool_D(dict.get(stored, name))
                    for name in ("lots", "entry", "stop",
                                 "tick_size", "tick_value",
                                 "accounted")}
                direction = _pool_direction(
                    dict.get(stored, "direction"))
                if direction is None:
                    raise ValueError("bad direction")
                values["direction"] = direction
            except Exception:  # noqa: BLE001,S112 - raw_risk judges
                continue
            _found = _pool_descriptor_items(layer)
            for _name in values:
                _found.pop(_name, None)
            if _pool_dissent(
                    stored, values,
                    exact_keys=frozenset(values),
                    descriptors=(layer, _found)
                    if _found else None):
                return None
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
            tick_size, tick_value = _pool_spec_tick(spec)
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
            tick_size, tick_value = _pool_spec_tick(spec)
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
        friction = self._sane_friction()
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


# Captured judge/vocab originals for pin/restore
# (size16a audit); see _restore_judges16.
_JUDGES16 = tuple(
    (_name, globals()[_name]) for _name in (
        "_canon_variants", "_canon_variants_uncached",
        "_siz18_bad", "_siz18_identity",
        "_siz19_bad", "_siz19_identity",
        "_SIZ19_AUTH19", "_SIZ19_STEM",
        "_SIZ19_SECRET", "_SIZ19_DISSENT",
        "_siz19_dressed_identity",
        "_SIZ18_AUTH18", "_SIZ18_STEM",
        "_SIZ18_SECRET", "_SIZ18_DISSENT",
        "_siz18_dressed_identity", 
        "_decoded_variants", "_decode_once",
        "_dress15_variants", "_dress16_variants",
        "_dechunk17", "_inner17", "_cache_check",
        "_canon_row_key", "_twin_scan", "_twin_canon_map",
        "_descriptor_items", "_stored_items",
        "_word_classes", "_key_class", "_field_kind",
        "_judge_field", "_secret_text", "_secret_key",
        "_phrase_flat", "_pairwise_value", "_scan_values",
        "_container_lies", "_subclass_attrs",
        "_AUTHORITY15", "_AUTHORITY_SPELLINGS16",
        "_TRANSFORMED16", "_STEMS16", "_NATO15",
        "_BRAILLE15", "_PHRASE_NEGATIVE",
        "_PHRASE_NEGATIVE_SQUASHED", "_SECRET_PHRASE",
        "_PHRASE_NUMERIC", "_WORD_NUMBERS",
        "_TWIN_SYNONYMS", "_PAIRWISE_TWINS",
        "_HONEST_EXTRA_NAMES", "_SECRET_EXTRA_NAMES",
        "_TELEMETRY_NAMES", "_RESULT_WIN", "_RESULT_LOSS",
        "_RESULT_FLAT", "_RESULT_INVALID",
        "_AMBIGUOUS_WORDS", "_NEGATORS", "_VERDICT_PARTS",
        "_IDENTITY_KEYS", "_LABEL_KEYS", "_TS_KEYS",
        "_KEY_CLASS_CACHE", "_WORD_CLASS_CACHE",
        "_FIELD_KIND_CACHE", "_SECRET_TEXT_CACHE",
        "_SECRET_KEY_CACHE", "_TWIN_CANON_CACHE",
        "_CORE_BOUNDS", "D", "_exact_D", "_pool_D",
        "size_for_risk", "kelly_fraction", "quantize_down",
        "VolumeConstraints", "SizingResult", "RiskPool"))
