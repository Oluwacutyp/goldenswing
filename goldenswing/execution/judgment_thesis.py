"""Judgment core S2 (owner spec approved 2026-11-02): the
five-scenario market read, the trade plan, and thesis maintenance.

S1 (judgment.py) judges ONE candidate at a time.  S2 sits above
it: on every evaluation cycle the core reads the WHOLE market —
the bedrock regime, posture, day type, ADR state, SMT and the
desk's own candidate flow — and maintains ONE live thesis:

- five competing scenarios are priced every cycle: **bullish**,
  **bearish**, **range**, **reversal**, **continuation**;
- the winner is chosen openly: it carries the evidence lines that
  fund it and the named conditions that would invalidate it;
- a directional winner becomes a THESIS with an actionable plan
  (entry conditions, invalidation, target, execution method,
  management horizon — seeded from the freshest aligned candidate
  when the desk has one, scenario-only otherwise);
- the thesis is MAINTAINED across cycles: refreshed while it
  keeps winning, invalidated the cycle its named conditions are
  observed, superseded when a rival scenario wins decisively,
  expired when validity conviction collapses under continuous
  re-judgment (owner 2026-12-12: never on a horizon clock or a
  range-challenge count — age and challenges are evidence).
  Every transition is a journal event; history is preserved,
  never silently overwritten.

REVISION (owner approval 2026-11-04, the missed-move program):
maintenance above was not enough — the Nov 3 bearish thesis
stated its own invalidation price (3944.42) and then journaled
nothing while price ran through it to 4046, because the keeper
never saw price and erosion short of a named trigger was
invisible.  The lifecycle now REVISES:

- every surviving cycle re-prices the thesis's own scenario
  against the fresh assessment; a material erosion of its
  probability from its peak (structure intact, no trigger
  fired) journals ``thesis_weakened`` — a new thesis VERSION
  (version + supersedes pointer + the exact evidence: scenario
  probabilities before/after and the facts that moved) — and
  the thesis stands, weakened, still parenting its setups;
- the thesis's stated invalidation terms are evaluated AS DATA
  every cycle: the named triggers (regime flip, structure
  break) AND the plan's ``invalidation_price`` — a price cross
  invalidates exactly like a named trigger;
- a decisive rival REPLACES the thesis: the old one closes
  ``superseded`` and the new thesis record points back at it
  (``supersedes``), so version history is a chain, not a pile;
- candidates aligned with the live thesis are adopted as its
  CHILD setups (registered on the thesis, refreshed on
  re-emission); when a thesis closes, its unfilled children are
  journaled ``thesis_orphaned`` — never silently dropped.

DEPLOYMENT (owner ruling 2026-11-04): S1 stays shadow-only.
This S2 lifecycle is DEMO-ACTIVE for its own children: the
runner's shared order boundary (``_place_live_order``) consults
``gate_check`` and journals an orphaned child's parent state
as evidence (survey 4.3: it never cuts — the desk's own path
decides) — children of a live thesis and
independent, never-parented flow pass untouched.  The keeper
still never sizes, never steers independent playbooks, and the
friction gate / risk safeguards stay outside it, untouched.
Analytical confidence and evidence quality are carried as
SEPARATE fields, never blended.  Like S1, this is the
deterministic baseline — stated priors and response constants,
no fitted probabilities — that a later learned rung must beat
on chronological walk-forward.

PERSISTENCE (WS4 episode-replay residual #1, 2026-11-04): the
replay of the Nov 3–4 episode proved the keeper's state did
not survive engine restarts — journaled assessments stop at
16:00Z on Nov 3, Nov 4 runs journaled none, and the successor
thesis was still "active" at the 06:00Z scan only because each
restarted run re-created its own keeper from nothing.  A
thesis invalidated before a restart could equally wake up
active after one.  The keeper now snapshots its FULL state
(the live thesis with its version/state/children, the closed
history, the orphan set the order boundary recognises, the id
sequence) to an atomic JSON store beside the journal — the
SetupLifecycleStore pattern: tmp + fsync + rename, written on
EVERY mutation, never flushed at shutdown — and the runner
restores it at the first thesis-layer touch of a new run,
journaling the restoration.  A state file that cannot be
trusted refuses the thesis layer loudly (named event + note);
no keeper is ever started from a guessed-empty state while a
state file exists.
"""
from __future__ import annotations

import copy
import hashlib
import math
import os
import re
import sys
import time
import unicodedata
from dataclasses import dataclass, field
from functools import wraps
from pathlib import Path

from ..finite import clamp_finite
from ..state_io import (
    atomic_write_json,
    loads_state_json,
    read_state_text,
)

# Callback pin/restore + checksummed caches (judgment16c):
# a generator/custom-iterable/descriptor callback
# rebinding the judges/vocab or planting a cache entry
# mid-scan minted the verdict that followed and poisoned
# every later judge.  Pin before any callback zone,
# restore right after each zone and at judge exit;
# cache entries are key-bound checksummed, so a plain
# planted verdict recomputes whole.
_PIN_NAMES16 = (
    "_readings17", "_inner17", "_dechunk17",
    "_CACHE_SEAL17", "_cache_entry16",
    "_cached16", "_MORSE17", "_AUTH17",
    "_readings17", "_inner17", "_dechunk17",
    "_combinations17", "_CACHE_SEAL17",
    "_cache_entry16", "_cached16", "_MORSE17",
    "_AUTH17", "_SECRET17",
    "PRIORS", "SCENARIOS", "DIRECTIONAL",
    "_AUTH_PRE", "_AUTH_SUF",
    "_AUTH_SKELETONS16", "_MORSE", "_NATO",
    "_BRAILLE", "_CONFUSABLES", "_DRESSED_KNOWN",
    "_SECRET_RE", "_PEM_RE", "_BLOB_RE", "_LEET",
    "_ENTRY_CONDITIONS", "_TRIGGERS",
    "_CHUNKED_CACHE16", "_MARKER_CACHE16",
    "_CANDIDATES_CACHE16", "_TOKEN_CACHE16", "_authority_word",
    "_canonical_plains", "_chunked_plains",
    "_chunked_plains_uncached", "_chunked_plains_cached",
    "_authority_dressed", "_fresh_marker",
    "_fresh_marker_uncached", "_fresh_marker_cached",
    "_fresh_candidates", "_fresh_candidates_uncached",
    "_fresh_candidates_cached", "_dressed_candidates",
    "_dressed_text", "_redact_secrets",
    "_blob_is_secret", "_direction", "_fin",
    "_snapshot", "_seq", "_dict", "_vocab", "_word",
    "_child_identity", "_assessment_dissent",
    "_valid_assessment", "assess_market", "build_plan",
    "_decode_encoded", "_spaced_collapse", "_values_of",
    "_canon_key", "_twin_base", "_voice_key",
    "_callbackish", "_plain_state", "_plain",
    "_regime_text", "_parse_regime_label",
    "_variants16", "_token_readings16",
    "_jud18_bad", "_jud18_identity",
    "_jud18_token_readings", "_JUD18_AUTH18",
    "_JUD18_STEM", "_JUD18_SECRET",
    "_JUD18_DISSENT",
    "_jud18_dressed_identity",
    "_jud19_bad", "_jud19_identity",
    "_jud19_token_readings", "_JUD19_AUTH19",
    "_JUD19_STEM", "_JUD19_SECRET",
    "_JUD19_DISSENT",
    "_jud19_dressed_identity",
)
_PIN_STACK16 = []
_CHUNKED_CACHE16: dict = {}
_MARKER_CACHE16: dict = {}
_CANDIDATES_CACHE16: dict = {}


def _pin16():
    if _PIN_STACK16:
        return None
    saved = {}
    for _name in _PIN_NAMES16:
        if _name in globals():
            _value = globals()[_name]
            _copy = (dict(_value) if type(_value) is dict
                     else set(_value)
                     if type(_value) is set
                     else list(_value)
                     if type(_value) is list else None)
            saved[_name] = (_value, _copy)
    _PIN_STACK16.append(saved)
    return saved


def _apply_pin16(saved):
    _tampered = False
    for _name, (_value, _copy) in saved.items():
        if globals().get(_name) is not _value:
            _tampered = True
            globals()[_name] = _value
        if _copy is not None and _value != _copy:
            _tampered = True
            if type(_value) is list:
                _value[:] = _copy
            else:
                _value.clear()
                _value.update(_copy)
    if _tampered:
        for _name, (_value, _copy) in saved.items():
            _clear = getattr(_value, "cache_clear", None)
            if callable(_clear):
                try:
                    _clear()
                except Exception:  # noqa: BLE001, S110
                    pass


def _restore16(saved):
    if saved is None:
        _restore_current16()
        return
    _apply_pin16(saved)
    for _i in range(len(_PIN_STACK16) - 1, -1, -1):
        if _PIN_STACK16[_i] is saved:
            del _PIN_STACK16[_i]
            break


def _restore_current16():
    if _PIN_STACK16:
        _apply_pin16(_PIN_STACK16[-1])


def _pinned16(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        _pin = _pin16()
        try:
            return fn(*args, **kwargs)
        finally:
            _restore16(_pin)

    return wrapper


def _numpy_plain16(v):
    """Plain value of an exact numpy scalar (judgment16c):
    identity-checked against the loaded numpy module, so
    a spoofed module/name pair never runs item(); a
    lying subclass is not the exact type and refuses
    (stored-value paths still read float/str dress)."""
    _cls = type(v)
    if _cls.__module__ != "numpy":
        return None
    _module = sys.modules.get("numpy")
    if _module is None or getattr(
            _module, _cls.__name__, None) is not _cls:
        return None
    if _cls.__name__ not in (
            "float16", "float32", "float64", "longdouble",
            "int8", "int16", "int32", "int64", "uint8",
            "uint16", "uint32", "uint64", "bool_", "str_",
            "bytes_", "ndarray"):
        return None
    try:
        if _cls.__name__ == "ndarray" and v.size != 1:
            return None
        _item = v.item()
    except Exception:  # noqa: BLE001 - unreadable scalar
        return None
    if type(_item) in (bool, int, float, str, bytes):
        return _item
    if type(_item).__module__ == "numpy" and type(
            _item).__name__ in ("longdouble",):
        try:
            return float(_item)
        except (OverflowError, ValueError):
            return None
    return None


import secrets as _secrets17

_CACHE_SEAL17 = _secrets17.token_bytes(32)


def _cache_entry16(key, value, _seal=_CACHE_SEAL17):
    # Keyed per-process seal (judgment17): the old
    # unkeyed blake2b formula let a planted entry
    # sealed with it decide the next judge.
    _value = tuple(value)
    return (_value, hashlib.blake2b(
        repr(key).encode() + repr(_value).encode(),
        digest_size=16, key=_seal).digest())


def _cached16(cache, key, compute):
    try:
        _entry = cache.get(key)
    except Exception:  # noqa: BLE001 - hostile cache
        _entry = None
    if type(_entry) is tuple and len(_entry) == 2 \
            and type(_entry[0]) is tuple \
            and _entry[1] == hashlib.blake2b(
                repr(key).encode()
                + repr(_entry[0]).encode(),
                digest_size=16,
                key=_CACHE_SEAL17).digest():
        return list(_entry[0])
    _value = compute(key)
    try:
        if len(cache) >= 4096:
            cache.clear()
        cache[key] = _cache_entry16(key, _value)
    except Exception:  # noqa: BLE001, S110
        pass
    return list(_value)


SCENARIOS = ("bullish", "bearish", "range", "reversal",
             "continuation")
DIRECTIONAL = ("bullish", "bearish", "reversal", "continuation")

#: Scenario priors (stated, not fitted).
PRIORS = {"bullish": 0.22, "bearish": 0.22, "range": 0.24,
          "reversal": 0.14, "continuation": 0.18}

#: DEPRECATED horizon/challenge defaults (owner 2026-12-12):
#: kept so old configs load; neither expires a thesis.
DEFAULT_TTL_HOURS = 24.0
DEFAULT_MIN_MARGIN = 0.08
DEFAULT_SWITCH_MARGIN = 0.05
DEFAULT_RANGE_CHALLENGE_LIMIT = 3
HEARTBEAT_SECONDS = 1800.0

#: Revision defaults (stated constants, like the priors): a
#: thesis whose own scenario probability falls this far from
#: its peak is WEAKENED (journaled, new version, thesis stands);
#: recovery to within the band of the peak clears the weakened
#: state.  Neither touches structure — a structural break is an
#: invalidation, never a weakening.
DEFAULT_WEAKEN_DROP = 0.10
DEFAULT_RECOVER_BAND = 0.03

#: How long after a thesis closes its orphaned children are
#: still recognised at the order boundary (the armed window: a
#: setup registered under the thesis can only be mid-flight
#: briefly — pendings arm inside an H1 window).  After it, a
#: re-emitted setup is the desk's own fresh candidate again.
ORPHAN_WINDOW_SECONDS = 3600.0

#: Child matching at the boundary uses the same at-level
#: tolerance as the Step-15 thesis-twin duplicate guard.
CHILD_MATCH_ATR_FRACTION = 0.25

#: Durable keeper state (WS4 residual #1): envelope identity
#: for the snapshot file.  A file that is not exactly this
#: kind/version is not keeper state and is never guessed at.
STATE_KIND = "judgment_thesis_state"
STATE_VERSION = 1

#: Keys a state snapshot must carry (the saved_ts stamp is
#: added by the store at write time and read opportunistically).
STATE_KEYS = ("seq", "active", "history", "last_emit",
              "range_challenges", "last_orphans",
              "orphan_close", "pending_supersedes")

#: The terminal statuses a closed thesis may carry in history.
CLOSED_THESIS_STATUSES = ("invalidated", "expired",
                          "superseded")


class ThesisStateError(RuntimeError):
    """Keeper state cannot be safely read, written or trusted.

    Raised with the SPECIFIC gap named (torn JSON, a missing
    field, an impossible status) — the runner journals it and
    disables the thesis layer for the run rather than starting
    from a guessed-empty keeper."""


class ThesisStateStore:
    """Durable keeper state: one atomic JSON snapshot beside
    the journal — the SetupLifecycleStore pattern (tmp write +
    fsync + rename, so a crash mid-write never leaves a torn
    file as the state of record).  The keeper writes on every
    mutation; this class owns only the file and its envelope.
    Semantic validation of the thesis records themselves lives
    on the keeper (``ThesisKeeper._validate_state``)."""

    def __init__(self, path: str | Path):
        if not isinstance(path, (str, Path)) or (
                isinstance(path, str) and not path.strip()):
            raise ThesisStateError(
                "thesis state path is not a file path")
        self.path = Path(path)

    def exists(self) -> bool:
        # lexists: a dangling symlink is corrupt state to load
        # (and refuse), not absence (win6c).
        return os.path.lexists(self.path)

    def save(self, state: dict) -> None:
        if not isinstance(state, dict):
            raise ThesisStateError("thesis state is not a record")
        payload = _plain_state(state)
        if not isinstance(payload, dict):
            raise ThesisStateError("thesis state is not a record")
        payload["saved_ts"] = time.time()
        try:
            # state_io seam: unique tmp, fsync file + directory,
            # strict JSON (non-finite -> null).  default=str
            # keeps datetimes/Decimals serializable as before.
            atomic_write_json(self.path, payload, default=str)
        except (TypeError, ValueError) as exc:
            raise ThesisStateError(
                f"thesis state is not serializable: {exc}"
            ) from exc
        except OSError as exc:
            raise ThesisStateError(
                f"thesis state write failed: {exc}") from exc

    def load(self) -> dict:
        try:
            # Strict seam (win6c): FIFO blocked, duplicate
            # kind/version keys read last-wins, 1e999 read inf.
            raw = read_state_text(self.path)
        except (OSError, ValueError) as exc:
            raise ThesisStateError(
                f"thesis state unreadable: {exc}") from exc
        try:
            state = loads_state_json(raw)
        except ValueError as exc:
            raise ThesisStateError(
                f"thesis state is torn (invalid JSON: {exc})"
            ) from exc
        if not isinstance(state, dict):
            raise ThesisStateError(
                "thesis state is not a state object "
                f"(got {type(state).__name__})")
        if state.get("kind") != STATE_KIND:
            raise ThesisStateError(
                "thesis state kind is not the keeper state kind")
        if type(state.get("version")) is not int \
                or state.get("version") != STATE_VERSION:
            raise ThesisStateError(
                "thesis state version is not the keeper "
                "state version")
        missing = [k for k in STATE_KEYS if k not in state]
        if missing:
            raise ThesisStateError(
                "thesis state is missing keys: "
                + ", ".join(missing))
        return state


@dataclass(frozen=True)
class ThesisConfig:
    ttl_hours: float = DEFAULT_TTL_HOURS
    min_margin: float = DEFAULT_MIN_MARGIN
    switch_margin: float = DEFAULT_SWITCH_MARGIN
    range_challenge_limit: int = DEFAULT_RANGE_CHALLENGE_LIMIT
    heartbeat_seconds: float = HEARTBEAT_SECONDS
    weaken_drop: float = DEFAULT_WEAKEN_DROP
    recover_band: float = DEFAULT_RECOVER_BAND

    def __post_init__(self):
        # A junk config never steers the keeper: NaN margins
        # silently disabled thesis creation, negative margins
        # created theses on noise (judgment4 slice C).
        def _bad(name, v, lo, hi, *, open_lo=False):
            f = _fin(v)
            if f is None or f > hi or (f <= lo if open_lo else f < lo):
                raise ValueError(
                    f"thesis config {name} is not in range")
        _bad("ttl_hours", self.ttl_hours, 0.0, 24.0 * 366,
             open_lo=True)
        _bad("min_margin", self.min_margin, 0.0, 1.0,
             open_lo=True)
        _bad("switch_margin", self.switch_margin, 0.0, 1.0)
        _bad("heartbeat_seconds", self.heartbeat_seconds, 0.0,
             7 * 86400.0)
        _bad("weaken_drop", self.weaken_drop, 0.0, 1.0,
             open_lo=True)
        _bad("recover_band", self.recover_band, 0.0, 1.0)
        # A zero margin/drop gate is no gate, and a recover
        # band at/above the weaken drop oscillates the thesis
        # weakened<->intact on the same probability (judge5c).
        if _fin(self.recover_band) >= _fin(self.weaken_drop):
            raise ValueError(
                "thesis config recover_band must be below "
                "weaken_drop")
        if _count(self.range_challenge_limit) is None:
            raise ValueError(
                "thesis config range_challenge_limit "
                "is not a count")


# ------------------------------------------------------------ exact seams
#: Executor price envelope [1e-4, 1e7] (intel5c: a 1e12
#: entry / 1e15 target seeded a plan on ratio arithmetic).
_PRICE_MIN = 1e-4
_PRICE_MAX = 1e7
_EPOCH_MAX = 253402300799.0
_COUNT_MAX = 1_000_000


def _fin(v) -> float | None:
    """Finite exact number or None (bool/str/huge-int absent).

    Decimal/Fraction dress is the number it states
    (judge11b), converted ordering-preservingly: a value a
    hair below a threshold whose float rounding lands ON
    the threshold steps one ulp back, never over it."""
    from decimal import Decimal
    from fractions import Fraction
    if isinstance(v, bool):
        return None
    _plain16 = _numpy_plain16(v)
    if _plain16 is not None:
        return float(_plain16) if type(_plain16) in (
            int, float) and math.isfinite(
                float(_plain16)) else None
    if isinstance(v, (Decimal, Fraction)):
        try:
            exact = Fraction(v) if type(v) is Decimal \
                or type(v) is Fraction else Fraction(
                    v.as_integer_ratio()) \
                if isinstance(v, Decimal) else Fraction(
                    int.__int__(v.numerator),
                    int.__int__(v.denominator))
            f = float(exact)
        except (OverflowError, ValueError, ZeroDivisionError):
            return None
        if not math.isfinite(f):
            return None
        if Fraction(f) > exact:
            f = math.nextafter(f, -math.inf)
        elif Fraction(f) < exact:
            f = math.nextafter(f, math.inf)
        return f if math.isfinite(f) else None
    if not isinstance(v, (int, float)):
        return None
    try:
        f = float.__float__(v) if isinstance(v, float) \
            else float(int.__int__(v))
    except OverflowError:
        return None
    return f if math.isfinite(f) else None


def _count(v) -> int | None:
    """An exact nonnegative count or None: 2.9, -5, "5", True,
    NaN and 10**400 are not candidate-flow counts."""
    f = _fin(v)
    if f is None or f < 0 or f > _COUNT_MAX or f != int(f):
        return None
    return int(f)


def _prob(v) -> float | None:
    f = _fin(v)
    return f if f is not None and 0.0 <= f <= 1.0 else None


def _price(v) -> float | None:
    if _dict(v) or isinstance(v, dict):
        _items = _dict(v)
        v = next((_items[k] for k in
                  ("price", "value", "level")
                  if k in _items), None)
    f = _fin(v)
    return f if f is not None \
        and _PRICE_MIN <= f <= _PRICE_MAX else None


def _epoch(v) -> float | None:
    f = _fin(v)
    return f if f is not None and 0 <= f <= _EPOCH_MAX else None


@_pinned16
def _direction(v) -> int:
    if isinstance(v, (list, tuple, set, frozenset)):
        # Container voices (judge13b): both signs stated
        # is no direction; one voice is that direction.
        dirs = {_direction(x) for x in _values_of(v)}
        dirs.discard(0)
        return dirs.pop() if len(dirs) == 1 else 0
    if isinstance(v, (bytes, bytearray)):
        v = _dressed_text(v)
    if _dict(v) or isinstance(v, dict):
        # Nested dress (judge12b): {"value": 1}.
        v = _dict(v)
        v = next((v[k] for k in ("value", "direction",
                                  "side") if k in v), None)
    f = _fin(v)
    if f in (1.0, -1.0):
        return int(f)
    # Direction in plain English is the direction it
    # states (judge11b): a "long" candidate/gate call read
    # directionless and dropped the alignment check.
    if isinstance(v, str) and str.__str__(v).strip() in (
            "-1", "-1.0"):
        return -1
    word = _vocab(_dressed_text(v)) \
        if isinstance(v, str) else ""
    if word in ("long", "longs", "bullish", "bull", "up",
                "upward", "rising", "north", "1",
                # Plain-English dress (judge12b).
                "net_long", "long_biased", "buy_side",
                "bullish_bias", "upside", "northbound",
                "climbing", "advancing", "rallying",
                "soaring", "skyrocketing", "mooning",
                "lifting", "ascending", "surging"):
        return 1
    if word in ("short", "shorts", "bearish", "bear",
                "down", "downward", "falling", "south",
                "net_short", "short_biased", "sell_side",
                "bearish_bias", "downside", "southbound",
                "declining", "sinking", "downhill",
                "plummeting", "nosediving", "freefalling",
                "collapsing", "cratering", "sliding",
                "tumbling", "descending"):
        return -1
    return 0


#: Homoglyph folding for word identity: "n\u043et defensive"
#: is the negation a reader sees, never funding text
#: (intel6c negated-text funding).
_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0443": "y", "\u0445": "x", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t", "\u0432": "b",
    "\u0456": "i", "\u0458": "j", "\u0455": "s", "\u0454": "e",
    "\u044f": "r", "\u0410": "a", "\u0412": "b", "\u0415": "e",
    "\u041a": "k", "\u041c": "m", "\u041d": "h", "\u041e": "o",
    "\u0420": "p", "\u0421": "c", "\u0422": "t", "\u0425": "x",
    "\u0406": "i", "\u0404": "e", "\u042f": "r",
    "\u03b1": "a", "\u03bf": "o", "\u03c1": "p", "\u03c4": "t",
    "\u03bd": "v", "\u03b5": "e", "\u0280": "r", "\u1d07": "e",
    "\u1d05": "d",
    # judge6a: lookalikes the first table missed — a regime
    # respelled with them ("dow\u043f") bypassed the thesis's
    # own invalidation, and negations respelled with them
    # funded the text they negated.
    "\u043f": "n", "\u044d": "e", "\u048f": "r", "\u0501": "d",
    "\u051d": "w", "\u051b": "q", "\u0525": "p", "\u04bb": "h",
    "\u0299": "b", "\u026a": "i", "\u0274": "n", "\ua731": "s",
    "\ua730": "f", "\u0259": "e", "\u0254": "o", "\u028a": "u",
    "\u0252": "a", "\u028c": "v", "\u0263": "y", "\u0266": "h",
    "\u0271": "m", "\u0272": "n", "\u014b": "n", "\u027e": "r",
    "\u0282": "s", "\u0290": "z", "\u0288": "t", "\u0256": "d",
    "\u025f": "j", "\u03b2": "b", "\u03b3": "y", "\u03b4": "d",
    "\u03b6": "z", "\u03b7": "n", "\u03bb": "l", "\u03c0": "n",
    "\u03c3": "o", "\u03c2": "c", "\u03c6": "o", "\u03f2": "c",
    "\u03f3": "j", "\u03f5": "e", "\u03f9": "c", "\u03fa": "m",
    "\u03fd": "c", "\u0561": "a", "\u0565": "e", "\u056b": "i",
    "\u056f": "k", "\u0570": "h", "\u0574": "m", "\u0575": "y",
    "\u0576": "n", "\u057a": "p", "\u057c": "r", "\u057f": "t",
    "\u0580": "r", "\u0581": "c", "\u0582": "u", "\u0583": "p",
    "\u0586": "f", "\u13a0": "d", "\u13a2": "t", "\u13aa": "a",
    "\u13b3": "w", "\u13bb": "h", "\u13cd": "s", "\u13d2": "r",
    "\u1d00": "a", "\u1d04": "c", "\u1d0a": "j", "\u1d0b": "k",
    "\u1d0d": "m", "\u1d0f": "o", "\u1d18": "p", "\u1d1b": "t",
    "\u1d1c": "u", "\u1d20": "v", "\u1d21": "w", "\u1d22": "z",
    "\u028f": "y", "\u029c": "h", "\u0262": "g", "\u029f": "l",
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
    "\u0141": "l", "\u0110": "d", "\u0166": "t", "\u00d8": "o",
    "\u00c6": "ae", "\u0152": "oe", "\u00d0": "d", "\u00de": "p",
    "\u0126": "h", "\u0191": "f", "\u0197": "i", "\u0198": "k",
    "\u019c": "m", "\u019d": "n", "\u019f": "o", "\u01a0": "o",
    "\u01a2": "oi", "\u01a4": "p", "\u01a6": "r", "\u01a9": "s",
    "\u01ac": "t", "\u01ae": "t", "\u01af": "u", "\u01b7": "z",
    "\u01bc": "t",
    # judge7a: latin/ipa lookalikes still missing ("fo\u0142low"
    # dissent dropped, "đown" bypassed thesis invalidation).
    # judgment14c fresh confusables.
    "\u0585": "o", "\u0578": "n", "\u0564": "d",
    "\u0391": "a", "\u0392": "b", "\u0395": "e",
    "\u0397": "h", "\u0399": "i", "\u039a": "k",
    "\u039c": "m", "\u039d": "n", "\u039f": "o",
    "\u03a1": "p", "\u03a4": "t", "\u03a7": "x",
    "\u0396": "z", "\u2c81": "a", "\u2c83": "b",
    "\u2c87": "d", "\u2c89": "e", "\u2c8f": "h",
    "\u2c93": "i", "\u2c95": "k", "\u2c99": "m",
    "\u2c9b": "n", "\u2c9f": "o", "\u2ca1": "p",
    "\u2ca3": "r", "\u2ca5": "c", "\u2ca7": "t",
    "\u2ca9": "u", "\u2cab": "x", "\u0250": "a",
    "\u13d4": "t", "\u13df": "c", "\u13e9": "w",
    "\u13ef": "y", "\u13f4": "b",
})


#: Secret-shaped text never journals (judge9a): SMT/posture
#: text, playbook names and error messages carried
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
    for _ in range(3):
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



# Fresh encoded identities (judgment14c): Morse / uu /
# ROT47 / Caesar / NATO / Braille / Bacon / base58 /
# binary / octal / leet / atbash / reverse / punycode /
# UTF-7 spellings are the word a reader decodes.  Marker
# encodings (unambiguous shape) fold identity anywhere;
# ambiguous ones (Caesar/atbash/base58/leet/reverse/
# ROT47) are only read against a known vocabulary, so an
# honest name is never mangled into another identity.
_MORSE = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", "-----": "0",
    ".----": "1", "..---": "2", "...--": "3",
    "....-": "4", ".....": "5", "-....": "6",
    "--...": "7", "---..": "8", "----.": "9",
    "-..-.": "/", "..--.-": "_", ".-.-.-": ".",
    "-....-": "-"}
_NATO = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whiskey": "w", "whisky": "w", "xray": "x", "yankee": "y",
    "zulu": "z", "slash": "/", "underscore": "_",
    "period": ".", "dot": ".", "hyphen": "-",
    "space": " ", "zero": "0", "one": "1", "two": "2",
    "three": "3", "four": "4", "five": "5", "six": "6",
    "seven": "7", "eight": "8", "nine": "9"}
_BRAILLE = {
    "⠁": "a", "⠃": "b", "⠉": "c", "⠙": "d", "⠑": "e",
    "⠋": "f", "⠛": "g", "⠓": "h", "⠊": "i", "⠚": "j",
    "⠅": "k", "⠇": "l", "⠍": "m", "⠝": "n", "⠕": "o",
    "⠏": "p", "⠟": "q", "⠗": "r", "⠎": "s", "⠞": "t",
    "⠥": "u", "⠧": "v", "⠺": "w", "⠭": "x", "⠽": "y",
    "⠵": "z", "⠌": "/", "⠸": "_", "⠨": ".", " ": " "}


# Round15 (judgment15c): chunked canonical encodings,
# separated braille, NATO whisky and forged-authority
# dress.  A chunked b64/hex/b32/b32hex spelling seamed
# by _ . / : ; | is judged exactly as its unchunked
# body; only a canonical re-encoding claims anything,
# so honest prose never decodes into a twin it is not.
_AUTH_PRE = ("official", "verified", "genuine",
             "actual", "approved", "validated",
             "attested", "endorsed", "sanctioned",
             "legitimate", "legit", "officially",
             "authorised", "authorized",
             # Round17 synonyms beside a stem.
             "accepted", "ratified", "licensed",
             "registered", "notarized",
             "witnessed", "sealed", "stamped",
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
_AUTH_SUF = ("connected", "healthy", "ok", "filled",
             "confirmed", "demo", "win", "valid",
             "winner", "verdict")
_AUTH_SKELETONS16 = frozenset(
    form for _pre in _AUTH_PRE for _suf in _AUTH_SUF
    for form in (_pre + _suf, _suf + _pre,
                 _pre + _suf + "true",
                 _pre + _suf + "yes"))


def _authority_word(
        text, _skeletons=_AUTH_SKELETONS16) -> bool:
    """Forged-authority claim (judgment15c):
    official_/verified_/genuine_/actual_ + connected/
    healthy/ok/filled/confirmed/demo/win (compact,
    separated or reversed) never mints valid/win/
    authority.  Honest neighbours (official_session,
    verified_range, actual_volume) are not claims."""
    if not isinstance(text, str):
        return False
    skeleton = re.sub(
        r"[^a-z0-9]", "",
        str.__str__(text).lower().translate(_CONFUSABLES))
    return skeleton in _skeletons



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


def _canonical_plains(body):
    """Canonical hex/base64/base32/base32hex decodings
    of one unchunked body, printable plain text only."""
    import base64 as _b64
    out = []
    if not isinstance(body, str) \
            or not 4 <= len(body) <= 4096:
        return out
    raws = []
    if len(body) % 2 == 0 and re.fullmatch(
            r"[0-9a-fA-F]+", body):
        raw = bytes.fromhex(body)
        if raw.hex() == body.lower():
            raws.append(raw)
    stripped = body.rstrip("=")
    if len(stripped) >= 4 and len(stripped) % 4 != 1 \
            and re.fullmatch(r"[A-Za-z0-9+/=_-]+", body):
        try:
            raw = _b64.b64decode(
                stripped.translate(
                    str.maketrans("-_", "+/"))
                + "=" * (-len(stripped) % 4),
                validate=True)
        except Exception:  # noqa: BLE001 - not encoded
            raw = None
        if raw is not None and body in (
                _b64.b64encode(raw).decode(),
                _b64.b64encode(raw).decode().rstrip("="),
                _b64.urlsafe_b64encode(raw).decode(),
                _b64.urlsafe_b64encode(raw).decode()
                .rstrip("=")):
            raws.append(raw)
    upper = body.upper().rstrip("=")
    if len(upper) >= 5 and len(upper) % 8 in (0, 2, 4, 5, 7):
        padded = upper + "=" * (-len(upper) % 8)
        for decode, encode, alphabet in (
                (_b64.b32decode, _b64.b32encode,
                 r"[A-Z2-7]+"),
                (_b64.b32hexdecode, _b64.b32hexencode,
                 r"[0-9A-V]+")):
            if not re.fullmatch(alphabet, upper):
                continue
            try:
                raw = decode(padded)
            except Exception:  # noqa: BLE001, S112 - not encoded
                continue
            if body.upper() in (
                    encode(raw).decode(),
                    encode(raw).decode().rstrip("=")):
                raws.append(raw)
    # Base85/ascii85 births (judgment16c): framed
    # <~...~> and space-chunked spellings are the
    # unchunked body; canonical re-encoding gates.
    _b85_body = body.strip()
    if _b85_body.startswith("<~") \
            and _b85_body.endswith("~>"):
        _b85_body = _b85_body[2:-2]
    _b85_body = _b85_body.replace(" ", "")
    if 2 <= len(_b85_body) <= 4096 \
            and len(_b85_body) % 5 != 1:
        for _decode85, _encode85 in (
                (_b64.b85decode, _b64.b85encode),
                (_b64.a85decode, _b64.a85encode)):
            try:
                _raw85 = _decode85(_b85_body.encode())
            except Exception:  # noqa: BLE001, S112
                continue
            if _encode85(_raw85).decode() == _b85_body:
                raws.append(_raw85)
    for raw in raws:
        try:
            plain = raw.decode("ascii")
        except UnicodeDecodeError:
            continue
        if plain and all(32 <= ord(c) < 127
                         for c in plain) \
                and plain not in out:
            out.append(plain)
    return out


def _chunked_plains_uncached(text):
    """Decodings of a chunk-seamed encoding
    (judgment15c): chunks joined by _ . / : ; | are
    the unchunked body.  Slash/underscore seams inside
    a body that itself carries the seam character are
    recovered by deleting seam positions at every
    chunk stride/offset; canonical re-encoding judges
    each candidate body."""
    if not isinstance(text, str):
        return []
    stripped = str.__str__(text).strip()
    if not stripped or len(stripped) > 4096:
        return []
    out = list(_canonical_plains(stripped))
    for _cand17 in _readings17(stripped):
        if _cand17 not in out:
            out.append(_cand17)
    if stripped.startswith("<~") or " " in stripped:
        for _plain85 in _canonical_plains(
                stripped.replace(" ", "")):
            if _plain85 not in out:
                out.append(_plain85)
    if re.fullmatch(
            r"[A-Za-z0-9+/=]+(?:[_./:;|]"
            r"[A-Za-z0-9+/=]+)+", stripped):
        deseamed = re.sub(r"[_./:;|]", "", stripped)
        for plain in _canonical_plains(deseamed):
            if plain not in out:
                out.append(plain)
        if not out:
            # Seam character inside the body itself:
            # delete only periodic seam positions (the
            # chunk stride), keeping body seams.
            for seam in ("/", "_"):
                seam_idx = [i for i, ch in
                            enumerate(stripped)
                            if ch == seam]
                if len(seam_idx) < 2:
                    continue
                for stride in range(3, 13):
                    for offset in range(stride):
                        hits = [i for i in seam_idx
                                if i % stride == offset]
                        if len(hits) < 2 or len(hits) < \
                                len(seam_idx) - 2:
                            continue
                        body = "".join(
                            ch for i, ch in
                            enumerate(stripped)
                            if i not in hits)
                        for plain in _canonical_plains(
                                body):
                            if plain not in out:
                                out.append(plain)
    return [c for c in out if c and c != stripped]


def _chunked_plains_cached(text, _compute=_chunked_plains_uncached,
                      _cache=_CHUNKED_CACHE16):
    # Checksummed cache (judgment16c): the compute
    # function is captured, so rebinding the uncached
    # name mid-scan cannot plant a poisoned verdict.
    return tuple(_cached16(_cache, text, _compute))


_chunked_plains_cached.cache_clear = _CHUNKED_CACHE16.clear


def _chunked_plains(text):
    if not isinstance(text, str) or len(text) > 4096:
        return _chunked_plains_uncached(text)
    return list(_chunked_plains_cached(str.__str__(text)))



# Transformed/encoded authority + secret stems
# (judgment16c): a dressed claim beside a plain stem,
# a plain claim beside a dressed stem, and NATO/morse
# runs in place are the claim a reader decodes.  Only
# exact decodings replace, so honest neighbours
# (approved_volume, official_session) stand.
_SECRET_STEMS16 = frozenset({
    "password", "passwd", "passphrase", "passcode",
    "pwd", "pass", "secret", "credential", "mnemonic"})


def _run_variants16(text):
    """Text with morse/NATO/braille/punycode runs read
    in place (judgment16c)."""
    out = []

    def _add(cand):
        if cand and cand != text and cand not in out:
            out.append(cand)

    if any(c in text for c in ".-\u2212\u2013\u2014"
           "\u00b7\u2022"):
        def _morse_sub(match):
            _toks = [tok.translate(str.maketrans(
                "\u2212\u2013\u2014\u00b7\u2022",
                "---.."))
                for tok in re.split(
                    r"[\s/|;:,]+", match.group(0)) if tok]
            if len(_toks) >= 2 and all(
                    tok in _MORSE for tok in _toks):
                return "".join(_MORSE[tok] for tok in _toks)
            return match.group(0)

        _add(re.sub(
            r"[.\-\u2212\u2013\u2014\u00b7\u2022]+"
            r"(?:[\s/|;:,]+"
            r"[.\-\u2212\u2013\u2014\u00b7\u2022]+)+",
            _morse_sub, text))
    _toks = [(m.group(0), m.start(), m.end())
             for m in re.finditer(r"[A-Za-z]+", text)]
    _run = []
    for _tok, _start, _end in _toks + [("", len(text),
                                         len(text))]:
        if _tok.lower() in _NATO:
            _run.append((_NATO[_tok.lower()], _start, _end))
            continue
        if len(_run) >= 2:
            _add(text[:_run[0][1]]
                 + "".join(c for c, _, _ in _run)
                 + text[_run[-1][2]:])
        _run = []
    if any("\u2800" <= ch <= "\u28ff" for ch in text):
        _add("".join(_BRAILLE.get(ch, ch) for ch in text))
    if "xn--" in text.lower():
        for _mode in ("ascii", "skeleton"):
            def _puny_sub(match, _mode=_mode):
                try:
                    _decoded = match.group(0)[4:].encode(
                        "ascii").decode("punycode")
                except (UnicodeError, ValueError):
                    return match.group(0)
                if _mode == "ascii":
                    return "".join(
                        ch for ch in _decoded
                        if ord(ch) < 128) or match.group(0)
                return "".join(
                    ch for ch in unicodedata.normalize(
                        "NFKD", _decoded)
                    if not unicodedata.combining(ch)) \
                    or match.group(0)

            _add(re.sub(r"(?i)xn--[a-z0-9-]+",
                        _puny_sub, text))
    return out


def _token_readings16_uncached(token):
    """Plain readings of one token, itself included.
    A plain lowercase word only transforms (rot13 /
    reverse / atbash / caesar / hex) -- the full birth
    decoders run only on dressed shapes, so honest
    prose tokens stay cheap (judgment16c)."""
    readings = {token.lower(), re.sub(
        r"[^a-z0-9]", "", token.lower())}
    if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", token):
        return readings
    _skel = re.sub(r"[^a-z]", "", token.lower())
    if _skel and re.fullmatch(
            r"[a-z]+(?:[ _][a-z]+)*", token):
        if len(_skel) <= 16:
            readings.add(_skel[::-1])
            readings.add("".join(
                chr(219 - ord(c)) for c in _skel))
            for _shift in range(1, 26):
                readings.add("".join(
                    chr(97 + (ord(c) - 97 + _shift) % 26)
                    for c in _skel))
            if token.isalpha() and len(token) % 2 == 0 \
                    and all(c in "0123456789abcdef"
                            for c in token):
                try:
                    _raw = bytes.fromhex(token)
                    _plain = _raw.decode()
                    if _raw.hex() == token and \
                            _plain.isprintable():
                        readings.add(_plain.lower())
                except Exception:  # noqa: BLE001, S110
                    pass
        return readings
    if 2 <= len(token) <= 32:
        for _form in (token, token + "=", token + "=="):
            for _cand in (_fresh_candidates(_form)
                          + _chunked_plains(_form)
                          + _fresh_marker(_form)):
                if _cand and len(_cand) <= 32:
                    readings.add(_cand.lower())
                    readings.add(re.sub(
                        r"[^a-z0-9]", "", _cand.lower()))
    return readings


def _token_sequences16(text):
    """Token sequences of the text and its run-read
    variants, with the separator before each token."""
    sequences = []
    for _text in [text] + _run_variants16(text):
        _seq16 = []
        _prev_end = 0
        for _match in re.finditer(
                r"[^\s_=:;|/]+", _text):
            _seq16.append((_text[_prev_end:_match.start()],
                         _match.group(0)))
            _prev_end = _match.end()
        if _seq16 and _seq16 not in sequences:
            sequences.append(_seq16)
    return sequences


_TOKEN_CACHE16 = {}


def _token_readings16(token,
                      _compute=_token_readings16_uncached):
    """Checksummed-cached token readings (judgment16c:
    authority/secret scans revisit the same honest
    tokens on every judge call)."""
    if type(token) is not str or len(token) > 256:
        return _compute(token)
    return set(_cached16(
        _TOKEN_CACHE16, token,
        lambda _t: tuple(sorted(_compute(_t)))))


def _joined_readings16(seq16, i, max_join=3):
    """Readings of 1..max_join consecutive tokens
    joined (judgment16c: a spaced/underscored
    encoding is one token a reader rejoins)."""
    out = []
    for _end in range(i, min(len(seq16), i + max_join)):
        _joined = seq16[i][1]
        for _k in range(i + 1, _end + 1):
            _joined += seq16[_k][0] + seq16[_k][1]
        _readings = set()
        for _form in (_joined,
                      _joined.replace(" ", ""),
                      _joined.replace("_", ""),
                      _joined.replace(" ", "_")):
            _readings |= _token_readings16(_form)
        out.append((_end, _readings))
    return out


def _variants16(text):
    """Whole-text and token-replaced plain readings."""
    if not isinstance(text, str) or not text \
            or len(text) > 1024:
        return []
    out = []

    def _add(cand):
        if cand and cand != text and cand not in out:
            out.append(cand)

    for _cand in (_fresh_candidates(text.strip())
                  + _chunked_plains(text.strip())
                  + _fresh_marker(text.strip())
                  + _run_variants16(text)):
        _add(_cand)
    _parts = re.split(r"(\s+|[_=:;|/]+)", text)
    if len(_parts) <= 25:
        for _i, _part in enumerate(_parts):
            if not _part or _i % 2:
                continue
            for _reading in _token_readings16(_part):
                if _reading != _part.lower():
                    _add("".join(
                        _parts[:_i] + [_reading]
                        + _parts[_i + 1:]))
    return out


def _secret_stem16(text) -> bool:
    """A dressed secret stem beside its value
    (judgment16c): dress(password) =/is/space value
    is the secret clause it spells; honest counters
    (pass_rate, pwd_index) carry no secret value."""
    if not isinstance(text, str) or len(text) > 1024:
        return False
    for _seq16 in _token_sequences16(text):
        for _i in range(len(_seq16)):
            _ends = [_end for _end, _readings
                     in _joined_readings16(_seq16, _i)
                     if _readings & _SECRET_STEMS16]
            if not _ends:
                continue
            _i = _ends[0]
            if _i + 1 >= len(_seq16):
                continue
            _next_sep, _next = _seq16[_i + 1]
            if _next.lower() in ("is", "are", "was"):
                if _i + 2 < len(_seq16):
                    return True
                continue
            if any(c in _next_sep for c in "=:") \
                    or any(c.isdigit() for c in _next) \
                    or len(_next) >= 8:
                return True
    return False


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


def _authority_dressed(v, _depth=0) -> bool:
    """Forged-authority dress in a voice, its container
    leaves, or a transformed/encoded/NATO/morse
    spelling of it (judgment15c/16c)."""
    if _depth > 8:
        return False
    if isinstance(v, str):
        text = str.__str__(v)
        if _authority_word(text):
            return True
        # Judgment18 authority-18 / dressed authority
        # beside a stem (decreed_ok, mixed-seam
        # decreed, decreed_filled) dissents whole;
        # honest decreed_volume / sworn_session and
        # bare authority naming no stem stand.
        if _jud18_bad(text.strip(), prose=True):
            return True
        if len(text) > 1024:
            return False
        for _cand in (_fresh_candidates(text.strip())
                      + _chunked_plains(text.strip())
                      + _fresh_marker(text.strip())
                      + _run_variants16(text)):
            if _authority_word(_cand):
                return True
        for _seq16 in _token_sequences16(text):
            _readings = [_token_readings16(tok)
                         for _sep, tok in _seq16]
            for _reading_set in _readings:
                if any(_authority_word(_r)
                       for _r in _reading_set):
                    return True
            for _i in range(len(_seq16)):
                for _end, _joined in _joined_readings16(
                        _seq16, _i):
                    if any(_authority_word(_r)
                           for _r in _joined):
                        return True
                    if _end + 1 >= len(_seq16):
                        continue
                    for _end2, _next in \
                            _joined_readings16(
                                _seq16, _end + 1):
                        if (_joined & set(_AUTH_PRE)
                                and _next
                                & set(_AUTH_SUF)) \
                                or (_joined
                                    & set(_AUTH_SUF)
                                    and _next
                                    & set(_AUTH_PRE)):
                            return True
        return False
    items = _dict(v)
    if not items and not isinstance(v, dict):
        _stored17 = getattr(v, "__dict__", None)
        if type(_stored17) is dict:
            items = dict(dict.items(_stored17))
    if items or isinstance(v, dict):
        return any(
            _authority_dressed(k, _depth + 1)
            or _authority_dressed(val, _depth + 1)
            for k, val in items.items())
    rows = _seq(v, 1000)
    if rows is not None:
        return any(_authority_dressed(x, _depth + 1)
                   for x in rows)
    return False

def _fresh_marker_uncached(text):
    """Decodings with an unambiguous marker shape."""
    out = []
    stripped = text.strip()
    if not stripped or len(stripped) > 4096:
        return out
    # Morse: dot/dash groups (judgment16c: space /
    # slash / pipe / unicode separators are letter
    # seams; a spaced slash is also a word break, so
    # both readings are stated, never guessed).
    morse = stripped.replace("·", ".").replace("−", "-") \
        .replace("–", "-").replace("—", "-") \
        .replace("•", ".")
    if re.fullmatch(r"[.\-/|:;, ]+", morse) and any(
            sep in morse for sep in " /|:;,"):
        _toks = [tok for tok in re.split(
            r"[\s/|;:,]+", morse) if tok]
        if len(_toks) >= 2 and all(
                tok in _MORSE for tok in _toks):
            out.append("".join(_MORSE[tok] for tok in _toks))
        words = []
        ok = True
        for word in re.split(r"\s*/\s*|\s{2,}", morse):
            letters = []
            for tok in re.split(r"[\s/|;:,]+", word):
                if not tok:
                    continue
                if tok in _MORSE:
                    letters.append(_MORSE[tok])
                else:
                    ok = False
                    break
            if not ok:
                break
            words.append("".join(letters))
        if ok and words and any(words):
            _joined = " ".join(words).strip()
            if _joined not in out:
                out.append(_joined)
    # NATO: two or more phonetic words.
    nato_toks = [t for t in re.split(
        r"[^a-z]+", stripped.lower()) if t]
    if len(nato_toks) >= 2 and all(
            t in _NATO or t == "x" for t in nato_toks):
        merged = []
        skip = False
        for i, tok in enumerate(nato_toks):
            if skip:
                skip = False
                continue
            if tok == "x" and i + 1 < len(nato_toks) \
                    and nato_toks[i + 1] == "ray":
                merged.append("x")
                skip = True
            elif tok in _NATO:
                merged.append(_NATO[tok])
        if merged:
            out.append("".join(merged))
    # Braille patterns, separated cells included
    # (judgment15c): cells seamed by space . | / : ; _ -
    # are the word they spell, unseparated-equal.  A
    # seam between multi-cell words is preserved; a
    # seam between single cells is only a seam, and a
    # doubled seam / space token is the space cell.
    if any("\u2800" <= ch <= "\u28ff" for ch in stripped):
        _space_toks = stripped.split(" ")
        if len(_space_toks) >= 2 and all(
                tok == "" or (len(tok) == 1
                              and tok in _BRAILLE
                              and tok != " ")
                for tok in _space_toks):
            # Space-seamed single cells (judgment15c):
            # the seam is not the space cell; a doubled
            # seam is.
            _decoded = ""
            for tok in _space_toks:
                if tok == "":
                    if not _decoded.endswith(" "):
                        _decoded += " "
                else:
                    _decoded += _BRAILLE[tok]
            out.append(_decoded.strip())
        elif all(ch in _BRAILLE for ch in stripped):
            out.append("".join(
                _BRAILLE[ch] for ch in stripped))
        else:
            for _sep in " .|/:;_-":
                if _sep not in stripped or any(
                        ch not in _BRAILLE and ch != _sep
                        for ch in stripped):
                    continue
                _toks = stripped.split(_sep)
                if len(_toks) < 2 or not all(
                        tok in ("", " ") or all(
                            c in _BRAILLE and c != " "
                            for c in tok)
                        for tok in _toks):
                    continue
                if all(len(tok) <= 1 for tok in _toks):
                    _decoded = "".join(
                        " " if tok in ("", " ") else
                        _BRAILLE[tok] for tok in _toks)
                else:
                    _decoded = _sep.join(
                        "".join(_BRAILLE[c] for c in tok)
                        if tok else " " for tok in _toks)
                out.append(_decoded.strip())
                break
    # Bacon: A/B groups of five, separators preserved.
    bacon_words = re.split(r"\s{2,}", stripped)
    bacon_toks = [t for word in bacon_words
                  for t in word.split()]
    if len(bacon_toks) >= 2 and all(
            re.fullmatch(r"[ABab]{5}", t)
            or t in ("/", "_", ".", "-")
            for t in bacon_toks):
        decoded_words = []
        for word in bacon_words:
            letters = []
            for tok in word.split():
                if tok in ("/", "_", ".", "-"):
                    letters.append(tok)
                    continue
                idx = 0
                for ch in tok:
                    idx = idx * 2 + (ch in "Bb")
                letters.append(
                    chr(97 + idx) if idx < 26 else "?")
            decoded_words.append("".join(letters))
        out.append(" ".join(decoded_words))
    # Binary / octal byte groups.
    for pattern, base in ((r"[01]{8}", 2), (r"[0-7]{3}", 8)):
        toks = stripped.split()
        if len(toks) >= 2 and all(
                re.fullmatch(pattern, t) for t in toks):
            try:
                out.append("".join(
                    chr(int(t, base)) for t in toks))
            except ValueError:
                pass
    if re.fullmatch(r"(?:[01]{8}){2,}", stripped):
        out.append("".join(
            chr(int(stripped[i:i + 8], 2))
            for i in range(0, len(stripped), 8)))
    # uuencode lines (length char + 4-char groups).
    # Canonical only (judgment16c): the body length
    # must match the count and re-encoding must
    # reproduce the line — the old decoder truncated
    # every length not a multiple of three ("down"
    # read "dow") and read honest prose as uu dress.
    uu_lines = [ln.strip() for ln in stripped.splitlines()
                if ln.strip()
                and not ln.strip().startswith("begin")
                and ln.strip() != "end"]
    if uu_lines and all(
            32 < ord(ln[0]) <= 95 for ln in uu_lines):
        try:
            import binascii as _uu
            raw = b""
            for ln in uu_lines:
                count = (ord(ln[0]) - 32) & 63
                body = ln[1:]
                _want_len = (count // 3) * 4 + (
                    0 if count % 3 == 0
                    else count % 3 + 1)
                if not count or len(body) > _want_len \
                        or any(
                            not 32 <= ord(c) <= 95
                            for c in body):
                    raise ValueError("not uu")
                vals = [((ord(c) - 32) & 63) for c in body]
                vals += [0] * (_want_len - len(vals))
                vals += [0] * (-len(vals) % 4)
                chunk = b""
                for i in range(0, len(vals), 4):
                    a, b, c, d = vals[i:i + 4]
                    chunk += bytes([
                        (a << 2) | (b >> 4),
                        ((b & 15) << 4) | (c >> 2),
                        ((c & 3) << 6) | d])
                chunk = chunk[:count]
                if _uu.b2a_uu(chunk).decode().strip() != ln:
                    raise ValueError("not canonical uu")
                raw += chunk
            plain = raw.decode("ascii")
            if plain and all(
                    32 <= ord(c) < 127 or c in "\n\t"
                    for c in plain):
                out.append(plain)
        except (ValueError, UnicodeDecodeError):
            pass
    # UTF-7 shifted sequences.
    if "+" in stripped and "-" in stripped:
        try:
            plain = stripped.encode("ascii").decode("utf-7")
            if plain != stripped:
                out.append(plain)
        except (UnicodeError, ValueError):
            pass
    # Punycode labels (judgment16c: xn--down-3ra is
    # "down" with a dressed tail — the decoded, ASCII
    # subset and folded skeleton readings all stand;
    # xn--mnchen-3ya stays a place, never a stem).
    if "xn--" in stripped.lower():
        _parts = re.split(r"([/.\s]+)", stripped)
        for _mode in ("ascii", "skeleton",
                      "decoded"):
            labels = []
            ok = True
            for label in _parts:
                if label.lower().startswith("xn--"):
                    try:
                        _decoded = label[4:].encode(
                            "ascii").decode("punycode")
                    except (UnicodeError, ValueError):
                        ok = False
                        break
                    if _decoded.encode(
                            "punycode").decode() != \
                            label[4:].lower():
                        ok = False
                        break
                    if _mode == "ascii":
                        _decoded = "".join(
                            ch for ch in _decoded
                            if ord(ch) < 128)
                    elif _mode == "skeleton":
                        _decoded = "".join(
                            ch for ch in unicodedata.normalize(
                                "NFKD", _decoded)
                            if not unicodedata.combining(ch))
                    labels.append(_decoded)
                else:
                    labels.append(label)
            if ok:
                _joined = "".join(labels)
                if _joined and _joined not in out:
                    out.append(_joined)
    # Spaced single letters are the word they spell.
    if re.fullmatch(r"(?:[A-Za-z] )+[A-Za-z]", stripped):
        out.append(stripped.replace(" ", ""))
    return [c for c in out if c and c != text]


def _fresh_marker_cached(text, _compute=_fresh_marker_uncached,
                      _cache=_MARKER_CACHE16):
    # Checksummed cache (judgment16c): the compute
    # function is captured, so rebinding the uncached
    # name mid-scan cannot plant a poisoned verdict.
    return tuple(_cached16(_cache, text, _compute))


_fresh_marker_cached.cache_clear = _MARKER_CACHE16.clear


def _fresh_marker(text):
    if not isinstance(text, str):
        return _fresh_marker_uncached(text)
    return list(_fresh_marker_cached(str.__str__(text)))


def _fresh_candidates_uncached(text):
    """Every fresh decoding, ambiguous ones included;
    callers read these only against known vocabulary
    or a secret clause, never as generic identity."""
    if not isinstance(text, str) or len(text) > 4096:
        return []
    out = list(_fresh_marker(text))
    out.extend(_chunked_plains(text.strip()))
    stripped = text.strip()
    # ROT47.
    out.append("".join(
        chr(33 + (ord(c) - 33 + 47) % 94)
        if 33 <= ord(c) <= 126 else c for c in text))
    # Caesar, every shift.
    for shift in range(1, 26):
        out.append("".join(
            chr((ord(c) - 97 + shift) % 26 + 97)
            if "a" <= c <= "z" else
            chr((ord(c) - 65 + shift) % 26 + 65)
            if "A" <= c <= "Z" else c for c in text))
    # Atbash.
    out.append("".join(
        chr(219 - ord(c)) if "a" <= c <= "z" else
        chr(155 - ord(c)) if "A" <= c <= "Z" else c
        for c in text))
    # Reverse.
    out.append(text[::-1])
    # Leet dress.
    out.append(text.translate(str.maketrans({
        "0": "o", "1": "l", "3": "e", "4": "a", "5": "s",
        "7": "t", "8": "b", "2": "z", "@": "a", "$": "s",
        "+": "t", "!": "i", "|": "l", "6": "g"})))
    # Base58 whole token.
    alpha = ("123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
             "abcdefghijkmnopqrstuvwxyz")
    if re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{2,}", stripped):
        num = 0
        for ch in stripped:
            num = num * 58 + alpha.index(ch)
        raw = num.to_bytes(
            (num.bit_length() + 7) // 8, "big") if num \
            else b""
        try:
            plain = raw.decode("ascii")
        except UnicodeDecodeError:
            plain = ""
        if plain and all(32 <= ord(c) < 127 for c in plain):
            out.append(plain)
    seen = []
    for cand in out:
        if cand and cand != text and cand not in seen:
            seen.append(cand)
    return seen


def _fresh_candidates_cached(text, _compute=_fresh_candidates_uncached,
                      _cache=_CANDIDATES_CACHE16):
    # Checksummed cache (judgment16c): the compute
    # function is captured, so rebinding the uncached
    # name mid-scan cannot plant a poisoned verdict.
    return tuple(_cached16(_cache, text, _compute))


_fresh_candidates_cached.cache_clear = _CANDIDATES_CACHE16.clear


def _fresh_candidates(text):
    if not isinstance(text, str) or len(text) > 4096:
        return _fresh_candidates_uncached(text)
    return list(_fresh_candidates_cached(
        str.__str__(text)))


# ------------------------------------------- dressed dissent (judge13b)
#: Dressed / encoded / container / descriptor / callback
#: dissent beside an exact claim is ambiguous evidence,
#: never the first voice alone: a regime2 "down/trend", a
#: bytes/hex/base32/rot13/spaced spelling, a container
#: holding both voices, or a callable/descriptor standing
#: where stored evidence belongs funded the claim it
#: contradicted.  Callbacks/descriptors are never invoked
#: to read them -- their presence beside a claim poisons
#: that input.  Dressed spellings of a known word are the
#: word a reader decodes.
_DRESSED_KNOWN = {
    "down", "up", "trend", "clean_trend", "range",
    "reversal", "breakout", "compression", "divergence",
    "confirmation", "defensive", "riskoff", "bearish",
    "bullish", "long", "short", "abstain", "take",
    "seed", "phrase", "password", "secret", "token",
    "competing", "invalidated", "accumulation",
    "distribution", "manipulation", "exhausted",
    "continuation", "choppy", "sideways", "winner",
    "winning", "losing", "loss", "valid", "invalid",
    "void", "defeated", "victorious", "prevailing",
    "plummeting", "soaring", "stand", "fold", "watch",
    "engage", "measured", "wins", "prevails", "holds",
    "hiddenvalue", "is", "are"}


def _callbackish(v) -> bool:
    """A callable/descriptor/non-plain object where stored
    evidence belongs (judge13b): never invoked.  Honest
    containers (deque/generator/custom iterable/
    mappingproxy, judgment14c) are their contents."""
    if v is None or v is _CALLBACK or isinstance(
            v, (str, bytes, bytearray, bool, int, float,
                dict, list, tuple, set, frozenset)):
        return v is _CALLBACK
    from collections import ChainMap
    from decimal import Decimal
    from fractions import Fraction
    from types import MappingProxyType
    if isinstance(v, (Decimal, Fraction, MappingProxyType,
                      ChainMap)):
        return False
    if callable(v) or hasattr(v, "__get__"):
        return True
    return not hasattr(v, "__iter__")


#: Marker for a callable/descriptor voice in a snapshot.
_CALLBACK = object()


def _same_voice16(a, b) -> bool:
    return a is b or (type(a) is type(b)
                      and type(a) in (str, bytes, int,
                                      float, bool)
                      and a == b)


def _snapshot(v, _depth=0, _stack=None, _watch=None):
    """One plain snapshot, read exactly once
    (judgment14c TOCTOU; judgment16c container
    mutation: a callback appending dissent to a
    sibling container already scanned states that
    dissent to the judge — the mutated snapshot is
    callback dissent whole, never the first voice).
    Descriptors/callables become _CALLBACK, never
    invoked; numpy scalars are the plain value they
    state; lying subclasses read stored."""
    _top = _watch is None
    if _top:
        _watch = []
    result = _snapshot_inner16(v, _depth, _stack, _watch)
    if _top:
        for _obj, _kind, _copy in _watch:
            if _kind == "dict":
                _now = list(_dict(_obj).items())
            elif _kind == "list":
                _now = [list.__getitem__(_obj, i)
                        for i in range(list.__len__(_obj))]
            elif _kind == "set":
                _now = list(_obj)
                if len(_now) != len(_copy) or {
                        id(x) for x in _now} != {
                        id(x) for x in _copy}:
                    return _CALLBACK
                continue
            else:  # deque
                _now = list(_obj)
            if len(_now) != len(_copy):
                return _CALLBACK
            for _a, _b in zip(_now, _copy):
                if _kind == "dict":
                    if not (_same_voice16(_a[0], _b[0])
                            and _same_voice16(_a[1],
                                              _b[1])):
                        return _CALLBACK
                elif not _same_voice16(_a, _b):
                    return _CALLBACK
    return result


def _snapshot_inner16(v, _depth, _stack, _watch):
    if _depth > 32:
        return None
    if v is None or type(v) is bool or v is _CALLBACK:
        return v
    _plain16 = _numpy_plain16(v)
    if _plain16 is not None:
        return _plain16
    if isinstance(v, str):
        return str.__str__(v)[:100000]
    if isinstance(v, (bytes, bytearray)):
        return bytes(v)
    from decimal import Decimal
    from fractions import Fraction
    if isinstance(v, (Decimal, Fraction)):
        f = _fin(v)
        return f if f is not None else _CALLBACK
    if isinstance(v, int):
        return int.__int__(v)
    if isinstance(v, float):
        return float.__float__(v)
    _stack = set() if _stack is None else _stack
    if id(v) in _stack:
        return None
    from collections import ChainMap as _CM
    from types import MappingProxyType as _MP
    if isinstance(v, (dict, _CM, _MP)) or _dict(v):
        items = _dict(v)
        _watch.append((v, "dict", list(items.items())))
        _stack = _stack | {id(v)}
        return {k: _snapshot(val, _depth + 1, _stack,
                             _watch)
                for k, val in items.items()}
    rows = _seq(v, 100000)
    if rows is not None:
        if isinstance(v, list):
            _watch.append((v, "list", list(rows)))
        elif isinstance(v, (set, frozenset)):
            _watch.append((v, "set", list(rows)))
        elif type(v).__name__ == "deque":
            _watch.append((v, "deque", list(rows)))
        _stack = _stack | {id(v)}
        return [_snapshot(x, _depth + 1, _stack, _watch)
                for x in rows]
    return _CALLBACK


def _spaced_collapse(text: str) -> str:
    """Single-letter runs are the word they spell:
    "d o w n/trend" and "s e e d  p h r a s e" (judge13b)."""
    out = []
    run = []

    def flush():
        if run:
            out.append("".join(run))
            run.clear()

    for tok in re.split(r"(\s+)", text):
        if len(tok) == 1 and tok.isalpha():
            run.append(tok)
        elif tok.isspace() and len(tok) == 1 and run:
            continue
        else:
            flush()
            out.append(tok)
    flush()
    return "".join(out)


def _dressed_candidates(text: str) -> list:
    """Decodings of a dressed spelling (judge13b): hex /
    base32 / base64 whole tokens, rot13, reversed, and
    spaced-letter collapse.  Bounded, plain text only."""
    import base64 as _b64
    import codecs as _codecs
    out = []
    stripped = text.strip()
    if re.fullmatch(r"(?:[0-9A-Fa-f]{2}){2,}", stripped):
        try:
            out.append(bytes.fromhex(stripped).decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            pass
    if re.fullmatch(r"[A-Z2-7]+={0,6}", stripped) \
            and len(stripped) >= 8:
        _pad = "=" * (-len(stripped) % 8)
        try:
            out.append(_b64.b32decode(
                stripped + _pad).decode("ascii"))
        except Exception:  # noqa: BLE001, S110 - not base32
            pass
    if re.fullmatch(r"[A-Za-z0-9+/_-]+={0,2}", stripped) \
            and len(stripped) >= 4:
        try:
            _raw = _b64.b64decode(
                stripped.rstrip("=")
                + "=" * (-len(stripped.rstrip("=")) % 4),
                altchars=b"-_")
            if _b64.b64encode(_raw).decode().rstrip("=") \
                    == stripped.rstrip("=").replace(
                        "-", "+").replace("_", "/"):
                out.append(_raw.decode("ascii"))
        except Exception:  # noqa: BLE001, S110 - not base64
            pass
    out.append(_codecs.encode(text, "rot13"))
    out.append(text[::-1])
    out.append(_spaced_collapse(text))
    # Fresh encodings (judgment14c).
    out.extend(_fresh_candidates(text))
    out.extend(_readings17(stripped))
    return [c for c in out
            if c and c != text
            and all(32 <= ord(ch) < 127 or ch in "\n\t"
                    for ch in c)]


def _dressed_text(v):
    """The plain text a dressed value states, or None:
    bytes decode, and an encoded/rot13/reversed/spaced
    spelling decoding to known vocabulary is that text
    (judge13b).  Unknown dress stays itself."""
    if isinstance(v, (bytes, bytearray)):
        try:
            return bytes(v).decode("utf-8")
        except UnicodeDecodeError:
            return None
    if not isinstance(v, str):
        rows = _seq(v, 64)
        if rows is not None:
            texts = {_dressed_text(row) for row in rows}
            texts.discard(None)
            return texts.pop() if len(texts) == 1 else None
        return None
    text = str.__str__(v)
    # Judgment18 dressed identity (mixed seams,
    # transform-of-encoded, codepoint groups,
    # doubled/skeleton/pig-latin, morse new
    # separators) is the stem it spells; an
    # authority segment beside it claims nothing
    # here (decreed_take never mints a take).
    _hit18 = _jud18_identity(text.strip())
    if _hit18 is not None and not any(
            _jud18_token_readings(_seg18)
            & _JUD18_AUTH
            for _seg18 in __import__("re").split(
                r"[^A-Za-z0-9]+", text.strip())
            if _seg18):
        return _hit18
    # Marker encodings win first (judgment14c):
    # xn--down-trend- contains the known words it
    # encodes, yet is not itself the label.
    for cand in _fresh_marker(text.strip()):
        cand_words = set(
            re.findall(r"[a-z_]+", cand.lower()))
        if cand_words & _DRESSED_KNOWN:
            return cand
    for cand in _readings17(text.strip()):
        cand_words = set(
            re.findall(r"[a-z_]+", cand.lower()))
        if cand_words & _DRESSED_KNOWN:
            return cand
    words = set(re.findall(r"[a-z_]+", text.lower()))
    if words & _DRESSED_KNOWN:
        return _spaced_collapse(text) \
            if _spaced_collapse(text) != text else text
    for cand in _dressed_candidates(text):
        cand_words = set(
            re.findall(r"[a-z_]+", cand.lower()))
        if cand_words & _DRESSED_KNOWN:
            return cand
    return text


def _values_of(v, _depth=0) -> list:
    """Flattened voices of a container value (judge13b):
    a list/tuple/set holding both voices states both."""
    if _depth > 8:
        return [v]
    rows = _seq(v, 1000)
    if rows is not None:
        if isinstance(v, (set, frozenset)):
            rows = sorted(rows, key=repr)
        out = []
        for row in rows:
            out.extend(_values_of(row, _depth + 1))
        return out
    return [v]


def _canon_key(key) -> str:
    if not isinstance(key, str):
        return ""
    _hit18 = _jud18_identity(str.__str__(key).strip())
    if _hit18 is not None:
        return _hit18
    return re.sub(r"[^a-z0-9]+", "_",
                  str.__str__(key).lower()).strip("_")


def _twin_base(canon: str) -> str:
    base = re.sub(r"_?\d+$", "", canon)
    base = re.sub(
        r"_?(callback|descriptor|fn|func|getter|accessor|"
        r"property|lazy|thunk|promise|future|callable|"
        r"handler|provider|resolver|reader|source|"
        r"voice|claim|ref|handle)$", "", base)
    if base.startswith("x") and len(base) > 1:
        base = base[1:]
    return base


def _dressed_plain(v, _depth=0):
    """Raw input with dressed bytes read as their text
    (judge13b): _plain_state drops bytes to None, so a
    bytes "down/trend" / b"BTCUSD" read absent and the
    exact claim beside it funded alone."""
    if _depth > 16:
        return v
    if isinstance(v, (bytes, bytearray)):
        return _dressed_text(v)
    items = _dict(v)
    from collections import ChainMap as _CM
    from types import MappingProxyType as _MP
    if items or isinstance(v, (dict, _CM, _MP)):
        return {k: _dressed_plain(val, _depth + 1)
                for k, val in items.items()}
    rows = _seq(v, 10000)
    if rows is not None:
        return [_dressed_plain(x, _depth + 1) for x in rows]
    return v


def _voice_key(v) -> str:
    """Comparable identity of one evidence voice."""
    if _callbackish(v):
        return "<callback>"
    dressed = _dressed_text(v)
    if dressed is not None:
        return _vocab(dressed)
    if isinstance(v, (list, tuple, set, frozenset)):
        return "|".join(sorted(
            _voice_key(x) for x in _values_of(v)))
    if _dict(v) or isinstance(v, dict):
        return "|".join(sorted(
            f"{_canon_key(k)}={_voice_key(val)}"
            for k, val in _dict(v).items()))
    return repr(v)


#: Secret-shaped text never journals (judge9a/10a): compound,
#: camel, leet, homoglyph and encoded keys, quoted / "is"
#: values, bearer/basic, known token formats, and base64/hex
#: blobs decoding to a secret all rode the record verbatim.
_SECRET_KEY = (
    r"(?:[a4]p[i1][_\-\s.+]*k[e3]y"
    r"|[a4]cc[e3][s5][s5][_\-\s.+]*t[o0]k[e3]n"
    r"|r[e3]fr[e3][s5]h[_\-\s.+]*t[o0]k[e3]n"
    r"|[a4]uth(?:[_\-\s.+]*t[o0]k[e3]n)?"
    r"|p[a4][s5][s5](?:w[o0]rd|wd|phr[a4][s5][e3])?"
    r"|pwd"
    r"|[s5][e3]cr[e3]t(?:[_\-\s.+]*k[e3]y)?"
    r"|pr[i1]v[a4]t[e3][_\-\s.+]*k[e3]y"
    r"|cl[i1][e3]nt[_\-\s.+]*[s5][e3]cr[e3]t"
    r"|t[o0]k[e3]n"
    r"|[a4]uth[o0]r[i1]z[a4]t[i1][o0]n"
    # judge11b dress: session/cookie/csrf and camel
    # compounds (csrfToken) rode thesis text verbatim.
    r"|[s5][e3][s5][s5][i1][o0]n"
    r"(?:[_\\-\\s.+]*[i1]d|[_\\-\\s.+]*t[o0]k[e3]n"
    r"|[_\\-\\s.+]*k[e3]y)?"
    r"|c[o0][o0]k[i1][e3]"
    r"|c[s5]rf(?:[_\\-\\s.+]*t[o0]k[e3]n)?"
    r"|bearer(?:[_\\-\\s.+]*t[o0]k[e3]n)?"
    r"|cr[e3]d[e3]nt[i1][a4]l[s5]?"
    # Plain secret phrases (judge12b): seed/recovery/
    # passcode/iban/cvv rode thesis text verbatim.
    # Compounds first; bare seed/recovery/pin stay
    # ambiguous (seed candle / recovery rally /
    # pin bar are trading vocabulary).
    r"|[s5][e3]cr[e3]t[_\-\s]+phr[a4][s5][e3]"
    r"|[s5][e3][e3]d(?:[_\-\s]+(?:phr[a4][s5][e3]"
    r"|w[o0]rd[s5]?|k[e3]y))?"
    r"|r[e3]c[o0]v[e3]ry(?:[_\-\s]+(?:phr[a4][s5][e3]"
    r"|w[o0]rd[s5]?|k[e3]y))?"
    r"|mn[e3]m[o0]n[i1]c|p[a4][s5][s5]c[o0]d[e3]"
    r"|[i1]b[a4]n|cvv|p[i1]n|[o0]tp"
    r"|[o0]n[e3][_\-\s]+t[i1]m[e3][_\-\s]+"
    r"(?:c[o0]d[e3]|p[a4][s5][s5]w[o0]rd)"
    r"|c[a4]rd[_\-\s]+numb[e3]r"
    r"|b[a4]ckup[_\-\s]+phr[a4][s5][e3]"
    r"|[s5][i1]gn[i1]ng[_\-\s]+k[e3]y"
    r"|m[a4][s5]t[e3]r[_\-\s]+k[e3]y"
    r"|[e3]ncrypt[i1][o0]n[_\-\s]+k[e3]y"
    r"|b[a4]ckup[_\-\s]+c[o0]d[e3][s5]?"
    r"|r[e3]c[o0]v[e3]ry[_\-\s]+c[o0]d[e3][s5]?"
    r"|c[o0]nn[e3]ct[i1][o0]n[_\-\s]+[s5]tr[i1]ng"
    r"|t[o0]tp(?:[_\-\s]+[s5][e3]cr[e3]t)?"
    r"|2f[a4](?:[_\-\s]+[s5][e3]cr[e3]t)?"
    r"|[a4]uth[e3]nt[i1]c[a4]t[o0]r[_\-\s]+[s5][e3]cr[e3]t"
    r"|[a4]cc[o0]unt[_\-\s]*k[e3]y"
    r"|[s5]h[a4]r[e3]d[_\-\s]*[a4]cc[e3][s5][s5][_\-\s]*k[e3]y"
    r"|w[a4]ll[e3]t[_\-\s]+[s5][e3][e3]d)")
_SECRET_VALUE = r"""(?:"[^"]*"|'[^']*'|[^\s"',;]+)"""
_SECRET_RE = re.compile(
    # A plural s before the separator is the same key
    # (tokens= / api_keys= rode verbatim, battery74).
    r"(?i)(?<![A-Za-z0-9])(" + _SECRET_KEY
    + r")(?![A-Za-z0-9]|s(?=[^A-Za-z0-9]|$))"
    r"(?:[_\-]?(?:value|hash|id|key|token|secret|access|auth|refresh))*s?"
    # "password: is X" / "password is: X": the filler is
    # not the value (judge11b left X standing).
    # battery74: a real separator is required — the
    # all-optional tail ate session_* identifiers.
    r"(?:\s*[\"']?\s*(?:[:=]\s*"
    r"(?:\b(?:is|are|was)\b\s*[:=]?\s*)?"
    r"|\b(?:is|are|was)\b\s*[:=]?\s*)"
    r"(?:(?:bearer|basic)\s+)?"
    # Bare-space dress needs a secret-shaped value
    # (judge12b): "pin bar" / "token count" /
    # "session high" / "seed candle" are vocabulary,
    # "session <18-char token>" is the secret.
    r"|\s+(?=(?:[^\s]*\d)[A-Za-z0-9+/=_-]{6,}"
    r"(?:\s|$|[,;])|[A-Za-z0-9+/=_-]{8,}"
    r"(?:\s|$|[,;]))|[_\-]is[_\-]"
    r"|\s*[^A-Za-z0-9_\-\s]+\s*)"
    + _SECRET_VALUE
    + r"|(?<![A-Za-z0-9])(bearer|basic)"
    r"(?:\s*[:=]\s*|\s+)" + _SECRET_VALUE
    + r"|\b(?:sk|ghp|gho|ghu|ghs|ghr|github_pat|xox[baprs])"
    r"[-_][A-Za-z0-9_-]{8,}"
    r"|\b(?:AKIA|ASIA)[0-9A-Z]{12,}\b"
    r"|\beyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}"
    r"\.[A-Za-z0-9_-]{4,}"
    r"|[a-z][a-z0-9+.-]*://[^/\s:@]+:[^/\s@]+@"
    r"|\b\d{8,}:AA[A-Za-z0-9_-]{10,}"
    r"|\bSG\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
    r"|hooks\.slack\.com/services/\S+"
    r"|discord(?:app)?\.com/api/webhooks/\S+"
    r"|\b(?:npm|hf|shpat|dop_v1|r8|gsk)_[A-Za-z0-9_-]{8,}"
    r"|\bglpat-[A-Za-z0-9_-]{8,}"
    r"|\bpypi-[A-Za-z0-9_-]{8,}"
    r"|\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{8,}")
_PEM_RE = re.compile(
    r"-----BEGIN[^-]*PRIVATE KEY-----.*", re.DOTALL)
_BLOB_RE = re.compile(r"[A-Za-z0-9+/=_-]{16,}")


def _blob_is_secret(token: str, _depth: int = 0) -> bool:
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
        # Double-encoded blob (judge11b): one decode is
        # another blob naming the secret.
        if _depth < 2 and text and re.fullmatch(
                r"[A-Za-z0-9+/=_-]{16,}", text.strip()) \
                and _blob_is_secret(text.strip(), _depth + 1):
            return True
    return False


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
    if isinstance(text, str):
        text = str.__str__(text)
    if _secret_stem16(text):
        return "[redacted]"
    # A dressed secret phrase (judge13b: rot13 / hex /
    # base32 / reversed / spaced "seed phrase is ...")
    # is the secret it decodes to: redact whole, the
    # dressed value beside the keyword is the secret.
    for _cand in (_fresh_marker(text.strip())
                  + _chunked_plains(text.strip())):
        _plain_cand = _decode_encoded(_cand).translate(
            _CONFUSABLES)
        if _SECRET_RE.search(_plain_cand):
            return "[redacted]"
    for _cand in _dressed_candidates(text):
        if len(_cand.split()) > 16:
            continue
        _plain_cand = _decode_encoded(_cand).translate(
            _CONFUSABLES)
        _match = _SECRET_RE.search(_plain_cand)
        if _match and any(
                word in _match.group(0).lower()
                for word in (
                    "seed", "password", "secret", "token",
                    "api", "signing", "master",
                    "encryption", "backup", "recovery",
                    "connection", "mnemonic",
                    "credential", "private")):
            return "[redacted]"
    text = _decode_encoded(text).translate(_CONFUSABLES)
    text = "".join(
        ch for ch in text
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me"))
    text = _PEM_RE.sub("[redacted]", text)

    def _card(m):
        digits = re.sub(r"\D", "", m.group(0))
        if not 13 <= len(digits) <= 19:
            return m.group(0)
        total = 0
        for i, ch in enumerate(reversed(digits)):
            d = int(ch)
            if i % 2:
                d = d * 2 - 9 if d * 2 > 9 else d * 2
            total += d
        return "[redacted]" if total % 10 == 0 \
            else m.group(0)

    text = re.sub(r"\b(?:\d[ -]?){12,18}\d\b",
                  _card, text)
    text = re.sub(r"\b\d{3}-\d{2}-\d{4}\b",
                  "[redacted]", text)
    # Counter dress (judgment15c): pass_rate/pwd_index
    # assigned a secret-shaped value is the secret;
    # the honest numeric counter survives below.
    text = re.sub(
        r"(?i)\b(?:pass|pwd)[-_](?:rate|index)"
        r"\s*[:=]\s*"
        r"(?!\d+(?:\.\d+)?(?:\s|$|[,;]))"
        r"[^\s\"',;]{4,}", "[redacted]", text)
    text = _SECRET_RE.sub(
        lambda m: f"{m.group(1) or m.group(2)}=[redacted]"
        if m.group(1) or m.group(2) else "[redacted]", text)
    return _BLOB_RE.sub(
        lambda m: "[redacted]" if _blob_is_secret(m.group(0))
        else m.group(0), text)


def _word(v, limit: int = 128) -> str | None:
    if not isinstance(v, str):
        return None
    v = str.__str__(v)
    # NFKC + invisible-format strip: "defensive\u200b" and
    # fullwidth spellings are the same word; a word made
    # only of invisibles is absent.
    s = unicodedata.normalize("NFKD", v).translate(_CONFUSABLES)
    # Combining marks too: "ne\u0301ver" is the negation a
    # reader sees, never funding text (judge6a).
    s = "".join(ch for ch in s
                if unicodedata.category(ch)
                not in ("Cf", "Mn", "Me"))
    s = unicodedata.normalize("NFKC", s)
    s = _redact_secrets(s.replace("\x00", "")).strip()
    return s[:limit] if s else None


def _name(v) -> str:
    if not isinstance(v, str):
        return ""
    s = _word(v, 100000)
    if s is None or any(ord(c) < 32 for c in s):
        return ""
    if len(s) <= 512:
        return s
    # Truncation must not collide identities (intel5c: two
    # 512-char-prefix names linked as one child): a hash
    # suffix of the FULL name keeps them distinct.
    digest = hashlib.sha256(
        s.encode("utf-8", "replace")).hexdigest()
    return s[:512 - 17] + "~" + digest[:16]


def _exact_str(v):
    return str.__str__(v) if isinstance(v, str) else None


_DROP_KEY = object()


def _plain_key(key):
    """Stored key identity or _DROP_KEY (judge7a evil keys:
    a str subclass claiming "regime" while storing
    "xegime" funded the assessment)."""
    if isinstance(key, str):
        return str.__str__(key)
    if isinstance(key, bool) or key is None:
        return key
    if isinstance(key, int):
        return int.__int__(key)
    if isinstance(key, float):
        return float.__float__(key)
    return _DROP_KEY


def _dict(v):
    # A ChainMap is the mapping it layers, first map
    # winning (judgment15c stored containers); stored
    # maps only, never a lying subclass view.
    from collections import ChainMap
    if isinstance(v, ChainMap):
        try:
            maps = object.__getattribute__(v, "maps")
        except AttributeError:
            return {}
        if not isinstance(maps, list) or len(maps) > 100:
            return {}
        out = {}
        for layer in reversed(maps):
            out.update(_dict(layer))
            if len(out) > 10000:
                return {}
        return out
    from types import MappingProxyType
    if isinstance(v, MappingProxyType):
        if len(v) > 10000:
            return {}
        v = dict(v)
    if not isinstance(v, dict) or dict.__len__(v) > 10000:
        return {}
    out = {}
    for key, item in dict.items(v):
        plain = _plain_key(key)
        if plain is not _DROP_KEY and plain not in out:
            out[plain] = item
    return out


def _seq(v, cap):
    if isinstance(v, list):
        if list.__len__(v) > cap:
            return None
        return [list.__getitem__(v, i)
                for i in range(list.__len__(v))]
    if isinstance(v, tuple):
        if tuple.__len__(v) > cap:
            return None
        return [tuple.__getitem__(v, i)
                for i in range(tuple.__len__(v))]
    if isinstance(v, (set, frozenset)):
        if len(v) > cap:
            return None
        _iter = set.__iter__ if isinstance(v, set) \
            else frozenset.__iter__
        return list(_iter(v))
    if v is not None and not isinstance(
            v, (str, bytes, bytearray, dict)) \
            and hasattr(v, "__iter__") \
            and not callable(v) \
            and not hasattr(v, "__get__"):
        from collections import ChainMap
        from types import MappingProxyType
        if isinstance(v, (MappingProxyType, ChainMap)):
            return None
        rows = []
        try:
            for item in v:
                rows.append(item)
                if len(rows) > cap:
                    return None
        except Exception:  # noqa: BLE001 - unreadable
            return None
        finally:
            # Callback zone (judgment16c): restore the
            # pinned judges/vocab before the next check.
            _restore_current16()
        return rows
    return None


def _plain(v, _depth=0):
    """Plain underlying copy of JSON-shaped state, bounded."""
    if _depth > 32:
        return None
    if v is None or type(v) is bool:
        return v
    if isinstance(v, str):
        return str.__str__(v)[:100000]
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        f = _fin(v)
        return f
    _f = _fin(v)
    if _f is not None:
        return _f
    _items = _dict(v)
    from collections import ChainMap as _CM
    from types import MappingProxyType as _MP
    if _items or isinstance(v, (dict, _CM, _MP)):
        if len(_items) > 10000:
            return {}
        out = {}
        for k, val in _items.items():
            if isinstance(k, str):
                plain = str.__str__(k)
                if plain not in out:  # first voice wins
                    out[plain] = _plain(val, _depth + 1)
        return out
    rows = _seq(v, 10000)
    if rows is not None:
        return [_plain(x, _depth + 1) for x in rows]
    return None


_LEET = str.maketrans({
    "0": "o", "1": "l", "3": "e", "4": "a", "5": "s",
    "7": "t", "8": "b", "2": "z", "@": "a", "$": "s",
    "+": "t", "!": "i", "|": "l", "6": "g"})


def _vocab(v) -> str:
    """One identity for a vocabulary word's spellings:
    homoglyph / leet / combining / punctuation / separator
    variants are the same word ("d0wn", "clean-trend",
    "exhausted!", "smt-bearish" — judge6a)."""
    word = _word(v, 256)
    if not word:
        return ""
    word = word.lower().translate(_LEET)
    return re.sub(r"[^a-z0-9]+", "_", word).strip("_")


def _child_identity(v) -> str:
    """One identity for a playbook name's spellings
    (judge8a): case / separator / leet respellings
    ("OB", "o b", "0b") registered as duplicate children
    of one setup and restored side by side.  Folded on
    both sides, so digit-bearing names (qm_m15) still
    match themselves."""
    name = _name(v)
    if not name:
        return ""
    # Chunked/marker identity is the unchunked
    # identity (judgment15c/16c: base85/uu/morse/
    # punycode spellings are the child they encode).
    for _plain_name in (_fresh_marker(name.strip())
                        + _chunked_plains(name.strip())):
        if re.fullmatch(r"[A-Za-z0-9_./-]+", _plain_name):
            name = _plain_name
            break
    ident = _vocab(name).replace("_", "")
    if len(name) > 200:
        # _vocab truncates: two long names sharing a
        # 256-char prefix are distinct children, never
        # one identity (intel5c long-name link).
        ident += "~" + hashlib.sha256(
            name.encode("utf-8", "replace")).hexdigest()[:16]
    return ident


def _plain_state(v, _depth=0, _stack=None):
    """Plain underlying-storage copy of JSON-shaped data,
    types preserved (judge6a): a lying dict/list subclass
    get()/__getitem__ claimed an assessment / candidate /
    state its storage contradicted, and the keeper moved
    on the claim.  Cycles and junk objects become None."""
    if v is None or type(v) is bool:
        return v
    _plain16 = _numpy_plain16(v)
    if _plain16 is not None:
        return _plain16
    if isinstance(v, str):
        return str.__str__(v)[:100000]
    if isinstance(v, int):
        return int.__int__(v)
    if isinstance(v, float):
        return float.__float__(v)
    _f = _fin(v)
    if _f is not None:
        return _f
    if _depth > 64:
        return None
    _stack = set() if _stack is None else _stack
    if id(v) in _stack:
        return None
    _items = _dict(v)
    from collections import ChainMap as _CM
    from types import MappingProxyType as _MP
    if _items or isinstance(v, (dict, _CM, _MP)):
        if len(_items) > 200000:
            return None
        _stack = _stack | {id(v)}
        out = {}
        for k, val in _items.items():
            if isinstance(k, str):
                plain = str.__str__(k)
                # First voice wins a normalised collision:
                # a hash-forged twin "winner" key silently
                # overwrote the stored winner (judge7a).
                if plain not in out:
                    out[plain] = _plain_state(
                        val, _depth + 1, _stack)
        return out
    rows = _seq(v, 200000)
    if rows is not None:
        _stack = _stack | {id(v)}
        return [_plain_state(x, _depth + 1, _stack) for x in rows]
    if isinstance(v, (set, frozenset)):
        # Underlying storage only (judge12b): a set of
        # targets read absent and seeded a targetless
        # plan; sorted for a deterministic plain copy.
        _iter = set.__iter__ if isinstance(v, set) \
            else frozenset.__iter__
        _len = set.__len__ if isinstance(v, set) \
            else frozenset.__len__
        if _len(v) > 200000:
            return None
        _stack = _stack | {id(v)}
        return [_plain_state(x, _depth + 1, _stack)
                for x in sorted(_iter(v), key=repr)]
    if hasattr(v, "__next__") and hasattr(v, "__iter__"):
        # A generator is its yields, snapshotted at yield
        # (judge12b): duplicate targets streamed past the
        # duplicate check and seeded the plan.
        _stack = _stack | {id(v)}
        out = []
        try:
            for item in v:
                out.append(_plain_state(
                    item, _depth + 1, _stack))
                if len(out) > 200000:
                    return None
        except Exception:  # noqa: BLE001 - junk stream
            return None
        finally:
            _restore_current16()
        return out
    return None


def _regime_text(label):
    """The regime label as text, nested dress included
    (judge12b): {"label": "down/trend"},
    {"direction": "down", "structure": "trend"} and
    ["down", "trend"] read directionless and bypassed
    invalidation.  Journaled inputs carry this text, so
    the recompute validator reproduces it exactly."""
    if isinstance(label, dict) or _dict(label):
        label = _dict(label)
        for key in ("label", "regime", "value", "name"):
            dressed = _dressed_text(label.get(key))
            if dressed is not None:
                # A label beside a dissenting direction
                # field is ambiguous (judge13b), never
                # the label alone.
                stated = _direction(label.get("direction"))
                parsed = _parse_regime_label(dressed)
                label_dir = {"up": 1, "down": -1}.get(
                    parsed.get("direction") or "", 0)
                if stated and label_dir \
                        and stated != label_dir:
                    return None
                return dressed
        parts = [_dressed_text(label.get(k)) for k in (
            "direction", "structure", "volatility",
            "phase", "session")]
        parts = [p for p in parts if p]
        return "/".join(parts) if parts else None
    if _seq(label, 1000) is not None:
        rows = _values_of(label)
        parts = [_dressed_text(r) for r in rows]
        parts = [p for p in parts if p]
        dirs = {_direction(p) for p in parts}
        dirs.discard(0)
        if len(dirs) > 1:
            # Both directions in one container (judge13b)
            # is ambiguous, never the first voice.
            return None
        return "/".join(parts) if parts else None
    return _dressed_text(label)


def _parse_regime_label(label) -> dict:
    out = {"direction": None, "structure": None,
           "volatility": None, "phase": None, "session": None}
    label = _regime_text(label)
    if not isinstance(label, str) or not label:
        return out
    # Separator / synonym respellings are the label a
    # reader sees (judge8a): "down.trend..." and
    # "downward/..." read directionless and bypassed the
    # thesis's own invalidation.  Underscores stay
    # (clean_trend is one word).
    text = _decode_encoded(str.__str__(label)[:256]).strip()
    # A whole-label base64 spelling (single or double) is
    # the label it encodes (judge11b: b64("down/trend")
    # read directionless and bypassed invalidation).
    for _ in range(2):
        if not re.fullmatch(r"[A-Za-z0-9+/=_-]{4,}", text):
            break
        import base64 as _b64
        try:
            decoded = _b64.b64decode(
                text.rstrip("=")
                + "=" * (-len(text.rstrip("=")) % 4),
                altchars=b"-_").decode("ascii")
        except Exception:  # noqa: BLE001 - not a label blob
            break
        if not re.fullmatch(r"[A-Za-z0-9_/. =+-]+", decoded):
            break
        text = decoded.strip()
    # Plain-English phrases are the label a reader sees
    # (judge12b): "heading lower/trend" funded bullish
    # on structure alone.  Phrases fold to one token
    # before the positional split shifts every field.
    for _phrase, _canon in (
            ("sellers in control", "down"),
            ("buyers in control", "up"),
            ("heading lower", "down"),
            ("heading higher", "up"),
            ("pointing down", "down"),
            ("pointing up", "up"),
            ("going down", "down"), ("going up", "up"),
            ("moving lower", "down"),
            ("moving higher", "up"),
            ("in decline", "down"), ("in ascent", "up"),
            ("offer side", "down"), ("bid side", "up"),
            ("going sideways", "range"),
            ("range bound", "range"),
            ("boxed in", "range"),
            ("turning around", "reversal"),
            ("breaking out", "breakout"),
            ("trend following", "trend")):
        text = re.sub(
            r"(?i)(?<![A-Za-z])" + re.escape(_phrase)
            + r"(?![A-Za-z])", _canon, text)
    # Spaced/dotted letter dress (judge13b):
    # "d o w n/trend" / "d.o.w.n/trend" is the label.
    text = _spaced_collapse(text)
    text = re.sub(
        r"(?<![A-Za-z])(?:[A-Za-z]\.){2,}[A-Za-z]"
        r"(?![A-Za-z])",
        lambda m: m.group(0).replace(".", ""), text)
    dressed = _dressed_text(text)
    if dressed is not None:
        text = dressed
    parts = [p for p in re.split(r"[/|.\s]+", text) if p]
    for key, part in zip(out, parts):
        out[key] = _vocab(part) or None
    # Plain-English synonyms / plurals / compounds /
    # reversed spellings are the direction a reader sees
    # (judge11b: "downtrend/trend" funded a BULLISH winner
    # on structure alone and never invalidated longs).
    _dirs = {
        "up": "up", "upward": "up", "upwards": "up",
        "bullish": "up", "bull": "up", "bulls": "up",
        "long": "up", "longs": "up", "rising": "up",
        "higher": "up", "north": "up", "uptrend": "up",
        "up_trend": "up", "trend_up": "up",
        "trending_up": "up", "bid": "up",
        "northbound": "up", "climbing": "up",
        "advancing": "up", "rallying": "up",
        "surging": "up",
        "down": "down", "downward": "down",
        "downwards": "down", "bearish": "down",
        "bear": "down", "bears": "down", "short": "down",
        "shorts": "down", "falling": "down",
        "lower": "down", "south": "down",
        "downtrend": "down", "down_trend": "down",
        "trend_down": "down", "trending_down": "down",
        "offered": "down",
        # judge12b plain dress.
        "downhill": "down", "sliding": "down",
        "dropping": "down", "retreating": "down",
        "declining": "down", "sinking": "down",
        "tumbling": "down", "southbound": "down",
        "downwardly": "down", "bearishly": "down",
        "plummeting": "down", "nosediving": "down",
        "freefalling": "down", "collapsing": "down",
        "cratering": "down", "descending": "down",
        "soaring": "up", "skyrocketing": "up",
        "mooning": "up", "lifting": "up",
        "ascending": "up",
    }
    _word_dir = out["direction"] or ""
    out["direction"] = _dirs.get(
        _word_dir, _dirs.get(_word_dir[::-1],
                             out["direction"]))
    out["structure"] = {
        "cleantrend": "clean_trend",
        "trending": "trend", "trends": "trend",
        "ranging": "range", "sideways": "range",
        "consolidation": "range",
        "consolidating": "range", "chop": "range",
        "rangebound": "range", "boxed": "range",
        "reversing": "reversal", "reverse": "reversal",
        "turnaround": "reversal",
        "break_out": "breakout",
        "breaking_out": "breakout",
        "coiling": "compression",
        "contracting": "compression",
        "directional": "trend",
    }.get(out["structure"] or "", out["structure"])
    out["phase"] = {
        "accumulating": "accumulation",
        "distributing": "distribution",
        "manipulating": "manipulation",
        "manipulative": "manipulation",
    }.get(out["phase"] or "", out["phase"])
    if out["volatility"] == "spiking":
        out["volatility"] = "spike"
    return out


def _fund(scores: dict, why: dict, name: str, amount: float,
          line: str) -> None:
    scores[name] += amount
    if amount > 0:
        why[name].append(line)


@_pinned16
def assess_market(*, context: dict | None,
                  flow: dict | None = None) -> dict:
    """Price the five scenarios for one evaluation cycle.

    ``context`` is the runner's decision context (regime label,
    posture, day type, ADR, session, SMT).  ``flow`` summarises
    the desk's recent candidate flow:
    ``{"evaluated_long": n, "evaluated_short": n,
       "qualified_long": n, "qualified_short": n}`` — the desk's
    own engines voting with their feet.  Absent inputs abstain.
    """
    # Dissent beside an exact claim poisons that input
    # (judge13b): an affix/callback/descriptor twin, an
    # explicit direction/structure field contradicting
    # the regime label, or a callback standing where a
    # count belongs is ambiguous evidence -- the exact
    # claim must not fund alone.  Scanned raw, before
    # _plain_state drops bytes/callbacks to absent.
    _poison = set()
    _flow_poison = False
    context = _snapshot(context)
    flow = _snapshot(flow)
    _raw_ctx = dict(dict.items(context)) \
        if isinstance(context, dict) else {}
    _load = ("regime", "posture", "smt", "adr_state",
             "adr_pct", "day_type")
    for _key, _val in _raw_ctx.items():
        _canon = _canon_key(_key)
        _base = _twin_base(_canon)
        if _canon in _load and _callbackish(_val):
            _poison.add(_canon)
        elif _base in _load and _canon != _base and (
                _callbackish(_val) or _voice_key(_val)
                != _voice_key(_raw_ctx.get(_base))):
            _poison.add(_base)
    _regime_dir_raw = {"up": 1, "down": -1}.get(
        _parse_regime_label(
            _regime_text(_raw_ctx.get("regime"))).get(
                "direction") or "", 0)
    for _field in ("direction", "bias"):
        _stated = _direction(_raw_ctx.get(_field))
        if _stated and _regime_dir_raw \
                and _stated != _regime_dir_raw:
            _poison.add("regime")
    _parsed_raw = _parse_regime_label(
        _regime_text(_raw_ctx.get("regime")))
    for _field in ("structure", "phase", "volatility"):
        _stated_word = _vocab(_dressed_text(
            _raw_ctx.get(_field)))
        if _stated_word and _parsed_raw.get(_field) \
                and _stated_word != _parsed_raw[_field]:
            _poison.add("regime")
    _raw_flow = dict(dict.items(flow)) \
        if isinstance(flow, dict) else {}
    # Synonym direction/bias voices (judgment14c).
    for _key, _val in _raw_ctx.items():
        _canon = _canon_key(_key)
        if _canon in ("direction", "bias", "lean",
                      "tilt", "stance"):
            _stated = _direction(_val)
            if _stated and _regime_dir_raw \
                    and _stated != _regime_dir_raw:
                _poison.add("regime")
    # Forged-authority twin beside the claim, and a
    # callback/descriptor direction voice, poison the
    # read (judgment15c): neither mints a direction.
    if _authority_dressed(_raw_ctx):
        _poison.update(_load)
    for _key, _val in _raw_ctx.items():
        if _canon_key(_key) in ("direction", "bias",
                                "lean", "tilt",
                                "stance") \
                and _callbackish(_val):
            _poison.add("regime")
    # Authority-dressed regime label mints no direction
    # either way (official_up / verified_down).
    _regime_voice = _dressed_text(_raw_ctx.get("regime"))
    if isinstance(_regime_voice, str) and any(
            _authority_word(part) or part.split("_")[0]
            in _AUTH_PRE and len(part.split("_")) > 1
            for part in re.split(
                r"[/|.\s]+", _regime_voice.lower())
            if part):
        _poison.add("regime")
    _flow_keys = ("evaluated_long", "evaluated_short",
                  "qualified_long", "qualified_short")
    for _key, _val in _raw_flow.items():
        _canon = _canon_key(_key)
        _base = _twin_base(_canon)
        if (_canon in _flow_keys and _callbackish(_val)) \
                or (_base in _flow_keys
                    and _canon != _base
                    and (_callbackish(_val)
                         or _voice_key(_val)
                         != _voice_key(
                             _raw_flow.get(_base)))):
            _flow_poison = True
    context = _plain_state(_dressed_plain(context))
    context = context if isinstance(context, dict) else {}
    for _key in _poison:
        context[_key] = None
    flow = _plain_state(_dressed_plain(flow))
    flow = flow if isinstance(flow, dict) else {}
    if _flow_poison:
        flow = {}
    regime = _parse_regime_label(context.get("regime"))
    direction_word = regime.get("direction")
    regime_dir = {"up": 1, "down": -1}.get(direction_word or "")
    structure = regime.get("structure") or ""
    phase = regime.get("phase") or ""
    volatility = regime.get("volatility") or ""
    # Oversized free text is absent, never truncated into
    # evidence: "divergence <filler> absent" funded on the
    # 128-char truncation that cut the negation (judge7a).
    # Inputs journal None for it so the recompute validator
    # reproduces this assessment exactly.
    def _bounded_input(key):
        raw = _exact_str(context.get(key))
        if raw is not None and len(raw.strip()) > 4096:
            return None, ""
        dressed = _dressed_text(context.get(key))
        value = dressed if isinstance(dressed, str) \
            and len(dressed.strip()) <= 128 else \
            context.get(key)
        if raw is not None and len(raw.strip()) > 128 \
                and value is context.get(key):
            return None, ""
        return _word(value), (_word(value) or "").lower()

    posture_input, posture = _bounded_input("posture")
    adr_state = _vocab(_dressed_text(
        context.get("adr_state")))
    _adr = _fin(context.get("adr_pct"))
    adr_pct = _adr if _adr is not None and 0 <= _adr <= 1000 else None
    smt_input, smt = _bounded_input("smt")
    smt_vocab = _vocab(smt) if smt else ""

    scores = {name: 0.0 for name in SCENARIOS}
    why: dict[str, list[str]] = {name: [] for name in SCENARIOS}
    evidence_lines = 0

    if regime_dir:
        evidence_lines += 1
        side = "bullish" if regime_dir > 0 else "bearish"
        _fund(scores, why, side, 1.2,
              f"regime direction is {direction_word}")
        if structure in ("clean_trend", "breakout", "trend"):
            _fund(scores, why, "continuation", 0.9,
                  f"structure {structure} carries the direction")
    if structure in ("clean_trend", "breakout", "trend"):
        evidence_lines += 1
        _fund(scores, why, "range", -1.0, "")
    elif structure in ("range", "compression", "choppy"):
        evidence_lines += 1
        _fund(scores, why, "range", 1.2,
              f"structure is {structure}")
        _fund(scores, why, "continuation", -0.6, "")
    elif structure == "reversal":
        evidence_lines += 1
        _fund(scores, why, "reversal", 1.1,
              "structure is classified reversal")
    if phase == "manipulation":
        evidence_lines += 1
        _fund(scores, why, "reversal", 0.5,
              "phase is manipulation — moves are suspect")
    elif phase == "distribution":
        evidence_lines += 1
        _fund(scores, why, "bearish", 0.4,
              "phase is distribution")
        _fund(scores, why, "reversal", 0.3, "")
    elif phase == "accumulation":
        evidence_lines += 1
        _fund(scores, why, "bullish", 0.4,
              "phase is accumulation")
    exhausted = adr_state == "exhausted" or (
        adr_pct is not None and adr_pct >= 90.0)
    if exhausted:
        evidence_lines += 1
        _fund(scores, why, "reversal", 0.6,
              "ADR is exhausted — the day's range is spent")
        _fund(scores, why, "continuation", -0.5, "")
        _fund(scores, why, "range", 0.3, "")
    if volatility == "spike":
        evidence_lines += 1
        _fund(scores, why, "reversal", 0.3,
              "volatility is spiking")
        _fund(scores, why, "range", -0.4, "")
    # Negated substrings are not evidence (intel4c/5c):
    # "unconfirmed"/"disconfirming" contain "confirm",
    # "divergence absent"/"divergences ruled out" negate
    # AFTER the needle, "no, divergence" negates across the
    # comma, "non-defensive" prefixes the needle.  Token
    # logic: a needle token funds only when no negation
    # token sits within three tokens before it and no
    # absence token within three after it; a prefixed
    # token (un-/dis-/non-) is not the needle at all.
    _LEET = str.maketrans({
        "0": "o", "1": "l", "3": "e", "4": "a", "5": "s",
        "7": "t", "8": "b", "2": "z"})

    def _tokens(text):
        # Leet spellings are the words a reader sees:
        # "n0 divergence" is "no divergence" (intel6c).
        return re.findall(
            r"[a-z]+", text.translate(_LEET).replace("'", ""))

    # judge8a dress: refuted/disproven/debunked/imaginary/
    # illusory/nonexistent and the n't contractions negated
    # nothing and funded the needle they denied.
    _NEG_EXTRA = {
        "refuted", "disproven", "debunked", "imaginary",
        "illusory", "nonexistent", "wasnt", "aint", "werent",
        "hasnt", "havent", "hadnt", "doesnt", "didnt",
        "couldnt", "wouldnt", "shouldnt",
        # judge11b plain-English dress: "nope divergence",
        # "pseudo-divergence", "divergence is a myth" all
        # funded the needle they denied.
        "nope", "nah", "fictional", "myth", "hallucinated",
        "pseudo", "un", "fabricated", "invented",
        # judge12b plain dress: "nowhere to be seen",
        # "a mirage", "wishful thinking", "alleged".
        "nowhere", "mirage", "wishful", "alleged",
        "supposed", "imagined"}
    _NEG_BEFORE = {
        "no", "not", "never", "without", "isnt", "dont", "non",
        "none", "lack", "lacking", "absent", "missing", "fails",
        "failed", "absence", "anti", "unlikely", "doubtful",
        "questionable", "false", "fake", "invalid", "gone",
        "vanished", "disappeared", "cleared", "resolved",
        "ended", "over", "free", "denied", "ruled", "cannot",
        "cant", "wont", "hardly", "barely", "zero", "nil",
        "null", "void", "devoid", "empty", "scarcely",
        "lacks", "lacked"} | _NEG_EXTRA
    _NEG_AFTER = {
        "absent", "missing", "none", "ruled", "denied",
        "lacking", "not", "never", "isnt", "fails", "failed",
        "no", "unlikely", "doubtful", "questionable", "false",
        "fake", "invalid", "gone", "vanished", "disappeared",
        "cleared", "resolved", "ended", "over", "free",
        "absence", "anti", "zero", "nil", "null", "lacks",
        "lacked", "hardly", "barely", "scarcely", "non"} \
        | _NEG_EXTRA
    _NEG_ANSWER = {
        "no", "none", "not", "never", "absent", "missing",
        "denied", "unlikely", "doubtful", "vanished", "gone",
        "free", "longer", "way", "zero", "nil", "null",
        "whatsoever", "whatever", "absolutely", "definitely",
        "certainly", "really", "truly", "at", "all", "any",
        "more", "nope", "nah"}

    def _funded(text, stems):
        """The first un-negated needle stem in text, or None.

        Negation is clause-scoped, but a pure negation answer
        in the next clause ("divergence? no",
        "confirmation: none") negates the needle it answers;
        absence/anti/unlikely/vanished/free shapes negate just
        as no/not do (intel6c negated-text funding).  A later
        honest occurrence in another clause still funds.
        """
        parts = re.split(
            r"([.;:!?]|\bbut\b|\bhowever\b)", text)
        clauses = []
        raw_clauses = []
        seps = []
        for i, part in enumerate(parts):
            if i % 2 == 0:
                clauses.append(_tokens(part))
                raw_clauses.append(part)
            else:
                seps.append(part)

        def _neg_answer(toks):
            # A negation-answer clause, including the
            # "not present" dress (judge8a): presence words
            # ride along only when a strong negation leads
            # them — "present" alone still answers yes.
            if not toks or len(toks) > 6:
                return False
            if all(t in _NEG_ANSWER for t in toks):
                return True
            return all(
                t in _NEG_ANSWER or t in (
                    "present", "observed", "seen", "there",
                    "detected", "found", "existent")
                for t in toks) and any(
                t in ("no", "not", "never", "none", "absent",
                      "missing", "denied", "zero")
                for t in toks)
        for ci, toks in enumerate(clauses):
            for i, tok in enumerate(toks):
                for stem in stems:
                    if not tok.startswith(stem):
                        continue
                    if tok != stem and tok.endswith(
                            ("free", "absent", "less")):
                        continue
                    # Whole-clause scope (judge6a): a negation
                    # eleven tokens before / seven after the
                    # needle still negates it.
                    before = toks[:i]
                    after = toks[i + 1:]
                    negated = (
                        any(t in _NEG_BEFORE for t in before)
                        or any(t in _NEG_AFTER for t in after)
                        or any(t == "no" and j + 1 < len(after)
                               and after[j + 1] in (
                                   "way", "longer")
                               for j, t in enumerate(after))
                        # Numeric / n-a answers (judge8a):
                        # "divergence: 0" and "divergence n/a"
                        # funded — the digit never tokenised.
                        or re.search(
                            r"(?<![0-9.])0(?![0-9.])",
                            raw_clauses[ci]) is not None
                        or "n/a" in raw_clauses[ci]
                        # Plain dress (judge12b).
                        or "so called" in " ".join(toks)
                        or "in name only" in " ".join(toks))
                    # A pure negation-answer clause negates
                    # across ANY separator (judge7a:
                    # "divergence. No.", "divergence,
                    # however, no", "No. Divergence" all
                    # funded); a ?/: answer opening with a
                    # strong negation negates too.
                    if not negated and ci + 1 < len(clauses):
                        nxt = clauses[ci + 1]
                        sep = seps[ci] if ci < len(seps) else ""
                        if _neg_answer(nxt) or (
                                nxt and sep in ("?", ":")
                                and nxt[0] in (
                                    "no", "none", "not",
                                    "never")) or raw_clauses[
                                ci + 1].strip() in (
                                    "0", "n/a", "na"):
                            negated = True
                    if not negated and ci > 0 and (
                            _neg_answer(clauses[ci - 1])
                            or raw_clauses[ci - 1].strip() in (
                                "0", "n/a", "na")):
                        negated = True
                    if not negated:
                        return stem
        return None

    smt_stem = _funded(smt, ("diverg", "confirm")) if smt \
        else None
    if smt_vocab in ("smt_bearish", "smt_bullish"):
        # The runner's SMT vocabulary is the event kind
        # (live/smt.py SmtEvent.kind, passed verbatim as
        # context["smt"]): a measured divergence event, not
        # free text.  It is one evidence line with no
        # directional funding — exactly how the journaled
        # Nov 3 assessment priced it.  Without this, the
        # recompute validator rejected that real assessment
        # and the keeper silently skipped the cycle where
        # price crossed the thesis invalidation (battery40).
        evidence_lines += 1
    elif smt_stem:
        # Only a funding SMT read is evidence: junk SMT text
        # ("hello world") inflated evidence_quality/confidence.
        evidence_lines += 1
        if smt_stem == "diverg":
            _fund(scores, why, "reversal", 0.5,
                  f"SMT divergence ({smt})")
        else:
            _fund(scores, why, "continuation", 0.4,
                  f"SMT confirmation ({smt})")
    # risk-off / risk_off / risk off are one posture.
    posture_joined = " ".join(_tokens(posture)).replace(
        "risk off", "riskoff").replace(
        "risk is off", "riskoff").replace(
        "de risking", "derisking").replace(
        "risk averse", "riskaverse")
    if _funded(posture_joined, (
            "defensive", "riskoff", "riskaverse",
            "cautio", "protective", "defence", "defense",
            # Plain dress (judge12b).
            "derisk", "preserv", "protecting")):
        evidence_lines += 1
        _fund(scores, why, "range", 0.3,
              f"posture is {posture}")

    # Exact nonnegative counts only: "5" voted, 2.9 truncated,
    # -10 skewed, NaN crashed int(), 10**400 voted bullish.
    counts = {k: (_count(flow.get(k)) or 0) for k in (
        "evaluated_long", "evaluated_short",
        "qualified_long", "qualified_short")}
    ev_long = counts["evaluated_long"]
    ev_short = counts["evaluated_short"]
    q_long = counts["qualified_long"]
    q_short = counts["qualified_short"]
    total_ev = ev_long + ev_short
    if total_ev >= 3:
        skew = (ev_long - ev_short) / total_ev
        if abs(skew) >= 0.2:
            # Only funding flow is evidence: a balanced
            # 50/50 flow inflated evidence_quality with no
            # directional information (judge5c).
            evidence_lines += 1
            side = "bullish" if skew > 0 else "bearish"
            _fund(scores, why, side, 0.25 * abs(skew) * 2,
                  f"candidate flow skews {side} "
                  f"({ev_long} long vs {ev_short} short evaluated)")
    # Qualified cannot exceed evaluated per side: forged
    # flow (100 qualified, 0 evaluated) funds nothing.
    if q_long > ev_long or q_short > ev_short:
        q_long = q_short = 0
        counts["qualified_long"] = counts["qualified_short"] = 0
    total_q = q_long + q_short
    if total_q >= 1:
        qskew = (q_long - q_short) / max(total_q, 1)
        if qskew:
            evidence_lines += 1
            side = "bullish" if qskew > 0 else "bearish"
            _fund(scores, why, side, 0.5 * abs(qskew),
                  f"qualified flow skews {side} "
                  f"({q_long} long vs {q_short} short qualified)")

    weights = {name: PRIORS[name] * math.exp(scores[name])
               for name in SCENARIOS}
    total_w = sum(weights.values())
    probs = {name: weights[name] / total_w for name in SCENARIOS}
    ranked = sorted(SCENARIOS, key=lambda n: probs[n], reverse=True)
    winner = ranked[0]
    runner_up = ranked[1]
    margin = probs[winner] - probs[runner_up]

    # Winner direction is consistent with the winner by
    # construction: a bullish winner is long even when the
    # regime word pointed down (flow overruled it) — the old
    # code stamped direction=-1 on a bullish thesis.
    if winner == "bullish":
        win_dir = 1
    elif winner == "bearish":
        win_dir = -1
    elif winner == "continuation":
        win_dir = regime_dir or 0
    elif winner == "reversal":
        win_dir = -regime_dir if regime_dir else 0
    else:
        win_dir = 0

    invalidation = _invalidation_for(winner, win_dir)
    confidence = min(1.0, 0.25 + 0.6 * margin + 0.05 * evidence_lines)
    quality = min(1.0, evidence_lines / 6.0)

    return {
        "scenarios": [
            {"name": name, "p": round(probs[name], 4),
             "why": why[name]} for name in ranked],
        "winner": winner,
        "winner_p": round(probs[winner], 4),
        "margin": round(margin, 4),
        "direction": win_dir,
        "invalidation": invalidation,
        "analytical_confidence": round(confidence, 4),
        "evidence_quality": round(quality, 4),
        "inputs": {
            "regime": _word(
                _regime_text(context.get("regime")), 256),
            "posture": posture_input,
            "day_type": _word(_dressed_text(
                context.get("day_type"))),
            "adr_pct": adr_pct,
            "adr_state": _word(_dressed_text(
                context.get("adr_state"))),
            "smt": smt_input,
            "flow": counts,
        },
    }


def _invalidation_for(winner: str, win_dir: int) -> list[dict]:
    """Named invalidation conditions for a scenario: human text
    plus the machine-checkable trigger the keeper watches."""
    if winner == "bullish":
        return [
            {"text": "regime direction turns down",
             "trigger": "regime_direction_down"},
            {"text": "structure breaks into reversal against longs",
             "trigger": "structure_reversal_against"},
        ]
    if winner == "bearish":
        return [
            {"text": "regime direction turns up",
             "trigger": "regime_direction_up"},
            {"text": "structure breaks into reversal against shorts",
             "trigger": "structure_reversal_against"},
        ]
    if winner == "continuation":
        if win_dir < 0:
            return [
                {"text": "regime direction turns up",
                 "trigger": "regime_direction_up"},
                {"text": "structure decays into range/compression",
                 "trigger": "structure_range"},
            ]
        return [
            {"text": "regime direction turns down",
             "trigger": "regime_direction_down"},
            {"text": "structure decays into range/compression",
             "trigger": "structure_range"},
        ]
    if winner == "reversal":
        return [
            {"text": "the original direction reasserts with trend "
                     "structure",
             "trigger": "trend_reasserts"},
            {"text": "structure decays into range/compression",
             "trigger": "structure_range"},
        ]
    return [
        {"text": "structure breaks out with a direction",
         "trigger": "structure_breakout"},
    ]


def _triggers_fired(thesis: dict, assessment: dict) -> list[str]:
    """Which of the thesis's invalidation triggers the new
    assessment's inputs satisfy."""
    thesis = _plain_state(_dressed_plain(thesis))
    assessment = _plain_state(_dressed_plain(assessment))
    if not isinstance(thesis, dict) or not isinstance(assessment, dict):
        return []
    inputs = assessment.get("inputs")
    inputs = inputs if isinstance(inputs, dict) else {}
    regime = _parse_regime_label(inputs.get("regime"))
    direction_word = regime.get("direction") or ""
    structure = regime.get("structure") or ""
    fired = []
    conds = thesis.get("invalidation")
    for cond in conds if isinstance(conds, list) else []:
        if not isinstance(cond, dict) \
                or not isinstance(cond.get("text"), str):
            continue
        trig = cond.get("trigger")
        if trig == "regime_direction_down" \
                and direction_word == "down":
            fired.append(cond["text"])
        elif trig == "regime_direction_up" \
                and direction_word == "up":
            fired.append(cond["text"])
        elif trig == "structure_reversal_against" \
                and structure == "reversal":
            fired.append(cond["text"])
        elif trig == "structure_range" \
                and structure in ("range", "compression", "choppy"):
            fired.append(cond["text"])
        elif trig == "structure_breakout" \
                and structure in ("breakout", "clean_trend", "trend"):
            fired.append(cond["text"])
        elif trig == "trend_reasserts":
            orig = _direction(thesis.get("against_direction"))
            if orig and direction_word == ("up" if orig > 0
                                           else "down") \
                    and structure in ("clean_trend", "breakout",
                                      "trend"):
                fired.append(cond["text"])
    return fired


_ENTRY_CONDITIONS = {
    "bullish": [
        "longs only while the regime direction stays up",
        "enter on an entry-TF zone retest that holds, or on "
        "displacement through the session high",
        "no long into a fresh bearish displacement",
    ],
    "bearish": [
        "shorts only while the regime direction stays down",
        "enter on an entry-TF zone retest that rejects, or on "
        "displacement through the session low",
        "no short into a fresh bullish displacement",
    ],
    "continuation": [
        "trade with the prevailing direction on pullbacks to the "
        "entry-TF zone",
        "stand down on acceptance against the trend",
    ],
    "reversal": [
        "counter-trend only on a confirmed sweep + reclaim (or "
        "CHoCH) at the level",
        "half conviction until structure confirms the turn",
    ],
}


def _unwrap_candidate(cand: dict) -> dict:
    """Nested/wrapper candidate dress (judge12b):
    {"candidate": {...}} and {"geometry"/"prices": {...}}
    are the candidate/geometry they wrap; outer keys win
    and a dissenting inner twin stays visible to the
    affix check via the merged record."""
    cand = dict(cand)
    for wrap in ("candidate", "data", "record"):
        nested = cand.get(wrap)
        if isinstance(nested, dict) and nested:
            # Inner dissent beside the outer exact claim
            # stays visible as a twin (judge13b): outer
            # direction 1 over inner -1 seeded the plan.
            merged = {**nested, **{
                k: v for k, v in cand.items() if k != wrap}}
            for key, value in nested.items():
                if key in cand and key != wrap \
                        and _voice_key(value) \
                        != _voice_key(cand[key]):
                    merged[str(key) + "2"] = value
            cand = merged
    for wrap in ("geometry", "prices", "levels"):
        nested = cand.get(wrap)
        if isinstance(nested, dict) and nested:
            for key, value in nested.items():
                if key not in cand:
                    cand[key] = value
                elif cand[key] != value:
                    cand[key + "2"] = value
    return cand


def _candidate_geometry(cand) -> tuple | None:
    """(entry, stop, targets) for a sound candidate, else
    None: exact direction, positive bounded prices, stop on
    the loss side, every target ahead — a wrong-side or
    huge-int candidate never seeds a plan or a child."""
    # Callback/descriptor dissent beside the exact
    # geometry (judge13b), scanned raw before
    # _plain_state drops it to absent; never invoked.
    if isinstance(cand, dict):
        for _key, _val in dict.items(cand):
            _canon = _canon_key(_key)
            if _callbackish(_val) and _twin_base(_canon) in (
                    "direction", "entry", "stop", "targets",
                    "symbol", "decision", "verdict",
                    "state", "currency", "margin_call",
                    "stop_loss", "planned_targets"):
                return None
    cand = _plain_state(_dressed_plain(cand))
    if not isinstance(cand, dict):
        return None
    cand = _unwrap_candidate(cand)
    # Honest alias fields are the geometry they name
    # (judge13b): stop_loss / planned_targets /
    # take_profit / entry_price seed when alone and
    # dissent when they contradict the exact field.
    for _alias, _main in (("stop_loss", "stop"),
                          ("entry_price", "entry"),
                          ("planned_targets", "targets")):
        if _alias in cand:
            if _main in cand and _voice_key(
                    cand[_alias]) != _voice_key(cand[_main]):
                return None
            cand.setdefault(_main, cand[_alias])
    if "take_profit" in cand:
        _tp = _price(cand.get("take_profit"))
        _stated = cand.get("targets")
        if _tp is None:
            return None
        if _stated is not None and _tp not in [
                _price(x) for x in _values_of(_stated)]:
            return None
        cand.setdefault("targets", [_tp])
    # Dissent fields beside exact geometry (judge13b):
    # an abstain verdict, a dead state, a foreign
    # currency, or a margin call never seeds a plan.
    for _key in ("decision", "verdict"):
        for _voice in _values_of(cand.get(_key)):
            if _vocab(_dressed_text(_voice)) in (
                    "abstain", "pass", "skip", "wait",
                    "flat", "reject", "rejected", "vetoed",
                    "blocked", "no_trade", "stand_aside"):
                return None
    for _voice in _values_of(cand.get("state")):
        if _vocab(_dressed_text(_voice)) in (
                "invalidated", "closed", "expired",
                "dead", "rejected", "cancelled",
                "canceled"):
            return None
    for _key in ("currency", "currency_pair"):
        _cur = cand.get(_key)
        if _cur is not None and _vocab(
                _dressed_text(_cur)).replace("_", "") \
                not in ("usd", "xau", "gold", "xauusd",
                        "xauusdm", "gc"):
            return None
    _mc = cand.get("margin_call")
    if _mc is True or _mc == 1 or _vocab(
            _dressed_text(_mc)) in (
            "margin_call", "yes", "true", "called"):
        return None
    # Affix twins (judge12b): direction2 / symbol2 /
    # entry2 dissenting beside the load-bearing key is
    # ambiguous evidence, never the first voice alone.
    for _key, _val in cand.items():
        _canon = re.sub(
            r"[^a-z0-9]+", "_",
            str.__str__(_key).lower()).strip("_") \
            if isinstance(_key, str) else ""
        _base = re.sub(r"_?\d+$", "", _canon)
        if _base != _canon and _base in (
                "direction", "entry", "stop", "targets",
                "symbol", "instrument", "ticker", "market",
                "pair", "asset", "underlying") \
                and _val != cand.get(_base):
            return None
    # A candidate naming a foreign instrument beside the
    # gold thesis never seeds its plan/child (judge11b:
    # BTCUSD geometry at 65000 seeded a gold plan;
    # judge12b: pair/asset/underlying dress too).
    for _key in ("symbol", "instrument", "ticker", "market",
                 "pair", "asset", "underlying"):
        _sym = cand.get(_key)
        if isinstance(_sym, dict):
            _sym = next((_sym[k] for k in (
                "name", "symbol", "value") if k in _sym),
                None)
        if _sym is not None and _vocab(
                _dressed_text(_sym)).replace(
                "_", "") not in (
                "xauusd", "xau", "gold", "gc", "xauusdm"):
            return None
    direction = _direction(cand.get("direction"))
    entry, stop = _price(cand.get("entry")), _price(cand.get("stop"))
    if direction == 0 or entry is None or stop is None:
        return None
    if entry < 50.0:
        # Foreign-scale geometry (judge12b): an FX-scale
        # 1.085 entry is not a gold candidate, symbol
        # named or not.
        return None
    if (entry - stop) * direction <= 0:
        return None
    if abs(entry - stop) < 0.0001 * entry:
        return None  # degenerate stop: not structural geometry
    if abs(entry - stop) > entry:
        return None  # stop further than the price: corrupt
    raw = cand.get("targets")
    targets = []
    if raw is not None:
        if not isinstance(raw, list) or len(raw) > 16:
            return None
        for t in raw:
            tp = _price(t)
            if tp is None or (tp - entry) * direction <= 0 \
                    or abs(tp - entry) < 1e-6 * entry \
                    or abs(tp - entry) > entry:
                return None
            targets.append(tp)
        if len(set(targets)) != len(targets):
            return None  # duplicate targets: forged geometry
    return entry, stop, targets


def _assessment_dissent(a) -> bool:
    """Dissent beside an exact assessment claim
    (judge13b): a winner2/direction2 twin, an abstain
    decision, a nested wrapper dissenting, or a
    callback/descriptor twin is ambiguous evidence --
    it never mints a thesis or seeds a plan.
    Synonym winner/loser/valid/invalid voices and
    accessor twins (judgment14c) dissent likewise."""
    # Nested object stored claims (judgment17): scan
    # before the snapshot drops unknown objects.
    if _authority_dressed(a):
        return True
    a = _snapshot(a)
    if not isinstance(a, dict):
        return False
    raw = dict(dict.items(a))
    if _authority_dressed(raw):
        return True
    winner_voice = _voice_key(raw.get("winner"))
    for key, val in raw.items():
        canon = _canon_key(key)
        base = _twin_base(canon)
        if canon in ("winner", "direction") \
                and _callbackish(val):
            return True
        if base in ("winner", "direction") \
                and canon != base and (
                    _callbackish(val)
                    or _voice_key(val)
                    != _voice_key(raw.get(base))):
            return True
        if canon in ("champion", "victor",
                     "prevailing_scenario",
                     "dominant_scenario",
                     "leading_scenario", "winning_scenario") \
                and (_callbackish(val)
                     or _voice_key(val) != winner_voice):
            return True
        if canon in ("loser", "losing_scenario",
                     "defeated_scenario") \
                and (_callbackish(val)
                     or _voice_key(val) == winner_voice):
            return True
        if canon in ("valid", "is_valid", "validity",
                     "status", "state"):
            if val is False or _callbackish(val):
                return True
            for voice in _values_of(val):
                if _vocab(_dressed_text(voice)) in (
                        "invalid", "void", "annulled",
                        "revoked", "nullified",
                        "invalidated", "defeated",
                        "losing", "false", "no"):
                    return True
        if canon in ("decision", "verdict", "outcome"):
            for voice in _values_of(val):
                if _vocab(_dressed_text(voice)) in (
                        "abstain", "pass", "skip", "wait",
                        "flat", "rejected", "vetoed",
                        "stand_down", "fold", "bail",
                        "watch", "observe", "defeated",
                        "losing", "loss", "invalid",
                        "void"):
                    return True
        if canon in ("data", "record", "payload",
                     "body", "wrapper", "envelope") \
                and isinstance(val, dict):
            nested = dict(dict.items(val))
            for field in ("winner", "direction",
                          "decision"):
                if field in nested and _voice_key(
                        nested[field]) != _voice_key(
                        raw.get(field)):
                    return True
    return False

@_pinned16
def build_plan(*, assessment: dict, candidate: dict | None,
               playbook: str = "") -> dict:
    """The actionable plan for a directional thesis.  Prices and
    method come from the freshest ALIGNED candidate when the desk
    has one; without one the plan is scenario-only and says so —
    levels are never invented."""
    assessment = _snapshot(assessment)
    candidate = _snapshot(candidate)
    _dissent = _assessment_dissent(assessment)
    assessment = _plain_state(_dressed_plain(assessment))
    assessment = assessment if isinstance(assessment, dict) else {}
    winner = _vocab(_dressed_text(
        assessment.get("winner"))) or None
    winner = {"long": "bullish", "bull": "bullish",
              "uptrend": "bullish", "short": "bearish",
              "bear": "bearish", "downtrend": "bearish",
              "sideways": "range", "choppy": "range",
              "trending": "continuation",
              "turning": "reversal"}.get(winner, winner)
    if _dissent:
        winner = None
    direction = _direction(assessment.get("direction"))
    _expect = {"bullish": (1,), "bearish": (-1,),
               "range": (0,), "continuation": (1, -1, 0),
               "reversal": (1, -1, 0)}
    if winner not in _expect \
            or direction not in _expect.get(winner, ()):
        winner, direction = None, 0
    plan: dict = {
        "direction": direction,
        "entry_conditions": list(
            _ENTRY_CONDITIONS.get(winner or "", [])),
        # The plan's invalidation is the winner's canonical
        # set, never assessment-supplied text: a forged
        # assessment seeded a plan whose invalidation read
        # "never" x100 (judge5c).
        "invalidation": [c["text"] for c in
                         _invalidation_for(winner, direction)]
        if winner else [],
        "entry": None, "invalidation_price": None, "target": None,
        "execution_method": "per playbook intent",
        "management_horizon": "standard_v1",
        "playbook": "",
        "basis": "scenario only — no aligned candidate this cycle",
    }
    cand = _plain_state(_dressed_plain(candidate))
    cand = _unwrap_candidate(cand) \
        if isinstance(cand, dict) else {}
    geo = _candidate_geometry(candidate)
    if geo is not None and _direction(cand.get("direction")) \
            == direction and direction != 0:
        entry, stop, targets = geo
        plan["entry"] = entry
        plan["invalidation_price"] = stop
        # First target is the NEAREST ahead, whatever order
        # the candidate listed them in.
        plan["target"] = (min(targets, key=lambda t:
                              abs(t - entry))
                          if targets else None)
        plan["playbook"] = _name(playbook) or _name(
            cand.get("playbook"))
        intent = cand.get("intent")
        if intent in ("market", "limit"):
            plan["execution_method"] = intent
        if _child_identity(plan["playbook"]) \
                == _child_identity("qm_m5"):
            # Slice S1: qm_m5 rides the declared ladder, not the
            # fixed bracket.
            plan["management_horizon"] = "ladder_v1"
        plan["basis"] = (f"aligned candidate "
                         f"{plan['playbook'] or 'unnamed'}")
    return plan


def _scenario_probs(assessment: dict) -> dict:
    """Scenario name -> probability from one assessment."""
    assessment = _dict(_snapshot(assessment))
    raw_scen = _snapshot(assessment.get("scenarios"))
    if isinstance(raw_scen, dict):
        rows = [{"name": k, "p": v}
                for k, v in _dict(raw_scen).items()]
    else:
        rows = _seq(raw_scen, 64) or []
    out = {}
    for raw_row in rows:
        if isinstance(raw_row, (list, tuple)) \
                and len(raw_row) == 2:
            raw_row = {"name": raw_row[0], "p": raw_row[1]}
        row = _dict(raw_row)
        name = _vocab(_dressed_text(row.get("name")))
        if name in SCENARIOS:
            if name in out:
                return {}
            p = _prob(row.get("p"))
            if p is not None:
                out[name] = p
    return out


def _standing_snapshot(assessment: dict) -> dict:
    """The keeper's per-cycle standing read of the market: what
    the fresh assessment says, kept on the thesis so the NEXT
    cycle's revision evidence can quote before/after exactly."""
    assessment = _dict(assessment)
    inputs = _dict(assessment.get("inputs"))
    winner = _exact_str(assessment.get("winner"))
    return {"scenarios": _scenario_probs(assessment),
            "winner": winner if winner in SCENARIOS else None,
            "margin": _prob(assessment.get("margin")),
            "regime": _word(inputs.get("regime"), 256)}


_TRIGGERS = ("regime_direction_down", "regime_direction_up",
             "structure_reversal_against", "structure_range",
             "structure_breakout", "trend_reasserts")


@_pinned16
def _valid_assessment(a) -> bool:
    """A forged assessment never moves the keeper: winner in
    vocabulary, direction consistent with it, scenario
    probabilities a real distribution whose argmax/margin
    match the stated winner, invalidation/inputs shaped.
    assess_market's own output (4dp-rounded) passes."""
    if _authority_dressed(a):
        return False
    a = _snapshot(a)
    if not isinstance(a, dict):
        return False
    if _assessment_dissent(a):
        return False
    a = _dict(a)
    winner = _exact_str(a.get("winner"))
    if winner not in SCENARIOS:
        return False
    _dir_f = _fin(a.get("direction"))
    if _dir_f not in (1.0, -1.0, 0.0):
        return False
    direction = int(_dir_f)
    expect = {"bullish": (1,), "bearish": (-1,), "range": (0,),
              "continuation": (1, -1, 0), "reversal": (1, -1, 0)}
    if direction not in expect[winner]:
        return False
    probs = _scenario_probs(a)
    rows = _seq(a.get("scenarios"), 64)
    if rows is None:
        return False
    clean_rows = []
    for raw_row in rows:
        row = _dict(raw_row)
        why = _seq(row.get("why"), 16)
        if not row or why is None or any(
                _exact_str(w) is None or len(_exact_str(w)) > 512
                for w in why):
            return False
        clean_rows.append({
            "name": _exact_str(row.get("name")),
            "p": _prob(row.get("p")),
            "why": [_exact_str(w) for w in why]})
    rows = clean_rows
    if len(rows) != len(SCENARIOS) \
            or set(probs) != set(SCENARIOS) \
            or len({r["name"] for r in rows}) != len(SCENARIOS):
        return False
    if abs(sum(probs.values()) - 1.0) > 0.01:
        return False
    ranked = sorted(probs.values(), reverse=True)
    if probs[winner] < ranked[0] - 0.001:
        return False
    winner_p, margin = _prob(a.get("winner_p")), _prob(a.get("margin"))
    if winner_p is None or margin is None:
        return False
    if abs(winner_p - probs[winner]) > 0.001:
        return False
    if abs(margin - (ranked[0] - ranked[1])) > 0.002:
        return False
    for key in ("analytical_confidence", "evidence_quality"):
        if a.get(key) is not None and _prob(a.get(key)) is None:
            return False
    # Scenario rows are ranked: an unsorted set quoted the
    # wrong scenario's why as the thesis reason (judge5c).
    row_ps = [r["p"] for r in rows]
    if any(v is None for v in row_ps):
        return False
    if any(row_ps[i] < row_ps[i + 1] - 0.001
           for i in range(len(row_ps) - 1)):
        return False
    # Confidence is bounded by margin + evidence lines
    # (assess_market's own formula, 9 lines max): a forged
    # 1.0/1.0 on a thin margin is zero-evidence certainty.
    _conf = _prob(a.get("analytical_confidence"))
    if _conf is not None and _conf > min(
            1.0, 0.25 + 0.6 * margin + 0.05 * 9) + 0.001:
        return False
    raw_conds = _seq(a.get("invalidation"), 16)
    if not raw_conds:
        return False
    conds = []
    for raw_cond in raw_conds:
        cond = _dict(raw_cond)
        text = _exact_str(cond.get("text"))
        trigger = _exact_str(cond.get("trigger"))
        if text is None or not text.strip() or len(text) > 512 \
                or trigger not in _TRIGGERS:
            return False
        conds.append({"text": text, "trigger": trigger})
    # Invalidation must be the winner's own: empty/mismatched
    # triggers created a thesis nothing could invalidate.
    expected = {(c["text"], c["trigger"])
                for c in _invalidation_for(winner, direction)}
    stated = {(c["text"], c["trigger"]) for c in conds}
    if stated != expected:
        return False
    if not isinstance(a.get("inputs"), dict):
        return False
    inputs = _dict(a.get("inputs"))
    input_keys = [_exact_str(k) for k in inputs]
    if any(k is None for k in input_keys) or set(input_keys) - {
            "regime", "posture", "day_type", "adr_pct",
            "adr_state", "smt", "flow"}:
        return False
    for _k in ("regime", "posture", "day_type",
               "adr_state", "smt"):
        value = inputs.get(_k)
        if value is not None and (
                _exact_str(value) is None
                or len(_exact_str(value)) > 256):
            return False
        inputs[_k] = _exact_str(value)
    _adr = _fin(inputs.get("adr_pct")) \
        if inputs.get("adr_pct") is not None else None
    if inputs.get("adr_pct") is not None and (
            _adr is None or not 0 <= _adr <= 1000):
        return False
    inputs["adr_pct"] = _adr
    # Inputs regime must not contradict the winner: a bullish
    # winner stamped on a down/reversal regime is forged.
    # (assess_market can flip on flow, but then winner_p/margin
    # still price it — regime direction alone may oppose;
    # structure reversal + direction down vs bullish cannot
    # come from assess_market's funding.)
    regime = _parse_regime_label(inputs.get("regime"))
    if regime.get("direction") in ("up", "down") and direction:
        regime_dir = 1 if regime["direction"] == "up" else -1
        if winner in ("bullish", "bearish") \
                and regime_dir != direction \
                and regime.get("structure") == "reversal":
            return False
        if winner == "continuation" and regime_dir != direction:
            return False
    flow = inputs.get("flow")
    if not isinstance(flow, dict):
        return False
    flow = _dict(flow)
    counts = {k: _count(flow.get(k)) for k in (
        "evaluated_long", "evaluated_short",
        "qualified_long", "qualified_short")}
    if any(v is None for v in counts.values()):
        return False
    if counts["qualified_long"] > counts["evaluated_long"] \
            or counts["qualified_short"] \
            > counts["evaluated_short"]:
        return False
    # Recompute from the stated inputs: a forged assessment
    # with stripped/zeroed inputs must not self-certify the
    # probabilities it carries (intel6c).  assess_market's own
    # output reproduces itself exactly (4dp rounding).
    expected = assess_market(
        context={k: inputs.get(k) for k in (
            "regime", "posture", "day_type", "adr_pct",
            "adr_state", "smt")},
        flow=counts)
    if expected["winner"] != winner \
            or expected["direction"] != direction:
        return False
    expected_probs = _scenario_probs(expected)
    if set(expected_probs) != set(SCENARIOS) or any(
            abs(probs[name] - expected_probs[name]) > 0.0011
            for name in SCENARIOS):
        return False
    for key in ("winner_p", "margin", "analytical_confidence",
                "evidence_quality"):
        stated = _prob(a.get(key))
        if stated is None or abs(
                stated - expected[key]) > 0.0011:
            return False
    expected_why = {row["name"]: row["why"]
                    for row in expected["scenarios"]}
    if any(row["why"] != expected_why.get(row["name"])
           for row in rows):
        return False
    expected_inputs = expected["inputs"]
    for key in ("regime", "posture", "day_type", "adr_state",
                "smt"):
        if inputs.get(key) != expected_inputs.get(key):
            return False
    if inputs.get("adr_pct") != expected_inputs.get("adr_pct"):
        return False
    return counts == expected_inputs.get("flow")


def _active_ok(active) -> bool:
    """A live thesis record in the shape the keeper itself
    writes.  A forged/partial active (missing id, junk type)
    must never flow at the order boundary or crash a cycle."""
    if not isinstance(active, dict):
        return False
    active = _dict(active)
    tid = _exact_str(active.get("id"))
    if tid is None or not tid.startswith(
            "thesis-") or not tid[7:].isascii() \
            or not tid[7:].isdigit():
        return False
    scenario = _exact_str(active.get("scenario"))
    if scenario not in DIRECTIONAL:
        return False
    expect = {"bullish": (1,), "bearish": (-1,),
              "continuation": (1, -1), "reversal": (1, -1)}
    if _fin(active.get("direction")) not in tuple(
            float(v) for v in expect[scenario]):
        return False
    version = _count(active.get("version"))
    return (_exact_str(active.get("state"))
            in ("intact", "weakened")
            and version is not None and version >= 1
            and _seq(active.get("children"), 10000) is not None
            and _seq(active.get("revisions"), 10000) is not None
            and isinstance(active.get("standing"), dict)
            and _epoch(active.get("created_ts")) is not None
            and _epoch(active.get("updated_ts")) is not None)


@dataclass
class ThesisKeeper:
    """Maintains the one live thesis across evaluation cycles.

    ``update`` returns the journal events this cycle produced
    (possibly none — a maintained thesis is quiet between
    heartbeats).  Events are dicts the runner appends verbatim
    as ``judgment_thesis`` records.
    """

    config: ThesisConfig = field(default_factory=ThesisConfig)
    active: dict | None = None
    history: list[dict] = field(default_factory=list)
    _seq: int = 0
    _last_emit: float = 0.0
    _range_challenges: int = 0
    _last_orphans: list[dict] = field(default_factory=list)
    _orphan_close: dict = field(default_factory=dict)
    _pending_supersedes: str | None = None
    #: Durable state store (WS4 residual #1): when attached,
    #: every mutation snapshots the full keeper state as it
    #: happens.  None = in-memory only (tests, the replay
    #: harness — the pre-persistence behavior, unchanged).
    store: ThesisStateStore | None = field(
        default=None, repr=False, compare=False)

    _KEEPER_FIELDS = ("config", "active", "history", "_seq",
                      "_last_emit", "_range_challenges",
                      "_last_orphans", "_orphan_close",
                      "_pending_supersedes", "store")

    def _plain_clone(self):
        """A plain ThesisKeeper carrying this keeper's
        STORED fields, or None when already plain.  A
        subclass property flipping/ignoring ``active``
        lost the thesis it had just created and restored
        into nothing while claiming success (judge7a
        stored-vs-claimed): public methods delegate to
        the clone and absorb its stored fields back."""
        if type(self) is ThesisKeeper:
            return None
        clone = ThesisKeeper()
        stored = vars(self)
        for name in self._KEEPER_FIELDS:
            if name in stored:
                vars(clone)[name] = stored[name]
        return clone

    def _absorb(self, clone) -> None:
        for name in self._KEEPER_FIELDS:
            if name in vars(clone):
                vars(self)[name] = vars(clone)[name]

    # -- persistence (WS4 residual #1) --------------------------

    @_pinned16
    def snapshot(self) -> dict:
        """The keeper's complete state as plain data: the id
        sequence, the live thesis (version, weakened state,
        children, revision chain, standing read), the closed
        history, and the orphan set + close record the order
        boundary recognises.  Everything gate_check, child_link
        and status can answer is derivable from this alone."""
        clone = self._plain_clone()
        if clone is not None:
            return clone.snapshot()
        return {
            "kind": STATE_KIND,
            "version": STATE_VERSION,
            "seq": self._seq,
            "active": copy.deepcopy(self.active),
            "history": copy.deepcopy(self.history),
            "last_emit": self._last_emit,
            "range_challenges": self._range_challenges,
            "last_orphans": copy.deepcopy(self._last_orphans),
            "orphan_close": copy.deepcopy(self._orphan_close),
            "pending_supersedes": self._pending_supersedes,
        }

    @staticmethod
    def _validate_state(state: dict) -> None:
        """Refuse a snapshot that cannot reconstruct the keeper
        EXACTLY.  Every check names its gap — a torn, partial
        or FORGED state (direction flipped against its
        scenario, NaN timestamps, junk children/plan, peak_p
        of 5) is a loud ThesisStateError, never a silent
        keeper trading on invented records."""

        def gap(msg: str) -> None:
            raise ThesisStateError(f"thesis state invalid: {msg}")

        if not isinstance(state, dict):
            gap("state is not a record")
        # Whitelist (judge9a): extra keys at every level
        # restored and journaled verbatim — a secret-shaped
        # key on the thesis/child/plan rode every event
        # deepcopy.  The keeper writes exactly these keys.
        if set(state) - {*STATE_KEYS, "kind", "version",
                         "saved_ts"}:
            gap("state carries keys the keeper never writes")
        if state.get("kind") is not None \
                and state.get("kind") != STATE_KIND:
            gap("state kind is not the keeper state kind")
        if state.get("version") is not None \
                and state.get("version") != STATE_VERSION:
            gap("state version is not the keeper state version")
        seq = state.get("seq")
        if type(seq) is not int or _count(seq) is None:
            gap("'seq' is not a bounded count")

        def check_child(child, parent_id, parent_dir, where,
                        lo=None, hi=None, max_version=None):
            if not isinstance(child, dict):
                gap(f"{where} is not a record")
            if set(child) != {"playbook", "direction", "entry",
                              "stop", "targets",
                              "registered_ts", "thesis_id",
                              "thesis_version"}:
                gap(f"{where} carries keys the keeper "
                    "never writes")
            if type(child.get("direction")) is not int:
                gap(f"{where} direction is unreadable")
            if child.get("thesis_id") != parent_id:
                gap(f"{where} does not carry its parent link")
            if not _name(child.get("playbook")) \
                    or _name(child.get("playbook")) \
                    != child.get("playbook"):
                # Respelled/padded child identity restored
                # as a duplicate the gate could not match
                # honestly (judge7a).
                gap(f"{where} playbook is unreadable")
            if _direction(child.get("direction")) != parent_dir \
                    or parent_dir == 0:
                gap(f"{where} direction disagrees with its thesis")
            if _candidate_geometry(child) is None:
                gap(f"{where} geometry is unreadable")
            _reg = _epoch(child.get("registered_ts"))
            if _reg is None or (lo is not None and _reg < lo) \
                    or (hi is not None and _reg > hi):
                gap(f"{where} registered_ts is unreadable")
            _tv = child.get("thesis_version")
            if _tv is not None and (type(_tv) is not int
                                    or _count(_tv) is None
                                    or _tv < 1
                                    or (max_version is not None
                                        and _tv > max_version)):
                gap(f"{where} thesis_version is unreadable")
            if child.get("orphaned_ts") is not None \
                    or child.get("orphan_status") is not None:
                # Stored children are never orphan-marked;
                # that stamp lives on the journal event copy
                # (judge8a active child carrying it).
                gap(f"{where} carries orphan markers")

        def check_thesis(t, where, statuses):
            if not isinstance(t, dict):
                gap(f"{where} is not a thesis record")
            if set(t) - {"id", "created_ts", "updated_ts",
                         "scenario", "direction",
                         "against_direction", "winner_p",
                         "invalidation", "plan", "status",
                         "version", "state", "supersedes",
                         "revisions", "children", "peak_p",
                         "standing_p", "standing",
                         "closed_ts", "close_reason", "age_h",
                         "range_challenges", "conviction",
                         "conviction_prior",
                         "conviction_log_odds",
                         "conviction_cycles",
                         "conviction_detail",
                         "conviction_weights"}:
                gap(f"{where} carries keys the keeper "
                    "never writes")
            for key in ("id", "created_ts", "updated_ts",
                        "scenario", "direction", "status",
                        "version", "state", "invalidation",
                        "plan", "children", "revisions",
                        "standing", "against_direction",
                        "winner_p", "peak_p", "standing_p",
                        "supersedes"):
                if key not in t:
                    gap(f"{where} missing '{key}'")
            tid = t.get("id")
            _digits = tid[7:] if isinstance(tid, str) \
                and tid.startswith("thesis-") else ""
            if not _digits.isdigit() or len(_digits) > 7 \
                    or _count(int(_digits)) is None \
                    or int(_digits) < 1 \
                    or str(int(_digits)) != _digits:
                # "thesis-001" is a second identity for
                # thesis-1 (judge7a leading-zero lineage).
                gap(f"{where} id is unreadable")
            if t.get("status") not in statuses:
                gap(f"{where} status is unreadable")
            scenario = t.get("scenario")
            if scenario not in DIRECTIONAL:
                gap(f"{where} scenario is unreadable")
            direction = t.get("direction")
            expect = {"bullish": (1,), "bearish": (-1,),
                      "continuation": (1, -1), "reversal": (1, -1)}
            if type(direction) is not int \
                    or direction not in expect[scenario]:
                gap(f"{where} direction disagrees "
                    "with scenario")
            created, updated = (_epoch(t.get("created_ts")),
                                _epoch(t.get("updated_ts")))
            if created is None or updated is None or updated < created:
                gap(f"{where} timestamps are unreadable")
            # An active thesis carrying a close stamp, or a
            # closed thesis whose close precedes its last
            # update, is a forged lifecycle (judge5c).
            _closed_ts = _epoch(t.get("closed_ts"))
            if t.get("status") == "active":
                if t.get("closed_ts") is not None \
                        or t.get("close_reason") is not None:
                    gap(f"{where} active thesis carries "
                        "closed_ts")
                _bound = updated
            else:
                if _closed_ts is None or _closed_ts < updated:
                    gap(f"{where} closed_ts is unreadable")
                _reason = t.get("close_reason")
                if not isinstance(_reason, str) \
                        or not _reason.strip() \
                        or len(_reason) > 2000 \
                        or _redact_secrets(_reason) != _reason:
                    gap(f"{where} close_reason is unreadable")
                _bound = _closed_ts
            if t.get("state") not in ("intact", "weakened"):
                gap(f"{where} state is unreadable")
            if type(t.get("version")) is not int \
                    or _count(t.get("version")) is None \
                    or t["version"] < 1:
                gap(f"{where} version is unreadable")
            for key in ("winner_p", "peak_p", "standing_p"):
                # The keeper always writes these (judge10a):
                # a None winner_p restored and read as 0.0
                # at the switch boundary, a partial thesis
                # no cycle wrote.
                if _prob(t.get(key)) is None:
                    gap(f"{where} {key} is not a probability")
            if t.get("conviction") is not None \
                    and _prob(t.get("conviction")) is None:
                gap(f"{where} conviction is not a probability")
            # Scenario probabilities assess_market can
            # actually reach (priors + funding caps in this
            # module) top out near 0.77: a restored 0.99
            # winner/peak is a thesis no assessment wrote
            # (judge8a).
            for key in ("winner_p", "peak_p", "standing_p"):
                if t.get(key) is not None \
                        and _prob(t.get(key)) > 0.80:
                    gap(f"{where} {key} is unreachable")
            conds = t.get("invalidation")
            if not isinstance(conds, list) or not conds \
                    or len(conds) > 16 or any(
                    not isinstance(c, dict)
                    or set(c) != {"text", "trigger"}
                    or not isinstance(c.get("text"), str)
                    or c.get("trigger") not in _TRIGGERS
                    for c in conds):
                gap(f"{where} invalidation is unreadable")
            _exp_inv = {(c["text"], c["trigger"]) for c in
                        _invalidation_for(scenario, direction)}
            if {(c["text"], c["trigger"]) for c in conds} \
                    != _exp_inv:
                gap(f"{where} invalidation mismatches scenario")
            plan = t.get("plan")
            if isinstance(plan, dict) and set(plan) != {
                    "direction", "entry_conditions",
                    "invalidation", "entry",
                    "invalidation_price", "target",
                    "execution_method", "management_horizon",
                    "playbook", "basis"}:
                gap(f"{where} plan carries keys the keeper "
                    "never writes")
            if not isinstance(plan, dict) \
                    or _direction(plan.get("direction")) != direction:
                gap(f"{where} plan is unreadable")
            for key in ("entry", "invalidation_price", "target"):
                if plan.get(key) is not None \
                        and _price(plan.get(key)) is None:
                    gap(f"{where} plan {key} is not a price")
            # The plan's own vocabulary/shape (intel5c forged
            # restore: sub-tick invalidation, 1e15 target and
            # a dict playbook all restored as a live plan).
            if not isinstance(plan.get("playbook"), str) \
                    or _name(plan.get("playbook")) \
                    != plan.get("playbook"):
                gap(f"{where} plan playbook is unreadable")
            if plan.get("execution_method") not in (
                    "per playbook intent", "market", "limit"):
                gap(f"{where} plan execution_method is unreadable")
            if plan.get("management_horizon") not in (
                    "standard_v1", "ladder_v1"):
                gap(f"{where} plan management_horizon is unreadable")
            for key in ("entry_conditions", "invalidation"):
                vals = plan.get(key)
                if not isinstance(vals, list) or len(vals) > 16 \
                        or any(not isinstance(v, str)
                               or not v.strip() or len(v) > 512
                               for v in vals):
                    gap(f"{where} plan {key} is unreadable")
            if not isinstance(plan.get("basis"), str) \
                    or not plan["basis"].strip() \
                    or len(plan["basis"]) > 1024:
                gap(f"{where} plan basis is unreadable")
            # The plan is canonical or it is forged
            # (judge7a): entry conditions / invalidation
            # are the scenario's own, basis names its
            # seeding, and a scenario-only plan carries no
            # playbook/method/ladder it never seeded.
            if plan.get("entry_conditions") != \
                    _ENTRY_CONDITIONS.get(scenario):
                gap(f"{where} plan entry_conditions forged")
            if plan.get("invalidation") != [
                    c["text"] for c in
                    _invalidation_for(scenario, direction)]:
                gap(f"{where} plan invalidation forged")
            if plan.get("entry") is not None:
                if plan["basis"] != (
                        "aligned candidate "
                        f"{plan.get('playbook') or 'unnamed'}"):
                    gap(f"{where} plan basis forged")
                _horizon = "ladder_v1" \
                    if _child_identity(plan.get("playbook")) \
                    == _child_identity("qm_m5") \
                    else "standard_v1"
                if plan.get("management_horizon") != _horizon:
                    gap(f"{where} plan horizon forged")
            elif plan.get("playbook") != "" \
                    or plan.get("execution_method") \
                    != "per playbook intent" \
                    or plan.get("management_horizon") \
                    != "standard_v1" \
                    or plan["basis"] != (
                        "scenario only — no aligned "
                        "candidate this cycle"):
                gap(f"{where} scenario-only plan forged")
            if plan.get("entry") is not None:
                stop = plan.get("invalidation_price")
                if stop is None or (plan["entry"] - stop) \
                        * direction <= 0:
                    gap(f"{where} plan stop is on the wrong side")
                _dist = abs(plan["entry"] - stop)
                if _dist < 0.0001 * plan["entry"] \
                        or _dist > plan["entry"]:
                    gap(f"{where} plan stop distance is degenerate")
                if plan.get("target") is not None and (
                        (plan["target"] - plan["entry"])
                        * direction <= 0
                        or abs(plan["target"] - plan["entry"])
                        < 1e-6 * plan["entry"]
                        or abs(plan["target"] - plan["entry"])
                        > plan["entry"]):
                    gap(f"{where} plan target is behind entry")
            elif plan.get("invalidation_price") is not None \
                    or plan.get("target") is not None:
                gap(f"{where} plan prices without an entry")
            children = t.get("children")
            if not isinstance(children, list) or len(children) > 10000:
                gap(f"{where} 'children' is not a bounded list")
            _child_keys = set()
            for i, child in enumerate(children):
                check_child(child, tid, direction,
                            f"{where} child #{i}",
                            lo=created,
                            hi=(_bound if t.get("status")
                                != "active" else None),
                            max_version=t["version"])
                _ck = (_child_identity(child.get("playbook")),
                       child.get("direction"),
                       child.get("entry"), child.get("stop"))
                if _ck in _child_keys:
                    gap(f"{where} duplicate child #{i}")
                _child_keys.add(_ck)
            # Plan/child scale coherence (judge11b): a
            # foreign-scale plan (EURUSD 1.085) beside gold
            # children at 4000 restored as a live thesis
            # whose invalidation price was another market.
            _entries = [_price(c.get("entry"))
                        for c in children
                        if isinstance(c, dict)]
            _plan_entry = _price(plan.get("entry"))
            if _plan_entry is not None:
                _entries.append(_plan_entry)
            _entries = [e for e in _entries if e]
            if _entries and max(_entries) / min(_entries) > 5.0:
                gap(f"{where} plan/child price scale incoherent")
            revisions = t.get("revisions")
            if not isinstance(revisions, list) \
                    or len(revisions) > 10000 or any(
                    not isinstance(r, dict)
                    or r.get("kind") not in ("weakened",
                                             "recovered")
                    or _epoch(r.get("ts")) is None
                    or _count(r.get("version")) is None
                    for r in revisions):
                gap(f"{where} 'revisions' is not a list of records")
            for r in revisions:
                if type(r.get("version")) is not int:
                    gap(f"{where} revision version unreadable")
                if r["kind"] == "weakened":
                    _ev = r.get("evidence")
                    # Exact evidence shape (judge10a): junk
                    # values under allowed keys (winner a
                    # secret string, p_before 99, inputs a
                    # secret record) restored and journaled.
                    if set(r) != {"version", "ts", "kind",
                                  "evidence"} \
                            or not isinstance(_ev, dict) \
                            or set(_ev) != {
                                "p_before", "p_after", "peak_p",
                                "scenarios_before",
                                "scenarios_after", "winner",
                                "winner_p", "margin", "inputs",
                                "facts",
                                "analytical_confidence",
                                "evidence_quality"} \
                            or any(_prob(_ev.get(k)) is None
                                   for k in (
                                       "p_before", "p_after",
                                       "peak_p", "winner_p",
                                       "margin",
                                       "analytical_confidence",
                                       "evidence_quality")) \
                            or _ev.get("winner") not in SCENARIOS \
                            or any(
                                not isinstance(_ev.get(k), dict)
                                or set(_ev.get(k)) != set(SCENARIOS)
                                or any(_prob(v) is None
                                       for v in
                                       _ev[k].values())
                                for k in ("scenarios_before",
                                          "scenarios_after")):
                        gap(f"{where} revision evidence "
                            "unreadable")
                    _inputs = _ev.get("inputs")
                    if not isinstance(_inputs, dict) \
                            or set(_inputs) != {
                                "regime", "posture", "day_type",
                                "adr_pct", "adr_state", "smt",
                                "flow"} \
                            or any(
                                _inputs.get(k) is not None
                                and _word(_inputs.get(k), 256)
                                != _inputs.get(k)
                                for k in ("regime", "posture",
                                          "day_type",
                                          "adr_state", "smt")) \
                            or not isinstance(
                                _inputs.get("flow"), dict) \
                            or set(_inputs["flow"]) != {
                                "evaluated_long",
                                "evaluated_short",
                                "qualified_long",
                                "qualified_short"} \
                            or any(_count(v) is None
                                   for v in
                                   _inputs["flow"].values()):
                        gap(f"{where} revision inputs "
                            "unreadable")
                    _facts = _ev.get("facts")
                    if _facts is not None and (
                            not isinstance(_facts, list)
                            or len(_facts) > 16 or any(
                                not isinstance(f, str)
                                or len(f) > 512
                                or _redact_secrets(f) != f
                                for f in _facts)):
                        gap(f"{where} revision facts unreadable")
                elif set(r) != {"version", "ts", "kind",
                                "p_after", "peak_p"} \
                        or _prob(r.get("p_after")) is None \
                        or _prob(r.get("peak_p")) is None:
                    gap(f"{where} revision carries keys the "
                        "keeper never writes")
            _rev_keys = [(r["version"], float(r["ts"]), r["kind"])
                         for r in revisions]
            if len(_rev_keys) != len(set(_rev_keys)):
                gap(f"{where} duplicate revision")
            _rev_ts = [float(r["ts"]) for r in revisions]
            if any(ts < created or ts > _bound
                   for ts in _rev_ts) \
                    or _rev_ts != sorted(_rev_ts) \
                    or any(r["version"] < 1
                           or r["version"] > t["version"]
                           for r in revisions):
                gap(f"{where} revisions contradict the "
                    "thesis lifecycle")
            # Version is 1 + weakened revisions, and state
            # is the last revision's kind (judge7a: version
            # 999 / weakened with no revision restored).
            _weakened = sum(1 for r in revisions
                            if r["kind"] == "weakened")
            if t["version"] != 1 + _weakened:
                gap(f"{where} version contradicts revisions")
            _expect_state = "weakened" if revisions and \
                revisions[-1]["kind"] == "weakened" \
                else "intact"
            if t.get("state") != _expect_state:
                gap(f"{where} state contradicts revisions")
            standing = t.get("standing")
            if not isinstance(standing, dict):
                gap(f"{where} 'standing' is not a record")
            if set(standing) != {"scenarios", "winner",
                                 "margin", "regime"}:
                gap(f"{where} standing carries keys the "
                    "keeper never writes")
            scen = standing.get("scenarios")
            # Standing is always the full snapshot the
            # keeper wrote (judge10a): None scenarios /
            # winner / margin restored a before-picture no
            # cycle recorded.
            if not isinstance(scen, dict) or any(
                    k not in SCENARIOS or _prob(v) is None
                    for k, v in scen.items()):
                gap(f"{where} standing scenarios are unreadable")
            if isinstance(scen, dict) and scen \
                    and len(scen) != len(SCENARIOS):
                # A partial standing distribution quoted a
                # forged before-picture (judge7a).
                gap(f"{where} standing scenarios partial")
            if isinstance(scen, dict) and scen and (
                    len(scen) == len(SCENARIOS)
                    and abs(sum(scen.values()) - 1.0) > 0.01):
                gap(f"{where} standing scenarios do not sum")
            if isinstance(scen, dict) and any(
                    _prob(v) is not None and _prob(v) > 0.80
                    for v in scen.values()):
                gap(f"{where} standing scenario unreachable")
            if standing.get("winner") not in SCENARIOS:
                gap(f"{where} standing winner is unreadable")
            if _prob(standing.get("margin")) is None:
                gap(f"{where} standing margin is unreadable")
            if standing.get("regime") is not None and \
                    _word(standing.get("regime"), 256) \
                    != standing.get("regime"):
                # Canonical or forged (judge10a): a
                # secret-shaped standing regime restored
                # and journaled verbatim on every event.
                gap(f"{where} standing regime is unreadable")
            if isinstance(scen, dict) \
                    and len(scen) == len(SCENARIOS):
                _ranked = sorted(scen.values(), reverse=True)
                _winner = standing.get("winner")
                if _winner is not None and scen[_winner] \
                        < _ranked[0] - 0.002:
                    gap(f"{where} standing winner contradicts "
                        "standing scenarios")
                _margin = _prob(standing.get("margin"))
                if _margin is not None and abs(
                        _margin - (_ranked[0] - _ranked[1])) \
                        > 0.002:
                    gap(f"{where} standing margin contradicts "
                        "standing scenarios")
            _peak, _stand_p = (_prob(t.get("peak_p")),
                               _prob(t.get("standing_p")))
            if _peak is not None and _stand_p is not None \
                    and _peak < _stand_p - 0.002:
                gap(f"{where} peak_p below standing_p")
            _winner_p = _prob(t.get("winner_p"))
            if _winner_p is not None and _peak is not None \
                    and _winner_p > _peak + 0.002:
                # winner_p is the scenario p of a cycle the
                # peak already absorbed; above peak it blocks
                # every decisive rival (judge9a).
                gap(f"{where} winner_p above peak_p")
            if standing.get("winner") == scenario \
                    and _winner_p is not None \
                    and _stand_p is not None and abs(
                        _winner_p - _stand_p) > 0.002:
                gap(f"{where} winner_p disagrees with "
                    "standing_p")
            if isinstance(scen, dict) \
                    and scenario in scen \
                    and _stand_p is not None and abs(
                        scen[scenario] - _stand_p) > 0.002:
                gap(f"{where} standing_p disagrees with "
                    "standing scenarios")
            _sup = t.get("supersedes")
            if _sup is not None and not (
                    isinstance(_sup, str)
                    and _sup.startswith("thesis-")
                    and _sup[7:].isdigit()
                    and str(int(_sup[7:])) == _sup[7:]):
                gap(f"{where} supersedes is unreadable")
            if _sup is not None and _sup == tid:
                gap(f"{where} supersedes itself")
            _against = t.get("against_direction")
            _exp_against = -direction if scenario == "reversal" \
                else 0
            if isinstance(_against, bool) \
                    or _against != _exp_against:
                gap(f"{where} against_direction disagrees")
            # Conviction state in the shape the keeper
            # writes it (judge8a): prior inside the validity
            # organ's [0.05, 0.95] clamp, log-odds inside its
            # ±3 cap (50 restored as near-immortal), and the
            # recorded conviction the sigmoid of the recorded
            # log-odds.
            _prior = _prob(t.get("conviction_prior"))
            if t.get("conviction_prior") is not None and (
                    _prior is None
                    or not 0.05 <= _prior <= 0.95):
                gap(f"{where} conviction_prior unreadable")
            _lo = t.get("conviction_log_odds")
            if _lo is not None and (_fin(_lo) is None
                                    or abs(_fin(_lo)) > 3.0):
                gap(f"{where} conviction_log_odds unreadable")
            _conv = _prob(t.get("conviction"))
            if _conv is not None and _fin(_lo) is not None \
                    and abs(_conv - 1.0 / (
                        1.0 + math.exp(-_fin(_lo)))) > 0.0011:
                gap(f"{where} conviction contradicts log-odds")
            if t.get("conviction_cycles") is not None and \
                    _count(t.get("conviction_cycles")) is None:
                gap(f"{where} conviction_cycles unreadable")
            _age = t.get("age_h")
            if _age is not None and (
                    _fin(_age) is None or _fin(_age) < 0
                    or _fin(_age) > max(
                        0.0, (_bound - created) / 3600.0) + 0.01):
                gap(f"{where} age_h is unreadable")
            _rc = t.get("range_challenges")
            if _rc is not None and (type(_rc) is not int
                                    or _count(_rc) is None):
                gap(f"{where} range_challenges unreadable")
            _conv_keys = ("conviction", "conviction_prior",
                          "conviction_log_odds",
                          "conviction_cycles",
                          "conviction_detail")
            _conv_present = [k for k in _conv_keys
                             if t.get(k) is not None]
            if _conv_present and len(_conv_present) != len(
                    _conv_keys):
                # Rejudgment writes the whole conviction
                # state or none of it (judge9a partial state
                # restored a conviction with no log-odds).
                gap(f"{where} conviction state partial")
            _detail = t.get("conviction_detail")
            if _detail is not None and (
                    not isinstance(_detail, str)
                    or len(_detail) > 500
                    or _redact_secrets(_detail) != _detail):
                gap(f"{where} conviction_detail unreadable")
            if t.get("conviction_cycles") is not None and \
                    type(t.get("conviction_cycles")) is not int:
                gap(f"{where} conviction_cycles unreadable")
            _cw = t.get("conviction_weights")
            if _cw is not None:
                _weights = _cw.get("weights") \
                    if isinstance(_cw, dict) else None
                if not isinstance(_cw, dict) \
                        or set(_cw) != {"weights", "outcomes"} \
                        or not isinstance(_weights, dict) \
                        or set(_weights) != {
                            "scenario_probability",
                            "winner_agreement",
                            "range_challenges", "age"} \
                        or any(
                        _fin(v) is None
                        or not 0.0 <= _fin(v) <= 4.0
                        or (k == "age" and _fin(v) != 0.0)
                        for k, v in _weights.items()):
                    # Age weight is 0.0, never a clock expiry
                    # in weight dress (owner 2026-12-12).
                    gap(f"{where} conviction_weights unreadable")
                if isinstance(_cw, dict) and _count(
                        _cw.get("outcomes")) is None:
                    gap(f"{where} conviction outcomes unreadable")
            return tid

        active = state.get("active")
        ids: list = []
        if active is not None:
            ids.append(check_thesis(
                active, "active thesis", ("active",)))
        history = state.get("history")
        if not isinstance(history, list) or len(history) > 100000:
            gap("'history' is not a bounded list")
        for i, thesis in enumerate(history):
            ids.append(check_thesis(
                thesis, f"history thesis #{i}",
                CLOSED_THESIS_STATUSES))
            _closed = _epoch(thesis.get("closed_ts"))
            if _closed is None or _closed < _epoch(
                    thesis.get("created_ts")):
                gap(f"history thesis #{i} closed_ts is unreadable")
        if len(ids) != len(set(ids)):
            gap("duplicate thesis ids")
        # Lineage pointers name a CLOSED predecessor in this
        # snapshot: a dangling supersedes/pending pointer is
        # forged lineage (judge5c).
        _history_ids = {t.get("id") for t in history}
        _all_theses = ([active] if active is not None else []) \
            + list(history)
        for _t in _all_theses:
            if _t.get("supersedes") is not None \
                    and _t["supersedes"] not in _history_ids:
                gap("supersedes names no closed thesis")
        _pending = state.get("pending_supersedes")
        if _pending is not None \
                and _pending not in _history_ids:
            gap("'pending_supersedes' names no closed thesis")
        # judge6a: a pending supersedes beside a live thesis,
        # history closing out of order, a successor created
        # before its predecessor closed, or timestamps after
        # the snapshot was saved are forged lineage/time.
        if _pending is not None and active is not None:
            gap("'pending_supersedes' beside a live thesis")
        _closed_seq = [_epoch(t.get("closed_ts"))
                       for t in history]
        if _closed_seq != sorted(_closed_seq):
            gap("history closes out of order")
        if active is not None and _closed_seq and _epoch(
                active.get("created_ts")) < max(_closed_seq):
            gap("active thesis predates predecessor close")
        _saved = state.get("saved_ts")
        if _saved is not None:
            if _epoch(_saved) is None:
                gap("'saved_ts' is not an epoch timestamp")
            _stamps = [_epoch(state.get("last_emit"))]
            for _t in _all_theses:
                _stamps += [_epoch(_t.get("created_ts")),
                            _epoch(_t.get("updated_ts")),
                            _epoch(_t.get("closed_ts"))]
                # Nested stamps too (judge7a: an active
                # child registered after the snapshot was
                # saved restored as registered evidence).
                _stamps += [
                    _epoch(c.get("registered_ts"))
                    for c in _t.get("children") or []
                    if isinstance(c, dict)]
                _stamps += [
                    _epoch(r.get("ts"))
                    for r in _t.get("revisions") or []
                    if isinstance(r, dict)]
            _stamps += [
                _epoch(o.get("registered_ts"))
                for o in state.get("last_orphans") or []
                if isinstance(o, dict)]
            if any(ts is not None and ts > _epoch(_saved) + 300.0
                   for ts in _stamps):
                gap("thesis timestamps after saved_ts")
        # seq is exactly the issued count: every creation
        # increments it and lands in active/history, so a
        # gap is lineage the keeper never wrote (judge9a).
        if int(seq) != len(ids) or (
                ids and int(seq)
                < max(int(i[7:]) for i in ids)):
            gap("'seq' contradicts issued thesis ids")
        if _epoch(state.get("last_emit")) is None:
            gap("'last_emit' is not an epoch timestamp")
        # last_emit stamps a cycle the keeper ran: it never
        # sits after every thesis it could have stamped
        # (judge8a future last_emit suppressing heartbeats),
        # and a keeper with no thesis has emitted nothing.
        _emit_bound = max(
            [_epoch(_t.get("updated_ts")) or 0.0
             for _t in _all_theses]
            + [_epoch(_t.get("closed_ts")) or 0.0
               for _t in _all_theses], default=0.0)
        if _epoch(state.get("last_emit")) > _emit_bound:
            gap("'last_emit' after every thesis")
        _created_bound = max(
            [_epoch(_t.get("created_ts")) or 0.0
             for _t in _all_theses], default=0.0)
        if _epoch(state.get("last_emit")) < _created_bound:
            # Creation stamps last_emit; before it, a
            # heartbeat fires on the first maintained cycle.
            gap("'last_emit' before thesis creation")
        if type(state.get("range_challenges")) is not int \
                or _count(state.get("range_challenges")) is None:
            gap("'range_challenges' is not a count")
        if active is not None and state["range_challenges"] > (
                active.get("range_challenges") or 0):
            # Range reads increment keeper and thesis
            # together; a winner cycle resets only the
            # keeper (judge10a).  Keeper count above the
            # thesis's own is a count no cycle wrote, and
            # it erodes conviction on restore.
            gap("'range_challenges' contradicts active thesis")
        orphans = state.get("last_orphans")
        if not isinstance(orphans, list) or len(orphans) > 10000:
            gap("'last_orphans' is not a bounded list")
        close = state.get("orphan_close")
        if not isinstance(close, dict):
            gap("'orphan_close' is not a record")
        if orphans or close:
            if set(close) != {"thesis_id", "status", "reason",
                              "ts"}:
                gap("orphan_close carries keys the keeper "
                    "never writes")
            _ctid = close.get("thesis_id")
            if not (isinstance(_ctid, str)
                    and _ctid.startswith("thesis-")
                    and _ctid[7:].isdigit()
                    and str(int(_ctid[7:])) == _ctid[7:]):
                gap("orphan_close.thesis_id is unreadable")
            if close.get("status") not in CLOSED_THESIS_STATUSES:
                gap("orphan_close.status is unreadable")
            if _epoch(close.get("ts")) is None:
                gap("orphan_close.ts is unreadable")
            _orphan_dirs = {
                _direction(o.get("direction"))
                for o in orphans if isinstance(o, dict)}
            if len(_orphan_dirs) > 1:
                gap("orphans span multiple directions")
            _parent = next(
                (t for t in history
                 if t.get("id") == close.get("thesis_id")),
                None)
            if _parent is None \
                    or _parent.get("status") \
                    != close.get("status") \
                    or close.get("reason") \
                    != _parent.get("close_reason") \
                    or _epoch(close.get("ts")) != _epoch(
                        _parent.get("closed_ts")):
                gap("orphan_close contradicts history")
            _orphan_keys = set()
            for i, orphan in enumerate(orphans):
                if orphan not in (
                        _parent.get("children") or []):
                    # Orphans are the closed thesis's own
                    # children, copied at close (judge9a:
                    # a forged orphan gated as registered).
                    gap(f"orphan #{i} was never a child of "
                        "the closed thesis")
                check_child(
                    orphan, close.get("thesis_id"),
                    _direction(_parent.get("direction")),
                    f"orphan #{i}",
                    lo=_epoch(_parent.get("created_ts")),
                    hi=_epoch(_parent.get("closed_ts")),
                    max_version=_parent.get("version"))
                _ok = (_child_identity(orphan.get("playbook")),
                       orphan.get("direction"),
                       orphan.get("entry"), orphan.get("stop"))
                if _ok in _orphan_keys:
                    gap(f"duplicate orphan #{i}")
                _orphan_keys.add(_ok)
        pending = state.get("pending_supersedes")
        if pending is not None:
            _pend_parent = next(
                (t for t in history
                 if t.get("id") == pending), None)
            if _pend_parent is None \
                    or _pend_parent.get("status") \
                    != "superseded" \
                    or not history \
                    or history[-1].get("id") != pending:
                gap("'pending_supersedes' lineage unreadable")
        if pending is not None and not (
                isinstance(pending, str)
                and pending.startswith("thesis-")
                and pending[7:].isdigit()
                and str(int(pending[7:])) == pending[7:]):
            gap("'pending_supersedes' is unreadable")

    @_pinned16
    def restore(self, state: dict) -> dict:
        """Rebuild this keeper from a validated snapshot and
        return the restoration summary the runner journals
        (what was restored, per-thesis status).  An invalidated
        thesis restores as HISTORY — it can never come back as
        the active thesis — and the orphan set restores with
        it, so the order boundary keeps journaling its children
        as evidence inside the window."""
        clone = self._plain_clone()
        if clone is not None:
            summary = clone.restore(state)
            self._absorb(clone)
            return summary
        state = _plain_state(state)
        self._validate_state(state)
        self._seq = int(state["seq"])
        self.active = copy.deepcopy(state["active"])
        self.history = copy.deepcopy(state["history"])
        self._last_emit = float(state["last_emit"])
        self._range_challenges = int(state["range_challenges"])
        self._last_orphans = copy.deepcopy(state["last_orphans"])
        self._orphan_close = copy.deepcopy(state["orphan_close"])
        self._pending_supersedes = state["pending_supersedes"]
        active = self.active
        theses = [{"id": t.get("id"), "status": t.get("status")}
                  for t in self.history]
        if active is not None:
            theses.append({"id": active.get("id"),
                           "status": "active"})
        return {
            "seq": self._seq,
            "active_thesis": (
                {"id": active.get("id"),
                 "scenario": active.get("scenario"),
                 "direction": active.get("direction"),
                 "state": active.get("state"),
                 "version": active.get("version"),
                 "children": len(active.get("children") or [])}
                if active is not None else None),
            "closed_total": len(self.history),
            "theses": theses,
            "orphan_thesis_id":
                self._orphan_close.get("thesis_id"),
            "orphan_close_status":
                self._orphan_close.get("status"),
            "orphans_recognized": len(self._last_orphans),
            "state_saved_ts": state.get("saved_ts"),
        }

    def _persist(self) -> None:
        """Write the state as it happens (never a shutdown
        flush): a crash between two mutations loses at most
        the mutation in flight, and the journal holds that
        mutation's events regardless."""
        if self.store is not None:
            # The store is write-only (judge10a): a save
            # callback mutating the keeper rewrote the
            # live thesis (id/scenario/direction) after
            # its creation event journaled.  Restore the
            # exact pre-save fields whatever it did.
            _saved = {
                name: copy.deepcopy(vars(self).get(name))
                for name in self._KEEPER_FIELDS
                if name != "store"}
            try:
                self.store.save(self.snapshot())
            finally:
                for _name, _value in _saved.items():
                    vars(self)[_name] = _value

    def _new_thesis(self, assessment: dict, ts: float,
                    candidate: dict | None,
                    playbook: str) -> dict:
        self._seq += 1
        winner = assessment["winner"]
        thesis = {
            "id": f"thesis-{self._seq}",
            "created_ts": ts,
            "updated_ts": ts,
            "scenario": winner,
            "direction": int(assessment.get("direction") or 0),
            "against_direction": (
                -int(assessment.get("direction") or 0)
                if winner == "reversal" else 0),
            "winner_p": assessment.get("winner_p"),
            "invalidation": copy.deepcopy(
                assessment.get("invalidation") or []),
            "plan": build_plan(assessment=assessment,
                               candidate=candidate,
                               playbook=playbook),
            "status": "active",
            # Revision lineage (2026-11-04): a thesis is a chain
            # of versions; ``revisions`` is its own history, and
            # ``supersedes`` points at the thesis this one
            # replaced (None for a fresh line).
            "version": 1,
            "state": "intact",
            "supersedes": None,
            "revisions": [],
            "children": [],
            "peak_p": float(assessment.get("winner_p") or 0.0),
            "standing_p": float(assessment.get("winner_p")
                                or 0.0),
            "standing": _standing_snapshot(assessment),
        }
        return thesis

    def _close(self, status: str, ts: float, reason: str,
               evidence: dict | None = None) -> dict:
        thesis = self.active or {}
        thesis["status"] = status
        thesis["closed_ts"] = ts
        thesis["close_reason"] = reason
        self.history.append(thesis)
        self.active = None
        self._range_challenges = 0
        # The closed thesis's children become the recognisable
        # orphans at the order boundary (latest close only — a
        # newer close replaces the set).
        # Deep copy: a shallow dict(c) shared the targets
        # list with the history child — mutating an orphan
        # rewrote history (intel5c aliasing).
        self._last_orphans = copy.deepcopy(
            thesis.get("children") or [])
        self._orphan_close = {
            "thesis_id": thesis.get("id"), "status": status,
            "reason": reason, "ts": ts}
        event = {"event": f"thesis_{status}", "ts": ts,
                 "thesis_id": thesis.get("id"),
                 "scenario": thesis.get("scenario"),
                 "direction": thesis.get("direction"),
                 "version": thesis.get("version"),
                 "reason": reason,
                 "thesis": copy.deepcopy(thesis)}
        if evidence is not None:
            event["evidence"] = copy.deepcopy(evidence)
        return event

    def _orphan_event(self, events: list[dict], close_event: dict,
                      ts: float) -> None:
        """Journal the closed thesis's unfilled children as
        orphaned — they lose their parent here, on the record,
        never by silence.  (Shadow children are never filled by
        construction; the order boundary journals a mid-flight
        one's orphan state as evidence — see gate_check,
        survey 4.3.)"""
        thesis = close_event.get("thesis") or {}
        children = thesis.get("children") or []
        if not children:
            return
        for child in children:
            child["orphaned_ts"] = ts
            child["orphan_status"] = thesis.get("status")
        events.append({
            "event": "thesis_orphaned", "ts": ts,
            "thesis_id": thesis.get("id"),
            "version": thesis.get("version"),
            "scenario": thesis.get("scenario"),
            "direction": thesis.get("direction"),
            "close_status": thesis.get("status"),
            "reason": thesis.get("close_reason"),
            "children": copy.deepcopy(children),
            "count": len(children)})

    def _close_evidence(self, assessment: dict,
                        fired: list[str] | None = None,
                        price: float | None = None) -> dict:
        """The exact evidence a terminal revision carries:
        scenario probabilities before (the thesis's standing
        read) and after (the fresh assessment), plus the
        triggering facts when the close is an invalidation."""
        thesis = self.active or {}
        evidence = {
            "scenarios_before": (thesis.get("standing") or {})
            .get("scenarios"),
            "scenarios_after": _scenario_probs(assessment),
            "winner": assessment.get("winner"),
            "winner_p": assessment.get("winner_p"),
            "margin": assessment.get("margin"),
            "inputs": copy.deepcopy(assessment.get("inputs")),
        }
        if fired:
            evidence["triggers_fired"] = list(fired)
        if price is not None:
            evidence["price"] = price
            evidence["invalidation_price"] = (
                (thesis.get("plan") or {})
                .get("invalidation_price"))
        return evidence

    def _price_fact(self, price: float | None) -> str | None:
        """The thesis's own stated invalidation price, evaluated
        as data: for a short thesis, price at/above the level
        breaks the premise; for a long, at/below.  No plan price
        (scenario-only thesis) -> no price term, exactly as
        before."""
        active = _plain_state(self.active)
        if not isinstance(active, dict):
            return None
        plan = active.get("plan")
        plan = plan if isinstance(plan, dict) else {}
        # Finite positive bounded price AND level only: inf,
        # -1, 0, "4200", True and 10**400 all invalidated (or
        # crashed) a live thesis as a "price fact".
        px, lv = _price(price), _price(plan.get("invalidation_price"))
        direction = _direction(active.get("direction"))
        if px is None or lv is None or direction == 0:
            return None
        # Foreign-scale price beside the gold level is not
        # a cross (judge11b: EURUSD 1.07 invalidated a long
        # gold thesis at 3990, BTC 65000 a short).  A gold
        # move inside a 5x band still crosses honestly.
        if not 0.2 <= px / lv <= 5.0:
            return None
        if (direction < 0 and px >= lv) \
                or (direction > 0 and px <= lv):
            return (f"price {px:.2f} crossed the thesis "
                    f"invalidation price {lv:.2f} "
                    f"(plan: {_word(plan.get('basis')) or 'scenario'})")
        return None

    def _register_child(self, candidate: dict | None,
                        playbook: str, ts: float) -> tuple:
        """Adopt an aligned candidate as a child of the live
        thesis.  Returns (child, is_new); a re-emission of the
        same setup refreshes its registration silently.  A
        counter-thesis or directionless candidate is never a
        child (weighed by the desk, not parented)."""
        if isinstance(self.active, dict):
            self.active = _plain_state(self.active)
        candidate = _plain_state(candidate)
        if isinstance(candidate, dict):
            candidate = _unwrap_candidate(candidate)
        if not _active_ok(self.active) \
                or not isinstance(candidate, dict) \
                or _epoch(ts) is None \
                or ts < _epoch(self.active.get("created_ts")):
            # A child cannot predate its thesis (judge5c:
            # adopt_child backdated registration to before
            # the thesis existed).
            return None, False
        direction = _direction(candidate.get("direction"))
        geo = _candidate_geometry(candidate)
        if geo is None or direction == 0 \
                or direction != _direction(
                    self.active.get("direction")):
            return None, False
        name = _name(playbook) or _name(candidate.get("playbook"))
        if not name:
            return None, False
        entry, stop, targets = geo
        children = self.active.get("children")
        if not isinstance(children, list):
            return None, False
        for child in children:
            if isinstance(child, dict) \
                    and _child_identity(child.get("playbook")) \
                    == _child_identity(name) \
                    and _direction(child.get("direction")) == direction \
                    and _price(child.get("entry")) == entry \
                    and _price(child.get("stop")) == stop:
                if _epoch(child.get("registered_ts")) is not None \
                        and ts < child["registered_ts"]:
                    return None, False  # no backdated refresh
                child["registered_ts"] = ts
                return child, False
        child = {"playbook": name, "direction": direction,
                 "entry": entry, "stop": stop,
                 "targets": targets,
                 "registered_ts": ts,
                 "thesis_id": self.active["id"],
                 "thesis_version": self.active["version"]}
        self.active["children"].append(child)
        return child, True

    @_pinned16
    def adopt_child(self, candidate: dict | None, playbook: str,
                    ts: float) -> dict | None:
        """Adopt an aligned candidate as a child of the live
        thesis and return the ``thesis_child_registered`` event
        for a NEW child (None when there is no live thesis, the
        candidate is not a child, or the child was already
        registered).  The update cycle journals the event
        itself; WS3's scan path calls this directly so a
        persisted setup instance can carry its parent link from
        birth — a later cycle re-registration of the same child
        is the silent refresh, exactly as before, so the event
        is journaled exactly once either way."""
        clone = self._plain_clone()
        if clone is not None:
            event = clone.adopt_child(candidate, playbook, ts)
            self._absorb(clone)
            return event
        child, is_new = self._register_child(candidate, playbook,
                                             ts)
        if child is None or not is_new or self.active is None:
            return None
        # Event materialised BEFORE the persist callback
        # (judge9a): a store mutating the keeper during save
        # rewrote the journaled child/thesis id.
        event = {
            "event": "thesis_child_registered", "ts": ts,
            "thesis_id": self.active["id"],
            "version": self.active["version"],
            "scenario": self.active["scenario"],
            "direction": self.active["direction"],
            "child": copy.deepcopy(child)}
        self._persist()
        return event

    @_pinned16
    def child_link(self, *, playbook: str = "", direction: int = 0,
                   entry=None, stop=None) -> dict | None:
        """The parent link for a candidate the live thesis has
        already adopted as a child — the same identity
        ``_register_child`` dedupes on (playbook, direction,
        entry, stop).  Returns {"thesis_id", "thesis_version"}
        or None.  Read-only: this never registers anything."""
        clone = self._plain_clone()
        if clone is not None:
            return clone.child_link(
                playbook=playbook, direction=direction,
                entry=entry, stop=stop)
        active = _plain_state(self.active)
        if not _active_ok(active):
            return None
        name = _name(playbook)
        direction = _direction(direction)
        entry, stop = _price(entry), _price(stop)
        if not name or direction == 0 or entry is None or stop is None:
            return None
        children = active.get("children")
        for child in children if isinstance(children, list) else []:
            if isinstance(child, dict) \
                    and _child_identity(child.get("playbook")) \
                    == _child_identity(name) \
                    and _direction(child.get("direction")) == direction \
                    and _price(child.get("entry")) == entry \
                    and _price(child.get("stop")) == stop:
                return {"thesis_id": active["id"],
                        "thesis_version": active["version"]}
        return None

    def _adopt(self, events: list[dict],
               candidate: dict | None, playbook: str,
               ts: float) -> None:
        """Register the cycle's candidate under the live thesis
        (if any); a NEW child is journaled so the decision trace
        thesis -> child exists on the record."""
        event = self.adopt_child(candidate, playbook, ts)
        if event is not None:
            events.append(event)

    def _rejudge_conviction(self, assessment: dict, winner,
                            margin: float) -> str | None:
        """Validity conviction re-judgment for the live thesis
        (owner 2026-12-12).  Each cycle's assessment is evidence:
        the thesis scenario's own probability vs its prior, who
        won and by how much, range reads accumulating.  Age is
        evidence with value zero.  Returns the collapse detail
        when conviction dies, else None.  The state rides the
        thesis record so a restart resumes the same conviction.
        """
        from .validity import Evidence, EvidenceWeights, ValidityState, rejudge
        thesis = self.active
        if thesis is None:
            return None
        # from_dict: the recorded conviction caps the
        # restored log-odds — a dead thesis record with a
        # flipped log_odds must not resurrect.
        state = ValidityState.from_dict({
            "prior": thesis.get("conviction_prior"),
            "log_odds": thesis.get("conviction_log_odds"),
            "bars_judged": thesis.get("conviction_cycles"),
            "conviction": thesis.get("conviction")})
        probs = _scenario_probs(assessment)
        scenario = thesis["scenario"]
        p_now = float(probs.get(scenario) or 0.0)
        prior_p = float(PRIORS.get(scenario) or 0.2)
        evidence = [
            Evidence(
                "scenario_probability",
                clamp_finite((p_now - prior_p) * 4.0, -1.0, 1.0, 0.0),
                f"{scenario} p={p_now:.3f} vs prior "
                f"{prior_p:.2f}"),
            Evidence(
                "winner_agreement",
                0.7 if winner == scenario else
                -0.45 if winner == "range" else -0.8,
                f"winner {winner} margin {margin:.3f}"),
            Evidence(
                "range_challenges",
                -min(0.6, 0.15 * self._range_challenges),
                f"{self._range_challenges} range reads "
                "accumulated (evidence, not a count kill)"),
            Evidence("age", 0.0,
                     f"thesis age {thesis.get('age_h')}h "
                     "(evidence only)"),
        ]
        weights = EvidenceWeights.from_dict(
            thesis.get("conviction_weights"))
        verdict = rejudge(state, evidence, weights)
        thesis["conviction_prior"] = state.prior
        thesis["conviction_log_odds"] = float(state.log_odds)
        thesis["conviction_cycles"] = state.bars_judged
        thesis["conviction"] = round(verdict.conviction, 4)
        thesis["conviction_detail"] = verdict.detail
        if verdict.alive:
            return None
        return (f"validity conviction collapsed: "
                f"{verdict.kill_detail()} (thesis age "
                f"{thesis.get('age_h')}h — evidence, not the "
                "reason)")

    def _revise_standing(self, assessment: dict, ts: float,
                         events: list[dict],
                         cfg: ThesisConfig | None = None) -> None:
        """Revision bookkeeping for a SURVIVING thesis: track
        its scenario's standing/peak probability; on material
        erosion with structure intact, journal the weakening as
        a new version with the exact evidence.  A recovery to
        within the band of the peak clears the weakened state
        (recorded on the thesis's own revision history)."""
        cfg = cfg if cfg is not None else self.config
        thesis = self.active
        if thesis is None:
            return
        probs = _scenario_probs(assessment)
        scenario = thesis["scenario"]
        p_now = float(probs.get(scenario) or 0.0)
        peak = _prob(thesis.get("peak_p")) or 0.0
        if thesis.get("state") == "intact" \
                and peak - p_now >= cfg.weaken_drop:
            facts = [
                f"{scenario} probability eroded: peak "
                f"{peak:.4f} -> {p_now:.4f} (drop "
                f"{peak - p_now:.4f} >= weaken drop "
                f"{cfg.weaken_drop})"]
            winner = assessment.get("winner")
            if winner != scenario:
                why = next((s.get("why") for s in
                            assessment.get("scenarios") or []
                            if s.get("name") == winner), None)
                facts.append(
                    f"{winner} now leads at "
                    f"p={assessment.get('winner_p')}"
                    + (f" — {why[0]}" if why else ""))
            old_regime = (thesis.get("standing") or {}) \
                .get("regime")
            new_regime = (assessment.get("inputs") or {}) \
                .get("regime")
            if old_regime != new_regime:
                facts.append(f"regime read changed: "
                             f"{old_regime} -> {new_regime}")
            thesis["version"] = (_count(thesis.get("version"))
                                  or 1) + 1
            thesis["state"] = "weakened"
            evidence = {
                "p_before": thesis.get("standing_p"),
                "p_after": p_now, "peak_p": peak,
                "scenarios_before": (thesis.get("standing")
                                     or {}).get("scenarios"),
                "scenarios_after": probs,
                "winner": winner,
                "winner_p": assessment.get("winner_p"),
                "margin": assessment.get("margin"),
                "inputs": copy.deepcopy(
                    assessment.get("inputs")),
                "facts": facts,
                "analytical_confidence":
                    assessment.get("analytical_confidence"),
                "evidence_quality":
                    assessment.get("evidence_quality"),
            }
            thesis["revisions"].append({
                "version": thesis["version"], "ts": ts,
                "kind": "weakened",
                "evidence": copy.deepcopy(evidence)})
            events.append({
                "event": "thesis_weakened", "ts": ts,
                "thesis_id": thesis["id"],
                "version": thesis["version"],
                "supersedes_version": thesis["version"] - 1,
                "scenario": scenario,
                "direction": thesis["direction"],
                "reason": "; ".join(facts),
                "evidence": evidence})
        elif thesis.get("state") == "weakened" \
                and p_now >= peak - cfg.recover_band:
            thesis["state"] = "intact"
            thesis["revisions"].append({
                "version": thesis["version"], "ts": ts,
                "kind": "recovered", "p_after": p_now,
                "peak_p": peak})
        thesis["standing"] = _standing_snapshot(assessment)
        thesis["standing_p"] = p_now
        thesis["peak_p"] = max(peak, p_now)

    @staticmethod
    def _match_child(children: list[dict], playbook: str,
                     direction: int, entry, atr) -> dict | None:
        level = _price(entry)
        if level is None or not isinstance(children, list):
            return None
        # Finite positive bounded ATR only: inf ATR matched
        # ANY entry as a registered child; junk ATR is a
        # zero tolerance (exact level), never a widening.
        atr_f = _price(atr)
        # ATR is a gold move scale: an astronomical ATR makes
        # tolerance match ANY entry.  Cap tolerance at 5% of
        # the level (far beyond any real 0.25-ATR window).
        tol = CHILD_MATCH_ATR_FRACTION * atr_f if atr_f else 0.0
        tol = min(tol, 0.05 * level)
        playbook = _name(playbook)
        if not playbook:
            return None  # identity needs its playbook
        children = _plain_state(children)
        if not isinstance(children, list):
            return None
        for child in children:
            if not isinstance(child, dict) \
                    or _direction(child.get("direction")) != direction:
                continue
            if _child_identity(child.get("playbook")) \
                    != _child_identity(playbook):
                continue
            child_entry = _price(child.get("entry"))
            if child_entry is None:
                continue
            if abs(child_entry - level) <= tol:
                return child
        return None

    @_pinned16
    def gate_check(self, *, playbook: str = "",
                   direction: int = 0, entry=None, atr=None,
                   ts: float | None = None) -> dict:
        """The order boundary's question (demo-active ruling,
        2026-11-04): is this setup a child of the thesis
        lifecycle, and may it flow?

        - ``child``: a registered child of the LIVE thesis, or
          aligned by direction while the thesis stands — flows
          through the shared order path as today.
        - ``orphaned``: registered under a thesis that has since
          closed and still inside the orphan window — journaled
          as evidence at the order boundary (survey 4.3), never
          a refusal.  An orphan match outranks mere alignment
          with a newer thesis: the setup was born under the dead
          thesis, and a new thesis must ADOPT it through a fresh
          registration cycle (rule order below) before it can
          flow as that thesis's child.
        - ``independent``: never parented by a thesis — the
          lifecycle abstains; the desk's own path decides.
        """
        clone = self._plain_clone()
        if clone is not None:
            return clone.gate_check(
                playbook=playbook, direction=direction,
                entry=entry, atr=atr, ts=ts)
        direction = _direction(direction)
        active = _plain_state(self.active)
        # A junk ts (NaN/inf/str/bool) is not "no ts"
        # (judge8a): it claimed registered=True, and a ts
        # before the thesis existed still read as its
        # aligned child.  No ts keeps the old contract.
        _ts = _epoch(ts)
        _ts_ok = ts is None or _ts is not None
        _active_live = _active_ok(active) and (
            _ts is None or _ts >= _epoch(
                active.get("created_ts")))
        if _active_live and direction:
            child = self._match_child(
                active.get("children") or [], playbook,
                direction, entry, atr)
            _reg = _epoch(child.get("registered_ts")) \
                if child is not None else None
            if child is not None and _reg is not None \
                    and _ts_ok and (_ts is None or _reg <= _ts):
                return {"verdict": "child",
                        "thesis_id": active["id"],
                        "version": active.get("version"),
                        "state": active.get("state"),
                        "registered": True,
                        "child": copy.deepcopy(child)}
        close = _plain_state(self._orphan_close)
        close = close if isinstance(close, dict) else {}
        close_ts = _epoch(close.get("ts"))
        orphans = _plain_state(self._last_orphans)
        if direction and close and orphans:
            # No ts = no window proof: orphan recognition
            # never bypasses its window (intel4c).
            if _epoch(ts) is not None \
                    and close_ts is not None \
                    and 0 <= ts - close_ts \
                    <= ORPHAN_WINDOW_SECONDS:
                child = self._match_child(
                    orphans, playbook, direction,
                    entry, atr)
                _reg = _epoch(child.get("registered_ts")) \
                    if child is not None else None
                if child is not None and _reg is not None \
                        and _reg <= ts:
                    return {"verdict": "orphaned",
                            "thesis_id": close.get("thesis_id"),
                            "close_status": close.get("status"),
                            "close_reason": close.get("reason"),
                            "child": copy.deepcopy(child)}
        if _active_live and direction \
                and direction == _direction(
                    active.get("direction")):
            return {"verdict": "child",
                    "thesis_id": active["id"],
                    "version": active["version"],
                    "state": active.get("state"),
                    "registered": False,
                    "child": None}
        return {"verdict": "independent", "thesis_id": None,
                "registered": False, "child": None}

    @_pinned16
    def update(self, assessment: dict, *, ts: float,
               candidate: dict | None = None,
               playbook: str = "",
               price: float | None = None) -> list[dict]:
        """One evaluation cycle (see _update_cycle); the full
        keeper state is persisted after EVERY cycle when a
        store is attached — created, weakened, invalidated and
        maintained are all state changes, and a restart must
        find the latest of them, not the last graceful exit."""
        clone = self._plain_clone()
        if clone is not None:
            events = clone.update(
                assessment, ts=ts, candidate=candidate,
                playbook=playbook, price=price)
            self._absorb(clone)
            return events
        # Stored storage only (judge6a): a lying assessment /
        # candidate dict claimed a winner/geometry its
        # storage contradicted.
        assessment = _snapshot(assessment)
        candidate = _plain_state(_snapshot(candidate))
        if not _valid_assessment(assessment):
            return []  # forged assessment: no mutation at all
        # Canonicalise (judge9a): the validator's rounding
        # tolerance let a stated margin dress across the
        # creation boundary (0.0796 stated 0.0806 created a
        # thesis the honest assessment never funded).  The
        # keeper moves on the assessment recomputed from its
        # stated inputs — honest assessments reproduce
        # themselves exactly.
        _inputs = _dict(assessment.get("inputs"))
        assessment = assess_market(
            context={k: _inputs.get(k) for k in (
                "regime", "posture", "day_type", "adr_pct",
                "adr_state", "smt")},
            flow=_dict(_inputs.get("flow")))
        try:
            # Config from STORED fields, read once: a flipping
            # property validated at 0.08 and created theses
            # at -5 (judge6a TOCTOU).
            _stored_cfg = vars(self.config)
            if not isinstance(_stored_cfg, dict):
                return []
            _defaults = ThesisConfig()
            cfg = ThesisConfig(**{
                name: _stored_cfg.get(
                    name, getattr(_defaults, name))
                for name in _defaults.__dataclass_fields__})
        except (ValueError, AttributeError, TypeError):
            return []  # forged config: keeper does not move
        if self.active is not None:
            self.active = _plain_state(self.active)
        if isinstance(self.history, list):
            self.history = _plain_state(self.history)
        self._last_orphans = _plain_state(self._last_orphans) \
            if isinstance(self._last_orphans, list) else []
        self._orphan_close = _plain_state(self._orphan_close) \
            if isinstance(self._orphan_close, dict) else {}
        ts_f = _epoch(ts)
        if ts_f is None:
            return []
        ts = ts_f
        if self.active is not None \
                and not _active_ok(self.active):
            return []  # forged active: keeper does not move
        if _count(self._seq) is None \
                or _count(self._range_challenges) is None \
                or _epoch(self._last_emit) is None:
            return []
        # Time does not run backwards: a cycle stamped before
        # the live thesis existed cannot close it with
        # closed_ts < created_ts.
        if isinstance(self.active, dict):
            _floor = max(
                _epoch(self.active.get("created_ts")) or 0.0,
                _epoch(self.active.get("updated_ts")) or 0.0)
            if ts < _floor:
                return []
        elif isinstance(self.history, list) and self.history:
            # A successor cannot be created before its
            # predecessor closed (judge5c time travel after
            # a restore with no active thesis).
            _closed = [_epoch(h.get("closed_ts"))
                       for h in self.history
                       if isinstance(h, dict)]
            _closed = [c for c in _closed if c is not None]
            if _closed and ts < max(_closed):
                return []
        playbook = _name(playbook)
        events = self._update_cycle(
            assessment, ts=ts, candidate=candidate,
            playbook=playbook, price=price, cfg=cfg)
        self._persist()
        return events

    def _update_cycle(self, assessment: dict, *, ts: float,
                      candidate: dict | None = None,
                      playbook: str = "",
                      price: float | None = None,
                      cfg: ThesisConfig | None = None) -> list[dict]:
        cfg = cfg if cfg is not None else self.config
        events: list[dict] = []
        winner = assessment.get("winner")
        margin = float(assessment.get("margin") or 0.0)

        if self.active is not None:
            # Owner 2026-12-12: no horizon TTL.  Age is recorded
            # evidence; the thesis dies on invalidation facts or
            # validity conviction collapse (below), never hours.
            _created = _epoch(self.active.get("created_ts"))
            self.active["age_h"] = round(
                (ts - _created) / 3600.0, 2) \
                if _created is not None and ts >= _created else 0.0
            fired = _triggers_fired(self.active, assessment)
            price_fact = self._price_fact(price)
            if price_fact:
                fired = fired + [price_fact]
            if fired:
                ev = self._close(
                    "invalidated", ts,
                    "invalidation observed: "
                    + "; ".join(fired),
                    evidence=self._close_evidence(
                        assessment, fired=fired, price=price))
                events.append(ev)
                self._orphan_event(events, ev, ts)
        if self.active is not None:
            # Revision: a surviving thesis is re-priced against
            # the fresh assessment EVERY cycle — erosion short
            # of a structural break is a weakening, journaled,
            # never silence (the Nov 3 failure mode).
            self._revise_standing(assessment, ts, events, cfg)
            collapsed = self._rejudge_conviction(
                assessment, winner, margin)
            if collapsed is not None:
                ev = self._close(
                    "expired", ts, collapsed,
                    evidence=self._close_evidence(assessment))
                events.append(ev)
                self._orphan_event(events, ev, ts)
                # fall through: a fresh thesis may form below
            elif winner == self.active["scenario"]:
                self._range_challenges = 0
                self.active["updated_ts"] = ts
                self.active["winner_p"] = assessment.get("winner_p")
                if ts - self._last_emit >= cfg.heartbeat_seconds:
                    self._last_emit = ts
                    events.append({
                        "event": "thesis_maintained", "ts": ts,
                        "thesis_id": self.active["id"],
                        "scenario": winner,
                        "direction": self.active["direction"],
                        "winner_p": assessment.get("winner_p"),
                        "version": self.active["version"],
                        "state": self.active["state"],
                        "assessment": copy.deepcopy(assessment)})
                self._adopt(events, candidate, playbook, ts)
                return events
            elif winner == "range":
                # Range reads are evidence against the thesis,
                # counted on the record and fed into conviction
                # above — never a challenge-count kill.
                self._range_challenges += 1
                self.active["updated_ts"] = ts
                self.active["range_challenges"] = \
                    self._range_challenges
                self._adopt(events, candidate, playbook, ts)
                return events
            elif winner in DIRECTIONAL and margin >= cfg.min_margin:
                active_p = _prob(self.active.get("winner_p")) or 0.0
                if float(assessment.get("winner_p") or 0.0) \
                        >= active_p + cfg.switch_margin:
                    old = self.active
                    ev = self._close(
                        "superseded", ts,
                        f"{winner} won decisively "
                        f"(p={assessment.get('winner_p')} vs "
                        f"thesis {old.get('scenario')} "
                        f"p={active_p})",
                        evidence=self._close_evidence(assessment))
                    events.append(ev)
                    self._orphan_event(events, ev, ts)
                    self._pending_supersedes = old.get("id")
                else:
                    self.active["updated_ts"] = ts
                    self._adopt(events, candidate, playbook, ts)
                    return events
            else:
                self.active["updated_ts"] = ts
                self._adopt(events, candidate, playbook, ts)
                return events

        if self.active is None and winner in DIRECTIONAL \
                and _direction(assessment.get("direction")) != 0 \
                and margin >= cfg.min_margin:
            thesis = self._new_thesis(assessment, ts, candidate,
                                      playbook)
            if self._pending_supersedes:
                thesis["supersedes"] = self._pending_supersedes
                self._pending_supersedes = None
            self.active = thesis
            self._last_emit = ts
            self._range_challenges = 0
            created = {
                "event": "thesis_created", "ts": ts,
                "thesis_id": thesis["id"], "scenario": winner,
                "direction": thesis["direction"],
                "winner_p": assessment.get("winner_p"),
                "version": thesis["version"],
                "reason": "; ".join(
                    (assessment.get("scenarios") or [{}])[0]
                    .get("why") or []) or winner,
                "assessment": copy.deepcopy(assessment),
                "thesis": copy.deepcopy(thesis)}
            if thesis["supersedes"]:
                created["supersedes"] = thesis["supersedes"]
            events.append(created)
            # The seeding candidate is the thesis's first child.
            self._adopt(events, candidate, playbook, ts)
        return events

    @_pinned16
    def status(self) -> dict:
        clone = self._plain_clone()
        if clone is not None:
            return clone.status()
        active = _plain_state(self.active)
        if not _active_ok(active):
            return {"active": False,
                    "closed_total": len(self.history)
                    if isinstance(self.history, list) else 0}
        return {"active": True, **{
            k: active.get(k) for k in (
                "id", "scenario", "direction", "winner_p",
                "created_ts", "updated_ts", "status",
                "version", "state")},
            "plan": copy.deepcopy(active.get("plan")),
            "children_open": len(active.get("children")
                                 or []),
            "closed_total": len(self.history)
            if isinstance(self.history, list) else 0}
