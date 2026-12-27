"""Forecast governance (audit P5): predeclared gates, then live.

The gates are written in code BEFORE any evaluation runs, so a
pass is a fact about the forecast and not a fit to the data.
There is no shadow state in this system: a forecast that passes
all four gates is used LIVE on demo by judgment; a forecast that
fails a gate is BLOCKED from live use until it is fixed — it is
never parked in shadow, and the verdict says exactly which gate
failed and why.

Gate set ``p5-gates-v1`` (the thresholds are the audit's own):
- out_of_sample: chronological holdout, horizon 24, AUC >= 0.55
  in BOTH directions (up and down) with n_holdout >= 50. A
  shuffled split is not chronological and fails validation.
- calibration: ECE <= 0.10 with n >= 60 (the same ceiling the
  live book's graduation gate already enforces).
- friction: the live friction limit (spread / stop > 0.10
  refuses the signal) applied to fired signals; the surviving
  set must still hit at a rate > 0.50, with n >= 10.
- stability: 3 chronological holdout chunks, each clearing
  AUC >= 0.55 with n >= 20 — a forecast that only works in one
  window is not stable.

A gate with no measurement is UNMEASURED, and unmeasured is
fail-closed: live use needs all four gates PASS.
"""
from __future__ import annotations

import itertools as _itertools15
import re
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

import numpy as np

from ._guard import count as _count_exact
from ._guard import decoded_forms16 as _decoded16
from ._guard import fin as _fin
from ._guard import fold_text as _fold_text
from ._guard import forged_dissent15 as _forged_dissent16
from ._guard import key_readings16 as _key_readings16
from ._guard import metric_norm as _metric_norm
from ._guard import pos_int as _pos_int
from ._guard import secret_statement16 as _secret16
from ._guard import stored_dict as _stored_dict
from ._guard import stored_int as _stored_int
from ._guard import stored_list as _stored_list
from ._guard import text_variants as _text_variants
from ._guard import tz_ok as _tz_ok
from ._guard import unit as _unit_exact

GATE_SET_VERSION = "p5-gates-v1"


def _huge_exact(raw) -> bool:
    """A Decimal/Fraction whose exact form is an allocation
    (round12): Decimal('1e999999') converted to Fraction
    materialises a million-digit int instead of failing
    closed.  Gate values live in [0, 1] at human precision;
    anything past these bounds is absent, never converted."""
    if type(raw) is Decimal:
        return not raw.is_finite() \
            or abs(raw.adjusted()) > 400 \
            or len(raw.as_tuple().digits) > 400
    if type(raw) is Fraction:
        return raw.numerator.bit_length() > 4096 \
            or raw.denominator.bit_length() > 4096
    return False


@dataclass(frozen=True)
class GateSet:
    """The predeclared contract. Frozen: the thresholds are
    written once and cannot be moved after the fact — a gate
    that moves to fit the data is not a gate."""
    oos_min_auc: float = 0.55
    oos_min_holdout_n: int = 50
    oos_horizon: int = 24
    cal_max_ece: float = 0.10
    cal_min_n: int = 60
    friction_max_ratio: float = 0.10
    friction_min_n: int = 10
    stability_chunks: int = 3
    stability_min_auc: float = 0.55
    stability_min_chunk_n: int = 20

    def __init_subclass__(cls, **kwargs):
        # A subclass overriding __post_init__ skipped every
        # floor and wore the predeclared version over a
        # loosened gate (round7).  The contract is not
        # subclassable; tightening is constructor arguments.
        raise TypeError("GateSet is not subclassable")

    def __post_init__(self):
        # Floors are the predeclared contract: tightening is a
        # stricter gate, loosening below them (or restating the
        # horizon/chunk partition) is a different, undeclared
        # gate set wearing this one's version.  Stored values
        # only — a lying __float__ cannot claim a floor it
        # does not store.
        def _rate(name, floor, ceiling):
            raw = getattr(self, name)
            v = _fin(raw)
            # Exact numerics compare exact (round10): a
            # Decimal a hair under the floor rounded to the
            # floor in float and loosened the contract.
            if type(raw) in (Decimal, Fraction) and (
                    _huge_exact(raw) or not (
                        Fraction(Decimal(str(floor)))
                        <= Fraction(raw)
                        <= Fraction(Decimal(str(ceiling))))):
                v = None
            if v is None or not floor <= v <= ceiling:
                raise ValueError(
                    f"GateSet.{name} loosened outside "
                    f"[{floor}, {ceiling}]")
            object.__setattr__(self, name, v)

        def _count(name, floor):
            v = _pos_int(getattr(self, name))
            if v is None or v < floor:
                raise ValueError(
                    f"GateSet.{name} loosened below {floor}")
            object.__setattr__(self, name, v)

        _rate("oos_min_auc", 0.55, 1.0)
        _rate("cal_max_ece", 0.0, 0.10)
        _rate("friction_max_ratio", 0.0, 0.10)
        _rate("stability_min_auc", 0.55, 1.0)
        _count("oos_min_holdout_n", 50)
        _count("cal_min_n", 60)
        _count("friction_min_n", 10)
        _count("stability_min_chunk_n", 20)
        if _pos_int(self.oos_horizon) != 24 \
                or _pos_int(self.stability_chunks) != 3:
            raise ValueError(
                "GateSet horizon/chunk partition is predeclared "
                "(24 bars, 3 chunks), not a tunable")
        object.__setattr__(self, "oos_horizon", 24)
        object.__setattr__(self, "stability_chunks", 3)


GATES = GateSet()
# Frozen contract identity (round13): a callback rebinding
# __post_init__/defaults/class fields loosened every GateSet
# constructed after it; _gates_intact reads these back.
_GATESET_POST_INIT = GateSet.__post_init__
_GATESET_INIT_DEFAULTS = GateSet.__init__.__defaults__
_GATESET_CLASS_FIELDS = {
    name: GateSet.__dict__[name] for name in (
        "oos_min_auc", "oos_min_holdout_n", "oos_horizon",
        "cal_max_ece", "cal_min_n", "friction_max_ratio",
        "friction_min_n", "stability_chunks",
        "stability_min_auc", "stability_min_chunk_n")}

PASS = "PASS"
FAIL = "FAIL"
UNMEASURED = "UNMEASURED"


# ------------------------------------------------- chronological split

_MAX_SPLIT_ROWS = 10_000_000
_SYSTEM_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


_SECRET_RE = re.compile(
    r"(?i)(?:\b(?:sk|pk|rk)[-_](?:live|test|proj)?[-_]?"
    r"[A-Za-z0-9]{8,}|\bgh[pousr]_[A-Za-z0-9]{8,}"
    r"|\bgithub_pat_[A-Za-z0-9_]{8,}|\bglpat-[A-Za-z0-9_-]{8,}"
    r"|\bxox[baprs]-[A-Za-z0-9-]{8,}|\bAKIA[0-9A-Z]{16}\b"
    r"|\bAIza[0-9A-Za-z_-]{20,}|\bBearer\s+\S+"
    r"|-----BEGIN|\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\."
    r"|\b[\w-]*(?:api[-_]?key|secret|password|passwd|pwd|"
    r"passphrase|private[-_ ]?key|access[-_ ]?key|"
    r"token|credential|session|cookie|auth)[\w-]*\s*[:=]\s*\S+"
    r"|\b(?:password|passwd|pwd|secret|passphrase|"
    r"pass[-_ ]phrase|private[-_ ]?key|access[-_ ]?key|"
    r"api[-_ ]?key)\s+is\s+\S+"
    r"|\b(?:drowssap|esarhpssap|terces|nekot)\s*[:=]\s*\S+"
    r"|\b(?:Basic|Bearer)\s+[A-Za-z0-9+/=_-]{4,}"
    r"|\b[0-9a-fA-F]{48,}\b"
    # Plain-English credential phrases (round12): the noun
    # spelled out is the same statement as api_key=.
    r"|\b(?:recovery|seed|backup)[-_ ]phrase\s*(?:is\b|[:=])\s*\S+"
    r"|\bmnemonic(?:[-_ ]phrase)?\s*(?:is\b|[:=])\s*\S+"
    r"|\bpasscode\s*(?:is\b|[:=])\s*\S+"
    r"|\biban\s*(?:is\b|[:=])\s*[A-Z]{2}[0-9A-Z ]{10,}"
    r"|\b(?:cvv|cvc|otp)\s*(?:is\b|[:=])\s*\S+"
    r"|\bcard[-_ ]number\s*(?:is\b|[:=])\s*[\d -]{12,}"
    r"|\baccount[-_ ]number\s*(?:is\b|[:=])\s*\S+"
    r"|\bsort[-_ ]code\s*(?:is\b|[:=])\s*\S+"
    r"|\bone[-_ ]time[-_ ]code\s*(?:is\b|[:=])\s*\S+"
    r"|\b(?:verification|auth|security)[-_ ]code\s*"
    r"(?:is\b|[:=])\s*\S+"
    r"|\b(?:credential|bearer|jwt|otp|totp|pincode|"
    r"pin[-_ ]code|keypair|passkey)\s*(?:is\b|[:=])\s*\S+"
    r"|(?<![\w-])pin(?![\w-])\s*(?:is\b|[:=])\s*\S+)")


# ------------------------------------------------- round15 dress
# Chunked canonical encodings seamed by . / : ; | _ , NATO
# alfa/whisky and separated braille are the plain statement
# they spell; forged official_/verified_/genuine_/actual_
# authority twins never mint a verdict; bare pass/pwd with
# a tail is a credential while honest pass_rate/pwd_index
# counters are bookkeeping.  Canonical re-encoding judges
# every chunked candidate, so honest prose/identifiers do
# not decode into twins they are not.
_NATO15 = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whisky": "w", "whiskey": "w", "xray": "x",
    "yankee": "y", "zulu": "z", "zero": "0",
    "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8",
    "nine": "9", "underscore": "_", "hyphen": "-",
    "period": ".", "dot": ".", "slash": "/",
    "space": " "}
_BRAILLE15 = {}
for _i15, _c15 in enumerate("abcdefghij"):
    _BRAILLE15[_c15] = chr(0x2800 + [
        1, 3, 9, 25, 17, 11, 27, 19, 10, 26][_i15])
for _i15, _c15 in enumerate("klmnopqrst"):
    _BRAILLE15[_c15] = chr(
        ord(_BRAILLE15[chr(97 + _i15)]) + 4)
for _c15, _v15 in zip("uvwxyz",
                      [0x25, 0x27, 0x3a, 0x2d, 0x3d, 0x35]):
    _BRAILLE15[_c15] = chr(0x2800 + _v15)
_BRAILLE15 = {v: k for k, v in _BRAILLE15.items()}
_NATO_WORDS15 = tuple(sorted(_NATO15, key=len, reverse=True))
_BRAILLE15["⠀"] = " "
_BRAILLE_NUM15 = chr(0x283c)
_AUTH_PRE15 = (
    "official", "verified", "genuine", "actual",
    # Round16 authority synonyms beside a stem state the
    # same forged authority; beside a non-stem
    # (official_volume) they are honest bookkeeping.
    "approved", "validated", "attested", "endorsed",
    "sanctioned", "legitimate", "officially",
    "authorised", "authorized", "guaranteed", "cleared",
    "accredited", "confirmed", "vetted", "assured",
    "permitted", "licensed", "registered", "bonafide",
    "supreme", "absolute", "certified")
_AUTH_SUF15 = (
    "connected", "healthy", "ok", "filled", "confirmed",
    "demo", "live", "liveallowed", "calibrated", "pass",
    "passed", "withinband", "ready", "approved", "valid",
    "win", "winner", "verdict", "demoonly", "healthyok",
    "direction", "side", "bias", "decision", "state",
    "status", "allowed", "online", "enabled", "executed",
    "settled", "real", "production", "mode")
_AUTH_PRE16_FROZEN = _AUTH_PRE15
_AUTH_SUF16_FROZEN = _AUTH_SUF15
_AUTH_PRE_SET16 = frozenset(_AUTH_PRE15)
_AUTH_SUF_SET16 = frozenset(_AUTH_SUF15)
_AUTH_STEM_COMPACTS16 = frozenset(
    {pre + suf for pre in _AUTH_PRE15
     for suf in _AUTH_SUF15}
    | {suf + pre for pre in _AUTH_PRE15
       for suf in _AUTH_SUF15}
    | {pre + suf + tail for pre in _AUTH_PRE15
       for suf in _AUTH_SUF15
       for tail in ("true", "yes", "status", "value")})
_BARE15_RE = re.compile(
    r"(?i)\b(?:pass|pwd)(?![a-z])"
    r"(?:\s*(?:is|:|=)\s*\S+"
    r"|\s+(?=\S*[\d._~+/=-])\S{4,})"
    r"|\b(?:pass|pwd)[-_](?:rate|index)\s*[:=]\s*"
    r"(?!\d+(?:\.\d+)?(?:\s|$))[^ \s,;]{4,}")
_HONEST_COUNTER15 = re.compile(
    r"(?i)(?:pass|pwd)[-_](?:rate|index)"
    r"(?:\s*[:=]\s*-?\d+(?:\.\d+)?)?")


def _compact15(text) -> str:
    if type(text) is not str:
        return ""
    return "".join(
        ch for ch in _fold_text(text).casefold()
        if ch.isalnum())


def _canonical_plains15(body) -> list:
    import base64 as _b64
    out = []
    if type(body) is not str or not 2 <= len(body) <= 4096:
        return out
    raws = []
    if len(body) % 2 == 0 and re.fullmatch(
            r"[0-9a-fA-F]+", body):
        raw = bytes.fromhex(body)
        if raw.hex() == body.lower():
            raws.append(raw)
    stripped = body.rstrip("=")
    if len(stripped) >= 2 and len(stripped) % 4 != 1 \
            and re.fullmatch(r"[A-Za-z0-9+/=_-]+", body):
        try:
            raw = _b64.b64decode(
                stripped.translate(str.maketrans("-_", "+/"))
                + "=" * (-len(stripped) % 4), validate=True)
        except Exception:  # noqa: BLE001 — not encoded
            raw = None
        if raw is not None and body in (
                _b64.b64encode(raw).decode(),
                _b64.b64encode(raw).decode().rstrip("="),
                _b64.urlsafe_b64encode(raw).decode(),
                _b64.urlsafe_b64encode(raw).decode()
                .rstrip("=")):
            raws.append(raw)
    upper = body.upper().rstrip("=")
    if len(upper) >= 2 and len(upper) % 8 in (0, 2, 4, 5, 7):
        padded = upper + "=" * (-len(upper) % 8)
        for decode, encode, alphabet in (
                (_b64.b32decode, _b64.b32encode, r"[A-Z2-7]+"),
                (_b64.b32hexdecode, _b64.b32hexencode,
                 r"[0-9A-V]+")):
            if not re.fullmatch(alphabet, upper):
                continue
            try:
                raw = decode(padded)
            except Exception:  # noqa: BLE001,S112 — not encoded
                continue
            if body.upper() in (
                    encode(raw).decode(),
                    encode(raw).decode().rstrip("=")):
                raws.append(raw)
    for raw in raws:
        try:
            plain = raw.decode("ascii")
        except UnicodeDecodeError:
            continue
        if plain and all(32 <= ord(c) < 127 for c in plain) \
                and plain not in out:
            out.append(plain)
    return out


def _chunked_plains15(text) -> list:
    if type(text) is not str:
        return []
    stripped = text.strip().strip(".,;:()[]{}\"'")
    if not stripped or len(stripped) > 4096:
        return []
    out = list(_canonical_plains15(stripped))
    if re.fullmatch(
            r"[A-Za-z0-9+/=]+(?:[_./:;|][A-Za-z0-9+/=]+)+",
            stripped):
        deseamed = re.sub(r"[_./:;|]", "", stripped)
        for plain in _canonical_plains15(deseamed):
            if plain not in out:
                out.append(plain)
        if not out:
            # Seam character inside the body itself (a
            # base64 "/" or urlsafe "_"): delete only the
            # periodic seam positions, keep body seams.
            for seam in ("/", "_"):
                idx = [i for i, ch in enumerate(stripped)
                       if ch == seam]
                if len(idx) < 2:
                    continue
                for stride in range(3, 13):
                    for offset in range(stride):
                        hits = [i for i in idx
                                if i % stride == offset]
                        if len(hits) < 2 or len(hits) < \
                                len(idx) - 2:
                            continue
                        body = "".join(
                            ch for i, ch in
                            enumerate(stripped)
                            if i not in hits)
                        for plain in _canonical_plains15(body):
                            if plain not in out:
                                out.append(plain)
    return [c for c in out if c and c != stripped]


def _nato_plains15(text) -> list:
    out = []
    tokens = re.findall(r"[a-z]+", _fold_text(text).lower())
    if len(tokens) == 1 and tokens[0] in (
            "zero", "one", "two", "three", "four", "five",
            "six", "seven", "eight", "nine"):
        out.append(_NATO15[tokens[0]])
    # Contiguous NATO runs of >=2 (x ray merged) inside a
    # statement are the word they spell.
    run = []
    runs = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok == "x" and i + 1 < len(tokens) \
                and tokens[i + 1] == "ray":
            run.append("x")
            i += 2
            continue
        if tok in _NATO15:
            run.append(_NATO15[tok])
            i += 1
            continue
        if len(run) >= 2:
            runs.append("".join(run))
        run = []
        i += 1
    if len(run) >= 2:
        runs.append("".join(run))
    for plain in runs:
        if plain.strip() and plain not in out:
            out.append(plain)
    # Glued NATO (deltaoscarwhiskynovember) as a whole
    # identifier: greedy longest-word parse, >=3 letters.
    compact = _compact15(text)
    if len(compact) >= 9 and compact.isalpha():
        words = _NATO_WORDS15
        pos, letters = 0, []
        while pos < len(compact):
            hit = next(
                (w for w in words
                 if compact.startswith(w, pos)), None)
            if hit is None:
                letters = []
                break
            letters.append(_NATO15[hit])
            pos += len(hit)
        if len(letters) >= 3:
            plain = "".join(letters)
            if plain not in out:
                out.append(plain)
    return out


def _braille_plains15(text) -> list:
    out = []
    if not any("\u2800" <= ch <= "\u28ff" for ch in text):
        return out
    # Maximal braille runs, cells seamed by space . | / : ;
    # _ - : single-cell seams join, multi-cell seams are
    # word breaks, a doubled seam is a space.
    for run in re.findall(
            r"[\u2800-\u28ff]+(?:[ .|/:;_-]+"
            r"[\u2800-\u28ff]+)*", text):
        if all(ch in _BRAILLE15 or ch == _BRAILLE_NUM15
               for ch in run):
            plain = ""
            numeric = False
            for ch in run:
                if ch == _BRAILLE_NUM15:
                    numeric = True
                    continue
                letter = _BRAILLE15[ch]
                if numeric and letter in "abcdefghij":
                    plain += str(
                        ("abcdefghij".index(letter) + 1) % 10)
                else:
                    numeric = False
                    plain += letter
            if plain.strip() and plain not in out:
                out.append(plain.strip())
            continue
        for sep in " .|/:;_-":
            if sep not in run or any(
                    ch not in _BRAILLE15
                    and ch != _BRAILLE_NUM15 and ch != sep
                    for ch in run):
                continue
            toks = run.split(sep)
            if len(toks) < 2 or not all(
                    tok == "" or all(
                        (c in _BRAILLE15 and c != "⠀")
                        or c == _BRAILLE_NUM15
                        for c in tok) for tok in toks):
                continue
            if all(len(tok) <= 1 for tok in toks):
                plain = ""
                numeric = False
                for tok in toks:
                    if tok == "":
                        plain += " "
                        numeric = False
                    elif tok == _BRAILLE_NUM15:
                        numeric = True
                    elif numeric and _BRAILLE15[tok] \
                            in "abcdefghij":
                        plain += str((
                            "abcdefghij".index(
                                _BRAILLE15[tok]) + 1) % 10)
                    else:
                        numeric = False
                        plain += _BRAILLE15[tok]
            else:
                plain = " ".join(
                    "".join(_BRAILLE15[c] for c in tok)
                    if tok else "" for tok in toks)
            plain = plain.strip()
            if plain and plain not in out:
                out.append(plain)
            break
    return out


def _variants15_uncached(text) -> set:
    out = set()
    if type(text) is not str or not text or len(text) > 4096:
        return out
    frontier = {text}
    seen = {text}
    for _round16 in range(2):
        nxt = set()
        for item in frontier:
            nxt.update(_chunked_plains15(item))
            nxt.update(_nato_plains15(item))
            nxt.update(_braille_plains15(item))
            if _round16:
                continue
            # Round16 births/double dress in one pass;
            # re-decoding every transform variant in
            # round two is the same readings at 25x.
            nxt.update(_decoded16(item))
            for tok in re.findall(r"\S+", item):
                if tok.isalpha() and tok.islower():
                    continue  # plain word: whole-text dress
                for plain in _decoded16(tok):
                    nxt.add(plain)
                    nxt.add(item.replace(tok, plain))
            # Chunked token inside a plain sentence.
            for tok in re.findall(r"\S+", item):
                for plain in _chunked_plains15(tok):
                    nxt.add(plain)
                    nxt.add(item.replace(tok, plain))
        nxt = {x for x in nxt - seen if x and len(x) <= 4096}
        if not nxt:
            break
        seen |= nxt
        out |= nxt
        frontier = nxt
    return out


from functools import lru_cache as _lru15


@_lru15(maxsize=8192)
def _variants15_cached(text: str):
    return frozenset(_variants15_uncached(text))


def _variants15(text) -> set:
    if type(text) is not str or len(text) > 4096:
        return _variants15_uncached(text)
    return set(_variants15_cached(text))


def _forged15_uncached(text) -> bool:
    """Forged-authority twin: official_/verified_/
    genuine_/actual_ + connected/healthy/ok/filled/
    confirmed/demo (and live/calibrated kin), compact,
    separated, reversed or dressed, never mints
    authority.  Honest neighbours (official_session,
    actual_volume, verified_range) are not claims."""
    if type(text) is not str or not text:
        return False
    if len(text) <= 96:
        for reading in _key_readings16(text):
            if reading in _AUTH_STEM_COMPACTS16:
                return True
    for cand in {text} | _variants15(text):
        compact = _compact15(cand)
        tokens = re.findall(
            r"[a-z]+", _fold_text(cand).lower())
        if compact in _AUTH_STEM_COMPACTS16:
            return True
        if any(a in _AUTH_PRE_SET16 and b in _AUTH_SUF_SET16
               or b in _AUTH_PRE_SET16
               and a in _AUTH_SUF_SET16
               for a, b in _itertools15.pairwise(tokens)):
            return True
    return False


def _bare_secret15_uncached(text) -> bool:
    """Bare pass/pwd with a tail is the credential;
    honest pass_rate/pwd_index counters are not."""
    if type(text) is not str or not text:
        return False
    if _HONEST_COUNTER15.fullmatch(text.strip()):
        return False
    return any(
        _BARE15_RE.search(cand) is not None
        for cand in {text} | _variants15(text))


@_lru15(maxsize=8192)
def _forged15_cached(text: str) -> bool:
    return _forged15_uncached(text)


def _forged15(text) -> bool:
    if type(text) is not str or len(text) > 4096:
        return _forged15_uncached(text)
    return _forged15_cached(text)


@_lru15(maxsize=8192)
def _bare_secret15_cached(text: str) -> bool:
    return _bare_secret15_uncached(text)


def _bare_secret15(text) -> bool:
    if type(text) is not str or len(text) > 4096:
        return _bare_secret15_uncached(text)
    return _bare_secret15_cached(text)


def _map_items15(value, depth=0):
    """All stored (key, value) items of a dict /
    mappingproxy / ChainMap, every ChainMap layer
    included (shadowed dissent is still stated), else
    None.  Exact container types only: a subclass's
    iteration hooks state a different mapping."""
    if depth > 4:
        return None
    if isinstance(value, dict):
        snap = _stored_dict(value)
        return list(snap.items()) if snap is not None \
            else None
    from collections import ChainMap as _ChainMap
    from types import MappingProxyType as _MappingProxy
    if type(value) is _MappingProxy:
        snap = _stored_dict(dict(value))
        return list(snap.items()) if snap is not None \
            else None
    if type(value) is _ChainMap:
        layers = value.maps
        if type(layers) is not list or len(layers) > 16:
            return None
        items = []
        for layer in layers:
            got = _map_items15(layer, depth + 1)
            if got is None:
                return None
            items.extend(got)
        return items
    return None


def _stored_map15(value):
    """Merged stored mapping (first statement wins) or
    None; duplicate-statement dissent is judged from
    _map_items15 by the caller."""
    items = _map_items15(value)
    if items is None:
        return None
    out = {}
    for key, item in items:
        if key not in out:
            out[key] = item
    return out


def _stored_seq15(value):
    """Stored items of a list/tuple/deque/set/frozenset,
    else None.  Exact deque only."""
    snap = _stored_list(value)
    if snap is not None:
        return snap
    from collections import deque as _deque
    if type(value) is _deque:
        return list(value) if len(value) <= 100000 else None
    if isinstance(value, (set, frozenset)):
        try:
            return list(set.__iter__(value)) \
                if isinstance(value, set) else \
                list(frozenset.__iter__(value))
        except Exception:  # noqa: BLE001 — forged
            return None
    return None


def _duplicate_dissent15(items) -> bool:
    """One key stated twice with different values across
    container layers is two truths, never first-wins."""
    seen = {}
    for key, value in items or []:
        try:
            if key in seen:
                prior = seen[key]
                if type(prior) is not type(value) \
                        or prior != value:
                    return True
            else:
                seen[key] = value
        except Exception:  # noqa: BLE001 — forged eq
            return True
    return False


def _dressed_variants14_uncached(value) -> set:
    """Round14 encodings of a statement: Caesar/rot47 shifts,
    base85/ascii85/base32hex tokens, morse/binary/octal/
    decimal codepoints, punycode and one extra encoding
    round (triple base64/url) decode to the same words."""
    import base64

    out = set()
    if type(value) is not str or not value or len(value) > 512:
        return out
    out |= _variants15(value)
    for shift in range(1, 26):
        out.add("".join(
            chr((ord(ch) - 97 + shift) % 26 + 97)
            if "a" <= ch <= "z" else
            chr((ord(ch) - 65 + shift) % 26 + 65)
            if "A" <= ch <= "Z" else ch for ch in value))
    out.add("".join(
        chr(33 + (ord(ch) + 14) % 94)
        if "!" <= ch <= "~" else ch for ch in value))
    morse = {".-": "a", "-...": "b", "-.-.": "c",
             "-..": "d", ".": "e", "..-.": "f", "--.": "g",
             "....": "h", "..": "i", ".---": "j", "-.-": "k",
             ".-..": "l", "--": "m", "-.": "n", "---": "o",
             ".--.": "p", "--.-": "q", ".-.": "r",
             "...": "s", "-": "t", "..-": "u", "...-": "v",
             ".--": "w", "-..-": "x", "-.--": "y",
             "--..": "z"}
    if re.fullmatch(r"[.\-/ ]+", value) and "-" in value:
        out.add(" ".join(
            "".join(morse.get(code, "")
                    for code in word.split())
            for word in value.split("/")))
    codes = value.split()
    if len(codes) >= 3 and all(
            re.fullmatch(r"[01]{8}", c) for c in codes):
        out.add("".join(chr(int(c, 2)) for c in codes))
    if len(codes) >= 3 and all(
            c.isdigit() and 32 <= int(c) <= 126
            for c in codes):
        out.add("".join(chr(int(c)) for c in codes))
    if "\\" in value:
        out.add(re.sub(
            r"\\([0-7]{2,3})",
            lambda m: chr(int(m.group(1), 8)), value))
    for label in re.findall(r"xn--[a-z0-9-]+", value):
        try:
            out.add(label.encode().decode("idna"))
        except (UnicodeError, ValueError):
            pass
    frontier = {value}
    seen = {value}
    for _ in range(3):
        nxt = set()
        for raw in frontier:
            for tok in re.findall(
                    r"[A-Za-z0-9+/=_\-!#$%&()*;<=>?@^_`{|}~\x22\x27\\]+",
                    raw):
                if len(tok) < 8:
                    continue
                padded = tok + "=" * (-len(tok) % 4)
                for decoder in (base64.b64decode,
                                base64.urlsafe_b64decode,
                                base64.b85decode,
                                base64.a85decode):
                    try:
                        plain = decoder(
                            padded if decoder in (
                                base64.b64decode,
                                base64.urlsafe_b64decode)
                            else tok).decode("utf-8")
                    except Exception:  # noqa: BLE001,S112
                        continue
                    if plain.isprintable():
                        nxt.add(plain)
                try:
                    plain = base64.b32hexdecode(
                        tok.upper()
                        + "=" * (-len(tok) % 8)).decode("utf-8")
                    if plain.isprintable():
                        nxt.add(plain)
                except Exception:  # noqa: BLE001,S110
                    pass
            from urllib.parse import unquote
            nxt.add(unquote(raw))
        nxt = {x for x in nxt - seen if x and len(x) <= 512}
        if not nxt:
            break
        seen |= nxt
        out |= nxt
        frontier = nxt
    return out



@_lru15(maxsize=8192)
def _dressed_variants14_cached(text: str) -> frozenset:
    return frozenset(_dressed_variants14_uncached(text))


def _dressed_variants14(value) -> frozenset:
    if type(value) is not str or len(value) > 4096:
        return frozenset(_dressed_variants14_uncached(value))
    return _dressed_variants14_cached(value)

def _secret_shaped_uncached(value) -> bool:
    """A credential-shaped string.  Verdicts and state are
    journaled/rendered; a secret that rode in as a chunk
    note, system name, or detail value must not ride out
    verbatim (round9)."""
    if type(value) is not str:
        return False
    if _bare_secret15(value) or _secret16(value):
        return True
    for _cand in {value} | _variants15(value):
        if re.search(
                r"(?i)\b(?:password|passwd|passphrase|"
                r"passcode|secret|credential|mnemonic|"
                r"api[-_ ]?key|private[-_ ]?key|access[-_ ]?key)"
                r"\s+(?!(?:count|label|bar|index|rate|"
                r"is\b|policy|reset|manager)\b)\S{4,}",
                _cand):
            return True
    if _SECRET_RE.search(value) is not None:
        return True
    # Dressed/encoded credential statements (round13):
    # rot13/atbash/base64/base32/hex/quoted-printable/
    # reversed/spaced/accented/homoglyph dress, and mixed
    # dress where only the noun is encoded, are the same
    # statement the plain phrase makes.
    for variant in _text_variants(value) | \
            _dressed_variants14(value):
        if _SECRET_RE.search(variant) is not None:
            return True
        compact = re.sub(r"[\s\-_]+", "", variant.lower())
        if re.search(
                r"(?:password|passphrase|privatekey|"
                r"accesskey|apikey|clientsecret|recoveryphrase|"
                r"seedphrase|passcode|mnemonic|cardnumber|"
                r"accountnumber|onetimecode)"
                r"(?:is|:|=)\S+", compact):
            return True
    # Dressed credential nouns (round11): percent/HTML
    # encoding, zero-width format chars inside the noun,
    # leet substitutions, and separator dress
    # (``pass-word:``, ``private key is``) are the same
    # credential statement in a second spelling.
    import html as _html
    import unicodedata as _ud
    from urllib.parse import unquote as _unquote

    variants = {value}
    frontier = {value}
    for _ in range(2):
        decoded = set()
        for text in frontier:
            decoded.add(_unquote(text))
            decoded.add(_html.unescape(text))
            decoded.add("".join(
                ch for ch in text
                if _ud.category(ch) != "Cf"))
        frontier = decoded - variants
        variants |= decoded
        if not frontier:
            break
    leet = str.maketrans({
        "0": "o", "1": "i", "3": "e", "4": "a", "5": "s",
        "7": "t", "@": "a", "$": "s"})
    for text in list(variants):
        variants.add(text.translate(leet))
    for text in variants:
        if _SECRET_RE.search(text) is not None:
            return True
        compact = re.sub(r"[\s\-_]+", "", text.lower())
        if re.search(
                r"(?:password|passphrase|privatekey|"
                r"accesskey|apikey|clientsecret|recoveryphrase|"
                r"seedphrase|passcode|mnemonic|cardnumber|"
                r"accountnumber|onetimecode)"
                r"(?:is|:|=)\S+", compact):
            return True
    # Encoded dress (round10): a base64/hex token that
    # decodes to a credential statement is that statement.
    # Spaced chunks of one encoding are one token (round11).
    import base64

    tokens = re.findall(r"[A-Za-z0-9+/=_-]{12,}", value)
    compact_value = re.sub(r"\s+", "", value)
    if len(compact_value) >= 12 and re.fullmatch(
            r"[A-Za-z0-9+/=_-]+", compact_value):
        tokens.append(compact_value)
    for token in tokens:
        candidates = []
        try:
            candidates.append(base64.b64decode(
                token + "=" * (-len(token) % 4),
                altchars=b"-_", validate=False))
        except Exception:  # noqa: BLE001,S110 — not encoded
            pass
        if len(token) % 2 == 0 and re.fullmatch(
                r"[0-9a-fA-F]+", token):
            try:
                candidates.append(bytes.fromhex(token))
            except Exception:  # noqa: BLE001,S110 — not encoded
                pass
        for raw in candidates:
            try:
                plain = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112 — not text
                continue
            if plain.isprintable() and _SECRET_RE.search(plain):
                return True
    return False



@_lru15(maxsize=8192)
def _secret_shaped_cached(text: str) -> bool:
    return _secret_shaped_uncached(text)


def _secret_shaped(value) -> bool:
    if type(value) is not str or len(value) > 4096:
        return _secret_shaped_uncached(value)
    return _secret_shaped_cached(value)

def _fmt(value: float) -> str:
    """Gate detail at honest precision (round10): a metric
    a hair under the gate printed ``0.550`` beside the word
    below — boundary dressing.  Three decimals when exact
    there, more when the value needs them."""
    # 12dp (round11): 6dp rounded a 7dp hair-under metric
    # (0.5499999) up to the gate it failed, in print.
    text = f"{value:.12f}".rstrip("0")
    whole, _, frac = text.partition(".")
    return f"{whole}.{frac.ljust(3, '0')}"


def _system_ok(system) -> bool:
    """A named system: a short printable identifier.  A
    zero-width/control/surrogate/oversized name is not a
    name — it journaled as a live verdict for nobody.  A
    credential-shaped name is not a name either."""
    return type(system) is str \
        and _SYSTEM_RE.fullmatch(system) is not None \
        and not _secret_shaped(system) \
        and not _forged15(system)


def _shown(value) -> str:
    """Bounded display of an untrusted value: a huge int's
    repr raises past Python's digit limit, so formatting it
    into a gate detail crashed the verdict instead of
    blocking it.  Never repr the untrusted object itself
    (round8): a lying/raising __repr__ and a huge Fraction
    crashed the same way."""
    if isinstance(value, bool) or value is None:
        return repr(value)
    v = _stored_int(value)
    if v is not None:
        return str(v) if abs(v) <= 10 ** 12 else "<huge int>"
    if isinstance(value, float):
        return repr(_fin(value))
    if type(value) is str:
        if _secret_shaped(value):
            return "'<redacted>'"
        return repr(value) if len(value) <= 48 \
            else repr(value[:45] + "...")
    return f"<{type(value).__name__[:32]}>"


def _key_shown(key) -> str:
    """Bounded display of an untrusted dict key (see _shown)."""
    if type(key) is str and len(key) <= 48:
        return "'<redacted>'" if _secret_shaped(key) else repr(key)
    return f"<{type(key).__name__[:32]} key>"


def _split_n(n) -> int:
    n = _stored_int(n)
    if n is None or n <= 0:
        raise ValueError("cannot split: no rows")
    if n > _MAX_SPLIT_ROWS:
        # arange over a forged row count is an allocation
        # attack, not a split; real frames are thousands.
        raise ValueError(
            "cannot split: row count is not a frame")
    return n


def chronological_split(n: int, holdout_frac: float = 0.20,
                        horizon: int = 24
                        ) -> tuple[np.ndarray, np.ndarray]:
    """Time-ordered train/holdout split with a horizon purge.

    The holdout is the LAST ``holdout_frac`` of rows. Train rows
    whose label window (``horizon`` bars forward) reaches into
    the holdout are dropped — a label that overlaps the holdout
    is a leak, not training data. Returns (train_idx,
    holdout_idx) as sorted int arrays.
    """
    h = _pos_int(horizon)
    frac = _fin(holdout_frac)
    n = _split_n(n)
    if h is None:
        raise ValueError(
            f"cannot split: horizon {_shown(horizon)} is not a "
            "positive bar count (a negative horizon inverts "
            "the purge into a leak)")
    horizon = h
    if frac is None or not 0.0 < frac < 1.0:
        raise ValueError(
            f"cannot split: holdout_frac {_shown(holdout_frac)} is "
            "not inside (0, 1)")
    cut = int(n * (1.0 - frac))
    if cut >= n:
        # A denormal/epsilon frac rounded the cut to n and
        # returned an EMPTY holdout as a chronological split
        # (round7).
        raise ValueError(
            f"cannot split {n} rows: holdout_frac {frac!r} "
            "leaves no holdout rows")
    if cut <= horizon:
        raise ValueError(
            f"cannot split {n} rows: too few for a "
            f"chronological holdout with horizon {horizon}")
    train = np.arange(0, cut - horizon, dtype=int)
    holdout = np.arange(cut, n, dtype=int)
    return train, holdout


def anchored_split(n: int, holdout_start: int, horizon: int = 24
                   ) -> tuple[np.ndarray, np.ndarray]:
    """Time-ordered train/holdout split with a FIXED holdout window.

    The holdout starts at row ``holdout_start`` — a fixed position,
    not a fraction of the row count. When earlier data is prepended
    to train (the forecast bottoming-data lane: Dec 2025 – Mar 2026
    M1 added ahead of the Apr–Oct 2026 frame), the holdout rows do
    not move: the same rows, the same decision instant, the same
    test. The 80/20 procedure detail changes only in this one way
    — the holdout is a fixed window rather than 20% of a larger
    set — because the holdout is the test, and moving the test to
    make it pass is not an option. Train rows whose label window
    (``horizon`` bars forward) reaches into the holdout are purged,
    exactly as in ``chronological_split``. Returns (train_idx,
    holdout_idx) as sorted int arrays.

    On the base frame (2316 rows, holdout starting at 1852) this
    returns exactly what ``chronological_split(2316, 0.20, 24)``
    returns — the anchored split reproduces the fractional split
    where the frame has not grown; it only stops the holdout from
    drifting once it has.
    """
    h = _pos_int(horizon)
    n = _split_n(n)
    if h is None:
        raise ValueError(
            f"cannot split: horizon {_shown(horizon)} is not a "
            "positive bar count")
    horizon = h
    start = _stored_int(holdout_start)
    if start is None or not 0 < start < n:
        raise ValueError(
            f"cannot split {n} rows: holdout start "
            f"{_shown(holdout_start)} is not inside the frame")
    holdout_start = start
    if holdout_start <= horizon:
        raise ValueError(
            f"cannot split {n} rows: holdout start {holdout_start} "
            f"leaves no purged train with horizon {horizon}")
    train = np.arange(0, holdout_start - horizon, dtype=int)
    holdout = np.arange(holdout_start, n, dtype=int)
    return train, holdout


def validate_split(train_idx, holdout_idx, horizon: int = 24
                   ) -> None:
    """Raise ValueError unless the split is chronological and
    horizon-purged. A shuffled split fails here — it is not a
    chronological holdout, however good its score looks."""
    horizon = _pos_int(horizon)
    if horizon is None:
        raise ValueError(
            "split horizon is not a positive bar "
            "count — a negative horizon inverts the purge")
    def _exact_idx(values, name):
        # Bool/str/float indices coerced under dtype=float
        # ([False, True] and ["0", "1"] validated as a split).
        # Stored items only: a list hook or lying __int__
        # claimed distinct indices over stored duplicates.
        snap = _stored_list(values)
        if snap is not None:
            raw = snap
        elif isinstance(values, np.ma.MaskedArray):
            # Masked indices are absent, not the hidden
            # stored positions under the mask (round7).
            raise ValueError(
                f"split {name} indices must be "
                "non-negative ints")
        elif isinstance(values, np.ndarray):
            if values.ndim != 1:
                raise ValueError(
                    f"split {name} indices must be "
                    "non-negative ints")
            raw = list(np.asarray(values, dtype=object))
        else:
            raise ValueError(
                f"split {name} indices must be non-negative ints")
        out = []
        for v in raw:
            # Exact ints only: an integral float index is
            # still a coerced measurement of position.
            c = _count_exact(v) if _stored_int(v) is not None \
                else None
            if c is None:
                raise ValueError(
                    f"split {name} indices must be "
                    "non-negative ints")
            out.append(c)
        return np.asarray(out, dtype=float)

    train = _exact_idx(train_idx, "train")
    hold = _exact_idx(holdout_idx, "holdout")
    if len(train) == 0 or len(hold) == 0:
        raise ValueError("split is empty: no train or no holdout rows")
    if len(np.intersect1d(train, hold)):
        raise ValueError("split overlaps: a row is in both halves")
    if not (np.diff(train) > 0).all() or not (np.diff(hold) > 0).all():
        raise ValueError(
            "split is not chronological: indices are not in time order")
    # Each side is one contiguous block: a sparse side is a
    # cherry-picked subset (losing holdout rows skipped, hard
    # train rows dropped) wearing a chronological split's
    # provenance (back9c).  The purge gap lives BETWEEN the
    # blocks, never inside one.
    if (len(train) > 1 and not (np.diff(train) == 1).all()) \
            or (len(hold) > 1 and not (np.diff(hold) == 1).all()):
        raise ValueError(
            "split is not contiguous: a sparse train/holdout "
            "side is a cherry-picked subset, not a split")
    if train.max() >= hold.min():
        raise ValueError(
            "split is not chronological: train rows run past the "
            "holdout start")
    if not (train + horizon < hold.min()).all():
        raise ValueError(
            f"split is not horizon-purged: a train row's {horizon}-bar "
            "label window reaches the holdout")


# ------------------------------------------------------------ gate logic

def _unit_val(value) -> float | None:
    """A measured rate/AUC/ECE as a PLAIN float in [0, 1],
    else None.  NaN comparisons are all False, so an
    unguarded gate PASSes on NaN; a float subclass with
    lying comparisons PASSed on 0.10 the same way — every
    gate comparison and measured value uses this plain
    normalization, never the caller's object."""
    # Exact-side float (round13): a Decimal/Fraction hair
    # under the floor must not round up to it here either.
    return _unit_exact(value)


def _unit(value) -> bool:
    return _unit_val(value) is not None


def _exact_below(raw, value, threshold) -> bool:
    """value < threshold, exact for Decimal/Fraction
    (round10): float conversion rounded a hair-under AUC
    up to the floor and minted live."""
    if value is None or _huge_exact(raw):
        return True
    if type(raw) in (Decimal, Fraction):
        return Fraction(raw) < Fraction(
            Decimal(str(threshold)))
    return value < threshold


def _exact_above(raw, value, threshold) -> bool:
    if value is None or _huge_exact(raw):
        return True
    if type(raw) in (Decimal, Fraction):
        return Fraction(raw) > Fraction(
            Decimal(str(threshold)))
    return value > threshold


def _exact_count(value) -> int | None:
    # Exact int counts only: 50.5 rows is not a measurement,
    # and neither is 50.0 — a count that arrived as a float
    # was not counted, it was typed.  Stored value only.
    v = _stored_int(value)
    if v is None:
        return None
    return v if 0 <= v <= 10 ** 9 else None


# Homoglyphs NFKC does not fold (round9): Cyrillic/Greek
# lookalikes of the Latin letters metric names are spelled
# with.  A failing ``аuc_dn`` (Cyrillic а) sat beside a
# passing ``auc_dn`` and was never read.
_HOMOGLYPH = str.maketrans({
    "а": "a", "е": "e", "ё": "e", "о": "o", "і": "i",
    "р": "p", "с": "c", "х": "x", "у": "y", "ј": "j",
    "ѕ": "s", "һ": "h", "ԁ": "d", "А": "A", "В": "B",
    "Е": "E", "К": "K", "М": "M", "Н": "H", "О": "O",
    "Р": "P", "С": "C", "Т": "T", "Х": "X", "І": "I",
    "α": "a", "ε": "e", "η": "n", "ι": "i", "κ": "k",
    "ν": "v", "ο": "o", "ρ": "p", "σ": "s", "ς": "s",
    "τ": "t", "υ": "u", "χ": "x", "ı": "i", "ℓ": "l",
    "ſ": "s", "ɑ": "a", "օ": "o", "ո": "n",
    # Small caps (round10): NFKC does not fold these.
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e",
    "ꜰ": "f", "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j",
    "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n", "ᴏ": "o",
    "ᴘ": "p", "ꞯ": "q", "ʀ": "r", "ꜱ": "s", "ᴛ": "t",
    "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z",
})
# Leet digit/symbol substitutions for metric letters.
_LEET = {"0": "o", "1": "il", "2": "z", "3": "e", "4": "a",
         "5": "s", "6": "g", "7": "t", "8": "b", "9": "g",
         "@": "a", "$": "s"}


def _key_candidates(key: str):
    return _key_candidates_cached(key)


from functools import lru_cache as _lru_cache


@_lru_cache(maxsize=8192)
def _key_candidates_cached(key: str):
    """Every plain-text reading of a key: itself plus its
    percent/HTML-entity/unicode-escape/base64/hex/rot13
    decodings, homoglyph-folded and metric-normalized.  An
    encoded ``auc_dn`` is the same second statement as a
    respelled one (round9)."""
    import base64
    import codecs
    import html as _html
    from urllib.parse import unquote

    texts = {key} | _variants15(key) | set(_decoded16(key))
    frontier = {key}
    for _ in range(2):
        decoded = set()
        for text in frontier:
            if len(text) > 256:
                continue
            decoded.add(unquote(text))
            decoded.add(_html.unescape(text))
            decoded.add(re.sub(
                r"\\u([0-9a-fA-F]{4})",
                lambda m: chr(int(m.group(1), 16)), text))
            decoded.add(re.sub(
                r"\\x([0-9a-fA-F]{2})",
                lambda m: chr(int(m.group(1), 16)), text))
            decoded.add(codecs.decode(text, "rot_13"))
            # Atbash / quoted-printable / confusable dress
            # (round13): zfx_wm, =61=75..., áuc_dn are the
            # auc_dn statement in a second alphabet.
            decoded.add(text.translate(str.maketrans(
                "abcdefghijklmnopqrstuvwxyz"
                "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                "zyxwvutsrqponmlkjihgfedcba"
                "ZYXWVUTSRQPONMLKJIHGFEDCBA")))
            decoded.add(re.sub(
                r"=([0-9A-Fa-f]{2})",
                lambda m: chr(int(m.group(1), 16)), text))
            decoded.add(_fold_text(text))
            if re.fullmatch(r"[A-Z2-7=]{8,}", text):
                try:
                    plain = base64.b32decode(
                        text + "=" * (-len(text) % 8)
                    ).decode("ascii")
                    if plain.isprintable():
                        decoded.add(plain)
                except Exception:  # noqa: BLE001,S110
                    pass
            if re.fullmatch(r"[A-Za-z0-9+/=_-]{4,}", text):
                try:
                    raw = base64.b64decode(
                        text + "=" * (-len(text) % 4),
                        altchars=b"-_", validate=False)
                    plain = raw.decode("ascii")
                    if plain.isprintable():
                        decoded.add(plain)
                except Exception:  # noqa: BLE001,S110 — not encoded
                    pass
            if len(text) >= 6 and len(text) % 2 == 0 \
                    and re.fullmatch(r"[0-9a-fA-F]+", text):
                try:
                    plain = bytes.fromhex(text).decode("ascii")
                    if plain.isprintable():
                        decoded.add(plain)
                except Exception:  # noqa: BLE001,S110 — not encoded
                    pass
        frontier = decoded - texts
        texts |= decoded
        if not frontier:
            break
    out = set()
    for text in texts:
        folded = text.translate(_HOMOGLYPH) \
            .replace("@", "a").replace("$", "s")
        norm = _metric_norm(folded)
        if norm:
            out.add(norm)
    return frozenset(out)


_TOKEN_SYNONYM = {
    "down": "dn", "downward": "dn", "downwards": "dn",
    "upward": "up", "upwards": "up", "long": "up",
    "short": "dn", "refusal": "refused", "return": "ret",
    "timestamp": "time", "voided": "void", "sample": "n",
    # Direction dress (round11): bullish/bearish and kin
    # state the same direction as up/dn.
    "bullish": "up", "bull": "up", "upside": "up",
    "buy": "up", "positive": "up",
    "bearish": "dn", "bear": "dn", "downside": "dn",
    "sell": "dn", "negative": "dn",
    "ensemble": "ens", "auroc": "auc",
    "win": "hit", "success": "hit", "strike": "hit",
    "rejection": "refused",
    # Plain-English rate dress (round12).
    "percent": "rate", "percentage": "rate",
    "share": "ratio", "proportion": "ratio",
    "fraction": "ratio",
}
_TOKEN_FILLER = {
    "value", "rank", "score", "metric", "measured",
    "measurement", "total", "overall", "gate", "stability",
    "calibration", "friction", "label", "outcome",
    "probability", "prob", "the", "of", "for", "in",
    "per", "a", "an",
}
_PHRASE_SYNONYM = {
    "expectedcalibrationerror": "ece",
    "calibrationerror": "ece",
}
# Whole-phrase metric synonyms (round11): a second name for
# a measured quantity is a second statement of it, however
# the producer spelled the first.  Values are sets: a count
# phrase states whichever count the gate beside it states.
_PHRASE_EXPANSIONS = {
    "areaundercurve": {"auc"},
    "cstatistic": {"auc"},
    "concordance": {"auc"},
    "calibrationgap": {"ece"},
    "meancalibrationerror": {"ece"},
    "reliabilityerror": {"ece"},
    "calerror": {"ece"},
    "accuracy": {"hitrate"},
    "hitratio": {"hitrate"},
    "refusalrate": {"refusedratio"},
    "rejectionratio": {"refusedratio"},
    "rejectionrate": {"refusedratio"},
    "refusedrate": {"refusedratio"},
    "chunkauc": {"pooledauc", "auc"},
    "combinedauc": {"pooledauc"},
    "aggregateauc": {"pooledauc"},
    "meanauc": {"pooledauc"},
    "averageauc": {"pooledauc"},
    "medianauc": {"pooledauc"},
    "worstauc": {"pooledauc"},
    "minauc": {"pooledauc"},
    "maxauc": {"pooledauc"},
    "holdoutsize": {"nholdout", "n"},
    "holdoutcount": {"nholdout", "n"},
    "holdoutrows": {"nholdout", "n"},
    "samplesize": {"nholdout", "n", "nsignals"},
    "nobservations": {"nholdout", "n", "nsignals"},
    "observationcount": {"nholdout", "n", "nsignals"},
    "rowcount": {"nholdout", "n", "nsignals"},
    "areaunderthecurve": {"auc"},
    "receiveroperatingcharacteristic": {"auc"},
    "refusedshare": {"refusedratio"},
    "hitpercentage": {"hitrate"},
    "winpercentage": {"hitrate"},
}
_COUNT_NORMS = {
    "count", "observations", "observation", "rows", "size",
}
_COUNT_KNOWN = {
    "n", "nholdout", "nsignals", "nrefused", "nfired",
    "nhits", "nsurviving", "nup", "ndn",
}

# Frozen copies (round12): a callback clearing/rebinding a
# module vocabulary mid-evaluation weakens every respelling
# check after it.  The gate reads its vocabularies against
# these; a cleared vocabulary is a forged gate set.
_FROZEN_VOCAB = {
    "_TOKEN_SYNONYM": dict(_TOKEN_SYNONYM),
    "_TOKEN_FILLER": set(_TOKEN_FILLER),
    "_PHRASE_SYNONYM": dict(_PHRASE_SYNONYM),
    "_PHRASE_EXPANSIONS": {
        k: set(v) for k, v in _PHRASE_EXPANSIONS.items()},
    "_COUNT_NORMS": set(_COUNT_NORMS),
    "_COUNT_KNOWN": set(_COUNT_KNOWN),
    "_LEET": dict(_LEET),
    "_HOMOGLYPH": dict(_HOMOGLYPH),
}


def _vocab_intact() -> bool:
    return all(globals().get(name) == frozen
               for name, frozen in _FROZEN_VOCAB.items()) \
        and getattr(globals().get("_SECRET_RE"), "pattern", None) \
        == _SECRET_RE.pattern \
        and getattr(globals().get("_DISSENT_RE"), "pattern", None) \
        == globals().get("_DISSENT_PATTERN") \
        and globals().get("_VERDICT_KEYS") \
        == globals().get("_VERDICT_KEYS_FROZEN") \
        and globals().get("_HONEST_KEYS") \
        == globals().get("_HONEST_KEYS_FROZEN")


# Honest names that must survive beside exact facts
# (round12, battery76/77 lesson): a session label, a pin
# bar, a token COUNT, a fencing token, a sweep index and
# planned targets are market/bookkeeping facts, not
# credentials or verdict claims.
_HONEST_KEYS = {
    "pin_bar", "token_count", "fencing_token", "sweep_index",
    "planned_targets", "pass_rate", "pwd_index",
    "official_session", "actual_volume", "verified_range",
    "genuine_range",
}


def _honest_key(key) -> bool:
    if type(key) is not str:
        return False
    if key in _HONEST_KEYS:
        return True
    # session_* bookkeeping survives; a session cookie /
    # token / secret is a credential wearing the prefix.
    return key.startswith("session_") and not any(
        word in key for word in (
            "cookie", "token", "secret", "password",
            "credential", "auth", "key"))


_DISSENT_RE = re.compile(
    r"(?i)\b(?:fail(?:ed|ure|s)?|blocked|not[- ]live|"
    r"do not trade|uncalibrated|outside[- ]band|"
    r"gate[- ]failed|verdict[- ]fail|shadow[- ]only|"
    # Round14 synonym twins: permission/halt/observe-only
    # statements beside exact PASS facts.
    r"not[- ]allowed|do not execute|stand[- ]down|"
    r"(?:observe|paper|demo|monitor|advisory)[- ]only|"
    r"trading[- ]halted|halt[- ]trading|no[- ]trading|"
    r"never[- ]trade|cannot[- ]trade|must not trade|"
    r"orders[- ]forbidden|placement[- ]prohibited|"
    r"not[- ]permitted|not[- ]authorized|kill[- ]switch|"
    r"allowed|permitted|authorized|authorised|eligible|"
    r"qualified|greenlit|executable|deployable|halted|"
    r"disabled|denied|forbidden|prohibited|disallowed|"
    r"banned|suspended|paused|barred|offline|dormant|"
    r"withheld|suppressed|stopped|activated)\b")


def _dissent_phrase_shaped_uncached(value) -> bool:
    """Dissent phrase in any dress (round13): encoded,
    spaced, homoglyph or invisible-tag FAIL beside exact
    PASS facts is the FAIL statement."""
    if type(value) is not str:
        return False
    if _forged15(value):
        return True
    variants = _text_variants(value) | _dressed_variants14(value)
    if any(_compact15(v) in (
            "down", "dn", "future", "label", "target",
            "outcome", "bias") for v in variants | {value}):
        return True
    return any(
        _DISSENT_RE.search(variant) is not None
        for variant in variants)



@_lru15(maxsize=8192)
def _dissent_phrase_shaped_cached(text: str) -> bool:
    return _dissent_phrase_shaped_uncached(text)


def _dissent_phrase_shaped(value) -> bool:
    if type(value) is not str or len(value) > 4096:
        return _dissent_phrase_shaped_uncached(value)
    return _dissent_phrase_shaped_cached(value)

def _dissent_shaped_uncached(value) -> bool:
    """A plain-English dissent statement (round12): FAIL /
    blocked / not live spelled out beside exact PASS facts
    is the same second statement as a respelled metric."""
    return type(value) is str and (
        _dissent_phrase_shaped(value)
        or _secret_shaped(value))



@_lru15(maxsize=8192)
def _dissent_shaped_cached(text: str) -> bool:
    return _dissent_shaped_uncached(text)


def _dissent_shaped(value) -> bool:
    if type(value) is not str or len(value) > 4096:
        return _dissent_shaped_uncached(value)
    return _dissent_shaped_cached(value)

def _credential_key_uncached(key) -> bool:
    """A credential-shaped field name (round13): api_key /
    session_cookie / token beside exact facts is a credential
    statement, however plain its value reads.  Honest
    bookkeeping (token_count, fencing_token, session_label,
    pin_bar) is exempt by name."""
    if type(key) is not str or _honest_key(key):
        return False
    if _compact15(key) in ("pass", "pwd"):
        return True
    for _variant in _variants15(key):
        if _compact15(_variant) in (
                "pass", "pwd", "password", "passwd",
                "passphrase", "apikey", "secret",
                "credential", "privatekey", "accesskey",
                "sessioncookie", "sessiontoken",
                "seedwords", "seedphrase", "authcode",
                "mnemonic", "recoveryphrase"):
            return True
    folded = _fold_text(key).lower()
    tokens = [t for t in re.split(r"[^a-z0-9]+", folded) if t]
    norm = _metric_norm(key) or ""
    if any(word in norm for word in (
            "apikey", "password", "passwd", "passphrase",
            "privatekey", "accesskey", "clientsecret",
            "credential", "cookie", "bearer", "authorization",
            "sessiontoken", "sessioncookie", "secret",
            "pincode", "keypair", "passkey", "sshkey",
            "keystore", "jwt")):
        return True
    return bool(
        {"token", "auth", "pwd", "cookie", "secret",
         "otp", "totp", "jwt"}
        & set(tokens)) or (
            "private" in tokens and "key" in tokens)



@_lru15(maxsize=8192)
def _credential_key_cached(text: str) -> bool:
    return _credential_key_uncached(text)


def _credential_key(value) -> bool:
    if type(value) is not str or len(value) > 4096:
        return _credential_key_uncached(value)
    return _credential_key_cached(value)

_VERDICT_KEYS = {
    "liveallowed", "status", "verdict", "blockers",
    "gatesetversion", "state", "pass", "fail", "live",
    "approved", "withinband",
    # Round14 synonym twins.
    "allowed", "tradeallowed", "permitted", "authorized",
    "authorised", "eligible", "qualified", "greenlit",
    "greenlight", "allclear", "goahead", "deployable",
    "activated", "cantrade", "maytrade", "executable",
    "halted", "stopped", "disabled", "suspended", "paused",
    "barred", "forbidden", "prohibited", "disallowed",
    "denied", "banned", "killswitch", "standdown",
    "withheld", "suppressed", "offline", "dormant",
    "paperonly", "demoonly", "dryrun", "observeonly",
    "monitoronly", "advisoryonly", "realmoney",
}
_SYNONYM_ROOTS14 = (
    "allowed", "permitted", "authorized", "authorised",
    "eligible", "qualified", "greenlit", "greenlight",
    "allclear", "goahead", "deployable", "activated",
    "cantrade", "maytrade", "executable", "halted",
    "stopped", "disabled", "suspended", "paused", "barred",
    "forbidden", "prohibited", "disallowed", "denied",
    "banned", "killswitch", "standdown", "withheld",
    "suppressed", "offline", "dormant", "paperonly",
    "demoonly", "dryrun", "observeonly", "monitoronly",
    "advisoryonly", "realmoney")
_DISSENT_PATTERN = _DISSENT_RE.pattern
_VERDICT_KEYS_FROZEN = frozenset(_VERDICT_KEYS)
_HONEST_KEYS_FROZEN = frozenset(_HONEST_KEYS)


def _nested_dissent(value, known_norm, depth=0,
                    _phrase_only=False) -> bool:
    """Dissent hidden in a wrapper (round12/13):
    ``meta={"auc_dn": 0.1}`` / ``detail=[{"note": "FAIL"}]``
    beside passing exact fields — and the same statement in
    a set/frozenset/generator/bytes/custom-object container
    the dict/list walk dropped.  Honest nested bookkeeping
    (session labels, sweep indices, planned targets) states
    no metric and no verdict, and survives.  A container or
    object shape the journal cannot state is dissent-shaped:
    fail closed, never dropped."""
    if depth > 4:
        return True
    scalar = (_dissent_phrase_shaped if _phrase_only
              else _dissent_shaped)
    map_items = _map_items15(value)
    if map_items is not None:
        if _duplicate_dissent15(map_items):
            return True
        for key, item in map_items:
            if type(key) is str and (
                    _credential_key(key) or _forged15(key)
                    or _forged_dissent16(key, item)):
                return True
            if _honest_key(key) and _map_items15(item) is None \
                    and _stored_seq15(item) is None:
                if scalar(item):
                    return True
                continue
            if type(key) is str and (
                    _metric_norm(key) in _VERDICT_KEYS
                    or _key_matches(key, known_norm)):
                return True
            if _nested_dissent(item, known_norm, depth + 1,
                               _phrase_only):
                return True
        return False
    if isinstance(value, dict):
        return True
    seq_items = _stored_seq15(value)
    if seq_items is not None:
        items = seq_items
        if len(items) > 256:
            return True
        for item in items:
            # A metric/verdict name stated as a list element
            # (the set-of-pairs shape) is that statement.
            if type(item) is str and (
                    _metric_norm(item) in _VERDICT_KEYS
                    or _forged15(item)
                    or _key_matches(item, known_norm)):
                return True
            if _nested_dissent(item, known_norm, depth + 1,
                               _phrase_only):
                return True
        return False
    if type(value) is str:
        return scalar(value)
    import datetime as _dt
    # Bytes, generators, ranges, descriptor/custom objects:
    # a statement in a shape no journal field states.
    return not (value is None or isinstance(
        value, (bool, int, float, Decimal, Fraction,
                np.integer, np.floating, np.bool_)) or (
        type(value) in (_dt.date, _dt.datetime)
        and _tz_ok(getattr(value, "tzinfo", None))))


def _singular(token: str) -> str:
    if len(token) > 3 and token.endswith("s") \
            and not token.endswith(("ss", "us")):
        return token[:-1]
    return token


def _key_tokens(key: str) -> list:
    return list(_key_tokens_cached(key))


@_lru_cache(maxsize=8192)
def _key_tokens_cached(key: str) -> tuple:
    """A key's vocabulary tokens (round10): camel/separator
    split, homoglyph/small-caps folded, synonym-mapped,
    singularized, filler dropped — ``auc_down``,
    ``down_auc``, ``aucs_dn`` and ``auc_dn_value`` are one
    statement of ``auc_dn``."""
    folded = _fold_text(key).translate(_HOMOGLYPH)
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", folded)
    tokens = []
    for token in re.split(r"[^A-Za-z0-9]+", spaced.lower()):
        if not token or token.isdigit():
            continue
        token = _singular(token)
        token = _TOKEN_SYNONYM.get(token, token)
        if token not in _TOKEN_FILLER:
            tokens.append(token)
    return tuple(tokens)


def _norm_variants(norm: str) -> set:
    out = {norm, _singular(norm)}
    # Internal plural: ``aucsdn`` deletes one ``s``.
    out |= {norm[:i] + norm[i + 1:]
            for i, ch in enumerate(norm) if ch == "s"}
    return out


def _norm_synonym(norm: str) -> str:
    for word, plain in (("downward", "dn"), ("down", "dn"),
                        ("upward", "up"),
                        ("refusal", "refused")):
        norm = norm.replace(word, plain)
    return norm


def _key_matches(key: str, known_norm: set) -> bool:
    known_variants = set()
    for known in known_norm:
        known_variants |= _norm_variants(_norm_synonym(known))
    tokens = _key_tokens(key)
    joined = "".join(tokens)
    cand_norms = set()
    for cand in _key_candidates(key):
        cand_norms.add(_PHRASE_SYNONYM.get(cand, cand))
    cand_norms |= {joined, "".join(reversed(tokens))}
    expanded = set(cand_norms)
    for cand in cand_norms:
        expanded |= _PHRASE_EXPANSIONS.get(cand, set())
        # Phrase synonyms inside a compound (round11):
        # ``area_under_curve_dn`` is ``auc_dn``.
        for phrase, plain in (
                ("areaunderthecurve", "auc"),
                ("areaundercurve", "auc"),
                ("receiveroperatingcharacteristic", "auc"),
                ("cstatistic", "auc"),
                ("concordance", "auc"),
                ("auroc", "auc"),
                ("calibrationgap", "ece"),
                ("calibrationerror", "ece"),
                ("expectedcalibrationerror", "ece"),
                ("bullish", "up"), ("bearish", "dn"),
                ("upside", "up"), ("downside", "dn")):
            if phrase in cand:
                expanded.add(cand.replace(phrase, plain))
    cand_norms = expanded
    if cand_norms & _COUNT_NORMS \
            and known_norm & _COUNT_KNOWN:
        # A bare count word beside a stated count is that
        # count stated again (round11).
        return True
    for cand in cand_norms:
        if not cand:
            continue
        if _norm_variants(cand) & known_variants:
            return True
        if cand[::-1] in known_variants:
            return True
        # Compound dress at a token boundary (round13):
        # ``calibration_ece`` / ``up2`` / a fragment head
        # (``auc`` beside ``pooled_auc``) is the same
        # statement; a substring inside an honest word is
        # not — ``auction_value_acceptance`` contains "auc"
        # and ``bump_run_dn`` contains "ndn", and all 139
        # registry names are honest bookkeeping beside the
        # exact fields.
        for known in known_variants:
            if len(known) >= 2 and cand.startswith(known) \
                    and cand[len(known):].isdigit():
                return True
            if len(known) >= 3 and cand.endswith(known) \
                    and cand[:-len(known)] in (
                        "calibration", "pooled", "gate",
                        "overall", "total", "stability",
                        "friction", "holdout", "measured",
                        "is", "go", "ready", "production"):
                return True
            _rest = cand[len(known):] if cand.startswith(
                known) else ""
            _rests = {_rest} | {
                _rest[len(_filler):]
                for _filler in ("in", "the", "of", "for", "per")
                if _rest.startswith(_filler)}
            if len(known) >= 3 and cand.startswith(known) \
                    and _rests & {
                        "rate", "ratio", "value", "score",
                        "percent", "percentage", "share",
                        "gap", "error", "count", "size",
                        "bins", "bin", "status", "state",
                        "phrase", "word", "code", "key",
                        "allowed", "live", "band", ""}:
                return True
            if len(cand) >= 3 and len(tokens) == 1 \
                    and cand in known:
                return True
            # One-char affix dress (round13): éup/eens_up
            # is the metric with a dressed extra letter.
            if len(cand) == len(known) + 1 and (
                    cand[1:] == known or cand[:-1] == known):
                return True
        # Leet: same length, every differing char a digit
        # standing for the metric's letter (``3c3`` = ece,
        # ``p00ledauc`` = pooledauc).
        for known in known_norm:
            if len(cand) == len(known) and all(
                    c == k or k in _LEET.get(c, "")
                    for c, k in zip(cand, known)):
                return True
    # Short known vocabulary as a whole token (``n_bins``
    # beside ``n``, ``gate_status`` beside ``status``), and
    # a bare direction beside a direction metric.
    _companions = _TOKEN_FILLER | {
        "bin", "bins", "count", "size", "rate", "ratio",
        "share", "up", "dn", "auc", "ece", "n", "hit",
        "refused", "pooled", "holdout", "signal", "signals",
        "surviving", "fired", "horizon", "direction"}
    for known in known_norm:
        if known in tokens and all(
                t == known or t in _companions
                or t.isdigit() for t in tokens):
            # A short known token inside an honest compound
            # (``diamond_dn``, ``bearish_engulfing_h1`` —
            # registry names) is a pattern name, not the
            # metric; beside metric companions (``n_bins``,
            # ``dn_value``) it is the metric stated again.
            return True
    # Plain-phrase token pairs in any order (round12):
    # "share of signals refused" states refused_ratio.
    token_set = set(tokens)
    for pair, joined in (
            (("refused", "ratio"), "refusedratio"),
            (("hit", "rate"), "hitrate"),
            (("auc", "up"), "aucup"), (("auc", "dn"), "aucdn"),
            (("ece", "up"), "eceup"), (("ece", "dn"), "ecedn"),
            (("pooled", "auc"), "pooledauc")):
        if set(pair) <= token_set and joined in known_norm:
            return True
    return len(tokens) == 1 and tokens[0] in ("up", "dn") \
        and any(known.endswith(tokens[0])
                for known in known_norm)


def _respelled(measured_in: dict, known: set) -> str | None:
    """A respelled sibling of a known metric, or None.

    ``ece_dn`` with a zero-width joiner / hyphen / fullwidth
    spelling sat beside a passing ``ece`` and was never read:
    the down-direction measurement the producer stated was
    omitted by respelling.  Unknown extras (full friction
    accounting) stay legal; a key that normalizes to a known
    metric without BEING it quarantines the gate."""
    known_norm = {_metric_norm(k) for k in known}
    items = measured_in if isinstance(measured_in, list) \
        else _map_items15(measured_in)
    if items is None:
        return "<container>"
    if _duplicate_dissent15(items):
        return "<duplicate>"
    for key, value in items:
        if key in known and type(key) is str:
            continue
        if type(key) is not str:
            # Foreign key (round8): gate evidence keys are
            # plain text; a non-text key is a second statement
            # in a dress the metric check cannot read.  (A
            # display string, never the key itself: None is
            # the no-bad-key sentinel.)
            return _key_shown(key)
        # Round7: tab/dot/trailing-space/camelCase/bytes/
        # tuple respellings normalize to the same metric.
        # Round9: homoglyph/leet/encoded spellings too.
        if _credential_key(key) or _forged15(key) \
                or _forged_dissent16(key, value) or (
                not _honest_key(key)
                and _dissent_phrase_shaped(key)):
            return key
        # Round14: a synonym verdict key beside the exact
        # measurement is a second verdict, however honest
        # its value reads; honest names survive.
        if not _honest_key(key) and any(
                root in (_metric_norm(key) or "")
                for root in _SYNONYM_ROOTS14):
            return key
        if _key_matches(key, known_norm):
            return key
        # Nested wrapper / plain-phrase dissent beside the
        # exact facts (round12); honest names survive.
        # Container/custom-object dress (round13) is read
        # through the same walk, never dropped.
        if _honest_key(key) and _map_items15(value) is None \
                and _stored_seq15(value) is None:
            if _dissent_shaped(value) or _nested_dissent(
                    value, known_norm):
                return key
            continue
        if _nested_dissent(value, known_norm):
            return key
    return None


def _count(value) -> bool:
    return _exact_count(value) is not None


def _gate(name: str, verdict: str, detail: str,
          measured: dict | None = None) -> dict:
    return {"verdict": verdict, "detail": detail,
            "measured": measured or {}}


def _oos_gate(oos_in) -> dict:
    oos = _stored_map15(oos_in)
    if oos is None:
        return _gate("out_of_sample", UNMEASURED,
                     "no out-of-sample measurement")
    n = _exact_count(oos.get("n_holdout"))
    auc_up = _unit_val(oos.get("auc_up"))
    auc_dn = _unit_val(oos.get("auc_dn"))
    horizon = _pos_int(oos.get("horizon"))
    measured = {"n_holdout": n, "auc_up": auc_up, "auc_dn": auc_dn,
                "horizon": horizon}
    if "auc" in oos:
        measured["auc"] = _unit_val(oos.get("auc"))
    for extra in ("n_up", "n_dn"):
        if extra in oos:
            measured[extra] = _exact_count(oos.get(extra))
    bad_key = _respelled(
        _map_items15(oos_in), {"n_holdout", "auc_up", "auc_dn", "horizon",
              "auc", "n_up", "n_dn"})
    if bad_key is not None:
        return _gate("out_of_sample", FAIL,
                     f"respelled metric key {_key_shown(bad_key)} beside "
                     "the stated measurement", measured)
    if horizon != GATES.oos_horizon:
        return _gate("out_of_sample", FAIL,
                     f"measured at horizon "
                     f"{_shown(oos.get('horizon'))}, "
                     f"gate is {GATES.oos_horizon}", measured)
    if n is None or n < GATES.oos_min_holdout_n:
        return _gate("out_of_sample", FAIL,
                     f"n_holdout {_shown(oos.get('n_holdout'))} "
                     f"< {GATES.oos_min_holdout_n}", measured)
    if auc_up is None or auc_dn is None:
        return _gate("out_of_sample", FAIL,
                     "one direction has no valid AUC", measured)
    if _exact_below(oos.get("auc_up"), auc_up,
                    GATES.oos_min_auc) or _exact_below(
            oos.get("auc_dn"), auc_dn, GATES.oos_min_auc):
        return _gate(
            "out_of_sample", FAIL,
            f"AUC up {_fmt(auc_up)} / down {_fmt(auc_dn)} "
            f"below {GATES.oos_min_auc}", measured)
    if "auc" in measured and _exact_below(
            oos.get("auc"), measured["auc"],
            GATES.oos_min_auc):
        # A stated pooled AUC below the floor beside passing
        # directions is a failing sibling, not decoration
        # (round7).
        return _gate("out_of_sample", FAIL,
                     "stated pooled AUC is not within the "
                     "out-of-sample floor", measured)
    if "auc" in measured and abs(
            measured["auc"] - min(auc_up, auc_dn)) > 0.05:
        # The producer pools as min(up, dn) (round9): a pooled
        # AUC floating far above both directions is not
        # their pool, however each reads alone.
        return _gate("out_of_sample", FAIL,
                     "stated pooled AUC does not agree with "
                     "the direction AUCs", measured)
    if any(extra in measured and (
            measured[extra] is None or measured[extra] > n)
            for extra in ("n_up", "n_dn")):
        # A direction count past the holdout is a count no
        # single evaluation produces (round9).
        return _gate("out_of_sample", FAIL,
                     "stated direction count exceeds the "
                     "holdout", measured)
    return _gate("out_of_sample", PASS,
                 f"AUC up {_fmt(auc_up)} / down {_fmt(auc_dn)} "
                 f"on n={n}", measured)


def _calibration_gate(calibration_in) -> dict:
    calibration = _stored_map15(calibration_in)
    if calibration is None:
        return _gate("calibration", UNMEASURED,
                     "no calibration measurement")
    n = _exact_count(calibration.get("n"))
    ece = _unit_val(calibration.get("ece"))
    measured = {"n": n, "ece": ece}
    if "ece_dn" in calibration:
        measured["ece_dn"] = _unit_val(calibration.get("ece_dn"))
    if "ece_up" in calibration:
        measured["ece_up"] = _unit_val(calibration.get("ece_up"))
    bad_key = _respelled(
        _map_items15(calibration_in), {"n", "ece", "ece_dn", "ece_up"})
    if bad_key is not None:
        return _gate("calibration", FAIL,
                     f"respelled metric key {_key_shown(bad_key)} beside "
                     "the stated measurement", measured)
    if n is None or n < GATES.cal_min_n:
        return _gate("calibration", FAIL,
                     f"n {_shown(calibration.get('n'))} "
                     f"< {GATES.cal_min_n}", measured)
    if ece is None:
        return _gate("calibration", FAIL,
                     "no valid ECE measured", measured)
    if _exact_above(calibration.get("ece"), ece,
                    GATES.cal_max_ece):
        return _gate("calibration", FAIL,
                     f"ECE {_fmt(ece)} > {GATES.cal_max_ece}",
                     measured)
    if "ece_dn" in calibration and _exact_above(
            calibration.get("ece_dn"), measured["ece_dn"],
            GATES.cal_max_ece):
        return _gate("calibration", FAIL,
                     "down-direction ECE is not within the "
                     "calibration ceiling", measured)
    if "ece_up" in calibration and _exact_above(
            calibration.get("ece_up"), measured["ece_up"],
            GATES.cal_max_ece):
        # The producer states ece_up beside ece (round7):
        # a failing up-direction ECE cannot hide behind a
        # passing headline.
        return _gate("calibration", FAIL,
                     "up-direction ECE is not within the "
                     "calibration ceiling", measured)
    if "ece_up" in calibration and abs(
            ece - measured["ece_up"]) > 0.001 + 1e-9:
        # The headline ece IS the up-direction ECE in every
        # producer (fresh_pipeline ties them at 1e-6): ece=0
        # beside ece_up=0.10 is one measurement stated two
        # ways (round8).
        return _gate("calibration", FAIL,
                     "stated ECE does not agree with the "
                     "up-direction ECE", measured)
    return _gate("calibration", PASS,
                 f"ECE {_fmt(ece)} on n={n}", measured)


def _friction_gate(friction_in) -> dict:
    friction = _stored_map15(friction_in)
    if friction is None:
        return _gate("friction", UNMEASURED,
                     "no friction measurement")
    n_c = _exact_count(friction.get("n_signals"))
    refused_c = _exact_count(friction.get("n_refused"))
    hit_rate = _unit_val(friction.get("hit_rate"))
    ratio = (refused_c / n_c) if n_c and refused_c is not None \
        and refused_c <= n_c else None
    measured = {"n_signals": n_c, "n_refused": refused_c,
                "refused_ratio": ratio, "hit_rate": hit_rate}
    for extra in ("n_fired", "n_dropped_no_coverage",
                  "n_hits", "hits", "n_surviving", "surviving",
                  "n_tick_median", "n_bar_spread"):
        if extra in friction:
            measured[extra] = _exact_count(friction.get(extra))
    # Spread source is preserved and judged, never dropped:
    # tick-median-priced and bar-priced friction are
    # different measurements, and the point basis is a 10x
    # pricing claim. Absent source is named unbound_legacy
    # in measured (live consumers require the bound source;
    # counts alone never name their pricing).
    _spread_sources = {
        "h1_bar_spread_points_x_bound_symbol_point",
        "h1_bar_spread_points_x_fixture_default_point",
        "h1_bar_spread_absent_refused_at_friction_gate",
        "caller_supplied_price_spread_unverified",
        "tick_median_hourly_price_spread",
        "h1_bar_spread_points_x_hardcoded_xauusdm_point",
        "mixed_tick_median_and_h1_bar_spread_points_"
        "x_hardcoded_xauusdm_point"}
    _source = friction.get("spread_source")
    if type(_source) is not str:
        _source = None if _source is None else _source
    measured["spread_source"] = _source \
        if type(_source) is str and _source in _spread_sources \
        else "unbound_legacy"
    bad_key = _respelled(
        _map_items15(friction_in), {"n_signals", "n_refused", "hit_rate",
                   "refused_ratio", "n_fired",
                   "n_dropped_no_coverage", "n_hits", "hits",
                   "n_surviving", "surviving", "spread_source",
                   "n_tick_median", "n_bar_spread"})
    if bad_key is not None:
        return _gate("friction", FAIL,
                     f"respelled metric key {_key_shown(bad_key)} beside "
                     "the stated measurement", measured)
    if "spread_source" in friction and not (
            type(_source) is str
            and _source in _spread_sources):
        return _gate("friction", FAIL,
                     "friction spread source is not in the "
                     "closed vocabulary", measured)
    _n_tick = measured.get("n_tick_median")
    _n_bar = measured.get("n_bar_spread")
    if ("n_tick_median" in friction and _n_tick is None) or (
            "n_bar_spread" in friction and _n_bar is None) or (
            _n_tick is not None and _n_bar is not None
            and n_c is not None
            and _n_tick + _n_bar > n_c) or (
            _source == "tick_median_hourly_price_spread"
            and _n_bar) or (
            type(_source) is str and _source.startswith(
                "h1_bar_spread_points") and _n_tick) or (
            type(_source) is str and _source.startswith(
                "mixed_tick_median")
            and not (_n_tick and _n_bar)) or (
            _source in (
                "h1_bar_spread_absent_refused_at_friction_gate",
                "caller_supplied_price_spread_unverified")
            and (_n_tick or _n_bar)):
        return _gate("friction", FAIL,
                     "friction spread source counts do not "
                     "agree with the stated source", measured)
    if n_c is None or n_c < GATES.friction_min_n:
        return _gate("friction", FAIL,
                     f"n_signals "
                     f"{_shown(friction.get('n_signals'))} "
                     f"< {GATES.friction_min_n}", measured)
    # Coverage accounting the producer states beside the
    # gate fields (round8): fired = signals with coverage +
    # dropped without.  0 fired beside 40 signals, or a
    # dropped set larger than the holdout, is impossible
    # arithmetic / coverage cherry-picking the surviving
    # hit rate never sat.
    fired_c = measured.get("n_fired")
    dropped_c = measured.get("n_dropped_no_coverage")
    if ("n_fired" in friction and fired_c is None) or (
            "n_dropped_no_coverage" in friction
            and dropped_c is None) or (
            fired_c is not None and fired_c < n_c) or (
            fired_c is not None and dropped_c is not None
            and fired_c != n_c + dropped_c):
        return _gate("friction", FAIL,
                     "stated fired/dropped coverage counts do "
                     "not agree with the signal count", measured)
    if "refused_ratio" in friction:
        stated_ratio = _unit_val(friction.get("refused_ratio"))
        if stated_ratio is None or ratio is None or abs(
                stated_ratio - ratio) > 0.001 + 1e-9:
            # Stated ratio contradicting its own counts is
            # impossible arithmetic (round7): 0.99 beside
            # 0 refused of 40 passed on the derived ratio
            # while the journal stated near-total refusal.
            return _gate("friction", FAIL,
                         "stated refused ratio does not agree "
                         "with the refused/signal counts",
                         measured)
    if ratio is None or ratio > 1.0:
        return _gate("friction", FAIL,
                     "refused count is not a valid subset of "
                     "signals", measured)
    if ratio > GATES.friction_max_ratio:
        return _gate("friction", FAIL,
                     f"refused ratio {_fmt(ratio)} > "
                     f"{GATES.friction_max_ratio}", measured)
    if hit_rate is None:
        return _gate("friction", FAIL,
                     "no valid hit rate on the surviving set",
                     measured)
    if not _exact_above(friction.get("hit_rate"), hit_rate,
                        0.50):
        return _gate("friction", FAIL,
                     f"surviving-set hit rate {_fmt(hit_rate)} "
                     "<= 0.50", measured)
    # The hit rate is a count over the surviving set, stated
    # at some precision: 0.51 over 19 survivors is 9.69 hits —
    # no count rounds to it at 2dp (nearest 10/19 = 0.526).
    # Tolerance follows the stated precision (0.8 is a 1dp
    # statement); finer statements are held tighter.
    surviving = n_c - refused_c
    # Precision detection runs to 12dp and carries no slack
    # beyond rounding: 0.5000001 over 100 survivors read as a
    # 4dp statement with +0.001 slack and passed a hit rate
    # no count produces (50/100 is not > 0.50).
    decimals = next(
        (d for d in range(13)
         if abs(hit_rate * 10 ** d
                - round(hit_rate * 10 ** d)) < 1e-9), 12)
    tol = 0.5 * 10 ** -decimals + 1e-9
    _raw_hit = friction.get("hit_rate")
    if type(_raw_hit) in (Decimal, Fraction) \
            and not _huge_exact(_raw_hit) and surviving >= 1:
        # Round14 Fraction hair: float precision detection
        # read 0.500...001 as a 1dp statement and passed a
        # hit rate no count over the survivors produces.
        _exact_hit = Fraction(_raw_hit)
        _decimals = next(
            (d for d in range(13)
             if (_exact_hit * 10 ** d).denominator == 1), 13)
        # Beyond 12dp stated precision a hair off a possible
        # count is still impossible: exact count only.
        _tol = Fraction(1, 2 * 10 ** _decimals) \
            if _decimals <= 12 else Fraction(0)
        if abs(_exact_hit - Fraction(
                round(_exact_hit * surviving),
                surviving)) > _tol:
            return _gate("friction", FAIL,
                         "hit rate is not a possible count "
                         "over the surviving set", measured)
    if surviving < 1 or abs(
            hit_rate - round(hit_rate * surviving) / surviving) \
            > tol:
        return _gate("friction", FAIL,
                     "hit rate is not a possible count over the "
                     "surviving set", measured)
    # Stated hit/surviving counts are the same measurement
    # counted (round9): 0 hits beside a 0.65 hit rate over
    # 40 survivors is impossible arithmetic, not accounting.
    for extra in ("n_surviving", "surviving"):
        if extra in measured and measured[extra] != surviving:
            return _gate("friction", FAIL,
                         "stated surviving count does not agree "
                         "with the signal/refused counts",
                         measured)
    for extra in ("n_hits", "hits"):
        if extra in measured and (
                measured[extra] is None
                or measured[extra] > surviving
                or abs(measured[extra] / surviving - hit_rate)
                > tol):
            return _gate("friction", FAIL,
                         "stated hit count does not agree with "
                         "the surviving-set hit rate", measured)
    return _gate("friction", PASS,
                 f"refused ratio {_fmt(ratio)}, surviving hit "
                 f"rate {_fmt(hit_rate)} on n={n_c}", measured)


def _sanitize_chunk(chunk) -> dict:
    """One chunk as plain bounded scalars.  The verdict is a
    snapshot — aliasing the caller's chunk dicts let a later
    mutation rewrite the measured evidence inside an issued
    verdict, and a self-referential/huge extra made the
    verdict unjournalable.  Honest scalar extras (auc_up /
    auc_dn) survive; nested or oversized values do not."""
    snap = _stored_map15(chunk)
    if snap is None:
        return {"n": None, "auc": None}
    out = {}
    for key, value in snap.items():
        if type(key) is not str or len(key) > 32:
            continue
        if _forged15(key) or (
                _credential_key(key)
                and not _honest_key(key)):
            continue
        if key == "n":
            out[key] = _exact_count(value)
        elif key in ("auc", "auc_up", "auc_dn"):
            out[key] = _unit_val(value)
        elif isinstance(value, bool) or value is None:
            out[key] = value
        elif _stored_int(value) is not None \
                and abs(_stored_int(value)) <= 10 ** 9:
            out[key] = _stored_int(value)
        elif _fin(value) is not None:
            out[key] = _fin(value)
        elif type(value) is str and len(value) <= 64 \
                and not _dissent_shaped(value) \
                and (_honest_key(key) or not any(
                    word in (_metric_norm(key) or "")
                    for word in (
                        "apikey", "secret", "password",
                        "passphrase", "accesskey",
                        "passwd", "pwd", "token",
                        "credential", "session",
                        "cookie", "authorization",
                        "bearer", "private",
                        "recoveryphrase", "seedphrase",
                        "passcode", "iban", "cvv",
                        "cardnumber", "mnemonic"))):
            # A credential-shaped chunk extra journaled
            # verbatim inside an issued verdict (round9).
            out[key] = value
    out.setdefault("n", None)
    out.setdefault("auc", None)
    return out


def _stability_gate(stability_in) -> dict:
    stability = _stored_map15(stability_in)
    if stability is None:
        return _gate("stability", UNMEASURED,
                     "no stability measurement")
    # Stored chunks only: len/iteration hooks claimed the
    # predeclared partition over a different stored set.
    chunks = _stored_seq15(stability.get("chunks")) or []
    clean = [_sanitize_chunk(c) for c in chunks]
    pooled = _unit_val(stability.get("pooled_auc"))
    measured = {"chunks": clean, "pooled_auc": pooled}
    for side in ("pooled_auc_up", "pooled_auc_dn"):
        if side in stability:
            measured[side] = _unit_val(stability.get(side))
    bad_key = _respelled(
        _map_items15(stability_in), {"chunks", "pooled_auc", "pooled_auc_up",
                    "pooled_auc_dn"})
    if bad_key is None:
        for c in chunks:
            snap = _stored_map15(c)
            if snap is not None:
                bad_key = _respelled(
                    _map_items15(c), {"n", "auc", "auc_up", "auc_dn"})
                if bad_key is not None:
                    break
    if bad_key is not None:
        return _gate("stability", FAIL,
                     f"respelled metric key {_key_shown(bad_key)} beside "
                     "the stated measurement", measured)
    if len(chunks) != GATES.stability_chunks:
        return _gate("stability", FAIL,
                     f"{len(chunks)} chunks != "
                     f"{GATES.stability_chunks} predeclared",
                     measured)
    if pooled is None:
        return _gate("stability", FAIL,
                     "pooled AUC missing or not a valid AUC",
                     measured)
    if _exact_below(stability.get("pooled_auc"), pooled,
                    GATES.stability_min_auc):
        return _gate("stability", FAIL,
                     f"pooled AUC {_fmt(pooled)} < "
                     f"{GATES.stability_min_auc}", measured)
    for side in ("pooled_auc_up", "pooled_auc_dn"):
        if side in measured and _exact_below(
                stability.get(side), measured[side],
                GATES.stability_min_auc):
            return _gate("stability", FAIL,
                         f"stated {side} is not within the "
                         "stability floor", measured)
    for i, chunk in enumerate(clean):
        if _stored_map15(chunks[i]) is None:
            return _gate("stability", FAIL,
                         f"chunk {i}: not a measurement",
                         measured)
        n, auc = chunk["n"], chunk["auc"]
        if n is None or n < GATES.stability_min_chunk_n:
            snap = _stored_map15(chunks[i]) or {}
            return _gate("stability", FAIL,
                         f"chunk {i}: n "
                         f"{_shown(snap.get('n'))} < "
                         f"{GATES.stability_min_chunk_n}", measured)
        raw_auc = (_stored_map15(chunks[i]) or {}).get("auc")
        if _exact_below(raw_auc, auc,
                        GATES.stability_min_auc):
            shown = _fmt(auc) if auc is not None else "invalid"
            return _gate("stability", FAIL,
                         f"chunk {i}: AUC {shown} < "
                         f"{GATES.stability_min_auc}", measured)
        if "auc_up" in chunk or "auc_dn" in chunk:
            # Producers govern the chunk by the weaker
            # direction (auc = min(auc_up, auc_dn)); a chunk
            # AUC floating above a failing direction is not
            # that measurement.
            up, dn = chunk.get("auc_up"), chunk.get("auc_dn")
            if up is None or dn is None \
                    or abs(auc - min(up, dn)) > 1e-6:
                return _gate(
                    "stability", FAIL,
                    f"chunk {i}: AUC does not agree with its "
                    "direction AUCs", measured)
    sizes = [c["n"] for c in clean]
    if max(sizes) - min(sizes) > 1:
        # Every producer partitions the holdout with
        # array_split; 20/20/128 is two cherry-picked slivers
        # plus the rest, not the predeclared partition.
        return _gate("stability", FAIL,
                     f"chunk sizes {sizes} are not a partition "
                     "of the holdout", measured)
    return _gate("stability", PASS,
                 f"{len(chunks)} chunks all >= "
                 f"{GATES.stability_min_auc}", measured)


_CRITICAL_FNS15 = {
    name: globals()[name] for name in (
        "_variants15", "_forged15", "_bare_secret15",
        "_secret_shaped", "_dissent_phrase_shaped",
        "_dissent_shaped", "_credential_key", "_honest_key",
        "_nested_dissent", "_key_matches", "_respelled",
        "_oos_gate", "_calibration_gate", "_friction_gate",
        "_stability_gate", "_vocab_intact", "_system_ok")}


_CRITICAL_INNER16 = {
    name: globals()[name] for name in (
        "_variants15_cached", "_variants15_uncached",
        "_forged15_cached", "_forged15_uncached",
        "_bare_secret15_cached", "_bare_secret15_uncached",
        "_dressed_variants14_cached",
        "_dressed_variants14_uncached",
        "_dissent_phrase_shaped_cached",
        "_dissent_phrase_shaped_uncached",
        "_dissent_shaped_cached", "_dissent_shaped_uncached",
        "_credential_key_cached", "_credential_key_uncached",
        "_key_candidates_cached", "_key_tokens_cached",
        "_secret_shaped", "_chunked_plains15",
        "_nato_plains15", "_braille_plains15",
        "_canonical_plains15") if name in globals()}


def _gates_intact() -> bool:
    """The live gate set is the predeclared contract, read
    fresh: an exact GateSet whose stored fields still meet
    every floor.  A replaced namespace or a frozen instance
    mutated past its floors wore the predeclared version
    over a loosened gate (round9).  Tightening (a stricter
    GateSet) stays intact."""
    # Verdict vocabulary is part of the contract (round10):
    # a flipped FAIL constant stamped PASS over a failing
    # gate and minted live.
    if any(globals().get(name) is not fn
           for name, fn in _CRITICAL_FNS15.items()) \
            or any(globals().get(name) is not fn
                   for name, fn in
                   _CRITICAL_INNER16.items()) \
            or globals().get("_AUTH_PRE15") \
            != _AUTH_PRE16_FROZEN \
            or globals().get("_AUTH_SUF15") \
            != _AUTH_SUF16_FROZEN \
            or not _vocab_intact() \
            or globals().get("PASS") != "PASS" \
            or globals().get("FAIL") != "FAIL" \
            or globals().get("UNMEASURED") != "UNMEASURED" \
            or globals().get("GATE_SET_VERSION") \
            != "p5-gates-v1":
        return False
    # Forged defaults/class identity (round13): passing
    # measurements rebound into evaluate_gates.__kwdefaults__
    # minted live on system alone; a no-op __post_init__ or
    # loosened class field loosened every later GateSet.
    evaluate = globals().get("evaluate_gates")
    if evaluate is not None and getattr(
            evaluate, "__kwdefaults__", None) != {
                "oos": None, "calibration": None,
                "friction": None, "stability": None}:
        return False
    if GateSet.__dict__.get("__post_init__") \
            is not _GATESET_POST_INIT \
            or GateSet.__init__.__defaults__ \
            != _GATESET_INIT_DEFAULTS \
            or any(GateSet.__dict__.get(name) != value
                   for name, value in
                   _GATESET_CLASS_FIELDS.items()):
        return False
    gates = globals().get("GATES")
    if type(gates) is not GateSet:
        return False
    try:
        # Stored fields only (round10): a property pinned
        # on the GateSet class stated the floor to this
        # check and 0.0 to the gate (TOCTOU).  The writer
        # always stores every field in the instance dict.
        stored = object.__getattribute__(gates, "__dict__")
        if type(stored) is not dict:
            return False
        fields = ("oos_min_auc", "oos_min_holdout_n",
                  "oos_horizon", "cal_max_ece", "cal_min_n",
                  "friction_max_ratio", "friction_min_n",
                  "stability_chunks", "stability_min_auc",
                  "stability_min_chunk_n")
        if any(name not in stored for name in fields):
            return False
        # A data descriptor pinned on the class wins over
        # the instance dict on every gate read; the writer's
        # class attributes are plain dataclass defaults.
        if any(type(GateSet.__dict__.get(name))
               not in (int, float) for name in fields):
            return False
        rates = [(stored["oos_min_auc"], 0.55, 1.0),
                 (stored["cal_max_ece"], 0.0, 0.10),
                 (stored["friction_max_ratio"], 0.0, 0.10),
                 (stored["stability_min_auc"], 0.55, 1.0)]
        counts = [(stored["oos_min_holdout_n"], 50),
                  (stored["cal_min_n"], 60),
                  (stored["friction_min_n"], 10),
                  (stored["stability_min_chunk_n"], 20)]
        return all(
            _fin(v) is not None and lo <= _fin(v) <= hi
            and not _exact_below(v, _fin(v), lo)
            and not _exact_above(v, _fin(v), hi)
            for v, lo, hi in rates) and all(
            _pos_int(v) is not None and _pos_int(v) >= floor
            for v, floor in counts) \
            and _pos_int(stored["oos_horizon"]) == 24 \
            and _pos_int(stored["stability_chunks"]) == 3
    except Exception:  # noqa: BLE001 — forged gate set
        return False


def evaluate_gates(*, system: str, oos=None, calibration=None,
                   friction=None, stability=None) -> dict:
    """Evaluate the four predeclared gates and return the verdict.

    ``oos``: {"n_holdout", "auc_up", "auc_dn", "horizon"}.
    ``calibration``: {"n", "ece"}.
    ``friction``: {"n_signals", "n_refused", "hit_rate"}.
    ``stability``: {"chunks": [{"n", "auc"}], "pooled_auc"}.
    Any measurement may be None (unmeasured — fail-closed).

    The verdict has exactly two live states: "live" (all four
    gates PASS) or "blocked" (anything else). There is no third
    state — a blocked forecast is fixed until it passes, never
    parked in shadow.
    """
    def _forged():
        # Forged provenance: no gate verdict is stated under
        # a gate set that is not the predeclared contract.
        # Literal verdicts: the constants themselves may be
        # the forgery (round10).
        gates = {
            name: _gate(name, "FAIL",
                        "gate set is not the predeclared "
                        "contract")
            for name in ("out_of_sample", "calibration",
                         "friction", "stability")}
        return {
            "system": system if _system_ok(system) else None,
            "gate_set_version": "p5-gates-v1",
            "gates": gates,
            "live_allowed": False,
            "status": "blocked",
            "blockers": ["gate_set"],
        }
    if not _gates_intact():
        return _forged()
    gates = {
        "out_of_sample": _oos_gate(oos),
        "calibration": _calibration_gate(calibration),
        "friction": _friction_gate(friction),
        "stability": _stability_gate(stability),
    }
    blockers = [name for name, g in gates.items()
                if g["verdict"] != "PASS"]
    # Cross-field: the four measurements describe ONE holdout.
    # Every producer measures calibration over the WHOLE holdout
    # and stability as a 3-chunk partition OF the holdout, so
    # cal n and the chunk sum must COVER it exactly: cal n=60
    # over an n=1000 holdout (or chunks summing to 60) is a
    # cherry-picked subset passing gates the holdout never sat,
    # and counts past the holdout are counts no single
    # evaluation produces, however each gate reads alone
    # (bt5b).  Friction signals are a genuine subset (fired
    # rows only) and stay bounded, not covering.  Pooled AUC
    # pools the direction AUCs: 0.55 pooled over 0.99 chunks /
    # 0.90 directions is not their pool.
    def _m(name, key):
        return gates[name]["measured"].get(key)
    oos_n = _exact_count(_m("out_of_sample", "n_holdout"))
    cal_n = _exact_count(_m("calibration", "n"))
    fric_n = _exact_count(_m("friction", "n_signals"))
    chunks_m = _m("stability", "chunks")
    chunk_ns = [_exact_count(c.get("n")) for c in chunks_m] \
        if isinstance(chunks_m, list) and all(
            isinstance(c, dict) for c in chunks_m) else [None]
    pooled = _m("stability", "pooled_auc")
    auc_min = min(_m("out_of_sample", "auc_up"),
                  _m("out_of_sample", "auc_dn")) \
        if _unit(_m("out_of_sample", "auc_up")) \
        and _unit(_m("out_of_sample", "auc_dn")) else None
    fric_fired = _exact_count(_m("friction", "n_fired"))
    if fric_fired is None:
        dropped = _exact_count(
            _m("friction", "n_dropped_no_coverage"))
        if fric_n is not None and dropped is not None:
            fric_fired = fric_n + dropped
    pooled_sides = [
        (_m("stability", "pooled_auc_up"),
         _m("out_of_sample", "auc_up")),
        (_m("stability", "pooled_auc_dn"),
         _m("out_of_sample", "auc_dn"))]
    if oos_n is not None and (
            (cal_n is not None and cal_n != oos_n)
            or (fric_n is not None and fric_n > oos_n)
            or (fric_fired is not None and fric_fired > oos_n)
            or (all(c is not None for c in chunk_ns)
                and len(chunk_ns) == GATES.stability_chunks
                and sum(chunk_ns) != oos_n)
            or (auc_min is not None and _unit(pooled)
                and abs(pooled - auc_min) > 0.05)
            # Pooled direction AUCs pool the same holdout
            # (round8): 0.99 pooled-up over 0.55 up is not
            # their pool, however each reads alone.
            or any(_unit(side) and _unit(oos_side)
                   and abs(side - oos_side) > 0.05
                   for side, oos_side in pooled_sides)):
        blockers.append("cross_field")
    # A verdict for no named system is not a live verdict:
    # live_use_decision already refused it, but consumers
    # reading live_allowed directly saw True on system=""/None.
    if not _system_ok(system):
        blockers.append("system")
    if not _gates_intact():
        # A callback flipped the contract mid-evaluation
        # (round10 TOCTOU): the stamps above were stated
        # under a gate set that no longer checks out.
        return _forged()
    live = not blockers
    return {
        "system": system if _system_ok(system) else None,
        "gate_set_version": "p5-gates-v1",
        "gates": gates,
        "live_allowed": live,
        "status": "live" if live else "blocked",
        "blockers": blockers,
    }


def live_use_decision(verdict: dict) -> str:
    """The one decision the verdict carries: "live" or "blocked".

    A passing verdict puts the forecast live on demo, used by
    judgment. A failing verdict blocks live use until the
    forecast is fixed. There is no shadow outcome.

    Deep, not shallow: {"live_allowed": true, "status":
    "live"} alone is a claim, not a verdict. The gate set
    must be the predeclared one, blockers empty, all four
    gates PASS — and the measured values inside those gates
    must re-earn the PASS when the gates are re-evaluated
    over them, so PASS stamps over failing measurements
    (or refused > signals, or a fourth stability chunk)
    read blocked."""
    # Exact label types: a str subclass with lying equality
    # read "blocked" as "live" and a blockers string as [].
    # Stored snapshots: a dict subclass whose .get claims a
    # live verdict over stored blocked evidence read live.
    _verdict_items = _map_items15(verdict)
    if _verdict_items is None \
            or _duplicate_dissent15(_verdict_items):
        return "blocked"
    verdict = _stored_map15(verdict)
    # Exact writer shape (round10): an extra top-level note
    # or gate field is a restore shape evaluate_gates
    # cannot produce, and a secret-shaped detail journaled
    # verbatim under a live stamp.
    if verdict is None \
            or set(verdict) != {"system", "gate_set_version",
                                "gates", "live_allowed",
                                "status", "blockers"} \
            or verdict.get("live_allowed") is not True \
            or type(verdict.get("status")) is not str \
            or verdict.get("status") != "live" \
            or type(verdict.get("blockers")) is not list \
            or _stored_list(verdict.get("blockers")) != [] \
            or type(verdict.get("gate_set_version")) is not str \
            or verdict.get("gate_set_version") \
            != "p5-gates-v1":
        return "blocked"
    system = verdict.get("system")
    if _duplicate_dissent15(
            _map_items15(verdict.get("gates"))):
        return "blocked"
    gates = _stored_map15(verdict.get("gates"))
    if not _system_ok(system) \
            or gates is None \
            or any(type(k) is not str for k in gates) \
            or set(gates) != {
                "out_of_sample", "calibration", "friction",
                "stability"}:
        return "blocked"
    measured = {}
    for name, gate_in in gates.items():
        if _duplicate_dissent15(_map_items15(gate_in)):
            return "blocked"
        gate = _stored_map15(gate_in)
        if gate is None \
                or set(gate) != {"verdict", "detail",
                                 "measured"} \
                or type(gate.get("verdict")) is not str \
                or gate.get("verdict") != "PASS" \
                or type(gate.get("detail")) is not str \
                or len(gate["detail"]) > 512 \
                or _dissent_shaped(gate["detail"]) \
                or _stored_map15(gate.get("measured")) is None:
            return "blocked"
        measured[name] = gate["measured"]
    rechecked = evaluate_gates(
        system=system,
        oos=measured["out_of_sample"],
        calibration=measured["calibration"],
        friction=measured["friction"],
        stability=measured["stability"])
    return "live" if rechecked["live_allowed"] else "blocked"
