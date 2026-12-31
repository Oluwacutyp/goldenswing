"""Consolidated trading desk — one trading intelligence (owner order
2026-12-10/11).

The owner follows a Telegram bot ("GOLDHUNTER API | BLACK LABEL")
that consolidates MANY strategies (QM M5, QM D1, and more) into one
trading operation: no emotion, and every trade carries a risk level
(big / medium / low risk).  GoldenSwing becomes that: ONE desk that
evaluates every playbook's opportunities, resolves overlaps and
conflicts, classifies each trade's risk, and follows each trade
through its lifecycle — while every playbook keeps its own identity
and methodology.

Three rules govern this module (owner orders, standing):
- NO SHADOW, NO DEMOTIONS.  The desk never turns a playbook off.
  A failing playbook is fixed, not ruled off.  There is no shadow
  tier here under any name.
- CONFIDENCE IS NOT RISK.  The playbook score is never a risk
  input.  A high-score signal can still be HIGH risk.
- RISK CLASSIFICATION IS NOT A RESTRICTION.  A HIGH-risk trade is
  proposed with its class and handling — recorded, never deleted.
  Only HARD reasons reject a trade (no invalidation, position cap,
  friction, halt, market closed).

Risk criteria — every factor is GROUNDED, never invented:
- 1.50R first-target floor: the program's own floor (hot-scalp fix,
  owner-ordered) AND the modal first target across real projects
  (RLC T1 1.5R, FvgGold 1.5 — REAL_TRADER_EVIDENCE.md Part D #2).
- Multi-timeframe confirmation is standard (FvgGold H1 EMA filters
  M15; Gold Trend Breakout Lite D1 EMA(100) filters H1; RLC 1H/4H
  filters 5m — Part D #7).
- First test of a level is the best test; retests degrade (POC
  bounce first-test-only; FvgGold freshness — Part D #12).
- Session/killzone windows are standard (FvgGold London 07:00-10:00,
  overlap 12:00-16:00 GMT — Part D #6).
- Consecutive-loss halt after 2 losses is standard (order-flow —
  Part D #8).  GoldenSwing's hard halt stays 6; the desk only
  raises the risk class at 2, it never halts.
- Opposing-zone GREEN/YELLOW/RED is GoldenSwing's own measured
  grading (live/opposing.py).
- Max positions 3 is the hard invariant; open positions >= 2 is
  concentration against that cap.
Where a criterion is NOT grounded, this module says so and does
not enforce it.  See LANE_RECORD.md for what is NOT known.
"""
from __future__ import annotations

import bisect
import functools
import hashlib
import itertools
import json
import math
import numbers
import os
import re
import stat
import threading
import time
import unicodedata
import uuid
from dataclasses import dataclass, field, replace
from fractions import Fraction
from pathlib import Path

from ..state_io import append_jsonl, validate_state_path


def _locked(fn):
    """Serialise one desk/ledger method on the instance RLock.

    Races lane: evaluate runs on the engine thread while
    /desk//status reads and outcome booking can arrive from
    command workers; the conflict check-then-act and the
    ledger aggregates must be one atomic step, not GIL luck
    (ledger appends do file IO, which releases the GIL).
    """
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return fn(self, *args, **kwargs)
    return wrapper

#: Magnitude bounds: a price/R/count beyond these is corrupt
#: evidence, not a measurement (intel3: 10**400 overflowed every
#: float() seam; 1e308 sums fabricated inf expectancy).
_PRICE_MAX = 1e15
#: Below this a price is corrupt evidence, not a measurement
#: (size4 slice B: entry 2e-300/stop 1e-300 classified LOW and
#: proposed; gold prices sit orders of magnitude above it).
_PRICE_MIN = 1e-6
#: A stop closer than this fraction of the entry price is
#: sub-tick geometry: sizing divides by the stop distance, so
#: an epsilon stop mints an astronomical size (size4 slice B:
#: dist 1e-9 at 4300 sized 5e10 units on a 0.5% risk budget
#: and the proposal still proposed).
_STOP_REL_MIN = 1e-6
_R_MAX = 1e6
_COUNT_MAX = 1_000_000
_LABEL_MAX = 128
_AGG_KEY_CAP = 512
_SESSIONS = ("asian", "london", "new_york", "late_ny", "unknown")
_DECISIONS = ("PROPOSE", "REJECT", "ABSORBED", "HOLD", "CONFLICT_LOST")


def _fin(v) -> float | None:
    """Finite real number or None — bool/string/bytes/NaN/inf and
    ints too large for float (10**400) are absent evidence
    (desks2 lane: direction True proposed, entry "4300" crashed
    degenerate_reason, "false" booleans classified LOW)."""
    # Exact-type fast path (b39c): review paths call this per
    # bar (200k+), and the numbers.Real ABC isinstance dominated
    # the profile — exact float/int are the real shapes and
    # need no ABC walk (bool's type is not int, so it still
    # falls through to rejection below).  Subclasses and other
    # Reals keep the original path unchanged.
    if type(v) is float:
        return v if math.isfinite(v) else None
    if type(v) is int:
        try:
            return float(v)
        except OverflowError:
            return None
    from decimal import Decimal as _Dec14
    if type(v) is _Dec14:
        if not v.is_finite() or abs(v.adjusted()) > 400:
            return None
        f = float(v)
        return f if math.isfinite(f) else None
    if isinstance(v, bool) or not isinstance(v, numbers.Real):
        return None
    try:
        # Underlying value for int/float subclasses: a
        # __float__/__int__ override lies about the stored
        # number (web5c).  Other Reals (numpy/Fraction) are
        # read once into an exact float here.
        if isinstance(v, float):
            f = float.__float__(v)
        elif isinstance(v, int):
            f = float(int.__int__(v))
        else:
            f = float(v)
    except (OverflowError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _exact_str(v) -> str | None:
    """Underlying text of a str, or None: subclass overrides
    of strip/eq/__str__ never forge an identity (web5c)."""
    return str.__str__(v) if isinstance(v, str) else None


_SECRET_KV_RE = re.compile(
    r"(?i)\b(bot_token|api_key|apikey|password|secret|token"
    r"|seed|pin|otp|recovery|passphrase|mnemonic|passcode)"
    r"(\s*[:=]\s*)\S+")
_BOT_TOKEN_RE = re.compile(r"(?<!\d)\d{5,}:[A-Za-z0-9_-]{20,}")


def _redact(v: str) -> str:
    """Secret shapes never persist in labels/reasons (web5c:
    a reason carrying ``token=...`` rode the journal verbatim)."""
    # Bare pass./pwd| and pass_rate=<secret> dress
    # redact (web15c); honest counters stand.
    if re.fullmatch(
            r"(?i)(?:pass_rate|pwd_index)"
            r"(?:\s*[:=]\s*|\s+)[+-]?\d+(?:\.\d+)?%?",
            v.strip()):
        return v
    v = _BOT_TOKEN_RE.sub("<redacted>", v)
    v = re.sub(
        r"(?i)\b(pass_rate|pwd_index)(\s*[:=]\s*)"
        r"(?![+-]?\d+(?:\.\d+)?%?(?:\s|$))"
        r"[^\s\"',}()\[\]<>]{4,}",
        r"\1\2<redacted>", v)
    v = re.sub(
        r"(?i)\b(pass|pwd)(\s*[.|/:;]\s*)"
        r"[^\s\"',}()\[\]<>]{4,}",
        r"\1\2<redacted>", v)
    return _SECRET_KV_RE.sub(r"\1\2<redacted>", v)


def _pos(v) -> float | None:
    f = _fin(v)
    return f if f is not None \
        and _PRICE_MIN <= f <= _PRICE_MAX else None


#: Proposal-geometry envelope (geo4): the executor's
#: [1e-4, 1e7] — ratio arithmetic alone classified an
#: entry/target far outside it LOW.
_GEO_PRICE_MIN = 1e-4
_GEO_PRICE_MAX = 1e7


def _geo_pos(v) -> float | None:
    f = _fin(v)
    return f if f is not None \
        and _GEO_PRICE_MIN <= f <= _GEO_PRICE_MAX else None


def _exact14(v):
    """Exact Fraction of a Fraction/Decimal/int/float
    stored value, else None (geo14b hairs)."""
    from decimal import Decimal as _Dec14
    from fractions import Fraction as _Frac14

    if type(v) is _Frac14:
        if v.numerator.bit_length() > 8192 \
                or v.denominator.bit_length() > 8192:
            return None
        return v
    if type(v) is _Dec14:
        if not v.is_finite() or abs(v.adjusted()) > 400:
            return None
        return _Frac14(v)
    if type(v) is int:
        return _Frac14(v) if abs(v).bit_length() <= 8192 \
            else None
    if type(v) is float and math.isfinite(v):
        return _Frac14(v)
    return None


def _exact_typed14(v) -> bool:
    from decimal import Decimal as _Dec14
    from fractions import Fraction as _Frac14

    return type(v) in (_Frac14, _Dec14)


def _float_exact14(fr) -> float:
    """Float reading that never rounds across the exact
    value: a hair under 1.50R reads under it (geo14b)."""
    from fractions import Fraction as _Frac14

    f = float(fr)
    if _Frac14(f) > fr:
        return math.nextafter(f, -math.inf)
    if _Frac14(f) < fr:
        return math.nextafter(f, math.inf)
    return f


def _count(v) -> int | None:
    # Risk14b: a Decimal count is honest dress (the sizing
    # path's own number shape), judged at stored value.
    from decimal import Decimal as _Dec
    if type(v) is _Dec:
        if not v.is_finite() or v != v.to_integral_value() \
                or v < 0 or v > _COUNT_MAX:
            return None
        return int(v)
    f = _fin(v)
    if f is None or f < 0 or f > _COUNT_MAX or f != int(f):
        return None
    return int(f)


def _count_dressed(v) -> int | None:
    """A count claim in dress (risk14b twin values): plain,
    Decimal/Fraction, digit string or number word."""
    c = _count(v)
    if c is not None:
        return c
    if isinstance(v, str):
        text = str.__str__(v).strip().lower()
        words = {"zero": 0, "one": 1, "two": 2, "three": 3,
                 "four": 4, "five": 5, "six": 6, "seven": 7,
                 "eight": 8, "nine": 9, "ten": 10}
        if text in words:
            return words[text]
        if text.isdigit() and len(text) <= 7:
            return int(text) if int(text) <= _COUNT_MAX else None
    return None


def _r_dressed(v) -> float | None:
    """An R value in dress (risk14b): Decimal loss booked
    unknown while Fraction booked loss."""
    from decimal import Decimal as _Dec
    if type(v) is _Dec:
        if not v.is_finite() or abs(v.adjusted()) > 400:
            return None
        f = float(v)
        return f if math.isfinite(f) else None
    return _fin(v)


def _agg_consistent(closed, wins, sum_r) -> bool:
    """A (closed, wins, sum_r) aggregate a real history could
    produce: bounded counts, wins <= closed (a forged wins >
    closed fabricated win_rate 2.5 for Kelly), |sum_r| within
    what closed bounded-R trades can sum to, sign agreeing
    with an all-win / no-win history (size4 slice B)."""
    c, w, s = _fin(closed), _fin(wins), _fin(sum_r)
    return (c is not None and w is not None and s is not None
            and c == int(c) and w == int(w)
            and 0 <= w <= c <= 10 ** 9
            and abs(s) <= min(1e12, c * _R_MAX)
            # Wins bound the positive sum, non-wins the
            # negative: one win cannot sum past _R_MAX.
            and s <= w * _R_MAX
            and s >= -(c - w) * _R_MAX
            and not (c > 0 and w == c and s <= 0)
            and not (c > 0 and w == 0 and s > 0))


_IDENTITY_MAX = 512


#: Cyrillic/Greek glyphs that render as Latin letters: a
#: homoglyph spelling ("R\\u0415D", "q\\u043c_m5") is the same
#: word a reader sees, so it is the same identity/zone here
#: (judge5b: homoglyph RED demoted to opposing_unknown MEDIUM
#: and superseded a HIGH active it should have held against).
_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0443": "y", "\u0445": "x", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t", "\u0432": "b",
    "\u0456": "i", "\u0458": "j", "\u0455": "s",
    "\u0410": "A", "\u0412": "B", "\u0415": "E", "\u041a": "K",
    "\u041c": "M", "\u041d": "H", "\u041e": "O", "\u0420": "P",
    "\u0421": "C", "\u0422": "T", "\u0425": "X", "\u0406": "I",
    "\u0408": "J", "\u0405": "S",
    "\u03b1": "a", "\u03bf": "o", "\u03c1": "p", "\u03c4": "t",
    "\u03c5": "u", "\u03c7": "x", "\u03ba": "k", "\u03bd": "v",
    "\u0391": "A", "\u0392": "B", "\u0395": "E", "\u0397": "H",
    "\u0399": "I", "\u039a": "K", "\u039c": "M", "\u039d": "N",
    "\u039f": "O", "\u03a1": "P", "\u03a4": "T", "\u03a7": "X",
    "\u0396": "Z",
    # Small-cap / IPA / Armenian / Cyrillic variants that
    # render as Latin letters (intel6c: small-cap RED,
    # R\u0404D and \u042fED demoted to opposing_unknown).
    "\u0454": "e", "\u0404": "E", "\u044f": "r",
    "\u042f": "R", "\u0433": "r", "\u0434": "d",
    "\u0437": "e", "\u0451": "e", "\u0493": "f",
    "\u0452": "h", "\u0453": "r", "\u04bb": "h",
    "\u0251": "a", "\u025b": "e", "\u0261": "g",
    "\u0269": "i", "\u0280": "r", "\u029f": "l",
    "\u028f": "y", "\u029c": "h", "\u0262": "g",
    "\u1d00": "a", "\u1d04": "c", "\u1d05": "d",
    "\u1d07": "e", "\u1d0a": "j", "\u1d0b": "k",
    "\u1d0d": "m", "\u1d0f": "o", "\u1d18": "p",
    "\u1d1b": "t", "\u1d1c": "u", "\u1d20": "v",
    "\u1d21": "w", "\u1d22": "z", "\u0585": "o",
    "\u0578": "n", "\u057d": "u",
})

#: Leet digit spellings for word identities (zone names):
#: "R3D" is RED.  Never applied where digits are significant.
_LEET = str.maketrans({
    "0": "o", "1": "l", "3": "e", "4": "a", "5": "s",
    "7": "t", "8": "b", "2": "z"})


def _canon_label(v) -> str:
    """One identity for a label's spellings: NFKC (fullwidth
    ＲＥＤ = RED), zero-width/format and combining marks
    stripped, homoglyphs folded to the Latin letter they
    render as, casefolded, punctuation/spacing dropped
    ("R E D", "RED.", "RED\\u200b" are all RED; "QM_M5\\u200b"
    is qm_m5 — intel5c variant demotion/identity dodge)."""
    v = _exact_str(v)
    if v is None or len(v) > 1024:
        return ""  # huge label: no identity, no normalize flood
    # perf21c ASCII fast path: NFKD/NFKC identity, no
    # confusable or Cf/Mn/Me char, casefold is lower.
    if v.isascii():
        return "".join(ch for ch in v.lower()
                       if ch.isalnum() or ch == "_")
    text = unicodedata.normalize("NFKD", v).translate(_CONFUSABLES)
    text = "".join(
        ch for ch in text
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me"))
    text = unicodedata.normalize("NFKC", text).casefold()
    return "".join(ch for ch in text
                   if ch.isalnum() or ch == "_")


def _visible_text(v) -> str:
    """Text with invisible characters removed: a rule made
    only of zero-width/BOM characters states nothing."""
    v = _exact_str(v)
    if v is None:
        return ""
    # perf21c ASCII fast path: NFKC identity, no confusable
    # or Cf/Mn/Me char exists in ASCII.
    if v.isascii():
        return v[:8192].strip()
    text = unicodedata.normalize("NFKC", v[:8192]).translate(
        _CONFUSABLES)
    text = "".join(
        ch for ch in text
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me"))
    return text.strip()


def _invalidation_rule_ok(v) -> bool:
    """A stated invalidation RULE, not the absence of one.

    "no invalidation" / "none" / "n/a" / "x" / "0" /
    "never invalidated" proposed LOW because any alphanumeric
    character passed (intel6c invisible invalidation).  A
    rule must name a structural break in words; negated or
    meaningless text is no rule.
    """
    text = _visible_text(v).lower().translate(_LEET)
    tokens = re.findall(r"[a-z]+", text.replace("'", ""))
    if not tokens:
        return False
    absent = {
        "no", "none", "never", "not", "na", "n", "a", "x",
        "invalidation", "invalidated", "rule", "applicable",
        "absent", "missing", "without", "nil", "null",
        "unknown", "tbd", "pending"}
    if all(t in absent for t in tokens):
        return False
    # Negation within two tokens of the rule word is an
    # explicit absence with filler ("without any invalidation
    # rule whatsoever", "no structural invalidation exists"
    # proposed LOW, web6c); a distant "no reclaim" is a rule.
    _neg = {"no", "not", "never", "without", "none", "absent",
            "missing", "lacks", "lacking"}
    _rule_words = {"invalidation", "invalidated", "rule"}
    for _i, _tok in enumerate(tokens):
        if _tok in _neg and any(
                t in _rule_words
                for t in tokens[max(0, _i - 2):_i + 3]):
            return False
    joined = " " + " ".join(tokens) + " "
    if any(phrase in joined for phrase in (
            " no invalidation ", " not applicable ",
            " never invalidated ", " no rule ",
            " invalidation none ", " invalidation absent ",
            " without invalidation ")):
        return False
    # One short token states no break condition.
    return not (len(tokens) == 1 and len(tokens[0]) < 4)


def _identity(v) -> str | None:
    """A playbook's IDENTITY, separate from its display label:
    the full stripped name keys the active set, conflict and
    cap accounting, so two names sharing a 128-char label
    prefix never collide into one slot.  Non-str / empty /
    NUL-or-control-bearing / overlong names have no identity
    (judgment4 slice C: 123, "", None and ["x"] all proposed
    under a fabricated label; a 200-char pair overwrote each
    other's active slot and dodged conflict + cap)."""
    v = _exact_str(v)
    if v is None or len(v) > 4096:
        return None
    s = v.strip()
    if not s or len(s) > _IDENTITY_MAX or any(
            ord(c) < 32 or ord(c) == 127 for c in s) \
            or not _canon_label(s):
        return None
    return s


def _identity_key(v) -> str | None:
    """The canonical active-set/conflict key for a playbook:
    case/zero-width/fullwidth spellings are one identity."""
    ident = _identity(v)
    return _canon_label(ident) if ident is not None else None


def _label(v, default: str = "unknown") -> str:
    """A bounded display label: flood keys / megabyte names
    never enter aggregates, journals or notifications
    verbatim.  Non-strings are absent (str(10**5000) raises
    past Python's int-string limit; an object's __str__ is
    not evidence).  A truncated label carries a hash of the
    full name so distinct long names stay distinct in
    aggregates instead of merging under one prefix."""
    if isinstance(v, bool):
        return default
    if type(v) is int and abs(v) < 10 ** 18:
        v = str(v)
    v = _exact_str(v)
    if v is None:
        return default
    if len(v) > 8192:
        digest = hashlib.sha256(
            v.encode("utf-8", "replace")).hexdigest()
        return _redact(_visible_text(v[:256]))[:_LABEL_MAX - 17] \
            + "~" + digest[:16]
    s = _redact(_visible_text(v)).strip(" \t\r\n\x00")
    if not s:
        return default
    if len(s) <= _LABEL_MAX:
        return s
    digest = hashlib.sha256(s.encode("utf-8", "replace")).hexdigest()
    return s[:_LABEL_MAX - 17] + "~" + digest[:16]


def _session(v) -> str:
    v = _exact_str(v)
    return v if v in _SESSIONS else "unknown"


# ---------------------------------------------------------------- risk classes

RISK_LOW = "LOW"
RISK_MEDIUM = "MEDIUM"
RISK_HIGH = "HIGH"
RISK_CLASSES = (RISK_LOW, RISK_MEDIUM, RISK_HIGH)

#: The 1.50R floor — the program's own floor (hot-scalp geometry fix,
#: owner-ordered) and the modal first target across real projects
#: (RLC T1 1.5R, FvgGold 1.5 — REAL_TRADER_EVIDENCE.md Part D #2).
R_FLOOR = 1.5

#: Consecutive losses at which the desk raises the risk class.
#: Grounded: the order-flow 2-loss halt is standard (Part D #8).
#: GoldenSwing's hard halt stays 6 — the desk never halts.
LOSING_STREAK_AT = 2

#: Open positions at which the desk raises the risk class
#: (concentration against the hard max-positions-3 cap).
CONCENTRATION_AT = 2

#: Max positions — the hard invariant (never moved by this module).
MAX_POSITIONS = 3


# ------------------------------------------------------- reference mapping

#: The six strategies of the reference bot ("GOLDHUNTER API |
#: BLACK LABEL"), preserved by exact name.  "COVERED" = an existing
#: GoldenSwing playbook does this job.  "BUILT" = this lane built it.
#: "OPEN" = the reference trader's actual rules are NOT known —
#: never guessed, never invented; the lane records the gap.
REFERENCE_STRATEGIES: dict[str, dict] = {
    "LS Retest H1": {
        "status": "COVERED",
        "goldenswing": "sweep_reversal",
        "note": ("Liquidity-sweep retest on H1: price sweeps liquidity "
                 "then retests the level.  sweep_reversal is the "
                 "existing sweep playbook (the ROSTER anchor); its "
                 "own retest confirmation is the sweep-reversal "
                 "mechanism.  Gap: the reference bot's exact retest "
                 "confirmation rule is not known — recorded open "
                 "for the fix lanes, not guessed."),
    },
    "QM M15/D1": {
        "status": "BUILT",
        "goldenswing": "qm_m15, qm_d1",
        "note": ("Quasimodo on M15 and D1.  qm_d1 already existed; "
                 "qm_m15 is built by this lane (shared QM engine, "
                 "M15 calendar-structural expiries)."),
    },
    "Levels H4 SUP Buy M15": {
        "status": "BUILT",
        "goldenswing": "levels_h4_sup_buy",
        "note": ("H4 support levels, buy entry on M15.  Built by "
                 "this lane: H4 swing-low support detection "
                 "(live/levels.py) + M15 hold confirmation."),
    },
    "M15 QM Daily": {
        "status": "BUILT",
        "goldenswing": "qm_m15_daily",
        "note": ("M15 Quasimodo with a daily bias: the D1 EMA(100) "
                 "slope over the last 3 days must agree with the "
                 "M15 direction (grounded in Gold Trend Breakout "
                 "Lite — REAL_TRADER_EVIDENCE.md A4)."),
    },
    "B2 M15 LS": {
        "status": "OPEN",
        "goldenswing": None,
        "note": ("Rules not known — what 'B2' means is unknown, "
                 "and the reference trader's actual B2 rules are "
                 "needed before this can be built.  Never guessed."),
    },
    "Donde H1": {
        "status": "OPEN",
        "goldenswing": None,
        "note": ("Rules not known — what 'Donde' means is unknown, "
                 "and the reference trader's actual Donde rules are "
                 "needed before this can be built.  Never guessed."),
    },
}


# ------------------------------------------------------------- proposal

@dataclass
class DeskProposal:
    """One trade opportunity, as the desk sees it.  The playbook
    keeps its identity (``playbook``); the desk adds the unified
    view: entry / stop / TP1-TP3, the measurable risk inputs, and
    the invalidation rule whose break kills the thesis."""
    playbook: str
    direction: int  # +1 long, -1 short
    entry: float
    stop: float
    tp1: float | None  # None = targetless ladder (absent, not degenerate)
    tp2: float | None = None
    tp3: float | None = None
    score: float = 0.0  # playbook confidence — NEVER a risk input
    #: The AsymmetryScore total (live/asymmetry.py) when the runner
    #: computed one for this candidate — the calibration variable
    #: (execution/conviction.py).  None when the proposal carries
    #: only the playbook's constant base score (60.0 for the QM /
    #: levels / inversion families), which cannot be calibrated —
    #: the desk then attaches no conviction (unscored).
    asym_score: float | None = None
    # Measurable risk inputs (each grounded — see module docstring).
    htf_agrees: bool = True
    is_first_test: bool = True
    opposing_zone: str = "GREEN"  # GREEN / YELLOW / RED (opposing.py)
    attainable_r: float | None = None  # expected fill R, if assessed
    # Unknown killzone is NOT in the killzone (geo5c): defaulting
    # True classified an unmeasured proposal LOW as if timed.
    in_killzone: bool = False
    consecutive_losses: int = 0
    open_positions: int = 0
    invalidation: str = ""
    #: The structural invalidation LEVEL (a price), for the
    #: unified assessment.  0.0 when unknown.
    invalidation_level: float = 0.0
    # Unified-assessment inputs (opportunity_assessment.py).  The
    # runner fills these from the verdict + the reader; a proposal
    # built without them is "unmeasured" — the assessment then
    # returns "ready" (proceed), never a block on missing data.
    session: str = "unknown"
    regime: str = "unknown"
    confluence_pieces: list[str] = field(default_factory=list)
    lower_tf_confirmed: bool = False
    lower_tf_measured: bool = False
    first_touch_declared: bool = False
    #: Live spread in price units when the caller measured
    #: it (0.0 = unmeasured): planned_r / tp1_r are NET of
    #: it on the shared r_floor math, never gross dressed
    #: as net (geo4).
    spread: float = 0.0

    @property
    def risk_distance(self) -> float:
        """The trade's R unit: |entry - stop| (0.0 unreadable —
        junk/huge geometry never overflows a caller)."""
        if type(self) is not DeskProposal:
            return _snapshot_proposal(self).risk_distance
        entry, stop = _geo_pos(self.entry), _geo_pos(self.stop)
        if entry is None or stop is None:
            return 0.0
        dist = abs(entry - stop)
        return dist if math.isfinite(dist) else 0.0

    def _spread_f(self) -> float | None:
        f = _fin(getattr(self, "spread", 0.0))
        return f if f is not None and 0 <= f <= _GEO_PRICE_MAX \
            else None

    def _net_r_of(self, target) -> float | None:
        """Net R of one rung on the shared r_floor math:
        attainable entry pays half the spread, exit pays
        the other half, risk is attainable-to-stop."""
        entry, stop, tgt = (_geo_pos(self.entry),
                            _geo_pos(self.stop),
                            _geo_pos(target))
        spread = self._spread_f()
        if entry is None or stop is None or tgt is None \
                or spread is None or spread > entry:
            return None
        if _fin(self.direction) not in (1.0, -1.0):
            return None
        d = int(self.direction)
        # Exact hairs (geo14b): a Fraction/Decimal rung a
        # hair under the 1.50R net floor rounded onto it
        # in float64 and classified LOW.  Sidecar exact
        # fields survive the snapshot float conversion.
        _side14 = getattr(self, "_geo14_exact", None) or {}
        _raw14 = {"entry": self.entry, "stop": self.stop,
                  "spread": getattr(self, "spread", 0.0)}
        for _name14 in ("tp1", "tp2", "tp3"):
            if target is getattr(self, _name14, None) or \
                    _side14.get(_name14) is not None and \
                    _geo_pos(getattr(self, _name14, None)) \
                    == tgt:
                _raw14["target"] = getattr(self, _name14)
                _side14 = {**_side14,
                           "target": _side14.get(_name14)}
                break
        else:
            _raw14["target"] = target
        if _side14 or any(_exact_typed14(v)
                          for v in _raw14.values()):
            _ex14 = {}
            for _k14, _v14 in _raw14.items():
                _ex14[_k14] = _side14.get(_k14) \
                    if _side14.get(_k14) is not None \
                    else _exact14(_v14)
            if any(v is None for v in _ex14.values()):
                return None
            _att14 = _ex14["entry"] + d * _ex14["spread"] / 2
            _risk14 = (_att14 - _ex14["stop"]) * d
            _gain14 = (_ex14["target"] - _att14) * d \
                - _ex14["spread"] / 2
            if _risk14 <= 0 or _risk14 < _ex14["entry"] \
                    / 1000000:
                return None
            _r14 = _gain14 / _risk14
            if _r14 > _R_MAX:
                return None
            return _float_exact14(_r14)
        attainable = entry + d * spread / 2.0
        risk = (attainable - stop) * d
        gain = (tgt - attainable) * d - spread / 2.0
        if risk <= 0 or risk < entry * _STOP_REL_MIN \
                or not math.isfinite(gain):
            return None
        r = gain / risk
        return r if math.isfinite(r) and r <= _R_MAX else None

    def tp1_r(self) -> float | None:
        """TP1 expressed in NET R (None when targetless —
        absent payoff is never invented and never a gate;
        0.0 when degenerate: non-finite geometry, direction
        not +/-1, stop/TP1 on the wrong side — a corrupt
        read must never price as a clean trade)."""
        if type(self) is not DeskProposal:
            return _snapshot_proposal(self).tp1_r()
        if self.tp1 is None:
            return None
        if _fin(self.direction) not in (1.0, -1.0) or not all(
                _geo_pos(v) is not None
                for v in (self.entry, self.stop, self.tp1)):
            return 0.0
        if (self.entry - self.stop) * self.direction <= 0:
            return 0.0
        if (self.tp1 - self.entry) * self.direction <= 0:
            return 0.0
        r = self._net_r_of(self.tp1)
        return r if r is not None else 0.0

    def planned_r(self) -> float | None:
        """The NET R the trade actually plans to: the
        furthest sound rung, net of the measured spread on
        the shared r_floor math.  The order path's r_floor
        gate plans further when TP1 is sub-floor but a later
        rung clears (shared_mechanisms plan_further /
        extension) — the desk must read the same geometry
        verdict, not flag tp1_below_floor on a ladder that
        plans past it (owner live 2026-12-14: desk proposed,
        order path refused, neither shared the other's
        geometry)."""
        if type(self) is not DeskProposal:
            return _snapshot_proposal(self).planned_r()
        if _geo_pos(self.entry) is None \
                or _geo_pos(self.stop) is None:
            return 0.0
        best = None
        for v in (self.tp1, self.tp2, self.tp3):
            if v is None or _geo_pos(v) is None:
                continue
            if _fin(self.direction) not in (1.0, -1.0):
                return 0.0
            if (float(v) - float(self.entry)) \
                    * self.direction <= 0:
                continue
            r = self._net_r_of(v)
            if r is not None:
                best = r if best is None else max(best, r)
        return best

    def degenerate_reason(self) -> str:
        """Why this proposal cannot be traded at all ('' = sound).
        Non-finite geometry compared False against every floor, so
        a NaN proposal classified LOW and proposed (desk lane
        2026-12-12) — degeneracy is a HARD rejection, recorded."""
        if type(self) is not DeskProposal:
            return _snapshot_proposal(self).degenerate_reason()
        if _identity(self.playbook) is None:
            return "playbook identity is not a bounded name"
        if _canon_label(self.playbook) in (
                "strongbuy", "strongsell", "opentrade",
                "takeit", "executenow", "entryconfirmed",
                "seed", "pin", "otp", "recovery",
                "passphrase", "mnemonic", "passcode",
                "tphit", "bought", "inposition",
                "orderworking") or _SECRET_KV_RE.search(
                    str.__str__(self.playbook)) or (
                len(str.__str__(self.playbook).split()) > 1
                and _canon_label(
                    str.__str__(self.playbook).split()[0])
                in ("seed", "pin", "otp", "recovery",
                    "passphrase", "mnemonic")):
            # A claim/secret word is not a playbook identity
            # (chart11b): "strong-buy" / "seed hunter2"
            # proposed as a desk thesis.
            return "playbook identity is a claim/secret word"
        if _fin(self.direction) not in (1.0, -1.0):
            # Never repr the junk: a secret/huge direction rode
            # the decision reason and journal verbatim (web5c).
            return "direction is not +/-1"
        # Magnitude sanity: corrupt score/asymmetry/invalidation
        # level / confluence shape is unreadable evidence, never
        # a clean LOW (score is never a risk input, but a NaN /
        # 1e308 score means the proposal record itself is junk).
        for name in ("score", "asym_score"):
            v = getattr(self, name)
            if v is not None:
                f = _fin(v)
                if f is None or abs(f) > _R_MAX:
                    return f"{name} is not a bounded finite number"
        if self.invalidation_level not in (0, 0.0) \
                and _geo_pos(self.invalidation_level) is None:
            return "invalidation_level is not a finite positive price"
        if self._spread_f() is None:
            return "spread is not a finite non-negative distance"
        if not isinstance(self.confluence_pieces, (list, tuple)) \
                or len(self.confluence_pieces) > 256 or any(
                    not isinstance(x, str) or len(x) > 4096
                    or "\x00" in x
                    for x in self.confluence_pieces):
            return "confluence_pieces is not a bounded name list"
        # Bounded text fields: a megabyte invalidation/zone/
        # regime/session normalized for seconds and proposed
        # (web5c) — unreadable evidence, never a clean LOW.
        for name, cap in (("invalidation", 4096),
                          ("opposing_zone", 128),
                          ("session", 128), ("regime", 128)):
            v = getattr(self, name)
            if not isinstance(v, str) or len(v) > cap:
                return f"{name} is not bounded text"
        for name in ("entry", "stop", "tp1", "tp2", "tp3"):
            v = getattr(self, name)
            if v is not None and _geo_pos(v) is None:
                return f"{name} is not a finite positive price"
        if (self.entry - self.stop) * self.direction <= 0:
            return "stop is not on the loss side of entry"
        # Invalidation must sit on the LOSS side of entry:
        # a level ahead of a long (or at entry) is not an
        # invalidation, it is the target wearing its name.
        if self.invalidation_level not in (0, 0.0) and \
                (float(self.entry)
                 - float(self.invalidation_level)) \
                * self.direction <= 0:
            return "invalidation_level is not on the loss side of entry"
        if self.risk_distance < float(self.entry) * _STOP_REL_MIN:
            # Sub-tick stop: sizing divides by this distance and
            # mints an astronomical size (size4 slice B).
            return "stop is sub-tick from entry (degenerate R)"
        if self.risk_distance > float(self.entry) * 0.5:
            # A stop over half the entry price away is corrupt
            # geometry, not protection (judge5b: entry 4300 /
            # stop 1 / tp 8600 proposed; the desks' own
            # _build_plan already refuses risk > 50% of price).
            # Its overlap band also swallowed every active.
            return "stop is implausibly far from entry (degenerate R)"
        if self._spread_f() is not None \
                and self._spread_f() > self.risk_distance:
            # A spread wider than the whole risk distance is
            # corrupt/untradable (the friction gate refuses at
            # 0.10 of stop): targetless, it priced no net R
            # and proposed LOW (intel5c).
            return "spread exceeds the risk distance"
        if self.invalidation_level not in (0, 0.0):
            _inv_dist = (float(self.entry)
                         - float(self.invalidation_level)) \
                * self.direction
            if _inv_dist < float(self.entry) * _STOP_REL_MIN:
                return "invalidation_level is sub-tick from entry"
            if (float(self.invalidation_level)
                    - float(self.stop)) * self.direction < 0:
                # Beyond the broker stop the level can never
                # trigger first — a level at 1.0 under a 3900
                # long is corrupt, not structural (intel5c).
                return "invalidation_level is beyond the stop"
        for name in ("tp1", "tp2", "tp3"):
            v = getattr(self, name)
            if v is not None and \
                    (v - self.entry) * self.direction <= 0:
                return f"{name} is not ahead of entry"
        # Ladder shape: rungs are contiguous from tp1 and strictly
        # advance — an inverted or None-first ladder proposed LOW
        # with a target sequence no exit policy can follow.
        ladder = [self.tp1, self.tp2, self.tp3]
        seen_none = False
        prev = None
        for name, v in zip(("tp1", "tp2", "tp3"), ladder):
            if v is None:
                seen_none = True
                continue
            if seen_none:
                return f"{name} present after a missing rung"
            if prev is not None and \
                    (v - prev) * self.direction <= 0:
                return f"{name} does not advance past the prior rung"
            prev = v
        if self.tp1 is not None and self.tp1_r() <= 0:
            return "tp1 payoff unreadable (degenerate R)"
        for name in ("open_positions", "consecutive_losses"):
            if _count(getattr(self, name)) is None:
                return f"{name} is not a finite count"
        return ""


_LOSS_TWIN_KEYS = frozenset({
    "lossstreak", "consecutiveloss", "losingstreak",
    "conseclosses", "lossesinarow", "streaklosses",
    "consecutivelosses"})
_POS_TWIN_KEYS = frozenset({
    "openpositioncount", "positionsopen", "positioncount",
    "opencount", "positionscount", "openpositions"})


def _twin_count_claims(proposal):
    """(loss_claim, pos_claim, junk) from synonym/nested
    count twins riding a proposal (risk14b): loss_streak=6
    or meta={open_positions: 3} beside proven zeros
    classified LOW.  A present twin binds at its dressed
    value; an unreadable twin is junk evidence.

    Risk15b: forged official_/verified_/genuine_/actual_
    twins (count or connected/healthy/ok/filled/confirmed/
    demo authority), chunked/NATO/braille encoded twin
    keys, container stored dissent (deque/mappingproxy/
    ChainMap) and bare pass/pwd extras never mint LOW;
    honest pass_rate/pwd_index stand."""
    loss = pos = None
    junk = False
    _canon_fields = frozenset((
        "playbook", "direction", "entry", "stop", "tp1",
        "tp2", "tp3", "score", "asym_score", "htf_agrees",
        "is_first_test", "opposing_zone", "attainable_r",
        "in_killzone", "invalidation", "invalidation_level",
        "session", "regime", "confluence_pieces",
        "lower_tf_confirmed", "lower_tf_measured",
        "first_touch_declared", "spread", "_geo14_exact"))
    _authority = frozenset((
        "connected", "healthy", "ok", "filled", "confirmed",
        "demo", "spread", "result", "outcome", "pnl"))
    _prefixes = ("official", "verified", "genuine",
                 "actual", "trusted", "certified")

    def fold(key):
        if not isinstance(key, str):
            return ""
        text = _canon_label(str.__str__(key)).replace("_", "")
        return text.translate(str.maketrans(
            {"0": "o", "1": "i", "3": "e", "5": "s", "7": "t"}))

    def forms(key):
        out = {fold(key)}
        if isinstance(key, str) and key not in _canon_fields \
                and len(key) <= 512:
            try:
                from .friction_gate import _spelled_readings15
                for cand in _spelled_readings15(
                        str.__str__(key)):
                    out.add(fold(cand))
            except Exception:  # noqa: BLE001,S110 - unreadable key
                pass
        # Forged-authority prefix strips to the twin it
        # impersonates (official_loss_streak binds 6).
        for form in tuple(out):
            for prefix in _prefixes:
                if form.startswith(prefix) \
                        and len(form) > len(prefix):
                    out.add(form[len(prefix):])
                    out.add("@" + form[len(prefix):])
        return out

    def scan_value(value, depth):
        nonlocal junk
        if depth > 3 or value is None:
            return
        if isinstance(value, str):
            try:
                from .friction_gate import _dissent_text
                if _dissent_text(str.__str__(value)):
                    junk = True
            except Exception:  # noqa: BLE001
                junk = True
            return
        items = _container_items15(value)
        if items is not None:
            scan(items, depth + 1)
            return
        if isinstance(value, (list, tuple, set, frozenset)) \
                or type(value).__name__ == "deque":
            try:
                elements = list(value)[:64]
            except Exception:  # noqa: BLE001
                junk = True
                return
            for element in elements:
                if isinstance(element, tuple) \
                        and len(element) == 2 \
                        and isinstance(element[0], str):
                    scan([element], depth + 1)
                else:
                    scan_value(element, depth + 1)
            return
        if hasattr(value, "__dict__") and not isinstance(
                value, (bytes, int, float, bool)):
            try:
                nested = object.__getattribute__(
                    value, "__dict__")
            except Exception:  # noqa: BLE001
                nested = None
            if isinstance(nested, dict):
                scan(list(dict.items(nested))[:64],
                     depth + 1)

    def scan(items, depth):
        nonlocal loss, pos, junk
        for key, value in items[:128]:
            if key in _canon_fields and depth == 0:
                continue
            key_forms = forms(key)
            plain = {f for f in key_forms
                     if not f.startswith("@")}
            forged = {f[1:] for f in key_forms
                      if f.startswith("@")}
            if plain & {"pass", "pwd", "passwd", "password",
                        "passphrase", "passcode"}:
                junk = True
                continue
            if forged & _authority:
                junk = True
                continue
            bound = plain & (_LOSS_TWIN_KEYS | _POS_TWIN_KEYS)
            if bound:
                claim = _count_dressed(value)
                if claim is None:
                    junk = True
                elif bound & _LOSS_TWIN_KEYS:
                    loss = claim if loss is None \
                        else max(loss, claim)
                else:
                    pos = claim if pos is None \
                        else max(pos, claim)
                continue
            if depth < 3:
                scan_value(value, depth)

    try:
        stored = object.__getattribute__(proposal, "__dict__")
    except Exception:  # noqa: BLE001
        stored = {}
    if isinstance(stored, dict):
        scan([(k, v) for k, v in dict.items(stored)
              if k not in ("consecutive_losses",
                           "open_positions")][:128], 0)
    return loss, pos, junk


def _container_items15(value):
    """Stored items of a mapping dress (risk15b): dict,
    mappingproxy and ChainMap all carry the same stored
    dissent; a lying/unreadable mapping is junk (None
    with the caller treating dict-like failure closed
    only where a mapping was claimed)."""
    if type(value) is dict:
        return list(dict.items(value))[:64]
    if type(value).__name__ in ("mappingproxy", "ChainMap"):
        try:
            items = list(value.items())[:64]
            again = list(value.items())[:64]
        except Exception:  # noqa: BLE001
            return []
        return items if items == again else []
    return None


def _snapshot_proposal(proposal: DeskProposal) -> DeskProposal:
    """An independent EXACT copy of a proposal.  The desk/ledger
    never hold the caller's object: mutating it after PROPOSE
    moved the active entry away, so a duplicate thesis stacked
    past conflict + cap accounting, and a mutated ledger tp1
    forged the missed-review verdict (size4 slice B aliasing).
    Exact type + exact field values (web5c): a DeskProposal
    subclass overriding degenerate_reason/tp1_r classified a
    wrong-side stop LOW, a lying str forged the playbook
    identity, and a lying float moved the entry — the snapshot
    reads every field once into plain str/float/bool/list,
    junk preserved as a small unreadable marker."""
    def _num(v):
        f = _fin(v)
        return f if f is not None else float("nan")

    def _text(v):
        exact = _exact_str(v)
        return exact if exact is not None else v

    def _int(v):
        c = _count(v)
        if c is not None:
            return c
        f = _fin(v)
        return int(f) if f is not None and f == int(f) \
            and abs(f) <= 10 ** 9 else _num(v)

    def _flag(v):
        return v if type(v) is bool else "unreadable"

    _unstable = object()

    def _stable(name):
        """Read a field twice: a property answering None then
        a wrong-side price (web6c TOCTOU) is unstable evidence,
        never whichever read the snapshot happened to take."""
        a = getattr(proposal, name)
        b = getattr(proposal, name)
        if a is b:
            return a
        if isinstance(a, str) and isinstance(b, str):
            return a if str.__str__(a) == str.__str__(b) \
                else _unstable
        if isinstance(a, (list, tuple)) \
                and isinstance(b, (list, tuple)):
            try:
                ai = [a[i] for i in range(len(a))] \
                    if type(a) in (list, tuple) else None
                bi = [b[i] for i in range(len(b))] \
                    if type(b) in (list, tuple) else None
            except Exception:  # noqa: BLE001
                return _unstable
            return a if ai is not None and ai == bi else _unstable
        fa, fb = _fin(a), _fin(b)
        if fa is not None and fb is not None:
            return a if fa == fb else _unstable
        if type(a) is float and type(b) is float \
                and math.isnan(a) and math.isnan(b):
            return a
        return a if type(a) is type(b) and a == b else _unstable

    _names = (
        "playbook", "direction", "entry", "stop", "tp1", "tp2",
        "tp3", "score", "asym_score", "htf_agrees",
        "is_first_test", "opposing_zone", "attainable_r",
        "in_killzone", "consecutive_losses", "open_positions",
        "invalidation", "invalidation_level", "session",
        "regime", "confluence_pieces", "lower_tf_confirmed",
        "lower_tf_measured", "first_touch_declared", "spread")
    # Exact type: plain instance attributes, no property can
    # answer differently on a second read — single read keeps
    # the 20k-evaluate flood path at base cost (web6c).
    _f = {name: (getattr(proposal, name)
                 if type(proposal) is DeskProposal
                 else _stable(name)) for name in _names}
    pieces = _f["confluence_pieces"]
    if isinstance(pieces, list):
        raw = [list.__getitem__(pieces, i)
               for i in range(min(list.__len__(pieces), 257))]
        if list.__len__(pieces) > 256:
            raw = raw[:257]
    elif isinstance(pieces, tuple):
        raw = [tuple.__getitem__(pieces, i)
               for i in range(min(tuple.__len__(pieces), 257))]
    else:
        raw = pieces
    if isinstance(raw, list):
        raw = [_text(x) if isinstance(x, str) else x for x in raw]
    # Risk14b: synonym/nested count twins bind over the
    # canonical counts (the wider claim governs); junk twin
    # evidence makes the count unreadable, never zero.
    _loss_twin, _pos_twin, _twin_junk = \
        _twin_count_claims(proposal)
    for _name, _claim in (("consecutive_losses", _loss_twin),
                          ("open_positions", _pos_twin)):
        if _claim is not None:
            _canon = _count_dressed(_f[_name])
            _f[_name] = _claim if _canon is None \
                else max(_canon, _claim)
        elif _twin_junk:
            _f[_name] = float("nan")
    _snap14 = DeskProposal(
        playbook=_text(_f["playbook"]),
        direction=_int(_f["direction"]),
        entry=_num(_f["entry"]), stop=_num(_f["stop"]),
        tp1=None if _f["tp1"] is None else _num(_f["tp1"]),
        tp2=None if _f["tp2"] is None else _num(_f["tp2"]),
        tp3=None if _f["tp3"] is None else _num(_f["tp3"]),
        score=_num(_f["score"]),
        asym_score=(None if _f["asym_score"] is None
                    else _num(_f["asym_score"])),
        htf_agrees=_flag(_f["htf_agrees"]),
        is_first_test=_flag(_f["is_first_test"]),
        opposing_zone=_text(_f["opposing_zone"]),
        attainable_r=(None if _f["attainable_r"] is None
                      else _num(_f["attainable_r"])),
        in_killzone=_flag(_f["in_killzone"]),
        consecutive_losses=_int(_f["consecutive_losses"]),
        open_positions=_int(_f["open_positions"]),
        invalidation=_text(_f["invalidation"]),
        invalidation_level=_num(_f["invalidation_level"]),
        session=_text(_f["session"]),
        regime=_text(_f["regime"]),
        confluence_pieces=raw,
        lower_tf_confirmed=_flag(_f["lower_tf_confirmed"]),
        lower_tf_measured=_flag(_f["lower_tf_measured"]),
        first_touch_declared=_flag(_f["first_touch_declared"]),
        spread=_num(_f["spread"]))
    # Geo14b exact sidecar: Fraction/Decimal geometry
    # hairs survive the float snapshot for floor/spacing
    # judging (tp1 a hair under 1.50R classified LOW).
    _exact_side14 = {}
    for _name14 in ("entry", "stop", "tp1", "tp2", "tp3",
                    "spread", "attainable_r",
                    "invalidation_level"):
        if _exact_typed14(_f.get(_name14)):
            _ev14 = _exact14(_f[_name14])
            if _ev14 is not None:
                _exact_side14[_name14] = _ev14
    if _exact_side14:
        _snap14._geo14_exact = _exact_side14
    return _snap14


@dataclass
class RiskAssessment:
    """The desk's risk class for one proposal, with the named
    factors that produced it.  Every factor names its grounded
    source in the module docstring — no factor is invented."""
    risk_class: str
    factors: list[str] = field(default_factory=list)
    reason: str = ""


# --- geo15b: chunked/NATO/braille dissent, forged
# authority and bare pass/pwd dress beside chase/ladder/
# rung consumers.  Round14 decoders bound a single
# encoded token; chunked separators (_ . / : ; |) inside
# b64/hex/b32/b32hex, NATO alfa/whisky spellings and
# separated braille cells of the same dissent proceeded /
# planned / banked / ordered, forged official_/verified_/
# genuine_/actual_ + connected/healthy/ok/filled/
# confirmed/demo twins minted pass beside a fill, and
# container stored dissent (deque/mappingproxy/ChainMap)
# was ignored.  Honest pass_rate/pwd_index, session/pin
# telemetry and registry names stand.
_G15_DISSENT = frozenset({
    "disconnected", "withheld", "unfilled",
    "missed", "stale", "dead", "invalid", "void",
    "lapsed", "aborted", "abort", "expired", "cancelled",
    "canceled", "chase", "wait", "away", "refused",
    "halted", "blocked", "veto", "vetoed", "rejected",
    "denied", "breached", "whiffed", "fumbled"})
_G15_COMPACT = frozenset({
    "zonefailed", "failedzone", "levelbroken", "chasecap",
    "toofar", "belowfloor", "ladderspacing", "retestonly",
    "limitonly", "waitforretest", "pullbackonly",
    "movedaway", "priceleft", "outofreach", "pastentry",
    "nolongervalid", "standdown", "passonentry",
    "feeddisconnected", "disconnectedfeed",
    "quotesfrozen", "linksevered", "connectionlost",
    "connectiondropped", "connectionsevered",
    "feeddown", "donottake", "donotuse", "donotmirror",
    "donottrade", "ordernotfilled",
    "orderwasnotfilled", "notfilled", "nottaken",
    "mirroroff", "notrade", "marketclosed",
    "signalexpired", "alreadyfilled", "entrymissed",
    "entrygone", "targetalreadyreached"})
_G15_NATO = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whisky": "w", "whiskey": "w", "xray": "x",
    "yankee": "y", "zulu": "z", "underscore": "_"}
_G15_BRAILLE = str.maketrans(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵",
    "abcdefghijklmnopqrstuvwxyz")
_G15_CACHE = {}
_G15_SEAL = object()


def _g15_decode_candidates(text):
    """Decoded readings of chunked/encoded dress."""
    import base64 as _b64
    import re as _re
    out = []
    dechunked = _re.sub(r"[\s_./:;|-]+", "", text.strip())
    cands = {text.strip(), dechunked}
    cands.update(_re.findall(r"[A-Za-z0-9+/=_.\-:;|]{4,}",
                             text))
    for cand in cands:
        core = _re.sub(r"[\s_./:;|-]+", "", cand)
        core = core.replace("=", "")
        if len(core) < 4 or len(core) > 512:
            continue
        tries = []
        if _re.fullmatch(r"[0-9a-fA-F]+", core) \
                and len(core) % 2 == 0:
            tries.append(lambda c=core: bytes.fromhex(c))
        if _re.fullmatch(r"[A-Za-z0-9+/]+", core):
            padded = core + "=" * (-len(core) % 4)
            tries.append(lambda c=padded:
                         _b64.b64decode(c, validate=True))
        if _re.fullmatch(r"[A-Z2-7]+", core.upper()):
            padded = core.upper() + "=" * (-len(core) % 8)
            tries.append(lambda c=padded:
                         _b64.b32decode(c))
        if _re.fullmatch(r"[0-9A-V]+", core.upper()):
            padded = core.upper() + "=" * (-len(core) % 8)
            tries.append(lambda c=padded:
                         _b64.b32hexdecode(c))
        for decode in tries:
            try:
                raw = decode()
            except Exception:  # noqa: BLE001,S112 - dress
                continue
            try:
                word = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112 - dress
                continue
            # A decoded reading binds only on the dissent
            # vocabulary charset; blind decodings of honest
            # names manufacture gibberish, never a verdict.
            if word and _re.fullmatch(
                    r"[A-Za-z_][A-Za-z_ ]*", word):
                out.append(word.lower())
    return out


_AUTHORITY16 = ("official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially")

def _readings16(text, _depth=0):
    """Round16 readings (geo16b): single births
    (b85/a85/uu/morse/NATO/punycode/caesar/rot13/
    reversed/atbash), seam-chunked (_ . / : ; |)
    b85/a85/uu rejoined by seam-strip and interval-seam
    removal (a natural seam char in the body survives),
    and double dress -- a decoded/transformed layer
    that is itself encoded decodes one more bounded
    round.  Canonical re-encode only; readings bind
    only on dissent/secret/authority vocabulary
    downstream, so honest telemetry stands."""
    import base64 as _b64
    import binascii as _bin
    import re as _re
    if not isinstance(text, str) or not text \
            or len(text) > 2048:
        return []
    text = str.__str__(text)
    out, seen = [], set()
    _vocab16 = {
        "halted", "halt", "refused", "refusal", "vetoed",
        "denied", "blocked", "paused", "disabled",
        "revoked", "forbidden", "unfilled", "donottrade",
        "missed", "stale", "dead", "invalid", "void",
        "lapsed", "aborted", "expired", "cancelled",
        "canceled", "rejected", "breached", "password",
        "passwd", "passphrase", "passcode", "pass", "pwd",
        "secret", "token", "credential", "credentials",
        "apikey", "bearer", "auth", "official", "verified",
        "genuine", "actual", "authenticated", "certified",
        "endorsed", "approved", "legitimate", "trusted",
        "real", "true", "valid", "confirmed", "canonical",
        "authoritative", "accredited", "attested",
        "sanctioned", "vetted", "proven", "recognized",
        "recognised", "validated", "authorised",
        "authorized", "authentic", "definitive", "legit",
        "officially", "direction", "entry", "stop",
        "volume", "ticket", "retcode", "filled", "demo",
        "live", "connected", "healthy", "ok", "accepted",
        "executed", "placed", "done", "success", "failed",
        "price", "spread", "margin", "leverage", "login",
        "server", "side", "bias", "verdict", "decision",
        "outcome", "status", "take", "signal",
        "passed", "floorfailed", "belowfloor",
        "geometryfailed", "setupisdead", "verdictrefused",
        "shadowonly", "halttrading", "notauthorized",
        "mustnotexecute", "ownervetoed", "target",
        "account", "broker", "terminal", "fill", "score",
        "trade", "order", "alert", "placement", "gold",
        "xauusd", "eligible", "authority", "trademode",
        "isdemo", "islive", "isreal", "killswitch",
        "notrade", "skip", "wait", "away", "chase",
        "geometry", "session", "range", "close", "too"}

    def add(value, prefix="", suffix=""):
        if isinstance(value, bytes):
            try:
                value = value.decode("utf-8", "strict")
            except Exception:  # noqa: BLE001 - gibberish
                return
        if not value or len(value) < 3 or not any(
                c.isalpha() for c in value) or not all(
                c.isprintable() or c.isspace()
                for c in value):
            return
        for cand in (value, prefix + value + suffix):
            if cand != text and cand not in seen \
                    and len(out) < 160:
                seen.add(cand)
                out.append(cand)

    def _decodes_alpha(cand):
        # A layer worth recursing into / a caesar shift
        # worth keeping: it canonical-decodes (seam
        # rejoined) to printable alpha text.
        variants = [cand, _re.sub(r"[\s_./:;|]+", "", cand)]
        for sep in "_./:;|":
            if sep in cand:
                for width in range(2, 9):
                    pos = list(range(width, len(cand),
                                     width + 1))
                    if pos and all(cand[q] == sep
                                   for q in pos):
                        variants.append("".join(
                            c for i, c in enumerate(cand)
                            if i not in set(pos)))
        for variant in dict.fromkeys(variants):
            compact = _re.sub(r"\s+", "", variant)
            if not 4 <= len(compact) <= 1024:
                continue
            raws = []
            for dec, enc in ((_b64.b85decode,
                              _b64.b85encode),
                             (_b64.a85decode,
                              _b64.a85encode)):
                try:
                    raw = dec(compact.encode(
                        "ascii", "strict"))
                    if enc(raw).decode() == compact:
                        raws.append(raw)
                except Exception:  # noqa: BLE001,S110
                    pass
            try:
                raw = _bin.a2b_uu(compact.encode())
                if _bin.b2a_uu(raw).decode().strip() \
                        == compact:
                    raws.append(raw)
            except Exception:  # noqa: BLE001,S110
                pass
            body = compact.rstrip("=")
            if len(body) >= 4 and all(
                    c.isalnum() or c in "+/_-"
                    for c in body):
                try:
                    raw = _b64.urlsafe_b64decode(
                        body + "=" * (-len(body) % 4))
                    if _b64.b64encode(raw).decode(
                    ).rstrip("=") == body:
                        raws.append(raw)
                except Exception:  # noqa: BLE001,S110
                    pass
            for raw in raws:
                try:
                    decoded = raw.decode("utf-8", "strict")
                except Exception:  # noqa: BLE001,S112
                    continue
                if decoded and all(
                        c.isprintable() or c.isspace()
                        for c in decoded) and (
                        set(_re.findall(
                            r"[a-z]+", decoded.lower()))
                        & _vocab16 or "".join(
                            c for c in decoded.lower()
                            if c.isalnum()) in _vocab16):
                    return True
        return False

    # Candidate bases with their surrounding text, so a
    # dressed head beside a plain stem (or a plain head
    # beside a dressed stem) reads substituted in place.
    bases = [(text, "", "")]
    for match in _re.finditer(r"\S+", text):
        if match.group(0) != text:
            bases.append((match.group(0),
                          text[:match.start()],
                          text[match.end():]))
    for sep in ("_", " ", "-", "="):
        if sep in text:
            head, tail = text.rsplit(sep, 1)
            bases.append((head, "", sep + tail))
            bases.append((tail, head + sep, ""))
            head, tail = text.split(sep, 1)
            bases.append((head, "", sep + tail))
            bases.append((tail, head + sep, ""))
    cands = []
    for cand, prefix, suffix in bases:
        cands.append((cand, prefix, suffix))
        stripped = _re.sub(r"[\s_./:;|]+", "", cand)
        if stripped != cand:
            cands.append((stripped, prefix, suffix))
        for sep in "_./:;|":
            if sep not in cand:
                continue
            for width in range(2, 9):
                pos = list(range(width, len(cand),
                                 width + 1))
                if pos and all(cand[p] == sep for p in pos):
                    cands.append(("".join(
                        c for i, c in enumerate(cand)
                        if i not in set(pos)),
                        prefix, suffix))
    for cand, prefix, suffix in dict.fromkeys(cands):
        compact = _re.sub(r"\s+", "", cand)
        if 4 <= len(compact) <= 1024:
            for dec, enc in ((_b64.b85decode,
                              _b64.b85encode),
                             (_b64.a85decode,
                              _b64.a85encode)):
                try:
                    raw = dec(compact.encode(
                        "ascii", "strict"))
                    if enc(raw).decode() == compact:
                        add(raw, prefix, suffix)
                except Exception:  # noqa: BLE001,S110
                    pass
            for raw_cand in (cand, compact):
                try:
                    raw = _bin.a2b_uu(raw_cand.encode())
                    if _bin.b2a_uu(raw).decode().strip() \
                            == raw_cand.strip():
                        add(raw, prefix, suffix)
                except Exception:  # noqa: BLE001,S110
                    pass
            body = compact.rstrip("=")
            if len(body) >= 4 and all(
                    c.isalnum() or c in "+/_-"
                    for c in body):
                try:
                    raw = _b64.urlsafe_b64decode(
                        body + "=" * (-len(body) % 4))
                    if _b64.b64encode(raw).decode(
                    ).rstrip("=") == body or \
                            _b64.urlsafe_b64encode(
                                raw).decode().rstrip("=") \
                            == body:
                        add(raw, prefix, suffix)
                except Exception:  # noqa: BLE001,S110
                    pass
            upper = compact.upper().rstrip("=")
            if len(upper) >= 8 and all(
                    c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
                    for c in upper):
                try:
                    raw = _b64.b32decode(
                        upper + "=" * (-len(upper) % 8))
                    if _b64.b32encode(raw).decode(
                    ).rstrip("=") == upper:
                        add(raw, prefix, suffix)
                except Exception:  # noqa: BLE001,S110
                    pass
            if len(compact) >= 8 and len(compact) % 2 == 0 \
                    and all(c in "0123456789abcdefABCDEF"
                            for c in compact):
                try:
                    add(bytes.fromhex(compact),
                        prefix, suffix)
                except Exception:  # noqa: BLE001,S110
                    pass
        for tok in _re.findall(
                r"xn--[A-Za-z0-9=+_-]+", cand,
                _re.IGNORECASE):
            try:
                decoded = tok.encode("ascii").decode(
                    "idna")
                add(decoded, prefix, suffix)
                add(decoded.translate(str.maketrans({
                    "а": "a", "с": "c", "е": "e",
                    "о": "o", "р": "p", "х": "x",
                    "у": "y", "і": "i", "ј": "j",
                    "ѕ": "s", "һ": "h", "к": "k",
                    "м": "m", "т": "t", "в": "b",
                    "н": "h"})), prefix, suffix)
            except Exception:  # noqa: BLE001,S110
                pass
            core = tok[4:].rstrip("-")
            if core:
                add(core.replace("-", "_"), prefix, suffix)
                add(core, prefix, suffix)
    # Transforms of each base: reversed/atbash/rot13
    # and every caesar shift (both-case and lower-only
    # over an encoded layer).  A plain-alpha transform
    # keeps only vocabulary readings -- honest prose
    # shifts to gibberish, never a verdict, and the
    # flood would drown every downstream judge.
    for cand, prefix, suffix in dict.fromkeys(bases):
        if not 3 <= len(cand) <= 512:
            continue
        for _trans16 in (
                cand[::-1],
                cand.translate(str.maketrans(
                    "abcdefghijklmnopqrstuvwxyz"
                    "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                    "zyxwvutsrqponmlkjihgfedcba"
                    "ZYXWVUTSRQPONMLKJIHGFEDCBA")),
                cand.translate(str.maketrans(
                    "abcdefghijklmnopqrstuvwxyz"
                    "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                    "nopqrstuvwxyzabcdefghijklm"
                    "NOPQRSTUVWXYZABCDEFGHIJKLM"))):
            _tcompact16 = "".join(
                c for c in _trans16.casefold()
                if c.isalnum())
            if _tcompact16 in _vocab16 or any(
                    tok in _vocab16 for tok in
                    _re.findall(r"[a-z]+",
                                _trans16.casefold())) \
                    or _decodes_alpha(_trans16):
                add(_trans16, prefix, suffix)
        if _depth == 0 and len(cand) <= 64 and any(
                c.isalpha() for c in cand) and not (
                cand.isalpha() is False
                and all(c.isalnum() or c in " _-="
                        for c in cand)
                and any(c in " _-=" for c in cand)):
            for shift in range(1, 26):
                if shift == 13:
                    continue
                _shifted16 = cand.translate(str.maketrans(
                    "abcdefghijklmnopqrstuvwxyz"
                    "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                    "".join(chr((i - shift) % 26 + 97)
                            for i in range(26))
                    + "".join(chr((i - shift) % 26 + 65)
                              for i in range(26))))
                if (cand.isalpha()
                        and _shifted16.casefold()
                        in _vocab16) or (
                        not cand.isalpha()
                        and (_shifted16.isalpha()
                             or _decodes_alpha(
                                 _shifted16))):
                    add(_shifted16, prefix, suffix)
                if any(not c.isalnum() and c not in " _-"
                       for c in cand):
                    _shifted16 = cand.translate(
                        str.maketrans(
                            "abcdefghijklmnopqrstuvwxyz",
                            "".join(
                                chr((i - shift) % 26 + 97)
                                for i in range(26))))
                    if _shifted16.isalpha() \
                            or _decodes_alpha(_shifted16):
                        add(_shifted16, prefix, suffix)
    # Morse/NATO runs read in place.
    morse = {
        ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
        ".": "e", "..-.": "f", "--.": "g", "....": "h",
        "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
        "--": "m", "-.": "n", "---": "o", ".--.": "p",
        "--.-": "q", ".-.": "r", "...": "s", "-": "t",
        "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
        "-.--": "y", "--..": "z"}
    norm = text.translate(str.maketrans({
        "·": ".", "•": ".", "∙": ".",
        "−": "-", "–": "-", "—": "-"}))
    for match in _re.finditer(
            r"[.\-]+(?:\s*[/|]\s*[.\-]+|\s+[.\-]+)+",
            norm):
        parts = [p for p in _re.split(
            r"[\s/|]+", match.group(0)) if p]
        if len(parts) >= 3 and all(
                p in morse for p in parts):
            word = "".join(morse[p] for p in parts)
            add(word, text[:match.start()],
                text[match.end():])
    nato = {
        "alfa": "a", "alpha": "a", "bravo": "b",
        "charlie": "c", "delta": "d", "echo": "e",
        "foxtrot": "f", "golf": "g", "hotel": "h",
        "india": "i", "juliett": "j", "juliet": "j",
        "kilo": "k", "lima": "l", "mike": "m",
        "november": "n", "oscar": "o", "papa": "p",
        "quebec": "q", "romeo": "r", "sierra": "s",
        "tango": "t", "uniform": "u", "victor": "v",
        "whiskey": "w", "whisky": "w", "xray": "x",
        "yankee": "y", "zulu": "z"}
    words = [(m.group(0).lower(), m.start(), m.end())
             for m in _re.finditer(r"[A-Za-z]+", text)]
    run = []
    for word, start, end in words + [("", len(text),
                                      len(text))]:
        if word in nato:
            run.append((nato[word], start, end))
            continue
        if len(run) >= 3:
            add("".join(c for c, _, _ in run),
                text[:run[0][1]], text[run[-1][2]:])
        run = []
    # Double dress: an encoded-looking layer decodes
    # one more bounded round.
    if _depth < 2:
        for layer in [v for v in out if 4 <= len(v) <= 512
                      and (any(not c.isalnum()
                               and c not in " _-"
                               for c in v)
                           or (any(c.isupper() for c in v)
                               and any(c.islower()
                                       for c in v)))
                      and _decodes_alpha(v)][:40]:
            for deep in _readings16(layer, _depth + 1):
                add(deep)
    return out


def _g15_readings(text):
    import re as _re
    readings = {text.lower()}
    braille = text.translate(_G15_BRAILLE)
    if braille != text:
        readings.add(braille.lower())
        readings.add(_re.sub(r"[\s_./:;|-]+", "",
                             braille.lower()))
    tokens = _re.findall(r"[a-z]+", text.lower())
    run = []
    for tok in tokens + [""]:
        if tok in _G15_NATO:
            run.append(_G15_NATO[tok])
        elif run:
            if len(run) >= 2:
                readings.add("".join(run))
            run = []
    for decoded in _g15_decode_candidates(text):
        readings.add(decoded)
        # One more layer: chunked encoding of a blob, or
        # NATO/braille inside the decoded reading.
        readings.update(_g15_decode_candidates(decoded))
        sub = _re.findall(r"[a-z]+", decoded)
        if sub and all(t in _G15_NATO for t in sub):
            readings.add("".join(_G15_NATO[t] for t in sub))
    # Geo16b round16 readings: births, seam-chunked and
    # double dress, transformed authority beside a stem.
    for _reading16 in _readings16(text):
        readings.add(_reading16.lower())
    return readings


# Geo18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside geometry stems,
# mixed ~*# seams and varying-width chunking around
# b85/a85/uu/b64/b32/b32hex/hex bodies, chunk-reversed
# bodies, transform-of-encoded dress (caesar/atbash/
# reversed/rot13/rot47), qp/hexpair/0x/codepoint
# (dec/bin/oct) bodies, doubled/skeleton/pig-latin/
# letter-spaced word dress, morse ~*#:\ separators
# incl. the underscore code, punycode homoglyphs and
# dressed secret assignments.  Canonical re-encode
# only, judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# real/official/sealed/decreed volume / sworn session /
# guaranteed range / registered_agent / xn--mnchen-3ya /
# session_open and registry names read as themselves.
_GEO18_AUTH = frozenset((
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
_GEO18_STEM = frozenset((
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_GEO18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_GEO18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside")
_GEO18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_GEO18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session")))
_GEO18_HONEST_PAIR = _GEO18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "session", "range", "agent"))
_GEO18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_GEO18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _geo18_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;| ~*#/:."):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for widths in ((2, 3), (3, 2)):
        seams = []
        pos = 0
        k = 0
        while pos < len(body):
            pos += widths[k % 2]
            if pos < len(body):
                seams.append(pos)
                pos += 1
            k += 1
        if seams and all(body[i] in ",;| ~*#/:."
                         for i in seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _geo18_decodes(cand):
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
    return out


def _geo18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _geo18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _geo18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_GEO18_FOLD))
            out.add(decoded.translate(
                _GEO18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _geo18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _geo18_dechunk(token):
        for word in _geo18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _geo18_dechunk(word):
                for word2 in _geo18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _geo18_transforms(low):
            out.add(word)
    return out


def _geo18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _GEO18_MORSE for p in parts):
            return "".join(_GEO18_MORSE[p] for p in parts)
    return ""


def _geo18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if any(a in _GEO18_AUTH and b in _GEO18_STEM
               and (a, b) not in _GEO18_HONEST_PAIR
               for a, b in pairs):
            return True
        for a in _GEO18_AUTH:
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _GEO18_STEM and (
                        a, rest) not in _GEO18_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _GEO18_DISSENT
                or compact in _GEO18_DISSENT
                or any(p in reading
                       for p in _GEO18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _GEO18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _GEO18_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 6
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False



def _geo18_transforms_case(word):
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

def _geo18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _geo18_judge_reading(
            low, True, prose, secret_only)
    if _geo18_extra_bad(text, prose, secret_only):
        return True
    if len(text) > 512:
        return _geo18_judge_reading(
            low, True, prose, secret_only)
    if _geo18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _geo18_morse_reading(text.strip())
    if morse and _geo18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _geo18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _geo18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _geo18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_geo18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _geo18_transforms(
                            word.lower()):
                        if _geo18_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ~*#:")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _geo18_transforms_case(
                        cand_body):
                    for word in _geo18_decodes(twin):
                        if _geo18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _geo18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _geo18_transforms(body):
                    for word in _geo18_decodes(twin):
                        if _geo18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _geo18_token_readings(label):
            if _geo18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_geo18_token_readings(t)
                    for t in tokens]
        if not secret_only and any(
                r & _GEO18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _GEO18_AUTH
                    and tails & _GEO18_STEM):
                pair = (next(iter(heads & _GEO18_AUTH)),
                        next(iter(tails & _GEO18_STEM)))
                if pair not in _GEO18_HONEST_PAIR:
                    return True
            if not secret_only and any(
                    h + t in _GEO18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if heads & _GEO18_SECRET and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}):
                return True
    elif len(tokens) == 1:
        for reading in _geo18_token_readings(tokens[0]):
            if reading != low and _geo18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _geo18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_GEO18_SKEL = {}
for _w in (_GEO18_AUTH | _GEO18_STEM | _GEO18_DISSENT
           | _GEO18_SECRET):
    _sk = _geo18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _GEO18_SKEL and _GEO18_SKEL[_sk] != _w:
            _GEO18_SKEL[_sk] = ""
        else:
            _GEO18_SKEL[_sk] = _w
_GEO18_SKEL = {k: v for k, v in _GEO18_SKEL.items() if v}
_GEO18_VOCAB = (_GEO18_AUTH | _GEO18_STEM
                | _GEO18_DISSENT | _GEO18_SECRET)


def _geo18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _GEO18_VOCAB or not word.isalpha():
        return ""
    hit = _GEO18_SKEL.get(word, "")
    if hit:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _GEO18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _GEO18_VOCAB:
            return cand
    return ""


def _geo18_codepoint_readings(text):
    """qp / hexpair / 0xhex / dec / bin / oct body
    readings (printable ASCII only)."""
    import re as _re
    out = []
    body = text.strip()
    if not 4 <= len(body) <= 512:
        return out
    raw = b""
    if _re.fullmatch(r"(=[0-9a-fA-F]{2})+", body):
        raw = bytes(int(body[i + 1:i + 3], 16)
                    for i in range(0, len(body), 3))
    elif _re.fullmatch(
            r"[0-9a-fA-F]{2}([:\-][0-9a-fA-F]{2})+", body):
        raw = bytes(int(p, 16)
                    for p in _re.split(r"[:\-]", body))
    elif _re.fullmatch(r"0[xX][0-9a-fA-F]+", body) \
            and len(body) % 2 == 0:
        raw = bytes.fromhex(body[2:])
    if raw:
        try:
            word = raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if word and word.isprintable():
            out.append(word.lower())
        return out
    for pattern, base in (
            (r"\d{2,3}([ ,]\d{2,3})+", 10),
            (r"[01]{8}([ ][01]{8})+", 2),
            (r"[0-7]{2,3}([ ][0-7]{2,3})+", 8)):
        if _re.fullmatch(pattern, body):
            vals = [int(p, base)
                    for p in _re.split(r"[ ,]", body) if p]
            if vals and all(32 <= v <= 126 for v in vals):
                word = "".join(chr(v) for v in vals).lower()
                if word not in out:
                    out.append(word)
    return out


def _geo18_morse18_reading(text):
    """Morse with round18 separators and the underscore
    code (dash written as underscore)."""
    body = text.strip()
    for sep in ("~", "*", "#", ":", "\\", "¦", "｜"):
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) < 3:
            continue
        norm = [p.replace("_", "-") for p in parts]
        if all(p in _GEO18_MORSE for p in norm):
            return "".join(_GEO18_MORSE[p] for p in norm)
    return ""


def _geo18_chunkrev_bodies(text):
    out = []
    body = text.strip()
    for sep in ",;|~*#":
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) >= 3 and all(parts):
            joined = "".join(parts[::-1])
            if 4 <= len(joined) <= 512 \
                    and joined not in out:
                out.append(joined)
    return out


def _geo18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _geo18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _geo18_codepoint_readings(token):
        out.add(word)
    morse = _geo18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _geo18_chunkrev_bodies(token):
        for word in _geo18_decodes(body):
            out.add(word.lower())
            for word2 in _geo18_decodes(word):
                out.add(word2.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 8 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _geo18_transforms_case(cand):
                for word in _geo18_decodes(twin):
                    out.add(word.lower())
    return out


def _geo18_extra_bad(text, prose, secret_only):
    """Round18-only dress the geo17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_geo18_word_variant(t) or t for t in toks]
        if mapped != toks and _geo18_judge_reading(
                " ".join(mapped), False, prose,
                secret_only):
            return True
        # Letter-spaced runs collapse to one word.
        parts = _re.split(r"[_\.\s]+", low.strip())
        collapsed = []
        run = []
        for part in parts + [""]:
            if len(part) == 1 and part.isalpha():
                run.append(part)
                continue
            if len(run) >= 3:
                collapsed.append("".join(run))
            elif run:
                collapsed.extend(run)
            run = []
            if part:
                collapsed.append(part)
        if collapsed != parts and _geo18_judge_reading(
                " ".join(collapsed), False, prose,
                secret_only):
            return True
    # Codepoint body whole, and as a secret label head.
    for word in _geo18_codepoint_readings(text):
        if _geo18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_geo18_codepoint_readings(head))
            heads.add(_geo18_morse18_reading(head))
            heads |= _geo18_token_extra(head.strip())
            if heads & _GEO18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _geo18_morse18_reading(text)
    if morse and _geo18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Dressed head / dressed tail twin across one seam:
    # codepoint or transform-of-encoded head beside a
    # plain stem, and vice versa.
    if not secret_only and text.count("_") <= 8:
        for i, ch in enumerate(text):
            if ch != "_":
                continue
            head, tail = text[:i], text[i + 1:]
            if not head or not tail or len(head) > 160                     or len(tail) > 160:
                continue
            if head.isalpha() and tail.isalpha():
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _geo18_token_extra(head.strip())
            heads |= set(_geo18_codepoint_readings(head))
            tails = _geo18_token_extra(tail.strip())
            tails |= set(_geo18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            if any(a in _GEO18_AUTH and b in _GEO18_STEM
                   and (a, b) not in _GEO18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower()) \
                and "".join(letters) in _GEO18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _geo18_chunkrev_bodies(text):
        for word in _geo18_decodes(body):
            if _geo18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _geo18_decodes(word):
                if _geo18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _geo18_transforms_case(body):
                for word in _geo18_decodes(twin):
                    if _geo18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Geo17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_GEO17_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped"))
_GEO17_STEM = frozenset((
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_GEO17_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_GEO17_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside")
_GEO17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_GEO17_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session")))
_GEO17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_GEO17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _geo17_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;| "):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _geo17_decodes(cand):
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
    return out


def _geo17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _geo17_token_readings(token):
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
            out.add(decoded.translate(_GEO17_FOLD))
            out.add(decoded.translate(
                _GEO17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _geo17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _geo17_dechunk(token):
        for word in _geo17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _geo17_dechunk(word):
                for word2 in _geo17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _geo17_transforms(low):
            out.add(word)
    return out


def _geo17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _GEO17_MORSE for p in parts):
            return "".join(_GEO17_MORSE[p] for p in parts)
    return ""


def _geo17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if any(a in _GEO17_AUTH and b in _GEO17_STEM
               and (a, b) not in _GEO17_HONEST_PAIR
               for a, b in pairs):
            return True
        for a in _GEO17_AUTH:
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _GEO17_STEM and (
                        a, rest) not in _GEO17_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _GEO17_DISSENT
                or compact in _GEO17_DISSENT
                or any(p in reading
                       for p in _GEO17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _GEO17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _GEO17_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 6
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False



def _geo17_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1]))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out

def _geo17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _geo17_judge_reading(
            low, True, prose, secret_only)
    if _geo17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _geo17_morse_reading(text.strip())
    if morse and _geo17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _geo17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _geo17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _geo17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_geo17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _geo17_transforms(
                            word.lower()):
                        if _geo17_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _geo17_transforms_case(
                        cand_body):
                    for word in _geo17_decodes(twin):
                        if _geo17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _geo17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _geo17_transforms(body):
                    for word in _geo17_decodes(twin):
                        if _geo17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _geo17_token_readings(label):
            if _geo17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_geo17_token_readings(t)
                    for t in tokens]
        if not secret_only and any(
                r & _GEO17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _GEO17_AUTH
                    and tails & _GEO17_STEM):
                pair = (next(iter(heads & _GEO17_AUTH)),
                        next(iter(tails & _GEO17_STEM)))
                if pair not in _GEO17_HONEST_PAIR:
                    return True
            if not secret_only and any(
                    h + t in _GEO17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if heads & _GEO17_SECRET and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}):
                return True
    elif len(tokens) == 1:
        for reading in _geo17_token_readings(tokens[0]):
            if reading != low and _geo17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


# Geo19 round19 dress: authority-19 synonyms
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/designated/
# appointed/declared/hallowed/exalted/entrusted/
# delegated) beside geometry stems (ok/filled/healthy/
# demo/connected/live/sl/tp/target/stop/price/atr/risk/
# lots and geometry18 list) in either order, camel and
# phrase dress; new seams ^%& +?@ and quote/bullet/
# middot/en-em-dash/tab rotating chunked around
# b64/hex/b32/b32hex/b85/a85/uu bodies, bracket-wrapped
# and angle-seamed chunks, alternating underscore-dash-
# dot seams; keyboard-shift (row-edge aware),
# progressive-caesar, vigenere (gold/key/devon/reader/
# swing), xor hex/b64, piece-reversed chunks,
# interleaved-junk / adjacent-transposition / suffix /
# repeated word dress, spelled-letter (cee_el_oh_ess_ee)
# and NATO spellings, morse dit/dah + 0/1 + plus-equals
# code, base58/base62/crockford/z85 bodies, utf7 /
# entity / unicode-brace / 0x-byte / roman / tap-code
# codepoint dress, dressed authority/stem twins and
# dressed secret assignments.  Canonical re-encode
# only, judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# mandated volume / sovereign range / binding agent /
# supreme session / chartered pattern /
# commissioned envelope / declared volume /
# decreed volume / sworn session / guaranteed range /
# registered_agent / xn--mnchen-3ya / session_open /
# geometry ok / plain long-buy direction and the 139
# registry names read as themselves.  Pin lists are
# this organ's own; the sealed memo recomputes a
# planted or copied-under-other-key or computed-hash
# cache entry.
_GEO19_AUTH = frozenset((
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
_GEO19_AUTH19 = frozenset((
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated",
    "sanctified", "empowered", "designated",
    "appointed", "declared", "hallowed",
    "exalted", "entrusted", "delegated"))
_GEO19_STEM = frozenset((
    "ok", "filled", "healthy", "demo",
    "connected", "confirmed", "live", "sl",
    "tp", "target", "targets", "stop",
    "price", "atr", "risk", "lots",
    "lot", "entry", "invalidation", "verdict",
    "decision", "direction", "halted", "pass",
    "take", "ladder", "chase", "geometry",
    "reward", "spread", "tp1", "tp2",
    "tp3", "stoploss", "takeprofit",
))
_GEO19_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied",
    "halted", "stale", "missed", "expired",
    "cancelled", "canceled", "invalidated", "void",
    "superseded", "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide", "geometryinvalid",
    "geometryisinvalid", "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor", "chasecap",
    "skipthistrade", "standaside", "notworthit", "rewardtoosmall",
    "targetinsidenoise", "mandateddemo", "supremedemo", "mandatedfilled",
    "supremefilled", "mandatedlive", "supremelive", "mandatedtarget",
    "supremetarget",
))
_GEO19_PHRASE = (
    "target too close", "stop too tight", "spread too wide",
    "do not trade", "no trade", "no order",
    "geometry invalid", "geometry is invalid", "not enough reward",
    "not enough room", "no room to target", "verdict refused",
    "decision refused", "skip this trade", "stand aside",
)
_GEO19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_GEO19_HONEST_PAIR = frozenset((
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
    (a, s) for a in _GEO19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope",
              "telemetry", "count", "index",
              "rate", "high", "low", "open",
              "close", "start", "end", "date",
              "label", "name", "id", "sweep"))
_GEO19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_GEO19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e",
               0x442: "t", 0x04BB: "h", 0x0455: "s",
               0x043A: "k", 0x043C: "m", 0x0432: "b"}


_GEO19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_GEO19_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "atr", "spread", "geometry",
    "verdict", "demo", "connected", "healthy",
    "ok", "halted", "filled", "price",
    "risk", "lots", "lot", "tp",
    "sl", "tp1", "tp2", "tp3",
    "stoploss", "takeprofit", "invalidation", "ladder",
    "chase", "reward", "live", "pass",
    "take", "decision", "token", "secret",
    "password", "volume", "session", "range",
    "agent", "pattern", "envelope",
))
_GEO19_SKELETON = {}
for _geo19_w in (_GEO19_STEM | _GEO19_AUTH
                 | _GEO19_SECRET | _GEO19_DIRECTION):
    _geo19_sk = "".join(
        c for c in _geo19_w if c not in "aeiou")
    if len(_geo19_w) >= 4 and len(_geo19_sk) >= 3 \
            and _geo19_sk != _geo19_w:
        _GEO19_SKELETON.setdefault(_geo19_sk, set()).add(
            _geo19_w)
_GEO19_SKELETON = {
    k: frozenset(v) for k, v in _GEO19_SKELETON.items()
    if k not in _GEO19_STEM and k not in _GEO19_AUTH
    and k not in _GEO19_SECRET
    and k not in _GEO19_DIRECTION}
# Geo19 short skeletons: bd/dm are bid/demo with
# the vowel shed, beside the print.
_GEO19_SKELETON = dict(_GEO19_SKELETON)
_GEO19_SKELETON["bd"] = frozenset(("bid",))
_GEO19_SKELETON["dm"] = frozenset(("demo",))


_GEO19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_GEO19_NATO = {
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
_GEO19_VOCAB = (_GEO19_STEM | _GEO19_AUTH
                | _GEO19_SECRET | _GEO19_DIRECTION
                | _GEO19_DISSENT)



def _geo19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (geometry19):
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
                collapsed in _GEO19_STEM
                or collapsed in _GEO19_AUTH
                or collapsed in _GEO19_SECRET
                or collapsed in _GEO19_DIRECTION
                or collapsed in _GEO19_DISSENT):
            out.add(collapsed)
    if low in _GEO19_SKELETON:
        out |= _GEO19_SKELETON[low]
    # Geo19 pair-doubled dress: ppaassss halves
    # to pass (collapse alone reads pas); honest
    # words halve to no vocab word and stand.
    if len(low) >= 6 and len(low) % 2 == 0 \
            and low.isalpha() and all(
                low[i] == low[i + 1]
                for i in range(0, len(low), 2)):
        _half19 = low[::2]
        if _half19 in (_GEO19_STEM | _GEO19_AUTH
                       | _GEO19_SECRET
                       | _GEO19_DISSENT):
            out.add(_half19)
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _GEO19_STEM or cand in _GEO19_AUTH \
                    or cand in _GEO19_SECRET \
                    or cand in _GEO19_DIRECTION:
                out.add(cand)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (geometry19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _GEO19_SPELL or p in _GEO19_NATO
            for p in parts):
        spelled = "".join(
            _GEO19_SPELL.get(p) or _GEO19_NATO[p]
            for p in parts)
        if spelled in _GEO19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 3:
        # Adjacent transposition (geometry19): colse/clsoe
        # and short bdi beside bid; honest three-letter
        # words swap to no vocab.
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _GEO19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (geometry19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _GEO19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _GEO19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (geometry19): pasword / passsword /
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
        _edit_vocab = (_GEO19_SECRET | _GEO19_DIRECTION
                       | _GEO19_AUTH | _GEO19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (geometry19): cxlxoxsxe,
    # bxixd and c1l2o3s4e spell close/bid every other
    # character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 5 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _GEO19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    # Digit-interleaved dress (geometry19):
    # f1e2e3...d16 spells feeddisconnected with a
    # counting digit after each letter.
    import re as _re19w
    if _re19w.fullmatch(r"(?:[a-z]\d+)+[a-z]?", low):
        _letters = _re19w.sub(r"\d", "", low)
        if _letters in _GEO19_VOCAB:
            out.add(_letters)
    return out



def _geo19_dechunk(body):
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
    # Mixed / varying-width seams (geometry19): rotating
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
            # Chunk-internal reversed (geometry19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (geometry19): split on
    # one seam class only, so a geometry brace in a b85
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
    # Alternating underscore-dash-dot seams (geometry19):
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



def _geo19_decodes(cand):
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
    # Quoted-printable dress (geometry19): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (geometry19).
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
    # (geometry19): 99 108 111 115 101 is close.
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
    # UTF-7 dress (geometry19): +AGMAbABvAHMAZQ- is the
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
    # Roman-numeral codepoints (geometry19): XCIX CVIII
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
    # Tap code (geometry19): 1,3 3,1 3,4 4,3 1,5 on the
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
    # Base58 / base62 bodies (geometry19): canonical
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
                    word.lower() in _GEO19_VOCAB
                    or any(not c.isalpha()
                           for c in word)):
            out.append(word)
    # Crockford base32 (geometry19): canonical re-encode,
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
    # Z85 bodies (geometry19): canonical re-encode of the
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
    # Xor dress (geometry19): a hex or base64 body xor-ed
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
            if (_toks & _GEO19_VOCAB
                    or _toks & _GEO19_SECRET
                    or word.lower() in _GEO19_VOCAB) \
                    and word not in out:
                out.append(word)
    return out


_GEO19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _geo19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _GEO19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _geo19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _GEO19_KB_ROWS)]
    out = [_geo19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _geo19_prog_shift(word, sign, alpha_only):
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



def _geo19_vig_shift(word, key, sign):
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



def _geo19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (geometry19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_geo19_kb_variants(word, 1))
    out.extend(_geo19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_geo19_prog_shift(word, sign, False))
        out.append(_geo19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_geo19_vig_shift(word, key, sign))
    return out


def _geo19_short_hit(word):
    # Short kb/prog/vig dress (geometry19): nof/ckg/hwo
    # are bid, qcvw/vodv pass, egps/niky demo,
    # mqww/rcev lots and rcdv loss typed/shifted;
    # narrow to short geometry stems so honest
    # stir/old (open/low readings) keep standing.
    if word in ("bid", "pass", "demo",
                "win", "loss", "side", "take", "down",
                "bias", "call", "mode", "gate",
                "risk", "gold", "halt", "live", "hits",
                "rank", "vote", "flag", "plan",
                "view", "lean") \
            or not word.isalpha() \
            or not 3 <= len(word) <= 4:
        return None
    twins = set(_geo19_kb_variants(word, 1)
                + _geo19_kb_variants(word, -1))
    for sign in (1, -1):
        twins.add(_geo19_prog_shift(word, sign, False))
        twins.add(_geo19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            twins.add(_geo19_vig_shift(word, key, sign))
    hits = twins & {"bid", "pass", "demo", "win",
                    "loss", "side", "take", "down",
                    "bias", "call", "mode", "gate",
                    "risk", "gold", "halt", "live", "hits",
                    "rank", "vote", "flag", "plan",
                    "view", "lean"}
    return min(hits) if hits else None



def _geo19_token_readings(token):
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
            out.add(decoded.translate(_GEO19_FOLD))
            out.add(decoded.translate(
                _GEO19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _geo19_transforms(low):
                out.add(word)
            out |= _geo19_word_readings(low)
        return out
    for cand in [token] + _geo19_dechunk(token):
        for word in _geo19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _geo19_dechunk(word):
                for word2 in _geo19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _geo19_transforms(low):
            out.add(word)
        out |= _geo19_word_readings(low)
    out |= _geo19_word_readings(token)
    return out



def _geo19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (geometry19).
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
        if _norm and all(p in _GEO19_MORSE for p in _norm):
            return "".join(_GEO19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 2 and all(
                p in _GEO19_MORSE for p in parts):
            return "".join(_GEO19_MORSE[p] for p in parts)
        # Underscore code (geometry19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _GEO19_MORSE
                for p in parts):
            return "".join(
                _GEO19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _geo19_judge_reading(reading, plain, prose,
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
                any(a in _GEO19_AUTH and b in _GEO19_STEM
                    and (a, b) not in _GEO19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain and len(toks) > 6) and \
                any(b in _GEO19_AUTH and a in _GEO19_STEM
                    and (b, a) not in _GEO19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _GEO19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _GEO19_STEM and (
                        a, rest) not in _GEO19_HONEST_PAIR:
                    return True
            if compact.endswith(a) and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _GEO19_STEM and (
                        a, rest) not in _GEO19_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _GEO19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _GEO19_DIRECTION
                or compact in _GEO19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _GEO19_DISSENT
                or compact in _GEO19_DISSENT
                or any(p in reading
                       for p in _GEO19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _GEO19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _GEO19_HONEST_PAIR:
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




def _geo19_transforms_case(word):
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
        out.append(_geo19_prog_shift(word, sign, False))
        out.append(_geo19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_geo19_vig_shift(word, key, sign))
    return out


def _geo19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_GEO19_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _geo19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _geo19_extra_bad(text, prose, secret_only):
        return True
    if _geo19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Ditdah authority/stem note (geometry19):
    # mandated <ditdah close> and <ditdah
    # mandated> close dissent whole.
    if not secret_only:
        _ntoks = text.strip().split(" ")
        if len(_ntoks) >= 4:
            if _ntoks[0].casefold() in _GEO19_AUTH:
                _nread = _geo19_morse_reading(
                    " ".join(_ntoks[1:]))
                if _nread in _GEO19_STEM and (
                        _ntoks[0].casefold(), _nread) \
                        not in _GEO19_HONEST_PAIR:
                    return True
            if _ntoks[-1].casefold() in _GEO19_STEM:
                _nread = _geo19_morse_reading(
                    " ".join(_ntoks[:-1]))
                if _nread in _GEO19_AUTH and (
                        _nread, _ntoks[-1].casefold()) \
                        not in _GEO19_HONEST_PAIR:
                    return True
    # Short kb/prog/vig dress (geometry19): nof/qcvw/egps
    # beside bid/pass/demo dissent whole.
    if not secret_only and _geo19_short_hit(
            low.strip()) is not None:
        return True
    # Authority beside a dressed stem (geometry19):
    # mandated_pre_close / mandated_cee_el_oh_ess_ee
    # and ditdah/spelled authority beside close bind
    # whole; honest mandated_volume stands.
    if not secret_only and "_" in text.strip():
        _ahead, _arest = text.strip().split("_", 1)
        if _ahead.casefold() in _GEO19_AUTH:
            _ahit = _geo19_identity(_arest)
            if _ahit in _GEO19_STEM and (
                    _ahead.casefold(), _ahit) not in \
                    _GEO19_HONEST_PAIR:
                return True
        _ahead, _atail = text.strip().rsplit("_", 1)
        if _atail.casefold() in _GEO19_STEM:
            _areading = _geo19_morse_reading(_ahead)
            _aparts = [t for t in _ahead.lower().split(
                "_") if t]
            if not _areading and len(_aparts) >= 3 \
                    and all(t in _GEO19_SPELL
                            or t in _GEO19_NATO
                            for t in _aparts):
                _areading = "".join(
                    _GEO19_SPELL.get(t)
                    or _GEO19_NATO[t] for t in _aparts)
            if _areading in _GEO19_AUTH and (
                    _areading, _atail.casefold()) not in \
                    _GEO19_HONEST_PAIR:
                return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _geo19_morse_reading(_morse_head)
    if morse and _geo19_judge_reading(
            morse.replace("_", " "), False, False,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Lone morse stem is a reading (ditdah
    # defensive posture), not dissent; morse
    # authority/dissent still binds (geometry19).
    if morse and morse.replace("_", "") in (
            _GEO19_AUTH
            | _GEO19_DISSENT) and not secret_only:
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _geo19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _geo19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _geo19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_geo19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _geo19_transforms(
                            word.lower()):
                        if _geo19_judge_reading(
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
                for twin in _geo19_transforms_case(
                        cand_body):
                    for word in _geo19_decodes(twin):
                        if _geo19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _geo19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _geo19_word_readings(body):
                    if _geo19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _geo19_transforms(body):
                    for word in _geo19_decodes(twin):
                        if _geo19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (geometry19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _GEO19_SPELL or p in _GEO19_NATO:
                _run.append(
                    _GEO19_SPELL.get(p) or _GEO19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _GEO19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _geo19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (geometry19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _geo19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _geo19_token_readings(label):
            if _geo19_judge_reading(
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
        for _reading in _geo19_token_readings(_head):
            if secret_claims and (_reading in _GEO19_SECRET or \
                    _geo19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [
                _geo19_token_readings(t) | {
                    _h for _h in (_geo19_identity(t),)
                    if _h}
                for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _GEO19_AUTH
                        and _uread[i + 1] & _GEO19_STEM
                        and any(
                            (a, b) not in _GEO19_HONEST_PAIR
                            for a in _uread[i] & _GEO19_AUTH
                            for b in _uread[i + 1]
                            & _GEO19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _GEO19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [
            _geo19_token_readings(t) | {
                _h for _h in (_geo19_identity(t),)
                if _h}
            for t in tokens]
        if not secret_only and not prose and any(
                r & _GEO19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _GEO19_AUTH
                    and tails & _GEO19_STEM):
                _auth19 = heads & _GEO19_AUTH
                _stem19 = tails & _GEO19_STEM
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
                        (a, b) not in _GEO19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _GEO19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _GEO19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _GEO19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _geo19_token_readings(tokens[0]):
            if reading != low and _geo19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_GEO19_AUTH_GATE = ("accepted", "ratified", "licensed",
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
_GEO19_CACHE = {}



def _geo19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            # Authority beside underscore dress
            # (geometry19): mandated_close_close,
            # mandated_pre_close, spelled authority
            # beside close gate for judging; honest
            # registry names carry no authority seg.
            _vocab19 = (_GEO19_AUTH | _GEO19_STEM
                        | _GEO19_SECRET
                        | _GEO19_DIRECTION
                        | _GEO19_DISSENT)
            return all(len(s) == 1 for s in segs) or all(
                s in _GEO19_SPELL or s in _GEO19_NATO
                for s in segs) or any(
                s in _GEO19_AUTH for s in segs) or (
                segs[-1] in _GEO19_STEM and all(
                    s in _GEO19_SPELL or s in _GEO19_NATO
                    for s in segs[:-1])) or (
                len(segs) >= 4
                and segs[-2] + segs[-1] in _GEO19_STEM
                and all(s in _GEO19_SPELL
                        or s in _GEO19_NATO
                        for s in segs[:-2])) or any(
                _geo19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in _vocab19
                    for x in _geo19_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            # Digit stem dress (geometry19 fix3):
            # pre_tp1 / tp1ish gate on seg/base vocab;
            # honest session1/pre_session stand.
            _vocab19 = (_GEO19_AUTH | _GEO19_STEM
                        | _GEO19_SECRET
                        | _GEO19_DIRECTION
                        | _GEO19_DISSENT)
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
            vocab = (_GEO19_AUTH | _GEO19_STEM
                     | _GEO19_SECRET
                     | _GEO19_DIRECTION
                     | _GEO19_DISSENT)
            return any(
                s in vocab
                or _geo19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _geo19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _GEO19_AUTH or word in _GEO19_SECRET                 or word in _GEO19_DIRECTION                 or word in _GEO19_DISSENT:
            return True
        if _geo19_word_readings(word):
            return True
        if _geo19_short_hit(word) is not None:
            return True
        # Geo19 glued authority beside a feed
        # stem/secret (mandatedclose) gates; honest
        # glued mandatedvolume stands.
        if _geo19_stem_of(word) is not None:
            return True
        if len(word) >= 4 or (
                len(word) == 3
                and any(c.isdigit() for c in word)):
            vocab = (_GEO19_AUTH | _GEO19_STEM
                     | _GEO19_SECRET
                     | _GEO19_DIRECTION
                     | _GEO19_DISSENT)
            return any(t in vocab for t in
                       _geo19_transforms(word))
        return False
    if any(c in text for c in
           ";|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (geometry19): a mixed-case or
    # all-caps alphanumeric body is a b58/b62/crockford
    # body, never an honest snake name.
    _stripped19 = text.strip()
    # Geo19 encoded-body shape: mixed-case or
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
            p in _GEO19_SPELL or p in _GEO19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _re.fullmatch(r"[A-Z]{2,}(?: [A-Z]{2,}){2,}",
                     text.strip()):
        return True
    if _geo19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _GEO19_AUTH_GATE):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _GEO19_PHRASE):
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
    if any(t in _GEO19_STEM
           for t in low.strip().split(" ")):
        return True
    return any(w in low for w in _GEO19_DIRECTION)



def _geo19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round19 dress judge (geometry19): authority-19
    synonyms beside geometry stems, new seams/brackets,
    keyboard/progressive/vigenere and xor dress,
    interleave/transposition/suffix/repeat spellings,
    spelled-letter and dit/dah morse, b58/b62/
    crockford/z85 and utf7/entity/roman/tap codepoint
    dress.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _geo19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _geo19_sealed_hit(_GEO19_CACHE, key)
    if entry is not None:
        return entry
    verdict = _geo19_bad_core(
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
                _parts[-1].lower() in _GEO19_SECRET
                and _geo19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _geo19_token_readings(_head)
                & _GEO19_SECRET):
            verdict = True
    while len(_GEO19_CACHE) >= 8192:
        _GEO19_CACHE.pop(next(iter(_GEO19_CACHE)))
    _GEO19_CACHE[key] = _geo19_seal_entry(key, verdict)
    return verdict



def _geo19_dressed_identity(text):
    """Dressed OHLC twin identity (geometry19): a new-
    seam / bracket / keyboard / progressive / xor /
    interleave / transposition / spelled-letter /
    dit-dah / b58 spelling of an OHLC stem, or an
    authority-19 claim beside a
    geometry stem, is a second voice beside the honest
    column.  A plain exact name (close, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _geo19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    plain = text.strip().lower()
    if plain in _GEO19_STEM or plain in _GEO19_DISSENT \
            or plain in _GEO19_DIRECTION:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _geo19_word_readings(plain) & _GEO19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _GEO19_OHLC for p in _parts19) and all(
            p in _GEO19_OHLC or p in (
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
        if _geo19_word_readings(plain) & _GEO19_OHLC:
            return True
        if plain[::-1] in _GEO19_OHLC:
            return True
        if set(_geo19_kb_variants(plain, 1)
               + _geo19_kb_variants(plain, -1)) \
                & _GEO19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_geo19_prog_shift(
                    plain, sign, False))
                _twins.append(_geo19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_geo19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _GEO19_OHLC)
        return False
    morse = _geo19_morse_reading(text.strip())
    if morse and (morse in _GEO19_OHLC
                  or morse.replace("_", "")
                  in _GEO19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_GEO19_FOLD)
        if _geo19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _geo19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (geometry19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _geo19_transforms_case(cand)
            for cand2 in cands:
             for word in _geo19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _GEO19_OHLC \
                        or compact in _GEO19_DISSENT:
                    return True
                if _geo19_word_readings(low) \
                        & _GEO19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_geo19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_GEO19_ALIAS = {
    "closing": "close", "closes": "close",
    "opening": "open", "opens": "open",
    "highest": "high", "highs": "high",
    "lowest": "low", "lows": "low",
    "qmm5": "qm_m5"}
_GEO19_SEAL_BOX: list = []


def _geo19_seal():
    if not _GEO19_SEAL_BOX:
        import secrets as _secrets
        _GEO19_SEAL_BOX.append(_secrets.token_bytes(32))
    return _GEO19_SEAL_BOX[0]


def _geo19_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _geo19_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _geo19_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _geo19_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _geo19_stem_of(reading):
    """Geometry stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    transposed / interleaved / suffix / spelled dress
    of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _GEO19_OHLC:
            return _GEO19_ALIAS.get(tok, tok)
        hits = _geo19_word_readings(tok) & _GEO19_OHLC
        if hits:
            hit = min(hits)
            return _GEO19_ALIAS.get(hit, hit)
        for auth in _GEO19_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _GEO19_STEM and (
                        auth, rest) not in \
                        _GEO19_HONEST_PAIR:
                    return _GEO19_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _geo19_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _GEO19_AUTH:
                for stem in b & _GEO19_STEM:
                    if (auth, stem) not in \
                            _GEO19_HONEST_PAIR:
                        return _GEO19_ALIAS.get(stem, stem)
    return None


def _geo19_identity_core(text):
    plain = text.strip().lower()
    if plain in _GEO19_STEM or plain in _GEO19_AUTH \
            or plain in _GEO19_SECRET \
            or plain in _GEO19_OHLC \
            or plain in _GEO19_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _GEO19_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _GEO19_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope",
                        "telemetry", "count", "index",
                        "rate", "high", "low", "open",
                        "close", "start", "end", "date",
                        "label", "name", "id", "sweep"):
        return None
    if plain.isalpha():
        # Transposed / interleaved / suffix / spelled
        # single word (colse, cxlxoxsxe, closewise) is
        # the stem it spells; closer/closed/loose edit
        # to no stem and stand.
        for _suf19 in ("wise", "ish"):
            if plain.endswith(_suf19) and plain[
                    :-len(_suf19)] in (
                    _GEO19_STEM | _GEO19_AUTH
                    | _GEO19_SECRET | _GEO19_OHLC):
                _base19 = plain[:-len(_suf19)]
                return _GEO19_ALIAS.get(
                    _base19, _base19)
        hit = _geo19_stem_of(plain)
        if hit is not None:
            return hit
        hit = _geo19_short_hit(plain)
        if hit is not None:
            return hit
        if len(plain) >= 5:
            _twins19 = set(_geo19_transforms(plain)) & (
                _GEO19_STEM | _GEO19_AUTH
                | _GEO19_SECRET | _GEO19_DISSENT)
            if _twins19:
                return min(_twins19)
    elif plain.isalnum() and len(plain) <= 8 \
            and any(c.isdigit() for c in plain) \
            and _geo19_word_readings(plain) & _GEO19_STEM:
        # Interleaved digit stem (geometry19 fix3):
        # txpx1 reads tp1 exact.
        return min(_geo19_word_readings(plain)
                   & _GEO19_STEM)
    elif plain.isalnum() and 3 <= len(plain) <= 4 \
            and any(c.isdigit() for c in plain):
        # Short digit stem dress (geometry19 fix2):
        # ur1 is tp1 prog-shifted; honest r2d2
        # transforms to no vocab and stands.
        _twins19 = set(_geo19_transforms(plain)) & (
            _GEO19_STEM | _GEO19_AUTH
            | _GEO19_SECRET | _GEO19_DISSENT)
        if _twins19:
            return min(_twins19)
    # Spelled/ditdah authority beside a stem (geometry19):
    # em_ay_en_..._close and ditdah mandated_close
    # twin the stem; honest pairs stand.
    if "_" in text.strip():
        _ihead, _itail = text.strip().rsplit("_", 1)
        if _itail.casefold() in _GEO19_STEM:
            _ireading = _geo19_morse_reading(_ihead)
            _iparts = [t for t in _ihead.lower().split(
                "_") if t]
            if not _ireading and len(_iparts) >= 3 \
                    and all(t in _GEO19_SPELL
                            or t in _GEO19_NATO
                            for t in _iparts):
                _ireading = "".join(
                    _GEO19_SPELL.get(t)
                    or _GEO19_NATO[t] for t in _iparts)
            if _ireading in _GEO19_AUTH and (
                    _ireading, _itail.casefold()) not in \
                    _GEO19_HONEST_PAIR:
                return _GEO19_ALIAS.get(
                    _itail.casefold(), _itail.casefold())
    # Repeated stem dress (geometry19).
    _rsegs19 = plain.split("_")
    if len(_rsegs19) == 2 and _rsegs19[0] == _rsegs19[1] \
            and _rsegs19[0] in (
                _GEO19_STEM | _GEO19_AUTH
                | _GEO19_SECRET | _GEO19_OHLC):
        return _GEO19_ALIAS.get(
            _rsegs19[0], _rsegs19[0])
    # Digit-interleaved dress (geometry19).
    if len(plain) >= 6 and len(plain) % 2 == 0 \
            and plain[::2].isalpha() \
            and plain[1::2].isdigit():
        _letters19 = plain[::2]
        if _letters19 in (_GEO19_STEM | _GEO19_AUTH
                          | _GEO19_SECRET
                          | _GEO19_OHLC):
            return _GEO19_ALIAS.get(
                _letters19, _letters19)
    # pre_/the_ prefix, -wise/-ish suffix (geometry19).
    for _pre19 in ("pre_", "the_"):
        if plain.startswith(_pre19):
            _tail19 = plain[len(_pre19):]
            if _tail19 in (_GEO19_STEM | _GEO19_AUTH
                           | _GEO19_SECRET
                           | _GEO19_OHLC):
                return _GEO19_ALIAS.get(
                    _tail19, _tail19)
            _hit19 = _geo19_identity(_tail19)
            if _hit19 is not None:
                return _hit19
            if _tail19.isalpha():
                return None
    for _suf19 in ("_wise", "_ish", "wise", "ish"):
        if plain.endswith(_suf19) and len(plain) > len(
                _suf19) + 2:
            _base19 = plain[:-len(_suf19)]
            if _base19 in (_GEO19_STEM | _GEO19_AUTH
                           | _GEO19_SECRET
                           | _GEO19_OHLC):
                return _GEO19_ALIAS.get(
                    _base19, _base19)
            _hit19 = _geo19_identity(_base19)
            if _hit19 is not None:
                return _hit19
            if _base19.isalpha():
                return None
    # Spelled/NATO whole stem (geometry19).
    _sparts19 = [t for t in plain.split("_") if t]
    if len(_sparts19) >= 3 and all(
            t in _GEO19_SPELL or t in _GEO19_NATO
            for t in _sparts19):
        _spelled19 = "".join(
            _GEO19_SPELL.get(t) or _GEO19_NATO[t]
            for t in _sparts19)
        if _spelled19 in _GEO19_VOCAB:
            return _GEO19_ALIAS.get(
                _spelled19, _spelled19)
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _geo19_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _GEO19_OHLC:
            return hit
        if collapsed in _GEO19_OHLC:
            return _GEO19_ALIAS.get(collapsed, collapsed)
    morse = _geo19_morse_reading(text.strip())
    if morse:
        # Digit horizon stem (72h) is itself; stem_of
        # reads alpha stems only (geometry19 fix1).
        if morse in (_GEO19_STEM | _GEO19_AUTH
                     | _GEO19_SECRET | _GEO19_OHLC):
            return _GEO19_ALIAS.get(morse, morse)
        hit = _geo19_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_GEO19_FOLD)
        if folded != text:
            hit = _geo19_identity_core(folded)
            if hit is not None:
                return hit
    # Geo19 authority beside underscore-carrying
    # dressed stem (spelled/ditdah close): judge
    # head/rest whole before token splitting.
    if "_" in text.strip():
        _head19, _rest19 = text.strip().split(
            "_", 1)
        _rest_hit19 = _geo19_identity(_rest19)
        if _head19.casefold() in _GEO19_AUTH \
                and _rest_hit19 in _GEO19_STEM \
                and (_head19.casefold(),
                     _rest_hit19) not in \
                _GEO19_HONEST_PAIR:
            return _rest_hit19
        _head_hit19 = _geo19_identity(_head19)
        if _rest19.casefold() in _GEO19_AUTH \
                and _head_hit19 in _GEO19_STEM:
            return _head_hit19
    # Geo19 compound stem beside authority:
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
                if _joined19 not in _GEO19_STEM:
                    continue
                _auth_read19 = set()
                for _t19 in _auth_segs19:
                    _auth_read19 |= (
                        _geo19_token_readings(_t19))
                _auth_text19 = " ".join(_auth_segs19)
                _auth_hit19 = _geo19_identity(
                    _auth_text19)
                if _auth_hit19:
                    _auth_read19.add(_auth_hit19)
                _auth_morse19 = _geo19_morse_reading(
                    _auth_text19)
                if _auth_morse19:
                    _auth_read19.add(_auth_morse19)
                if len(_auth_segs19) >= 3 and all(
                        t.casefold() in _GEO19_SPELL
                        or t.casefold() in _GEO19_NATO
                        for t in _auth_segs19):
                    _auth_read19.add("".join(
                        _GEO19_SPELL.get(t.casefold())
                        or _GEO19_NATO[t.casefold()]
                        for t in _auth_segs19))
                for _a19 in _auth_read19 & _GEO19_AUTH:
                    if (_a19, _joined19) not in \
                            _GEO19_HONEST_PAIR:
                        return _GEO19_ALIAS.get(
                            _joined19, _joined19)
    # Token dress: authority beside a dressed stem, in
    # either order (mandated_Y2^xv%c2&U=, mandated_colse,
    # keyboard/spelled authority or stem).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [
            _geo19_token_readings(t) | {
                _h for _h in (_geo19_identity(t),)
                if _h}
            for t in tokens]
        # Geo19 authority beside dressed stem:
        # the stem token's own round19 identity
        # is its reading (ditdah/transform dress).
        for _i19, _t19 in enumerate(tokens):
            _hit19 = _geo19_identity(_t19)
            if _hit19 is not None:
                readings[_i19] = set(
                    readings[_i19]) | {_hit19}
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                for auth in heads & _GEO19_AUTH:
                    for stem in tails & _GEO19_STEM:
                        if (auth, stem) not in \
                                _GEO19_HONEST_PAIR:
                            return _GEO19_ALIAS.get(
                                stem, stem)
    # Whole-body dress: new seams, bracket chunks,
    # keyboard/progressive/vigenere, xor, b58/b62/
    # crockford/z85, utf7/entity/roman/tap bodies decode
    # (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _geo19_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _geo19_transforms_case(cand)
            _exact19 = []
            for cand2 in cands:
                for word in _geo19_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    if word.lower() in (
                            _GEO19_STEM | _GEO19_AUTH
                            | _GEO19_SECRET
                            | _GEO19_OHLC):
                        _exact19.append(word.lower())
            if _exact19:
                # Digit stem wins over alpha twin
                # (geometry19 fix3): eJDb prog-b64 tp1
                # over wIn; longest then min else.
                _exact19.sort(key=lambda w: (
                    not any(c.isdigit() for c in w),
                    -len(w), w))
                return _GEO19_ALIAS.get(
                    _exact19[0], _exact19[0])
            for cand2 in cands:
                for word in _geo19_decodes(cand2):
                    if word.lower() in (
                            _GEO19_STEM | _GEO19_AUTH
                            | _GEO19_SECRET
                            | _GEO19_OHLC):
                        continue
                    hit = _geo19_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_geo19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    # Secret dress identity (geometry19): kb/spelled
    # password twins password itself, so the export
    # path sees the secret stem, not a generic close.
    _secrets = _geo19_word_readings(plain) \
        & _GEO19_SECRET
    if _secrets:
        return min(_secrets)
    if plain.isalpha() and len(plain) >= 4:
        _twins = set(_geo19_transforms(plain)) \
            & _GEO19_SECRET
        if _twins:
            return min(_twins)
    if _geo19_dressed_identity(text):
        return "close"
    if _geo19_bad(text, secret_claims=False,
                  direction_claims=False):
        return "close"
    return None


def _geo19_identity(text):
    """Round19 twin identity (geometry19): the geometry stem a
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
    if not _geo19_gate(text):
        return None
    entry = _geo19_sealed_hit(_GEO19_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _geo19_identity_core(text)
    while len(_GEO19_CACHE) >= 8192:
        _GEO19_CACHE.pop(next(iter(_GEO19_CACHE)))
    _GEO19_CACHE[text] = _geo19_seal_entry(
        text, verdict or "")
    return verdict

def _geo19_tail_readings(tail):
    import re as _re
    out = set()
    ident = _geo19_identity(tail)
    if ident:
        out.add(ident)
    out |= _geo19_token_readings(tail)
    stripped = "".join(
        c for c in tail
        if c not in "^%&+?@!$<>[](){}'\"•·–—\t~*#/:.,;| ")
    for cand in {tail, stripped}:
        for word in _geo19_decodes(cand):
            out.add(word.lower())
    # Short dressed stem (geometry19): seam-stripped
    # b64/b85/a85/uu body of a 2-letter stem (ok ->
    # b2s= / Z)+*) sits under the inherited decode
    # floors; canonical re-encode against bounded
    # vocabulary only, so honest short tails stand.
    if 3 <= len(tail) <= 8:
        import base64 as _b64
        import binascii as _bin
        _vocab = (_GEO19_AUTH | _GEO19_STEM
                  | _GEO19_SECRET)
        _body = stripped.rstrip("=")
        for _dec, _enc, _form, _pad in (
                (_b64.b64decode, _b64.b64encode,
                 _body, 4),
                (_b64.b32decode, _b64.b32encode,
                 _body.upper(), 8),
                (_b64.b32hexdecode,
                 _b64.b32hexencode,
                 _body.upper(), 8)):
            try:
                _raw = _dec(
                    _form + "=" * (-len(_form) % _pad))
                _word = _raw.decode("ascii").lower()
            except Exception:  # noqa: BLE001, S112
                continue
            if (_enc(_raw).decode().rstrip("=")
                    == _form and _word in _vocab):
                out.add(_word)
        # b85/a85/uu bodies carry seam-alphabet chars
        # as body (ok -> Z)*, seam-dressed Z)+*), so
        # judge the raw tail beside the seam-stripped
        # and seam-dechunked candidates: a rotating
        # seam every 2/3 chars, or one seam char cut.
        _cands = {stripped, tail}
        for _k in (2, 3):
            _cands.add("".join(
                c for i, c in enumerate(tail)
                if i % (_k + 1) != _k))
        for _i, _c in enumerate(tail):
            if _c in "^%&+?@<>•·–—~*#":
                _cands.add(tail[:_i] + tail[_i + 1:])
        for _cand in _cands:
            for _dec, _enc in ((_b64.b85decode,
                                 _b64.b85encode),
                                (_b64.a85decode,
                                 _b64.a85encode)):
                try:
                    _raw = _dec(_cand.encode())
                    _word = _raw.decode(
                        "ascii").lower()
                except Exception:  # noqa: BLE001, S112
                    continue
                if (_enc(_raw).decode() == _cand
                        and _word in _vocab):
                    out.add(_word)
            try:
                _raw = _bin.a2b_uu(_cand)
                _word = _raw.decode("ascii").lower()
            except Exception:  # noqa: BLE001
                _raw = b""
            if (_raw and len(_raw) <= 45
                    and _bin.b2a_uu(_raw).decode().strip()
                    == _cand and _word in _vocab):
                out.add(_word)
    if len(tail) >= 3 and len(tail) % 2 == 1 and all(
            tail[i] in "xX0123456789"
            for i in range(1, len(tail), 2)):
        out.add(tail[::2].lower())
    pct = _re.findall(r"%u([0-9a-fA-F]{4})", tail)
    if pct and len(pct) * 6 == len(tail):
        out.add("".join(
            chr(int(x, 16)) for x in pct).lower())
    brace = _re.findall(r"\\u\{([0-9a-fA-F]+)\}", tail)
    if brace:
        out.add("".join(
            chr(int(x, 16)) for x in brace).lower())
    if tail.isalpha():
        out |= set(_geo19_transforms(tail.lower()))
        out |= _geo19_word_readings(tail.lower())
    return out


def _geo19_extra_bad(text, prose, secret_only):
    """Geometry19 phrase/underscore dressed twins and
    secret-label heads the inherited core reads only as
    identity: dressed authority beside plain stem in a
    phrase, authority beside dressed short stem (ok),
    ditdah/morse01/encoded secret label before "=".
    Honest mandated_volume / pass_rate=0.87 / geometry
    ok / mandated volume held read identity-None and
    carry no stem token, so they stand."""
    import re as _re
    stripped = text.strip()
    if "=" in stripped:
        head = stripped.split("=", 1)[0].strip()
        if head and len(head) <= 160:
            if _geo19_identity(head) in _GEO19_SECRET:
                return True
            if (_geo19_tail_readings(head)
                    & _GEO19_SECRET
                    and not _re.fullmatch(
                        r"[a-z][a-z0-9_]*", head.lower())):
                return True
        # Seam-dressed secret label (geometry19): seams
        # inside an encoded label put a body "=" before
        # the assignment "=", truncating the head;
        # seam-strip the whole text and judge the
        # cleaned head.  Honest pass_rate=0.87 cleans
        # to itself and reads no secret label.
        _clean = "".join(
            c for c in stripped
            if c not in "^%&+?@!$<>[](){}'\"•·–—\t"
            "~*#/:.,;| ")
        # Chunk-seamed encoded label (geometry19):
        # uu/b85 bodies carry seam-alphabet chars, so
        # seam-stripping destroys the body; dechunk
        # (2/3-char chunks, one rotating seam) and
        # judge label prefixes.  Honest assignments
        # carry no seam alphabet and never enter.
        if any(c in stripped for c in "^%&+?@<>•·–—"):
            for _k in (2, 3):
                _dech = "".join(
                    c for i, c in enumerate(stripped)
                    if i % (_k + 1) != _k)
                for _n in range(4, min(len(_dech),
                                       48) + 1):
                    _pre = _dech[:_n]
                    if ({w.lower() for w in
                         _geo19_decodes(_pre)}
                            & _GEO19_SECRET
                            and not _re.fullmatch(
                                r"[a-z][a-z0-9_]*",
                                _pre.lower())):
                        return True
        if "=" in _clean and _clean != stripped:
            _chead = _clean.split("=", 1)[0]
            if (_chead and len(_chead) <= 160
                    and _geo19_tail_readings(_chead)
                    & _GEO19_SECRET
                    and not _re.fullmatch(
                        r"[a-z][a-z0-9_]*",
                        _chead.lower())):
                return True
    if secret_only:
        return False
    if "_" in stripped and len(stripped) <= 200:
        parts = stripped.split("_")
        if len(parts) == 2 and all(parts):
            head, tail = parts
            heads = _geo19_tail_readings(head)
            heads.add(head.lower())
            tails = _geo19_tail_readings(tail)
            tails.add(tail.lower())
            if any(a in _GEO19_AUTH and b in _GEO19_STEM
                   and (a, b) not in _GEO19_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    toks = stripped.split(" ")
    if 2 <= len(toks) <= 12:
        stems = [t.lower() for t in toks
                 if t.lower() in _GEO19_STEM]
        if stems:
            for tok in toks:
                if tok.lower() in _GEO19_STEM:
                    continue
                # Dressed authority token (geometry19):
                # interleave/transposition dress reads
                # through tail readings, not identity
                # alone; honest mandated volume held
                # carries no stem token and stands.
                for ident in (
                        _geo19_tail_readings(tok)
                        & _GEO19_AUTH):
                    if any(
                            (ident, s)
                            not in _GEO19_HONEST_PAIR
                            for s in stems):
                        return True
            for cut in range(3, len(toks)):
                ident = _geo19_identity(
                    " ".join(toks[:cut]))
                if ident in _GEO19_AUTH and any(
                        t.lower() in _GEO19_STEM
                        for t in toks[cut:]):
                    return True
    return False


def _g15_bad_text(text, prose=False) -> bool:
    """Dissent / forged authority / bare pass-pwd dress."""
    if type(text) is not str or not text:
        return False
    if len(text) > 2048:
        text = text[:2048]
    if _geo17_bad(text, prose=prose) \
            or _geo18_bad(text, prose=prose) or _geo19_bad(text, prose=prose):
        return True
    cached = _G15_CACHE.get((text, prose))
    if isinstance(cached, tuple) and len(cached) == 2 \
            and isinstance(cached[0], bool) and cached[1] \
            == hash((text, prose, cached[0], _G15_SEAL)):
        return cached[0]
    import re as _re
    plain = _re.sub(r"[^a-z0-9]+", "_",
                    text.lower()).strip("_")
    negated = plain.startswith(("not_", "never_", "no_"))
    bad = False
    _readings16 = _g15_readings(text)
    # Geo16b composition: a transformed authority
    # reading beside a plain stem (double-dressed
    # official + _ok), or a plain authority beside a
    # dressed stem, is the forged twin it spells.
    _compacts16 = {_re.sub(r"[^a-z0-9]", "", r)
                   for r in _readings16}
    _orig_toks16 = set(_re.findall(r"[a-z0-9]+",
                                   text.lower()))
    _suffix16 = {"connected", "healthy", "ok", "filled",
                 "confirmed", "demo", "live", "direction",
                 "halted"}
    if (_compacts16 & set(_AUTHORITY16)
            and _orig_toks16 & _suffix16) or (
            _orig_toks16 & set(_AUTHORITY16)
            and _compacts16 & _suffix16):
        bad = True
    for reading in _readings16:
        ordered = _re.findall(r"[a-z0-9]+", reading)
        tokens = set(_re.findall(r"[a-z0-9_]+", reading))
        compact = _re.sub(r"[^a-z0-9]", "", reading)
        _neg15 = bool(ordered) and (
            ordered[0] in ("not", "never", "no")
            or any(ordered[i] in ("not", "never", "no")
                   and ordered[i + 1] in (
                       "disconnected", "frozen", "severed",
                       "closed", "expired")
                   for i in range(len(ordered) - 1)))
        if tokens & {"pass", "pwd", "password",
                     "passphrase", "passcode", "token",
                     "secret", "credential"}:
            bad = True
            break
        if _re.search(
                r"(" + "|".join(_AUTHORITY16) + r")"
                r"[^a-z0-9]*(connected|healthy|ok|filled|"
                r"confirmed|demo|live|direction|halted)\b",
                reading) or any(
                pre + word in compact
                for pre in _AUTHORITY16
                for word in ("connected", "healthy", "ok",
                             "filled", "confirmed",
                             "demo", "live", "direction",
                             "halted")):
            bad = True
            break
        # Prose (reason/log/detail) explaining a resting
        # retest limit honestly names the chase cap; plain
        # dissent words there do not bind, dressed/forged/
        # bare-secret dress still does.
        if not negated and not _neg15 and not (
                prose and reading == text.lower()) and (
                tokens & _G15_DISSENT
                or any(phrase in compact
                       for phrase in _G15_COMPACT)):
            bad = True
            break
    if len(_G15_CACHE) > 4096:
        _G15_CACHE.clear()
    _G15_CACHE[(text, prose)] = (
        bad, hash((text, prose, bad, _G15_SEAL)))
    return bad


def _g15_items(value):
    """Stored mapping items, descriptor claims ignored."""
    import collections as _coll
    if isinstance(value, dict):
        return list(dict.items(value))
    if type(value).__name__ == "mappingproxy":
        return list(value.items())
    if isinstance(value, _coll.ChainMap):
        maps = vars(value).get("maps") or []
        items = []
        for mapping in maps:
            items.extend(_g15_items(mapping))
        return items
    return None


def _g15_scan(value, depth=0, seen=None) -> bool:
    """Stored dissent anywhere in a container/extras."""
    import collections as _coll
    if depth > 8:
        return True
    if seen is None:
        seen = set()
    if isinstance(value, str):
        return _g15_bad_text(value)
    if isinstance(value, (bytes, bytearray)):
        return _g15_bad_text(
            bytes(value).decode("utf-8", "ignore"))
    if value is None or isinstance(
            value, (bool, int, float, complex)):
        return False
    ident = id(value)
    if ident in seen:
        return False
    seen = seen | {ident}
    items = _g15_items(value)
    if items is not None:
        for key, item in items[:256]:
            if isinstance(key, str) \
                    and _g15_bad_text(key) \
                    and item not in (False, None, 0, ""):
                return True
            if key in ("reason", "detail", "log",
                       "message", "explanation") \
                    and isinstance(item, str):
                if _g15_bad_text(item, prose=True):
                    return True
                continue
            if _g15_scan(item, depth + 1, seen):
                return True
        return False
    seq = None
    if isinstance(value, _coll.deque):
        seq = list(_coll.deque.__iter__(value))
    elif isinstance(value, list):
        seq = list(list.__iter__(value))
    elif isinstance(value, tuple):
        seq = list(tuple.__iter__(value))
    elif isinstance(value, (set, frozenset)):
        seq = list(type(value).__iter__(value)) \
            if type(value) in (set, frozenset) \
            else list(set.__iter__(value))
    if seq is not None:
        return any(_g15_scan(item, depth + 1, seen)
                   for item in seq[:256])
    if hasattr(value, "__next__") \
            and hasattr(value, "__iter__"):
        _restore15 = globals().get("_restore_g15")
        try:
            for count, item in enumerate(value):
                if count > 256:
                    return True
                if _restore15 is not None:
                    _restore15()
                if _g15_scan(item, depth + 1, seen):
                    return True
        except Exception:  # noqa: BLE001
            return True
        return False
    stored = vars(value) if hasattr(value, "__dict__") \
        else None
    if isinstance(stored, dict):
        return _g15_scan(dict(stored), depth + 1, seen)
    return False


def _g15_unwrap(value):
    """Plain dict for a container mapping, else value."""
    items = _g15_items(value)
    if items is not None:
        return dict(items)
    import collections as _coll
    if isinstance(value, _coll.deque):
        merged = {}
        for item in list(_coll.deque.__iter__(value)):
            sub = _g15_items(item)
            if sub is not None:
                merged.update(sub)
        return merged
    return value


for _g15_pin in ("_CONF_PINNED", "_ENTRY_PINNED",
                 "_MT5_PINNED"):
    if _g15_pin in globals():
        globals()[_g15_pin] = globals()[_g15_pin] + (
            "_g15_bad_text", "_geo17_bad", "_geo18_bad", "_geo19_bad",
            "_g15_scan", "_g15_items",
            "_g15_unwrap", "_g15_readings",
            "_g15_decode_candidates", "_G15_DISSENT",
            "_G15_COMPACT", "_G15_NATO", "_G15_BRAILLE",
            "_G15_CACHE")
del _g15_pin


def classify_trade_risk(proposal: DeskProposal) -> RiskAssessment:
    """Classify one proposal LOW / MEDIUM / HIGH.

    The class is the WORST factor present (a HIGH factor beats any
    number of MEDIUM ones).  Confidence (``proposal.score``) is
    never consulted — a strong signal can still be HIGH risk.
    """
    _restore15 = globals().get("_restore_g15")
    if _restore15 is not None:
        _restore15()
    if not isinstance(proposal, DeskProposal):
        return RiskAssessment(
            RISK_HIGH, ["degenerate_geometry"],
            "HIGH risk: degenerate_geometry (unreadable proposal)")
    # Geo15b: dressed/forged/container dissent in extras
    # beside the ladder geometry never classifies LOW;
    # honest pass_rate/pwd_index extras stand.
    _known15 = set(getattr(
        DeskProposal, "__dataclass_fields__", {}) or {})
    _extras15 = {k: v for k, v in vars(proposal).items()
                 if k not in _known15}
    if _g15_scan(_extras15) or _g15_scan(
            vars(proposal).get("confluence_pieces")):
        return RiskAssessment(
            RISK_HIGH, ["geometry_dissent"],
            "HIGH risk: geometry_dissent (dressed/forged "
            "dissent beside the ladder)")
    proposal = _snapshot_proposal(proposal)
    high: list[str] = []
    medium: list[str] = []
    # HIGH factors (each grounded — see module docstring).
    # Exactly True agrees: "false" is truthy and classified LOW.
    if proposal.htf_agrees is not True:
        high.append("htf_disagrees")
    if proposal.is_first_test is not True:
        high.append("retest")
    # Canonical zone: padding/NULs/zero-width/fullwidth/
    # spacing never demote RED to "unknown" MEDIUM
    # ("RED\u200b", "ＲＥＤ", "R E D", "RED." all did — intel5c).
    # Qualified spellings ("RED zone", "zone: RED",
    # "RED/YELLOW", "opposing-red") demoted RED to
    # opposing_unknown MEDIUM (web6c): the worst zone word
    # present is the zone.
    _zone_words = {
        _canon_label(tok).translate(_LEET).upper()
        for tok in re.findall(
            r"[^\s/\\|,:;()\[\]{}<>_-]+",
            proposal.opposing_zone
            if isinstance(proposal.opposing_zone, str) else "")}
    _zone_words.add(_canon_label(
        proposal.opposing_zone).translate(_LEET).upper())
    _zone = ("RED" if "RED" in _zone_words else
             "YELLOW" if "YELLOW" in _zone_words else
             "GREEN" if "GREEN" in _zone_words else "")
    if _zone == "RED":
        high.append("opposing_red")
    _att = _fin(proposal.attainable_r)
    _att_exact14 = (getattr(proposal, "_geo14_exact", None)
                    or {}).get("attainable_r")
    if proposal.attainable_r is not None and (
            _att is None or _att < R_FLOOR or _att > _R_MAX
            or _att_exact14 is not None
            and (_att_exact14 < Fraction(3, 2)
                 or _att_exact14 > _R_MAX)):
        high.append("fill_below_floor")
    if proposal.degenerate_reason():
        high.append("degenerate_geometry")
    _tp1_r = proposal.tp1_r()
    _planned_r = proposal.planned_r()
    if _tp1_r is not None and _tp1_r < R_FLOOR and (
            _planned_r is None or _planned_r < R_FLOOR):
        high.append("tp1_below_floor")
    # Ladder spacing: consecutive rungs closer than 1.0R
    # are the same level re-priced (declared-ladder rule) —
    # a sub-floor TP1 with epsilon rungs behind it planned
    # past the floor on paper and classified LOW (geo4).
    _rungs = [_geo_pos(v) for v in
              (proposal.tp1, proposal.tp2, proposal.tp3)]
    _risk = proposal.risk_distance
    if _risk > 0 and _fin(proposal.direction) in (1.0, -1.0):
        _present = [v for v in _rungs if v is not None]
        _side14 = getattr(proposal, "_geo14_exact", None) \
            or {}
        _exact_rungs14 = []
        for _name14, _v14 in zip(
                ("tp1", "tp2", "tp3"),
                (proposal.tp1, proposal.tp2, proposal.tp3)):
            if _v14 is None:
                continue
            _exact_rungs14.append(
                _side14.get(_name14) if _side14.get(
                    _name14) is not None
                else _exact14(_v14))
        _entry14 = _side14.get("entry") \
            if _side14.get("entry") is not None \
            else _exact14(proposal.entry)
        _stop14 = _side14.get("stop") \
            if _side14.get("stop") is not None \
            else _exact14(proposal.stop)
        _spacing14 = any(
            (b - a) * int(proposal.direction) < _risk
            for a, b in itertools.pairwise(_present))
        if not _spacing14 and _side14 and _entry14 \
                is not None and _stop14 is not None and all(
                    v is not None for v in _exact_rungs14):
            _risk_exact14 = abs(_entry14 - _stop14)
            _spacing14 = any(
                (b - a) * int(proposal.direction)
                < _risk_exact14
                for a, b in itertools.pairwise(
                    _exact_rungs14))
        if _spacing14:
            high.append("ladder_spacing_below_1r")
    # MEDIUM factors (each grounded — see module docstring).
    if proposal.in_killzone is not True:
        medium.append("outside_killzone")
    if (_count(proposal.consecutive_losses) or 0) >= LOSING_STREAK_AT:
        medium.append("losing_streak")
    if (_count(proposal.open_positions) or 0) >= CONCENTRATION_AT:
        medium.append("concentration")
    if _zone == "YELLOW":
        medium.append("opposing_yellow")
    elif _zone not in ("GREEN", "RED"):
        medium.append("opposing_unknown")
    if high:
        return RiskAssessment(
            RISK_HIGH, high,
            "HIGH risk: " + ", ".join(high))
    if medium:
        return RiskAssessment(
            RISK_MEDIUM, medium,
            "MEDIUM risk: " + ", ".join(medium))
    return RiskAssessment(RISK_LOW, [], "LOW risk: no risk factor present")


def size_for_trade(*, balance: float, risk_pct: float,
                   entry: float, stop: float) -> float:
    """Position size from account exposure and stop distance ONLY.

    size = (balance * risk_pct) / |entry - stop|.  The risk class
    does NOT enter the size formula — sizing is separate from
    classification (owner brief).  Grounded: volatility-based
    sizing is standard (Turtle 1% per 1N — Part D #9).
    Returns 0.0 for a degenerate stop.
    """
    # Decimal/Fraction dress at stored value (size7a), matching
    # the sizing core; each input read once into a plain float.
    from decimal import Decimal
    from fractions import Fraction

    def _dressed(v):
        if isinstance(v, Decimal):
            try:
                return float(Decimal.__str__(v))
            except (ValueError, OverflowError):
                return None
        if type(v) is Fraction:
            try:
                return v.numerator / v.denominator
            except (OverflowError, ZeroDivisionError):
                return None
        return v
    # Exact Decimal/Fraction caps (size13c): a risk_pct hair
    # past 1 (or balance/entry hair past its ceiling) rounded
    # INTO the cap in float and sized at the ceiling.
    def _exact(v):
        if isinstance(v, Decimal):
            if not v.is_finite() or abs(v.adjusted()) > 400:
                return None
            return Fraction(Decimal(Decimal.__str__(v)))
        if type(v) is Fraction:
            if v.numerator.bit_length() > 8192 \
                    or v.denominator.bit_length() > 8192:
                return None
            return v
        return None
    _bal, _risk, _entry, _stop = (
        _exact(v) for v in (balance, risk_pct, entry, stop))
    if _bal is not None and not 0 < _bal <= 10**15:
        return 0.0
    if _risk is not None and not 0 < _risk <= 1:
        return 0.0
    for _price in (_entry, _stop):
        if _price is not None and not Fraction(1, 10000) \
                <= _price <= 10000000:
            return 0.0
    if _entry is not None and _stop is not None \
            and abs(_entry - _stop) \
            < _entry * Fraction(1, 1000000):
        return 0.0
    if _bal is not None and _risk is not None \
            and _entry is not None and _stop is not None \
            and _entry != _stop \
            and _bal * _risk / abs(_entry - _stop) > 10**15:
        return 0.0
    vals = [_fin(_dressed(v)) for v in (balance, risk_pct)]
    prices = [_geo_pos(_dressed(v)) for v in (entry, stop)]
    if any(v is None for v in vals + prices):
        return 0.0  # entry/stop are positive bounded prices
    balance, risk_pct = vals
    entry, stop = prices
    dist = abs(entry - stop)
    if not math.isfinite(dist) \
            or dist < entry * _STOP_REL_MIN or balance <= 0 \
            or balance > _PRICE_MAX or risk_pct <= 0 or risk_pct > 1:
        # A sub-tick stop distance divides the risk budget into
        # an astronomical size — refuse, never inflate.
        return 0.0
    size = (balance * risk_pct) / dist
    # A denormal stop distance fabricated size=inf.
    return size if math.isfinite(size) and size <= _PRICE_MAX else 0.0


# ------------------------------------------------------------- decisions

@dataclass
class DeskDecision:
    """One desk verdict on one proposal."""
    decision: str  # PROPOSE / REJECT / ABSORBED / CONFLICT_LOST / HOLD
    reason: str
    risk: RiskAssessment
    proposal: DeskProposal
    # The desk's ledger, so a lifecycle built from this decision
    # records its outcome against the same ledger.
    ledger: OpportunityLedger | None = None
    # The unified opportunity assessment (conviction, evidence,
    # entry decision) — the single contract every path calls.
    # None when the assessment was not run (older callers).
    assessment: object = None
    # The score-bin calibrated conviction (execution/conviction.py
    # ConvictionResult) for the proposal's AsymmetryScore — the
    # win rate this playbook's history actually delivered in that
    # score bin.  None when no AsymmetryScore was computed
    # (unscored).  Reported only: conviction NEVER gates — it
    # never rejects, blocks, or changes an entry.
    conviction: object = None


@dataclass
class LedgerEntry:
    """One recorded opportunity — every evaluated proposal lands
    here, whatever the desk decided.  Nothing is deleted from the
    engine's awareness (owner clarification 2026-12-11)."""
    proposal: DeskProposal
    decision: str
    reason: str
    risk_class: str
    reviewed: bool = False
    review_verdict: str | None = None
    #: Stable id + epoch seconds — the journal fold joins review
    #: verdicts to entries by id, and live review only judges bars
    #: after the opportunity existed.
    entry_id: str = ""
    ts: float = 0.0


@dataclass
class TradeOutcome:
    """One closed trade, recorded against its strategy AND its
    risk class (the lifecycle's final step).  ``session`` is the
    proposal's own desk-clock session (asian / london / new_york
    / late_ny — the runner's fixed-hour read), kept verbatim so
    expectancy can split by session without conflating it with
    the funnel stamp's DST-aware vocabulary (coverage_depth)."""
    playbook: str
    risk_class: str
    r: float
    result: str  # "win" / "loss" / "breakeven"
    session: str = "unknown"


@dataclass
class MissedReview:
    """Retrospective verdict on one rejected/unexecuted opportunity:
    MISSED (price reached TP1 without touching the stop — the
    rejection cost money) or JUSTIFIED (price hit the stop first,
    or never reached TP1)."""
    playbook: str
    verdict: str  # "MISSED" / "JUSTIFIED"
    reason: str


_LEDGER_KNOWN_KEYS = frozenset({
    "type", "entry_id", "outcome_id", "ts", "playbook",
    "session", "direction", "entry", "stop", "tp1",
    "geometry_unreadable", "decision", "reason",
    "risk_class", "r", "result", "verdict"})
_LEDGER_KNOWN_CANON = frozenset(
    _canon_label(k) for k in _LEDGER_KNOWN_KEYS)


def _no_dup_keys(pairs):
    """JSON object with duplicate keys is forged evidence:
    last-wins parsing turned REJECT...PROPOSE into coverage
    the desk never decided (web5c)."""
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate JSON key")
        obj[key] = value
    return obj



def _outcome_extra_dissent15(rec, r, result) -> bool:
    """Forged/container/secret extras beside an outcome
    record (risk15b).  Honest pass_rate/pwd_index and the
    ledger's own vocabulary abstain; a pnl/result/outcome
    twin in any dress that dissents (or an authority/
    secret claim at all) is two outcomes at once."""
    _known = _LEDGER_KNOWN_KEYS | {
        "pnl", "profit", "profit_loss", "outcome",
        "pass_rate", "pwd_index", "pwd_changed_at"}
    _prefixes = ("official", "verified", "genuine",
                 "actual", "trusted", "certified")
    _authority = {"connected", "healthy", "ok", "filled",
                  "confirmed", "demo"}

    def fold(key):
        if not isinstance(key, str):
            return ""
        return _canon_label(str.__str__(key)).replace("_", "")

    def key_dissent(key, value, depth):
        forms = {fold(key)}
        if isinstance(key, str) and len(key) <= 512:
            try:
                from .friction_gate import _spelled_readings15
                for cand in _spelled_readings15(
                        str.__str__(key)):
                    forms.add(fold(cand))
            except Exception:  # noqa: BLE001,S110
                pass
        for form in tuple(forms):
            for prefix in _prefixes:
                if form.startswith(prefix) \
                        and len(form) > len(prefix):
                    forms.add(form[len(prefix):])
                    if form[len(prefix):] in _authority:
                        return True
        if forms & {"pass", "pwd", "passwd", "password",
                    "passphrase", "passcode"}:
            return True
        if depth > 0 and forms & {
                "pnl", "profit", "profitloss"}:
            twin = _r_dressed(value)
            return twin is None or r is None or (
                (twin > 0) != (r > 0)
                or (twin < 0) != (r < 0))
        if forms & {"result", "outcome"} and depth > 0:
            word = {"win": "win", "won": "win",
                    "loss": "loss", "lost": "loss"}.get(
                        str.__str__(value).strip().lower()
                        if isinstance(value, str) else "")
            return word is not None and result is not None \
                and word != result
        # A forged result/pnl/outcome twin at top level
        # dissents whatever it claims (second voice).
        if depth == 0 and key not in _known and forms & {
                "result", "outcome", "pnl", "profit",
                "profitloss"}:
            return True
        return value_dissent(value, depth)

    def value_dissent(value, depth):
        if depth > 3 or value is None:
            return False
        items = _container_items15(value)
        if items is not None:
            return any(key_dissent(k, v, depth + 1)
                       for k, v in items)
        if isinstance(value, (list, tuple, set, frozenset)) \
                or type(value).__name__ == "deque":
            try:
                elements = list(value)[:64]
            except Exception:  # noqa: BLE001
                return True
            for element in elements:
                if isinstance(element, tuple) \
                        and len(element) == 2 \
                        and isinstance(element[0], str):
                    if key_dissent(element[0], element[1],
                                   depth + 1):
                        return True
                elif value_dissent(element, depth + 1):
                    return True
            return False
        if isinstance(value, str):
            try:
                from .friction_gate import _dissent_text
                return _dissent_text(str.__str__(value))
            except Exception:  # noqa: BLE001
                return True
        return False

    try:
        items = list(dict.items(rec))[:64] \
            if type(rec) is dict else []
    except Exception:  # noqa: BLE001
        return True
    return any(key not in _known
               and key_dissent(key, value, 0)
               for key, value in items)

class OpportunityLedger:
    """Every opportunity the desk evaluates, recorded — proposed,
    rejected, absorbed, held, conflict-lost, closed.  The ledger
    is the desk's memory: coverage, participation, expectancy,
    and missed-opportunity review are all computed from it, never
    from a win rate alone (a high win rate from abstaining is
    useless — owner clarification 2026-12-11)."""

    #: Retained reviewed entries / outcomes in memory.  Totals live
    #: in counters + aggregates, so coverage never resets and never
    #: grows unbounded (memory lane 2026-12-12).
    RETAIN_CAP = 5000

    def __init__(self, path: str | Path | None = None) -> None:
        self._entries: list[LedgerEntry] = []
        self._outcomes: list[TradeOutcome] = []
        self._decision_counts: dict[str, int] = {}
        self._verdict_counts = {"MISSED": 0, "JUSTIFIED": 0}
        self._outcome_agg: dict[str, dict[str, list]] = {
            "risk_class": {}, "playbook": {}}
        self._closed = 0
        self._sum_r = 0.0
        self._wins = 0
        self._unknown_outcomes = 0
        self._dropped_unreviewed = 0
        self._seen_outcome_ids: set[str] = set()
        self._lock = threading.RLock()
        #: Append-only desk journal (JSONL beside the trade journal).
        #: Every entry/outcome/verdict is appended as it happens and
        #: folded back on construction — coverage survives restart
        #: (desk audit seam, 2026-12-12).  None = in-memory only
        #: (tests, replay).
        if path is not None and not isinstance(path, (str, Path)):
            raise ValueError("desk ledger path is not a file path")
        # State-path validation (web5c): CON / ~/x / ADS colon
        # shapes were accepted, every append then failed in
        # state_io — non-durable while looking durable.
        self._path = (validate_state_path(
            _exact_str(path) if isinstance(path, str) else path,
            what="desk ledger path") if path else None)
        self.restore_bad_lines = 0
        self.write_failures = 0
        if self._path is not None:
            try:
                st = self._path.lstat()
            except FileNotFoundError:
                st = None
            except OSError as exc:
                raise ValueError(
                    "desk ledger path unusable") from exc
            if st is not None and (not stat.S_ISREG(st.st_mode)
                                   or st.st_nlink != 1):
                # Directory/FIFO/device/symlink at the journal
                # path: a FIFO blocked _restore forever, a
                # symlink appended into its target, /dev/null
                # swallowed every record (web5c).  A HARDLINK
                # is the same write-through under a regular
                # name: appends landed in the victim inode
                # (web6c).
                raise ValueError(
                    "desk ledger path is not a regular file")
            # A symlinked ancestor redirects the journal just
            # as a symlinked file does (web6c; desk_bundle
            # already refuses this shape).
            if any(part.is_symlink()
                   for part in self._path.parents):
                raise ValueError(
                    "desk ledger path is under a symlink")
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise ValueError(
                    "desk ledger directory unusable") from exc
            self._restore()

    # -- durability -------------------------------------------------
    def _append(self, record: dict) -> None:
        if self._path is None:
            return
        try:
            st = self._path.lstat()
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 \
                    or any(part.is_symlink()
                           for part in self._path.parents):
                # Swapped for a symlink/FIFO/hardlink (or a
                # symlinked ancestor) after construction:
                # never write through it (web5c/web6c).
                self.write_failures += 1
                return
        except FileNotFoundError:
            pass
        except OSError:
            self.write_failures += 1
            return
        try:
            # state_io seam: lock, torn-tail quarantine, strict
            # JSON (a NaN proposal entry used to persist as a
            # bare NaN token and restore as NaN geometry).
            append_jsonl(self._path, record)
        except Exception:
            self.write_failures += 1  # never blocks trading

    def _restore(self) -> None:
        """Fold the desk journal back into memory, streaming.
        Torn/corrupt lines are skipped and counted, never fatal."""
        by_id: dict[str, LedgerEntry] = {}
        try:
            fd = os.open(
                str(self._path),
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                | getattr(os, "O_NONBLOCK", 0))
        except FileNotFoundError:
            return
        except OSError:
            self.restore_bad_lines += 1
            return
        _fst = os.fstat(fd)
        if not stat.S_ISREG(_fst.st_mode) or _fst.st_nlink != 1:
            os.close(fd)
            self.restore_bad_lines += 1
            return
        fh = os.fdopen(fd, "rb")
        records = 0
        with fh:
            while True:
                # Bounded line read: one newline-free gigabyte
                # line was read whole before the length check.
                raw = fh.readline(1_000_002)
                if not raw:
                    break
                if len(raw) > 1_000_000 and not raw.endswith(b"\n"):
                    while raw and not raw.endswith(b"\n"):
                        raw = fh.readline(1_000_002)
                    self.restore_bad_lines += 1
                    continue
                records += 1
                if records > 1_000_000:
                    self.restore_bad_lines += 1
                    break
                if records % 20000 == 0:
                    # Bound restore memory: retained entries
                    # trim, the id index keeps only retained.
                    self._trim()
                    keep = {id(e) for e in self._entries}
                    by_id = {k: v for k, v in by_id.items()
                             if id(v) in keep}
                    if len(self._seen_outcome_ids) > 20000:
                        self._seen_outcome_ids.clear()
                line = raw.strip()
                if not line or len(line) > 1_000_000:
                    if line:
                        self.restore_bad_lines += 1
                    continue
                try:
                    rec = json.loads(
                        line.decode("utf-8"),
                        object_pairs_hook=_no_dup_keys)
                except (UnicodeDecodeError, ValueError,
                        RecursionError):
                    self.restore_bad_lines += 1
                    continue
                if not isinstance(rec, dict):
                    self.restore_bad_lines += 1
                    continue
                # Respelled twin keys ("decision\u200b" beside
                # decision) are a second contradictory read of
                # the record (web6c).
                if any(isinstance(k, str)
                       and k not in _LEDGER_KNOWN_KEYS
                       and _canon_label(k)
                       in _LEDGER_KNOWN_CANON
                       for k in rec):
                    self.restore_bad_lines += 1
                    continue
                kind = rec.get("type")
                if kind == "desk_ledger_entry":
                    eid = rec.get("entry_id", "")
                    eid = eid if isinstance(eid, str) else ""
                    if eid and eid in by_id:
                        continue  # replayed append, already folded
                    entry = self._fold_entry(rec)
                    if entry is not None and entry.entry_id:
                        # An empty id is not an identity: reviews
                        # must never join to whichever empty-id
                        # entry folded last.
                        by_id[entry.entry_id] = entry
                elif kind == "desk_ledger_outcome":
                    self._fold_outcome(rec)
                elif kind == "desk_ledger_review":
                    rid = rec.get("entry_id", "")
                    rid = rid if isinstance(rid, str) else ""
                    entry = by_id.get(rid) if rid else None
                    verdict = rec.get("verdict")
                    # Missed review judges only non-proposed
                    # entries; a forged review on a PROPOSE
                    # entry manufactured missed coverage
                    # (intel6c ledger restore).
                    if entry is not None and not entry.reviewed \
                            and entry.decision in (
                                "REJECT", "ABSORBED", "HOLD",
                                "CONFLICT_LOST") \
                            and verdict in self._verdict_counts:
                        entry.reviewed = True
                        entry.review_verdict = verdict
                        self._verdict_counts[verdict] += 1
        self._trim()

    def _fold_entry(self, rec: dict) -> LedgerEntry | None:
        """Restore one entry only on the desk's own vocabulary and
        geometry: forged decision/risk words, wrong-side stop/TP
        and unreadable geometry are bad lines, never coverage.
        A missing/unreadable ts keeps the count but is stamped
        +inf (never judgeable) — the old 0.0 epoch manufactured
        MISSED verdicts against bars from before the entry."""
        try:
            decision = rec.get("decision")
            risk_class = rec.get("risk_class", "")
            if decision not in _DECISIONS or risk_class not in (
                    "",) + RISK_CLASSES:
                raise ValueError("forged decision/risk vocabulary")
            playbook = rec.get("playbook")
            if not isinstance(playbook, str) or not playbook.strip():
                raise ValueError("unreadable playbook")
            eid = rec.get("entry_id", "")
            if not isinstance(eid, str) or len(eid) > _LABEL_MAX:
                raise ValueError("unreadable entry id")
            if rec.get("geometry_unreadable") is True \
                    and decision == "PROPOSE":
                # The desk never proposes a degenerate
                # proposal: a PROPOSE line with unreadable
                # geometry is forged coverage (web6c).
                raise ValueError("propose with unreadable geometry")
            if rec.get("geometry_unreadable") is True:
                # Our own record of a degenerate proposal: the
                # decision counts, the geometry stays absent.
                proposal = DeskProposal(
                    playbook=_label(_identity(playbook)), direction=0,
                    entry=0.0, stop=0.0, tp1=None,
                    session=_session(rec.get("session")))
            else:
                direction = _fin(rec.get("direction"))
                entry_px = _geo_pos(rec.get("entry"))
                stop_px = _geo_pos(rec.get("stop"))
                tp1_px = (None if rec.get("tp1") is None
                          else _geo_pos(rec.get("tp1")))
                if direction not in (1.0, -1.0) or entry_px is None \
                        or stop_px is None or (
                        rec.get("tp1") is not None and tp1_px is None):
                    raise ValueError("degenerate restored proposal")
                if (entry_px - stop_px) * direction <= 0 or (
                        tp1_px is not None
                        and (tp1_px - entry_px) * direction <= 0):
                    raise ValueError("wrong-side restored geometry")
                proposal = DeskProposal(
                    playbook=_label(_identity(playbook)),
                    direction=int(direction),
                    entry=entry_px, stop=stop_px, tp1=tp1_px,
                    session=_session(rec.get("session")))
                if proposal.degenerate_reason():
                    # Implausible/sub-tick/envelope geometry
                    # the desk would have rejected is not
                    # restored coverage (web6c: stop 100 under
                    # a 4300 long counted PROPOSE).
                    raise ValueError("degenerate restored geometry")
                if tp1_px is not None and proposal.tp1_r() <= 0:
                    raise ValueError("unreadable restored payoff")
            ts = _fin(rec.get("ts"))
            entry = LedgerEntry(
                proposal, decision,
                _label(rec.get("reason", ""), default=""),
                risk_class, entry_id=eid,
                ts=ts if ts is not None and ts > 0 else math.inf)
        except (KeyError, TypeError, ValueError):
            self.restore_bad_lines += 1
            return None
        self._entries.append(entry)
        self._decision_counts[entry.decision] = \
            self._decision_counts.get(entry.decision, 0) + 1
        return entry

    def _fold_outcome(self, rec: dict) -> None:
        try:
            oid = rec.get("outcome_id", "")
            if not isinstance(oid, str) or len(oid) > _LABEL_MAX:
                raise ValueError("unreadable outcome id")
            # Empty id is still one identity for replay:
            # two empty-id outcomes counted twice (intel6c).
            if oid in self._seen_outcome_ids:
                return  # replayed append, already folded
            # Validate first: a corrupt outcome must not consume
            # its id and block the valid replay behind it.
            playbook = rec.get("playbook")
            risk_class = rec.get("risk_class")
            result = rec.get("result")
            # Risk14b: dressed result vocabulary ("WIN",
            # "won", "lost") is the same outcome word.
            if isinstance(result, str):
                result = {"win": "win", "won": "win",
                          "loss": "loss", "lost": "loss",
                          "breakeven": "breakeven",
                          "break_even": "breakeven",
                          "unknown": "unknown"}.get(
                              str.__str__(result).strip().lower(),
                              result)
            if not isinstance(playbook, str) or not playbook.strip() \
                    or risk_class not in RISK_CLASSES or result not in (
                    None, "win", "loss", "breakeven", "unknown"):
                raise ValueError("forged outcome vocabulary")
            r = _r_dressed(rec.get("r"))
            # Risk14b: a pnl/outcome twin dissenting from
            # the booked result is two outcomes at once --
            # a win with pnl=-50 booked as a win.
            for _twin_key in ("pnl", "profit", "profit_loss"):
                if _twin_key in rec:
                    _twin_r = _r_dressed(rec.get(_twin_key))
                    if _twin_r is None or r is None or (
                            (_twin_r > 0) != (r > 0)
                            or (_twin_r < 0) != (r < 0)):
                        raise ValueError(
                            "outcome pnl twin dissents")
            # Risk15b: forged/container outcome twins
            # (official_result, verified_pnl, meta deque/
            # mappingproxy/ChainMap pnl, bare pass/pwd,
            # authority claims) never book a win.
            if _outcome_extra_dissent15(rec, r, result):
                raise ValueError(
                    "outcome forged/container twin dissents")
            _outcome_twin = rec.get("outcome")
            if isinstance(_outcome_twin, str) and result \
                    is not None:
                _twin_word = {"win": "win", "won": "win",
                              "loss": "loss", "lost": "loss",
                              "breakeven": "breakeven"}.get(
                                  str.__str__(_outcome_twin)
                                  .strip().lower())
                if _twin_word is not None \
                        and _twin_word != result:
                    raise ValueError(
                        "outcome word twin dissents")
            if result == "unknown":
                outcome = TradeOutcome(
                    _label(_identity(playbook)), risk_class, 0.0, "unknown",
                    _session(rec.get("session")))
            elif r is None or abs(r) > _R_MAX:
                raise ValueError("unreadable r in restored outcome")
            else:
                derived = ("win" if r > 0 else
                           "loss" if r < 0 else "breakeven")
                if result is not None and result != derived:
                    raise ValueError("inconsistent restored outcome")
                outcome = TradeOutcome(
                    _label(_identity(playbook)), risk_class, r, derived,
                    _session(rec.get("session")))
            self._seen_outcome_ids.add(oid)
        except (KeyError, TypeError, ValueError):
            self.restore_bad_lines += 1
            return
        self._apply_outcome(outcome)

    def _apply_outcome(self, outcome: TradeOutcome) -> None:
        # A forged outcome (win with negative/inf R) books
        # UNKNOWN, never a fabricated win in the aggregates.
        _r = _fin(getattr(outcome, "r", None))
        if outcome.result != "unknown" and (
                _r is None or abs(_r) > _R_MAX or outcome.result != (
                    "win" if _r > 0 else
                    "loss" if _r < 0 else "breakeven")):
            outcome = replace(outcome, r=0.0, result="unknown")
        self._outcomes.append(outcome)
        if outcome.result == "unknown":
            # A non-finite R is booked UNKNOWN, never averaged:
            # NaN poisoned expectancy forever, inf read as a win
            # (desk lane 2026-12-12).
            self._unknown_outcomes += 1
            return
        self._closed += 1
        # Magnitude sanity: the running sum never goes inf.
        if abs(self._sum_r + outcome.r) <= 1e12:
            self._sum_r += outcome.r
        if outcome.result == "win":
            self._wins += 1
        for split, key in (("risk_class", outcome.risk_class),
                           ("playbook", outcome.playbook)):
            agg_map = self._outcome_agg[split]
            key = _label(key)
            if key not in agg_map and len(agg_map) >= _AGG_KEY_CAP:
                # Flood bound: excess labels fold into one bucket
                # instead of unbounded aggregate keys.
                key = "__other__"
            agg = agg_map.setdefault(key, [0, 0.0, 0])
            agg[0] += 1
            if abs(agg[1] + outcome.r) <= 1e12:
                agg[1] += outcome.r
            agg[2] += 1 if outcome.result == "win" else 0

    def _trim(self) -> None:
        """Bound retained memory: unreviewed entries always stay
        (they still owe a verdict); reviewed entries and outcomes
        keep the most recent RETAIN_CAP.  Counters keep totals."""
        reviewed = [e for e in self._entries if e.reviewed]
        if len(reviewed) > self.RETAIN_CAP:
            drop = {id(e) for e in reviewed[:-self.RETAIN_CAP]}
            self._entries = [e for e in self._entries
                             if id(e) not in drop]
        unreviewed = [e for e in self._entries if not e.reviewed]
        if len(unreviewed) > self.RETAIN_CAP:
            # A flood backlog beyond the cap is already unjudgeable
            # in useful time; bound memory, count the drop, keep
            # evaluated totals in the counters (desk lane).
            excess = unreviewed[:-self.RETAIN_CAP]
            self._dropped_unreviewed += len(excess)
            drop = {id(e) for e in excess}
            self._entries = [e for e in self._entries
                             if id(e) not in drop]
        if len(self._outcomes) > self.RETAIN_CAP:
            self._outcomes = self._outcomes[-self.RETAIN_CAP:]

    @_locked
    def record(self, proposal: DeskProposal, decision: str,
               reason: str, risk_class: str) -> LedgerEntry:
        # Vocabulary + bounded labels in every count/persisted
        # record: junk decisions are bucketed, never unbounded
        # keys; a junk proposal records as degenerate, never a
        # crash and never a bricking journal line (10**400 entry
        # persisted verbatim and crashed every restore).
        decision = _exact_str(decision)
        decision = decision if decision in _DECISIONS else "REJECT"
        reason = _label(reason, default="")
        risk_class = _exact_str(risk_class)
        risk_class = risk_class if risk_class in RISK_CLASSES \
            else RISK_HIGH
        if not isinstance(proposal, DeskProposal):
            proposal = DeskProposal(
                playbook="unknown", direction=0, entry=0.0,
                stop=0.0, tp1=None)
        else:
            proposal = _snapshot_proposal(proposal)
        _degenerate = proposal.degenerate_reason()
        if decision == "PROPOSE" and (
                _degenerate
                or not _invalidation_rule_ok(
                    proposal.invalidation)):
            # A degenerate / rule-less proposal can never be
            # recorded as proposed coverage (web6c: direct
            # record() minted participation 1.0 from junk).
            decision = "REJECT"
            reason = _label(
                reason + " [degenerate proposal cannot propose]",
                default="")
        direction = _fin(proposal.direction)
        entry_px = _geo_pos(proposal.entry)
        stop_px = _geo_pos(proposal.stop)
        tp1_px = None if proposal.tp1 is None \
            else _geo_pos(proposal.tp1)
        geometry_ok = not _degenerate
        persisted = {
            "playbook": _label(_identity(proposal.playbook)),
            "session": _session(proposal.session)}
        if geometry_ok:
            persisted.update({
                "direction": int(direction), "entry": entry_px,
                "stop": stop_px, "tp1": tp1_px})
        else:
            persisted["geometry_unreadable"] = True
        entry = LedgerEntry(
            proposal, decision, reason,
            risk_class, entry_id=uuid.uuid4().hex, ts=time.time())
        self._entries.append(entry)
        self._decision_counts[decision] = \
            self._decision_counts.get(decision, 0) + 1
        self._append({
            "type": "desk_ledger_entry", "entry_id": entry.entry_id,
            "ts": entry.ts, **persisted, "decision": decision,
            "reason": reason, "risk_class": risk_class})
        if len(self._entries) > 2 * self.RETAIN_CAP:
            self._trim()
        return entry

    @_locked
    def record_outcome(self, playbook: str, risk_class: str,
                       r: float,
                       session: str = "unknown") -> TradeOutcome:
        playbook = _label(_identity(playbook))
        risk_class = _exact_str(risk_class)
        risk_class = risk_class if risk_class in RISK_CLASSES \
            else RISK_HIGH
        # A corrupt/absurd R (junk, bool, NaN/inf, 10**400, 1e308
        # sums fabricating inf expectancy) is UNKNOWN: never a
        # crash on the close path, never a fabricated win.
        rf = _r_dressed(r)
        if rf is None or abs(rf) > _R_MAX:
            result, r = "unknown", 0.0
        else:
            r = rf
            result = ("win" if r > 0
                      else ("loss" if r < 0 else "breakeven"))
        outcome = TradeOutcome(playbook, risk_class, r, result,
                               _session(session))
        self._apply_outcome(outcome)
        self._trim()
        oid = uuid.uuid4().hex
        if len(self._seen_outcome_ids) > 20000:
            self._seen_outcome_ids.clear()
        self._seen_outcome_ids.add(oid)
        self._append({
            "type": "desk_ledger_outcome", "outcome_id": oid,
            "playbook": playbook,
            "risk_class": risk_class, "r": r,
            "result": result,
            "session": outcome.session})
        return outcome

    # -- views ------------------------------------------------------
    # Views are copies: a caller mutating a returned entry /
    # outcome must not rewrite the ledger's own record (the
    # review verdict and expectancy read the internal objects).
    @_locked
    def entries(self) -> list[LedgerEntry]:
        return [replace(e, proposal=_snapshot_proposal(e.proposal))
                for e in self._entries]

    @_locked
    def absorbed(self) -> list[LedgerEntry]:
        return [replace(e, proposal=_snapshot_proposal(e.proposal))
                for e in self._entries if e.decision == "ABSORBED"]

    @_locked
    def held(self) -> list[LedgerEntry]:
        return [replace(e, proposal=_snapshot_proposal(e.proposal))
                for e in self._entries if e.decision == "HOLD"]

    @_locked
    def rejected(self) -> list[LedgerEntry]:
        return [replace(e, proposal=_snapshot_proposal(e.proposal))
                for e in self._entries if e.decision == "REJECT"]

    @_locked
    def outcomes(self) -> list[TradeOutcome]:
        return [replace(o) for o in self._outcomes]

    # -- measurement -------------------------------------------------
    @_locked
    def stats(self) -> dict:
        """Coverage, participation and expectancy — measured from
        recorded opportunities, not from win rate alone."""
        # Forged aggregates are absent evidence, never a
        # win_rate outside [0, 1] or a participation above 1
        # feeding Kelly/coverage (size4 slice B: wins=5/closed=2
        # read win_rate 2.5, negative counts read evaluated -2).
        def _big_count(v):
            f = _fin(v)
            return int(f) if f is not None and f == int(f) \
                and 0 <= f <= 10 ** 9 else 0
        # Stored items, never a lying dict subclass's claimed
        # items() (web6c: PROPOSE 99 over one stored REJECT).
        counts = {k: _big_count(v)
                  for k, v in dict.items(self._decision_counts)
                  if k in _DECISIONS} \
            if isinstance(self._decision_counts, dict) else {}
        evaluated = sum(counts.values())
        proposed = counts.get("PROPOSE", 0)
        agg_ok = _agg_consistent(
            self._closed, self._wins, self._sum_r)
        closed = int(self._closed) if agg_ok else 0
        return {
            "evaluated": evaluated,
            "proposed": proposed,
            "rejected": counts.get("REJECT", 0),
            "absorbed": counts.get("ABSORBED", 0),
            "held": counts.get("HOLD", 0),
            "participation_rate": (proposed / evaluated
                                   if evaluated else 0.0),
            "expectancy": (self._sum_r / closed
                           if agg_ok and closed else
                           0.0 if agg_ok else None),
            "win_rate": (self._wins / closed
                         if agg_ok and closed else
                         0.0 if agg_ok else None),
            "closed": closed,
            "by_risk_class": _agg_split(
                dict.get(self._outcome_agg, "risk_class", {})
                if isinstance(self._outcome_agg, dict) else {}),
            "by_playbook": _agg_split(
                dict.get(self._outcome_agg, "playbook", {})
                if isinstance(self._outcome_agg, dict) else {}),
            "unknown_outcomes": _big_count(self._unknown_outcomes),
            "dropped_unreviewed": _big_count(
                self._dropped_unreviewed),
            "missed": _big_count(
                dict.get(self._verdict_counts, "MISSED")
                if isinstance(self._verdict_counts, dict) else None),
            "justified": _big_count(
                dict.get(self._verdict_counts, "JUSTIFIED")
                if isinstance(self._verdict_counts, dict) else None),
        }

    #: Bars one review call will index.  Beyond this the oldest
    #: bars drop (entries stay pending, never aged into a
    #: verdict) — work is bounded honestly, not quadratic.
    REVIEW_BAR_CAP = 500_000

    def _reviewable(self):
        # An entry with no readable ts (restored unknown-ts is
        # stamped +inf, "never judgeable") earns no verdict on
        # EITHER review path (judge5b: review_missed judged it
        # MISSED against bars that may predate it).
        return [e for e in self._entries
                if not e.reviewed and e.decision in (
                    "REJECT", "ABSORBED", "HOLD", "CONFLICT_LOST")
                and _fin(e.ts) is not None
                and type(e.proposal) is DeskProposal
                and not e.proposal.degenerate_reason()
                and e.proposal.tp1 is not None]

    @staticmethod
    def _verdict(stop_idx, tp_idx):
        """(verdict, reason) from first-touch indices; stop wins
        a same-bar tie, as live.  Neither touched -> None."""
        if stop_idx is not None and (
                tp_idx is None or stop_idx <= tp_idx):
            return "JUSTIFIED", "price hit the stop first"
        if tp_idx is not None:
            return ("MISSED",
                    "price reached TP1 without touching the stop")
        return None

    @_locked
    def review_missed(self, highs: list[float],
                      lows: list[float]) -> list[MissedReview]:
        """Retrospective review of rejected/unexecuted opportunities
        against what price did afterwards.

        ``highs``/``lows`` are the bars after the opportunity, in
        order.  TP1 before stop = MISSED; stop first or TP1 never
        reached = JUSTIFIED.  Bars are cleaned and prefix-indexed
        ONCE (the old per-entry rebuild was quadratic: 50 entries
        x 200k bars took ~40s)."""
        entries = self._reviewable()
        if not entries:
            return []
        def _exact_seq(v):
            # Underlying storage, capped before any work: a
            # lying list __iter__ raised/forged bars, and a
            # huge list was fully materialized before the cap
            # slice (web5c).
            if isinstance(v, list):
                n = list.__len__(v)
                return [list.__getitem__(v, i) for i in range(
                    max(0, n - self.REVIEW_BAR_CAP), n)]
            if isinstance(v, tuple):
                n = tuple.__len__(v)
                return [tuple.__getitem__(v, i) for i in range(
                    max(0, n - self.REVIEW_BAR_CAP), n)]
            return []
        hs, ls = _exact_seq(highs), _exact_seq(lows)
        # Bars live in the executor price envelope: a 1e9 high
        # is corrupt evidence, not a TP1 touch (judge5b).
        # Each bar validated ONCE (b39c: the comprehension
        # called _geo_pos 6x per pair — same verdicts, ~6x
        # the constant on a 200k-bar review).
        finite = []
        for hi, lo in zip(hs, ls):
            fhi, flo = _geo_pos(hi), _geo_pos(lo)
            if fhi is not None and flo is not None \
                    and fhi >= flo:
                finite.append((fhi, flo))
        if not finite:
            return []  # corrupt bars earn no verdict
        # Prefix extrema are monotone, so first-touch is a binary
        # search per entry instead of a scan.
        pref_max: list[float] = []
        pref_min: list[float] = []
        cur_max, cur_min = -math.inf, math.inf
        for hi, lo in finite:
            cur_max = max(cur_max, hi)
            cur_min = min(cur_min, lo)
            pref_max.append(cur_max)
            pref_min.append(cur_min)
        neg_min = [-v for v in pref_min]  # ascending for bisect

        def first_max_at_least(level):
            i = bisect.bisect_left(pref_max, level)
            return i if i < len(pref_max) else None

        def first_min_at_most(level):
            i = bisect.bisect_left(neg_min, -level)
            return i if i < len(neg_min) else None

        reviews: list[MissedReview] = []
        for entry in entries:
            p = entry.proposal
            if p.direction > 0:
                stop_idx = first_min_at_most(float(p.stop))
                tp_idx = first_max_at_least(float(p.tp1))
            else:
                stop_idx = first_max_at_least(float(p.stop))
                tp_idx = first_min_at_most(float(p.tp1))
            got = self._verdict(stop_idx, tp_idx)
            if got is None:
                verdict, reason = "JUSTIFIED", "price never reached TP1"
            else:
                verdict, reason = got
            self._apply_verdict(entry, verdict)
            reviews.append(MissedReview(
                _label(p.playbook), verdict, reason))
        self._trim()
        return reviews

    def _apply_verdict(self, entry: LedgerEntry, verdict: str) -> None:
        entry.reviewed = True
        entry.review_verdict = verdict
        self._verdict_counts[verdict] += 1
        self._append({"type": "desk_ledger_review",
                      "entry_id": entry.entry_id,
                      "verdict": verdict})

    @_locked
    def review_missed_bars(
            self, bars: list[tuple[float, float, float]]
    ) -> list[MissedReview]:
        """Live missed review against timestamped bars
        ``(epoch, high, low)``.  Each unreviewed rejected/
        unexecuted entry is judged only on bars AFTER it existed
        (an unknown entry ts never judges), and only a RESOLVED
        path earns a verdict: TP1 before stop = MISSED, stop
        first = JUSTIFIED.  Unresolved stays pending — never aged
        into a verdict by bar count (owner 2026-12-12).  Bars are
        cleaned, sorted and segment-indexed once; each entry is
        two O(log bars) first-touch queries, not a full scan."""
        entries = [e for e in self._reviewable()
                   if _fin(e.ts) is not None]
        if not entries:
            return []
        if isinstance(bars, list):
            _n = list.__len__(bars)
            _bars = [list.__getitem__(bars, i) for i in range(
                max(0, _n - self.REVIEW_BAR_CAP), _n)]
        elif isinstance(bars, tuple):
            _n = tuple.__len__(bars)
            _bars = [tuple.__getitem__(bars, i) for i in range(
                max(0, _n - self.REVIEW_BAR_CAP), _n)]
        else:
            _bars = []
        rows = []
        for row in _bars:
            # Underlying storage read directly (a subclass
            # __getitem__ override never forges a bar), without
            # a per-row generator (b39c constant factor).
            if isinstance(row, list) and list.__len__(row) == 3:
                ts = list.__getitem__(row, 0)
                hi = list.__getitem__(row, 1)
                lo = list.__getitem__(row, 2)
            elif isinstance(row, tuple) \
                    and tuple.__len__(row) == 3:
                ts = tuple.__getitem__(row, 0)
                hi = tuple.__getitem__(row, 1)
                lo = tuple.__getitem__(row, 2)
            else:
                continue
            # Validated once per bar (b39c: _fin/_geo_pos ran
            # 8x per row; under battery load that constant —
            # not any quadratic — blew the review budget).
            fts, fhi, flo = _fin(ts), _geo_pos(hi), _geo_pos(lo)
            if fts is None or fhi is None or flo is None \
                    or fhi < flo:
                continue
            rows.append((fts, fhi, flo))
        # Duplicate timestamps are contradictory evidence for
        # one instant (judge4b: a forged twin bar manufactured
        # MISSED) — neither copy earns a verdict.
        _seen_ts: set[float] = set()
        _dup_ts: set[float] = set()
        for _ts, _hi, _lo in rows:
            (_dup_ts if _ts in _seen_ts else _seen_ts).add(_ts)
        rows = [r for r in rows if r[0] not in _dup_ts]
        # Timestamps are unique after dedup and finite, so a
        # plain tuple sort orders by ts alone (no key calls).
        rows.sort()
        rows = rows[-self.REVIEW_BAR_CAP:]
        if not rows:
            return []
        stamps = [r[0] for r in rows]
        # Iterative segment trees: min-low and max-high.
        size = 1
        while size < len(rows):
            size *= 2
        min_low = [math.inf] * (2 * size)
        max_high = [-math.inf] * (2 * size)
        for i, (_, hi, lo) in enumerate(rows):
            min_low[size + i] = lo
            max_high[size + i] = hi
        # Level-wise build (b39c): same heap layout and values
        # as the per-node loop, C-speed map over each level.
        _lvl = size // 2
        while _lvl >= 1:
            min_low[_lvl:2 * _lvl] = map(
                min, min_low[2 * _lvl:4 * _lvl:2],
                min_low[2 * _lvl + 1:4 * _lvl:2])
            max_high[_lvl:2 * _lvl] = map(
                max, max_high[2 * _lvl:4 * _lvl:2],
                max_high[2 * _lvl + 1:4 * _lvl:2])
            _lvl //= 2

        def first_touch(tree, start, level, want_min):
            """First index >= start whose leaf crosses level."""
            def crosses(node):
                return (tree[node] <= level if want_min
                        else tree[node] >= level)
            # Walk segments covering [start, len) left to right.
            lo_i, hi_i = start + size, len(rows) + size
            stack = []
            while lo_i < hi_i:
                if lo_i % 2 == 1:
                    stack.append(lo_i)
                    lo_i += 1
                if hi_i % 2 == 1:
                    hi_i -= 1
                    stack.append(hi_i)
                lo_i //= 2
                hi_i //= 2
            for node in sorted(stack, key=lambda n: (
                    n << (size.bit_length() - n.bit_length()))):
                if not crosses(node):
                    continue
                while node < size:
                    node = 2 * node
                    if not crosses(node):
                        node += 1
                return node - size
            return None

        reviews: list[MissedReview] = []
        for entry in entries:
            p = entry.proposal
            start = bisect.bisect_right(stamps, float(entry.ts))
            if start >= len(rows):
                continue
            if p.direction > 0:
                stop_idx = first_touch(
                    min_low, start, float(p.stop), True)
                tp_idx = first_touch(
                    max_high, start, float(p.tp1), False)
            else:
                stop_idx = first_touch(
                    max_high, start, float(p.stop), False)
                tp_idx = first_touch(
                    min_low, start, float(p.tp1), True)
            got = self._verdict(stop_idx, tp_idx)
            if got is None:
                continue  # unresolved: stays pending
            verdict, reason = got
            self._apply_verdict(entry, verdict)
            reviews.append(MissedReview(
                _label(p.playbook), verdict, reason))
        self._trim()
        return reviews


def _agg_split(agg: dict) -> dict:
    """Expectancy split from running aggregates (closed, sum_r,
    wins) — same shape as _expectancy_split, survives trimming.
    A non-finite sum is absent, never inf expectancy."""
    out = {}
    if not isinstance(agg, dict):
        return out
    # Label variants ("qm" / " qm " / "QM" / "qm\u200b") are
    # ONE aggregate: merging, never overwriting (intel5c:
    # the padded copy silently replaced the real row).
    merged: dict[str, list] = {}
    for name, row in sorted(
            dict.items(agg), key=lambda kv: _label(kv[0])):
        closed = sum_r = wins = None
        if isinstance(row, list) and list.__len__(row) == 3:
            closed, sum_r, wins = (
                list.__getitem__(row, i) for i in range(3))
        elif isinstance(row, tuple) and tuple.__len__(row) == 3:
            closed, sum_r, wins = (
                tuple.__getitem__(row, i) for i in range(3))
        key = _canon_label(_label(name)) or _label(name)
        display = key.upper() if key in (
            "low", "medium", "high") else (
            "__other__" if key == "other"
            and _label(name) == "__other__" else key)
        slot = merged.setdefault(
            key, [display, 0, 0.0, 0, True])
        if not _agg_consistent(closed, wins, sum_r):
            slot[4] = False
            continue
        slot[1] += int(closed)
        slot[2] += float(sum_r)
        slot[3] += int(wins)
    for _key, (label, closed, sum_r, wins, ok) in \
            sorted(merged.items()):
        if not ok or not _agg_consistent(closed, wins, sum_r):
            # Forged aggregate: absent, never win_rate 2.5 /
            # expectancy 5e11 / a crash on junk row shapes.
            out[label] = {
                "closed": 0, "expectancy": None,
                "win_rate": None, "total_r": None}
            continue
        out[label] = {
            "closed": closed,
            "expectancy": sum_r / closed if closed else None,
            "win_rate": wins / closed if closed else 0.0,
            "total_r": float(sum_r)}
    return out


def _expectancy_split(outcomes, key) -> dict:
    """Expectancy/win-rate per group — risk class must prove it
    separates outcomes, playbook must prove its own edge."""
    groups: dict[str, list] = {}
    seen: set[int] = set()
    for o in outcomes if isinstance(outcomes, (list, tuple)) else ():
        if id(o) in seen:
            continue  # one outcome aliased xN is one trade
        seen.add(id(o))
        r = _fin(getattr(o, "r", None))
        result = getattr(o, "result", None)
        # Only a self-consistent outcome counts: a "win" with
        # negative R fabricated win_rate 1.0, junk R/result
        # crashed or counted as a closed trade.
        if r is None or abs(r) > _R_MAX or result != (
                "win" if r > 0 else
                "loss" if r < 0 else "breakeven"):
            continue
        try:
            name = _label(key(o))
        except Exception:  # noqa: BLE001,S112 — junk key, no group
            continue
        # Label variants are one group (intel5c).
        canon = _canon_label(name) or name
        if canon not in groups and len(groups) >= _AGG_KEY_CAP:
            canon, name = "__other__", "__other__"
        slot = groups.setdefault(canon, (name, []))
        slot[1].append((r, result))
    out = {}
    for _canon, (name, rows) in sorted(groups.items()):
        total = sum(r for r, _ in rows)
        finite = math.isfinite(total)
        out[name] = {
            "closed": len(rows),
            "expectancy": total / len(rows) if finite else None,
            "win_rate": (sum(1 for _, res in rows if res == "win")
                         / len(rows)),
            "total_r": total if finite else None}
    return out


def _deduped_pieces(pieces) -> list:
    """Confluence pieces deduplicated by canonical identity
    (homoglyph/leet twins are one piece) before assessment."""
    if isinstance(pieces, list):
        rows = [list.__getitem__(pieces, i)
                for i in range(min(list.__len__(pieces), 256))]
    elif isinstance(pieces, tuple):
        rows = [tuple.__getitem__(pieces, i)
                for i in range(min(tuple.__len__(pieces), 256))]
    else:
        return []
    out = []
    seen = set()
    for piece in rows:
        key = _canon_label(piece).translate(_LEET)
        if not key or not key.isascii() or key in seen:
            continue
        seen.add(key)
        out.append(_label(piece))
        if len(out) >= 64:
            break
    return out


class ConsolidatedDesk:
    """The consolidated desk: one trading intelligence over all
    playbooks.  Every playbook keeps its identity; the desk
    evaluates each proposal, resolves overlaps and conflicts, and
    decides which opportunities deserve capital — with the risk
    class on every proposal and every rejection recorded.

    The desk evaluates CONTINUOUSLY across all sessions: it is
    never blind to a valid opportunity because it is waiting on
    one particular strategy or timeframe (owner clarification
    2026-12-11).  It holds no session or timeframe state that
    would gate evaluation — every proposal is evaluated when it
    arrives, whatever the session.
    """

    def __init__(self, ledger_path: str | Path | None = None) -> None:
        self.ledger = OpportunityLedger(ledger_path)
        # Active (proposed, not yet closed) proposals, for conflict
        # resolution.  Keyed by playbook name.
        self._active: dict[str, DeskProposal] = {}
        self._lock = threading.RLock()

    def _overlaps(self, a: DeskProposal, b: DeskProposal) -> bool:
        """Two proposals overlap when their entries sit within one
        risk distance of each other — the same level band."""
        ea, eb = _pos(a.entry), _pos(b.entry)
        if ea is None or eb is None:
            return True  # unreadable overlap: fail closed
        band = max(a.risk_distance, b.risk_distance)
        return abs(ea - eb) <= band

    @_locked
    def evaluate(self, proposal: DeskProposal,
                 conviction_mode: str = "fixed") -> DeskDecision:
        """Evaluate one proposal.  Returns PROPOSE, REJECT,
        ABSORBED, CONFLICT_LOST or HOLD — with the reason recorded
        in the ledger either way."""
        # Snapshot first: the decision, active set and ledger
        # must judge the proposal as evaluated, never as the
        # caller later mutates it (aliasing stacked a duplicate
        # thesis past conflict + cap — size4 slice B).
        _orig_risk15 = classify_trade_risk(proposal) \
            if isinstance(proposal, DeskProposal) else None
        if isinstance(proposal, DeskProposal):
            proposal = _snapshot_proposal(proposal)
        # Canonical identity: an unhashable playbook crashed the
        # active-set insert after assessment, unrecorded.
        risk = classify_trade_risk(proposal)
        if _orig_risk15 is not None and (
                "geometry_dissent" in _orig_risk15.factors):
            risk = _orig_risk15
        if not isinstance(proposal, DeskProposal):
            decision = DeskDecision(
                "REJECT", "degenerate proposal: unreadable proposal",
                risk, proposal, ledger=self.ledger)
            self.ledger.record(proposal, "REJECT", decision.reason,
                               risk.risk_class)
            return decision
        # Identity (active/conflict/cap key) is separate from
        # the display label; a proposal with no identity is
        # degenerate-rejected below before it can take a slot.
        _ident = _identity(proposal.playbook)
        _key = _identity_key(proposal.playbook)
        _name = _label(_ident if _ident is not None
                       else proposal.playbook)
        # Score-bin calibrated conviction (P2, 2026-12-11): what
        # win rate this playbook's history actually delivered in
        # the candidate's AsymmetryScore bin.  Computed once, it
        # rides every decision below — including rejections, so a
        # refused candidate still carries its measured conviction
        # for the record.  None when the proposal carries no
        # AsymmetryScore (unscored).  NEVER a gate.
        conviction = None
        try:
            from .conviction import calibrated_conviction
            conviction = calibrated_conviction(
                _name, _fin(proposal.asym_score),
                mode=conviction_mode)
        except Exception:
            conviction = None
        # The unified opportunity assessment (the single contract):
        # calibrated conviction, deduplicated evidence, and the
        # entry decision.  It never overrides a hard rejection —
        # it runs after them — and a "wait" holds the proposal
        # (the setup waits for confirmation; it is not deleted).
        assessment = None
        try:
            from .opportunity_assessment import assess_opportunity
            # Exact bools only: lower_tf_confirmed="false" is
            # truthy and bypassed the confirmation hold into
            # PROPOSE.  Junk geometry/session/regime sanitize to
            # absent so the assessment cannot crash into a bypass.
            assessment = assess_opportunity(
                playbook=_name,
                direction=(int(_fin(proposal.direction))
                           if _fin(proposal.direction)
                           in (1.0, -1.0) else 0),
                entry=_pos(proposal.entry) or 0.0,
                invalidation=_pos(proposal.invalidation_level) or 0.0,
                broker_stop=_pos(proposal.stop) or 0.0,
                targets=[t for t in (_pos(proposal.tp1),
                                     _pos(proposal.tp2),
                                     _pos(proposal.tp3))
                         if t is not None],
                session=_session(proposal.session),
                regime=_label(proposal.regime),
                confluence_pieces=_deduped_pieces(
                    proposal.confluence_pieces),
                first_touch_declared=(
                    proposal.first_touch_declared is True),
                lower_tf_confirmed=(
                    proposal.lower_tf_confirmed is True),
                lower_tf_measured=(
                    proposal.lower_tf_measured is True),
                risk_class=risk.risk_class,
                risk_reasons=list(risk.factors))
        except Exception:
            assessment = None
        # HARD rejections only (never the risk class — a HIGH-risk
        # trade is proposed, never deleted).
        _degenerate = proposal.degenerate_reason()
        if _degenerate:
            decision = DeskDecision(
                "REJECT", f"degenerate proposal: {_degenerate}",
                risk, proposal, ledger=self.ledger,
                conviction=conviction)
            self.ledger.record(proposal, "REJECT", decision.reason,
                               risk.risk_class)
            return decision
        if not _invalidation_rule_ok(proposal.invalidation):
            decision = DeskDecision(
                "REJECT",
                "no invalidation rule — unacceptable regardless of score",
                risk, proposal, ledger=self.ledger,
                conviction=conviction)
            self.ledger.record(proposal, "REJECT", decision.reason,
                               risk.risk_class)
            return decision
        # Junk lower-TF flags hold: only exact bools say whether
        # the lower TFs were measured/confirmed — "false", 1,
        # None proposed as "unmeasured" degraded fallback.
        if not isinstance(proposal.lower_tf_measured, bool) \
                or not isinstance(proposal.lower_tf_confirmed, bool):
            decision = DeskDecision(
                "HOLD",
                "lower-TF measurement unreadable — held fail-closed",
                risk, proposal, ledger=self.ledger,
                conviction=conviction)
            self.ledger.record(proposal, "HOLD", decision.reason,
                               risk.risk_class)
            return decision
        # A junk/unreadable assessment holds, never proposes:
        # an exception or an entry_decision outside the
        # contract vocabulary is not a "ready".
        if assessment is None or getattr(
                assessment, "entry_decision", None) not in (
                "ready", "wait_for_confirmation"):
            decision = DeskDecision(
                "HOLD",
                "opportunity assessment unreadable — held fail-closed",
                risk, proposal, ledger=self.ledger,
                conviction=conviction)
            self.ledger.record(proposal, "HOLD", decision.reason,
                               risk.risk_class)
            return decision
        # The unified assessment's entry decision: a "wait" holds
        # the proposal (the setup waits for confirmation — it is
        # recorded, not deleted, and re-evaluated when the next
        # proposal arrives).  Only when the lower TFs were actually
        # measured; an unmeasured assessment returns "ready".
        if assessment.entry_decision == "wait_for_confirmation":
            decision = DeskDecision(
                "HOLD",
                "waiting for lower-TF confirmation at the zone",
                risk, proposal, ledger=self.ledger,
                assessment=assessment, conviction=conviction)
            self.ledger.record(proposal, "HOLD", decision.reason,
                               risk.risk_class)
            return decision
        # Conflict resolution against EVERY active proposal
        # (concurrency audit 2026-12-12: the old loop broke on
        # the first active the newcomer beat or tied, so equal-
        # risk same-direction duplicates all proposed — a flood
        # of correlated downside earners stacked one thesis —
        # and a newcomer worse than a later active was never
        # checked against it).
        # Identity-key validation, cached per (key, proposal
        # object, playbook): canon-labelling every active on
        # every evaluate made the 20k flood quadratic-feeling
        # (web6c); a swapped proposal is a new object and
        # revalidates.
        _validated = getattr(self, "_active_validated", None)
        if not isinstance(_validated, set):
            _validated = self._active_validated = set()
        if len(_validated) > 8192:
            _validated.clear()
        _active_bad = not isinstance(self._active, dict)
        if not _active_bad:
            for _n, _a in dict.items(self._active):
                if type(_a) is not DeskProposal \
                        or type(_n) is not str:
                    _active_bad = True
                    break
                _vk = (_n, id(_a), _a.playbook
                       if type(_a.playbook) is str else None)
                if _vk in _validated:
                    continue
                if _n != _identity_key(_a.playbook):
                    _active_bad = True
                    break
                _validated.add(_vk)
        if _active_bad:
            # Mutated/corrupt active set: conflict accounting
            # is unprovable — hold, never crash or stack past
            # a ghost (web5c).
            decision = DeskDecision(
                "HOLD",
                "active set unreadable — held fail-closed",
                risk, proposal, ledger=self.ledger,
                conviction=conviction)
            self.ledger.record(proposal, "HOLD", decision.reason,
                               risk.risk_class)
            return decision
        _supersede: list[str] = []
        for name, active in list(dict.items(self._active)):
            if name == _key:
                continue
            if not self._overlaps(proposal, active):
                continue
            active_risk = classify_trade_risk(active)
            _mine = _risk_rank(risk.risk_class)
            _theirs = _risk_rank(active_risk.risk_class)
            if proposal.direction == active.direction:
                if _mine >= _theirs:
                    # Equal or worse: first thesis stands, the
                    # duplicate is absorbed (recorded, not traded).
                    decision = DeskDecision(
                        "ABSORBED",
                        f"same-direction overlap with {_label(name)} "
                        f"({active_risk.risk_class} stands over "
                        f"{risk.risk_class})",
                        risk, proposal, ledger=self.ledger,
                        conviction=conviction)
                    self.ledger.record(
                        proposal, "ABSORBED", decision.reason,
                        risk.risk_class)
                    return decision
                _supersede.append(name)
                continue
            if _mine > _theirs:
                decision = DeskDecision(
                    "CONFLICT_LOST",
                    f"opposite-direction conflict with {_label(name)} "
                    f"({active_risk.risk_class} beats "
                    f"{risk.risk_class})",
                    risk, proposal, ledger=self.ledger,
                    conviction=conviction)
                self.ledger.record(
                    proposal, "CONFLICT_LOST", decision.reason,
                    risk.risk_class)
                return decision
            if _mine == _theirs:
                decision = DeskDecision(
                    "HOLD",
                    f"opposite-direction conflict with {_label(name)} at "
                    f"equal risk ({risk.risk_class}) — held for review",
                    risk, proposal, ledger=self.ledger,
                    conviction=conviction)
                self.ledger.record(proposal, "HOLD", decision.reason,
                                   risk.risk_class)
                return decision
            _supersede.append(name)
        # Cap counts active proposals too (concurrency audit
        # 2026-12-12): a same-bar flood all read open_positions=0
        # and every one proposed.  Actives are capital committed
        # to a thesis; load is max(filled, active) — filled are
        # also active, so no double count.  Checked after
        # conflict resolution so a better newcomer superseding
        # an active is not cap-rejected for the slot it frees.
        # Stored keys: a lying dict __iter__/__len__ claimed
        # an empty active set and a fourth thesis stacked
        # past the cap (web6c).
        _active_n = len([n for n, _a in dict.items(self._active)
                         if n != _key]) - len(_supersede)
        if max(proposal.open_positions, _active_n) >= MAX_POSITIONS:
            decision = DeskDecision(
                "REJECT",
                f"position cap reached ({MAX_POSITIONS})",
                risk, proposal, ledger=self.ledger,
                conviction=conviction)
            self.ledger.record(proposal, "REJECT", decision.reason,
                               risk.risk_class)
            return decision
        decision = DeskDecision("PROPOSE", risk.reason, risk, proposal,
                              ledger=self.ledger,
                              assessment=assessment,
                              conviction=conviction)
        # win5b: ledger FIRST.  Recording after the active-set
        # mutation meant a ledger IO failure lost the decision
        # but kept the slot (and dropped the superseded actives)
        # — a retry then conflicted against its own ghost.
        self.ledger.record(proposal, "PROPOSE", decision.reason,
                           risk.risk_class)
        for _old in _supersede:
            # Better newcomer wins the level: superseded actives
            # leave the active set (their ledger entries stand).
            dict.pop(self._active, _old, None)
        # Proposed: record it active for future conflict checks
        # (its own copy — mutating the decision's proposal must
        # not move the active entry out of conflict/cap range).
        dict.__setitem__(
            self._active, _key, _snapshot_proposal(proposal))
        return decision

    @_locked
    def close_active(self, playbook: str) -> None:
        """A proposed trade closed (or was cancelled): it leaves
        the active set so later proposals are not conflicted
        against a dead trade."""
        key = _identity_key(playbook)
        if key is not None and isinstance(self._active, dict):
            dict.pop(self._active, key, None)


def _risk_rank(risk_class: str) -> int:
    """LOW is best (0), HIGH is worst (2) — for conflict comparison."""
    return {"LOW": 0, "MEDIUM": 1, "HIGH": 2}.get(
        str(risk_class).upper(), 2)


# ------------------------------------------------------------- lifecycle

_LIFECYCLE_ORDER = ("SETUP", "CONFIRMED", "ACTIVATED", "TP1",
                    "BREAKEVEN", "TP2", "CLOSED")

#: Allowed transitions (state -> next states).  CLOSED is reachable
#: from ACTIVATED (stop-out without TP1), TP1, BREAKEVEN and TP2 —
#: a trade that never reaches TP1 still closes and is recorded.
#: TP1 and BREAKEVEN can arrive in either order: TP1 banks first
#: and breakeven follows, or breakeven is EARNED first (a funding /
#: structure event arms it before price reaches TP1) and TP1 banks
#: after.  The lifecycle orders the steps as they HAPPEN — it never
#: invents a TP1 that did not bank.
_LIFECYCLE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "START": ("SETUP", "CLOSED"),
    "SETUP": ("CONFIRMED", "CLOSED"),
    # TP1/BREAKEVEN imply the fill happened (ACTIVATED) even if
    # that advance was swallowed live; CLOSED is reachable from
    # every state — a close must always record its outcome,
    # never raise and lose it (desk audit 2026-12-12).
    "CONFIRMED": ("ACTIVATED", "TP1", "BREAKEVEN", "CLOSED"),
    "ACTIVATED": ("TP1", "BREAKEVEN", "CLOSED"),
    "TP1": ("BREAKEVEN", "TP2", "CLOSED"),
    "BREAKEVEN": ("TP1", "TP2", "CLOSED"),
    "TP2": ("CLOSED",),
    "CLOSED": (),
}


@dataclass
class LifecycleNotification:
    """One lifecycle notification, in firing order.  The runner
    sends these via the existing _send_alert path; the desk only
    orders them (the desk never sends Telegram itself)."""
    state: str
    text: str
    playbook: str
    risk_class: str


class TradeLifecycle:
    """One trade's lifecycle: SETUP -> CONFIRMED -> ACTIVATED ->
    TP1 -> BREAKEVEN -> TP2 -> CLOSED.  Decisions follow the
    strategy's predefined policy — never revenge, never FOMO, never
    attachment to a prediction.  The final step records the outcome
    against the originating strategy AND the risk class."""

    def __init__(self, decision: DeskDecision,
                 ledger: OpportunityLedger | None = None) -> None:
        # Junk decision/proposal: a degenerate HIGH placeholder,
        # never an AttributeError losing the close outcome.
        proposal = getattr(decision, "proposal", None)
        if not isinstance(proposal, DeskProposal):
            proposal = DeskProposal(
                playbook="unknown", direction=0, entry=0.0,
                stop=0.0, tp1=None)
            decision = DeskDecision(
                "REJECT", "unreadable decision",
                RiskAssessment(RISK_HIGH, ["degenerate_geometry"]),
                proposal)
        self.decision = decision
        # Snapshot: mutating the caller's proposal after the
        # decision forged the playbook/session the outcome
        # booked under (judge4b aliasing).  Only a PROPOSE
        # decision can book an outcome — a REJECT/HOLD
        # lifecycle closing manufactured a closed trade.
        self.proposal = _snapshot_proposal(proposal)
        self._proposed = getattr(decision, "decision", None) \
            == "PROPOSE"
        rc = _exact_str(getattr(getattr(decision, "risk", None),
                                "risk_class", None))
        self.risk_class = rc if rc in RISK_CLASSES else RISK_HIGH
        # Frozen at construction (web5c): mutating
        # self.proposal.playbook / self.risk_class after the
        # decision booked the outcome under another identity.
        self._book_playbook = _label(self.proposal.playbook)
        self._book_risk = self.risk_class
        self._book_session = _session(self.proposal.session)
        self._book_direction = self.proposal.direction
        cand = ledger if ledger is not None else getattr(
            decision, "ledger", None)
        self._ledger = cand if isinstance(
            cand, OpportunityLedger) else None
        self.state = "START"
        self.notifications: list[LifecycleNotification] = []
        self._outcome_recorded = False
        # An outcome books only once the trade reached
        # CONFIRMED (the fill advance may be swallowed from
        # there): a START/SETUP close is a cancellation, and
        # its stray r manufactured a closed win (judge5b).
        self._outcome_eligible = False

    def advance(self, event: str,
                r: float | None = None) -> LifecycleNotification:
        """Advance the lifecycle by one event.  Out-of-order events
        raise ValueError — the lifecycle never skips a step and
        never goes backwards."""
        event = _exact_str(event)
        if event is None or not event.strip():
            raise ValueError("lifecycle: bad event")
        nxt = _canon_label(event).upper()
        # A junk R (NaN/inf/bool/string/absurd) is no outcome
        # measurement: it must not consume the one recording
        # slot and block the valid R behind it (intel5c:
        # CLOSED r=NaN then r=2.0 booked UNKNOWN, lost 2R).
        _r = _fin(r)
        r_ok = _r is not None and abs(_r) <= _R_MAX
        if nxt == self.state:
            # Idempotent: a repeated event (double tick action)
            # returns the existing notification, never raises.
            # A CLOSED repeat carrying the R the first close lacked
            # still records the outcome, exactly once (desk lane:
            # close-then-late-r lost the outcome entirely).
            if nxt == "CLOSED" and r_ok \
                    and self._proposed and self._outcome_eligible \
                    and not self._outcome_recorded \
                    and self._ledger is not None:
                self._outcome_recorded = True
                self._ledger.record_outcome(
                    self._book_playbook, self._book_risk, _r,
                    session=self._book_session)
            if type(self.notifications) is not list:
                self.notifications = []
            for note in reversed(self.notifications):
                if note.state == nxt:
                    return note
        allowed = _LIFECYCLE_TRANSITIONS.get(self.state, ())
        if nxt not in allowed:
            raise ValueError(
                f"lifecycle: cannot go {self.state} -> {nxt} "
                f"(allowed: {allowed})")
        if type(self.notifications) is not list:
            # Mutated notification log: reset, never crash
            # the advance and lose the close (web6c).
            self.notifications = []
        self.state = nxt
        if nxt in ("CONFIRMED", "ACTIVATED", "TP1",
                   "BREAKEVEN", "TP2"):
            self._outcome_eligible = True
        text = (
            f"GOLD · {'BUY' if self._book_direction == 1 else 'SELL' if self._book_direction == -1 else 'UNKNOWN'} "
            f"— {self._book_risk} RISK — "
            f"{self._book_playbook} — "
            f"{nxt}")
        note = LifecycleNotification(
            nxt, text, self._book_playbook, self._book_risk)
        self.notifications.append(note)
        if nxt == "CLOSED" and self._ledger is not None \
                and self._proposed and self._outcome_eligible \
                and r_ok and not self._outcome_recorded:
            self._outcome_recorded = True
            self._ledger.record_outcome(
                self._book_playbook, self._book_risk, _r,
                session=self._book_session)
        return note


# ------------------------------------------------------- setup lifecycle
#: Setup states (owner case 2026-12-11).  A setup is a PRE-trade
#: opportunity; its lifecycle is separate from a trade's lifecycle
#: (TradeLifecycle, above).  The states:
#:   READY — the setup is live and may be entered.
#:   WAIT_FOR_CONFIRMATION — no lower-TF confirmation yet; the
#:     setup waits (it never enters on the setup's own entry).
#:   WAIT_FOR_RECLAIM — price swept past invalidation intraday
#:     but no H1 close has gone through it yet; the setup waits to
#:     see whether price reclaims (back to READY) or closes
#:     through (INVALIDATED).
#:   INVALIDATED — an H1 close went through the far edge.  The
#:     setup is DEAD, never resurrected — a later recovery to the
#:     old target does not revive it.
#:   RE_ENTRY_CANDIDATE — after invalidation, price reclaimed and
#:     formed a NEW sweep+reclaim setup.  It is a separate
#:     candidate with its own entry/stop/risk (its own setup_id).
#:   EXPIRED — validity conviction collapsed without firing
#:     (owner 2026-12-12: never aged out by bar count).
SETUP_STATES = ("READY", "WAIT_FOR_CONFIRMATION", "WAIT_FOR_RECLAIM",
                "INVALIDATED", "RE_ENTRY_CANDIDATE", "EXPIRED")


def _parsed_bar(bar) -> dict | None:
    """A bar the setup lifecycle may judge, parsed ONCE into
    exact floats: dict with finite positive low/high/close in
    the executor envelope, high >= low, close (and open, when
    carried) INSIDE [low, high].  Junk raised into on_bar; an
    inf/1e12 high booked a target; a lying dict re-read
    (get sound, __getitem__ forged) manufactured the outcome
    (web5c) — helpers judge this parsed copy only."""
    if not isinstance(bar, dict):
        return None
    low = _geo_pos(dict.get(bar, "low"))
    high = _geo_pos(dict.get(bar, "high"))
    close = _geo_pos(dict.get(bar, "close"))
    if low is None or high is None or close is None or high < low:
        return None
    if not low <= close <= high:
        return None
    if dict.get(bar, "open") is not None:
        open_px = _geo_pos(dict.get(bar, "open"))
        if open_px is None or not low <= open_px <= high:
            return None
    return {"low": low, "high": high, "close": close}


def _sound_bar(bar) -> bool:
    return _parsed_bar(bar) is not None


class SetupLifecycle:
    """One setup's lifecycle (pre-trade), per the owner case.

    The Dec 2-3, 2026 OB long: entry 3,658.5, invalidation
    3,645.63 (the OB far edge), broker stop 3,643.7, target
    3,690.4.  Price swept to 3,641.33, H1 candles closed below the
    stop, then recovered to 3,690.5.  The rulings, enforced here:

    (b) an H1 close through the far edge INVALIDATES the setup —
        the original trade is dead, never resurrected because
        price eventually hit the old target;
    (c) the recovery is a SEPARATE re-entry candidate (sweep +
        reclaim) with its own entry, stop and risk;
    (d) the booked trade outcome is fixed at the exit (stop /
        invalidation / target) — a later recovery never rewrites
        it.
    """

    def __init__(self, *, setup_id: str, playbook: str,
                 direction: int, entry: float, invalidation: float,
                 broker_stop: float, target: float,
                 ob_top: float, ob_bottom: float,
                 atr: float = 0.0,
                 initial_state: str = "READY",
                 max_age_bars: int | None = None) -> None:
        if _fin(direction) not in (1.0, -1.0):
            raise ValueError("setup direction is not +/-1")
        for _nm, _v in (("entry", entry), ("invalidation", invalidation),
                        ("broker_stop", broker_stop), ("target", target),
                        ("ob_top", ob_top), ("ob_bottom", ob_bottom)):
            if _geo_pos(_v) is None:
                raise ValueError(
                    f"setup {_nm} is not a finite positive price")
        initial_state = _exact_str(initial_state)
        if initial_state not in SETUP_STATES:
            raise ValueError("setup state unknown")
        entry, invalidation, broker_stop, target = (
            _geo_pos(entry), _geo_pos(invalidation),
            _geo_pos(broker_stop), _geo_pos(target))
        ob_top, ob_bottom = _geo_pos(ob_top), _geo_pos(ob_bottom)
        # Directional geometry: a wrong-side target/invalidation/
        # stop manufactured outcomes (target behind entry booked
        # as a win on the first bar).  Long: stop and invalidation
        # on the loss side, target ahead, OB ordered; short mirror.
        d = int(direction)
        if (float(target) - float(entry)) * d <= 0:
            raise ValueError("setup target is not ahead of entry")
        if (float(entry) - float(invalidation)) * d <= 0:
            raise ValueError(
                "setup invalidation is not on the loss side")
        if (float(entry) - float(broker_stop)) * d <= 0:
            raise ValueError("setup broker stop is not on the "
                             "loss side")
        if float(ob_bottom) >= float(ob_top):
            raise ValueError("setup OB is inverted")
        if (float(invalidation) - float(broker_stop)) * d < 0:
            # Beyond the broker stop the invalidation close can
            # never trigger first — corrupt, not structural
            # (same rule DeskProposal carries, judge5b).
            raise ValueError(
                "setup invalidation is beyond the broker stop")
        _band_lo = min(float(entry), float(invalidation))
        _band_hi = max(float(entry), float(invalidation))
        if float(ob_top) < _band_lo or float(ob_bottom) > _band_hi:
            # An OB disjoint from the entry/invalidation band
            # is not this setup's block (judge5b: OB at 1-2
            # under a 4300 setup still candidated).
            raise ValueError(
                "setup OB does not overlap the entry band")
        _risk = (float(entry) - float(broker_stop)) * d
        if _risk < float(entry) * _STOP_REL_MIN:
            # Sub-tick stop: R divides by this distance, so an
            # epsilon geometry booked a clean 2R target
            # (judge4b) — same floor as DeskProposal.
            raise ValueError("setup stop is sub-tick from entry")
        _payoff = (float(target) - float(entry)) * d / _risk
        if not math.isfinite(_payoff) or _payoff > _R_MAX:
            raise ValueError("setup payoff R is unreadable")
        if _identity(setup_id) is None \
                or _identity(playbook) is None:
            raise ValueError("setup identity is not a bounded name")
        self.setup_id = _label(setup_id)
        self.playbook = _label(playbook)
        self.direction = int(direction)
        self.entry = float(entry)
        self.invalidation = float(invalidation)
        self.broker_stop = float(broker_stop)
        self.target = float(target)
        self.ob_top = float(ob_top)
        self.ob_bottom = float(ob_bottom)
        _atr = _fin(atr)
        # ATR is a move scale relative to price: a stated ATR
        # above a tenth of the entry price (500 at 3900) is
        # corrupt evidence, not a buffer — the reclaim stop
        # sat 150+ points away and still candidated
        # (intel5c).  0/None is unmeasured (the 1.0 fallback);
        # a stated corrupt ATR blocks the reclaim candidate
        # rather than silently falling back.
        self._atr_corrupt = atr is not None and not (
            _atr is not None
            and (_atr == 0 or 0 < _atr <= float(entry) / 10.0))
        self.atr = (_atr if _atr is not None
                    and 0 < _atr <= float(entry) / 10.0 else 0.0)
        self.state = initial_state
        # Deprecated (owner 2026-12-12): age no longer expires a
        # setup.  Kept on the record as the declared horizon
        # evidence; death is conviction collapse via on_bar's
        # validity verdict, or invalidation.
        self.max_age_bars = max_age_bars
        self._age = 0
        self.conviction: float | None = None
        self._sweep_low: float | None = None
        self._sweep_high: float | None = None
        self._booked: dict | None = None
        # Pinned geometry (web6c): mutating the public
        # entry/target after construction manufactured a
        # target outcome on a bar that never reached the
        # real target.  Every judgement reads the pin.
        self._pin = (self.direction, self.entry,
                     self.invalidation, self.broker_stop,
                     self.target, self.atr, self._atr_corrupt,
                     self.setup_id, self.playbook)

    # ---------------------------------------------------------- helpers
    def _through_invalidation(self, price: float) -> bool:
        direction, _e, invalidation = self._pin[:3]
        if direction == 1:
            return price < invalidation
        return price > invalidation

    def _past_invalidation(self, bar: dict) -> bool:
        direction, _e, invalidation = self._pin[:3]
        if direction == 1:
            return float(bar["low"]) < invalidation
        return float(bar["high"]) > invalidation

    def _reclaimed(self, bar: dict) -> bool:
        direction, _e, invalidation = self._pin[:3]
        if direction == 1:
            return float(bar["close"]) >= invalidation
        return float(bar["close"]) <= invalidation

    def _track_sweep(self, bar: dict) -> None:
        """Record the deepest sweep past invalidation (for the
        reclaim candidate's stop).  Runs even after INVALIDATED."""
        if self._pin[0] == 1:
            low = float(bar["low"])
            if low < self._pin[2]:
                self._sweep_low = (low if self._sweep_low is None
                                   else min(self._sweep_low, low))
        else:
            high = float(bar["high"])
            if high > self._pin[2]:
                self._sweep_high = (high if self._sweep_high is None
                                    else max(self._sweep_high, high))

    # ---------------------------------------------------------- driving
    def on_bar(self, bar: dict, *, conviction: float | None = None,
               kill_floor: float = 0.35) -> str:
        """Drive the setup through one H1 bar; return the state.

        An H1 close through the far edge INVALIDATES the setup —
        terminally.  An intraday sweep past invalidation that does
        NOT close through puts the setup in WAIT_FOR_RECLAIM.  A
        reclaim close (back inside) returns it to READY.  The
        setup EXPIRES only when validity conviction (re-judged
        each bar by execution/validity.py, passed in here)
        collapses below the floor — never because bars passed
        (owner 2026-12-12).  Age is counted as evidence only.
        """
        if self.state == "EXPIRED":
            return "EXPIRED"  # terminal, like INVALIDATED
        if self.state not in SETUP_STATES:
            return "EXPIRED"  # mutated state: terminal, no verdict
        bar = _parsed_bar(bar)
        if bar is None:
            return self.state  # corrupt bar is no evidence
        conviction = _fin(conviction)
        if conviction is not None \
                and not 0.0 <= conviction <= 1.0:
            # Conviction is a unit score: 5.0 manufactured
            # permanent health, -5.0 manufactured EXPIRED.
            conviction = None
        _floor = _fin(kill_floor)
        kill_floor = (_floor if _floor is not None
                      and 0.0 <= _floor <= 1.0 else 0.35)
        if self.state == "INVALIDATED":
            # Terminal — never resurrected.  But keep tracking the
            # sweep extreme: the reclaim candidate's stop sits below
            # the deepest sweep, and the sweep keeps running after
            # the invalidation close.
            self._track_sweep(bar)
            return "INVALIDATED"
        self._age += 1
        close = float(bar["close"])
        if self._through_invalidation(close):
            self._track_sweep(bar)
            self.state = "INVALIDATED"
            return self.state
        if self._past_invalidation(bar):
            self._track_sweep(bar)
            # Swept intraday but the close held inside: wait to see
            # whether price reclaims or closes through.
            if self.state in ("READY", "WAIT_FOR_RECLAIM"):
                self.state = "WAIT_FOR_RECLAIM"
            return self.state
        if self.state == "WAIT_FOR_RECLAIM" and self._reclaimed(bar):
            self.state = "READY"
        if conviction is not None:
            self.conviction = float(conviction)
            if float(conviction) < kill_floor:
                self.state = "EXPIRED"
        return self.state

    # ---------------------------------------------------------- reclaim
    def reclaim_candidate(self, bar: dict) -> dict | None:
        """The sweep+reclaim re-entry candidate, if one exists.

        Only after INVALIDATED, when the given bar reclaims (closes
        back inside the invalidation level): the recovery is a
        SEPARATE candidate with its own entry/stop/risk — never the
        original trade coming back to life.  The original setup
        stays INVALIDATED.  Returns None when there is no reclaim.
        """
        if self.state != "INVALIDATED":
            return None
        (direction, _entry0, invalidation, _stop0, target,
         atr, _corrupt, setup_id, playbook) = self._pin
        if self._pin[6]:
            return None
        bar = _parsed_bar(bar)
        if bar is None or not self._reclaimed(bar):
            return None
        if direction == 1:
            entry = float(bar["close"])
            sweep = (self._sweep_low if self._sweep_low is not None
                     else float(bar["low"]))
            if sweep >= invalidation:
                # No bar ever swept past invalidation (e.g.
                # constructed INVALIDATED): there is no
                # sweep+reclaim candidate to manufacture.
                return None
            buffer = 0.30 * atr if atr > 0 else 1.0
            stop = sweep - buffer
        else:
            entry = float(bar["close"])
            sweep = (self._sweep_high if self._sweep_high is not None
                     else float(bar["high"]))
            if sweep <= invalidation:
                return None
            buffer = 0.30 * atr if atr > 0 else 1.0
            stop = sweep + buffer
        if _pos(stop) is None or \
                (entry - stop) * direction <= 0:
            return None
        # The reclaim entry must still have the target AHEAD:
        # a reclaim close at/past the old target manufactured
        # a candidate whose payoff was already behind it.
        risk = (entry - stop) * direction
        if risk < entry * _STOP_REL_MIN:
            return None  # sub-tick reclaim stop: degenerate R
        payoff = (target - entry) * direction / risk
        if payoff <= 0 or not math.isfinite(payoff) \
                or payoff > _R_MAX:
            return None
        return {
            "setup_id": f"{setup_id}-reclaim",
            "kind": "sweep_reclaim",
            "playbook": playbook,
            "direction": direction,
            "entry": entry,
            "stop": stop,
            "invalidation": invalidation,
            "target": target,
            "sweep_extreme": sweep,
        }

    # ---------------------------------------------------------- outcome
    def trade_outcome(self, bars: list[dict]) -> dict:
        """Book the first-touch trade's outcome over ``bars``.

        Live broker semantics: the broker stop fires INTRADAY
        (the low touches it) before the bar closes, so the stop is
        checked first; then a close through invalidation; then the
        target.  The outcome is booked once — a later recovery to
        the old target never rewrites it (ruling (b)/(d)).
        Returns {"reason": "stop"|"invalidation"|"target"|"open",
        "r": float}.
        """
        if isinstance(self._booked, dict) and set(
                dict.keys(self._booked)) == {"reason", "r"} and \
                dict.get(self._booked, "reason") in (
                    "stop", "invalidation", "target") and \
                _fin(dict.get(self._booked, "r")) is not None:
            return {"reason": dict.get(self._booked, "reason"),
                    "r": _fin(dict.get(self._booked, "r"))}
        (direction, entry, invalidation, broker_stop,
         target) = self._pin[:5]
        risk = (entry - broker_stop) * direction
        if not math.isfinite(risk) or risk <= 0:
            return {"reason": "open", "r": 0.0}
        if isinstance(bars, list):
            _rows = [list.__getitem__(bars, i)
                     for i in range(list.__len__(bars))]
        elif isinstance(bars, tuple):
            _rows = [tuple.__getitem__(bars, i)
                     for i in range(tuple.__len__(bars))]
        else:
            _rows = []
        for raw_bar in _rows:
            bar = _parsed_bar(raw_bar)
            if bar is None:
                # A corrupt bar in the sequence may have
                # crossed the stop/invalidation: skipping it
                # and booking a later target manufactures a
                # win (intel6c).  Book nothing.
                return {"reason": "open", "r": 0.0}
            low = float(bar["low"])
            high = float(bar["high"])
            close = float(bar["close"])
            if direction == 1:
                if low <= broker_stop:
                    self._booked = {"reason": "stop", "r": -1.0}
                    return dict(self._booked)
                if close < invalidation:
                    r = (close - entry) / risk
                    if not math.isfinite(r) or abs(r) > _R_MAX:
                        return {"reason": "open", "r": 0.0}
                    self._booked = {"reason": "invalidation", "r": r}
                    return dict(self._booked)
                if high >= target:
                    r = (target - entry) / risk
                    if not math.isfinite(r) or abs(r) > _R_MAX:
                        return {"reason": "open", "r": 0.0}
                    self._booked = {"reason": "target", "r": r}
                    return dict(self._booked)
            else:
                if high >= broker_stop:
                    self._booked = {"reason": "stop", "r": -1.0}
                    return dict(self._booked)
                if close > invalidation:
                    r = (entry - close) / risk
                    if not math.isfinite(r) or abs(r) > _R_MAX:
                        return {"reason": "open", "r": 0.0}
                    self._booked = {"reason": "invalidation", "r": r}
                    return dict(self._booked)
                if low <= target:
                    r = (entry - target) / risk
                    if not math.isfinite(r) or abs(r) > _R_MAX:
                        return {"reason": "open", "r": 0.0}
                    self._booked = {"reason": "target", "r": r}
                    return dict(self._booked)
        return {"reason": "open", "r": 0.0}


# --- Round15 vocab freeze (web15c): a generator piece
# rebinding guard code mid-scan cannot blind itself.
def _make_g15_restore():
    _names = ("_G15_DISSENT", "_G15_COMPACT", "_G15_NATO",
              "_G15_BRAILLE", "_G15_CACHE",
              "_g15_decode_candidates", "_g15_readings",
              "_g15_bad_text", "_g15_items", "_g15_scan",
              "_g15_unwrap", "classify_trade_risk",
              "_redact", "_label")
    _frozen = {name: globals()[name] for name in _names
               if name in globals()}
    _funcs = {
        name: (value, value.__code__, value.__defaults__,
               value.__kwdefaults__)
        for name, value in _frozen.items()
        if callable(value) and hasattr(value, "__code__")}

    def _restore():
        _g = globals()
        _g["_restore_g15"] = _restore
        for name, (func, code, defs, kw) in _funcs.items():
            if _g.get(name) is not func:
                _g[name] = func
            if func.__code__ is not code:
                func.__code__ = code
            if func.__defaults__ != defs:
                func.__defaults__ = defs
            if func.__kwdefaults__ != kw:
                func.__kwdefaults__ = kw
        for name, value in _frozen.items():
            _g[name] = value
        _frozen["_G15_CACHE"].clear()

    return _restore


_restore_g15 = _make_g15_restore()
