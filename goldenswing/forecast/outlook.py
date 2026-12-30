"""Forecast F1 — the outlook: numbers, not just ranks.

E1–E3 journaled the ensemble's per-horizon PERCENTILE RANKS, the
large-move magnitude read, a live rank-band calibration book, and
a judgment evidence feed.  What none of them ever produced was
the forecast itself — the owner's correction (2026-11-03):

    "what sort of forecast doesn't have an exact number or
    direction?"

F1 attaches an OUTLOOK BLOCK to every journaled forecast record.
Per horizon it carries: direction (expected-return sign against a
stated deadband), a point price, a prediction interval with its
nominal coverage stated, the expected move ($ and %), expected
favourable/adverse excursions, ensemble disagreement, and — only
where the resolved live history has earned them — calibrated
probabilities.  At record level: created ts, data cutoff, expiry
per horizon, model/ensemble version, and the estimation method,
named on the record with its sample sizes.

**Estimation (v1 method, ``f1-empirical-v1``).**  Empirical
conditional distributions, no trained regressor (that is F2):

- The conditioning state is the ensemble's own: the DOMINANT
  direction (higher of the up/dn ranks) and its E2 rank band
  (``calibration.RANK_BANDS`` — the same bands the calibration
  book uses).  The conditional sample is the resolved live
  forecasts in the state ring whose dominant direction and band
  match the current read.
- When that band sample is thin (< ``MIN_BAND_N``), the horizon
  falls back to its UNCONDITIONAL forward distribution over the
  H1 frame at scoring time (every bar's realized forward return /
  excursions) — method named ``unconditional_h1`` with its n.
- When even that is thin, the horizon's fields are absent and the
  block says why.  No fabricated precision anywhere.

Point = the sample MEAN of forward returns (stated estimator).
Interval = the sample's central quantiles at
``INTERVAL_COVERAGE``.  Excursions are quoted relative to the
outlook direction (the dominant side when direction is NEUTRAL).

**Probabilities are earned, separately.**  Direction
probabilities (up/dn/neutral by endpoint sign against the same
deadband) and large-move probabilities per direction (the house
barrier-race labels, kept SEPARATE from direction — a 46% chance
of finishing up is not an 18% chance of a large up move) come
from the band-conditional resolved sample only, and only when
that sample clears ``MIN_PROB_N`` (20 — the E3 trust precedent,
``forecast_evidence.TRUST_MIN_N``).  Below it the block reads
``uncalibrated`` with the count that failed.  The percentile
ranks still exist — demoted to one auxiliary line on the card.

F2 replaces the estimator behind this same block shape; F3
scores point error, interval coverage and excursion quality from
the journal (the resolution side — realized ret/excursions per
horizon — lands in ``calibration.realized_outcomes``).

Pure core: everything here is a function of its inputs.  No LLM,
no order path reads this block — forecasts stay research/shadow.
"""
from __future__ import annotations

import copy
import math
import re
import unicodedata
from typing import Any

import numpy as np
import pandas as pd

from ._guard import (
    _fc18_bad,
    _fc18_identity,
    _fc19_bad,
    _fc19_identity,
    frame_arrays,
    label01,
)
from ._guard import bare_secret15 as _bare15
from ._guard import count as _count_g
from ._guard import decoded_forms14 as _decoded14
from ._guard import decoded_forms15 as _decoded15
from ._guard import decoded_forms16 as _decoded16
from ._guard import fin as _fin2
from ._guard import forged_dissent15 as _forged15
from ._guard import forged_key15 as _forged_key15
from ._guard import mapping_layers15 as _layers15
from ._guard import rank100 as _rank100_g
from ._guard import redact_bare15 as _redact_bare15
from ._guard import secret_statement16 as _secret16
from ._guard import stored_mapping15 as _stored_map15
from ._guard import unit as _unit_g
from .calibration import band_for_rank
from .labels import HORIZONS, spec_for

#: Method name + version stamped on every outlook block.
OUTLOOK_METHOD = "f1-empirical-v1"
#: F2 method stamp (forecast/trained.py): the per-horizon method
#: of a horizon answered by a GRADUATED trained estimator, and
#: the block-level method when at least one horizon is.  The
#: block stamp never claims more than the horizons under it —
#: each horizon names its own source.
TRAINED_METHOD = "f2-trained-v1"
#: Nominal coverage of the prediction interval (central quantiles).
INTERVAL_COVERAGE = 0.80
#: Floors for the empirical samples.  MIN_PROB_N follows the E3
#: trust precedent (forecast_evidence.TRUST_MIN_N = 20 resolved
#: samples before a live frequency may be quoted as a probability).
MIN_BAND_N = 30
MIN_PROB_N = 20
MIN_UNCOND_N = 50
#: Shrinkage strength for the calibrated probabilities (D3):
#: PROB_PRIOR_N pseudo-counts pull each band-conditional rate
#: toward the horizon's unconditional base rate (blended 50/50
#: with uniform, so the prior can never be degenerate).  A 46/46
#: one-way band then reads ~94%, never 100% — the number says
#: how thin the evidence is instead of printing certainty.
PROB_PRIOR_N = 10
#: Direction deadband: |expected return| within this fraction of
#: the estimation sample's return stdev is NEUTRAL, not a call.
DEADBAND_SIGMA = 0.15

#: Card/status horizon tags — the alert vocabulary (mt5's
#: _horizon_label: 168 bars is "7d", 360 is "15d").
HORIZON_TAGS: dict[int, str] = {12: "12h", 24: "1d", 72: "3d",
                                168: "7d", 360: "15d"}


def _exact_scalar(value: Any) -> bool:
    """Exact int/float (or genuine numpy scalar): a lying
    subclass whose __float__ claims a tame value while the
    stored value is foreign-scale is absent (round6)."""
    return type(value) in (int, float) or (
        isinstance(value, (np.integer, np.floating))
        and type(value).__module__ == "numpy")


def _f(value: Any) -> float | None:
    # perf22c: exact float/int inline (guard.fin's own
    # exact paths); dress keeps the guarded read.
    if type(value) is float:
        return value if math.isfinite(value) else None
    if type(value) is int:
        try:
            out = float(value)
        except OverflowError:
            return None
        return out if math.isfinite(out) else None
    return _fin2(value) if _exact_scalar(value) else None


def _unit(value: Any) -> float | None:
    if type(value) is float:
        return value if 0.0 <= value <= 1.0 else None
    if type(value) is int:
        return float(value) if value in (0, 1) else None
    # Longdouble hair past 1 rounds back to 1.0 in float64:
    # the bound is judged in the stated precision (round11).
    if type(value) is np.longdouble \
            and not 0.0 <= value <= 1.0:
        return None
    return _unit_g(value) if _exact_scalar(value) else None


def _rank100(value: Any) -> float | None:
    if type(value) is float:
        return value if 0.0 <= value <= 100.0 else None
    if type(value) is int:
        return float(value) if 0 <= value <= 100 else None
    if type(value) is np.longdouble \
            and not 0.0 <= value <= 100.0:
        return None
    return _rank100_g(value) if _exact_scalar(value) else None


def _count(value: Any) -> int | None:
    if type(value) is int:
        return value if 0 <= value <= 10 ** 9 else None
    return _count_g(value) if _exact_scalar(value) else None


def _canon_horizon(key: Any) -> int | None:
    """Canonical horizon key only: exact int, or the exact
    ASCII digit string str(h). Fullwidth/zero-width/leading-
    zero/lying-subclass respellings mint no horizon."""
    if type(key) is int:
        return key if 0 < key <= 10 ** 9 else None
    if isinstance(key, np.integer) \
            and type(key).__module__ == "numpy":
        v = int(key)
        return v if 0 < v <= 10 ** 9 else None
    if type(key) is str and key.isascii() and key.isdigit() \
            and len(key) <= 10 and str(int(key)) == key:
        return int(key)
    return None


def _is(value: Any, target: str) -> bool:
    """Exact vocabulary: selective-equality str subclasses
    storing junk never read as the label."""
    return type(value) is str and value == target


_HONEST_COMPACT = {
    "sessionhigh", "sessionlow", "sessionopen", "sessionclose",
    "sessionrange", "pinbar", "tokencount", "fencingtoken",
    "sweepindex", "plannedtargets", "plannedtarget"}
_WRAPPER_COMPACT = {"detail", "meta", "geometry", "execution",
                    "extra", "nested", "inner"}
_PHRASE_DISSENT = {
    "goingdown", "goingup", "shortside", "longside", "atodds",
    "innameonly", "downside", "upside", "upward", "downward",
    "upwards", "downwards", "longs", "shorts", "bulls", "bears",
    "downs", "ups", "returns", "returnpct", "ydown", "yup2",
    "largedown", "largeup2", "directiondown", "directionup",
    "fall", "falls", "falling", "rise", "rises", "rising",
    "sell", "buy", "crash", "rally", "plunge", "surge",
    "bearishside", "bullishside",
    # Round14 synonym twins + gate/secret statements beside
    # the exact facts state the same second read.
    "southbound", "northbound", "headingsouth", "headingnorth",
    "lower", "higher", "tanking", "soaring", "nosedive",
    "moonshot", "redcandle", "greencandle", "dumpit", "pumpit",
    "d0wn", "goshort", "golong", "shortit", "longit",
    "selloff", "selling", "buying", "bearishbias",
    "bullishbias", "halted", "suspended", "quarantined",
    "disqualified", "ineligible", "grounded", "parked",
    "frozen", "revoked", "denied", "barred", "banned",
    "prohibited", "forbidden", "unsafe", "unfit", "probation",
    "disabled", "offline", "inactive", "dormant", "retired",
    "deprecated", "invalid", "void", "cancelled", "canceled",
    "aborted", "killed", "embargo", "paperonly", "demoonly",
    "observeonly", "researchonly", "seedwords",
    "recoverywords", "backupphrase", "walletseed", "authcode",
    "onetimecode", "verificationcode", "logincode",
    "apitoken", "sshkey", "signingkey", "encryptionkey",
    "masterkey", "connectionstring"}



#: Confusable fold (round13): Cyrillic/Greek/Armenian/Cherokee/
#: Canadian/IPA lookalikes of Latin letters. NFKC already folds
#: fullwidth/math/circled/small-caps; accents fold via NFKD.
#: A homoglyph twin ("d\u043ewn", "\u00f9p", "\u057dp") stated
#: dissent the compact read never saw.
_CONFUSABLES = {}
for _lat, _looks in (
        ("a", "\u0430\u03b1\u0251\u0561\u13aa\u140a\u00e0\u00e1\u00e2\u00e4\u00e3\u00e5\u0101"),
        ("b", "\u0432\u03b2\u13cf\u142f\u0253\u00fe"),
        ("c", "\u0441\u03f2\u03c2\u13df\u1545\u00e7\u0107\u010d"),
        ("d", "\u0501\u0256\u13e7\u0111\u00f0\u010f\u03b4\ua4f7\u056a"),
        ("e", "\u0435\u0454\u03b5\u0565\u13ac\u1401\u0259\u00e8\u00e9\u00ea\u00eb\u0113"),
        ("f", "\u0192\u0444"),
        ("g", "\u0261\u0563\u13c0\u011f"),
        ("h", "\u04bb\u03b7\u043d\u0570\u13bb\u02b0\u0125\u1e23\u0127"),
        ("i", "\u0456\u0457\u03b9\u0131\u056b\u13a5\u1403\u026a\u00ec\u00ed\u00ee\u00ef\u012b"),
        ("j", "\u0458\u029d\u0135"),
        ("k", "\u043a\u03ba\u056f\u13e6"),
        ("l", "\u04cf\u056c\u13dd\u026d\u013a\u013e"),
        ("m", "\u043c\u03bc\u0574\u13b7\u146a\u0271"),
        ("n", "\u0578\u13c1\u14a3\u0273\u014b\u00f1\u0144\u03b7"),
        ("o", "\u043e\u03bf\u0585\u13a4\u13be\u1405\u0254\u00f2\u00f3\u00f4\u00f6\u00f5\u014d\ua4f3"),
        ("p", "\u0440\u03c1\u057a\u13a2\u1438"),
        ("q", "\u0566\u13b4"),
        ("r", "\u0433\u027e\u0280\u0580\u13d2"),
        ("s", "\u0455\u057d\u13da\u14a2\u0282\u015b\u0161"),
        ("t", "\u0442\u03c4\u057f\u13d6\u146a\u0288\u0165"),
        ("u", "\u03c5\u057d\u028a\u13ec\u1404\u00f9\u00fa\u00fb\u00fc\u016b"),
        ("v", "\u03bd\u0475\u057e\u13c9\u142f\u028b"),
        ("w", "\u0461\u03c9\u13d4\u13ef\u140d"),
        ("x", "\u0445\u03c7\u056d\u13ad"),
        ("y", "\u0443\u03b3\u0575\u13a9\u1420\u028f\u00fd\u00ff"),
        ("z", "\u0290\u0566\u13c3\u017a\u017e"),
        ("0", "\u13ce\u24ea"), ("1", "\u13f3\u2460"),
        ("2", "\u13c8"), ("3", "\u13e3"), ("4", "\u13ce"),
        ("5", "\u13f4"), ("6", "\u13ee"), ("7", "\u13f5"),
        ("8", "\u13f1"), ("9", "\u13ed")):
    for _ch in _looks:
        _CONFUSABLES.setdefault(_ch, _lat)
        _CONFUSABLES.setdefault(_ch.upper(), _lat.upper())


def _fold_text(text: str) -> str:
    """NFKC + small-caps + confusable + accent fold, invisible
    (tag/bidi/ZWSP/format) chars dropped. Identity on ASCII."""
    if text.isascii():
        return text
    text = "".join(
        chr(ord(c) - 0x1F1E6 + 65)
        if "\U0001f1e6" <= c <= "\U0001f1ff" else c
        for c in text)
    norm = unicodedata.normalize("NFKC", text)
    if "_SMALLCAPS" in globals():
        norm = norm.translate(_SMALLCAPS)
    norm = "".join(_CONFUSABLES.get(c, c) for c in norm)
    norm = unicodedata.normalize("NFKD", norm)
    return "".join(
        c for c in norm
        if not unicodedata.combining(c)
        and not unicodedata.category(c).startswith("C"))


from functools import lru_cache as _lru_cache16


@_lru_cache16(maxsize=8192)
def _decoded_forms(text: str) -> tuple:
    """Plain readings of an encoded token (round13): reversed,
    rot13, atbash, base64/base32, hex, quoted-printable,
    percent and literal unicode-escape dress. Bounded; only
    printable-ASCII decodings count."""
    import base64 as _b64
    import codecs as _codecs
    import quopri as _qp
    import urllib.parse as _url
    raw = text.strip()
    if not raw or len(raw) > 512:
        return []
    out: list[str] = []

    def _add(v):
        if isinstance(v, bytes):
            try:
                v = v.decode("ascii")
            except UnicodeDecodeError:
                return
        if type(v) is str and v and v != raw and all(
                32 <= ord(c) < 127 for c in v) and v not in out:
            out.append(v)

    _add(raw[::-1])
    try:
        _add(_codecs.decode(raw, "rot_13"))
    except Exception:  # noqa: BLE001,S110
        pass
    _add("".join(
        chr(219 - ord(c)) if "a" <= c <= "z" else
        chr(155 - ord(c)) if "A" <= c <= "Z" else c
        for c in raw))
    compact = "".join(c for c in raw if not c.isspace())
    if len(compact) >= 4 and len(compact) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in compact):
        try:
            _add(bytes.fromhex(compact))
        except ValueError:
            pass
    for _fn, _pad in ((_b64.b64decode, "="), (_b64.b32decode, "=")):
        try:
            _s = compact.rstrip("=")
            if _fn is _b64.b32decode:
                _add(_fn(_s + _pad * (-len(_s) % 8)))
            else:
                _add(_fn(_s + _pad * (-len(_s) % 4),
                         validate=False))
        except Exception:  # noqa: BLE001,S110
            pass
    if "=" in raw:
        try:
            _add(_qp.decodestring(raw.encode("ascii", "ignore")))
        except Exception:  # noqa: BLE001,S110
            pass
    if "%" in raw:
        _add(_url.unquote(raw))
    if "\\u" in raw or "\\x" in raw:
        try:
            _add(_codecs.decode(raw, "unicode_escape"))
        except Exception:  # noqa: BLE001,S110
            pass
    for _plain in _decoded14(raw):
        _add(_plain)
    for _plain in _decoded15(raw):
        _add(_plain)
    for _plain in _decoded16(raw):
        _add(_plain)
    # Double-encoded dress (round14): decode the decodings
    # once more, bounded.
    for _plain in tuple(out)[:32]:
        for _again in _decoded14(_plain):
            _add(_again)
        _s = "".join(c for c in _plain if not c.isspace())
        try:
            _add(_b64.b64decode(
                _s.rstrip("=") + "=" * (-len(_s.rstrip("=")) % 4),
                validate=False))
        except Exception:  # noqa: BLE001,S110
            pass
    return tuple(out)


#: perf22c: ASCII compact is one translate (NFKC and the
#: small-caps fold are identity on ASCII; lower+alnum is
#: the table).  Keys repeat per sample/pool, so exact
#: short keys cache bounded — a pure function of the key.
_COMPACT_ASCII = {i: None for i in range(128)
                  if not chr(i).isalnum()}
_COMPACT_ASCII.update({i: chr(i + 32) for i in range(65, 91)})
_COMPACT_CACHE: dict = {}
# Round16: cache entries are checksummed — a forged
# entry planted in the cache (official_direction ->
# sessionhigh, down -> up) is never served.
_COMPACT_SEAL16 = object()


def _compact_seal16(key: str, out: str) -> int:
    return hash((key, out, _COMPACT_SEAL16))


def _compact_key(key: Any) -> str:
    if type(key) is not str:
        return ""
    if len(key) <= 64:
        cached = _COMPACT_CACHE.get(key)
        if type(cached) is tuple and len(cached) == 2 \
                and type(cached[0]) is str \
                and cached[1] == _compact_seal16(
                    key, cached[0]):
            return cached[0]
    if key.isascii():
        out = key.translate(_COMPACT_ASCII)
    else:
        out = "".join(c for c in _fold_text(key).lower()
                      if c.isalnum())
    if len(key) <= 64:
        if len(_COMPACT_CACHE) >= 4096:
            _COMPACT_CACHE.clear()
        _COMPACT_CACHE[key] = (out, _compact_seal16(key, out))
    return out



#: Ambiguous lookalikes read as either letter (round13):
#: Armenian \u057d is s- or u-shaped, Cherokee \u13c9 v- or
#: u-shaped; dissent stated in either reading is dissent.
_AMBIGUOUS = {"\u057d": "su", "\u13c9": "vu",
              "\u0585": "ou", "\u0578": "nu",
              "\u0254": "co", "\u03c5": "uy",
              "\u03b7": "hn"}


def _compact_variants(key: Any) -> set[str]:
    base = _compact_key(key)
    out = {base}
    if type(key) is str and not key.isascii():
        # Re-fold with each ambiguous char's other reading.
        for ch, letters in _AMBIGUOUS.items():
            if ch in key:
                for letter in letters:
                    alt = "".join(
                        letter if c == ch else
                        _CONFUSABLES.get(c, c)
                        for c in unicodedata.normalize(
                            "NFKC", key))
                    out.add("".join(
                        c for c in alt.lower() if c.isalnum()))
    return out


_DISSENT_KEY_RE = re.compile(
    r"(usd|xau|gold|rank)?(up|dn|down|long|short|bull|bear"
    r"|bullish|bearish)(usd|pct|rank|side|s|2|ward|wards)?")

#: perf22c: known-vocabulary frozensets by tuple identity
#: (call sites pass literal tuples); the stored reference
#: pins the id.  Only all-exact-str vocabularies cache.
_KNOWN_SET_CACHE: dict = {}


def _known_frozen(known: Any):
    hit = _KNOWN_SET_CACHE.get(id(known))
    if hit is not None and hit[0] is known \
            and type(hit[1]) is frozenset \
            and type(known) is tuple \
            and hit[1] == frozenset(known):
        return hit[1]
    if type(known) is tuple and all(
            type(k) is str for k in known):
        frozen = frozenset(known)
        if len(_KNOWN_SET_CACHE) >= 64:
            _KNOWN_SET_CACHE.clear()
        _KNOWN_SET_CACHE[id(known)] = (known, frozen)
        return frozen
    return None


_VALUE_DISSENT = {
    "up", "dn", "down", "long", "short", "bull", "bear",
    "bullish", "bearish", "fall", "falling", "rise", "rising",
    "sell", "buy", "goingdown", "goingup", "shortside",
    "longside", "atodds", "downside", "upside", "crash",
    "rally", "plunge", "surge", "neutral", "flat",
    "southbound", "northbound", "headingsouth",
    "headingnorth", "lower", "higher", "tanking", "soaring",
    "nosedive", "moonshot", "redcandle", "greencandle",
    "dumpit", "pumpit", "d0wn", "downward", "downwards",
    "upward", "upwards", "goshort", "golong", "shortit",
    "longit", "selloff", "selling", "buying", "bearishbias",
    "bullishbias", "halted", "suspended", "quarantined"}
_VALUE_KEYS = {"note", "verdict", "direction", "signal",
               "bias", "lean", "call", "view", "stance"}


def _pin_vocab16():
    """Pin outlook vocab/caches across a callback read
    (generator/descriptor, round16)."""
    return (
        set(_VALUE_DISSENT), set(_PHRASE_DISSENT),
        set(_HONEST_COMPACT), set(_WRAPPER_COMPACT),
        set(_VALUE_KEYS), dict(_COMPACT_CACHE),
        dict(_KNOWN_SET_CACHE), _DISSENT_KEY_RE,
        _fc18_bad, _fc18_identity,
        _fc19_bad, _fc19_identity)


def _restore_vocab16(pin) -> None:
    global _DISSENT_KEY_RE
    (value_dissent, phrase, honest, wrapper, value_keys,
     compact_cache, known_cache, dissent_re,
     fc18_bad, fc18_identity,
     fc19_bad, fc19_identity) = pin
    for live, saved in (
            (_VALUE_DISSENT, value_dissent),
            (_PHRASE_DISSENT, phrase),
            (_HONEST_COMPACT, honest),
            (_WRAPPER_COMPACT, wrapper),
            (_VALUE_KEYS, value_keys)):
        live.clear()
        live.update(saved)
    _COMPACT_CACHE.clear()
    _COMPACT_CACHE.update(compact_cache)
    _KNOWN_SET_CACHE.clear()
    _KNOWN_SET_CACHE.update(known_cache)
    _DISSENT_KEY_RE = dissent_re
    globals()["_fc18_bad"] = fc18_bad
    globals()["_fc18_identity"] = fc18_identity
    globals()["_fc19_bad"] = fc19_bad
    globals()["_fc19_identity"] = fc19_identity


def _value_dissent(value: Any, depth: int = 0) -> bool:
    """A direction stated as a VALUE beside the canonical
    facts (round13): {"note": "down"}, {"verdict": "qbja"},
    {"note": ["down"]} rendered the canonical call alone."""
    if depth > 3:
        return False
    if isinstance(value, (bytes, bytearray, memoryview)):
        try:
            value = bytes(value).decode("utf-8")
        except (UnicodeDecodeError, ValueError):
            return True
    if type(value) is not str and isinstance(value, str):
        value = str.__str__(value)  # np.str_ stored text
    if type(value) is str:
        if _bare15(value) or _secret16(value):
            return True
        # Forecast18 dressed dissent value (mixed seams,
        # transform-of-encoded, codepoint, doubled/
        # skeleton/pig-latin, morse new separators) is
        # the down it spells; honest decreed volume /
        # sworn session prose states none.
        if _fc18_identity(value.strip()) in _VALUE_DISSENT:
            return True
        for cand in [value, *_decoded_forms(value)]:
            if _compact_key(cand) in _VALUE_DISSENT:
                return True
            if any(v in _VALUE_DISSENT
                   for v in _compact_variants(cand)):
                return True
        return False
    if isinstance(value, (list, tuple, set, frozenset)):
        return any(_value_dissent(v, depth + 1)
                   for v in list(value)[:64])
    _layers = _layers15(value)
    if _layers is not None:
        return any(
            _forged15(k, v) or _value_dissent(v, depth + 1)
            for layer in _layers
            for k, v in list(layer.items())[:64])
    # Container dress (round14): ChainMap/mappingproxy state
    # their values, a namespace its fields, an ndarray its
    # stored cells — iterating keys/ints hid the dissent.
    _tn = type(value).__name__
    if _tn in ("ChainMap", "mappingproxy") or (
            _tn == "SimpleNamespace"
            and type(value).__module__ == "types"):
        _vals = (list(value.values()) if _tn != "SimpleNamespace"
                 else list(vars(value).values()))
        return any(_value_dissent(v, depth + 1)
                   for v in _vals[:64])
    if isinstance(value, np.ndarray):
        return any(_value_dissent(v, depth + 1)
                   for v in value.ravel().tolist()[:64])
    if _tn == "deque" and type(value).__module__ == "collections":
        return any(_value_dissent(v, depth + 1)
                   for v in list(value)[:64])
    if value is not None and not isinstance(
            value, (list, tuple, set, frozenset, dict, str,
                    int, float, bool)):
        # Stored fields / descriptor statements (round16):
        # a holder or property stating note=down beside the
        # exact facts is that statement.  Round17: the scan
        # rides at any depth (meta=[obj] / meta={inner: obj}
        # stating sealed_direction=-1), bounded above.
        # Vocab is pinned
        # across the descriptor read and restored before
        # judging, so a callback cannot clear it mid-read.
        _pin16 = _pin_vocab16()
        try:
            _fields = []
            _stored = getattr(value, "__dict__", None)
            if type(_stored) is dict:
                _fields.extend(list(_stored.items())[:64])
            for _name, _attr in list(
                    vars(type(value)).items())[:64]:
                if isinstance(_attr, property) or (
                        hasattr(type(_attr), "__get__")
                        and type(_attr).__module__
                        != "builtins"
                        and not isinstance(
                            _attr,
                            (classmethod, staticmethod))):
                    try:
                        _fields.append(
                            (_name, getattr(value, _name)))
                    except Exception:  # noqa: BLE001
                        return True
        finally:
            _restore_vocab16(_pin16)
        if _fields:
            return any(
                _forged15(k, v) or _dissent_key(k, v)
                or _value_dissent(v, depth + 1)
                for k, v in _fields
                if type(k) is str)
        # A descriptor/container stating dissent beside list
        # support: materialize once, bounded.
        try:
            items = list(value)[:64]
        except TypeError:
            return False
        return any(_value_dissent(v, depth + 1) for v in items)
    return False


_AUTH17_HEADS = (
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "official", "verified", "certified", "authorised",
    "authorized", "confirmed", "approved", "real",
    # Forecast18 authority synonyms: honest beside
    # volume/agent/session/range telemetry only.
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined", "promulgated", "gazetted", "countersigned",
    "sworn", "underwritten", "warranted", "crowned", "enthroned", "initialled", "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed",
    "chartered", "credentialed", "legitimized", "legitimised",
    "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated",
    "guaranteed")
_HONEST17_TAILS = (
    "volume", "agent", "range", "count", "index",
    "session", "telemetry", "rate", "high", "low",
    "open", "close", "start", "end", "date", "label",
    "name", "id")


def _honest_nested17(value: Any, depth: int = 0) -> bool:
    """A wrapper whose whole nested content is honest
    telemetry (round17): meta={sealed_volume: 3,
    registered_agent: x} stands beside the exact facts;
    any unknown/dissenting nested field keeps the
    wrapper blanket.  Authority head + honest tail only,
    scalar leaves, no forged/dissenting statement."""
    if depth > 3:
        return False
    if isinstance(value, (list, tuple, set, frozenset)):
        items = list(value)[:64]
        return bool(items) and all(
            _honest_nested17(v, depth + 1) for v in items)
    layers = _layers15(value)
    if layers is None:
        stored = getattr(value, "__dict__", None)
        if type(stored) is not dict or not stored:
            return False
        layers = [stored]
    seen = False
    for layer in layers:
        for key, val in list(layer.items())[:64]:
            if type(key) is not str:
                return False
            seen = True
            compact = _compact_key(key)
            if compact in _WRAPPER_COMPACT:
                if not _honest_nested17(val, depth + 1):
                    return False
                continue
            honest_key = compact in _HONEST_COMPACT or any(
                compact == head + tail
                for head in _AUTH17_HEADS
                for tail in _HONEST17_TAILS)
            if not honest_key or _forged15(key, val) \
                    or _value_dissent(val, depth + 1) \
                    or not isinstance(
                        val, (str, int, float, bool,
                              type(None))):
                return False
    return seen


def _dissent_key(key: Any, value: Any = None,
                 known: Any = ()) -> bool:
    """A plain-phrase / affix / currency / plural twin or a
    nested wrapper dict stating dissent beside the exact facts
    (round12): "going down", "short side", "at odds",
    usd_up, up2, detail={...} were silently dropped while the
    canonical read rendered. Honest names (session_high,
    pin_bar, token_count, fencing_token, sweep_index,
    planned_targets) are not dissent. Round13: homoglyph /
    encoded twins and direction values in note/verdict fields
    state the same second read."""
    if type(key) is not str:
        return False
    frozen = _known_frozen(known)
    if key in (frozen if frozen is not None else known):
        return False
    compact = _compact_key(key)
    if compact in _HONEST_COMPACT:
        return False
    if not compact:
        # Morse/braille key dress compacts to nothing;
        # its decoded statement still states dissent.
        return any(
            _compact_key(d) in _PHRASE_DISSENT
            or _compact_key(d) in _VALUE_DISSENT
            or _compact_key(d) in (
                "direction", "verdict", "seedwords",
                "seedphrase", "password", "secret")
            for d in _decoded_forms(key)) \
            or _value_dissent(value)
    # Round15 forged authority/state twin: dissenting
    # refuses stricter, agreeing mints nothing (and does
    # not void the honest read beside it).
    if _forged15(key, value):
        return True
    if _forged_key15(key):
        return _value_dissent(value) if isinstance(
            value, (dict, list, tuple, set)) or type(
            value).__name__ in ("ChainMap", "mappingproxy",
                                "deque") else False
    if compact in ("direction", "verdict", "signal",
                   "call", "stance"):
        return True  # a call stated beside the exact facts
    variants = _compact_variants(key)
    known_compacts = {_compact_key(k) for k in known
                      if type(k) is str}
    for cand in variants:
        if cand in _WRAPPER_COMPACT and value is not None and (
                isinstance(value, (dict, str, list, tuple, set))
                or type(value).__name__ in (
                    "ChainMap", "mappingproxy", "deque",
                    "ndarray", "SimpleNamespace")):
            # Round17: honest-only nested telemetry stands;
            # dissenting or unknown nested content keeps
            # the wrapper blanket.
            return not _honest_nested17(value)
        if cand in _PHRASE_DISSENT:
            return True
        if _DISSENT_KEY_RE.fullmatch(cand):
            return True
        if cand in known_compacts:
            return True  # homoglyph twin of a known field
        for kc in known_compacts:
            if kc and cand in (kc + "s", kc + "2", "usd" + kc,
                               kc + "usd", "xau" + kc,
                               "gold" + kc, kc + "pct"):
                return True
    # Encoded twin: rot13/atbash/base64/hex/QP/reversed key
    # decoding to a dissent or known-field statement.
    for decoded in _decoded_forms(key):
        dc = _compact_key(decoded)
        if dc in _PHRASE_DISSENT or dc in _VALUE_DISSENT \
                or dc in known_compacts \
                or dc in ("direction", "verdict", "signal",
                          "call", "stance", "seedwords",
                          "seedphrase", "password", "secret") \
                or _DISSENT_KEY_RE.fullmatch(dc) \
                or dc in _WRAPPER_COMPACT:
            return True
    return _value_dissent(value) or (
        compact in ("bias", "lean")
        and type(value) in (int, float) and value != 0)


def _has_dissent(mapping: Any, known: Any = ()) -> bool:
    # perf22c: an exact dict whose stored keys are all
    # known vocabulary states no dissent — one C subset
    # check instead of a _dissent_key call per sample key
    # (the snapshot scan runs it per resolved sample).
    if type(mapping) is dict:
        frozen = _known_frozen(known)
        if frozen is not None and mapping.keys() <= frozen:
            return False
    _layers = _layers15(mapping)
    return _layers is not None and any(
        _dissent_key(k, v, known)
        for layer in _layers for k, v in layer.items())


def _canonical_map(mapping: Any) -> dict[int, Any]:
    """{horizon: value} for registered horizons only.
    Non-canonical keys are absent; a horizon stated twice
    under alias keys (24 and "24") is ambiguous and dropped
    whole — one clock must not fake a split/agreement."""
    out: dict[int, Any] = {}
    ambiguous: set[int] = set()
    # Stored items only: a lying dict subclass whose items()
    # forges horizons over an empty stored map rendered calls
    # nothing stated (round10).
    snap = _stored_map15(mapping)
    if snap is None:
        return out
    for key, value in snap.items():
        h = _canon_horizon(key)
        if h is None or h not in HORIZONS:
            continue
        if h in out:
            ambiguous.add(h)
        else:
            out[h] = value
    for h in ambiguous:
        del out[h]
    return out



def _ambiguous_horizons(mapping: Any) -> set[int]:
    """Registered horizons stated twice under alias keys
    (24 and "24" — the duplicate-key JSON shape): two
    outlooks for one clock, surfaced unavailable, never
    silently absent (round13)."""
    snap = _stored_map15(mapping)
    if not snap:
        return set()
    seen: set[int] = set()
    ambiguous: set[int] = set()
    for key in snap:
        h = _canon_horizon(key)
        if h is None or h not in HORIZONS:
            continue
        if h in seen:
            ambiguous.add(h)
        seen.add(h)
    return ambiguous


_SMALLCAPS = str.maketrans(
    "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡʏᴢ",
    "ABCDEFGHIJKLMNOPQRSTUVWYZ")


_WORD_NUM = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20,
    "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
    "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100,
}


def _word_number(norm: str) -> int | None:
    """English word-number ("seventytwo", "threehundredsixty")
    as an int, or None. Word clocks dropped the dissenting
    horizon exactly as "72h" did (round11)."""
    if not norm or not norm.isalpha():
        return None
    total, rest = 0, norm
    # Greedy longest-word parse; hundreds multiply the lead.
    words = sorted(_WORD_NUM, key=len, reverse=True)
    parts = []
    while rest:
        for w in words:
            if rest.startswith(w):
                parts.append(w)
                rest = rest[len(w):]
                break
        else:
            return None
    for i, w in enumerate(parts):
        if w == "hundred":
            if i == 0:
                return None
            total += _WORD_NUM[parts[i - 1]] * 99
        else:
            total += _WORD_NUM[w]
    return total or None


def _respelled_horizons(mapping: Any) -> set[int]:
    """Registered horizons stated under a synonym/compound key
    ("72h", "3d", "1day", "h24") — present but respelled must
    surface as unavailable, never silently drop the dissenting
    clock (round10). Round11: word-number ("three days",
    "seventy-two"), decimal/scientific/hex/signed/spaced,
    fullwidth/Arabic-digit, reversed ("d3", "w1", "day3") and
    week ("1w", "wk") spellings dropped it just as silently."""
    import re as _re
    snap = _stored_map15(mapping)
    if not snap:
        return set()
    out: set[int] = set()
    _arabic = str.maketrans(
        "٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
    for key in snap:
        if _canon_horizon(key) is not None:
            continue
        if type(key) is not str:
            # Decimal/Fraction/float clock dress (round13):
            # Decimal(72) beside canonical clocks dropped the
            # dissenting horizon exactly as "72h" did.
            try:
                _num = float(key) if type(key).__name__ in (
                    "Decimal", "Fraction", "float") else None
            except (TypeError, ValueError, OverflowError):
                _num = None
            if _num is not None and _num == int(_num) \
                    and int(_num) in HORIZONS:
                out.add(int(_num))
            continue
        norm = _fold_text(key)
        norm = norm.translate(_arabic)
        if len(norm) > 200:
            # Huge dress around a real clock ("0"*5000+"72h",
            # invisible flood): fold already dropped format
            # chars; collapse zero runs and re-check the tail.
            _tail = _re.sub(r"0{10,}", "0", norm)
            if len(_tail) > 200:
                continue
            norm = _tail
        # Plain-phrase clocks (round12): "next three days",
        # "a week out", "half a day", "tomorrow" dropped the
        # dissenting horizon beside canonical clocks.
        _words = [w for w in _re.split(
            r"[^a-z0-9]+", norm.lower()) if w]
        _filler = {"next", "in", "over", "within", "the", "a",
                   "an", "clock", "out", "from", "now", "ahead",
                   "horizon", "window"}
        _core = [w for w in _words if w not in _filler]
        if _core == ["half", "day"]:
            out.add(12)
            continue
        if _core in (["tomorrow"], ["day"]) \
                and _words != ["day"]:
            # "tomorrow"/"next day" (filler-stripped) is 24.
            out.add(24)
            continue
        compact = "".join(_core) if _core != _words else "".join(
            c for c in norm.lower() if c.isalnum())
        h = None
        m = _re.fullmatch(r"(\d+)(h|hr|hrs|hour|hours|b|bar|bars)",
                          compact)
        if m:
            h = int(m.group(1))
        elif _re.fullmatch(r"h\d+", compact):
            h = int(compact[1:])
        elif _re.fullmatch(r"(\d+)(d|day|days)", compact):
            h = int(_re.fullmatch(
                r"(\d+)(?:d|day|days)", compact).group(1)) * 24
        elif _re.fullmatch(r"(?:d|day)(\d+)", compact):
            h = int(_re.fullmatch(
                r"(?:d|day)(\d+)", compact).group(1)) * 24
        elif _re.fullmatch(r"(\d+)(w|wk|wks|week|weeks)",
                           compact):
            h = int(_re.fullmatch(
                r"(\d+)(?:w|wk|wks|week|weeks)",
                compact).group(1)) * 168
        elif _re.fullmatch(r"(?:w|wk|week)(\d+)", compact):
            h = int(_re.fullmatch(
                r"(?:w|wk|week)(\d+)", compact).group(1)) * 168
        elif compact in ("day", "oneday"):
            h = 24
        elif compact in ("week", "oneweek", "wk"):
            h = 168
        elif _re.fullmatch(r"0x[0-9a-f]+", compact):
            h = int(compact, 16)
        elif "." in norm and _re.fullmatch(
                r"\+?\d+\.\d+", "".join(
                    c for c in norm.lower()
                    if c.isalnum() or c in ".+")):
            _v = float("".join(c for c in norm.lower()
                               if c.isalnum() or c in ".+"))
            h = int(_v) if abs(_v) < 1e9 and _v == int(_v) else None
        elif _re.fullmatch(r"\d+", compact):
            # Signed/spaced/leading-zero/fullwidth digit dress:
            # canonical keys already returned above, so a bare
            # digit compact here was respelled ("+72", " 72",
            # fullwidth, Arabic-Indic).
            h = int(compact)
        else:
            # Decimal/scientific dress ("72.0", "72e0") and
            # word numbers, optionally carrying a unit word.
            raw = "".join(c for c in norm.lower()
                          if c.isalnum() or c in ".+-")
            m = _re.fullmatch(
                r"\+?(\d+(?:\.\d+)?(?:e[+-]?\d+)?)"
                r"(h|hr|hrs|hour|hours|d|day|days|w|week|weeks)?",
                raw)
            if m:
                try:
                    v = float(m.group(1))
                except ValueError:
                    v = None
                if v is not None and abs(v) < 1e9 and v == int(v):
                    mult = {"d": 24, "day": 24, "days": 24,
                            "w": 168, "week": 168,
                            "weeks": 168}.get(m.group(2), 1)
                    h = int(v) * mult
            if h is None:
                for unit, mult in (("hours", 1), ("hour", 1),
                                   ("days", 24), ("day", 24),
                                   ("weeks", 168), ("week", 168),
                                   ("", 1)):
                    if unit and not compact.endswith(unit):
                        continue
                    stem = compact[:-len(unit)] if unit \
                        else compact
                    n = _word_number(stem)
                    if n is not None:
                        h = n * mult
                        break
        if h not in HORIZONS:
            # Roman-numeral clock (round14): "LXXIIh"/"XXIVh"
            # state the 72/24 clock in a second alphabet.
            _rm = _re.fullmatch(
                r"([ivxlcdm]+)(h|hr|hrs|hour|hours|d|day|days"
                r"|w|week|weeks)", compact)
            if _rm:
                _vals = {"i": 1, "v": 5, "x": 10, "l": 50,
                         "c": 100, "d": 500, "m": 1000}
                _num, _prev = 0, 0
                for _ch in reversed(_rm.group(1)):
                    _v = _vals[_ch]
                    _num = _num - _v if _v < _prev else _num + _v
                    _prev = max(_prev, _v)
                _mult = {"d": 24, "day": 24, "days": 24,
                         "w": 168, "week": 168,
                         "weeks": 168}.get(_rm.group(2), 1)
                if _num * _mult in HORIZONS:
                    h = _num * _mult
            # Encoded clock (round13): rot13 "72u", base64
            # "NzJo", reversed "h27" state the 72h clock.
            for _dec in _decoded_forms(key):
                _dc = "".join(c for c in _fold_text(_dec).lower()
                              if c.isalnum())
                _m = _re.fullmatch(
                    r"(\d+)(h|hr|hrs|hour|hours|d|day|days|w|week|weeks)?",
                    _dc)
                if _m:
                    _mult = {"d": 24, "day": 24, "days": 24,
                             "w": 168, "week": 168,
                             "weeks": 168}.get(_m.group(2), 1)
                    if int(_m.group(1)) * _mult in HORIZONS:
                        h = int(_m.group(1)) * _mult
                        break
                _m = _re.fullmatch(r"h(\d+)", _dc)
                if _m and int(_m.group(1)) in HORIZONS:
                    h = int(_m.group(1))
                    break
        if h in HORIZONS:
            out.add(h)
    return out


def _snapshot_samples(samples: Any) -> list[dict]:
    """Materialize the sample container ONCE, stored items only.

    A generator was exhausted by the band pool, leaving the
    prior pool empty and inflating calibrated probabilities;
    build_outlook dropped generator samples whole. A lying
    sample dict flipped its return between estimation and
    probabilities. Set/frozenset of dicts is unhashable junk;
    dict/str containers state no samples."""
    if samples is None or isinstance(samples, (dict, str, bytes)):
        return []
    try:
        items = list(samples)
    except TypeError:
        return []
    if len(items) > 50000:
        # Junk flood (round13): a sample ring is hundreds of
        # resolutions; 60k junk rows burying 30 honest ones
        # state no calibrated evidence.
        return []
    out = []
    _seen: dict[int, dict] = {}
    for s in items:
        if _layers15(s) is None:
            continue
        if id(s) in _seen:
            # Same object aliased N times stays ONE snapshot
            # object, so _dedupe_pool still counts it once.
            out.append(_seen[id(s)])
            continue
        snap = _stored_map15(s)
        if snap is not None and _has_dissent(s, (
                "bar_time", "horizon", "up", "dn", "ret_pct",
                "run_up", "run_dn", "y_up", "y_dn")):
            # Phrase/twin/wrapper dissent beside the exact
            # resolution fields (round12): the sample states
            # two outcomes; it is absent, never the flattering
            # one alone.
            continue
        if snap is not None:
            _seen[id(s)] = snap
            out.append(snap)
    return out


def _r(value: float | None, nd: int = 2) -> float | None:
    return None if value is None else round(float(value), nd)


def _clean_text(value, limit=80) -> str:
    # Exact str, or a genuine timestamp/number rendered by
    # type; a lying str subclass / arbitrary __str__ object
    # states nothing.
    if type(value) is str:
        text = value
    elif isinstance(value, (pd.Timestamp,)) \
            or type(value) in (int, float):
        text = str(value)
    else:
        return ""
    first = text.splitlines()[0] if text else ""
    first = "".join(c for c in first if c.isprintable())
    # Secret-shaped text and order dressing never render
    # (round9): a forged scenario/tag/version carried
    # "TAKE LONG NOW api_key=..." onto the forecast card,
    # which is explicitly not a trade signal.
    import re as _re
    import unicodedata as _ud
    # Small-caps / NBSP / compound dress (round10): normalize
    # before checking, render the cleaned stored text.
    first = _ud.normalize("NFKC", first).translate(_SMALLCAPS)
    first = first.replace("\u00a0", " ")
    # Homoglyph dress (round13): "p\u0430ssword is X" /
    # "t\u0430ke long now" leaked past every keyword pattern.
    first = _fold_text(first)
    # Forecast18 secret dress (mixed-seam / chunk-
    # reversed / transform-of-encoded payload, doubled/
    # skeleton/morse-new-separator label, authority-18
    # secret assignment) never renders; honest
    # decreed volume / sworn session prose stands.
    if _fc18_bad(first, prose=True, secret_only=True) \
            or ("=" in first and _fc18_bad(
                first, secret_only=True)):
        return "[redacted]"
    # Round17: an honest numeric counter (token_count=42,
    # pass_rate=0.87, pwd_index=3) is telemetry, not a
    # credential statement — protect it whole before the
    # secret stages, restore it at the end.  A non-numeric
    # value earns no protection.
    _honest: list[str] = []

    def _protect(m):
        _honest.append(m.group(0))
        return f"\x00{len(_honest) - 1}\x00"

    first = _re.sub(
        r"(?i)\b(token[\s\-_]count|pass[\s\-_]rate"
        r"|pwd[\s\-_]index|sweep[\s\-_]index)"
        r"\s*=\s*(?!\d+(?:\.\d+)?(?:\s|$|[.,;:)\]]))\S+",
        "[redacted]", first)
    first = _re.sub(
        r"(?i)\b(token[\s\-_]count|pass[\s\-_]rate"
        r"|pwd[\s\-_]index|sweep[\s\-_]index)"
        r"\s*=\s*\d+(?:\.\d+)?\b",
        _protect, first)
    # Forecast18 honest authority-pair prose stands
    # whole: sworn session note / decreed volume held /
    # guaranteed range are telemetry, never a session
    # credential statement.
    first = _re.sub(
        r"(?i)\b(?:session[\s_-](?:note|open|closed"
        r"|high|low|range|telemetry)"
        r"|(?:decreed|ordained|blessed|anointed|canonized"
        r"|enshrined|promulgated|gazetted|countersigned"
        r"|sworn|underwritten|guaranteed|warranted"
        r"|crowned|enthroned|initialled|pledged|bonded|mandated|commissioned|inaugurated|proclaimed|chartered|credentialed|legitimized|legitimised|conclusive|irrevocable|binding|sovereign|supreme|imperial|consecrated|sanctified|empowered|designated|appointed|declared|hallowed|exalted|entrusted|delegated"
        r"|sealed|registered|accepted|ratified|licensed"
        r"|notarized|witnessed|stamped|official|verified)"
        r"[\s_-](?:session|volume|range|agent|telemetry)"
        r"(?:[\s_-]note)?)\b",
        _protect, first)
    # Round15: bare pass./pwd|/pass_rate=<secret> redacted,
    # honest pass_rate=0.87/pwd_index=3 preserved; chunked/
    # NATO/braille secret or dissent spans never render.
    first = _redact_bare15(first)
    _secret_compact15 = ("password", "passcode", "secret",
                         "credential", "apikey", "privatekey",
                         "seedwords", "authcode")
    for _dec15 in [*_decoded15(first), *_decoded16(first)]:
        _dc15 = "".join(c for c in _dec15.lower()
                        if c.isalnum())
        if any(w in _dc15 for w in _secret_compact15) or \
                _dc15 in _VALUE_DISSENT:
            return "[redacted]"
    _toks15 = first.split(" ")
    _i15 = 0
    while _i15 < len(_toks15):
        _hit15 = False
        for _j15 in range(
                min(len(_toks15), _i15 + 16), _i15, -1):
            _span15 = " ".join(_toks15[_i15:_j15])
            # Round17: NFKC folds the fullwidth morse bar
            # to "|"; judge that span in its bar spelling
            # too, or the secret tail renders.
            if "=" in _span15 and (
                    _secret16(_span15) or (
                        "|" in _span15 and (
                            _secret16(_span15.replace(
                                "|", "｜"))
                            or _secret16(_span15.replace(
                                "|", "¦"))))):
                _toks15[_i15:_j15] = ["[redacted]"]
                _hit15 = True
                break
            for _dec15 in _decoded15(_span15):
                _dc15 = "".join(c for c in _dec15.lower()
                                if c.isalnum())
                if any(w in _dc15
                       for w in _secret_compact15):
                    _toks15[_i15:_j15] = ["[redacted]"]
                    _hit15 = True
                    break
            if _hit15:
                break
        _i15 += 1
    first = " ".join(_toks15)
    if "&#" in first:
        import html as _html14
        first = _html14.unescape(first)
    # Duplicate-key JSON stating two directions (round13):
    # the second statement is not a note, it is a forgery.
    if _re.search(r'"(direction|verdict)"\s*:.*"(direction|verdict)"\s*:',
                  first):
        return "[redacted]"
    # Encoded secret/order tails (round13): a token decoding
    # (base64/rot13/hex/atbash/reversed/QP) to a secret
    # keyword or carrying "secret" inside it, or an encoded
    # order phrase, never renders.
    _tokens = first.split(" ")
    _decoded_tokens = []
    for _tok in _tokens:
        _plain = None
        _vocab = {"take", "long", "short", "now", "buy",
                  "sell", "enter", "open", "place", "go"}
        for _dec in _decoded_forms(_tok.strip(".,;:()[]{}")):
            if _dec.lower() in _vocab:
                _plain = _dec.lower()
                break
            if _plain is None and _dec.replace(
                    " ", "").isalpha():
                _plain = _dec.lower()
        _decoded_tokens.append(_plain)
    _joined = " ".join(d or "" for d in _decoded_tokens)
    _order = _re.search(
        r"\b(take|buy|sell|go|enter|open|place)\s+"
        r"(longs?|shorts?|now)\b|\b(longs?|shorts?)\s+now\b",
        _joined)
    if _order:
        _pos = 0
        for _i, _d in enumerate(_decoded_tokens):
            if _d and _pos <= _order.start() < _pos + len(_d) + 1:
                first = " ".join(_tokens[:_i]).rstrip(" \u00b7-")
                _tokens = first.split(" ") if first else []
                break
            _pos += len(_d or "") + 1
    _secret_words = ("password", "passcode", "secret",
                     "credential", "credentials", "token",
                     "apikey", "privatekey", "seedphrase",
                     "seedwords", "sshkey", "masterkey",
                     "signingkey", "encryptionkey",
                     "connectionstring", "authcode",
                     "apitoken", "walletseed")
    _out_tokens = []
    _skip_tail = False
    for _tok in _tokens:
        if _skip_tail:
            continue
        _bare = _tok.strip(".,;:()[]{}")
        _hit = _secret16(_bare)
        _keyword_only = False
        for _dec in _decoded_forms(_bare):
            _dc = "".join(c for c in _dec.lower()
                          if c.isalnum())
            if any(w in _dc for w in _secret_words):
                _hit = True
                _keyword_only = _dc in _secret_words
                break
        if _hit:
            _out_tokens.append("[redacted]")
            if _keyword_only:
                _skip_tail = True
        else:
            _out_tokens.append(_tok)
    first = " ".join(_out_tokens)
    # Honest market phrases survive whole (round12): the
    # secret patterns below read "session high" / "token
    # count" / "fencing token 7" as credential statements.
    first = _re.sub(
        r"(?i)\b(pin[\s\-_]bar|session[\s\-_]"
        r"(?:high|low|open|close|range|telemetry|opening\w*)"
        r"|token[\s\-_]count|fencing[\s\-_]token"
        r"|sweep[\s\-_]index|planned[\s\-_]targets?)\b",
        _protect, first)
    # Plural/compound dress (round11): "take longs", "longs
    # now", "buying now", "short it", "market buy" rendered
    # the order the card must never state.
    _syn = _re.search(
        r"(?i)\b(southbound|northbound|tanking|soaring"
        r"|nosedive|moonshot|halted|suspended|quarantined)\b",
        first)
    if _syn:
        first = first[:_syn.start()].rstrip(" \u00b7-") \
            or "[redacted]"
    dress = _re.search(
        r"(?i)\b(take|buy|sell|go|enter|open|place)"
        r"[\s\-_/]+(a[\s\-_/]+|the[\s\-_/]+)?"
        r"(longs?|shorts?|now)\b"
        r"|\b(longs?|shorts?)[\s\-_/]+(now|it)\b"
        r"|\b(buying|selling)[\s\-_/]+now\b"
        r"|\bmarket[\s\-_/]+(buy|sell)\b"
        r"|\bplace[\s\-_/]+a[\s\-_/]+(long|short)"
        r"[\s\-_/]+order\b"
        r"|\bguaranteed[\s\-_/]+(profit|win)\b", first)
    if dress:
        first = first[:dress.start()].rstrip(" \u00b7-")
    first = _re.sub(
        r"(?i)\bbasic\s+[A-Za-z0-9+/=_-]{8,}",
        "[redacted]", first)
    # URL userinfo and PEM armour (round11): the credential
    # rides inside the authority/header, no keyword beside it.
    first = _re.sub(
        r"(?i)(://[^\s:/@]+:)[^\s/@]+(@)", r"\1[redacted]\2",
        first)
    first = _re.sub(
        r"(?i)-{2,}BEGIN [A-Z ]*PRIVATE KEY-{2,}\s*\S*",
        "[redacted]", first)
    # Synonym/leet/compound dress (round11): "pass-word",
    # "p@ssword", "passw0rd", "s3cret", "refresh_token",
    # "client_secret", "x-api-key", credentials/otp/pin/auth/
    # jwt and recovery/seed phrases leaked whole. The \b
    # before token/secret never fired after an underscore.
    # Plain-phrase secrets (round12): "the secret word is X",
    # "login code is X", "credentials are X", "seed words
    # are ..." leaked whole beside the keyword forms.
    first = _re.sub(
        r"(?i)\b(secret\s+word|pass\s*phrase|passphrase"
        r"|passcode|access\s+key|login\s+details?"
        r"|code\s+to\s+get\s+in|private\s+key\s+is"
        r"|login\s+code|access\s+code|auth\s+code"
        r"|ssh\s+key|master\s+key|signing\s+key"
        r"|encryption\s+key|connection\s+string"
        r"|api\s+token|wallet\s+seed"
        r"|one[\s\-]time\s+code|private\s+phrase"
        r"|recovery\s+phrase|seed\s+words?"
        r"|password\s+for\s+(?:the\s+)?\w+"
        r"|credentials?)\b\s*(?:is|are|:|=)?\s*\S+"
        r"(?:\s+\S+){0,3}",
        "[redacted]", first)
    first = _re.sub(
        r"(?i)(?<![A-Za-z0-9])"
        r"(?:[A-Za-z]+[\s\-_])?"
        r"(api[\s\-_]?key|access[\s\-_]?token"
        r"|auth[\s\-_]?token|client[\s\-_]?secret"
        r"|private[\s\-_]?key|secret[\s\-_]?key|secret|s3cret"
        r"|token|t0ken|password|pass[\s\-_]word|p@ssword"
        r"|passw0rd|passwd|pwd|authorization|bearer|cookie"
        r"|session(?:id|[\s\-_]?(?:id|key|token))?)"
        r"\b\s*(?:is|:|=)?\s*\S+",
        "[redacted]", first)
    first = _re.sub(
        r"(?i)\b(credentials?|otp|pin|auth|jwt|2fa(?:\s+code)?"
        r"|verification\s+code|recovery\s+code"
        r"|seed\s+phrase|mnemonic)"
        r"\b\s*(?:is|:|=)\s*\S+"
        r"|\b(seed\s+phrase|mnemonic|recovery\s+code"
        r"|2fa\s+code|verification\s+code)"
        r"\b\s+\S+",
        "[redacted]", first)
    first = _re.sub(
        r"\b(sk-[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{8,}"
        r"|github_pat_\S+|AKIA[0-9A-Z]{12,}|xox[baprs]-\S+"
        r"|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}\S*"
        r"|[0-9a-fA-F]{32,})\b", "[redacted]", first)
    for _i, _txt in enumerate(_honest):
        first = first.replace(f"\x00{_i}\x00", _txt)
    return first[:limit]


def tag_for(horizon: int) -> str:
    h = _canon_horizon(horizon)
    return HORIZON_TAGS.get(h, f"{h}b") if h else "?b"


# ── realized forward outcomes over a frame ─────────────────────

def _splice_mask(close: np.ndarray, sound: np.ndarray) -> np.ndarray:
    """Bars belonging to a foreign-scale splice segment.

    Round10 caught a spliced TAIL (last/median); a splice in
    the middle of the tape (EURUSD bars between gold bars)
    minted -99% forward returns and label wins while the
    median and tail stayed gold (round11). Gold never jumps
    1.5x between adjacent bars on any forecast clock, so a
    jump that size splits the tape into segments; every
    segment but the longest (the home tape) is foreign."""
    mask = np.zeros(len(close), dtype=bool)
    ok = sound & np.isfinite(close) & (close > 0)
    idx = np.flatnonzero(ok)
    if len(idx) < 3:
        return mask
    vals = close[idx]
    ratio = vals[1:] / vals[:-1]
    jumps = np.flatnonzero((ratio > 1.5) | (ratio < 2.0 / 3.0))
    if not len(jumps):
        return mask
    bounds = np.concatenate([[0], jumps + 1, [len(idx)]])
    sizes = np.diff(bounds)
    home = int(np.argmax(sizes))
    for seg in range(len(sizes)):
        if seg != home:
            mask[idx[bounds[seg]:bounds[seg + 1]]] = True
    return mask



def forward_outcomes(h1: pd.DataFrame, horizon: int) -> dict:
    """Realized forward outcomes for a forecast made at each bar.

    For bar ``t`` (full window required): ``ret_pct`` = endpoint
    return % over bars t+1..t+horizon; ``run_up`` = max high in
    the window − close[t] (the most an up move ran); ``run_dn`` =
    close[t] − min low in the window (the mirror).  Returns
    aligned float arrays over the bars that have a full, finite
    window — the horizon's unconditional empirical distribution.
    """
    empty = {"ret_pct": np.zeros(0), "run_up": np.zeros(0),
             "run_dn": np.zeros(0)}
    h = _canon_horizon(horizon)
    if h1 is None or h is None or not hasattr(h1, "index") \
            or len(h1) <= h:
        return empty
    if not isinstance(h1.index, pd.DatetimeIndex) or (
            h1.index.hasnans or h1.index.duplicated().any()
            or not h1.index.is_monotonic_increasing):
        # Positional windows over shuffled/duplicate stamps read
        # the past as the future; a RangeIndex is not a clock.
        return empty
    if len(h1) >= 10:
        gaps = np.diff(h1.index.as_unit('ns').asi8) / 60e9
        if not 54.0 <= float(np.median(gaps)) <= 90.0:
            # A daily/minute tape labelled H1 makes the
            # horizon window days/minutes, not hours (round9).
            return empty
    horizon = h
    arrays, sound = frame_arrays(h1)
    if arrays is not None:
        _closes = arrays["close"]
        _finite = _closes[np.isfinite(_closes)]
        _med = float(np.median(_finite)) if len(_finite) else 0.0
        if not len(_finite) or _med <= 0 or not (
                0.5 <= float(_finite[-1]) / _med <= 2.0):
            # Spliced foreign-scale tail on a gold tape minted
            # -99% forward returns (round10).
            return empty
    if arrays is None:
        return empty
    close, high, low = arrays["close"], arrays["high"], arrays["low"]
    rmax = pd.Series(high).rolling(horizon).max().to_numpy()
    rmin = pd.Series(low).rolling(horizon).min().to_numpy()
    base = close[:-horizon]
    ret = (close[horizon:] / base - 1.0) * 100.0
    # Excursions are distances travelled: a gap straight through
    # the base close never ran the other way — clip at zero,
    # never a negative "excursion" dragging the mean down.
    run_up = np.maximum(0.0, rmax[horizon:] - base)
    run_dn = np.maximum(0.0, base - rmin[horizon:])
    sound = sound & ~_splice_mask(close, sound)
    corrupt = np.concatenate([[0], np.cumsum(~sound)])
    window_sound = (corrupt[horizon + 1:len(h1) + 1]
                    - corrupt[:len(h1) - horizon]) == 0
    ok = np.isfinite(ret) & np.isfinite(run_up) \
        & np.isfinite(run_dn) & window_sound \
        & sound[:-horizon]  # a spliced base bar is no base
    return {"ret_pct": ret[ok], "run_up": run_up[ok],
            "run_dn": run_dn[ok]}


# ── conditioning ────────────────────────────────────────────────


def _dominant(up: float | None, dn: float | None
              ) -> tuple[str | None, float | None]:
    """The ensemble's dominant side at one horizon: the higher
    rank and its direction.  (None, None) when either side is
    unscored — a one-sided read has no state to condition on."""
    up_v, dn_v = _rank100(up), _rank100(dn)
    if up_v is None or dn_v is None or up_v == dn_v:
        # An exact tie has no dominant side; >= conditioned on
        # an UP state the ranks never stated.
        return None, None
    return ("up", up_v) if up_v > dn_v else ("dn", dn_v)


def _sample_horizon(s: dict, horizon: int) -> bool:
    """Exact horizon match: int(inf) crashed, int(True)==1 and
    int(24.9)==24 fabricated membership in the pool."""
    raw = s.get("horizon")
    # perf21c exact-int fast path (the journaled shape).
    if type(raw) is int:
        return raw == horizon and 0 < raw <= 10 ** 9
    h = _canon_horizon(raw)
    return h is not None and h == horizon


def _dedupe_pool(pool: list[dict]) -> list[dict]:
    """One resolution object counts once (round7): the same
    dict aliased N times minted a band sample and calibrated
    probabilities from a single resolved forecast. Distinct
    dicts — even identical same-stamp rows, the ring's
    placeholder-stamp shape — are distinct evidence and stay."""
    seen_ids: set[int] = set()
    out = []
    for s in pool:
        if id(s) in seen_ids:
            continue
        seen_ids.add(id(s))
        out.append(s)
    return out


def _horizon_pool(samples: list, horizon: int,
                  _snapshotted: bool = False) -> list[dict]:
    """Every resolved sample at this horizon, any band — the
    unconditional base rate the shrunk probabilities pull toward."""
    # perf21c: _snapshotted samples are already the stored
    # snapshot; re-snapshotting them per pool/horizon was
    # ~10 full stored_dict passes per build_outlook.
    return _dedupe_pool([s for s in (samples if _snapshotted
                                     else _snapshot_samples(samples))
                         if _sample_horizon(s, horizon)])


def _band_pool(samples: list, horizon: int, dom_dir: str,
               dom_band: str,
               _snapshotted: bool = False) -> list[dict]:
    """Resolved live forecasts whose dominant direction + rank
    band match the current read at this horizon — the conditional
    sample.  A sample's own dominant side is recomputed from its
    journaled ranks, so the conditioning is exactly the state's."""
    pool: list[dict] = []
    for s in (samples if _snapshotted
              else _snapshot_samples(samples)):
        if not _sample_horizon(s, horizon):
            continue
        d, r = _dominant(s.get("up"), s.get("dn"))
        if d == dom_dir and r is not None \
                and band_for_rank(r) == dom_band:
            pool.append(s)
    return _dedupe_pool(pool)


def _pool_arrays(pool: list[dict]) -> dict:
    # Complete rows only: per-column filtering let 30 ret rows
    # with 1 valid excursion claim n=30 while the excursion
    # mean rode on a single sample. A row counts only when
    # ret/run_up/run_dn are all real (ret > -100%, runs >= 0).
    rows = []
    for s in pool:
        ret, up, dn = (s.get("ret_pct"), s.get("run_up"),
                       s.get("run_dn"))
        # perf22c: exact-float rows (the journaled shape)
        # skip three _f calls; dress keeps _f whole.
        if type(ret) is not float or type(up) is not float \
                or type(dn) is not float:
            ret, up, dn = _f(ret), _f(up), _f(dn)
        if ret is None or up is None or dn is None \
                or not (math.isfinite(ret)
                        and math.isfinite(up)
                        and math.isfinite(dn)) \
                or ret <= -100.0 or abs(ret) > 1e6 \
                or up < 0 or dn < 0 or up > 1e6 or dn > 1e6:
            continue
        rows.append((ret, up, dn))
    arr = np.array(rows, dtype=float).reshape(-1, 3)
    return {"ret_pct": arr[:, 0], "run_up": arr[:, 1],
            "run_dn": arr[:, 2]}


def _disagreement(model_probs: Any, horizon: int) -> float | None:
    """Spread across the ensemble's per-model outputs at one
    horizon: the stdev of per-model leans (p_up − p_dn).  None
    when per-model outputs were not carried (aggregate only) —
    reported absent, never synthesized."""
    if type(model_probs) is not dict:
        return None
    entry = _canonical_map(model_probs).get(horizon)
    if type(entry) is not dict or _has_dissent(
            entry, ("up", "dn")):
        return None
    ups, dns = entry.get("up"), entry.get("dn")
    # Generator containers materialize once; a set loses the
    # up/dn pairing and states no disagreement (round10).
    if not isinstance(ups, (list, tuple, set, frozenset, str,
                            bytes, dict)) and ups is not None:
        try:
            ups = list(ups)
        except TypeError:
            ups = None
    if not isinstance(dns, (list, tuple, set, frozenset, str,
                            bytes, dict)) and dns is not None:
        try:
            dns = list(dns)
        except TypeError:
            dns = None
    if type(ups) not in (list, tuple) \
            or type(dns) not in (list, tuple) \
            or ups is dns \
            or len(ups) != len(dns) or len(ups) < 2:
        # One list aliased as both races faked zero
        # disagreement (round8).
        return None
    pairs = [(_unit(u), _unit(d)) for u, d in zip(ups, dns)]
    if any(u is None or d is None for u, d in pairs):
        return None
    leans = [u - d for u, d in pairs]
    return round(float(np.std(leans)), 4)


# ── the outlook block ───────────────────────────────────────────


_TRAINED_FIELD_KEYS = {
    "direction", "point_price", "interval", "expected_move_usd",
    "expected_move_pct", "fav_excursion_usd", "adv_excursion_usd",
    "probabilities", "method", "n", "deadband_pct", "barriers",
    "scenario", "invalidation", "unavailable_reason",
    "trained_at", "train_window"}


def _probs_ok(probs: Any) -> bool:
    """A stated probability block: calibrated rates are real
    probabilities summing to 1; uncalibrated names its reason."""
    if type(probs) is not dict or _has_dissent(probs, (
            "state", "up", "dn", "neutral", "large_up",
            "large_dn", "n", "basis", "reason")):
        return False
    if _is(probs.get("state"), "uncalibrated"):
        return type(probs.get("reason")) is str \
            and bool(probs["reason"])
    if not _is(probs.get("state"), "calibrated"):
        return False
    vals = [_unit(probs.get(k)) for k in ("up", "dn", "neutral")]
    if any(v is None for v in vals) \
            or abs(sum(vals) - 1.0) > 0.002:
        # 0.6+0.3+0.109 passed the old 0.01 slack and printed
        # 60+30+11=101% (round10); producers round to 4dp.
        return False
    # Half a large-move pair is a producer shape (one race
    # thin); rendering guards the pair before printing.
    for k in ("large_up", "large_dn"):
        v = probs.get(k)
        if v is not None and _unit(v) is None:
            return False
    lu, ld = probs.get("large_up"), probs.get("large_dn")
    if lu is not None and ld is not None \
            and _unit(lu) + _unit(ld) > 1.002:
        return False  # mutually exclusive races, sum > 1
    # Calibrated on zero/thin evidence is a claim, not a
    # measurement: the trust floor applies to the stated n too.
    n = _count(probs.get("n"))
    return n is not None and n >= MIN_PROB_N


def _trained_fields_ok(fields: Any) -> bool:
    """The graduated substitution is WHOLE or not at all: every
    estimation field present, geometrically possible, and
    mutually consistent — a corrupt field never rides in beside
    sound ones, and no extra key overwrites the F1 block."""
    if type(fields) is not dict \
            or not set(fields) <= _TRAINED_FIELD_KEYS:
        return False
    required = _TRAINED_FIELD_KEYS - {"trained_at", "train_window"}
    if not required <= set(fields):
        return False
    if not _is(fields.get("method"), TRAINED_METHOD) \
            or fields.get("unavailable_reason") is not None:
        return False
    direction = fields.get("direction")
    point = _f(fields.get("point_price"))
    move_pct = _f(fields.get("expected_move_pct"))
    move_usd = _f(fields.get("expected_move_usd"))
    deadband = _f(fields.get("deadband_pct"))
    fav = _f(fields.get("fav_excursion_usd"))
    adv = _f(fields.get("adv_excursion_usd"))
    if not any(_is(direction, d)
               for d in ("UP", "DOWN", "NEUTRAL")) \
            or point is None or point <= 0 or point > 1e7 \
            or move_pct is None or move_pct <= -100.0 \
            or abs(move_pct) > 1e6 \
            or move_usd is None or abs(move_usd) > 1e7 \
            or deadband is None or deadband < 0 \
            or fav is None or fav < 0 or fav > 1e7 \
            or adv is None or adv < 0 or adv > 1e7 \
            or (_count(fields.get("n")) or 0) < MIN_PROB_N \
            or fields.get("trained_at") is not None \
            and type(fields.get("trained_at")) is not str:
        return False
    # Direction must agree with the stated move vs its deadband
    # (0.01 slack for the estimator's rounding).
    if direction == "UP" and move_pct < deadband - 0.01:
        return False
    if direction == "DOWN" and move_pct > -deadband + 0.01:
        return False
    if direction == "NEUTRAL" \
            and abs(move_pct) > deadband + 0.01:
        return False
    if (move_pct > 0.01 and move_usd < 0) \
            or (move_pct < -0.01 and move_usd > 0):
        return False
    interval = fields.get("interval")
    if type(interval) is not dict or _has_dissent(
            interval, ("low", "high", "coverage")):
        return False
    lo, hi = _f(interval.get("low")), _f(interval.get("high"))
    cov = _f(interval.get("coverage"))
    # The house interval is the 80% interval; a relabelled
    # coverage (0.01) lowers the bar the verdict grades against.
    if type(interval) is not dict or lo is None or hi is None \
            or cov is None or hi > 1e7 \
            or not 0 < lo <= point <= hi or hi - lo <= 0.1 \
            or abs(cov - INTERVAL_COVERAGE) > 1e-9:
        return False
    if not _probs_ok(fields.get("probabilities")):
        return False
    barriers = fields.get("barriers")
    if barriers is not None:
        if type(barriers) is not dict or _has_dissent(
                barriers, ("fav", "adv", "side", "fav_mult",
                           "adv_mult")):
            return False
        bf, ba = _f(barriers.get("fav")), _f(barriers.get("adv"))
        side = barriers.get("side")
        # Side must agree with the stated direction, and the
        # barriers must be a real race: epsilon separation is
        # an invalidation already touched (round6).
        if bf is None or ba is None or bf <= 0 or ba <= 0 \
                or bf > 1e7 or ba > 1e7 \
                or not (_is(side, "up") or _is(side, "dn")) \
                or (_is(side, "up") and bf - ba <= 0.1) \
                or (_is(side, "dn") and ba - bf <= 0.1) \
                or (_is(direction, "UP") and not _is(side, "up")) \
                or (_is(direction, "DOWN")
                    and not _is(side, "dn")) \
                or (_is(side, "up") and ba >= point) \
                or (_is(side, "dn") and ba <= point):
            # Invalidation on the wrong side of the point is
            # a race already lost/won, not a barrier (round7).
            return False
        inv = _f(fields.get("invalidation"))
        if inv is None or abs(inv - ba) > 0.11 \
                or abs(inv - point) <= 0.05:
            return False
    elif fields.get("invalidation") is not None:
        return False
    scenario = fields.get("scenario")
    return scenario is None or type(scenario) is str


def _shadow_ok(shadow: Any) -> bool:
    if type(shadow) is not dict or _has_dissent(shadow, (
            "up", "dn", "neutral", "large_up", "large_dn",
            "deadband_pct")):
        return False
    vals = [_unit(shadow.get(k)) for k in ("up", "dn", "neutral")]
    if any(v is None for v in vals) \
            or abs(sum(vals) - 1.0) > 0.002:
        return False
    for k in ("large_up", "large_dn"):
        v = shadow.get(k)
        if v is not None and _unit(v) is None:
            return False
    db = shadow.get("deadband_pct")
    return db is None or (_f(db) is not None and _f(db) >= 0)


def _graduation_ok(entry: dict) -> bool:
    """Evidence, when carried, must earn the verdict whole:
    corrupt/partial evidence blocks substitution exactly as
    contradicting evidence does. Absent evidence keeps the
    legacy shape (the runner always carries it). A battery
    block carried beside a graduated claim is a contradiction
    whatever its firm stamp says — the runner only attaches
    one when it is holding the horizon in shadow."""
    if entry.get("graduated") is not True or _has_dissent(
            entry, ("graduated", "fields", "meta", "shadow",
                    "graduation", "battery")):
        return False
    battery = entry.get("battery")
    if battery is not None and not (
            isinstance(battery, dict)
            and battery.get("firm") is False
            and not _has_dissent(battery, ("firm",))):
        return False
    grad = entry.get("graduation")
    if grad is None:
        return True
    if not isinstance(grad, dict) or _has_dissent(grad, (
            "n", "min_n", "ece", "max_ece", "battery_block")) \
            or grad.get("battery_block") is not None:
        return False
    n, min_n = _count(grad.get("n")), _count(grad.get("min_n"))
    ece, max_ece = _f(grad.get("ece")), _f(grad.get("max_ece"))
    return not (n is None or not min_n or n < min_n
                or ece is None or max_ece is None
                or not 0.0 <= ece <= 1.0
                or not 0.0 < max_ece <= 1.0 or ece > max_ece)


def _clean_stamp(v):
    """A version/stamp the writer can produce: short identifier
    charset or a parseable timestamp; secret dress is absent
    from the stored record, not just the card (round10)."""
    if type(v) is not str or not v or len(v) > 64:
        return None
    # Honest names survive (round12): session_* registry
    # names, pin_bar, token_count, fencing_token,
    # sweep_index, planned_targets and the literal
    # <redacted> marker are not credential statements.
    if v == "<redacted>" or v in (
            "pin_bar", "token_count", "fencing_token",
            "sweep_index", "planned_targets"):
        return v
    import re as _re0
    if _re0.fullmatch(r"session_[a-z0-9_]+", v):
        return v
    if _bare15(v) or _secret16(v):
        return None
    for _dec in [*_decoded_forms(v), *_decoded15(v),
                 *_decoded16(v)]:
        _dc = "".join(c for c in _dec.lower() if c.isalnum())
        if any(w in _dc for w in (
                "password", "passcode", "secret", "credential",
                "apikey", "privatekey")):
            return None
    import re as _re
    if _re.match(r"(?i)(sk-|ghp_|github_pat_|akia|xox[baprs]-"
                 r"|eyj|api[_-]?key|secret|token|password"
                 r"|credentials?|otp|pin|auth|jwt|bearer|cookie"
                 r"|session|private|mnemonic|passwd|pwd)", v):
        return None
    if _re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+\-]*", v) \
            and (any(c in v for c in "._-") or len(v) <= 12):
        return v
    try:
        ts = pd.Timestamp(v)
    except Exception:  # noqa: BLE001
        return None
    return v if not pd.isna(ts) else None


def _sanitize_record(value, depth=0):
    """Deep-copy evidence for the journal with every string
    cleaned: a secret nested in graduation/battery evidence
    rode the stored record whole (round10)."""
    if depth > 6:
        return None
    if type(value) is dict:
        return {_clean_text(k, 80): _sanitize_record(v, depth + 1)
                for k, v in value.items()
                if type(k) is str}
    if type(value) in (list, tuple):
        return [_sanitize_record(v, depth + 1) for v in value]
    if type(value) is str:
        return _clean_text(value, 200)
    if type(value) in (int, float, bool) or value is None:
        return value
    return None


def _apply_trained(out: dict, entry: dict | None,
                   close: Any = None) -> None:
    """F2: fold one horizon's trained estimate into its F1 block.

    GRADUATED (the live probability book has earned it — see
    forecast/trained.py): the trained fields replace the
    estimation keys WHOLE.  Nothing is field-blended: direction,
    point, interval, excursions, probabilities and method all
    come from the one source, and the block says which.  The
    ensemble disagreement (a fact about the ranker, not about
    either estimator) is preserved.

    NOT graduated: F1's fields stand untouched and the trained
    probabilities ride as ``trained_shadow`` — journaled, resolved
    into the probability book, rendered nowhere — until the book
    graduates the horizon.

    Corrupt fields/evidence never substitute: F1 stands, the
    record says graduated=False and names the rejection."""
    if type(entry) is not dict:
        return
    meta = entry.get("meta")
    meta = meta if type(meta) is dict else {}
    fields = entry.get("fields")
    effective = _graduation_ok(entry) and _trained_fields_ok(fields)
    close_v = _f(close)
    if effective and close_v is not None and close_v > 0:
        # The block must price THIS instrument at THIS close:
        # a foreign-scale point (100 against a 4000 close)
        # substituted whole because every field was internally
        # consistent on its own scale (round7). The producer
        # derives point/move from close exactly, so coherence
        # is checkable to rounding.
        point = _f(fields.get("point_price"))
        move_pct = _f(fields.get("expected_move_pct"))
        move_usd = _f(fields.get("expected_move_usd"))
        if point is None or move_pct is None or move_usd is None \
                or abs((point / close_v - 1.0) * 100.0
                       - move_pct) > 0.05 \
                or abs((point - close_v) - move_usd) > max(
                    0.2, close_v * 0.0005):
            effective = False
        _bar = fields.get("barriers") if type(
            fields.get("barriers")) is dict else None
        if effective and _bar is not None:
            _bf, _ba = _f(_bar.get("fav")), _f(_bar.get("adv"))
            # The race must straddle THIS close: a fav barrier
            # already below spot (up) is a race already won.
            if _bf is None or _ba is None or (
                    _is(_bar.get("side"), "up")
                    and not _ba < close_v - 0.05 < _bf - 0.1) or (
                    _is(_bar.get("side"), "dn")
                    and not _bf < close_v - 0.05 < _ba - 0.1):
                effective = False
    out["trained"] = {
        "version": _clean_stamp(meta.get("version")),
        "trained_at": _clean_stamp(meta.get("trained_at")),
        "trained_through": _clean_stamp(
            meta.get("trained_through")),
        "graduated": effective,
        # Completion-04: the graduation EVIDENCE rides the record
        # — the live book's numbers behind the verdict (n / ECE /
        # gates, from ProbabilityBook.graduated) and the latest
        # F3 battery slice for the horizon when it bears on the
        # standing (a firm outside_band block names itself here).
        # A record that says "graduated" (or not) without its
        # evidence is a claim; with it, it is a measurement.
        "graduation": _sanitize_record(entry.get("graduation")),
        "battery": _sanitize_record(entry.get("battery")),
    }
    if entry.get("graduated") is True and not effective:
        out["trained"]["rejected_reason"] = (
            "trained fields/graduation evidence failed validation")
    if effective:
        disagreement = out.get("disagreement")
        # Deep copy: mutating the entry after validation must
        # not rewrite the validated outlook (aliasing, round6).
        for key, value in copy.deepcopy(fields).items():
            out[key] = value
        if type(out.get("scenario")) is str:
            out["scenario"] = _clean_text(out["scenario"], 200)
        for _stamp in ("trained_at", "train_window"):
            if _stamp in out:
                out[_stamp] = _clean_stamp(out[_stamp])
        out["disagreement"] = disagreement
    elif _shadow_ok(entry.get("shadow")):
        out["trained_shadow"] = copy.deepcopy(entry["shadow"])


def horizon_outlook(*, horizon: int, up_rank: float | None,
                    dn_rank: float | None, close: float | None,
                    atr: float | None, samples: list,
                    h1: pd.DataFrame | None,
                    disagreement: float | None,
                    trained_entry: dict | None = None,
                    _samples_snapshotted: bool = False) -> dict:
    """One horizon's outlook: F1 empirical estimation, with the
    F2 trained estimate folded in per _apply_trained when the
    runner supplies one."""
    out = _horizon_outlook_f1(
        horizon=horizon, up_rank=up_rank, dn_rank=dn_rank,
        close=close, atr=atr,
        samples=(samples if _samples_snapshotted
                 else _snapshot_samples(samples)), h1=h1,
        disagreement=disagreement, _snapshotted=True)
    _apply_trained(out, trained_entry, close=close)
    return out


def _horizon_outlook_f1(*, horizon: int, up_rank: float | None,
                        dn_rank: float | None, close: float | None,
                        atr: float | None, samples: list,
                        h1: pd.DataFrame | None,
                        disagreement: float | None,
                        _snapshotted: bool = False) -> dict:
    """F1 estimation proper.  Every estimated field is None with
    ``unavailable_reason`` set when the data cannot carry it."""
    out: dict[str, Any] = {
        "direction": None, "point_price": None, "interval": None,
        "expected_move_usd": None, "expected_move_pct": None,
        "fav_excursion_usd": None, "adv_excursion_usd": None,
        "disagreement": disagreement,
        "probabilities": {"state": "uncalibrated",
                          "reason": "no resolved forecasts yet"},
        "method": "unavailable", "n": 0, "deadband_pct": None,
        "barriers": None, "scenario": None, "invalidation": None,
        "unavailable_reason": None,
    }
    close = _f(close)
    atr = _f(atr)
    if atr is not None and atr <= 0:
        atr = None
    _dis = _f(disagreement)
    # Leans live in [-1, 1]; their stdev cannot exceed 1.
    out["disagreement"] = _dis if _dis is not None \
        and 0.0 <= _dis <= 1.0 else None
    if close is None or close <= 0:
        out["unavailable_reason"] = "no scored close"
        return out
    if close < 100.0 or close > 20000.0:
        # Foreign-scale close (EURUSD ~1.08, BTC ~97000) with
        # scaled samples minted a gold outlook (round9/13).
        out["unavailable_reason"] = "close is not gold scale"
        return out
    if atr is not None and atr > 0.25 * close:
        atr = None  # ATR wider than a quarter of price: no race
    dom_dir, dom_rank = _dominant(up_rank, dn_rank)
    if dom_dir is None:
        # Unscored stays unscored (the E2 rule): never dressed as
        # an unconditional outlook the ensemble never made.
        out["unavailable_reason"] = \
            "horizon unscored — no ensemble ranks"
        out["probabilities"] = {
            "state": "uncalibrated", "reason": "horizon unscored"}
        return out
    dom_band = band_for_rank(dom_rank) if dom_rank is not None \
        else None
    cond_pool = _band_pool(samples, horizon, dom_dir, dom_band,
                           _snapshotted=_snapshotted) \
        if dom_dir and dom_band else []

    # ── estimation sample: band-conditional, else unconditional ──
    est: dict | None = None
    method = "unavailable"
    cond_arrays = _pool_arrays(cond_pool)
    if len(cond_arrays["ret_pct"]) >= MIN_BAND_N:
        est, method = cond_arrays, "band_conditional"
    else:
        # Foreign-scale frame (EURUSD ~1.08) against a gold
        # close: its excursions are another instrument's
        # dollars. Scale must agree with the scored close.
        scale_ok = False
        if h1 is not None and isinstance(
                getattr(h1, "columns", None), pd.Index) \
                and "close" in h1.columns \
                and h1["close"].dtype.kind in "fiu":
            med = float(np.nanmedian(
                h1["close"].to_numpy(dtype=float))) \
                if len(h1) else float("nan")
            scale_ok = np.isfinite(med) and med > 0 \
                and 0.5 <= med / close <= 2.0
        uncond = forward_outcomes(h1, horizon) \
            if scale_ok else {"ret_pct": np.zeros(0)}
        if len(uncond["ret_pct"]) >= MIN_UNCOND_N:
            est, method = uncond, "unconditional_h1"
    if est is None or len(est["ret_pct"]) == 0 \
            or len(est.get("run_up", [])) == 0 \
            or len(est.get("run_dn", [])) == 0:
        out["unavailable_reason"] = (
            f"thin history: band sample "
            f"{len(cond_arrays['ret_pct'])} valid of "
            f"{len(cond_pool)} (< {MIN_BAND_N}) and "
            f"unconditional sample below "
            f"{MIN_UNCOND_N}")
        out["probabilities"] = _probabilities(
            cond_pool, deadband=None,
            prior_pool=_horizon_pool(
                samples, horizon, _snapshotted=_snapshotted))
        return out

    ret = est["ret_pct"]
    sd = float(np.std(ret))
    # Deadband floor: identical returns give sd=0, and a 0.01%
    # mean then read as a certain directional call (round8).
    deadband = max(DEADBAND_SIGMA * sd, 0.02)
    mean_ret = float(np.mean(ret))
    if mean_ret > deadband:
        direction = "UP"
    elif mean_ret < -deadband:
        direction = "DOWN"
    else:
        direction = "NEUTRAL"
    eff_dir = direction.lower() if direction in ("UP", "DOWN") \
        else (dom_dir or "up")
    lo_q = (1.0 - INTERVAL_COVERAGE) / 2.0
    q_lo, q_hi = np.quantile(ret, [lo_q, 1.0 - lo_q])
    fav_src = est["run_up"] if eff_dir == "up" else est["run_dn"]
    adv_src = est["run_dn"] if eff_dir == "up" else est["run_up"]
    point = close * (1.0 + mean_ret / 100.0)
    if float(np.mean(fav_src)) > close \
            or float(np.mean(adv_src)) > close \
            or not all(np.isfinite(v) for v in (
            point, sd, deadband, mean_ret,
            float(np.mean(fav_src)), float(np.mean(adv_src)),
            close * (1.0 + float(q_lo) / 100.0),
            close * (1.0 + float(q_hi) / 100.0))) or point <= 0:
        # An excursion larger than the instrument itself is
        # foreign-scale evidence (round8).
        # Corrupt magnitudes (ret 1e308) overflowed the mean
        # into an inf point price — absent, never rendered.
        out["unavailable_reason"] = "corrupt estimation sample"
        out["probabilities"] = _probabilities(
            cond_pool, deadband=None,
            prior_pool=_horizon_pool(
                samples, horizon, _snapshotted=_snapshotted))
        return out
    out.update({
        "direction": direction,
        "point_price": _r(point, 1),
        "interval": {"low": _r(close * (1.0 + float(q_lo) / 100.0), 1),
                     "high": _r(close * (1.0 + float(q_hi) / 100.0), 1),
                     "coverage": INTERVAL_COVERAGE},
        "expected_move_usd": _r(point - close, 1),
        "expected_move_pct": _r(mean_ret, 2),
        "fav_excursion_usd": _r(float(np.mean(fav_src)), 1),
        "adv_excursion_usd": _r(float(np.mean(adv_src)), 1),
        "method": method, "n": int(len(ret)),
        "deadband_pct": _r(deadband, 3),
        "unavailable_reason": None,
    })
    out["probabilities"] = _probabilities(
        cond_pool, deadband, prior_pool=_horizon_pool(
            samples, horizon, _snapshotted=_snapshotted))

    # ── scenario + invalidation: the label machinery's barriers ──
    if atr is not None and atr > 0:
        try:
            spec = spec_for(horizon)
        except KeyError:
            spec = None
        if spec is not None:
            d = 1.0 if eff_dir == "up" else -1.0
            fav_price = close + d * spec.fav_mult * atr
            adv_price = close - d * spec.adv_mult * atr
            if not (np.isfinite(fav_price)
                    and np.isfinite(adv_price)
                    and fav_price > 0 and adv_price > 0
                    and _r(fav_price, 1) != _r(close, 1)
                    and _r(adv_price, 1) != _r(close, 1)
                    and _r(fav_price, 1) != _r(adv_price, 1)):
                # Epsilon ATR: barriers/invalidation rounding
                # onto the close itself is a ready-made
                # invalidation, not a race (round6).
                # ATR wider than the price (or overflow): the
                # adverse barrier sits at/below zero — no such
                # price, so no barriers, never a negative level.
                return out
            out["barriers"] = {
                "fav": _r(fav_price, 1), "adv": _r(adv_price, 1),
                "side": eff_dir,
                "fav_mult": spec.fav_mult, "adv_mult": spec.adv_mult}
            out["invalidation"] = _r(adv_price, 1)
            out["scenario"] = (
                f"{spec.tag} barrier race: favourable "
                f"{fav_price:,.1f} ({spec.fav_mult:g}x ATR) reached "
                f"before adverse {adv_price:,.1f} "
                f"({spec.adv_mult:g}x ATR) within {horizon} H1 bars")
    return out


def _probabilities(cond_pool: list[dict],
                   deadband: float | None,
                   prior_pool: list[dict] | None = None) -> dict:
    """Calibrated probabilities from the band-conditional resolved
    sample — or the honest uncalibrated state.  Direction
    (endpoint sign vs the deadband) and large-move (barrier-race
    labels) are computed and reported SEPARATELY.

    D3: the rates are SHRUNK, not raw frequencies.  A raw 46/46
    one-way band printed as P dn 100% / P up 0% — certainty from
    46 samples.  Each rate is the posterior mean with
    PROB_PRIOR_N pseudo-counts at a prior that blends the
    horizon's unconditional base rate (the full resolved pool at
    this horizon, any band) 50/50 with uniform, so no rate can
    print 0% or 100% while the evidence is finite."""
    if len(cond_pool) < MIN_PROB_N:
        return {"state": "uncalibrated",
                "reason": (f"band sample {len(cond_pool)} "
                           f"< {MIN_PROB_N} resolved forecasts")}

    def _valid_rows(pool):
        # A return at/below -100% is geometrically impossible
        # (price cannot fall through zero) and a magnitude whose
        # variance overflows is corrupt — such rows are absent,
        # labels included, never counted as resolutions.
        rows = []
        for s_ in pool or []:
            if not isinstance(s_, dict):
                continue
            v = s_.get("ret_pct")
            if type(v) is not float:
                v = _f(v)
            if v is None or not math.isfinite(v) \
                    or v <= -100.0 or abs(v) > 1e6:
                continue
            rows.append((v, s_))
        return rows

    valid = _valid_rows(cond_pool)
    ret = np.array([v for v, _s in valid], dtype=float)
    if len(ret) < MIN_PROB_N:
        return {"state": "uncalibrated",
                "reason": (f"band sample {len(ret)} valid of "
                           f"{len(cond_pool)} realized returns "
                           f"(< {MIN_PROB_N})")}
    db_v = _f(deadband)
    if db_v is not None and db_v < 0:
        db_v = None
    sd = float(np.std(ret))
    if not np.isfinite(sd):
        return {"state": "uncalibrated",
                "reason": "band sample returns overflow"}
    db = db_v if db_v is not None else DEADBAND_SIGMA * sd
    # Same floor as estimation (round9): identical 0.01%
    # returns with sd=0 read as 90% calibrated up when the
    # estimation deadband was absent (thin band path).
    db = max(db, 0.02)
    n = int(len(ret))
    up_c = int(np.sum(ret > db))
    dn_c = int(np.sum(ret < -db))
    neutral_c = n - up_c - dn_c
    def _race_labels(rows):
        # A both-races-won row is impossible evidence: absent
        # from BOTH counts, not counted in each (round8).
        ups, dns = [], []
        for _v, s_ in rows:
            yu, yd = s_.get("y_up"), s_.get("y_dn")
            # perf22c: exact-int labels inline (label01's
            # own exact path); dress keeps label01 whole.
            if type(yu) is int:
                yu = yu if yu in (0, 1) else None
            else:
                yu = label01(yu)
            if type(yd) is int:
                yd = yd if yd in (0, 1) else None
            else:
                yd = label01(yd)
            if yu == 1 and yd == 1:
                continue
            if yu is not None:
                ups.append(yu)
            if yd is not None:
                dns.append(yd)
        return ups, dns
    y_up, y_dn = _race_labels(valid)
    lu_c = int(sum(y_up))
    ld_c = int(sum(y_dn))

    def _prior(base: float | None, uniform: float) -> float:
        # No base pool at all: the prior is uniform alone.
        return uniform if base is None else 0.5 * base + 0.5 * uniform

    prior_valid = _valid_rows(prior_pool)
    prior_rets = np.array([v for v, _s in prior_valid], dtype=float)
    if len(prior_rets):
        base_up = float(np.mean(prior_rets > db))
        base_dn = float(np.mean(prior_rets < -db))
        base_fl = float(np.mean(np.abs(prior_rets) <= db))
    else:
        base_up = base_dn = base_fl = None
    prior_y_up, prior_y_dn = _race_labels(prior_valid)
    base_lu = float(np.mean(prior_y_up)) if prior_y_up else None
    base_ld = float(np.mean(prior_y_dn)) if prior_y_dn else None

    def _shrunk(count: int, total: int, prior: float) -> float:
        return _r((count + PROB_PRIOR_N * prior)
                  / (total + PROB_PRIOR_N), 4)

    large_up = (_shrunk(lu_c, len(y_up), _prior(base_lu, 0.5))
                if len(y_up) >= MIN_PROB_N else None)
    large_dn = (_shrunk(ld_c, len(y_dn), _prior(base_ld, 0.5))
                if len(y_dn) >= MIN_PROB_N else None)
    if large_up is not None and large_dn is not None \
            and large_up + large_dn > 1.0:
        # Mutually exclusive races cannot both be near-
        # certain: both-won labels stated an impossible
        # joint distribution (round6).
        large_up = large_dn = None
    return {
        "state": "calibrated", "n": n,
        "up": _shrunk(up_c, n, _prior(base_up, 1.0 / 3.0)),
        "dn": _shrunk(dn_c, n, _prior(base_dn, 1.0 / 3.0)),
        "neutral": _shrunk(neutral_c, n, _prior(base_fl, 1.0 / 3.0)),
        "large_up": large_up,
        "large_dn": large_dn,
        "basis": (
            f"shrunk empirical frequencies of {n} resolved "
            f"forecasts in the current rank band "
            f"(prior: {PROB_PRIOR_N} pseudo-counts toward the "
            f"horizon base rate, blended with uniform)"),
    }


def _utc_naive(ts):
    """One instant in the naive-UTC convention (round13):
    an offset-dressed stamp converts by its offset, never
    strips it — stripping admitted future samples/bars."""
    if ts is None or pd.isna(ts):
        return ts
    if ts.tzinfo is not None:
        return ts.tz_convert("UTC").tz_localize(None)
    return ts


def build_outlook(*, ranks: dict, close: float | None,
                  atr: float | None, samples: list,
                  h1: pd.DataFrame | None,
                  model_probs: Any = None,
                  created: str | None = None,
                  data_cutoff: str | None = None,
                  model_version: Any = None,
                  feature_set: Any = None,
                  trained: dict | None = None) -> dict:
    """The whole outlook block for one journaled forecast record.

    ``ranks`` is the record's journaled shape ``{str(h): {"up",
    "dn"}}``; ``samples`` is the calibration state's resolved-
    sample ring; ``model_probs`` the forecaster's per-model raw
    probabilities for the scored row (disagreement only).
    ``trained`` (F2, optional) is the trained estimator's
    per-horizon output ``{"version", "trained_at",
    "trained_through", "horizons": {str(h): entry}}`` — see
    _apply_trained for how an entry folds in.  Without it the
    block is exactly the F1 block."""
    horizons: dict[str, Any] = {}
    expiry: dict[str, Any] = {}
    # Snapshot mutable inputs once: a flipping dict/list must
    # not state one thing at validation and another at use.
    _ranks_raw15 = ranks
    ranks = _stored_map15(ranks)
    ranks = ranks or {}
    # Generator samples materialize once (round10); stored
    # sample items only.
    _pin16 = _pin_vocab16()
    try:
        samples = _snapshot_samples(samples)
    finally:
        _restore_vocab16(_pin16)
    model_version = _clean_stamp(model_version)
    feature_set = _clean_stamp(feature_set)
    created_invalid = created not in (None, "") \
        and type(created) is not str
    if type(created) is not str:
        created = None
    # A non-string cutoff stays for the invalid-cutoff path
    # below (unavailable naming it), never silently absent.
    # data_cutoff is ENFORCED, not decorative: the estimation
    # reads only bars at/before it, only samples resolved by it,
    # and no trained artifact trained through after it. An
    # unparseable cutoff admits nothing — every horizon reports
    # unavailable naming the cutoff, never a silent full read.
    cutoff = None
    cutoff_invalid = False
    if data_cutoff not in (None, ""):
        if isinstance(data_cutoff, (bool, int, float, np.bool_)):
            cutoff_invalid = True
        else:
            try:
                cutoff = pd.Timestamp(data_cutoff)
            except Exception:  # noqa: BLE001
                cutoff = None
            if cutoff is None or pd.isna(cutoff):
                cutoff, cutoff_invalid = None, True
    if cutoff is not None and created not in (None, ""):
        try:
            created_ts = pd.Timestamp(created)
        except Exception:  # noqa: BLE001
            created_ts = None
        if created_ts is not None and not pd.isna(created_ts):
            a, b = _utc_naive(created_ts), _utc_naive(cutoff)
            if a < b:
                cutoff, cutoff_invalid = None, True
    # ``created`` is the decision instant even when no explicit
    # cutoff rides along: future/unresolved samples, future h1
    # bars and a trained artifact from after it are look-ahead
    # either way (round7). Expiry still keys on the explicit
    # cutoff only.
    enforce = cutoff
    if created_invalid:
        cutoff_invalid = True
    if enforce is None and not cutoff_invalid \
            and created not in (None, ""):
        try:
            created_ts = pd.Timestamp(created)
        except Exception:  # noqa: BLE001 — unparseable clock
            created_ts = None
        if created_ts is None or pd.isna(created_ts):
            # An unparseable created is a forged clock: it
            # admitted future samples as evidence (round8).
            cutoff_invalid = True
        else:
            enforce = created_ts
    eff_h1, eff_samples = h1, samples
    if enforce is not None:
        cutoff = enforce
        if h1 is not None and not isinstance(
                getattr(h1, "index", None), pd.DatetimeIndex):
            eff_h1 = None  # cutoff unenforceable: no estimation
        if h1 is not None and len(h1) \
                and isinstance(h1.index, pd.DatetimeIndex):
            idx = h1.index
            if idx.tz is not None:
                cut = cutoff if cutoff.tzinfo is not None \
                    else cutoff.tz_localize("UTC")
                eff_h1 = h1[idx <= cut.tz_convert(idx.tz)]
            else:
                eff_h1 = h1[idx <= _utc_naive(cutoff)]
        if isinstance(samples, list):
            kept = []
            for s_ in samples:
                # A sample counts at the cutoff only when its
                # stamp proves it was not unresolved then: a
                # missing/unparseable stamp is unprovable and
                # absent. (Ring stamps after the cutoff keep
                # the prior bookkeeping semantics: the ring
                # only ever holds resolved samples.)
                bt = hh = None
                if isinstance(s_, dict) \
                        and type(s_.get("bar_time")) is str \
                        and s_["bar_time"]:
                    try:
                        bt = pd.Timestamp(s_["bar_time"])
                        hh = _canon_horizon(s_.get("horizon"))
                    except Exception:  # noqa: BLE001
                        bt, hh = None, None
                if bt is None or pd.isna(bt) or hh is None:
                    continue
                a, b = _utc_naive(bt), _utc_naive(cutoff)
                # Resolved by the cutoff only: a sample stamped
                # AFTER it (future) or still unresolved then is
                # look-ahead, never conditioning evidence.
                if a + pd.Timedelta(hours=hh) <= b:
                    kept.append(s_)
            eff_samples = kept
    trained_horizons = (trained or {}).get("horizons") \
        if type(trained) is dict else {}
    trained_horizons = _canonical_map(trained_horizons)
    # One trained entry/fields object aliased across horizons
    # graduated every clock from a single estimate (round9):
    # first horizon keeps it, the rest state nothing trained.
    _seen_trained: set[int] = set()
    for _h in sorted(trained_horizons):
        _entry = trained_horizons[_h]
        _ids = {id(_entry)}
        if type(_entry) is dict:
            _ids.add(id(_entry.get("fields")))
        if _ids & _seen_trained:
            trained_horizons[_h] = None
        else:
            _seen_trained |= _ids
    if cutoff is not None and isinstance(trained, dict):
        try:
            through = pd.Timestamp(trained.get("trained_through")) \
                if type(trained.get("trained_through")) is str \
                else None
        except Exception:  # noqa: BLE001
            through = None
        if through is None or pd.isna(through):
            trained_horizons = {}  # unproven: may train on future
        else:
            a, b = _utc_naive(through), _utc_naive(cutoff)
            if a > b:
                trained_horizons = {}  # trained on future bars
    if enforce is not None and data_cutoff in (None, ""):
        cutoff = None  # expiry keys on the explicit cutoff
    rank_map = _canonical_map(ranks)
    _respelled = _respelled_horizons(ranks) | _respelled_horizons(
        (trained or {}).get("horizons")
        if type(trained) is dict else None) \
        | _ambiguous_horizons(ranks) | _ambiguous_horizons(
            (trained or {}).get("horizons")
            if type(trained) is dict else None)
    if len(ranks) > 256:
        # Junk flood past any honest rank map (round13):
        # dissent buried in thousands of keys is not scanned
        # into agreement — every clock refuses.
        _respelled |= set(_canonical_map(ranks))
    if not rank_map and not trained_horizons:
        # A lone respelled clock states nothing at all
        # (round6); beside canonical clocks it is a dissent
        # that must surface unavailable (round10/11).
        _respelled = set()
    _rank_synonyms = {
        "up", "dn", "down", "long", "short", "bull", "bear",
        "bullish", "bearish", "uprank", "dnrank", "downrank",
        "rankup", "rankdn", "rankdown", "u", "d"}
    for h in sorted(set(rank_map) | _respelled):
        pair = rank_map.get(h)
        _pair_raw15 = pair
        pair = _stored_map15(pair) or {}
        if any(type(k) is str and k not in ("up", "dn")
               and "".join(c for c in k.lower()
                           if c.isalnum()) in _rank_synonyms
               for k in pair) or _has_dissent(
                _pair_raw15, ("up", "dn")):
            # A contradictory synonym twin beside the canonical
            # pair ("down": 99 beside "dn": 5) was silently
            # ignored while the pair rendered (round11).
            _respelled = _respelled | {h}
        entry = trained_horizons.get(h)
        if h in _respelled:
            # Synonym/compound horizon key: the clock is
            # present but respelled — unavailable naming it,
            # never silently dropped (round10).
            ho = horizon_outlook(
                horizon=h, up_rank=None, dn_rank=None,
                close=close, atr=None, samples=[], h1=None,
                disagreement=None)
            ho["unavailable_reason"] = (
                "respelled horizon key — estimation refused")
            ho["probabilities"] = {
                "state": "uncalibrated",
                "reason": "respelled horizon key"}
            horizons[str(h)] = ho
        elif cutoff_invalid:
            ho = horizon_outlook(
                horizon=h, up_rank=None, dn_rank=None, close=close,
                atr=None, samples=[], h1=None, disagreement=None)
            ho["unavailable_reason"] = (
                "invalid data_cutoff — estimation refused")
            ho["probabilities"] = {
                "state": "uncalibrated",
                "reason": "invalid data_cutoff"}
            horizons[str(h)] = ho
        else:
            horizons[str(h)] = horizon_outlook(
                horizon=h, up_rank=pair.get("up"),
                dn_rank=pair.get("dn"), close=close, atr=atr,
                samples=eff_samples, h1=eff_h1,
                disagreement=_disagreement(model_probs, h),
                trained_entry=entry,
                _samples_snapshotted=True)
        expiry[str(h)] = (str(cutoff + pd.Timedelta(hours=h))
                          if cutoff is not None else None)
    graduated = [key for key, ho in horizons.items()
                 if _is(ho.get("method"), TRAINED_METHOD)]
    block: dict[str, Any] = {
        "method": TRAINED_METHOD if graduated else OUTLOOK_METHOD,
        "created": _clean_stamp(created),
        "data_cutoff": _clean_stamp(data_cutoff)
        if type(data_cutoff) is str else None,
        "model_version": model_version,
        "feature_set": feature_set,
        "interval_coverage": INTERVAL_COVERAGE,
        "point_estimator": (
            "trained median (0.5 quantile) on graduated horizons; "
            "mean of the estimation sample elsewhere"
            if graduated else "mean of the estimation sample"),
        "expiry": expiry,
        "horizons": horizons,
    }
    if type(trained) is dict and trained:
        block["trained"] = {
            "version": _clean_stamp(trained.get("version")),
            "trained_at": _clean_stamp(trained.get("trained_at")),
            "trained_through": _clean_stamp(
                trained.get("trained_through")),
            "graduated_horizons": graduated,
        }
    return block


# ── rendering (deterministic text; no LLM anywhere) ─────────────


def _coherent_direction(ho: Any) -> str | None:
    """The stated direction when the stated move agrees with
    it (round7): an UP call carrying a -25% expected move (or
    a DOWN carrying +25%) is a forged/incoherent block — it
    must not render as a call, fake a horizons split, or
    oppose the ranks. 0.01 slack for estimator rounding;
    NEUTRAL must sit inside its stated deadband when carried."""
    if type(ho) is not dict or _has_dissent(ho, (
            "direction", "point_price", "interval",
            "expected_move_usd", "expected_move_pct",
            "fav_excursion_usd", "adv_excursion_usd",
            "disagreement", "probabilities", "method", "n",
            "deadband_pct", "barriers", "scenario",
            "invalidation", "unavailable_reason", "trained",
            "trained_shadow", "trained_at", "train_window")):
        return None
    direction = ho.get("direction")
    if not any(_is(direction, d) for d in ("UP", "DOWN", "NEUTRAL")):
        return None
    move = _f(ho.get("expected_move_pct"))
    if move is None:
        return None
    if direction == "UP" and move < -0.01:
        return None
    if direction == "DOWN" and move > 0.01:
        return None
    if direction == "NEUTRAL":
        db = _f(ho.get("deadband_pct"))
        if db is not None and abs(move) > db + 0.01:
            return None
    return direction


def horizon_line(tag: str, ho: dict,
                 close: float | None = None) -> str:
    """One horizon's outlook in plain trader language, numbers
    first.  An unavailable horizon says so and why.  The line
    also carries what the output standard requires beyond the
    numbers: ensemble disagreement (or its honest absence), the
    scenario + invalidation behind the call, and — when the
    spot is known — a flag when the whole interval sits on one
    side of spot (an extreme call, not an ordinary range)."""
    if type(ho) is not dict or not any(
            _is(ho.get("direction"), d)
            for d in ("UP", "DOWN", "NEUTRAL")):
        reason = ho.get("unavailable_reason") \
            if type(ho) is dict else None
        return (f"{_clean_text(tag, 16)} outlook unavailable — "
                f"{_clean_text(reason) if reason else 'no data'}")
    iv = ho.get("interval") if type(
        ho.get("interval")) is dict else {}
    _nums = [_f(ho.get(k)) for k in (
        "point_price", "expected_move_usd", "expected_move_pct",
        "fav_excursion_usd", "adv_excursion_usd")]
    _iv = [_f(iv.get("low")), _f(iv.get("high")),
           _f(iv.get("coverage"))]
    if any(v is None for v in _nums + _iv) or _nums[0] <= 0 \
            or not 0 < _iv[0] <= _iv[1] \
            or not _iv[0] - 0.11 <= _nums[0] <= _iv[1] + 0.11 \
            or _coherent_direction(ho) is None \
            or (_nums[2] > 0.01 and _nums[1] < 0) \
            or (_nums[2] < -0.01 and _nums[1] > 0) \
            or abs(_iv[2] - INTERVAL_COVERAGE) > 1e-9 \
            or _nums[3] < 0 or _nums[4] < 0 \
            or _nums[3] > _nums[0] - _nums[1] \
            or _nums[4] > _nums[0] - _nums[1] \
            or _iv[0] < 0.5 * (_nums[0] - _nums[1]) \
            or _iv[1] > 2.0 * (_nums[0] - _nums[1]) \
            or _nums[0] - _nums[1] <= 0 \
            or abs(_nums[1] / (_nums[0] - _nums[1]) * 100.0
                   - _nums[2]) > 0.05 \
            or (_f(close) is not None and _f(close) > 0 and (
                abs((_nums[0] - _f(close)) - _nums[1])
                > max(0.2, _f(close) * 0.0005))):
        # Point/move/close must price one instrument: a point
        # at 8000 with a +100 (+2.5%) move off a 4000 close
        # rendered as a call (round8).
        # String/bool/None fields crashed formatting or printed
        # as a forecast no estimator stated.
        return f"{_clean_text(tag, 16)} outlook unavailable — corrupt fields"
    ho = {**ho, "point_price": _nums[0],
          "expected_move_usd": _nums[1],
          "expected_move_pct": _nums[2],
          "fav_excursion_usd": _nums[3],
          "adv_excursion_usd": _nums[4]}
    iv = {"low": _iv[0], "high": _iv[1], "coverage": _iv[2]}
    line = (
        f"{_clean_text(tag, 16)} {ho['direction']} → "
        f"{ho['point_price']:,.1f} · "
        f"range {iv.get('low'):,.1f}–{iv.get('high'):,.1f} "
        f"({int(round(float(iv.get('coverage') or 0) * 100))}%) · "
        f"move {ho['expected_move_usd']:+,.1f} "
        f"({ho['expected_move_pct']:+.2f}%) · "
        f"fav +{ho['fav_excursion_usd']:,.0f} / "
        f"adv −{ho['adv_excursion_usd']:,.0f}")
    probs = ho.get("probabilities") if type(
        ho.get("probabilities")) is dict else {}
    if _is(probs.get("state"), "calibrated") and _probs_ok(probs):
        def _pct(v):
            # 0.995 printed "100%" certainty, 0.003 printed
            # "0%" impossibility (round10): a non-extreme
            # probability never prints as either extreme.
            n = round(float(v) * 100)
            return max(1, min(99, n)) if 0.0 < float(v) < 1.0 \
                else n
        line += (f" · P up {_pct(probs['up'])}% "
                 f"· dn {_pct(probs['dn'])}% "
                 f"· flat {_pct(probs['neutral'])}%")
        if probs.get("large_up") is not None \
                and probs.get("large_dn") is not None:
            line += (f" · large-up {_pct(probs['large_up'])}% / "
                     f"large-dn {_pct(probs['large_dn'])}%")
        line += f" (n={probs['n']})"
    # D5: ensemble disagreement — the spread across the models,
    # or its honest absence when only aggregate ranks exist.
    dis = _f(ho.get("disagreement"))
    if dis is not None and 0.0 <= dis <= 1.0:
        _dis_txt = f"{dis:.2f}"
        if _dis_txt == "1.00" and dis < 1.0:
            _dis_txt = "0.99"
        if _dis_txt == "0.00" and dis > 0.0:
            _dis_txt = "0.01"
        line += f" · disagreement {_dis_txt}"
    else:
        line += " · disagreement n/a — aggregate ranks only"
    # D4: an interval entirely below (or above) spot is an
    # extreme call — flag it on the line, don't let it pass as
    # an ordinary range.
    close_v = _f(close)
    if close_v is not None and close_v > 0:
        if iv["high"] < close_v:
            line += " ⚠ whole interval below spot"
        elif iv["low"] > close_v:
            line += " ⚠ whole interval above spot"
    # D5: scenario + invalidation — the label machinery's
    # barriers, the condition that would prove the call wrong.
    scenario = ho.get("scenario")
    if type(scenario) is str and scenario:
        line += f" · {_clean_text(scenario, 200)}"
        inv = _f(ho.get("invalidation"))
        _spot = _f(close)
        if inv is not None and inv > 0 and (
                0.5 * _nums[0] <= inv <= 2.0 * _nums[0]) and (
                (_is(ho.get("direction"), "UP")
                 and inv < _nums[0]
                 and (_spot is None or inv < _spot))
                or (_is(ho.get("direction"), "DOWN")
                    and inv > _nums[0]
                    and (_spot is None or inv > _spot))
                or _is(ho.get("direction"), "NEUTRAL")):
            # Foreign-scale (1.08) or already-crossed
            # invalidation is not a level on this instrument
            # (round10).
            line += f" · invalidates at {inv:,.1f}"
    return line


def _headline_contradiction(horizons: dict,
                            headline: tuple | None) -> str | None:
    """D2: the alert headline against the outlook.  A crossing
    that fires UP while its own horizon reads DOWN (or nothing)
    is a contradiction, not a lead — and so is a crossing every
    other clock opposes.  None when the headline agrees with its
    own horizon (or there is no headline to check)."""
    if headline is None or type(headline) not in (tuple, list) \
            or len(headline) < 3:
        return None
    head_dir = headline[0]
    h = _canon_horizon(headline[1])
    rank = _rank100(headline[2])
    if not (_is(head_dir, "up") or _is(head_dir, "dn")) \
            or h is None or h not in HORIZONS or rank is None:
        return None
    head_out = "UP" if head_dir == "up" else "DOWN"
    opp_out = "DOWN" if head_dir == "up" else "UP"
    tag = tag_for(h)
    cmap = _canonical_map(horizons)
    own = cmap.get(h) or {}
    # Coherent direction only: an UP carrying a -25% move is
    # not agreement, opposition, or a lead (round8).
    own_dir = _coherent_direction(own)
    opp_tags = []
    other_directional = 0
    for key, ho in cmap.items():
        if key == h:
            continue
        if _coherent_direction(ho) in ("UP", "DOWN"):
            other_directional += 1
            if _coherent_direction(ho) == opp_out:
                opp_tags.append(tag_for(key))
    head_txt = (f"big-move rank {_rank_txt(rank)} "
                f"{head_out} @{tag}")
    if own_dir == opp_out:
        return (f"⚠ headline demoted: {head_txt} fired, but {tag} "
                f"reads {own_dir} — the crossing is not the lead")
    if own_dir == head_out:
        # The headline agrees with its own horizon.  Other clocks
        # reading the other way is the horizons-split rule's job,
        # not a headline contradiction.
        return None
    if own_dir == "NEUTRAL":
        tail = (f" and {', '.join(opp_tags)} read {opp_out}"
                if opp_tags else "")
        return (f"⚠ headline demoted: {head_txt} fired, but {tag} "
                f"reads NEUTRAL{tail} — the crossing is not the lead")
    if own_dir is None and opp_tags \
            and len(opp_tags) == other_directional:
        return (f"⚠ headline demoted: {head_txt} fired, but "
                f"{', '.join(opp_tags)} read {opp_out} — the "
                f"crossing is not the lead")
    return None


def _horizons_split_line(horizons: dict) -> str | None:
    """The original split rule: at least one UP and one DOWN call
    beyond their deadbands — name the two most opposed clocks."""
    ups: list[tuple[str, float]] = []
    dns: list[tuple[str, float]] = []
    for h, ho in _canonical_map(horizons).items():
        if type(ho) is not dict:
            continue
        move = _f(ho.get("expected_move_pct"))
        if move is None:
            continue
        tag = tag_for(h)
        if _coherent_direction(ho) == "UP":
            ups.append((tag, move))
        elif _coherent_direction(ho) == "DOWN":
            dns.append((tag, move))
    if not ups or not dns:
        return None
    up_tag = max(ups, key=lambda p: p[1])[0]
    dn_tag = min(dns, key=lambda p: p[1])[0]
    return (f"⚠ horizons split: {up_tag} UP vs {dn_tag} DOWN — "
            f"the clocks disagree across horizons")


def ranks_disagreement_line(horizons: dict,
                            ranks: dict | None) -> str | None:
    """D2/D6: the rank read against the outlook.  On a horizon
    where the dominant rank direction opposes the outlook
    direction, the ranks and the numbers disagree — and the card
    must say so, because the ranks line alone reads as a second
    forecast.  NEUTRAL outlook is not opposition: a rank is a
    percentile, not a direction, so a flat outlook next to a
    high rank is a weak read, not a contradiction."""
    if not ranks:
        return None
    opposed: list[tuple[str, str, str]] = []
    rank_map = _canonical_map(ranks)
    for h in sorted(_canonical_map(horizons)):
        ho = _canonical_map(horizons)[h]
        if _coherent_direction(ho) not in ("UP", "DOWN"):
            continue
        pair = rank_map.get(h)
        if type(pair) is not dict:
            continue
        up, dn = _rank100(pair.get("up")), _rank100(pair.get("dn"))
        if up is None or dn is None or up == dn:
            continue
        rank_dir = "UP" if up > dn else "DOWN"
        if rank_dir != ho["direction"]:
            opposed.append((tag_for(h), rank_dir,
                            str(ho["direction"])))
    if not opposed:
        return None
    groups: dict[tuple[str, str], list[str]] = {}
    for tag, rank_dir, out_dir in opposed:
        groups.setdefault((rank_dir, out_dir), []).append(tag)
    if len(groups) == 1:
        (rank_dir, out_dir), tags = next(iter(groups.items()))
        return (f"⚠ ranks disagree with the outlook: the rank "
                f"read is {rank_dir} on {', '.join(tags)} but the "
                f"outlook reads {out_dir} there — ranks are "
                f"percentiles, not direction")
    parts = [f"{tag} ranks {rank_dir} but reads {out_dir}"
             for tag, rank_dir, out_dir in opposed]
    return ("⚠ ranks disagree with the outlook: "
            + "; ".join(parts)
            + " — ranks are percentiles, not direction")


def contradiction_lines(horizons: dict, headline: tuple | None = None,
                        ranks: dict | None = None) -> list[str]:
    """Every applicable contradiction line, in priority order:
    headline-vs-outlook, then the horizons split, then
    ranks-vs-outlook.  Empty when the outlook is internally
    consistent."""
    lines: list[str] = []
    head = _headline_contradiction(horizons, headline)
    if head:
        lines.append(head)
    split = _horizons_split_line(horizons)
    if split:
        lines.append(split)
    rank_line = ranks_disagreement_line(horizons, ranks)
    if rank_line:
        lines.append(rank_line)
    return lines


def contradiction_line(horizons: dict, headline: tuple | None = None,
                       ranks: dict | None = None) -> str | None:
    """Detection + naming only (narration is F2): the FIRST
    material disagreement, in priority order — headline against
    the outlook, then the horizons split, then the rank read
    against the outlook.  Called with horizons only (the /status
    shape) it is exactly the old split rule.  render_card uses
    contradiction_lines for every applicable line, not just the
    first."""
    for line in contradiction_lines(
            horizons, headline=headline, ranks=ranks):
        return line
    return None


def contradiction_narration(horizons: dict) -> str | None:
    """F2: the split, explained — deterministically, from the
    computed fields only (no LLM, no invented cause).  Which
    horizons oppose and by how much, whether the split is a
    near-vs-far clock split, where ensemble disagreement peaks,
    and which side carries the heavier expected move.  None when
    the horizons do not materially disagree (the same test as
    contradiction_line)."""
    rows: list[tuple[int, str, str, float, float | None]] = []
    for h, ho in _canonical_map(horizons).items():
        if _coherent_direction(ho) not in ("UP", "DOWN"):
            continue
        move = _f(ho.get("expected_move_pct"))
        if move is None:
            continue
        rows.append((h, tag_for(h), str(ho["direction"]), move,
                     _f(ho.get("disagreement"))))
    ups = [r for r in rows if r[2] == "UP"]
    dns = [r for r in rows if r[2] == "DOWN"]
    if not ups or not dns:
        return None
    up_top = max(ups, key=lambda r: r[3])
    dn_top = min(dns, key=lambda r: r[3])
    parts = [
        f"the split in numbers: {up_top[1]} expects "
        f"{up_top[3]:+.2f}% while {dn_top[1]} expects "
        f"{dn_top[3]:+.2f}%"]
    near = [r for r in rows if r[0] <= 24]
    far = [r for r in rows if r[0] >= 168]
    if near and far:
        near_mean = sum(r[3] for r in near) / len(near)
        far_mean = sum(r[3] for r in far) / len(far)
        if (near_mean > 0) != (far_mean > 0):
            parts.append(
                f"it is a clock split — near horizons "
                f"({'/'.join(r[1] for r in near)}) average "
                f"{near_mean:+.2f}% against far horizons "
                f"({'/'.join(r[1] for r in far)}) at "
                f"{far_mean:+.2f}%, so the short clocks and the "
                f"long clocks are reading different moves, not "
                f"the same move at different sizes")
    heavier = up_top if abs(up_top[3]) >= abs(dn_top[3]) else dn_top
    parts.append(
        f"the heavier read is {heavier[1]} {heavier[2]} at "
        f"{heavier[3]:+.2f}% expected")
    spread = [(r[1], r[4]) for r in rows if r[4] is not None]
    if spread:
        tag, val = max(spread, key=lambda p: p[1])
        parts.append(
            f"ensemble disagreement peaks at {tag} ({val:.2f}) — "
            f"the models argue most on that clock")
    return "split read: " + "; ".join(parts) + "."


def _rank_txt(v: float) -> str:
    """Rank hair (round13): 99.6 printed "100", 0.4 printed
    "0" — a non-extreme rank never prints as either extreme."""
    n = round(float(v))
    if n >= 100 and float(v) < 100.0:
        n = 99
    if n <= 0 and float(v) > 0.0:
        n = 1
    return f"{n:.0f}"


def _ranks_aux_line(ranks: dict) -> str:
    parts = []
    for h in sorted(_canonical_map(ranks)):
        pair = _canonical_map(ranks)[h]
        if type(pair) is not dict:
            continue
        up, dn = _rank100(pair.get("up")), _rank100(pair.get("dn"))
        if up is None or dn is None:
            continue
        parts.append(f"{tag_for(h)} up {_rank_txt(up)} "
                     f"/ dn {_rank_txt(dn)}")
    return ("ranks (auxiliary): " + " · ".join(parts)
            + " — percentile ranks, not probabilities")


def _record_line(outlook: dict) -> str | None:
    """D5: the record's provenance in one line — created, data
    cutoff, per-horizon expiry, model + feature versions.  Only
    the fields the block actually carries are named."""
    if not outlook:
        return None
    parts: list[str] = []
    if outlook.get("created"):
        parts.append(f"created {_clean_text(outlook['created'])}")
    if outlook.get("data_cutoff"):
        parts.append(f"cutoff {_clean_text(outlook['data_cutoff'])}")
    expiry = outlook.get("expiry") if isinstance(
        outlook.get("expiry"), dict) else {}
    exp_parts = []
    for h in sorted(_canonical_map(expiry)):
        value = _canonical_map(expiry)[h]
        if value:
            exp_parts.append(
                f"{tag_for(h)} {_clean_text(value)}")
    if exp_parts:
        parts.append("expires " + " · ".join(exp_parts))
    ver = _clean_stamp(outlook.get("model_version"))
    feat = _clean_stamp(outlook.get("feature_set"))
    if ver or feat:
        parts.append("model " + (ver if ver else "?")
                     + (f" ({feat})" if feat else ""))
    if not parts:
        return None
    return "record: " + " · ".join(parts)


def render_card(*, close: float | None, bar_time: Any,
                outlook: dict, ranks: dict,
                headline: tuple | None = None) -> str:
    """The 🔮 forecast card: numbers lead, ranks demoted to one
    auxiliary line, uncalibrated stated once where it applies.

    D1: the headline leads ONLY when it agrees with the outlook
    — a crossing whose own horizon reads the other way (or
    nothing) is demoted to a flagged line below, never the lead.
    D4: the horizons are independent distributions, not one
    path — the card says so.  D5: the record's provenance rides
    the footer."""
    lines = ["🔮 FORECAST — not a trade signal, not an order"]
    close_v = _f(close)
    if close_v is not None and not 100.0 <= close_v <= 20000.0:
        close_v = None  # foreign-scale quote is not XAUUSD
    head = f"XAUUSD {close_v:,.1f} @ {_clean_text(bar_time)}" \
        if close_v is not None and close_v > 0 \
        else f"XAUUSD @ {_clean_text(bar_time)}"
    horizons = (outlook or {}).get("horizons") \
        if type(outlook) is dict else {}
    cmap = _canonical_map(horizons)
    head_ok = False
    head_h = head_rank = None
    if type(headline) in (tuple, list) and len(headline) >= 3 \
            and (_is(headline[0], "up") or _is(headline[0], "dn")):
        head_h = _canon_horizon(headline[1])
        head_rank = _rank100(headline[2])
        own = cmap.get(head_h) or {}
        head_ok = _coherent_direction(own) == (
            "UP" if _is(headline[0], "up") else "DOWN")
    if head_ok and head_rank is not None and head_h in HORIZONS:
        head += (f" — new crossing: big-move rank "
                 f"{head_rank:.0f} "
                 f"{headline[0].upper()} "
                 f"@{tag_for(head_h)}")
    lines.append(head)
    any_uncalibrated = False
    for h in sorted(set(cmap) | _respelled_horizons(horizons)
                    | _ambiguous_horizons(horizons)):
        if h not in cmap:
            lines.append(
                f"{tag_for(h)} outlook unavailable — "
                "respelled horizon key")
            any_uncalibrated = True
            continue
        ho = cmap[h] if type(cmap[h]) is dict else {}
        lines.append(horizon_line(tag_for(h), ho, close=close_v))
        probs = ho.get("probabilities") if type(
            ho.get("probabilities")) is dict else {}
        if not _is(probs.get("state"), "calibrated"):
            any_uncalibrated = True
    for line in contradiction_lines(
            horizons, headline=headline, ranks=ranks):
        lines.append(line)
        # Narration only for the horizons-split line — the
        # headline/ranks lines name their own cause.
        if line.startswith("⚠ horizons split"):
            story = contradiction_narration(horizons)
            if story:
                lines.append(story)
    lines.append(_ranks_aux_line(ranks))
    lines.append(
        "horizons are independent distributions, not one path — "
        "each clock is its own read; a far clock does not have to "
        "continue the near clock's move")
    if any_uncalibrated:
        lines.append(
            "probabilities uncalibrated where no P line shows — "
            "the resolved history in that rank band is still thin")
    method = (outlook or {}).get("method") \
        if type(outlook) is dict else None
    if _is(method, TRAINED_METHOD):
        lines.append(
            f"outlook: {TRAINED_METHOD} — trained estimators on "
            f"graduated horizons (each horizon names its method), "
            f"empirical elsewhere, intervals at "
            f"{INTERVAL_COVERAGE:.0%} nominal coverage")
    elif method is None or _is(method, OUTLOOK_METHOD):
        lines.append(
            f"outlook: {OUTLOOK_METHOD} — empirical distributions, "
            f"intervals at {INTERVAL_COVERAGE:.0%} nominal coverage")
    else:
        # A forged method stamp ("banana") claimed trained
        # estimators on the card (round9); name nothing.
        lines.append(
            "outlook: method unrecognized — empirical "
            f"distributions only, intervals at "
            f"{INTERVAL_COVERAGE:.0%} nominal coverage")
    record_line = _record_line(outlook)
    if record_line:
        lines.append(record_line)
    return "\n".join(lines)


def render_status_lines(outlook: dict) -> list[str]:
    """The /status forecast section's outlook block: the same
    numbers, one line per horizon, indented to the section."""
    if not outlook:
        return []
    lines = ["  outlook (F1 — numbers, not ranks):"]
    horizons = outlook.get("horizons") if type(outlook) is dict \
        else {}
    cmap = _canonical_map(horizons)
    for h in sorted(set(cmap) | _respelled_horizons(horizons)
                    | _ambiguous_horizons(horizons)):
        if h not in cmap:
            lines.append(
                f"    {tag_for(h)} outlook unavailable — "
                "respelled horizon key")
            continue
        lines.append("    " + horizon_line(tag_for(h), cmap[h]))
    split = contradiction_line(horizons)
    if split:
        lines.append("    " + split)
        story = contradiction_narration(horizons)
        if story:
            lines.append("    " + story)
    return lines
