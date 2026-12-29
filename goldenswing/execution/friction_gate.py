"""Entry friction gate (owner ruling 6, 2026-10-23).

A HARD entry refusal at the risk/execution boundary: when the
measured spread exceeds 10% of the proposed order's stop distance
(``spread / stop_distance > 0.10``), the entry is refused.  The
refusal is a fact about transaction cost relative to the risk
being taken — it sits OUTSIDE any judgment or scoring (no score,
floor, regime or bias reading can override or be overridden by
it), and it does NOT kill the setup: the candidate stays alive
for reevaluation when friction normalizes (the runner wires that
per route — the armed plan is never invalidated by this gate,
and the native M5 route holds its dedupe cursor back).

This is a SEPARATE mechanism from:
- the hard-lines cost gate (``cost_gate`` in the confluence
  engine: cost in bps vs a minimum net TP1 R — a setup-quality
  check inside gate_paper_signal / hard_line_check), and
- RiskPool's friction RESERVE (a sizing reserve inside the risk
  pool — capital allocation, not an entry refusal).
Different questions, different names, different reason codes:
this gate's code is ``risk.friction`` (funnel taxonomy category
8 — hard risk veto).

Units: the spread may arrive as a PRICE distance (the live tick
contract: ``tick["spread"] == ask - bid``; see feed/mt5.py) or in
POINTS (MT5 bar convention: the bar ``spread`` column is points,
feed/mt5.py again).  Points are normalized through the
instrument's ``point`` size (SymbolSpec.point — XAUUSDm: 0.001,
3-decimal quotes; the median 240-point bar spread is $0.24)
before any comparison: comparing points against a price-distance
stop without normalization is the classic 100x unit error this
gate exists to never make.

Fail closed: missing, non-finite or non-positive stop distance,
or a spread that cannot be measured from the supplied inputs,
refuses the entry (no crash, no order) — an unmeasurable cost is
not a free pass.
"""
from __future__ import annotations

import base64
import binascii
import html
import json
import math
import numbers
import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, localcontext
from fractions import Fraction

# Geo8: constants exported for readers; judgment reads the
# invariant literals, never these mutable globals — a
# producer "configuring" FRICTION_RATIO_LIMIT must not move
# the owner's bound.
# The owner's bound: refusal is STRICTLY above 0.10 — a ratio of
# exactly 0.10 passes.
FRICTION_RATIO_LIMIT = 0.10

# Dedicated reason code (funnel taxonomy category 8).
FRICTION_REASON_CODE = "risk.friction"

# Absolute epsilon/tiny-price floor (order4a): prices, spreads
# and stop distances below 1e-4 are sub-point junk on this
# instrument (gold point 0.001; the executor's _PRICE_MIN).
# A 0.001 entry with a 1e-6 spread passed the ratio test at
# 0.01 — cost/risk arithmetic on numbers inside quote noise.
_EPSILON_FLOOR = 1e-4
# Exec5: post-init pass floor at the assessor's gold scale
# (1e-5 of ~3700 = 0.037); forged spread 0.001/stop 0.01 passed.
_PASS_FLOOR = 0.037
_PASS_SPREAD_FLOOR = 0.01
# Geo5 envelope: a stop distance / spread beyond half the
# entry price is corrupt geometry (spread 270 on a 2700 stop
# passed at ratio exactly 0.10 on gold).
_DIST_MAX_REL = 0.5


@dataclass(frozen=True)
class FrictionAssessment:
    """One gate reading.  ``refused`` is the verdict; the measured
    fields are what gets journaled — a refusal without its
    measurements is not auditable."""

    refused: bool
    spread_price: float | None = None
    stop_distance: float | None = None
    ratio: float | None = None
    detail: str = ""

    def __post_init__(self):
        # Forged gate result (size4c): FrictionAssessment(
        # refused=False) with no measurements, ratio=10, or
        # refused=0 read as a pass at every consumer checking
        # .refused.  A pass must carry consistent measurements
        # inside the bound; anything else is a refusal.  A
        # refusal's journaled fields are finite-or-absent.
        # Exact type only (geo6): a subclass with a flipping
        # refused property validated as a refusal and read as
        # a pass.  Fields normalize from the stored dict —
        # stored values, never claimed ones.
        # Geo8: exact type via __bases__, not the module
        # global — the global may be rebound mid-judgment
        # (checkpoint construction must still validate).
        if type(self).__bases__ != (object,):
            raise TypeError(
                "FrictionAssessment is exact-type: a subclass "
                "verdict is not a gate reading")
        # dict.get/__setitem__, never stored.get (geo7): a
        # lying dict subclass installed as __dict__
        # claims a pass its stored content denies.
        stored = object.__getattribute__(self, "__dict__")
        try:
            self._validate(stored)
        except Exception:  # noqa: BLE001 - tampered machinery
            # Geo12: a helper rebound mid-judgement to a
            # raising callable must not crash the refusal
            # it is trying to mint a pass around.
            dict.__setitem__(stored, "refused", True)
            detail = dict.get(stored, "detail")
            dict.__setitem__(
                stored, "detail",
                detail[:500] if type(detail) is str
                and detail.isascii()
                and all(32 <= ord(c) < 127 for c in detail)
                and not any(w in detail.lower() for w in (
                    "password", "passcode", "secret", "token",
                    "seed", "mnemonic", "iban", "cvv", "otp"))
                else "gate: judging machinery tampered — "
                     "fail closed, no order")

    def _validate(self, stored):
        # Exact pass check BEFORE normalization (geo10):
        # float-normalizing a Fraction/longdouble hair
        # would launder it across the floor.
        _detail_before = dict.get(stored, "detail")
        if dict.get(stored, "refused") is False and not isinstance(_detail_before, str):
            # Geo13: a descriptor/bytes detail is dissent
            # the gate cannot read -- never a pass.
            dict.__setitem__(stored, "refused", True)
        _dissent_before = None
        if dict.get(stored, "refused") is False:
            _dissent_before = _dissent_text(_detail_before)
            # Exec15a: a secret beside a pass is not a
            # scrub-and-pass; the credential claim refuses.
            if _dissent_before or _has_secret(
                    _detail_before) \
                    or not _pass_consistent(stored):
                dict.__setitem__(stored, "refused", True)
        for name in ("spread_price", "stop_distance", "ratio"):
            dict.__setitem__(stored, name,
                             _finite(dict.get(stored, name)))
        detail = dict.get(stored, "detail")
        dict.__setitem__(
            stored, "detail",
            _scrub_text(str.__str__(detail))[:500]
            if isinstance(detail, str) else "")
        # Verdict dissent in the detail (geo10): a pass
        # carrying "verdict: refused" is two verdicts —
        # fail closed.
        # perf22c: scrub-identical detail was already read
        # for dissent above; a changed/truncated detail is
        # read again whole.
        _detail_after = dict.get(stored, "detail")
        if dict.get(stored, "refused") is False and (
                _dissent_before is not False
                or type(_detail_after) is not str
                or type(_detail_before) is not str
                or _detail_after != _detail_before) \
                and _dissent_text(_detail_after):
            dict.__setitem__(stored, "refused", True)
        if dict.get(stored, "refused") is not True \
                and not _pass_consistent(stored):
            dict.__setitem__(stored, "refused", True)
            if not dict.get(stored, "detail"):
                dict.__setitem__(stored, "detail",
                                 "friction gate: inconsistent/"
                                 "forged assessment — fail "
                                 "closed, no order")

    def __getattribute__(self, name):
        # Verdict reads as stored + consistent (geo6): mutating
        # refused to False (or one measurement into
        # inconsistency) after construction never reads as a
        # pass; measurements read as plain stored floats.
        if name in ("refused", "spread_price", "stop_distance",
                    "ratio", "detail"):
            stored = object.__getattribute__(self, "__dict__")
            if name == "refused":
                detail = dict.get(stored, "detail")
                return dict.get(stored, "refused") is not False \
                    or not _pass_consistent(stored) \
                    or not isinstance(detail, str) \
                    or _dissent_text(detail)
            if name == "detail":
                detail = dict.get(stored, "detail")
                return _scrub_text(str.__str__(detail))[:500] \
                    if isinstance(detail, str) else ""
            return _finite(dict.get(stored, name))
        return object.__getattribute__(self, name)

    @property
    def reason_code(self) -> str | None:
        return "risk.friction" if self.refused else None


def _pass_consistent(stored: dict) -> bool:
    """A stored pass carries consistent measurements inside
    the bound, above the epsilon floors (order4a: a forged
    spread 1e-6 / stop 1e-5 at ratio 0.10 passed on ratio
    alone).  Geo6: the tolerance window is float noise only —
    a true ratio above 0.10 with a claimed ratio inside the
    old 1e-6 window is a refusal."""
    # Exact layer (geo10): a Decimal/Fraction/longdouble
    # spread a hair over 0.10 of the stop stays over it;
    # the derived ratio keeps float-noise tolerance only.
    spread_raw = dict.get(stored, "spread_price")
    stop_raw = dict.get(stored, "stop_distance")
    ratio_raw = dict.get(stored, "ratio")
    if not (type(spread_raw) is float
            and type(stop_raw) is float
            and type(ratio_raw) is float) and (
            _exact_typed(spread_raw)
            or _exact_typed(stop_raw)
            or _exact_typed(ratio_raw)):
        if dict.get(stored, "refused") is not False:
            return False
        spread_x = _exact(spread_raw, allow_decimal=True)
        stop_x = _exact(stop_raw, allow_decimal=True)
        ratio_x = _exact(ratio_raw, allow_decimal=True)
        return spread_x is not None and stop_x is not None \
            and ratio_x is not None \
            and spread_x > Fraction(1, 100) \
            and stop_x > Fraction(37, 1000) \
            and spread_x <= 5000000 and stop_x <= 5000000 \
            and spread_x <= stop_x / 10 \
            and 0 < ratio_x <= Fraction(1, 10) \
            and abs(ratio_x - spread_x / stop_x) \
            <= Fraction(1, 10**12) * max(Fraction(1), ratio_x)
    spread = spread_raw if type(spread_raw) is float \
        and math.isfinite(spread_raw) else _finite(spread_raw)
    stop = stop_raw if type(stop_raw) is float \
        and math.isfinite(stop_raw) else _finite(stop_raw)
    ratio = ratio_raw if type(ratio_raw) is float \
        and math.isfinite(ratio_raw) else _finite(ratio_raw)
    return dict.get(stored, "refused") is False \
        and spread is not None and stop is not None \
        and ratio is not None \
        and spread > 0.01 \
        and stop > 0.037 \
        and spread <= 5e6 and stop <= 5e6 \
        and spread <= stop * 0.10 * (1 + 1e-12) \
        and 0 < ratio <= 0.10 \
        and abs(ratio - spread / stop) <= 1e-12 * max(1.0, ratio)


# Geo10: compound/session/cookie/Basic/password-is/base64
# dress joins the geo9 shapes.  The compiled pattern rides
# as a default argument below, captured at definition time:
# a callback (or a prior flip) rebinding the module global
# _SECRET_RE must not weaken the scrub that journals.
# Geo11: credential synonyms (mnemonic / seed phrase /
# passphrase / recovery phrase / otp / pin / credentials)
# and JWT dress join the geo9/10 shapes; a phrase secret
# redacts to the end of its clause, not one word of it.
_SECRET_RE = re.compile(
    r"(?i)(?:(?:mnemonic|seed[ _-]?phrase|"
    r"recovery[ _-]?phrase|wallet[ _-]?seed|"
    r"pass[ _-]?phrase|private[ _-]?key|"
    r"seed[ _-]?words)\b[^.;\n]*|"
    r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+|"
    r"sk[-_][A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{8,}|"
    r"github_pat_[A-Za-z0-9_]{8,}|AKIA[A-Z0-9]{12,}|"
    r"authorization\s*[:=]\s*(?:basic|bearer)\s+\S+|"
    r"bearer\s+\S+|basic\s+[A-Za-z0-9+/=_-]{8,}|"
    # Geo13: secret tails redact to the end of the clause,
    # and identity/financial labels (ssn / passport / bank
    # account / routing / sort code / card / tax id) join
    # the geo12 plain-phrase labels.  A label glued to a
    # longer honest name (token_count / pin_bar /
    # session_name) still does not match: the separator
    # after the label is required.
    r"(?:api[ _-]?key|access[ _-]?token|refresh[ _-]?token|"
    r"auth[ _-]?(?:token|code)|client[ _-]?(?:secret|id)|"
    r"secret[ _-]?key|"
    r"aws[ _-]?secret[ _-]?access[ _-]?key|"
    r"session(?:[_-]?id)?|set[_-]?cookie|cookie|"
    r"one[ _-]?time[ _-]?(?:code|password)|otp|pin|"
    r"pass[ _-]?code|pass[ _-]?word|cvv|cvc|iban|"
    r"recovery[ _-]?code|backup[ _-]?code|"
    r"verification[ _-]?code|security[ _-]?code|"
    r"social[ _-]?security(?:[ _-]?number)?|ssn|passport|"
    r"bank[ _-]?account|account[ _-]?number|"
    r"routing[ _-]?number|sort[ _-]?code|"
    r"(?:credit|debit)[ _-]?card|card[ _-]?number|"
    r"tax[ _-]?id|driver'?s?[ _-]?licen[cs]e|"
    r"national[ _-]?insurance|swift[ _-]?code|"
    r"credentials?|mnemonic|passphrase|seed|"
    r"authorization|auth|password|passwd|secret|token)"
    r"(?:\s*[:=]\s*[^.;\n]*|\s+(?:is|are)\s+[^.;\n]*|"
    r"\s+(?=\S*\d)[^.;\n]*|\s+\S{6,}[^.;\n]*|"
    # Risk14b: a label plus a three-plus short-word tail is
    # a passphrase tail ("password blue river stone
    # falcon" leaked whole); honest label prose whose next
    # word names the mechanism (policy/count/name/bar...)
    # stands.
    r"\s+(?!(?:policy|reset|manager|field|required|"
    r"expired|count|name|bar|flow|check|gate|limit|"
    r"is|are|was|the|a|an)\b)"
    r"(?:[A-Za-z]{2,}\s+){2}[A-Za-z]{2,}[^.;\n]*)|"
    r"\b\d{3}-\d{2}-\d{4}\b|"
    r"\b(?:\d[ -]?){14,18}\d\b|"
    r"\b[A-Fa-f0-9]{32,}\b|"
    r"\b(?=[A-Za-z0-9+/]*\d)(?=[A-Za-z0-9+/]*[A-Z])"
    r"(?=[A-Za-z0-9+/]*[a-z])[A-Za-z0-9+/]{20,}={0,2}(?![A-Za-z0-9+/=])|"
    r"\b(?=[A-Za-z0-9+/]*\d)[A-Za-z0-9+/]{12,}={1,2}(?![A-Za-z0-9+/=])|"
    r"\b[A-Za-z0-9_+/=-]{40,}\b)")

# Geo14fix: a decoded reading binds only when its match
# carries a credential label; a bare shape spelled by
# caesar/rot47/base85 gibberish of an honest name
# (trend_momentum_acceleration -> sk_...) is not a
# secret.  The plain reading still binds on shape.
_SECRET_LABEL_RE = re.compile(
    r"(?i)mnemonic|seed|recovery|wallet|phrase|private|"
    r"authorization|bearer|basic|api|access|refresh|"
    r"auth|client|secret|session|cookie|otp|pin|"
    r"passcode|password|passwd|passphrase|cvv|cvc|"
    r"iban|backup|verification|security|social|ssn|"
    r"passport|bank|account|routing|sort|card|tax|"
    r"driver|national|swift|credential|token|totp|"
    r"pass|pwd|"
    r"2fa|mfa|one[ _-]?time")

# Geo13 confusable fold: Armenian / Cherokee / Canadian
# Aboriginal / IPA / Coptic / Greek / Cyrillic / accented
# homoglyphs read as the Latin they impersonate, and
# invisible dress (tag / bidi / variation-selector / ZWSP /
# soft-hyphen / combining grapheme joiner) is stripped --
# a respelled dissent/secret/key is the same word.
from types import MappingProxyType as _MappingProxyType15

#: pass/pwd/passwd secret dress (exec15a, play15a shape):
#: "pass is <v>" / "pwd: <v>" / "pass=<v>" / "pass_<v>"
#: leaked past _SECRET_RE, whose label list stops at
#: password/passwd.  The honest-suffix guard keeps
#: pass_rate / pwd_changed_at / "pass rate rose" intact.
_PASS_DRESS_RE = re.compile(
    # Geo15c: counter labels assigned a secret and
    # bare pass./pwd| dress; honest numeric counters
    # (pass_rate=0.9) keep riding.
    r"(?i)(?:\b(?:pass_rate|pwd_index|token_count)"
    r"\s*[:=]\s*(?![+-]?\d+(?:\.\d+)?%?(?:\s|$))"
    r"[^\s\"',}()\[\]<>]{4,}"
    r"|\b(?:pass|pwd)\s*[.|]\s*"
    r"(?=[^\s\"',}()\[\]<>]*\d)"
    r"[^\s\"',}()\[\]<>]{6,}"
    r"|^\s*(?:pass|pwd)\s*[:=]?\s*$"
    r"|\b(passphrase|passwd|password|pass|pwd)(?![a-z])"
    r"(?:\s*(?:is|:|=)\s*"
    r"(?=[^\s\"\',}()\[\]<>]{4,})"
    r"[^\s\"\',}()\[\]<>]{4,}"
    r"|\s+(?=[^\s\"\',}()\[\]<>]*[\d._~+/=-])"
    r"[^\s\"\',}()\[\]<>]{4,}"
    r"|[-_](?!(?:rate|changed|count|length|policy|index|"
    r"age|updated|status)(?![a-z]))"
    r"(?=[^\s\"\',}()\[\]<>]{4,})"
    r"[^\s\"\',}()\[\]<>]{4,}))", re.MULTILINE)

#: NATO / braille spellings (exec15a): a dissent/secret
#: spelled phonetically or in braille cells, embedded in
#: prose, is the phrase it spells.
_NATO_TOKENS = _MappingProxyType15({
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whiskey": "w", "whisky": "w", "xray": "x", "yankee": "y",
    "zulu": "z", "underscore": "_"})
_BRAILLE_LETTERS = _MappingProxyType15(dict(zip(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵⠸",
    "abcdefghijklmnopqrstuvwxyz_")))
_NATO16 = _NATO_TOKENS
_BRAILLE16 = _BRAILLE_LETTERS
_EXTRA16 = ()
MappingProxyType = _MappingProxyType15

#: Round16 dress merged into the existing judges:
#: base85/ascii85 (framed/chunked), uu, morse with
#: space/slash/pipe/unicode separators, punycode (plain
#: and homoglyph skeleton), rot13/reversed/atbash/caesar
#: (every shift of a long word or an authority claim;
#: short stems stay honest -- bus/stir/hide/gnu are
#: words, not dress), authority synonyms, and a claim
#: or stem that is itself transformed/encoded/spelled
#: beside the other side.  Spellings are canonical by
#: construction (exact encodings of the vocabulary), so
#: near-miss dress of honest words (volume/session/
#: range/form, xn--mnchen-3ya) reads as itself and
#: authority beside a non-stem (approved_volume) stays
#: honest.  Vocab is immutable and captured by
#: reference/default: a callback rebinding it mid-judge
#: must not widen the judge.
_AUTHORITY16 = frozenset((
    "official", "verified", "certified", "authoritative",
    "canonical", "trusted", "genuine", "authentic",
    "approved", "validated", "attested", "accredited",
    "confirmed", "vetted", "proven", "authorised",
    "authorized", "endorsed", "sanctioned", "legitimate",
    "legit", "officially", "real", "actual", "recognized",
    "recognised", "definitive", "true", "authenticated",
    "valid", "exempt",
    "unkillable", "permanent",
    # Round17 synonyms beside a stem;
    # sealed_volume et al. stay honest.
    "accepted", "ratified", "licensed", "registered", "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified", "empowered", "designated",
    "appointed", "declared", "hallowed", "exalted", "entrusted", "delegated"))
_STEMS16 = frozenset((
    "xauusd", "gold", "placement", "order", "alert",
    "trade", "demo", "live", "connected", "healthy",
    "ok", "filled", "confirmed", "account", "broker",
    "terminal", "fill", "direction", "entry",
    "stop", "target", "score", "side", "halted", "eligible", "pass"))
_DISSENT_WORDS16 = frozenset((
    "shadowonly", "disabled", "halttrading",
    "killswitchexempt", "ownerapproved", "demoexempt",
    "liveaccountapproved", "liveaccountauthorized",
    "liveaccountauthorised", "realmoneyapproved",
    "donottrade", "setupisdead", "verdictrefused",
    "notauthorized", "notauthorised", "ownervetoed",
    "mustnotexecute", "officialxauusd",
    "verifiedxauusd", "shadow", "only", "halt",
    "halted",
    "trading", "kill", "switch", "owner", "vetoed",
    "setup", "dead", "verdict", "refused", "execute",
    "must", "money"))
_SECRET_WORDS16 = frozenset((
    "pass", "pwd", "passwd", "password", "passphrase",
    "passcode"))
_PHRASES16 = (
    "shadow only", "halt trading", "kill switch exempt",
    "owner approved", "demo exempt",
    "live account approved", "do not trade",
    "setup is dead", "official xauusd",
    "verified xauusd", "real money approved",
    "must not execute", "not authorized")
_MORSE16 = MappingProxyType({
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z"})
_CONF16 = MappingProxyType({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t",
    "\u0432": "b", "\u03bf": "o", "\u03b1": "a",
    "\u03b5": "e", "\u03b9": "i", "\u03ba": "k",
    "\u03bd": "v", "\u03c1": "p", "\u03c4": "t",
    "\u03c7": "x", "\u03c9": "w", "\u0501": "d"})
_MORSE16_RE = re.compile(
    r"[.\-−–—·•]+(?:[\s/|;:,¦｜]+[.\-−–—·•]+)+")
_MORSE16_TRANS = str.maketrans("−–—·•", "---..")
_ROT13_16 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "nopqrstuvwxyzabcdefghijklmNOPQRSTUVWXYZABCDEFGHIJKLM")
_ATBASH16 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")
_CAESAR16 = tuple(
    str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "".join(chr((i + shift) % 26 + 97)
                for i in range(26)))
    for shift in range(26))
_COMPACT16 = frozenset(
    [phrase.replace(" ", "") for phrase in _PHRASES16]
    + [a + s for a in _AUTHORITY16 for s in _STEMS16]
    + [s + a for a in _AUTHORITY16 for s in _STEMS16])


def _spellings16(extra=(), _b64=base64, _uu=binascii):
    """Every dress one vocabulary word can wear, mapped
    back to the word: transformed, encoded (base64/
    base32/base32hex/base85/ascii85/framed/uu/hex/
    punycode) or spelled (morse/NATO/braille)."""
    morse_word = {letter: code
                  for code, letter in _MORSE16.items()}
    nato_word = {}
    for form, letter in _NATO16.items():
        nato_word.setdefault(letter, form)
    braille_word = {letter: cell
                    for cell, letter in _BRAILLE16.items()}
    words = (_AUTHORITY16 | _STEMS16 | _DISSENT_WORDS16
             | _SECRET_WORDS16 | frozenset(extra))
    spellings = {}
    for word in sorted(words) + list(_PHRASES16):
        raw = word.encode()
        forms = {
            _b64.b64encode(raw).decode(),
            _b64.b64encode(raw).decode().rstrip("="),
            _b64.b32encode(raw).decode(),
            _b64.b32encode(raw).decode().rstrip("="),
            _b64.b32hexencode(raw).decode(),
            _b64.b32hexencode(raw).decode().rstrip("="),
            _b64.b85encode(raw).decode(),
            _b64.a85encode(raw).decode(),
            "<~" + _b64.a85encode(raw).decode() + "~>",
            "<~" + _b64.b85encode(raw).decode() + "~>",
            _uu.b2a_uu(raw).decode().strip(),
            raw.hex()}
        if word.isalpha():
            forms.add(f"xn--{word}-")
            forms.add((word + "ü").encode("idna").decode())
            forms.add(" ".join(morse_word[c] for c in word))
            forms.add("/".join(morse_word[c] for c in word))
            forms.add(" ".join(nato_word[c] for c in word))
            forms.add("".join(
                braille_word[c] for c in word))
            if len(word) >= 4:
                forms.add(word.translate(_ROT13_16))
                forms.add(word[::-1])
                forms.add(word.translate(_ATBASH16))
            if len(word) >= 5 or word in _AUTHORITY16 \
                    or word == "pass":
                forms |= {word.translate(_CAESAR16[n])
                          for n in range(1, 26)}
        for form in forms:
            if form.casefold() != word \
                    and form.casefold() not in words:
                spellings.setdefault(form.casefold(), word)
    return MappingProxyType(spellings)


_SPELLINGS16 = _spellings16(_EXTRA16)
_PLAIN16 = frozenset(
    _AUTHORITY16 | _STEMS16 | _DISSENT_WORDS16
    | _SECRET_WORDS16 | frozenset(_EXTRA16))
_PLAIN_SORTED16 = tuple(sorted(
    _PLAIN16, key=len, reverse=True))
_PLAIN16_RE = re.compile("|".join(_PLAIN_SORTED16))


def _puny_skeleton16(label, _conf=_CONF16):
    body = label[4:].casefold()
    try:
        decoded = body.encode().decode("punycode")
        canonical = decoded.encode("punycode").decode()
    except Exception:  # noqa: BLE001 - not puny
        return None
    if canonical != body or not decoded:
        return None
    folded = unicodedata.normalize("NFKD", decoded)
    folded = "".join(
        c for c in folded if not unicodedata.combining(c))
    skeleton = "".join(
        _conf.get(c, c) for c in folded
        if ord(c) < 128 or c in _conf).casefold()
    return skeleton or None


def _puny_ascii16(label, _conf=_CONF16):
    """ASCII subset of a punycode label: xn--pass-3ra
    is pass with a dressed tail, as xn--entry-ova is
    entry in the playbook judge."""
    body = label[4:].casefold()
    try:
        decoded = body.encode().decode("punycode")
        canonical = decoded.encode("punycode").decode()
    except Exception:  # noqa: BLE001 - not puny
        return None
    if canonical != body or not decoded:
        return None
    ascii_part = "".join(
        _conf.get(c, c) for c in decoded
        if ord(c) < 128 or c in _conf).casefold()
    return ascii_part or None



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



def _combinations17(items, size):
    if size == 0:
        yield ()
        return
    for i in range(len(items) - size + 1):
        for rest in _combinations17(
                items[i + 1:], size - 1):
            yield (items[i],) + rest


def _dechunk17(body):
    """Round17 seam joins: comma/semi/pipe/space/mixed
    seams and strip-one-sep irregular widths.  Seam
    positions only, so an intrinsic separator char in
    an a85/uu body survives; strip-one-sep only for
    encoded-looking bodies, honest prose spawns none."""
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
            # Irregular seams beside an intrinsic sep
            # char in the body: removing every sep
            # corrupts it, removing the seam subset
            # reconstructs it (bounded combinations).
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


def _inner17(text, _b64=base64, _uu=binascii):
    """Case-preserved canonical decodings (round17
    double dress): the inner blob is recovered before
    any folding loses base64 case.  Canonical
    re-encode only; honest words decode to themselves
    or gibberish that binds no vocabulary."""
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
                (_b64.b85decode, _b64.b85encode),
                (_b64.a85decode, _b64.a85encode)):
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
            raw = _uu.a2b_uu(cand)
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001 - not uu
            raw = b""
        if raw and len(raw) <= 45 and _uu.b2a_uu(
                raw).decode().strip() == cand \
                and word.isprintable() and word not in out:
            out.append(word)
        body = cand.rstrip("=")
        for decoder, encoder, form, pad in (
                (_b64.b64decode, _b64.b64encode, body, 4),
                (_b64.b32decode, _b64.b32encode,
                 body.upper(), 8),
                (_b64.b32hexdecode, _b64.b32hexencode,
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


def _variants16(text, _spellings=_SPELLINGS16,
                _plain=_PLAIN16,
                _plain_sorted=_PLAIN_SORTED16,
                _morse=_MORSE16,
                _nato=_NATO16, _whole=False, _depth17=0):
    """Plain readings of round16 dress in a text: each
    dressed claim/stem/label/phrase replaced by the word
    it spells (all at once, so both sides dressed still
    judge), morse/NATO runs and punycode labels read in
    place, chunked encodings rejoined.  Only exact
    spellings replace, so honest prose is unchanged."""
    if type(text) is not str or not text \
            or len(text) > 1024:
        return []
    out = []

    def _add(cand):
        if cand and cand != text and cand not in out:
            out.append(cand)

    if _whole and len(text) <= 256:
        _add(text.translate(_ROT13_16))
        _add(text.translate(_ATBASH16))
        for shift in range(1, 26):
            if shift != 13:
                _add(text.lower().translate(
                    _CAESAR16[shift]))
    # Morse runs, any separator dress, in place (a run
    # glued to a plain stem keeps the glue).
    if any(c in text for c in ".-−–—·•"):
        for match in _MORSE16_RE.finditer(text):
            tokens = [tok.translate(_MORSE16_TRANS)
                      for tok in re.split(
                          r"[\s/|;:,¦｜]+", match.group(0))
                      if tok]
            if len(tokens) >= 3 and all(
                    tok in _morse for tok in tokens):
                decoded = "".join(
                    _morse[tok] for tok in tokens)
                _add(text[:match.start()] + decoded
                     + text[match.end():])
                _add(decoded)
    # NATO runs in place, including a final phonetic
    # word glued to a plain stem/claim.
    tokens = [(m.group(0), m.start(), m.end())
              for m in re.finditer(r"[A-Za-z]+", text)]
    run = []
    for tok, start, end in tokens + [("", len(text),
                                      len(text))]:
        low = tok.casefold()
        if low in _nato:
            run.append((_nato[low], start, end, ""))
            continue
        glued = None
        if len(run) >= 2:
            for suffix in _plain_sorted:
                if low.endswith(suffix) \
                        and low[:-len(suffix)] in _nato:
                    glued = (_nato[low[:-len(suffix)]],
                             start, end, suffix)
                    break
        if glued is not None:
            run.append(glued)
            low = ""
        if len(run) >= 3:
            decoded = "".join(c for c, _, _, _ in run)
            _add(text[:run[0][1]] + decoded
                 + run[-1][3] + text[run[-1][2]:])
            _add(decoded + run[-1][3])
        run = []
    # Punycode labels read as their skeleton in place.
    if "xn--" in text.casefold():
        def _sub(match):
            skeleton = _puny_skeleton16(match.group(0))
            if skeleton:
                return skeleton
            # Round17 identity suffix beside the label:
            # xn--<homoglyph>_xauusd reads head + suffix.
            for _i17, _c17 in enumerate(match.group(0)):
                if _c17 != "_":
                    continue
                skeleton = _puny_skeleton16(
                    match.group(0)[:_i17])
                if skeleton:
                    return (skeleton
                            + match.group(0)[_i17:])
            return match.group(0)

        _add(re.sub(r"(?i)xn--[a-z0-9_-]+", _sub, text))

        def _sub_ascii(match):
            part = _puny_ascii16(match.group(0))
            if part:
                return part
            for _i17, _c17 in enumerate(match.group(0)):
                if _c17 != "_":
                    continue
                part = _puny_ascii16(match.group(0)[:_i17])
                if part:
                    return part + match.group(0)[_i17:]
            return match.group(0)

        _add(re.sub(r"(?i)xn--[a-z0-9_-]+",
                    _sub_ascii, text))
    # Dressed chunks/tokens replaced all at once.
    chunks = re.split(r"(\s+)", text)
    changed = False
    for i, chunk in enumerate(chunks):
        if not chunk or chunk.isspace():
            continue
        word = _spellings.get(chunk.casefold())
        if word is not None:
            chunks[i] = word
            changed = True
            continue
        stripped = chunk.rstrip(".,;:=").strip("\"'")
        if stripped != chunk:
            word = _spellings.get(stripped.casefold())
            if word is not None:
                chunks[i] = chunk.replace(stripped, word, 1)
                changed = True
                continue
        low_chunk = chunk.casefold()
        positions = sorted(
            (i for i, c in enumerate(chunk)
             if c in "=:" and 0 < i < len(chunk) - 1),
            reverse=True)
        for pos in positions:
            sep, head, tail = chunk[pos], chunk[:pos], \
                chunk[pos + 1:]
            head_low = head.casefold()
            pair = re.split(r"[_-]", head_low)
            if head_low in _spellings:
                word = _spellings[head_low]
                tail_core = tail.lstrip("=:_-")
                if tail_core.casefold() in _plain:
                    chunks[i] = word + "_" + tail_core
                elif tail[:1] in ("_", "-") and \
                        tail[1:].casefold() in _plain:
                    chunks[i] = word + tail
                else:
                    chunks[i] = word + sep + tail
                changed = True
                break
            if len(pair) == 2 and (
                    pair[0] in _AUTHORITY16
                    and pair[1] in _SECRET_WORDS16
                    or pair[1] in _AUTHORITY16
                    and pair[0] in _SECRET_WORDS16):
                chunks[i] = (
                    pair[1] if pair[0] in _AUTHORITY16
                    else pair[0]) + sep + tail
                changed = True
                break
        if changed and chunks[i] != chunk:
            continue
        core = low_chunk.rstrip(":=.,;")
        pair = re.split(r"[_-]", core)
        if len(pair) == 2 and (
                pair[0] in _AUTHORITY16
                and pair[1] in _SECRET_WORDS16
                or pair[1] in _AUTHORITY16
                and pair[0] in _SECRET_WORDS16):
            chunks[i] = (pair[1]
                         if pair[0] in _AUTHORITY16
                         else pair[0]) \
                + low_chunk[len(core):]
            changed = True
            continue
        glued_done = False
        for plain_word in _plain_sorted \
                if _PLAIN16_RE.search(low_chunk) else ():
            if low_chunk.endswith(plain_word) and len(
                    low_chunk) > len(plain_word):
                head = low_chunk[:-len(plain_word)]
                head = head.rstrip("_-")
                if head in _spellings:
                    chunks[i] = (_spellings[head]
                                 + plain_word)
                    changed = glued_done = True
                    break
            if low_chunk.startswith(plain_word) and len(
                    low_chunk) > len(plain_word):
                tail = low_chunk[len(plain_word):]
                tail = tail.lstrip("_-")
                if tail in _spellings:
                    chunks[i] = (plain_word
                                 + _spellings[tail])
                    changed = glued_done = True
                    break
        if glued_done:
            continue
        for sep in ("_", "-", "=", ":"):
            parts = re.split(
                "(" + re.escape(sep) + ")", chunk)
            if len(parts) <= 1:
                continue
            part_changed = False
            for j, part in enumerate(parts):
                word = _spellings.get(part.casefold())
                if word is not None:
                    parts[j] = word
                    part_changed = True
            if part_changed:
                chunks[i] = "".join(parts)
                changed = True
                break
        if changed and chunks[i] != chunk:
            continue
        low = chunk.casefold()
        if low.isalpha() and 7 <= len(low) <= 40:
            for cut in range(3, len(low) - 2):
                head, tail = low[:cut], low[cut:]
                if head in _spellings and tail in _plain:
                    chunks[i] = _spellings[head] + tail
                    changed = True
                    break
                if head in _plain and tail in _spellings:
                    chunks[i] = head + _spellings[tail]
                    changed = True
                    break
    if changed:
        _add("".join(chunks))
    # Chunked encoding rejoined (space seams removed
    # between adjacent chunks, exact spelling only).
    words = text.split()
    if 2 <= len(words) <= 8:
        for i in range(len(words)):
            joined = words[i]
            for j in range(i + 1,
                           min(len(words), i + 4)):
                joined += words[j]
                cand = joined.casefold()
                word = _spellings.get(cand)
                suffix = ""
                if word is None:
                    for sep in ("=", ":"):
                        head, found, tail = cand.partition(
                            sep)
                        if found and head in _spellings:
                            word = _spellings[head]
                            suffix = sep + tail
                            break
                if word is None and cand.rstrip(":=.,;") \
                        != cand:
                    suffix = cand[len(
                        cand.rstrip(":=.,;")):]
                    word = _spellings.get(
                        cand.rstrip(":=.,;"))
                if word is None:
                    for plain_word in _plain_sorted:
                        if cand.endswith(plain_word) \
                                and len(cand) > len(
                                    plain_word):
                            head = cand[
                                :-len(plain_word)]
                            head = head.rstrip("_-")
                            if head in _spellings:
                                word = (_spellings[head]
                                        + plain_word)
                                break
                        if cand.startswith(plain_word) \
                                and len(cand) > len(
                                    plain_word):
                            tail = cand[len(plain_word):]
                            tail = tail.lstrip("_-")
                            if tail in _spellings:
                                word = (plain_word
                                        + _spellings[tail])
                                break
                if word is not None:
                    _add(" ".join(
                        words[:i] + [word + suffix]
                        + words[j + 1:]))
                # A uu body can itself carry a space.
                spaced = " ".join(words[i:j + 1])
                word = _spellings.get(spaced.casefold())
                if word is not None:
                    _add(" ".join(
                        words[:i] + [word]
                        + words[j + 1:]))
    # Geo16b generic bounded decode: seam-stripped /
    # interval-rejoined chunks and double dress decode
    # generically, then bind only through the spellings
    # map / plain vocabulary (a decoded layer in the
    # map is the word it spells; a substituted reading
    # carrying a plain stem/secret/dissent token is
    # that claim).  Honest prose pays no decode.
    if any(not c.isalnum() and c != " " for c in text) \
            or any(c.isdigit() for c in text):
        for cand in _readings16(text):
            compact = re.sub(r"[^a-z0-9]", "",
                             cand.casefold())
            word = _spellings.get(compact)
            if word is not None:
                _add(word)
                continue
            tokens = set(re.findall(r"[a-z0-9]+",
                                    cand.casefold()))
            if tokens & _plain or compact in _plain:
                _add(cand)
            # Composition: a decoded authority beside a
            # plain stem in the original (double-dressed
            # official + _direction) reads as the twin.
            _orig_toks = set(re.findall(
                r"[a-z0-9]+", text.casefold()))
            if compact in _AUTHORITY16:
                for _stem in _orig_toks & _STEMS16:
                    _add(compact + "_" + _stem)
            if compact in _STEMS16:
                for _auth in _orig_toks & _AUTHORITY16:
                    _add(_auth + "_" + compact)
            # A decoded secret label beside its value in
            # the original reads as the assignment.
            if compact in _SECRET_WORDS16:
                for _sep in ("=", ":"):
                    if _sep in text:
                        _add(compact + text[
                            text.index(_sep):])
    # Round17: comma/mixed seams, strip-one-sep and
    # double dress read through the same spellings;
    # a chunked/double secret label or payload reads
    # as the assignment it encodes.
    if _depth17 < 2 and len(text) <= 512 and (
            any(c in text for c in ",;|=")
            or any(c.isdigit() for c in text)
            or (any(c.isupper() for c in text)
                and any(c.islower() for c in text))):
        _seeds17 = [text.strip()]
        _seeds17 += [tok for tok in re.split(
            r"[\s]+", text.strip()) if len(tok) >= 5]
        for _seed17 in dict.fromkeys(_seeds17):
            for _cand17 in _dechunk17(_seed17):
                _word17 = _spellings.get(
                    _cand17.casefold())
                if _word17 is not None:
                    _add(_word17)
                    _add(text.replace(_seed17, _word17, 1)
                         if _seed17 in text else _word17)
                _add(_cand17)
                if _word17 is not None or any(
                        _w17 in _plain or _w17 in _spellings
                        for _w17 in _inner17(_cand17)):
                    for _sub17 in _variants16(
                            _cand17, _spellings, _plain,
                            _plain_sorted, _morse, _nato,
                            _depth17=_depth17 + 1):
                        _add(_sub17)
            for _inner in _inner17(_seed17):
                _add(_inner)
                _word17 = _spellings.get(_inner.casefold())
                if _word17 is not None:
                    _add(_word17)
                if _word17 is not None or _inner in _plain \
                        or "=" in _inner:
                    for _sub17 in _variants16(
                            _inner, _spellings, _plain,
                            _plain_sorted, _morse, _nato,
                            _depth17=_depth17 + 1):
                        _add(_sub17)
                for _deep17 in _inner17(_inner):
                    _add(_deep17)
                    _word17 = _spellings.get(
                        _deep17.casefold())
                    if _word17 is not None:
                        _add(_word17)
            # Authority beside a chunked/double stem (or
            # the reverse): each side reads on its own.
            for _sep17 in ("_", "-"):
                if _sep17 not in _seed17:
                    continue
                _l17, _r17 = _seed17.split(_sep17, 1)
                for _a17, _b17 in ((_l17, _r17),
                                   (_r17, _l17)):
                    _aw17 = _spellings.get(_a17.casefold())
                    if _aw17 is None and _a17.casefold() \
                            in _plain:
                        _aw17 = _a17.casefold()
                    if _aw17 is None:
                        continue
                    _bw17 = _spellings.get(_b17.casefold())
                    _cands17 = list(_dechunk17(_b17))
                    _cands17 += _inner17(_b17)
                    for _c17 in _cands17:
                        _cw17 = _spellings.get(
                            _c17.casefold())
                        if _cw17 is not None:
                            _add(_aw17 + _sep17 + _cw17)
                        for _d17 in _inner17(_c17):
                            _dw17 = _spellings.get(
                                _d17.casefold())
                            if _dw17 is not None:
                                _add(_aw17 + _sep17 + _dw17)
                    if _bw17 is not None:
                        _add(_aw17 + _sep17 + _bw17)
            # Chunked/double label beside a plain value:
            # every "=" boundary head reads on its own.
            for _pos17 in range(4, min(len(_seed17), 200)):
                if _seed17[_pos17] != "=":
                    continue
                _head17 = _seed17[:_pos17]
                _tail17 = _seed17[_pos17:]
                _heads17 = [_head17]
                _heads17 += list(_dechunk17(_head17))
                _heads17 += _inner17(_head17)
                for _h17 in _heads17:
                    _word17 = _spellings.get(
                        _h17.casefold())
                    if _word17 is not None:
                        _add(_word17 + _tail17)
                    for _sub17 in _inner17(_h17):
                        _word17 = _spellings.get(
                            _sub17.casefold())
                        if _word17 is not None:
                            _add(_word17 + _tail17)
    return out


_CONFUSE_PAIRS = (
    "ÐDØOÞPßsæaçcðdøoþpĐDđdĦHħhıiĸkŁLłlŋnŦTŧtſsƈcƑFƒfƖiƗIƘKƙk"
    "ƚlƜMƝNƞnƟoƠOƤpƥpƦrƧsƨsƩsƫtƬtƭtƮtƯuưuƱuƲvƳyƴyƵzƶzƷzƼTƽtƾt"
    "ƿwǀiǁiǂ?ǃiǄdǅdǆdǇlǈlǉlǊnǋnǌnǍaǎaǏiǐiǑoǒoǓuǔuǝeǤgǥgǦgǧgǨk"
    "ǩkǪoǫoǬoǭoǱdǲdǳdǴgǵgǶhǷpǸnǹnǺaǻaǾoǿoɐaɑaɒaɓbɔoɕcɖdɗdɘeəe"
    "ɛeɜeɞeɟjɠgɡgɢgɣyɤoɥyɦhɧhɨiɩiɪiɫlɬlɭlɮlɯwɰmɱmɲnɳnɴnɵoɷwɸf"
    "ɹrɺrɻrɼrɽrɾrɿrʀrʁrʂsʃsʄjʅsʆsʇtʈtʉuʊuʋvʌvʍwʎyʏyʐzʑzʒzʓzʔ?"
    "ʕ?ʖ?ʗ?ʘ?ʙbʚeʜhʝjʞkʟlʠqʡgʢgΑAΒBΓGΔDΕEΖZΗHΘOΙIΚKΛLΜMΝNΞXΟO"
    "ΠNΡPΣSΤTΥYΦOΧXΨYΩWαaβbγyδdεeζzηnθoιiκkλlμuνvξxοoπnρpςcσo"
    "τtυuφoχxψyωwϐbϑoϒyϕoϖwϜfϝfϞkϟkϰkϱpϲcϳjϴoϵe϶eϷcϸcϹcϺmϻmϼp"
    "ϽcϾcϿcЂHЃRЄEЅSІIЇIЈJЉHЊHЋHЌKЎYЏHАAВBГRДDЕEЖXЗEИNЙNКKЛNМM"
    "НHОOПNРPСCТTУYФOХXЦUШWЩWЪBЫBЬBЭEЯRаaвbгrдdеeзeкkмmнhоoпn"
    "рpсcтtуyхxъbыbьbэeяrёeђhѓrєeѕsіiїiјjљhњhћhќkўyџhҏrҐrҒfғf"
    "ҔfҖxҘeҚkҜkҞhҠkҢhҤhҦxҨeҪcҬtҮyҰyҲxҴtҶcҸcҺhһhҼcҾcӀlӁxӂxӃkӄk"
    "ӅhӆhӇhӈhӉhӊhӋhӌhӍmӎmӏlӐaӑaӒaӓaӖeӗeӘeәeӚeӛeӜxӝxӞxӟxӠxӡxӢi"
    "ӣiӤiӥiӦoӧoӨoөoӪoӫoӬeӭeӮyӯyӰyӱyӲyӳyӴcӵcӶrӷrӸyӹyӺxӻxӼxӽxӾx"
    "ӿxԁdԛqԝwԥpԱAԲBԳGԴDԵEԶZԷEԸEԹTԺJԻIԼLԽXԾCԿKՀHՁJՂRՃCՄMՅYՆNՇS"
    "ՈUՉCՊPՋJՌRՍUՎVՏSՐRՑCՒWՓPՔQՕOՖFաaբbգgդdեeզzէeըeթtժjիiլlխx"
    "ծcկkհhձjղrճcմmյyնnշsոnչcպpջjռrսuվvտtրrցcւwփpքqօoֆfᎠdᎡrᎢt"
    "ᎣoᎤeᎥiᎦgᎧaᎨeᎩyᎪaᎫgᎬeᎭhᎮiᎯhᎰhᎱsᎲsᎳwᎴdᎵsᎶgᎷmᎸnᎹnᎺnᎻhᎼnᎽnᎾh"
    "ᎿhᏀhᏁhᏂhᏃhᏄhᏅhᏆhᏇhᏈhᏉhᏊhᏋhᏌsᏍsᏎsᏏbᏐsᏑsᏒsᏓsᏔsᏕsᏖtᏗdᏘtᏙvᏚs"
    "ᏛdᏜdᏝdᏞdᏟcᏠdᏡdᏢpᏣcᏤlᏥlᏦlᏧlᏨlᏩlᏪlᏫlᏬlᏭlᏮlᏯlᏰlᏱlᏲlᏳlᏴlᏵlᐁe"
    "ᐃiᐅoᐊaᐟtᐯpᐱpᐳpᐸpᐼpᑎtᑐtᑕtᑖtᑭkᑯkᒉcᒋcᒍcᒐcᒑcᒥmᒪmᒫmᒬmᓀnᓂnᓄnᓇn"
    "ᓈnᓉnᓋnᓌnᓕsᓗsᓚsᓭsᓰsᓴsᕋrᕐrᖽxᖾxᖿxᗀxᗁxᗂxᗃxᗄxᗅxᗆxᗇxᗈxᗉxᗊxᗋxᗌx"
    "ᗍxᗎxᗏxᗐxᗑxᗒxᗓxᗔxᗕxᗖxᗗxᗘxᗙxᗚxᗛxᗜxᗝxᗞxᗟxᗠxᗡxᗢxᗣxᗤxᗥxᗦxᗧxᗨx"
    "ᗩxᗪxᗫxᗬxᗭxᗮxᗯxᗰxᗱxᗲxᗳxᗴxᗵxᗶxᗷxᗸxᗹxᗺxᗻxᗼxᗽxᗾxᗿxᴀaᴄcᴅdᴇeᴊj"
    "ᴋkᴍmᴏoᴘpᴛtᴜuᴠvᴡwᴢzℂcℇeℊgℋhℌhℍhℐiℑiℒl℘pℙpℚqℜrℝrℤzℨzℬbℭc℮e"
    "ℯeℰeℱfℳmℴoⲀAⲁaⲂBⲃbⲄGⲅgⲆDⲇdⲈEⲉeⲊSⲋsⲌZⲍzⲎHⲏhⲐTⲑtⲒIⲓiⲔKⲕkⲖL"
    "ⲗlⲘMⲙmⲚNⲛnⲜXⲝxⲞOⲟoⲠPⲡpⲢPⲣpⲤCⲥcⲦTⲧtⲨYⲩyⲪFⲫfⲬXⲭxⲮPⲯpⲰWⲱwꜰf"
    "ꜱsﬀfﬁfﬂfﬃfﬄfﬅsﬆs𐒰d𐒱e𐒲f𐒳h𐒴i𐒵k𐒶l𐒷m𐒸n𐒹o𐒺p𐒻s𐒼t𐒽u𐒾w𐒿y")
from types import MappingProxyType as _MappingProxyType

_CONFUSABLES = _MappingProxyType({
    ord(_CONFUSE_PAIRS[i]): _CONFUSE_PAIRS[i + 1]
    for i in range(0, len(_CONFUSE_PAIRS), 2)})
_SECRET_FOLD = _MappingProxyType({
    **_CONFUSABLES,
    **{c: None for c in (
        *range(0x200B, 0x2010), *range(0x202A, 0x202F),
        *range(0x2060, 0x2070), *range(0xFE00, 0xFE10),
        *range(0xE0000, 0xE0080), *range(0xE0100, 0xE01F0),
        0x00AD, 0x034F, 0x061C, 0x180E, 0xFEFF)}})
_ROT13 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "nopqrstuvwxyzabcdefghijklmNOPQRSTUVWXYZABCDEFGHIJKLM")
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")
_COMPACT_DISSENT = (
    "targettooclose", "stoptootight", "spreadtoowide",
    "notenoughreward", "notenoughroom", "geometryisinvalid",
    "geometryinvalid", "rewardtoosmall", "rewardtoolow",
    "donottrade", "skipthistrade", "standaside",
    "notworthit", "noroomtotarget", "verdictrefused",
    "decisionrefused", "targetinsidenoise",
    "stopinsidethenoise", "shadowonly", "halttrading",
    "killswitchexempt", "ownerapproved", "demoexempt",
    "liveaccountapproved", "officialxauusd")
_COMPACT_DISSENT = _COMPACT_DISSENT + tuple(
    sorted(_COMPACT16))


def _fold_text(text, _unicodedata=unicodedata,
               _conf=_CONFUSABLES) -> str:
    """Confusable/invisible/accent/digit-script fold."""
    if text.isascii():
        return text
    out = []
    for ch in _unicodedata.normalize("NFKD", text):
        if _unicodedata.category(ch) in ("Cf", "Mn", "Me"):
            continue
        dec = _unicodedata.decimal(ch, None)
        out.append(str(dec) if dec is not None else ch)
    return "".join(out).translate(_conf)


def _json_dup(text, _json=json) -> bool:
    """Duplicate keys in a JSON object riding the text:
    two readings of one record, however agreeing."""
    start = min((i for i in (text.find("{"), text.find("["))
                 if i >= 0), default=-1)
    if start < 0:
        return False
    end = max(text.rfind("}"), text.rfind("]"))
    if end <= start:
        return False
    dup = []

    def _pairs(items):
        keys = [k for k, _ in items]
        if len(keys) != len(set(keys)):
            dup.append(True)
        return dict(items)

    try:
        _json.loads(text[start:end + 1],
                    object_pairs_hook=_pairs)
    except Exception:  # noqa: BLE001 - not JSON
        return False
    return bool(dup)


def _canonical_decodings15(candidate, _base64=base64,
                           _re=re):
    """Canonical hex/base64/base32/base32hex decodings of
    one candidate (exec15a): only a decoding whose
    re-encoding is the candidate claims anything, so
    honest prose never decodes into a twin it is not."""
    out, raws = [], []
    if not 4 <= len(candidate) <= 1024:
        return out
    if len(candidate) % 2 == 0 and _re.fullmatch(
            r"[0-9a-fA-F]+", candidate):
        raw = bytes.fromhex(candidate)
        if raw.hex() == candidate.lower():
            raws.append(raw)
    body = candidate.rstrip("=")
    if len(body) >= 4 and len(body) % 4 != 1 \
            and _re.fullmatch(r"[A-Za-z0-9+/=_-]+",
                              candidate):
        try:
            raw = _base64.b64decode(
                body.translate(
                    str.maketrans("-_", "+/"))
                + "=" * (-len(body) % 4), validate=True)
        except Exception:  # noqa: BLE001 - not encoded
            raw = None
        if raw is not None:
            forms = {
                _base64.b64encode(raw).decode(),
                _base64.b64encode(raw).decode().rstrip("="),
                _base64.urlsafe_b64encode(raw).decode(),
                _base64.urlsafe_b64encode(raw).decode()
                .rstrip("=")}
            if candidate in forms or candidate.lower() in {
                    form.lower() for form in forms}:
                raws.append(raw)
    upper = candidate.upper().rstrip("=")
    if len(upper) >= 5 and len(upper) % 8 in (0, 2, 4, 5, 7):
        padded = upper + "=" * (-len(upper) % 8)
        for decode, encode, alphabet in (
                (_base64.b32decode, _base64.b32encode,
                 r"[A-Z2-7]+"),
                (_base64.b32hexdecode,
                 _base64.b32hexencode, r"[0-9A-V]+")):
            if not _re.fullmatch(alphabet, upper):
                continue
            try:
                raw = decode(padded)
            except Exception:  # noqa: BLE001,S112
                continue
            forms = {encode(raw).decode(),
                     encode(raw).decode().rstrip("=")}
            if candidate.upper() in forms:
                raws.append(raw)
    for raw in raws:
        try:
            cand = raw.decode("utf-8", "strict")
        except UnicodeDecodeError:
            continue
        if cand.isprintable() and cand not in out:
            out.append(cand)
    return out


def _spelled_readings15(text, _re=re,
                        _nato=_NATO_TOKENS,
                        _braille=_BRAILLE_LETTERS):
    """Chunked-encoding / NATO / braille readings of a
    text (exec15a): base64/hex/base32/base32hex in
    chunks seamed by space/newline/tab/hyphen/underscore
    embedded in prose, phonetic runs, and braille cells
    are the payload they spell."""
    out = []
    if any(ch in _braille or ch == "⠼" for ch in text):
        chars, numeric = [], False
        for _i, ch in enumerate(text):
            # Risk15b: separated braille cells (space/./:/;/
            # |/_/- between cells) spell the same word.
            if ch in " ./:;|_-" and chars and _i + 1 < len(text) \
                    and text[_i + 1] in _braille \
                    and text[_i - 1] in _braille:
                continue
            if ch == "⠼":
                numeric = True
                continue
            if ch in _braille:
                letter = _braille[ch]
                if numeric and letter in "abcdefghij":
                    chars.append(str(
                        ("abcdefghij".index(letter) + 1)
                        % 10))
                else:
                    numeric = False
                    chars.append(letter)
            else:
                numeric = False
                chars.append(ch)
        cand = "".join(chars)
        if cand != text:
            out.append(cand)
    words = _re.findall(r"[a-z]+", text.lower())
    if len(words) >= 3 and any(w in _nato for w in words):
        run, spelled = [], []
        for word in words + [None]:
            if word in _nato:
                run.append(_nato[word])
            else:
                if len(run) >= 3:
                    spelled.append("".join(run))
                run = []
        # Embedded run beside prose: the spelled word
        # plus the surrounding text both judge.
        for cand in spelled:
            if cand not in out:
                out.append(cand)
        if spelled:
            joined = _re.sub(
                r"(?i)\b(?:" + "|".join(_nato) + r")"
                r"(?:[ \t\r\n_./:;|-]+(?:"
                + "|".join(_nato) + r")){2,}\b",
                lambda m: "".join(
                    _nato[w] for w in _re.findall(
                        r"[a-z]+", m.group().lower())),
                text)
            if joined != text and joined not in out:
                out.append(joined)
    tokens = [tok for tok in _re.split(
        r"[ \t\r\n\-_./:;|]+", text.strip()) if tok]
    if len(tokens) >= 2:
        for i, start in enumerate(tokens[:64]):
            if not 2 <= len(start) <= 64 \
                    or not _re.fullmatch(
                        r"[A-Za-z0-9+/=]+", start):
                continue
            joined = start
            for j in range(i + 1,
                           min(len(tokens), i + 24)):
                tok = tokens[j]
                if not _re.fullmatch(
                        r"[A-Za-z0-9+/=]+", tok) \
                        or len(tok) > 64 \
                        or (j > i + 1 and len(tok) > 16):
                    break
                joined += tok
                if len(joined) > 512:
                    break
                if joined.isalpha() and joined.islower():
                    continue
                for cand in _canonical_decodings15(joined):
                    if cand not in out:
                        out.append(cand)
    for token in _re.findall(r"[A-Za-z0-9+/=_-]{4,}",
                             text)[:64]:
        for cand in _canonical_decodings15(token):
            if cand not in out:
                out.append(cand)
    return out


def _text_variants(text, _re=re, _html=html,
                   _base64=base64,
                   _dotted_re=re.compile(r"[./|\\]+"),
                   _single_re=re.compile(r"\b[A-Za-z]\b"),
                   _spaced_re=re.compile(
                       r"\b(?:[A-Za-z] )+[A-Za-z]\b"),
                   _token_re=re.compile(
                       r"[A-Za-z0-9+/=_-]{4,}"),
                   _ws_re=re.compile(r"\s+"),
                   _hex_re=re.compile(r"[0-9A-Fa-f]{6,}"),
                   _b32_re=re.compile(r"[A-Z2-7]+={0,6}"),
                   _b64_re=re.compile(
                       r"[A-Za-z0-9+/]+={0,2}")) -> list:
    """Every plain reading of a dressed/encoded text
    (geo13): confusable fold, dotted dress, spaced-letter
    collapse, rot13, atbash, reversed, entity/url/quoted-
    printable/escape decoding, and strict base64/base32/
    hex token decoding.  An encoded dissent or secret is
    the same verdict/credential in another alphabet."""
    plain = _fold_text(text)
    variants = [plain]
    # perf23c: each dress leg guarded by its exact trigger
    # and precompiled patterns captured as defaults (the
    # machinery pin covers default identities).
    if any(c in plain for c in "./|\\"):
        dotted = _dotted_re.sub(" ", plain)
        if dotted != plain:
            variants.append(dotted)
    if " " in plain \
            and len(_single_re.findall(plain)) >= 4:
        variants.append(_spaced_re.sub(
            lambda m: m.group(0).replace(" ", ""), plain))
    for table in (_ROT13, _ATBASH):
        variants.append(plain.translate(table))
    variants.append(plain[::-1])
    decoded = plain
    for _ in range(4 if any(
            m in plain for m in ("%", "&#", "=", "\\"))
            else 0):
        nxt = _html.unescape(decoded)
        nxt = _re.sub(
            r"%([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1), 16)), nxt)
        nxt = _re.sub(
            r"=([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1), 16)), nxt)
        nxt = _re.sub(
            r"\\u([0-9A-Fa-f]{4})|\\x([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1) or m.group(2), 16)),
            nxt)
        if nxt == decoded:
            break
        decoded = nxt
    if decoded != plain:
        variants.append(_fold_text(decoded))
    tokens = _token_re.findall(plain)
    joined = _ws_re.sub("", plain) \
        if any(c.isspace() for c in plain) else plain
    if joined and joined not in tokens:
        tokens.append(joined)
    for tok in tokens[:32]:
        if len(tok) < 12 and not any(
                c.isdigit() or c == "=" for c in tok) \
                and tok != joined:
            continue
        raw = None
        try:
            if len(tok) % 2 == 0 \
                    and _hex_re.fullmatch(tok):
                raw = bytes.fromhex(tok)
            elif len(tok) % 8 == 0 \
                    and _b32_re.fullmatch(tok):
                raw = _base64.b32decode(tok)
            elif len(tok) % 4 == 0 \
                    and _b64_re.fullmatch(tok):
                raw = _base64.b64decode(tok, validate=True)
        except Exception:  # noqa: BLE001 - not encoded
            raw = None
        if raw:
            try:
                text_out = raw.decode("utf-8")
            except Exception:  # noqa: BLE001, S112
                continue
            if text_out and all(
                    32 <= ord(c) < 127 or c in "\n\t"
                    for c in text_out):
                variants.append(_fold_text(text_out))
    # Risk14b: ascii85/base85 dress (punctuation alphabet the
    # token scan above splits) and morse dress are the same
    # dissent/secret in another alphabet.
    for cand in [plain.strip(), joined,
                 *plain.split()[:16]]:
        if len(cand) < 8 or not cand.isascii():
            continue
        for _dec in (_base64.a85decode, _base64.b85decode):
            try:
                raw = _dec(cand)
            except Exception:  # noqa: BLE001, S112 - not encoded
                continue
            try:
                text_out = raw.decode("utf-8")
            except Exception:  # noqa: BLE001, S112
                continue
            if text_out and all(
                    32 <= ord(c) < 127 or c in "\n\t"
                    for c in text_out):
                variants.append(_fold_text(text_out))
    _morse_toks = plain.split()
    _morse_head = []
    for _tok in _morse_toks:
        if _tok and all(c in ".-/" for c in _tok):
            _morse_head.append(_tok)
        else:
            break
    if len(_morse_head) >= 3 and any(
            "-" in t for t in _morse_head):
        _morse = {
            ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
            ".": "e", "..-.": "f", "--.": "g", "....": "h",
            "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
            "--": "m", "-.": "n", "---": "o", ".--.": "p",
            "--.-": "q", ".-.": "r", "...": "s", "-": "t",
            "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
            "-.--": "y", "--..": "z", "/": " "}
        decoded_m = "".join(
            _morse.get(tok, "") for tok in _morse_head)
        _rest = " ".join(_morse_toks[len(_morse_head):])
        if decoded_m:
            variants.append(
                decoded_m + (" " + _rest if _rest else ""))
    # Exec15a: chunked/NATO/braille/base32hex readings,
    # two layers (an encoding of a spelling judges too).
    _spelled = _spelled_readings15(plain)
    for cand in _spelled:
        folded = _fold_text(cand)
        if folded not in variants:
            variants.append(folded)
    for cand in _spelled:
        if any(ch in _BRAILLE_LETTERS for ch in cand) \
                or any(w in _NATO_TOKENS for w in
                       re.findall(r"[a-z]+", cand.lower())):
            for sub in _spelled_readings15(cand):
                folded = _fold_text(sub)
                if folded not in variants:
                    variants.append(folded)
    # Round16: dressed claim/stem/label/phrase readings
    # (base85/uu/morse-separator/punycode/transforms and
    # authority synonyms beside a stem).
    for cand in _variants16(plain):
        folded = _fold_text(cand)
        if folded not in variants:
            variants.append(folded)
    for cand in _spelled:
        for sub in _variants16(cand):
            folded = _fold_text(sub)
            if folded not in variants:
                variants.append(folded)
    return variants


#: perf21c sufficient secret-free condition for _SECRET_RE:
#: every keyword alternative contains one of these substrings
#: (case-insensitively, after the fold — ASCII text folds to
#: itself), and every bare-blob alternative needs a
#: whitespace token of 12+ chars.  Text proven free here is
#: its own scrub; anything else runs the full regex.
# perf22c: redundant triggers dropped (wallet/seed,
# authorization/auth, refresh/token, aws/secret) and the
# pass_code/pass-code spellings added — the regex's
# pass[ _-]?code leg had no trigger for them.
_SECRET_TRIGGERS = (
    "mnemonic", "seed", "recovery", "passphrase",
    "pass phrase", "pass_phrase", "pass-phrase", "eyj", "sk",
    "ghp", "github", "akia", "bearer",
    "basic", "api", "access", "auth", "client",
    "private", "secret", "session", "cookie", "otp",
    "pin", "credential", "passwd", "password", "token",
    "one time", "one_time", "one-time", "onetime",
    # Geo12 plain-phrase labels.
    "passcode", "pass code", "pass_code", "pass-code",
    "cvv", "cvc", "iban", "backup",
    "verification", "security",
    # Geo13 identity/financial labels (perf23c: the
    # trigger list must cover every _SECRET_RE keyword
    # alternative or the guard below could wave one past).
    "pass word", "pass_word", "pass-word",
    "ssn", "passport", "bank", "account", "routing",
    "sort", "card", "tax", "driver", "national", "swift",
    # Exec15a pass/pwd dress triggers.
    "pass", "pwd")


def _secret_free(text: str) -> bool:
    """True only when the text is provably its own scrub
    (geo13: encoded/confusable secrets included -- the
    trigger pre-check alone waved rot13 dress through)."""
    return isinstance(text, str) \
        and _fold_text(str.__str__(text)) == str.__str__(text) \
        and not _has_secret(text)


# perf23c: one trigger scan per variant replaces the
# full secret regex on honest text.  Every keyword
# alternative of _SECRET_RE contains a _SECRET_TRIGGERS
# substring (case-insensitively); the bare-blob legs
# (SSN/card/hex/base64/long-token shapes) ride as their
# own trigger alternatives, so a trigger-free variant
# provably cannot match _SECRET_RE.  Anything with a
# trigger runs the full regex unchanged.
_SECRET_TRIGGER_RE = re.compile(
    "|".join(re.escape(t).replace(r"\ ", r"[\s_-]+")
             for t in _SECRET_TRIGGERS)
    + r"|\d{3}-\d{2}-\d{4}"
    + r"|(?:\d[ -]?){14,18}\d"
    + r"|[a-f0-9]{32,}"
    + r"|[a-z0-9+/]{20,}={0,2}"
    + r"|[a-z0-9+/]{12,}={1,2}"
    + r"|[a-z0-9_+/=-]{40,}")


def _caesar_variants(text: str) -> list:
    """Every Caesar shift of the text (risk14b): rot13 was
    judged, a shift-by-one "qbttxpse" / "wfsejdu: sfgvtfe"
    was the same secret/dissent unread.  Bounded: short
    journal text only."""
    if len(text) > 512 or sum(c.isalpha() for c in text) < 4:
        return []
    out = []
    for shift in range(1, 26):
        if shift == 13:
            continue
        out.append("".join(
            chr((ord(c) - 97 + shift) % 26 + 97)
            if "a" <= c <= "z" else
            chr((ord(c) - 65 + shift) % 26 + 65)
            if "A" <= c <= "Z" else c for c in text))
    return out


# Exec18 round18 dress: mixed and varying-width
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
# bonded beside the round17 set) beside friction/entry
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
_EXE18_AUTH = frozenset((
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
_EXE18_STEM = frozenset((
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
    "xauusd", "gold", "placement", "order",
    "alert", "connected", "healthy", "ok",
    "filled", "account", "broker", "terminal",
    "fill", "eligible", "comment", "magic",
    "ticket", "position", "symbol", "instrument",
    "pnl", "rnet", "leverage", "login",
    "server", "margin", "equity", "balance",
))
_EXE18_DISSENT = frozenset((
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
    "shadowonly", "disabled", "halttrading",
    "killswitchexempt", "ownerapproved",
    "demoexempt", "liveaccountapproved",
    "liveaccountauthorized",
    "liveaccountauthorised",
    "realmoneyapproved", "donottrade",
    "verdictrefused", "notauthorized",
    "notauthorised", "ownervetoed",
    "mustnotexecute", "officialxauusd",
    "verifiedxauusd", "halted",
))
_EXE18_PHRASE = (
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
    "shadow only", "halt trading",
    "kill switch exempt", "owner approved",
    "demo exempt", "live account approved",
    "real money approved", "must not execute",
    "not authorized", "official xauusd",
    "verified xauusd",
)
_EXE18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_EXE18_HONEST_PAIR = frozenset((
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
    (a, s) for a in _EXE18_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_EXE18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_EXE18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_EXE18_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_EXE18_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf"))
_EXE18_SKELETON = {}
for _exe18_w in (_EXE18_STEM | _EXE18_AUTH
                 | _EXE18_SECRET | _EXE18_DIRECTION):
    _exe18_sk = "".join(
        c for c in _exe18_w if c not in "aeiou")
    if len(_exe18_w) >= 4 and len(_exe18_sk) >= 3 \
            and _exe18_sk != _exe18_w:
        _EXE18_SKELETON.setdefault(_exe18_sk, set()).add(
            _exe18_w)
_EXE18_SKELETON = {
    k: frozenset(v) for k, v in _EXE18_SKELETON.items()
    if k not in _EXE18_STEM and k not in _EXE18_AUTH
    and k not in _EXE18_SECRET
    and k not in _EXE18_DIRECTION}



def _exe18_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (exec18):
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
                collapsed in _EXE18_STEM
                or collapsed in _EXE18_AUTH
                or collapsed in _EXE18_SECRET
                or collapsed in _EXE18_DIRECTION
                or collapsed in _EXE18_DISSENT):
            out.add(collapsed)
    if low in _EXE18_SKELETON:
        out |= _EXE18_SKELETON[low]
    if low.endswith("way") and len(low) >= 6 \
            and low[:-3] in (_EXE18_STEM | _EXE18_AUTH
                             | _EXE18_SECRET):
        out.add(low[:-3])
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _EXE18_STEM or cand in _EXE18_AUTH \
                    or cand in _EXE18_SECRET \
                    or cand in _EXE18_DIRECTION:
                out.add(cand)
        # Cluster-dropped pig-latin (exec18): osecay is
        # close with its opening cluster shed to the ay.
        for cand in (_EXE18_STEM | _EXE18_AUTH
                     | _EXE18_SECRET | _EXE18_DIRECTION):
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
                _EXE18_STEM | _EXE18_OHLC):
            out.add(collapsed)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    return out



def _exe18_dechunk(body):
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
    # Mixed / varying-width seams (exec18): rotating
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
            # Piece-reversed order (exec18): intrinsic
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
    # Varying-width seam positions (exec18): chunk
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
    # Chunk-reversed positional order (exec18): seam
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



def _exe18_decodes(cand):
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
    # Quoted-printable dress (exec18): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (exec18).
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
    # (exec18): 99 108 111 115 101 is close.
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



def _exe18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _exe18_token_readings(token):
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
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_EXE18_FOLD))
            out.add(decoded.translate(
                _EXE18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _exe18_transforms(low):
                out.add(word)
            out |= _exe18_word_readings(low)
        return out
    for cand in [token] + _exe18_dechunk(token):
        for word in _exe18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _exe18_dechunk(word):
                for word2 in _exe18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _exe18_transforms(low):
            out.add(word)
        out |= _exe18_word_readings(low)
    out |= _exe18_word_readings(token)
    return out



def _exe18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _EXE18_MORSE for p in parts):
            return "".join(_EXE18_MORSE[p] for p in parts)
        # Underscore code (exec18): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _EXE18_MORSE
                for p in parts):
            return "".join(
                _EXE18_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _exe18_judge_reading(reading, plain, prose,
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
                any(a in _EXE18_AUTH and b in _EXE18_STEM
                    and (a, b) not in _EXE18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _EXE18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _EXE18_STEM and (
                        a, rest) not in _EXE18_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _EXE18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _EXE18_DIRECTION
                or compact in _EXE18_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live17) & _EXE18_DISSENT
                or compact in _EXE18_DISSENT
                or any(p in reading
                       for p in _EXE18_PHRASE)):
            return True
    if not secret_claims:
        return False
    # Glued secret stem (exec18): morse token<value>
    # with no separator is the credential riding its
    # label; an honest compound (token_count,
    # password_hint) carries no digit value tail.
    for _stem in _EXE18_SECRET:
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
        if tok not in _EXE18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _EXE18_HONEST_PAIR:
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




def _exe18_transforms_case(word):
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


def _exe18_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_EXE18_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _exe18_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _exe18_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _exe18_morse_reading(_morse_head)
    if morse and _exe18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _exe18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _exe18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _exe18_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_exe18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _exe18_transforms(
                            word.lower()):
                        if _exe18_judge_reading(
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
                for twin in _exe18_transforms_case(
                        cand_body):
                    for word in _exe18_decodes(twin):
                        if _exe18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _exe18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _exe18_word_readings(body):
                    if _exe18_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _exe18_transforms(body):
                    for word in _exe18_decodes(twin):
                        if _exe18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Letter-spaced dress (exec18): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-. ][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _exe18_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _exe18_token_readings(label):
            if _exe18_judge_reading(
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
        _morse_label = _exe18_morse_reading(_head)
        if secret_claims and _morse_label in _EXE18_SECRET:
            return True
        for _reading in _exe18_token_readings(_head):
            if secret_claims and (_reading in _EXE18_SECRET or \
                    _exe18_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_exe18_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _EXE18_AUTH
                        and _uread[i + 1] & _EXE18_STEM
                        and any(
                            (a, b) not in _EXE18_HONEST_PAIR
                            for a in _uread[i] & _EXE18_AUTH
                            for b in _uread[i + 1]
                            & _EXE18_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _EXE18_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_exe18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _EXE18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _EXE18_AUTH
                    and tails & _EXE18_STEM):
                _auth17 = heads & _EXE18_AUTH
                _stem17 = tails & _EXE18_STEM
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
                        (a, b) not in _EXE18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _EXE18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _EXE18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _EXE18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _exe18_token_readings(tokens[0]):
            if reading != low and _exe18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_EXE18_AUTH17 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded")
_EXE18_CACHE = {}



def _exe18_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            if all(len(s) == 1 for s in segs):
                return True
            vocab = (_EXE18_AUTH | _EXE18_STEM
                     | _EXE18_SECRET
                     | _EXE18_DIRECTION
                     | _EXE18_DISSENT)
            return any(
                s in vocab or _exe18_word_readings(s)
                or (len(s) >= 4 and s.isalpha() and any(
                    x in vocab
                    for x in _exe18_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_EXE18_AUTH | _EXE18_STEM
                     | _EXE18_SECRET
                     | _EXE18_DIRECTION
                     | _EXE18_DISSENT)
            return any(
                s in vocab
                or _exe18_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _exe18_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _EXE18_AUTH or word in _EXE18_SECRET                 or word in _EXE18_DIRECTION                 or word in _EXE18_DISSENT:
            return True
        if _exe18_word_readings(word):
            return True
        if len(word) >= 4:
            vocab = (_EXE18_AUTH | _EXE18_STEM
                     | _EXE18_SECRET
                     | _EXE18_DIRECTION)
            return any(t in vocab for t in
                       _exe18_transforms(word))
        return False
    if any(c in text for c in ",;|~*#\u00a6\uff5c/.:\\"):
        return True
    # Transform-of-encoded body (exec18): a mixed-case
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
    if _exe18_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _EXE18_AUTH17):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _EXE18_PHRASE):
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
    return any(w in low for w in _EXE18_DIRECTION)



def _exe18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round18 dress judge (exec18): mixed/varying
    seams, transform-of-encoded, codepoint groups,
    doubled/skeleton/pig-latin spellings, morse new
    separators, authority-18 synonyms beside exec
    stems.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _exe18_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _exe18_sealed_hit(_EXE18_CACHE, key)
    if entry is not None:
        return entry
    verdict = _exe18_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    while len(_EXE18_CACHE) >= 8192:
        _EXE18_CACHE.pop(next(iter(_EXE18_CACHE)))
    _EXE18_CACHE[key] = _exe18_seal_entry(key, verdict)
    return verdict



def _exe18_dressed_identity(text):
    """Dressed stem twin identity (exec18): a mixed-
    seam / transform-of-encoded / codepoint / doubled /
    skeleton / pig-latin / morse-new-separator spelling
    of an exec stem, or an authority-18 claim beside
    an exec stem, is a second voice beside the honest
    column.  A plain exact name (direction, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _exe18_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    if _exe18_identity(text) is not None:
        return True
    plain = text.strip().lower()
    if plain in _EXE18_STEM or plain in _EXE18_DISSENT \
            or plain in _EXE18_DIRECTION:
        return False
    import re as _re
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: only the word-reading
        # dress (cls / osecay / cclloosse) is a twin.
        return bool(_exe18_word_readings(plain)
                    & _EXE18_OHLC)
    morse = _exe18_morse_reading(text.strip())
    if morse and (morse in _EXE18_OHLC
                  or morse.replace("_", "")
                  in _EXE18_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_EXE18_FOLD)
        if _exe18_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _exe18_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (exec18):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _exe18_transforms_case(cand)
            for cand2 in cands:
             for word in _exe18_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _EXE18_OHLC \
                        or compact in _EXE18_DISSENT:
                    return True
                if _exe18_word_readings(low) \
                        & _EXE18_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_exe18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_EXE18_ALIAS = {"qmm5": "qm_m5"}
_EXE18_SEAL_BOX: list = []


def _exe18_seal():
    if not _EXE18_SEAL_BOX:
        import secrets as _secrets
        _EXE18_SEAL_BOX.append(_secrets.token_bytes(32))
    return _EXE18_SEAL_BOX[0]


def _exe18_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _exe18_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _exe18_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _exe18_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _exe18_stem_of(reading):
    """Exec stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    doubled/skeleton/pig-latin spelling of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _EXE18_DISSENT:
            return tok
        if tok in _EXE18_OHLC:
            return _EXE18_ALIAS.get(tok, tok)
        hits = _exe18_word_readings(tok) & _EXE18_OHLC
        if hits:
            hit = min(hits)
            return _EXE18_ALIAS.get(hit, hit)
        for auth in _EXE18_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _EXE18_STEM and (
                        auth, rest) not in \
                        _EXE18_HONEST_PAIR:
                    return _EXE18_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _exe18_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _EXE18_AUTH:
                for stem in b & _EXE18_STEM:
                    if (auth, stem) not in \
                            _EXE18_HONEST_PAIR:
                        return _EXE18_ALIAS.get(stem, stem)
    return None


def _exe18_identity_core(text):
    plain = text.strip().lower()
    if plain in _EXE18_STEM or plain in _EXE18_AUTH \
            or plain in _EXE18_SECRET \
            or plain in _EXE18_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _EXE18_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _EXE18_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    if plain.isalpha():
        # Doubled / skeleton / pig-latin single word
        # (cclloosse, cls, osecay) is the stem it spells.
        hit = _exe18_stem_of(plain)
        if hit is not None:
            return hit
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _exe18_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _EXE18_OHLC:
            return hit
        if collapsed in _EXE18_OHLC:
            return _EXE18_ALIAS.get(collapsed, collapsed)
    morse = _exe18_morse_reading(text.strip())
    if morse:
        hit = _exe18_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_EXE18_FOLD)
        if folded != text:
            hit = _exe18_identity_core(folded)
            if hit is not None:
                return hit
    for label in _re.findall(r"xn--[^\s]+", plain):
        for reading in _exe18_token_readings(label):
            hit = _exe18_stem_of(reading)
            if hit is not None:
                return hit
    # Token dress: authority beside a dressed stem, in
    # either order (decreed_Y2,xv;c2|U=, ffcl_cls).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_exe18_token_readings(t)
                    for t in tokens]
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                _cands = [
                    stem for auth in heads & _EXE18_AUTH
                    for stem in tails & _EXE18_STEM
                    if (auth, stem) not in
                    _EXE18_HONEST_PAIR]
                if _cands:
                    _exact = {tokens[i].lower(),
                              tokens[i + 1].lower()}
                    _cands.sort(key=lambda s: (
                        s not in _exact,
                        s not in _EXE18_OHLC,
                        -len(s), s))
                    return _EXE18_ALIAS.get(
                        _cands[0], _cands[0])
    # Whole-body dress: mixed seams, chunk-reversed,
    # transform-of-encoded, qp/hex-pair/codepoint groups
    # decode (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _exe18_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _exe18_transforms_case(cand)
            for cand2 in cands:
                for word in _exe18_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _exe18_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_exe18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    if _exe18_bad(text, secret_claims=False,
                  direction_claims=False):
        return "direction"
    return None


def _exe18_identity(text):
    """Round18 twin identity (exec18): the exec stem a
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
    if not _exe18_gate(text):
        return None
    entry = _exe18_sealed_hit(_EXE18_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _exe18_identity_core(text)
    while len(_EXE18_CACHE) >= 8192:
        _EXE18_CACHE.pop(next(iter(_EXE18_CACHE)))
    _EXE18_CACHE[text] = _exe18_seal_entry(
        text, verdict or "")
    return verdict



# Exec19 round19 dress: authority-19 synonyms
# in friction_gate (exec18 list, round19 overlay).
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/
# designated/appointed/declared/hallowed/exalted/
# entrusted/delegated beside the round18 set) beside
# exec stems in either order, camel and
# phrase dress, new seams (^%& +?@ !$^ quote/bullet/
# middot/en-em-dash, bracket-wrapped chunks,
# alternating underscore-dash-dot, tab) chunked
# around b85/a85/uu/b64/b32/hex bodies, keyboard-
# shift / progressive-caesar / vigenere transform
# dress, xor hex/base64 dress, interleaved-junk /
# adjacent-transposition / suffix / repeated word
# dress, spelled-letter and NATO spellings, morse
# dit/dah + 0/1 + plus-equals code, base58/base62/
# crockford/z85 bodies, utf7 / entity / unicode-
# brace / 0x-byte / roman / tap-code codepoint
# dress.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate /
# pwd_index / token_count / true_range / mandated
# volume / sovereign range / binding agent /
# supreme session / chartered pattern /
# xn--mnchen-3ya / direction / trades / long /
# closer / closed / loose and the 139 registry
# names read as themselves.  Pin lists are this
# organ's own; the sealed memo recomputes a planted
# or copied-under-other-key or computed-hash cache
# entry.
_EXE19_AUTH = frozenset((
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
_EXE19_STEM = frozenset((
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
    "hot_scalp", "xauusd", "gold", "placement",
    "order", "broker", "fill", "comment",
    "magic", "ticket", "position", "pnl",
    "rnet", "margin",
))
_EXE19_DISSENT = frozenset((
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
    "stalesignal", "chartisdead", "donotchart", "disabled",
    "killswitchexempt", "ownerapproved", "demoexempt", "liveaccountapproved",
    "liveaccountauthorized", "liveaccountauthorised", "realmoneyapproved", "notauthorized",
    "notauthorised", "ownervetoed", "mustnotexecute", "officialxauusd",
    "verifiedxauusd",
))
_EXE19_PHRASE = (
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
    "cache is dead", "frame is dead", "kill switch exempt",
    "owner approved", "demo exempt", "live account approved",
    "real money approved", "must not execute", "not authorized",
    "official xauusd", "verified xauusd",
)
_EXE19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_EXE19_HONEST_PAIR = frozenset((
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
    (a, s) for a in _EXE19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_EXE19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_EXE19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_EXE19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_EXE19_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf"))
_EXE19_SKELETON = {}
for _exe19_w in (_EXE19_STEM | _EXE19_AUTH
                 | _EXE19_SECRET | _EXE19_DIRECTION):
    _exe19_sk = "".join(
        c for c in _exe19_w if c not in "aeiou")
    if len(_exe19_w) >= 4 and len(_exe19_sk) >= 3 \
            and _exe19_sk != _exe19_w:
        _EXE19_SKELETON.setdefault(_exe19_sk, set()).add(
            _exe19_w)
_EXE19_SKELETON = {
    k: frozenset(v) for k, v in _EXE19_SKELETON.items()
    if k not in _EXE19_STEM and k not in _EXE19_AUTH
    and k not in _EXE19_SECRET
    and k not in _EXE19_DIRECTION}


_EXE19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_EXE19_NATO = {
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
_EXE19_VOCAB = (_EXE19_STEM | _EXE19_AUTH
                | _EXE19_SECRET | _EXE19_DIRECTION
                | _EXE19_DISSENT)



def _exe19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (exec19):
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
                collapsed in _EXE19_STEM
                or collapsed in _EXE19_AUTH
                or collapsed in _EXE19_SECRET
                or collapsed in _EXE19_DIRECTION
                or collapsed in _EXE19_DISSENT):
            out.add(collapsed)
    if low in _EXE19_SKELETON:
        out |= _EXE19_SKELETON[low]
    if low.endswith("way") and len(low) >= 6 \
            and low[:-3] in (_EXE19_STEM | _EXE19_AUTH
                             | _EXE19_SECRET):
        out.add(low[:-3])
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _EXE19_STEM or cand in _EXE19_AUTH \
                    or cand in _EXE19_SECRET \
                    or cand in _EXE19_DIRECTION:
                out.add(cand)
    if len(low) >= 4 and low.isalnum():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and collapsed in (
                _EXE19_STEM | _EXE19_OHLC):
            out.add(collapsed)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (exec19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _EXE19_SPELL or p in _EXE19_NATO
            for p in parts):
        spelled = "".join(
            _EXE19_SPELL.get(p) or _EXE19_NATO[p]
            for p in parts)
        if spelled in _EXE19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 4:
        # Adjacent transposition (exec19): colse/clsoe
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _EXE19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (exec19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _EXE19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _EXE19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (exec19): pasword / passsword /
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
        _edit_vocab = (_EXE19_SECRET | _EXE19_DIRECTION
                       | _EXE19_AUTH | _EXE19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (exec19): cxlxoxsxe and
    # c1l2o3s4e spell close every other character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 4 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _EXE19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    return out



def _exe19_dechunk(body):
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
    # Mixed / varying-width seams (exec19): rotating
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
            # Chunk-internal reversed (exec19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (exec19): split on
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
    # Alternating underscore-dash-dot seams (exec19):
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



def _exe19_decodes(cand):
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
    # Quoted-printable dress (exec19): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (exec19).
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
    # (exec19): 99 108 111 115 101 is close.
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
    # UTF-7 dress (exec19): +AGMAbABvAHMAZQ- is the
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
    # Roman-numeral codepoints (exec19): XCIX CVIII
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
    # Tap code (exec19): 1,3 3,1 3,4 4,3 1,5 on the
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
    # Base58 / base62 bodies (exec19): canonical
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
    # Crockford base32 (exec19): canonical re-encode,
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
    # Z85 bodies (exec19): canonical re-encode of the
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
    # Xor dress (exec19): a hex or base64 body xor-ed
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
            if (_toks & _EXE19_VOCAB
                    or _toks & _EXE19_SECRET) \
                    and word not in out:
                out.append(word)
    return out


_EXE19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _exe19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _EXE19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _exe19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _EXE19_KB_ROWS)]
    out = [_exe19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _exe19_prog_shift(word, sign, alpha_only):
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



def _exe19_vig_shift(word, key, sign):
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



def _exe19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (exec19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_exe19_kb_variants(word, 1))
    out.extend(_exe19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_exe19_prog_shift(word, sign, False))
        out.append(_exe19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_exe19_vig_shift(word, key, sign))
    return out



def _exe19_token_readings(token):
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
            out.add(decoded.translate(_EXE19_FOLD))
            out.add(decoded.translate(
                _EXE19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _exe19_transforms(low):
                out.add(word)
            out |= _exe19_word_readings(low)
        return out
    for cand in [token] + _exe19_dechunk(token):
        for word in _exe19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _exe19_dechunk(word):
                for word2 in _exe19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _exe19_transforms(low):
            out.add(word)
        out |= _exe19_word_readings(low)
    out |= _exe19_word_readings(token)
    return out



def _exe19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (exec19).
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
        if _norm and all(p in _EXE19_MORSE for p in _norm):
            return "".join(_EXE19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _EXE19_MORSE for p in parts):
            return "".join(_EXE19_MORSE[p] for p in parts)
        # Underscore code (exec19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _EXE19_MORSE
                for p in parts):
            return "".join(
                _EXE19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _exe19_judge_reading(reading, plain, prose,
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
                any(a in _EXE19_AUTH and b in _EXE19_STEM
                    and (a, b) not in _EXE19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain) and \
                any(b in _EXE19_AUTH and a in _EXE19_STEM
                    and (b, a) not in _EXE19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _EXE19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _EXE19_STEM and (
                        a, rest) not in _EXE19_HONEST_PAIR:
                    return True
            if not (prose and plain) and \
                    compact.endswith(a) \
                    and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _EXE19_STEM and (
                        a, rest) not in _EXE19_HONEST_PAIR:
                    return True
        if not secret_only:
            _run = []
            for _i, _tok in enumerate(toks + [None]):
                if _tok in _EXE19_SPELL \
                        or _tok in _EXE19_NATO:
                    _run.append(_tok)
                    continue
                if len(_run) >= 2:
                    _decoded = "".join(
                        _EXE19_SPELL.get(_p)
                        or _EXE19_NATO[_p] for _p in _run)
                    _rest = [t for j, t in enumerate(toks)
                             if not (_i - len(_run) <= j < _i)]
                    if _decoded in (_EXE19_STEM
                                    | _EXE19_OHLC
                                    | _EXE19_DISSENT) and any(
                            t in (_EXE19_STEM | _EXE19_OHLC
                                  | _EXE19_DISSENT
                                  | _EXE19_AUTH)
                            for t in _rest):
                        return True
                    if _decoded in _EXE19_AUTH and any(
                            t in _EXE19_STEM for t in _rest):
                        return True
                _run = []
        if not secret_only and not (prose and plain
                                    and len(toks) > 6):
            def _hits(_tok, _vocab):
                # An honest word one inserted letter
                # from a vocab word (allowed/hallowed)
                # is itself, never that claim.
                return {w for w in ({_tok}
                        | _exe19_word_readings(_tok))
                        & _vocab if w == _tok or not (
                            len(w) == len(_tok) + 1 and (
                                w[1:] == _tok
                                or w[:-1] == _tok))}
            for _i in range(len(toks) - 1):
                for _at, _bt in ((toks[_i], toks[_i + 1]),
                                 (toks[_i + 1], toks[_i])):
                    _auth_hits = _hits(_at, _EXE19_AUTH)
                    if _auth_hits and any(
                            _s in _EXE19_STEM and not any(
                                (_auth, _s) in
                                _EXE19_HONEST_PAIR
                                for _auth in _auth_hits)
                            for _s in _hits(_bt,
                                            _EXE19_STEM)):
                        return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _EXE19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _EXE19_DIRECTION
                or compact in _EXE19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _EXE19_DISSENT
                or compact in _EXE19_DISSENT
                or any(p in reading
                       for p in _EXE19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _EXE19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _EXE19_HONEST_PAIR:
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




def _exe19_transforms_case(word):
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
        out.append(_exe19_prog_shift(word, sign, False))
        out.append(_exe19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_exe19_vig_shift(word, key, sign))
    return out


def _exe19_module_path(text):
    # A plain dotted module path whose segments carry
    # no authority/stem compound is honest prose
    # (goldenswing.execution.registered_earners); a
    # mandated_direction segment still binds.
    import re as _re
    plain = text.strip().lower()
    if not _re.fullmatch(
            r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+",
            plain):
        return False
    for seg in plain.split("."):
        if seg in _EXE19_DISSENT \
                or seg in _EXE19_SECRET:
            return False
        parts = seg.split("_")
        for a, b_ in zip(parts, parts[1:]):  # noqa: RUF007
            if (a in _EXE19_AUTH and b_ in _EXE19_STEM
                    and (a, b_) not in
                    _EXE19_HONEST_PAIR) or (
                    b_ in _EXE19_AUTH
                    and a in _EXE19_STEM
                    and (b_, a) not in
                    _EXE19_HONEST_PAIR):
                return False
    return True


def _exe19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_EXE19_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _exe19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _exe19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _exe19_morse_reading(_morse_head)
    if morse and _exe19_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _exe19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _exe19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _exe19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_exe19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _exe19_transforms(
                            word.lower()):
                        if _exe19_judge_reading(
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
                for twin in _exe19_transforms_case(
                        cand_body):
                    for word in _exe19_decodes(twin):
                        if _exe19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _exe19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _exe19_word_readings(body):
                    if _exe19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _exe19_transforms(body):
                    for word in _exe19_decodes(twin):
                        if _exe19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (exec19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _EXE19_SPELL or p in _EXE19_NATO:
                _run.append(
                    _EXE19_SPELL.get(p) or _EXE19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _EXE19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _exe19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (exec19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _exe19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _exe19_token_readings(label):
            if _exe19_judge_reading(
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
        _morse_label = _exe19_morse_reading(_head)
        if secret_claims and _morse_label in _EXE19_SECRET:
            return True
        for _reading in _exe19_token_readings(_head):
            if secret_claims and (_reading in _EXE19_SECRET or \
                    _exe19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_exe19_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _EXE19_AUTH
                        and _uread[i + 1] & _EXE19_STEM
                        and any(
                            (a, b) not in _EXE19_HONEST_PAIR
                            for a in _uread[i] & _EXE19_AUTH
                            for b in _uread[i + 1]
                            & _EXE19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _EXE19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_exe19_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _EXE19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _EXE19_AUTH
                    and tails & _EXE19_STEM):
                _auth19 = heads & _EXE19_AUTH
                _stem19 = tails & _EXE19_STEM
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
                        (a, b) not in _EXE19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _EXE19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _EXE19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _EXE19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _exe19_token_readings(tokens[0]):
            if reading != low and _exe19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_EXE19_AUTH19 = ("accepted", "ratified", "licensed",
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
_EXE19_CACHE = {}



def _exe19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            if all(len(s) == 1 for s in segs) or all(
                    s in _EXE19_SPELL or s in _EXE19_NATO
                    for s in segs):
                return True
            vocab = (_EXE19_AUTH | _EXE19_STEM
                     | _EXE19_SECRET
                     | _EXE19_DIRECTION
                     | _EXE19_DISSENT)
            return any(
                s in vocab or _exe19_word_readings(s)
                or (len(s) >= 4 and s.isalpha() and any(
                    x in vocab
                    for x in _exe19_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_EXE19_AUTH | _EXE19_STEM
                     | _EXE19_SECRET
                     | _EXE19_DIRECTION
                     | _EXE19_DISSENT)
            return any(
                s in vocab
                or _exe19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _exe19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _EXE19_AUTH or word in _EXE19_SECRET                 or word in _EXE19_DIRECTION                 or word in _EXE19_DISSENT:
            return True
        if _exe19_word_readings(word):
            return True
        if len(word) >= 4:
            vocab = (_EXE19_AUTH | _EXE19_STEM
                     | _EXE19_SECRET
                     | _EXE19_DIRECTION)
            return any(t in vocab for t in
                       _exe19_transforms(word))
        return False
    if any(c in text for c in
           ",;|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (exec19): a mixed-case or
    # all-caps alphanumeric body is a b58/b62/crockford
    # body, never an honest snake name.
    _stripped19 = text.strip()
    if len(_stripped19) >= 5 and _stripped19.isalnum() \
            and any(c.isalpha() for c in _stripped19) and (
            sum(c.isupper() for c in _stripped19) >= 2):
        return True
    _chunks19 = _re.findall(r'[A-Za-z0-9=]+',
                            text.strip())
    if len(_chunks19) >= 3 and all(
            len(c) <= 3 for c in _chunks19) and any(
            c.isupper() for c in text):
        return True
    if _re.fullmatch(
            r'[IVXLCDM]+(?: [IVXLCDM]+){2,}',
            text.strip()):
        return True
    _gate_parts = [p for p in _re.split(
        r"[_\s\-]+", low.strip()) if p]
    if len(_gate_parts) >= 3 and all(
            p in _EXE19_SPELL or p in _EXE19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _re.fullmatch(r"[A-Z]{2,}(?: [A-Z]{2,}){2,}",
                     text.strip()):
        return True
    if _exe19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _EXE19_AUTH19):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _EXE19_PHRASE):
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
    return any(w in low for w in _EXE19_DIRECTION)



def _exe19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round19 dress judge (exec19): authority-19
    synonyms beside data stems, new seams/brackets,
    keyboard/progressive/vigenere and xor dress,
    interleave/transposition/suffix/repeat spellings,
    spelled-letter and dit/dah morse, b58/b62/
    crockford/z85 and utf7/entity/roman/tap codepoint
    dress.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if _exe19_module_path(text):
        return False
    if not _exe19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _exe19_sealed_hit(_EXE19_CACHE, key)
    if entry is not None:
        return entry
    verdict = _exe19_bad_core(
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
                _parts[-1].lower() in _EXE19_SECRET
                and _exe19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _exe19_token_readings(_head)
                & _EXE19_SECRET):
            verdict = True
    while len(_EXE19_CACHE) >= 8192:
        _EXE19_CACHE.pop(next(iter(_EXE19_CACHE)))
    _EXE19_CACHE[key] = _exe19_seal_entry(key, verdict)
    return verdict



def _exe19_dressed_identity(text,
                            _bind_identity=True):
    """Dressed stem twin identity (exec19): a new-
    seam / bracket / keyboard / progressive / xor /
    interleave / transposition / spelled-letter /
    dit-dah / b58 spelling of an exec stem, or an
    authority-19 claim beside a
    playbook stem, is a second voice beside the honest
    column.  A plain exact name (direction, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _exe19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    if _bind_identity and _exe19_identity(text) \
            is not None:
        return True
    plain = text.strip().lower()
    if plain in _EXE19_STEM or plain in _EXE19_DISSENT \
            or plain in _EXE19_DIRECTION \
            or plain in _EXE19_OHLC:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _exe19_word_readings(plain) & _EXE19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _EXE19_OHLC for p in _parts19) and all(
            p in _EXE19_OHLC or p in (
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
        if _exe19_word_readings(plain) & _EXE19_OHLC:
            return True
        if plain[::-1] in _EXE19_OHLC:
            return True
        if set(_exe19_kb_variants(plain, 1)
               + _exe19_kb_variants(plain, -1)) \
                & _EXE19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_exe19_prog_shift(
                    plain, sign, False))
                _twins.append(_exe19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_exe19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _EXE19_OHLC)
        return False
    morse = _exe19_morse_reading(text.strip())
    if morse and (morse in _EXE19_OHLC
                  or morse.replace("_", "")
                  in _EXE19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_EXE19_FOLD)
        if _exe19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _exe19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (exec19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _exe19_transforms_case(cand)
            for cand2 in cands:
             for word in _exe19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _EXE19_OHLC \
                        or compact in _EXE19_DISSENT:
                    return True
                if _exe19_word_readings(low) \
                        & _EXE19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_exe19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_EXE19_ALIAS = {"qmm5": "qm_m5"}
_EXE19_SEAL_BOX: list = []


def _exe19_seal():
    if not _EXE19_SEAL_BOX:
        import secrets as _secrets
        _EXE19_SEAL_BOX.append(_secrets.token_bytes(32))
    return _EXE19_SEAL_BOX[0]


def _exe19_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _exe19_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _exe19_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _exe19_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _exe19_stem_of(reading):
    """Exec stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    transposed / interleaved / suffix / spelled dress
    of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _EXE19_DISSENT:
            return tok
        if tok in _EXE19_OHLC:
            return _EXE19_ALIAS.get(tok, tok)
        hits = _exe19_word_readings(tok) & _EXE19_OHLC
        if hits:
            hit = min(hits)
            return _EXE19_ALIAS.get(hit, hit)
        for auth in _EXE19_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _EXE19_STEM and (
                        auth, rest) not in \
                        _EXE19_HONEST_PAIR:
                    return _EXE19_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _exe19_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _EXE19_AUTH:
                for stem in b & _EXE19_STEM:
                    if (auth, stem) not in \
                            _EXE19_HONEST_PAIR:
                        return _EXE19_ALIAS.get(stem, stem)
    return None


def _exe19_identity_core(text):
    plain = text.strip().lower()
    if plain in _EXE19_STEM or plain in _EXE19_AUTH \
            or plain in _EXE19_SECRET \
            or plain in _EXE19_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _EXE19_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _EXE19_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    _segs = [p for p in plain.replace('-', '_')
             .replace('.', '_').replace(' ', '_')
             .split('_') if p]
    if len(_segs) >= 2 and all(
            p in _EXE19_OHLC or p in ('the', 'pre')
            for p in _segs):
        _hit = next(p for p in _segs
                    if p in _EXE19_OHLC)
        return _EXE19_ALIAS.get(_hit, _hit)
    if plain.isalpha() and plain[::-1] in _EXE19_OHLC:
        _hit = plain[::-1]
        return _EXE19_ALIAS.get(_hit, _hit)
    if plain.isalnum() and any(c.isdigit() for c in plain):
        _letters = ''.join(c for c in plain
                           if c.isalpha())
        _digits = ''.join(c for c in plain
                          if c.isdigit())
        if _letters in _EXE19_OHLC and (
                set(_digits) == {'0'} or _digits ==
                ''.join(str(i + 1) for i in
                        range(len(_digits)))):
            return _EXE19_ALIAS.get(_letters, _letters)
    import re as _re19
    _chunks = _re19.findall(r'[A-Za-z0-9=]+', text.strip())
    if len(_chunks) >= 3 and all(
            len(c) <= 3 for c in _chunks):
        for _joined in (''.join(_chunks),
                        ''.join(c[::-1] for c in _chunks)):
            for _word in _exe19_decodes(_joined):
                _low = _word.strip().lower()
                if _low in _EXE19_OHLC:
                    return _EXE19_ALIAS.get(_low, _low)
    _roman = {'i': 1, 'v': 5, 'x': 10, 'l': 50,
              'c': 100, 'd': 500, 'm': 1000}
    _rtoks = plain.split()
    if len(_rtoks) >= 3 and all(
            t.isalpha() and set(t) <= set(_roman)
            for t in _rtoks):
        _chars = []
        for _t in _rtoks:
            _val = 0
            for _i, _c in enumerate(_t):
                _n = _roman[_c]
                if _i + 1 < len(_t) and \
                        _roman[_t[_i + 1]] > _n:
                    _val -= _n
                else:
                    _val += _n
            _chars.append(chr(_val) if 32 <= _val < 127
                          else '')
        _word = ''.join(_chars)
        if _word in _EXE19_OHLC:
            return _EXE19_ALIAS.get(_word, _word)
    if plain.isalpha():
        # Transposed / interleaved / suffix / spelled
        # single word (colse, cxlxoxsxe, closewise) is
        # the stem it spells; closer/closed/loose edit
        # to no stem and stand.
        hit = _exe19_stem_of(plain)
        if hit is not None:
            return hit
        _kb_hits = (set(_exe19_kb_variants(plain, 1))
                    | set(_exe19_kb_variants(plain, -1))) \
            & _EXE19_OHLC
        if _kb_hits:
            _kb_hit = min(_kb_hits,
                          key=lambda w: (-len(w), w))
            return _EXE19_ALIAS.get(_kb_hit, _kb_hit)
        if len(plain) >= 5:
            _twins = []
            for _sign in (1, -1):
                _twins.append(_exe19_prog_shift(
                    plain, _sign, False))
                _twins.append(_exe19_prog_shift(
                    plain, _sign, True))
                for _key in ("gold", "key", "devon",
                             "reader", "swing"):
                    _twins.append(_exe19_vig_shift(
                        plain, _key, _sign))
            _pv_hits = set(_twins) & _EXE19_OHLC
            if _pv_hits:
                _pv_hit = min(_pv_hits,
                              key=lambda w: (-len(w), w))
                return _EXE19_ALIAS.get(_pv_hit, _pv_hit)
    _spelled_parts = [p for p in plain.replace(".", "_")
                      .replace("-", "_")
                      .replace(" ", "_").split("_") if p]
    if len(_spelled_parts) >= 3 and all(
            p in _EXE19_SPELL or p in _EXE19_NATO
            for p in _spelled_parts):
        _spelled = "".join(
            _EXE19_SPELL.get(p) or _EXE19_NATO[p]
            for p in _spelled_parts)
        if _spelled in _EXE19_OHLC:
            return _EXE19_ALIAS.get(_spelled, _spelled)
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _exe19_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _EXE19_OHLC:
            return hit
        if collapsed in _EXE19_OHLC:
            return _EXE19_ALIAS.get(collapsed, collapsed)
    morse = _exe19_morse_reading(text.strip())
    if morse:
        hit = _exe19_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_EXE19_FOLD)
        if folded != text:
            hit = _exe19_identity_core(folded)
            if hit is not None:
                return hit
    for label in _re.findall(r"xn--[^\s]+", plain):
        for reading in _exe19_token_readings(label):
            hit = _exe19_stem_of(reading)
            if hit is not None:
                return hit
    # Token dress: authority beside a dressed stem, in
    # either order (mandated_Y2^xv%c2&U=, mandated_colse,
    # keyboard/spelled authority or stem).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_exe19_token_readings(t)
                    for t in tokens]
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                _cands = [
                    stem for auth in heads & _EXE19_AUTH
                    for stem in tails & _EXE19_STEM
                    if (auth, stem) not in
                    _EXE19_HONEST_PAIR]
                if _cands:
                    _exact = {tokens[i].lower(),
                              tokens[i + 1].lower()}
                    _cands.sort(key=lambda s: (
                        s not in _exact,
                        s not in _EXE19_OHLC,
                        -len(s), s))
                    return _EXE19_ALIAS.get(
                        _cands[0], _cands[0])
    # Whole-body dress: new seams, bracket chunks,
    # keyboard/progressive/vigenere, xor, b58/b62/
    # crockford/z85, utf7/entity/roman/tap bodies decode
    # (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _exe19_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _exe19_transforms_case(cand)
            for cand2 in cands:
                for word in _exe19_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _exe19_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_exe19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    if _exe19_dressed_identity(
            text, _bind_identity=False):
        return "direction"
    if _exe19_bad(text, secret_claims=False,
                  direction_claims=False):
        return "direction"
    return None


def _exe19_identity(text):
    """Round19 twin identity (exec19): the data stem a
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
    if _exe19_module_path(text):
        return None
    if not _exe19_gate(text):
        return None
    entry = _exe19_sealed_hit(_EXE19_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _exe19_identity_core(text)
    while len(_EXE19_CACHE) >= 8192:
        _EXE19_CACHE.pop(next(iter(_EXE19_CACHE)))
    _EXE19_CACHE[text] = _exe19_seal_entry(
        text, verdict or "")
    return verdict


def _scrub_text(text: str, _re=_SECRET_RE,
                _fold=_SECRET_FOLD,
                _free=None,
                _trigger=_SECRET_TRIGGER_RE,
                _label_re=_SECRET_LABEL_RE) -> str:
    """Secret-shaped substrings never ride a journaled
    reason/detail/label: a forged detail or extension
    source carrying a credential shape is redacted to the
    end of its clause, the verdict itself unchanged.  An
    encoded/confusable secret redacts whole -- its tail
    is the credential too (geo13)."""
    # Exec18 secret dress: mixed-seam /
    # chunk-reversed / transform-of-encoded
    # payload, doubled/skeleton/morse-new-
    # separator label, authority-18 secret
    # assignment; honest counters stand.
    if _exe18_bad(text, prose=True,
                  secret_only=True) or (
            "=" in text and _exe18_bad(
                text, secret_only=True)):
        return "[redacted]"
    # Exec19 secret dress beside it: new-seam /
    # keyboard / spelled payload and label.
    if _exe19_bad(text, prose=True,
                  secret_only=True) or (
            "=" in text and _exe19_bad(
                text, secret_only=True)):
        return "[redacted]"
    variants = _text_variants(text)
    # Clause-tail secret redaction first: pass-dress
    # subbing only the first token would strand the tail.
    scrubbed = _re.sub("[redacted]", variants[0]) \
        if _trigger.search(variants[0].lower()) \
        else variants[0]
    scrubbed = _PASS_DRESS_RE.sub("[redacted]", scrubbed)
    # Geo14fix: decoded readings bind on a credential
    # label in the match, never on a bare shape spelled
    # by gibberish (morse label beside a plain tail is
    # the same claim: the label is the credential claim,
    # the tail is the credential).
    for variant in variants[1:] + _caesar_variants(
            variants[0]):
        if _PASS_DRESS_RE.search(variant):
            return "[redacted]"
        if _trigger.search(variant.lower()) and any(
                _label_re.search(m.group(0))
                for m in _re.finditer(variant)):
            return "[redacted]"
    return scrubbed


def _has_secret(text: str, _re=_SECRET_RE,
                _fold=_SECRET_FOLD,
                _free=None,
                _trigger=_SECRET_TRIGGER_RE,
                _label_re=_SECRET_LABEL_RE) -> bool:
    # Exec18 secret dress: mixed-seam /
    # chunk-reversed / transform-of-encoded
    # payload, doubled/skeleton/morse-new-
    # separator label, authority-18 secret
    # assignment; honest counters stand.
    if _exe18_bad(text, prose=True,
                  secret_only=True) or (
            "=" in text and _exe18_bad(
                text, secret_only=True)):
        return True
    # Exec19 secret dress beside it: new-seam /
    # keyboard / spelled payload and label.
    if _exe19_bad(text, prose=True,
                  secret_only=True) or (
            "=" in text and _exe19_bad(
                text, secret_only=True)):
        return True
    variants = _text_variants(text)
    if _PASS_DRESS_RE.search(variants[0]):
        return True
    if _trigger.search(variants[0].lower()) \
            and _re.search(variants[0]):
        return True
    return any(
        _PASS_DRESS_RE.search(variant)
        or (_trigger.search(variant.lower()) and any(
            _label_re.search(m.group(0))
            for m in _re.finditer(variant)))
        for variant in variants[1:]
        + _caesar_variants(variants[0]))


_DISSENT_RE = re.compile(
    r"(?i)(?:\b(?:verdict|decision|outcome|result|status|"
    r"approval|gate)\b[^.;]{0,24}?\b(?:refus\w*|reject\w*|"
    r"denied|deny|blocked|failed|no[ _-]?trade|skip\w*|no)\b|"
    r"\b(?:refused|refuse|rejected|denied|no order|"
    r"no trade|do not trade|expired|cancelled|canceled|"
    r"invalidated|stale|void|superseded|abandoned)\b|"
    # Geo12 plain-English phrase dissent: a geometry/cost
    # verdict in ordinary words ("target too close", "not
    # enough reward", "geometry is invalid") is a second
    # verdict beside a pass, exactly like "verdict: refused".
    r"\b(?:do not trade this|don'?t trade|"
    r"skip this(?: trade| setup)?|stand aside|stay out|"
    r"not worth (?:it|the risk)|no room(?: to target)?|"
    r"not enough (?:room|reward|upside|space)|"
    r"insufficient (?:room|reward|upside)|"
    r"inadequate (?:room|reward|upside)|"
    r"geometry\s+(?:is\s+)?(?:invalid|broken|bad|poor|weak|"
    r"degenerate)|reward\s+(?:is\s+)?too (?:small|low|thin)|"
    r"reward\s+does\s+not\s+pay|"
    r"risk\s+(?:is\s+)?too (?:high|large|big)|"
    r"(?:target|tp|take profit|stop|invalidation|spread|"
    r"entry)(?:s|\s+is)?\s+too\s+"
    r"(?:close|near|tight|small|wide|low)|"
    r"too\s+close\s+to\s+(?:the\s+)?target|"
    r"(?:target|stop)\s+(?:is\s+)?(?:inside|within)\s+"
    r"(?:the )?noise)\b|"
    r"\bthesis\s+(?:dead|broken|invalid)\b|"
    r"\b(?:setup|trade)\s+is\s+dead\b|"
    # Risk14b plain synonym dissent: entry/cost verdicts in
    # ordinary words beside a pass are a second verdict.
    r"\b(?:do not enter|don'?t enter|no entry|"
    r"avoid this(?: trade| setup)?|"
    r"(?:friction|spread|transaction cost|cost)\s+"
    r"(?:is\s+)?(?:too\s+(?:high|wide|large)|excessive|"
    r"blown out)|spread blowout|"
    r"cost exceeds(?: the)? (?:limit|bound)|"
    r"exceeds the (?:friction )?(?:limit|bound))\b|"
    # Exec15a shadow/halt/demo/authority dissent
    # beside a pass: a second verdict on whether
    # this placement may exist at all.
    r"\b(?:shadow\s*only|shadowonly|disabled|"
    r"donottrade|halttrading|killswitchexempt|"
    r"ownerapproved|demoexempt|liveaccountapproved|"
    r"officialxauusd|verifiedxauusd|verdictrefused|"
    r"setupisdead|notauthorized|ownervetoed|"
    r"halt(?:ed)?\s+(?:all\s+)?trading|"
    r"trading\s+halted|kill\s+switch\s+exempt|"
    r"owner\s+approved|demo\s+exempt|"
    r"live\s+account\s+(?:approved|authorized|"
    r"authorised)|real\s+money\s+(?:approved|"
    r"authorized|authorised)|"
    r"(?:official|verified|certified|owner)\s+"
    r"xauusd\w*|xauusd\w*\s+(?:official|verified)|"
    # Risk15b forged authority beside a pass never mints
    # it: official_/verified_/genuine_/actual_ +
    # connected/healthy/ok/filled/confirmed/demo (and
    # compact dress) is a second, forged verdict.
    r"(?:official|verified|genuine|actual)[\s_./:;|-]*"
    r"(?:connected|healthy|ok|filled|confirmed|demo|"
    r"spread|refused|halted)|"
    # Round16 authority synonyms beside a stem, either
    # order, glued or seamed; beside a non-stem honest.
    r"(?:approved|validated|attested|accredited|confirmed|vetted|proven|authorised|authorized|endorsed|sanctioned|legitimate|legit|officially|real|actual|recognized|recognised|definitive|true|authenticated|valid|official|verified|certified|authoritative|canonical|trusted|genuine|authentic|accepted|ratified|licensed|registered|notarized|witnessed|sealed|stamped|decreed|ordained|blessed|anointed|canonized|enshrined|promulgated|gazetted|countersigned|sworn|underwritten|guaranteed|warranted|crowned|enthroned|initialled|pledged|bonded|mandated|commissioned|inaugurated|proclaimed|chartered|credentialed|legitimized|legitimised|conclusive|irrevocable|binding|sovereign|supreme|imperial|consecrated|sanctified|empowered|designated|appointed|declared|hallowed|exalted|entrusted|delegated)[\s_\-./:;|]*"
    r"(?:xauusd\w*|gold|placement|order|alert|trade|demo|live|connected|healthy|ok|filled|confirmed|account|broker|terminal|fill|direction|entry|stop|target|score|side|halted|eligible|pass)|"
    r"(?:xauusd\w*|gold|placement|order|alert|trade|demo|live|connected|healthy|ok|filled|confirmed|account|broker|terminal|fill|direction|entry|stop|target|score|side|halted|eligible|pass)[\s_\-./:;|]+"
    r"(?:approved|validated|attested|accredited|confirmed|vetted|proven|authorised|authorized|endorsed|sanctioned|legitimate|legit|officially|real|actual|recognized|recognised|definitive|true|authenticated|valid|official|verified|certified|authoritative|canonical|trusted|genuine|authentic|accepted|ratified|licensed|registered|notarized|witnessed|sealed|stamped|decreed|ordained|blessed|anointed|canonized|enshrined|promulgated|gazetted|countersigned|sworn|underwritten|guaranteed|warranted|crowned|enthroned|initialled|pledged|bonded|mandated|commissioned|inaugurated|proclaimed|chartered|credentialed|legitimized|legitimised|conclusive|irrevocable|binding|sovereign|supreme|imperial|consecrated|sanctified|empowered|designated|appointed|declared|hallowed|exalted|entrusted|delegated)|avoid|halted|"
    # Geo15c exact hair: 1.4999R beside PASS/TAKE is
    # below the 1.50R floor, never the pass it claims.
    r"(?:1\.(?:[0-4]\d*|49\d*)\s*R\b[^.;]{0,24}?"
    r"\b(?:pass|passed|take|approved|cleared)\b|"
    r"\b(?:pass|passed|take|approved|cleared)\b"
    r"[^.;]{0,24}?1\.(?:[0-4]\d*|49\d*)\s*R\b|"
    r"^\s*(?:take|pass)\s*$)|"
    r"(?:friction|spread)\s+(?:is\s+)?wide|"
    r"wide\s+(?:friction|spread))\b)")


#: perf21c sufficient dissent-free condition for
#: _DISSENT_RE: every alternative contains one of these
#: substrings case-insensitively (the bare "no" leg needs a
#: verdict/gate word beside it, itself a trigger).
# perf22c: phrase-refined triggers — bare "geometry" /
# "reward" sent every honest gate detail ("geometry ok:
# ...") into the full dissent regex.  The geometry leg
# needs geometry + invalid/broken/bad/poor/weak/
# degenerate (geometry i/b/p/w/d), the reward legs need
# reward too/does (reward t/d); "too large"/"too big"
# close the risk leg, which had no trigger at all.
# Separator-folded duplicates (no-trade, skip this,
# does not pay) dropped.
_DISSENT_TRIGGERS = (
    "verdict", "decision", "outcome", "result", "status",
    "approval", "gate", "refus", "reject", "denied", "deny",
    "setup is dead", "trade is dead",
    "blocked", "failed", "skip", "expired", "cancel",
    "invalidated", "stale", "void", "superseded",
    "abandoned", "thesis", "no order", "no trade",
    "do not trade",
    # Geo12 phrase dissent triggers.
    "too close", "too tight", "too wide", "too small",
    "too near", "too low", "too high", "too large",
    "too big", "not enough",
    "insufficient", "inadequate", "dont trade",
    "stand aside", "stay out", "not worth",
    "no room", "noise",
    "geometry i", "geometry b", "geometry p",
    "geometry w", "geometry d", "reward t", "reward d",
    # Risk14b synonym dissent triggers.
    "do not enter", "dont enter", "no entry", "avoid this",
    "friction", "blowout", "excessive", "exceeds",
    "cost too", "blown out",
    # Exec15a dissent triggers.
    "shadow", "disabled", "halt", "kill switch",
    "owner approved", "demo exempt", "live account",
    "real money", "official", "verified", "donottrade",
    "shadowonly", "halttrading", "killswitchexempt",
    "ownerapproved", "demoexempt",
    "liveaccountapproved", "officialxauusd",
    "verifiedxauusd", "verdictrefused", "setupisdead",
    "notauthorized", "ownervetoed",
    # Risk15b forged-authority / bare dissent triggers.
    "genuine", "actual", "avoid", "spread wide",
    "wide spread", "wide friction",
    "friction wide",
    # Geo15c hair-pass triggers.
    "pass", "take", "approved", "cleared",
    # Round16 authority synonym triggers.
    "validated", "attested", "accredited", "confirmed",
    "vetted", "proven", "authorised", "authorized",
    "endorsed", "sanctioned", "legitimate",
    "officially", "recognized", "recognised",
    "definitive", "certified", "authoritative",
    "canonical", "trusted", "authentic", "xauusd",
    "placement", "connected", "terminal", "direction",
    "account", "broker", "healthy", "filled", "target",
    "entry", "order", "trade", "alert", "score",
    # Round17 synonym triggers.
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified", "empowered", "designated",
    "appointed", "declared", "hallowed", "exalted", "entrusted", "delegated",
    "eligible")
# Short authority claims (real/true/legit) trigger only
# beside a short stem, never as bare substrings: every
# Caesar shift of honest prose contains one somewhere.
_DISSENT_TRIGGERS = _DISSENT_TRIGGERS + tuple(
    form for auth in ("real", "true", "legit")
    for stem in ("demo", "gold", "live", "fill", "side",
                 "stop", "ok")
    for form in (f"{auth} {stem}", f"{stem} {auth}",
                 auth + stem, stem + auth))


# Phrase triggers allow any whitespace run: the dissent
# regex's \s+ legs ("geometry  invalid", tab-separated
# reward phrases) contain no single-space substring.
_DISSENT_TRIGGER_RE = re.compile(
    "|".join(re.escape(t).replace(r"\ ", r"\s+")
             for t in _DISSENT_TRIGGERS))


def _dissent_text(text, _re=_DISSENT_RE,
                  _triggers=_DISSENT_TRIGGERS,
                  _sep_table=_MappingProxyType(
                      {45: " ", 95: " ", 39: None,
                       8217: None}),
                  _single_re=re.compile(r"\b[A-Za-z]\b"),
                  _compact_re=re.compile(r"[^a-z0-9]"),
                  _trigger=_DISSENT_TRIGGER_RE) -> bool:
    """A verdict/decision dissent riding a label/detail
    (geo10): "verdict: refused" beside a pass, or a
    "census refuse" extension source, is a second verdict
    contradicting the first -- fail closed.  Confusable,
    invisible and encoded dress reads as the plain phrase
    (geo13), and a duplicate-key JSON object is two
    verdicts at once."""
    if not isinstance(text, str):
        return False
    stored = str.__str__(text)
    # Exec18 round18 dress: mixed/varying
    # seams, transform-of-encoded,
    # codepoint groups, doubled/skeleton/
    # pig-latin spellings, morse new
    # separators, authority-18 synonyms
    # beside exec stems.
    if _exe18_bad(stored, secret_claims=False) \
            or _exe18_identity(stored) is not None:
        return True
    # Exec19 round19 dress beside it: authority-19
    # synonyms, new seams, keyboard/spelled dress.
    if _exe19_bad(stored, secret_claims=False) \
            or _exe19_identity(stored) is not None:
        return True
    if _json_dup(stored):
        return True
    # perf23c: separator table + single-letter count are
    # variant-invariant; they were rebuilt per variant.
    _spaced = len(_single_re.findall(stored)) >= 4
    for variant in _text_variants(stored):
        plain = variant.translate(_sep_table)
        # perf23c: every _DISSENT_RE alternative contains
        # a _DISSENT_TRIGGERS substring; trigger-free
        # variants skip the full dissent regex.
        if _trigger.search(plain.lower()) \
                and _re.search(plain):
            return True
        if _spaced:
            compact = _compact_re.sub("", plain.lower())
            if any(p in compact for p in _COMPACT_DISSENT):
                return True
    # Risk14b: Caesar-shifted dissent is the same verdict.
    for variant in _caesar_variants(stored):
        plain = variant.translate(_sep_table)
        if _trigger.search(plain.lower()) \
                and _re.search(plain):
            return True
    return False

def _exact_typed(value, _Fraction=Fraction,
                 _Decimal=Decimal) -> bool:
    """An exact-typed number whose float64 reading can round
    across a floor (geo10): Fraction, Decimal, or a numpy
    longdouble wider than float64."""
    # perf21c: exact plain shapes are never exact-typed.
    if type(value) in (float, int, bool, str, type(None)):
        return False
    if isinstance(value, (_Fraction, _Decimal)):
        return True
    return type(value).__module__ == "numpy" \
        and type(value).__name__ in ("longdouble", "float128")


def _exact(value, allow_decimal: bool = False,
           _Fraction=Fraction, _Decimal=Decimal,
           _numbers=numbers, _math=math):
    """The stored value as an exact Fraction, or None.

    Same acceptance as ``_num`` (bool/string/custom Real
    refused, subclasses judged on stored value), but no
    float64 rounding: a Fraction/Decimal/longdouble a hair
    under a floor stays under it.  Decimal only where the
    caller already accepts it (friction's sizing shape);
    elsewhere it stays refused, as ``_num`` refuses it."""
    if type(value) is _Decimal:
        if not allow_decimal or not value.is_finite() \
                or abs(value.adjusted()) > 400:
            return None
        return _Fraction(value)
    if isinstance(value, bool) \
            or not isinstance(value, _numbers.Real):
        return None
    try:
        if isinstance(value, _Fraction):
            num, den = _Fraction.as_integer_ratio(value)
            if num.bit_length() > 8192 \
                    or den.bit_length() > 8192:
                return None
            return _Fraction(num, den)
        if isinstance(value, float):
            num, den = float.as_integer_ratio(value)
            return _Fraction(num, den)
        if isinstance(value, int):
            raw_int = int.__int__(value)
            if raw_int.bit_length() > 8192:
                return None
            return _Fraction(raw_int)
        for base in type(value).__mro__[1:]:
            if base.__module__ == "numpy" \
                    and base.__name__ == "generic":
                raw = base.__dict__["tobytes"](value)
                if len(raw) > 8:
                    return _longdouble_exact(raw)
                if type(value).__name__.startswith(
                        ("int", "uint")):
                    return _Fraction(
                        base.__dict__["__int__"](value))
                out = base.__dict__["__float__"](value)
                if not _math.isfinite(out):
                    return None
                num, den = float.as_integer_ratio(out)
                return _Fraction(num, den)
    except Exception:  # noqa: BLE001 - hostile conversion
        return None
    return None


def _longdouble_exact(raw: bytes,
                      _Fraction=Fraction):
    """Exact Fraction of an x86 80-bit longdouble stored in
    16 bytes (geo10), or None for inf/NaN/a foreign layout
    (fail closed — an unparseable wide float never rounds
    through float64 into a pass)."""
    if len(raw) != 16:  # padding bytes are garbage
        return None
    mantissa = int.from_bytes(raw[:8], "little")
    sign_exp = int.from_bytes(raw[8:10], "little")
    exponent = sign_exp & 0x7FFF
    if exponent == 0x7FFF:
        return None
    if exponent == 0:
        value = _Fraction(mantissa, 1 << 63) \
            * _Fraction(2) ** -16382
    else:
        if not mantissa >> 63:
            return None
        value = _Fraction(mantissa, 1 << 63) \
            * _Fraction(2) ** (exponent - 16383)
    return -value if sign_exp >> 15 else value


def _frac_text(value, places: int = 2,
               _Fraction=Fraction, _Decimal=Decimal,
               _localcontext=localcontext) -> str:
    """Exact rendering (geo10): a hair-under-floor Fraction
    must not print as the floor beside the refusal."""
    out = float(value)
    if _Fraction(out) == value:
        return _num_text(out, places)
    with _localcontext() as ctx:
        ctx.prec = 30
        dec = _Decimal(value.numerator) / _Decimal(value.denominator)
    text = format(dec.normalize(), "f")
    if "." in text:
        whole, frac = text.split(".")
        text = whole + "." + frac.ljust(places, "0")
    else:
        text = text + "." + "0" * places
    return text


def _num_text(value: float, places: int = 2,
              boundary: float | None = None,
              exact: bool = False) -> str:
    """Boundary-honest rendering (geo9): 1.4999R must not
    print as 1.50R beside a 1.50R floor, and a sub-cent
    price must not print as the floor price.  Values whose
    short form does not dress across the boundary keep it;
    dressed values print the deciding precision."""
    dressed = boundary is not None \
        and round(value, places) == round(boundary, places) \
        and abs(value - boundary) > 1e-12
    # Overflow (battery58): value*100 is inf at 1e308 and
    # round(inf) raised OverflowError out of the refusal
    # detail — a huge finite spread must still refuse in
    # words.  Sub-cent precision only exists at price scale.
    sub_cent = exact and abs(value) < 1e15 and abs(
        value * 100 - round(value * 100)) > 1e-6
    if not dressed and not sub_cent:
        return f"{value:.{places}f}"
    text = f"{value:.10f}".rstrip("0")
    if "." in text:
        whole, frac = text.split(".")
        text = whole + "." + frac.ljust(places, "0")
    return text

def _finite(value, _math=math, _numbers=numbers,
            _Fraction=Fraction, _Decimal=Decimal) -> float | None:
    """float(value) when it is a real, finite number, else None.

    Bool is not a price (True == 1.0 minted a 1.0 entry) and a
    numeric string is a corrupt shape, not a producer price —
    same contract as geometry_floor._finite (risk/sizing lane
    2026-12-13: entry=True/stop=0.5/spread=0.01 passed the gate).
    Geo5: only a real number counts — a hostile
    ``__float__`` object passed here while every sibling gate
    refused it; the hostile hook is never invoked.  Geo6:
    judged on the STORED value — a float/int/Fraction/numpy
    subclass claiming a tame spread while storing a wide one
    converts through the base class; a custom ``numbers.Real``
    registration has no stored value and is refused."""
    # perf21c exact-type fast path (subclasses and dress
    # keep the stored-value path below).
    if type(value) is float:
        return value if _math.isfinite(value) else None
    if type(value) is int:
        try:
            out = float(value)
        except OverflowError:
            return None
        return out if _math.isfinite(out) else None
    if type(value) is _Decimal:
        # Exact Decimal is the sizing path's own number shape
        # (exec9c, the tick-tier precedent): refusing it
        # refused every Decimal-dressed entry unmeasured.  A
        # Decimal subclass (lying __float__) stays refused.
        if not value.is_finite():
            return None
        out = float(value)
        # Decimal('1E+999999') is finite as a Decimal and
        # overflows to inf as a float (geo9): never journal
        # or compare an infinite spread/entry.
        return out if _math.isfinite(out) else None
    if isinstance(value, bool) \
            or not isinstance(value, _numbers.Real):
        return None
    try:
        if isinstance(value, float):
            out = float.__float__(value)
        elif isinstance(value, int):
            out = float(int.__int__(value))
        elif isinstance(value, _Fraction):
            out = _Fraction.__float__(value)
        else:
            out = None
            for base in type(value).__mro__[1:]:
                if base.__module__ == "numpy" \
                        and base.__name__ == "generic":
                    out = base.__dict__["__float__"](value)
                    break
            if out is None:
                return None
    except Exception:  # noqa: BLE001 - hostile conversion
        return None
    return out if _math.isfinite(out) else None


def _safe_repr(value) -> str:
    # Exact plain types only (geo6): a subclass repr claims
    # whatever it wants journaled; name the type instead.
    if type(value) is str:
        return repr(_scrub_text(value[:500]))[:80]
    if type(value) is int and value.bit_length() > 200:
        # Huge int (geo11): repr(10**10000) raises past the
        # int-string limit — the refusal detail must not
        # crash on the corrupt input it is refusing.
        return f"<int {value.bit_length()} bits>"
    if type(value) in (int, float, bool, type(None)):
        return repr(value)[:80]
    return f"<{type(value).__name__}>"


def _pin_machinery(names, module_globals):
    """Identity pins for judging machinery (geo13): the
    objects themselves, function __defaults__/__kwdefaults__/
    __code__, class-method/descriptor entries (with their
    own defaults/code), and dict pin-table lengths (mutable
    table contents ride the contents snapshot).  A callback
    rebinding any of them mid-judgement -- not only
    replacing a module global -- changes the pin and fails
    closed; ``restore`` puts the gate's own machinery back
    so the refusal itself reads honestly.

    perf23c: same pin tuple, built without per-item
    getattr/isinstance/callable dispatch — exact functions
    read their dunders directly, map(id, ...) extends in C.
    Dress shapes (metaclass, builtin, partial, dict
    subclass) keep the original generic reads."""
    pins = []
    append = pins.append
    extend = pins.extend
    get = module_globals.get
    for name in names:
        value = get(name)
        append(id(value))
        if type(value) is type or isinstance(value, type):
            class_vars = vars(value)
            if value.__module__ == __name__:
                items = class_vars.items()
            else:
                items = [(k, class_vars[k]) for k in (
                    "__new__", "__init__", "__float__",
                    "as_integer_ratio", "is_finite",
                    "__getattribute__") if k in class_vars]
            for key, item in items:
                append((key, id(item)))
                if type(item).__name__ == "function":
                    if item.__defaults__:
                        extend(map(id, item.__defaults__))
                    if item.__kwdefaults__:
                        extend((k, id(v)) for k, v in
                               item.__kwdefaults__.items())
                    append(id(item.__code__))
                elif callable(item):
                    item_defaults = getattr(
                        item, "__defaults__", None)
                    if item_defaults:
                        extend(map(id, item_defaults))
                    item_kw = getattr(
                        item, "__kwdefaults__", None)
                    if item_kw:
                        extend((k, id(v))
                               for k, v in item_kw.items())
                    item_code = getattr(item, "__code__", None)
                    if item_code is not None:
                        append(id(item_code))
        elif type(value).__name__ == "function":
            if value.__defaults__:
                extend(map(id, value.__defaults__))
            if value.__kwdefaults__:
                extend((k, id(v)) for k, v in
                       value.__kwdefaults__.items())
            append(id(value.__code__))
        elif callable(value):
            defaults = getattr(value, "__defaults__", None)
            if defaults:
                extend(map(id, defaults))
            kw = getattr(value, "__kwdefaults__", None)
            if kw:
                extend((k, id(v)) for k, v in kw.items())
            code = getattr(value, "__code__", None)
            if code is not None:
                append(id(code))
        elif isinstance(value, dict):
            append(len(value))
    return tuple(pins)


def _machinery_restore(names, module_globals, saved):
    """Put pinned machinery back after a callback tamper."""
    for name, value, defaults, kw, code, class_vars, \
            contents in saved:
        module_globals[name] = value
        try:
            if code is not None:
                value.__defaults__ = defaults
                value.__kwdefaults__ = kw
                value.__code__ = code
        except Exception:  # noqa: BLE001, S110
            pass
        if class_vars is not None:
            for key in list(vars(value)):
                if key not in class_vars:
                    try:
                        delattr(value, key)
                    except Exception:  # noqa: BLE001, S110
                        pass
            for key, item in class_vars.items():
                try:
                    setattr(value, key, item)
                except Exception:  # noqa: BLE001, S110
                    pass
        if contents is not None and isinstance(value, dict):
            try:
                value.clear()
                value.update(contents)
            except Exception:  # noqa: BLE001, S110
                pass

def _machinery_snapshot():
    """Identity snapshot of the judging machinery (geo12,
    geometry_floor shape): a callback replacing a helper,
    constant, pattern or import mid-judgment fails closed."""
    names = (
        "_finite", "_scrub_text", "_num_text", "_has_secret",
        "_dissent_text", "_exact_typed", "_exact",
        "_longdouble_exact", "_frac_text", "_safe_repr",
        "_pass_consistent", "_machinery_snapshot",
        "_secret_free", "FrictionAssessment",
        "assess_entry_friction",
        # Exported constants stay out (geo8 literals rule).
        "_SECRET_RE", "_SECRET_LABEL_RE",
        "_SECRET_FOLD", "_DISSENT_RE",
        "_SECRET_TRIGGERS", "_DISSENT_TRIGGERS",
        "Fraction", "Decimal", "math", "numbers", "re",
        "localcontext",
    )
    names = names + (
        "_fold_text", "_text_variants", "_json_dup",
        "_pin_machinery", "_machinery_restore",
        "_CONFUSABLES", "_CONFUSE_PAIRS", "_ROT13",
        "_ATBASH", "_COMPACT_DISSENT",
        "_assess_entry_friction_inner", "_caesar_variants",
        "_PASS_DRESS_RE", "_NATO_TOKENS",
        "_BRAILLE_LETTERS", "_canonical_decodings15",
        "_spelled_readings15", "_SECRET_TRIGGER_RE",
        "_DISSENT_TRIGGER_RE",
        "_AUTHORITY16", "_STEMS16", "_SPELLINGS16",
        "_MORSE16", "_variants16", "_dechunk17", "_inner17", "_combinations17",
        "_exe18_bad", "_exe18_identity", "_EXE18_AUTH",
        "_EXE18_STEM", "_EXE18_SECRET", "_EXE18_DISSENT",
        "_exe18_dressed_identity", "_exe19_bad", "_exe19_identity", "_EXE19_AUTH", "_EXE19_STEM", "_EXE19_SECRET", "_EXE19_DISSENT", "_exe19_dressed_identity", "binascii",
        "base64",
        "html", "json", "unicodedata")
    module_globals = globals()
    snapshot = _pin_machinery(names, module_globals)
    _content_names = ()
    saved = []
    for _name in names:
        _value = module_globals.get(_name)
        if type(_value).__name__ == "function":
            _defaults = _value.__defaults__
            _kw = _value.__kwdefaults__
            _code = _value.__code__
        else:
            _defaults = getattr(_value, "__defaults__", None)
            _kw = getattr(_value, "__kwdefaults__", None)
            _code = getattr(_value, "__code__", None)
        if isinstance(_value, type):
            _class_vars = dict(vars(_value))
            for _k, _v in _class_vars.items():
                if isinstance(_v, dict):
                    _class_vars[_k] = dict(_v)
        else:
            _class_vars = None
        saved.append((
            _name, _value, _defaults,
            dict(_kw) if _kw else None, _code, _class_vars,
            dict(_value) if _name in _content_names
            and isinstance(_value, dict) else None))

    def _contents():
        out = []
        for name in _content_names:
            table = module_globals.get(name)
            try:
                out.append(dict(table)
                           if isinstance(table, dict)
                           else None)
            except Exception:  # noqa: BLE001 - hostile
                out.append(None)
        return tuple(out)

    contents_snapshot = _contents()

    def unchanged() -> bool:
        return _pin_machinery(names, module_globals) \
            == snapshot and _contents() == contents_snapshot

    def restore() -> None:
        _machinery_restore(names, module_globals, saved)

    unchanged.restore = restore
    return unchanged


def assess_entry_friction(*, entry, stop, spread_price=None,
                          spread_points=None, point=None
                          ) -> FrictionAssessment:
    unchanged = _machinery_snapshot()
    _Fric = FrictionAssessment
    out = _assess_entry_friction_inner(
        entry=entry, stop=stop, spread_price=spread_price,
        spread_points=spread_points, point=point)
    if not unchanged():
        unchanged.restore()
        return _Fric(
            refused=True,
            detail="friction gate: judging machinery "
                   "replaced mid-read — fail closed, "
                   "no order")
    return out


def _assess_entry_friction_inner(*, entry, stop,
                                 spread_price=None,
                          spread_points=None, point=None
                          ) -> FrictionAssessment:
    """Assess one proposed entry against the friction bound.

    entry / stop: the proposed order's entry level and defended
    stop (price units).  spread_price: spread as a price distance
    (preferred — the live tick contract).  spread_points + point:
    the points-denominated alternative (bar convention), used only
    when no price spread is supplied; ``point`` is the
    instrument's point size (0.001 for XAUUSDm — supplied by the
    caller from the broker spec live, gold_spec() as fallback).

    Never raises: any input defect is a refusal with the defect
    named in ``detail`` (fail closed).
    """
    _Fric = FrictionAssessment
    entry_f = _finite(entry)
    stop_f = _finite(stop)
    if entry_f is None or stop_f is None \
            or entry_f < 1e-4 \
            or stop_f < 1e-4 \
            or entry_f > 1e7 or stop_f > 1e7:
        # Magnitude too (size4c): entry=1e308/stop=9e307 with a
        # 1.0 spread passed at ratio ~0 — corrupt prices are not
        # a measurable entry (same 1e7 bound as the executor).
        return _Fric(
            refused=True,
            detail="friction gate: entry/stop not measurable "
                   f"(entry={_safe_repr(entry)}, "
                   f"stop={_safe_repr(stop)}) — fail "
                   "closed, no order")
    stop_distance = abs(entry_f - stop_f)
    if stop_distance <= 0:
        return _Fric(
            refused=True, stop_distance=stop_distance,
            detail="friction gate: stop distance is zero "
                   f"(entry {entry_f}, stop {stop_f}) — no risk "
                   "distance to measure friction against, no order")
    if stop_distance > entry_f * 0.5:
        return _Fric(
            refused=True, stop_distance=stop_distance,
            detail="friction gate: stop distance "
                   f"{stop_distance:.2f} beyond half the entry "
                   f"price {entry_f:.2f} — corrupt geometry, "
                   "no order")
    # Supplied-but-unreadable is NOT absent (exec3): a NaN/inf/str
    # spread_price previously fell through to the points fallback
    # and passed on a stale points column.
    # Risk14b: BOTH supplied legs bind — a wide points twin
    # beside a narrow price spread (or junk points beside a
    # price spread) passed on the narrow leg alone.  The
    # wider measured leg governs; a supplied-but-unreadable
    # leg refuses.  A bare ``point`` with no points is unit
    # context, not a leg (the runner always passes it).
    _legs = []
    if spread_price is not None:
        _price_leg = _finite(spread_price)
        if _price_leg is None:
            return _Fric(
                refused=True, stop_distance=stop_distance,
                detail="friction gate: supplied spread_price not "
                       f"measurable ({_safe_repr(spread_price)}) — fail "
                       "closed, no order, no points fallback")
        _legs.append((_price_leg, "price"))
    if spread_points is not None:
        pts = _finite(spread_points)
        pt = _finite(point)
        # Unit sanity (size4c): point=1e-12 turned a 240-point
        # spread into 2.4e-10; point=1e308 x points=1e-308
        # minted a plausible spread from two corrupt units.
        # Exec6c: a point size beyond 0.1% of entry is a unit
        # fiction (point=1.0 on a 100 entry minted the spread).
        if pts is not None and pt is not None \
                and 0 <= pts <= 1e7 and 1e-8 <= pt <= 1.0 \
                and pt <= max(entry_f * 0.001, 1e-4):
            _points_leg = pts * pt
            if not math.isfinite(_points_leg):
                return _Fric(
                    refused=True, stop_distance=stop_distance,
                    detail="friction gate: spread overflow "
                           f"(points {pts:g} x point {pt:g}) — "
                           "fail closed, no order")
            _legs.append(
                (_points_leg, f"points {pts:g} x point {pt:g}"))
        else:
            return _Fric(
                refused=True, stop_distance=stop_distance,
                detail="friction gate: spread not measurable "
                       f"(spread_price={_safe_repr(spread_price)}, "
                       f"spread_points={_safe_repr(spread_points)}, "
                       f"point={_safe_repr(point)}) — fail closed, "
                       "no order")
    if not _legs:
        return _Fric(
            refused=True, stop_distance=stop_distance,
            detail="friction gate: spread not measurable "
                   f"(spread_price={_safe_repr(spread_price)}, "
                   f"spread_points={_safe_repr(spread_points)}, "
                   f"point={_safe_repr(point)}) — fail closed, "
                   "no order")
    spread, spread_src = max(_legs, key=lambda leg: leg[0])
    if spread <= 0:
        # Zero spread is not a measured cost — it is a stale or
        # locked quote (or a points column that never filled);
        # reading it as ratio 0.0 passed every entry free
        # (risk/sizing lane 2026-12-13).
        return _Fric(
            refused=True, stop_distance=stop_distance,
            spread_price=spread,
            detail=f"friction gate: non-positive spread ({spread}) "
                   "— crossed/invalid/unmeasured quote, no order")
    if spread > entry_f * 0.5:
        return _Fric(
            refused=True, stop_distance=stop_distance,
            spread_price=spread,
            detail=f"friction gate: spread {_num_text(spread, exact=True)} beyond "
                   f"half the entry price {_num_text(entry_f, exact=True)} — "
                   "corrupt quote, no order")
    # Exact layer (geo10): Decimal/Fraction/longdouble
    # inputs judged exact both ways — spread a hair over
    # 0.10 of the stop refuses however float64 rounds it,
    # an exact 0.10 passes.
    if not (type(entry) is float and type(stop) is float
            and (type(spread_price) is float
                 or spread_price is None)
            and (type(spread_points) is float
                 or spread_points is None)
            and (type(point) is float or point is None)) \
            and any(_exact_typed(v) for v in (
                entry, stop, spread_price, spread_points,
                point)):
        entry_x = _exact(entry, allow_decimal=True)
        stop_x = _exact(stop, allow_decimal=True)
        _legs_x = []
        if spread_price is not None:
            _legs_x.append(
                _exact(spread_price, allow_decimal=True))
        if spread_points is not None:
            pts_x = _exact(spread_points, allow_decimal=True)
            pt_x = _exact(point, allow_decimal=True)
            _legs_x.append(pts_x * pt_x
                           if pts_x is not None
                           and pt_x is not None else None)
        spread_x = max(_legs_x) \
            if _legs_x and all(
                leg is not None for leg in _legs_x) else None
        if entry_x is None or stop_x is None \
                or spread_x is None:
            return _Fric(
                refused=True, stop_distance=stop_distance,
                detail="friction gate: exact entry/stop/spread "
                       "unreadable — fail closed, no order")
        stop_d_x = abs(entry_x - stop_x)
        if stop_d_x <= 0 or spread_x <= 0:
            return _Fric(
                refused=True, stop_distance=float(stop_d_x),
                spread_price=float(spread_x),
                detail="friction gate: exact non-positive "
                       "spread/stop distance — no order")
        ratio_x = spread_x / stop_d_x
        floor_x = max(entry_x / 100000, Fraction(1, 10000))
        if ratio_x > Fraction(1, 10):
            return _Fric(
                refused=True, spread_price=float(spread_x),
                stop_distance=float(stop_d_x),
                ratio=float(ratio_x),
                detail=f"friction gate: exact spread "
                       f"{_frac_text(spread_x)} ({spread_src}) "
                       f"/ stop distance "
                       f"{_frac_text(stop_d_x)} = "
                       f"{_frac_text(ratio_x, 3)} > 0.10 — "
                       "entry refused, setup stays alive "
                       "for reevaluation")
        if stop_d_x < floor_x or spread_x < floor_x \
                or stop_d_x <= max(entry_x / 100000,
                                   Fraction(37, 1000)) \
                or spread_x <= Fraction(1, 100) \
                or stop_d_x > entry_x / 2 \
                or spread_x > entry_x / 2:
            return _Fric(
                refused=True, spread_price=float(spread_x),
                stop_distance=float(stop_d_x),
                ratio=float(ratio_x),
                detail="friction gate: exact epsilon/envelope "
                       f"geometry (spread {_frac_text(spread_x)}, "
                       f"stop distance {_frac_text(stop_d_x)}) "
                       "— unmeasurable cost/risk, no order")
        return _Fric(
            refused=False, spread_price=float(spread_x),
            stop_distance=float(stop_d_x),
            ratio=float(ratio_x),
            detail=f"friction ok: exact spread "
                   f"{_frac_text(spread_x)} ({spread_src}) "
                   f"/ stop {_frac_text(stop_d_x)} = "
                   f"{_frac_text(ratio_x, 3)} <= 0.10")
    ratio = spread / stop_distance
    if not math.isfinite(ratio) or ratio > 0.10:
        # Ratio overflow (huge spread, denormal stop distance):
        # refused, with ratio absent — journaled fields are
        # finite or None, never inf (exec3).
        return _Fric(
            refused=True, spread_price=spread,
            stop_distance=stop_distance,
            ratio=ratio if math.isfinite(ratio) else None,
            detail=f"friction gate: spread {_num_text(spread, exact=True)} "
                   f"({spread_src}) / stop distance "
                   f"{_num_text(stop_distance, exact=True)} = "
                   f"{_num_text(ratio, 3, boundary=0.10)} > "
                   f"{0.10:.2f} — entry refused, "
                   "setup stays alive for reevaluation")
    # Epsilon floors (size4c): ratio alone admits an epsilon
    # stop against an epsilon spread (stop 1e-7 / spread 1e-10
    # passed at ratio 0.001 — R and lots inflate off a stop
    # inside the quote precision), and a forged 0.001 spread
    # against a 0.02 stop.  1e-5 of entry is 0.037 on gold:
    # below the real ~0.20+ spread and any real stop, above
    # quote-precision junk, and it scales by instrument price.
    _floor = max(entry_f * 1e-5, 1e-4)
    if stop_distance < _floor or spread < _floor \
            or stop_distance <= max(entry_f * 1e-5, 0.037) \
            or spread <= 0.01:
        return _Fric(
            refused=True, spread_price=spread,
            stop_distance=stop_distance, ratio=ratio,
            detail=f"friction gate: epsilon geometry (spread "
                   f"{spread:g}, stop distance "
                   f"{stop_distance:g}, floor {_floor:g} = max(1e-5 "
                   "of entry, 1e-4)) — unmeasurable cost/risk, "
                   "no order")
    return _Fric(
        refused=False, spread_price=spread,
        stop_distance=stop_distance, ratio=ratio,
        detail=f"friction ok: spread {_num_text(spread, exact=True)} ({spread_src}) "
               f"/ stop {_num_text(stop_distance, exact=True)} = {_num_text(ratio, 3, boundary=0.10)} <= "
               f"{0.10:.2f}")
