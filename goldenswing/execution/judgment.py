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
from dataclasses import dataclass, field
from itertools import islice as _islice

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


def _f(value, default=None):
    # Exact numbers only (judge4a): a numeric string is not a
    # measurement the desk made -- "72" asymmetry, "40" ADR and
    # "10" stop distance were coerced into recorded evidence.
    # NaN/inf is likewise absent, never a measurement.
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)):
        return default
    try:
        # Underlying value: a float/int subclass __float__
        # override lies about the stored number (intel6c:
        # F(1.0) read as a 3900 entry and took).
        out = float.__float__(value) if isinstance(value, float) \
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
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)):
        return None
    try:
        out = float.__float__(value) if isinstance(value, float) \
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
}


def _stated_f(value):
    """The number a stated field carries in any dress, or
    None when it carries none.  Blocking checks only."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return _exact_f(value)
    if isinstance(value, str):
        text = str.__str__(value).strip()
        if _NUMERIC_STR_RE.match(text):
            try:
                out = float(text)
            except ValueError:
                return None
            return out if math.isfinite(out) else None
        return None
    # Decimal / Fraction register as numbers.Number; numpy
    # scalars carry their module.  float() on those exact
    # types is their stored value, never a forged callback
    # (a forged class spoofing the module name is not a
    # numbers.Number and its type name is not a scalar).
    import numbers as _numbers
    cls = type(value)
    if isinstance(value, _numbers.Number) \
            and not isinstance(value, complex) \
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
    if isinstance(value, str):
        text = str.__str__(value).strip().casefold()
        word = _DIRECTION_WORDS.get(text) or \
            _DIRECTION_WORDS.get(
                "".join(ch for ch in text if ch.isalnum()))
        if word:
            return word
        # A huge numeric string is a stated sign even
        # when float() overflows it (judge12a).
        if _NUMERIC_STR_RE.match(text):
            try:
                out = float(text)
            except ValueError:
                out = None
            if out is not None and not math.isfinite(out):
                return -1 if text.startswith("-") else 1
    f = _stated_f(value)
    if f is not None and abs(abs(f) - 1.0) <= 1e-4:
        return 1 if f > 0 else -1
    # Huge-int / Decimal hair (judge12a): a stated
    # magnitude float() cannot hold still states its
    # sign; blocking/dissent checks only, never a mint.
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        raw = int.__int__(value)
        return (1 if raw > 0 else -1) if abs(raw) >= 1 else 0
    import numbers as _numbers
    if isinstance(value, _numbers.Number) \
            and not isinstance(value, complex):
        try:
            if value >= 1:
                return 1
            if value <= -1:
                return -1
        except Exception:  # noqa: BLE001 - unreadable dress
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
    if isinstance(value, str) and str.__str__(
            value).strip().casefold() in (
            "flat", "neutral", "none", "mixed"):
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


def _dict(value) -> dict:
    # Plain copy of the underlying storage: a dict subclass
    # whose get() forges candidate/evidence fields is read
    # as what it actually holds (intel6c lying-dict take).
    # Keys are normalised to their stored text and the
    # first voice wins a normalised collision — a second
    # stored "direction" (hash-forged twin) never silently
    # overwrites the first (judge7a duplicate keys).
    # An oversized mapping is absent, never a truncated read
    # that could drop a dissent.
    if not isinstance(value, dict) or dict.__len__(value) > 10000:
        return {}
    # perf22c: exact dict, exact str keys — normalisation
    # is the identity and no collision can occur.
    if type(value) is dict and \
            {type(k) for k in value} <= _STR_ONLY:
        return dict(value)
    out = {}
    for key, item in dict.items(value):
        plain = _plain_key(key)
        if plain is not _DROP_KEY and plain not in out:
            out[plain] = item
    return out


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
    if _depth > 2 or not isinstance(value, dict):
        return out
    plain = _dict(value)
    for key in _WRAPPER_KEYS:
        inner = plain.get(key)
        if isinstance(inner, dict):
            out.append(_dict(inner))
            out.extend(_nested_dicts(inner, _depth + 1))
    return out


def _candidate_nested_bad(candidate) -> bool:
    cand = _dict(candidate)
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
    agg = _dict(agg)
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
                    if isinstance(vals, (set, frozenset)):
                        rows = list(vals) if len(vals) <= 256 \
                            else None
                    else:
                        rows = _seq_items(vals, 256)
                    if rows is None:
                        return None
                    return {_canon_label(v) for v in rows
                            if isinstance(v, str)}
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
            if plain is not _DROP_KEY and plain not in out:
                out[plain] = _snapshot_plain(
                    item, _depth + 1, _stack)
        return out
    rows = None
    if kind is list or kind is tuple \
            or issubclass(kind, (list, tuple)):
        rows = _seq_items(value, 10000)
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
        "goldenswing.live.displacement",
    )

    def __enter__(self):
        self._saved = []
        mods = [sys.modules[__name__]]
        mods += [sys.modules[name] for name in self._MODULES
                 if name in sys.modules]
        for mod in mods:
            snap = {}
            for key, value in list(mod.__dict__.items()):
                if key == "__builtins__":
                    continue
                copied = None
                if type(value) is dict:
                    copied = dict(value)
                elif type(value) is set:
                    copied = set(value)
                elif type(value) is list:
                    copied = list(value)
                snap[key] = (value, copied)
            self._saved.append((mod, snap))
        return self

    def __exit__(self, *_exc):
        for mod, snap in reversed(self._saved):
            for key in list(mod.__dict__):
                if key not in snap and key != "__builtins__":
                    del mod.__dict__[key]
            for key, (value, copied) in snap.items():
                if copied is not None:
                    try:
                        value.clear()
                        if type(value) in (dict, set):
                            value.update(copied)
                        else:
                            value.extend(copied)
                    except Exception:  # noqa: BLE001, S110
                        pass
                mod.__dict__[key] = value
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
})

#: Leet digit spellings of letters, for WORD identities only
#: (confluence pieces): "0b" is "ob".  Never applied where
#: digits are significant (TF names, counts).
_LEET = str.maketrans({"0": "o", "1": "l", "3": "e", "4": "a",
                       "5": "s", "7": "t", "8": "b", "2": "z"})


def _exact_str(value):
    """Underlying text of a str, or None: subclass overrides
    of strip/eq/__str__ never forge an identity."""
    return str.__str__(value) if isinstance(value, str) else None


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
_HTML_NUM_RE = re.compile(r"&#(x[0-9a-fA-F]+|\d+);")
_HTML_NAMED_RE = re.compile(
    r"&(lowbar|equals|colon|sol|hyphen|period|commat|num|"
    r"percnt|amp|quot|apos|lpar|rpar);")
_HTML_NAMED = {"lowbar": "_", "equals": "=", "colon": ":",
               "sol": "/", "hyphen": "-", "period": ".",
               "commat": "@", "num": "#", "percnt": "%",
               "amp": "&", "quot": '"', "apos": "'",
               "lpar": "(", "rpar": ")"}
_ESCAPE_RE = re.compile(
    r"\\u([0-9a-fA-F]{4})|\\x([0-9a-fA-F]{2})")


def _decoded_char(code: int, raw: str) -> str:
    if 32 <= code < 127:
        ch = chr(code)
        if ch.isalnum() or ch in " _-=:./%#@":
            return ch
    return raw


def _decode_encoded(text: str) -> str:
    # Bounded, but deep enough for quadruple encoding
    # (judge11a: "api_key%2525253D..." journaled verbatim
    # after three passes left "%3D" undecoded).
    for _ in range(8):
        prev = text
        text = _PERCENT_RE.sub(
            lambda m: _decoded_char(
                int(m.group(1), 16), m.group(0)), text)
        text = _HTML_NUM_RE.sub(
            lambda m: _decoded_char(
                int(m.group(1)[1:], 16)
                if m.group(1).startswith("x")
                else int(m.group(1)), m.group(0)), text)
        text = _HTML_NAMED_RE.sub(
            lambda m: _HTML_NAMED[m.group(1)], text)
        text = _ESCAPE_RE.sub(
            lambda m: _decoded_char(
                int(m.group(1) or m.group(2), 16),
                m.group(0)), text)
        if text == prev:
            break
    return text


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
    r"\.[A-Za-z0-9_-]{4,}")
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
    return False


#: perf21c: _redact_secrets is a pure function of the exact
#: text and the verdict path runs it ~84x per judgment over
#: mostly repeating keys/labels/notes.  Bounded cache; a miss
#: computes the original redaction whole.
_REDACT_CACHE: dict = {}


def _redact_secrets(text: str) -> str:
    if type(text) is str and len(text) <= 512:
        cached = _REDACT_CACHE.get(text)
        if cached is not None:
            return cached
        out = _redact_secrets_uncached(text)
        if len(_REDACT_CACHE) >= 8192:
            _REDACT_CACHE.clear()
        _REDACT_CACHE[text] = out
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
    r"|sweep_[a-z0-9_]*|planned_[a-z0-9_]*|pin_bar)"
    r"\s*[:=]\s*[^\s\"',;]+")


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
    return "".join(ch for ch in text if ch.isalnum())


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
    "the", "a", "an", "price", "strong", "weak", "signal",
    "read", "reads", "vote", "voice", "check", "scan",
    "usd", "xau", "xauusd", "gold", "eur", "gbp", "jpy",
    "pre", "post", "by", "closes", "close", "held",
    "failed", "majority", "pieces", "piece", "x"))
_READ_AFFIXES = (
    "xauusd", "displacement", "usd", "xau", "gold",
    "signal", "voice", "check", "scan", "read", "vote",
    "price", "pre", "post", "the")


def _read_name(value):
    if type(value) is str and value in _EXACT_READ_NAMES:
        return value
    if not isinstance(value, str):
        return None
    canon = _canon_label(value).translate(_LEET)
    hit = _KNOWN_READ_BY_CANON.get(canon) or \
        _KNOWN_READ_BY_CANON.get(
            _canon_label(value).strip("0123456789")
            .translate(_LEET))
    if hit:
        return hit
    text = _decode_encoded(str.__str__(value))
    tokens = [t for t in re.split(r"[^A-Za-z0-9]+", text)
              if t]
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
    if rows is None and isinstance(reads, (set, frozenset)):
        rows = list(reads) if len(reads) <= 256 else None
    if rows is None and isinstance(reads, dict):
        # {name: direction} is the same council stated as
        # a mapping (judge12a dict-container dissent).
        plain = _dict(reads)
        rows = [(k, v, "") for k, v in plain.items()] \
            if len(plain) <= 256 else None
    if rows is None and reads is not None \
            and not isinstance(reads, (str, bytes, dict)):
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
        _row_dress = _container_dress or isinstance(r, dict)
        if isinstance(r, dict):
            # Dict-row / wrapper-row reads (judge12a):
            # {"name":..., "direction":...} and
            # {"meta": {"name":..., "direction":...}}.
            row = _dict(r)
            for _wrap in ("meta", "execution", "geometry",
                          "read", "detail", "details",
                          "wrapper", "payload", "data"):
                inner = _dict(row.get(_wrap))
                if inner and not any(
                        k in row for k in
                        ("name", "read", "label")):
                    row = inner
                    break
            name = row.get("name", row.get(
                "read", row.get("label")))
            d = row.get("direction", row.get(
                "side", row.get("bias")))
            note = row.get("note", row.get("reason", ""))
            parts = (name, d, note)
        else:
            parts = _seq_items(r, 3)
            if parts is None or len(parts) != 3:
                continue
        name, d, note = parts
        if not isinstance(name, str):
            continue
        name = _read_name(name)
        if name is None:
            continue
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
    if not isinstance(value, dict):
        return []
    return list(_islice(dict.items(value), 1000))


def _deep(value, _depth=0, _seen=None):
    """Sanitised deep copy for journaled blocks (aliasing:
    mutating the caller's dict must not rewrite a verdict
    already made; a cyclic / object-bearing / NaN-bearing
    block must not poison the journal record -- judge4a).
    Plain JSON scalars, str keys, bounded depth/size only."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        value = int.__int__(value)
        return value if abs(value) <= 10 ** 18 else None
    if isinstance(value, float):
        value = float.__float__(value)
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        return _redact_secrets(
            str.__str__(value).replace("\x00", ""))[:4096]
    if _depth > 12:
        return {} if isinstance(value, dict) else []
    _seen = set() if _seen is None else _seen
    if isinstance(value, dict):
        if id(value) in _seen:
            return {}
        _seen = _seen | {id(value)}
        out = {}
        for k, v in _islice_items(value):
            if not isinstance(k, str):
                continue
            # Sanitised-key collision ("a\\x00b" vs "ab", or a
            # 256-char truncation twin): first voice wins,
            # never a silent overwrite (intel5c).
            key = _redact_secrets(
                str.__str__(k).replace("\x00", ""))[:256]
            if key not in out:
                out[key] = _deep(v, _depth + 1, _seen)
        return out
    if isinstance(value, (list, tuple)):
        if id(value) in _seen:
            return []
        _seen = _seen | {id(value)}
        if isinstance(value, list):
            rows = [list.__getitem__(value, i) for i in
                    range(min(list.__len__(value), 1000))]
        else:
            rows = [tuple.__getitem__(value, i) for i in
                    range(min(tuple.__len__(value), 1000))]
        return [_deep(v, _depth + 1, _seen) for v in rows]
    if isinstance(value, (set, frozenset)):
        # A stated set is stated evidence (judge11a):
        # journaling it as absent let a confluence score
        # vote through the against-set it carried.
        if id(value) in _seen or len(value) > 1000:
            return []
        _seen = _seen | {id(value)}
        rows = [_deep(v, _depth + 1, _seen) for v in value]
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
    if isinstance(value, str):
        tokens = [_canon_label(t).upper() for t in
                  re.split(r"[^A-Za-z0-9]+",
                           _decode_encoded(
                               str.__str__(value))) if t]
        kept = [t for t in tokens if t not in _TF_FILLER]
        for cand in ("".join(kept), "".join(tokens)):
            if cand in _TF_ALIASES:
                return _TF_ALIASES[cand]
    canon = _canon_label(value).upper()
    return _TF_ALIASES.get(canon, canon)


def _snapshot_chart_read(read):
    """One chart read frozen before any callback runs: a
    plain dict snapshot, or a bare clone carrying a plain
    snapshot of the object's stored fields — a sibling
    read's to_dict (or the entry frame's tail) mutating
    this read mid-scan flipped its dissent to support
    (judge11a TOCTOU)."""
    if isinstance(read, dict):
        snap = _snapshot_plain(read)
        if isinstance(snap, dict):
            _raw_bias = _dict(read).get("bias")
            if _raw_bias is not None \
                    and snap.get("bias") is None:
                # Dress bias the plain snapshot erased:
                # keep its stated value as a marker so a
                # duplicate contradiction still reads.
                _present, _value = _stated_bias(_raw_bias)
                snap["bias"] = str(_value) \
                    if _value is not None else "unreadable"
        return snap
    if hasattr(read, "to_dict"):
        try:
            fields = vars(read)
        except TypeError:
            return read
        if isinstance(fields, dict):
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
    if isinstance(value, str):
        filler = {"very", "really", "followthrough",
                  "follow", "through", "displacement",
                  "acceptance", "by", "closes", "close",
                  "at", "the", "level", "firm", "price"}
        tokens = [_canon_label(t) for t in re.split(
            r"[^A-Za-z0-9]+",
            _decode_encoded(str.__str__(value))) if t]
        kept = [t for t in tokens if t not in filler]
        for token in kept:
            for state in allowed:
                state_canon = _canon_label(state)
                if token in (state_canon, state_canon + "s",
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
        if tf not in _ALL_TFS or not isinstance(read, dict):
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
    agg = _dict(agg)
    sides = {}
    for key in ("agree", "conflict"):
        vals = agg.get(key)
        if isinstance(vals, (set, frozenset)):
            vals = list(vals) if len(vals) <= 64 else None
        else:
            vals = _seq_items(vals, 64)
        if vals is None:
            return False
        sides[key] = {_canon_tf(v)
                      for v in vals if isinstance(v, str)}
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
    if not isinstance(tf_agreement, dict) \
            or not majority or not direction:
        return False
    if _agg_nested_bad(tf_agreement, "majority",
                       ("agree", "conflict")):
        return False
    tf_agreement = _dict(tf_agreement)

    def _side(key):
        vals = tf_agreement.get(key)
        if isinstance(vals, (set, frozenset)):
            if len(vals) > 64:
                return None
            vals = list(vals)
        else:
            vals = _seq_items(vals, 64)
            if vals is None:
                return None
        out = set()
        for v in vals:
            tf = _canon_tf(v) \
                if isinstance(v, str) else ""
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
    conf = _dict(confluence)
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
        piece = _canon_label(a).translate(_LEET)
        # Affix / currency twins are the same piece
        # (judge12a: ob + ob_usd / usd_ob / ob2 / xau_ob
        # counted as two pieces and voted).
        if isinstance(a, str):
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
                    _decode_encoded(str.__str__(a)),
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
        if isinstance(raw, (set, frozenset)):
            if len(raw) > 256:
                return None
            rows = list(raw)
        else:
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
            if piece[::-1] not in out:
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

    def _agg_unreadable(agg, keys):
        agg = _dict(agg)
        return any(
            agg.get(k) is not None and not isinstance(
                agg.get(k), (list, tuple, set, frozenset))
            for k in keys)

    def _score_dress(agg):
        agg = _dict(agg)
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
    candidate = candidate if isinstance(candidate, dict) else {}
    evidence = _snapshot_guarded(evidence)
    evidence = evidence if isinstance(evidence, dict) else {}
    context = _snapshot_guarded(context)
    context = context if isinstance(context, dict) else {}
    decision = _snapshot_guarded(decision)
    reader = _snapshot_guarded(reader)
    reader = reader if isinstance(reader, dict) else {}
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
            _core = _direction(_dict(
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
                _core = _direction(_dict(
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
            isinstance(_inner.get(_agg), dict)
            and _agg_nested_bad(
                {**_dict(_orig_reader.get(_agg)),
                 "meta": _inner.get(_agg)},
                _core_key, _lists)
            for _inner in _nested_dicts(_orig_reader))
        if _reader_nested_bad:
            _core = _direction(_dict(
                _orig_reader.get(_agg)).get(_core_key)) or 1
            reader[_agg] = (
                {"majority": _core, "agree": [],
                 "conflict": []}
                if _agg == "tf_agreement" else
                {"direction": _core, "score": 0,
                 "pieces": [], "against": []})
        _mc_nested_bad = _agg_nested_bad(
            _orig_mc.get(_agg), _core_key, _lists) or any(
            isinstance(_inner.get(_agg), dict)
            and _agg_nested_bad(
                {**_dict(_orig_mc.get(_agg)),
                 "meta": _inner.get(_agg)},
                _core_key, _lists)
            for _inner in _nested_dicts(_orig_mc))
        if isinstance(evidence.get("market_context"), dict) \
                and _mc_nested_bad:
            _core = _direction(_dict(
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
    if _candidate_nested:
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
    candidate = _snapshot_guarded(candidate)
    candidate = candidate if isinstance(candidate, dict) else {}
    if not isinstance(structure, DecisionStructure):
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
    # Plain nested fields materialised BEFORE chart-read
    # callbacks run (judge9a): the cleaned chart reads are
    # evidence the TF aggregate is checked against, and a
    # callback mutating the caller's nested dicts mid-check
    # must not rewrite the evidence being judged.
    _chart_oversized = isinstance(
        structure.chart_reads, dict) and \
        dict.__len__(structure.chart_reads) > 64
    # Aggregate container dress, read before _deep
    # dress-strips it (judge11a): a generator pieces /
    # against list stated evidence _deep journaled as
    # absent, and the score voted through it.
    def _agg_bad(agg, keys):
        agg = _dict(agg)
        return any(
            agg.get(k) is not None and not isinstance(
                agg.get(k), (list, tuple, set, frozenset))
            for k in keys)

    _tf_agg_bad = _agg_bad(structure.tf_agreement,
                           ("agree", "conflict"))
    _conf_agg_bad = _agg_bad(structure.confluence,
                             ("pieces", "against")) or (
        _dict(structure.confluence).get("score") is not None
        and _exact_f(
            _dict(structure.confluence).get("score")) is None)
    structure.tf_agreement = _deep(_dict(structure.tf_agreement))
    structure.confluence = _deep(_dict(structure.confluence))
    if isinstance(structure.situation, dict):
        structure.situation = _deep(structure.situation)
    if isinstance(structure.market_context, dict):
        structure.market_context = _deep(
            structure.market_context)
    if isinstance(structure.census, dict):
        structure.census = _deep(structure.census)
    if isinstance(structure.anchor, dict):
        structure.anchor = _deep(structure.anchor)
    structure.bars = _clean_bars(structure.bars)
    if isinstance(structure.reads, (list, tuple)):
        # Deep plain snapshot (judge11a): a shallow list
        # copy shared the inner read rows, and a chart
        # callback flipped their directions mid-judgment.
        # Dress directions survive the snapshot only as
        # words/strings; Decimal rows become absent here,
        # so capture dress dissent before snapshotting.
        _raw_reads = _seq_items(structure.reads, 256) or []
        _dress_dissent = []
        for _row in _raw_reads:
            _parts = _seq_items(_row, 3)
            if _parts is not None and len(_parts) == 3 \
                    and isinstance(_parts[0], str) \
                    and not _direction(_parts[1]) \
                    and direction \
                    and _stated_direction(_parts[1]) == -direction:
                _dress_dissent.append(
                    (_parts[0], -direction, _parts[2]))
        structure.reads = _snapshot_guarded(structure.reads) \
            + _dress_dissent
    if not isinstance(structure.reads, (list, tuple)):
        # Generator/set/dict council (judge12a):
        # materialise through the same cleaning before
        # chart callbacks run, so dissent stated in that
        # container counts and callbacks cannot rewrite it.
        structure.reads = _clean_reads(
            structure.reads,
            against=-direction if direction else 0)
    structure.chart_reads = _clean_chart_reads(
        structure.chart_reads)
    # A reversal candidate (PlaybookSpec.reversal, carried on the
    # candidate by the runner): the trade is entered BECAUSE price
    # turned at the zone/level, so disagreement with recent
    # structure is the premise, not evidence against it.
    reversal = candidate.get("reversal") is True
    entry = _exact_f(candidate.get("entry"))
    stop = _exact_f(candidate.get("stop"))
    if _candidate_nested_bad(candidate):
        # Nested wrapper states a different trade
        # (judge12a): no trade to judge.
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
        _disp_state = _enum(structure.displacement, _DISP,
                            "absent")
        _disp_dir = _direction(structure.displacement_direction)
        if name == "displacement":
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
        elif name == "acceptance":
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
            if _closes == 0.0 and state in (
                    "accepted", "forming") \
                    and _exact_f(
                        structure.acceptance_closes) is None:
                # Closes stated as dress zero is a stated
                # count, not the absent-field default.
                return False
        elif name == "follow_through":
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
            if _tf_agg_bad:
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
            if _conf_agg_bad:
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
            if not agg or _tf_agg_bad or _agg_nested_bad(
                    agg, "majority", ("agree", "conflict")):
                return False
            majority = _direction(agg.get("majority"))
            return bool(majority) and (
                majority != d or not _tf_agreement_votes(
                    agg, majority, direction or d))
        if name == "confluence":
            conf = _dict(structure.confluence)
            if not conf or _conf_agg_bad or _agg_nested_bad(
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
    if (_lvl_entry is not None and _lvl_entry != entry) \
            or (_lvl_stop is not None and _lvl_stop != stop):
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
