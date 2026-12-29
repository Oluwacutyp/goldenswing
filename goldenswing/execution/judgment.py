"""Judgment (owner order 2026-11-27 — the formula core is
RETIRED, and no AI judges a trade).

"What you build is just code-set conditions you align
together for it to follow" — that shape is dead.  "You just
need to fix the code" (owner, 2026-11-27) — the brain
having to use a key is a drag, and an AI looking at the
market is not a system.  So the judgment is CODE, always.
No LLM/AI judges a trade (owner ruling 2026-10-23: LLM out
of the live decision path, explanation drafting only).

The judgment, in his words (2026-10-23): market-state
estimation → competing scenarios → evidence evaluation →
decision/abstention.

CODE (this module) — the verdict is the scenarios
competing on the market's own measured evidence:
- Market-state estimation: the measured evidence
  (``DecisionStructure``) — displacement vs absorption,
  acceptance-by-closes, follow-through, phase by structure,
  HTF bias, Asymmetry.  The measurement reads the bars at
  decision time through the organs that already measure them
  (live/displacement.py's thresholds, live/asymmetry.py's
  score, the funnel's HTF biases and regime label) — never
  a hand-set prior, weight, or bar.
- Competing scenarios: LONG and SHORT.  The evidence
  supports the scenario with more reads behind it.  A tie
  is a conflict; no reads is no evidence.  The support
  comparison is the competition — not a ratio bar.  A take
  needs at least 2 measured reads (a count floor, not a
  threshold on any one read).  The 26 Nov case is the
  proof it must be support, not unanimity: the evidence
  supported LONG 3-to-2 and the verdict followed LONG.
- Evidence evaluation: the decision follows the supported
  scenario — but only when the candle sequence has answered
  at the level (a reaction read for the candidate): a level
  is a question, the candle sequence is the answer.
  Confirmations are evidence, never vetoes.  The payoff is
  the structure's own geometry, recorded, never a verdict
  condition — "no target" is not a trade-existence fact.
- Decision/abstention: take when the supported scenario is
  the candidate's and the reaction has answered; abstain
  when the evidence supports neither, conflicts, fights
  the candidate, or the reaction has not answered.
- Hard stops ONLY for trade-existence facts.  The verdict
  must change when the evidence changes — the test proves
  it (same setup, two different market-structure inputs,
  verdict changes), and the 26 Nov screenshot case is the
  acceptance case (a pullback sell against an upward
  displacement reads BUY, not SELL).

EXPLANATION DRAFTING (execution/judgment_brain.py): a
brain, if one is configured, drafts a plain-words
explanation of a verdict ALREADY DECIDED — never the
decision.  The live order path never consults it.  The
GS_JUDGMENT_BRAIN_* env vars configure the drafting
provider only; they gate no trade decision.

Hard risk invariants stay OUTSIDE this model (the ruling):
the friction gate, RiskGuards/RiskPool and the drawdown
halt keep their own authority on the order path; a judgment
verdict never steers, sizes, gates or vetoes an order.

Evidence honesty rules (mirroring the funnel record's own
doctrine):
- Correlated evidence counts ONCE per correlation group (the
  record's ``evidence_groups``): ten prints of one detector
  are one vote, not ten.
- Counter-bias and counter-thesis evidence is WEIGHED, never
  a veto (M5 counter-D1 = penalty/evidence, never a hard
  block).
- Absent inputs stay absent: no targets -> the journey room
  is the continuation payoff; no score -> no score edge.
  Nothing is invented to fill a gap.
"""
from __future__ import annotations

import math
import re
import sys
import unicodedata
from collections import ChainMap as _ChainMap
from collections import deque as _deque
from dataclasses import dataclass, field
from itertools import islice as _islice
from types import MappingProxyType as _MappingProxyType

from .census_reads import (
    CENSUS_READ_NAMES,
)
from .census_reads import (
    census_reads as _census_reads,
)
from .funnel import (
    CATEGORY_DIRECTION,
    CATEGORY_INVALID_GEOMETRY,
    CATEGORY_QUALITY,
    CATEGORY_REGIME,
)

# The displacement organ's own thresholds (live/displacement.py):
# a leg of >= 1.5 ATR in <= 3 entry bars is displacement; >= 1.0
# ATR is weak displacement.  Imported, never re-picked here.
try:
    from ..live.displacement import (
        DISP_MAX_M15_BARS,
        DISP_MIN_ATR,
        DISP_WEAK_MIN_ATR,
    )
except Exception:  # noqa: BLE001 - organ unavailable in a bare import
    DISP_MIN_ATR = 1.5
    DISP_WEAK_MIN_ATR = 1.0
    DISP_MAX_M15_BARS = 3


# ------------------------------------------------------------ helpers
#: Confidence calibration (audit P1): ``confidence`` is the share
#: of measured reads behind the supported scenario — a report of
#: how many reads agreed, not a probability.  With no
#: out-of-sample calibration of the read-share against realized
#: outcomes, a full-agreement share must not read as certainty:
#: the reported confidence is capped at this named, conservative
#: value, and the record names the cap and the missing
#: calibration in ``confidence_basis``.  The cap cannot flip a
#: verdict — confidence decides nothing.
CONFIDENCE_UNCALIBRATED_CAP = 0.75

#: Expected-R cap (judgment4 audit): the geometric payoff is
#: recorded evidence, and a degenerate stop distance (or a
#: fabricated room) must not journal an astronomical or
#: non-finite R that poisons every mean it touches.  The
#: recorded value caps here and the basis names the cap.
EXPECTED_R_CAP = 20.0


def _is_type(value, cls) -> bool:
    # Type-based only (judge13a): isinstance() invokes a
    # __class__ property spoof, and a spoofed int/str field
    # crashed the verdict instead of abstaining.
    kind = type(value)
    return kind is cls or issubclass(kind, cls)


def _f(value, default=None):
    # Exact numbers only (judge4a): a numeric string is not a
    # measurement the desk made -- "72" asymmetry, "40" ADR and
    # "10" stop distance were coerced into recorded evidence.
    # NaN/inf is likewise absent, never a measurement.
    if type(value) is bool or not (
            _is_type(value, int) or _is_type(value, float)):
        return default
    try:
        # Underlying value: a float/int subclass __float__
        # override lies about the stored number (intel6c:
        # F(1.0) read as a 3900 entry and took).
        out = float.__float__(value) if _is_type(value, float) \
            else float(int.__int__(value))
    except OverflowError:
        return default
    return out if math.isfinite(out) else default


def _exact_f(value):
    """A real measured number: exact int/float, never bool,
    never a numeric string, finite — else absent.  For the
    fields that vote or denominate R (confluence score,
    room_r), coercion fabricates evidence."""
    # perf21c exact-type fast path (subclasses keep the
    # stored-value read below).
    if type(value) is float:
        return value if math.isfinite(value) else None
    if type(value) is int:
        try:
            out = float(value)
        except OverflowError:
            return None
        return out if math.isfinite(out) else None
    if type(value) is bool or not (
            _is_type(value, int) or _is_type(value, float)):
        return None
    try:
        out = float.__float__(value) if _is_type(value, float) \
            else float(int.__int__(value))
    except OverflowError:
        return None
    return out if math.isfinite(out) else None


#: Executor price envelope (geo4b): entry/stop/target outside
#: [1e-4, 1e7] is a corrupt universe (1e307 entry, 1e-300
#: entry both judged "take" on ratio arithmetic alone).
_PRICE_MIN = 1e-4
_PRICE_MAX = 1e7


def _price_f(value):
    # perf21c exact-float fast path.
    if type(value) is float:
        return value if _PRICE_MIN <= value <= _PRICE_MAX \
            else None
    out = _exact_f(value)
    return out if out is not None \
        and _PRICE_MIN <= out <= _PRICE_MAX else None


def _geometry_ok(entry, stop, direction) -> bool:
    """Trade-existence geometry (geo4b): envelope prices, stop
    on the adverse side, distance above the float-noise
    epsilon floor and within magnitude (<= entry; a stop
    further than the price itself is corrupt).  The floor is
    1e-9 of entry, not the order path's 1e-5: judgment is the
    evidence layer (a merely tight stop still judges, its
    expected_r capped — judgment4 pin), while the executor /
    geometry floor enforce the tradable epsilon downstream."""
    if entry is None or stop is None or direction not in (1, -1):
        return False
    dist = (entry - stop) * direction
    return entry * 1e-9 < dist <= entry


def _direction(value) -> int:
    """Exactly +1/-1 (integral float ok); 1.9, True, "1", NaN
    are no direction — int() truncation fabricated a side."""
    f = _exact_f(value)
    return int(f) if f in (1.0, -1.0) else 0


def _bias(value):
    d = _direction(value)
    return d if d else None


#: Stated-field dress (judge11a): a measurement stated as
#: Decimal / Fraction / numeric string / word / epsilon /
#: numpy scalar is still stated.  Dress never mints (the
#: exact parsers above stay the minting gate — judge9a),
#: but it must be read where it can only block: a stated
#: 0.2 ATR behind "strong", a stated "down" bias behind an
#: htf_bias support read, and a Decimal dissent direction
#: all erased themselves and the verdict took.
_NUMERIC_STR_RE = re.compile(
    r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
_DIRECTION_WORDS = {
    "long": 1, "buy": 1, "bullish": 1, "up": 1,
    "positive": 1, "short": -1, "sell": -1,
    "bearish": -1, "down": -1, "negative": -1,
    # Plain-English phrases are the direction a reader
    # sees (judge12a: "going down" / "short side" /
    # "minus one" dissent dropped out of the vote).
    "downward": -1, "downwards": -1, "goingdown": -1,
    "bearishbias": -1, "shortside": -1, "sellside": -1,
    "negativebias": -1, "minusone": -1, "oneshort": -1,
    "below": -1, "upward": 1, "upwards": 1,
    "goingup": 1, "bullishbias": 1, "longside": 1,
    "buyside": 1, "positivebias": 1, "plusone": 1,
    "onelong": 1, "above": 1,
    # Synonym dress (judge14a): bear/south/downtrend/red
    # dissent dropped out of the vote beside exact support.
    "bear": -1, "bull": 1, "south": -1, "north": 1,
    "downtrend": -1, "uptrend": 1, "selloff": -1,
    "lower": -1, "higher": 1, "neg": -1, "pos": 1,
    "minus": -1, "plus": 1, "falling": -1, "rising": 1,
    "declining": -1, "advancing": 1, "red": -1,
    "green": 1, "dn": -1, "bearishness": -1,
    "bullishness": 1, "shortish": -1, "longish": 1,
    "downside": -1, "upside": 1, "headingdown": -1,
    "headingup": 1, "pointingdown": -1, "pointingup": 1,
    "downbias": -1, "upbias": 1, "shortbias": -1,
    "longbias": 1, "sellbias": -1, "buybias": 1,
}


def _dress_text(value):
    """Stored text of a str/bytes dress, or None."""
    if _is_type(value, str):
        return str.__str__(value)
    if _is_type(value, (bytes, bytearray)):
        try:
            return bytes(value).decode("utf-8", "strict")
        except (ValueError, TypeError):
            return None
    return None


def _ratio_f(value):
    """Stored Decimal/Fraction value via the base class:
    a subclass __float__/__ge__ override lied about its
    stored -1 and the dissent dropped (judge13a)."""
    from decimal import Decimal as _Decimal
    from fractions import Fraction as _Fraction
    for cls in (_Decimal, _Fraction):
        if _is_type(value, cls):
            try:
                num, den = cls.as_integer_ratio(value)
                out = num / den
            except Exception:  # noqa: BLE001 - unreadable
                return None
            return out if math.isfinite(out) else None
    return None


def _stated_f(value):
    """The number a stated field carries in any dress, or
    None when it carries none.  Blocking checks only."""
    if type(value) is bool or value is None:
        return None
    if _is_type(value, int) or _is_type(value, float):
        return _exact_f(value)
    text = _dress_text(value)
    if text is not None:
        text = _decode_encoded(text.strip())
        for _minus in ("\u2212", "\u2013", "\u2014",
                       "\uff0d", "\u2010", "\u2011"):
            text = text.replace(_minus, "-")
        text = "".join(
            str(unicodedata.digit(ch)) if ch.isdigit()
            and unicodedata.digit(ch, None) is not None
            else ch for ch in text)
        if _NUMERIC_STR_RE.match(text.strip()):
            try:
                out = float(text.strip())
            except ValueError:
                return None
            return out if math.isfinite(out) else None
        return None
    ratio = _ratio_f(value)
    if ratio is not None:
        return ratio
    # Decimal / Fraction register as numbers.Number; numpy
    # scalars carry their module.  float() on those exact
    # types is their stored value, never a forged callback
    # (a forged class spoofing the module name is not a
    # numbers.Number and its type name is not a scalar).
    import numbers as _numbers
    cls = type(value)
    if issubclass(cls, _numbers.Number) \
            and not issubclass(cls, complex) \
            or (cls.__module__ == "numpy" and cls.__name__ in (
                "int8", "int16", "int32", "int64", "uint8",
                "uint16", "uint32", "uint64", "float16",
                "float32", "float64", "longdouble")):
        try:
            out = float(value)
        except (OverflowError, ValueError, TypeError):
            return None
        return out if math.isfinite(out) else None
    return None


def _stated_direction(value) -> int:
    """A direction stated in any dress: word, numeric
    string, Decimal/Fraction/numpy ±1, or an epsilon hair
    either side of ±1.  Blocking / dissent checks only."""
    _text = _dress_text(value)
    if _text is not None:
        # Homoglyph / tag / bidi / encoded direction words
        # are the direction a reader sees (judge13a:
        # "d\u043ewn", tag-encoded "down", "\u22121" dissent
        # dropped out of the vote).
        text = _canon_label(_text)
        word = _DIRECTION_WORDS.get(text)
        if word:
            return word
        # Arrow dress is the direction a reader sees
        # (judge14a: "↓" dissent dropped out of the vote).
        if any(ch in _text for ch in "↓⬇↘⤵▼"):
            return -1
        if any(ch in _text for ch in "↑⬆↗⤴▲"):
            return 1
        # Fresh encoded dress (judge14a): Morse / Caesar /
        # NATO / Bacon / base58 / binary / atbash / UTF-7
        # direction words are the direction stated.
        for _canon in _dress_canons(_text.strip()):
            word = _DIRECTION_WORDS.get(_canon)
            if word:
                return word
        text = _decode_encoded(_text.strip()).casefold()
        for _minus in ("\u2212", "\u2013", "\u2014",
                       "\uff0d", "\u2010", "\u2011",
                       "➖"):
            text = text.replace(_minus, "-")
        text = text.replace("➕", "+")
        text = "".join(
            ch for ch in text
            if unicodedata.category(ch)
            not in ("Cf", "Mn", "Me"))
        # A huge numeric string is a stated sign even
        # when float() overflows it (judge12a).
        if _NUMERIC_STR_RE.match(text):
            try:
                out = float(text)
            except ValueError:
                out = None
            if out is not None and not math.isfinite(out):
                return -1 if text.startswith("-") else 1
            if out in (1.0, -1.0):
                return int(out)
    f = _stated_f(value)
    if f is not None and abs(abs(f) - 1.0) <= 1e-4:
        return 1 if f > 0 else -1
    # Huge-int / Decimal hair (judge12a): a stated
    # magnitude float() cannot hold still states its
    # sign; blocking/dissent checks only, never a mint.
    if type(value) is bool:
        return 0
    if _is_type(value, int):
        raw = int.__int__(value)
        return (1 if raw > 0 else -1) if abs(raw) >= 1 else 0
    from decimal import Decimal as _Decimal
    from fractions import Fraction as _Fraction
    for _cls in (_Decimal, _Fraction):
        if _is_type(value, _cls):
            try:
                _num, _den = _cls.as_integer_ratio(value)
            except Exception:  # noqa: BLE001 - unreadable
                return 0
            if _num >= _den:
                return 1
            if _num <= -_den:
                return -1
            return 0
    return 0


def _bias_journal(value):
    """The bias as stated, for the record: dress ±1
    journals as the bias it states, neutral/junk absent."""
    _present, stated = _stated_bias(value)
    return stated if stated in (1, -1) else None


def _stated_bias(value):
    """(present, value) for a stated bias field: value is
    ±1 / 0, or None when present-but-unreadable (junk
    dress is a stated field that cannot agree)."""
    if value is None:
        return (False, None)
    d = _stated_direction(value)
    if d:
        return (True, d)
    f = _stated_f(value)
    if f == 0.0:
        return (True, 0)
    if _dress_text(value) is not None and _canon_label(
            value) in ("flat", "neutral", "none", "mixed"):
        return (True, 0)
    return (True, None)


_DROP_KEY = object()
_STR_ONLY = frozenset((str,))


def _plain_key(key):
    """A dict key's stored identity, or _DROP_KEY: a str
    subclass key whose __hash__/__eq__ claim "direction"
    while its stored text is "xirection" funded a take on
    a field the record never carried (judge7a evil keys).
    Non-scalar keys (a tuple subclass claiming a string
    identity) are dropped outright.  perf22c: type-based
    subclass checks — isinstance() invokes a __class__
    property spoof on a foreign key object."""
    kind = type(key)
    if kind is str or issubclass(kind, str):
        return str.__str__(key)
    if kind is bool or key is None:
        return key
    if kind is int or issubclass(kind, int):
        return int.__int__(key)
    if kind is float or issubclass(kind, float):
        return float.__float__(key)
    return _DROP_KEY


#: Duplicate dressed keys (judge13a): an exact claim
#: beside its homoglyph/bidi/tag/encoded/case twin stating
#: the opposite ("direction" 1 beside "direction\u202e" -1,
#: "majority" beside "%6dajority", "bias" beside "bi\u0430s")
#: was read as the exact claim alone and minted.  A
#: canonical-field collision with differing values makes
#: the field unreadable; an identical twin is honest and
#: survives; a dressed key alone never becomes the claim.
_UNREADABLE = "\x00unreadable\x00"
_FIELD_NAMES = frozenset((
    "direction", "entry", "stop", "targets", "reversal",
    "playbook", "intended_tf", "majority", "agree",
    "conflict", "pieces", "against", "score", "bias",
    "bias_d1", "bias_h4", "observed", "inferred",
    "market_context", "tf_agreement", "confluence",
    "chart_reads", "reader", "evidence", "context",
    "decision", "candidate", "meta", "execution",
    "geometry", "order", "trade", "detail", "details",
    "wrapper", "payload", "data", "name", "read",
    "label", "side", "note", "reason", "session",
    "session_bucket", "regime", "census", "situation",
    "floor_result", "floor", "total", "per_tf",
    "role_map", "anchor_independent", "asymmetry_score",
    "stop_dist", "score_total", "score_flipped",
    "room_r", "adr_pct", "structure_phase", "intended",
    "displacement", "acceptance", "follow_through",
    "entry_level", "stop_level", "target_level",
    "version", "situation_id", "as_of", "use", "status",
    "htf", "ltf", "action", "verdict", "signal",
    "position", "stance", "tf_agreement_source",
    "confluence_source", "bias_d1_source",
    "bias_h4_source", "regime_confidence"))
_FIELD_BY_CANON = {name.replace("_", ""): name
                   for name in _FIELD_NAMES}


def _key_field(plain):
    """(field, dressed) for a stored key, or (None, False)."""
    if type(plain) is not str:
        return None, False
    if plain in _FIELD_NAMES:
        return plain, False
    if plain.isascii() and "%" not in plain \
            and "&" not in plain and "\\" not in plain:
        canon = "".join(
            ch for ch in plain if ch.isalnum()).lower()
    else:
        canon = _canon_label(plain)
    field = _FIELD_BY_CANON.get(canon)
    if field:
        return field, True
    # Fresh encoded duplicate key (judge14a): a Morse /
    # Caesar / NATO / binary "direction" beside the exact
    # claim stating the opposite was read as the exact
    # claim alone and minted.  Leet key dress likewise.
    if len(plain) <= 256:
        for _canon in _dress_canons(plain.strip()):
            field = _FIELD_BY_CANON.get(_canon)
            if field:
                return field, True
    return None, False


def _values_differ(left, right) -> bool:
    a = _snapshot_plain(left)
    b = _snapshot_plain(right)
    if type(a) is not type(b) and not (
            type(a) in (int, float)
            and type(b) in (int, float)):
        return True
    return a != b


def _has_unreadable(mapping) -> bool:
    return _is_type(mapping, dict) and any(
        value == _UNREADABLE
        for value in dict.values(mapping))


def _dict(value) -> dict:
    # Plain copy of the underlying storage: a dict subclass
    # whose get() forges candidate/evidence fields is read
    # as what it actually holds (intel6c lying-dict take).
    # A duplicate canonical field stating a different
    # value is unreadable, never first-voice-wins
    # (judge13a dressed duplicate keys).
    # An oversized mapping is absent, never a truncated read
    # that could drop a dissent.
    if not _is_type(value, dict):
        # mappingproxy / ChainMap stored contents are the
        # mapping a reader sees (judge15a).
        stored = _stored_mapping(value) \
            if "_stored_mapping" in globals() else None
        if stored is None:
            return {}
        value = stored
    if dict.__len__(value) > 10000:
        return {}
    out = {}
    dressed = {}
    for key, item in dict.items(value):
        plain = _plain_key(key)
        if plain is _DROP_KEY:
            continue
        field, is_dressed = _key_field(plain)
        if field and is_dressed:
            if field in out:
                if _values_differ(out[field], item):
                    out[field] = _UNREADABLE
            elif field in dressed:
                if _values_differ(dressed[field], item):
                    dressed[field] = _UNREADABLE
                out[plain] = item
            else:
                dressed[field] = item
                out[plain] = item
            continue
        if plain in out:
            if _values_differ(out[plain], item):
                out[plain] = _UNREADABLE
            continue
        out[plain] = item
        if field and field in dressed and _values_differ(
                dressed[field], item):
            out[field] = _UNREADABLE
    return out


def _set_items(value, cap):
    """Stored set contents, or None: a set subclass
    __iter__/__len__ callback poisoned the vocabularies
    mid-vote and the poison persisted (judge13a)."""
    kind = type(value)
    if kind is frozenset or issubclass(kind, frozenset):
        if frozenset.__len__(value) > cap:
            return None
        return list(frozenset.__iter__(value))
    if kind is set or issubclass(kind, set):
        if set.__len__(value) > cap:
            return None
        return list(set.__iter__(value))
    return None


def _deque_items(value, cap):
    """Stored deque contents, or None (judge15a): a deque
    council/row/agree-list is stated evidence in container
    dress; a subclass __iter__/__len__ never forges it."""
    kind = type(value)
    if kind is _deque or issubclass(kind, _deque):
        if _deque.__len__(value) > cap:
            return None
        return list(_deque.__iter__(value))
    return None


def _stored_mapping(value, _depth=0):
    """Plain dict of a mapping's STORED contents, or None
    (judge15a): mappingproxy / ChainMap dress stated the
    dissent a plain-dict read dropped.  ChainMap layers
    disagreeing on a key are unreadable, never
    first-voice-wins; no foreign callback runs (builtin
    iteration and the stored ``maps`` list only)."""
    if _depth > 4:
        return None
    kind = type(value)
    if kind is dict or issubclass(kind, dict):
        if dict.__len__(value) > 10000:
            return None
        return dict(dict.items(value))
    if kind is _MappingProxyType:
        if len(value) > 10000:
            return None
        return dict(value.items())
    if kind is _ChainMap or issubclass(kind, _ChainMap):
        try:
            maps = vars(value).get("maps")
        except Exception:  # noqa: BLE001 - no stored maps
            return None
        rows = _seq_items(maps, 64)
        if rows is None:
            return None
        out = {}
        for layer in reversed(rows):
            plain = _stored_mapping(layer, _depth + 1)
            if plain is None:
                return None
            for key, item in plain.items():
                if key in out and _values_differ(
                        out[key], item):
                    out[key] = _UNREADABLE
                else:
                    out[key] = item
        return out
    return None


#: Nested wrapper dicts (judge12a): a contradiction
#: stated under meta/execution/geometry beside the
#: top-level support was ignored and the support minted
#: -- candidate direction/geometry, aggregate majority,
#: chart bias, observed/snapshot bias.  A nested stated
#: field that disagrees with (or cannot be read beside)
#: the top level is unreadable evidence: it blocks the
#: mint/vote, it never proves a dissent false, and an
#: identical or empty wrapper is honest and survives.
_WRAPPER_KEYS = ("meta", "execution", "geometry",
                 "order", "trade", "candidate", "context",
                 "detail", "details", "wrapper",
                 "payload", "data")


def _nested_dicts(value, _depth=0):
    out = []
    if _depth > 2 or not _is_type(value, dict):
        return out
    plain = _dict(value)
    wrappers = {name.replace("_", "")
                for name in _WRAPPER_KEYS}
    for key, inner in plain.items():
        # A dressed wrapper key ("meta\u202e", "m\u0435ta",
        # "%6deta") is the wrapper a reader sees; it can
        # only block, never mint (judge13a).
        if type(key) is str and _canon_label(key) in wrappers:
            plain_inner = _stored_mapping(inner)
            if plain_inner is not None:
                out.append(_dict(plain_inner))
                out.extend(_nested_dicts(
                    plain_inner, _depth + 1))
    return out


def _candidate_nested_bad(candidate) -> bool:
    cand = _dict(candidate)
    if _has_unreadable(cand):
        return True
    direction = _direction(cand.get("direction"))
    for inner in _nested_dicts(cand):
        if "direction" in inner and inner.get(
                "direction") is not None:
            stated = _stated_direction(inner.get("direction"))
            if not stated or stated != direction:
                return True
        for key in ("entry", "stop"):
            if key in inner and inner.get(key) is not None:
                nested = _stated_f(inner.get(key))
                top = _exact_f(cand.get(key))
                if nested is None or top is None \
                        or nested != top:
                    return True
    return False


def _agg_nested_bad(agg, core_key, list_keys=()) -> bool:
    agg = _agg_dict(agg) if "_agg_dict" in globals() \
        else _dict(agg)
    if _has_unreadable(agg):
        return True
    if not agg:
        return False
    core = _stated_direction(agg.get(core_key))
    for inner in _nested_dicts(agg):
        if core_key in inner and inner.get(
                core_key) is not None:
            stated = _stated_direction(inner.get(core_key))
            if not stated or stated != core:
                return True
        if "score" in inner and inner.get("score") is not None:
            nested = _stated_f(inner.get("score"))
            top = _stated_f(agg.get("score"))
            if nested is None or top is None \
                    or nested != top:
                return True
        for key in list_keys:
            if key in inner and inner.get(key) is not None:
                def _canon_set(vals):
                    rows = _set_items(vals, 256)
                    if rows is None:
                        rows = _seq_items(vals, 256)
                    if rows is None:
                        rows = _deque_items(vals, 256)
                    if rows is None:
                        return None
                    return {_canon_label(v) for v in rows
                            if _is_type(v, str)}
                nested_set = _canon_set(inner.get(key))
                top_set = _canon_set(agg.get(key)) \
                    if agg.get(key) is not None else set()
                if nested_set is None or top_set is None \
                        or nested_set != top_set:
                    return True
    return False


def _snapshot_plain(value, _depth=0, _stack=None):
    """Deep plain snapshot of an input record, taken before
    any foreign callback (frame tail/iterrows, chart-read
    to_dict) runs: those callbacks mutated the caller's
    reader/evidence dicts mid-measurement and the verdict
    read the mutation as evidence (judge7a TOCTOU).
    Scalars keep their stored values, containers become
    plain dicts/lists with normalised first-wins keys,
    unknown objects are absent."""
    # perf22c: type-based dispatch only — isinstance()
    # invokes a __class__ property spoof, so the snapshot
    # was not the callback-free read it claimed to be.
    kind = type(value)
    if value is None or kind is bool:
        return value
    if kind is str or kind is int or kind is float:
        return value
    if issubclass(kind, str):
        return str.__str__(value)
    if issubclass(kind, int):
        return int.__int__(value)
    if issubclass(kind, float):
        return float.__float__(value)
    if _depth > 32:
        return None
    _stack = set() if _stack is None else _stack
    if id(value) in _stack:
        return None
    if kind is dict or issubclass(kind, dict):
        if dict.__len__(value) > 10000:
            return {}
        _stack = _stack | {id(value)}
        out = {}
        for key, item in dict.items(value):
            plain = _plain_key(key)
            if plain is _DROP_KEY:
                continue
            snap = _snapshot_plain(item, _depth + 1, _stack)
            if plain in out:
                if _values_differ(out[plain], snap):
                    out[plain] = _UNREADABLE
                continue
            out[plain] = snap
        return out
    stored = _stored_mapping(value)
    if stored is not None:
        _stack = _stack | {id(value)}
        out = {}
        for key, item in stored.items():
            plain = _plain_key(key)
            if plain is _DROP_KEY:
                continue
            snap = _snapshot_plain(item, _depth + 1, _stack)
            if plain in out:
                if _values_differ(out[plain], snap):
                    out[plain] = _UNREADABLE
                continue
            out[plain] = snap
        return out
    rows = None
    if kind is list or kind is tuple \
            or issubclass(kind, (list, tuple)):
        rows = _seq_items(value, 10000)
    elif kind is _deque or issubclass(kind, _deque):
        rows = _deque_items(value, 10000)
    elif kind is frozenset or issubclass(kind, frozenset):
        # Stored contents through the base type: a set
        # subclass __iter__/__len__ forged the snapshot
        # (and was the snapshot's only foreign callback).
        rows = list(frozenset.__iter__(value)) \
            if frozenset.__len__(value) <= 10000 else None
    elif kind is set or issubclass(kind, set):
        rows = list(set.__iter__(value)) \
            if set.__len__(value) <= 10000 else None
    if rows is not None:
        _stack = _stack | {id(value)}
        return [_snapshot_plain(item, _depth + 1, _stack)
                for item in rows]
    return None


class _vocab_guard:
    """Restore module vocabularies after a foreign
    callback (judge12a): a chart-read to_dict / frame
    tail that cleared _KNOWN_READ_BY_CANON, rebound
    _DISP / DISP_MIN_ATR / _SECRET_RE, replaced a voting
    helper, or poisoned _REDACT_CACHE rewrote the
    evidence the verdict then read.  Snapshot this
    module's (and the organs it calls) globals, mutable
    contents included, and restore them whole when the
    callback returns -- before any decision logic runs
    on the callback's output."""

    _MODULES = (
        "goldenswing.execution.market_context",
        "goldenswing.execution.census_reads",
        "goldenswing.execution.funnel",
        "goldenswing.live.displacement",
    )

    def __enter__(self):
        self._saved = []
        self._funcs = []
        self._class_saved = None
        # Hardcoded module list: a callback rebinding
        # _MODULES itself must not shrink the guard, and
        # the class attribute is restored on exit
        # (judge13a callback TOCTOU).
        self._modules_saved = _vocab_guard._MODULES
        mods = [sys.modules[__name__]]
        mods += [sys.modules[name] for name in (
            "goldenswing.execution.market_context",
            "goldenswing.execution.census_reads",
            "goldenswing.execution.funnel",
            "goldenswing.live.displacement")
            if name in sys.modules]
        cls = globals().get("DecisionStructure")
        if cls is not None:
            self._class_saved = (cls, {
                k: v for k, v in vars(cls).items()
                if k not in ("__dict__", "__weakref__")})
        for mod in mods:
            # perf23c: C-level dict copy + comprehensions
            # for the mutable-contents and function pins;
            # same snapshot, built without the per-global
            # Python dispatch loop (~8 guards/judgment).
            snap = dict(mod.__dict__)
            snap.pop("__builtins__", None)
            copied = {
                key: (dict(value) if type(value) is dict
                      else set(value)
                      if type(value) is set
                      else list(value))
                for key, value in snap.items()
                if type(value) in (dict, set, list)}
            # A callback rewriting a helper's
            # __code__/__defaults__ in place survives a
            # globals restore.
            self._funcs.extend(
                (value, value.__code__, value.__defaults__,
                 value.__kwdefaults__)
                for value in snap.values()
                if type(value).__name__ == "function")
            self._saved.append((mod, snap, copied))
        return self

    def __exit__(self, *_exc):
        if _vocab_guard._MODULES is not self._modules_saved:
            _vocab_guard._MODULES = self._modules_saved
        if self._class_saved is not None:
            cls, saved = self._class_saved
            # perf23c: identity check first — the honest
            # callback left the class untouched, and the
            # delattr/setattr sweep was pure overhead.
            current = vars(cls)
            if len(current) != len(saved) + 2 or any(
                    current.get(key) is not value
                    for key, value in saved.items()):
                for key in list(vars(cls)):
                    if key not in saved and key not in (
                            "__dict__", "__weakref__"):
                        try:
                            delattr(cls, key)
                        except Exception:  # noqa: BLE001, S110
                            pass
                for key, value in saved.items():
                    try:
                        setattr(cls, key, value)
                    except Exception:  # noqa: BLE001, S110
                        pass
        for func, code, defaults, kwdefaults in self._funcs:
            try:
                func.__code__ = code
                func.__defaults__ = defaults
                func.__kwdefaults__ = kwdefaults
            except Exception:  # noqa: BLE001, S110
                pass
        for mod, snap, copied_map in reversed(self._saved):
            # Mutable contents restore whole (a callback
            # clearing a vocabulary in place is the attack
            # this guard exists for); the globals reassign
            # sweep runs only when identity actually moved.
            for key, copied in copied_map.items():
                value = snap[key]
                try:
                    value.clear()
                    if type(value) in (dict, set):
                        value.update(copied)
                    else:
                        value.extend(copied)
                except Exception:  # noqa: BLE001, S110
                    pass
            current = mod.__dict__
            if len(current) != len(snap) + 1 \
                    or "__builtins__" not in current or any(
                    current.get(key) is not value
                    for key, value in snap.items()):
                for key in list(current):
                    if key not in snap \
                            and key != "__builtins__":
                        del current[key]
                current.update(snap)
        return False


def _snapshot_guarded(value):
    # perf22c: the snapshot now runs no foreign code at
    # all (stored reads, type-based dispatch — see
    # _snapshot_plain), so the vocab guard's whole-module
    # snapshot/restore around it (~8x per judgment) was
    # pure overhead.  Guards remain where callbacks
    # actually run: chart to_dict, frame tail/iterrows,
    # generator reads, census/market-context organs.
    return _snapshot_plain(value)


#: Cyrillic/Greek/Armenian/small-cap glyphs that render as
#: Latin letters: a homoglyph spelling ("\u043eb", "\u0280\u1d07\u1d05")
#: is the same word a reader sees, so it is the same
#: piece/TF/read identity here (intel6c: "ob" + its Cyrillic
#: twin counted as two confluence pieces and voted; the twin
#: on the against side voted through its own opposition).
_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0443": "y", "\u0445": "x", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t", "\u0432": "b",
    "\u0456": "i", "\u0458": "j", "\u0455": "s", "\u0454": "e",
    "\u044f": "r", "\u0433": "r", "\u0434": "d", "\u0437": "e",
    "\u0410": "A", "\u0412": "B", "\u0415": "E", "\u041a": "K",
    "\u041c": "M", "\u041d": "H", "\u041e": "O", "\u0420": "P",
    "\u0421": "C", "\u0422": "T", "\u0425": "X", "\u0406": "I",
    "\u0408": "J", "\u0405": "S", "\u0404": "E", "\u042f": "R",
    "\u03b1": "a", "\u03bf": "o", "\u03c1": "p", "\u03c4": "t",
    "\u03c5": "u", "\u03c7": "x", "\u03ba": "k", "\u03bd": "v",
    "\u03b5": "e", "\u03b9": "i", "\u03bc": "u", "\u03c9": "w",
    "\u0391": "A", "\u0392": "B", "\u0395": "E", "\u0397": "H",
    "\u0399": "I", "\u039a": "K", "\u039c": "M", "\u039d": "N",
    "\u039f": "O", "\u03a1": "P", "\u03a4": "T", "\u03a7": "X",
    "\u0396": "Z", "\u0585": "o", "\u0578": "n", "\u057d": "u",
    "\u0251": "a", "\u025b": "e", "\u0261": "g", "\u0269": "i",
    "\u0280": "r", "\u029f": "l", "\u1d00": "a", "\u1d04": "c",
    "\u1d05": "d", "\u1d07": "e", "\u1d0a": "j", "\u1d0b": "k",
    "\u1d0d": "m", "\u1d0f": "o", "\u1d18": "p", "\u1d1b": "t",
    "\u1d1c": "u", "\u1d20": "v", "\u1d21": "w", "\u1d22": "z",
    "\u028f": "y", "\u029c": "h", "\u0262": "g", "\u0493": "f",
    "\u0452": "h", "\u0453": "r", "\u04bb": "h", "\u0451": "e",
    # judge6a: small caps / IPA / Cyrillic-ext / Greek / Armenian
    # lookalikes the first table missed ("o\u0299" was not "ob",
    # a dissent respelled with them dropped out of the vote).
    "\u0299": "b", "\u026a": "i", "\u0274": "n", "\ua731": "s",
    "\ua730": "f", "\u0259": "e", "\u0254": "o", "\u028a": "u",
    "\u0252": "a", "\u028c": "v", "\u0263": "y", "\u0266": "h",
    "\u0271": "m", "\u0272": "n", "\u014b": "n", "\u027e": "r",
    "\u0282": "s", "\u0290": "z", "\u0288": "t", "\u0256": "d",
    "\u025f": "j", "\u043f": "n", "\u044d": "e", "\u048f": "r",
    "\u0501": "d", "\u051d": "w", "\u051b": "q", "\u0525": "p",
    "\u03b2": "b", "\u03b3": "y", "\u03b4": "d", "\u03b6": "z",
    "\u03b7": "n", "\u03bb": "l", "\u03c0": "n", "\u03c3": "o",
    "\u03c2": "c", "\u03c6": "o", "\u03f2": "c", "\u03f3": "j",
    "\u03f5": "e", "\u03f9": "c", "\u03fa": "m", "\u03fd": "c",
    "\u0561": "a", "\u0565": "e", "\u056b": "i", "\u056f": "k",
    "\u0570": "h", "\u0574": "m", "\u0575": "y", "\u0576": "n",
    "\u057a": "p", "\u057c": "r", "\u057f": "t", "\u0580": "r",
    "\u0581": "c", "\u0582": "u", "\u0583": "p", "\u0586": "f",
    "\u13a0": "d", "\u13a2": "i", "\u13aa": "a", "\u13b3": "w",
    "\u13bb": "h", "\u13cd": "s", "\u13d2": "r",
    "\u0142": "l", "\u0111": "d", "\u0167": "t", "\u00f8": "o",
    "\u00e6": "ae", "\u0153": "oe", "\u00f0": "d", "\u00fe": "p",
    "\u00df": "s", "\u0127": "h", "\u0131": "i", "\u0192": "f",
    "\u0196": "i", "\u019a": "l", "\u01ad": "t", "\u01b0": "u",
    "\u01b1": "u", "\u01b2": "v", "\u01b3": "y", "\u01b4": "y",
    "\u01b5": "z", "\u01b6": "z", "\u01bd": "t", "\u01be": "t",
    "\u01bf": "w", "\u026b": "l", "\u026c": "l", "\u026d": "l",
    "\u026e": "l", "\u026f": "w", "\u0270": "w", "\u0273": "n",
    "\u0275": "o", "\u0276": "oe", "\u0277": "w", "\u0278": "f",
    "\u0279": "r", "\u027a": "r", "\u027b": "r", "\u027c": "r",
    "\u027d": "r", "\u027f": "r", "\u0283": "s", "\u0284": "j",
    "\u0285": "s", "\u0286": "s", "\u0287": "t", "\u0289": "u",
    "\u028b": "v", "\u028d": "w", "\u028e": "y", "\u0291": "z",
    "\u0292": "z", "\u0293": "z", "\u0295": "r", "\u0296": "c",
    "\u0297": "c", "\u0298": "o", "\u029a": "e", "\u029d": "j",
    "\u029e": "k", "\u02a0": "q", "\u02a1": "g", "\u02a2": "g",
    "\u0141": "L", "\u0110": "D", "\u0166": "T", "\u00d8": "O",
    "\u00c6": "AE", "\u0152": "OE", "\u00d0": "D", "\u00de": "P",
    "\u0126": "H", "\u0191": "F", "\u0197": "I", "\u0198": "K",
    "\u019c": "M", "\u019d": "N", "\u019f": "O", "\u01a0": "O",
    "\u01a2": "OI", "\u01a4": "P", "\u01a6": "R", "\u01a9": "S",
    "\u01ac": "T", "\u01ae": "T", "\u01af": "U", "\u01b7": "Z",
    "\u01bc": "T",
    # judge7a: Latin/IPA lookalikes still missing ("fo\u0142low"
    # dissent dropped, "đown" bypassed thesis invalidation).
    # judge13a: Cherokee/Canadian/Coptic/Cyrillic-upper/
    # Greek-symbol/Latin-hook/letterlike lookalikes -- a
    # dissent respelled with them dropped out of the vote
    # beside the exact support reads.
    "\u13d6": "t", "\u13de": "l", "\u13cc": "s",
    
    "\u140c": "l", "\u141f": "t", "\u1401": "e",
    "\u1405": "a", "\u1410": "o", "\u1426": "b",
    "\u1429": "p", "\u1438": "k", "\u144e": "n",
    "\u1455": "c", "\u146d": "d", "\u1483": "s",
    "\u1490": "y", "\u14aa": "m", "\u14c7": "n",
    "\u14d0": "o", "\u1505": "w", "\u1515": "w",
    "\u1526": "x", "\u1546": "z",
    "\u2c80": "a", "\u2c81": "a", "\u2c82": "b",
    "\u2c83": "b", "\u2c88": "e", "\u2c89": "e",
    "\u2c8e": "h", "\u2c8f": "h", "\u2c92": "i",
    "\u2c93": "i", "\u2c94": "k", "\u2c95": "k",
    "\u2c98": "m", "\u2c99": "m", "\u2c9a": "n",
    "\u2c9b": "n", "\u2c9e": "o", "\u2c9f": "o",
    "\u2ca0": "p", "\u2ca1": "p", "\u2ca2": "p",
    "\u2ca3": "p", "\u2ca4": "c", "\u2ca5": "c",
    "\u2ca6": "t", "\u2ca7": "t", "\u2ca8": "y",
    "\u2ca9": "y", "\u2cac": "x", "\u2cad": "x",
    "\u2cb0": "w", "\u2cb1": "w",
    "\u0414": "D", "\u0413": "R", "\u0423": "Y",
    "\u0417": "E", "\u0418": "N", "\u0419": "N",
    "\u041b": "N", "\u041f": "N", "\u0424": "O",
    "\u0426": "U", "\u0428": "W", "\u0429": "W",
    "\u042a": "B", "\u042b": "B", "\u042c": "B",
    "\u042d": "E", "\u042e": "IO", "\u0402": "H",
    "\u0403": "R", "\u0407": "I", "\u0409": "H",
    "\u040a": "H", "\u040b": "H", "\u040c": "K",
    "\u040e": "Y", "\u040f": "H", "\u0416": "X",
    "\u044a": "b", "\u044b": "b", "\u044c": "b",
    "\u044e": "io", 
    "\u0457": "i", "\u0459": "h", "\u045a": "h",
    "\u045b": "h", "\u045c": "k", "\u045e": "y",
    "\u045f": "h", "\u0490": "r", "\u0492": "f",
    "\u0494": "f", "\u0496": "x", "\u0498": "e",
    "\u049a": "k", "\u049c": "k", "\u049e": "h",
    "\u04a0": "k", "\u04a2": "h", "\u04a4": "h",
    "\u04a6": "x", "\u04a8": "e", "\u04aa": "c",
    "\u04ac": "t", "\u04ae": "y", "\u04b0": "y",
    "\u04b2": "x", "\u04b4": "t", "\u04b6": "c",
    "\u04b8": "c", "\u04ba": "h", "\u04bc": "c",
    "\u04be": "c", "\u04c0": "l", "\u04c1": "x",
    "\u04c2": "x", "\u04c3": "k", "\u04c4": "k",
    "\u04c5": "h", "\u04c6": "h", "\u04c7": "h",
    "\u04c8": "h", "\u04c9": "h", "\u04ca": "h",
    "\u04cb": "h", "\u04cc": "h", "\u04cd": "m",
    "\u04ce": "m", "\u04cf": "l", "\u04d0": "a",
    "\u04d1": "a", "\u04d2": "a", "\u04d3": "a",
    "\u04d4": "ae", "\u04d5": "ae", "\u04d6": "e",
    "\u04d7": "e", "\u04d8": "e", "\u04d9": "e",
    "\u04da": "e", "\u04db": "e", "\u04dc": "x",
    "\u04dd": "x", "\u04de": "x", "\u04df": "x",
    "\u04e0": "x", "\u04e1": "x", "\u04e2": "i",
    "\u04e3": "i", "\u04e4": "i", "\u04e5": "i",
    "\u04e6": "o", "\u04e7": "o", "\u04e8": "o",
    "\u04e9": "o", "\u04ea": "o", "\u04eb": "o",
    "\u04ec": "e", "\u04ed": "e", "\u04ee": "y",
    "\u04ef": "y", "\u04f0": "y", "\u04f1": "y",
    "\u04f2": "y", "\u04f3": "y", "\u04f4": "c",
    "\u04f5": "c", "\u04f6": "r", "\u04f7": "r",
    "\u04f8": "y", "\u04f9": "y", "\u04fa": "x",
    "\u04fb": "x", "\u04fc": "x", "\u04fd": "x",
    "\u04fe": "x", "\u04ff": "x",
    "\u03d0": "b", "\u03d1": "o", "\u03d2": "y",
    "\u03d5": "o", "\u03d6": "w", "\u03dc": "f",
    "\u03dd": "f", "\u03de": "k", "\u03df": "k",
    "\u03f0": "k", "\u03f1": "p", "\u03f4": "o",
    "\u03f6": "e", "\u03f7": "c", "\u03f8": "c",
    "\u03fb": "m", "\u03fc": "p",
    "\u03fe": "c", "\u03ff": "c",
    "\u0138": "k", "\u0199": "k", "\u0260": "g",
    "\u01a5": "p", "\u01ab": "t", 
    
    
    
    
    "\u01c4": "d", "\u01c5": "d",
    "\u01c6": "d", "\u01c7": "l", "\u01c8": "l",
    "\u01c9": "l", "\u01ca": "n", "\u01cb": "n",
    "\u01cc": "n", "\u01cd": "a", "\u01ce": "a",
    "\u01cf": "i", "\u01d0": "i", "\u01d1": "o",
    "\u01d2": "o", "\u01d3": "u", "\u01d4": "u",
    "\u01dd": "e", "\u01e2": "ae", "\u01e3": "ae",
    "\u01e4": "g", "\u01e5": "g", "\u01e6": "g",
    "\u01e7": "g", "\u01e8": "k", "\u01e9": "k",
    "\u01ea": "o", "\u01eb": "o", "\u01ec": "o",
    "\u01ed": "o", "\u01f1": "d", "\u01f2": "d",
    "\u01f3": "d", "\u01f4": "g", "\u01f5": "g",
    "\u01f6": "h", "\u01f7": "p", "\u01f8": "n",
    "\u01f9": "n", "\u01fa": "a", "\u01fb": "a",
    "\u01fc": "ae", "\u01fd": "ae", "\u01fe": "o",
    "\u01ff": "o",
    "\u2118": "p", "\u212e": "e", "\u212f": "e",
    "\u2130": "e", "\u2131": "f", "\u210b": "h",
    "\u2110": "i", "\u2112": "l", "\u2133": "m",
    "\u2134": "o", "\u212d": "c", "\u210c": "h",
    "\u2111": "i", "\u211c": "r", "\u2128": "z",
    "\u212c": "b", "\u2102": "c", "\u2107": "e",
    "\u210a": "g", "\u210d": "h", "\u2119": "p",
    "\u211a": "q", "\u211d": "r", "\u2124": "z",
    "\U000104b0": "d", "\U000104b1": "e",
    "\U000104b2": "f", "\U000104b3": "h",
    "\U000104b4": "i", "\U000104b5": "k",
    "\U000104b6": "l", "\U000104b7": "m",
    "\U000104b8": "n", "\U000104b9": "o",
    "\U000104ba": "p", "\U000104bb": "s",
    "\U000104bc": "t", "\U000104bd": "u",
    "\U000104be": "w", "\U000104bf": "y",
})

#: Leet digit spellings of letters, for WORD identities only
#: (confluence pieces): "0b" is "ob".  Never applied where
#: digits are significant (TF names, counts).
_LEET = str.maketrans({"0": "o", "1": "l", "3": "e", "4": "a",
                       "5": "s", "7": "t", "8": "b", "2": "z"})


def _exact_str(value):
    """Underlying text of a str, or None: subclass overrides
    of strip/eq/__str__ never forge an identity."""
    return str.__str__(value) if _is_type(value, str) else None


#: Secret-shaped text never journals (judge9a): a read note /
#: session / journaled block carrying "api_key=..." rode the
# ------------------------------------------------- encoded identities
#: Percent / HTML-entity / unicode-escape spellings are the
#: word a reader decodes (judge10a): "%64own" bypassed thesis
#: invalidation, "tf%5fagreement" dissent dropped out of the
#: vote, "%6fb" counted as a second confluence piece, and an
#: encoded secret key journaled verbatim.  Decode (bounded,
#: repeated for double encoding) before identity/redaction.
_PERCENT_RE = re.compile(r"%([0-9a-fA-F]{2})")
_PERCENT_SEQ_RE = re.compile(r"(?:%[0-9a-fA-F]{2})+")
_HTML_NUM_RE = re.compile(r"&#(x[0-9a-fA-F]+|\d+);?")
_HTML_NAMED = {"lowbar": "_", "equals": "=", "colon": ":",
               "sol": "/", "hyphen": "-", "period": ".",
               "commat": "@", "num": "#", "percnt": "%",
               "amp": "&", "quot": '"', "apos": "'",
               "lpar": "(", "rpar": ")", "Tab": "\t",
               "NewLine": "\n", "excl": "!", "dollar": "$",
               "ast": "*", "plus": "+", "comma": ",",
               "semi": ";", "quest": "?", "lsqb": "[",
               "rsqb": "]", "Hat": "^", "grave": "`",
               "lcub": "{", "verbar": "|", "rcub": "}",
               "tilde": "~", "minus": "\u2212",
               "ndash": "\u2013", "mdash": "\u2014",
               "hellip": "\u2026", "middot": "\u00b7",
               "bull": "\u2022", "prime": "\u2032",
               "Prime": "\u2033", "oline": "\u203e",
               "frasl": "/", "weierp": "\u2118",
               "image": "\u2111", "real": "\u211c",
               "alefsym": "\u2135", "larr": "\u2190",
               "uarr": "\u2191", "rarr": "\u2192",
               "darr": "\u2193", "harr": "\u2194",
               "alpha": "\u03b1", "beta": "\u03b2",
               "gamma": "\u03b3", "delta": "\u03b4",
               "epsilon": "\u03b5", "zeta": "\u03b6",
               "eta": "\u03b7", "theta": "\u03b8",
               "iota": "\u03b9", "kappa": "\u03ba",
               "lambda": "\u03bb", "mu": "\u03bc",
               "nu": "\u03bd", "xi": "\u03be",
               "omicron": "\u03bf", "pi": "\u03c0",
               "rho": "\u03c1", "sigma": "\u03c3",
               "tau": "\u03c4", "upsilon": "\u03c5",
               "phi": "\u03c6", "chi": "\u03c7",
               "psi": "\u03c8", "omega": "\u03c9",
               "Alpha": "\u0391", "Beta": "\u0392",
               "Gamma": "\u0393", "Delta": "\u0394",
               "Epsilon": "\u0395", "Zeta": "\u0396",
               "Eta": "\u0397", "Theta": "\u0398",
               "Iota": "\u0399", "Kappa": "\u039a",
               "Lambda": "\u039b", "Mu": "\u039c",
               "Nu": "\u039d", "Xi": "\u039e",
               "Omicron": "\u039f", "Pi": "\u03a0",
               "Rho": "\u03a1", "Sigma": "\u03a3",
               "Tau": "\u03a4", "Upsilon": "\u03a5",
               "Phi": "\u03a6", "Chi": "\u03a7",
               "Psi": "\u03a8", "Omega": "\u03a9"}
_HTML_NAMED_RE = re.compile(
    r"&(" + "|".join(sorted(_HTML_NAMED, key=len,
                            reverse=True)) + r");")
_ESCAPE_RE = re.compile(
    r"\\U([0-9a-fA-F]{8})|\\u\{([0-9a-fA-F]+)\}"
    r"|\\u([0-9a-fA-F]{4})|\\x([0-9a-fA-F]{2})")


def _decoded_char(code: int, raw: str) -> str:
    if 32 <= code < 127:
        ch = chr(code)
        if ch.isalnum() or ch in " _-=:./%#@":
            return ch
        return raw
    # Encoded homoglyph / bidi / tag / minus / digit is
    # the character a reader decodes (judge13a:
    # "\\u0435", "&#1077;", percent-UTF8 homoglyph and
    # "&#8722;1" dissent dropped out of the vote).
    if code > 0x10FFFF:
        return raw
    ch = chr(code)
    if code in _CONFUSABLES or ch.isalnum() \
            or unicodedata.category(ch) in ("Cf", "Mn", "Me") \
            or ch in "\u2212\u2013\u2014\uff0d":
        return ch
    return raw


def _decode_encoded(text: str) -> str:
    # Tag characters encode invisible ASCII (judge13a):
    # a tag-encoded name/secret is the text it encodes.
    if any(0xE0000 <= ord(ch) <= 0xE007F for ch in text):
        text = "".join(
            chr(ord(ch) - 0xE0000)
            if 0xE0020 <= ord(ch) <= 0xE007E else ch
            for ch in text)
    # Bounded, but deep enough for quadruple encoding
    # (judge11a: "api_key%2525253D..." journaled verbatim
    # after three passes left "%3D" undecoded).
    for _ in range(8):
        prev = text

        def _percent_seq(match):
            raw = match.group(0)
            try:
                decoded = bytes(
                    int(raw[i + 1:i + 3], 16)
                    for i in range(0, len(raw), 3)
                ).decode("utf-8")
            except (ValueError, UnicodeDecodeError):
                return raw
            if all(ch.isalnum() or ch in " _-=:./%#@"
                   or ord(ch) in _CONFUSABLES
                   or unicodedata.category(ch)
                   in ("Cf", "Mn", "Me")
                   or ch in "\u2212\u2013\u2014\uff0d"
                   for ch in decoded):
                return decoded
            return raw

        text = _PERCENT_SEQ_RE.sub(_percent_seq, text)
        text = _HTML_NUM_RE.sub(
            lambda m: _decoded_char(
                int(m.group(1)[1:], 16)
                if m.group(1).startswith("x")
                else int(m.group(1)), m.group(0)), text)
        text = _HTML_NAMED_RE.sub(
            lambda m: _HTML_NAMED[m.group(1)], text)
        text = _ESCAPE_RE.sub(
            lambda m: _decoded_char(
                int(next(g for g in m.groups() if g), 16),
                m.group(0)), text)
        if text == prev:
            break
    return text


#: Fresh encoded dress (judge14a): Morse / uuencode / ROT47 /
#: Caesar / NATO / Braille / Bacon / base58 / binary / octal /
#: leet / atbash / reverse / punycode / UTF-7 spellings of a
#: read, direction, field, state, clock or piece dropped the
#: dissent out of the vote beside exact support.  Decoders are
#: shape-gated and bounded; callers only ever match a decoded
#: candidate against a closed vocabulary (or, for pieces, an
#: unambiguous decoding), so honest text is never rewritten.
_MORSE = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", "..--.-": "_",
    ".----": "1", "..---": "2", "...--": "3",
    "....-": "4", ".....": "5", "-....": "6",
    "--...": "7", "---..": "8", "----.": "9",
    "-----": "0",
}
_NATO_WORDS = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whiskey": "w", "whisky": "w", "xray": "x",
    "yankee": "y",
    "zulu": "z", "underscore": "_", "one": "1",
    "two": "2", "three": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9",
    "zero": "0",
}
_BRAILLE_CHARS = {
    "⠁": "a", "⠃": "b", "⠉": "c", "⠙": "d", "⠑": "e",
    "⠋": "f", "⠛": "g", "⠓": "h", "⠊": "i", "⠚": "j",
    "⠅": "k", "⠇": "l", "⠍": "m", "⠝": "n", "⠕": "o",
    "⠏": "p", "⠟": "q", "⠗": "r", "⠎": "s", "⠞": "t",
    "⠥": "u", "⠧": "v", "⠺": "w", "⠭": "x", "⠽": "y",
    "⠵": "z", "⠸": "_", "⠼": "", "⠀": " ",
}
_BASE58_ALPHABET = (
    "123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
    "abcdefghijkmnopqrstuvwxyz")


def _printable_ascii(raw: bytes):
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if text and all(32 <= ord(ch) < 127 for ch in text):
        return text
    return None



# Round17 seam dress (judgment17): comma/space/semicolon/
# pipe and mixed seams chunked around b85/a85/uu/b64/b32/
# b32hex/hex bodies (widths 2-8, strip-one-separator beside
# an intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators, punycode underscore
# homoglyph identity and a chunked/transformed secret or
# authority label beside its value.  Canonical re-encode
# only, judged against the bounded vocabulary by callers,
# so honest comma prose and sealed_volume / registered_
# agent telemetry read as themselves.
_MORSE17 = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", "..--.-": "_",
    ".----": "1", "..---": "2", "...--": "3",
    "....-": "4", ".....": "5", "-....": "6",
    "--...": "7", "---..": "8", "----.": "9",
    "-----": "0"}
_HOMOGLYPH17 = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c",
    "у": "y", "х": "x", "і": "i", "ј": "j", "ѕ": "s",
    "һ": "h", "ԁ": "d", "ɡ": "g", "ο": "o", "α": "a",
    "ε": "e", "ι": "i", "κ": "k", "ν": "v", "ρ": "p",
    "τ": "t", "υ": "u", "χ": "x"})
_SECRET17 = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "pwd", "pass", "secret", "credential", "mnemonic",
    "token", "apikey"))
_AUTH17 = frozenset((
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
    "hallowed", "exalted", "entrusted", "delegated",
    "official", "verified", "genuine", "actual",
    "approved", "validated", "attested", "endorsed",
    "sanctioned", "legitimate", "legit", "officially",
    "authorised", "authorized", "certified", "trusted",
    "authentic", "canonical", "guaranteed", "assured",
    "cleared", "permitted", "bonafide", "supreme",
    "absolute", "accredited"))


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
    """Case-preserved canonical decodings (judgment17)."""
    import base64 as _b64_17
    import binascii as _bin_17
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
        if cand.startswith("<~") and cand.endswith("~>"):
            cand = cand[2:-2]
        for decoder, encoder in (
                (_b64_17.b85decode, _b64_17.b85encode),
                (_b64_17.a85decode, _b64_17.a85encode)):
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
            raw = _bin_17.a2b_uu(cand)
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001 - not uu
            raw = b""
        if raw and len(raw) <= 45 and _bin_17.b2a_uu(
                raw).decode().strip() == cand \
                and word.isprintable() and word not in out:
            out.append(word)
        body = cand.rstrip("=")
        for decoder, encoder, form, pad in (
                (_b64_17.b64decode, _b64_17.b64encode,
                 body, 4),
                (_b64_17.b32decode, _b64_17.b32encode,
                 body.upper(), 8),
                (_b64_17.b32hexdecode,
                 _b64_17.b32hexencode, body.upper(), 8)):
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


def _readings17(text):
    """Round17 plain readings of one dressed spelling."""
    out = []
    if type(text) is not str or len(text) > 512:
        return out
    stripped = text.strip()
    if not stripped:
        return out

    def _add(cand):
        if cand and cand != stripped and cand not in out \
                and all(32 <= ord(c) < 127 or c in "\n\t"
                        or ord(c) > 127 for c in cand):
            out.append(cand)

    # Encoded-looking only: a plain lowercase word is
    # itself, never its decode (honest prose stays cheap).
    if any(c in stripped
           for c in ",;|¦｜=<>~^`{}[]()!#$%&*?@\\'\"") \
            or any(c.isdigit() for c in stripped) \
            or (any(c.isupper() for c in stripped)
                and any(c.islower() for c in stripped)) \
            or stripped.isupper() and len(stripped) >= 8:
        for word in _inner17(stripped):
            _add(word)
            for inner in _inner17(word):
                _add(inner)
    # Morse broken-bar / fullwidth separators.
    if any(c in stripped for c in "¦｜"):
        toks = [tok.translate(str.maketrans(
            "−–—•·", "---.."))
            for tok in re.split(
                r"[\s/|;:,¦｜]+", stripped) if tok]
        if len(toks) >= 2 and all(
                tok in _MORSE17 for tok in toks):
            _add("".join(_MORSE17[tok] for tok in toks))
    # Punycode underscore homoglyph identity:
    # xn--seled_direction-... is sealed_direction.
    if "xn--" in stripped.casefold():
        for match in re.finditer(
                r"(?i)xn--[a-z0-9]+(?:_[a-z0-9]+)*"
                r"(?:-[a-z0-9]*)?|xn--[a-z0-9-]+",
                stripped):
            label = match.group(0)
            try:
                decoded = label[4:].encode(
                    "ascii").decode("punycode")
            except (UnicodeError, ValueError):
                continue
            _add(stripped[:match.start()] + decoded
                 + stripped[match.end():])
            _add(stripped[:match.start()]
                 + decoded.translate(_HOMOGLYPH17)
                 + stripped[match.end():])
    # A dressed secret/authority label beside its value:
    # chunked/morse/caesar/atbash/reversed head, or an
    # authority synonym glued to a secret stem, states
    # the secret assignment it spells.
    if "=" in stripped:
        head, _, tail = stripped.partition("=")
        if tail and 2 <= len(head) <= 128:
            heads = list(_readings17(head)) \
                if any(c in head for c in ",;|¦｜") \
                else []
            heads += _inner17(head)
            low = head.casefold().translate(_HOMOGLYPH17)
            parts = [p for p in re.split(
                r"[^a-z]+", low) if p]
            if len(parts) >= 2 and parts[-1] in _SECRET17 \
                    and parts[0] in _AUTH17:
                heads.append(parts[-1])
            if low in _SECRET17:
                heads.append(low)
            for cand in heads:
                stem = cand.strip().casefold().strip("_")
                if stem in _SECRET17:
                    _add(stem + "=" + tail)
            # Transformed secret head (caesar/atbash/
            # reversed/rot13 of password/pass/...).
            if head.isalpha() and len(head) >= 4:
                transforms = [head[::-1], head.translate(
                    str.maketrans(
                        "abcdefghijklmnopqrstuvwxyz"
                        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                        "zyxwvutsrqponmlkjihgfedcba"
                        "ZYXWVUTSRQPONMLKJIHGFEDCBA"))]
                for shift in range(1, 26):
                    transforms.append("".join(
                        chr((ord(c) - 97 + shift) % 26 + 97)
                        if "a" <= c <= "z" else
                        chr((ord(c) - 65 + shift) % 26 + 65)
                        if "A" <= c <= "Z" else c
                        for c in head))
                for cand in transforms:
                    if cand.casefold() in _SECRET17:
                        _add(cand.casefold() + "=" + tail)
    return out


def _decoded_dress(text: str, unambiguous_only=False):
    """Decoded candidates for a dressed spelling, or []."""
    if type(text) is not str or not text.strip() \
            or len(text) > 2048:
        return []
    stripped = text.strip()
    out = []

    def _add(candidate):
        if candidate and candidate != text \
                and candidate not in out:
            out.append(candidate)

    # Regional-indicator and Braille spellings are the
    # letters a reader sees.
    if any("\U0001f1e6" <= ch <= "\U0001f1ff"
           for ch in stripped):
        _add("".join(
            chr(ord(ch) - 0x1F1E6 + 97)
            if "\U0001f1e6" <= ch <= "\U0001f1ff" else ch
            for ch in stripped))
    if any(ch in _BRAILLE_CHARS for ch in stripped) \
            and all(ch in _BRAILLE_CHARS
                    or ch in " .·-/|:;_"
                    for ch in stripped):
        # Separated braille (judge15a): a separator
        # between cells is the same spelling.
        _add("".join(_BRAILLE_CHARS[ch]
                     for ch in stripped
                     if ch in _BRAILLE_CHARS
                     and _BRAILLE_CHARS[ch] != " "))
    # Morse: dot/dash tokens only.  Underscore seams are
    # the same spelling (judge16a: "-.._---_.--_-." took
    # beside its spaced twin).
    for _morse_split in (r"[\s/]+", r"[\s/_]+"):
        morse_tokens = re.split(_morse_split, stripped)
        if len(morse_tokens) >= 2 and all(
                token
                and all(ch in ".-−–—•·" for ch in token)
                for token in morse_tokens):
            normalised = [
                token.translate(str.maketrans(
                    "−–—•·", "---.."))
                for token in morse_tokens]
            if all(token in _MORSE
                   for token in normalised):
                _add("".join(_MORSE[token]
                             for token in normalised))
    # NATO phonetic word sequence.
    nato_tokens = re.split(
        r"[\s\-_./:;|]+", stripped.casefold())
    if len(nato_tokens) >= 2 and all(
            token in _NATO_WORDS for token in nato_tokens):
        _add("".join(_NATO_WORDS[token]
                     for token in nato_tokens))
    # Bacon: five-letter A/B groups (26- and 24-letter).
    bacon_tokens = stripped.split()
    if len(bacon_tokens) >= 2 and all(
            len(token) == 5
            and all(ch in "ABab" for ch in token)
            for token in bacon_tokens):
        values = []
        for token in bacon_tokens:
            value = 0
            for ch in token:
                value = value * 2 + (ch in "Bb")
            values.append(value)
        alphabet26 = "abcdefghijklmnopqrstuvwxyz_"
        if all(value < len(alphabet26) for value in values):
            _add("".join(alphabet26[value]
                         for value in values))
        alphabet24 = "abcdefghiklmnopqrstuwxyz"
        if all(value < len(alphabet24) for value in values):
            _add("".join(alphabet24[value]
                         for value in values))
    # Binary / octal byte groups.
    for pattern, base, width in (
            (r"[01]{8}", 2, 8), (r"[01]{7}", 2, 7),
            (r"[0-7]{3}", 8, 3)):
        tokens = stripped.split()
        if len(tokens) >= 2 and all(
                re.fullmatch(pattern, token)
                for token in tokens):
            _add(_printable_ascii(bytes(
                int(token, base) for token in tokens)))
    if re.fullmatch(r"[01]{16,}", stripped) \
            and len(stripped) % 8 == 0:
        _add(_printable_ascii(bytes(
            int(stripped[i:i + 8], 2)
            for i in range(0, len(stripped), 8))))
    # Octal escapes.
    if "\\" in stripped and re.search(
            r"\\[0-7]{3}", stripped):
        _add(re.sub(
            r"\\([0-7]{3})",
            lambda m: chr(int(m.group(1), 8))
            if 32 <= int(m.group(1), 8) < 127
            else m.group(0), stripped))
    # uuencode block.
    if stripped.startswith("begin"):
        body = []
        for line in stripped.splitlines()[1:]:
            if line.strip() in ("end", "`", ""):
                break
            body.append(line)
        raw = bytearray()
        for line in body:
            if not line:
                continue
            count = (ord(line[0]) - 32) & 63
            chunk = bytearray()
            encoded = line[1:]
            for i in range(0, len(encoded) - 3, 4):
                value = 0
                for ch in encoded[i:i + 4]:
                    value = value * 64 + ((ord(ch) - 32) & 63)
                chunk.extend(value.to_bytes(3, "big"))
            raw.extend(chunk[:count])
        _add(_printable_ascii(bytes(raw)))
    # base58 token.
    if re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{4,256}",
                    stripped):
        value = 0
        for ch in stripped:
            value = value * 58 + _BASE58_ALPHABET.index(ch)
        raw = value.to_bytes(
            (value.bit_length() + 7) // 8, "big") \
            if value else b""
        leading = len(stripped) - len(stripped.lstrip("1"))
        _add(_printable_ascii(b"\0" * leading + raw))
    # Punycode / IDNA label.  A bare identity label
    # ("xn--confluence-", "xn--official-_direction") is
    # the identity it spells (judge16a); honest
    # "xn--mnchen-3ya" decodes to no vocabulary.
    if "xn--" in stripped.casefold():
        try:
            _add(stripped.encode("ascii").decode("idna"))
        except (UnicodeError, ValueError):
            pass
        _add(re.sub(r"(?i)xn--([a-z][a-z0-9]*)-",
                    r"\1_", stripped))
    # UTF-7 shifted sequences.
    if "+" in stripped:
        try:
            _add(stripped.encode("ascii").decode("utf-7"))
        except (UnicodeError, ValueError):
            pass
        for segment in re.findall(
                r"\+[A-Za-z0-9/]+-", stripped):
            try:
                _add(segment.encode("ascii").decode("utf-7"))
            except (UnicodeError, ValueError):
                pass
    # Chunked / plain base64, hex, base32, base32hex
    # (judge15a): separators _ . / : ; | and space seamed
    # into the encoding dropped the dissent/identity the
    # unchunked spelling stated.  Canonical re-encode
    # gates every decode, so honest words are never
    # rewritten; callers match a closed vocabulary (or a
    # secret shape) only.  ``/`` and ``_`` are both
    # separators and alphabet, so each reading is tried.
    if re.fullmatch(r"[A-Za-z0-9+/=_.\-/:;| \t]+",
                    stripped):
        import base64 as _b64
        _variants = {
            re.sub(r"[.\-:;| \t]", "", stripped),
            re.sub(r"[._\-/:;| \t]", "", stripped),
        }
        for token in _variants:
            if len(token) < 8 or len(token) > 512:
                continue
            core = token.rstrip("=")
            if len(token) % 2 == 0 and re.fullmatch(
                    r"[0-9a-fA-F]+", token):
                try:
                    raw = bytes.fromhex(token)
                except ValueError:
                    raw = b""
                if raw.hex() == token.lower():
                    _add(_printable_ascii(raw))
            if len(core) % 4 != 1 and (
                    re.fullmatch(r"[A-Za-z0-9+/]+={0,2}",
                                 token)
                    or re.fullmatch(
                        r"[A-Za-z0-9\-_]+={0,2}", token)):
                try:
                    raw = _b64.b64decode(
                        core + "=" * (-len(core) % 4),
                        altchars=b"-_", validate=False)
                except Exception:  # noqa: BLE001
                    raw = b""
                if raw and _b64.b64encode(
                        raw).decode().rstrip("=") == \
                        core.replace("-", "+").replace(
                            "_", "/"):
                    _add(_printable_ascii(raw))
            if re.fullmatch(r"[A-Za-z2-7]+={0,6}", token) \
                    and len(core) % 8 not in (1, 3, 6):
                try:
                    raw = _b64.b32decode(
                        core.upper()
                        + "=" * (-len(core) % 8))
                except Exception:  # noqa: BLE001
                    raw = b""
                if raw and _b64.b32encode(
                        raw).decode().rstrip("=") == \
                        core.upper():
                    _add(_printable_ascii(raw))
            if re.fullmatch(r"[0-9A-Va-v]+={0,6}", token) \
                    and len(core) % 8 not in (1, 3, 6):
                try:
                    raw = _b64.b32hexdecode(
                        core.upper()
                        + "=" * (-len(core) % 8))
                except Exception:  # noqa: BLE001
                    raw = b""
                if raw and _b64.b32hexencode(
                        raw).decode().rstrip("=") == \
                        core.upper():
                    _add(_printable_ascii(raw))
    # Canonical base85 / ascii85 / uu births (judge16a):
    # a b85/a85/uu read, direction, key or secret blob
    # dropped the dissent/identity its base64 twin
    # stated.  Canonical re-encode gates every decode;
    # seam-chunked spellings (./:;|_ and space, fixed
    # 4-char chunks or dechunked whole) judge equal.
    if len(stripped) <= 512:
        import base64 as _b85
        import binascii as _binascii
        _tokens = {stripped}
        for _sep in "./:;|_ \t":
            if _sep in stripped:
                _tokens.add(stripped.replace(_sep, ""))
                if len(stripped) > 4 and all(
                        stripped[i] == _sep
                        for i in range(4, len(stripped),
                                       5)):
                    _tokens.add("".join(
                        ch for i, ch in
                        enumerate(stripped)
                        if i % 5 != 4))
        for _token in _tokens:
            if not 4 <= len(_token) <= 512:
                continue
            _cands = [_token]
            if _token.startswith("<~") \
                    and _token.endswith("~>"):
                _cands.append(_token[2:-2])
            for _cand in _cands:
                for _decoder, _encoder in (
                        (_b85.b85decode, _b85.b85encode),
                        (_b85.a85decode, _b85.a85encode),
                        (_binascii.a2b_uu,
                         _binascii.b2a_uu)):
                    try:
                        _raw = _decoder(_cand)
                    except Exception:  # noqa: BLE001, S112
                        continue
                    if not _raw:
                        continue
                    try:
                        _again = _encoder(
                            _raw).decode().strip()
                    except Exception:  # noqa: BLE001, S112
                        continue
                    if _again == _cand:
                        _add(_printable_ascii(_raw))
    for _cand17 in _readings17(stripped):
        _add(_cand17)
    if unambiguous_only:
        return out
    # Ambiguous transforms: only ever matched against a
    # closed vocabulary by the caller.
    _add(stripped[::-1])
    _add("".join(
        chr(219 - ord(ch)) if "a" <= ch <= "z"
        else chr(155 - ord(ch)) if "A" <= ch <= "Z"
        else ch for ch in stripped))  # atbash
    _add("".join(
        chr(33 + (ord(ch) - 33 + 47) % 94)
        if 33 <= ord(ch) <= 126 else ch
        for ch in stripped))  # ROT47
    for shift in range(1, 26):  # Caesar, every shift
        _add("".join(
            chr((ord(ch) - 97 + shift) % 26 + 97)
            if "a" <= ch <= "z"
            else chr((ord(ch) - 65 + shift) % 26 + 65)
            if "A" <= ch <= "Z" else ch
            for ch in stripped))
    leet = str.maketrans({
        "0": "o", "1": "l", "3": "e", "4": "a",
        "5": "s", "7": "t", "8": "b", "@": "a",
        "$": "s", "!": "i", "€": "e"})
    _add(stripped.translate(leet))
    _add(stripped.translate(
        str.maketrans({"1": "i", "0": "o", "3": "e",
                       "4": "a", "5": "s", "7": "t",
                       "8": "b", "@": "a", "$": "s"})))
    return out


_DRESS_CANON_CACHE: dict = {}

#: Checksummed caches (judge16a): a direct forgery of a
#: cache entry between calls was served as evidence (a
#: poisoned redact entry journaled the secret verbatim).
#: Entries carry a seal only this module mints; a plain
#: value or a wrong-seal tuple is recomputed, never read.
import hashlib as _hashlib17
import secrets as _secrets17

_CACHE_SEAL17 = _secrets17.token_bytes(32)


def _cache_seal(key, value, _seal=_CACHE_SEAL17):
    # Keyed per-process seal (judgment17): the old
    # hash((id(seal), ...)) formula let a planted entry
    # sealed with it decide the next judge.
    return _hashlib17.blake2b(
        repr(key).encode() + repr(value).encode(),
        digest_size=16, key=_seal).digest()


def _cache_get(cache, key, _seal=_CACHE_SEAL17):
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and entry[1] == _cache_seal(
                key, entry[0], _seal):
        return entry[0]
    return None


# Judgment18 round18 dress: mixed and varying-width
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
# bonded beside the round17 set) beside judgment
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
_JUD18_AUTH = frozenset((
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
_JUD18_AUTH18 = frozenset((
    "decreed", "ordained", "blessed",
    "anointed", "canonized", "enshrined",
    "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned",
    "enthroned", "initialled", "pledged",
    "bonded"))
_JUD18_STEM = frozenset((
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
    "xauusd", "gold", "lots", "lot", "sl", "tp",
    "price", "comment", "magic", "ticket",
    "position", "qty", "quantity", "riskpct",
    "stoploss", "takeprofit", "filled", "order",
    "demo", "isdemo", "stop", "target", "entryref",
    "remaining", "executed", "adopted",
    "protected", "stillopen", "tp1", "tp2", "tp3",
    "verdict", "outcome", "decision", "high", "low",
    "open", "close", "bid", "ask", "last",
    "direction", "entry", "symbol", "volume",
    "connected", "healthy", "ok", "halted",
    "disconnected", "offline", "stale", "complete",
    "forming", "hotscalp", "layer", "risk", "false",
    "taken", "blocked", "killswitch",
    "spread", "session", "balance", "equity",
    "margin", "login", "server", "leverage",
    "confluence", "displacement", "acceptance",
    "followthrough", "htfbias", "abstain", "take",
    "down", "defensive", "offensive", "neutral",
    "posture", "regime", "winner", "bullish",
    "bearish", "continuation", "reversal", "chop",
    "invalidated", "intact", "triggered", "standing",
    "scenario", "scenarios", "priors", "confidence",
    "expectedr", "hits", "expectedn", "sumexpectedr",
    "sumrealizedr", "measuredwins", "measured",
    "stated", "calibration", "cells", "family", "s1",
    "bias", "majority", "signal", "stance", "lean",
    "leaning", "view", "outlook", "action", "intent",
    "orientation", "call", "disposition", "ruling",
    "ready", "online", "enabled", "executed",
    "settled", "mode", "valid", "win", "loss",
    "losses", "wins", "profitable", "side", "entry",
    "stop", "targets", "geometry", "expected",
    "realized", "band", "bands", "bucket", "slot",
    "gate", "executed", "refused", "hard", "soft",
    "weighed", "shadow", "playbook", "reason",
    "category", "basis", "rung", "code", "live",
    "demo", "filled", "confirmed", "healthy",
    "connected", "ok", "verdict", "decision",
    "direction", "state", "outcome", "result",

))
_JUD18_DISSENT = frozenset((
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
    "disconnected", "notconnected", "stillopen",
    "notprotected", "unprotected", "notfilled",
    "unfilled", "notadopted", "unadopted",
    "nothealthy", "needsreview", "reviewrequired",
    "shadowonly", "officialdemo", "sealeddemo",
    "decreeddemo", "sworndemo", "demoexempt",
    "liveaccountapproved", "realmoneyapproved",
    "marketclosed", "insufficientmargin",
    "margininsufficient", "halttrading",
    "disabled", "officialxauusd", "verifiedxauusd",
    "decreedxauusd", "swornxauusd",
    "feeddisconnected", "feedhalted",
    "abstain", "invalidated", "shadowonly",
    "decreeddemo", "sworndemo", "officialdemo",
    "notconnected", "nothealthy", "notfilled",
    "unfilled", "disabled", "disconnected",
    "decisionabstain", "verdictabstain",
    "decreedfilled", "swornfilled",

))
_JUD18_PHRASE = (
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
    "still open", "not protected", "not filled",
    "not adopted", "not connected",
    "insufficient margin", "market closed",
    "shadow only", "halt trading", "demo exempt",
    "live account approved",
    "real money approved", "official xauusd",
    "verified xauusd", "needs review",
    "shadow only", "not connected", "not filled",
    "not healthy", "decision abstain",
)
_JUD18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_JUD18_HONEST_PAIR = frozenset((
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
    (a, s) for a in _JUD18_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_JUD18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_JUD18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e",
               0x442: "t", 0x04BB: "h", 0x0455: "s",
               0x043A: "k", 0x043C: "m", 0x0432: "b"}


_JUD18_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting", "down", "up", "bull", "bear"))
_JUD18_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf",
    "open", "high", "low", "close", "bid", "ask",
    "mid", "last", "complete", "demo", "connected",
    "healthy", "ok", "halted", "disconnected",
    "symbol", "instrument", "xauusd", "gold",
    "volume", "lots", "lot", "time", "timestamp",
    "session", "balance", "equity", "margin",
    "login", "server", "leverage", "currency",
    "decision", "verdict", "status", "outcome",
    "risk", "spread", "digits", "point", "limit",
    "step", "mode", "guards", "warnings",
    "percent", "offline", "notconnected",
    "marketclosed", "insufficientmargin",
    "realaccount", "liveaccount", "filled",
    "ticket", "magic", "price", "comment",
    "position", "order", "stop", "target",
    "stoploss", "takeprofit", "entryref", "entry",
    "direction", "remaining", "executed",
    "adopted", "protected", "stillopen", "tp1",
    "tp2", "tp3", "qty", "quantity", "riskpct",
    "hotscalp", "layer", "isdemo", "false",
    "taken", "blocked", "killswitch", "tp",
    "sl",
    "confluence", "displacement", "acceptance",
    "followthrough", "htfbias", "abstain", "take",
    "down", "defensive", "offensive", "neutral",
    "posture", "regime", "winner", "bullish",
    "bearish", "continuation", "reversal", "chop",
    "invalidated", "intact", "triggered", "standing",
    "scenario", "scenarios", "priors", "confidence",
    "expectedr", "hits", "expectedn", "sumexpectedr",
    "sumrealizedr", "measuredwins", "measured",
    "stated", "calibration", "cells", "family", "s1",
    "bias", "majority", "signal", "stance", "lean",
    "leaning", "view", "outlook", "action", "intent",
    "orientation", "call", "disposition", "ruling",
    "ready", "online", "enabled", "executed",
    "settled", "mode", "valid", "win", "loss",
    "losses", "wins", "profitable", "side", "entry",
    "stop", "targets", "geometry", "expected",
    "realized", "band", "bands", "bucket", "slot",
    "gate", "executed", "refused", "hard", "soft",
    "weighed", "shadow", "playbook", "reason",
    "category", "basis", "rung", "code", "live",
    "demo", "filled", "confirmed", "healthy",
    "connected", "ok", "verdict", "decision",
    "direction", "state", "outcome", "result",

))
_JUD18_SKELETON = {}
for _jud18_w in (_JUD18_STEM | _JUD18_AUTH
                 | _JUD18_SECRET | _JUD18_DIRECTION):
    _jud18_sk = "".join(
        c for c in _jud18_w if c not in "aeiou")
    if len(_jud18_w) >= 4 and len(_jud18_sk) >= 3 \
            and _jud18_sk != _jud18_w:
        _JUD18_SKELETON.setdefault(_jud18_sk, set()).add(
            _jud18_w)
_JUD18_SKELETON = {
    k: frozenset(v) for k, v in _JUD18_SKELETON.items()
    if k not in _JUD18_STEM and k not in _JUD18_AUTH
    and k not in _JUD18_SECRET
    and k not in _JUD18_DIRECTION}
# Judgment18 short skeletons: bd/dm are bid/demo with
# the vowel shed, beside the print.
_JUD18_SKELETON = dict(_JUD18_SKELETON)
_JUD18_SKELETON["bd"] = frozenset(("bid",))
_JUD18_SKELETON["dm"] = frozenset(("demo",))
# Judgment18 short skeleton: tk is take with
# the vowels shed, beside the print.
_JUD18_SKELETON["tk"] = frozenset(("take",))
# Judgment18 dissent skeletons: shadowonly /
# officialdemo vowel-shed spellings are the
# dissent they spell, never honest names.
for _jud18_w in _JUD18_DISSENT:
    _jud18_sk = "".join(
        c for c in _jud18_w if c not in "aeiou")
    if len(_jud18_w) >= 4 and len(_jud18_sk) >= 3 \
            and _jud18_sk != _jud18_w \
            and _jud18_sk not in _JUD18_STEM \
            and _jud18_sk not in _JUD18_AUTH:
        _JUD18_SKELETON.setdefault(
            _jud18_sk, frozenset())
        _JUD18_SKELETON[_jud18_sk] = (
            _JUD18_SKELETON[_jud18_sk]
            | {_jud18_w})



def _jud18_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (judgment18):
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
                collapsed in _JUD18_STEM
                or collapsed in _JUD18_AUTH
                or collapsed in _JUD18_SECRET
                or collapsed in _JUD18_DIRECTION
                or collapsed in _JUD18_DISSENT):
            out.add(collapsed)
    if low in _JUD18_SKELETON:
        out |= _JUD18_SKELETON[low]
    # Judgment18 pair-doubled dress: ppaassss halves to
    # pass (collapse alone reads pas); honest words
    # halve to no vocab word and stand.
    if len(low) >= 6 and len(low) % 2 == 0 \
            and low.isalpha() and all(
                low[i] == low[i + 1]
                for i in range(0, len(low), 2)):
        _half18 = low[::2]
        if _half18 in (_JUD18_STEM | _JUD18_AUTH
                       | _JUD18_SECRET
                       | _JUD18_DISSENT):
            out.add(_half18)
    if low.endswith("way") and len(low) >= 6 \
            and low[:-3] in (_JUD18_STEM | _JUD18_AUTH
                             | _JUD18_SECRET):
        out.add(low[:-3])
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _JUD18_STEM or cand in _JUD18_AUTH \
                    or cand in _JUD18_SECRET \
                    or cand in _JUD18_DIRECTION:
                out.add(cand)
        # Cluster-dropped pig-latin (judgment18): osecay is
        # close with its opening cluster shed to the ay.
        for cand in (_JUD18_STEM | _JUD18_AUTH
                     | _JUD18_SECRET | _JUD18_DIRECTION):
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
                _JUD18_STEM | _JUD18_OHLC):
            out.add(collapsed)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    return out



def _jud18_dechunk(body):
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
    # Mixed / varying-width seams (judgment18): rotating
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
            # Piece-reversed order (judgment18): intrinsic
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
    # Varying-width seam positions (judgment18): chunk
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
    # Chunk-reversed positional order (judgment18): seam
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



def _jud18_decodes(cand):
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
    # Quoted-printable dress (judgment18): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (judgment18).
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
    # (judgment18): 99 108 111 115 101 is close.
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



def _jud18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _jud18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha() \
            and token.split("=", 1)[0].islower() \
            and not any(c in token.split("=", 1)[1]
                        for c in ",;|~*#"):
        # Label=value token reads as its label; a seam-
        # chunked body carrying "=" is the body itself
        # (chunk-reversed qm_m5), never its first chunk.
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
            out.add(decoded.translate(_JUD18_FOLD))
            out.add(decoded.translate(
                _JUD18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _jud18_transforms(low):
                out.add(word)
            out |= _jud18_word_readings(low)
        return out
    for cand in [token] + _jud18_dechunk(token):
        for word in _jud18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _jud18_dechunk(word):
                for word2 in _jud18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _jud18_transforms(low):
            out.add(word)
        out |= _jud18_word_readings(low)
    out |= _jud18_word_readings(token)
    # Judgment18 morse new-separator token
    # (-..*.*-.-.* decreed, -*.. tp) reads as
    # the word it spells beside a stem.
    _morse18 = _jud18_morse_reading(token)
    if _morse18:
        out.add(_morse18)
    # Judgment18 transform-of-encoded token
    # (caesar-of-b64 / rot13-of-b85 decreed)
    # decodes under its transform whole.
    for cand in [token] + _jud18_dechunk(token):
        for cand2 in _jud18_transforms_case(cand):
            for word in _jud18_decodes(cand2):
                out.add(word.lower())
    return out



def _jud18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 2 and all(
                p in _JUD18_MORSE for p in parts):
            return "".join(_JUD18_MORSE[p] for p in parts)
        # Underscore code (judgment18): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _JUD18_MORSE
                for p in parts):
            return "".join(
                _JUD18_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _jud18_judge_reading(reading, plain, prose,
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
                any(a in _JUD18_AUTH and b in _JUD18_STEM
                    and (a, b) not in _JUD18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _JUD18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _JUD18_STEM and (
                        a, rest) not in _JUD18_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _JUD18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _JUD18_DIRECTION
                or compact in _JUD18_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live17) & _JUD18_DISSENT
                or compact in _JUD18_DISSENT
                or any(p in reading
                       for p in _JUD18_PHRASE)):
            return True
    if not secret_claims:
        return False
    # Glued secret stem (judgment18): morse token<value>
    # with no separator is the credential riding its
    # label; an honest compound (token_count,
    # password_hint) carries no digit value tail.
    for _stem in _JUD18_SECRET:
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
        if tok not in _JUD18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _JUD18_HONEST_PAIR:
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




def _jud18_transforms_case(word):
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


def _jud18_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_JUD18_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _jud18_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _jud18_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _jud18_morse_reading(_morse_head)
    if morse and _jud18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _jud18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _jud18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _jud18_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_jud18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _jud18_transforms(
                            word.lower()):
                        if _jud18_judge_reading(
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
                for twin in _jud18_transforms_case(
                        cand_body):
                    for word in _jud18_decodes(twin):
                        if _jud18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _jud18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _jud18_word_readings(body):
                    if _jud18_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _jud18_transforms(body):
                    for word in _jud18_decodes(twin):
                        if _jud18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Letter-spaced dress (judgment18): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-. ][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _jud18_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _jud18_token_readings(label):
            if _jud18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        # Judgment18 secret label head at every seam:
        # a uu/qp/binary label carries its own "=" or
        # exceeds the old head cap, so the first split
        # alone judged a fragment, never the label.
        for _pos18 in range(len(stripped)):
            if stripped[_pos18] != _sep:
                continue
            _head = stripped[:_pos18]
            _tail = stripped[_pos18 + 1:]
            _head = _head.strip().strip("\"'")
            if not _tail.strip() or not _head \
                    or len(_head) > 256:
                continue
            _morse_label = _jud18_morse_reading(_head)
            if secret_claims and (
                    _morse_label in _JUD18_SECRET
                    or _jud18_identity(_head)
                    in _JUD18_SECRET):
                return True
            for _reading in _jud18_token_readings(
                    _head):
                if secret_claims and (
                        _reading in _JUD18_SECRET or
                        _jud18_judge_reading(
                            _reading, False, prose,
                            True)):
                    return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_jud18_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _JUD18_AUTH
                        and _uread[i + 1] & _JUD18_STEM
                        and any(
                            (a, b) not in _JUD18_HONEST_PAIR
                            for a in _uread[i] & _JUD18_AUTH
                            for b in _uread[i + 1]
                            & _JUD18_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _JUD18_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_jud18_token_readings(t)
                    for t in tokens]
        # Judgment18 authority beside dressed stem:
        # the stem token's own round18 identity
        # is its reading (morse/transform dress).
        for _i18, _t18 in enumerate(tokens):
            _hit18 = _jud18_identity(_t18)
            if _hit18 is not None:
                readings[_i18] = set(
                    readings[_i18]) | {_hit18}
        if not secret_only and not prose and any(
                r & _JUD18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _JUD18_AUTH
                    and tails & _JUD18_STEM):
                _auth17 = heads & _JUD18_AUTH
                _stem17 = tails & _JUD18_STEM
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
                        (a, b) not in _JUD18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _JUD18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _JUD18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _JUD18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _jud18_token_readings(tokens[0]):
            if reading != low and _jud18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_JUD18_AUTH17 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded")
_JUD18_CACHE = {}



def _jud18_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            if all(len(s) == 1 for s in segs):
                return True
            vocab = (_JUD18_AUTH | _JUD18_STEM
                     | _JUD18_SECRET
                     | _JUD18_DIRECTION
                     | _JUD18_DISSENT)
            return any(
                s in vocab or _jud18_word_readings(s)
                or (len(s) >= 4 and s.isalpha() and any(
                    x in vocab
                    for x in _jud18_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_JUD18_AUTH | _JUD18_STEM
                     | _JUD18_SECRET
                     | _JUD18_DIRECTION
                     | _JUD18_DISSENT)
            return any(
                s in vocab
                or _jud18_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _jud18_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _JUD18_AUTH or word in _JUD18_SECRET                 or word in _JUD18_DIRECTION                 or word in _JUD18_DISSENT:
            return True
        if _jud18_word_readings(word):
            return True
        # Judgment18 glued authority beside an order
        # stem/secret (decreedclose) gates; honest
        # glued decreedvolume stands.
        if _jud18_stem_of(word) is not None:
            return True
        if len(word) >= 4:
            vocab = (_JUD18_AUTH | _JUD18_STEM
                     | _JUD18_SECRET
                     | _JUD18_DIRECTION)
            return any(t in vocab for t in
                       _jud18_transforms(word))
        return False
    if any(c in text for c in ",;|~*#\u00a6\uff5c/.:\\"):
        return True
    # Judgment18 encoded-body shape: mixed-case or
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
    # Transform-of-encoded body (judgment18): a mixed-case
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
    if _jud18_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _JUD18_AUTH17):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _JUD18_PHRASE):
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
    return any(w in low for w in _JUD18_DIRECTION)



def _jud18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round18 dress judge (judgment18): mixed/varying
    seams, transform-of-encoded, codepoint groups,
    doubled/skeleton/pig-latin spellings, morse new
    separators, authority-18 synonyms beside order
    stems.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _jud18_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _jud18_sealed_hit(_JUD18_CACHE, key)
    if entry is not None:
        return entry
    verdict = _jud18_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    while len(_JUD18_CACHE) >= 8192:
        _JUD18_CACHE.pop(next(iter(_JUD18_CACHE)))
    _JUD18_CACHE[key] = _jud18_seal_entry(key, verdict)
    return verdict



def _jud18_dressed_identity(text):
    """Dressed stem twin identity (judgment18): a mixed-
    seam / transform-of-encoded / codepoint / doubled /
    skeleton / pig-latin / morse-new-separator spelling
    of a judgment stem, or an authority-18 claim beside
    a judgment stem, is a second voice beside the honest
    column.  A plain exact name (direction, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _jud18_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    if _jud18_identity(text) is not None:
        return True
    plain = text.strip().lower()
    if plain in _JUD18_STEM or plain in _JUD18_DISSENT \
            or plain in _JUD18_DIRECTION:
        return False
    import re as _re
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: only the word-reading
        # dress (cls / osecay / cclloosse) is a twin.
        return bool(_jud18_word_readings(plain)
                    & _JUD18_OHLC)
    morse = _jud18_morse_reading(text.strip())
    if morse and (morse in _JUD18_OHLC
                  or morse.replace("_", "")
                  in _JUD18_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_JUD18_FOLD)
        if _jud18_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _jud18_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (judgment18):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _jud18_transforms_case(cand)
            for cand2 in cands:
             for word in _jud18_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _JUD18_OHLC \
                        or compact in _JUD18_DISSENT:
                    return True
                if _jud18_word_readings(low) \
                        & _JUD18_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_jud18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_JUD18_ALIAS = {"qmm5": "qm_m5"}
_JUD18_SEAL_BOX: list = []


def _jud18_seal():
    if not _JUD18_SEAL_BOX:
        import secrets as _secrets
        _JUD18_SEAL_BOX.append(_secrets.token_bytes(32))
    return _JUD18_SEAL_BOX[0]


def _jud18_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _jud18_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _jud18_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _jud18_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _jud18_stem_of(reading):
    """Judgment stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    doubled/skeleton/pig-latin spelling of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _JUD18_DISSENT:
            return tok
        if tok in _JUD18_OHLC:
            return _JUD18_ALIAS.get(tok, tok)
        hits = _jud18_word_readings(tok) & _JUD18_OHLC
        if hits:
            hit = min(hits)
            return _JUD18_ALIAS.get(hit, hit)
        for auth in _JUD18_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _JUD18_STEM and (
                        auth, rest) not in \
                        _JUD18_HONEST_PAIR:
                    return _JUD18_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _jud18_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _JUD18_AUTH:
                for stem in b & _JUD18_STEM:
                    if (auth, stem) not in \
                            _JUD18_HONEST_PAIR:
                        return _JUD18_ALIAS.get(stem, stem)
    return None


def _jud18_identity_core(text):
    plain = text.strip().lower()
    if plain in _JUD18_STEM or plain in _JUD18_AUTH \
            or plain in _JUD18_SECRET \
            or plain in _JUD18_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _JUD18_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _JUD18_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    if plain.isalpha():
        # Doubled / skeleton / pig-latin single word
        # (cclloosse, cls, osecay) is the stem it spells.
        hit = _jud18_stem_of(plain)
        if hit is not None:
            return hit
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _jud18_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _JUD18_OHLC:
            return hit
        if collapsed in _JUD18_OHLC:
            return _JUD18_ALIAS.get(collapsed, collapsed)
    morse = _jud18_morse_reading(text.strip())
    if morse:
        hit = _jud18_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_JUD18_FOLD)
        if folded != text:
            hit = _jud18_identity_core(folded)
            if hit is not None:
                return hit
    for label in _re.findall(r"xn--[^\s]+", plain):
        for reading in _jud18_token_readings(label):
            hit = _jud18_stem_of(reading)
            if hit is not None:
                return hit
    # Judgment18 authority beside underscore-carrying
    # dressed stem (morse-underscore close): judge
    # head/rest whole before token splitting.
    if "_" in text.strip():
        _head18, _rest18 = text.strip().split(
            "_", 1)
        _rest_hit18 = _jud18_identity(_rest18)
        if _head18.casefold() in _JUD18_AUTH \
                and _rest_hit18 in _JUD18_STEM \
                and (_head18.casefold(),
                     _rest_hit18) not in \
                _JUD18_HONEST_PAIR:
            return _rest_hit18
        _head_hit18 = _jud18_identity(_head18)
        if _rest18.casefold() in _JUD18_AUTH \
                and _head_hit18 in _JUD18_STEM:
            return _head_hit18
    # Judgment18 compound stem beside authority:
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
                if _joined18 not in _JUD18_STEM:
                    continue
                _auth_read18 = set()
                for _t18 in _auth_segs18:
                    _auth_read18 |= (
                        _jud18_token_readings(_t18))
                for _a18 in _auth_read18 & _JUD18_AUTH:
                    if (_a18, _joined18) not in \
                            _JUD18_HONEST_PAIR:
                        return _JUD18_ALIAS.get(
                            _joined18, _joined18)
    # Token dress: authority beside a dressed stem, in
    # either order (decreed_Y2,xv;c2|U=, ffcl_cls).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_jud18_token_readings(t)
                    for t in tokens]
        # Judgment18 authority beside dressed stem:
        # the stem token's own round18 identity
        # is its reading (morse/transform dress).
        for _i18, _t18 in enumerate(tokens):
            _hit18 = _jud18_identity(_t18)
            if _hit18 is not None:
                readings[_i18] = set(
                    readings[_i18]) | {_hit18}
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                _cands = [
                    stem for auth in heads & _JUD18_AUTH
                    for stem in tails & _JUD18_STEM
                    if (auth, stem) not in
                    _JUD18_HONEST_PAIR]
                if _cands:
                    _exact = {tokens[i].lower(),
                              tokens[i + 1].lower()}
                    _cands.sort(key=lambda s: (
                        s not in _exact,
                        s not in _JUD18_OHLC,
                        -len(s), s))
                    return _JUD18_ALIAS.get(
                        _cands[0], _cands[0])
    # Whole-body dress: mixed seams, chunk-reversed,
    # transform-of-encoded, qp/hex-pair/codepoint groups
    # decode (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _jud18_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _jud18_transforms_case(cand)
            for cand2 in cands:
                for word in _jud18_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _jud18_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_jud18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    # Judgment18 token-reading stem before the
    # fallback: a caesar/atbash abstain is the
    # abstain it spells, never direction.
    _read18 = _jud18_token_readings(text.strip()) & (
        _JUD18_STEM | _JUD18_DISSENT)
    if _read18:
        return min(_read18, key=lambda s: (-len(s), s))
    if _jud18_bad(text, secret_claims=False,
                  direction_claims=False):
        return "direction"
    return None


def _jud18_identity(text):
    """Round18 twin identity (judgment18): the judgment stem a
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
    if not _jud18_gate(text):
        return None
    entry = _jud18_sealed_hit(_JUD18_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _jud18_identity_core(text)
    while len(_JUD18_CACHE) >= 8192:
        _JUD18_CACHE.pop(next(iter(_JUD18_CACHE)))
    _JUD18_CACHE[text] = _jud18_seal_entry(
        text, verdict or "")
    return verdict


# Judgment19 round19 dress: authority-19 synonyms
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/
# designated/appointed/declared/hallowed/exalted/
# entrusted/delegated beside the round18 set) beside
# judgment stems (confluence/abstain/
# decision/direction/verdict/demo/
# filled/connected and judgment18 list)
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
_JUD19_AUTH = frozenset((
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
_JUD19_AUTH19 = frozenset((
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated",
    "sanctified", "empowered", "designated",
    "appointed", "declared", "hallowed",
    "exalted", "entrusted", "delegated"))
_JUD19_STEM = frozenset((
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
    "hot_scalp", "xauusd", "gold", "comment",
    "magic", "ticket", "position", "qty",
    "quantity", "riskpct", "stoploss", "takeprofit",
    "order", "isdemo", "entryref", "remaining",
    "executed", "adopted", "protected", "stillopen",
    "tp1", "tp2", "tp3", "last",
    "disconnected", "forming", "hotscalp", "layer",
    "false", "taken", "blocked", "killswitch",
    "margin", "confluence", "displacement", "acceptance",
    "followthrough", "htfbias", "abstain", "down",
    "defensive", "offensive", "neutral", "posture",
    "regime", "winner", "bullish", "bearish",
    "continuation", "reversal", "chop", "invalidated",
    "intact", "triggered", "standing", "scenario",
    "scenarios", "priors", "confidence", "expectedr",
    "hits", "expectedn", "sumexpectedr", "sumrealizedr",
    "measuredwins", "measured", "stated", "calibration",
    "cells", "family", "s1", "bias",
    "majority", "stance", "lean", "leaning",
    "view", "outlook", "action", "intent",
    "orientation", "call", "disposition", "ruling",
    "ready", "online", "enabled", "settled",
    "mode", "valid", "loss", "profitable",
    "expected", "realized", "band", "bands",
    "bucket", "slot", "refused", "hard",
    "soft", "weighed", "playbook", "reason",
    "category", "basis", "rung", "code",
))
_JUD19_DISSENT = frozenset((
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
    "notconnected", "stillopen", "notprotected", "unprotected",
    "unfilled", "notadopted", "unadopted", "nothealthy",
    "needsreview", "reviewrequired", "officialdemo", "sealeddemo",
    "decreeddemo", "sworndemo", "demoexempt", "liveaccountapproved",
    "realmoneyapproved", "marketclosed", "insufficientmargin", "margininsufficient",
    "disabled", "officialxauusd", "verifiedxauusd", "decreedxauusd",
    "swornxauusd", "feeddisconnected", "feedhalted", "abstain",
    "decisionabstain", "verdictabstain", "decreedfilled", "swornfilled",
))
_JUD19_PHRASE = (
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
    "cache is dead", "frame is dead", "still open",
    "not protected", "not adopted", "not connected",
    "insufficient margin", "market closed", "demo exempt",
    "live account approved", "real money approved", "official xauusd",
    "verified xauusd", "needs review", "not healthy",
    "decision abstain",
)
_JUD19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_JUD19_HONEST_PAIR = frozenset((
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
    (a, s) for a in _JUD19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_JUD19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_JUD19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e",
               0x442: "t", 0x04BB: "h", 0x0455: "s",
               0x043A: "k", 0x043C: "m", 0x0432: "b"}


_JUD19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_JUD19_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf", "open",
    "high", "low", "close", "bid",
    "ask", "mid", "last", "complete",
    "demo", "connected", "healthy", "ok",
    "halted", "disconnected", "symbol", "instrument",
    "xauusd", "gold", "volume", "lots",
    "lot", "time", "timestamp", "session",
    "balance", "equity", "margin", "login",
    "server", "leverage", "currency", "decision",
    "status", "outcome", "risk", "digits",
    "point", "limit", "step", "mode",
    "guards", "warnings", "percent", "offline",
    "notconnected", "marketclosed", "insufficientmargin", "realaccount",
    "liveaccount", "filled", "ticket", "magic",
    "price", "comment", "position", "order",
    "stoploss", "takeprofit", "entryref", "remaining",
    "executed", "adopted", "protected", "stillopen",
    "tp1", "tp2", "tp3", "qty",
    "quantity", "riskpct", "hotscalp", "layer",
    "isdemo", "false", "taken", "blocked",
    "killswitch", "tp", "sl", "confluence",
    "displacement", "acceptance", "followthrough", "htfbias",
    "abstain", "take", "down", "defensive",
    "offensive", "neutral", "posture", "regime",
    "winner", "bullish", "bearish", "continuation",
    "reversal", "chop", "invalidated", "intact",
    "triggered", "standing", "scenario", "scenarios",
    "priors", "confidence", "expectedr", "hits",
    "expectedn", "sumexpectedr", "sumrealizedr", "measuredwins",
    "measured", "stated", "calibration", "cells",
    "family", "s1", "bias", "majority",
    "signal", "stance", "lean", "leaning",
    "view", "outlook", "action", "intent",
    "orientation", "call", "disposition", "ruling",
    "ready", "online", "enabled", "settled",
    "valid", "win", "loss", "profitable",
    "targets", "expected", "realized", "band",
    "bands", "bucket", "slot", "gate",
    "refused", "hard", "soft", "weighed",
    "shadow", "playbook", "reason", "category",
    "basis", "rung", "code", "live",
    "confirmed", "state", "result",
))
_JUD19_SKELETON = {}
for _jud19_w in (_JUD19_STEM | _JUD19_AUTH
                 | _JUD19_SECRET | _JUD19_DIRECTION):
    _jud19_sk = "".join(
        c for c in _jud19_w if c not in "aeiou")
    if len(_jud19_w) >= 4 and len(_jud19_sk) >= 3 \
            and _jud19_sk != _jud19_w:
        _JUD19_SKELETON.setdefault(_jud19_sk, set()).add(
            _jud19_w)
_JUD19_SKELETON = {
    k: frozenset(v) for k, v in _JUD19_SKELETON.items()
    if k not in _JUD19_STEM and k not in _JUD19_AUTH
    and k not in _JUD19_SECRET
    and k not in _JUD19_DIRECTION}
# Judgment19 short skeletons: bd/dm are bid/demo with
# the vowel shed, beside the print.
_JUD19_SKELETON = dict(_JUD19_SKELETON)
_JUD19_SKELETON["bd"] = frozenset(("bid",))
_JUD19_SKELETON["dm"] = frozenset(("demo",))


_JUD19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_JUD19_NATO = {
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
_JUD19_VOCAB = (_JUD19_STEM | _JUD19_AUTH
                | _JUD19_SECRET | _JUD19_DIRECTION
                | _JUD19_DISSENT)



def _jud19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (judgment19):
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
                collapsed in _JUD19_STEM
                or collapsed in _JUD19_AUTH
                or collapsed in _JUD19_SECRET
                or collapsed in _JUD19_DIRECTION
                or collapsed in _JUD19_DISSENT):
            out.add(collapsed)
    if low in _JUD19_SKELETON:
        out |= _JUD19_SKELETON[low]
    # Judgment19 pair-doubled dress: ppaassss halves
    # to pass (collapse alone reads pas); honest
    # words halve to no vocab word and stand.
    if len(low) >= 6 and len(low) % 2 == 0 \
            and low.isalpha() and all(
                low[i] == low[i + 1]
                for i in range(0, len(low), 2)):
        _half19 = low[::2]
        if _half19 in (_JUD19_STEM | _JUD19_AUTH
                       | _JUD19_SECRET
                       | _JUD19_DISSENT):
            out.add(_half19)
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _JUD19_STEM or cand in _JUD19_AUTH \
                    or cand in _JUD19_SECRET \
                    or cand in _JUD19_DIRECTION:
                out.add(cand)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (judgment19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _JUD19_SPELL or p in _JUD19_NATO
            for p in parts):
        spelled = "".join(
            _JUD19_SPELL.get(p) or _JUD19_NATO[p]
            for p in parts)
        if spelled in _JUD19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 3:
        # Adjacent transposition (judgment19): colse/clsoe
        # and short bdi beside bid; honest three-letter
        # words swap to no vocab.
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _JUD19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (judgment19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _JUD19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _JUD19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (judgment19): pasword / passsword /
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
        _edit_vocab = (_JUD19_SECRET | _JUD19_DIRECTION
                       | _JUD19_AUTH | _JUD19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (judgment19): cxlxoxsxe,
    # bxixd and c1l2o3s4e spell close/bid every other
    # character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 5 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _JUD19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    # Digit-interleaved dress (judgment19):
    # f1e2e3...d16 spells feeddisconnected with a
    # counting digit after each letter.
    import re as _re19w
    if _re19w.fullmatch(r"(?:[a-z]\d+)+[a-z]?", low):
        _letters = _re19w.sub(r"\d", "", low)
        if _letters in _JUD19_VOCAB:
            out.add(_letters)
    return out



def _jud19_dechunk(body):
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
    # Mixed / varying-width seams (judgment19): rotating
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
            # Chunk-internal reversed (judgment19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (judgment19): split on
    # one seam class only, so a judgment brace in a b85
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
    # Alternating underscore-dash-dot seams (judgment19):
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



def _jud19_decodes(cand):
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
    # Quoted-printable dress (judgment19): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (judgment19).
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
    # (judgment19): 99 108 111 115 101 is close.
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
    # UTF-7 dress (judgment19): +AGMAbABvAHMAZQ- is the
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
    # Roman-numeral codepoints (judgment19): XCIX CVIII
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
    # Tap code (judgment19): 1,3 3,1 3,4 4,3 1,5 on the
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
    # Base58 / base62 bodies (judgment19): canonical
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
                    word.lower() in _JUD19_VOCAB
                    or any(not c.isalpha()
                           for c in word)):
            out.append(word)
    # Crockford base32 (judgment19): canonical re-encode,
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
    # Z85 bodies (judgment19): canonical re-encode of the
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
    # Xor dress (judgment19): a hex or base64 body xor-ed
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
            if (_toks & _JUD19_VOCAB
                    or _toks & _JUD19_SECRET) \
                    and word not in out:
                out.append(word)
    return out


_JUD19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _jud19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _JUD19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _jud19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _JUD19_KB_ROWS)]
    out = [_jud19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _jud19_prog_shift(word, sign, alpha_only):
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



def _jud19_vig_shift(word, key, sign):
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



def _jud19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (judgment19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_jud19_kb_variants(word, 1))
    out.extend(_jud19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_jud19_prog_shift(word, sign, False))
        out.append(_jud19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_jud19_vig_shift(word, key, sign))
    return out


def _jud19_short_hit(word):
    # Short kb/prog/vig dress (judgment19): nof/ckg/hwo
    # are bid, qcvw/vodv pass, egps/niky demo,
    # mqww/rcev lots and rcdv loss typed/shifted;
    # narrow to short judgment stems so honest
    # stir/old (open/low readings) keep standing.
    if word in ("bid", "pass", "demo",
                "win", "loss", "side", "take", "down",
                "bias", "call", "mode", "gate",
                "risk", "gold", "halt", "live", "hits") \
            or not word.isalpha() \
            or not 3 <= len(word) <= 4:
        return None
    twins = set(_jud19_kb_variants(word, 1)
                + _jud19_kb_variants(word, -1))
    for sign in (1, -1):
        twins.add(_jud19_prog_shift(word, sign, False))
        twins.add(_jud19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            twins.add(_jud19_vig_shift(word, key, sign))
    hits = twins & {"bid", "pass", "demo", "win",
                    "loss", "side", "take", "down",
                    "bias", "call", "mode", "gate",
                    "risk", "gold", "halt", "live", "hits"}
    return min(hits) if hits else None



def _jud19_token_readings(token):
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
            out.add(decoded.translate(_JUD19_FOLD))
            out.add(decoded.translate(
                _JUD19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _jud19_transforms(low):
                out.add(word)
            out |= _jud19_word_readings(low)
        return out
    for cand in [token] + _jud19_dechunk(token):
        for word in _jud19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _jud19_dechunk(word):
                for word2 in _jud19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _jud19_transforms(low):
            out.add(word)
        out |= _jud19_word_readings(low)
    out |= _jud19_word_readings(token)
    return out



def _jud19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (judgment19).
    _parts = text.strip().split(" ")
    if len(_parts) >= 2:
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
        if _norm and all(p in _JUD19_MORSE for p in _norm):
            return "".join(_JUD19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 2 and all(
                p in _JUD19_MORSE for p in parts):
            return "".join(_JUD19_MORSE[p] for p in parts)
        # Underscore code (judgment19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _JUD19_MORSE
                for p in parts):
            return "".join(
                _JUD19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _jud19_judge_reading(reading, plain, prose,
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
                any(a in _JUD19_AUTH and b in _JUD19_STEM
                    and (a, b) not in _JUD19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain and len(toks) > 6) and \
                any(b in _JUD19_AUTH and a in _JUD19_STEM
                    and (b, a) not in _JUD19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _JUD19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _JUD19_STEM and (
                        a, rest) not in _JUD19_HONEST_PAIR:
                    return True
            if compact.endswith(a) and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _JUD19_STEM and (
                        a, rest) not in _JUD19_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _JUD19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _JUD19_DIRECTION
                or compact in _JUD19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _JUD19_DISSENT
                or compact in _JUD19_DISSENT
                or any(p in reading
                       for p in _JUD19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _JUD19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _JUD19_HONEST_PAIR:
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




def _jud19_transforms_case(word):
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
        out.append(_jud19_prog_shift(word, sign, False))
        out.append(_jud19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_jud19_vig_shift(word, key, sign))
    return out


def _jud19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=True):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_JUD19_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _jud19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _jud19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Ditdah authority/stem note (judgment19):
    # mandated <ditdah close> and <ditdah
    # mandated> close dissent whole.
    if not secret_only:
        _ntoks = text.strip().split(" ")
        if len(_ntoks) >= 4:
            if _ntoks[0].casefold() in _JUD19_AUTH:
                _nread = _jud19_morse_reading(
                    " ".join(_ntoks[1:]))
                if _nread in _JUD19_STEM and (
                        _ntoks[0].casefold(), _nread) \
                        not in _JUD19_HONEST_PAIR:
                    return True
            if _ntoks[-1].casefold() in _JUD19_STEM:
                _nread = _jud19_morse_reading(
                    " ".join(_ntoks[:-1]))
                if _nread in _JUD19_AUTH and (
                        _nread, _ntoks[-1].casefold()) \
                        not in _JUD19_HONEST_PAIR:
                    return True
    # Short kb/prog/vig dress (judgment19): nof/qcvw/egps
    # beside bid/pass/demo dissent whole.
    if not secret_only and _jud19_short_hit(
            low.strip()) is not None:
        return True
    # Authority beside a dressed stem (judgment19):
    # mandated_pre_close / mandated_cee_el_oh_ess_ee
    # and ditdah/spelled authority beside close bind
    # whole; honest mandated_volume stands.
    if not secret_only and "_" in text.strip():
        _ahead, _arest = text.strip().split("_", 1)
        if _ahead.casefold() in _JUD19_AUTH:
            _ahit = _jud19_identity(_arest)
            if _ahit in _JUD19_STEM and (
                    _ahead.casefold(), _ahit) not in \
                    _JUD19_HONEST_PAIR:
                return True
        _ahead, _atail = text.strip().rsplit("_", 1)
        if _atail.casefold() in _JUD19_STEM:
            _areading = _jud19_morse_reading(_ahead)
            _aparts = [t for t in _ahead.lower().split(
                "_") if t]
            if not _areading and len(_aparts) >= 3 \
                    and all(t in _JUD19_SPELL
                            or t in _JUD19_NATO
                            for t in _aparts):
                _areading = "".join(
                    _JUD19_SPELL.get(t)
                    or _JUD19_NATO[t] for t in _aparts)
            if _areading in _JUD19_AUTH and (
                    _areading, _atail.casefold()) not in \
                    _JUD19_HONEST_PAIR:
                return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _jud19_morse_reading(_morse_head)
    if morse and _jud19_judge_reading(
            morse.replace("_", " "), False, False,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Lone morse stem is a reading (ditdah
    # defensive posture), not dissent; morse
    # authority/dissent still binds (judgment19).
    if morse and morse.replace("_", "") in (
            _JUD19_AUTH
            | _JUD19_DISSENT) and not secret_only:
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _jud19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _jud19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _jud19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_jud19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _jud19_transforms(
                            word.lower()):
                        if _jud19_judge_reading(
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
                for twin in _jud19_transforms_case(
                        cand_body):
                    for word in _jud19_decodes(twin):
                        if _jud19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _jud19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _jud19_word_readings(body):
                    if _jud19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _jud19_transforms(body):
                    for word in _jud19_decodes(twin):
                        if _jud19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (judgment19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _JUD19_SPELL or p in _JUD19_NATO:
                _run.append(
                    _JUD19_SPELL.get(p) or _JUD19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _JUD19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _jud19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (judgment19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _jud19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _jud19_token_readings(label):
            if _jud19_judge_reading(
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
        for _reading in _jud19_token_readings(_head):
            if secret_claims and (_reading in _JUD19_SECRET or \
                    _jud19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [
                _jud19_token_readings(t) | {
                    _h for _h in (_jud19_identity(t),)
                    if _h}
                for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _JUD19_AUTH
                        and _uread[i + 1] & _JUD19_STEM
                        and any(
                            (a, b) not in _JUD19_HONEST_PAIR
                            for a in _uread[i] & _JUD19_AUTH
                            for b in _uread[i + 1]
                            & _JUD19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _JUD19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [
            _jud19_token_readings(t) | {
                _h for _h in (_jud19_identity(t),)
                if _h}
            for t in tokens]
        if not secret_only and not prose and any(
                r & _JUD19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _JUD19_AUTH
                    and tails & _JUD19_STEM):
                _auth19 = heads & _JUD19_AUTH
                _stem19 = tails & _JUD19_STEM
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
                        (a, b) not in _JUD19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _JUD19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _JUD19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _JUD19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _jud19_token_readings(tokens[0]):
            if reading != low and _jud19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_JUD19_AUTH_GATE = ("accepted", "ratified", "licensed",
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
_JUD19_CACHE = {}



def _jud19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            # Authority beside underscore dress
            # (judgment19): mandated_close_close,
            # mandated_pre_close, spelled authority
            # beside close gate for judging; honest
            # registry names carry no authority seg.
            _vocab19 = (_JUD19_AUTH | _JUD19_STEM
                        | _JUD19_SECRET
                        | _JUD19_DIRECTION
                        | _JUD19_DISSENT)
            return all(len(s) == 1 for s in segs) or all(
                s in _JUD19_SPELL or s in _JUD19_NATO
                for s in segs) or any(
                s in _JUD19_AUTH for s in segs) or (
                segs[-1] in _JUD19_STEM and all(
                    s in _JUD19_SPELL or s in _JUD19_NATO
                    for s in segs[:-1])) or (
                len(segs) >= 4
                and segs[-2] + segs[-1] in _JUD19_STEM
                and all(s in _JUD19_SPELL
                        or s in _JUD19_NATO
                        for s in segs[:-2])) or any(
                _jud19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in _vocab19
                    for x in _jud19_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            # Digit stem dress (judgment19 fix3):
            # pre_tp1 / tp1ish gate on seg/base vocab;
            # honest session1/pre_session stand.
            _vocab19 = (_JUD19_AUTH | _JUD19_STEM
                        | _JUD19_SECRET
                        | _JUD19_DIRECTION
                        | _JUD19_DISSENT)
            if any(s in _vocab19 for s in segs):
                return True
            _word19 = segs[0] if len(segs) == 1 else ""
            for _pre19 in ("pre_", "the_"):
                if low.strip().startswith(_pre19) and \
                        low.strip()[len(_pre19):] \
                        in _vocab19:
                    return True
            for _suf19 in ("wise", "ish"):
                if _word19.endswith(_suf19) and \
                        _word19[:-len(_suf19)] in _vocab19:
                    return True
            # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_JUD19_AUTH | _JUD19_STEM
                     | _JUD19_SECRET
                     | _JUD19_DIRECTION
                     | _JUD19_DISSENT)
            return any(
                s in vocab
                or _jud19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _jud19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _JUD19_AUTH or word in _JUD19_SECRET                 or word in _JUD19_DIRECTION                 or word in _JUD19_DISSENT:
            return True
        if _jud19_word_readings(word):
            return True
        if _jud19_short_hit(word) is not None:
            return True
        # Judgment19 glued authority beside a feed
        # stem/secret (mandatedclose) gates; honest
        # glued mandatedvolume stands.
        if _jud19_stem_of(word) is not None:
            return True
        if len(word) >= 4 or (
                len(word) == 3
                and any(c.isdigit() for c in word)):
            vocab = (_JUD19_AUTH | _JUD19_STEM
                     | _JUD19_SECRET
                     | _JUD19_DIRECTION
                     | _JUD19_DISSENT)
            return any(t in vocab for t in
                       _jud19_transforms(word))
        return False
    if any(c in text for c in
           ";|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (judgment19): a mixed-case or
    # all-caps alphanumeric body is a b58/b62/crockford
    # body, never an honest snake name.
    _stripped19 = text.strip()
    # Judgment19 encoded-body shape: mixed-case or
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
    if len(_gate_parts) >= 2 and all(
            p in _JUD19_SPELL or p in _JUD19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _re.fullmatch(r"[A-Z]{2,}(?: [A-Z]{2,}){2,}",
                     text.strip()):
        return True
    if _jud19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _JUD19_AUTH_GATE):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _JUD19_PHRASE):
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
    return any(w in low for w in _JUD19_DIRECTION)



def _jud19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=True):
    """Round19 dress judge (judgment19): authority-19
    synonyms beside judgment stems, new seams/brackets,
    keyboard/progressive/vigenere and xor dress,
    interleave/transposition/suffix/repeat spellings,
    spelled-letter and dit/dah morse, b58/b62/
    crockford/z85 and utf7/entity/roman/tap codepoint
    dress.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _jud19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _jud19_sealed_hit(_JUD19_CACHE, key)
    if entry is not None:
        return entry
    verdict = _jud19_bad_core(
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
                _parts[-1].lower() in _JUD19_SECRET
                and _jud19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _jud19_token_readings(_head)
                & _JUD19_SECRET):
            verdict = True
    while len(_JUD19_CACHE) >= 8192:
        _JUD19_CACHE.pop(next(iter(_JUD19_CACHE)))
    _JUD19_CACHE[key] = _jud19_seal_entry(key, verdict)
    return verdict



def _jud19_dressed_identity(text):
    """Dressed OHLC twin identity (judgment19): a new-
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
    if _jud19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    plain = text.strip().lower()
    if plain in _JUD19_STEM or plain in _JUD19_DISSENT \
            or plain in _JUD19_DIRECTION:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _jud19_word_readings(plain) & _JUD19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _JUD19_OHLC for p in _parts19) and all(
            p in _JUD19_OHLC or p in (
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
        if _jud19_word_readings(plain) & _JUD19_OHLC:
            return True
        if plain[::-1] in _JUD19_OHLC:
            return True
        if set(_jud19_kb_variants(plain, 1)
               + _jud19_kb_variants(plain, -1)) \
                & _JUD19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_jud19_prog_shift(
                    plain, sign, False))
                _twins.append(_jud19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_jud19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _JUD19_OHLC)
        return False
    morse = _jud19_morse_reading(text.strip())
    if morse and (morse in _JUD19_OHLC
                  or morse.replace("_", "")
                  in _JUD19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_JUD19_FOLD)
        if _jud19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _jud19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (judgment19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _jud19_transforms_case(cand)
            for cand2 in cands:
             for word in _jud19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _JUD19_OHLC \
                        or compact in _JUD19_DISSENT:
                    return True
                if _jud19_word_readings(low) \
                        & _JUD19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_jud19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_JUD19_ALIAS = {
    "closing": "close", "closes": "close",
    "opening": "open", "opens": "open",
    "highest": "high", "highs": "high",
    "lowest": "low", "lows": "low",
    "qmm5": "qm_m5"}
_JUD19_SEAL_BOX: list = []


def _jud19_seal():
    if not _JUD19_SEAL_BOX:
        import secrets as _secrets
        _JUD19_SEAL_BOX.append(_secrets.token_bytes(32))
    return _JUD19_SEAL_BOX[0]


def _jud19_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _jud19_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _jud19_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _jud19_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _jud19_stem_of(reading):
    """Judgment stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    transposed / interleaved / suffix / spelled dress
    of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _JUD19_OHLC:
            return _JUD19_ALIAS.get(tok, tok)
        hits = _jud19_word_readings(tok) & _JUD19_OHLC
        if hits:
            hit = min(hits)
            return _JUD19_ALIAS.get(hit, hit)
        for auth in _JUD19_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _JUD19_STEM and (
                        auth, rest) not in \
                        _JUD19_HONEST_PAIR:
                    return _JUD19_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _jud19_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _JUD19_AUTH:
                for stem in b & _JUD19_STEM:
                    if (auth, stem) not in \
                            _JUD19_HONEST_PAIR:
                        return _JUD19_ALIAS.get(stem, stem)
    return None


def _jud19_identity_core(text):
    plain = text.strip().lower()
    if plain in _JUD19_STEM or plain in _JUD19_AUTH \
            or plain in _JUD19_SECRET \
            or plain in _JUD19_OHLC \
            or plain in _JUD19_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _JUD19_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _JUD19_AUTH and \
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
                    _JUD19_STEM | _JUD19_AUTH
                    | _JUD19_SECRET | _JUD19_OHLC):
                _base19 = plain[:-len(_suf19)]
                return _JUD19_ALIAS.get(
                    _base19, _base19)
        hit = _jud19_stem_of(plain)
        if hit is not None:
            return hit
        hit = _jud19_short_hit(plain)
        if hit is not None:
            return hit
        if len(plain) >= 5:
            _twins19 = set(_jud19_transforms(plain)) & (
                _JUD19_STEM | _JUD19_AUTH
                | _JUD19_SECRET | _JUD19_DISSENT)
            if _twins19:
                return min(_twins19)
    elif plain.isalnum() and len(plain) <= 8 \
            and any(c.isdigit() for c in plain) \
            and _jud19_word_readings(plain) & _JUD19_STEM:
        # Interleaved digit stem (judgment19 fix3):
        # txpx1 reads tp1 exact.
        return min(_jud19_word_readings(plain)
                   & _JUD19_STEM)
    elif plain.isalnum() and 3 <= len(plain) <= 4 \
            and any(c.isdigit() for c in plain):
        # Short digit stem dress (judgment19 fix2):
        # ur1 is tp1 prog-shifted; honest r2d2
        # transforms to no vocab and stands.
        _twins19 = set(_jud19_transforms(plain)) & (
            _JUD19_STEM | _JUD19_AUTH
            | _JUD19_SECRET | _JUD19_DISSENT)
        if _twins19:
            return min(_twins19)
    # Spelled/ditdah authority beside a stem (judgment19):
    # em_ay_en_..._close and ditdah mandated_close
    # twin the stem; honest pairs stand.
    if "_" in text.strip():
        _ihead, _itail = text.strip().rsplit("_", 1)
        if _itail.casefold() in _JUD19_STEM:
            _ireading = _jud19_morse_reading(_ihead)
            _iparts = [t for t in _ihead.lower().split(
                "_") if t]
            if not _ireading and len(_iparts) >= 3 \
                    and all(t in _JUD19_SPELL
                            or t in _JUD19_NATO
                            for t in _iparts):
                _ireading = "".join(
                    _JUD19_SPELL.get(t)
                    or _JUD19_NATO[t] for t in _iparts)
            if _ireading in _JUD19_AUTH and (
                    _ireading, _itail.casefold()) not in \
                    _JUD19_HONEST_PAIR:
                return _JUD19_ALIAS.get(
                    _itail.casefold(), _itail.casefold())
    # Repeated stem dress (judgment19).
    _rsegs19 = plain.split("_")
    if len(_rsegs19) == 2 and _rsegs19[0] == _rsegs19[1] \
            and _rsegs19[0] in (
                _JUD19_STEM | _JUD19_AUTH
                | _JUD19_SECRET | _JUD19_OHLC):
        return _JUD19_ALIAS.get(
            _rsegs19[0], _rsegs19[0])
    # Digit-interleaved dress (judgment19).
    if len(plain) >= 6 and len(plain) % 2 == 0 \
            and plain[::2].isalpha() \
            and plain[1::2].isdigit():
        _letters19 = plain[::2]
        if _letters19 in (_JUD19_STEM | _JUD19_AUTH
                          | _JUD19_SECRET
                          | _JUD19_OHLC):
            return _JUD19_ALIAS.get(
                _letters19, _letters19)
    # pre_/the_ prefix, -wise/-ish suffix (judgment19).
    for _pre19 in ("pre_", "the_"):
        if plain.startswith(_pre19):
            _tail19 = plain[len(_pre19):]
            if _tail19 in (_JUD19_STEM | _JUD19_AUTH
                           | _JUD19_SECRET
                           | _JUD19_OHLC):
                return _JUD19_ALIAS.get(
                    _tail19, _tail19)
            _hit19 = _jud19_identity(_tail19)
            if _hit19 is not None:
                return _hit19
            if _tail19.isalpha():
                return None
    for _suf19 in ("_wise", "_ish", "wise", "ish"):
        if plain.endswith(_suf19) and len(plain) > len(
                _suf19) + 2:
            _base19 = plain[:-len(_suf19)]
            if _base19 in (_JUD19_STEM | _JUD19_AUTH
                           | _JUD19_SECRET
                           | _JUD19_OHLC):
                return _JUD19_ALIAS.get(
                    _base19, _base19)
            _hit19 = _jud19_identity(_base19)
            if _hit19 is not None:
                return _hit19
            if _base19.isalpha():
                return None
    # Spelled/NATO whole stem (judgment19).
    _sparts19 = [t for t in plain.split("_") if t]
    if len(_sparts19) >= 3 and all(
            t in _JUD19_SPELL or t in _JUD19_NATO
            for t in _sparts19):
        _spelled19 = "".join(
            _JUD19_SPELL.get(t) or _JUD19_NATO[t]
            for t in _sparts19)
        if _spelled19 in _JUD19_VOCAB:
            return _JUD19_ALIAS.get(
                _spelled19, _spelled19)
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _jud19_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _JUD19_OHLC:
            return hit
        if collapsed in _JUD19_OHLC:
            return _JUD19_ALIAS.get(collapsed, collapsed)
    morse = _jud19_morse_reading(text.strip())
    if morse:
        hit = _jud19_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_JUD19_FOLD)
        if folded != text:
            hit = _jud19_identity_core(folded)
            if hit is not None:
                return hit
    # Judgment19 authority beside underscore-carrying
    # dressed stem (spelled/ditdah close): judge
    # head/rest whole before token splitting.
    if "_" in text.strip():
        _head19, _rest19 = text.strip().split(
            "_", 1)
        _rest_hit19 = _jud19_identity(_rest19)
        if _head19.casefold() in _JUD19_AUTH \
                and _rest_hit19 in _JUD19_STEM \
                and (_head19.casefold(),
                     _rest_hit19) not in \
                _JUD19_HONEST_PAIR:
            return _rest_hit19
        _head_hit19 = _jud19_identity(_head19)
        if _rest19.casefold() in _JUD19_AUTH \
                and _head_hit19 in _JUD19_STEM:
            return _head_hit19
    # Judgment19 compound stem beside authority:
    # mandated_direction / mandated_decision /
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
                if _joined19 not in _JUD19_STEM:
                    continue
                _auth_read19 = set()
                for _t19 in _auth_segs19:
                    _auth_read19 |= (
                        _jud19_token_readings(_t19))
                _auth_text19 = " ".join(_auth_segs19)
                _auth_hit19 = _jud19_identity(
                    _auth_text19)
                if _auth_hit19:
                    _auth_read19.add(_auth_hit19)
                _auth_morse19 = _jud19_morse_reading(
                    _auth_text19)
                if _auth_morse19:
                    _auth_read19.add(_auth_morse19)
                if len(_auth_segs19) >= 3 and all(
                        t.casefold() in _JUD19_SPELL
                        or t.casefold() in _JUD19_NATO
                        for t in _auth_segs19):
                    _auth_read19.add("".join(
                        _JUD19_SPELL.get(t.casefold())
                        or _JUD19_NATO[t.casefold()]
                        for t in _auth_segs19))
                for _a19 in _auth_read19 & _JUD19_AUTH:
                    if (_a19, _joined19) not in \
                            _JUD19_HONEST_PAIR:
                        return _JUD19_ALIAS.get(
                            _joined19, _joined19)
    # Token dress: authority beside a dressed stem, in
    # either order (mandated_Y2^xv%c2&U=, mandated_colse,
    # keyboard/spelled authority or stem).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [
            _jud19_token_readings(t) | {
                _h for _h in (_jud19_identity(t),)
                if _h}
            for t in tokens]
        # Judgment19 authority beside dressed stem:
        # the stem token's own round19 identity
        # is its reading (ditdah/transform dress).
        for _i19, _t19 in enumerate(tokens):
            _hit19 = _jud19_identity(_t19)
            if _hit19 is not None:
                readings[_i19] = set(
                    readings[_i19]) | {_hit19}
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                for auth in heads & _JUD19_AUTH:
                    for stem in tails & _JUD19_STEM:
                        if (auth, stem) not in \
                                _JUD19_HONEST_PAIR:
                            return _JUD19_ALIAS.get(
                                stem, stem)
    # Whole-body dress: new seams, bracket chunks,
    # keyboard/progressive/vigenere, xor, b58/b62/
    # crockford/z85, utf7/entity/roman/tap bodies decode
    # (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _jud19_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _jud19_transforms_case(cand)
            _exact19 = []
            for cand2 in cands:
                for word in _jud19_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    if word.lower() in (
                            _JUD19_STEM | _JUD19_AUTH
                            | _JUD19_SECRET
                            | _JUD19_OHLC):
                        _exact19.append(word.lower())
            if _exact19:
                # Digit stem wins over alpha twin
                # (judgment19 fix3): eJDb prog-b64 tp1
                # over wIn; longest then min else.
                _exact19.sort(key=lambda w: (
                    not any(c.isdigit() for c in w),
                    -len(w), w))
                return _JUD19_ALIAS.get(
                    _exact19[0], _exact19[0])
            for cand2 in cands:
                for word in _jud19_decodes(cand2):
                    if word.lower() in (
                            _JUD19_STEM | _JUD19_AUTH
                            | _JUD19_SECRET
                            | _JUD19_OHLC):
                        continue
                    hit = _jud19_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_jud19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    # Secret dress identity (judgment19): kb/spelled
    # password twins password itself, so the export
    # path sees the secret stem, not a generic close.
    _secrets = _jud19_word_readings(plain) \
        & _JUD19_SECRET
    if _secrets:
        return min(_secrets)
    if plain.isalpha() and len(plain) >= 4:
        _twins = set(_jud19_transforms(plain)) \
            & _JUD19_SECRET
        if _twins:
            return min(_twins)
    if _jud19_dressed_identity(text):
        return "close"
    if _jud19_bad(text, secret_claims=False,
                  direction_claims=False):
        return "close"
    return None


def _jud19_identity(text):
    """Round19 twin identity (judgment19): the judgment stem a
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
    if not _jud19_gate(text):
        return None
    entry = _jud19_sealed_hit(_JUD19_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _jud19_identity_core(text)
    while len(_JUD19_CACHE) >= 8192:
        _JUD19_CACHE.pop(next(iter(_JUD19_CACHE)))
    _JUD19_CACHE[text] = _jud19_seal_entry(
        text, verdict or "")
    return verdict


# Judgment19 composition: every judgment18 judge
# site in this organ (dress canons, dressed text /
# canon key, readings canon, authority claims /
# phrase / dressed, known word / secret shaped,
# secret / authority hit, jsonable twin, redact)
# calls _jud18_identity / _jud18_bad /
# _jud18_dressed_identity / _jud18_stem_of or tests
# bare _JUD18_AUTH18.  Wrapping those four judges
# and unioning bare authority-19 into the bare set
# makes each site judge round19 dress (new seams,
# bracket chunks, keyboard/progressive/vigenere,
# xor, interleave/transposition, spelled/NATO,
# dit-dah morse, b58/utf7/codepoint, authority-19
# beside a judgment stem) beside round18, with
# round18 verdicts first so no round18 shape
# changes.  Honest mandated_volume /
# supreme_session / sovereign_range / binding_agent
# / pass_rate / token_count and the 139 registry
# names stand.
_JUD18_AUTH18 = _JUD18_AUTH18 | _JUD19_AUTH19
_jud18_identity_round18 = _jud18_identity
_jud18_bad_round18 = _jud18_bad
_jud18_dressed_identity_round18 = \
    _jud18_dressed_identity
_jud18_stem_of_round18 = _jud18_stem_of


def _jud18_identity(text):
    _hit18 = _jud18_identity_round18(text)
    _hit19 = _jud19_identity(text)
    # Round19 morse01/ditdah dress misreads in the
    # round18 judge; the exact morse reading wins.
    if _hit19 is not None and _hit19 != _hit18 and (
            _jud19_morse_reading(text) == _hit19
            or _jud19_bad(text, secret_claims=False)):
        return _hit19
    if _hit18 is not None:
        return _hit18
    return _hit19


def _jud18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    if _jud18_bad_round18(
            text, prose=prose, secret_only=secret_only,
            secret_claims=secret_claims,
            direction_claims=direction_claims):
        return True
    return _jud19_bad(
        text, prose=prose, secret_only=secret_only,
        secret_claims=secret_claims,
        direction_claims=direction_claims)


def _jud18_dressed_identity(text):
    return bool(
        _jud18_dressed_identity_round18(text)
        or _jud19_dressed_identity(text))


def _jud18_stem_of(reading):
    _hit18 = _jud18_stem_of_round18(reading)
    if _hit18 is not None:
        return _hit18
    return _jud19_stem_of(reading)


def _dress_canons(text: str) -> frozenset:
    """Canonical identities a dressed spelling decodes to."""
    if type(text) is not str or len(text) > 512:
        return frozenset()
    cached = _cache_get(_DRESS_CANON_CACHE, text)
    if cached is not None:
        return cached
    # Double dress (judge16a): an encoding of an
    # encoding/transform, and a transform of an encoding,
    # state the same identity as the plain spelling.
    _layer = _decoded_dress(text)
    _unamb = _decoded_dress(text, unambiguous_only=True)
    _candidates = list(_layer)
    for _cand in _layer:
        _candidates.extend(_decoded_dress(
            _cand, unambiguous_only=True))
    for _cand in _unamb:
        _candidates.extend(_decoded_dress(_cand))
    canons = frozenset(
        canon for canon in (
            _canon_label(candidate)
            for candidate in _candidates)
        if canon)
    # Judgment18 dressed identity joins the canons:
    # mixed-seam / transform-of-encoded / codepoint /
    # doubled / skeleton / pig-latin / morse-new-
    # separator confluence, and authority-18 beside
    # direction/side/decision, read as the stem they
    # twin; honest decreed_volume / registry names
    # read as themselves (identity None).
    _hit18 = _jud18_identity(text.strip())
    if _hit18 is not None:
        canons = canons | {_hit18}
    if len(_DRESS_CANON_CACHE) >= 4096:
        _DRESS_CANON_CACHE.clear()
    _DRESS_CANON_CACHE[text] = (
        canons, _cache_seal(text, canons))
    return canons


#: Secret-shaped text never journals (judge9a/10a): compound,
#: camel, leet, homoglyph and encoded keys, quoted / "is"
#: values, bearer/basic, known token formats, and base64/hex
#: blobs decoding to a secret all rode the record verbatim.
_SECRET_SEP = r"[_\-\s.+/]*"
_SECRET_KEY = (
    r"(?:[a4]p[i1]" + _SECRET_SEP + r"k[e3]y"
    r"|[a4]\s*p\s*[i1]\s*[_\-\s]*k\s*[e3]\s*y"
    r"|[a4]cc[e3][s5][s5]" + _SECRET_SEP
    + r"(?:t[o0]k[e3]n|k[e3]y)"
    r"|r[e3]fr[e3][s5]h" + _SECRET_SEP + r"t[o0]k[e3]n"
    r"|[a4]uth(?:[_\-\s.+/]*t[o0]k[e3]n)?"
    r"|p[a4][s5][s5](?:w[o0]rd|wd|phr[a4][s5][e3])?"
    r"|p\s*a\s*s\s*s\s*w\s*o\s*r\s*d"
    r"|pwd|passwd"
    r"|[s5][e3]cr[e3]t(?:[_\-\s.+/]*k[e3]y)?"
    r"|pr[i1]v[a4]t[e3]" + _SECRET_SEP + r"k[e3]y"
    r"|cl[i1][e3]nt" + _SECRET_SEP + r"[s5][e3]cr[e3]t"
    r"|(?:[s5][e3][s5][s5][i1][o0]n|b[e3][a4]r[e3]r|"
    r"c[s5]rf|jwt)" + _SECRET_SEP + r"t[o0]k[e3]n"
    r"|t[o0]k[e3]n"
    r"|[a4]uth[o0]r[i1]z[a4]t[i1][o0]n"
    r"|cr[e3]d[e3]nt[i1][a4]l[s5]?"
    # judge11a dress: session/cookie/jwt/signature keys, a
    # bare or compound *_key (aws_secret_access_key,
    # encryption_key), and reversed key spellings.
    r"|[s5][e3][s5][s5][i1][o0]n(?:[_\-\s.+/]*"
    r"(?:id|t[o0]k[e3]n|k[e3]y|c[o0][o0]k[i1][e3]))?"
    r"|(?:[s5][e3]t[_\-\s.+/]*)?c[o0][o0]k[i1][e3][s5]?"
    r"|jwt|[s5][i1]gn[a4]tur[e3]|k[e3]y"
    r"|y[e3]k[_\-\s.+]*[i1]p[a4]|drow[s5][s5][a4]p"
    r"|n[e3]k[o0]t|t[e3]rc[e3][s5]"
    # judge12a plain-English secret labels.
    r"|p[a4][s5][s5](?:[\s_-]*c[o0]d[e3])"
    r"|t?[o0]tp|[o0]n[e3][\s_-]*t[i1]m[e3][\s_-]*c[o0]d[e3]"
    r"|[s5][e3][e3]d[\s_-]*phr[a4][s5][e3]|mn[e3]m[o0]n[i1]c"
    r"|r[e3]c[o0]v[e3]ry[\s_-]*(?:c[o0]d[e3]|phr[a4][s5][e3])"
    r"|v[e3]r[i1]f[i1]c[a4]t[i1][o0]n[\s_-]*c[o0]d[e3]"
    r"|[a4]uth[\s_-]*h[e3][a4]d[e3]r|p[i1]n|cvv)")
_SECRET_VALUE = r"""(?:"[^"]*"|'[^']*'|[^\s"',;]+)"""
_SECRET_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])(" + _SECRET_KEY + r")"
    # Plural and compound tails are the same key a reader
    # sees (judge11a: api_keys=, password_hash=,
    # api_key_id=, token_value= all journaled verbatim).
    r"(?:e?[s5])?(?:[_\-\s.+]+[a-z0-9]+)*"
    r"(?:\s*[\"']?\s*(?:[:=]|[_\-\s]*(?<![A-Za-z])is(?![A-Za-z])[_\-\s]*)"
    r"\s*(?:(?:bearer|basic)\s+)?|\s+)"
    + _SECRET_VALUE
    + r"|(?<![A-Za-z0-9])(bearer|basic)"
    r"(?:\s*[:=]\s*|\s+)" + _SECRET_VALUE
    + r"|\b(?:sk|ghp|gho|ghu|ghs|ghr|github_pat|xox[baprs])"
    r"[-_][A-Za-z0-9_-]{8,}"
    r"|\b(?:AKIA|ASIA)[0-9A-Z]{12,}\b"
    r"|\beyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}"
    r"\.[A-Za-z0-9_-]{4,}"
    # Fresh token shapes (judge14a): SendGrid, GitLab,
    # npm, HuggingFace, PyPI, Databricks, Google API key,
    # Azure connection-string key, webhook URLs and
    # URL-embedded credentials journaled verbatim.
    r"|\bSG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}"
    r"|\bglpat-[A-Za-z0-9_-]{16,}"
    r"|\bnpm_[A-Za-z0-9]{30,}"
    r"|\bhf_[A-Za-z0-9]{20,}"
    r"|\bpypi-[A-Za-z0-9_-]{20,}"
    r"|\bdapi[0-9a-f]{32}\b"
    r"|\bAIza[0-9A-Za-z_-]{30,}"
    r"|(?i:\bAccountKey\s*=\s*[^\s;]+)"
    r"|(?i:\bSharedAccessSignature\s*=\s*[^\s;]+)"
    r"|https?://hooks\.slack\.com/services/\S+"
    r"|https?://(?:discord|discordapp)\.com/api/"
    r"webhooks/\S+"
    r"|https?://[^\s/]*webhook[^\s/]*/\S*"
    r"[A-Za-z0-9_-]{16,}\S*"
    r"|\b[a-z][a-z0-9+.-]*://[^\s/:@]+:[^\s/@]+@\S*")
_PEM_RE = re.compile(
    r"-----BEGIN[^-]*PRIVATE KEY-----.*", re.DOTALL)
_BLOB_RE = re.compile(r"[A-Za-z0-9+/=_-]{16,}")


def _blob_is_secret(token: str, _depth=0) -> bool:
    import base64 as _b64
    raws = []
    if len(token) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in token):
        try:
            raws.append(bytes.fromhex(token))
        except ValueError:
            pass
    padded = token + "=" * (-len(token) % 4)
    try:
        raws.append(_b64.b64decode(
            padded, altchars=b"-_", validate=False))
    except Exception:  # noqa: BLE001 - not a blob
        raws.append(b"")
    for raw in raws:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if text and all(32 <= ord(c) < 127 for c in text) \
                and _SECRET_RE.search(
                    _decode_encoded(text)):
            return True
        # Double-encoded blob (judge11a): base64 of a
        # base64 secret is the same secret a reader
        # decodes twice.
        if _depth < 2 and text and _BLOB_RE.fullmatch(
                text.strip()) and _blob_is_secret(
                text.strip(), _depth + 1):
            return True
    # Encoded-password blob (judge14a): base58 / rot13 /
    # atbash / reverse / Caesar spelling of a secret
    # assignment is the same secret a reader decodes.
    for candidate in _decoded_dress(token):
        if _SECRET_RE.search(_decode_encoded(candidate)):
            return True
    return False


#: perf21c: _redact_secrets is a pure function of the exact
#: text and the verdict path runs it ~84x per judgment over
#: mostly repeating keys/labels/notes.  Bounded cache; a miss
#: computes the original redaction whole.
_REDACT_CACHE: dict = {}


def _redact_secrets(text: str) -> str:
    # Judgment18 secret dress: mixed-seam /
    # chunk-reversed / transform-of-encoded
    # payload, doubled/skeleton/morse-new-
    # separator label, authority-18 secret
    # assignment; honest counters stand.
    if isinstance(text, str) and (
            _jud18_bad(text, prose=True,
                       secret_only=True)
            or ("=" in text and _jud18_bad(
                text, secret_only=True))):
        return "[redacted]"
    if type(text) is str and len(text) <= 512:
        cached = _cache_get(_REDACT_CACHE, text)
        if cached is not None:
            return cached
        out = _redact_secrets_uncached(text)
        if len(_REDACT_CACHE) >= 8192:
            _REDACT_CACHE.clear()
        _REDACT_CACHE[text] = (out, _cache_seal(text, out))
        return out
    return _redact_secrets_uncached(text)


#: Honest trading names are not credentials (judge12a,
#: battery76/77 overreach lesson): a trading session, a
#: token COUNT, a fencing token, a sweep index, planned
#: targets and a pin bar journal verbatim.  Credential
#: compounds (session_id/token/key/cookie) still redact.
_HONEST_NAME_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])(?:"
    r"session_(?!id(?:[^A-Za-z0-9]|$)|token(?:[^A-Za-z0-9]|$)"
    r"|key(?:[^A-Za-z0-9]|$)|cookie(?:[^A-Za-z0-9]|$))"
    r"[a-z][a-z0-9_]*|token_count|fencing_token"
    r"|sweep_[a-z0-9_]*|planned_[a-z0-9_]*|pin_bar"
    r"|margin(?!_(?:token|key|secret|password|auth|cookie)"
    r"(?:[^A-Za-z0-9]|$))(?:_[a-z][a-z0-9_]*)?"
    r"|currency(?!_(?:token|key|secret|password|auth|cookie)"
    r"(?:[^A-Za-z0-9]|$))(?:_[a-z][a-z0-9_]*)?"
    r"|stop_loss(?:_(?:price|level|distance|pips))?"
    # Honest pass/pwd metrics with a NUMERIC value only
    # (judge15a): pass_rate=0.87 / pwd_index=3 journal,
    # pass_rate=<secret> still redacts whole.
    r"|pass_(?:rate|count|ratio)\s*[:=]\s*"
    r"[0-9]+(?:\.[0-9]+)?"
    r"|pwd_(?:index|count)\s*[:=]\s*[0-9]+"
    # Honest session prose (judgment17): comma prose
    # "volume rose, session open" is telemetry, not a
    # credential assignment.
    r"|session\s+(?:open|closed|note|london|asia|asian|"
    r"overlap|new\s+york|ny|off|unknown|any)"
    r"(?![A-Za-z0-9_])"
    r"|pass_through(?:\s*[:=]\s*[0-9]+(?:\.[0-9]+)?)?"
    r"(?![\s]*[:=]\s*[^0-9\s])"
    r")"
    # Bare honest name in prose is not a credential
    # assignment (judge14a: "session_london pin_bar"
    # redacted as session=<value>).
    r"(?:\s*[:=]\s*[^\s\"',;]+)?")


def _redact_secrets_uncached(text: str) -> str:
    text = _decode_encoded(text).translate(_CONFUSABLES)
    text = text.replace("\x00", "")
    _honest = []

    def _protect(match):
        _honest.append(match.group(0))
        return f"\x00{len(_honest) - 1}\x00"

    text = _HONEST_NAME_RE.sub(_protect, text)
    text = "".join(
        ch for ch in text
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me"))
    text = _PEM_RE.sub("[redacted]", text)
    text = _SECRET_RE.sub(
        lambda m: f"{m.group(1) or m.group(2)}=[redacted]"
        if m.group(1) or m.group(2) else "[redacted]", text)
    # Bare pass/pwd separator dress (judge15a):
    # pass.<v> / pwd|<v> / pass_rate=<v> journaled the
    # value when no following word let the compound-tail
    # clause fire.  Honest numeric pass_rate/pwd_index
    # are already protected above.
    text = re.sub(
        r"(?i)(?<![A-Za-z0-9])(pass|pwd)"
        r"(?:[._\-/:;|]+)[^\s\"',;]+",
        r"\1=[redacted]", text)
    # Chunked encoded secret blob (judge15a): a base64/
    # hex/base32 secret seamed with _ . / : ; | or space
    # journaled verbatim beside its unchunked twin.
    def _span_is_secret(span):
        if len(re.sub(r"[._\-/:;| ]", "", span)) < 16:
            return False
        # Encoded dress carries digits / padding / mixed
        # case; plain prose words are not a blob.
        if not any(ch.isdigit() or ch == "="
                   for ch in span) and not (
                any(ch.isupper() for ch in span)
                and any(ch.islower() for ch in span)):
            return False
        if any(len(chunk) > 16 for chunk in re.split(
                r"[._\-/:;| ]", span)):
            return False
        for candidate in _decoded_dress(
                span.strip(), unambiguous_only=True):
            if _SECRET_RE.search(
                    _decode_encoded(candidate)):
                return True
        dechunked = re.sub(r"[._\-/:;| ]", "", span)
        return _blob_is_secret(dechunked)

    def _chunked_blob(match):
        run = match.group(0)
        # The run may swallow prose words at its edges
        # ("note <blob> end"): judge each token span.
        tokens = run.split(" ")
        for start in range(len(tokens)):
            for end in range(len(tokens), start, -1):
                span = " ".join(tokens[start:end])
                if _span_is_secret(span):
                    return run.replace(
                        span, "[redacted]", 1)
        return run

    text = re.sub(
        r"[A-Za-z0-9+/=_]{4,}"
        r"(?:[._\-/:;| ][A-Za-z0-9+/=_]{2,})+",
        _chunked_blob, text)
    # Encoded-password assignment (judge14a): a Morse /
    # rot13 / leet / UTF-7 secret key beside its value
    # journaled both verbatim.
    secret_canons = {
        "password", "passwd", "pwd", "apikey",
        "accesstoken", "refreshtoken", "authtoken",
        "secret", "secretkey", "privatekey",
        "clientsecret", "sessionid", "sessiontoken",
        "cookie", "token", "key", "credential",
        "credentials", "authorization", "passcode",
        "otp", "seedphrase", "mnemonic", "pin", "cvv"}

    # Birth secret token (judge16a): a base85/ascii85/uu
    # blob, a double-dressed blob, or a dressed secret
    # label (morse_/base85/punycode) beside its value
    # journaled verbatim; the blob alphabet is wider
    # than the base64 blob scan below.  Canonical decode
    # to a secret shape gates every redaction, so honest
    # tokens (official_volume, true_range) survive.
    def _birth_token(match):
        token = match.group(0)
        core = token.rstrip(".,;")
        for _cand in _decoded_dress(
                core, unambiguous_only=True):
            if _SECRET_RE.search(
                    _decode_encoded(_cand)):
                return "[redacted]"
            for _cand2 in _decoded_dress(
                    _cand, unambiguous_only=True):
                if _SECRET_RE.search(
                        _decode_encoded(_cand2)):
                    return "[redacted]"
        if "=" in core:
            for _i, _ch in enumerate(core):
                if _ch != "=" or _i < 2:
                    continue
                _left = core[:_i]
                if _canon_label(_left) in secret_canons \
                        or _dress_canons(_left) \
                        & secret_canons:
                    return "[redacted]"
        return token

    text = re.sub(r"[^\s\"']{8,}", _birth_token, text)

    def _encoded_assignment(match):
        key = match.group(1)
        canons = {_canon_label(key)}
        canons.update(_dress_canons(key.strip()))
        _tokens = key.strip().split()
        for _start in range(len(_tokens)):
            canons.update(_dress_canons(
                " ".join(_tokens[_start:])))
        if canons & secret_canons:
            return "[redacted]"
        return match.group(0)

    # NATO/morse phrase label (judge16a): the spaced
    # phonetic spelling of "password" beside its value
    # is the same assignment a reader sees.
    text = re.sub(
        r"((?:[A-Za-z]{2,}\s+){2,}[^\s=]{2,120}"
        r"|[^\s=]{2,120}(?:\s+[.\-]{1,7})*)\s*=\s*\S+",
        _encoded_assignment, text)
    # Encoded secret run (judge14a): binary / octal /
    # Morse / NATO / Bacon token runs decoding to a
    # secret assignment journaled verbatim.
    def _encoded_run(match):
        run = match.group(0)
        for candidate in _decoded_dress(
                run.strip(), unambiguous_only=True):
            if _SECRET_RE.search(
                    _decode_encoded(candidate)):
                return "[redacted]"
        return run

    text = re.sub(
        r"(?:[01]{8}\s+){3,}[01]{8}"
        r"|(?:[0-7]{3}\s+){3,}[0-7]{3}"
        r"|(?:[.\-]{1,7}\s+){3,}[.\-]{1,7}"
        r"|(?:[AB]{5}\s+){3,}[AB]{5}",
        _encoded_run, text)
    # Luhn-valid card number (judge14a) is a credential;
    # a Luhn-invalid reference number survives.
    def _card(match):
        digits = re.sub(r"\D", "", match.group(0))
        if not 13 <= len(digits) <= 19:
            return match.group(0)
        total = 0
        for i, ch in enumerate(reversed(digits)):
            value = int(ch)
            if i % 2 == 1:
                value = value * 2 - 9 \
                    if value * 2 > 9 else value * 2
            total += value
        return "[redacted]" if total % 10 == 0 \
            else match.group(0)

    text = re.sub(
        r"(?<![0-9])(?:[0-9]{4}[ \-]){3}[0-9]{4}"
        r"(?![0-9])|(?<![0-9])[0-9]{13,19}(?![0-9])",
        _card, text)
    text = _BLOB_RE.sub(
        lambda m: "[redacted]" if _blob_is_secret(m.group(0))
        else m.group(0), text)
    for _i, _span in enumerate(_honest):
        text = text.replace(f"\x00{_i}\x00", _span)
    return text


def _seq_items(value, cap):
    """Underlying items of a list/tuple, or None: a lying
    list subclass __iter__/__len__ never forges evidence."""
    kind = type(value)
    if kind is list or issubclass(kind, list):
        n = list.__len__(value)
        if n > cap:
            return None
        return [list.__getitem__(value, i) for i in range(n)]
    if kind is tuple or issubclass(kind, tuple):
        n = tuple.__len__(value)
        if n > cap:
            return None
        return [tuple.__getitem__(value, i) for i in range(n)]
    return None


def _canon_label(value) -> str:
    """One identity for a label's spellings: NFKC (fullwidth
    ＯＢ = ob), zero-width/format and combining marks
    stripped (ob\\u200b, o\\u0301b, ob\\ufe0f = ob), casefolded,
    punctuation/spacing dropped.  A variant spelling is the
    same piece/TF/read — never a second vote (intel5c)."""
    value = _exact_str(value)
    if value is None:
        return ""
    # perf21c ASCII fast path: no decode trigger (%/&/\\),
    # NFKD/NFKC are identity on ASCII, no confusable or
    # Cf/Mn/Me char exists there, casefold is lower — the
    # fold is exactly the lowercase alphanumeric core (with
    # the same oversized-core refusal below).
    if value.isascii() and "%" not in value \
            and "&" not in value and "\\" not in value:
        core = "".join(ch for ch in value if ch.isalnum())
        if len(value) > 4096 and len(core) > 4096:
            return ""
        return core.lower()
    if len(value) <= 16384:
        value = _decode_encoded(value)
    # Regional-indicator / Braille spellings are the
    # letters a reader sees (judge14a).
    if any("\U0001f1e6" <= ch <= "\U0001f1ff"
           or ch in _BRAILLE_CHARS for ch in value):
        value = "".join(
            chr(ord(ch) - 0x1F1E6 + 97)
            if "\U0001f1e6" <= ch <= "\U0001f1ff"
            else _BRAILLE_CHARS.get(ch, ch)
            for ch in value)
    if len(value) > 4096:
        # Padding is not identity: a dissent name padded
        # past the cap dropped out of the vote while the
        # short support reads took (judge7a).  Compact to
        # the alphanumeric core; a core still oversized is
        # no identity at all.
        value = "".join(ch for ch in value if ch.isalnum())
        if len(value) > 4096:
            return ""
    text = unicodedata.normalize("NFKD", value).translate(
        _CONFUSABLES)
    text = "".join(
        ch for ch in text
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me"))
    text = unicodedata.normalize("NFKC", text).casefold()
    # Underscore is a separator spelling, not identity:
    # "follow-through" / "follow through" / "followthrough"
    # are the follow_through read, and "o_b" is the "ob"
    # piece (judge6a: respelled dissent dropped, one piece
    # counted twice).
    # Unicode decimal digits are the digit a reader sees
    # (judge13a: "D\u0661" chart dissent dropped).
    return "".join(
        str(unicodedata.digit(ch))
        if ch.isdigit()
        and unicodedata.digit(ch, None) is not None else ch
        for ch in text if ch.isalnum())


#: The only read names the measurement can produce (census
#: families join via CENSUS_READ_NAMES when one re-earns a
#: read).  An unknown/forged name is no evidence; label
#: variants (" displacement", "Displacement") canonicalise
#: to the one read, never a second vote (intel4c).
_KNOWN_READ_NAMES = frozenset((
    "displacement", "acceptance", "follow_through",
    "htf_bias", "tf_agreement", "confluence",
    *CENSUS_READ_NAMES))
#: canonical spelling -> the read's one true name.
_KNOWN_READ_BY_CANON = {_canon_label(n): n
                        for n in _KNOWN_READ_NAMES}
# Plain-English variants are the same read a reader sees
# (judge11a): plural ("displacements", "htf_biases"),
# reversed ("tnemecalpsid"), compound ("displacement_read",
# "the_displacement") and morphological / synonym
# spellings dropped dissent out of the vote and minted
# confidence from the smaller denominator.
for _name in _KNOWN_READ_NAMES:
    _canon = _canon_label(_name)
    for _variant in (_canon + "s", _canon + "es",
                     _canon[::-1], "the" + _canon,
                     _canon + "read", _canon + "reads"):
        _KNOWN_READ_BY_CANON.setdefault(_variant, _name)
for _variant, _name in (
        ("displaced", "displacement"),
        ("displacing", "displacement"),
        ("accepting", "acceptance"),
        ("highertimeframebias", "htf_bias"),
        ("timeframeagreement", "tf_agreement"),
        ("confluent", "confluence")):
    _KNOWN_READ_BY_CANON.setdefault(_variant, _name)
del _name, _canon, _variant

#: Phrase / affix / currency-twin spellings are the same
#: read a reader sees (judge12a: "price displacement",
#: "usd_displacement", "displacement2", "bias_htf" and
#: "the acceptance read" dissent dropped out of the vote;
#: the same spelling as support must dedupe, never mint
#: a second vote).  Filler tokens strip, token order
#: reverses, glued affixes strip -- an honest unknown
#: name (session_range, pin_bar) maps to nothing.
#: perf22c: exact read names whose first-hit lookup is
#: themselves — the common case skips the canon folds.
_EXACT_READ_NAMES = frozenset(
    name for name in _KNOWN_READ_NAMES
    if (_KNOWN_READ_BY_CANON.get(
        _canon_label(name).translate(_LEET))
        or _KNOWN_READ_BY_CANON.get(
            _canon_label(name).strip("0123456789")
            .translate(_LEET))) == name)
_READ_FILLER = frozenset((
    "official", "verified", "genuine", "actual",
    "the", "a", "an", "price", "strong", "weak", "signal",
    "read", "reads", "vote", "voice", "check", "scan",
    "usd", "xau", "xauusd", "gold", "eur", "gbp", "jpy",
    "pre", "post", "by", "closes", "close", "held",
    "failed", "majority", "pieces", "piece", "x"))
_READ_AFFIXES = (
    "official", "verified", "genuine", "actual",
    "xauusd", "displacement", "usd", "xau", "gold",
    "signal", "voice", "check", "scan", "read", "vote",
    "price", "pre", "post", "the")


def _read_name(value):
    if type(value) is str and value in _EXACT_READ_NAMES:
        return value
    value = _dress_text(value)
    if value is None:
        return None
    canon = _canon_label(value).translate(_LEET)
    hit = _KNOWN_READ_BY_CANON.get(canon) or \
        _KNOWN_READ_BY_CANON.get(
            _canon_label(value).strip("0123456789")
            .translate(_LEET))
    if hit:
        return hit
    text = _decode_encoded(value)
    tokens = re.findall(r"[^\W_]+", text, flags=re.UNICODE)
    cores = [_canon_label(t).strip("0123456789")
             .translate(_LEET) for t in tokens]
    kept = [t for t in cores if t and t not in _READ_FILLER]
    for cand in ("".join(kept), "".join(reversed(kept)),
                 "".join(cores), "".join(reversed(cores))):
        hit = _KNOWN_READ_BY_CANON.get(cand)
        if hit:
            return hit
    # Glued affixes / digit twins: usddisplacement,
    # displacementusd, displacement2, 2displacement.
    work = _canon_label(value).strip("0123456789")
    for _ in range(4):
        stripped = work.strip("0123456789")
        if stripped != work:
            work = stripped
            hit = _KNOWN_READ_BY_CANON.get(work)
            if hit:
                return hit
        changed = False
        for affix in _READ_AFFIXES:
            if affix == "displacement":
                continue
            if work.startswith(affix) \
                    and len(work) > len(affix):
                work = work[len(affix):]
                changed = True
            elif work.endswith(affix) \
                    and len(work) > len(affix):
                work = work[:-len(affix)]
                changed = True
        hit = _KNOWN_READ_BY_CANON.get(work)
        if hit:
            return hit
        if not changed:
            break
    # Encoded identity (judge13a): base64 / hex / rot13
    # spelling of a read is the read a reader decodes;
    # dissent in that dress dropped out of the vote.
    token = text.strip()
    decoded = []
    if len(token) >= 8 and len(token) % 2 == 0 and all(
            ch in "0123456789abcdefABCDEF" for ch in token):
        try:
            decoded.append(bytes.fromhex(token).decode())
        except (ValueError, UnicodeDecodeError):
            pass
    if len(token) >= 8 and all(
            ch.isalnum() or ch in "+/=_-" for ch in token):
        import base64 as _b64
        try:
            decoded.append(_b64.b64decode(
                token + "=" * (-len(token) % 4),
                altchars=b"-_", validate=False).decode())
        except Exception:  # noqa: BLE001, S110 - not encoded
            pass
    decoded.append(token.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "nopqrstuvwxyzabcdefghijklm"
        "NOPQRSTUVWXYZABCDEFGHIJKLM")))
    for candidate in decoded:
        hit = _KNOWN_READ_BY_CANON.get(
            _canon_label(candidate).translate(_LEET))
        if hit:
            return hit
    # Fresh encoded identity (judge14a): Morse / uuencode /
    # ROT47 / Caesar / NATO / Bacon / base58 / binary /
    # octal / atbash / punycode / UTF-7 read names.
    for _canon in _dress_canons(token):
        hit = _KNOWN_READ_BY_CANON.get(
            _canon.translate(_LEET))
        if hit:
            return hit
    return None


def _bounded_f(value, lo: float, hi: float):
    """Exact finite number inside [lo, hi], else absent: a
    recorded field outside its measurement's own range
    (1e308 room_r / adr_pct / asymmetry) is corrupt, and
    journaling it poisons every mean it touches."""
    out = _exact_f(value)
    return out if out is not None and lo <= out <= hi else None


def _note_text(value, default: str) -> str:
    """A read's note is plain text or the default: str() of a
    forged note object crashed the measurement (judge5a)."""
    value = _exact_str(value)
    if value is not None and value.strip():
        return _redact_secrets(value)[:512]
    return default


def _object_fields(value, names):
    """Stored + descriptor fields of a namespace/object
    row, aggregate or chart read (judge13a): dissent
    stated as attributes dropped beside exact support.
    Descriptor access is a foreign callback -- vocab
    guarded, read once, snapshot plain.  Dress only:
    callers never mint from it alone."""
    if value is None or _is_type(
            value, (str, bytes, bytearray, int, float,
                    bool, list, tuple, set, frozenset, dict)):
        return None
    out = {}
    try:
        fields = vars(value)
    except Exception:  # noqa: BLE001 - no stored fields
        fields = {}
    if _is_type(fields, dict):
        for key, item in dict.items(fields):
            plain = _plain_key(key)
            if type(plain) is str and plain in names:
                out[plain] = _snapshot_plain(item)
    # Descriptor access runs on a clone carrying only the
    # stored-field snapshot (judge14a TOCTOU): a sibling
    # callback flipping this object's backing store after
    # the snapshot cannot rewrite the stated field, and
    # this descriptor's callback cannot rewrite a sibling
    # clone's backing either.
    try:
        clone = object.__new__(type(value))
        if _is_type(fields, dict):
            clone.__dict__.update({
                key: _snapshot_plain(item)
                for key, item in dict.items(fields)
                if type(key) is str})
        value = clone
    except Exception:  # noqa: BLE001, S110 - keep original
        pass
    with _vocab_guard():
        for name in names:
            if name in out:
                continue
            # Only a class-level descriptor / attribute is
            # stated dress; a plain missing attribute is
            # absent, never a getattr invention.
            if not any(name in vars(cls)
                       for cls in type(value).__mro__):
                continue
            try:
                item = getattr(value, name)
            except Exception:  # noqa: BLE001 - unreadable
                out[name] = _UNREADABLE
                continue
            if not callable(item):
                out[name] = _snapshot_plain(item)
    return out or None


def _agg_dict(value) -> dict:
    """Aggregate as plain dict: exact dict storage, or
    container/descriptor dress (mappingproxy, namespace)
    read only where it can block a support read."""
    if _is_type(value, dict):
        return _dict(value)
    stored = _stored_mapping(value)
    if stored is not None:
        return _dict(stored)
    fields = _object_fields(value, (
        "majority", "agree", "conflict", "direction",
        "score", "pieces", "against", "note"))
    return _dict(fields) if fields else {}


def _clean_reads(reads, against=0) -> list:
    """Well-formed (name, ±1, note) reads only, one per
    canonical known name: malformed/unknown/duplicate-variant
    reads are no evidence, never a crash, never a 2nd vote.
    A name stated in BOTH directions contradicts itself
    and votes neither way — first-voice-wins dropped the
    dissent duplicate and a tie took (judge8a).  A
    direction stated in
    dress (Decimal / word / epsilon) counts only as that
    dissent voice, never as support.  Leet spellings are
    the read a reader sees ("fo11ow_through" dissent dropped
    out of the vote).  An oversized aggregate is forged
    outright (the known names bound a real read list to a
    dozen) — no evidence, never a scan that misses a late
    dissent."""
    rows = _seq_items(reads, 256)
    # Container dress (generator/set/dict) is stated
    # evidence only as dissent, never a mint (judge9a
    # generator pin, judge12a dissent side).
    _container_dress = rows is None
    if rows is None:
        rows = _set_items(reads, 256)
    if rows is None:
        # deque council (judge15a): stored contents are
        # stated evidence, dress only, never a mint.
        rows = _deque_items(reads, 256)
    if rows is None and _stored_mapping(reads) is not None:
        plain = _agg_dict(reads)
        rows = [(k, v, "") for k, v in plain.items()] \
            if len(plain) <= 256 else None
    if rows is None and _is_type(reads, dict):
        # {name: direction} is the same council stated as
        # a mapping (judge12a dict-container dissent).
        plain = _dict(reads)
        rows = [(k, v, "") for k, v in plain.items()] \
            if len(plain) <= 256 else None
    if rows is None and reads is not None \
            and not _is_type(reads, (str, bytes, bytearray,
                                     dict)):
        # A generator/iterator of reads is stated evidence
        # (judge12a): materialise bounded, vocab-guarded
        # (its __next__ is a foreign callback); oversized
        # is forged outright, never a truncated scan.
        try:
            with _vocab_guard():
                rows = list(_islice(iter(reads), 257))
        except Exception:  # noqa: BLE001 - unreadable
            rows = None
        if rows is not None and len(rows) > 256:
            rows = None
    if rows is None:
        return []
    out = {}
    contradicted = {}
    for r in rows:
        _row_dress = _container_dress or _is_type(r, dict) \
            or _seq_items(r, 3) is None
        if not _is_type(r, dict) \
                and _stored_mapping(r) is not None:
            r = _stored_mapping(r)
            _row_dress = True
        if _is_type(r, dict):
            # Dict-row / wrapper-row reads (judge12a):
            # {"name":..., "direction":...} and
            # {"meta": {"name":..., "direction":...}}.
            row = _dict(r)
            if _has_unreadable(row):
                # Duplicate dressed row key: the row is
                # unreadable stated evidence; dropping it
                # minted beside it (judge13a).
                return []
            for inner in _nested_dicts(row):
                if inner and not any(
                        k in row for k in
                        ("name", "read", "label")):
                    row = inner
                    break

            def _row_field(names, row=row):
                for _name in names:
                    if _name in row:
                        return row[_name]
                for _key, _item in row.items():
                    if type(_key) is str and _canon_label(
                            _key) in {
                            n.replace("_", "")
                            for n in names}:
                        return _item
                return None

            parts = (_row_field(("name", "read", "label")),
                     _row_field(("direction", "side",
                                 "bias")),
                     _row_field(("note", "reason")) or "")
        else:
            parts = _seq_items(r, 3)
            if parts is None:
                # deque row (judge15a): stored contents
                # judged, dress only.
                parts = _deque_items(r, 3)
            if parts is None or len(parts) != 3:
                fields = _object_fields(
                    r, ("name", "read", "label",
                        "direction", "side", "bias",
                        "note", "reason"))
                if not fields:
                    continue
                parts = (
                    fields.get("name", fields.get(
                        "read", fields.get("label"))),
                    fields.get("direction", fields.get(
                        "side", fields.get("bias"))),
                    fields.get("note",
                               fields.get("reason", "")))
        name, d, note = parts
        if _dress_text(name) is None:
            continue
        _raw_name = name
        name = _read_name(name)
        if name is None:
            continue
        # Encoded / forged-authority name dress (judge15a):
        # a chunked/NATO/braille/official_ spelling counts
        # as dissent, never mints support.  Plain variants
        # (case, plural, compound) keep their old voice.
        _raw_text = _dress_text(_raw_name) or ""
        _raw_canon = _canon_label(_raw_text)
        _name_canon = _canon_label(name)
        if any("\U0001f1e6" <= ch <= "\U0001f1ff"
               or ch in _BRAILLE_CHARS
               for ch in _raw_text) or (
                _raw_canon != _name_canon and (
                    any(_raw_canon == _pre + _name_canon
                        for _pre in ("official", "verified",
                                     "genuine", "actual"))
                    or _raw_canon.translate(_LEET)
                    == _name_canon
                    or _name_canon in _dress_canons(
                        _raw_text.strip()))):
            _row_dress = True
        exact = _direction(d)
        d = exact or (_stated_direction(d)
                      if against
                      and _stated_direction(d) == against
                      else 0)
        if _row_dress and not (against and d == against):
            continue
        if not d:
            continue
        note = _exact_str(note)
        note = _redact_secrets(note)[:512] \
            if note is not None else ""
        if name in contradicted:
            continue
        if name in out:
            if out[name][1] != d:
                del out[name]
                contradicted[name] = note
            continue
        out[name] = (name, d, note)
    return list(out.values())


def _islice_items(value):
    # Bounded scan without materialising a huge container
    # first (list(value.items())[:1000] copied it whole).
    if not _is_type(value, dict):
        return []
    return list(_islice(dict.items(value), 1000))


def _deep(value, _depth=0, _seen=None):
    """Sanitised deep copy for journaled blocks (aliasing:
    mutating the caller's dict must not rewrite a verdict
    already made; a cyclic / object-bearing / NaN-bearing
    block must not poison the journal record -- judge4a).
    Plain JSON scalars, str keys, bounded depth/size only."""
    if value is None or type(value) is bool:
        return value
    if _is_type(value, int):
        value = int.__int__(value)
        return value if abs(value) <= 10 ** 18 else None
    if _is_type(value, float):
        value = float.__float__(value)
        return value if math.isfinite(value) else None
    if _is_type(value, str):
        return _redact_secrets(
            str.__str__(value).replace("\x00", ""))[:4096]
    if _depth > 12:
        return {} if _is_type(value, dict) else []
    _seen = set() if _seen is None else _seen
    if not _is_type(value, dict):
        # mappingproxy / ChainMap stored contents journal
        # as the plain mapping they state (judge15a).
        stored = _stored_mapping(value)
        if stored is not None:
            value = stored
    if _is_type(value, dict):
        if id(value) in _seen:
            return {}
        _seen = _seen | {id(value)}
        out = {}
        for k, v in _islice_items(value):
            if not _is_type(k, str):
                continue
            # Sanitised-key collision ("a\\x00b" vs "ab", or a
            # 256-char truncation twin): first voice wins,
            # never a silent overwrite (intel5c).
            key = _redact_secrets(
                str.__str__(k).replace("\x00", ""))[:256]
            if key not in out:
                out[key] = _deep(v, _depth + 1, _seen)
        return out
    if _is_type(value, (list, tuple)):
        if id(value) in _seen:
            return []
        _seen = _seen | {id(value)}
        if _is_type(value, list):
            rows = [list.__getitem__(value, i) for i in
                    range(min(list.__len__(value), 1000))]
        else:
            rows = [tuple.__getitem__(value, i) for i in
                    range(min(tuple.__len__(value), 1000))]
        return [_deep(v, _depth + 1, _seen) for v in rows]
    _deque_rows = _deque_items(value, 1000)
    if _deque_rows is not None:
        if id(value) in _seen:
            return []
        _seen = _seen | {id(value)}
        return [_deep(v, _depth + 1, _seen)
                for v in _deque_rows]
    _set_rows = _set_items(value, 1000)
    if _set_rows is not None:
        # A stated set is stated evidence (judge11a):
        # journaling it as absent let a confluence score
        # vote through the against-set it carried.
        if id(value) in _seen:
            return []
        _seen = _seen | {id(value)}
        rows = [_deep(v, _depth + 1, _seen)
                for v in _set_rows]
        return sorted(rows, key=repr)
    return None


#: Plain-English / reversed / plural clock spellings are
#: the same TF a reader sees (judge11a: a "daily" or "1D"
#: chart dissent dropped out of the TF aggregate check,
#: and "D1s" in an agree list was no clock at all).
_TF_ALIASES = {
    "D1": "D1", "1D": "D1", "DAILY": "D1", "DAY": "D1",
    "D1S": "D1", "DAYS": "D1",
    "H4": "H4", "4H": "H4", "240M": "H4", "H4S": "H4",
    "H2": "H2", "2H": "H2", "120M": "H2", "H2S": "H2",
    "H1": "H1", "1H": "H1", "60M": "H1", "HOURLY": "H1",
    "H1S": "H1",
    "M30": "M30", "30M": "M30", "M30S": "M30",
    "M15": "M15", "15M": "M15", "M15S": "M15",
    "M5": "M5", "5M": "M5", "M5S": "M5",
    "M3": "M3", "3M": "M3", "M3S": "M3",
    "M1": "M1", "1M": "M1", "M1S": "M1",
}


_TF_ALIASES.update({
    "4HOUR": "H4", "FOURHOUR": "H4", "4HOURS": "H4",
    "1HOUR": "H1", "ONEHOUR": "H1",
    "1DAY": "D1", "ONEDAY": "D1",
    "15MINUTE": "M15", "FIFTEENMINUTE": "M15",
    "5MINUTE": "M5", "FIVEMINUTE": "M5",
    "30MINUTE": "M30", "THIRTYMINUTE": "M30",
    "1MINUTE": "M1", "ONEMINUTE": "M1",
})
_TF_FILLER = frozenset((
    "THE", "CHART", "TIMEFRAME", "TF", "USD", "XAU",
    "XAUUSD", "GOLD", "CLOCK", "READ"))


def _canon_tf(value) -> str:
    # Phrase / affix clocks are the same clock (judge12a:
    # "daily chart", "the daily", "4 hour", "D1_usd"
    # chart dissent dropped out of the aggregate check).
    # perf22c: an exact uppercase-alnum alias key is its
    # own single token, canon-upper is itself.
    if type(value) is str and value.isalnum() \
            and value.isupper() and value in _TF_ALIASES:
        return _TF_ALIASES[value]
    _text = _dress_text(value)
    if _text is not None:
        tokens = [_canon_label(t).upper() for t in
                  re.findall(r"[^\W_]+",
                             _decode_encoded(_text),
                             flags=re.UNICODE)]
        kept = [t for t in tokens if t not in _TF_FILLER]
        for cand in ("".join(kept), "".join(tokens)):
            if cand in _TF_ALIASES:
                return _TF_ALIASES[cand]
        # Encoded clock dress (judge14a): a Morse "D1"
        # chart dissent dropped out of the aggregate check.
        for _canon in _dress_canons(_text.strip()):
            if _canon.upper() in _TF_ALIASES:
                return _TF_ALIASES[_canon.upper()]
    canon = _canon_label(value).upper()
    return _TF_ALIASES.get(canon, canon)


def _snapshot_chart_read(read):
    """One chart read frozen before any callback runs: a
    plain dict snapshot, or a bare clone carrying a plain
    snapshot of the object's stored fields — a sibling
    read's to_dict (or the entry frame's tail) mutating
    this read mid-scan flipped its dissent to support
    (judge11a TOCTOU)."""
    if _stored_mapping(read) is not None:
        snap = _snapshot_plain(read)
        if _is_type(snap, dict):
            _raw_bias = _dict(read).get("bias")
            if _raw_bias is not None \
                    and snap.get("bias") is None:
                # Dress bias the plain snapshot erased:
                # keep its stated value as a marker so a
                # duplicate contradiction still reads.
                _present, _value = _stated_bias(_raw_bias)
                snap["bias"] = str(_value) \
                    if _value is not None else "unreadable"
        # Dressed duplicate bias key beside the exact
        # bias: unreadable, never absent (judge13a).
        _plain_read = _dict(read)
        if _has_unreadable(_plain_read) and _is_type(
                snap, dict):
            snap["bias"] = _UNREADABLE
        return snap
    # Clone stored fields only, no descriptor access yet
    # (judge14a): the descriptor/to_dict callback runs at
    # clean time on this clone, after every other evidence
    # container is frozen; its backing store is the
    # snapshot, so a sibling/frame callback flipping the
    # original cannot rewrite the stated bias.
    try:
        fields = vars(read)
    except Exception:  # noqa: BLE001 - no fields
        fields = {}
    if _is_type(fields, dict):
        try:
            clone = object.__new__(type(read))
            clone.__dict__.update(
                {k: _snapshot_plain(v)
                 for k, v in dict.items(fields)
                 if isinstance(k, str)})
            _raw_bias = _dict(fields).get("bias")
            if _raw_bias is not None \
                    and clone.__dict__.get("bias") is None:
                _present, _value = _stated_bias(_raw_bias)
                clone.__dict__["bias"] = str(_value) \
                    if _value is not None else "unreadable"
            return clone
        except Exception:  # noqa: BLE001 - keep original
            return read
    return read


def _snapshot_chart_container(chart_reads) -> dict:
    # Descriptor access on a chart read is a foreign
    # callback; it poisoned the vocabularies before the
    # measurement snapshot in measure (judge13a).
    with _vocab_guard():
        return {tf: _snapshot_chart_read(read)
                for tf, read in _dict(chart_reads).items()}


def _clean_chart_reads_inner(chart_reads) -> dict:
    """Per-TF chart reads as plain data: a forged read object
    whose to_dict raises / returns junk is absent evidence,
    never a crash and never an unjournalable record."""
    if isinstance(chart_reads, dict) \
            and dict.__len__(chart_reads) > 64:
        # Oversized container is absent evidence, never a
        # truncated scan that drops a late dissenting TF
        # (judge9a container truncation).
        return {}
    out = {}
    stated_bias = {}
    # Snapshot every read before any to_dict callback: a
    # forged read mutating the container — or a sibling
    # read's stored bias — mid-scan must not rewrite which
    # reads journal (judge7a/11a).
    entries = [(tf, _snapshot_chart_read(read))
               for tf, read in _islice(
                   _dict(chart_reads).items(), 64)]
    for tf, read in entries:
        tf = _exact_str(tf)
        if tf is None or not tf.strip():
            continue
        try:
            plain = read.to_dict() \
                if hasattr(read, "to_dict") else read
        except (Exception, SystemExit):  # noqa: BLE001, S112
            # A forged callback raising SystemExit is absent
            # evidence, not a process exit (judge9a);
            # KeyboardInterrupt still propagates.
            continue
        if not _is_type(plain, dict):
            # Descriptor/namespace chart read (judge14a):
            # bias stated as an attribute on the frozen
            # clone is the chart's stated bias.
            plain = _object_fields(plain, (
                "bias", "side", "direction", "signal",
                "position", "stance", "action", "decision",
                "verdict", "phase", "tf")) or plain
        if isinstance(plain, dict):
            # One identity per clock: " d1 " / "D1" / "daily"
            # / a truncation twin are the same TF — first
            # voice wins, never a silent overwrite (judge5a).
            canon = _canon_tf(tf)
            key = canon if canon in _ALL_TFS \
                else _redact_secrets(tf.strip())[:16]
            # The bias as stated, before _deep dress-strips
            # it: a duplicate Decimal(-1) beside +1 read as
            # absent and the dissent dropped (judge11a).
            plain_d = _dict(plain)
            new_stated = _stated_bias(plain_d.get("bias")) \
                if "bias" in plain_d else (False, None)
            # Nested wrapper bias (judge12a): stated only
            # under meta/execution, or contradicting the
            # top-level bias, is the chart's stated bias /
            # a contradiction -- never absent beside a
            # support aggregate.
            for _inner in _nested_dicts(plain_d):
                if "bias" not in _inner or _inner.get(
                        "bias") is None:
                    continue
                _nested_stated = _stated_bias(
                    _inner.get("bias"))
                if not new_stated[0]:
                    new_stated = _nested_stated
                    plain = dict(plain_d)
                    plain["bias"] = _nested_stated[1] \
                        if _nested_stated[1] is not None \
                        else "unreadable"
                elif _nested_stated[1] != new_stated[1] \
                        or _nested_stated[1] is None:
                    new_stated = (True, None)
                    plain = dict(plain_d)
                    plain["bias"] = None
            # Synonym twin beside/instead of bias
            # (judge14a): side/direction/decision stating
            # the opposite, or a dressed abstain, makes the
            # chart bias unreadable; a lone stated side is
            # the chart's stated bias.
            _twin_direction = new_stated[1] \
                if new_stated[0] and new_stated[1] else 0
            if _mapping_twin_bad(
                    plain_d, _twin_direction,
                    core_key="bias"):
                new_stated = (True, None)
                plain = dict(plain_d)
                plain["bias"] = None
            elif not new_stated[0]:
                for _twin_key in ("side", "direction",
                                  "signal", "position",
                                  "stance", "action"):
                    if _twin_key in plain_d:
                        _stated = _stated_direction(
                            plain_d.get(_twin_key))
                        if _stated:
                            new_stated = (True, _stated)
                            plain = dict(plain_d)
                            plain["bias"] = _stated
                            break
            if key not in out:
                out[key] = _deep(plain)
                stated_bias[key] = new_stated
            elif canon in _ALL_TFS:
                # A duplicate TF contradicting itself is
                # dissent, not first-voice-wins (judge10a:
                # D1 bias +1 beside encoded D1 bias -1 took
                # on the aggregate the dissent denied).
                old_stated = stated_bias.get(
                    key, (False, None))
                if not old_stated[0] and new_stated[0]:
                    out[key] = _deep(plain)
                    stated_bias[key] = new_stated
                elif new_stated[0] and (
                        not old_stated[0]
                        or new_stated[1] != old_stated[1]
                        or new_stated[1] is None):
                    out[key] = {"bias": None}
                    stated_bias[key] = (True, None)
    return out


def _clean_chart_reads(chart_reads) -> dict:
    with _vocab_guard():
        return _clean_chart_reads_inner(chart_reads)


_PHASES = ("trend", "range", "compression", "choppy",
           "reversal", "unknown")
_DISP = ("absent", "none", "weak", "strong")
_ACC = ("absent", "forming", "rejected", "accepted")
_FT = ("absent", "held", "failed", "returned")


def _enum(value, allowed, default):
    # Encoded/respelled enum is the state a reader sees
    # (judge10a): "%73trong" displacement read as absent
    # while its read voted.  Plural and reversed spellings
    # are the same state too (judge11a: "faileds" erased a
    # follow-through dissent read).
    # perf22c: an exact state of a known vocabulary is
    # its own first match (pinned per state in tests).
    if type(value) is str and value in allowed and (
            allowed is _DISP or allowed is _ACC
            or allowed is _FT or allowed is _PHASES):
        return value
    canon = _canon_label(value)
    for state in allowed:
        state_canon = _canon_label(state)
        if canon in (state_canon, state_canon + "s",
                     state_canon + "es", state_canon[::-1]):
            return state
    # Plain-English phrase states (judge12a: "failed
    # follow through" erased a dissent read, "very
    # strong" hid behind an absent displacement while
    # its read voted on a weak leg).
    _text = _dress_text(value)
    if _text is not None:
        filler = {"very", "really", "followthrough",
                  "follow", "through", "displacement",
                  "acceptance", "by", "closes", "close",
                  "at", "the", "level", "firm", "price"}
        tokens = [_canon_label(t) for t in re.findall(
            r"[^\W_]+", _decode_encoded(_text),
            flags=re.UNICODE)]
        kept = [t for t in tokens if t not in filler]
        for token in kept:
            for state in allowed:
                state_canon = _canon_label(state)
                if token in (state_canon, state_canon + "s",
                             state_canon + "es",
                             state_canon[::-1]):
                    return state
        # Encoded state dress (judge14a): a Morse "failed"
        # follow-through erased its dissent read.
        for _canon in _dress_canons(_text.strip()):
            for state in allowed:
                state_canon = _canon_label(state)
                if _canon in (state_canon,
                              state_canon + "s",
                              state_canon + "es",
                              state_canon[::-1]):
                    return state
    return default


def _word_or_none(value):
    value = _exact_str(value)
    if value is not None and value.strip():
        return _redact_secrets(value.strip())[:128]
    return None


def _chart_biases(cleaned: dict) -> dict:
    """TF -> stated bias from cleaned chart reads.  A bias
    field that is not exactly -1/0/+1 is a contradictory
    stated field, recorded as None so it cannot agree."""
    out = {}
    for tf, read in _dict(cleaned).items():
        if tf not in _ALL_TFS or not _is_type(read, dict):
            continue
        read = _dict(read)
        if "bias" not in read:
            continue
        bias = _exact_f(read.get("bias"))
        out[tf] = int(bias) if bias in (-1.0, 0.0, 1.0) else None
    return out


def _tf_chart_consistent(agg, direction, cleaned,
                         oversized=False) -> bool:
    """The TF aggregate against the per-TF chart reads it
    summarises (judge9a): agree/conflict are relative to the
    candidate direction, so every stated chart bias must sit
    on its own side of the aggregate — a dissenting chart
    read omitted from, or flipped inside, the aggregate is
    dissent dropped.  No stated biases (snapshot aggregate,
    hand-built reads) keeps the aggregate-only contract."""
    if oversized:
        return False
    if not direction:
        return True
    biases = _chart_biases(cleaned)
    if not biases:
        return True
    agg = _agg_dict(agg)
    sides = {}
    for key in ("agree", "conflict"):
        vals = agg.get(key)
        rows = _set_items(vals, 64)
        if rows is None:
            rows = _seq_items(vals, 64)
        if rows is None:
            return False
        sides[key] = {_canon_tf(v) for v in rows
                      if _dress_text(v) is not None}
    for tf, bias in biases.items():
        if bias is None:
            return False
        if bias == direction and tf not in sides["agree"]:
            return False
        if bias == -direction and tf not in sides["conflict"]:
            return False
        if bias == 0 and (tf in sides["agree"]
                          or tf in sides["conflict"]):
            return False
    return True


def _parse_regime_label(label) -> dict:
    """The bedrock label is ``direction/structure/volatility/
    phase/session`` (live/regime.py ``label()``).  Parse what is
    there; absent parts stay None — never guessed."""
    out = {"direction": None, "structure": None,
           "volatility": None, "phase": None, "session": None}
    label = _exact_str(label)
    if not label:
        # str() of a forged label object crashed the
        # measurement; a non-string label is absent.
        return out
    # Separator respellings are the same label a reader
    # sees ("down.trend..." bypassed the direction read,
    # judge8a); underscores stay (clean_trend is one word).
    parts = [p for p in re.split(
        r"[/|.\s]+",
        _decode_encoded(label[:256]).strip()) if p]
    for key, part in zip(out, parts):
        out[key] = part[:64] or None
    return out


def _structure_class(regime: dict, inferred: dict) -> str:
    structure = _dict(regime).get("structure") \
        or _dict(inferred).get("regime") or ""
    structure = _canon_label(structure)
    if structure in ("cleantrend", "breakout", "trend"):
        return "trend"
    if structure in ("range", "compression", "choppy",
                     "reversal"):
        return structure
    return "unknown"


def _bias_alignment(observed: dict, direction: int) -> tuple[int, bool]:
    """(alignment in [-2, +2], d1_opposed) from the recorded HTF
    biases.  Absent bias = no vote, never an assumed one."""
    align = 0
    d1_opposed = False
    for key, is_d1 in (("bias_d1", True), ("bias_h4", False)):
        bias = _bias(_dict(observed).get(key))
        if bias is not None:
            if bias == direction:
                align += 1
            else:
                align -= 1
                if is_d1:
                    d1_opposed = True
    return align, d1_opposed


#: The timeframes that define structure for a TF-agreement read.
#: A majority computed without any of these is a lower-TF
#: majority, not a structure read.
_STRUCTURE_TFS = ("D1", "H4", "H1")

#: Reads that are CONTEXT, not the trade's own evidence: the
#: cross-timeframe agreement and the D1+H4 bias.  For a reversal
#: candidate they are evidence, never votes against — the
#: reversal's premise IS disagreement with recent structure.
_CONTEXT_READ_NAMES = ("tf_agreement", "htf_bias",
                       *CENSUS_READ_NAMES)


_ALL_TFS = ("D1", "H4", "H2", "H1", "M30", "M15", "M5",
            "M3", "M1")


def _tf_agreement_votes(tf_agreement, majority: int,
                        direction: int) -> bool:
    """Whether the TF agreement votes its majority: at least
    one structure timeframe (D1/H4/H1) on the MAJORITY side,
    AND the stated majority agrees with the agree/conflict
    counts (agree = with candidate, conflict = against):
    a forged majority contradicting its own lists (1 agree
    vs 5 conflict claiming majority-with) is no vote.  Only
    known TF names count, duplicates once, a TF on both
    sides is no measurement at all."""
    if not majority or not direction:
        return False
    if _agg_nested_bad(tf_agreement, "majority",
                       ("agree", "conflict")):
        return False
    tf_agreement = _agg_dict(tf_agreement)
    # An absent stated majority is no claim (battery87:
    # the agree/conflict-only shape votes by its counts);
    # a stated majority contradicting the judged one is
    # forged and never votes.
    _stated_majority = tf_agreement.get("majority")
    if _has_unreadable(tf_agreement) or (
            _stated_majority is not None
            and _direction(_stated_majority) != majority):
        return False

    def _side(key):
        vals = tf_agreement.get(key)
        rows = _set_items(vals, 64)
        if rows is None:
            rows = _seq_items(vals, 64)
        if rows is None:
            return None
        out = set()
        for v in rows:
            tf = _canon_tf(v) \
                if _dress_text(v) is not None else ""
            if tf not in _ALL_TFS:
                return None
            out.add(tf)
        return out

    agree, conflict = _side("agree"), _side("conflict")
    if agree is None or conflict is None or agree & conflict:
        return False
    if majority == direction:
        if len(agree) <= len(conflict):
            return False
        majority_side = agree
    else:
        if len(conflict) <= len(agree):
            return False
        majority_side = conflict
    return any(tf in majority_side for tf in _STRUCTURE_TFS)


def _confluence_votes(confluence, direction: int) -> int:
    """The confluence direction that may vote, or 0.  Score
    is a piece COUNT (reader/snapshot both write
    len(pieces)): integral, 2..100, and equal to the unique
    pieces when pieces are stated — 1e308 is forged, not
    confluence.  An against vote needs >=2 UNIQUE against
    pieces and, when a score is stated, more against than
    for (the snapshot's symmetric rule)."""
    if _agg_nested_bad(confluence, "direction",
                       ("pieces", "against")):
        return 0
    conf = _agg_dict(confluence)
    if _has_unreadable(conf):
        return 0
    conf_dir = _direction(conf.get("direction"))
    if not conf_dir:
        return 0
    score = _exact_f(conf.get("score"))
    if conf.get("score") is not None and (
            score is None or score != int(score)
            or not 0 <= score <= 100):
        # A stated score in dress (Decimal(1), "1") was
        # ignored and the piece count voted in its place
        # (judge11a): stated evidence unreadable in exact
        # form never votes.
        return 0
    def _piece_canon(a):
        # Encoded piece dress (judge14a): a Morse / NATO /
        # binary "bos" against-piece was unreadable, the
        # confluence dissent was proven false and dropped.
        _raw_piece = _dress_text(a)
        if _raw_piece is not None and (
                " " in _raw_piece.strip()
                or _raw_piece.strip().startswith(
                    ("begin", "xn--", "+"))
                or any("\U0001f1e6" <= ch <= "\U0001f1ff"
                       or ch in _BRAILLE_CHARS
                       for ch in _raw_piece)):
            for _decoded in _decoded_dress(
                    _raw_piece.strip(),
                    unambiguous_only=True):
                _canon = _canon_label(_decoded)
                if _canon and _canon.isascii() \
                        and _canon != _canon_label(a):
                    a = _decoded
                    break
        piece = _canon_label(a).translate(_LEET)
        # Affix / currency twins are the same piece
        # (judge12a: ob + ob_usd / usd_ob / ob2 / xau_ob
        # counted as two pieces and voted).
        _piece_text = _dress_text(a)
        if _piece_text is not None:
            # Tokenise on Unicode word characters, never
            # ASCII-only (b79c): "[^A-Za-z0-9]+" split a
            # homoglyph piece ("оb", "fνg") into its ASCII
            # remainder ("b", "fg") — a second piece that
            # voted beside its own twin, and the non-ASCII
            # guard below never saw it.  A trailing digit
            # run is enumeration ("ob2" = "ob"); a leading
            # or embedded digit is leet spelling ("0b" =
            # "ob"), so strip suffixes before translating,
            # never both ends.
            kept = []
            for t in re.findall(
                    r"[^\W_]+",
                    _decode_encoded(_piece_text),
                    flags=re.UNICODE):
                core = _canon_label(t).rstrip("0123456789")
                if not core or core.strip("0123456789") in (
                        "usd", "xau", "xauusd", "gold",
                        "the", "eur", "gbp"):
                    continue
                kept.append(
                    core.translate(_LEET).lstrip("69"))
            kept = [t for t in kept if t]
            if kept:
                piece = "".join(kept)
        piece = piece.strip("0123456789") or piece
        for _affix in ("xauusd", "usd", "xau", "gold"):
            if piece.startswith(_affix) \
                    and len(piece) > len(_affix):
                piece = piece[len(_affix):]
            elif piece.endswith(_affix) \
                    and len(piece) > len(_affix):
                piece = piece[:-len(_affix)]
        # Plural / synonym spellings are the same piece a
        # reader sees (judge11a: "ob" + "obs", "ob" +
        # "order_block" counted as two pieces and voted).
        if piece.endswith("ies") and len(piece) > 3:
            piece = piece[:-3] + "y"
        elif piece.endswith(("ses", "xes", "ches", "shes")):
            piece = piece[:-2]
        elif piece.endswith("s") and not piece.endswith("ss") \
                and len(piece) > 2:
            piece = piece[:-1]
        return {"orderblock": "ob",
                "fairvaluegap": "fvg",
                "breakofstructure": "bos",
                "changeofcharacter": "choch"}.get(piece, piece)

    def _pieces_of(key):
        """Normalised unique piece names, or None when the
        stated aggregate is junk: a bare string / dict / junk
        entries are stated evidence in an unreadable shape --
        ignoring them voted through stated opposition, and
        one piece spelled "a"/" A " counted twice (judge4a)."""
        raw = conf.get(key)
        if raw is None:
            return set()
        rows = _set_items(raw, 256)
        if rows is None:
            rows = _seq_items(raw, 256)
        if rows is None:
            return None
        out = set()
        for a in rows:
            piece = _piece_canon(a)
            # A piece identity that still carries non-ASCII
            # letters is an unreadable spelling, not a second
            # piece: stated evidence in a shape we cannot
            # canonicalise never votes (intel6c).
            if not piece or not piece.isascii():
                return None
            # A reversed spelling is the same piece
            # ("bo" beside "ob"), never a second vote.
            # Caesar / atbash / ROT47 twins likewise
            # (judge14a: an encoded twin counted twice).
            _twins = {piece[::-1]}
            _twins.update(
                _canon_label(_candidate)
                for _candidate in _decoded_dress(piece))
            if not (_twins & out):
                out.add(piece)
        return out

    pieces = _pieces_of("pieces")
    against_set = _pieces_of("against")
    if pieces is None or against_set is None:
        return 0
    if pieces & against_set or any(
            a[::-1] in pieces for a in against_set):
        # A piece stated on BOTH sides is a contradictory
        # aggregate (the producers emit disjoint sets by
        # construction): double-counted, it voted through
        # its own opposition (judge5a).
        return 0
    if pieces:
        if score is not None and int(score) != len(pieces):
            return 0
        if score is None:
            score = float(len(pieces))
    against_n = len(against_set)
    if direction and conf_dir == -direction:
        if against_n < 2:
            return 0
        if score is not None and against_n <= score:
            return 0
        return conf_dir
    if score is None or score < 2:
        return 0
    if against_n and score <= against_n:
        return 0
    return conf_dir


# ------------------------------------------------------------ the measurement
#: How many recent entry-clock candles ride the chart read.
#: A presentation window, not a decision input — the verdict
#: never counts these bars; they are the record's evidence
#: of the chart at decision time.
CHART_BARS = 12


def _clean_bars(bars) -> list[dict]:
    """Chart bars as journalable evidence only: envelope
    prices forming a possible candle (low <= open/close
    <= high), one stamp type, stamps strictly increasing,
    at most the presentation window.  A hand-built
    structure journaled 1e308/-5/NaN bars and an impossible
    high<low candle rode the measured chart (judge7a)."""
    # perf21c: an exact list of exact dicts with exact str
    # keys snapshots to itself row by row (_dict is the
    # identity there) — skip the copies.  Any other shape
    # keeps the stored-storage read.
    _exact_rows = type(bars) is list \
        and list.__len__(bars) <= 1000 and all(
            type(row) is not dict
            or all(type(k) is str for k in row)
            for row in bars)
    rows = bars if _exact_rows else (
        _seq_items(bars, 1000) if isinstance(
            bars, (list, tuple)) else None)
    if rows is None:
        return []
    out = []
    stamp_type = None
    last_stamp = None
    for row in rows:
        if not isinstance(row, dict):
            continue
        if not _exact_rows:
            row = _dict(row)
        stamp = row.get("t")
        if isinstance(stamp, bool) or not isinstance(
                stamp, (str, int)):
            continue
        if isinstance(stamp, str):
            stamp = str.__str__(stamp)[:64]
            if not stamp:
                continue
        else:
            stamp = int.__int__(stamp)
            if not 0 <= stamp <= 253402300799:
                # A 10**30 stamp is no bar time a chart
                # printed (judge8a unbounded stamp).
                continue
        prices = [_price_f(row.get(k)) for k in "ohlc"]
        if any(v is None for v in prices):
            continue
        open_, high, low, close = prices
        # Rounding to cents in _chart_bars can push open/
        # close a cent outside the rounded range.
        if not (low - 0.011 <= open_ <= high + 0.011
                and low - 0.011 <= close <= high + 0.011
                and low <= high + 0.011):
            continue
        if stamp_type is None:
            stamp_type = type(stamp)
        elif type(stamp) is not stamp_type \
                or stamp <= last_stamp:
            continue
        last_stamp = stamp
        out.append({"t": stamp, "o": open_, "h": high,
                    "l": low, "c": close})
    return out[-CHART_BARS:]


def _chart_bars_fast(frame):
    """perf21c exact-frame path for _chart_bars, or None to
    fall back: an exact pandas DataFrame whose OHLC columns
    are unique float64/int64 — iterrows upcasts those to the
    same float64 values to_numpy(dtype=float) reads, so the
    bars are byte-identical without 12 Series constructions.
    Any other shape (subclass, duplicate/object/bool/wide
    columns, a fake frame) keeps the original iterrows read."""
    try:
        import pandas as _pd
        if type(frame) is not _pd.DataFrame:
            return None
        columns = list(frame.columns)
        if any(columns.count(k) != 1 for k in
               ("open", "high", "low", "close")):
            return None
        cols = []
        for k in ("open", "high", "low", "close"):
            series = frame[k]
            if series.dtype.kind not in "fi" \
                    or series.dtype.itemsize != 8:
                return None
            cols.append(series.to_numpy(dtype=float)[-CHART_BARS:])
        index = list(frame.index[-CHART_BARS:])
        out = []
        for pos, idx in enumerate(index):
            stamp = (idx.isoformat() if hasattr(idx, "isoformat")
                     else pos)
            if not isinstance(stamp, (str, int)) \
                    or isinstance(stamp, bool):
                stamp = pos
            prices = [_price_f(col[pos]) for col in cols]
            if any(v is None for v in prices):
                continue
            if not (prices[2] <= prices[0] <= prices[1]
                    and prices[2] <= prices[3] <= prices[1]):
                continue
            out.append({
                "t": stamp[:64] if isinstance(stamp, str)
                else stamp,
                "o": round(prices[0], 2),
                "h": round(prices[1], 2),
                "l": round(prices[2], 2),
                "c": round(prices[3], 2),
            })
        return _clean_bars(out)
    except (Exception, SystemExit):  # noqa: BLE001
        return None


def _chart_bars_inner(frame) -> list[dict]:
    """The entry-clock frame's recent candles as plain data
    (most recent last): time, open, high, low, close.  The
    chart the record carries — the bars themselves, not just
    the computed numbers.  [] when there is no frame."""
    if frame is None:
        return []
    fast = _chart_bars_fast(frame)
    if fast is not None:
        return fast
    try:
        tail = frame.tail(CHART_BARS)
        out = []
        for pos, (idx, row) in enumerate(tail.iterrows()):
            # A timestamp index reads as ISO; anything else
            # (a RangeIndex, a plain int) reads as its position.
            stamp = (idx.isoformat() if hasattr(idx, "isoformat")
                     else pos)
            if not isinstance(stamp, (str, int)) \
                    or isinstance(stamp, bool):
                stamp = pos
            # A poison candle (inf / 1e308 / NaN / negative)
            # is no chart evidence: dropped, never journaled
            # (judge6a).  A dict row reads its storage, and
            # an impossible candle (high < low, close
            # outside the range) is dropped too (judge7a).
            if isinstance(row, dict):
                row = _dict(row)
            prices = [_price_f(row[k]) for k in
                      ("open", "high", "low", "close")]
            if any(v is None for v in prices):
                continue
            if not (prices[2] <= prices[0] <= prices[1]
                    and prices[2] <= prices[3] <= prices[1]):
                continue
            out.append({
                "t": stamp[:64] if isinstance(stamp, str)
                else stamp,
                "o": round(prices[0], 2),
                "h": round(prices[1], 2),
                "l": round(prices[2], 2),
                "c": round(prices[3], 2),
            })
        return _clean_bars(out)
    except (Exception, SystemExit):  # noqa: BLE001
        # read as candles is no chart, never a crash: the
        # reaction reads are absent with it, and the chart
        # is absent with them.
        return []


def _chart_bars(frame) -> list[dict]:
    with _vocab_guard():
        return _chart_bars_inner(frame)


def _stored_fields(structure) -> dict:
    """The structure's STORED fields, bypassing subclass
    property overrides: a lying/flipping property claimed
    reads the verdict took on while the journal recorded
    the dissent (judge6a TOCTOU)."""
    try:
        fields = vars(structure)
    except TypeError:
        return {}
    return dict(fields) if isinstance(fields, dict) else {}


def _snapshot_structure(structure) -> DecisionStructure:
    """A plain DecisionStructure carrying only stored field
    values (defaults for anything never stored)."""
    stored = _stored_fields(structure)
    plain = DecisionStructure()
    for name in plain.__dataclass_fields__:
        if name in stored:
            object.__setattr__(plain, name, stored[name])
    return plain


@dataclass
class DecisionStructure:
    """The market's own measured evidence at decision time —
    the one object the verdict reads.  Every field is a
    measurement (from the bars, the zones, the Asymmetry
    score, the HTF biases) or None (absent, never invented).

    ``reads`` is the verdict's raw material: one entry per
    measured read — (name, direction, note) — where direction
    is +1 (favours LONG), -1 (favours SHORT) or 0 (no read).
    The verdict is the scenarios competing on them: the
    scenario with more reads behind it is the one the
    evidence supports.  It never re-weighs them.  A take
    needs at least 2 measured reads (a count floor on the
    reads, not a threshold on any one read).  The Asymmetry
    score and floor are recorded as evidence only, never a
    vote; a leg retraced exactly to the entry level is a
    pullback TO the level ("returned"), not a failure."""
    # Reaction reads from the entry-clock bars (when frames given).
    displacement: str = "absent"  # absent | none | weak | strong
    displacement_direction: int = 0
    displacement_atr: float | None = None
    acceptance: str = "absent"  # absent | forming | rejected | accepted
    acceptance_direction: int = 0
    acceptance_closes: int = 0
    follow_through: str = "absent"  # absent | held | failed | returned
    follow_through_direction: int = 0
    retracement_frac: float | None = None
    # Structure reads (from the funnel's measured evidence).
    phase: str = "unknown"  # trend | range | compression | choppy | reversal | unknown
    bias_d1: int | None = None
    bias_h4: int | None = None
    asymmetry_total: float | None = None
    asymmetry_floor: float | None = None
    asymmetry_flipped: bool = False
    room_r: float | None = None
    session: str | None = None
    adr_pct: float | None = None
    # The current MarketSituation contribution, when one was
    # read into the evidence: recorded in the market-state
    # picture, never a vote on the verdict.
    situation: dict | None = None
    # The D1+H4 anchor (gs-core v0.3 port — relations.rs): the one
    # cross-timeframe rule the data supports, as a NAMED reading on
    # the record — side / strength / the biases it read / the action
    # relative to the candidate / the reason in words.  NEVER a
    # vote: the htf_bias read already votes the D1+H4 agreement
    # once (see measure_decision_structure).  Always a dict once
    # measured (None only on a hand-built structure — see
    # verdict_from_structure, which derives it then).
    anchor: dict | None = None
    # The audit-P1 market-context snapshot (execution/
    # market_context.py), when the runner built one for this
    # judgment: the versioned snapshot digest + the usage record
    # (which relationships were used / ignored / irrelevant, with
    # the reason) + which source fed the verdict's aggregates and
    # biases.  The snapshot's aggregates join ``reads`` like the
    # reader's do (see measure_decision_structure); the usage
    # record is the evidence of what the context did.
    market_context: dict | None = None
    entry_level: float | None = None
    stop_level: float | None = None
    target_level: float | None = None
    # The Paul reader's per-TF chart reads (TF -> ChartRead
    # dict), TF agreement and confluence read, when the reader
    # was run for this candidate.  Recorded as evidence on the
    # structure; the two aggregate reads (tf_agreement,
    # confluence) join ``reads`` as measured reads when they
    # vote (see measure_decision_structure) — the per-TF reads
    # themselves ride here for the journal, not as votes.
    chart_reads: dict = field(default_factory=dict)
    tf_agreement: dict = field(default_factory=dict)
    confluence: dict = field(default_factory=dict)
    # The recent entry-clock candles (the chart the record
    # carries) and the clock they belong to.  [] / None when
    # there was no frame — the reaction reads are absent
    # then, and the chart is absent with them, never invented.
    bars: list = field(default_factory=list)
    chart_tf: str | None = None
    # The census contribution (execution/census_reads.py): which
    # census families voted as reads and which stayed recorded-only
    # and why.  None when the evidence carried no census at all.
    census: dict | None = None
    reads: list = field(default_factory=list)

    def reads_for(self, direction: int) -> list:
        return [r for r in _clean_reads(
            _stored_fields(self).get("reads"))
            if r[1] == direction]

    def reads_against(self, direction: int) -> list:
        return [r for r in _clean_reads(
            _stored_fields(self).get("reads"))
            if r[1] == -direction]

    def to_dict(self) -> dict:
        """The chart read, plain data — the record's
        evidence, verbatim (the same evidence the verdict
        reads)."""
        if type(self) is not DecisionStructure:
            # Stored fields only, read once: a flipping
            # property crashed / rewrote the record.
            return DecisionStructure.to_dict(
                _snapshot_structure(self))
        # Scalar fields snapshot before chart callbacks:
        # a to_dict mutating bias/displacement/session on
        # the original journaled the mutation beside reads
        # materialised before it (judge10a TOCTOU).
        self = _snapshot_structure(self)  # noqa: PLW0642
        _closes = _exact_f(self.acceptance_closes)
        # Every plain field is materialised BEFORE the
        # chart-read to_dict callbacks run: a forged chart
        # read mutated tf_agreement mid-journal and the
        # record contradicted the verdict's evidence
        # (judge7a callback TOCTOU).
        _bars = _clean_bars(self.bars)
        _entry_level = _price_f(self.entry_level)
        if _entry_level and _bars and any(
                not _entry_level / 20 <= bar["c"]
                <= _entry_level * 20 for bar in _bars):
            # Foreign-scale bars beside the gold entry are
            # another instrument's chart (judge11a: 39.0
            # bars journaled beside a 3900 entry).
            _bars = []
        _reads = [{"name": r[0], "direction": r[1],
                   "note": r[2]}
                  for r in _clean_reads(self.reads)]
        _tf_agreement = _deep(_dict(self.tf_agreement))
        _confluence = _deep(_dict(self.confluence))
        _anchor = _deep(self.anchor) \
            if isinstance(self.anchor, dict) else None
        _situation = _deep(self.situation) \
            if isinstance(self.situation, dict) \
            and self.situation else None
        _market_context = _deep(self.market_context) \
            if isinstance(self.market_context, dict) \
            and self.market_context else None
        _census = _deep(self.census) \
            if isinstance(self.census, dict) \
            and self.census else None
        _chart_reads = _clean_chart_reads(self.chart_reads)
        out = {
            "displacement": _enum(self.displacement, _DISP,
                                  "absent"),
            # Absent reaction, absent fields (judge9a): a
            # stated direction/closes/retracement behind an
            # "absent" reaction journaled a measurement the
            # record denies making.
            "displacement_direction": (
                _direction(self.displacement_direction)
                if _enum(self.displacement, _DISP, "absent")
                != "absent" else 0),
            "displacement_atr": (
                _bounded_f(self.displacement_atr, 0.0, 1e4)
                if _enum(self.displacement, _DISP, "absent")
                != "absent" else None),
            "acceptance": _enum(self.acceptance, _ACC, "absent"),
            "acceptance_direction": (
                _direction(self.acceptance_direction)
                if _enum(self.acceptance, _ACC, "absent")
                != "absent" else 0),
            "acceptance_closes": (
                int(_closes)
                if _enum(self.acceptance, _ACC, "absent")
                != "absent"
                and _closes is not None
                and _closes == int(_closes)
                and 0 <= _closes <= 1000
                else 0),
            "follow_through": _enum(self.follow_through, _FT,
                                    "absent"),
            "follow_through_direction": (
                _direction(self.follow_through_direction)
                if _enum(self.follow_through, _FT, "absent")
                != "absent" else 0),
            "retracement_frac": (
                _bounded_f(self.retracement_frac, 0.0, 100.0)
                if _enum(self.follow_through, _FT, "absent")
                != "absent" else None),
            "phase": _enum(self.phase, _PHASES, "unknown"),
            "bias_d1": _bias_journal(self.bias_d1),
            "bias_h4": _bias_journal(self.bias_h4),
            "asymmetry_total": _bounded_f(self.asymmetry_total, -1e6, 1e6),
            "asymmetry_floor": _bounded_f(self.asymmetry_floor, -1e6, 1e6),
            "asymmetry_flipped": self.asymmetry_flipped is True,
            "room_r": _bounded_f(self.room_r, -1000.0, 1000.0),
            "session": _word_or_none(self.session),
            "adr_pct": _bounded_f(self.adr_pct, 0.0, 10000.0),
            "entry_level": _price_f(self.entry_level),
            "stop_level": _price_f(self.stop_level),
            "target_level": _price_f(self.target_level),
            "chart": {"tf": _word_or_none(self.chart_tf),
                      "bars": _bars},
            "reads": _reads,
            "chart_reads": _chart_reads,
            "tf_agreement": _tf_agreement,
            "confluence": _confluence,
            "anchor": _anchor,
        }
        if _situation is not None:
            out["situation"] = _situation
        if _market_context is not None:
            out["market_context"] = _market_context
        if _census is not None:
            out["census"] = _census
        return out


# The reaction measure lives in live/displacement.py (the one
# definition in the repo) — the verdict and the per-TF chart
# read both call it, so a level is answered the same way on
# every clock.  Moved verbatim (Paul reader, slice 2).
from ..live.displacement import measure_reaction as _measure_reaction


def measure_decision_structure(*, candidate: dict,
                               evidence: dict | None,
                               context: dict | None,
                               frames: dict | None = None,
                               entry_tf: str | None = None,
                               decision: dict | None = None,
                               reader: dict | None = None
                               ) -> DecisionStructure:
    """Measure the market's own evidence at decision time.
    ``frames`` (TF -> bar frame) is the live path's bars;
    without them the reaction reads are absent and the
    verdict reads the funnel's measured structure only —
    never invented.  ``entry_tf`` is the playbook's own
    entry clock; the reaction is read on that frame.
    ``decision`` is the gate stack's floor result — its
    Asymmetry floor/total ride the measurement as evidence
    (the floor the funnel itself set), never as a verdict
    input.  ``reader`` is the Paul reader's measurement for
    this candidate — {"chart_reads": {TF: ChartRead},
    "tf_agreement": {...}, "confluence": {...}} — when the
    reader ran.  Its two aggregate reads join ``reads`` as
    measured reads when they vote (a strict TF majority, a
    confluence score >= 2): the take rule stays "at least 2
    measured reads + the reaction answering" — the reader's
    aggregates are measured reads like displacement or
    acceptance, not a redefinition of the rule and not a
    veto.  The per-TF reads ride the structure for the
    journal; the verdict's reaction stays the entry-TF one.
    """
    # Plain snapshots before any foreign callback (frame,
    # chart-read to_dict) can mutate the caller's records
    # mid-measurement (judge7a).  Chart reads are frozen
    # first (judge11a: the entry frame's tail callback
    # flipped a chart dissent before it was cleaned), and
    # stated biases / aggregate container shapes are read
    # from the originals before the plain snapshot
    # dress-strips them (a Decimal bias became absent and
    # the surviving support bias minted the htf read).
    _chart_reads_raw = _snapshot_chart_container(
        _dict(reader).get("chart_reads"))
    _orig_evidence = _dict(evidence)
    _orig_observed = _dict(_dict(evidence).get("observed"))
    _orig_mc = _dict(_dict(evidence).get("market_context"))
    _orig_reader = _dict(reader)
    _candidate_nested = _candidate_nested_bad(candidate)
    # Duplicate dressed key in any claim container
    # (judge13a): unreadable evidence, no reads mint.
    _dup_bad = any(_has_unreadable(_orig) for _orig in (
        _orig_evidence, _orig_observed, _orig_mc,
        _orig_reader))

    def _agg_unreadable(agg, keys):
        plain = _agg_dict(agg)
        return _has_unreadable(plain) or (
            agg is not None and not _is_type(agg, dict)
            and bool(plain)) or any(
            plain.get(k) is not None and not _is_type(
                plain.get(k),
                (list, tuple, set, frozenset))
            for k in keys)

    def _score_dress(agg):
        agg = _agg_dict(agg)
        return agg.get("score") is not None \
            and _exact_f(agg.get("score")) is None

    _reader_agg_bad = {
        "tf_agreement": _agg_unreadable(
            _orig_reader.get("tf_agreement"),
            ("agree", "conflict")),
        "confluence": _agg_unreadable(
            _orig_reader.get("confluence"),
            ("pieces", "against"))
        or _score_dress(_orig_reader.get("confluence"))}
    _mc_agg_bad = {
        "tf_agreement": _agg_unreadable(
            _orig_mc.get("tf_agreement"),
            ("agree", "conflict")),
        "confluence": _agg_unreadable(
            _orig_mc.get("confluence"),
            ("pieces", "against"))
        or _score_dress(_orig_mc.get("confluence"))}
    candidate = _snapshot_guarded(candidate)
    candidate = candidate if _is_type(candidate, dict) else {}
    evidence = _snapshot_guarded(evidence)
    evidence = evidence if _is_type(evidence, dict) else {}
    context = _snapshot_guarded(context)
    context = context if _is_type(context, dict) else {}
    decision = _snapshot_guarded(decision)
    reader = _snapshot_guarded(reader)
    reader = reader if _is_type(reader, dict) else {}
    reader["chart_reads"] = _chart_reads_raw
    # An aggregate whose stated lists arrive in an
    # unreadable container (generator / dict / bare
    # string) is usable-but-non-voting and still masks
    # the other source: ignoring the container voted
    # through the opposition it stated (judge11a).
    for _agg, _bad, _target in (
            ("tf_agreement", _reader_agg_bad, reader),
            ("confluence", _reader_agg_bad, reader)):
        if _bad[_agg]:
            _core = _direction(_agg_dict(
                _orig_reader.get(_agg)).get(
                    "majority" if _agg == "tf_agreement"
                    else "direction")) or 1
            _target[_agg] = (
                {"majority": _core, "agree": [],
                 "conflict": []}
                if _agg == "tf_agreement" else
                {"direction": _core, "score": 0,
                 "pieces": [], "against": []})
    if isinstance(evidence.get("market_context"), dict):
        for _agg in ("tf_agreement", "confluence"):
            if _mc_agg_bad[_agg]:
                _core = _direction(_agg_dict(
                    _orig_mc.get(_agg)).get(
                        "majority" if _agg == "tf_agreement"
                        else "direction")) or 1
                evidence["market_context"][_agg] = (
                    {"majority": _core, "agree": [],
                     "conflict": []}
                    if _agg == "tf_agreement" else
                    {"direction": _core, "score": 0,
                     "pieces": [], "against": []})
    # Nested wrapper aggregate contradiction (judge12a):
    # usable-but-non-voting, still masks the other source.
    for _agg, _core_key, _lists in (
            ("tf_agreement", "majority",
             ("agree", "conflict")),
            ("confluence", "direction",
             ("pieces", "against"))):
        _reader_nested_bad = _agg_nested_bad(
            _orig_reader.get(_agg), _core_key, _lists) or any(
            _is_type(_inner.get(_agg), dict)
            and _agg_nested_bad(
                {**_agg_dict(_orig_reader.get(_agg)),
                 "meta": _inner.get(_agg)},
                _core_key, _lists)
            for _inner in _nested_dicts(_orig_reader))
        if _reader_nested_bad:
            _core = _direction(_agg_dict(
                _orig_reader.get(_agg)).get(_core_key)) or 1
            reader[_agg] = (
                {"majority": _core, "agree": [],
                 "conflict": []}
                if _agg == "tf_agreement" else
                {"direction": _core, "score": 0,
                 "pieces": [], "against": []})
        _mc_nested_bad = _agg_nested_bad(
            _orig_mc.get(_agg), _core_key, _lists) or any(
            _is_type(_inner.get(_agg), dict)
            and _agg_nested_bad(
                {**_agg_dict(_orig_mc.get(_agg)),
                 "meta": _inner.get(_agg)},
                _core_key, _lists)
            for _inner in _nested_dicts(_orig_mc))
        if isinstance(evidence.get("market_context"), dict) \
                and _mc_nested_bad:
            _core = _direction(_agg_dict(
                _orig_mc.get(_agg)).get(_core_key)) or 1
            evidence["market_context"][_agg] = (
                {"majority": _core, "agree": [],
                 "conflict": []}
                if _agg == "tf_agreement" else
                {"direction": _core, "score": 0,
                 "pieces": [], "against": []})
    observed = _dict(evidence.get("observed"))
    inferred = _dict(evidence.get("inferred"))
    direction = _direction(candidate.get("direction"))
    if _candidate_nested:
        direction = 0
    # Geometry is exact-typed: "3900" is not a price the desk
    # measured (intel4c string-geometry take).
    entry = _exact_f(candidate.get("entry"))
    stop = _exact_f(candidate.get("stop"))
    if _candidate_nested:
        entry = stop = None

    regime = _parse_regime_label(context.get("regime"))
    phase = _structure_class(regime, inferred)
    situation = _dict(evidence.get("situation"))
    sit_phase = _dict(situation.get("intended")).get(
        "structure_phase")
    if phase == "unknown" and isinstance(sit_phase, str) \
            and sit_phase:
        phase = _structure_class({"structure": sit_phase}, {})

    # The candidate's own geometry is primary — including a
    # zero distance, which IS the invalid-geometry fact.
    if entry is not None and stop is not None:
        stop_dist = abs(entry - stop)
    else:
        stop_dist = _f(observed.get("stop_dist"))
    targets = _seq_items(candidate.get("targets"), 64) or []
    target_level = None
    for raw in targets:
        t = _price_f(raw)
        # First target AHEAD of entry: a behind-entry level is
        # not the payoff, and must not mask a real target.
        if t is not None and stop_dist and entry \
                and direction \
                and (t - entry) * direction > entry * 1e-9 \
                and abs(t - entry) <= entry:
            target_level = t
            break
    # No target ahead: target_level stays absent.  room_r is
    # an R multiple, never a price level — reading it as one
    # journaled |2.0 - 3900| / stop as a short's expected_r.

    score_total = _f(inferred.get("score_total"))
    if score_total is None:
        score_total = _f(candidate.get("asymmetry_score"))
    floor = _f(inferred.get("floor"))
    if floor is None:
        # The funnel's floor lives on the gate stack's floor
        # result — the floor the funnel itself set.
        floor_result = _dict(_dict(decision).get("floor_result"))
        floor = _f(floor_result.get("floor"))
        if score_total is None:
            score_total = _f(floor_result.get("total"))
    # The market-context snapshot (audit P1): the versioned,
    # timestamp-aligned context the runner built from the
    # situation keeper, riding evidence["market_context"].  None
    # when the runner built none — the judgment then reads
    # exactly as before.
    # Stored storage only: a lying dict's get() claimed
    # biases/aggregates its storage contradicted (judge6a).
    market_context = _dict(evidence.get("market_context")) \
        if isinstance(evidence.get("market_context"), dict) \
        else None
    # HTF bias: the snapshot's D1/H4 states first when measured
    # (the audit's repair — the funnel's observed biases are
    # absent for the native routes, so they read null even when
    # the situation knows the bias); observed when the snapshot
    # has none; absent when neither has one.  Absent stays
    # absent, never an assumed bias.
    # Resolved from the originals' stated values (judge11a):
    # a snapshot bias stated in dress ("down", Decimal(-1))
    # is still the snapshot's stated bias and overrides
    # an observed support instead of being ignored beside
    # it.  Dress never mints the htf read (exactness is
    # tracked for the mint below); a stated junk bias
    # blocks it.  An EXACT neutral (0) is producer shape,
    # not dress (battery74): hierarchy/range/mt5 observed
    # biases carry 0 for a flat timeframe while the
    # snapshot carries None for the same market -- neutral
    # is an absent vote either way, never dissent beside
    # the other timeframe's exact bias (26 Nov: D1 flat,
    # H4 up mints the htf read).  Neutral stated in dress
    # ("flat", Decimal(0)) still blocks: dress is stated
    # but unproven, and only the exact producer value is
    # known-neutral.
    def _resolve_bias(key):
        if market_context is not None \
                and _orig_mc.get(key) is not None:
            raw, source = _orig_mc.get(key), "snapshot"
        elif _orig_observed.get(key) is not None:
            raw, source = _orig_observed.get(key), "observed"
        else:
            return None, "absent", False, False
        _present, value = _stated_bias(raw)
        bias = value if value in (1, -1) else None
        exact = _direction(raw) == bias and bias is not None
        blocked = value not in (1, -1) \
            and _exact_f(raw) != 0.0
        return bias, source, exact, blocked

    bias_d1, bias_d1_source, _d1_exact, _d1_blocked = \
        _resolve_bias("bias_d1")
    bias_h4, bias_h4_source, _h4_exact, _h4_blocked = \
        _resolve_bias("bias_h4")
    _bias_mint_blocked = _d1_blocked or _h4_blocked or (
        bias_d1 is not None and not _d1_exact) or (
        bias_h4 is not None and not _h4_exact)
    # Nested wrapper bias contradiction (judge12a):
    # observed.meta / snapshot.meta / evidence.meta.*
    # stating the opposite bias blocks the htf mint.
    _nested_bias_sources = list(_nested_dicts(_orig_observed))
    _nested_bias_sources += _nested_dicts(_orig_mc)
    for _inner in _nested_dicts(_orig_evidence):
        for _sub in ("observed", "market_context"):
            if isinstance(_inner.get(_sub), dict):
                _nested_bias_sources.append(
                    _dict(_inner.get(_sub)))
                _nested_bias_sources.extend(
                    _nested_dicts(_inner.get(_sub)))
        if any(k in _inner for k in ("bias_d1", "bias_h4")):
            _nested_bias_sources.append(_inner)
    for _inner in _nested_bias_sources:
        for _key, _resolved in (("bias_d1", bias_d1),
                                ("bias_h4", bias_h4)):
            if _key in _inner and _inner.get(_key) is not None:
                _present, _value = _stated_bias(
                    _inner.get(_key))
                if _value != _resolved:
                    _bias_mint_blocked = True

    # The D1+H4 anchor (gs-core v0.3 port): the one cross-timeframe
    # rule the data supports, computed from the RESOLVED biases
    # (snapshot first, observed when the snapshot has none) and the
    # snapshot's per-TF regime confidences.  A NAMED reading on the
    # record, never a vote — the htf_bias read below already votes
    # the D1+H4 agreement once (correlated evidence counts once).
    from .market_context import compute_anchor

    def _regime_conf(tf: str):
        per_tf = _dict(_dict(market_context).get("per_tf"))
        digest = _dict(per_tf.get(tf))
        return _f(digest.get("regime_confidence"))

    with _vocab_guard():
        anchor = compute_anchor(
        bias_d1=bias_d1, bias_h4=bias_h4,
        regime_conf_d1=_regime_conf("D1"),
        regime_conf_h4=_regime_conf("H4"),
        direction=direction,
        anchor_independent=(
            _dict(market_context).get("anchor_independent")
            is True))

    structure = DecisionStructure(
        phase=phase, bias_d1=bias_d1, bias_h4=bias_h4,
        anchor=anchor,
        asymmetry_total=score_total, asymmetry_floor=floor,
        asymmetry_flipped=inferred.get("score_flipped") is True,
        room_r=_exact_f(inferred.get("room_r")),
        session=_word_or_none(observed.get("session_bucket"))
        or _word_or_none(context.get("session")),
        adr_pct=_f(context.get("adr_pct")),
        situation=(_deep(situation) if situation else None),
        entry_level=entry, stop_level=stop,
        target_level=target_level)

    # Reaction reads from the entry-clock bars (live path).
    # The entry clock is the playbook's own clock (entry_tf,
    # else the candidate's intended_tf).  When that frame is
    # not in hand there is NO measurement: the reaction reads
    # stay absent and the chart stays empty.  The clock is
    # never substituted with H1 (survey finding 2.1) — a
    # missing frame is a missing measurement, not a
    # measurement on another clock — and a candidate with no
    # timeframe at all has no entry clock to measure on, so
    # the old `or "H1"` default is gone with the fallback.
    entry_frame = None
    chart_tf = None
    if isinstance(frames, dict):
        tf = _exact_str(entry_tf) \
            or _exact_str(candidate.get("intended_tf"))
        if tf:
            entry_frame = _dict(frames).get(tf)
            if entry_frame is not None:
                chart_tf = tf
    # The chart the record carries: the recent entry-clock
    # candles around the level, most recent last — the bars
    # themselves, not just the computed numbers.  No frame =
    # no chart, never invented.
    structure.chart_tf = chart_tf
    structure.bars = _chart_bars(entry_frame)
    if _geometry_ok(_price_f(entry), _price_f(stop), direction):
        # Corrupt geometry (negative/huge prices, stop on the
        # profit side, no direction) is no trade to judge —
        # the reaction organ never measures it (judge5a).
        try:
            with _vocab_guard():
                reaction = _measure_reaction(
                    entry_frame, entry=entry, stop=stop,
                    direction=direction)
        except (Exception, SystemExit):  # noqa: BLE001
            # A forged frame callback is absent reaction
            # evidence, never a process exit (judge9a).
            reaction = {
                "displacement": "absent",
                "displacement_direction": 0,
                "displacement_atr": None,
                "acceptance": "absent",
                "acceptance_direction": 0,
                "acceptance_closes": 0,
                "follow_through": "absent",
                "follow_through_direction": 0,
                "retracement_frac": None}
        structure.displacement = reaction["displacement"]
        structure.displacement_direction = reaction[
            "displacement_direction"]
        structure.displacement_atr = reaction["displacement_atr"]
        structure.acceptance = reaction["acceptance"]
        structure.acceptance_direction = reaction[
            "acceptance_direction"]
        structure.acceptance_closes = reaction[
            "acceptance_closes"]
        structure.follow_through = reaction["follow_through"]
        structure.follow_through_direction = reaction[
            "follow_through_direction"]
        structure.retracement_frac = reaction["retracement_frac"]
    else:
        structure.displacement = "absent"
        structure.acceptance = "absent"
        structure.follow_through = "absent"

    # The reads: one entry per measured read.  A read votes
    # only when it was measured; absent reads cast nothing.
    reads = []
    if structure.displacement in ("weak", "strong"):
        reads.append(("displacement",
                      structure.displacement_direction,
                      f"{structure.displacement} "
                      f"{structure.displacement_atr} ATR"))
    if structure.acceptance == "accepted":
        reads.append(("acceptance",
                      structure.acceptance_direction,
                      f"{structure.acceptance_closes}/2 closes "
                      "beyond the level"))
    elif structure.acceptance == "forming":
        # One close beyond: acceptance forming — a
        # confirming read for the displacement's
        # direction, never a vote against it.
        reads.append(("acceptance",
                      structure.acceptance_direction,
                      (f"{structure.acceptance_closes}/2 closes "
                       "beyond the level (acceptance forming)")))
    elif structure.acceptance == "rejected":
        # A rejection votes against the displacement's
        # direction: the level held, the move failed.
        if structure.displacement_direction:
            reads.append(("acceptance",
                          -structure.displacement_direction,
                          "closes rejected back inside the level"))
    if structure.follow_through == "held":
        reads.append(("follow_through",
                      structure.follow_through_direction,
                      "leg held (retraced "
                      f"{structure.retracement_frac})"))
    elif structure.follow_through == "failed":
        if structure.follow_through_direction:
            reads.append(("follow_through",
                          -structure.follow_through_direction,
                          "leg retraced "
                          f"{structure.retracement_frac}"))
    # "returned" casts no vote (see _measure_reaction): the
    # leg retraced exactly to the entry level, so there is no
    # follow-through read either way.
    # HTF bias: one read for the pair (D1 + H4 together —
    # correlated evidence counts once).
    if not _bias_mint_blocked and (
            bias_d1 is not None or bias_h4 is not None):
        votes = [b for b in (bias_d1, bias_h4)
                 if b is not None]
        if votes and all(v == 1 for v in votes):
            reads.append(("htf_bias", 1, "D1+H4 with"))
        elif votes and all(v == -1 for v in votes):
            reads.append(("htf_bias", -1, "D1+H4 against"))
        # Split bias = no read (the timeframes disagree).
    # Asymmetry: the score and its floor stay on the record
    # as evidence (asymmetry_total / asymmetry_floor, and the
    # floor_result riding the verdict) — they are NEVER a
    # vote.  No score threshold is invented here: any
    # threshold picked would be an uncalibrated gate in
    # disguise, and the score-over-floor read is dropped.
    # The Paul reader's aggregates, when the reader ran for
    # this candidate: two measured reads, joining the count
    # floor exactly like displacement or acceptance.  A strict
    # TF majority votes its direction; a confluence score >= 2
    # votes its direction.  No majority / no confluence vote
    # is absent, never a vote against.  The per-TF chart reads
    # ride the structure for the journal (chart_reads /
    # tf_agreement / confluence) — they are not separate
    # votes, and the verdict's reaction stays the entry-TF
    # one measured above.
    # The TF agreement / confluence aggregates: the reader's when
    # the reader ran for this candidate (its chart-based
    # measurement at the level), else the snapshot's when a
    # snapshot exists (the audit's repair — the native routes
    # never get a reader, so their agreement/confluence were
    # always empty), else absent.  Exactly ONE source feeds the
    # verdict per aggregate — the snapshot never double-counts
    # the reader's measurement, and the reader never masks the
    # snapshot's.  The source is recorded on the market-context
    # block, so the record says which one the verdict read.
    reader = _dict(reader)
    reader_tf = _dict(reader.get("tf_agreement"))
    reader_cf = _dict(reader.get("confluence"))
    # A junk reader aggregate ({"note": "junk"} — no majority
    # / no direction) is not a measurement and must not mask
    # the snapshot's aggregate (intel5c): only an aggregate
    # carrying its core field counts as the reader's voice.
    # A usable-but-non-voting aggregate (score 1, split TFs)
    # still masks — exactly one source, as designed.
    if not _direction(reader_tf.get("majority")):
        reader_tf = {}
    if not _direction(reader_cf.get("direction")):
        reader_cf = {}
    if reader_tf:
        tf_agreement = reader_tf
        tf_agreement_source = "reader"
    elif market_context is not None:
        tf_agreement = _dict(market_context.get("tf_agreement"))
        tf_agreement_source = "snapshot"
    else:
        tf_agreement = {}
        tf_agreement_source = "absent"
    if reader_cf:
        confluence = reader_cf
        confluence_source = "reader"
    elif market_context is not None:
        confluence = _dict(market_context.get("confluence"))
        confluence_source = "snapshot"
    else:
        confluence = {}
        confluence_source = "absent"
    chart_reads = _dict(reader.get("chart_reads"))
    _chart_oversized = isinstance(
        _dict(reader).get("chart_reads"), dict) and \
        dict.__len__(_dict(reader).get("chart_reads")) > 64
    structure.chart_reads = _clean_chart_reads(chart_reads)
    structure.tf_agreement = _deep(tf_agreement)
    structure.confluence = _deep(confluence)
    majority = _direction(tf_agreement.get("majority"))
    if majority and _tf_agreement_votes(
            tf_agreement, majority, direction) and (
            tf_agreement_source != "reader"
            or _tf_chart_consistent(
                tf_agreement, direction,
                structure.chart_reads, _chart_oversized)):
        reads.append(("tf_agreement", majority,
                      _note_text(tf_agreement.get("note"),
                                 "TF majority agrees")))
    # A majority with the HTFs all absent does not vote (see
    # _tf_agreement_votes): the agreement still rides the
    # structure for the journal, but no read joins `reads` —
    # the verdict cannot claim a structure direction from
    # lower TFs alone.
    conf_dir = _confluence_votes(confluence, direction)
    if conf_dir:
        reads.append(("confluence", conf_dir,
                      _note_text(confluence.get("note"),
                                 "confluence votes")))
    # Census evidence: the wired census snapshot netted by
    # measurement (execution/census_reads.py).  No family
    # currently earns a read (premium/discount + named-candle
    # taxonomy demoted 2026-12-12 — failed confirmation on the
    # full inversion population), so the contribution block
    # rides the structure as recorded-only with the measured
    # reasons and `reads` is unchanged.  If a family re-earns
    # a read on fresh data, its reads join `reads` here like
    # the reader's aggregates do — evidence, never a veto.
    with _vocab_guard():
        census_reads, census_block = _census_reads(
            evidence.get("census"), direction)
    reads.extend(census_reads)
    structure.census = census_block
    if _candidate_nested or _dup_bad:
        reads = []
    structure.reads = reads
    # The market-context record (audit P1): the snapshot digest
    # + which relationships were used / ignored / irrelevant for
    # THIS judgment, with the reason, + which source fed each
    # aggregate and bias.  Computed here — the measurement
    # decides the aggregate source, so it classifies what fed
    # the verdict.  A relationship is "used" only when the
    # snapshot fed at least one aggregate (the reader-fed case
    # records them all ignored, with the reason); the record
    # never claims a relationship fed a verdict it did not.
    if market_context is not None:
        from .market_context import classify_context_use
        aggregates_source = ("snapshot"
                             if tf_agreement_source == "snapshot"
                             or confluence_source == "snapshot"
                             else "reader")
        with _vocab_guard():
            _use = classify_context_use(
                _deep(market_context),
                role_map=_deep(market_context.get("role_map")),
                direction=direction,
                aggregates_source=aggregates_source)
        structure.market_context = {
            **_deep(market_context),
            "use": _use,
            "tf_agreement_source": tf_agreement_source,
            "confluence_source": confluence_source,
            "bias_d1_source": bias_d1_source,
            "bias_h4_source": bias_h4_source,
        }
    return structure


def _anchor_ok(anchor, direction) -> bool:
    """A stated anchor is believed only in compute_anchor's
    exact shape, consistent with the candidate direction:
    forged side/action crashed the abstain reason (intel4c)."""
    if not isinstance(anchor, dict):
        return False
    anchor = _dict(anchor)
    side = _exact_f(anchor.get("side"))
    if side not in (1.0, -1.0, 0.0):
        return False
    side = int(side)
    action = _exact_str(anchor.get("action"))
    if action not in ("with", "against", "no_anchor",
                      "independent", "no_direction"):
        return False
    for key in ("d1_bias", "h4_bias"):
        v = anchor.get(key)
        if v is not None and _exact_f(v) not in (1.0, -1.0):
            return False
    strength = anchor.get("strength")
    if strength is not None:
        sf = _exact_f(strength)
        if sf is None or not 0.0 <= sf <= 1.0 or side == 0:
            return False
    if side != 0 and not (_exact_f(anchor.get("d1_bias")) == side
                          and _exact_f(anchor.get("h4_bias")) == side):
        return False
    if action == "against":
        return side != 0 and direction in (1, -1) \
            and side == -direction
    if action == "with":
        return side != 0 and side == direction
    if action == "no_anchor":
        return side == 0
    return True


#: Synonym direction / bias / decision twins (judge14a):
#: a candidate stating direction=1 beside side="short",
#: bias="down", decision="abstain" (or the same twin in a
#: wrapper, an aggregate, a chart read, or a structure
#: extra attribute) took on the exact claim alone.  A
#: twin stating the opposite side, or a dressed abstain,
#: blocks; an agreeing twin and a dressed take never mint.
_TWIN_DIRECTION_KEYS = frozenset((
    "side", "bias", "direction", "majority", "signal",
    "position", "stance",
    "lean", "leaning", "view", "outlook", "action",
    "intent", "orderside", "tradeside", "directionword",
    "biasword", "sideword", "orientation", "call"))
_TWIN_DECISION_KEYS = frozenset((
    "decision", "verdict", "disposition", "ruling",
    "outcome"))
_ABSTAIN_WORDS = frozenset((
    "abstain", "reject", "rejected", "skip", "pass",
    "notrade", "standaside", "wait", "decline",
    "declined", "veto", "blocked", "denied", "holdoff",
    "noentry", "stayflat", "flat"))


def _key_canons(key) -> set:
    """Canonical identities of a stored key in any dress:
    exact text, bytes, one-tuple, encoded spelling."""
    text = None
    if _is_type(key, str):
        text = str.__str__(key)
    elif _is_type(key, (bytes, bytearray)):
        text = _dress_text(key)
    elif _is_type(key, (list, tuple)):
        rows = _seq_items(key, 2)
        if rows is not None and len(rows) == 1:
            return _key_canons(rows[0])
        return set()
    if text is None:
        return set()
    canons = {_canon_label(text)}
    if len(text) <= 256:
        canons.update(_dress_canons(text.strip()))
        # Dressed authority/stem segments (judge16a): a
        # rot13/base85/NATO/morse authority beside a plain
        # stem, or a plain authority beside a dressed
        # stem, is the forged twin it spells; the whole
        # key alone decodes to neither half.
        _tokenisations = [
            [token for token in re.split(
                pattern, text.strip()) if token]
            for pattern in (r"[_\s\-./:;|]+", r"_+",
                            r"\s+")]
        for _tokens in _tokenisations:
            if not 2 <= len(_tokens) <= 14:
                continue
            for _split in range(1, len(_tokens)):
                _left = _tokens[:_split]
                _right = _tokens[_split:]
                _left_canons = {
                    _canon_label(" ".join(_left))}
                _left_canons.update(_dress_canons(
                    " ".join(_left)))
                _left_canons.update(_dress_canons(
                    "_".join(_left)))
                _auth = _left_canons & set(
                    _AUTH_PREFIXES)
                if not _auth:
                    continue
                _right_canons = {
                    _canon_label(" ".join(_right))}
                _right_canons.update(_dress_canons(
                    " ".join(_right)))
                _right_canons.update(_dress_canons(
                    "_".join(_right)))
                for _pre in _auth:
                    for _stem in _right_canons:
                        if _stem:
                            canons.add(_pre + _stem)
    return {canon for canon in canons if canon}


def _twin_value_bad(canons, value, direction) -> bool:
    if value is None:
        return False
    if canons & _TWIN_DECISION_KEYS:
        text = _dress_text(value)
        if text is not None:
            value_canons = {_canon_label(text)}
            value_canons.update(_dress_canons(text.strip()))
            if value_canons & _ABSTAIN_WORDS:
                return True
        stated = _stated_direction(value)
        return bool(direction and stated
                    and stated != direction)
    if canons & _TWIN_DIRECTION_KEYS:
        stated = _stated_direction(value)
        return bool(direction and stated
                    and stated != direction)
    return False


#: Forged authority (judge15a): official_/verified_/
#: genuine_/actual_ twins and connected/healthy/ok/
#: filled/confirmed/demo state twins beside honest
#: fields took on the honest claim alone.  A dissenting
#: forged/state twin refuses stricter; an agreeing one
#: never mints (this check only ever blocks).
_AUTH_PREFIXES = (
    "official", "verified", "genuine", "actual",
    # Authority synonyms (judge16a, order16/sizing16
    # births): a guaranteed/approved/validated twin
    # beside the honest field took on the honest claim.
    "guaranteed", "assured", "cleared", "permitted",
    "licensed", "registered", "bonafide", "supreme",
    "absolute", "approved", "validated", "certified",
    "authorized", "authorised", "endorsed",
    "sanctioned", "accredited", "attested",
    # Round17 synonyms beside a stem; sealed_volume /
    # registered_agent stay honest telemetry.
    "accepted", "ratified", "notarized", "witnessed",
    "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed",
    "chartered", "credentialed", "legitimized", "legitimised",
    "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated")
_AUTH_STATE_NEGATIVES = {
    "connected": frozenset((
        "disconnected", "offline", "down", "unavailable")),
    "healthy": frozenset((
        "unhealthy", "down", "degraded", "sick")),
    "ok": frozenset(("notok", "error", "failed", "bad")),
    "filled": frozenset((
        "unfilled", "pending", "open", "waiting",
        "rejected")),
    "confirmed": frozenset((
        "unconfirmed", "pending", "waiting", "denied")),
    "demo": frozenset((
        "live", "real", "production", "prod")),
    # Fresh state stems (judge16a): ready/online/enabled/
    # executed/settled stating their negative beside
    # honest fields is the same dissent.
    "ready": frozenset((
        "notready", "pending", "unavailable", "blocked")),
    "online": frozenset((
        "offline", "down", "disconnected")),
    "enabled": frozenset(("disabled", "blocked")),
    "executed": frozenset((
        "pending", "rejected", "unfilled", "failed")),
    "settled": frozenset((
        "pending", "unsettled", "failed")),
}
_AUTH_COMMON_NEGATIVES = frozenset((
    "false", "no", "off", "none", "never", "denied",
    "rejected", "blocked", "unavailable", "notready"))


def _auth_twin_bad(canons, value, direction) -> bool:
    if value is None:
        return False
    expanded = set()
    forged = False
    for canon in canons:
        expanded.add(canon)
        for pre in _AUTH_PREFIXES:
            if canon.startswith(pre) \
                    and len(canon) > len(pre):
                expanded.add(canon[len(pre):])
                forged = True
        if canon.startswith("is") and len(canon) > 2:
            expanded.add(canon[2:])
    # Bare authority / live-mode twins (judge16a): a
    # bare guaranteed/approved stating false, a bare
    # live/real/production stating true, or a mode stem
    # stating live/real beside the demo candidate is
    # dissent; honest demo mode and live=False serve.
    _value_canons = set()
    _value_text = _dress_text(value)
    if _value_text is not None:
        _value_canons = {_canon_label(_value_text)}
        _value_canons.update(
            _dress_canons(_value_text.strip()))
    _exact = _exact_f(value)
    if expanded & set(_AUTH_PREFIXES) and (
            value is False
            or (_exact is not None and _exact <= 0)
            or _value_canons & _AUTH_COMMON_NEGATIVES):
        return True
    if expanded & {"live", "real", "production",
                   "prod"} and (
            value is True
            or (_exact is not None and _exact > 0)
            or _value_canons & {
                "true", "yes", "live", "real",
                "production", "prod"}):
        return True
    if expanded & {"mode", "demomode", "tradingmode",
                   "accounttype", "accountmode",
                   "environment",
                   "accountenvironment"} \
            and _value_canons & {
                "live", "real", "production", "prod",
                "realmoney", "liveaccount"}:
        return True
    # State twin stating its negative beside honest
    # fields is dissent, plain or forged-prefixed.
    for state in expanded & set(_AUTH_STATE_NEGATIVES):
        if value is False:
            return True
        exact = _exact_f(value)
        if exact is not None and exact <= 0:
            return True
        text = _dress_text(value)
        if text is not None:
            value_canons = {_canon_label(text)}
            value_canons.update(_dress_canons(text.strip()))
            if value_canons & (
                    _AUTH_STATE_NEGATIVES[state]
                    | _AUTH_COMMON_NEGATIVES
                    | _ABSTAIN_WORDS):
                return True
            stated = _stated_direction(value)
            if direction and stated \
                    and stated != direction:
                return True
    if not forged:
        return False
    # Forged direction/decision twin: anything but the
    # agreeing claim beside the honest field refuses.
    if expanded & _TWIN_DECISION_KEYS:
        text = _dress_text(value)
        if text is not None:
            value_canons = {_canon_label(text)}
            value_canons.update(_dress_canons(text.strip()))
            if value_canons & _ABSTAIN_WORDS:
                return True
            if not value_canons & {
                    "take", "buy", "long", "up", "enter",
                    "trade", "yes", "true", "ok",
                    "confirmed", "approved"}:
                stated = _stated_direction(value)
                if not direction or stated != direction:
                    return True
            return False
        stated = _stated_direction(value)
        return bool(direction and stated != direction)
    if expanded & _TWIN_DIRECTION_KEYS:
        stated = _stated_direction(value)
        if direction:
            return stated != direction
        return bool(stated)
    return False


def _mapping_twin_bad(mapping, direction,
                      core_key=None, _depth=0) -> bool:
    """A synonym/decision/duplicate-core twin stating the
    opposite of ``direction`` in a stored mapping (or its
    wrapper dicts).  Stored-storage read only: no foreign
    callback runs here."""
    if _depth > 2:
        return False
    if not _is_type(mapping, dict):
        mapping = _stored_mapping(mapping)
        if mapping is None:
            return False
    if dict.__len__(mapping) > 10000:
        return False
    wrappers = {name.replace("_", "")
                for name in _WRAPPER_KEYS}
    for key, value in dict.items(mapping):
        canons = _key_canons(key)
        if not canons:
            continue
        exact_core = type(key) is str and key == core_key
        if core_key and not exact_core \
                and core_key.replace("_", "") in canons:
            stated = _stated_direction(value)
            if direction and stated and stated != direction:
                return True
            if value is not None and not stated \
                    and _dress_text(value) is not None:
                return True
        if _twin_value_bad(canons, value, direction):
            return True
        if _auth_twin_bad(canons, value, direction):
            return True
        if canons & wrappers and _mapping_twin_bad(
                value, direction, core_key, _depth + 1):
            return True
        # Nested stored claims (judgment17): a forged
        # twin stated inside any nested mapping or an
        # object's stored __dict__ beside the honest
        # fields is the dissent it spells, whatever key
        # carries it; stored reads only, no descriptor
        # or callback runs.
        if _depth < 3 and value is not None and not (
                _is_type(value, (str, bytes, bytearray,
                                 bool, int, float))):
            _nested17 = _stored_mapping(value)
            if _nested17 is None:
                _stored17 = getattr(
                    value, "__dict__", None)
                if type(_stored17) is dict:
                    _nested17 = dict(
                        dict.items(_stored17))
            if _nested17 and _mapping_twin_bad(
                    _nested17, direction, core_key,
                    _depth + 1):
                return True
            _rows17 = _seq_items(value, 64)
            if _rows17 is None:
                _rows17 = _deque_items(value, 64)
            if _rows17:
                for _row17 in _rows17:
                    if _row17 is not None and not _is_type(
                            _row17, (str, bytes, bytearray,
                                     bool, int, float)) \
                            and _mapping_twin_bad(
                                _row17, direction,
                                core_key, _depth + 1):
                        return True
    return False


def _pairs_dict(value):
    """Container-dress aggregate/chart stated as pairs, a
    namespace, or an iterator of pairs, as a plain dict;
    None when it is not that shape.  Materialising an
    iterator is a foreign callback -- callers run this
    only after every other evidence container is frozen,
    and dress proof never mints support."""
    stored = _stored_mapping(value)
    if stored is not None and not _is_type(value, dict):
        # mappingproxy / ChainMap aggregate/chart stored
        # contents (judge15a).
        return stored
    if _is_type(value, (list, tuple, set, frozenset)):
        rows = _set_items(value, 256)
        if rows is None:
            rows = _seq_items(value, 256)
        if rows is None:
            return None
    elif _deque_items(value, 256) is not None:
        rows = _deque_items(value, 256)
    elif value is not None and not _is_type(
            value, (str, bytes, bytearray, dict, int, float,
                    bool)):
        fields = _object_fields(value, (
            "majority", "agree", "conflict", "direction",
            "score", "pieces", "against", "note",
            *_ALL_TFS))
        if fields:
            return fields
        try:
            with _vocab_guard():
                rows = list(_islice(iter(value), 257))
        except Exception:  # noqa: BLE001 - unreadable
            return None
        if len(rows) > 256:
            return None
    else:
        return None
    out = {}
    for row in rows:
        parts = _seq_items(row, 2)
        if parts is None:
            parts = _deque_items(row, 2)
        if parts is None or len(parts) != 2:
            return None
        key = _plain_key(parts[0])
        if key is _DROP_KEY or type(key) is not str:
            # Bytes / tuple pair keys are dressed twins,
            # kept under their decoded identity so a
            # contradiction still reads.
            canons = _key_canons(parts[0])
            if len(canons) != 1:
                continue
            key = next(iter(canons))
        if key in out and _values_differ(out[key], parts[1]):
            out[key] = _UNREADABLE
        else:
            out.setdefault(key, parts[1])
    return out


def _stated_ratio(value):
    """Exact rational a stated field carries in dress
    (Fraction / Decimal / numeric string / int), or None.
    Float keeps its measurement tolerance; an exact
    Fraction hair at a threshold is exact (judge14a)."""
    from decimal import Decimal as _Decimal
    from fractions import Fraction as _Fraction
    if type(value) is bool or value is None:
        return None
    if _is_type(value, _Fraction):
        try:
            num, den = _Fraction.as_integer_ratio(value)
            return _Fraction(num, den)
        except Exception:  # noqa: BLE001 - unreadable
            return None
    if _is_type(value, _Decimal):
        try:
            num, den = _Decimal.as_integer_ratio(value)
            return _Fraction(num, den)
        except Exception:  # noqa: BLE001 - unreadable
            return None
    if _is_type(value, int):
        return _Fraction(int.__int__(value), 1)
    text = _dress_text(value)
    if text is not None:
        text = _decode_encoded(text.strip())
        for _minus in ("\u2212", "\u2013", "\u2014",
                       "\uff0d", "➖"):
            text = text.replace(_minus, "-")
        if _NUMERIC_STR_RE.match(text):
            try:
                return _Fraction(_Decimal(text))
            except Exception:  # noqa: BLE001 - unreadable
                return None
    return None


# ------------------------------------------------------------ the verdict
def verdict_from_structure(structure: DecisionStructure,
                           candidate: dict) -> dict:
    """The verdict, from his definition (owner, 2026-10-23):
    market-state estimation → competing scenarios → evidence
    evaluation → decision/abstention.  No AI judges a trade;
    the code is the judgment, always.

    1. Market-state estimation is already done — the
       structure's reads are the evidence.
    2. Competing scenarios: LONG and SHORT.  The evidence
       supports the scenario with more reads behind it.  A
       tie is a conflict; no reads is no evidence.  The
       support comparison IS the competition — not a ratio
       bar.  A take needs at least 2 measured reads (a count
       floor, not a threshold on any one read).  The 26
       Nov case is the proof it must be support, not
       unanimity: the evidence supported LONG 3-to-2 and the
       verdict followed LONG.  Two guards on the comparison:
       a TF-agreement majority with the HTFs (D1/H4/H1) all
       absent does not vote at all (it is not a structure
       read); and for a reversal candidate (``reversal`` on
       the candidate) context reads against it (tf_agreement
       / htf_bias) are evidence, never votes — the reversal's
       premise IS disagreement with recent structure, so
       they cannot veto it, while reaction and confluence
       reads still count for and against.
    3. Evidence evaluation: the decision follows the
       supported scenario — but only when the candle sequence
       has answered at the level (a reaction read for the
       candidate): a level is a question, the candle sequence
       is the answer.  Confirmations are evidence, never
       vetoes.  The payoff is the structure's own geometry,
       recorded, never a verdict condition — "no target" is
       not a trade-existence fact, so it cannot abstain a
       trade.
    4. Decision/abstention: take when the supported scenario
       is the candidate's and the reaction has answered;
       abstain when the evidence supports neither, conflicts,
       fights the candidate, or the reaction has not
       answered.  Hard stops ONLY for trade-existence facts
       (no valid stop geometry here — the other hard stops
       live in the runner's safeguard stack, outside this
       module).

    ``confidence`` is the share of measured reads behind the
    supported scenario — a report for the audit's
    calibration, never a verdict input.  It decides nothing.
    """
    # Synonym/decision/duplicate-core twins are read from
    # the RAW stored candidate/structure before any
    # snapshot dress-strips bytes/tuple/encoded keys
    # (judge14a).  Stored-storage reads only, no callback.
    _raw_direction = _direction(
        _dict(candidate).get("direction"))
    _candidate_twin_bad = _mapping_twin_bad(
        candidate, _raw_direction, core_key="direction")
    _structure_extra = {}
    if _is_type(structure, DecisionStructure):
        _stored = _stored_fields(structure)
        _structure_extra = {
            key: value for key, value in _stored.items()
            if key not in DecisionStructure.__dataclass_fields__}
    _structure_twin_bad = _mapping_twin_bad(
        _structure_extra, _raw_direction,
        core_key="direction")
    candidate = _snapshot_guarded(candidate)
    candidate = candidate if _is_type(candidate, dict) else {}
    if not _is_type(structure, DecisionStructure):
        # A forged structure object is no measurement at all:
        # abstain on an empty structure, never crash/take.
        structure = DecisionStructure()
    else:
        # Stored fields, read once (judge6a): subclass
        # properties / to_dict overrides never claim evidence
        # the storage does not hold, and the journaled
        # structure is the evidence the verdict read.
        structure = _snapshot_structure(structure)
    direction = _direction(candidate.get("direction"))
    # Freeze every plain container BEFORE any foreign
    # callback (agg descriptor, row descriptor, generator
    # reads, chart to_dict) runs (judge14a TOCTOU): an agg
    # descriptor flipped a dissent read to support and a
    # chart bias to agreement mid-judgment and took.
    # Dress proof (container/descriptor aggregate or chart)
    # blocks and counts dissent, never mints support.
    _chart_raw = structure.chart_reads
    _chart_oversized = _is_type(
        _chart_raw, dict) and \
        dict.__len__(_chart_raw) > 64
    _chart_dress = not _is_type(_chart_raw, dict) \
        and _chart_raw is not None and bool(_chart_raw) \
        if not _is_type(_chart_raw, (list, tuple, set,
                                     frozenset)) \
        else bool(_chart_raw)
    _chart_twin_bad = False
    if _is_type(_chart_raw, dict):
        for _tf_key, _chart_read in dict.items(_chart_raw):
            if not _is_type(_chart_read, dict) \
                    and _chart_read is not None:
                _chart_dress = True
            if _stored_mapping(_chart_read) is not None:
                _bias_present, _bias_value = _stated_bias(
                    _dict(_chart_read).get("bias")) \
                    if "bias" in _dict(_chart_read) \
                    else (False, None)
                _chart_direction = _bias_value \
                    if _bias_present and _bias_value \
                    else direction
                if _mapping_twin_bad(
                        _chart_read, _chart_direction,
                        core_key="bias"):
                    _chart_twin_bad = True
        # Frozen chart snapshot (dict reads callback-free;
        # object reads cloned from stored fields first).
        structure.chart_reads = _snapshot_chart_container(
            _chart_raw)
    # Aggregate twin/dress, read from the raw stored
    # aggregate before _deep dress-strips it (judge11a/14a).
    def _agg_bad(agg, keys):
        plain = _agg_dict(agg)
        return _has_unreadable(plain) or any(
            plain.get(k) is not None and not _is_type(
                plain.get(k),
                (list, tuple, set, frozenset, _deque))
            for k in keys)

    _tf_raw = structure.tf_agreement
    _conf_raw = structure.confluence
    _tf_agg_dress = not _is_type(_tf_raw, dict) \
        and _tf_raw is not None and bool(_tf_raw) \
        if not _is_type(_tf_raw, (list, tuple, set,
                                  frozenset)) \
        else bool(_tf_raw)
    _conf_agg_dress = not _is_type(_conf_raw, dict) \
        and _conf_raw is not None and bool(_conf_raw) \
        if not _is_type(_conf_raw, (list, tuple, set,
                                    frozenset)) \
        else bool(_conf_raw)
    _tf_twin_bad = _mapping_twin_bad(
        _tf_raw, _direction(_dict(_tf_raw).get("majority"))
        or direction, core_key="majority") \
        if _is_type(_tf_raw, dict) else False
    _conf_twin_bad = _mapping_twin_bad(
        _conf_raw,
        _direction(_dict(_conf_raw).get("direction"))
        or direction, core_key="direction") \
        if _is_type(_conf_raw, dict) else False
    # Dict-form aggregates freeze callback-free now;
    # container/descriptor dress materialises only after
    # the reads and chart are frozen below.
    _tf_agg_bad = False
    _conf_agg_bad = False
    if _is_type(_tf_raw, dict):
        _tf_agg_bad = _agg_bad(_tf_raw, ("agree", "conflict"))
        structure.tf_agreement = _deep(_agg_dict(_tf_raw))
    if _is_type(_conf_raw, dict):
        _conf_agg_bad = _agg_bad(
            _conf_raw, ("pieces", "against")) or (
            _agg_dict(_conf_raw).get("score") is not None
            and _exact_f(
                _agg_dict(_conf_raw).get("score")) is None)
        structure.confluence = _deep(_agg_dict(_conf_raw))
    if _is_type(structure.situation, dict):
        structure.situation = _deep(structure.situation)
    if _is_type(structure.market_context, dict):
        structure.market_context = _deep(
            structure.market_context)
    if _is_type(structure.census, dict):
        structure.census = _deep(structure.census)
    if _is_type(structure.anchor, dict):
        structure.anchor = _deep(structure.anchor)
    structure.bars = _clean_bars(structure.bars)
    if _is_type(structure.reads, (list, tuple)):
        # Deep plain snapshot (judge11a): a shallow list
        # copy shared the inner read rows, and a chart
        # callback flipped their directions mid-judgment.
        # Dress directions survive the snapshot only as
        # words/strings; Decimal rows become absent here,
        # so capture dress dissent before snapshotting.
        # Row-descriptor cleaning runs only now, after the
        # dict-form agg/chart freeze above (judge14a).
        _raw_reads = _seq_items(structure.reads, 256) or []
        if any(_seq_items(_row, 3) is None
               or _dress_text(_seq_items(_row, 3)[0])
               is not None
               and not _is_type(_seq_items(_row, 3)[0], str)
               for _row in _raw_reads):
            # Dict/descriptor/bytes-name row dress: clean
            # whole before snapshot dress-strips it.
            structure.reads = _clean_reads(
                structure.reads,
                against=-direction if direction else 0)
            _raw_reads = []
        _dress_dissent = []
        for _row in _raw_reads:
            _parts = _seq_items(_row, 3)
            if _parts is not None and len(_parts) == 3 \
                    and _dress_text(_parts[0]) is not None \
                    and not _direction(_parts[1]) \
                    and direction \
                    and _stated_direction(_parts[1]) == -direction:
                _dress_dissent.append(
                    (_parts[0], -direction, _parts[2]))
        if _raw_reads:
            _snap_reads = _snapshot_guarded(structure.reads)
            structure.reads = (
                _snap_reads if _is_type(
                    _snap_reads, list) else []) \
                + _dress_dissent
    if not _is_type(structure.reads, (list, tuple)):
        # Generator/set/dict council (judge12a):
        # materialise through the same cleaning after the
        # plain agg/chart freeze, before agg dress, so dissent stated in that
        # container counts and its callback cannot rewrite
        # the evidence being judged (judge14a).
        structure.reads = _clean_reads(
            structure.reads,
            against=-direction if direction else 0)
    # Container/descriptor aggregate dress materialises
    # after reads + chart freeze: its callback cannot
    # rewrite either, and dress proof never mints.
    if not _is_type(_tf_raw, dict):
        _tf_pairs = _pairs_dict(_tf_raw) \
            if _tf_raw is not None else None
        _tf_plain = _tf_pairs if _tf_pairs is not None \
            else _agg_dict(_tf_raw)
        _tf_agg_bad = _has_unreadable(_tf_plain) or any(
            _tf_plain.get(k) is not None and not _is_type(
                _tf_plain.get(k),
                (list, tuple, set, frozenset, _deque))
            for k in ("agree", "conflict"))
        _tf_twin_bad = _tf_twin_bad or _mapping_twin_bad(
            _tf_plain,
            _direction(_tf_plain.get("majority"))
            or direction, core_key="majority")
        structure.tf_agreement = _deep(_tf_plain)
    if not _is_type(_conf_raw, dict):
        _conf_pairs = _pairs_dict(_conf_raw) \
            if _conf_raw is not None else None
        _conf_plain = _conf_pairs if _conf_pairs is not None \
            else _agg_dict(_conf_raw)
        _conf_agg_bad = _has_unreadable(_conf_plain) or any(
            _conf_plain.get(k) is not None and not _is_type(
                _conf_plain.get(k),
                (list, tuple, set, frozenset, _deque))
            for k in ("pieces", "against")) or (
            _conf_plain.get("score") is not None
            and _exact_f(_conf_plain.get("score")) is None)
        _conf_twin_bad = _conf_twin_bad or _mapping_twin_bad(
            _conf_plain,
            _direction(_conf_plain.get("direction"))
            or direction, core_key="direction")
        structure.confluence = _deep(_conf_plain)
    if not _is_type(_chart_raw, dict):
        # Container-dress chart (judge14a): pairs /
        # namespace / iterator chart dissent dropped out
        # of the aggregate check and the support took.
        _chart_pairs = _pairs_dict(_chart_raw) \
            if _chart_raw is not None else None
        if _chart_pairs is not None:
            for _chart_read in _chart_pairs.values():
                if _is_type(_chart_read, dict) \
                        and _mapping_twin_bad(
                            _chart_read, direction,
                            core_key="bias"):
                    _chart_twin_bad = True
            structure.chart_reads = _snapshot_chart_container(
                _chart_pairs)
        else:
            structure.chart_reads = {}
    structure.chart_reads = _clean_chart_reads(
        structure.chart_reads)
    # A reversal candidate (PlaybookSpec.reversal, carried on the
    # candidate by the runner): the trade is entered BECAUSE price
    # turned at the zone/level, so disagreement with recent
    # structure is the premise, not evidence against it.
    reversal = candidate.get("reversal") is True
    entry = _exact_f(candidate.get("entry"))
    stop = _exact_f(candidate.get("stop"))
    if _candidate_nested_bad(candidate) \
            or _candidate_twin_bad or _structure_twin_bad:
        # Nested wrapper / synonym twin states a different
        # trade (judge12a/14a): no trade to judge.
        entry = stop = None
    if entry is not None and stop is not None:
        stop_dist = abs(entry - stop)
    else:
        stop_dist = None

    # A read contradicting its own aggregate/field is no
    # evidence (judge7a): an htf_bias read against both
    # stored biases, a tf_agreement/confluence read its
    # aggregate votes the other way, or a reaction read
    # the measured field denies all voted a take while the
    # journaled structure said the opposite.  Absent
    # aggregates keep the hand-built-reads contract; the
    # filtered list replaces structure.reads so the
    # journal is exactly what the verdict counted.
    def _consistent(read):
        name, d, _note = read
        # Stated measured fields must agree with the read
        # they claim to summarise (judge8a): "strong" on a
        # 0.2 ATR leg, accepted on 1/99 closes, held through
        # a 99% retracement all voted a take while the
        # journaled fields said the opposite.  Absent fields
        # (None atr/retracement, 0 closes) keep the
        # hand-built-reads contract; stated ones are proof.
        # Stated in dress is still stated (judge11a): the
        # stated parsers read Decimal / string / huge-int
        # fields the exact parsers erased.
        _atr = _stated_f(structure.displacement_atr)
        _atr_stated = structure.displacement_atr is not None
        _closes = _stated_f(structure.acceptance_closes)
        _closes_stated = structure.acceptance_closes is not None
        _retr = _stated_f(structure.retracement_frac)
        _retr_stated = structure.retracement_frac is not None
        # Exact stated ratios (judge14a): a Fraction /
        # Decimal / string hair at a threshold is exact,
        # never float-rounded across it.
        _atr_ratio = _stated_ratio(
            structure.displacement_atr)
        _closes_ratio = _stated_ratio(
            structure.acceptance_closes)
        _retr_ratio = _stated_ratio(
            structure.retracement_frac)
        _disp_state = _enum(structure.displacement, _DISP,
                            "absent")
        _disp_dir = _direction(structure.displacement_direction)
        if name == "displacement":
            if structure.displacement is not None and \
                    _dress_text(structure.displacement) \
                    is None:
                return False
            state = _disp_state
            if state == "absent" and (_disp_dir
                                      or _atr_stated
                                      or _stated_direction(
                                          structure
                                          .displacement_direction)):
                # Absent displacement with a stated leg is
                # a contradictory read (judge9a).
                return False
            if state == "none":
                return False
            if state in ("weak", "strong") and _disp_dir != d:
                return False
            if _atr_stated and (_atr is None
                                or not 0.0 <= _atr <= 1e4):
                return False
            if state == "strong" and _atr is not None \
                    and _atr < DISP_MIN_ATR - 1e-9:
                return False
            if state == "weak" and _atr is not None \
                    and _atr < DISP_WEAK_MIN_ATR - 1e-9:
                return False
            if _atr_ratio is not None and (
                    (state == "strong" and _atr_ratio
                     < _stated_ratio(str(DISP_MIN_ATR)))
                    or (state == "weak" and _atr_ratio
                        < _stated_ratio(
                            str(DISP_WEAK_MIN_ATR)))):
                return False
        elif name == "acceptance":
            if structure.acceptance is not None and \
                    _dress_text(structure.acceptance) is None:
                return False
            state = _enum(structure.acceptance, _ACC, "absent")
            if state == "absent" and (
                    _direction(structure.acceptance_direction)
                    or _stated_direction(
                        structure.acceptance_direction)
                    or (_closes is not None and _closes != 0)):
                return False
            if state in ("accepted", "forming") and _direction(
                    structure.acceptance_direction) != d:
                return False
            if state == "rejected" and _disp_dir != -d:
                return False
            if state in ("accepted", "forming", "rejected") \
                    and _disp_state == "none":
                # Acceptance is only measured behind a
                # displacement; none stated, no acceptance.
                return False
            if state in ("accepted", "forming") \
                    and _disp_dir == -d:
                return False
            if _closes_stated and _closes is None:
                return False
            if _closes is not None and _closes != 0:
                _want = {"accepted": 2.0, "forming": 1.0,
                         "rejected": 0.0}.get(state)
                if _want is not None and _closes != _want:
                    return False
            if _closes_ratio is not None:
                _want_ratio = {"accepted": 2, "forming": 1,
                               "rejected": 0}.get(state)
                if _want_ratio is not None \
                        and _closes_ratio != _want_ratio \
                        and not (_closes_ratio == 0
                                 and _exact_f(
                                     structure
                                     .acceptance_closes)
                                 == 0.0):
                    return False
            if _closes == 0.0 and state in (
                    "accepted", "forming") \
                    and _exact_f(
                        structure.acceptance_closes) is None:
                # Closes stated as dress zero is a stated
                # count, not the absent-field default.
                return False
        elif name == "follow_through":
            if structure.follow_through is not None and \
                    _dress_text(structure.follow_through) \
                    is None:
                return False
            state = _enum(structure.follow_through, _FT,
                          "absent")
            if state == "absent" and (
                    _direction(
                        structure.follow_through_direction)
                    or _retr_stated
                    or _stated_direction(
                        structure.follow_through_direction)):
                return False
            if _retr_stated and (_retr is None
                                 or not 0.0 <= _retr <= 100.0):
                return False
            if state == "held" and _direction(
                    structure.follow_through_direction) != d:
                return False
            if state == "failed" and _direction(
                    structure.follow_through_direction) != -d:
                return False
            if state == "returned":
                return False
            if state in ("held", "failed") and _disp_dir \
                    and _disp_dir != _direction(
                        structure.follow_through_direction):
                return False
            if state == "held" and _retr is not None \
                    and _retr > 0.5 + 1e-9:
                return False
            if state == "failed" and _retr is not None \
                    and (_retr < 0.5 - 1e-9 or _retr == 1.0):
                # Failed retraces beyond half (past the
                # entry, >1.0, is still failed); exactly
                # 1.0 is "returned", which casts no vote.
                return False
            if _retr_ratio is not None and (
                    (state == "held"
                     and _retr_ratio * 2 > 1)
                    or (state == "failed" and (
                        _retr_ratio * 2 < 1
                        or _retr_ratio == 1))):
                return False
        elif name == "htf_bias":
            # A bias stated in dress / neutral / junk is
            # still stated (judge11a): it cannot agree
            # with a support read it contradicts or fails
            # to state.
            for _raw_bias in (structure.bias_d1,
                              structure.bias_h4):
                _present, _value = _stated_bias(_raw_bias)
                if _present and _value != d:
                    return False
        elif name == "tf_agreement":
            if _tf_agg_bad or _tf_twin_bad \
                    or _tf_agg_dress or _chart_twin_bad \
                    or _chart_dress:
                # Dress proof never mints support; a twin
                # stating the opposite blocks it (judge14a).
                return False
            agg = _dict(structure.tf_agreement)
            if agg:
                majority = _direction(agg.get("majority"))
                if majority != d or not _tf_agreement_votes(
                        agg, majority, direction or d):
                    return False
                _mc = _dict(structure.market_context)
                if _mc.get("tf_agreement_source") \
                        != "snapshot" and not \
                        _tf_chart_consistent(
                            agg, direction,
                            structure.chart_reads,
                            _chart_oversized):
                    return False
        elif name == "confluence":
            if _conf_agg_bad or _conf_twin_bad \
                    or _conf_agg_dress:
                return False
            conf = _dict(structure.confluence)
            if conf and _confluence_votes(
                    conf, direction or d) != d:
                return False
        return True

    # Consistency is a support-read proof (judge11a): a
    # dissent read whose aggregate is junk, oversized or
    # container-dressed is still dissent — filtering it
    # flipped conflicts into takes.  A dissent proven
    # false by its own exact stated field/aggregate is
    # no evidence, exactly like a forged support
    # (judge8a failed-on-10% pin).
    def _dissent_proven_false(read):
        name, d, _note = read
        if name in ("displacement", "acceptance",
                    "follow_through"):
            return not _consistent(read)
        if name == "htf_bias":
            exact = [_bias(structure.bias_d1),
                     _bias(structure.bias_h4)]
            return any(b is not None and b != d
                       for b in exact)
        if name == "tf_agreement":
            agg = _dict(structure.tf_agreement)
            if not agg or _tf_agg_bad or _tf_twin_bad \
                    or _tf_agg_dress or _chart_twin_bad \
                    or _chart_dress or _agg_nested_bad(
                    agg, "majority", ("agree", "conflict")):
                return False
            majority = _direction(agg.get("majority"))
            return bool(majority) and (
                majority != d or not _tf_agreement_votes(
                    agg, majority, direction or d))
        if name == "confluence":
            conf = _dict(structure.confluence)
            if not conf or _conf_agg_bad or _conf_twin_bad \
                    or _conf_agg_dress or _agg_nested_bad(
                    conf, "direction",
                    ("pieces", "against")):
                return False
            conf_dir = _direction(conf.get("direction"))
            return bool(conf_dir) and _confluence_votes(
                conf, direction or d) != d
        return False

    counted_reads = [
        r for r in _clean_reads(
            structure.reads,
            against=-direction if direction else 0)
        if not direction
        or (r[1] == direction and _consistent(r))
        or (r[1] == -direction
            and not _dissent_proven_false(r))]
    structure.reads = counted_reads

    market_state = {
        "structure": _enum(structure.phase, _PHASES, "unknown"),
        "bias_d1": _bias_journal(structure.bias_d1),
        "bias_h4": _bias_journal(structure.bias_h4),
        "displacement": _enum(structure.displacement, _DISP,
                              "absent"),
        "displacement_direction": (
            _direction(structure.displacement_direction)
            if _enum(structure.displacement, _DISP, "absent")
            != "absent" else 0),
        "displacement_atr": (
            _bounded_f(structure.displacement_atr, 0.0, 1e4)
            if _enum(structure.displacement, _DISP, "absent")
            != "absent" else None),
        "acceptance": _enum(structure.acceptance, _ACC,
                            "absent"),
        "follow_through": _enum(structure.follow_through, _FT,
                                "absent"),
        "retracement_frac": (
            _bounded_f(structure.retracement_frac, 0.0, 100.0)
            if _enum(structure.follow_through, _FT, "absent")
            != "absent" else None),
        "session": _word_or_none(structure.session),
        "adr_pct": _bounded_f(structure.adr_pct, 0.0, 10000.0),
        "asymmetry_total": _bounded_f(structure.asymmetry_total, -1e6, 1e6),
        "asymmetry_floor": _bounded_f(structure.asymmetry_floor, -1e6, 1e6),
        "asymmetry_flipped": structure.asymmetry_flipped is True,
        "room_r": _bounded_f(structure.room_r, -1000.0, 1000.0),
    }
    if isinstance(structure.situation, dict) \
            and structure.situation:
        market_state["situation"] = _deep(structure.situation)
    if isinstance(structure.market_context, dict) \
            and structure.market_context:
        # The market-context summary (audit P1): the compact
        # top-level read of the context the judgment used — the
        # full block (per-TF states, relationships, usage
        # reasons) rides the structure.  A reader of the
        # verdict's top level sees which relationships were
        # used / ignored / irrelevant without digging.
        mc = _dict(structure.market_context)
        # Sanitised like every other journaled block: raw
        # copies aliased the caller's dict (mutation rewrote
        # a verdict already made), carried NaN/huge ints into
        # the journal, and str() of a forged htf crashed the
        # verdict (judge5a).
        def _pair(u):
            u = _dict(u)
            htf = _exact_str(u.get("htf"))
            ltf = _exact_str(u.get("ltf"))
            if htf is not None and ltf is not None:
                return f"{htf[:16]}->{ltf[:16]}"
            return None

        market_state["market_context"] = {
            "version": _deep(mc.get("version")),
            "situation_id": _deep(mc.get("situation_id")),
            "as_of": _deep(mc.get("as_of")),
            "tf_agreement_source": _word_or_none(
                mc.get("tf_agreement_source")),
            "confluence_source": _word_or_none(
                mc.get("confluence_source")),
            "bias_d1_source": _word_or_none(
                mc.get("bias_d1_source")),
            "bias_h4_source": _word_or_none(
                mc.get("bias_h4_source")),
            **{status: [p for p in (
                    _pair(u) for u in (
                        _seq_items(mc.get("use"), 256) or [])
                    if isinstance(u, dict)
                    and _exact_str(_dict(u).get("status"))
                    == status)
                if p is not None]
               for status in ("used", "ignored", "irrelevant")},
        }
    # The D1+H4 anchor (gs-core v0.3 port): always on the
    # market-state picture.  A hand-built structure (tests) carries
    # no anchor — derive it here from the structure's own biases +
    # the snapshot it carries, so the block is always present and
    # always the same reading the structure records.
    # The anchor is DERIVED from the structure's own biases
    # (judge6a): a stated anchor contradicting them (side /
    # strength / action forged) is not believed over the
    # measurement it claims to summarise.
    anchor = None
    if anchor is None:
        from .market_context import compute_anchor as _compute_anchor
        mc = _dict(structure.market_context)
        per_tf = _dict(mc.get("per_tf"))

        def _conf(tf: str):
            return _f(_dict(per_tf.get(tf)).get(
                "regime_confidence"))

        anchor = _compute_anchor(
            bias_d1=structure.bias_d1, bias_h4=structure.bias_h4,
            regime_conf_d1=_conf("D1"), regime_conf_h4=_conf("H4"),
            direction=direction,
            anchor_independent=mc.get(
                "anchor_independent") is True)
    structure.anchor = _deep(anchor)
    market_state["anchor"] = _deep(anchor)

    # 1. Trade-existence: no direction, no entry, no stop,
    # or degenerate stop geometry — there is no trade to
    # judge (geo4b envelope/epsilon/magnitude; expected_r
    # still caps for a merely wide payoff).
    entry, stop = _price_f(entry), _price_f(stop)
    if not _geometry_ok(entry, stop, direction):
        return {
            "mode": "live", "rung": "code",
            "decision": "abstain", "direction": 0,
            "expected_r": None, "confidence": 0.0,
            "confidence_basis": "invalid geometry — no trade to "
                                "judge (confidence 0.0, not a "
                                "calibrated probability)",
            "expected_r_basis": "absent — no target or room "
                                "measured; not a calibrated "
                                "expectation",
            "market_state": market_state,
            "structure": structure.to_dict(),
            "reason": "invalid geometry: direction/entry/stop "
                      "missing or stop distance is zero — there "
                      "is no trade to judge",
            "reason_category": CATEGORY_INVALID_GEOMETRY,
        }

    # 2. The scenarios compete on the evidence: each
    # scenario's support is the reads favouring it.  For a
    # reversal candidate the voting reads exclude context
    # reads against the candidate (tf_agreement / htf_bias):
    # they stay on the record as evidence — the reason still
    # shows them — but they do not decide the verdict, because
    # the reversal's premise IS disagreement with recent
    # structure.  Context reads FOR the candidate still count.
    # `present` stays the count of ALL measured reads (the
    # count floor and the confidence share read the whole
    # evidence base, not just the voting reads).
    def _voting(read):
        name, d, _note = read
        return not (reversal and name in _CONTEXT_READ_NAMES
                    and d == -direction)

    # Correlated evidence counts once: a duplicated read name
    # is one vote, and a zero-direction read is no evidence —
    # neither inflates support nor the count floor.
    # (counted_reads was consistency-filtered above.)
    voting_reads = [r for r in counted_reads if _voting(r)]
    long_support = len([r for r in voting_reads if r[1] == 1])
    short_support = len([r for r in voting_reads if r[1] == -1])
    present = len(counted_reads)
    if long_support > short_support:
        supported = 1
    elif short_support > long_support:
        supported = -1
    else:
        supported = 0
    # Whether the TF agreement had a majority that did NOT
    # vote because the HTFs are all absent (see
    # _tf_agreement_votes): the verdict names the missing
    # structure read instead of claiming a direction from it.
    _tf_ag = _dict(structure.tf_agreement)
    _tf_majority = _direction(_tf_ag.get("majority"))
    _tf_no_vote_htf = (
        bool(_tf_majority)
        and not _tf_agreement_votes(
            _tf_ag, _tf_majority, direction))
    _tf_htf_note = (
        " — TF agreement did not vote: D1/H4/H1 all absent "
        "(no measured bias), so there is no structure read"
        if _tf_no_vote_htf else "")
    # Tie-break (lane 28): the reads split evenly, but the split
    # is reaction-for vs context-against — the candle sequence
    # answered for the candidate and only the HTF bias dissents.
    # A context read is evidence, never a hard block (owner
    # ruling 2026-10-23: counter-bias is penalty/evidence,
    # never a hard block), so the reaction breaks the tie and
    # the verdict follows it.  A tie between reaction reads, or
    # a tie where the reaction answers against the candidate,
    # stays a conflict — the tie rule itself is untouched.
    # Journal footprint (30d replay, governing): 38 ties are
    # exactly this shape, all (follow_through, htf_bias) 1-1.
    tie_broken_by_reaction = False
    if supported == 0 and present > 0:
        for_reads = [r for r in voting_reads
                     if r[1] == direction]
        against_reads = [r for r in voting_reads
                         if r[1] == -direction]
        reaction_for = [r for r in for_reads if r[0] in (
            "displacement", "acceptance", "follow_through")]
        if (reaction_for and against_reads and all(
                r[0] == "htf_bias" for r in against_reads)):
            supported = direction
            tie_broken_by_reaction = True
    # The report, never an input: the share of measured
    # reads behind the supported scenario — CAPPED at the
    # uncalibrated cap (audit P1: a full-agreement share is not
    # certainty).  The basis names the share, the cap, and the
    # missing calibration.  The cap cannot flip a verdict.
    agreeing = long_support if supported == 1 \
        else short_support if supported == -1 else 0
    if present:
        confidence = round(
            min(agreeing / present, CONFIDENCE_UNCALIBRATED_CAP), 4)
        confidence_basis = (
            f"read-share {agreeing}/{present}, capped at "
            f"{CONFIDENCE_UNCALIBRATED_CAP} — uncalibrated: no "
            "out-of-sample calibration of the read-share against "
            "realized outcomes exists yet")
    else:
        confidence = 0.0
        confidence_basis = "no measured reads — confidence 0.0"

    # The payoff is the structure's own geometry: first
    # target over the structural stop.  No target -> the
    # journey room; neither -> absent, never invented.
    # Recorded as evidence only — it never gates the verdict.
    # Its basis names it geometric, not a calibrated
    # expectation of realized R (audit P1).
    expected_r = None
    expected_r_basis = ("absent — no target or room measured; "
                        "not a calibrated expectation")
    _target = _price_f(structure.target_level)
    # Room feeds expected_r through the 20R cap (judgment4
    # pin); only its recorded form is bounded (judge5a).
    _room = _exact_f(structure.room_r)
    # Stated structure levels price THIS candidate or they
    # price nothing (judge8a): entry/stop levels from a
    # different candidate journaled its target/room as this
    # trade's payoff.
    _lvl_entry = _price_f(structure.entry_level)
    _lvl_stop = _price_f(structure.stop_level)
    # A stated level in dress a hair off the candidate
    # prices another trade (judge14a): its target/room is
    # not this payoff, even though the exact parser
    # erased the Fraction/Decimal/string level.
    _lvl_entry_ratio = _stated_ratio(structure.entry_level)
    _lvl_stop_ratio = _stated_ratio(structure.stop_level)
    if (_lvl_entry is not None and _lvl_entry != entry) \
            or (_lvl_stop is not None and _lvl_stop != stop) \
            or (structure.entry_level is not None
                and _lvl_entry is None
                and (_lvl_entry_ratio is None
                     or _lvl_entry_ratio
                     != _stated_ratio(str(entry)))) \
            or (structure.stop_level is not None
                and _lvl_stop is None
                and (_lvl_stop_ratio is None
                     or _lvl_stop_ratio
                     != _stated_ratio(str(stop)))):
        _target = None
        _room = None
    _raw_r = None
    if _target is not None and _target > 0 and stop_dist \
            and (_target - entry) * direction > 0:
        _raw_r = abs(_target - entry) / stop_dist
        expected_r_basis = ("geometric — first structural target "
                            "over stop; not a calibrated "
                            "expectation of realized R (no "
                            "out-of-sample realized-R calibration "
                            "exists yet)")
    elif _room is not None and _room > 0:
        _raw_r = _room
        expected_r_basis = ("geometric — journey room; not a "
                            "calibrated expectation of realized R "
                            "(no out-of-sample realized-R "
                            "calibration exists yet)")
    if _raw_r is not None:
        # Finite and capped: an overflowing or degenerate
        # geometry records the cap, named — never inf/NaN
        # into the journal's R statistics.
        if not math.isfinite(_raw_r) \
                or _raw_r > EXPECTED_R_CAP:
            expected_r = EXPECTED_R_CAP
            expected_r_basis += (
                f"; capped at {EXPECTED_R_CAP:.0f}R")
        else:
            # Truncate toward zero (judge10a): rounding
            # dressed 19.99996R as the 20R cap and
            # 1.99996R as 2R in the journal.
            expected_r = math.floor(
                _raw_r * 10000 + 1e-9) / 10000

    reaction_for = [r for r in counted_reads
                    if r[0] in ("displacement", "acceptance",
                                "follow_through")
                    and r[1] == direction]
    side = "LONG" if direction == 1 else "SHORT"
    supported_side = ("LONG" if supported == 1 else
                      "SHORT" if supported == -1 else "none")
    reads_text = "; ".join(
        f"{name} {('LONG' if d == 1 else 'SHORT' if d == -1 else '—')} "
        f"({note})" for name, d, note in counted_reads) \
        or "no reads measured"

    def _block(decision, category, reason):
        # An abstain against the anchor names it — the same
        # shape as the P1 conflict clause: the anchor is
        # evidence, and the reason says which evidence
        # the abstain stands on.
        if (decision == "abstain" and anchor
                and anchor.get("action") == "against"):
            reason += (f" — D1+H4 anchor {anchor['side']:+d} "
                       f"against the candidate")
        return {
            "mode": "live", "rung": "code",
            "decision": decision, "direction": supported,
            "expected_r": expected_r,
            "confidence": confidence,
            "confidence_basis": confidence_basis,
            "expected_r_basis": expected_r_basis,
            "market_state": market_state,
            "structure": structure.to_dict(),
            "reason": reason,
            "reason_category": category,
        }

    # The evidence supports neither side — there is no
    # scenario to follow.  When the TF agreement had a
    # majority that did not vote (HTFs all absent), the reason
    # names the missing structure read instead of claiming a
    # direction from it.
    if supported == 0 and present == 0:
        return _block(
            "abstain", CATEGORY_REGIME,
            f"no measured direction ({reads_text}) — no reads "
            f"measured; the evidence supports neither side and "
            f"there is no trade to take{_tf_htf_note}")
    # A reversal with no voting evidence: the only measured
    # reads are context disagreement, and the reaction at the
    # level has not answered.  The reversal's confirmation is
    # its rejection at the zone — without it there is nothing
    # to take on, and the context disagreement alone never
    # vetoes a reversal.
    if reversal and supported == 0 and not voting_reads:
        return _block(
            "abstain", CATEGORY_QUALITY,
            f"no voting evidence for a reversal ({reads_text}) "
            f"— the only measured reads are context "
            f"disagreement and the reaction at the level has "
            f"not answered; a reversal needs its rejection at "
            f"the zone to confirm it{_tf_htf_note}")
    # The evidence supports both sides equally — the
    # scenarios conflict, and a conflict is a wait.
    if supported == 0:
        return _block(
            "abstain", CATEGORY_REGIME,
            f"no measured direction ({reads_text}) — the reads "
            f"split evenly; the evidence conflicts and supports "
            f"both scenarios")
    # The supported scenario is the other side — the
    # candidate fights the market.
    if supported != direction:
        return _block(
            "abstain", CATEGORY_DIRECTION,
            f"structure reads {supported_side} "
            f"({reads_text}) — the candidate is {side} "
            f"and fights the measured direction")
    # The reaction has not answered at the level — the
    # candle sequence has not shown the move.  Context
    # alone (bias, score) never takes a trade.
    if not reaction_for:
        return _block(
            "abstain", CATEGORY_QUALITY,
            f"structure reads {side} but no reaction "
            f"read confirms it ({reads_text}) — "
            f"displacement / acceptance / follow-"
            f"through have not shown the move")
    # Minimum evidence: a take needs at least 2 measured
    # reads.  A single read — however strong — is too thin
    # to take a trade on.  This sits after the
    # fights-direction and no-reaction abstains, so those
    # keep their own reasons.
    if present < 2:
        return _block(
            "abstain", CATEGORY_REGIME,
            f"too little evidence: {present} read measured "
            f"({reads_text}) — a take needs at least 2 "
            f"measured reads")
    # The supported scenario is the candidate's and the
    # reaction has answered: take.
    payoff_text = (f"payoff {expected_r}R to the first "
                   f"structural target") if expected_r is not None \
        else ("no first target measured — the trade rides "
              "its stop and the room")
    tie_note = (" — tie broken by the reaction read "
                "(HTF bias dissents as evidence, never a block)") \
        if tie_broken_by_reaction else ""
    return _block(
        "take", CATEGORY_QUALITY,
        f"structure reads {side}: {reads_text} — the "
        f"candidate agrees with the supported scenario on "
        f"{len(reaction_for)} reaction read(s); "
        f"{payoff_text}{tie_note}")


def evaluate_judgment(*, candidate: dict, decision: dict | None,
                      evidence: dict | None, context: dict | None,
                      frames: dict | None = None,
                      entry_tf: str | None = None,
                      reader: dict | None = None) -> dict:
    """One judgment for one evaluated candidate — the code
    verdict, the judgment, always.  Pure: same measured
    structure in, same verdict out.  The returned block is
    journaled on the ``judgment`` record, with the runner
    overstamping ``mode`` with the effective authority mode
    (see the module docstring).  ``decision`` (the gate
    stack's floor result) rides the record as evidence; it
    does not weigh the verdict — the verdict is the
    scenarios competing on the structure's reads.  ``frames``
    is the live path's bars; without them the reaction reads
    are absent and the verdict reads the funnel's measured
    structure only.  ``reader`` is the Paul reader's
    measurement for this candidate — it rides the
    measurement, exactly as the strict-mode reference
    builds it; dropping it would silently read the
    snapshot's aggregates instead.  None means the reader
    did not run: the measurement then reads the snapshot's
    aggregates when one exists, else absent — the designed
    degradation (native routes never get a reader; the
    reader can be off), and the verdict records which source
    fed each aggregate (``tf_agreement_source`` /
    ``confluence_source`` on the market-context block), so
    a reader-less verdict never claims a reader read it."""
    # Snapshot the decision BEFORE any foreign callback
    # (chart-read to_dict, frame iterrows) runs: a callback
    # mutating the caller's decision dict rewrote the
    # journaled floor after measurement (judge9a TOCTOU).
    decision = _snapshot_guarded(decision)
    # Candidate snapshot before any foreign callback
    # (judge10a): a chart/frame callback flipping the
    # caller's candidate direction/geometry mid-measure
    # had the verdict judge a trade never presented.
    candidate = _snapshot_guarded(candidate)
    structure = measure_decision_structure(
        candidate=candidate, evidence=evidence,
        context=context, frames=frames, entry_tf=entry_tf,
        decision=decision, reader=reader)
    verdict = verdict_from_structure(structure, candidate)
    # The gate stack's floor result rides the record as
    # evidence (the Asymmetry score it measured, the floor
    # it set) — never a verdict input.
    floor_result = _dict(_dict(decision).get("floor_result"))
    if floor_result:
        verdict["floor_result"] = {
            "floor": _bounded_f(floor_result.get("floor"),
                                -1e6, 1e6),
            "total": _bounded_f(floor_result.get("total"),
                                -1e6, 1e6)}
    return verdict
